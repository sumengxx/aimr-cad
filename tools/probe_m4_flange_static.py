"""Bounded M4 flange static benchmark probe.

Scope: C01/C02/C03 housing+shaft, synthetic steel, fixed housing base,
shaft-bore no-penetration contact, radial force at the shaft tip.
This is a controlled benchmark, not a customer engineering case.

Modes:
  --setup-only : create study/material/contact/restraint/force, read back, close.
  default      : setup + mesh + one synchronous solve + results.
"""
import argparse
import math
import os
import shutil
import site
import sys
import time
import traceback
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
site.addsitedir(str(ROOT / 'output/p1_runtime/pywin32'))
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]

from bridge.sw_session import SWSession, cast  # noqa: E402
from core import workflow_runner as w  # noqa: E402
from core import api_functions as api  # noqa: E402
from simulation import runtime as sim  # noqa: E402
from simulation.assembly_static import array  # noqa: E402
from simulation.static_benchmark import array_result  # noqa: E402

MAT = {'id': 'M4_synthetic_steel', 'E_Pa': 2e11, 'nu': .3,
       'density_kg_m3': 7800., 'yield_Pa': 2.5e8}
SRC_BASE = ROOT / 'deliverables/m4_case_design_20261026'
M3_GUARD = ROOT / 'output/m3_bolt_probe/native_call_pending.json'
M4_GUARD = ROOT / 'output/m4_sim/native_call_pending.json'


def require_clear():
    if M3_GUARD.exists():
        raise RuntimeError('M3_NATIVE_GUARD_PENDING: ' + str(M3_GUARD))
    if M4_GUARD.exists():
        raise RuntimeError('M4_NATIVE_GUARD_PENDING: ' + str(M4_GUARD))


def mark_pending(folder, pid):
    M4_GUARD.parent.mkdir(parents=True, exist_ok=True)
    with M4_GUARD.open('x', encoding='utf-8') as stream:
        import json
        json.dump({'review': str(folder), 'token': folder.name, 'native_pid': pid,
                   'worker_pid': os.getpid(), 'recorded_at': w.now(),
                   'server_call_cancelled': False}, stream, ensure_ascii=False, indent=2)


def archive_guard(folder, name):
    if M4_GUARD.exists():
        M4_GUARD.rename(folder / name)


def object_error(raw):
    if not isinstance(raw, (tuple, list)) or len(raw) != 2 or type(raw[1]) is not int:
        raise RuntimeError('COM_OBJECT_ERROR')
    if raw[1] != 0 or raw[0] is None:
        raise RuntimeError(f'COM_CALL_FAILED: {raw[1]}')
    return raw[0]


def face_rows(component):
    rows = []
    for braw in cast(component.GetModelDoc2(), 'IPartDoc').GetBodies2(0, False):
        for fraw in cast(braw, 'IBody2').GetFaces():
            face = cast(fraw, 'IFace2')
            surface = cast(face.GetSurface(), 'ISurface')
            row = {'face': face, 'area': face.GetArea(), 'box': list(face.GetBox()),
                   'normal': list(face.Normal), 'plane': surface.IsPlane(),
                   'cylinder': surface.IsCylinder(),
                   'mapped': component.GetCorrespondingEntity(face)}
            if row['cylinder']:
                row['cyl'] = list(surface.CylinderParams)
            rows.append(row)
    return rows


def pick(rows, predicate, label):
    found = [r for r in rows if predicate(r)]
    if len(found) != 1:
        raise RuntimeError(f'{label}_COUNT: {len(found)}')
    return found[0]


def pick_faces(housing, shaft):
    h = face_rows(housing)
    s = face_rows(shaft)
    bottom = pick(h, lambda r: r['plane'] and r['normal'][2] < -.99
                  and abs(r['box'][2]) < 1e-9 and r['area'] > 1e-3, 'HOUSING_BOTTOM')
    bore = pick(h, lambda r: r['cylinder']
                and abs(r['cyl'][6] - .007) < 1e-6
                and abs(r['cyl'][5]) > .99, 'HOUSING_BORE')
    outer = pick(s, lambda r: r['cylinder']
                 and abs(r['cyl'][6] - .0069) < 1e-6
                 and abs(r['cyl'][5]) > .99, 'SHAFT_OUTER')
    top = pick(s, lambda r: r['plane'] and r['normal'][2] > .99
               and abs(r['box'][2] - .05) < 1e-9, 'SHAFT_TOP')
    return {'housing_bottom': bottom, 'bore': bore,
            'shaft_outer': outer, 'shaft_top': top}


def assign_materials(study):
    manager = sim.cast(study.SolidManager, 'ICWSolidManager')
    out = {}
    for index in range(manager.ComponentCount):
        comp = sim.cast(object_error(manager.GetComponentAt(index, 0)), 'ICWSolidComponent')
        name = str(comp.ComponentName)
        key = 'housing' if 'housing' in name.lower() else ('shaft' if 'shaft' in name.lower() else None)
        if key is None or key in out:
            raise RuntimeError('SIM_COMPONENT_IDENTITY: ' + name)
        body = sim.cast(object_error(comp.GetSolidBodyAt(0, 0)), 'ICWSolidBody')
        material = sim.cast(body.GetDefaultMaterial(), 'ICWMaterial')
        material.MaterialName = MAT['id']
        material.MaterialUnits = 0
        material.ModelType = 0
        for key_name, value in {'EX': MAT['E_Pa'], 'NUXY': MAT['nu'],
                                'DENS': MAT['density_kg_m3'],
                                'SIGYLD': MAT['yield_Pa']}.items():
            material.SetPropertyByName2(key_name, value, False)
        body.SetSolidBodyMaterial(material)
        actual = sim.cast(body.GetSolidBodyMaterial(), 'ICWMaterial')
        props = {}
        for key_name, value in {'EX': MAT['E_Pa'], 'NUXY': MAT['nu'],
                                'DENS': MAT['density_kg_m3'],
                                'SIGYLD': MAT['yield_Pa']}.items():
            raw = actual.GetPropertyByName2(0, key_name, False)
            if not isinstance(raw, (tuple, list)) or len(raw) != 2:
                raise RuntimeError('MATERIAL_READBACK')
            if abs(float(raw[0]) - value) > max(abs(value) * 1e-8, 1e-12):
                raise RuntimeError('MATERIAL_VALUE')
            props[key_name] = float(raw[0])
        out[key] = {'sim_name': name, 'properties': props}
    if set(out) != {'housing', 'shaft'}:
        raise RuntimeError(f'MATERIAL_COMPONENTS: {sorted(out)}')
    return out


def delete_global(cm):
    names = []
    for i in range(cm.ContactComponentCount):
        cc = sim.cast(cm.GetContactComponentAt(i), 'ICWContactComponent')
        if cc.GlobalContact2 is True:
            names.append(cc.ContactName)
    if len(names) != 1:
        raise RuntimeError(f'GLOBAL_CONTACT: {names}')
    cm.DeleteContactComponent(names[0])
    return {'deleted': names[0], 'remaining': cm.ContactComponentCount}


def setup_study(study, faces, plane, args):
    mat = assign_materials(study)
    cm = sim.cast(study.ContactManager, 'ICWContactManager')
    global_delete = delete_global(cm)
    bonded = args.joint == 'bonded'
    contact_type = 1 if bonded else 0
    contact_option = 2 if bonded else 1
    contact = sim.cast(object_error(cm.CreateContactSet(
        contact_type, array([faces['shaft_outer']['mapped']]),
        array([faces['bore']['mapped']]), 0)), 'ICWContactSet')
    contact.ContactSetBeginEdit()
    contact.Options = contact_option
    contact.IncludeFriction2 = (not bonded and args.friction > 0)
    contact.FrictionValue = 0. if bonded else args.friction
    contact_code = contact.ContactSetEndEdit()
    if contact_code != 0:
        raise RuntimeError(f'CONTACT_END_EDIT: {contact_code}')

    lm = sim.cast(study.LoadsAndRestraintsManager, 'ICWLoadsAndRestraintsManager')
    fixed = sim.cast(object_error(lm.AddRestraint(
        0, array([faces['housing_bottom']['mapped']]), None, 0)), 'ICWRestraint')
    force = sim.cast(object_error(lm.AddForce(
        0, array([faces['shaft_top']['mapped']]), plane, 0)), 'ICWForce')
    force.Unit = 0
    force.ForceType = 0
    force.ForceBeginEdit()
    force.SetForceComponentValues2(True, True, True, args.load, 0., 0.)
    force_code = force.ForceEndEdit()
    force_values = list(force.GetForceComponentValues2(False, False, False, 0., 0., 0.))
    if force_code not in (0, None):
        raise RuntimeError(f'FORCE_END_EDIT: {force_code}')
    return {
        'materials': mat,
        'global_contact_deleted': global_delete,
        'contact': {'type': contact.ContactSetType, 'option': contact.Options,
                    'friction': contact.IncludeFriction2,
                    'friction_value': contact.FrictionValue,
                    'joint_model': args.joint,
                    'state': contact.State, 'end_code': contact_code},
        'fixed': {'type': fixed.RestraintType},
        'force': {'type': force.ForceType, 'unit': force.Unit,
                  'components_raw': force_values, 'end_code': force_code},
    }


def configure_options(study, folder, args):
    opt = sim.cast(study.StaticStudyOptions, 'ICWStaticStudyOptions')
    opt.SolverType = 2
    opt.UseSoftSpring2 = True
    opt.UseInertialRelief2 = False
    opt.LargeDisplacement2 = False
    opt.NoPenetration2 = True
    opt.ContactPenaltyStiffnessScaleFactor = 1.
    opt.ResultFolder = str(folder)
    mesh = sim.cast(study.Mesh, 'ICWMesh')
    mesh.Quality = 1
    mesh.MesherType = 0
    mesh.JacobianPoints = 16
    return opt, mesh


def run(args):
    require_clear()
    case = str(args.case).upper()
    if case not in ('C01', 'C02', 'C03'):
        raise ValueError('CASE')
    src = SRC_BASE / case
    files = ('fixture.sldasm', 'housing.sldprt', 'shaft.sldprt')
    if not all((src / n).is_file() for n in files):
        raise RuntimeError('M4_CASE_FILES_MISSING')

    base = ROOT / 'output/m4_sim'
    base.mkdir(parents=True, exist_ok=True)
    folder = base / uuid4().hex[:12]
    folder.mkdir()
    copy = folder / 'input_copy'
    copy.mkdir()
    for name in files:
        shutil.copy2(src / name, copy / name)
    shutil.copy2(__file__, folder / 'probe_source.py')
    sources = w.sources()
    sources['tools/probe_m4_flange_static.py'] = w.sha(__file__)
    w.atomic(folder / 'sources.json', sources)
    plan = {'created_at': w.now(), 'scope': 'controlled_simulation_benchmark',
            'accepted': False, 'case': case, 'mesh_mm': args.mesh,
            'load_N': args.load, 'joint_model': args.joint,
            'friction': args.friction, 'material': MAT, 'source': str(src),
            'copy_sha256': {n: w.sha(copy / n) for n in files},
            'sources_digest': w.digest(sources)}
    w.atomic(folder / 'plan.json', plan)
    data = {'scope': 'controlled_simulation_benchmark', 'accepted': False,
            'started_at': w.now(), 'arguments': vars(args), 'case': case,
            'joint_model': args.joint, 'friction': args.friction,
            'material': MAT, 'source': str(src),
            'copy_sha256': plan['copy_sha256'], 'source_sha256': w.sha(__file__),
            'sources_digest': plan['sources_digest'], 'stage': 'created'}
    w.atomic(folder / 'evidence.json', data)
    print('EVIDENCE', folder, flush=True)

    session = None
    solver_started = False
    allowed = {str((copy / n).resolve()).lower() for n in files}
    try:
        session = SWSession.attach_existing(args.native_pid, visible=True)
        data['native_pid'] = session.app.GetProcessID()
        if data['native_pid'] != args.native_pid:
            raise RuntimeError('NATIVE_PID_MISMATCH')
        if session.documents():
            raise RuntimeError('OTHER_DOCUMENTS_OPEN')
        mark_pending(folder, args.native_pid)
        data['native_operation_reserved'] = True
        w.atomic(folder / 'evidence.json', data)

        raw = session.app.OpenDoc6(str(copy / 'fixture.sldasm'), 2, 1, '', 0, 0)
        model = cast(raw, 'IModelDoc2')
        if model is None or Path(model.GetPathName()).resolve() != (copy / 'fixture.sldasm').resolve():
            raise RuntimeError('ASSEMBLY_BINDING')
        session.model = model
        session.app.ActivateDoc2(model.GetTitle(), False, 0)
        data['open_documents'] = [cast(x, 'IModelDoc2').GetPathName()
                                  for x in (session.app.GetDocuments() or ())]
        if any(str(Path(p).resolve()).lower() not in allowed for p in data['open_documents']):
            raise RuntimeError('UNEXPECTED_DEPENDENCY')

        comps = {}
        for raw_comp in cast(model, 'IAssemblyDoc').GetComponents(True):
            comp = cast(raw_comp, 'IComponent2')
            key = Path(comp.GetPathName()).stem.lower()
            comps[key] = comp
        if set(comps) != {'housing', 'shaft'}:
            raise RuntimeError(f'COMPONENTS: {sorted(comps)}')
        faces = pick_faces(comps['housing'], comps['shaft'])
        plane = cast(cast(model, 'IAssemblyDoc').FeatureByName(
            api.select_plane(model, 'front')), 'IFeature')
        data['faces'] = {k: {'area': v['area'], 'box': v['box'],
                             'normal': v['normal'],
                             'cyl': v.get('cyl')} for k, v in faces.items()}

        time.sleep(1)
        _, cosmos, connection = sim.connect(session.app, allow_load=True)
        data['connection'] = connection
        if cosmos is None:
            raise RuntimeError('SIMULATION_UNAVAILABLE')
        manager = sim.cast(sim.cast(cosmos.ActiveDoc, 'ICWModelDoc').StudyManager,
                           'ICWStudyManager')
        data['pre_study_count'] = manager.StudyCount
        if manager.StudyCount != 0:
            # The add-in can lag behind a just-activated document. Re-activate
            # once; a still non-empty manager means the wrong document is bound.
            session.app.ActivateDoc2(model.GetTitle(), False, 0)
            time.sleep(1)
            _, cosmos, connection = sim.connect(session.app, allow_load=True)
            manager = sim.cast(sim.cast(cosmos.ActiveDoc, 'ICWModelDoc').StudyManager,
                               'ICWStudyManager')
            data['pre_study_count_retry'] = manager.StudyCount
            if manager.StudyCount != 0:
                raise RuntimeError(f'STALE_SIMULATION_DOC: {manager.StudyCount}')
        study = sim.cast(object_error(manager.CreateNewStudy3('M4_flange_static', 0, 0, 0)),
                         'ICWStudy')
        data['setup'] = setup_study(study, faces, plane, args)
        data['stage'] = 'setup_verified'
        w.atomic(folder / 'evidence.json', data)
        if args.setup_only:
            data['stage'] = 'setup_completed'
            w.atomic(folder / 'evidence.json', data)
            print('SETUP_ONLY_OK', folder, flush=True)
            return 0

        opt, mesh = configure_options(study, folder, args)
        data['options'] = {'solver': opt.SolverType, 'soft_spring': opt.UseSoftSpring2,
                           'no_penetration': opt.NoPenetration2,
                           'penalty': opt.ContactPenaltyStiffnessScaleFactor}
        study.CreateMesh(0, args.mesh, args.mesh / 20)
        data['mesh'] = {'nodes': mesh.NodeCount, 'elements': mesh.ElementCount,
                        'worst_jacobian': mesh.GetWorstJacobianRatio()}
        data['stage'] = 'solve'
        w.atomic(folder / 'evidence.json', data)
        solver_started = True
        data['solver_started_at'] = w.now()
        data['solver_error'] = study.RunAnalysis()
        data['solver_returned_at'] = w.now()
        data['solver_call_returned'] = True
        w.atomic(folder / 'evidence.json', data)
        if type(data['solver_error']) is not int or data['solver_error'] != 0:
            raise RuntimeError(f'ANALYSIS_FAILED: {data["solver_error"]}')

        results = sim.cast(study.Results, 'ICWResults')
        data['stress'] = array_result(results.GetMinMaxStress(9, 0, 1, None, 0, 0), 'stress')
        data['displacement'] = array_result(
            results.GetMinMaxDisplacement(3, 1, None, 2, 0), 'displacement')
        data['reaction'] = array_result(
            results.GetReactionForcesAndMoments(1, None, 0, 0), 'reaction')
        rows = [data['reaction'][i:i + 9]
                for i in range(0, len(data['reaction']), 9)]
        reaction_sum = [sum(row[1 + i] for row in rows) for i in range(3)]
        force_error = abs(reaction_sum[0] + args.load)
        stress_max = float(data['stress'][3])
        disp_max = float(data['displacement'][3])
        data['audit'] = {
            'reaction_sum_N': reaction_sum,
            'force_error_N': force_error,
            'stress_max_Pa': stress_max,
            'displacement_max_m': disp_max,
            'stress_limit_Pa': 125e6,
            'displacement_limit_m': 1e-4,
            'stress_ok': stress_max < 125e6,
            'displacement_ok': disp_max < 1e-4,
            'reaction_ok': force_error < .1 and abs(reaction_sum[1]) < .1
                           and abs(reaction_sum[2]) < .1,
            'engineering_accepted': False,
        }
        data['audit']['status'] = ('passed'
            if all(data['audit'][k] for k in
                   ('stress_ok', 'displacement_ok', 'reaction_ok'))
            else 'failed')
        data['stage'] = 'completed'
        w.atomic(folder / 'evidence.json', data)
        print('RESULTS', data['stress'], data['displacement'], flush=True)
        return 0
    except BaseException as exc:
        data.update(error=str(exc), traceback=traceback.format_exc(),
                    failed_stage=data.get('stage'), finished_at=w.now())
        data['solver_started'] = solver_started
        w.atomic(folder / 'evidence.json', data)
        raise
    finally:
        try:
            if session is not None and not (solver_started and 'solver_call_returned' not in data):
                if session.documents():
                    for raw_doc in list(session.documents()):
                        doc = cast(raw_doc, 'IModelDoc2')
                        if str(Path(doc.GetPathName()).resolve()).lower() in allowed:
                            session.app.CloseDoc(doc.GetTitle())
                if not session.documents() and session.app.ActiveDoc is None:
                    stage = data.get('stage')
                    archive_guard(folder,
                                  'native_operation_completed.json'
                                  if stage == 'completed' else
                                  'native_operation_setup_completed.json'
                                  if stage == 'setup_completed' else
                                  'native_operation_failed.json')
                    data['postflight'] = {'document_count': 0,
                                          'active_document_is_null': True,
                                          'finished_at': w.now()}
                else:
                    data['postflight'] = {'document_count': len(session.documents() or ()),
                                          'active_document_is_null': session.app.ActiveDoc is None,
                                          'finished_at': w.now()}
            else:
                data['cleanup_deferred'] = True
            data['finished_at'] = w.now()
            w.atomic(folder / 'evidence.json', data)
        except BaseException as close_exc:
            data['close_error'] = f'{type(close_exc).__name__}: {close_exc}'
            w.atomic(folder / 'evidence.json', data)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--case', default='C01')
    parser.add_argument('--native-pid', type=int, required=True)
    parser.add_argument('--mesh', type=float, default=2.0)
    parser.add_argument('--load', type=float, default=200.0)
    parser.add_argument('--joint', choices=('bonded', 'contact'), default='bonded',
                        help='bonded=joined-assembly stiffness benchmark; contact=no-penetration')
    parser.add_argument('--friction', type=float, default=0.0)
    parser.add_argument('--setup-only', action='store_true')
    args = parser.parse_args()
    return run(args)


if __name__ == '__main__':
    raise SystemExit(main())
