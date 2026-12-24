import math
import unittest
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from core import teaching_six_bar as teaching
from core.motion_geometry_plan import six_bar_pose


class TeachingSixBarTests(unittest.TestCase):
    def test_interval_extremes_and_rejection(self):
        self.assertEqual(teaching.interval_difference([10, 12], [7, 9]), [1, 5])
        self.assertLess(teaching.interval_difference([6, 7], [8, 9])[0], 0)
        with self.assertRaises(ValueError):
            teaching.interval_difference([12, 10], [7, 9])
        result = teaching.fits()
        self.assertEqual(result['status'], 'passed_design_interval_checks')
        self.assertAlmostEqual(result['checks'][-1]['range'][0], .75)

    def test_attachments_preserve_the_link_motion(self):
        import json
        from pathlib import Path
        p = json.loads((Path(__file__).resolve().parents[1]/'examples/six_bar_press.json').read_text())['parameters']
        for t in [0., .5, 1., 1.5, 2.]:
            row = teaching.pose(t, p); baseline = six_bar_pose(t, p)
            self.assertEqual(len(row['transforms']), 22)
            for name in baseline['transforms']:
                self.assertEqual(row['transforms'][name], baseline['transforms'][name])
            for name, spec in teaching.attachments().items():
                child = row['transforms'][name]; parent = row['transforms'][spec['parent']]
                self.assertAlmostEqual(math.hypot(child['x_m']-parent['x_m'], child['y_m']-parent['y_m']), spec['x_mm']/1000)
                self.assertEqual(child['z_m'], spec['z_mm']/1000)
            for point in row['point_probes']:
                self.assertEqual(len(point['expected_xyz_m']), 3)
                self.assertEqual(point['expected_xyz_m'][2], row['transforms'][point['component']]['z_m'])
        altered = dict(p, a_m=.250)
        with self.assertRaises(ValueError):
            teaching.pose(0, altered)

    def test_thread_pairs_are_exact_and_volume_bounded(self):
        rules = teaching.collision_rules(); required = [r for r in rules if r['required']]
        self.assertEqual(len(required), 7)
        self.assertEqual(len({r['components'][0] for r in required}), 7)
        for rule in required:
            self.assertLess(rule['max_mm3']-rule['min_mm3'], .041)


if __name__ == '__main__':
    unittest.main()
