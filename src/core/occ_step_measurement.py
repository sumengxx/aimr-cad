# -*- coding: utf-8 -*-
"""Pure OpenCASCADE / Gmsh STEP B-rep Geometry Measurement Layer.

Extracted from `occ_acceptance.py` (P2 modular architecture):
  - Reads exported `.STEP` solids completely independently of AI feature trees.
  - Measures solid counts, global bounding box, dominant axis, planar faces,
    outer cylindrical bosses, internal holes & counterbores, recessed planar
    pockets, B-rep fillets (R), 45° planar/conical chamfers (C), and remaining
    floor/wall/ligament thicknesses.

Zero SolidWorks COM calls (`sw_solver_calls = 0`).
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

try:
    from core import occ_builder
    from core.occ_wall_geometry import (
        exterior_breakouts,
        flush_spotface,
        is_planar_bevel,
        opens_into_recess,
        split_half_bore_info,
    )
except ImportError:
    from src.core import occ_builder
    from src.core.occ_wall_geometry import (
        exterior_breakouts,
        flush_spotface,
        is_planar_bevel,
        opens_into_recess,
        split_half_bore_info,
    )


_AXIS_NAMES = ("x", "y", "z")
_AXIS_VECS = {
    "x": (1.0, 0.0, 0.0),
    "y": (0.0, 1.0, 0.0),
    "z": (0.0, 0.0, 1.0),
}
_PERP_AXES = {
    "x": (1, 2),  # (Y, Z)
    "y": (0, 2),  # (X, Z)
    "z": (0, 1),  # (X, Y)
}


def _cluster_1d(values: list[float], tol: float = 0.05) -> list[float]:
    """Group 1D coordinate values within tolerance and return sorted cluster averages."""
    if not values:
        return []
    ordered = sorted(float(v) for v in values)
    clusters: list[list[float]] = [[ordered[0]]]
    for v in ordered[1:]:
        if abs(v - clusters[-1][-1]) <= tol:
            clusters[-1].append(v)
        else:
            clusters.append([v])
    return [round(sum(c) / len(c), 4) for c in clusters]


_ENTRY_SIDE_ZH: dict[tuple[str, str], str] = {
    ("z", "max"): "顶面 (+Z)",
    ("z", "min"): "底面 (-Z)",
    ("x", "max"): "右侧面 (+X)",
    ("x", "min"): "左侧面 (-X)",
    ("y", "max"): "背面 (+Y)",
    ("y", "min"): "正面 (-Y)",
}


def _entry_side_label(axis: str, side: str) -> str:
    return _ENTRY_SIDE_ZH.get((str(axis or "z").lower(), str(side or "").lower()), f"{str(axis).upper()}:{side}")



def _classify_axis(vec: tuple[float, float, float]) -> tuple[str, tuple[float, float, float]]:
    vx, vy, vz = (float(c) for c in vec)
    ln = math.sqrt(vx * vx + vy * vy + vz * vz) or 1.0
    ux, uy, uz = vx / ln, vy / ln, vz / ln
    # Canonicalize sign so largest component is positive
    m = max((abs(ux), 0), (abs(uy), 1), (abs(uz), 2))[1]
    if (ux, uy, uz)[m] < 0:
        ux, uy, uz = -ux, -uy, -uz
    for name, ref in _AXIS_VECS.items():
        if abs(ux * ref[0] + uy * ref[1] + uz * ref[2]) >= 0.999:
            return name, ref
    return "oblique", (round(ux, 6), round(uy, 6), round(uz, 6))


def _point_line_dist_perp(pt: tuple[float, float, float], axis_pt: tuple[float, float, float], axis_vec: tuple[float, float, float]) -> float:
    dx, dy, dz = pt[0] - axis_pt[0], pt[1] - axis_pt[1], pt[2] - axis_pt[2]
    proj = dx * axis_vec[0] + dy * axis_vec[1] + dz * axis_vec[2]
    rx = dx - proj * axis_vec[0]
    ry = dy - proj * axis_vec[1]
    rz = dz - proj * axis_vec[2]
    return math.sqrt(rx * rx + ry * ry + rz * rz)


def _merged_angular_sweep_deg(ranges: list[tuple[float, float]]) -> float:
    """Compute union angular coverage in degrees (0..360) for coaxial cylindrical faces."""
    if not ranges:
        return 360.0
    intervals: list[tuple[float, float]] = []
    two_pi = 2.0 * math.pi
    for raw_lo, raw_hi in ranges:
        lo, hi = (float(raw_lo), float(raw_hi)) if raw_lo <= raw_hi else (float(raw_hi), float(raw_lo))
        span = hi - lo
        if span >= two_pi - 1e-4:
            return 360.0
        if span <= 1e-7:
            continue
        a = lo % two_pi
        b = a + span
        if b <= two_pi:
            intervals.append((a, b))
        else:
            intervals.append((a, two_pi))
            intervals.append((0.0, b - two_pi))
    if not intervals:
        return 0.0
    intervals.sort()
    merged: list[list[float]] = [[intervals[0][0], intervals[0][1]]]
    for a, b in intervals[1:]:
        if a <= merged[-1][1] + 1e-4:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    total_rad = sum(b - a for a, b in merged)
    return min(360.0, math.degrees(total_rad))


def _merge_cylinders(
    raw_cyls: list[dict[str, Any]],
    outer_bounds: list[float],
    point_inside_fn: Any = None,
) -> list[dict[str, Any]]:
    """Merge split cylindrical seam faces belonging to the exact same hole or boss."""
    groups: list[dict[str, Any]] = []
    for c in raw_cyls:
        matched = None
        for g in groups:
            if g["kind"] != c["kind"] or g["axis"] != c["axis"]:
                continue
            if abs(g["diameter_mm"] - c["diameter_mm"]) > 0.02:
                continue
            dot = abs(sum(g["axis_vec"][k] * c["axis_vec"][k] for k in range(3)))
            if dot < 0.999:
                continue
            if _point_line_dist_perp(c["axis_point"], g["axis_point"], g["axis_vec"]) > 0.02:
                continue
            # Merge seams within B-rep numerical tolerance, never bridge a machining gap.
            if c["span_lo"] <= g["span_hi"] + 1e-5 and c["span_hi"] >= g["span_lo"] - 1e-5:
                matched = g
                break
        u_rng = c.get("u_range")
        if matched is None:
            groups.append({
                "kind": c["kind"],
                "axis": c["axis"],
                "axis_vec": c["axis_vec"],
                "axis_point": c["axis_point"],
                "diameter_mm": c["diameter_mm"],
                "span_lo": c["span_lo"],
                "span_hi": c["span_hi"],
                "face_count": 1,
                "edges": set(c.get("edges", ())),
                "u_ranges": [u_rng] if u_rng is not None else [],
            })
        else:
            matched["span_lo"] = min(matched["span_lo"], c["span_lo"])
            matched["span_hi"] = max(matched["span_hi"], c["span_hi"])
            matched["face_count"] += 1
            matched["edges"].update(c.get("edges", ()))
            if u_rng is not None:
                matched["u_ranges"].append(u_rng)

    out: list[dict[str, Any]] = []
    boss_groups = [g for g in groups if g["kind"] == "boss"]
    for g in groups:
        # Exclude open (<175°) concave exterior profile arcs & corner fillets (e.g. R60 curved arm,
        # R15 rib blend, R2 inner fillet) from cylindrical holes while keeping full 360° bores and 180° slot ends.
        sweep_deg = _merged_angular_sweep_deg(g["u_ranges"])
        if g["kind"] == "hole" and sweep_deg < 175.0:
            continue
        ax = g["axis"]
        ax_vec = g["axis_vec"]
        ap = g["axis_point"]
        lo, hi = float(g["span_lo"]), float(g["span_hi"])
        mid_s = 0.5 * (lo + hi)
        cur_s = ap[0] * ax_vec[0] + ap[1] * ax_vec[1] + ap[2] * ax_vec[2]
        shift = mid_s - cur_s
        ctr = [round(ap[k] + shift * ax_vec[k], 4) for k in range(3)]
        dia = round(float(g["diameter_mm"]), 4)
        rad = dia * 0.5
        depth = round(hi - lo, 4)

        item: dict[str, Any] = {
            "kind": g["kind"],
            "axis": ax,
            "axis_vec": [round(v, 6) for v in ax_vec],
            "center_mm": ctr,
            "diameter_mm": dia,
            "span_mm": [round(lo, 4), round(hi, 4)],
            "depth_mm": depth,
            "face_count": g["face_count"],
            "sweep_deg": round(sweep_deg, 3),
            "_edges": g["edges"],
        }

        if ax in _AXIS_VECS:
            ax_i = _AXIS_NAMES.index(ax)
            u_i, v_i = _PERP_AXES[ax]
            o_lo, o_hi = outer_bounds[ax_i], outer_bounds[ax_i + 3]
            touches_lo = abs(lo - o_lo) <= 0.02
            touches_hi = abs(hi - o_hi) <= 0.02
            item["center_2d_mm"] = [ctr[u_i], ctr[v_i]]
            if g["kind"] == "hole":
                # R10.3 Orientation- & step-invariant end-closure test via center + annular-rim 3D solid probe!
                # Center-only probing misses counterbore steps coaxial with through holes (center hits air!).
                # Probing both axis center AND 4 annular-rim points at radius (r - eps) detects exact entry_side
                # ("max" / "min" / "through" / "interior") for simple blind holes AND counterbore outer steps!
                if callable(point_inside_fn):
                    p_lo_c = [ap[k] + ((lo - 0.05) - cur_s) * ax_vec[k] for k in range(3)]
                    p_hi_c = [ap[k] + ((hi + 0.05) - cur_s) * ax_vec[k] for k in range(3)]
                    center_closed_lo = bool(point_inside_fn(p_lo_c))
                    center_closed_hi = bool(point_inside_fn(p_hi_c))

                    r_rim = max(0.05, rad - min(0.18, rad * 0.15))
                    rim_dirs = ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0))
                    rim_lo_hits = 0
                    rim_hi_hits = 0
                    for du_r, dv_r in rim_dirs:
                        q_lo = list(p_lo_c)
                        q_lo[u_i] += du_r * r_rim
                        q_lo[v_i] += dv_r * r_rim
                        if point_inside_fn(q_lo):
                            rim_lo_hits += 1
                        q_hi = list(p_hi_c)
                        q_hi[u_i] += du_r * r_rim
                        q_hi[v_i] += dv_r * r_rim
                        if point_inside_fn(q_hi):
                            rim_hi_hits += 1
                    rim_closed_lo = rim_lo_hits >= 3
                    rim_closed_hi = rim_hi_hits >= 3
                    closed_lo = center_closed_lo or rim_closed_lo
                    closed_hi = center_closed_hi or rim_closed_hi
                    item["is_counterbore_step"] = bool(
                        (not center_closed_lo and rim_closed_lo and not closed_hi)
                        or (not center_closed_hi and rim_closed_hi and not closed_lo)
                    )
                else:
                    closed_lo = not touches_lo
                    closed_hi = not touches_hi
                    item["is_counterbore_step"] = False

                is_through = (not closed_lo) and (not closed_hi)
                item["is_through"] = is_through
                if is_through:
                    item["entry_side"] = "through"
                    item["floor_thickness_mm"] = 0.0
                elif closed_lo and not closed_hi:
                    item["entry_side"] = "max"
                    item["floor_thickness_mm"] = round(max(0.0, lo - o_lo), 4)
                elif closed_hi and not closed_lo:
                    item["entry_side"] = "min"
                    item["floor_thickness_mm"] = round(max(0.0, o_hi - hi), 4)
                else:
                    item["entry_side"] = "interior"
                    item["floor_thickness_mm"] = round(min(max(0.0, lo - o_lo), max(0.0, o_hi - hi)), 4)

                # Radial wall thickness from hole cylinder to outer bounding planes AND enclosing cylindrical bosses
                w_u_lo = (ctr[u_i] - rad) - outer_bounds[u_i]
                w_u_hi = outer_bounds[u_i + 3] - (ctr[u_i] + rad)
                w_v_lo = (ctr[v_i] - rad) - outer_bounds[v_i]
                w_v_hi = outer_bounds[v_i + 3] - (ctr[v_i] + rad)
                edge_wall = min(w_u_lo, w_u_hi, w_v_lo, w_v_hi)
                for bg in boss_groups:
                    if bg["axis"] != ax:
                        continue
                    if bg["span_hi"] < lo + 0.02 or bg["span_lo"] > hi - 0.02:
                        continue
                    bp = bg["axis_point"]
                    b_r = float(bg["diameter_mm"]) * 0.5
                    dist_c = math.hypot(ctr[u_i] - bp[u_i], ctr[v_i] - bp[v_i])
                    if dist_c + rad <= b_r + 0.5:
                        edge_wall = min(edge_wall, b_r - (dist_c + rad))
                item["min_edge_wall_mm"] = round(edge_wall, 4)
            else:
                item["is_through"] = bool(touches_lo and touches_hi)
        out.append(item)

    out.sort(key=lambda c: (c["kind"], c["axis"], -c["diameter_mm"], c["center_mm"]))
    return out


def measure_step_geometry(step_path: str | Path) -> dict[str, Any]:
    """Independently inspect a `.STEP` file in OpenCASCADE without reading any feature tree."""
    import gmsh  # type: ignore
    import numpy as np  # type: ignore

    sp = Path(step_path).resolve()
    if not sp.is_file():
        raise FileNotFoundError(f"STEP 文件不存在：{sp}")

    with occ_builder._OCC_BUILD_LOCK:
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add("occ_acceptance_measure")
            occ = gmsh.model.occ
            occ.importShapes(str(sp))
            occ.synchronize()

            bodies = gmsh.model.getEntities(3)
            body_count = len(bodies)
            if body_count == 0:
                return {
                    "ok": False,
                    "step_path": str(sp),
                    "body_count": 0,
                    "error": "STEP 文件不包含任何 3D 实体。",
                }

            vol_mm3 = sum(abs(float(occ.getMass(3, tag))) for _, tag in bodies)
            # Compute tight B-rep bounds from the union of boundary 2D face bboxes rather than
            # 3D solid `getBoundingBox(3, tag)`, because OCCT's `BRepBndLib::Add(TopoDS_Solid)`
            # pads solid bounds by max sewing/fillet vertex tolerance (e.g. +/-0.0366 mm after torus fillets).
            face_entities = gmsh.model.getBoundary(bodies, combined=False, oriented=False, recursive=False)
            face_tags = sorted({abs(t) for d, t in face_entities if d == 2})
            if face_tags:
                bbs = [gmsh.model.getBoundingBox(2, ftag) for ftag in face_tags]
            else:
                bbs = [gmsh.model.getBoundingBox(3, tag) for _, tag in bodies]
            bounds = [
                round(min(b[0] for b in bbs), 4),
                round(min(b[1] for b in bbs), 4),
                round(min(b[2] for b in bbs), 4),
                round(max(b[3] for b in bbs), 4),
                round(max(b[4] for b in bbs), 4),
                round(max(b[5] for b in bbs), 4),
            ]
            dims = [round(bounds[k + 3] - bounds[k], 4) for k in range(3)]

            raw_cyls: list[dict[str, Any]] = []
            planar_faces: list[dict[str, Any]] = []
            raw_fillets: list[dict[str, Any]] = []
            raw_chamfers: list[dict[str, Any]] = []

            def _point_inside_any(xyz: list[float]) -> bool:
                for _, btag in bodies:
                    try:
                        if gmsh.model.isInside(3, btag, xyz):
                            return True
                    except Exception:
                        continue
                return False

            for _, signed_face in gmsh.model.getBoundary(bodies, combined=False, oriented=True):
                ftag = abs(int(signed_face))
                fsgn = 1.0 if signed_face > 0 else -1.0
                ftype = gmsh.model.getType(2, ftag)
                fbb = gmsh.model.getBoundingBox(2, ftag)

                if ftype == "Cylinder":
                    try:
                        lo_uv, hi_uv = gmsh.model.getParametrizationBounds(2, ftag)
                        uv = (np.asarray(lo_uv) + np.asarray(hi_uv)) * 0.5
                        pt = np.asarray(gmsh.model.getValue(2, ftag, uv))
                        rad_vec = np.asarray(gmsh.model.getSecondDerivative(2, ftag, uv)[:3])
                        du, dv = np.asarray(gmsh.model.getDerivative(2, ftag, uv)).reshape(2, 3)
                        dv_norm = float(np.linalg.norm(dv))
                        r_len = float(np.linalg.norm(rad_vec))
                        if dv_norm <= 1e-10 or r_len <= 1e-10 or not np.all(np.isfinite([pt, rad_vec, du, dv])):
                            continue
                        r_unit = rad_vec / r_len
                        # Orientation-invariant 3D point-in-solid probe (immune to STEP face-sense flips!)
                        eps = min(0.05, max(0.005, r_len * 0.1))
                        in_towards = _point_inside_any((pt + r_unit * eps).tolist())
                        in_away = _point_inside_any((pt - r_unit * eps).tolist())
                        if in_towards != in_away:
                            is_internal = bool(in_away and not in_towards)
                        else:
                            raw_nrm = np.asarray(gmsh.model.getNormal(ftag, uv))
                            is_internal = float((raw_nrm * fsgn) @ r_unit) > 0.0
                        ax_name, ax_vec = _classify_axis(tuple(dv / dv_norm))
                        axis_pt = tuple(float(v) for v in (pt + rad_vec))

                        # Measure exact axial span along axis_vec from face bounding box / boundary vertices
                        if ax_name in _AXIS_VECS:
                            ai = _AXIS_NAMES.index(ax_name)
                            s_lo, s_hi = float(fbb[ai]), float(fbb[ai + 3])
                        else:
                            b_pts = gmsh.model.getBoundary([(2, ftag)], combined=False, oriented=False, recursive=True)
                            projs = []
                            for bd, bt in b_pts:
                                if bd == 0:
                                    vx, vy, vz = gmsh.model.getValue(0, abs(bt), [])
                                    projs.append(vx * ax_vec[0] + vy * ax_vec[1] + vz * ax_vec[2])
                            if projs:
                                s_lo, s_hi = min(projs), max(projs)
                            else:
                                s_lo, s_hi = 0.0, 0.0

                        raw_cyls.append({
                            "kind": "hole" if is_internal else "boss",
                            "axis": ax_name,
                            "axis_vec": ax_vec,
                            "axis_point": axis_pt,
                            "diameter_mm": 2.0 * r_len,
                            "span_lo": s_lo,
                            "span_hi": s_hi,
                            "u_range": (float(lo_uv[0]), float(hi_uv[0])),
                            "edges": {abs(et) for ed, et in gmsh.model.getBoundary(
                                [(2, ftag)], oriented=False) if ed == 1},
                        })
                        # Detect partial-sweep cylindrical fillets (typically 45°–135°, distinct from 360° holes/bosses & 180° slots)
                        sweep_deg = math.degrees(abs(float(hi_uv[0]) - float(lo_uv[0])))
                        if 35.0 <= sweep_deg <= 155.0 and 0.15 <= r_len <= 25.0:
                            raw_fillets.append({
                                "radius_mm": round(float(r_len), 4),
                                "kind": "concave" if is_internal else "convex",
                                "axis": ax_name,
                                "sweep_deg": round(sweep_deg, 1),
                                "surface_type": "Cylinder",
                                "_edges": raw_cyls[-1]["edges"],
                            })
                    except Exception:
                        continue

                elif ftype == "Plane":
                    try:
                        lo_uv, hi_uv = gmsh.model.getParametrizationBounds(2, ftag)
                        uv = (np.asarray(lo_uv) + np.asarray(hi_uv)) * 0.5
                        raw_nrm = np.asarray(gmsh.model.getNormal(ftag, uv))
                        n_len = float(np.linalg.norm(raw_nrm))
                        ax_name, ax_vec = _classify_axis(tuple(raw_nrm))
                        if ax_name not in _AXIS_VECS:
                            # Detect 45-deg planar chamfers (two normal components near +-0.7071, third near 0)
                            if n_len > 1e-10:
                                unit_n = [abs(float(c) / n_len) for c in raw_nrm]
                                order_n = sorted(range(3), key=lambda idx: unit_n[idx], reverse=True)
                                a0, a1, a2 = order_n[0], order_n[1], order_n[2]
                                if 0.60 <= unit_n[a0] <= 0.80 and 0.60 <= unit_n[a1] <= 0.80 and unit_n[a2] <= 0.15:
                                    sp0 = float(fbb[a0 + 3] - fbb[a0])
                                    sp1 = float(fbb[a1 + 3] - fbb[a1])
                                    c_leg = 0.5 * (sp0 + sp1)
                                    area_ch = abs(float(occ.getMass(2, ftag)))
                                    b_ed = gmsh.model.getBoundary([(2, ftag)], combined=False, oriented=False, recursive=False)
                                    elens = [abs(float(occ.getMass(1, abs(et)))) for ed, et in b_ed if ed == 1]
                                    max_el = max(elens) if elens else 0.0
                                    c_area = (area_ch / max_el) / math.sqrt(2.0) if max_el > 1e-4 else c_leg
                                    if (
                                        0.15 <= c_leg <= 20.0
                                        and is_planar_bevel(gmsh.model, ftag, b_ed, (a0, a1), max_el)
                                        and abs(sp0 - sp1) <= max(0.25, 0.18 * c_leg)
                                        and abs(c_leg - c_area) <= max(0.45, 0.30 * c_leg)
                                    ):
                                        raw_chamfers.append({
                                            "size_mm": round(c_leg, 4),
                                            "angle_deg": 45.0,
                                            "kind": "planar",
                                        })
                            continue
                        ai = _AXIS_NAMES.index(ax_name)
                        if abs(fbb[ai + 3] - fbb[ai]) > 0.02:
                            continue
                        level = round(0.5 * (fbb[ai] + fbb[ai + 3]), 4)
                        u_i, v_i = _PERP_AXES[ax_name]
                        # Orientation-invariant outward sign via multi-point 3D solid probe (immune to center holes!)
                        ax_arr = np.asarray(ax_vec)
                        lo_arr, hi_arr = np.asarray(lo_uv), np.asarray(hi_uv)
                        out_sign = None
                        probe_pt = None
                        for alpha, beta in (
                            (0.5, 0.5), (0.2, 0.2), (0.8, 0.2), (0.2, 0.8), (0.8, 0.8),
                            (0.5, 0.15), (0.15, 0.5), (0.5, 0.85), (0.85, 0.5),
                        ):
                            uv_s = np.asarray([
                                lo_arr[0] + (hi_arr[0] - lo_arr[0]) * alpha,
                                lo_arr[1] + (hi_arr[1] - lo_arr[1]) * beta,
                            ])
                            pt_p = np.asarray(gmsh.model.getValue(2, ftag, uv_s))
                            in_pos = _point_inside_any((pt_p + ax_arr * 0.02).tolist())
                            in_neg = _point_inside_any((pt_p - ax_arr * 0.02).tolist())
                            if in_pos != in_neg:
                                out_sign = 1 if (in_neg and not in_pos) else -1
                                probe_pt = pt_p
                                break
                        if out_sign is None:
                            out_sign = 1 if (raw_nrm[ai] * fsgn) >= 0 else -1
                            probe_pt = np.asarray(gmsh.model.getValue(2, ftag, uv))

                        # Ray-clearance check along outward normal to outer envelope:
                        # A genuine recessed pocket floor has clear air all the way out to the entry face,
                        # whereas a pocket's vertical side wall hits the opposite solid wall along its normal!
                        ray_clear_to_outer = True
                        target_end = bounds[ai + 3] if out_sign > 0 else bounds[ai]
                        ray_dist = abs(target_end - level)
                        if ray_dist > 0.05 and probe_pt is not None:
                            for frac in (0.15, 0.35, 0.55, 0.75, 0.92, 0.98):
                                test_pt = probe_pt.copy()
                                test_pt[ai] = level + out_sign * ray_dist * frac
                                if _point_inside_any(test_pt.tolist()):
                                    ray_clear_to_outer = False
                                    break

                        area = abs(float(occ.getMass(2, ftag)))
                        b_edges = gmsh.model.getBoundary([(2, ftag)], combined=False, oriented=False, recursive=False)
                        etypes = {gmsh.model.getType(1, abs(et)).lower() for ed, et in b_edges if ed == 1}
                        # Detect exposed protruding rib/boss side faces: an outer-perimeter straight edge
                        # whose planar neighbor drops strictly behind this face (-out_sign) proves the face
                        # is not an enclosed recessed pocket floor bounded by rising walls.
                        has_exposed_outer_drop = False
                        for ed, et in b_edges:
                            if ed != 1:
                                continue
                            etag = abs(et)
                            if gmsh.model.getType(1, etag) != "Line":
                                continue
                            ebb = gmsh.model.getBoundingBox(1, etag)
                            touches_outer_2d = (
                                abs(ebb[u_i] - fbb[u_i]) <= 0.02
                                or abs(ebb[u_i + 3] - fbb[u_i + 3]) <= 0.02
                                or abs(ebb[v_i] - fbb[v_i]) <= 0.02
                                or abs(ebb[v_i + 3] - fbb[v_i + 3]) <= 0.02
                            )
                            if not touches_outer_2d:
                                continue
                            for nf in gmsh.model.getAdjacencies(1, etag)[0]:
                                if nf == ftag or gmsh.model.getType(2, nf) != "Plane":
                                    continue
                                nbb = gmsh.model.getBoundingBox(2, nf)
                                if out_sign > 0:
                                    if (level - nbb[ai]) >= 0.05:
                                        has_exposed_outer_drop = True
                                        break
                                else:
                                    if (nbb[ai + 3] - level) >= 0.05:
                                        has_exposed_outer_drop = True
                                        break
                            if has_exposed_outer_drop:
                                break
                        planar_faces.append({
                            "axis": ax_name,
                            "outward_sign": out_sign,
                            "ray_clear_to_outer": ray_clear_to_outer,
                            "has_exposed_outer_drop": has_exposed_outer_drop,
                            "level_mm": level,
                            "bounds_2d": [round(fbb[u_i], 4), round(fbb[v_i], 4), round(fbb[u_i + 3], 4), round(fbb[v_i + 3], 4)],
                            "size_2d_mm": [round(fbb[u_i + 3] - fbb[u_i], 4), round(fbb[v_i + 3] - fbb[v_i], 4)],
                            "area_mm2": round(area, 4),
                            "edge_types": sorted(etypes),
                            "_edges": {abs(et) for ed, et in b_edges if ed == 1},
                        })
                    except Exception:
                        continue

                elif ftype == "Cone":
                    try:
                        lo_uv, hi_uv = gmsh.model.getParametrizationBounds(2, ftag)
                        uv = (np.asarray(lo_uv) + np.asarray(hi_uv)) * 0.5
                        raw_nrm = np.asarray(gmsh.model.getNormal(ftag, uv))
                        n_len = float(np.linalg.norm(raw_nrm))
                        if n_len > 1e-10:
                            un = [abs(float(c) / n_len) for c in raw_nrm]
                            # 45-deg circular rim chamfer cone: axial normal component ~0.7071
                            for ai_c in range(3):
                                if 0.62 <= un[ai_c] <= 0.79:
                                    c_h = float(fbb[ai_c + 3] - fbb[ai_c])
                                    part_span = float(dims[ai_c])
                                    if 0.15 <= c_h <= 15.0 and c_h < part_span * 0.45:
                                        raw_chamfers.append({
                                            "size_mm": round(c_h, 4),
                                            "angle_deg": 45.0,
                                            "kind": "conical_rim",
                                        })
                                    break
                    except Exception:
                        continue

                elif ftype == "Torus":
                    try:
                        lo_uv, hi_uv = gmsh.model.getParametrizationBounds(2, ftag)
                        # Minor radius estimated from bounding height along torus symmetry axis
                        spans_t = sorted(float(fbb[k + 3] - fbb[k]) for k in range(3))
                        r_minor = spans_t[0]
                        if 0.15 <= r_minor <= 25.0 and abs(float(hi_uv[1]) - float(lo_uv[1])) <= math.pi * 0.9:
                            raw_fillets.append({
                                "radius_mm": round(r_minor, 4),
                                "kind": "toroidal_blend",
                                "axis": "multi",
                                "sweep_deg": round(math.degrees(abs(float(hi_uv[1]) - float(lo_uv[1]))), 1),
                                "surface_type": "Torus",
                            })
                    except Exception:
                        continue
            # Merge cylinders INSIDE gmsh session so 3D point-in-solid probe can inspect end closures!
            cylinders = _merge_cylinders(raw_cyls, bounds, point_inside_fn=_point_inside_any)
            # Identify genuine 180-deg split-housing half-bore saddles on outer flat split planes,
            # recomputing their wall thickness strictly across the 3 closed directions + enclosing bosses.
            allowed_split_edges: set[int] = set()
            boss_list = [c for c in cylinders if c["kind"] == "boss" and c["axis"] in _AXIS_VECS]
            for h in cylinders:
                if h["kind"] != "hole":
                    continue
                sinfo = split_half_bore_info(gmsh.model, h, planar_faces, bounds)
                if sinfo is None:
                    continue
                open_side, seam_edges = sinfo
                h["split_half_bore"] = True
                allowed_split_edges.update(seam_edges)
                ax_h = h["axis"]
                u_i, v_i = _PERP_AXES[ax_h]
                ctr = h["center_mm"]
                rad = float(h["diameter_mm"]) * 0.5
                lo_h, hi_h = float(h["span_mm"][0]), float(h["span_mm"][1])
                side_walls = {
                    u_i: (ctr[u_i] - rad) - bounds[u_i],
                    u_i + 3: bounds[u_i + 3] - (ctr[u_i] + rad),
                    v_i: (ctr[v_i] - rad) - bounds[v_i],
                    v_i + 3: bounds[v_i + 3] - (ctr[v_i] + rad),
                }
                side_walls.pop(open_side, None)
                edge_wall = min(side_walls.values())
                for bg in boss_list:
                    if bg["axis"] != ax_h:
                        continue
                    if float(bg["span_mm"][1]) < lo_h + 0.02 or float(bg["span_mm"][0]) > hi_h - 0.02:
                        continue
                    bp = bg["center_mm"]
                    b_r = float(bg["diameter_mm"]) * 0.5
                    dist_c = math.hypot(ctr[u_i] - bp[u_i], ctr[v_i] - bp[v_i])
                    if dist_c + rad <= b_r + 0.5:
                        edge_wall = min(edge_wall, b_r - (dist_c + rad))
                h["min_edge_wall_mm"] = round(edge_wall, 4)
            breakout = exterior_breakouts(
                gmsh.model, raw_cyls, planar_faces, bounds, allowed_split_edges=allowed_split_edges
            )
        finally:
            gmsh.finalize()

    # Split arcs on a bore, a seat or a recess wall are already represented
    # by the parent surface. Do not count the seams as separate roundovers.
    feature_edges = set().union(*(c["_edges"] for c in cylinders
                                  if c["kind"] == "hole" or c["sweep_deg"] >= 175))
    raw_fillets = [f for f in raw_fillets if not f.get("_edges", set()) & feature_edges]
    # Cluster measured fillets & chamfers within +/-0.08 mm
    fillets_out: list[dict[str, Any]] = []
    for rf in sorted(raw_fillets, key=lambda x: x["radius_mm"]):
        hit_f = next((g for g in fillets_out if abs(g["radius_mm"] - rf["radius_mm"]) <= 0.08), None)
        if hit_f is None:
            fillets_out.append({
                "radius_mm": round(rf["radius_mm"], 3),
                "count": 1,
                "kinds": [rf["kind"]],
                "axes": [rf["axis"]],
            })
        else:
            n0 = hit_f["count"]
            hit_f["radius_mm"] = round((hit_f["radius_mm"] * n0 + rf["radius_mm"]) / (n0 + 1), 3)
            hit_f["count"] = n0 + 1
            if rf["kind"] not in hit_f["kinds"]:
                hit_f["kinds"].append(rf["kind"])
            if rf["axis"] not in hit_f["axes"]:
                hit_f["axes"].append(rf["axis"])

    chamfers_out: list[dict[str, Any]] = []
    for rc in sorted(raw_chamfers, key=lambda x: x["size_mm"]):
        hit_c = next((g for g in chamfers_out if abs(g["size_mm"] - rc["size_mm"]) <= 0.08), None)
        if hit_c is None:
            chamfers_out.append({
                "size_mm": round(rc["size_mm"], 3),
                "angle_deg": 45.0,
                "count": 1,
                "kinds": [rc["kind"]],
            })
        else:
            n0 = hit_c["count"]
            hit_c["size_mm"] = round((hit_c["size_mm"] * n0 + rc["size_mm"]) / (n0 + 1), 3)
            hit_c["count"] = n0 + 1
            if rc["kind"] not in hit_c["kinds"]:
                hit_c["kinds"].append(rc["kind"])

    holes = [c for c in cylinders if c["kind"] == "hole"]
    bosses = [c for c in cylinders if c["kind"] == "boss"]

    # Identify recessed planar pockets (interior planes facing outward toward an outer face, excluding hole bottoms & external step shoulders)
    pockets: list[dict[str, Any]] = []
    for pf in planar_faces:
        ax = pf["axis"]
        ai = _AXIS_NAMES.index(ax)
        u_i, v_i = _PERP_AXES[ax]
        lvl = pf["level_mm"]
        o_lo, o_hi = bounds[ai], bounds[ai + 3]
        if lvl <= o_lo + 0.02 or lvl >= o_hi - 0.02:
            continue
        # Skip vertical side walls of pockets (their outward ray re-enters the opposite solid wall)
        if not pf.get("ray_clear_to_outer", True):
            continue
        # A cap or annular shoulder shares a rim with the cylinder ending
        # at this level. A through opening in a pocket floor is a different case.
        touching = [c for c in cylinders if c["_edges"] & pf["_edges"]]
        adjacent = [c for c in touching if c["axis"] == ax]
        if any(c["kind"] == "boss" and c["axis"] != ax for c in touching):
            continue
        ends = [c for c in adjacent if min(abs(t - lvl) for t in c["span_mm"]) <= 0.01]
        if any(c["kind"] == "hole" and c["sweep_deg"] >= 359.9
               and c["span_mm"][0 if pf["outward_sign"] > 0 else 1] == lvl
               for c in ends):
            continue
        # External shoulders, open rib faces and ear blends have an exposed
        # convex boundary. Keep enclosed floors bounded by an internal arc.
        if any(c["kind"] == "boss" for c in adjacent) and not any(
            c["kind"] == "hole" and c["sweep_deg"] < 359.9
            and abs(c["span_mm"][0 if pf["outward_sign"] > 0 else 1] - lvl) <= 0.01
            for c in ends
        ):
            continue
        b2 = pf["bounds_2d"]
        w_u_lo = b2[0] - bounds[u_i]
        w_u_hi = bounds[u_i + 3] - b2[2]
        w_v_lo = b2[1] - bounds[v_i]
        w_v_hi = bounds[v_i + 3] - b2[3]
        # Skip external flange / stepped-boss shoulder faces that touch the outer envelope on all sides
        if max(w_u_lo, w_u_hi, w_v_lo, w_v_hi) <= 0.02:
            continue
        if pf["edge_types"] == ["circle"] and min(w_u_lo, w_u_hi, w_v_lo, w_v_hi) <= 0.02:
            continue
        min_side_wall = round(min(w_u_lo, w_u_hi, w_v_lo, w_v_hi), 4)
        depth_max = round(o_hi - lvl, 4)
        depth_min = round(lvl - o_lo, 4)
        # Outward normal +1 faces +axis (pocket cut from max side => floor thickness = lvl - o_lo)
        # Outward normal -1 faces -axis (pocket cut from min side => floor thickness = o_hi - lvl)
        from_max = pf["outward_sign"] > 0
        # Use the local entry plane, not the global envelope, for a nested recess.
        opening = 0 if from_max else 1
        walls = [c for c in ends if c["kind"] == "hole" and abs(c["span_mm"][opening] - lvl) <= 0.01]
        for wall in walls:
            rim = wall["span_mm"][1 - opening]
            if any(f["axis"] == ax and abs(f["level_mm"] - rim) < 0.01
                   and f["_edges"] & wall["_edges"] for f in planar_faces):
                if from_max:
                    depth_max = round(rim - lvl, 4)
                else:
                    depth_min = round(lvl - rim, 4)
        # An exposed protruding rib or exterior boss side face drops strictly behind this plane
        # along its outer perimeter (not surrounded by rising pocket walls). Never report it as a blind pocket.
        if min_side_wall > 0.05 and pf.get("has_exposed_outer_drop"):
            continue
        # An open shelf with a bore running into its outer rim is an exterior
        # face, not a second blind cut. Keep planar ledges for bracket drawings.
        if min_side_wall <= 0.02 and any(c["kind"] == "hole" and c["sweep_deg"] < 359.9
                                        for c in adjacent) and not walls:
            continue
        pockets.append({
            "axis": ax,
            "entry_side": "max" if from_max else "min",
            "level_mm": lvl,
            "bounds_2d_mm": b2,
            "size_2d_mm": pf["size_2d_mm"],
            "area_mm2": pf["area_mm2"],
            "depth_mm": depth_max if from_max else depth_min,
            "floor_thickness_mm": depth_min if from_max else depth_max,
            "min_side_wall_mm": min_side_wall,
            "edge_types": pf["edge_types"],
            "wall_arcs": [{"diameter_mm": c["diameter_mm"], "center_2d_mm": c["center_2d_mm"]}
                          for c in walls],
            "inner_arcs": [{"diameter_mm": c["diameter_mm"], "center_2d_mm": c["center_2d_mm"]}
                           for c in adjacent if c["kind"] == "boss"],
        })

    # Dominant cylindrical axis (from convex bosses first, then holes)
    dominant_axis = None
    if bosses:
        ax_scores: dict[str, float] = {}
        for b in bosses:
            if b["axis"] in _AXIS_VECS:
                ax_scores[b["axis"]] = ax_scores.get(b["axis"], 0.0) + b["diameter_mm"] * b["depth_mm"]
        if ax_scores:
            dominant_axis = max(ax_scores.items(), key=lambda kv: kv[1])[0]
    elif holes:
        ax_scores = {}
        for h in holes:
            if h["axis"] in _AXIS_VECS:
                ax_scores[h["axis"]] = ax_scores.get(h["axis"], 0.0) + 1.0
        if ax_scores:
            dominant_axis = max(ax_scores.items(), key=lambda kv: kv[1])[0]

    # Compute wall thickness summary: hole-to-edge, hole-to-hole, blind floor, pocket side wall
    hole_edge_walls = [0.0] if breakout else []
    for h in holes:
        if "min_edge_wall_mm" not in h:
            continue
        if flush_spotface(h, holes, bosses, planar_faces):
            h["flush_spotface"] = True
        else:
            hole_edge_walls.append(h["min_edge_wall_mm"])
    blind_floors = [h["floor_thickness_mm"] for h in holes if not h.get("is_through") and "floor_thickness_mm" in h]
    blind_floors.extend(p["floor_thickness_mm"] for p in pockets if p["min_side_wall_mm"] > 0.05)
    pocket_side_walls = [p["min_side_wall_mm"] for p in pockets if p["min_side_wall_mm"] > 0.05]

    min_hole_to_hole: float | None = None
    channel_junctions = []
    for i in range(len(holes)):
        for j in range(i + 1, len(holes)):
            ha, hb = holes[i], holes[j]
            if ha["axis"] != hb["axis"] or ha["axis"] not in _AXIS_VECS:
                continue
            # Touching end planes have no shared material layer.
            overlap = min(ha["span_mm"][1], hb["span_mm"][1]) - max(ha["span_mm"][0], hb["span_mm"][0])
            if overlap <= 0.0001:
                continue
            dist_c = math.hypot(
                ha["center_2d_mm"][0] - hb["center_2d_mm"][0],
                ha["center_2d_mm"][1] - hb["center_2d_mm"][1],
            )
            if dist_c <= 0.05:
                continue  # coaxial counterbore step, not adjacent holes
            lig = dist_c - 0.5 * (ha["diameter_mm"] + hb["diameter_mm"])
            if lig < 0 and opens_into_recess(ha, hb, planar_faces):
                channel_junctions.append({"axis": ha["axis"], "centers_mm": [ha["center_2d_mm"], hb["center_2d_mm"]]})
                continue
            if min_hole_to_hole is None or lig < min_hole_to_hole:
                min_hole_to_hole = round(lig, 4)

    for boss in bosses:
        if boss["axis"] not in _AXIS_VECS:
            continue
        axis = boss["axis"]
        ai = _AXIS_NAMES.index(axis)
        span = boss["span_mm"]
        # An ear is a partial cylinder carried by a drilled end face.
        # Exclude arcs in the interior of a recess and tangent spotface rims.
        boss["is_ear"] = any(
            h["axis"] == axis and math.dist(h["center_2d_mm"], boss["center_2d_mm"]) <= 0.01
            and h["diameter_mm"] < boss["diameter_mm"] - 0.01
            and any(abs(span[k] - h["span_mm"][k]) < 0.01
                    and abs(span[k] - bounds[ai + 3*k]) < 0.01 for k in (0, 1))
            for h in holes
        ) and not any(h.get("flush_spotface") and h["axis"] == axis
                      and math.dist(h["center_2d_mm"], boss["center_2d_mm"]) <= 0.01
                      and abs(h["diameter_mm"] - boss["diameter_mm"]) < 0.01 for h in holes)
        boss["is_recess_wall"] = any(
            p["axis"] == axis and abs(p["level_mm"] - span[0 if p["entry_side"] == "max" else 1]) < 0.01
            and any(math.dist(a["center_2d_mm"], boss["center_2d_mm"]) < 0.01
                    and abs(a["diameter_mm"] - boss["diameter_mm"]) < 0.01 for a in p["inner_arcs"])
            for p in pockets
        )
    for c in cylinders:
        del c["_edges"]
    return {
        "ok": True,
        "step_path": str(sp),
        "body_count": body_count,
        "volume_mm3": round(vol_mm3, 4),
        "bounds_mm": bounds,
        "dims_mm": dims,
        "dominant_axis": dominant_axis,
        "bosses": bosses,
        "holes": holes,
        "pockets": pockets,
        "fillets": fillets_out,
        "chamfers": chamfers_out,
        "channel_junctions": channel_junctions,
        "exterior_breakouts": breakout,
        "wall_summary": {
            "min_hole_to_edge_mm": min(hole_edge_walls) if hole_edge_walls else None,
            "min_hole_to_hole_mm": min_hole_to_hole,
            "min_blind_floor_mm": min(blind_floors) if blind_floors else None,
            "min_pocket_side_wall_mm": min(pocket_side_walls) if pocket_side_walls else None,
        },
    }
