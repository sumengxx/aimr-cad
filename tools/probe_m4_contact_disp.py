# -*- coding: utf-8 -*-
"""M4-S2: displacement-controlled no-penetration contact benchmark.

Purpose
-------
The original M4-S1 bonded model is a stiffness control, not a contact result.
A force-controlled no-penetration run either rolled through the 0.1 mm radial
gap (mu=0) or failed with error 24 (mu=0.15).  This probe prescribes a small
radial displacement on the shaft top face, preserves the real gap, and reads
the reaction/contact response.  It is a controlled contact-stiffness
benchmark, not a customer load case.

Run setup only first:
  python -X utf8 tools/probe_m4_contact_disp.py --case C01 --native-pid <PID> --setup-only
Then a solve:
  python -X utf8 tools/probe_m4_contact_disp.py --case C01 --native-pid <PID> --mesh 2.0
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
from core.units import mm_to_m  # noqa: E402
from simulation import runtime as sim  # noqa: E402
from simulation.assembly_static import array  # noqa: E402
from simulation.static_benchmark import array_result  # noqa: E402
from probe_m4_flange_static import (  # noqa: E402
    MAT, SRC_BASE, assign_materials, archive_guard, delete_global, face_rows,
    mark_pending, object_error, pick_faces, require_clear, configure_options)

CONTACT_GUARD = ROOT / 'output/m4_sim/native_call_pending.json'


def setup(study, faces, plane, args):
    mat = assign_materials(study)
    cm = sim.cast(study.ContactManager, 'ICWContactManager')
    glob = delete_global(cm)
    contact = sim.cast(object_error(cm.CreateContactSet(
        0, array([faces['shaft_outer']['mapped']]),
        array([faces['bore']['mapped']]), 0)), 'ICWContactSet')
    contact.ContactSetBeginEdit()
    contact.Options = 1                 # no penetration
    contact.IncludeFriction2 = args.friction > 0
    contact.FrictionValue = args.friction
    code = contact.ContactSetEndEdit()
    if code != 0:
        raise RuntimeError(f'CONTACT_END_EDIT: {code}')

    lm = sim.cast(study.LoadsAndRestraintsManager, 'ICWLoadsAndRestraintsManager')
    fixed = sim.cast(object_error(lm.AddRestraint(
        0, array([faces['housing_bottom']['mapped']]), None, 0)), 'ICWRestraint')
    # Displacements = [dx, dy, dz, x_bool, y_bool, z_bool]; unit 0 = mm.
    disp = sim.cast(object_error(lm.AddPrescribedDisplacement(
        array([args.disp_mm, 0.0, 0.0, 1, 0, 0]), 0,
        array([faces['shaft_top']['mapped']]), plane, 0)), 'ICWRestraint')
    disp_code = 0
    raw = disp.GetTranslationComponentsValues2(False, False, False, 0., 0., 0.)
    if not isinstance(raw, (tuple, list)) or len(raw) != 6:
        raise RuntimeError('PRESCRIBED_READBACK_FORMAT')
    # Readback is in the active length unit (mm for this fixture).
    if abs(float(raw[3]) - args.disp_mm) > 1e-9:
        raise RuntimeError(f'PRESCRIBED_VALUE: {raw}')
    if disp_code not in (0, None):
        raise RuntimeError(f'PRESCRIBED_END: {disp_code}')
    return {
        'materials': mat,
        'global_contact_deleted': glob,
        'contact': {'type': contact.ContactSetType, 'option': contact.Options,
                    'friction': contact.IncludeFriction2,
                    'friction_value': contact.FrictionValue,
                    'state': contact.State, 'end_code': code},
        'fixed': {'type': fixed.RestraintType},
        'prescribed': {'type': disp.RestraintType, 'raw': list(raw),
                       'disp_mm': args.disp_mm, 'end_code': disp_code},
    }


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
    folder = base / uuid4().hex[:12]
    folder.mkdir()
    copy = folder / 'input_copy'
    copy.mkdir()
    for name in files:
        shutil.copy2(src / name, copy / name)
    shutil.copy2(__file__, folder / 'probe_source.py')
    sources = w.sources()
    sources['tools/probe_m4_contact_disp.py'] = w.sha(__file__)
    w.atomic(folder / 'sources.json', sources)
    data = {'scope': 'controlled_contact_benchmark', 'accepted': False,
            'engineering_accepted': False, 'case': case, 'arguments': vars(args),
            'material': MAT, 'source': str(src),
            'copy_sha256': {n: w.sha(copy / n) for n in files},
            'sources_digest': w.digest(sources), 'stage': 'created',
            'started_at': w.now()}
    w.atomic(folder / 'evidence.json', data)
    print('EVIDENCE', folder, flush=True)
    session = None
    solver_started = False
    allowed = {str((copy / n).resolve()).lower() for n in files}
    try:
        session = SWSession.attach_existing(args.native_pid, visible=True)
        if session.documents():
            raise RuntimeError('OTHER_DOCUMENTS_OPEN')
        mark_pending(folder, args.native_pid)
        raw = session.app.OpenDoc6(str(copy / 'fixture.sldasm'), 2, 1, '', 0, 0)
        model = cast(raw, 'IModelDoc2')
        if model is None or Path(model.GetPathName()).resolve() != (copy / 'fixture.sldasm').resolve():
            raise RuntimeError('ASSEMBLY_BINDING')
        session.model = model
        session.app.ActivateDoc2(model.GetTitle(), False, 0)
        comps = {}
        for raw_comp in cast(model, 'IAssemblyDoc').GetComponents(True):
            comp = cast(raw_comp, 'IComponent2')
            comps[Path(comp.GetPathName()).stem.lower()] = comp
        if set(comps) != {'housing', 'shaft'}:
            raise RuntimeError(f'COMPONENTS: {sorted(comps)}')
        faces = pick_faces(comps['housing'], comps['shaft'])
        data['faces'] = {k: {'area': v['area'], 'box': v['box'],
                             'normal': v['normal'], 'cyl': v.get('cyl')}
                         for k, v in faces.items()}
        time.sleep(1)
        _, cosmos, connection = sim.connect(session.app, allow_load=True)
        data['connection'] = connection
        if cosmos is None:
            raise RuntimeError('SIMULATION_UNAVAILABLE')
        manager = sim.cast(sim.cast(cosmos.ActiveDoc, 'ICWModelDoc').StudyManager,
                           'ICWStudyManager')
        if manager.StudyCount != 0:
            session.app.ActivateDoc2(model.GetTitle(), False, 0)
            time.sleep(1)
            _, cosmos, connection = sim.connect(session.app, allow_load=True)
            manager = sim.cast(sim.cast(cosmos.ActiveDoc, 'ICWModelDoc').StudyManager,
                               'ICWStudyManager')
            if manager.StudyCount != 0:
                raise RuntimeError(f'STALE_SIMULATION_DOC: {manager.StudyCount}')
        study = sim.cast(object_error(manager.CreateNewStudy3('M4_contact_disp', 0, 0, 0)),
                         'ICWStudy')
        plane = cast(cast(model, 'IAssemblyDoc').FeatureByName(
            api.select_plane(model, 'front')), 'IFeature')
        data['setup'] = setup(study, faces, plane, args)
        data['stage'] = 'setup_verified'
        w.atomic(folder / 'evidence.json', data)
        if args.setup_only:
            data['stage'] = 'setup_completed'
            w.atomic(folder / 'evidence.json', data)
            print('SETUP_ONLY_OK', folder, flush=True)
            return 0
        opt, mesh = configure_options(study, folder, args)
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
        rows = [data['reaction'][i:i + 9] for i in range(0, len(data['reaction']), 9)]
        reaction_sum = [sum(row[1 + i] for row in rows) for i in range(3)]
        data['audit'] = {
            'reaction_sum_N': reaction_sum,
            'stress_max_Pa': float(data['stress'][3]),
            'displacement_max_m': float(data['displacement'][3]),
            'prescribed_disp_mm': args.disp_mm,
            'engineering_accepted': False,
        }
        data['stage'] = 'completed'
        w.atomic(folder / 'evidence.json', data)
        print('RESULTS', data['stress'], data['displacement'], reaction_sum, flush=True)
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
                    archive_guard(folder, 'native_operation_completed.json'
                                  if data.get('stage') == 'completed'
                                  else 'native_operation_failed.json')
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
    ap = argparse.ArgumentParser()
    ap.add_argument('--case', default='C01')
    ap.add_argument('--native-pid', type=int, required=True)
    ap.add_argument('--mesh', type=float, default=2.0)
    ap.add_argument('--disp-mm', type=float, default=0.15)
    ap.add_argument('--friction', type=float, default=0.15)
    ap.add_argument('--setup-only', action='store_true')
    return run(ap.parse_args())


if __name__ == '__main__':
    raise SystemExit(main())
