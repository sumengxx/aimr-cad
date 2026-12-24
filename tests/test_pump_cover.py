import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from parts import pump_cover as p
from core import profile_geometry as paths,compiler
from core.schema import validate_instruction


class CoverBaseTests(unittest.TestCase):
    def test_dimensioned_outline_has_correct_extrema_and_exact_radii(self):
        profile=paths.normalize_path(p.base_profile())
        for actual,expected in zip(paths.path_bounds(profile),(-49,-30,49,30)):
            self.assertAlmostEqual(actual,expected,places=8)
        self.assertEqual(sorted(round(s['radius'],8) for s in paths.segments(profile) if s['type']=='arc'),[2,2,2,2,38,38])

    def test_independent_boundary_integral_matches_green_area(self):
        area=abs(paths.signed_area(p.base_profile()))
        volume=area*8+math.pi*(15**2*2-7**2*10)
        self.assertAlmostEqual(volume,p.expected_volume(),places=7)

    def test_plan_has_four_true_holes_and_stays_partial(self):
        norm=validate_instruction(p.instruction());plan=compiler.compile_plan(norm)
        self.assertEqual(len(plan['expected_holes']),4)
        self.assertEqual(plan['expected_dims_mm'],[98,65,10])
        self.assertTrue(norm['review_reasons'])

    def observation(self):
        cylinders=[dict(radius_mm=r,axis=[0,0,1],origin_mm=[x,y,0])
                   for r in (3.5,7.5) for x in (-34,34) for y in (-25,25)]
        return dict(bodies=1,dims_mm=[98,65,10],volume_mm3=p.expected_volume(),sections=dict(status='passed'),
                    surfaces=dict(complete=True,cylinders=cylinders))

    def test_wrong_hole_position_is_rejected_even_with_same_volume(self):
        actual=self.observation();actual['surfaces']['cylinders'][0]['origin_mm'][0]+=2
        self.assertIn('INSTALLATION_CYLINDER',p.review_geometry(actual)['errors'])

    def test_base_geometry_cannot_count_as_complete_pump_cover(self):
        review=p.review_geometry(self.observation())
        self.assertEqual(review['geometry_status'],'passed')
        self.assertEqual(review['requirements_status'],'needs_review')

    def test_blind_hole_does_not_pass_through_hole_sections(self):
        from core.section_checks import evaluate_group
        group=p.section_requirements()
        def blind(o,d):
            spec=next(s for s in group['probes'] if s['origin_mm']==o)
            return dict(material_intervals_mm=spec['expected_material_mm'] or [[2,3]])
        self.assertEqual(evaluate_group(group,blind)['status'],'failed')


if __name__=='__main__':unittest.main()
