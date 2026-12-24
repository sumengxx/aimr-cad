"""Edit a hash-bound saved part's blind cut depth, then independently revalidate."""
import argparse
import json
import math
from pathlib import Path
import shutil
import site
import sys
import time
import traceback
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'src'), str(ROOT/'tools')]
from core import artifacts, compiler, drawing_requirements as dr, editor, reconstruction as r, schema, workflow_runner as w
from preview_reconstruction_readonly import load_target


def prepare(plan_path):
    path = r.workspace_path(plan_path)
    plan = w.read(path)
    if plan.get('schema_version') != 1 or not 1 <= len(plan.get('steps', [])) <= 8:
        raise ValueError('BOUNDED_DEPTH_EDIT_PLAN_REQUIRED')
    source, row, native = load_target(plan['source_state'], plan['item'])
    if not row.get('read_only_reopen_verified'):
        raise ValueError('REOPENED_SOURCE_REQUIRED')
    report = w.inside(source.parent, row['report'])
    if not artifacts.verify_manifest(report.parent/'artifact_manifest.json')['ok']:
        raise ValueError('SOURCE_ARTIFACT_INTEGRITY_FAILED')
    instruction_path = report.parent/'instruction.json'
    instruction = schema.validate_instruction(w.read(instruction_path))
    feature = next((f for f in instruction['features'] if f['id'] == plan['feature']), None)
    if not feature or feature['op'] != 'cut' or feature.get('through'):
        raise ValueError('ONLY_EXISTING_BLIND_CUT_DEPTH_SUPPORTED')
    requirements = r.workspace_path(instruction['requirements_id'].removeprefix('file:'))
    source_manifest = source.parent/'source_manifest.json'
    if w.read(source_manifest)['input_bindings'].get(str(requirements)) != w.sha(requirements):
        raise ValueError('SOURCE_REQUIREMENTS_BINDING_CHANGED')
    spec = dr.load_path(requirements)
    if dr.source_errors(spec):
        raise ValueError('DRAWING_SOURCE_CHANGED')
    if row['internal_drawing_requirements']['id'] != spec['id']:
        raise ValueError('SOURCE_REQUIREMENTS_ID_CHANGED')
    bindings = {str(p): w.sha(p) for p in (path, source, native, report,
                report.parent/'artifact_manifest.json', instruction_path, requirements, source_manifest,
                Path(__file__), ROOT/'run_reconstruct.py')}
    for item in spec['sources']:
        p = r.workspace_path(item['path']); bindings[str(p)] = w.sha(p)
    previous = float(feature['depth'])
    for step in plan['steps']:
        values = [step['before_mm'], step['depth_mm'], step['expected_volume_mm3']]
        if any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v <= 0 for v in values):
            raise ValueError('INVALID_DEPTH_OR_EXPECTED_VOLUME')
        if not math.isclose(previous, step['before_mm'], abs_tol=1e-6, rel_tol=0):
            raise ValueError('EDIT_STEP_CHAIN_MISMATCH')
        previous = step['depth_mm']
    if plan['steps'][-1]['expected_failed_checks']:
        raise ValueError('FINAL_STEP_MUST_MEET_DRAWING')
    return plan, source, row, native, instruction, spec, bindings


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('plan'); ap.add_argument('--check-only', action='store_true')
    ap.add_argument('--native-pid', type=int); ap.add_argument('--output', required=True)
    args = ap.parse_args(); plan, source, row, native, instruction, spec, bindings = prepare(args.plan)
    out = w.inside(ROOT/'output/reconstruction', args.output)
    if out.exists(): raise ValueError('FRESH_OUTPUT_REQUIRED')
    if args.check_only:
        print('Saved native, blind-cut target and edit plan verified; no CAD access.'); return 0
    if not args.native_pid or args.native_pid <= 0: raise ValueError('EXPLICIT_NATIVE_PID_REQUIRED')
    out.mkdir(parents=True); frozen = w.sources(); before_hash = w.sha(native)
    state = dict(stage='preflight', started_at=w.now(), native_pid=args.native_pid,
                 source_state=str(source), source_native=str(native), source_sha256=before_hash,
                 bindings=bindings, source_digest=w.digest(frozen), steps=[], engineering_accepted=False)
    w.atomic(out/'state.json', state); pending = ROOT/'output/assembly_reconstruction/native_call_pending.json'
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            require_clear(ROOT)
            if pending.exists(): raise RuntimeError('NATIVE_STATE_REQUIRES_REVIEW')
            if any(w.sha(p) != digest for p, digest in bindings.items()): raise RuntimeError('EDIT_INPUT_CHANGED')
            site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
            from bridge.sw_session import SWSession, cast
            from core import api_functions as api, native_cut_edit, validator
            session = SWSession.attach_existing(args.native_pid, visible=True)
            if session.app.GetDocuments() or session.app.ActiveDoc is not None: raise RuntimeError('IDLE_SESSION_REQUIRED')
            with pending.open('x', encoding='utf-8') as marker:
                json.dump(dict(token=uuid4().hex, run=str(out), pid=args.native_pid,
                               operation='native_cut_depth_edit'), marker)
            working = out/'working_copy.sldprt'; shutil.copy2(native, working)
            model = cast(session.app.OpenDoc6(str(working), 1, 1, '', 0, 0), 'IModelDoc2')
            if model is None or Path(model.GetPathName()).resolve() != working: raise RuntimeError('WRONG_EDIT_DOCUMENT')
            session.model = model; session.app.ActivateDoc2(model.GetTitle(), False, 0)
            def observe(expected_failed, expected_volume=None):
                measured = r.observe(model, spec)
                checks = measured['drawing_requirements']['checks']
                failed = {c['id'] for c in checks if c['critical'] and c['status'] != 'passed'}
                if any(c['critical'] and c['status'] == 'unverified' for c in checks): raise RuntimeError('UNVERIFIED_DRAWING_CHECK')
                if failed != set(expected_failed): raise RuntimeError('UNEXPECTED_DRAWING_CHECK_RESULT: '+str(failed))
                if expected_volume is not None and abs(measured['actual']['volume_mm3']-expected_volume) > .02:
                    raise RuntimeError('EDIT_VOLUME_MISMATCH')
                return measured
            initial_tree = api.feature_tree(model)
            state['baseline'] = observe(plan.get('initial_failed_checks', []))
            for index, step in enumerate(plan['steps']):
                start = time.perf_counter()
                observation = native_cut_edit.edit_depth(model, plan['feature'], step['before_mm'], step['depth_mm'])
                instruction, _ = editor.apply_ops(instruction, [dict(op='set_feature', id=plan['feature'], values={'depth':step['depth_mm']})])
                measured = observe(step['expected_failed_checks'], step['expected_volume_mm3'])
                observation.update(elapsed_edit_and_measure_s=time.perf_counter()-start,
                    expected_failed_checks=step['expected_failed_checks'], measured=measured)
                state['steps'].append(observation); w.atomic(out/'state.json', state)
                print(f"Depth {observation['before_mm']:g} -> {observation['after_mm']:g} mm; feature tree retained", flush=True)
            normalized = schema.validate_instruction(instruction)
            validation = validator.validate_model(model, normalized, compiler.compile_plan(normalized), tree=api.feature_tree(model))
            if not validation['ok'] or not validation['verified']: raise RuntimeError('EDIT_FINAL_VALIDATION_FAILED')
            final = out/'edited_restored.sldprt'
            saved = model.SaveAs4(str(final), 0, 1, 0, 0)
            if isinstance(saved, (tuple,list)): saved = saved[0]
            if not saved or not final.is_file(): raise RuntimeError('EDIT_SAVE_FAILED')
            digest = w.sha(final); session.close_current()
            model = cast(session.app.OpenDoc6(str(final), 1, 3, '', 0, 0), 'IModelDoc2'); session.model = model
            if model is None or Path(model.GetPathName()).resolve() != final: raise RuntimeError('EDIT_REOPEN_FAILED')
            state['reopened'] = observe([])
            if api.feature_tree(model) != initial_tree: raise RuntimeError('EDIT_REOPEN_FEATURE_TREE_CHANGED')
            import run_reconstruct
            run_reconstruct.preview(model, out/'preview.png')
            session.close_current()
            if session.app.GetDocuments() or session.app.ActiveDoc is not None: raise RuntimeError('EDIT_DOCUMENTS_REMAIN')
            if w.sha(final) != digest or w.sha(native) != before_hash: raise RuntimeError('EDIT_NATIVE_BINDING_CHANGED')
            if w.sources() != frozen or any(w.sha(p) != d for p,d in bindings.items()): raise RuntimeError('EDIT_BINDINGS_CHANGED')
            state.update(stage='completed', finished_at=w.now(), native=str(final), sha256=digest,
                open_documents=[], feature_tree=initial_tree, new_features_created=0,
                new_part_calls=0, scripted_feature_replays=0, native_rebuild_requests=len(plan['steps']),
                source_unchanged=True, final_validation=validation, scope=plan['purpose'])
            w.atomic(out/'final_instruction.json', normalized); w.atomic(out/'state.json', state)
            pending.rename(out/'native_operation_completed.json')
            print('Existing native edited, drawing revalidated and saved/reopened; source unchanged.'); return 0
    except BaseException as exc:
        state.update(stage='error', error=str(exc), traceback=traceback.format_exc(), finished_at=w.now())
        w.atomic(out/'state.json', state); print(str(exc), flush=True); return 1


if __name__ == '__main__': raise SystemExit(main())
