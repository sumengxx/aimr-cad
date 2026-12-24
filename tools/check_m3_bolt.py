"""New receipts for regression; never overwrite historical M3 checks."""
import contextlib,os,subprocess,sys,tempfile,unittest
from pathlib import Path
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tests')]
from core import workflow_runner as w
out=ROOT/'output/m3_bolt_checks'/uuid4().hex[:12];out.mkdir(parents=True);(out/'tmp').mkdir();tempfile.tempdir=str(out/'tmp')
initial_sources_digest=w.digest(w.sources())
names=['test_m3_solver_selection','test_m3_global_contact_gui','test_m3_contact_component_once','test_m3_contact_component_persist_once','test_saved_read_batch_review','test_m3_session_binding','test_m3_probe_lifecycle','test_m3_native_macro','test_m3_native_guard','test_bolt_batch_stop','test_bolt_probe_io','test_bolted_probe','test_m3_assembly','test_m2_loads','test_m2_expansion','test_m2','test_mechanics','test_drawing_requirements','test_workflow_runner','test_fillet_checks','test_fillet_operations','test_model_quality','test_checkpoints','test_pump_profiles','test_parameters','test_parameter_delivery','test_complex_fixture','test_assembly_session','test_assembly_verification','test_complex_delivery']
with (out/'checks.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):result=unittest.TextTestRunner(verbosity=2).run(unittest.TestLoader().loadTestsFromNames(names))
env=os.environ.copy();env['TEMP']=env['TMP']=str(out/'tmp');smoke=subprocess.run([sys.executable,'-X','utf8','tests/test_build_v2_smoke.py'],cwd=ROOT,env=env,capture_output=True,text=True,encoding='utf-8');(out/'v2_smoke.log').write_text(smoke.stdout+smoke.stderr,encoding='utf-8')
final_sources_digest=w.digest(w.sources());sources_unchanged=initial_sources_digest==final_sources_digest
data={'ok':result.wasSuccessful() and smoke.returncode==0 and sources_unchanged,'tests':result.testsRun,'errors':len(result.errors),'failures':len(result.failures),'v2_smoke':smoke.returncode==0,'sources_digest':final_sources_digest,'initial_sources_digest':initial_sources_digest,'sources_unchanged':sources_unchanged,'tool_sha256':w.sha(__file__),'modules':names};w.atomic(out/'checks.json',data);print(out,data);raise SystemExit(not data['ok'])
