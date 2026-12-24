import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from core import native_cut_edit as edit


class NativeCutDepthTests(unittest.TestCase):
    def setUp(self):
        self.depth = .002; self.released = 0; self.modified = 0
        self.data = SimpleNamespace(GetDepth=lambda _: self.depth, GetEndCondition=lambda _: 0, AccessSelections=lambda *args: True,
            SetDepth=lambda _, value: setattr(self, 'depth', value), ReleaseSelectionAccess=self.release)
        self.feature = SimpleNamespace(GetTypeName2=lambda: 'ICE', GetDefinition=lambda: self.data,
                                       ModifyDefinition=self.modify)
        self.model = SimpleNamespace(FeatureByName=lambda _: self.feature)
        self.cast = patch.object(edit, 'cast', side_effect=lambda value, _: value); self.cast.start()
        self.tree = patch.object(edit.api, 'feature_tree', return_value=['BODY','COUNTERBORE']); self.tree.start()
        self.rebuild = patch.object(edit.api, 'rebuild'); self.rebuild.start()
        self.addCleanup(patch.stopall)

    def release(self): self.released += 1
    def modify(self, *args): self.modified += 1; return True

    def test_edits_existing_definition_and_verifies_readback(self):
        result = edit.edit_depth(self.model, 'COUNTERBORE', 2, 3)
        self.assertEqual(result['after_mm'], 3)
        self.assertEqual(result['new_features_created'], 0)
        self.assertEqual(self.modified, 1); self.assertEqual(self.released, 1)

    def test_invalid_depth_and_stale_before_value_reject_before_mutation(self):
        for value in [True, '3', 0, -1, float('nan'), float('inf')]:
            with self.subTest(value=value), self.assertRaises(ValueError): edit.edit_depth(self.model, 'COUNTERBORE', 2, value)
        with self.assertRaisesRegex(ValueError, 'EXPECTED_BEFORE'): edit.edit_depth(self.model, 'COUNTERBORE', 3, 2)
        self.assertEqual(self.modified, 0)

    def test_wrong_type_and_unavailable_selection_reject(self):
        self.feature.GetTypeName2 = lambda: 'Extrusion'
        with self.assertRaisesRegex(ValueError, 'EXTRUDED_CUT'): edit.edit_depth(self.model, 'BODY', 2, 3)
        self.feature.GetTypeName2 = lambda: 'ICE'; self.data.AccessSelections = lambda *args: False
        with self.assertRaisesRegex(RuntimeError, 'SELECTION_ACCESS'): edit.edit_depth(self.model, 'COUNTERBORE', 2, 3)
        self.assertEqual(self.modified, 0)

    def test_modify_failure_releases_selection_access(self):
        self.feature.ModifyDefinition = lambda *args: False
        with self.assertRaisesRegex(RuntimeError, 'MODIFY_FAILED'): edit.edit_depth(self.model, 'COUNTERBORE', 2, 3)
        self.assertEqual(self.released, 1)

    def test_native_through_all_is_rejected_even_if_saved_recipe_says_blind(self):
        self.data.GetEndCondition=lambda _:1
        with self.assertRaisesRegex(ValueError,'NATIVE_BLIND_CUT_REQUIRED'):
            edit.edit_depth(self.model,'COUNTERBORE',2,3)
        self.assertEqual(self.modified,0)

    def test_unexpected_feature_tree_change_is_rejected(self):
        with patch.object(edit.api, 'feature_tree', side_effect=[['BODY','COUNTERBORE'],['OTHER']]):
            with self.assertRaisesRegex(RuntimeError, 'FEATURE_TREE_CHANGED'): edit.edit_depth(self.model, 'COUNTERBORE', 2, 3)

    def test_completed_rebuild_rejection_is_typed_only_after_matching_readback_and_tree(self):
        with patch.object(edit.api, 'rebuild', side_effect=edit.api.NativeRebuildRejected('returned false')):
            with self.assertRaises(edit.CutEditRebuildRejected) as caught:
                edit.edit_depth(self.model, 'COUNTERBORE', 2, 3)
            self.assertEqual(caught.exception.edit_result['after_mm'], 3)
            self.assertTrue(caught.exception.edit_result['feature_tree_unchanged'])
            with patch.object(edit.api, 'feature_tree', side_effect=[['BODY'], ['OTHER']]):
                with self.assertRaisesRegex(RuntimeError, 'FEATURE_TREE_CHANGED'):
                    edit.edit_depth(self.model, 'COUNTERBORE', 3, 4)

    def test_unknown_rebuild_error_is_not_promoted_to_known_rejection(self):
        with patch.object(edit.api, 'rebuild', side_effect=RuntimeError('COM state unknown')):
            with self.assertRaisesRegex(RuntimeError, 'COM state unknown') as caught:
                edit.edit_depth(self.model, 'COUNTERBORE', 2, 3)
            self.assertNotIsInstance(caught.exception, edit.CutEditRebuildRejected)


if __name__ == '__main__': unittest.main()
