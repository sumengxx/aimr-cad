# -*- coding: utf-8 -*-
"""Build the M4-S1 Hertz benchmark parts: 40x40x20 block + R20 sphere.

Sphere top is flattened to Ø4 mm so the 20 N load is applied over an area,
not at a point. Geometry is the benchmark definition in
requirements/m4_contact_benchmark_v1.yaml.
"""
import argparse
import json
import site
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / 'output/p1_runtime/pywin32'))
sys.path[:0] = [str(ROOT / 'src')]

from bridge.sw_session import SWSession  # noqa: E402
from core import api_functions as api  # noqa: E402


def build(session, out: Path):
    report = {'scope': 'M4_S1_Hertz_parts', 'parts': {}, 'errors': []}
    # block
    model = session.new_part()
    feat = api.extrude_profile_at(
        model, 'front', {'type': 'rect', 'x': -20.0, 'y': -20.0,
                         'w': 40.0, 'h': 40.0},
        20.0, start_mm=0.0, merge=False)
    api.set_feature_name(feat, 'BLOCK_40x40x20')
    report['parts']['block'] = {
        'body_count': api.body_count(model),
        'bounds_mm': [round(v * 1000, 3) for v in api.read_part_box_m(model)[1]],
        'volume_m3': api.volume_m3(model),
    }
    block = out / 'M4_HERTZ_BLOCK.SLDPRT'
    if not session.save_as(block):
        raise RuntimeError('BLOCK_SAVE_FAILED')
    report['parts']['block']['saved'] = str(block)

    # sphere R20 with a Ø4 flat on top
    model = session.new_part()
    feat = api.revolve_sphere_at(model, 'front', 0.0, 0.0, 20.0, merge=False)
    api.set_feature_name(feat, 'SPHERE_R20')
    cut = api.cut_profile_from_plane(
        model, 'front', {'type': 'circle', 'cx': 0.0, 'cy': 0.0, 'r': 2.0},
        depth_mm=1.0, start_mm=20.8, reverse=False)
    api.set_feature_name(cut, 'TOP_FLAT_D4')
    report['parts']['sphere'] = {
        'body_count': api.body_count(model),
        'bounds_mm': [round(v * 1000, 3) for v in api.read_part_box_m(model)[1]],
        'volume_m3': api.volume_m3(model),
    }
    sphere = out / 'M4_HERTZ_SPHERE.SLDPRT'
    if not session.save_as(sphere):
        raise RuntimeError('SPHERE_SAVE_FAILED')
    report['parts']['sphere']['saved'] = str(sphere)
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--native-pid', type=int, required=True)
    ap.add_argument('--out', default=str(ROOT / 'output/m4_hertz'))
    args = ap.parse_args()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    session = SWSession.attach_existing(args.native_pid, visible=True)
    if session.documents():
        raise RuntimeError('OTHER_DOCUMENTS_OPEN')
    report = build(session, out)
    (out / 'build_report.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
