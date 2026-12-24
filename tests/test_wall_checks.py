import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from core import artifacts, wall_checks as wall


class WallTests(unittest.TestCase):
    def plan(self, limit=None):
        return {'schema_version': 1, 'requirements_id': 'fixture', 'revision': '1', 'groups': [
            {'id': 'wall_x', 'axis': 'x', 'u_mm': [2], 'v_mm': [3],
             'minimum_mm': limit, 'limit_source': 'confirmed fixture requirement' if limit else None}]}

    def observer(self, intervals):
        def trace(origin, direction):
            axis = next(i for i, v in enumerate(direction) if v)
            pairs = [sorted((low-origin[axis])/direction[axis] for low in interval) for interval in intervals]
            return {'material_intervals_mm': sorted(pairs)}
        return trace

    def test_bidirectional_chords_are_measured_but_no_limit_stays_unverified(self):
        result = wall.sample(self.plan(), self.observer([[1, 5], [10, 18]]), [0, 0, 0, 20, 20, 20])
        self.assertEqual(result['status'], 'unverified')
        self.assertEqual(result['measurement_status'], 'complete')
        self.assertEqual([x['length_mm'] for x in result['samples'][0]['chords']], [4, 8])
        self.assertEqual(result['groups'][0]['minimum_observed_chord']['midpoint_mm'], [3, 2, 3])

    def test_confirmed_limit_detects_a_thin_segment_without_adding_separate_walls(self):
        plan = self.plan(5)
        result = wall.sample(plan, self.observer([[1, 5], [10, 18]]), [0, 0, 0, 20, 20, 20])
        self.assertEqual(result['status'], 'failed')
        plan['groups'][0]['minimum_mm'] = 4
        self.assertEqual(wall.sample(plan, self.observer([[1, 5], [10, 18]]), [0, 0, 0, 20, 20, 20])['status'], 'passed')

    def test_empty_rays_and_missing_measurements_never_pass_a_limit(self):
        empty = wall.sample(self.plan(1), self.observer([]), [0, 0, 0, 20, 20, 20])
        self.assertEqual(empty['status'], 'unverified')
        self.assertEqual(empty['groups'][0]['measurements'], {'empty': 1})
        for observation in ({}, {'material_intervals_mm': [[1, float('nan')]]},
                            {'material_intervals_mm': [[1, 5], [4, 8]]}):
            result = wall.sample(self.plan(1), lambda *_: observation, [0, 0, 0, 20, 20, 20])
            self.assertEqual(result['measurement_status'], 'partial')
            self.assertEqual(result['status'], 'unverified')

    def test_reverse_disagreement_and_api_failure_are_unknown(self):
        def asymmetric(origin, direction):
            return self.observer([[1, 5]] if direction[0] > 0 else [[1, 6]])(origin, direction)
        result = wall.sample(self.plan(1), asymmetric, [0, 0, 0, 20, 20, 20])
        self.assertIn('disagree', result['samples'][0]['error'])
        def failed(*_): raise RuntimeError('CAD ray unavailable')
        self.assertEqual(wall.sample(self.plan(1), failed, [0, 0, 0, 20, 20, 20])['status'], 'unverified')

    def test_grid_identity_limits_and_envelope_are_checked(self):
        cases = []
        for key, value in [('minimum_mm', -1), ('u_mm', [True]), ('v_mm', []), ('axis', 'q')]:
            plan = self.plan(); plan['groups'][0][key] = value; cases.append(plan)
        plan = self.plan(1); plan['groups'][0]['limit_source'] = None; cases.append(plan)
        plan = self.plan(); plan['groups'].append(copy.deepcopy(plan['groups'][0])); cases.append(plan)
        for plan in cases:
            with self.assertRaises(ValueError): wall.validate_plan(plan)
        with self.assertRaises(ValueError): wall.sample(self.plan(), self.observer([]), [0]*6)

    def test_transverse_coordinates_and_positive_reverse_axis_are_explicit(self):
        for axis, midpoint in [('y', [2, 3, 3]), ('z', [2, 3, 3])]:
            plan = self.plan(); plan['groups'][0]['axis'] = axis
            result = wall.sample(plan, self.observer([[1, 5]]), [0, 0, 0, 20, 20, 20])
            self.assertEqual(result['samples'][0]['chords'][0]['midpoint_mm'], midpoint)

    def test_evidence_rejects_modified_source_and_csv(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); (root/'part.sldprt').write_bytes(b'same native')
            report = {'build_id': 'A', 'saved': str(root/'part.sldprt'),
                      'validation': {'drawing_requirements': {'id': 'fixture'}}}
            report_path = root/'build_report.json'; report_path.write_text(json.dumps(report), encoding='utf-8')
            (root/'artifact_manifest.json').write_text('{}', encoding='utf-8')
            observed = wall.sample(self.plan(), self.observer([[1, 5]]), [0, 0, 0, 20, 20, 20])
            with patch.object(artifacts, 'code_provenance', return_value={}):
                path = wall.write_evidence(root/'wall_scan', report_path, self.plan(), observed)
            value, files = wall.load_evidence(path, report_path)
            self.assertEqual(len(files), 3)
            self.assertEqual(value['observation']['status'], 'unverified')
            untouched = path.read_bytes()
            value['observation']['groups'][0]['status'] = 'passed'
            path.write_text(json.dumps(value), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Unknown wall limit'): wall.load_evidence(path, report_path)
            path.write_bytes(untouched)
            (root/'part.sldprt').write_bytes(b'other batch')
            with self.assertRaisesRegex(ValueError, 'binding'): wall.load_evidence(path, report_path)
            (root/'part.sldprt').write_bytes(b'same native')
            (path.parent/'wall_samples.csv').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'attachment'): wall.load_evidence(path, report_path)


if __name__ == '__main__': unittest.main()
