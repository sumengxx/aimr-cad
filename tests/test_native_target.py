"""Wrong target/session rejection before mutation; real cross-process lock test."""
from pathlib import Path
from types import SimpleNamespace
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from bridge import native_target
from core import workflow_runner as w


class NativeTargetTests(unittest.TestCase):
    def setUp(self):
        self.path=ROOT/'output/session_target_guard_20261028/A.sldprt'
        self.config=SimpleNamespace(Name='Default')
        self.model=SimpleNamespace(GetPathName=Mock(return_value=str(self.path)),
            GetType=Mock(return_value=1),
            ConfigurationManager=SimpleNamespace(ActiveConfiguration=self.config))
        self.app=SimpleNamespace(GetProcessID=Mock(return_value=1234),ActiveDoc=self.model)
        self.cast=patch.object(native_target,'cast',side_effect=lambda obj,_:obj).start()
        self.addCleanup(patch.stopall)

    def check(self):
        return native_target.require_target(self.app,self.model,native_pid=1234,path=self.path,configuration='Default')

    def test_exact_bound_path_pid_and_configuration_pass(self):
        result=self.check();self.assertEqual(result['path'],str(self.path.resolve()))

    def test_changed_pid_refuses_before_document_queries(self):
        self.app.GetProcessID.return_value=4321
        with self.assertRaisesRegex(RuntimeError,'PID_CHANGED'):self.check()
        self.model.GetPathName.assert_not_called()

    def test_unbound_target_does_not_fall_back_to_active_document(self):
        with self.assertRaisesRegex(RuntimeError,'DOCUMENT_NOT_BOUND'):
            native_target.require_target(self.app,None,native_pid=1234,path=self.path,configuration='Default')

    def test_active_b_cannot_authorize_edit_on_a(self):
        self.app.ActiveDoc=SimpleNamespace(GetPathName=lambda:str(self.path.with_name('B.sldprt')))
        with self.assertRaisesRegex(RuntimeError,'NOT_ACTIVE'):self.check()

    def test_same_basename_in_other_directory_is_not_the_target(self):
        self.model.GetPathName.return_value=str(self.path.parent/'other'/'A.sldprt')
        with self.assertRaisesRegex(RuntimeError,'PATH_CHANGED'):self.check()

    def test_unsaved_or_closed_active_document_refuses(self):
        for active in (None,SimpleNamespace(GetPathName=lambda:'')):
            self.app.ActiveDoc=active
            with self.assertRaisesRegex(RuntimeError,'NOT_ACTIVE'):self.check()

    def test_changed_configuration_refuses(self):
        self.config.Name='Variant'
        with self.assertRaisesRegex(RuntimeError,'CONFIGURATION_CHANGED'):self.check()

    def test_assembly_cannot_be_used_by_part_depth_editor(self):
        self.model.GetType.return_value=2
        with self.assertRaisesRegex(RuntimeError,'PART_REQUIRED'):self.check()

    def test_target_identity_must_be_explicit(self):
        for path,config,pid in [('A.sldprt','Default',1234),(self.path,'',1234),(self.path,'Default',True)]:
            with self.subTest(path=path,config=config,pid=pid),self.assertRaises(ValueError):
                native_target.require_target(self.app,self.model,native_pid=pid,path=path,configuration=config)


class NativeWorkerLockTests(unittest.TestCase):
    def test_another_process_is_rejected_until_owner_releases_kernel_lock(self):
        base=ROOT/'output/session_target_guard_20261028/test_tmp';base.mkdir(parents=True,exist_ok=True)
        code='''import sys
sys.path.insert(0,sys.argv[1])
from core import workflow_runner as w
try:
    with w.lock(sys.argv[2]): print("ACQUIRED")
except w.Busy:
    print("BUSY")
    raise SystemExit(17)
'''
        with tempfile.TemporaryDirectory(dir=base) as folder:
            path=Path(folder)/'worker.lock'
            command=[sys.executable,'-B','-X','utf8','-c',code,str(ROOT/'src'),str(path)]
            with w.lock(path):
                blocked=subprocess.run(command,capture_output=True,text=True,timeout=10)
                self.assertEqual(blocked.returncode,17,blocked.stderr)
                self.assertEqual(blocked.stdout.strip(),'BUSY')
            free=subprocess.run(command,capture_output=True,text=True,timeout=10)
            self.assertEqual(free.returncode,0,free.stderr);self.assertEqual(free.stdout.strip(),'ACQUIRED')


if __name__=='__main__':unittest.main(verbosity=2)
