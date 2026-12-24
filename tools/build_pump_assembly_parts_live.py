"""Build the five explicitly dimensioned pump parts in an existing, idle CAD session."""
import argparse
import json
import site
import sys
import traceback
from pathlib import Path
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w
from parts.pump_assembly import load_catalog,instruction,review_geometry


def observe(model, number=None):
    from core import api_functions as api,validator
    dims,box=api.read_part_box_m(model)
    result = dict(bodies=api.body_count(model),dims_mm=[v*1000 for v in dims],
                box_m=list(box),volume_mm3=api.volume_m3(model)*1e9,surfaces=validator.scan_surfaces(model))
    if number in (1,4):
        from parts import pump_driver,pump_cover
        from core import section_checks
        result['sections'] = section_checks.evaluate_group(
            (pump_driver if number == 1 else pump_cover).section_requirements(), lambda o,d:section_checks.trace(model,o,d))
    return result


def main(argv=None):
    ap=argparse.ArgumentParser();ap.add_argument('--native-pid',type=int)
    ap.add_argument('--check-only',action='store_true');ap.add_argument('--directory',required=True)
    ap.add_argument('--part',type=int,choices=(1,4,5,7,13,15,16),action='append')
    args=ap.parse_args(argv);catalog=load_catalog();parts={p['id']:p for p in catalog['parts']}
    from core.schema import validate_instruction
    from parts import pump_driver,pump_cover
    special={1:pump_driver,4:pump_cover}
    numbers=list(dict.fromkeys(args.part or (13,16,15,5,7)))
    plans={n:special[n].instruction() if n in special else instruction(parts[n]) for n in numbers}
    review=lambda n,a:special[n].review_geometry(a) if n in special else review_geometry(parts[n],a)
    for plan in plans.values():validate_instruction(plan)
    if args.check_only:print(f'{len(plans)} source-bound part instructions valid; no CAD access');return 0
    if not args.native_pid:raise ValueError('NATIVE_PID_REQUIRED')
    out=Path(args.directory).resolve()
    if not out.is_relative_to(ROOT/'output/assembly_reconstruction'):raise ValueError('OUTPUT_BOUNDARY')
    out.mkdir(parents=True,exist_ok=False)
    pending=ROOT/'output/assembly_reconstruction/native_call_pending.json'
    state=dict(started_at=w.now(),native_pid=args.native_pid,scope='selected_source_bound_parts',
               sources_digest=w.digest(w.sources()),catalog_sha256=w.sha(ROOT/'requirements/pump_assembly_drawing.json'),
               runner_sha256=w.sha(__file__),parts=[],stage='preflight',mechanical_status='not_run',engineering_accepted=False)
    if 1 in plans:state['driver_spec_sha256']=w.sha(pump_driver.SPEC)
    state['special_spec_sha256']={str(n):w.sha(special[n].SPEC) for n in numbers if n in special}
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            require_clear(ROOT)
            if pending.exists():raise RuntimeError('ASSEMBLY_NATIVE_STATE_REQUIRES_REVIEW')
            from bridge.sw_session import SWSession,cast
            from core import builder,api_functions as api,artifacts
            session=SWSession.attach_existing(args.native_pid,visible=True)
            if session.app.GetDocuments() or session.app.ActiveDoc is not None:raise RuntimeError('IDLE_SESSION_REQUIRED')
            with pending.open('x',encoding='utf-8') as f:json.dump(dict(token=uuid4().hex,run=str(out),pid=args.native_pid),f)
            for number,plan in plans.items():
                state.update(stage='building',current_part=number);w.atomic(out/'state.json',state)
                w.atomic(out/f'part_{number}_instruction.json',plan)
                report=builder.build(plan,session=session,out_dir=out/f'part_{number}',visible=True)
                nominal_candidate = (number in special and report.get('delivery_status') == 'needs_review'
                                     and report.get('review_reasons') == plan['review_reasons']
                                     and report.get('validation',{}).get('ok')
                                     and report.get('validation',{}).get('verified'))
                if not report.get('accepted') and not nominal_candidate:
                    raise RuntimeError(f'PART_BUILD_REJECTED_{number}: '+str(report.get('delivery_status')))
                actual=observe(session.model,number);drawing_review=review(number,actual)
                w.atomic(out/f'part_{number}_drawing_review.json',dict(actual=actual,review=drawing_review))
                if drawing_review['geometry_status']!='passed':raise RuntimeError(f'PART_DRAWING_REJECTED_{number}: '+str(drawing_review['errors']))
                path=Path(report['saved']);model_sha=w.sha(path)
                step=out/f'part_{number}.step'
                if not api.export_step(session.model,step):raise RuntimeError('STEP_EXPORT_FAILED')
                session.close_current()
                if session.app.GetDocuments():raise RuntimeError('OWNED_BUILD_DOCUMENT_NOT_CLOSED')
                state.update(stage='reopening',current_part=number);w.atomic(out/'state.json',state)
                model=cast(session.app.OpenDoc6(str(path),1,3,'',0,0),'IModelDoc2')
                if model is None:raise RuntimeError('SAVED_PART_OPEN_FAILED')
                session.model=model;reopened=observe(model,number);saved_review=review(number,reopened)
                if saved_review['geometry_status']!='passed':raise RuntimeError('SAVED_GEOMETRY_CHANGED')
                session.close_current()
                if session.app.GetDocuments() or session.app.ActiveDoc is not None:raise RuntimeError('CAD_DOCUMENT_REMAINING')
                if w.sha(path)!=model_sha:raise RuntimeError('READ_ONLY_OPEN_CHANGED_FILE')
                manifest=artifacts.verify_manifest(Path(report['artifact_dir'])/'artifact_manifest.json')
                if not manifest['ok']:raise RuntimeError('ARTIFACT_MANIFEST_CHANGED')
                row=dict(id=number,name=parts[number]['name'],native=str(path),native_sha256=model_sha,
                         step=str(step),step_sha256=w.sha(step),build_report=str(Path(report['artifact_dir'])/'build_report.json'),
                         actual=actual,review=drawing_review,reopened=reopened,saved_review=saved_review,
                         delivery_status=report['delivery_status'],
                         manifest_verified=True,material_label=parts[number]['material_label'])
                state['parts'].append(row);w.atomic(out/f'part_{number}_verification.json',row)
                print(f'part {number}: built, independently checked, reopened unchanged',flush=True)
            load_catalog()
            if 1 in plans and w.sha(pump_driver.SPEC)!=state['driver_spec_sha256']:raise RuntimeError('DRIVER_SPEC_CHANGED')
            for n in numbers:
                if n in special and w.sha(special[n].SPEC)!=state['special_spec_sha256'][str(n)]:raise RuntimeError('PART_SPEC_CHANGED')
            if w.digest(w.sources())!=state['sources_digest']:raise RuntimeError('SOURCE_CHANGED_DURING_BUILD')
            state.update(stage='completed',finished_at=w.now(),all_requested_nominal_geometries_passed=True,open_documents=[])
            w.atomic(out/'state.json',state);pending.rename(out/'native_operation_completed.json')
    except BaseException as exc:
        state.update(stage='error',error=str(exc),traceback=traceback.format_exc(),finished_at=w.now())
        w.atomic(out/'state.json',state);print(state['error'],flush=True);return 1
    return 0


if __name__=='__main__':raise SystemExit(main())
