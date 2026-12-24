import copy
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from core.sketch_definition import evaluate, driving_diameter, observe


class DefinitionTests(unittest.TestCase):
    def fixture(self):
        before = dict(id=87, name='hole', status=2, relation_types=[], dimensions=[],
                      segments=[dict(id=[0, 1], type=1, geometry_mm=[44, 16, 0, 6])])
        after = copy.deepcopy(before)
        after.update(status=3, dimensions=[dict(name='D1@hole', value_m=.012, parameter_type=0, dimension_type=6, driven_state=2)])
        return before, after

    def test_full_definition_with_editable_dimensions_and_unchanged_geometry(self):
        before, after = self.fixture()
        self.assertTrue(evaluate(before, after)['ok'])

    def test_fixed_entities_are_not_accepted_as_parametric_definition(self):
        before, after = self.fixture()
        after['relation_types'] = [17]
        self.assertIn('FIXED_RELATION_FORBIDDEN', evaluate(before, after)['issues'])

    def test_reference_nan_or_missing_dimensions_are_rejected(self):
        before, baseline = self.fixture()
        for dimensions in [[], [dict(name='D1', value_m=.012, driven_state=1)],
                           [dict(name='D1', value_m=float('nan'), driven_state=2)]]:
            after = copy.deepcopy(baseline)
            after['dimensions'] = dimensions
            self.assertFalse(evaluate(before, after)['ok'])

    def test_moved_geometry_or_replaced_sketch_and_entities_rejected(self):
        before, baseline = self.fixture()
        for mutate in [lambda a: a.update(status=2), lambda a: a.update(id=88),
                       lambda a: a['segments'][0].update(id=[0, 2]),
                       lambda a: a['segments'][0]['geometry_mm'].__setitem__(3, 7)]:
            after = copy.deepcopy(baseline)
            mutate(after)
            self.assertFalse(evaluate(before, after)['ok'])

    def test_diameter_selection_uses_display_type_not_parameter_type(self):
        _, after = self.fixture()
        after['dimensions'].append(dict(name='D2@hole', value_m=.044, parameter_type=0, dimension_type=2, driven_state=2))
        self.assertEqual(driving_diameter(after)['name'], 'D1@hole')

    def test_ambiguous_reference_or_nonfinite_diameter_refused(self):
        for mode in ['duplicate', 'reference', 'nan', 'radius']:
            _, after = self.fixture()
            row = after['dimensions'][0]
            if mode == 'duplicate':after['dimensions'].append(copy.deepcopy(row))
            elif mode == 'reference':row['driven_state'] = 1
            elif mode == 'nan':row['value_m'] = float('nan')
            else:row['dimension_type'] = 5
            with self.assertRaises(ValueError):driving_diameter(after)

    def test_partial_arc_observation_records_endpoints_and_oriented_plane(self):
        point = lambda x, y: SimpleNamespace(X=x, Y=y, Z=0.)
        arc = SimpleNamespace(GetType=lambda: 1, GetID=lambda: [0, 3], IsCircle=lambda: False,
                              GetCenterPoint=lambda: [0., .024, 0.], GetRadius=lambda: .033,
                              GetStartPoint2=lambda: point(.033, .024),
                              GetEndPoint2=lambda: point(-.033, .024),
                              GetRotationDir=lambda: 1, GetNormalVector=lambda: [0., 0., 1.])
        relations = SimpleNamespace(GetRelations=lambda _: [])
        sketch = SimpleNamespace(GetSketchSegments=lambda: [arc], RelationManager=relations,
                                 GetConstrainedStatus=lambda: 2)
        feature = SimpleNamespace(GetSpecificFeature2=lambda: sketch, GetID=lambda: 7,
                                  Name='capsule', GetFirstDisplayDimension=lambda: None)
        with patch.dict(sys.modules, {'bridge.sw_session': SimpleNamespace(cast=lambda obj, _: obj)}):
            row = observe(feature)['segments'][0]
        self.assertEqual(row['geometry_mm'], [0., 24., 0., 33., 33., 24., 0., -33., 24., 0.])
        self.assertEqual((row['arc_rotation_dir'], row['arc_normal']), (1, [0., 0., 1.]))

    def test_opposite_semicircle_is_rejected_even_when_endpoints_and_radius_match(self):
        before, after = self.fixture()
        for row in (before, after):
            row['segments'][0].update(geometry_mm=[0, 24, 0, 33, 33, 24, 0, -33, 24, 0],
                                      arc_rotation_dir=1, arc_normal=[0., 0., 1.])
        self.assertTrue(evaluate(before, after)['ok'])
        for field, value in [('arc_rotation_dir', -1), ('arc_normal', [0., 0., -1.])]:
            changed = copy.deepcopy(after)
            changed['segments'][0][field] = value
            self.assertIn('SKETCH_ARC_ORIENTATION_CHANGED', evaluate(before, changed)['issues'])


if __name__ == '__main__':
    unittest.main()
