import io, os, threading, time, zipfile
import pytest
from fastapi.testclient import TestClient
from docx import Document
from openpyxl import Workbook, load_workbook
from pptx import Presentation
from PIL import Image, ImageDraw, ImageFont
import pymupdf
from parsers import parse, unpack
from ai import DEFAULT_EMBEDDING, DEFAULT_MODEL, Extraction, Draft, IssueList, ModelError, Ollama, draft, extract_batch, retrieve
from extraction import Selections, Verdicts

# Real parsers, deterministic fake model only. Live model accuracy is not asserted.
class FakeModel:
    model='fake:1'; embedding='fake-embedding:1'
    context=4096; output=1280; last_metrics={}
    def __init__(self,*args): pass
    def identity(self): return {self.model:'sha256:fake',self.embedding:'sha256:embed'}
    def close(self): pass
    def embed(self,texts): return [[1.0,0.5] for _ in texts]
    def generate(self,schema,task,data,**options):
        if schema is Selections:
            return Selections.model_validate({'items':[{'i':b['i'],'type':'requirement','category':'security'} for b in data['rows'] if not b.get('context_only') and b.get('hint')!='heading']})
        if issubclass(schema,Verdicts): return schema(unsupported=[])
        if schema is Extraction:
            b=data[0]
            return Extraction.model_validate({'items':[{'type':'requirement','category':'security','statement':b['text'],'mandatory':'yes','evidence':[{'block_id':b['id'],'quote':b['text']}]}]})
        if schema is IssueList:
            b=data['source_blocks'][0]
            return IssueList.model_validate({'issues':[{'kind':'clarification','description':'Confirm the scope of this security requirement.','requirement_ids':[r['id'] for r in data['requirements']],'evidence':[{'block_id':b['id'],'quote':b['text']}]}]})
        b=data['approved_evidence'][0]
        return Draft.model_validate({'claims':[{'text':b['text'],'evidence':[{'block_id':b['id'],'quote':b['text']}]}]})

@pytest.fixture
def client(tmp_path,monkeypatch):
    import main
    from store import Store
    monkeypatch.setattr(main,'DB',Store(tmp_path)); monkeypatch.setattr(main,'TOKEN','test'); monkeypatch.setattr(main,'Ollama',FakeModel)
    return TestClient(main.app,headers={'Authorization':'Bearer test'})

def create(client,title='test'):
    r=client.post('/api/workspaces',json={'title':title}); assert r.status_code==201,r.text; return '/api/workspaces/'+r.json()['id']
def upload(client,w,name,text,role='bid'):
    r=client.post(w+'/documents',files={'files':(name,text)},data={'role':role,'ocr':'false','tables':'false'}); assert r.status_code==200,r.text; return r.json()['results'][0]

@pytest.mark.parametrize('size', [8,14])
def test_retired_local_models_are_migrated_and_cannot_be_reactivated(client,monkeypatch,size):
    import main
    import model_config

    retired=f'qwen3:{size}b'
    alias=f'registry.ollama.ai/library/{retired}-q4_K_M'
    main.DB.set_settings({'generation_model':retired,'embedding_model':alias})
    monkeypatch.setenv('RFP_LLM',alias)
    monkeypatch.setenv('RFP_EMBED',retired)

    class Installed(FakeModel):
        def identity(self): return {DEFAULT_MODEL:'default',retired:'retired',alias:'retired-variant'}
        def resident(self): return [{'name':retired}]

    monkeypatch.setattr(model_config,'Ollama',Installed)
    with client:
        health=client.get('/health').json()
        assert health['model']==DEFAULT_MODEL and health['embedding']==DEFAULT_EMBEDDING
        assert main.DB.setting('generation_model')==DEFAULT_MODEL
        assert main.DB.setting('embedding_model')==DEFAULT_EMBEDDING
        config=client.get('/api/ai/config').json()
        assert {row['name'] for row in config['models']}==set(model_config.MODELS)
        assert not {retired,alias}.intersection(row['name'] for row in config['embedding_models'])
        for kind in ('generation','embedding'):
            for name in (retired,alias):
                assert client.post('/api/ai/config/use',json={'model':name,'kind':kind}).status_code==422

    with pytest.raises(ModelError,match='retired'): Ollama(retired)
    model=Ollama()
    try:
        assert model.model==DEFAULT_MODEL and model.embedding==DEFAULT_EMBEDDING
        with pytest.raises(ModelError,match='retired'): model.pull(alias,lambda *_:None)
    finally: model.close()


@pytest.mark.parametrize('repair', [True, False])
def test_draft_retries_invalid_citations_without_lowering_evidence_checks(repair):
    requirement='The supplier must retain audit logs for a period of 90 days.'
    knowledge='Our security policy retains audit logs for 90 days.'
    block={'id':'policy','document_id':'knowledge','text':knowledge,'locator':'Line 1','method':'native'}
    class Model:
        model='test:1'
        calls=0
        def generate(self,schema,task,data):
            self.calls+=1
            assert data['requirement']==requirement
            assert data['approved_evidence'][0]['text']==knowledge
            if self.calls==2:
                assert 'previous response had no valid citation' in task
            quote=knowledge if self.calls==2 and repair else requirement
            return schema(claims=[{'text':'Our audit logs are retained for 90 days.','evidence':[{'block_id':'policy','quote':quote}]}])

    model=Model()
    result=draft(model,requirement,[block])
    assert model.calls==2
    if repair:
        assert result['claims'][0]['evidence'][0]['quote']==knowledge and result['gaps']==[]
    else:
        assert result['claims']==[] and 'invalid citation' in result['gaps'][0]


def test_empty_trash_deletes_only_confirmed_workspaces_and_unshared_originals(client):
    import main
    from store import sha

    live=create(client,'Live')
    to_delete=create(client,'First deleted workspace')
    second=create(client,'Second deleted workspace')
    shared=b'The buyer will provide baseline measurements.'
    exclusive=b'Attach a signed insurance certificate.'
    live_doc=upload(client,live,'shared.txt',shared)['document_id']
    upload(client,to_delete,'shared.txt',shared)
    upload(client,second,'exclusive.txt',exclusive)

    first=client.delete(to_delete).json()
    snapshot={first['id']:first['revision']}
    other=client.delete(second).json()
    url='/api/workspaces/trash'
    assert client.request('DELETE',url,json={'expected_revisions':snapshot}).status_code==409
    assert len(client.get('/api/workspaces?deleted=true').json())==2
    snapshot[other['id']]=other['revision']
    assert client.request('DELETE',url,json={'expected_revisions':snapshot}).json()=={'deleted_count':2}
    assert client.get('/api/workspaces?deleted=true').json()==[]
    assert client.post(to_delete+'/restore').status_code==404
    assert client.get(f'{live}/documents/{live_doc}/original').content==shared
    assert not (main.DB.files/sha(exclusive)).exists()
    with main.DB.tx() as c:
        for table in ('records','audit'):
            assert c.execute(f'SELECT count(*) FROM {table} WHERE workspace IN (?,?)',tuple(snapshot)).fetchone()[0]==0
    assert client.request('DELETE',url,json={'expected_revisions':{}}).json()=={'deleted_count':0}


def test_edit_and_delete_document_reconcile_extraction_and_linked_tasks(client):
    import main

    w=create(client)
    text=b'The supplier shall retain receipts for 12 months.'
    d=upload(client,w,'receipts.txt',text)['document_id']
    url=f'{w}/documents/{d}'
    file=client.get(w+'/documents').json()[0]
    assert client.patch(url,json={'name':'wrong.docx','role':'addendum','expected_revision':1}).status_code==422
    edited=client.patch(url,json={'name':'revised.txt','role':'addendum','expected_revision':1}).json()
    assert (edited['name'],edited['role'],edited['sha256'],edited['revision'])==('revised.txt','addendum',file['sha256'],2)
    original=client.get(url+'/original')
    assert original.content==text and 'revised.txt' in original.headers['content-disposition']
    first_run=client.post(url+'/extract',json={'second_pass':False}).json()
    assert first_run['status']=='complete'
    assert client.post(url+'/extract',json={'second_pass':False}).json()['id']==first_run['id']
    requirement=client.get(w+'/requirements').json()[0]
    task=client.post(w+'/work/task',json={'title':'Check the schedule','requirement_id':requirement['id']}).json()
    assert client.delete(url,params={'expected_revision':1}).status_code==409
    assert client.delete(url,params={'expected_revision':2}).json()['removed_requirements']==1
    for collection in ('documents','requirements','runs'):
        assert client.get(f'{w}/{collection}').json()==[]
    kept_task=client.get(w+'/work/task').json()[0]
    assert kept_task['id']==task['id'] and kept_task['title']==task['title'] and kept_task['requirement_id'] is None
    assert client.get(w+'/evidence/'+requirement['evidence'][0]['block_id']).status_code==404
    assert not (main.DB.files/file['sha256']).exists()
    assert upload(client,w,'recovered.txt',text,role='addendum')['status']=='parsed'


def test_explain_saved_requirement_verifies_meaning_and_preserves_review(client,monkeypatch):
    import main
    from extraction import ComplianceExplanation

    source='The laboratory shall furnish the sponsor with a written report within 10 days.'
    plain='The laboratory must send the sponsor a written report within 10 days.'
    class Explainer(FakeModel):
        answer=plain
        def generate(self,schema,task,data,**options):
            if schema is Selections and 'original_requirement' in data['rows'][0]:
                return schema(items=[{'i':1,'type':'requirement','normalized':plain}])
            if schema is ComplianceExplanation:
                assert data['evidence']==[source]
                return schema(text=self.answer,note='The source leaves the start of the 10-day period unclear.')
            return super().generate(schema,task,data,**options)

    monkeypatch.setattr(main,'Ollama',Explainer)
    w=create(client)
    d=upload(client,w,'lab.txt',source.encode())['document_id']
    assert client.post(f'{w}/documents/{d}/extract',json={'second_pass':False}).status_code==200
    before=client.get(w+'/requirements').json()[0]
    assert before['compliance_explanation']['text']==plain
    url=f"{w}/requirements/{before['id']}"
    response=client.post(url+'/explain')
    assert response.status_code==200,response.text
    assert response.json()['text']==plain
    after=client.get(w+'/requirements').json()[0]
    assert after['compliance_explanation']==response.json()
    assert all(after[key]==before[key] for key in ('statement','evidence','review','revision','disposition'))
    monkeypatch.setattr(Explainer,'answer',plain.replace('10 days','5 days'))
    assert client.post(url+'/explain').json()['code']=='explanation_unverified'
    assert client.get(w+'/requirements').json()[0]['compliance_explanation']['text']==plain
    reviewed=client.patch(url,json={'expected_revision':after['revision'],'review':'accepted','rationale':'Verified against the source.',
                                   'statement':'Human-reviewed wording'}).json()
    assert reviewed['compliance_explanation'] is None

def test_pdf():
    d=pymupdf.open(); p=d.new_page(); p.insert_text((72,72),'The supplier shall encrypt all records in transit and at rest.'); raw=d.tobytes(); d.close()
    result=parse('x.pdf',raw,ocr=False,tables=False); assert 'encrypt' in result.blocks[0].text and result.blocks[0].locator=='Page 1'; assert result.blocks[0].meta['bbox']
def test_docx():
    d=Document(); d.add_heading('Scope',1); d.add_paragraph('Shall support SSO'); t=d.add_table(rows=1,cols=2); t.cell(0,0).text='Requirement'; t.cell(0,1).text='TLS'; b=io.BytesIO(); d.save(b)
    p=parse('x.docx',b.getvalue()); assert any('TLS' in x.text and x.kind=='table' for x in p.blocks)
def test_excel():
    w=Workbook(); s=w.active; s.title='BOM'; s.append(['Part','Quantity']); s.append(['A',3]); s['C2']='=B2*2'; b=io.BytesIO(); w.save(b)
    p=parse('x.xlsx',b.getvalue()); assert any('B2=3' in x.text and 'UNAVAILABLE' in x.text for x in p.blocks); assert p.warnings
def test_pptx():
    from pptx.util import Inches
    p=Presentation(); s=p.slides.add_slide(p.slide_layouts[6]); s.shapes.add_textbox(Inches(1),Inches(1),Inches(3),Inches(1)).text='Required uptime 99.9%'; b=io.BytesIO(); p.save(b)
    assert any('99.9%' in x.text for x in parse('x.pptx',b.getvalue()).blocks)
def test_image_ocr():
    import shutil
    if not (os.getenv('TESSERACT_CMD') or shutil.which('tesseract')): pytest.skip('Tesseract unavailable')
    im=Image.new('RGB',(1000,200),'white'); ImageDraw.Draw(im).text((20,40),'Supplier shall encrypt data.',font=ImageFont.load_default(size=48),fill='black'); b=io.BytesIO(); im.save(b,format='PNG'); result=parse('x.png',b.getvalue()); assert any('encrypt' in x.text.lower() for x in result.blocks)
def test_zip_security():
    b=io.BytesIO()
    with zipfile.ZipFile(b,'w') as z:z.writestr('../escape.txt','bad')
    with pytest.raises(ValueError): unpack('x.zip',b.getvalue())
def test_bad_citations():
    class Bad(FakeModel):
        def generate(self,schema,task,data):
            return Extraction.model_validate({'items':[{'type':'requirement','category':'technical','statement':'invented','mandatory':'yes','evidence':[{'block_id':'real','quote':'not in document'}]}]})
    a,b=extract_batch(Bad(),[{'id':'real','document_id':'d','text':'actual requirement','locator':'Page 1','method':'native'}]); assert not a and b

def test_full_workflow(client):
    w=create(client); other=create(client,'other'); d=upload(client,w,'bid.txt',b'Supplier shall encrypt records.')['document_id']
    assert upload(client,w,'copy.txt',b'Supplier shall encrypt records.')['status']=='duplicate'
    assert client.get(other+'/documents/'+d+'/original').status_code==404
    assert client.post(w+'/documents/'+d+'/extract',json={}).json()['status']=='complete'
    r=client.get(w+'/requirements').json()[0]; assert r['review']=='pending'; assert r['evidence'][0]['quote']=='Supplier shall encrypt records.'
    assert client.post(w+'/requirements/'+r['id']+'/draft').status_code==409
    rv={'expected_revision':1,'review':'accepted','disposition':'compliant','response':'Encryption verified by reviewer','rationale':'Reviewed'}
    assert client.patch(w+'/requirements/'+r['id'],json=rv).status_code==200
    assert client.patch(w+'/requirements/'+r['id'],json=rv).status_code==409
    citation={key:r['evidence'][0][key] for key in ('block_id','quote')}
    another=client.post(w+'/requirements',json={'type':'clarification','category':'security','statement':'Confirm which records are included.','mandatory':'unknown','evidence':[citation],'rationale':'Scope follow-up'}).json()
    issue=client.post(w+'/issues/analyze',json={'requirement_ids':[r['id'],another['id']]}).json()['issues'][0]
    assert client.post(w+'/issues/'+issue['id']+'/review',params={'decision':'confirmed','rationale':'Checked the source'}).json()['review']=='confirmed'
    # unapproved knowledge cannot be used
    k=upload(client,w,'policy.txt',b'Our encryption policy covers all records.',role='knowledge')['document_id']
    upload(client,other,'private.txt',b'Secret encryption approach',role='knowledge')
    assert not client.post(w+'/knowledge/search',json={'query':'encryption'}).json()['items']
    assert client.post(w+'/documents/'+k+'/knowledge-approval',json={'approved':True,'owner':'Knowledge owner','rationale':'Approved'}).status_code==200
    assert client.post(w+'/knowledge/index').json()['indexed']==1
    search=client.post(w+'/knowledge/search',json={'query':'encryption'}).json(); assert search['mode']=='hybrid'; assert len(search['items'])==1
    dr=client.post(w+'/requirements/'+r['id']+'/draft'); assert dr.status_code==200,dr.text; dr=dr.json(); assert dr['claims'] and dr['review']=='pending'
    assert client.patch(w+'/drafts/'+dr['id'],json={'expected_revision':1,'review':'accepted','response':'Reviewed encryption policy','rationale':'Checked'}).status_code==200
    assert client.post(w+'/documents/'+k+'/knowledge-approval',json={'approved':False,'owner':'Knowledge owner','rationale':'Retired'}).status_code==200
    assert client.get(w+'/drafts').json()[0]['stale']
    for fmt,magic in [('xlsx',b'PK'),('docx',b'PK'),('pdf',b'%PDF'),('zip',b'PK'),('json',b'{')]:
        result=client.get(w+'/export/'+fmt); assert result.status_code==200,result.text[:300]; assert result.content.startswith(magic)
    assert client.get(w+'/validation').json()['production_release_supported'] is False
    assert len(client.get(w+'/audit').json())>8

def test_auth_and_manual_requirement(client):
    import main
    anonymous=TestClient(main.app)
    blocked=anonymous.get('/api/workspaces')
    assert blocked.status_code==401 and blocked.headers['www-authenticate']=='Bearer'
    assert anonymous.get('/api').json()['documentation']=='/docs'
    assert anonymous.get('/openapi.json').json()['components']['securitySchemes']['LocalApiToken']['scheme']=='bearer'
    w=create(client); d=upload(client,w,'x.txt',b'Mandatory form A')['document_id']; b=client.get(w+'/documents/'+d+'/blocks').json()['items'][0]
    payload={'type':'form','category':'submission','statement':'Provide form A','mandatory':'yes','evidence':[{'block_id':b['id'],'quote':'Mandatory form A'}],'rationale':'Missed by extraction'}
    assert client.post(w+'/requirements',json=payload).status_code==200
    payload['evidence'][0]['quote']='invented'; assert client.post(w+'/requirements',json=payload).status_code==422

@pytest.mark.skipif(os.name!='nt',reason='Claude keys are saved with Windows DPAPI')
def test_claude_lifecycle_routes_extraction_analysis_and_drafting(client,monkeypatch):
    import json
    import httpx
    import main
    import model_config
    from claude import Claude
    from test_claude import events, with_transport

    key='sk-ant-test-only-not-a-real-key'
    model='claude-sonnet-5-5'
    generations=[]

    class Local(FakeModel):
        deadline=180
        def __init__(self,*args): self.client=httpx.Client()
        def close(self): self.client.close()
        def resident(self): return []

    def response(request):
        if request.headers['x-api-key']!=key:
            return httpx.Response(401,json={'error':{'message':key}})
        if request.method=='GET':
            assert request.url.path in ('/v1/models/'+model,'/v1/models/claude-opus-5-5')
            return httpx.Response(200,json={'id':request.url.path.rsplit('/',1)[-1]})
        payload=json.loads(request.content)
        assert payload['model']==model and key not in request.content.decode()
        data=json.loads(payload['messages'][0]['content'][0]['text'])
        if 'rows' in data:
            generations.append('extraction')
            return events({'items':[{'i':1,'type':'requirement','category':'security'}]})
        if 'source_blocks' in data:
            generations.append('analysis')
            block=data['source_blocks'][0]
            return events({'issues':[{'kind':'clarification','description':'Confirm control scope.',
                'requirement_ids':[r['id'] for r in data['requirements']],
                'evidence':[{'block_id':block['id'],'quote':block['text']}]}]})
        generations.append('draft')
        block=data['approved_evidence'][0]
        return events({'claims':[{'text':block['text'],'evidence':[{'block_id':block['id'],'quote':block['text']}]}]})

    monkeypatch.setattr(main,'Ollama',Local)
    monkeypatch.setattr(model_config,'Ollama',Local)
    monkeypatch.setattr(model_config,'Claude',lambda name,value,local:with_transport(Claude(name,value,local),response))
    config='/api/ai/config'
    route=config+'/claude'
    no_consent=client.post(route,json={'model':model,'api_key':key,'consent':False})
    assert no_consent.status_code==422 and key not in no_consent.text
    wrong_key=client.post(route,json={'model':model,'api_key':'wrong-secret','consent':True})
    assert wrong_key.status_code==503 and key not in wrong_key.text and 'wrong-secret' not in wrong_key.text
    assert client.get('/health').json()['provider']=='ollama'
    assert client.post(route,json={'model':'claude-opus-5-5','api_key':key,'consent':True}).status_code==200
    assert client.post(route,json={'model':model,'consent':True}).status_code==200
    assert client.get('/health').json()['model']==model
    state=client.get(config)
    assert state.json()['claude']['key_saved'] and key not in state.text
    assert key not in json.dumps(main.DB.setting('claude_configuration'))
    assert client.post(route,json={'model':'claude-opus-5-5','api_key':'invalid-replacement','consent':True}).status_code==503
    assert client.get('/health').json()['model']==model

    w=create(client)
    file=upload(client,w,'bid.txt',b'Supplier shall encrypt records.')['document_id']
    assert client.post(f'{w}/documents/{file}/extract',json={'second_pass':False}).json()['status']=='complete'
    req=client.get(w+'/requirements').json()[0]
    assert req['model']==model and req['evidence'][0]['quote']=='Supplier shall encrypt records.'
    assert client.patch(w+'/requirements/'+req['id'],json={'expected_revision':1,'review':'accepted','rationale':'Reviewed source'}).status_code==200
    second=client.post(w+'/requirements',json={'type':'clarification','category':'security','statement':'Confirm the encryption scope.',
       'mandatory':'unknown','evidence':[{k:req['evidence'][0][k] for k in ('block_id','quote')}],'rationale':'Review follow-up'}).json()
    assert client.post(w+'/issues/analyze',json={'requirement_ids':[req['id'],second['id']]}).json()['issues'][0]['model']==model
    knowledge=upload(client,w,'policy.txt',b'Our encryption policy applies to records.',role='knowledge')['document_id']
    assert client.post(f'{w}/documents/{knowledge}/knowledge-approval',json={'approved':True,'owner':'QA','rationale':'Approved text'}).status_code==200
    assert client.post(w+'/knowledge/index').json()['indexed']==1
    assert client.post(w+'/knowledge/search',json={'query':'encryption'}).json()['mode']=='hybrid'
    draft=client.post(w+'/requirements/'+req['id']+'/draft').json()
    assert draft['model']==model and draft['claims'] and draft['retrieval_mode']=='hybrid'
    assert generations==['extraction','analysis','draft']
    assert client.delete(route).json()['active_provider']=='ollama'
    assert main.DB.setting('claude_configuration') is None

def test_workspace_lifecycle_preserves_legacy_records(client):
    import main
    from store import dump
    w=create(client,'Original opportunity')
    other=create(client,'Separate opportunity')
    wid=w.rsplit('/',1)[-1]
    # Simulate a workspace written before this API added revisions.
    with main.DB.tx() as c:
        old=main.DB.workspace(c,wid)
        del old['revision']
        c.execute('UPDATE workspaces SET payload=? WHERE id=?',(dump(old),wid))
    assert 'revision' not in client.get(w).json()
    d=upload(client,w,'bid.txt',b'The supplier shall encrypt records.')['document_id']
    assert client.post(w+'/documents/'+d+'/extract',json={}).status_code==200
    assert client.patch(w,json={'title':'   '}).status_code==422
    assert client.patch(w,json={'owner':None}).status_code==422
    assert client.patch(w,json={'id':'unexpected'}).status_code==422
    for method,url in [('PATCH',w),('DELETE',w),('POST',w+'/restore')]:
        assert TestClient(main.app).request(method,url).status_code==401
    edited=client.patch(w,json={'title':' Revised opportunity ','owner':'QA','expected_revision':1}).json()
    assert edited['id']==wid and edited['title']=='Revised opportunity' and edited['revision']==2
    assert edited['created_at']==old['created_at'] and edited['event_type']==old['event_type']
    assert client.patch(w,json={'owner':'QA','expected_revision':2}).json()==edited
    assert client.patch(w,json={'owner':'Stale','expected_revision':1}).status_code==409
    assert client.delete(w,params={'expected_revision':1}).status_code==409
    removed=client.delete(w,params={'expected_revision':2}).json()
    assert removed['deleted_at'] and removed['revision']==3
    assert client.get(w).status_code==404 and client.get(w+'/documents').status_code==404
    assert client.get(w+'/requirements').status_code==404 and client.get(w+'/audit').status_code==404
    assert client.get(w+'/documents/'+d+'/original').status_code==404
    assert client.get(other).status_code==200
    assert [row['id'] for row in client.get('/api/workspaces').json()]==[other.rsplit('/',1)[-1]]
    assert client.get('/api/workspaces?deleted=true').json()==[removed]
    assert client.post(w+'/restore',params={'expected_revision':2}).status_code==409
    restored=client.post(w+'/restore',params={'expected_revision':3}).json()
    assert restored['revision']==4 and restored['deleted_at'] is None
    assert restored['status']==old['status'] and restored['owner']=='QA'
    assert client.get(w+'/documents').json()[0]['id']==d
    assert client.get(w+'/documents/'+d+'/original').content==b'The supplier shall encrypt records.'
    assert len(client.get(w+'/requirements').json())==1
    actions=[event['action'] for event in client.get(w+'/audit').json()]
    assert [action for action in actions if action.startswith('workspace_')]==[
        'workspace_created','workspace_updated','workspace_deleted','workspace_restored',
    ]
    assert client.get('/api/workspaces?deleted=true').json()==[]

def test_formula_injection():
    from main import safe_cell
    assert safe_cell(' =1+1').startswith("'")

def test_background_job_prevents_duplicate_and_reports_coverage(client,monkeypatch):
    import main
    started=threading.Event(); release=threading.Event()
    class Blocking(FakeModel):
        def generate(self,schema,task,data,**options):
            started.set()
            assert release.wait(10)
            return super().generate(schema,task,data,**options)
    monkeypatch.setattr(main,'Ollama',Blocking)
    w=create(client); document=upload(client,w,'source.txt',b'The vendor shall submit a compliance matrix.')['document_id']
    url=f'{w}/documents/{document}/extract'
    result=client.post(url,json={'background':True})
    assert result.status_code==202 and result.json()['status']=='queued'
    try:
        assert started.wait(5)
        live=client.get(w+'/runs').json()[0]
        assert live['status']=='running' and live['phase']=='first' and live['activity_stages']==['first']
        assert client.get('/health').json()['model_busy'] is True
        assert client.post(url,json={'background':True}).status_code==409
        assert client.delete(w).status_code==409
        run_id=result.json()['id']
        assert client.get(f'{w}/runs/{run_id}/coverage').json()['items'][0]['status']=='awaiting_extraction'
    finally: release.set()
    for _ in range(100):
        if client.get(w+'/runs').json()[0]['status']=='complete': break
        time.sleep(.03)
    assert client.get(f'{w}/runs/{run_id}/coverage').json()['items'][0]['status']=='classified'
    finished=client.get(w+'/runs').json()[0]
    assert finished['phase']=='finished' and finished['activity_stages']==['first','verify']
    repeated=client.post(url,json={'background':True})
    assert repeated.status_code==200 and repeated.json()['id']==run_id
    assert len(client.get(w+'/runs').json())==1 and len(client.get(w+'/requirements').json())==1


def test_checklist_api_keeps_price_basis_and_respects_review_edit(client):
    book=Workbook()
    book.active.append(['Item','Description','Unit Price'])
    book.active.append(['1','Configuration for 180 days',None])
    raw=io.BytesIO()
    book.save(raw)
    w=create(client)
    document=upload(client,w,'prices.xlsx',raw.getvalue())['document_id']
    run=client.post(f'{w}/documents/{document}/extract',json={'second_pass':True})
    assert run.status_code==200 and run.json()['status']=='complete'
    rows=client.get(w+'/requirements').json()
    assert len(rows)==1
    row=rows[0]
    assert row['checklist_status']=='actionable' and 'Provide unit price' in row['checklist_text']
    assert '180 days' in row['checklist_text'] and 'Unit Price' in row['evidence'][1]['quote']
    updated=client.patch(f"{w}/requirements/{row['id']}",json={
        'expected_revision':row['revision'],'review':'accepted','statement':'Human-reviewed wording','rationale':'Reviewed against both cited cells.'})
    assert updated.status_code==200
    revised=client.get(w+'/requirements').json()[0]
    assert revised['id']==row['id'] and revised['checklist_text'] is None and revised['evidence']==row['evidence']


def test_consolidated_requirement_keeps_distinct_terms_and_survives_supersession(client,monkeypatch):
    import main

    class Normalizer(FakeModel):
        def generate(self,schema,task,data,**options):
            if schema is Selections:
                return schema(items=[{'i':entry['i'],'type':'requirement','normalized':entry['text']}
                                     for entry in data['rows'] if not entry.get('context_only')])
            return super().generate(schema,task,data,**options)
    monkeypatch.setattr(main,'Ollama',Normalizer)
    w=create(client)
    source_a=upload(client,w,'a.txt',b'The vendor shall retain purchase records for 5 years.')['document_id']
    source_b=upload(client,w,'b.txt',b'The vendor must retain purchase records for 5 years.')['document_id']
    source_c=upload(client,w,'c.txt',b'The vendor must retain purchase records for 7 years.')['document_id']
    for document in (source_a,source_b,source_c):
        assert client.post(f'{w}/documents/{document}/extract',json={'second_pass':True}).json()['status']=='complete'
    rows=client.get(w+'/requirements').json()
    active=[row for row in rows if row['active']]
    assert len(active)==2
    merged=next(r for r in active if r['document_id']==source_a)
    assert {e['document_id'] for e in merged['evidence']}=={source_a,source_b}
    assert next(r for r in rows if r['document_id']==source_b)['consolidated_into']==merged['id']
    accepted=client.patch(w+'/requirements/'+merged['id'],json={
        'expected_revision':merged['revision'],'review':'accepted','rationale':'Reviewed both sources.'})
    assert accepted.status_code==200
    change=client.post(w+'/addenda/compare',json={
        'old_document_id':source_a,'new_document_id':source_b,'rationale':'Updated policy'}).json()
    assert client.post(w+'/addenda/'+change['id']+'/acknowledge',params={'rationale':'Verified'}).status_code==200
    assert client.post(w+'/documents/'+source_a+'/supersede',json={
        'replacement_document_id':source_b,'rationale':'Updated policy'}).status_code==200
    preserved=next(r for r in client.get(w+'/requirements').json() if r['id']==merged['id'])
    assert preserved['active'] and preserved['review']=='accepted' and preserved['document_id']==source_b
    assert [e['document_id'] for e in preserved['evidence']]==[source_b]
    assert [e['document_id'] for e in preserved['superseded_evidence']]==[source_a]

def test_addendum(client):
    w=create(client); a=upload(client,w,'old.txt',b'Provide original form.')['document_id']; b=upload(client,w,'new.txt',b'Provide revised form.',role='addendum')['document_id']
    for d in (a,b): assert client.post(w+'/documents/'+d+'/extract',json={}).status_code==200
    rs=client.get(w+'/requirements').json(); new=next(r for r in rs if r['document_id']==b)
    compare=client.post(w+'/addenda/compare',json={'old_document_id':a,'new_document_id':b,'rationale':'Revision'}).json(); assert compare['affected_requirement_ids']
    assert client.post(w+'/documents/'+a+'/supersede',json={'replacement_document_id':b,'rationale':'Replaced'}).status_code==409
    assert client.patch(w+'/requirements/'+new['id'],json={'expected_revision':1,'review':'accepted','rationale':'Reviewed'}).status_code==200
    assert client.post(w+'/addenda/'+compare['id']+'/acknowledge',params={'rationale':'Checked changes'}).status_code==200
    assert client.post(w+'/documents/'+a+'/supersede',json={'replacement_document_id':b,'rationale':'Replaced'}).status_code==200
    assert not next(r for r in client.get(w+'/requirements').json() if r['document_id']==a)['active']
