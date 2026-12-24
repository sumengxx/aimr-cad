# -*- coding: utf-8 -*-
"""Nominal BOM layout for the manual mechanical gripper.

This is a *visual/parts-layout* assembly, not a functionally mated mechanism.
It places all BOM quantities (33 instances) so the complete part set can be
reviewed. P1/P2/P3 are simplified nominal geometry because the source drawing
does not close several casting/fork dimensions; P4/P7 and the six small parts
come from the accepted reconstruction trials.
"""
import argparse
import json
import shutil
import site
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / 'output/p1_runtime/pywin32'))
sys.path[:0] = [str(ROOT / 'src')]

from bridge.sw_session import SWSession, cast  # noqa: E402
from assembly.session import AssemblySession  # noqa: E402
from core import workflow_runner as w  # noqa: E402

PARTS = {
    'P1_BRACKET': ROOT / 'output/gripper_parts/closed/GRIPPER_P1_BRACKET_CLOSED.SLDPRT',
    'P2_JAW_CONNECTOR': ROOT / 'output/gripper_parts/closed/GRIPPER_P2_JAW_CONNECTOR_CLOSED.SLDPRT',
    'P3_JAW': ROOT / 'output/gripper_parts/closed/GRIPPER_P3_JAW_CLOSED.SLDPRT',
    'P4_CONNECTOR2': ROOT / 'output/reconstruction/practice_20261028/gripper_connector2_trial_1/native_1/GC4_connector2/model/runs/20261028T025855_586204Z_84b2510d/GRIPPER_CONNECTOR2_50MM.SLDPRT',
    'P5_CONNECTOR': ROOT / 'deliverables/gripper_sheet2_20261031_batch1_v2/P5_CONNECTOR/model.sldprt',
    'P6_SHAFT': ROOT / 'deliverables/gripper_sheet2_20261031_batch1_v2/P6_SHAFT/model.sldprt',
    'P7_SLIDER': ROOT / 'output/reconstruction/practice_20261028/gripper_slider7_trial_1/resume_native_1/GS7_slider/model/runs/20261028T041357_404301Z_8af8c037/GRIPPER_SLIDER7_COMPLETE.SLDPRT',
    'P8_PIN2': ROOT / 'deliverables/gripper_sheet2_20261031_batch1_v2/P8_PIN2/model.sldprt',
    'P9_NUT': ROOT / 'deliverables/gripper_sheet2_20261031_batch1_v2/P9_NUT/model.sldprt',
    'P10_PIN': ROOT / 'deliverables/gripper_sheet2_20261031_batch1_v2/P10_PIN/model.sldprt',
    'P11_PIN3': ROOT / 'deliverables/gripper_sheet2_20261031_batch1_v2/P11_PIN3/model.sldprt',
}
QTY = {'P1_BRACKET': 1, 'P2_JAW_CONNECTOR': 2, 'P3_JAW': 2,
       'P4_CONNECTOR2': 2, 'P5_CONNECTOR': 2, 'P6_SHAFT': 1,
       'P7_SLIDER': 1, 'P8_PIN2': 10, 'P9_NUT': 4,
       'P10_PIN': 4, 'P11_PIN3': 4}


def positions():
    out = []
    # Main parts in a left-to-right BOM layout.
    out += [('P1_BRACKET', 0, 0, 0)]
    out += [('P2_JAW_CONNECTOR', 170, 0, 0), ('P2_JAW_CONNECTOR', 170, 100, 0)]
    out += [('P3_JAW', 300, 0, 0), ('P3_JAW', 300, 120, 0)]
    out += [('P4_CONNECTOR2', 460, 0, 0), ('P4_CONNECTOR2', 460, 90, 0)]
    out += [('P5_CONNECTOR', 570, 0, 0), ('P5_CONNECTOR', 570, 80, 0)]
    out += [('P6_SHAFT', 680, 0, 0), ('P7_SLIDER', 680, 100, 0)]
    # Fasteners in neat rows, clear of the 150 mm shaft and each other.
    for i in range(10):
        out.append(('P8_PIN2', 880 + (i % 5) * 80, (i // 5) * 80, 0))
    for i in range(4):
        out.append(('P9_NUT', 1300, i * 60, 0))
    for i in range(4):
        out.append(('P10_PIN', 1400, i * 60, 0))
    for i in range(4):
        out.append(('P11_PIN3', 1500, i * 60, 0))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--native-pid', type=int, required=True)
    ap.add_argument('--out', default=str(ROOT / 'output/gripper_parts/assembly'))
    args = ap.parse_args()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)

    missing = [str(p) for p in PARTS.values() if not p.is_file()]
    if missing:
        raise RuntimeError('MISSING_PARTS: ' + ', '.join(missing))
    # Give every part type a unique filename: several deliveries use model.sldprt,
    # and SolidWorks can refuse to load a second document with the same title.
    parts_dir = out / 'parts'
    parts_dir.mkdir(parents=True, exist_ok=True)
    actual_parts = {}
    for key, path in PARTS.items():
        dest = parts_dir / f'{key}.sldprt'
        shutil.copy2(path, dest)
        actual_parts[key] = dest

    session = SWSession.attach_existing(args.native_pid, visible=True)
    if session.documents():
        raise RuntimeError('OTHER_DOCUMENTS_OPEN')
    assembly = AssemblySession(visible=True, base_session=session)
    report = {'scope': 'nominal_visual_bom_layout', 'functional_mates': False,
              'engineering_accepted': False,
              'warning': 'P1/P2/P3 are simplified nominal models; this is a BOM layout, not a mated gripper mechanism.',
              'parts': {k: {'path': str(actual_parts[k]), 'source': str(PARTS[k]),
                          'sha256': w.sha(actual_parts[k]), 'qty': QTY[k]}
                        for k in PARTS},
              'instances': [], 'counts': QTY}
    try:
        assembly.new_assembly()
        comps = []
        for key, x, y, z in positions():
            comp = assembly.add_component(str(actual_parts[key]), at_mm=(x, y, z))
            if not assembly.fix_component(comp):
                raise RuntimeError('FIX_FAILED: ' + key)
            comps.append((key, comp))
            report['instances'].append({'part': key, 'at_mm': [x, y, z],
                                        'fixed': True})
        assembly.model.ShowNamedView2('*Isometric', 7)
        assembly.model.ViewZoomtofit2()
        assembly.model.ViewZoomout(); assembly.model.ViewZoomout()
        assembly.model.GraphicsRedraw2()
        bmp = out / 'GRIPPER_NOMINAL_BOM.bmp'
        png = out / 'GRIPPER_NOMINAL_BOM.png'
        if not assembly.model.SaveBMP(str(bmp), 1400, 1000):
            raise RuntimeError('PREVIEW_FAILED')
        from PIL import Image
        with Image.open(bmp) as im:
            im.convert('RGB').save(png)
        bmp.unlink()
        drw = out / 'GRIPPER_NOMINAL_BOM.SLDASM'
        ok, saved = assembly.save(drw)
        if not ok:
            raise RuntimeError('SAVE_FAILED')
        report.update(saved=saved, preview=str(png), instances_count=len(comps),
                      expected_count=sum(QTY.values()),
                      status='completed_nominal_bom_layout')
        return 0
    finally:
        try:
            assembly.close()
        except Exception:
            pass
        (out / 'assembly_report.json').write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    raise SystemExit(main())
