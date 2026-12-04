"""FastAPI single-operator local pilot. OpenAPI is the frontend contract."""
from __future__ import annotations
import difflib, io, os, re, secrets, threading, zipfile
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal
from contextlib import asynccontextmanager, contextmanager
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Depends, Query
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field, ConfigDict, SecretStr, StringConstraints, field_validator
from starlette.concurrency import run_in_threadpool
from parsers import parse, unpack, SUPPORTED, PARSER_VERSION
from store import Store, Missing, Conflict, sha, uid, now
from ai import Ollama, ModelError, PROMPT_VERSION, retrieve, draft, norm, Category, FactType, checked, Item, IssueList, source
from extraction_jobs import document_blocks, execute, prepare, public_run, recover, source_coverage
from extraction import NON_OBLIGATIONS, PLAN_VERSION, checklist_status, explain_requirement, historical_duplicate_flags
import model_config

MAX_UPLOAD=100*1024**2
DB=Store()
TOKEN=os.getenv('RFP_API_TOKEN','')
if not TOKEN: TOKEN=secrets.token_urlsafe(32); print('Local pilot API token (copy into frontend/dev requests):',TOKEN,flush=True)

@contextmanager
def acquired_model():
    if not LOCK.acquire(blocking=False): raise Conflict('Another model operation is running; retry after completion')
    try: yield
    finally: LOCK.release()

@asynccontextmanager
async def lifespan(app):
    model_config.migrate_retired_selections(DB)
    recover(DB)
    DB.clean_deleted_blobs()
    yield

app=FastAPI(title='RFP/RFQ Phase 1 — Local Pilot',version='0.1.0',lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=['http://localhost:5173','http://127.0.0.1:5173'],allow_methods=['GET','POST','PATCH','DELETE'],allow_headers=['Authorization','Content-Type'])

bearer=HTTPBearer(auto_error=False,scheme_name='LocalApiToken',description='Enter the token from start.bat -ShowApiToken.')

def auth(credentials:HTTPAuthorizationCredentials|None=Depends(bearer)):
    if credentials is None or not secrets.compare_digest(credentials.credentials.encode(),TOKEN.encode()):
        raise HTTPException(401,'Invalid local pilot API token',headers={'WWW-Authenticate':'Bearer'})

@app.exception_handler(Missing)
async def missing_handler(request,e): return JSONResponse(status_code=404,content={'detail':str(e)})
@app.exception_handler(Conflict)
async def conflict_handler(request,e): return JSONResponse(status_code=409,content={'detail':str(e)})
@app.exception_handler(ModelError)
async def model_handler(request,e): return JSONResponse(status_code=503,content={'detail':str(e),'code':e.code})
@app.exception_handler(RequestValidationError)
async def request_error(request,error):
    if request.url.path.rstrip('/')=='/api/ai/config/claude':
        return JSONResponse(status_code=422,content={'detail':'Choose a supported Claude model and enter a valid API key.'})
    return await request_validation_exception_handler(request,error)

@app.get('/health')
def health():
    provider,model,local=model_config.generation(DB)
    return {'status':'ok','mode':'local_single_operator','model':model,'provider':provider,'local_model':local,
            'embedding':model_config.selected_embedding(DB),'formats':sorted(SUPPORTED|{'.zip'}),
            'parser_version':PARSER_VERSION,'extraction_plan_version':PLAN_VERSION,'model_busy':LOCK.locked()}

@app.get('/api',include_in_schema=False)
def api_index(): return {'service':app.title,'version':app.version,'documentation':'/docs','workspaces':'/api/workspaces'}

class Strict(BaseModel): model_config=ConfigDict(extra='forbid')
WorkspaceTitle=Annotated[str,StringConstraints(strip_whitespace=True,min_length=1,max_length=200)]
EventType=Literal['RFP','RFQ','RFI','other']
class Workspace(Strict):
    title:WorkspaceTitle
    event_type:EventType='RFP'
    customer:str=''; owner:str=''; business_unit:str=''; region:str=''; currency:str=''; confidentiality:str='confidential'; due_date:str=''; status:str='intake'
class WorkspaceUpdate(Strict):
    title:WorkspaceTitle|None=None
    event_type:EventType|None=None
    customer:str|None=None; owner:str|None=None; business_unit:str|None=None; region:str|None=None
    currency:str|None=None; confidentiality:str|None=None; due_date:str|None=None; status:str|None=None
    expected_revision:int|None=Field(default=None,ge=1)

    @field_validator('title','event_type','customer','owner','business_unit','region','currency','confidentiality','due_date','status')
    @classmethod
    def nonnull(cls,value):
        if value is None: raise ValueError('Use an empty string to clear optional workspace details')
        return value

class EmptyTrash(Strict):
    expected_revisions:dict[str,Annotated[int,Field(ge=1)]]

class DocumentUpdate(Strict):
    name:Annotated[str,StringConstraints(strip_whitespace=True,min_length=1,max_length=255)]
    role:Literal['bid','addendum']
    expected_revision:int=Field(ge=1)

    @field_validator('name')
    @classmethod
    def filename(cls,value):
        if re.search(r'[<>:"/\\|?*\x00-\x1f]',value) or value in ('.','..'):
            raise ValueError('Enter a filename without path separators or reserved characters')
        return value

class KnowledgeApproval(Strict):
    approved:bool
    owner:str=Field(min_length=1)
    rationale:str=Field(min_length=1)
    expires_at:datetime|None=None
class ExtractRequest(Strict):
    second_pass:bool=True
    background:bool=False
class ParseRequest(Strict):
    ocr:bool=True
    tables:bool=True
class ModelRequest(Strict):
    model:str=Field(min_length=1,max_length=120)
    kind:Literal['generation','embedding']='generation'
class ClaudeRequest(Strict):
    model:Literal['claude-opus-5-5','claude-sonnet-5-5']
    api_key:SecretStr|None=None
    consent:Literal[True]
class ManualRequirement(Item): rationale:str=Field(min_length=1)
class Supersede(Strict): replacement_document_id:str; rationale:str=Field(min_length=1)
class IssueRequest(Strict): requirement_ids:list[str]=Field(min_length=2,max_length=30)
class Review(Strict):
    expected_revision:int=Field(ge=1)
    review:Literal['accepted','rejected','pending']
    statement:str|None=Field(default=None,min_length=1,max_length=4000)
    type:FactType|None=None
    category:Category|None=None
    mandatory:Literal['yes','no','unknown']|None=None
    priority:Literal['high','medium','low','unknown']|None=None
    disposition:Literal['compliant','partial','non_compliant','clarification_required','not_applicable','pending_review']='pending_review'
    owner:str=''; response:str=''; rationale:str=Field(min_length=1)
class QueryRequest(Strict): query:str=Field(min_length=1,max_length=4000); k:int=Field(default=8,ge=1,le=15)
class DraftReview(Strict):
    expected_revision:int=Field(ge=1)
    review:Literal['accepted','rejected','pending']
    response:str=Field(max_length=30000)
    rationale:str=Field(min_length=1)
class WorkItem(Strict):
    title:str=Field(min_length=1,max_length=300); requirement_id:str|None=None; owner:str=''; due_date:str=''; status:Literal['open','in_progress','closed']='open'; answer:str=''; notes:str=''
class Addendum(Strict): old_document_id:str; new_document_id:str; rationale:str=Field(min_length=1)
class Approval(Strict): role:Literal['SME','finance','legal','security','executive']; decision:Literal['approved','rejected']; reviewer:str=Field(min_length=1); rationale:str=Field(min_length=1)
class Submission(Strict): method:str=Field(min_length=1); version:str=Field(min_length=1); confirmation:str=Field(min_length=1); submitted_at:datetime
class Outcome(Strict): outcome:Literal['won','lost','withdrawn','pending']; feedback:str=''; lessons:str=''

from fastapi import APIRouter
api=APIRouter(prefix='/api',dependencies=[Depends(auth)])
@api.get('/ai/config')
def ai_config(): return model_config.config(DB)

@api.post('/ai/config/use',status_code=202)
def use_model(v:ModelRequest):
    catalog,selected=(model_config.EMBEDDINGS,model_config.selected_embedding) if v.kind=='embedding' else (model_config.MODELS,model_config.selected_local)
    if v.model not in catalog and v.model!=selected(DB):
        raise HTTPException(422,'Choose a listed Ollama model for this role')
    if not LOCK.acquire(blocking=False): raise Conflict('Another model operation is running; retry after completion')
    model_config.start_operation(v.model,v.kind)
    try: threading.Thread(target=model_config.activate,args=(DB,v.model,LOCK,v.kind),name='ollama-model-switch',daemon=True).start()
    except RuntimeError:
        model_config.update(state='failed',detail='Could not start model activation')
        LOCK.release()
        raise ModelError('Could not start model activation','worker_start_failed')
    return {'model':v.model,'state':'checking'}

@api.post('/ai/config/claude')
def use_claude(v:ClaudeRequest):
    key=v.api_key.get_secret_value().strip() if v.api_key else ''
    if key and not re.fullmatch(r'[!-~]{1,768}',key):
        raise HTTPException(422,'Enter a valid Claude API key.')
    with acquired_model():
        model_config.activate_claude(DB,v.model,key)
        return {'active_provider':'claude','active_model':v.model}

@api.delete('/ai/config/claude')
def remove_claude():
    with acquired_model():
        model_config.disconnect_claude(DB)
        return {'active_provider':'ollama','active_model':model_config.selected_local(DB)}

@api.get('/workspaces')
def workspaces(deleted:bool=False):
    with DB.tx() as c: return DB.workspaces(c,deleted=deleted)
@api.post('/workspaces',status_code=201)
def create_workspace(v:Workspace):
    with DB.tx() as c:
        w=DB.create(c,v.model_dump()); DB.log(c,w['id'],'workspace_created',w); return w
@api.get('/workspaces/{w}')
def workspace(w:str):
    with DB.tx() as c: return DB.workspace(c,w)

@api.patch('/workspaces/{w}')
def update_workspace(w:str,v:WorkspaceUpdate):
    changes=v.model_dump(exclude_unset=True,exclude={'expected_revision'})
    with DB.tx() as c:
        before,after=DB.change_workspace(c,w,changes,v.expected_revision)
        if before!=after: DB.log(c,w,'workspace_updated',{'before':before,'after':after})
        return after

@api.delete('/workspaces/trash',summary='Permanently delete all workspaces in Trash')
def empty_trash(v:EmptyTrash):
    with acquired_model():
        with DB.tx() as c: count=DB.empty_trash(c,v.expected_revisions)
        DB.clean_deleted_blobs()
    return {'deleted_count':count}

@api.delete('/workspaces/{w}',summary='Move a workspace to Trash')
def delete_workspace(w:str,expected_revision:int|None=Query(None,ge=1)):
    # A model worker can commit workspace records after its inference call finishes.
    with acquired_model(),DB.tx() as c:
        _,after=DB.change_workspace(c,w,{'deleted_at':now()},expected_revision)
        DB.log(c,w,'workspace_deleted',{'title':after['title'],'deleted_at':after['deleted_at']})
        return after

@api.post('/workspaces/{w}/restore')
def restore_workspace(w:str,expected_revision:int|None=Query(None,ge=1)):
    with DB.tx() as c:
        _,after=DB.change_workspace(c,w,{'deleted_at':None},expected_revision,deleted=True)
        DB.log(c,w,'workspace_restored',{'title':after['title']})
        return after

def invalidate(c,w,reason):
    for a in DB.list(c,w,'approval'):
        if a.get('current'): DB.put(c,w,'approval',{**a,'current':False,'invalidated_by':reason},a['id'])

def invalidate_drafts(c,w,reason,document=None,requirement=None):
    for d in DB.list(c,w,'draft'):
        uses=any(e['document_id']==document for claim in d['claims'] for e in claim['evidence']) if document else False
        if uses or (requirement and d['requirement_id']==requirement):
            DB.put(c,w,'draft',{**d,'review':'pending','stale':True,'revision':d['revision']+1,'invalidated_by':reason},d['id'])

def ingest_one(w,name,data,role,ocr,tables):
    if data is None: return {'name':name,'status':'error','detail':'File size limit exceeded'}
    if Path(name).suffix.lower() not in SUPPORTED: return {'name':name,'status':'unsupported','detail':'Unsupported or nested archive format'}
    h=sha(data)
    with DB.tx() as c:
        DB.workspace(c,w)
        for d in DB.list(c,w,'document'):
            if d['sha256']==h and d['role']==role: return {'name':name,'status':'duplicate','document_id':d['id']}
    try: p=parse(name,data,ocr=ocr,tables=tables)
    except Exception as e: return {'name':name,'status':'error','detail':f'{type(e).__name__}: {str(e)[:500]}'}
    with DB.tx() as c:
        for d in DB.list(c,w,'document'):
            if d['sha256']==h and d['role']==role: return {'name':name,'status':'duplicate','document_id':d['id']}
        DB.save_blob(data)
        d=DB.put(c,w,'document',{'name':name,'sha256':h,'size':len(data),'role':role,'active':True,'approved':False,'parse_status':'review_required' if p.warnings or not p.blocks else 'parsed','warnings':p.warnings,'block_count':len(p.blocks),'extraction_status':'not_started','created_at':now(),'parser_version':PARSER_VERSION,'source_revision':1})
        for b in p.blocks: DB.put(c,w,'block',{**asdict(b),'document_id':d['id']})
        invalidate(c,w,'new_document'); DB.log(c,w,'document_ingested',d)
    return {'name':name,'status':d['parse_status'],'document_id':d['id'],'blocks':len(p.blocks),'warnings':p.warnings}

@api.post('/workspaces/{w}/documents')
async def upload(w:str,files:list[UploadFile]=File(...),role:Literal['bid','knowledge','addendum']=Form('bid'),ocr:bool=Form(True),tables:bool=Form(True)):
    with DB.tx() as c: DB.workspace(c,w)
    if len(files)>100: raise HTTPException(413,'Maximum 100 uploads')
    results=[]; total=0
    for f in files:
        name=(f.filename or 'unnamed').replace('\\','/').split('/')[-1]
        try:
            data=await f.read(MAX_UPLOAD+1); total+=len(data)
            if total>MAX_UPLOAD: raise HTTPException(413,'Request exceeds 100 MiB; prior results may already be saved')
            if len(data)>MAX_UPLOAD: raise HTTPException(413,'Upload limit exceeded')
            try: members=await run_in_threadpool(unpack,name,data)
            except Exception as e: results.append({'name':name,'status':'error','detail':str(e)[:500]}); continue
            for n,b in members: results.append(await run_in_threadpool(ingest_one,w,n,b,role,ocr,tables))
        finally: await f.close()
    return {'results':results}
@api.get('/workspaces/{w}/documents')
def documents(w:str):
    with DB.tx() as c: return DB.list(c,w,'document')

def editable_document(c,w,d,expected_revision):
    doc=DB.get(c,w,'document',d)
    if doc['role']=='knowledge': raise Conflict('Manage knowledge files in Knowledge')
    if doc.get('revision',1)!=expected_revision: raise Conflict('Document changed. Refresh the page and try again.')
    return doc

@api.patch('/workspaces/{w}/documents/{d}',summary='Edit a bid or addendum filename and role')
def update_document(w:str,d:str,v:DocumentUpdate):
    with acquired_model(),DB.tx() as c:
        doc=editable_document(c,w,d,v.expected_revision)
        if Path(v.name).suffix.lower()!=Path(doc['name']).suffix.lower(): raise HTTPException(422,'Keep the original file extension')
        if doc['name']==v.name and doc['role']==v.role: return doc
        if v.role!=doc['role']:
            if not doc['active']: raise Conflict('Only active documents can change role')
            if any(other['role']==v.role and other['sha256']==doc['sha256'] for other in DB.list(c,w,'document')):
                raise Conflict('This file already exists in the selected role')
        updated=DB.put(c,w,'document',{**doc,'name':v.name,'role':v.role,'revision':v.expected_revision+1},d)
        invalidate(c,w,'document_updated')
        DB.log(c,w,'document_updated',{'before':doc,'after':updated})
        return updated

def remove_document_records(c,w,d):
    requirements=DB.list(c,w,'requirement')
    def remaining(citations): return [e for e in citations if e['document_id']!=d]
    removed={r['id'] for r in requirements if (r['document_id']==d or any(e['document_id']==d for e in r['evidence'])) and not remaining(r['evidence'])}
    revised=set()
    for r in requirements:
        if r['id'] in removed:
            DB.delete(c,w,'requirement',r['id'])
            continue
        changes={}
        citations=remaining(r['evidence'])
        if citations!=r['evidence']:
            changes.update(evidence=citations,compliance_explanation=None)
            if r['document_id']==d:
                changes.update(document_id=citations[0]['document_id'],run_id=None)
        if (historical:=remaining(r.get('superseded_evidence',[])))!=r.get('superseded_evidence',[]):
            changes['superseded_evidence']=historical
        for key in ('consolidated_into','equivalent_to','possible_duplicate_of','possible_conflict_with','upgrade_of'):
            if r.get(key) in removed: changes[key]=None
        if changes:
            DB.put(c,w,'requirement',{**r,**changes,'revision':r['revision']+1},r['id'])
            revised.add(r['id'])
    for issue in DB.list(c,w,'issue'):
        if removed.intersection(issue['requirement_ids']) or remaining(issue['evidence'])!=issue['evidence']:
            DB.delete(c,w,'issue',issue['id'])
    retained_drafts=set()
    for draft_ in DB.list(c,w,'draft'):
        if draft_['requirement_id'] in removed:
            DB.delete(c,w,'draft',draft_['id'])
            continue
        retained_drafts.add(draft_['id'])
        if draft_['requirement_id'] in revised:
            DB.put(c,w,'draft',{**draft_,'review':'pending','stale':True,'revision':draft_['revision']+1,'invalidated_by':'document_deleted'},draft_['id'])
    for kind in ('task','clarification'):
        for item in DB.list(c,w,kind):
            if item.get('requirement_id') in removed: DB.put(c,w,kind,{**item,'requirement_id':None},item['id'])
    for item in DB.list(c,w,'addendum'):
        kept_draft_ids=[i for i in item['affected_draft_ids'] if i in retained_drafts]
        if d in (item['old_document_id'],item['new_document_id']):
            DB.delete(c,w,'addendum',item['id'])
        elif removed.intersection(item['affected_requirement_ids']) or kept_draft_ids!=item['affected_draft_ids']:
            changes={'affected_requirement_ids':[r for r in item['affected_requirement_ids'] if r not in removed],
                     'affected_draft_ids':kept_draft_ids}
            DB.put(c,w,'addendum',{**item,**changes},item['id'])
    for doc in DB.list(c,w,'document'):
        if doc.get('superseded_by')==d:
            DB.put(c,w,'document',{**doc,'superseded_by':None,'revision':doc.get('revision',1)+1},doc['id'])
    return len(removed)

@api.delete('/workspaces/{w}/documents/{d}',summary='Delete a bid or addendum and its source records')
def delete_document(w:str,d:str,expected_revision:int=Query(...,ge=1)):
    with acquired_model():
        with DB.tx() as c:
            doc=editable_document(c,w,d,expected_revision)
            count=remove_document_records(c,w,d)
            DB.delete_document_source(c,w,doc)
            invalidate(c,w,'document_deleted')
            DB.log(c,w,'document_deleted',{'document_id':d,'name':doc['name'],'removed_requirements':count})
        DB.clean_deleted_blobs()
    return {'document_id':d,'removed_requirements':count}

@api.get('/workspaces/{w}/documents/{d}/original')
def original(w:str,d:str):
    with DB.tx() as c:
        doc=DB.get(c,w,'document',d); DB.log(c,w,'original_downloaded',{'document_id':d}); return FileResponse(DB.blob(doc['sha256']),filename=Path(doc['name']).name,media_type='application/octet-stream',headers={'X-Content-Type-Options':'nosniff'})
@api.get('/workspaces/{w}/documents/{d}/blocks')
def blocks(w:str,d:str,offset:int=Query(0,ge=0),limit:int=Query(100,ge=1,le=500)):
    with DB.tx() as c:
        doc=DB.get(c,w,'document',d)
        rows=document_blocks(DB,c,w,doc)
        return {'total':len(rows),'items':[{k:v for k,v in b.items() if k!='embedding'} for b in rows[offset:offset+limit]]}

@api.post('/workspaces/{w}/documents/{d}/reparse')
def reparse(w:str,d:str,v:ParseRequest):
    with acquired_model():
        with DB.tx() as c:
            doc=DB.get(c,w,'document',d)
            if not doc['active'] or doc['role']=='knowledge': raise Conflict('Refresh parsing for active bid and addendum files only')
        try: parsed=parse(doc['name'],DB.blob(doc['sha256']).read_bytes(),ocr=v.ocr,tables=v.tables)
        except ValueError as error: raise HTTPException(422,str(error)) from error
        if not parsed.blocks: raise HTTPException(422,'No readable blocks in the refreshed parse. '+'. '.join(parsed.warnings)[:600])
        with DB.tx() as c:
            current=DB.get(c,w,'document',d)
            if not current['active']: raise Conflict('Document was superseded during parsing')
            if current.get('parser_version')==PARSER_VERSION and [(b.locator,b.text,b.context,b.kind,b.method,b.meta) for b in parsed.blocks]==[(b['locator'],b['text'],b['context'],b['kind'],b['method'],b['meta']) for b in document_blocks(DB,c,w,current)]:
                return current
            revision=current.get('source_revision',1)+1
            for b in parsed.blocks: DB.put(c,w,'block',{**asdict(b),'document_id':d,'source_revision':revision})
            doc=DB.put(c,w,'document',{**current,'source_revision':revision,'revision':current.get('revision',1)+1,'parser_version':PARSER_VERSION,'block_count':len(parsed.blocks),
                       'parse_status':'review_required' if parsed.warnings else 'parsed','warnings':parsed.warnings,'extraction_status':'not_started'},d)
            invalidate(c,w,'source_reparsed')
            DB.log(c,w,'document_reparsed',{'document_id':d,'source_revision':revision,'block_count':len(parsed.blocks)})
            return doc
@api.get('/workspaces/{w}/evidence/{b}')
def evidence(w:str,b:str):
    with DB.tx() as c:
        x=DB.get(c,w,'block',b); x.pop('embedding',None); return x

# Serialize all model work in the single-worker local application.
LOCK=threading.Lock()
@contextmanager
def model_session(*,embedding_only=False):
    with acquired_model():
        m=model_config.open_model(DB,Ollama,embedding_only=embedding_only)
        try: yield m
        finally: m.close()

def finish_extraction(w,run,parts,model):
    try: return execute(DB,w,run,parts,model)
    finally:
        try: model.close()
        finally: LOCK.release()

@api.post('/workspaces/{w}/documents/{d}/extract',responses={202:{'description':'Extraction queued with persisted run ID'}})
def extract(w:str,d:str,v:ExtractRequest):
    if not LOCK.acquire(blocking=False): raise Conflict('Another model operation is running; retry after completion')
    m=None
    try:
        m=model_config.open_model(DB,Ollama); run,parts=prepare(DB,w,d,m,v.second_pass,invalidate)
    except BaseException:
        try:
            if m: m.close()
        finally: LOCK.release()
        raise
    if parts is None:
        try: return public_run(run)
        finally:
            try: m.close()
            finally: LOCK.release()
    if v.background:
        response=JSONResponse(status_code=202,content=public_run(run))
        try: threading.Thread(target=finish_extraction,args=(w,run,parts,m),name=f"extraction-{run['id'][:8]}",daemon=True).start()
        except RuntimeError:
            try: m.close()
            finally: LOCK.release()
            raise ModelError('Could not start the extraction worker; retry to resume the queued run','worker_start_failed')
        return response
    return finish_extraction(w,run,parts,m)
@api.get('/workspaces/{w}/runs')
def runs(w:str):
    with DB.tx() as c: return [public_run(run) for run in DB.list(c,w,'run')]
@api.get('/workspaces/{w}/runs/{r}/coverage')
def run_coverage(w:str,r:str,offset:int=Query(0,ge=0),limit:int=Query(100,ge=1,le=500)):
    with DB.tx() as c:
        run=DB.get(c,w,'run',r); rows=source_coverage(DB,c,w,run)
        return {'total':len(rows),'items':rows[offset:offset+limit]}
@api.post('/workspaces/{w}/issues/analyze')
def analyze_issues(w:str,v:IssueRequest):
    # Explicit bounded cross-check, not a claim of exhaustive cross-document analysis.
    import json
    with model_session() as m:
        with DB.tx() as c:
            reqs=[DB.get(c,w,'requirement',r) for r in dict.fromkeys(v.requirement_ids)]
            if len(reqs)<2 or any(not r['active'] or r['review']=='rejected' for r in reqs): raise Conflict('Select at least two active non-rejected requirements')
            ix={e['block_id']:DB.get(c,w,'block',e['block_id']) for r in reqs for e in r['evidence']}
        payload={'requirements':[{'id':r['id'],'statement':r['statement'],'type':r['type'],'evidence':r['evidence']} for r in reqs],'source_blocks':[source(b) for b in ix.values()]}
        if len(json.dumps(payload,ensure_ascii=False))>24000: raise HTTPException(422,'Selected evidence exceeds context budget; analyze smaller groups')
        identity=m.identity(); result=m.generate(IssueList,'Compare selected requirements against source evidence. Flag contradictions, inconsistent deadlines or quantities, ambiguities, missing prerequisites, and propose clarification questions. Do not resolve contradictions or claim missing information across documents not supplied. Include affected requirement IDs and exact evidence quotes.',payload)
        out=[]; rejected=0; ids={r['id'] for r in reqs}
        with DB.tx() as c:
            if any(DB.get(c,w,'requirement',r['id'])['revision']!=r['revision'] for r in reqs): raise Conflict('Requirements changed during analysis')
            for item in result.issues:
                ev=checked(item.evidence,ix)
                if not ev or not set(item.requirement_ids)<=ids: rejected+=1; continue
                out.append(DB.put(c,w,'issue',{**item.model_dump(exclude={'evidence'}),'evidence':ev,'review':'pending','requirement_revisions':{r['id']:r['revision'] for r in reqs if r['id'] in item.requirement_ids},'model':m.model,'model_digest':identity.get(m.model),'prompt_version':PROMPT_VERSION}))
            invalidate(c,w,'issue_analysis'); DB.log(c,w,'issues_analyzed',{'issues':out,'rejected':rejected,'scope':list(ids)})
        return {'issues':out,'rejected':rejected,'scope':'selected_requirements_only'}
@api.get('/workspaces/{w}/issues')
def issue_list(w:str):
    with DB.tx() as c: return DB.list(c,w,'issue')
@api.post('/workspaces/{w}/issues/{i}/review')
def issue_review(w:str,i:str,decision:Literal['confirmed','dismissed'],rationale:str=Query(...,min_length=1)):
    with DB.tx() as c:
        old=DB.get(c,w,'issue',i); x=DB.put(c,w,'issue',{**old,'review':decision,'review_rationale':rationale},i); invalidate(c,w,'issue_reviewed'); DB.log(c,w,'issue_reviewed',x); return x
@api.get('/workspaces/{w}/requirements')
def requirements(w:str):
    with DB.tx() as c: rows=DB.list(c,w,'requirement')
    return [{**row,
             'normalized_requirement':row.get('normalized_requirement') or row.get('checklist_text') or row['statement'],
             'normalization_status':('normalized' if row.get('normalized_requirement') or row.get('checklist_text') else 'source_text'),
             'contextual_interpretation':row.get('contextual_interpretation') or {'section':row.get('source_context','')},
             'checklist_status':checklist_status(row)} for row in historical_duplicate_flags(rows)]
@api.post('/workspaces/{w}/requirements')
def manual_requirement(w:str,v:ManualRequirement):
    with DB.tx() as c:
        ix={e.block_id:DB.get(c,w,'block',e.block_id) for e in v.evidence}
        citations=checked(v.evidence,ix)
        if not citations: raise HTTPException(422,'Evidence quote does not match original block')
        ids={e['document_id'] for e in citations}
        if len(ids)!=1: raise HTTPException(422,'Create one source document requirement at a time')
        doc=DB.get(c,w,'document',next(iter(ids)))
        if not doc['active'] or doc['role']=='knowledge': raise Conflict('Use active bid evidence')
        r=DB.put(c,w,'requirement',{**v.model_dump(exclude={'evidence'}),'document_id':doc['id'],'evidence':citations,'active':True,'revision':1,'review':'pending','disposition':'pending_review','owner':'','response':'','uncertainty':'human_authored_review_required','model':None})
        invalidate(c,w,'manual_requirement'); DB.log(c,w,'manual_requirement_created',r); return r
@api.patch('/workspaces/{w}/requirements/{r}')
def review(w:str,r:str,v:Review):
    with DB.tx() as c:
        old=DB.get(c,w,'requirement',r)
        if old['revision']!=v.expected_revision: raise Conflict('Record changed; reload')
        if not old['active']: raise Conflict('Superseded requirement')
        changes=v.model_dump(exclude_none=True,exclude={'expected_revision'})
        if any(value in changes and changes[value]!=old.get(value) for value in ('statement','type','mandatory')):
            changes['checklist_text']=None
            changes['normalized_requirement']=None
            changes['contextual_interpretation']={k:v for k,v in old.get('contextual_interpretation',{}).items() if k!='note'}
        if any(value in changes and changes[value]!=old.get(value) for value in ('statement','type','mandatory','category')):
            changes['compliance_explanation']=None
        if changes.get('statement',old['statement'])!=old['statement']: changes['human_edited_statement']=True
        if v.review=='accepted' and v.disposition=='compliant' and not v.response.strip(): raise HTTPException(422,'Compliant requires human-reviewed response')
        new=DB.put(c,w,'requirement',{**old,**changes,'revision':old['revision']+1,'reviewed_at':now()},r)
        invalidate_drafts(c,w,'requirement_edited',requirement=r); invalidate(c,w,'requirement_edited'); DB.log(c,w,'requirement_reviewed',{'before':old,'after':new}); return new

@api.post('/workspaces/{w}/requirements/{r}/explain',summary='Generate a source-checked plain-language explanation')
def explain(w:str,r:str):
    with model_session() as model:
        with DB.tx() as c:
            requirement=DB.get(c,w,'requirement',r)
            if not requirement['active'] or requirement['review']=='rejected': raise Conflict('Choose an active, non-rejected requirement')
        explanation=explain_requirement(model,requirement)
        with DB.tx() as c:
            if DB.get(c,w,'requirement',r)!=requirement: raise Conflict('Requirement changed during generation. Refresh and try again.')
            DB.put(c,w,'requirement',{**requirement,'compliance_explanation':explanation},r)
            DB.log(c,w,'requirement_explained',{'requirement_id':r,'model':model.model,'prompt_version':PROMPT_VERSION})
        return explanation

@api.post('/workspaces/{w}/documents/{d}/knowledge-approval')
def knowledge_approval(w:str,d:str,v:KnowledgeApproval):
    if v.expires_at and v.expires_at.tzinfo is None: raise HTTPException(422,'Expiry must include timezone')
    if v.approved and v.expires_at and v.expires_at<=datetime.now(timezone.utc): raise HTTPException(422,'Cannot approve expired knowledge')
    with DB.tx() as c:
        doc=DB.get(c,w,'document',d)
        if doc['role']!='knowledge' or not doc['active'] or not doc['block_count']: raise Conflict('Not an active readable knowledge document')
        doc=DB.put(c,w,'document',{**doc,**v.model_dump(mode='json'),'approved_at':now()},d)
        invalidate_drafts(c,w,'knowledge_changed',document=d); invalidate(c,w,'knowledge_changed'); DB.log(c,w,'knowledge_reviewed',doc); return doc

def eligible(doc):
    return doc['role']=='knowledge' and doc['active'] and doc['approved'] and (not doc.get('expires_at') or datetime.fromisoformat(doc['expires_at'].replace('Z','+00:00'))>datetime.now(timezone.utc))
def knowledge_blocks(c,w):
    ids={d['id'] for d in DB.list(c,w,'document') if eligible(d)}; return [b for b in DB.list(c,w,'block') if b['document_id'] in ids]
@api.post('/workspaces/{w}/knowledge/index')
def index(w:str):
    with model_session(embedding_only=True) as m:
        digest=m.identity().get(m.embedding)
        if not digest: raise ModelError('Activate an installed embedding model in AI Configuration','model_missing')
        with DB.tx() as c: bs=[b for b in knowledge_blocks(c,w) if not b.get('embedding') or b.get('embedding_model')!=m.embedding or b.get('embedding_digest')!=digest]
        done=0
        for n in range(0,len(bs),16):
            group=bs[n:n+16]; vectors=m.embed([b['context']+'\n'+b['text'] for b in group])
            with DB.tx() as c:
                for b,vec in zip(group,vectors):
                    if eligible(DB.get(c,w,'document',b['document_id'])):
                        DB.put(c,w,'block',{**b,'embedding':vec,'embedding_model':m.embedding,'embedding_digest':digest},b['id']); done+=1
        with DB.tx() as c: DB.log(c,w,'knowledge_indexed',{'count':done,'model':m.embedding,'digest':digest})
        return {'indexed':done}
@api.post('/workspaces/{w}/knowledge/search')
def search(w:str,v:QueryRequest):
    with model_session(embedding_only=True) as m:
        with DB.tx() as c: bs=knowledge_blocks(c,w)
        hits,mode=retrieve(m,v.query,bs,v.k)
        with DB.tx() as c:
            ids={d['id'] for d in DB.list(c,w,'document') if eligible(d)}; hits=[h for h in hits if h['document_id'] in ids]; DB.log(c,w,'knowledge_search',{'query':v.query,'mode':mode,'block_ids':[h['id'] for h in hits]})
        return {'mode':mode,'items':hits}
@api.post('/workspaces/{w}/requirements/{r}/draft')
def generate_draft(w:str,r:str):
    with model_session() as m:
        with DB.tx() as c:
            req=DB.get(c,w,'requirement',r)
            if not req['active'] or req['review']!='accepted': raise Conflict('Accept requirement extraction before drafting')
            bs=knowledge_blocks(c,w)
        statement=req.get('normalized_requirement') or req['statement']
        hits,mode=retrieve(getattr(m,'local',m),statement,bs,8)
        identity=m.identity() if hits else {}
        output=draft(m,statement,hits)
        with DB.tx() as c:
            current=DB.get(c,w,'requirement',r)
            if current['revision']!=req['revision'] or not current['active']: raise Conflict('Requirement changed during generation')
            if any(not eligible(DB.get(c,w,'document',b['document_id'])) for b in hits): raise Conflict('Knowledge eligibility changed')
            record=DB.put(c,w,'draft',{**output,'requirement_id':r,'requirement_revision':req['revision'],'retrieval_mode':mode,'retrieved_block_ids':[b['id'] for b in hits],'model_digest':identity.get(m.model),'revision':1,'stale':False,'response':'\n'.join(x['text'] for x in output['claims'])})
            invalidate(c,w,'draft_generated'); DB.log(c,w,'draft_generated',record); return record
@api.get('/workspaces/{w}/drafts')
def drafts(w:str):
    with DB.tx() as c: return DB.list(c,w,'draft')
@api.patch('/workspaces/{w}/drafts/{d}')
def review_draft(w:str,d:str,v:DraftReview):
    with DB.tx() as c:
        old=DB.get(c,w,'draft',d)
        if old['revision']!=v.expected_revision or old['stale']: raise Conflict('Draft changed or stale; regenerate')
        if v.review=='accepted' and (not v.response.strip() or not old['claims']): raise Conflict('Cannot accept empty/unsupported AI draft; use manual requirement response')
        if v.review=='accepted' and any(not eligible(DB.get(c,w,'document',e['document_id'])) for claim in old['claims'] for e in claim['evidence']): raise Conflict('Evidence expired or revoked')
        new=DB.put(c,w,'draft',{**old,**v.model_dump(exclude={'expected_revision'}),'revision':old['revision']+1,'human_edited':v.response!=old['response'],'reviewed_at':now()},d)
        invalidate(c,w,'draft_reviewed'); DB.log(c,w,'draft_reviewed',{'before':old,'after':new}); return new

@api.post('/workspaces/{w}/documents/{d}/supersede')
def supersede(w:str,d:str,v:Supersede):
    with DB.tx() as c:
        old=DB.get(c,w,'document',d); new=DB.get(c,w,'document',v.replacement_document_id)
        if d==new['id'] or not old['active'] or not new['active'] or old['role']=='knowledge' or new['role']=='knowledge': raise Conflict('Use distinct active bid documents; supplemental addenda must not supersede entire source')
        if new['extraction_status']!='complete': raise Conflict('Extract and review replacement before superseding')
        rows=DB.list(c,w,'requirement')
        replacement=[r for r in rows if r['active'] and (r['document_id']==new['id'] or
                     any(e['document_id']==new['id'] for e in r['evidence']))]
        if not replacement or any(r['review']=='pending' for r in replacement): raise Conflict('Review all replacement requirements first')
        compared=any(a['old_document_id']==d and a['new_document_id']==new['id'] and a['status']=='reviewed' for a in DB.list(c,w,'addendum'))
        if not compared: raise Conflict('Compare and acknowledge version impact first')
        for r in rows:
            if not r['active']: continue
            retired=[e for e in r['evidence'] if e['document_id']==d]
            if r['document_id']!=d and not retired: continue
            remaining=[e for e in r['evidence'] if e['document_id']!=d]
            updates={'active':False} if not remaining else {
                'document_id':remaining[0]['document_id'],'evidence':remaining,
                'compliance_explanation':None,
                'superseded_evidence':[*r.get('superseded_evidence',[]),*retired]}
            DB.put(c,w,'requirement',{**r,**updates,'revision':r['revision']+1},r['id'])
            invalidate_drafts(c,w,'source_superseded',requirement=r['id'])
        old=DB.put(c,w,'document',{**old,'active':False,'superseded_by':new['id'],'supersession_rationale':v.rationale,'revision':old.get('revision',1)+1},d)
        invalidate(c,w,'source_superseded'); DB.log(c,w,'source_superseded',old); return old
@api.post('/workspaces/{w}/addenda/compare')
def addendum(w:str,v:Addendum):
    with DB.tx() as c:
        a=DB.get(c,w,'document',v.old_document_id); b=DB.get(c,w,'document',v.new_document_id)
        if a['id']==b['id'] or a['role']=='knowledge' or b['role']=='knowledge': raise Conflict('Compare distinct bid/addendum documents')
        old=document_blocks(DB,c,w,a); new=document_blocks(DB,c,w,b)
        matcher=difflib.SequenceMatcher(a=[norm(x['text']) for x in old],b=[norm(x['text']) for x in new],autojunk=True)
        changes=[{'type':tag,'old_block_ids':[x['id'] for x in old[i:j]],'new_block_ids':[x['id'] for x in new[k:l]]} for tag,i,j,k,l in matcher.get_opcodes() if tag!='equal']
        changed={x for ch in changes for x in ch['old_block_ids']}; impacted=[r['id'] for r in DB.list(c,w,'requirement') if any(e['block_id'] in changed for e in r['evidence'])]
        tasks=[t['id'] for t in DB.list(c,w,'task') if t.get('requirement_id') in impacted]; drafts_=[d['id'] for d in DB.list(c,w,'draft') if d['requirement_id'] in impacted]
        record=DB.put(c,w,'addendum',{**v.model_dump(),'changes':changes,'affected_requirement_ids':impacted,'affected_task_ids':tasks,'affected_draft_ids':drafts_,'status':'manual_review_required','pricing_impact':'manual_review_required'})
        invalidate(c,w,'addendum_comparison'); DB.log(c,w,'addendum_compared',record); return record

@api.post('/workspaces/{w}/addenda/{comparison}/acknowledge')
def acknowledge(w:str,comparison:str,rationale:str=Query(...,min_length=1)):
    with DB.tx() as c:
        a=DB.get(c,w,'addendum',comparison); a=DB.put(c,w,'addendum',{**a,'status':'reviewed','review_rationale':rationale},comparison); invalidate(c,w,'addendum_reviewed'); DB.log(c,w,'addendum_reviewed',a); return a

@api.get('/workspaces/{w}/work/{kind}')
def work_list(w:str,kind:Literal['task','clarification']):
    with DB.tx() as c: return DB.list(c,w,kind)
@api.post('/workspaces/{w}/work/{kind}')
def work_create(w:str,kind:Literal['task','clarification'],v:WorkItem):
    with DB.tx() as c:
        if v.requirement_id: DB.get(c,w,'requirement',v.requirement_id)
        x=DB.put(c,w,kind,v.model_dump()); invalidate(c,w,'work_changed'); DB.log(c,w,kind+'_created',x); return x
@api.patch('/workspaces/{w}/work/{kind}/{i}')
def work_edit(w:str,kind:Literal['task','clarification'],i:str,v:WorkItem):
    with DB.tx() as c:
        old=DB.get(c,w,kind,i)
        if v.requirement_id: DB.get(c,w,'requirement',v.requirement_id)
        x=DB.put(c,w,kind,v.model_dump(),i); invalidate(c,w,'work_changed'); DB.log(c,w,kind+'_edited',{'before':old,'after':x}); return x

def validate(c,w,approvals=True):
    docs=DB.list(c,w,'document'); reqs=[r for r in DB.list(c,w,'requirement') if r['active']]; issues=[]
    def issue(code,status,detail): issues.append({'code':code,'status':status,'detail':detail})
    bid=[d for d in docs if d['active'] and d['role']!='knowledge']
    if not bid or not reqs: issue('NO_REQUIREMENTS','fail','No extracted bid requirements')
    for d in bid:
        if d['extraction_status']!='complete': issue('EXTRACTION_INCOMPLETE','fail',d['name'])
        if d['warnings']: issue('PARSER_WARNINGS','manual_review',d['name'])
    for r in reqs:
        if r['review']=='pending': issue('PENDING_REQUIREMENT','fail',r['id'])
        contextual=r['type'] in ('objective','assumption','risk') or ('source_segment' in r and r['type'] in NON_OBLIGATIONS)
        if r['review']=='accepted' and not contextual and r['mandatory'] in ('yes','unknown') and (r['disposition'] not in ('compliant','not_applicable') or not r['response'].strip()): issue('UNRESOLVED_REQUIREMENT','fail',r['id'])
        if r['review']=='accepted' and r['type'] in ('deadline','contract','pricing','submission','form'): issue('SPECIALIST_REVIEW','manual_review',r['id'])
    for k in ('task','clarification'):
        for t in DB.list(c,w,k):
            if t['status']!='closed': issue('OPEN_'+k.upper(),'fail',t['id'])
    for i in DB.list(c,w,'issue'):
        if i['review']=='pending': issue('AI_ISSUE_UNREVIEWED','fail',i['id'])
        if i['review']=='confirmed': issue('CONFIRMED_ISSUE','manual_review',i['id'])
    for a in DB.list(c,w,'addendum'):
        if a['status']!='reviewed': issue('ADDENDUM_UNREVIEWED','fail',a['id'])
    for d in DB.list(c,w,'draft'):
        if d['review']=='accepted' and any(not eligible(DB.get(c,w,'document',e['document_id'])) for claim in d['claims'] for e in claim['evidence']): issue('EXPIRED_EVIDENCE','fail',d['id'])
    issue('FORMAT_AND_CROSS_DOCUMENT_CHECKS','manual_review','Template, signature, deadline, pricing and semantic consistency require human verification in this pilot')
    if approvals:
        ok={a['role'] for a in DB.list(c,w,'approval') if a['current'] and a['decision']=='approved'}
        for role in ('SME','finance','legal','security','executive'):
            if role not in ok: issue('MISSING_APPROVAL','fail',role)
    return {'checks':issues,'blocking_count':sum(i['status']=='fail' for i in issues),'manual_review_count':sum(i['status']=='manual_review' for i in issues),'production_release_supported':False}
@api.get('/workspaces/{w}/validation')
def validation(w:str):
    with DB.tx() as c: return validate(c,w)
@api.post('/workspaces/{w}/approvals')
def approval(w:str,v:Approval):
    with DB.tx() as c:
        if v.decision=='approved' and validate(c,w,False)['blocking_count']: raise Conflict('Resolve blocking issues first')
        for a in DB.list(c,w,'approval'):
            if a['role']==v.role and a['current']: DB.put(c,w,'approval',{**a,'current':False},a['id'])
        a=DB.put(c,w,'approval',{**v.model_dump(),'current':True,'pilot_only':True}); DB.log(c,w,'approval_recorded',a); return a
@api.get('/workspaces/{w}/approvals')
def approvals(w:str):
    with DB.tx() as c: return DB.list(c,w,'approval')
@api.post('/workspaces/{w}/submissions')
def submission(w:str,v:Submission):
    if v.submitted_at.tzinfo is None: raise HTTPException(422,'Submission time requires timezone')
    with DB.tx() as c:
        # External submission receipt only; this endpoint cannot send or authorize an offer.
        x=DB.put(c,w,'submission',{**v.model_dump(mode='json'),'externally_submitted':True,'pilot_only':True}); DB.log(c,w,'external_submission_recorded',x); return x
@api.post('/workspaces/{w}/outcomes')
def outcome(w:str,v:Outcome):
    with DB.tx() as c:
        x=DB.put(c,w,'outcome',v.model_dump()); DB.log(c,w,'outcome_recorded',x); return x
@api.get('/workspaces/{w}/history/{kind}')
def history(w:str,kind:Literal['submission','outcome','addendum']):
    with DB.tx() as c: return DB.list(c,w,kind)
@api.get('/workspaces/{w}/audit')
def audit(w:str):
    with DB.tx() as c: return DB.audit(c,w)

def safe_cell(value):
    value=str(value or '')
    # No spreadsheet formula injection. Excel cell limits explicit.
    if value.lstrip().startswith(('=','+','-','@')) or value.startswith(('\t','\r','\n')): value="'"+value
    value=re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]','�',value)
    return value if len(value)<=32767 else value[:32730]+' [TRUNCATED: see JSON export]'
@api.get('/workspaces/{w}/export/{fmt}')
def export(w:str,fmt:Literal['xlsx','docx','pdf','json','zip']):
    from openpyxl import Workbook
    from docx import Document
    from openpyxl.styles import Font
    import json
    with DB.tx() as c:
        ws=DB.workspace(c,w); reqs=DB.list(c,w,'requirement'); ds=DB.list(c,w,'draft'); docs=DB.list(c,w,'document'); report=validate(c,w); data={'workspace':ws,'documents':docs,'requirements':reqs,'drafts':ds,'validation':report,'tasks':DB.list(c,w,'task'),'clarifications':DB.list(c,w,'clarification'),'approvals':DB.list(c,w,'approval'),'addenda':DB.list(c,w,'addendum'),'issues':DB.list(c,w,'issue'),'submissions':DB.list(c,w,'submission'),'outcomes':DB.list(c,w,'outcome'),'audit':DB.audit(c,w),'runs':DB.list(c,w,'run')}; DB.log(c,w,'pilot_export',{'format':fmt})
    names={d['id']:d['name'] for d in docs}
    def cites(es): return '\n'.join(f"{names.get(e['document_id'],e['document_id'])} | {e['locator']} | {e['quote']}" for e in es)
    def xlsx():
        wb=Workbook(); s=wb.active; s.title='Compliance'; cols=['ID','Type','Category','Requirement','Mandatory','Priority','Review','Disposition','Owner','Response','Rationale','Evidence','Active']; s.append(cols)
        for r in reqs: s.append([safe_cell(x) for x in [r['id'],r['type'],r['category'],r['statement'],r['mandatory'],r['priority'],r['review'],r['disposition'],r['owner'],r['response'],r['rationale'],cites(r['evidence']),r['active']]])
        s.freeze_panes='A2'; s.auto_filter.ref=s.dimensions
        for cell in s[1]: cell.font=Font(bold=True)
        for col,width in {'A':34,'B':18,'C':18,'D':75,'E':15,'F':15,'G':15,'H':22,'I':20,'J':65,'K':45,'L':95,'M':12}.items(): s.column_dimensions[col].width=width
        s2=wb.create_sheet('Validation'); s2.append(['Code','Status','Detail']);
        for i in report['checks']: s2.append([safe_cell(i[k]) for k in ('code','status','detail')])
        s3=wb.create_sheet('Notice'); s3.append(['PILOT DRAFT — NOT SUBMISSION READY']); out=io.BytesIO(); wb.save(out); return out.getvalue()
    def docx():
        d=Document(); d.add_heading(ws['title'],0); d.add_paragraph('PILOT DRAFT — NOT SUBMISSION READY'); d.add_heading('Compliance and responses',1)
        for r in reqs:
            d.add_heading(r['statement'][:150],2); d.add_paragraph(r['statement']); d.add_paragraph(f"Review: {r['review']} | Disposition: {r['disposition']}"); d.add_paragraph(r['response'] or 'Response pending'); d.add_paragraph(cites(r['evidence']))
            for dr in ds:
                if dr['requirement_id']==r['id']:
                    d.add_paragraph(f"AI draft ({dr['review']}; stale={dr['stale']}): {dr['response']}"); d.add_paragraph('Gaps: '+'; '.join(dr['gaps']))
                    for claim in dr['claims']: d.add_paragraph(claim['text']+'\n'+cites(claim['evidence']))
        out=io.BytesIO(); d.save(out); return out.getvalue()
    def pdf():
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from xml.sax.saxutils import escape
        out=io.BytesIO(); styles=getSampleStyleSheet()
        font=os.getenv('RFP_PDF_FONT')
        if font:
            pdfmetrics.registerFont(TTFont('PilotFont',font))
            for st in styles.byName.values(): st.fontName='PilotFont'
        def para(t,style='BodyText'):
            return Paragraph(escape(re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]','�',str(t))).replace('\n','<br/>'),styles[style])
        story=[para(ws['title'],'Title'),para('PILOT DRAFT — NOT SUBMISSION READY','Heading2'),para('Compliance summary; verify PDF font coverage and use DOCX/JSON for full evidence.')]
        for r in reqs:
            story.extend([para(r['statement'],'Heading3'),para(f"{r['review']} | {r['disposition']} | Mandatory: {r['mandatory']}"),para(r['response'] or 'Response pending'),para(cites(r['evidence'])),Spacer(1,8)])
        SimpleDocTemplate(out,pagesize=A4).build(story); return out.getvalue()
    j=json.dumps(data,ensure_ascii=False,indent=2).encode()
    if fmt=='json': b=j
    elif fmt=='xlsx': b=xlsx()
    elif fmt=='docx': b=docx()
    elif fmt=='pdf': b=pdf()
    else:
        out=io.BytesIO()
        with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z: z.writestr('compliance.xlsx',xlsx()); z.writestr('responses.docx',docx()); z.writestr('metadata.json',j); z.writestr('compliance.pdf',pdf())
        b=out.getvalue()
    return StreamingResponse(io.BytesIO(b),media_type='application/octet-stream',headers={'Content-Disposition':f'attachment; filename="pilot-{w}.{fmt}"','X-Content-Type-Options':'nosniff'})
app.include_router(api)
