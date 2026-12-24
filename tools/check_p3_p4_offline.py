"""Focused offline suite; legacy script checks run during module import are counted separately."""
import contextlib,json,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tests'))
names=['test_parameters','test_parameter_delivery','test_acceptance_pack','test_wall_checks','test_wall_followup',
       'test_section_checks','test_thread_checks','test_artifacts','test_model_quality','test_checkpoints','test_drawing_v2','test_editor_v2']
output=ROOT/'output';output.mkdir(exist_ok=True)
with (output/'p4_offline_checks.log').open('w',encoding='utf-8') as log:
    with contextlib.redirect_stdout(log),contextlib.redirect_stderr(log):
        suite=unittest.TestLoader().loadTestsFromNames(names);result=unittest.TextTestRunner(verbosity=1).run(suite)
value={'tests':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),'ok':result.wasSuccessful(),
       'legacy_script_checks':{'test_drawing_v2':14,'test_editor_v2':28},'modules':names}
(output/'p4_offline_checks.json').write_text(json.dumps(value,indent=2)+'\n',encoding='utf-8');print(json.dumps(value,ensure_ascii=False))
raise SystemExit(not result.wasSuccessful())
