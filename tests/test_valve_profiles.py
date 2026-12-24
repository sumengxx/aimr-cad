import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from parts import valve2
from core import api_functions as api, compiler, intent_ir, schema, profile_geometry as paths


class ValveInstructionTests(unittest.TestCase):
    def test_complete_envelope_and_execution_dependencies(self):
        norm = schema.validate_instruction(valve2.diagnostic_instruction())
        plan = compiler.compile_plan(norm)
        self.assertEqual(plan['expected_dims_mm'], [71, 72, 75])
        self.assertEqual(plan['order'][:5], ['F1','R1','R2','F_ROOT','F3'])
        self.assertFalse(any(i['severity']=='error' for i in plan['issues']))
        node = next(n for n in intent_ir.build_intent(norm, plan=plan)['features'] if n['id']=='F3')
        self.assertEqual(node['depends_on'], ['F_ROOT'])

    def test_root_has_exact_tangent_r2_and_preserves_port_and_flange_dimensions(self):
        p=valve2.port_root_profile()
        arcs=[s for s in paths.segments(p) if s['type']=='arc']
        self.assertEqual([round(s['radius'],6) for s in arcs], [2,14,2])
        self.assertEqual(paths.path_bounds(p), (12,-14,42,14))
        self.assertTrue(paths.contains_point(p,14,0))
        self.assertTrue(paths.contains_point(p,13,0))
        instr=valve2.diagnostic_instruction()
        flange=instr['features'][0]
        self.assertEqual((flange['start_offset'],flange['depth']), (8,6))
        self.assertTrue(any('Z±30' in r for r in instr['review_reasons']))

    def test_interfaces_have_correct_depth_and_symmetric_entry_faces(self):
        norm = schema.validate_instruction(valve2.diagnostic_instruction())
        by = {f['id']:f for f in norm['features']}
        for fid, face in [('V_TOP','top'), ('V_BOTTOM','bottom')]:
            self.assertEqual(by[fid]['on'], {'target':'F3','kind':face})
            self.assertEqual(by[fid]['depth'],16)
            self.assertEqual(by[fid]['diameter'],17.5)
            self.assertFalse(by[fid]['through'])
        self.assertEqual(by['B2']['depth'],48)
        self.assertEqual(by['B3']['depth'],14)
        self.assertTrue(norm['review_reasons'])

    def test_saved_instruction_matches_shared_definition(self):
        self.assertEqual(json.loads((ROOT/'竞赛图纸/阀体2指令v2约束重建.json').read_text(encoding='utf-8')),
                         valve2.diagnostic_instruction())

    def test_missing_self_and_forward_dependencies_are_rejected(self):
        for dep in ['UNKNOWN','F1','R2']:
            instr = valve2.diagnostic_instruction()
            instr['features'][0]['after']=[dep]
            with self.assertRaises(schema.SchemaError):
                schema.validate_instruction(instr)

    def test_negative_offset_only_enabled_for_supported_extrusions(self):
        for op in ['hole','cut']:
            instr=valve2.diagnostic_instruction()
            f=next(f for f in instr['features'] if f['op']==op)
            f.pop('on',None)
            f['start_offset']=-1
            with self.assertRaises(schema.SchemaError):
                schema.validate_instruction(instr)

    def test_negative_offset_maps_to_distance_and_flip_without_reversing_growth(self):
        fm=SimpleNamespace(FeatureExtrusion3=Mock(return_value='made'))
        model=SimpleNamespace(FeatureManager=fm)
        with patch.object(api,'sketch_profile_only'),patch.object(api,'cast',side_effect=lambda o,_:o):
            self.assertEqual(api.extrude_profile_at(model,'front',{},75,-37.5), 'made')
        args=fm.FeatureExtrusion3.call_args.args
        self.assertFalse(args[2])
        self.assertEqual(args[-3:],(3,.0375,True))
        self.assertEqual(args[5],.075)


if __name__=='__main__':
    unittest.main()
