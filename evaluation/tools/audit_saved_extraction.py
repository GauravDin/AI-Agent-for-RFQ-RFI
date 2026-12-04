"""Audit a saved workspace database and the content hashes of a parser sweep, read-only."""
import argparse
import hashlib
import json
import sqlite3
import zipfile
from collections import Counter
from pathlib import Path

from benchmark_extraction import match_gold
from extraction import canonical, historical_duplicate_flags, local_text, norm
from extraction_corpus import ESCALATION, WAKEFIT


def verify_citation(row, evidence, block):
    if not block or not evidence.get('quote'):
        return False
    if evidence.get('document_id') != row['document_id'] or block['document_id'] != row['document_id']:
        return False
    if any(evidence.get(k) != block.get(k) for k in ('locator', 'method')):
        return False
    if 'start' in evidence or 'end' in evidence:
        a, b = evidence.get('start'), evidence.get('end')
        return (isinstance(a, int) and isinstance(b, int) and 0 <= a < b <= len(block['text'])
                and norm(evidence['quote']) == norm(block['text'][a:b]))
    return norm(evidence['quote']) in norm(block['text'])


def audit(dbfile):
    db = sqlite3.connect(dbfile.resolve().as_uri()+'?mode=ro', uri=True)
    try:
        db.execute('BEGIN')
        workspaces = {i:json.loads(v) for i,v in db.execute('select id,payload from workspaces')}
        records = [(wid, kind, json.loads(v)) for wid,kind,v in db.execute(
            "select workspace,kind,payload from records where kind in ('document','run','requirement','block') order by rowid")]
        original = {}
        for value, in db.execute("select payload from audit where action='requirement_reviewed' order by seq"):
            before = json.loads(value)['before']
            original.setdefault(before['id'], before)
    finally:
        db.close()
    blocks = {(w,r['id']):r for w,k,r in records if k=='block'}
    documents = {(w,r['id']):r for w,k,r in records if k=='document'}
    ledger = []
    runs = []
    for w,kind,run in records:
        if kind != 'run':
            continue
        doc = documents[w,run['document_id']]
        rows = [r for wid,k,r in records if wid==w and k=='requirement' and r.get('run_id')==run['id']]
        source_rows = [original.get(r['id'], r) for r in rows]
        # These two sources have historical, partial, lexical anchor inventories.
        known = {'Conversational Ecom Bot for Making Recommendation.pdf':WAKEFIT,
                 'Escalation Response and Tracking.pdf':ESCALATION}
        gold = known.get(doc['name'])
        diagnostic = match_gold(gold, source_rows) if gold else {}
        runs.append({'id':run['id'], 'model':run['model'], 'source':doc['name'],
                     'trash':bool(workspaces[w].get('deleted_at')), 'plan':run.get('config',{}).get('plan_version'),
                     'status':run['status'], 'predictions':len(source_rows), 'gold_anchors':len(gold) if gold else None,
                     'matched_anchors':diagnostic.get('matched'), 'missed_anchors':diagnostic.get('missed'),
                     'rejections':len(run.get('rejected',[])), 'batch_errors':len(run.get('failed_batches',[])),
                     'started':run.get('started_at'), 'finished':run.get('finished_at')})
        for current,row in zip(rows,source_rows):
            citations = row['evidence']
            checks = [verify_citation(row,e,blocks.get((w,e['block_id']))) for e in citations]
            ledger.append({'id':row['id'], 'document':doc['id'], 'run':run['id'], 'trash':bool(workspaces[w].get('deleted_at')),
                           'reviewed_since_extraction':row['id'] in original, 'current_review':current['review'],
                           'type':row['type'], 'mandatory':row['mandatory'], 'verification':row.get('evidence_verification'),
                           'citations':len(citations), 'valid_citations':sum(checks), 'offset_citations':sum('start' in e for e in citations),
                           'statement_in_primary_citation':bool(citations) and canonical(local_text(row['statement'])) in canonical(local_text(citations[0]['quote']))})
    summaries = []
    for (w,d),doc in documents.items():
        rows = [r for wid,k,r in records if wid==w and k=='requirement' and r['document_id']==d]
        flagged = historical_duplicate_flags(rows)
        summaries.append({'document':d, 'source':doc['name'], 'sha256':doc['sha256'], 'records':len(rows),
                          'duplicate_candidates':[r['id'] for r in flagged if r.get('possible_duplicate_of')]})
    return {'workspaces':len(workspaces), 'records_by_kind':Counter(k for _,k,_ in records), 'documents':summaries,
            'runs':runs, 'requirements':ledger}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('database', type=Path)
    cli.add_argument('archive', type=Path)
    cli.add_argument('sweep', type=Path)
    cli.add_argument('out', type=Path)
    args = cli.parse_args()
    result = audit(args.database)
    sweep = json.loads(args.sweep.read_bytes())
    with zipfile.ZipFile(args.archive) as archive:
        members = [e.filename for e in archive.infolist() if not e.is_dir()]
        lookup = {r['file']:r for r in sweep['files']}
        result['archive'] = {'members':len(members), 'inventory_exact':Counter(members)==Counter(r['file'] for r in sweep['files']),
                             'matched_sha256':sum(hashlib.sha256(archive.read(n)).hexdigest()==lookup.get(n,{}).get('sha256') for n in members),
                             'parser_counts':sweep['counts']}
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')


if __name__=='__main__':
    main()
