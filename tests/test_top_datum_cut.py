import sys, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from core import api_functions as api, compiler, schema


def instruction():
    return dict(version='2.0', unit='mm', name='top-datum', features=[
        dict(id='BASE', op='extrude', plane='top', start_offset=-35,
             profile=dict(type='rect', x=-20, y=-15, w=40, h=30), depth=23),
        dict(id='CUT', op='cut', plane='top', from_plane=True, start_offset=-12, depth=23,
             profile=dict(type='path', start=[10,-3], segments=[
                 dict(type='arc', to=[4,-3], center=[7,-3], clockwise=False),
                 dict(type='arc', to=[10,-3], center=[7,-3], clockwise=False)]))])


class TopDatumTests(unittest.TestCase):
    def test_top_cut_preserves_world_z_sign_and_does_not_expand_body_bounds(self):
        norm = schema.validate_instruction(instruction())
        plan = compiler.compile_plan(norm)
        self.assertEqual(plan['expected_dims_mm'], [40,23,30])
        self.assertEqual(plan['layers']['CUT'], 2)
        self.assertFalse(plan['unverified_curve_features'])
        for curve in plan['expected_curves']:
            self.assertEqual(curve['center_mm'], [7,-12,-3])
            self.assertEqual(curve['axis'], [0,1,0])

    def test_face_reference_and_non_cut_cannot_masquerade_as_datum_cut(self):
        for change in [dict(on=dict(target='BASE', kind='back')), dict(op='extrude')]:
            data = instruction(); data['features'][1].update(change)
            with self.subTest(change=change), self.assertRaises(schema.SchemaError):
                schema.validate_instruction(data)

    def test_native_start_and_direction_follow_world_axis_for_both_normal_signs(self):
        class Sketch:
            AddToDB=False
            DisplayWhenAdded=True
            def InsertSketch(self, _): pass
        class Manager:
            def FeatureCut3(self, *args): self.args=args; return 'cut'
        class Model:
            def __init__(self): self.SketchManager=Sketch(); self.FeatureManager=Manager()
            def GetActiveSketch2(self): return self.SketchManager
        for plane, axis, kind in [('front',2,'top'), ('right',0,'right'), ('top',1,'back')]:
            for sign in [-1,1]:
                for start in [-12,23]:
                    for reverse in [False,True]:
                        normal=[0,0,0]; normal[axis]=sign; model=Model()
                        with self.subTest(plane=plane,sign=sign,start=start,reverse=reverse), \
                             patch.object(api,'cast',side_effect=lambda o,k:o), \
                             patch.object(api,'select_plane'), patch.object(api,'_sketch_xform',return_value=object()), \
                             patch.object(api.refmod,'sketch_normal',return_value=normal), \
                             patch.object(api,'_draw_profile_mapped') as draw:
                            api.cut_profile_from_plane(model,plane,{},5,start,reverse)
                            self.assertEqual(draw.call_args.args[3]['kind'],kind)
                            self.assertEqual(model.FeatureManager.args[2],reverse != (sign < 0))
                            self.assertEqual(model.FeatureManager.args[-3:],(3,abs(start)/1000,start*sign < 0))


if __name__ == '__main__': unittest.main()
