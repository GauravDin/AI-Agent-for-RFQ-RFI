"""Single-operator pilot persistence, workspace scoped. No production tenant/RBAC claims."""
from __future__ import annotations
import os, sqlite3, uuid, json, hashlib
from datetime import datetime, timezone
from pathlib import Path
from contextlib import contextmanager

def now(): return datetime.now(timezone.utc).isoformat()
def uid(): return uuid.uuid4().hex
def dump(v): return json.dumps(v,ensure_ascii=False,default=str)
def sha(data): return hashlib.sha256(data).hexdigest()
class Missing(Exception): pass
class Conflict(Exception): pass

class Store:
    def __init__(self, root=None):
        self.root=Path(root or os.getenv('RFP_DATA_DIR','data')).resolve(); self.root.mkdir(parents=True,exist_ok=True)
        self.files=self.root/'originals'; self.files.mkdir(exist_ok=True)
        self.db=self.root/'pilot.sqlite3'
        with self.tx() as c:
            c.executescript('''CREATE TABLE IF NOT EXISTS workspaces(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS records(workspace TEXT NOT NULL REFERENCES workspaces(id), kind TEXT NOT NULL, id TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(workspace,kind,id));
            CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY AUTOINCREMENT, workspace TEXT NOT NULL, at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS record_document ON records(workspace,kind,json_extract(payload,'$.document_id'));
            CREATE INDEX IF NOT EXISTS audit_ws ON audit(workspace,seq);''')
    @contextmanager
    def tx(self):
        c=sqlite3.connect(self.db,timeout=60); c.row_factory=sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON'); c.execute('PRAGMA journal_mode=WAL'); c.execute('BEGIN IMMEDIATE')
        try: yield c; c.commit()
        except BaseException: c.rollback(); raise
        finally: c.close()
    def workspace(self,c,w,*,deleted=False):
        r=c.execute('SELECT payload FROM workspaces WHERE id=?',(w,)).fetchone()
        if not r: raise Missing('Workspace not found')
        value=json.loads(r[0])
        if (value.get('deleted_at') is not None)!=deleted: raise Missing('Workspace not found')
        return value
    def create(self,c,p):
        w={'id':uid(),'created_at':now(),'revision':1,**p}; c.execute('INSERT INTO workspaces VALUES(?,?)',(w['id'],dump(w))); return w
    def workspaces(self,c,*,deleted=False):
        return [json.loads(r[0]) for r in c.execute(
            "SELECT payload FROM workspaces WHERE (json_extract(payload,'$.deleted_at') IS NOT NULL)=? ORDER BY rowid DESC",
            (deleted,))]
    def change_workspace(self,c,w,changes,expected_revision=None,*,deleted=False):
        before=self.workspace(c,w,deleted=deleted)
        revision=before.get('revision',1)
        if expected_revision is not None and expected_revision!=revision:
            raise Conflict('Workspace changed. Refresh the page and try again.')
        if all(before.get(key)==value for key,value in changes.items()): return before,before
        after={**before,**changes,'revision':revision+1,'updated_at':now()}
        c.execute('UPDATE workspaces SET payload=? WHERE id=?',(dump(after),w))
        return before,after
    def list(self,c,w,k):
        self.workspace(c,w); return [json.loads(r[0]) for r in c.execute('SELECT payload FROM records WHERE workspace=? AND kind=? ORDER BY rowid',(w,k))]
    def for_document(self,c,w,k,d):
        self.workspace(c,w)
        return [json.loads(r[0]) for r in c.execute("SELECT payload FROM records WHERE workspace=? AND kind=? AND json_extract(payload,'$.document_id')=? ORDER BY rowid",(w,k,d))]
    def get(self,c,w,k,i):
        self.workspace(c,w); r=c.execute('SELECT payload FROM records WHERE workspace=? AND kind=? AND id=?',(w,k,i)).fetchone()
        if not r: raise Missing(f'{k} not found')
        return json.loads(r[0])
    def put(self,c,w,k,p,i=None):
        self.workspace(c,w); i=i or uid(); p={**p,'id':i,'updated_at':now()}; c.execute('INSERT INTO records VALUES(?,?,?,?) ON CONFLICT(workspace,kind,id) DO UPDATE SET payload=excluded.payload',(w,k,i,dump(p))); return p
    def log(self,c,w,action,p): c.execute('INSERT INTO audit(workspace,at,actor,action,payload) VALUES(?,?,?,?,?)',(w,now(),'local_operator',action,dump(p)))
    def audit(self,c,w):
        self.workspace(c,w); return [{**dict(r),'payload':json.loads(r['payload'])} for r in c.execute('SELECT * FROM audit WHERE workspace=? ORDER BY seq',(w,))]
    def setting(self,key,default=None):
        with self.tx() as c:
            row=c.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
            return json.loads(row[0]) if row else default
    def set_setting(self,key,value):
        with self.tx() as c:
            c.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,dump(value)))
    def save_blob(self,data):
        h=sha(data); path=self.files/h
        if not path.exists():
            tmp=self.files/(h+'.'+uid()+'.tmp'); tmp.write_bytes(data); os.replace(tmp,path)
        return h
    def blob(self,h):
        if len(h)!=64 or any(x not in '0123456789abcdef' for x in h): raise Missing('Invalid blob')
        p=self.files/h
        if not p.is_file(): raise Missing('Original unavailable')
        return p
