"""Compare full core builds; only the face-reference strategy changes per process."""
import argparse
import importlib.util
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
from core import workflow_runner as w
import build_pump_core_live as worker


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--mode',choices=['baseline','cached'],required=True)
    args,forward=ap.parse_known_args()
    directory=Path(forward[forward.index('--directory')+1]).resolve()
    if not directory.is_relative_to(ROOT/'output/assembly_reconstruction'):raise ValueError('OUTPUT_BOUNDARY')
    baseline=ROOT/'output/modeling_speed/20261026/before_build_pump_core_live.py'
    expected=w.read(ROOT/'output/modeling_speed/20261026/before.json')['runner_sha256']
    assert w.sha(baseline)==expected
    if args.mode=='baseline':
        spec=importlib.util.spec_from_file_location('frozen_core_reference_baseline',baseline)
        old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
        class UncachedReferences:
            def __init__(self,component):self.component=component
            def entity(self,reference):return old.entity(self.component,reference)
        worker.ComponentFaceIndex=UncachedReferences
    sys.argv=[str(ROOT/'tools/build_pump_core_live.py'),*forward]
    started=time.perf_counter();result=worker.main();elapsed=time.perf_counter()-started
    w.atomic(directory/'performance_receipt.json',dict(mode=args.mode,wrapper_sha256=w.sha(__file__),
        worker_sha256=w.sha(ROOT/'tools/build_pump_core_live.py'),baseline_reference_source_sha256=expected,
        source_digest=w.digest(w.sources()),exit_code=result,wall_seconds=elapsed,
        scope='Same core worker, parts, mate recipe, and all checks; baseline substitutes frozen uncached selector in this process only. Timings include building a new gasket, assembly, validation, saving, previews, and read-only reopening.'))
    print('Full core build '+args.mode+': '+str(round(elapsed,3))+'s',flush=True)
    return result


if __name__=='__main__':raise SystemExit(main())
