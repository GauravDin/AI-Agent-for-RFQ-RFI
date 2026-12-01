"""One local generation model, shared by extraction, cross-check and drafting."""
import logging
import os
import threading

import httpx

from ai import DEFAULT_MODEL, ModelError, Ollama

LOG=logging.getLogger(__name__)
MODELS={
    'qwen3.5:4b': {'label':'Qwen 3.5 4B','weight_gb':3.3},
    'qwen3:4b': {'label':'Qwen 3 4B','weight_gb':2.5},
    'qwen3:8b': {'label':'Qwen 3 8B','weight_gb':5.2},
    'qwen3:14b': {'label':'Qwen 3 14B','weight_gb':9.3},
}
STATE_LOCK=threading.Lock()
operation={}


def selected(db):
    value=db.setting('generation_model',os.getenv('RFP_LLM',DEFAULT_MODEL))
    return value if isinstance(value,str) and value and not value.lower().endswith((':cloud','-cloud','.cloud')) else DEFAULT_MODEL


def update(**changes):
    with STATE_LOCK: operation.update(changes)


def config(db):
    active=selected(db)
    installed={}; resident={}; problem=None; model=None
    try:
        model=Ollama(active); installed=model.identity(); resident={r['name']:r for r in model.resident()}
    except (ModelError,httpx.HTTPError,ValueError,KeyError) as error:
        problem=str(error) if isinstance(error,ModelError) else 'Ollama model status is unavailable'
    finally:
        if model: model.close()
    names={**MODELS}
    if active not in names: names[active]={'label':active,'weight_gb':None}
    with STATE_LOCK: current=operation.copy() or None
    return {'active_model':active,'embedding_model':os.getenv('RFP_EMBED','qwen3-embedding:4b'),'error':problem,'operation':current,
            'models':[{'name':name,**properties,'installed':name in installed,'active':name==active,'resident':name in resident,
                       'bytes_in_vram':resident.get(name,{}).get('size_vram'),'resident_size':resident.get(name,{}).get('size')}
                      for name,properties in names.items()]}


def start_operation(name):
    with STATE_LOCK:
        operation.clear(); operation.update(model=name,state='checking')


def activate(db,name,lock):
    m=None
    try:
        m=Ollama(name)
        if name not in m.identity():
            update(state='downloading',detail='Preparing download')
            m.pull(name,lambda state,completed,total: update(detail=state,completed=completed,total=total))
            if name not in m.identity(): raise ModelError('Downloaded model is missing from Ollama','model_missing')
        update(state='warming',detail='Loading model in Ollama')
        m.warm()
        db.set_setting('generation_model',name)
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
