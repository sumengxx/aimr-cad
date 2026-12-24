from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from parts import pump_core as c
from core.schema import validate_instruction


class CoreLayoutTests(unittest.TestCase):
    def test_overall_dimensions_determine_spacer_and_shaft_positions(self):
        d=c.layout();self.assertEqual(d['gasket_thickness'],1);self.assertEqual(d['cover_bottom'],42)
        self.assertEqual(d['driver_tail'],-34);self.assertEqual(d['driver_large_end'],53)
        self.assertEqual(62-d['driver_tail'],96);self.assertEqual(d['gear_center'],32)

    def test_shaft_and_gear_radial_hole_planes_coincide(self):
        d=c.layout();self.assertEqual(d['driver_large_end']-21,d['gear_bottom']+10)
        self.assertEqual(d['gear_top'],d['cover_bottom'])

    def test_rear_face_distance_is_flipped_to_positive_shaft_position(self):
        mate=next(m for m in c.mates() if m['id']=='driver_axial_53')
        self.assertEqual(mate['distance'],53);self.assertTrue(mate['flip'])

    def test_orientation_mates_do_not_reapply_axial_or_second_hole_position(self):
        mates={m['id']:m for m in c.mates()}
        for name in ('cover_side_orientation','gasket_side_orientation','driver_gear_pin_direction'):
            self.assertEqual(mates[name]['kind'],'parallel')
        self.assertNotIn('driver_gear_pin_axis',mates)

    def test_eight_component_rotations_are_proper_and_source_axes_match(self):
        poses=c.poses();self.assertEqual(set(poses),{1,2,3,4,5,6,7,10})
        for p in poses.values():
            r=p['rotation'];det=r[0]*(r[4]*r[8]-r[5]*r[7])-r[1]*(r[3]*r[8]-r[5]*r[6])+r[2]*(r[3]*r[7]-r[4]*r[6])
            self.assertEqual(det,1)
        self.assertEqual(poses[1]['rotation'][8],-1);self.assertEqual(poses[5]['rotation'][2],1)

    def test_gasket_uses_existing_schema_and_keeps_inferred_shape_review(self):
        p=validate_instruction(c.gasket_instruction());self.assertEqual(p['features'][0]['depth'],1)
        self.assertTrue(p['review_reasons'])

    def test_real_mates_cover_all_floating_components(self):
        ms=c.mates();parts={m[k]['part'] for m in ms for k in ('a','b')}
        self.assertEqual(parts,set(c.poses()));self.assertEqual(len({m['id'] for m in ms}),len(ms))
        self.assertEqual(len(ms),17)


if __name__=='__main__':unittest.main()
