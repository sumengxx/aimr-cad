"""Serial, source-bound cover reconstruction in an explicitly selected idle CAD process."""
import argparse
import json
import math
from pathlib import Path
import site
import sys
import traceback
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w
from parts import pump_cover,pump_cover_main as cover


def observe(model):
    from bridge.sw_session import cast
    from core import api_functions as api,validator,section_checks,thread_checks
    dims,box=api.read_part_box_m(model);spheres=[]
    for body in cast(model,'IPartDoc').GetBodies2(0,False) or ():
        for raw in cast(body,'IBody2').GetFaces() or ():
            surf=cast(cast(raw,'IFace2').GetSurface(),'ISurface')
            if surf.IsSphere():
                data=list(surf.SphereParams)
                spheres.append(dict(center_mm=[v*1000 for v in data[:3]],radius_mm=data[3]*1000))
    observer=lambda o,d:section_checks.trace(model,o,d)
    thread_scan=thread_checks.scan(model)
    return dict(bodies=api.body_count(model),dims_mm=[v*1000 for v in dims],box_m=list(box),
                volume_mm3=api.volume_m3(model)*1e9,surfaces=validator.scan_surfaces(model),spheres=spheres,
                sections=section_checks.evaluate_group(cover.section_requirements(),observer),
                finishing=section_checks.evaluate_group(cover.finishing_requirements(),observer),
                threads=thread_scan,thread_review=thread_checks.evaluate(cover.expected_threads(),thread_scan))


def fillet_targets(model,group):
    from bridge.sw_session import cast
    from core import api_functions as api,builder
    if group=='outer_feet':
        # Solve the corners where the outer rim meets a boss foot in one feature.
        # Serial R2 features otherwise change each other's terminal topology.
        return fillet_targets(model,'outer')+fillet_targets(model,'feet')
    if group=='rear':
        edge=api.find_circular_edge_at(model,[0,-24,5],axis='y',radius_mm=10,tol_mm=.001)
        return [edge] if edge is not None else []
    items=api.find_edges_at_z(model,3)
    if group=='outer':
        # Under a pad the same perimeter is a concave bottom edge, not the
        # plate's exposed top rim. Mixing both senses makes R2 unsolvable.
        selected=[]
        for edge in builder._edges_on_profile_at_z(items,pump_cover.base_profile()):
            for raw in edge.GetTwoAdjacentFaces2() or ():
                face=cast(raw,'IFace2');surface=cast(face.GetSurface(),'ISurface')
                if surface.IsPlane() and float(face.Normal[2])>.999:
                    selected.append(edge);break
        return selected
    edges=[];rail=math.sqrt(96);arch=math.sqrt(216)
    for edge,kind,data in items:
        if kind=='circle':
            x,y,z,r=data
            if math.hypot(x+19.25,y)<.001 and abs(r-arch)<.001:edges.append(edge)
        elif kind=='line':
            a,b=data
            rail_side=any(abs(a[0]-x)<.001 and abs(b[0]-x)<.001 for x in (-rail,rail))
            arch_side=any(abs(a[1]-y)<.001 and abs(b[1]-y)<.001 and max(a[0],b[0])<0 for y in (-arch,arch))
            rear=abs(a[1]+24)<.001 and abs(b[1]+24)<.001 and max(abs(a[0]),abs(b[0]))<10.01
            if rail_side or arch_side or rear:edges.append(edge)
    return edges


def execute(model,node):
    from core import api_functions as api
    op=node['op']
    if op=='extrude':return api.extrude_profile_at(model,node['plane'],node['profile'],node['depth'],node['start'],True)
    if op=='sphere':return api.revolve_sphere_at(model,'front',*node['center'],node['radius'],True)
    if op=='revolve_edge':
        fn=api.revolve_cut_on_edge if node['cut'] else api.revolve_profile_on_edge
        return fn(model,node['plane'],node['profile'],node['axis_point'])
    if op=='datum_cut':return api.cut_profile_from_plane(model,'front',node['profile'],node['depth'],node['start'],node['reverse'])
    if op=='bolt_holes':return api.cut_circles_at(model,'front',node['positions'],node['diameter'],None,5)
    if op=='inlet_chamfer':
        edge=api.find_circular_edge_at(model,[0,36,5],axis='y',radius_mm=4.25,tol_mm=.001)
        if edge is None:raise RuntimeError('M10_ENTRY_EDGE_NOT_FOUND')
        return api.chamfer_edges(model,[edge],1,45)
    if op=='cosmetic_thread':
        return api.insert_cosmetic_thread(model,[0,35,5],10,'M10',through=False,depth_mm=23,axis='y',edge_diameter_mm=8.5)
    raise ValueError('UNKNOWN_NATIVE_OPERATION: '+op)


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--native-pid',type=int);ap.add_argument('--directory',required=True);ap.add_argument('--check-only',action='store_true')
    args=ap.parse_args();recipe=cover.recipe()
    from core.schema import validate_instruction
    for node in recipe['nodes']:
        if 'profile' in node:
            validate_instruction(dict(version='2.0',unit='mm',features=[dict(id='P',op='extrude',depth=1,profile=node['profile'])]))
    if args.check_only:print(f"{len(recipe['nodes'])} source-bound operations valid; no CAD access");return 0
    if not args.native_pid:raise ValueError('NATIVE_PID_REQUIRED')
    out=Path(args.directory).resolve()
    if not out.is_relative_to(ROOT/'output/assembly_reconstruction'):raise ValueError('OUTPUT_BOUNDARY')
    out.mkdir(parents=True,exist_ok=False)
    pending=ROOT/'output/assembly_reconstruction/native_call_pending.json'
    state=dict(started_at=w.now(),native_pid=args.native_pid,stage='preflight',source_digest=w.digest(w.sources()),
               spec_sha256=w.sha(cover.SPEC),runner_sha256=w.sha(__file__),steps=[],failures=[],
               accepted=False,engineering_accepted=False,mechanical_status='not_run')
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            from bridge.sw_session import SWSession,cast
            from core import api_functions as api,delivery,artifacts
            require_clear(ROOT)
            if pending.exists():raise RuntimeError('ASSEMBLY_NATIVE_STATE_REQUIRES_REVIEW')
            session=SWSession.attach_existing(args.native_pid,visible=True)
            if session.app.GetDocuments() or session.app.ActiveDoc is not None:raise RuntimeError('IDLE_SESSION_REQUIRED')
            with pending.open('x',encoding='utf-8') as f:json.dump(dict(token=uuid4().hex,run=str(out),pid=args.native_pid),f)
            model=session.new_part();state['owned_title']=str(model.GetTitle());w.atomic(out/'recipe.json',recipe)
            for node in recipe['nodes']:
                state.update(stage='building',current_feature=node['id']);w.atomic(out/'state.json',state)
                before=api.volume_m3(model)
                if node['op']=='fillet_group':
                    edges=fillet_targets(model,node['group'])
                    try:
                        feat,via=api.fillet_edges(model,edges,2)
                        api.set_feature_name(feat,node['id'])
                        state['steps'].append(dict(id=node['id'],status='passed',edge_count=len(edges),radius_mm=api.verify_fillet_radius(feat,2),method=via))
                    except Exception as exc:
                        if getattr(exc,'fillet_created',False):raise
                        state['failures'].append(dict(feature=node['id'],message=str(exc)))
                        state['steps'].append(dict(id=node['id'],status='failed',edge_count=len(edges),error=str(exc)))
                        print(node['id']+': failed, preserved for review',flush=True)
                    continue
                feat=execute(model,node)
                if feat is None:raise RuntimeError('NATIVE_FEATURE_NULL: '+node['id'])
                api.set_feature_name(feat,node['id']);api.rebuild(model)
                after=api.volume_m3(model)
                state['steps'].append(dict(id=node['id'],status='created',volume_before_mm3=None if before is None else before*1e9,volume_after_mm3=None if after is None else after*1e9))
                print(node['id']+': created',flush=True)
                if node['id']=='BOTTOM_TRIM':
                    checkpoint=out/'body_before_finishing.sldprt';assert session.save_as(checkpoint)
                    state.update(owned_native=str(checkpoint),body_checkpoint_sha256=w.sha(checkpoint));w.atomic(out/'state.json',state)
            report=delivery.finish_native_model(session,model,recipe['name'],out/'part_4',cover.plan(),
                                               failures=state['failures'],review_reasons=recipe['unresolved'])
            report['instruction_binding_origin']='source_bound_specialized_recipe'
            report['code_provenance']=artifacts.code_provenance()
            delivery.write_report(report,instruction=recipe)
            state['build_report']=str(Path(report['artifact_dir'])/'build_report.json');w.atomic(out/'state.json',state)
            if not report['save_ok']:raise RuntimeError('NATIVE_SAVE_FAILED')
            source=Path(report['saved']);state.update(native=str(source),native_sha256=w.sha(source),step=report.get('step'),delivery_status=report['delivery_status'])
            actual=observe(model);review=cover.review_geometry(actual)
            w.atomic(out/'geometry_review.json',dict(actual=actual,review=review));state['review']=review
            if review['geometry_status']!='passed':raise RuntimeError('MAIN_GEOMETRY_REJECTED: '+str(review['errors']))
            session.close_current()
            if session.app.GetDocuments() or session.app.ActiveDoc is not None:raise RuntimeError('DOCUMENT_REMAINING')
            reopened=cast(session.app.OpenDoc6(str(source),1,3,'',0,0),'IModelDoc2')
            if reopened is None:raise RuntimeError('READ_ONLY_REOPEN_FAILED')
            session.model=reopened;saved=observe(reopened);saved_review=cover.review_geometry(saved)
            w.atomic(out/'saved_geometry_review.json',dict(actual=saved,review=saved_review))
            if saved_review['geometry_status']!='passed':raise RuntimeError('SAVED_GEOMETRY_REJECTED')
            from PIL import Image
            for name,view,vid in [('isometric','*Isometric',7),('bottom','*Back',2)]:
                reopened.ShowNamedView2(view,vid);reopened.ViewZoomtofit2();reopened.GraphicsRedraw2()
                bmp=out/(name+'.bmp');png=bmp.with_suffix('.png')
                if not reopened.SaveBMP(str(bmp),1100,800):raise RuntimeError('PREVIEW_FAILED')
                with Image.open(bmp) as im:im.convert('RGB').save(png)
                bmp.unlink()
            session.close_current()
            if session.app.GetDocuments() or session.app.ActiveDoc is not None:raise RuntimeError('DOCUMENT_REMAINING')
            if w.sha(source)!=state['native_sha256']:raise RuntimeError('READ_ONLY_OPEN_CHANGED_FILE')
            if not artifacts.verify_manifest(Path(report['artifact_dir'])/'artifact_manifest.json')['ok']:raise RuntimeError('ARTIFACT_MANIFEST_CHANGED')
            if w.digest(w.sources())!=state['source_digest'] or w.sha(cover.SPEC)!=state['spec_sha256']:raise RuntimeError('SOURCES_CHANGED_DURING_BUILD')
            state.update(stage='completed_with_open_requirements',finished_at=w.now(),open_documents=[],
                         step_sha256=w.sha(state['step']) if state.get('step') else None,read_only_reopen_verified=True)
            w.atomic(out/'state.json',state);pending.rename(out/'native_operation_completed.json')
            print('Cover body, bores and thread verified; reopened unchanged; unresolved requirements retained.',flush=True)
    except BaseException as exc:
        state.update(stage='error',error=str(exc),traceback=traceback.format_exc(),finished_at=w.now())
        w.atomic(out/'state.json',state);print(state['error'],flush=True);return 1
    return 0


if __name__=='__main__':raise SystemExit(main())
