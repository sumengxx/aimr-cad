"""Inject a suffix failure, reopen a real prefix copy, and prove F1 is not rerun."""
import json
import math
import site
import sys
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout, 'reconfigure'): sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession
from core import artifacts, builder, checkpoints, schema
from core.errors import BuildError


def main():
    output = ROOT/'output/p2_checkpoint_live'/uuid4().hex[:12]
    instruction = {
        'version': '2.0', 'unit': 'mm', 'name': 'P2检查点恢复回归件',
        'review_reasons': ['检查点恢复回归件，不作为零件设计交付'],
        'features': [
            {'id': 'F1', 'op': 'extrude', 'plane': 'front',
             'profile': {'type': 'rect', 'x': 0, 'y': 0, 'w': 20, 'h': 20}, 'depth': 10},
            {'id': 'H1', 'op': 'hole', 'on': 'F1.top', 'diameter': 6,
             'positions': [[10, 10]], 'depth': 6, 'through': False}]}
    schema.validate_instruction(instruction)
    session = SWSession(visible=True)
    original_step = builder._step
    calls = []
    def fail_suffix(model, name, fn):
        calls.append(name)
        if '/H1' in name:
            raise BuildError(name, 'P2_TEST_INJECTED_SUFFIX_FAILURE')
        return original_step(model, name, fn)
    builder._step = fail_suffix
    try:
        try:
            builder.build(instruction, session=session, out_dir=output)
        except BuildError as exc:
            if 'P2_TEST_INJECTED_SUFFIX_FAILURE' not in str(exc): raise
        else:
            raise RuntimeError('Injected suffix failure did not happen')
    finally:
        builder._step = original_step
        session.close_current()
    manifests = list((output/'_checkpoints').rglob('checkpoint.json'))
    if len(manifests) != 1: raise RuntimeError(f'Expected exactly one complete prefix, got {manifests}')
    manifest = manifests[0]
    native = manifest.parent/'model.sldprt'
    source_hash = artifacts.sha256_file(native)
    resumed_calls = []
    def trace(model, name, fn):
        resumed_calls.append(name)
        return original_step(model, name, fn)
    builder._step = trace
    try:
        report = builder.build(instruction, session=session, out_dir=output,
                               visible=True, resume_from=manifest)
        if any('/F1 ' in name for name in resumed_calls):
            raise RuntimeError('Protected upstream body was rebuilt')
        expected_volume = (4000-math.pi*3**2*6)*1e-9
        if (report['bodies'] != 1 or max(abs(a-b) for a,b in zip(report['dims_mm'],[20,20,10])) > .001
                or abs(report['_volume_m3']-expected_volume)/expected_volume > 1e-9
                or not report['validation']['ok'] or not report['resumed_from']):
            raise RuntimeError('Resumed part did not pass independent dimensional/volume/feature checks')
        if report['delivery_status'] != 'needs_review':
            raise RuntimeError('Regression fixture review gate was lost')
        if artifacts.sha256_file(native) != source_hash: raise RuntimeError('Source checkpoint was overwritten')
        evidence = {'ok': True, 'checkpoint': str(manifest),
                    'report': str(Path(report['artifact_dir'])/'build_report.json'),
                    'first_attempt_steps': calls, 'resumed_steps': resumed_calls,
                    'protected_prefix': ['F1'], 'source_checkpoint_unchanged': True,
                    'volume_m3': report['_volume_m3'], 'expected_volume_m3': expected_volume,
                    'delivery_status': report['delivery_status']}
        path = output/'recovery_evidence.json'
        path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        print(json.dumps(evidence, ensure_ascii=False, indent=2))
        print('恢复证据:', path)
    finally:
        builder._step = original_step
        session.close_current()


if __name__ == '__main__':
    main()
