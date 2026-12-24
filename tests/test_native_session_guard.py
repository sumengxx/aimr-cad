"""Real file locks/receipts and mocked COM boundaries; no SolidWorks calls."""
from contextlib import contextmanager
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from core import native_session_guard as guard, workflow_runner as w
from bridge.sw_session import SWSession


class NativeSessionGuardTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=ROOT / 'tests')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / 'src').mkdir()
        (self.root / 'src/fixture.py').write_text('value = 1\n', encoding='utf-8')
        self.part = self.root / 'fixture.sldprt'
        self.part.write_bytes(b'file-only fixture, not native geometry')
        self.app = SimpleNamespace(GetDocuments=Mock(return_value=None), ActiveDoc=None)
        self.base = SimpleNamespace(app=self.app)
        self.attach = patch.object(SWSession, 'attach_existing', return_value=self.base).start()
        self.host = patch.object(guard, 'host_check', return_value=[dict(Name='SLDWORKS.exe', ProcessId=123)]).start()
        self.addCleanup(patch.stopall)

    def run_session(self, pid=123):
        return guard.session(pid, root=self.root, inputs=[self.part], instruction={'fixture': True})

    def test_missing_pid_never_checks_host_or_attaches(self):
        for pid in (None, 0, -1, True, '123'):
            with self.subTest(pid=pid), self.assertRaisesRegex(ValueError, 'EXPLICIT_NATIVE_PID'):
                with self.run_session(pid):
                    self.fail('must not run')
        self.host.assert_not_called()
        self.attach.assert_not_called()

    def test_either_guard_blocks_before_any_com(self):
        for name in guard.GUARDS:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{}', encoding='utf-8')
            with self.subTest(name=name), self.assertRaisesRegex(RuntimeError, 'NATIVE_STATE_REQUIRES_REVIEW'):
                with self.run_session():
                    self.fail('must not run')
            self.assertEqual(path.read_text(encoding='utf-8'), '{}')
            path.unlink()  # This is an isolated fake guard, never a live project guard.
        self.attach.assert_not_called()

    def test_kernel_lock_conflict_blocks_before_host_and_com(self):
        with w.lock(self.root / 'output/.p6_cad.lock'):
            with self.assertRaises(w.Busy):
                with self.run_session():
                    self.fail('must not run')
        self.host.assert_not_called()
        self.attach.assert_not_called()

    def test_unreadable_process_inventory_cannot_be_treated_as_idle(self):
        self.host.side_effect = PermissionError('fixture inventory unreadable')
        with self.assertRaises(PermissionError):
            with self.run_session():
                self.fail('must not run')
        self.attach.assert_not_called()
        self.assertFalse((self.root / guard.GUARDS[0]).exists())

    def test_success_keeps_frozen_sources_inputs_and_receipt_then_clears_owned_guard(self):
        with self.run_session() as (base, receipt):
            self.assertIs(base, self.base)
            self.assertTrue((self.root / guard.GUARDS[0]).is_file())
        result = w.read(receipt)
        self.assertEqual(result['stage'], 'completed')
        self.assertEqual(result['source_bindings']['src/fixture.py'], w.sha(self.root / 'src/fixture.py'))
        self.assertEqual(result['input_bindings'][str(self.part)], w.sha(self.part))
        self.assertFalse((self.root / guard.GUARDS[0]).exists())
        self.attach.assert_called_once_with(123, visible=False)

    def test_busy_documents_are_refused_without_closing_or_changing_them(self):
        self.app.GetDocuments.return_value = ['somebody elses document']
        with self.assertRaisesRegex(RuntimeError, 'IDLE_SESSION_REQUIRED'):
            with self.run_session():
                self.fail('must not run')
        self.assertFalse((self.root / guard.GUARDS[0]).exists())
        self.assertEqual(self.app.GetDocuments.return_value, ['somebody elses document'])

    def test_unknown_failure_preserves_pending_receipt_and_blocks_next_caller(self):
        with self.assertRaisesRegex(RuntimeError, 'fixture unknown COM state'):
            with self.run_session() as (_, receipt):
                raise RuntimeError('fixture unknown COM state')
        self.assertEqual(w.read(receipt)['stage'], 'needs_review')
        self.assertTrue((self.root / guard.GUARDS[0]).exists())
        with self.assertRaisesRegex(RuntimeError, 'NATIVE_STATE_REQUIRES_REVIEW'):
            with self.run_session():
                self.fail('must not run')
        self.assertEqual(self.attach.call_count, 1)

    def test_source_or_input_change_cannot_receive_a_completed_receipt(self):
        for target in [self.root / 'src/fixture.py', self.part]:
            with self.subTest(target=target), self.assertRaisesRegex(RuntimeError, 'BOUND_.*CHANGED'):
                with self.run_session() as (_, receipt):
                    target.write_bytes(target.read_bytes() + b'changed')
            self.assertEqual(w.read(receipt)['stage'], 'needs_review')
            (self.root / guard.GUARDS[0]).unlink()  # Isolated fixture only.

    def test_wrong_host_multiple_hosts_solvers_and_other_workers_reject(self):
        own = dict(Name='python.exe', ProcessId=10)
        host = dict(Name='SLDWORKS.exe', ProcessId=123)
        sidecar = dict(
            Name='python.exe',
            ProcessId=77,
            CommandLine=r'C:\Users\test\.gemini\config\sidecars\chatgpt-bridge\bridge_server.py --role antigravity',
        )
        notifier = dict(
            Name='python.exe',
            ProcessId=78,
            CommandLine=r'python -B C:\Users\test\.gemini\config\sidecars\chatgpt-bridge\notify_inbox.py',
        )
        feiyu_parent = dict(Name='python.exe', ProcessId=79, CommandLine='python -u scripts/start_feiyu.py')
        feiyu_child = dict(Name='python.exe', ProcessId=80, ParentProcessId=79, CommandLine='python bot.py')
        sovits = dict(
            Name='python.exe',
            ProcessId=81,
            ExecutablePath=r'D:\GPT-SoVITS\runtime\python.exe',
            CommandLine=r'"D:\GPT-SoVITS\runtime\python.exe" api_v2.py -a 127.0.0.1 -p 9880',
        )
        guide_test = dict(Name='python.exe', ProcessId=82, CommandLine='python -u scripts/selftest_guide.py')
        guide_collect = dict(Name='python.exe', ProcessId=83, CommandLine=r'python -u ..\.zwork\other-game-guides\collect_builds.py')
        self.assertEqual(guard.validate_processes([own, host], 123, 10), [own, host])
        non_cad_rows = [own, host, sidecar, notifier, feiyu_parent, feiyu_child, sovits, guide_test, guide_collect]
        self.assertEqual(guard.validate_processes(non_cad_rows, 123, 10), non_cad_rows)
        for rows in [[], [dict(host, ProcessId=456)], [host, dict(host, ProcessId=456)],
                     [host, dict(Name='star.exe', ProcessId=20)], [host, dict(own, ProcessId=20)],
                     [host, dict(Name='python.exe', ProcessId=88, CommandLine='python run_build.py')],
                     [host, dict(Name='python.exe', ProcessId=89, ParentProcessId=79, CommandLine='python run_build.py')],
                     [host, dict(Name='python.exe', ProcessId=90, CommandLine='python scripts/selftest_guide.py --solidworks')]]:
            with self.subTest(rows=rows), self.assertRaises(RuntimeError):
                guard.validate_processes(rows, 123, 10)


class AssemblyGuardIntegrationTests(unittest.TestCase):
    def test_public_builder_rejects_missing_pid_without_creating_session(self):
        from assembly import builder
        with patch.object(builder, 'validate_assembly_instruction', return_value={'components': []}), \
                patch.object(builder, 'AssemblySession') as native:
            with self.assertRaisesRegex(ValueError, 'EXPLICIT_NATIVE_PID'):
                builder.build_assembly({})
            native.assert_not_called()

    def test_builder_passes_exact_guarded_base_and_records_receipt(self):
        from assembly import builder
        base = object()
        @contextmanager
        def session(*args, **kwargs):
            self.assertEqual(args, (123,))
            yield base, Path('fixture_session.json')
        with patch.object(builder, 'validate_assembly_instruction', return_value={'components': []}), \
                patch.object(builder.native_session_guard, 'session', side_effect=session), \
                patch.object(builder, '_build_assembly', return_value={'ok': True}) as build:
            result = builder.build_assembly({}, native_pid=123)
            self.assertIs(build.call_args.kwargs['base_session'], base)
            self.assertEqual(result['native_session_receipt'], 'fixture_session.json')

    def test_drawing_reuses_the_base_and_standalone_assembly_drawing_refuses_autolaunch(self):
        from assembly.drawing import make_drawing
        from drawing.session import DrawingSession
        base = SimpleNamespace(app=SimpleNamespace(ActiveDoc=None))
        with patch('bridge.sw_session.SWSession', side_effect=AssertionError('must not launch')), \
                patch('bridge.sw_session.cast', side_effect=lambda obj, _: obj):
            drawing = DrawingSession(base_session=base)
            self.assertIs(drawing.app, base.app)
            with self.assertRaisesRegex(ValueError, 'GUARDED_ASSEMBLY_BASE_SESSION_REQUIRED'):
                make_drawing('fixture.sldasm', {})


if __name__ == '__main__':
    unittest.main()
