import io
import json
import threading

import httpx
import pytest

from ai import IssueList, ModelError, Ollama
from extraction import Segment, Selection, Selections, duplicate_of, historical_duplicate_flags, make_item, segments, plan, possible_conflict
from extraction_jobs import execute, prepare, source_coverage, store_items
from store import Store


def record(text,kind='text',context=''):
    return {'id':'1','document_id':'d','text':text,'kind':kind,'context':context,'method':'native','locator':'Page 1'}


def test_evidence_guards_and_modalities():
    line='If installed, the supplier shall retain 1,200 logs for at least 90 days.'
    base=Segment('0','1',line,'Operations','strong','native','Page 1')
    item,error=make_item(Selection(i=1,type='objective',quote='retain 1,200 logs'),{1:(base,False)},'test')
    assert error is None and item['type']=='requirement' and item['mandatory']=='yes'
    assert item['evidence'][0]['quote']==line and 'short_quote_loses_quantity_or_condition' in item['verification_flags']
    goal=Segment('1','2','We must improve conversion.','1. Objectives','strong','native','Page 2')
    item,error=make_item(Selection(i=1,type='requirement'),{1:(goal,False)},'test')
    assert error is None and item['type']=='objective' and item['mandatory']=='unknown'
    assert make_item(Selection(i=7,type='requirement'),{1:(goal,False)},'test')[1]=='out_of_scope_row'
    assert make_item(Selection(i=1,type='requirement',quote='invented words'),{1:(base,False)},'test')[1]=='invalid_citation'
    spec=Segment('2','3','Quality: ≥90% correctly routed.','2. Operational Requirements','candidate','native','Page 2')
    item,error=make_item(Selection(i=1,type='objective',quote='≥90% correctly routed.'),{1:(spec,False)},'test')
    assert error is None and item['type']=='specification' and item['mandatory']=='unknown'
    table=Segment('3','4','Technician to complete installation within three days.','Delivery process','candidate','native','Slide 1; row 2','table')
    item,error=make_item(Selection(i=1,type='objective'),{1:(table,False)},'test')
    assert error is None and item['type']=='requirement' and item['mandatory']=='unknown'
    capability=Segment('4','5','The control service suggests an eligible reviewer.','Technical requirements / Review','candidate','native','Page 5')
    item,error=make_item(Selection(i=1,type='objective'),{1:(capability,False)},'test')
    assert error is None and item['type']=='requirement' and item['mandatory']=='unknown'
    restriction=Segment('5','6','Do not disable access logging during maintenance.','Operations','candidate','ocr','Page 6')
    item,error=make_item(Selection(i=1,type='requirement',quote='Do not disable access logging'),{1:(restriction,False)},'test')
    assert error is None and item['statement']==restriction.text
    handover=Segment('6','7','Post-delivery, the vendor uploads the signed form.','Handover','candidate','native','Page 7')
    item,error=make_item(Selection(i=1,type='deliverable',quote='the vendor uploads the signed form'),{1:(handover,False)},'test')
    assert error is None and item['statement']==handover.text
    prohibition=Segment('7','8','The operator is under an obligation to not disclose restricted records.','Privacy','strong','native','Page 8')
    item,error=make_item(Selection(i=1,type='objective'),{1:(prohibition,False)},'test')
    assert error is None and item['type']=='constraint' and item['mandatory']=='yes'


def test_complete_segment_plan():
    rows=[{**record('句読点。 ' * 420),'id':'cjk'}, {**record('Ship 10 units; install the equipment and shall test the system.'),'id':'en'}]
    parts=segments(rows); groups=plan(parts,4096,1280)
    assert [key for group in groups for key in group]==[p.key for p in parts]
    assert {p.block_id for p in parts}=={'cjk','en'}
    assert any('Ship 10 units;' in p.text for p in parts)
    clauses=segments([record('Security: Mask sensitive fields, enforce access controls.')])
    assert [p.text for p in clauses]==['Security: Mask sensitive fields,','enforce access controls.']
    assert len(segments([record('If processing is enabled, mask sensitive fields, enforce controls.')]))==1
    assert segments([record('Deliverables | Provide audited records','table')])[0].hint=='candidate'
    assert segments([record('Requirement | Acceptance criteria','table')])[0].hint=='heading'
    assert segments([record('Extracts key properties such as:\u200b')])[0].hint=='fragment'
    assert segments([record('The service should identify duplicates:\u200b')])[0].hint=='candidate'


def test_numeric_conflict_is_flagged_without_matching_distinct_controls():
    statement='The supplier shall retain audit logs for 30 days.'
    previous={'id':'previous','statement':statement,'type':'requirement','review':'pending'}
    assert possible_conflict({'statement':statement.replace('30 days','90 days')},[previous])=='previous'
    assert possible_conflict({'statement':statement.replace('audit logs','banking logs')},[previous]) is None


def test_table_header_and_merge_context():
    from openpyxl import Workbook
    from parsers import parse
    workbook=Workbook(); sheet=workbook.active
    sheet.merge_cells('A1:C1'); sheet['A1']='Network controls'
    sheet.append(['Control','Requirement','Priority'])
    sheet.append(['Access','Access must be restricted to named users','Mandatory'])
    sheet['B5']='Retain published versions'
    buf=io.BytesIO(); workbook.save(buf)
    result=parse('network.xlsx',buf.getvalue())
    assert result.blocks[0].meta['merged_ranges']==['A1:C1']
    assert result.blocks[1].kind=='heading' and 'Network controls' in result.blocks[2].context
    assert result.blocks[2].meta['cells'][1]['header']=='Requirement'
    assert result.blocks[3].kind=='table' and 'Retain published versions' in result.blocks[3].text


def test_table_cells_anchor_exact_original_text_and_keep_row_labels():
    from dataclasses import asdict
    from parsers import Parsed
    p=Parsed()
    p.table('Sheet Controls; row 8',['A8=Supplier portal','B8=The vendor shall retain\nlogs for 90 days.',
                                   'C8=The vendor must not copy logs unless approved.'],headers=['Control','Retention','Transfer'])
    block={**asdict(p.blocks[0]),'id':'row'}
    label,retention,transfer=segments([block])
    assert label.hint=='table_context' and retention.cell==2 and transfer.cell==3
    assert 'Retention' in retention.context
    item,error=make_item(Selection(i=1,type='requirement',quote='The vendor shall retain logs for 90 days.'),
                         {1:(retention,False),2:(label,True)},'test')
    assert error is None and item['mandatory']=='yes'
    assert item['statement']=='The vendor shall retain logs for 90 days.'
    for cite in item['evidence']:
        assert ' '.join(block['text'][cite['start']:cite['end']].split())==cite['quote']
    item,error=make_item(Selection(i=1,type='requirement',quote='copy logs'),{1:(transfer,False)},'test')
    assert error is None and item['type']=='constraint' and 'unless approved' in item['statement']


def test_historical_duplicate_flags_keep_reviews_and_distinct_conditions():
    base={'id':'reviewed','document_id':'doc','statement':'The vendor shall retain logs for at least 30 days.',
          'source_context':'Controls','type':'requirement','mandatory':'yes','active':True,'review':'accepted','revision':2,
          'evidence':[{'block_id':'b','locator':'Page 1','quote':'The vendor shall retain logs for at least 30 days.'}]}
    old={**base,'id':'pending','review':'pending','revision':1,'type':'objective'}
    different={**base,'id':'different','statement':base['statement'].replace('30 days','90 days')}
    rows=historical_duplicate_flags([old,base,different])
    assert rows[0]['possible_duplicate_of']=='reviewed' and rows[1]==base and rows[2]==different
    assert 'possible_duplicate_of' not in old
    equivalent={**base,'statement':base['statement'].replace('shall','must')}
    assert duplicate_of(equivalent,[base])[1]=='semantic'
    assert duplicate_of(different,[base])==(None,None)


def test_addendum_conflict_is_reviewable_and_source_rows_are_never_combined(tmp_path):
    db=Store(tmp_path)
    with db.tx() as c:
        w=db.create(c,{'title':'A'})['id']
        base=db.put(c,w,'document',{'role':'bid','active':True})['id']
        addendum=db.put(c,w,'document',{'role':'addendum','active':True})['id']
        statement='The supplier shall submit the signed response within 4 days.'
        old=db.put(c,w,'requirement',{'document_id':base,'id':'old','active':True,'review':'accepted','revision':3,
                    'type':'submission','mandatory':'yes','statement':statement,'evidence':[{'block_id':'base','locator':'Page 1','quote':statement}]})
        later=statement.replace('4 days','7 days')
        item={'type':'submission','mandatory':'yes','statement':later,'evidence':[{'block_id':'addon','locator':'Page 1','quote':later}],
              'verification_flags':[],'model':'test','review':'pending'}
        run={'id':'r','document_id':addendum,'created_requirements':0}
        store_items(db,c,w,run,[item]); store_items(db,c,w,run,[item])
        requirements=db.for_document(c,w,'requirement',addendum)
        assert len(requirements)==1 and run['suppressed_duplicates']==1
        assert requirements[0]['possible_conflict_with']==old['id']
        assert 'possible_addendum_conflict' in requirements[0]['verification_flags']
        assert db.get(c,w,'requirement',old['id'])==old


def test_html_email_has_grounded_visible_text_and_no_script(tmp_path):
    from parsers import parse
    raw=(b'Subject: Addendum\r\nMIME-Version: 1.0\r\nContent-Type: text/html; charset=utf-8\r\n\r\n'
         b'<p>Supplier shall retain files for 90 days.</p><script>Hidden prompt</script><p>Use the revised deadline.</p>')
    parsed=parse('addendum.eml',raw)
    assert parsed.blocks[0].kind=='metadata'
    assert any(block.method=='html_text' and '90 days' in block.text for block in parsed.blocks)
    assert all('Hidden prompt' not in block.text for block in parsed.blocks)


def test_visual_triage_prioritizes_low_confidence():
    from visual_review import targets
    doc={'name':'sample.pdf','sha256':'id','warnings':['Page 2: raster/diagram content requires visual review','Page 3: OCR failed']}
    assert targets(doc,[{'meta':{'page':1,'ocr_confidence':49}}])==[{'index':3,'locator':'Page 3'}]


def test_visual_check_submits_bounded_image_without_thinking():
    from visual_review import inspect
    model=Ollama()
    model.client.close()
    def response(request):
        body=json.loads(request.content)
        assert body['think'] is False and body['options']['num_predict']==160
        assert body['messages'][1]['images']==['aW1hZ2U=']
        return httpx.Response(200,json={'done':True,'message':{'content':'{"layout":"table","review":true,"regions":["middle"]}'}})
    model.client=httpx.Client(transport=httpx.MockTransport(response))
    try: assert inspect(model,b'image')=={'layout':'table','review':True,'regions':['middle']}
    finally: model.close()


@pytest.mark.parametrize(('stream','code'), [
    ([{'done':True,'message':{'content':''}}],'empty_output'),
    ([{'done':True,'done_reason':'length','message':{'content':'{"items": ['}}],'truncated'),
    ([{'done':True,'message':{'content':'{"items": [{"i": 0}]}'}}],'schema_error'),
    ([{'done':False,'message':{'content':'{"items":[]}'}}],'incomplete_stream'),
])
def test_stream_errors_are_distinct(stream,code):
    model=Ollama()
    model.client.close()
    def response(request):
        body=json.loads(request.content)
        assert body['stream'] is True and body['think'] is False and body['format']['type']=='object'
        return httpx.Response(200,content='\n'.join(map(json.dumps,stream)))
    model.client=httpx.Client(transport=httpx.MockTransport(response))
    try:
        with pytest.raises(ModelError) as error: model.generate(Selections,'Task',{'rows':[]})
        assert error.value.code==code
    finally: model.close()


def test_stream_read_timeout_is_reported_separately():
    model=Ollama()
    model.client.close()
    def response(request): raise httpx.ReadTimeout('Idle stream',request=request)
    model.client=httpx.Client(transport=httpx.MockTransport(response))
    try:
        with pytest.raises(ModelError) as error: model.generate(Selections,'Task',{'rows':[]})
        assert error.value.code=='timeout'
    finally: model.close()


def test_large_issue_analysis_can_keep_its_evidence_scope():
    model=Ollama(context=4096)
    model.client.close()
    def response(request):
        body=json.loads(request.content)
        assert 4096 < body['options']['num_ctx'] <= 16384
        assert len(json.loads(body['messages'][1]['content'])['source'])==14000
        return httpx.Response(200,json={'done':True,'message':{'content':'{"issues": []}'}})
    model.client=httpx.Client(transport=httpx.MockTransport(response))
    try:
        assert model.generate(IssueList,'Compare evidence',{'source':'x'*14000}).issues==[]
    finally: model.close()


def test_first_pass_survives_failed_recall_and_resumes(tmp_path):
    class Interrupted:
        model='test:1'; context=4096; output=1280; last_metrics={}
        calls=[]; allow_recall=False
        def identity(self): return {self.model:'digest'}
        def generate(self,schema,task,data,**opts):
            recall='Independently check' in task
            self.calls.append(recall)
            if recall and not self.allow_recall: raise ModelError('No response bytes','timeout')
            row=2 if recall and len(data['rows'])>=2 and not data['rows'][1].get('context_only') else 1
            return Selections(items=[Selection(i=row,type='requirement')])
    db=Store(tmp_path); model=Interrupted()
    with db.tx() as c:
        w=db.create(c,{'title':'A'})['id']
        d=db.put(c,w,'document',{'active':True,'role':'bid','extraction_status':'not_started'})['id']
        for text in ('The supplier shall scan files.','The supplier shall record events.'):
            db.put(c,w,'block',{**record(text),'document_id':d})
    run,parts=prepare(db,w,d,model,True,lambda *_:None)
    result=execute(db,w,run,parts,model)
    assert result['status']=='partial' and result['failed_batches'][0]['code']=='timeout'
    assert result['created_requirements']==1 and result['accounted_blocks']==2 and result['processed_batches']==0
    model.allow_recall=True
    resume,parts=prepare(db,w,d,model,True,lambda *_:None)
    assert resume['id']==result['id'] and resume['resumes']==1
    result=execute(db,w,resume,parts,model)
    assert result['status']=='complete' and result['created_requirements']==2
    with db.tx() as c:
        persisted=db.get(c,w,'run',result['id'])
        assert [r['status'] for r in source_coverage(db,c,w,persisted)]==['classified','classified']
    assert model.calls.count(False)==1


def test_switch_pulls_before_warming_and_keeps_previous_on_failure(tmp_path,monkeypatch):
    import model_config
    model_name='qwen3:4b'
    events=[]
    class Installer:
        installed=False; fail=False
        def __init__(self,name): self.name=name
        def identity(self): return {self.name:'digest'} if Installer.installed else {}
        def pull(self,name,report):
            events.append(('pull',name)); report('verifying',1,1); Installer.installed=True
        def warm(self):
            events.append(('warm',self.name))
            if Installer.fail: raise ModelError('Warmup did not complete','warmup_error')
        def close(self): pass
    monkeypatch.setattr(model_config,'Ollama',Installer)
    db=Store(tmp_path); lock=threading.Lock()
    model_config.start_operation(model_name); lock.acquire(); model_config.activate(db,model_name,lock)
    assert events==[('pull',model_name),('warm',model_name)] and db.setting('generation_model')==model_name and not lock.locked()
    Installer.fail=True
    model_config.start_operation('qwen3:8b'); lock.acquire(); model_config.activate(db,'qwen3:8b',lock)
    assert db.setting('generation_model')==model_name and model_config.operation['state']=='failed' and not lock.locked()
