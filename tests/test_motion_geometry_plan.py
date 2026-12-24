import json
import math
from pathlib import Path
import unittest
from core.motion_geometry_plan import six_bar_pose, shaper_pose, slider_pose, press_feed_pose, validate

ROOT = Path(__file__).resolve().parents[1]


class PoseTests(unittest.TestCase):
    def test_two_structures_close_without_native_result_arrays(self):
        for name, fn in [('six_bar_press.json', six_bar_pose), ('shaper_practice.json', shaper_pose),
                         ('slider_crank_practice.json',slider_pose),('press_feed_practice.json',press_feed_pose)]:
            document=json.loads((ROOT/'examples'/name).read_text());p=document.get('parameters',document)
            for i in range(41):
                pose = fn(p.get('duration_s',p.get('period_s'))*i/40, p)
                for row in pose['point_probes']:
                    t = pose['transforms'][row['component']];x, y, _ = row['local_m'];a = t['angle_rad']
                    actual = [t['x_m']+x*math.cos(a)-y*math.sin(a), t['y_m']+x*math.sin(a)+y*math.cos(a)]
                    self.assertLess(math.dist(actual, row['expected_xy_m']), 1e-12)

    def plan(self):
        p = json.loads((ROOT/'examples/six_bar_press.json').read_text())['parameters']
        return dict(period_s=2, critical_times_s=[0,1,2], components={k:'' for k in six_bar_pose(0,p)['transforms']},
                    poses=[six_bar_pose(t,p) for t in [0,.5,1,1.5,2]])

    def test_critical_and_cycle_endpoints_required(self):
        plan = self.plan();plan['poses'].pop(2)
        with self.assertRaisesRegex(ValueError,'CRITICAL_POSE_MISSING'):validate(plan)
        plan=self.plan();plan['poses'].pop()
        with self.assertRaisesRegex(ValueError,'ENDPOINTS_REQUIRED'):validate(plan)

    def test_missing_component_and_nonfinite_refused(self):
        plan=self.plan();del plan['poses'][1]['transforms']['rod']
        with self.assertRaisesRegex(ValueError,'ALL_COMPONENTS'):validate(plan)
        plan=self.plan();plan['poses'][1]['transforms']['rod']['x_m']=float('nan')
        with self.assertRaisesRegex(ValueError,'FINITE_POSE'):validate(plan)

    def test_valid_contract(self):
        self.assertEqual(len(validate(self.plan())['poses']),5)


if __name__=='__main__':unittest.main()
