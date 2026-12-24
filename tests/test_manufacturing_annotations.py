import copy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT/'src'))
from drawing import manufacturing_annotations as m


def fixture():
    contract = json.loads((ROOT/'requirements/manufacturing_plate_annotations_20261105.json').read_text(encoding='utf-8'))
    model = str(ROOT/'fixture.sldprt'); dc = contract['dimension_coverage']
    views = [dict(name=n,model=model,is_section=False,parent=None) for n in ['工程图视图1','工程图视图2','工程图视图3']]
    views.append(dict(name=dc['section']['name'],model=model,is_section=True,parent=dc['section']['parent']))
    dims = [dict(name=d['name'],value_mm=d['value_mm'],view=d['name'].rsplit('@',1)[1],
                 dangling=False,attached_entities=d['min_attached']) for d in dc['dimensions']]
    displays = [dict(name=d['name'],prefix='4X <MOD-DIAM>' if d['label']=='diameter' else '',
        suffix=' THRU' if d['label']=='diameter' else '',above='',below='',overridden=False,show_value=True,
        dimension_type=6 if d['label']=='diameter' else 2) for d in dc['dimensions']]
    hole=contract['hole_group']
    edges=[dict(center_mm=[x,y,z],radius_mm=hole['diameter_mm']/2)
           for x,y in hole['centers_xy_mm'] for z in hole['z_limits_mm']]
    return contract,dict(views=views,dimensions=dims,display_integrity=displays,circular_edges=edges),model


class ManufacturingAnnotationsTests(unittest.TestCase):
    def test_nominal_checks_keep_all_unknowns_and_block_release(self):
        c,o,p=fixture();r=m.evaluate(c,o,p)
        self.assertTrue(r['ok']);self.assertTrue(r['release_blocked'])
        self.assertFalse(r['manufacturing_accepted']);self.assertFalse(r['engineering_accepted'])
        self.assertEqual(len(r['pending_items']),5)

    def test_wrong_or_missing_prefix_suffix_cannot_pass_on_correct_diameter(self):
        for change,code in [(dict(prefix='3X '),'HOLE_QUANTITY_PREFIX_MISMATCH'),
                            (dict(suffix=''),'HOLE_THROUGH_SUFFIX_MISSING'),
                            (dict(dimension_type=2),'NATIVE_DIAMETER_DIMENSION_REQUIRED')]:
            c,o,p=fixture();o['display_integrity'][2].update(change)
            with self.subTest(change=change):self.assertIn(code,m.evaluate(c,o,p)['issues'])

    def test_overridden_or_hidden_display_cannot_pass_on_correct_system_value(self):
        for change,code in [(dict(overridden=True),'DIMENSION_VALUE_OVERRIDDEN_OR_UNVERIFIED'),
                            (dict(overridden=None),'DIMENSION_VALUE_OVERRIDDEN_OR_UNVERIFIED'),
                            (dict(show_value=False),'DIMENSION_VALUE_HIDDEN_OR_UNVERIFIED')]:
            c,o,p=fixture();o['display_integrity'][0].update(change)
            with self.subTest(change=change):self.assertIn(code,m.evaluate(c,o,p)['issues'])

    def test_missing_duplicate_or_added_text_is_rejected(self):
        for change,code in [(lambda o:o['display_integrity'].pop(),'DISPLAY_INTEGRITY_MISSING'),
                            (lambda o:o['display_integrity'].append(o['display_integrity'][0]),'DUPLICATE_DISPLAY_IDENTITY'),
                            (lambda o:o['display_integrity'][0].update(prefix='999'),'UNDECLARED_DIMENSION_PREFIX_OR_SUFFIX'),
                            (lambda o:o['display_integrity'][0].update(above='999'),'UNDECLARED_DIMENSION_CALLOUT_TEXT')]:
            c,o,p=fixture();change(o)
            with self.subTest(code=code):self.assertIn(code,m.evaluate(c,o,p)['issues'])

    def test_hole_quantity_radius_position_depth_and_missing_end_are_independent(self):
        changes=[lambda o:o['circular_edges'].pop(),
                 lambda o:o['circular_edges'].append(copy.deepcopy(o['circular_edges'][0])),
                 lambda o:o['circular_edges'][0].update(radius_mm=4),
                 lambda o:o['circular_edges'][0]['center_mm'].__setitem__(0,13),
                 lambda o:o['circular_edges'][1]['center_mm'].__setitem__(2,7)]
        for change in changes:
            c,o,p=fixture();change(o)
            self.assertIn('THROUGH_HOLE_GEOMETRY_MISMATCH',m.evaluate(c,o,p)['issues'])

    def test_changed_thickness_needs_matching_dimensions_and_hole_ends(self):
        c,o,p=fixture();o['dimensions'][-1]['value_mm']=10
        for edge in o['circular_edges']:
            if edge['center_mm'][2]==8:edge['center_mm'][2]=10
        self.assertFalse(m.evaluate(c,o,p)['ok']);self.assertTrue(m.evaluate(c,o,p,thickness_mm=10)['ok'])

    def test_source_contract_rejects_unknowns_removed_or_invented(self):
        for change in [lambda c:c['pending_items'].pop(),
                       lambda c:c['pending_items'][0].update(status='confirmed'),
                       lambda c:c.update(source_bindings={}),
                       lambda c:c['hole_group'].update(quantity=3),
                       lambda c:c['hole_group'].update(through=False)]:
            c,o,p=fixture();change(c)
            with self.assertRaises(ValueError):m.evaluate(c,o,p)

    def test_diameter_symbol_can_be_native_implicit(self):
        c,o,p=fixture();o['display_integrity'][2]['prefix']='4X '
        self.assertTrue(m.evaluate(c,o,p)['ok'])

    def test_duplicate_diameter_symbol_is_not_silently_ignored(self):
        c,o,p=fixture();o['display_integrity'][2]['prefix']='4X <MOD-DIAM><MOD-DIAM>'
        self.assertIn('HOLE_QUANTITY_PREFIX_MISMATCH',m.evaluate(c,o,p)['issues'])


if __name__=='__main__':unittest.main()
