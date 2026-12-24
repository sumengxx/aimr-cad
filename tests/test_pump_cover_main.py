import copy
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from parts import pump_cover_main as p
from core import api_functions as api,profile_geometry as paths,section_checks


class CoverMainTests(unittest.TestCase):
    def test_rail_axis_and_profile_use_actual_right_plane_basis(self):
        rail=next(n for n in p.recipe()['nodes'] if n['id']=='LONGITUDINAL_RAIL')
        self.assertEqual(rail['axis_point'],[-5,6])
        self.assertEqual(rail['profile'],dict(type='rect',x=-15,y=-24,w=10,h=60))
        self.assertEqual(p.recipe()['expected_dims_mm'],[98,68.5,20])

    def test_source_and_base_spec_bindings_are_checked(self):
        spec=p.load_spec();self.assertEqual(spec['part_id'],4)
        fake=MagicMock();fake.read_text.return_value='{}'
        with patch.object(p,'SPEC',fake):
            with self.assertRaises((KeyError,ValueError)):p.load_spec()

    def test_thread_end_stays_at_drawing_24_after_chamfer(self):
        expected=p.expected_threads()['threads'][0]
        self.assertEqual(expected['center_mm'][1]-expected['depth_mm'],36-24)
        self.assertEqual(expected['diameter_mm'],10)
        self.assertNotIn('M10_THREAD',p.plan()['order'])  # Annotation is verified by its own child-feature scanner.

    def test_outer_fillet_excludes_concave_edges_under_pads(self):
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
        import build_pump_cover_main_live as worker
        from core import builder
        up,down=MagicMock(),MagicMock()
        for edge,z in [(up,1),(down,-1)]:
            face=MagicMock();face.GetSurface.return_value.IsPlane.return_value=True
            face.Normal=[0,0,z];edge.GetTwoAdjacentFaces2.return_value=[face]
        with patch('bridge.sw_session.cast',side_effect=lambda obj,typ:obj),patch.object(api,'find_edges_at_z',return_value=[]), \
             patch.object(builder,'_edges_on_profile_at_z',return_value=[up,down]):
            self.assertEqual(worker.fillet_targets(MagicMock(),'outer'),[up])
        groups=[n for n in p.recipe()['nodes'] if n['op']=='fillet_group']
        self.assertEqual([n['group'] for n in groups],['outer_feet','rear'])

    def test_filled_oil_path_cannot_pass_independent_sections(self):
        group=p.section_requirements()
        def solid(o,d):
            spec=next(q for q in group['probes'] if q['origin_mm']==o)
            intervals=copy.deepcopy(spec['expected_material_mm'])
            if spec['id']=='axial_oil_0':intervals=[[intervals[0][0],intervals[-1][1]]]
            return dict(material_intervals_mm=intervals)
        self.assertEqual(section_checks.evaluate_group(group,solid)['status'],'failed')

    def test_missing_rear_fillet_fails_finishing_probe(self):
        group=p.finishing_requirements()
        def sharp(o,d):
            expected=group['probes'][0]['expected_material_mm'] if o[0]==.5 else group['probes'][1]['expected_material_mm']
            return dict(material_intervals_mm=[[5,15+math.sqrt(100-.25)]] if o[0]==.5 else expected)
        self.assertEqual(section_checks.evaluate_group(group,sharp)['status'],'failed')

    def test_unchanged_front_and_rotated_right_axis_selection_for_boss_and_cut(self):
        identity=(1,0,0,0,1,0,0,0,1,0,0,0,1,0,0,0)
        right=(0,0,1,0,1,0,-1,0,0,0,0,0,1,0,0,0)
        for fn in (api.revolve_profile_on_edge,api.revolve_cut_on_edge):
            for plane,xform,point,expected in [('front',identity,[10,20],(.01,.02,0)),('right',right,[-5,6],(0,.006,.005))]:
                model=MagicMock();ext=model.Extension
                with patch.object(api,'cast',side_effect=lambda obj,typ:obj),patch.object(api,'select_plane'),patch.object(api,'_draw_profile'), \
                    patch.object(api,'_sketch_xform',return_value=xform),patch.object(api,'last_sketch_name',return_value='S'), \
                    patch.object(api,'_select_sketch',return_value=True),patch.object(api,'_revolve_selected'),patch.object(api,'rebuild'):
                    fn(model,plane,dict(type='rect',x=0,y=0,w=1,h=1),point)
                self.assertEqual(ext.SelectByID2.call_args.args[2:5],expected)

    def test_missing_transform_stops_before_native_revolve(self):
        model=MagicMock()
        with patch.object(api,'cast',side_effect=lambda obj,typ:obj),patch.object(api,'select_plane'),patch.object(api,'_draw_profile'), \
            patch.object(api,'_sketch_xform',return_value=None),patch.object(api,'_revolve_selected') as native:
            with self.assertRaises(RuntimeError):api.revolve_cut_on_edge(model,'right',dict(type='rect'),[-5,6])
            native.assert_not_called()

    def test_main_shape_cannot_be_counted_as_complete_manufacturing_acceptance(self):
        actual=dict(bodies=1,dims_mm=[98,68.5,20],sections=dict(status='passed'),thread_review=dict(status='passed'),
                    finishing=dict(status='passed'),spheres=[dict(center_mm=[-19.25,0,0],radius_mm=15)],
                    surfaces=dict(complete=True,cylinders=[dict(radius_mm=r,axis=[1 if i==a else 0 for i in range(3)],origin_mm=c)
                        for r,a,c in [(15,0,[0,0,0]),(10,1,[0,0,5]),(8,2,[-19.25,0,0]),(4.25,1,[0,0,5]),
                                      (2.5,1,[0,0,5]),(2.5,2,[0,16,0]),(2.5,2,[0,-16,0])]]))
        result=p.review_geometry(actual)
        self.assertEqual(result['geometry_status'],'passed')
        self.assertEqual(result['requirements_status'],'needs_review')
        actual['spheres'][0]['center_mm'][0]+=1
        self.assertIn('SR15_END',p.review_geometry(actual)['errors'])


if __name__=='__main__':unittest.main()
