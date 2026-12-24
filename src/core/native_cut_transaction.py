"""One bounded depth attempt with inverse rollback on known verification rejection.

COM exceptions/unknown mutation state propagate; they never trigger blind retry.
"""
from . import native_cut_edit, native_feature_state as health


def attempt(model,feature_id,before_mm,depth_mm,verify,*,guard=None):
    if guard is not None:guard()
    baseline=health.snapshot(model)
    if not baseline['healthy']:raise RuntimeError('HEALTHY_BASELINE_REQUIRED')
    original=verify()
    if not original['ok']:raise RuntimeError('ACCEPTED_BASELINE_REQUIRED')
    target=health.by_id(model,feature_id)
    name=str(target.Name)
    if guard is not None:guard()
    rebuild_rejected=False
    try:
        changed=native_cut_edit.edit_depth(model,name,before_mm,depth_mm,expected_native_id=feature_id)
    except native_cut_edit.CutEditRebuildRejected as exc:
        # Only this typed rejection has a completed rebuild, matching depth
        # readback and an unchanged tree. Unknown COM/mutation errors propagate.
        changed=exc.edit_result
        rebuild_rejected=True
    after=health.snapshot(model)
    if (after['path'],after['configuration'])!=(baseline['path'],baseline['configuration']):
        raise RuntimeError('EDIT_DOCUMENT_OR_CONFIGURATION_CHANGED')
    if health.identities(after)!=health.identities(baseline):
        raise RuntimeError('EDIT_FEATURE_IDENTITIES_CHANGED')
    observed=(dict(ok=False,reason='NATIVE_REBUILD_REJECTED' if rebuild_rejected else 'NATIVE_FEATURE_STATE_REJECTED',
                   geometry_observed=False) if rebuild_rejected or not after['healthy'] else verify())
    result=dict(target_native_id=feature_id,affected_native_ids=[feature_id,*health.descendants(baseline,feature_id)],
                baseline=baseline,baseline_verification=original,attempt=changed,
                attempted_health=after,attempted_verification=observed)
    if after['healthy'] and observed['ok']:
        result.update(status='committed',rolled_back=False)
        return result
    # This path is entered only after completed native calls and a known rejection.
    if guard is not None:guard()
    restored=native_cut_edit.edit_depth(model,name,depth_mm,before_mm,expected_native_id=feature_id)
    rollback_health=health.snapshot(model);rollback_verification=verify()
    if ((rollback_health['path'],rollback_health['configuration'])!=(baseline['path'],baseline['configuration'])
            or health.identities(rollback_health)!=health.identities(baseline)
            or not rollback_health['healthy'] or not rollback_verification['ok']):
        raise RuntimeError('ROLLBACK_NOT_VERIFIED')
    result.update(status='rolled_back',rolled_back=True,rollback=restored,
                  rollback_health=rollback_health,rollback_verification=rollback_verification)
    return result
