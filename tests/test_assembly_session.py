"""Reject COM false success and preserve pre-existing user documents."""
import sys,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from assembly import session as module

class AssemblySessionTests(unittest.TestCase):
    def test_existing_session_is_reused_without_dispatching_another_app(self):
        app=Mock();app.ActiveDoc=None;base=SimpleNamespace(app=app)
        with patch.object(module,'SWSession') as constructor,patch.object(module,'cast',side_effect=lambda o,t:o):
            session=module.AssemblySession(base_session=base)
        constructor.assert_not_called();self.assertIs(session.app,app);self.assertIs(session._base,base)

    def make(self):
        s=module.AssemblySession.__new__(module.AssemblySession);s.model=Mock();s.app=Mock();s.assembly=Mock();s.mate_features=[];s._owned=[];s._original_title='user document';return s

    def test_unknown_component_insertion_never_retries_another_interface(self):
        s=self.make();s.app.GetOpenDocumentByName.return_value=object()
        s.assembly.AddComponent4.side_effect=RuntimeError('COM state unknown')
        with self.assertRaisesRegex(RuntimeError,'COM state unknown'):
            s.add_component('fixture.sldprt')
        self.assertEqual(s.assembly.AddComponent4.call_count,1)
        s.assembly.AddComponent.assert_not_called()

    def test_component_origin_is_explicitly_set_and_read_back_instead_of_bbox_center(self):
        s=self.make();s.app.GetOpenDocumentByName.return_value=object()
        component=SimpleNamespace(IsFixed=lambda:False,Transform2=None)
        s.assembly.AddComponent4.return_value=component
        s.app.GetMathUtility.return_value=SimpleNamespace(CreateTransform=lambda data:SimpleNamespace(ArrayData=data))
        fake_pythoncom=SimpleNamespace(VT_ARRAY=1,VT_R8=2)
        fake_client=SimpleNamespace(VARIANT=lambda _,data:data)
        with patch.dict(sys.modules,{'pythoncom':fake_pythoncom,'win32com.client':fake_client}), \
                patch.object(module,'cast',side_effect=lambda o,t:o):
            actual=s.add_component('fixture.sldprt',[10,20,30])
        self.assertEqual(actual.Transform2.ArrayData[9:12],[.01,.02,.03])

    def test_unknown_mate_creation_never_retries_another_interface(self):
        s=self.make();s.assembly.AddMate4.side_effect=RuntimeError('COM state unknown')
        entity=SimpleNamespace(Select4=lambda *_:True)
        with patch.object(module,'cast',side_effect=lambda o,t:o),self.assertRaisesRegex(RuntimeError,'COM state unknown'):
            s.add_mate('coincident',entity,entity)
        self.assertEqual(s.assembly.AddMate4.call_count,1)
        s.assembly.AddMate3.assert_not_called()

    def test_unknown_close_failure_stops_further_document_operations(self):
        s=self.make();s._owned=[Mock(),Mock()];s.app.CloseDoc.side_effect=RuntimeError('COM state unknown')
        with self.assertRaisesRegex(RuntimeError,'COM state unknown'):
            s.close()
        self.assertEqual(s.app.CloseDoc.call_count,1)
        s.app.ActivateDoc2.assert_not_called()
    def test_false_or_null_save_never_counts_as_success(self):
        for raw in (False,None,(False,0,0),(None,0,0)):
            s=self.make();s.model.SaveAs4.return_value=raw
            with patch.object(Path,'is_file',return_value=True),patch.object(Path,'stat',return_value=SimpleNamespace(st_size=100)):
                self.assertFalse(s.save('output/fixture.sldasm')[0])
    def test_success_flag_without_file_is_rejected(self):
        s=self.make();s.model.SaveAs4.return_value=(True,0,0)
        with patch.object(Path,'is_file',return_value=False):self.assertFalse(s.save('output/fixture.sldasm')[0])
    def test_null_mate_in_success_tuple_is_rejected(self):
        s=self.make();s.assembly.AddMate4.return_value=(None,1);edge=SimpleNamespace(Select4=lambda *_:True)
        with patch.object(module,'cast',side_effect=lambda o,t:o),self.assertRaises(RuntimeError):s.add_mate('concentric',edge,edge)
        self.assertEqual(s.mate_features,[])
    def test_nonzero_mate_status_is_rejected(self):
        s=self.make();s.assembly.AddMate4.return_value=(object(),5);edge=SimpleNamespace(Select4=lambda *_:True)
        with patch.object(module,'cast',side_effect=lambda o,t:o),self.assertRaises(RuntimeError):s.add_mate('coincident',edge,edge)
        self.assertEqual(s.mate_features,[])
    def test_zero_is_unknown_error_and_one_is_success(self):
        s=self.make();mate=object();edge=SimpleNamespace(Select4=lambda *_:True)
        with patch.object(module,'cast',side_effect=lambda o,t:o):
            s.assembly.AddMate4.return_value=(mate,0)
            with self.assertRaises(RuntimeError):s.add_mate('concentric',edge,edge)
            s.assembly.AddMate4.return_value=(mate,1);self.assertIs(s.add_mate('concentric',edge,edge),mate)
    def test_fix_requires_actual_readback(self):
        s=self.make();comp=SimpleNamespace(Select4=lambda *_:True,IsFixed=lambda:False)
        with patch.object(module,'cast',side_effect=lambda o,t:o):self.assertFalse(s.fix_component(comp))
    def test_parallel_uses_native_axis_orientation_mate(self):
        s=self.make();mate=object();s.assembly.AddMate4.return_value=(mate,1);edge=SimpleNamespace(Select4=lambda *_:True)
        with patch.object(module,'cast',side_effect=lambda o,t:o):self.assertIs(s.add_mate('parallel',edge,edge),mate)
        self.assertEqual(s.assembly.AddMate4.call_args.args[0],3)
    def test_close_only_documents_owned_by_this_session(self):
        s=self.make();s._owned=[SimpleNamespace(GetTitle=lambda:'own assembly'),SimpleNamespace(GetTitle=lambda:'own part')];s.close()
        self.assertEqual([c.args[0] for c in s.app.CloseDoc.call_args_list],['own part','own assembly'])
        s.app.CloseAllDocuments.assert_not_called();s.app.ActivateDoc2.assert_called_with('user document',False,0)

if __name__=='__main__':unittest.main(verbosity=2)
