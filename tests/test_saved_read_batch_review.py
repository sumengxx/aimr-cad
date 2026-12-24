"""Finite coverage and GUI completion gates, without native apps."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tools')]
import m3_saved_read_batch_review as batch


class SavedReadBatchTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=ROOT/'output');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.base=self.root/'output/m3_bolt_probe'

    def evidence(self,name,case='negative_displacement',completed=True):
        path=self.base/name/'evidence.json'
        forces=[0.]*16;forces[3]=.0029446;forces[7]=1000.;forces[11]=2.1246e-5
        data={'stage':'completed' if completed else 'solve','connector_forces':forces if completed else [],
              'bolt_name':'bolt-test','artifacts':{}}
        batch.w.atomic(path,data)
        return path,{'path':str(path),'sha256':batch.w.sha(path),'exit_code':0 if completed else 1,'case':case,'mesh_mm':2.5}

    def test_freezes_finite_successful_sources_and_keeps_failed_source_excluded(self):
        a,row=self.evidence('a');b,failed=self.evidence('failed',completed=False)
        source=self.base/'batches/source/batch.json'
        batch.w.atomic(source,{'attempts':[row,failed],'numerical_status':'failed'})
        with patch.object(batch,'ROOT',self.root):folder=batch.create(source)
        plan=batch.w.read(folder/'plan.json')
        self.assertEqual(len(plan['rows']),1);self.assertEqual(len(plan['excluded']),1)
        self.assertEqual(plan['source_numerical_status'],'failed');self.assertFalse(plan['solver_allowed'])

    def gui_case(self):
        ep,_=self.evidence('source');case=self.base/'association_review/test';copy=case/'input_copy'
        copy.mkdir(parents=True);(copy/'file').write_bytes(b'original')
        batch.w.atomic(case/'plan.json',{'evidence':str(ep),'evidence_sha256':batch.w.sha(ep),'copy_initial_hashes':{'file':batch.w.sha(copy/'file')}})
        text='算例名称:M3_bolt_probe\n类型,合力,接头\n抗剪力 (N),0.0029446,bolt-test\n轴心力 (N),1000,bolt-test\n折弯动量 (N.m),2.1246e-05,bolt-test\n扭矩 (N.m),0,bolt-test\n'
        (case/'gui_connector_resultants.csv').write_bytes(text.encode('gb18030'))
        return case

    def test_generic_small_force_fault_control_and_normal_completion_required(self):
        case=self.gui_case()
        with patch.object(batch,'ROOT',self.root):
            with self.assertRaisesRegex(ValueError,'NORMAL_GUI_COMPLETION_REQUIRED'):batch.verify_gui(case,False)
            self.assertFalse((case/'finish.request').exists())
            (self.root/'tools').mkdir();(self.root/'tools/verify_m3_gui_connector_csv.py').write_bytes((ROOT/'tools/verify_m3_gui_connector_csv.py').read_bytes())
            result=batch.verify_gui(case,True)
        self.assertTrue(all(result['controls'].values()));self.assertTrue((case/'finish.request').exists())
        self.assertFalse(result['full_connector_vector_verified'])

    def test_changed_copy_never_signals_gui_completion(self):
        case=self.gui_case();(case/'input_copy/file').write_bytes(b'changed')
        with patch.object(batch,'ROOT',self.root),self.assertRaisesRegex(ValueError,'COPY_CHANGED'):
            batch.verify_gui(case,True)
        self.assertFalse((case/'finish.request').exists())


if __name__=='__main__':unittest.main()
