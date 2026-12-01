"""Conservative evidence-match proxy; semantic review still required.
Usage: python evaluate.py gold.json pilot-export.json
Gold JSON: [{"document": "name.pdf", "quote": "Exact text", "category": "technical", "mandatory": "yes", "locator": "Page 1"}]
One-to-one exact normalized quote and document name matching. Gold must be SME validated.
"""
import json,sys
from pathlib import Path
from collections import defaultdict

def norm(x):return ' '.join(x.split()).casefold()
def evaluate(gold,export):
    names={d['id']:d['name'] for d in export['documents']}
    pred=[r for r in export['requirements'] if r['active'] and r['review']!='rejected']; used=set(); missed=[]; matched=[]
    for i,g in enumerate(gold):
        candidates=[(j,r) for j,r in enumerate(pred) if j not in used and any(names.get(e['document_id'])==g['document'] and norm(e['quote'])==norm(g['quote']) and (not g.get('locator') or e['locator']==g['locator']) for e in r['evidence'])]
        if not candidates: missed.append(i); continue
        j,r=max(candidates,key=lambda x:(x[1]['category']==g.get('category'))+(x[1]['mandatory']==g.get('mandatory'))); used.add(j)
        matched.append({'gold_index':i,'requirement_id':r['id'],'category_match':r['category']==g.get('category'),'mandatory_match':r['mandatory']==g.get('mandatory')})
    p=len(matched)/len(pred) if pred else None; r=len(matched)/len(gold) if gold else None
    return {'metric':'strict exact-evidence match proxy (not semantic accuracy)','gold':len(gold),'predictions':len(pred),'precision_proxy':p,'recall_proxy':r,'f1_proxy':2*p*r/(p+r) if p is not None and r is not None and p+r else None,'matched':matched,'missed_gold_indices':missed,'unmatched_requirement_ids':[x['id'] for j,x in enumerate(pred) if j not in used]}
if __name__=='__main__':
    if len(sys.argv)!=3: raise SystemExit(__doc__)
    print(json.dumps(evaluate(json.loads(Path(sys.argv[1]).read_text(encoding='utf8')),json.loads(Path(sys.argv[2]).read_text(encoding='utf8'))),indent=2))
