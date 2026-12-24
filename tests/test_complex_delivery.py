import hashlib,json,sys,tempfile,unittest
from pathlib import Path
from zipfile import ZipFile
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from core.complex_delivery import verify_pack

class PackTests(unittest.TestCase):
    def archive(self,root,*,changed=False,extra=False,promote=False):
        raw=b'evidence';manifest={'scope':'P5 fixture capability evidence, not customer-product design acceptance','original_pump_status':'accepted' if promote else 'failed',
                'files':[{'path':'index.html','bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}]}
        data=json.dumps(manifest).encode();path=root/'pack.zip'
        with ZipFile(path,'w') as z:
            z.writestr('manifest.json',data);z.writestr('index.html',b'changed' if changed else raw)
            if extra:z.writestr('extra.txt',b'extra')
        return path,hashlib.sha256(data).hexdigest()
    def test_exact_members_and_failed_pump_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            p,h=self.archive(Path(directory));self.assertTrue(verify_pack(p,h)['ok'])
    def test_modified_evidence_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            p,h=self.archive(Path(directory),changed=True)
            with self.assertRaises(ValueError):verify_pack(p,h)
    def test_unexpected_member_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            p,h=self.archive(Path(directory),extra=True)
            with self.assertRaises(ValueError):verify_pack(p,h)
    def test_undefined_customer_product_cannot_be_promoted(self):
        with tempfile.TemporaryDirectory() as directory:
            p,h=self.archive(Path(directory),promote=True)
            with self.assertRaises(ValueError):verify_pack(p,h)
    def test_link_must_exist_after_extraction_not_only_beside_zip(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);raw=b'<a href="pack.zip">download</a>'
            manifest={'scope':'P5 fixture capability evidence, not customer-product design acceptance','original_pump_status':'failed','files':[{'path':'index.html','bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}]}
            data=json.dumps(manifest).encode();path=root/'pack.zip'
            with ZipFile(path,'w') as z:z.writestr('manifest.json',data);z.writestr('index.html',raw)
            with self.assertRaisesRegex(ValueError,'extracted HTML'):verify_pack(path,hashlib.sha256(data).hexdigest())

if __name__=='__main__':unittest.main(verbosity=2)
