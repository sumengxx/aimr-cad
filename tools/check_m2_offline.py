"""M2 gates plus M0, drawing, P5 and P6 regressions, separate from live FEA."""
import contextlib,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tests')]
from core import workflow_runner as w
out=ROOT/'output/m2_checks';out.mkdir(exist_ok=True);(out/'tmp').mkdir(exist_ok=True);tempfile.tempdir=str(out/'tmp')
names=['test_m2','test_mechanics','test_drawing_requirements','test_workflow_runner','test_fillet_checks','test_fillet_operations','test_model_quality','test_checkpoints','test_pump_profiles','test_parameters','test_parameter_delivery','test_complex_fixture','test_assembly_session','test_assembly_verification','test_complex_delivery']
with (out/'checks.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
    result=unittest.TextTestRunner(verbosity=2).run(unittest.TestLoader().loadTestsFromNames(names))
data={'ok':result.wasSuccessful(),'tests':result.testsRun,'errors':len(result.errors),'failures':len(result.failures),'modules':names};w.atomic(out/'checks.json',data);print(data);raise SystemExit(not data['ok'])
