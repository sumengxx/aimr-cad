"""Fault, integrity and boundary controls for P6. No SolidWorks dependency."""
import json,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core import workflow_runner as w
from core.fixture_workflow import parameter_matrix,verify_release
from zipfile import ZipFile

class WorkflowTests(unittest.TestCase):
    def setUp(self):
        base=ROOT/'output/p6_test_tmp';base.mkdir(parents=True,exist_ok=True)
        self.tmp=tempfile.TemporaryDirectory(dir=base);self.addCleanup(self.tmp.cleanup)
        self.run=Path(self.tmp.name)/'run';self.source={'a.py':'unchanged'};w.init_run(self.run,{'test':1},self.source);self.calls=[]
    def launch(self,run,attempt):
        self.calls.append(w.read(attempt/'job.json')['stage']);w.atomic(attempt/'result.json',{'ok':True,'value':7});return 0
    def execute(self,**kwargs):return w.execute(self.run,launcher=self.launch,current_sources=self.source,**kwargs)
    def test_atomic_progress_write_retries_a_windows_sharing_violation(self):
        path = self.run / "progress.json"
        w.atomic(path, {"stage": "old"})
        original_replace = w.os.replace
        locked = PermissionError("destination temporarily open for reading")
        locked.winerror = 32
        attempts = 0

        def replace_after_read(source, target):
            nonlocal attempts
            attempts += 1
            self.assertEqual(w.read(target), {"stage": "old"})
            if attempts < 3:
                raise locked
            original_replace(source, target)

        with (patch.object(w.os, "replace", side_effect=replace_after_read),
              patch.object(w.time, "sleep") as sleep):
            w.atomic(path, {"stage": "new"})
        self.assertEqual(w.read(path), {"stage": "new"})
        self.assertEqual(sleep.call_count, 2)

    def test_resume_skips_completed_preserving_hashes(self):
        self.execute(stop_after='build_base');old=w.read(self.run/'state.json')['stages']['build_base']['receipt_sha256']
        result=self.execute();self.assertEqual(result['status'],'complete');self.assertEqual(self.calls.count('build_base'),1)
        self.assertEqual(result['stages']['build_base']['receipt_sha256'],old)
    def test_hard_exit_before_worker_retains_interrupted_attempt(self):
        code='import sys;sys.path.insert(0,sys.argv[1]);from core import workflow_runner as w;w.execute(sys.argv[2],crash_before="preflight",current_sources={"a.py":"unchanged"})'
        child=subprocess.run([sys.executable,'-c',code,str(ROOT/'src'),str(self.run)],capture_output=True)
        self.assertEqual(child.returncode,86);self.assertEqual(w.read(self.run/'state.json')['stages']['preflight']['status'],'running')
        state=self.execute(stop_after='preflight');attempts=state['stages']['preflight']['attempts']
        self.assertEqual([a['status'] for a in attempts],['interrupted','passed']);self.assertNotEqual(attempts[0]['directory'],attempts[1]['directory'])
    def test_nonzero_worker_does_not_advance(self):
        with self.assertRaises(RuntimeError):w.execute(self.run,launcher=lambda r,a:9,current_sources=self.source)
        state=w.read(self.run/'state.json');self.assertEqual(state['stages']['preflight']['status'],'failed');self.assertEqual(state['stages']['build_base']['status'],'pending')
        state=self.execute(stop_after='preflight');self.assertEqual(len(state['stages']['preflight']['attempts']),2)
    def test_zero_exit_without_positive_result_rejected(self):
        def false(r,a):w.atomic(a/'result.json',{'ok':False});return 0
        with self.assertRaises(RuntimeError):w.execute(self.run,launcher=false,current_sources=self.source)
    def test_review_is_explicit_pending_not_success(self):
        state=w.execute(self.run,launcher=lambda r,a:3,current_sources=self.source)
        self.assertEqual(state['status'],'needs_review');self.assertNotIn('receipt',state['stages']['preflight'])
    def test_changed_artifact_blocks_resume(self):
        state=self.execute(stop_after='preflight');attempt=Path(state['stages']['preflight']['attempts'][-1]['directory'])
        w.atomic(attempt/'result.json',{'ok':True,'value':8})
        with self.assertRaises(w.IntegrityError):self.execute()
    def test_added_artifact_blocks_resume(self):
        state=self.execute(stop_after='preflight');attempt=Path(state['stages']['preflight']['attempts'][-1]['directory']);(attempt/'unexpected').write_text('new')
        with self.assertRaises(w.IntegrityError):self.execute()
    def test_config_drift_blocks_resume(self):
        state=w.read(self.run/'state.json');state['config']['test']=2;w.atomic(self.run/'state.json',state)
        with self.assertRaises(w.IntegrityError):self.execute()
    def test_source_drift_blocks_resume(self):
        with self.assertRaises(w.IntegrityError):w.execute(self.run,launcher=self.launch,current_sources={'a.py':'changed'})
    def test_receipt_tamper_blocks_resume(self):
        state=self.execute(stop_after='preflight');p=Path(state['stages']['preflight']['receipt']);r=w.read(p);r['result']['value']=9;w.atomic(p,r)
        with self.assertRaises(w.IntegrityError):self.execute()
    def test_path_escape_rejected(self):
        with self.assertRaises(w.IntegrityError):w.inside(self.run,self.run/'../outside')
    def test_active_worker_lock_blocks_recovery(self):
        code='import sys;sys.path.insert(0,sys.argv[1]);from core import workflow_runner as w\nwith w.lock(sys.argv[2]):\n print("locked",flush=True)\n sys.stdin.readline()'
        child=subprocess.Popen([sys.executable,'-u','-c',code,str(ROOT/'src'),str(self.run/'worker.lock')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(),'locked')
            with self.assertRaises(w.Busy):self.execute()
            self.assertEqual(w.read(self.run/'state.json')['stages']['preflight']['status'],'pending')
        finally:child.communicate('\n',timeout=10)
        self.execute(stop_after='preflight')
    def test_atomic_failed_replace_preserves_original(self):
        target=self.run/'atomic.json';w.atomic(target,{'version':1})
        with patch.object(w.os,'replace',side_effect=OSError('fault')):
            with self.assertRaises(OSError):w.atomic(target,{'version':2})
        self.assertEqual(w.read(target),{'version':1})
    def test_dependency_receipt_identity_bound(self):
        state=self.execute(stop_after='build_base');r=w.read(state['stages']['build_base']['receipt']);r['input_sha256']='fake';w.atomic(state['stages']['build_base']['receipt'],r)
        state['stages']['build_base']['receipt_sha256']=w.sha(state['stages']['build_base']['receipt']);w.atomic(self.run/'state.json',state)
        with self.assertRaises(w.IntegrityError):self.execute()
    def test_parameter_positive_negative_controls(self):
        matrix=parameter_matrix();self.assertEqual(len(matrix['cases']),19);self.assertTrue(all(r['ok'] for r in matrix['cases']))
    def test_release_tamper_and_missing_link_are_rejected(self):
        root=Path(self.tmp.name)/'pack';root.mkdir();page=root/'index.html';page.write_text('<a href="missing.json">proof</a>')
        manifest={'files':w.inventory(root)};w.atomic(root/'release_manifest.json',manifest);archive=root/'pack.zip'
        with ZipFile(archive,'w') as z:
            z.write(page,'index.html');z.write(root/'release_manifest.json','release_manifest.json')
        with self.assertRaises(w.IntegrityError):verify_release(archive,w.sha(root/'release_manifest.json'))
        with self.assertRaises(w.IntegrityError):verify_release(archive,'wrong')

if __name__=='__main__':unittest.main(verbosity=2)
