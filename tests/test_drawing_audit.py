"""Independent closure and omission gates; no COM or generated CAD needed."""
import copy
from fractions import Fraction
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from core import drawing_audit as audit, reconstruction as r, workflow_runner as w


class DrawingAuditTests(unittest.TestCase):
    def setUp(self):
        item=r.load_batch('examples/reconstruction_slider7_audited.json')['items'][0]
        self.audit=copy.deepcopy(item['drawing_audit'])
        self.instruction=item['instruction'];self.spec=item['requirements']
        self.checks=[dict(id=c['id'],status='passed',critical=c['critical']) for c in self.spec['checks']]
        self.tree=[f['id']+'[Native]' for f in self.instruction['features']]

    def preflight(self):
        return audit.preflight(self.audit,self.instruction,self.spec)

    def test_known_slider_closes_nine_derived_dimensions_without_recipe_numbers(self):
        result=self.preflight()
        self.assertTrue(result['ready']);self.assertFalse(result['geometry_verified'])
        expected=dict(overall_x=80,overall_y=20,cheek=7.5,slot_upper=12.5,
                      left_slot_end=15,right_slot_start=45,cross_x=30,cross_z=10,left_slot_depth=25)
        for name,value in expected.items():
            self.assertEqual(result['solver']['dimensions'][name]['value_mm'],value)
        self.assertFalse(result['engineering_accepted'])

    def test_closure_proof_is_an_exact_linear_combination_of_sources(self):
        result=self.preflight()['solver']['dimensions']['cheek']
        _,dims,eqs,_=audit.validate(self.audit,self.spec)
        totals={name:Fraction(0) for name in dims};constant=Fraction(0)
        for ref,weight in result['proof'].items():
            kind,key=ref.split(':');weight=Fraction(weight)
            if kind=='given':
                totals[key]+=weight;constant+=weight*Fraction(str(dims[key]['value_mm']))
            else:
                constant+=weight*Fraction(str(eqs[key]['constant_mm']))
                for name,value in eqs[key]['coefficients'].items():totals[name]+=weight*Fraction(str(value))
        self.assertEqual(constant,Fraction(15,2))
        self.assertEqual({name:value for name,value in totals.items() if value},{'cheek':Fraction(1)})

    def test_free_dimensions_do_not_hide_an_independently_unique_dimension(self):
        dims={key:dict(kind='unknown') for key in ('x','y','z')}
        eqs=dict(pair=dict(coefficients=dict(x=1,y=1),constant_mm=20),
                 known=dict(coefficients=dict(z=2),constant_mm=15))
        result=audit.solve(dims,eqs)
        self.assertEqual(result['status'],'UNDERCONSTRAINED')
        self.assertEqual(result['dimensions']['x']['status'],'UNDERCONSTRAINED')
        self.assertEqual(result['dimensions']['z']['value_mm'],7.5)

    def test_inconsistent_source_equations_never_yield_a_usable_dimension(self):
        self.audit['equations'].append(dict(id='bad_pitch',coefficients={'hole_pitch':1},
            constant_mm=61,view='TOP',evidence='故意错误对照，不改历史源表'))
        result=self.preflight()
        self.assertFalse(result['ready']);self.assertTrue(result['solver']['contradictions'])
        self.assertEqual(result['solver']['dimensions']['hole_pitch']['status'],'INCONSISTENT')

    def test_missing_symmetry_leaves_cheek_unknown_and_blocks(self):
        self.audit['equations']=[e for e in self.audit['equations'] if e['id']!='cheek_chain']
        result=self.preflight()
        self.assertFalse(result['ready'])
        self.assertEqual(result['solver']['dimensions']['cheek']['status'],'UNDERCONSTRAINED')

    def test_missing_slot_operation_is_found_even_when_all_declared_checks_pass(self):
        self.instruction=copy.deepcopy(self.instruction)
        self.instruction['features']=[f for f in self.instruction['features'] if f['id']!='SLOT_R']
        result=self.preflight()
        self.assertFalse(result['ready'])
        row=next(row for row in result['requirements'] if row['id']=='RIGHT_SLOT')
        self.assertIn('MISSING_PLANNED_FEATURE',row['issues'])

    def test_missing_native_feature_does_not_pass_on_check_status_alone(self):
        result=audit.verify(self.audit,self.instruction,self.spec,self.checks,self.tree[:-1])
        self.assertFalse(result['geometry_verified'])
        observed=dict(drawing_requirements=dict(ok=True,verified=True,checks=[]),drawing_audit=result)
        self.assertEqual(r.verdict(dict(accepted=True),observed),'needs_review')

    def test_native_and_all_linked_geometry_evidence_required(self):
        passed=audit.verify(self.audit,self.instruction,self.spec,self.checks,self.tree)
        self.assertTrue(passed['geometry_verified'])
        self.checks=[c for c in self.checks if c['id']!='HOLE_SECTIONS']
        self.assertFalse(audit.verify(self.audit,self.instruction,self.spec,self.checks,self.tree)['geometry_verified'])

    def test_measured_nested_cosmetic_thread_satisfies_its_linked_feature(self):
        self.instruction['features'].append(dict(id='THREAD'))
        self.spec['checks'].append(dict(id='THREAD_DIM', metric='cosmetic_thread_group', critical=True,
                                        threads=[dict(diameter_mm=8)]))
        row = next(item for item in self.audit['requirements'] if 'end_hole_diameter' in item['dimensions'])
        row['feature_ids'].append('THREAD')
        row['check_ids'].append('THREAD_DIM')
        row['check_bindings'].append(dict(check_id='THREAD_DIM', field=['threads',0,'diameter_mm'],
                                          expression='end_hole_diameter'))
        measured = dict(id='THREAD_DIM', status='passed', expected=dict(metric='cosmetic_thread_group'),
                        actual=dict(matches=[dict(actual=dict(name='THREAD'))]))
        self.checks.append(measured)
        self.assertTrue(audit.verify(self.audit,self.instruction,self.spec,self.checks,self.tree)['geometry_verified'])
        measured['actual']['matches'][0]['actual']['name'] = 'OTHER_THREAD'
        self.assertFalse(audit.verify(self.audit,self.instruction,self.spec,self.checks,self.tree)['geometry_verified'])

    def test_multi_position_datum_hole_expanded_subfeatures_require_all_positions(self):
        self.instruction=copy.deepcopy(self.instruction)
        self.instruction['features'].append(dict(id='FLANGE_HOLES', op='hole', positions=[[10, 0], [30, 0]]))
        row=self.audit['requirements'][0]
        row['feature_ids'].append('FLANGE_HOLES')
        tree_both=self.tree+['FLANGE_HOLES_1[ICE]', 'FLANGE_HOLES_2[ICE]']
        self.assertTrue(audit.verify(self.audit,self.instruction,self.spec,self.checks,tree_both)['geometry_verified'])
        tree_partial=self.tree+['FLANGE_HOLES_1[ICE]']
        res_partial=audit.verify(self.audit,self.instruction,self.spec,self.checks,tree_partial)
        self.assertFalse(res_partial['geometry_verified'])
        self.assertIn('MISSING_NATIVE_FEATURE', res_partial['requirements'][0]['issues'])

    def test_native_observer_does_not_lose_the_inventory_gate(self):
        from core import api_functions as api, validator, section_checks, thread_checks
        geometry=dict(ok=True,verified=True,checks=self.checks)
        with patch.object(api,'read_part_box_m',return_value=((.08,.02,.02),(0,0,0,.08,.02,.02))), \
             patch.object(api,'volume_m3',return_value=1e-6), \
             patch.object(api,'body_count',return_value=1), \
             patch.object(api,'feature_tree',return_value=self.tree[:-1]), \
             patch.object(validator,'scan_surfaces',return_value=dict(cylinders=[],complete=True)), \
             patch.object(section_checks,'observer',return_value=None), \
             patch.object(thread_checks,'scan',return_value=None), \
             patch.object(r.dr,'evaluate_spec',return_value=geometry):
            result=r.observe(object(),self.spec,audit=self.audit,instruction=self.instruction)
        self.assertTrue(result['drawing_requirements']['ok'])
        self.assertFalse(result['drawing_audit']['geometry_verified'])
        self.assertEqual(r.verdict(dict(accepted=True),result),'needs_review')

    def test_feature_map_may_be_many_to_many(self):
        self.audit['requirements'][2]['feature_ids']=['SLOT_L','SLOT_R']
        self.assertTrue(self.preflight()['ready'])

    def test_unmapped_plan_feature_is_not_silently_ignored(self):
        self.instruction=copy.deepcopy(self.instruction)
        self.instruction['features'].append(dict(id='UNEXPLAINED_CUT'))
        self.assertIn('UNMAPPED_PLAN_FEATURES',self.preflight()['issues'])

    def test_wrong_requirement_value_conflicts_with_solved_dimension(self):
        self.spec=copy.deepcopy(self.spec)
        next(c for c in self.spec['checks'] if c['id']=='SIZE_x')['value_mm']=81
        result=self.preflight()
        self.assertFalse(result['ready'])
        self.assertIn('REQUIREMENT_VALUE_CONFLICT',result['requirements'][0]['issues'])

    def test_unknown_noncritical_and_manual_links_cannot_certify_coverage(self):
        for change in ('unknown','noncritical','manual'):
            with self.subTest(change=change):
                spec=copy.deepcopy(self.spec)
                if change=='unknown':spec['checks']=[c for c in spec['checks'] if c['id']!='COUNTER']
                else:
                    row=next(c for c in spec['checks'] if c['id']=='COUNTER')
                    row['critical']=False if change=='noncritical' else True
                    if change=='manual':row['metric']='manual'
                self.assertFalse(audit.preflight(self.audit,self.instruction,spec)['ready'])

    def test_reference_subset_can_proceed_without_claiming_full_inventory(self):
        self.audit.update(scope='reference_subset',scope_requirement_ids=['OUTLINE'])
        self.instruction=copy.deepcopy(self.instruction)
        self.instruction['features']=self.instruction['features'][:1]
        self.audit['dimensions'].append(dict(id='unresolved_detail',kind='unknown',unit='mm',
            view='SIDE',evidence='显式假设外的待定尺寸，仅用于范围外的局部'))
        self.audit['requirements'][-1]['dimensions'].append('unresolved_detail')
        result=self.preflight()
        self.assertTrue(result['ready']);self.assertFalse(result['inventory_fully_planned'])
        self.assertEqual(len(result['outside_scope']),5)

    def test_unreviewed_derivation_source_blocks_even_a_scoped_known_view(self):
        self.audit.update(scope='reference_subset',scope_requirement_ids=['OUTLINE'])
        self.instruction=copy.deepcopy(self.instruction);self.instruction['features']=self.instruction['features'][:1]
        self.audit['views'].append(dict(id='DETAIL',label='未核实来源关系',reviewed=False))
        self.audit['equations'][0]['view']='DETAIL'
        self.assertFalse(self.preflight()['ready'])

    def test_v2_requires_source_bound_audit_and_legacy_stays_compatible(self):
        batch=r.load_batch('examples/reconstruction_slider7_audited.json')
        path=str(ROOT/'requirements/reconstruction/slider7_audit.json')
        self.assertEqual(batch['input_bindings'][path],w.sha(path))
        self.assertIsNone(r.load_batch('examples/reconstruction_transfer.json')['items'][0]['drawing_audit'])
        raw=w.read(ROOT/'examples/reconstruction_slider7_audited.json')
        del raw['items'][0]['drawing_audit_file']
        with patch.object(r.w,'read',return_value=raw):
            with self.assertRaisesRegex(ValueError,'INVALID_RECONSTRUCTION_ITEM'):
                r.load_batch('examples/reconstruction_slider7_audited.json')

    def test_nonfinite_defaults_unknown_equations_and_wrong_source_are_rejected(self):
        base=copy.deepcopy(self.audit)
        changes=[lambda a:a['dimensions'][0].update(value_mm=float('nan')),
                 lambda a:a['dimensions'][-1].update(value_mm=3),
                 lambda a:a['equations'][0].update(expression='overall_x**2=100'),
                 lambda a:a['equations'][0]['coefficients'].update(missing=1),
                 lambda a:a.update(sources=[]),
                 lambda a:a['requirements'][0]['check_bindings'][0].update(expression='__import__("os").getcwd()')]
        for change in changes:
            with self.subTest(change=change):
                self.audit=copy.deepcopy(base);change(self.audit)
                try:result=self.preflight()
                except ValueError:continue
                self.assertFalse(result['ready'])


if __name__=='__main__':unittest.main(verbosity=2)
