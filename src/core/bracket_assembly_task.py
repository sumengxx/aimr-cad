"""Adapt the accepted CSWA Q4 native package to a confirmed workbench task."""

import csv
import math
import shutil
import site
from pathlib import Path

from . import assembly_task, drawing_requirements, native_session_guard, workflow_runner as workflow


FILES = dict(sldasm="Q4_Assembly.SLDASM", slddrw="Q4_Assembly.SLDDRW",
             bracket="Bracket.SLDPRT", pin="Pin.SLDPRT", bom="bom.csv", evidence="acceptance.json")
ARCHIVE = "three_brackets.zip"
SOURCE = "deliverables/cswa_brackets_q4_20261108"
EXPECTED = "output/reconstruction/small_assembly_cswa_q4_20261107/Q4_EXPECTED.json"
NATIVE_ROLES = ("slddrw", "sldasm", "bracket", "pin")
SOURCE_HASHES = {
    f"{SOURCE}/{FILES['sldasm']}": "0090a1c7a61a062d8b43fe717d4736774a17d8da7c5eab0212ef735c28afe0f1",
    f"{SOURCE}/{FILES['slddrw']}": "b3d62953a52704171422178a0700d96311b4c5222e6095397da2346a1a6e7975",
    f"{SOURCE}/{FILES['bracket']}": "99351f2534b8f8ef5d8f51cfd284489e433238174b3d1260aeb3c82d1c3a8191",
    f"{SOURCE}/{FILES['pin']}": "6feb6b398b70b45586849ce28587059574d5e44f8f3a8e35c848586fde81e9f3",
    EXPECTED: "7820cc68e671c63c6fcc9d9ee8cc27a862a6418bb4b98baea0712e4b125d74cb",
}
INSTANCES = {"B1": "Bracket-1", "B2": "Bracket-2", "B3": "Bracket-3", "P1": "Pin-1", "P2": "Pin-2"}
MATE_TYPES = {"Axis": 1, "Gap": 5, "Angle": 6, "PinAxis": 1, "PinCap": 0}
PIN_NOTE = "Nominal pins DIA 10 x {length:g}. Ends flush with outside faces."


def plan(params, source):
    gap = params["bracket_gap"]
    if type(gap) not in (int, float) or gap not in (1, 1.5):
        raise ValueError("三支架两销示例支持 1 或 1.5 mm 两种支架间隙")
    sources = [{"path": path, "sha256": digest} for path, digest in SOURCE_HASHES.items()]
    from . import drawing_requirements
    if drawing_requirements.source_errors({"sources": sources}):
        raise ValueError("三支架两销的已验收模板或测量基线缺失或已改变")
    return dict(instruction=dict(family="three_brackets", parameters=params, pin_length_mm=4 + gap, angle_deg=45),
                requirements=dict(sources=[source, *sources]))


def artifact(run_dir, task, role):
    return assembly_task.artifact(run_dir, task, role, files=FILES, archive_name=ARCHIVE)


def _activate(base, doc):
    base.app.ActivateDoc2(doc.GetTitle(), False, 0)
    base.require_active_document(doc)


def _mates(model):
    from bridge.sw_session import cast
    from .native_feature_state import features

    found = {}
    for group in features(model):
        if group.GetTypeName2() == "MateGroup":
            child = cast(group.GetFirstSubFeature(), "IFeature")
            while child is not None:
                mate = cast(child.GetSpecificFeature2(), "IMate2")
                if mate is not None:
                    if str(child.Name) in found:
                        raise RuntimeError("BRACKET_DUPLICATE_MATE")
                    found[str(child.Name)] = (child, int(mate.Type), int(mate.GetMateEntityCount()))
                child = cast(child.GetNextSubFeature(), "IFeature")
    return found


def _dimension(feature):
    from bridge.sw_session import cast

    display = cast(feature.GetFirstDisplayDimension(), "IDisplayDimension")
    if display is None:
        raise RuntimeError("BRACKET_MATE_DIMENSION_MISSING")
    return cast(display.GetDimension2(0), "IDimension")


def _open(base, package, readonly):
    from bridge.sw_session import cast
    from drawing.session import DrawingSession

    drawing = DrawingSession(base_session=base)
    draw_path = (package / FILES["slddrw"]).resolve()
    raw = base.app.OpenDoc6(str(draw_path), 3, 3 if readonly else 1, "", 0, 0)
    drawing.model = cast(raw, "IModelDoc2")
    drawing.drawing = cast(raw, "IDrawingDoc")
    if drawing.model is None or Path(drawing.model.GetPathName()).resolve() != draw_path:
        raise RuntimeError("BRACKET_DRAWING_OPEN_FAILED")
    assembly_path = (package / FILES["sldasm"]).resolve()
    assembly = cast(base.app.GetOpenDocumentByName(str(assembly_path)), "IModelDoc2")
    if assembly is None or Path(assembly.GetPathName()).resolve() != assembly_path:
        raise RuntimeError("BRACKET_DRAWING_ASSEMBLY_REFERENCE_MISMATCH")
    return drawing, assembly


def _components(assembly, package):
    from bridge.sw_session import cast

    raw = cast(assembly, "IAssemblyDoc").GetComponents(True) or ()
    named = {str(comp.Name2): comp for comp in (cast(item, "IComponent2") for item in raw)}
    if len(raw) != 5 or set(named) != set(INSTANCES.values()):
        raise RuntimeError("BRACKET_INSTANCE_MISMATCH")
    components = {key: named[name] for key, name in INSTANCES.items()}
    for key, comp in components.items():
        role = "bracket" if key.startswith("B") else "pin"
        if Path(comp.GetPathName()).resolve() != (package / FILES[role]).resolve():
            raise RuntimeError("BRACKET_COMPONENT_REFERENCE_MISMATCH: " + key)
    return components


def _save(doc):
    result = doc.Save3(1, 0, 0)
    ok = result[0] if isinstance(result, (tuple, list)) else result
    if not ok:
        raise RuntimeError("BRACKET_NATIVE_SAVE_FAILED: " + doc.GetTitle())


def _edit_variant(base, drawing, assembly, components, gap):
    import pythoncom
    from bridge.sw_session import cast

    pin = cast(components["P1"].GetModelDoc2(), "IModelDoc2")
    _activate(base, pin)
    feature = cast(cast(pin, "IPartDoc").FeatureByName("PIN_LENGTH"), "IFeature")
    definition = cast(feature.GetDefinition(), "IExtrudeFeatureData2")
    if definition.GetEndCondition(True) != 0 or abs(definition.GetDepth(True) * 1000 - 5) > .001:
        raise RuntimeError("BRACKET_PIN_BASELINE_LENGTH_MISMATCH")
    definition.SetDepth(True, (4 + gap) / 1000)
    if not feature.ModifyDefinition(definition, pin, None) or not pin.ForceRebuild3(False):
        raise RuntimeError("BRACKET_PIN_REBUILD_FAILED")
    _save(pin)

    _activate(base, assembly)
    mates = _mates(assembly)
    for name in ("Gap1", "Gap2"):
        if _dimension(mates[name][0]).SetSystemValue3(gap / 1000, 1, pythoncom.Empty) != 0:
            raise RuntimeError("BRACKET_GAP_EDIT_FAILED: " + name)
    if not assembly.ForceRebuild3(False):
        raise RuntimeError("BRACKET_ASSEMBLY_REBUILD_FAILED")
    _save(assembly)

    drawing.activate_drawing()
    notes = [note for note in drawing.notes() if str(note.GetText()) == PIN_NOTE.format(length=5)]
    if len(notes) != 1:
        raise RuntimeError("BRACKET_PIN_CALLOUT_NOT_FOUND")
    notes[0].SetText(PIN_NOTE.format(length=4 + gap))
    if not drawing.model.ForceRebuild3(False):
        raise RuntimeError("BRACKET_DRAWING_REBUILD_FAILED")
    _save(drawing.model)


def _observe(base, package, drawing, assembly, gap, targets):
    from assembly.verification import interference
    from bridge.sw_session import cast
    from drawing import assembly_coverage
    from . import api_functions as api

    _activate(base, assembly)
    components = _components(assembly, package)
    poses = {}
    for key, comp in components.items():
        expected = targets[key]
        data = list(cast(comp.Transform2, "IMathTransform").ArrayData)
        bracket = key.startswith("B")
        axes = (0, 1, 2) if bracket else (2,)
        if (len(data) != 16 or abs(data[12] - 1) > 1e-9
                or math.dist([v * 1000 for v in data[9:12]], expected["origin_mm"]) >= .005
                or any(math.dist(data[i*3:i*3+3], expected["rotation"][i]) >= 1e-5 for i in axes)
                or bool(comp.IsFixed()) != (key == "B1") or int(comp.GetConstrainedStatus()) != (3 if bracket else 2)):
            raise RuntimeError("BRACKET_POSE_OR_CONSTRAINT_MISMATCH: " + key)
        poses[key] = dict(instance=str(comp.Name2), transform=data, reference=str(comp.GetPathName()))
    pin = cast(components["P1"].GetModelDoc2(), "IModelDoc2")
    dims, _ = api.read_part_box_m(pin)
    if math.dist([v * 1000 for v in dims], [10, 10, 4 + gap]) >= .005 or api.body_count(pin) != 1:
        raise RuntimeError("BRACKET_PIN_GEOMETRY_MISMATCH")
    mates = _mates(assembly)
    wanted = {f"{prefix}{i}": kind for i in (1, 2) for prefix, kind in MATE_TYPES.items()}
    if set(mates) != set(wanted):
        raise RuntimeError("BRACKET_MATE_SET_MISMATCH")
    observed_mates = {}
    for name, (feature, mate_type, count) in mates.items():
        if mate_type != wanted[name] or count != 2 or feature.GetErrorCode2()[0] != 0:
            raise RuntimeError("BRACKET_MATE_READBACK_FAILED: " + name)
        value = None
        if mate_type in (5, 6):
            native = float(_dimension(feature).SystemValue)
            value = native * 1000 if mate_type == 5 else math.degrees(native)
            if abs(value - (gap if mate_type == 5 else 45)) >= .0005:
                raise RuntimeError("BRACKET_MATE_VALUE_MISMATCH: " + name)
        observed_mates[name] = dict(type=mate_type, entities=count, value=value)
    overlap = interference(cast(assembly, "IAssemblyDoc"))
    if overlap["count"]:
        raise RuntimeError("BRACKET_INTERFERENCE")

    drawing.activate_drawing()
    rows = assembly_coverage.observe(drawing, assembly)
    contract = dict(version=1, mode="parts_only", assembly=str((package / FILES["sldasm"]).resolve()),
                    configuration=rows["configuration"], components=rows["components"], pending_items=[])
    coverage = assembly_coverage.evaluate(contract, rows)
    bundles = [row for table in rows["tables"] for row in table["rows"]]
    groups = {frozenset(row["components"]): row["quantity"] for row in bundles}
    want = {frozenset(name for key, name in INSTANCES.items() if key.startswith(prefix)): count
            for prefix, count in (("B", 3), ("P", 2))}
    if not coverage["ok"] or groups != want or len(bundles) != 2 or len(rows["balloons"]) != 2:
        raise RuntimeError("BRACKET_NATIVE_BOM_MISMATCH")
    actual_notes = list(drawing.notes())
    if sum(str(note.GetText()) == PIN_NOTE.format(length=4 + gap) for note in actual_notes) != 1:
        raise RuntimeError("BRACKET_DRAWING_PIN_LENGTH_MISMATCH")
    links = {}
    for name in ("Gap1", "Gap2", "Angle1", "Angle2"):
        matches = [note for note in actual_notes if f'"CSWA_{name}"' in str(note.PropertyLinkedText)]
        if len(matches) != 1:
            raise RuntimeError("BRACKET_DRAWING_LINK_MISSING: " + name)
        note = matches[0]
        annotation = cast(note.GetAnnotation(), "IAnnotation")
        text = str(note.GetText())
        numeric = text.partition("=")[2].strip().lower()
        numeric = numeric.replace("mm", "").replace("deg", "").replace("°", "").replace(",", ".")
        if annotation.IsDangling() or abs(float(numeric) - (gap if name.startswith("Gap") else 45)) >= .005:
            raise RuntimeError("BRACKET_DRAWING_LINK_VALUE_MISMATCH: " + name)
        links[name] = text
    return dict(components=poses, mates=observed_mates, interference=overlap, pin_length_mm=dims[2]*1000,
                native_bom=rows, bom_coverage=coverage, drawing_links=links)


def execute(plan, run_dir, progress, native_pid):
    site.addsitedir(str(workflow.ROOT / "output/p1_runtime/pywin32"))
    import pythoncom
    from . import drawing_requirements, part_task_views

    plan_path = run_dir.parent / "plan.json"
    inputs = [drawing_requirements.source_path(item["path"]) for item in plan["requirements"]["sources"]]
    package = run_dir / "package"
    package.mkdir(parents=True, exist_ok=False)
    names = tuple(FILES[role] for role in NATIVE_ROLES)
    gap = plan["instruction"]["parameters"]["bracket_gap"]
    progress("guarding", native_pid=native_pid)
    pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
    try:
        with native_session_guard.session(native_pid, visible=True, inputs=[plan_path, *inputs],
                                          instruction=plan["instruction"]) as (base, receipt):
            if workflow.sha(plan_path) != plan["plan_sha256"] or drawing_requirements.source_errors(plan["requirements"]):
                raise RuntimeError("BRACKET_CONFIRMED_INPUT_CHANGED")
            for name in names:
                relative = f"{SOURCE}/{name}"
                copy = package / name
                shutil.copyfile(workflow.ROOT / relative, copy)
                if workflow.sha(copy) != SOURCE_HASHES[relative]:
                    raise RuntimeError("BRACKET_TEMPLATE_COPY_MISMATCH")
            expected = workflow.read(workflow.ROOT / EXPECTED)
            targets = expected["variant" if gap == 1.5 else "baseline"]
            progress("building", current_step="BRACKET_UPDATE", session_receipt=str(receipt))
            try:
                drawing, assembly = _open(base, package, readonly=(gap == 1))
                components = _components(assembly, package)
                if gap == 1.5:
                    _edit_variant(base, drawing, assembly, components, gap)
                observed = _observe(base, package, drawing, assembly, gap, targets)
            finally:
                assembly_task.close_package(base.app, package, names)

            progress("reopening", current_step="BRACKET_DRAWING",
                     execution={"features": [{"id": "BRACKET_UPDATE", "ok": True}]})
            hashes = {name: workflow.sha(package / name) for name in names}
            preview_error = None
            try:
                drawing, assembly = _open(base, package, readonly=True)
                reopened = _observe(base, package, drawing, assembly, gap, targets)
                _activate(base, assembly)
                native = package / FILES["sldasm"]
                base.model = assembly
                try:
                    part_task_views.capture(base, native, run_dir, hashes[native.name])
                except part_task_views.PreviewUnavailable as exc:
                    preview_error = str(exc)
            finally:
                base.model = None
                assembly_task.close_package(base.app, package, names)

            relocated = run_dir / "relocated"
            shutil.copytree(package, relocated)
            try:
                drawing, assembly = _open(base, relocated, readonly=True)
                portable = _observe(base, relocated, drawing, assembly, gap, targets)
            finally:
                assembly_task.close_package(base.app, relocated, names)
            for folder in (package, relocated):
                if any(workflow.sha(folder / name) != digest for name, digest in hashes.items()):
                    raise RuntimeError("BRACKET_READ_ONLY_HASH_CHANGED")
    finally:
        pythoncom.CoUninitialize()

    workflow.atomic(package / FILES["evidence"], dict(status="accepted", observed=observed, reopened=reopened,
                    relocated=portable, native_sha256=hashes, mechanical_status="not_run"))
    with (package / FILES["bom"]).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["零件文件", "数量"])
        observations = reopened["native_bom"]["components"]
        for role in ("bracket", "pin"):
            name = FILES[role]
            writer.writerow([name, sum(Path(row["model"]).name.casefold() == name.casefold() for row in observations)])
    checks = ("三支架、两销及其原生引用", "10 条原生配合及两处距离和角度", "销长与装配位置",
              "零干涉", "原生工程图 BOM、气泡及关联尺寸", "只读重开和同机换目录复验")
    result = assembly_task.seal_bundle(run_dir, ARCHIVE, checks, preview_error)
    result["current_step"] = None
    result["execution"] = {"features": [{"id": step, "ok": True} for step in ("BRACKET_UPDATE", "BRACKET_DRAWING")]}
    return result
