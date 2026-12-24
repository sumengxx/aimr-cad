"""Continue the verified PackAndGo copy; never rebuild the source six-bar."""
import argparse
import json
import math
import os
from pathlib import Path
import shutil
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'src'), str(ROOT/'tools')]
import build_six_bar_press_live as b
from core import teaching_six_bar as design
from core.native_feature_state import snapshot, identities, features
from assembly.session import AssemblySession
from bridge.sw_session import SWSession, cast
from probe_motion_live import processes

w = b.w; api = b.api
OUT = ROOT/'output/motion_practice/teaching_six_bar_20261030'
NATIVE = OUT/'native'; ASM = NATIVE/'teaching_six_bar.sldasm'
PENDING = ROOT/'output/assembly_reconstruction/native_call_pending.json'
ORIGINAL = ROOT/'output/motion_practice/six_bar_press_20261030'
BASE_PARTS = ('ground', 'left', 'handle', 'right', 'rod', 'ram')
NEW_PARTS = ('disc_18', 'disc_10', 'disc_12', 'screw_m3x8', 'grip', 'hand_envelope')
b.OUT = OUT; b.NATIVE = NATIVE; b.ASM = ASM


def boss(model, profile, depth, start, name):
    feature = api.extrude_profile_at(model, 'front', profile, depth, start)
    feature.Name = name; api.rebuild(model)
    return feature


def cut(model, profile, depth, start, name):
    feature = api.cut_profile_from_plane(model, 'front', profile, depth_mm=depth, start_mm=start)
    feature.Name = name; api.rebuild(model)
    return feature


def depth(model, name, before, after):
    feature = cast(cast(model, 'IPartDoc').FeatureByName(name), 'IFeature')
    if feature is None or feature.GetTypeName2() not in ('Boss', 'Extrusion', 'ICE'):
        raise RuntimeError('EXISTING_BOSS_REQUIRED: '+name)
    definition = cast(feature.GetDefinition(), 'IExtrudeFeatureData2')
    if not definition.IsBossFeature():
        raise RuntimeError('EXTRUSION_IS_NOT_A_BOSS: '+name)
    if abs(definition.GetDepth(True)*1000-before) > 1e-6 or not definition.AccessSelections(model, None):
        raise RuntimeError('DEPTH_BASELINE_MISMATCH: '+name)
    try:
        definition.SetDepth(True, after/1000)
        if not feature.ModifyDefinition(definition, model, None):
            raise RuntimeError('MODIFY_DEFINITION_FAILED: '+name)
    finally:
        definition.ReleaseSelectionAccess()
    api.rebuild(model)
    actual = cast(feature.GetDefinition(), 'IExtrudeFeatureData2').GetDepth(True)*1000
    if abs(actual-after) > 1e-6:
        raise RuntimeError('DEPTH_READBACK_FAILED: '+name)
    return dict(feature=name, native_id=feature.GetID(), before_mm=before, after_mm=actual)


def suppress(model, name):
    feature = cast(cast(model, 'IPartDoc').FeatureByName(name), 'IFeature')
    if feature is None or not feature.SetSuppression2(0, 2, None):
        raise RuntimeError('SUPPRESS_FAILED: '+name)
    api.rebuild(model)


def tap(model, x, tip, name):
    cut(model, b.circle(x, 0, 1.25), 9, tip, name+'_TapDrill_D2_5_Depth9')
    edges = []
    for raw_body in cast(model, 'IPartDoc').GetBodies2(0, False) or ():
        for raw in cast(raw_body, 'IBody2').GetEdges() or ():
            edge = cast(raw, 'IEdge'); curve = cast(edge.GetCurve(), 'ICurve')
            if curve.IsCircle():
                params = list(curve.CircleParams)
                if max(abs(params[0]*1000-x), abs(params[1]*1000), abs(params[2]*1000-tip), abs(params[6]*1000-1.25)) < 1e-5:
                    edges.append(edge)
    if len(edges) != 1:
        raise RuntimeError('UNIQUE_TAP_ENTRY_EDGE_REQUIRED: '+str((name, len(edges))))
    model.ClearSelection2(True)
    if not cast(edges[0], 'IEntity').Select2(False, 0):
        raise RuntimeError('TAP_ENTRY_SELECTION_FAILED')
    feature = cast(model.FeatureManager, 'IFeatureManager').InsertCosmeticThread3(4, 'Machined', 'M3', .003, 0, .008, 'M3')
    if feature is None:
        raise RuntimeError('COSMETIC_THREAD_FAILED: '+name)
    feature = cast(feature, 'IFeature'); feature.Name = name+'_M3_Depth8'
    data = cast(feature.GetDefinition(), 'ICosmeticThreadFeatureData')
    result = dict(name=name, diameter_mm=data.Diameter*1000, depth_mm=data.BlindDepth*1000,
                  callout=data.ThreadCallout, standard=data.Standard, feature_type=feature.GetTypeName2())
    if abs(result['diameter_mm']-3) > 1e-6 or abs(result['depth_mm']-8) > 1e-6:
        raise RuntimeError('THREAD_READBACK_FAILED: '+str(result))
    model.ClearSelection2(True); api.rebuild(model)
    return result


def modify(model, name):
    changes = []; threads = []
    if name == 'ground':
        suppress(model, 'HandleGripClearance'); suppress(model, 'BaseFoot')
        boss(model, b.rect(-250, -75, 540, 50), 10, -50, 'LowerBackExtension')
        boss(model, b.rect(-250, -75, 540, 15), 60, -40, 'LowerTeachingFoot')
        for label, x, old, length in [('A', 0, 16, 10), ('D', 240, 40, 34)]:
            changes.append(depth(model, 'LeftPivot_A' if label == 'A' else 'RightPivot_D', old, old+.2))
            boss(model, b.circle(x, 0, 10), length, -40, 'Shoulder_'+label)
            threads.append(tap(model, x, -40+old+.2, 'Pivot_'+label))
    elif name == 'left':
        changes.append(depth(model, 'Pin_P', 16, 12.2))
        boss(model, b.circle(240, 0, 5), 6, -24, 'Shoulder_P')
        threads.append(tap(model, 240, -11.8, 'Pivot_P'))
    elif name == 'handle':
        for label, x, old, length, shoulder in [('C', 270, 15, 12.2, 6), ('Q', 243, 26, 24.2, 18)]:
            changes.append(depth(model, 'Pin_'+label, old, length))
            boss(model, b.circle(x, 0, 5), shoulder, -12, 'Shoulder_'+label)
            threads.append(tap(model, x, -12+length, 'Pivot_'+label))
        boss(model, b.circle(0, 0, 5), 62, -12, 'GripStandoff')
        boss(model, b.circle(0, 0, 4), 55.2, 50, 'GripShaft')
        threads.append(tap(model, 0, 105.2, 'Grip'))
    elif name == 'right':
        suppress(model, 'PinQ_Clearance')
        cut(model, b.rect(225, 3, 20, 6), 6, 0, 'ShoulderQ_Clearance')
    elif name == 'rod':
        changes.append(depth(model, 'Pin_E', 18, 16.2))
        boss(model, b.circle(160, 0, 5), 6, 12, 'Shoulder_E')
        threads.append(tap(model, 160, 28.2, 'Pivot_E'))
    return dict(depth_edits=changes, cosmetic_threads=threads)


def create(model, name):
    if name.startswith('disc_'):
        radius = float(name.split('_')[1])/2
        boss(model, b.circle(0, 0, radius), 1, 0, 'RetainingDisc')
        cut(model, b.circle(0, 0, 1.7), 1, 1, 'M3_Clearance_D3_4')
    elif name == 'screw_m3x8':
        boss(model, b.circle(0, 0, 1.5), 8, -8, 'M3_NominalThreadEnvelope_L8')
        boss(model, b.circle(0, 0, 2.75), 2, 0, 'DIN7984_M3_NominalHead')
        radius = 2/math.sqrt(3)
        polygon = dict(type='polygon', points=[[radius*math.cos(i*math.pi/3), radius*math.sin(i*math.pi/3)] for i in range(6)])
        cut(model, polygon, 1.5, 2, 'HexSocket_AF2_Depth1_5')
    elif name == 'grip':
        boss(model, b.circle(0, 0, 12.5), 55, 0, 'Grip_OD25_L55')
        cut(model, b.circle(0, 0, 4.1), 55, 55, 'Grip_Bore_D8_2')
    elif name == 'hand_envelope':
        boss(model, b.circle(0, 0, 30), 65, 0, 'ReferenceHand_R30_L65_NotInBOM')
    else:
        raise KeyError(name)


def inspect_part(model, name):
    expected = design.volume(name, b.volume(name) if name in BASE_PARTS else None)
    actual = api.volume_m3(model)*1e9; health = snapshot(model)
    bodies = list(cast(model, 'IPartDoc').GetBodies2(0, False) or ())
    checks = [cast(body, 'IBody2').Check2() for body in bodies]
    if len(bodies) != 1 or checks != [0] or abs(actual-expected) > .05 or not health['healthy']:
        raise RuntimeError('PART_REJECTED: '+str((name, actual, expected, checks, health['healthy'])))
    return dict(volume_mm3=actual, expected_mm3=expected, body_checks=checks, health=health)


def part(base, name, state):
    files = {file.stem.lower(): file for file in NATIVE.iterdir() if file.suffix.lower() == '.sldprt'}
    path = files.get(name, NATIVE/(name+'.sldprt')); previous = state['parts'].get(name)
    if previous:
        if w.sha(path) != previous['sha256']:
            raise RuntimeError('COMMITTED_PART_CHANGED: '+name)
        return
    before = None
    if name in BASE_PARTS:
        expected = {key.lower(): value for key, value in w.read(ORIGINAL/'FINAL_RECEIPT.json')['native_files'].items()}[name+'.sldprt']
        if w.sha(path) != expected:
            raise RuntimeError('ORIGINAL_COPY_PART_BINDING_CHANGED: '+name)
        model = cast(base.app.OpenDoc6(str(path), 1, 1, '', 0, 0), 'IModelDoc2')
        before = snapshot(model); details = modify(model, name)
    elif path.exists():
        model = cast(base.app.OpenDoc6(str(path), 1, 1, '', 0, 0), 'IModelDoc2'); details = dict(reused_saved_compatible=True)
    else:
        model = base.new_part(); base.exercise_unsaved_title = model.GetTitle()
        create(model, name); details = dict(created_native=True)
    inspection = inspect_part(model, name)
    if before and not set(identities(before)).issubset(identities(inspection['health'])):
        raise RuntimeError('ORIGINAL_FEATURE_IDENTITY_LOST: '+name)
    if name != 'ram':
        saved = model.SaveAs4(str(path), 0, 1, 0, 0)
        if not (saved[0] if isinstance(saved, (tuple, list)) else saved) or not path.is_file():
            raise RuntimeError('PART_SAVE_FAILED: '+name)
    base.exercise_unsaved_title = None; title = model.GetTitle(); base.app.CloseDoc(title)
    digest = w.sha(path)
    model = cast(base.app.OpenDoc6(str(path), 1, 3, '', 0, 0), 'IModelDoc2')
    reopened = inspect_part(model, name); base.app.CloseDoc(model.GetTitle())
    if w.sha(path) != digest:
        raise RuntimeError('READONLY_REOPEN_CHANGED: '+name)
    state['parts'][name] = dict(path=str(path), sha256=digest, details=details,
                              original_feature_ids_preserved=before is not None, reopened=reopened)
    w.atomic(OUT/'engineering_state.json', state); print('PART '+name, flush=True)


def mate_rows(model):
    rows = []
    for feature in features(model):
        kind = feature.GetTypeName2()
        if kind.startswith('Mate') and kind not in ('MateGroup', 'MateReferenceGroup'):
            mate = cast(feature.GetSpecificFeature2(), 'IMate2')
            if mate is None:
                continue
            refs = [cast(cast(mate.MateEntity(i), 'IMateEntity2').ReferenceComponent, 'IComponent2').Name2
                    for i in range(mate.GetMateEntityCount())]
            rows.append(dict(id=feature.GetID(), name=feature.Name, type=mate.Type, components=refs))
    return rows


def inspect_assembly(app, model, aliases):
    actual = {cast(raw, 'IComponent2').Name2: cast(raw, 'IComponent2') for raw in cast(model, 'IAssemblyDoc').GetComponents(True) or ()}
    if set(actual) != set(aliases.values()) or len(actual) != 21:
        raise RuntimeError('COMPONENT_INSTANCE_SET_MISMATCH')
    health = snapshot(model); mates = mate_rows(model)
    if not health['healthy'] or len(mates) != 27 or sum(row['type'] == 16 for row in mates) != 15:
        raise RuntimeError('ASSEMBLY_MATE_HEALTH_REJECTED: '+str((health['healthy'], len(mates))))
    for alias, spec in design.attachments().items():
        pair = sorted([aliases[alias], aliases[spec['parent']]])
        if sum(row['type'] == 16 and sorted(row['components']) == pair for row in mates) != 1:
            raise RuntimeError('LOCK_PARENT_MISMATCH: '+alias)
    expected = design.pose(0, b.P, include_hand=False); max_error = 0.
    for alias, name in aliases.items():
        c = actual[name]; pose = expected['transforms'][alias]
        if c.IsFixed() != (alias == 'ground') or Path(c.GetPathName()).resolve().parent != NATIVE:
            raise RuntimeError('COMPONENT_FIXED_OR_REFERENCE_INVALID: '+alias)
        xyz = b.world(app, c, [0., 0., 0.]); wanted = [pose['x_m'], pose['y_m'], pose['z_m']]
        max_error = max(max_error, math.dist(xyz, wanted)*1000)
    if max_error > .02:
        raise RuntimeError('ASSEMBLY_ATTACHMENT_POSITION_REJECTED: '+str(max_error))
    return dict(health=health, mates=mates, component_instances=aliases, max_origin_error_mm=max_error)


def assemble(base, state):
    before = w.sha(ASM); model = cast(base.app.OpenDoc6(str(ASM), 2, 1, '', 0, 0), 'IModelDoc2')
    old = snapshot(model); cs = b.components(model)
    if len(cs) != 6:
        if 'assembly' not in state:
            raise RuntimeError('ASSEMBLY_ALREADY_EDITED_WITHOUT_CHECKPOINT')
        return
    a = AssemblySession(base_session=base); a.model = model; a.assembly = cast(model, 'IAssemblyDoc')
    aliases = {name: c.Name2 for name, c in cs.items()}; poses = design.pose(0, b.P, include_hand=False)
    for alias, spec in design.attachments().items():
        c = cast(a.add_component(str(NATIVE/(spec['part']+'.sldprt'))), 'IComponent2')
        a.clear_selection(); c.Select4(False, None, False); a.assembly.UnfixComponent()
        p = poses['transforms'][alias]
        b.transform(base.app, c, p['angle_rad'], [p['x_m'], p['y_m'], p['z_m']])
        a.lock_components(cs[spec['parent']], c); cs[alias] = c; aliases[alias] = c.Name2
        print('ATTACH '+alias, flush=True)
    api.rebuild(model); inspection = inspect_assembly(base.app, model, aliases)
    if not set(identities(old)).issubset(identities(inspection['health'])):
        raise RuntimeError('ORIGINAL_ASSEMBLY_FEATURE_IDS_LOST')
    if not a.save(ASM)[0]:
        raise RuntimeError('ASSEMBLY_SAVE_FAILED')
    state['assembly'] = dict(path=str(ASM), before_sha256=before, sha256=w.sha(ASM), inspection=inspection)
    w.atomic(OUT/'engineering_state.json', state); b.close_own(base.app)
    digest = w.sha(ASM); model = cast(base.app.OpenDoc6(str(ASM), 2, 3, '', 0, 0), 'IModelDoc2')
    state['assembly']['reopened'] = inspect_assembly(base.app, model, aliases)
    model.ShowNamedView2('*Isometric', 7); model.ViewZoomtofit2()
    from build_m4_cases_live import preview
    preview(model, OUT/'teaching_assembly.png'); b.close_own(base.app)
    if w.sha(ASM) != digest:
        raise RuntimeError('ASSEMBLY_READONLY_HASH_CHANGED')


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--native-pid', type=int, required=True); args = parser.parse_args()
    state_path = OUT/'engineering_state.json'
    state = w.read(state_path) if state_path.exists() else dict(parts={}, started_at=w.now())
    for key in ('error', 'traceback', 'cleanup_error', 'guard_retained'):
        state.pop(key, None)
    state.update(stage='preflight', native_pid=args.native_pid, calculate_calls=0, motion_api_calls=0)
    base = None; owned = False; frozen = w.sources(); parameter_sha = w.sha(b.PLAN)
    design.pose(0, b.P)
    original = w.read(ORIGINAL/'FINAL_RECEIPT.json')['native_files']
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            require_clear(ROOT)
            if PENDING.exists():
                raise RuntimeError('ASSEMBLY_GUARD_ACTIVE')
            rows = processes(); state['processes_before'] = rows
            if [r['ProcessId'] for r in rows if r['Name'].lower() == 'sldworks.exe'] != [args.native_pid]:
                raise RuntimeError('EXACT_PID_REQUIRED')
            if any(r['Name'].lower() not in ('sldworks.exe', 'python.exe') or r['Name'].lower() == 'python.exe' and r['ProcessId'] != os.getpid() for r in rows):
                raise RuntimeError('OTHER_WORKER_OR_SOLVER')
            try:
                base = SWSession.attach_existing(args.native_pid, visible=True)
            except Exception:
                from win32com.client import Dispatch
                app = cast(Dispatch('SldWorks.Application'), 'ISldWorks')
                if app.GetProcessID() != args.native_pid:
                    raise RuntimeError('COM_PID_MISMATCH')
                base = SWSession(visible=True, app=app)
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:
                raise RuntimeError('IDLE_SESSION_REQUIRED')
            baseline = OUT/'pack_checkpoint'
            if not baseline.exists():
                baseline.mkdir()
                for file in NATIVE.iterdir():
                    if file.suffix.lower() in ('.sldasm', '.sldprt'):
                        shutil.copyfile(file, baseline/file.name)
            with PENDING.open('x', encoding='utf-8') as f:
                json.dump(dict(worker=__file__, pid=args.native_pid, client_pid=os.getpid(), phase='teaching_engineering', run=str(OUT)), f)
            owned = True; w.atomic(OUT/'engineering_source_binding.json', dict(sources=frozen, parameters=parameter_sha))
            state['stage'] = 'editing_native_parts'; w.atomic(state_path, state)
            for name in BASE_PARTS+NEW_PARTS:
                part(base, name, state)
            state['stage'] = 'assembling_hardware'; w.atomic(state_path, state); assemble(base, state)
            b.close_own(base.app)
            if base.app.GetDocuments() or base.app.ActiveDoc is not None or w.sources() != frozen or w.sha(b.PLAN) != parameter_sha:
                raise RuntimeError('SESSION_OR_FROZEN_SOURCE_CHANGED')
            if any(w.sha(ORIGINAL/'native'/name) != digest for name, digest in original.items()):
                raise RuntimeError('ORIGINAL_SOURCE_NATIVE_CHANGED')
            state.update(stage='completed_teaching_native_geometry', finished_at=w.now(), guard_retained=False)
            PENDING.rename(OUT/('engineering_completed_'+str(time.time_ns())+'.json')); owned = False
            w.atomic(state_path, state); print(json.dumps(dict(stage=state['stage'], parts=len(state['parts']), components=21, mates=27)), flush=True)
            return 0
    except Exception as ex:
        state.update(stage='needs_review', error=str(ex), traceback=traceback.format_exc())
        try:
            if owned and base is not None:
                if getattr(base, 'exercise_unsaved_title', None):
                    base.app.CloseDoc(base.exercise_unsaved_title)
                b.close_own(base.app)
                if not base.app.GetDocuments() and base.app.ActiveDoc is None:
                    PENDING.rename(OUT/('engineering_failed_returned_closed_'+str(time.time_ns())+'.json')); owned = False
        except Exception as cleanup:
            state['cleanup_error'] = str(cleanup)
        state['guard_retained'] = owned; w.atomic(state_path, state); print(state['traceback'], flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
