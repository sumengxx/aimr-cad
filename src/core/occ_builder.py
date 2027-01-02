# -*- coding: utf-8 -*-
"""Pure Open-Source 3D CAD Kernel via Gmsh OpenCASCADE (v4.0-M1, Zero SolidWorks COM).

Enables 100% SolidWorks-free 3D mechanical modeling from AIMR Schema v1/v2 instructions,
COTS GB standard parts, and parametric wizards:
  - Exact 3D B-rep construction via OpenCASCADE (Gmsh OCC) in memory:
      * Profiles: `rect`, `circle`, `polygon`, `path` (exact lines + circular arcs)
      * Bodies:   `extrude`, `revolve`, `sphere`, `sheet_metal_base` (flat & bent L/U/Z!)
      * Cuts:     `cut`, `cut_revolve`, `shaft_undercut` (GB/T 6403.5 Form E/F),
                  `hole` (`simple`, `threaded`, `counterbore`, `countersink`),
                  `pattern` (`linear` & `circular` hole/cut arrays)
      * Finishes: `fillet`, `chamfer` (vertical corners / top & bottom edges)
      * Frames:   datum planes (`front`/`top`/`right`) + `on` face references (`F1.top`, etc.)
  - Direct manufacturing outputs (zero SolidWorks license needed):
      * ISO 10303 `.step` solid (for CNC CAM, FreeCAD, Fusion 360, SolidWorks, DFM, FEA)
      * High-resolution `.stl` mesh + lightweight `mesh.json` (triangles + B-rep edges for WebGL viewer)
      * True 1:1 K-factor laser-cutting `_flat.dxf` (outer cut contour + interior bend lines) for bent sheet metal
      * Standard `build_report.json` & `instruction.json` compatible with v3.6 DFM, v3.8 Release Pack & v3.9 GB A3 Drawings!
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import tempfile
import threading
from typing import Any
from uuid import uuid4

try:
    from core import app_paths, compiler, feature_layering as layering, manufacturing_primitives as mfg_prim, parametric_equations as param_eq, profile_geometry as paths, references as refmod, schema, text_engraver
except ImportError:
    from src.core import app_paths, compiler, feature_layering as layering, manufacturing_primitives as mfg_prim, parametric_equations as param_eq, profile_geometry as paths, references as refmod, schema, text_engraver

PROJECT_ROOT = Path(__file__).resolve().parents[2]
_OCC_BUILD_LOCK = threading.Lock()
# Through tools already exceed the body diagonal. Blind tools must start at
# the specified datum and stop at the exact depth, including patterned copies.
_THROUGH_LEAD_MM = 0.5
_SAFE_RE = re.compile(r"[^A-Za-z0-9_\u4e00-\u9fff.-]+")
_BUILD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_slug(text: str, default: str = "AIMR_OCC_Part") -> str:
    s = _SAFE_RE.sub("_", str(text or "").strip()).strip("._")
    return (s or default)[:64]


def _sha256_file(path: Path) -> str:
    h = sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


# ===========================================================================
# 1. Coordinate Frame Mapping (Matches SolidWorks `references.py` 100%)
# ===========================================================================
def _plane_uv_to_world(plane: str, u: float, v: float, w: float = 0.0) -> tuple[float, float, float]:
    """Map sketch (u, v) + normal offset w on datum plane ('front'|'top'|'right') to 3D world (X, Y, Z)."""
    pl = str(plane or "front").lower()
    if pl == "front":   # sketch (u,v)=(X,Y), normal +Z
        return (float(u), float(v), float(w))
    if pl == "right":   # sketch (u,v)=(-Z,Y), normal +X
        return (float(w), float(v), -float(u))
    if pl == "top":     # sketch (u,v)=(X,-Z), normal +Y
        return (float(u), float(w), -float(v))
    raise ValueError(f"Unsupported plane: {plane!r}")


def _plane_normal(plane: str) -> tuple[float, float, float]:
    pl = str(plane or "front").lower()
    if pl == "front":
        return (0.0, 0.0, 1.0)
    if pl == "right":
        return (1.0, 0.0, 0.0)
    if pl == "top":
        return (0.0, 1.0, 0.0)
    return (0.0, 0.0, 1.0)


def _make_mapper_for_feature(f: dict[str, Any], info: dict[str, Any] | None):
    """Return (uv_to_xyz, normal_vec, base_origin) for a feature on datum plane or referenced face."""
    if info is not None:
        nx, ny, nz = (float(c) for c in info["normal"])

        def _map_ref(u: float, v: float, w: float = 0.0) -> tuple[float, float, float]:
            bx, by, bz = refmod.local_uv_to_model(info, u, v)
            return (bx + nx * w, by + ny * w, bz + nz * w)

        return _map_ref, (nx, ny, nz)

    plane = str(f.get("plane") or "front").lower()
    start = float(f.get("start_offset") or 0.0)
    from_plane = bool(f.get("from_plane")) or (str(f.get("op") or "").lower() == "hole" and plane in ("top", "right"))
    nx, ny, nz = _plane_normal(plane)

    if from_plane and plane == "top":
        # Matches SolidWorks cut_profile_from_plane("top") & compiler.py: (u,v) = world (X,+Z), w = Y
        def _map_top_fp(u: float, v: float, w: float = 0.0) -> tuple[float, float, float]:
            return (float(u), float(start + w), float(v))

        return _map_top_fp, (nx, ny, nz)

    if from_plane and plane == "right":
        # Matches SolidWorks cut_profile_from_plane("right") & compiler.py: (u,v) = world (Y,Z), w = X
        def _map_right_fp(u: float, v: float, w: float = 0.0) -> tuple[float, float, float]:
            return (float(start + w), float(u), float(v))

        return _map_right_fp, (nx, ny, nz)

    def _map_plane(u: float, v: float, w: float = 0.0) -> tuple[float, float, float]:
        return _plane_uv_to_world(plane, u, v, start + w)

    return _map_plane, (nx, ny, nz)


# ===========================================================================
# 2. Exact OpenCASCADE 2D Profile Wire & Surface Construction
# ===========================================================================
def _add_profile_wire(
    occ,
    profile: dict[str, Any],
    mapper,
    w_offset: float = 0.0,
    *,
    analytic_circle: bool = True,
) -> int:
    """Create a closed 2D planar OCC curve loop / wire tag for `rect`, `circle`, `polygon`, or `path`.

    When `analytic_circle=True` (default for extrude/revolve/cut/sweep), circles are constructed
    via native `occ.addCircle(..., zAxis=...)` instead of 4 quarter arcs. This eliminates the
    OpenCASCADE 4-seam torus orientation bug when revolving a circle 360° and fusing with spokes/hubs.
    """
    ptype = str(profile.get("type") or "").lower()

    if ptype == "circle":
        cx, cy = float(profile["cx"]), float(profile["cy"])
        r = float(profile["r"])
        if analytic_circle:
            c0 = mapper(cx, cy, w_offset)
            pu = mapper(cx + 1.0, cy, w_offset)
            pv = mapper(cx, cy + 1.0, w_offset)
            ux, uy, uz = pu[0] - c0[0], pu[1] - c0[1], pu[2] - c0[2]
            vx, vy, vz = pv[0] - c0[0], pv[1] - c0[1], pv[2] - c0[2]
            nx = uy * vz - uz * vy
            ny = uz * vx - ux * vz
            nz = ux * vy - uy * vx
            nl = math.hypot(nx, ny, nz) or 1.0
            circ = occ.addCircle(c0[0], c0[1], c0[2], r, zAxis=[nx / nl, ny / nl, nz / nl])
            return occ.addCurveLoop([circ])
        p0 = occ.addPoint(*mapper(cx + r, cy, w_offset))
        p1 = occ.addPoint(*mapper(cx - r, cy, w_offset))
        pc = occ.addPoint(*mapper(cx, cy, w_offset))
        p_t = occ.addPoint(*mapper(cx, cy + r, w_offset))
        p_b = occ.addPoint(*mapper(cx, cy - r, w_offset))
        c1 = occ.addCircleArc(p0, pc, p_t)
        c2 = occ.addCircleArc(p_t, pc, p1)
        c3 = occ.addCircleArc(p1, pc, p_b)
        c4 = occ.addCircleArc(p_b, pc, p0)
        return occ.addCurveLoop([c1, c2, c3, c4])

    if ptype == "rect":
        x, y, w, h = float(profile["x"]), float(profile["y"]), float(profile["w"]), float(profile["h"])
        pts = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
        pt_tags = [occ.addPoint(*mapper(u, v, w_offset)) for u, v in pts]
        lines = [occ.addLine(pt_tags[i], pt_tags[(i + 1) % 4]) for i in range(4)]
        return occ.addCurveLoop(lines)

    if ptype == "polygon":
        pts = [(float(p[0]), float(p[1])) for p in profile["points"]]
        clean: list[tuple[float, float]] = []
        for pt in pts:
            if not clean or math.hypot(pt[0] - clean[-1][0], pt[1] - clean[-1][1]) > 1e-6:
                clean.append(pt)
        if len(clean) >= 2 and math.hypot(clean[0][0] - clean[-1][0], clean[0][1] - clean[-1][1]) <= 1e-6:
            clean.pop()
        pt_tags = [occ.addPoint(*mapper(u, v, w_offset)) for u, v in clean]
        n = len(pt_tags)
        lines = [occ.addLine(pt_tags[i], pt_tags[(i + 1) % n]) for i in range(n)]
        return occ.addCurveLoop(lines)

    if ptype == "path":
        norm_p = paths.normalize_path(profile)
        segs = list(paths.segments(norm_p))
        curves: list[int] = []
        pt_cache: dict[tuple[float, float], int] = {}
        pt_coords: dict[int, tuple[float, float]] = {}

        def _get_pt(u: float, v: float) -> int:
            key = (round(u, 5), round(v, 5))
            if key not in pt_cache:
                tag = occ.addPoint(*mapper(u, v, w_offset))
                pt_cache[key] = tag
                pt_coords[tag] = (u, v)
            return pt_cache[key]

        for seg in segs:
            u0, v0 = float(seg["start"][0]), float(seg["start"][1])
            u1, v1 = float(seg["end"][0]), float(seg["end"][1])
            if seg["type"] == "line":
                curves.append(occ.addLine(_get_pt(u0, v0), _get_pt(u1, v1)))
            else:
                start_tag = _get_pt(u0, v0)
                end_tag = _get_pt(u1, v1)
                su0, sv0 = pt_coords[start_tag]
                su1, sv1 = pt_coords[end_tag]
                cu, cv = float(seg["center"][0]), float(seg["center"][1])
                # Project center onto exact float64 chord perpendicular bisector so
                # OpenCASCADE addCircleArc (Precision::Confusion ~1e-7 mm) never rejects
                # centers rounded to 4-6 decimals in JSON.
                chord = math.hypot(su1 - su0, sv1 - sv0)
                if chord > 1e-6:
                    mx, my = 0.5 * (su0 + su1), 0.5 * (sv0 + sv1)
                    nx, ny = -(sv1 - sv0) / chord, (su1 - su0) / chord
                    h = (cu - mx) * nx + (cv - my) * ny
                    cu, cv = mx + h * nx, my + h * ny
                r_arc = math.hypot(su0 - cu, sv0 - cv)
                a0 = math.atan2(sv0 - cv, su0 - cu)
                a1 = math.atan2(sv1 - cv, su1 - cu)
                if float(seg["sweep"]) < 0.0:
                    sweep = -((a0 - a1) % (2.0 * math.pi))
                    if abs(sweep) < 1e-9:
                        sweep = -2.0 * math.pi
                else:
                    sweep = (a1 - a0) % (2.0 * math.pi)
                    if abs(sweep) < 1e-9:
                        sweep = 2.0 * math.pi
                n_sub = max(1, int(math.ceil(abs(sweep) / (math.pi * 0.75))))
                p_center = occ.addPoint(*mapper(cu, cv, w_offset))
                prev_tag = start_tag
                for k in range(1, n_sub + 1):
                    if k == n_sub:
                        next_tag = end_tag
                    else:
                        ak = a0 + sweep * (k / n_sub)
                        next_tag = _get_pt(cu + r_arc * math.cos(ak), cv + r_arc * math.sin(ak))
                    curves.append(occ.addCircleArc(prev_tag, p_center, next_tag))
                    prev_tag = next_tag
        return occ.addCurveLoop(curves)

    raise ValueError(f"Unsupported profile type for OpenCASCADE: {ptype!r}")


def _add_profile_surface(occ, profile: dict[str, Any], mapper, w_offset: float = 0.0) -> int:
    """Create a 2D planar OCC surface tag for `rect`, `circle`, `polygon`, or `path`."""
    loop = _add_profile_wire(occ, profile, mapper, w_offset)
    return occ.addPlaneSurface([loop])


def _polygon_signed_area(pts: list[tuple[float, float]]) -> float:
    area = 0.0
    n = len(pts)
    for i in range(n):
        u0, v0 = pts[i]
        u1, v1 = pts[(i + 1) % n]
        area += u0 * v1 - u1 * v0
    return 0.5 * area


def _offset_polygon_2d(pts: list[tuple[float, float]], inset_mm: float) -> list[list[float]] | None:
    """Exact mitered parallel offset of a simple 2D polygon (`inset_mm > 0` shrinks inward, `< 0` expands)."""
    clean: list[tuple[float, float]] = []
    for p in pts:
        if not clean or math.hypot(p[0] - clean[-1][0], p[1] - clean[-1][1]) > 1e-6:
            clean.append((float(p[0]), float(p[1])))
    if len(clean) >= 2 and math.hypot(clean[0][0] - clean[-1][0], clean[0][1] - clean[-1][1]) <= 1e-6:
        clean.pop()
    n = len(clean)
    if n < 3:
        return None
    ccw = _polygon_signed_area(clean) >= 0.0
    shifted: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for i in range(n):
        u0, v0 = clean[i]
        u1, v1 = clean[(i + 1) % n]
        du, dv = u1 - u0, v1 - v0
        L = math.hypot(du, dv)
        if L < 1e-9:
            return None
        # Inward normal for CCW polygon is (-dv/L, +du/L); flip for CW
        nu, nv = (-dv / L, du / L) if ccw else (dv / L, -du / L)
        shifted.append(((u0 + nu * inset_mm, v0 + nv * inset_mm), (du / L, dv / L)))
    out_pts: list[list[float]] = []
    for i in range(n):
        (p1u, p1v), (d1u, d1v) = shifted[(i - 1) % n]
        (p2u, p2v), (d2u, d2v) = shifted[i]
        det = d1u * d2v - d1v * d2u
        if abs(det) < 1e-8:
            # Nearly collinear adjacent edges -> offset original vertex directly along normal
            out_pts.append([round(p2u, 6), round(p2v, 6)])
        else:
            rhs_u, rhs_v = p2u - p1u, p2v - p1v
            t = (rhs_u * d2v - rhs_v * d2u) / det
            out_pts.append([round(p1u + t * d1u, 6), round(p1v + t * d1v, 6)])
    # Reject self-collapsed polygon (orientation flipped or degenerate area)
    new_area = _polygon_signed_area([(p[0], p[1]) for p in out_pts])
    orig_area = _polygon_signed_area(clean)
    if abs(new_area) < 1e-3 or (new_area * orig_area) <= 0.0:
        return None
    return out_pts


def _offset_profile_2d(profile: dict[str, Any], inset_mm: float) -> dict[str, Any] | None:
    """Exact parallel offset of a closed 2D profile (`inset_mm > 0` inward, `< 0` outward).

    Supports `circle`, `rect`, `polygon`, and `path` (lines + concentric tangent arcs).
    """
    t = float(inset_mm)
    if abs(t) <= 1e-9:
        return dict(profile)
    ptype = str(profile.get("type") or "").lower()
    if ptype == "circle":
        r_new = float(profile["r"]) - t
        if r_new <= 0.05:
            return None
        return {"type": "circle", "cx": float(profile["cx"]), "cy": float(profile["cy"]), "r": r_new}
    if ptype == "rect":
        w_new = float(profile["w"]) - 2.0 * t
        h_new = float(profile["h"]) - 2.0 * t
        if w_new <= 0.1 or h_new <= 0.1:
            return None
        return {
            "type": "rect",
            "x": float(profile["x"]) + t,
            "y": float(profile["y"]) + t,
            "w": w_new,
            "h": h_new,
        }
    if ptype == "polygon":
        pts = [(float(p[0]), float(p[1])) for p in profile["points"]]
        off_pts = _offset_polygon_2d(pts, t)
        if not off_pts:
            return None
        return {"type": "polygon", "points": off_pts}
    if ptype == "path":
        norm_p = paths.normalize_path(profile)
        segs = list(paths.segments(norm_p))
        if not segs:
            return None
        # Estimate winding using dense polygon approximation (endpoints + arc midpoints)
        sample_pts: list[tuple[float, float]] = []
        for seg in segs:
            sample_pts.append((float(seg["start"][0]), float(seg["start"][1])))
            if seg["type"] == "arc":
                cu, cv = float(seg["center"][0]), float(seg["center"][1])
                r0 = math.hypot(float(seg["start"][0]) - cu, float(seg["start"][1]) - cv)
                a0 = math.atan2(float(seg["start"][1]) - cv, float(seg["start"][0]) - cu)
                am = a0 + 0.5 * float(seg["sweep"])
                sample_pts.append((cu + r0 * math.cos(am), cv + r0 * math.sin(am)))
        ccw = _polygon_signed_area(sample_pts) >= 0.0

        # Offset each primitive analytically
        shifted_prims: list[dict[str, Any]] = []
        for seg in segs:
            u0, v0 = float(seg["start"][0]), float(seg["start"][1])
            u1, v1 = float(seg["end"][0]), float(seg["end"][1])
            if seg["type"] == "line":
                du, dv = u1 - u0, v1 - v0
                L = math.hypot(du, dv)
                if L < 1e-9:
                    return None
                nu, nv = (-dv / L, du / L) if ccw else (dv / L, -du / L)
                shifted_prims.append({
                    "type": "line",
                    "p0": (u0 + nu * t, v0 + nv * t),
                    "p1": (u1 + nu * t, v1 + nv * t),
                    "dir": (du / L, dv / L),
                })
            else:
                cu, cv = float(seg["center"][0]), float(seg["center"][1])
                r0 = math.hypot(u0 - cu, v0 - cv)
                if r0 < 1e-6:
                    return None
                sweep = float(seg["sweep"])
                is_convex = (sweep > 0.0) == ccw
                r_new = (r0 - t) if is_convex else (r0 + t)
                if r_new <= 0.05:
                    return None
                s_ratio = r_new / r0
                r1 = math.hypot(u1 - cu, v1 - cv) or r0
                e_ratio = r_new / r1
                shifted_prims.append({
                    "type": "arc",
                    "center": (cu, cv),
                    "r": r_new,
                    "sweep": sweep,
                    "p0": (cu + (u0 - cu) * s_ratio, cv + (v0 - cv) * s_ratio),
                    "p1": (cu + (u1 - cu) * e_ratio, cv + (v1 - cv) * e_ratio),
                })

        # Stitch consecutive vertices (exact line-line miter; tangent line-arc uses arc endpoint)
        n_seg = len(shifted_prims)
        joint_pts: list[tuple[float, float]] = []
        for i in range(n_seg):
            prev_s = shifted_prims[(i - 1) % n_seg]
            curr_s = shifted_prims[i]
            if prev_s["type"] == "line" and curr_s["type"] == "line":
                p1u, p1v = prev_s["p0"]
                d1u, d1v = prev_s["dir"]
                p2u, p2v = curr_s["p0"]
                d2u, d2v = curr_s["dir"]
                det = d1u * d2v - d1v * d2u
                if abs(det) < 1e-8:
                    joint_pts.append(curr_s["p0"])
                else:
                    tt = ((p2u - p1u) * d2v - (p2v - p1v) * d2u) / det
                    joint_pts.append((p1u + tt * d1u, p1v + tt * d1v))
            elif curr_s["type"] == "arc":
                joint_pts.append(curr_s["p0"])
            else:
                joint_pts.append(prev_s["p1"])

        out_segs: list[dict[str, Any]] = []
        for i, prim in enumerate(shifted_prims):
            end_pt = joint_pts[(i + 1) % n_seg]
            if prim["type"] == "line":
                out_segs.append({"type": "line", "to": [round(end_pt[0], 6), round(end_pt[1], 6)]})
            else:
                cu, cv = prim["center"]
                out_segs.append({
                    "type": "arc",
                    "center": [round(cu, 6), round(cv, 6)],
                    "to": [round(end_pt[0], 6), round(end_pt[1], 6)],
                    "clockwise": prim["sweep"] < 0.0,
                })
        return {
            "type": "path",
            "start": [round(joint_pts[0][0], 6), round(joint_pts[0][1], 6)],
            "segments": out_segs,
        }
    return None


def _inset_profile(profile: dict[str, Any], wall_mm: float) -> dict[str, Any] | None:
    """Shrink a 2D closed profile inward by `wall_mm` for thin-walled loft/sweep shells."""
    if float(wall_mm) <= 0.0:
        return None
    return _offset_profile_2d(profile, float(wall_mm))


def _extrude_profile_drafted(
    occ,
    profile: dict[str, Any],
    mapper,
    dir_vec: tuple[float, float, float],
    w_start: float,
    depth_mm: float,
    draft_angle_deg: float,
) -> list[tuple[int, int]]:
    """Build a true analytical drafted solid (`draft_angle > 0` narrows inward along `dir_vec`).

    - `circle`: exact analytical `occ.addCone` (true Cone B-rep surface).
    - `rect` / `polygon` / `path`: exact ruled loft (`occ.addThruSections(..., makeSolid=True, makeRuled=True)`)
      between start wire and exact parallel-offset end wire (true planar walls + conical corner blends!).
    """
    ang = float(draft_angle_deg or 0.0)
    if abs(ang) <= 1e-6:
        surf = _add_profile_surface(occ, profile, mapper, w_start)
        return _extrude_surface(occ, surf, dir_vec, depth_mm)

    inset = float(depth_mm) * math.tan(math.radians(ang))
    ptype = str(profile.get("type") or "").lower()
    if ptype == "circle":
        r0 = float(profile["r"])
        r1 = r0 - inset
        if r1 <= 0.05:
            raise ValueError(
                f"圆轮廓拔模后顶面半径塌缩（r0={r0:.3f}, depth={depth_mm:.3f}, draft={ang:.2f}° -> r1={r1:.3f}）"
            )
        c0 = mapper(float(profile["cx"]), float(profile["cy"]), w_start)
        dx, dy, dz = dir_vec[0] * depth_mm, dir_vec[1] * depth_mm, dir_vec[2] * depth_mm
        cone_tag = occ.addCone(c0[0], c0[1], c0[2], dx, dy, dz, r0, r1)
        return [(3, cone_tag)]

    end_prof = _offset_profile_2d(profile, inset)
    if end_prof is None:
        raise ValueError(
            f"轮廓拔模后顶面自交或塌缩（type={ptype}, depth={depth_mm:.3f}, draft={ang:.2f}°, inset={inset:.3f} mm）"
        )

    def _map_end(u: float, v: float, w: float = 0.0) -> tuple[float, float, float]:
        bx, by, bz = mapper(u, v, w_start + w)
        return (bx + dir_vec[0] * depth_mm, by + dir_vec[1] * depth_mm, bz + dir_vec[2] * depth_mm)

    # For `rect` and `polygon`, build an exact analytical planar polyhedron (N+2 Plane faces)
    # instead of `addThruSections` so downstream fillets & `addThickSolid` shells stay 100% analytical!
    if ptype in ("rect", "polygon"):
        if ptype == "rect":
            rx, ry, rw, rh = float(profile["x"]), float(profile["y"]), float(profile["w"]), float(profile["h"])
            bot_2d = [(rx, ry), (rx + rw, ry), (rx + rw, ry + rh), (rx, ry + rh)]
            ex, ey, ew, eh = float(end_prof["x"]), float(end_prof["y"]), float(end_prof["w"]), float(end_prof["h"])
            top_2d = [(ex, ey), (ex + ew, ey), (ex + ew, ey + eh), (ex, ey + eh)]
        else:
            raw_b = [(float(p[0]), float(p[1])) for p in profile["points"]]
            bot_2d = []
            for pt in raw_b:
                if not bot_2d or math.hypot(pt[0] - bot_2d[-1][0], pt[1] - bot_2d[-1][1]) > 1e-6:
                    bot_2d.append(pt)
            if len(bot_2d) >= 2 and math.hypot(bot_2d[0][0] - bot_2d[-1][0], bot_2d[0][1] - bot_2d[-1][1]) <= 1e-6:
                bot_2d.pop()
            top_2d = [(float(p[0]), float(p[1])) for p in end_prof["points"]]
        if len(bot_2d) == len(top_2d) and len(bot_2d) >= 3:
            n_v = len(bot_2d)
            p_bot = [occ.addPoint(*mapper(u, v, w_start)) for u, v in bot_2d]
            p_top = [occ.addPoint(*_map_end(u, v, 0.0)) for u, v in top_2d]
            e_bot = [occ.addLine(p_bot[i], p_bot[(i + 1) % n_v]) for i in range(n_v)]
            e_top = [occ.addLine(p_top[i], p_top[(i + 1) % n_v]) for i in range(n_v)]
            e_side = [occ.addLine(p_bot[i], p_top[i]) for i in range(n_v)]
            faces = [
                occ.addPlaneSurface([occ.addCurveLoop(list(reversed([-e for e in e_bot])))]),
                occ.addPlaneSurface([occ.addCurveLoop(e_top)]),
            ]
            for i in range(n_v):
                j = (i + 1) % n_v
                faces.append(occ.addPlaneSurface([occ.addCurveLoop([e_bot[i], e_side[j], -e_top[i], -e_side[i]])]))
            sloop = occ.addSurfaceLoop(faces)
            vtag = occ.addVolume([sloop])
            return [(3, vtag)]

    w0 = _add_profile_wire(occ, profile, mapper, w_start)
    w1 = _add_profile_wire(occ, end_prof, _map_end, 0.0)
    out = occ.addThruSections([w0, w1], makeSolid=True, makeRuled=True)
    vols = [(d, t) for d, t in out if d == 3]
    if not vols:
        raise RuntimeError(f"OpenCASCADE 拔模放样未生成封闭实体（type={ptype}, draft={ang:.2f}°）")
    return vols


def _plane_basis(plane: str) -> tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]:
    """Return orthonormal (u_vec, v_vec, n_vec) matching `_plane_uv_to_world`."""
    pl = str(plane or "front").lower()
    if pl == "front":
        return (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)
    if pl == "right":
        return (0.0, 0.0, -1.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0)
    if pl == "top":
        return (1.0, 0.0, 0.0), (0.0, 0.0, -1.0), (0.0, 1.0, 0.0)
    return (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)


def _rodrigues_rotate(
    vec: tuple[float, float, float],
    axis: tuple[float, float, float],
    angle_rad: float,
) -> tuple[float, float, float]:
    """Rotate 3D vector `vec` around unit vector `axis` by `angle_rad`."""
    ax_len = math.hypot(axis[0], axis[1], axis[2]) or 1.0
    kx, ky, kz = axis[0] / ax_len, axis[1] / ax_len, axis[2] / ax_len
    vx, vy, vz = vec
    c = math.cos(angle_rad)
    s = math.sin(angle_rad)
    dot = kx * vx + ky * vy + kz * vz
    cx = ky * vz - kz * vy
    cy = kz * vx - kx * vz
    cz = kx * vy - ky * vx
    return (
        vx * c + cx * s + kx * dot * (1.0 - c),
        vy * c + cy * s + ky * dot * (1.0 - c),
        vz * c + cz * s + kz * dot * (1.0 - c),
    )


def _build_sweep_spine_wire(occ, sweep_path: dict[str, Any], *, extend_ends_mm: float = 0.0) -> int:
    """Convert normalized `sweep_geometry` 3D line/arc path into an OpenCASCADE wire tag."""
    try:
        from core import sweep_geometry as sweeps
    except ImportError:
        from src.core import sweep_geometry as sweeps

    segs = list(sweeps.segments(sweep_path))
    if not segs:
        raise ValueError("扫描路径为空")

    curves: list[int] = []
    pt_cache: dict[tuple[float, float, float], int] = {}

    def _pt(xyz: list[float] | tuple[float, float, float]) -> int:
        key = (round(float(xyz[0]), 5), round(float(xyz[1]), 5), round(float(xyz[2]), 5))
        if key not in pt_cache:
            pt_cache[key] = occ.addPoint(float(xyz[0]), float(xyz[1]), float(xyz[2]))
        return pt_cache[key]

    if extend_ends_mm > 1e-4:
        s0 = segs[0]
        t0 = s0["tangent_start"]
        p_pre = [s0["start"][k] - t0[k] * extend_ends_mm for k in range(3)]
        curves.append(occ.addLine(_pt(p_pre), _pt(s0["start"])))

    for seg in segs:
        if seg["type"] == "line":
            curves.append(occ.addLine(_pt(seg["start"]), _pt(seg["end"])))
        else:
            p_start = _pt(seg["start"])
            p_mid = occ.addPoint(float(seg["mid"][0]), float(seg["mid"][1]), float(seg["mid"][2]))
            p_end = _pt(seg["end"])
            curves.append(occ.addCircleArc(p_start, p_mid, p_end, center=False))

    if extend_ends_mm > 1e-4:
        sl = segs[-1]
        tl = sl["tangent_end"]
        p_post = [sl["end"][k] + tl[k] * extend_ends_mm for k in range(3)]
        curves.append(occ.addLine(_pt(sl["end"]), _pt(p_post)))

    return occ.addWire(curves, checkClosed=False)


def _build_helix_solids(occ, f: dict[str, Any]) -> list[tuple[int, int]]:
    """Build a true 3D helical spring, thread, or spiral groove solid using OpenCASCADE B-Spline + Pipe."""
    plane = str(f.get("plane") or "front").lower()
    start_off = float(f.get("start_offset") or 0.0)
    cx = float(f.get("cx") or 0.0)
    cy = float(f.get("cy") or 0.0)
    r0 = float(f["diameter"]) * 0.5
    pitch = float(f["pitch"])
    revs = float(f["revolutions"])
    cw = bool(f.get("clockwise", True))
    rev_dir = bool(f.get("reverse", False))
    start_ang = math.radians(float(f.get("start_angle") or 0.0))
    taper_tan = math.tan(math.radians(float(f.get("taper_angle") or 0.0)))
    sec = f["section"]
    orient = str(f.get("orientation") or "radial").strip().lower()

    u_vec, v_vec, n_vec = _plane_basis(plane)
    w_sign = -1.0 if rev_dir else 1.0
    ang_sign = -1.0 if cw else 1.0
    st = sec["type"]

    # S10 + v1.7.1: Fixed-radial helical `addThruSections` loft (zero B-spline convex-hull shrinkage & adaptive section density)
    if orient == "radial" and revs <= 16.0:
        steps_per_rev = 48 if revs <= 6.0 else (36 if revs <= 10.0 else 24)
        n_steps = max(12, int(round(revs * steps_per_rev)))
        if st == "rect":
            w_s, h_s = float(sec["w"]), float(sec["h"])
            scx, scy = float(sec.get("cx") or 0.0), float(sec.get("cy") or 0.0)
            poly_pts = [
                (scx - w_s * 0.5, scy - h_s * 0.5),
                (scx + w_s * 0.5, scy - h_s * 0.5),
                (scx + w_s * 0.5, scy + h_s * 0.5),
                (scx - w_s * 0.5, scy + h_s * 0.5),
            ]
        elif st == "polygon":
            raw_pts = [(float(p[0]), float(p[1])) for p in sec["points"]]
            if len(raw_pts) > 3 and math.hypot(raw_pts[0][0] - raw_pts[-1][0], raw_pts[0][1] - raw_pts[-1][1]) < 1e-7:
                raw_pts = raw_pts[:-1]
            poly_pts = raw_pts
        else:
            poly_pts = []
            r_wire = float(sec["diameter"]) * 0.5

        wires: list[int] = []
        for k in range(n_steps + 1):
            frac = k / n_steps
            theta = start_ang + ang_sign * (2.0 * math.pi * revs * frac)
            axial = pitch * revs * frac
            rk = r0 + axial * taper_tan
            ct, st_a = math.cos(theta), math.sin(theta)

            def _hpt(dr: float, da: float) -> int:
                u_p = cx + (rk + dr) * ct
                v_p = cy + (rk + dr) * st_a
                w_p = start_off + w_sign * axial + da
                x_p, y_p, z_p = _plane_uv_to_world(plane, u_p, v_p, w_p)
                return occ.addPoint(x_p, y_p, z_p)

            if st == "circle":
                # Seam-locked 4 quarter arcs eliminate circular loft twist completely
                ctr = _hpt(0.0, 0.0)
                c_pts = [_hpt(r_wire, 0.0), _hpt(0.0, r_wire), _hpt(-r_wire, 0.0), _hpt(0.0, -r_wire)]
                edges = [occ.addCircleArc(c_pts[j], ctr, c_pts[(j + 1) % 4]) for j in range(4)]
            else:
                v_tags = [_hpt(dr, da) for dr, da in poly_pts]
                edges = [occ.addLine(v_tags[j], v_tags[(j + 1) % len(v_tags)]) for j in range(len(v_tags))]
            wires.append(occ.addCurveLoop(edges))

        try:
            out = occ.addThruSections(wires, makeSolid=True, makeRuled=False, maxDegree=3)
            vols = [(d, t) for d, t in out if d == 3]
            if vols:
                return vols
        except Exception:
            pass  # Fall through to interpolating spline pipe below

    # Interpolating `addSpline` (NOT `addBSpline`!) + exact analytical start tangent for `normal` mode or >16 turns
    n_pts = max(36, min(2400, int(round(revs * 36.0)) + 1))
    pt_tags: list[int] = []
    for k in range(n_pts):
        frac = k / (n_pts - 1)
        theta = start_ang + ang_sign * (2.0 * math.pi * revs * frac)
        axial = pitch * revs * frac
        rk = max(0.2, r0 + axial * taper_tan)
        u = cx + rk * math.cos(theta)
        v = cy + rk * math.sin(theta)
        w = start_off + w_sign * axial
        x, y, z = _plane_uv_to_world(plane, u, v, w)
        pt_tags.append(occ.addPoint(x, y, z))

    spline = occ.addSpline(pt_tags)
    wire = occ.addWire([spline], checkClosed=False)

    # Exact analytical helix derivative at start_ang (eliminates first-chord tangent bias!)
    ca0, sa0 = math.cos(start_ang), math.sin(start_ang)
    p_start = _plane_uv_to_world(plane, cx + r0 * ca0, cy + r0 * sa0, start_off)
    du_dr = -r0 * sa0 * ang_sign * (2.0 * math.pi) + pitch * taper_tan * ca0
    dv_dr = r0 * ca0 * ang_sign * (2.0 * math.pi) + pitch * taper_tan * sa0
    dw_dr = w_sign * pitch
    tx = du_dr * u_vec[0] + dv_dr * v_vec[0] + dw_dr * n_vec[0]
    ty = du_dr * u_vec[1] + dv_dr * v_vec[1] + dw_dr * n_vec[1]
    tz = du_dr * u_vec[2] + dv_dr * v_vec[2] + dw_dr * n_vec[2]
    tl = math.hypot(tx, ty, tz) or 1.0
    t_vec = (tx / tl, ty / tl, tz / tl)

    rx = ca0 * u_vec[0] + sa0 * v_vec[0]
    ry = ca0 * u_vec[1] + sa0 * v_vec[1]
    rz = ca0 * u_vec[2] + sa0 * v_vec[2]
    r_dot_t = rx * t_vec[0] + ry * t_vec[1] + rz * t_vec[2]
    rx -= r_dot_t * t_vec[0]
    ry -= r_dot_t * t_vec[1]
    rz -= r_dot_t * t_vec[2]
    rl = math.hypot(rx, ry, rz) or 1.0
    r_vec = (rx / rl, ry / rl, rz / rl)
    b_vec = (
        t_vec[1] * r_vec[2] - t_vec[2] * r_vec[1],
        t_vec[2] * r_vec[0] - t_vec[0] * r_vec[2],
        t_vec[0] * r_vec[1] - t_vec[1] * r_vec[0],
    )

    def _sec_mapper(dr: float, da: float, w_local: float = 0.0) -> tuple[float, float, float]:
        return (
            p_start[0] + dr * r_vec[0] + da * b_vec[0] + w_local * t_vec[0],
            p_start[1] + dr * r_vec[1] + da * b_vec[1] + w_local * t_vec[1],
            p_start[2] + dr * r_vec[2] + da * b_vec[2] + w_local * t_vec[2],
        )

    if st == "circle":
        prof = {"type": "circle", "cx": 0.0, "cy": 0.0, "r": float(sec["diameter"]) * 0.5}
    elif st == "rect":
        w_s, h_s = float(sec["w"]), float(sec["h"])
        scx, scy = float(sec.get("cx") or 0.0), float(sec.get("cy") or 0.0)
        prof = {"type": "rect", "x": scx - w_s * 0.5, "y": scy - h_s * 0.5, "w": w_s, "h": h_s}
    else:
        prof = {"type": "polygon", "points": sec["points"]}

    surf = _add_profile_surface(occ, prof, _sec_mapper, 0.0)
    for tri in ("DiscreteTrihedron", "Frenet", ""):
        try:
            out = occ.addPipe([(2, surf)], wire, trihedron=tri)
            vols = [(d, t) for d, t in out if d == 3]
            if vols:
                return vols
        except Exception:
            continue
    raise RuntimeError("OpenCASCADE 螺旋管道扫掠失败（请检查螺距是否大于截面高度以避免自交）")


def _build_rib_solids(occ, gmsh, f: dict[str, Any], solids: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Build a structural reinforcement rib web from a 2D polyline on `plane` + `thickness`."""
    plane = str(f.get("plane") or "front").lower()
    start_off = float(f.get("start_offset") or 0.0)
    thickness = float(f["thickness"])
    side = str(f.get("side") or "both").lower()
    flip_mat = f.get("flip_material")
    pts = [(float(p[0]), float(p[1])) for p in f["points"]]

    # Close open 2-point rib segment into a triangle anchored on the interior corner toward the solid body
    if len(pts) == 2:
        (u0, v0), (u1, v1) = pts
        # Candidate right-angle corners for diagonal rib
        cand_a = (u0, v1)
        cand_b = (u1, v0)
        if abs(u0 - u1) < 1e-4 or abs(v0 - v1) < 1e-4:
            # Pure horizontal/vertical rib web: extrude as thin bar of thickness
            du, dv = u1 - u0, v1 - v0
            ln = math.hypot(du, dv) or 1.0
            pu, pv = -dv / ln * thickness * 0.5, du / ln * thickness * 0.5
            poly_pts = [[u0 - pu, v0 - pv], [u1 - pu, v1 - pv], [u1 + pu, v1 + pv], [u0 + pu, v0 + pv]]
        else:
            # Pick corner closest to true volume-weighted solid center of mass (or opposite if flip_material=True)
            chosen = cand_a
            if solids:
                occ.synchronize()
                tot_m = 0.0
                sx = sy = sz = 0.0
                for _d, vt in solids:
                    try:
                        m = float(occ.getMass(3, vt))
                        mx, my, mz = occ.getCenterOfMass(3, vt)
                        tot_m += m
                        sx += mx * m
                        sy += my * m
                        sz += mz * m
                    except Exception:
                        continue
                if tot_m > 1e-9:
                    cx_w, cy_w, cz_w = sx / tot_m, sy / tot_m, sz / tot_m
                else:
                    b = gmsh.model.getBoundingBox(-1, -1)
                    cx_w, cy_w, cz_w = 0.5 * (b[0] + b[3]), 0.5 * (b[1] + b[4]), 0.5 * (b[2] + b[5])
                pa_w = _plane_uv_to_world(plane, cand_a[0], cand_a[1], start_off)
                pb_w = _plane_uv_to_world(plane, cand_b[0], cand_b[1], start_off)
                da = math.dist(pa_w, (cx_w, cy_w, cz_w))
                db = math.dist(pb_w, (cx_w, cy_w, cz_w))
                chosen = cand_a if da <= db else cand_b
                if flip_mat is True:
                    chosen = cand_b if chosen == cand_a else cand_a
            poly_pts = [[u0, v0], [u1, v1], [chosen[0], chosen[1]]]
    else:
        poly_pts = [[u, v] for u, v in pts]

    _, _, n_vec = _plane_basis(plane)
    draft_deg = float(f.get("draft_angle") or 0.0)
    if abs(draft_deg) <= 1e-6:
        w0 = start_off - (thickness * 0.5 if side == "both" else (thickness if side == "right" else 0.0))
        mapper = lambda u, v, w=0.0: _plane_uv_to_world(plane, u, v, w0 + w)
        surf = _add_profile_surface(occ, {"type": "polygon", "points": poly_pts}, mapper, 0.0)
        return _extrude_surface(occ, surf, n_vec, thickness)

    # S13: True analytical planar drafted rib polyhedron!
    # Every vertex (u_i, v_i) narrows linearly in thickness along the rib height (v-axis)
    # from `thickness` at root `v_root` to `thickness - 2 * h_i * tan(draft)` at tip,
    # keeping BOTH side faces and ALL N rim faces 100% mathematically planar!
    clean_poly: list[tuple[float, float]] = []
    for p in poly_pts:
        pt = (float(p[0]), float(p[1]))
        if not clean_poly or math.hypot(pt[0] - clean_poly[-1][0], pt[1] - clean_poly[-1][1]) > 1e-6:
            clean_poly.append(pt)
    if len(clean_poly) >= 2 and math.hypot(clean_poly[0][0] - clean_poly[-1][0], clean_poly[0][1] - clean_poly[-1][1]) <= 1e-6:
        clean_poly.pop()
    vs = [p[1] for p in clean_poly]
    v_min, v_max = min(vs), max(vs)
    h_span = v_max - v_min
    tan_d = math.tan(math.radians(draft_deg))
    # Default root at v_min (rib stands upward in +v); if flip_material=True invert root to v_max
    root_at_min = not bool(flip_mat is True)
    # Ensure tip stays positive thickness
    if side == "both":
        w_mid = start_off
        if thickness - 2.0 * h_span * tan_d <= 0.15:
            raise ValueError(f"加强筋拔模后顶端厚度塌缩（thickness={thickness}, h={h_span:.2f}, draft={draft_deg}°）")
    else:
        if thickness - h_span * tan_d <= 0.15:
            raise ValueError(f"单侧加强筋拔模后顶端厚度塌缩（thickness={thickness}, h={h_span:.2f}, draft={draft_deg}°）")
        w_mid = start_off

    pts_pos: list[int] = []
    pts_neg: list[int] = []
    for u, v in clean_poly:
        h_i = (v - v_min) if root_at_min else (v_max - v)
        if side == "both":
            hw = 0.5 * thickness - h_i * tan_d
            wp, wn = w_mid + hw, w_mid - hw
        elif side == "right":
            wp, wn = start_off, start_off - (thickness - h_i * tan_d)
        else:
            wp, wn = start_off + (thickness - h_i * tan_d), start_off
        pts_pos.append(occ.addPoint(*_plane_uv_to_world(plane, u, v, wp)))
        pts_neg.append(occ.addPoint(*_plane_uv_to_world(plane, u, v, wn)))

    n_v = len(clean_poly)
    e_pos = [occ.addLine(pts_pos[i], pts_pos[(i + 1) % n_v]) for i in range(n_v)]
    e_neg = [occ.addLine(pts_neg[i], pts_neg[(i + 1) % n_v]) for i in range(n_v)]
    e_cross = [occ.addLine(pts_neg[i], pts_pos[i]) for i in range(n_v)]

    faces: list[int] = [
        occ.addPlaneSurface([occ.addCurveLoop(e_pos)]),
        occ.addPlaneSurface([occ.addCurveLoop(list(reversed([-e for e in e_neg])))]),
    ]
    for i in range(n_v):
        j = (i + 1) % n_v
        loop_rim = occ.addCurveLoop([e_neg[i], e_cross[j], -e_pos[i], -e_cross[i]])
        faces.append(occ.addPlaneSurface([loop_rim]))
    sloop = occ.addSurfaceLoop(faces)
    vtag = occ.addVolume([sloop])
    return [(3, vtag)]


def _compute_oriented_loft_frames(
    secs: list[dict[str, Any]],
) -> list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]:
    """Build twist-free Bishop / parallel-transport orthonormal frames (origin, u, v, n) for 3D loft sections."""
    frames: list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]] = []
    prev_n: tuple[float, float, float] | None = None
    prev_u: tuple[float, float, float] | None = None
    for sec in secs:
        org = (float(sec["origin"][0]), float(sec["origin"][1]), float(sec["origin"][2]))
        nx, ny, nz = (float(sec["normal"][0]), float(sec["normal"][1]), float(sec["normal"][2]))
        nl = math.hypot(nx, ny, nz) or 1.0
        n_vec = (nx / nl, ny / nl, nz / nl)
        if sec.get("u_axis"):
            raw_u = (float(sec["u_axis"][0]), float(sec["u_axis"][1]), float(sec["u_axis"][2]))
            dot_un = raw_u[0] * n_vec[0] + raw_u[1] * n_vec[1] + raw_u[2] * n_vec[2]
            ux, uy, uz = raw_u[0] - dot_un * n_vec[0], raw_u[1] - dot_un * n_vec[1], raw_u[2] - dot_un * n_vec[2]
            ul = math.hypot(ux, uy, uz) or 1.0
            u_vec = (ux / ul, uy / ul, uz / ul)
        elif prev_n is None or prev_u is None:
            # Prefer world +Z as initial U when curve lies in XY plane (zero twist across 360° planar bends!)
            ref = (0.0, 0.0, 1.0) if abs(n_vec[2]) < 0.9 else (1.0, 0.0, 0.0)
            dot_rn = ref[0] * n_vec[0] + ref[1] * n_vec[1] + ref[2] * n_vec[2]
            ux, uy, uz = ref[0] - dot_rn * n_vec[0], ref[1] - dot_rn * n_vec[1], ref[2] - dot_rn * n_vec[2]
            ul = math.hypot(ux, uy, uz) or 1.0
            u_vec = (ux / ul, uy / ul, uz / ul)
        else:
            # Parallel-transport prev_u from prev_n to n_vec via minimal Rodrigues rotation
            cx = prev_n[1] * n_vec[2] - prev_n[2] * n_vec[1]
            cy = prev_n[2] * n_vec[0] - prev_n[0] * n_vec[2]
            cz = prev_n[0] * n_vec[1] - prev_n[1] * n_vec[0]
            cl = math.hypot(cx, cy, cz)
            dot_nn = max(-1.0, min(1.0, prev_n[0] * n_vec[0] + prev_n[1] * n_vec[1] + prev_n[2] * n_vec[2]))
            if cl > 1e-8:
                ang = math.atan2(cl, dot_nn)
                u_cand = _rodrigues_rotate(prev_u, (cx / cl, cy / cl, cz / cl), ang)
            else:
                u_cand = prev_u
            dot_un = u_cand[0] * n_vec[0] + u_cand[1] * n_vec[1] + u_cand[2] * n_vec[2]
            ux, uy, uz = u_cand[0] - dot_un * n_vec[0], u_cand[1] - dot_un * n_vec[1], u_cand[2] - dot_un * n_vec[2]
            ul = math.hypot(ux, uy, uz) or 1.0
            u_vec = (ux / ul, uy / ul, uz / ul)
        v_vec = (
            n_vec[1] * u_vec[2] - n_vec[2] * u_vec[1],
            n_vec[2] * u_vec[0] - n_vec[0] * u_vec[2],
            n_vec[0] * u_vec[1] - n_vec[1] * u_vec[0],
        )
        frames.append((org, u_vec, v_vec, n_vec))
        prev_n, prev_u = n_vec, u_vec
    return frames


def _build_angled_solids(occ, f: dict[str, Any], diag_mm: float) -> list[tuple[int, int]]:
    """Build an extrude or cut solid on an arbitrarily offset and tilted datum plane."""
    bp = str(f.get("base_plane") or f.get("plane") or "front").lower()
    poff = float(f.get("plane_offset") or 0.0)
    taxis_name = str(f.get("tilt_axis") or "x").lower()
    tangle_rad = math.radians(float(f["tilt_angle"]))
    mode = str(f.get("mode") or "extrude").lower()
    rev = bool(f.get("reverse", False))

    u0, v0, n0 = _plane_basis(bp)
    rot_axis = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}[taxis_name]

    u_rot = _rodrigues_rotate(u0, rot_axis, tangle_rad)
    v_rot = _rodrigues_rotate(v0, rot_axis, tangle_rad)
    n_rot = _rodrigues_rotate(n0, rot_axis, tangle_rad)

    raw_origin = f.get("origin")
    if isinstance(raw_origin, (list, tuple)) and len(raw_origin) == 3:
        ox, oy, oz = float(raw_origin[0]), float(raw_origin[1]), float(raw_origin[2])
        origin = (ox + n_rot[0] * poff, oy + n_rot[1] * poff, oz + n_rot[2] * poff)
    else:
        origin = (n0[0] * poff, n0[1] * poff, n0[2] * poff)

    def _tilted_mapper(u: float, v: float, w: float = 0.0) -> tuple[float, float, float]:
        return (
            origin[0] + u * u_rot[0] + v * v_rot[0] + w * n_rot[0],
            origin[1] + u * u_rot[1] + v * v_rot[1] + w * n_rot[1],
            origin[2] + u * u_rot[2] + v * v_rot[2] + w * n_rot[2],
        )

    if mode == "cut":
        dep = (diag_mm + 40.0) if f.get("through") else float(f.get("depth") or (diag_mm + 20.0))
        sgn = 1.0 if rev else -1.0
        lead = _THROUGH_LEAD_MM if f.get("through") else 0.0
        surf = _add_profile_surface(occ, f["profile"], _tilted_mapper, -sgn * lead)
        return _extrude_surface(occ, surf, (n_rot[0] * sgn, n_rot[1] * sgn, n_rot[2] * sgn), dep + lead)

    dep = float(f["depth"])
    sgn = -1.0 if rev else 1.0
    surf = _add_profile_surface(occ, f["profile"], _tilted_mapper, 0.0)
    return _extrude_surface(occ, surf, (n_rot[0] * sgn, n_rot[1] * sgn, n_rot[2] * sgn), dep)


def _profile_distance_2d(profile: dict[str, Any] | None, u: float, v: float) -> float | None:
    """Exact 2D distance from point (u, v) to a feature's outer sketch contour (mm), or None if unknown."""
    if not isinstance(profile, dict):
        return None
    ptype = str(profile.get("type") or "").lower()
    if ptype == "path":
        try:
            return float(paths.distance_to_path(profile, u, v))
        except Exception:
            return None
    if ptype == "circle":
        cx, cy = float(profile.get("cx", 0.0)), float(profile.get("cy", 0.0))
        r = float(profile.get("r", float(profile.get("diameter", 0.0)) * 0.5))
        return abs(math.hypot(u - cx, v - cy) - r)
    if ptype == "rect":
        x0, y0 = float(profile["x"]), float(profile["y"])
        x1, y1 = x0 + float(profile["w"]), y0 + float(profile["h"])
        dx = max(x0 - u, 0.0, u - x1)
        dy = max(y0 - v, 0.0, v - y1)
        if dx > 0.0 or dy > 0.0:
            return math.hypot(dx, dy)
        return min(u - x0, x1 - u, v - y0, y1 - v)
    if ptype == "polygon":
        pts = profile.get("points") or []
        if len(pts) < 3:
            return None
        best = float("inf")
        n = len(pts)
        for i in range(n):
            ax, ay = float(pts[i][0]), float(pts[i][1])
            bx, by = float(pts[(i + 1) % n][0]), float(pts[(i + 1) % n][1])
            vx, vy = bx - ax, by - ay
            l2 = vx * vx + vy * vy
            t = 0.0 if l2 <= 1e-12 else max(0.0, min(1.0, ((u - ax) * vx + (v - ay) * vy) / l2))
            best = min(best, math.hypot(u - (ax + t * vx), v - (ay + t * vy)))
        return best
    return None


def _match_open_faces_for_shell(gmsh, open_faces: list[dict[str, Any]], states: dict[str, dict[str, Any]]) -> list[int]:
    """Resolve `open_faces` references (e.g. `B1.top`) to matching OpenCASCADE surface tags."""
    matched: list[int] = []
    surfs = gmsh.model.getEntities(2)
    for fref in open_faces:
        info = refmod.resolve_face(fref, states)
        nx, ny, nz = (float(c) for c in info["normal"])
        ox, oy, oz = refmod.local_uv_to_model(info, 0.0, 0.0)
        plane_val = ox * nx + oy * ny + oz * nz
        for _, stag in surfs:
            sb = gmsh.model.getBoundingBox(2, stag)
            # Check if planar surface lies strictly on the referenced face plane
            c_min = sb[0] * nx + sb[1] * ny + sb[2] * nz
            c_max = sb[3] * nx + sb[4] * ny + sb[5] * nz
            lo, hi = min(c_min, c_max), max(c_min, c_max)
            if abs(hi - lo) < 0.25 and abs(0.5 * (lo + hi) - plane_val) < 0.35:
                if stag not in matched:
                    matched.append(stag)
    return matched


def _extrude_surface(occ, surf_tag: int, normal: tuple[float, float, float], depth_mm: float) -> list[tuple[int, int]]:
    nx, ny, nz = normal
    out = occ.extrude([(2, surf_tag)], nx * depth_mm, ny * depth_mm, nz * depth_mm)
    return [(d, t) for d, t in out if d == 3]


def _rot2d(u: float, v: float, ang_rad: float) -> tuple[float, float]:
    c, s = math.cos(ang_rad), math.sin(ang_rad)
    return (u * c - v * s, u * s + v * c)


def _make_leg_cutout_profile_2d(cutout: dict[str, Any]) -> dict[str, Any]:
    """Build a 2D closed profile centered at (0,0) in leg-local (s, w) coordinates."""
    ctype = str(cutout.get("type") or "circle").lower()
    if ctype == "circle":
        return {"type": "circle", "cx": 0.0, "cy": 0.0, "r": float(cutout["diameter"]) * 0.5}
    ang_r = math.radians(float(cutout.get("angle_deg") or 0.0))
    clen = float(cutout["length"])
    cwid = float(cutout["width"])
    if ctype == "slot":
        r = cwid * 0.5
        hs = (clen - cwid) * 0.5
        p0 = _rot2d(-hs, -r, ang_r)
        p1 = _rot2d(hs, -r, ang_r)
        c1 = _rot2d(hs, 0.0, ang_r)
        p2 = _rot2d(hs, r, ang_r)
        p3 = _rot2d(-hs, r, ang_r)
        c2 = _rot2d(-hs, 0.0, ang_r)
        return paths.normalize_path({
            "type": "path",
            "start": [p0[0], p0[1]],
            "segments": [
                {"type": "line", "to": [p1[0], p1[1]]},
                {"type": "arc", "center": [c1[0], c1[1]], "to": [p2[0], p2[1]], "clockwise": False},
                {"type": "line", "to": [p3[0], p3[1]]},
                {"type": "arc", "center": [c2[0], c2[1]], "to": [p0[0], p0[1]], "clockwise": False},
            ],
        })
    # rect (with optional fillet_r)
    hl, hw = clen * 0.5, cwid * 0.5
    corners = [_rot2d(u, v, ang_r) for u, v in ((-hl, -hw), (hl, -hw), (hl, hw), (-hl, hw))]
    fr = float(cutout.get("fillet_r") or 0.0)
    if fr > 1e-4:
        return paths.normalize_path({
            "type": "path",
            "start": [corners[0][0], corners[0][1]],
            "segments": [
                {"type": "line", "to": [corners[1][0], corners[1][1]], "fillet_r": fr},
                {"type": "line", "to": [corners[2][0], corners[2][1]], "fillet_r": fr},
                {"type": "line", "to": [corners[3][0], corners[3][1]], "fillet_r": fr},
                {"type": "line", "to": [corners[0][0], corners[0][1]], "fillet_r": fr},
            ],
        })
    return {"type": "polygon", "points": [[p[0], p[1]] for p in corners]}


def _build_bent_sheet_metal_solid(
    occ,
    *,
    plane: str,
    bend_points: list[list[float]],
    width_mm: float,
    thickness_mm: float,
    bend_radius_mm: float,
    leg_cutouts: list[dict[str, Any]] | None = None,
) -> tuple[list[tuple[int, int]], dict[str, Any]]:
    """Build a true bent sheet-metal 3D solid with exact analytical circular bend arcs (inner R and outer R+t)
    supporting arbitrary L, U, Z, hat-channel (alternating UP/DOWN bends) and non-90deg oblique bends,
    plus local-normal bent-leg cutouts (circle / obround slot / filleted rect)."""
    pts = [(float(p[0]), float(p[1])) for p in bend_points]
    t = float(thickness_mm)
    r_in = max(float(bend_radius_mm), 0.1)
    r_out = r_in + t

    n_seg = len(pts) - 1
    dirs: list[tuple[float, float]] = []
    seg_lens: list[float] = []
    for a, b in zip(pts[:-1], pts[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        ln = math.hypot(dx, dy)
        if ln < 1e-6:
            raise ValueError("钣金折弯路径包含零长度线段")
        dirs.append((dx / ln, dy / ln))
        seg_lens.append(ln)

    # Consistent sheet-side reference orientation: Side-A = polyline `pts`, Side-B = `pts + t * ref_normal(d)`
    cross_sum = sum(d0[0] * d1[1] - d0[1] * d1[0] for d0, d1 in zip(dirs[:-1], dirs[1:]))
    ref_sign = 1.0 if cross_sum >= 0.0 else -1.0

    def _ref_normal(d: tuple[float, float]) -> tuple[float, float]:
        return (ref_sign * d[1], -ref_sign * d[0])

    # Precompute exact per-corner tangency & arc centers handling BOTH UP (same_side) and DOWN (opposite) bends!
    corner_info: list[dict[str, Any]] = []
    bend_angles_deg: list[float] = []
    bend_directions: list[str] = []
    for i in range(1, len(pts) - 1):
        d_prev, d_next = dirs[i - 1], dirs[i]
        cross_i = d_prev[0] * d_next[1] - d_prev[1] * d_next[0]
        dot_val = max(-1.0, min(1.0, d_prev[0] * d_next[0] + d_prev[1] * d_next[1]))
        turn_rad = math.acos(dot_val)
        bend_angles_deg.append(round(math.degrees(turn_rad), 3))
        if turn_rad < 1e-4:
            ni = _ref_normal(d_next)
            bend_directions.append("UP")
            corner_info.append({"straight": True, "a": pts[i], "b": (pts[i][0] + ni[0] * t, pts[i][1] + ni[1] * t)})
            continue

        same_side = (cross_i * ref_sign) >= 0.0
        bend_directions.append("UP" if same_side else "DOWN")
        n_prev = _ref_normal(d_prev)
        n_next = _ref_normal(d_next)
        if same_side:
            # Concave on Side-A (radius r_in), convex on Side-B (radius r_out)
            sb_a = r_in * math.tan(turn_rad * 0.5)
            a_in = (pts[i][0] - d_prev[0] * sb_a, pts[i][1] - d_prev[1] * sb_a)
            a_out = (pts[i][0] + d_next[0] * sb_a, pts[i][1] + d_next[1] * sb_a)
            cx = a_in[0] - n_prev[0] * r_in
            cy = a_in[1] - n_prev[1] * r_in
            b_in = (cx + n_prev[0] * r_out, cy + n_prev[1] * r_out)
            b_out = (cx + n_next[0] * r_out, cy + n_next[1] * r_out)
        else:
            # Opposite bend: convex on Side-A (radius r_out), concave on Side-B (radius r_in)
            sb_a = r_out * math.tan(turn_rad * 0.5)
            a_in = (pts[i][0] - d_prev[0] * sb_a, pts[i][1] - d_prev[1] * sb_a)
            a_out = (pts[i][0] + d_next[0] * sb_a, pts[i][1] + d_next[1] * sb_a)
            cx = a_in[0] + n_prev[0] * r_out
            cy = a_in[1] + n_prev[1] * r_out
            b_in = (cx - n_prev[0] * r_in, cy - n_prev[1] * r_in)
            b_out = (cx - n_next[0] * r_in, cy - n_next[1] * r_in)

        corner_info.append({
            "straight": False,
            "center": (cx, cy),
            "a_in": a_in,
            "a_out": a_out,
            "b_in": b_in,
            "b_out": b_out,
            "cw_a": (cross_i < 0.0),
            "cw_b_rev": (cross_i > 0.0),
        })

    # Assemble exact analytical closed `path` (line + circular arc segments!) for smooth cylindrical bend faces
    n0 = _ref_normal(dirs[0])
    n_last = _ref_normal(dirs[-1])
    b_start = (pts[0][0] + n0[0] * t, pts[0][1] + n0[1] * t)
    b_end = (pts[-1][0] + n_last[0] * t, pts[-1][1] + n_last[1] * t)

    segs: list[dict[str, Any]] = []
    cur = pts[0]

    def _add_line_to(pt: tuple[float, float]) -> None:
        nonlocal cur
        if math.hypot(pt[0] - cur[0], pt[1] - cur[1]) > 1e-6:
            segs.append({"type": "line", "to": [pt[0], pt[1]]})
            cur = pt

    # Side-A forward
    for ci in corner_info:
        if ci["straight"]:
            _add_line_to(ci["a"])
        else:
            _add_line_to(ci["a_in"])
            segs.append({
                "type": "arc",
                "center": [ci["center"][0], ci["center"][1]],
                "to": [ci["a_out"][0], ci["a_out"][1]],
                "clockwise": bool(ci["cw_a"]),
            })
            cur = ci["a_out"]
    _add_line_to(pts[-1])
    # End cap to Side-B
    _add_line_to(b_end)
    # Side-B reversed
    for ci in reversed(corner_info):
        if ci["straight"]:
            _add_line_to(ci["b"])
        else:
            _add_line_to(ci["b_out"])
            segs.append({
                "type": "arc",
                "center": [ci["center"][0], ci["center"][1]],
                "to": [ci["b_in"][0], ci["b_in"][1]],
                "clockwise": bool(ci["cw_b_rev"]),
            })
            cur = ci["b_in"]
    _add_line_to(b_start)
    _add_line_to(pts[0])

    strip_prof = paths.normalize_path({"type": "path", "start": [pts[0][0], pts[0][1]], "segments": segs})
    mapper = lambda u, v, w=0.0: _plane_uv_to_world(plane, u, v, w)
    surf = _add_profile_surface(occ, strip_prof, mapper, 0.0)
    vols = _extrude_surface(occ, surf, _plane_normal(plane), float(width_mm))

    # Punch any declared bent-leg cutouts strictly normal to each bent leg (only thickness + 1mm -> never pierces opposite legs!)
    if leg_cutouts and vols:
        u_vec, v_vec, w_vec = _plane_basis(plane)
        punch_vols: list[tuple[int, int]] = []
        for rc in leg_cutouts:
            leg_i = int(rc["leg"])
            d_j = dirs[leg_i]
            n_j = _ref_normal(d_j)
            s_mm = float(rc["s_mm"])
            w_mm = float(rc["w_mm"])
            orig = _plane_uv_to_world(plane, pts[leg_i][0] + s_mm * d_j[0], pts[leg_i][1] + s_mm * d_j[1], w_mm)
            e_s = (d_j[0] * u_vec[0] + d_j[1] * v_vec[0], d_j[0] * u_vec[1] + d_j[1] * v_vec[1], d_j[0] * u_vec[2] + d_j[1] * v_vec[2])
            e_w = w_vec
            e_n = (n_j[0] * u_vec[0] + n_j[1] * v_vec[0], n_j[0] * u_vec[1] + n_j[1] * v_vec[1], n_j[0] * u_vec[2] + n_j[1] * v_vec[2])

            def _cut_mapper(ls: float, lw: float, ln_off: float = 0.0, o=orig, es=e_s, ew=e_w, en=e_n):
                return (
                    o[0] + ls * es[0] + lw * ew[0] + ln_off * en[0],
                    o[1] + ls * es[1] + lw * ew[1] + ln_off * en[1],
                    o[2] + ls * es[2] + lw * ew[2] + ln_off * en[2],
                )

            cprof = _make_leg_cutout_profile_2d(rc)
            csurf = _add_profile_surface(occ, cprof, _cut_mapper, -0.5)
            punch_vols.extend(_extrude_surface(occ, csurf, e_n, t + 1.0))
        if punch_vols:
            cut_res, _ = occ.cut(vols, punch_vols, removeObject=True, removeTool=True)
            vols = [(d, tg) for d, tg in (cut_res or []) if d == 3]

    outer_legs = [
        seg_lens[idx] + (t if (idx == 0 or idx == n_seg - 1) else 2.0 * t)
        for idx in range(n_seg)
    ] if n_seg >= 2 else seg_lens
    meta = {
        "inner_legs_mm": [round(x, 3) for x in seg_lens],
        "outer_legs_mm": [round(x, 3) for x in outer_legs],
        "bend_angles_deg": bend_angles_deg,
        "bend_directions": bend_directions,
    }
    return vols, meta


def write_sheet_metal_flat_dxf(
    dxf_path: Path,
    flat_length_mm: float,
    width_mm: float,
    bend_positions_mm: list[float],
    *,
    bend_directions: list[str] | None = None,
    bend_angles_deg: list[float] | None = None,
    flat_cutouts: list[dict[str, Any]] | None = None,
) -> Path:
    """Write a true 1:1 ASCII R12 DXF with OUTER_CONTOUR, INNER_CUTOUTS (holes/slots/windows),
    BEND_LINES (UP=green / DOWN=blue), and BEND_NOTES layers for CNC laser cutting & press-brake."""
    L = float(flat_length_mm)
    W = float(width_mm)
    lines = [
        "0", "SECTION",
        "2", "HEADER",
        "9", "$INSUNITS", "70", "4",  # 4 = Millimeters
        "0", "ENDSEC",
        "0", "SECTION",
        "2", "TABLES",
        "0", "TABLE", "2", "LAYER", "70", "4",
        "0", "LAYER", "2", "OUTER_CONTOUR", "70", "0", "62", "7", "6", "CONTINUOUS",
        "0", "LAYER", "2", "INNER_CUTOUTS", "70", "0", "62", "1", "6", "CONTINUOUS",
        "0", "LAYER", "2", "BEND_LINES", "70", "0", "62", "5", "6", "DASHED",
        "0", "LAYER", "2", "BEND_NOTES", "70", "0", "62", "3", "6", "CONTINUOUS",
        "0", "ENDTAB",
        "0", "ENDSEC",
        "0", "SECTION",
        "2", "ENTITIES",
    ]

    def _add_line(layer: str, x1: float, y1: float, x2: float, y2: float, color: int | None = None):
        lines.extend(["0", "LINE", "8", layer])
        if color is not None:
            lines.extend(["62", str(color)])
        lines.extend([
            "10", f"{x1:.4f}", "20", f"{y1:.4f}", "30", "0.0000",
            "11", f"{x2:.4f}", "21", f"{y2:.4f}", "31", "0.0000",
        ])

    def _add_circle(layer: str, cx: float, cy: float, r: float):
        lines.extend([
            "0", "CIRCLE", "8", layer,
            "10", f"{cx:.4f}", "20", f"{cy:.4f}", "30", "0.0000",
            "40", f"{r:.4f}",
        ])

    def _add_arc(layer: str, cx: float, cy: float, r: float, a0_deg: float, a1_deg: float):
        lines.extend([
            "0", "ARC", "8", layer,
            "10", f"{cx:.4f}", "20", f"{cy:.4f}", "30", "0.0000",
            "40", f"{r:.4f}",
            "50", f"{a0_deg % 360.0:.4f}",
            "51", f"{a1_deg % 360.0:.4f}",
        ])

    def _add_text(layer: str, x: float, y: float, text: str, height: float = 2.5):
        lines.extend([
            "0", "TEXT", "8", layer,
            "10", f"{x:.4f}", "20", f"{y:.4f}", "30", "0.0000",
            "40", f"{height:.2f}",
            "1", text,
        ])

    # 4 outer laser-cut boundary lines (1:1 mm)
    _add_line("OUTER_CONTOUR", 0.0, 0.0, L, 0.0)
    _add_line("OUTER_CONTOUR", L, 0.0, L, W)
    _add_line("OUTER_CONTOUR", L, W, 0.0, W)
    _add_line("OUTER_CONTOUR", 0.0, W, 0.0, 0.0)

    # Interior bend lines (color 3=green UP, 5=blue DOWN) + shop-floor press-brake callouts
    for b_idx, bx in enumerate(bend_positions_mm):
        if 0.0 < float(bx) < L:
            bdir = (bend_directions[b_idx] if bend_directions and b_idx < len(bend_directions) else "UP")
            bang = (bend_angles_deg[b_idx] if bend_angles_deg and b_idx < len(bend_angles_deg) else 90.0)
            _add_line("BEND_LINES", float(bx), 0.0, float(bx), W, color=(3 if bdir == "UP" else 5))
            _add_text("BEND_NOTES", float(bx) + 1.0, W + 2.0, f"B{b_idx + 1} {bdir} {bang:g}deg")

    # Unfolded interior holes, obround slots, and rectangular windows on INNER_CUTOUTS
    for fc in (flat_cutouts or []):
        cx, cy = float(fc["flat_center_mm"][0]), float(fc["flat_center_mm"][1])
        ctype = str(fc.get("type") or "circle").lower()
        if ctype == "circle":
            _add_circle("INNER_CUTOUTS", cx, cy, float(fc["diameter"]) * 0.5)
        else:
            prof_2d = _make_leg_cutout_profile_2d(fc)
            if prof_2d["type"] == "polygon":
                pts_c = [(cx + p[0], cy + p[1]) for p in prof_2d["points"]]
                for k in range(len(pts_c)):
                    pa, pb = pts_c[k], pts_c[(k + 1) % len(pts_c)]
                    _add_line("INNER_CUTOUTS", pa[0], pa[1], pb[0], pb[1])
            elif prof_2d["type"] == "path":
                cur_p = (cx + prof_2d["start"][0], cy + prof_2d["start"][1])
                for seg in prof_2d["segments"]:
                    if seg["type"] == "line":
                        nxt = (cx + seg["to"][0], cy + seg["to"][1])
                        _add_line("INNER_CUTOUTS", cur_p[0], cur_p[1], nxt[0], nxt[1])
                        cur_p = nxt
                    elif seg["type"] == "arc":
                        acx, acy = cx + seg["center"][0], cy + seg["center"][1]
                        nxt = (cx + seg["to"][0], cy + seg["to"][1])
                        rad = math.hypot(cur_p[0] - acx, cur_p[1] - acy)
                        a0 = math.degrees(math.atan2(cur_p[1] - acy, cur_p[0] - acx))
                        a1 = math.degrees(math.atan2(nxt[1] - acy, nxt[0] - acx))
                        if seg.get("clockwise"):
                            _add_arc("INNER_CUTOUTS", acx, acy, rad, a1, a0)
                        else:
                            _add_arc("INNER_CUTOUTS", acx, acy, rad, a0, a1)
                        cur_p = nxt

    lines.extend(["0", "ENDSEC", "0", "EOF", ""])
    dxf_path.parent.mkdir(parents=True, exist_ok=True)
    dxf_path.write_text("\n".join(lines), encoding="utf-8")
    return dxf_path


def _build_sheet_metal_box_solid(
    occ,
    *,
    plane: str,
    profile: dict[str, Any],
    thickness_mm: float,
    bend_radius_mm: float,
    k_factor: float,
    box_flanges: dict[str, float],
    corner_gap_mm: float,
    corner_relief_r_mm: float,
) -> tuple[list[tuple[int, int]], dict[str, Any]]:
    """Build a watertight 4-sided bent sheet-metal box with cylindrical bends, corner reliefs & laser-seam tabs."""
    x0 = float(profile["x"])
    y0 = float(profile["y"])
    W = float(profile["w"])
    H = float(profile["h"])
    t = float(thickness_mm)
    R = max(float(bend_radius_mm), 0.1)
    ossb = R + t
    gap = float(corner_gap_mm)
    ov = 0.05

    has_w = "west" in box_flanges
    has_e = "east" in box_flanges
    has_s = "south" in box_flanges
    has_n = "north" in box_flanges

    x_in_lo = x0 + (ossb if has_w else 0.0)
    x_in_hi = x0 + W - (ossb if has_e else 0.0)
    y_in_lo = y0 + (ossb if has_s else 0.0)
    y_in_hi = y0 + H - (ossb if has_n else 0.0)

    def _p3(u: float, v: float, w: float) -> tuple[float, float, float]:
        return _plane_uv_to_world(plane, u, v, w)

    def _add_prism_uv(u0: float, u1: float, v0: float, v1: float, w0: float, w1: float) -> list[tuple[int, int]]:
        pts_u = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
        pt_t = [occ.addPoint(*_p3(u, v, w0)) for u, v in pts_u]
        lns = [occ.addLine(pt_t[k], pt_t[(k + 1) % 4]) for k in range(4)]
        sf = occ.addPlaneSurface([occ.addCurveLoop(lns)])
        nrm = _plane_normal(plane)
        return _extrude_surface(occ, sf, nrm, w1 - w0)

    # 1. Central flat base floor
    part_vols: list[tuple[int, int]] = []
    part_vols.extend(_add_prism_uv(x_in_lo, x_in_hi, y_in_lo, y_in_hi, 0.0, t))

    def _add_bent_flange(side: str, h_side: float) -> list[tuple[int, int]]:
        # Local 2D cross-section in (s, z): s=0 inner bend tangent, s=+ossb outer wall face, z=0..h_side
        def _sz_to_3d(s: float, z: float, span_coord: float) -> tuple[float, float, float]:
            if side == "east":
                return _p3(x_in_hi + s, span_coord, z)
            if side == "west":
                return _p3(x_in_lo - s, span_coord, z)
            if side == "north":
                return _p3(span_coord, y_in_hi + s, z)
            return _p3(span_coord, y_in_lo - s, z)

        if side in ("east", "west"):
            span_lo, span_hi = y_in_lo, y_in_hi
            p_span0 = _p3(0.0, span_lo, 0.0)
            p_span1 = _p3(0.0, span_hi, 0.0)
        else:
            span_lo, span_hi = x_in_lo, x_in_hi
            p_span0 = _p3(span_lo, 0.0, 0.0)
            p_span1 = _p3(span_hi, 0.0, 0.0)
        ext_vec = (p_span1[0] - p_span0[0], p_span1[1] - p_span0[1], p_span1[2] - p_span0[2])

        # Exact analytical 90-deg bent flange contour on start plane span_coord = span_lo
        p_ov0 = occ.addPoint(*_sz_to_3d(-ov, 0.0, span_lo))
        p_b0 = occ.addPoint(*_sz_to_3d(0.0, 0.0, span_lo))
        p_ctr = occ.addPoint(*_sz_to_3d(0.0, ossb, span_lo))
        p_out_b = occ.addPoint(*_sz_to_3d(ossb, ossb, span_lo))
        p_out_t = occ.addPoint(*_sz_to_3d(ossb, h_side, span_lo))
        p_in_t = occ.addPoint(*_sz_to_3d(R, h_side, span_lo))
        p_in_b = occ.addPoint(*_sz_to_3d(R, ossb, span_lo))
        p_b1 = occ.addPoint(*_sz_to_3d(0.0, t, span_lo))
        p_ov1 = occ.addPoint(*_sz_to_3d(-ov, t, span_lo))

        c_list = [
            occ.addLine(p_ov0, p_b0),
            occ.addCircleArc(p_b0, p_ctr, p_out_b),
            occ.addLine(p_out_b, p_out_t),
            occ.addLine(p_out_t, p_in_t),
            occ.addLine(p_in_t, p_in_b),
            occ.addCircleArc(p_in_b, p_ctr, p_b1),
            occ.addLine(p_b1, p_ov1),
            occ.addLine(p_ov1, p_ov0),
        ]
        cl = occ.addCurveLoop(c_list)
        sf = occ.addPlaneSurface([cl])
        out = occ.extrude([(2, sf)], ext_vec[0], ext_vec[1], ext_vec[2])
        f_vols = [(d, tag) for d, tag in out if d == 3]

        # Upper vertical wing tabs extending past bend zone to close adjacent flange corners to exact `corner_gap_mm`
        wing_ext = R - gap
        if wing_ext > 0.08 and h_side > ossb + 0.05:
            if side == "north":
                if has_w:
                    f_vols.extend(_add_prism_uv(x0 + t + gap, x_in_lo + ov, y0 + H - t, y0 + H, ossb, h_side))
                if has_e:
                    f_vols.extend(_add_prism_uv(x_in_hi - ov, x0 + W - t - gap, y0 + H - t, y0 + H, ossb, h_side))
            elif side == "south":
                if has_w:
                    f_vols.extend(_add_prism_uv(x0 + t + gap, x_in_lo + ov, y0, y0 + t, ossb, h_side))
                if has_e:
                    f_vols.extend(_add_prism_uv(x_in_hi - ov, x0 + W - t - gap, y0, y0 + t, ossb, h_side))
            elif side == "east":
                if has_s:
                    f_vols.extend(_add_prism_uv(x0 + W - t, x0 + W, y0 + t + gap, y_in_lo + ov, ossb, h_side))
                if has_n:
                    f_vols.extend(_add_prism_uv(x0 + W - t, x0 + W, y_in_hi - ov, y0 + H - t - gap, ossb, h_side))
            elif side == "west":
                if has_s:
                    f_vols.extend(_add_prism_uv(x0, x0 + t, y0 + t + gap, y_in_lo + ov, ossb, h_side))
                if has_n:
                    f_vols.extend(_add_prism_uv(x0, x0 + t, y_in_hi - ov, y0 + H - t - gap, ossb, h_side))
        return f_vols

    for s_name in ("north", "south", "east", "west"):
        if s_name in box_flanges:
            part_vols.extend(_add_bent_flange(s_name, float(box_flanges[s_name])))

    if len(part_vols) > 1:
        fused, _ = occ.fuse([part_vols[0]], part_vols[1:], removeObject=True, removeTool=True)
        part_vols = [(d, tag) for d, tag in fused if d == 3]

    # Compute exact K-factor neutral-axis bi-directional cross flat pattern metadata
    ba90 = 0.5 * math.pi * (R + float(k_factor) * t)
    bd90 = 2.0 * ossb - ba90
    ext = {
        s: (ba90 + float(box_flanges[s]) - ossb) if s in box_flanges else 0.0
        for s in ("west", "east", "south", "north")
    }
    sb_x = x_in_hi - x_in_lo
    sb_y = y_in_hi - y_in_lo
    x_l = ext["west"]
    x_r = x_l + sb_x
    y_b = ext["south"]
    y_t = y_b + sb_y
    flat_w = x_r + ext["east"]
    flat_h = y_t + ext["north"]

    bends_meta: list[dict[str, Any]] = []
    if has_w:
        bends_meta.append({"side": "west", "direction": "UP", "angle_deg": 90.0, "axis": "vertical", "pos_mm": round(x_l - 0.5 * ba90, 3), "span_mm": [round(y_b, 3), round(y_t, 3)]})
    if has_e:
        bends_meta.append({"side": "east", "direction": "UP", "angle_deg": 90.0, "axis": "vertical", "pos_mm": round(x_r + 0.5 * ba90, 3), "span_mm": [round(y_b, 3), round(y_t, 3)]})
    if has_s:
        bends_meta.append({"side": "south", "direction": "UP", "angle_deg": 90.0, "axis": "horizontal", "pos_mm": round(y_b - 0.5 * ba90, 3), "span_mm": [round(x_l, 3), round(x_r, 3)]})
    if has_n:
        bends_meta.append({"side": "north", "direction": "UP", "angle_deg": 90.0, "axis": "horizontal", "pos_mm": round(y_t + 0.5 * ba90, 3), "span_mm": [round(x_l, 3), round(x_r, 3)]})

    corner_reliefs: list[list[float]] = []
    for cond, pt_c in (
        (has_w and has_s, [round(x_l, 3), round(y_b, 3)]),
        (has_e and has_s, [round(x_r, 3), round(y_b, 3)]),
        (has_e and has_n, [round(x_r, 3), round(y_t, 3)]),
        (has_w and has_n, [round(x_l, 3), round(y_t, 3)]),
    ):
        if cond:
            corner_reliefs.append(pt_c)

    flat_info = {
        "mode": "box_flanges",
        "thickness_mm": t,
        "bend_radius_mm": R,
        "k_factor": float(k_factor),
        "bend_allowance_90_mm": round(ba90, 3),
        "bend_deduction_90_mm": round(bd90, 3),
        "outside_box_mm": [round(W, 3), round(H, 3), round(max(box_flanges.values()), 3)],
        "flanges_mm": {k: round(float(v), 3) for k, v in box_flanges.items()},
        "flange_count": len(box_flanges),
        "corner_gap_mm": gap,
        "corner_relief_r_mm": float(corner_relief_r_mm),
        "corner_relief_centers_mm": corner_reliefs,
        "corner_relief_count": len(corner_reliefs),
        "base_rect_flat_mm": [round(x_l, 3), round(y_b, 3), round(x_r, 3), round(y_t, 3)],
        "flat_blank_length_mm": round(flat_w, 3),
        "flat_blank_width_mm": round(flat_h, 3),
        "flat_blank_area_mm2": round(
            sb_x * sb_y + ext["west"] * sb_y + ext["east"] * sb_y + ext["south"] * sb_x + ext["north"] * sb_x,
            2,
        ),
        "bends": bends_meta,
    }
    return part_vols, flat_info


def write_sheet_metal_box_flat_dxf(dxf_path: Path, flat_info: dict[str, Any]) -> Path:
    """Write a 1:1 bi-directional cross-shaped laser-cut flat-pattern DXF with bend lines & corner reliefs."""
    x_l, y_b, x_r, y_t = [float(v) for v in flat_info["base_rect_flat_mm"]]
    flat_w = float(flat_info["flat_blank_length_mm"])
    flat_h = float(flat_info["flat_blank_width_mm"])
    flanges = flat_info.get("flanges_mm") or {}
    has_w, has_e = "west" in flanges, "east" in flanges
    has_s, has_n = "south" in flanges, "north" in flanges
    rel_r = float(flat_info.get("corner_relief_r_mm") or 1.5)
    bend_r = float(flat_info.get("bend_radius_mm") or 1.0)

    lines = [
        "0", "SECTION",
        "2", "HEADER",
        "9", "$INSUNITS", "70", "4",
        "0", "ENDSEC",
        "0", "SECTION",
        "2", "TABLES",
        "0", "TABLE", "2", "LAYER", "70", "4",
        "0", "LAYER", "2", "OUTER_CONTOUR", "70", "0", "62", "7", "6", "CONTINUOUS",
        "0", "LAYER", "2", "CORNER_RELIEFS", "70", "0", "62", "1", "6", "CONTINUOUS",
        "0", "LAYER", "2", "BEND_LINES", "70", "0", "62", "3", "6", "DASHED",
        "0", "LAYER", "2", "BEND_NOTES", "70", "0", "62", "2", "6", "CONTINUOUS",
        "0", "ENDTAB",
        "0", "ENDSEC",
        "0", "SECTION",
        "2", "ENTITIES",
    ]

    def _add_line(layer: str, x1: float, y1: float, x2: float, y2: float, color: int | None = None):
        lines.extend(["0", "LINE", "8", layer])
        if color is not None:
            lines.extend(["62", str(color)])
        lines.extend([
            "10", f"{x1:.4f}", "20", f"{y1:.4f}", "30", "0.0000",
            "11", f"{x2:.4f}", "21", f"{y2:.4f}", "31", "0.0000",
        ])

    def _add_circle(layer: str, cx: float, cy: float, r: float):
        lines.extend([
            "0", "CIRCLE", "8", layer,
            "10", f"{cx:.4f}", "20", f"{cy:.4f}", "30", "0.0000",
            "40", f"{r:.4f}",
        ])

    def _add_text(layer: str, x: float, y: float, text: str, height: float = 2.5):
        lines.extend([
            "0", "TEXT", "8", layer,
            "10", f"{x:.4f}", "20", f"{y:.4f}", "30", "0.0000",
            "40", f"{height:.2f}",
            "1", text,
        ])

    # Build CCW cross-shaped outer contour polygon vertices
    pts: list[tuple[float, float]] = []
    if has_s:
        pts.extend([(x_l, 0.0), (x_r, 0.0), (x_r, y_b)])
    else:
        pts.extend([(x_l, y_b), (x_r, y_b)])
    if has_e:
        pts.extend([(flat_w, y_b), (flat_w, y_t), (x_r, y_t)])
    else:
        pts.append((x_r, y_t))
    if has_n:
        pts.extend([(x_r, flat_h), (x_l, flat_h), (x_l, y_t)])
    else:
        pts.append((x_l, y_t))
    if has_w:
        pts.extend([(0.0, y_t), (0.0, y_b), (x_l, y_b)])
    # Deduplicate consecutive identical points
    clean_pts: list[tuple[float, float]] = []
    for p in pts:
        if not clean_pts or math.hypot(p[0] - clean_pts[-1][0], p[1] - clean_pts[-1][1]) > 1e-5:
            clean_pts.append(p)
    if len(clean_pts) > 1 and math.hypot(clean_pts[0][0] - clean_pts[-1][0], clean_pts[0][1] - clean_pts[-1][1]) < 1e-5:
        clean_pts.pop()

    for idx_p in range(len(clean_pts)):
        pa = clean_pts[idx_p]
        pb = clean_pts[(idx_p + 1) % len(clean_pts)]
        _add_line("OUTER_CONTOUR", pa[0], pa[1], pb[0], pb[1])

    # Circular corner relief holes at every 2-flange corner
    for cx, cy in (flat_info.get("corner_relief_centers_mm") or []):
        _add_circle("CORNER_RELIEFS", float(cx), float(cy), rel_r)

    # Interior 90-deg UP bend lines & shop-floor annotations
    for b_idx, b in enumerate(flat_info.get("bends") or []):
        pos = float(b["pos_mm"])
        s0, s1 = float(b["span_mm"][0]), float(b["span_mm"][1])
        tag = f"B{b_idx + 1} {b['side'].upper()} UP 90deg R={bend_r:g}"
        if b["axis"] == "vertical":
            _add_line("BEND_LINES", pos, s0, pos, s1, color=3)
            _add_text("BEND_NOTES", pos + 1.0, 0.5 * (s0 + s1), tag)
        else:
            _add_line("BEND_LINES", s0, pos, s1, pos, color=3)
            _add_text("BEND_NOTES", 0.5 * (s0 + s1) - 10.0, pos + 1.5, tag)

    _add_text("BEND_NOTES", 2.0, flat_h + 3.0, f"FLAT BLANK: {flat_w:.2f} x {flat_h:.2f} mm (t={flat_info['thickness_mm']:g}, K={flat_info['k_factor']:g})")
    lines.extend(["0", "ENDSEC", "0", "EOF", ""])
    dxf_path.parent.mkdir(parents=True, exist_ok=True)
    dxf_path.write_text("\n".join(lines), encoding="utf-8")
    return dxf_path


# ===========================================================================
# 3. Lightweight WebGL Mesh & Wireframe Extractor (From Active Gmsh Model)
# ===========================================================================
def _classify_surface_kind(raw_type: str) -> str:
    t = str(raw_type or "").strip().lower()
    if "plane" in t:
        return "plane"
    if "cylinder" in t:
        return "cylinder"
    if "cone" in t:
        return "cone"
    if "sphere" in t:
        return "sphere"
    if "torus" in t:
        return "torus"
    if "bspline" in t or "bezier" in t or "nurbs" in t:
        return "bspline"
    return t or "surface"


def _classify_curve_kind(raw_type: str) -> str:
    t = str(raw_type or "").strip().lower()
    if "line" in t:
        return "line"
    if "circle" in t:
        return "circle"
    if "ellipse" in t:
        return "ellipse"
    if "bspline" in t or "bezier" in t or "nurbs" in t:
        return "bspline"
    return t or "curve"


def _fit_circle_radius_3pts(p0: list[float], p1: list[float], p2: list[float]) -> float | None:
    ax, ay, az = p0[0] - p1[0], p0[1] - p1[1], p0[2] - p1[2]
    bx, by, bz = p2[0] - p1[0], p2[1] - p1[1], p2[2] - p1[2]
    cx, cy, cz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
    a = math.hypot(ax, ay, az)
    b = math.hypot(bx, by, bz)
    c = math.hypot(cx, cy, cz)
    crx = ay * bz - az * by
    cry = az * bx - ax * bz
    crz = ax * by - ay * bx
    area2 = math.hypot(crx, cry, crz)
    if area2 < 1e-7 or a < 1e-6 or b < 1e-6 or c < 1e-6:
        return None
    return (a * b * c) / (2.0 * area2)


def generate_surface_mesh_safe(
    gmsh_mod,
    lc_min: float,
    lc_max: float,
    curv_pts: int = 16,
) -> None:
    """Generate a 2D surface mesh with progressive fallback for Gmsh 5.0+ periodic-surface checks.

    Gmsh 5.0+ enforces stricter duplicate-triangle validation on periodic cylinders/toruses where a
    large CharacteristicLengthMin clamps curvature refinement. On failure, clear and retry with a
    finer (strictly positive, never 0.0 to avoid sliver blowup) lc_min, higher curvature/circle
    point density, and alternate 2D algorithms.
    """
    lc_min_f = float(lc_min)
    lc_max_f = float(lc_max)
    attempts = (
        (lc_min_f, lc_max_f, int(curv_pts), None, None),
        (max(min(lc_min_f * 0.35, 0.25), 0.08), max(lc_max_f * 0.55, 0.35), max(int(curv_pts) + 6, 20), 14, 6),
        (max(min(lc_min_f * 0.20, 0.12), 0.05), max(lc_max_f * 0.35, 0.25), 24, 18, 1),
    )
    last_exc: Exception | None = None
    for idx_m, (c_min, c_max, c_pts, min_circle, algo_2d) in enumerate(attempts):
        try:
            if idx_m > 0:
                gmsh_mod.model.mesh.clear()
            gmsh_mod.option.setNumber("Mesh.CharacteristicLengthMin", c_min)
            gmsh_mod.option.setNumber("Mesh.CharacteristicLengthMax", c_max)
            gmsh_mod.option.setNumber("Mesh.MeshSizeFromCurvature", c_pts)
            if min_circle is not None:
                try:
                    gmsh_mod.option.setNumber("Mesh.MinimumCirclePoints", min_circle)
                except Exception:
                    pass
            if algo_2d is not None:
                gmsh_mod.option.setNumber("Mesh.Algorithm", algo_2d)
            gmsh_mod.model.mesh.generate(2)
            return
        except Exception as exc:
            last_exc = exc
            if idx_m + 1 >= len(attempts):
                raise
    if last_exc is not None:
        raise last_exc


def _extract_current_mesh_json(gmsh_mod, *, samples_per_edge: int = 16) -> dict[str, Any]:
    """Generate clean 2D surface triangulation + sharp CAD edge polylines + B-rep face_id/edge_id topology."""
    vols = gmsh_mod.model.getEntities(3)
    vol_tags = [int(t) for _, t in vols]
    if vols:
        bbs = [gmsh_mod.model.getBoundingBox(3, t) for _, t in vols]
        xmin = min(b[0] for b in bbs)
        ymin = min(b[1] for b in bbs)
        zmin = min(b[2] for b in bbs)
        xmax = max(b[3] for b in bbs)
        ymax = max(b[4] for b in bbs)
        zmax = max(b[5] for b in bbs)
    else:
        xmin, ymin, zmin, xmax, ymax, zmax = gmsh_mod.model.getBoundingBox(-1, -1)
    diag = math.hypot(xmax - xmin, ymax - ymin, zmax - zmin)
    lc_base = max(diag / 28.0, 0.4)
    generate_surface_mesh_safe(gmsh_mod, lc_base * 0.4, lc_base, curv_pts=16)

    node_tags, coords, _ = gmsh_mod.model.mesh.getNodes()
    tag_to_idx = {int(t): i for i, t in enumerate(node_tags)}
    verts = [round(float(c), 4) for c in coords]

    def _pt_inside_solid(xyz: list[float]) -> bool:
        for vt in vol_tags:
            try:
                if gmsh_mod.model.isInside(3, vt, xyz):
                    return True
            except Exception:
                continue
        return False

    # Collect per-face surface triangles sequentially so each B-rep face has O(1) [tri_start, tri_count) slice
    tri_pos: list[float] = []
    tri_nrm: list[float] = []
    faces_meta: list[dict[str, Any]] = []
    surface_entities = gmsh_mod.model.getEntities(2)
    eps_probe = max(0.01, min(0.08, diag * 0.0005))

    for _dim, ftag in surface_entities:
        ftag_i = int(ftag)
        tri_start = len(tri_pos) // 9
        nrm_sum = [0.0, 0.0, 0.0]
        try:
            etypes, _etags, enodes = gmsh_mod.model.mesh.getElements(2, ftag_i)
        except Exception:
            etypes, enodes = [], []
        for et, nlist in zip(etypes, enodes):
            if int(et) != 2:  # 2 = 3-node triangle
                continue
            for k in range(0, len(nlist), 3):
                i0 = tag_to_idx[int(nlist[k])] * 3
                i1 = tag_to_idx[int(nlist[k + 1])] * 3
                i2 = tag_to_idx[int(nlist[k + 2])] * 3
                ax, ay, az = verts[i0], verts[i0 + 1], verts[i0 + 2]
                bx, by, bz = verts[i1], verts[i1 + 1], verts[i1 + 2]
                cx, cy, cz = verts[i2], verts[i2 + 1], verts[i2 + 2]
                ux, uy, uz = bx - ax, by - ay, bz - az
                vx, vy, vz = cx - ax, cy - ay, cz - az
                nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
                nl = math.hypot(nx, ny, nz) or 1.0
                nrm_sum[0] += nx
                nrm_sum[1] += ny
                nrm_sum[2] += nz
                nx, ny, nz = round(nx / nl, 4), round(ny / nl, 4), round(nz / nl, 4)
                tri_pos.extend([ax, ay, az, bx, by, bz, cx, cy, cz])
                tri_nrm.extend([nx, ny, nz, nx, ny, nz, nx, ny, nz])
        tri_count = (len(tri_pos) // 9) - tri_start

        try:
            raw_ftype = gmsh_mod.model.getType(2, ftag_i)
        except Exception:
            raw_ftype = ""
        fkind = _classify_surface_kind(raw_ftype)
        try:
            area_mm2 = abs(float(gmsh_mod.model.occ.getMass(2, ftag_i)))
        except Exception:
            area_mm2 = 0.0
        try:
            com = gmsh_mod.model.occ.getCenterOfMass(2, ftag_i)
            center_mm = [round(float(com[0]), 3), round(float(com[1]), 3), round(float(com[2]), 3)]
        except Exception:
            center_mm = [0.0, 0.0, 0.0]
        try:
            fbb = gmsh_mod.model.getBoundingBox(2, ftag_i)
            fbounds = [round(float(b), 3) for b in fbb]
        except Exception:
            fbounds = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]

        # Compute guaranteed outward unit normal (skip redundant O(F) OCC isInside probes on high-face planar parts
        # like engraved lettering/gears where triangle cross-product sum `nrm_sum` is already strictly outward!)
        normal_mm: list[float] | None = None
        cyl_extra: dict[str, Any] = {}
        try:
            use_fast_planar_normal = (fkind == "plane" and len(surface_entities) > 120 and (nrm_sum[0] ** 2 + nrm_sum[1] ** 2 + nrm_sum[2] ** 2) > 1e-12)
            if use_fast_planar_normal:
                nl_s = math.hypot(nrm_sum[0], nrm_sum[1], nrm_sum[2])
                normal_mm = [round(nrm_sum[0] / nl_s, 5), round(nrm_sum[1] / nl_s, 5), round(nrm_sum[2] / nl_s, 5)]
            else:
                lo_uv, hi_uv = gmsh_mod.model.getParametrizationBounds(2, ftag_i)
                uv_mid = [0.5 * (float(lo_uv[0]) + float(hi_uv[0])), 0.5 * (float(lo_uv[1]) + float(hi_uv[1]))]
                surf_pt = [float(v) for v in gmsh_mod.model.getValue(2, ftag_i, uv_mid)]
                rn = [float(v) for v in gmsh_mod.model.getNormal(ftag_i, uv_mid)]
                rn_len = math.hypot(rn[0], rn[1], rn[2])
                if rn_len > 1e-10:
                    n_unit = [rn[0] / rn_len, rn[1] / rn_len, rn[2] / rn_len]
                    p_plus = [surf_pt[k] + n_unit[k] * eps_probe for k in range(3)]
                    p_minus = [surf_pt[k] - n_unit[k] * eps_probe for k in range(3)]
                    in_p = _pt_inside_solid(p_plus)
                    in_m = _pt_inside_solid(p_minus)
                    if in_p and not in_m:
                        n_unit = [-n_unit[0], -n_unit[1], -n_unit[2]]
                    normal_mm = [round(n_unit[0], 5), round(n_unit[1], 5), round(n_unit[2], 5)]

            if fkind == "cylinder":
                sec = [float(v) for v in gmsh_mod.model.getSecondDerivative(2, ftag_i, uv_mid)[:3]]
                deriv = [float(v) for v in gmsh_mod.model.getDerivative(2, ftag_i, uv_mid)]
                dv = deriv[3:6]
                r_len = math.hypot(sec[0], sec[1], sec[2])
                dv_len = math.hypot(dv[0], dv[1], dv[2])
                if r_len > 1e-6 and dv_len > 1e-9:
                    r_u = [sec[k] / r_len for k in range(3)]
                    ax_u = [dv[k] / dv_len for k in range(3)]
                    # Canonicalize axis sign (+ dominant component)
                    dom = max(range(3), key=lambda k: abs(ax_u[k]))
                    if ax_u[dom] < 0:
                        ax_u = [-ax_u[0], -ax_u[1], -ax_u[2]]
                    ax_pt = [surf_pt[k] + sec[k] for k in range(3)]
                    c_eps = min(0.05, max(0.005, r_len * 0.1))
                    in_toward = _pt_inside_solid([surf_pt[k] + r_u[k] * c_eps for k in range(3)])
                    in_away = _pt_inside_solid([surf_pt[k] - r_u[k] * c_eps for k in range(3)])
                    is_hole = bool(in_away and not in_toward)
                    # Measure axial span along ax_u from face boundary vertices
                    projs: list[float] = []
                    for bd, bt in gmsh_mod.model.getBoundary([(2, ftag_i)], combined=False, oriented=False, recursive=True):
                        if bd == 0:
                            vx, vy, vz = gmsh_mod.model.getValue(0, abs(int(bt)), [])
                            projs.append(vx * ax_u[0] + vy * ax_u[1] + vz * ax_u[2])
                    span_lo = min(projs) if projs else 0.0
                    span_hi = max(projs) if projs else 0.0
                    cyl_extra = {
                        "radius_mm": round(r_len, 4),
                        "diameter_mm": round(2.0 * r_len, 4),
                        "axis_mm": [round(ax_u[k], 5) for k in range(3)],
                        "axis_point_mm": [round(ax_pt[k], 3) for k in range(3)],
                        "is_hole": is_hole,
                        "span_mm": [round(span_lo, 3), round(span_hi, 3)],
                        "height_mm": round(max(0.0, span_hi - span_lo), 3),
                    }
        except Exception:
            pass

        if normal_mm is None:
            nl_tot = math.hypot(nrm_sum[0], nrm_sum[1], nrm_sum[2])
            if nl_tot > 1e-10:
                normal_mm = [round(nrm_sum[k] / nl_tot, 5) for k in range(3)]
            else:
                normal_mm = [0.0, 0.0, 1.0]

        face_rec: dict[str, Any] = {
            "face_id": f"F{ftag_i}",
            "tag": ftag_i,
            "kind": fkind,
            "area_mm2": round(area_mm2, 3),
            "center_mm": center_mm,
            "normal_mm": normal_mm,
            "bounds_mm": fbounds,
            "tri_start": tri_start,
            "tri_count": tri_count,
            **cyl_extra,
        }
        faces_meta.append(face_rec)

    # Extract true B-rep curve polylines sequentially per edge with exact [seg_start, seg_count) slice
    edge_segments: list[float] = []
    edges_meta: list[dict[str, Any]] = []
    for _dim, tag in gmsh_mod.model.getEntities(1):
        etag_i = int(tag)
        seg_start = len(edge_segments) // 6
        try:
            t_min, t_max = gmsh_mod.model.getParametrizationBounds(1, etag_i)
            t0, t1 = float(t_min[0]), float(t_max[0])
            if not (math.isfinite(t0) and math.isfinite(t1)) or abs(t1 - t0) < 1e-12:
                continue
            raw_ctype = gmsh_mod.model.getType(1, etag_i)
            ekind = _classify_curve_kind(raw_ctype)
            n_pts = 2 if ekind == "line" else max(8, int(samples_per_edge))
            pts = [gmsh_mod.model.getValue(1, etag_i, [t0 + (t1 - t0) * (k / (n_pts - 1))]) for k in range(n_pts)]
            for p0, p1 in zip(pts[:-1], pts[1:]):
                edge_segments.extend([
                    round(float(p0[0]), 3), round(float(p0[1]), 3), round(float(p0[2]), 3),
                    round(float(p1[0]), 3), round(float(p1[1]), 3), round(float(p1[2]), 3),
                ])
            seg_count = (len(edge_segments) // 6) - seg_start
            try:
                length_mm = abs(float(gmsh_mod.model.occ.getMass(1, etag_i)))
            except Exception:
                length_mm = 0.0
            try:
                up_f, _ = gmsh_mod.model.getAdjacencies(1, etag_i)
                adj_faces = [f"F{int(f)}" for f in up_f]
            except Exception:
                adj_faces = []
            mid_pt = gmsh_mod.model.getValue(1, etag_i, [0.5 * (t0 + t1)])
            erec: dict[str, Any] = {
                "edge_id": f"E{etag_i}",
                "tag": etag_i,
                "kind": ekind,
                "length_mm": round(length_mm, 3),
                "start_mm": [round(float(pts[0][k]), 3) for k in range(3)],
                "mid_mm": [round(float(mid_pt[k]), 3) for k in range(3)],
                "end_mm": [round(float(pts[-1][k]), 3) for k in range(3)],
                "adjacent_faces": adj_faces,
                "seg_start": seg_start,
                "seg_count": seg_count,
            }
            if ekind == "circle" and len(pts) >= 4:
                r_est = _fit_circle_radius_3pts(
                    [float(v) for v in pts[0]],
                    [float(v) for v in pts[len(pts) // 3]],
                    [float(v) for v in pts[(2 * len(pts)) // 3]],
                )
                if r_est is not None and math.isfinite(r_est):
                    erec["radius_mm"] = round(r_est, 4)
                    erec["diameter_mm"] = round(2.0 * r_est, 4)
            edges_meta.append(erec)
        except Exception:
            continue

    # Keep exact analytical OCC bounds for analytical primitives (plane/cylinder/sphere/cone/torus),
    # while using tight triangulated surface bounds for freeform B-spline/NURBS faces (loft/sweep/fillet)
    # so loose NURBS control polygons never bloat reported `bbox_mm` or cause discontinuous jumps.
    if faces_meta and tri_pos:
        u_lo = [float("inf"), float("inf"), float("inf")]
        u_hi = [float("-inf"), float("-inf"), float("-inf")]
        for fm in faces_meta:
            ts = int(fm.get("tri_start") or 0)
            tc = int(fm.get("tri_count") or 0)
            fb = fm.get("bounds_mm")
            f_lo = f_hi = None
            if tc > 0:
                sl = tri_pos[ts * 9 : (ts + tc) * 9]
                if sl:
                    f_lo = [min(sl[0::3]), min(sl[1::3]), min(sl[2::3])]
                    f_hi = [max(sl[0::3]), max(sl[1::3]), max(sl[2::3])]
            if fm.get("kind") in ("plane", "cylinder", "cone", "sphere", "torus") and isinstance(fb, list) and len(fb) == 6:
                b_lo = [float(fb[0]), float(fb[1]), float(fb[2])]
                b_hi = [float(fb[3]), float(fb[4]), float(fb[5])]
                if f_lo is not None and f_hi is not None:
                    # Preserve analytical curvature on cylinders/spheres while guarding trimmed overhangs
                    for k in range(3):
                        if f_lo[k] - b_lo[k] > 0.25:
                            b_lo[k] = f_lo[k]
                        if b_hi[k] - f_hi[k] > 0.25:
                            b_hi[k] = f_hi[k]
                f_lo, f_hi = b_lo, b_hi
            if f_lo is not None and f_hi is not None:
                for k in range(3):
                    if f_lo[k] < u_lo[k]:
                        u_lo[k] = f_lo[k]
                    if f_hi[k] > u_hi[k]:
                        u_hi[k] = f_hi[k]
        if all(math.isfinite(v) for v in (*u_lo, *u_hi)):
            xmin, ymin, zmin = u_lo
            xmax, ymax, zmax = u_hi
    elif tri_pos:
        xs = tri_pos[0::3]
        ys = tri_pos[1::3]
        zs = tri_pos[2::3]
        m_x0, m_x1 = min(xs), max(xs)
        m_y0, m_y1 = min(ys), max(ys)
        m_z0, m_z1 = min(zs), max(zs)
        if m_x0 - xmin > 0.25:
            xmin = m_x0
        if xmax - m_x1 > 0.25:
            xmax = m_x1
        if m_y0 - ymin > 0.25:
            ymin = m_y0
        if ymax - m_y1 > 0.25:
            ymax = m_y1
        if m_z0 - zmin > 0.25:
            zmin = m_z0
        if zmax - m_z1 > 0.25:
            zmax = m_z1

    topo_summary = {
        "face_count": len(faces_meta),
        "edge_count": len(edges_meta),
        "planar_faces": sum(1 for f in faces_meta if f["kind"] == "plane"),
        "cylindrical_faces": sum(1 for f in faces_meta if f["kind"] == "cylinder"),
        "hole_faces": sum(1 for f in faces_meta if f.get("is_hole") is True),
    }

    return {
        "bounds_mm": [round(xmin, 3), round(ymin, 3), round(zmin, 3), round(xmax, 3), round(ymax, 3), round(zmax, 3)],
        "bbox_mm": [round(xmax - xmin, 3), round(ymax - ymin, 3), round(zmax - zmin, 3)],
        "triangle_count": len(tri_pos) // 9,
        "edge_segment_count": len(edge_segments) // 6,
        "positions": tri_pos,
        "normals": tri_nrm,
        "edges": edge_segments,
        "faces": faces_meta,
        "edges_meta": edges_meta,
        "topology_summary": topo_summary,
    }


def extract_step_preview_mesh(step_path: str | Path) -> dict[str, Any]:
    """Convert ANY existing .STEP file into lightweight WebGL triangles + B-rep edges in RAM (zero COM)."""
    import gmsh  # type: ignore

    p = Path(step_path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"STEP 文件不存在：{p}")
    with _OCC_BUILD_LOCK:
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add("aimr_step_preview")
            gmsh.model.occ.importShapes(str(p))
            gmsh.model.occ.synchronize()
            vols = gmsh.model.getEntities(3)
            vol_mm3 = sum(abs(float(gmsh.model.occ.getMass(3, t))) for _, t in vols)
            mesh = _extract_current_mesh_json(gmsh)
            mesh["volume_mm3"] = round(vol_mm3, 2)
            mesh["bodies"] = len(vols)
            mesh["source_file"] = p.name
            return mesh
        finally:
            gmsh.finalize()


# ===========================================================================
# 4. Schema v1 -> v2 Normalizer & Main OpenCASCADE Solid Builder
# ===========================================================================
def _v1_to_v2_features(norm: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert a validated Schema v1 instruction into equivalent Schema v2 feature list."""
    base = norm["base_feature"]
    feats: list[dict[str, Any]] = [{
        "id": "base",
        "op": "extrude",
        "plane": base.get("plane", "front"),
        "start_offset": 0.0,
        "depth": float(base["depth"]),
        "profile": base["profile"],
        "merge": True,
    }]
    z_cur = float(base["depth"])
    for idx, b in enumerate(norm.get("features") or [], 1):
        feats.append({
            "id": f"boss_{idx}",
            "op": "extrude",
            "plane": "front",
            "start_offset": z_cur,
            "depth": float(b["depth"]),
            "profile": b["profile"],
            "merge": True,
        })
        z_cur += float(b["depth"])
    for idx, c in enumerate(norm.get("cuts") or [], 1):
        feats.append({
            "id": f"cut_{idx}",
            "op": "cut",
            "plane": "front",
            "start_offset": z_cur,
            "through": bool(c.get("through_all", True)),
            "depth": None if c.get("through_all", True) else float(c.get("depth") or z_cur),
            "profile": c["profile"],
        })
    for idx, h in enumerate(base.get("holes") or [], 1):
        feats.append({
            "id": f"hole_{idx}",
            "op": "hole",
            "plane": base.get("plane", "front"),
            "start_offset": z_cur,
            "type": "simple",
            "diameter": float(h["diameter_mm"]),
            "through": True,
            "positions": [list(h["pos"])],
        })
    for idx, fl in enumerate(norm.get("fillets") or [], 1):
        feats.append({
            "id": f"fillet_{idx}",
            "op": "fillet",
            "radius": float(fl["radius"]),
            "target": "base.vertical_corners",
        })
    return feats


def _build_hole_tools(occ, f: dict[str, Any], info: dict[str, Any] | None, part_diag: float) -> list[tuple[int, int]]:
    """Construct exact OCC solid tool volumes for a `hole` feature (simple/threaded/counterbore/countersink)."""
    mapper, (nx, ny, nz) = _make_mapper_for_feature(f, info)
    htype = str(f.get("type") or "simple").lower()
    dia = float(f["diameter"])
    through = bool(f.get("through"))
    depth = (part_diag + 40.0) if through else float(f.get("depth") or (part_diag + 20.0))
    # Holes cut INTO the solid (opposite to outward face normal on `on`, or -normal unless `reverse=True`)
    rev = bool(f.get("reverse", False))
    cut_sign = 1.0 if (info is None and rev) else (-1.0 if info is not None else -1.0)
    if info is not None and rev:
        cut_sign = 1.0
    dn = (nx * cut_sign, ny * cut_sign, nz * cut_sign)

    tools: list[tuple[int, int]] = []
    for u, v in f["positions"]:
        u, v = float(u), float(v)
        lead = _THROUGH_LEAD_MM if through else 0.0
        w_start = -cut_sign * lead
        if htype == "counterbore":
            cb_d = float(f["cb_diameter"])
            cb_dep = float(f["cb_depth"])
            s_cb = _add_profile_surface(occ, {"type": "circle", "cx": u, "cy": v, "r": cb_d * 0.5}, mapper, w_start)
            tools.extend(_extrude_surface(occ, s_cb, dn, cb_dep + lead))
            s_in = _add_profile_surface(occ, {"type": "circle", "cx": u, "cy": v, "r": dia * 0.5}, mapper, w_start)
            tools.extend(_extrude_surface(occ, s_in, dn, depth + lead))
        elif htype == "countersink":
            cs_d = float(f["cs_diameter"])
            ang = float(f.get("cs_angle") or 90.0)
            cone_h = max(0.05, (cs_d - dia) * 0.5 / math.tan(math.radians(ang * 0.5)))
            p_top = mapper(u, v, 0.0)
            c_tag = occ.addCone(p_top[0], p_top[1], p_top[2], dn[0] * cone_h, dn[1] * cone_h, dn[2] * cone_h, cs_d * 0.5, dia * 0.5)
            tools.append((3, c_tag))
            s_in = _add_profile_surface(occ, {"type": "circle", "cx": u, "cy": v, "r": dia * 0.5}, mapper, w_start)
            tools.extend(_extrude_surface(occ, s_in, dn, depth + lead))
        else:
            s_in = _add_profile_surface(occ, {"type": "circle", "cx": u, "cy": v, "r": dia * 0.5}, mapper, w_start)
            tools.extend(_extrude_surface(occ, s_in, dn, depth + lead))
    return tools


def build_part_occ(
    instruction: dict[str, Any],
    *,
    out_dir: str | Path | None = None,
    project_root: Path | None = None,
    source_task: dict[str, Any] | None = None,
    requirements_text: str | None = None,
    geometry_requirements: dict[str, Any] | None = None,
    min_wall_mm: float = 0.0,
    min_floor_mm: float = 0.0,
    param_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a Schema v1/v2 instruction into real 3D .STEP + .STL + WebGL mesh + optional 1:1 DXF (zero COM)."""
    import gmsh  # type: ignore

    param_resolution: dict[str, Any] | None = None
    eff_instruction = instruction
    if isinstance(instruction, dict) and (param_overrides or param_eq.has_parametric_content(instruction)):
        param_resolution = param_eq.resolve_parametric_instruction(
            instruction,
            overrides=param_overrides if isinstance(param_overrides, dict) else None,
        )
        eff_instruction = param_resolution["instruction"]

    norm = schema.validate_instruction(eff_instruction)
    is_v2 = norm.get("version") == "2.0"
    if is_v2:
        plan = compiler.compile_plan(norm)
        errs = [x for x in plan.get("issues") or [] if x.get("severity") == "error"]
        if errs:
            raise ValueError("特征树编译失败：" + "；".join(e["message"] for e in errs))
        features, exec_meta = layering.plan_execution_order(norm["features"])
    else:
        features = _v1_to_v2_features(norm)
        exec_meta = [{"orig_index": i, "id": f["id"], "op": f["op"], "layer": 1, "exec_index": i} for i, f in enumerate(features)]

    root = Path(project_root or PROJECT_ROOT).resolve()
    out_root = app_paths.get_output_root(root, create=True)
    build_id = f"OCC_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{uuid4().hex[:6]}"
    safe_name = _safe_slug(norm.get("name") or "AIMR_Part")
    target_dir = Path(out_dir).resolve() if out_dir else (out_root / "occ_builds" / build_id).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    step_path = target_dir / f"{safe_name}.step"
    stl_path = target_dir / f"{safe_name}.stl"
    mesh_path = target_dir / f"{safe_name}.mesh.json"
    flat_dxf_path: Path | None = None

    warnings: list[str] = []
    fillet_diagnostics: list[dict[str, Any]] = []
    thread_annotations: list[dict[str, Any]] = []
    states: dict[str, dict[str, Any]] = {}
    built_ops: list[str] = []
    # Keep templates for pattern source features & standalone unmerged body tags for boolean ops
    pattern_sources: dict[str, tuple[dict[str, Any], dict[str, Any] | None]] = {}
    body_vols: dict[str, list[tuple[int, int]]] = {}
    protected_tool_ids = {
        str(feat["tool"])
        for feat in features
        if str(feat.get("op") or "").lower() in ("subtract_body", "intersect_body") and feat.get("tool")
    }
    protected_vols: set[tuple[int, int]] = set()
    sheet_metal_flat_info: dict[str, Any] | None = None

    with _OCC_BUILD_LOCK:
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add(safe_name)
            occ = gmsh.model.occ
            solids: list[tuple[int, int]] = []

            def _current_diag() -> float:
                occ.synchronize()
                if not solids:
                    return 200.0
                b = gmsh.model.getBoundingBox(-1, -1)
                return max(50.0, math.hypot(b[3] - b[0], b[4] - b[1], b[5] - b[2]))

            def _bb_overlap(a: tuple[float, ...], b: tuple[float, ...], pad: float = 0.5) -> bool:
                return (
                    a[0] <= b[3] + pad and a[3] >= b[0] - pad
                    and a[1] <= b[4] + pad and a[4] >= b[1] - pad
                    and a[2] <= b[5] + pad and a[5] >= b[2] - pad
                )

            def _fuse_into_solids(new_vols: list[tuple[int, int]], merge: bool = True, fid_tag: str | None = None) -> list[tuple[int, int]]:
                nonlocal solids
                if not new_vols:
                    return []
                is_protected = bool(fid_tag and fid_tag in protected_tool_ids)
                if not solids or not merge or is_protected:
                    solids.extend(new_vols)
                    if is_protected:
                        protected_vols.update(new_vols)
                    if fid_tag:
                        body_vols[fid_tag] = list(new_vols)
                    return list(new_vols)
                # Only invoke OpenCASCADE Boolean fuse on non-protected solids with intersecting 3D bounding boxes;
                # truly disjoint bodies and protected boolean tool solids stay intact!
                occ.synchronize()
                new_bbs = [gmsh.model.getBoundingBox(3, t) for _, t in new_vols]
                overlap_solids: list[tuple[int, int]] = []
                disjoint_solids: list[tuple[int, int]] = []
                for s_dt in solids:
                    if s_dt in protected_vols:
                        disjoint_solids.append(s_dt)
                        continue
                    sb = gmsh.model.getBoundingBox(3, s_dt[1])
                    if any(_bb_overlap(sb, nb) for nb in new_bbs):
                        overlap_solids.append(s_dt)
                    else:
                        disjoint_solids.append(s_dt)
                if not overlap_solids:
                    solids = disjoint_solids + list(new_vols)
                    if fid_tag:
                        body_vols[fid_tag] = list(new_vols)
                    return list(new_vols)
                res, _ = occ.fuse(overlap_solids, new_vols, removeObject=True, removeTool=True)
                fused_vols = [(d, t) for d, t in res if d == 3]
                solids = disjoint_solids + fused_vols
                if fid_tag:
                    body_vols[fid_tag] = list(fused_vols)
                return fused_vols

            def _cut_from_solids(tool_vols: list[tuple[int, int]]) -> None:
                nonlocal solids
                if not tool_vols or not solids:
                    return
                cut_targets = [s for s in solids if s not in protected_vols]
                kept_protected = [s for s in solids if s in protected_vols]
                if not cut_targets:
                    return
                res, _ = occ.cut(cut_targets, tool_vols, removeObject=True, removeTool=True)
                solids = kept_protected + [(d, t) for d, t in res if d == 3]

            has_helix_op = any(
                str(ft.get("op") or "").lower() == "helix"
                for ft in features
            )

            for f in features:
                fid = str(f["id"])
                op = str(f["op"])
                info = refmod.resolve_face(f["on"], states) if f.get("on") else None

                if op == "extrude":
                    mapper, normal = _make_mapper_for_feature(f, info)
                    depth = float(f["depth"])
                    if f.get("reverse"):
                        normal = (-normal[0], -normal[1], -normal[2])
                    prof_ext = f["profile"]
                    draft_ang = float(f.get("draft_angle") or 0.0)
                    if abs(draft_ang) > 1e-6:
                        vols = _extrude_profile_drafted(occ, prof_ext, mapper, normal, 0.0, depth, draft_ang)
                    elif has_helix_op and str(prof_ext.get("type") or "").lower() == "circle":
                        # S10 + v1.7.1: True single-seam analytical Cylinder rotated +0.42 rad off 0°/90°/180°/270°
                        # so downstream 3D helical thread cuts AND additive helical ridges never hit 4-arc seam degeneracy!
                        c0 = mapper(float(prof_ext["cx"]), float(prof_ext["cy"]), 0.0)
                        dx, dy, dz = normal[0] * depth, normal[1] * depth, normal[2] * depth
                        ctag = occ.addCylinder(c0[0], c0[1], c0[2], dx, dy, dz, float(prof_ext["r"]))
                        occ.rotate([(3, ctag)], c0[0], c0[1], c0[2], normal[0], normal[1], normal[2], 0.42)
                        vols = [(3, ctag)]
                    else:
                        surf = _add_profile_surface(occ, prof_ext, mapper, 0.0)
                        vols = _extrude_surface(occ, surf, normal, depth)
                    merge_flag = bool(f.get("merge", True))
                    _fuse_into_solids(vols, merge=merge_flag, fid_tag=fid)
                    # Register exact world geometry state for downstream `on` face references (R12.2: supports all 6 face kinds!)
                    if info is not None:
                        st = refmod.extrude_state_from_face(info, f["profile"], -depth if f.get("reverse") else depth)
                        st["op"] = "extrude"
                    else:
                        st = refmod.datum_feature_state(f["profile"], f.get("plane", "front"), float(f.get("start_offset") or 0.0), -depth if f.get("reverse") else depth)
                    states[fid] = st
                    pattern_sources[fid] = (f, info)
                    built_ops.append(f"{fid}:extrude")

                elif op == "revolve":
                    plane = str(f.get("plane") or "front").lower()
                    mapper = lambda u, v, w=0.0, pl=plane: _plane_uv_to_world(pl, u, v, w)
                    prof = f["profile"]
                    ang_deg = float(f.get("angle") or 360.0)
                    # For a standalone 360-deg circle torus (e.g. O-ring with no intersecting spokes/hubs),
                    # build its cross-section from 4 quarter arcs (analytic_circle=False) so the resulting
                    # torus has 4 singly-periodic strips and never triggers Gmsh "Impossible to mesh periodic surface".
                    # Multi-feature tori (e.g. handwheel rims fused with spokes) retain analytic_circle=True.
                    has_other_body_ops = bool(solids) or any(
                        str(nf.get("op") or "").lower() not in {"chamfer", "fillet", "thread", "pattern"}
                        for nf in features[features.index(f) + 1 :]
                    )
                    is_standalone_torus = (
                        str((prof or {}).get("type") or "").lower() == "circle"
                        and abs(abs(ang_deg) - 360.0) < 1e-3
                        and not has_other_body_ops
                    )
                    if is_standalone_torus:
                        surf = occ.addPlaneSurface([_add_profile_wire(occ, prof, mapper, 0.0, analytic_circle=False)])
                    else:
                        surf = _add_profile_surface(occ, prof, mapper, 0.0)
                    ax = f["axis"]
                    if "kind" in ax:
                        p0 = mapper(0.0, 0.0)
                        p1 = mapper(10.0, 0.0) if ax["kind"] == "x" else mapper(0.0, 10.0)
                    else:
                        p0 = mapper(float(ax["from"][0]), float(ax["from"][1]))
                        p1 = mapper(float(ax["to"][0]), float(ax["to"][1]))
                    dx, dy, dz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
                    dlen = math.hypot(dx, dy, dz) or 1.0
                    dx, dy, dz = dx / dlen, dy / dlen, dz / dlen
                    out = occ.revolve([(2, surf)], p0[0], p0[1], p0[2], dx, dy, dz, math.radians(ang_deg))
                    vols = [(d, t) for d, t in out if d == 3]
                    if vols:
                        occ.synchronize()
                        rbbs = [gmsh.model.getBoundingBox(3, t) for _, t in vols]
                        rx0 = min(b[0] for b in rbbs)
                        ry0 = min(b[1] for b in rbbs)
                        rz0 = min(b[2] for b in rbbs)
                        rx1 = max(b[3] for b in rbbs)
                        ry1 = max(b[4] for b in rbbs)
                        rz1 = max(b[5] for b in rbbs)
                        states[fid] = {
                            "op": "revolve",
                            "plane": "front",
                            "bounds": (rx0, ry0, rx1, ry1),
                            "z0": rz0,
                            "z1": rz1,
                            "circle": None,
                        }
                    merge_flag = bool(f.get("merge", True))
                    _fuse_into_solids(vols, merge=merge_flag, fid_tag=fid)
                    pattern_sources[fid] = (f, info)
                    built_ops.append(f"{fid}:revolve")

                elif op == "sphere":
                    cx, cy = float(f["center"][0]), float(f["center"][1])
                    w_off = float(f.get("start_offset") or 0.0)
                    r = float(f["diameter"]) * 0.5
                    px, py, pz = _plane_uv_to_world(f.get("plane", "front"), cx, cy, w_off)
                    sp_tag = occ.addSphere(px, py, pz, r)
                    merge_flag = bool(f.get("merge", True))
                    _fuse_into_solids([(3, sp_tag)], merge=merge_flag, fid_tag=fid)
                    states[fid] = {"op": "sphere", "bounds": (px - r, py - r, px + r, py + r), "z0": pz - r, "z1": pz + r}
                    pattern_sources[fid] = (f, info)
                    built_ops.append(f"{fid}:sphere")

                elif op == "sheet_metal_base":
                    plane = str(f.get("plane") or "front").lower()
                    thick = float(f["thickness"])
                    bend_r = float(f.get("bend_radius") or thick)
                    k_fac = float(f.get("k_factor") or 0.42)
                    if f.get("bend_points"):
                        leg_cuts = f.get("leg_cutouts") or []
                        vols, sm_meta = _build_bent_sheet_metal_solid(
                            occ, plane=plane, bend_points=f["bend_points"],
                            width_mm=float(f["width"]), thickness_mm=thick, bend_radius_mm=bend_r,
                            leg_cutouts=leg_cuts,
                        )
                        _fuse_into_solids(vols, merge=True)
                        # Compute exact K-factor neutral-axis flat blank (supports L/U/Z/hat/oblique bends + unfolded cutouts!)
                        sheet_metal_flat_info = mfg_prim.compute_bent_polyline_flat_blank(
                            bend_points=f["bend_points"],
                            thickness_mm=thick,
                            bend_radius_mm=bend_r,
                            k_factor=k_fac,
                            width_mm=float(f["width"]),
                            leg_cutouts=leg_cuts,
                        )
                        if f.get("export_flat_dxf", True):
                            flat_dxf_path = write_sheet_metal_flat_dxf(
                                target_dir / f"{safe_name}_flat.dxf",
                                sheet_metal_flat_info["flat_blank_length_mm"],
                                float(f["width"]),
                                sheet_metal_flat_info["bend_line_positions_mm"],
                                bend_directions=sheet_metal_flat_info.get("bend_directions"),
                                bend_angles_deg=[b["angle_deg"] for b in sheet_metal_flat_info.get("bends") or []],
                                flat_cutouts=sheet_metal_flat_info.get("cutouts"),
                            )
                        occ.synchronize()
                        bb = gmsh.model.getBoundingBox(-1, -1)
                        states[fid] = {"op": "sheet_metal_base", "plane": plane, "bounds": (bb[0], bb[1], bb[3], bb[4]), "z0": bb[2], "z1": bb[5]}
                    elif f.get("box_flanges"):
                        vols, sheet_metal_flat_info = _build_sheet_metal_box_solid(
                            occ,
                            plane=plane,
                            profile=f["profile"],
                            thickness_mm=thick,
                            bend_radius_mm=bend_r,
                            k_factor=k_fac,
                            box_flanges=f["box_flanges"],
                            corner_gap_mm=float(f.get("corner_gap") or max(0.3, 0.25 * thick)),
                            corner_relief_r_mm=float(f.get("corner_relief_r") or max(thick, 0.8 * bend_r)),
                        )
                        _fuse_into_solids(vols, merge=True)
                        if f.get("export_flat_dxf", True):
                            flat_dxf_path = write_sheet_metal_box_flat_dxf(
                                target_dir / f"{safe_name}_flat.dxf",
                                sheet_metal_flat_info,
                            )
                        occ.synchronize()
                        bb = gmsh.model.getBoundingBox(-1, -1)
                        states[fid] = {"op": "sheet_metal_base", "plane": plane, "bounds": (bb[0], bb[1], bb[3], bb[4]), "z0": bb[2], "z1": bb[5]}
                    else:
                        t_eff = -thick if f.get("reverse_thickness") else thick
                        mapper = lambda u, v, w=0.0, pl=plane: _plane_uv_to_world(pl, u, v, w)
                        surf = _add_profile_surface(occ, f["profile"], mapper, 0.0)
                        vols = _extrude_surface(occ, surf, _plane_normal(plane), t_eff)
                        _fuse_into_solids(vols, merge=True)
                        st = refmod.datum_feature_state(f["profile"], plane, 0.0, t_eff)
                        st["op"] = "sheet_metal_base"
                        states[fid] = st
                        if f.get("export_flat_dxf", True):
                            x0, y0, x1, y1 = schema.profile_bounds(f["profile"])
                            flat_dxf_path = write_sheet_metal_flat_dxf(
                                target_dir / f"{safe_name}_flat.dxf", abs(x1 - x0), abs(y1 - y0), []
                            )
                    built_ops.append(f"{fid}:sheet_metal_base")

                elif op == "cut":
                    mapper, normal = _make_mapper_for_feature(f, info)
                    diag = _current_diag()
                    through = bool(f.get("through"))
                    depth = (diag + 40.0) if through else float(f.get("depth") or (diag + 20.0))
                    # Same cut direction convention as SolidWorks builder:
                    # `on` cuts inward (-normal unless reverse=True); `from_plane` cuts along -normal unless reverse=True.
                    # Legacy `plane='front'` cut without `on`/`from_plane` and start_offset==0 matches SolidWorks
                    # `cut_profile_at`: starts at the solid top Z face (z_max) and cuts inward (-Z) into the part.
                    rev = bool(f.get("reverse", False))
                    if info is not None:
                        sgn = 1.0 if rev else -1.0
                    elif f.get("from_plane"):
                        sgn = 1.0 if rev else -1.0
                    else:
                        sgn = 1.0 if rev else -1.0
                    w_base = 0.0
                    if (
                        info is None
                        and not f.get("from_plane")
                        and str(f.get("plane") or "front").lower() == "front"
                        and abs(float(f.get("start_offset") or 0.0)) <= 1e-6
                        and solids
                    ):
                        occ.synchronize()
                        sbbs = [gmsh.model.getBoundingBox(3, t) for _, t in solids]
                        z_min_s = min(b[2] for b in sbbs)
                        z_max_s = max(b[5] for b in sbbs)
                        if not rev and z_max_s > 1e-4:
                            w_base = float(z_max_s)
                        elif rev and z_min_s < -1e-4:
                            w_base = float(z_min_s)
                    dn = (normal[0] * sgn, normal[1] * sgn, normal[2] * sgn)
                    lead = _THROUGH_LEAD_MM if through else 0.0
                    w_start = w_base - sgn * lead
                    cut_draft = float(f.get("draft_angle") or 0.0)
                    if abs(cut_draft) > 1e-6:
                        tools = _extrude_profile_drafted(occ, f["profile"], mapper, dn, w_start, depth + lead, cut_draft)
                    else:
                        surf = _add_profile_surface(occ, f["profile"], mapper, w_start)
                        tools = _extrude_surface(occ, surf, dn, depth + lead)
                    _cut_from_solids(tools)
                    pattern_sources[fid] = (f, info)
                    built_ops.append(f"{fid}:cut")

                elif op == "hole":
                    diag = _current_diag()
                    tools = _build_hole_tools(occ, f, info, diag)
                    _cut_from_solids(tools)
                    pattern_sources[fid] = (f, info)
                    if str(f.get("type") or "").lower() == "threaded" or f.get("thread") or f.get("spec"):
                        t_spec = str(f.get("thread") or f.get("spec") or f"M{f.get('diameter', '')}").strip()
                        t_dep = None if f.get("through") else (float(f["depth"]) if isinstance(f.get("depth"), (int, float)) else None)
                        pos_list = list(f.get("positions") or [])
                        thread_annotations.append({
                            "feature_id": fid,
                            "source": "threaded_hole",
                            "spec": t_spec,
                            "thread_callout": f"{len(pos_list)}×{t_spec}" if len(pos_list) > 1 else t_spec,
                            "thread_diameter_mm": float(f.get("diameter") or 0.0),
                            "tap_drill_mm": float(f.get("tap_drill") or f.get("diameter") or 0.0),
                            "depth_mm": t_dep,
                            "through": bool(f.get("through", t_dep is None)),
                            "count": max(1, len(pos_list)),
                            "positions": pos_list,
                            "plane": str(f.get("plane") or "front").lower(),
                        })
                    built_ops.append(f"{fid}:hole")

                elif op == "shaft_undercut":
                    uc = mfg_prim.skf_shaft_shoulder_spec(
                        shaft_d_mm=float(f["shaft_diameter"]),
                        bearing_code=f.get("bearing_code"),
                        z_shoulder_mm=float(f["z_shoulder"]),
                        journal_side=str(f.get("journal_side") or "negative"),
                        shoulder_d_mm=f.get("shoulder_diameter"),
                        undercut_form=str(f.get("form") or "F"),
                        b1_mm=f.get("b1"),
                        b2_mm=f.get("b2"),
                        h_mm=f.get("h"),
                        r_mm=f.get("r"),
                    )
                    s_axis = str(f.get("shaft_axis") or "z").lower()
                    uc_prof = uc.get("revolve_profile_path") or {"type": "polygon", "points": uc["revolve_profile_rz_mm"]}
                    if s_axis == "z":
                        # Revolve (r, z) in X-Z plane around Z-axis (0,0,0)->(0,0,1)
                        mapper = lambda r_v, z_v, w=0.0: (float(r_v), 0.0, float(z_v))
                        ax_pt, ax_dir = (0.0, 0.0, 0.0), (0.0, 0.0, 1.0)
                    elif s_axis == "x":
                        mapper = lambda r_v, z_v, w=0.0: (float(z_v), float(r_v), 0.0)
                        ax_pt, ax_dir = (0.0, 0.0, 0.0), (1.0, 0.0, 0.0)
                    else:
                        mapper = lambda r_v, z_v, w=0.0: (float(r_v), float(z_v), 0.0)
                        ax_pt, ax_dir = (0.0, 0.0, 0.0), (0.0, 1.0, 0.0)
                    surf = _add_profile_surface(occ, uc_prof, mapper, 0.0)
                    out = occ.revolve([(2, surf)], ax_pt[0], ax_pt[1], ax_pt[2], ax_dir[0], ax_dir[1], ax_dir[2], 2.0 * math.pi)
                    tools = [(d, t) for d, t in out if d == 3]
                    _cut_from_solids(tools)
                    built_ops.append(f"{fid}:shaft_undercut")

                elif op == "cut_revolve":
                    plane = str(f.get("plane") or "front").lower()
                    mapper = lambda u, v, w=0.0, pl=plane: _plane_uv_to_world(pl, u, v, w)
                    surf = _add_profile_surface(occ, f["profile"], mapper, 0.0)
                    a0, a1 = compiler._revolve_axis_points(f)
                    p0, p1 = mapper(a0[0], a0[1]), mapper(a1[0], a1[1])
                    out = occ.revolve([(2, surf)], p0[0], p0[1], p0[2], p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2], 2.0 * math.pi)
                    tools = [(d, t) for d, t in out if d == 3]
                    _cut_from_solids(tools)
                    pattern_sources[fid] = (f, info)
                    built_ops.append(f"{fid}:cut_revolve")

                elif op == "pattern":
                    ptype = str(f.get("type") or "linear").lower()
                    cnt = int(f.get("count") or 1)
                    rev = bool(f.get("reverse", False))
                    diag = _current_diag()
                    for sid in f.get("source") or []:
                        if sid not in pattern_sources:
                            warnings.append(f"{fid}: OpenCASCADE 阵列未找到源特征 {sid}")
                            continue
                        src_f, src_info = pattern_sources[sid]
                        src_op = str(src_f["op"])
                        is_subtractive = src_op in ("hole", "cut", "cut_revolve", "cut_sweep") or (
                            src_op in ("angled", "loft") and str(src_f.get("mode") or "").lower() == "cut"
                        )
                        for inst_k in range(1, cnt):
                            # Rebuild source solid/tool (supports BOTH subtractive AND additive bosses!)
                            if src_op == "hole":
                                inst_vols = _build_hole_tools(occ, src_f, src_info, diag)
                            elif src_op == "cut":
                                mapper, normal = _make_mapper_for_feature(src_f, src_info)
                                dep = (diag + 40.0) if src_f.get("through") else float(src_f.get("depth") or diag)
                                sgn = 1.0 if src_f.get("reverse") else -1.0
                                lead = _THROUGH_LEAD_MM if src_f.get("through") else 0.0
                                dn = (normal[0] * sgn, normal[1] * sgn, normal[2] * sgn)
                                src_draft = float(src_f.get("draft_angle") or 0.0)
                                if abs(src_draft) > 1e-6:
                                    inst_vols = _extrude_profile_drafted(
                                        occ, src_f["profile"], mapper, dn, -sgn * lead, dep + lead, src_draft
                                    )
                                else:
                                    surf = _add_profile_surface(occ, src_f["profile"], mapper, -sgn * lead)
                                    inst_vols = _extrude_surface(occ, surf, dn, dep + lead)
                            elif src_op == "cut_revolve":
                                pl_s = str(src_f.get("plane") or "front").lower()
                                m_s = lambda u, v, w=0.0, pl=pl_s: _plane_uv_to_world(pl, u, v, w)
                                surf = _add_profile_surface(occ, src_f["profile"], m_s, 0.0)
                                a0, a1 = compiler._revolve_axis_points(src_f)
                                p0, p1 = m_s(a0[0], a0[1]), m_s(a1[0], a1[1])
                                out_r = occ.revolve([(2, surf)], p0[0], p0[1], p0[2], p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2], 2.0 * math.pi)
                                inst_vols = [(d, t) for d, t in out_r if d == 3]
                            elif src_op == "extrude":
                                mapper, normal = _make_mapper_for_feature(src_f, src_info)
                                dep = float(src_f["depth"])
                                if src_f.get("reverse"):
                                    normal = (-normal[0], -normal[1], -normal[2])
                                src_draft = float(src_f.get("draft_angle") or 0.0)
                                if abs(src_draft) > 1e-6:
                                    inst_vols = _extrude_profile_drafted(
                                        occ, src_f["profile"], mapper, normal, 0.0, dep, src_draft
                                    )
                                else:
                                    surf = _add_profile_surface(occ, src_f["profile"], mapper, 0.0)
                                    inst_vols = _extrude_surface(occ, surf, normal, dep)
                            elif src_op == "revolve":
                                pl_s = str(src_f.get("plane") or "front").lower()
                                m_s = lambda u, v, w=0.0, pl=pl_s: _plane_uv_to_world(pl, u, v, w)
                                surf = _add_profile_surface(occ, src_f["profile"], m_s, 0.0)
                                ax = src_f["axis"]
                                if "kind" in ax:
                                    p0 = m_s(0.0, 0.0)
                                    p1 = m_s(10.0, 0.0) if ax["kind"] == "x" else m_s(0.0, 10.0)
                                else:
                                    p0 = m_s(float(ax["from"][0]), float(ax["from"][1]))
                                    p1 = m_s(float(ax["to"][0]), float(ax["to"][1]))
                                dx, dy, dz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
                                dl = math.hypot(dx, dy, dz) or 1.0
                                out_r = occ.revolve([(2, surf)], p0[0], p0[1], p0[2], dx / dl, dy / dl, dz / dl, math.radians(float(src_f.get("angle") or 360.0)))
                                inst_vols = [(d, t) for d, t in out_r if d == 3]
                            elif src_op == "sphere":
                                px, py, pz = _plane_uv_to_world(
                                    src_f.get("plane", "front"),
                                    float(src_f["center"][0]),
                                    float(src_f["center"][1]),
                                    float(src_f.get("start_offset") or 0.0),
                                )
                                inst_vols = [(3, occ.addSphere(px, py, pz, float(src_f["diameter"]) * 0.5))]
                            elif src_op == "rib":
                                inst_vols = _build_rib_solids(occ, gmsh, src_f, solids)
                            elif src_op == "angled":
                                inst_vols = _build_angled_solids(occ, src_f, diag)
                            elif src_op in ("sweep", "cut_sweep"):
                                pl_s = str(src_f.get("plane") or "front").lower()
                                w_s = float(src_f.get("start_offset") or 0.0)
                                tri_req = str(src_f.get("trihedron") or "").strip()
                                tri_seq = list(dict.fromkeys([tri_req, "", "DiscreteTrihedron", "CorrectedFrenet", "Frenet"]))
                                m_s = lambda u, v, w=0.0, pl=pl_s: _plane_uv_to_world(pl, u, v, w)
                                sf_s = _add_profile_surface(occ, src_f["profile"], m_s, w_s)
                                wr_s = _build_sweep_spine_wire(occ, src_f["path"], extend_ends_mm=0.0)
                                inst_vols = []
                                for tri_try in tri_seq:
                                    try:
                                        out_sw = occ.addPipe([(2, sf_s)], wr_s, trihedron=tri_try)
                                        inst_vols = [(d, t) for d, t in out_sw if d == 3]
                                        if inst_vols:
                                            break
                                    except Exception:
                                        continue
                            elif src_op == "loft":
                                pl_l = str(src_f.get("plane") or "front").lower()
                                secs_l = src_f["sections"]
                                is_ori_l = bool(src_f.get("oriented")) or any("origin" in s for s in secs_l)
                                ruled_l = bool(src_f["ruled"]) if "ruled" in src_f else (len(secs_l) == 2)
                                w_l: list[int] = []
                                if is_ori_l:
                                    for sec_i, (org_i, uv_i, vv_i, nv_i) in zip(secs_l, _compute_oriented_loft_frames(secs_l)):
                                        m_l = lambda u, v, w=0.0, o=org_i, uv=uv_i, vv=vv_i, nv=nv_i: (
                                            o[0] + u * uv[0] + v * vv[0] + w * nv[0],
                                            o[1] + u * uv[1] + v * vv[1] + w * nv[1],
                                            o[2] + u * uv[2] + v * vv[2] + w * nv[2],
                                        )
                                        w_l.append(_add_profile_wire(occ, sec_i["profile"], m_l, 0.0, analytic_circle=False))
                                else:
                                    for sec_i in secs_l:
                                        off_i = float(sec_i["offset"])
                                        m_l = lambda u, v, w=0.0, pl=pl_l, o=off_i: _plane_uv_to_world(pl, u, v, o + w)
                                        w_l.append(_add_profile_wire(occ, sec_i["profile"], m_l, 0.0, analytic_circle=False))
                                tk_l = (
                                    {"continuity": "C1", "parametrization": "ChordLength"}
                                    if not ruled_l and len(w_l) >= 3
                                    else {}
                                )
                                out_lf = occ.addThruSections(w_l, makeSolid=True, makeRuled=ruled_l, maxDegree=3, **tk_l)
                                inst_vols = [(d, t) for d, t in out_lf if d == 3]
                            else:
                                warnings.append(f"{fid}: OpenCASCADE 阵列暂不支持源类型 {src_op}")
                                break

                            if ptype == "linear":
                                step = float(f["spacing"]) * inst_k * (-1.0 if rev else 1.0)
                                dval = f.get("direction", "x")
                                if isinstance(dval, (list, tuple)) and len(dval) == 3:
                                    dl = math.hypot(float(dval[0]), float(dval[1]), float(dval[2])) or 1.0
                                    dv = (float(dval[0]) / dl * step, float(dval[1]) / dl * step, float(dval[2]) / dl * step)
                                else:
                                    dname = str(dval or "x").lower()
                                    dv = {"x": (step, 0.0, 0.0), "y": (0.0, step, 0.0), "z": (0.0, 0.0, step)}.get(dname, (step, 0.0, 0.0))
                                occ.translate(inst_vols, dv[0], dv[1], dv[2])
                            else:
                                ang_tot = float(f.get("angle") or 360.0)
                                step_rad = math.radians((ang_tot / cnt) * inst_k * (-1.0 if rev else 1.0))
                                ctr = f.get("center") or [0.0, 0.0]
                                cu, cv = float(ctr[0]), float(ctr[1])
                                exp_ax = str(f.get("axis") or "").lower().strip()
                                if exp_ax == "x":
                                    ax_dir = (1.0, 0.0, 0.0)
                                    ax_pt = _plane_uv_to_world("right", cu, cv, 0.0)
                                elif exp_ax == "y":
                                    ax_dir = (0.0, 1.0, 0.0)
                                    ax_pt = _plane_uv_to_world("top", cu, cv, 0.0)
                                elif exp_ax == "z":
                                    ax_dir = (0.0, 0.0, 1.0)
                                    ax_pt = (cu, cv, 0.0)
                                elif src_info is not None:
                                    ax_dir = tuple(float(c) for c in src_info["normal"])
                                    ax_pt = refmod.local_uv_to_model(src_info, cu, cv)
                                else:
                                    src_pl = str(src_f.get("plane") or "front").lower()
                                    ax_dir = _plane_normal(src_pl)
                                    ax_pt = _plane_uv_to_world(src_pl, cu, cv, 0.0)
                                occ.rotate(inst_vols, ax_pt[0], ax_pt[1], ax_pt[2], ax_dir[0], ax_dir[1], ax_dir[2], step_rad)

                            if is_subtractive:
                                _cut_from_solids(inst_vols)
                            else:
                                _fuse_into_solids(inst_vols, merge=bool(src_f.get("merge", True)))
                    built_ops.append(f"{fid}:pattern({ptype}x{cnt})")

                elif op in ("fillet", "chamfer"):
                    occ.synchronize()
                    target_str = str(f.get("target") or "base.vertical_corners")
                    tid, _, face = target_str.partition(".")
                    src_st = states.get(tid) or next(iter(states.values()), None)
                    val_mm = float(f["radius"] if op == "fillet" else f["distance"])
                    edge_kind = str(f.get("edge_kind") or "all").lower()
                    if src_st and solids:
                        z0, z1 = float(src_st.get("z0", 0.0)), float(src_st.get("z1", 0.0))
                        cand_edges: list[int] = []
                        axis_target: tuple[int, float] | None = None
                        for ax_idx, prefix in ((0, "x="), (1, "y="), (2, "z=")):
                            if face.startswith(prefix):
                                try:
                                    axis_target = (ax_idx, float(face[2:]))
                                except ValueError:
                                    axis_target = None
                                break
                        # Scan only live 1D edges actually attached to active 3D solids (never orphan curves)
                        live_faces = gmsh.model.getBoundary(solids, combined=False, oriented=False, recursive=False)
                        live_edges_raw = gmsh.model.getBoundary(live_faces, combined=False, oriented=False, recursive=False)
                        live_edge_tags = list(dict.fromkeys(abs(t) for d, t in live_edges_raw if d == 1))

                        def _edge_curve_mid_xyz(et: int, eb_box: tuple[float, ...]) -> tuple[float, float, float]:
                            try:
                                b_lo, b_hi = gmsh.model.getParametrizationBounds(1, et)
                                t_mid = 0.5 * (float(b_lo[0]) + float(b_hi[0]))
                                pt = gmsh.model.getValue(1, et, [t_mid])
                                return float(pt[0]), float(pt[1]), float(pt[2])
                            except Exception:
                                return (
                                    0.5 * (eb_box[0] + eb_box[3]),
                                    0.5 * (eb_box[1] + eb_box[4]),
                                    0.5 * (eb_box[2] + eb_box[5]),
                                )

                        def _edge_curve_mid_xy(et: int, eb_box: tuple[float, ...]) -> tuple[float, float]:
                            mx, my, _ = _edge_curve_mid_xyz(et, eb_box)
                            return mx, my

                        bbox_filter = f.get("bbox")

                        for etag in live_edge_tags:
                            ctype = gmsh.model.getType(1, etag).lower()
                            if edge_kind == "circle" and "circle" not in ctype and "ellipse" not in ctype:
                                continue
                            if edge_kind == "line" and "line" not in ctype:
                                continue
                            eb = gmsh.model.getBoundingBox(1, etag)
                            if bbox_filter is not None:
                                mx, my, mz = _edge_curve_mid_xyz(etag, eb)
                                if not (
                                    bbox_filter[0] <= mx <= bbox_filter[3]
                                    and bbox_filter[1] <= my <= bbox_filter[4]
                                    and bbox_filter[2] <= mz <= bbox_filter[5]
                                ):
                                    continue
                            ez0, ez1 = eb[2], eb[5]
                            if axis_target is not None:
                                ax_i, ax_val = axis_target
                                if abs(eb[ax_i] - ax_val) < 0.25 and abs(eb[ax_i + 3] - ax_val) < 0.25:
                                    cand_edges.append(etag)
                            elif face in ("intersection_edges", "intersection", "feature_seam"):
                                up, _ = gmsh.model.getAdjacencies(1, etag)
                                if len(up) >= 2:
                                    stypes = {gmsh.model.getType(2, int(s)).lower() for s in up}
                                    if len(stypes) >= 2 or "cylinder" in stypes or "cone" in stypes or "torus" in stypes:
                                        if "bspline" in ctype or "circle" in ctype or "ellipse" in ctype or len(stypes) >= 2:
                                            cand_edges.append(etag)
                            elif face in ("all_edges", "all"):
                                cand_edges.append(etag)
                            elif face in ("vertical_corners", "vertical"):
                                dz_e = ez1 - ez0
                                dxy_e = math.hypot(eb[3] - eb[0], eb[4] - eb[1])
                                if abs(dz_e - abs(z1 - z0)) < 0.5 and (
                                    (abs(eb[3] - eb[0]) < 0.05 and abs(eb[4] - eb[1]) < 0.05)
                                    or ("line" in ctype and dz_e > 1.0 and dxy_e < dz_e * 0.5)
                                ):
                                    cand_edges.append(etag)
                            elif face in ("top_edges", "top", "outer_top_edges", "outer_top"):
                                if abs(ez0 - z1) < 0.15 and abs(ez1 - z1) < 0.15:
                                    if face.startswith("outer_"):
                                        emx, emy = _edge_curve_mid_xy(etag, eb)
                                        d_prof = _profile_distance_2d(src_st.get("profile"), emx, emy)
                                        if d_prof is not None and d_prof > 0.45:
                                            continue
                                    cand_edges.append(etag)
                            elif face in ("bottom_edges", "bottom", "outer_bottom_edges", "outer_bottom"):
                                if abs(ez0 - z0) < 0.15 and abs(ez1 - z0) < 0.15:
                                    if face.startswith("outer_"):
                                        emx, emy = _edge_curve_mid_xy(etag, eb)
                                        d_prof = _profile_distance_2d(src_st.get("profile"), emx, emy)
                                        if d_prof is not None and d_prof > 0.45:
                                            continue
                                    cand_edges.append(etag)
                            elif face in ("circular_edges", "seam", "hole_rims", "shoulder"):
                                if "circle" in ctype or "bspline" in ctype:
                                    up, _ = gmsh.model.getAdjacencies(1, etag)
                                    stypes = {gmsh.model.getType(2, int(s)).lower() for s in up}
                                    if face == "hole_rims":
                                        if "cylinder" in stypes and "plane" in stypes:
                                            cand_edges.append(etag)
                                    elif face == "shoulder":
                                        if "cylinder" in stypes and "plane" in stypes and ez0 > z0 + 0.1 and ez1 < z1 - 0.1:
                                            cand_edges.append(etag)
                                    elif ez0 >= z0 - 0.5 and ez1 <= z1 + 0.5:
                                        cand_edges.append(etag)
                        diag_entry: dict[str, Any] = {
                            "feature_id": fid,
                            "op": op,
                            "target": target_str,
                            "radius_or_distance_mm": val_mm,
                            "matched_edges": len(cand_edges),
                            "applied": False,
                            "reason": "",
                        }
                        if cand_edges:
                            def _try_edge_op(edges_to_try: list[int]) -> list[tuple[int, int]]:
                                vtags = [t for _, t in solids]
                                if op == "fillet":
                                    out_op = occ.fillet(vtags, edges_to_try, [val_mm], removeVolume=False)
                                else:
                                    d2_raw = f.get("distance2")
                                    ang_c = float(f.get("angle") or 45.0)
                                    if d2_raw is not None:
                                        val_d2 = float(d2_raw)
                                    elif abs(ang_c - 45.0) > 1e-4:
                                        val_d2 = val_mm * math.tan(math.radians(ang_c))
                                    else:
                                        val_d2 = val_mm
                                    is_asym = abs(val_d2 - val_mm) > 1e-6
                                    adj_s: list[int] = []
                                    val_e: list[int] = []
                                    for et in edges_to_try:
                                        up_s, _ = gmsh.model.getAdjacencies(1, et)
                                        if len(up_s) > 0:
                                            chosen_s = int(up_s[0])
                                            if is_asym and len(up_s) >= 2:
                                                # Prefer horizontal top/bottom plane as reference surface for d1
                                                for s_cand in up_s:
                                                    try:
                                                        if gmsh.model.getType(2, int(s_cand)) == "Plane":
                                                            sb = gmsh.model.getBoundingBox(2, int(s_cand))
                                                            if abs(sb[5] - sb[2]) <= 0.05:
                                                                chosen_s = int(s_cand)
                                                                break
                                                    except Exception:
                                                        continue
                                            val_e.append(et)
                                            adj_s.append(chosen_s)
                                    if val_e:
                                        if is_asym:
                                            dists: list[float] = []
                                            for _ in val_e:
                                                dists.extend((val_mm, val_d2))
                                        else:
                                            dists = [val_mm] * len(val_e)
                                        out_op = occ.chamfer(vtags, val_e, adj_s, dists, removeVolume=False)
                                    else:
                                        out_op = []
                                return [(d, t) for d, t in (out_op or []) if d == 3]

                            occ.synchronize()
                            old_vol_sum = sum(abs(float(occ.getMass(3, t))) for _, t in solids)

                            def _solids_bbox(vols: list[tuple[int, int]]) -> tuple[float, float, float, float, float, float]:
                                bbs = [gmsh.model.getBoundingBox(3, t) for _, t in vols]
                                return (
                                    min(b[0] for b in bbs),
                                    min(b[1] for b in bbs),
                                    min(b[2] for b in bbs),
                                    max(b[3] for b in bbs),
                                    max(b[4] for b in bbs),
                                    max(b[5] for b in bbs),
                                )

                            def _sampled_surface_bbox(vols: list[tuple[int, int]]) -> tuple[float, float, float, float, float, float] | None:
                                """Evaluate true B-rep face coordinates on a 5x5 UV grid so OpenCASCADE's
                                coarse NURBS control-polygon Bnd_Box (e.g. R/cos(pi/8) on circular torus
                                fillets) never false-triggers the exploded-fillet guard."""
                                faces = gmsh.model.getBoundary(vols, combined=False, oriented=False, recursive=False)
                                xs: list[float] = []
                                ys: list[float] = []
                                zs: list[float] = []
                                for fd, ft in faces:
                                    if fd != 2:
                                        continue
                                    try:
                                        uv_lo, uv_hi = gmsh.model.getParametrizationBounds(2, abs(ft))
                                        u0, v0 = float(uv_lo[0]), float(uv_lo[1])
                                        u1, v1 = float(uv_hi[0]), float(uv_hi[1])
                                        if not all(math.isfinite(val) for val in (u0, v0, u1, v1)):
                                            continue
                                        uvs: list[float] = []
                                        for iu in range(5):
                                            u = u0 + (u1 - u0) * (iu / 4.0)
                                            for iv in range(5):
                                                v = v0 + (v1 - v0) * (iv / 4.0)
                                                uvs.extend((u, v))
                                        pts = gmsh.model.getValue(2, abs(ft), uvs)
                                        for k in range(0, len(pts) - 2, 3):
                                            px, py, pz = float(pts[k]), float(pts[k + 1]), float(pts[k + 2])
                                            if math.isfinite(px) and math.isfinite(py) and math.isfinite(pz):
                                                xs.append(px)
                                                ys.append(py)
                                                zs.append(pz)
                                    except Exception:
                                        continue
                                if not xs:
                                    return None
                                return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))

                            old_bbox = _solids_bbox(solids)
                            bbox_tol = max(0.5, 0.35 * val_mm)

                            def _snapshot_occ_2d() -> set[tuple[int, int]]:
                                return set(occ.getEntities(2))

                            def _rollback_new_vols(new_v: list[tuple[int, int]], prev_2d: set[tuple[int, int]]) -> None:
                                if new_v:
                                    try:
                                        occ.remove([v for v in new_v if v not in solids], recursive=False)
                                    except Exception:
                                        pass
                                try:
                                    orphan_2d = [e for e in occ.getEntities(2) if e not in prev_2d]
                                    if orphan_2d:
                                        occ.remove(orphan_2d, recursive=False)
                                except Exception:
                                    pass
                                try:
                                    occ.synchronize()
                                except Exception:
                                    pass

                            def _bbox_exceeds(ref_bb: tuple[float, ...], cand_bb: tuple[float, ...], tol: float) -> bool:
                                return (
                                    (ref_bb[0] - cand_bb[0]) > tol
                                    or (ref_bb[1] - cand_bb[1]) > tol
                                    or (ref_bb[2] - cand_bb[2]) > tol
                                    or (cand_bb[3] - ref_bb[3]) > tol
                                    or (cand_bb[4] - ref_bb[4]) > tol
                                    or (cand_bb[5] - ref_bb[5]) > tol
                                )

                            def _commit_new_vols(new_v: list[tuple[int, int]], prev_2d: set[tuple[int, int]]) -> bool:
                                nonlocal solids, old_vol_sum, old_bbox
                                if not new_v or len(new_v) != len(solids):
                                    _rollback_new_vols(new_v, prev_2d)
                                    return False
                                try:
                                    occ.synchronize()
                                    nv_vol = sum(abs(float(occ.getMass(3, t))) for _, t in new_v)
                                    # Reject corrupt/degenerate OCC fillet outputs before dropping the healthy solid
                                    if not (math.isfinite(nv_vol) and nv_vol > 1e-3 and (old_vol_sum <= 1e-3 or 0.5 * old_vol_sum < nv_vol < 1.5 * old_vol_sum)):
                                        raise ValueError("degenerate_fillet_volume")
                                    # Reject exploded OCC BSpline fillet spikes that expand the TRUE surface bbox
                                    new_bbox = _solids_bbox(new_v)
                                    if _bbox_exceeds(old_bbox, new_bbox, bbox_tol):
                                        surf_bb = _sampled_surface_bbox(new_v)
                                        if surf_bb is None or _bbox_exceeds(old_bbox, surf_bb, bbox_tol):
                                            raise ValueError("exploded_fillet_bbox")
                                        new_bbox = surf_bb
                                    # Verify every face of new_v has a valid non-null Gmsh type
                                    nf = gmsh.model.getBoundary(new_v, combined=False, oriented=False, recursive=False)
                                    if not nf:
                                        raise ValueError("empty_fillet_boundary")
                                except Exception:
                                    _rollback_new_vols(new_v, prev_2d)
                                    return False
                                to_drop = [s for s in solids if s not in new_v]
                                if to_drop:
                                    try:
                                        # CRITICAL: recursive=False! recursive=True deletes shared sub-entities
                                        # of new_v in Gmsh 4.x OCC and triggers C++ segfault on subsequent fillets.
                                        occ.remove(to_drop, recursive=False)
                                    except Exception:
                                        pass
                                solids = new_v
                                old_vol_sum = nv_vol
                                old_bbox = new_bbox
                                occ.synchronize()
                                return True

                            try:
                                _prev_2d_batch = _snapshot_occ_2d()
                                new_vols = _try_edge_op(cand_edges)
                                if new_vols and _commit_new_vols(new_vols, _prev_2d_batch):
                                    diag_entry["applied"] = True
                                    diag_entry["applied_edges"] = len(cand_edges)
                                    diag_entry["reason"] = "ok"
                                    built_ops.append(f"{fid}:{op}({len(cand_edges)}e)")
                                else:
                                    raise RuntimeError("empty_result_radius_too_large_or_tangent_conflict")
                            except Exception as batch_exc:
                                # Per-edge graceful fallback for multi-edge curved/cast junctions:
                                # apply each geometrically valid edge without letting one tangent seam abort the whole batch.
                                try:
                                    occ.synchronize()
                                except Exception:
                                    pass
                                applied_cnt = 0
                                if 1 < len(cand_edges) <= 24:
                                    # Snapshot edge midpoints before tags mutate across sequential fillet commits
                                    edge_mids: list[tuple[float, float, float]] = []
                                    for et in cand_edges:
                                        try:
                                            eb_i = gmsh.model.getBoundingBox(1, et)
                                            edge_mids.append((
                                                0.5 * (eb_i[0] + eb_i[3]),
                                                0.5 * (eb_i[1] + eb_i[4]),
                                                0.5 * (eb_i[2] + eb_i[5]),
                                            ))
                                        except Exception:
                                            continue
                                    for mx, my, mz in edge_mids:
                                        best_e: int | None = None
                                        best_d = 0.25
                                        lf_cur = gmsh.model.getBoundary(solids, combined=False, oriented=False, recursive=False)
                                        le_cur = gmsh.model.getBoundary(lf_cur, combined=False, oriented=False, recursive=False)
                                        for et_cur in dict.fromkeys(abs(t) for d, t in le_cur if d == 1):
                                            try:
                                                eb_c = gmsh.model.getBoundingBox(1, et_cur)
                                                dc = math.hypot(
                                                    0.5 * (eb_c[0] + eb_c[3]) - mx,
                                                    0.5 * (eb_c[1] + eb_c[4]) - my,
                                                    0.5 * (eb_c[2] + eb_c[5]) - mz,
                                                )
                                                if dc < best_d:
                                                    best_d = dc
                                                    best_e = et_cur
                                            except Exception:
                                                continue
                                        if best_e is None:
                                            continue
                                        _prev_2d_single = _snapshot_occ_2d()
                                        try:
                                            nv_single = _try_edge_op([best_e])
                                            if nv_single and _commit_new_vols(nv_single, _prev_2d_single):
                                                applied_cnt += 1
                                        except Exception:
                                            _rollback_new_vols([], _prev_2d_single)
                                            continue
                                if applied_cnt > 0:
                                    diag_entry["applied"] = True
                                    diag_entry["applied_edges"] = applied_cnt
                                    diag_entry["reason"] = f"partial_per_edge({applied_cnt}/{len(cand_edges)})"
                                    built_ops.append(f"{fid}:{op}({applied_cnt}/{len(cand_edges)}e)")
                                else:
                                    diag_entry["applied_edges"] = 0
                                    diag_entry["reason"] = str(batch_exc)
                                    warnings.append(f"{fid}: OpenCASCADE {op} (r={val_mm:g}mm, {len(cand_edges)}边) 跳过（{batch_exc}）")
                        else:
                            diag_entry["reason"] = "no_edges_matched"
                            warnings.append(f"{fid}: 未匹配到目标棱边 {target_str}，跳过")
                        fillet_diagnostics.append(diag_entry)

                elif op in ("subtract_body", "intersect_body"):
                    occ.synchronize()
                    if not solids:
                        raise RuntimeError(f"{fid}: {op} 前不存在基础实体")
                    tool_id = f.get("tool")
                    target_id = f.get("target")
                    keep_tool = bool(f.get("keep_tool", False))
                    live_set = set(gmsh.model.getEntities(3))

                    if tool_id:
                        t_raw = [v for v in body_vols.get(str(tool_id), []) if v in live_set]
                        if not t_raw:
                            raise RuntimeError(f"{fid}: 布尔工具实体 {tool_id} 不存在或已合并（请在 {tool_id} 中设 merge: false）")
                        tool_entities = [(d, t) for d, t in occ.copy(t_raw) if d == 3] if keep_tool else list(t_raw)
                    else:
                        mapper, normal = _make_mapper_for_feature(f, info)
                        depth = float(f["depth"])
                        if f.get("reverse"):
                            normal = (-normal[0], -normal[1], -normal[2])
                        surf = _add_profile_surface(occ, f["profile"], mapper, 0.0)
                        tool_entities = _extrude_surface(occ, surf, normal, depth)

                    if target_id:
                        obj_entities = [v for v in body_vols.get(str(target_id), []) if v in live_set]
                        if not obj_entities:
                            raise RuntimeError(f"{fid}: 布尔目标实体 {target_id} 不存在或已消费")
                    else:
                        tool_set = set(tool_entities)
                        obj_entities = [
                            v for v in solids
                            if v in live_set and v not in tool_set and v not in protected_vols
                        ]
                    if not obj_entities:
                        raise RuntimeError(f"{fid}: {op} 没有可作用的目标实体")

                    untouched = [
                        v for v in solids
                        if v in live_set and v not in set(obj_entities) and (keep_tool or v not in set(tool_entities))
                    ]
                    if op == "subtract_body":
                        out_b, _ = occ.cut(obj_entities, tool_entities, removeObject=True, removeTool=True)
                    else:
                        out_b, _ = occ.intersect(obj_entities, tool_entities, removeObject=True, removeTool=True)
                    res_vols = [(d, t) for d, t in (out_b or []) if d == 3]
                    if not res_vols:
                        raise RuntimeError(f"{fid}: {op} 布尔结果为空实体（请检查目标体与工具体是否有三维交集）")
                    solids = untouched + res_vols
                    body_vols[fid] = list(res_vols)
                    if target_id:
                        body_vols[str(target_id)] = list(res_vols)
                    if tool_id and not keep_tool:
                        protected_vols.difference_update(tool_entities)
                        body_vols.pop(str(tool_id), None)
                    built_ops.append(f"{fid}:{op}")

                elif op == "import_step":
                    raw_sp = str(f.get("step_path") or "").strip()
                    p_raw = Path(raw_sp)
                    if ".." in p_raw.parts:
                        raise PermissionError(f"{fid}: step_path 禁止路径穿越 '..'：{raw_sp!r}")
                    cand = p_raw if p_raw.is_absolute() else (root / p_raw)
                    sp = cand.resolve()
                    allowed_roots = [root, out_root, target_dir]
                    user_ws = app_paths.get_user_workspace(root)
                    if user_ws is not None:
                        allowed_roots.append(user_ws)
                    tmp_root = Path(tempfile.gettempdir()).resolve()
                    if target_dir.is_relative_to(tmp_root):
                        allowed_roots.append(tmp_root)
                    if not any(sp == ar or sp.is_relative_to(ar) for ar in allowed_roots):
                        raise PermissionError(f"{fid}: step_path 超出受控工作区范围：{raw_sp!r}")
                    if not sp.is_file():
                        raise FileNotFoundError(f"{fid}: import_step 文件不存在：{sp}")

                    occ.synchronize()
                    before_3d = set(gmsh.model.getEntities(3))
                    imported = occ.importShapes(str(sp))
                    occ.synchronize()
                    imp_vols = [(d, t) for d, t in (imported or []) if d == 3]
                    if not imp_vols:
                        imp_vols = sorted(set(gmsh.model.getEntities(3)) - before_3d)
                    if not imp_vols:
                        raise RuntimeError(f"{fid}: STEP 文件未包含有效 3D 实体：{sp.name}")

                    scale_val = float(f.get("scale", 1.0))
                    if abs(scale_val - 1.0) > 1e-9:
                        occ.dilate(imp_vols, 0.0, 0.0, 0.0, scale_val, scale_val, scale_val)
                    rx, ry, rz = (float(c) for c in (f.get("rot_deg") or [0.0, 0.0, 0.0]))
                    if abs(rx) > 1e-9:
                        occ.rotate(imp_vols, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, math.radians(rx))
                    if abs(ry) > 1e-9:
                        occ.rotate(imp_vols, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, math.radians(ry))
                    if abs(rz) > 1e-9:
                        occ.rotate(imp_vols, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, math.radians(rz))
                    tx, ty, tz = (float(c) for c in (f.get("pos_mm") or [0.0, 0.0, 0.0]))
                    if abs(tx) > 1e-9 or abs(ty) > 1e-9 or abs(tz) > 1e-9:
                        occ.translate(imp_vols, tx, ty, tz)
                    occ.synchronize()

                    bbs = [gmsh.model.getBoundingBox(3, t) for _, t in imp_vols]
                    xmin = min(b[0] for b in bbs)
                    ymin = min(b[1] for b in bbs)
                    zmin = min(b[2] for b in bbs)
                    xmax = max(b[3] for b in bbs)
                    ymax = max(b[4] for b in bbs)
                    zmax = max(b[5] for b in bbs)
                    states[fid] = {
                        "op": "import_step",
                        "plane": "front",
                        "bounds": [xmin, ymin, xmax, ymax],
                        "z0": zmin,
                        "z1": zmax,
                    }

                    imp_mode = str(f.get("mode") or "add").strip().lower()
                    if imp_mode == "add":
                        _fuse_into_solids(imp_vols, merge=bool(f.get("merge", True)), fid_tag=fid)
                    else:
                        if not solids:
                            raise RuntimeError(f"{fid}: import_step(mode={imp_mode!r}) 前不存在基础实体")
                        live_set = set(gmsh.model.getEntities(3))
                        imp_set = set(imp_vols)
                        obj_entities = [
                            v for v in solids
                            if v in live_set and v not in imp_set and v not in protected_vols
                        ]
                        if not obj_entities:
                            raise RuntimeError(f"{fid}: import_step(mode={imp_mode!r}) 没有可作用的目标实体")
                        untouched = [
                            v for v in solids
                            if v in live_set and v not in set(obj_entities) and v not in imp_set
                        ]
                        if imp_mode == "cut":
                            out_b, _ = occ.cut(obj_entities, imp_vols, removeObject=True, removeTool=True)
                        else:
                            out_b, _ = occ.intersect(obj_entities, imp_vols, removeObject=True, removeTool=True)
                        res_vols = [(d, t) for d, t in (out_b or []) if d == 3]
                        if not res_vols:
                            raise RuntimeError(f"{fid}: import_step(mode={imp_mode!r}) 布尔结果为空实体（请检查几何交集）")
                        solids = untouched + res_vols
                        body_vols[fid] = list(res_vols)
                    built_ops.append(f"{fid}:import_step:{imp_mode}")

                elif op == "shell":
                    occ.synchronize()
                    if not solids:
                        raise RuntimeError(f"{fid}: 抽壳特征前不存在实体")
                    t_wall = float(f["thickness"])
                    outward = bool(f.get("outward", False))
                    open_tags = _match_open_faces_for_shell(gmsh, f.get("open_faces") or [], states)
                    new_solids: list[tuple[int, int]] = []
                    for _d, vtag in solids:
                        if (_d, vtag) in protected_vols:
                            new_solids.append((_d, vtag))
                            continue
                        res = occ.addThickSolid(vtag, open_tags, t_wall if outward else -t_wall)
                        vols = [(d, t) for d, t in res if d == 3]
                        if vols:
                            new_solids.extend(vols)
                            if (3, vtag) not in vols:
                                try:
                                    occ.remove([(3, vtag)], recursive=True)
                                except Exception:
                                    pass
                        else:
                            new_solids.append((3, vtag))
                    solids = new_solids
                    face_thicks = list(f.get("face_thicknesses") or [])
                    if face_thicks:
                        # Apply thinning overrides (delta < 0, cut) BEFORE thickening overrides (delta > 0, fuse)
                        # so adjacent thickened walls automatically extend into the enlarged cavity corner.
                        face_thicks.sort(key=lambda item: float(item["thickness"]) - t_wall)
                        out_sgn = 1.0 if outward else -1.0
                        eps_mm = 0.05
                        for ft in face_thicks:
                            t_face = float(ft["thickness"])
                            delta = t_face - t_wall
                            if abs(delta) <= 1e-6:
                                continue
                            occ.synchronize()
                            f_info = refmod.resolve_face(ft["face"], states)
                            nx, ny, nz = (float(c) for c in f_info["normal"])
                            ox, oy, oz = refmod.local_uv_to_model(f_info, 0.0, 0.0)
                            c_out = ox * nx + oy * ny + oz * nz
                            c_shell = c_out + out_sgn * t_wall
                            matched_inner: list[tuple[int, int]] = []
                            for _, stag in gmsh.model.getEntities(2):
                                sb = gmsh.model.getBoundingBox(2, stag)
                                c_min = sb[0] * nx + sb[1] * ny + sb[2] * nz
                                c_max = sb[3] * nx + sb[4] * ny + sb[5] * nz
                                lo, hi = min(c_min, c_max), max(c_min, c_max)
                                if abs(hi - lo) < 0.25 and abs(0.5 * (lo + hi) - c_shell) < 0.35:
                                    matched_inner.append((2, stag))
                            if not matched_inner:
                                warnings.append(
                                    f"{fid}: 多厚度面 {ft['face'].get('target')}.{ft['face'].get('kind')} "
                                    f"(t={t_face:g}mm) 未匹配到对应壳体内表面，跳过"
                                )
                                continue
                            copied_surfs = [(d, t) for d, t in occ.copy(matched_inner) if d == 2]
                            if delta < 0.0:
                                # Thinner wall: shift slightly into air (+out_sgn*n) and cut toward outer face (-out_sgn*n)
                                occ.translate(copied_surfs, out_sgn * nx * eps_mm, out_sgn * ny * eps_mm, out_sgn * nz * eps_mm)
                                ext_len = abs(delta) + eps_mm
                                dx, dy, dz = -out_sgn * nx * ext_len, -out_sgn * ny * ext_len, -out_sgn * nz * ext_len
                                out_d = occ.extrude(copied_surfs, dx, dy, dz)
                                delta_vols = [(d, t) for d, t in out_d if d == 3]
                                if delta_vols:
                                    _cut_from_solids(delta_vols)
                            else:
                                # Thicker wall: shift slightly into solid (-out_sgn*n) and fuse along +out_sgn*n
                                occ.translate(copied_surfs, -out_sgn * nx * eps_mm, -out_sgn * ny * eps_mm, -out_sgn * nz * eps_mm)
                                ext_len = delta + eps_mm
                                dx, dy, dz = out_sgn * nx * ext_len, out_sgn * ny * ext_len, out_sgn * nz * ext_len
                                out_d = occ.extrude(copied_surfs, dx, dy, dz)
                                delta_vols = [(d, t) for d, t in out_d if d == 3]
                                if delta_vols:
                                    _fuse_into_solids(delta_vols, merge=True)
                    built_ops.append(
                        f"{fid}:shell(t={t_wall:g},open={len(open_tags)}"
                        + (f",overrides={len(face_thicks)}" if face_thicks else "")
                        + ")"
                    )

                elif op == "mirror":
                    occ.synchronize()
                    if not solids:
                        raise RuntimeError(f"{fid}: 镜像特征前不存在实体")
                    mp = f.get("mirror_plane", "right")
                    poff = float(f.get("plane_offset") or 0.0)
                    if isinstance(mp, dict):
                        minfo = refmod.resolve_face(mp, states)
                        a, b, c = (float(x) for x in minfo["normal"])
                        mx, my, mz = refmod.local_uv_to_model(minfo, 0.0, 0.0)
                        d_coef = -(a * mx + b * my + c * mz)
                    else:
                        a, b, c = _plane_normal(str(mp))
                        d_coef = -poff
                    copies = occ.copy(solids)
                    occ.symmetrize(copies, a, b, c, d_coef)
                    mirrored_vols = [(d, t) for d, t in copies if d == 3]
                    _fuse_into_solids(mirrored_vols, merge=bool(f.get("merge", True)))
                    built_ops.append(f"{fid}:mirror")

                elif op == "loft":
                    plane = str(f.get("plane") or "front").lower()
                    secs = f["sections"]
                    wall = f.get("wall_thickness")
                    loft_mode = str(f.get("mode") or "add").lower()
                    is_oriented = bool(f.get("oriented")) or any("origin" in s for s in secs)
                    make_ruled = bool(f["ruled"]) if "ruled" in f else (len(secs) == 2)
                    wires = []
                    if is_oriented:
                        frames = _compute_oriented_loft_frames(secs)
                        for sec, (org, u_vec, v_vec, n_vec) in zip(secs, frames):
                            mapper = lambda u, v, w=0.0, o=org, uv=u_vec, vv=v_vec, nv=n_vec: (
                                o[0] + u * uv[0] + v * vv[0] + w * nv[0],
                                o[1] + u * uv[1] + v * vv[1] + w * nv[1],
                                o[2] + u * uv[2] + v * vv[2] + w * nv[2],
                            )
                            wires.append(_add_profile_wire(occ, sec["profile"], mapper, 0.0, analytic_circle=False))
                        thru_kw = (
                            {"continuity": "C1", "parametrization": "ChordLength"}
                            if not make_ruled and len(wires) >= 3
                            else {}
                        )
                        out = occ.addThruSections(
                            wires,
                            makeSolid=True,
                            makeRuled=make_ruled,
                            maxDegree=3,
                            **thru_kw,
                        )
                        loft_vols = [(d, t) for d, t in out if d == 3]
                        if loft_mode != "cut" and wall is not None and float(wall) > 0.0 and loft_vols:
                            inner_wires = []
                            all_ok = True
                            for s_i, (sec, (org, u_vec, v_vec, n_vec)) in enumerate(zip(secs, frames)):
                                ip = _inset_profile(sec["profile"], float(wall))
                                if ip is None:
                                    all_ok = False
                                    break
                                w_ext = -0.5 if s_i == 0 else (0.5 if s_i == len(secs) - 1 else 0.0)
                                mapper = lambda u, v, w=0.0, o=org, uv=u_vec, vv=v_vec, nv=n_vec, we=w_ext: (
                                    o[0] + u * uv[0] + v * vv[0] + (w + we) * nv[0],
                                    o[1] + u * uv[1] + v * vv[1] + (w + we) * nv[1],
                                    o[2] + u * uv[2] + v * vv[2] + (w + we) * nv[2],
                                )
                                inner_wires.append(_add_profile_wire(occ, ip, mapper, 0.0, analytic_circle=False))
                            if all_ok and len(inner_wires) >= 2:
                                in_out = occ.addThruSections(
                                    inner_wires, makeSolid=True, makeRuled=make_ruled, maxDegree=3, **thru_kw
                                )
                                in_vols = [(d, t) for d, t in in_out if d == 3]
                                if in_vols:
                                    cut_r, _ = occ.cut(loft_vols, in_vols, removeObject=True, removeTool=True)
                                    loft_vols = [(d, t) for d, t in cut_r if d == 3]
                        if loft_mode == "cut":
                            if not solids:
                                raise RuntimeError(f"{fid}: 放样切除前不存在基础实体")
                            if not loft_vols:
                                raise RuntimeError(f"{fid}: OpenCASCADE loft(cut) 未生成有效切除工具体")
                            occ.synchronize()
                            vol_before = sum(abs(float(occ.getMass(3, t))) for _, t in solids)
                            _cut_from_solids(loft_vols)
                            occ.synchronize()
                            vol_after = sum(abs(float(occ.getMass(3, t))) for _, t in solids)
                            if vol_before - vol_after <= 1e-4:
                                warnings.append(f"{fid}: OpenCASCADE loft(cut) 未切除任何材料（请检查放样截面是否穿过实体）")
                            built_ops.append(f"{fid}:loft3d_cut({len(secs)}s)")
                        else:
                            _fuse_into_solids(loft_vols, merge=bool(f.get("merge", True)), fid_tag=fid)
                            st_l = compiler._static_loft_state(f)
                            if st_l is not None:
                                states[fid] = st_l
                            built_ops.append(f"{fid}:loft3d({len(secs)}s)")
                        pattern_sources[fid] = (f, info)
                    else:
                        for sec in secs:
                            off = float(sec["offset"])
                            mapper = lambda u, v, w=0.0, pl=plane, o=off: _plane_uv_to_world(pl, u, v, o + w)
                            wires.append(_add_profile_wire(occ, sec["profile"], mapper, 0.0, analytic_circle=False))
                        thru_kw = (
                            {"continuity": "C1", "parametrization": "ChordLength"}
                            if not make_ruled and len(wires) >= 3
                            else {}
                        )
                        out = occ.addThruSections(
                            wires,
                            makeSolid=True,
                            makeRuled=make_ruled,
                            maxDegree=3,
                            **thru_kw,
                        )
                        loft_vols = [(d, t) for d, t in out if d == 3]
                        if loft_mode != "cut" and wall is not None and float(wall) > 0.0 and loft_vols:
                            inner_wires = []
                            offs = [float(s["offset"]) for s in secs]
                            dir_sgn = 1.0 if offs[-1] > offs[0] else -1.0
                            all_ok = True
                            for s_i, sec in enumerate(secs):
                                ip = _inset_profile(sec["profile"], float(wall))
                                if ip is None:
                                    all_ok = False
                                    break
                                off = float(sec["offset"])
                                if s_i == 0:
                                    off -= dir_sgn * 0.5
                                elif s_i == len(secs) - 1:
                                    off += dir_sgn * 0.5
                                mapper = lambda u, v, w=0.0, pl=plane, o=off: _plane_uv_to_world(pl, u, v, o + w)
                                inner_wires.append(_add_profile_wire(occ, ip, mapper, 0.0, analytic_circle=False))
                            if all_ok and len(inner_wires) >= 2:
                                in_out = occ.addThruSections(
                                    inner_wires, makeSolid=True, makeRuled=make_ruled, maxDegree=3, **thru_kw
                                )
                                in_vols = [(d, t) for d, t in in_out if d == 3]
                                if in_vols:
                                    cut_r, _ = occ.cut(loft_vols, in_vols, removeObject=True, removeTool=True)
                                    loft_vols = [(d, t) for d, t in cut_r if d == 3]
                        if loft_mode == "cut":
                            if not solids:
                                raise RuntimeError(f"{fid}: 放样切除前不存在基础实体")
                            if not loft_vols:
                                raise RuntimeError(f"{fid}: OpenCASCADE loft(cut) 未生成有效切除工具体")
                            occ.synchronize()
                            vol_before = sum(abs(float(occ.getMass(3, t))) for _, t in solids)
                            _cut_from_solids(loft_vols)
                            occ.synchronize()
                            vol_after = sum(abs(float(occ.getMass(3, t))) for _, t in solids)
                            if vol_before - vol_after <= 1e-4:
                                warnings.append(f"{fid}: OpenCASCADE loft(cut) 未切除任何材料（请检查放样截面是否穿过实体）")
                            built_ops.append(f"{fid}:loft_cut({len(secs)}s)")
                        else:
                            _fuse_into_solids(loft_vols, merge=bool(f.get("merge", True)), fid_tag=fid)
                            states[fid] = refmod.datum_feature_state(
                                secs[0]["profile"], plane, float(secs[0]["offset"]), float(secs[-1]["offset"]) - float(secs[0]["offset"])
                            )
                            built_ops.append(f"{fid}:loft({len(secs)}s)")
                        pattern_sources[fid] = (f, info)

                elif op == "sweep":
                    plane = str(f.get("plane") or "front").lower()
                    w_off = float(f.get("start_offset") or 0.0)
                    tri_req = str(f.get("trihedron") or "").strip()
                    tri_seq = list(dict.fromkeys([tri_req, "", "DiscreteTrihedron", "CorrectedFrenet", "Frenet"]))
                    mapper = lambda u, v, w=0.0, pl=plane: _plane_uv_to_world(pl, u, v, w)
                    surf_outer = _add_profile_surface(occ, f["profile"], mapper, w_off)
                    wire_outer = _build_sweep_spine_wire(occ, f["path"], extend_ends_mm=0.0)
                    sweep_vols: list[tuple[int, int]] = []
                    for tri_try in tri_seq:
                        try:
                            out = occ.addPipe([(2, surf_outer)], wire_outer, trihedron=tri_try)
                            sweep_vols = [(d, t) for d, t in out if d == 3]
                            if sweep_vols:
                                break
                        except Exception:
                            continue
                    wall = f.get("wall_thickness")
                    if wall is not None and float(wall) > 0.0 and sweep_vols:
                        ip = _inset_profile(f["profile"], float(wall))
                        if ip is not None:
                            try:
                                from core import sweep_geometry as sweeps
                            except ImportError:
                                from src.core import sweep_geometry as sweeps
                            s0 = next(sweeps.segments(f["path"]))
                            t0 = s0["tangent_start"]
                            # Shift inner start profile slightly back along -t0 so open pipe ends punch cleanly!
                            ext_mm = 0.5
                            inner_mapper = lambda u, v, w=0.0, pl=plane, tvec=t0: tuple(
                                _plane_uv_to_world(pl, u, v, w)[k] - tvec[k] * ext_mm for k in range(3)
                            )
                            surf_in = _add_profile_surface(occ, ip, inner_mapper, w_off)
                            wire_in = _build_sweep_spine_wire(occ, f["path"], extend_ends_mm=ext_mm)
                            in_vols: list[tuple[int, int]] = []
                            for tri_try in tri_seq:
                                try:
                                    in_out = occ.addPipe([(2, surf_in)], wire_in, trihedron=tri_try)
                                    in_vols = [(d, t) for d, t in in_out if d == 3]
                                    if in_vols:
                                        break
                                except Exception:
                                    continue
                            if in_vols:
                                cut_r, _ = occ.cut(sweep_vols, in_vols, removeObject=True, removeTool=True)
                                sweep_vols = [(d, t) for d, t in cut_r if d == 3]
                    _fuse_into_solids(sweep_vols, merge=bool(f.get("merge", True)))
                    pattern_sources[fid] = (f, info)
                    built_ops.append(f"{fid}:sweep")

                elif op == "cut_sweep":
                    if not solids:
                        raise RuntimeError(f"{fid}: 扫掠切除前不存在基础实体")
                    plane = str(f.get("plane") or "front").lower()
                    w_off = float(f.get("start_offset") or 0.0)
                    tri_req = str(f.get("trihedron") or "").strip()
                    tri_seq = list(dict.fromkeys([tri_req, "", "DiscreteTrihedron", "CorrectedFrenet", "Frenet"]))
                    mapper = lambda u, v, w=0.0, pl=plane: _plane_uv_to_world(pl, u, v, w)
                    surf_cut = _add_profile_surface(occ, f["profile"], mapper, w_off)
                    wire_cut = _build_sweep_spine_wire(occ, f["path"], extend_ends_mm=0.0)
                    cut_vols: list[tuple[int, int]] = []
                    for tri_try in tri_seq:
                        try:
                            out_cs = occ.addPipe([(2, surf_cut)], wire_cut, trihedron=tri_try)
                            cut_vols = [(d, t) for d, t in out_cs if d == 3]
                            if cut_vols:
                                break
                        except Exception:
                            continue
                    if not cut_vols:
                        raise RuntimeError(f"{fid}: OpenCASCADE cut_sweep 未生成有效扫掠切除工具体")
                    occ.synchronize()
                    vol_before = sum(abs(float(occ.getMass(3, t))) for _, t in solids)
                    _cut_from_solids(cut_vols)
                    occ.synchronize()
                    vol_after = sum(abs(float(occ.getMass(3, t))) for _, t in solids)
                    if vol_before - vol_after <= 1e-4:
                        warnings.append(f"{fid}: OpenCASCADE cut_sweep 未切除任何材料（请检查扫掠路径是否穿过实体）")
                    pattern_sources[fid] = (f, info)
                    built_ops.append(f"{fid}:cut_sweep")

                elif op == "cosmetic_thread":
                    thread_annotations.append({
                        "feature_id": fid,
                        "source": "cosmetic_thread",
                        "spec": str(f["spec"]),
                        "thread_callout": str(f["thread_callout"]),
                        "thread_diameter_mm": float(f["thread_diameter"]),
                        "edge_diameter_mm": float(f["edge_diameter"]),
                        "depth_mm": float(f["depth"]),
                        "center_mm": [round(float(v), 4) for v in f["center_mm"]],
                        "axis": [round(float(v), 6) for v in f["axis"]],
                        "count": 1,
                    })
                    built_ops.append(f"{fid}:cosmetic_thread({f['spec']})")

                elif op == "rib":
                    rib_vols = _build_rib_solids(occ, gmsh, f, solids)
                    _fuse_into_solids(rib_vols, merge=True)
                    pattern_sources[fid] = (f, info)
                    built_ops.append(f"{fid}:rib")

                elif op == "helix":
                    helix_vols = _build_helix_solids(occ, f)
                    if str(f.get("mode") or "add").lower() == "cut":
                        _cut_from_solids(helix_vols)
                    else:
                        _fuse_into_solids(helix_vols, merge=bool(f.get("merge", True)))
                    built_ops.append(f"{fid}:helix({f.get('mode', 'add')})")

                elif op == "angled":
                    diag = _current_diag()
                    ang_vols = _build_angled_solids(occ, f, diag)
                    if str(f.get("mode") or "extrude").lower() == "cut":
                        _cut_from_solids(ang_vols)
                    else:
                        _fuse_into_solids(ang_vols, merge=bool(f.get("merge", True)))
                    pattern_sources[fid] = (f, info)
                    built_ops.append(f"{fid}:angled({f.get('mode', 'extrude')})")

                elif op == "engrave_text":
                    if not solids:
                        raise RuntimeError(f"{fid}: 文字刻字/凸字特征前不存在基础实体")
                    mapper, normal = _make_mapper_for_feature(f, info)
                    if f.get("reverse"):
                        normal = (-normal[0], -normal[1], -normal[2])
                    t_mode = str(f.get("mode") or "engrave").lower()
                    txt_vols, txt_meta = text_engraver.build_text_solids_occ(
                        occ,
                        text=str(f["text"]),
                        mapper=mapper,
                        normal=normal,
                        font_height_mm=float(f.get("font_height") or 8.0),
                        depth_mm=float(f.get("depth") or 0.6),
                        mode=t_mode,
                        stroke_width_mm=f.get("stroke_width"),
                        cx=float(f.get("cx") or 0.0),
                        cy=float(f.get("cy") or 0.0),
                        align=str(f.get("align") or "center"),
                        angle_deg=float(f.get("angle_deg") or 0.0),
                    )
                    if txt_meta.get("skipped_chars"):
                        warnings.append(f"{fid}: 文字包含暂未内置字形字符 {txt_meta['skipped_chars']}，已跳过")
                    if txt_vols:
                        if t_mode == "engrave":
                            _cut_from_solids(txt_vols)
                        else:
                            _fuse_into_solids(txt_vols, merge=True)
                    built_ops.append(f"{fid}:engrave_text({t_mode}:{txt_meta['char_count']}ch)")

                else:
                    warnings.append(f"{fid}: OpenCASCADE 后端暂未原生实现 op={op!r}（需 SolidWorks 原生内核）")

            occ.synchronize()
            vol_entities = gmsh.model.getEntities(3)
            if not vol_entities:
                raise RuntimeError("OpenCASCADE 建模结果为空实体（请检查特征轮廓或切除是否切穿整个零件）")

            # Purge any orphaned sketch points/curves/surfaces not belonging to the final 3D solid(s)
            # so STEP export and bounding boxes are 100% clean watertight 3D B-rep geometry!
            bnd_2 = gmsh.model.getBoundary(vol_entities, combined=False, oriented=False, recursive=False)
            bnd_1 = gmsh.model.getBoundary(bnd_2, combined=False, oriented=False, recursive=False)
            bnd_0 = gmsh.model.getBoundary(bnd_1, combined=False, oriented=False, recursive=False)
            keep_set = (
                {(d, abs(t)) for d, t in vol_entities}
                | {(d, abs(t)) for d, t in bnd_2}
                | {(d, abs(t)) for d, t in bnd_1}
                | {(d, abs(t)) for d, t in bnd_0}
            )
            for dim_k in (2, 1, 0):
                for e in gmsh.model.getEntities(dim_k):
                    if (e[0], abs(e[1])) not in keep_set:
                        try:
                            occ.remove([e], recursive=False)
                        except Exception:
                            pass
            occ.synchronize()
            vol_entities = gmsh.model.getEntities(3)

            total_vol_mm3 = sum(abs(float(occ.getMass(3, t))) for _, t in vol_entities)
            total_area_mm2 = sum(abs(float(occ.getMass(2, t))) for _, t in gmsh.model.getEntities(2))
            # Weighted center of mass
            com_acc = [0.0, 0.0, 0.0]
            for _, t in vol_entities:
                vm = abs(float(occ.getMass(3, t)))
                cx, cy, cz = occ.getCenterOfMass(3, t)
                com_acc[0] += cx * vm
                com_acc[1] += cy * vm
                com_acc[2] += cz * vm
            com_mm = [round(c / total_vol_mm3, 3) for c in com_acc] if total_vol_mm3 > 0 else [0.0, 0.0, 0.0]

            # Export ISO 10303 STEP solid BEFORE meshing
            gmsh.write(str(step_path))

            # Generate 2D surface mesh -> export STL + WebGL mesh.json
            mesh_payload = _extract_current_mesh_json(gmsh)
            gmsh.write(str(stl_path))
        finally:
            gmsh.finalize()

    # R10.1: Track REAL material provenance — NEVER silently fabricate Q235 or fake steel density!
    mfg_cfg = norm.get("manufacturing") if isinstance(norm.get("manufacturing"), dict) else {}
    drw_cfg = norm.get("drawing") if isinstance(norm.get("drawing"), dict) else {}
    raw_mfg_mat = mfg_cfg.get("material")
    raw_drw_mat = drw_cfg.get("material")
    custom_dens = mfg_cfg.get("density_kg_m3") if isinstance(mfg_cfg.get("density_kg_m3"), (int, float)) and float(mfg_cfg["density_kg_m3"]) > 0 else None

    if raw_mfg_mat is not None and not mfg_prim._is_unconfirmed_material_str(raw_mfg_mat):
        mat_in = str(raw_mfg_mat).strip()
        mat_source = str(mfg_cfg.get("material_source") or "instruction_manufacturing")
    elif raw_drw_mat is not None and not mfg_prim._is_unconfirmed_material_str(raw_drw_mat):
        mat_in = str(raw_drw_mat).strip()
        mat_source = "instruction_drawing_draft"
    else:
        mat_in = ""
        mat_source = "unconfirmed"

    raw_cond = str(mfg_cfg.get("supply_condition") or "").strip()
    mat_info = mfg_prim.resolve_sw_material(mat_in, supply_condition=raw_cond, custom_density_kg_m3=custom_dens)
    mat_info["source"] = mat_source
    mat_info["supply_condition_source"] = (
        str(mfg_cfg.get("supply_condition_source") or "instruction_manufacturing")
        if raw_cond
        else ("material_designation_suffix" if mat_info.get("supply_condition") else "unconfirmed")
    )
    mat_info["confirmed"] = bool(
        mat_source in ("user_confirmed", "instruction_manufacturing", "drawing_spec")
        and (mat_info["known_in_catalog"] or bool(mfg_cfg.get("unknown_grade_acknowledged")))
    )
    dens = float(mat_info["density_kg_m3"]) if mat_info.get("density_kg_m3") is not None else None
    mass_kg = round((total_vol_mm3 * 1e-9) * dens, 5) if dens is not None else None

    mesh_payload["volume_mm3"] = round(total_vol_mm3, 2)
    mesh_payload["mass_kg"] = mass_kg
    mesh_payload["material_grade_status"] = mat_info["grade_status"]
    mesh_payload["material_source"] = mat_source
    mesh_payload["bodies"] = len(vol_entities)
    mesh_payload["part_name"] = norm["name"]
    mesh_path.write_text(json.dumps(mesh_payload, ensure_ascii=False), encoding="utf-8")

    # Save sibling instruction.json & build_report.json so v3.8.0 Release Packager & v3.9.0 Drawings auto-consume it!
    (target_dir / "instruction.json").write_text(json.dumps(norm, ensure_ascii=False, indent=2), encoding="utf-8")

    # Relative paths under output/ for seamless handoff to DFM / GB Drawings / Release Packager
    rel_step = step_path.relative_to(out_root).as_posix() if step_path.is_relative_to(out_root) else ""
    rel_dir = target_dir.relative_to(out_root).as_posix() if target_dir.is_relative_to(out_root) else ""

    # Independent post-build STEP B-rep geometric acceptance (when requirements or wall guards are given)
    acceptance_report: dict[str, Any] | None = None
    acceptance_failed = False
    if (
        (isinstance(requirements_text, str) and requirements_text.strip())
        or isinstance(geometry_requirements, dict)
        or float(min_wall_mm or 0.0) > 0.0
        or float(min_floor_mm or 0.0) > 0.0
    ):
        try:
            from core import occ_acceptance as _occ_acc  # type: ignore
        except ImportError:
            from src.core import occ_acceptance as _occ_acc  # type: ignore
        acceptance_report = _occ_acc.evaluate_step_acceptance(
            step_path,
            requirements_text=requirements_text,
            requirements=geometry_requirements,
            instruction=norm,
            build_warnings=list(warnings),
            min_wall_mm=float(min_wall_mm or 0.0),
            min_floor_mm=float(min_floor_mm or 0.0),
        )
        if acceptance_report.get("passed") is False:
            acceptance_failed = True
            for fail in (acceptance_report.get("failures") or [])[:8]:
                f_msg = f"[STEP 验收失败/{fail.get('code')}] {fail.get('message')}"
                if f_msg not in warnings:
                    warnings.append(f_msg)

    report = {
        "engine": "opencascade_gmsh_v4.2",
        "sw_solver_calls": 0,
        "solidworks_required": False,
        "build_id": build_id,
        "built_at": _utc_now(),
        "ok": True,
        "accepted": (not warnings) and (not acceptance_failed),
        "acceptance": acceptance_report,
        **({"source_task": source_task} if source_task else {}),
        **(
            {
                "resolved_params": param_resolution["resolved_params"],
                "param_definitions": param_resolution["definitions"],
                "param_substitutions": len(param_resolution["substitutions"]),
            }
            if param_resolution
            else {}
        ),
        "name": norm["name"],
        "bodies": len(vol_entities),
        "dims_mm": mesh_payload["bbox_mm"],
        "built_ops": built_ops,
        "execution_order": exec_meta,
        "warnings": warnings,
        "fillet_diagnostics": fillet_diagnostics,
        "thread_annotations": thread_annotations,
        "step": str(step_path),
        "relative_step_path": rel_step,
        "relative_build_dir": rel_dir,
        "step_bytes": step_path.stat().st_size,
        "step_sha256": _sha256_file(step_path),
        "stl": str(stl_path),
        "stl_bytes": stl_path.stat().st_size,
        "mesh_json": str(mesh_path),
        "flat_dxf": str(flat_dxf_path) if flat_dxf_path else None,
        "sheet_metal_flat_blank": sheet_metal_flat_info,
        "urls": {
            "step": f"/api/workbench/occ-builds/{build_id}/file/step",
            "stl": f"/api/workbench/occ-builds/{build_id}/file/stl",
            "mesh_json": f"/api/workbench/occ-builds/{build_id}/file/mesh",
            "flat_dxf": f"/api/workbench/occ-builds/{build_id}/file/dxf" if flat_dxf_path else None,
        },
        "manufacturing": {
            "material": mat_info,
            "thread_annotations": thread_annotations,
            "mass_properties": {
                "ok": total_vol_mm3 > 0.0,
                "mass_kg": mass_kg,
                "density_kg_m3": dens,
                "volume_mm3": round(total_vol_mm3, 2),
                "surface_area_mm2": round(total_area_mm2, 2),
                "center_of_mass_mm": com_mm,
            },
        },
        "mesh_summary": {
            "triangle_count": mesh_payload["triangle_count"],
            "edge_segment_count": mesh_payload["edge_segment_count"],
            "bbox_mm": mesh_payload["bbox_mm"],
        },
    }
    (target_dir / "build_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def get_occ_build_file(build_id: str, kind: str, *, project_root: Path | None = None) -> Path:
    """Safely locate an artifact (`step`, `stl`, `mesh`, `dxf`) for an OCC build_id."""
    bid = str(build_id or "").strip()
    if not _BUILD_ID_RE.match(bid):
        raise ValueError(f"非法 OCC 建模编号：{build_id!r}")
    ext_map = {"step": "*.step", "stl": "*.stl", "mesh": "*.mesh.json", "dxf": "*_flat.dxf"}
    pat = ext_map.get(str(kind or "").lower())
    if not pat:
        raise ValueError(f"不支持的文件类型：{kind!r}（可选：step / stl / mesh / dxf）")
    root = Path(project_root or PROJECT_ROOT).resolve()
    base = (app_paths.get_output_root(root) / "occ_builds").resolve()
    bdir = (base / bid).resolve()
    if not bdir.is_dir() or not bdir.is_relative_to(base):
        raise FileNotFoundError(f"未找到 OCC 建模记录：{bid}")
    matches = sorted(bdir.glob(pat))
    if not matches:
        raise FileNotFoundError(f"OCC 建模记录 {bid} 中不存在 {kind} 文件")
    return matches[0]
