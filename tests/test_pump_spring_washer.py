from pathlib import Path
import math
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from parts import pump_spring_washer as s
from core.schema import validate_instruction


class SpringWasherTests(unittest.TestCase):
    def test_open_slot_and_review_are_kept_in_recipe(self):
        p=validate_instruction(s.instruction())
        self.assertEqual([f['id'] for f in p['features']], ['OUTER','BORE','SPLIT'])
        self.assertTrue(p['review_reasons'])
        self.assertTrue(p['features'][2]['from_plane'])
        self.assertEqual(p['features'][2]['start_offset'],1.6)

    def test_volume_is_independently_below_closed_ring(self):
        # Midpoint quadrature of the removed strip cross-checks the closed-form integral.
        step=.8/10000
        removed=sum(math.sqrt(4.65**2-(-.4+(i+.5)*step)**2)-math.sqrt(3.05**2-(-.4+(i+.5)*step)**2) for i in range(10000))*step
        self.assertAlmostEqual(s.expected_geometry()['volume_mm3'],(math.pi*(4.65**2-3.05**2)-removed)*1.6, places=8)

    def test_slot_probe_rejects_a_closed_ring(self):
        slot=next(p for p in s.sections()['probes'] if p['id']=='split')
        self.assertEqual(slot['expected_material_mm'],[])
        self.assertEqual(slot['origin_mm'],[4,0,-1])

    def test_installed_stack_and_counts(self):
        poses=s.poses(); self.assertEqual(len(poses),18)
        self.assertEqual(len(s.mates()),37)
        self.assertEqual(len(set(m['id'] for m in s.mates())),37)
        for i in range(1,5):
            self.assertAlmostEqual(poses[f'9_{i}']['at'][2]+1.6, poses[f'8_{i}']['at'][2]+20)
        self.assertTrue(all(m[e]['part'] in poses for m in s.mates() for e in ('a','b')))
        self.assertEqual({s.part_id(k) for k in poses}, {1,2,3,4,5,6,7,8,9,10,12,13})

    def test_review_does_not_accept_nonfinite_or_closed_volume(self):
        e=s.expected_geometry(); a=dict(bodies=1,dims_mm=e['dims_mm'],volume_mm3=e['volume_mm3'],sections={'status':'passed'})
        self.assertEqual(s.review(a)['geometry_status'],'passed')
        a['volume_mm3']=math.pi*(4.65**2-3.05**2)*1.6
        self.assertIn('INDEPENDENT_VOLUME',s.review(a)['errors'])
        a['dims_mm']=[float('nan'),9.3,1.6]
        self.assertIn('NOMINAL_ENVELOPE',s.review(a)['errors'])


if __name__ == '__main__': unittest.main(verbosity=2)
