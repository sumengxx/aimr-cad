"""Guarded analytic coupons for datum/face cuts, with saved BREP rechecks.

These are executor qualification fixtures, not engineering product designs.
"""
import argparse
import math
from pathlib import Path
import shutil
import site
import sys
import time
import traceback
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]
from core import workflow_runner as w


def cases():
    rows = []
    for plane, start, u, v, length in [('front', 30, 0, 0, 40),
                                      ('right', 20, 0, 10, 40),
                                      ('top', 15, 0, 10, 30)]:
        for through in (False, True):
            rows.append(dict(id=plane + ('_through' if through else '_blind'),
                             plane=plane, start_mm=start, depth_mm=None if through else 5,
                             profile=dict(type='circle', cx=u, cy=v, r=3),
                             expected_removed_mm3=math.pi * 9 * (length if through else 5)))
    rows += [dict(id='right_reverse_negative_start', plane='right', start_mm=-20,
                  depth_mm=7, reverse=True, profile=dict(type='circle', cx=0, cy=10, r=3),
                  expected_removed_mm3=math.pi * 9 * 7),
             dict(id='top_internal_negative_start', plane='top', start_mm=-5,
                  depth_mm=5, profile=dict(type='circle', cx=0, cy=10, r=3),
                  expected_removed_mm3=math.pi * 9 * 5)]
    # Two semicircles are an independent analytic circle, using the path mapper.
    for plane, start, u, v in [('right', 20, 0, 10), ('top', 15, 0, 10)]:
        rows.append(dict(id=plane + '_arc_path', plane=plane, start_mm=start, depth_mm=5,
                         profile=dict(type='path', start=[u+3, v], segments=[
                             dict(type='arc', to=[u-3, v], center=[u, v], clockwise=False),
                             dict(type='arc', to=[u+3, v], center=[u, v], clockwise=False)]),
                         expected_removed_mm3=math.pi * 9 * 5))
    rows.append(dict(id='face_front_arc_path', plane='top', face_kind='front',
                     start_mm=-15, depth_mm=5,
                     profile=dict(type='path', start=[3, 10], segments=[
                         dict(type='arc', to=[-3, 10], center=[0, 10], clockwise=False),
                         dict(type='arc', to=[3, 10], center=[0, 10], clockwise=False)]),
                     expected_removed_mm3=math.pi * 9 * 5))
    return rows


def frozen_sources():
    paths = [ROOT / 'run_reconstruct.py']
    paths += [p for folder in ('src', 'tests', 'tools') for p in (ROOT / folder).rglob('*')
              if p.suffix in ('.py', '.cs')]
    return {p.relative_to(ROOT).as_posix(): w.sha(p) for p in sorted(paths)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--native-pid', type=int, required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--case', action='append')
    parser.add_argument('--dispatcher', action='store_true', help='Exercise the production schema/compiler/builder path.')
    args = parser.parse_args()
    selected = [c for c in cases() if not args.case or c['id'] in args.case]
    if not selected or (args.case and set(args.case) != {c['id'] for c in selected}):
        raise ValueError('UNKNOWN_OR_EMPTY_CASE_SELECTION')
    out = w.inside(ROOT / 'output', ROOT / args.output)
    out.mkdir(parents=True, exist_ok=False)
    timer = time.perf_counter()
    frozen = frozen_sources()
    state = dict(stage='preflight', started_at=w.now(), native_pid=args.native_pid,
                 source_digest=w.digest(frozen), cases=[], engineering_accepted=False,
                 structural_solver_calls=0)
    pending = ROOT / 'output/assembly_reconstruction/native_call_pending.json'
    w.atomic(out / 'source_manifest.json', dict(sources=frozen))
    w.atomic(out / 'state.json', state)
    try:
        with w.lock(ROOT / 'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            require_clear(ROOT)
            if pending.exists():
                raise RuntimeError('NATIVE_STATE_REQUIRES_REVIEW')
            site.addsitedir(str(ROOT / 'output/p1_runtime/pywin32'))
            from bridge.sw_session import SWSession, cast
            from core import api_functions as api, builder, native_feature_state as health, references, section_checks
            base = SWSession.attach_existing(args.native_pid, visible=True)
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:
                raise RuntimeError('IDLE_SESSION_REQUIRED')
            state['native_revision'] = base.app.RevisionNumber()
            for relative in frozen:
                dest = out / 'source' / relative
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / relative, dest)
            with pending.open('x', encoding='utf-8') as stream:
                import json
                json.dump(dict(token=uuid4().hex, run=str(out), pid=args.native_pid,
                               operation='analytic_datum_cut_qualification'), stream)
            for case in selected:
                row = dict(spec=case, status='building')
                state['cases'].append(row)
                state.update(stage='building', current_case=case['id'])
                w.atomic(out / 'state.json', state)
                row['baseline_volume_mm3'] = 48000
                try:
                    if args.dispatcher:
                        cut = dict(id='CUT', op='cut', profile=case['profile'], depth=case['depth_mm'],
                                   through=case['depth_mm'] is None, reverse=case.get('reverse', False))
                        if case.get('face_kind'):
                            cut['on'] = 'BASE.' + case['face_kind']
                        else:
                            cut.update(plane=case['plane'], from_plane=True, start_offset=case['start_mm'])
                        row['dispatcher_report'] = builder.build(dict(version='2.0', unit='mm',
                            name='DatumCut_' + case['id'], features=[dict(id='BASE', op='extrude',
                                plane='front', profile=dict(type='rect', x=-20, y=-15, w=40, h=30),
                                depth=40, start_offset=-10), cut]), session=base,
                            out_dir=out / 'dispatcher' / case['id'])
                        model = base.model
                        if not row['dispatcher_report']['validation']['ok']:
                            raise RuntimeError('DISPATCHER_VALIDATION_REJECTED')
                    else:
                        model = base.new_part()
                        api.extrude_profile_at(model, 'front', dict(type='rect', x=-20, y=-15, w=40, h=30), 40, -10)
                        api.rebuild(model)
                    if args.dispatcher:
                        pass
                    elif case.get('face_kind'):
                        info = references.resolve_face(dict(target='BASE', kind=case['face_kind']),
                            dict(BASE=references.feature_state(dict(type='rect', x=-20, y=-15, w=40, h=30), -10, 40)))
                        feature = api.cut_on_ref(model, info, case['profile'], case['depth_mm'])
                    else:
                        feature = api.cut_profile_from_plane(model, case['plane'], case['profile'],
                            case['depth_mm'], case['start_mm'], case.get('reverse', False))
                    if not args.dispatcher:
                        api.set_feature_name(feature, 'QUALIFIED_CUT')
                    api.rebuild(model)
                except RuntimeError as exc:
                    # Every requested cut is a positive fixture. Stop on rejection;
                    # leave the pending guard for review of any mutation state.
                    row.update(status='rejected', error=str(exc), feature_tree=api.feature_tree(model))
                    raise
                else:
                    def observe():
                        part = cast(model, 'IPartDoc')
                        bodies = [cast(b, 'IBody2') for b in (part.GetBodies2(0, False) or ())]
                        h = health.snapshot(model)
                        volume = api.volume_m3(model) * 1e9
                        expected = 48000 - case['expected_removed_mm3']
                        # Centerline is measured independently of volume, in world coordinates.
                        axis = {'front': 2, 'right': 0, 'top': 1}[case['plane']]
                        center = [0, 0, 10] if axis != 2 else [0, 0, 0]
                        origin = list(center); origin[axis] = -50
                        direction = [0, 0, 0]; direction[axis] = 1
                        trace = section_checks.trace(model, origin, direction)
                        lo, hi = {0: (-20, 20), 1: (-15, 15), 2: (-10, 30)}[axis]
                        start = case['start_mm']
                        end = start + (1 if case.get('reverse') or case.get('face_kind') else -1) * (case['depth_mm'] or 1000)
                        cut_lo, cut_hi = sorted((start, end))
                        intervals = [[a+50, b+50] for a, b in ((lo, min(hi, cut_lo)), (max(lo, cut_hi), hi)) if b-a > 1e-8]
                        ray_ok = section_checks.compare_intervals(trace['material_intervals_mm'], intervals, .001)
                        return dict(volume_mm3=volume, expected_mm3=expected,
                                    volume_error_mm3=volume-expected, health=h, body_count=len(bodies),
                                    body_check_codes=[b.Check2() for b in bodies], centerline=trace,
                                    expected_centerline_mm=intervals, centerline_ok=ray_ok,
                                    ok=abs(volume-expected) < .001 and h['healthy'] and len(bodies) == 1
                                       and ray_ok and all(b.Check2() == 0 for b in bodies))
                    row['before_save'] = observe()
                    path = out / (case['id'] + '.sldprt')
                    if not base.save_as(path) or not path.is_file():
                        raise RuntimeError('QUALIFICATION_SAVE_FAILED')
                    sha = w.sha(path)
                    base.close_current()
                    model = base.model = cast(base.app.OpenDoc6(str(path), 1, 3, '', 0, 0), 'IModelDoc2')
                    if model is None or Path(model.GetPathName()).resolve() != path:
                        raise RuntimeError('QUALIFICATION_REOPEN_FAILED')
                    row['reopened'] = observe()
                    base.close_current()
                    row.update(status='passed' if row['before_save']['ok'] and row['reopened']['ok'] else 'failed',
                               native=str(path), sha256=sha, readonly_hash_unchanged=w.sha(path) == sha)
                    if not row['readonly_hash_unchanged']:
                        raise RuntimeError('READONLY_NATIVE_HASH_CHANGED')
                base.close_current()
                if base.app.GetDocuments() or base.app.ActiveDoc is not None:
                    raise RuntimeError('OWNED_DOCUMENTS_REMAIN')
                w.atomic(out / 'state.json', state)
                print(case['id'] + ': ' + row['status'], flush=True)
            if frozen_sources() != frozen:
                raise RuntimeError('SOURCE_BINDING_CHANGED')
            state.update(stage='completed', finished_at=w.now(), open_documents=[],
                         elapsed_s=time.perf_counter()-timer,
                         passed=sum(c['status']=='passed' for c in state['cases']), total=len(selected))
            w.atomic(out / 'state.json', state)
            pending.rename(out / 'native_operation_completed.json')
            return 0 if state['passed'] == state['total'] else 2
    except BaseException as exc:
        state.update(stage='failed_needs_review', error=type(exc).__name__+': '+str(exc),
                     traceback=traceback.format_exc(), finished_at=w.now())
        w.atomic(out / 'state.json', state)
        raise


if __name__ == '__main__':
    raise SystemExit(main())
