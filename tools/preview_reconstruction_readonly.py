"""Preview one saved reconstruction item without saving or rebuilding its model."""
import argparse
import json
from pathlib import Path
import site
import sys
import traceback
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]
from core import workflow_runner as w

VIEWS = {'isometric': 7, 'front': 1, 'bottom': 6}


def load_target(state_path, item_id):
    source = w.inside(ROOT / 'output/reconstruction', state_path)
    state = w.read(source)
    if state.get('stage') not in ('completed', 'completed_with_rejections'):
        raise ValueError('COMPLETED_RUN_REQUIRED')
    rows = [row for row in state.get('items', []) if row.get('id') == item_id]
    if len(rows) != 1 or not rows[0].get('native') or not rows[0].get('sha256'):
        raise ValueError('ONE_SAVED_NATIVE_ITEM_REQUIRED')
    row = rows[0]
    native = w.inside(source.parent, row['native'])
    if native.suffix.lower() != '.sldprt' or w.sha(native) != row['sha256']:
        raise ValueError('NATIVE_BINDING_MISMATCH')
    return source, row, native


def load_cached_preview(source, row, native, state_path, views):
    """Return only hash-bound existing pictures; never attach to SolidWorks."""
    if state_path is None:
        entry = row.get('preview')
        if not entry:
            raise ValueError('SAVED_PROGRESS_PREVIEW_UNAVAILABLE')
        directory = source.parent
        entries = [entry]
    else:
        path = w.inside(ROOT / 'output/reconstruction', state_path)
        cached = w.read(path)
        if (cached.get('stage') != 'completed'
            or Path(cached.get('source_state', '')).resolve() != source
            or Path(cached.get('native', '')).resolve() != native
            or cached.get('sha256') != row['sha256']
            or cached.get('bindings', {}).get(str(source)) != w.sha(source)
            or cached.get('bindings', {}).get(str(native)) != row['sha256']):
            raise ValueError('CACHED_PREVIEW_BINDING_MISMATCH')
        directory = path.parent
        entries = cached.get('previews', [])
    found = {}
    for entry in entries:
        image = w.inside(directory, directory / entry['path'])
        name = entry.get('view', image.stem)
        if image.suffix.lower() != '.png' or name in found or w.sha(image) != entry['sha256']:
            raise ValueError('CACHED_PREVIEW_IMAGE_MISMATCH')
        found[name] = dict(path=str(image), sha256=entry['sha256'])
    if any(name not in found for name in views):
        raise ValueError('CACHED_VIEW_UNAVAILABLE')
    return dict(stage='cached_preview', item_id=row['id'], native=str(native), sha256=row['sha256'],
                source_status=row.get('status'), previews=[found[name] for name in dict.fromkeys(views)],
                cad_calls=0, engineering_accepted=False,
                scope='Existing hash-bound images only; original acceptance unchanged')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('state')
    ap.add_argument('--item', required=True)
    ap.add_argument('--native-pid', type=int)
    ap.add_argument('--output')
    ap.add_argument('--views', nargs='+', choices=VIEWS)
    ap.add_argument('--check-only', action='store_true')
    cache = ap.add_mutually_exclusive_group()
    cache.add_argument('--cached', action='store_true', help='Show the saved progress picture; no CAD access.')
    cache.add_argument('--cached-state', help='Reuse pictures from this completed preview state; no CAD access.')
    args = ap.parse_args(argv)
    args.views = args.views or (['isometric'] if args.cached else ['isometric', 'bottom'])
    source, row, native = load_target(args.state, args.item)
    if args.cached or args.cached_state:
        if args.native_pid or args.output:
            raise ValueError('CACHED_PREVIEW_CANNOT_REQUEST_NATIVE_EXECUTION')
        print(json.dumps(load_cached_preview(source, row, native, args.cached_state, args.views),
                         ensure_ascii=False, indent=2))
        return 0
    bindings = {str(p): w.sha(p) for p in (source, native, Path(__file__))}
    result = dict(stage='preflight', started_at=w.now(), item_id=args.item,
                  native_pid=args.native_pid, native=str(native), sha256=row['sha256'],
                  source_state=str(source), source_status=row.get('status'), bindings=bindings,
                  engineering_accepted=False, scope='read-only visual evidence; original acceptance unchanged')
    if args.check_only:
        print('Saved item and native SHA verified; no CAD access.')
        return 0
    if not args.native_pid or args.native_pid <= 0 or not args.output:
        raise ValueError('EXPLICIT_NATIVE_PID_AND_OUTPUT_REQUIRED')
    out = w.inside(ROOT / 'output/reconstruction', args.output)
    out.mkdir(parents=True, exist_ok=False)
    frozen = w.sources()
    result['source_digest'] = w.digest(frozen)
    w.atomic(out / 'state.json', result)
    pending = ROOT / 'output/assembly_reconstruction/native_call_pending.json'
    try:
        with w.lock(ROOT / 'output/.p6_cad.lock'):
            from m3_native_guard import require_clear
            require_clear(ROOT)
            if pending.exists():
                raise RuntimeError('NATIVE_STATE_REQUIRES_REVIEW')
            site.addsitedir(str(ROOT / 'output/p1_runtime/pywin32'))
            from bridge.sw_session import SWSession, cast
            from core import api_functions as api
            from PIL import Image
            session = SWSession.attach_existing(args.native_pid, visible=True)
            if session.app.GetDocuments() or session.app.ActiveDoc is not None:
                raise RuntimeError('IDLE_SESSION_REQUIRED')
            # Recheck after obtaining the lock and before opening anything.
            if any(w.sha(p) != digest for p, digest in bindings.items()):
                raise RuntimeError('REVIEW_BINDING_CHANGED')
            with pending.open('x', encoding='utf-8') as f:
                json.dump(dict(token=uuid4().hex, run=str(out), pid=args.native_pid,
                               operation='read_only_preview', bindings=bindings), f)
            result['stage'] = 'opening'
            w.atomic(out / 'state.json', result)
            raw = session.app.OpenDoc6(str(native), 1, 3, '', 0, 0)
            if raw is None:
                raise RuntimeError('READ_ONLY_OPEN_FAILED')
            session.model = cast(raw, 'IModelDoc2')
            if Path(session.model.GetPathName()).resolve() != native:
                raise RuntimeError('OPENED_WRONG_DOCUMENT')
            result['feature_tree'] = api.feature_tree(session.model)
            result['previews'] = []
            for name in dict.fromkeys(args.views):
                session.model.ShowNamedView2('', VIEWS[name])
                session.model.ViewZoomtofit2()
                # Leave a margin when the bitmap aspect differs from the CAD viewport.
                session.model.ViewZoomout()
                session.model.ViewZoomout()
                session.model.GraphicsRedraw2()
                bmp = out / (name + '.bmp')
                png = bmp.with_suffix('.png')
                if not session.model.SaveBMP(str(bmp), 900, 700):
                    raise RuntimeError('PREVIEW_FAILED: ' + name)
                with Image.open(bmp) as im:
                    im.convert('RGB').save(png)
                bmp.unlink()
                result['previews'].append(dict(path=png.name, sha256=w.sha(png)))
            if Path(session.model.GetPathName()).resolve() != native:
                raise RuntimeError('OWNERSHIP_CHANGED_BEFORE_CLOSE')
            session.close_current()
            if session.app.GetDocuments() or session.app.ActiveDoc is not None:
                raise RuntimeError('OWNED_DOCUMENT_REMAINS')
            if any(w.sha(p) != digest for p, digest in bindings.items()) or w.sources() != frozen:
                raise RuntimeError('REVIEW_BINDING_CHANGED')
            result.update(stage='completed', finished_at=w.now(), open_documents=[],
                          read_only_sha_verified=True)
            w.atomic(out / 'state.json', result)
            pending.rename(out / 'native_operation_completed.json')
            print('Read-only previews saved; native SHA unchanged, session empty.')
            return 0
    except BaseException as exc:
        result.update(stage='error', error=str(exc), traceback=traceback.format_exc())
        w.atomic(out / 'state.json', result)
        # Preserve a pending native operation for explicit review after any error.
        raise


if __name__ == '__main__':
    raise SystemExit(main())
