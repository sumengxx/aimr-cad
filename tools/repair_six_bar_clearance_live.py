"""Add two native relief cuts to the saved press; preserve joint geometry."""
import argparse
import json
import os
import shutil
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import build_six_bar_press_live as b
from core import workflow_runner as w
from core import api_functions as api
from core.native_feature_state import snapshot, identities
from bridge.sw_session import SWSession, cast
from probe_motion_live import processes

OUT = b.OUT
PENDING = b.PENDING


def sources():
    return {str(p): w.sha(p) for directory in ('src', 'tests', 'tools')
            for p in sorted((ROOT / directory).rglob('*'))
            if p.is_file() and p.suffix in ('.py', '.cs')}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--native-pid', required=True, type=int)
    args = parser.parse_args()
    run = OUT / ('clearance_repair_' + time.strftime('%Y%m%d_%H%M%S'))
    run.mkdir()
    state = dict(stage='preflight', started_at=w.now(), native_pid=args.native_pid,
                 geometry_changes_only=True, kinematic_dimensions_unchanged=True)
    receipt = run / 'state.json'
    frozen = sources()
    inputs = {str(p): w.sha(p) for p in (b.PLAN, OUT / 'source.jpeg', OUT / 'handle_velocity_rad_s.txt')}
    before = {p.name.lower(): w.sha(p) for p in b.NATIVE.iterdir()
              if p.suffix.lower() in ('.sldprt', '.sldasm')}
    state.update(sources=frozen, inputs=inputs, native_before=before)
    owned = False
    base = None
    try:
        with w.lock(ROOT / 'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            require_clear(ROOT)
            if PENDING.exists():
                raise RuntimeError('ASSEMBLY_GUARD_ACTIVE')
            rows = processes()
            state['processes_before'] = rows
            if [r['ProcessId'] for r in rows if r['Name'].lower() == 'sldworks.exe'] != [args.native_pid]:
                raise RuntimeError('EXACT_NATIVE_PID_REQUIRED')
            if any(r['Name'].lower() not in ('sldworks.exe', 'python.exe') or
                   r['Name'].lower() == 'python.exe' and r['ProcessId'] != os.getpid() for r in rows):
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
            with PENDING.open('x', encoding='utf-8') as f:
                json.dump(dict(worker=__file__, pid=args.native_pid, client_pid=os.getpid(),
                               phase='clearance_repair', run=str(run)), f)
            owned = True
            backup = run / 'before'
            backup.mkdir()
            for p in b.NATIVE.iterdir():
                if p.suffix.lower() in ('.sldprt', '.sldasm'):
                    shutil.copyfile(p, backup / p.name)
            changes = [('ground', 'HandleGripClearance', b.rect(b.X-15, -25, 70, 20), 10, -10, 10500),
                       ('right', 'PinQ_Clearance', b.rect(b.C-35, 5, 20, 4), 6, 0, 240)]
            state['parts'] = {}
            for name, label, profile, depth, start, removed in changes:
                state['stage'] = 'repair_' + name
                w.atomic(receipt, state)
                path = b.NATIVE / (name + '.sldprt')
                model = cast(base.app.OpenDoc6(str(path), 1, 1, '', 0, 0), 'IModelDoc2')
                old = snapshot(model)
                old_volume = api.volume_m3(model) * 1e9
                if any(f['name'] == label for f in old['features']):
                    raise RuntimeError('RELIEF_ALREADY_EXISTS')
                feature = api.cut_profile_from_plane(model, 'front', profile, depth_mm=depth, start_mm=start)
                feature.Name = label
                api.rebuild(model)
                checked = b.check(model, name)
                if abs(old_volume - checked['volume_mm3'] - removed) > .05:
                    raise RuntimeError('RELIEF_VOLUME_MISMATCH')
                if not set(identities(old)).issubset(set(identities(checked['health']))):
                    raise RuntimeError('EXISTING_FEATURE_IDENTITY_CHANGED')
                base.model = model
                if not base.save_as(path):
                    raise RuntimeError('PART_SAVE_FAILED')
                base.app.CloseDoc(model.GetTitle())
                saved_sha = w.sha(path)
                reopened = cast(base.app.OpenDoc6(str(path), 1, 3, '', 0, 0), 'IModelDoc2')
                reopened_check = b.check(reopened, name)
                base.app.CloseDoc(reopened.GetTitle())
                if w.sha(path) != saved_sha:
                    raise RuntimeError('PART_READONLY_REOPEN_CHANGED')
                state['parts'][name] = dict(feature=label, cut_profile_mm=profile, depth_mm=depth,
                    start_mm=start, removed_volume_mm3=old_volume-checked['volume_mm3'],
                    original_features_preserved=True, sha256=saved_sha, reopened=reopened_check)
                w.atomic(receipt, state)
                print('REPAIRED ' + name, flush=True)
            state['stage'] = 'rebuild_saved_assembly'
            w.atomic(receipt, state)
            model = cast(base.app.OpenDoc6(str(b.ASM), 2, 1, '', 0, 0), 'IModelDoc2')
            api.rebuild(model)
            state['assembly'] = b.observe(base.app, model)
            base.model = model
            if not base.save_as(b.ASM):
                raise RuntimeError('ASSEMBLY_SAVE_FAILED')
            b.close_own(base.app)
            assembly_sha = w.sha(b.ASM)
            model = cast(base.app.OpenDoc6(str(b.ASM), 2, 3, '', 0, 0), 'IModelDoc2')
            state['assembly_reopened'] = b.observe(base.app, model)
            b.close_own(base.app)
            if w.sha(b.ASM) != assembly_sha:
                raise RuntimeError('ASSEMBLY_READONLY_REOPEN_CHANGED')
            after = {p.name.lower(): w.sha(p) for p in b.NATIVE.iterdir()
                     if p.suffix.lower() in ('.sldprt', '.sldasm')}
            for name, digest in before.items():
                if name not in ('ground.sldprt', 'right.sldprt', 'six_bar_press.sldasm') and after[name] != digest:
                    raise RuntimeError('UNRELATED_NATIVE_CHANGED: ' + name)
            if sources() != frozen or any(w.sha(p) != digest for p, digest in inputs.items()):
                raise RuntimeError('FROZEN_SOURCE_OR_INPUT_CHANGED')
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:
                raise RuntimeError('DOCUMENTS_REMAIN')
            state.update(stage='completed_clearance_repair', native_after=after,
                         assembly_sha256=assembly_sha, finished_at=w.now())
            PENDING.rename(run / 'completed_guard.json')
            owned = False
            state['guard_retained'] = False
            w.atomic(receipt, state)
            print(json.dumps(dict(stage=state['stage'], state_file=str(receipt), assembly_sha256=assembly_sha)))
            return 0
    except Exception as exc:
        state.update(stage='needs_review', error=str(exc), traceback=traceback.format_exc())
        try:
            if owned and base is not None:
                b.close_own(base.app)
                if not base.app.GetDocuments() and base.app.ActiveDoc is None:
                    PENDING.rename(run / 'failed_returned_closed_guard.json')
                    owned = False
        except Exception as cleanup:
            state['cleanup_error'] = str(cleanup)
        state['guard_retained'] = owned
        w.atomic(receipt, state)
        print(state['traceback'], flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
