"""Execute a confirmed part in the project's guarded native session."""

from pathlib import Path
import site

from . import artifacts, drawing_requirements, native_feature_state, native_session_guard, part_task_views, reconstruction
from . import workflow_runner as workflow
from bridge.sw_session import cast


class _ExecutionControl:
    def __init__(self, session, progress):
        self.session = session
        self.progress = progress

    def bind(self, model):
        self.session.require_active_document(model)
        if model.GetType() != 1:
            raise RuntimeError("TARGET_DOCUMENT_IS_NOT_PART")
        self.initial_path = str(model.GetPathName() or "")
        self.progress("building", target_document=str(model.GetTitle()))

    def check(self, model):
        self.session.require_active_document(model)
        if str(model.GetPathName() or "") != self.initial_path:
            raise RuntimeError("TARGET_DOCUMENT_PATH_CHANGED")

    def step(self, next_id, execution):
        bad = next((f for f in execution["features"] if f["ok"] is False or f["no_effect"]), None)
        self.progress("building", current_step=bad["id"] if bad else next_id, execution=execution)
        if bad:
            raise RuntimeError(f"FEATURE_STEP_FAILED: {bad['id']}")

    def failure(self, execution):
        self.progress("building", execution=execution)


def _observe(model, plan):
    observed = reconstruction.observe(model, plan["requirements"])
    state = native_feature_state.snapshot(model)
    present = {row["name"] for row in state["features"]}
    required = {row["id"] for row in plan["instruction"]["features"]}
    observed["feature_health"] = state
    if not state["healthy"] or not required <= present:
        raise RuntimeError("NATIVE_FEATURE_TREE_INVALID")
    part = cast(model, "IPartDoc")
    bodies = part.GetBodies2(0, False) or ()
    expected_counts = {check["count"] for check in plan["requirements"]["checks"]
                       if check["metric"] == "body_count" and check["critical"]} or {1}
    if expected_counts != {len(bodies)}:
        if expected_counts == {1}:
            raise RuntimeError("EXPECTED_SINGLE_SOLID")
        raise RuntimeError(f"NATIVE_BODY_COUNT_MISMATCH: {len(bodies)} (expected {sorted(expected_counts)})")
    for i, body in enumerate(bodies, 1):
        faults = cast(body, "IBody2").Check2()
        if type(faults) is not int or faults != 0:
            raise RuntimeError(f"NATIVE_BODY_CHECK_FAILED: body {i}: {faults!r}")
    observed["body_fault_count"] = 0
    return observed


def execute(plan, run_dir, progress, native_pid):
    if type(native_pid) is not int or native_pid <= 0:
        raise ValueError("请从本机配置 AIMR_NATIVE_PID，指定已打开的 SolidWorks")
    sources = [drawing_requirements.source_path(row["path"]) for row in plan["requirements"]["sources"]]
    run_dir.mkdir(parents=True, exist_ok=False)
    site.addsitedir(str(workflow.ROOT / "output/p1_runtime/pywin32"))
    import pythoncom
    from . import builder

    progress("guarding", native_pid=native_pid)
    plan_path = run_dir.parent / "plan.json"
    pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
    try:
        with native_session_guard.session(native_pid, visible=True, inputs=[plan_path, *sources],
                                          instruction=plan["instruction"]) as (session, receipt):
            if workflow.sha(plan_path) != plan["plan_sha256"] or drawing_requirements.source_errors(plan["requirements"]):
                raise RuntimeError("CONFIRMED_PLAN_CHANGED_BEFORE_CAD")
            progress("connected", session_receipt=str(receipt))
            control = _ExecutionControl(session, progress)
            report = builder.build(plan["instruction"], session=session, out_dir=run_dir,
                                   visible=True, control=control)
            result = _accept(session, report, plan, run_dir, progress)
        return result
    finally:
        pythoncom.CoUninitialize()


def _accept(session, report, plan, run_dir, progress):
    progress("validating", current_step=None)
    if not report.get("accepted"):
        if session.model is not None:
            session.require_active_document(session.model)
            session.close_current()
        return dict(status="needs_review", error="建模器验收未通过",
                    validation=report.get("validation"))

    model = session.model
    session.require_active_document(model)
    path = workflow.inside(run_dir, Path(report["saved"]))
    manifest = workflow.inside(run_dir, Path(report["artifact_manifest"]))
    if (Path(model.GetPathName()).resolve() != path
            or not artifacts.verify_manifest(manifest)["ok"]):
        raise RuntimeError("SAVED_MODEL_OR_MANIFEST_MISMATCH")
    digest = workflow.sha(path)
    observed = _observe(model, plan)
    session.close_current()
    if session.app.GetDocuments() or session.app.ActiveDoc is not None:
        raise RuntimeError("NATIVE_CLOSE_FAILED")

    progress("reopening")
    reopened = session.app.OpenDoc6(str(path), 1, 3, "", 0, 0)
    if reopened is None:
        raise RuntimeError("NATIVE_REOPEN_FAILED")
    session.model = cast(reopened, "IModelDoc2")
    session.require_active_document(session.model)
    if Path(session.model.GetPathName()).resolve() != path or not session.model.ForceRebuild3(False):
        raise RuntimeError("NATIVE_REOPEN_REBUILD_FAILED")
    second = _observe(session.model, plan)
    verdicts = [reconstruction.verdict(report, value) for value in (observed, second)]
    same_features = (native_feature_state.identities(observed["feature_health"])
                     == native_feature_state.identities(second["feature_health"]))
    accepted = verdicts == ["nominal_geometry_passed"] * 2 and same_features
    preview_error = None
    if accepted:
        progress("capturing_views")
        try:
            part_task_views.capture(session, path, run_dir, digest)
        except part_task_views.PreviewUnavailable as exc:
            preview_error = str(exc)
    session.require_active_document(session.model)
    session.close_current()
    if workflow.sha(path) != digest:
        raise RuntimeError("NATIVE_REOPEN_CHANGED_FILE")
    limitation = plan.get("geometry_limitation")
    status = ("trial_ready" if limitation else "accepted") if accepted else "needs_review"
    evidence = run_dir / "acceptance.json"
    workflow.atomic(evidence, dict(status=status, geometry_limitation=limitation,
                                  part_sha256=digest, observed=observed, reopened=second,
                                  verdicts=verdicts, feature_identities_preserved=same_features,
                                  mechanical_status="not_run"))
    return dict(status=status, stage="validation_complete",
                error=None if accepted else "保存前或重开后的几何/特征检查待复核",
                preview_error=preview_error,
                validation=second["drawing_requirements"],
                manifest=manifest.relative_to(run_dir).as_posix(),
                manifest_sha256=workflow.sha(manifest), evidence_sha256=workflow.sha(evidence))
