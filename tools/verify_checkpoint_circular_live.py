"""Independent six-hole circular pattern and two fixed R2 fillets after suffix recovery."""
import json
import math
import site
import sys
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src')); site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
if hasattr(sys.stdout, 'reconfigure'): sys.stdout.reconfigure(line_buffering=True)
from bridge.sw_session import SWSession, cast
from core import api_functions as api, artifacts, artifact_geometry, builder, checkpoints, section_checks, thread_checks


def instruction():
    return {'version': '2.0', 'unit': 'mm', 'name': 'P3圆周阵列双R2恢复回归件',
            'review_reasons': ['独立回归件，不作为产品设计交付'], 'features': [
                {'id': 'F1', 'op': 'extrude', 'plane': 'front',
                 'profile': {'type': 'circle', 'cx': 0, 'cy': 0, 'r': 30}, 'depth': 12},
                {'id': 'H1', 'op': 'hole', 'on': 'F1.top', 'diameter': 5,
                 'positions': [[18, 0]], 'depth': 8, 'through': False},
                {'id': 'TH1', 'op': 'hole', 'on': 'F1.top', 'type': 'threaded', 'spec': 'M6',
                 'positions': [[0, 0]], 'depth': 8, 'thread_depth': 6, 'through': False},
                {'id': 'CP', 'op': 'pattern', 'type': 'circular', 'source': ['H1'],
                 'center': [0, 0], 'count': 6, 'angle': 360},
                {'id': 'TOP_R2', 'op': 'fillet', 'target': 'F1.top_edges', 'radius': 2,
                 'edge_kind': 'circle', 'expected_edges': 1},
                {'id': 'BOTTOM_R2', 'op': 'fillet', 'target': 'F1.bottom_edges', 'radius': 2,
                 'edge_kind': 'circle', 'expected_edges': 1}]}


def independent_checks(model):
    probes = []
    for index in range(6):
        angle = index*math.pi/3
        origin = [18*math.cos(angle), 18*math.sin(angle), -10]
        observation = section_checks.trace(model, origin, [0, 0, 1])
        ok = section_checks.compare_intervals(observation['material_intervals_mm'], [[10, 14]], .001)
        probes.append({'hole_index': index, 'origin_mm': origin, 'ok': ok, 'observation': observation})
    if not all(row['ok'] for row in probes): raise RuntimeError('Six independent blind-hole probes failed')
    threads = thread_checks.scan(model)
    if not threads['complete'] or len(threads['threads']) != 1: raise RuntimeError('M6 readback unavailable')
    thread = threads['threads'][0]
    if abs(thread['diameter_mm']-6) > 1e-6 or abs(thread['depth_mm']-6) > 1e-6:
        raise RuntimeError('M6 specification or effective depth differs')
    fillets = []
    for fid in ('TOP_R2', 'BOTTOM_R2'):
        feature = cast(cast(model, 'IPartDoc').FeatureByName(fid), 'IFeature')
        data = cast(feature.GetDefinition(), 'ISimpleFilletFeatureData2') if feature else None
        if data is None or abs(data.DefaultRadius*1000-2) > 1e-6 or data.GetEdgeCount() != 1:
            raise RuntimeError('Fixed R2 radius or edge count differs: '+fid)
        fillets.append({'id': fid, 'radius_mm': data.DefaultRadius*1000, 'edge_count': data.GetEdgeCount()})
    tori = []
    for body in cast(model, 'IPartDoc').GetBodies2(0, False) or ():
        for face in cast(body, 'IBody2').GetFaces() or ():
            surface = cast(cast(face, 'IFace2').GetSurface(), 'ISurface')
            if surface.IsTorus(): tori.append(list(surface.TorusParams))
    if (len(tori) != 2 or any(abs(p[6]*1000-28) > .001 or abs(p[7]*1000-2) > .001 for p in tori)
            or sorted(round(p[2]*1000, 3) for p in tori) != [2., 10.]):
        raise RuntimeError('Actual R2 toroidal faces differ: '+str(tori))
    unfilleted_volume = math.pi*(30**2*12-7*2.5**2*8)*1e-9
    volume = api.volume_m3(model)
    if volume is None or unfilleted_volume-volume < 1e-10:
        raise RuntimeError('Fillets did not remove measurable corner material')
    return {'six_hole_probes': probes, 'thread_observation': threads, 'fillets': fillets,
            'tori_parameters_si': tori, 'unfilleted_analytic_volume_m3': unfilleted_volume,
            'actual_volume_m3': volume, 'fillet_removed_volume_mm3': (unfilleted_volume-volume)*1e9}


def main():
    output = ROOT/'output/p3_circular_recovery'/uuid4().hex[:12]
    recipe = instruction(); session = SWSession(visible=True)
    active = cast(session.app.ActiveDoc, 'IModelDoc2'); active_title = active.GetTitle() if active else None
    original_pattern, original_step = api.circular_pattern, builder._step
    injected = []; steps = []
    def fail_pattern(*args, **kwargs):
        injected.append(True); raise RuntimeError('P3_INJECTED_CIRCULAR_PATTERN_FAILURE')
    try:
        api.circular_pattern = fail_pattern
        try:
            failed = builder.build(recipe, session=session, out_dir=output)
            if not injected or failed['delivery_status'] != 'failed':
                raise RuntimeError('Injected circular failure not rejected')
        finally:
            api.circular_pattern = original_pattern; session.close_current()
        candidates = [path for path in (output/'_checkpoints').rglob('checkpoint.json')
                      if json.loads(path.read_text(encoding='utf-8'))['label'] == 'before_CP']
        if len(candidates) != 1: raise RuntimeError('Circular pattern prefix checkpoint missing')
        checkpoint = candidates[0]; before_hash = artifacts.sha256_file(checkpoint.parent/'model.sldprt')
        def trace(model, name, fn):
            steps.append(name); return original_step(model, name, fn)
        builder._step = trace
        resumed = builder.build(recipe, session=session, out_dir=output, resume_from=checkpoint)
        if any('/'+fid+' ' in step for fid in ('F1', 'H1', 'TH1') for step in steps):
            raise RuntimeError('Protected prefix was rebuilt')
        if not resumed['validation']['ok']: raise RuntimeError('Recovered validation failed')
        resumed_checks = independent_checks(session.model); state = checkpoints.snapshot(session.model)
        session.close_current(); builder._step = original_step
        fresh = builder.build(recipe, session=session, out_dir=output)
        if not fresh['validation']['ok']: raise RuntimeError('Fresh validation failed')
        fresh_checks = independent_checks(session.model)
        comparison = artifact_geometry.compare_snapshots(state, checkpoints.snapshot(session.model))
        if not comparison['ok']: raise RuntimeError('Recovered and fresh geometries differ')
        if artifacts.sha256_file(checkpoint.parent/'model.sldprt') != before_hash:
            raise RuntimeError('Original checkpoint changed')
        evidence = {'ok': True, 'checkpoint': str(checkpoint), 'source_checkpoint_unchanged': True,
                    'protected_prefix': resumed['resumed_from']['completed_ids'], 'resumed_steps': steps,
                    'comparison_with_fresh_build': comparison, 'resumed_independent_checks': resumed_checks,
                    'fresh_independent_checks': fresh_checks,
                    'resumed_report': str(Path(resumed['artifact_dir'])/'build_report.json'),
                    'fresh_report': str(Path(fresh['artifact_dir'])/'build_report.json'),
                    'code_at_verification': artifacts.code_provenance(),
                    'scope': 'Six blind holes, circular pattern, M6 annotation and two selected outer-circle R2 fillets'}
        path = output/'recovery_evidence.json'
        path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        print(json.dumps({k: v for k, v in evidence.items() if k not in ('resumed_independent_checks', 'fresh_independent_checks')}, ensure_ascii=False, indent=2))
        print('圆周阵列恢复证据:', path)
    finally:
        api.circular_pattern = original_pattern; builder._step = original_step
        session.close_current()
        if active_title: session.app.ActivateDoc3(active_title, False, 0, 0)


if __name__ == '__main__': main()
