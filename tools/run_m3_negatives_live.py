"""Run the three predeclared M3 negative controls, serially under workflow CAD locks."""
import site,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];site.addsitedir(str(ROOT/'output/p1_runtime/pywin32'));sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w
from mechanics import assembly_workflow as flow

def main():
    rows=[]
    for name,expected in [('disconnected_run1','failed'),('overload_run1','failed'),('wrong_position_run1','unverified')]:
        directory=ROOT/'output/m3_assembly'/name;result=flow.execute(directory);state=w.read(directory/'state.json');rows.append({'run':name,'expected':expected,'assessment':result,'ok':result['mechanical_status']==expected and result['engineering_accepted'] is False,'state_sha256':w.sha(directory/'state.json'),'analysis_attempts':len(state['attempts'])});print(name,result,flush=True)
    receipt={'ok':all(r['ok'] for r in rows),'runs':rows};w.atomic(ROOT/'output/m3_assembly/negative_batch.json',receipt);return not receipt['ok']

if __name__=='__main__':raise SystemExit(main())
