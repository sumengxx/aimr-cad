# -*- coding: utf-8 -*-
"""Guarded In-Place Native SolidWorks Part Editing Engine (`solidworks_edit_part`).

Supports three strict, source-bound, auditable modes:
  1. `preflight` (100% offline, zero COM, cross-platform):
     Validates `edit_plan.json`, verifies source `.SLDPRT` & optional `requirements_file`
     bindings, validates all edit operations (`edit_cut_depth`, `edit_dimension`,
     `add_fillet`, `add_chamfer`), and emits a cryptographic `preflight_sha256`.
  2. `inspect` (guarded read-only native inspection in an isolated child worker):
     Opens a copy of the bound `.SLDPRT` read-only in SolidWorks, inventories the
     native feature tree (IDs, names, types, error states), all named dimensions
     (`D1@Sketch1`, ...), sharp-edge geometry (`points_mm`), bounding box, volume, and
     a preview PNG — eliminating blind guessing before editing.
  3. `apply` (guarded transactional in-place edit in an isolated child worker):
     Copies the source `.SLDPRT` to an isolated working copy (original stays 100% intact
     with verified unchanged SHA-256), applies operations in-place (`new_part_calls = 0`,
     preserving upstream feature IDs and downstream assembly mate references), rolls back
     on failed rebuilds, saves to a fresh delivery folder (+ optional `.STEP`), closes,
     and performs mandatory read-only reopen verification (`OpenDoc6(..., 3)`) with
     SHA-256 parity and optional `requirements_file` verification.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import re
import shutil
import site
import time
import traceback
from typing import Any
from uuid import uuid4

from . import edge_blend_checks as blend
from . import reconstruction
from . import workflow_runner as workflow

MAX_EDIT_PLAN_BYTES = 2 * 1024 * 1024  # 2 MB hard cap
MAX_EDIT_OPS = 32

_SAFE_IDENT_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
_SAFE_DIM_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}@[A-Za-z0-9_. -]{1,96}$")
_SAFE_SLDPRT_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}\.sldprt$", re.I)
_SHA_RE = re.compile(r"^[a-f0-9]{64}$")

SUPPORTED_EDIT_OPS = ("edit_cut_depth", "edit_dimension", "add_fillet", "add_chamfer")
SUPPORTED_EDIT_MODES = ("preflight", "inspect", "apply", "status")

EDIT_GUIDE = """原生 SolidWorks 受守卫在位局部编辑（不重跑全树、保留下游装配配合引用）：
1. 准备 `edit_plan.json`（含 `schema_version=1`、`source_part: {path, sha256}`、`operations: [...]`），可先用 `operations: []` 跑 `mode="preflight"` 再调用 `mode="inspect"` 只读读取真实特征树、尺寸参数名（如 `D1@Sketch1`）与完整锐边坐标 `points_mm`。
2. 根据只读体检结果填入精确编辑操作：
   - `edit_cut_depth`：`feature_name`、`expected_before_mm`、`depth_mm`（原地修改盲孔/盲切深度，零新建特征，重建失败自动回滚）；
   - `edit_dimension`：`dimension_name`（如 `D1@Extrude1`）、`expected_before_mm`、`value_mm`（核对原值后原地改参，失败自动回滚）；
   - `add_fillet`：`feature_name`、`radius_mm`、`scope`（`all_sharp` / `selected_edges` / `surface_edges`），可选 `fallback_per_edge=true` 逐边容错并诚实汇报失败边；
   - `add_chamfer`：`feature_name`、`distance_mm`（可选 `angle_deg` 或 `distance2_mm`）、`scope`（`selected_edges` / `surface_edges`）。
3. 调用 `solidworks_edit_part(mode="preflight", plan_path=...)` 拿到 `preflight_sha256`，经 `solidworks_get_native_host` 核对单活体 PID 与守卫清零后，提交 `mode="apply"`（多步编辑或复杂圆角建议设 `async_mode=true`，随后用 `mode="status", run_id=...` 轮询结果，避免客户端同步超时），核对 `edit_verified == true`、`read_only_reopen_verified == true` 与 `source_unchanged == true`。
"""


def _finite_pos(value: Any, *, max_val: float = 1e6) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("FINITE_POSITIVE_NUMBER_REQUIRED")
    val = float(value)
    if not math.isfinite(val) or not 0.0 < val <= max_val:
        raise ValueError("FINITE_POSITIVE_NUMBER_REQUIRED")
    return val


def _validate_point3(value: Any) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("POINT3_MM_REQUIRED")
    out = []
    for coord in value:
        if isinstance(coord, bool) or not isinstance(coord, (int, float)) or not math.isfinite(float(coord)):
            raise ValueError("POINT3_MM_REQUIRED")
        out.append(float(coord))
    return out


def _resolve_source_sldprt(raw: str, root: Path) -> Path:
    path = Path(raw)
    legacy = root / "deliverables"
    candidate = root / path
    if not path.is_absolute() and candidate.is_relative_to(legacy) and path.suffix.casefold() == ".sldprt":
        return reconstruction.bounded_path(legacy, candidate)
    return reconstruction.workspace_path(raw)


def _validate_operation(op_obj: Any, idx: int) -> dict[str, Any]:
    if not isinstance(op_obj, dict):
        raise ValueError(f"OP_{idx}_REQUIRES_OBJECT")
    kind = op_obj.get("op")
    if kind not in SUPPORTED_EDIT_OPS:
        raise ValueError(f"OP_{idx}_UNSUPPORTED: {kind!r}")

    if kind == "edit_cut_depth":
        allowed = {"op", "feature_name", "expected_before_mm", "depth_mm", "expected_native_id"}
        if set(op_obj) - allowed:
            raise ValueError(f"OP_{idx}_UNKNOWN_FIELDS: {sorted(set(op_obj) - allowed)}")
        fname = op_obj.get("feature_name")
        if not isinstance(fname, str) or not fname.strip() or "@" in fname:
            raise ValueError(f"OP_{idx}_INVALID_FEATURE_NAME")
        before = _finite_pos(op_obj.get("expected_before_mm"), max_val=10000.0)
        after = _finite_pos(op_obj.get("depth_mm"), max_val=10000.0)
        if math.isclose(before, after, abs_tol=1e-6, rel_tol=0.0):
            raise ValueError(f"OP_{idx}_NOOP_DEPTH_CHANGE")
        clean = {
            "op": kind,
            "feature_name": fname.strip(),
            "expected_before_mm": before,
            "depth_mm": after,
        }
        if "expected_native_id" in op_obj and op_obj["expected_native_id"] is not None:
            nid = op_obj["expected_native_id"]
            if type(nid) is not int or nid <= 0:
                raise ValueError(f"OP_{idx}_INVALID_NATIVE_ID")
            clean["expected_native_id"] = nid
        return clean

    if kind == "edit_dimension":
        allowed = {"op", "dimension_name", "expected_before_mm", "value_mm"}
        if set(op_obj) - allowed:
            raise ValueError(f"OP_{idx}_UNKNOWN_FIELDS: {sorted(set(op_obj) - allowed)}")
        dname = op_obj.get("dimension_name")
        if not isinstance(dname, str) or not _SAFE_DIM_RE.fullmatch(dname.strip()):
            raise ValueError(f"OP_{idx}_INVALID_DIMENSION_NAME")
        before = _finite_pos(op_obj.get("expected_before_mm"), max_val=100000.0)
        after = _finite_pos(op_obj.get("value_mm"), max_val=100000.0)
        if math.isclose(before, after, abs_tol=1e-6, rel_tol=0.0):
            raise ValueError(f"OP_{idx}_NOOP_DIMENSION_CHANGE")
        return {
            "op": kind,
            "dimension_name": dname.strip(),
            "expected_before_mm": before,
            "value_mm": after,
        }

    if kind == "add_fillet":
        allowed = {
            "op", "feature_name", "radius_mm", "scope", "targets",
            "face_points_mm", "surface_kind", "surface_radius_mm",
            "tolerance_mm", "fallback_per_edge",
        }
        if set(op_obj) - allowed:
            raise ValueError(f"OP_{idx}_UNKNOWN_FIELDS: {sorted(set(op_obj) - allowed)}")
        fname = op_obj.get("feature_name")
        if not isinstance(fname, str) or not _SAFE_IDENT_RE.fullmatch(fname.strip()):
            raise ValueError(f"OP_{idx}_INVALID_FILLET_FEATURE_NAME")
        radius = _finite_pos(op_obj.get("radius_mm"), max_val=200.0)
        tol = _finite_pos(op_obj.get("tolerance_mm", 0.01), max_val=0.05)
        scope = op_obj.get("scope")
        if scope not in ("all_sharp", "selected_edges", "surface_edges"):
            raise ValueError(f"OP_{idx}_INVALID_FILLET_SCOPE")
        fallback = bool(op_obj.get("fallback_per_edge", False))
        clean = {
            "op": kind,
            "feature_name": fname.strip(),
            "radius_mm": radius,
            "scope": scope,
            "tolerance_mm": tol,
            "fallback_per_edge": fallback,
        }
        if scope == "selected_edges":
            targets = op_obj.get("targets")
            blend.validate_targets(targets)
            clean["targets"] = targets
        elif scope == "surface_edges":
            skind = op_obj.get("surface_kind")
            if skind not in ("plane", "cylinder"):
                raise ValueError(f"OP_{idx}_INVALID_SURFACE_KIND")
            fpts = op_obj.get("face_points_mm")
            if not isinstance(fpts, list) or not 1 <= len(fpts) <= 32:
                raise ValueError(f"OP_{idx}_FACE_POINTS_REQUIRED")
            clean["surface_kind"] = skind
            clean["face_points_mm"] = [_validate_point3(pt) for pt in fpts]
            if skind == "cylinder":
                clean["surface_radius_mm"] = _finite_pos(op_obj.get("surface_radius_mm"), max_val=5000.0)
        return clean

    # add_chamfer
    allowed = {
        "op", "feature_name", "distance_mm", "distance2_mm", "angle_deg",
        "scope", "targets", "face_points_mm", "surface_kind", "surface_radius_mm",
    }
    if set(op_obj) - allowed:
        raise ValueError(f"OP_{idx}_UNKNOWN_FIELDS: {sorted(set(op_obj) - allowed)}")
    fname = op_obj.get("feature_name")
    if not isinstance(fname, str) or not _SAFE_IDENT_RE.fullmatch(fname.strip()):
        raise ValueError(f"OP_{idx}_INVALID_CHAMFER_FEATURE_NAME")
    dist1 = _finite_pos(op_obj.get("distance_mm"), max_val=200.0)
    scope = op_obj.get("scope")
    if scope not in ("selected_edges", "surface_edges"):
        raise ValueError(f"OP_{idx}_INVALID_CHAMFER_SCOPE")
    clean = {
        "op": kind,
        "feature_name": fname.strip(),
        "distance_mm": dist1,
        "scope": scope,
    }
    if op_obj.get("distance2_mm") is not None:
        clean["distance2_mm"] = _finite_pos(op_obj.get("distance2_mm"), max_val=200.0)
    else:
        angle = float(op_obj.get("angle_deg", 45.0))
        if isinstance(op_obj.get("angle_deg", 45.0), bool) or not math.isfinite(angle) or not 5.0 <= angle <= 85.0:
            raise ValueError(f"OP_{idx}_INVALID_CHAMFER_ANGLE")
        clean["angle_deg"] = angle
    if scope == "selected_edges":
        targets = op_obj.get("targets")
        blend.validate_targets(targets)
        clean["targets"] = targets
    else:
        skind = op_obj.get("surface_kind")
        if skind not in ("plane", "cylinder"):
            raise ValueError(f"OP_{idx}_INVALID_SURFACE_KIND")
        fpts = op_obj.get("face_points_mm")
        if not isinstance(fpts, list) or not 1 <= len(fpts) <= 32:
            raise ValueError(f"OP_{idx}_FACE_POINTS_REQUIRED")
        clean["surface_kind"] = skind
        clean["face_points_mm"] = [_validate_point3(pt) for pt in fpts]
        if skind == "cylinder":
            clean["surface_radius_mm"] = _finite_pos(op_obj.get("surface_radius_mm"), max_val=5000.0)
    return clean


def preflight_edit_plan(raw_path: str, root: Path, *, require_operations: bool = False) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Offline zero-COM validation & cryptographic preflight binding for a native SolidWorks edit plan."""
    path = reconstruction.workspace_path(raw_path)
    workspace = reconstruction.user_workspace()
    allowed_roots = (root / "examples", root / "output", *([workspace] if workspace is not None else []))
    if path.suffix.casefold() != ".json" or not path.is_file() or not any(
        path.is_relative_to(base) for base in allowed_roots
    ):
        raise ValueError("EDIT_PLAN_REQUIRES_JSON_IN_EXAMPLES_OUTPUT_OR_WORKSPACE")

    result: dict[str, Any] = {
        "status": "blocked_edit",
        "preflight_sha256": None,
        "source_part": None,
        "source_sha256": None,
        "output_name": None,
        "operation_count": 0,
        "operations_summary": [],
        "requirements_bound": False,
        "export_step": True,
        "issues": [],
        "warnings": [],
        "native_calls": 0,
    }
    try:
        with path.open("rb") as fh:
            raw_bytes = fh.read(MAX_EDIT_PLAN_BYTES + 1)
        if len(raw_bytes) > MAX_EDIT_PLAN_BYTES:
            raise ValueError("EDIT_PLAN_TOO_LARGE")
        plan = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(plan, dict):
            raise ValueError("EDIT_PLAN_REQUIRES_OBJECT")
        allowed_top = {"schema_version", "id", "source_part", "operations", "output_name", "requirements_file", "export_step"}
        extra_top = sorted(set(plan) - allowed_top)
        if extra_top:
            raise ValueError(f"EDIT_PLAN_UNKNOWN_FIELDS: {extra_top}")
        if plan.get("schema_version") != 1:
            raise ValueError("EDIT_PLAN_REQUIRES_SCHEMA_VERSION_1")

        src_obj = plan.get("source_part")
        if not isinstance(src_obj, dict) or not isinstance(src_obj.get("path"), str) or not src_obj["path"].strip():
            raise ValueError("SOURCE_PART_PATH_REQUIRED")
        source_path = _resolve_source_sldprt(src_obj["path"].strip(), root)
        if not source_path.is_file() or source_path.suffix.casefold() != ".sldprt":
            raise ValueError("SOURCE_PART_NATIVE_SLDPRT_REQUIRED")
        actual_src_sha = workflow.sha(source_path)
        declared_sha = src_obj.get("sha256")
        if declared_sha is not None:
            if not isinstance(declared_sha, str) or not _SHA_RE.fullmatch(declared_sha):
                raise ValueError("SOURCE_PART_INVALID_SHA256")
            if declared_sha != actual_src_sha:
                raise ValueError("SOURCE_PART_SHA_CHANGED")
        else:
            result["warnings"].append("source_part.sha256 未显式写入计划，已自动按实时文件哈希绑定至 preflight_sha256。")

        raw_ops = plan.get("operations", [])
        if not isinstance(raw_ops, list) or len(raw_ops) > MAX_EDIT_OPS:
            raise ValueError("INVALID_EDIT_OPERATIONS_LIST")
        if require_operations and not raw_ops:
            raise ValueError("AT_LEAST_ONE_EDIT_OPERATION_REQUIRED_FOR_APPLY")

        clean_ops = [_validate_operation(op, i) for i, op in enumerate(raw_ops)]
        # Reject duplicate new feature names across add_fillet / add_chamfer ops
        new_fnames = [o["feature_name"] for o in clean_ops if o["op"] in ("add_fillet", "add_chamfer")]
        if len(new_fnames) != len(set(new_fnames)):
            raise ValueError("DUPLICATE_NEW_FEATURE_NAME_IN_EDIT_PLAN")

        default_out = f"{source_path.stem}_edited.sldprt"
        out_name = str(plan.get("output_name") or default_out).strip()
        if not _SAFE_SLDPRT_RE.fullmatch(out_name):
            raise ValueError("INVALID_OUTPUT_SLDPRT_NAME")

        export_step = bool(plan.get("export_step", True))
        bindings: dict[str, str] = {
            str(path): workflow.sha(path),
            str(source_path): actual_src_sha,
        }

        req_spec = None
        req_path: Path | None = None
        if plan.get("requirements_file"):
            req_raw = str(plan["requirements_file"]).strip()
            req_path = reconstruction.workspace_path(req_raw)
            if not req_path.is_file() or req_path.suffix.casefold() != ".json":
                raise ValueError("REQUIREMENTS_FILE_JSON_REQUIRED")
            from . import drawing_requirements
            req_data = workflow.read(req_path)
            req_spec = drawing_requirements.validate_spec(req_data, req_data.get("id"))
            bindings[str(req_path)] = workflow.sha(req_path)
            for s in req_spec.get("sources") or []:
                sp = reconstruction.workspace_path(s["path"])
                sd = workflow.sha(sp)
                if sd != s["sha256"]:
                    raise ValueError("REQUIREMENTS_DRAWING_SOURCE_SHA_CHANGED")
                bindings[str(sp)] = sd

        clean_plan = {
            "schema_version": 1,
            "id": str(plan.get("id") or source_path.stem),
            "source_part": {"path": str(source_path), "sha256": actual_src_sha},
            "operations": clean_ops,
            "output_name": out_name,
            "requirements_file": str(req_path) if req_path else None,
            "export_step": export_step,
        }
        fp = workflow.digest({
            "plan": clean_plan,
            "bindings": bindings,
            "sources": workflow.sources(),
            "stdio_sha256": workflow.sha(root / "tools/mcp_server.py"),
        })
        result.update(
            status="ready_for_native",
            preflight_sha256=fp,
            source_part=str(source_path),
            source_sha256=actual_src_sha,
            output_name=out_name,
            operation_count=len(clean_ops),
            operations_summary=[
                {
                    "index": i,
                    "op": op["op"],
                    "target": op.get("feature_name") or op.get("dimension_name"),
                }
                for i, op in enumerate(clean_ops)
            ],
            requirements_bound=req_spec is not None,
            export_step=export_step,
        )
        result["warnings"].append(
            "离线预检已绑定源 .SLDPRT 哈希与操作清单。特征健康、尺寸回读、圆角曲率与只读重开由原生守卫工作进程实测验收。"
        )
        return result, {
            "plan_path": path,
            "plan": clean_plan,
            "source_path": source_path,
            "source_sha256": actual_src_sha,
            "requirements": req_spec,
            "bindings": bindings,
        }
    except (ValueError, TypeError, OSError, KeyError, OverflowError, json.JSONDecodeError) as exc:
        result["issues"].append(str(exc))
        return result, None


def _collect_part_dimensions(model: Any) -> list[dict[str, Any]]:
    """Enumerate all named numeric dimensions on features & consumed sketches (mm/deg)."""
    from bridge.sw_session import cast
    from . import native_feature_state as health

    dims: list[dict[str, Any]] = []
    seen: set[str] = set()
    for feat in health.features(model):
        disp = feat.GetFirstDisplayDimension()
        guard_cnt = 0
        while disp is not None and guard_cnt < 256:
            guard_cnt += 1
            try:
                dd = cast(disp, "IDisplayDimension")
                dim = cast(dd.GetDimension2(0), "IDimension")
                if dim is not None:
                    full_name = str(dim.FullName or "")
                    if full_name and full_name not in seen:
                        seen.add(full_name)
                        raw_val = dim.GetSystemValue3(1, None)
                        if isinstance(raw_val, (list, tuple)) and raw_val:
                            sys_val = float(raw_val[0])
                        else:
                            sys_val = float(raw_val)
                        # SolidWorks GetType(): 0 = linear (m -> mm), 1 = angular (rad -> deg)
                        dtype = int(dim.GetType())
                        val_unit = sys_val * 1000.0 if dtype == 0 else (math.degrees(sys_val) if dtype == 1 else sys_val)
                        if math.isfinite(val_unit):
                            dims.append({
                                "full_name": full_name,
                                "feature_name": str(feat.Name),
                                "feature_id": int(feat.GetID()),
                                "kind": "linear_mm" if dtype == 0 else ("angular_deg" if dtype == 1 else f"type_{dtype}"),
                                "value": round(val_unit, 6),
                            })
            except Exception:
                pass
            try:
                disp = feat.GetNextDisplayDimension(disp)
            except Exception:
                break
    return dims


def _exec_edit_dimension(model: Any, op: dict[str, Any], *, guard: Any) -> dict[str, Any]:
    """Edit one explicit SolidWorks dimension in-place with strict before-check and rollback."""
    from bridge.sw_session import cast
    from . import api_functions as api, native_feature_state as health

    dname = op["dimension_name"]
    expected_before = float(op["expected_before_mm"])
    target_mm = float(op["value_mm"])

    guard()
    baseline = health.snapshot(model)
    if not baseline["healthy"]:
        raise RuntimeError("HEALTHY_BASELINE_REQUIRED_BEFORE_DIMENSION_EDIT")
    dim = cast(model.Parameter(dname), "IDimension")
    if dim is None:
        raise ValueError(f"NATIVE_DIMENSION_NOT_FOUND: {dname}")

    def _read_mm() -> float:
        rv = dim.GetSystemValue3(1, None)
        v = float(rv[0]) if isinstance(rv, (list, tuple)) and rv else float(rv)
        return v * 1000.0

    before_mm = _read_mm()
    if not math.isclose(before_mm, expected_before, abs_tol=1e-4, rel_tol=0.0):
        raise ValueError(
            f"NATIVE_DIMENSION_MISMATCH: {dname} actual={before_mm:.4f} mm != expected_before={expected_before:.4f} mm"
        )

    guard()
    dim.SetSystemValue3(target_mm / 1000.0, 1, None)
    rebuild_ok = True
    try:
        api.rebuild(model)
    except api.NativeRebuildRejected:
        rebuild_ok = False
    after_mm = _read_mm()
    after_health = health.snapshot(model)
    identities_ok = health.identities(after_health) == health.identities(baseline)
    value_ok = math.isclose(after_mm, target_mm, abs_tol=1e-4, rel_tol=0.0)

    if rebuild_ok and after_health["healthy"] and identities_ok and value_ok:
        return {
            "op": "edit_dimension",
            "dimension_name": dname,
            "before_mm": round(before_mm, 6),
            "after_mm": round(after_mm, 6),
            "status": "committed",
            "rolled_back": False,
            "new_features_created": 0,
            "ok": True,
        }

    # Automatic inverse rollback on rejected rebuild or degraded health
    guard()
    dim.SetSystemValue3(before_mm / 1000.0, 1, None)
    api.rebuild(model)
    rb_health = health.snapshot(model)
    if not rb_health["healthy"] or not math.isclose(_read_mm(), before_mm, abs_tol=1e-4, rel_tol=0.0):
        raise RuntimeError(f"DIMENSION_ROLLBACK_NOT_VERIFIED: {dname}")
    return {
        "op": "edit_dimension",
        "dimension_name": dname,
        "before_mm": round(before_mm, 6),
        "attempted_mm": round(target_mm, 6),
        "after_mm": round(_read_mm(), 6),
        "status": "rolled_back",
        "rolled_back": True,
        "reason": "NATIVE_REBUILD_OR_HEALTH_REJECTED",
        "new_features_created": 0,
        "ok": False,
    }


def _resolve_native_edges_for_op(model: Any, op: dict[str, Any]) -> tuple[list[Any], list[dict[str, Any]]]:
    """Resolve explicit SolidWorks IEdge list and frozen edge targets for add_fillet / add_chamfer."""
    from . import bound_edge_finishes as bound

    inventory, all_sharp_edges = blend.inspect(model)
    if not inventory.get("complete") or not all_sharp_edges:
        raise RuntimeError("COMPLETE_NONEMPTY_SHARP_EDGE_INVENTORY_REQUIRED")
    scope = op["scope"]
    if scope == "all_sharp":
        targets = [e for e in inventory["edges"] if e["status"] == "sharp"]
        return list(all_sharp_edges), targets
    if scope == "surface_edges":
        targets = bound.source_surface_targets(model, op)
        matched = bound.match_targets(all_sharp_edges, targets)
        return matched, targets
    # selected_edges
    targets = op["targets"]
    matched = bound.match_targets(all_sharp_edges, targets)
    return matched, targets


def _exec_add_fillet(model: Any, op: dict[str, Any], *, guard: Any) -> dict[str, Any]:
    """Append a constant-radius native fillet with optional per-edge fault-tolerant recovery."""
    from bridge.sw_session import cast
    from . import api_functions as api, bound_edge_finishes as bound, native_feature_state as health

    fname = op["feature_name"]
    radius_mm = float(op["radius_mm"])
    tol_mm = float(op.get("tolerance_mm", 0.01))
    fallback = bool(op.get("fallback_per_edge", False))

    guard()
    baseline = health.snapshot(model)
    if not baseline["healthy"]:
        raise RuntimeError("HEALTHY_BASELINE_REQUIRED_BEFORE_FILLET")
    before_vol = api.volume_m3(model)
    before_tree = api.feature_tree(model)
    edges, targets = _resolve_native_edges_for_op(model, op)

    def _try_fillet_batch(edge_batch: list[Any], feat_name: str) -> Any:
        guard()
        api.clear_selection(model)
        for i, edge in enumerate(edge_batch):
            if not cast(edge, "IEntity").Select4(i > 0, None):
                raise RuntimeError("EDGE_SELECTION_FAILED")
        guard()
        feat = cast(
            cast(model.FeatureManager, "IFeatureManager").FeatureFillet(
                2, radius_mm / 1000.0, 0, 0, (radius_mm / 1000.0,) * len(edge_batch), (), ()
            ),
            "IFeature",
        )
        if feat is None:
            return None
        guard()
        feat.Name = feat_name
        api.rebuild(model)
        return feat

    created_names: list[str] = []
    failed_indices: list[int] = []
    joint_feat = _try_fillet_batch(edges, fname)
    if joint_feat is not None:
        created_names.append(fname)
    elif fallback and len(edges) > 1:
        after_vol = api.volume_m3(model)
        unchanged = (
            before_vol is not None
            and after_vol is not None
            and abs(before_vol - after_vol) < 1e-15
            and api.feature_tree(model) == before_tree
        )
        if not unchanged:
            raise RuntimeError("JOINT_FILLET_FAILED_WITH_MUTATED_TOPOLOGY")
        # Try each frozen edge target individually in deterministic order; never hide failures!
        for e_idx, target in enumerate(targets):
            inv_cur, cur_sharp = blend.inspect(model)
            if not inv_cur.get("complete"):
                failed_indices.append(e_idx)
                continue
            try:
                single_edge = bound.match_targets(cur_sharp, [target])
                sub_name = f"{fname}_e{e_idx + 1}"
                sub_feat = _try_fillet_batch(single_edge, sub_name)
                if sub_feat is not None and health.snapshot(model)["healthy"]:
                    created_names.append(sub_name)
                else:
                    failed_indices.append(e_idx)
            except Exception:
                failed_indices.append(e_idx)
    else:
        raise RuntimeError(f"FILLET_RETURNED_NULL: {fname} R{radius_mm:g}")

    after_health = health.snapshot(model)
    if not after_health["healthy"]:
        raise RuntimeError(f"FILLET_FEATURE_HEALTH_ERROR: {fname}")
    if not set(health.identities(baseline)).issubset(set(health.identities(after_health))):
        raise RuntimeError("UPSTREAM_FEATURE_IDENTITIES_CHANGED_DURING_FILLET")

    # Independent principal-radius measurement across all created fillet features
    if op["scope"] == "all_sharp" and len(created_names) == 1:
        coverage = blend.measure(model, {
            "feature_name": created_names[0],
            "targets": targets,
            "radius_mm": radius_mm,
            "tolerance_mm": tol_mm,
        })
    elif created_names:
        part = cast(model, "IPartDoc")
        faces: list[Any] = []
        for cname in created_names:
            cf = cast(part.FeatureByName(cname), "IFeature")
            if cf is not None:
                faces.extend(list(cf.GetFaces() or ()))
        primary = cast(part.FeatureByName(created_names[0]), "IFeature")
        coverage = bound.fillet_coverage(primary, targets, radius_mm, tol_mm, faces_override=faces)
    else:
        coverage = {"ok": False, "covered_edges": 0, "requested_edges": len(targets)}

    all_ok = bool(coverage.get("ok")) and len(failed_indices) == 0
    return {
        "op": "add_fillet",
        "feature_name": fname,
        "created_features": created_names,
        "radius_mm": radius_mm,
        "scope": op["scope"],
        "requested_edges": len(targets),
        "covered_edges": int(coverage.get("covered_edges", 0)),
        "failed_edge_indices": failed_indices,
        "coverage": coverage,
        "new_features_created": len(created_names),
        "ok": all_ok,
        "status": "committed" if all_ok else "partial_or_rejected",
    }


def _exec_add_chamfer(model: Any, op: dict[str, Any], *, guard: Any) -> dict[str, Any]:
    """Append a native SolidWorks chamfer on uniquely matched sharp edges."""
    from bridge.sw_session import cast
    from . import api_functions as api, native_feature_state as health

    fname = op["feature_name"]
    d1 = float(op["distance_mm"])
    d2 = op.get("distance2_mm")
    angle_deg = float(op.get("angle_deg", 45.0))

    guard()
    baseline = health.snapshot(model)
    if not baseline["healthy"]:
        raise RuntimeError("HEALTHY_BASELINE_REQUIRED_BEFORE_CHAMFER")
    edges, targets = _resolve_native_edges_for_op(model, op)

    guard()
    api.clear_selection(model)
    for i, edge in enumerate(edges):
        if not cast(edge, "IEntity").Select4(i > 0, None):
            raise RuntimeError("CHAMFER_EDGE_SELECTION_FAILED")

    fm = cast(model.FeatureManager, "IFeatureManager")
    guard()
    if d2 is not None:
        # Type 2 = Distance-Distance chamfer (options=0, width=d1_m, other_dist=d2_m)
        feat = cast(fm.InsertFeatureChamfer(0, 2, d1 / 1000.0, 0.0, float(d2) / 1000.0, 0.0, 0.0, 0.0), "IFeature")
    else:
        # Type 1 = Angle-Distance chamfer (width=d1_m, angle=rad)
        feat = cast(fm.InsertFeatureChamfer(0, 1, d1 / 1000.0, math.radians(angle_deg), 0.0, 0.0, 0.0, 0.0), "IFeature")
    if feat is None:
        raise RuntimeError(f"CHAMFER_RETURNED_NULL: {fname}")
    guard()
    feat.Name = fname
    api.rebuild(model)

    after_health = health.snapshot(model)
    if not after_health["healthy"]:
        raise RuntimeError(f"CHAMFER_FEATURE_HEALTH_ERROR: {fname}")
    if not set(health.identities(baseline)).issubset(set(health.identities(after_health))):
        raise RuntimeError("UPSTREAM_FEATURE_IDENTITIES_CHANGED_DURING_CHAMFER")

    return {
        "op": "add_chamfer",
        "feature_name": fname,
        "distance_mm": d1,
        "distance2_mm": float(d2) if d2 is not None else None,
        "angle_deg": None if d2 is not None else angle_deg,
        "scope": op["scope"],
        "requested_edges": len(targets),
        "new_features_created": 1,
        "ok": True,
        "status": "committed",
    }


def _reverify_operations_after_reopen(model: Any, ops: list[dict[str, Any]], op_results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Re-read edited parameters / fillet radii from the read-only reopened SolidWorks document."""
    from bridge.sw_session import cast
    from . import api_functions as api, native_feature_state as health

    part = cast(model, "IPartDoc")
    checks: list[dict[str, Any]] = []
    for op, res in zip(ops, op_results):
        kind = op["op"]
        if kind == "edit_cut_depth":
            feat = cast(part.FeatureByName(op["feature_name"]), "IFeature")
            if feat is None:
                checks.append({"op": kind, "target": op["feature_name"], "ok": False, "reason": "FEATURE_MISSING_AFTER_REOPEN"})
                continue
            actual = float(cast(feat.GetDefinition(), "IExtrudeFeatureData2").GetDepth(True)) * 1000.0
            ok = math.isclose(actual, float(op["depth_mm"]), abs_tol=1e-4, rel_tol=0.0)
            checks.append({"op": kind, "target": op["feature_name"], "actual_mm": round(actual, 6), "expected_mm": op["depth_mm"], "ok": ok})
        elif kind == "edit_dimension":
            dim = cast(model.Parameter(op["dimension_name"]), "IDimension")
            if dim is None:
                checks.append({"op": kind, "target": op["dimension_name"], "ok": False, "reason": "DIMENSION_MISSING_AFTER_REOPEN"})
                continue
            rv = dim.GetSystemValue3(1, None)
            actual = (float(rv[0]) if isinstance(rv, (list, tuple)) and rv else float(rv)) * 1000.0
            ok = math.isclose(actual, float(op["value_mm"]), abs_tol=1e-4, rel_tol=0.0)
            checks.append({"op": kind, "target": op["dimension_name"], "actual_mm": round(actual, 6), "expected_mm": op["value_mm"], "ok": ok})
        elif kind == "add_fillet":
            created = res.get("created_features") or []
            if not created or res.get("failed_edge_indices"):
                checks.append({"op": kind, "target": op["feature_name"], "ok": False, "reason": "INCOMPLETE_FILLET_COVERAGE"})
                continue
            all_r_ok = True
            radii: list[float] = []
            for cname in created:
                feat = cast(part.FeatureByName(cname), "IFeature")
                if feat is None:
                    all_r_ok = False
                    break
                r_rb = float(api.verify_fillet_radius(feat, float(op["radius_mm"])))
                radii.append(round(r_rb, 6))
                if abs(r_rb - float(op["radius_mm"])) > float(op.get("tolerance_mm", 0.01)):
                    all_r_ok = False
            checks.append({"op": kind, "target": op["feature_name"], "radii_mm": radii, "ok": all_r_ok})
        elif kind == "add_chamfer":
            feat = cast(part.FeatureByName(op["feature_name"]), "IFeature")
            ok = feat is not None and health.snapshot(model)["healthy"]
            checks.append({"op": kind, "target": op["feature_name"], "ok": bool(ok)})
    return checks


def run_edit_worker(mode: str, plan_path: str, digest: str, native_pid: int, run_id: str, root: Path) -> None:
    """Isolated child worker entrypoint for `solidworks_edit_part` (`inspect` or `apply`).

    NEVER called in the MCP stdio parent process; invoked strictly via `tools/mcp_server.py --_edit-worker`.
    """
    if mode not in ("inspect", "apply"):
        raise ValueError(f"INVALID_EDIT_WORKER_MODE: {mode!r}")

    preflight, inputs = preflight_edit_plan(plan_path, root, require_operations=(mode == "apply"))
    if inputs is None or preflight["preflight_sha256"] != digest:
        raise ValueError("EDIT_PREFLIGHT_CHANGED_OR_BLOCKED")

    from . import solidworks_agent_mcp as sw_mcp
    out, delivery = sw_mcp._run_paths({"run_id": run_id}, root)
    out.mkdir(parents=True, exist_ok=True)
    delivery.mkdir(parents=True, exist_ok=True)

    plan = inputs["plan"]
    source_path: Path = inputs["source_path"]
    source_sha: str = inputs["source_sha256"]
    req_spec = inputs["requirements"]
    bindings: dict[str, str] = inputs["bindings"]

    pending = root / "output/assembly_reconstruction/native_call_pending.json"
    record_path = delivery / ("PART_INSPECTION.json" if mode == "inspect" else "NATIVE_EDIT_RECORD.json")
    started = time.perf_counter()
    state: dict[str, Any] = {
        "mode": mode,
        "run_id": run_id,
        "stage": "preflight",
        "started_at": workflow.now(),
        "native_pid": native_pid,
        "preflight_sha256": digest,
        "source_part": str(source_path),
        "source_sha256": source_sha,
        "bindings": bindings,
        "completed": False,
        "new_part_calls": 0,
    }
    workflow.atomic(record_path, state)

    try:
        with workflow.lock(root / "output/.p6_cad.lock"):
            reconstruction.require_agent_native_host(native_pid)
            if pending.exists():
                raise RuntimeError("NATIVE_STATE_REQUIRES_REVIEW")
            if any(workflow.sha(p) != sha for p, sha in bindings.items()):
                raise RuntimeError("EDIT_INPUTS_CHANGED_BEFORE_NATIVE")

            runtime = root / "output/p1_runtime/pywin32"
            if runtime.is_dir():
                site.addsitedir(str(runtime))
            from bridge.sw_session import SWSession, cast
            from bridge.native_target import require_target
            from . import api_functions as api, native_cut_edit, native_feature_state as health

            session = SWSession.attach_existing(native_pid, visible=True)
            if session.app.GetDocuments() or session.app.ActiveDoc is not None:
                raise RuntimeError("IDLE_SESSION_REQUIRED")

            with pending.open("x", encoding="utf-8") as fh:
                json.dump(
                    {"token": uuid4().hex, "pid": native_pid, "run": str(out), "operation": f"solidworks_edit_part:{mode}"},
                    fh,
                )

            working = out / f"working_{source_path.name}"
            shutil.copy2(source_path, working)
            if workflow.sha(working) != source_sha:
                raise RuntimeError("WORKING_COPY_SHA_MISMATCH")

            open_opts = 3 if mode == "inspect" else 1  # 3 = silent + read-only; 1 = silent
            model = cast(session.app.OpenDoc6(str(working), 1, open_opts, "", 0, 0), "IModelDoc2")
            session.model = model
            if model is None:
                raise RuntimeError("NATIVE_OPEN_FAILED")
            session.app.ActivateDoc2(model.GetTitle(), False, 0)
            config = str(cast(cast(model.ConfigurationManager, "IConfigurationManager").ActiveConfiguration, "IConfiguration").Name)

            def guard(target_path: Path = working):
                return require_target(session.app, session.model, native_pid=native_pid, path=target_path, configuration=config)

            guard()
            baseline_health = health.snapshot(model)
            dims_mm_before, bbox_before = api.read_part_box_m(model)
            vol_before = float(api.volume_m3(model) or 0.0) * 1e9
            state.update(
                baseline_health=baseline_health,
                baseline_dims_mm=[round(v * 1000.0, 4) for v in dims_mm_before] if dims_mm_before else None,
                baseline_volume_mm3=round(vol_before, 3),
            )

            if mode == "inspect":
                sharp_inv, _edges = blend.inspect(model)
                named_dims = _collect_part_dimensions(model)
                preview_png = delivery / f"{source_path.stem}_inspect_preview.png"
                try:
                    import run_reconstruct
                    run_reconstruct.preview(model, preview_png)
                except Exception:
                    preview_png = None
                session.close_current()
                if workflow.sha(working) != source_sha or workflow.sha(source_path) != source_sha:
                    raise RuntimeError("INSPECT_MODIFIED_NATIVE_PART")
                if session.app.GetDocuments() or session.app.ActiveDoc is not None:
                    raise RuntimeError("OWNED_DOCUMENTS_REMAIN")
                state.update(
                    stage="completed_inspection",
                    completed=True,
                    dimensions=named_dims,
                    sharp_edge_inventory=sharp_inv,
                    preview_png=str(preview_png) if (preview_png and preview_png.is_file()) else None,
                    source_unchanged=True,
                    documents_empty=True,
                    solver_calls=0,
                    finished_at=workflow.now(),
                    elapsed_s=round(time.perf_counter() - started, 3),
                )
                workflow.atomic(record_path, state)
                pending.rename(out / "native_operation_completed.json")
                return

            # mode == "apply"
            if not baseline_health["healthy"]:
                raise RuntimeError("SOURCE_PART_HAS_FEATURE_ERRORS")
            op_results: list[dict[str, Any]] = []
            for op in plan["operations"]:
                kind = op["op"]
                if kind == "edit_cut_depth":
                    guard()
                    res = native_cut_edit.edit_depth(
                        model,
                        op["feature_name"],
                        op["expected_before_mm"],
                        op["depth_mm"],
                        expected_native_id=op.get("expected_native_id"),
                    )
                    res["op"] = kind
                    res["ok"] = True
                    res["status"] = "committed"
                    op_results.append(res)
                elif kind == "edit_dimension":
                    op_results.append(_exec_edit_dimension(model, op, guard=guard))
                elif kind == "add_fillet":
                    op_results.append(_exec_add_fillet(model, op, guard=guard))
                elif kind == "add_chamfer":
                    op_results.append(_exec_add_chamfer(model, op, guard=guard))
                if not op_results[-1].get("ok"):
                    break

            after_health = health.snapshot(model)
            dims_mm_after, _ = api.read_part_box_m(model)
            vol_after = float(api.volume_m3(model) or 0.0) * 1e9
            req_observed = reconstruction.observe(model, req_spec) if req_spec is not None else None

            delivered_sldprt = delivery / plan["output_name"]
            guard()
            saved = model.SaveAs4(str(delivered_sldprt), 0, 1, 0, 0)
            if isinstance(saved, (tuple, list)):
                saved = saved[0]
            if not saved or not delivered_sldprt.is_file():
                raise RuntimeError("NATIVE_SAVE_EDITED_PART_FAILED")

            delivered_step: Path | None = None
            if plan.get("export_step", True):
                step_target = delivered_sldprt.with_suffix(".step")
                guard(delivered_sldprt)
                step_saved = model.SaveAs4(str(step_target), 0, 1, 0, 0)
                if isinstance(step_saved, (tuple, list)):
                    step_saved = step_saved[0]
                if step_saved and step_target.is_file():
                    delivered_step = step_target

            guard(delivered_sldprt)
            delivered_sha = workflow.sha(delivered_sldprt)
            session.close_current()

            # Mandatory independent read-only reopen verification!
            reopen_model = cast(session.app.OpenDoc6(str(delivered_sldprt), 1, 3, "", 0, 0), "IModelDoc2")
            session.model = reopen_model
            if reopen_model is None:
                raise RuntimeError("READONLY_REOPEN_FAILED")
            guard(delivered_sldprt)
            reopened_health = health.snapshot(reopen_model)
            reopened_op_checks = _reverify_operations_after_reopen(reopen_model, plan["operations"], op_results)
            req_reopened = reconstruction.observe(reopen_model, req_spec) if req_spec is not None else None

            preview_png = delivery / f"{delivered_sldprt.stem}_preview.png"
            try:
                import run_reconstruct
                run_reconstruct.preview(reopen_model, preview_png)
            except Exception:
                preview_png = None
            session.close_current()

            if workflow.sha(delivered_sldprt) != delivered_sha:
                raise RuntimeError("READONLY_REOPEN_MODIFIED_DELIVERED_SLDPRT")
            if workflow.sha(source_path) != source_sha:
                raise RuntimeError("SOURCE_PART_MODIFIED_DURING_EDIT")
            if session.app.GetDocuments() or session.app.ActiveDoc is not None:
                raise RuntimeError("OWNED_DOCUMENTS_REMAIN")
            if any(workflow.sha(p) != sha for p, sha in bindings.items()):
                raise RuntimeError("EDIT_INPUTS_CHANGED_DURING_NATIVE")

            all_ops_ok = (
                len(op_results) == len(plan["operations"])
                and all(r.get("ok") is True for r in op_results)
                and all(c.get("ok") is True for c in reopened_op_checks)
            )
            health_ok = (
                after_health["healthy"]
                and reopened_health["healthy"]
                and health.identities(reopened_health) == health.identities(after_health)
            )
            req_ok = True
            if req_spec is not None:
                req_ok = bool(
                    req_observed
                    and req_reopened
                    and req_observed["drawing_requirements"]["ok"]
                    and req_reopened["drawing_requirements"]["ok"]
                )
            edit_verified = bool(all_ops_ok and health_ok and req_ok)

            state.update(
                stage="completed" if edit_verified else "completed_with_rejections",
                completed=True,
                edit_verified=edit_verified,
                read_only_reopen_verified=True,
                source_unchanged=True,
                documents_empty=True,
                solver_calls=0,
                delivered_sldprt=str(delivered_sldprt),
                delivered_sha256=delivered_sha,
                delivered_step=str(delivered_step) if delivered_step else None,
                preview_png=str(preview_png) if (preview_png and preview_png.is_file()) else None,
                after_dims_mm=[round(v * 1000.0, 4) for v in dims_mm_after] if dims_mm_after else None,
                after_volume_mm3=round(vol_after, 3),
                after_health=after_health,
                reopened_health=reopened_health,
                operation_results=op_results,
                reopened_operation_checks=reopened_op_checks,
                observed_requirements=req_observed,
                reopened_requirements=req_reopened,
                finished_at=workflow.now(),
                elapsed_s=round(time.perf_counter() - started, 3),
            )
            workflow.atomic(record_path, state)
            pending.rename(out / "native_operation_completed.json")
    except BaseException as exc:
        state.update(
            stage="error",
            completed=False,
            edit_verified=False,
            error=str(exc),
            traceback=traceback.format_exc(),
            finished_at=workflow.now(),
        )
        workflow.atomic(record_path, state)
        raise
