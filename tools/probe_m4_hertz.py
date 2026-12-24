# -*- coding: utf-8 -*-
"""M4-S1 Hertz sphere-on-flat contact benchmark.

Sphere R20, flat block 40x40x20, E=1000 MPa, nu=0.3, F=20 N, friction 0.
The sphere top is flattened to Ø4 mm; the load is applied over that area and
its X/Y motion is guided (Z free) to remove rigid rotation without using a
soft spring.

Analytic Hertz reference:
  a  = (3FR/(4E*))^(1/3) = 0.817 mm
  p0 = 3F/(2*pi*a^2)     = 14.30 MPa
"""
import argparse
import json
import math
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
from probe_m4_flange_static import (  # noqa: E402
    archive_guard, mark_pending, object_error, require_clear)

E_PA = 1000e6
NU = 0.3
R_M = 0.020
F_N = 20.0
A_REF_M = 0.817e-3
P0_REF_PA = 14.30e6


def face_rows(component):
    rows = []
    for braw in cast(component.GetModelDoc2(), 'IPartDoc').GetBodies2(0, False):
        for fraw in cast(braw, 'IBody2').GetFaces():
            face = cast(fraw, 'IFace2')
            surface = cast(face.GetSurface(), 'ISurface')
            rows.append({'face': face, 'area': float(face.GetArea()),
                         'box': list(face.GetBox()), 'normal': list(face.Normal),
                         'plane': bool(surface.IsPlane()),
                         'cylinder': bool(surface.IsCylinder()),
                         'sphere': bool(surface.IsSphere()),
                         'mapped': component.GetCorrespondingEntity(face)})
    return rows


def pick(rows, predicate, label):
    found = [r for r in rows if predicate(r)]
    if len(found) != 1:
        raise RuntimeError(f'{label}_COUNT: {len(found)}')
    return found[0]


def set_material(study, components):
    manager = sim.cast(study.SolidManager, 'ICWSolidManager')
    if manager.ComponentCount != 2:
        raise RuntimeError(f'SIM_COMPONENTS: {manager.ComponentCount}')
    out = {}
    for i in range(2):
        comp = sim.cast(object_error(manager.GetComponentAt(i, 0)), 'ICWSolidComponent')
        name = str(comp.ComponentName)
        key = 'block' if 'block' in name.lower() else ('sphere' if 'sphere' in name.lower() else None)
        if key is None or key in out:
            raise RuntimeError('SIM_COMPONENT_IDENTITY: ' + name)
        body = sim.cast(object_error(comp.GetSolidBodyAt(0, 0)), 'ICWSolidBody')
        mat = sim.cast(body.GetDefaultMaterial(), 'ICWMaterial')
        mat.MaterialName = 'M4_Hertz_LE'
        mat.MaterialUnits = 0
        mat.ModelType = 0
        vals = {'EX': E_PA, 'NUXY': NU, 'DENS': 1000.0, 'SIGYLD': 1e12}
        for k, v in vals.items():
            mat.SetPropertyByName2(k, v, False)
        body.SetSolidBodyMaterial(mat)
        actual = sim.cast(body.GetSolidBodyMaterial(), 'ICWMaterial')
        props = {}
        for k, v in vals.items():
            raw = actual.GetPropertyByName2(0, k, False)
            if not isinstance(raw, (tuple, list)) or len(raw) != 2:
                raise RuntimeError('MATERIAL_READBACK')
            if abs(float(raw[0]) - v) > max(abs(v) * 1e-8, 1e-9):
                raise RuntimeError('MATERIAL_VALUE: ' + k)
            props[k] = float(raw[0])
        out[key] = {'sim_name': name, 'properties': props}
    return out


def solve(args):
    require_clear()
    src = ROOT / 'output/m4_hertz'
    block = src / 'M4_HERTZ_BLOCK.SLDPRT'
    sphere = src / 'M4_HERTZ_SPHERE.SLDPRT'
    if not block.is_file() or not sphere.is_file():
        raise RuntimeError('HERTZ_PARTS_MISSING')
    base = ROOT / 'output/m4_hertz'
    folder = base / uuid4().hex[:12]
    folder.mkdir()
    copy = folder / 'input_copy'
    copy.mkdir()
    shutil.copy2(block, copy / 'block.sldprt')
    shutil.copy2(sphere, copy / 'sphere.sldprt')
    shutil.copy2(__file__, folder / 'probe_source.py')
    data = {'scope': 'M4_S1_Hertz_contact', 'engineering_accepted': False,
            'material': {'E_Pa': E_PA, 'nu': NU}, 'load_N': F_N,
            'sphere_R_m': R_M, 'reference': {'a_m': A_REF_M, 'p0_Pa': P0_REF_PA},
            'arguments': vars(args), 'stage': 'created', 'started_at': w.now()}
    w.atomic(folder / 'evidence.json', data)
    print('EVIDENCE', folder, flush=True)
    session = None
    solver_started = False
    allowed = {str((copy / 'block.sldprt').resolve()).lower(),
               str((copy / 'sphere.sldprt').resolve()).lower()}
    try:
        session = SWSession.attach_existing(args.native_pid, visible=True)
        if session.documents():
            raise RuntimeError('OTHER_DOCUMENTS_OPEN')
        mark_pending(folder, args.native_pid)
        # assembly
        from assembly.session import AssemblySession
        a = AssemblySession(visible=True, base_session=session)
        a.new_assembly()
        cb = a.add_component(str(copy / 'block.sldprt'), at_mm=(0, 0, 0))
        cs = a.add_component(str(copy / 'sphere.sldprt'), at_mm=(0, 0, 40))
        if not a.fix_component(cb):
            raise RuntimeError('BLOCK_FIX_FAILED')
        model = a.model
        assembly = a.assembly
        # simulation
        _, cosmos, connection = sim.connect(session.app, allow_load=True)
        data['connection'] = connection
        manager = sim.cast(sim.cast(cosmos.ActiveDoc, 'ICWModelDoc').StudyManager, 'ICWStudyManager')
        if manager.StudyCount != 0:
            session.app.ActivateDoc2(model.GetTitle(), False, 0)
            time.sleep(1)
            _, cosmos, connection = sim.connect(session.app, allow_load=True)
            manager = sim.cast(sim.cast(cosmos.ActiveDoc, 'ICWModelDoc').StudyManager, 'ICWStudyManager')
            if manager.StudyCount != 0:
                raise RuntimeError(f'STALE_SIMULATION_DOC: {manager.StudyCount}')
        study = sim.cast(object_error(manager.CreateNewStudy3('M4_Hertz', 0, 0, 0)), 'ICWStudy')
        data['materials'] = set_material(study, {'block': cb, 'sphere': cs})
        bh = face_rows(cb)
        sh = face_rows(cs)
        block_top = pick(bh, lambda r: r['plane'] and r['normal'][2] > .99
                         and abs(r['box'][2] - .020) < 1e-6 and r['area'] > 1e-3, 'BLOCK_TOP')
        block_bottom = pick(bh, lambda r: r['plane'] and r['normal'][2] < -.99
                            and abs(r['box'][2]) < 1e-6 and r['area'] > 1e-3, 'BLOCK_BOTTOM')
        sphere_face = pick(sh, lambda r: r['sphere'], 'SPHERE_SURFACE')
        top_flat = pick(sh, lambda r: r['plane'] and r['normal'][2] > .99
                        and abs(r['box'][2] - .0199) < 2e-4, 'SPHERE_TOP_FLAT')
        data['faces'] = {k: {'area': v['area'], 'box': v['box'], 'normal': v['normal']}
                         for k, v in (('block_top', block_top), ('block_bottom', block_bottom),
                                      ('sphere_face', sphere_face), ('top_flat', top_flat))}
        cm = sim.cast(study.ContactManager, 'ICWContactManager')
        for i in range(cm.ContactComponentCount):
            cc = sim.cast(cm.GetContactComponentAt(i), 'ICWContactComponent')
            if cc.GlobalContact2 is True:
                cm.DeleteContactComponent(cc.ContactName)
        contact = sim.cast(object_error(cm.CreateContactSet(
            0, array([sphere_face['mapped']]), array([block_top['mapped']]), 0)),
            'ICWContactSet')
        contact.ContactSetBeginEdit()
        contact.Options = 2            # surface-to-surface
        contact.IncludeFriction2 = False
        contact.FrictionValue = 0.0
        code = contact.ContactSetEndEdit()
        if code != 0:
            raise RuntimeError(f'CONTACT_END: {code}')
        data['contact'] = {'type': contact.ContactSetType, 'options': contact.Options,
                           'friction': contact.IncludeFriction2, 'state': contact.State}
        lm = sim.cast(study.LoadsAndRestraintsManager, 'ICWLoadsAndRestraintsManager')
        fixed = sim.cast(object_error(lm.AddRestraint(
            0, array([block_bottom['mapped']]), None, 0)), 'ICWRestraint')
        plane = cast(cast(model, 'IAssemblyDoc').FeatureByName(
            api.select_plane(model, 'front')), 'IFeature')
        # guide the loaded flat in X/Y, leave Z free
        guide = sim.cast(object_error(lm.AddPrescribedDisplacement(
            array([0.0, 0.0, 0.0, 1, 1, 0]), 0,
            array([top_flat['mapped']]), plane, 0)), 'ICWRestraint')
        force = sim.cast(object_error(lm.AddForce(
            0, array([top_flat['mapped']]), plane, 0)), 'ICWForce')
        force.Unit = 0
        force.ForceType = 0
        force.ForceBeginEdit()
        force.SetForceComponentValues2(True, True, True, 0.0, 0.0, -F_N)
        fcode = force.ForceEndEdit()
        if fcode not in (0, None):
            raise RuntimeError(f'FORCE_END: {fcode}')
        data['loads'] = {'fixed_type': fixed.RestraintType,
                         'guide_type': guide.RestraintType,
                         'guide_translation': list(guide.GetTranslationComponentsValues2(
                             False, False, False, 0., 0., 0.)),
                         'force_values': list(force.GetForceComponentValues2(False, False, False, 0., 0., 0.))}
        opt = sim.cast(study.StaticStudyOptions, 'ICWStaticStudyOptions')
        opt.SolverType = 2
        opt.UseSoftSpring2 = False
        opt.UseInertialRelief2 = False
        opt.LargeDisplacement2 = False
        opt.NoPenetration2 = True
        opt.ContactPenaltyStiffnessScaleFactor = 1.0
        opt.ResultFolder = str(folder)
        mesh = sim.cast(study.Mesh, 'ICWMesh')
        mesh.Quality = 1
        mesh.MesherType = 0
        mesh.JacobianPoints = 16
        control = sim.cast(object_error(mesh.ApplyMeshControl(
            array([sphere_face['mapped'], block_top['mapped']]), 0)), 'ICWMeshControl')
        control.MeshControlBeginEdit()
        control.ElementSize = args.local_mm / 1000.0   # metres
        control.MeshControlEndEdit()
        data['mesh_control'] = {'name': str(control.Name), 'element_size_m': float(control.ElementSize),
                                'entities': int(control.EntityCount)}
        data['stage'] = 'setup_verified'
        w.atomic(folder / 'evidence.json', data)
        if args.setup_only:
            data['stage'] = 'setup_completed'
            w.atomic(folder / 'evidence.json', data)
            print('SETUP_ONLY_OK', folder, flush=True)
            return 0
        code = study.CreateMeshForMeshControl(control.Name)
        if code not in (0, None):
            raise RuntimeError(f'MESH_CONTROL_CREATE: {code}')
        code = study.CreateMesh(0, args.mesh_mm, args.mesh_mm / 20.0)
        if code != 0:
            raise RuntimeError(f'MESH_FAILED: {code}')
        data['mesh'] = {'global_mm': args.mesh_mm, 'local_mm': args.local_mm,
                        'nodes': int(mesh.NodeCount), 'elements': int(mesh.ElementCount),
                        'worst_jacobian': float(mesh.GetWorstJacobianRatio())}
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
        data['stress_von'] = array_result(results.GetMinMaxStress(9, 0, 1, None, 0, 0), 'von')
        data['stress_contact'] = array_result(results.GetMinMaxStress(12, 0, 1, None, 0, 0), 'contact')
        data['displacement'] = array_result(results.GetMinMaxDisplacement(3, 1, None, 2, 0), 'disp')
        data['reaction'] = array_result(results.GetReactionForcesAndMoments(1, None, 0, 0), 'reaction')
        rows = [data['reaction'][i:i + 9] for i in range(0, len(data['reaction']), 9)]
        reaction_sum = [sum(row[1 + i] for row in rows) for i in range(3)]
        contact_force = array_result(results.GetContactForcesAndFriction(
            1, None, array([block_top['mapped']]), 0, 0, 0), 'contact_force')
        p0 = float(data['stress_contact'][3])
        fz = abs(float(contact_force[2])) if len(contact_force) >= 3 else abs(reaction_sum[2])
        a_est = math.sqrt(3.0 * F_N / (2.0 * math.pi * p0)) if p0 > 0 else None
        data['audit'] = {
            'von_max_Pa': float(data['stress_von'][3]),
            'contact_pressure_max_Pa': p0,
            'contact_force_array': contact_force,
            'reaction_sum_N': reaction_sum,
            'contact_force_z_N': fz,
            'contact_radius_from_p0_m': a_est,
            'contact_radius_ref_m': A_REF_M,
            'contact_radius_error_rel': (abs(a_est - A_REF_M) / A_REF_M) if a_est else None,
            'pressure_error_rel': abs(p0 - P0_REF_PA) / P0_REF_PA,
            'force_balance_rel': abs(fz - F_N) / F_N,
            'engineering_accepted': False,
        }
        data['audit']['status'] = ('passed' if (
            data['audit']['contact_radius_error_rel'] is not None
            and data['audit']['contact_radius_error_rel'] <= 0.05
            and data['audit']['pressure_error_rel'] <= 0.10
            and data['audit']['force_balance_rel'] <= 0.01) else 'failed')
        data['stage'] = 'completed'
        w.atomic(folder / 'evidence.json', data)
        print('RESULTS', data['stress_contact'], contact_force, reaction_sum, flush=True)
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
                archive_guard(folder, 'native_operation_completed.json'
                              if data.get('stage') == 'completed'
                              else 'native_operation_failed.json')
                data['postflight'] = {'document_count': len(session.documents() or ()),
                                      'active_document_is_null': session.app.ActiveDoc is None,
                                      'finished_at': w.now()}
            else:
                data['cleanup_deferred'] = True
            data['finished_at'] = w.now()
            w.atomic(folder / 'evidence.json', data)
        except BaseException as exc:
            data['close_error'] = f'{type(exc).__name__}: {exc}'
            w.atomic(folder / 'evidence.json', data)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--native-pid', type=int, required=True)
    ap.add_argument('--mesh-mm', type=float, default=2.0)
    ap.add_argument('--local-mm', type=float, default=0.3)
    ap.add_argument('--setup-only', action='store_true')
    return solve(ap.parse_args())


if __name__ == '__main__':
    raise SystemExit(main())
