import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from drawing import pipeline, presentation as p


class PresentationTests(unittest.TestCase):
    def fixture(self):
        contract = dict(version=1, projection='first_angle', scale=[1, 1], bare_sheet=True,
                        required_notes=['Review only', 'Material unspecified'], forbidden_notes=['0.073'])
        rows = []
        for role, pos, box in [('front', [.1, .2], [.065, .156, .136, .244]),
                               ('top', [.1, .09], [.065, .07, .136, .11]),
                               ('left', [.26, .2], [.24, .156, .28, .244])]:
            rows.append(dict(name=role, transform=p.ROTATIONS[role]+[0., 0., 0., 1., 0., 0., 0.],
                             position_m=pos, outline_m=box))
        return contract, dict(sheet_properties=[8., 13., 1., 1., 1., .42, .297, 1.],
                              notes=['Review only', 'Material unspecified'], views=rows)

    def test_first_angle_native_axes_and_placement(self):
        contract, obs = self.fixture()
        self.assertTrue(p.evaluate(contract, obs)['ok'])
        self.assertEqual(p.evaluate(contract, obs)['view_roles'], dict(front='front', top='top', left='left'))

    def test_declared_half_scale_back_view_and_missing_or_wrong_back_refused(self):
        contract,obs=self.fixture();contract.update(scale=[1,2],extra_view_roles=['back'])
        obs['sheet_properties'][3]=2
        for v in obs['views']:v['transform'][12]=.5
        back=dict(name='back',transform=p.EXTRA_ROTATIONS['back']+[0.,0.,0.,.5,0.,0.,0.],
            position_m=[.30,.08],outline_m=[.265,.043,.335,.117])
        obs['views'].append(back)
        self.assertTrue(p.evaluate(contract,obs)['ok'])
        wrong=copy.deepcopy(obs);wrong['views'].pop()
        self.assertFalse(p.evaluate(contract,wrong)['ok'])
        wrong=copy.deepcopy(obs);wrong['views'][-1]['transform'][:9]=p.ROTATIONS['front']
        self.assertFalse(p.evaluate(contract,wrong)['ok'])
        wrong=copy.deepcopy(obs);wrong['views'][-1]['outline_m']=wrong['views'][0]['outline_m']
        self.assertIn('ADDITIONAL_VIEW_OVERLAPS_MODEL_VIEW',p.evaluate(contract,wrong)['issues'])

    def test_dimension_correct_but_wrong_direction_is_rejected(self):
        contract, obs = self.fixture()
        # A right-side view placed where a first-angle left view belongs.
        obs['views'][2]['transform'][:9] = [0, 0, 1, 0, 1, 0, -1, 0, 0]
        self.assertIn('VIEW_PROJECTION_DIRECTION_MISMATCH', p.evaluate(contract, obs)['issues'])

    def test_wrong_placement_scale_or_nonfinite_native_data_rejected(self):
        contract, baseline = self.fixture()
        changes = [lambda o: o['views'][1].update(position_m=[.1, .27], outline_m=[.065, .26, .136, .28]),
                   lambda o: o['views'][0]['transform'].__setitem__(12, .5),
                   lambda o: o['views'][0]['transform'].__setitem__(0, float('nan')),
                   lambda o: o['views'][0].update(position_m=[float('nan'), .2]),
                   lambda o: o['views'][0].update(outline_m=[-.01, .16, .13, .24]),
                   lambda o: o['views'].append(copy.deepcopy(o['views'][0]))]
        for change in changes:
            obs = copy.deepcopy(baseline)
            change(obs)
            self.assertFalse(p.evaluate(contract, obs)['ok'])

    def test_stale_weight_note_or_template_and_missing_declaration_rejected(self):
        contract, baseline = self.fixture()
        for notes in [[], ['Review only', 'Review only', 'Material unspecified'], baseline['notes']+['0.073']]:
            obs = copy.deepcopy(baseline)
            obs['notes'] = notes
            self.assertFalse(p.evaluate(contract, obs)['ok'])
        baseline['sheet_properties'][1] = 12
        self.assertFalse(p.evaluate(contract, baseline)['ok'])

    def test_invalid_contract_refused(self):
        contract, _ = self.fixture()
        for change in [dict(projection='third_angle'), dict(scale=[2, 1]), dict(required_notes=[])]:
            with self.assertRaises(ValueError):
                p.validate(dict(contract, **change))

    def test_shared_export_gate_rejects_wrong_projection_before_both_writes(self):
        contract, obs = self.fixture()
        obs['views'][2]['transform'][:9] = p.ROTATIONS['top']
        session = Mock()
        with patch.object(p, 'observe', return_value=obs):
            result = pipeline.save_drawing_outputs(session, 'a.slddrw', 'a.pdf', presentation_contract=contract)
        self.assertTrue(result['blocked'])
        session.save.assert_not_called()
        session.export_pdf.assert_not_called()

    def test_presentation_and_dimension_gates_compose(self):
        contract, obs = self.fixture()
        session = Mock()
        session.save.side_effect = [(True, 'a.slddrw'), (True, 'a.pdf')]
        with patch.object(p, 'observe', return_value=obs), patch.object(pipeline, 'observe_display_values', return_value=[
                dict(name='D1', overridden=False, show_value=True)]):
            result = pipeline.save_drawing_outputs(session, 'a.slddrw', 'a.pdf', presentation_contract=contract,
                                                   display_contract=dict(version=1, required_dimensions=['D1']))
        self.assertFalse(result['blocked'])
        self.assertTrue(result['presentation_integrity']['ok'])
        self.assertEqual(session.save.call_count, 2)

    def test_presentation_only_pdf_exception_is_not_swallowed_or_retried(self):
        contract, obs = self.fixture()
        session = Mock()
        session.save.side_effect = [(True, 'a.slddrw'), RuntimeError('PDF COM uncertain')]
        with patch.object(p, 'observe', return_value=obs), self.assertRaisesRegex(RuntimeError, 'PDF COM uncertain'):
            pipeline.save_drawing_outputs(session, 'a.slddrw', 'a.pdf', presentation_contract=contract)
        self.assertEqual(session.save.call_count, 2)
        session.export_pdf.assert_not_called()


if __name__ == '__main__':
    unittest.main()
