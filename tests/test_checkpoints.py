"""Checkpoint boundaries, corruption checks and safe reopened-document ownership."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from core import artifacts, checkpoints as cp, compiler, execution, schema


class CheckpointTests(unittest.TestCase):
    def test_multi_position_holes_require_every_named_geometry_feature(self):
        features=[{'id':'H3','op':'hole','positions':[[0,0],[1,0],[2,0]]}]
        self.assertTrue(cp.feature_names_present(features,{'H3_1','H3_2','H3_3'}))
        self.assertFalse(cp.feature_names_present(features,{'H3_1','H3_2','H3_thread_3'}))

    def setUp(self):
        self.instruction = schema.validate_instruction({
            'version': '2.0', 'unit': 'mm', 'name': 'checkpoint fixture',
            'review_reasons': ['regression fixture'], 'features': [
                {'id': 'F1', 'op': 'extrude', 'plane': 'front',
                 'profile': {'type': 'rect', 'x': 0, 'y': 0, 'w': 20, 'h': 20}, 'depth': 10},
                {'id': 'H1', 'op': 'hole', 'on': 'F1.top', 'diameter': 6,
                 'positions': [[10, 10]], 'depth': 6, 'through': False}]})
        self.plan = compiler.compile_plan(self.instruction)
        self.provenance = {'runtime_source_sha256': 'fixed-source'}
        self.state = {'volume_m3': 4e-6, 'bodies': 1, 'dims_mm': [20, 20, 10],
                      'surfaces': {'available': True, 'complete': True, 'cylinders': []}}

    def fixture(self, directory, *, record_ok=True, deferred=False, native_path_limit=None):
        run = execution.ExecutionLog(state_fn=lambda _: self.state)
        run.begin_model(None)
        record = run.begin('F1', 'extrude', 0, None)
        record['ok'] = record_ok
        context = {'states': {}, 'bounds_list': [], 'holes_by_id': {},
                   'chamfer_done': [], 'pattern_done': [], 'hole_methods': [],
                   'junctions_done': [], 'prev_vol': 4e-6, 'partial_contacts': 0, 'warnings': []}
        def save_as(path, *args):
            self.assertEqual(args[1], 3, 'native checkpoint must save a silent copy')
            if native_path_limit is not None and len(path) > native_path_limit:
                return False
            Path(path).write_bytes(b'checkpoint-native')
            return True
        model = SimpleNamespace(SaveAs4=save_as)
        with patch.object(cp, 'snapshot', return_value=self.state), \
                patch.object(cp.api, 'feature_tree', return_value=['F1[Extrusion]']), \
                patch.object(cp.api, 'clear_selection'):
            result = cp.CheckpointStore(directory, self.instruction, self.plan, self.provenance).save(
                self.plan['checkpoint_by_id']['F1'], model, run, context, deferred=deferred)
        return result

    def test_checkpoint_label_does_not_extend_native_save_path(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            suffix = Path("_checkpoints") / ("0" * 32) / "001_00000000" / "model.sldprt"
            long_output = root / ("d" * (253 - len(str(root / suffix)) - 1))
            path = self.fixture(long_output, native_path_limit=255)["manifest"]
            loaded = self.load(path)
            self.assertEqual(loaded["manifest"]["label"], self.plan["checkpoint_by_id"]["F1"]["label"])
            self.assertEqual(len(str(loaded["native"])), 253)

    def load(self, path, instruction=None, provenance=None):
        instruction = instruction or self.instruction
        return cp.load_checkpoint(path, instruction, compiler.compile_plan(instruction),
                                  provenance or self.provenance)

    def test_bound_prefix_and_suffix_only_correction(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.fixture(directory)['manifest']
            loaded = self.load(path)
            self.assertEqual(loaded['manifest']['completed_ids'], ['F1'])
            changed = copy.deepcopy(self.instruction)
            changed['name'] = 'continued fixture'
            changed['features'][1]['depth'] = 4
            self.assertEqual(self.load(path, changed)['manifest']['after'], 'F1')

    def test_upstream_global_and_source_changes_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.fixture(directory)['manifest']
            for key in ('upstream', 'global', 'order'):
                changed = copy.deepcopy(self.instruction)
                if key == 'upstream': changed['features'][0]['depth'] = 12
                elif key == 'global': changed['review_reasons'] = []
                else: changed['features'][0]['id'] = 'OTHER'
                with self.assertRaises(ValueError): self.load(path, changed)
            with self.assertRaisesRegex(ValueError, 'source changed'):
                self.load(path, provenance={'runtime_source_sha256': 'different'})

    def test_failed_deferred_and_unknown_geometry_cannot_be_resumed(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(self.fixture(directory, record_ok=False)['status'], 'unavailable')
            self.assertEqual(self.fixture(directory, deferred=True)['status'], 'unavailable')
            self.state['surfaces']['complete'] = False
            self.assertEqual(self.fixture(directory)['status'], 'unverified')
            self.assertFalse(list(Path(directory).rglob('checkpoint.json')))

    def test_native_or_context_replacement_is_detected(self):
        for role in ('native', 'context'):
            with tempfile.TemporaryDirectory() as directory:
                path = Path(self.fixture(directory)['manifest'])
                manifest = json.loads(path.read_text(encoding='utf-8'))
                target = path.parent/manifest['files'][role]['path']
                target.write_bytes(b'replaced file')
                with self.assertRaisesRegex(ValueError, 'changed or missing'): self.load(path)

    def test_path_escape_and_instruction_rebinding_are_rejected(self):
        for key in ('path', 'instruction'):
            with tempfile.TemporaryDirectory() as directory:
                path = Path(self.fixture(directory)['manifest'])
                manifest = json.loads(path.read_text(encoding='utf-8'))
                if key == 'path': manifest['files']['native']['path'] = '../../outside.sldprt'
                else: manifest['instruction_sha256'] = 'changed'
                path.write_text(json.dumps(manifest), encoding='utf-8')
                with self.assertRaises(ValueError): self.load(path)

    def test_reopen_rejects_changed_geometry_and_closes_only_owned_copy(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(self.fixture(directory)['manifest'])
            bundle = self.load(path)
            source_hash = artifacts.sha256_file(bundle['native'])
            closed = []
            def open_doc(target, *args):
                return SimpleNamespace(GetPathName=lambda: target, GetTitle=lambda: 'our-copy')
            session = SimpleNamespace(app=SimpleNamespace(OpenDoc6=open_doc, CloseDoc=closed.append),
                                      model='existing user document')
            changed = copy.deepcopy(self.state); changed['bodies'] = 2
            with patch.object(cp, 'cast', side_effect=lambda obj, _: obj), \
                    patch.object(cp, 'snapshot', return_value=changed), \
                    patch.object(cp.api, 'rebuild'), \
                    patch.object(cp.api, 'feature_tree', return_value=['F1[Extrusion]']):
                with self.assertRaisesRegex(ValueError, 'differs'): cp.open_checkpoint(bundle, session, directory)
            self.assertEqual(closed, ['our-copy'])
            self.assertEqual(session.model, 'existing user document')
            self.assertEqual(artifacts.sha256_file(bundle['native']), source_hash)


if __name__ == '__main__':
    unittest.main()
