"""Shared generation selection and an independent local knowledge embedding model."""
import logging
import os
import threading

import httpx

from ai import DEFAULT_EMBEDDING, DEFAULT_MODEL, ModelError, Ollama, require_available_model
from claude import CLAUDE_MODELS, Claude, protect, unprotect
from model_policy import is_retired_model

LOG=logging.getLogger(__name__)
MODELS={
    'gemma4:12b': {'label':'Gemma 4 12B','weight_gb':8.0,'offload':True},
    'qwen3.5:4b': {'label':'Qwen 3.5 4B','weight_gb':3.3},
    'qwen3:4b': {'label':'Qwen 3 4B','weight_gb':2.5},
}
EMBEDDINGS={
    'qwen3-embedding:0.6b': {'label':'Qwen3 Embedding 0.6B','weight_gb':0.6},
    'qwen3-embedding:4b': {'label':'Qwen3 Embedding 4B','weight_gb':2.5},
}
STATE_LOCK=threading.Lock()
operation={}


def local_generation_default():
    name=os.getenv('RFP_LLM',DEFAULT_MODEL)
    return DEFAULT_MODEL if is_retired_model(name) else name


def selected_local(db):
    value=db.setting('generation_model',local_generation_default())
    if is_retired_model(value): value=local_generation_default()
    return value if isinstance(value,str) and value and not value.lower().endswith((':cloud','-cloud','.cloud')) else DEFAULT_MODEL


def selected_embedding(db):
    saved=db.setting('embedding_model')
    if saved and not is_retired_model(saved): return saved
    configured=os.getenv('RFP_EMBED',DEFAULT_EMBEDDING)
    return DEFAULT_EMBEDDING if is_retired_model(configured) else configured


def migrate_retired_selections(db):
    selectors={'generation_model':selected_local,'embedding_model':selected_embedding}
    replacements={key:select(db) for key,select in selectors.items() if is_retired_model(db.setting(key))}
    if replacements: db.set_settings(replacements)


def cloud_config(db):
    return db.setting('claude_configuration') or {}


def generation(db):
    local=selected_local(db); cloud=cloud_config(db)
    if cloud.get('active') and cloud.get('model') in CLAUDE_MODELS:
        return 'claude',cloud['model'],local
    return 'ollama',local,local


def selected(db):
    return generation(db)[1]


def open_model(db, ollama=Ollama, *, embedding_only=False):
    cloud=cloud_config(db)
    key=unprotect(cloud.get('protected_key')) if not embedding_only and cloud.get('active') else None
    local=ollama(selected_local(db))
    try:
        local.embedding=selected_embedding(db)
        return Claude(cloud['model'],key,local) if key else local
    except BaseException:
        local.close()
        raise


def update(**changes):
    with STATE_LOCK: operation.update(changes)


def config(db):
    installed={}; resident={}; problem=None; model=None
    try:
        model=Ollama(selected_local(db)); installed=model.identity(); resident={r['name']:r for r in model.resident()}
    except (ModelError,httpx.HTTPError,ValueError,KeyError) as error:
        problem=str(error) if isinstance(error,ModelError) else 'Ollama model status is unavailable'
    finally:
        if model: model.close()
    # Ready is published after persistence. Take that snapshot before reading the selections.
    with STATE_LOCK: current=operation.copy() or None
    provider,active,local=generation(db)
    cloud=cloud_config(db)
    embedding=selected_embedding(db)
    def catalog(entries,selected_name,active_name):
        names={**entries}
        if selected_name not in names: names[selected_name]={'label':selected_name,'weight_gb':None}
        return [{'name':name,**props,'installed':name in installed,'active':name==active_name,'resident':name in resident,
                 'bytes_in_vram':resident.get(name,{}).get('size_vram'),'resident_size':resident.get(name,{}).get('size')}
                for name,props in names.items()]
    return {'active_model':active,'active_provider':provider,'embedding_model':embedding,'error':problem,'operation':current,
            'models':catalog(MODELS,local,active if provider=='ollama' else None),
            'embedding_models':catalog(EMBEDDINGS,embedding,embedding),
            'claude':{'key_saved':bool(cloud.get('protected_key')),
                      'models':[{'name':name,'label':label,'active':provider=='claude' and name==active}
                                for name,label in CLAUDE_MODELS.items()]}}


def start_operation(name,kind='generation'):
    with STATE_LOCK:
        operation.clear(); operation.update(model=name,kind=kind,state='checking')


def activate(db,name,lock,kind='generation'):
    m=None
    try:
        require_available_model(name)
        embedding=kind=='embedding'
        m=Ollama(selected_local(db) if embedding else name)
        if name not in m.identity():
            update(state='downloading',detail='Preparing download')
            m.pull(name,lambda state,completed,total: update(detail=state,completed=completed,total=total))
            if name not in m.identity(): raise ModelError('Downloaded model is missing from Ollama','model_missing')
        update(state='warming',detail='Loading model in Ollama')
        if embedding:
            m.embedding=name
            m.embed(['Knowledge indexing readiness check'])
            db.set_setting('embedding_model',name)
            update(state='ready',detail='Embedding model activated. Re-index approved knowledge to update vectors.')
        else:
            m.warm()
            changes={'generation_model':name}
            cloud=cloud_config(db)
            if cloud.get('active'): changes['claude_configuration']={**cloud,'active':False}
            db.set_settings(changes)
            update(state='ready',detail='Model activated')
    except (ModelError,httpx.HTTPError,ValueError) as error:
        update(state='failed',detail=str(error) if isinstance(error,ModelError) else f'Ollama request failed ({type(error).__name__})')
    except Exception:
        LOG.exception('Model switch failed for %s',name)
        update(state='failed',detail='Could not save the active model. Check backend logs.')
    finally:
        try:
            if m: m.close()
        finally: lock.release()


def activate_claude(db,name,key):
    old=cloud_config(db)
    if not key:
        if not old.get('protected_key'):
            raise ModelError('Paste a Claude API key to activate this model.', 'configuration')
        key=unprotect(old['protected_key'])
    m=Claude(name,key,Ollama(selected_local(db)))
    try:
        m.validate_access()
        db.set_setting('claude_configuration',{'model':name,'protected_key':protect(key),'active':True})
    finally:
        m.close()
    start_operation(name,'claude')
    update(state='ready',detail='Claude model activated')


def disconnect_claude(db):
    db.set_setting('claude_configuration',None)
    with STATE_LOCK:
        if operation.get('kind')=='claude': operation.clear()
