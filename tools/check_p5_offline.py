"""Focused offline P5 checks using a workspace temporary directory."""
import argparse,contextlib,json,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tests'))
p=argparse.ArgumentParser();p.add_argument('--output',type=Path,default=ROOT/'output/p5_offline');args=p.parse_args();out=args.output.resolve()
if not out.is_relative_to(ROOT/'output'):raise ValueError('Test output must be within workspace output')
out.mkdir(exist_ok=True,parents=True);(out/'tmp').mkdir(exist_ok=True);tempfile.tempdir=str(out/'tmp')
names=['test_fillet_checks','test_fillet_operations','test_model_quality','test_checkpoints','test_pump_profiles','test_parameters','test_parameter_delivery','test_complex_fixture','test_assembly_session','test_assembly_verification','test_complex_delivery']
with (out/'checks.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
 result=unittest.TextTestRunner(verbosity=2).run(unittest.TestLoader().loadTestsFromNames(names))
data={'ok':result.wasSuccessful(),'tests':result.testsRun,'errors':len(result.errors),'failures':len(result.failures),'modules':names}
(out/'checks.json').write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');print(data)
raise SystemExit(not result.wasSuccessful())
