"""Explicitly rebind and reopen a copied, already verified pump core."""
import argparse
import json
from pathlib import Path
import shutil
import site
import sys
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--native-pid',required=True,type=int);args=ap.parse_args()
    run=ROOT/'output/assembly_reconstruction/pump_20261026/core/live_4';source=w.read(run/'state.json')
    assert source['stage']=='completed_with_open_requirements' and source['read_only_reopen_verified']
    out=ROOT/'deliverables/gear_pump_core_20261026';out.mkdir(parents=True,exist_ok=False)
    pending=ROOT/'output/assembly_reconstruction/native_call_pending.json'
    originals={source['saved']:source['sha256'],**{str(run/'components'/r['path']):r['sha256'] for r in source['component_inventory']}}
    assert all(w.sha(p)==h for p,h in originals.items())
    paths={int(n):out/'components'/Path(p).name for n,p in source['components'].items()}
    (out/'components').mkdir()
    for n,p in source['components'].items():shutil.copyfile(p,paths[int(n)])
    asm=out/Path(source['saved']).name;shutil.copyfile(source['saved'],asm)
    for name in ('assembled.png','internal_core.png','layout.json'):shutil.copyfile(run/name,out/name)
    with w.lock(ROOT/'output/.p6_cad.lock'):
        from bridge.sw_session import SWSession,cast
        from assembly.session import AssemblySession
        from build_pump_core_live import snapshot,close_owned
        from m3_native_guard import require_clear
        require_clear(ROOT)
        if pending.exists():raise RuntimeError('NATIVE_STATE_REQUIRES_REVIEW')
        base=SWSession.attach_existing(args.native_pid,visible=True)
        if base.app.GetDocuments() or base.app.ActiveDoc is not None:raise RuntimeError('IDLE_SESSION_REQUIRED')
        with pending.open('x',encoding='utf-8') as f:json.dump(dict(token=uuid4().hex,run=str(out),pid=args.native_pid),f)
        w.atomic(out/'native_state.json',dict(stage='rebind',pid=args.native_pid,source_digest=w.digest(w.sources()),runner_sha256=w.sha(__file__)))
        for n,old in source['components'].items():
            if not base.app.ReplaceReferencedDocument(str(asm),str(old),str(paths[int(n)])):raise RuntimeError('REFERENCE_REBIND_FAILED: '+str(n))
        rebound_hash=w.sha(asm)
        raw=base.app.OpenDoc6(str(asm),2,3,'',0,0)
        if raw is None:raise RuntimeError('REBOUND_ASSEMBLY_OPEN_FAILED')
        s=AssemblySession(base_session=base);s.model=cast(raw,'IModelDoc2');s.assembly=cast(raw,'IAssemblyDoc')
        observed=snapshot(s,paths)
        close_owned(base.app,asm,paths.values())
        if w.sha(asm)!=rebound_hash:raise RuntimeError('READ_ONLY_PACKAGE_CHANGED')
        if any(w.sha(p)!=h for p,h in originals.items()):raise RuntimeError('ORIGINAL_CHANGED')
        if any(w.sha(paths[int(n)])!=w.sha(p) for n,p in source['components'].items()):raise RuntimeError('COPIED_COMPONENT_CHANGED')
        w.atomic(out/'native_state.json',dict(stage='completed_with_open_requirements',pid=args.native_pid,finished_at=w.now(),source_digest=w.digest(w.sources()),runner_sha256=w.sha(__file__),source_assembly_sha256=source['sha256'],saved=str(asm),sha256=rebound_hash,observed=observed,method='Explicit ReplaceReferencedDocument on all eight copied components; then read-only reopen and actual-reference/pose/mate/interference checks',source_files_unchanged=True,open_documents=[]))
        pending.rename(out/'native_operation_completed.json')
        print('Package references rebound and verified: '+str(asm),flush=True)
    return 0


if __name__=='__main__':raise SystemExit(main())
