"""Durable extraction checkpoints. SQLite commits precede subsequent model calls."""
import logging
import os

from ai import ModelError, PROMPT_VERSION
from extraction import (CONTEXT_ONLY, GUARD, PLAN_VERSION, check_equivalence, complete_explanations, consolidation_key, duplicate_of, equivalence_compatible, extract_selection, needs_human_coverage, plan, possible_conflict,
                        recall_targets, requirement_needs_review, segments, surrounding, verify_semantics, NON_OBLIGATIONS)
from store import Conflict, now, sha
from visual_review import inspect, render, targets

LOG=logging.getLogger(__name__)
ACTIVE={'queued','running'}
SPLITTABLE_ERRORS={'truncated','context_budget','schema_error','empty_output','deadline','timeout','incomplete_stream','stream_error'}


def document_blocks(db,c,w,doc):
    revision=doc.get('source_revision',1)
    return [b for b in db.for_document(c,w,'block',doc['id']) if b.get('source_revision',1)==revision]


def prepare(db,w,d,model,second_pass,invalidate):
    digest=model.identity().get(model.model)
    if not digest: raise ModelError('Activate a generation model in AI Configuration','model_missing')
    with db.tx() as c:
        doc=db.get(c,w,'document',d)
        if not doc['active'] or doc['role']=='knowledge': raise Conflict('Extract active bid or addendum documents only')
        config={'model':model.model,'digest':digest,'context':model.context,'output':model.output,'plan_version':PLAN_VERSION,
                'prompt_version':PROMPT_VERSION,'second_pass':second_pass,'reasoning':os.getenv('RFP_REASONING','auto'),
                'source_revision':doc.get('source_revision',1),'role':doc['role'],'visual':os.getenv('RFP_VISUAL_REVIEW','auto'),
                'visual_pages':os.getenv('RFP_VISUAL_PAGES','1')}
        history=db.for_document(c,w,'run',d)
        old=next((r for r in reversed(history) if r.get('config')==config),None)
        rejected_batches={row['batch'] for row in old.get('rejected',())} if old else set()
        if old and (old['status']=='complete' or (
                old['status']=='partial' and not old.get('failed_batches') and not rejected_batches)):
            return old,None
        bs=document_blocks(db,c,w,doc)
        if not bs: raise Conflict('No readable source blocks; review the parser warnings')
        parts=segments(bs)
        if not parts: raise Conflict('No readable source segments')
        for stale in history:
            if stale['status'] in ACTIVE and (not old or stale['id']!=old['id']):
                db.put(c,w,'run',{**stale,'status':'interrupted','finished_at':now()},stale['id'])
        if old:
            states=old['batches']
            retry_segments=set()
            for batch in states:
                batch.pop('exhausted',None)
                batch.pop('failure',None)
                if batch['phase']=='done' and batch['key'] in rejected_batches:
                    retry_segments.update(batch['segments'])
                    keys,key=batch['segments'],batch['key']
                    batch.clear()
                    batch.update(key=key,segments=keys,phase='first')
            retried={batch['key'] for batch in states if batch['phase']=='first'}
            run={**old,'status':'queued','failed_batches':[],'resumes':old.get('resumes',0)+1,'finished_at':None,
                 'rejected':[item for item in old['rejected'] if item['batch'] not in retried],
                 'needs_review':[item for item in old['needs_review'] if item.get('segment') not in retry_segments],
                 'source_text_fallbacks':[key for key in old.get('source_text_fallbacks',()) if key not in retry_segments]}
            run['phase']=next((batch['phase'] for batch in states if batch['phase']!='done'),'first')
            refresh_progress(run,parts)
        else:
            states=[{'key':str(i),'segments':group,'phase':'first'} for i,group in enumerate(plan(parts,model.context,model.output))]
            run={'document_id':d,'status':'queued','model':model.model,'digest':digest,'prompt_version':PROMPT_VERSION,
                 'config':config,'second_pass':second_pass,'batches':states,'batch_count':len(states),'processed_batches':0,
                 'failed_batches':[],'rejected':[],'created_requirements':0,'source_blocks':len(bs),'source_segments':len(parts),
                 'accounted_blocks':0,'accounted_segments':0,'started_at':now(),'metrics':[],'resumes':0,'needs_review':[],
                 'suppressed_duplicates':0,'possible_duplicates':0,'duplicate_notes':[],
                 'visual_targets':targets(doc,bs) if second_pass else [],'visual_review':[],
                 'source_map':[{'segment':p.key,'span_id':p.span_id,'block_id':p.block_id,'locator':p.locator,'hint':p.hint} for p in parts]}
        run=db.put(c,w,'run',run,old['id'] if old else None)
        db.put(c,w,'document',{**doc,'extraction_status':'queued'},d)
        invalidate(c,w,'extraction_resumed' if old else 'extraction_started')
        db.log(c,w,'extraction_resumed' if old else 'extraction_started',{'run_id':run['id'],'document_id':d,'model':model.model})
        return run,parts


def public_run(run):
    return {**{k:v for k,v in run.items() if k not in ('batches','config','source_map','visual_targets')},
            'plan_version':run.get('config',{}).get('plan_version'),
            'activity_stages':recorded_activity(run)}


def recorded_activity(run):
    if 'activity_stages' in run: return run['activity_stages']
    return list(dict.fromkeys(m['stage'] for m in run.get('metrics',[]) if 'stage' in m))


def combine_evidence(first, second):
    """Keep each exact source location, including repeated wording at different locations."""
    positions={}
    for citation in (*first,*second):
        key=tuple(citation.get(k) for k in ('document_id','block_id','start','end','column','quote'))
        positions.setdefault(key,citation)
    return list(positions.values())


def consolidate(db,c,w,run,updated):
    if not updated:
        return
    candidates={row['id']:row for row in updated}
    active=[row for row in db.list(c,w,'requirement') if row['active']]
    referenced={item['requirement_id'] for kind in ('task','clarification','draft') for item in db.list(c,w,kind) if item.get('requirement_id')}
    referenced.update(r for item in db.list(c,w,'issue') for r in item.get('requirement_ids',[]))
    groups={}
    by_id={row['id']:row for row in active}
    ordered=sorted(active,key=lambda row:(row['review']!='accepted',row['id'] in candidates))
    for row in ordered:
        key=consolidation_key(row)
        if not key:
            continue
        alternative=by_id.get(row.get('equivalent_to'))
        alternate_key=consolidation_key(alternative) if alternative else None
        primary=groups.get(key)
        if primary is None and alternate_key and equivalence_compatible(row,alternative,key,alternate_key):
            primary=alternative
        if primary is None and row.get('upgrade_of') and row['id'] not in referenced:
            older=next((old for old in active if old['id']==row['upgrade_of']),None)
            if older and older.get('model') and older['review']!='rejected' and older['statement']==row['statement']:
                preserved={k:row[k] for k in ('semantic_version','normalized_requirement','checklist_text','contextual_interpretation')}
                primary=db.put(c,w,'requirement',{**older,**preserved},older['id'])
        if primary is None:
            groups[key]=row
            continue
        if (primary['id']==row['id'] or row['id'] not in candidates or row['id'] in referenced or
                row['review']!='pending' or row['revision']!=1):
            continue
        evidence=combine_evidence(primary['evidence'],row['evidence'])
        combined=db.put(c,w,'requirement',{**primary,'evidence':evidence},primary['id'])
        db.put(c,w,'requirement',{**row,'active':False,'consolidated_into':primary['id']},row['id'])
        groups[key]=combined
        by_id[primary['id']]=combined
        run['suppressed_duplicates']=run.get('suppressed_duplicates',0)+1
        db.log(c,w,'requirement_consolidated',{'requirement_id':primary['id'],'merged_id':row['id'],
                                               'supporting_document_id':row['document_id']})


def store_items(db,c,w,run,items):
    d=run['document_id']
    if not items: return
    existing=[r for r in db.for_document(c,w,'requirement',d) if r.get('active',True) or r.get('consolidated_into')]
    current=db.get(c,w,'document',d); related=[]
    for doc in db.list(c,w,'document'):
        if doc['id']==d or not doc.get('active',True) or doc.get('role')=='knowledge': continue
        if current.get('role')=='addendum' or doc.get('role')=='addendum':
            related.extend(r for r in db.for_document(c,w,'requirement',doc['id']) if r.get('active',True))
    for item in items:
        comparison={**item,'evidence':[{**e,'document_id':d} for e in item['evidence']]}
        dup,kind=duplicate_of(comparison,existing)
        item={key:value for key,value in comparison.items() if key not in ('checklist_candidate','interpretation_candidate')}
        if kind in ('exact','semantic'):
            if (item.get('semantic_version') and not dup.get('semantic_version') and dup.get('model') and
                    dup.get('review')!='rejected' and item.get('checklist_text') is None and
                    item['type']==dup['type'] and item['mandatory']==dup['mandatory']):
                # The existing row remains the review record. Permit the new verified representation to enrich it.
                item['upgrade_of']=dup['id']
                kind=None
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
        fp=sha(repr((d,item.get('proposal_id'),item['type'],item['statement'],
                     [(e['block_id'],e['quote']) for e in item['evidence']])).encode())
        row=db.put(c,w,'requirement',{**item,'document_id':d,'run_id':run['id'],'fingerprint':fp,'revision':1,'active':True})
        existing.append(row); run['created_requirements']+=1


def persist(db,w,run,parts,items=(),patch_verified=()):
    with db.tx() as c:
        doc=db.get(c,w,'document',run['document_id'])
        if not doc['active']: raise Conflict('Document superseded during extraction')
        store_items(db,c,w,run,items)
        if patch_verified:
            by_key={item['proposal_id']:item for item in patch_verified}
            updated=[]
            for record in db.for_document(c,w,'requirement',doc['id']):
                if record.get('run_id')!=run['id'] or not record['active'] or record['review']!='pending' or record['revision']!=1: continue
                item=by_key.get(record.get('proposal_id'))
                if item:
                    prior=[flag for flag in record.get('verification_flags',[])
                           if flag not in ('semantic_verifier_flagged','semantic_context_ambiguous','semantic_rewrite_reverted')
                           and not (flag=='normalization_required' and item.get('normalized_requirement') and
                                    item['evidence_verification']=='model_supported')]
                    flags=list(dict.fromkeys([*prior,*item['verification_flags']]))
                    requires_review=requirement_needs_review({**item,'verification_flags':flags})
                    row=db.put(c,w,'requirement',{**record,'evidence_verification':item['evidence_verification'],'verification_flags':flags,
                           'checklist_text':item.get('checklist_text'), 'normalized_requirement':item.get('normalized_requirement'),
                           'contextual_interpretation':item.get('contextual_interpretation',{}),
                           'compliance_explanation':item.get('compliance_explanation') or record.get('compliance_explanation'),
                           'equivalent_to':item.get('equivalent_to'),
                           'uncertainty':'review_required' if requires_review else 'unverified'},record['id'])
                    updated.append(row)
            consolidate(db,c,w,run,updated)
        refresh_progress(run,parts)
        db.put(c,w,'run',run,run['id'])


def refresh_progress(run,parts):
    accounted={key for batch in run['batches'] if batch['phase']!='first' for key in batch['segments']}
    missing_blocks={part.block_id for part in parts if part.key not in accounted}
    run.update(batch_count=len(run['batches']),processed_batches=sum(b['phase']=='done' for b in run['batches']),
               accounted_segments=len(accounted),accounted_blocks=run['source_blocks']-len(missing_blocks))


def retain_metrics(run,model,stage):
    if model.last_metrics: run['metrics'].append({**model.last_metrics,'stage':stage})


def enter_activity(db,w,run,stage):
    stages=run.setdefault('activity_stages',recorded_activity(run))
    if run.get('phase')==stage and stage in stages: return
    if stage not in stages: stages.append(stage)
    run['phase']=stage
    with db.tx() as c:
        db.put(c,w,'run',run,run['id'])


def review_visual_regions(db,w,run,parts,model):
    requested=run.get('visual_targets',[])
    if not requested: return
    completed=run.setdefault('visual_review',[])
    pending=[region for region in requested if not any(r['index']==region['index'] for r in completed)]
    if not pending: return
    with db.tx() as c: doc=db.get(c,w,'document',run['document_id'])
    enter_activity(db,w,run,'visual')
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


def selection(model,parts,keys,*,recall=False,prior=None,contextual=None):
    model.last_metrics={}
    primary=[parts[int(i)] for i in keys]
    reason=recall and os.getenv('RFP_REASONING','auto')=='auto' and len(keys)<=2 and any(len(p.text)>180 and GUARD.search(p.text) for p in primary)
    last=None
    for attempt in range(2):
        try:
            return extract_selection(model,primary,surrounding(parts,keys) if attempt==0 else (),
                                     recall=recall,reason=reason and attempt==0,prior=prior,contextual=contextual)
        except ModelError as error:
            last=error
            if error.code in ('configuration','unavailable','model_missing','rate_limited','refusal') or (len(keys)>1 and error.code in SPLITTABLE_ERRORS): break
    raise last


def step(db,w,run,parts,model,batch):
    keys=batch['segments']; phase=batch['phase']; primary=[parts[int(i)] for i in keys]
    if phase=='first':
        enter_activity(db,w,run,'first')
        contextual=set()
        items,bad=selection(model,parts,keys,contextual=contextual)
        retain_metrics(run,model,phase)
        batch['items']=items; batch['rejected']=bad
        batch['contextual']=sorted(contextual,key=int)
        targets=[p for p in recall_targets(primary,items,bad) if p.key not in contextual] if run['second_pass'] else []
        batch['recall']=[{'segments':[p.key for p in targets[n:n+4]]} for n in range(0,len(targets),4)]
        batch['phase']='recall'
        persist(db,w,run,parts,items)
        return
    if phase=='recall':
        chunks=batch['recall']; n=0
        while n<len(chunks):
            chunk=chunks[n]; scope=chunk['segments']
            if chunk.get('done'):
                n+=1; continue
            enter_activity(db,w,run,'recall')
            try: items,bad=selection(model,parts,scope,recall=True,prior=batch['items'])
            except ModelError as error:
                if len(scope)<2 or error.code not in SPLITTABLE_ERRORS: raise
                mid=len(scope)//2
                chunks[n:n+1]=[{'segments':scope[:mid]},{'segments':scope[mid:]}]
                persist(db,w,run,parts)
                continue
            retain_metrics(run,model,phase)
            batch['items'].extend(items); batch['rejected'].extend(bad); chunk['done']=True
            persist(db,w,run,parts,items)
            n+=1
        batch['phase']='verify'
        persist(db,w,run,parts)
        return
    items=batch['items']
    enter_activity(db,w,run,'verify')
    if run['second_pass'] or any(item.get('checklist_candidate') or 'normalization_required' in item['verification_flags'] for item in items):
        try:
            verify_semantics(model,items,primary,lambda:retain_metrics(run,model,'verify'))
        except ModelError as error:
            # Publish findings already verified before a later call failed.
            persist(db,w,run,parts,patch_verified=items)
            raise error
    if run['second_pass']:
        current_proposals={item['proposal_id'] for item in items}
        with db.tx() as c:
            preceding=[row for row in db.list(c,w,'requirement') if row['active'] and
                       (row.get('run_id')!=run['id'] or row.get('proposal_id') not in current_proposals)]
        for item in items:
            item['uncertainty']='review_required' if requirement_needs_review(item) else 'unverified'
        try:
            # Supply document identity and persisted IDs. Compare within the current batch as well as earlier batches.
            with db.tx() as c:
                saved={r.get('proposal_id'):r['id'] for r in db.for_document(c,w,'requirement',run['document_id']) if r.get('run_id')==run['id']}
            for item in items:
                item['document_id']=run['document_id']
                if item['proposal_id'] in saved: item['id']=saved[item['proposal_id']]
            check_equivalence(model,items,preceding,lambda:retain_metrics(run,model,'consolidate'))
        except ModelError as error:
            # Equivalence is optional for safety. A failed comparison keeps both independently verified facts.
            run.setdefault('consolidation_warnings',[]).append({'batch':batch['key'],'code':error.code})
    complete_explanations(model,items,lambda:retain_metrics(run,model,'explain'),
                          on_start=lambda:enter_activity(db,w,run,'explain'))
    covered={item['source_segment'] for item in items}
    supported={item['source_segment'] for item in items if item['type'] not in NON_OBLIGATIONS and
               item['evidence_verification']!='semantic_review_required'}
    uncertain={item['source_segment'] for item in items if item['evidence_verification']=='semantic_review_required' or
               {'exception_scope_requires_review','normalization_required'}.intersection(item['verification_flags'])}
    fallback={item['source_segment'] for item in items if
              {'normalization_changes_source_details','semantic_rewrite_reverted'}.intersection(item['verification_flags'])}
    run['source_text_fallbacks']=sorted(set(run.get('source_text_fallbacks',()))|fallback,key=int)
    for p in primary:
        unclassified=p.key not in covered and p.hint not in CONTEXT_ONLY and p.key not in batch.get('contextual',[])
        if p.key in uncertain or p.unresolved_refs or p.key not in supported and needs_human_coverage(p) or unclassified:
            reason=('unresolved_source_reference' if p.unresolved_refs else
                    'evidence_needs_review' if p.key in uncertain else 'unclassified_source' if unclassified else 'unresolved_obligation_signal')
            run['needs_review'].append({'segment':p.key,'block_id':p.block_id,'locator':p.locator,'reason':reason})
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
            batch=run['batches'][cursor]; keys=batch['segments']
            if batch['phase']=='done' or batch.get('exhausted'):
                cursor+=1; continue
            try: step(db,w,run,parts,model,batch)
            except ModelError as error:
                retain_metrics(run,model,batch['phase'])
                if batch['phase']=='first' and len(keys)>1 and error.code in SPLITTABLE_ERRORS:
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
    flagged={item.get('segment',item['block_id']) for item in run['needs_review']}
    rows=[]
    for part in parts:
        batch=by_key.get(part['segment'],{})
        if batch.get('failure'): status='review_required' if batch['phase']!='first' else 'failed'
        elif batch.get('phase') in ('recall','verify'): status='first_pass_saved'
        elif batch.get('phase')!='done': status='awaiting_extraction'
        elif part['segment'] in flagged or part['block_id'] in flagged: status='review_required'
        elif part['hint'] in CONTEXT_ONLY or part['segment'] in batch.get('contextual',[]): status='context_only'
        elif part['segment'] in batch.get('classified',[]): status='classified'
        else: status='no_fact_extracted'
        reasons={'heading':'governing_heading','table_context':'governing_or_grouped_content',
                 'example':'illustrative_quote','fragment':'incomplete_source_fragment'}
        reason=reasons.get(part['hint'],'non_actionable_in_document_context') if status=='context_only' else None
        rows.append({**part,'status':status,**({'reason':reason} if reason else {})})
    return rows
