from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core import paired_fit,workflow_runner as w


class PairedFitTests(unittest.TestCase):
    def pair(self):
        pair=w.read(ROOT/'requirements/m4_static_locator_fit_20261028.json')
        # Explicit arithmetic control values, not actual component tolerances.
        pair['hole']['limits']={'lower':14,'upper':14.02}
        pair['shaft']['limits']={'lower':13.79,'upper':13.81}
        return pair

    def test_real_nominal_pair_does_not_acquire_invented_tolerances(self):
        result=paired_fit.audit(w.read(ROOT/'requirements/m4_static_locator_fit_20261028.json'))
        self.assertEqual(result['status'],'needs_input')
        self.assertEqual(result['nominal_clearance_mm'],{'diametral':.2,'radial':.1})
        self.assertIsNone(result['limit_clearance_mm']);self.assertFalse(result['engineering_accepted'])

    def test_extreme_sizes_are_cross_paired_and_radial_values_halved(self):
        result=paired_fit.audit(self.pair())
        self.assertEqual(result['limit_clearance_mm'],{'diametral':[.19,.23],'radial':[.095,.115]})
        self.assertEqual(result['classification'],'clearance')
        self.assertFalse(result['cad_called'])

    def test_tolerance_on_shaft_length_cannot_be_reassigned_to_diameter(self):
        pair=self.pair();pair['shaft']['dimension_kind']='length'
        result=paired_fit.audit(pair)
        self.assertIn('SHAFT_DIMENSION_IS_NOT_DIAMETER',result['issues'])
        self.assertIsNone(result['limit_clearance_mm'])

    def test_mixed_explicit_units_are_converted(self):
        pair=self.pair();pair['shaft'].update(unit='m',nominal=.0138,limits={'lower':.01379,'upper':.01381})
        self.assertEqual(paired_fit.audit(pair)['limit_clearance_mm']['diametral'],[.19,.23])

    def test_limits_need_not_contain_nominal_basic_size(self):
        pair=self.pair();pair['shaft']['nominal']=14
        self.assertEqual(paired_fit.audit(pair)['status'],'offline_geometric_interval_audit')

    def test_equal_limit_is_exact_and_not_clearance_guarantee(self):
        pair=self.pair();pair['shaft']['limits']={'lower':13.9,'upper':14}
        result=paired_fit.audit(pair)
        self.assertEqual(result['classification'],'equal_at_limit')
        self.assertEqual(result['limit_clearance_mm']['diametral'][0],0)

    def test_interference_and_transition_are_preserved(self):
        pair=self.pair();pair['shaft']['limits']={'lower':14.01,'upper':14.03}
        self.assertEqual(paired_fit.audit(pair)['classification'],'transition')
        pair['shaft']['limits']={'lower':14.03,'upper':14.04}
        self.assertEqual(paired_fit.audit(pair)['classification'],'interference')

    def test_invalid_or_missing_limits_never_fall_back_to_nominals(self):
        for limits in [None,{'lower':15,'upper':14},{'lower':float('nan'),'upper':14},
                       {'lower':'13.8','upper':14},{'lower':True,'upper':14}]:
            pair=self.pair();pair['shaft']['limits']=limits
            with self.subTest(limits=limits):
                result=paired_fit.audit(pair)
                self.assertEqual(result['status'],'needs_input');self.assertIsNone(result['limit_clearance_mm'])

    def test_clearance_requirement_is_checked_over_entire_interval(self):
        pair=self.pair();pair['required_diametral_clearance_mm']={'lower':.2,'upper':.25}
        self.assertEqual(paired_fit.audit(pair)['requirement_status'],'violated')
        pair['required_diametral_clearance_mm']={'lower':.19,'upper':.23}
        self.assertEqual(paired_fit.audit(pair)['requirement_status'],'met')

    def test_unknown_units_or_same_object_or_missing_source_refuse(self):
        for kind in ('unit','object','source'):
            pair=self.pair()
            if kind=='unit':pair['shaft']['unit']='H7'
            elif kind=='object':
                pair['shaft']['component_id']=pair['hole']['component_id'];pair['shaft']['feature_id']=pair['hole']['feature_id']
            else:pair['shaft']['source']=''
            with self.subTest(kind=kind):self.assertEqual(paired_fit.audit(pair)['status'],'needs_input')


if __name__=='__main__':unittest.main(verbosity=2)
