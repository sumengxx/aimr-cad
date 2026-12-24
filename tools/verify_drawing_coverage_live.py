"""Shared copied-pair drawing coverage and change/restore/save/reopen checks."""
import argparse
from pathlib import Path
import shutil
import site
import sys
import time
import traceback

ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import native_session_guard,workflow_runner as w
from drawing import coverage


def main():
    ap=argparse.ArgumentParser();ap.add_argument('plan');ap.add_argument('--native-pid',required=True,type=int)
    ap.add_argument('--output',required=True);args=ap.parse_args()
    plan_path=w.inside(ROOT,ROOT/args.plan);plan=w.read(plan_path)
    if plan['version']!=1 or plan['assessment']!='known_reference_drawing_coverage' or len(plan['items'])!=2:
        raise ValueError('EXPLICIT_TWO_FAMILY_PLAN_REQUIRED')
    for item in plan['items']:coverage.validate(item['contract'])
    if any(w.sha(path)!=sha for path,sha in plan['input_bindings'].items()):raise ValueError('INPUT_CHANGED')
    out=w.inside(ROOT/'output',ROOT/args.output);out.mkdir(parents=True,exist_ok=False)
    state=dict(stage='preflight',started_at=w.now(),assessment=plan['assessment'],items=[],solver_calls=0,
               engineering_accepted=False,manufacturing_accepted=False)
    w.atomic(out/'state.json',state);timer=time.perf_counter()
    try:
        with native_session_guard.session(args.native_pid,inputs=[plan_path,*plan['input_bindings']],instruction=plan) as (base,receipt):
            from bridge.sw_session import cast
            from core import api_functions as api,native_feature_state as health
            from drawing.session import DrawingSession
            state['session_receipt']=str(receipt)

            def open_pair(model_path,drawing_path,readonly=False):
                s=DrawingSession(base_session=base)
                s.part=cast(base.app.OpenDoc6(str(model_path),1,3 if readonly else 1,'',0,0),'IModelDoc2')
                if s.part is None:raise RuntimeError('COPIED_MODEL_OPEN_FAILED')
                s._owned.append(s.part)
                raw=base.app.OpenDoc6(str(drawing_path),3,3 if readonly else 1,'',0,0)
                s.model=cast(raw,'IModelDoc2');s.drawing=cast(raw,'IDrawingDoc')
                if s.model is None:raise RuntimeError('COPIED_DRAWING_OPEN_FAILED')
                s._owned.append(s.model);s.activate_drawing()
                return s

            for item in plan['items']:
                case=out/item['id'];case.mkdir();model=case/'drawing_model.sldprt';drawing=case/'engineering.slddrw'
                shutil.copyfile(item['source_model'],model);shutil.copyfile(item['source_drawing'],drawing)
                row=dict(id=item['id'],contract=item['contract'],stage='rebind_copied_pair')
                state['items'].append(row);state['stage']=item['id'];w.atomic(out/'state.json',state)
                if not base.app.ReplaceReferencedDocument(str(drawing),item['source_model'],str(model)):
                    raise RuntimeError('COPIED_DRAWING_REFERENCE_REBIND_FAILED')
                s=open_pair(model,drawing);part=s.part
                baseline=coverage.observe(s);row['baseline_observation']=baseline
                row['baseline']=coverage.evaluate(item['contract'],baseline,model)
                if not row['baseline']['ok']:
                    row['stage']='baseline_coverage_rejected';s.close();continue
                before=health.snapshot(part);before_volume=api.volume_m3(part)
                if not before['healthy'] or before_volume is None:raise RuntimeError('HEALTHY_SOURCE_COPY_REQUIRED')
                feature=cast(cast(part,'IPartDoc').FeatureByName(item['feature']),'IFeature')
                if feature is None:raise RuntimeError('CONTROL_FEATURE_MISSING')
                feature_id=int(feature.GetID());definition=cast(feature.GetDefinition(),'IExtrudeFeatureData2')
                if abs(float(definition.GetDepth(True))*1000-item['depth_before_mm'])>1e-6:
                    raise RuntimeError('CONTROL_DEPTH_BEFORE_MISMATCH')
                row['stage']='changing_copy';w.atomic(out/'state.json',state)
                definition.SetDepth(True,item['depth_changed_mm']/1000)
                if not feature.ModifyDefinition(definition,part,None):raise RuntimeError('CONTROL_CHANGE_NOT_CONFIRMED')
                api.rebuild(part);s.activate_drawing();api.rebuild(s.model)
                changed=coverage.observe(s);row['changed_observation']=changed
                row['changed']=coverage.evaluate(item['contract'],changed,model,overrides=item['changed_expected_mm'])
                # Completed observations may reject; only then perform this bounded inverse.
                definition=cast(feature.GetDefinition(),'IExtrudeFeatureData2')
                definition.SetDepth(True,item['depth_before_mm']/1000)
                if not feature.ModifyDefinition(definition,part,None):raise RuntimeError('CONTROL_RESTORE_NOT_CONFIRMED')
                api.rebuild(part);s.activate_drawing();api.rebuild(s.model)
                restored=coverage.observe(s);row['restored_observation']=restored
                row['restored']=coverage.evaluate(item['contract'],restored,model)
                restored_health=health.snapshot(part);after_volume=api.volume_m3(part)
                if (health.identities(before)!=health.identities(restored_health) or not restored_health['healthy']
                        or int(feature.GetID())!=feature_id or after_volume is None
                        or abs(after_volume-before_volume)>1e-12):
                    raise RuntimeError('RESTORED_COPY_IDENTITY_HEALTH_OR_VOLUME_MISMATCH')
                base.model=part
                if not base.save_as(model) or not s.save(drawing)[0]:raise RuntimeError('COPIED_PAIR_SAVE_FAILED')
                s.close();base.model=None
                hashes={str(path):w.sha(path) for path in (model,drawing)}
                row['stage']='read_only_reopen';w.atomic(out/'state.json',state)
                reopened=open_pair(model,drawing,True)
                observed=coverage.observe(reopened);row['reopen_observation']=observed
                row['reopen']=coverage.evaluate(item['contract'],observed,model)
                reopened.close()
                if any(w.sha(path)!=sha for path,sha in hashes.items()):raise RuntimeError('READ_ONLY_REOPEN_CHANGED_COPY')
                row.update(stage='completed' if all(row[k]['ok'] for k in ('baseline','changed','restored','reopen')) else 'coverage_rejected',
                    files_sha256=hashes,originals_unchanged=True,feature_identity_preserved=True)
                w.atomic(out/'state.json',state)
            passed=all(row['stage']=='completed' for row in state['items'])
            state.update(stage='completed' if passed else 'completed_with_rejections',ended_at=w.now(),
                         elapsed_seconds=time.perf_counter()-timer)
            w.atomic(out/'state.json',state)
        print(f"{state['stage']}; cases={len(state['items'])}; solver calls=0; {state['elapsed_seconds']:.3f}s")
        return 0 if passed else 2
    except BaseException as exc:
        state.update(stage='failed_needs_review',error=type(exc).__name__+': '+str(exc),traceback=traceback.format_exc())
        w.atomic(out/'state.json',state);raise


if __name__=='__main__':raise SystemExit(main())
