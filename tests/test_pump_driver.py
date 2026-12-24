import copy
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from parts import pump_driver
from core import api_functions as api,compiler
from core.schema import validate_instruction,SchemaError


class DriverTests(unittest.TestCase):
    def test_plan_retains_explicit_datum_cuts_and_review_limit(self):
        norm=validate_instruction(pump_driver.instruction())
        cuts=[f for f in norm['features'] if f['op']=='cut']
        self.assertTrue(all(f['from_plane'] for f in cuts))
        self.assertEqual([f['start_offset'] for f in cuts],[8,6])
        self.assertEqual([f['depth'] for f in cuts],[10,2.5])
        self.assertTrue(norm['review_reasons'])

    def test_key_round_ends_compile_in_world_yz_not_native_sketch_uv(self):
        plan=compiler.compile_plan(validate_instruction(pump_driver.instruction()))
        curves=plan['expected_curves']
        self.assertEqual(sorted(tuple(c['center_mm']) for c in curves),[(6,0,68),(6,0,82)])

    def test_datum_mode_rejects_face_reference_or_unsupported_plane(self):
        for extra in [dict(on='MAIN.right'),dict(plane='top'),dict(from_plane='yes')]:
            instr=pump_driver.instruction();instr['features'][2].update(extra)
            with self.assertRaises(SchemaError):validate_instruction(instr)

    def test_negative_datum_start_preserved_but_legacy_negative_cut_rejected(self):
        instr=pump_driver.instruction();instr['features'][2]['start_offset']=-2
        self.assertEqual(validate_instruction(instr)['features'][2]['start_offset'],-2)
        del instr['features'][2]['from_plane']
        with self.assertRaises(SchemaError):validate_instruction(instr)

    def test_offset_and_direction_do_not_depend_on_native_sketch_normal(self):
        for normal in (1,-1):
            model=MagicMock();sk=MagicMock();fm=MagicMock();model.SketchManager=sk;model.FeatureManager=fm
            with patch.object(api,'cast',side_effect=lambda obj,typ:obj),patch.object(api,'select_plane'), \
                 patch.object(api,'_sketch_xform',return_value=(0,)*16), \
                 patch.object(api.refmod,'sketch_normal',return_value=(normal,0,0)), \
                 patch.object(api,'_draw_profile_mapped'):
                api.cut_profile_from_plane(model,'right',dict(type='circle',cx=0,cy=21,r=2),10,8)
            args=fm.FeatureCut3.call_args.args
            self.assertEqual(args[2],normal<0)
            self.assertEqual(args[-3:],(3,.008,normal<0))
            self.assertEqual(args[5],.01)

    def test_key_and_hole_depths_are_checked_by_independent_material_intervals(self):
        from core.section_checks import evaluate_group
        group=pump_driver.section_requirements()
        def wrong_depth(o,d):
            item=next(p for p in group['probes'] if p['origin_mm']==o)
            intervals=copy.deepcopy(item['expected_material_mm'])
            if item['id']=='key_floor':intervals[0][1]=14.5
            return dict(material_intervals_mm=intervals)
        self.assertEqual(evaluate_group(group,wrong_depth)['status'],'failed')

    def test_independent_volume_accounts_for_curved_entry_and_chamfers(self):
        expected=pump_driver.expected_volume()
        blank=math.pi*(8**2*62+6**2*25)
        self.assertLess(expected,blank-300)
        self.assertGreater(expected,blank-500)

    def test_nominal_candidate_cannot_be_promoted_to_complete_part(self):
        actual=dict(bodies=1,dims_mm=[16,16,87],volume_mm3=pump_driver.expected_volume(),
                    sections=dict(status='passed'),surfaces=dict(complete=True,conical=2,cylinders=[
                        dict(radius_mm=r,axis=[0,0,1] if a==2 else [1,0,0],origin_mm=[0,0,z])
                        for r,a,z in [(8,2,0),(6,2,0),(2,0,21),(2,0,68),(2,0,82)]]))
        result=pump_driver.review_geometry(actual)
        self.assertEqual(result['geometry_status'],'passed')
        self.assertEqual(result['requirements_status'],'needs_review')
        self.assertTrue(result['unresolved'])
        actual['volume_mm3']+=1
        self.assertIn('INDEPENDENT_VOLUME',pump_driver.review_geometry(actual)['errors'])


if __name__=='__main__':unittest.main()
