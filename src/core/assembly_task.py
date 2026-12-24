"""Guarded workbench execution and delivery for a two-component sleeve and shaft."""

import csv
import shutil
import site
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from . import drawing_requirements, native_session_guard, workflow_runner as workflow


FILES = {
    "sldasm": "sleeve_shaft.sldasm",
    "housing": "housing.sldprt",
    "shaft": "shaft.sldprt",
    "bom": "bom.csv",
    "evidence": "acceptance.json",
}
ARCHIVE = "sleeve_shaft.zip"


def artifact(run_dir, task, role, *, files=FILES, archive_name=ARCHIVE):
    manifest_path = run_dir / "manifest.json"
    if workflow.sha(manifest_path) != task["manifest_sha256"]:
        raise FileNotFoundError("装配交付清单校验失败")
    manifest = workflow.read(manifest_path)
    package = run_dir / "package"
    if workflow.inventory(package) != manifest["files"]:
        raise FileNotFoundError("装配或所引用的零件校验失败")
    if role == "assembly_zip":
        archive = run_dir / archive_name
        if workflow.sha(archive) != manifest["zip_sha256"]:
            raise FileNotFoundError("装配包校验失败")
        return archive
    if role not in ("sldasm", "slddrw", "pdf", "views", "bom", "evidence") or role not in files:
        raise FileNotFoundError("没有此交付文件")
    target = package / files[role]
    if not target.is_file():
        raise FileNotFoundError("没有此交付文件")
    return target


def close_package(app, package, names=(FILES["sldasm"], FILES["housing"], FILES["shaft"])):
    from bridge.sw_session import cast

    for name in names:
        path = (package / name).resolve()
        for raw in app.GetDocuments() or ():
            doc = cast(raw, "IModelDoc2")
            if Path(doc.GetPathName()).resolve() == path:
                app.CloseDoc(doc.GetTitle())
                break
    if app.GetDocuments() or app.ActiveDoc is not None:
        raise RuntimeError("ASSEMBLY_OWNED_DOCUMENTS_REMAIN")


def _observe(session, package, plan, reports):
    from assembly.verification import _snapshot
    from bridge.sw_session import cast
    from . import reconstruction

    observed = {}
    bom = {}
    paths = {name: (package / FILES[name]).resolve() for name in plan["components"]}
    for raw in session.assembly.GetComponents(True) or ():
        comp = cast(raw, "IComponent2")
        path = Path(comp.GetPathName()).resolve()
        name = next((key for key, value in paths.items() if value == path), None)
        if name is None or name in observed:
            raise RuntimeError("ASSEMBLY_DEPENDENCY_MISMATCH: " + str(path))
        part = cast(comp.GetModelDoc2(), "IModelDoc2")
        observation = reconstruction.observe(part, plan["components"][name]["requirements"])
        observed[name] = observation["drawing_requirements"]
        if reconstruction.verdict(reports[name], observation) != "nominal_geometry_passed":
            raise RuntimeError("ASSEMBLY_COMPONENT_GEOMETRY_MISMATCH: " + name)
        bom[path.name] = 1
    if set(observed) != set(paths):
        raise RuntimeError("ASSEMBLY_COMPONENT_MISSING")
    values = plan["instruction"]["parameters"]
    fit = _snapshot(session, {**values, "total_h": values["sleeve_h"]}, values["shaft_d"] / 2)
    if not (fit["fixed_housing"] and fit["shaft_constraint_status"] == 2
            and fit["alignment"]["ok"] and fit["clearance"]["ok"]
            and fit["interference"]["count"] == 0):
        raise RuntimeError("ASSEMBLY_FIT_OR_INTERFERENCE_MISMATCH")
    return dict(components=observed, bom=bom, fit=fit)


def _reopen(base, package, plan, reports):
    from assembly.session import AssemblySession
    from bridge.sw_session import cast

    session = AssemblySession(visible=True, base_session=base)
    path = package / FILES["sldasm"]
    try:
        raw = base.app.OpenDoc6(str(path), 2, 3, "", 0, 0)
        session.model = cast(raw, "IModelDoc2")
        session.assembly = cast(raw, "IAssemblyDoc")
        if session.model is None or Path(session.model.GetPathName()).resolve() != path.resolve():
            raise RuntimeError("ASSEMBLY_REOPEN_FAILED")
        base.require_active_document(session.model)
        if not session.model.ForceRebuild3(False):
            raise RuntimeError("ASSEMBLY_REBUILD_FAILED")
        return session, _observe(session, package, plan, reports)
    except Exception:
        close_package(base.app, package)
        raise


def execute(plan, run_dir, progress, native_pid):
    site.addsitedir(str(workflow.ROOT / "output/p1_runtime/pywin32"))
    import pythoncom
    from assembly.session import AssemblySession
    from assembly.verification import mate_fixture
    from bridge.sw_session import cast
    from . import artifacts, builder, drawing_requirements, part_task_views

    plan_path = run_dir.parent / "plan.json"
    sources = [drawing_requirements.source_path(row["path"]) for row in plan["requirements"]["sources"]]
    package = run_dir / "package"
    package.mkdir(parents=True, exist_ok=False)
    progress("guarding", native_pid=native_pid)
    pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
    try:
        with native_session_guard.session(native_pid, visible=True, inputs=[plan_path, *sources],
                                          instruction=plan["instruction"]) as (base, receipt):
            if workflow.sha(plan_path) != plan["plan_sha256"] or drawing_requirements.source_errors(plan["requirements"]):
                raise RuntimeError("CONFIRMED_PLAN_CHANGED_BEFORE_CAD")
            progress("building", current_step="COMPONENTS", session_receipt=str(receipt))
            reports = {}
            for name, item in plan["components"].items():
                report = builder.build(item["instruction"], session=base, out_dir=run_dir / name, visible=True)
                if not report.get("accepted") or not artifacts.verify_manifest(report["artifact_manifest"])["ok"]:
                    raise RuntimeError("ASSEMBLY_COMPONENT_BUILD_NOT_ACCEPTED: " + name)
                base.require_active_document(base.model)
                base.close_current()
                if base.app.GetDocuments():
                    raise RuntimeError("COMPONENT_DOCUMENT_DID_NOT_CLOSE")
                shutil.copyfile(report["saved"], package / FILES[name])
                reports[name] = report

            progress("building", current_step="MATES", execution={"features": [{"id": "COMPONENTS", "ok": True}]})
            session = AssemblySession(visible=True, base_session=base)
            values = plan["instruction"]["parameters"]
            native = package / FILES["sldasm"]
            try:
                session.new_assembly()
                housing = cast(session.add_component(str(package / FILES["housing"])), "IComponent2")
                shaft = cast(session.add_component(str(package / FILES["shaft"]), [0, 0, 3]), "IComponent2")
                mate_fixture(session, housing, shaft, values["bore_d"] / 2, values["shaft_d"] / 2)
                if not session.model.ForceRebuild3(False):
                    raise RuntimeError("ASSEMBLY_REBUILD_FAILED")
                before = _observe(session, package, plan, reports)
                if not session.save(native)[0]:
                    raise RuntimeError("ASSEMBLY_SAVE_FAILED")
            finally:
                session.close()
            close_package(base.app, package)
            hashes = {role: workflow.sha(package / FILES[role]) for role in ("sldasm", "housing", "shaft")}

            progress("reopening", current_step=None, execution={"features": [
                {"id": "COMPONENTS", "ok": True}, {"id": "MATES", "ok": True},
            ]})
            reopened, after = _reopen(base, package, plan, reports)
            preview_error = None
            try:
                base.model = reopened.model
                try:
                    part_task_views.capture(base, native, run_dir, hashes["sldasm"])
                except part_task_views.PreviewUnavailable as exc:
                    preview_error = str(exc)
            finally:
                base.model = None
                close_package(base.app, package)

            relocated = run_dir / "relocated"
            shutil.copytree(package, relocated)
            try:
                _, portable = _reopen(base, relocated, plan, reports)
            finally:
                close_package(base.app, relocated)
            for folder in (package, relocated):
                if any(workflow.sha(folder / FILES[role]) != digest for role, digest in hashes.items()):
                    raise RuntimeError("READ_ONLY_ASSEMBLY_OR_PART_CHANGED")
            if before["bom"] != after["bom"] or after["bom"] != portable["bom"]:
                raise RuntimeError("ASSEMBLY_BOM_CHANGED")
    finally:
        pythoncom.CoUninitialize()

    evidence = dict(status="accepted", observed=before, reopened=after, relocated=portable,
                    native_sha256=hashes, mechanical_status="not_run")
    workflow.atomic(package / FILES["evidence"], evidence)
    with (package / FILES["bom"]).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["零件文件", "数量"])
        writer.writerows(sorted(after["bom"].items()))
    checks = (
        "两件零件实测及装配引用", "两个原生配合与同心齐平", "24 点径向间隙", "无正体积干涉", "BOM 与副本重开",
    )
    return seal_bundle(run_dir, ARCHIVE, checks, preview_error)


def seal_bundle(run_dir, archive_name, checks, preview_error=None):
    package = run_dir / "package"
    files = workflow.inventory(package)
    archive = run_dir / archive_name
    with ZipFile(archive, "x", ZIP_DEFLATED) as zipped:
        for entry in files:
            zipped.write(package / entry["path"], entry["path"])
    with ZipFile(archive) as zipped:
        if (zipped.namelist() != [entry["path"] for entry in files]
                or any(sha256(zipped.read(entry["path"])).hexdigest() != entry["sha256"] for entry in files)):
            raise RuntimeError("ASSEMBLY_ARCHIVE_VERIFICATION_FAILED")
    manifest = run_dir / "manifest.json"
    workflow.atomic(manifest, dict(files=files, zip_sha256=workflow.sha(archive)))
    return dict(status="accepted", stage="validation_complete",
                validation={"checks": [dict(label=label, status="passed") for label in checks]},
                manifest_sha256=workflow.sha(manifest), preview_error=preview_error)
