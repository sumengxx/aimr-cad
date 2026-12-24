"""Qualify downloaded STEP references without claiming native design history."""
import argparse
from pathlib import Path
import shutil
import site
import sys
import time
import traceback
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'src'), str(ROOT / 'tools')]
from core import workflow_runner as w
from verify_datum_cuts_live import frozen_sources


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--native-pid', type=int, required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('steps', nargs='+')
    args = parser.parse_args()
    files = [w.inside(ROOT / 'output', ROOT / p) for p in args.steps]
    if any(p.suffix.lower() not in ('.step', '.stp') or not p.is_file() or p.stat().st_size == 0 for p in files):
        raise ValueError('NONEMPTY_STEP_REFERENCES_REQUIRED')
    out = w.inside(ROOT / 'output', ROOT / args.output)
    out.mkdir(parents=True, exist_ok=False)
    bindings = {str(p): w.sha(p) for p in files}
    frozen = frozen_sources()
    state = dict(stage='preflight', native_pid=args.native_pid, started_at=w.now(),
                 input_bindings=bindings, source_digest=w.digest(frozen), items=[],
                 engineering_accepted=False, native_design_history=False, solver_calls=0)
    timer = time.perf_counter()
    pending = ROOT / 'output/assembly_reconstruction/native_call_pending.json'
    w.atomic(out / 'state.json', state)
    try:
        with w.lock(ROOT / 'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            require_clear(ROOT)
            if pending.exists():
                raise RuntimeError('NATIVE_STATE_REQUIRES_REVIEW')
            site.addsitedir(str(ROOT / 'output/p1_runtime/pywin32'))
            from bridge.sw_session import SWSession, cast
            from core import api_functions as api, native_feature_state as health
            from run_reconstruct import preview
            base = SWSession.attach_existing(args.native_pid, visible=True)
            if base.app.GetDocuments() or base.app.ActiveDoc is not None:
                raise RuntimeError('IDLE_SESSION_REQUIRED')
            state['native_revision'] = base.app.RevisionNumber()
            w.atomic(out / 'source_manifest.json', dict(sources=frozen, input_bindings=bindings))
            for relative in frozen:
                dest = out / 'source' / relative
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / relative, dest)
            with pending.open('x', encoding='utf-8') as stream:
                import json
                json.dump(dict(token=uuid4().hex, run=str(out), pid=args.native_pid,
                               operation='read_step_and_save_imported_reference'), stream)
            for path in files:
                row = dict(source=str(path), source_sha256=bindings[str(path)], stage='importing')
                state['items'].append(row)
                w.atomic(out / 'state.json', state)
                started = time.perf_counter()
                data = base.app.GetImportFileData(str(path))
                model = base.model = cast(base.app.LoadFile4(str(path), 'r', data, 0), 'IModelDoc2')
                if model is None:
                    raise RuntimeError('STEP_IMPORT_RETURNED_NO_DOCUMENT')
                base.app.ActivateDoc2(model.GetTitle(), False, 0)
                row['document_type'] = model.GetType()
                row['import_s'] = time.perf_counter()-started
                row['native_health'] = health.snapshot(model)
                if row['document_type'] != 1:
                    row.update(stage='opened_as_assembly_not_part_qualified', qualified=False,
                               reason='Assembly dependency and mate audit required separately')
                    base.close_current()
                    if base.app.GetDocuments() or base.app.ActiveDoc is not None:
                        raise RuntimeError('IMPORTED_ASSEMBLY_DEPENDENCIES_REMAIN')
                    continue

                def observe():
                    part = cast(model, 'IPartDoc')
                    solids = [cast(b, 'IBody2') for b in (part.GetBodies2(0, False) or ())]
                    sheets = list(part.GetBodies2(1, False) or ())
                    rows = []
                    for body in solids:
                        mass = body.GetMassProperties(1)
                        rows.append(dict(name=str(body.Name), check_code=body.Check2(),
                                         bounds_mm=[float(v)*1000 for v in body.GetBodyBox()],
                                         volume_mm3=float(mass[3])*1e9))
                    h = health.snapshot(model)
                    dims, box = api.read_part_box_m(model)
                    return dict(solid_bodies=rows, sheet_body_count=len(sheets),
                                dims_mm=[float(v)*1000 for v in dims], bounds_mm=[float(v)*1000 for v in box],
                                volume_mm3=sum(r['volume_mm3'] for r in rows), health=h,
                                ok=bool(rows) and not sheets and h['healthy']
                                   and all(r['check_code']==0 and r['volume_mm3']>0 for r in rows))

                row['imported'] = observe()
                preview(model, out / (path.stem + '.png'))
                saved = out / (path.stem + '.sldprt')
                if not base.save_as(saved) or not saved.is_file():
                    raise RuntimeError('IMPORTED_REFERENCE_SAVE_FAILED')
                sha = w.sha(saved)
                base.close_current()
                model = base.model = cast(base.app.OpenDoc6(str(saved), 1, 3, '', 0, 0), 'IModelDoc2')
                if model is None or Path(model.GetPathName()).resolve() != saved:
                    raise RuntimeError('IMPORTED_REFERENCE_REOPEN_FAILED')
                row['reopened'] = observe()
                base.close_current()
                before, after = row['imported'], row['reopened']
                preserved = (len(before['solid_bodies']) == len(after['solid_bodies'])
                             and abs(before['volume_mm3']-after['volume_mm3']) <= max(.001,abs(before['volume_mm3'])*1e-9)
                             and max(abs(a-b) for a,b in zip(before['bounds_mm'],after['bounds_mm'])) < .001)
                row.update(stage='completed', native=str(saved), native_sha256=sha,
                           readonly_sha_unchanged=w.sha(saved)==sha, geometry_preserved=preserved,
                           qualified=before['ok'] and after['ok'] and preserved and w.sha(saved)==sha,
                           classification='Imported supplier reference; editable imported bodies, no reconstructed design history')
                if base.app.GetDocuments() or base.app.ActiveDoc is not None:
                    raise RuntimeError('OWNED_DOCUMENTS_REMAIN')
                w.atomic(out / 'state.json', state)
                print(path.name + ': imported/reopened; qualified=' + str(row['qualified']), flush=True)
            if frozen_sources() != frozen or any(w.sha(p) != sha for p,sha in bindings.items()):
                raise RuntimeError('SOURCE_OR_INPUT_BINDING_CHANGED')
            state.update(stage='completed', finished_at=w.now(), elapsed_s=time.perf_counter()-timer,
                         open_documents=[], qualified=sum(bool(r.get('qualified')) for r in state['items']))
            state['qualification_status'] = 'passed' if state['qualified'] == len(state['items']) else 'needs_review'
            w.atomic(out / 'state.json', state)
            pending.rename(out / 'native_operation_completed.json')
            return 0 if state['qualification_status'] == 'passed' else 2
    except BaseException as exc:
        state.update(stage='failed_needs_review', error=type(exc).__name__+': '+str(exc),
                     traceback=traceback.format_exc(), finished_at=w.now())
        w.atomic(out / 'state.json', state)
        raise


if __name__ == '__main__':
    raise SystemExit(main())
