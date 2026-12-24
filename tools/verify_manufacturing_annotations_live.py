"""One copied, previously verified plate drawing; guarded nominal annotation checks."""
import argparse
import json
from pathlib import Path
import shutil
import site
import sys
import time
import traceback

ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT),str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import native_session_guard,workflow_runner as w
from drawing import coverage,manufacturing_annotations as annotations


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--native-pid',required=True,type=int)
    ap.add_argument('--output',required=True);args=ap.parse_args()
    contract_path=ROOT/'requirements/manufacturing_plate_annotations_20261105.json'
    contract=w.read(contract_path);annotations.validate(contract)
    checkpoint=ROOT/'output/drawing_association/20261030/native_1/state.json'
    prior=w.read(checkpoint)['items'][0]
    if prior['id']!='plate' or prior['stage']!='completed':raise RuntimeError('VERIFIED_PLATE_CHECKPOINT_REQUIRED')
    bindings={str(contract_path):w.sha(contract_path),str(checkpoint):w.sha(checkpoint),
              **contract['source_bindings'],**prior['files_sha256']}
    if any(w.sha(p)!=h for p,h in bindings.items()):raise RuntimeError('INPUT_HASH_CHANGED')
    out=w.inside(ROOT/'output',ROOT/args.output);out.mkdir(parents=True,exist_ok=False)
    model=out/'drawing_model.sldprt';drawing=out/'engineering.slddrw'
    source_model=next(Path(p) for p in prior['files_sha256'] if Path(p).suffix.lower()=='.sldprt')
    source_drawing=next(Path(p) for p in prior['files_sha256'] if Path(p).suffix.lower()=='.slddrw')
    shutil.copyfile(source_model,model);shutil.copyfile(source_drawing,drawing)
    state=dict(stage='preflight',started_at=w.now(),native_pid=args.native_pid,input_bindings=bindings,
               engineering_accepted=False,manufacturing_accepted=False,solver_calls=0,motion_calls=0,
               scope='One known nominal plate annotation fixture, not a manufacturing drawing approval')
    timer=time.perf_counter();w.atomic(out/'state.json',state)
    try:
        with native_session_guard.session(args.native_pid,visible=True,inputs=list(bindings),instruction=contract) as (base,receipt):
            from bridge.sw_session import cast
            from core import api_functions as api,native_feature_state as health
            from drawing.session import DrawingSession
            from run_reconstruct import preview
            state['session_receipt']=str(receipt)
            w.atomic(out/'source_manifest.json',w.read(receipt))
            for rel in ['src/drawing/manufacturing_annotations.py','tests/test_manufacturing_annotations.py',
                        'tools/verify_manufacturing_annotations_live.py','requirements/manufacturing_plate_annotations_20261105.json']:
                dest=out/'source'/rel;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/rel,dest)
            if not base.app.ReplaceReferencedDocument(str(drawing),str(source_model),str(model)):
                raise RuntimeError('COPIED_DRAWING_REBIND_FAILED')

            def open_pair(readonly=False):
                s=DrawingSession(base_session=base)
                s.part=cast(base.app.OpenDoc6(str(model),1,3 if readonly else 1,'',0,0),'IModelDoc2')
                s.model=cast(base.app.OpenDoc6(str(drawing),3,3 if readonly else 1,'',0,0),'IModelDoc2')
                if s.part is None or s.model is None:raise RuntimeError('COPIED_PAIR_OPEN_FAILED')
                s.drawing=cast(s.model,'IDrawingDoc');s.activate_drawing();return s

            def close_owned():
                docs=[cast(d,'IModelDoc2') for d in base.app.GetDocuments() or ()]
                if any(Path(d.GetPathName()).resolve() not in {model.resolve(),drawing.resolve()} for d in docs):
                    raise RuntimeError('FOREIGN_DOCUMENT_APPEARED')
                titles=[d.GetTitle() for d in docs]
                for title in titles:base.app.CloseDoc(title)
                if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('OWNED_DOCUMENTS_REMAIN')

            s=open_pair()
            state['pre_annotation_coverage']=coverage.evaluate(contract['dimension_coverage'],coverage.observe(s),model)
            if not state['pre_annotation_coverage']['ok']:raise RuntimeError('EXISTING_DIMENSION_COVERAGE_FAILED')
            annotations.apply_hole_annotation(s,contract)

            def snapshot(label,thickness=None):
                observed=annotations.observe(s);result=annotations.evaluate(contract,observed,model,thickness_mm=thickness)
                state[label]=dict(observation=observed,result=result);w.atomic(out/'state.json',state);return result

            baseline=snapshot('baseline')
            if not baseline['ok']:
                close_owned();state.update(stage='completed_with_rejections',qualified=False,open_documents=[])
            else:
                if not s.save(drawing)[0]:raise RuntimeError('ANNOTATED_DRAWING_SAVE_FAILED')
                preview(s.model,out/'drawing.png')
                hashes={str(p):w.sha(p) for p in (model,drawing)}
                display=next(d for d,row in annotations.display_dimensions(s) if row['name']==contract['hole_group']['dimension'])
                prefix=str(display.GetText(1))
                display.SetText(1,'3X '+prefix.removeprefix('4X '));s.model.GraphicsRedraw2()
                snapshot('wrong_quantity')
                display.SetText(1,prefix)
                display.SetOverride(True,.0099);s.model.GraphicsRedraw2()
                snapshot('overridden_value');state['overridden_value']['actual_override_mm']=float(display.GetOverrideValue())*1000
                display.SetOverride(False,0.)
                display.ShowDimensionValue=False;s.model.GraphicsRedraw2();snapshot('hidden_value')
                display.ShowDimensionValue=True
                # The new callout must survive a real change in the referenced plate thickness.
                before=health.snapshot(s.part);before_volume=api.volume_m3(s.part)
                feature=cast(cast(s.part,'IPartDoc').FeatureByName('BASE'),'IFeature')
                feature_id=int(feature.GetID());definition=cast(feature.GetDefinition(),'IExtrudeFeatureData2')
                if abs(float(definition.GetDepth(True))-.008)>1e-9:raise RuntimeError('SOURCE_DEPTH_MISMATCH')
                definition.SetDepth(True,.010)
                if not feature.ModifyDefinition(definition,s.part,None):raise RuntimeError('CHANGE_NOT_CONFIRMED')
                api.rebuild(s.part);s.activate_drawing();api.rebuild(s.model);snapshot('changed',10)
                definition=cast(feature.GetDefinition(),'IExtrudeFeatureData2');definition.SetDepth(True,.008)
                if not feature.ModifyDefinition(definition,s.part,None):raise RuntimeError('RESTORE_NOT_CONFIRMED')
                api.rebuild(s.part);s.activate_drawing();api.rebuild(s.model);snapshot('restored')
                after=health.snapshot(s.part)
                if (not before['healthy'] or not after['healthy'] or health.identities(before)!=health.identities(after)
                        or int(feature.GetID())!=feature_id or before_volume is None
                        or abs(api.volume_m3(s.part)-before_volume)>1e-12):
                    raise RuntimeError('RESTORED_FEATURE_IDENTITY_HEALTH_OR_VOLUME_MISMATCH')
                state['feature_identity_preserved']=True;state['health_before']=before;state['health_restored']=after
                close_owned()
                if any(w.sha(p)!=h for p,h in hashes.items()):raise RuntimeError('UNSAVED_CONTROLS_CHANGED_FILES')
                s=open_pair(True);snapshot('reopened');close_owned()
                if any(w.sha(p)!=h for p,h in hashes.items()):raise RuntimeError('READONLY_REOPEN_CHANGED_FILES')
                qualified=(all(state[k]['result']['ok'] for k in ('baseline','changed','restored','reopened'))
                    and 'HOLE_QUANTITY_PREFIX_MISMATCH' in state['wrong_quantity']['result']['issues']
                    and 'DIMENSION_VALUE_OVERRIDDEN_OR_UNVERIFIED' in state['overridden_value']['result']['issues']
                    and 'DIMENSION_VALUE_HIDDEN_OR_UNVERIFIED' in state['hidden_value']['result']['issues'])
                state.update(stage='completed' if qualified else 'completed_with_rejections',qualified=qualified,
                             saved_hashes=hashes,open_documents=[],originals_unchanged=True)
            w.atomic(out/'state.json',state)
        state.update(finished_at=w.now(),elapsed_s=time.perf_counter()-timer)
        w.atomic(out/'state.json',state)
        print('Nominal annotation qualified='+str(state['qualified']));return 0 if state['qualified'] else 2
    except BaseException as exc:
        state.update(stage='failed_needs_review',error=type(exc).__name__+': '+str(exc),traceback=traceback.format_exc())
        w.atomic(out/'state.json',state);raise


if __name__=='__main__':raise SystemExit(main())
