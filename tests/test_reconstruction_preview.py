"""File binding failures must reject a preview before any CAD access."""
import json
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import preview_reconstruction_readonly as preview


class PreviewBindingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.run = self.root / 'output/reconstruction/run'
        self.run.mkdir(parents=True)
        self.native = self.run / 'part.SLDPRT'
        self.native.write_bytes(b'bound native fixture')
        self.row = dict(id='P1', native=str(self.native), sha256=preview.w.sha(self.native),
                        status='needs_review')
        self.state = self.run / 'state.json'
        self.patch = patch.object(preview, 'ROOT', self.root)
        self.patch.start()
        self.write_state()

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def write_state(self, stage='completed_with_rejections', rows=None):
        self.state.write_text(json.dumps(dict(stage=stage, items=rows or [self.row])), encoding='utf-8')

    def test_incomplete_saved_reference_can_be_previewed_without_promoting_acceptance(self):
        source, row, native = preview.load_target(self.state, 'P1')
        self.assertEqual(native, self.native.resolve())
        self.assertEqual(row['status'], 'needs_review')
        self.assertEqual(preview.main([str(source), '--item', 'P1', '--check-only']), 0)

    def test_modified_native_rejected(self):
        self.native.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'NATIVE_BINDING_MISMATCH'):
            preview.load_target(self.state, 'P1')

    def test_native_outside_run_rejected_even_with_matching_sha(self):
        other = self.root / 'unrelated.SLDPRT'
        other.write_bytes(self.native.read_bytes())
        self.row['native'] = str(other)
        self.write_state()
        with self.assertRaises(preview.w.IntegrityError):
            preview.load_target(self.state, 'P1')

    def test_blocked_item_without_native_rejected(self):
        self.write_state(rows=[dict(id='P1', status='blocked_requirements')])
        with self.assertRaisesRegex(ValueError, 'ONE_SAVED_NATIVE_ITEM_REQUIRED'):
            preview.load_target(self.state, 'P1')

    def test_running_state_rejected(self):
        self.write_state(stage='reopening')
        with self.assertRaisesRegex(ValueError, 'COMPLETED_RUN_REQUIRED'):
            preview.load_target(self.state, 'P1')

    def test_ambiguous_item_id_rejected(self):
        self.write_state(rows=[self.row, self.row])
        with self.assertRaisesRegex(ValueError, 'ONE_SAVED_NATIVE_ITEM_REQUIRED'):
            preview.load_target(self.state, 'P1')

    def cached(self):
        directory = self.root / 'output/reconstruction/visual'
        directory.mkdir()
        image = directory / 'isometric.png'
        image.write_bytes(b'bound preview fixture')
        cache = directory / 'state.json'
        data = dict(stage='completed', source_state=str(self.state), native=str(self.native),
                    sha256=self.row['sha256'],
                    bindings={str(self.state): preview.w.sha(self.state), str(self.native): self.row['sha256']},
                    previews=[dict(path=image.name, sha256=preview.w.sha(image))])
        cache.write_text(json.dumps(data), encoding='utf-8')
        return cache, image

    def test_cached_preview_returns_existing_picture_without_cad_or_new_files(self):
        cache, image = self.cached()
        before = sorted(p for p in self.root.rglob('*'))
        with patch.dict(sys.modules, {'bridge.sw_session': None}), contextlib.redirect_stdout(io.StringIO()) as output:
            result = preview.main([str(self.state), '--item', 'P1', '--cached-state', str(cache),
                                   '--views', 'isometric'])
        payload = json.loads(output.getvalue())
        self.assertEqual(result, 0)
        self.assertEqual(payload['cad_calls'], 0)
        self.assertEqual(payload['previews'][0]['path'], str(image))
        self.assertFalse(payload['engineering_accepted'])
        self.assertEqual(payload['source_status'], 'needs_review')
        self.assertEqual(before, sorted(p for p in self.root.rglob('*')))

    def test_cached_preview_rejects_changed_picture_or_source_state(self):
        cache, image = self.cached()
        image.write_bytes(b'changed')
        source, row, native = preview.load_target(self.state, 'P1')
        with self.assertRaisesRegex(ValueError, 'IMAGE_MISMATCH'):
            preview.load_cached_preview(source, row, native, cache, ['isometric'])
        self.state.write_text(self.state.read_text() + '\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'BINDING_MISMATCH'):
            preview.load_cached_preview(source, row, native, cache, ['isometric'])

    def test_cached_preview_rejects_missing_view_and_native_request(self):
        cache, _ = self.cached()
        source, row, native = preview.load_target(self.state, 'P1')
        with self.assertRaisesRegex(ValueError, 'VIEW_UNAVAILABLE'):
            preview.load_cached_preview(source, row, native, cache, ['front'])
        with self.assertRaisesRegex(ValueError, 'CANNOT_REQUEST_NATIVE'):
            preview.main([str(self.state), '--item', 'P1', '--cached-state', str(cache), '--native-pid', '123'])

    def test_progress_picture_from_build_can_be_shown_without_reopening(self):
        image = self.run / 'preview.png'
        image.write_bytes(b'progress image')
        self.row['preview'] = dict(path=str(image), sha256=preview.w.sha(image), view='isometric')
        self.write_state()
        with patch.dict(sys.modules, {'bridge.sw_session': None}), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(preview.main([str(self.state), '--item', 'P1', '--cached']), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result['source_status'], 'needs_review')
        self.assertEqual(result['cad_calls'], 0)
        self.assertEqual(result['previews'][0]['path'], str(image))

    def test_progress_picture_missing_does_not_fall_back_to_cad(self):
        with patch.dict(sys.modules, {'bridge.sw_session': None}), self.assertRaisesRegex(ValueError, 'UNAVAILABLE'):
            preview.main([str(self.state), '--item', 'P1', '--cached'])


if __name__ == '__main__':
    unittest.main()
