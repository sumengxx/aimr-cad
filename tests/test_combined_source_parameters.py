from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core import source_parameters as sp
import test_source_parameters as sketch_fixture
import test_source_extrusion_parameters as extrusion_fixture


class CombinedSourceTests(unittest.TestCase):
    def contract(self):
        c=extrusion_fixture.SourceExtrusionTests().contract()
        c['editable_source_limits_mm']['B']=[30,32]
        return c

    def sketches(self,compiled,after=True):
        return sketch_fixture.SourceParameterTests().observations(compiled,not after)

    def extrusions(self,contract,depth=30):
        return extrusion_fixture.SourceExtrusionTests().observed(contract,depth)

    def test_combined_sources_compile_five_targets_and_preserve_source_relations(self):
        c=sp.compile_update(self.contract(),dict(B=32,T=30))
        self.assertEqual([u['target_mm'] for u in c['updates']],[32,32,40,52,30])
        self.assertEqual(c['changed_source_names'],['B','T'])
        self.assertEqual(c['affected_sketch_ids'],[73,80]);self.assertEqual(c['affected_feature_ids'],[79])
        self.assertEqual([c['expected_drawing_mm'][k] for k in ['rise','drop','height','upper_depth']],[20,12,75,20])

    def test_source_override_order_does_not_change_compiled_result(self):
        c=self.contract()
        self.assertEqual(sp.compile_update(c,dict(B=32,T=30)),sp.compile_update(c,dict(T=30,B=32)))

    def test_each_partial_family_is_rejected_even_when_all_sketches_are_fully_defined(self):
        contract=self.contract();c=sp.compile_update(contract,dict(B=32,T=30))
        b_only=sp.evaluate_native(c,self.sketches(c),extrusions=self.extrusions(contract,28))
        self.assertFalse(b_only['ok']);self.assertEqual(b_only['mismatched_parameters'],['D1@BASE'])
        t_only=sp.evaluate_native(c,self.sketches(c,False),extrusions=self.extrusions(contract))
        self.assertFalse(t_only['ok']);self.assertEqual(len(t_only['mismatched_parameters']),4)
        self.assertTrue(sp.evaluate_native(c,self.sketches(c),extrusions=self.extrusions(contract))['ok'])

    def test_combined_restore_requires_the_combined_checkpoint_before_editing(self):
        contract=self.contract();restore=sp.compile_update(contract,{},dict(B=32,T=30))
        combined=sp.compile_update(contract,dict(B=32,T=30))
        sketches=self.sketches(combined);features=self.extrusions(contract)
        self.assertTrue(sp.evaluate_native(restore,sketches,before=True,extrusions=features)['ok'])
        features[0]['depth_mm']=28;features[0]['dimensions'][0]['value_m']=.028
        self.assertFalse(sp.evaluate_native(restore,sketches,before=True,extrusions=features)['ok'])
        self.assertTrue(sp.evaluate_native(restore,self.sketches(restore),extrusions=self.extrusions(contract,28))['ok'])


if __name__=='__main__':unittest.main()
