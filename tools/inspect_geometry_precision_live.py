"""Bounded read-only volume precision, ray and sketch diagnostic; never saves a part."""
import argparse
from pathlib import Path
import site
import sys
import time
import traceback

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'src')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import native_session_guard,native_feature_state,section_checks,sketch_definition
from core import workflow_runner as w
from diagnose_step_volume_live import measures


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('plan');ap.add_argument('--native-pid',required=True,type=int)
    ap.add_argument('--output',required=True);args=ap.parse_args()
    plan_path=w.inside(ROOT,ROOT/args.plan);plan=w.read(plan_path)
    bindings={str(plan_path):w.sha(plan_path),**plan['input_bindings']}
    if any(w.sha(name)!=h for name,h in bindings.items()):raise RuntimeError('BOUND_INPUT_CHANGED')
    source=Path(plan['source_model']).resolve();out=w.inside(ROOT/'output',ROOT/args.output)
    out.mkdir(parents=True,exist_ok=False);start=time.perf_counter()
    state=dict(stage='preflight',started_at=w.now(),input_bindings=bindings,solver_calls=0,part_saved=False)
    w.atomic(out/'state.json',state)
    try:
        with native_session_guard.session(args.native_pid,visible=True,inputs=list(bindings),instruction=plan) as (base,receipt):
            from bridge.sw_session import cast
            state['session_receipt']=str(receipt)
            model=cast(base.app.OpenDoc6(str(source),1,3,'',0,0),'IModelDoc2')
            if model is None or Path(model.GetPathName()).resolve()!=source:raise RuntimeError('BOUND_MODEL_OPEN_FAILED')
            state['health']=native_feature_state.snapshot(model)
            if 'mass_property2_levels' in plan:
                state['volumes']={}
                ext=cast(model.Extension,'IModelDocExtension')
                for level in plan['mass_property2_levels']:
                    if type(level) is not int or level not in (0,1,2):raise ValueError('DOCUMENTED_MASS_PROPERTY2_LEVEL_REQUIRED')
                    mp=cast(ext.CreateMassProperty2(),'IMassProperty2')
                    mp.UseSystemUnits=True;mp.AccuracyLevel=level
                    recalculated=bool(mp.Recalculate())
                    state['volumes']['mass_property2_'+str(level)]=dict(volume=float(mp.Volume),
                        accuracy_readback=int(mp.AccuracyLevel),recalculated=recalculated)
            else:state['volumes']=measures(model)
            observer=section_checks.observer(model);state['sections']=[]
            for probe in plan.get('probes',[]):
                try:
                    row=observer(probe['origin_mm'],probe['direction'],include_hits=True)
                    row['matches_expected']=section_checks.compare_intervals(row['material_intervals_mm'],probe['expected_material_mm'],.005)
                    state['sections'].append(dict(probe=probe,observation=row))
                except ValueError as exc:state['sections'].append(dict(probe=probe,error=str(exc)))
            if plan.get('read_sketches',False):
                ids=[f['id'] for f in state['health']['features'] if f['type'] in ('ProfileFeature','3DProfileFeature')]
                state['sketches']=[sketch_definition.observe(native_feature_state.by_id(model,sid)) for sid in ids]
            docs=[cast(d,'IModelDoc2') for d in base.app.GetDocuments() or ()]
            if any(Path(d.GetPathName()).resolve()!=source for d in docs):raise RuntimeError('FOREIGN_DOCUMENT_APPEARED')
            for doc in docs:base.app.CloseDoc(doc.GetTitle())
            if any(w.sha(name)!=h for name,h in bindings.items()):raise RuntimeError('READONLY_INPUT_CHANGED')
            state.update(stage='completed',diagnostic_completed=True,qualified=False,documents_empty=True,
                         finished_at=w.now(),elapsed_s=time.perf_counter()-start)
            w.atomic(out/'state.json',state)
        print('GEOMETRY_PRECISION_DIAGNOSTIC_COMPLETED')
    except BaseException as exc:
        state.update(stage='failed_needs_review',error=type(exc).__name__+': '+str(exc),traceback=traceback.format_exc())
        w.atomic(out/'state.json',state);raise


if __name__=='__main__':main()
