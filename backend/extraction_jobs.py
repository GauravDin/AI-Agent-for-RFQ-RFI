"""Durable extraction checkpoints. SQLite commits precede subsequent model calls."""
import logging
import os

from ai import ModelError, PROMPT_VERSION
from extraction import (CONTEXT_ONLY, GUARD, PLAN_VERSION, duplicate_of, extract_selection, needs_human_coverage, plan, possible_conflict,
                        recall_targets, segments, surrounding, verify_semantics, NON_OBLIGATIONS)
from store import Conflict, now, sha
from visual_review import inspect, render, targets

LOG=logging.getLogger(__name__)
ACTIVE={'queued','running'}


def document_blocks(db,c,w,doc):
    revision=doc.get('source_revision',1)
    return [b for b in db.for_document(c,w,'block',doc['id']) if b.get('source_revision',1)==revision]


def prepare(db,w,d,model,second_pass,invalidate):
    digest=model.identity().get(model.model)
    if not digest: raise ModelError('Download and activate a local model in AI Configuration','model_missing')
    with db.tx() as c:
        doc=db.get(c,w,'document',d)
        if not doc['active'] or doc['role']=='knowledge': raise Conflict('Extract active bid or addendum documents only')
        config={'model':model.model,'digest':digest,'context':model.context,'output':model.output,'plan_version':PLAN_VERSION,
                'prompt_version':PROMPT_VERSION,'second_pass':second_pass,'reasoning':os.getenv('RFP_REASONING','auto'),
                'source_revision':doc.get('source_revision',1),'visual':os.getenv('RFP_VISUAL_REVIEW','auto'),
                'visual_pages':os.getenv('RFP_VISUAL_PAGES','1')}
        history=db.for_document(c,w,'run',d)
        old=next((r for r in reversed(history) if r.get('config')==config),None)
        if old and (old['status']=='complete' or (old['status']=='partial' and not old.get('failed_batches'))): return old,None
        bs=document_blocks(db,c,w,doc)
        if not bs: raise Conflict('No readable source blocks; review the parser warnings')
        parts=segments(bs)
        if not parts: raise Conflict('No readable source segments')
        for stale in history:
            if stale['status'] in ACTIVE and (not old or stale['id']!=old['id']):
                db.put(c,w,'run',{**stale,'status':'interrupted','finished_at':now()},stale['id'])
        if old:
            states=old['batches']
            for batch in states:
                batch.pop('exhausted',None)
                batch.pop('failure',None)
            run={**old,'status':'queued','failed_batches':[],'resumes':old.get('resumes',0)+1,'finished_at':None}
        else:
            states=[{'key':str(i),'segments':group,'phase':'first'} for i,group in enumerate(plan(parts,model.context,model.output))]
            run={'document_id':d,'status':'queued','model':model.model,'digest':digest,'prompt_version':PROMPT_VERSION,
                 'config':config,'second_pass':second_pass,'batches':states,'batch_count':len(states),'processed_batches':0,
                 'failed_batches':[],'rejected':[],'created_requirements':0,'source_blocks':len(bs),'source_segments':len(parts),
                 'accounted_blocks':0,'accounted_segments':0,'started_at':now(),'metrics':[],'resumes':0,'needs_review':[],
                 'suppressed_duplicates':0,'possible_duplicates':0,'duplicate_notes':[],
                 'visual_targets':targets(doc,bs) if second_pass else [],'visual_review':[],
                 'source_map':[{'segment':p.key,'block_id':p.block_id,'locator':p.locator,'hint':p.hint} for p in parts]}
        run=db.put(c,w,'run',run,old['id'] if old else None)
        db.put(c,w,'document',{**doc,'extraction_status':'queued'},d)
        invalidate(c,w,'extraction_resumed' if old else 'extraction_started')
        db.log(c,w,'extraction_resumed' if old else 'extraction_started',{'run_id':run['id'],'document_id':d,'model':model.model})
        return run,parts


def public_run(run):
    return {k:v for k,v in run.items() if k not in ('batches','config','source_map','visual_targets')}


def store_items(db,c,w,run,items):
    d=run['document_id']
    if not items: return
    existing=[r for r in db.for_document(c,w,'requirement',d) if r.get('active',True)]
    current=db.get(c,w,'document',d); related=[]
    for doc in db.list(c,w,'document'):
        if doc['id']==d or not doc.get('active',True) or doc.get('role')=='knowledge': continue
        if current.get('role')=='addendum' or doc.get('role')=='addendum':
            related.extend(r for r in db.for_document(c,w,'requirement',doc['id']) if r.get('active',True))
    for item in items:
        item={**item,'evidence':[{**e,'document_id':d} for e in item['evidence']]}
        dup,kind=duplicate_of(item,existing)
        if kind in ('exact','semantic'):
            run['suppressed_duplicates']=run.get('suppressed_duplicates',0)+1
            disagreement=any(dup.get(key)!=item.get(key) for key in ('type','mandatory'))
            if disagreement and len(run.setdefault('duplicate_notes',[]))<250:
                run['duplicate_notes'].append({'retained_requirement_id':dup['id'],
                     'source_block_id':item['evidence'][0]['block_id'],'retained_type':dup.get('type'),'candidate_type':item['type'],
                     'retained_mandatory':dup.get('mandatory'),'candidate_mandatory':item['mandatory']})
                if dup.get('model') and dup.get('review')=='pending' and dup.get('revision')==1 and not dup.get('rationale'):
                    flags=list(dict.fromkeys([*dup.get('verification_flags',[]),'classification_disagreement']))
                    db.put(c,w,'requirement',{**dup,'verification_flags':flags,'uncertainty':'review_required'},dup['id'])
            continue
        if kind=='possible':
            run['possible_duplicates']=run.get('possible_duplicates',0)+1
            item.update(possible_duplicate_of=dup['id'],uncertainty='review_required')
            item['verification_flags']=[*item['verification_flags'],'possible_duplicate']
        conflict=possible_conflict(item,existing) if item['type'] not in NON_OBLIGATIONS else None
        if not conflict and related and item['type'] not in NON_OBLIGATIONS:
            conflict=possible_conflict(item,related)
            if conflict: item['verification_flags']=[*item['verification_flags'],'possible_addendum_conflict']
        if conflict:
            item.update(possible_conflict_with=conflict,uncertainty='review_required')
            item['verification_flags']=[*item['verification_flags'],'possible_numeric_or_condition_conflict']
        fp=sha((d+'|'+item['type']+'|'+item['statement']+'|'+str([(e['block_id'],e['quote']) for e in item['evidence']])).encode())
        row=db.put(c,w,'requirement',{**item,'document_id':d,'run_id':run['id'],'fingerprint':fp,'revision':1,'active':True})
        existing.append(row); run['created_requirements']+=1


def persist(db,w,run,parts,items=(),patch_verified=()):
    with db.tx() as c:
        doc=db.get(c,w,'document',run['document_id'])
        if not doc['active']: raise Conflict('Document superseded during extraction')
        store_items(db,c,w,run,items)
        if patch_verified:
            by_key={(item['source_segment'],item['statement'],item['type']):item for item in patch_verified}
            for record in db.for_document(c,w,'requirement',doc['id']):
                if record.get('run_id')!=run['id'] or record['review']!='pending' or record['revision']!=1: continue
                item=by_key.get((record.get('source_segment'),record['statement'],record['type']))
                if item:
                    flags=list(dict.fromkeys([*record.get('verification_flags',[]),*item['verification_flags']]))
                    db.put(c,w,'requirement',{**record,'evidence_verification':item['evidence_verification'],'verification_flags':flags,
                           'uncertainty':'review_required' if flags else record['uncertainty']},record['id'])
        accounted={key for batch in run['batches'] if batch['phase']!='first' for key in batch['segments']}
        missing_blocks={p.block_id for p in parts if p.key not in accounted}
        run.update(batch_count=len(run['batches']),processed_batches=sum(b['phase']=='done' for b in run['batches']),
                   accounted_segments=len(accounted),accounted_blocks=run['source_blocks']-len(missing_blocks))
        db.put(c,w,'run',run,run['id'])


def retain_metrics(run,model,stage):
    if model.last_metrics: run['metrics'].append({**model.last_metrics,'stage':stage})


def review_visual_regions(db,w,run,parts,model):
    requested=run.get('visual_targets',[])
    if not requested: return
    completed=run.setdefault('visual_review',[])
    pending=[region for region in requested if not any(r['index']==region['index'] for r in completed)]
    if not pending: return
    with db.tx() as c: doc=db.get(c,w,'document',run['document_id'])
    run['phase']='visual'
    persist(db,w,run,parts)
    capability_error=None
    try: capable=model.supports_vision()
    except ModelError as error:
        capable=False; capability_error=error.code
    if capable: raw=db.blob(doc['sha256']).read_bytes()
    for region in pending:
        finding={**region,'state':'unavailable','review':True,'regions':[]}
        if not capable: finding['reason']=capability_error or 'selected_model_has_no_vision'
        else:
            model.last_metrics={}
            try:
                finding.update(inspect(model,render(doc['name'],raw,region['index'])),state='inspected')
                retain_metrics(run,model,'visual')
            except (ModelError,IndexError,ValueError,RuntimeError,OSError) as error:
                finding.update(state='failed',reason=getattr(error,'code',type(error).__name__))
        completed.append(finding)
        persist(db,w,run,parts)


def selection(model,parts,keys,*,recall=False):
    model.last_metrics={}
    primary=[parts[int(i)] for i in keys]
    reason=recall and os.getenv('RFP_REASONING','auto')=='auto' and len(keys)<=2 and any(len(p.text)>180 and GUARD.search(p.text) for p in primary)
    last=None
    for attempt in range(2):
        try:
            return extract_selection(model,primary,surrounding(parts,keys) if attempt==0 else (),recall=recall,reason=reason and attempt==0)
        except ModelError as error:
            last=error
            if error.code in ('configuration','unavailable','model_missing') or (len(keys)>1 and error.code in ('context_budget','truncated')): break
    raise last


def step(db,w,run,parts,model,batch):
    keys=batch['segments']; phase=batch['phase']; primary=[parts[int(i)] for i in keys]
    if phase=='first':
        items,bad=selection(model,parts,keys)
        retain_metrics(run,model,phase)
        batch['items']=items; batch['rejected']=bad
        targets=recall_targets(primary,items,bad) if run['second_pass'] else []
        batch['recall']=[{'segments':[p.key for p in targets[n:n+4]]} for n in range(0,len(targets),4)]
        batch['phase']='recall'; run['phase']='recall'
        persist(db,w,run,parts,items)
        return
    if phase=='recall':
        chunks=batch['recall']; n=0
        while n<len(chunks):
            chunk=chunks[n]; scope=chunk['segments']
            if chunk.get('done'):
                n+=1; continue
            try: items,bad=selection(model,parts,scope,recall=True)
            except ModelError as error:
                if len(scope)<2 or error.code not in ('truncated','context_budget','schema_error','empty_output','deadline','timeout'): raise
                mid=len(scope)//2
                chunks[n:n+1]=[{'segments':scope[:mid]},{'segments':scope[mid:]}]
                persist(db,w,run,parts)
                continue
            retain_metrics(run,model,phase)
            batch['items'].extend(items); batch['rejected'].extend(bad); chunk['done']=True
            persist(db,w,run,parts,items)
            n+=1
        batch['phase']='verify'; run['phase']='verify'
        persist(db,w,run,parts)
        return
    items=batch['items']
    if run['second_pass']:
        verify_semantics(model,items,primary)
    covered={item['source_segment'] for item in items}
    for p in primary:
        if p.key not in covered and needs_human_coverage(p):
            run['needs_review'].append({'block_id':p.block_id,'locator':p.locator,'reason':'unresolved_obligation_signal'})
    run['rejected'].extend({'batch':batch['key'],**item} for item in batch['rejected'])
    batch['phase']='done'
    batch['classified']=sorted(covered,key=int)
    batch.pop('items'); batch.pop('rejected'); batch.pop('recall')
    persist(db,w,run,parts,patch_verified=items)


def execute(db,w,run,parts,model):
    run['status']='running'
    try:
        with db.tx() as c:
            doc=db.get(c,w,'document',run['document_id'])
            db.put(c,w,'document',{**doc,'extraction_status':'running'},doc['id'])
            db.put(c,w,'run',run,run['id'])
        review_visual_regions(db,w,run,parts,model)
        cursor=0
        while cursor<len(run['batches']):
            batch=run['batches'][cursor]; keys=batch['segments']; run['phase']=batch['phase']
            if batch['phase']=='done' or batch.get('exhausted'):
                cursor+=1; continue
            try: step(db,w,run,parts,model,batch)
            except ModelError as error:
                retain_metrics(run,model,batch['phase'])
                if batch['phase']=='first' and len(keys)>1 and error.code in {'truncated','context_budget','schema_error','empty_output','deadline','timeout'}:
                    mid=len(keys)//2
                    run['batches'][cursor:cursor+1]=[{'key':f"{batch['key']}.{i}",'segments':group,'phase':'first'}
                                                    for i,group in enumerate((keys[:mid],keys[mid:]),1)]
                else:
                    batch['exhausted']=True
                    failure={'batch':batch['key'],'stage':batch['phase'],'code':error.code,'reason':str(error),
                             'block_ids':list(dict.fromkeys(parts[int(key)].block_id for key in keys))}
                    batch['failure']=failure; run['failed_batches'].append(failure)
                persist(db,w,run,parts)
        if run['failed_batches'] and not run['accounted_segments']: status='failed'
        elif run['failed_batches'] or run['rejected'] or run['needs_review'] or any(r['review'] for r in run.get('visual_review',[])): status='partial'
        else: status='complete'
    except Exception:
        LOG.exception('Extraction interrupted run=%s',run['id'])
        with db.tx() as c: run=db.get(c,w,'run',run['id'])
        status='interrupted'
    run.update(status=status,phase='finished',finished_at=now())
    with db.tx() as c:
        doc=db.get(c,w,'document',run['document_id'])
        if doc['active']: db.put(c,w,'document',{**doc,'extraction_status':status},doc['id'])
        run=db.put(c,w,'run',run,run['id'])
        db.log(c,w,'extraction_finished',{'run_id':run['id'],'status':status,'accounted_blocks':run['accounted_blocks'],
                                       'source_blocks':run['source_blocks'],'created_requirements':run['created_requirements']})
    return public_run(run)


def recover(db):
    with db.tx() as c:
        for w in db.workspaces(c):
            for run in db.list(c,w['id'],'run'):
                if run['status'] not in ACTIVE: continue
                db.put(c,w['id'],'run',{**run,'status':'interrupted','finished_at':now()},run['id'])
                doc=db.get(c,w['id'],'document',run['document_id'])
                if doc['extraction_status'] in ACTIVE:
                    db.put(c,w['id'],'document',{**doc,'extraction_status':'interrupted'},doc['id'])


def source_coverage(db,c,w,run):
    if 'batches' not in run: return []
    parts=run.get('source_map')
    if parts is None:
        if run['config']['plan_version']!=PLAN_VERSION: return []
        doc=db.get(c,w,'document',run['document_id'])
        revision=run['config']['source_revision']
        parts=[{'segment':p.key,'block_id':p.block_id,'locator':p.locator,'hint':p.hint}
               for p in segments(document_blocks(db,c,w,{**doc,'source_revision':revision}))]
    by_key={key:b for b in run['batches'] for key in b['segments']}
    flagged={item['block_id'] for item in run['needs_review']}
    rows=[]
    for part in parts:
        batch=by_key.get(part['segment'],{})
        if batch.get('failure'): status='review_required' if batch['phase']!='first' else 'failed'
        elif batch.get('phase') in ('recall','verify'): status='first_pass_saved'
        elif batch.get('phase')!='done': status='awaiting_extraction'
        elif part['block_id'] in flagged: status='review_required'
        elif part['hint'] in CONTEXT_ONLY: status='context_only'
        elif part['segment'] in batch.get('classified',[]): status='classified'
        else: status='no_fact_extracted'
        rows.append({**part,'status':status})
    return rows
