"""Targeted regression checks. These use synthetic documents and mocked LLMs, not a live quality benchmark."""
from dataclasses import asdict
import io
import json

import httpx
import pytest

from ai import ModelError, Ollama
from extraction import (Selection, Selections, Rewrite, Verdicts, check_equivalence,
                        duplicate_of, make_item, recall_targets, segments, verify_semantics)
from extraction_jobs import execute, prepare, source_coverage
from parsers import Block, parse, pdf_layout
from store import Store


def blocks(*values):
    return [{**asdict(value), 'id': str(i)} for i, value in enumerate(values)]


def test_pdf_physical_block_continuations_preserve_evidence_and_bullets():
    class Page:
        rect=type('Rect',(),{'x0':0,'width':600})()
        def get_text(self,*args,**kwargs):
            def row(text,bbox):
                return {'type':0,'bbox':bbox,'lines':[{'spans':[{'text':text,'size':11,'flags':0}]}]}
            return {'blocks':[row('• Offer assistance (“Do you need a',(90,100,500,112)),
                              row('different item?”).\n\n• Retain context.',(90,115,260,140)),
                              row('• Provide reports.',(90,143,240,155))]}
    rows,_=pdf_layout(Page())
    assert len(rows)==2
    parts=segments(blocks(*(Block('Page 1',text) for _,text,_ in rows)))
    assert 'different item?' in parts[0].text and len(parts)==3
    item,error=make_item(Selection(i=1,type='requirement',normalized='Offer assistance.'),{1:(parts[0],False)},'test')
    assert error is None and 'different item?' in item['evidence'][0]['quote']


def test_action_lead_in_and_implicit_table_rows_are_not_silently_skipped():
    parts=segments(blocks(Block('P1','Allow users to refine results:',context='Functional Requirements'),
                          Block('P2','Operations are scheduled on weekends.',kind='table',context='Operations'),
                          Block('P3','The software will provide an audit trail.',context='Introduction')))
    assert parts[0].hint=='candidate'
    assert [p.key for p in recall_targets(parts,[],[])]==['0','1','2']


def test_contextual_metric_not_submission_and_literal_examples_preserved():
    part=segments(blocks(Block('Page 1','Improve acceptance rate.',context='4. Success Metrics')))[0]
    item,error=make_item(Selection(i=1,type='evaluation',category='submission'),{1:(part,False)},'test')
    assert error is None and item['type']=='evaluation' and item['category']=='other'
    part=segments(blocks(Block('Page 2','Provide clarifying questions (“Did you mean 2 items or 3?”).')))[0]
    item,error=make_item(Selection(i=1,type='requirement',normalized='Provide clarifying questions.'),{1:(part,False)},'test')
    assert error is None and item['checklist_candidate']=='Provide clarifying questions.'
    part=segments(blocks(Block('Page 3','The response must display the exact wording (“2 days”).')))[0]
    item,error=make_item(Selection(i=1,type='requirement',normalized='The response must display the exact wording.'),{1:(part,False)},'test')
    assert error is None and 'normalization_changes_source_details' in item['verification_flags']


def test_dependent_fragment_repair_then_semantic_verification():
    parent,child=segments(blocks(Block('P1','• Provide reports based on:'),
                                  Block('P2','○ Attributes: status and time.')))
    assert parent in child.governors
    item,error=make_item(Selection(i=1,type='requirement',normalized='Attributes: status and time.'),{1:(child,False)},'test')
    assert error is None and 'normalization_required' in item['verification_flags']
    class Model:
        context=4096
        def generate(self,schema,task,data,**options):
            if schema is Rewrite:
                assert len(data['evidence'])==2
                return schema(normalized='Provide reports based on status and time.')
            assert issubclass(schema,Verdicts)
            return schema(unsupported=[])
    verify_semantics(Model(),[item],[child])
    assert item['normalized_requirement']=='Provide reports based on status and time.'
    assert 'normalization_required' not in item['verification_flags']
    assert item['evidence'][0]['quote']==child.text


def test_unclassified_candidate_requires_review_instead_of_complete(tmp_path):
    class Model:
        model='fake'; context=4096; output=1280; last_metrics={}
        def identity(self): return {self.model:'fake-digest'}
        def generate(self,schema,task,data,**options): return Selections(items=[])
    db=Store(tmp_path)
    with db.tx() as c:
        w=db.create(c,{'title':'test'})['id']
        d=db.put(c,w,'document',{'name':'input.txt','role':'bid','active':True})['id']
        db.put(c,w,'block',{**asdict(Block('Line 1','The system will export a report.')),'document_id':d})
    model=Model(); run,parts=prepare(db,w,d,model,True,lambda *_:None)
    result=execute(db,w,run,parts,model)
    assert result['status']=='partial' and result['needs_review'][0]['reason']=='unclassified_source'
    with db.tx() as c:
        assert source_coverage(db,c,w,db.get(c,w,'run',run['id']))[0]['status']=='review_required'


def test_cross_section_equivalence_requires_same_document_and_verified_scope():
    common={'type':'requirement','mandatory':'unknown','semantic_version':1,'review':'pending','document_id':'d',
            'source_actor':'supplier','uncertainty':'unverified'}
    first={**common,'normalized_requirement':'Provide electronic reports to the customer.','source_context':'Scope'}
    other={**common,'id':'old','normalized_requirement':'Provide electronic reports to the customer.','source_context':'Technical details'}
    class Model:
        def generate(self,schema,task,data,**opts):
            assert len(data)==1 and data[0]['other_section']=='Technical details'
            return schema(equivalent=[1])
    assert not check_equivalence(Model(),[first],[{**other,'document_id':'another'}])
    assert not check_equivalence(Model(),[first],[{**other,'source_actor':'operator'}])
    assert check_equivalence(Model(),[first],[other]) and first['equivalent_to']=='old'


def test_rerun_matches_verified_span_but_keeps_distinct_atomic_actions():
    statement='The supplier shall maintain records and file reports.'
    base={'statement':statement,'type':'requirement','mandatory':'yes','semantic_version':1,'source_span_id':'stable',
          'source_context':'Scope','evidence':[{'block_id':'source','locator':'Page 1','quote':statement}]}
    old={**base,'proposal_id':'old','normalized_requirement':'The supplier shall maintain records.',
         'evidence_verification':'model_supported','review':'accepted'}
    same={**base,'proposal_id':'new','checklist_candidate':'The supplier shall maintain records.'}
    distinct={**base,'proposal_id':'distinct','checklist_candidate':'The supplier shall file reports.'}
    assert duplicate_of(same,[old])[1]=='exact'
    assert duplicate_of(distinct,[old])==(None,None)


def test_ollama_errors_and_reasoning_telemetry_are_observable():
    model=Ollama(); model.client.close()
    def stream(request):
        assert json.loads(request.content)['think'] is False
        return httpx.Response(200,content='\n'.join(map(json.dumps,[
            {'done':False,'message':{'thinking':'reasoning occurred'}},
            {'done':True,'done_reason':'stop','message':{'content':'{"items":[]}'}}])))
    model.client=httpx.Client(transport=httpx.MockTransport(stream))
    try:
        assert not model.generate(Selections,'test',{'rows':[]}).items
        assert model.last_metrics['thinking_chars']>0 and model.last_metrics['thinking_requested'] is False
    finally: model.close()
    model.client=httpx.Client(transport=httpx.MockTransport(lambda request:httpx.Response(404)))
    try:
        with pytest.raises(ModelError) as error: model.generate(Selections,'test',{'rows':[]})
        assert error.value.code=='model_missing' and model.last_metrics['error']=='model_missing'
    finally: model.close()
