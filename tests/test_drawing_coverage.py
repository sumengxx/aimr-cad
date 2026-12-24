"""Missing, dangling, wrong reference/value, duplicate and section controls."""
import copy
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from drawing import coverage


class DrawingCoverageTests(unittest.TestCase):
    def setUp(self):
        self.model=str(ROOT/'fixture.sldprt')
        self.contract=dict(version=1,id='fixture',family='controlled',unit='mm',
            dimensions=[dict(label='height',name='D1@front',value_mm=10,min_attached=2)],
            section=dict(name='section',parent='front'),unverified_items=['GD&T','BOM balloons'])
        self.observation=dict(views=[dict(name=n,is_section=n=='section',parent='front' if n=='section' else None,
             model=self.model) for n in ['front','top','side','section']],
             dimensions=[dict(name='D1@front',value_mm=10,attached_entities=2,dangling=False,view='front')])

    def check(self):return coverage.evaluate(self.contract,self.observation,self.model)

    def test_complete_declared_scope_retains_unverified_manufacturing_items(self):
        result=self.check();self.assertTrue(result['ok']);self.assertFalse(result['manufacturing_accepted'])
        self.assertEqual(result['unverified_items'],['GD&T','BOM balloons'])

    def test_missing_dimension_never_passes_on_remaining_values(self):
        self.observation['dimensions']=[]
        self.assertIn('DIMENSION_MISSING',self.check()['checks'][0]['issues'])

    def test_dangling_or_unavailable_attachment_cannot_pass_with_correct_number(self):
        for change in [dict(dangling=True),dict(dangling=None),dict(attached_entities=0)]:
            self.observation['dimensions'][0].update(dangling=False,attached_entities=2)
            self.observation['dimensions'][0].update(change)
            with self.subTest(change=change):self.assertFalse(self.check()['ok'])

    def test_model_reference_and_section_parent_are_independent_gates(self):
        self.observation['views'][0]['model']=str(ROOT/'wrong.sldprt')
        self.assertIn('MODEL_REFERENCE_MISMATCH',self.check()['issues'])
        self.observation['views'][0]['model']=self.model
        self.observation['views'][-1]['parent']='wrong'
        self.assertIn('SECTION_OR_PARENT_MISSING',self.check()['issues'])

    def test_duplicate_identity_is_not_silently_overwritten(self):
        self.observation['dimensions'].append(copy.deepcopy(self.observation['dimensions'][0]))
        self.assertIn('DUPLICATE_DIMENSION_IDENTITY',self.check()['issues'])

    def test_changed_value_requires_explicit_expected_delta(self):
        self.observation['dimensions'][0]['value_mm']=12
        self.assertFalse(self.check()['ok'])
        self.assertTrue(coverage.evaluate(self.contract,self.observation,self.model,overrides={'height':12})['ok'])
        with self.assertRaises(ValueError):coverage.evaluate(self.contract,self.observation,self.model,overrides={'guessed':12})

    def test_unknown_view_and_nonfinite_values_are_rejected(self):
        self.observation['dimensions'][0].update(view='deleted',value_mm=float('nan'))
        errors=self.check()['checks'][0]['issues']
        self.assertIn('DIMENSION_VIEW_MISSING',errors);self.assertIn('DIMENSION_VALUE_MISMATCH',errors)

    def test_correct_number_in_another_existing_view_does_not_pass(self):
        self.observation['dimensions'][0]['view']='side'
        self.assertIn('DIMENSION_VIEW_MISMATCH',self.check()['checks'][0]['issues'])

    def test_duplicate_or_unbounded_requirement_contract_is_rejected(self):
        self.contract['dimensions'].append(copy.deepcopy(self.contract['dimensions'][0]))
        with self.assertRaises(ValueError):self.check()


if __name__=='__main__':unittest.main()
