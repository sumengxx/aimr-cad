"""Persist M0 fault controls and P6 regressions without SolidWorks."""
import contextlib,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'tests'),str(ROOT/'src')]
from core import workflow_runner as w
out=ROOT/'output/m0_m1_checks';out.mkdir(exist_ok=True);(out/'tmp').mkdir(exist_ok=True);tempfile.tempdir=str(out/'tmp')
names=['test_mechanics','test_workflow_runner']
with (out/'checks.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
    result=unittest.TextTestRunner(verbosity=2).run(unittest.TestLoader().loadTestsFromNames(names))
data={'ok':result.wasSuccessful(),'tests':result.testsRun,'errors':len(result.errors),'failures':len(result.failures),'modules':names}
w.atomic(out/'checks.json',data);print(data);raise SystemExit(not data['ok'])
