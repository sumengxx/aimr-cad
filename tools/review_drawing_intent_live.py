"""Read sketch constraint states and drawing projection matrices; never save inputs."""
import argparse
from pathlib import Path
import site
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'src')]
site.addsitedir(str(ROOT / 'output/p1_runtime/pywin32'))
from core import native_session_guard, native_feature_state, workflow_runner as w
from drawing import presentation


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--model', required=True)
    ap.add_argument('--drawing', required=True)
    ap.add_argument('--native-pid', required=True, type=int)
    ap.add_argument('--output', required=True)
    args = ap.parse_args()
    model, drawing = [w.inside(ROOT, ROOT / p) for p in (args.model, args.drawing)]
    out = w.inside(ROOT / 'output', ROOT / args.output)
    if out.exists():
        raise RuntimeError('NEW_REVIEW_RECEIPT_REQUIRED')
    hashes = {str(p): w.sha(p) for p in (model, drawing)}
    start = time.perf_counter()
    with native_session_guard.session(args.native_pid, inputs=[Path(__file__), model, drawing],
                                      instruction=dict(operation='readonly_authoring_review', hashes=hashes)) as (base, receipt):
        from bridge.sw_session import cast
        from drawing.session import DrawingSession
        session = DrawingSession(base_session=base)
        session.part = cast(base.app.OpenDoc6(str(model), 1, 3, '', 0, 0), 'IModelDoc2')
        intent = native_feature_state.sketch_constraints(session.part)
        session.model = cast(base.app.OpenDoc6(str(drawing), 3, 3, '', 0, 0), 'IModelDoc2')
        session.drawing = cast(session.model, 'IDrawingDoc')
        views = presentation.observe(session)
        docs = [cast(d, 'IModelDoc2') for d in base.app.GetDocuments() or ()]
        if any(Path(d.GetPathName()).resolve() not in {model, drawing} for d in docs):
            raise RuntimeError('FOREIGN_DOCUMENT_APPEARED')
        for doc in docs:
            base.app.CloseDoc(doc.GetTitle())
        if any(w.sha(p) != h for p, h in hashes.items()):
            raise RuntimeError('READONLY_INPUT_CHANGED')
        result = dict(observed_at=w.now(), operation='readonly_authoring_review',
                      authoring=intent, drawing=views, saved_hashes=hashes,
                      session_receipt=str(receipt), solver_calls=0, engineering_accepted=False,
                      manufacturing_accepted=False, elapsed_s=time.perf_counter()-start)
        w.atomic(out, result)
    print('READONLY_AUTHORING_REVIEW_RECORDED')


if __name__ == '__main__':
    main()
