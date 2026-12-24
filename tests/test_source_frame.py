import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core.source_frame import reflect_x,reflected_circle_sketch


class SourceFrameTests(unittest.TestCase):
    def test_spatial_predicates_reflect_but_lengths_intervals_and_original_are_immutable(self):
        spec=dict(id='old',checks=[dict(metric='cylinder',center_mm=[-2,3,4],axis=[1,0,0],radius_mm=9),
            dict(metric='ray_group',probes=[dict(origin_mm=[-90,8,-20],direction=[1,0,0],expected_material_mm=[[39,57]])]),
            dict(metric='volume',value_mm3=10,tolerance_mm3=.1)])
        transformed=reflect_x(spec,'new')
        self.assertEqual(spec['checks'][0]['center_mm'],[-2,3,4])
        self.assertEqual(transformed['checks'][0]['center_mm'],[2,3,4])
        self.assertEqual(transformed['checks'][1]['probes'][0]['direction'],[-1,0,0])
        self.assertEqual(transformed['checks'][1]['probes'][0]['expected_material_mm'],[[39,57]])
        self.assertEqual(transformed['checks'][2],spec['checks'][2])
    def test_reflection_requires_same_segments_and_actually_changed_geometry(self):
        def sketch(x):return dict(id=7,status=3,segments=[dict(id=[0,1],type=1,geometry_mm=[x,3,0,9])])
        self.assertTrue(reflected_circle_sketch(sketch(-2),sketch(2)))
        self.assertFalse(reflected_circle_sketch(sketch(-2),sketch(-2)))
        bad=sketch(2);bad['segments'][0]['geometry_mm'][-1]=8
        self.assertFalse(reflected_circle_sketch(sketch(-2),bad))
