"""Serial native equation-spline gears; incomplete root specification stays needs_review."""
import argparse
import json
import math
from pathlib import Path
import site
import sys
import traceback
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w
from parts import pump_gears as gears


def tooth(model):
    from bridge.sw_session import cast
    from core import api_functions as api
    p=gears.parameters();api.select_plane(model,'front');sk=cast(model.SketchManager,'ISketchManager');sk.InsertSketch(True)
    records=[]
    for side in (-1,1):
        x,y=gears.expressions(side)
        spline=sk.CreateEquationSpline2(x,y,'','0.000001',format(p['tmax'],'.16g'),False,0,0,0,True,True)
        if spline is None:raise RuntimeError('EQUATION_SPLINE_NULL')
        segment=cast(spline,'ISketchSegment');curve=cast(segment.GetCurve(),'ICurve');ends=list(curve.GetEndParams())
        if len(ends)!=5 or ends[0] is not True:raise RuntimeError('EQUATION_PARAMETER_DOMAIN_UNAVAILABLE')
        actual=[list(curve.Evaluate2(float(v),0))[:3] for v in ends[1:3]]
        expected=[gears.flank(t,side)+[0] for t in (1e-6,p['tmax'])]
        errors=[math.dist([c*1000 for c in a],e) for a,e in zip(actual,expected)]
        if max(errors)>.001:raise RuntimeError('EQUATION_UNIT_OR_POSITION_MISMATCH: '+str(errors))
        if int(segment.GetType()) in (0,1):raise RuntimeError('INVOLUTE_REPLACED_BY_LINE_OR_ARC')
        records.append(dict(side=side,x_expression=x,y_expression=y,native_segment_type=int(segment.GetType()),
                            native_domain=ends,endpoints_m=actual,endpoint_errors_mm=errors))
    left,right=gears.flank(p['tmax'],-1),gears.flank(p['tmax'],1)
    roots=[[p['root']*math.cos(p['phase']+s*p['half_base']),p['root']*math.sin(p['phase']+s*p['half_base'])] for s in (-1,1)]
    base_left,base_right=gears.flank(1e-6,-1),gears.flank(1e-6,1)
    with api._exact_sketch(sk):
        for a,b in [(roots[0],base_left),(base_right,roots[1])]:
            if sk.CreateLine(a[0]/1000,a[1]/1000,0,b[0]/1000,b[1]/1000,0) is None:raise RuntimeError('TOOTH_JOIN_LINE_NULL')
        for a,b,direction in [(left,right,1),(roots[1],roots[0],-1)]:
            if sk.CreateArc(0,0,0,a[0]/1000,a[1]/1000,0,b[0]/1000,b[1]/1000,0,direction) is None:raise RuntimeError('TOOTH_ARC_NULL')
    sk.InsertSketch(True)
    name=api.last_sketch_name(model)
    if not api._select_sketch(model,name):raise RuntimeError('TOOTH_SKETCH_SELECTION_FAILED')
    return api.boss_extrude(model,p['width']),records


def observe(model,number):
    from core import api_functions as api,validator,section_checks
    dims,box=api.read_part_box_m(model)
    sections=section_checks.evaluate_group(gears.section_requirements(number),lambda o,d:section_checks.trace(model,o,d))
    return dict(bodies=api.body_count(model),dims_mm=[v*1000 for v in dims],box_m=list(box),volume_mm3=api.volume_m3(model)*1e9,
                surfaces=validator.scan_surfaces(model),sections=sections)


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--native-pid',type=int);ap.add_argument('--directory',required=True);ap.add_argument('--check-only',action='store_true')
    args=ap.parse_args();recipes={n:gears.recipe(n) for n in (6,3)}
    if args.check_only:print('Two source-bound gear recipes valid; no CAD access');return 0
    if not args.native_pid:raise ValueError('NATIVE_PID_REQUIRED')
    out=Path(args.directory).resolve()
    if not out.is_relative_to(ROOT/'output/assembly_reconstruction'):raise ValueError('OUTPUT_BOUNDARY')
    out.mkdir(parents=True,exist_ok=False);pending=ROOT/'output/assembly_reconstruction/native_call_pending.json'
    state=dict(stage='preflight',started_at=w.now(),native_pid=args.native_pid,source_digest=w.digest(w.sources()),
               spec_sha256=w.sha(gears.SPEC),runner_sha256=w.sha(__file__),parts=[],accepted=False,engineering_accepted=False,mechanical_status='not_run')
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
            for number,recipe in recipes.items():
                state.update(stage='building',current_part=number);w.atomic(out/'state.json',state);w.atomic(out/f'part_{number}_recipe.json',recipe)
                model=session.new_part();state['owned_title']=str(model.GetTitle());w.atomic(out/'state.json',state)
                p=gears.parameters()
                feature=api.extrude_profile_at(model,'front',dict(type='circle',cx=0,cy=0,r=p['root']),20,0,True);api.set_feature_name(feature,'ROOT')
                feature,equations=tooth(model);api.set_feature_name(feature,'TOOTH');api.rebuild(model)
                w.atomic(out/f'part_{number}_equation_observations.json',equations)
                feature=api.circular_pattern(model,'TOOTH',[0,0],11);api.set_feature_name(feature,'TEETH_11');api.rebuild(model)
                feature=api.cut_profile_from_plane(model,'front',dict(type='circle',cx=0,cy=0,r=8),None,20);api.set_feature_name(feature,'BORE');api.rebuild(model)
                if number==3:
                    feature=api.cut_profile_from_plane(model,'right',dict(type='circle',cx=0,cy=10,r=2),25,25);api.set_feature_name(feature,'RADIAL');api.rebuild(model)
                order=['ROOT','TOOTH','TEETH_11','BORE']+(['RADIAL'] if number==3 else [])
                plan=dict(expected_bodies=1,order=order,expected_holes=[dict(feature='BORE',index=0,center_mm=[0,0,0],axis=[0,0,1],radii_mm=[8])])
                report=delivery.finish_native_model(session,model,recipe['name'],out/f'part_{number}',plan,review_reasons=recipe['unresolved'])
                report['instruction_binding_origin']='source_bound_specialized_equation_recipe';report['code_provenance']=artifacts.code_provenance();delivery.write_report(report,instruction=recipe)
                if not report['save_ok']:raise RuntimeError('GEAR_SAVE_FAILED')
                source=Path(report['saved']);source_sha=w.sha(source);actual=observe(model,number);review=gears.review(actual,number)
                w.atomic(out/f'part_{number}_geometry_review.json',dict(actual=actual,review=review))
                if review['geometry_status']!='passed':raise RuntimeError('GEAR_GEOMETRY_REJECTED: '+str(review['errors']))
                session.close_current();assert not session.app.GetDocuments() and session.app.ActiveDoc is None
                model=cast(session.app.OpenDoc6(str(source),1,3,'',0,0),'IModelDoc2');assert model is not None;session.model=model
                saved=observe(model,number);saved_review=gears.review(saved,number)
                if saved_review['geometry_status']!='passed':raise RuntimeError('SAVED_GEAR_GEOMETRY_REJECTED')
                from PIL import Image
                model.ShowNamedView2('*Isometric',7);model.ViewZoomtofit2();model.GraphicsRedraw2()
                bmp=out/f'part_{number}_preview.bmp';png=bmp.with_suffix('.png');assert model.SaveBMP(str(bmp),900,700)
                with Image.open(bmp) as im:im.convert('RGB').save(png)
                bmp.unlink();session.close_current();assert not session.app.GetDocuments() and session.app.ActiveDoc is None and w.sha(source)==source_sha
                if not artifacts.verify_manifest(Path(report['artifact_dir'])/'artifact_manifest.json')['ok']:raise RuntimeError('GEAR_MANIFEST_CHANGED')
                row=dict(id=number,native=str(source),native_sha256=source_sha,step=report.get('step'),step_sha256=w.sha(report['step']),
                         report=str(Path(report['artifact_dir'])/'build_report.json'),actual=actual,review=review,reopened=saved,saved_review=saved_review,
                         preview=str(png),preview_sha256=w.sha(png),read_only_reopen_verified=True,manifest_verified=True,delivery_status=report['delivery_status'])
                state['parts'].append(row);w.atomic(out/f'part_{number}_verification.json',row);print(f'Gear {number}: 11 involute teeth and sampled geometry verified; reopened unchanged.',flush=True)
            if w.digest(w.sources())!=state['source_digest'] or w.sha(gears.SPEC)!=state['spec_sha256']:raise RuntimeError('SOURCES_CHANGED_DURING_BUILD')
            state.update(stage='completed_with_open_requirements',finished_at=w.now(),open_documents=[]);w.atomic(out/'state.json',state);pending.rename(out/'native_operation_completed.json')
    except BaseException as exc:
        state.update(stage='error',error=str(exc),traceback=traceback.format_exc(),finished_at=w.now());w.atomic(out/'state.json',state);print(state['error'],flush=True);return 1
    return 0


if __name__=='__main__':raise SystemExit(main())
