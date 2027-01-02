# -*- coding: utf-8 -*-
"""Zero-COM External STEP Automatic Feature Recognition (AFR) & Multi-Body Splitter (v1.8.0).

Analyzes any external ISO 10303 `.STEP`/`.STP` file directly in OpenCASCADE (Gmsh OCC)
without SolidWorks COM:
  - Analytical B-rep surface interrogation (planes, cylinders, cones, spheres, tori, B-splines).
  - Coaxial feature pairing: counterbores, countersinks, through vs blind holes, stepped shafts.
  - Geometric pattern clustering: Bolt-Hole Circles (PCD ØD, count N, angular spacing) & linear arrays.
  - Multi-body assembly analysis: per-body metrology, pairwise contact/clearance matrix,
    and optional `split_bodies=True` export of each solid into standalone `.STEP` files.
"""

from __future__ import annotations

from datetime import datetime, timezone
import gc
from hashlib import sha256
import math
from pathlib import Path
from typing import Any

import numpy as np


def _canon_axis(v: list[float] | np.ndarray) -> np.ndarray:
    a = np.asarray(v, dtype=np.float64)
    n = float(np.linalg.norm(a))
    if n < 1e-12:
        return np.array([0.0, 0.0, 1.0], dtype=np.float64)
    a = a / n
    dom = int(np.argmax(np.abs(a)))
    if a[dom] < 0.0:
        a = -a
    return a


def _axis_perp_dist(p1: np.ndarray, p2: np.ndarray, ax: np.ndarray) -> float:
    d = p2 - p1
    perp = d - float(np.dot(d, ax)) * ax
    return float(np.linalg.norm(perp))


def _orthonormal_basis(ax: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    ref = np.array([1.0, 0.0, 0.0]) if abs(ax[0]) < 0.8 else np.array([0.0, 1.0, 0.0])
    u = np.cross(ax, ref)
    u = u / max(float(np.linalg.norm(u)), 1e-12)
    v = np.cross(ax, u)
    v = v / max(float(np.linalg.norm(v)), 1e-12)
    return u, v


def _fit_circle_2d(pts: np.ndarray) -> tuple[float, float, float, float] | None:
    """Least-squares circle fit (cx, cy, R, max_radial_err) for N >= 3 2D points."""
    if len(pts) < 3:
        return None
    x, y = pts[:, 0], pts[:, 1]
    A = np.column_stack([2.0 * x, 2.0 * y, np.ones(len(pts), dtype=np.float64)])
    b = x * x + y * y
    try:
        sol, _, rank, _ = np.linalg.lstsq(A, b, rcond=None)
        if rank < 3:
            return None
        cx, cy, c0 = float(sol[0]), float(sol[1]), float(sol[2])
        r2 = c0 + cx * cx + cy * cy
        if r2 <= 1e-6:
            return None
        r = math.sqrt(r2)
        errs = np.abs(np.hypot(x - cx, y - cy) - r)
        return cx, cy, r, float(np.max(errs))
    except Exception:
        return None


def _extract_body_surfaces(gmsh_mod: Any, vtag: int, body_bb: tuple[float, ...]) -> dict[str, Any]:
    """Interrogate every B-rep face attached to 3D volume `vtag` analytically."""
    occ = gmsh_mod.model.occ
    bdy = gmsh_mod.model.getBoundary([(3, vtag)], combined=False, oriented=False, recursive=False)
    ftags = list(dict.fromkeys(abs(int(t)) for d, t in bdy if d == 2))

    cylinders: list[dict[str, Any]] = []
    cones: list[dict[str, Any]] = []
    surface_counts = {"plane": 0, "cylinder": 0, "cone": 0, "torus": 0, "sphere": 0, "bspline": 0, "other": 0}
    fillet_radii_raw: list[float] = []

    for ftag in ftags:
        try:
            raw_t = str(gmsh_mod.model.getType(2, ftag) or "").lower()
        except Exception:
            raw_t = ""
        try:
            area = abs(float(occ.getMass(2, ftag)))
        except Exception:
            area = 0.0

        if "plane" in raw_t:
            surface_counts["plane"] += 1
            continue
        elif "torus" in raw_t:
            surface_counts["torus"] += 1
            continue
        elif "sphere" in raw_t:
            surface_counts["sphere"] += 1
            continue
        elif "bspline" in raw_t or "bezier" in raw_t or "nurbs" in raw_t:
            surface_counts["bspline"] += 1
            continue
        elif "cylinder" in raw_t:
            surface_counts["cylinder"] += 1
            try:
                lo_uv, hi_uv = gmsh_mod.model.getParametrizationBounds(2, ftag)
                uv_mid = [0.5 * (float(lo_uv[0]) + float(hi_uv[0])), 0.5 * (float(lo_uv[1]) + float(hi_uv[1]))]
                surf_pt = np.asarray(gmsh_mod.model.getValue(2, ftag, uv_mid), dtype=np.float64)
                sec = np.asarray(gmsh_mod.model.getSecondDerivative(2, ftag, uv_mid)[:3], dtype=np.float64)
                deriv = np.asarray(gmsh_mod.model.getDerivative(2, ftag, uv_mid), dtype=np.float64)
                dv = deriv[3:6]
                r_len = float(np.linalg.norm(sec))
                dv_len = float(np.linalg.norm(dv))
                if r_len <= 1e-5 or dv_len <= 1e-9:
                    continue
                ax_u = _canon_axis(dv)
                r_u = sec / r_len  # points from surface toward cylinder axis
                ax_pt = surf_pt + sec
                eps = min(0.05, max(0.004, r_len * 0.08))
                in_toward = bool(gmsh_mod.model.isInside(3, vtag, (surf_pt + r_u * eps).tolist()))
                in_away = bool(gmsh_mod.model.isInside(3, vtag, (surf_pt - r_u * eps).tolist()))
                is_hole = bool(in_away and not in_toward)

                # Axial extent from face boundary vertices + u-sweep angle estimate
                projs: list[float] = []
                for bd, bt in gmsh_mod.model.getBoundary([(2, ftag)], combined=False, oriented=False, recursive=True):
                    if bd == 0:
                        vx, vy, vz = gmsh_mod.model.getValue(0, abs(int(bt)), [])
                        projs.append(float(vx * ax_u[0] + vy * ax_u[1] + vz * ax_u[2]))
                s_lo = min(projs) if projs else float(np.dot(surf_pt, ax_u))
                s_hi = max(projs) if projs else s_lo
                ax_len = max(0.0, s_hi - s_lo)
                arc_deg = (area / max(r_len * ax_len, 1e-6)) * (180.0 / math.pi) if ax_len > 1e-4 else 0.0
                arc_deg = min(360.0, arc_deg)
                # Canonical center on axis at axial midpoint
                mid_s = 0.5 * (s_lo + s_hi)
                ctr = ax_pt + (mid_s - float(np.dot(ax_pt, ax_u))) * ax_u

                cylinders.append({
                    "ftag": ftag,
                    "radius_mm": r_len,
                    "diameter_mm": 2.0 * r_len,
                    "axis": ax_u,
                    "axis_pt": ax_pt,
                    "center": ctr,
                    "s_lo": s_lo,
                    "s_hi": s_hi,
                    "length_mm": ax_len,
                    "arc_deg": arc_deg,
                    "area_mm2": area,
                    "is_hole": is_hole,
                })
                if arc_deg < 140.0 and r_len <= 25.0:
                    fillet_radii_raw.append(round(r_len, 2))
            except Exception:
                continue
        elif "cone" in raw_t:
            surface_counts["cone"] += 1
            try:
                lo_uv, hi_uv = gmsh_mod.model.getParametrizationBounds(2, ftag)
                u_mid = 0.5 * (float(lo_uv[0]) + float(hi_uv[0]))
                v0 = float(lo_uv[1]) + 0.2 * (float(hi_uv[1]) - float(lo_uv[1]))
                v1 = float(lo_uv[1]) + 0.8 * (float(hi_uv[1]) - float(lo_uv[1]))
                p0 = np.asarray(gmsh_mod.model.getValue(2, ftag, [u_mid, v0]), dtype=np.float64)
                p1 = np.asarray(gmsh_mod.model.getValue(2, ftag, [u_mid, v1]), dtype=np.float64)
                s0 = np.asarray(gmsh_mod.model.getSecondDerivative(2, ftag, [u_mid, v0])[:3], dtype=np.float64)
                s1 = np.asarray(gmsh_mod.model.getSecondDerivative(2, ftag, [u_mid, v1])[:3], dtype=np.float64)
                r0, r1 = float(np.linalg.norm(s0)), float(np.linalg.norm(s1))
                c0, c1 = p0 + s0, p1 + s1
                ax_vec = c1 - c0
                ax_d = float(np.linalg.norm(ax_vec))
                if ax_d <= 1e-6 or (r0 <= 1e-5 and r1 <= 1e-5):
                    continue
                ax_u = _canon_axis(ax_vec)
                half_ang_deg = math.degrees(math.atan2(abs(r1 - r0), ax_d))
                r_mid_u = (s0 / r0) if r0 > 1e-5 else (s1 / max(r1, 1e-5))
                p_mid = p0 if r0 > 1e-5 else p1
                eps = min(0.05, max(0.004, max(r0, r1) * 0.08))
                in_toward = bool(gmsh_mod.model.isInside(3, vtag, (p_mid + r_mid_u * eps).tolist()))
                in_away = bool(gmsh_mod.model.isInside(3, vtag, (p_mid - r_mid_u * eps).tolist()))
                is_internal = bool(in_away and not in_toward)

                projs_c: list[float] = []
                radii_v: list[float] = []
                for bd, bt in gmsh_mod.model.getBoundary([(2, ftag)], combined=False, oriented=False, recursive=True):
                    if bd == 0:
                        vx, vy, vz = gmsh_mod.model.getValue(0, abs(int(bt)), [])
                        vp = np.array([vx, vy, vz], dtype=np.float64)
                        projs_c.append(float(np.dot(vp, ax_u)))
                        radii_v.append(_axis_perp_dist(c0, vp, ax_u))
                s_lo = min(projs_c) if projs_c else min(float(np.dot(c0, ax_u)), float(np.dot(c1, ax_u)))
                s_hi = max(projs_c) if projs_c else max(float(np.dot(c0, ax_u)), float(np.dot(c1, ax_u)))
                r_min = min(radii_v) if radii_v else min(r0, r1)
                r_max = max(radii_v) if radii_v else max(r0, r1)
                cones.append({
                    "ftag": ftag,
                    "axis": ax_u,
                    "axis_pt": c0,
                    "s_lo": s_lo,
                    "s_hi": s_hi,
                    "length_mm": max(0.0, s_hi - s_lo),
                    "r_min_mm": r_min,
                    "r_max_mm": r_max,
                    "half_angle_deg": half_ang_deg,
                    "included_angle_deg": 2.0 * half_ang_deg,
                    "is_internal": is_internal,
                })
            except Exception:
                continue
        else:
            surface_counts["other"] += 1

    # Merge split-seam half-cylinders that belong to the exact same coaxial bore/shaft surface!
    merged_cyls: list[dict[str, Any]] = []
    for c in cylinders:
        matched = False
        for m in merged_cyls:
            if (
                m["is_hole"] == c["is_hole"]
                and abs(m["radius_mm"] - c["radius_mm"]) < 0.05
                and abs(float(np.dot(m["axis"], c["axis"]))) > 0.998
                and _axis_perp_dist(m["axis_pt"], c["axis_pt"], m["axis"]) < 0.12
                and (min(m["s_hi"], c["s_hi"]) >= max(m["s_lo"], c["s_lo"]) - 0.15)
            ):
                m["s_lo"] = min(m["s_lo"], c["s_lo"])
                m["s_hi"] = max(m["s_hi"], c["s_hi"])
                m["length_mm"] = max(0.0, m["s_hi"] - m["s_lo"])
                m["arc_deg"] = min(360.0, m["arc_deg"] + c["arc_deg"])
                m["area_mm2"] += c["area_mm2"]
                mid_s = 0.5 * (m["s_lo"] + m["s_hi"])
                m["center"] = m["axis_pt"] + (mid_s - float(np.dot(m["axis_pt"], m["axis"]))) * m["axis"]
                matched = True
                break
        if not matched:
            merged_cyls.append(dict(c))

    # Group coaxial features (holes & stepped shafts)
    coaxial_groups: list[dict[str, Any]] = []
    for c in merged_cyls:
        if c["arc_deg"] < 150.0:
            continue  # partial corner fillet, not a full bore or journal
        placed = False
        for g in coaxial_groups:
            if (
                g["is_hole"] == c["is_hole"]
                and abs(float(np.dot(g["axis"], c["axis"]))) > 0.998
                and _axis_perp_dist(g["axis_pt"], c["axis_pt"], g["axis"]) < 0.15
            ):
                g["cyls"].append(c)
                placed = True
                break
        if not placed:
            coaxial_groups.append({"is_hole": c["is_hole"], "axis": c["axis"], "axis_pt": c["axis_pt"], "cyls": [c], "cones": []})

    # Attach coaxial internal cones (countersinks / hole chamfers) to matching hole groups
    for cn in cones:
        if not cn["is_internal"]:
            continue
        for g in coaxial_groups:
            if (
                g["is_hole"]
                and abs(float(np.dot(g["axis"], cn["axis"]))) > 0.995
                and _axis_perp_dist(g["axis_pt"], cn["axis_pt"], g["axis"]) < 0.20
            ):
                g["cones"].append(cn)
                break

    # Body bounding projection along any axis to classify through vs blind holes
    bb_corners = np.array([
        [body_bb[0 if (m & 1) == 0 else 3], body_bb[1 if (m & 2) == 0 else 4], body_bb[2 if (m & 4) == 0 else 5]]
        for m in range(8)
    ], dtype=np.float64)

    holes_out: list[dict[str, Any]] = []
    stepped_shafts_out: list[dict[str, Any]] = []
    external_bosses_out: list[dict[str, Any]] = []

    for g in coaxial_groups:
        ax = g["axis"]
        cyls = sorted(g["cyls"], key=lambda x: x["s_lo"])
        bb_proj = bb_corners @ ax
        bb_lo, bb_hi = float(np.min(bb_proj)), float(np.max(bb_proj))
        g_lo = min(c["s_lo"] for c in cyls)
        g_hi = max(c["s_hi"] for c in cyls)
        if g["cones"]:
            g_lo = min(g_lo, min(cn["s_lo"] for cn in g["cones"]))
            g_hi = max(g_hi, max(cn["s_hi"] for cn in g["cones"]))
        is_through = (abs(g_lo - bb_lo) < 0.35) and (abs(g_hi - bb_hi) < 0.35)
        mid_s = 0.5 * (g_lo + g_hi)
        ctr = g["axis_pt"] + (mid_s - float(np.dot(g["axis_pt"], ax))) * ax

        if g["is_hole"]:
            diams = sorted({round(c["diameter_mm"], 2) for c in cyls})
            if len(diams) >= 2:
                # Counterbore or stepped bore: smallest diameter is pilot/through bore, largest is counterbore
                small_c = min(cyls, key=lambda x: x["diameter_mm"])
                big_c = max(cyls, key=lambda x: x["diameter_mm"])
                holes_out.append({
                    "type": "counterbore_hole" if len(diams) == 2 else "stepped_bore",
                    "diameter_mm": round(small_c["diameter_mm"], 3),
                    "total_depth_mm": round(g_hi - g_lo, 3),
                    "counterbore_diameter_mm": round(big_c["diameter_mm"], 3),
                    "counterbore_depth_mm": round(big_c["length_mm"], 3),
                    "through": is_through,
                    "axis": [round(float(x), 4) for x in ax],
                    "center_mm": [round(float(x), 3) for x in ctr],
                    "steps_mm": [{"diameter_mm": round(c["diameter_mm"], 3), "length_mm": round(c["length_mm"], 3)} for c in cyls],
                    "_center_vec": ctr,
                    "_axis_vec": ax,
                })
            elif g["cones"]:
                # Countersink hole (cone diameter strictly larger than bore)
                c0 = cyls[0]
                cs_cones = [cn for cn in g["cones"] if 2.0 * cn["r_max_mm"] > c0["diameter_mm"] + 0.3]
                if cs_cones:
                    cn_big = max(cs_cones, key=lambda x: x["r_max_mm"])
                    holes_out.append({
                        "type": "countersink_hole",
                        "diameter_mm": round(c0["diameter_mm"], 3),
                        "total_depth_mm": round(g_hi - g_lo, 3),
                        "countersink_diameter_mm": round(2.0 * cn_big["r_max_mm"], 3),
                        "countersink_angle_deg": round(cn_big["included_angle_deg"], 1),
                        "through": is_through,
                        "axis": [round(float(x), 4) for x in ax],
                        "center_mm": [round(float(x), 3) for x in ctr],
                        "_center_vec": ctr,
                        "_axis_vec": ax,
                    })
                else:
                    holes_out.append({
                        "type": "through_hole" if is_through else "blind_hole",
                        "diameter_mm": round(c0["diameter_mm"], 3),
                        "total_depth_mm": round(g_hi - g_lo, 3),
                        "through": is_through,
                        "axis": [round(float(x), 4) for x in ax],
                        "center_mm": [round(float(x), 3) for x in ctr],
                        "_center_vec": ctr,
                        "_axis_vec": ax,
                    })
            else:
                c0 = cyls[0]
                holes_out.append({
                    "type": "through_hole" if is_through else "blind_hole",
                    "diameter_mm": round(c0["diameter_mm"], 3),
                    "total_depth_mm": round(c0["length_mm"], 3),
                    "through": is_through,
                    "axis": [round(float(x), 4) for x in ax],
                    "center_mm": [round(float(x), 3) for x in ctr],
                    "_center_vec": ctr,
                    "_axis_vec": ax,
                })
        else:
            # External coaxial cylinder(s): stepped shaft (>=2 distinct diameters) or single cylindrical boss
            distinct_d = sorted({round(c["diameter_mm"], 2) for c in cyls})
            if len(distinct_d) >= 2:
                stepped_shafts_out.append({
                    "axis": [round(float(x), 4) for x in ax],
                    "center_mm": [round(float(x), 3) for x in ctr],
                    "total_length_mm": round(g_hi - g_lo, 3),
                    "step_count": len(cyls),
                    "min_diameter_mm": round(min(c["diameter_mm"] for c in cyls), 3),
                    "max_diameter_mm": round(max(c["diameter_mm"] for c in cyls), 3),
                    "steps": [
                        {
                            "diameter_mm": round(c["diameter_mm"], 3),
                            "length_mm": round(c["length_mm"], 3),
                            "axial_range_mm": [round(c["s_lo"], 3), round(c["s_hi"], 3)],
                        }
                        for c in cyls
                    ],
                })
            else:
                c0 = cyls[0]
                external_bosses_out.append({
                    "diameter_mm": round(c0["diameter_mm"], 3),
                    "length_mm": round(c0["length_mm"], 3),
                    "axis": [round(float(x), 4) for x in ax],
                    "center_mm": [round(float(x), 3) for x in ctr],
                })

    # Detect Bolt-Hole Circles (PCD) & Linear Hole Arrays by clustering identical-axis, identical-diameter holes
    hole_patterns: list[dict[str, Any]] = []
    clusters: list[list[dict[str, Any]]] = []
    for h in holes_out:
        placed = False
        for cl in clusters:
            ref = cl[0]
            if (
                abs(ref["diameter_mm"] - h["diameter_mm"]) < 0.20
                and ref["type"] == h["type"]
                and abs(float(np.dot(ref["_axis_vec"], h["_axis_vec"]))) > 0.995
            ):
                cl.append(h)
                placed = True
                break
        if not placed:
            clusters.append([h])

    for cl in clusters:
        if len(cl) < 2:
            continue
        ax = cl[0]["_axis_vec"]
        u_vec, v_vec = _orthonormal_basis(ax)
        pts3 = np.array([h["_center_vec"] for h in cl], dtype=np.float64)
        p_orig = pts3[0]
        rel = pts3 - p_orig[None, :]
        pts2 = np.column_stack([rel @ u_vec, rel @ v_vec])

        # Try Bolt-Hole Circle (PCD) fit first when N >= 3
        is_pcd = False
        if len(cl) >= 3:
            fit = _fit_circle_2d(pts2)
            if fit is not None:
                cx2, cy2, r_pcd, max_err = fit
                if r_pcd > 2.0 and max_err <= max(0.20, 0.006 * r_pcd):
                    angs = np.sort(np.degrees(np.arctan2(pts2[:, 1] - cy2, pts2[:, 0] - cx2)) % 360.0)
                    diffs = np.diff(np.append(angs, angs[0] + 360.0))
                    exp_step = 360.0 / len(cl)
                    equal_spaced = bool(np.max(np.abs(diffs - exp_step)) < 2.0)
                    ctr3 = p_orig + cx2 * u_vec + cy2 * v_vec
                    hole_patterns.append({
                        "pattern_type": "bolt_circle_pcd",
                        "count": len(cl),
                        "hole_type": cl[0]["type"],
                        "hole_diameter_mm": cl[0]["diameter_mm"],
                        "pcd_mm": round(2.0 * r_pcd, 3),
                        "pcd_radius_mm": round(r_pcd, 3),
                        "center_mm": [round(float(x), 3) for x in ctr3],
                        "axis": cl[0]["axis"],
                        "angular_spacing_deg": round(exp_step, 2) if equal_spaced else [round(float(d), 2) for d in diffs],
                        "equal_spaced": equal_spaced,
                        "max_radial_err_mm": round(max_err, 4),
                    })
                    is_pcd = True

        # Otherwise check collinear linear hole array (N >= 2)
        if not is_pcd:
            pts_c = pts2 - np.mean(pts2, axis=0, keepdims=True)
            _, _, vt = np.linalg.svd(pts_c, full_matrices=False)
            dir2 = vt[0]
            perp_d = np.abs(pts_c[:, 0] * (-dir2[1]) + pts_c[:, 1] * dir2[0])
            if float(np.max(perp_d)) < 0.20:
                proj_1d = np.sort(pts_c @ dir2)
                steps = np.diff(proj_1d)
                if len(steps) >= 1 and float(np.min(steps)) > 0.5:
                    mean_pitch = float(np.mean(steps))
                    uniform = bool(np.max(np.abs(steps - mean_pitch)) < 0.25)
                    if uniform:
                        dir3 = dir2[0] * u_vec + dir2[1] * v_vec
                        hole_patterns.append({
                            "pattern_type": "linear_array",
                            "count": len(cl),
                            "hole_type": cl[0]["type"],
                            "hole_diameter_mm": cl[0]["diameter_mm"],
                            "pitch_mm": round(mean_pitch, 3),
                            "axis": cl[0]["axis"],
                            "direction": [round(float(x), 4) for x in dir3],
                        })

    # Clean private numpy vectors before returning JSON-safe result
    clean_holes = [{k: v for k, v in h.items() if not k.startswith("_")} for h in holes_out]
    fillet_radii = sorted(set(fillet_radii_raw))

    return {
        "face_count": len(ftags),
        "surface_counts": surface_counts,
        "holes": clean_holes,
        "hole_patterns": hole_patterns,
        "stepped_shafts": stepped_shafts_out,
        "external_cylindrical_bosses": external_bosses_out,
        "detected_fillet_radii_mm": fillet_radii[:16],
    }


def recognize_step_features(
    step_path: str | Path,
    *,
    split_bodies: bool = False,
    out_dir: str | Path | None = None,
    contact_tol_mm: float = 0.25,
) -> dict[str, Any]:
    """Run Automatic Feature Recognition (AFR) and optional multi-body STEP splitting."""
    import gmsh  # type: ignore

    sp = Path(step_path).resolve()
    if not sp.is_file():
        raise FileNotFoundError(f"STEP 文件不存在：{sp}")

    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("aimr_afr")
        occ = gmsh.model.occ
        imp = occ.importShapes(str(sp))
        occ.synchronize()
        vols = [(d, t) for d, t in imp if d == 3] or gmsh.model.getEntities(3)
        if not vols:
            raise ValueError(f"STEP 文件未包含 3D 实体：{sp.name}")

        global_bb = gmsh.model.getBoundingBox(-1, -1)
        global_dims = [round(global_bb[3] - global_bb[0], 3), round(global_bb[4] - global_bb[1], 3), round(global_bb[5] - global_bb[2], 3)]

        bodies_info: list[dict[str, Any]] = []
        body_bbs: list[tuple[float, ...]] = []
        for idx, (_, vtag) in enumerate(vols):
            bb = gmsh.model.getBoundingBox(3, vtag)
            body_bbs.append(bb)
            vol_mm3 = abs(float(occ.getMass(3, vtag)))
            com = occ.getCenterOfMass(3, vtag)
            bdy = gmsh.model.getBoundary([(3, vtag)], combined=False, oriented=False, recursive=False)
            area_mm2 = sum(abs(float(occ.getMass(2, abs(t)))) for d, t in bdy if d == 2)
            afr = _extract_body_surfaces(gmsh, vtag, bb)
            bodies_info.append({
                "body_index": idx + 1,
                "occ_tag": int(vtag),
                "volume_mm3": round(vol_mm3, 2),
                "area_mm2": round(area_mm2, 2),
                "center_of_mass_mm": [round(float(c), 3) for c in com],
                "bounds_mm": [round(float(x), 3) for x in bb],
                "dims_mm": [round(bb[3] - bb[0], 3), round(bb[4] - bb[1], 3), round(bb[5] - bb[2], 3)],
                "features": afr,
            })

        # Multi-body pairwise contact / clearance matrix
        pairwise_contacts: list[dict[str, Any]] = []
        n_bodies = len(vols)
        if 2 <= n_bodies <= 40:
            for i in range(n_bodies):
                bi = body_bbs[i]
                for j in range(i + 1, n_bodies):
                    bj = body_bbs[j]
                    gaps = [
                        max(bi[k] - bj[k + 3], bj[k] - bi[k + 3], 0.0)
                        for k in range(3)
                    ]
                    aabb_gap = math.hypot(*gaps)
                    if aabb_gap <= float(contact_tol_mm) * 4.0:
                        # Check exact intersection volume on copies when bounding boxes are close
                        ov_vol = 0.0
                        try:
                            ci = occ.copy([vols[i]])
                            cj = occ.copy([vols[j]])
                            inter, _ = occ.intersect(ci, cj, removeObject=True, removeTool=True)
                            occ.synchronize()
                            ivols = [(d, t) for d, t in (inter or []) if d == 3]
                            ov_vol = sum(abs(float(occ.getMass(3, t))) for _, t in ivols)
                            if ivols:
                                occ.remove(ivols, recursive=True)
                                occ.synchronize()
                        except Exception:
                            pass
                        if ov_vol > 0.05:
                            rel = "overlapping"
                        elif aabb_gap <= float(contact_tol_mm):
                            rel = "touching_or_mated"
                        else:
                            rel = "near_clearance"
                        pairwise_contacts.append({
                            "body_a": i + 1,
                            "body_b": j + 1,
                            "relation": rel,
                            "aabb_gap_mm": round(aabb_gap, 3),
                            "overlap_volume_mm3": round(ov_vol, 3),
                        })

        # Optional multi-body split into individual standalone STEP files
        split_files: list[dict[str, Any]] = []
        if split_bodies and n_bodies >= 1:
            target_dir = Path(out_dir).resolve() if out_dir else (sp.parent / f"{sp.stem}_split_bodies")
            target_dir.mkdir(parents=True, exist_ok=True)
            for idx, (_, vtag) in enumerate(vols):
                sub_name = f"aimr_split_{idx + 1}"
                gmsh.model.add(sub_name)
                sub_occ = gmsh.model.occ
                sub_imp = sub_occ.importShapes(str(sp))
                sub_occ.synchronize()
                sub_vols = [(d, t) for d, t in sub_imp if d == 3] or gmsh.model.getEntities(3)
                keep = sub_vols[idx]
                drop = [v for v in sub_vols if v != keep]
                if drop:
                    sub_occ.remove(drop, recursive=True)
                sub_occ.synchronize()
                out_sp = target_dir / f"{sp.stem}_body_{idx + 1:02d}.step"
                gmsh.write(str(out_sp))
                raw_b = out_sp.read_bytes()
                split_files.append({
                    "body_index": idx + 1,
                    "step_path": str(out_sp),
                    "bytes": len(raw_b),
                    "sha256": sha256(raw_b).hexdigest(),
                    "volume_mm3": bodies_info[idx]["volume_mm3"],
                    "dims_mm": bodies_info[idx]["dims_mm"],
                })
                gmsh.model.remove()

        # Global roll-up summary across all bodies
        all_holes = [h for b in bodies_info for h in b["features"]["holes"]]
        all_patterns = [p for b in bodies_info for p in b["features"]["hole_patterns"]]
        all_shafts = [s for b in bodies_info for s in b["features"]["stepped_shafts"]]

        return {
            "ok": True,
            "engine": "aimr_step_afr_v1",
            "sw_solver_calls": 0,
            "analyzed_at": datetime.now(timezone.utc).isoformat(),
            "step_path": str(sp),
            "is_multi_body_assembly": n_bodies > 1,
            "body_count": n_bodies,
            "overall_dims_mm": global_dims,
            "overall_bounds_mm": [round(float(x), 3) for x in global_bb],
            "summary": {
                "total_holes": len(all_holes),
                "counterbore_count": sum(1 for h in all_holes if h["type"] == "counterbore_hole"),
                "countersink_count": sum(1 for h in all_holes if h["type"] == "countersink_hole"),
                "through_hole_count": sum(1 for h in all_holes if h["type"] == "through_hole"),
                "blind_hole_count": sum(1 for h in all_holes if h["type"] == "blind_hole"),
                "bolt_circle_pcd_count": sum(1 for p in all_patterns if p["pattern_type"] == "bolt_circle_pcd"),
                "linear_hole_array_count": sum(1 for p in all_patterns if p["pattern_type"] == "linear_array"),
                "stepped_shaft_count": len(all_shafts),
                "contact_pair_count": len(pairwise_contacts),
            },
            "bodies": bodies_info,
            "pairwise_contacts": pairwise_contacts,
            "split_files": split_files,
        }
    finally:
        try:
            if gmsh.isInitialized():
                gmsh.clear()
                gmsh.finalize()
        except Exception:
            pass
        gc.collect()
