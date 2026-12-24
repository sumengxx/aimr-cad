import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from core import acceptance_pack as pack, artifacts, delivery, wall_checks, wall_followup


class AcceptancePackTests(unittest.TestCase):
    def fixture(self, root):
        for name in ('part.sldprt', 'model.step', 'model.stl', 'preview.html', 'model.glb',
                     'observations.json', 'front.png', 'right.png', 'isometric.png'):
            (root/name).write_bytes(('same batch '+name).encode())
        checks = [{'id': 'DEPTH', 'label': '入口深度 <待确认>', 'status': 'unverified', 'actual': None}]
        report = {'build_id': 'test_A', 'artifact_dir': str(root), 'saved': str(root/'part.sldprt'),
                  'step': str(root/'model.step'), 'stl': str(root/'model.stl'),
                  'preview': str(root/'preview.html'), 'glb': str(root/'model.glb'),
                  'artifact_observations': str(root/'observations.json'),
                  'regression_views': {v: str(root/(v+'.png')) for v in ('front', 'right', 'isometric')},
                  'delivery_status': 'needs_review', 'accepted': False, 'ok': False,
                  'review_reasons': ['没有确认尺寸'], 'validation': {
                      'ok': False, 'verified': False, 'status': 'unverified', 'findings': [],
                      'drawing_requirements': {'id': 'fixture', 'checks': checks, 'ok': False, 'verified': False}},
                  'artifact_roundtrip': {'status': 'passed', 'checks': {
                      k: {'ok': True, 'status': 'passed'} for k in ('native', 'step', 'stl')}}}
        self.write(report)
        return root/'build_report.json', report

    def write(self, report):
        with patch.object(artifacts, 'code_provenance', return_value={'runtime_source_sha256': 'test'}):
            delivery.write_report(report, instruction={'name': 'test_A'})

    def test_portable_diagnostic_pack_keeps_source_and_all_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            path, report = self.fixture(Path(directory))
            before = artifacts.sha256_file(path)
            with patch.object(artifacts, 'code_provenance', return_value={}):
                result = pack.create_pack(path)
            self.assertTrue(result['verification']['ok'])
            self.assertEqual(result['status'], 'needs_review')
            self.assertTrue(Path(result['zip']).name.startswith('diagnostic_'))
            self.assertEqual(before, artifacts.sha256_file(path))
            with ZipFile(result['zip']) as archive:
                self.assertEqual(archive.read('files/model.step'), b'same batch model.step')
                page = archive.read('index.html').decode()
                self.assertIn('&lt;待确认&gt;', page)
                self.assertIn('files/preview.html', page)
                self.assertNotIn(str(path.parent), page)

    def test_pending_check_cannot_be_promoted_by_accepted_flags(self):
        with tempfile.TemporaryDirectory() as directory:
            _, report = self.fixture(Path(directory))
            report.update(accepted=True, ok=True, delivery_status='accepted', review_reasons=[])
            report['validation'].update(ok=True, verified=True, status='passed')
            report['validation']['drawing_requirements'].update(ok=True, verified=True)
            self.assertEqual(pack.summarize(report)['status'], 'needs_review')
            report['validation']['drawing_requirements']['checks'] = []
            self.assertEqual(pack.summarize(report)['status'], 'needs_review')

    def test_passed_drawing_still_requires_completed_export_and_warning_free_gate(self):
        with tempfile.TemporaryDirectory() as directory:
            _, report = self.fixture(Path(directory))
            report.update(accepted=True, ok=True, delivery_status='accepted', review_reasons=[])
            report['validation'].update(ok=True, verified=True, status='passed')
            report['validation']['drawing_requirements'].update(ok=True, verified=True)
            report['validation']['drawing_requirements']['checks'][0]['status'] = 'passed'
            self.assertEqual(pack.summarize(report)['status'], 'accepted')
            report['artifact_roundtrip']['checks']['step']['ok'] = False
            self.assertEqual(pack.summarize(report)['status'], 'needs_review')
            report['validation']['findings'] = [{'severity': 'error'}]
            self.assertEqual(pack.summarize(report)['status'], 'failed')

    def test_modified_source_is_rejected_before_output_created(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); path, _ = self.fixture(root)
            (root/'model.step').write_bytes(b'wrong batch')
            with self.assertRaisesRegex(ValueError, 'integrity'):
                pack.create_pack(path)
            self.assertFalse(list(root.glob('acceptance_*')))

    def test_report_cannot_refer_to_other_batch_even_with_valid_file_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            path, report = self.fixture(Path(directory))
            report['step'] = str(Path(directory).parent/'foreign.step')
            # Keep the original manifest role and hash, but rebind the report's path.
            path.write_text(json.dumps(report), encoding='utf-8')
            mp = path.parent/'artifact_manifest.json'
            manifest = json.loads(mp.read_text(encoding='utf-8'))
            next(x for x in manifest['files'] if x['role'] == 'report').update(
                bytes=path.stat().st_size, sha256=artifacts.sha256_file(path))
            mp.write_text(json.dumps(manifest), encoding='utf-8')
            self.assertTrue(artifacts.verify_manifest(mp)['ok'])
            with self.assertRaisesRegex(ValueError, 'outside'):
                pack.create_pack(path)

    def test_missing_format_or_absolute_manifest_path_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path, _ = self.fixture(Path(directory))
            mp = path.parent/'artifact_manifest.json'
            manifest = json.loads(mp.read_text(encoding='utf-8'))
            original = list(manifest['files'])
            manifest['files'] = [x for x in original if x['role'] != 'glb']
            mp.write_text(json.dumps(manifest), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'roles'):
                pack.create_pack(path)
            manifest['files'] = original
            manifest['files'][0]['path'] = str(path.parent/'part.sldprt').replace('\\', '/')
            mp.write_text(json.dumps(manifest), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Unsafe'):
                pack.create_pack(path)

    def test_archive_changes_and_manifest_replacement_are_detected(self):
        with tempfile.TemporaryDirectory() as directory:
            path, _ = self.fixture(Path(directory))
            with patch.object(artifacts, 'code_provenance', return_value={}):
                result = pack.create_pack(path)
            with self.assertRaisesRegex(ValueError, 'manifest changed'):
                pack.verify_zip(result['zip'], expected_manifest_sha256='wrong')
            changed = path.parent/'changed.zip'
            with ZipFile(result['zip']) as original, ZipFile(changed, 'w', ZIP_DEFLATED) as target:
                for name in original.namelist():
                    target.writestr(name, b'tampered' if name == 'files/model.step' else original.read(name))
            with self.assertRaisesRegex(ValueError, 'file changed'):
                pack.verify_zip(changed)

    def test_empty_or_extra_archive_contents_cannot_count_as_verified(self):
        with tempfile.TemporaryDirectory() as directory:
            path, _ = self.fixture(Path(directory))
            empty = path.parent/'empty.zip'
            with ZipFile(empty, 'w') as archive:
                archive.writestr('pack_manifest.json', json.dumps({'schema_version': 1, 'build_id': 'A', 'files': []}))
            with self.assertRaisesRegex(ValueError, 'schema'):
                pack.verify_zip(empty)
            with patch.object(artifacts, 'code_provenance', return_value={}):
                result = pack.create_pack(path)
            with ZipFile(result['zip'], 'a') as archive:
                archive.writestr('unlisted.step', b'stale model')
            with self.assertRaisesRegex(ValueError, 'Unexpected'):
                pack.verify_zip(result['zip'])

    def test_wall_measurement_is_bound_in_zip_and_unknown_limit_blocks_promotion(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); path, report = self.fixture(root)
            report.update(accepted=True, ok=True, delivery_status='accepted', review_reasons=[])
            report['validation'].update(ok=True, verified=True, status='passed')
            report['validation']['drawing_requirements'].update(ok=True, verified=True)
            report['validation']['drawing_requirements']['checks'][0]['status'] = 'passed'
            self.write(report)
            plan = {'schema_version': 1, 'requirements_id': 'fixture', 'revision': '1', 'groups': [
                {'id': 'x', 'axis': 'x', 'u_mm': [0], 'v_mm': [0], 'minimum_mm': None}]}
            def observer(origin, direction):
                points = sorted((point-origin[0])/direction[0] for point in [0, 10])
                return {'material_intervals_mm': [points]}
            observed = wall_checks.sample(plan, observer, [0, 0, 0, 10, 10, 10])
            with patch.object(artifacts, 'code_provenance', return_value={}):
                evidence = wall_checks.write_evidence(root/'wall_scan', path, plan, observed)
                result = pack.create_pack(path, wall_report=evidence)
            self.assertEqual(result['status'], 'needs_review')
            self.assertEqual(result['verification']['members'], 18)
            with ZipFile(result['zip']) as archive:
                self.assertIn('未确认限值', archive.read('index.html').decode())
                self.assertEqual(json.loads(archive.read('wall_evidence/wall_report.json'))['source']['build_id'], 'test_A')

    def test_followup_csv_files_are_portable_and_do_not_replace_primary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); path, _ = self.fixture(root)
            plan = {'schema_version': 1, 'requirements_id': 'fixture', 'revision': '1', 'groups': [
                {'id': 'x', 'axis': 'x', 'u_mm': [0], 'v_mm': [0], 'minimum_mm': None}]}
            def observer(origin, direction):
                return {'material_intervals_mm': [sorted((p-origin[0])/direction[0] for p in [0, 10])]}
            observed = wall_checks.sample(plan, observer, [0, 0, 0, 10, 10, 10])
            with patch.object(artifacts, 'code_provenance', return_value={}):
                parent = wall_checks.write_evidence(root/'wall_scan', path, plan, observed)
                primary = json.loads(parent.read_text(encoding='utf-8'))
                result = wall_followup.followup(primary, observer, [0, 0, 0, 10, 10, 10])
                evidence = wall_followup.write_evidence(root/'followup', parent, path, result)
                packed = pack.create_pack(path, wall_report=evidence)
            self.assertEqual(packed['status'], 'needs_review')
            self.assertEqual(packed['verification']['members'], 21)
            with ZipFile(packed['zip']) as archive:
                self.assertIn('wall_evidence/normal_samples.csv', archive.namelist())
                self.assertIn('wall_evidence/neighborhood_samples.csv', archive.namelist())
                stored = json.loads(archive.read('wall_evidence/wall_report.json'))
                self.assertEqual(stored['observation'], primary['observation'])
                self.assertEqual(stored['followup']['summary']['acceptance_status'], 'unverified')


if __name__ == '__main__':
    unittest.main()
