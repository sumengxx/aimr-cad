"""M3 attaches to its exact existing native process, never an implicit new one."""
import contextlib
import io
import sys
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
from bridge import sw_session as session
import probe_m3_bolt_live as probe

class NativeSessionBindingTests(unittest.TestCase):
    def connect(self,pid=1234,error=None):
        app=Mock();app.GetProcessID.return_value=pid
        client=ModuleType('win32com.client');client.GetActiveObject=Mock(return_value=app,side_effect=error)
        client.Dispatch=Mock(side_effect=AssertionError('must not launch'))
        with patch.dict(sys.modules,{'win32com.client':client}),patch.object(session,'cast',side_effect=lambda o,t:o),\
             patch.object(session.time,'sleep'),contextlib.redirect_stdout(io.StringIO()):
            result=session.SWSession.attach_existing(1234)
        client.Dispatch.assert_not_called()
        return result,app,client

    def test_existing_exact_pid_is_used(self):
        result,app,client=self.connect()
        self.assertIs(result.app,app);client.GetActiveObject.assert_called_once_with('SldWorks.Application')

    def test_wrong_pid_stops_before_visibility_or_document_changes(self):
        app=Mock();app.GetProcessID.return_value=4321
        client=ModuleType('win32com.client');client.GetActiveObject=Mock(return_value=app);client.Dispatch=Mock()
        with patch.dict(sys.modules,{'win32com.client':client}),patch.object(session,'cast',side_effect=lambda o,t:o):
            with self.assertRaisesRegex(RuntimeError,'PID_MISMATCH'):session.SWSession.attach_existing(1234)
        client.Dispatch.assert_not_called();self.assertNotIn('Visible',app.__dict__)

    def test_missing_rot_entry_does_not_fall_back_to_dispatch(self):
        with self.assertRaisesRegex(RuntimeError,'ROT missing'):self.connect(error=RuntimeError('ROT missing'))

    def test_pid_is_required_before_any_connection(self):
        for value in (None,False,0,-1,'1234'):
            with self.subTest(value=value),self.assertRaisesRegex(ValueError,'PID_REQUIRED'):
                session.SWSession.attach_existing(value)

    def test_probe_without_pid_never_constructs_a_cad_session(self):
        from types import SimpleNamespace
        with patch.object(probe,'require_clear'),patch.object(probe,'SWSession') as native:
            with self.assertRaisesRegex(ValueError,'PID_REQUIRED'):probe.run(SimpleNamespace())
        native.attach_existing.assert_not_called();native.assert_not_called()

    def test_unknown_global_mode_never_constructs_a_cad_session(self):
        from types import SimpleNamespace
        with patch.object(probe,'require_clear'),patch.object(probe,'SWSession') as native:
            with self.assertRaisesRegex(ValueError,'GLOBAL_CONTACT_MODE'):
                probe.run(SimpleNamespace(expected_native_pid=1234,global_contact_mode='fallback'))
        native.attach_existing.assert_not_called();native.assert_not_called()

if __name__=='__main__':unittest.main()
