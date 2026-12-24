import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core import case_qualification as q,workflow_runner as w

HISTORY=ROOT/'output/m4_completion_20261028/external_analysis_evidence_audit.json'
RECEIPT=ROOT/'output/m4_case_design/20261028_static_locator/FINAL_RECEIPT.json'


class CaseQualificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.task=w.read(ROOT/'requirements/m4_static_locator_task_20261028.json')
        cls.history,cls.records=q.historical_records(HISTORY)
        _,_,cls.candidates=q.current_candidates(RECEIPT)

    def test_all_five_historical_records_are_readonly_source_bound(self):
        self.assertEqual(len(self.records),5)
        self.assertTrue(all(r['record_integrity_verified'] for r in self.records))
        self.assertFalse(self.history['convergence_passed'])

    def test_same_C03_label_cannot_reuse_old_76mm_analysis_for_74mm_model(self):
        current=next(c for c in self.candidates if c['id']=='C03')
        old=next(r for r in self.records if r['case']=='C03')
        result=q.compare(current,old,self.task)
        self.assertIn('SAME_LABEL_DOES_NOT_IDENTIFY_SAME_MODEL',result['issues'])
        self.assertFalse(result['file_version_matches']['housing.sldprt'])
        self.assertEqual(result['mechanical_inheritance'],'blocked')

    def test_identical_C02_parts_do_not_prove_new_assembly_version_identity(self):
        current=next(c for c in self.candidates if c['id']=='C02')
        old=next(r for r in self.records if r['case']=='C02')
        result=q.compare(current,old,self.task)
        self.assertTrue(result['matching_parts_only'])
        self.assertEqual(result['changed_files'],['fixture.sldasm'])
        self.assertFalse(result['engineering_accepted'])

    def test_even_exact_files_do_not_promote_synthetic_bonded_benchmark(self):
        old=self.records[1];current=dict(id=old['case'],model_sha256=copy.deepcopy(old['model_sha256']))
        result=q.compare(current,old,self.task)
        self.assertTrue(result['exact_model_version_match'])
        for issue in ('BENCHMARK_SCOPE_NOT_ENGINEERING','CURRENT_ENGINEERING_INPUTS_MISSING',
                      'BONDED_CONNECTION_NOT_JUSTIFIED_BY_GEOMETRIC_MATES'):
            self.assertIn(issue,result['issues'])
        self.assertEqual(result['mechanical_inheritance'],'blocked')

    def test_failed_fine_mesh_and_missing_coarse_audit_stay_visible(self):
        failed=next(r for r in self.records if r['id']=='687617235a29')
        coarse=next(r for r in self.records if r['id']=='c5f34ada2619')
        self.assertIn('EXTERNAL_SOLVE_NOT_SUCCESSFUL',q.compare(self.candidates[0],failed,self.task)['issues'])
        self.assertIn('HISTORICAL_AUDIT_MISSING',q.compare(self.candidates[0],coarse,self.task)['issues'])

    def test_solver_false_cannot_mean_successful_error_code_zero(self):
        old=copy.deepcopy(self.records[1]);old['solver_error']=False
        self.assertIn('EXTERNAL_SOLVE_NOT_SUCCESSFUL',q.compare(self.candidates[0],old,self.task)['issues'])

    def test_missing_component_binding_refuses(self):
        current=copy.deepcopy(self.candidates[0]);del current['model_sha256']['shaft.sldprt']
        with self.assertRaisesRegex(ValueError,'COMPLETE_ASSEMBLY'):q.compare(current,self.records[0],self.task)

    def test_tampered_history_metadata_refuses_without_touching_original_files(self):
        actual_read=w.read;fake=ROOT/'output/fake_qualification_history.json'
        for kind in ('material','mesh','audit'):
            data=copy.deepcopy(self.history)
            if kind=='material':data['records'][0]['material']['E_Pa']=1
            elif kind=='mesh':data['records'][0]['mesh_mm']=.1
            else:data['records'][0]['recorded_audit_available']=True
            with self.subTest(kind=kind),patch.object(w,'read',side_effect=lambda p:data if Path(p)==fake else actual_read(p)):
                with self.assertRaises(ValueError):q.historical_records(fake)

    def test_altered_current_native_hash_or_external_receipt_refuses(self):
        actual_sha=w.sha
        path=Path(self.records[0]['source_files']['evidence'])
        with patch.object(w,'sha',side_effect=lambda p:'0'*64 if Path(p)==path else actual_sha(p)):
            with self.assertRaisesRegex(ValueError,'EVIDENCE_FILE_CHANGED'):q.historical_records(HISTORY)
        receipt=w.read(RECEIPT);state=w.read(receipt['state_path']);path=Path(state['candidates'][0]['housing']['native'])
        with patch.object(w,'sha',side_effect=lambda p:'0'*64 if Path(p)==path else actual_sha(p)):
            with self.assertRaisesRegex(ValueError,'CURRENT_NATIVE_FILE_CHANGED'):q.current_candidates(RECEIPT)


if __name__=='__main__':unittest.main(verbosity=2)
