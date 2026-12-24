"""M3 plus existing mechanical/geometry regression checks, without live CAD."""
import contextlib,os,subprocess,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tests')]
from core import workflow_runner as w
from mechanics import assembly_contract as c
out=ROOT/'output/m3_checks';out.mkdir(exist_ok=True);(out/'tmp').mkdir(exist_ok=True);tempfile.tempdir=str(out/'tmp')
names=['test_m3_assembly','test_m2_loads','test_m2_expansion','test_m2','test_mechanics','test_drawing_requirements','test_workflow_runner','test_fillet_checks','test_fillet_operations','test_model_quality','test_checkpoints','test_pump_profiles','test_parameters','test_parameter_delivery','test_complex_fixture','test_assembly_session','test_assembly_verification','test_complex_delivery']
with (out/'checks.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):result=unittest.TextTestRunner(verbosity=2).run(unittest.TestLoader().loadTestsFromNames(names))
env=os.environ.copy();env['TEMP']=env['TMP']=str(out/'tmp');smoke=subprocess.run([sys.executable,'-X','utf8','tests/test_build_v2_smoke.py'],cwd=ROOT,env=env,capture_output=True,text=True,encoding='utf-8');(out/'v2_smoke.log').write_text(smoke.stdout+smoke.stderr,encoding='utf-8')
data={'ok':result.wasSuccessful() and smoke.returncode==0,'tests':result.testsRun,'errors':len(result.errors),'failures':len(result.failures),'v2_smoke':smoke.returncode==0,'sources_digest':w.digest(c.source_files()),'tool_sha256':w.sha(__file__),'modules':names};w.atomic(out/'checks.json',data);print(data);raise SystemExit(not data['ok'])
