import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from core import artifacts,checkpoints as cp,compiler
import test_checkpoints as fixture


class AdoptionTests(unittest.TestCase):
    def setup_bundle(self,directory):
        f=fixture.CheckpointTests();f.setUp()
        path=Path(f.fixture(directory)['manifest']);parent=f.load(path)
        target=copy.deepcopy(f.instruction);target['review_reasons']=['Explicit new target scope after qualification']
        provenance=dict(runtime_source_sha256='qualified-current-source')
        receipt=dict(version=1,qualified=True,source_native=str(parent['native']),native_sha256=artifacts.sha256_file(parent['native']),
            target_instruction_sha256=artifacts.instruction_hash(target),prefix_sha256=parent['manifest']['completed_features_sha256'],
            current_runtime_sha256=provenance['runtime_source_sha256'],historical_runtime_sha256=f.provenance['runtime_source_sha256'],
            parent_checkpoint=str(path),parent_checkpoint_sha256=artifacts.sha256_file(path),
            input_bindings={str(p):artifacts.sha256_file(p) for p in [path,parent['native'],*(path.parent/r['path'] for r in parent['manifest']['files'].values())]},
            facts={k:True for k in ['parent_geometry_matches','baseline_requirements_passed','native_feature_ids_retained','sketch_geometry_retained','all_sketches_fully_defined','closed_without_saving']})
        return f,parent,target,provenance,receipt

    def adopt(self,directory,values):
        f,parent,target,provenance,receipt=values
        return cp.write_adopted_checkpoint(Path(directory)/'adopted',parent,target,compiler.compile_plan(target),provenance,parent['native'],f.state,receipt)

    def test_qualified_lineage_does_not_relax_original_global_or_runtime_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            values=self.setup_bundle(directory);f,parent,target,provenance,receipt=values
            with self.assertRaises(ValueError):f.load(parent['manifest_path'],target)
            path=self.adopt(directory,values)
            bundle=cp.load_checkpoint(path,target,compiler.compile_plan(target),provenance)
            self.assertEqual(bundle['manifest']['version'],2)
            self.assertEqual(bundle['adoption']['parent_checkpoint_sha256'],artifacts.sha256_file(parent['manifest_path']))
            self.assertEqual(artifacts.sha256_file(bundle['native']),artifacts.sha256_file(parent['native']))
            with self.assertRaisesRegex(ValueError,'Runtime source changed'):cp.load_checkpoint(path,target,compiler.compile_plan(target),f.provenance)

    def test_missing_false_or_rebound_qualification_is_rejected_before_copy(self):
        for key in ['all_sketches_fully_defined','native_sha256','source_native','prefix_sha256','parent_context_binding']:
            with tempfile.TemporaryDirectory() as directory:
                values=self.setup_bundle(directory);receipt=values[-1]
                if key=='parent_context_binding':receipt['input_bindings'].pop(str(Path(values[1]['manifest_path']).parent/'context.json'))
                elif key in receipt['facts']:receipt['facts'][key]=False
                else:receipt[key]='wrong-binding'
                with self.assertRaises(ValueError):self.adopt(directory,values)
                self.assertFalse((Path(directory)/'adopted').exists())

    def test_modified_parent_lineage_blocks_an_otherwise_intact_adopted_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            values=self.setup_bundle(directory);path=self.adopt(directory,values)
            Path(values[1]['manifest_path']).write_text('{}',encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'lineage changed'):cp.load_checkpoint(path,values[2],compiler.compile_plan(values[2]),values[3])

    def test_upstream_change_or_changed_geometry_cannot_be_adopted(self):
        for key in ['prefix','geometry']:
            with tempfile.TemporaryDirectory() as directory:
                values=self.setup_bundle(directory)
                if key=='prefix':values[2]['features'][0]['depth']=12
                else:values[0].state['volume_m3']*=2
                with self.assertRaises(ValueError):self.adopt(directory,values)

    def test_missing_or_corrupted_adoption_record_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            values=self.setup_bundle(directory);path=self.adopt(directory,values)
            (path.parent/'adoption.json').write_text('{}',encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'changed or missing: adoption'):cp.load_checkpoint(path,values[2],compiler.compile_plan(values[2]),values[3])

    def test_new_checkpoint_uses_measured_volume_instead_of_stale_tracker(self):
        with tempfile.TemporaryDirectory() as directory:
            f=fixture.CheckpointTests();f.setUp();f.state['volume_m3']=3e-6
            path=Path(f.fixture(directory)['manifest'])
            self.assertEqual(json.loads((path.parent/'context.json').read_text())['prev_vol'],3e-6)

    def test_historical_stale_volume_is_migrated_only_with_matching_execution_evidence(self):
        for evidence_ok in [True,False]:
            with tempfile.TemporaryDirectory() as directory:
                values=self.setup_bundle(directory);f,parent,target,provenance,receipt=values
                context=parent['context'];context['prev_vol']=5e-6
                context['records'][-1]['state_after']={k:f.state[k] for k in ['volume_m3','bodies','dims_mm']}
                if not evidence_ok:context['records'][-1]['state_after']['volume_m3']=6e-6
                path=Path(parent['manifest_path']);member=path.parent/'context.json';member.write_text(json.dumps(context),encoding='utf-8')
                parent['manifest']['files']['context']['sha256']=artifacts.sha256_file(member)
                path.write_text(json.dumps(parent['manifest']),encoding='utf-8')
                receipt['input_bindings'][str(member)]=artifacts.sha256_file(member)
                receipt['input_bindings'][str(path)]=receipt['parent_checkpoint_sha256']=artifacts.sha256_file(path)
                if not evidence_ok:
                    with self.assertRaisesRegex(ValueError,'matching successful prefix'):self.adopt(directory,values)
                else:
                    adopted=self.adopt(directory,values);loaded=cp.load_checkpoint(adopted,target,compiler.compile_plan(target),provenance)
                    self.assertEqual(loaded['context']['prev_vol'],4e-6)
                    self.assertEqual(loaded['adoption']['context_migration']['before'],5e-6)
                    self.assertEqual(json.loads(member.read_text())['prev_vol'],5e-6)

    @unittest.skipUnless(sys.platform=='win32','Windows path identity regression')
    def test_windows_extension_case_keeps_identity_but_conflicting_hashes_are_rejected(self):
        for conflict in [False,True]:
            with tempfile.TemporaryDirectory() as directory:
                values=self.setup_bundle(directory);receipt=values[-1]
                source=receipt['source_native'];alias=str(Path(source).with_suffix('.SLDPRT'))
                if conflict:
                    receipt['input_bindings'][alias]='0'*64
                    with self.assertRaisesRegex(ValueError,'Conflicting'):self.adopt(directory,values)
                else:
                    receipt['input_bindings'][alias]=receipt['input_bindings'].pop(source)
                    path=self.adopt(directory,values)
                    cp.load_checkpoint(path,values[2],compiler.compile_plan(values[2]),values[3])

    def test_requalified_small_volume_shift_uses_bound_parent_record_without_changing_gate(self):
        for correct_record in [True,False]:
            with tempfile.TemporaryDirectory() as directory:
                values=self.setup_bundle(directory);f,parent,target,provenance,receipt=values
                old_volume=parent['geometry']['volume_m3']
                parent['context']['records'][-1]['state_after']={k:parent['geometry'][k] for k in ['volume_m3','bodies','dims_mm']}
                if not correct_record:parent['context']['records'][-1]['state_after']['volume_m3']*=2
                member=Path(parent['manifest_path']).parent/'context.json'
                member.write_text(json.dumps(parent['context']),encoding='utf-8')
                parent['manifest']['files']['context']['sha256']=artifacts.sha256_file(member)
                path=Path(parent['manifest_path']);path.write_text(json.dumps(parent['manifest']),encoding='utf-8')
                receipt['input_bindings'][str(member)]=artifacts.sha256_file(member)
                receipt['input_bindings'][str(path)]=receipt['parent_checkpoint_sha256']=artifacts.sha256_file(path)
                f.state['volume_m3']=old_volume+2e-12
                if correct_record:
                    adopted=self.adopt(directory,values)
                    loaded=cp.load_checkpoint(adopted,target,compiler.compile_plan(target),provenance)
                    self.assertEqual(loaded['context']['prev_vol'],f.state['volume_m3'])
                    self.assertEqual(loaded['adoption']['context_migration']['parent_volume_m3'],old_volume)
                    self.assertEqual(json.loads(member.read_text())['prev_vol'],old_volume)
                else:
                    with self.assertRaisesRegex(ValueError,'matching successful prefix'):self.adopt(directory,values)


if __name__=='__main__':unittest.main()
