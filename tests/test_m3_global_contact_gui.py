"""A GUI confirmation cannot advance another operation or replace actual readback."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
from core import workflow_runner as w
import m3_global_contact_gui as gui
from probe_m3_bolt_live import verify_global_contact_readback
import probe_m3_bolt_live as probe


class GlobalContactGuiTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory(dir=ROOT/'output');self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name);self.folder=self.root/'output/m3_bolt_probe/attempt'
        self.folder.mkdir(parents=True)
        self.binding=gui.gui_binding(self.folder,1234,self.folder/'bolt.sldasm','owned study',1,'a'*64)
        w.atomic(self.root/gui.PENDING,{'token':self.folder.name,'review':str(self.folder)})
        self.advanced=False

    def confirm(self,mutation=None):
        self.assertFalse(self.advanced)
        request=w.read(self.folder/gui.REQUEST)
        (self.folder/gui.TREE).write_text('全局交互 (-空闲-)',encoding='utf-8')
        receipt={'binding':request['binding'].copy(),'nonce':request['nonce'],
                 'request_sha256':w.sha(self.folder/gui.REQUEST),'dialog_closed':True,
                 'setting_committed':True,'gui_tree_sha256':w.sha(self.folder/gui.TREE)}
        if mutation:mutation(request,receipt)
        w.atomic(self.folder/gui.CONFIRMATION,receipt)

    def wait(self,mutation=None):
        with patch.object(gui.time,'sleep',side_effect=lambda _:self.confirm(mutation)) as sleep:
            result=gui.wait_for_global_contact_gui(self.root,self.folder,self.binding)
        self.advanced=True
        self.assertEqual(sleep.call_count,1)
        return result

    def test_wait_blocks_until_matching_gui_commit_and_keeps_native_guard(self):
        result=self.wait()
        self.assertEqual(result['binding'],self.binding)
        self.assertEqual(result['confirmation_sha256'],w.sha(self.folder/gui.CONFIRMATION))
        self.assertTrue((self.root/gui.PENDING).exists())
        self.assertTrue(verify_global_contact_readback([{'GlobalContact2':True,'ContactComponentType':1}],1)['verified'])

    def test_gui_confirmation_cannot_override_actual_bonded_readback(self):
        self.wait()
        with self.assertRaisesRegex(RuntimeError,'GLOBAL_CONTACT_READBACK_MISMATCH'):
            verify_global_contact_readback([{'GlobalContact2':True,'ContactComponentType':0}],1)

    def test_stale_request_or_nonce_never_releases_wait(self):
        for key in ('nonce','request_sha256'):
            with self.subTest(key=key):
                if (self.folder/gui.REQUEST).exists():self.setUp()
                with self.assertRaisesRegex(RuntimeError,'GLOBAL_CONTACT_GUI_CONFIRMATION'):
                    self.wait(lambda q,r:r.update({key:'other operation'}))
                self.assertFalse(self.advanced)

    def test_each_identity_field_is_bound(self):
        for key,value in [('native_pid',4321),('document','other.sldasm'),('study','other study'),
                          ('sources_digest','changed source'),('requested_type',0),('operation_token','other')]:
            with self.subTest(key=key):
                if (self.folder/gui.REQUEST).exists():self.setUp()
                with self.assertRaisesRegex(RuntimeError,'GLOBAL_CONTACT_GUI_CONFIRMATION'):
                    self.wait(lambda q,r:r['binding'].update({key:value}))
                self.assertFalse(self.advanced)

    def test_open_dialog_or_uncommitted_setting_is_rejected(self):
        for key in ('dialog_closed','setting_committed'):
            with self.subTest(key=key):
                if (self.folder/gui.REQUEST).exists():self.setUp()
                with self.assertRaisesRegex(RuntimeError,'GLOBAL_CONTACT_GUI_CONFIRMATION'):
                    self.wait(lambda q,r:r.update({key:False}))

    def test_changed_gui_tree_or_wrong_label_is_rejected(self):
        def wrong_label(q,r):
            (self.folder/gui.TREE).write_text('全局交互 (-接合-)',encoding='utf-8')
            r['gui_tree_sha256']=w.sha(self.folder/gui.TREE)
        for mutation in (lambda q,r:r.update(gui_tree_sha256='changed'),wrong_label):
            if (self.folder/gui.REQUEST).exists():self.setUp()
            with self.assertRaisesRegex(RuntimeError,'GLOBAL_CONTACT_GUI_CONFIRMATION'):self.wait(mutation)

    def test_changed_request_file_is_rejected(self):
        def change(q,r):q['nonce']='changed';w.atomic(self.folder/gui.REQUEST,q)
        with self.assertRaisesRegex(RuntimeError,'GLOBAL_CONTACT_GUI_CONFIRMATION'):self.wait(change)

    def test_guard_owner_is_checked_before_request_and_after_gui(self):
        w.atomic(self.root/gui.PENDING,{'token':'other','review':str(self.folder)})
        with self.assertRaisesRegex(RuntimeError,'GUARD_OWNER'):self.wait()
        self.assertFalse((self.folder/gui.REQUEST).exists())
        w.atomic(self.root/gui.PENDING,{'token':self.folder.name,'review':str(self.folder)})
        with self.assertRaisesRegex(RuntimeError,'GUARD_OWNER'):
            self.wait(lambda q,r:w.atomic(self.root/gui.PENDING,{'token':'other','review':str(self.folder)}))

    def test_timeout_and_preexisting_confirmation_do_not_clear_guard(self):
        with patch.object(gui.time,'monotonic',side_effect=[0,1201]):
            with self.assertRaisesRegex(TimeoutError,'REVIEW_REQUIRED'):
                gui.wait_for_global_contact_gui(self.root,self.folder,self.binding)
        self.assertTrue((self.root/gui.PENDING).exists())
        with self.assertRaisesRegex(RuntimeError,'CHECKPOINT_ALREADY_USED'):self.wait()
        self.assertFalse(self.advanced)

    def test_invalid_pid_or_enum_cannot_create_a_checkpoint_binding(self):
        for pid,requested in ((None,1),(False,1),(0,1),(1234,True),(1234,2)):
            with self.subTest(pid=pid,requested=requested),self.assertRaises(ValueError):
                gui.gui_binding(self.folder,pid,self.folder/'bolt.sldasm','study',requested,'a'*64)

    def configure(self,changed=None,actual=1):
        native=self.folder/'bolt.sldasm';sources={'frozen':'source'}
        doc=SimpleNamespace(GetPathName=lambda:str(native))
        app=SimpleNamespace(ActiveDoc=doc,GetProcessID=lambda:1234)
        study=SimpleNamespace(Name='study',ContactManager=object())
        manager=SimpleNamespace(ActiveStudy=0,GetStudy=lambda i:study)
        if changed=='pid':app.GetProcessID=lambda:4321
        if changed=='document':doc.GetPathName=lambda:str(self.folder/'other.sldasm')
        if changed=='study':manager.GetStudy=lambda i:SimpleNamespace(Name='other study')
        rows=[{'GlobalContact2':True,'ContactComponentType':actual}]
        with patch.object(probe,'wait_for_global_contact_gui',return_value={'bound':True}),\
             patch.object(probe,'source_manifest',return_value={'changed':'source'} if changed=='sources' else sources),\
             patch.object(probe,'cast',side_effect=lambda obj,iface:obj),\
             patch.object(probe.sim,'cast',side_effect=lambda obj,iface:obj),\
             patch.object(probe,'read_global_contact_objects',return_value=rows) as readback:
            result=probe.configure_global_contact_gui(self.root,self.folder,SimpleNamespace(app=app),manager,study,native,1,1234,sources)
        return result,readback.call_count

    def test_probe_rechecks_session_and_sources_after_gui_before_actual_readback(self):
        for changed in ('pid','document','study','sources'):
            with self.subTest(changed=changed),self.assertRaises(RuntimeError):self.configure(changed=changed)

    def test_probe_gui_path_still_requires_actual_free_contact(self):
        with self.assertRaisesRegex(RuntimeError,'GLOBAL_CONTACT_READBACK_MISMATCH'):self.configure(actual=0)
        result,reads=self.configure(actual=1)
        self.assertEqual(reads,1);self.assertTrue(result['verification']['verified'])

    def test_component_mode_dispatch_accepts_two_explicit_free_contacts(self):
        rows=[{'index':0,'name':'a','type':1,'option':0,'global':False,'state':0},
              {'index':1,'name':'b','type':1,'option':0,'global':False,'state':0}]
        self.assertTrue(probe.verify_contact_readback(rows,1,'component')['verified'])
        with self.assertRaisesRegex(RuntimeError,'COMPONENT_CONTACT_COUNT'):
            probe.verify_contact_readback(rows[:1],1,'component')

    def test_api_mode_still_requires_actual_global_object(self):
        rows=[{'GlobalContact2':True,'ContactComponentType':1}]
        self.assertTrue(probe.verify_contact_readback(rows,1,'api')['verified'])
        with self.assertRaisesRegex(RuntimeError,'GLOBAL_CONTACT_READBACK_MISMATCH'):
            probe.verify_contact_readback([{'GlobalContact2':True,'ContactComponentType':0}],1,'api')
        with self.assertRaisesRegex(RuntimeError,'GLOBAL_CONTACT_READBACK_MISSING'):
            probe.verify_contact_readback([{'GlobalContact2':False,'ContactComponentType':1}],1,'api')


if __name__=='__main__':unittest.main()
