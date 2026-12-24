"""Bounded depth update on an existing native extruded cut; no feature creation."""
import math
from bridge.sw_session import cast
from . import api_functions as api


class CutEditRebuildRejected(RuntimeError):
    """Completed failed rebuild with the attempted depth and tree read back."""
    def __init__(self, result):
        self.edit_result = result
        super().__init__('NATIVE_CUT_REBUILD_REJECTED')


def edit_depth(model, feature_id, expected_before_mm, depth_mm, *, expected_native_id=None):
    for value in (expected_before_mm, depth_mm):
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) or value <= 0:
            raise ValueError('FINITE_POSITIVE_DEPTH_REQUIRED')
    if not isinstance(feature_id, str) or not feature_id or '@' in feature_id:
        raise ValueError('ONE_LOCAL_FEATURE_ID_REQUIRED')
    tree = api.feature_tree(model)
    if expected_native_id is None:
        feature = cast(cast(model, 'IPartDoc').FeatureByName(feature_id), 'IFeature')
    else:
        from .native_feature_state import by_id
        feature = by_id(model,expected_native_id)
    if feature is None or feature.GetTypeName2() != 'ICE':
        raise ValueError('EXISTING_EXTRUDED_CUT_REQUIRED')
    definition = cast(feature.GetDefinition(), 'IExtrudeFeatureData2')
    if definition.GetEndCondition(True)!=0:
        raise ValueError('NATIVE_BLIND_CUT_REQUIRED')
    before = float(definition.GetDepth(True)) * 1000
    if not math.isclose(before, expected_before_mm, abs_tol=1e-6, rel_tol=0):
        raise ValueError('NATIVE_DEPTH_DOES_NOT_MATCH_EXPECTED_BEFORE')
    if not definition.AccessSelections(model, None):
        raise RuntimeError('CUT_SELECTION_ACCESS_FAILED')
    try:
        definition.SetDepth(True, float(depth_mm) / 1000)
        if not feature.ModifyDefinition(definition, model, None):
            raise RuntimeError('NATIVE_CUT_MODIFY_FAILED')
    finally:
        definition.ReleaseSelectionAccess()
    rejected = False
    try:
        api.rebuild(model)
    except api.NativeRebuildRejected:
        rejected = True
    after = float(cast(feature.GetDefinition(), 'IExtrudeFeatureData2').GetDepth(True)) * 1000
    if not math.isclose(after, depth_mm, abs_tol=1e-6, rel_tol=0):
        raise RuntimeError('NATIVE_DEPTH_READBACK_MISMATCH')
    if api.feature_tree(model) != tree:
        raise RuntimeError('FEATURE_TREE_CHANGED_DURING_DEPTH_EDIT')
    result = dict(feature=feature_id, before_mm=before, after_mm=after,
                feature_tree_unchanged=True, operation='ModifyDefinition', new_features_created=0,
                native_id=expected_native_id)
    if rejected:
        raise CutEditRebuildRejected(dict(result, rebuild_rejected=True))
    return result
