"""Guarded saved-part depth rejection and automatic inverse rollback proof."""
import argparse
from pathlib import Path
import shutil
import site
import sys
import time
import traceback
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'src'),str(ROOT/'tools')]
from core import workflow_runner as w, reconstruction as r, drawing_audit
from edit_reconstruction_cut_depth import prepare


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('plan');ap.add_argument('--check-only',action='store_true')
    ap.add_argument('--native-pid',type=int);ap.add_argument('--output',required=True)
    args=ap.parse_args()
    plan,source,row,native,instruction,spec,bindings=prepare(args.plan)
    if len(plan['steps'])!=2 or plan['steps'][0]['before_mm']!=plan['steps'][1]['depth_mm']:
        raise ValueError('ONE_ATTEMPT_WITH_ORIGINAL_RESTORE_REQUIRED')
    contract_path=r.workspace_path(plan['drawing_audit_file']);contract=w.read(contract_path)
    if not drawing_audit.preflight(contract,instruction,spec)['ready']:raise ValueError('DRAWING_AUDIT_NOT_READY')
    bindings[str(contract_path)]=w.sha(contract_path);bindings[str(Path(__file__))]=w.sha(Path(__file__))
    out=w.inside(ROOT/'output/reconstruction',args.output)
    if out.exists():raise ValueError('FRESH_OUTPUT_REQUIRED')
    if args.check_only:
        print('Source/target/depth rejection plan/audit bound; no CAD access.');return 0
    if not args.native_pid:raise ValueError('EXPLICIT_NATIVE_PID_REQUIRED')
    out.mkdir(parents=True);frozen=w.sources();start=time.perf_counter()
    state=dict(stage='preflight',started_at=w.now(),native_pid=args.native_pid,source_state=str(source),
        source_native=str(native),source_sha256=w.sha(native),source_digest=w.digest(frozen),bindings=bindings,
        observations=[],engineering_accepted=False,mechanical_status='not_run')
    w.atomic(out/'state.json',state)
    pending=ROOT/'output/assembly_reconstruction/native_call_pending.json'
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            require_clear(ROOT)
            if pending.exists():raise RuntimeError('NATIVE_STATE_REQUIRES_REVIEW')
            if any(w.sha(p)!=sha for p,sha in bindings.items()):raise RuntimeError('EDIT_INPUT_CHANGED')
            site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
            from bridge.sw_session import SWSession,cast
            from core import native_feature_state as health,native_cut_transaction as transaction
            session=SWSession.attach_existing(args.native_pid,visible=True)
            if session.app.GetDocuments() or session.app.ActiveDoc is not None:raise RuntimeError('IDLE_SESSION_REQUIRED')
            w.atomic(out/'source_manifest.json',dict(sources=frozen,input_bindings=bindings))
            for relative in [*frozen,'tools/verify_native_cut_rollback.py','tools/edit_reconstruction_cut_depth.py','run_reconstruct.py']:
                copied=out/'source'/relative;copied.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(ROOT/relative,copied)
            with pending.open('x',encoding='utf-8') as f:
                import json
                json.dump(dict(token=uuid4().hex,pid=args.native_pid,run=str(out),operation='cut_depth_inverse_rollback'),f)
            checkpoint=out/'checkpoint.sldprt';working=out/'working_copy.sldprt'
            shutil.copy2(native,checkpoint);shutil.copy2(native,working)
            model=cast(session.app.OpenDoc6(str(working),1,1,'',0,0),'IModelDoc2');session.model=model
            if model is None or Path(model.GetPathName()).resolve()!=working:raise RuntimeError('WRONG_EDIT_DOCUMENT')
            session.app.ActivateDoc2(model.GetTitle(),False,0)
            from bridge.native_target import require_target
            manager=cast(model.ConfigurationManager,'IConfigurationManager')
            configuration=str(cast(manager.ActiveConfiguration,'IConfiguration').Name)
            def guard(path=working):
                return require_target(session.app,session.model,native_pid=args.native_pid,
                                      path=path,configuration=configuration)
            state['target_binding']=guard()
            controls=[]
            for label,pid,path,config,expected in [
                ('wrong_pid',args.native_pid+1,working,configuration,'TARGET_NATIVE_PID_CHANGED'),
                ('wrong_path',args.native_pid,out/'not_the_target.sldprt',configuration,'TARGET_DOCUMENT_PATH_CHANGED'),
                ('wrong_configuration',args.native_pid,working,configuration+'_INVALID_GUARD_PROBE','TARGET_CONFIGURATION_CHANGED')]:
                try:
                    require_target(session.app,session.model,native_pid=pid,path=path,configuration=config)
                except RuntimeError as exc:
                    if str(exc)!=expected:raise
                    controls.append(dict(case=label,rejected=True,reason=str(exc),mutating_calls=0))
                else:
                    raise RuntimeError('TARGET_GUARD_CONTROL_DID_NOT_REJECT: '+label)
            state['target_guard_controls']=controls
            target=cast(cast(model,'IPartDoc').FeatureByName(plan['feature']),'IFeature')
            native_id=int(target.GetID());old_name=str(target.Name)
            guard()
            target.Name=old_name+'_ID_PROBE'
            renamed=health.by_id(model,native_id)
            if str(renamed.Name)!=old_name+'_ID_PROBE':raise RuntimeError('RENAME_ID_LOOKUP_FAILED')
            guard()
            renamed.Name=old_name
            state['identity_probe']=dict(native_id=native_id,renamed_lookup_verified=True,name_restored=True)
            def verify():
                measured=r.observe(session.model,spec,audit=contract,instruction=instruction)
                failed=[c['id'] for c in measured['drawing_requirements']['checks'] if c['critical'] and c['status']!='passed']
                result=dict(ok=r.verdict(dict(accepted=True),measured)=='nominal_geometry_passed',
                            failed_checks=failed,measured=measured)
                state['observations'].append(result);w.atomic(out/'state.json',state)
                return result
            state['stage']='attempting';w.atomic(out/'state.json',state)
            first=plan['steps'][0]
            result=transaction.attempt(model,native_id,first['before_mm'],first['depth_mm'],verify,guard=guard)
            state['transaction']=result;w.atomic(out/'state.json',state)
            if result['status']!='rolled_back':raise RuntimeError('EXPECTED_REJECTION_NOT_OBSERVED')
            if set(result['attempted_verification']['failed_checks'])!=set(first['expected_failed_checks']):
                raise RuntimeError('UNEXPECTED_REJECTION_CHECKS')
            restored=out/'restored.sldprt'
            guard()
            saved=model.SaveAs4(str(restored),0,1,0,0)
            if isinstance(saved,(tuple,list)):saved=saved[0]
            if not saved or not restored.is_file():raise RuntimeError('RESTORED_SAVE_FAILED')
            guard(restored)
            digest=w.sha(restored);session.close_current()
            model=cast(session.app.OpenDoc6(str(restored),1,3,'',0,0),'IModelDoc2');session.model=model
            if model is None or Path(model.GetPathName()).resolve()!=restored:raise RuntimeError('RESTORED_REOPEN_FAILED')
            state['reopened_target_binding']=guard(restored)
            reopened_health=health.snapshot(model);state['reopened_health']=reopened_health
            if not reopened_health['healthy'] or health.identities(reopened_health)!=health.identities(result['baseline']):
                raise RuntimeError('REOPEN_FEATURE_IDENTITIES_OR_ERRORS_CHANGED')
            state['reopened_verification']=verify()
            if not state['reopened_verification']['ok']:raise RuntimeError('RESTORED_REOPEN_DRAWING_FAILED')
            import run_reconstruct
            run_reconstruct.preview(model,out/'preview.png');session.close_current()
            if session.app.GetDocuments() or session.app.ActiveDoc is not None:raise RuntimeError('OWNED_DOCUMENTS_REMAIN')
            if w.sha(restored)!=digest or w.sha(checkpoint)!=state['source_sha256']:raise RuntimeError('NATIVE_BINDING_CHANGED')
            if w.sources()!=frozen or any(w.sha(p)!=sha for p,sha in bindings.items()):raise RuntimeError('SOURCE_BINDING_CHANGED')
            state.update(stage='completed',finished_at=w.now(),native=str(restored),sha256=digest,
                elapsed_native_pipeline_s=time.perf_counter()-start,open_documents=[],native_rebuild_requests=2,
                new_part_calls=0,new_features_created=0,scripted_feature_replays=0,source_unchanged=True,
                read_only_reopen_verified=True,genuine_error_repairs=0,
                scope='Controlled existing blind-cut edit and inverse rollback on completed verification rejection')
            w.atomic(out/'state.json',state);pending.rename(out/'native_operation_completed.json')
            print('Known rejection rolled back on same native feature; health/drawing/reopen passed; source unchanged.')
            return 0
    except BaseException as exc:
        state.update(stage='error',error=str(exc),traceback=traceback.format_exc(),finished_at=w.now())
        w.atomic(out/'state.json',state);print(str(exc),flush=True);return 1


if __name__=='__main__':raise SystemExit(main())
