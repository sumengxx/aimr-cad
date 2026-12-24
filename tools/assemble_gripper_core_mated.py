# -*- coding: utf-8 -*-
"""Mated core of the Sheet-2 gripper: bracket + shaft + slider (+ joints).

The full linkage shown in the drawing's assembly illustration is not
dimensioned (Sheet 2 is a parts sheet).  This tool therefore builds only the
joints that are fully determined by part geometry and drawing notes:

  P1 bracket  (fixed)
  P6 shaft    collar Ø24 seats in the bracket Ø24x3 counterbore; rod through
              the Ø10 bore.  Remaining DOF: rotation about its own axis.
  P7 slider   Ø10 cross hole on the Ø10 shaft, side face 40 mm from the
              bracket face, top face parallel to the bracket front face.
              Remaining DOF: none (translation/rotation both locked).

``--stage full`` additionally pins the four bracket holes and one jaw/link
fork with the drawing's pin/nut stacks.  Every added mate is a real
concentric/coincident/distance/parallel mate and is read back after save.
"""
import argparse
import json
import math
import site
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / 'output/p1_runtime/pywin32'))
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]

from bridge.sw_session import SWSession, cast  # noqa: E402
from assembly.session import AssemblySession  # noqa: E402
from assembly.verification import interference  # noqa: E402
from core import api_functions as api  # noqa: E402
from core.units import mm_to_m  # noqa: E402

PARTS = ROOT / 'output/gripper_parts/assembly/parts'
OUT = ROOT / 'output/gripper_parts/mated'

IDENT = [1, 0, 0, 0, 1, 0, 0, 0, 1]
# local X -> global +Z, local Y -> +Y, local Z -> -X  (pins standing up)
R_PIN_UP = [0, 0, -1, 0, 1, 0, 1, 0, 0]
# local X -> global -Z, local Y -> +Y, local Z -> +X  (pins pointing down)
R_PIN_DN = [0, 0, 1, 0, 1, 0, -1, 0, 0]
# slider: local X -> -Y, local Y -> +X, local Z -> +Z
R_SLIDER = [0, 1, 0, -1, 0, 0, 0, 0, 1]


def set_transform(assembly, comp, rotation, at_mm):
    """Set a local->global transform.

    SolidWorks' 16-array stores the 3x3 in the opposite row/column order from
    ``global = R * local``; transposing here keeps all call sites readable.
    """
    import pythoncom
    from win32com.client import VARIANT
    rot = list(rotation)
    r = [rot[0], rot[3], rot[6], rot[1], rot[4], rot[7], rot[2], rot[5], rot[8]]
    data = r + [mm_to_m(v) for v in at_mm] + [1., 0., 0., 0.]
    utility = cast(assembly.app.GetMathUtility(), 'IMathUtility')
    comp.Transform2 = cast(utility.CreateTransform(
        VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, data)), 'IMathTransform')


def _faces(comp):
    part = cast(comp.GetModelDoc2(), 'IPartDoc')
    out = []
    for body in part.GetBodies2(0, False) or ():
        for raw in cast(body, 'IBody2').GetFaces() or ():
            face = cast(raw, 'IFace2')
            out.append((face, cast(face.GetSurface(), 'ISurface')))
    return out


def _corresponding(comp, face):
    ent = cast(comp.GetCorresponding(face), 'IEntity')
    if ent is None:
        raise RuntimeError('Missing component-context entity')
    return ent


def cyl_face(comp, axis, radius, near=None, tol=1e-3):
    """Pick a cylindrical face in the part's local frame.

    axis: 'x'/'y'/'z'. near: optional (a,b,c) local point the axis
    should pass close to; the face box centre is used when omitted.
    """
    ax = {'x': 0, 'y': 1, 'z': 2}[axis]
    found = []
    for face, surf in _faces(comp):
        if not surf.IsCylinder():
            continue
        p = list(surf.CylinderParams)
        if abs(p[6] * 1000.0 - radius) > 0.01:
            continue
        vec = p[3:6]
        if abs(abs(vec[ax]) - 1.0) > 1e-6:
            continue
        if any(abs(vec[i]) > 1e-6 for i in range(3) if i != ax):
            continue
        fb = tuple(float(v) * 1000.0 for v in face.GetBox())
        c = [(fb[i] + fb[i + 3]) / 2.0 for i in range(3)]
        if near is not None:
            # distance from the near point to the cylinder line
            r = [c[i] - near[i] for i in range(3) if i != ax]
            d = math.hypot(*r)
            if d > 3.0:
                continue
        found.append((face, c, fb))
    if not found:
        raise RuntimeError(f'cylinder not found: axis={axis} r={radius} near={near}')
    found.sort(key=lambda t: -(t[2][3 + ax] - t[2][ax]))
    return _corresponding(comp, found[0][0])


def plane_at(comp, axis, coord, tol=1e-3):
    """Planar face normal to axis at local coord; largest area wins."""
    ax = {'x': 0, 'y': 1, 'z': 2}[axis]
    found = []
    for face, surf in _faces(comp):
        if not surf.IsPlane():
            continue
        fb = tuple(float(v) * 1000.0 for v in face.GetBox())
        if abs(fb[ax] - coord) > tol or abs(fb[3 + ax] - coord) > tol:
            continue
        other = [i for i in range(3) if i != ax]
        area = (fb[other[0] + 3] - fb[other[0]]) * (fb[other[1] + 3] - fb[other[1]])
        found.append((face, area, fb))
    if not found:
        raise RuntimeError(f'plane not found: axis={axis} at {coord}')
    found.sort(key=lambda t: -t[1])
    return _corresponding(comp, found[0][0])


def add_stack(assembly, comps, mates, label, a, b, kind, distance=None):
    mates.append({'joint': label, 'kind': kind, 'a': a[0], 'b': b[0],
                  'distance_mm': distance})
    assembly.add_mate(kind, a[1], b[1], distance_mm=distance)


def mate_core(assembly, comps, mates):
    p1, p6, p7 = comps['P1'], comps['P6'], comps['P7']
    # shaft collar Ø24 in bracket counterbore Ø24x3
    add_stack(assembly, comps, mates, 'P6@P1', ('P1.counterbore24', cyl_face(p1, 'x', 12.0)),
              ('P6.collar24', cyl_face(p6, 'x', 12.0)), 'concentric')
    add_stack(assembly, comps, mates, 'P6@P1 face', ('P1.counterbore_bottom', plane_at(p1, 'x', 3.0)),
              ('P6.collar_outer', plane_at(p6, 'x', 86.0)), 'coincident')
    # slider cross hole on the shaft
    add_stack(assembly, comps, mates, 'P7@P6', ('P7.crosshole10', cyl_face(p7, 'y', 5.0)),
              ('P6.rod10', cyl_face(p6, 'x', 5.0, near=(50.0, 0.0, 0.0))), 'concentric')
    add_stack(assembly, comps, mates, 'P7@P1 distance', ('P7.side', plane_at(p7, 'y', -10.0)),
              ('P1.left_face', plane_at(p1, 'x', 0.0)), 'distance', 40.0)
    add_stack(assembly, comps, mates, 'P7@P1 parallel', ('P7.top', plane_at(p7, 'z', 20.0)),
              ('P1.front', plane_at(p1, 'z', 20.0)), 'parallel')


def mate_bracket_pin(assembly, comps, mates, label, hole, pin='P8', nut='P9'):
    p1 = comps['P1']
    pin_c = comps[pin + '_' + label]
    nut_c = comps[nut + '_' + label]
    add_stack(assembly, comps, mates, label + '.pin@P1', ('P1.hole', cyl_face(p1, 'z', 4.0, near=(hole[0], hole[1], 0.0))),
              (pin + '.shaft', cyl_face(pin_c, 'x', 4.0)), 'concentric')
    add_stack(assembly, comps, mates, label + '.pin_head@P1', ('pin.head_under', plane_at(pin_c, 'x', 3.0)),
              ('P1.front', plane_at(p1, 'z', 20.0)), 'coincident')
    add_stack(assembly, comps, mates, label + '.nut@pin', (nut + '.bore', cyl_face(nut_c, 'z', 4.0)),
              (pin + '.shaft', cyl_face(pin_c, 'x', 4.0)), 'concentric')
    add_stack(assembly, comps, mates, label + '.nut@P1', (nut + '.top', plane_at(nut_c, 'z', 3.0)),
              ('P1.back', plane_at(p1, 'z', -20.0)), 'coincident')


def mate_bracket_link(assembly, comps, mates, label, hole, nut=False):
    p1 = comps['P1']
    pin_c = comps['P11_' + label]
    link_c = comps['P4_' + label]
    add_stack(assembly, comps, mates, label + '.pin@P1', ('P1.hole', cyl_face(p1, 'z', 4.0, near=(hole[0], hole[1], 0.0))),
              ('P11.shaft', cyl_face(pin_c, 'x', 4.0)), 'concentric')
    add_stack(assembly, comps, mates, label + '.pin_head@P1', ('pin.head_under', plane_at(pin_c, 'x', 3.0)),
              ('P1.back', plane_at(p1, 'z', -20.0)), 'coincident')
    add_stack(assembly, comps, mates, label + '.link@pin', ('P4.hole1', cyl_face(link_c, 'z', 4.0, near=(0.0, 0.0, 0.0))),
              ('P11.shaft', cyl_face(pin_c, 'x', 4.0)), 'concentric')
    add_stack(assembly, comps, mates, label + '.link@P1', ('P4.bottom', plane_at(link_c, 'z', 0.0)),
              ('P1.front', plane_at(p1, 'z', 20.0)), 'coincident')
    if nut:
        nut_c = comps['P9_' + label]
        add_stack(assembly, comps, mates, label + '.nut@pin', ('P9.bore', cyl_face(nut_c, 'z', 4.0)),
                  ('P11.shaft', cyl_face(pin_c, 'x', 4.0)), 'concentric')
        add_stack(assembly, comps, mates, label + '.nut@link', ('P9.bottom', plane_at(nut_c, 'z', 0.0)),
                  ('P4.top', plane_at(link_c, 'z', 5.0)), 'coincident')


def mate_jaw_stack(assembly, comps, mates):
    p3 = comps['P3']
    p2 = comps['P2']
    pin_c = comps['P8_JAW']
    nut_c = comps['P9_JAW']
    add_stack(assembly, comps, mates, 'JAW.pin@P3', ('P3.hole1', cyl_face(p3, 'z', 4.0, near=(-10.69, 51.87, 0.0))),
              ('P8.shaft', cyl_face(pin_c, 'x', 4.0)), 'concentric')
    add_stack(assembly, comps, mates, 'JAW.pin_head@P3', ('pin.head_under', plane_at(pin_c, 'x', 3.0)),
              ('P3.front', plane_at(p3, 'z', 20.0)), 'coincident')
    add_stack(assembly, comps, mates, 'JAW.link@pin', ('P2.holeC', cyl_face(p2, 'z', 4.0, near=(55.61, 54.24, 0.0))),
              ('P8.shaft', cyl_face(pin_c, 'x', 4.0)), 'concentric')
    add_stack(assembly, comps, mates, 'JAW.link_z', ('P2.front', plane_at(p2, 'z', 12.5)),
              ('P3.front', plane_at(p3, 'z', 20.0)), 'distance', 7.5)
    add_stack(assembly, comps, mates, 'JAW.nut@pin', ('P9.bore', cyl_face(nut_c, 'z', 4.0)),
              ('P8.shaft', cyl_face(pin_c, 'x', 4.0)), 'concentric')
    add_stack(assembly, comps, mates, 'JAW.nut@P3', ('P9.top', plane_at(nut_c, 'z', 3.0)),
              ('P3.back', plane_at(p3, 'z', -20.0)), 'coincident')


def snapshot(s, analytical_dof):
    comps = [cast(c, 'IComponent2') for c in s.assembly.GetComponents(True) or ()]
    rows = []
    for c in comps:
        try:
            status = c.GetConstrainedStatus()
        except Exception:
            status = None
        rows.append({'name': str(c.Name2), 'path': str(c.GetPathName()),
                     'fixed': bool(c.IsFixed()), 'constrained_status': status,
                     'transform': [round(float(v), 9) for v in cast(c.Transform2, 'IMathTransform').ArrayData]})
    mates = []
    feat = cast(s.model.FirstFeature(), 'IFeature')
    while feat is not None:
        if feat.GetTypeName2() == 'MateGroup':
            child = cast(feat.GetFirstSubFeature(), 'IFeature')
            while child is not None:
                specific = child.GetSpecificFeature2()
                if specific is not None:
                    mate = cast(specific, 'IMate2')
                    try:
                        mates.append({'name': str(child.Name), 'type': int(mate.Type),
                                      'entities': int(mate.GetMateEntityCount())})
                    except Exception:
                        pass
                child = cast(child.GetNextSubFeature(), 'IFeature')
        feat = cast(feat.GetNextFeature(), 'IFeature')
    return {'component_count': len(comps), 'components': rows, 'mates': mates,
            'interference': interference(s.assembly),
            'analytical_dof': analytical_dof}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--native-pid', type=int, required=True)
    ap.add_argument('--stage', choices=['core', 'full'], default='core')
    ap.add_argument('--out', default=str(OUT))
    args = ap.parse_args()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    files = {k: PARTS / f'{k}.sldprt' for k in (
        'P1_BRACKET', 'P2_JAW_CONNECTOR', 'P3_JAW', 'P4_CONNECTOR2',
        'P5_CONNECTOR', 'P6_SHAFT', 'P7_SLIDER', 'P8_PIN2', 'P9_NUT',
        'P10_PIN', 'P11_PIN3')}
    missing = [str(p) for p in files.values() if not p.is_file()]
    if missing:
        raise RuntimeError('MISSING_PARTS: ' + ', '.join(missing))
    session = SWSession.attach_existing(args.native_pid, visible=True)
    if session.documents():
        raise RuntimeError('OTHER_DOCUMENTS_OPEN')
    assembly = AssemblySession(visible=True, base_session=session)
    report = {'scope': 'mated_core_joint_rig', 'stage': args.stage,
              'engineering_accepted': False, 'functional_linkage': False,
              'warning': ('Sheet 2 is a parts drawing; the jaw/link linkage is not '
                          'dimensioned. This assembly verifies only the joints '
                          'fully determined by part geometry.'),
              'mates_plan': [], 'errors': []}
    try:
        assembly.new_assembly()
        comps = {}

        def add(key, filekey, rotation, at):
            c = assembly.add_component(str(files[filekey]), at_mm=(0, 0, 0))
            set_transform(assembly, c, rotation, at)
            comps[key] = c
            return c

        p1 = add('P1', 'P1_BRACKET', IDENT, (0, 0, 0))
        if not assembly.fix_component(p1):
            raise RuntimeError('P1_FIX_FAILED')
        # shaft: collar local x=86 at global X=3
        add('P6', 'P6_SHAFT', IDENT, (-83.0, 0, 0))
        # slider: cross hole local (30, z=10) at global (50,0,0)
        add('P7', 'P7_SLIDER', R_SLIDER, (50.0, 30.0, -10.0))
        mates = []
        mate_core(assembly, comps, mates)
        if args.stage == 'full':
            # bracket hole A/D: P8 + nut; hole B: P11 + P4 + nut;
            # hole C: P11 + P4 (head-only)
            for key, hole in (('A', (79.65, 62.5)), ('D', (79.65, -62.5))):
                add('P8_' + key, 'P8_PIN2', R_PIN_DN, (hole[0], hole[1], 23.0))
                add('P9_' + key, 'P9_NUT', IDENT, (hole[0], hole[1], -23.0))
                mate_bracket_pin(assembly, comps, mates, key, hole)
            for key, hole, with_nut in (('B', (96.0, 42.95), True),
                                        ('C', (96.0, -42.95), False)):
                add('P11_' + key, 'P11_PIN3', R_PIN_UP, (hole[0], hole[1], -23.0))
                add('P4_' + key, 'P4_CONNECTOR2', IDENT, (hole[0], hole[1], 20.0))
                if with_nut:
                    add('P9_' + key, 'P9_NUT', IDENT, (hole[0], hole[1], 25.0))
                mate_bracket_link(assembly, comps, mates, key, hole, with_nut)
            # jaw + red link, placed clear of the bracket
            add('P3', 'P3_JAW', IDENT, (200.0, 0, 0))
            add('P2', 'P2_JAW_CONNECTOR', IDENT, (133.70, -2.37, 0.0))
            add('P8_JAW', 'P8_PIN2', R_PIN_DN, (189.31, 51.87, 23.0))
            add('P9_JAW', 'P9_NUT', IDENT, (189.31, 51.87, -23.0))
            mate_jaw_stack(assembly, comps, mates)
        report['mates_plan'] = mates
        api.rebuild(assembly.model)
        # analytical DOF table
        dof = {
            'P1_BRACKET': 0,
            'P6_SHAFT': 1,
            'P7_SLIDER': 0,
            'P8_*': 1,
            'P9_*': 1,
            'P11_*': 1,
            'P4_*': 1,
            'P3_JAW': 1,
            'P2_*': 1,
        }
        if args.stage == 'core':
            for k in ('P8_*', 'P9_*', 'P11_*', 'P4_*', 'P3_JAW', 'P2_*'):
                dof.pop(k, None)
        before = snapshot(assembly, dof)
        assembly.model.ShowNamedView2('*Isometric', 7)
        assembly.model.ViewZoomtofit2()
        assembly.model.ViewZoomout()
        assembly.model.GraphicsRedraw2()
        from PIL import Image
        bmp = out / f'GRIPPER_CORE_MATED_{args.stage}.bmp'
        png = out / f'GRIPPER_CORE_MATED_{args.stage}.png'
        if not assembly.model.SaveBMP(str(bmp), 1600, 1000):
            raise RuntimeError('PREVIEW_FAILED')
        with Image.open(bmp) as im:
            im.convert('RGB').save(png)
        bmp.unlink()
        path = out / f'GRIPPER_CORE_MATED_{args.stage}.SLDASM'
        ok, saved = assembly.save(path)
        if not ok:
            raise RuntimeError('SAVE_FAILED')
        report.update(saved=saved, preview=str(png), before=before)
        report['ok_before'] = (before['interference']['count'] == 0)
    except Exception as exc:
        report['error'] = f'{type(exc).__name__}: {exc}'
        report['traceback'] = traceback.format_exc()
    finally:
        try:
            assembly.close()
        except Exception:
            pass
        (out / 'core_report.json').write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get('error') is None else 2


if __name__ == '__main__':
    raise SystemExit(main())
