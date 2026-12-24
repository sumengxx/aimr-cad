"""Append source-declared fillets/chamfers to an intact qualified saved part."""
import argparse,shutil,site,sys,time,traceback
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'src')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w,native_session_guard,native_feature_state as health
from core import api_functions as api,reconstruction as r,bound_edge_finishes as finish


def main():
    ap=argparse.ArgumentParser();ap.add_argument('plan');ap.add_argument('--native-pid',required=True,type=int)
    ap.add_argument('--output',required=True);args=ap.parse_args()
    plan_path=w.inside(ROOT,ROOT/args.plan);plan=w.read(plan_path)
    bindings={str(plan_path):w.sha(plan_path),**plan['input_bindings']}
    if any(w.sha(p)!=h for p,h in bindings.items()):raise ValueError('BOUND_INPUT_CHANGED')
    source=Path(plan['source_model']);proof=w.read(plan['source_state'])
    requalify=plan.get('requalify_known_post_geometry',False)
    if requalify:
        if (plan['groups'] or proof.get('stage')!='rejected_known_state_closed' or
                proof.get('rejection')!='POST_FINISH_GEOMETRY_FAILED' or
                not proof.get('identities_retained') or not proof.get('after_health',{}).get('healthy') or
                not proof.get('authoring',{}).get('all_fully_defined') or not proof.get('groups') or
                not all(g.get('ok') for g in proof['groups']) or
                source.resolve()!=Path(plan['source_state']).parent.resolve()/'rejected_diagnostic.sldprt'):
            raise ValueError('VERIFIED_KNOWN_POST_GEOMETRY_REJECTION_REQUIRED')
    elif not proof.get('qualified'):raise ValueError('QUALIFIED_SOURCE_REQUIRED')
    if not (0 if requalify else 1)<=len(plan['groups'])<=16:raise ValueError('BOUNDED_FINISH_GROUPS_REQUIRED')
    for group in plan['groups']:
        if group['op'] not in ('fillet','chamfer') or not group.get('source_view'):raise ValueError('SOURCE_DECLARED_FINISH_REQUIRED')
        if 'face_points_mm' in group:
            if (not isinstance(group['face_points_mm'],list) or not 1<=len(group['face_points_mm'])<=8 or
                    group.get('surface_kind')!='cylinder' or type(group.get('surface_radius_mm')) not in (int,float) or
                    not 0<group['surface_radius_mm']<=1000):raise ValueError('BOUNDED_SOURCE_CYLINDER_FACES_REQUIRED')
        elif 'face_point_mm' in group:
            if type(group.get('expected_edges')) is not int or not 1<=group['expected_edges']<=128:
                raise ValueError('BOUNDED_SOURCE_FACE_EDGE_COUNT_REQUIRED')
        else:finish.blend.validate_targets(group['targets'])
        if not 0<float(group['size_mm'])<=10:raise ValueError('BOUNDED_FINISH_SIZE_REQUIRED')
    out=w.inside(ROOT/'output',ROOT/args.output);out.mkdir(parents=True,exist_ok=False)
    native=out/'model.sldprt';shutil.copyfile(source,native)
    state=dict(stage='preflight',started_at=w.now(),source_model=str(source),source_sha256=w.sha(source),
        input_bindings=bindings,groups=[],qualified=False,solver_calls=0,replacement_part_builds=0)
    w.atomic(out/'state.json',state);start=time.perf_counter()
    try:
        with native_session_guard.session(args.native_pid,visible=True,inputs=list(bindings),instruction=plan) as (base,receipt):
            from bridge.sw_session import cast
            state['session_receipt']=str(receipt)
            for relative in native_session_guard.source_bindings(ROOT):
                p=out/'source'/relative;p.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/relative,p)
            model=cast(base.app.OpenDoc6(str(native),1,1,'',0,0),'IModelDoc2')
            if model is None or Path(model.GetPathName()).resolve()!=native:raise RuntimeError('BOUND_MODEL_OPEN_FAILED')
            before=health.snapshot(model);state['before_health']=before
            if requalify:
                if health.identities(before)!=health.identities(proof['after_health']):raise RuntimeError('REJECTED_DIAGNOSTIC_IDENTITIES_CHANGED')
                state['requalified_groups']=[]
                for g in proof['groups']:
                    if g['op']=='chamfer':
                        health.by_id(model,g['native_id'])
                        state['requalified_groups'].append(dict(id=g['id'],scope='Bound independent post-requirement chamfer sections'))
                        continue
                    if g['op']!='fillet':raise RuntimeError('REQUALIFY_FILLET_COVERAGE_REQUIRED')
                    feature=health.by_id(model,g['native_id'])
                    coverage=finish.fillet_coverage(feature,g['targets'],g['coverage']['radius_mm'])
                    state['requalified_groups'].append(dict(id=g['id'],coverage=coverage))
                    if not coverage['ok']:raise RuntimeError('REQUALIFIED_COVERAGE_FAILED')
            state['baseline_geometry']=r.observe(model,w.read(plan['baseline_requirements']))
            if not before['healthy'] or not state['baseline_geometry']['drawing_requirements']['ok']:
                raise finish.FinishRefused('BASELINE_NOT_QUALIFIED')
            try:
                for group in plan['groups']:
                    state['active_group']=group['id'];state['stage']='finishing';w.atomic(out/'state.json',state)
                    bodies=cast(model,'IPartDoc').GetBodies2(0,False)
                    if len(bodies)!=1:raise finish.FinishRefused('ONE_SOLID_REQUIRED')
                    targets=(finish.source_surface_targets(model,group) if 'face_points_mm' in group else
                             finish.face_targets(model,group['face_point_mm'],group['expected_edges']) if 'face_point_mm' in group else group['targets'])
                    edges=finish.match_targets(list(cast(bodies[0],'IBody2').GetEdges() or ()),targets)
                    api.clear_selection(model)
                    for i,edge in enumerate(edges):
                        if not cast(edge,'IEntity').Select4(i>0,None):raise finish.FinishRefused('EDGE_SELECTION_FAILED')
                    if group['op']=='fillet':
                        radius=group['size_mm']/1000
                        feature=cast(cast(model.FeatureManager,'IFeatureManager').FeatureFillet(2,radius,0,0,(radius,)*len(edges),(),()),'IFeature')
                    else:feature=api.chamfer_edges(model,edges,group['size_mm'],group.get('angle_deg',45))
                    if feature is None:raise finish.FinishRefused('FINISH_RETURNED_NULL')
                    api.set_feature_name(feature,group['id']);api.rebuild(model)
                    row=dict(id=group['id'],op=group['op'],source_view=group['source_view'],targets=targets,native_id=int(feature.GetID()))
                    if group['op']=='fillet':row['coverage']=finish.fillet_coverage(feature,targets,group['size_mm'])
                    row['health']=health.snapshot(model)
                    row['ok']=row['health']['healthy'] and row.get('coverage',{}).get('ok',group['op']=='chamfer')
                    state['groups'].append(row);w.atomic(out/'state.json',state)
                    if not row['ok']:raise finish.FinishRefused('FINISH_HEALTH_OR_COVERAGE_FAILED')
                state['after_health']=health.snapshot(model)
                final_bodies=cast(model,'IPartDoc').GetBodies2(0,False)
                state['body_fault_count']=int(cast(cast(final_bodies[0],'IBody2').Check3,'IFaultEntity').Count) if len(final_bodies)==1 else None
                state['identities_retained']=set(health.identities(before))<=set(health.identities(state['after_health']))
                state['authoring']=health.sketch_constraints(model)
                state['geometry']=r.observe(model,w.read(plan['post_requirements']))
                qualified=(state['identities_retained'] and state['body_fault_count']==0 and state['authoring']['all_fully_defined'] and state['geometry']['drawing_requirements']['ok'])
                if not qualified:raise finish.FinishRefused('POST_FINISH_GEOMETRY_FAILED')
                if plan.get('hide_reference_geometry',False):
                    state['display_toggles']={}
                    for flag in (4,5,6,7,196):
                        model.SetUserPreferenceToggle(flag,False)
                        state['display_toggles'][str(flag)]=bool(model.GetUserPreferenceToggle(flag))
                    if any(state['display_toggles'].values()):raise RuntimeError('REFERENCE_GEOMETRY_DISPLAY_NOT_HIDDEN')
                    api.clear_selection(model)
                saved=model.SaveAs4(str(native),0,1,0,0)
                if not bool(saved[0] if isinstance(saved,(tuple,list)) else saved):raise RuntimeError('SAVE_FAILED')
                base.app.CloseDoc(model.GetTitle());digest=w.sha(native)
                model=cast(base.app.OpenDoc6(str(native),1,3,'',0,0),'IModelDoc2')
                state['reopened_health']=health.snapshot(model)
                state['reopened_geometry']=r.observe(model,w.read(plan['post_requirements']))
                base.app.CloseDoc(model.GetTitle())
                if not state['reopened_health']['healthy'] or not state['reopened_geometry']['drawing_requirements']['ok'] or w.sha(native)!=digest:
                    raise RuntimeError('SAVED_REOPEN_FAILED')
                state.update(qualified=True,saved_sha256=digest,stage='completed',read_only_reopen_verified=True)
            except finish.FinishRefused as exc:
                state['rejection']=str(exc);state['rejected_health']=health.snapshot(model)
                diagnostic=out/'rejected_diagnostic.sldprt'
                saved=model.SaveAs4(str(diagnostic),0,1,0,0)
                if not bool(saved[0] if isinstance(saved,(tuple,list)) else saved):raise RuntimeError('DIAGNOSTIC_SAVE_FAILED')
                state.update(diagnostic_native=str(diagnostic),diagnostic_sha256=w.sha(diagnostic))
                base.app.CloseDoc(model.GetTitle());state['stage']='rejected_known_state_closed'
            if any(w.sha(p)!=h for p,h in bindings.items()):raise RuntimeError('BOUND_INPUT_CHANGED')
            state.update(finished_at=w.now(),elapsed_s=time.perf_counter()-start,documents_empty=True)
            w.atomic(out/'state.json',state)
        print('BOUND_EDGE_FINISH_PASSED' if state['qualified'] else 'BOUND_EDGE_FINISH_REJECTED')
        return 0 if state['qualified'] else 2
    except BaseException as exc:
        state.update(stage='failed_needs_review',error=type(exc).__name__+': '+str(exc),traceback=traceback.format_exc())
        w.atomic(out/'state.json',state);raise


if __name__=='__main__':raise SystemExit(main())
