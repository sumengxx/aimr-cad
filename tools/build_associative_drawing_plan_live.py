"""Qualify a saved geometry checkpoint and create its explicitly planned drawing; no rebuild."""
import argparse,json,shutil,site,sys,time,traceback
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT),str(ROOT/'src')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import native_session_guard,workflow_runner as w,reconstruction as r
from drawing import associative_plan as drawing_plan,coverage,presentation


def main():
    ap=argparse.ArgumentParser();ap.add_argument('plan');ap.add_argument('--native-pid',type=int,required=True);ap.add_argument('--output',required=True);a=ap.parse_args()
    plan_path=w.inside(ROOT,ROOT/a.plan);plan=w.read(plan_path);drawing_plan.validate(plan)
    bindings={str(plan_path):w.sha(plan_path),**plan['input_bindings']}
    if any(w.sha(p)!=h for p,h in bindings.items()):raise RuntimeError('BOUND_INPUT_CHANGED')
    out=w.inside(ROOT/'output',ROOT/a.output);out.mkdir(parents=True,exist_ok=False)
    model=out/'model.sldprt';shutil.copyfile(plan['source_model'],model)
    requirements=w.read(plan['requirements']);audit=w.read(plan['drawing_audit'])
    if plan.get('feature_inventory_file'):
        inventory_path=w.inside(ROOT,plan['feature_inventory_file']);inventory=w.read(inventory_path)
        if (str(inventory_path) not in bindings or inventory.get('kind')!='qualified_native_feature_inventory' or
                inventory.get('native_sha256')!=w.sha(plan['source_model'])):
            raise ValueError('BOUND_NATIVE_FEATURE_INVENTORY_REQUIRED')
        instruction=dict(features=inventory['features'])
    else:instruction=w.read(plan['recipe_batch'])['items'][0]['instruction']
    state=dict(stage='preflight',started_at=w.now(),input_bindings=bindings,model_source=plan['source_model'],
               native_model_rebuilds=0,solver_calls=0,engineering_accepted=False,manufacturing_accepted=False)
    w.atomic(out/'state.json',state);start=time.perf_counter()
    try:
        with native_session_guard.session(a.native_pid,visible=True,inputs=list(bindings),instruction=plan) as (base,receipt):
            from bridge.sw_session import cast
            from core import native_feature_state as health
            from drawing.session import DrawingSession
            from drawing.template import template_for
            from drawing.pipeline import save_drawing_outputs
            state['session_receipt']=str(receipt);w.atomic(out/'source_manifest.json',w.read(receipt))
            s=DrawingSession(base_session=base);s.part=cast(base.app.OpenDoc6(str(model),1,3,'',0,0),'IModelDoc2')
            geometry=r.observe(s.part,requirements,audit=audit,instruction=instruction);state['geometry_qualification']=geometry
            if not geometry['drawing_requirements']['ok'] or not geometry['drawing_audit']['geometry_verified']:
                base.app.CloseDoc(s.part.GetTitle())
                state.update(stage='rejected_geometry_known_state_closed',qualified=False,open_documents=[],
                             finished_at=w.now(),elapsed_s=time.perf_counter()-start)
                w.atomic(out/'state.json',state)
                print('CHECKPOINT_GEOMETRY_NOT_QUALIFIED');return 2
            state['health']=health.snapshot(s.part)
            state['authoring']=health.sketch_constraints(s.part)
            if not state['health']['healthy']:raise RuntimeError('HEALTHY_CHECKPOINT_REQUIRED')
            s.new_drawing(template_for(plan['paper'])[0]);s.activate_drawing()
            if plan.get('presentation_contract'):presentation.prepare_sheet(s,plan['presentation_contract'])
            state.update(stage='creating_dimensions');w.atomic(out/'state.json',state)
            created=drawing_plan.create(s,plan);state['created_dimensions']=created
            if plan.get('caption'):
                s.drawing.CreateText2(str(plan['caption']),.025,.278,0.,.0035,0.)
            for note in plan.get('sheet_notes',[]):
                presentation.add_note(s,note['text'],note['position_m'],height=note.get('height_m',.0035),bold=note.get('bold',False))
            observed=coverage.observe(s);state['drawing_before_save']=drawing_plan.evaluate(plan,created,observed,model)
            if not state['drawing_before_save']['ok']:raise RuntimeError('DRAWING_PLAN_CHECK_FAILED')
            display_contract=dict(version=1,required_dimensions=[row['name'] for row in created])
            exported=save_drawing_outputs(s,out/'engineering.slddrw',out/'engineering.pdf',display_contract=display_contract,
                                          presentation_contract=plan.get('presentation_contract'))
            state['exported']=exported
            if exported['blocked'] or not exported['saved_ok'] or not exported['pdf_ok']:raise RuntimeError('DRAWING_EXPORT_FAILED')
            drawing=out/'engineering.slddrw'
            def close_owned():
                docs=[cast(d,'IModelDoc2') for d in base.app.GetDocuments() or ()]
                if any(Path(d.GetPathName()).resolve() not in {model,drawing} for d in docs):raise RuntimeError('FOREIGN_DOCUMENT_APPEARED')
                for title in [d.GetTitle() for d in docs]:base.app.CloseDoc(title)
            close_owned();hashes={str(p):w.sha(p) for p in (model,drawing,out/'engineering.pdf')}
            s=DrawingSession(base_session=base);s.part=cast(base.app.OpenDoc6(str(model),1,3,'',0,0),'IModelDoc2')
            s.model=cast(base.app.OpenDoc6(str(drawing),3,3,'',0,0),'IModelDoc2');s.drawing=cast(s.model,'IDrawingDoc');s.activate_drawing()
            state['reopened_observation']=coverage.observe(s)
            state['reopened']=drawing_plan.evaluate(plan,created,state['reopened_observation'],model)
            if plan.get('presentation_contract'):
                state['reopened_presentation_observation']=presentation.observe(s)
                state['reopened_presentation']=presentation.evaluate(plan['presentation_contract'],state['reopened_presentation_observation'])
                if not state['reopened_presentation']['ok']:raise RuntimeError('REOPENED_PRESENTATION_FAILED')
            close_owned()
            if not state['reopened']['ok'] or any(w.sha(p)!=h for p,h in hashes.items()):raise RuntimeError('READONLY_REOPEN_FAILED')
            if w.sha(model)!=bindings[plan['source_model']]:raise RuntimeError('CHECKPOINT_MODEL_CHANGED')
            state.update(stage='completed',qualified=True,saved_hashes=hashes,open_documents=[])
            w.atomic(out/'state.json',state)
        state.update(finished_at=w.now(),elapsed_s=time.perf_counter()-start);w.atomic(out/'state.json',state)
        print('ASSOCIATIVE_DRAWING_PLAN_PASSED');return 0
    except BaseException as exc:
        state.update(stage='failed_needs_review',error=type(exc).__name__+': '+str(exc),traceback=traceback.format_exc());w.atomic(out/'state.json',state);raise


if __name__=='__main__':raise SystemExit(main())
