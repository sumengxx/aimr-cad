"""Fail closed when a timed-out native call has an unknown server state."""
import json
from pathlib import Path

PENDING='output/m3_bolt_probe/native_call_pending.json'


def require_clear(root):
    path=Path(root)/PENDING
    if path.exists():
        raise RuntimeError('NATIVE_STATE_REQUIRES_REVIEW: '+str(path))


def mark_pending(root,receipt):
    path=Path(root)/PENDING
    path.parent.mkdir(parents=True,exist_ok=True)
    # Never overwrite the first unresolved call or imply that killing its
    # Python client cancelled the server. Recovery is a separate reviewed step.
    with path.open('x',encoding='utf-8') as stream:
        json.dump(receipt,stream,ensure_ascii=False,indent=2)
        stream.write('\n')
    return path
