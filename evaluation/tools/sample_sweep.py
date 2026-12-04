"""Local parser inventory. No model calls."""
import argparse, collections, hashlib, json, sys, time, zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'backend'))
from parsers import parse
if __name__=='__main__':
    cli=argparse.ArgumentParser(); cli.add_argument('archive'); cli.add_argument('--ocr',action='store_true'); cli.add_argument('--tables',action='store_true'); cli.add_argument('--out',type=Path,default=ROOT/'.runtime'/'evaluation'/'sample_report.json'); args=cli.parse_args()
    result=[]; started=time.monotonic()
    with zipfile.ZipFile(args.archive) as z:
        for n,i in enumerate((i for i in z.infolist() if not i.is_dir()),1):
            r={'file':i.filename,'format':Path(i.filename).suffix.lower()}
            before=time.monotonic()
            try:
                raw=z.read(i); r['sha256']=hashlib.sha256(raw).hexdigest()
                p=parse(i.filename,raw,ocr=args.ocr,tables=args.tables,embedded_ocr=args.ocr)
                r.update(status='parsed' if p.blocks else 'empty',blocks=len(p.blocks),characters=sum(len(b.text) for b in p.blocks),warnings=p.warnings,
                         methods=dict(collections.Counter(b.method for b in p.blocks)),table_blocks=sum(b.kind=='table' for b in p.blocks),
                         low_confidence=sum(b.meta.get('ocr_confidence',100)<62 for b in p.blocks))
            except Exception as e: r.update(status='error',error=f'{type(e).__name__}: {e}')
            r['seconds']=round(time.monotonic()-before,3)
            result.append(r); print(n,r['format'],r['status'],r.get('blocks',0),flush=True)
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(json.dumps({'ocr':args.ocr,'table_detection':args.tables,'elapsed_seconds':round(time.monotonic()-started,3),
                                        'counts':dict(collections.Counter(r['status'] for r in result)),'files':result},indent=2),encoding='utf-8')
