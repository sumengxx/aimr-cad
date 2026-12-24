"""Persist a live native operation before dispatch; retire only after clean success."""
import os
from pathlib import Path
from core import workflow_runner as w
from m3_native_guard import PENDING,mark_pending


class ProbeLifecycle:
    def __init__(self,root,folder,data):
        self.root=Path(root);self.folder=Path(folder);self.data=data
        self.token=self.folder.name

    def persist(self):w.atomic(self.folder/'evidence.json',self.data)

    def arm(self):
        mark_pending(self.root,{'review':str(self.folder),'token':self.token,
            'worker_pid':os.getpid(),'reason':'LIVE_PROBE_NOT_YET_COMPLETED',
            'recorded_at':w.now(),'server_call_cancelled':False})
        self.data['native_operation_reserved']=True
        self.persist()

    def require_owner(self):
        record=w.read(self.root/PENDING)
        if record.get('token')!=self.token or Path(record['review']).resolve()!=self.folder.resolve():
            raise RuntimeError('NATIVE_GUARD_OWNER_MISMATCH')

    def run_analysis(self,study):
        # Deliberately synchronous. No thread, timeout, task launch, or polling
        # advances to result getters while RunAnalysis is outstanding.
        self.require_owner()
        if 'solver_started_at' in self.data:raise RuntimeError('ANALYSIS_ALREADY_DISPATCHED')
        self.data.update(solver_started_at=w.now(),solver_call_returned=False)
        self.persist()
        code=study.RunAnalysis()
        self.data.update(solver_returned_at=w.now(),solver_call_returned=True,
                         solver_return_type=type(code).__name__,solver_error=code if type(code) is int else None)
        self.persist()
        if type(code) is not int:raise RuntimeError('SOLVER_RETURN_CODE_TYPE')
        return code

    def finish(self,cleanup):
        if (self.data.get('stage')!='completed' or self.data.get('error')
                or self.data.get('solver_call_returned') is not True
                or type(self.data.get('solver_error')) is not int or self.data['solver_error']!=0):
            self.data['cleanup_deferred']=True
            self.persist()
            return
        try:
            pending=self.root/PENDING
            self.require_owner()
            # Unknown or interrupted calls never enter this branch.
            cleanup()
            pending.rename(self.folder/'native_operation_completed.json')
            self.data.update(cleanup_deferred=False,native_operation_completed_at=w.now())
        except BaseException as exc:
            self.data.update(cleanup_deferred=True,error=str(exc),stage='cleanup_error')
            self.persist()
            raise
        self.persist()
