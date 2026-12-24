import copy, sys, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core import schema,compiler,reconstruction,validator,api_functions as api


def instruction():
    return copy.deepcopy(reconstruction.w.read('examples/reconstruction_revolve_cut_benchmarks_v1.json')['items'][0]['instruction'])


class CutRevolveTests(unittest.TestCase):
    def test_right_plane_cut_keeps_local_axis_and_independent_proof_requirement(self):
        data=instruction();data['features'][1]['plane']='right'
        feature=schema.validate_instruction(data)['features'][1]
        self.assertEqual(feature['plane'],'right')
        self.assertEqual(compiler.compile_plan(schema.validate_instruction(data))['expected_revolve_cut_checks'],
                         {'CAVITY':['VOLUME','SECTIONS']})

    def test_cut_is_not_an_additive_bound_and_keeps_critical_proof_links(self):
        plan=compiler.compile_plan(schema.validate_instruction(instruction()))
        self.assertEqual(plan['layers']['CAVITY'],2)
        self.assertEqual(plan['expected_dims_mm'],[40,50,40])
        self.assertEqual(plan['expected_revolve_cut_checks'],{'CAVITY':['VOLUME','SECTIONS']})
        self.assertFalse(plan['unverified_curve_features'])

    def test_unsupported_or_ambiguous_input_rejects_before_native(self):
        for change in [dict(verification_checks=[]),dict(verification_checks=['X','X']),
                       dict(angle=180),dict(merge=False),dict(plane='top'),dict(start_offset=2),
                       dict(axis={'from':[25,0],'to':[25,50]})]:
            data=instruction();data['features'][1].update(change)
            with self.subTest(change=change),self.assertRaises(schema.SchemaError):schema.validate_instruction(data)

    def test_preflight_requires_a_critical_ray_instead_of_volume_only(self):
        batch=reconstruction.w.read('examples/reconstruction_revolve_cut_benchmarks_v1.json')
        batch['items']=batch['items'][:1]
        for links in [['MISSING'],['VOLUME'],['BODY']]:
            data=copy.deepcopy(batch);data['items'][0]['instruction']['features'][1]['verification_checks']=links
            with patch.object(reconstruction.w,'read',return_value=data),self.assertRaisesRegex(ValueError,'INDEPENDENT_CRITICAL_SECTION'):
                reconstruction.load_batch('examples/reconstruction_revolve_cut_benchmarks_v1.json')
        self.assertEqual(len(reconstruction.load_batch('examples/reconstruction_revolve_cut_benchmarks_v1.json')['items']),3)

    def test_unmeasured_revolve_sections_cannot_be_accepted(self):
        scan=dict(available=True,complete=True,bodies=1,cylinders=[],sliver_faces=0)
        with patch.object(validator,'scan_surfaces',return_value=scan),patch.object(api,'read_part_box_m',return_value=((.04,.05,.04),None)):
            result=validator.validate_model(None,{},dict(expected_revolve_cut_checks={'CAVITY':['SECTIONS']}),tree=[])
        self.assertFalse(result['ok']);self.assertFalse(result['verified'])
        self.assertIn('REVOLVE_CUT_GEOMETRY_UNVERIFIED',[f['code'] for f in result['findings']])

    def test_outline_axis_uses_its_real_collinear_edge(self):
        f=instruction()['features'][1]
        with patch.object(api,'revolve_cut_on_edge',return_value='edge') as edge,patch.object(api,'revolve_profile_at') as separate:
            self.assertEqual(api.cut_revolve_at(None,'front',f['profile'],[20,-5],[20,55]),'edge')
            self.assertEqual(edge.call_args.args[3],[20,25]);separate.assert_not_called()

    def test_circle_with_no_outline_axis_uses_a_cut_centerline(self):
        profile=dict(type='circle',cx=30,cy=25,r=3)
        with patch.object(api,'revolve_cut_on_edge') as edge,patch.object(api,'revolve_profile_at',return_value='torus') as separate:
            self.assertEqual(api.cut_revolve_at(None,'front',profile,[20,0],[20,50]),'torus')
            self.assertTrue(separate.call_args.kwargs['is_cut']);edge.assert_not_called()


if __name__=='__main__':unittest.main()
