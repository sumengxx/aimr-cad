"""Source/unit/ambiguity gates and reconstruction integration, offline only."""
import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from core import reconstruction as r, task_requirements as tr


def contract():
    path = Path(__file__).relative_to(ROOT).as_posix()
    return dict(version=1, id='synthetic_linear_fixture', task='drawing_reconstruction', scope='linear_lengths',
        unit='mm', unit_evidence=dict(source=path, evidence='Synthetic test fixture: declared mm, not a drawing claim.'),
        sources=[dict(path=path, sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())],
        dimensions=[dict(id='A', status='known', value=10, source=path, evidence='Fixture A=10'),
                    dict(id='B', status='derived', source=path, evidence='Fixture sum constraint')],
        equations=[dict(id='SUM', coefficients=dict(A=1, B=1), constant=30, source=path, evidence='Fixture A+B=30')])


def from_audit(audit):
    """Controlled migration fixture, not independent discovery of drawing units."""
    c = contract()
    source = c['sources'][0]['path']
    c['sources'].extend(audit['sources'])
    c['dimensions'] = [dict(id=row['id'], status='known' if row['kind'] == 'given' else 'derived',
        source=source, evidence='Controlled migration of existing mm audit',
        **({'value': row['value_mm']} if row['kind'] == 'given' else {})) for row in audit['dimensions']]
    c['equations'] = [dict(id=row['id'], coefficients=row['coefficients'], constant=row['constant_mm'],
        source=source, evidence='Controlled migration of audit equation') for row in audit['equations']]
    return c


class TaskRequirementsTests(unittest.TestCase):
    def test_unique_derivation_uses_existing_solver_and_retains_proof(self):
        result = tr.assess(contract())
        self.assertTrue(result['ready'])
        row = result['solver']['dimensions']['B']
        self.assertEqual(row['exact_mm'], '20')
        self.assertIn('equation:SUM', row['proof'])
        self.assertFalse(result['geometry_verified'])
        self.assertFalse(result['engineering_accepted'])

    def test_unit_unknown_retains_raw_values_and_never_converts(self):
        c = contract()
        c.update(unit=None, unit_evidence=None)
        original = copy.deepcopy(c)
        result = tr.assess(c)
        self.assertFalse(result['ready'])
        self.assertIn('UNIT_UNCONFIRMED', result['issues'])
        self.assertIsNone(result['solver'])
        self.assertEqual(c, original)

    def test_known_metric_and_inch_units_convert_exactly_after_linear_solve(self):
        for unit, value, expected in [('cm', .1, '1'), ('m', .01, '10'), ('in', 1, '127/5')]:
            c = contract()
            c['unit'] = unit
            c['dimensions'][0]['value'] = value
            with self.subTest(unit=unit):
                result = tr.assess(c)
                self.assertTrue(result['ready'])
                self.assertEqual(result['solver']['dimensions']['A']['exact_mm'], expected)

    def test_missing_or_conflicting_constraints_do_not_pass(self):
        c = contract()
        c['equations'] = []
        self.assertIn('UNDERCONSTRAINED', tr.assess(c)['issues'])
        c = contract()
        c['equations'].append(dict(c['equations'][0], id='CONFLICT', coefficients=dict(A=1), constant=99))
        self.assertIn('INCONSISTENT', tr.assess(c)['issues'])

    def test_explicit_ambiguity_is_not_silently_selected_by_a_linear_equation(self):
        c = contract()
        c['dimensions'][1].update(status='ambiguous', alternatives=[20, 40])
        result = tr.assess(c)
        self.assertEqual(result['solver']['dimensions']['B']['value_mm'], 20)
        self.assertFalse(result['ready'])
        self.assertIn('AMBIGUOUS_DIMENSIONS', result['issues'])

    def test_design_choices_require_rationale_and_cannot_enter_reconstruction(self):
        c = contract()
        c['dimensions'][0].update(status='design_choice', rationale='Controlled design parameter')
        with self.assertRaisesRegex(ValueError, 'CANNOT_USE_DESIGN_CHOICES'):
            tr.assess(c)
        c['task'] = 'case_design'
        self.assertTrue(tr.assess(c)['ready'])
        c['dimensions'][0]['rationale'] = ''
        with self.assertRaisesRegex(ValueError, 'RATIONALE_REQUIRED'):
            tr.assess(c)

    def test_unknown_defaults_and_nonlinear_expressions_are_rejected(self):
        c = contract()
        c['dimensions'][1]['value'] = 20
        with self.assertRaisesRegex(ValueError, 'DIMENSION_STATUS_REQUIRED'):
            tr.assess(c)
        c = contract()
        c['equations'][0]['expression'] = 'A*B'
        with self.assertRaisesRegex(ValueError, 'LINEAR_EQUALITIES_ONLY'):
            tr.assess(c)
        c = contract()
        c['equations'][0]['coefficients']['B'] = float('nan')
        with self.assertRaisesRegex(ValueError, 'FINITE_TASK_NUMBER'):
            tr.assess(c)

    def test_missing_unit_evidence_changed_source_and_duplicate_source_reject(self):
        c = contract()
        c['unit_evidence'] = None
        with self.assertRaisesRegex(ValueError, 'UNIT_EVIDENCE_REQUIRED'):
            tr.assess(c)
        c = contract()
        c['sources'][0]['sha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'TASK_SOURCE_CHANGED'):
            tr.assess(c)
        c = contract()
        c['sources'].append(copy.deepcopy(c['sources'][0]))
        with self.assertRaisesRegex(ValueError, 'BOUNDARY_OR_DUPLICATE'):
            tr.assess(c)

    def test_bound_drawing_requires_same_sources_coverage_and_mm_values(self):
        item = r.load_batch('examples/reconstruction_slider7_audited.json')['items'][0]
        c = from_audit(item['drawing_audit'])
        result = tr.assess(c)
        bind = lambda value: tr.bind_drawing(value, item['drawing_audit'], item['drawing_audit_preflight'])
        self.assertTrue(bind(result)['ready'])
        c['dimensions'][0]['value'] += 1
        self.assertFalse(bind(tr.assess(c))['ready'])
        missing = copy.deepcopy(result)
        missing['solver']['dimensions'].pop(next(iter(missing['solver']['dimensions'])))
        self.assertIn('TASK_AUDIT_DIMENSION_COVERAGE_MISMATCH', bind(missing)['issues'])
        missing = copy.deepcopy(result)
        missing['input_bindings'] = {}
        self.assertIn('TASK_AUDIT_SOURCE_MISMATCH', bind(missing)['issues'])

    def test_v3_batch_binds_sources_and_blocks_unknown_unit_before_execution(self):
        original_read = r.w.read
        batch = original_read('examples/reconstruction_slider7_audited.json')
        audit = original_read(batch['items'][0]['drawing_audit_file'])
        batch['schema_version'] = 3
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as temporary:
            path = Path(temporary) / 'contract.json'
            batch['items'][0]['task_requirements_file'] = path.relative_to(ROOT).as_posix()
            c = from_audit(audit)
            path.write_text(json.dumps(c), encoding='utf-8')
            with patch.object(r.w, 'read', side_effect=lambda p: copy.deepcopy(batch)
                              if str(p).endswith('reconstruction_slider7_audited.json') else original_read(p)):
                loaded = r.load_batch('examples/reconstruction_slider7_audited.json')
                self.assertEqual(loaded['items'][0]['preflight_status'], 'ready_for_native')
                self.assertIn(str(path), loaded['input_bindings'])
                c.update(unit=None, unit_evidence=None)
                path.write_text(json.dumps(c), encoding='utf-8')
                loaded = r.load_batch('examples/reconstruction_slider7_audited.json')
                item = loaded['items'][0]
                self.assertEqual(item['preflight_status'], 'blocked_requirements')
                self.assertIn('TASK_REQUIREMENTS_NOT_CLOSED', item['unresolved_critical_checks'])
                with self.assertRaisesRegex(ValueError, 'TASK_REQUIREMENTS_NOT_CLOSED'):
                    r.require_task_closure(loaded)

    def test_cli_rejects_unclosed_task_before_delivery_or_native_attachment(self):
        import runpy
        entry = runpy.run_path(str(ROOT / 'run_reconstruct.py'))
        batch = dict(items=[dict(id='UNKNOWN', task_requirements_preflight=dict(ready=False))], input_bindings={})
        with tempfile.TemporaryDirectory(dir=ROOT / 'output/reconstruction') as temporary:
            out = Path(temporary) / 'preflight'
            delivery = ROOT / 'deliverables/task_contract_must_not_be_created'
            with patch.object(r, 'load_batch', return_value=batch), patch.object(r, 'prepare_execution', return_value=batch), \
                    patch.object(sys, 'argv', ['run_reconstruct.py', 'fixture.json', '--output', str(out),
                                              '--native-pid', '123', '--delivery', str(delivery)]):
                with self.assertRaisesRegex(ValueError, 'TASK_REQUIREMENTS_NOT_CLOSED'):
                    entry['main']()
            self.assertFalse(delivery.exists())
            self.assertTrue((out / 'preflight.json').is_file())


if __name__ == '__main__':
    unittest.main()
