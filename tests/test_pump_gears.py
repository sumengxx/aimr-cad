import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from parts import pump_gears as g
from core import section_checks


class GearTests(unittest.TestCase):
    def test_module_tooth_count_and_addendum_match_drawing(self):
        p=g.parameters();self.assertEqual(2*p['pitch'],3.5*11);self.assertEqual(2*p['tip'],45.5)
        self.assertAlmostEqual(p['base'],p['pitch']*math.cos(math.radians(20)),places=10)

    def test_pitch_thickness_is_half_circular_pitch(self):
        t=math.tan(math.radians(20));left=g.flank(t,-1);right=g.flank(t,1);p=g.parameters()
        angle=math.atan2(right[1],right[0])-math.atan2(left[1],left[0])
        self.assertAlmostEqual(angle*p['pitch'],math.pi*3.5/2,places=10)

    def test_involute_endpoints_have_base_and_tip_radii(self):
        p=g.parameters()
        for side in (-1,1):
            self.assertAlmostEqual(math.hypot(*g.flank(0,side)),p['base'],places=10)
            self.assertAlmostEqual(math.hypot(*g.flank(p['tmax'],side)),22.75,places=10)

    def test_missing_tooth_rejected_by_actual_material_intervals(self):
        group=g.section_requirements(6)
        def missing(o,d):
            p=next(p for p in group['probes'] if p['origin_mm']==o)
            return dict(material_intervals_mm=[] if p['id']=='tooth_7' else p['expected_material_mm'])
        self.assertEqual(section_checks.evaluate_group(group,missing)['status'],'failed')

    def test_cylinder_cannot_pass_as_an_eleven_tooth_gear(self):
        result=section_checks.evaluate_group(g.section_requirements(6),lambda o,d:dict(material_intervals_mm=[[5,25]]))
        self.assertEqual(result['status'],'failed')

    def test_reference_root_and_driver_position_stay_unresolved(self):
        self.assertTrue(g.recipe(6)['unresolved']);self.assertEqual(len(g.recipe(3)['unresolved']),2)
        with self.assertRaises(ValueError):g.recipe(4)

    def test_independent_area_positive_and_smaller_than_tip_disk(self):
        volume=g.expected_volume()
        self.assertGreater(volume,math.pi*(14.875**2-8**2)*20)
        self.assertLess(volume,math.pi*(22.75**2-8**2)*20)


if __name__=='__main__':unittest.main()
