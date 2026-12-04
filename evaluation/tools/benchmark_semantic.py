"""Run the same source-first diagnostic cases against the current backend or a saved snapshot."""
import argparse
import hashlib
import json
import time
import zipfile
from pathlib import Path

from benchmark_extraction import available_model_argument, benchmark
from audit_local_extraction import CASES, MeasuredOllama
from extraction import PLAN_VERSION


SCOPE = 'AWS Application Managed Services_ Sun Pharma_Scope Slide.pptx'
CONTROL = 'dispatch-policy-control.eml'
SOURCE_FIRST = {
    SCOPE: [
        ('AWS, Azure and GCP in scope', ['aws','azure','gcp'], False),
        ('60–70 virtual machines', ['60','70','virtual machines'], False),
        ('three-year engagement', ['3 years|three years'], False),
        ('approximately 100 monthly tickets with priority mix', ['100','p3','85%','p2','10%','p1','5%'], False),
        ('16/7 support window', ['16/7','support'], False),
        ('24/7 monitoring and P1 support', ['24/7','monitoring','p1'], False),
        ('national or company-calendar holidays excepted', ['holiday'], False),
        ('L1 through L4 support', ['l1','l2','l3','l4'], False),
        ('existing platform and technology stack', ['current','technology stack'], False),
        ('offsite support from the MTSL office in Noida', ['offsite','noida'], False),
        ('major changes go through change request process', ['major change','change request'], False),
    ],
    **{k:v for k,v in CASES.items() if k.startswith(('Copyediting','Revised'))},
    CONTROL: [
        ('daily manifest after carrier acceptance', ['manifest','09:00','after','carrier accepts'], True),
        ('retain manifest 18 months after dispatch', ['manifest','18 months','after dispatch'], True),
        ('retain temperature log 18 months after dispatch', ['temperature log','18 months','after dispatch'], True),
        ('keep damaged cartons on hold unless approved', ['damaged cartons','unless','written'], True),
        ('buyer discretion to request a photo', ['buyer','request','photo'], False),
    ],
}
MESSAGE = '''From: buyer@example.invalid
Subject: Dispatch protocol
Content-Type: text/plain; charset=utf-8

The warehouse shall send the daily manifest by 09:00 after the carrier accepts the consignment.
The warehouse shall retain the manifest and the temperature log for 18 months after dispatch.
The warehouse shall not release damaged cartons unless the buyer gives written approval.
The buyer may request a photo of the seal.
Objective: Reduce the time spent checking dispatch records.
For example, a previous shipment was cleared in 11 minutes.
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--model', type=available_model_argument, default='qwen3.5:4b')
    parser.add_argument('--files', nargs='+', choices=SOURCE_FIRST)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    engine = MeasuredOllama(args.model)
    try:
        started=time.monotonic()
        engine.warm()
        report={'model':engine.model,'plan':PLAN_VERSION,'warmup_s':round(time.monotonic()-started,3),'docs':[]}
        with zipfile.ZipFile(args.archive) as archive:
            for name in args.files or SOURCE_FIRST:
                expected=SOURCE_FIRST[name]
                if name==CONTROL:
                    raw=MESSAGE.encode()
                else:
                    member,=[entry for entry in archive.namelist() if Path(entry).name==name]
                    raw=archive.read(member)
                file=args.out/name
                file.write_bytes(raw)
                engine.calls=[]
                row=benchmark(engine,file,expected,True,args.out)
                row.update(sha256=hashlib.sha256(raw).hexdigest(),calls=engine.calls)
                report['docs'].append(row)
                (args.out/'results.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
                print(name,row['matched'],row['gold'],row['elapsed_s'],row['run_status'],flush=True)
    finally:
        engine.close()


if __name__=='__main__':
    main()
