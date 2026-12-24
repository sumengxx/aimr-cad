# -*- coding: utf-8 -*-
"""Simplified native model of the four-way VALVE BODY drawing.

Source: 练习/DB8EF7BBE7BE2E0862310446F38D08F9.jpg
Drawn as a casting benchmark: 105 mm across side flanges, Ø78 side flanges
(PCD 56, 4xØ9), Ø65 top/bottom flanges, four-way internal cross bore.

This is a visual/geometry benchmark, not a manufacturing model: the cast
outer ribs, exact fillets, the lobed flange outline, the 4 keyway slots,
and some internal transitions are not fully dimensioned and are simplified.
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


def build(session, out_dir: Path):
    model = session.new_part()
    report = {'scope': 'simplified_cast_valve_body', 'assumptions': [],
              'features': [], 'errors': []}
    try:
        # Central vertical body Ø50, z=-43..43.
        body = api.extrude_profile_at(
            model, 'front', {'type': 'circle', 'cx': 0, 'cy': 0, 'r': 30},
            86, start_mm=-43, merge=False)
        api.set_feature_name(body, 'CENTRAL_BODY_D60x86')
        report['features'].append('CENTRAL_BODY_D60x86')

        # Horizontal arm Ø50, x=-44.5..44.5.
        api.extrude_profile_at(
            model, 'right', {'type': 'circle', 'cx': 0, 'cy': 0, 'r': 25},
            89, start_mm=-44.5, merge=True)
        report['features'].append('SIDE_ARM_D50')

        # Side flanges Ø78 x 8 at x=±(44.5..52.5); overall 105.
        for start, name in ((44.5, 'RIGHT_FLANGE_D78'), (-52.5, 'LEFT_FLANGE_D78')):
            feat = api.extrude_profile_at(
                model, 'right', {'type': 'circle', 'cx': 0, 'cy': 0, 'r': 39},
                8, start_mm=start, merge=True)
            api.set_feature_name(feat, name)
            report['features'].append(name)

        # Top/bottom flanges Ø65 x 8, z=±(43..51).
        for start, name in ((42, 'TOP_FLANGE_D65'), (-51, 'BOTTOM_FLANGE_D65')):
            feat = api.extrude_profile_at(
                model, 'front', {'type': 'circle', 'cx': 0, 'cy': 0, 'r': 32.5},
                9, start_mm=start, merge=True)
            api.set_feature_name(feat, name)
            report['features'].append(name)

        # Horizontal through bore Ø20 + central Ø28 chamber.
        api.cut_profile_from_plane(
            model, 'right', {'type': 'circle', 'cx': 0, 'cy': 0, 'r': 10},
            depth_mm=None)
        report['features'].append('SIDE_BORE_D20')
        api.cut_profile_from_plane(
            model, 'right', {'type': 'circle', 'cx': 0, 'cy': 0, 'r': 14},
            depth_mm=28, start_mm=14)
        report['features'].append('CENTER_CHAMBER_D28x28')

        # Vertical through bore Ø20 + top Ø50/Ø40 + bottom Ø28.
        api.cut_profile_from_plane(
            model, 'front', {'type': 'circle', 'cx': 0, 'cy': 0, 'r': 10},
            depth_mm=None)
        report['features'].append('VERTICAL_BORE_D20')
        api.cut_profile_from_plane(
            model, 'front', {'type': 'circle', 'cx': 0, 'cy': 0, 'r': 25},
            depth_mm=10, start_mm=51)
        api.cut_profile_from_plane(
            model, 'front', {'type': 'circle', 'cx': 0, 'cy': 0, 'r': 20},
            depth_mm=36, start_mm=51)
        report['features'].append('TOP_COUNTERBORE_D50x10 + D40x36')
        api.cut_profile_from_plane(
            model, 'front', {'type': 'circle', 'cx': 0, 'cy': 0, 'r': 14},
            depth_mm=14, start_mm=-51, reverse=True)
        report['features'].append('BOTTOM_COUNTERBORE_D28x14')

        # Side flange 4xØ9 on PCD56 at 45°, both outer faces.
        pcd = 56.0 / 2.0 * 0.7071067811865476
        positions = [(-pcd, -pcd), (-pcd, pcd), (pcd, -pcd), (pcd, pcd)]
        for x, rev in ((52.5, False), (-52.5, True)):
            for y, z in positions:
                api.cut_profile_from_plane(
                    model, 'right', {'type': 'circle', 'cx': y, 'cy': z, 'r': 4.5},
                    depth_mm=8, start_mm=x, reverse=rev)
        report['features'].append('SIDE_4x_D9_PCD56')

        # Top/bottom 4xM6 (modelled as Ø5 blind 10) on the same 56 PCD.
        for z, rev in ((51, False), (-51, True)):
            for x, y in positions:
                api.cut_profile_from_plane(
                    model, 'front', {'type': 'circle', 'cx': x, 'cy': y, 'r': 2.5},
                    depth_mm=10, start_mm=z, reverse=rev)
        report['features'].append('TOP_BOTTOM_4x_D5_M6_PCD56')
        report['assumptions'].append('4-M6-7H modelled as Ø5 blind depth 10')
        report['assumptions'].append('four-lobed Ø65 flange approximated as a circle')
        report['assumptions'].append('cast ribs/outer transitions and keyway slots omitted')

        report['body_count'] = api.body_count(model)
        report['bounds_m'] = list(api.read_part_box_m(model)[1])
        report['bounds_mm'] = [round(v * 1000.0, 3) for v in report['bounds_m']]
        report['volume_m3'] = api.volume_m3(model)
    except Exception as exc:
        report['error'] = f'{type(exc).__name__}: {exc}'
        raise
    finally:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / 'build_report.json').write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return model, report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--native-pid', type=int, required=True)
    parser.add_argument('--out', default=str(ROOT / 'output/valve_body'))
    args = parser.parse_args()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    session = SWSession.attach_existing(args.native_pid, visible=True)
    if session.documents():
        raise RuntimeError('OTHER_DOCUMENTS_OPEN')
    model, report = build(session, out)
    part = out / '阀体-VALVE-BODY-简化.SLDPRT'
    if not session.save_as(part):
        raise RuntimeError('SAVE_FAILED')
    report['saved'] = str(part)
    for suffix, path in (('step', out / '阀体-VALVE-BODY-简化.step'),
                         ('stl', out / '阀体-VALVE-BODY-简化.stl')):
        try:
            if path.exists():
                path.unlink()
            report[suffix] = (api.export_step(model, path) if suffix == 'step'
                              else api.export_stl(model, path))
        except Exception as exc:
            report['errors'].append(f'{suffix}: {type(exc).__name__}: {exc}')
    (out / 'build_report.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
