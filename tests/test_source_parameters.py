import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from core import source_parameters as sp


class SourceParameterTests(unittest.TestCase):
    def contract(self):
        formulas = [(73,'D2@base','B',30),(80,'D4@stairs','B',30),
                    (80,'D5@stairs','B+RISE-DROP',38),(80,'D6@stairs','B+RISE',50)]
        return dict(version=1, unit='mm', source_values_mm=dict(B=30,RISE=20,DROP=12,H=75),
            editable_source_limits_mm=dict(B=[30,32]),
            bindings=[dict(sketch_id=sid,parameter_name=name,label=name,source_formula=expr,
                           nominal_mm=value,observed_dimension_type=12) for sid,name,expr,value in formulas],
            drawing_bindings=dict(base_height='B',rise='RISE',drop='DROP',height='H'),
            positive_constraints=[dict(label='positive upper tier',expression='H-B-RISE')])

    def observations(self, compiled, before=True):
        rows={}
        for d in compiled['native_targets']:
            sketch=rows.setdefault(d['sketch_id'],dict(id=d['sketch_id'],status=3,relation_types=[],dimensions=[]))
            sketch['dimensions'].append(dict(name=d['parameter_name']+'@model.Part',driven_state=2,
                dimension_type=d['dimension_type'],value_m=(d['expected_before_mm'] if before else d['target_mm'])/1000))
        return list(rows.values())

    def test_one_source_input_generates_four_updates_and_holds_other_source_lengths(self):
        c=sp.compile_update(self.contract(),dict(B=32))
        self.assertEqual(c['changed_source_names'],['B'])
        self.assertEqual([r['target_mm'] for r in c['updates']],[32,32,40,52])
        self.assertEqual(c['expected_drawing_mm'],dict(base_height=32,rise=20,drop=12,height=75))
        self.assertTrue(sp.evaluate_native(c,self.observations(c,False))['ok'])

    def test_restore_compiles_previous_and_target_values(self):
        c=sp.compile_update(self.contract(),{},dict(B=32))
        self.assertEqual([r['expected_before_mm'] for r in c['updates']],[32,32,40,52])
        self.assertEqual([r['target_mm'] for r in c['updates']],[30,30,38,50])

    def test_partial_update_is_rejected_even_with_fully_defined_sketches(self):
        c=sp.compile_update(self.contract(),dict(B=32));rows=self.observations(c)
        rows[0]['dimensions'][0]['value_m']=.032
        result=sp.evaluate_native(c,rows)
        self.assertFalse(result['ok'])
        self.assertEqual(result['mismatched_parameters'],['D4@stairs','D5@stairs','D6@stairs'])

    def test_unknown_locked_nonfinite_and_out_of_range_sources_rejected(self):
        for override in [dict(T=30),dict(RISE=21),dict(B=33),dict(B=float('nan'))]:
            with self.assertRaises(ValueError):sp.compile_update(self.contract(),override)

    def test_unsafe_expression_stale_nominal_or_duplicate_binding_refused(self):
        for change in ['call','nominal','duplicate']:
            c=self.contract()
            if change=='call':c['bindings'][0]['source_formula']='__import__("os").getcwd()'
            elif change=='nominal':c['bindings'][0]['nominal_mm']=31
            else:c['bindings'].append(copy.deepcopy(c['bindings'][0]))
            with self.assertRaises(ValueError):sp.compile_update(c,dict(B=32))

    def test_stale_wrong_type_missing_or_reference_native_parameter_rejected(self):
        c=sp.compile_update(self.contract(),dict(B=32))
        for mutation in ['missing','reference','type','nan','sketch']:
            rows=self.observations(c,False)
            if mutation=='missing':rows[0]['dimensions']=[]
            elif mutation=='reference':rows[0]['dimensions'][0]['driven_state']=1
            elif mutation=='type':rows[0]['dimensions'][0]['dimension_type']=11
            elif mutation=='nan':rows[0]['dimensions'][0]['value_m']=float('nan')
            else:rows[0]['id']=74
            self.assertFalse(sp.evaluate_native(c,rows)['ok'])


if __name__=='__main__':unittest.main()
