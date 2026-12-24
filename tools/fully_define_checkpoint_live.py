"""Add native driving constraints on an existing checkpoint, preserving source and feature identities."""
import argparse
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
from core import workflow_runner as w, reconstruction as r


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('plan')
    parser.add_argument('--native-pid', type=int, required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    plan_path = w.inside(ROOT, ROOT/args.plan)
    plan = w.read(plan_path)
    source = Path(plan['source_model'])
    bindings = {str(plan_path): w.sha(plan_path), **plan['input_bindings']}
    if any(w.sha(p) != h for p, h in bindings.items()):
        raise RuntimeError('BOUND_INPUT_CHANGED')
    out = w.inside(ROOT/'output', ROOT/args.output)
    out.mkdir(parents=True, exist_ok=False)
    model_path = out/'model.sldprt'
    shutil.copyfile(source, model_path)
    state = dict(stage='preflight', started_at=w.now(), source_model=str(source), input_bindings=bindings,
                 source_sha256=w.sha(source), steps=[], replacement_part_builds=0, solver_calls=0,
                 engineering_accepted=False, manufacturing_accepted=False)
    w.atomic(out/'state.json', state)
    start = time.perf_counter()
    try:
        with native_session_guard.session(args.native_pid, visible=True, inputs=list(bindings), instruction=plan) as (base, receipt):
            from bridge.sw_session import cast
            state['session_receipt'] = str(receipt)
            model = cast(base.app.OpenDoc6(str(model_path), 1, 1, '', 0, 0), 'IModelDoc2')
            state['before_health'] = health.snapshot(model)
            if not state['before_health']['healthy']:
                raise RuntimeError('HEALTHY_SOURCE_REQUIRED')
            try:
                for sketch_id in plan['sketch_ids']:
                    state['active_sketch_id'] = sketch_id
                    w.atomic(out/'state.json', state)
                    row = sd.fully_define(model, health.by_id(model, sketch_id))
                    state['steps'].append(row)
                    w.atomic(out/'state.json', state)
                    if not row['evaluation']['ok']:
                        state['rejection'] = 'SKETCH_DEFINITION_NOT_QUALIFIED'
                        break
            except sd.DefinitionRefused as exc:
                state['rejection'] = str(exc)
            if model.GetActiveSketch2() is not None:
                cast(model.SketchManager, 'ISketchManager').InsertSketch(True)
            state['after_health'] = health.snapshot(model)
            state['identities_retained'] = set(health.identities(state['before_health'])) <= set(health.identities(state['after_health']))
            state['authoring'] = health.sketch_constraints(model)
            requirements, audit = w.read(plan['requirements']), w.read(plan['drawing_audit'])
            instruction = w.read(plan['recipe_batch'])['items'][0]['instruction']
            state['geometry'] = r.observe(model, requirements, audit=audit, instruction=instruction)
            qualified = (not state.get('rejection') and state['identities_retained'] and
                         state['after_health']['healthy'] and state['authoring']['all_fully_defined'] and
                         state['geometry']['drawing_requirements']['ok'] and state['geometry']['drawing_audit']['geometry_verified'])
            if qualified:
                result = model.SaveAs4(str(model_path), 0, 1, 0, 0)
                state['saved_ok'] = bool(result[0] if isinstance(result, (tuple, list)) else result)
                if not state['saved_ok']:
                    raise RuntimeError('CHECKPOINT_SAVE_FAILED')
            docs = [cast(d, 'IModelDoc2') for d in base.app.GetDocuments() or ()]
            if any(Path(d.GetPathName()).resolve() != model_path for d in docs):
                raise RuntimeError('FOREIGN_DOCUMENT_APPEARED')
            for doc in docs:
                base.app.CloseDoc(doc.GetTitle())
            if qualified:
                saved_hash = w.sha(model_path)
                model = cast(base.app.OpenDoc6(str(model_path), 1, 3, '', 0, 0), 'IModelDoc2')
                state['reopened_health'] = health.snapshot(model)
                state['reopened_sketches'] = [sd.observe(health.by_id(model, sid)) for sid in plan['sketch_ids']]
                state['reopened_checks'] = [sd.evaluate(row['before'], reopened)
                                            for row, reopened in zip(state['steps'], state['reopened_sketches'])]
                state['reopened_geometry'] = r.observe(model, requirements, audit=audit, instruction=instruction)
                base.app.CloseDoc(model.GetTitle())
                if (not state['reopened_health']['healthy'] or not all(c['ok'] for c in state['reopened_checks']) or
                        not state['reopened_geometry']['drawing_requirements']['ok'] or w.sha(model_path) != saved_hash):
                    raise RuntimeError('SAVED_CHECKPOINT_REOPEN_FAILED')
                state['saved_sha256'] = saved_hash
            state.update(stage='completed' if qualified else 'rejected_known_state_closed', qualified=qualified,
                         finished_at=w.now(), elapsed_s=time.perf_counter()-start, documents_empty=True)
            w.atomic(out/'state.json', state)
        print('SKETCH_CHECKPOINT_PASSED' if qualified else 'SKETCH_CHECKPOINT_REJECTED')
        return 0 if qualified else 2
    except BaseException as exc:
        state.update(stage='failed_needs_review', error=type(exc).__name__+': '+str(exc), traceback=traceback.format_exc())
        w.atomic(out/'state.json', state)
        raise


if __name__ == '__main__':
    raise SystemExit(main())
