# -*- coding: utf-8 -*-
"""Rough visual arrangement of the gripper part set.

This is a *visual nominal assembly*, not a mate/kinematic solution. It places
the accepted/reconstructed part instances around the bracket/shaft/slider so
the complete mechanism can be reviewed. P1/P2/P3 are simplified nominal models.
"""
import argparse
import json
import site
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / 'output/p1_runtime/pywin32'))
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]

from bridge.sw_session import SWSession, cast  # noqa: E402
from assembly.session import AssemblySession  # noqa: E402
from core.units import mm_to_m  # noqa: E402
from core import workflow_runner as w  # noqa: E402
from assemble_gripper_nominal import PARTS, QTY  # noqa: E402

IDENT = [1, 0, 0, 0, 1, 0, 0, 0, 1]
ROTX = [1, 0, 0, 0, -1, 0, 0, 0, -1]


def set_transform(assembly, comp, rotation, at_mm):
    import pythoncom
    from win32com.client import VARIANT
    data = list(rotation) + [mm_to_m(v) for v in at_mm] + [1., 0., 0., 0.]
    utility = cast(assembly.app.GetMathUtility(), 'IMathUtility')
    comp.Transform2 = cast(
        utility.CreateTransform(VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, data)),
        'IMathTransform')


def layout():
    out = [('P1_BRACKET', IDENT, (0, 0, 0))]
    # Two mirrored jaw/link groups around the centre plane.
    out += [
        ('P2_JAW_CONNECTOR', IDENT, (0, 8, 0)),
        ('P2_JAW_CONNECTOR', ROTX, (0, -8, 10)),
        ('P3_JAW', IDENT, (40, 8, 0)),
        ('P3_JAW', ROTX, (40, -8, 40)),
        ('P4_CONNECTOR2', IDENT, (15, 18, 5)),
        ('P4_CONNECTOR2', ROTX, (15, -18, 10)),
        ('P5_CONNECTOR', IDENT, (30, 22, 5)),
        ('P5_CONNECTOR', ROTX, (30, -22, 10)),
        ('P6_SHAFT', IDENT, (-150, 0, 22.5)),
        ('P7_SLIDER', IDENT, (-40, 0, 22.5)),
    ]
    # Fasteners: approximate joint clusters (visual only).
    for i in range(10):
        out.append(('P8_PIN2', IDENT,
                    (-10 + (i % 5) * 16, 12 + (i // 5) * 16, 5)))
    for i in range(4):
        out.append(('P9_NUT', IDENT, (-14 + i * 8, -18, 5)))
    for i in range(4):
        out.append(('P10_PIN', IDENT, (20 + i * 8, 18, 5)))
    for i in range(4):
        out.append(('P11_PIN3', IDENT, (20 + i * 8, -18, 5)))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--native-pid', type=int, required=True)
    ap.add_argument('--out', default=str(ROOT / 'output/gripper_parts/visual_assembly'))
    args = ap.parse_args()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    parts_dir = ROOT / 'output/gripper_parts/assembly/parts'
    actual = {k: parts_dir / f'{k}.sldprt' for k in PARTS}
    missing = [str(p) for p in actual.values() if not p.is_file()]
    if missing:
        raise RuntimeError('MISSING_PARTS: ' + ', '.join(missing))

    session = SWSession.attach_existing(args.native_pid, visible=True)
    if session.documents():
        raise RuntimeError('OTHER_DOCUMENTS_OPEN')
    assembly = AssemblySession(visible=True, base_session=session)
    report = {'scope': 'nominal_visual_assembly', 'functional_mates': False,
              'engineering_accepted': False,
              'warning': 'Visual placement only; not a mate/kinematic solution. P1/P2/P3 are simplified.',
              'counts': QTY, 'instances': []}
    try:
        assembly.new_assembly()
        for key, rotation, at in layout():
            comp = assembly.add_component(str(actual[key]), at_mm=(0, 0, 0))
            set_transform(assembly, comp, rotation, at)
            if not assembly.fix_component(comp):
                raise RuntimeError('FIX_FAILED: ' + key)
            report['instances'].append({'part': key, 'at_mm': list(at),
                                        'rotation': rotation, 'fixed': True})
        assembly.model.ShowNamedView2('*Isometric', 7)
        assembly.model.ViewZoomtofit2()
        assembly.model.ViewZoomout()
        assembly.model.GraphicsRedraw2()
        bmp = out / 'GRIPPER_VISUAL.BMP'
        png = out / 'GRIPPER_VISUAL.png'
        if not assembly.model.SaveBMP(str(bmp), 1400, 1000):
            raise RuntimeError('PREVIEW_FAILED')
        from PIL import Image
        with Image.open(bmp) as im:
            im.convert('RGB').save(png)
        bmp.unlink()
        ok, saved = assembly.save(out / 'GRIPPER_VISUAL.SLDASM')
        if not ok:
            raise RuntimeError('SAVE_FAILED')
        report.update(saved=saved, preview=str(png), instances_count=len(report['instances']),
                      expected_count=sum(QTY.values()), status='completed_nominal_visual_assembly')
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
