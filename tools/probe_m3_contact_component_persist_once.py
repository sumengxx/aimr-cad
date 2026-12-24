"""Zero-solve persistence check for the explicit component-contact path.

Creates two free component contacts on an owned assembly copy, saves that copy,
closes it, reopens it, and reads the actual contact objects back. No mesh, no
solve, no result getter. The source attempt and its parts are never modified.

This answers the key automation question left by
tools/probe_m3_contact_component_once.py: does the explicit contact state survive
a save/reopen, so later single-case runs can reuse a configured assembly?
"""
import argparse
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
from simulation import runtime as sim  # noqa: E402
from core import workflow_runner as w  # noqa: E402
from m3_native_guard import PENDING, mark_pending, require_clear  # noqa: E402
import probe_m3_contact_component_once as base  # noqa: E402

SOURCE_FILES = base.SOURCE_FILES
DEFAULT_SOURCE = base.DEFAULT_SOURCE


def find_study(manager, name):
    """Find a study by name; do not assume its index."""
    for index in range(manager.StudyCount):
        study = sim.cast(manager.GetStudy(index), 'ICWStudy')
        if study.Name == name:
            return index, study
    raise RuntimeError(f'STUDY_NOT_FOUND: {name}')


def open_copy(session, copy, *, read_only):
    options = 3 if read_only else 1  # swOpenDocOptions_Silent [| ReadOnly]
    raw = session.app.OpenDoc6(str(copy / 'bolt.SLDASM'), 2, options, '', 0, 0)
    model = cast(raw, 'IModelDoc2')
    if model is None or Path(model.GetPathName()).resolve() != (copy / 'bolt.SLDASM').resolve():
        raise RuntimeError('COPY_BINDING')
    session.model = model
    session.app.ActivateDoc2(model.GetTitle(), False, 0)
    return model


def connect_simulation(session):
    callback, cosmos, evidence = sim.connect(session.app, allow_load=True)
    if cosmos is None:
        raise RuntimeError(f'SIMULATION_UNAVAILABLE: {evidence}')
    return cosmos, evidence


def study_manager(cosmos):
    manager = sim.cast(
        sim.cast(cosmos.ActiveDoc, 'ICWModelDoc').StudyManager, 'ICWStudyManager')
    if manager is None:
        raise RuntimeError('STUDY_MANAGER_UNAVAILABLE')
    return manager


def close_all_owned(session, allowed):
    base._close_owned(session.app, allowed)
    if session.app.GetDocuments() or session.app.ActiveDoc is not None:
        raise RuntimeError('CLOSE_INCOMPLETE')


def source_manifest():
    sources = base.source_manifest()
    sources['tools/probe_m3_contact_component_persist_once.py'] = w.sha(Path(__file__).resolve())
    return sources


def run(args):
    require_clear(ROOT)
    if type(args.native_pid) is not int or args.native_pid <= 0:
        raise ValueError('NATIVE_PID_REQUIRED')
    if type(args.contact_type) is not int or args.contact_type not in (0, 1, 2):
        raise ValueError('CONTACT_TYPE')
    if type(args.mesh_option) is not int or args.mesh_option not in (0, 1):
        raise ValueError('MESH_OPTION')

    source = Path(args.source).resolve()
    source_evidence = base.verify_source(source)
    sources = source_manifest()

    base_dir = ROOT / 'output/m3_bolt_probe'
    base_dir.mkdir(parents=True, exist_ok=True)
    requested = getattr(args, 'evidence_directory', None)
    folder = w.inside(base_dir, ROOT / requested) if requested else base_dir / uuid4().hex[:12]
    if folder.parent.resolve() != base_dir.resolve():
        raise ValueError('ATTEMPT_DIRECTORY_MUST_BE_DIRECT_CHILD')
    folder.mkdir()
    copy = folder / 'input_copy'
    copy.mkdir()
    for name in SOURCE_FILES:
        shutil.copy2(source / name, copy / name)
    shutil.copy2(__file__, folder / 'probe_source.py')
    for name, digest in sources.items():
        dest = folder / 'source' / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, dest)
        if w.sha(dest) != digest:
            raise RuntimeError(f'SOURCE_SNAPSHOT_CHANGED: {name}')
    w.atomic(folder / 'sources.json', sources)

    copy_hashes = {name: w.sha(copy / name) for name in SOURCE_FILES}
    plan = {
        'created_at': w.now(),
        'scope': 'one_zero_solve_component_contact_persistence',
        'accepted': False,
        'attempt_limit': 1,
        'native_pid_expected': args.native_pid,
        'solver_allowed': False,
        'mesh_allowed': False,
        'result_getter_allowed': False,
        'model_save_allowed': True,
        'save_target': str(copy / 'bolt.SLDASM'),
        'study_name': args.study_name,
        'new_study_name': args.new_study_name,
        'requested_type': args.contact_type,
        'mesh_option': args.mesh_option,
        'source': str(source),
        'source_evidence_sha256': w.sha(source / 'evidence.json'),
        'source_artifacts': {name: w.sha(source / name) for name in SOURCE_FILES},
        'copy_hashes_before': copy_hashes,
        'core_sources_digest': w.digest(sources),
        'script_sha256': w.sha(__file__),
        'method': 'create explicit free component contacts; save owned copy; close; '
                  'reopen; read existing study and a new study; no mesh/solve/result-getter',
        'official_reference': 'https://help.solidworks.com/2024/english/api/swsimulationapi/Add_Component_Contacts_Example_VB.htm',
    }
    w.atomic(folder / 'plan.json', plan)
    with (folder / 'execution.claim').open('x', encoding='ascii') as stream:
        stream.write(w.sha(folder / 'plan.json'))

    data = {
        'scope': 'benchmark',
        'accepted': False,
        'started_at': w.now(),
        'arguments': base._jsonable(vars(args)),
        'source': str(source),
        'source_evidence_sha256': plan['source_evidence_sha256'],
        'source_artifacts': plan['source_artifacts'],
        'copy_hashes_before': copy_hashes,
        'source_sha256': plan['script_sha256'],
        'sources_digest': plan['core_sources_digest'],
        'source_evidence_stage': source_evidence.get('stage'),
        'stage': 'created',
    }
    w.atomic(folder / 'evidence.json', data)
    print('EVIDENCE', folder, flush=True)

    session = None
    allowed = {str((copy / name).resolve()).lower() for name in SOURCE_FILES}

    def persist(stage=None):
        if stage:
            data['stage'] = stage
        w.atomic(folder / 'evidence.json', data)

    with w.lock(ROOT / 'output/.p6_cad.lock'):
        try:
            require_clear(ROOT)
            session = SWSession.attach_existing(args.native_pid, visible=True)
            data['native_pid'] = session.app.GetProcessID()
            if data['native_pid'] != args.native_pid:
                raise RuntimeError('NATIVE_PID_MISMATCH')
            if session.documents():
                raise RuntimeError('OTHER_DOCUMENTS_OPEN: probe requires an empty CAD session')
            data['preflight'] = {
                'native_pid': data['native_pid'],
                'document_count': 0,
                'active_document_is_null': session.app.ActiveDoc is None,
                'checked_at': w.now(),
            }
            persist('preflight')
            mark_pending(ROOT, {
                'review': str(folder),
                'token': folder.name,
                'worker_pid': os.getpid(),
                'native_pid': args.native_pid,
                'reason': 'CONTACT_COMPONENT_PERSIST_NOT_YET_CLOSED',
                'recorded_at': w.now(),
                'server_call_cancelled': False,
            })
            data['native_operation_reserved'] = True

            cosmos, connection = connect_simulation(session)
            data['connection_initial'] = connection
            model = open_copy(session, copy, read_only=False)
            manager = study_manager(cosmos)
            study = sim.cast(
                sim.object_and_error(
                    manager.CreateNewStudy3(args.study_name, 0, 0, 0))[0],
                'ICWStudy')
            if study is None:
                raise RuntimeError('NEW_STUDY_REQUIRED')
            data['study_name'] = study.Name

            data['before'] = base.capture_contacts(study)
            persist('before_contacts')
            if data['before']['count'] != 1:
                raise RuntimeError(f'EXPECTED_ONE_GLOBAL_CONTACT: {data["before"]}')

            cm = sim.cast(study.ContactManager, 'ICWContactManager')
            data['deleted_global'] = base.delete_default_global(cm)
            if cm.ContactComponentCount != 0:
                raise RuntimeError(f'GLOBAL_DELETE_INCOMPLETE: {cm.ContactComponentCount}')
            comps = base.component_map(model)
            created = []
            for name in ('lower', 'upper'):
                _cc, row = base.create_component_contact(
                    cm, comps[name], args.contact_type, args.mesh_option)
                created.append({'component': name, **row})
            data['created_contacts'] = created
            data['after_create'] = base.capture_contacts(study)
            data['verification_after_create'] = base.verify_component_contacts(
                data['after_create'], args.contact_type)
            persist('contacts_created')

            before_save_sha = w.sha(copy / 'bolt.SLDASM')
            if not session.save_as(copy / 'bolt.SLDASM'):
                raise RuntimeError('SAVE_FAILED')
            after_save_sha = w.sha(copy / 'bolt.SLDASM')
            data['save'] = {
                'path': str(copy / 'bolt.SLDASM'),
                'before_sha256': before_save_sha,
                'after_sha256': after_save_sha,
                'changed': after_save_sha != before_save_sha,
                'bytes': (copy / 'bolt.SLDASM').stat().st_size,
                'saved_at': w.now(),
            }
            persist('saved')

            close_all_owned(session, allowed)
            data['postflight_after_save'] = {
                'native_pid': session.app.GetProcessID(),
                'document_count': len(session.app.GetDocuments() or ()),
                'active_document_is_null': session.app.ActiveDoc is None,
            }
            time.sleep(1)

            cosmos, connection = connect_simulation(session)
            data['connection_reopen'] = connection
            model = open_copy(session, copy, read_only=True)
            manager = study_manager(cosmos)
            index, study = find_study(manager, args.study_name)
            data['reopen_existing_study'] = {
                'index': index,
                'name': study.Name,
                'contacts': base.capture_contacts(study),
            }
            data['reopen_existing_verification'] = base.verify_component_contacts(
                data['reopen_existing_study']['contacts'], args.contact_type)
            persist('reopen_existing_verified')

            new_study = sim.cast(
                sim.object_and_error(
                    manager.CreateNewStudy3(args.new_study_name, 0, 0, 0))[0],
                'ICWStudy')
            if new_study is None:
                raise RuntimeError('NEW_STUDY_REQUIRED_AFTER_REOPEN')
            data['reopen_new_study'] = {
                'name': new_study.Name,
                'contacts': base.capture_contacts(new_study),
            }
            try:
                base.verify_component_contacts(
                    data['reopen_new_study']['contacts'], args.contact_type)
                data['new_study_inherits'] = True
            except RuntimeError as exc:
                data['new_study_inherits'] = False
                data['new_study_note'] = str(exc)
            persist('new_study_checked')

            close_all_owned(session, allowed)
            data['postflight'] = {
                'native_pid': session.app.GetProcessID(),
                'document_count': len(session.app.GetDocuments() or ()),
                'active_document_is_null': session.app.ActiveDoc is None,
            }
            data['source_unchanged'] = (
                w.sha(source / 'evidence.json') == plan['source_evidence_sha256']
                and all(w.sha(source / name) == plan['source_artifacts'][name]
                        for name in SOURCE_FILES))
            data['input_parts_unchanged'] = all(
                w.sha(copy / name) == copy_hashes[name]
                for name in ('lower.sldprt', 'upper.sldprt'))
            data['configured_assembly_intact'] = (
                w.sha(copy / 'bolt.SLDASM') == data['save']['after_sha256'])
            data['core_sources_unchanged'] = (
                w.digest(source_manifest()) == plan['core_sources_digest'])
            if not (data['source_unchanged'] and data['input_parts_unchanged']
                    and data['configured_assembly_intact']
                    and data['core_sources_unchanged']):
                raise RuntimeError('HASH_CHANGED')
            if data['postflight']['document_count'] or not data['postflight']['active_document_is_null']:
                raise RuntimeError('CLOSE_INCOMPLETE')

            guard = w.read(ROOT / PENDING)
            if guard['token'] != folder.name or Path(guard['review']).resolve() != folder:
                raise RuntimeError('GUARD_OWNER_CHANGED')
            (ROOT / PENDING).rename(folder / 'native_settings_completed.json')
            data['finished_at'] = w.now()
            persist('completed')
            print('COMPONENT_CONTACT_PERSIST_OK', folder, flush=True)
            return 0
        except BaseException as exc:
            data.update(error=str(exc), traceback=traceback.format_exc(),
                        failed_stage=data.get('stage'), finished_at=w.now())
            persist('stopped_review_required')
            try:
                if session is not None and allowed:
                    base._close_owned(session.app, allowed)
                    data['postflight'] = {
                        'native_pid': session.app.GetProcessID(),
                        'document_count': len(session.app.GetDocuments() or ()),
                        'active_document_is_null': session.app.ActiveDoc is None,
                    }
                    if (data['postflight']['document_count'] == 0
                            and data['postflight']['active_document_is_null']
                            and (ROOT / PENDING).exists()):
                        (ROOT / PENDING).rename(folder / 'native_settings_failed.json')
                        data['guard_archived'] = 'native_settings_failed.json'
                persist('stopped_review_required')
            except BaseException as close_exc:
                data['close_error'] = f'{type(close_exc).__name__}: {close_exc}'
                persist('stopped_review_required')
            raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--native-pid', type=int, required=True,
                        help='PID of an existing, verified-empty SolidWorks session')
    parser.add_argument('--source', default=str(DEFAULT_SOURCE),
                        help='completed M3 bolt attempt directory')
    parser.add_argument('--study-name', default='M3_contact_component_persist')
    parser.add_argument('--new-study-name', default='M3_contact_component_persist_new')
    parser.add_argument('--contact-type', type=int, default=1,
                        help='0=bonded, 1=free, 2=no-penetration')
    parser.add_argument('--mesh-option', type=int, default=0,
                        help='0=compatible, 1=incompatible')
    parser.add_argument('--evidence-directory', default=None,
                        help='optional directory under output/m3_bolt_probe')
    args = parser.parse_args()
    return run(args)


if __name__ == '__main__':
    raise SystemExit(main())
