"""Test timeout quarantine without a COM connection or a native process."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
import review_m3_saved_connector_once as review
from m3_native_guard import PENDING,require_clear,mark_pending


class NativeGuardTests(unittest.TestCase):
    def supervise(self,state,timeout=False,code=1):
        with tempfile.TemporaryDirectory(dir=ROOT/'output') as temporary:
            root=Path(temporary);out=root/'review';out.mkdir()
            ep=root/'source/evidence.json';review.w.atomic(ep,{'artifacts':{}})
            review.w.atomic(out/'worker.json',state)
            child=Mock(pid=12345)
            child.wait.side_effect=[review.subprocess.TimeoutExpired('owned worker',40),0] if timeout else [code]
            with patch.object(review,'ROOT',root),patch.object(review.subprocess,'Popen',return_value=child) as launch:
                result=review.supervise(ep,out,40)
            launch.assert_called_once()
            pending=review.w.read(root/PENDING) if (root/PENDING).exists() else None
            return result,pending,child

    def test_timeout_stops_only_owned_client_and_blocks_next_native_call(self):
        result,pending,child=self.supervise({'stage':'connector_forces','opened_by_us':True,'native_pid':456},True)
        child.terminate.assert_called_once()
        self.assertFalse(result['ok']);self.assertFalse(result['parent_com_cleanup'])
        self.assertFalse(pending['server_call_cancelled']);self.assertEqual(pending['native_pid'],456)

    def test_rpc_error_after_open_is_quarantined_without_parent_cleanup(self):
        result,pending,child=self.supervise({'stage':'error','failed_stage':'connector_forces','opened_by_us':True,'error':'RPC failed'})
        child.terminate.assert_not_called();self.assertIsNotNone(pending)
        self.assertFalse(result['parent_com_cleanup']);self.assertFalse(result['ok'])

    def test_open_failure_is_not_assumed_to_have_cancelled_server(self):
        result,pending,_=self.supervise({'stage':'error','failed_stage':'open_requested','error':'RPC failed'})
        self.assertIsNotNone(pending);self.assertFalse(result['ok'])

    def test_preflight_other_documents_does_not_claim_native_pending_call(self):
        result,pending,_=self.supervise({'stage':'error','failed_stage':'attach','error':'OTHER_DOCUMENTS_OPEN'})
        self.assertIsNone(pending);self.assertFalse(result['ok'])

    def test_success_requires_complete_equal_vector_and_no_quarantine(self):
        result,pending,_=self.supervise({'stage':'completed','exact_equal':True},code=0)
        self.assertTrue(result['ok']);self.assertIsNone(pending)

    def test_first_pending_record_cannot_be_overwritten_or_ignored(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'output') as temporary:
            root=Path(temporary);mark_pending(root,{'first':True})
            with self.assertRaises(FileExistsError):mark_pending(root,{'first':False})
            with self.assertRaisesRegex(RuntimeError,'NATIVE_STATE_REQUIRES_REVIEW'):require_clear(root)
            self.assertEqual(review.w.read(root/PENDING),{'first':True})


class GuiLoadedReadTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=ROOT/'output');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.case=self.root/'output/m3_bolt_probe/association_review/test'
        self.copy=self.case/'input_copy';self.copy.mkdir(parents=True)
        self.ep=self.root/'output/m3_bolt_probe/source/evidence.json'
        forces=[0.]*16;forces[3]=10.;forces[7]=20.;forces[11]=2.
        review.w.atomic(self.ep,{'connector_forces':forces,'bolt_name':'bolt-test','artifacts':{}})
        self.csv=self.case/'gui_connector_resultants.csv'
        self.csv.write_bytes(('算例名称:M3_bolt_probe\n类型,合力,接头\n'
            '抗剪力 (N),10,bolt-test\n轴心力 (N),20,bolt-test\n'
            '折弯动量 (N.m),2,bolt-test\n扭矩 (N.m),0,bolt-test\n').encode('gb18030'))
        self.files={}
        for name in ('bolt.SLDASM','lower.sldprt','upper.sldprt','bolt-M3_bolt_probe.CWR'):
            (self.copy/name).write_bytes(name.encode('ascii'));self.files[name]=review.w.sha(self.copy/name)
        review.w.atomic(self.case/'plan.json',{'evidence':str(self.ep),'evidence_sha256':review.w.sha(self.ep),'copy_initial_hashes':self.files})
        self.state={'stage':'gui_finished','source_hashes_unchanged':True,'native_pid':456}
        review.w.atomic(self.case/'session.json',self.state)
        self.proof={'ok':True,'evidence_sha256':review.w.sha(self.ep),'csv_sha256':review.w.sha(self.csv)}
        review.w.atomic(self.case/'csv_verification.json',self.proof)

    def test_finished_export_binds_exact_copy_and_pid(self):
        with patch.object(review,'ROOT',self.root):bound=review.validate_association(self.ep,self.case)
        self.assertEqual(bound['native_pid'],456);self.assertEqual(Path(bound['model']),self.copy/'bolt.SLDASM')

    def test_unfinished_gui_or_changed_copy_is_rejected_before_native_dispatch(self):
        with patch.object(review,'ROOT',self.root):
            self.state['stage']='ready_for_gui';review.w.atomic(self.case/'session.json',self.state)
            with self.assertRaisesRegex(ValueError,'GUI_NOT_SUCCESSFULLY_FINISHED'):
                review.validate_association(self.ep,self.case)
            self.state['stage']='gui_finished';review.w.atomic(self.case/'session.json',self.state)
            (self.copy/'bolt.SLDASM').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'GUI_COPY_CHANGED'):
                review.validate_association(self.ep,self.case)

    def test_modified_export_is_rejected_even_if_hash_receipt_is_updated(self):
        self.csv.write_bytes(self.csv.read_bytes().replace(b'10,bolt-test',b'15,bolt-test'))
        self.proof['csv_sha256']=review.w.sha(self.csv);review.w.atomic(self.case/'csv_verification.json',self.proof)
        with patch.object(review,'ROOT',self.root),self.assertRaisesRegex(ValueError,'GUI_RESULTANT_DIFFERS'):
            review.validate_association(self.ep,self.case)

    def test_guard_is_reserved_before_dispatch_and_retained_for_null_result(self):
        out=self.root/'review';out.mkdir()
        review.w.atomic(out/'worker.json',{'stage':'error','failed_stage':'connector_returned',
            'preopened_gui_copy':True,'native_call_returned':True,'returned_object_is_null':True})
        child=Mock(pid=12345);child.wait.return_value=1
        def launch(*args,**kwargs):
            self.assertEqual(review.w.read(self.root/PENDING)['reason'],'AFTER_GUI_READ_REQUIRES_REVIEW')
            self.assertIn('--association',args[0]);return child
        with patch.object(review,'ROOT',self.root),patch.object(review.subprocess,'Popen',side_effect=launch) as start:
            result=review.supervise(self.ep,out,40,self.case)
        start.assert_called_once();child.terminate.assert_not_called()
        self.assertFalse(result['ok']);self.assertTrue((self.root/PENDING).exists())
        self.assertFalse(result['parent_com_cleanup'])


if __name__=='__main__':unittest.main()
