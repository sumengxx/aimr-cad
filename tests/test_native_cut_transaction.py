import copy
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch,Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core import native_cut_transaction as transaction, native_feature_state as health


class TransactionTests(unittest.TestCase):
    def setUp(self):
        self.base=dict(path='working.sldprt',configuration='Default',healthy=True,
            features=[dict(id=10,name='COUNTERBORE',type='ICE',children=[11],error_code=0,is_warning=False),
                      dict(id=11,name='CROSS_HOLE',type='ICE',children=[],error_code=0,is_warning=False)])
        self.scan=patch.object(health,'snapshot',side_effect=lambda _:copy.deepcopy(self.base)).start()
        self.lookup=patch.object(health,'by_id',return_value=SimpleNamespace(Name='COUNTERBORE')).start()
        self.edit=patch.object(transaction.native_cut_edit,'edit_depth',return_value=dict(after_mm=3)).start()
        self.addCleanup(patch.stopall)

    def test_known_dimension_rejection_automatically_restores_and_reverifies(self):
        verify=Mock(side_effect=[dict(ok=True),dict(ok=False),dict(ok=True)])
        result=transaction.attempt(None,10,2,3,verify)
        self.assertEqual(result['status'],'rolled_back');self.assertEqual(result['affected_native_ids'],[10,11])
        self.assertEqual(self.edit.call_args_list[1].args[2:],(3,2))
        self.assertEqual(self.edit.call_args_list[1].kwargs,dict(expected_native_id=10))
        self.assertEqual(verify.call_count,3)

    def test_successful_native_edit_can_commit_after_health_and_geometry_checks(self):
        result=transaction.attempt(None,10,2,3,Mock(return_value=dict(ok=True)))
        self.assertEqual(result['status'],'committed');self.assertEqual(self.edit.call_count,1)

    def test_completed_failed_rebuild_restores_real_downstream_identity_scope(self):
        bad=copy.deepcopy(self.base);bad['healthy']=False;bad['features'][1]['error_code']=19
        self.scan.side_effect=[copy.deepcopy(self.base),bad,copy.deepcopy(self.base)]
        rejected=transaction.native_cut_edit.CutEditRebuildRejected(dict(after_mm=3,rebuild_rejected=True))
        self.edit.side_effect=[rejected,dict(after_mm=2)]
        verify=Mock(return_value=dict(ok=True))
        result=transaction.attempt(None,10,2,3,verify)
        self.assertTrue(result['rolled_back'])
        self.assertFalse(result['attempted_health']['healthy'])
        self.assertFalse(result['attempted_verification']['geometry_observed'])
        self.assertEqual(verify.call_count,2)
        self.assertEqual(result['affected_native_ids'],[10,11])

    def test_native_warning_or_error_causes_rollback_even_if_dimensions_pass(self):
        bad=copy.deepcopy(self.base);bad['healthy']=False;bad['features'][1]['error_code']=12
        self.scan.side_effect=[copy.deepcopy(self.base),bad,copy.deepcopy(self.base)]
        result=transaction.attempt(None,10,2,3,Mock(return_value=dict(ok=True)))
        self.assertTrue(result['rolled_back']);self.assertEqual(self.edit.call_count,2)

    def test_unknown_native_exception_does_not_trigger_blind_inverse_edit(self):
        self.edit.side_effect=RuntimeError('COM state unknown')
        with self.assertRaisesRegex(RuntimeError,'COM state unknown'):
            transaction.attempt(None,10,2,3,Mock(return_value=dict(ok=True)))
        self.assertEqual(self.edit.call_count,1)

    def test_changed_document_or_configuration_is_not_modified_again(self):
        for field in ('path','configuration'):
            with self.subTest(field=field):
                other=copy.deepcopy(self.base);other[field]='different'
                self.scan.side_effect=[copy.deepcopy(self.base),other];self.edit.reset_mock()
                with self.assertRaisesRegex(RuntimeError,'DOCUMENT_OR_CONFIGURATION_CHANGED'):
                    transaction.attempt(None,10,2,3,Mock(return_value=dict(ok=True)))
                self.assertEqual(self.edit.call_count,1)

    def test_unhealthy_baseline_refuses_before_edit(self):
        self.base['healthy']=False
        with self.assertRaisesRegex(RuntimeError,'HEALTHY_BASELINE'):
            transaction.attempt(None,10,2,3,Mock(return_value=dict(ok=True)))
        self.edit.assert_not_called()

    def test_baseline_drawing_failure_refuses_before_edit(self):
        with self.assertRaisesRegex(RuntimeError,'ACCEPTED_BASELINE'):
            transaction.attempt(None,10,2,3,Mock(return_value=dict(ok=False)))
        self.edit.assert_not_called()

    def test_failed_rollback_verification_never_reports_restoration(self):
        with self.assertRaisesRegex(RuntimeError,'ROLLBACK_NOT_VERIFIED'):
            transaction.attempt(None,10,2,3,Mock(side_effect=[dict(ok=True),dict(ok=False),dict(ok=False)]))

    def test_target_guard_rejects_before_any_native_edit(self):
        guard=Mock(side_effect=RuntimeError('wrong active document'))
        with self.assertRaisesRegex(RuntimeError,'wrong active document'):
            transaction.attempt(None,10,2,3,Mock(return_value=dict(ok=True)),guard=guard)
        self.edit.assert_not_called();self.scan.assert_not_called()

    def test_target_change_after_reading_baseline_refuses_before_edit(self):
        guard=Mock(side_effect=[None,RuntimeError('session changed')])
        with self.assertRaisesRegex(RuntimeError,'session changed'):
            transaction.attempt(None,10,2,3,Mock(return_value=dict(ok=True)),guard=guard)
        self.edit.assert_not_called()

    def test_target_change_before_rollback_does_not_modify_other_document(self):
        guard=Mock(side_effect=[None,None,RuntimeError('wrong rollback target')])
        with self.assertRaisesRegex(RuntimeError,'wrong rollback target'):
            transaction.attempt(None,10,2,3,Mock(side_effect=[dict(ok=True),dict(ok=False)]),guard=guard)
        self.assertEqual(self.edit.call_count,1)

    def test_guard_is_checked_for_attempt_and_inverse_rollback(self):
        guard=Mock()
        result=transaction.attempt(None,10,2,3,Mock(side_effect=[dict(ok=True),dict(ok=False),dict(ok=True)]),guard=guard)
        self.assertTrue(result['rolled_back']);self.assertEqual(guard.call_count,3)


class FeatureStateTests(unittest.TestCase):
    def setUp(self):
        self.cast=patch.object(health,'cast',side_effect=lambda obj,_:obj).start()
        self.addCleanup(patch.stopall)

    def feature(self,identity,name,error=(0,False)):
        return SimpleNamespace(Name=name,GetID=lambda:identity,GetTypeName2=lambda:'ICE',
            GetErrorCode2=lambda:error,GetNextFeature=lambda:None,GetFirstSubFeature=lambda:None,
            GetNextSubFeature=lambda:None,GetChildren=lambda:[])

    def model(self,feature):
        return SimpleNamespace(FirstFeature=lambda:feature,GetPathName=lambda:'working.sldprt',
            ConfigurationManager=SimpleNamespace(ActiveConfiguration=SimpleNamespace(Name='Default')))

    def test_native_id_survives_feature_rename(self):
        feature=self.feature(7,'renamed')
        self.assertIs(health.by_id(self.model(feature),7),feature)

    def test_consumed_sketch_error_is_included_and_shared_occurrence_deduplicated(self):
        parent=self.feature(7,'cut');sketch=self.feature(8,'sketch',(19,False))
        parent.GetFirstSubFeature=lambda:sketch;parent.GetNextFeature=lambda:sketch
        state=health.snapshot(self.model(parent))
        self.assertEqual(len(state['features']),2);self.assertFalse(state['healthy'])

    def test_warning_is_not_silently_treated_as_clean(self):
        self.assertFalse(health.snapshot(self.model(self.feature(7,'cut',(12,True))))['healthy'])

    def test_error_contract_without_warning_output_is_unverified(self):
        with self.assertRaisesRegex(RuntimeError,'UNVERIFIED_FEATURE_ERROR_RESULT'):
            health.snapshot(self.model(self.feature(7,'cut',0)))

    def test_missing_or_ambiguous_target_id_refuses(self):
        first=self.feature(7,'first');second=self.feature(7,'second');first.GetNextFeature=lambda:second
        with self.assertRaisesRegex(RuntimeError,'NOT_UNIQUE_OR_MISSING'):
            health.by_id(self.model(first),7)
        with self.assertRaisesRegex(RuntimeError,'NOT_UNIQUE_OR_MISSING'):
            health.by_id(self.model(first),8)


if __name__=='__main__':unittest.main(verbosity=2)
