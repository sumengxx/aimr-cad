"""Inspect or append one constant-radius fillet to an intact saved reconstruction."""
import argparse,json,pathlib,shutil,site,sys,time,traceback
from uuid import uuid4
ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'src'),str(ROOT/'tools')]
from core import workflow_runner as w,reconstruction as r,artifacts


def prepare(path,inspection=None):
    path=r.workspace_path(path);plan=w.read(path)
    if set(plan)!={'source_state','item','feature_name','radius_mm'}:raise ValueError('INVALID_FINISH_PLAN')
    if (type(plan['radius_mm']) not in (int,float) or not 0<plan['radius_mm']<=10 or
        plan['feature_name']!='EDGE_R2'):raise ValueError('BOUNDED_R2_FINISH_PLAN_REQUIRED')
    source=r.workspace_path(plan['source_state']);state=w.read(source)
    rows=[row for row in state['items'] if row['id']==plan['item']]
    if len(rows)!=1:raise ValueError('SOURCE_ITEM_NOT_UNIQUE')
    row=rows[0];native=r.workspace_path(row['native'])
    if not row.get('read_only_reopen_verified') or w.sha(native)!=row['sha256']:raise ValueError('SOURCE_NATIVE_CHANGED')
    for measurement in ('observed','reopened'):
        if not row[measurement]['drawing_requirements']['ok']:raise ValueError('SOURCE_DIMENSIONS_NOT_VERIFIED')
    report=r.workspace_path(row['report'])
    if not artifacts.verify_manifest(report.parent/'artifact_manifest.json')['ok']:raise ValueError('SOURCE_ARTIFACT_CHANGED')
    instruction=w.read(report.parent/'instruction.json')
    specpath=r.workspace_path(instruction['requirements_id'][5:]);spec=w.read(specpath)
    bindings={str(p):w.sha(p) for p in [path,source,native,report,report.parent/'artifact_manifest.json',report.parent/'instruction.json',specpath,pathlib.Path(__file__)]}
    for entry in spec['sources']:
        p=r.workspace_path(entry['path']);bindings[str(p)]=w.sha(p)
    frozen=None
    if inspection:
        inspected=r.workspace_path(inspection);frozen=w.read(inspected)
        if (frozen['stage']!='completed_inspection' or frozen['source_sha256']!=row['sha256'] or
                not frozen['inventory']['complete']):raise ValueError('INVALID_FROZEN_INSPECTION')
        bindings[str(inspected)]=w.sha(inspected)
    return plan,source,row,native,instruction,spec,bindings,frozen


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('plan')
    ap.add_argument('--inspection');ap.add_argument('--native-pid',required=True,type=int)
    ap.add_argument('--output',required=True);args=ap.parse_args()
    plan,source,row,native,instruction,spec,bindings,inspection=prepare(args.plan,args.inspection)
    out=w.inside(ROOT/'output/reconstruction',args.output);out.mkdir(parents=True,exist_ok=False)
    frozen=w.sources();started=time.perf_counter()
    state=dict(stage='preflight',started_at=w.now(),native_pid=args.native_pid,source_state=str(source),source_native=str(native),
               source_sha256=row['sha256'],source_digest=w.digest(frozen),bindings=bindings,engineering_accepted=False,mechanical_status='not_run')
    w.atomic(out/'state.json',state)
    pending=ROOT/'output/assembly_reconstruction/native_call_pending.json'
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            require_clear(ROOT)
            if pending.exists():raise RuntimeError('NATIVE_STATE_REQUIRES_REVIEW')
            if any(w.sha(p)!=sha for p,sha in bindings.items()):raise RuntimeError('SOURCE_BINDING_CHANGED')
            site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
            from bridge.sw_session import SWSession,cast
            from bridge.native_target import require_target
            from core import api_functions as api,edge_blend_checks as blend,native_feature_state as health
            session=SWSession.attach_existing(args.native_pid,visible=True)
            if session.app.GetDocuments() or session.app.ActiveDoc is not None:raise RuntimeError('IDLE_SESSION_REQUIRED')
            w.atomic(out/'source_manifest.json',dict(sources=frozen,bindings=bindings))
            for relative in [*frozen,'run_reconstruct.py']:
                p=out/'source'/relative;p.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/relative,p)
            with pending.open('x',encoding='utf-8') as f:json.dump(dict(token=uuid4().hex,pid=args.native_pid,run=str(out),operation='inspect_or_append_edge_fillet'),f)
            working=out/'working_copy.sldprt';shutil.copy2(native,working)
            model=cast(session.app.OpenDoc6(str(working),1,1,'',0,0),'IModelDoc2');session.model=model
            if model is None:raise RuntimeError('NATIVE_OPEN_FAILED')
            session.app.ActivateDoc2(model.GetTitle(),False,0)
            config=str(cast(cast(model.ConfigurationManager,'IConfigurationManager').ActiveConfiguration,'IConfiguration').Name)
            def guard(path=working):return require_target(session.app,session.model,native_pid=args.native_pid,path=path,configuration=config)
            state['target_binding']=guard();baseline=health.snapshot(model)
            if not baseline['healthy']:raise RuntimeError('SOURCE_FEATURE_ERRORS')
            measured=r.observe(model,spec)
            if not measured['drawing_requirements']['ok']:raise RuntimeError('LIVE_SOURCE_DIMENSIONS_FAILED')
            state['baseline_health']=baseline;state['baseline_measurement']=measured
            inventory,edges=blend.inspect(model);state['inventory']=inventory
            if not inventory['complete'] or not edges:raise RuntimeError('COMPLETE_NONEMPTY_SHARP_INVENTORY_REQUIRED')
            w.atomic(out/'state.json',state)
            if inspection:
                targets=[e for e in inspection['inventory']['edges'] if e['status']=='sharp']
                current=[e for e in inventory['edges'] if e['status']=='sharp']
                if sorted(blend.edge_key(e['points_mm']) for e in targets)!=sorted(blend.edge_key(e['points_mm']) for e in current):raise RuntimeError('FROZEN_EDGE_SCOPE_CHANGED')
                guard();api.clear_selection(model)
                for i,edge in enumerate(edges):
                    if not cast(edge,'IEntity').Select4(i>0,None):raise RuntimeError('EDGE_SELECTION_FAILED')
                guard();state['stage']='adding_fillet';w.atomic(out/'state.json',state)
                # One documented, locally established F-7 call; no alternate-API or
                # unchanged retries over potentially changed topology.
                feature=cast(cast(model.FeatureManager,'IFeatureManager').FeatureFillet(2,plan['radius_mm']/1000,0,0,(plan['radius_mm']/1000,)*len(edges),(),()),'IFeature')
                if feature is None:raise RuntimeError('FILLET_RETURNED_NULL')
                guard();feature.Name=plan['feature_name'];api.rebuild(model)
                state['radius_readback_mm']=api.verify_fillet_radius(feature,plan['radius_mm'])
                state['finishing_health']=health.snapshot(model)
                if not state['finishing_health']['healthy']:raise RuntimeError('FINISH_FEATURE_ERRORS')
                if not set(health.identities(baseline)).issubset(set(health.identities(state['finishing_health']))):raise RuntimeError('SOURCE_FEATURE_IDENTITIES_CHANGED')
                coverage=blend.measure(model,dict(feature_name=plan['feature_name'],targets=targets,radius_mm=plan['radius_mm'],tolerance_mm=.01))
                state['coverage']=coverage;state['finished_measurement']=r.observe(model,spec)
                state['all_checks_passed']=coverage['ok'] and state['finished_measurement']['drawing_requirements']['ok']
                destination=out/('finished.sldprt' if state['all_checks_passed'] else 'diagnostic_incomplete.sldprt')
                guard();saved=model.SaveAs4(str(destination),0,1,0,0)
                if isinstance(saved,(tuple,list)):saved=saved[0]
                if not saved or not destination.is_file():raise RuntimeError('NATIVE_SAVE_FAILED')
                guard(destination);digest=w.sha(destination);session.close_current()
                model=cast(session.app.OpenDoc6(str(destination),1,3,'',0,0),'IModelDoc2');session.model=model;guard(destination)
                state['reopened_health']=health.snapshot(model)
                state['reopened_coverage']=blend.measure(model,dict(feature_name=plan['feature_name'],targets=targets,radius_mm=plan['radius_mm'],tolerance_mm=.01))
                state['reopened_measurement']=r.observe(model,spec)
                if (health.identities(state['reopened_health'])!=health.identities(state['finishing_health']) or
                    not state['reopened_health']['healthy'] or state['reopened_coverage']['ok']!=coverage['ok'] or
                    state['reopened_measurement']['drawing_requirements']['ok']!=state['finished_measurement']['drawing_requirements']['ok']):raise RuntimeError('REOPEN_VERDICT_CHANGED')
                import run_reconstruct
                run_reconstruct.preview(model,out/'preview.png');session.close_current()
                if w.sha(destination)!=digest:raise RuntimeError('READONLY_NATIVE_CHANGED')
                state.update(native=str(destination),sha256=digest,read_only_reopen_verified=True,
                             stage='completed' if state['all_checks_passed'] else 'completed_with_rejections',new_part_calls=0,new_features_created=1,scripted_feature_replays=0)
            else:
                session.close_current()
                if w.sha(working)!=row['sha256']:raise RuntimeError('INSPECTION_CHANGED_NATIVE')
                state.update(stage='completed_inspection',new_part_calls=0,new_features_created=0,scripted_feature_replays=0)
            if session.app.GetDocuments() or session.app.ActiveDoc is not None:raise RuntimeError('OWNED_DOCUMENTS_REMAIN')
            if w.sources()!=frozen or any(w.sha(p)!=sha for p,sha in bindings.items()):raise RuntimeError('SOURCE_BINDING_CHANGED')
            state.update(finished_at=w.now(),elapsed_native_pipeline_s=time.perf_counter()-started,open_documents=[],source_unchanged=True)
            w.atomic(out/'state.json',state);pending.rename(out/'native_operation_completed.json')
            print(json.dumps(dict(stage=state['stage'],sharp_edges=len(edges),all_checks_passed=state.get('all_checks_passed')),ensure_ascii=False))
            return 0 if state.get('all_checks_passed',True) else 2
    except BaseException as exc:
        state.update(stage='error',error=str(exc),traceback=traceback.format_exc(),finished_at=w.now())
        w.atomic(out/'state.json',state);print(str(exc),flush=True);return 1


if __name__=='__main__':raise SystemExit(main())
