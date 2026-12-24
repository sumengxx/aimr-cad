import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from core import case_task,case_registry,workflow_runner as w


class StaticCaseTaskTests(unittest.TestCase):
    def setUp(self):
        self.task=w.read(ROOT/'requirements/m4_static_locator_task_20261028.json')

    def evidence(self):
        row=w.read(ROOT/'output/m4_case_design/20261026/live_1/state.json')['candidates'][1]
        candidate=next(c for c in case_task.prepare(self.task)['candidates'] if c['trace']['values']['outer_d']==72)
        return candidate['trace']['values'],row

    def test_function_gate_precedes_nearest_case_ranking(self):
        self.task['function']='continuous_high_speed_bearing'
        with patch.object(case_task.case_design,'generate',side_effect=AssertionError('must not rank')):
            plan=case_task.prepare(self.task)
        self.assertEqual(plan['status'],'no_applicable_case')
        self.assertTrue(all('FUNCTION_NOT_VERIFIED' in r['reasons'] for r in plan['applicability']))

    def test_slider_and_wrong_bolt_pattern_are_incompatible(self):
        matrix=case_task.prepare(self.task)['applicability']
        self.assertTrue(all(not r['geometry_applicable'] for r in matrix if r['id'].startswith('SLIDER')))
        self.task['mounting_hole_count']=6
        self.assertEqual(case_task.prepare(self.task)['status'],'no_applicable_case')

    def test_fixed_requirements_produce_two_passes_and_two_distinct_rejections(self):
        plan=case_task.prepare(self.task)
        self.assertEqual(plan['source_case'],'p6_large')
        self.assertEqual([c['trace']['values']['outer_d'] for c in plan['candidates']],[72,74])
        self.assertEqual({r['reason'] for r in plan['rejected']},
                         {'REQUEST_ENVELOPE_EXCEEDED','TASK_GEOMETRY_GATE_FAILED'})
        self.assertFalse(plan['engineering_accepted'])

    def test_missing_fixed_dimension_never_inherits_a_default(self):
        del self.task['fixed_parameters']['neck_h']
        with self.assertRaisesRegex(ValueError,'ALL_NONVARIANT'):case_task.prepare(self.task)

    def test_nonfinite_or_relaxed_tolerance_and_changed_ranking_refuse(self):
        for change in [dict(minimum_mounting_edge_margin_mm=float('nan')),
                       dict(acceptance_tolerance_mm=.1),dict(ranking=['maximum_strength'])]:
            task=copy.deepcopy(self.task);task.update(change)
            with self.subTest(change=change),self.assertRaises(ValueError):case_task.prepare(task)

    def test_changed_shaft_or_datum_not_silently_substituted(self):
        for key,value in [('diameter_mm',14),('length_mm',52),('axial_origin_mm',1)]:
            task=copy.deepcopy(self.task);task['shaft'][key]=value
            with self.subTest(key=key),self.assertRaisesRegex(ValueError,'SHAFT_OUTSIDE'):
                case_task.prepare(task)

    def test_engineering_claim_cannot_be_attached_to_geometry_task(self):
        self.task['engineering_inputs']['loads']=200
        with self.assertRaisesRegex(ValueError,'SEPARATE_QUALIFICATION'):case_task.prepare(self.task)

    def test_archived_native_observations_meet_new_fixed_task(self):
        values,row=self.evidence()
        result=case_task.evaluate_native(self.task,values,row['housing']['reopened'],row['shaft']['reopened'],row['assembly']['reopened'])
        self.assertTrue(result['passed']);self.assertFalse(result['engineering_accepted'])
        self.assertAlmostEqual(result['native_edge_margin_mm'],4)

    def test_native_wrong_bore_or_duplicate_mounting_hole_rejects_even_with_pass_labels(self):
        values,row=self.evidence()
        for kind in ['bore','duplicate']:
            housing=copy.deepcopy(row['housing']['reopened'])
            if kind=='bore':next(r['actual'] for r in housing['checks'] if r['label']=='贯通轴孔')['radius_mm']=8
            else:
                holes=[r for r in housing['checks'] if r['label']=='阵列孔轴与半径']
                holes[1]['actual']=copy.deepcopy(holes[0]['actual'])
            with self.subTest(kind=kind):
                result=case_task.evaluate_native(self.task,values,housing,row['shaft']['reopened'],row['assembly']['reopened'])
                self.assertFalse(result['passed'])

    def test_actual_clearance_and_native_mates_override_success_flags(self):
        values,row=self.evidence()
        for kind in ['clearance','fixed_shaft','mate','interference']:
            assembly=copy.deepcopy(row['assembly']['reopened'])
            if kind=='clearance':assembly['clearance']['measured_mm'][0]=.2
            elif kind=='fixed_shaft':assembly['shaft_constraint_status']=3
            elif kind=='mate':assembly['mates'].pop()
            else:assembly['interference']['count']=1
            with self.subTest(kind=kind):
                result=case_task.evaluate_native(self.task,values,row['housing']['reopened'],row['shaft']['reopened'],assembly)
                self.assertFalse(result['passed'])

    def test_unverified_candidate_cannot_win_volume_ranking(self):
        records=[dict(id='cheap',task_evaluation=dict(passed=False,native_volume_mm3=1,native_edge_margin_mm=5),read_only_reopen_verified=True),
                 dict(id='unreopened',task_evaluation=dict(passed=True,native_volume_mm3=2,native_edge_margin_mm=5),read_only_reopen_verified=False),
                 dict(id='valid',task_evaluation=dict(passed=True,native_volume_mm3=10,native_edge_margin_mm=4),read_only_reopen_verified=True)]
        self.assertEqual([r['id'] for r in case_task.rank_verified(records)],['valid'])


if __name__=='__main__':unittest.main(verbosity=2)
