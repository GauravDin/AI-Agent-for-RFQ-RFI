"""Local, sequential benchmark. All labels are provisional until independent review."""
import argparse
import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import time
from pathlib import Path

backend_path=Path(__file__).resolve().parents[2]/'backend'
sys.path.insert(0,str(backend_path))
from model_policy import is_retired_model
sys.path.insert(0,str(Path(os.environ.get('RFP_BENCHMARK_BACKEND',backend_path)).resolve()))
from dataclasses import asdict
from ai import Ollama, ModelError, norm
from parsers import PARSER_VERSION, parse
from extraction_jobs import prepare, execute
from store import Store
from extraction_corpus import WAKEFIT, ESCALATION, REAL_FORMAT_PROBES, fixtures


def available_model_argument(name):
    if is_retired_model(name): raise argparse.ArgumentTypeError('Choose an Ollama model that is available in Bid Workspace.')
    return name


def annotation_packet(corpus):
    documents=[]
    for file in corpus:
        raw=file.read_bytes()
        parsed=parse(file.name,raw)
        documents.append({'document':file.name,'sha256':hashlib.sha256(raw).hexdigest(),
                          'warnings':parsed.warnings,'review_complete':False,'annotations':[],
                          'blocks':[{'block':i,**asdict(block)} for i,block in enumerate(parsed.blocks)]})
    return {'parser_version':PARSER_VERSION,'status':'unreviewed','reviewer':'','documents':documents}


def benchmark(model,file,expected,passes,work):
    start=time.monotonic()
    raw=file.read_bytes(); parsed=parse(file.name,raw)
    with tempfile.TemporaryDirectory(dir=work) as root:
        db=Store(root)
        digest=db.save_blob(raw)
        with db.tx() as c:
            w=db.create(c,{'title':'Benchmark'})['id']
            d=db.put(c,w,'document',{'active':True,'role':'bid','extraction_status':'not_started','name':file.name,
                                    'sha256':digest,'warnings':parsed.warnings})['id']
            blocks=[db.put(c,w,'block',{**asdict(block),'document_id':d},str(i)) for i,block in enumerate(parsed.blocks)]
        run,parts=prepare(db,w,d,model,passes,lambda *_:None)
        summary=execute(db,w,run,parts,model)
        with db.tx() as c: items=db.list(c,w,'requirement')
    result=score(file.name,expected,blocks,items,summary['failed_batches'],summary['rejected'],summary['metrics'],time.monotonic()-start,len(parts),summary['accounted_segments'],parsed.warnings)
    return {**result,'run_status':summary['status'],'needs_review':summary['needs_review'],
            'suppressed_duplicates':summary.get('suppressed_duplicates',0),
            'possible_duplicates':summary.get('possible_duplicates',0),'visual_review':summary.get('visual_review',[])}


def match_gold(expected,items):
    evaluated=[]; auxiliary=[]
    exclude={'objective','evaluation','assumption','document_metadata','risk'}
    for item in items:
        if item['type'] in exclude:
            auxiliary.append(item['statement']); continue
        text=(item.get('normalized_requirement') or item.get('checklist_text') or item['statement']).casefold()
        matches=[label for label,patterns,_ in expected if all(any(option in text for option in p.split('|')) for p in patterns)]
        evaluated.append((item,matches))
    assigned={}
    def attach(index,seen):
        for label in evaluated[index][1]:
            if label in seen: continue
            seen.add(label)
            if label not in assigned or attach(assigned[label],seen):
                assigned[label]=index
                return True
        return False
    for index in sorted(range(len(evaluated)),key=lambda n:evaluated[n][0]['mandatory']!='yes'):
        attach(index,set())
    used=set(assigned.values())
    found={label:evaluated[index][0]['mandatory'] for label,index in assigned.items()}
    return {'gold':len(expected),'matched':len(found),'missed':[label for label,_,_ in expected if label not in found],
            'mandatory_gold':sum(m for _,_,m in expected),
            'mandatory_matched':sum(m and found.get(label)=='yes' for label,_,m in expected),
            'evaluated_predictions':len(evaluated),'unmatched_predictions':[item['statement'] for index,(item,_) in enumerate(evaluated) if index not in used],
            'contextual_predictions':auxiliary}


def without_cell_prefix(text):
    from re import sub
    return sub(r'^\s*(?:[A-Z]{1,4}[0-9]+|[0-9]+)=','',text).strip('\u200b ')


def fidelity_score(items):
    from extraction import BULLET, compare_tags, QUANTITY, GUARD
    def without_markup(text): return without_cell_prefix(BULLET.sub('',text))
    pairs=[(without_markup(i['statement']),without_markup(i['evidence'][0]['quote'])) for i in items if i['evidence']]
    fidelity=[(statement,source) for statement,source in pairs if QUANTITY.search(source) or GUARD.search(source)]
    numeric=[(statement,source) for statement,source in fidelity if QUANTITY.search(source)]
    def preserves(pair,rule):
        return compare_tags(pair[0],rule)==compare_tags(pair[1],rule)
    return dict(numeric_candidates=len(numeric),numeric_matches=sum(preserves(pair,QUANTITY) for pair in numeric),
                fidelity_candidates=len(fidelity),fidelity_matches=sum(preserves(pair,QUANTITY) and preserves(pair,GUARD) for pair in fidelity))


def score(name,expected,blocks,items,errors,rejections,metrics,elapsed,total,done,warnings):
    def matches_citation(e):
        b=blocks[int(e['block_id'])]
        text=b['text'][e['start']:e['end']] if 'start' in e and 'end' in e else b['text']
        exact=norm(e['quote'])==norm(text) if 'start' in e and 'end' in e else norm(e['quote']) in norm(text)
        return exact and e['locator']==b['locator'] and e['method']==b['method']
    valid=sum(all(matches_citation(e) for e in item['evidence']) for item in items)
    from extraction import canonical
    keys=[(canonical(without_cell_prefix(i['statement'])),i['mandatory'],canonical(i.get('source_context',''))) for i in items]
    return dict(file=name,elapsed_s=round(elapsed,3),segments=total,accounted=done,**match_gold(expected,items),
                predictions=len(items),exact_citations=valid,errors=errors,rejections=rejections,
                duplicate_statement_rows=len(keys)-len(set(keys)),**fidelity_score(items),
                warnings=warnings,metrics=metrics,items=[{k:item[k] for k in ('statement','type','mandatory','evidence',
                    'normalized_requirement','checklist_text','verification_flags','evidence_verification','source_actor',
                    'contextual_interpretation','active','consolidated_into') if k in item} for item in items])


def module(path,name):
    spec=importlib.util.spec_from_file_location(name,path)
    value=importlib.util.module_from_spec(spec); sys.modules[name]=value; spec.loader.exec_module(value)
    return value


def baseline(model,file,expected,modules,passes):
    ai_old,parse_old=modules
    start=time.monotonic(); rows=[]; errors=[]; rejects=[]; done=set(); timings=[]
    parsed=parse_old.parse(file.name,file.read_bytes())
    blocks=[{**asdict(block),'id':str(i),'document_id':file.name} for i,block in enumerate(parsed.blocks)]
    def capture(response):
        if response.request.url.path!='/api/chat' or response.is_error: return
        try:
            response.read(); body=response.json()
            timings.append({k:body[k] for k in ('load_duration','prompt_eval_count','prompt_eval_duration','eval_count','eval_duration','done_reason') if k in body})
        except (ValueError,KeyError): return
    model.client.event_hooks['response'].append(capture)
    for group in ai_old.batches(blocks):
        try:
            items,bad=ai_old.extract_batch(model,group,passes); rows.extend(items); rejects.extend(bad); done.update(b['id'] for b in group)
        except ai_old.ModelError as error: errors.append({'detail':str(error)})
    return score(file.name,expected,blocks,rows,errors,rejects,timings,time.monotonic()-start,len(blocks),len(done),parsed.warnings)


def main():
    cli=argparse.ArgumentParser(); cli.add_argument('--wakefit',type=Path,required=True)
    cli.add_argument('--work',type=Path,required=True); cli.add_argument('--out',type=Path,required=True)
    cli.add_argument('--models',nargs='+',type=available_model_argument); cli.add_argument('--recall',action='store_true'); cli.add_argument('--wakefit-only',action='store_true')
    cli.add_argument('--holdout',type=Path); cli.add_argument('--baseline-snapshot',type=Path)
    cli.add_argument('--real-sample-root',type=Path,help='Add the real Word, Excel and PowerPoint probes from the sample archive')
    cli.add_argument('--annotation-packet',action='store_true',help='Export parser evidence for blind review without calling models')
    args=cli.parse_args(); corpus={args.wakefit:WAKEFIT}
    args.work.mkdir(parents=True,exist_ok=True)
    if not args.wakefit_only: corpus.update(fixtures(args.work))
    if args.holdout: corpus[args.holdout]=ESCALATION
    if args.real_sample_root:
        corpus.update({args.real_sample_root/file:labels for file,labels in REAL_FORMAT_PROBES.items()})
    if args.annotation_packet:
        args.out.write_text(json.dumps(annotation_packet(corpus),ensure_ascii=False,indent=2),encoding='utf-8')
        return
    if not args.models: cli.error('--models is required for inference benchmarks')
    modules=(module(args.baseline_snapshot/'baseline_ai.py','baseline_ai'),module(args.baseline_snapshot/'baseline_parsers.py','baseline_parsers')) if args.baseline_snapshot else None
    output={}
    for name in args.models:
        with_client=Ollama(name,context=16384 if modules else None)
        try:
            def unload():
                for loaded in with_client.resident():
                    if loaded['name']==name:
                        with_client.client.post(with_client.base+'/api/chat',json={'model':name,'messages':[],'keep_alive':0},timeout=30).raise_for_status()
            unload(); start=time.monotonic(); with_client.warm(); load=round(time.monotonic()-start,3)
            resident=next((m for m in with_client.resident() if m['name']==name),{})
            rows=[]; output[name]={'cold_warmup_s':load,'residency':{k:resident.get(k) for k in ('size','size_vram','context_length')},'docs':rows}
            for file,expected in corpus.items():
                if modules:
                    old=modules[0].Ollama(); old.model=name
                    try: result=baseline(old,file,expected,modules,args.recall)
                    finally: old.close()
                else: result=benchmark(with_client,file,expected,args.recall,args.work)
                result['source_sha256']=hashlib.sha256(file.read_bytes()).hexdigest()
                rows.append(result)
                print(name,file.name,result['elapsed_s'],f"{result['matched']}/{result['gold']}",len(result['errors']),flush=True)
                args.out.write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding='utf-8')
        except (ModelError,ValueError) as e:
            output[name]={'error':str(e)}
            args.out.write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding='utf-8')
        finally: with_client.close()


if __name__=='__main__': main()
