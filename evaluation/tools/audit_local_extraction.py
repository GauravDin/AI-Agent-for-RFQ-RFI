"""Paired, local-only extraction audit. Run with the sample ZIP and a fresh output directory."""
import argparse
import hashlib
import json
import statistics
import subprocess
import threading
import time
import zipfile
from pathlib import Path

from benchmark_extraction import Ollama, available_model_argument, benchmark
from extraction import PLAN_VERSION
from parsers import PARSER_VERSION
from extraction_corpus import REAL_FORMAT_PROBES, WAKEFIT
from benchmark_universal import PROBES


# Source-first diagnostic anchors. These are partial inventories, not SME gold.
CASES = {
    'Conversational Ecom Bot for Making Recommendation.pdf': WAKEFIT,
    'Charger Installation Process_Vendor Document.pptx': next(
        v for k, v in REAL_FORMAT_PROBES.items() if k.endswith('.pptx')),
    'Copyediting Procedure Automation.docx': [
        ('validation integrated with UniTouch', ['validate', 'unitouch'], False),
        ('tracked changes per guide', ['accept/reject', 'emfc guide'], False),
        ('grammar tool', ['subject', 'agreement', 'grammar tool'], False),
        ('sentence construction', ['sentence construction', 'white smoke'], False),
        ('spelling', ['spellings', 'spell check'], False),
        ('hyphenation', ['hyphenation/n-dash'], False),
        ('template queries', ['queries', 'standard templates'], False),
        ('reference style', ['styling of references', 'reference style'], False),
        ('journal titles', ['journal titles', 'as per style'], False),
    ],
    'Revised Appendix 02 - Bill of Material Oracle.xlsx': [
        ('implementation/license cost', ['implementation cost', 'license fee'], False),
        ('five-year subscription pricing', ['subscription fee', 'per annum', '5 years'], False),
        ('onsite support price', ['onsite resource support'], False),
        ('daily customization price', ['180 days', 'per day cost'], False),
    ],
    'RFQ - Scope of Work.pdf': PROBES['RFQ - Scope of Work.pdf'][2],
}

CONTROL = """From: buyer@example.invalid
Subject: Calibration records
Content-Type: text/plain; charset=utf-8

The operator shall retain calibration records for 24 months unless the regulator issues a waiver.
The operator shall not release an instrument before inspection.
The buyer may request an interim report.
The supplier is not required to translate reports.
Goal: reduce the time spent searching for records.
For example, a technician once completed an inspection in 4 minutes.
"""
CONTROL_NAME = 'calibration-policy.eml'
CONTROL_ANCHORS = [
    ('retention with waiver', ['24 months', 'unless the regulator issues a waiver'], True),
    ('release prohibition', ['shall not release', 'before inspection'], True),
    ('discretionary request', ['may request', 'interim report'], False),
    ('translation exemption', ['not required to translate'], False),
]


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding='utf-8')


def sample_gpu(stop, samples):
    while not stop.is_set():
        result = subprocess.run(['nvidia-smi', '--query-gpu=memory.used,utilization.gpu',
                                 '--format=csv,noheader,nounits'], capture_output=True, text=True)
        if result.returncode == 0:
            samples.append([int(x) for x in result.stdout.splitlines()[0].split(',')])
        stop.wait(0.9)


class MeasuredOllama(Ollama):
    def generate(self, schema, *args, **kwargs):
        start = time.monotonic()
        record = {'schema':schema.__name__, 'think':kwargs.get('think', False), 'model':self.model}
        try:
            return super().generate(schema, *args, **kwargs)
        except Exception as error:
            record['error'] = getattr(error, 'code', type(error).__name__)
            raise
        finally:
            self.calls.append({**record, **self.last_metrics, 'elapsed_s':round(time.monotonic()-start, 3)})


class RoutedOllama(MeasuredOllama):
    """Compare Qwen extraction with Gemma on verification or context-heavy recall."""

    def __init__(self):
        super().__init__('qwen3.5:4b')
        self.review = MeasuredOllama('gemma4:12b', context=self.context)

    def generate(self, schema, task, data, **kwargs):
        needs_context = task.startswith('Independently check') and any(
            row.get('governed_by') or row.get('blank_response_column') for row in data.get('rows', ()))
        if schema.__name__ != 'Verdicts' and not needs_context:
            return super().generate(schema, task, data, **kwargs)
        self.review.calls = self.calls
        try:
            return self.review.generate(schema, task, data, **kwargs)
        finally:
            self.last_metrics = self.review.last_metrics

    def close(self):
        self.review.close()
        super().close()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('archive', type=Path)
    cli.add_argument('out', type=Path)
    cli.add_argument('--models', nargs='+', type=available_model_argument, default=['gemma4:12b', 'qwen3.5:4b'])
    cli.add_argument('--files', nargs='+', help='Run only these exact case names')
    args = cli.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    files = args.out / 'inputs'
    files.mkdir()
    with zipfile.ZipFile(args.archive) as archive:
        for filename in CASES:
            member, = [p for p in archive.namelist() if Path(p).name == filename]
            (files / filename).write_bytes(archive.read(member))
    (files / CONTROL_NAME).write_bytes(CONTROL.encode('utf-8'))
    inputs = {**CASES, CONTROL_NAME:CONTROL_ANCHORS}
    if args.files:
        unknown = set(args.files) - set(inputs)
        if unknown:
            cli.error(f'Unknown cases: {sorted(unknown)}')
        inputs = {name:inputs[name] for name in args.files}
    write_json(args.out/'manifest.json', {k:{'sha256':hashlib.sha256((files/k).read_bytes()).hexdigest(),
                                            'anchors':v} for k,v in inputs.items()})
    for model in args.models:
        engine = RoutedOllama() if model=='qwen-assisted' else MeasuredOllama(model)
        model_names={engine.model, engine.review.model} if isinstance(engine,RoutedOllama) else {engine.model}
        samples = []
        stop = threading.Event()
        monitor = threading.Thread(target=sample_gpu, args=(stop, samples))
        monitor.start()
        did_warm = False
        try:
            resident_before = engine.resident()
            if any(x['name'] in model_names for x in resident_before):
                raise RuntimeError(f'{model} is already resident. A cold comparison requires an idle model.')
            start = time.monotonic()
            engine.warm()
            did_warm = True
            report = {'model':model, 'model_digests':{name:digest for name,digest in engine.identity().items() if name in model_names},
                      'parser_version':PARSER_VERSION, 'plan_version':PLAN_VERSION, 'context':engine.context,
                      'output':engine.output, 'warmup_s':round(time.monotonic()-start,3),
                      'resident_before':[x['name'] for x in resident_before],
                      'resident_after_warm':engine.resident(), 'docs':[]}
            for filename, expected in inputs.items():
                engine.calls = []
                row = benchmark(engine, files/filename, expected, True, args.out)
                row['calls'] = engine.calls
                report['docs'].append(row)
                report['gpu_sample_count'] = len(samples)
                report['peak_device_mib'] = max((s[0] for s in samples), default=None)
                report['median_device_utilization_percent'] = statistics.median(s[1] for s in samples) if samples else None
                report['resident_after_document'] = engine.resident()
                write_json(args.out/(model.replace(':','-')+'.json'), report)
                print(model, filename, row['matched'], '/', row['gold'], row['run_status'], row['elapsed_s'], flush=True)
        finally:
            stop.set()
            monitor.join()
            if did_warm:
                for resident in engine.resident():
                    if resident['name'] in model_names:
                        engine.client.post(engine.base+'/api/chat', json={'model':resident['name'], 'messages':[], 'keep_alive':0}, timeout=60).raise_for_status()
            engine.close()


if __name__ == '__main__':
    main()
