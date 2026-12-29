"""MCP entry points for source-audited SolidWorks part reconstruction."""
from __future__ import annotations

import importlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from . import reconstruction, solidworks_native_edit as native_edit, workflow_runner as workflow

MCP_SERVER_NAME = "aimr-solidworks-agent"
MCP_SERVER_VERSION = "0.1.0"
MCP_PROTOCOL_VERSION = "2024-11-05"


def make_json_result(payload, *, is_error=False):
    result = dict(content=[dict(type="text", text=json.dumps(payload, ensure_ascii=False))])
    if is_error:
        result["isError"] = True
    return result

GUIDE = """1. 固定原图、页码和 SHA-256。对大图调用 cad_crop_drawing_region，先看有重叠的网格，再用 box 检查 BOM、详图和剖面。逐项记录来源、视图方向、单位及基准；遇铸件筋板与复合剖面时，先在主视图定位剖切线作用域（section_scopes），按 GB/T 4458.6 区分纵剖实心筋与空腔，严禁直接整圈回转复合剖面。
2. 用 solidworks_init_reconstruction_draft 创建 v3 四件套。依据原图填写特征、读图审查、尺寸任务契约和独立几何检查。只录入明示值和有证据的唯一推导；对筋根/耳座/流道交汇区补充 junction_continuity（must_be_solid 与 must_be_void 关键探针），外部加强筋先贯入母体再切内腔/流道，禁止盲拉固定深度留筋背暗空。
3. 用 solidworks_preflight_reconstruction 核对待确认项、剖切作用域告警与交汇连续性门禁。只有 ready_for_native 会返回 preflight_sha256。输入或执行代码变化后重新预检。
4. 获得建模授权后，用 solidworks_get_native_host 核对实时 PID 与守卫，再用新 run_id 调用 solidworks_build_reconstruction。长任务设 async_mode=true，按原 run_id 查询 solidworks_read_reconstruction_result。仅在 native_geometry_verified 为 true 时报告通过；对 STEP 可补充 occ_slice_section 做同位纵横剖切片复核筋背暗空与流道净空。
5. 单件核验后，用 solidworks_assemble_editable 的 preflight 检查组件、基座和配合面。获得装配授权后以同一指纹和实时 PID 提交 build，核对只读重开的配合树与干涉记录。
"""

ASSEMBLY_GUIDE = """准备声明式装配计划。为每个实例提供已验证的原生零件、位姿和配合面；只固定基座。
静态随动件通过同轴、贴合等原生面配合与基座连接。先调用 solidworks_assemble_editable(mode=preflight)。
清除预检问题并取得用户授权后，使用实时 PID、新 run_id 和预检指纹提交 build。
核对 editable_mates_verified、重开配合数、干涉及证据路径。"""

_RUN_ID = {"type": "string", "pattern": r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$"}
_PLAN = {
    "batch_path": {"type": "string", "description": "examples/、output/ 或授权工程目录内的单件 v3 批次 JSON"},
    "resume_checkpoint": {"type": "string", "description": "可选。现有 output/reconstruction/ 内的检查点清单"},
}
_SHA = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
_PID = {"type": "integer", "minimum": 1}
_TEXT = {"type": "string", "minLength": 1}
_PAGE = {"type": "integer", "minimum": 1, "default": 1}
_VIEWS = ["front", "top", "section"]
_ASSESSMENTS = ["unseen_drawing_trial", "known_reference_transfer"]
_DIMENSION = dict(type="object", additionalProperties=False,
                  properties=dict(id=_TEXT, value={"type": "number"},
                                  unit={"enum": list(reconstruction.task_requirements.UNITS)},
                                  source_view=_TEXT, note=_TEXT),
                  required=["id", "value", "unit", "source_view", "note"])


def _tool(name, description, properties, required, *, writes=False):
    return dict(name=name, description=description, inputSchema=dict(type="object", properties=properties,
                required=required, additionalProperties=False),
                annotations=dict(readOnlyHint=not writes, destructiveHint=False, idempotentHint=not writes,
                                 openWorldHint=False))


def get_tool_definitions():
    return [
        _tool("solidworks_reconstruction_guide", "获取第一次用 SolidWorks 从工程图重建原生零件的工作流程。", {}, []),
        _tool("solidworks_preflight_reconstruction", "核对图纸来源、尺寸闭合、特征覆盖及独立验收计划。纯离线，无 COM。",
              _PLAN, ["batch_path"]),
        _tool("solidworks_get_native_host", "查询当前 SolidWorks PID、求解进程和待审查的原生操作记录，无 COM。",
              {}, []),
        _tool("solidworks_build_reconstruction", "用预检指纹执行受守卫保护的原生单件建模、量测和只读重开。支持后台执行。",
              {**_PLAN, "preflight_sha256": _SHA, "native_pid": _PID, "run_id": _RUN_ID,
               "async_mode": {"type": "boolean", "default": False}},
              ["batch_path", "preflight_sha256", "native_pid", "run_id"], writes=True),
        _tool("solidworks_read_reconstruction_result", "按 run_id 读取已记录的实测、重开与交付证据，无 COM。",
              {"run_id": _RUN_ID}, ["run_id"]),
        _tool("cad_crop_drawing_region", "离线裁切图纸，返回原图 SHA 和局部图坐标。",
              dict(source_path=_TEXT, mode={"enum": ["grid", "box"]},
                   rows=dict(type="integer", minimum=1, maximum=4, default=2),
                   cols=dict(type="integer", minimum=1, maximum=4, default=2),
                   overlap_pct=dict(type="number", minimum=0, maximum=30, default=10),
                   box_norm=dict(type="array", minItems=4, maxItems=4,
                                 items=dict(type="number", minimum=0, maximum=1)),
                   scale=dict(type="number", minimum=1, maximum=4, default=2),
                   page=_PAGE, output_dir=_TEXT), ["source_path", "mode"], writes=True),
        _tool("solidworks_init_reconstruction_draft", "生成源图绑定的 v3 四件套与待确认项。纯离线。",
              dict(source_path=_TEXT, part_id=_RUN_ID, part_name=_TEXT, output_dir=_TEXT,
                   views=dict(type="array", items=_TEXT, minItems=1, maxItems=32, default=_VIEWS),
                   assessment=dict(enum=_ASSESSMENTS, default=_ASSESSMENTS[0]), page=_PAGE,
                   known_dimensions=dict(type="array", maxItems=127, items=_DIMENSION)),
              ["source_path", "part_id", "part_name"], writes=True),
        _tool("solidworks_assemble_editable", "预检后生成带可编辑配合的原生装配并独立重开。preflight 模式纯离线。",
              dict(mode={"enum": ["preflight", "build"]}, plan_path=_TEXT, preflight_sha256=_SHA,
                   native_pid=_PID, run_id=_RUN_ID), ["mode", "plan_path"], writes=True),
        _tool("solidworks_edit_part",
              "受守卫的原生 SolidWorks 在位局部改参/补圆角倒角工具（edit_cut_depth / edit_dimension / add_fillet / add_chamfer，副本事务不破坏原件 + 只读重开独立验收）。preflight 纯离线，inspect 只读体检特征树/尺寸/锐边清单，apply 支持 async_mode=true 后台执行并用 mode=status + run_id 回读验收。",
              dict(mode={"enum": ["preflight", "inspect", "apply", "status"]}, plan_path=_TEXT, preflight_sha256=_SHA,
                   native_pid=_PID, run_id=_RUN_ID, async_mode={"type": "boolean", "default": False}),
              ["mode"], writes=True),
    ]


def _number(args, key, default, low, high, *, integer=False):
    value = args.get(key, default)
    types = (int,) if integer else (int, float)
    if type(value) not in types or not low <= value <= high:
        raise ValueError(f"{key} must be between {low} and {high}")
    return value


def _drawing_path(args):
    path = reconstruction.workspace_path(args["source_path"])
    if not path.is_file() or path.suffix.casefold() not in {
            ".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".pdf"}:
        raise ValueError("DRAWING_REQUIRES_IMAGE_OR_PDF")
    return path


def _output_directory(args, root, default):
    workspace = reconstruction.user_workspace()
    base = workspace or root / "output"
    raw = Path(args.get("output_dir", default))
    if workspace is None and raw.parts and raw.parts[0] == "output":
        raw = root / raw
    return reconstruction.bounded_path(base, raw)


def _drawing_image(path, data, page, scale):
    from PIL import Image, ImageOps

    if path.suffix.casefold() == ".pdf":
        try:
            pdf = importlib.import_module("pymupdf")
        except ImportError:
            try:
                pdf = importlib.import_module("fitz")
            except ImportError as exc:
                raise ValueError("PDF 裁切需要安装 PyMuPDF (fitz)") from exc
        with pdf.open(stream=data, filetype="pdf") as document:
            if page > len(document):
                raise ValueError("DRAWING_PAGE_OUT_OF_RANGE")
            pdf_page = document[page - 1]
            zoom = 2 * scale
            if pdf_page.rect.width * pdf_page.rect.height * zoom**2 > 64_000_000:
                raise ValueError("DRAWING_RASTER_TOO_LARGE")
            pix = pdf_page.get_pixmap(matrix=pdf.Matrix(zoom, zoom), colorspace=pdf.csRGB)
            return Image.frombytes("RGB", (pix.width, pix.height), pix.samples), 1
    with Image.open(io.BytesIO(data)) as source:
        if page > getattr(source, "n_frames", 1):
            raise ValueError("DRAWING_PAGE_OUT_OF_RANGE")
        source.seek(page - 1)
        return ImageOps.exif_transpose(source).convert("RGB"), scale


def _crop(args, root):
    path = _drawing_path(args)
    page = _number(args, "page", 1, 1, 9999, integer=True)
    scale = _number(args, "scale", 2, 1, 4)
    rows = _number(args, "rows", 2, 1, 4, integer=True)
    cols = _number(args, "cols", 2, 1, 4, integer=True)
    overlap = _number(args, "overlap_pct", 10, 0, 30) / 200
    mode = args.get("mode")
    if mode == "box":
        box = args.get("box_norm")
        if (not isinstance(box, list) or len(box) != 4
                or any(type(x) not in (int, float) or not 0 <= x <= 1 for x in box)
                or box[0] >= box[2] or box[1] >= box[3]):
            raise ValueError("INVALID_NORMALIZED_BOX")
        boxes = [box]
    elif mode == "grid":
        boxes = [(max(0, (c-overlap)/cols), max(0, (r-overlap)/rows),
                  min(1, (c+1+overlap)/cols), min(1, (r+1+overlap)/rows))
                 for r in range(rows) for c in range(cols)]
    else:
        raise ValueError("INVALID_CROP_MODE")

    from PIL import Image

    directory = _output_directory(args, root, "crops")
    data = path.read_bytes()
    image, resize = _drawing_image(path, data, page, scale)
    with image:
        width, height = image.size
        bounds = [(math.floor(x0*width), math.floor(y0*height), math.ceil(x1*width), math.ceil(y1*height))
                  for x0, y0, x1, y1 in boxes]
        if sum(math.ceil((x1-x0)*resize) * math.ceil((y1-y0)*resize)
               for x0, y0, x1, y1 in bounds) > 128_000_000:
            raise ValueError("CROP_OUTPUT_TOO_LARGE: reduce scale or crop a smaller box")
        directory.mkdir(parents=True, exist_ok=True)
        crops = []
        prefix = uuid4().hex
        for index, bounds_px in enumerate(bounds, 1):
            tile = image.crop(bounds_px)
            if resize != 1:
                tile = tile.resize(tuple(math.ceil(n*resize) for n in tile.size), Image.Resampling.LANCZOS)
            target = directory / f"{prefix}_p{page}_{index:02}.png"
            with target.open("xb") as stream:
                tile.save(stream, format="PNG")
            crops.append(dict(path=str(target), bounds_px=list(bounds_px),
                              box_norm=[x/n for x, n in zip(bounds_px, (width, height, width, height))],
                              output_size_px=list(tile.size)))
    return dict(source_sha256=sha256(data).hexdigest(), image_size_px=[width, height], page=page,
                crops=crops, native_calls=0)


def _draft(args, root):
    path = _drawing_path(args)
    part_id, name = args.get("part_id"), args.get("part_name")
    if not isinstance(part_id, str) or not re.fullmatch(_RUN_ID["pattern"], part_id):
        raise ValueError("INVALID_PART_ID")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("PART_NAME_REQUIRED")
    views = args.get("views", _VIEWS)
    if (not isinstance(views, list) or not 1 <= len(views) <= 32
            or any(not isinstance(view, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,79}", view)
                   for view in views) or len(set(views)) != len(views)):
        raise ValueError("INVALID_OR_DUPLICATE_DRAWING_VIEW")
    assessment = args.get("assessment", _ASSESSMENTS[0])
    if assessment not in _ASSESSMENTS:
        raise ValueError("INVALID_ASSESSMENT")
    page = _number(args, "page", 1, 1, 9999, integer=True)
    directory = _output_directory(args, root, f"drafts/{part_id}")
    source_sha = workflow.sha(path)
    workspace = reconstruction.user_workspace()
    source = (f"@workspace/{path.relative_to(workspace).as_posix()}" if workspace and path.is_relative_to(workspace)
              else path.relative_to(root).as_posix())
    files = {key: directory / f"{key}.json" for key in ("batch", "requirements", "drawing_audit", "task_requirements")}
    refs = {key: (f"@workspace/{file.relative_to(workspace).as_posix()}" if workspace
                  else file.relative_to(root).as_posix()) for key, file in files.items()}

    known = args.get("known_dimensions", [])
    if not isinstance(known, list) or len(known) > 127:
        raise ValueError("INVALID_KNOWN_DIMENSIONS")
    units = reconstruction.task_requirements.UNITS
    audit_dimensions, task_dimensions = [], []
    dimension_ids = {"drawing_dimensions_remaining"}
    task_unit = None
    for row in known:
        if (not isinstance(row, dict) or set(row) != set(_DIMENSION["required"])
                or not isinstance(row["id"], str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,79}", row["id"])
                or row["id"] in dimension_ids or row["source_view"] not in views
                or not isinstance(row["unit"], str) or row["unit"] not in units
                or type(row["value"]) not in (int, float) or not math.isfinite(row["value"])
                or not isinstance(row["note"], str) or not row["note"].strip()):
            raise ValueError("INVALID_KNOWN_DIMENSION: supply a unique ID, finite value, unit, view and evidence")
        key, view = row["id"], row["source_view"]
        dimension_ids.add(key)
        evidence = f"p{page} {view}: {row['value']} {row['unit']} · {row['note']}"
        value_mm = float(Fraction(str(row["value"])) * units[row["unit"]])
        if not math.isfinite(value_mm):
            raise ValueError("NONFINITE_DIMENSION_IN_MM")
        audit_dimensions.append(dict(id=key, kind="given", unit="mm", value_mm=value_mm, view=view, evidence=evidence))
        task_dimensions.append(dict(id=key, status="known", value=value_mm, source=source, evidence=evidence))
        task_unit = "mm"

    pending = "drawing_dimensions_remaining"
    evidence = f"p{page} {views[0]}: 待逐视图复核尺寸、特征与关键测量。"
    audit_dimensions.append(dict(id=pending, kind="unknown", unit="mm", view=views[0], evidence=evidence))
    task_dimensions.append(dict(id=pending, status="unknown", source=source, evidence=evidence))
    drawing = dict(path=source, sha256=source_sha)
    requirements = dict(version=1, id=f"{part_id}_requirements", part=name, revision="draft",
                        sources=[{**drawing, "page": page}], checks=[
                            dict(id=pending, label="待确认原图和独立测量", source_view=views[0],
                                 metric="manual", status="unconfirmed", critical=True)])
    audit = dict(version=1, id=f"{part_id}_audit", scope="complete_part", sources=requirements["sources"],
                 views=[dict(id=view, label=view, reviewed=False) for view in views],
                 dimensions=audit_dimensions, equations=[], requirements=[
                     dict(id="drawing_coverage", view=views[0], evidence=evidence,
                          dimensions=[row["id"] for row in audit_dimensions], feature_ids=[],
                          check_ids=[pending], check_bindings=[])])
    task = dict(version=1, id=f"{part_id}_task", task="drawing_reconstruction", scope="linear_lengths",
                unit=task_unit, unit_evidence=(dict(source=source, evidence="已提供有单位的尺寸，按明示单位换算为 mm。")
                                               if task_unit else None),
                sources=[drawing], dimensions=task_dimensions, equations=[])
    batch = dict(schema_version=3, id=part_id, scope="nominal_drawing_geometry", assessment=assessment, items=[
        dict(id=part_id, role="reference", requirements_file=refs["requirements"], drawing_audit_file=refs["drawing_audit"],
             task_requirements_file=refs["task_requirements"],
             instruction=dict(version="2.0", unit="mm", name=name, features=[]))])

    directory.mkdir(parents=True, exist_ok=True)
    published = []
    try:
        # The batch is published last. Exclusive writes protect existing files.
        for key, payload in (("requirements", requirements), ("drawing_audit", audit),
                             ("task_requirements", task), ("batch", batch)):
            with files[key].open("x", encoding="utf-8") as stream:
                published.append(files[key])
                json.dump(payload, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write("\n")
    except (OSError, ValueError):
        for file in reversed(published):
            file.unlink()
        raise
    return dict(status="draft", source_sha256=source_sha, page=page, native_calls=0,
                **{f"{key}_path": str(file) for key, file in files.items()},
                next_step="调用 solidworks_preflight_reconstruction 查看阻断项。按原图补齐视图、尺寸、特征及独立测量后重新预检。")


def _load_plan(args, root):
    raw = args.get("batch_path")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("BATCH_PATH_REQUIRED")
    batch_path = reconstruction.workspace_path(raw)
    workspace = reconstruction.user_workspace()
    roots = [root / "examples", root / "output", *([workspace] if workspace is not None else [])]
    if not batch_path.is_file() or batch_path.suffix.casefold() != ".json" or not any(
            batch_path.is_relative_to(base) for base in roots):
        raise ValueError("AGENT_BATCH_REQUIRES_JSON_IN_EXAMPLES_OR_OUTPUT")
    batch = reconstruction.load_batch(batch_path)
    resumes = []
    if args.get("resume_checkpoint") is not None:
        if len(batch["items"]) != 1:
            raise ValueError("AGENT_REQUIRES_ONE_REFERENCE_PART")
        checkpoint = reconstruction.workspace_path(args["resume_checkpoint"])
        resumes = [f"{batch['items'][0]['id']}={checkpoint}"]
    batch = reconstruction.prepare_execution(batch, resume_specs=resumes)
    for filename in batch["input_bindings"]:
        reconstruction.workspace_path(filename)
    return batch_path, resumes, batch


def _preflight(args, root):
    _, _, batch = _load_plan(args, root)
    digest = reconstruction.agent_preflight_digest(batch)
    item = batch["items"][0]
    audit = item["drawing_audit_preflight"]
    task = item["task_requirements_preflight"]
    checks = item["requirements"]["checks"]
    reply = dict(
        status=item["preflight_status"], preflight_sha256=digest, item_id=item["id"],
        execution_mode=item["execution_mode"], resume_plan=item.get("resume_plan"),
        assessment=batch["assessment"], scope=batch["scope"], native_calls=0,
        drawing_sources=item["requirements"]["sources"],
        planned_feature_ids=[f["id"] for f in item["instruction"]["features"]],
        critical_check_ids=[check["id"] for check in checks if check["critical"]],
        unresolved=item["unresolved_critical_checks"],
        feature_plan_issues=item["compiler_preflight"]["issues"],
        drawing_audit_issues=audit["issues"],
        unresolved_drawing_requirements=[dict(id=row["id"], issues=row["issues"])
                                         for row in audit["requirements"] if row["in_scope"] and row["issues"]],
        unresolved_dimensions={key: row["status"] for key, row in audit["solver"]["dimensions"].items()
                               if row["status"] != "SOLVED_UNIQUE"},
        task_issues=task["issues"], task_source_unit=task["source_unit"],
        task_ambiguous_dimensions=task["ambiguous_dimensions"],
        section_scope_warnings=audit.get("section_scope_warnings", []),
        junction_continuity=[dict(id=j["id"], status=j["status"], issues=j["issues"])
                             for j in audit.get("junction_continuity", [])],
        warnings=item["preflight_warnings"],
    )
    return reply


def _run_paths(args, root):
    run_id = args.get("run_id")
    if not isinstance(run_id, str) or not re.fullmatch(_RUN_ID["pattern"], run_id, flags=re.ASCII):
        raise ValueError("INVALID_SOLIDWORKS_RUN_ID")
    name = "agent_" + run_id
    workspace = reconstruction.user_workspace()
    if workspace is not None:
        return (reconstruction.bounded_path(workspace, f".aimr_plugin/runs/{name}"),
                reconstruction.bounded_path(workspace, f"cad_deliverables/{name}"))
    return (reconstruction.bounded_path(root / "output/reconstruction", name),
            reconstruction.bounded_path(root / "deliverables", name))


def _result(out, delivery):
    state_path = reconstruction.bounded_path(out, "state.json")
    if not state_path.is_file():
        return dict(status="no_native_state", native_geometry_verified=False, run_directory=str(out))
    state = workflow.read(state_path)
    result = dict(status=state["stage"], state_path=str(state_path), error=state.get("error"),
                  scope=state.get("scope"), evidence_kind="recorded_run",
                  native_geometry_verified=False, items=[])
    for row in state["items"]:
        record = dict(id=row["id"], status=row["status"], sha256=row.get("sha256"),
                      read_only_reopen_verified=row.get("read_only_reopen_verified", False))
        for phase in ("observed", "reopened"):
            if phase in row:
                evidence = row[phase]
                record[phase] = dict(
                    actual={k: evidence["actual"].get(k) for k in ("dims_mm", "body_count", "volume_mm3")},
                    critical_checks=[dict(id=check["id"], status=check["status"])
                                     for check in evidence["drawing_requirements"]["checks"] if check["critical"]],
                )
        result["items"].append(record)
    receipt_path = reconstruction.bounded_path(out, "end_session_receipt.json")
    if state["stage"] == "completed" and receipt_path.is_file() and len(state["items"]) == 1:
        receipt = workflow.read(receipt_path)
        session_closed = (bool(state.get("source_digest")) and receipt.get("source_digest") == state["source_digest"]
                          and bool(state.get("native_pid")) and receipt.get("native_pid") == state["native_pid"]
                          and receipt.get("open_documents") == [] and receipt.get("assembly_pending") is False
                          and receipt.get("m3_guard") == "clear")
        row = state["items"][0]
        if not isinstance(row["id"], str) or not re.fullmatch(_RUN_ID["pattern"], row["id"]):
            raise ValueError("INVALID_RECORDED_ITEM_ID")
        model = reconstruction.bounded_path(delivery, f"{row['id']}/model.sldprt")
        evidence = reconstruction.bounded_path(delivery, f"{row['id']}/evidence.json")
        if (session_closed and row["status"] == "nominal_geometry_passed" and row["read_only_reopen_verified"]
                and evidence.is_file() and model.is_file() and workflow.sha(model) == row["sha256"]):
            result.update(native_geometry_verified=True, model_path=str(model),
                          evidence_path=str(evidence))
    return result


_JOBS = {}


def _worker_options(root):
    env = os.environ.copy()
    workspace = reconstruction.user_workspace()
    if workspace is not None:
        env[reconstruction.WORKSPACE_ENV] = str(workspace)
    env["AIMR_AGENT_PREFLIGHT"] = "1"
    return dict(cwd=root, stdin=subprocess.DEVNULL, env=env,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)


def _job_running(out, pid):
    child = _JOBS.get(out)
    if child is not None and child.pid == pid:
        return child.poll() is None
    # A reconnected MCP process has no child handle. Match both the PID and the
    # unique output path in the worker command line, since PIDs can be reused.
    if type(pid) is not int or pid <= 0:
        raise ValueError("INVALID_RECORDED_JOB_PID")
    if os.name == "nt":
        script = ("[Console]::OutputEncoding = [Text.UTF8Encoding]::new(); "
                  f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}' -ErrorAction Stop).CommandLine")
        command = ["powershell", "-NoProfile", "-NonInteractive", "-Command", script]
    else:
        command = ["ps", "-p", str(pid), "-o", "args="]
    completed = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=15,
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    if completed.returncode and (os.name == "nt" or completed.returncode != 1):
        raise RuntimeError("WORKER_PROCESS_INVENTORY_UNAVAILABLE")
    return "run_reconstruct.py" in completed.stdout and str(out / "worker") in completed.stdout


def _read_result(args, root):
    out, delivery = _run_paths(args, root)
    manifest = reconstruction.bounded_path(out, "agent_job.json")
    if not manifest.is_file():
        return _result(out, delivery)
    job = workflow.read(manifest)
    worker = reconstruction.bounded_path(out, "worker")
    result = _result(worker, delivery)
    result.update(worker_stage=result["status"], run_id=args["run_id"], job_pid=job.get("pid"),
                  run_directory=str(out))
    child = _JOBS.get(out)
    if result["native_geometry_verified"]:
        result["status"] = "completed"
    elif not job.get("error") and _job_running(out, job.get("pid")):
        result["status"] = "running"
    else:
        result["status"] = "failed"
        result["error"] = job.get("error") or result.get("error") or (
            "RECONSTRUCTION_EVIDENCE_INCOMPLETE_OR_FAILED")
        log = reconstruction.bounded_path(out, "worker.log")
        if log.is_file():
            with log.open("rb") as stream:
                stream.seek(max(0, log.stat().st_size - 2000))
                result["worker_message"] = stream.read().decode("utf-8", errors="replace").strip()
    if child is not None and child.poll() is not None:
        result["worker_exit_code"] = child.returncode
        _JOBS.pop(out)
    return result


def _build(args, root):
    out, delivery = _run_paths(args, root)
    if out.exists() or delivery.exists() or delivery.with_suffix(".zip").exists():
        raise ValueError("RUN_ID_ALREADY_USED: query solidworks_read_reconstruction_result")
    pid = args.get("native_pid")
    if type(pid) is not int or pid <= 0:
        raise ValueError("NATIVE_PID_REQUIRED")
    async_mode = args.get("async_mode", False)
    if type(async_mode) is not bool:
        raise ValueError("INVALID_ASYNC_MODE")
    batch_path, resumes, batch = _load_plan(args, root)
    digest = reconstruction.agent_preflight_digest(batch)
    if digest is None or digest != args.get("preflight_sha256"):
        raise ValueError("AGENT_PREFLIGHT_CHANGED_OR_BLOCKED")
    reconstruction.require_agent_native_host(pid)
    worker_out = out / "worker" if async_mode else out
    invocation = [sys.executable, "-B", "-X", "utf8", str(root / "run_reconstruct.py"), str(batch_path),
                  "--native-pid", str(pid), "--output", str(worker_out), "--delivery", str(delivery),
                  "--agent-preflight-sha256", digest]
    for resume in resumes:
        invocation.extend(("--resume", resume))
    options = _worker_options(root)
    if async_mode:
        out.mkdir(parents=True, exist_ok=False)
        job = dict(started_at=workflow.now(), batch_path=str(batch_path), preflight_sha256=digest)
        try:
            with (out / "worker.log").open("xb") as log:
                child = subprocess.Popen(invocation, **options, stdout=log, stderr=subprocess.STDOUT)
        except OSError as exc:
            workflow.atomic(out / "agent_job.json", {**job, "pid": None, "error": str(exc)})
            raise
        for finished in [key for key, process in _JOBS.items() if process.poll() is not None]:
            _JOBS.pop(finished)
        _JOBS[out] = child
        workflow.atomic(out / "agent_job.json", {**job, "pid": child.pid})
        return dict(status="running", run_id=args["run_id"], job_pid=child.pid, run_directory=str(out))
    completed = subprocess.run(invocation, **options, capture_output=True,
                               text=True, encoding="utf-8", errors="replace")
    result = _result(out, delivery)
    result["worker_exit_code"] = completed.returncode
    if not result["native_geometry_verified"]:
        result["worker_message"] = (completed.stderr or completed.stdout).strip()[-2000:]
    return result


def _host_status(args, root):
    result = reconstruction.agent_native_processes()
    guards = ("output/m3_bolt_probe/native_call_pending.json", "output/assembly_reconstruction/native_call_pending.json")
    result["pending_guards"] = [path for path in guards if (root / path).exists()]
    return dict(**result, native_calls=0)


def _assembly_component_path(raw, root):
    path = Path(raw)
    legacy = root / "deliverables"
    candidate = root / path
    if candidate.is_relative_to(legacy) and path.suffix.casefold() == ".sldprt":
        return reconstruction.bounded_path(legacy, candidate)
    return reconstruction.workspace_path(path)


def _assembly_preflight(raw_path, root):
    from . import workbench_assembly as assembly

    path = reconstruction.workspace_path(raw_path)
    workspace = reconstruction.user_workspace()
    if (path.suffix.casefold() != ".json" or not path.is_file()
            or not any(path.is_relative_to(base) for base in
                       (root / "examples", root / "output", workspace or root / "examples"))):
        raise ValueError("ASSEMBLY_PLAN_REQUIRES_JSON_IN_EXAMPLES_OUTPUT_OR_WORKSPACE")

    result = dict(status="blocked_assembly", preflight_sha256=None, component_count=0, mate_count=0,
                  fixed_components=[], issues=[], warnings=[], native_calls=0)
    try:
        with path.open("rb") as stream:
            data = stream.read(assembly.MAX_PLAN_BYTES + 1)
        if len(data) > assembly.MAX_PLAN_BYTES:
            raise ValueError("ASSEMBLY_PLAN_TOO_LARGE")
        plan = json.loads(data)
        if not isinstance(plan, dict):
            raise ValueError("ASSEMBLY_PLAN_REQUIRES_OBJECT")
        spec = plan.get("assembly", plan.get("spec", plan))
        if not isinstance(spec, dict):
            raise ValueError("ASSEMBLY_SPEC_REQUIRES_OBJECT")
        top = assembly._object_list(spec.get("top_parts", []), 96, "顶层零件")
        subs = assembly._object_list(spec.get("subassemblies", []), 32, "刚性子装")
        rows = top + [row for sub in subs for row in assembly._object_list(sub.get("parts"), 96, "子装零件")]
        fixed = [row.get("alias") for row in top + subs if row.get("fixed") is True]
        mates = assembly._object_list(spec.get("mates", []), 160, "装配配合")
        result.update(component_count=len(rows), mate_count=len(mates), fixed_components=fixed)
        if len(fixed) != 1 or ("base_component" in plan and fixed != [plan["base_component"]]):
            raise ValueError("ONLY_ONE_FIXED_BASE_ALLOWED")
        if not mates:
            raise ValueError("EDITABLE_MATES_REQUIRED")
        if len(rows) > 96:
            raise ValueError("ASSEMBLY_COMPONENT_LIMIT")
        counts = Counter(assembly._name(row.get("file"), assembly._FILE, "零件文件名") for row in rows)
        if len({name.casefold() for name in counts}) != len(counts):
            raise ValueError("CASE_INSENSITIVE_COMPONENT_FILE_COLLISION")
        if any(not mate.get("a") or not mate.get("b") for mate in mates):
            raise ValueError("EDITABLE_MATE_FACE_REFERENCES_REQUIRED")
        top_assembly = assembly._name(
            spec.get("top_assembly", assembly.FILES["sldasm"]),
            re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}\.sldasm", re.I), "装配文件名",
        )
        spec = assembly._assembly(spec, [dict(file=name, quantity=count) for name, count in counts.items()])
        spec["top_assembly"] = top_assembly

        bound = {}
        if "parts" in plan:
            for row in assembly._object_list(plan["parts"], 64, "零件绑定"):
                name = row.get("file")
                source = row.get("native", row)
                if (name not in counts or name in bound or row.get("quantity") != counts[name]
                        or not isinstance(source, dict) or not {"path", "sha256"} <= source.keys()):
                    raise ValueError("ASSEMBLY_REQUIRES_BOUND_NATIVE_PARTS")
                bound[name] = source
            if bound.keys() != counts.keys():
                raise ValueError("ASSEMBLY_PART_BINDINGS_INCOMPLETE")
        elif not counts:
            raise ValueError("ASSEMBLY_REQUIRES_COMPONENTS")

        directories = plan.get("source_dirs", ["."])
        if (not isinstance(directories, list) or not 1 <= len(directories) <= 16
                or any(not isinstance(directory, str) or not directory for directory in directories)):
            raise ValueError("INVALID_ASSEMBLY_SOURCE_DIRS")
        inputs = {str(path): sha256(data).hexdigest()}
        parts = {}
        for name in sorted(counts):
            if name in bound:
                source = _assembly_component_path(bound[name]["path"], root)
            else:
                candidates = {_assembly_component_path(path.parent / directory / name, root) for directory in directories}
                found = [candidate for candidate in candidates if candidate.is_file()]
                if len(found) != 1:
                    raise ValueError(f"ASSEMBLY_COMPONENT_MISSING_OR_AMBIGUOUS: {name}")
                source = found[0]
            if not source.is_file() or source.suffix.casefold() != ".sldprt":
                raise ValueError(f"ASSEMBLY_NATIVE_COMPONENT_REQUIRED: {name}")
            digest = workflow.sha(source)
            if name in bound and digest != bound[name]["sha256"]:
                raise ValueError(f"ASSEMBLY_COMPONENT_SHA_CHANGED: {name}")
            inputs[str(source)] = digest
            parts[name] = str(source)
        for source in plan.get("sources", []):
            source_path = reconstruction.workspace_path(source["path"])
            digest = workflow.sha(source_path)
            if digest != source["sha256"]:
                raise ValueError("ASSEMBLY_SOURCE_SHA_CHANGED")
            inputs[str(source_path)] = digest
        # The rigid-subassembly builder fixes its internal parts.
        if subs:
            raise ValueError("EDITABLE_UNIT_REQUIRES_FLAT_PARTS: rigid subassembly children are fixed by the current runner")
        result.update(status="ready_for_native", preflight_sha256=workflow.digest(
            dict(spec=spec, inputs=inputs, sources=workflow.sources(),
                 stdio_sha256=workflow.sha(root / "tools/mcp_server.py"))),
            warnings=["离线预检核对面定位声明。面匹配、配合树与干涉由原生重开验收。"])
        return result, (path, spec, parts, inputs)
    except (ValueError, TypeError, OSError, KeyError, OverflowError) as exc:
        result["issues"].append(str(exc))
        return result, None


def _assembly_worker(plan_path, digest, native_pid, run_id, root):
    # The CLI enters this function in a separate process, never in the MCP dispatcher.
    result, inputs = _assembly_preflight(plan_path, root)
    if inputs is None or result["preflight_sha256"] != digest:
        raise ValueError("ASSEMBLY_PREFLIGHT_CHANGED_OR_BLOCKED")
    out, delivery = _run_paths({"run_id": run_id}, root)
    stage = reconstruction.bounded_path(out, "bound_parts")
    stage.mkdir(parents=True, exist_ok=False)
    _, spec, parts, bindings = inputs
    for name, path in parts.items():
        target = reconstruction.bounded_path(stage, name)
        shutil.copyfile(path, target)
        if workflow.sha(target) != bindings[path]:
            raise ValueError(f"ASSEMBLY_COMPONENT_SHA_CHANGED: {name}")
    if any(workflow.sha(path) != value for path, value in bindings.items()):
        raise ValueError("ASSEMBLY_INPUTS_CHANGED_BEFORE_NATIVE")
    delivery.mkdir(parents=True, exist_ok=False)
    reconstruction.require_agent_native_host(native_pid)
    import site
    runtime = root / "output/p1_runtime/pywin32"
    if runtime.is_dir():
        site.addsitedir(str(runtime))
    from assembly.declarative_runner import run_declarative_assembly

    run_declarative_assembly(spec, delivery, native_pid=native_pid, source_dirs=[stage],
                             driver_only=True, extra_inputs=list(bindings))
    if any(workflow.sha(path) != value for path, value in bindings.items()):
        raise ValueError("ASSEMBLY_INPUTS_CHANGED_DURING_NATIVE")


def _assembly_session_verified(record, root, pid):
    receipt = record.get("session_receipt")
    if not isinstance(receipt, str):
        return False
    path = reconstruction.bounded_path(root / "output/assembly_execution", receipt)
    if path.name != "session.json" or not path.is_file():
        return False
    session = workflow.read(path)
    return (session.get("stage") == "completed" and session.get("native_pid") == pid
            and session.get("documents_empty") is True and session.get("solver_calls") == 0)


def _assemble(args, root):
    mode = args.get("mode")
    if mode not in ("preflight", "build"):
        raise ValueError("INVALID_ASSEMBLY_MODE")
    result, inputs = _assembly_preflight(args["plan_path"], root)
    if mode == "preflight":
        return result
    if inputs is None or result["preflight_sha256"] != args.get("preflight_sha256"):
        raise ValueError("ASSEMBLY_PREFLIGHT_CHANGED_OR_BLOCKED")
    pid = args.get("native_pid")
    if type(pid) is not int or pid <= 0:
        raise ValueError("NATIVE_PID_REQUIRED")
    out, delivery = _run_paths(args, root)
    if out.exists() or delivery.exists():
        raise ValueError("RUN_ID_ALREADY_USED")
    reconstruction.require_agent_native_host(pid)
    out.mkdir(parents=True, exist_ok=False)
    plan_path, spec, _, _ = inputs
    invocation = [sys.executable, "-B", "-X", "utf8", str(root / "tools/mcp_server.py"),
                  "--_assembly-worker", str(plan_path), result["preflight_sha256"], str(pid), args["run_id"]]
    child = subprocess.run(invocation, **_worker_options(root), capture_output=True,
                           encoding="utf-8", errors="replace")
    evidence = reconstruction.bounded_path(delivery, "DECLARATIVE_ASSEMBLY_RECORD.json")
    asm = reconstruction.bounded_path(delivery, Path("package") / spec["top_assembly"])
    reopen_path = reconstruction.bounded_path(delivery, Path("independent_reopen") / spec["top_assembly"])
    record = workflow.read(evidence) if evidence.is_file() else {}
    reopened = record.get("portable_verification", {})
    interference = reopened.get("zero_pose_interference") or {}
    count = reopened.get("reopened_mate_count")
    verified = (child.returncode == 0 and record.get("completed") is True and asm.is_file()
                and count == result["mate_count"] and record.get("build", {}).get("mate_count") == count
                and reopened.get("portable_references", {}).get("passed") is True
                and interference.get("passed") is True
                and reopen_path.is_file() and workflow.sha(asm) == workflow.sha(reopen_path)
                and _assembly_session_verified(record, root, pid))
    return dict(status="completed" if verified else "failed", editable_mates_verified=verified,
                mate_count=count, interference_count=(sum(interference[k] for k in
                    ("new_cross_count", "known_baseline_cross_count", "intra_group_count"))
                    if interference else None),
                asm_path=str(asm) if asm.is_file() else None, evidence_path=str(evidence) if evidence.is_file() else None,
                worker_exit_code=child.returncode, worker_message=(child.stderr or child.stdout).strip()[-2000:])


def _edit_job_running(out, pid, run_id):
    child = _JOBS.get(out)
    if child is not None and child.pid == pid:
        return child.poll() is None
    if type(pid) is not int or pid <= 0:
        return False
    if os.name == "nt":
        script = ("[Console]::OutputEncoding = [Text.UTF8Encoding]::new(); "
                  f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}' -ErrorAction Stop).CommandLine")
        command = ["powershell", "-NoProfile", "-NonInteractive", "-Command", script]
    else:
        command = ["ps", "-p", str(pid), "-o", "args="]
    completed = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=15,
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    if completed.returncode and (os.name == "nt" or completed.returncode != 1):
        raise RuntimeError("WORKER_PROCESS_INVENTORY_UNAVAILABLE")
    return "--_edit-worker" in completed.stdout and str(run_id) in completed.stdout


def _edit_evaluate_result(mode, delivery, source_path, source_sha, returncode, worker_message):
    evidence_name = "PART_INSPECTION.json" if mode == "inspect" else "NATIVE_EDIT_RECORD.json"
    evidence = reconstruction.bounded_path(delivery, evidence_name)
    record = workflow.read(evidence) if evidence.is_file() else {}
    src_unchanged = (
        isinstance(source_path, Path)
        and source_path.is_file()
        and isinstance(source_sha, str)
        and workflow.sha(source_path) == source_sha
    )
    rc_ok = True if returncode is None else (returncode == 0)

    if mode == "inspect":
        ok = (
            rc_ok
            and record.get("completed") is True
            and record.get("stage") == "completed_inspection"
            and record.get("source_sha256") == source_sha
            and record.get("documents_empty") is True
            and record.get("solver_calls") == 0
            and src_unchanged
        )
        inv = record.get("sharp_edge_inventory") or {}
        return dict(
            status="completed" if ok else "failed",
            mode="inspect",
            inspection_verified=ok,
            source_unchanged=src_unchanged,
            feature_count=len((record.get("baseline_health") or {}).get("features") or []),
            dimension_count=len(record.get("dimensions") or []),
            sharp_edge_count=len([e for e in (inv.get("edges") or []) if e.get("status") == "sharp"]),
            baseline_dims_mm=record.get("baseline_dims_mm"),
            baseline_volume_mm3=record.get("baseline_volume_mm3"),
            preview_png=record.get("preview_png"),
            evidence_path=str(evidence) if evidence.is_file() else None,
            worker_exit_code=returncode,
            worker_message=worker_message,
        )

    delivered_raw = record.get("delivered_sldprt")
    delivered = Path(delivered_raw) if isinstance(delivered_raw, str) and delivered_raw else None
    delivered_ok = (
        delivered is not None
        and delivered.is_file()
        and delivered.resolve().is_relative_to(delivery.resolve())
        and workflow.sha(delivered) == record.get("delivered_sha256")
    )
    verified = (
        rc_ok
        and record.get("completed") is True
        and record.get("edit_verified") is True
        and record.get("read_only_reopen_verified") is True
        and record.get("documents_empty") is True
        and record.get("solver_calls") == 0
        and record.get("new_part_calls") == 0
        and delivered_ok
        and src_unchanged
    )
    return dict(
        status="completed" if verified else "failed",
        mode="apply",
        edit_verified=verified,
        read_only_reopen_verified=bool(record.get("read_only_reopen_verified") and delivered_ok),
        source_unchanged=src_unchanged,
        delivered_sldprt=str(delivered) if delivered_ok else None,
        delivered_sha256=record.get("delivered_sha256") if delivered_ok else None,
        delivered_step=record.get("delivered_step"),
        preview_png=record.get("preview_png"),
        after_dims_mm=record.get("after_dims_mm"),
        after_volume_mm3=record.get("after_volume_mm3"),
        operation_results=record.get("operation_results") or [],
        evidence_path=str(evidence) if evidence.is_file() else None,
        worker_exit_code=returncode,
        worker_message=worker_message,
    )


def _edit_status(args, root):
    out, delivery = _run_paths(args, root)
    manifest = reconstruction.bounded_path(out, "edit_job.json")
    job = workflow.read(manifest) if manifest.is_file() else None

    if job is not None:
        job_mode = job.get("mode")
        src_raw = job.get("source_path")
        source_path = Path(src_raw) if isinstance(src_raw, str) and src_raw else None
        source_sha = job.get("source_sha256")
    else:
        apply_ev = reconstruction.bounded_path(delivery, "NATIVE_EDIT_RECORD.json")
        insp_ev = reconstruction.bounded_path(delivery, "PART_INSPECTION.json")
        if apply_ev.is_file():
            job_mode = "apply"
            rec = workflow.read(apply_ev)
        elif insp_ev.is_file():
            job_mode = "inspect"
            rec = workflow.read(insp_ev)
        else:
            return dict(
                status="no_edit_state",
                mode="status",
                run_id=args["run_id"],
                edit_verified=False,
                run_directory=str(out),
                native_calls=0,
            )
        src_raw = rec.get("source_part")
        source_path = Path(src_raw) if isinstance(src_raw, str) and src_raw else None
        source_sha = rec.get("source_sha256")
        job = {"mode": job_mode, "pid": None}

    child = _JOBS.get(out)
    returncode = None
    if child is not None and child.poll() is not None:
        returncode = child.returncode
        _JOBS.pop(out, None)

    worker_msg = ""
    log = reconstruction.bounded_path(out, "worker.log")
    if log.is_file():
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size - 2000))
            worker_msg = stream.read().decode("utf-8", errors="replace").strip()

    res = _edit_evaluate_result(job_mode, delivery, source_path, source_sha, returncode, worker_msg)
    is_done_ok = bool(res.get("inspection_verified") if job_mode == "inspect" else res.get("edit_verified"))
    res.update(run_id=args["run_id"], job_pid=job.get("pid"), run_directory=str(out), native_calls=0)
    if is_done_ok:
        res["status"] = "completed"
        return res
    if not job.get("error") and _edit_job_running(out, job.get("pid"), args["run_id"]):
        res["status"] = "running"
        return res
    res["status"] = "failed"
    res["error"] = job.get("error") or res.get("error") or "NATIVE_EDIT_INCOMPLETE_OR_FAILED"
    return res


def _edit_part(args, root):
    mode = args.get("mode")
    if mode not in native_edit.SUPPORTED_EDIT_MODES:
        raise ValueError("INVALID_EDIT_MODE")
    if mode == "status":
        return _edit_status(args, root)
    plan_arg = args.get("plan_path")
    if not isinstance(plan_arg, str) or not plan_arg.strip():
        raise ValueError("EDIT_PLAN_PATH_REQUIRED")
    result, inputs = native_edit.preflight_edit_plan(
        plan_arg, root, require_operations=(mode == "apply")
    )
    if mode == "preflight":
        return result
    if inputs is None or result["preflight_sha256"] != args.get("preflight_sha256"):
        raise ValueError("EDIT_PREFLIGHT_CHANGED_OR_BLOCKED")
    pid = args.get("native_pid")
    if type(pid) is not int or pid <= 0:
        raise ValueError("NATIVE_PID_REQUIRED")
    async_mode = args.get("async_mode", False)
    if type(async_mode) is not bool:
        raise ValueError("INVALID_ASYNC_MODE")
    out, delivery = _run_paths(args, root)
    if out.exists() or delivery.exists():
        raise ValueError("RUN_ID_ALREADY_USED")
    reconstruction.require_agent_native_host(pid)
    out.mkdir(parents=True, exist_ok=False)
    plan_path = inputs["plan_path"]
    source_path = inputs["source_path"]
    source_sha = inputs["source_sha256"]
    invocation = [
        sys.executable, "-B", "-X", "utf8", str(root / "tools/mcp_server.py"),
        "--_edit-worker", mode, str(plan_path), result["preflight_sha256"], str(pid), args["run_id"],
    ]
    options = _worker_options(root)
    if async_mode:
        job = dict(
            mode=mode,
            run_id=args["run_id"],
            started_at=workflow.now(),
            plan_path=str(plan_path),
            preflight_sha256=result["preflight_sha256"],
            source_path=str(source_path),
            source_sha256=source_sha,
        )
        try:
            with (out / "worker.log").open("xb") as log:
                child = subprocess.Popen(invocation, **options, stdout=log, stderr=subprocess.STDOUT)
        except OSError as exc:
            workflow.atomic(out / "edit_job.json", {**job, "pid": None, "error": str(exc)})
            raise
        for finished in [key for key, process in _JOBS.items() if process.poll() is not None]:
            _JOBS.pop(finished)
        _JOBS[out] = child
        workflow.atomic(out / "edit_job.json", {**job, "pid": child.pid})
        return dict(status="running", mode=mode, run_id=args["run_id"], job_pid=child.pid, run_directory=str(out))

    child = subprocess.run(
        invocation, **options, capture_output=True, encoding="utf-8", errors="replace"
    )
    return _edit_evaluate_result(
        mode, delivery, source_path, source_sha, child.returncode, (child.stderr or child.stdout).strip()[-2000:]
    )


_HANDLERS = {
    "solidworks_reconstruction_guide": lambda args, root: dict(guide=GUIDE),
    "solidworks_preflight_reconstruction": _preflight,
    "solidworks_get_native_host": _host_status,
    "solidworks_build_reconstruction": _build,
    "solidworks_read_reconstruction_result": _read_result,
    "cad_crop_drawing_region": _crop,
    "solidworks_init_reconstruction_draft": _draft,
    "solidworks_assemble_editable": _assemble,
    "solidworks_edit_part": _edit_part,
}


def has_tool(name):
    return name in _HANDLERS


def dispatch_tool(name, args, *, project_root, workspace_dir=None):
    if project_root != workflow.ROOT.resolve():
        raise ValueError("SOLIDWORKS_AGENT_REQUIRES_ITS_OWN_PROJECT_ROOT")
    with reconstruction.agent_workspace(workspace_dir):
        result = _HANDLERS[name](args, project_root)
    return {"structuredContent": result, **make_json_result(result)}


CONTRACT = """v3 单件工程图重建契约。四个文件均为 UTF-8 JSON。

batch.json
- 顶层字段为 schema_version=3、id、scope="nominal_drawing_geometry"、assessment、items。
- assessment 取 unseen_drawing_trial 或 known_reference_transfer。MCP 只接受一个 role="reference" 的 item。
- item 字段为 id、role、requirements_file、drawing_audit_file、task_requirements_file、instruction。id 匹配 [A-Za-z][A-Za-z0-9_-]{0,63}。
- instruction 是 v2 特征指令，最少包括 version="2.0"、unit="mm"、name、features。按依赖顺序列特征，requirements_id 由批次加载器绑定。空 features 只用于含关键 manual 项的阻断草稿。

requirements.json
- version=1、id、part、revision、sources、checks。可选 volume_accuracy="maximum" 必须有 volume 检查。
- sources 每项包含 path、sha256，可附 page。引用原图 SHA-256，裁切文件仅用于读图。
- checks 每项包含 id、label、source_view、critical、metric。可用 requires_checks 声明同一表内无环依赖。
- envelope 需 axis=x|y|z、value_mm、tolerance_mm。cylinder 需 axis、center_mm、radius_mm、tolerance_mm，轴和圆心为三维向量。
- ray_group 需 tolerance_mm 和 probes。每条 probe 包含 origin_mm、direction、expected_material_mm，可加 window_mm。cut_sweep / cut_revolve 的 verification_checks 至少绑定一项关键截面检查。
- cosmetic_thread_group 需 tolerance_mm 和 threads，各项含 center_mm、axis、diameter_mm、depth_mm、edge_radius_mm、spec、apply_thread。
- edge_blend_group 需 feature_name、radius_mm、tolerance_mm、targets。scope 可为 all_sharp 或 selected_edges，后者还需 coverage_features。
- volume 需 value_mm3、tolerance_mm3。body_count 需 count。surface_count 需 count、surface_kind（planar、cylindrical、conical、spherical、toroidal、other）。manual 不含预期几何，critical=true 会阻断。

drawing_audit.json
- version=1、id、scope="complete_part"、sources、views、dimensions、equations、requirements。完整零件审查无需 scope_requirement_ids。
- sources 与 requirements.sources 一致。views 的字段是 id、label、reviewed。
- dimensions 的字段是 id、kind、unit="mm"、view、evidence；kind=given 需 value_mm，unknown 不填值。
- equations 的字段是 id、coefficients（尺寸 ID 到系数）、constant_mm、view、evidence。
- 每项 requirements 含 id、view、evidence、dimensions、feature_ids、check_ids、check_bindings。每个绑定包含 check_id、field（检查项中的访问路径）、expression（用该项已声明的尺寸表达预期值）。
- 所有视图、尺寸和计划特征须闭合，关键预期检查须从原图独立登记，并核对表达式和量测预期一致。

task_requirements.json
- 精确顶层字段为 version=1、id、task="drawing_reconstruction"、scope="linear_lengths"、unit、unit_evidence、sources、dimensions、equations。
- unit 取 mm、cm、m、in 或 null。已知单位需 unit_evidence={source,evidence}，来源为 sources 中某个 path。未知单位的 unit_evidence 为 null。
- sources 每项精确提供 path、sha256，并包含读图审查的原图来源。
- dimensions 每项包含 id、status、source、evidence。known 加 value；derived 由方程求解；unknown 无默认值；ambiguous 加 alternatives。图纸重建禁用 design_choice。尺寸 ID 和解须与绘图审查一致。
- equations 每项包含 id、coefficients、constant、source、evidence。以任务单位声明线性等式。预检仅在来源、图纸清单、尺寸与执行配方都闭合时发放指纹。
"""

PITFALLS = """- 大图先查看带重叠的裁切，再看局部放大和剖视。确认 BOM、源页与标注后才判断图纸缺项。
- 回转子特征单独核对螺纹标注、直径、起始边和方向，并用独立原生检查覆盖。
- 在 C1 及接缝附近选能区分材料、槽和孔的射线。射线原点放在实际实体包络外，并避开相切和共边。
- 使用 top/right 基准面时，按坐标映射核对局部轴和拉伸符号，用不对称测点验证方向。
- 只固定基座。静态件也通过同轴和贴合等可编辑配合定位，保存后独立只读重开核对。
"""


def _minimal_example():
    source = dict(path="output/minimal_v3/drawing.png", sha256="<SHA256_OF_ORIGINAL_DRAWING>")
    view = "isometric"
    axes = dict(x=10, y=8, z=6)
    return {
        "batch.json": dict(schema_version=3, id="P01_Block", scope="nominal_drawing_geometry",
                           assessment="unseen_drawing_trial", items=[
            dict(id="P01_Block", role="reference", requirements_file="output/minimal_v3/requirements.json",
                 drawing_audit_file="output/minimal_v3/drawing_audit.json",
                 task_requirements_file="output/minimal_v3/task_requirements.json",
                 instruction=dict(version="2.0", unit="mm", name="示例长方体", features=[
                     dict(id="BODY", op="extrude", plane="front", depth=axes["z"],
                          profile=dict(type="rect", x=0, y=0, w=axes["x"], h=axes["y"]))]))]),
        "requirements.json": dict(version=1, id="P01_Requirements", part="示例长方体", revision="exercise1",
                                  sources=[source], checks=[
            dict(id=f"size_{axis}", label=f"{axis} 外形", source_view=view, critical=True,
                 metric="envelope", axis=axis, value_mm=value, tolerance_mm=0.01)
            for axis, value in axes.items()]),
        "drawing_audit.json": dict(version=1, id="P01_Audit", scope="complete_part", sources=[source],
                                   views=[dict(id=view, label="示例等轴视图", reviewed=True)], equations=[],
                                   dimensions=[dict(id=axis, kind="given", unit="mm", view=view,
                                                    evidence=f"示例原图 {axis}={value} mm", value_mm=value)
                                               for axis, value in axes.items()], requirements=[
            dict(id="body_sizes", view=view, evidence="示例原图的三向名义尺寸", dimensions=list(axes),
                 feature_ids=["BODY"], check_ids=[f"size_{axis}" for axis in axes],
                 check_bindings=[dict(check_id=f"size_{axis}", field=["value_mm"], expression=axis)
                                 for axis in axes])]),
        "task_requirements.json": dict(version=1, id="P01_Task", task="drawing_reconstruction",
                                       scope="linear_lengths", unit="mm", sources=[source], equations=[],
                                       unit_evidence=dict(source=source["path"], evidence="示例图纸标题栏明示 mm"),
                                       dimensions=[dict(id=axis, status="known", value=value, source=source["path"],
                                                        evidence=f"示例原图 {axis}={value} mm")
                                                   for axis, value in axes.items()]),
    }


_RESOURCES = {
    "aimr://solidworks/reconstruction-guide": ("SolidWorks reconstruction guide", "text/plain", lambda: GUIDE),
    "aimr://solidworks/v3-batch-contract": ("SolidWorks v3 contract", "text/plain", lambda: CONTRACT),
    "aimr://solidworks/minimal-v3-example": ("SolidWorks minimal v3 example", "application/json", lambda: json.dumps(
        {"setup": "教学模板：准备标有 X=10、Y=8、Z=6 mm 的长方体练习图。按模板中的路径保存原图与四份 JSON，"
                  "将所有 <SHA256_OF_ORIGINAL_DRAWING> 替换为该图 SHA，再调用预检。",
         "files": _minimal_example(),
         "known_reference_batch": "examples/reconstruction_slider7_task_v3.json"}, ensure_ascii=False, indent=2)),
    "aimr://solidworks/cad-pitfalls": ("SolidWorks CAD pitfalls", "text/plain", lambda: PITFALLS),
    "aimr://solidworks/edit-guide": ("SolidWorks guarded in-place part editing guide", "text/plain", lambda: native_edit.EDIT_GUIDE),
}


def get_resource_definitions():
    return [dict(uri=uri, name=name, mimeType=mime) for uri, (name, mime, _) in _RESOURCES.items()]


def read_resource(uri):
    _, mime, content = _RESOURCES[uri]
    return dict(contents=[dict(uri=uri, mimeType=mime, text=content())])


def get_prompt_definitions():
    return [dict(name="solidworks_reconstruct_part", description="按工程图重建并验收一个可编辑的原生零件。"),
            dict(name="solidworks_assemble_editable_unit", description="预检并验收仅固定基座的可编辑原生装配。")]


def get_prompt(name, arguments=None):
    guide = {"solidworks_reconstruct_part": GUIDE, "solidworks_assemble_editable_unit": ASSEMBLY_GUIDE}[name]
    return dict(messages=[dict(role="user", content=dict(type="text", text=guide))])
