# -*- coding: utf-8 -*-
"""Pure Open-Source Direct B-rep STEP Modeling Engine (Breakthrough 3, Zero COM).

Enables interactive CAD operations directly on ANY `.STEP/.STP` solid — both AIMR-built
parametric parts AND externally imported SolidWorks/Creo/UG/Fusion `.STEP` files —
driven by picked B-rep `face_id` (`F<tag>`) and `edge_id` (`E<tag>`):
  1. `hole_on_face`          — Drill a blind or through circular hole normal to ANY planar face.
  2. `extrude_on_face`       — Add boss or cut pocket (circle or rectangle) normal to ANY planar face.
  3. `fillet_edges`          — Apply native OpenCASCADE constant-radius fillets to picked edges.
  4. `chamfer_edges`         — Apply native OpenCASCADE equal-distance chamfers to picked edges.
  5. `resize_cylindrical_hole` — Enlarge or shrink an existing cylindrical hole on ANY STEP solid.
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

try:
    from core import app_paths, factory_release_pack, occ_builder
except ImportError:
    from src.core import app_paths, factory_release_pack, occ_builder


PROJECT_ROOT = Path(__file__).resolve().parents[2]
_EDIT_ID_RE = re.compile(r"^EDIT_[A-Za-z0-9_-]{6,48}$")
_FACE_ID_RE = re.compile(r"^F(\d+)$", re.IGNORECASE)
_EDGE_ID_RE = re.compile(r"^E(\d+)$", re.IGNORECASE)
_SAFE_RE = re.compile(r"[^A-Za-z0-9_\u4e00-\u9fff.-]+")
_LEAD_MM = 0.25


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_file(path: Path) -> str:
    h = sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_face_tag(face_id: Any) -> int:
    if isinstance(face_id, int) and face_id > 0:
        return face_id
    s = str(face_id or "").strip()
    m = _FACE_ID_RE.match(s)
    if not m:
        raise ValueError(f"非法面编号 face_id={face_id!r}（格式应为 'F1'、'F2' 等）")
    return int(m.group(1))


def _parse_edge_tags(edge_ids: Any) -> list[int]:
    if isinstance(edge_ids, (str, int)):
        raw_list = [edge_ids]
    elif isinstance(edge_ids, (list, tuple)):
        raw_list = list(edge_ids)
    else:
        raise ValueError("edge_ids 必须是边编号数组（如 ['E1', 'E2']）")
    out: list[int] = []
    seen: set[int] = set()
    for item in raw_list:
        if isinstance(item, int) and item > 0:
            t = item
        else:
            s = str(item or "").strip()
            m = _EDGE_ID_RE.match(s)
            if not m:
                raise ValueError(f"非法边编号 edge_id={item!r}（格式应为 'E1'、'E2' 等）")
            t = int(m.group(1))
        if t not in seen:
            seen.add(t)
            out.append(t)
    if not out:
        raise ValueError("请至少选择一条 B-rep 棱边（edge_ids 不能为空）。")
    return out


def _orthonormal_frame(normal: list[float]) -> tuple[list[float], list[float], list[float]]:
    nx, ny, nz = float(normal[0]), float(normal[1]), float(normal[2])
    nl = math.hypot(nx, ny, nz)
    if nl < 1e-10:
        raise ValueError("平面法向量无效（零向量）。")
    n = [nx / nl, ny / nl, nz / nl]
    ref = [0.0, 0.0, 1.0] if abs(n[2]) < 0.9 else [1.0, 0.0, 0.0]
    ux = ref[1] * n[2] - ref[2] * n[1]
    uy = ref[2] * n[0] - ref[0] * n[2]
    uz = ref[0] * n[1] - ref[1] * n[0]
    ul = math.hypot(ux, uy, uz) or 1.0
    u = [ux / ul, uy / ul, uz / ul]
    v = [
        n[1] * u[2] - n[2] * u[1],
        n[2] * u[0] - n[0] * u[2],
        n[0] * u[1] - n[1] * u[0],
    ]
    return u, v, n


def _project_point_onto_plane(pt: list[float], origin: list[float], normal: list[float]) -> list[float]:
    d = sum((pt[k] - origin[k]) * normal[k] for k in range(3))
    return [pt[k] - d * normal[k] for k in range(3)]


def _pos_float(val: Any, name: str, *, min_val: float = 0.05) -> float:
    try:
        f = float(val)
    except Exception as exc:
        raise ValueError(f"{name} 必须是正实数，收到 {val!r}") from exc
    if not math.isfinite(f) or f < min_val:
        raise ValueError(f"{name} 必须 ≥ {min_val:g} mm，收到 {f:g}")
    return f


def _analyze_face_in_session(gmsh_mod, ftag: int, vol_tags: list[int], diag: float) -> dict[str, Any]:
    """Read exact live analytical B-rep face info inside an active Gmsh OCC session."""
    all_faces = {int(t) for _, t in gmsh_mod.model.getEntities(2)}
    if ftag not in all_faces:
        raise ValueError(f"当前 STEP 实体中不存在面 F{ftag}（共有 {len(all_faces)} 个面）。")

    raw_ftype = gmsh_mod.model.getType(2, ftag)
    fkind = occ_builder._classify_surface_kind(raw_ftype)
    com = [float(v) for v in gmsh_mod.model.occ.getCenterOfMass(2, ftag)]
    lo_uv, hi_uv = gmsh_mod.model.getParametrizationBounds(2, ftag)
    uv_mid = [0.5 * (float(lo_uv[0]) + float(hi_uv[0])), 0.5 * (float(lo_uv[1]) + float(hi_uv[1]))]
    surf_pt = [float(v) for v in gmsh_mod.model.getValue(2, ftag, uv_mid)]
    eps = max(0.01, min(0.08, diag * 0.0005))

    def _inside(pt: list[float]) -> bool:
        for vt in vol_tags:
            try:
                if gmsh_mod.model.isInside(3, vt, pt):
                    return True
            except Exception:
                continue
        return False

    rn = [float(v) for v in gmsh_mod.model.getNormal(ftag, uv_mid)]
    rnl = math.hypot(rn[0], rn[1], rn[2]) or 1.0
    n_unit = [rn[0] / rnl, rn[1] / rnl, rn[2] / rnl]
    if _inside([surf_pt[k] + n_unit[k] * eps for k in range(3)]) and not _inside([surf_pt[k] - n_unit[k] * eps for k in range(3)]):
        n_unit = [-n_unit[0], -n_unit[1], -n_unit[2]]

    info: dict[str, Any] = {
        "face_id": f"F{ftag}",
        "tag": ftag,
        "kind": fkind,
        "center_mm": com,
        "surface_point_mm": surf_pt,
        "normal_mm": n_unit,
    }

    if fkind == "cylinder":
        sec = [float(v) for v in gmsh_mod.model.getSecondDerivative(2, ftag, uv_mid)[:3]]
        deriv = [float(v) for v in gmsh_mod.model.getDerivative(2, ftag, uv_mid)]
        dv = deriv[3:6]
        r_len = math.hypot(sec[0], sec[1], sec[2])
        dv_len = math.hypot(dv[0], dv[1], dv[2])
        if r_len <= 1e-6 or dv_len <= 1e-9:
            raise ValueError(f"圆柱面 F{ftag} 曲率退化，无法直接修改孔径。")
        r_u = [sec[k] / r_len for k in range(3)]
        ax_u = [dv[k] / dv_len for k in range(3)]
        dom = max(range(3), key=lambda k: abs(ax_u[k]))
        if ax_u[dom] < 0:
            ax_u = [-ax_u[0], -ax_u[1], -ax_u[2]]
        ax_pt = [surf_pt[k] + sec[k] for k in range(3)]
        c_eps = min(0.05, max(0.005, r_len * 0.1))
        in_toward = _inside([surf_pt[k] + r_u[k] * c_eps for k in range(3)])
        in_away = _inside([surf_pt[k] - r_u[k] * c_eps for k in range(3)])
        is_hole = bool(in_away and not in_toward)
        projs: list[float] = []
        for bd, bt in gmsh_mod.model.getBoundary([(2, ftag)], combined=False, oriented=False, recursive=True):
            if bd == 0:
                vx, vy, vz = gmsh_mod.model.getValue(0, abs(int(bt)), [])
                projs.append(vx * ax_u[0] + vy * ax_u[1] + vz * ax_u[2])
        if not projs:
            raise ValueError(f"圆柱面 F{ftag} 无法提取轴向起止端点。")
        info.update({
            "radius_mm": r_len,
            "diameter_mm": 2.0 * r_len,
            "axis_mm": ax_u,
            "axis_point_mm": ax_pt,
            "is_hole": is_hole,
            "span_lo": min(projs),
            "span_hi": max(projs),
        })

    return info


def inspect_step_topology(step_path: str | Path, *, project_root: Path | None = None) -> dict[str, Any]:
    """Return full B-rep face_id / edge_id topology table for any sandboxed `.STEP/.STP` file."""
    root = Path(project_root or PROJECT_ROOT).resolve()
    sp = factory_release_pack.resolve_safe_artifact(step_path, project_root=root, must_exist=True)
    if sp.suffix.lower() not in (".step", ".stp"):
        raise ValueError(f"仅支持 .step/.stp 文件：{sp.name}")
    mesh = occ_builder.extract_step_preview_mesh(sp)
    return {
        "ok": True,
        "engine": "opencascade_direct_topology_v4.7",
        "sw_solver_calls": 0,
        "step_path": str(sp),
        "source_file": sp.name,
        "bodies": mesh.get("bodies", 1),
        "volume_mm3": mesh.get("volume_mm3", 0.0),
        "bbox_mm": mesh.get("bbox_mm", []),
        "bounds_mm": mesh.get("bounds_mm", []),
        "topology_summary": mesh.get("topology_summary", {}),
        "faces": mesh.get("faces", []),
        "edges": mesh.get("edges_meta", []),
    }


def apply_direct_step_edit(
    step_path: str | Path,
    operation: dict[str, Any],
    *,
    project_root: Path | None = None,
    out_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Apply a direct OpenCASCADE 3D B-rep edit (`hole_on_face` / `extrude_on_face` / `fillet_edges` /
    `chamfer_edges` / `resize_cylindrical_hole`) to ANY sandboxed `.STEP` file and emit fresh STEP+STL+mesh."""
    import gmsh  # type: ignore

    if not isinstance(operation, dict):
        raise ValueError("operation 必须是操作参数对象。")
    op_kind = str(operation.get("op") or operation.get("kind") or "").strip().lower()
    valid_ops = {"hole_on_face", "extrude_on_face", "fillet_edges", "chamfer_edges", "resize_cylindrical_hole"}
    if op_kind not in valid_ops:
        raise ValueError(f"不支持的直接建模操作 {op_kind!r}（可选：{', '.join(sorted(valid_ops))}）")

    root = Path(project_root or PROJECT_ROOT).resolve()
    sp = factory_release_pack.resolve_safe_artifact(step_path, project_root=root, must_exist=True)
    if sp.suffix.lower() not in (".step", ".stp"):
        raise ValueError(f"仅支持 .step/.stp 文件：{sp.name}")

    out_root = app_paths.get_output_root(root, create=True).resolve()
    edit_id = f"EDIT_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{uuid4().hex[:6]}"
    if out_dir:
        target_dir = Path(out_dir).resolve()
        repo_out = (root / "output").resolve()
        if not (target_dir.is_relative_to(out_root) or target_dir.is_relative_to(repo_out)):
            raise PermissionError(f"输出目录越界：{out_dir}")
    else:
        target_dir = (out_root / "occ_direct_edits" / edit_id).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    stem = _SAFE_RE.sub("_", sp.stem).strip("._") or "Edited_Part"
    step_out = target_dir / f"{stem}_{op_kind}.step"
    stl_out = target_dir / f"{stem}_{op_kind}.stl"
    mesh_out = target_dir / f"{stem}_{op_kind}.mesh.json"

    edit_detail: dict[str, Any] = {"op": op_kind}

    with occ_builder._OCC_BUILD_LOCK:
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add(f"aimr_direct_{op_kind}")
            occ = gmsh.model.occ
            occ.importShapes(str(sp))
            occ.synchronize()

            vols_before = gmsh.model.getEntities(3)
            if not vols_before:
                raise ValueError("STEP 文件中未包含有效三维实体（Solid），无法执行直接建模。")
            vol_tags = [int(t) for _, t in vols_before]
            vol_before = sum(abs(float(occ.getMass(3, t))) for t in vol_tags)
            bb_all = gmsh.model.getBoundingBox(-1, -1)
            diag = max(10.0, math.hypot(bb_all[3] - bb_all[0], bb_all[4] - bb_all[1], bb_all[5] - bb_all[2]))

            if op_kind == "hole_on_face":
                ftag = _parse_face_tag(operation.get("face_id"))
                finfo = _analyze_face_in_session(gmsh, ftag, vol_tags, diag)
                if finfo["kind"] != "plane":
                    raise ValueError(f"在面上打孔仅支持平面，F{ftag} 的几何类型为 {finfo['kind']!r}。")
                dia = _pos_float(operation.get("diameter_mm", operation.get("diameter")), "diameter_mm", min_val=0.4)
                through = bool(operation.get("through", False))
                depth = diag * 1.6 if through else _pos_float(operation.get("depth_mm", operation.get("depth")), "depth_mm", min_val=0.2)

                n_hat = finfo["normal_mm"]
                u_hat, v_hat, _ = _orthonormal_frame(n_hat)
                raw_pt = operation.get("point_mm")
                if isinstance(raw_pt, (list, tuple)) and len(raw_pt) == 3:
                    p0 = _project_point_onto_plane([float(raw_pt[k]) for k in range(3)], finfo["surface_point_mm"], n_hat)
                else:
                    p0 = _project_point_onto_plane(finfo["center_mm"], finfo["surface_point_mm"], n_hat)
                u_off = float(operation.get("u_offset_mm") or 0.0)
                v_off = float(operation.get("v_offset_mm") or 0.0)
                p0 = [p0[k] + u_off * u_hat[k] + v_off * v_hat[k] for k in range(3)]

                start = [p0[k] + _LEAD_MM * n_hat[k] for k in range(3)]
                axis_vec = [-(depth + _LEAD_MM) * n_hat[k] for k in range(3)]
                cyl_tag = occ.addCylinder(start[0], start[1], start[2], axis_vec[0], axis_vec[1], axis_vec[2], dia * 0.5)
                out_vols, _ = occ.cut(vols_before, [(3, cyl_tag)], removeObject=True, removeTool=True)
                occ.synchronize()
                if not out_vols:
                    raise ValueError("打孔布尔切除后实体为空（请检查孔径或位置是否超出实体边界）。")
                edit_detail.update({
                    "face_id": f"F{ftag}",
                    "center_mm": [round(v, 3) for v in p0],
                    "normal_mm": [round(v, 5) for v in n_hat],
                    "diameter_mm": dia,
                    "depth_mm": None if through else depth,
                    "through": through,
                })

            elif op_kind == "extrude_on_face":
                ftag = _parse_face_tag(operation.get("face_id"))
                finfo = _analyze_face_in_session(gmsh, ftag, vol_tags, diag)
                if finfo["kind"] != "plane":
                    raise ValueError(f"选面拉伸/挖槽仅支持平面，F{ftag} 的几何类型为 {finfo['kind']!r}。")
                mode = str(operation.get("mode") or "add").strip().lower()
                if mode not in ("add", "cut"):
                    raise ValueError(f"extrude_on_face.mode 仅支持 'add' 或 'cut'，收到 {mode!r}")
                shape = str(operation.get("shape") or "circle").strip().lower()
                if shape not in ("circle", "rect"):
                    raise ValueError(f"extrude_on_face.shape 仅支持 'circle' 或 'rect'，收到 {shape!r}")
                depth = _pos_float(operation.get("depth_mm", operation.get("depth")), "depth_mm", min_val=0.2)

                n_hat = finfo["normal_mm"]
                u_hat, v_hat, _ = _orthonormal_frame(n_hat)
                raw_pt = operation.get("point_mm")
                if isinstance(raw_pt, (list, tuple)) and len(raw_pt) == 3:
                    p0 = _project_point_onto_plane([float(raw_pt[k]) for k in range(3)], finfo["surface_point_mm"], n_hat)
                else:
                    p0 = _project_point_onto_plane(finfo["center_mm"], finfo["surface_point_mm"], n_hat)
                u_off = float(operation.get("u_offset_mm") or 0.0)
                v_off = float(operation.get("v_offset_mm") or 0.0)
                p0 = [p0[k] + u_off * u_hat[k] + v_off * v_hat[k] for k in range(3)]

                if shape == "circle":
                    dia = _pos_float(operation.get("diameter_mm", operation.get("diameter")), "diameter_mm", min_val=0.4)
                    if mode == "add":
                        overlap = 0.08
                        s_pt = [p0[k] - overlap * n_hat[k] for k in range(3)]
                        vec = [(depth + overlap) * n_hat[k] for k in range(3)]
                    else:
                        s_pt = [p0[k] + _LEAD_MM * n_hat[k] for k in range(3)]
                        vec = [-(depth + _LEAD_MM) * n_hat[k] for k in range(3)]
                    tool_tag = occ.addCylinder(s_pt[0], s_pt[1], s_pt[2], vec[0], vec[1], vec[2], dia * 0.5)
                    tool_entities = [(3, tool_tag)]
                    edit_detail["diameter_mm"] = dia
                else:
                    w = _pos_float(operation.get("width_mm", operation.get("w")), "width_mm", min_val=0.4)
                    h = _pos_float(operation.get("height_mm", operation.get("h")), "height_mm", min_val=0.4)
                    hw, hh = 0.5 * w, 0.5 * h
                    if mode == "add":
                        overlap = 0.08
                        base_o = [p0[k] - overlap * n_hat[k] for k in range(3)]
                        ext_v = [(depth + overlap) * n_hat[k] for k in range(3)]
                    else:
                        base_o = [p0[k] + _LEAD_MM * n_hat[k] for k in range(3)]
                        ext_v = [-(depth + _LEAD_MM) * n_hat[k] for k in range(3)]
                    corners = [
                        [base_o[k] - hw * u_hat[k] - hh * v_hat[k] for k in range(3)],
                        [base_o[k] + hw * u_hat[k] - hh * v_hat[k] for k in range(3)],
                        [base_o[k] + hw * u_hat[k] + hh * v_hat[k] for k in range(3)],
                        [base_o[k] - hw * u_hat[k] + hh * v_hat[k] for k in range(3)],
                    ]
                    pt_tags = [occ.addPoint(c[0], c[1], c[2]) for c in corners]
                    ln_tags = [occ.addLine(pt_tags[i], pt_tags[(i + 1) % 4]) for i in range(4)]
                    cl = occ.addCurveLoop(ln_tags)
                    ps = occ.addPlaneSurface([cl])
                    extruded = occ.extrude([(2, ps)], ext_v[0], ext_v[1], ext_v[2])
                    tool_entities = [(d, t) for d, t in extruded if d == 3]
                    edit_detail.update({"width_mm": w, "height_mm": h})

                if mode == "add":
                    out_vols, _ = occ.fuse(vols_before, tool_entities, removeObject=True, removeTool=True)
                else:
                    out_vols, _ = occ.cut(vols_before, tool_entities, removeObject=True, removeTool=True)
                occ.synchronize()
                if not out_vols:
                    raise ValueError(f"选面 {'拉伸' if mode == 'add' else '挖槽'} 后实体为空。")
                edit_detail.update({
                    "face_id": f"F{ftag}",
                    "mode": mode,
                    "shape": shape,
                    "center_mm": [round(v, 3) for v in p0],
                    "depth_mm": depth,
                })

            elif op_kind == "fillet_edges":
                etags = _parse_edge_tags(operation.get("edge_ids") or operation.get("edge_id"))
                radius = _pos_float(operation.get("radius_mm", operation.get("radius")), "radius_mm", min_val=0.1)
                all_edges = {int(t) for _, t in gmsh.model.getEntities(1)}
                missing = [f"E{t}" for t in etags if t not in all_edges]
                if missing:
                    raise ValueError(f"当前 STEP 实体中不存在棱边：{', '.join(missing)}")
                # Group edges by parent volume (3D -> 2D faces -> 1D edges)
                applied = 0
                for vt in vol_tags:
                    v_face_ents = gmsh.model.getBoundary([(3, vt)], combined=False, oriented=False, recursive=False)
                    v_edges = {
                        abs(int(t))
                        for d, t in gmsh.model.getBoundary(v_face_ents, combined=False, oriented=False, recursive=False)
                        if d == 1
                    }
                    sub = [t for t in etags if t in v_edges]
                    if sub:
                        occ.fillet([vt], sub, [radius], removeVolume=True)
                        applied += len(sub)
                occ.synchronize()
                if applied == 0:
                    raise ValueError("所选棱边不属于任何实体体积，无法倒圆角。")
                edit_detail.update({"edge_ids": [f"E{t}" for t in etags], "radius_mm": radius})

            elif op_kind == "chamfer_edges":
                etags = _parse_edge_tags(operation.get("edge_ids") or operation.get("edge_id"))
                dist = _pos_float(operation.get("distance_mm", operation.get("distance", operation.get("size_mm"))), "distance_mm", min_val=0.1)
                all_edges = {int(t) for _, t in gmsh.model.getEntities(1)}
                missing = [f"E{t}" for t in etags if t not in all_edges]
                if missing:
                    raise ValueError(f"当前 STEP 实体中不存在棱边：{', '.join(missing)}")
                applied = 0
                for vt in vol_tags:
                    v_face_ents = gmsh.model.getBoundary([(3, vt)], combined=False, oriented=False, recursive=False)
                    v_faces = {abs(int(t)) for d, t in v_face_ents if d == 2}
                    v_edges = {
                        abs(int(t))
                        for d, t in gmsh.model.getBoundary(v_face_ents, combined=False, oriented=False, recursive=False)
                        if d == 1
                    }
                    sub_e: list[int] = []
                    sub_f: list[int] = []
                    for et in etags:
                        if et not in v_edges:
                            continue
                        up_f, _ = gmsh.model.getAdjacencies(1, et)
                        valid_adj = [int(f) for f in up_f if int(f) in v_faces]
                        if not valid_adj:
                            raise ValueError(f"棱边 E{et} 缺少相邻实体面，无法倒角。")
                        sub_e.append(et)
                        sub_f.append(valid_adj[0])
                    if sub_e:
                        occ.chamfer([vt], sub_e, sub_f, [dist] * len(sub_e), removeVolume=True)
                        applied += len(sub_e)
                occ.synchronize()
                if applied == 0:
                    raise ValueError("所选棱边不属于任何实体体积，无法倒角。")
                edit_detail.update({"edge_ids": [f"E{t}" for t in etags], "distance_mm": dist})

            elif op_kind == "resize_cylindrical_hole":
                ftag = _parse_face_tag(operation.get("face_id"))
                finfo = _analyze_face_in_session(gmsh, ftag, vol_tags, diag)
                if finfo["kind"] != "cylinder" or not finfo.get("is_hole"):
                    raise ValueError(f"改孔径仅支持内孔圆柱面，F{ftag} 为 {finfo['kind']!r}（is_hole={finfo.get('is_hole')}）。")
                old_d = float(finfo["diameter_mm"])
                new_d = _pos_float(operation.get("new_diameter_mm", operation.get("diameter_mm")), "new_diameter_mm", min_val=0.4)
                if abs(new_d - old_d) < 0.02:
                    raise ValueError(f"新孔径 {new_d:g} mm 与原孔径 {old_d:.2f} mm 几乎一致，无需修改。")

                ax = finfo["axis_mm"]
                ap = finfo["axis_point_mm"]
                # Project ap onto plane perpendicular to ax, then place start at span_lo along ax
                ap_dot = sum(ap[k] * ax[k] for k in range(3))
                ap_perp = [ap[k] - ap_dot * ax[k] for k in range(3)]
                s_lo = float(finfo["span_lo"])
                s_hi = float(finfo["span_hi"])
                span_len = max(0.5, s_hi - s_lo)

                cur_vols = vols_before
                if new_d < old_d:
                    # Shrink hole: plug old hole strictly within its axial span, then re-bore at new_d
                    plug_r = old_d * 0.5 + min(0.35, max(0.08, (old_d - new_d) * 0.25))
                    p_start = [ap_perp[k] + s_lo * ax[k] for k in range(3)]
                    p_vec = [span_len * ax[k] for k in range(3)]
                    plug_tag = occ.addCylinder(p_start[0], p_start[1], p_start[2], p_vec[0], p_vec[1], p_vec[2], plug_r)
                    cur_vols, _ = occ.fuse(cur_vols, [(3, plug_tag)], removeObject=True, removeTool=True)
                    occ.synchronize()

                c_start = [ap_perp[k] + (s_lo - _LEAD_MM) * ax[k] for k in range(3)]
                c_vec = [(span_len + 2.0 * _LEAD_MM) * ax[k] for k in range(3)]
                bore_tag = occ.addCylinder(c_start[0], c_start[1], c_start[2], c_vec[0], c_vec[1], c_vec[2], new_d * 0.5)
                out_vols, _ = occ.cut(cur_vols, [(3, bore_tag)], removeObject=True, removeTool=True)
                occ.synchronize()
                if not out_vols:
                    raise ValueError("改孔径布尔运算后实体为空，请检查新孔径是否超过实体壁厚边界。")
                edit_detail.update({
                    "face_id": f"F{ftag}",
                    "old_diameter_mm": round(old_d, 3),
                    "new_diameter_mm": round(new_d, 3),
                    "axis_mm": [round(v, 5) for v in ax],
                    "height_mm": round(span_len, 3),
                })

            vols_after = gmsh.model.getEntities(3)
            if not vols_after:
                raise RuntimeError("直接建模后未生成有效实体。")
            vol_after = sum(abs(float(occ.getMass(3, int(t)))) for _, t in vols_after)
            if vol_after <= 1e-3:
                raise RuntimeError("直接建模后实体体积退化为零。")

            vol_delta = vol_after - vol_before
            if op_kind == "hole_on_face" and vol_delta >= -1e-2:
                raise ValueError("打孔未切到实体材料（请确认点选位置在实体面内且法向无误）。")
            if op_kind == "extrude_on_face" and edit_detail.get("mode") == "add" and vol_delta <= 1e-2:
                raise ValueError("选面拉伸凸台未产生有效新增体积。")
            if op_kind == "extrude_on_face" and edit_detail.get("mode") == "cut" and vol_delta >= -1e-2:
                raise ValueError("选面挖槽未切到实体材料。")
            if op_kind in ("fillet_edges", "chamfer_edges") and abs(vol_delta) < 1e-4:
                raise ValueError("所选棱边圆角/倒角未生效（可能半径/倒角距过大或棱边共面平滑）。")

            # Export STEP BEFORE meshing (exact analytical B-rep)
            gmsh.write(str(step_out))
            mesh = occ_builder._extract_current_mesh_json(gmsh)
            mesh["volume_mm3"] = round(vol_after, 2)
            mesh["bodies"] = len(vols_after)
            mesh["source_file"] = step_out.name
            gmsh.write(str(stl_out))
            mesh_out.write_text(json.dumps(mesh, ensure_ascii=False), encoding="utf-8")
        finally:
            gmsh.finalize()

    rel_step = step_out.relative_to(out_root).as_posix() if step_out.is_relative_to(out_root) else ""
    receipt = {
        "ok": True,
        "engine": "opencascade_direct_edit_v4.7",
        "sw_solver_calls": 0,
        "solidworks_required": False,
        "edit_id": edit_id,
        "edited_at": _utc_now(),
        "source_step_path": str(sp),
        "operation": edit_detail,
        "bodies": mesh["bodies"],
        "dims_mm": mesh["bbox_mm"],
        "volume_before_mm3": round(vol_before, 2),
        "volume_after_mm3": round(vol_after, 2),
        "volume_delta_mm3": round(vol_delta, 2),
        "step_path": str(step_out),
        "step": str(step_out),
        "relative_step_path": rel_step,
        "step_bytes": step_out.stat().st_size,
        "step_sha256": _sha256_file(step_out),
        "stl_path": str(stl_out),
        "mesh_path": str(mesh_out),
        "topology_summary": mesh.get("topology_summary", {}),
        "urls": {
            "step": f"/api/workbench/occ-direct-edits/{edit_id}/file/step",
            "stl": f"/api/workbench/occ-direct-edits/{edit_id}/file/stl",
            "mesh_json": f"/api/workbench/occ-direct-edits/{edit_id}/file/mesh",
        },
    }
    (target_dir / "direct_edit_receipt.json").write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {**receipt, "mesh": mesh}


def get_direct_edit_file(edit_id: str, kind: str, *, project_root: Path | None = None) -> Path:
    """Safely locate an output file (`step` / `stl` / `mesh`) for a direct edit_id."""
    eid = str(edit_id or "").strip()
    if not _EDIT_ID_RE.match(eid):
        raise ValueError(f"非法直接编辑编号：{edit_id!r}")
    ext_map = {"step": "*.step", "stl": "*.stl", "mesh": "*.mesh.json"}
    pat = ext_map.get(str(kind or "").lower())
    if not pat:
        raise ValueError(f"不支持的文件类型：{kind!r}")
    root = Path(project_root or PROJECT_ROOT).resolve()
    base = (app_paths.get_output_root(root) / "occ_direct_edits").resolve()
    edir = (base / eid).resolve()
    if not edir.is_dir() or not edir.is_relative_to(base):
        raise FileNotFoundError(f"未找到直接建模记录：{eid}")
    matches = sorted(edir.glob(pat))
    if not matches:
        raise FileNotFoundError(f"直接建模记录 {eid} 缺少 {kind} 文件")
    return matches[0]
