# -*- coding: utf-8 -*-
"""Check drawing constraints, derived tangencies and shared pump instructions."""
import json
import math
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from unittest.mock import Mock
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from parts import pump_body as pump
from core import api_functions as api, compiler, profile_geometry as paths, schema


class PumpProfileTests(unittest.TestCase):
    def test_front_envelope_and_radii_are_drawing_constraints(self):
        profile=pump.front_profile()
        self.assertEqual(paths.path_bounds(profile),(11,-30,109,30))
        arcs=[s for s in paths.segments(profile) if s['type']=='arc']
        self.assertEqual(sorted(round(s['radius'],6) for s in arcs),[7.5,7.5,7.5,7.5,38,38])
        self.assertFalse(paths.corner_points(profile))

    def test_front_and_rear_are_symmetric_about_drawing_center(self):
        for profile in [pump.front_profile(),pump.rear_profile()]:
            for x in range(10,111,5):
                for y in range(-35,36,5):
                    self.assertEqual(paths.contains_point(profile,x,y),paths.contains_point(profile,120-x,y))

    def test_rear_has_89_width_and_true_r13_r35_phi32(self):
        profile=pump.rear_profile()
        self.assertEqual(paths.path_bounds(profile),(15.5,-16,104.5,29))
        arcs=list(paths.segments(profile))
        for radius,count in [(16,4),(13,1),(3.5,1)]:
            self.assertEqual(sum(s['type']=='arc' and abs(s['radius']-radius)<1e-6 for s in arcs),count)
        self.assertFalse(paths.corner_points(profile))

    def test_notch_is_concave_and_does_not_erase_the_bridge(self):
        profile=pump.rear_profile()
        self.assertFalse(paths.contains_point(profile,60,0))
        self.assertTrue(paths.contains_point(profile,60,1))
        notch=next(s for s in paths.segments(profile) if s['type']=='arc' and abs(s['radius']-3.5)<1e-6)
        self.assertFalse(notch['clockwise'])

    def test_rib_outer_edge_has_59_degree_slope(self):
        profile=pump.rib_profile()
        seg=list(paths.segments(profile))[1]
        du=abs(seg['end'][0]-seg['start'][0]) # u=-Z
        dv=abs(seg['end'][1]-seg['start'][1]) # v=Y
        self.assertAlmostEqual(math.degrees(math.atan2(du,dv)),59)

    def test_structure_has_eight_ten_and_six_mm_levels(self):
        features={f['id']:f for f in pump.structural_features()}
        self.assertEqual(features['P_BASE']['depth'],8)
        self.assertEqual(features['P_EAR1']['depth'],10)
        self.assertEqual(features['P_RIB']['depth'],6)
        self.assertEqual(features['P_REAR']['depth'],16)
        self.assertEqual(features['P_FRONT']['start_offset'],16)
        self.assertEqual(features['P_FRONT']['depth'],25)
        self.assertEqual(features['P_FRONT']['junction'],'butt')

    def test_instruction_covers_twelve_holes_and_never_invents_32_counterbore(self):
        norm=schema.validate_instruction(pump.diagnostic_instruction())
        plan=compiler.compile_plan(norm)
        self.assertEqual(plan['expected_dims_mm'],[140,100,41])
        self.assertEqual(len(plan['expected_holes']),12)
        holes=[f for f in norm['features'] if f['op']=='hole']
        self.assertTrue(all(not f['through'] and f['depth'] is not None for f in holes))
        self.assertEqual(next(f['depth'] for f in holes if f['id']=='P_CAVITY1'),25)
        self.assertEqual(next(f['depth'] for f in holes if f['id']=='P_M6'),19)
        self.assertFalse(any(f.get('diameter')==32 for f in norm['features']))
        self.assertEqual(norm['requirements_id'],'pump_body_drawing2')
        self.assertTrue(norm['review_reasons'])

    def test_saved_instruction_matches_shared_definition(self):
        actual=json.loads((ROOT/'竞赛图纸/泵体指令v2约束重建.json').read_text(encoding='utf-8'))
        self.assertEqual(actual,pump.diagnostic_instruction())

    def test_side_hole_uses_precise_model_coordinates_not_a_picked_screen_position(self):
        with patch.object(api,'read_part_box_m',return_value=((.006,.072,.06),(.008,-.036,-.03,.014,.036,.03))), \
             patch.object(api,'cut_circles_on_ref',return_value='made') as cut:
            self.assertEqual(api.cut_right_hole_at('m',[8,-26,20],9,6),'made')
        args=cut.call_args.args
        self.assertEqual(args[1]['point'],(8,-26,20))
        self.assertEqual(args[2],[[-26,20]])
        self.assertEqual(args[3:],(9,6))

    def test_planar_face_selection_checks_normal_and_trimmed_distance(self):
        wrong=SimpleNamespace(Normal=(1,0,0),GetClosestPointOn=lambda *p:p,
                              Select4=Mock(return_value=True))
        correct=SimpleNamespace(Normal=(0,0,1),GetClosestPointOn=lambda *p:p,
                                Select4=Mock(return_value=True))
        part=SimpleNamespace(GetBodies2=lambda *a:[SimpleNamespace(GetFaces=lambda:[wrong,correct])])
        with patch.object(api,'cast',side_effect=lambda o,_:o),patch.object(api,'clear_selection'):
            self.assertTrue(api._select_planar_face_geometrically(part,[[40,0,41]],(0,0,1)))
        wrong.Select4.assert_not_called()
        correct.Select4.assert_called_once_with(False,None)

    def test_point_inside_face_box_but_in_trimmed_hole_is_rejected(self):
        face=SimpleNamespace(Normal=(0,0,1),GetClosestPointOn=lambda *p:(p[0]+.003,p[1],p[2]),
                             Select4=Mock(return_value=True))
        part=SimpleNamespace(GetBodies2=lambda *a:[SimpleNamespace(GetFaces=lambda:[face])])
        with patch.object(api,'cast',side_effect=lambda o,_:o),patch.object(api,'clear_selection'):
            self.assertFalse(api._select_planar_face_geometrically(part,[[40,0,41]],(0,0,1)))
        face.Select4.assert_not_called()

    def test_reverse_cut_retry_reselects_sketch_and_preserves_depth(self):
        made=object()
        sk=SimpleNamespace(AddToDB=False,InsertSketch=Mock(),CreateCircleByRadius=Mock())
        sketch=SimpleNamespace(ModelToSketchXform=(1,0,0,0,1,0,0,0,1,0,0,0),GetSketchSegments=lambda:[])
        fm=SimpleNamespace(FeatureCut3=Mock(side_effect=[None,made]))
        model=SimpleNamespace(SketchManager=sk,FeatureManager=fm,GetActiveSketch2=lambda:sketch)
        info={'kind':'bottom','point':(0,0,0),'normal':(0,0,-1),'target':'base'}
        with patch.object(api,'cast',side_effect=lambda o,_:o),patch.object(api,'clear_selection'), \
             patch.object(api,'_select_planar_face_geometrically',return_value=True), \
             patch.object(api,'last_sketch_name',return_value='original'), \
             patch.object(api,'_select_sketch',return_value=True) as select:
            self.assertIs(api.cut_circles_on_ref(model,info,[[5,5]],4,6),made)
        self.assertEqual(select.call_count,2)
        self.assertEqual([c.args[2] for c in fm.FeatureCut3.call_args_list],[False,True])
        self.assertEqual([c.args[5] for c in fm.FeatureCut3.call_args_list],[.006,.006])
        self.assertFalse(sk.AddToDB)


if __name__=='__main__':
    unittest.main(verbosity=2)
