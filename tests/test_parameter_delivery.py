import hashlib,json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core.parameter_delivery import verify_zip
from drawing.session import DrawingSession
from drawing.parameter_drawing import read_dimension

class DeliveryTests(unittest.TestCase):
    def archive(self,root,*,extra=False,changed=False,path='part.sldprt'):
        payload=b'native';manifest={'schema_version':1,'kind':'parameter_workflow','files':[
            {'path':path,'sha256':hashlib.sha256(payload).hexdigest(),'bytes':len(payload)}]}
        target=root/'fixture.zip'
        with ZipFile(target,'w') as archive:
            archive.writestr('p4_manifest.json',json.dumps(manifest));archive.writestr(path,b'changed' if changed else payload)
            if extra:archive.writestr('foreign.step',b'other batch')
        return target
    def test_archive_exact_members_hashes_and_expected_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            path=self.archive(Path(d));self.assertTrue(verify_zip(path)['ok'])
            with self.assertRaisesRegex(ValueError,'Manifest'):verify_zip(path,'wrong')
            with self.assertRaisesRegex(ValueError,'changed'):verify_zip(self.archive(Path(d),changed=True))
            with self.assertRaisesRegex(ValueError,'Unexpected'):verify_zip(self.archive(Path(d),extra=True))
    def test_archive_traversal_and_absolute_paths_are_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            for path in ('../escape.sldprt','C:/foreign.sldprt','/foreign.sldprt','folder\\foreign.sldprt'):
                with self.assertRaisesRegex(ValueError,'Unsafe'):verify_zip(self.archive(Path(d),path=path))
    def test_close_only_owned_documents_and_restore_user_document(self):
        s=DrawingSession.__new__(DrawingSession);s.app=Mock();a=Mock();a.GetTitle.return_value='owned drawing';b=Mock();b.GetTitle.return_value='owned part'
        s._owned=[a,b];s._original_title='user document';s.close()
        self.assertEqual([c.args[0] for c in s.app.CloseDoc.call_args_list],['owned part','owned drawing'])
        s.app.CloseAllDocuments.assert_not_called();s.app.ActivateDoc2.assert_called_once_with('user document',False,0)
        s.close();self.assertEqual(s.app.CloseDoc.call_count,2)
    def test_false_save_result_cannot_accept_existing_file(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'old.pdf';path.write_bytes(b'old')
            s=DrawingSession.__new__(DrawingSession);s.model=Mock();s.model.SaveAs4.return_value=False
            self.assertFalse(s.save(path)[0]);self.assertFalse(s.export_pdf(path)[0])
    def test_missing_new_output_cannot_pass_even_when_com_returns_true(self):
        with tempfile.TemporaryDirectory() as d:
            s=DrawingSession.__new__(DrawingSession);s.model=Mock();s.model.SaveAs4.return_value=True
            self.assertFalse(s.save(Path(d)/'missing.slddrw')[0])
if __name__=='__main__':unittest.main()
