"""An explicit solver comparison never silently selects another backend."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
import probe_m3_bolt_live as probe


class SolverSelectionTests(unittest.TestCase):
    def test_supported_solvers_are_exact_installed_integer_enums(self):
        for value in (2,7):self.assertEqual(probe.validated_solver_type(value),value)
        for value in (None,True,False,0,1,8,2.,'2'):
            with self.subTest(value=value),self.assertRaisesRegex(ValueError,'STATIC_SOLVER_TYPE'):
                probe.validated_solver_type(value)

    def test_explicit_selection_is_applied_and_read_back(self):
        for value in (2,7):
            options=SimpleNamespace(SolverType=0)
            self.assertEqual(probe.configure_static_solver(options,value),
                             {'requested':value,'observed':value,'verified':True})
            self.assertEqual(options.SolverType,value)

    def test_ignored_or_malformed_readback_never_falls_back(self):
        class Ignored:
            def __init__(self,value):self.value=value;self.writes=[]
            @property
            def SolverType(self):return self.value
            @SolverType.setter
            def SolverType(self,value):self.writes.append(value)
        for value in (7,None,True,2.):
            options=Ignored(value)
            with self.subTest(value=value),self.assertRaisesRegex(RuntimeError,'READBACK_MISMATCH'):
                probe.configure_static_solver(options,2)
            self.assertEqual(options.writes,[2])

    def test_invalid_solver_never_constructs_a_native_session(self):
        with patch.object(probe,'require_clear'),patch.object(probe,'SWSession') as native:
            with self.assertRaisesRegex(ValueError,'STATIC_SOLVER_TYPE'):
                probe.run(SimpleNamespace(expected_native_pid=1234,solver_type=0))
        native.assert_not_called();native.attach_existing.assert_not_called()


if __name__=='__main__':unittest.main()
