"""Offline tests for the zero-solve component-contact replacement path."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]

import probe_m3_contact_component_once as probe
from core import workflow_runner as w


class FakeContact:
    def __init__(self, name, type_=0, option=1, global_=True, state=0):
        self.ContactName = name
        self.ContactComponentType = type_
        self.Option = option
        self.GlobalContact2 = global_
        self.State = state


class FakeManager:
    def __init__(self, contacts):
        self.contacts = list(contacts)
        self.deleted = []
        self.created = []

    @property
    def ContactComponentCount(self):
        return len(self.contacts)

    def GetContactComponentAt(self, index):
        return self.contacts[index]

    def DeleteContactComponent(self, name):
        self.deleted.append(name)
        self.contacts = [c for c in self.contacts if c.ContactName != name]

    def CreateContactComponent(self, contact_type, option, component, error):
        row = FakeContact(f'Component Contact-{len(self.contacts) + 1}',
                          type_=contact_type, option=option, global_=False)
        self.contacts.append(row)
        self.created.append((contact_type, option, component, error))
        return row, 0

    def GetGlobalContact(self, a, b):
        return (0, 0)


class ContactComponentTrialTests(unittest.TestCase):
    def setUp(self):
        self.manager = FakeManager([FakeContact('全局交互')])
        self.cast_patch = patch.object(probe.sim, 'cast', side_effect=lambda obj, iface: obj)
        self.cast_patch.start()
        self.addCleanup(self.cast_patch.stop)

    def test_delete_uses_actual_localized_name_and_verifies_by_count(self):
        result = probe.delete_default_global(self.manager)
        self.assertEqual(result['deleted_name'], '全局交互')
        self.assertEqual(result['remaining'], 0)
        self.assertEqual(self.manager.deleted, ['全局交互'])

    def test_delete_falls_back_to_documented_english_name(self):
        self.manager.contacts[0].ContactName = 'Localized Global'
        # DeleteContactComponent only knows the documented literal.
        def delete(name):
            self.manager.deleted.append(name)
            if name == 'Global Contact':
                self.manager.contacts = []
        self.manager.DeleteContactComponent = delete
        result = probe.delete_default_global(self.manager)
        self.assertEqual(result['remaining'], 0)
        self.assertEqual(self.manager.deleted, ['Localized Global', 'Global Contact'])

    def test_delete_requires_exactly_one_global(self):
        with self.assertRaisesRegex(RuntimeError, 'EXPECTED_ONE_GLOBAL_CONTACT'):
            probe.delete_default_global(FakeManager([]))
        with self.assertRaisesRegex(RuntimeError, 'EXPECTED_ONE_GLOBAL_CONTACT'):
            probe.delete_default_global(FakeManager([FakeContact('a'), FakeContact('b')]))

    def test_create_component_contact_accepts_typed_tuple(self):
        component = object()
        contact, row = probe.create_component_contact(self.manager, component, 1, 0)
        self.assertEqual(row['type'], 1)
        self.assertFalse(row['global'])
        self.assertEqual(self.manager.created, [(1, 0, component, 0)])

    def test_create_component_contact_accepts_direct_object(self):
        class Direct(FakeManager):
            def CreateContactComponent(self, contact_type, option, component, error):
                return FakeContact('direct', type_=contact_type, global_=False)
        contact, row = probe.create_component_contact(Direct([]), object(), 1, 0)
        self.assertEqual(row['name'], 'direct')
        self.assertEqual(row['type'], 1)

    def test_create_component_contact_rejects_error_or_missing_object(self):
        class Error(FakeManager):
            def CreateContactComponent(self, *args):
                return None, 7
        with self.assertRaisesRegex(RuntimeError, 'CREATE_COMPONENT_CONTACT'):
            probe.create_component_contact(Error([]), object(), 1, 0)
        class Empty(FakeManager):
            def CreateContactComponent(self, *args):
                return None, 0
        with self.assertRaisesRegex(RuntimeError, 'CREATE_COMPONENT_CONTACT'):
            probe.create_component_contact(Empty([]), object(), 1, 0)

    def test_verify_accepts_two_free_component_contacts(self):
        snapshot = {'count': 2, 'contacts': [
            {'name': 'a', 'type': 1, 'global': False, 'state': 0},
            {'name': 'b', 'type': 1, 'global': False, 'state': 0},
        ]}
        self.assertTrue(probe.verify_component_contacts(snapshot, 1)['verified'])

    def test_verify_rejects_count_global_type_and_state(self):
        good = {'name': 'a', 'type': 1, 'global': False, 'state': 0}
        cases = [
            ({'count': 3, 'contacts': [good, good, good]}, 'COMPONENT_CONTACT_COUNT'),
            ({'count': 2, 'contacts': [good, {**good, 'global': True}]},
             'GLOBAL_CONTACT_STILL_PRESENT'),
            ({'count': 2, 'contacts': [good, {**good, 'type': 0}]},
             'COMPONENT_CONTACT_TYPE'),
            ({'count': 2, 'contacts': [good, {**good, 'state': 1}]},
             'COMPONENT_CONTACT_STATE'),
        ]
        for snapshot, expected in cases:
            with self.subTest(expected=expected), self.assertRaisesRegex(RuntimeError, expected):
                probe.verify_component_contacts(snapshot, 1)

    def test_capture_contacts_reads_actual_objects_not_manager_echo(self):
        contacted = [FakeContact('a', type_=1, option=0, global_=False),
                     FakeContact('b', type_=1, option=0, global_=False)]
        manager = FakeManager(contacted)
        snapshot = probe.capture_contacts(SimpleNamespace(ContactManager=manager))
        self.assertEqual(snapshot['count'], 2)
        self.assertEqual([r['type'] for r in snapshot['contacts']], [1, 1])
        self.assertEqual([r['global'] for r in snapshot['contacts']], [False, False])
        self.assertEqual(snapshot['global_read'], [0, 0])

    def test_close_owned_compares_resolved_paths_as_strings(self):
        class Doc:
            def __init__(self, path):
                self.path = path
            def GetPathName(self):
                return self.path
            def GetTitle(self):
                return Path(self.path).name
        class App:
            def __init__(self, docs):
                self.docs = list(docs)
                self.closed = []
            def GetDocuments(self):
                return list(self.docs)
            def CloseDoc(self, title):
                self.closed.append(title)
                self.docs = [d for d in self.docs if Path(d.GetPathName()).name != title]
        allowed = {str((ROOT / 'owned/lower.sldprt').resolve()).lower(),
                   str((ROOT / 'owned/bolt.sldasm').resolve()).lower()}
        app = App([Doc(str(ROOT / 'owned/lower.sldprt')),
                   Doc(str(ROOT / 'owned/bolt.sldasm'))])
        with patch.object(probe, 'cast', side_effect=lambda obj, iface: obj):
            probe._close_owned(app, allowed)
        self.assertEqual(app.docs, [])
        self.assertEqual(sorted(app.closed), ['bolt.sldasm', 'lower.sldprt'])

    def test_close_owned_refuses_unowned_document(self):
        class Doc:
            def GetPathName(self):
                return str(ROOT / 'unowned/part.sldprt')
            def GetTitle(self):
                return 'part.sldprt'
        class App:
            def GetDocuments(self):
                return [Doc()]
            def CloseDoc(self, title):
                raise AssertionError('must not close an unowned document')
        with patch.object(probe, 'cast', side_effect=lambda obj, iface: obj):
            with self.assertRaisesRegex(RuntimeError, 'UNOWNED_DOCUMENT_REMAINS'):
                probe._close_owned(App(), set())

    def test_source_manifest_includes_the_new_probe(self):
        self.assertIn('tools/probe_m3_contact_component_once.py', probe.source_manifest())

    def test_verify_source_checks_artifact_hashes(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'output') as temporary:
            source = Path(temporary)
            for name in probe.SOURCE_FILES:
                (source / name).write_bytes(name.encode())
            w.atomic(source / 'evidence.json', {
                'stage': 'completed',
                'artifacts': {name: w.sha(source / name) for name in probe.SOURCE_FILES},
            })
            self.assertEqual(probe.verify_source(source)['stage'], 'completed')
            (source / probe.SOURCE_FILES[0]).write_bytes(b'changed')
            with self.assertRaisesRegex(RuntimeError, 'SOURCE_ARTIFACT_CHANGED'):
                probe.verify_source(source)


if __name__ == '__main__':
    unittest.main()
