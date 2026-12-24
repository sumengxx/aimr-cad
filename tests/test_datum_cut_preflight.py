"""Wrong-side cuts must fail before CAD; conservative overlap is never acceptance."""
from pathlib import Path
import json
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from core import builder, compiler, reconstruction, schema


def recipe(plane='right', start=0, reverse=False, through=False):
    return dict(version='2.0', unit='mm', name='cut-direction-contract', features=[
        dict(id='BODY', op='extrude', plane='front', depth=40,
             profile=dict(type='rect', x=0, y=0, w=40, h=30)),
        dict(id='CUT', op='cut', plane=plane, from_plane=True, start_offset=start,
             reverse=reverse, through=through, depth=5,
             profile=dict(type='circle', cx=10, cy=10, r=3))])


def compile_recipe(data):
    return compiler.compile_plan(schema.validate_instruction(data))


class DatumCutPreflightTests(unittest.TestCase):
    def test_wrong_side_cut_at_body_boundary_is_rejected_on_each_axis(self):
        for plane in ('front', 'right', 'top'):
            for through in (False, True):
                with self.subTest(plane=plane, through=through):
                    errors = compiler.plan_errors(compile_recipe(recipe(plane, through=through)))
                    self.assertEqual([e['code'] for e in errors], ['DATUM_CUT_NO_INTERSECTION'])

    def test_inward_cut_and_cut_from_far_side_remain_eligible(self):
        for plane, far_side in [('front', 40), ('right', 40), ('top', 30)]:
            for start, reverse in [(0, True), (far_side, False), (10, False)]:
                with self.subTest(plane=plane, start=start, reverse=reverse):
                    p = compile_recipe(recipe(plane, start, reverse))
                    self.assertFalse(compiler.plan_errors(p))
                    self.assertEqual(p['datum_cut_envelopes'][0]['status'], 'not_proven_disjoint')

    def test_disjoint_transverse_profile_is_rejected(self):
        data = recipe(start=40); data['features'][1]['profile']['cx'] = 80
        self.assertEqual(compiler.plan_errors(compile_recipe(data))[0]['code'], 'DATUM_CUT_NO_INTERSECTION')

    def test_negative_world_start_and_reverse_are_not_inferred_from_sign(self):
        data = recipe('front', -20, True)
        data['features'][0]['start_offset'] = -20
        self.assertFalse(compiler.plan_errors(compile_recipe(data)))
        data['features'][1]['reverse'] = False
        self.assertEqual(compiler.plan_errors(compile_recipe(data))[0]['code'], 'DATUM_CUT_NO_INTERSECTION')

    def test_old_fcv_slot_direction_fails_but_explicit_reverse_closes_envelope(self):
        data = recipe(); data['features'][0] = dict(id='BODY', op='revolve', plane='front',
            profile=dict(type='polygon', points=[[0,0],[0,37],[34,37],[38,41.5],[40,41.5],[40,16],[43,16],[43,0]]),
            axis='x', angle=360, merge=False)
        data['features'][1].update(depth=34, profile=dict(type='rect', x=-37, y=-3, w=74, h=6))
        self.assertEqual(compiler.plan_errors(compile_recipe(data))[0]['code'], 'DATUM_CUT_NO_INTERSECTION')
        data['features'][1]['reverse'] = True
        self.assertFalse(compiler.plan_errors(compile_recipe(data)))

    def test_unmodeled_growth_never_causes_a_false_rejection(self):
        for change in [dict(reverse=True), dict(draft_angle=2), dict(tilt_angle=20, tilt_axis='x')]:
            data = recipe(); data['features'][0].update(change)
            self.assertFalse(compiler.plan_errors(compile_recipe(data)))
            self.assertEqual(compile_recipe(data)['datum_cut_envelopes'][0]['status'], 'not_evaluated')

    def test_pattern_growth_is_not_approximated_by_the_seed_box(self):
        ordered = schema.validate_instruction(recipe())['features']
        ordered.insert(1, dict(id='PATTERN', op='pattern'))
        issues = []; checks = compiler.datum_cut_envelopes(ordered, issues)
        self.assertFalse(issues); self.assertEqual(checks[0]['status'], 'not_evaluated')

    def test_builder_rejects_before_opening_a_session_or_new_document(self):
        with patch.object(builder, 'SWSession') as session, patch.object(builder, 'SessionLog'):
            with self.assertRaises(builder.BuildError) as error:
                builder.build(recipe())
            session.assert_not_called()
        self.assertIn('DATUM_CUT_NO_INTERSECTION', str(error.exception))

    def test_reconstruction_gate_blocks_invalid_selected_plan_before_native(self):
        batch = dict(items=[dict(id='BAD', compiler_preflight=dict(ready=False, issues=[]))])
        with self.assertRaisesRegex(ValueError, 'FEATURE_PLAN_INVALID: BAD'):
            reconstruction.require_task_closure(batch)

    def test_batch_preflight_reports_plan_failure_instead_of_ready(self):
        path = ROOT / 'examples/reconstruction_transfer.json'
        data = json.loads(path.read_text(encoding='utf-8'))
        data['items'] = data['items'][:1]
        data['items'][0]['instruction'] = recipe()
        read = reconstruction.w.read
        with patch.object(reconstruction.w, 'read', side_effect=lambda p: data if Path(p) == path else read(p)):
            batch = reconstruction.load_batch(str(path))
        item = batch['items'][0]
        self.assertFalse(item['compiler_preflight']['ready'])
        self.assertIn('FEATURE_PLAN_INVALID', item['unresolved_critical_checks'])
        with self.assertRaisesRegex(ValueError, 'FEATURE_PLAN_INVALID'):
            reconstruction.require_task_closure(batch)


if __name__ == '__main__':
    unittest.main()
