from pathlib import Path
import copy,json,sys,tempfile,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core import case_design as d


class CaseDesignTests(unittest.TestCase):
    def setUp(self):
        self.request=json.loads((d.w.ROOT/'examples/m4_flange_request.json').read_text(encoding='utf-8'))

    def test_nearest_case_is_large_and_fixed_interfaces_are_preserved(self):
        plan=d.generate(self.request)
        self.assertEqual(plan['source_case'],'p6_large')
        self.assertEqual(len(plan['candidates']),3)
        self.assertEqual(plan['case_selection'][0]['normalized_interface_distance'],0)
        for candidate in plan['candidates']:
            for key,value in self.request['interface'].items():self.assertEqual(candidate['trace']['values'][key],value)
            self.assertEqual(candidate['trace']['values']['total_h'],46)
            self.assertIn('base_t',candidate['inherited_parameters'])
            self.assertTrue(candidate['trace']['parent_trace_sha256'])

    def test_geometry_tradeoff_is_explicit_and_never_mechanical_acceptance(self):
        p=d.generate(self.request);c=p['candidates']
        self.assertEqual([x['outer_hole_material_margin_mm'] for x in c],[3,4,6])
        self.assertLess(c[0]['estimated_volume_mm3'],c[1]['estimated_volume_mm3'])
        self.assertLess(c[1]['estimated_volume_mm3'],c[2]['estimated_volume_mm3'])
        self.assertTrue(all(x['geometric_pareto'] for x in c))
        self.assertFalse(p['engineering_accepted']);self.assertEqual(p['mechanical_status'],'not_run')
        self.assertTrue(all(x['requirements_status']=='needs_review' and not x['engineering_accepted'] for x in c))

    def test_request_envelope_is_not_silently_relaxed(self):
        self.request['envelope']['outer_d_max']=71
        p=d.generate(self.request)
        self.assertEqual(len(p['candidates']),1);self.assertEqual(len(p['rejected']),2)
        self.request['envelope']['total_h_max']=45
        p=d.generate(self.request)
        self.assertEqual(p['status'],'no_feasible_geometry');self.assertFalse(p['candidates'])

    def test_geometric_collision_is_rejected(self):
        self.request['variants']={'neck_d':[44]}
        p=d.generate(self.request)
        self.assertFalse(p['candidates']);self.assertIn('颈部',p['rejected'][0]['reason'])

    def test_invalid_requests_fail_before_cad(self):
        for value in (True,float('nan'),float('inf'),81):
            req=copy.deepcopy(self.request);req['variants']={'outer_d':[value]}
            with self.subTest(value=value),self.assertRaises(ValueError):d.validate_request(req)
        for change in ({'extra':1},{'purpose':'customer_approved_design'},{'variants':{'bore_d':[14]}}):
            req=copy.deepcopy(self.request);req.update(change)
            with self.subTest(change=change),self.assertRaises(ValueError):d.validate_request(req)

    def test_cartesian_explosion_and_duplicates_are_rejected(self):
        self.request['variants']={'outer_d':list(range(56,81)),'base_t':[8,9,10,11,12]}
        with self.assertRaisesRegex(ValueError,'LIMIT'):d.validate_request(self.request)
        self.request['variants']={'outer_d':[70,70]}
        with self.assertRaisesRegex(ValueError,'DUPLICATE'):d.validate_request(self.request)

    def test_case_metadata_cannot_change_historical_parameter_values(self):
        catalog=json.loads(d.CATALOG.read_text(encoding='utf-8'));catalog['cases'][1]['values']['bore_d']=16
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'catalog.json';path.write_text(json.dumps(catalog),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'IDENTITY'):d.load_catalog(path)

    def test_evidence_hash_and_path_must_match(self):
        for mutation,error in [('hash','EVIDENCE_CHANGED'),('path','PATH_BOUNDARY')]:
            catalog=json.loads(d.CATALOG.read_text(encoding='utf-8'))
            evidence=catalog['cases'][0]['evidence']['native']
            if mutation=='hash':evidence['sha256']='0'*64
            else:evidence['path']='../outside.sldprt'
            with tempfile.TemporaryDirectory() as tmp:
                path=Path(tmp)/'catalog.json';path.write_text(json.dumps(catalog),encoding='utf-8')
                with self.subTest(mutation=mutation),self.assertRaisesRegex(ValueError,error):d.load_catalog(path)


if __name__=='__main__':unittest.main(verbosity=2)
