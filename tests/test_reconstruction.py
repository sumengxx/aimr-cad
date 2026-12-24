import copy,json,sys,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core import drawing_requirements as dr,reconstruction as r,schema


class ReconstructionTests(unittest.TestCase):
    def setUp(self):
        self.spec=dr.load_path('requirements/reconstruction/washer13.json')

    def test_external_table_does_not_register_part_in_python(self):
        before=dict(dr.CATALOGS)
        self.assertEqual(self.spec['id'],'generic_washer13')
        self.assertEqual(dr.CATALOGS,before);self.assertNotIn(self.spec['id'],dr.CATALOGS)
        with self.assertRaises(ValueError):dr.load_path('../outside.json')
        ref='file:requirements/reconstruction/washer13.json'
        self.assertEqual(dr.normalize_id(ref),ref)
        self.assertEqual(dr.load_catalog(ref)['id'],self.spec['id'])
        with self.assertRaises(ValueError):dr.normalize_id('file:../outside.json')

    def test_cross_structure_batch_has_one_generic_preflight(self):
        batch=r.load_batch('examples/reconstruction_transfer.json')
        self.assertEqual([i['preflight_status'] for i in batch['items']],['ready_for_native']*3+['blocked_requirements','ready_for_native'])
        self.assertFalse(batch['part_specific_python_required'])
        self.assertEqual(batch['assessment'],'known_reference_transfer')
        self.assertTrue(all(i['instruction']['requirements_id'].startswith('file:') for i in batch['items']))

    def test_old_diagonal_probe_origins_warn_and_corrected_origins_do_not(self):
        old=r.load_batch('examples/reconstruction_tee_flower_coupon_v2.json')['items'][0]
        warnings=old['preflight_warnings']
        self.assertEqual([(w['check_id'],w['probe_index']) for w in warnings],
                         [('FLOWER_SECTIONS',1),('FLOWER_SECTIONS',2)])
        self.assertTrue(all(w['code']=='RAY_ORIGIN_IN_ESTIMATED_BODY_ENVELOPE' for w in warnings))
        self.assertEqual(old['preflight_status'],'ready_for_native')
        original=dr.load_path('requirements/reconstruction/housing/tee_flower_coupon_v2.json')
        self.assertEqual(old['requirements'],original)
        fixed=r.load_batch('examples/reconstruction_tee_flower_coupon_v3.json')['items'][0]
        self.assertEqual(fixed['preflight_warnings'],[])

    def test_ray_warnings_preserve_critical_manual_blocking(self):
        item=r.load_batch('examples/reconstruction_tee_known_stage_v2.json')['items'][0]
        expected=[c['id'] for c in item['requirements']['checks'] if c['critical'] and c['metric']=='manual']
        self.assertEqual(len(expected),4)
        self.assertEqual(item['preflight_status'],'blocked_requirements')
        self.assertEqual(item['unresolved_critical_checks'],expected)

    def test_union_gap_is_only_an_advisory_not_a_material_claim(self):
        normalized=schema.validate_instruction(dict(version='2.0',unit='mm',name='separate blocks',features=[
            dict(id='A',op='extrude',profile=dict(type='rect',x=0,y=0,w=4,h=4),depth=4,merge=False),
            dict(id='B',op='extrude',profile=dict(type='rect',x=20,y=0,w=4,h=4),depth=4,merge=False)]))
        probe=dict(origin_mm=[10,2,2],direction=[0,0,1],expected_material_mm=[])
        warnings=r._ray_origin_warnings(normalized,dict(checks=[dict(id='GAP',metric='ray_group',probes=[probe])]))
        self.assertEqual(len(warnings),1)
        self.assertEqual(warnings[0]['estimated_bounds_mm'],[0,0,0,24,4,4])
        self.assertIn('Advisory',warnings[0]['scope'])
        self.assertEqual(probe['origin_mm'],[10,2,2])

    def test_generic_requirements_reach_original_delivery_gate(self):
        from core import api_functions as api,validator,delivery
        cylinders=[dict(axis=[0,0,1],origin_mm=[0,0,0],radius_mm=v,faces=1) for v in (8,5.5)]
        scan=dict(available=True,complete=True,bodies=1,cylinders=cylinders,sliver_faces=0)
        with patch.object(validator,'scan_surfaces',return_value=scan), \
             patch.object(api,'read_part_box_m',return_value=((.016,.016,.002),None)), \
             patch.object(api,'volume_m3',return_value=212.05750411731105e-9):
            result=validator.validate_model(None,{'requirements_id':'file:requirements/reconstruction/washer13.json'},
                                            {'expected_dims_mm':[16,16,2]},tree=[])
        self.assertEqual(result['status'],'failed')
        self.assertEqual(delivery.assess_delivery(result),'failed')

    def test_independent_geometry_rejects_wrong_bore_even_if_recipe_passes(self):
        cylinders=[dict(axis=[0,0,1],origin_mm=[0,0,0],radius_mm=v) for v in (8,5.5)]
        result=dr.evaluate_spec(self.spec,dims_mm=[16,16,2],body_count=1,volume_mm3=212.05750411731105,
                                cylinders=cylinders,surfaces_verified=True)
        rows={c['id']:c for c in result['checks']}
        self.assertEqual(rows['ID']['status'],'failed');self.assertEqual(rows['VOL']['status'],'failed')
        self.assertEqual(r.verdict({'accepted':True},{'drawing_requirements':result}),'drawing_mismatch')

    def test_missing_measurements_cannot_pass_new_metrics(self):
        s=dr.load_path('requirements/reconstruction/pin5.json')
        result=dr.evaluate_spec(s,body_count=True,volume_mm3=float('nan'),surfaces_verified=False)
        for row in result['checks']:
            if row['expected']['metric'] in ('body_count','volume','surface_count'):
                self.assertEqual(row['status'],'unverified')
        self.assertFalse(result['ok']);self.assertFalse(result['verified'])

    def test_geometry_counts_and_volume_are_checked(self):
        s=dr.load_path('requirements/reconstruction/pin5.json')
        result=dr.evaluate_spec(s,body_count=2,volume_mm3=1,surface_counts={'conical':1},surfaces_verified=True)
        rows={c['id']:c['status'] for c in result['checks']}
        self.assertEqual([rows[k] for k in ('BODY','VOL','CONES')],['failed']*3)

    def test_unknown_sources_fail_before_cad(self):
        with patch.object(dr,'source_errors',return_value=['hash mismatch']):
            with self.assertRaisesRegex(ValueError,'SOURCE_CHANGED'):r.load_batch('examples/reconstruction_transfer.json')

    def test_critical_manual_cannot_be_cleared_by_other_measurements(self):
        spec=dr.load_path('requirements/reconstruction/missing_control.json')
        result=dr.evaluate_spec(spec,dims_mm=[4,4,10],body_count=1,volume_mm3=1,surfaces_verified=True)
        self.assertFalse(result['ok']);self.assertFalse(result['verified'])
        self.assertEqual(r.verdict({'accepted':True},{'drawing_requirements':result}),'needs_review')

    def test_dependency_order_cannot_hide_unverified_requirement(self):
        def check(key,refs=()):
            return dict(id=key,label=key,metric='envelope',axis='x',value_mm=16,tolerance_mm=.01,
                        source_view='test',critical=True,requires_checks=list(refs))
        spec=copy.deepcopy(self.spec);spec['checks']=[check('A',['B']),check('B',['C']),
            dict(id='C',label='C',metric='manual',critical=True,source_view='test')]
        result=dr.evaluate_spec(spec,dims_mm=[16,16,2])
        self.assertTrue(all(c['status']=='unverified' for c in result['checks']))

    def test_unknown_and_cyclic_dependencies_are_rejected(self):
        for refs in (['absent'],['BODY']):
            s=copy.deepcopy(self.spec);s['checks'][0]['requires_checks']=refs
            with self.subTest(refs=refs),self.assertRaises(ValueError):dr.validate_spec(s,s['id'])

    def test_new_metric_numeric_and_kind_validation(self):
        for metric,fields in [('volume',dict(value_mm3=True,tolerance_mm3=.01)),
                              ('volume',dict(value_mm3=1,tolerance_mm3=-1)),
                              ('body_count',dict(count=True)),('surface_count',dict(count=1,surface_kind='guessed'))]:
            s=copy.deepcopy(self.spec);s['checks']=[dict(id='T',label='T',metric=metric,critical=True,source_view='test',**fields)]
            with self.subTest(metric=metric,fields=fields),self.assertRaises(ValueError):dr.validate_spec(s,s['id'])

if __name__=='__main__':unittest.main(verbosity=2)
