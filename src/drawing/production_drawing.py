# -*- coding: utf-8 -*-
"""Dual-Engine Shop-Floor Production Drawing & GD&T Generator (v3.9.0).

Provides two authoritative, industrial-grade engineering drawing generators:
  1. Engine A — Zero-COM GB/T A3 Vector PDF Generator (`render_production_drawing_pdf`):
     - Extracts true 3D B-rep wireframe edges from any `.STEP` solid in RAM via Gmsh
       OpenCASCADE (zero COM, zero scratch files), or falls back to parametric extents.
     - Renders an authentic GB/T 14689 A3 (420x297 mm) 1st-angle 3-view vector PDF with
       GB/T 10609.1 title block, staggered dimensions, GB/T 1800.2 bilateral fits, 3-2-1
       datum indicators, ISO 1101 boxed GD&T feature control frames, Ra roughness ladder,
       5:1 GB/T 6403.5 undercut detail or 1:1 DXF flat-pattern inset, and shop-floor tech notes.
  2. Engine B — Native SolidWorks 2024 Linked Drawing Generator (`generate_sw_production_drawing`):
     - Creates a true model-linked `.SLDDRW` + Unicode-safe native `.PDF` + `.PNG` in
       SolidWorks 2024, applying real associative diameter dimensions with native bilateral
       GB/T 1800.2 tolerances via `dimension_tolerance.set_bilateral()` plus GD&T & tech notes.
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import shutil
import threading
from typing import Any
from uuid import uuid4

try:
    from core import app_paths, occ_wall_geometry
    from drawing import dxf_drawing, gdt_engine
except ImportError:
    from src.core import app_paths, occ_wall_geometry
    from src.drawing import dxf_drawing, gdt_engine

PROJECT_ROOT = Path(__file__).resolve().parents[2]
_OCC_DRAW_LOCK = threading.Lock()
_SAFE_RE = re.compile(r"[^A-Za-z0-9_\u4e00-\u9fff.-]+")
_DRW_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_slug(text: str, default: str = "AIMR_Drawing") -> str:
    s = _SAFE_RE.sub("_", str(text or "").strip()).strip("._")
    return (s or default)[:64]


def _sha256_file(path: Path) -> str:
    h = sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


# ===========================================================================
# 1. OpenCASCADE In-Memory STEP Edge Extractor (Zero-COM, Zero Scratch Files)
# ===========================================================================
def extract_step_wireframe(step_path: str | Path, *, samples_per_edge: int = 18) -> dict[str, Any]:
    """Read exact 3D B-rep bounding box and sampled 3D curve polylines from a STEP file in RAM."""
    import gmsh  # type: ignore

    p = Path(step_path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"STEP 文件不存在：{p}")

    polylines: list[list[tuple[float, float, float]]] = []
    with _OCC_DRAW_LOCK:
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add("aimr_drw_proj")
            gmsh.model.occ.importShapes(str(p))
            gmsh.model.occ.synchronize()
            vols_proj = [(3, t) for _d, t in gmsh.model.getEntities(3)]
            if vols_proj:
                xmin, ymin, zmin, xmax, ymax, zmax = occ_wall_geometry.tight_face_union_bounds(gmsh.model, vols_proj)
            else:
                xmin, ymin, zmin, xmax, ymax, zmax = gmsh.model.getBoundingBox(-1, -1)
            curves = gmsh.model.getEntities(1)
            for _dim, tag in curves:
                try:
                    t_min, t_max = gmsh.model.getParametrizationBounds(1, tag)
                    t0, t1 = float(t_min[0]), float(t_max[0])
                    if not (math.isfinite(t0) and math.isfinite(t1)) or abs(t1 - t0) < 1e-12:
                        continue
                    ctype = gmsh.model.getType(1, tag).lower()
                    n_pts = 2 if "line" in ctype else max(8, int(samples_per_edge))
                    pts: list[tuple[float, float, float]] = []
                    for k in range(n_pts):
                        tk = t0 + (t1 - t0) * (k / (n_pts - 1))
                        xyz = gmsh.model.getValue(1, tag, [tk])
                        pts.append((float(xyz[0]), float(xyz[1]), float(xyz[2])))
                    if len(pts) >= 2:
                        polylines.append(pts)
                except Exception:
                    continue
        finally:
            gmsh.finalize()

    bbox_mm = [round(xmax - xmin, 3), round(ymax - ymin, 3), round(zmax - zmin, 3)]
    return {
        "bounds_mm": [xmin, ymin, zmin, xmax, ymax, zmax],
        "bbox_mm": bbox_mm,
        "edge_count": len(polylines),
        "polylines": polylines,
    }


def _compute_clipped_45_hatch(
    face_seg_groups: list[list[tuple[float, float, float, float]]],
    spacing_mm: float = 3.0,
) -> list[tuple[float, float, float, float]]:
    """Compute exact 45-degree GB/T 17453 section hatch segments clipped strictly inside solid faces.

    Uses rotated (p=(u+v)/sqrt2, q=(v-u)/sqrt2) half-open scanline intersections per cut face so
    hatching NEVER bleeds into holes, counterbores, blind cavities, or hollow bores.
    """
    inv_s2 = 1.0 / math.sqrt(2.0)
    sp = max(0.8, float(spacing_mm))
    hatches: list[tuple[float, float, float, float]] = []

    for segs in face_seg_groups:
        if len(segs) < 3:
            continue
        rot_segs: list[tuple[float, float, float, float]] = []
        q_min = float("inf")
        q_max = float("-inf")
        for u1, v1, u2, v2 in segs:
            p1, q1 = (u1 + v1) * inv_s2, (v1 - u1) * inv_s2
            p2, q2 = (u2 + v2) * inv_s2, (v2 - u2) * inv_s2
            rot_segs.append((p1, q1, p2, q2))
            q_min = min(q_min, q1, q2)
            q_max = max(q_max, q1, q2)
        if not (math.isfinite(q_min) and math.isfinite(q_max)) or (q_max - q_min) < 1e-4:
            continue
        # Start on a global aligned grid so adjacent faces share continuous 45-deg hatch lines
        k0 = math.floor(q_min / sp) + 1
        k1 = math.ceil(q_max / sp) - 1
        # Cap total scanlines per face to avoid runaway density on huge parts
        max_lines = 140
        if (k1 - k0 + 1) > max_lines:
            sp_eff = (q_max - q_min) / max_lines
            k0 = math.floor(q_min / sp_eff) + 1
            k1 = math.ceil(q_max / sp_eff) - 1
        else:
            sp_eff = sp
        for k in range(k0, k1 + 1):
            q0 = k * sp_eff
            hits: list[float] = []
            for p1, q1, p2, q2 in rot_segs:
                if (q1 <= q0 < q2) or (q2 <= q0 < q1):
                    dq = q2 - q1
                    if abs(dq) > 1e-12:
                        t = (q0 - q1) / dq
                        hits.append(p1 + t * (p2 - p1))
            if len(hits) < 2:
                continue
            hits.sort()
            for idx in range(0, len(hits) - 1, 2):
                pa, pb = hits[idx], hits[idx + 1]
                if pb - pa < 0.15:
                    continue
                ua, va = (pa - q0) * inv_s2, (pa + q0) * inv_s2
                ub, vb = (pb - q0) * inv_s2, (pb + q0) * inv_s2
                hatches.append((round(ua, 4), round(va, 4), round(ub, 4), round(vb, 4)))
    return hatches


def extract_step_section_a_a(
    step_path: str | Path,
    *,
    section_plane: str = "auto",
    offset_mm: float | None = None,
    step_measurement: dict[str, Any] | None = None,
    samples_per_edge: int = 18,
) -> dict[str, Any]:
    """Slice a real 3D .STEP solid in OpenCASCADE RAM to obtain exact A-A cross-section & 45-deg hatching."""
    import gmsh  # type: ignore

    p = Path(step_path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"STEP 文件不存在：{p}")

    # Pick the most informative cutting plane passing through internal features
    plane_req = str(section_plane or "auto").strip().lower()
    holes = list((step_measurement or {}).get("holes") or [])
    pockets = list((step_measurement or {}).get("pockets") or [])
    if plane_req not in ("xz", "yz"):
        z_holes = [h for h in holes if h.get("axis") == "z"]
        x_holes = [h for h in holes if h.get("axis") == "x"]
        if z_holes or pockets or not x_holes:
            plane_req = "xz"  # Cut by Y = y_cut -> Front section A-A in (X, Z)
        else:
            plane_req = "yz"  # Cut by X = x_cut -> Side section A-A in (Y, Z)

    contours: list[list[tuple[float, float]]] = []
    face_seg_groups: list[list[tuple[float, float, float, float]]] = []
    total_area_mm2 = 0.0
    face_count = 0
    cut_coord = 0.0
    bounds_3d = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]

    with _OCC_DRAW_LOCK:
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add("aimr_drw_sec")
            occ = gmsh.model.occ
            occ.importShapes(str(p))
            occ.synchronize()
            vols = [(3, tag) for _d, tag in gmsh.model.getEntities(3)]
            if not vols:
                return {"enabled": False, "reason": "STEP 中未检测到 3D 实体"}
            xmin, ymin, zmin, xmax, ymax, zmax = occ_wall_geometry.tight_face_union_bounds(gmsh.model, vols)
            bounds_3d = [xmin, ymin, zmin, xmax, ymax, zmax]
            dx, dy, dz = max(xmax - xmin, 1.0), max(ymax - ymin, 1.0), max(zmax - zmin, 1.0)
            pad = max(10.0, 0.25 * math.hypot(dx, dy, dz))

            # Snap cutting coordinate to the dominant internal feature center row (or midpoint)
            if offset_mm is not None and math.isfinite(float(offset_mm)):
                cut_coord = float(offset_mm)
            elif plane_req == "xz":
                cand_ys: list[float] = []
                for h in holes:
                    if h.get("axis") == "z" and isinstance(h.get("center_2d_mm"), list) and len(h["center_2d_mm"]) >= 2:
                        cand_ys.append(float(h["center_2d_mm"][1]))
                for pk in pockets:
                    if pk.get("axis") == "z" and isinstance(pk.get("bounds_2d_mm"), list) and len(pk["bounds_2d_mm"]) == 4:
                        cand_ys.append(0.5 * (float(pk["bounds_2d_mm"][1]) + float(pk["bounds_2d_mm"][3])))
                if cand_ys:
                    # Cluster within 0.5 mm and pick most-populated feature row closest to Y-center
                    ymid = 0.5 * (ymin + ymax)
                    clusters: list[list[float]] = []
                    for yv in sorted(cand_ys):
                        if not clusters or abs(yv - clusters[-1][-1]) > 0.5:
                            clusters.append([yv])
                        else:
                            clusters[-1].append(yv)
                    best_c = max(clusters, key=lambda c: (len(c), -abs(sum(c) / len(c) - ymid)))
                    cut_coord = sum(best_c) / len(best_c)
                else:
                    cut_coord = 0.5 * (ymin + ymax)
                # Keep strictly inside solid bounds
                cut_coord = max(ymin + 0.05 * dy, min(ymax - 0.05 * dy, cut_coord))
            else:
                cand_xs: list[float] = []
                for h in holes:
                    if h.get("axis") == "y" and isinstance(h.get("center_2d_mm"), list) and len(h["center_2d_mm"]) >= 1:
                        cand_xs.append(float(h["center_2d_mm"][0]))
                    elif h.get("axis") == "z" and isinstance(h.get("center_2d_mm"), list) and len(h["center_2d_mm"]) >= 1:
                        cand_xs.append(float(h["center_2d_mm"][0]))
                if cand_xs:
                    xmid = 0.5 * (xmin + xmax)
                    clusters_x: list[list[float]] = []
                    for xv in sorted(cand_xs):
                        if not clusters_x or abs(xv - clusters_x[-1][-1]) > 0.5:
                            clusters_x.append([xv])
                        else:
                            clusters_x[-1].append(xv)
                    best_cx = max(clusters_x, key=lambda c: (len(c), -abs(sum(c) / len(c) - xmid)))
                    cut_coord = sum(best_cx) / len(best_cx)
                else:
                    cut_coord = 0.5 * (xmin + xmax)
                cut_coord = max(xmin + 0.05 * dx, min(xmax - 0.05 * dx, cut_coord))

            # Build cutting rectangle face & intersect with 3D solid
            if plane_req == "xz":
                rect = occ.addRectangle(xmin - pad, zmin - pad, 0.0, dx + 2 * pad, dz + 2 * pad)
                occ.rotate([(2, rect)], 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, math.pi / 2.0)
                occ.translate([(2, rect)], 0.0, cut_coord, 0.0)
            else:
                rect = occ.addRectangle(ymin - pad, zmin - pad, 0.0, dy + 2 * pad, dz + 2 * pad)
                occ.rotate([(2, rect)], 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, math.pi / 2.0)
                occ.rotate([(2, rect)], 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, math.pi / 2.0)
                occ.translate([(2, rect)], cut_coord, 0.0, 0.0)

            sec_out, _ = occ.intersect([(2, rect)], vols, removeObject=True, removeTool=False)
            occ.synchronize()
            sec_faces = [(2, tag) for dim, tag in sec_out if dim == 2]
            face_count = len(sec_faces)

            for _d, ftag in sec_faces:
                try:
                    total_area_mm2 += float(occ.getMass(2, ftag))
                except Exception:
                    pass
                bnd_curves = gmsh.model.getBoundary([(2, ftag)], combined=False, oriented=False)
                f_segs: list[tuple[float, float, float, float]] = []
                for cdim, ctag in bnd_curves:
                    if cdim != 1:
                        continue
                    try:
                        t_min, t_max = gmsh.model.getParametrizationBounds(1, abs(ctag))
                        t0, t1 = float(t_min[0]), float(t_max[0])
                        if not (math.isfinite(t0) and math.isfinite(t1)) or abs(t1 - t0) < 1e-12:
                            continue
                        ctype = gmsh.model.getType(1, abs(ctag)).lower()
                        n_pts = 2 if "line" in ctype else max(10, int(samples_per_edge))
                        pts_2d: list[tuple[float, float]] = []
                        for k in range(n_pts):
                            tk = t0 + (t1 - t0) * (k / (n_pts - 1))
                            xyz = gmsh.model.getValue(1, abs(ctag), [tk])
                            if plane_req == "xz":
                                pts_2d.append((float(xyz[0]), float(xyz[2])))
                            else:
                                pts_2d.append((float(xyz[1]), float(xyz[2])))
                        if len(pts_2d) >= 2:
                            contours.append(pts_2d)
                            for a, b in zip(pts_2d, pts_2d[1:]):
                                f_segs.append((a[0], a[1], b[0], b[1]))
                    except Exception:
                        continue
                if f_segs:
                    face_seg_groups.append(f_segs)
        finally:
            gmsh.finalize()

    if face_count == 0 or not contours:
        return {"enabled": False, "reason": "剖切平面未与实体相交"}

    if plane_req == "xz":
        u_lo, v_lo, u_hi, v_hi = bounds_3d[0], bounds_3d[2], bounds_3d[3], bounds_3d[5]
        cut_axis, u_ax, v_ax = "y", "x", "z"
        plane_label = f"A-A (Y={cut_coord:.1f} mm)"
    else:
        u_lo, v_lo, u_hi, v_hi = bounds_3d[1], bounds_3d[2], bounds_3d[4], bounds_3d[5]
        cut_axis, u_ax, v_ax = "x", "y", "z"
        plane_label = f"A-A (X={cut_coord:.1f} mm)"

    sec_span = max(u_hi - u_lo, v_hi - v_lo, 1.0)
    hatch_spacing = max(1.8, min(8.0, sec_span / 26.0))
    hatches = _compute_clipped_45_hatch(face_seg_groups, spacing_mm=hatch_spacing)

    return {
        "enabled": True,
        "plane": plane_req,
        "cut_axis": cut_axis,
        "cut_coord_mm": round(cut_coord, 3),
        "plane_label": plane_label,
        "u_axis": u_ax,
        "v_axis": v_ax,
        "bounds_2d_mm": [round(u_lo, 3), round(v_lo, 3), round(u_hi, 3), round(v_hi, 3)],
        "section_area_mm2": round(total_area_mm2, 3),
        "face_count": face_count,
        "contour_count": len(contours),
        "hatch_count": len(hatches),
        "contours": contours,
        "hatch_segments": hatches,
    }


def _parse_dxf_segments_mm(dxf_path: Path) -> list[tuple[float, float, float, float]]:
    """Extract 2D LINE segments (x1, y1, x2, y2) from an ASCII sheet-metal flat DXF."""
    if not dxf_path.is_file():
        return []
    lines = dxf_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    in_entities = False
    segs: list[tuple[float, float, float, float]] = []
    cur: dict[str, float] = {}
    cur_ent = ""
    i = 0
    while i + 1 < len(lines):
        code = lines[i].strip()
        val = lines[i + 1].strip()
        i += 2
        if code == "2" and val == "ENTITIES":
            in_entities = True
            continue
        if in_entities and code == "0" and val == "ENDSEC":
            break
        if not in_entities:
            continue
        if code == "0":
            if cur_ent == "LINE" and all(k in cur for k in ("10", "20", "11", "21")):
                segs.append((cur["10"], cur["20"], cur["11"], cur["21"]))
            cur_ent = val
            cur = {}
            continue
        if cur_ent == "LINE" and code in ("10", "20", "11", "21"):
            try:
                cur[code] = float(val)
            except ValueError:
                pass
    if cur_ent == "LINE" and all(k in cur for k in ("10", "20", "11", "21")):
        segs.append((cur["10"], cur["20"], cur["11"], cur["21"]))
    return segs


# ===========================================================================
# 2. Engine A — Zero-COM GB/T A3 Production Vector PDF Drawing Renderer
# ===========================================================================
def _configure_cjk_matplotlib():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["font.sans-serif"] = [
        "Microsoft YaHei", "SimHei", "SimSun", "DejaVu Sans", "Arial Unicode MS",
    ]
    plt.rcParams["axes.unicode_minus"] = False
    return plt


def _draw_dim_h(ax, x1: float, x2: float, y_ref: float, y_dim: float, text: str, color: str = "#111827"):
    """Draw a crisp horizontal engineering dimension line with extension lines & arrowheads."""
    sgn = 1.0 if y_dim >= y_ref else -1.0
    ax.plot([x1, x1], [y_ref + sgn * 0.8, y_dim + sgn * 1.8], color=color, lw=0.55)
    ax.plot([x2, x2], [y_ref + sgn * 0.8, y_dim + sgn * 1.8], color=color, lw=0.55)
    ax.annotate(
        "", xy=(x2, y_dim), xytext=(x1, y_dim),
        arrowprops=dict(arrowstyle="<|-|>", lw=0.65, color=color, mutation_scale=7.5),
    )
    ax.text((x1 + x2) * 0.5, y_dim + 1.4, text, ha="center", va="bottom", fontsize=7.0, color=color)


def _draw_dim_v(ax, x_ref: float, x_dim: float, y1: float, y2: float, text: str, color: str = "#111827"):
    """Draw a crisp vertical engineering dimension line with extension lines & arrowheads."""
    sgn = 1.0 if x_dim >= x_ref else -1.0
    ax.plot([x_ref + sgn * 0.8, x_dim + sgn * 1.8], [y1, y1], color=color, lw=0.55)
    ax.plot([x_ref + sgn * 0.8, x_dim + sgn * 1.8], [y2, y2], color=color, lw=0.55)
    ax.annotate(
        "", xy=(x_dim, y2), xytext=(x_dim, y1),
        arrowprops=dict(arrowstyle="<|-|>", lw=0.65, color=color, mutation_scale=7.5),
    )
    ax.text(x_dim - 1.5, (y1 + y2) * 0.5, text, ha="right", va="center", rotation=90, fontsize=7.0, color=color)


def _draw_datum_tag(ax, x: float, y: float, label: str):
    """Draw a standard GB/ISO datum triangle + boxed letter."""
    from matplotlib.patches import Polygon, Rectangle

    tri = Polygon([[x - 1.8, y], [x + 1.8, y], [x, y - 3.0]], closed=True, facecolor="#111827", edgecolor="#111827", lw=0.6)
    ax.add_patch(tri)
    ax.plot([x, x], [y - 3.0, y - 5.5], color="#111827", lw=0.7)
    ax.add_patch(Rectangle((x - 2.8, y - 10.5), 5.6, 5.0, facecolor="white", edgecolor="#111827", lw=0.8))
    ax.text(x, y - 8.0, label, ha="center", va="center", fontsize=7.0, fontweight="bold", color="#111827")


def _draw_iso_gdt_symbol(ax, cx: float, cy: float, characteristic: str):
    """Vector-draw exact ISO 1101 / GB/T 1182 GD&T symbols (zero missing Unicode font glyphs!)."""
    from matplotlib.patches import Circle

    c = "#111827"
    lw = 0.85
    ch = str(characteristic or "").lower()
    if ch == "flatness":
        ax.plot([cx - 2.4, cx + 1.2, cx + 2.4, cx - 1.2, cx - 2.4],
                [cy - 1.2, cy - 1.2, cy + 1.2, cy + 1.2, cy - 1.2], color=c, lw=lw)
    elif ch == "cylindricity":
        ax.add_patch(Circle((cx, cy), 1.35, fill=False, edgecolor=c, lw=lw))
        ax.plot([cx - 2.5, cx - 1.0], [cy - 1.8, cy + 1.8], color=c, lw=lw)
        ax.plot([cx + 1.0, cx + 2.5], [cy - 1.8, cy + 1.8], color=c, lw=lw)
    elif ch == "circularity":
        ax.add_patch(Circle((cx, cy), 1.7, fill=False, edgecolor=c, lw=lw))
    elif ch == "perpendicularity":
        ax.plot([cx - 2.2, cx + 2.2], [cy - 1.6, cy - 1.6], color=c, lw=lw)
        ax.plot([cx, cx], [cy - 1.6, cy + 1.8], color=c, lw=lw)
    elif ch == "parallelism":
        ax.plot([cx - 1.8, cx - 0.3], [cy - 1.6, cy + 1.6], color=c, lw=lw)
        ax.plot([cx + 0.3, cx + 1.8], [cy - 1.6, cy + 1.6], color=c, lw=lw)
    elif ch == "concentricity":
        ax.add_patch(Circle((cx, cy), 1.8, fill=False, edgecolor=c, lw=lw))
        ax.add_patch(Circle((cx, cy), 0.9, fill=False, edgecolor=c, lw=lw))
    elif ch == "position":
        ax.add_patch(Circle((cx, cy), 1.35, fill=False, edgecolor=c, lw=lw))
        ax.plot([cx - 2.3, cx + 2.3], [cy, cy], color=c, lw=0.75)
        ax.plot([cx, cx], [cy - 2.3, cy + 2.3], color=c, lw=0.75)
    elif ch in ("runout", "total_runout"):
        ax.annotate("", xy=(cx + 1.5, cy + 1.8), xytext=(cx - 1.4, cy - 1.6),
                    arrowprops=dict(arrowstyle="-|>", lw=lw, color=c, mutation_scale=6.5))
        if ch == "total_runout":
            ax.annotate("", xy=(cx + 2.6, cy + 1.8), xytext=(cx - 0.3, cy - 1.6),
                        arrowprops=dict(arrowstyle="-|>", lw=lw, color=c, mutation_scale=6.5))
            ax.plot([cx - 1.4, cx - 0.3], [cy - 1.6, cy - 1.6], color=c, lw=lw)
    elif ch == "symmetry":
        ax.plot([cx - 2.3, cx + 2.3], [cy, cy], color=c, lw=lw)
        ax.plot([cx - 1.3, cx + 1.3], [cy + 1.2, cy + 1.2], color=c, lw=lw)
        ax.plot([cx - 1.3, cx + 1.3], [cy - 1.2, cy - 1.2], color=c, lw=lw)
    else:
        ax.add_patch(Circle((cx, cy), 1.5, fill=False, edgecolor=c, lw=lw))


def _draw_gdt_fcf_box(ax, x: float, y: float, characteristic: str, value_cells: list[str], h: float = 6.0) -> float:
    """Draw a standard boxed ISO 1101 / GB/T 1182 GD&T Feature Control Frame with vector symbol."""
    from matplotlib.patches import Rectangle

    w0 = 8.0
    ax.add_patch(Rectangle((x, y), w0, h, facecolor="#ffffff", edgecolor="#111827", lw=0.75))
    _draw_iso_gdt_symbol(ax, x + w0 * 0.5, y + h * 0.5, characteristic)
    cx = x + w0
    for txt in value_cells:
        w = max(11.5, len(txt) * 2.25 + 4.0)
        ax.add_patch(Rectangle((cx, y), w, h, facecolor="#ffffff", edgecolor="#111827", lw=0.75))
        ax.text(cx + w * 0.5, y + h * 0.5, txt, ha="center", va="center", fontsize=6.8, color="#111827")
        cx += w
    return cx - x


def _draw_first_angle_symbol(ax, cx: float, cy: float):
    """Draw GB/T 14692 First-Angle Projection symbol (truncated cone + concentric circles)."""
    from matplotlib.patches import Circle

    # Truncated cone on left
    ax.plot([cx - 8.5, cx - 3.0, cx - 3.0, cx - 8.5, cx - 8.5],
            [cy - 1.6, cy - 3.0, cy + 3.0, cy + 1.6, cy - 1.6], color="#111827", lw=0.7)
    ax.plot([cx - 9.8, cx - 1.8], [cy, cy], color="#64748b", lw=0.45, ls="-.")
    # Concentric circles on right
    ax.add_patch(Circle((cx + 3.8, cy), 3.0, fill=False, edgecolor="#111827", lw=0.7))
    ax.add_patch(Circle((cx + 3.8, cy), 1.6, fill=False, edgecolor="#111827", lw=0.7))
    ax.plot([cx + 0.0, cx + 7.6], [cy, cy], color="#64748b", lw=0.45, ls="-.")
    ax.plot([cx + 3.8, cx + 3.8], [cy - 3.8, cy + 3.8], color="#64748b", lw=0.45, ls="-.")


def _draw_leader_callout(ax, x_pt: float, y_pt: float, x_txt: float, y_txt: float, text: str, color: str = "#1e3a8a"):
    """Draw a clean mechanical drawing leader line with arrow and horizontal landing bar."""
    ha = "left" if x_txt >= x_pt else "right"
    ax.annotate(
        "", xy=(x_pt, y_pt), xytext=(x_txt, y_txt),
        arrowprops=dict(arrowstyle="-|>", lw=0.6, color=color, mutation_scale=7.0),
    )
    bar_dx = 16.0 if ha == "left" else -16.0
    ax.plot([x_txt, x_txt + bar_dx], [y_txt, y_txt], color=color, lw=0.55)
    ax.text(
        x_txt + (1.2 if ha == "left" else -1.2),
        y_txt + 0.9,
        text,
        ha=ha, va="bottom", fontsize=6.2, fontweight="bold", color=color,
    )


def _render_continuation(plt, spec, rows, record_row):
    from matplotlib.patches import Rectangle

    pages = []
    column = 2
    y = 0
    for index, (text, tags, kind) in enumerate(rows, 1):
        if column == 0 and len(rows) <= 42 and index == (len(rows) + 1) // 2 + 1:
            column, y = 1, 253
        # At 9 pt, 48 full-width glyphs fit within 178 mm. Keep short
        # dimensions on one line and carry long rows across columns.
        lines = []
        rest = text
        while len(rest) > 48:
            split = max(rest.rfind(sep, 0, 48) for sep in (" ", "；", "，", "、"))
            split = split + 1 if split >= 20 else 48
            lines.append(rest[:split].rstrip())
            rest = rest[split:].lstrip()
        lines.append(rest)
        for n, line in enumerate(lines):
            if y < 25 or (not n and len(lines) <= 33 and y - 7 * len(lines) < 18):
                column += 1
                y = 253
            if column >= 2:
                sheet = plt.figure(figsize=(420 / 25.4, 297 / 25.4), dpi=180)
                pages.append(sheet)
                panel = sheet.add_axes([0, 0, 1, 1])
                panel.set(xlim=(0, 420), ylim=(0, 297), aspect="equal")
                panel.axis("off")
                panel.add_patch(Rectangle((25, 10), 385, 277, fill=False, lw=1.2))
                panel.add_patch(Rectangle((25, 265), 385, 22, color="#e2e8f0"))
                panel.text(32, 276, "孔位与制造特征尺寸续表 (mm)", va="center", fontsize=13, weight="bold")
                panel.text(403, 276, f"{spec['drawing_no']}   {spec['part_name']}   第 {len(pages)+1} 页",
                           ha="right", va="center", fontsize=10)
                panel.plot([217.5, 217.5], [10, 265], lw=0.7, color="#94a3b8")
                column = 0
            x = 31 + column * 192.5
            if not n:
                panel.text(x, y, f"{index:02}", fontsize=8, color="#475569", va="center")
            panel.text(x + 10, y, line, fontsize=9, color="#0f172a", va="center")
            y -= 7
        y -= 1.5
        record_row(text, tags, kind)
    return pages


def _feature_rows(features: list[dict], bounds: list[float], kind: str):
    """Join only complete mirror sets, keeping every feature ID and position."""
    remaining = list(features)
    while remaining:
        first = remaining.pop(0)
        axis = first["axis"]
        i, j = {"x": (1, 2), "y": (0, 2), "z": (0, 1)}[axis]
        u, v = "XYZ"[i], "XYZ"[j]
        origin = [(bounds[k] + bounds[k + 3]) / 2 for k in (i, j)]
        id_key = kind + "_id"

        def position(item):
            if kind == "step":
                return item["center_2d_mm"]
            box = item["bounds_2d_mm"]
            return [(box[k] + box[k + 2]) / 2 for k in (0, 1)]

        def same_profile(item):
            if item["axis"] != axis or item["depth_mm"] != first["depth_mm"]:
                return False
            if kind == "step":
                return all(item[key] == first[key] for key in (
                    "span_mm", "diameter_callout", "length_callout", "is_ear"))
            return all(item.get(key) == first.get(key) for key in (
                "entry_side", "level_mm", "area_mm2", "edge_types", "size_2d_mm",
                "wall_arcs", "inner_arcs"))

        group = [first]
        pos = position(first)
        if pos and (kind == "step" or first.get("area_mm2") is not None):
            for candidate in remaining:
                if not same_profile(candidate) or not position(candidate):
                    continue
                other = position(candidate)
                if math.dist(pos, other) < 0.001:
                    continue
                if all(abs(x-y) < 0.001 or abs(x+y-2*c) < 0.001
                       for x, y, c in zip(pos, other, origin)):
                    group.append(candidate)
        if len(group) == 3:
            group = [first]
        if len(group) == 2 and sum(abs(x-y) > 0.001 for x, y in zip(pos, position(group[1]))) != 1:
            group = [first]
        ids = [item[id_key] for item in group]
        if len(group) == 1:
            yield first["callout"], ids, kind
            continue
        for item in group[1:]:
            remaining.remove(item)
        fmt = gdt_engine._fmt_num
        if kind == "step":
            label = first["callout"].split(" ", 1)[1].split(" (", 1)[0]
            coords = " ".join(f"({u}{fmt(x)},{v}{fmt(y)})" for x, y in map(position, group))
            text = f"{len(group)}×对称{label} {coords}"
        else:
            label = first["callout"].split("（", 1)[0]
            if first["wall_arcs"] and first["inner_arcs"]:
                outer, inner = first["wall_arcs"][0], first["inner_arcs"][0]
                if math.dist(outer["center_2d_mm"], inner["center_2d_mm"]) < 0.001:
                    label = label.replace("盲腔/槽", "月牙槽")
                    label += f" R{fmt(outer['diameter_mm']/2)}/R{fmt(inner['diameter_mm']/2)}"
            coords = " ".join(f"({u}{fmt(x)},{v}{fmt(y)})" for x, y in map(position, group))
            text = f"[{first['machining_face_badge']}] {len(group)}×对称{label.split('] ', 1)[-1]} {axis.upper()}底{fmt(first['level_mm'])} 中心{coords}"
        yield text, ids, kind


def render_production_drawing_pdf(
    *,
    part_name: str,
    drawing_no: str = "",
    part_type: str = "auto",
    material: str = "",
    supply_condition: str = "",
    mass_kg: float | None = None,
    step_path: str | Path | None = None,
    flat_dxf_path: str | Path | None = None,
    instruction: dict[str, Any] | None = None,
    heat_treatment: str = "",
    surface_finish: str = "",
    general_tolerance: str = "",
    revision: str = "Rev.A",
    designer: str = "AIMR-v3.9",
    custom_fits: list[dict[str, Any]] | None = None,
    dimension_tolerances: list[dict[str, Any]] | None = None,
    confirm_handbook_defaults: bool = False,
    material_source: str = "",
    supply_condition_source: str = "",
    heat_treatment_source: str = "",
    surface_finish_source: str = "",
    general_tolerance_source: str = "",
    confirmed_by: str = "",
    unknown_grade_acknowledged: bool = False,
    custom_density_kg_m3: float | None = None,
    include_section_view: bool | str = True,
    section_plane: str = "auto",
    section_offset_mm: float | None = None,
    export_dxf: bool = True,
    out_dir: str | Path | None = None,
    render_png_preview: bool = True,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Generate a real GB/T A3 shop-floor production vector PDF + optional A-A section + layered CAD DXF (zero COM)."""
    plt = _configure_cjk_matplotlib()
    from matplotlib.patches import Rectangle

    root = Path(project_root or PROJECT_ROOT).resolve()
    drw_id = f"DRW_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{uuid4().hex[:6]}"
    target_dir = Path(out_dir).resolve() if out_dir else (app_paths.get_output_root(root, create=True) / "production_drawings" / drw_id).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    wire = None
    step_meas = None
    if step_path is not None and Path(step_path).is_file():
        wire = extract_step_wireframe(step_path)
        bbox_mm = wire["bbox_mm"]
        try:
            try:
                from core import occ_acceptance
            except ImportError:
                from src.core import occ_acceptance
            step_meas = occ_acceptance.measure_step_geometry(step_path)
        except Exception:
            step_meas = None
    else:
        bbox_mm = [100.0, 60.0, 40.0]

    spec = gdt_engine.build_shop_floor_drawing_spec(
        part_name=part_name,
        drawing_no=drawing_no,
        part_type=part_type,
        material=material,
        supply_condition=supply_condition,
        mass_kg=mass_kg,
        bbox_mm=bbox_mm,
        instruction=instruction,
        step_measurement=step_meas,
        heat_treatment=heat_treatment,
        surface_finish=surface_finish,
        general_tolerance=general_tolerance,
        revision=revision,
        designer=designer,
        custom_fits=custom_fits,
        dimension_tolerances=dimension_tolerances,
        confirm_handbook_defaults=confirm_handbook_defaults,
        material_source=material_source,
        supply_condition_source=supply_condition_source,
        heat_treatment_source=heat_treatment_source,
        surface_finish_source=surface_finish_source,
        general_tolerance_source=general_tolerance_source,
        confirmed_by=confirmed_by,
        unknown_grade_acknowledged=unknown_grade_acknowledged,
        custom_density_kg_m3=custom_density_kg_m3,
    )
    layout = gdt_engine.plan_anti_overlap_a3_layout(spec["bbox_mm"])
    scale = layout["scale"]
    mfg_dims = spec.get("manufacturing_dimensions") or {}
    mfg_conf = spec.get("manufacturing_confirmation") or {}
    formal_allowed = bool(mfg_conf.get("formal_release_allowed", False))

    safe_no = _safe_slug(spec["drawing_no"] or part_name, "AIMR_DRW")
    pdf_path = target_dir / f"{safe_no}.pdf"
    png_path = target_dir / f"{safe_no}.png"
    dxf_path = target_dir / f"{safe_no}.dxf"

    # Real OpenCASCADE A-A cross-section slicing (triggered automatically for parts with internal features, or when forced)
    sec_data: dict[str, Any] = {"enabled": False, "reason": "未启用剖视图或无 STEP 实体"}
    want_section = False
    if step_path is not None and Path(step_path).is_file() and include_section_view:
        if str(include_section_view).strip().lower() == "force":
            want_section = True
        elif isinstance(step_meas, dict) and (
            (step_meas.get("holes") or [])
            or (step_meas.get("pockets") or [])
            or len(step_meas.get("bosses") or []) >= 2
        ):
            want_section = True
    if want_section and step_path is not None:
        try:
            sec_data = extract_step_section_a_a(
                step_path,
                section_plane=section_plane,
                offset_mm=section_offset_mm,
                step_measurement=step_meas,
            )
        except Exception as exc_sec:
            sec_data = {"enabled": False, "reason": f"剖切提取跳过：{exc_sec}"}

    dxf_writer = dxf_drawing.DxfDrawingWriter(420.0, 297.0) if export_dxf else None
    if dxf_writer is not None:
        dxf_writer.add_a3_border()

    # A3 landscape = 420 x 297 mm
    fig = plt.figure(figsize=(420.0 / 25.4, 297.0 / 25.4), dpi=180)
    ax = fig.add_axes([0.0, 0.0, 1.0, 1.0])
    ax.set_xlim(0.0, 420.0)
    ax.set_ylim(0.0, 297.0)
    ax.set_aspect("equal")
    ax.axis("off")

    # 1. GB/T 14689 A3 outer sheet edge & inner drawing border (left=25, top/right/bottom=10)
    ax.add_patch(Rectangle((0.0, 0.0), 420.0, 297.0, facecolor="#ffffff", edgecolor="#cbd5e1", lw=0.5))
    ax.add_patch(Rectangle((25.0, 10.0), 385.0, 277.0, facecolor="none", edgecolor="#0f172a", lw=1.4))
    # Subtle zone ticks along border
    for zx in (121.25, 217.5, 313.75):
        ax.plot([zx, zx], [10.0, 13.0], color="#475569", lw=0.6)
        ax.plot([zx, zx], [284.0, 287.0], color="#475569", lw=0.6)
    for zy in (102.3, 194.6):
        ax.plot([25.0, 28.0], [zy, zy], color="#475569", lw=0.6)
        ax.plot([407.0, 410.0], [zy, zy], color="#475569", lw=0.6)

    # 2. Top-left R9.3 Confirmation Status Banner + Top-right Surface Roughness (GB/T 131)
    if not formal_allowed:
        unconf_zh = {
            "material": "材料牌号",
            "material_unknown_grade": "非库牌号待核实",
            "material_condition": "材料状态/强化态",
            "heat_treatment": "热处理",
            "surface_finish": "表面处理",
            "general_tolerance": "未注公差",
            "condition_heat_treatment_conflict": "材料状态与热处理冲突",
        }
        miss_lbl = "、".join(unconf_zh.get(k, k) for k in (mfg_conf.get("unconfirmed_fields") or []))
        ax.text(
            29.0, 281.5,
            f"【待确认工艺草案 · 未确认：{miss_lbl} · 禁止直接投产】",
            ha="left", va="center", fontsize=7.0, fontweight="bold", color="#b91c1c",
        )
    ax.text(
        262.0, 281.5,
        f"表面粗糙度：{spec['roughness'].get('summary_callout', '待确认')}",
        ha="right", va="center", fontsize=7.2, fontweight="bold", color="#0f172a",
    )

    # 3. Render Orthographic 3-Views (real OpenCASCADE STEP wireframe if available, else clean box)
    v_front = layout["views"]["front"]["box_mm"]
    v_top = layout["views"]["top"]["box_mm"]
    v_side = layout["views"]["side"]["box_mm"]
    bounds_w = (wire["bounds_mm"] if wire is not None else mfg_dims.get("bounds_mm")) or [0.0, 0.0, 0.0, spec["bbox_mm"][0], spec["bbox_mm"][1], spec["bbox_mm"][2]]
    xmin, ymin, zmin, xmax, ymax, zmax = (float(v) for v in bounds_w)

    if wire is not None and wire["polylines"]:
        for poly in wire["polylines"]:
            # Front view: (X, Z)
            fx = [v_front[0] + (pt[0] - xmin) * scale for pt in poly]
            fz = [v_front[1] + (pt[2] - zmin) * scale for pt in poly]
            ax.plot(fx, fz, color="#0f172a", lw=0.75)
            # Top view: (X, Y)
            tx = [v_top[0] + (pt[0] - xmin) * scale for pt in poly]
            ty = [v_top[1] + (pt[1] - ymin) * scale for pt in poly]
            ax.plot(tx, ty, color="#0f172a", lw=0.75)
            # Left view: (Y, Z)
            sy = [v_side[0] + (pt[1] - ymin) * scale for pt in poly]
            sz = [v_side[1] + (pt[2] - zmin) * scale for pt in poly]
            ax.plot(sy, sz, color="#0f172a", lw=0.75)
    else:
        for vb in (v_front, v_top, v_side):
            ax.add_patch(Rectangle((vb[0], vb[1]), vb[2] - vb[0], vb[3] - vb[1], facecolor="#f8fafc", edgecolor="#0f172a", lw=1.0))

    # Centerlines on Front/Top/Side views
    for vb in (v_front, v_top, v_side):
        cx = 0.5 * (vb[0] + vb[2])
        cy = 0.5 * (vb[1] + vb[3])
        ax.plot([vb[0] - 4.0, vb[2] + 4.0], [cy, cy], color="#dc2626", lw=0.45, ls="-.")
        ax.plot([cx, cx], [vb[1] - 4.0, vb[3] + 4.0], color="#dc2626", lw=0.45, ls="-.")

    # 3b. R9.2 + R10.2 Hole Crosshairs, Anti-Fabrication Pitch/Chain Dims, Irregular Tags & Completeness Tracker
    hole_groups = mfg_dims.get("hole_groups") or []
    hole_schedule = mfg_dims.get("hole_schedule") or []
    z_groups = [hg for hg in hole_groups if hg.get("axis") == "z"]
    y_groups = [hg for hg in hole_groups if hg.get("axis") == "y"]
    x_groups = [hg for hg in hole_groups if hg.get("axis") == "x"]

    annotated_record: dict[str, Any] = {
        "overall_dims_annotated": True,
        "annotated_hole_tags": set(),
        "positioned_hole_tags": set(),
        "sized_hole_tags": set(),
        "annotated_group_indices": set(),
        "annotated_pocket_count": 0,
        "annotated_step_count": 0,
        "fabricated_equal_pitch_labels": [],
        "truncated_feature_count": 0,
        "tolerance_annotations": [],
    }
    prec_pol = spec.get("dimension_precision_policy") if isinstance(spec.get("dimension_precision_policy"), dict) else None

    _tol_tok_re = re.compile(r"±|\([+-]\d|\b(?:H|h|K|k|M|m|N|n|P|p|R|r|G|g|F|f|J|JS|js)\d{1,2}\b")

    def _record_tol(text: str) -> None:
        s_t = str(text or "")
        if s_t and _tol_tok_re.search(s_t) and s_t not in annotated_record["tolerance_annotations"]:
            annotated_record["tolerance_annotations"].append(s_t)

    def _fmt_dim(val_mm: float, *, target: str = "", prefix: str = "", is_dia: bool = False, tol_spec: dict[str, Any] | None = None) -> str:
        s = gdt_engine.format_dimension_with_tolerance(
            val_mm, prec_pol, target=target, prefix=prefix, is_diameter=is_dia, tolerance_spec=tol_spec
        )
        _record_tol(s)
        return s

    def _draw_chain_or_equal_h(
        vals: list[float],
        origin_mm: float,
        vx0: float,
        ref_y: float,
        dim_y: float,
        color: str = "#1d4ed8",
        *,
        pitch_target: str = "pitch_x",
    ) -> None:
        if not vals:
            return
        x0_s = vx0 + (vals[0] - origin_mm) * scale
        if vals[0] - origin_mm > 0.2:
            _draw_dim_h(ax, vx0, x0_s, ref_y, dim_y, _fmt_dim(vals[0] - origin_mm), color=color)
        if len(vals) < 2:
            return
        gaps = [round(vals[k + 1] - vals[k], 3) for k in range(len(vals) - 1)]
        if len(gaps) == 1:
            x1_s = vx0 + (vals[1] - origin_mm) * scale
            _draw_dim_h(ax, x0_s, x1_s, ref_y, dim_y, _fmt_dim(gaps[0], target=pitch_target), color=color)
        elif (max(gaps) - min(gaps)) <= 0.1:
            step = round(sum(gaps) / len(gaps), 3)
            tot = round(vals[-1] - vals[0], 3)
            x1_s = vx0 + (vals[-1] - origin_mm) * scale
            _draw_dim_h(ax, x0_s, x1_s, ref_y, dim_y, f"{len(gaps)}×{_fmt_dim(step, target=pitch_target)}={_fmt_dim(tot)}", color=color)
        else:
            # R10.2: Unequal pitches — draw individual chained segment dimensions (NEVER average into fake equal pitch!)
            for k, g in enumerate(gaps):
                xa = vx0 + (vals[k] - origin_mm) * scale
                xb = vx0 + (vals[k + 1] - origin_mm) * scale
                stagger = (k % 2) * 3.6 if (xb - xa) < 11.0 else 0.0
                _draw_dim_h(ax, xa, xb, ref_y, dim_y + stagger, _fmt_dim(g, target=pitch_target), color=color)

    def _draw_chain_or_equal_v(
        vals: list[float],
        origin_mm: float,
        vy0: float,
        ref_x: float,
        dim_x: float,
        color: str = "#1d4ed8",
        *,
        pitch_target: str = "pitch_y",
    ) -> None:
        if not vals:
            return
        y0_s = vy0 + (vals[0] - origin_mm) * scale
        if vals[0] - origin_mm > 0.2:
            _draw_dim_v(ax, ref_x, dim_x, vy0, y0_s, _fmt_dim(vals[0] - origin_mm), color=color)
        if len(vals) < 2:
            return
        gaps = [round(vals[k + 1] - vals[k], 3) for k in range(len(vals) - 1)]
        if len(gaps) == 1:
            y1_s = vy0 + (vals[1] - origin_mm) * scale
            _draw_dim_v(ax, ref_x, dim_x, y0_s, y1_s, _fmt_dim(gaps[0], target=pitch_target), color=color)
        elif (max(gaps) - min(gaps)) <= 0.1:
            step = round(sum(gaps) / len(gaps), 3)
            tot = round(vals[-1] - vals[0], 3)
            y1_s = vy0 + (vals[-1] - origin_mm) * scale
            _draw_dim_v(ax, ref_x, dim_x, y0_s, y1_s, f"{len(gaps)}×{_fmt_dim(step, target=pitch_target)}={_fmt_dim(tot)}", color=color)
        else:
            # R10.2: Unequal pitches — draw individual chained segment dimensions!
            for k, g in enumerate(gaps):
                ya = vy0 + (vals[k] - origin_mm) * scale
                yb = vy0 + (vals[k + 1] - origin_mm) * scale
                stagger = (k % 2) * 4.5 if (yb - ya) < 10.0 else 0.0
                _draw_dim_v(ax, ref_x, dim_x + stagger, ya, yb, _fmt_dim(g, target=pitch_target), color=color)

    # Draw individual hole crosshairs + per-hole tags (R11.4: visually differentiate opposite faces!)
    need_z_tags = len(z_groups) > 1 or any(
        hg.get("pattern_kind") in ("irregular_group", "nonuniform_linear", "nonuniform_rect_grid")
        for hg in z_groups
    )
    z_tag_positions = []
    for hg in z_groups:
        r_px = max(1.8, 0.5 * float(hg["diameter_mm"]) * scale + 1.2)
        tags_g = hg.get("tags") or []
        is_bottom_z = hg.get("machining_face_code") == "BOTTOM_-Z"
        cross_clr = "#9333ea" if is_bottom_z else "#dc2626"
        cross_ls = ":" if is_bottom_z else "-."
        for idx_p, pt in enumerate(hg.get("centers_2d_mm") or []):
            hx = v_top[0] + (float(pt[0]) - xmin) * scale
            hy = v_top[1] + (float(pt[1]) - ymin) * scale
            ax.plot([hx - r_px, hx + r_px], [hy, hy], color=cross_clr, lw=0.45, ls=cross_ls)
            ax.plot([hx, hx], [hy - r_px, hy + r_px], color=cross_clr, lw=0.45, ls=cross_ls)
            if need_z_tags and idx_p < len(tags_g):
                # Keep the label outside every previously occupied label box.
                tag = tags_g[idx_p]
                width = 1.35 * len(tag)
                for dx, dy in ((1, 1), (-1, -1), (-1, 1), (1, -1)):
                    tx, ty = hx + dx * r_px * 0.65, hy + dy * r_px * 0.55
                    left = tx if dx > 0 else tx - width
                    bottom = ty if dy > 0 else ty - 2.4
                    if any(abs(left - x) < width + 0.6 and abs(bottom - y) < 2.8
                           for x, y in z_tag_positions):
                        continue
                    z_tag_positions.append((left, bottom))
                    ax.text(tx, ty, tag, ha="left" if dx > 0 else "right",
                            va="bottom" if dy > 0 else "top", fontsize=4.8,
                            fontweight="bold", color="#6b21a8" if is_bottom_z else "#7c2d12")
                    break
    for hg in y_groups:
        r_px = max(1.8, 0.5 * float(hg["diameter_mm"]) * scale + 1.2)
        tags_g = hg.get("tags") or []
        is_back_y = hg.get("machining_face_code") == "BACK_+Y"
        for idx_p, pt in enumerate(hg.get("centers_2d_mm") or []):
            hx = v_front[0] + (float(pt[0]) - xmin) * scale
            hz = v_front[1] + (float(pt[1]) - zmin) * scale
            ax.plot([hx - r_px, hx + r_px], [hz, hz], color="#0f766e" if is_back_y else "#dc2626", lw=0.45, ls=":" if is_back_y else "-.")
            ax.plot([hx, hx], [hz - r_px, hz + r_px], color="#0f766e" if is_back_y else "#dc2626", lw=0.45, ls=":" if is_back_y else "-.")
            if idx_p < len(tags_g):
                ax.text(hx + r_px * 0.65, hz + r_px * 0.55, tags_g[idx_p], ha="left", va="bottom", fontsize=4.8, fontweight="bold", color="#0f766e")
    for hg in x_groups:
        r_px = max(1.8, 0.5 * float(hg["diameter_mm"]) * scale + 1.2)
        tags_g = hg.get("tags") or []
        is_left_x = hg.get("machining_face_code") == "LEFT_-X"
        for idx_p, pt in enumerate(hg.get("centers_2d_mm") or []):
            hy = v_side[0] + (float(pt[0]) - ymin) * scale
            hz = v_side[1] + (float(pt[1]) - zmin) * scale
            ax.plot([hy - r_px, hy + r_px], [hz, hz], color="#9333ea" if is_left_x else "#dc2626", lw=0.45, ls=":" if is_left_x else "-.")
            ax.plot([hy, hy], [hz - r_px, hz + r_px], color="#9333ea" if is_left_x else "#dc2626", lw=0.45, ls=":" if is_left_x else "-.")
            if idx_p < len(tags_g):
                ax.text(hy + r_px * 0.65, hz + r_px * 0.55, tags_g[idx_p], ha="left", va="bottom", fontsize=4.8, fontweight="bold", color="#6d28d9")

    # Draw datum-offset & pitch/chain dimensions on Top View for Z-axis hole groups
    if z_groups:
        primary_z = z_groups[0]
        pk0 = str(primary_z.get("pattern_kind") or "")
        xs_z = primary_z.get("x_cols_mm") or []
        ys_z = primary_z.get("y_rows_mm") or []
        dim_y_top = v_top[3] + 5.2
        dim_x_right = v_top[2] + 6.0
        if pk0 in ("rect_grid", "nonuniform_rect_grid", "linear_array", "nonuniform_linear", "single"):
            _draw_chain_or_equal_h(xs_z, xmin, v_top[0], v_top[3], dim_y_top, color="#1d4ed8")
            _draw_chain_or_equal_v(ys_z, ymin, v_top[1], v_top[2], dim_x_right, color="#1d4ed8")
            annotated_record["positioned_hole_tags"].update(primary_z.get("tags") or [])
        elif pk0 == "pcd" and primary_z.get("pcd_center_2d_mm"):
            pcx, pcy = primary_z["pcd_center_2d_mm"]
            _draw_chain_or_equal_h([pcx], xmin, v_top[0], v_top[3], dim_y_top, color="#1d4ed8")
            _draw_chain_or_equal_v([pcy], ymin, v_top[1], v_top[2], dim_x_right, color="#1d4ed8")
            annotated_record["positioned_hole_tags"].update(primary_z.get("tags") or [])
        else:
            if len(xs_z) <= 5:
                _draw_chain_or_equal_h(xs_z, xmin, v_top[0], v_top[3], dim_y_top, color="#1d4ed8")
            if len(ys_z) <= 5:
                _draw_chain_or_equal_v(ys_z, ymin, v_top[1], v_top[2], dim_x_right, color="#1d4ed8")

        # Secondary Z-axis hole groups (staggered bottom X-chain, e.g. BOTTOM_-Z opposite face!)
        if len(z_groups) >= 2:
            sec_z = z_groups[1]
            sec_clr = "#7e22ce" if sec_z.get("machining_face_code") == "BOTTOM_-Z" else "#0369a1"
            if str(sec_z.get("pattern_kind") or "") in ("rect_grid", "nonuniform_rect_grid", "linear_array", "nonuniform_linear", "single"):
                _draw_chain_or_equal_h(sec_z.get("x_cols_mm") or [], xmin, v_top[0], v_top[1], v_top[1] - 4.8, color=sec_clr)
                annotated_record["positioned_hole_tags"].update(sec_z.get("tags") or [])

        # Leader callouts on Top View for up to 4 Z-axis hole groups (distinguishing TOP_+Z vs BOTTOM_-Z)
        for gi, hg in enumerate(z_groups[:4]):
            pts_g = hg.get("centers_2d_mm") or []
            if not pts_g:
                continue
            target_pt = max(pts_g, key=lambda p: (p[0], p[1])) if gi == 0 else (
                min(pts_g, key=lambda p: (p[0], -p[1])) if gi == 1 else (
                    max(pts_g, key=lambda p: (-p[0], p[1])) if gi == 2 else min(pts_g, key=lambda p: (p[0], p[1]))
                )
            )
            px_s = v_top[0] + (float(target_pt[0]) - xmin) * scale
            py_s = v_top[1] + (float(target_pt[1]) - ymin) * scale
            if gi == 0:
                tx_s = min(v_top[2] + 10.0, 210.0)
                ty_s = min(v_top[3] + 12.5, v_front[1] - 11.0)
            elif gi == 1:
                tx_s = max(v_top[0] - 4.0, 32.0)
                ty_s = max(v_top[1] - 5.5, 16.0)
            elif gi == 2:
                tx_s = min(v_top[2] + 10.0, 210.0)
                ty_s = max(v_top[1] - 2.0, 18.0)
            else:
                tx_s = max(v_top[0] - 4.0, 32.0)
                ty_s = min(v_top[3] + 10.0, v_front[1] - 11.0)
            ldr_clr = "#7e22ce" if hg.get("machining_face_code") == "BOTTOM_-Z" else "#1e3a8a"
            _draw_leader_callout(ax, px_s, py_s, tx_s, ty_s, hg["short_callout"], color=ldr_clr)
            _record_tol(hg["short_callout"])
            annotated_record["annotated_group_indices"].add(hg.get("group_index"))
            annotated_record["sized_hole_tags"].update(hg.get("tags") or [])

    # Y-axis hole groups on Front View (X, Z) — render BOTH FRONT_-Y and BACK_+Y groups independently!
    for ygi, yg in enumerate(y_groups[:2]):
        y_clr = "#0f766e" if ygi == 0 else "#0e7490"
        if ygi == 0:
            _draw_chain_or_equal_h(yg.get("x_cols_mm") or [], xmin, v_front[0], v_front[1], v_front[1] - 4.5, color=y_clr, pitch_target="pitch_x")
            _draw_chain_or_equal_v(yg.get("y_rows_mm") or [], zmin, v_front[1], v_front[2], v_front[2] + 6.0, color=y_clr, pitch_target="pitch_z")
        pts_y = yg.get("centers_2d_mm") or []
        if pts_y:
            tp = max(pts_y, key=lambda p: (p[0], p[1])) if ygi == 0 else min(pts_y, key=lambda p: (p[0], p[1]))
            _draw_leader_callout(
                ax,
                v_front[0] + (tp[0] - xmin) * scale,
                v_front[1] + (tp[1] - zmin) * scale,
                min(v_front[2] + 9.0, 200.0) if ygi == 0 else max(v_front[0] - 4.0, 32.0),
                min(v_front[3] + 5.0 + ygi * 4.5, 276.0),
                yg["short_callout"],
                color=y_clr,
            )
            _record_tol(yg["short_callout"])
            annotated_record["annotated_group_indices"].add(yg.get("group_index"))
            annotated_record["sized_hole_tags"].update(yg.get("tags") or [])
            if ygi == 0:
                annotated_record["positioned_hole_tags"].update(yg.get("tags") or [])

    # X-axis hole groups on Left/Side View (Y, Z) — render BOTH RIGHT_+X and LEFT_-X groups independently!
    for xgi, xg in enumerate(x_groups[:2]):
        x_clr = "#6d28d9" if xgi == 0 else "#9333ea"
        if xgi == 0:
            _draw_chain_or_equal_h(xg.get("x_cols_mm") or [], ymin, v_side[0], v_side[1], v_side[1] - 4.5, color=x_clr, pitch_target="pitch_y")
            _draw_chain_or_equal_v(xg.get("y_rows_mm") or [], zmin, v_side[1], v_side[2], v_side[2] + 5.5, color=x_clr, pitch_target="pitch_z")
        pts_x = xg.get("centers_2d_mm") or []
        if pts_x:
            tp = max(pts_x, key=lambda p: (p[0], p[1])) if xgi == 0 else min(pts_x, key=lambda p: (p[0], p[1]))
            _draw_leader_callout(
                ax,
                v_side[0] + (tp[0] - ymin) * scale,
                v_side[1] + (tp[1] - zmin) * scale,
                min(v_side[2] + 8.0, 252.0),
                min(v_side[3] + 5.0 - xgi * 6.0, 276.0),
                xg["short_callout"],
                color=x_clr,
            )
            _record_tol(xg["short_callout"])
            annotated_record["annotated_group_indices"].add(xg.get("group_index"))
            annotated_record["sized_hole_tags"].update(xg.get("tags") or [])
            if xgi == 0:
                annotated_record["positioned_hole_tags"].update(xg.get("tags") or [])

    # Pockets on Top View (R11.4: annotate distinct TOP_+Z and BOTTOM_-Z pockets with face badge!)
    pockets_list = mfg_dims.get("pockets") or []
    z_pockets_drawn = 0
    for pk in pockets_list:
        if pk.get("wall_arcs") or len(pockets_list) > 1:
            continue
        if pk.get("axis") == "z" and z_pockets_drawn < 2:
            b2 = pk.get("bounds_2d_mm") or [0, 0, 0, 0]
            px0 = v_top[0] + (float(b2[0]) - xmin) * scale
            px1 = v_top[0] + (float(b2[2]) - xmin) * scale
            py0 = v_top[1] + (float(b2[1]) - ymin) * scale
            py1 = v_top[1] + (float(b2[3]) - ymin) * scale
            badge = pk.get("machining_face_badge") or "槽"
            pk_clr = "#7e22ce" if pk.get("machining_face_code") == "BOTTOM_-Z" else "#047857"
            y_off = v_top[1] - 4.5 - z_pockets_drawn * 4.2
            x_off = v_top[0] - 4.5
            _draw_dim_h(ax, px0, px1, v_top[1], y_off, f"{_fmt_dim(pk['size_2d_mm'][0])}({badge}槽)", color=pk_clr)
            _draw_dim_v(ax, v_top[0], x_off, py0, py1, f"{_fmt_dim(pk['size_2d_mm'][1])}", color=pk_clr)
            z_pockets_drawn += 1

    # Stepped shaft/boss diameters & real B-rep step lengths on Front/Side Views (R12.4 + R12.5)
    steps_list = mfg_dims.get("steps") or []
    if steps_list and spec["part_type"] in ("shaft", "gear_hub"):
        for si, st in enumerate(steps_list[:6]):
            span = st.get("span_mm")
            st_ax = str(st.get("axis") or "z")
            d_lbl = str(st.get("diameter_callout") or _fmt_dim(st["diameter_mm"], prefix="Ø", is_dia=True))
            l_lbl = str(st.get("length_callout") or _fmt_dim(st["depth_mm"]))
            _record_tol(d_lbl)
            _record_tol(l_lbl)
            if isinstance(span, list) and len(span) == 2 and st_ax == "z":
                sz0 = v_front[1] + (float(span[0]) - zmin) * scale
                sz1 = v_front[1] + (float(span[1]) - zmin) * scale
                _draw_dim_v(ax, v_front[2], v_front[2] + 6.5 + (si % 3) * 5.2, sz0, sz1, l_lbl, color="#1d4ed8")
                # Leader diameter callout on left/right alternating sides of Front View
                mid_z = 0.5 * (sz0 + sz1)
                c2 = st.get("center_2d_mm") or [0.5 * (xmin + xmax), 0.5 * (ymin + ymax)]
                r_s = 0.5 * float(st["diameter_mm"]) * scale
                cx_s = v_front[0] + (float(c2[0]) - xmin) * scale
                _draw_leader_callout(
                    ax,
                    cx_s + r_s,
                    mid_z,
                    min(v_front[2] + 9.0, 212.0),
                    min(mid_z + 2.0, v_front[3] + 4.0),
                    f"{st.get('step_id', f'S{si+1}')}:{d_lbl}",
                    color="#1e3a8a",
                )
                annotated_record["annotated_step_count"] += 1
            elif isinstance(span, list) and len(span) == 2 and st_ax == "x":
                sx0 = v_front[0] + (float(span[0]) - xmin) * scale
                sx1 = v_front[0] + (float(span[1]) - xmin) * scale
                _draw_dim_h(ax, sx0, sx1, v_front[1], v_front[1] - 4.5 - (si % 2) * 4.2, l_lbl, color="#1d4ed8")
                mid_x = 0.5 * (sx0 + sx1)
                c2 = st.get("center_2d_mm") or [0.5 * (ymin + ymax), 0.5 * (zmin + zmax)]
                r_s = 0.5 * float(st["diameter_mm"]) * scale
                cz_s = v_front[1] + (float(c2[1]) - zmin) * scale
                _draw_leader_callout(
                    ax,
                    mid_x,
                    cz_s + r_s,
                    mid_x + 3.0,
                    min(v_front[3] + 13.5 + (si % 2) * 4.0, 279.0),
                    f"{st.get('step_id', f'S{si+1}')}:{d_lbl}",
                    color="#1e3a8a",
                )
                annotated_record["annotated_step_count"] += 1
            elif isinstance(span, list) and len(span) == 2 and st_ax == "y":
                sy0 = v_side[0] + (float(span[0]) - ymin) * scale
                sy1 = v_side[0] + (float(span[1]) - ymin) * scale
                _draw_dim_h(ax, sy0, sy1, v_side[1], v_side[1] - 4.5 - (si % 2) * 4.2, l_lbl, color="#1d4ed8")
                annotated_record["annotated_step_count"] += 1

    # View captions cleanly separated from Datum A tag (ZERO overlap!)
    front_caption = "主视图 (Front)"
    side_caption = "左视图 (Left)"
    sec_placement = "none"

    # 3c. v4.6.0 Real OpenCASCADE A-A Section View + Cutting Plane Symbol + 45-deg Clipped GB Hatching
    if sec_data.get("enabled"):
        s_plane = str(sec_data.get("plane") or "xz")
        s_cut = float(sec_data.get("cut_coord_mm") or 0.0)
        s_u0, s_v0, s_u1, s_v1 = (float(v) for v in sec_data["bounds_2d_mm"])

        # Draw GB/T 17452 A-A cutting plane line, bold end bars & projection arrows on Top or Front View
        if s_plane == "xz":
            cy_cut = v_top[1] + (s_cut - ymin) * scale
            x_l, x_r = v_top[0] - 5.0, v_top[2] + 5.0
            ax.plot([x_l, x_r], [cy_cut, cy_cut], color="#0e7490", lw=0.65, ls="-.")
            ax.plot([x_l, x_l + 4.0], [cy_cut, cy_cut], color="#0e7490", lw=1.8)
            ax.plot([x_r - 4.0, x_r], [cy_cut, cy_cut], color="#0e7490", lw=1.8)
            ax.annotate("", xy=(x_l + 1.5, cy_cut + 5.0), xytext=(x_l + 1.5, cy_cut),
                        arrowprops=dict(arrowstyle="-|>", lw=0.8, color="#0e7490", mutation_scale=7.5))
            ax.annotate("", xy=(x_r - 1.5, cy_cut + 5.0), xytext=(x_r - 1.5, cy_cut),
                        arrowprops=dict(arrowstyle="-|>", lw=0.8, color="#0e7490", mutation_scale=7.5))
            ax.text(x_l - 1.5, cy_cut + 4.5, "A", ha="right", va="center", fontsize=7.2, fontweight="bold", color="#0e7490")
            ax.text(x_r + 1.5, cy_cut + 4.5, "A", ha="left", va="center", fontsize=7.2, fontweight="bold", color="#0e7490")
            if dxf_writer is not None:
                dxf_writer.add_line(x_l, cy_cut, x_r, cy_cut, layer="SECTION_CUT")
                dxf_writer.add_line(x_l + 1.5, cy_cut, x_l + 1.5, cy_cut + 5.0, layer="SECTION_CUT")
                dxf_writer.add_line(x_r - 1.5, cy_cut, x_r - 1.5, cy_cut + 5.0, layer="SECTION_CUT")
                dxf_writer.add_text(x_l - 3.5, cy_cut + 4.0, "A", height=2.6, layer="SECTION_CUT")
                dxf_writer.add_text(x_r + 1.5, cy_cut + 4.0, "A", height=2.6, layer="SECTION_CUT")
        else:
            cx_cut = v_front[0] + (s_cut - xmin) * scale
            y_b, y_t = v_front[1] - 4.5, v_front[3] + 4.5
            ax.plot([cx_cut, cx_cut], [y_b, y_t], color="#0e7490", lw=0.65, ls="-.")
            ax.plot([cx_cut, cx_cut], [y_b, y_b + 4.0], color="#0e7490", lw=1.8)
            ax.plot([cx_cut, cx_cut], [y_t - 4.0, y_t], color="#0e7490", lw=1.8)
            ax.annotate("", xy=(cx_cut + 5.0, y_b + 1.5), xytext=(cx_cut, y_b + 1.5),
                        arrowprops=dict(arrowstyle="-|>", lw=0.8, color="#0e7490", mutation_scale=7.5))
            ax.annotate("", xy=(cx_cut + 5.0, y_t - 1.5), xytext=(cx_cut, y_t - 1.5),
                        arrowprops=dict(arrowstyle="-|>", lw=0.8, color="#0e7490", mutation_scale=7.5))
            ax.text(cx_cut + 5.2, y_t - 1.5, "A", ha="left", va="center", fontsize=7.2, fontweight="bold", color="#0e7490")
            ax.text(cx_cut + 5.2, y_b + 1.5, "A", ha="left", va="center", fontsize=7.2, fontweight="bold", color="#0e7490")
            if dxf_writer is not None:
                dxf_writer.add_line(cx_cut, y_b, cx_cut, y_t, layer="SECTION_CUT")
                dxf_writer.add_text(cx_cut + 4.5, y_t - 2.0, "A", height=2.6, layer="SECTION_CUT")
                dxf_writer.add_text(cx_cut + 4.5, y_b + 1.0, "A", height=2.6, layer="SECTION_CUT")

        # Choose zero-overlap placement: dedicated box below Left View if spacious, else Full-Section Front/Left View!
        sec_x0 = max(v_top[2] + 16.0, v_side[0] - 4.0, 148.0)
        sec_x1 = 260.0
        sec_y0 = 74.0
        sec_y1 = min(v_side[1] - 14.0, 154.0)
        if (sec_x1 - sec_x0) >= 44.0 and (sec_y1 - sec_y0) >= 32.0:
            sec_placement = "dedicated_box"
            ax.add_patch(Rectangle((sec_x0, sec_y0), sec_x1 - sec_x0, sec_y1 - sec_y0, facecolor="#f8fafc", edgecolor="#0e7490", lw=0.75, ls="--"))
            su_w = max(s_u1 - s_u0, 1e-3)
            sv_h = max(s_v1 - s_v0, 1e-3)
            s_sc = min((sec_x1 - sec_x0 - 12.0) / su_w, (sec_y1 - sec_y0 - 15.0) / sv_h)
            ox_s = sec_x0 + 0.5 * ((sec_x1 - sec_x0) - su_w * s_sc)
            oy_s = sec_y0 + 4.0 + 0.5 * ((sec_y1 - sec_y0 - 11.0) - sv_h * s_sc)
            for hseg in sec_data.get("hatch_segments") or []:
                hx1 = ox_s + (hseg[0] - s_u0) * s_sc
                hy1 = oy_s + (hseg[1] - s_v0) * s_sc
                hx2 = ox_s + (hseg[2] - s_u0) * s_sc
                hy2 = oy_s + (hseg[3] - s_v0) * s_sc
                ax.plot([hx1, hx2], [hy1, hy2], color="#475569", lw=0.45)
                if dxf_writer is not None:
                    dxf_writer.add_line(hx1, hy1, hx2, hy2, layer="SECTION_HATCH")
            for cpoly in sec_data.get("contours") or []:
                cx_p = [ox_s + (pt[0] - s_u0) * s_sc for pt in cpoly]
                cy_p = [oy_s + (pt[1] - s_v0) * s_sc for pt in cpoly]
                ax.plot(cx_p, cy_p, color="#0f172a", lw=1.0)
                if dxf_writer is not None:
                    dxf_writer.add_polyline(list(zip(cx_p, cy_p)), layer="OUTLINE")
            sec_title = f"剖视图 {sec_data['plane_label']} · 截面积 {sec_data['section_area_mm2']:.1f} mm²"
            ax.text(0.5 * (sec_x0 + sec_x1), sec_y1 - 2.6, sec_title, ha="center", va="top", fontsize=6.0, fontweight="bold", color="#0e7490")
            if dxf_writer is not None:
                dxf_writer.add_rect(sec_x0, sec_y0, sec_x1 - sec_x0, sec_y1 - sec_y0, layer="SECTION_CUT")
                dxf_writer.add_text(sec_x0 + 3.0, sec_y1 - 5.2, f"SECTION {sec_data['plane_label']}", height=2.2, layer="TEXT")
        else:
            # Render authentic GB Full Section A-A directly onto Front View (xz) or Left View (yz)
            target_vb = v_front if s_plane == "xz" else v_side
            u_orig = xmin if s_plane == "xz" else ymin
            v_orig = zmin
            sec_placement = "overlay_front" if s_plane == "xz" else "overlay_side"
            for hseg in sec_data.get("hatch_segments") or []:
                hx1 = target_vb[0] + (hseg[0] - u_orig) * scale
                hy1 = target_vb[1] + (hseg[1] - v_orig) * scale
                hx2 = target_vb[0] + (hseg[2] - u_orig) * scale
                hy2 = target_vb[1] + (hseg[3] - v_orig) * scale
                ax.plot([hx1, hx2], [hy1, hy2], color="#475569", lw=0.45, alpha=0.85)
                if dxf_writer is not None:
                    dxf_writer.add_line(hx1, hy1, hx2, hy2, layer="SECTION_HATCH")
            for cpoly in sec_data.get("contours") or []:
                cx_p = [target_vb[0] + (pt[0] - u_orig) * scale for pt in cpoly]
                cy_p = [target_vb[1] + (pt[1] - v_orig) * scale for pt in cpoly]
                ax.plot(cx_p, cy_p, color="#0e7490", lw=1.05)
                if dxf_writer is not None:
                    dxf_writer.add_polyline(list(zip(cx_p, cy_p)), layer="OUTLINE")
            if s_plane == "xz":
                front_caption = f"主视图 · 全剖 {sec_data['plane_label']}"
            else:
                side_caption = f"左视图 · 全剖 {sec_data['plane_label']}"

    ax.text(v_front[0], v_front[1] - 5.5, front_caption, ha="left", va="top", fontsize=7.0, color="#334155")
    ax.text(0.5 * (v_top[0] + v_top[2]), v_top[1] - 9.0, "俯视图 (Top)", ha="center", va="top", fontsize=7.0, color="#334155")
    ax.text(0.5 * (v_side[0] + v_side[2]), v_side[1] - 5.5, side_caption, ha="center", va="top", fontsize=7.0, color="#334155")

    # 4. Staggered Overall Dimensions synchronized to R11.3 tolerance precision + Primary Datum Indicator A
    dx, dy, dz = spec["bbox_mm"]
    _draw_dim_h(ax, v_front[0], v_front[2], v_front[3], v_front[3] + 8.5, _fmt_dim(dx, target="overall_x"))
    _draw_dim_v(ax, v_front[0], v_front[0] - 8.5, v_front[1], v_front[3], _fmt_dim(dz, target="overall_z"))
    _draw_dim_h(ax, v_side[0], v_side[2], v_side[3], v_side[3] + 8.5, _fmt_dim(dy, target="overall_y"))
    _draw_dim_v(ax, v_top[0], v_top[0] - 8.5, v_top[1], v_top[3], _fmt_dim(dy, target="overall_y"))
    _draw_datum_tag(ax, v_front[2] - max(7.0, (v_front[2] - v_front[0]) * 0.22), v_front[1], "A")

    # 5. Bottom-Mid Zone (x=148..225, y=14..68): DXF Flat Inset / Undercut Inset OR R9.2/R10.2 Untruncated Feature & Hole Coordinate Table
    inset_box = (148.0, 14.0, 225.0, 68.0)
    dxf_segs = _parse_dxf_segments_mm(Path(flat_dxf_path)) if flat_dxf_path else []
    feature_callouts = mfg_dims.get("dimension_callouts") or []
    overflow_feature_lines: list[tuple[str, list[str], str]] = []
    continuation_pages = []
    displayed = {"pocket": set(), "step": set()}

    def record_row(text, tags, kind):
        _record_tol(text)
        if kind in ("hole_group", "hole_coord"):
            annotated_record["sized_hole_tags"].update(tags)
            annotated_record["positioned_hole_tags"].update(tags)
        elif kind in displayed:
            displayed[kind].update(tags)

    # Build untruncated lines covering EVERY hole group, EVERY irregular/non-uniform hole tag, and EVERY pocket
    full_schedule_entries: list[tuple[str, list[str], str]] = []  # (text, tags_covered, kind)
    for hg in hole_groups:
        full_schedule_entries.append((hg["callout"], list(hg.get("tags") or []), "hole_group"))
    for kind, items in (("pocket", pockets_list), ("step", steps_list)):
        full_schedule_entries.extend(_feature_rows(items, mfg_dims["bounds_mm"], kind))
    for fl in (mfg_dims.get("fillets") or []):
        full_schedule_entries.append((fl["callout"], [], "fillet"))
    for ch in (mfg_dims.get("chamfers") or []):
        full_schedule_entries.append((ch["callout"], [], "chamfer"))
    for th in (mfg_dims.get("threads") or []):
        full_schedule_entries.append((th["callout"], [], "thread"))

    # Add explicit compact per-hole coordinate rows for any hole not yet positioned by uniform view dims
    unpos_items = [
        it for it in hole_schedule
        if it["tag"] not in annotated_record["positioned_hole_tags"]
    ]
    if unpos_items:
        # Group compact coordinate lines (2 holes per line) so even 12+ irregular holes fit with ZERO truncation!
        for k in range(0, len(unpos_items), 2):
            pair_its = unpos_items[k:k + 2]
            seg_txts = []
            seg_tags = []
            for it in pair_its:
                p = it["center_2d_mm"]
                dep_s = "通" if it["is_through"] else (f"深{gdt_engine._fmt_num(it['depth_mm'])}" if it.get("depth_mm") is not None else "盲")
                if it.get("recess_wall") and it.get("depth_mm") is not None:
                    dep_s = f"腔壁深{gdt_engine._fmt_num(it['depth_mm'])}"
                d_call = str(it.get("diameter_callout") or f"Ø{gdt_engine._fmt_num(it['diameter_mm'])}")
                seg_txts.append(f"{it['tag']}({it['u_label']}{gdt_engine._fmt_num(p[0])},{it['v_label']}{gdt_engine._fmt_num(p[1])}) {d_call}{dep_s}")
                seg_tags.append(it["tag"])
            full_schedule_entries.append(("；".join(seg_txts), seg_tags, "hole_coord"))

    if dxf_segs:
        ax.add_patch(Rectangle((inset_box[0], inset_box[1]), inset_box[2] - inset_box[0], inset_box[3] - inset_box[1], facecolor="#f8fafc", edgecolor="#64748b", lw=0.7, ls="--"))
        xs_d = [v for s in dxf_segs for v in (s[0], s[2])]
        ys_d = [v for s in dxf_segs for v in (s[1], s[3])]
        d_w = max(max(xs_d) - min(xs_d), 1e-3)
        d_h = max(max(ys_d) - min(ys_d), 1e-3)
        s_in = min((inset_box[2] - inset_box[0] - 12.0) / d_w, (inset_box[3] - inset_box[1] - 16.0) / d_h)
        ox = inset_box[0] + 0.5 * ((inset_box[2] - inset_box[0]) - d_w * s_in)
        oy = inset_box[1] + 5.0 + 0.5 * ((inset_box[3] - inset_box[1] - 12.0) - d_h * s_in)
        for idx_s, (x1, y1, x2, y2) in enumerate(dxf_segs):
            # Inner bend line rendered dashed blue, outer boundary solid dark
            is_inner = (min(x1, x2) > min(xs_d) + 0.5 and max(x1, x2) < max(xs_d) - 0.5) or (min(y1, y2) > min(ys_d) + 0.5 and max(y1, y2) < max(ys_d) - 0.5)
            ax.plot(
                [ox + (x1 - min(xs_d)) * s_in, ox + (x2 - min(xs_d)) * s_in],
                [oy + (y1 - min(ys_d)) * s_in, oy + (y2 - min(ys_d)) * s_in],
                color="#2563eb" if is_inner else "#0f172a",
                lw=0.8 if is_inner else 1.0,
                ls="--" if is_inner else "-",
            )
        ax.text(0.5 * (inset_box[0] + inset_box[2]), inset_box[3] - 3.5, f"钣金 1:1 展开图预览 ({d_w:.2f} × {d_h:.2f} mm)", ha="center", va="top", fontsize=6.5, fontweight="bold", color="#1e3a8a")
        overflow_feature_lines.extend(full_schedule_entries)
    elif spec["detail_views"] and spec["part_type"] == "shaft":
        dv = spec["detail_views"][0]
        ax.add_patch(Rectangle((inset_box[0], inset_box[1]), inset_box[2] - inset_box[0], inset_box[3] - inset_box[1], facecolor="#f8fafc", edgecolor="#64748b", lw=0.7, ls="--"))
        # Draw schematic 5:1 GB/T 6403.5 Form F undercut geometry
        bx, by = inset_box[0] + 10.0, inset_box[1] + 12.0
        pts_u = [(bx, by + 16), (bx + 20, by + 16), (bx + 25, by + 11), (bx + 42, by + 11), (bx + 45, by + 14), (bx + 45, by + 34), (bx + 54, by + 34)]
        ax.plot([p[0] for p in pts_u], [p[1] for p in pts_u], color="#0f172a", lw=1.15)
        ax.plot([bx + 42, bx + 42], [by + 5, by + 36], color="#dc2626", lw=0.5, ls="--")
        ax.text(bx + 32, by + 6.5, "b (越程槽宽)", ha="center", va="center", fontsize=6.0, color="#0f172a")
        ax.text(0.5 * (inset_box[0] + inset_box[2]), inset_box[3] - 3.5, f"局部放大 I (5:1) · GB/T 6403.5 Form {dv.get('form', 'F')}", ha="center", va="top", fontsize=6.5, fontweight="bold", color="#1e3a8a")
        overflow_feature_lines.extend(full_schedule_entries)
    elif full_schedule_entries:
        ax.add_patch(Rectangle((inset_box[0], inset_box[1]), inset_box[2] - inset_box[0], inset_box[3] - inset_box[1], facecolor="#f8fafc", edgecolor="#334155", lw=0.75))
        ax.add_patch(Rectangle((inset_box[0], inset_box[3] - 7.0), inset_box[2] - inset_box[0], 7.0, facecolor="#e2e8f0", edgecolor="#334155", lw=0.75))
        ax.text(inset_box[0] + 2.5, inset_box[3] - 3.5, "孔位与制造特征尺寸表 (mm)", ha="left", va="center", fontsize=6.4, fontweight="bold", color="#0f172a")
        # Dynamically compact typography when there are many entries so ZERO features truncate!
        dense = len(full_schedule_entries) > 4
        f_sz = 4.9 if dense else 5.5
        line_h = 3.6 if dense else 4.3
        wrap_w = 34 if dense else 29
        fy = inset_box[3] - 9.2
        ax.text(inset_box[0] + 2.5, fy, f"外形：{dx:g}×{dy:g}×{dz:g} mm（总孔数 {mfg_dims.get('total_hole_count', 0)} 处）", ha="left", va="top", fontsize=f_sz, fontweight="bold", color="#0f172a")
        fy -= line_h + 0.6
        inset_entries = full_schedule_entries
        if len(full_schedule_entries) > 15:
            overflow_feature_lines.extend(full_schedule_entries)
            ax.text(inset_box[0] + 3, fy, "详见第 2 页尺寸续表", fontsize=8,
                    weight="bold", va="top", color="#1e3a8a")
            for n, (label, items) in enumerate((("孔组", hole_groups), ("盲腔/槽", pockets_list), ("外圆/耳座", steps_list))):
                unit = "组" if n == 0 else "处"
                ax.text(inset_box[0] + 4, fy - 8 - n * 7, f"{label}   {len(items)} {unit}",
                        va="top", fontsize=7, color="#334155")
            inset_entries = []
        for s_line, seg_tags, seg_kind in inset_entries:
            wrapped = [s_line[i:i + wrap_w] for i in range(0, len(s_line), wrap_w)] or [s_line]
            needed_h = len(wrapped) * line_h + 0.6
            if fy - needed_h < inset_box[1] + 1.2:
                # Overflow cleanly to Technical Notes zone instead of silently truncating!
                overflow_feature_lines.append((s_line, seg_tags, seg_kind))
                continue
            for wi, wtxt in enumerate(wrapped):
                ax.text(inset_box[0] + (2.5 if wi == 0 else 4.5), fy, wtxt, ha="left", va="top", fontsize=f_sz, color="#0f172a")
                fy -= line_h
            fy -= 0.6
            record_row(s_line, seg_tags, seg_kind)

    # 6. Right-Top GD&T + GB/T 1800.2 Fits + 3-2-1 Datums Panel (x=268..406, y=178..282)
    gz = layout["zones"]["gdt_zone_mm"]
    ax.add_patch(Rectangle((gz[0], gz[1]), gz[2] - gz[0], gz[3] - gz[1], facecolor="#f8fafc", edgecolor="#334155", lw=0.8))
    ax.add_patch(Rectangle((gz[0], gz[3] - 8.0), gz[2] - gz[0], 8.0, facecolor="#e2e8f0", edgecolor="#334155", lw=0.8))
    gdt_hdr = (
        "公差配合 (GB/T 1800.2) · 3-2-1 基准 · 形位公差 (GD&T)"
        if mfg_conf.get("fits_confirmed")
        else "公差配合与 GD&T（参考建议值 · 需签审确认后生效）"
    )
    ax.text(gz[0] + 3.0, gz[3] - 4.0, gdt_hdr, ha="left", va="center", fontsize=7.0, fontweight="bold", color="#0f172a")

    cur_y = gz[3] - 13.5
    # 3-2-1 Datums summary
    datum_str = "  |  ".join(f"[{d['label']}] {d['feature']}" for d in spec["datums"])
    ax.text(gz[0] + 3.0, cur_y, f"功能基准：{datum_str}", ha="left", va="center", fontsize=6.4, color="#1e293b")
    cur_y -= 7.5

    # GB/T 1800.2 bilateral fits
    if spec["fit_callouts"]:
        fit_hdr = "关键配合尺寸与公差：" if mfg_conf.get("fits_confirmed") else "参考配合建议（未确认，非正式公差）："
        ax.text(gz[0] + 3.0, cur_y, fit_hdr, ha="left", va="center", fontsize=6.5, fontweight="bold", color="#0f172a")
        cur_y -= 5.8
        for fc in spec["fit_callouts"][:4]:
            tag_c = "" if fc.get("confirmed") else " [建议]"
            ax.text(
                gz[0] + 5.0, cur_y,
                f"• {fc['feature']}：{fc['callout']}  [{fc['it_grade']}，Ra {fc.get('ra_um', 1.6):g}]{tag_c}",
                ha="left", va="center", fontsize=6.2, color="#0f172a" if fc.get("confirmed") else "#475569",
            )
            cur_y -= 5.6
        cur_y -= 2.0

    # Boxed GD&T Feature Control Frames (vector-drawn ISO 1101 symbols!)
    gdt_sub = "形位公差框格 (ISO 1101 / GB/T 1182)：" if mfg_conf.get("fits_confirmed") else "参考形位公差建议（未确认）："
    ax.text(gz[0] + 3.0, cur_y, gdt_sub, ha="left", va="center", fontsize=6.5, fontweight="bold", color="#0f172a")
    cur_y -= 8.0
    for gf in spec["gdt_frames"][:4]:
        val_cells = [f"{gf['tolerance_mm']:.3g}", *gf["datums"]]
        w_box = _draw_gdt_fcf_box(ax, gz[0] + 4.0, cur_y, gf["characteristic"], val_cells, h=5.8)
        ax.text(gz[0] + 6.5 + w_box, cur_y + 2.9, f"{gf['name_zh']} → {gf['target']}", ha="left", va="center", fontsize=6.3, color="#1e293b")
        cur_y -= 7.8

    # 7. Right-Mid Technical Requirements Box (x=268..406, y=72..174)
    nz = layout["zones"]["notes_zone_mm"]
    ax.add_patch(Rectangle((nz[0], nz[1]), nz[2] - nz[0], nz[3] - nz[1], facecolor="#ffffff", edgecolor="#334155", lw=0.8))
    ax.add_patch(Rectangle((nz[0], nz[3] - 8.0), nz[2] - nz[0], 8.0, facecolor="#e2e8f0", edgecolor="#334155", lw=0.8))
    notes_hdr = "技术要求 (SHOP-FLOOR TECHNICAL REQUIREMENTS)" if formal_allowed else "技术要求（草案 · 含待确认制造项）"
    ax.text(nz[0] + 3.0, nz[3] - 4.0, notes_hdr, ha="left", va="center", fontsize=7.2, fontweight="bold", color="#0f172a")
    ty_note = nz[3] - 12.0
    notes_all = list(spec["tech_notes"])
    # Render overflow manufacturing feature rows seamlessly in Technical Requirements zone (zero silent truncation!)
    note_font = 5.6 if len(overflow_feature_lines) >= 3 else 6.3
    note_step = 4.6 if len(overflow_feature_lines) >= 3 else 5.5
    note_wrap = 52 if len(overflow_feature_lines) >= 3 else 45
    for line in notes_all:
        chunks = [line[i:i + note_wrap] for i in range(0, len(line), note_wrap)] or [line]
        for ch_i, ch in enumerate(chunks):
            if ty_note < nz[1] + 3.5:
                break
            ax.text(nz[0] + (3.0 if ch_i == 0 else 6.5), ty_note, ch, ha="left", va="top", fontsize=note_font, color="#0f172a")
            ty_note -= note_step
        ty_note -= 1.0
    pending = []
    for text, tags, kind in overflow_feature_lines:
        if len(overflow_feature_lines) > 15:
            pending.append((text, tags, kind))
            continue
        line = f"附表：{text}"
        chunks = [line[i:i + note_wrap] for i in range(0, len(line), note_wrap)]
        if ty_note - len(chunks) * note_step < nz[1] + 2.0:
            pending.append((text, tags, kind))
            continue
        for ch_i, ch in enumerate(chunks):
            ax.text(nz[0] + (3.0 if ch_i == 0 else 6.5), ty_note, ch, ha="left", va="top", fontsize=note_font, color="#1e3a8a")
            ty_note -= note_step
        ty_note -= 0.8
        record_row(text, tags, kind)

    if pending:
        ax.text(nz[2] - 3, nz[3] - 4, "尺寸续表见第 2 页", ha="right", va="center",
                fontsize=6.5, color="#1e3a8a")
        continuation_pages = _render_continuation(plt, spec, pending, record_row)

    annotated_record["annotated_pocket_count"] = len(displayed["pocket"])
    annotated_record["annotated_step_count"] = len(displayed["step"])

    # R10.2 Output Drawing Dimension Completeness Audit
    drawing_completeness = gdt_engine.audit_production_drawing_completeness(mfg_dims, annotated_record, spec)
    spec["drawing_completeness"] = drawing_completeness
    if not drawing_completeness["complete"]:
        ax.text(
            29.0, 275.5,
            f"【尺寸完整性提醒：覆盖率 {drawing_completeness['coverage_pct']:.1f}% · {drawing_completeness['issues'][0][:54]}】",
            ha="left", va="center", fontsize=6.4, fontweight="bold", color="#b91c1c",
        )

    # 8. Bottom-Right GB/T 10609.1 Title Block (x=230..410, y=10..66)
    tb = layout["zones"]["title_block_mm"]
    ax.add_patch(Rectangle((tb[0], tb[1]), tb[2] - tb[0], tb[3] - tb[1], facecolor="#ffffff", edgecolor="#0f172a", lw=1.2))
    # Horizontal dividers
    for yy in (24.0, 38.0, 52.0):
        ax.plot([tb[0], tb[2]], [yy, yy], color="#0f172a", lw=0.7)
    # Vertical dividers
    for xx in (280.0, 345.0):
        ax.plot([xx, xx], [tb[1], tb[3]], color="#0f172a", lw=0.7)

    # Row 1 (top, y=52..66)
    ax.text(233.0, 62.5, "设计 / Designer", fontsize=5.8, color="#475569")
    ax.text(255.0, 56.5, spec["designer"], ha="center", va="center", fontsize=7.0, fontweight="bold")
    ax.text(283.0, 62.5, "零件名称 / Part Name", fontsize=5.8, color="#475569")
    pname_disp = spec["part_name"][:32]
    ax.text(312.5, 56.5, pname_disp, ha="center", va="center", fontsize=6.4 if len(pname_disp) > 18 else 7.2, fontweight="bold")
    ax.text(348.0, 62.5, "图号 / Drawing No.", fontsize=5.8, color="#475569")
    dno_disp = spec["drawing_no"][:28]
    ax.text(377.5, 56.5, dno_disp, ha="center", va="center", fontsize=6.8 if len(dno_disp) > 18 else 7.4, fontweight="bold", color="#1e3a8a")

    # Row 2 (y=38..52)
    ax.text(233.0, 48.5, "比例 / Scale", fontsize=5.8, color="#475569")
    ax.text(255.0, 42.5, layout["scale_label"], ha="center", va="center", fontsize=7.4, fontweight="bold")
    ax.text(283.0, 48.5, "材料 / Material", fontsize=5.8, color="#475569")
    mat_disp = spec["material"][:32]
    ax.text(312.5, 42.5, mat_disp, ha="center", va="center", fontsize=6.3 if len(mat_disp) > 18 else 7.0, fontweight="bold", color="#0f172a" if mfg_conf.get("material_confirmed") else "#b91c1c")
    ax.text(348.0, 48.5, "重量 / Mass", fontsize=5.8, color="#475569")
    mass_txt = f"{spec['mass_kg']:.4f} kg" if spec["mass_kg"] is not None else "待确认材料"
    ax.text(377.5, 42.5, mass_txt, ha="center", va="center", fontsize=7.2, fontweight="bold")

    # Row 3 (y=24..38)
    ax.text(233.0, 34.5, "视角 / Proj.", fontsize=5.8, color="#475569")
    _draw_first_angle_symbol(ax, 256.0, 29.0)
    ax.text(283.0, 34.5, "未注公差 / Gen. Tol.", fontsize=5.8, color="#475569")
    ax.text(312.5, 28.5, spec["general_tolerance"], ha="center", va="center", fontsize=6.6, color="#0f172a" if mfg_conf.get("general_tolerance_confirmed") else "#b91c1c")
    ax.text(348.0, 34.5, "版本 / Rev.", fontsize=5.8, color="#475569")
    ax.text(377.5, 28.5, f"{spec['revision']}  (A3 · 第 1 页)", ha="center", va="center", fontsize=7.0)

    # Row 4 (bottom, y=10..24)
    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    ax.text(255.0, 17.0, "AIMR 智造图库 v4.6", ha="center", va="center", fontsize=7.0, fontweight="bold", color="#0f172a")
    ax.text(312.5, 17.0, f"工艺：{spec['part_type'].upper()}" + ("" if formal_allowed else " [待确认]"), ha="center", va="center", fontsize=6.6, color="#334155" if formal_allowed else "#b91c1c")
    ax.text(377.5, 17.0, f"日期：{date_str}", ha="center", va="center", fontsize=6.8, color="#334155")

    # Save crisp vector PDF (+ optional PNG preview)
    from matplotlib.backends.backend_pdf import PdfPages
    png_pages = []
    with PdfPages(pdf_path) as pdf:
        for number, sheet in enumerate([fig, *continuation_pages], 1):
            pdf.savefig(sheet)
            if render_png_preview:
                preview = png_path if number == 1 else png_path.with_name(f"{png_path.stem}_p{number}.png")
                sheet.savefig(preview, format="png", dpi=160)
                png_pages.append(str(preview))
            plt.close(sheet)

    # 9. v4.6.0 Export Editable Layered AutoCAD DXF R12 (OUTLINE / CENTER / SECTION / DIM / GDT / TEXT / BORDER)
    dxf_info: dict[str, Any] | None = None
    dxf_ver: dict[str, Any] | None = None
    if dxf_writer is not None:
        if wire is not None and wire["polylines"]:
            for poly in wire["polylines"]:
                dxf_writer.add_polyline([(v_front[0] + (pt[0] - xmin) * scale, v_front[1] + (pt[2] - zmin) * scale) for pt in poly], layer="OUTLINE")
                dxf_writer.add_polyline([(v_top[0] + (pt[0] - xmin) * scale, v_top[1] + (pt[1] - ymin) * scale) for pt in poly], layer="OUTLINE")
                dxf_writer.add_polyline([(v_side[0] + (pt[1] - ymin) * scale, v_side[1] + (pt[2] - zmin) * scale) for pt in poly], layer="OUTLINE")
        else:
            for vb in (v_front, v_top, v_side):
                dxf_writer.add_rect(vb[0], vb[1], vb[2] - vb[0], vb[3] - vb[1], layer="OUTLINE")
        for vb in (v_front, v_top, v_side):
            cx_v = 0.5 * (vb[0] + vb[2])
            cy_v = 0.5 * (vb[1] + vb[3])
            dxf_writer.add_line(vb[0] - 4.0, cy_v, vb[2] + 4.0, cy_v, layer="CENTER")
            dxf_writer.add_line(cx_v, vb[1] - 4.0, cx_v, vb[3] + 4.0, layer="CENTER")
        for hg in z_groups:
            r_px = max(1.8, 0.5 * float(hg["diameter_mm"]) * scale + 1.2)
            for pt in hg.get("centers_2d_mm") or []:
                hx = v_top[0] + (float(pt[0]) - xmin) * scale
                hy = v_top[1] + (float(pt[1]) - ymin) * scale
                dxf_writer.add_line(hx - r_px, hy, hx + r_px, hy, layer="CENTER")
                dxf_writer.add_line(hx, hy - r_px, hx, hy + r_px, layer="CENTER")
        for hg in y_groups:
            r_px = max(1.8, 0.5 * float(hg["diameter_mm"]) * scale + 1.2)
            for pt in hg.get("centers_2d_mm") or []:
                hx = v_front[0] + (float(pt[0]) - xmin) * scale
                hz = v_front[1] + (float(pt[1]) - zmin) * scale
                dxf_writer.add_line(hx - r_px, hz, hx + r_px, hz, layer="CENTER")
                dxf_writer.add_line(hx, hz - r_px, hx, hz + r_px, layer="CENTER")
        for hg in x_groups:
            r_px = max(1.8, 0.5 * float(hg["diameter_mm"]) * scale + 1.2)
            for pt in hg.get("centers_2d_mm") or []:
                hy = v_side[0] + (float(pt[0]) - ymin) * scale
                hz = v_side[1] + (float(pt[1]) - zmin) * scale
                dxf_writer.add_line(hy - r_px, hz, hy + r_px, hz, layer="CENTER")
                dxf_writer.add_line(hy, hz - r_px, hy, hz + r_px, layer="CENTER")

        # Overall & primary hole-group dimensions + leaders
        dxf_writer.add_dim_h(v_front[0], v_front[2], v_front[3], v_front[3] + 8.5, _fmt_dim(dx, target="overall_x"))
        dxf_writer.add_dim_v(v_front[0], v_front[0] - 8.5, v_front[1], v_front[3], _fmt_dim(dz, target="overall_z"))
        dxf_writer.add_dim_h(v_side[0], v_side[2], v_side[3], v_side[3] + 8.5, _fmt_dim(dy, target="overall_y"))
        dxf_writer.add_dim_v(v_top[0], v_top[0] - 8.5, v_top[1], v_top[3], _fmt_dim(dy, target="overall_y"))
        for gi, hg in enumerate(z_groups[:4]):
            pts_g = hg.get("centers_2d_mm") or []
            if pts_g:
                tp = pts_g[0]
                dxf_writer.add_leader(
                    v_top[0] + (float(tp[0]) - xmin) * scale,
                    v_top[1] + (float(tp[1]) - ymin) * scale,
                    min(v_top[2] + 8.0, 208.0),
                    max(18.0, v_top[3] + 10.0 - gi * 6.0),
                    hg["short_callout"],
                    layer="DIM",
                )
        dxf_writer.add_text(v_front[0], v_front[1] - 7.5, front_caption, height=2.5, layer="TEXT")
        dxf_writer.add_text(v_top[0], v_top[1] - 10.5, "Top View", height=2.5, layer="TEXT")
        dxf_writer.add_text(v_side[0], v_side[1] - 7.5, side_caption, height=2.5, layer="TEXT")

        # GD&T, technical notes & feature schedule panels
        dxf_writer.add_rect(gz[0], gz[1], gz[2] - gz[0], gz[3] - gz[1], layer="GDT")
        dxf_y = gz[3] - 10.0
        for gf in spec["gdt_frames"][:4]:
            dxf_writer.add_text(gz[0] + 4.0, dxf_y, f"[{gf['characteristic']}] {gf['tolerance_mm']:.3g} {' '.join(gf['datums'])} -> {gf['target']}", height=2.1, layer="GDT")
            dxf_y -= 6.5
        dxf_writer.add_rect(nz[0], nz[1], nz[2] - nz[0], nz[3] - nz[1], layer="BORDER")
        ny = nz[3] - 10.0
        for line in list(spec["tech_notes"])[:10]:
            if ny < nz[1] + 5.0:
                break
            dxf_writer.add_text(nz[0] + 3.0, ny, line[:62], height=2.0, layer="TEXT")
            ny -= 5.5
        if continuation_pages:
            dxf_writer.add_text(nz[0] + 3.0, ny, "See PDF schedule, sheet 2 onwards", height=2.0, layer="DIM")
            ny -= 5.0
        for s_line, _, _ in full_schedule_entries[:8]:
            if ny < nz[1] + 5.0:
                break
            dxf_writer.add_text(nz[0] + 3.0, ny, f"FEAT: {s_line[:56]}", height=1.9, layer="DIM")
            ny -= 5.0

        dxf_writer.add_gb_title_block(
            designer=spec["designer"],
            part_name=spec["part_name"],
            drawing_no=spec["drawing_no"],
            scale_label=layout["scale_label"],
            material=spec["material"],
            mass_text=mass_txt,
            general_tolerance=spec["general_tolerance"],
            revision=spec["revision"],
            process_label=spec["part_type"].upper(),
            date_str=date_str,
        )
        dxf_info = dxf_writer.save(dxf_path)
        dxf_ver = dxf_drawing.verify_dxf_drawing(dxf_path)

    sec_receipt = {
        "enabled": bool(sec_data.get("enabled")),
        "placement": sec_placement,
        "plane": sec_data.get("plane"),
        "cut_axis": sec_data.get("cut_axis"),
        "cut_coord_mm": sec_data.get("cut_coord_mm"),
        "plane_label": sec_data.get("plane_label"),
        "section_area_mm2": sec_data.get("section_area_mm2"),
        "face_count": sec_data.get("face_count", 0),
        "contour_count": sec_data.get("contour_count", 0),
        "hatch_count": sec_data.get("hatch_count", 0),
        "reason": sec_data.get("reason") if not sec_data.get("enabled") else None,
    }

    receipt = {
        "engine": "aimr_vector_pdf+dxf_v4.6",
        "drawing_id": drw_id,
        "generated_at": _utc_now(),
        "sw_solver_calls": 0,
        "pdf_path": str(pdf_path),
        "pdf_bytes": pdf_path.stat().st_size,
        "pdf_sha256": _sha256_file(pdf_path),
        "dxf_path": dxf_info["dxf_path"] if dxf_info else None,
        "dxf_bytes": dxf_info["dxf_bytes"] if dxf_info else 0,
        "dxf_sha256": dxf_info["dxf_sha256"] if dxf_info else None,
        "dxf_download_url": f"/api/workbench/production-drawings/{drw_id}/dxf" if dxf_info else None,
        "dxf_verification": dxf_ver,
        "section_view": sec_receipt,
        "png_path": str(png_path) if png_path.is_file() else None,
        "png_pages": png_pages,
        "page_count": 1 + len(continuation_pages),
        "download_url": f"/api/workbench/production-drawings/{drw_id}/pdf",
        "step_wireframe_edges": wire["edge_count"] if wire else 0,
        "manufacturing_confirmation": mfg_conf,
        "manufacturing_dimensions": mfg_dims,
        "drawing_completeness": drawing_completeness,
        "layout": layout,
        "spec": spec,
    }
    (target_dir / "DRAWING_RECEIPT.json").write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return receipt


def get_production_drawing_pdf(drawing_id: str, *, project_root: Path | None = None) -> Path:
    """Safely locate a generated production PDF drawing by strict drawing_id."""
    did = str(drawing_id or "").strip()
    if not _DRW_ID_RE.match(did):
        raise ValueError(f"非法工程图编号：{drawing_id!r}")
    root = Path(project_root or PROJECT_ROOT).resolve()
    base = (app_paths.get_output_root(root) / "production_drawings").resolve()
    ddir = (base / did).resolve()
    if not ddir.is_dir() or not ddir.is_relative_to(base):
        raise FileNotFoundError(f"未找到生产工程图：{did}")
    pdfs = sorted(ddir.glob("*.pdf"))
    if not pdfs:
        raise FileNotFoundError(f"生产工程图 PDF 缺失：{did}")
    return pdfs[0]


def get_production_drawing_dxf(drawing_id: str, *, project_root: Path | None = None) -> Path:
    """Safely locate an editable 2D CAD DXF drawing by strict drawing_id."""
    did = str(drawing_id or "").strip()
    if not _DRW_ID_RE.match(did):
        raise ValueError(f"非法工程图编号：{drawing_id!r}")
    root = Path(project_root or PROJECT_ROOT).resolve()
    base = (app_paths.get_output_root(root) / "production_drawings").resolve()
    ddir = (base / did).resolve()
    if not ddir.is_dir() or not ddir.is_relative_to(base):
        raise FileNotFoundError(f"未找到生产工程图：{did}")
    dxfs = sorted(ddir.glob("*.dxf"))
    if not dxfs:
        raise FileNotFoundError(f"生产工程图 DXF 缺失：{did}")
    return dxfs[0]


# ===========================================================================
# 2b. Zero-COM GB/T A3 Multi-Part Assembly Drawing (PDF + Editable CAD DXF)
# ===========================================================================
def _project_iso_point(x: float, y: float, z: float) -> tuple[float, float]:
    """Standard isometric 2D projection of a 3D point (mm)."""
    c30 = math.cos(math.radians(30.0))
    s30 = math.sin(math.radians(30.0))
    return ((x - y) * c30, z + (x + y) * s30 * 0.5)


def render_assembly_drawing_pdf(
    *,
    assembly_name: str,
    drawing_no: str = "",
    assembly_id: str | None = None,
    assembly_report_path: str | Path | None = None,
    assembly_step_path: str | Path | None = None,
    parts: list[dict[str, Any]] | None = None,
    mate_report: list[dict[str, Any]] | None = None,
    interference_summary: dict[str, Any] | None = None,
    revision: str = "Rev.A",
    designer: str = "AIMR-v4.6",
    explosion_factor: float = 0.45,
    export_dxf: bool = True,
    out_dir: str | Path | None = None,
    render_png_preview: bool = True,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Generate a real GB/T A3 Assembly Drawing PDF + Editable Layered CAD DXF with balloons & BOM (zero COM)."""
    plt = _configure_cjk_matplotlib()
    from matplotlib.patches import Circle, Rectangle

    root = Path(project_root or PROJECT_ROOT).resolve()
    out_root = app_paths.get_output_root(root, create=True).resolve()

    # Load from an existing occ_assembly directory / custom out_dir / assembly_report_path
    asm_manifest: dict[str, Any] = {}
    asm_step: Path | None = Path(assembly_step_path).resolve() if assembly_step_path else None
    part_rows: list[dict[str, Any]] = list(parts or [])
    mates: list[dict[str, Any]] = list(mate_report or [])
    interf: dict[str, Any] = dict(interference_summary or {})
    mesh_parts: list[dict[str, Any]] = []

    adir: Path | None = None
    mfile: Path | None = None
    if assembly_report_path:
        rp = Path(assembly_report_path).resolve()
        if not rp.is_file():
            raise FileNotFoundError(f"装配报告文件不存在：{assembly_report_path}")
        mfile = rp
        adir = rp.parent
    elif assembly_id:
        aid = str(assembly_id).strip()
        if not _DRW_ID_RE.match(aid):
            raise ValueError(f"非法装配编号：{assembly_id!r}")
        default_dir = (out_root / "occ_assemblies" / aid).resolve()
        if default_dir.is_dir() and default_dir.is_relative_to((out_root / "occ_assemblies").resolve()):
            adir = default_dir
        elif asm_step is not None and (asm_step.parent / "assembly_report.json").is_file():
            adir = asm_step.parent
        else:
            # Search custom out_dir / user workspace subdirs for matching assembly_id
            search_roots = [out_root]
            user_ws = app_paths.get_user_workspace(root)
            if user_ws is not None and user_ws.is_dir() and user_ws not in search_roots:
                search_roots.append(user_ws)
            for sroot in search_roots:
                if adir is not None:
                    break
                for cand_r in sroot.rglob("assembly_report.json"):
                    try:
                        rel_depth = len(cand_r.relative_to(sroot).parts)
                    except ValueError:
                        continue
                    if rel_depth > 5:
                        continue
                    try:
                        meta = json.loads(cand_r.read_text(encoding="utf-8"))
                    except Exception:
                        continue
                    if str(meta.get("assembly_id") or "").strip() == aid:
                        adir = cand_r.parent
                        mfile = cand_r
                        asm_manifest = meta
                        break
        if adir is None:
            raise FileNotFoundError(f"未找到开源装配体：{aid}")
    elif asm_step is not None and (asm_step.parent / "assembly_report.json").is_file():
        adir = asm_step.parent

    if adir is not None:
        if mfile is None:
            mfile = adir / "assembly_report.json"
            if not mfile.is_file():
                mfile = adir / "assembly_manifest.json"
        if not asm_manifest and mfile.is_file():
            asm_manifest = json.loads(mfile.read_text(encoding="utf-8"))
        mesh_cands = sorted(adir.glob("*.assembly.mesh.json")) or ([adir / "assembly_mesh.json"] if (adir / "assembly_mesh.json").is_file() else [])
        if mesh_cands:
            try:
                mesh_parts = list((json.loads(mesh_cands[0].read_text(encoding="utf-8")) or {}).get("parts") or [])
            except Exception:
                mesh_parts = []
        if not part_rows:
            part_rows = list(asm_manifest.get("parts") or [])
        if not mates:
            mates = list(asm_manifest.get("mate_report") or [])
        if not interf:
            interf = {
                "overall_status": asm_manifest.get("overall_status") or asm_manifest.get("interference_status") or "UNKNOWN",
                "interference_status": asm_manifest.get("interference_status") or "UNKNOWN",
                "motion_status": asm_manifest.get("motion_status") or "NOT_RUN",
                "interference_count": int(asm_manifest.get("interference_count") or len(asm_manifest.get("interferences") or [])),
                "thread_engagement_count": int(asm_manifest.get("thread_engagement_count") or len(asm_manifest.get("thread_engagements") or [])),
            }
        if asm_step is None:
            stps = sorted(adir.glob("*.step"))
            if stps:
                asm_step = stps[0]
        if not assembly_name or (assembly_id and assembly_name == str(assembly_id).strip()):
            assembly_name = str(asm_manifest.get("assembly_name") or assembly_id or "AIMR_Assembly")

    if not part_rows and asm_step is None:
        raise ValueError("生成装配工程图至少需要提供 assembly_id、assembly_step_path 或非空 parts 列表。")

    drw_id = f"ASMDRW_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{uuid4().hex[:6]}"
    target_dir = Path(out_dir).resolve() if out_dir else (out_root / "production_drawings" / drw_id).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    safe_dno = _safe_slug(drawing_no or f"{assembly_name}_ASM", "AIMR_ASM")
    pdf_path = target_dir / f"{safe_dno}.pdf"
    png_path = target_dir / f"{safe_dno}.png"
    dxf_path = target_dir / f"{safe_dno}.dxf"

    # Extract real assembly 3D wireframe (and per-part edges from mesh_parts when available!)
    wire = extract_step_wireframe(asm_step, samples_per_edge=12) if (asm_step is not None and asm_step.is_file()) else None
    if wire is not None:
        bounds_w = list(wire["bounds_mm"])
        bbox_mm = list(wire["bbox_mm"])
    elif part_rows and all(isinstance(r.get("bbox_bounds"), list) and len(r["bbox_bounds"]) == 6 for r in part_rows):
        bounds_w = [
            min(float(r["bbox_bounds"][0]) for r in part_rows),
            min(float(r["bbox_bounds"][1]) for r in part_rows),
            min(float(r["bbox_bounds"][2]) for r in part_rows),
            max(float(r["bbox_bounds"][3]) for r in part_rows),
            max(float(r["bbox_bounds"][4]) for r in part_rows),
            max(float(r["bbox_bounds"][5]) for r in part_rows),
        ]
        bbox_mm = [round(bounds_w[3] - bounds_w[0], 3), round(bounds_w[4] - bounds_w[1], 3), round(bounds_w[5] - bounds_w[2], 3)]
    else:
        bounds_w = [0.0, 0.0, 0.0, 120.0, 80.0, 80.0]
        bbox_mm = [120.0, 80.0, 80.0]

    xmin, ymin, zmin, xmax, ymax, zmax = (float(v) for v in bounds_w)
    dx, dy, dz = max(xmax - xmin, 1.0), max(ymax - ymin, 1.0), max(zmax - zmin, 1.0)

    # Deduplicate identical parts into GB/T 10609.2 BOM rows (preserving item numbers & representative centroid)
    _INST_SUFFIX_RE = re.compile(
        r"(?:\s+#\d+|\s*[-_]\s*#?\d+|\s*\(\s*(?:#?\d+|(?:input|output|front|rear|left|right|top|bottom|upper|lower|in|out|side)?\s*[+-]?[xyz]?|(?:input|output|front|rear|left|right|top|bottom|upper|lower))\s*\))$",
        re.IGNORECASE,
    )
    _CODE_PREFIX_RE = re.compile(r"^([A-Z]{2,8}[-_]\d{1,4}[A-Z]?)\s+(.+)$")

    def _canonicalize_bom_entry(rec: dict[str, Any], idx_p: int) -> tuple[tuple[Any, ...], str, str | None]:
        raw_name = str(rec.get("name") or rec.get("id") or f"Part_{idx_p + 1}").strip()
        mat_s = str(rec.get("material") or "待确认").strip()
        explicit_code = str(rec.get("drawing_no") or rec.get("sku") or "").strip() or None
        clean_name = raw_name
        while True:
            stripped = _INST_SUFFIX_RE.sub("", clean_name).strip()
            if not stripped or stripped == clean_name:
                break
            clean_name = stripped

        derived_code = explicit_code
        display_name = clean_name
        m_code = _CODE_PREFIX_RE.match(clean_name)
        if m_code and not derived_code:
            derived_code = m_code.group(1).strip()
            display_name = m_code.group(2).strip() or clean_name
        elif m_code and derived_code == m_code.group(1).strip():
            display_name = m_code.group(2).strip() or clean_name

        step_ref = str(rec.get("source_step_file") or rec.get("step_path") or "").strip()
        is_inline_tmp = bool(step_ref) and ("/_parts/" in step_ref.replace("\\", "/").lower())
        if explicit_code:
            gkey: tuple[Any, ...] = ("code", explicit_code.lower(), mat_s.lower())
        elif step_ref and not is_inline_tmp:
            gkey = ("step", Path(step_ref).name.lower(), step_ref.replace("\\", "/").lower(), mat_s.lower())
        else:
            m_val_k = rec.get("mass_kg") if rec.get("mass_kg") is not None else rec.get("unit_mass_kg")
            mass_bucket = round(float(m_val_k), 3) if isinstance(m_val_k, (int, float)) else None
            gkey = ("name", (derived_code or "").lower(), display_name.lower(), mat_s.lower(), mass_bucket)
        return gkey, display_name, derived_code

    bom_rows: list[dict[str, Any]] = []
    bom_key_map: dict[tuple[Any, ...], int] = {}
    part_item_no: list[int] = []
    for idx_p, rec in enumerate(part_rows):
        mat = str(rec.get("material") or "待确认")
        qty_p = max(1, int(rec.get("qty") or 1))
        m_val = rec.get("mass_kg") if rec.get("mass_kg") is not None else rec.get("unit_mass_kg")
        unit_m = float(m_val) if isinstance(m_val, (int, float)) else None
        key, display_name, derived_code = _canonicalize_bom_entry(rec, idx_p)
        if key in bom_key_map:
            bi = bom_key_map[key]
            bom_rows[bi]["qty"] += qty_p
            if unit_m is not None:
                bom_rows[bi]["total_mass_kg"] = round((bom_rows[bi]["total_mass_kg"] or 0.0) + unit_m * qty_p, 4)
            part_item_no.append(bom_rows[bi]["item_no"])
        else:
            ino = len(bom_rows) + 1
            bom_key_map[key] = len(bom_rows)
            bom_rows.append({
                "item_no": ino,
                "drawing_no": derived_code or f"P{ino:02d}",
                "name": display_name,
                "qty": qty_p,
                "material": mat,
                "unit_mass_kg": round(unit_m, 4) if unit_m is not None else None,
                "total_mass_kg": round(unit_m * qty_p, 4) if unit_m is not None else None,
                "role": str(rec.get("role") or ""),
                "centroid_mm": rec.get("centroid_mm"),
                "bbox_bounds": rec.get("bbox_bounds"),
                "color": rec.get("color") or "#1e293b",
            })
            part_item_no.append(ino)

    total_mass = sum(float(r["total_mass_kg"]) for r in bom_rows if isinstance(r.get("total_mass_kg"), (int, float)))
    has_unconf_mat = any(not r.get("material") or "待确认" in str(r.get("material")) for r in bom_rows)

    fig = plt.figure(figsize=(420.0 / 25.4, 297.0 / 25.4), dpi=180)
    ax = fig.add_axes([0.0, 0.0, 1.0, 1.0])
    ax.set_xlim(0.0, 420.0)
    ax.set_ylim(0.0, 297.0)
    ax.set_aspect("equal")
    ax.axis("off")

    dxf_writer = dxf_drawing.DxfDrawingWriter(420.0, 297.0) if export_dxf else None
    if dxf_writer is not None:
        dxf_writer.add_a3_border()

    # 1. A3 Outer & Inner Border
    ax.add_patch(Rectangle((0.0, 0.0), 420.0, 297.0, facecolor="#ffffff", edgecolor="#cbd5e1", lw=0.5))
    ax.add_patch(Rectangle((25.0, 10.0), 385.0, 277.0, facecolor="none", edgecolor="#0f172a", lw=1.4))
    for zx in (121.25, 217.5, 313.75):
        ax.plot([zx, zx], [10.0, 13.0], color="#475569", lw=0.6)
        ax.plot([zx, zx], [284.0, 287.0], color="#475569", lw=0.6)
    for zy in (102.3, 194.6):
        ax.plot([25.0, 28.0], [zy, zy], color="#475569", lw=0.6)
        ax.plot([407.0, 410.0], [zy, zy], color="#475569", lw=0.6)

    # Top status banner
    ov_status = str(interf.get("overall_status") or "CHECKED")
    ov_color = "#047857" if ov_status == "CLEARANCE_OK" else ("#b91c1c" if "CLASH" in ov_status or "INTERFERENCE" in ov_status else "#b45309")
    ax.text(
        29.0, 281.5,
        f"装配总图 (GB/T 10609.2) · {assembly_name} · 总件数 {sum(r['qty'] for r in bom_rows)} ({len(bom_rows)} 种) · 检验状态：{ov_status}",
        ha="left", va="center", fontsize=7.2, fontweight="bold", color=ov_color,
    )

    # 2. Left-Top Assembled Front View (X, Z) inside x=[38, 208], y=[164, 266]
    front_zone = (38.0, 164.0, 208.0, 266.0)
    sc_f = min((front_zone[2] - front_zone[0] - 24.0) / dx, (front_zone[3] - front_zone[1] - 22.0) / dz)
    std_scales = (2.0, 1.0, 0.5, 0.4, 0.25, 0.2, 0.1, 0.05)
    sc_f = next((s for s in std_scales if s <= sc_f + 1e-9), 0.05)
    scale_label = f"{int(sc_f)}:1" if sc_f >= 1.0 else f"1:{round(1.0 / sc_f):g}"
    fw, fh = dx * sc_f, dz * sc_f
    fx0 = front_zone[0] + 0.5 * ((front_zone[2] - front_zone[0]) - fw)
    fy0 = front_zone[1] + 0.5 * ((front_zone[3] - front_zone[1]) - fh)
    v_front = (fx0, fy0, fx0 + fw, fy0 + fh)

    if wire is not None and wire["polylines"]:
        for poly in wire["polylines"]:
            xs_p = [v_front[0] + (pt[0] - xmin) * sc_f for pt in poly]
            zs_p = [v_front[1] + (pt[2] - zmin) * sc_f for pt in poly]
            ax.plot(xs_p, zs_p, color="#0f172a", lw=0.65)
            if dxf_writer is not None:
                dxf_writer.add_polyline(list(zip(xs_p, zs_p)), layer="OUTLINE")
    else:
        for r in bom_rows:
            bb = r.get("bbox_bounds")
            if isinstance(bb, list) and len(bb) == 6:
                rx = v_front[0] + (bb[0] - xmin) * sc_f
                rz = v_front[1] + (bb[2] - zmin) * sc_f
                rw = max(1.0, (bb[3] - bb[0]) * sc_f)
                rh = max(1.0, (bb[5] - bb[2]) * sc_f)
                ax.add_patch(Rectangle((rx, rz), rw, rh, facecolor="#f1f5f9", edgecolor="#0f172a", lw=0.8))
                if dxf_writer is not None:
                    dxf_writer.add_rect(rx, rz, rw, rh, layer="OUTLINE")
        if not any(r.get("bbox_bounds") for r in bom_rows):
            ax.add_patch(Rectangle((v_front[0], v_front[1]), fw, fh, facecolor="#f8fafc", edgecolor="#0f172a", lw=0.9))
            if dxf_writer is not None:
                dxf_writer.add_rect(v_front[0], v_front[1], fw, fh, layer="OUTLINE")

    # Overall assembly dimensions on Front View
    _draw_dim_h(ax, v_front[0], v_front[2], v_front[3], v_front[3] + 7.5, f"{dx:.1f}")
    _draw_dim_v(ax, v_front[0], v_front[0] - 7.5, v_front[1], v_front[3], f"{dz:.1f}")
    ax.text(0.5 * (v_front[0] + v_front[2]), v_front[1] - 5.0, f"总装主视图 (Front · {scale_label})", ha="center", va="top", fontsize=6.8, color="#334155")
    if dxf_writer is not None:
        dxf_writer.add_dim_h(v_front[0], v_front[2], v_front[3], v_front[3] + 7.5, f"{dx:.1f}")
        dxf_writer.add_dim_v(v_front[0], v_front[0] - 7.5, v_front[1], v_front[3], f"{dz:.1f}")
        dxf_writer.add_text(v_front[0], v_front[1] - 7.0, f"Assembly Front ({scale_label})", height=2.4, layer="TEXT")

    # 3. Left-Bottom Exploded Isometric View + Circular Balloon Callouts (x=[34, 218], y=[22, 148])
    iso_zone = (34.0, 22.0, 218.0, 148.0)
    ax.add_patch(Rectangle((iso_zone[0], iso_zone[1]), iso_zone[2] - iso_zone[0], iso_zone[3] - iso_zone[1], facecolor="#f8fafc", edgecolor="#cbd5e1", lw=0.7, ls="--"))
    exp_f = max(0.0, min(1.0, float(explosion_factor)))

    # Project exploded per-part edges (if mesh_parts present) or assembly wireframe in ISO
    iso_raw_segs: list[tuple[str, float, float, float, float]] = []
    iso_anchors: dict[int, tuple[float, float]] = {}  # item_no -> (ix, iy)
    all_iu: list[float] = []
    all_iv: list[float] = []

    if mesh_parts:
        for mp_idx, mp in enumerate(mesh_parts):
            ev = mp.get("explode_vector") if isinstance(mp.get("explode_vector"), list) and len(mp["explode_vector"]) >= 3 else [0.0, 0.0, 0.0]
            ox, oy, oz = float(ev[0]) * exp_f, float(ev[1]) * exp_f, float(ev[2]) * exp_f
            raw_clr = mp.get("color")
            if isinstance(raw_clr, (list, tuple)) and len(raw_clr) >= 3:
                try:
                    rgb = [max(0.0, min(0.75, float(c) * 0.78)) for c in raw_clr[:3]]
                    clr: Any = tuple(rgb)
                except Exception:
                    clr = "#1e293b"
            elif isinstance(raw_clr, str) and raw_clr.startswith("#"):
                clr = raw_clr
            else:
                clr = "#1e293b"
            # Sample edges (cap per part so huge 24-part assemblies render fast & crisp!)
            edges = mp.get("edges") or []
            stride = max(1, (len(edges) // 6) // 240)
            for k in range(0, len(edges) - 5, 6 * stride):
                u1, v1 = _project_iso_point(edges[k] + ox, edges[k + 1] + oy, edges[k + 2] + oz)
                u2, v2 = _project_iso_point(edges[k + 3] + ox, edges[k + 4] + oy, edges[k + 5] + oz)
                iso_raw_segs.append((clr, u1, v1, u2, v2))
                all_iu.extend((u1, u2))
                all_iv.extend((v1, v2))
            if mp_idx < len(part_rows) and isinstance(part_rows[mp_idx].get("centroid_mm"), list):
                c3 = part_rows[mp_idx]["centroid_mm"]
                cu, cv = _project_iso_point(float(c3[0]) + ox, float(c3[1]) + oy, float(c3[2]) + oz)
                ino = part_item_no[mp_idx]
                if ino not in iso_anchors:
                    iso_anchors[ino] = (cu, cv)
                    all_iu.append(cu)
                    all_iv.append(cv)
    elif wire is not None and wire["polylines"]:
        for poly in wire["polylines"]:
            pts_i = [_project_iso_point(pt[0], pt[1], pt[2]) for pt in poly]
            for a, b in zip(pts_i, pts_i[1:]):
                iso_raw_segs.append(("#0f172a", a[0], a[1], b[0], b[1]))
                all_iu.extend((a[0], b[0]))
                all_iv.extend((a[1], b[1]))
        for b_row in bom_rows:
            c3 = b_row.get("centroid_mm")
            if isinstance(c3, list) and len(c3) >= 3:
                cu, cv = _project_iso_point(float(c3[0]), float(c3[1]), float(c3[2]))
                iso_anchors[b_row["item_no"]] = (cu, cv)

    if not all_iu or not all_iv:
        all_iu = [0.0, dx]
        all_iv = [0.0, dz]
    iu_lo, iu_hi = min(all_iu), max(all_iu)
    iv_lo, iv_hi = min(all_iv), max(all_iv)
    iu_span, iv_span = max(iu_hi - iu_lo, 1.0), max(iv_hi - iv_lo, 1.0)
    sc_iso = min((iso_zone[2] - iso_zone[0] - 34.0) / iu_span, (iso_zone[3] - iso_zone[1] - 28.0) / iv_span)
    io_x = iso_zone[0] + 0.5 * ((iso_zone[2] - iso_zone[0]) - iu_span * sc_iso)
    io_y = iso_zone[1] + 8.0 + 0.5 * ((iso_zone[3] - iso_zone[1] - 18.0) - iv_span * sc_iso)

    for clr, u1, v1, u2, v2 in iso_raw_segs:
        x1_i, y1_i = io_x + (u1 - iu_lo) * sc_iso, io_y + (v1 - iv_lo) * sc_iso
        x2_i, y2_i = io_x + (u2 - iu_lo) * sc_iso, io_y + (v2 - iv_lo) * sc_iso
        ax.plot([x1_i, x2_i], [y1_i, y2_i], color=clr, lw=0.55)
        if dxf_writer is not None:
            dxf_writer.add_line(x1_i, y1_i, x2_i, y2_i, layer="OUTLINE")

    # Draw numbered circular balloon callouts neatly staggered along top, right & left edges of ISO box (up to 28 unique items)
    balloon_count = 0
    ordered_bom = bom_rows[:28]
    n_bal = len(ordered_bom)
    n_top = min(10, n_bal)
    n_right = min(9, max(0, n_bal - n_top))
    n_left = min(9, max(0, n_bal - n_top - n_right))
    for bi, brow in enumerate(ordered_bom):
        ino = brow["item_no"]
        if ino in iso_anchors:
            ax_pt = io_x + (iso_anchors[ino][0] - iu_lo) * sc_iso
            ay_pt = io_y + (iso_anchors[ino][1] - iv_lo) * sc_iso
        else:
            frac = (bi + 0.5) / max(1, n_bal)
            ax_pt = iso_zone[0] + 24.0 + frac * (iso_zone[2] - iso_zone[0] - 48.0)
            ay_pt = iso_zone[1] + 0.5 * (iso_zone[3] - iso_zone[1])
        # Distribute along top (up to 10), right (up to 9), and left (up to 9) edges without overlap
        if bi < n_top:
            step_x = (iso_zone[2] - iso_zone[0] - 20.0) / max(1, n_top - 1) if n_top > 1 else 0.0
            bx = (iso_zone[0] + 10.0 + bi * step_x) if n_top > 1 else 0.5 * (iso_zone[0] + iso_zone[2])
            by = iso_zone[3] - 7.5
        elif bi < n_top + n_right:
            ri = bi - n_top
            step_y = min(11.5, (iso_zone[3] - iso_zone[1] - 26.0) / max(1, n_right - 1)) if n_right > 1 else 0.0
            bx = iso_zone[2] - 8.0
            by = iso_zone[3] - 18.0 - ri * step_y
        else:
            li = bi - n_top - n_right
            step_y = min(11.5, (iso_zone[3] - iso_zone[1] - 26.0) / max(1, n_left - 1)) if n_left > 1 else 0.0
            bx = iso_zone[0] + 8.0
            by = iso_zone[3] - 18.0 - li * step_y
        ax.annotate("", xy=(ax_pt, ay_pt), xytext=(bx, by),
                    arrowprops=dict(arrowstyle="-|>", lw=0.55, color="#1d4ed8", mutation_scale=6.5))
        ax.add_patch(Circle((bx, by), 3.3, facecolor="#ffffff", edgecolor="#1d4ed8", lw=0.8, zorder=5))
        ax.text(bx, by, str(ino), ha="center", va="center", fontsize=6.0, fontweight="bold", color="#1e3a8a", zorder=6)
        if dxf_writer is not None:
            dxf_writer.add_balloon(ax_pt, ay_pt, bx, by, ino, radius=3.3)
        balloon_count += 1

    ax.text(0.5 * (iso_zone[0] + iso_zone[2]), iso_zone[1] + 2.5, f"装配等轴测爆炸视图与序号引出 (Exploded ISO · {balloon_count}/{len(bom_rows)} 项)", ha="center", va="bottom", fontsize=6.5, fontweight="bold", color="#334155")

    # 4. Right-Side GB/T 10609.2 Assembly BOM Table (x=[230, 410], y=[104, 276])
    bom_box = (230.0, 104.0, 410.0, 276.0)
    ax.add_patch(Rectangle((bom_box[0], bom_box[1]), bom_box[2] - bom_box[0], bom_box[3] - bom_box[1], facecolor="#ffffff", edgecolor="#0f172a", lw=0.9))
    ax.add_patch(Rectangle((bom_box[0], bom_box[3] - 8.5), bom_box[2] - bom_box[0], 8.5, facecolor="#e2e8f0", edgecolor="#0f172a", lw=0.8))
    ax.text(0.5 * (bom_box[0] + bom_box[2]), bom_box[3] - 4.25, "装配明细栏 (GB/T 10609.2 BOM)", ha="center", va="center", fontsize=7.0, fontweight="bold", color="#0f172a")
    col_xs = [230.0, 241.0, 274.0, 344.0, 357.0, 387.0, 410.0]
    col_hdrs = ["序号", "代号/SKU", "零件名称", "数量", "材料", "总重(kg)"]
    hdr_y = bom_box[3] - 15.0
    ax.plot([bom_box[0], bom_box[2]], [hdr_y, hdr_y], color="#334155", lw=0.7)
    for ci, ch in enumerate(col_hdrs):
        ax.text(0.5 * (col_xs[ci] + col_xs[ci + 1]), hdr_y + 3.2, ch, ha="center", va="center", fontsize=5.8, fontweight="bold", color="#0f172a")
    for cx_l in col_xs[1:-1]:
        ax.plot([cx_l, cx_l], [bom_box[1], bom_box[3] - 8.5], color="#64748b", lw=0.5)

    avail_bom_h = hdr_y - bom_box[1] - 1.5
    row_h = min(7.4, max(3.6, avail_bom_h / max(1, len(bom_rows))))
    max_visible_rows = max(1, int(avail_bom_h // row_h))
    overflow_rows = max(0, len(bom_rows) - max_visible_rows)
    render_rows = bom_rows[: max_visible_rows - 1] if overflow_rows > 0 else bom_rows
    ry = hdr_y
    if dxf_writer is not None:
        dxf_writer.add_rect(bom_box[0], bom_box[1], bom_box[2] - bom_box[0], bom_box[3] - bom_box[1], layer="BORDER")
        dxf_writer.add_text(bom_box[0] + 4.0, bom_box[3] - 5.5, "ASSEMBLY BOM (GB/T 10609.2)", height=2.4, layer="TEXT")
    for brow in render_rows:
        if ry - row_h < bom_box[1] + 0.5:
            break
        ry -= row_h
        ax.plot([bom_box[0], bom_box[2]], [ry, ry], color="#cbd5e1", lw=0.45)
        raw_dno = str(brow["drawing_no"])
        raw_nm = str(brow["name"])
        raw_mat = str(brow["material"])
        if len(raw_mat) > 13:
            compact_mat = re.sub(r"\s*\([^)]*\)\s*$", "", raw_mat).strip()
            if compact_mat:
                raw_mat = compact_mat
        vals = [
            str(brow["item_no"]),
            raw_dno[:15] + ("…" if len(raw_dno) > 15 else ""),
            raw_nm[:30] + ("…" if len(raw_nm) > 30 else ""),
            str(brow["qty"]),
            raw_mat[:13] + ("…" if len(raw_mat) > 13 else ""),
            f"{brow['total_mass_kg']:.3f}" if isinstance(brow.get("total_mass_kg"), (int, float)) else "-",
        ]
        base_cell_fs = 5.4 if row_h >= 4.8 else 4.6
        for ci, txt in enumerate(vals):
            cell_fs = base_cell_fs
            if ci == 2 and len(txt) > 22:
                cell_fs = max(4.3, base_cell_fs - 0.7)
            elif ci == 4 and len(txt) > 10:
                cell_fs = max(4.4, base_cell_fs - 0.5)
            ax.text(0.5 * (col_xs[ci] + col_xs[ci + 1]), ry + row_h * 0.5, txt, ha="center", va="center", fontsize=cell_fs, color="#0f172a")
        if dxf_writer is not None:
            dxf_writer.add_text(bom_box[0] + 3.0, ry + 1.3, f"{vals[0]}. {vals[1]} | {vals[2]} x{vals[3]} | {vals[4]} | {vals[5]}kg", height=1.7, layer="TEXT")
    if overflow_rows > 0 and ry - row_h >= bom_box[1] + 0.5:
        ry -= row_h
        ax.plot([bom_box[0], bom_box[2]], [ry, ry], color="#cbd5e1", lw=0.45)
        omitted_cnt = len(bom_rows) - len(render_rows)
        ax.text(0.5 * (bom_box[0] + bom_box[2]), ry + row_h * 0.5, f"… 其余 {omitted_cnt} 种详见配套电子 BOM 清单", ha="center", va="center", fontsize=4.8, color="#475569")

    # 5. Assembly Technical Requirements (x=[230, 410], y=[69, 101])
    ax.add_patch(Rectangle((230.0, 69.0), 180.0, 32.0, facecolor="#ffffff", edgecolor="#334155", lw=0.8))
    ax.text(233.0, 97.0, "装配技术要求：", ha="left", va="center", fontsize=6.4, fontweight="bold", color="#0f172a")
    asm_notes = [
        f"1. 总包络尺寸：{dx:.1f} × {dy:.1f} × {dz:.1f} mm；装配检验：{ov_status}（干涉 {interf.get('interference_count', 0)} 处，螺纹配合 {interf.get('thread_engagement_count', 0)} 处）。",
        f"2. 已校验配合约束 {len(mates)} 项；运动行程检验状态：{interf.get('motion_status', 'NOT_RUN')}。",
        "3. 装配前全部零件须去毛刺清洗，紧固件按国标力矩对称交叉拧紧。" + ("（注：含待确认材料，投产前需签审）" if has_unconf_mat else ""),
    ]
    ny_a = 91.5
    for an in asm_notes:
        ax.text(233.0, ny_a, an[:74], ha="left", va="top", fontsize=5.6, color="#1e293b")
        ny_a -= 7.2

    # 6. Bottom-Right GB/T 10609.1 Title Block (x=[230, 410], y=[10, 66])
    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    mass_txt = f"{total_mass:.3f} kg" if total_mass > 0 else "见明细栏"
    ax.add_patch(Rectangle((230.0, 10.0), 180.0, 56.0, facecolor="#ffffff", edgecolor="#0f172a", lw=1.2))
    for yy in (24.0, 38.0, 52.0):
        ax.plot([230.0, 410.0], [yy, yy], color="#0f172a", lw=0.7)
    for xx in (280.0, 345.0):
        ax.plot([xx, xx], [10.0, 66.0], color="#0f172a", lw=0.7)
    ax.text(255.0, 56.5, designer, ha="center", va="center", fontsize=7.0, fontweight="bold")
    ax.text(312.5, 56.5, assembly_name[:28], ha="center", va="center", fontsize=7.0, fontweight="bold")
    ax.text(377.5, 56.5, safe_dno[:24], ha="center", va="center", fontsize=7.2, fontweight="bold", color="#1e3a8a")
    ax.text(255.0, 42.5, scale_label, ha="center", va="center", fontsize=7.2, fontweight="bold")
    ax.text(312.5, 42.5, "装配总成 (见BOM)", ha="center", va="center", fontsize=6.6, fontweight="bold")
    ax.text(377.5, 42.5, mass_txt, ha="center", va="center", fontsize=7.2, fontweight="bold")
    _draw_first_angle_symbol(ax, 256.0, 29.0)
    ax.text(312.5, 28.5, "GB/T 10609.2", ha="center", va="center", fontsize=6.6)
    ax.text(377.5, 28.5, f"{revision} (A3 装配图)", ha="center", va="center", fontsize=6.8)
    ax.text(255.0, 17.0, "AIMR 智造图库 v4.6", ha="center", va="center", fontsize=7.0, fontweight="bold")
    ax.text(312.5, 17.0, f"共 {len(bom_rows)} 种 / {sum(r['qty'] for r in bom_rows)} 件", ha="center", va="center", fontsize=6.6)
    ax.text(377.5, 17.0, f"日期：{date_str}", ha="center", va="center", fontsize=6.8)

    fig.savefig(pdf_path, format="pdf")
    if render_png_preview:
        fig.savefig(png_path, format="png", dpi=160)
    plt.close(fig)

    dxf_info: dict[str, Any] | None = None
    dxf_ver: dict[str, Any] | None = None
    if dxf_writer is not None:
        dxf_writer.add_gb_title_block(
            designer=designer,
            part_name=assembly_name,
            drawing_no=safe_dno,
            scale_label=scale_label,
            material="SEE BOM",
            mass_text=mass_txt,
            general_tolerance="GB/T 10609.2",
            revision=revision,
            process_label="ASSEMBLY",
            date_str=date_str,
        )
        dxf_info = dxf_writer.save(dxf_path)
        dxf_ver = dxf_drawing.verify_dxf_drawing(dxf_path)

    receipt = {
        "engine": "aimr_assembly_drawing_v4.6",
        "drawing_kind": "assembly",
        "drawing_id": drw_id,
        "assembly_id": assembly_id,
        "assembly_name": assembly_name,
        "drawing_no": safe_dno,
        "generated_at": _utc_now(),
        "sw_solver_calls": 0,
        "pdf_path": str(pdf_path),
        "pdf_bytes": pdf_path.stat().st_size,
        "pdf_sha256": _sha256_file(pdf_path),
        "dxf_path": dxf_info["dxf_path"] if dxf_info else None,
        "dxf_bytes": dxf_info["dxf_bytes"] if dxf_info else 0,
        "dxf_sha256": dxf_info["dxf_sha256"] if dxf_info else None,
        "download_url": f"/api/workbench/production-drawings/{drw_id}/pdf",
        "dxf_download_url": f"/api/workbench/production-drawings/{drw_id}/dxf" if dxf_info else None,
        "dxf_verification": dxf_ver,
        "png_path": str(png_path) if png_path.is_file() else None,
        "bbox_mm": bbox_mm,
        "scale_label": scale_label,
        "bom_row_count": len(bom_rows),
        "total_part_instances": sum(r["qty"] for r in bom_rows),
        "balloon_count": balloon_count,
        "total_mass_kg": round(total_mass, 4),
        "overall_status": ov_status,
        "bom_rows": bom_rows,
    }
    (target_dir / "DRAWING_RECEIPT.json").write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return receipt


# ===========================================================================
# 3. Engine B — Native SolidWorks 2024 Linked Production Drawing Generator
# ===========================================================================
def generate_sw_production_drawing(
    base_session,
    part_sldprt: Path,
    out_dir: Path,
    *,
    spec: dict[str, Any],
    diameter_fits: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a model-linked SolidWorks 2024 A3 .SLDDRW + native bilateral fits + Unicode-safe .PDF/.PNG.

    Uses real SolidWorks `dimension_tolerance.set_bilateral()` on associative diameter dimensions
    so the tolerances are live native CAD drawing metadata (not fake static text!).
    """
    import pythoncom
    from win32com.client import VARIANT
    from PIL import Image
    from bridge.sw_session import cast
    from core import api_functions as api
    from drawing import dimension_tolerance as dim_tol
    from drawing.parameter_drawing import add_dimension, geometry
    from drawing.presentation import add_note
    from drawing.session import DrawingSession
    from drawing.template import template_for

    source = Path(part_sldprt).resolve()
    if not source.is_file():
        raise FileNotFoundError(f"零件模型不存在：{source}")
    out_p = Path(out_dir).resolve()
    out_p.mkdir(parents=True, exist_ok=True)
    safe_no = _safe_slug(spec.get("drawing_no") or source.stem, "SW_DRW")
    target_drw = out_p / f"{safe_no}.SLDDRW"
    target_pdf = out_p / f"{safe_no}.pdf"
    target_png = out_p / f"{safe_no}.png"
    for fp in (target_drw, target_pdf, target_png):
        if fp.exists():
            fp.unlink()

    s = DrawingSession(base_session=base_session)
    part_doc = cast(base_session.app.OpenDoc6(str(source), 1, 3, "", 0, 0), "IModelDoc2")
    if part_doc is None:
        raise RuntimeError(f"SolidWorks 只读打开零件失败：{source}")
    s.part = part_doc

    applied_fits: list[dict[str, Any]] = []
    notes_written = 0
    pdf_ok = False
    png_ok = False
    try:
        s.new_drawing(template_for("A3")[0])
        s.activate_drawing()
        # A3 (paper=8, 420x297 mm), 1st-angle 3-views
        bb = spec.get("bbox_mm") or [100.0, 60.0, 40.0]
        lay = gdt_engine.plan_anti_overlap_a3_layout(bb)
        scale_num = lay["scale"] if lay["scale"] >= 1.0 else 1.0
        scale_den = 1.0 if lay["scale"] >= 1.0 else round(1.0 / lay["scale"], 2)
        s.drawing.SetupSheet5(s.sheet().GetName(), 8, 13, scale_num, scale_den, True, "", 0.420, 0.297, "", True)
        if not s.create_1st_angle_views(source):
            raise RuntimeError("SolidWorks 1st-angle 3-view creation failed")
        views = s.solid_views()
        front = next((v for v in views if "前" in str(v.GetOrientationName()) or "ront" in str(v.GetOrientationName())), views[0])
        others = [v for v in views if v.GetName2() != front.GetName2()]
        top = min(others, key=lambda v: v.Position[1]) if others else None
        side = next((v for v in others if top is not None and v.GetName2() != top.GetName2()), None)

        view_pts = [(0.110, 0.195)]
        if top is not None:
            view_pts.append((0.110, 0.088))
        if side is not None:
            view_pts.append((0.235, 0.195))
        for vw, pt in zip([v for v in (front, top, side) if v is not None], view_pts):
            vw.Position = VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, list(pt))
        api.rebuild(s.model)

        # Attach real associative diameter dimensions + native GB/T 1800.2 bilateral tolerances
        part_geom = geometry(s.part)
        for idx_f, df in enumerate(diameter_fits or []):
            nom = float(df["nominal_mm"])
            fit_code = str(df["fit_code"])
            lim = gdt_engine.lookup_gb1800_limit(nom, fit_code)
            r_target = nom * 0.5
            cand = [
                r for r in part_geom
                if "circle" in r and abs(float(r["radius"]) - r_target) < 0.12
            ]
            if not cand:
                continue
            pos_xy = (0.148 + idx_f * 0.014, 0.235 + idx_f * 0.014)
            try:
                disp, row = add_dimension(s, front, [cand[0]["edge"]], "AddDiameterDimension2", pos_xy, nom, f"D{idx_f + 1}_{fit_code}")
                ver = dim_tol.set_bilateral(disp, nom, lim["bilateral_mm"], digits=3)
                applied_fits.append({
                    "nominal_mm": nom,
                    "fit_code": fit_code,
                    "bilateral_mm": lim["bilateral_mm"],
                    "verified_sw": ver,
                })
            except Exception as exc:
                applied_fits.append({"nominal_mm": nom, "fit_code": fit_code, "error": str(exc)})

        # Stamp structured Chinese Shop-Floor GD&T + Technical Requirements notes block on right panel
        gdt_lines = [
            f"【{spec.get('drawing_no', safe_no)} · {spec.get('part_name', source.stem)}】",
            f"材料: {spec.get('material', '')}   比例: {lay['scale_label']}   版本: {spec.get('revision', 'Rev.A')}",
            f"表面粗糙度: {spec.get('roughness', {}).get('summary_callout', '其余 Ra 3.2')}",
            "--- 3-2-1 基准 & 形位公差 (GB/T 1182) ---",
            *[f"基准[{d['label']}]: {d['feature']}" for d in spec.get("datums", [])],
            *[f"[{g['symbol']} | {g['tolerance_mm']:.3g}" + (f" | {' | '.join(g['datums'])}" if g['datums'] else "") + f"]  {g['name_zh']} ({g['target']})" for g in spec.get("gdt_frames", [])],
            "--- 技术要求 ---",
            *spec.get("tech_notes", []),
        ]
        add_note(s.model, "\r\n".join(gdt_lines), (0.272, 0.255), height_m=0.0026)
        notes_written += 1

        api.rebuild(s.model)
        s.save_drawing(target_drw)

        # Unicode-safe native PDF export via pure-ASCII temp relay
        ascii_dir = Path("C:/Users/Public/Documents") if Path("C:/Users/Public/Documents").is_dir() else Path("C:/Windows/Temp")
        tmp_pdf = ascii_dir / f"aimr_v39_{uuid4().hex}.pdf"
        try:
            s.activate_drawing()
            s.model.ViewZoomtofit2()
            s.model.GraphicsRedraw2()
            pdf_data = s.app.GetExportFileData(1)
            if pdf_data is not None:
                pdf_data.ViewPdfAfterSaving = False
            for fn in (
                lambda: s.model.Extension.SaveAs3(str(tmp_pdf), 0, 1, pdf_data, None, 0, 0),
                lambda: s.model.SaveAs4(str(tmp_pdf), 0, 1, 0, 0),
            ):
                try:
                    fn()
                    if tmp_pdf.is_file() and tmp_pdf.stat().st_size > 0:
                        shutil.move(str(tmp_pdf), str(target_pdf))
                        pdf_ok = True
                        break
                except Exception:
                    continue
        finally:
            if tmp_pdf.exists():
                tmp_pdf.unlink(missing_ok=True)

        # Crisp PNG preview capture via SaveBMP
        try:
            bmp = target_png.with_suffix(".bmp")
            if s.model.SaveBMP(str(bmp), 2400, 1700) and bmp.is_file() and bmp.stat().st_size > 0:
                with Image.open(bmp) as im:
                    im.convert("RGB").save(target_png)
                bmp.unlink(missing_ok=True)
                png_ok = True
        except Exception:
            pass
    finally:
        try:
            s.close_drawing()
        except Exception:
            pass
        try:
            base_session.app.CloseDoc(part_doc.GetTitle())
        except Exception:
            pass

    return {
        "ok": bool(target_drw.is_file() and pdf_ok),
        "slddrw": str(target_drw) if target_drw.is_file() else None,
        "pdf": str(target_pdf) if pdf_ok else None,
        "pdf_bytes": target_pdf.stat().st_size if pdf_ok else 0,
        "png": str(target_png) if png_ok else None,
        "applied_native_fits": applied_fits,
        "notes_written": notes_written,
    }
