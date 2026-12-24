"""Archive only this returned worker's guard after exact PID/document cleanup."""
import json,os,site,sys,time,traceback
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w
from probe_motion_live import processes
from audit_slider_crank_live import close_own

def main():
    out=ROOT/'output/motion_practice/slider_crank_20261029'
    pending=ROOT/'output/assembly_reconstruction/native_call_pending.json'
    state={'started_at':w.now(),'stage':'preflight'};frozen=w.sources()
    try:
        with w.lock(ROOT/'output/.p6_cad.lock'):
            from bridge.sw_session import SWSession,cast
            from win32com.client import Dispatch
            guard=w.read(pending);rows=processes();state['processes_before']=rows;state['guard']=guard
            if guard['worker']!='slider_crank_motion.cs' or Path(guard['run']).resolve()!=out:raise RuntimeError('NOT_OWNED_GUARD')
            if any(r['ProcessId']==guard['client_pid'] for r in rows):raise RuntimeError('WORKER_STILL_ACTIVE')
            # The exact returned executable PID is also checked independent of the narrow process helper.
            import subprocess
            check=subprocess.run(['powershell','-NoProfile','-Command',f"if(Get-Process -Id {int(guard['client_pid'])} -ErrorAction SilentlyContinue){{exit 9}}"],capture_output=True)
            if check.returncode!=0:raise RuntimeError('OWNER_PID_PRESENT')
            if [r['ProcessId'] for r in rows if r['Name'].lower()=='sldworks.exe']!=[guard['pid']]:raise RuntimeError('EXACT_NATIVE_PID_REQUIRED')
            if any(r['Name'].lower() not in ('sldworks.exe','python.exe') or (r['Name'].lower()=='python.exe' and r['ProcessId']!=os.getpid()) for r in rows):raise RuntimeError('OTHER_WORKER_ACTIVE')
            app=cast(Dispatch('SldWorks.Application'),'ISldWorks')
            if app.GetProcessID()!=guard['pid']:raise RuntimeError('CLASS_BIND_DIFFERENT_PID')
            def docs():
                return [{'path':cast(x,'IModelDoc2').GetPathName(),'title':cast(x,'IModelDoc2').GetTitle()} for x in app.GetDocuments() or ()]
            state['documents_before']=docs();w.atomic(out/'returned_worker_cleanup.json',state)
            close_own(app)
            state['documents_after']=docs();state['active_doc_present']=app.ActiveDoc is not None
            if state['documents_after'] or state['active_doc_present']:raise RuntimeError('UNOWNED_OR_REMAINING_DOCUMENTS')
            if w.sources()!=frozen:raise RuntimeError('SOURCES_CHANGED')
            target=out/('csharp_returned_worker_guard_archived_'+str(time.time_ns())+'.json')
            pending.rename(target);state.update(stage='returned_worker_closed_guard_archived',guard_archive=str(target),finished_at=w.now())
            w.atomic(out/'returned_worker_cleanup.json',state);print(json.dumps(state,ensure_ascii=False));return 0
    except Exception as exc:
        state.update(stage='needs_review',error=str(exc),traceback=traceback.format_exc());w.atomic(out/'returned_worker_cleanup.json',state);print(state['traceback']);return 1

if __name__=='__main__':raise SystemExit(main())
