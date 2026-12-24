"""Solver interruption must preserve the native scene and prohibit another run."""
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'tools'),str(ROOT/'src')]
from m3_probe_lifecycle import ProbeLifecycle
from m3_native_guard import PENDING,require_clear


class ProbeLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=ROOT/'output');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.folder=self.root/'attempt';self.folder.mkdir()
        self.data={'stage':'solve'};self.scope=ProbeLifecycle(self.root,self.folder,self.data)
        self.scope.arm()

    def test_waits_for_solver_return_before_advancing(self):
        entered=threading.Event();release=threading.Event();advanced=threading.Event()
        def solve():
            entered.set();release.wait(timeout=3);return 0
        def pipeline():self.scope.run_analysis(Mock(RunAnalysis=solve));advanced.set()
        thread=threading.Thread(target=pipeline);thread.start()
        try:
            self.assertTrue(entered.wait(timeout=2));self.assertFalse(advanced.is_set())
            self.assertFalse(self.data['solver_call_returned'])
            with self.assertRaises(RuntimeError):require_clear(self.root)
        finally:release.set();thread.join(timeout=3)
        self.assertTrue(advanced.is_set());self.assertTrue(self.data['solver_call_returned'])

    def test_interruption_never_closes_document_or_clears_guard(self):
        with self.assertRaises(KeyboardInterrupt):
            self.scope.run_analysis(Mock(RunAnalysis=Mock(side_effect=KeyboardInterrupt())))
        cleanup=Mock();self.scope.finish(cleanup);cleanup.assert_not_called()
        self.assertTrue(self.data['cleanup_deferred']);self.assertTrue((self.root/PENDING).exists())

    def test_nonzero_solver_return_does_not_enable_cleanup(self):
        self.assertEqual(self.scope.run_analysis(Mock(RunAnalysis=Mock(return_value=24))),24)
        cleanup=Mock();self.scope.finish(cleanup);cleanup.assert_not_called()
        self.assertTrue((self.root/PENDING).exists())

    def test_analysis_is_never_dispatched_twice(self):
        study=Mock(RunAnalysis=Mock(return_value=0))
        self.scope.run_analysis(study)
        with self.assertRaisesRegex(RuntimeError,'ALREADY_DISPATCHED'):self.scope.run_analysis(study)
        study.RunAnalysis.assert_called_once()

    def test_guard_owner_is_checked_before_solver_dispatch(self):
        from core import workflow_runner as w
        w.atomic(self.root/PENDING,{'token':'another','review':str(self.folder)})
        study=Mock()
        with self.assertRaisesRegex(RuntimeError,'OWNER_MISMATCH'):self.scope.run_analysis(study)
        study.RunAnalysis.assert_not_called()

    def test_boolean_return_is_not_solver_success(self):
        study=Mock(RunAnalysis=Mock(return_value=False))
        with self.assertRaisesRegex(RuntimeError,'RETURN_CODE_TYPE'):self.scope.run_analysis(study)
        self.data['stage']='completed';cleanup=Mock();self.scope.finish(cleanup)
        cleanup.assert_not_called();self.assertTrue((self.root/PENDING).exists())
        self.assertTrue(self.data['solver_call_returned']);self.assertIsNone(self.data['solver_error'])

    def test_property_side_effect_is_not_retried_as_another_call_form(self):
        class PropertySolver:
            count=0
            @property
            def RunAnalysis(self):self.count+=1;return 0
        study=PropertySolver()
        with self.assertRaises(TypeError):self.scope.run_analysis(study)
        with self.assertRaisesRegex(RuntimeError,'ALREADY_DISPATCHED'):self.scope.run_analysis(study)
        self.assertEqual(study.count,1);self.assertFalse(self.data['solver_call_returned'])

    def test_only_complete_success_retires_own_guard_after_cleanup(self):
        self.scope.run_analysis(Mock(RunAnalysis=Mock(return_value=0)))
        self.assertTrue((self.root/PENDING).exists())
        self.data['stage']='completed'
        cleanup=Mock(side_effect=lambda:self.assertTrue((self.root/PENDING).exists()))
        self.scope.finish(cleanup);cleanup.assert_called_once()
        self.assertFalse((self.root/PENDING).exists())
        self.assertTrue((self.folder/'native_operation_completed.json').exists())

    def test_cleanup_failure_keeps_quarantine_and_failed_stage(self):
        self.scope.run_analysis(Mock(RunAnalysis=Mock(return_value=0)))
        self.data['stage']='completed'
        with self.assertRaisesRegex(RuntimeError,'RPC failed'):
            self.scope.finish(Mock(side_effect=RuntimeError('RPC failed')))
        self.assertTrue((self.root/PENDING).exists());self.assertEqual(self.data['stage'],'cleanup_error')

    def test_completed_label_alone_cannot_release_pending_solver(self):
        self.data['stage']='completed';cleanup=Mock();self.scope.finish(cleanup)
        cleanup.assert_not_called();self.assertTrue((self.root/PENDING).exists())

    def test_changed_guard_owner_is_checked_before_any_cleanup(self):
        self.scope.run_analysis(Mock(RunAnalysis=Mock(return_value=0)))
        self.data['stage']='completed';cleanup=Mock()
        from core import workflow_runner as w
        w.atomic(self.root/PENDING,{'token':'someone-else','review':str(self.folder)})
        with self.assertRaisesRegex(RuntimeError,'OWNER_MISMATCH'):self.scope.finish(cleanup)
        cleanup.assert_not_called();self.assertTrue((self.root/PENDING).exists())


if __name__=='__main__':unittest.main()
