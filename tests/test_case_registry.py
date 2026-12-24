import copy
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from core import case_registry as registry,workflow_runner as w


class CaseRegistryTests(unittest.TestCase):
    def slider(self,pitch=75):
        return dict(id='slider_transfer',family='m4_slider7_pitch_template_v1',
                    parameters=dict(pitch=pitch),purpose='geometry_case_transfer')

    def test_two_families_and_six_archived_cases_have_bound_evidence(self):
        rows=registry.load()
        self.assertEqual(len(rows),6)
        self.assertEqual(len({row['case']['family'] for row in rows}),2)

    def test_slider_uses_nearest_same_family_and_requires_new_verification(self):
        plan=registry.transfer(self.slider())
        self.assertEqual(plan['source_case'],'SLIDER_P70')
        self.assertEqual(plan['trace']['values']['pitch'],75)
        self.assertEqual(plan['trace']['values']['length'],95)
        self.assertFalse(plan['reuse_existing_native_eligible'])
        self.assertEqual(plan['native_geometry_status'],'not_built')
        self.assertEqual(plan['independent_requirements_status'],'new_independent_requirements_required')
        self.assertFalse(plan['engineering_accepted'])

    def test_identical_geometry_can_reuse_archived_case_without_claiming_new_trial(self):
        plan=registry.transfer(self.slider(70))
        self.assertEqual(plan['source_case'],'SLIDER_P70')
        self.assertTrue(plan['reuse_existing_native_eligible'])
        self.assertEqual(plan['native_geometry_status'],'archived_case_verified')

    def test_flange_fixed_parameters_are_applied_with_explicit_inheritance(self):
        request=dict(id='flange',family='stepped_flange_fixture_v1',purpose='geometry_case_transfer',
                     parameters=dict(outer_d=74,bore_d=14,bolt_pcd=52,bolt_d=8,tip_d=32))
        plan=registry.transfer(request)
        self.assertEqual(plan['source_case'],'p6_large')
        self.assertIn('neck_h',plan['inherited_parameters'])
        for key,value in request['parameters'].items():self.assertEqual(plan['trace']['values'][key],value)

    def test_outside_family_bounds_returns_rejections_without_default_substitution(self):
        result=registry.transfer(self.slider(81))
        self.assertEqual(result['status'],'no_feasible_transfer')
        self.assertEqual(len(result['rejected_sources']),3)

    def test_unknown_family_parameter_and_nonfinite_input_refuse(self):
        for change in [dict(family='not_a_family'),dict(parameters=dict(unknown=1)),
                       dict(parameters=dict(pitch=float('nan'))),dict(parameters=dict(pitch=True))]:
            request=self.slider();request.update(change)
            with self.subTest(change=change),self.assertRaises(ValueError):registry.transfer(request)

    def test_mechanical_or_customer_acceptance_cannot_be_requested_from_geometry_index(self):
        request=self.slider();request['purpose']='customer_engineering_design'
        with self.assertRaisesRegex(ValueError,'GEOMETRY_TRANSFER_REQUEST'):registry.transfer(request)

    def test_changed_case_values_family_or_native_hash_refuse(self):
        base=ROOT/'output/m4_case_registry_20261028/test_tmp';base.mkdir(parents=True,exist_ok=True)
        raw=w.read(registry.INDEX)
        for kind in ['parameter','family','hash','path']:
            with tempfile.TemporaryDirectory(dir=base) as folder:
                data=copy.deepcopy(raw);case=data['cases'][0]
                if kind=='parameter':case['parameters']['bore_d']+=1
                elif kind=='family':case['family']='another_family'
                elif kind=='hash':case['evidence']['native']['sha256']='0'*64
                else:case['evidence']['native']['path']='../outside.sldprt'
                path=Path(folder)/'index.json';w.atomic(path,data)
                with self.subTest(kind=kind),self.assertRaises(ValueError):registry.load(path)

    def test_duplicate_case_identity_refuses(self):
        base=ROOT/'output/m4_case_registry_20261028/test_tmp';base.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as folder:
            raw=w.read(registry.INDEX);raw['cases'].append(copy.deepcopy(raw['cases'][0]))
            path=Path(folder)/'index.json';w.atomic(path,raw)
            with self.assertRaisesRegex(ValueError,'DUPLICATE_CASE'):registry.load(path)

    def test_valid_trace_from_other_case_cannot_relabel_an_unrelated_native(self):
        base=ROOT/'output/m4_case_registry_20261028/test_tmp';base.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as folder:
            data=w.read(registry.INDEX)
            data['cases'][0]['parameters']=copy.deepcopy(data['cases'][1]['parameters'])
            data['cases'][0]['evidence']['trace']=copy.deepcopy(data['cases'][1]['evidence']['trace'])
            path=Path(folder)/'index.json';w.atomic(path,data)
            with self.assertRaisesRegex(ValueError,'TRACE_AND_NATIVE_BUILD_INSTRUCTION_MISMATCH'):registry.load(path)


if __name__=='__main__':unittest.main(verbosity=2)
