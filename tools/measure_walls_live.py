"""Measure explicit directional chords on isolated copies of an intact saved batch."""
import argparse
import json
import shutil
import site
import sys
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout, 'reconfigure'): sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession, cast
from core import api_functions as api, artifacts, section_checks, wall_checks


def main():
    parser = argparse.ArgumentParser(description='在保存模型副本上进行双向射线材料弦长测量')
    parser.add_argument('report', type=Path)
    parser.add_argument('--plan', required=True, type=Path)
    args = parser.parse_args()
    report_path = args.report.resolve(); root = report_path.parent
    report = json.loads(report_path.read_text(encoding='utf-8'))
    plan = json.loads(args.plan.read_text(encoding='utf-8'))
    wall_checks.validate_plan(plan)
    if not artifacts.verify_manifest(root/'artifact_manifest.json')['ok']:
        raise ValueError('Source batch integrity failed')
    if plan['requirements_id'] != report['validation']['drawing_requirements']['id']:
        raise ValueError('Sampling plan belongs to another part')
    original_hash = artifacts.sha256_file(report['saved'])
    scratch = root/('wall_copy_'+uuid4().hex[:12]); scratch.mkdir(exist_ok=False)
    native = scratch/'observed.sldprt'; shutil.copy2(report['saved'], native)
    session = SWSession(visible=True); app = session.app
    original = cast(app.ActiveDoc, 'IModelDoc2'); original_title = original.GetTitle() if original else None
    owned_title = None
    try:
        model = cast(app.OpenDoc6(str(native), 1, 3, '', 0, 0), 'IModelDoc2')
        if model is None or Path(model.GetPathName()).resolve() != native:
            raise RuntimeError('Unexpected native copy')
        owned_title = model.GetTitle(); api.rebuild(model)
        bodies = [cast(x, 'IBody2') for x in cast(model, 'IPartDoc').GetBodies2(0, False) or ()]
        if len(bodies) != 1: raise ValueError('Wall fixture requires one solid')
        bounds = [v*1000 for v in bodies[0].GetBodyBox()]
        observed = wall_checks.sample(plan, lambda origin, direction: section_checks.trace(model, origin, direction), bounds)
        if artifacts.sha256_file(report['saved']) != original_hash:
            raise RuntimeError('Original native file changed')
        evidence = wall_checks.write_evidence(root/('wall_scan_'+uuid4().hex[:12]), report_path, plan, observed)
        wall_checks.load_evidence(evidence, report_path)
        print(json.dumps({k: v for k, v in observed.items() if k != 'samples'}, ensure_ascii=False, indent=2))
        print('壁厚采样证据:', evidence)
    finally:
        if owned_title: app.CloseDoc(owned_title)
        if original_title: app.ActivateDoc3(original_title, False, 0, 0)


if __name__ == '__main__': main()
