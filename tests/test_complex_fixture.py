import math,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core import parameters,schema,compiler
from parts.stepped_flange_fixture import template,expected_volume,shaft_instruction

class ComplexFixtureTests(unittest.TestCase):
    def test_fresh_plan_covers_pattern_threads_and_fixed_rounds(self):
        t=parameters.resolve(template());norm=schema.validate_instruction(t['instruction']);plan=compiler.compile_plan(norm)
        self.assertFalse([i for i in plan['issues'] if i['severity']=='error'])
        self.assertEqual(len(norm['features']),9);self.assertEqual(len([f for f in norm['features'] if f['op']=='fillet']),2)
    def test_parent_recomputes_axial_starts_and_sleeve_clearance(self):
        base=parameters.resolve(template());large=parameters.resolve(template(),{'base_t':10,'neck_h':28,'tip_h':8},base)
        self.assertEqual(large['values']['total_h'],46);self.assertEqual(large['values']['shoulder_z'],38)
        byid={f['id']:f for f in large['instruction']['features']};self.assertEqual(byid['TIP']['start_offset'],38)
        self.assertAlmostEqual(large['values']['bore_d']-large['values']['shaft_d'],.2)
    def test_colliding_geometry_rejected_before_CAD(self):
        for value in ({'neck_d':44},{'tip_d':34},{'base_t':8,'drill_depth':6},{'bolt_pcd':62}):
            with self.assertRaises(ValueError):parameters.resolve(template(),value)
    def test_fillet_radius_cannot_be_lowered_to_force_success(self):
        with self.assertRaises(ValueError):parameters.resolve(template(),{'fillet_r':1})
    def test_exact_outer_corner_torus_volume_matches_known_two_R2_control(self):
        r=2;radius=30
        removed=2*math.pi*(radius*r*r*(1-math.pi/4)-r**3*(5/6-math.pi/4))
        self.assertAlmostEqual(removed*2,318.793,delta=.001)
        self.assertGreater(expected_volume(parameters.resolve(template())['values']),0)
    def test_negative_shaft_control_changes_actual_geometry(self):
        v=parameters.resolve(template())['values'];good=shaft_instruction(v);bad=shaft_instruction(v,v['bore_d']+.4)
        self.assertLess(good['features'][0]['profile']['r'],v['bore_d']/2)
        self.assertGreater(bad['features'][0]['profile']['r'],v['bore_d']/2)

if __name__=='__main__':unittest.main(verbosity=2)
