"""Fail closed on missing geometry and distinguish R2 from nearby wrong blends."""
import copy,math,sys,unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core import edge_blend_checks as blend,drawing_requirements as dr


class EdgeBlendChecks(unittest.TestCase):
    def test_selected_scope_is_explicit_bound_and_does_not_relax_legacy_whole_edge_check(self):
        check=dict(id='R2',label='R2',source_view='sourceR2',critical=True,metric='edge_blend_group',
            feature_name='RIB_R2',radius_mm=2,tolerance_mm=.005,scope='selected_edges',coverage_features=['RIB_R2','ROOT_R2'],
            targets=[dict(points_mm=[[0,0,0],[1,0,0],[2,0,0]])])
        spec=dict(version=1,id='source_subset',part='part',revision='1',sources=[dict(path='unused',sha256='unused')],checks=[check])
        observed=dict(status='passed',ok=True,contract_digest=blend.contract_digest(check),requested_edges=1,
            covered_edges=1,definition_edge_count=1,radius_mm=2,coverage_scope='selected_edges')
        with patch.object(dr,'source_errors',return_value=[]):
            self.assertTrue(dr.evaluate_spec(spec,blend_observer=lambda _:observed)['ok'])
            bad={**observed,'coverage_scope':'all_sharp'}
            self.assertFalse(dr.evaluate_spec(spec,blend_observer=lambda _:bad)['ok'])
            legacy=copy.deepcopy(spec);legacy['checks'][0].pop('scope');legacy['checks'][0].pop('coverage_features')
            legacy_obs={**observed,'contract_digest':blend.contract_digest(legacy['checks'][0])}
            self.assertFalse(dr.evaluate_spec(legacy,blend_observer=lambda _:legacy_obs)['ok'])
    def test_normals_are_normalized_and_opposite_faces_are_not_smooth(self):
        self.assertAlmostEqual(blend.angle_degrees([2,0,0],[0,3,0]),90)
        self.assertAlmostEqual(blend.angle_degrees([1,0,0],[-1,0,0]),180)
        for bad in ([0,0,0],[math.nan,0,1],[1,2]):
            with self.assertRaises(ValueError):blend.unit(bad)

    def test_surface_evaluation_requires_normal_and_both_curvatures(self):
        for values in ([1,0,0], [0]*11, [1,0,0]+[0]*7+[math.nan]):
            with self.assertRaises((ValueError,RuntimeError)):
                blend.evaluation(NS(EvaluateAtPoint=lambda *a:values),[0,0,0])

    def test_unrounded_or_wrong_radius_or_remote_surface_cannot_pass(self):
        p=[0,0,0];q=[.5,.5,0]
        self.assertTrue(blend.sample_result(p,q,[0,500],2,.01)['passed'])
        for closest,curves in [(p,[0,500]),(q,[0,400]),([5,0,0],[0,500])]:
            self.assertFalse(blend.sample_result(p,closest,curves,2,.01)['passed'])
        self.assertTrue(blend.sample_result(p,q,[0,-500],2,.01)['passed'])

    def test_targets_refuse_duplicate_reversed_edges_and_nonfinite_points(self):
        target={'points_mm':[[0,0,0],[1,0,0],[2,0,0]]}
        blend.validate_targets([target])
        for targets in ([],[target,{'points_mm':list(reversed(target['points_mm']))}],
                        [{'points_mm':[[0,0,0],[math.nan,0,0],[2,0,0]]}],
                        [{'points_mm':[[0,0,0],[True,0,0],[2,0,0]]}]):
            with self.assertRaises(ValueError):blend.validate_targets(targets)

    def test_requirement_gate_needs_bound_coverage_not_just_a_passed_flag(self):
        check=dict(id='R2',label='R2',source_view='isometric',critical=True,metric='edge_blend_group',
                   feature_name='EDGE_R2',radius_mm=2,tolerance_mm=.01,targets=[{'points_mm':[[0,0,0],[1,0,0],[2,0,0]]}])
        spec=dict(version=1,id='test_blend',part='part',revision='1',sources=[{'path':'unused','sha256':'unused'}],checks=[check])
        observed=dict(status='passed',ok=True,contract_digest=blend.contract_digest(check),requested_edges=1,
                      covered_edges=1,definition_edge_count=1,radius_mm=2,remaining_edges=dict(complete=True,sharp_count=0))
        with patch.object(dr,'source_errors',return_value=[]):
            self.assertFalse(dr.evaluate_spec(spec)['verified'])
            self.assertTrue(dr.evaluate_spec(spec,blend_observer=lambda _:observed)['ok'])
            for field,value in [('contract_digest','wrong'),('covered_edges',0),('radius_mm',3),
                                ('remaining_edges',dict(complete=False,sharp_count=0))]:
                bad={**observed,field:value}
                self.assertFalse(dr.evaluate_spec(spec,blend_observer=lambda _:bad)['ok'])
            def unavailable(_):raise RuntimeError('native evidence unavailable')
            self.assertFalse(dr.evaluate_spec(spec,blend_observer=unavailable)['verified'])

    def inspect_model(self,normal2=(0,1,0),sense=False):
        def face(n,reverse=False):return NS(GetSurface=lambda:NS(EvaluateAtPoint=lambda *p:list(n)+[0]*8),FaceInSurfaceSense=lambda:reverse)
        edge=NS(GetCurve=lambda:NS(IsLine=lambda:True,IsCircle=lambda:False),Evaluate2=lambda p,n:[p,0,0],GetClosestPointOn=lambda *p:p,
                GetCurveParams3=lambda:NS(UMinValue=0,UMaxValue=1),GetTwoAdjacentFaces2=lambda:[face((1,0,0)),face(normal2,sense)])
        model=NS(GetBodies2=lambda *a:[NS(GetEdges=lambda:[edge])])
        return model,edge

    @patch.object(blend,'cast',side_effect=lambda value,_:value)
    def test_inventory_captures_sharp_edges_and_excludes_smooth_seams(self,_):
        model,edge=self.inspect_model();result,edges=blend.inspect(model)
        self.assertEqual((result['sharp_count'],len(edges)),(1,1))
        model,_=self.inspect_model((1,0,0));result,edges=blend.inspect(model)
        self.assertEqual((result['sharp_count'],len(edges)),(0,0))
        model,_=self.inspect_model((-1,0,0),True);result,edges=blend.inspect(model)
        self.assertEqual(result['smooth_count'],1)

    @patch.object(blend,'cast',side_effect=lambda value,_:value)
    def test_trimmed_edge_coordinates_are_used_and_off_edge_samples_refused(self,_):
        model,edge=self.inspect_model()
        edge.GetCurve=lambda:NS(Evaluate2=lambda *p:(_ for _ in ()).throw(AssertionError('untrimmed curve evaluation')),IsLine=lambda:True)
        result,_=blend.inspect(model)
        self.assertEqual(result['edges'][0]['points_mm'][1],[500,0,0])
        edge.GetClosestPointOn=lambda *p:[0,1,0]
        with self.assertRaisesRegex(RuntimeError,'TRIMMED_EDGE'):blend.inspect(model)

    @patch.object(blend,'cast',side_effect=lambda value,_:value)
    def test_missing_adjacent_face_and_multiple_bodies_do_not_mean_zero_sharp_edges(self,_):
        model,edge=self.inspect_model();edge.GetTwoAdjacentFaces2=lambda:[]
        with self.assertRaisesRegex(RuntimeError,'ADJACENT'):blend.inspect(model)
        model.GetBodies2=lambda *a:[]
        with self.assertRaisesRegex(RuntimeError,'ONE_SOLID'):blend.inspect(model)


if __name__=='__main__':unittest.main()
