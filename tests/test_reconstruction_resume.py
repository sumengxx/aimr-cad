"""Selection, bound resume preflight and forwarding through the guarded entry."""
import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from core import artifacts, builder, checkpoints, reconstruction as r, schema, workflow_runner as w
from bridge.sw_session import SWSession


class ReconstructionResumeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.patcher = patch.object(w, 'ROOT', self.root)
        self.patcher.start()
        self.instruction = schema.validate_instruction(dict(version='2.0', unit='mm', name='resume fixture',
            features=[dict(id='F1', op='extrude', profile=dict(type='rect', x=0, y=0, w=20, h=20), depth=10),
                      dict(id='H1', op='hole', on='F1.top', diameter=6, positions=[[10,10]], depth=6, through=False)]))
        self.batch = dict(id='fixture', assessment='known_reference_transfer', scope='nominal_drawing_geometry',
            input_bindings={}, items=[dict(id=key, role='reference', instruction=copy.deepcopy(self.instruction),
                requirements={}, preflight_status='ready_for_native', preflight_warnings=[])
                for key in ['P1', 'P2']])
        self.directory = self.root / 'output/reconstruction/checkpoint'
        self.directory.mkdir(parents=True)
        self.manifest = dict(after='F1', completed_ids=['F1'],
                             files={'native': dict(path='model.sldprt')})
        (self.directory / 'model.sldprt').write_bytes(b'native snapshot')
        self.checkpoint = self.directory / 'checkpoint.json'
        self.checkpoint.write_text(json.dumps(self.manifest), encoding='utf-8')

    def tearDown(self):
        self.patcher.stop()
        self.tmp.cleanup()

    def prepare(self, items=None, specs=None):
        with patch.object(checkpoints, 'load_checkpoint', return_value={'manifest': self.manifest}) as loader, \
                patch.object(artifacts, 'code_provenance', return_value={'runtime_source_sha256':'fixture'}):
            result = r.prepare_execution(self.batch, items, specs or [])
        return result, loader

    def test_resume_selects_only_named_part_and_binds_snapshot_before_cad(self):
        result, loader = self.prepare(specs=['P1=' + str(self.checkpoint)])
        self.assertEqual([i['id'] for i in result['items']], ['P1'])
        item = result['items'][0]
        self.assertEqual(item['resume_from'], str(self.checkpoint))
        self.assertEqual(item['execution_mode'], 'checkpoint_resume')
        self.assertEqual(item['resume_plan']['reused_feature_count'], 1)
        self.assertEqual(item['resume_plan']['remaining_feature_count'], 1)
        self.assertEqual(set(result['input_bindings']),
                         {str(self.checkpoint), str(self.directory / 'model.sldprt')})
        loader.assert_called_once()
        self.assertNotIn('execution_mode', self.batch['items'][0])

    def test_fresh_selection_preserves_legacy_default_and_avoids_other_items(self):
        result, loader = self.prepare(['P2'])
        self.assertEqual([i['id'] for i in result['items']], ['P2'])
        self.assertEqual(result['items'][0]['execution_mode'], 'full_build')
        loader.assert_not_called()
        self.assertEqual(len(self.prepare()[0]['items']), 2)

    def test_ambiguous_unknown_and_unselected_requests_reject(self):
        for items, specs in [(['P1','P1'], []), (['missing'], []), (None, ['bad']),
                             (None, ['P1=']), (None, ['P1=x','P1=y']), (['P2'], ['P1=x'])]:
            with self.subTest(items=items, specs=specs), self.assertRaises(ValueError):
                self.prepare(items, specs)

    def test_blocked_checkpoint_path_escape_and_invalid_prefix_never_fall_back(self):
        self.batch['items'][0]['preflight_status'] = 'blocked_requirements'
        with self.assertRaisesRegex(ValueError, 'BYPASS_REQUIREMENTS'):
            self.prepare(specs=['P1=' + str(self.checkpoint)])
        self.batch['items'][0]['preflight_status'] = 'ready_for_native'
        with self.assertRaises(w.IntegrityError):
            self.prepare(specs=['P1=' + str(self.root / 'outside.json')])
        with patch.object(checkpoints, 'load_checkpoint', side_effect=ValueError('upstream changed')), \
                patch.object(artifacts, 'code_provenance', return_value={}):
            with self.assertRaisesRegex(ValueError, 'upstream changed'):
                r.prepare_execution(self.batch, resume_specs=['P1=' + str(self.checkpoint)])

    def run_entry(self, outcome, capture_progress=False):
        spec = importlib.util.spec_from_file_location('resume_entry_test', ROOT / 'run_reconstruct.py')
        entry = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(entry)
        prepared, _ = self.prepare(specs=['P1=' + str(self.checkpoint)])
        for name in ('run_reconstruct.py', 'tools/m3_native_guard.py'):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('frozen fixture', encoding='utf-8')
        (self.root / 'output/assembly_reconstruction').mkdir(parents=True)
        app = SimpleNamespace(GetDocuments=lambda: [], ActiveDoc=None, RevisionNumber=lambda: 'mock',
                              OpenDoc6=lambda *args: object())
        session = SimpleNamespace(app=app, model=object(), close_current=lambda: None)
        saved = self.root / 'output/reconstruction/result/part.sldprt'
        def build_result(*args, **kwargs):
            if isinstance(outcome, Exception):
                raise outcome
            saved.write_bytes(b'new native fixture')
            return {**outcome, 'saved': str(saved), 'save_ok': True,
                    'validation': dict(ok=True, verified=True)}
        arguments = ['run_reconstruct.py', 'batch.json', '--resume', 'P1=' + str(self.checkpoint),
                     '--output', str(self.root/'output/reconstruction/result'),
                     '--delivery', str(self.root/'deliverables/result'), '--native-pid', '123']
        with patch.object(entry, 'ROOT', self.root), patch.object(r, 'load_batch', return_value=self.batch), \
                patch.object(r, 'prepare_execution', return_value=prepared), patch.object(w, 'sources', return_value={}), \
                patch.object(w, 'lock', return_value=contextlib.nullcontext()), \
                patch.dict(sys.modules, {'m3_native_guard': SimpleNamespace(require_clear=lambda _: None)}), \
                patch.object(SWSession, 'attach_existing', return_value=session), \
                patch.object(builder, 'build', side_effect=build_result) as build, \
                patch('bridge.sw_session.cast', side_effect=lambda value, _: value), \
                patch.object(r, 'observe', return_value={}), patch.object(r, 'verdict', return_value='needs_review'), \
                patch.object(entry, 'preview', side_effect=RuntimeError('PROGRESS_CAPTURED')) as preview_call, \
                patch.object(sys, 'argv', arguments), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(entry.main(), 1)
        build.assert_called_once()
        self.assertEqual(build.call_args.kwargs['resume_from'], str(self.checkpoint))
        state = json.loads((self.root/'output/reconstruction/result/state.json').read_text(encoding='utf-8'))
        self.assertEqual(preview_call.call_count, int(capture_progress))
        return state

    def test_main_forwards_resume_to_builder_and_runs_only_selected_item(self):
        state = self.run_entry(RuntimeError('STOP_AFTER_DISPATCH'))
        self.assertEqual(state['error'], 'STOP_AFTER_DISPATCH')

    def test_main_never_accepts_silent_fallback_to_fresh_build(self):
        state = self.run_entry(dict(resumed_from=None))
        self.assertEqual(state['error'], 'REQUESTED_RESUME_NOT_APPLIED')

    def test_main_captures_reference_progress_even_when_not_accepted(self):
        state = self.run_entry(dict(resumed_from={'completed_ids':['F1']}), capture_progress=True)
        self.assertEqual(state['error'], 'PROGRESS_CAPTURED')


if __name__ == '__main__':
    unittest.main()
