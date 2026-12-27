# -*- coding: utf-8 -*-
"""Pure Open-Source B-rep Arbitrary-Plane Section Slicer & Rib/Cavity Continuity Auditor.

Zero SolidWorks COM (`sw_solver_calls = 0`):
  - Cuts any `.STEP/.STP` solid along arbitrary 3D planes (or an automatic longitudinal + transverse
    rib pair) using exact OpenCASCADE planar intersection (`gmsh.model.occ.intersect`).
  - Extracts exact 2D cross-section boundary polylines, exact B-rep section area, and dense 1D
    scanline solid intervals `[[v_start, v_end], ...]`.
  - Runs automated geometric continuity & cavity-clearance diagnostics shared across both OpenCASCADE
    slices and SolidWorks ray-section sample sets:
      * `RIB_BACK_VOID`           — split solid intervals along thickness (e.g. blind floating rib
                                    leaving an uncastable back-face cavity behind it)
      * `UNINTENDED_THROUGH_GAP`  — missing material in a declared `must_be_solid` / continuity zone
      * `INSUFFICIENT_SOLID_DEPTH`— partial fill below required depth ratio in a `must_be_solid` zone
      * `CAVITY_INTRUSION`        — unwanted solid intruding into a declared `must_be_void` flow/bore zone
  - Renders a publication-grade multi-panel PNG section overlay with red callouts on every defect.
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

import numpy as np

try:
    from core import app_paths, occ_builder
except ImportError:
    from src.core import app_paths, occ_builder


PROJECT_ROOT = Path(__file__).resolve().parents[2]
_SAFE_RE = re.compile(r"[^A-Za-z0-9_\u4e00-\u9fff.-]+")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_file(path: Path) -> str:
    h = sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _vec3(raw: Any, name: str) -> np.ndarray:
    if not isinstance(raw, (list, tuple)) or len(raw) != 3:
        raise ValueError(f"{name} 必须是长度为 3 的数值数组 [x, y, z]")
    arr = np.array([float(raw[0]), float(raw[1]), float(raw[2])], dtype=float)
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} 包含非法非有限数值")
    return arr


def _normalize_frame(origin_raw: Any, u_raw: Any, v_raw: Any) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Orthonormalize `(u_axis, v_axis)` via Gram-Schmidt and return `(origin, u, v, normal)`."""
    origin = _vec3(origin_raw, "origin")
    u_vec = _vec3(u_raw, "u_axis")
    u_len = float(np.linalg.norm(u_vec))
    if u_len < 1e-9:
        raise ValueError("u_axis 长度不能为零")
    u = u_vec / u_len

    v_vec = _vec3(v_raw, "v_axis")
    v_proj = v_vec - float(np.dot(v_vec, u)) * u
    v_len = float(np.linalg.norm(v_proj))
    if v_len < 1e-9:
        raise ValueError("v_axis 不能与 u_axis 平行或为零向量")
    v = v_proj / v_len
    n = np.cross(u, v)
    n_len = float(np.linalg.norm(n)) or 1.0
    n = n / n_len
    return origin, u, v, n


def _merge_intervals(intervals: list[list[float]], tol: float = 1e-4) -> list[list[float]]:
    cleaned = sorted(
        ([min(float(a), float(b)), max(float(a), float(b))] for a, b in intervals if abs(float(b) - float(a)) > tol),
        key=lambda seg: seg[0],
    )
    if not cleaned:
        return []
    merged = [cleaned[0]]
    for a, b in cleaned[1:]:
        if a <= merged[-1][1] + tol:
            if b > merged[-1][1]:
                merged[-1][1] = b
        else:
            merged.append([a, b])
    return merged


def _clip_intervals(intervals: list[list[float]], v0: float, v1: float, tol: float = 1e-6) -> list[list[float]]:
    lo, hi = min(float(v0), float(v1)), max(float(v0), float(v1))
    out: list[list[float]] = []
    for a, b in intervals:
        ca, cb = max(float(a), lo), min(float(b), hi)
        if cb - ca > tol:
            out.append([ca, cb])
    return _merge_intervals(out, tol=tol)


def _scanline_intervals_from_segments(
    segments_2d: list[tuple[float, float, float, float]],
    u_values: np.ndarray,
    *,
    v_clip: tuple[float, float] | None = None,
) -> list[dict[str, Any]]:
    """Compute exact 1D vertical solid intervals `[v0, v1]` at each `u` via even-odd segment crossings."""
    if not segments_2d:
        return [{"u": round(float(u), 4), "intervals": []} for u in u_values]

    seg_arr = np.asarray(segments_2d, dtype=float)
    u1 = seg_arr[:, 0]
    v1 = seg_arr[:, 1]
    u2 = seg_arr[:, 2]
    v2 = seg_arr[:, 3]
    du = u2 - u1
    non_vert = np.abs(du) > 1e-11
    u1 = u1[non_vert]
    v1 = v1[non_vert]
    u2 = u2[non_vert]
    v2 = v2[non_vert]
    du = du[non_vert]
    umin = np.minimum(u1, u2)
    umax = np.maximum(u1, u2)

    rows: list[dict[str, Any]] = []
    # Half-open interval rule with deterministic micro-jitter avoids exact vertex double-counting
    for u_raw in u_values:
        u_q = float(u_raw) + 1.37e-6
        mask = (umin <= u_q) & (u_q < umax)
        if not np.any(mask):
            rows.append({"u": round(float(u_raw), 4), "intervals": []})
            continue
        t = (u_q - u1[mask]) / du[mask]
        vs = np.sort(v1[mask] + t * (v2[mask] - v1[mask]))
        pairs: list[list[float]] = []
        n_hits = (len(vs) // 2) * 2
        for idx in range(0, n_hits, 2):
            a, b = float(vs[idx]), float(vs[idx + 1])
            if b - a > 1e-4:
                pairs.append([round(a, 4), round(b, 4)])
        merged = _merge_intervals(pairs, tol=1e-4)
        if v_clip is not None:
            merged = _clip_intervals(merged, v_clip[0], v_clip[1], tol=1e-4)
        rows.append({"u": round(float(u_raw), 4), "intervals": [[round(a, 4), round(b, 4)] for a, b in merged]})
    return rows


def analyze_section_intervals(
    scanlines: list[dict[str, Any]],
    *,
    slice_id: str = "section",
    continuity_zones: list[dict[str, Any]] | None = None,
    must_be_solid_zones: list[dict[str, Any]] | None = None,
    must_be_void_zones: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Audit 1D section scanline intervals for back-face rib voids, through-gaps, and cavity intrusions.

    Shared pure-Python diagnostic core: works identically on OpenCASCADE B-rep slices and
    SolidWorks ray-section samples (such as `rib_study/section_samples.json`).
    """
    findings: list[dict[str, Any]] = []
    zone_reports: list[dict[str, Any]] = []
    normalized: list[dict[str, Any]] = []
    for row in scanlines:
        if isinstance(row, dict):
            u_val = float(row["u"])
            ivs = _merge_intervals([[float(s[0]), float(s[1])] for s in (row.get("intervals") or [])], tol=1e-4)
        elif isinstance(row, (list, tuple)) and len(row) >= 4:
            # Compatibility with SolidWorks rib_study tuple format: [u, x, y, [[z0, z1], ...]]
            u_val = float(row[0])
            ivs = _merge_intervals([[float(s[0]), float(s[1])] for s in (row[3] or [])], tol=1e-4)
        else:
            continue
        normalized.append({"u": u_val, "intervals": ivs})

    # 1. Continuity zones: catch split intervals (RIB_BACK_VOID) and missing material (UNINTENDED_THROUGH_GAP)
    for idx, z in enumerate(continuity_zones or [], 1):
        zid = str(z.get("id") or f"continuity_{idx}")
        label = str(z.get("label") or zid)
        u0, u1 = sorted((float(z["u_range"][0]), float(z["u_range"][1])))
        v_rng = z.get("v_range")
        v_bounds = sorted((float(v_rng[0]), float(v_rng[1]))) if v_rng is not None else None
        max_gap_tol = float(z.get("max_allowed_gap_mm", 0.25))
        min_cov = float(z.get("min_solid_coverage_ratio", 0.95))

        in_zone = [r for r in normalized if u0 - 1e-6 <= r["u"] <= u1 + 1e-6]
        split_hits: list[dict[str, Any]] = []
        empty_us: list[float] = []
        solid_count = 0

        for r in in_zone:
            ivs = _clip_intervals(r["intervals"], v_bounds[0], v_bounds[1]) if v_bounds else r["intervals"]
            if not ivs:
                empty_us.append(r["u"])
                continue
            solid_count += 1
            if len(ivs) >= 2:
                for i in range(len(ivs) - 1):
                    gap = ivs[i + 1][0] - ivs[i][1]
                    if gap > max_gap_tol:
                        split_hits.append({
                            "u": round(r["u"], 4),
                            "gap_mm": round(gap, 4),
                            "gap_v_range": [round(ivs[i][1], 4), round(ivs[i + 1][0], 4)],
                            "front_interval": [round(ivs[i][0], 4), round(ivs[i][1], 4)],
                            "back_interval": [round(ivs[i + 1][0], 4), round(ivs[i + 1][1], 4)],
                        })

        cov_ratio = (solid_count / len(in_zone)) if in_zone else 0.0
        z_status = "PASS"
        if not in_zone:
            z_status = "FAIL"
            findings.append({
                "code": "EMPTY_AUDIT_ZONE",
                "severity": "critical",
                "slice_id": slice_id,
                "zone_id": zid,
                "label": label,
                "message": f"连续性检查区 {label} 在 u=[{u0:g}, {u1:g}] 内无采样截线。",
            })
        if split_hits:
            z_status = "FAIL"
            worst = max(split_hits, key=lambda h: h["gap_mm"])
            u_span = [round(min(h["u"] for h in split_hits), 4), round(max(h["u"] for h in split_hits), 4)]
            findings.append({
                "code": "RIB_BACK_VOID",
                "severity": "critical",
                "slice_id": slice_id,
                "zone_id": zid,
                "label": label,
                "split_scanlines": len(split_hits),
                "u_span": u_span,
                "max_gap_mm": worst["gap_mm"],
                "worst_u": worst["u"],
                "worst_gap_v_range": worst["gap_v_range"],
                "message": (
                    f"{label} 在 u=[{u_span[0]:g}, {u_span[1]:g}] mm 区间检出 {len(split_hits)} 条截线分裂为多段实体，"
                    f"最大筋背/内部悬空暗隙 {worst['gap_mm']:.3f} mm（位于 u={worst['u']:g}, "
                    f"v=[{worst['gap_v_range'][0]:g}, {worst['gap_v_range'][1]:g}] mm）。"
                ),
            })
        if in_zone and cov_ratio < min_cov:
            z_status = "FAIL"
            e_span = [round(min(empty_us), 4), round(max(empty_us), 4)] if empty_us else [u0, u1]
            findings.append({
                "code": "UNINTENDED_THROUGH_GAP",
                "severity": "critical",
                "slice_id": slice_id,
                "zone_id": zid,
                "label": label,
                "empty_scanlines": len(empty_us),
                "total_scanlines": len(in_zone),
                "solid_coverage_ratio": round(cov_ratio, 4),
                "u_span": e_span,
                "message": (
                    f"{label} 存在贯穿透空：{len(empty_us)}/{len(in_zone)} 条截线无材料"
                    f"（u=[{e_span[0]:g}, {e_span[1]:g}] mm，连续覆盖率 {cov_ratio:.1%} < {min_cov:.1%}）。"
                ),
            })

        zone_reports.append({
            "kind": "continuity",
            "id": zid,
            "label": label,
            "u_range": [u0, u1],
            "v_range": v_bounds,
            "status": z_status,
            "scanlines_checked": len(in_zone),
            "solid_coverage_ratio": round(cov_ratio, 4),
            "split_scanlines": len(split_hits),
            "max_gap_mm": round(max((h["gap_mm"] for h in split_hits), default=0.0), 4),
        })

    # 2. Must-be-solid zones
    for idx, z in enumerate(must_be_solid_zones or [], 1):
        zid = str(z.get("id") or f"solid_{idx}")
        label = str(z.get("label") or zid)
        u0, u1 = sorted((float(z["u_range"][0]), float(z["u_range"][1])))
        v0, v1 = sorted((float(z["v_range"][0]), float(z["v_range"][1])))
        target_len = max(v1 - v0, 1e-6)
        min_fill = float(z.get("min_fill_ratio", 0.90))

        in_zone = [r for r in normalized if u0 - 1e-6 <= r["u"] <= u1 + 1e-6]
        fills: list[tuple[float, float]] = []
        for r in in_zone:
            clipped = _clip_intervals(r["intervals"], v0, v1)
            filled = sum(b - a for a, b in clipped)
            fills.append((r["u"], filled / target_len))

        avg_fill = (sum(f for _, f in fills) / len(fills)) if fills else 0.0
        min_pair = min(fills, key=lambda p: p[1]) if fills else (u0, 0.0)
        z_status = "PASS"
        if not in_zone or min_pair[1] < min_fill:
            z_status = "FAIL"
            code = "UNINTENDED_THROUGH_GAP" if min_pair[1] <= 0.01 else "INSUFFICIENT_SOLID_DEPTH"
            findings.append({
                "code": code,
                "severity": "critical",
                "slice_id": slice_id,
                "zone_id": zid,
                "label": label,
                "u_range": [u0, u1],
                "v_range": [v0, v1],
                "worst_u": round(min_pair[0], 4),
                "min_fill_ratio": round(min_pair[1], 4),
                "avg_fill_ratio": round(avg_fill, 4),
                "message": (
                    f"必实心区 {label} 实心充填不足：最薄弱位于 u={min_pair[0]:g} mm，"
                    f"充填率 {min_pair[1]:.1%}（要求 >= {min_fill:.1%}，v=[{v0:g}, {v1:g}] mm）。"
                ),
            })
        zone_reports.append({
            "kind": "must_be_solid",
            "id": zid,
            "label": label,
            "u_range": [u0, u1],
            "v_range": [v0, v1],
            "status": z_status,
            "scanlines_checked": len(in_zone),
            "avg_fill_ratio": round(avg_fill, 4),
            "min_fill_ratio": round(min_pair[1], 4),
        })

    # 3. Must-be-void zones (e.g. internal pump cavity / discharge flow bore)
    for idx, z in enumerate(must_be_void_zones or [], 1):
        zid = str(z.get("id") or f"void_{idx}")
        label = str(z.get("label") or zid)
        u0, u1 = sorted((float(z["u_range"][0]), float(z["u_range"][1])))
        v0, v1 = sorted((float(z["v_range"][0]), float(z["v_range"][1])))
        tol = float(z.get("tolerance_mm", 0.05))
        lo_chk, hi_chk = v0 + tol, v1 - tol

        in_zone = [r for r in normalized if u0 - 1e-6 <= r["u"] <= u1 + 1e-6]
        intrusions: list[dict[str, Any]] = []
        if hi_chk > lo_chk:
            for r in in_zone:
                clipped = _clip_intervals(r["intervals"], lo_chk, hi_chk)
                if clipped:
                    intr_len = sum(b - a for a, b in clipped)
                    intrusions.append({
                        "u": round(r["u"], 4),
                        "intrusion_mm": round(intr_len, 4),
                        "intervals": [[round(a, 4), round(b, 4)] for a, b in clipped],
                    })

        z_status = "PASS"
        if intrusions:
            z_status = "FAIL"
            worst = max(intrusions, key=lambda item: item["intrusion_mm"])
            u_span = [round(min(i["u"] for i in intrusions), 4), round(max(i["u"] for i in intrusions), 4)]
            findings.append({
                "code": "CAVITY_INTRUSION",
                "severity": "critical",
                "slice_id": slice_id,
                "zone_id": zid,
                "label": label,
                "u_span": u_span,
                "intruding_scanlines": len(intrusions),
                "worst_u": worst["u"],
                "max_intrusion_mm": worst["intrusion_mm"],
                "message": (
                    f"必留空区（流道/内腔）{label} 检出实体侵入：{len(intrusions)} 条截线存在多余材料，"
                    f"最大侵入 {worst['intrusion_mm']:.3f} mm（位于 u={worst['u']:g} mm）。"
                ),
            })
        zone_reports.append({
            "kind": "must_be_void",
            "id": zid,
            "label": label,
            "u_range": [u0, u1],
            "v_range": [v0, v1],
            "status": z_status,
            "scanlines_checked": len(in_zone),
            "intruding_scanlines": len(intrusions),
            "max_intrusion_mm": round(max((i["intrusion_mm"] for i in intrusions), default=0.0), 4),
        })

    return {
        "status": "PASS" if not findings else "FAIL",
        "findings": findings,
        "zones": zone_reports,
    }


def build_rib_pair_slice_specs(rib_spec: dict[str, Any]) -> list[dict[str, Any]]:
    """Expand a concise `rib_spec` into paired longitudinal + transverse section definitions."""
    rid = str(rib_spec.get("id") or "rib")
    label = str(rib_spec.get("label") or rid)
    p0 = _vec3(rib_spec["start_point"], "rib_spec.start_point")
    p1 = _vec3(rib_spec["end_point"], "rib_spec.end_point")
    depth_vec = _vec3(rib_spec.get("depth_axis", [0.0, 0.0, 1.0]), "rib_spec.depth_axis")

    seg = p1 - p0
    rib_len = float(np.linalg.norm(seg))
    if rib_len < 1e-6:
        raise ValueError("rib_spec.start_point 与 end_point 不能重合")
    u_long = seg / rib_len
    v_depth = depth_vec - float(np.dot(depth_vec, u_long)) * u_long
    v_len = float(np.linalg.norm(v_depth))
    if v_len < 1e-9:
        raise ValueError("rib_spec.depth_axis 不能与筋长方向平行")
    v_depth = v_depth / v_len
    u_trans = np.cross(v_depth, u_long)
    u_trans = u_trans / (float(np.linalg.norm(u_trans)) or 1.0)

    depth_range = rib_spec.get("depth_range")
    v_range = [float(depth_range[0]), float(depth_range[1])] if depth_range is not None else None
    long_pad = float(rib_spec.get("longitudinal_pad_mm", 4.0))
    trans_half = float(rib_spec.get("transverse_half_span_mm", 20.0))
    trans_frac = float(rib_spec.get("transverse_fraction", 0.5))
    u_step = float(rib_spec.get("u_step_mm", 0.5))
    # Keep v aligned to world coordinate along depth_axis by default so depth_range (e.g. Z=[40,95])
    # matches drawing/model Z directly without subtracting p0·v_depth.
    if rib_spec.get("depth_origin_world", True):
        long_origin = p0 - float(np.dot(p0, v_depth)) * v_depth
    else:
        long_origin = p0
    trans_origin = long_origin + trans_frac * seg

    long_spec: dict[str, Any] = {
        "id": f"{rid}_longitudinal",
        "label": f"{label} · 纵剖（沿筋中面）",
        "u_label": "沿筋长度 s (mm)",
        "v_label": "厚度/深度方向 d (mm)",
        "origin": long_origin.tolist(),
        "u_axis": u_long.tolist(),
        "v_axis": v_depth.tolist(),
        "u_range": [-long_pad, rib_len + long_pad],
        "u_step_mm": u_step,
    }
    if v_range is not None:
        long_spec["v_range"] = v_range
    if rib_spec.get("check_rib_continuity", True):
        cont_zone: dict[str, Any] = {
            "id": f"{rid}_long_continuity",
            "label": f"{label} 筋体-母体实心连续性",
            "u_range": [0.0, rib_len],
            "max_allowed_gap_mm": float(rib_spec.get("max_allowed_gap_mm", 0.25)),
            "min_solid_coverage_ratio": float(rib_spec.get("min_solid_coverage_ratio", 0.95)),
        }
        if v_range is not None:
            cont_zone["v_range"] = v_range
        long_spec["continuity_zones"] = [cont_zone]
    if rib_spec.get("must_be_void_zones"):
        long_spec["must_be_void_zones"] = list(rib_spec["must_be_void_zones"])

    trans_spec: dict[str, Any] = {
        "id": f"{rid}_transverse",
        "label": f"{label} · 横剖（垂直筋中面 @ {trans_frac * 100:.0f}%）",
        "u_label": "垂直筋法向距离 n (mm)",
        "v_label": "厚度/深度方向 d (mm)",
        "origin": trans_origin.tolist(),
        "u_axis": u_trans.tolist(),
        "v_axis": v_depth.tolist(),
        "u_range": [-trans_half, trans_half],
        "u_step_mm": u_step,
    }
    if v_range is not None:
        trans_spec["v_range"] = v_range
    if rib_spec.get("transverse_continuity_half_width_mm") is not None:
        hw = abs(float(rib_spec["transverse_continuity_half_width_mm"]))
        tz: dict[str, Any] = {
            "id": f"{rid}_trans_continuity",
            "label": f"{label} 横剖中段连续性",
            "u_range": [-hw, hw],
            "max_allowed_gap_mm": float(rib_spec.get("max_allowed_gap_mm", 0.25)),
        }
        if v_range is not None:
            tz["v_range"] = v_range
        trans_spec["continuity_zones"] = [tz]

    return [long_spec, trans_spec]


def _render_sections_png(
    slice_results: list[dict[str, Any]],
    *,
    title: str,
    out_png: Path,
) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans", "Arial"]
    plt.rcParams["axes.unicode_minus"] = False

    n_panels = max(1, len(slice_results))
    fig, axes = plt.subplots(n_panels, 1, figsize=(11.0, 3.8 * n_panels + 0.9), squeeze=False)
    fig.patch.set_facecolor("#ffffff")
    fig.suptitle(title, fontsize=13.5, fontweight="bold", color="#0f172a", y=0.985)

    for idx, sr in enumerate(slice_results):
        ax = axes[idx][0]
        ax.set_facecolor("#f8fafc")
        scanlines = sr.get("scanlines") or []
        u_step = float(sr.get("u_step_mm", 0.5))
        u0, u1 = sr["u_range"]
        v0, v1 = sr["v_range"]

        # Draw solid material bands in crisp engineering teal
        for row in scanlines:
            u_val = float(row["u"])
            for a, b in row.get("intervals") or []:
                ax.add_patch(
                    Rectangle(
                        (u_val - u_step * 0.52, a),
                        u_step * 1.04,
                        b - a,
                        facecolor="#0f766e",
                        edgecolor="none",
                        alpha=0.92,
                    )
                )

        # Overlay exact B-rep boundary curves for razor-sharp outline
        for poly in sr.get("boundary_polylines") or []:
            if len(poly) >= 2:
                xs = [pt[0] for pt in poly]
                ys = [pt[1] for pt in poly]
                ax.plot(xs, ys, color="#064e3b", linewidth=0.9, alpha=0.85)

        # Overlay declared audit zones
        for z in sr.get("audit", {}).get("zones") or []:
            zu0, zu1 = z["u_range"]
            zv = z.get("v_range") or [v0, v1]
            zv0, zv1 = zv[0], zv[1]
            kind = z["kind"]
            if kind == "must_be_void":
                edge, fill = "#2563eb", "#dbeafe"
            elif kind == "must_be_solid":
                edge, fill = "#16a34a", "#dcfce7"
            else:
                edge, fill = "#d97706", "none"
            ax.add_patch(
                Rectangle(
                    (zu0, zv0),
                    zu1 - zu0,
                    zv1 - zv0,
                    facecolor=fill,
                    edgecolor=edge,
                    linestyle="--",
                    linewidth=1.2,
                    alpha=0.22 if fill != "none" else 0.9,
                )
            )

        # Highlight every detected finding in high-contrast crimson
        for f in sr.get("audit", {}).get("findings") or []:
            code = f.get("code", "")
            if code == "RIB_BACK_VOID" and "worst_u" in f and "worst_gap_v_range" in f:
                gu0, gu1 = f["u_span"]
                gv0, gv1 = f["worst_gap_v_range"]
                ax.add_patch(
                    Rectangle(
                        (gu0, gv0),
                        max(gu1 - gu0, u_step),
                        max(gv1 - gv0, 0.3),
                        facecolor="#ef4444",
                        edgecolor="#b91c1c",
                        linewidth=1.4,
                        alpha=0.38,
                    )
                )
                ax.annotate(
                    f"RIB_BACK_VOID ({f['max_gap_mm']:.2f} mm)",
                    xy=(f["worst_u"], 0.5 * (gv0 + gv1)),
                    xytext=(0, 18),
                    textcoords="offset points",
                    ha="center",
                    fontsize=8.5,
                    fontweight="bold",
                    color="#991b1b",
                    bbox=dict(boxstyle="round,pad=0.2", fc="#fee2e2", ec="#dc2626", lw=0.8),
                    arrowprops=dict(arrowstyle="->", color="#dc2626", lw=1.0),
                )
            elif code in ("UNINTENDED_THROUGH_GAP", "INSUFFICIENT_SOLID_DEPTH"):
                gu0, gu1 = f.get("u_span") or f.get("u_range") or [u0, u1]
                gv0, gv1 = f.get("v_range") or [v0, v1]
                ax.add_patch(
                    Rectangle(
                        (gu0, gv0),
                        max(gu1 - gu0, u_step),
                        max(gv1 - gv0, 0.5),
                        facecolor="#ef4444",
                        edgecolor="#b91c1c",
                        linewidth=1.4,
                        alpha=0.28,
                    )
                )
            elif code == "CAVITY_INTRUSION" and "worst_u" in f:
                ax.axvline(f["worst_u"], color="#dc2626", linestyle=":", linewidth=1.4)

        status_tag = "PASS" if sr["audit"]["status"] == "PASS" else "FAIL"
        ax.set_title(
            f"{sr['label']}  |  面积 {sr['section_area_mm2']:.2f} mm²  |  [{status_tag}]",
            fontsize=10.5,
            fontweight="bold",
            color="#065f46" if status_tag == "PASS" else "#991b1b",
            loc="left",
        )
        ax.set_xlabel(sr.get("u_label") or "U (mm)", fontsize=9.5)
        ax.set_ylabel(sr.get("v_label") or "V (mm)", fontsize=9.5)
        ax.set_xlim(u0, u1)
        ax.set_ylim(v0, v1)
        ax.grid(True, linestyle=":", color="#cbd5e1", linewidth=0.7)

    fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.955))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=150)
    plt.close(fig)


def slice_step_sections(
    step_path: str | Path,
    *,
    slices: list[dict[str, Any]] | None = None,
    rib_spec: dict[str, Any] | None = None,
    out_dir: str | Path | None = None,
    render_png: bool = True,
    project_root: str | Path | None = None,
    allowed_out_roots: list[Path] | None = None,
) -> dict[str, Any]:
    """Slice a `.STEP` solid on arbitrary 3D planes (and/or a paired rib spec) with continuity auditing."""
    import gmsh

    root = Path(project_root or PROJECT_ROOT).resolve()
    sp = Path(step_path).resolve()
    if not sp.is_file() or sp.suffix.lower() not in (".step", ".stp"):
        raise ValueError(f"输入必须为存在的 .step/.stp 文件：{step_path}")

    all_specs: list[dict[str, Any]] = []
    if rib_spec is not None:
        all_specs.extend(build_rib_pair_slice_specs(rib_spec))
    if slices:
        all_specs.extend(slices)
    if not all_specs:
        raise ValueError("请至少提供 slices 切片定义或 rib_spec 筋板双剖定义。")
    if len(all_specs) > 12:
        raise ValueError("单次最多支持 12 个剖切平面。")

    out_root = app_paths.get_output_root(root, create=True).resolve()
    slice_run_id = f"SLICE_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{uuid4().hex[:6]}"
    if out_dir is not None:
        target_dir = Path(out_dir).resolve()
        roots_ok = [out_root, (root / "output").resolve(), *(p.resolve() for p in (allowed_out_roots or []))]
        if not any(target_dir == base or target_dir.is_relative_to(base) for base in roots_ok):
            raise PermissionError(f"输出目录越界：{out_dir}")
    else:
        target_dir = (out_root / "occ_sections" / slice_run_id).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    step_sha = _sha256_file(sp)
    slice_results: list[dict[str, Any]] = []
    all_findings: list[dict[str, Any]] = []

    with occ_builder._OCC_BUILD_LOCK:
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add("aimr_section_slicer")
            occ = gmsh.model.occ
            occ.importShapes(str(sp))
            occ.synchronize()
            vols = [e for e in gmsh.model.getEntities(3)]
            if not vols:
                raise ValueError(f"STEP 文件不含 3D 实体：{sp.name}")

            bb = gmsh.model.getBoundingBox(-1, -1)
            corners = np.array([
                [x, y, z]
                for x in (bb[0], bb[3])
                for y in (bb[1], bb[4])
                for z in (bb[2], bb[5])
            ], dtype=float)

            for idx, spec in enumerate(all_specs, 1):
                sid = str(spec.get("id") or f"slice_{idx}")
                label = str(spec.get("label") or sid)
                origin, u_ax, v_ax, n_ax = _normalize_frame(
                    spec.get("origin", [0.0, 0.0, 0.0]),
                    spec.get("u_axis", [1.0, 0.0, 0.0]),
                    spec.get("v_axis", [0.0, 0.0, 1.0]),
                )
                rel_corners = corners - origin
                proj_u = rel_corners @ u_ax
                proj_v = rel_corners @ v_ax

                if spec.get("u_range") is not None:
                    u0, u1 = sorted((float(spec["u_range"][0]), float(spec["u_range"][1])))
                else:
                    u0, u1 = float(proj_u.min()) - 2.0, float(proj_u.max()) + 2.0
                if spec.get("v_range") is not None:
                    v0, v1 = sorted((float(spec["v_range"][0]), float(spec["v_range"][1])))
                else:
                    v0, v1 = float(proj_v.min()) - 2.0, float(proj_v.max()) + 2.0
                if u1 - u0 < 1e-4 or v1 - v0 < 1e-4:
                    raise ValueError(f"切片 {sid} 的 u_range/v_range 跨度必须大于 0")

                u_step = float(spec.get("u_step_mm", 0.5))
                if not 0.1 <= u_step <= 10.0:
                    raise ValueError(f"切片 {sid} 的 u_step_mm 须在 [0.1, 10.0] 之间")
                n_steps = max(2, min(int(math.ceil((u1 - u0) / u_step)) + 1, 2001))
                u_values = np.linspace(u0, u1, n_steps)

                # Build oversized planar rectangle sheet covering both requested window & full solid projection
                su0 = min(u0, float(proj_u.min())) - 5.0
                su1 = max(u1, float(proj_u.max())) + 5.0
                sv0 = min(v0, float(proj_v.min())) - 5.0
                sv1 = max(v1, float(proj_v.max())) + 5.0
                sheet_pts = [
                    origin + su0 * u_ax + sv0 * v_ax,
                    origin + su1 * u_ax + sv0 * v_ax,
                    origin + su1 * u_ax + sv1 * v_ax,
                    origin + su0 * u_ax + sv1 * v_ax,
                ]
                pt_tags = [occ.addPoint(float(p[0]), float(p[1]), float(p[2])) for p in sheet_pts]
                ln_tags = [occ.addLine(pt_tags[k], pt_tags[(k + 1) % 4]) for k in range(4)]
                cl_tag = occ.addCurveLoop(ln_tags)
                sf_tag = occ.addPlaneSurface([cl_tag])

                # Intersect plane sheet with solid(s) while preserving original 3D solids for subsequent slices.
                # For multi-body assemblies (len(vols) > 1), slice each solid individually against a fresh sheet
                # copy so contacting/thread-overlapping bodies (e.g. spindle inside threaded cover) are never
                # silently dropped by OpenCASCADE's single-call multi-tool Boolean compound.
                sec_faces: list[tuple[int, int]] = []
                if len(vols) <= 1:
                    out_ents, _ = occ.intersect([(2, sf_tag)], vols, removeObject=True, removeTool=False)
                    occ.synchronize()
                    sec_faces = [e for e in out_ents if e[0] == 2]
                else:
                    for vol_ent in vols:
                        sheet_copy = [e for e in occ.copy([(2, sf_tag)]) if e[0] == 2]
                        if not sheet_copy:
                            continue
                        try:
                            out_v, _ = occ.intersect(sheet_copy, [vol_ent], removeObject=True, removeTool=False)
                            sec_faces.extend(e for e in out_v if e[0] == 2)
                        except Exception:
                            try:
                                occ.remove(sheet_copy, recursive=True)
                            except Exception:
                                pass
                    try:
                        occ.remove([(2, sf_tag)], recursive=True)
                    except Exception:
                        pass
                    occ.synchronize()

                section_area = 0.0
                polylines_2d: list[list[list[float]]] = []
                per_face_segments: list[list[tuple[float, float, float, float]]] = []
                if sec_faces:
                    edge_cache: dict[int, tuple[list[list[float]], list[tuple[float, float, float, float]]]] = {}
                    seen_plot_edges: set[int] = set()
                    for _, ftag in sec_faces:
                        try:
                            section_area += float(occ.getMass(2, ftag))
                        except Exception:
                            pass
                        face_raw_edges = gmsh.model.getBoundary([(2, ftag)], combined=False, oriented=False, recursive=False)
                        face_segs: list[tuple[float, float, float, float]] = []
                        seen_face_edges: set[int] = set()
                        for dim_e, etag in face_raw_edges:
                            if dim_e != 1:
                                continue
                            et = abs(etag)
                            if et in seen_face_edges:
                                continue
                            seen_face_edges.add(et)
                            cached = edge_cache.get(et)
                            if cached is None:
                                try:
                                    ctype = gmsh.model.getType(1, et)
                                    t0, t1 = gmsh.model.getParametrizationBounds(1, et)
                                    t_lo, t_hi = float(t0[0]), float(t1[0])
                                    n_pts = 2 if ctype == "Line" else 32
                                    ts = np.linspace(t_lo, t_hi, n_pts).tolist()
                                    coords = gmsh.model.getValue(1, et, ts)
                                    pts3 = np.asarray(coords, dtype=float).reshape(-1, 3)
                                    rel = pts3 - origin
                                    us = rel @ u_ax
                                    vs = rel @ v_ax
                                    poly = [[round(float(us[k]), 4), round(float(vs[k]), 4)] for k in range(len(us))]
                                    segs = [
                                        (float(us[k]), float(vs[k]), float(us[k + 1]), float(vs[k + 1]))
                                        for k in range(len(us) - 1)
                                    ]
                                    cached = (poly, segs)
                                    edge_cache[et] = cached
                                except Exception:
                                    continue
                            poly, segs = cached
                            if et not in seen_plot_edges:
                                seen_plot_edges.add(et)
                                polylines_2d.append(poly)
                            face_segs.extend(segs)
                        if face_segs:
                            per_face_segments.append(face_segs)
                    # Remove temporary 2D section entities so next slice operates on clean 3D solids
                    try:
                        occ.remove(sec_faces, recursive=True)
                        occ.synchronize()
                    except Exception:
                        pass

                # Compute scanline intervals PER FACE and take their geometric interval union so
                # shared/coincident seam edges between touching multi-body solids NEVER invert even-odd parity!
                if per_face_segments:
                    acc_intervals: list[list[list[float]]] = [[] for _ in range(len(u_values))]
                    for fsegs in per_face_segments:
                        f_rows = _scanline_intervals_from_segments(fsegs, u_values, v_clip=(v0, v1))
                        for r_i, row in enumerate(f_rows):
                            if row["intervals"]:
                                acc_intervals[r_i].extend(row["intervals"])
                    scanlines = [
                        {
                            "u": round(float(u_values[r_i]), 4),
                            "intervals": [
                                [round(a, 4), round(b, 4)]
                                for a, b in _merge_intervals(acc_intervals[r_i], tol=1e-4)
                            ],
                        }
                        for r_i in range(len(u_values))
                    ]
                else:
                    scanlines = [{"u": round(float(u), 4), "intervals": []} for u in u_values]
                audit = analyze_section_intervals(
                    scanlines,
                    slice_id=sid,
                    continuity_zones=spec.get("continuity_zones"),
                    must_be_solid_zones=spec.get("must_be_solid_zones"),
                    must_be_void_zones=spec.get("must_be_void_zones"),
                )
                all_findings.extend(audit["findings"])

                non_empty = [r for r in scanlines if r["intervals"]]
                slice_results.append({
                    "id": sid,
                    "label": label,
                    "u_label": str(spec.get("u_label") or "U (mm)"),
                    "v_label": str(spec.get("v_label") or "V (mm)"),
                    "origin": [round(float(x), 4) for x in origin],
                    "u_axis": [round(float(x), 6) for x in u_ax],
                    "v_axis": [round(float(x), 6) for x in v_ax],
                    "normal": [round(float(x), 6) for x in n_ax],
                    "u_range": [round(u0, 4), round(u1, 4)],
                    "v_range": [round(v0, 4), round(v1, 4)],
                    "u_step_mm": round(u_step, 4),
                    "section_face_count": len(sec_faces),
                    "section_area_mm2": round(section_area, 4),
                    "scanline_count": len(scanlines),
                    "solid_scanline_count": len(non_empty),
                    "audit": audit,
                    "scanlines": scanlines,
                    "boundary_polylines": polylines_2d,
                })
        finally:
            gmsh.finalize()

    stem = _SAFE_RE.sub("_", sp.stem).strip("._") or "Part"
    png_path: Path | None = None
    if render_png:
        png_path = target_dir / f"{stem}_sections.png"
        _render_sections_png(
            slice_results,
            title=f"{sp.name} · B-rep 剖面切片与连续性验收",
            out_png=png_path,
        )

    json_path = target_dir / f"{stem}_sections.json"
    full_payload = {
        "schema": "aimr.section_slice_audit.v1",
        "generated_at": _utc_now(),
        "sw_solver_calls": 0,
        "step_path": str(sp),
        "step_sha256": step_sha,
        "status": "PASS" if not all_findings else "FAIL",
        "slice_count": len(slice_results),
        "finding_count": len(all_findings),
        "findings": all_findings,
        "image_path": str(png_path) if png_path else None,
        "json_path": str(json_path),
        "slices": slice_results,
    }
    json_path.write_text(json.dumps(full_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    # Compact summary returned over MCP (heavy raw scanlines/polylines persisted in json_path)
    compact_slices = [
        {k: v for k, v in sr.items() if k not in ("scanlines", "boundary_polylines")}
        for sr in slice_results
    ]
    return {
        "schema": full_payload["schema"],
        "generated_at": full_payload["generated_at"],
        "sw_solver_calls": 0,
        "step_path": str(sp),
        "step_sha256": step_sha,
        "status": full_payload["status"],
        "slice_count": len(compact_slices),
        "finding_count": len(all_findings),
        "findings": all_findings,
        "image_path": str(png_path) if png_path else None,
        "json_path": str(json_path),
        "slices": compact_slices,
    }
