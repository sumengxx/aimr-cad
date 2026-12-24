import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('reconstruction_summary', ROOT/'tools/summarize_reconstruction_run.py')
summary = importlib.util.module_from_spec(spec)
spec.loader.exec_module(summary)


class ReconstructionSummaryTests(unittest.TestCase):
    def test_coverage_is_reported_separately_from_passing_geometry_checks(self):
        audit = dict(scope='complete_part', ready=True, geometry_verified=False,
                     solver=dict(status='SOLVED_UNIQUE'), issues=[], outside_scope=[],
                     requirements=[dict(id='SLOT', in_scope=True, status='UNVERIFIED', issues=['MISSING_NATIVE_FEATURE'])])
        state = dict(items=[dict(status='needs_review', observed=dict(
            drawing_requirements=dict(ok=True, verified=True, checks=[]), drawing_audit=audit))])
        result=summary.summarize(state)['items'][0]['observed']['drawing_audit']
        self.assertFalse(result['reported_geometry_verified'])
        self.assertEqual(result['nonpassing'][0]['issues'],['MISSING_NATIVE_FEATURE'])

    def test_preflight_inventory_is_not_counted_as_verified_geometry(self):
        audit = dict(scope='reference_subset', ready=True, geometry_verified=False,
                     solver=dict(status='UNDERCONSTRAINED'), issues=[], outside_scope=['RIB'],
                     requirements=[dict(id='BODY', in_scope=True, status='PLANNED', issues=[])])
        row=summary.summarize(dict(items=[dict(drawing_audit_preflight=audit)]))['items'][0]
        self.assertEqual(row['drawing_audit_preflight']['verified_total'],0)
        self.assertEqual(row['drawing_audit_preflight']['outside_scope_count'],1)

    def test_critical_checks_do_not_promote_reference_acceptance(self):
        checks = [dict(id='DIM', critical=True, status='passed'),
                  dict(id='FINISH', critical=False, status='unverified')]
        state = dict(stage='completed_with_rejections', engineering_accepted=False,
                     items=[dict(id='part', status='needs_review', engineering_accepted=False,
                                 observed=dict(drawing_requirements=dict(ok=True, verified=True, checks=checks)))])
        row = summary.summarize(state)['items'][0]
        self.assertEqual(row['status'], 'needs_review')
        self.assertFalse(row['reported_engineering_accepted'])
        self.assertEqual(row['observed']['critical_passed'], 1)
        self.assertEqual(row['observed']['nonpassing'][0]['id'], 'FINISH')
        self.assertFalse(row['reopened']['available'])

    def test_blocked_and_running_states_do_not_invent_measurements(self):
        state = dict(stage='building', native_pid=123, items=[
            dict(id='unknown', status='blocked_requirements', unresolved=['SOURCE'])])
        result = summary.summarize(state)
        self.assertEqual(result['recorded_native_pid'], 123)
        self.assertIsNone(result['reported_engineering_accepted'])
        row = result['items'][0]
        self.assertFalse(row['observed']['available'])
        self.assertEqual(row['unresolved'], ['SOURCE'])

    def test_failed_checks_remain_visible_when_summary_is_bounded(self):
        checks = [dict(id=str(i), critical=True, status='failed') for i in range(25)]
        state = dict(items=[dict(status='drawing_mismatch', observed=dict(
            drawing_requirements=dict(ok=False, verified=True, checks=checks)))])
        observed = summary.summarize(state)['items'][0]['observed']
        self.assertFalse(observed['reported_ok'])
        self.assertEqual(observed['critical_total'], 25)
        self.assertEqual(observed['critical_passed'], 0)
        self.assertEqual(observed['nonpassing_count'], 25)
        self.assertTrue(observed['nonpassing_truncated'])
        self.assertEqual(len(observed['nonpassing']), 20)


if __name__ == '__main__':
    unittest.main()
