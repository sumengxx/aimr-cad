"""Offline tests for the save/reopen component-contact persistence probe."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]

import probe_m3_contact_component_persist_once as persist


class Study:
    def __init__(self, name):
        self.Name = name


class Manager:
    def __init__(self, names):
        self.studies = [Study(n) for n in names]
        self.StudyCount = len(self.studies)

    def GetStudy(self, index):
        return self.studies[index]


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(persist.sim, 'cast', side_effect=lambda obj, iface: obj)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_find_study_uses_name_not_assumed_index(self):
        manager = Manager(['original', 'M3_contact_component_persist'])
        index, study = persist.find_study(manager, 'M3_contact_component_persist')
        self.assertEqual(index, 1)
        self.assertEqual(study.Name, 'M3_contact_component_persist')

    def test_find_study_rejects_missing_name(self):
        with self.assertRaisesRegex(RuntimeError, 'STUDY_NOT_FOUND'):
            persist.find_study(Manager(['a', 'b']), 'missing')

    def test_open_copy_binds_exact_path_and_uses_write_options(self):
        class Doc:
            def GetPathName(self):
                return str(ROOT / 'owned/bolt.SLDASM')
            def GetTitle(self):
                return 'bolt.SLDASM'
        class App:
            def __init__(self):
                self.options = None
                self.activated = None
            def OpenDoc6(self, path, typ, options, arg, a, b):
                self.options = options
                return Doc()
            def ActivateDoc2(self, title, flag, arg):
                self.activated = title
        app = App()
        session = SimpleNamespace(app=app, model=None)
        with patch.object(persist, 'cast', side_effect=lambda obj, iface: obj), \
             patch.object(Path, 'resolve', return_value=ROOT / 'owned/bolt.SLDASM'):
            model = persist.open_copy(session, ROOT / 'owned', read_only=False)
        self.assertEqual(app.options, 1)
        self.assertEqual(app.activated, 'bolt.SLDASM')
        self.assertIs(session.model, model)

    def test_open_copy_uses_readonly_options(self):
        class Doc:
            def GetPathName(self):
                return str(ROOT / 'owned/bolt.SLDASM')
            def GetTitle(self):
                return 'bolt.SLDASM'
        class App:
            def __init__(self):
                self.options = None
            def OpenDoc6(self, path, typ, options, arg, a, b):
                self.options = options
                return Doc()
            def ActivateDoc2(self, *args):
                pass
        app = App()
        with patch.object(persist, 'cast', side_effect=lambda obj, iface: obj), \
             patch.object(Path, 'resolve', return_value=ROOT / 'owned/bolt.SLDASM'):
            persist.open_copy(SimpleNamespace(app=app, model=None), ROOT / 'owned', read_only=True)
        self.assertEqual(app.options, 3)

    def test_source_manifest_includes_both_probes(self):
        sources = persist.source_manifest()
        self.assertIn('tools/probe_m3_contact_component_once.py', sources)
        self.assertIn('tools/probe_m3_contact_component_persist_once.py', sources)


if __name__ == '__main__':
    unittest.main()
