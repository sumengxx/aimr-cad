import copy
import json
from pathlib import Path
import tempfile
import unittest
from core.progress_audit import audit, sync, sha, audit_case


class ProgressTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root/'requirements').mkdir()
        (self.root/'case/native').mkdir(parents=True)
        part = self.root/'case/native/a.sldprt'
        assembly = self.root/'case/native/a.sldasm'
        part.write_bytes(b'part'); assembly.write_bytes(b'assembly')
        self.receipt = dict(status='completed', native_files={'a.sldprt':sha(part), 'a.sldasm':sha(assembly)})
        self.save('case/final.json', self.receipt)
        self.save('case/recovery.json', {'stage':'completed'})
        self.original = dict(updated_at='old', M3={'frozen':True}, M4={'status':'in_progress', 'other_work':{'keep':42}})
        self.save('requirements/milestone_status.json', self.original)
        (self.root/'context-state.md').write_text('# Current\n\n## Keep\nmanual text\n', encoding='utf-8')
        self.case = dict(id='case', title='Test', receipt='case/final.json', receipt_sha256=sha(self.root/'case/final.json'),
             native_dir='case/native', manifest_field='native_files', recovery='case/recovery.json',
             accepted_scope='kinematics', completed_status='completed')
        self.catalog = {'cases':[self.case]}

    def save(self, name, value):
        (self.root/name).write_text(json.dumps(value), encoding='utf-8')

    def test_sync_from_receipt_preserves_unrelated_status(self):
        result = audit(self.root, self.catalog)
        self.assertTrue(result['needs_sync'])
        self.assertEqual(result['verified_cases'], 1)
        sync(self.root, result)
        after = json.loads((self.root/'requirements/milestone_status.json').read_text())
        self.assertEqual(after['M3'], self.original['M3'])
        self.assertEqual(after['M4']['other_work'], {'keep':42})
        self.assertEqual(after['M4']['status'], 'in_progress')
        self.assertIn('manual text', (self.root/'context-state.md').read_text())
        self.assertFalse(audit(self.root, self.catalog)['needs_sync'])
        self.assertEqual(result['cad_calls'], 0)

    def test_changed_native_is_not_completed(self):
        (self.root/'case/native/a.sldprt').write_bytes(b'changed')
        row = audit_case(self.root, self.case)
        self.assertEqual(row['status'], 'needs_review')
        self.assertIn('NATIVE_HASH_MISMATCH:a.sldprt', row['issues'])

    def test_receipt_version_change_is_detected(self):
        self.receipt['new'] = True
        self.save('case/final.json', self.receipt)
        self.assertIn('RECEIPT_VERSION_CHANGED', audit_case(self.root, self.case)['issues'])

    def test_completed_receipt_beats_stale_summary_but_flags_it(self):
        self.save('case/recovery.json', {'stage':'native_pending'})
        row = audit_case(self.root, self.case)
        self.assertEqual(row['recorded_status'], 'completed')
        self.assertIn('RECOVERY_SUMMARY_STALE', row['issues'])

    def test_broken_context_block_is_not_rewritten(self):
        path = self.root/'context-state.md'
        path.write_text('user text\n<!-- PROGRESS-AUDIT:BEGIN -->', encoding='utf-8')
        before = path.read_bytes()
        with self.assertRaisesRegex(ValueError, 'BROKEN_MANAGED'):
            sync(self.root, audit(self.root, self.catalog))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(json.loads((self.root/'requirements/milestone_status.json').read_text()), self.original)

    def test_path_escape_rejected(self):
        case = copy.deepcopy(self.case);case['receipt']='../outside.json'
        with self.assertRaisesRegex(ValueError, 'OUTSIDE_PROJECT'):
            audit_case(self.root, case)

    def test_unregistered_native_dependency_is_rejected(self):
        (self.root/'case/native/extra.sldprt').write_bytes(b'extra')
        self.assertIn('NATIVE_DEPENDENCY_SET_CHANGED', audit_case(self.root,self.case)['issues'])


if __name__ == '__main__':
    unittest.main()
