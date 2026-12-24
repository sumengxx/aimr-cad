"""Requalify a constrained native copy under current code while preserving historical lineage."""
import argparse
from pathlib import Path
import site
import sys
import traceback
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'src')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import artifacts,checkpoints as cp,compiler,reconstruction as r,sketch_definition as sd
from core import native_session_guard,native_feature_state as health,workflow_runner as w


def qualified_source_observation(expected, source_model, native_sha):
    """Require a complete sketch inventory; a partial constraint receipt is insufficient."""
    if not expected.get('qualified'):raise ValueError('QUALIFIED_NATIVE_SOURCE_BINDING_REQUIRED')
    native_health=expected.get('reopened_health') or expected.get('health')
    sketches=expected.get('reopened_sketches') or expected.get('sketches')
    if not native_health or not sketches or not native_health['healthy']:
        raise ValueError('COMPLETE_SOURCE_OBSERVATION_REQUIRED')
    expected_sha=expected.get('saved_sha256')
    if expected_sha is None:
        bindings={}
        for name,digest in expected.get('input_bindings',{}).items():
            key=Path(name).resolve()
            if key in bindings and bindings[key]!=digest:raise ValueError('CONFLICTING_SOURCE_OBSERVATION_BINDINGS')
            bindings[key]=digest
        expected_sha=bindings.get(Path(source_model).resolve())
    ids={f['id'] for f in native_health['features'] if f['type'] in ('ProfileFeature','3DProfileFeature')}
    if (expected_sha!=native_sha or Path(native_health['path']).resolve()!=Path(source_model).resolve()
            or len(sketches)!=len(ids) or {s['id'] for s in sketches}!=ids
            or any(s['status']!=3 for s in sketches)):
        raise ValueError('SOURCE_SKETCH_INVENTORY_OR_NATIVE_BINDING_MISMATCH')
    return native_health,sketches


def main():
    parser=argparse.ArgumentParser();parser.add_argument('plan');parser.add_argument('--native-pid',required=True,type=int);parser.add_argument('--output',required=True)
    args=parser.parse_args();plan_path=w.inside(ROOT,ROOT/args.plan);p=w.read(plan_path)
    bindings={str(plan_path):w.sha(plan_path),**p['input_bindings']}
    if any(w.sha(name)!=h for name,h in bindings.items()):raise ValueError('BOUND_INPUT_CHANGED')
    item=r.load_batch(p['target_batch'])['items'][0]
    if item['preflight_status']!='ready_for_native':raise ValueError('TARGET_REQUIREMENTS_NOT_READY')
    target=item['instruction'];target_plan=compiler.compile_plan(target)
    historical=artifacts.code_provenance(p['historical_sources'])
    parent_path=Path(p['parent_checkpoint']);parent_manifest=w.read(parent_path)
    if historical['runtime_source_sha256']!=parent_manifest['code_at_build']['runtime_source_sha256']:
        raise ValueError('HISTORICAL_RUNTIME_SNAPSHOT_MISMATCH')
    old=w.read(parent_path.parent/parent_manifest['files']['instruction']['path'])
    parent=cp.load_checkpoint(parent_path,old,compiler.compile_plan(old),historical)
    expected=w.read(p['source_state']);current=artifacts.code_provenance(ROOT)
    expected_health,expected_sketches=qualified_source_observation(expected,p['source_model'],w.sha(p['source_model']))
    out=w.inside(ROOT/'output/reconstruction',ROOT/args.output);out.mkdir(parents=True,exist_ok=False)
    state=dict(stage='preflight',started_at=w.now(),input_bindings=bindings,solver_calls=0,replacement_part_builds=0)
    w.atomic(out/'state.json',state);start=time.perf_counter()
    try:
        with native_session_guard.session(args.native_pid,visible=True,inputs=list(bindings),instruction=p) as (base,session_receipt):
            from bridge.sw_session import cast
            state['session_receipt']=str(session_receipt)
            model=cast(base.app.OpenDoc6(p['source_model'],1,3,'',0,0),'IModelDoc2')
            if model is None or Path(model.GetPathName()).resolve()!=Path(p['source_model']).resolve():raise RuntimeError('SOURCE_OPEN_MISMATCH')
            native_health=health.snapshot(model)
            sketches=[sd.observe(health.by_id(model,s['id'])) for s in expected_sketches]
            geometry=cp.snapshot(model)
            observed=r.observe(model,w.read(p['baseline_requirements']),audit=w.read(p['baseline_audit']),instruction=old)
            facts=dict(parent_geometry_matches=cp.geometry.compare_snapshots(parent['geometry'],geometry)['ok'],
                baseline_requirements_passed=observed['drawing_requirements']['ok'] and observed['drawing_audit']['geometry_verified'],
                native_feature_ids_retained=health.identities(native_health)==health.identities(expected_health) and native_health['healthy'],
                sketch_geometry_retained=all(sd.evaluate(a,b)['ok'] for a,b in zip(expected_sketches,sketches)),
                all_sketches_fully_defined=bool(sketches) and all(s['status']==3 for s in sketches))
            if not all(facts.values()):raise RuntimeError('ADOPTION_NATIVE_QUALIFICATION_FAILED')
            docs=[cast(d,'IModelDoc2') for d in base.app.GetDocuments() or ()]
            if len(docs)!=1 or Path(docs[0].GetPathName()).resolve()!=Path(p['source_model']).resolve():raise RuntimeError('FOREIGN_DOCUMENT_APPEARED')
            base.app.CloseDoc(model.GetTitle());facts['closed_without_saving']=True
            state.update(native_health=native_health,sketches=sketches,observed=observed,facts=facts)
        bindings[str(session_receipt)]=w.sha(session_receipt)
        receipt=dict(version=1,qualified=True,recorded_at=w.now(),source_native=p['source_model'],native_sha256=w.sha(p['source_model']),
            target_instruction_sha256=artifacts.instruction_hash(target),prefix_sha256=parent_manifest['completed_features_sha256'],
            current_runtime_sha256=current['runtime_source_sha256'],historical_runtime_sha256=historical['runtime_source_sha256'],
            parent_checkpoint=str(parent_path),parent_checkpoint_sha256=w.sha(parent_path),input_bindings=bindings,facts=facts)
        checkpoint=cp.write_adopted_checkpoint(out/'checkpoint',parent,target,target_plan,current,p['source_model'],geometry,receipt)
        cp.load_checkpoint(checkpoint,target,target_plan,current)
        state.update(stage='completed',qualified=True,checkpoint=str(checkpoint),finished_at=w.now(),elapsed_s=time.perf_counter()-start,documents_empty=True)
        w.atomic(out/'state.json',state);print('QUALIFIED_CHECKPOINT_ADOPTION_PASSED')
    except BaseException as exc:
        state.update(stage='failed_needs_review',error=type(exc).__name__+': '+str(exc),traceback=traceback.format_exc());w.atomic(out/'state.json',state);raise


if __name__=='__main__':main()
