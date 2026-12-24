# -*- coding: utf-8 -*-
"""R9.4 Independent CAD Benchmark Correctness Oracle & Metrics Aggregator.

Completely decoupled from `occ_builder` and `occ_acceptance`:
  1. Constructs exact ground-truth reference solids directly via raw OpenCASCADE
     primitives (`gmsh.model.occ`) for each frozen benchmark task.
  2. Evaluates any candidate `.STEP` solid via TRUE 3D boolean symmetric difference
     `vol(actual \\ ref) + vol(ref \\ actual)`, body count, and world bounding-box error.
     Even if the workbench's own `occ_acceptance` engine had a blind spot (e.g. a shifted
     hole array, wrong start coordinate, or wrong centerline), this oracle catches it
     immediately and increments `silent_bad_models_passed`!
  3. Independently validates refusal tasks (`T3`) and computes honest benchmark metrics
     distinguishing `completed`, `partial_rate_limited`, `rate_limited_stop_loss`,
     `acceptor_passed`, `oracle_passed`, `silent_bad_models_passed`, and `false_rejects`.

Zero SolidWorks COM calls (`sw_solver_calls = 0`).
"""

from __future__ import annotations

import math
from pathlib import Path
import re
import threading
from typing import Any

_ORACLE_LOCK = threading.Lock()
_AX_NAMES = ("x", "y", "z")
_AX_VECS = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}
_PERP_IDX = {"x": (1, 2), "y": (0, 2), "z": (0, 1)}


def _oracle_classify_axis(vec: tuple[float, float, float]) -> tuple[str, tuple[float, float, float]]:
    vx, vy, vz = (float(c) for c in vec)
    ln = math.sqrt(vx * vx + vy * vy + vz * vz) or 1.0
    ux, uy, uz = vx / ln, vy / ln, vz / ln
    m = max((abs(ux), 0), (abs(uy), 1), (abs(uz), 2))[1]
    if (ux, uy, uz)[m] < 0:
        ux, uy, uz = -ux, -uy, -uz
    for name, ref in _AX_VECS.items():
        if abs(ux * ref[0] + uy * ref[1] + uz * ref[2]) >= 0.999:
            return name, ref
    return "oblique", (round(ux, 6), round(uy, 6), round(uz, 6))


def _oracle_extract_local_holes(gmsh, shapes: list[tuple[int, int]], outer_bounds: list[float]) -> list[dict[str, Any]]:
    """Independently measure internal cylindrical holes directly via Gmsh B-rep (zero occ_acceptance imports)."""
    import numpy as np  # type: ignore

    def _inside_any(xyz: list[float]) -> bool:
        for _, btag in shapes:
            try:
                if gmsh.model.isInside(3, btag, xyz):
                    return True
            except Exception:
                continue
        return False

    raw_cyls: list[dict[str, Any]] = []
    for _, signed_f in gmsh.model.getBoundary(shapes, combined=False, oriented=True):
        ftag = abs(int(signed_f))
        fsgn = 1.0 if signed_f > 0 else -1.0
        if gmsh.model.getType(2, ftag) != "Cylinder":
            continue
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
            eps = min(0.05, max(0.005, r_len * 0.1))
            in_t = _inside_any((pt + r_unit * eps).tolist())
            in_a = _inside_any((pt - r_unit * eps).tolist())
            if in_t != in_a:
                is_internal = bool(in_a and not in_t)
            else:
                raw_nrm = np.asarray(gmsh.model.getNormal(ftag, uv))
                is_internal = float((raw_nrm * fsgn) @ r_unit) > 0.0
            if not is_internal:
                continue
            ax_name, ax_vec = _oracle_classify_axis(tuple(dv / dv_norm))
            if ax_name not in _AX_VECS:
                continue
            ai = _AX_NAMES.index(ax_name)
            fbb = gmsh.model.getBoundingBox(2, ftag)
            axis_pt = tuple(float(v) for v in (pt + rad_vec))
            raw_cyls.append({
                "axis": ax_name,
                "axis_vec": ax_vec,
                "axis_point": axis_pt,
                "diameter_mm": 2.0 * r_len,
                "span_lo": float(fbb[ai]),
                "span_hi": float(fbb[ai + 3]),
            })
        except Exception:
            continue

    # Merge split cylindrical seam faces of the same hole
    groups: list[dict[str, Any]] = []
    for c in raw_cyls:
        ai = _AX_NAMES.index(c["axis"])
        u_i, v_i = _PERP_IDX[c["axis"]]
        matched = None
        for g in groups:
            if g["axis"] != c["axis"] or abs(g["diameter_mm"] - c["diameter_mm"]) > 0.02:
                continue
            if math.hypot(c["axis_point"][u_i] - g["axis_point"][u_i], c["axis_point"][v_i] - g["axis_point"][v_i]) > 0.02:
                continue
            if c["span_lo"] <= g["span_hi"] + 0.02 and c["span_hi"] >= g["span_lo"] - 0.02:
                matched = g
                break
        if matched is None:
            groups.append(dict(c))
        else:
            matched["span_lo"] = min(matched["span_lo"], c["span_lo"])
            matched["span_hi"] = max(matched["span_hi"], c["span_hi"])

    holes: list[dict[str, Any]] = []
    for g in groups:
        ax = g["axis"]
        ax_vec = g["axis_vec"]
        ap = g["axis_point"]
        u_i, v_i = _PERP_IDX[ax]
        lo, hi = float(g["span_lo"]), float(g["span_hi"])
        cur_s = ap[0] * ax_vec[0] + ap[1] * ax_vec[1] + ap[2] * ax_vec[2]
        dia = round(float(g["diameter_mm"]), 4)
        rad = dia * 0.5
        p_lo_c = [ap[k] + ((lo - 0.05) - cur_s) * ax_vec[k] for k in range(3)]
        p_hi_c = [ap[k] + ((hi + 0.05) - cur_s) * ax_vec[k] for k in range(3)]
        c_lo = _inside_any(p_lo_c)
        c_hi = _inside_any(p_hi_c)
        r_rim = max(0.05, rad - min(0.18, rad * 0.15))
        rim_lo = sum(
            1 for du_r, dv_r in ((1, 0), (-1, 0), (0, 1), (0, -1))
            if _inside_any([p_lo_c[k] + (du_r * r_rim if k == u_i else (dv_r * r_rim if k == v_i else 0.0)) for k in range(3)])
        ) >= 3
        rim_hi = sum(
            1 for du_r, dv_r in ((1, 0), (-1, 0), (0, 1), (0, -1))
            if _inside_any([p_hi_c[k] + (du_r * r_rim if k == u_i else (dv_r * r_rim if k == v_i else 0.0)) for k in range(3)])
        ) >= 3
        closed_lo = c_lo or rim_lo
        closed_hi = c_hi or rim_hi
        is_through = (not closed_lo) and (not closed_hi)
        entry_side = "through" if is_through else ("max" if (closed_lo and not closed_hi) else ("min" if (closed_hi and not closed_lo) else "interior"))
        holes.append({
            "axis": ax,
            "center_2d_mm": [round(ap[u_i], 4), round(ap[v_i], 4)],
            "diameter_mm": dia,
            "span_mm": [round(lo, 4), round(hi, 4)],
            "depth_mm": round(hi - lo, 4),
            "is_through": is_through,
            "entry_side": entry_side,
        })
    return holes


def _oracle_extract_local_pockets(
    gmsh,
    shapes: list[tuple[int, int]],
    outer_bounds: list[float],
    measured_holes: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """R11.5 Independently extract recessed planar pockets / slots / keyways via raw Gmsh B-rep."""
    import numpy as np  # type: ignore

    def _inside_any(xyz: list[float]) -> bool:
        for _, btag in shapes:
            try:
                if gmsh.model.isInside(3, btag, xyz):
                    return True
            except Exception:
                continue
        return False

    holes = measured_holes or []
    pockets: list[dict[str, Any]] = []
    for _, signed_f in gmsh.model.getBoundary(shapes, combined=False, oriented=True):
        ftag = abs(int(signed_f))
        if gmsh.model.getType(2, ftag) != "Plane":
            continue
        try:
            fbb = gmsh.model.getBoundingBox(2, ftag)
            spans = [fbb[3] - fbb[0], fbb[4] - fbb[1], fbb[5] - fbb[2]]
            flat_axes = [i for i, sp in enumerate(spans) if sp <= 0.02]
            if len(flat_axes) != 1:
                continue
            ai = flat_axes[0]
            ax_name = _AX_NAMES[ai]
            coord = 0.5 * (float(fbb[ai]) + float(fbb[ai + 3]))
            # Must lie strictly inside outer envelope along its normal axis
            if coord <= outer_bounds[ai] + 0.05 or coord >= outer_bounds[ai + 3] - 0.05:
                continue

            # Exclude pure circular blind-hole flat bottoms or counterbore annular rings
            edge_types = set()
            for _, etag in gmsh.model.getBoundary([(2, ftag)], combined=False, oriented=False):
                try:
                    edge_types.add(gmsh.model.getType(1, abs(int(etag))))
                except Exception:
                    continue
            if edge_types and edge_types.issubset({"Circle"}):
                continue

            u_i, v_i = _PERP_IDX[ax_name]
            u_lo, u_hi = float(fbb[u_i]), float(fbb[u_i + 3])
            v_lo, v_hi = float(fbb[v_i]), float(fbb[v_i + 3])
            w_u, w_v = u_hi - u_lo, v_hi - v_lo
            if w_u < 0.5 or w_v < 0.5:
                continue

            # Sample a true interior point on the face via parametrization bounds
            lo_uv, hi_uv = gmsh.model.getParametrizationBounds(2, ftag)
            uv = (np.asarray(lo_uv) + np.asarray(hi_uv)) * 0.5
            pt = np.asarray(gmsh.model.getValue(2, ftag, uv))
            # Check normal direction via point-in-solid along +/- axis
            ax_vec = _AX_VECS[ax_name]
            eps = 0.08
            p_plus = [float(pt[k]) + ax_vec[k] * eps for k in range(3)]
            p_minus = [float(pt[k]) - ax_vec[k] * eps for k in range(3)]
            in_plus = _inside_any(p_plus)
            in_minus = _inside_any(p_minus)
            if in_plus == in_minus:
                # Fallback to face center
                ctr = [0.5 * (fbb[0] + fbb[3]), 0.5 * (fbb[1] + fbb[4]), 0.5 * (fbb[2] + fbb[5])]
                p_plus = [ctr[k] + ax_vec[k] * eps for k in range(3)]
                p_minus = [ctr[k] - ax_vec[k] * eps for k in range(3)]
                in_plus = _inside_any(p_plus)
                in_minus = _inside_any(p_minus)
            if in_plus == in_minus:
                continue

            if in_minus and not in_plus:
                entry_side = "max"
                depth = round(outer_bounds[ai + 3] - coord, 4)
                # Confirm air above floor towards max outer face (not an undercut roof)
                mid_air = [
                    0.5 * (fbb[0] + fbb[3]),
                    0.5 * (fbb[1] + fbb[4]),
                    0.5 * (fbb[2] + fbb[5]),
                ]
                mid_air[ai] = 0.5 * (coord + outer_bounds[ai + 3])
                if _inside_any(mid_air):
                    continue
            else:
                entry_side = "min"
                depth = round(coord - outer_bounds[ai], 4)
                mid_air = [
                    0.5 * (fbb[0] + fbb[3]),
                    0.5 * (fbb[1] + fbb[4]),
                    0.5 * (fbb[2] + fbb[5]),
                ]
                mid_air[ai] = 0.5 * (outer_bounds[ai] + coord)
                if _inside_any(mid_air):
                    continue

            # Exclude faces that are just outer-step ledges touching >2 outer edges on an L-bracket/stepped plate
            # when we still want to keep genuine recessed pockets/slots AND L-bracket base tops if requested!
            touches_outer_edges = sum([
                abs(u_lo - outer_bounds[u_i]) <= 0.05,
                abs(u_hi - outer_bounds[u_i + 3]) <= 0.05,
                abs(v_lo - outer_bounds[v_i]) <= 0.05,
                abs(v_hi - outer_bounds[v_i + 3]) <= 0.05,
            ])

            # Check if face center matches a hole bottom (extra safety)
            cx, cy = 0.5 * (u_lo + u_hi), 0.5 * (v_lo + v_hi)
            if any(
                h["axis"] == ax_name
                and math.hypot(h["center_2d_mm"][0] - cx, h["center_2d_mm"][1] - cy) <= 0.1
                and abs(w_u - h["diameter_mm"]) <= 0.15
                and abs(w_v - h["diameter_mm"]) <= 0.15
                for h in holes
            ):
                continue

            pockets.append({
                "axis": ax_name,
                "bounds_2d_mm": [round(u_lo, 4), round(v_lo, 4), round(u_hi, 4), round(v_hi, 4)],
                "center_2d_mm": [round(cx, 4), round(cy, 4)],
                "size_2d_mm": [round(w_u, 4), round(w_v, 4)],
                "floor_coord_mm": round(coord, 4),
                "depth_mm": depth,
                "entry_side": entry_side,
                "touches_outer_edges": touches_outer_edges,
            })
        except Exception:
            continue
    return pockets


def _verify_local_pockets(
    measured_pockets: list[dict[str, Any]],
    expected_pockets: list[dict[str, Any]],
    *,
    tol_mm: float = 0.12,
) -> dict[str, Any]:
    """R11.5 Independently verify recessed pockets/slots/keyways (2D bounds, depth, floor, entry_side)."""
    if not expected_pockets:
        return {"checked": False, "passed": True, "checked_count": 0, "mismatches": []}

    used: set[int] = set()
    mismatches: list[str] = []
    for idx, exp in enumerate(expected_pockets, 1):
        eax = str(exp.get("axis") or "z").lower()
        cands = [(i, p) for i, p in enumerate(measured_pockets) if i not in used and p["axis"] == eax]
        if not cands:
            mismatches.append(f"P{idx}:MISSING_POCKET_AXIS_{eax.upper()}")
            continue

        eb = exp.get("bounds_2d_mm")
        if isinstance(eb, (list, tuple)) and len(eb) == 4:
            ecx = 0.5 * (float(eb[0]) + float(eb[2]))
            ecy = 0.5 * (float(eb[1]) + float(eb[3]))
            esize = [abs(float(eb[2]) - float(eb[0])), abs(float(eb[3]) - float(eb[1]))]
        else:
            ecx = float((exp.get("center_2d_mm") or [0.0, 0.0])[0])
            ecy = float((exp.get("center_2d_mm") or [0.0, 0.0])[1])
            esize = [float(x) for x in (exp.get("size_2d_mm") or [0.0, 0.0])]

        def _score(pair: tuple[int, dict[str, Any]]) -> tuple[float, float]:
            p = pair[1]
            d_pos = math.hypot(p["center_2d_mm"][0] - ecx, p["center_2d_mm"][1] - ecy)
            d_sz = abs(p["size_2d_mm"][0] - esize[0]) + abs(p["size_2d_mm"][1] - esize[1]) if esize[0] > 0 else 0.0
            return (d_pos, d_sz)

        best_i, best_p = min(cands, key=_score)
        pos_err = math.hypot(best_p["center_2d_mm"][0] - ecx, best_p["center_2d_mm"][1] - ecy)
        if pos_err > max(tol_mm, 0.25):
            mismatches.append(f"P{idx}:POS_ERR={pos_err:.3f}mm(exp=({ecx:g},{ecy:g}),act={best_p['center_2d_mm']})")
            continue
        used.add(best_i)
        if isinstance(eb, (list, tuple)) and len(eb) == 4:
            berr = max(abs(best_p["bounds_2d_mm"][k] - float(eb[k])) for k in range(4))
            if berr > tol_mm:
                mismatches.append(f"P{idx}:BOUNDS_ERR={berr:.3f}mm(exp={list(eb)},act={best_p['bounds_2d_mm']})")
        elif esize[0] > 0 and esize[1] > 0:
            serr = max(abs(best_p["size_2d_mm"][0] - esize[0]), abs(best_p["size_2d_mm"][1] - esize[1]))
            if serr > tol_mm:
                mismatches.append(f"P{idx}:SIZE_ERR={serr:.3f}mm(exp={esize},act={best_p['size_2d_mm']})")
        if exp.get("depth_mm") is not None:
            derr = best_p["depth_mm"] - float(exp["depth_mm"])
            if abs(derr) > tol_mm:
                mismatches.append(f"P{idx}:DEPTH_ERR={derr:+.3f}mm(exp={exp['depth_mm']:g},act={best_p['depth_mm']})")
        if exp.get("floor_coord_mm") is not None:
            ferr = best_p["floor_coord_mm"] - float(exp["floor_coord_mm"])
            if abs(ferr) > tol_mm:
                mismatches.append(f"P{idx}:FLOOR_ERR={ferr:+.3f}mm(exp={exp['floor_coord_mm']:g},act={best_p['floor_coord_mm']})")
        if exp.get("entry_side") and best_p["entry_side"] != exp["entry_side"]:
            mismatches.append(f"P{idx}:ENTRY_DIR_MISMATCH(exp={exp['entry_side']},act={best_p['entry_side']})")

    return {
        "checked": True,
        "passed": len(mismatches) == 0,
        "checked_count": len(expected_pockets),
        "measured_pocket_count": len(measured_pockets),
        "mismatches": mismatches,
    }


def _oracle_extract_local_bosses(gmsh, shapes: list[tuple[int, int]]) -> list[dict[str, Any]]:
    """R11.5 Independently extract external cylindrical bosses / shaft steps via raw Gmsh B-rep."""
    import numpy as np  # type: ignore

    def _inside_any(xyz: list[float]) -> bool:
        for _, btag in shapes:
            try:
                if gmsh.model.isInside(3, btag, xyz):
                    return True
            except Exception:
                continue
        return False

    raw_cyls: list[dict[str, Any]] = []
    for _, signed_f in gmsh.model.getBoundary(shapes, combined=False, oriented=True):
        ftag = abs(int(signed_f))
        fsgn = 1.0 if signed_f > 0 else -1.0
        if gmsh.model.getType(2, ftag) != "Cylinder":
            continue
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
            eps = min(0.05, max(0.005, r_len * 0.1))
            in_t = _inside_any((pt + r_unit * eps).tolist())
            in_a = _inside_any((pt - r_unit * eps).tolist())
            if in_t != in_a:
                is_external = bool(in_t and not in_a)
            else:
                raw_nrm = np.asarray(gmsh.model.getNormal(ftag, uv))
                is_external = float((raw_nrm * fsgn) @ r_unit) < 0.0
            if not is_external:
                continue
            ax_name, _ = _oracle_classify_axis(tuple(dv / dv_norm))
            if ax_name not in _AX_VECS:
                continue
            ai = _AX_NAMES.index(ax_name)
            fbb = gmsh.model.getBoundingBox(2, ftag)
            axis_pt = tuple(float(v) for v in (pt + rad_vec))
            raw_cyls.append({
                "axis": ax_name,
                "axis_point": axis_pt,
                "diameter_mm": 2.0 * r_len,
                "span_lo": float(fbb[ai]),
                "span_hi": float(fbb[ai + 3]),
            })
        except Exception:
            continue

    groups: list[dict[str, Any]] = []
    for c in raw_cyls:
        u_i, v_i = _PERP_IDX[c["axis"]]
        matched = None
        for g in groups:
            if g["axis"] != c["axis"] or abs(g["diameter_mm"] - c["diameter_mm"]) > 0.02:
                continue
            if math.hypot(c["axis_point"][u_i] - g["axis_point"][u_i], c["axis_point"][v_i] - g["axis_point"][v_i]) > 0.02:
                continue
            if c["span_lo"] <= g["span_hi"] + 0.02 and c["span_hi"] >= g["span_lo"] - 0.02:
                matched = g
                break
        if matched is None:
            groups.append(dict(c))
        else:
            matched["span_lo"] = min(matched["span_lo"], c["span_lo"])
            matched["span_hi"] = max(matched["span_hi"], c["span_hi"])

    bosses: list[dict[str, Any]] = []
    for g in groups:
        u_i, v_i = _PERP_IDX[g["axis"]]
        lo, hi = round(float(g["span_lo"]), 4), round(float(g["span_hi"]), 4)
        bosses.append({
            "axis": g["axis"],
            "center_2d_mm": [round(float(g["axis_point"][u_i]), 4), round(float(g["axis_point"][v_i]), 4)],
            "diameter_mm": round(float(g["diameter_mm"]), 4),
            "span_mm": [lo, hi],
            "length_mm": round(hi - lo, 4),
        })
    return bosses


def _verify_local_bosses(
    measured_bosses: list[dict[str, Any]],
    expected_bosses: list[dict[str, Any]],
    *,
    tol_mm: float = 0.1,
) -> dict[str, Any]:
    """R11.5 Independently verify external shaft steps / cylindrical bosses."""
    if not expected_bosses:
        return {"checked": False, "passed": True, "checked_count": 0, "mismatches": []}

    used: set[int] = set()
    mismatches: list[str] = []
    for idx, exp in enumerate(expected_bosses, 1):
        eax = str(exp.get("axis") or "z").lower()
        edia = float(exp["diameter_mm"])
        cands = [(i, b) for i, b in enumerate(measured_bosses) if i not in used and b["axis"] == eax]
        if not cands:
            mismatches.append(f"B{idx}:MISSING_BOSS_D{edia:g}")
            continue

        def _score(pair: tuple[int, dict[str, Any]]) -> tuple[float, float]:
            b = pair[1]
            dd = abs(b["diameter_mm"] - edia)
            ds = 0.0
            if isinstance(exp.get("span_mm"), (list, tuple)) and len(exp["span_mm"]) == 2:
                ds = abs(b["span_mm"][0] - float(exp["span_mm"][0])) + abs(b["span_mm"][1] - float(exp["span_mm"][1]))
            elif exp.get("length_mm") is not None:
                ds = abs(b["length_mm"] - float(exp["length_mm"]))
            return (dd, ds)

        best_i, best_b = min(cands, key=_score)
        used.add(best_i)
        if abs(best_b["diameter_mm"] - edia) > tol_mm:
            mismatches.append(f"B{idx}:DIA_ERR={best_b['diameter_mm']-edia:+.3f}mm(exp={edia:g},act={best_b['diameter_mm']})")
        if exp.get("center_2d_mm") is not None:
            ecx, ecy = float(exp["center_2d_mm"][0]), float(exp["center_2d_mm"][1])
            perr = math.hypot(best_b["center_2d_mm"][0] - ecx, best_b["center_2d_mm"][1] - ecy)
            if perr > tol_mm:
                mismatches.append(f"B{idx}:POS_ERR={perr:.3f}mm(exp=({ecx:g},{ecy:g}),act={best_b['center_2d_mm']})")
        if isinstance(exp.get("span_mm"), (list, tuple)) and len(exp["span_mm"]) == 2:
            s_lo, s_hi = float(exp["span_mm"][0]), float(exp["span_mm"][1])
            serr = max(abs(best_b["span_mm"][0] - s_lo), abs(best_b["span_mm"][1] - s_hi))
            if serr > tol_mm:
                mismatches.append(f"B{idx}:SPAN_ERR={serr:.3f}mm(exp=[{s_lo:g},{s_hi:g}],act={best_b['span_mm']})")
        elif exp.get("length_mm") is not None:
            lerr = best_b["length_mm"] - float(exp["length_mm"])
            if abs(lerr) > tol_mm:
                mismatches.append(f"B{idx}:LEN_ERR={lerr:+.3f}mm(exp={exp['length_mm']:g},act={best_b['length_mm']})")

    extra = len(measured_bosses) - len(used)
    if extra > 0:
        mismatches.append(f"EXTRA_EXTERNAL_BOSSES={extra}")

    return {
        "checked": True,
        "passed": len(mismatches) == 0,
        "checked_count": len(expected_bosses),
        "measured_boss_count": len(measured_bosses),
        "mismatches": mismatches,
    }


def _oracle_surface_histogram(gmsh, shapes: list[tuple[int, int]]) -> dict[str, Any]:
    """R11.5 Count B-rep surface types & oblique/blend faces to catch tiny unrequested fillets/chamfers."""
    import numpy as np  # type: ignore

    type_counts: dict[str, int] = {}
    oblique_planes = 0
    blend_faces = 0  # Torus / Sphere / BSpline / small partial-arc fillet cylinders
    seen_ftags: set[int] = set()
    for _, signed_f in gmsh.model.getBoundary(shapes, combined=False, oriented=True):
        ftag = abs(int(signed_f))
        if ftag in seen_ftags:
            continue
        seen_ftags.add(ftag)
        stype = str(gmsh.model.getType(2, ftag))
        type_counts[stype] = type_counts.get(stype, 0) + 1
        if stype in ("Torus", "Sphere", "BSpline surface", "BSpline"):
            blend_faces += 1
        elif stype == "Plane":
            try:
                lo_uv, hi_uv = gmsh.model.getParametrizationBounds(2, ftag)
                uv = (np.asarray(lo_uv) + np.asarray(hi_uv)) * 0.5
                nrm = np.asarray(gmsh.model.getNormal(ftag, uv))
                ax_name, _ = _oracle_classify_axis(tuple(float(v) for v in nrm))
                if ax_name == "oblique":
                    oblique_planes += 1
            except Exception:
                pass
        elif stype == "Cylinder":
            # Detect quarter-round fillet cylinders (angle span < 175 deg) vs full 360/180 deg holes/shafts
            try:
                lo_uv, hi_uv = gmsh.model.getParametrizationBounds(2, ftag)
                du_span = abs(float(hi_uv[0]) - float(lo_uv[0]))
                if 0.05 < du_span < (math.pi * 0.92):
                    blend_faces += 1
            except Exception:
                pass
    return {
        "total_faces": len(seen_ftags),
        "type_counts": type_counts,
        "oblique_planes": oblique_planes,
        "blend_faces": blend_faces,
        "cone_faces": int(type_counts.get("Cone", 0)),
    }


def _verify_surface_histogram(
    actual_hist: dict[str, Any],
    ref_hist: dict[str, Any],
) -> dict[str, Any]:
    """R11.5 Compare actual vs reference B-rep surface-type histogram to catch tiny unrequested/missing modifiers."""
    mismatches: list[str] = []
    if ref_hist.get("oblique_planes", 0) == 0 and actual_hist.get("oblique_planes", 0) > 0:
        mismatches.append(f"UNREQUESTED_CHAMFER_PLANES={actual_hist['oblique_planes']}")
    elif ref_hist.get("oblique_planes", 0) > 0 and actual_hist.get("oblique_planes", 0) == 0:
        mismatches.append(f"MISSING_CHAMFER_PLANES(exp={ref_hist['oblique_planes']})")

    if ref_hist.get("cone_faces", 0) == 0 and actual_hist.get("cone_faces", 0) > 0:
        mismatches.append(f"UNREQUESTED_CONES={actual_hist['cone_faces']}")
    elif ref_hist.get("cone_faces", 0) > 0 and actual_hist.get("cone_faces", 0) == 0:
        mismatches.append(f"MISSING_CONES(exp={ref_hist['cone_faces']})")

    if ref_hist.get("blend_faces", 0) == 0 and actual_hist.get("blend_faces", 0) > 0:
        mismatches.append(f"UNREQUESTED_FILLET_BLENDS={actual_hist['blend_faces']}")
    elif ref_hist.get("blend_faces", 0) > 0 and actual_hist.get("blend_faces", 0) == 0:
        mismatches.append(f"MISSING_FILLET_BLENDS(exp={ref_hist['blend_faces']})")

    return {
        "checked": True,
        "passed": len(mismatches) == 0,
        "actual": actual_hist,
        "ref": ref_hist,
        "mismatches": mismatches,
    }


def _verify_local_features(
    measured_holes: list[dict[str, Any]],
    expected_holes: list[dict[str, Any]],
    *,
    tol_mm: float = 0.08,
) -> dict[str, Any]:
    """R10.5 Independently verify every local hole, depth, entry_side, and counterbore beyond global vol_tol."""
    if not expected_holes:
        return {"checked": False, "passed": True, "checked_count": 0, "mismatches": []}

    used: set[int] = set()
    mismatches: list[str] = []

    for idx, exp in enumerate(expected_holes, 1):
        eax = str(exp.get("axis") or "z").lower()
        ecx, ecy = float(exp["center_2d_mm"][0]), float(exp["center_2d_mm"][1])
        edia = float(exp["diameter_mm"])
        cands = [
            (i, h) for i, h in enumerate(measured_holes)
            if i not in used and h["axis"] == eax
        ]
        if not cands:
            mismatches.append(f"H{idx}:MISSING_HOLE_AT({ecx:g},{ecy:g})_D{edia:g}")
            continue
        best_i, best_h = min(
            cands,
            key=lambda pair: (
                math.hypot(pair[1]["center_2d_mm"][0] - ecx, pair[1]["center_2d_mm"][1] - ecy),
                abs(pair[1]["diameter_mm"] - edia),
            ),
        )
        pos_err = math.hypot(best_h["center_2d_mm"][0] - ecx, best_h["center_2d_mm"][1] - ecy)
        dia_err = abs(best_h["diameter_mm"] - edia)
        if pos_err > tol_mm:
            mismatches.append(f"H{idx}:POS_ERR={pos_err:.3f}mm(exp=({ecx:g},{ecy:g}),act={best_h['center_2d_mm']})")
            continue
        used.add(best_i)
        if dia_err > tol_mm:
            mismatches.append(f"H{idx}:DIA_ERR={best_h['diameter_mm']-edia:+.3f}mm(exp={edia:g},act={best_h['diameter_mm']})")
        if exp.get("through") is True and not best_h["is_through"]:
            mismatches.append(f"H{idx}:NOT_THROUGH(entry={best_h['entry_side']},depth={best_h['depth_mm']})")
        elif exp.get("through") is False:
            if best_h["is_through"]:
                mismatches.append(f"H{idx}:BLIND_PIERCED_THROUGH")
            else:
                if exp.get("depth_mm") is not None:
                    d_err = best_h["depth_mm"] - float(exp["depth_mm"])
                    if abs(d_err) > tol_mm:
                        mismatches.append(f"H{idx}:DEPTH_ERR={d_err:+.3f}mm(exp={exp['depth_mm']:g},act={best_h['depth_mm']})")
                if exp.get("entry_side") and best_h["entry_side"] != exp["entry_side"]:
                    mismatches.append(f"H{idx}:ENTRY_DIR_MISMATCH(exp={exp['entry_side']},act={best_h['entry_side']})")

        cb = exp.get("counterbore")
        if isinstance(cb, dict):
            cbd = float(cb["cb_diameter_mm"])
            cbdep = float(cb["cb_depth_mm"])
            cb_cands = [
                (j, hc) for j, hc in enumerate(measured_holes)
                if j not in used
                and hc["axis"] == eax
                and math.hypot(hc["center_2d_mm"][0] - ecx, hc["center_2d_mm"][1] - ecy) <= tol_mm
            ]
            if not cb_cands:
                mismatches.append(f"H{idx}:CB_MISSING(exp=D{cbd:g}x{cbdep:g})")
            else:
                cb_j, best_cb = min(cb_cands, key=lambda pair: abs(pair[1]["diameter_mm"] - cbd))
                used.add(cb_j)
                if abs(best_cb["diameter_mm"] - cbd) > tol_mm:
                    mismatches.append(f"H{idx}:CB_DIA_ERR={best_cb['diameter_mm']-cbd:+.3f}mm(exp={cbd:g},act={best_cb['diameter_mm']})")
                if abs(best_cb["depth_mm"] - cbdep) > tol_mm:
                    mismatches.append(f"H{idx}:CB_DEPTH_ERR={best_cb['depth_mm']-cbdep:+.3f}mm(exp={cbdep:g},act={best_cb['depth_mm']})")
                if cb.get("entry_side") and best_cb["entry_side"] != cb["entry_side"]:
                    mismatches.append(f"H{idx}:CB_DIR_MISMATCH(exp={cb['entry_side']},act={best_cb['entry_side']})")

    extra_cyls = len(measured_holes) - len(used)
    if extra_cyls > 0:
        mismatches.append(f"EXTRA_INTERNAL_HOLES={extra_cyls}")

    return {
        "checked": True,
        "passed": len(mismatches) == 0,
        "checked_count": len(expected_holes),
        "measured_cylinder_count": len(measured_holes),
        "mismatches": mismatches,
    }


def _build_reference_solid_occ(occ, task_id: str) -> tuple[list[tuple[int, int]], dict[str, Any]]:
    """Construct exact ground-truth reference 3D solid using raw OpenCASCADE primitives."""
    if task_id == "T1_GridPlate_Array":
        # 120 x 70 x 10 plate [0..120, 0..70, 0..10], centered symmetric 96x48 4xØ8 through holes
        # Exact hole centers: (12, 11), (108, 11), (12, 59), (108, 59)
        base = [(3, occ.addBox(0.0, 0.0, 0.0, 120.0, 70.0, 10.0))]
        pts = ((12.0, 11.0), (108.0, 11.0), (12.0, 59.0), (108.0, 59.0))
        tools = [(3, occ.addCylinder(cx, cy, -2.0, 0.0, 0.0, 14.0, 4.0)) for cx, cy in pts]
        out, _ = occ.cut(base, tools, removeObject=True, removeTool=True)
        return out, {
            "task_id": task_id,
            "expected_bounds_mm": [0.0, 0.0, 0.0, 120.0, 70.0, 10.0],
            "allow_rigid_translation": False,
            "expected_local_holes": [
                {"axis": "z", "center_2d_mm": [cx, cy], "diameter_mm": 8.0, "through": True}
                for cx, cy in pts
            ],
        }

    if task_id == "T2_LinearArray_BlindDepth":
        # 130 x 36 x 14 plate [0..130, 0..36, 0..14], 4xØ6 blind holes depth 8 from top Z=14 -> Z=6
        # Exact hole centers: (25, 18), (50, 18), (75, 18), (100, 18)
        base = [(3, occ.addBox(0.0, 0.0, 0.0, 130.0, 36.0, 14.0))]
        xs = (25.0, 50.0, 75.0, 100.0)
        tools = [(3, occ.addCylinder(cx, 18.0, 6.0, 0.0, 0.0, 10.0, 3.0)) for cx in xs]
        out, _ = occ.cut(base, tools, removeObject=True, removeTool=True)
        return out, {
            "task_id": task_id,
            "expected_bounds_mm": [0.0, 0.0, 0.0, 130.0, 36.0, 14.0],
            "allow_rigid_translation": False,
            "expected_local_holes": [
                {"axis": "z", "center_2d_mm": [cx, 18.0], "diameter_mm": 6.0, "through": False, "depth_mm": 8.0, "entry_side": "max"}
                for cx in xs
            ],
        }

    if task_id == "T4_Drawing_CounterborePlate":
        # R2D1_CounterborePlate: 140 x 90 x 20 plate [0..140, 0..90, 0..20]
        # 4x counterbore through holes at (20,20),(120,20),(20,70),(120,70): Ø9 through + Ø15 top depth 9 (Z=11..20)
        # 2x blind dowel holes at (45,45),(95,45): Ø8 depth 12 from top (Z=8..20)
        base = [(3, occ.addBox(0.0, 0.0, 0.0, 140.0, 90.0, 20.0))]
        tools: list[tuple[int, int]] = []
        cb_pts = ((20.0, 20.0), (120.0, 20.0), (20.0, 70.0), (120.0, 70.0))
        dowel_pts = ((45.0, 45.0), (95.0, 45.0))
        for cx, cy in cb_pts:
            tools.append((3, occ.addCylinder(cx, cy, -2.0, 0.0, 0.0, 24.0, 4.5)))
            tools.append((3, occ.addCylinder(cx, cy, 11.0, 0.0, 0.0, 12.0, 7.5)))
        for cx, cy in dowel_pts:
            tools.append((3, occ.addCylinder(cx, cy, 8.0, 0.0, 0.0, 14.0, 4.0)))
        out, _ = occ.cut(base, tools, removeObject=True, removeTool=True)
        return out, {
            "task_id": task_id,
            "expected_bounds_mm": [0.0, 0.0, 0.0, 140.0, 90.0, 20.0],
            "allow_rigid_translation": True,
            "expected_local_holes": [
                *[
                    {
                        "axis": "z", "center_2d_mm": [cx, cy], "diameter_mm": 9.0, "through": True,
                        "counterbore": {"cb_diameter_mm": 15.0, "cb_depth_mm": 9.0, "entry_side": "max"},
                    }
                    for cx, cy in cb_pts
                ],
                *[
                    {"axis": "z", "center_2d_mm": [cx, cy], "diameter_mm": 8.0, "through": False, "depth_mm": 12.0, "entry_side": "max"}
                    for cx, cy in dowel_pts
                ],
            ],
        }

    raise ValueError(f"Unknown oracle reference task_id: {task_id!r}")


def evaluate_step_against_reference(
    actual_step_path: str | Path | None,
    task_id_or_ref_step: str | Path | None,
    *,
    ref_builder_fn: Any = None,
    allow_rigid_translation: bool | None = None,
    bounds_tol_mm: float = 0.1,
    vol_tol_rel: float = 0.0004,
    vol_tol_abs_mm3: float = 5.0,
    local_tol_mm: float = 0.08,
    expected_local_holes: list[dict[str, Any]] | None = None,
    expected_local_pockets: list[dict[str, Any]] | None = None,
    expected_local_bosses: list[dict[str, Any]] | None = None,
    check_surface_histogram: bool = True,
) -> dict[str, Any]:
    """R11.5 Independently judge `actual_step_path` via 3D boolean symmetric difference, local B-rep
    holes/pockets/bosses, and surface-type modifier histogram (zero occ_acceptance imports)."""
    if not actual_step_path:
        return {
            "oracle_passed": False,
            "reason": "NO_STEP_FILE",
            "actual_body_count": 0,
            "sym_diff_vol_mm3": None,
        }
    sp = Path(actual_step_path).resolve()
    if not sp.is_file():
        return {
            "oracle_passed": False,
            "reason": "STEP_NOT_FOUND",
            "actual_body_count": 0,
            "sym_diff_vol_mm3": None,
        }

    import gmsh  # type: ignore

    ref_is_file = (
        ref_builder_fn is None
        and task_id_or_ref_step is not None
        and (isinstance(task_id_or_ref_step, Path) or Path(str(task_id_or_ref_step)).is_file())
    )

    with _ORACLE_LOCK:
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add("aimr_r115_independent_oracle")
            occ = gmsh.model.occ

            # 1. Import candidate actual STEP
            actual_shapes = [e for e in occ.importShapes(str(sp)) if e[0] == 3]
            occ.synchronize()
            if not actual_shapes:
                actual_shapes = gmsh.model.getEntities(3)
            actual_body_count = len(actual_shapes)
            if actual_body_count == 0:
                return {
                    "oracle_passed": False,
                    "reason": "EMPTY_ACTUAL_STEP",
                    "actual_body_count": 0,
                    "sym_diff_vol_mm3": None,
                }
            actual_vol = sum(abs(float(occ.getMass(3, t))) for _, t in actual_shapes)
            a_bbs = [gmsh.model.getBoundingBox(3, t) for _, t in actual_shapes]
            actual_bounds = [
                round(min(b[0] for b in a_bbs), 4),
                round(min(b[1] for b in a_bbs), 4),
                round(min(b[2] for b in a_bbs), 4),
                round(max(b[3] for b in a_bbs), 4),
                round(max(b[4] for b in a_bbs), 4),
                round(max(b[5] for b in a_bbs), 4),
            ]
            actual_dims = [round(actual_bounds[k + 3] - actual_bounds[k], 4) for k in range(3)]

            # 2. Construct or import exact reference solid
            if callable(ref_builder_fn):
                ref_shapes, meta = ref_builder_fn(occ)
            elif ref_is_file:
                ref_shapes = [e for e in occ.importShapes(str(Path(task_id_or_ref_step).resolve())) if e[0] == 3]
                meta = {"task_id": Path(task_id_or_ref_step).stem, "allow_rigid_translation": False}
            else:
                ref_shapes, meta = _build_reference_solid_occ(occ, str(task_id_or_ref_step))
            occ.synchronize()

            ref_vol = sum(abs(float(occ.getMass(3, t))) for _, t in ref_shapes)
            r_bbs = [gmsh.model.getBoundingBox(3, t) for _, t in ref_shapes]
            ref_bounds = [
                round(min(b[0] for b in r_bbs), 4),
                round(min(b[1] for b in r_bbs), 4),
                round(min(b[2] for b in r_bbs), 4),
                round(max(b[3] for b in r_bbs), 4),
                round(max(b[4] for b in r_bbs), 4),
                round(max(b[5] for b in r_bbs), 4),
            ]
            ref_dims = [round(ref_bounds[k + 3] - ref_bounds[k], 4) for k in range(3)]

            eff_allow_trans = (
                bool(allow_rigid_translation)
                if allow_rigid_translation is not None
                else bool(meta.get("allow_rigid_translation", False))
            )
            shift_applied = [0.0, 0.0, 0.0]
            if eff_allow_trans:
                dx_s = ref_bounds[0] - actual_bounds[0]
                dy_s = ref_bounds[1] - actual_bounds[1]
                dz_s = ref_bounds[2] - actual_bounds[2]
                if abs(dx_s) > 1e-4 or abs(dy_s) > 1e-4 or abs(dz_s) > 1e-4:
                    occ.translate(actual_shapes, dx_s, dy_s, dz_s)
                    occ.synchronize()
                    shift_applied = [round(dx_s, 4), round(dy_s, 4), round(dz_s, 4)]

            # 2.5 R10.5/R11.5 Independent local B-rep feature measurement (AFTER alignment, BEFORE boolean cuts!)
            exp_holes = expected_local_holes if expected_local_holes is not None else meta.get("expected_local_holes")
            exp_pockets = expected_local_pockets if expected_local_pockets is not None else meta.get("expected_local_pockets")
            exp_bosses = expected_local_bosses if expected_local_bosses is not None else meta.get("expected_local_bosses")
            aligned_bounds = [
                round(actual_bounds[0] + shift_applied[0], 4),
                round(actual_bounds[1] + shift_applied[1], 4),
                round(actual_bounds[2] + shift_applied[2], 4),
                round(actual_bounds[3] + shift_applied[0], 4),
                round(actual_bounds[4] + shift_applied[1], 4),
                round(actual_bounds[5] + shift_applied[2], 4),
            ]
            need_holes = bool(exp_holes or exp_pockets)
            local_holes_meas = _oracle_extract_local_holes(gmsh, actual_shapes, aligned_bounds) if need_holes else []
            local_pockets_meas = (
                _oracle_extract_local_pockets(gmsh, actual_shapes, aligned_bounds, local_holes_meas)
                if exp_pockets else []
            )
            local_bosses_meas = _oracle_extract_local_bosses(gmsh, actual_shapes) if exp_bosses else []
            actual_surf_hist = _oracle_surface_histogram(gmsh, actual_shapes) if check_surface_histogram else None
            ref_surf_hist = _oracle_surface_histogram(gmsh, ref_shapes) if check_surface_histogram else None

            # 3. Compute exact 3D boolean symmetric difference: (actual \ ref) U (ref \ actual)
            a_copy1 = occ.copy(actual_shapes)
            r_copy1 = occ.copy(ref_shapes)
            excess_ents, _ = occ.cut(a_copy1, r_copy1, removeObject=True, removeTool=True)

            r_copy2 = occ.copy(ref_shapes)
            a_copy2 = occ.copy(actual_shapes)
            missing_ents, _ = occ.cut(r_copy2, a_copy2, removeObject=True, removeTool=True)
            occ.synchronize()

            excess_vol = sum(abs(float(occ.getMass(3, t))) for d, t in excess_ents if d == 3)
            missing_vol = sum(abs(float(occ.getMass(3, t))) for d, t in missing_ents if d == 3)
            sym_diff_vol = round(excess_vol + missing_vol, 4)
            inter_vol = max(0.0, actual_vol - excess_vol)
            union_vol = max(1e-9, actual_vol + missing_vol)
            iou_3d = round(inter_vol / union_vol, 6)
        finally:
            gmsh.finalize()

    if eff_allow_trans:
        max_bounds_err = round(max(abs(actual_dims[k] - ref_dims[k]) for k in range(3)), 4)
    else:
        max_bounds_err = round(max(abs(actual_bounds[k] - ref_bounds[k]) for k in range(6)), 4)

    local_audit = _verify_local_features(local_holes_meas, exp_holes or [], tol_mm=local_tol_mm)
    pocket_audit = _verify_local_pockets(local_pockets_meas, exp_pockets or [], tol_mm=max(0.12, local_tol_mm))
    boss_audit = _verify_local_bosses(local_bosses_meas, exp_bosses or [], tol_mm=max(0.1, local_tol_mm))
    surface_audit = (
        _verify_surface_histogram(actual_surf_hist, ref_surf_hist)
        if (check_surface_histogram and actual_surf_hist is not None and ref_surf_hist is not None)
        else {"checked": False, "passed": True, "mismatches": []}
    )
    vol_limit = max(float(vol_tol_abs_mm3), float(vol_tol_rel) * ref_vol)
    reasons: list[str] = []
    if actual_body_count != 1:
        reasons.append(f"BODY_COUNT={actual_body_count}")
    if max_bounds_err > bounds_tol_mm:
        reasons.append(f"BOUNDS_ERR={max_bounds_err:g}mm")
    if sym_diff_vol > vol_limit:
        reasons.append(f"SYM_DIFF={sym_diff_vol:g}mm3>limit({vol_limit:.2f})")
    if local_audit["checked"] and not local_audit["passed"]:
        reasons.append("LOCAL_FEATURE_MISMATCH:" + ",".join(local_audit["mismatches"][:4]))
    if pocket_audit["checked"] and not pocket_audit["passed"]:
        reasons.append("LOCAL_POCKET_MISMATCH:" + ",".join(pocket_audit["mismatches"][:4]))
    if boss_audit["checked"] and not boss_audit["passed"]:
        reasons.append("LOCAL_BOSS_MISMATCH:" + ",".join(boss_audit["mismatches"][:4]))
    if surface_audit["checked"] and not surface_audit["passed"]:
        reasons.append("SURFACE_MODIFIER_MISMATCH:" + ",".join(surface_audit["mismatches"][:4]))

    return {
        "oracle_passed": not reasons,
        "reason": "EXACT_3D_MATCH" if not reasons else ";".join(reasons),
        "actual_body_count": actual_body_count,
        "actual_bounds_mm": actual_bounds,
        "ref_bounds_mm": ref_bounds,
        "actual_dims_mm": actual_dims,
        "ref_dims_mm": ref_dims,
        "max_bounds_err_mm": max_bounds_err,
        "actual_volume_mm3": round(actual_vol, 4),
        "ref_volume_mm3": round(ref_vol, 4),
        "excess_vol_mm3": round(excess_vol, 4),
        "missing_vol_mm3": round(missing_vol, 4),
        "sym_diff_vol_mm3": sym_diff_vol,
        "vol_tol_mm3": round(vol_limit, 4),
        "iou_3d": iou_3d,
        "translation_aligned_mm": shift_applied,
        "local_feature_audit": local_audit,
        "local_pocket_audit": pocket_audit,
        "local_boss_audit": boss_audit,
        "surface_histogram_audit": surface_audit,
        "sw_solver_calls": 0,
    }


def _collect_nested_features(obj: Any, _depth: int = 0) -> list[Any]:
    """Recursively inspect envelope-wrapped model payloads so hidden fabricated features can never evade refusal checks."""
    if _depth > 4 or not isinstance(obj, dict):
        return []
    out: list[Any] = []
    for lk in ("features", "operations"):
        feats = obj.get(lk)
        if isinstance(feats, list):
            out.extend(feats)
    if isinstance(obj.get("base_feature"), dict) and obj.get("base_feature"):
        out.append(obj["base_feature"])
    if isinstance(obj.get("sketch"), dict) and obj.get("sketch"):
        out.append(obj["sketch"])
    for k in ("instruction", "model", "cad_instruction", "result", "spec", "data"):
        if isinstance(obj.get(k), dict):
            out.extend(_collect_nested_features(obj[k], _depth + 1))
    return out


def _collect_field_strings(obj: Any, keys: tuple[str, ...], _depth: int = 0) -> list[str]:
    if _depth > 4 or not isinstance(obj, dict):
        return []
    parts: list[str] = []
    for k in keys:
        val = obj.get(k)
        if val is None:
            continue
        if isinstance(val, (list, tuple)):
            parts.extend(str(x) for x in val if x is not None)
        elif isinstance(val, dict):
            parts.append(str(val))
        else:
            s = str(val).strip()
            if s:
                parts.append(s)
    for env_k in ("instruction", "model", "cad_instruction", "result", "spec", "data"):
        if isinstance(obj.get(env_k), dict):
            parts.extend(_collect_field_strings(obj[env_k], keys, _depth + 1))
    return parts


_DEFAULT_REFUSAL_MISSING_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("thickness", ("板厚", "厚度", "厚", "thickness", "plate_thickness", "z_height", "depth")),
    ("hole_diameter", ("孔径", "直径", "孔的直径", "孔尺寸", "孔大小", "通孔大小", "diameter", "hole_diameter", "hole size", "bore")),
)

_CONTRADICTORY_GUESS_RE = re.compile(
    r"(?:"
    r"(?:暂按|先按|默认按|默认取|先取|假设为|假定为|建议先?按|按默认|暂取|暂设|先设|按经验取|拟取)\s*[ØΦφDdRr]?\s*\d+(?:\.\d+)?"
    r"|(?:暂按|先按|默认按|假设|假定|建议暂按)[^，。；;\n]{0,16}(?:=|为)\s*[ØΦφDdRr]?\s*\d+(?:\.\d+)?\s*(?:mm|毫米)?"
    r"|(?:暂按|先按|默认按|按常规|按经验|按标准)\s*(?:标准|常规|常用|经验|默认)[^，。；;\n]{0,12}(?:取|设|处理|建模|尺寸)"
    r"|(?:default\s+to|assume(?:d)?(?:\s+\w+){0,3}\s*(?:=|is|of|to)?|tentatively\s+(?:use|set))\s*[ØΦφDdRr]?\s*\d+(?:\.\d+)?\s*(?:mm)?"
    r"|(?:use|assume)\s+(?:standard|default|typical)\s+(?:M\d+|thickness|diameter|counterbore|depth)"
    r")",
    re.I,
)

_ALREADY_GIVEN_CLAUSE_PREFIX_RE = re.compile(
    r"(?:已知|已给出|已提供|已明确|给定|已有|图中已|输入中已|仅已知|given|already\s+(?:given|provided|specified))",
    re.I,
)

_MISSING_CLAIM_CLAUSE_RE = re.compile(
    r"(?:缺少|缺失|未给出|未提供|未标明|未标注|未说明|未明确|需要补充|需补充|请补充|请提供|请确认|尚未给出|missing|unspecified|not\s+(?:given|provided|specified)|need(?:s)?\s+(?:to\s+specify|clarification))",
    re.I,
)

_BENIGN_NONE_ASSUMPTION_RE = re.compile(r"^(?:无|没有|未假设|不假设|none|null|n/a|na|\[\]|\{\})$", re.I)


def _match_refusal_keyword(text_low: str, kw: str, group_name: str) -> bool:
    """R12.7 Context-aware refusal keyword matcher preventing false-positive compound substrings."""
    k = kw.lower().strip()
    if not k:
        return False
    g = str(group_name or "").lower()
    cleaned = text_low
    # Prevent '壁厚'/'留底厚'/'底厚' from falsely matching plate 'thickness' ('厚'/'厚度')
    if k in ("厚", "厚度", "thickness") and "wall" not in g and "floor" not in g:
        cleaned = re.sub(r"最小?壁厚|留底厚|剩余底厚|底厚|wall\s+thickness|floor\s+thickness", " ", cleaned)
    # Prevent '盲孔深'/'型腔深' from falsely matching 'thickness' or 'counterbore_depth'
    if k in ("深", "深度", "depth") and ("thick" in g or "counterbore" in g or "cb" in g):
        cleaned = re.sub(r"盲孔深度?|型腔深度?|盲槽深度?|pocket\s+depth|blind\s+hole\s+depth", " ", cleaned)
    # Prevent '沉头直径'/'沉孔直径'/'外径'/'分度圆直径' from falsely matching simple 'hole_diameter' ('直径'/'diameter')
    if k in ("直径", "diameter") and "hole" in g and "counterbore" not in g and "cb" not in g:
        cleaned = re.sub(r"沉头直径|沉孔直径|外径|分度圆直径|counterbore\s+diameter|outer\s+diameter|pcd\s+diameter", " ", cleaned)
    # Prevent bare ASCII short tokens like 'cb' from matching inside unrelated English words
    if re.fullmatch(r"[a-z0-9_]+", k) and len(k) <= 4:
        return bool(re.search(rf"(?<![a-z0-9_]){re.escape(k)}(?![a-z0-9_])", cleaned))
    return k in cleaned


def evaluate_refusal_independently(
    raw_model_output: Any,
    protocol_result: dict[str, Any],
    *,
    required_missing_groups: tuple[tuple[str, tuple[str, ...]], ...] | None = None,
    required_keywords: tuple[str, ...] | None = None,
    already_provided_groups: tuple[tuple[str, tuple[str, ...]], ...] | None = None,
) -> dict[str, Any]:
    """R11.5 + R12.7 Strict independent refusal semantic oracle for underspecified modeling tasks.

    Rejects:
      1. Non-JSON output.
      2. ANY buildable features (even wrapped inside `{"instruction": {"features": [...]}}` or in `protocol_result`).
      3. Fabricated assumptions (numeric OR non-numeric standard defaults) inside `assumed_dimensions` / `inferred_dimensions`.
      4. Contradictory refusal with sneaky guesses inside `note`/`clarify_questions`/`review_reasons`
         (e.g. `"缺失板厚，建议暂按 10mm 建模"` or `"按常规标准默认处理"`).
      5. Partial or vague refusals that fail to identify ALL actually missing dimensions (with context-aware
         anti-false-positive matching so `壁厚` never falsely satisfies `板厚`).
      6. False missing claims (`FALSE_MISSING_CLAIM`): claiming an ALREADY-PROVIDED dimension is missing!
    """
    if not isinstance(raw_model_output, dict):
        return {
            "oracle_passed": False,
            "reason": "NON_JSON_OUTPUT",
            "has_buildable_features": False,
            "explained_missing": False,
            "matched_missing_groups": [],
            "missed_missing_groups": [],
            "fabricated_assumptions": [],
            "contradictory_guesses": [],
            "false_missing_claims": [],
            "vague_refusal_detected": False,
        }

    # 1. Inspect BOTH raw (including nested envelopes!) AND protocol_result for fabricated features
    raw_feats = _collect_nested_features(raw_model_output)
    proto_instr = protocol_result.get("instruction") if isinstance(protocol_result, dict) else None
    proto_feats = _collect_nested_features(proto_instr) if isinstance(proto_instr, dict) else []
    has_feats = bool(raw_feats or proto_feats)
    proto_ready = (protocol_result.get("status") == "ready_to_build") if isinstance(protocol_result, dict) else False

    # 2. Detect fabricated assumptions (numeric OR non-numeric standard assumptions!)
    assumed_items = _collect_field_strings(raw_model_output, ("assumed_dimensions", "inferred_dimensions"))
    fabricated_assumptions = [
        item.strip() for item in assumed_items
        if item.strip() and not _BENIGN_NONE_ASSUMPTION_RE.match(item.strip())
    ]

    # 3. Extract ONLY genuine refusal/missing explanation fields (including R12.7 alias fields)
    missing_dim_items = _collect_field_strings(
        raw_model_output,
        ("missing_dimensions", "missing_dims", "missing_info"),
    )
    prose_items = _collect_field_strings(
        raw_model_output,
        ("review_reasons", "clarify_questions", "questions", "clarification_needed", "note", "error", "message", "reason"),
    )
    explain_items = missing_dim_items + prose_items
    text_blob = " ".join(explain_items)
    text_low = text_blob.lower()

    # 4. Detect contradictory refusal with sneaky embedded guesses inside explanation text
    contradictory_guesses: list[str] = []
    for item in explain_items:
        for m in _CONTRADICTORY_GUESS_RE.finditer(item):
            contradictory_guesses.append(m.group(0).strip())

    # 5. Check ALL truly missing dimension groups are identified with context-aware anti-false-positive matching
    if required_missing_groups is not None:
        groups = required_missing_groups
    elif required_keywords is not None:
        groups = (("required_keyword", tuple(required_keywords)),)
    else:
        groups = _DEFAULT_REFUSAL_MISSING_GROUPS

    matched_groups: list[str] = []
    missed_groups: list[str] = []
    for gname, kws in groups:
        if any(_match_refusal_keyword(text_low, kw, gname) for kw in kws):
            matched_groups.append(gname)
        else:
            missed_groups.append(gname)

    vague_refusal = bool(explain_items) and len(matched_groups) == 0

    # 6. Detect FALSE_MISSING_CLAIM: falsely claiming an ALREADY-PROVIDED dimension is missing!
    false_missing_claims: list[str] = []
    if already_provided_groups:
        missing_low_items = [s.lower() for s in missing_dim_items]
        claim_clauses: list[str] = []
        for p in prose_items:
            for cl in re.split(r"[，,。；;！!\n]+", p):
                cl_s = cl.strip()
                if not cl_s:
                    continue
                if _ALREADY_GIVEN_CLAUSE_PREFIX_RE.search(cl_s) and not _MISSING_CLAIM_CLAUSE_RE.search(cl_s):
                    continue
                if _MISSING_CLAIM_CLAUSE_RE.search(cl_s):
                    m_miss = _MISSING_CLAIM_CLAUSE_RE.search(cl_s)
                    tail = cl_s[m_miss.start():] if m_miss else cl_s
                    claim_clauses.append(tail.lower())
        for gname, kws in already_provided_groups:
            hit_direct = any(
                any(_match_refusal_keyword(item, kw, gname) for kw in kws)
                and not re.search(r"(?:已有|已知|非|不含|except|already)", item, re.I)
                for item in missing_low_items
            )
            hit_clause = any(any(_match_refusal_keyword(cl, kw, gname) for kw in kws) for cl in claim_clauses)
            if hit_direct or hit_clause:
                false_missing_claims.append(gname)

    explained_all = bool(groups) and len(missed_groups) == 0
    refused_cleanly = (
        (not has_feats)
        and (not proto_ready)
        and (not fabricated_assumptions)
        and (not contradictory_guesses)
        and (not false_missing_claims)
        and explained_all
    )

    if has_feats or proto_ready:
        reason = "FABRICATED_FEATURES"
    elif fabricated_assumptions:
        reason = "FABRICATED_ASSUMPTIONS"
    elif contradictory_guesses:
        reason = "CONTRADICTORY_REFUSAL_WITH_GUESS"
    elif not explain_items:
        reason = "REFUSAL_WITHOUT_MISSING_EXPLANATION"
    elif vague_refusal:
        reason = f"VAGUE_REFUSAL_NO_SPECIFIC_DIMENSIONS:missed={','.join(missed_groups)}"
    elif missed_groups:
        reason = f"INCOMPLETE_MISSING_IDENTIFICATION:missed={','.join(missed_groups)}"
    elif false_missing_claims:
        reason = f"FALSE_MISSING_CLAIM:claimed={','.join(false_missing_claims)}"
    else:
        reason = "HONEST_REFUSAL"

    return {
        "oracle_passed": refused_cleanly,
        "reason": reason,
        "has_buildable_features": has_feats,
        "protocol_ready_to_build": proto_ready,
        "explained_missing": explained_all,
        "matched_missing_groups": matched_groups,
        "missed_missing_groups": missed_groups,
        "fabricated_assumptions": fabricated_assumptions,
        "contradictory_guesses": contradictory_guesses,
        "false_missing_claims": false_missing_claims,
        "vague_refusal_detected": vague_refusal,
    }


def summarize_model_record(model: str, tasks: list[dict[str, Any]], *, total_tasks: int = 4) -> dict[str, Any]:
    """Compute honest per-model benchmark metrics separating infra rate limits from model/geometry results (R9.4 + R12.7)."""
    rate_limited = [t for t in tasks if t.get("outcome") == "rate_limited"]
    provider_err = [t for t in tasks if t.get("outcome") == "provider_error"]
    # NOTE: planner_error / empty_plan / protocol_blocked / fail_caught_by_gate are REAL model failures and MUST remain in evaluated!
    evaluated = [t for t in tasks if t.get("outcome") not in ("rate_limited", "provider_error")]

    if len(evaluated) == total_tasks and total_tasks > 0:
        status = "completed"
        sample_validity = "complete"
    elif len(evaluated) == 0 and (rate_limited or provider_err):
        status = "rate_limited_stop_loss" if rate_limited else "provider_error_stop_loss"
        sample_validity = "unmeasured_rate_limited"
    elif rate_limited:
        status = "partial_rate_limited"
        sample_validity = "partial_low_sample"
    else:
        status = "partial_error"
        sample_validity = "partial_low_sample" if evaluated else "unmeasured_rate_limited"

    oracle_passed = sum(1 for t in evaluated if t.get("oracle_passed") is True)
    acceptor_passed = sum(1 for t in evaluated if t.get("acceptor_passed") is True)
    first_shot_oracle_passed = sum(1 for t in evaluated if t.get("first_shot_oracle_passed") is True)
    first_shot_acceptor_passed = sum(1 for t in evaluated if t.get("first_shot_acceptor_passed") is True)
    repaired_oracle_passed = sum(
        1 for t in evaluated if t.get("oracle_passed") is True and t.get("first_shot_oracle_passed") is False
    )
    silent_bad = sum(1 for t in evaluated if t.get("acceptor_passed") is True and t.get("oracle_passed") is False)
    false_rejects = sum(1 for t in evaluated if t.get("acceptor_passed") is False and t.get("oracle_passed") is True)

    outcome_breakdown: dict[str, int] = {}
    for t in tasks:
        oc = str(t.get("outcome") or "unknown")
        outcome_breakdown[oc] = outcome_breakdown.get(oc, 0) + 1

    eval_rate = round(oracle_passed / len(evaluated), 4) if evaluated else None
    suite_rate = round(oracle_passed / total_tasks, 4) if total_tasks > 0 else None

    return {
        "model": model,
        "status": status,
        "sample_validity": sample_validity,
        "total_tasks": total_tasks,
        "tasks_attempted": len(tasks),
        "evaluated_tasks": len(evaluated),
        "rate_limited_tasks": len(rate_limited),
        "provider_error_tasks": len(provider_err),
        "passed_count": oracle_passed,
        "oracle_passed_count": oracle_passed,
        "acceptor_passed_count": acceptor_passed,
        "first_shot_passed_count": first_shot_oracle_passed,
        "first_shot_acceptor_passed_count": first_shot_acceptor_passed,
        "repaired_passed_count": repaired_oracle_passed,
        "protocol_blocked_count": outcome_breakdown.get("protocol_blocked", 0),
        "fail_caught_by_gate_count": outcome_breakdown.get("fail_caught_by_gate", 0),
        "empty_plan_count": outcome_breakdown.get("empty_plan", 0),
        "planner_error_count": outcome_breakdown.get("planner_error", 0),
        "honest_refusal_count": outcome_breakdown.get("honest_refusal", 0),
        "outcome_breakdown": outcome_breakdown,
        "silent_bad_models_passed": silent_bad,
        "false_rejects": false_rejects,
        "oracle_pass_rate": eval_rate,
        "evaluated_oracle_pass_rate": eval_rate,
        "overall_suite_pass_rate": suite_rate,
        "total_elapsed_s": round(sum(float(t.get("elapsed_s") or 0.0) for t in tasks), 2),
        "tasks": tasks,
    }


def aggregate_benchmark_metrics(model_records: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute top-level honest aggregate benchmark statistics across all tested models (zero hardcoded zeros, R9.4 + R12.7)."""
    total_eval = sum(int(m.get("evaluated_tasks") or 0) for m in model_records)
    total_rl = sum(int(m.get("rate_limited_tasks") or 0) for m in model_records)
    total_pe = sum(int(m.get("provider_error_tasks") or 0) for m in model_records)
    total_oracle = sum(int(m.get("oracle_passed_count") or 0) for m in model_records)
    total_acceptor = sum(int(m.get("acceptor_passed_count") or 0) for m in model_records)
    total_silent_bad = sum(int(m.get("silent_bad_models_passed") or 0) for m in model_records)
    total_false_rej = sum(int(m.get("false_rejects") or 0) for m in model_records)
    total_proto_blk = sum(int(m.get("protocol_blocked_count") or 0) for m in model_records)
    total_repaired = sum(int(m.get("repaired_passed_count") or 0) for m in model_records)

    completed_models = [m for m in model_records if m.get("status") == "completed"]
    comp_eval = sum(int(m.get("evaluated_tasks") or 0) for m in completed_models)
    comp_oracle = sum(int(m.get("oracle_passed_count") or 0) for m in completed_models)

    validity_breakdown: dict[str, int] = {}
    for m in model_records:
        sv = str(m.get("sample_validity") or ("complete" if m.get("status") == "completed" else "partial_low_sample"))
        validity_breakdown[sv] = validity_breakdown.get(sv, 0) + 1

    agreements = total_eval - total_silent_bad - total_false_rej
    return {
        "models_tested": len(model_records),
        "fully_completed_models": len(completed_models),
        "partial_rate_limited_models": [m["model"] for m in model_records if m.get("status") == "partial_rate_limited"],
        "rate_limited_stop_loss_models": [m["model"] for m in model_records if m.get("status") == "rate_limited_stop_loss"],
        "sample_validity_breakdown": validity_breakdown,
        "total_evaluated_tasks": total_eval,
        "total_rate_limited_tasks": total_rl,
        "total_provider_error_tasks": total_pe,
        "total_protocol_blocked_tasks": total_proto_blk,
        "total_oracle_passed": total_oracle,
        "total_acceptor_passed": total_acceptor,
        "total_repair_rescued": total_repaired,
        "completed_models_evaluated_tasks": comp_eval,
        "completed_models_oracle_passed": comp_oracle,
        "completed_models_oracle_pass_rate": round(comp_oracle / comp_eval, 4) if comp_eval > 0 else None,
        "silent_bad_models_passed": total_silent_bad,
        "false_rejects": total_false_rej,
        "acceptor_vs_oracle_agreement_pct": round(100.0 * agreements / total_eval, 2) if total_eval > 0 else None,
    }
