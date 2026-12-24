"""Controlled M4 coupon: a child boss attached to the floor of a blind cut.

All dimensions are declared test-design choices, not inferred drawing values.
No material, study, mesh, solver, or original project model is accessed.
"""
import argparse
import math
from pathlib import Path
import shutil
import site
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]
site.addsitedir(str(ROOT / 'output/p1_runtime/pywin32'))
from core import native_session_guard, workflow_runner as w


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--native-pid', type=int, required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    out = w.inside(ROOT / 'output', ROOT / args.output)
    out.mkdir(parents=True, exist_ok=False)
    state = dict(stage='preflight', scope='controlled_M4_downstream_fault_coupon', started_at=w.now(),
                 parameter_origin='explicit_test_design_choices', native_pid=args.native_pid,
                 dimensions_mm=dict(base=[60,40,12], center=[30,20], cavity_radius=6, child_radius=3,
                                    child_height=2, baseline_depth=5, accepted_depth=6, rejected_depth=13),
                 engineering_accepted=False, solver_calls=0, observations=[])
    w.atomic(out / 'state.json', state)
    timer = time.perf_counter()
    try:
        with native_session_guard.session(args.native_pid, visible=False, instruction=state['dimensions_mm']) as (base, receipt):
            from bridge.sw_session import cast
            from bridge.native_target import require_target
            from core import api_functions as api, native_feature_state as health
            from core import native_cut_transaction as transaction, section_checks
            state['session_receipt'] = str(receipt)
            state['stage'] = 'building_coupon'
            w.atomic(out / 'state.json', state)
            model = base.new_part()
            body = cast(api.extrude_profile_at(model,'front',dict(type='rect',x=0,y=0,w=60,h=40),12),'IFeature')
            body.Name = 'BASE'
            cut = cast(api.cut_profile_at(model,'front',dict(type='circle',cx=30,cy=20,r=6),5,12),'IFeature')
            cut.Name = 'PARENT_CUT'
            child = cast(api.extrude_on_ref(model,dict(target='PARENT_CUT',kind='top',point=[30,20,7],
                normal=[0,0,1],bounds=[24,14,36,26],z0=7,z1=7,is_z_normal=True),
                dict(type='circle',cx=30,cy=20,r=3),2),'IFeature')
            child.Name = 'FLOOR_CHILD'
            api.rebuild(model)
            baseline_path = out / 'baseline.sldprt'
            if not base.save_as(baseline_path) or not baseline_path.is_file():
                raise RuntimeError('BASELINE_SAVE_FAILED')
            cut_id, child_id = int(cut.GetID()), int(child.GetID())
            original = health.snapshot(model)
            descendants = health.descendants(original, cut_id)
            if child_id not in descendants:
                raise RuntimeError('REAL_DOWNSTREAM_DEPENDENCY_NOT_ESTABLISHED')
            state.update(target_native_id=cut_id, child_native_id=child_id, descendants=descendants,
                         baseline_health=original, baseline_sha256=w.sha(baseline_path))
            base.close_current()
            working = out / 'working.sldprt'
            shutil.copyfile(baseline_path, working)
            model = base.model = cast(base.app.OpenDoc6(str(working),1,1,'',0,0),'IModelDoc2')
            if model is None:
                raise RuntimeError('WORKING_COPY_OPEN_FAILED')
            initial = health.snapshot(model)
            configuration = initial['configuration']
            if health.identities(initial) != health.identities(original):
                raise RuntimeError('REOPEN_CHANGED_FEATURE_IDENTITIES')

            def target_guard():
                return require_target(base.app,model,native_pid=args.native_pid,path=working,configuration=configuration)

            def observe():
                observed_health = health.snapshot(model)
                volume = api.volume_m3(model)
                volume = volume * 1e9 if volume is not None else None
                ray = section_checks.observer(model)
                traces = [ray([x,20,-1],[0,0,1]) for x in (30,34,38)]
                matched = []
                for depth in (5,6):
                    expected_volume = 60*40*12 - math.pi*6**2*depth + math.pi*3**2*2
                    expected_rays = [[[1,15-depth]],[[1,13-depth]],[[1,13]]]
                    if (observed_health['healthy'] and api.body_count(model)==1 and volume is not None
                            and abs(volume-expected_volume)<1e-4
                            and all(section_checks.compare_intervals(t['material_intervals_mm'],e,.001)
                                    for t,e in zip(traces,expected_rays))):
                        matched.append(depth)
                return dict(ok=len(matched)==1,matched_depths_mm=matched,volume_mm3=volume,rays=traces,
                            healthy=observed_health['healthy'],scope='Independent analytic volume and three material rays')

            state['baseline_verification'] = observe()
            if state['baseline_verification']['matched_depths_mm'] != [5]:
                raise RuntimeError('INDEPENDENT_BASELINE_GEOMETRY_REJECTED')
            state['stage'] = 'valid_parent_edit'
            w.atomic(out / 'state.json', state)
            valid = transaction.attempt(model,cut_id,5,6,observe,guard=target_guard)
            state['valid_edit'] = valid
            if valid['status'] != 'committed' or valid['attempted_verification']['matched_depths_mm'] != [6]:
                raise RuntimeError('VALID_DOWNSTREAM_CHANGE_NOT_VERIFIED')
            state['stage'] = 'inducing_missing_floor'
            w.atomic(out / 'state.json', state)
            rejected = transaction.attempt(model,cut_id,6,13,observe,guard=target_guard)
            state['fault_attempt'] = rejected
            failed = [row for row in rejected['attempted_health']['features']
                      if row['id'] in descendants and row['error_code'] != 0]
            qualified = (rejected['status']=='rolled_back' and bool(failed)
                         and rejected['rollback_verification']['matched_depths_mm']==[6])
            state['downstream_failed_features'] = failed
            state['actual_downstream_fault_verified'] = qualified
            if not base.save_as(working):
                raise RuntimeError('RESTORED_WORKING_SAVE_FAILED')
            restored = health.snapshot(model)
            state['restored_verification'] = observe()
            base.close_current()
            saved_sha = w.sha(working)
            state['stage'] = 'read_only_reopen'
            w.atomic(out / 'state.json', state)
            model = base.model = cast(base.app.OpenDoc6(str(working),1,3,'',0,0),'IModelDoc2')
            if model is None:
                raise RuntimeError('READONLY_REOPEN_FAILED')
            reopened = health.snapshot(model)
            state['reopened_verification'] = observe()
            state['reopened_health'] = reopened
            if (not reopened['healthy'] or health.identities(reopened)!=health.identities(restored)
                    or state['reopened_verification']['matched_depths_mm'] != [6]):
                raise RuntimeError('SAVED_DOWNSTREAM_REPAIR_NOT_VERIFIED')
            base.close_current()
            if w.sha(working)!=saved_sha or w.sha(baseline_path)!=state['baseline_sha256']:
                raise RuntimeError('READONLY_OR_BASELINE_HASH_CHANGED')
            state.update(working_sha256=saved_sha,source_checkpoint_unchanged=True,read_only_reopen_verified=True,
                         stage='completed' if qualified else 'completed_but_fault_not_induced',ended_at=w.now(),
                         elapsed_seconds=time.perf_counter()-timer)
            w.atomic(out / 'state.json', state)
        print(f"{state['stage']}; genuine downstream failure={qualified}; solver calls=0; {state['elapsed_seconds']:.3f}s")
        return 0 if qualified else 2
    except BaseException as exc:
        state.update(stage='failed_needs_review',ended_at=w.now(),elapsed_seconds=time.perf_counter()-timer,
                     error=type(exc).__name__+': '+str(exc),traceback=traceback.format_exc())
        w.atomic(out / 'state.json', state)
        raise


if __name__ == '__main__':
    raise SystemExit(main())
