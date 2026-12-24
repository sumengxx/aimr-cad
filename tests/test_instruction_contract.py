"""Generation schema / domain validator compatibility; no provider or CAD calls."""
import ast
import copy
import json
import sys
import unittest
from pathlib import Path

import jsonschema

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from ai.instruction_schema import FEATURE_OPS, V2_INSTRUCTION_SCHEMA
from core import compiler, drawing_requirements as dr, schema
from core.llm_client import SYSTEM_PROMPT_V2


def recipe():
    return dict(version='2.0', unit='mm', name='contract', features=[
        dict(id='BASE', op='extrude', profile=dict(type='rect', x=0, y=0, w=60, h=60), depth=60)])


class InstructionContractTests(unittest.TestCase):
    def setUp(self):
        self.validator = jsonschema.Draft7Validator(V2_INSTRUCTION_SCHEMA)

    def test_schema_is_valid_and_operations_match_domain_dispatch_and_prompt(self):
        self.validator.check_schema(V2_INSTRUCTION_SCHEMA)
        tree = ast.parse((ROOT / 'src/core/builder.py').read_text(encoding='utf-8-sig'))
        declared = {n.comparators[0].value for n in ast.walk(tree)
                    if isinstance(n, ast.Compare) and isinstance(n.left, ast.Name) and n.left.id == 'op'
                    and len(n.ops) == 1 and isinstance(n.ops[0], ast.Eq)
                    and isinstance(n.comparators[0], ast.Constant)}
        self.assertEqual(set(FEATURE_OPS), schema.V2_OPS)
        self.assertEqual(set(FEATURE_OPS), declared)
        self.assertIn('|'.join(FEATURE_OPS), SYSTEM_PROMPT_V2)
        self.assertNotIn('__FEATURE_OPS__', SYSTEM_PROMPT_V2)

    def test_existing_revolve_and_sweep_recipes_preserve_geometry_and_proof_links(self):
        for file in ['reconstruction_revolve_cut_benchmarks_v1.json', 'reconstruction_sweep_benchmarks.json']:
            batch = json.loads((ROOT / 'examples' / file).read_text(encoding='utf-8'))
            for item in batch['items']:
                with self.subTest(item=item['id']):
                    raw = copy.deepcopy(item['instruction'])
                    raw['requirements_id'] = 'file:' + item['requirements_file']
                    self.validator.validate(raw)
                    norm = schema.validate_instruction(raw)
                    plan = compiler.compile_plan(norm)
                    for feature in raw['features']:
                        if feature['op'] in ('cut_sweep', 'cut_revolve'):
                            key = 'expected_sweep_checks' if feature['op'] == 'cut_sweep' else 'expected_revolve_cut_checks'
                            self.assertEqual(plan[key][feature['id']], feature['verification_checks'])

    def test_sweep_path_has_xyz_three_point_arc_contract(self):
        raw = recipe()
        raw['features'].append(dict(id='FLOW', op='cut_sweep',
            profile=dict(type='circle', cx=20, cy=20, r=3), verification_checks=['SECTION'],
            path=dict(start=[20, 20, 0], segments=[dict(type='line', to=[20, 20, 20])])))
        self.validator.validate(raw)
        schema.validate_instruction(raw)
        for change in [dict(start=[20, 20]), dict(segments=[dict(type='arc', to=[20, 20, 30])])]:
            bad = copy.deepcopy(raw)
            bad['features'][1]['path'].update(change)
            with self.subTest(change=change), self.assertRaises(jsonschema.ValidationError):
                self.validator.validate(bad)

    def test_curve_operations_require_explicit_nonempty_unique_checks(self):
        for op in ('cut_sweep', 'cut_revolve'):
            for checks in (None, [], ['SECTION', 'SECTION']):
                raw = recipe()
                feature = dict(id='CURVE', op=op, profile=dict(type='circle', cx=20, cy=20, r=3),
                               path=dict(start=[20, 20, 0], segments=[dict(type='line', to=[20, 20, 20])]))
                if checks is not None:
                    feature['verification_checks'] = checks
                raw['features'].append(feature)
                with self.subTest(op=op, checks=checks), self.assertRaises(jsonschema.ValidationError):
                    self.validator.validate(raw)

    def test_registered_and_existing_external_requirements_can_be_generated(self):
        for ref in [None, *dr.CATALOGS, 'file:requirements/reconstruction/washer13.json']:
            raw = recipe()
            raw['requirements_id'] = ref
            with self.subTest(ref=ref):
                self.validator.validate(raw)
                self.assertEqual(schema.validate_instruction(raw)['requirements_id'], ref)

    def test_external_reference_syntax_is_not_filesystem_authorization(self):
        raw = recipe()
        raw['requirements_id'] = 'file:requirements/nonexistent_contract_test.json'
        self.validator.validate(raw)
        with self.assertRaises(schema.SchemaError):
            schema.validate_instruction(raw)
        for ref in ['file:../escape.json', 'file:/escape.json', 'file:C:/escape.json', 'unregistered']:
            raw['requirements_id'] = ref
            with self.subTest(ref=ref), self.assertRaises(jsonschema.ValidationError):
                self.validator.validate(raw)
            with self.subTest(ref=ref), self.assertRaises(schema.SchemaError):
                schema.validate_instruction(raw)

    def test_unsupported_operations_are_rejected_at_both_boundaries(self):
        for op in ('loft', 'shell', 'rib', 'mirror'):
            raw = recipe()
            raw['features'][0]['op'] = op
            with self.subTest(op=op), self.assertRaises(jsonschema.ValidationError):
                self.validator.validate(raw)
            with self.subTest(op=op), self.assertRaises(schema.SchemaError):
                schema.validate_instruction(raw)


if __name__ == '__main__':
    unittest.main()
