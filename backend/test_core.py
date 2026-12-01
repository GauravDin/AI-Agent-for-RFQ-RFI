import io, os, threading, time, zipfile
import pytest
from fastapi.testclient import TestClient
from docx import Document
from openpyxl import Workbook, load_workbook
from pptx import Presentation
from PIL import Image, ImageDraw, ImageFont
import pymupdf
from parsers import parse, unpack
from ai import Extraction, Draft, IssueList, ModelError, extract_batch, retrieve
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
        if schema is Verdicts: return Verdicts(unsupported=[])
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
        assert client.post(url,json={'background':True}).status_code==409
        assert client.delete(w).status_code==409
        run_id=result.json()['id']
        assert client.get(f'{w}/runs/{run_id}/coverage').json()['items'][0]['status']=='awaiting_extraction'
    finally: release.set()
    for _ in range(100):
        if client.get(w+'/runs').json()[0]['status']=='complete': break
        time.sleep(.03)
    assert client.get(f'{w}/runs/{run_id}/coverage').json()['items'][0]['status']=='classified'
    repeated=client.post(url,json={'background':True})
    assert repeated.status_code==200 and repeated.json()['id']==run_id
    assert len(client.get(w+'/runs').json())==1 and len(client.get(w+'/requirements').json())==1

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
