"""Correct source-page X handedness in existing circular sketches using signed drivers."""
import argparse,shutil,site,sys,time,traceback
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT),str(ROOT/'src')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w,native_session_guard,native_feature_state as health
from core import sketch_definition as sd,reconstruction as r,api_functions as api,source_frame


def main():
    ap=argparse.ArgumentParser();ap.add_argument('plan');ap.add_argument('--native-pid',type=int,required=True);ap.add_argument('--output',required=True)
    args=ap.parse_args();path=w.inside(ROOT,ROOT/args.plan);plan=w.read(path);bindings={str(path):w.sha(path),**plan['input_bindings']}
    if any(w.sha(p)!=h for p,h in bindings.items()):raise ValueError('BOUND_INPUT_CHANGED')
    source=Path(plan['source_model']);out=w.inside(ROOT/'output',ROOT/args.output);out.mkdir(parents=True,exist_ok=False)
    native=out/'model.sldprt';shutil.copyfile(source,native)
    state=dict(stage='preflight',started_at=w.now(),source_model=str(source),source_sha256=w.sha(source),input_bindings=bindings,
        changes=[],qualified=False,replacement_part_builds=0,solver_calls=0)
    w.atomic(out/'state.json',state);start=time.perf_counter()
    try:
        with native_session_guard.session(args.native_pid,visible=True,inputs=list(bindings),instruction=plan) as (base,receipt):
            from bridge.sw_session import cast
            import pythoncom
            state['session_receipt']=str(receipt)
            model=cast(base.app.OpenDoc6(str(native),1,1,'',0,0),'IModelDoc2')
            before=health.snapshot(model);state['before_health']=before
            state['baseline_geometry']=r.observe(model,w.read(plan['baseline_requirements']))
            if not before['healthy'] or not state['baseline_geometry']['drawing_requirements']['ok']:raise RuntimeError('BASELINE_NOT_QUALIFIED')
            initial=[sd.observe(health.by_id(model,i)) for i in plan['sketch_ids']];state['before_sketches']=initial
            for sketch in initial:
                dimensions=[d for d in sketch['dimensions'] if d['dimension_type']==11]
                if sketch['status']!=3 or not dimensions or any(s['type']!=1 for s in sketch['segments']):raise RuntimeError('CIRCULAR_FULLY_DEFINED_HORIZONTAL_DRIVER_REQUIRED')
                for d in dimensions:
                    name='@'.join(d['name'].split('@')[:2]);parameter=cast(model.Parameter(name),'IDimension')
                    if parameter.DrivenState!=2:raise RuntimeError('DRIVING_DIMENSION_REQUIRED')
                    value=float(parameter.SystemValue)
                    if abs(value-d['value_m'])>1e-9:raise RuntimeError('SOURCE_DRIVER_CHANGED')
                    status=int(parameter.SetSystemValue3(-value,1,pythoncom.Empty))
                    state['changes'].append(dict(sketch_id=sketch['id'],parameter_name=name,old_m=value,requested_m=-value,return_status=status))
                    w.atomic(out/'state.json',state)
                    if status!=0:break
                if state['changes'][-1]['return_status']!=0:break
            api.rebuild(model)
            state['after_health']=health.snapshot(model)
            state['after_sketches']=[sd.observe(health.by_id(model,i)) for i in plan['sketch_ids']]
            state['reflected_sketch_checks']=[source_frame.reflected_circle_sketch(a,b) for a,b in zip(initial,state['after_sketches'])]
            state['authoring']=health.sketch_constraints(model)
            state['geometry']=r.observe(model,w.read(plan['post_requirements']))
            qualified=(all(c['return_status']==0 for c in state['changes']) and all(state['reflected_sketch_checks']) and
                state['after_health']['healthy'] and set(health.identities(before))<=set(health.identities(state['after_health'])) and
                state['authoring']['all_fully_defined'] and state['geometry']['drawing_requirements']['ok'])
            destination=native if qualified else out/'rejected_diagnostic.sldprt'
            saved=model.SaveAs4(str(destination),0,1,0,0)
            if not bool(saved[0] if isinstance(saved,(tuple,list)) else saved):raise RuntimeError('SAVE_FAILED')
            base.app.CloseDoc(model.GetTitle())
            if qualified:
                digest=w.sha(native);model=cast(base.app.OpenDoc6(str(native),1,3,'',0,0),'IModelDoc2')
                state['reopened_geometry']=r.observe(model,w.read(plan['post_requirements']))
                state['reopened_health']=health.snapshot(model);base.app.CloseDoc(model.GetTitle())
                if not state['reopened_geometry']['drawing_requirements']['ok'] or not state['reopened_health']['healthy'] or w.sha(native)!=digest:raise RuntimeError('READONLY_REOPEN_FAILED')
                state['saved_sha256']=digest
            state.update(qualified=qualified,stage='completed' if qualified else 'rejected_known_state_closed',
                finished_at=w.now(),elapsed_s=time.perf_counter()-start,documents_empty=True)
            w.atomic(out/'state.json',state)
        print('SOURCE_FRAME_REFLECTION_PASSED' if qualified else 'SOURCE_FRAME_REFLECTION_REJECTED');return 0 if qualified else 2
    except BaseException as exc:
        state.update(stage='failed_needs_review',error=type(exc).__name__+': '+str(exc),traceback=traceback.format_exc());w.atomic(out/'state.json',state);raise


if __name__=='__main__':raise SystemExit(main())
