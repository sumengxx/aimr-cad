import json
import copy
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core import artifacts, artifact_geometry as ag, api_functions as api, delivery

class ArtifactTests(unittest.TestCase):
    def fixture(self,root):
        part=root/'part.sldprt';part.write_bytes(b'native batch A')
        step=root/'part.step';step.write_bytes(b'step batch A')
        report={'artifact_dir':str(root),'build_id':'batch_A','saved':str(part),
                'step':str(step),'delivery_status':'needs_review'}
        with patch.object(artifacts,'code_provenance',return_value={'git_commit':'test'}):
            delivery.write_report(report,instruction={'version':'2.0','name':'A'})
        return root/'artifact_manifest.json'

    def test_roundtrip_not_run_cannot_be_confused_with_integrity(self):
        with tempfile.TemporaryDirectory() as d:
            r=artifacts.verify_manifest(self.fixture(Path(d)))
            self.assertTrue(r['ok'])
            self.assertEqual(r['roundtrip']['status'],'not_run')
            self.assertEqual(r['scope'],'batch_file_integrity_only')

    def test_stale_or_modified_step_is_detected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=self.fixture(root)
            (root/'part.step').write_bytes(b'step batch B')
            self.assertFalse(artifacts.verify_manifest(p)['ok'])

    def test_missing_empty_and_cross_directory_artifacts_fail(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=self.fixture(root)
            (root/'part.step').unlink()
            self.assertFalse(artifacts.verify_manifest(p)['ok'])
            data=json.loads(p.read_text(encoding='utf-8'))
            data['files'][0]['path']='../outside.sldprt'
            p.write_text(json.dumps(data),encoding='utf-8')
            self.assertFalse(artifacts.verify_manifest(p)['ok'])

    def test_report_build_identity_and_instruction_binding_are_checked(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=self.fixture(root)
            data=json.loads(p.read_text(encoding='utf-8'));data['build_id']='batch_B'
            p.write_text(json.dumps(data),encoding='utf-8')
            self.assertTrue(any('identity' in e for e in artifacts.verify_manifest(p)['errors']))
            data['build_id']='batch_A';data['instruction_sha256']='wrong'
            p.write_text(json.dumps(data),encoding='utf-8')
            self.assertFalse(artifacts.verify_manifest(p)['ok'])

    def test_instruction_hash_ignores_object_key_order_but_not_values(self):
        self.assertEqual(artifacts.instruction_hash({'a':1,'b':2}),artifacts.instruction_hash({'b':2,'a':1}))
        self.assertNotEqual(artifacts.instruction_hash({'a':1}),artifacts.instruction_hash({'a':2}))

    def test_export_requires_fresh_path_and_actual_success(self):
        with tempfile.TemporaryDirectory() as d:
            for export in (api.export_step,api.export_stl):
                path=Path(d)/export.__name__
                model=SimpleNamespace(SaveAs4=lambda *args:False)
                with patch.object(api,'clear_selection'):
                    self.assertFalse(export(model,path))
                    path.write_bytes(b'old artifact'*20)
                    self.assertFalse(export(model,path))

    def state(self):
        return {'dims_mm':[10,10,10],'volume_m3':1e-6,'bodies':1,
                'surfaces':{'available':True,'complete':True,'cylinders':[
                    {'axis':[0,0,1],'origin_mm':[5,5,0],'radius_mm':2}]}}

    def test_roundtrip_geometry_checks_volume_body_envelope_and_curves(self):
        source=self.state()
        self.assertTrue(ag.compare_snapshots(source,copy.deepcopy(source))['ok'])
        variants=[('volume_m3',2e-6),('bodies',2),('dims_mm',[10,10,11])]
        for key,value in variants:
            other=copy.deepcopy(source);other[key]=value
            self.assertFalse(ag.compare_snapshots(source,other)['ok'])
        other=copy.deepcopy(source);other['surfaces']['cylinders'][0]['radius_mm']=3
        self.assertFalse(ag.compare_snapshots(source,other)['ok'])
        other=copy.deepcopy(source);other['surfaces']['cylinders'][0]['axis']=[0,.01,.99995]
        self.assertFalse(ag.compare_snapshots(source,other)['ok'])

    def test_unknown_reopen_state_is_never_passed(self):
        source=self.state();other=copy.deepcopy(source)
        other['surfaces']['complete']=False
        self.assertEqual(ag.compare_snapshots(source,other)['status'],'unverified')

    def test_high_accuracy_volume_is_not_silently_replaced_by_default(self):
        self.assertEqual(ag.compare_snapshots(self.state(),self.state(),
                         volume_key='volume_max_accuracy_m3')['status'],'unverified')

    def test_missing_requested_format_fails_even_if_other_files_are_intact(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=self.fixture(root)
            report=json.loads((root/'build_report.json').read_text(encoding='utf-8'))
            report['requested_artifact_roles']=['stl']
            with patch.object(artifacts,'code_provenance',return_value={}):
                delivery.write_report(report,instruction={'version':'2.0','name':'A'})
            self.assertFalse(artifacts.verify_manifest(p)['ok'])

    def test_old_batches_do_not_gain_invented_build_time_code_provenance(self):
        with tempfile.TemporaryDirectory() as d:
            data=json.loads(self.fixture(Path(d)).read_text(encoding='utf-8'))
            self.assertIsNone(data['code_at_build'])

    def tetra(self,path,open_mesh=False):
        a,b,c,d=(0,0,0),(10,0,0),(0,10,0),(0,0,10)
        faces=[(a,c,b),(a,b,d),(a,d,c),(b,c,d)]
        if open_mesh:faces.pop()
        body=b''.join(struct.pack('<12fH',0,0,0,*(v for p in face for v in p),0) for face in faces)
        path.write_bytes(bytes(80)+struct.pack('<I',len(faces))+body)

    def test_closed_stl_volume_units_and_winding(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'tetra.stl';self.tetra(path)
            mesh=ag.binary_stl_stats(path)
            self.assertAlmostEqual(mesh['volume_mm3'],1000/6)
            self.assertEqual(mesh['invalid_mesh_edges'],0)
            source={**self.state(),'volume_m3':(1000/6)*1e-9}
            self.assertTrue(ag.compare_stl(source,mesh)['ok'])
            source['volume_m3']*=1000
            self.assertFalse(ag.compare_stl(source,mesh)['ok'])

    def test_open_or_truncated_stl_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'tetra.stl';self.tetra(path,open_mesh=True)
            mesh=ag.binary_stl_stats(path)
            self.assertGreater(mesh['invalid_mesh_edges'],0)
            self.assertFalse(ag.compare_stl(self.state(),mesh)['ok'])
            path.write_bytes(path.read_bytes()[:-1])
            with self.assertRaises(ValueError):ag.binary_stl_stats(path)

    def test_only_numerical_zero_noise_is_canonicalized_and_real_gaps_still_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'tetra.stl';self.tetra(path)
            original=path.read_bytes()
            for offset,closed in [(4.336808689942018e-16,True),(1e-6,False)]:
                changed=bytearray(original)
                struct.pack_into('<f',changed,84+12+4,offset)
                path.write_bytes(changed)
                observed=ag.binary_stl_stats(path)
                self.assertGreater(observed['raw_invalid_mesh_edges'],0)
                self.assertEqual(observed['invalid_mesh_edges']==0,closed)
                if closed:
                    self.assertLessEqual(observed['maximum_zero_coordinate_noise_mm'],1e-12)

if __name__=='__main__':unittest.main()
