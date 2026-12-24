"""One bounded zero-solve trial: replace the default global contact with explicit
free component contacts.

Safety contract:
- binds an existing, verified-empty SolidWorks PID; never starts a replacement;
- only opens an owned copy of the completed M3 bolt assembly;
- deletes the default global contact, creates two explicit component contacts,
  reads the actual COM objects back, and stops;
- no mesh, no solve, no result getter, no model save;
- closes only the owned copy, then rechecks source/copy hashes.

The sequence follows the vendor examples:
  DeleteContactComponent("Global Contact")
  CreateContactComponent(type, mesh_option, component, error)
"""
import argparse
import os
import shutil
import site
import sys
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

DEFAULT_SOURCE = ROOT / 'output/m3_bolt_probe/3b569856dd8c'
SOURCE_FILES = ('bolt.SLDASM', 'lower.sldprt', 'upper.sldprt')


def _jsonable(value):
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    return value


def _split_object_error(raw):
    """Accept the typed tuple return or a direct dispatch object."""
    if isinstance(raw, (tuple, list)) and len(raw) == 2:
        obj, error = raw
        if error is None:
            error = 0
        if type(error) is not int:
            raise RuntimeError(f'COM_OBJECT_ERROR_TYPE: {type(error).__name__}')
        return obj, error
    return raw, 0


def capture_contacts(study):
    """Read the actual contact components; this is the only acceptance source."""
    cm = sim.cast(study.ContactManager, 'ICWContactManager')
    rows = []
    for index in range(cm.ContactComponentCount):
        cc = sim.cast(cm.GetContactComponentAt(index), 'ICWContactComponent')
        rows.append({
            'index': index,
            'name': cc.ContactName,
            'type': cc.ContactComponentType,
            'option': cc.Option,
            'global': cc.GlobalContact2,
            'state': cc.State,
        })
    try:
        global_read = list(cm.GetGlobalContact(0, 0))
    except Exception:
        global_read = None
    return {'count': cm.ContactComponentCount, 'contacts': rows,
            'global_read': global_read}


def verify_component_contacts(snapshot, requested_type):
    """Require two non-global component contacts of the requested type."""
    contacts = snapshot.get('contacts') or []
    if snapshot.get('count') != 2 or len(contacts) != 2:
        raise RuntimeError(f'COMPONENT_CONTACT_COUNT: {snapshot.get("count")}')
    if any(c.get('global') is not False for c in contacts):
        raise RuntimeError('GLOBAL_CONTACT_STILL_PRESENT')
    actual = [c.get('type') for c in contacts]
    if any(type(v) is not int or v != requested_type for v in actual):
        raise RuntimeError(f'COMPONENT_CONTACT_TYPE: requested={requested_type}, actual={actual}')
    if any(c.get('state') != 0 for c in contacts):
        raise RuntimeError('COMPONENT_CONTACT_STATE')
    return {'requested_type': requested_type, 'observed_types': actual,
            'verified': True}


def delete_default_global(cm):
    """Delete the single default global contact by its actual localized name.

    The vendor example uses the English literal "Global Contact"; localized
    installations return a translated ContactName. Try the actual name first,
    then the documented literal, and verify by count rather than by return.
    """
    globals_ = []
    for index in range(cm.ContactComponentCount):
        cc = sim.cast(cm.GetContactComponentAt(index), 'ICWContactComponent')
        if cc.GlobalContact2 is True:
            globals_.append((index, cc.ContactName))
    if len(globals_) != 1:
        raise RuntimeError(f'EXPECTED_ONE_GLOBAL_CONTACT: {globals_}')
    name = globals_[0][1]
    if not isinstance(name, str) or not name:
        raise RuntimeError('GLOBAL_CONTACT_NAME')
    attempts = []
    for candidate in (name, 'Global Contact'):
        if candidate in [a['name'] for a in attempts]:
            continue
        try:
            cm.DeleteContactComponent(candidate)
            attempts.append({'name': candidate, 'remaining': cm.ContactComponentCount})
        except Exception as exc:
            attempts.append({'name': candidate, 'error': f'{type(exc).__name__}: {exc}',
                             'remaining': cm.ContactComponentCount})
        if cm.ContactComponentCount == 0:
            break
    return {'deleted_name': name, 'attempts': attempts,
            'remaining': cm.ContactComponentCount}


def create_component_contact(cm, component, contact_type, mesh_option):
    """Create one explicit component contact and return its actual object."""
    raw = cm.CreateContactComponent(int(contact_type), int(mesh_option), component, 0)
    obj, error = _split_object_error(raw)
    if error != 0 or obj is None:
        raise RuntimeError(f'CREATE_COMPONENT_CONTACT: error={error}, object={obj is None}')
    cc = sim.cast(obj, 'ICWContactComponent')
    return cc, {'name': cc.ContactName, 'type': cc.ContactComponentType,
                'option': cc.Option, 'global': cc.GlobalContact2,
                'state': cc.State}


def source_manifest():
    sources = w.sources()
    for name in ('tools/probe_m3_contact_component_once.py',
                 'tools/m3_native_guard.py', 'tools/m3_probe_lifecycle.py'):
        sources[name] = w.sha(ROOT / name)
    return sources


def verify_source(source):
    evidence = w.read(source / 'evidence.json')
    if evidence.get('stage') != 'completed':
        raise RuntimeError('SOURCE_NOT_COMPLETED')
    artifacts = evidence.get('artifacts') or {}
    for name in SOURCE_FILES:
        expected = artifacts.get(name)
        if not expected or w.sha(source / name) != expected:
            raise RuntimeError(f'SOURCE_ARTIFACT_CHANGED: {name}')
    return evidence


def component_map(model):
    comps = {}
    for raw in cast(model, 'IAssemblyDoc').GetComponents(True):
        component = cast(raw, 'IComponent2')
        comps[Path(component.GetPathName()).stem] = component
    if set(comps) != {'lower', 'upper'}:
        raise RuntimeError(f'COMPONENT_SET: {sorted(comps)}')
    return comps


def _close_owned(app, allowed):
    """Close only documents whose resolved path is in the owned copy."""
    for raw in list(app.GetDocuments() or ()):
        doc = cast(raw, 'IModelDoc2')
        path = Path(doc.GetPathName()).resolve()
        if str(path).lower() not in allowed:
            raise RuntimeError(f'UNOWNED_DOCUMENT_REMAINS: {path}')
        app.CloseDoc(doc.GetTitle())


def run(args):
    require_clear(ROOT)
    if type(args.native_pid) is not int or args.native_pid <= 0:
        raise ValueError('NATIVE_PID_REQUIRED')
    if type(args.contact_type) is not int or args.contact_type not in (0, 1, 2):
        raise ValueError('CONTACT_TYPE')
    if type(args.mesh_option) is not int or args.mesh_option not in (0, 1):
        raise ValueError('MESH_OPTION')

    source = Path(args.source).resolve()
    source_evidence = verify_source(source)
    sources = source_manifest()

    base = ROOT / 'output/m3_bolt_probe'
    base.mkdir(parents=True, exist_ok=True)
    requested = getattr(args, 'evidence_directory', None)
    folder = w.inside(base, ROOT / requested) if requested else base / uuid4().hex[:12]
    if folder.parent.resolve() != base.resolve():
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
        'scope': 'one_zero_solve_component_contact_replacement',
        'accepted': False,
        'attempt_limit': 1,
        'native_pid_expected': args.native_pid,
        'solver_allowed': False,
        'mesh_allowed': False,
        'result_getter_allowed': False,
        'model_save_allowed': False,
        'study_name': args.study_name,
        'requested_type': args.contact_type,
        'mesh_option': args.mesh_option,
        'source': str(source),
        'source_evidence_sha256': w.sha(source / 'evidence.json'),
        'source_artifacts': {name: w.sha(source / name) for name in SOURCE_FILES},
        'copy_hashes': copy_hashes,
        'core_sources_digest': w.digest(sources),
        'script_sha256': w.sha(__file__),
        'method': 'delete default global contact; create explicit free component contacts; '
                  'fresh actual-object readback; no mesh/solve/result-getter/model-save',
        'official_reference': 'https://help.solidworks.com/2024/english/api/swsimulationapi/Add_Component_Contacts_Example_VB.htm',
    }
    w.atomic(folder / 'plan.json', plan)
    with (folder / 'execution.claim').open('x', encoding='ascii') as stream:
        stream.write(w.sha(folder / 'plan.json'))

    data = {
        'scope': 'benchmark',
        'accepted': False,
        'started_at': w.now(),
        'arguments': _jsonable(vars(args)),
        'source': str(source),
        'source_evidence_sha256': plan['source_evidence_sha256'],
        'source_artifacts': plan['source_artifacts'],
        'copy_hashes': copy_hashes,
        'source_sha256': plan['script_sha256'],
        'sources_digest': plan['core_sources_digest'],
        'source_evidence_stage': source_evidence.get('stage'),
        'stage': 'created',
    }
    w.atomic(folder / 'evidence.json', data)
    print('EVIDENCE', folder, flush=True)

    session = None
    model = None
    allowed = set()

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
                'reason': 'CONTACT_COMPONENT_ONCE_NOT_YET_CLOSED',
                'recorded_at': w.now(),
                'server_call_cancelled': False,
            })
            data['native_operation_reserved'] = True
            persist('open_owned_copy')

            # The fresh empty session may not have the Simulation add-in
            # loaded. Load it once and record whether this process owned the
            # load; no study/mesh/solve is performed until the copy is open.
            connection = sim.connect(session.app, allow_load=True)
            data['connection'] = connection[2] if len(connection) == 3 else None
            cosmos = connection[1]
            if cosmos is None:
                raise RuntimeError(
                    f'SIMULATION_UNAVAILABLE: {data.get("connection")}')

            raw = session.app.OpenDoc6(str(copy / 'bolt.SLDASM'), 2, 3, '', 0, 0)
            model = cast(raw, 'IModelDoc2')
            if model is None or Path(model.GetPathName()).resolve() != (copy / 'bolt.SLDASM').resolve():
                raise RuntimeError('COPY_BINDING')
            session.model = model
            session.app.ActivateDoc2(model.GetTitle(), False, 0)
            allowed = {str((copy / name).resolve()).lower() for name in SOURCE_FILES}
            data['open_documents'] = [
                cast(x, 'IModelDoc2').GetPathName()
                for x in (session.app.GetDocuments() or ())
            ]
            if any(str(Path(p).resolve()).lower() not in allowed for p in data['open_documents']):
                raise RuntimeError('UNEXPECTED_DEPENDENCY')

            study_manager = sim.cast(
                sim.cast(cosmos.ActiveDoc, 'ICWModelDoc').StudyManager, 'ICWStudyManager')
            study = sim.cast(
                sim.object_and_error(
                    study_manager.CreateNewStudy3(args.study_name, 0, 0, 0))[0],
                'ICWStudy')
            if study is None:
                raise RuntimeError('NEW_STUDY_REQUIRED')
            data['study_name'] = study.Name

            data['before'] = capture_contacts(study)
            persist('before_contacts')
            if data['before']['count'] != 1:
                raise RuntimeError(f'EXPECTED_ONE_GLOBAL_CONTACT: {data["before"]}')

            cm = sim.cast(study.ContactManager, 'ICWContactManager')
            data['deleted_global'] = delete_default_global(cm)
            if cm.ContactComponentCount != 0:
                raise RuntimeError(f'GLOBAL_DELETE_INCOMPLETE: {cm.ContactComponentCount}')
            persist('global_deleted')

            comps = component_map(model)
            created = []
            for name in ('lower', 'upper'):
                cc, row = create_component_contact(
                    cm, comps[name], args.contact_type, args.mesh_option)
                created.append({'component': name, **row})
            data['created_contacts'] = created
            persist('component_contacts_created')

            data['after'] = capture_contacts(study)
            data['verification'] = verify_component_contacts(
                data['after'], args.contact_type)
            persist('verified')

            _close_owned(session.app, allowed)
            data['postflight'] = {
                'native_pid': session.app.GetProcessID(),
                'document_count': len(session.app.GetDocuments() or ()),
                'active_document_is_null': session.app.ActiveDoc is None,
            }
            if data['postflight']['document_count'] or not data['postflight']['active_document_is_null']:
                raise RuntimeError('CLOSE_INCOMPLETE')
            data['source_unchanged'] = (
                w.sha(source / 'evidence.json') == plan['source_evidence_sha256']
                and all(w.sha(source / name) == plan['source_artifacts'][name]
                        for name in SOURCE_FILES))
            data['copies_unchanged'] = all(
                w.sha(copy / name) == copy_hashes[name] for name in SOURCE_FILES)
            data['core_sources_unchanged'] = (
                w.digest(source_manifest()) == plan['core_sources_digest'])
            if not all(data[k] for k in
                       ('source_unchanged', 'copies_unchanged', 'core_sources_unchanged')):
                raise RuntimeError('HASH_CHANGED')

            guard = w.read(ROOT / PENDING)
            if guard['token'] != folder.name or Path(guard['review']).resolve() != folder:
                raise RuntimeError('GUARD_OWNER_CHANGED')
            (ROOT / PENDING).rename(folder / 'native_settings_completed.json')
            data['finished_at'] = w.now()
            persist('completed')
            print('COMPONENT_CONTACT_TRIAL_OK', folder, flush=True)
            return 0
        except BaseException as exc:
            data.update(error=str(exc), traceback=traceback.format_exc(),
                        failed_stage=data.get('stage'), finished_at=w.now())
            persist('stopped_review_required')
            # Close only the owned copy if it is still open. If any unowned
            # document remains, keep the native guard for explicit review.
            try:
                if session is not None and allowed:
                    _close_owned(session.app, allowed)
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
    parser.add_argument('--study-name', default='M3_contact_component_once')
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
