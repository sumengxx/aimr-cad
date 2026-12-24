import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core import source_parameters as sp
import test_source_parameters as source_fixture


class SourceExtrusionTests(unittest.TestCase):
    def contract(self):
        c=source_fixture.SourceParameterTests().contract()
        c['source_values_mm'].update(T=28,TU=20)
        c['editable_source_limits_mm']=dict(T=[28,30])
        c['extrusion_bindings']=[];c['extrusion_baselines']=[]
        for fid,name,formula,value in [(79,'BASE','T',28),(86,'UPPER','TU',20),(93,'HOLE',None,0)]:
            dimensions=[]
            if formula:
                dimensions=[dict(name=f'D1@{name}@model.Part',value_m=value/1000,parameter_type=0,dimension_type=2,driven_state=2),
                            dict(name=f'D19@{name}@model.Part',value_m=0,parameter_type=0,dimension_type=2,driven_state=2)]
                c['extrusion_bindings'].append(dict(feature_id=fid,parameter_name=f'D1@{name}',label=formula,
                    source_formula=formula,nominal_mm=value,observed_dimension_type=2))
            c['extrusion_baselines'].append(dict(id=fid,name=name,type='Extrusion' if fid==79 else 'ICE',
                is_boss=fid==86,both_directions=False,reverse_direction=False,from_type=0 if fid==93 else 3,
                end_condition=1 if fid==93 else 0,depth_mm=value,dimensions=dimensions))
        c['drawing_bindings'].update(base_depth='T',upper_depth='TU')
        c['positive_constraints'].append(dict(label='base thicker than upper',expression='T-TU'))
        return c

    def observed(self,contract,depth=30):
        rows=copy.deepcopy(contract['extrusion_baselines'])
        rows[0]['depth_mm']=depth;rows[0]['dimensions'][0]['value_m']=depth/1000
        return rows

    def check(self,compiled,rows,**kwargs):
        sketches=source_fixture.SourceParameterTests().observations(compiled,False)
        return sp.evaluate_native(compiled,sketches,extrusions=rows,**kwargs)

    def test_source_depth_changes_one_native_driver_and_no_sketches(self):
        contract=self.contract();compiled=sp.compile_update(contract,dict(T=30))
        self.assertEqual([u['parameter_name'] for u in compiled['updates']],['D1@BASE'])
        self.assertEqual(compiled['affected_feature_ids'],[79]);self.assertEqual(compiled['affected_sketch_ids'],[])
        self.assertEqual(compiled['expected_drawing_mm']['upper_depth'],20)
        self.assertTrue(self.check(compiled,self.observed(contract))['ok'])

    def test_restore_checks_previous_depth_and_restores_source_nominal(self):
        c=self.contract();compiled=sp.compile_update(c,{},dict(T=30))
        self.assertEqual((compiled['updates'][0]['expected_before_mm'],compiled['updates'][0]['target_mm']),(30,28))
        self.assertTrue(self.check(compiled,self.observed(c,30),before=True)['ok'])
        self.assertTrue(self.check(compiled,self.observed(c,28))['ok'])

    def test_compile_rejects_unobserved_wrong_owner_and_nonblind_mapping(self):
        for mutation in ['missing','owner','type','through','both']:
            c=self.contract()
            if mutation=='missing':c['extrusion_bindings'][0]['parameter_name']='D9@BASE'
            elif mutation=='owner':c['extrusion_bindings'][0]['feature_id']=86
            elif mutation=='type':c['extrusion_bindings'][0]['observed_dimension_type']=6
            elif mutation=='through':c['extrusion_baselines'][0]['end_condition']=1
            else:c['extrusion_baselines'][0]['both_directions']=True
            with self.assertRaises(ValueError,msg=mutation):sp.compile_update(c,dict(T=30))

    def test_definition_hole_termination_or_zero_offset_change_is_rejected(self):
        c=self.contract();compiled=sp.compile_update(c,dict(T=30))
        for mutation in ['hole_end','hole_depth','upper_depth','start_offset','from_type','reverse','boss','missing','duplicate','nan','reference']:
            rows=self.observed(c)
            if mutation=='hole_end':rows[2]['end_condition']=0
            elif mutation=='hole_depth':rows[2]['depth_mm']=28
            elif mutation=='upper_depth':rows[1]['depth_mm']=22
            elif mutation=='start_offset':rows[0]['dimensions'][1]['value_m']=.002
            elif mutation=='from_type':rows[0]['from_type']=0
            elif mutation=='reverse':rows[0]['reverse_direction']=True
            elif mutation=='boss':rows[0]['is_boss']=True
            elif mutation=='missing':rows.pop()
            elif mutation=='duplicate':rows.append(copy.deepcopy(rows[0]))
            elif mutation=='nan':rows[0]['dimensions'][0]['value_m']=float('nan')
            else:rows[0]['dimensions'][0]['driven_state']=1
            self.assertFalse(self.check(compiled,rows)['ok'],mutation)

    def test_unchanged_old_depth_and_omitted_observation_are_rejected(self):
        c=self.contract();compiled=sp.compile_update(c,dict(T=30))
        self.assertFalse(self.check(compiled,self.observed(c,28))['ok'])
        self.assertFalse(self.check(compiled,[])['ok'])


if __name__=='__main__':unittest.main()
