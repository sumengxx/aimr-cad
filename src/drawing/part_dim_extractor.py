# -*- coding: utf-8 -*-
"""B-rep Geometry-Driven Part Classifier, Shop-Floor Dimension Extractor & Drawing Completeness Auditor.

Extracted from `gdt_engine.py` (P2 modular architecture):
  - Classifies part manufacturing archetype from real STEP B-rep geometry (`classify_part_geometry`)
    rather than part-name guesses.
  - Extracts shop-floor hole arrays, counterbores, pockets, shaft steps, B-rep fillets/chamfers,
    and thread callouts grouped by independent machining face and tolerance signature
    (`extract_manufacturing_dimensions`).
  - Audits drawing dimension completeness, equal-pitch honesty, multi-face separation,
    and tolerance precision consistency (`audit_production_drawing_completeness`).

Zero SolidWorks COM calls (`sw_solver_calls = 0`).
"""

from __future__ import annotations

import math
import re
from typing import Any

try:
    from drawing.gb_tolerance_standards import (
        _fmt_num,
        format_dimension_with_tolerance,
        match_feature_tolerance,
        resolve_dimension_precision_policy,
    )
except ImportError:
    from src.drawing.gb_tolerance_standards import (
        _fmt_num,
        format_dimension_with_tolerance,
        match_feature_tolerance,
        resolve_dimension_precision_policy,
    )


def _cluster_coords(vals: list[float], tol: float = 0.08) -> list[float]:
    if not vals:
        return []
    ordered = sorted(float(v) for v in vals)
    groups: list[list[float]] = [[ordered[0]]]
    for v in ordered[1:]:
        if abs(v - groups[-1][-1]) <= tol:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [round(sum(g) / len(g), 3) for g in groups]



def _extract_holes_from_instruction(instruction: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Fallback hole extractor when no STEP B-rep measurement is available."""
    if not isinstance(instruction, dict):
        return []
    feats = instruction.get("features") if isinstance(instruction.get("features"), list) else []
    holes: list[dict[str, Any]] = []
    for f in feats:
        if not isinstance(f, dict) or str(f.get("op") or "").lower() != "hole":
            continue
        dia = f.get("diameter")
        if not isinstance(dia, (int, float)) or float(dia) <= 0:
            continue
        positions = f.get("positions") if isinstance(f.get("positions"), list) else [[0.0, 0.0]]
        plane = str(f.get("plane") or "front").lower()
        ax = {"front": "z", "top": "y", "right": "x"}.get(plane, "z")
        is_thru = bool(f.get("through", True))
        dep = None if is_thru else (float(f["depth"]) if isinstance(f.get("depth"), (int, float)) else None)
        cb = None
        if str(f.get("type") or "").lower() == "counterbore" and isinstance(f.get("cb_diameter"), (int, float)):
            cb = {
                "cb_diameter_mm": round(float(f["cb_diameter"]), 3),
                "cb_depth_mm": round(float(f.get("cb_depth") or 0.0), 3),
            }
        for pt in positions:
            if isinstance(pt, (list, tuple)) and len(pt) == 2:
                holes.append({
                    "axis": ax,
                    "center_2d_mm": [round(float(pt[0]), 3), round(float(pt[1]), 3)],
                    "diameter_mm": round(float(dia), 3),
                    "is_through": is_thru,
                    "depth_mm": round(dep, 3) if dep is not None else None,
                    "counterbore": cb,
                })
    return holes


_FACE_CODE_MAP: dict[tuple[str, str], tuple[str, str, str]] = {
    ("z", "max"): ("TOP_+Z", "顶面 (+Z)", "顶面+Z"),
    ("z", "min"): ("BOTTOM_-Z", "底面 (-Z)", "底面-Z"),
    ("x", "max"): ("RIGHT_+X", "右侧面 (+X)", "右侧+X"),
    ("x", "min"): ("LEFT_-X", "左侧面 (-X)", "左侧-X"),
    ("y", "max"): ("BACK_+Y", "背面 (+Y)", "背面+Y"),
    ("y", "min"): ("FRONT_-Y", "正面 (-Y)", "正面-Y"),
}


def _resolve_machining_face(ax: str, entry_side: str, is_through: bool, cb_entry_side: str = "") -> tuple[str, str, str]:
    """Return (face_code, face_zh_full, face_badge) separating front/back & multi-direction setups (R11.4)."""
    eff = cb_entry_side if cb_entry_side in ("max", "min") else (entry_side if entry_side in ("max", "min") else "")
    if eff and (ax, eff) in _FACE_CODE_MAP:
        return _FACE_CODE_MAP[(ax, eff)]
    if is_through:
        return (f"THROUGH_{ax.upper()}", f"{ax.upper()}轴贯通", f"{ax.upper()}通")
    return (f"FACE_{ax.upper()}", f"{ax.upper()}轴加工面", f"{ax.upper()}向")


def classify_part_geometry(
    step_measurement: dict[str, Any] | None,
    *,
    instruction: dict[str, Any] | None = None,
    bbox_mm: list[float] | tuple[float, float, float] | None = None,
    part_name: str = "",
) -> dict[str, Any]:
    """R12.4 Real 3D B-rep geometry-driven part classification (replaces brittle part-name substring heuristics).

    Priority:
      1. Explicit process-specific ops in `instruction` (`sheet_metal_base`, `shaft_undercut`).
      2. Real measured 3D B-rep geometry (`step_measurement`): coaxial revolved bosses/bores, aspect ratio,
         multi-axis holes/pockets, solid fill ratio & wall gauge.
      3. Non-COM `instruction` feature geometry fallback when STEP measurement is unavailable.
      4. Legacy `part_name` keyword fallback ONLY when neither STEP nor instruction geometry exists.
    """
    instr = instruction if isinstance(instruction, dict) else {}
    feats = [f for f in (instr.get("features") or []) if isinstance(f, dict)]
    meas = step_measurement if isinstance(step_measurement, dict) and step_measurement.get("ok") else None

    # 1. Explicit manufacturing process primitives always disambiguate bent sheet metal & undercut shafts
    if any(f.get("op") == "sheet_metal_base" for f in feats):
        return {
            "part_type": "sheet_metal",
            "subtype": "bent_sheet_metal",
            "basis": "instruction_process_op",
            "confidence": "high",
            "metrics": {"sheet_metal_op": True},
        }
    if any(f.get("op") == "shaft_undercut" for f in feats):
        return {
            "part_type": "shaft",
            "subtype": "stepped_shaft_undercut",
            "basis": "instruction_process_op",
            "confidence": "high",
            "metrics": {"shaft_undercut_op": True},
        }

    # 2. Authoritative 3D B-rep geometry classification
    if meas is not None:
        dims = [float(x) for x in (meas.get("dims_mm") or bbox_mm or [100.0, 60.0, 40.0])[:3]]
        dx, dy, dz = dims[0], dims[1], dims[2]
        bbox_vol = max(dx * dy * dz, 1e-6)
        vol = float(meas.get("volume_mm3") or 0.0)
        fill_ratio = round(vol / bbox_vol, 4) if vol > 0 else 1.0
        bosses = [b for b in (meas.get("bosses") or []) if isinstance(b, dict) and b.get("axis") in ("x", "y", "z")]
        holes = [h for h in (meas.get("holes") or []) if isinstance(h, dict) and h.get("axis") in ("x", "y", "z")]
        pockets = [p for p in (meas.get("pockets") or []) if isinstance(p, dict)]
        enclosed_pockets = [p for p in pockets if float(p.get("min_side_wall_mm") or 0.0) > 0.05]
        open_shelves = [p for p in pockets if float(p.get("min_side_wall_mm") or 0.0) <= 0.05]
        ax_idx_map = {"x": 0, "y": 1, "z": 2}
        perp_idx_map = {"x": (1, 2), "y": (0, 2), "z": (0, 1)}

        # 2a. Check coaxial external cylindrical dominance (shaft vs hollow_shaft vs gear_hub/flange)
        if bosses:
            clusters: list[dict[str, Any]] = []
            for b in bosses:
                b_ax = str(b["axis"])
                bc = b.get("center_2d_mm") or [0.0, 0.0]
                placed = False
                for cl in clusters:
                    if cl["axis"] == b_ax and math.hypot(cl["center"][0] - bc[0], cl["center"][1] - bc[1]) <= 0.35:
                        cl["bosses"].append(b)
                        placed = True
                        break
                if not placed:
                    clusters.append({"axis": b_ax, "center": [float(bc[0]), float(bc[1])], "bosses": [b]})

            best_cl = max(
                clusters,
                key=lambda cl: sum(float(b.get("diameter_mm") or 0.0) * float(b.get("depth_mm") or 0.0) for b in cl["bosses"]),
            )
            dom_ax = best_cl["axis"]
            ai = ax_idx_map[dom_ax]
            u_i, v_i = perp_idx_map[dom_ax]
            ax_len = dims[ai]
            t1, t2 = dims[u_i], dims[v_i]
            coax_bosses = sorted(best_cl["bosses"], key=lambda b: float((b.get("span_mm") or [0.0])[0]))
            max_d = max(float(b.get("diameter_mm") or 0.0) for b in coax_bosses)
            # Compute merged axial interval covered by coaxial bosses
            spans = sorted(
                [(float(b["span_mm"][0]), float(b["span_mm"][1])) for b in coax_bosses if isinstance(b.get("span_mm"), list) and len(b["span_mm"]) == 2]
            )
            merged_cov = 0.0
            if spans:
                cur_lo, cur_hi = spans[0]
                for slo, shi in spans[1:]:
                    if slo <= cur_hi + 0.2:
                        cur_hi = max(cur_hi, shi)
                    else:
                        merged_cov += max(0.0, cur_hi - cur_lo)
                        cur_lo, cur_hi = slo, shi
                merged_cov += max(0.0, cur_hi - cur_lo)
            cov_ratio = merged_cov / max(ax_len, 1e-6)
            transverse_matches = (
                abs(t1 - max_d) <= max(2.0, 0.08 * max_d)
                and abs(t2 - max_d) <= max(2.0, 0.08 * max_d)
            )
            if transverse_matches and cov_ratio >= 0.60:
                coax_holes = [
                    h for h in holes
                    if h["axis"] == dom_ax
                    and isinstance(h.get("center_2d_mm"), list)
                    and math.hypot(h["center_2d_mm"][0] - best_cl["center"][0], h["center_2d_mm"][1] - best_cl["center"][1]) <= 0.35
                ]
                off_axis_holes = [
                    h for h in holes
                    if h["axis"] == dom_ax and h not in coax_holes
                ]
                has_pcd = False
                if len(off_axis_holes) >= 3:
                    rads = [math.hypot(h["center_2d_mm"][0] - best_cl["center"][0], h["center_2d_mm"][1] - best_cl["center"][1]) for h in off_axis_holes]
                    has_pcd = max(rads) > 1.0 and (max(rads) - min(rads)) <= 0.3
                aspect_ld = round(ax_len / max(max_d, 1e-6), 3)
                step_dias = sorted({round(float(b["diameter_mm"]), 2) for b in coax_bosses})
                bore_d = round(min(float(h["diameter_mm"]) for h in coax_holes), 3) if coax_holes else None
                metrics = {
                    "primary_axis": dom_ax,
                    "step_count": len(coax_bosses),
                    "distinct_step_diameters_mm": step_dias,
                    "max_outer_diameter_mm": round(max_d, 3),
                    "axial_length_mm": round(ax_len, 3),
                    "aspect_ratio_ld": aspect_ld,
                    "axial_coverage_ratio": round(cov_ratio, 3),
                    "coaxial_bore_diameter_mm": bore_d,
                    "has_pcd_bolt_circle": has_pcd,
                    "fill_ratio": fill_ratio,
                }
                if (len(coax_bosses) >= 2 and (aspect_ld >= 0.85 or not has_pcd)) or (aspect_ld >= 1.15 and not has_pcd):
                    subtype = (
                        "hollow_stepped_shaft" if (bore_d is not None and len(coax_bosses) >= 2)
                        else ("stepped_shaft" if len(coax_bosses) >= 2 else ("hollow_shaft" if bore_d is not None else "cylindrical_shaft"))
                    )
                    return {
                        "part_type": "shaft",
                        "subtype": subtype,
                        "basis": "brep_geometry",
                        "confidence": "high",
                        "metrics": metrics,
                    }
                return {
                    "part_type": "gear_hub",
                    "subtype": "flange_hub" if has_pcd else "disc_hub",
                    "basis": "brep_geometry",
                    "confidence": "high",
                    "metrics": metrics,
                }

        # 2b. Check genuine thin-wall sheet-metal geometry (NEVER confuse thick-wall CNC brackets!)
        min_dim = min(dims)
        max_dim = max(dims)
        has_counterbore = False
        for i_h, ha in enumerate(holes):
            for hb in holes[i_h + 1:]:
                if ha["axis"] == hb["axis"] and abs(ha["diameter_mm"] - hb["diameter_mm"]) > 0.15:
                    if math.hypot(ha["center_2d_mm"][0] - hb["center_2d_mm"][0], ha["center_2d_mm"][1] - hb["center_2d_mm"][1]) <= 0.08:
                        has_counterbore = True
        has_blind_hole = any(not h.get("is_through") for h in holes)
        shelf_floors = [float(p.get("floor_thickness_mm") or 0.0) for p in open_shelves if float(p.get("floor_thickness_mm") or 0.0) > 0.1]
        min_shelf_wall = min(shelf_floors) if shelf_floors else None
        if not enclosed_pockets and not has_counterbore and not has_blind_hole:
            is_flat_sheet = min_dim <= 4.0 and (max_dim / max(min_dim, 0.1)) >= 12.0
            is_bent_sheet = (
                min_shelf_wall is not None
                and min_shelf_wall <= 4.5
                and fill_ratio <= 0.35
                and (max_dim / max(min_shelf_wall, 0.1)) >= 12.0
            )
            if is_flat_sheet or is_bent_sheet:
                return {
                    "part_type": "sheet_metal",
                    "subtype": "bent_sheet_metal" if is_bent_sheet else "flat_sheet_metal",
                    "basis": "brep_geometry",
                    "confidence": "medium",
                    "metrics": {
                        "min_dim_mm": round(min_dim, 3),
                        "max_dim_mm": round(max_dim, 3),
                        "min_wall_mm": round(min_shelf_wall, 3) if min_shelf_wall is not None else round(min_dim, 3),
                        "fill_ratio": fill_ratio,
                    },
                }

        # 2c. Multi-axis machined bracket / L-bracket / stepped housing vs prismatic plate
        hole_axes = sorted({str(h["axis"]) for h in holes})
        pocket_axes = sorted({str(p.get("axis") or "") for p in enclosed_pockets if p.get("axis") in ("x", "y", "z")})
        feature_axes = sorted(set(hole_axes) | set(pocket_axes))
        is_thick_bracket = bool(open_shelves and fill_ratio < 0.72 and (min_shelf_wall is None or min_shelf_wall > 4.5))
        if len(feature_axes) >= 2 or is_thick_bracket:
            return {
                "part_type": "bracket_housing",
                "subtype": "machined_l_bracket" if is_thick_bracket else "multi_axis_housing",
                "basis": "brep_geometry",
                "confidence": "high",
                "metrics": {
                    "feature_axes": feature_axes,
                    "open_shelf_count": len(open_shelves),
                    "enclosed_pocket_count": len(enclosed_pockets),
                    "min_wall_mm": round(min_shelf_wall, 3) if min_shelf_wall is not None else None,
                    "fill_ratio": fill_ratio,
                },
            }

        return {
            "part_type": "housing_plate",
            "subtype": "prismatic_plate",
            "basis": "brep_geometry",
            "confidence": "high",
            "metrics": {
                "feature_axes": feature_axes,
                "hole_count": len(holes),
                "enclosed_pocket_count": len(enclosed_pockets),
                "fill_ratio": fill_ratio,
            },
        }

    # 3. Non-COM instruction geometry fallback (when no STEP file was measured)
    if feats:
        if any(f.get("op") in ("revolve", "cut_revolve") for f in feats):
            return {
                "part_type": "shaft",
                "subtype": "revolved_part",
                "basis": "instruction_geometry",
                "confidence": "medium",
                "metrics": {"has_revolve": True},
            }
        add_feats = [f for f in feats if f.get("op") == "extrude"]
        if add_feats and all((f.get("profile") or {}).get("kind") == "circle" for f in add_feats):
            return {
                "part_type": "shaft" if len(add_feats) >= 2 else "gear_hub",
                "subtype": "coaxial_extrude_shaft" if len(add_feats) >= 2 else "cylindrical_disc",
                "basis": "instruction_geometry",
                "confidence": "medium",
                "metrics": {"circle_extrude_count": len(add_feats)},
            }
        planes_used = {str(f.get("plane") or "front").lower() for f in feats if f.get("plane")}
        if len(planes_used) >= 2:
            return {
                "part_type": "bracket_housing",
                "subtype": "multi_plane_bracket",
                "basis": "instruction_geometry",
                "confidence": "medium",
                "metrics": {"planes": sorted(planes_used)},
            }
        return {
            "part_type": "housing_plate",
            "subtype": "prismatic_plate",
            "basis": "instruction_geometry",
            "confidence": "medium",
            "metrics": {"feature_count": len(feats)},
        }

    # 4. Last-resort part-name keyword fallback (ONLY when no STEP and no instruction exist)
    p_low = str(part_name or "").lower()
    if "钣金" in str(part_name or "") or "sm_" in p_low or "sheet" in p_low:
        return {"part_type": "sheet_metal", "subtype": "name_hint", "basis": "name_fallback", "confidence": "low", "metrics": {}}
    if "shaft" in p_low or "轴" in str(part_name or ""):
        return {"part_type": "shaft", "subtype": "name_hint", "basis": "name_fallback", "confidence": "low", "metrics": {}}
    if "gear" in p_low or "轮" in str(part_name or "") or "hub" in p_low:
        return {"part_type": "gear_hub", "subtype": "name_hint", "basis": "name_fallback", "confidence": "low", "metrics": {}}
    if "bracket" in p_low or "支座" in str(part_name or "") or "支架" in str(part_name or ""):
        return {"part_type": "bracket_housing", "subtype": "name_hint", "basis": "name_fallback", "confidence": "low", "metrics": {}}
    return {"part_type": "housing_plate", "subtype": "default_fallback", "basis": "name_fallback", "confidence": "low", "metrics": {}}


def extract_manufacturing_dimensions(
    step_measurement: dict[str, Any] | None,
    instruction: dict[str, Any] | None = None,
    bbox_mm: list[float] | tuple[float, float, float] | None = None,
    *,
    precision_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """R9.2 + R10.2 + R11.3 + R11.4 Extract shop-floor hole/pocket/step dims with independent face grouping & tolerance linkage."""
    meas = step_measurement if isinstance(step_measurement, dict) and step_measurement.get("ok") else None
    bounds = meas.get("bounds_mm") if (meas and isinstance(meas.get("bounds_mm"), list) and len(meas["bounds_mm"]) == 6) else None
    dims = list(meas["dims_mm"]) if (meas and isinstance(meas.get("dims_mm"), list) and len(meas["dims_mm"]) == 3) else (
        [round(float(x), 3) for x in bbox_mm[:3]] if bbox_mm else [100.0, 60.0, 40.0]
    )
    if bounds is None:
        bounds = [0.0, 0.0, 0.0, dims[0], dims[1], dims[2]]

    def _fval(
        v: float,
        *,
        target: str = "",
        prefix: str = "",
        is_dia: bool = False,
        tol_spec: dict[str, Any] | None = None,
        skip_feature_lookup: bool = False,
    ) -> str:
        if precision_policy is not None:
            return format_dimension_with_tolerance(
                v,
                precision_policy,
                target=target,
                prefix=prefix,
                is_diameter=is_dia,
                tolerance_spec=tol_spec,
                skip_feature_lookup=skip_feature_lookup,
            )
        return f"{prefix}{_fmt_num(v)}"

    # Pair coaxial counterbore cylinders from measured STEP holes (smaller dia = primary bore, larger = counterbore)
    logical_holes: list[dict[str, Any]] = []
    if meas is not None:
        raw_holes = list(meas.get("holes") or [])
        consumed: set[int] = set()
        by_axis_order = sorted(enumerate(raw_holes), key=lambda pair: float(pair[1].get("diameter_mm") or 0.0))
        for idx, h in by_axis_order:
            if idx in consumed or "center_2d_mm" not in h:
                continue
            consumed.add(idx)
            cb = None
            for j, cand in enumerate(raw_holes):
                if j in consumed or cand.get("axis") != h.get("axis") or "center_2d_mm" not in cand:
                    continue
                if float(cand.get("diameter_mm") or 0.0) <= float(h.get("diameter_mm") or 0.0) + 0.15:
                    continue
                if not cand.get("is_counterbore_step", True):
                    continue
                if math.hypot(
                    cand["center_2d_mm"][0] - h["center_2d_mm"][0],
                    cand["center_2d_mm"][1] - h["center_2d_mm"][1],
                ) <= 0.08:
                    consumed.add(j)
                    cb = {
                        "cb_diameter_mm": round(float(cand["diameter_mm"]), 3),
                        "cb_depth_mm": round(float(cand.get("depth_mm") or 0.0), 3),
                        "cb_entry_side": str(cand.get("entry_side") or ""),
                        "flush_spotface": bool(cand.get("flush_spotface")),
                    }
                    break
            logical_holes.append({
                "axis": str(h.get("axis") or "z"),
                "recess_wall": any(
                    pocket["axis"] == h["axis"]
                    and any(abs(arc["diameter_mm"] - h["diameter_mm"]) < 0.01
                            and math.dist(arc["center_2d_mm"], h["center_2d_mm"]) < 0.01
                            for arc in pocket.get("wall_arcs", []))
                    for pocket in meas.get("pockets", [])
                ),
                "center_2d_mm": [round(float(h["center_2d_mm"][0]), 3), round(float(h["center_2d_mm"][1]), 3)],
                "diameter_mm": round(float(h["diameter_mm"]), 3),
                "is_through": bool(h.get("is_through")),
                "depth_mm": None if h.get("is_through") else round(float(h.get("depth_mm") or 0.0), 3),
                "entry_side": str(h.get("entry_side") or ("through" if h.get("is_through") else "")),
                "floor_thickness_mm": round(float(h.get("floor_thickness_mm") or 0.0), 3),
                "counterbore": cb,
            })
    else:
        logical_holes = _extract_holes_from_instruction(instruction)

    # R11.4 + R12.5: Group holes strictly by (axis, machining_face_code, diameter, through, depth, counterbore, tol_sig)
    # so opposite faces NEVER mix AND precision-fit holes (e.g. Ø8H7) NEVER merge with general clearance holes (Ø8)!
    grouped: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    matched_tol_sigs: list[str] = []
    for lh in logical_holes:
        cb = lh.get("counterbore")
        cb_es = str((cb or {}).get("cb_entry_side") or "")
        face_code, _, _ = _resolve_machining_face(
            lh["axis"],
            str(lh.get("entry_side") or ""),
            bool(lh["is_through"]),
            cb_entry_side=cb_es,
        )
        lh_tol = match_feature_tolerance(
            precision_policy,
            target=f"hole_d{_fmt_num(lh['diameter_mm'])}",
            val_mm=lh["diameter_mm"],
            is_diameter=True,
            axis=lh["axis"],
            face_code=face_code,
            entry_side=str(lh.get("entry_side") or ""),
            center_2d_mm=lh.get("center_2d_mm"),
        )
        lh_tol_sig = str((lh_tol or {}).get("suffix") or "")
        lh["tolerance_spec"] = lh_tol
        lh["tolerance_signature"] = lh_tol_sig
        if lh_tol_sig and lh_tol_sig not in matched_tol_sigs:
            matched_tol_sigs.append(lh_tol_sig)
        key = (
            lh["axis"],
            face_code,
            round(lh["diameter_mm"], 2),
            bool(lh["is_through"]),
            round(float(lh["depth_mm"]), 2) if lh.get("depth_mm") is not None else None,
            round(float(cb["cb_diameter_mm"]), 2) if cb else None,
            round(float(cb["cb_depth_mm"]), 2) if cb else None,
            lh_tol_sig,
            bool(lh.get("recess_wall")),
            bool(cb and cb.get("flush_spotface")),
        )
        grouped.setdefault(key, []).append(lh)

    perp_map = {"x": (1, 2, "Y", "Z"), "y": (0, 2, "X", "Z"), "z": (0, 1, "X", "Y")}
    _entry_zh = {
        ("z", "max"): "顶面进刀", ("z", "min"): "底面进刀",
        ("x", "max"): "右侧进刀", ("x", "min"): "左侧进刀",
        ("y", "max"): "背面进刀", ("y", "min"): "正面进刀",
    }
    hole_groups: list[dict[str, Any]] = []
    hole_schedule: list[dict[str, Any]] = []
    callouts: list[str] = []
    machining_setups: dict[str, dict[str, Any]] = {}
    next_tag_idx = 1

    # Stable ordering: larger groups first, then TOP before BOTTOM, then Z before Y before X, precision groups before general
    _face_rank = {"TOP_+Z": 0, "THROUGH_Z": 1, "BOTTOM_-Z": 2, "BACK_+Y": 3, "FRONT_-Y": 4, "THROUGH_Y": 5, "RIGHT_+X": 6, "LEFT_-X": 7, "THROUGH_X": 8}
    for g_idx, ((_ax, face_code, dia, is_thru, dep, cb_d, cb_dep, grp_tol_sig, recess_wall, flush), items) in enumerate(
        sorted(grouped.items(), key=lambda kv: (-len(kv[1]), _face_rank.get(kv[0][1], 99), kv[0][0], -kv[0][2], 0 if kv[0][7] else 1, kv[0][7]))
    ):
        cnt = len(items)
        ax = str(_ax)
        u_i, v_i, u_lbl, v_lbl = perp_map.get(ax, (0, 1, "X", "Y"))
        ordered_items = sorted(items, key=lambda it: (round(it["center_2d_mm"][1], 2), round(it["center_2d_mm"][0], 2)))
        grp_tol_spec = ordered_items[0].get("tolerance_spec") if ordered_items else None
        pts = [it["center_2d_mm"] for it in ordered_items]
        xs = _cluster_coords([p[0] for p in pts])
        ys = _cluster_coords([p[1] for p in pts])
        u_lo, u_hi = float(bounds[u_i]), float(bounds[u_i + 3])
        v_lo, v_hi = float(bounds[v_i]), float(bounds[v_i + 3])
        part_cu = round(0.5 * (u_lo + u_hi), 3)
        part_cv = round(0.5 * (v_lo + v_hi), 3)

        entry_sides = sorted({str(it.get("entry_side") or "") for it in ordered_items if it.get("entry_side") in ("max", "min")})
        cb_entry_sides = sorted({
            str((it.get("counterbore") or {}).get("cb_entry_side") or "")
            for it in ordered_items
            if isinstance(it.get("counterbore"), dict) and (it["counterbore"].get("cb_entry_side") in ("max", "min"))
        })
        eff_es = cb_entry_sides[0] if cb_entry_sides else (entry_sides[0] if entry_sides else "")
        _, face_zh, face_badge = _resolve_machining_face(ax, entry_sides[0] if entry_sides else "", is_thru, cb_entry_side=cb_entry_sides[0] if cb_entry_sides else "")
        setup_group_id = f"G{g_idx + 1}_{face_code}"

        dia_fmt = _fval(
            dia,
            target=f"hole_d{_fmt_num(dia)}",
            prefix="Ø",
            is_dia=True,
            tol_spec=grp_tol_spec,
            skip_feature_lookup=True,
        )

        # Assign deterministic sequential tags H1..Hn for EVERY logical hole (never truncated!)
        group_tags: list[str] = []
        for it in ordered_items:
            tag = f"H{next_tag_idx}"
            next_tag_idx += 1
            group_tags.append(tag)
            p = it["center_2d_mm"]
            hole_schedule.append({
                "tag": tag,
                "group_index": g_idx,
                "setup_group_id": setup_group_id,
                "machining_face_code": face_code,
                "machining_face_zh": face_zh,
                "axis": ax,
                "u_label": u_lbl,
                "v_label": v_lbl,
                "center_2d_mm": p,
                "datum_2d_mm": [round(p[0] - u_lo, 3), round(p[1] - v_lo, 3)],
                "diameter_mm": dia,
                "diameter_callout": dia_fmt,
                "tolerance_spec": it.get("tolerance_spec"),
                "tolerance_signature": it.get("tolerance_signature") or "",
                "is_through": is_thru,
                "depth_mm": dep,
                "entry_side": it.get("entry_side") or ("through" if is_thru else ""),
                "counterbore": it.get("counterbore"),
                "recess_wall": recess_wall,
            })

        size_tag = f"{cnt}×{dia_fmt}" if cnt > 1 else dia_fmt
        dep_tol = match_feature_tolerance(precision_policy, target=f"depth_{_fmt_num(dep)}", val_mm=dep, axis=ax, face_code=face_code) if dep is not None else None
        if isinstance(dep_tol, dict) and dep_tol.get("suffix") and dep_tol["suffix"] not in matched_tol_sigs:
            matched_tol_sigs.append(str(dep_tol["suffix"]))
        dep_fmt = _fval(dep, target=f"depth_{_fmt_num(dep)}", tol_spec=dep_tol, skip_feature_lookup=True) if dep is not None else ""
        depth_tag = "通孔" if is_thru else (f"盲孔深 {dep_fmt}" if dep is not None else "盲孔")
        cb_d_fmt = _fval(cb_d, target=f"cb_d{_fmt_num(cb_d)}", prefix="Ø", is_dia=True) if cb_d is not None else ""
        cb_dep_fmt = _fval(cb_dep, target=f"cb_depth_{_fmt_num(cb_dep)}") if cb_dep is not None else ""
        if recess_wall and dep is not None:
            depth_tag = f"腔壁深 {dep_fmt}"
        cb_name = "锪平" if flush else "沉头"
        cb_tag = f" / {cb_name} {cb_d_fmt}×{cb_dep_fmt}" if (cb_d is not None and cb_dep is not None) else ""
        short_cb = f" / {cb_name}{cb_d_fmt}×{cb_dep_fmt}" if (cb_d is not None and cb_dep is not None) else ""
        face_prefix = f"[{face_badge}] " if eff_es in ("max", "min") else ""
        short_callout = f"{face_prefix}{size_tag} {'通' if is_thru else (f'深{dep_fmt}' if dep is not None else '盲')}{short_cb}"

        pattern_kind = "single" if cnt == 1 else "irregular_group"
        pattern_info: dict[str, Any] = {
            "x_gaps_mm": [round(xs[k + 1] - xs[k], 3) for k in range(len(xs) - 1)],
            "y_gaps_mm": [round(ys[k + 1] - ys[k], 3) for k in range(len(ys) - 1)],
        }
        pattern_info["x_pitches_equal"] = (
            len(pattern_info["x_gaps_mm"]) <= 1
            or (max(pattern_info["x_gaps_mm"]) - min(pattern_info["x_gaps_mm"]) <= 0.1)
        )
        pattern_info["y_pitches_equal"] = (
            len(pattern_info["y_gaps_mm"]) <= 1
            or (max(pattern_info["y_gaps_mm"]) - min(pattern_info["y_gaps_mm"]) <= 0.1)
        )
        detail_bits: list[str] = []

        if cnt >= 2 and len(xs) >= 2 and len(ys) >= 2 and len(xs) * len(ys) == cnt:
            gaps_x = pattern_info["x_gaps_mm"]
            gaps_y = pattern_info["y_gaps_mm"]
            sym_x = abs(0.5 * (xs[0] + xs[-1]) - part_cu) <= 0.1
            sym_y = abs(0.5 * (ys[0] + ys[-1]) - part_cv) <= 0.1
            if pattern_info["x_pitches_equal"] and pattern_info["y_pitches_equal"]:
                pattern_kind = "rect_grid"
                px = round(sum(gaps_x) / len(gaps_x), 3)
                py = round(sum(gaps_y) / len(gaps_y), 3)
                pattern_info.update({
                    "nx": len(xs), "ny": len(ys),
                    "pitch_x_mm": px, "pitch_y_mm": py,
                    "start_2d_mm": [xs[0], ys[0]],
                    "datum_offsets_mm": [round(xs[0] - u_lo, 3), round(ys[0] - v_lo, 3)],
                    "symmetric_x": sym_x, "symmetric_y": sym_y,
                })
                detail_bits.append(f"{len(xs)}×{len(ys)}孔阵 孔距 {u_lbl}{_fmt_num(px)}/{v_lbl}{_fmt_num(py)}")
                detail_bits.append(f"起点({u_lbl}{_fmt_num(xs[0])},{v_lbl}{_fmt_num(ys[0])})")
                if sym_x and sym_y:
                    detail_bits.append("居中对称")
            else:
                pattern_kind = "nonuniform_rect_grid"
                pattern_info.update({
                    "nx": len(xs), "ny": len(ys),
                    "start_2d_mm": [xs[0], ys[0]],
                    "datum_offsets_mm": [round(xs[0] - u_lo, 3), round(ys[0] - v_lo, 3)],
                    "symmetric_x": sym_x, "symmetric_y": sym_y,
                })
                gx_txt = "+".join(_fmt_num(g) for g in gaps_x)
                gy_txt = "+".join(_fmt_num(g) for g in gaps_y)
                detail_bits.append(f"{len(xs)}×{len(ys)}不等距网格 {u_lbl}分段[{gx_txt}]/{v_lbl}分段[{gy_txt}]")
                detail_bits.append(f"起点({u_lbl}{_fmt_num(xs[0])},{v_lbl}{_fmt_num(ys[0])})")
        elif cnt >= 2 and (len(ys) == 1 or len(xs) == 1):
            along_u = len(ys) == 1
            a_vals = xs if along_u else ys
            o_val = ys[0] if along_u else xs[0]
            gaps = [round(a_vals[k + 1] - a_vals[k], 3) for k in range(len(a_vals) - 1)]
            a_lbl = u_lbl if along_u else v_lbl
            o_lbl = v_lbl if along_u else u_lbl
            part_co = part_cv if along_u else part_cu
            part_ca = part_cu if along_u else part_cv
            on_cl = abs(o_val - part_co) <= 0.1
            sym_a = abs(0.5 * (a_vals[0] + a_vals[-1]) - part_ca) <= 0.1
            if gaps and (max(gaps) - min(gaps) <= 0.1):
                pattern_kind = "linear_array"
                pitch = round(sum(gaps) / len(gaps), 3)
                pattern_info.update({
                    "array_axis": a_lbl.lower(),
                    "pitch_mm": pitch,
                    "gaps_mm": gaps,
                    "pitches_equal": True,
                    "start_mm": a_vals[0],
                    "centerline_axis": o_lbl.lower(),
                    "centerline_mm": o_val,
                    "on_part_centerline": on_cl,
                    "symmetric_along": sym_a,
                    "start_2d_mm": [a_vals[0], o_val] if along_u else [o_val, a_vals[0]],
                    "datum_offsets_mm": [round((a_vals[0] if along_u else o_val) - u_lo, 3), round((o_val if along_u else a_vals[0]) - v_lo, 3)],
                })
                detail_bits.append(f"沿{a_lbl}间距{_fmt_num(pitch)}")
                detail_bits.append(f"起点{a_lbl}{_fmt_num(a_vals[0])}")
                detail_bits.append(f"{o_lbl}={_fmt_num(o_val)}" + ("中心线" if on_cl else ""))
                if sym_a:
                    detail_bits.append("居中对称")
            elif gaps:
                pattern_kind = "nonuniform_linear"
                pattern_info.update({
                    "array_axis": a_lbl.lower(),
                    "gaps_mm": gaps,
                    "pitches_equal": False,
                    "ordinates_mm": list(a_vals),
                    "start_mm": a_vals[0],
                    "centerline_axis": o_lbl.lower(),
                    "centerline_mm": o_val,
                    "on_part_centerline": on_cl,
                    "symmetric_along": sym_a,
                    "start_2d_mm": [a_vals[0], o_val] if along_u else [o_val, a_vals[0]],
                    "datum_offsets_mm": [round((a_vals[0] if along_u else o_val) - u_lo, 3), round((o_val if along_u else a_vals[0]) - v_lo, 3)],
                })
                g_txt = "+".join(_fmt_num(g) for g in gaps)
                ord_txt = "/".join(_fmt_num(v) for v in a_vals)
                detail_bits.append(f"沿{a_lbl}不等距分段[{g_txt}](坐标{a_lbl}={ord_txt})")
                detail_bits.append(f"{o_lbl}={_fmt_num(o_val)}" + ("中心线" if on_cl else ""))
        elif cnt >= 3:
            cx_m = round(sum(p[0] for p in pts) / cnt, 3)
            cy_m = round(sum(p[1] for p in pts) / cnt, 3)
            rads = [math.hypot(p[0] - cx_m, p[1] - cy_m) for p in pts]
            if max(rads) > 1.0 and (max(rads) - min(rads)) <= 0.15:
                angs = sorted(math.atan2(p[1] - cy_m, p[0] - cx_m) for p in pts)
                ang_gaps = [round(math.degrees((angs[(k + 1) % cnt] - angs[k]) % math.tau), 2) for k in range(cnt)]
                ang_eq = (max(ang_gaps) - min(ang_gaps)) <= 1.0
                if ang_eq:
                    pattern_kind = "pcd"
                    pcd_d = round(2.0 * (sum(rads) / cnt), 3)
                    pattern_info.update({
                        "pcd_diameter_mm": pcd_d,
                        "pcd_center_2d_mm": [cx_m, cy_m],
                        "equally_spaced": True,
                    })
                    detail_bits.append(f"PCD Ø{_fmt_num(pcd_d)} 均布")
                    detail_bits.append(f"中心({u_lbl}{_fmt_num(cx_m)},{v_lbl}{_fmt_num(cy_m)})")
                else:
                    detail_bits.append("不等距孔位 " + " ".join(f"{t}({_fmt_num(p[0])},{_fmt_num(p[1])})" for t, p in zip(group_tags, pts)))
            else:
                detail_bits.append("不等距孔位 " + " ".join(f"{t}({_fmt_num(p[0])},{_fmt_num(p[1])})" for t, p in zip(group_tags, pts)))
        elif cnt == 1:
            p0 = pts[0]
            pattern_info.update({
                "start_2d_mm": p0,
                "datum_offsets_mm": [round(p0[0] - u_lo, 3), round(p0[1] - v_lo, 3)],
            })
            detail_bits.append(f"中心({u_lbl}{_fmt_num(p0[0])},{v_lbl}{_fmt_num(p0[1])})")
        else:
            detail_bits.append("不等距孔位 " + " ".join(f"{t}({_fmt_num(p[0])},{_fmt_num(p[1])})" for t, p in zip(group_tags, pts)))

        if len(entry_sides) == 1 and not is_thru:
            elbl = _entry_zh.get((ax, entry_sides[0]))
            if elbl:
                detail_bits.append(elbl)
        elif len(cb_entry_sides) == 1 and cb_d is not None:
            elbl = _entry_zh.get((ax, cb_entry_sides[0]))
            if elbl:
                detail_bits.append(f"{cb_name}{elbl}")

        callout = f"{face_prefix}{size_tag} {depth_tag}{cb_tag}" + (f"（{'，'.join(detail_bits)}）" if detail_bits else "")
        hg_obj = {
            "group_index": g_idx,
            "setup_group_id": setup_group_id,
            "machining_face_code": face_code,
            "machining_face_zh": face_zh,
            "machining_face_badge": face_badge,
            "axis": ax,
            "count": cnt,
            "diameter_mm": dia,
            "tolerance_spec": grp_tol_spec,
            "tolerance_signature": grp_tol_sig,
            "is_through": is_thru,
            "depth_mm": dep,
            "entry_sides": entry_sides,
            "counterbore": {"cb_diameter_mm": cb_d, "cb_depth_mm": cb_dep} if cb_d is not None else None,
            "counterbore_entry_sides": cb_entry_sides,
            "pattern_kind": pattern_kind,
            "tags": group_tags,
            "centers_2d_mm": pts,
            "x_cols_mm": xs,
            "y_rows_mm": ys,
            **pattern_info,
            "callout": callout,
            "short_callout": short_callout,
        }
        hole_groups.append(hg_obj)
        callouts.append(callout)
        setup_rec = machining_setups.setdefault(face_code, {
            "face_code": face_code,
            "face_zh": face_zh,
            "axis": ax,
            "entry_side": eff_es or ("through" if is_thru else ""),
            "hole_group_ids": [],
            "hole_tags": [],
            "pocket_ids": [],
        })
        setup_rec["hole_group_ids"].append(setup_group_id)
        setup_rec["hole_tags"].extend(group_tags)

    # Extract pockets / blind slots with independent machining face tags (R11.4)
    pockets_out: list[dict[str, Any]] = []
    for p_idx, p in enumerate((meas.get("pockets") or [] if meas else []), 1):
        b2 = p.get("bounds_2d_mm") or [0, 0, 0, 0]
        s2 = p.get("size_2d_mm") or [0, 0]
        p_ax = str(p.get("axis") or "z")
        p_es = str(p.get("entry_side") or "")
        p_fcode, p_fzh, p_fbadge = _resolve_machining_face(p_ax, p_es, False)
        pk_id = f"PK{p_idx}_{p_fcode}"
        u_i, v_i, u_lbl, v_lbl = perp_map.get(p_ax, (0, 1, "X", "Y"))
        dep_p = round(float(p.get("depth_mm") or 0.0), 3)
        p_call = (
            f"[{p_fbadge}] 盲腔/槽 {_fval(s2[0])}×{_fval(s2[1])} 深 {_fval(dep_p)}"
            f"（{u_lbl}{_fmt_num(b2[0])}..{_fmt_num(b2[2])}, {v_lbl}{_fmt_num(b2[1])}..{_fmt_num(b2[3])}）"
        )
        pockets_out.append({
            "pocket_id": pk_id,
            "level_mm": p.get("level_mm"),
            "area_mm2": p.get("area_mm2"),
            "edge_types": p.get("edge_types"),
            "wall_arcs": p.get("wall_arcs", []),
            "inner_arcs": p.get("inner_arcs", []),
            "axis": p_ax,
            "entry_side": p_es,
            "machining_face_code": p_fcode,
            "machining_face_zh": p_fzh,
            "machining_face_badge": p_fbadge,
            "bounds_2d_mm": b2,
            "size_2d_mm": s2,
            "depth_mm": dep_p,
            "floor_thickness_mm": round(float(p.get("floor_thickness_mm") or 0.0), 3),
            "callout": p_call,
        })
        callouts.append(p_call)
        setup_rec = machining_setups.setdefault(p_fcode, {
            "face_code": p_fcode,
            "face_zh": p_fzh,
            "axis": p_ax,
            "entry_side": p_es,
            "hole_group_ids": [],
            "hole_tags": [],
            "pocket_ids": [],
        })
        setup_rec["pocket_ids"].append(pk_id)

    # Extract external cylindrical steps / bosses sorted coaxially along primary axis (R12.4 + R12.5)
    raw_bosses = list(meas.get("bosses") or [] if meas else [])
    raw_bosses = [b for b in raw_bosses if not b.get("is_recess_wall")
                  and (b.get("sweep_deg", 360) >= 359.9 or b.get("is_ear"))]
    raw_bosses.sort(
        key=lambda b: (
            str(b.get("axis") or "z"),
            float((b.get("span_mm") or [0.0])[0]) if isinstance(b.get("span_mm"), list) and b.get("span_mm") else 0.0,
            -float(b.get("diameter_mm") or 0.0),
        )
    )
    steps_out: list[dict[str, Any]] = []
    for s_idx, b in enumerate(raw_bosses, 1):
        b_d = round(float(b.get("diameter_mm") or 0.0), 3)
        b_h = round(float(b.get("depth_mm") or 0.0), 3)
        b_ax = str(b.get("axis") or "z")
        b_span = b.get("span_mm")
        st_tol = match_feature_tolerance(
            precision_policy,
            target=f"step_d{_fmt_num(b_d)}",
            val_mm=b_d,
            is_diameter=True,
            axis=b_ax,
            center_2d_mm=b.get("center_2d_mm"),
        )
        st_tol_sig = str((st_tol or {}).get("suffix") or "")
        if st_tol_sig and st_tol_sig not in matched_tol_sigs:
            matched_tol_sigs.append(st_tol_sig)
        st_len_tol = match_feature_tolerance(precision_policy, target=f"step_{s_idx}_len", val_mm=b_h, axis=b_ax)
        if isinstance(st_len_tol, dict) and st_len_tol.get("suffix") and st_len_tol["suffix"] not in matched_tol_sigs:
            matched_tol_sigs.append(str(st_len_tol["suffix"]))
        d_txt = _fval(b_d, target=f"step_d{_fmt_num(b_d)}", prefix="Ø", is_dia=True, tol_spec=st_tol, skip_feature_lookup=True)
        h_txt = _fval(b_h, target=f"step_{s_idx}_len", tol_spec=st_len_tol, skip_feature_lookup=True)
        span_note = (
            f" [{b_ax.upper()}:{_fmt_num(b_span[0])}..{_fmt_num(b_span[1])}]"
            if isinstance(b_span, list) and len(b_span) == 2
            else ""
        )
        step_id = f"S{s_idx}"
        ear = b.get("is_ear") and b.get("sweep_deg", 360) < 359.9
        if ear:
            s_call = f"{step_id} 耳座 R{_fmt_num(b_d / 2)}×{h_txt}{span_note}"
        else:
            s_call = f"{step_id} 外圆台阶 {d_txt}×{h_txt}{span_note}"
        if b.get("center_2d_mm"):
            _, _, u, v = perp_map[b_ax]
            c = b["center_2d_mm"]
            s_call += f" ({u}{_fmt_num(c[0])},{v}{_fmt_num(c[1])})"
        steps_out.append({
            "step_id": step_id,
            "is_ear": bool(ear),
            "axis": b_ax,
            "diameter_mm": b_d,
            "depth_mm": b_h,
            "span_mm": b_span,
            "center_2d_mm": b.get("center_2d_mm"),
            "tolerance_spec": st_tol,
            "tolerance_signature": st_tol_sig,
            "diameter_callout": d_txt,
            "length_callout": h_txt,
            "callout": s_call,
        })
        callouts.append(s_call)

    # Identify coaxial bores (hollow shafts / gear hubs) & planar wall/shelf steps (L-brackets)
    coaxial_bores: list[dict[str, Any]] = []
    if steps_out:
        ref_ax = steps_out[0]["axis"]
        ref_c = steps_out[0].get("center_2d_mm") or [0.0, 0.0]
        for hg in hole_groups:
            if hg["axis"] == ref_ax and hg["count"] == 1 and hg.get("centers_2d_mm"):
                hc = hg["centers_2d_mm"][0]
                if math.hypot(hc[0] - ref_c[0], hc[1] - ref_c[1]) <= 0.35:
                    hg["is_coaxial_bore"] = True
                    coaxial_bores.append({
                        "axis": ref_ax,
                        "diameter_mm": hg["diameter_mm"],
                        "is_through": hg["is_through"],
                        "depth_mm": hg["depth_mm"],
                        "tolerance_spec": hg.get("tolerance_spec"),
                        "callout": hg["short_callout"],
                    })

    planar_steps: list[dict[str, Any]] = []
    for pk in (meas.get("pockets") or [] if meas else []):
        if float(pk.get("min_side_wall_mm") or 0.0) <= 0.05 and float(pk.get("floor_thickness_mm") or 0.0) > 0.1:
            planar_steps.append({
                "axis": str(pk.get("axis") or "z"),
                "level_mm": round(float(pk.get("level_mm") or 0.0), 3),
                "wall_thickness_mm": round(float(pk.get("floor_thickness_mm") or 0.0), 3),
                "step_height_mm": round(float(pk.get("depth_mm") or 0.0), 3),
                "size_2d_mm": pk.get("size_2d_mm"),
            })

    # P1 Real measured fillets (R), chamfers (C×45°), and thread annotations from STEP B-rep + instruction
    fillets_out: list[dict[str, Any]] = []
    for fl in (meas.get("fillets") or [] if meas else []):
        r_v = round(float(fl.get("radius_mm") or 0.0), 3)
        cnt_f = int(fl.get("count") or 1)
        if r_v > 0:
            lbl = f"{cnt_f}×R{_fmt_num(r_v)}" if cnt_f > 1 else f"R{_fmt_num(r_v)}"
            fillets_out.append({"radius_mm": r_v, "count": cnt_f, "callout": f"圆角 {lbl}"})
            callouts.append(f"圆角：{lbl}")

    chamfers_out: list[dict[str, Any]] = []
    for ch in (meas.get("chamfers") or [] if meas else []):
        c_v = round(float(ch.get("size_mm") or 0.0), 3)
        cnt_c = int(ch.get("count") or 1)
        if c_v > 0:
            lbl = f"{cnt_c}×C{_fmt_num(c_v)} ({_fmt_num(c_v)}×45°)" if cnt_c > 1 else f"C{_fmt_num(c_v)} ({_fmt_num(c_v)}×45°)"
            chamfers_out.append({"size_mm": c_v, "angle_deg": 45.0, "count": cnt_c, "callout": f"倒角 {lbl}"})
            callouts.append(f"倒角：{lbl}")

    threads_out: list[dict[str, Any]] = []
    if isinstance(instruction, dict):
        for feat in instruction.get("features") or []:
            if not isinstance(feat, dict):
                continue
            fop = str(feat.get("op") or "").lower()
            if fop == "cosmetic_thread":
                t_call = str(feat.get("thread_callout") or feat.get("spec") or "").strip()
                t_dep = feat.get("depth")
                dep_txt = f" 深{_fmt_num(float(t_dep))}" if isinstance(t_dep, (int, float)) and float(t_dep) > 0 else ""
                full_lbl = f"螺纹 {t_call}{dep_txt}".strip()
                threads_out.append({
                    "source": "cosmetic_thread",
                    "spec": str(feat.get("spec") or t_call),
                    "depth_mm": float(t_dep) if isinstance(t_dep, (int, float)) else None,
                    "callout": full_lbl,
                })
                callouts.append(full_lbl)
            elif fop == "hole" and (str(feat.get("type") or "").lower() == "threaded" or feat.get("thread")):
                t_spec = str(feat.get("thread") or feat.get("spec") or f"M{feat.get('diameter', '')}").strip()
                cnt_t = max(1, len(feat.get("positions") or []))
                t_dep = None if feat.get("through") else feat.get("depth")
                dep_txt = " 通" if feat.get("through") else (f" 深{_fmt_num(float(t_dep))}" if isinstance(t_dep, (int, float)) else "")
                pref = f"{cnt_t}×" if cnt_t > 1 else ""
                full_lbl = f"螺纹孔 {pref}{t_spec}{dep_txt}"
                threads_out.append({
                    "source": "threaded_hole",
                    "spec": t_spec,
                    "count": cnt_t,
                    "depth_mm": float(t_dep) if isinstance(t_dep, (int, float)) else None,
                    "callout": full_lbl,
                })
                callouts.append(full_lbl)

    return {
        "source": "step_brep" if meas is not None else ("instruction" if logical_holes else "bbox_only"),
        "overall_dims_mm": [round(float(x), 3) for x in dims],
        "bounds_mm": [round(float(x), 3) for x in bounds],
        "total_hole_count": len(logical_holes),
        "hole_groups": hole_groups,
        "hole_schedule": hole_schedule,
        "pockets": pockets_out,
        "steps": steps_out,
        "fillets": fillets_out,
        "chamfers": chamfers_out,
        "threads": threads_out,
        "coaxial_bores": coaxial_bores,
        "planar_steps": planar_steps,
        "matched_tolerance_signatures": matched_tol_sigs,
        "machining_setups": machining_setups,
        "setup_count": len(machining_setups),
        "has_dual_sided_features": (
            ("TOP_+Z" in machining_setups and "BOTTOM_-Z" in machining_setups)
            or ("RIGHT_+X" in machining_setups and "LEFT_-X" in machining_setups)
            or ("BACK_+Y" in machining_setups and "FRONT_-Y" in machining_setups)
        ),
        "dimension_callouts": callouts,
    }


def audit_production_drawing_completeness(
    mfg_dims: dict[str, Any],
    annotated_record: dict[str, Any],
    spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """R10.2 Output Engineering Drawing Dimension Completeness & Anti-Fabrication Audit.

    Verifies that every measured B-rep feature (overall 3-axis envelope, every hole across X/Y/Z
    including non-equidistant / irregular hole groups, every pocket, and shaft steps) is explicitly
    annotated on the generated PDF without fabricated equal-pitch labels or silent truncation.
    """
    issues: list[str] = []
    overall_ok = bool(annotated_record.get("overall_dims_annotated", False))
    if not overall_ok:
        issues.append("视图缺少完整的三向总外形尺寸（X/Y/Z）标注")

    fab_equal = list(annotated_record.get("fabricated_equal_pitch_labels") or [])
    if fab_equal:
        issues.append(f"检测到对不等距孔组误用等距简写标注：{', '.join(fab_equal)}")

    schedule = list(mfg_dims.get("hole_schedule") or [])
    hole_groups = list(mfg_dims.get("hole_groups") or [])
    ann_hole_tags = set(annotated_record.get("annotated_hole_tags") or [])
    ann_group_ids = set(annotated_record.get("annotated_group_indices") or [])
    ann_pos_tags = set(annotated_record.get("positioned_hole_tags") or [])
    ann_size_tags = set(annotated_record.get("sized_hole_tags") or [])

    unannotated_holes: list[str] = []
    for item in schedule:
        tag = str(item.get("tag") or "")
        gi = item.get("group_index")
        has_size = (tag in ann_size_tags) or (tag in ann_hole_tags) or (gi in ann_group_ids)
        has_pos = (tag in ann_pos_tags) or (tag in ann_hole_tags)
        if not (has_size and has_pos):
            unannotated_holes.append(tag or f"group_{gi}")

    if unannotated_holes:
        issues.append(
            f"有 {len(unannotated_holes)}/{len(schedule)} 处孔缺少完整尺寸或坐标定位标注：{', '.join(unannotated_holes[:10])}"
        )

    # Check non-uniform / irregular groups have explicit non-truncated segment or coordinate annotations
    nonuniform_groups_checked = 0
    for hg in hole_groups:
        pk = str(hg.get("pattern_kind") or "")
        if pk in ("nonuniform_linear", "nonuniform_rect_grid", "irregular_group"):
            nonuniform_groups_checked += 1
            missing_t = [t for t in (hg.get("tags") or []) if t not in ann_pos_tags and t not in ann_hole_tags]
            if missing_t:
                issues.append(f"不等距孔组（{pk}）存在未标注坐标的孔位：{', '.join(missing_t)}")

    pockets = list(mfg_dims.get("pockets") or [])
    ann_pockets = int(annotated_record.get("annotated_pocket_count") or 0)
    if len(pockets) > ann_pockets:
        issues.append(f"实测 {len(pockets)} 处盲腔/槽，图面仅标注 {ann_pockets} 处")

    steps = list(mfg_dims.get("steps") or [])
    ann_steps = int(annotated_record.get("annotated_step_count") or 0)
    if len(steps) > ann_steps:
        issues.append(f"实测 {len(steps)} 处外圆/耳座台阶，图面仅标注 {ann_steps} 处")

    truncated_cnt = int(annotated_record.get("truncated_feature_count") or 0)
    if truncated_cnt > 0:
        issues.append(f"明细表空间不足导致 {truncated_cnt} 项制造尺寸被截断，须分栏或附页补全")

    # R11.4: Verify zero opposite-face mixing within any single hole group
    mixed_face_groups: list[str] = []
    for hg in hole_groups:
        es_list = [e for e in (hg.get("entry_sides") or []) if e in ("max", "min")]
        cb_es_list = [e for e in (hg.get("counterbore_entry_sides") or []) if e in ("max", "min")]
        if len(set(es_list)) > 1 or len(set(cb_es_list)) > 1:
            mixed_face_groups.append(str(hg.get("setup_group_id") or f"group_{hg.get('group_index')}"))
    if mixed_face_groups:
        issues.append(f"存在将正反面/对向进刀特征混并在同一孔组的情况：{', '.join(mixed_face_groups)}")

    # R11.3 + R12.5: Verify zero tolerance-mixing within any hole group AND that all matched feature tolerances rendered!
    mixed_tol_groups: list[str] = []
    by_gid_sched: dict[int, set[str]] = {}
    for row in schedule:
        gi = row.get("group_index")
        if isinstance(gi, int):
            by_gid_sched.setdefault(gi, set()).add(str(row.get("tolerance_signature") or ""))
    for gi, sigs in by_gid_sched.items():
        if len(sigs) > 1:
            mixed_tol_groups.append(f"group_{gi}")
    if mixed_tol_groups:
        issues.append(f"存在将精密公差特征与一般公差特征混并在同一几何孔组的情况：{', '.join(mixed_tol_groups)}")

    prec_pol = (spec or {}).get("dimension_precision_policy") if isinstance(spec, dict) else None
    tol_anns = list(annotated_record.get("tolerance_annotations") or [])
    tol_consistent = True
    unrendered_feature_tols: list[str] = []
    if isinstance(prec_pol, dict) and prec_pol.get("confirmed"):
        needs_tol_mark = bool(
            prec_pol.get("explicit_bilateral_mm") is not None
            or prec_pol.get("explicit_asymmetric_mm")
            or prec_pol.get("feature_tolerances")
            or prec_pol.get("scoped_feature_tolerances")
        )
        if needs_tol_mark and not tol_anns:
            tol_consistent = False
            issues.append("用户已指定显式公差或配合，但工程图尺寸标注未体现对应公差精度联动")
    matched_sigs = list(mfg_dims.get("matched_tolerance_signatures") or [])
    if matched_sigs:
        joined_tols = " || ".join(str(x) for x in tol_anns)
        for msig in matched_sigs:
            if msig and msig not in joined_tols:
                unrendered_feature_tols.append(msig)
        if unrendered_feature_tols:
            tol_consistent = False
            issues.append(f"已匹配实测特征的精密公差未同步标注到工程图：{', '.join(unrendered_feature_tols)}")

    total_feats = 1 + len(schedule) + len(pockets) + len(steps)
    ok_feats = (
        (1 if overall_ok else 0)
        + (len(schedule) - len(unannotated_holes))
        + min(len(pockets), ann_pockets)
        + min(len(steps), ann_steps)
    )
    cov_pct = round(100.0 * ok_feats / total_feats, 2) if total_feats > 0 else 100.0

    return {
        "complete": len(issues) == 0,
        "coverage_pct": cov_pct,
        "overall_dims_annotated": overall_ok,
        "total_holes": len(schedule),
        "annotated_holes": len(schedule) - len(unannotated_holes),
        "unannotated_holes": unannotated_holes,
        "nonuniform_groups_checked": nonuniform_groups_checked,
        "total_pockets": len(pockets),
        "annotated_pockets": min(len(pockets), ann_pockets),
        "total_steps": len(steps),
        "annotated_steps": min(len(steps), ann_steps) if steps else 0,
        "fabricated_equal_pitch_detected": bool(fab_equal),
        "truncated_feature_count": truncated_cnt,
        "mixed_entry_side_groups": mixed_face_groups,
        "mixed_tolerance_groups": mixed_tol_groups,
        "unrendered_feature_tolerances": unrendered_feature_tols,
        "distinct_machining_setups": sorted((mfg_dims.get("machining_setups") or {}).keys()),
        "tolerance_precision_consistent": tol_consistent,
        "tolerance_grouping_consistent": len(mixed_tol_groups) == 0 and len(unrendered_feature_tols) == 0,
        "tolerance_annotation_count": len(tol_anns),
        "issues": issues,
    }

