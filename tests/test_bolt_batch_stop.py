"""Exercise batch failure handling without opening CAD or starting a solver."""
import contextlib
import io
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
import run_m3_bolt_probe_batch as batch


class BoltBatchStopTests(unittest.TestCase):
    def exercise(self,failure=None,numerical='passed',continue_numeric=False,gui=False):
        with tempfile.TemporaryDirectory(dir=ROOT/'output') as temporary:
            root=Path(temporary);calls=[]
            (root/'tools').mkdir();shutil.copy2(ROOT/'tools/m3_native_guard.py',root/'tools/m3_native_guard.py')
            (root/'parts').mkdir()
            for name in ('lower.sldprt','upper.sldprt'):(root/'parts'/name).write_bytes(b'fixed part')
            plan={'policy':batch.POLICY,'parts_from':'parts','mesh_sizes_mm':[1.8,1.2,.9],
                  'cases':[{'id':'sample','ux':1e-5,'mu':.3,'preload':1000.}],
                  'continue_after_numerical_failure':continue_numeric}
            if gui:plan.update(global_contact_mode='gui',global_contact_type=1)
            batch.w.atomic(root/'plan.json',plan)

            def probe(values):
                calls.append(values.mesh)
                broken=len(calls)==2
                if broken and failure=='no_evidence':raise RuntimeError('before evidence')
                folder=Path(values.evidence_directory);folder.mkdir(parents=True)
                evidence={'stage':'completed','finished_at':'2026-10-25T00:00:04+00:00',
                          'solver_started_at':'2026-10-25T00:00:01+00:00','solver_returned_at':'2026-10-25T00:00:02+00:00',
                          'native_operation_completed_at':'2026-10-25T00:00:03+00:00',
                          'solver_call_returned':True,'solver_error':0,'cleanup_deferred':False,
                          'native_pid':1234,'sources_digest':values.expected_sources_digest,'arguments':vars(values).copy()}
                contacts=[{'ContactComponentType':values.global_contact_type,'GlobalContact2':True}]
                evidence['solver_selection']={'requested':values.solver_type,'observed':values.solver_type,'verified':True}
                evidence['options']={'SolverType':values.solver_type}
                if broken and failure=='solver_readback':evidence['options']['SolverType']=2 if values.solver_type==7 else 7
                for key in ('global_contacts','pre_mesh_global_contacts','pre_solve_global_contacts'):evidence[key]=contacts
                if broken and failure=='rpc':evidence['error']='RPC server unavailable'
                if broken and failure=='incomplete':evidence['stage']='results'
                if broken and failure=='unfinished':evidence.pop('finished_at')
                if broken and failure=='solver_pending':evidence['solver_call_returned']=False
                if broken and failure=='solver_error':evidence['solver_error']=24
                if broken and failure=='solver_bool':evidence['solver_error']=False
                if broken and failure=='cleanup_deferred':evidence['cleanup_deferred']=True
                if broken and failure=='wrong_pid':evidence['native_pid']=4321
                if broken and failure=='wrong_source':evidence['sources_digest']='other version'
                if broken and failure=='wrong_arguments':evidence['arguments']['mesh']=99
                if broken and failure=='global_setting':evidence['pre_solve_global_contacts']=[{'ContactComponentType':1,'GlobalContact2':True}]
                if broken and failure=='timing':evidence['solver_returned_at']='2026-10-25T00:00:00+00:00'
                if not (broken and failure=='missing_raw'):
                    batch.w.atomic(folder/'raw_results.json',{'partial':broken and failure is not None})
                batch.w.atomic(folder/'native_operation_completed.json',{'token':folder.name,'review':str(folder)})
                if gui:
                    from m3_global_contact_gui import REQUEST,CONFIRMATION,TREE
                    binding=batch.gui_binding(folder,1234,folder/'bolt.sldasm','M3_bolt_probe',1,values.expected_sources_digest)
                    batch.w.atomic(folder/REQUEST,{'binding':binding,'nonce':folder.name})
                    (folder/TREE).write_text('全局交互 (-空闲-)',encoding='utf-8')
                    confirmation={'binding':binding,'nonce':folder.name,'request_sha256':batch.w.sha(folder/REQUEST),
                                  'dialog_closed':True,'setting_committed':True,'gui_tree_sha256':batch.w.sha(folder/TREE)}
                    batch.w.atomic(folder/CONFIRMATION,confirmation)
                    evidence['gui_global_contact']=batch.validate_gui_confirmation(folder,binding,batch.w.sha(folder/REQUEST))
                    if broken and failure=='gui_missing':evidence.pop('gui_global_contact')
                    if broken and failure=='gui_stale':
                        confirmation['nonce']='other';batch.w.atomic(folder/CONFIRMATION,confirmation)
                    if broken and failure=='gui_hash':evidence['gui_global_contact']['gui_tree_sha256']='changed'
                evidence['artifacts']={p.name:batch.w.sha(p) for p in folder.iterdir() if p.is_file()}
                if broken and failure=='raw_hash':evidence['artifacts']['raw_results.json']='changed'
                batch.w.atomic(folder/'evidence.json',evidence)
                if broken and failure=='input_drift':(root/'parts/lower.sldprt').write_bytes(b'changed geometry')
                if failure=='foreign_attempt':
                    unrelated=root/'output/m3_bolt_probe'/('foreign'+str(len(calls)))
                    unrelated.mkdir();batch.w.atomic(unrelated/'evidence.json',{'unrelated':True})
                if broken and failure=='exception':raise RuntimeError('COM cleanup failed')
                return 1 if broken and failure=='exit_code' else 0

            with patch.object(batch,'ROOT',root),patch.object(batch,'run',probe),\
                 patch.object(batch,'source_manifest',return_value={'probe.py':'frozen'}),\
                 patch.object(batch,'audit',return_value={'numerical_status':numerical,'errors':[]}) as audit,\
                 patch.object(batch,'convergence',return_value=[]),\
                 patch.object(sys,'argv',['batch','--plan','plan.json','--native-pid','1234']),\
                 contextlib.redirect_stdout(io.StringIO()):
                code=batch.main()
            receipt=batch.w.read(next((root/'output/m3_bolt_probe/batches').glob('*/batch.json')))
            return calls,code,receipt,audit.call_count

    def test_runtime_failure_never_dispatches_next_mesh_or_audits_partial_raw(self):
        for failure in ('exit_code','rpc','incomplete','unfinished','missing_raw','exception',
                        'solver_pending','solver_error','solver_bool','cleanup_deferred','wrong_pid',
                        'wrong_source','wrong_arguments','global_setting','timing','raw_hash','input_drift'):
            with self.subTest(failure=failure):
                calls,code,receipt,audits=self.exercise(failure)
                self.assertEqual(calls,[1.8,1.2]);self.assertEqual(code,1)
                self.assertEqual(audits,1)
                self.assertEqual(receipt['stop_reason'],'PROBE_RUNTIME_FAILURE')
                self.assertEqual(receipt['numerical_status'],'unverified')
                self.assertFalse(receipt['accepted'])

    def test_exception_before_evidence_stops_instead_of_dispatching_next_mesh(self):
        calls,code,receipt,audits=self.exercise('no_evidence')
        self.assertEqual(calls,[1.8,1.2]);self.assertEqual(code,1);self.assertEqual(audits,1)
        self.assertEqual(receipt['stop_reason'],'PROBE_RUNTIME_FAILURE')

    def test_completed_numeric_rejection_keeps_finite_plan_and_failed_status(self):
        calls,code,receipt,audits=self.exercise(numerical='failed',continue_numeric=True)
        self.assertEqual(calls,[1.8,1.2,.9]);self.assertEqual(audits,3)
        self.assertEqual(code,1);self.assertEqual(receipt['numerical_status'],'failed')
        self.assertNotIn('stop_reason',receipt);self.assertFalse(receipt['accepted'])

    def test_numeric_rejection_stops_by_default(self):
        calls,code,receipt,audits=self.exercise(numerical='failed')
        self.assertEqual(calls,[1.8]);self.assertEqual(audits,1);self.assertEqual(code,1)
        self.assertEqual(receipt['stop_reason'],'PROBE_NUMERICAL_REJECTION')

    def test_success_cannot_mix_source_versions(self):
        calls,code,receipt,audits=self.exercise('wrong_source')
        self.assertEqual(calls,[1.8,1.2]);self.assertEqual(audits,1);self.assertEqual(code,1)
        self.assertFalse(receipt['source_versions_consistent'])

    def test_foreign_evidence_is_not_mistaken_for_this_attempt(self):
        calls,code,receipt,audits=self.exercise('foreign_attempt')
        self.assertEqual(calls,[1.8,1.2,.9]);self.assertEqual(code,0);self.assertEqual(audits,3)
        self.assertEqual(receipt['numerical_status'],'passed')

    def test_invalid_plan_fails_before_native_dispatch(self):
        plan={'policy':batch.POLICY,'mesh_sizes_mm':[1.8,1.2,.9],
              'cases':[{'id':'sample','ux':1e-5,'mu':.3,'preload':1000.}]}
        for key,value in [('mesh_sizes_mm',[1.8,1.8]),('mesh_sizes_mm',[float('nan')]),
                          ('continue_after_numerical_failure','false'),('cases',[{'id':'../escape','ux':0.,'mu':.3,'preload':1000.}])]:
            with self.subTest(key=key,value=value),self.assertRaises(ValueError):batch.validate_plan({**plan,key:value})

    def test_explicit_gui_path_requires_bound_confirmation(self):
        calls,code,receipt,audits=self.exercise(gui=True)
        self.assertEqual(calls,[1.8,1.2,.9]);self.assertEqual(code,0);self.assertEqual(audits,3)

    def test_invalid_gui_proof_stops_before_next_mesh_or_audit(self):
        for failure in ('gui_missing','gui_stale','gui_hash'):
            with self.subTest(failure=failure):
                calls,code,receipt,audits=self.exercise(failure,gui=True)
                self.assertEqual(calls,[1.8,1.2]);self.assertEqual(code,1);self.assertEqual(audits,1)
                self.assertIn('GUI_GLOBAL_CONTACT_NOT_VERIFIED',receipt['attempts'][-1]['audit']['pending'])

    def test_unknown_global_contact_mode_is_rejected_before_dispatch(self):
        plan={'policy':batch.POLICY,'mesh_sizes_mm':[1.8,1.2,.9],
              'cases':[{'id':'sample','ux':0.,'mu':.3,'preload':1000.}], 'global_contact_mode':'fallback'}
        with self.assertRaisesRegex(ValueError,'GLOBAL_CONTACT_MODE'):batch.validate_plan(plan)

    def test_solver_readback_mismatch_stops_before_next_level_or_audit(self):
        calls,code,receipt,audits=self.exercise('solver_readback')
        self.assertEqual(calls,[1.8,1.2]);self.assertEqual(code,1);self.assertEqual(audits,1)
        self.assertIn('STATIC_SOLVER_NOT_VERIFIED',receipt['attempts'][-1]['audit']['pending'])

    def test_unknown_or_automatic_solver_is_rejected_before_dispatch(self):
        plan={'policy':batch.POLICY,'mesh_sizes_mm':[1.8,1.2,.9],
              'cases':[{'id':'sample','ux':0.,'mu':.3,'preload':1000.}]}
        for value in (0,1,True,2.,'2'):
            with self.subTest(value=value),self.assertRaisesRegex(ValueError,'STATIC_SOLVER_TYPE'):
                batch.validate_plan({**plan,'solver_type':value})

    def test_unresolved_native_call_blocks_batch_before_probe_dispatch(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'output') as temporary:
            root=Path(temporary)
            batch.w.atomic(root/'output/m3_bolt_probe/native_call_pending.json',{'reason':'timeout'})
            with patch.object(batch,'ROOT',root),patch.object(batch,'run') as probe:
                with self.assertRaisesRegex(RuntimeError,'NATIVE_STATE_REQUIRES_REVIEW'):batch.main()
            probe.assert_not_called()


if __name__=='__main__':unittest.main()
