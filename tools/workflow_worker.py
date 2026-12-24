"""Single isolated stage process. No CAD work before locks and token validation."""
import argparse,site,sys,traceback
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'));sys.path.insert(0,str(ROOT/'tools'));site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'))
from core import workflow_runner as w

def main():
    p=argparse.ArgumentParser();p.add_argument('--run',required=True,type=Path);p.add_argument('--attempt',required=True,type=Path);a=p.parse_args()
    run=w.inside(ROOT/'output',a.run);attempt=w.inside(run/'attempts',a.attempt);job=w.read(attempt/'job.json')
    try:
        with w.lock(run/'worker.lock'),w.lock(ROOT/'output/.p6_cad.lock'):
            state=w.read(run/'state.json');w.validate(run,state,w.sources());row=state['stages'][job['stage']]
            if row['status']!='running' or row['attempts'][-1]['token']!=job['token'] or job['run_id']!=state['run_id']:raise w.IntegrityError('过期阶段进程，禁止操作 CAD')
            if w.sha(attempt/'job.json')!=row['attempts'][-1]['job_sha256'] or w.digest(job['config'])!=state['config_sha256']:raise w.IntegrityError('阶段输入已变化')
            from core.fixture_workflow import run_stage
            result=run_stage(job,attempt,run);w.atomic(attempt/'result.json',result)
        return 0
    except w.NeedsReview as exc:
        w.atomic(attempt/'pending_review.json',{'reason':str(exc)});print(exc,flush=True);return 3
    except BaseException as exc:
        w.atomic(attempt/'failure.json',{'error':str(exc),'type':type(exc).__name__});traceback.print_exc();return 1
if __name__=='__main__':raise SystemExit(main())
