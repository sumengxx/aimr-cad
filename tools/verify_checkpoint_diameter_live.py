"""Verify diameter or compiled source-parameter changes on compatible model/drawing copies."""
import argparse
import copy
from pathlib import Path
import shutil
import site
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'src')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import native_session_guard, native_feature_state as health, sketch_definition as sd
from core import reconstruction as r, workflow_runner as w
from core import source_parameters as sp
from core import native_extrusion
from drawing import associative_plan, manufacturing_annotations as ma, presentation


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('plan')
    parser.add_argument('--native-pid', required=True, type=int)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    path = w.inside(ROOT, ROOT/args.plan)
    plan = w.read(path)
    source_contract = w.read(plan['source_parameter_contract']) if plan.get('source_parameter_contract') else None
    compiled_pair = ([sp.compile_update(source_contract, plan['test_source_overrides']),
                      sp.compile_update(source_contract, {}, plan['test_source_overrides'])]
                     if source_contract else [None, None])
    bindings = {str(path): w.sha(path), **plan['input_bindings']}
    if any(w.sha(p) != h for p, h in bindings.items()):raise RuntimeError('BOUND_INPUT_CHANGED')
    baseline = w.read(plan['drawing_baseline_state'])
    drawing_plan = w.read(plan['drawing_plan'])
    frozen_sketches = w.read(plan['unchanged_sketches_state'])['sketches'] if plan.get('unchanged_sketches_state') else None
    created = baseline['created_dimensions']
    out = w.inside(ROOT/'output', ROOT/args.output)
    out.mkdir(parents=True, exist_ok=False)
    state = dict(stage='preflight', started_at=w.now(), input_bindings=bindings, stages=[],
                 replacement_part_builds=0, solver_calls=0, engineering_accepted=False, manufacturing_accepted=False)
    w.atomic(out/'state.json', state)
    start = time.perf_counter()
    try:
        with native_session_guard.session(args.native_pid, visible=True, inputs=list(bindings), instruction=plan) as (base, receipt):
            import pythoncom
            from bridge.sw_session import cast
            from drawing.session import DrawingSession
            from drawing.pipeline import save_drawing_outputs
            state['session_receipt'] = str(receipt)

            def close_owned(model, drawing):
                docs = [cast(d, 'IModelDoc2') for d in base.app.GetDocuments() or ()]
                if any(Path(d.GetPathName()).resolve() not in {model, drawing} for d in docs):
                    raise RuntimeError('FOREIGN_DOCUMENT_APPEARED')
                for doc in docs:base.app.CloseDoc(doc.GetTitle())

            def open_pair(model, drawing, readonly):
                ds = DrawingSession(base_session=base)
                options = 3 if readonly else 1
                ds.part = cast(base.app.OpenDoc6(str(model), 1, options, '', 0, 0), 'IModelDoc2')
                ds.model = cast(base.app.OpenDoc6(str(drawing), 3, options, '', 0, 0), 'IModelDoc2')
                ds.drawing = cast(ds.model, 'IDrawingDoc')
                ds.activate_drawing()
                return ds

            def observe(ds, model, expected_values, spec, control_note, compiled=None, allow_rejection=False):
                observed = ma.observe(ds)
                expected_plan = copy.deepcopy(drawing_plan)
                for d in expected_plan['dimensions']:
                    if d['label'] in expected_values:d['value_mm'] = expected_values[d['label']]
                sheet_contract = copy.deepcopy(drawing_plan['presentation_contract'])
                if control_note:sheet_contract['required_notes'].append(control_note)
                native_health = health.snapshot(ds.part)
                sketches = [sd.observe(health.by_id(ds.part, sid)) for sid in plan['sketch_ids']]
                driver = sd.driving_diameter(next(s for s in sketches if s['id'] == plan['diameter_sketch_id']))
                diameter_label = plan.get('diameter_dimension_label', plan['dimension_label'])
                expected_diameter = expected_values.get(diameter_label, plan['nominal_diameter_mm'])
                extrusions = [native_extrusion.observe(health.by_id(ds.part,fid)) for fid in plan.get('extrusion_ids',[])]
                source_check = sp.evaluate_native(compiled, sketches, extrusions=extrusions) if compiled else None
                sketch_geometry = [sd.evaluate(b,a) for b,a in zip(frozen_sketches,sketches)] if frozen_sketches else []
                geometry = r.observe(ds.part, spec)
                drawing_check = associative_plan.evaluate(expected_plan, created, observed, model)
                display = ma.evaluate_display_values(dict(version=1, required_dimensions=[d['name'] for d in created]),
                                                    observed['display_integrity'])
                sheet = presentation.evaluate(sheet_contract, presentation.observe(ds))
                qualified = not (not native_health['healthy'] or not set(health.identities(baseline['health'])) <= set(health.identities(native_health))
                        or any(s['status'] != 3 or 17 in s['relation_types'] or any(d['driven_state'] != 2 for d in s['dimensions']) for s in sketches)
                        or abs(driver['value_m']*1000-expected_diameter) > 1e-6 or not geometry['drawing_requirements']['ok']
                        or not drawing_check['ok'] or not display['ok'] or not sheet['ok']
                        or (source_check is not None and not source_check['ok']) or any(not c['ok'] for c in sketch_geometry))
                if not qualified and not allow_rejection:
                    raise RuntimeError('PARAMETER_MODEL_DRAWING_CHECK_FAILED')
                return dict(qualified=qualified, health=native_health, sketches=sketches, driver=driver, geometry=geometry,
                            source_parameter_check=source_check,
                             extrusions=extrusions, unchanged_sketch_geometry_checks=sketch_geometry,
                            drawing_observation=observed, drawing_check=drawing_check, display=display, presentation=sheet)

            source_model = Path(plan['source_model'])
            source_drawing = Path(plan['source_drawing'])
            control_text = (plan['source_control_note'] if source_contract else
                            f'PARAMETER CONTROL: DIA{plan["test_diameter_mm"]:g}; NOT SOURCE NOMINAL')
            prior_control_hashes = None
            cases = ([("source_control", None, None, plan['variant_requirements']),
                      ("restored", None, None, plan['nominal_requirements'])] if source_contract else [
                     ('diameter_control', plan['test_diameter_mm'], plan['nominal_diameter_mm'], plan['variant_requirements']),
                     ('restored', plan['nominal_diameter_mm'], plan['test_diameter_mm'], plan['nominal_requirements'])])
            for (label, target, expected_current, requirement), compiled in zip(cases, compiled_pair):
                is_control = label != 'restored'
                expected_values = compiled['expected_drawing_mm'] if compiled else {plan['dimension_label']:target}
                directory = out/label
                directory.mkdir()
                model, drawing = directory/'model.sldprt', directory/'engineering.slddrw'
                shutil.copyfile(source_model, model)
                shutil.copyfile(source_drawing, drawing)
                state['stage'] = 'remapping_'+label
                w.atomic(out/'state.json', state)
                if not base.app.ReplaceReferencedDocument(str(drawing), str(source_model), str(model)):
                    raise RuntimeError('CHECKPOINT_DRAWING_REFERENCE_REMAP_FAILED')
                ds = open_pair(model, drawing, False)
                before_driver = sd.driving_diameter(sd.observe(health.by_id(ds.part, plan['diameter_sketch_id'])))
                if compiled:
                    before_sketches = [sd.observe(health.by_id(ds.part, sid)) for sid in plan['sketch_ids']]
                    before_extrusions = [native_extrusion.observe(health.by_id(ds.part,fid)) for fid in plan.get('extrusion_ids',[])]
                    before_check = sp.evaluate_native(compiled, before_sketches, before=True,extrusions=before_extrusions)
                    if not before_check['ok']:raise RuntimeError('SOURCE_NATIVE_CHECKPOINT_MISMATCH')
                    updates = compiled['updates']
                else:
                    if abs(before_driver['value_m']*1000-expected_current) > 1e-6:
                        raise RuntimeError('DIAMETER_CHECKPOINT_VALUE_MISMATCH')
                    updates = [dict(parameter_name='@'.join(before_driver['name'].split('@')[:2]),
                                    expected_before_mm=expected_current, target_mm=target)]
                state.update(stage='editing_'+label, parameter_names=[u['parameter_name'] for u in updates])
                w.atomic(out/'state.json', state)
                base.app.ActivateDoc2(ds.part.GetTitle(), False, 0)
                def apply(update):
                    parameter = cast(ds.part.Parameter(update['parameter_name']), 'IDimension')
                    if parameter is None or parameter.DrivenState != 2:
                        raise RuntimeError('OBSERVED_PARAMETER_NOT_EDITABLE')
                    value = parameter.SystemValue
                    while isinstance(value, (tuple,list)) and len(value)==1:value=value[0]
                    if abs(float(value)*1000-update['expected_before_mm']) > 1e-6:
                        raise RuntimeError('NATIVE_PARAMETER_BEFORE_VALUE_MISMATCH')
                    status = parameter.SetSystemValue3(update['target_mm']/1000, 1, pythoncom.Empty)
                    if status != 0:raise RuntimeError('NATIVE_PARAMETER_SET_FAILED: '+str(status))
                    return dict(parameter_name=update['parameter_name'],before_mm=float(value)*1000,
                                target_mm=update['target_mm'],set_return=status)
                applied, partial = [], None
                partial_names = plan.get('partial_update_negative_parameters')
                if partial_names is None:
                    partial_names = [plan['partial_update_negative_parameter']] if plan.get('partial_update_negative_parameter') else []
                if compiled and is_control and partial_names:
                    count = len(partial_names)
                    if (not isinstance(partial_names,list) or not 0<count<len(updates)
                            or [u['parameter_name'] for u in updates[:count]] != partial_names):
                        raise RuntimeError('FROZEN_PARTIAL_CONTROL_TARGET_MISMATCH')
                    applied.extend(apply(u) for u in updates[:count])
                    ds.part.ForceRebuild3(False)
                    ds.activate_drawing();ds.model.ForceRebuild3(False)
                    partial = observe(ds, model, expected_values, w.read(requirement), None, compiled, allow_rejection=True)
                    expected_missing = {u['parameter_name'] for u in updates[count:]}
                    if (partial['qualified'] or partial['source_parameter_check']['ok']
                            or set(partial['source_parameter_check']['mismatched_parameters']) != expected_missing
                            or partial['geometry']['drawing_requirements']['ok'] or partial['drawing_check']['ok']
                            or not partial['health']['healthy'] or any(s['status']!=3 for s in partial['sketches'])):
                        raise RuntimeError('PARTIAL_SOURCE_UPDATE_NEGATIVE_NOT_DISCRIMINATING')
                    state['partial_update_negative'] = dict(observation=partial, applied_parameters=partial_names, saved_or_exported=False)
                    w.atomic(out/'state.json', state)
                    base.app.ActivateDoc2(ds.part.GetTitle(), False, 0)
                    applied.extend(apply(u) for u in updates[count:])
                else:applied.extend(apply(u) for u in updates)
                ds.part.ForceRebuild3(False)
                ds.activate_drawing()
                ds.model.ForceRebuild3(False)
                if is_control:
                    presentation.add_note(ds, control_text, [.025, .256], height=.0035)
                else:
                    notes = [note for note in ds.notes() if str(note.GetText()) == control_text]
                    if len(notes) != 1 or not notes[0].SetText(''):
                        raise RuntimeError('CONTROL_NOTE_RESTORATION_FAILED')
                check = observe(ds, model, expected_values, w.read(requirement), control_text if is_control else None, compiled)
                row = dict(label=label, before_driver=before_driver, native_updates=applied, compiled=compiled, live=check)
                if not compiled:row['target_diameter_mm'] = target
                if is_control:
                    nominal = r.observe(ds.part, w.read(plan['nominal_requirements']))
                    nominal_drawing = associative_plan.evaluate(drawing_plan, created, check['drawing_observation'], model)
                    failed = {c['id'] for c in nominal['drawing_requirements']['checks'] if c['critical'] and c['status'] != 'passed'}
                    expected_failed = set(plan.get('expected_nominal_negative_checks',['HOLE','VOL','PUBLISHED_VOL','SECTIONS']))
                    if failed != expected_failed or nominal_drawing['ok']:
                        raise RuntimeError('SOURCE_NOMINAL_NEGATIVE_CONTROL_NOT_DISCRIMINATING')
                    row['source_nominal_negative'] = dict(geometry=nominal['drawing_requirements'], drawing=nominal_drawing)
                saved = ds.part.SaveAs4(str(model), 0, 1, 0, 0)
                if not bool(saved[0] if isinstance(saved, (tuple, list)) else saved):raise RuntimeError('PARAMETER_MODEL_SAVE_FAILED')
                if is_control:
                    if not ds.save(drawing)[0]:raise RuntimeError('CONTROL_DRAWING_SAVE_FAILED')
                    row['pdf_generated'] = False
                else:
                    exported = save_drawing_outputs(ds, drawing, directory/'engineering.pdf',
                        display_contract=dict(version=1, required_dimensions=[d['name'] for d in created]),
                        presentation_contract=drawing_plan['presentation_contract'])
                    if exported['blocked'] or not exported['saved_ok'] or not exported['pdf_ok']:
                        raise RuntimeError('RESTORED_DRAWING_EXPORT_FAILED')
                    row['exported'] = exported
                close_owned(model, drawing)
                hashes = {str(p): w.sha(p) for p in directory.iterdir() if p.suffix.lower() in {'.sldprt', '.slddrw', '.pdf'}}
                ds = open_pair(model, drawing, True)
                row['reopened'] = observe(ds, model, expected_values, w.read(requirement), control_text if is_control else None, compiled)
                close_owned(model, drawing)
                if any(w.sha(p) != h for p, h in hashes.items()):raise RuntimeError('READONLY_CHECKPOINT_HASH_CHANGED')
                row['saved_hashes'] = hashes
                state['stages'].append(row)
                w.atomic(out/'state.json', state)
                if is_control:prior_control_hashes = hashes
                source_model, source_drawing = model, drawing
            if any(w.sha(p) != h for p, h in prior_control_hashes.items()):
                raise RuntimeError('FROZEN_DIAMETER_CONTROL_CHANGED')
            state.update(stage='completed', qualified=True, finished_at=w.now(), elapsed_s=time.perf_counter()-start,
                         final_saved_hashes=state['stages'][-1]['saved_hashes'], documents_empty=True)
            w.atomic(out/'state.json', state)
        print('SOURCE_PARAMETER_SYNC_AND_RESTORATION_PASSED' if source_contract else 'DIAMETER_CHANGE_AND_RESTORATION_PASSED')
    except BaseException as exc:
        state.update(stage='failed_needs_review', error=type(exc).__name__+': '+str(exc), traceback=traceback.format_exc())
        w.atomic(out/'state.json', state)
        raise


if __name__ == '__main__':
    main()
