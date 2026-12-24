"""Recovery never widens an edge set, changes R, or promotes partial work."""
import sys,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from contextlib import ExitStack
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core import fillet_operations as ops,fillet_checks as checks,validator,delivery

class FilletOperations(unittest.TestCase):
    def setUp(self):
        self.targets=[]
        for index,length in enumerate((10,4),1):
            item=checks.target([[0,index*10,0],[length,index*10,0]],[[0,-1,0],[0,0,-1]],2);item['edge_index']=index;self.targets.append(item)
    def mocks(self,stack,create,coverage):
        stack.enter_context(patch.object(ops.fillet_checks,'capture',return_value=self.targets))
        stack.enter_context(patch.object(ops.fillet_checks,'measure',return_value=coverage))
        stack.enter_context(patch.object(ops.api,'volume_m3',return_value=1e-6))
        stack.enter_context(patch.object(ops.api,'feature_tree',return_value=['base']))
        name=stack.enter_context(patch.object(ops.api,'set_feature_name'))
        stack.enter_context(patch.object(ops,'_remaining_edge',side_effect=lambda m,t:'edge'+str(t['edge_index'])))
        calls=stack.enter_context(patch.object(ops.api,'fillet_edges',side_effect=create))
        return name,calls
    def test_same_radius_recovery_requires_every_original_edge(self):
        with ExitStack() as stack:
            name,calls=self.mocks(stack,[RuntimeError('joint null'),('f1','F7'),('f2','F7')],{'ok':True,'covered_edges':2})
            feature,data=ops.fillet_lines('model',['a','b'],2,'R2')
            self.assertEqual(feature,'f2');self.assertTrue(all(c.args[2]==2 for c in calls.call_args_list))
            self.assertEqual([r['edge_index'] for r in data['attempts'][1:]],[1,2]);name.assert_called_with('f2','R2')
    def test_partial_result_keeps_failure_and_does_not_name_logical_group(self):
        with ExitStack() as stack:
            name,calls=self.mocks(stack,[RuntimeError('joint'),('f1','F7'),RuntimeError('short edge')],{'ok':False,'covered_edges':1})
            with self.assertRaises(ops.FilletCoverageError) as error:ops.fillet_lines('model',['a','b'],2,'R2')
            self.assertEqual(len(error.exception.evidence['targets']),2)
            self.assertFalse(any(c.args[1]=='R2' for c in name.call_args_list));self.assertEqual(calls.call_count,3)
    def test_invalid_created_feature_is_not_retried(self):
        with ExitStack() as stack:
            name,calls=self.mocks(stack,RuntimeError('invalid created feature'),{'ok':False,'covered_edges':0})
            stack.enter_context(patch.object(ops.api,'feature_tree',side_effect=[['base'],['base','invalid']]))
            with self.assertRaisesRegex(ops.FilletCoverageError,'禁止'):ops.fillet_lines('model',['a','b'],2,'R2')
            self.assertEqual(calls.call_count,1)
    def test_non_null_partial_joint_cannot_start_sequential_recovery(self):
        with ExitStack() as stack:
            name,calls=self.mocks(stack,[('bad_feature','F7')],{'ok':False,'covered_edges':1})
            with self.assertRaisesRegex(ops.FilletCoverageError,'覆盖不足'):ops.fillet_lines('model',['a','b'],2,'R2')
            self.assertEqual(calls.call_count,1);name.assert_not_called()
    def test_topology_change_during_one_edge_stops_next_edge(self):
        with ExitStack() as stack:
            name,calls=self.mocks(stack,[RuntimeError('joint'),RuntimeError('changed edge')],{'ok':False,'covered_edges':0})
            stack.enter_context(patch.object(ops.api,'feature_tree',side_effect=[['base'],['base'],['base'],['base','new']]))
            with self.assertRaises(ops.FilletCoverageError):ops.fillet_lines('model',['a','b'],2,'R2')
            self.assertEqual(calls.call_count,2)
    def test_reselection_rejects_duplicate_and_extended_edges(self):
        def edge(a,b):return SimpleNamespace(GetCurve=lambda:SimpleNamespace(IsLine=lambda:True),GetStartVertex=lambda:SimpleNamespace(GetPoint=lambda:[v/1000 for v in a]),GetEndVertex=lambda:SimpleNamespace(GetPoint=lambda:[v/1000 for v in b]))
        item=self.targets[0];a,b=item['ends_mm']
        for edges in ([edge(a,b),edge(a,b)],[edge([-1,10,0],[11,10,0])]):
            body=SimpleNamespace(GetEdges=lambda:edges);model=SimpleNamespace(GetBodies2=lambda *_:[body])
            with patch.object(ops,'cast',side_effect=lambda o,t:o),self.assertRaises(RuntimeError):ops._remaining_edge(model,item)

class FinalDeliveryGate(unittest.TestCase):
    def evaluate(self,measurement):
        evidence={'targets':[{'frozen':'original edges'}]}
        execution={'features':[{'id':'FIL','op':'fillet','ok':True,'detail':{'fillet_evidence':evidence}}]}
        scan={'available':True,'complete':True,'bodies':1,'sliver_faces':0,'cylinders':[]}
        with patch.object(validator,'scan_surfaces',return_value=scan),patch.object(validator.fillet_checks,'measure',side_effect=measurement):
            return validator.validate_model('model',{}, {'order':['FIL'],'expected_bodies':1},tree=['FIL[Fillet]'],execution=execution)
    def test_claimed_success_and_feature_name_cannot_bypass_geometry(self):
        result=self.evaluate(lambda *_:{'ok':False,'covered_edges':1,'requested_edges':4})
        self.assertFalse(result['ok']);self.assertEqual(delivery.assess_delivery(result),'failed')
        self.assertIn('FILLET_EDGE_COVERAGE_FAILED',[f['code'] for f in result['findings']])
    def test_unavailable_measurement_never_becomes_accepted(self):
        result=self.evaluate(Mock(side_effect=RuntimeError('CAD unavailable')))
        self.assertFalse(result['verified']);self.assertEqual(delivery.assess_delivery(result),'needs_review')
    def test_fresh_final_model_is_measured_again(self):
        result=self.evaluate(lambda *_:{'ok':True,'covered_edges':4,'requested_edges':4})
        self.assertTrue(result['ok']);self.assertEqual(result['fillet_edge_checks'][0]['covered_edges'],4)

class ApiTopologyGuard(unittest.TestCase):
    def test_created_feature_followed_by_rebuild_failure_is_not_retried(self):
        api=ops.api
        edge=SimpleNamespace(Select4=lambda *_:True);model=SimpleNamespace(FeatureManager=object())
        with patch.object(api,'cast',side_effect=lambda o,t:o),patch.object(api,'clear_selection'),patch.object(api,'feature_fillet',return_value=(object(),'F7')) as create,patch.object(api,'rebuild',side_effect=RuntimeError('rebuild failed')):
            with self.assertRaises(RuntimeError) as error:api.fillet_edges(model,[edge],2)
            self.assertTrue(error.exception.fillet_created);self.assertEqual(create.call_count,1)

if __name__=='__main__':unittest.main(verbosity=2)
