"""Source-first probes and structured controls for the universal extraction regression."""
from dataclasses import asdict
from pathlib import Path, PurePosixPath
import argparse
import hashlib
import json
import time
import zipfile

from benchmark_extraction import Ollama, available_model_argument, benchmark, parse


PROBES={
    'Addendum 04 - Extension of submission of Bid - Oracle Fusion ERP cloud solutions.pdf': (
        'addendum',None,[('revised deadline',['06-06-2022','03.00 pm'],False),
                       ('email notification',['informed over email'],False),('no physical meeting',['no physical meeting'],False)]),
    'SOW_Tata EV.docx': ('implementation',None,[
        ('CRM feedback',['post installation','posting back into siebel'],False),
        ('offline mobile modes',['android and ios','offline mode'],False),
        ('conditional payment confirmation',['payment status','transaction id'],False),
        ('conditional dealer notification',['survey not completed','notify dealer'],False)]),
    'RFQ - Scope of Work.pdf': ('actual_scan',None,[
        ('client support and training',['support','bug fixing','training'],False),
        ('conditional phase schedule',['go live in march','65'],False),
        ('dealer publishing access',['login id','update content'],False),
        ('shop features',['shopping cart','payment gateways'],False)]),
    'Terms and Conditions General Procurement.pdf': ('contract',(0,1),[
        ('prohibit misuse of personal data',['not misuse','personal data'],True),
        ('procure licenses',['procure','necessary licenses','whenever required'],True),
        ('asset transfer permission',['transfer','prior written permission'],True),
        ('statutory records',['maintain all records','submit timely returns'],True),
        ('quarterly proof',['proof of applicable compliances','quarterly'],True),
        ('indemnity upon demand',['indemnify','demand notice'],True)]),
}


def cases(archive,root):
    import pymupdf
    root.mkdir(parents=True,exist_ok=True)
    result=[]
    with zipfile.ZipFile(archive) as z:
        for filename,(kind,pages,labels) in PROBES.items():
            entries=[item for item in z.infolist() if not item.is_dir() and PurePosixPath(item.filename).name==filename]
            if len(entries)!=1: raise ValueError(f'Expected one archive member named {filename}')
            raw=z.read(entries[0]); digest=hashlib.sha256(raw).hexdigest()
            target=root/filename
            if pages:
                with pymupdf.open(stream=raw,filetype='pdf') as original,pymupdf.open() as excerpt:
                    excerpt.insert_pdf(original,from_page=pages[0],to_page=pages[1]); excerpt.save(target,no_new_id=True)
            elif not target.exists() or target.read_bytes()!=raw: target.write_bytes(raw)
            result.append((target,labels,{'sample':kind,'original_sha256':digest,'pages':pages,
                           'source_sha256':hashlib.sha256(target.read_bytes()).hexdigest()}))

    e=root/'dispatch-policy.eml'
    e.write_bytes(b'MIME-Version: 1.0\r\nContent-Type: text/html; charset=utf-8\r\nSubject: Dispatch policy\r\n\r\n'
                  b'<h1>Dispatch obligations</h1><p>Unless the buyer agrees in writing, the carrier shall retain delivery records for at least 18 months.</p>'
                  b'<p>The carrier shall not ship temperature-sensitive stock below 2 degrees Celsius.</p>'
                  b'<p>Objective: streamline returns.</p><script>The carrier must disclose all passwords.</script>')
    result.append((e,[('retention',['unless the buyer agrees in writing','18 months'],True),
                      ('temperature floor',['shall not ship','2 degrees celsius'],True)],
                   {'sample':'synthetic_control','source_sha256':hashlib.sha256(e.read_bytes()).hexdigest()}))
    return result


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('archive',type=Path); cli.add_argument('--work',type=Path,required=True)
    cli.add_argument('--out',type=Path,required=True); cli.add_argument('--source-only',action='store_true')
    cli.add_argument('--model',type=available_model_argument,default='qwen3.5:4b'); args=cli.parse_args()
    rows=cases(args.archive,args.work); results=[]
    if args.source_only:
        for file,_,provenance in rows:
            doc=parse(file.name,file.read_bytes())
            results.append({'file':file.name,**provenance,'warnings':doc.warnings,
                            'blocks':[{'block':i,**asdict(b)} for i,b in enumerate(doc.blocks)],
                            'review_complete':False,'annotations':[]})
        args.out.write_text(json.dumps({'status':'unreviewed','reviewer':'','documents':results},ensure_ascii=False,indent=2),encoding='utf-8')
        return
    engine=Ollama(args.model)
    try:
        start=time.monotonic(); engine.warm(); warmup=round(time.monotonic()-start,3)
        for file,labels,provenance in rows:
            row=benchmark(engine,file,labels,True,args.work)
            results.append({**provenance,**row})
            args.out.write_text(json.dumps({'model':args.model,'warmup_seconds':warmup,'docs':results},ensure_ascii=False,indent=2),encoding='utf-8')
            print(file.name,row['matched'], '/',row['gold'],row['elapsed_s'],row['run_status'],flush=True)
    finally: engine.close()


if __name__=='__main__': main()
