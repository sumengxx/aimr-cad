"""Rebind a qualified part/drawing copy, then verify its delivery references read-only."""
import argparse,shutil,site,sys,time,traceback
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w,native_session_guard as ng,native_feature_state as health
from drawing import associative_plan,coverage,presentation,manufacturing_annotations as ma

def main():
    ap=argparse.ArgumentParser();ap.add_argument('plan');ap.add_argument('--native-pid',type=int,required=True);ap.add_argument('--output',required=True);a=ap.parse_args()
    p=w.inside(ROOT,ROOT/a.plan);plan=w.read(p);bindings={str(p):w.sha(p),**plan['input_bindings']}
    if any(w.sha(f)!=h for f,h in bindings.items()):raise RuntimeError('BOUND_INPUT_CHANGED')
    proof=w.read(plan['qualification_state']);baseline=w.read(plan['drawing_baseline_state']);dp=w.read(plan['drawing_plan'])
    if not proof.get('qualified') or not all(s['reopened']['qualified'] for s in proof['stages']):raise RuntimeError('QUALIFIED_REOPENED_SOURCE_REQUIRED')
    out=w.inside(ROOT/'deliverables',ROOT/a.output);out.mkdir(parents=True,exist_ok=False)
    model=out/'model.sldprt';drawing=out/'engineering.slddrw'
    for old,new in [(plan['source_model'],model),(plan['source_drawing'],drawing),(plan['source_pdf'],out/'engineering.pdf')]:shutil.copyfile(old,new)
    state=dict(stage='copied',input_bindings=bindings,solver_calls=0,model_rebuilds=0,engineering_accepted=False,manufacturing_accepted=False);start=time.perf_counter();w.atomic(out/'native_receipt.json',state)
    try:
        with ng.session(a.native_pid,visible=True,inputs=list(bindings),instruction=plan) as (base,receipt):
            from bridge.sw_session import cast
            from drawing.session import DrawingSession
            state['session_receipt']=str(receipt)
            if not base.app.ReplaceReferencedDocument(str(drawing),plan['source_model'],str(model)):raise RuntimeError('DELIVERY_REFERENCE_REBIND_FAILED')
            hashes={str(f):w.sha(f) for f in (model,drawing,out/'engineering.pdf')}
            ds=DrawingSession(base_session=base);ds.part=cast(base.app.OpenDoc6(str(model),1,3,'',0,0),'IModelDoc2')
            ds.model=cast(base.app.OpenDoc6(str(drawing),3,3,'',0,0),'IModelDoc2');ds.drawing=cast(ds.model,'IDrawingDoc');ds.activate_drawing()
            state['health']=health.snapshot(ds.part);state['authoring']=health.sketch_constraints(ds.part)
            bodies=cast(ds.part,'IPartDoc').GetBodies2(0,False)
            state['body_fault_count']=int(cast(cast(bodies[0],'IBody2').Check3,'IFaultEntity').Count) if len(bodies)==1 else None
            obs=coverage.observe(ds);state['drawing_observation']=obs
            state['drawing_check']=associative_plan.evaluate(dp,baseline['created_dimensions'],obs,model)
            state['presentation']=presentation.evaluate(dp['presentation_contract'],presentation.observe(ds))
            full=ma.observe(ds);state['display']=ma.evaluate_display_values(dict(version=1,required_dimensions=[d['name'] for d in baseline['created_dimensions']]),full['display_integrity'])
            if (not state['health']['healthy'] or not state['authoring']['all_fully_defined'] or state['body_fault_count']!=0 or
                not all(state[k]['ok'] for k in ('drawing_check','presentation','display'))):raise RuntimeError('DELIVERY_NATIVE_CHECK_FAILED')
            docs=[cast(d,'IModelDoc2') for d in base.app.GetDocuments() or []]
            if any(Path(d.GetPathName()).resolve() not in {model,drawing} for d in docs):raise RuntimeError('FOREIGN_DOCUMENT_APPEARED')
            for d in docs:base.app.CloseDoc(d.GetTitle())
            if any(w.sha(f)!=h for f,h in hashes.items()) or w.sha(model)!=bindings[plan['source_model']]:raise RuntimeError('READONLY_DELIVERY_CHANGED')
            state.update(stage='completed',qualified=True,saved_hashes=hashes,documents_empty=True,elapsed_s=time.perf_counter()-start)
            w.atomic(out/'native_receipt.json',state)
        print('DELIVERY_REFERENCES_AND_READONLY_REOPEN_PASSED')
    except BaseException as e:
        state.update(stage='failed_needs_review',error=str(e),traceback=traceback.format_exc());w.atomic(out/'native_receipt.json',state);raise

if __name__=='__main__':main()
