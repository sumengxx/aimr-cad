from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from drawing import pipeline
from drawing.manufacturing_annotations import evaluate_display_values


class DisplayGateTests(unittest.TestCase):
    def test_missing_duplicate_override_and_hidden_values_are_rejected(self):
        contract=dict(version=1,required_dimensions=['D1@front'])
        good=dict(name='D1@front',overridden=False,show_value=True)
        self.assertTrue(evaluate_display_values(contract,[good])['ok'])
        for rows in [[],[good,good],[dict(good,overridden=True)],[dict(good,show_value=False)],[dict(good,overridden=None)]]:
            self.assertFalse(evaluate_display_values(contract,rows)['ok'])

    def test_no_empty_or_duplicate_requirement_contract(self):
        for names in [[],['D1','D1'],['']]:
            with self.assertRaises(ValueError):evaluate_display_values(dict(version=1,required_dimensions=names),[])

    def test_guarded_session_required_before_native_constructor(self):
        with patch.object(pipeline,'DrawingSession') as ctor,self.assertRaises(ValueError):
            pipeline.draw_from_build_report({}, {}, display_contract=dict(version=1,required_dimensions=['D1']))
        ctor.assert_not_called()

    def test_bad_display_blocks_save_and_pdf_in_production_entry(self):
        session=Mock();session.solid_views.return_value=[];session.scale.return_value=(1,1)
        contract=dict(version=1,required_dimensions=['D1@front'])
        with patch.object(pipeline,'DrawingSession',return_value=session), \
             patch.object(pipeline,'template_for',return_value=('template',0,.297,.210)), \
             patch.object(pipeline,'fill_title_block',return_value={}), \
             patch.object(pipeline,'count_dimensions',return_value=1), \
             patch.object(pipeline,'import_model_annotations'), \
             patch.object(pipeline,'observe_display_values',return_value=[dict(name='D1@front',overridden=True,show_value=True)]):
            result=pipeline.draw_from_build_report(dict(saved=__file__),{},out_dir=ROOT/'output/reconstruction/test_tmp',base_session=object(),display_contract=contract)
        self.assertFalse(result['ok']);session.save.assert_not_called();session.export_pdf.assert_not_called()
        session.close.assert_called_once()

    def test_unknown_guarded_failure_does_not_issue_further_com_calls(self):
        session=Mock();session.new_drawing.side_effect=RuntimeError('COM uncertain')
        with patch.object(pipeline,'DrawingSession',return_value=session), \
             patch.object(pipeline,'template_for',return_value=('template',0,.297,.210)), \
             self.assertRaisesRegex(RuntimeError,'COM uncertain'):
            pipeline.draw_from_build_report(dict(saved=__file__),{},out_dir=ROOT/'output/reconstruction/test_tmp',base_session=object())
        session.close.assert_not_called();session.app.SetUserPreferenceToggle.assert_not_called()

    def test_good_shared_gate_saves_native_and_pdf_using_strict_mutation_path(self):
        session=Mock();session.save.side_effect=[(True,'a.slddrw'),(True,'a.pdf')]
        with patch.object(pipeline,'observe_display_values',return_value=[dict(name='D1',overridden=False,show_value=True)]):
            r=pipeline.save_drawing_outputs(session,'a.slddrw','a.pdf',display_contract=dict(version=1,required_dimensions=['D1']))
        self.assertFalse(r['blocked']);self.assertTrue(r['saved_ok'] and r['pdf_ok'])
        self.assertEqual([c.args[0] for c in session.save.call_args_list],['a.slddrw','a.pdf'])
        session.export_pdf.assert_not_called()

    def test_strict_pdf_failure_propagates_without_retry(self):
        session=Mock();session.save.side_effect=[(True,'a.slddrw'),RuntimeError('PDF COM uncertain')]
        with patch.object(pipeline,'observe_display_values',return_value=[dict(name='D1',overridden=False,show_value=True)]), \
             self.assertRaisesRegex(RuntimeError,'PDF COM uncertain'):
            pipeline.save_drawing_outputs(session,'a.slddrw','a.pdf',display_contract=dict(version=1,required_dimensions=['D1']))
        self.assertEqual(session.save.call_count,2);session.export_pdf.assert_not_called()


if __name__=='__main__':unittest.main()
