"""Measure structural exposure across the source archive without labeling candidate rows as errors."""
import argparse
import hashlib
import json
import re
import time
import zipfile
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from benchmark_extraction import parse
from extraction import CLAUSE, CONTEXT_ONLY, IMPERATIVE, STRONG, local_text, needs_human_coverage, recall_targets, segments


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('archive', type=Path)
    cli.add_argument('out', type=Path)
    args = cli.parse_args()
    rows = []
    start = time.monotonic()
    with zipfile.ZipFile(args.archive) as archive:
        for entry in archive.infolist():
            if entry.is_dir():
                continue
            raw = archive.read(entry)
            row = {'file':entry.filename, 'sha256':hashlib.sha256(raw).hexdigest()}
            try:
                doc = parse(entry.filename, raw)
            except Exception as error:
                row.update(status='error', error=str(error))
            else:
                parts = segments([dict(id=str(i), **asdict(block)) for i,block in enumerate(doc.blocks)])
                skipped = [p for p in parts if p.hint in CONTEXT_ONLY]
                # Signals intentionally overcount. Heading labels and references can contain modals.
                marked = [p for p in skipped if STRONG.search(p.text)]
                cell_actions = [p for p in skipped if p.hint=='table_context' and (
                    CLAUSE.search(p.text) or IMPERATIVE.match(local_text(p.text)) or
                    re.search(r'\b(?:to (?:receive|take|send|deliver)|alert raised if)\b', p.text, re.I))]
                targets = recall_targets(parts, [], [])
                row.update(status='parsed' if parts else 'empty', blocks=len(doc.blocks), hints=dict(Counter(p.hint for p in parts)),
                           warnings=doc.warnings, low_confidence_blocks=sum(b.meta.get('ocr_confidence',100)<62 for b in doc.blocks),
                           segments=len(parts), excluded_primary=len(skipped), excluded_with_strong_marker=len(marked),
                           context_cells_with_action_signal=len(cell_actions),
                           recall_eligible_if_omitted=len(targets),
                           review_eligible_if_omitted=sum(bool(needs_human_coverage(p)) for p in parts))
            rows.append(row)
            if len(rows)%10==0:
                print(len(rows), 'files', flush=True)
    args.out.write_text(json.dumps({'elapsed_s':round(time.monotonic()-start,3), 'files':rows}, indent=2,
                                   ensure_ascii=False), encoding='utf-8')


if __name__=='__main__':
    main()
