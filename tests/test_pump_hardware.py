from pathlib import Path
import math,sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from parts import pump_hardware as h
from core.schema import validate_instruction

class HardwareTests(unittest.TestCase):
    def test_nominal_instructions_use_existing_schema_and_keep_review(self):
        for n in (8,12):self.assertTrue(validate_instruction(h.instruction(n))['review_reasons'])
    def test_nut_uses_confirmed_eight_point_four_height(self):
        self.assertEqual(h.load_spec()['nut']['height_mm'],8.4)
    def test_hexagon_flats_and_area(self):
        p=h.hexagon(16)['points'];self.assertAlmostEqual(max(x for x,y in p)-min(x for x,y in p),16)
        area=abs(sum(p[i][0]*p[(i+1)%6][1]-p[(i+1)%6][0]*p[i][1] for i in range(6)))/2
        self.assertAlmostEqual(area,math.sqrt(3)/2*256)
    def test_four_bolts_and_fourteen_instances_not_twenty_three(self):
        p=h.poses();self.assertEqual(len(p),14);self.assertEqual(sum(k.startswith('8_') for k in p),4)
        self.assertNotIn('9',p);self.assertNotIn('14',p)
    def test_bolt_engagement_and_missing_washer_gap_remain_explicit(self):
        p=h.poses();self.assertAlmostEqual(p['8_1']['at'][2],33.6)
        self.assertAlmostEqual(41-p['8_1']['at'][2],7.4)
        self.assertEqual(h.load_spec()['washer_9_spacing_reference_mm'],1.6)
    def test_cover_washer_and_nut_are_axially_stacked(self):
        p=h.poses();self.assertEqual(p['13']['at'],[60,36,52]);self.assertEqual(p['12']['at'],[60,38,52])
        self.assertEqual(p['12']['rotation'][7],1)
    def test_mate_plan_has_twenty_nine_two_entity_constraints(self):
        ms=h.mates();self.assertEqual(len(ms),29);self.assertEqual(len({m['id'] for m in ms}),29)
        self.assertTrue(all(m[k]['part'] in h.poses() for m in ms for k in ('a','b')))

if __name__=='__main__':unittest.main(verbosity=2)
