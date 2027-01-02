# -*- coding: utf-8 -*-
"""B-Rep Driven CNC Process Planner, Setup Analyzer, Cycle-Time & Batch Cost Estimator (`estimate_cnc_manufacturing`).

Analyzes any `.STEP/.STP` solid directly via OpenCASCADE B-rep geometry (zero SolidWorks COM):
  1. Extracts exact volume, surface area, planar/cylindrical/conical/toroidal/BSpline face breakdown,
     all internal hole axes (including oblique non-orthogonal axes), and tight internal corner radii.
  2. Automatically classifies machining process (`CNC Turning`, `3-Axis Mill`, `3+2 Indexed`, `5-Axis`),
     minimum setup count, stock billet size, removed volume, and Buy-to-Fly ratio.
  3. Computes physics-based roughing (MRR), semi-finish/finish surface pass time, hole drilling/boring
     time, tool changes, CAM/setup amortization, and multi-quantity batch quotes (`1 / 10 / 100 / 1000`).
  4. Emits concrete, geometry-backed Design-for-Cost (DFC) recommendations.
"""

from __future__ import annotations

from datetime import datetime, timezone
import gc
import math
from pathlib import Path
from typing import Any

import numpy as np

try:
    from core import occ_acceptance
except ImportError:
    from src.core import occ_acceptance

# Material machinability & raw billet benchmark database (reference industrial shop baseline;
# user can override hourly_rate or currency cleanly; clearly tagged as planning estimates, not binding quotes!)
_CNC_MATERIALS: dict[str, dict[str, Any]] = {
    "6061_T6": {
        "name": "6061-T6 Aluminum Alloy",
        "density_kg_m3": 2700.0,
        "billet_usd_per_kg": 6.5,
        "mrr_cm3_min": 42.0,
        "finish_cm2_min": 140.0,
        "drill_mm_min": 280.0,
        "machinability_index": 1.00,
    },
    "45_QT": {
        "name": "45# Carbon Steel (QT)",
        "density_kg_m3": 7850.0,
        "billet_usd_per_kg": 3.2,
        "mrr_cm3_min": 14.0,
        "finish_cm2_min": 62.0,
        "drill_mm_min": 110.0,
        "machinability_index": 0.55,
    },
    "Q235B": {
        "name": "Q235B Carbon Structural Steel",
        "density_kg_m3": 7850.0,
        "billet_usd_per_kg": 2.4,
        "mrr_cm3_min": 16.5,
        "finish_cm2_min": 70.0,
        "drill_mm_min": 125.0,
        "machinability_index": 0.62,
    },
    "40Cr_QT": {
        "name": "40Cr Alloy Steel (QT)",
        "density_kg_m3": 7850.0,
        "billet_usd_per_kg": 4.2,
        "mrr_cm3_min": 11.5,
        "finish_cm2_min": 52.0,
        "drill_mm_min": 92.0,
        "machinability_index": 0.46,
    },
    "304": {
        "name": "304 / SUS304 Stainless Steel",
        "density_kg_m3": 7930.0,
        "billet_usd_per_kg": 7.8,
        "mrr_cm3_min": 7.5,
        "finish_cm2_min": 38.0,
        "drill_mm_min": 65.0,
        "machinability_index": 0.34,
    },
    "HT250": {
        "name": "HT250 Grey Cast Iron",
        "density_kg_m3": 7250.0,
        "billet_usd_per_kg": 2.9,
        "mrr_cm3_min": 22.0,
        "finish_cm2_min": 85.0,
        "drill_mm_min": 145.0,
        "machinability_index": 0.72,
    },
    "Ti6Al4V": {
        "name": "Ti-6Al-4V (Grade 5 Titanium)",
        "density_kg_m3": 4430.0,
        "billet_usd_per_kg": 48.0,
        "mrr_cm3_min": 4.2,
        "finish_cm2_min": 24.0,
        "drill_mm_min": 38.0,
        "machinability_index": 0.22,
    },
    "C360_Brass": {
        "name": "C36000 Free-Machining Brass",
        "density_kg_m3": 8500.0,
        "billet_usd_per_kg": 11.5,
        "mrr_cm3_min": 48.0,
        "finish_cm2_min": 160.0,
        "drill_mm_min": 310.0,
        "machinability_index": 1.15,
    },
    "POM": {
        "name": "POM (Acetal / Delrin)",
        "density_kg_m3": 1410.0,
        "billet_usd_per_kg": 9.0,
        "mrr_cm3_min": 75.0,
        "finish_cm2_min": 220.0,
        "drill_mm_min": 420.0,
        "machinability_index": 1.45,
    },
}

_MAT_ALIASES: dict[str, str] = {
    "6061": "6061_T6", "6061-t6": "6061_T6", "6061_t6": "6061_T6", "al": "6061_T6", "aluminum": "6061_T6", "铝": "6061_T6", "铝合金": "6061_T6",
    "45": "45_QT", "45#": "45_QT", "45钢": "45_QT", "45_qt": "45_QT", "steel": "45_QT",
    "q235": "Q235B", "q235b": "Q235B", "carbon_steel": "Q235B",
    "40cr": "40Cr_QT", "40cr_qt": "40Cr_QT",
    "304": "304", "sus304": "304", "ss304": "304", "不锈钢": "304",
    "ht250": "HT250", "cast_iron": "HT250", "灰铸铁": "HT250", "铸铁": "HT250",
    "ti": "Ti6Al4V", "ti6al4v": "Ti6Al4V", "ti-6al-4v": "Ti6Al4V", "tc4": "Ti6Al4V", "钛合金": "Ti6Al4V",
    "brass": "C360_Brass", "c360": "C360_Brass", "黄铜": "C360_Brass",
    "pom": "POM", "delrin": "POM", "acetal": "POM", "赛钢": "POM",
}

_TOLERANCE_TIERS: dict[str, dict[str, Any]] = {
    "standard": {"label": "ISO 2768-m (±0.10 mm)", "finish_mult": 1.00, "insp_min": 1.5, "scrap_pct": 1.0},
    "precision": {"label": "Precision (±0.025 mm / H7)", "finish_mult": 1.45, "insp_min": 4.0, "scrap_pct": 2.5},
    "tight": {"label": "Tight CMM (±0.010 mm / IT6)", "finish_mult": 2.10, "insp_min": 8.5, "scrap_pct": 5.0},
}


def _resolve_cnc_material(material: str | None) -> tuple[str, dict[str, Any]]:
    raw = str(material or "6061_T6").strip()
    key = raw.casefold().replace(" ", "")
    mat_id = _MAT_ALIASES.get(key)
    if mat_id is None:
        for k in _CNC_MATERIALS:
            if k.casefold() == key:
                mat_id = k
                break
    if mat_id is None:
        raise ValueError(f"不支持的 CNC 估价材料：{raw!r}（支持：{', '.join(_CNC_MATERIALS.keys())}）")
    return mat_id, _CNC_MATERIALS[mat_id]


def _inspect_brep_machining_topology(step_path: Path) -> dict[str, Any]:
    """Extract exact surface areas, surface type distribution, and face normals from STEP via Gmsh OCC."""
    import gmsh  # type: ignore

    if not gmsh.isInitialized():
        gmsh.initialize(interruptible=False)
    else:
        gmsh.clear()

    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setNumber("General.Verbosity", 1)
        gmsh.model.add("cnc_analyze")
        occ = gmsh.model.occ
        imp = occ.importShapes(str(step_path))
        occ.synchronize()
        vols = [(d, t) for d, t in imp if d == 3] or gmsh.model.getEntities(3)
        if not vols:
            raise ValueError(f"STEP 未包含 3D 实体：{step_path.name}")

        surfs = gmsh.model.getEntities(2)
        total_area = 0.0
        area_by_type: dict[str, float] = {}
        count_by_type: dict[str, int] = {}
        plane_normals: list[tuple[float, np.ndarray]] = []
        small_curved_radii: list[float] = []

        for _, stag in surfs:
            stype = str(gmsh.model.getType(2, stag) or "Unknown")
            try:
                area = abs(float(occ.getMass(2, stag)))
            except Exception:
                area = 0.0
            total_area += area
            area_by_type[stype] = area_by_type.get(stype, 0.0) + area
            count_by_type[stype] = count_by_type.get(stype, 0) + 1

            # Sample normal at mid-parameter for planar faces, or principal curvature for fillets/curved walls
            try:
                lo, hi = gmsh.model.getParametrizationBounds(2, stag)
                u_m, v_m = 0.5 * (lo[0] + hi[0]), 0.5 * (lo[1] + hi[1])
                if stype == "Plane":
                    n = np.asarray(gmsh.model.getNormal(stag, [u_m, v_m]), dtype=np.float64)
                    nl = float(np.linalg.norm(n))
                    if nl > 1e-9:
                        plane_normals.append((area, n / nl))
                elif stype in ("Cylinder", "Torus", "BSplineSurface", "BSpline surface") or "bspline" in stype.lower():
                    c_max, c_min, _, _ = gmsh.model.getPrincipalCurvatures(stag, [u_m, v_m])
                    k_peak = max(
                        abs(float(c_max[0])) if len(c_max) else 0.0,
                        abs(float(c_min[0])) if len(c_min) else 0.0,
                    )
                    if k_peak > 1e-4:
                        r_est = 1.0 / k_peak
                        if 0.3 <= r_est <= 25.0:
                            small_curved_radii.append(r_est)
            except Exception:
                pass

        # Cluster planar normals into orthogonal directions (+X,-X,+Y,-Y,+Z,-Z) vs true tilted planes.
        # Vertical 2.5D contour walls perpendicular to a primary spindle axis (|n[a]| < 0.05) are standard
        # 3-axis endmill cuts and must NOT falsely trigger 5-axis indexing!
        ortho_dirs: set[str] = set()
        raw_non_ortho_planes: list[tuple[float, np.ndarray]] = []
        for area, n in plane_normals:
            if area < 4.0:
                continue
            ax = int(np.argmax(np.abs(n)))
            if abs(n[ax]) >= 0.985:
                lbl = ("+" if n[ax] > 0 else "-") + ("X", "Y", "Z")[ax]
                ortho_dirs.add(lbl)
            else:
                raw_non_ortho_planes.append((area, n))

        # For each candidate primary spindle axis a in (X, Y, Z), count substantial planar faces (area >= 120 mm^2)
        # that are tilted relative to axis a (neither parallel |n[a]| >= 0.985 nor vertical wall |n[a]| <= 0.05).
        tilted_counts = []
        for axis_idx in (0, 1, 2):
            cnt = sum(
                1
                for area, n in raw_non_ortho_planes
                if area >= 120.0 and 0.05 < abs(float(n[axis_idx])) < 0.985
            )
            tilted_counts.append(cnt)
        oblique_planes = min(tilted_counts) if tilted_counts else 0
        contour_wall_planes = len(raw_non_ortho_planes) - oblique_planes

        bspline_area = sum(a for k, a in area_by_type.items() if "bspline" in k.lower())
        sphere_area = area_by_type.get("Sphere", 0.0)
        torus_area = area_by_type.get("Torus", 0.0)
        freeform_area = bspline_area + sphere_area
        revolved_area = area_by_type.get("Cylinder", 0.0) + area_by_type.get("Cone", 0.0) + torus_area

        return {
            "body_count": len(vols),
            "face_count": len(surfs),
            "total_surface_area_mm2": round(total_area, 2),
            "face_counts_by_type": count_by_type,
            "freeform_area_pct": round((freeform_area / max(total_area, 1e-9)) * 100.0, 2),
            "bspline_area_pct": round((bspline_area / max(total_area, 1e-9)) * 100.0, 2),
            "sphere_area_pct": round((sphere_area / max(total_area, 1e-9)) * 100.0, 2),
            "torus_area_pct": round((torus_area / max(total_area, 1e-9)) * 100.0, 2),
            "revolved_area_pct": round((revolved_area / max(total_area, 1e-9)) * 100.0, 2),
            "planar_ortho_directions": sorted(ortho_dirs),
            "oblique_plane_count": oblique_planes,
            "contour_wall_plane_count": max(0, contour_wall_planes),
            "min_curved_radius_mm": round(min(small_curved_radii), 3) if small_curved_radii else None,
        }
    finally:
        try:
            if gmsh.isInitialized():
                gmsh.clear()
                gmsh.finalize()
        except Exception:
            pass
        gc.collect()


def estimate_cnc_manufacturing(
    step_path: str | Path,
    *,
    material: str = "6061_T6",
    quantities: list[int] | None = None,
    tolerance_tier: str = "standard",
    hourly_rate_usd: float | None = None,
    currency: str = "USD",
    fx_cny_per_usd: float = 7.2,
    stock_allowance_mm: float = 5.0,
) -> dict[str, Any]:
    """Run B-rep driven CNC process planning, cycle-time estimation, batch quoting, and DFC analysis."""
    sp = Path(step_path).resolve()
    if not sp.is_file():
        raise FileNotFoundError(f"STEP 文件不存在：{sp}")

    mat_id, mat = _resolve_cnc_material(material)
    tier_key = str(tolerance_tier or "standard").strip().lower()
    if tier_key not in _TOLERANCE_TIERS:
        raise ValueError(f"tolerance_tier 仅支持 standard / precision / tight，收到 {tolerance_tier!r}")
    tier = _TOLERANCE_TIERS[tier_key]

    cur = str(currency or "USD").strip().upper()
    if cur not in {"USD", "CNY"}:
        raise ValueError(f"currency 仅支持 USD / CNY，收到 {currency!r}")
    fx = float(fx_cny_per_usd) if cur == "CNY" else 1.0

    qtys = sorted({max(1, int(q)) for q in (quantities or [1, 10, 100, 1000])})

    # 1. Exact B-rep geometry & hole audit
    meas = occ_acceptance.measure_step_geometry(sp)
    topo = _inspect_brep_machining_topology(sp)

    dims = [float(x) for x in (meas.get("dims_mm") or [10.0, 10.0, 10.0])]
    part_vol_mm3 = float(meas.get("volume_mm3") or 0.0)
    part_vol_cm3 = part_vol_mm3 / 1000.0
    surf_area_cm2 = float(topo["total_surface_area_mm2"]) / 100.0
    holes = meas.get("holes") or []
    bosses = meas.get("bosses") or []

    # 2. Cluster hole axes -> approach directions & oblique detection
    hole_ortho_axes: set[str] = set()
    oblique_holes: list[dict[str, Any]] = []
    min_hole_d = math.inf
    total_hole_depth = 0.0
    for h in holes:
        ax_vec = np.asarray(h.get("axis_vec") or [0.0, 0.0, 1.0], dtype=np.float64)
        nl = float(np.linalg.norm(ax_vec))
        if nl > 1e-9:
            ax_vec = ax_vec / nl
        d_mm = float(h.get("diameter_mm") or 0.0)
        dep_mm = float(h.get("depth_mm") or 0.0)
        if d_mm > 0:
            min_hole_d = min(min_hole_d, d_mm)
        total_hole_depth += max(dep_mm, 0.0)
        k_max = int(np.argmax(np.abs(ax_vec)))
        if abs(ax_vec[k_max]) >= 0.985:
            hole_ortho_axes.add(("X", "Y", "Z")[k_max])
        else:
            oblique_holes.append({
                "diameter_mm": round(d_mm, 2),
                "depth_mm": round(dep_mm, 2),
                "axis_vec": [round(float(v), 4) for v in ax_vec],
            })

    # 3. Determine machining class, setup count & non-billet process advisory (v1.7.1)
    # Check if predominantly axisymmetric turned part (shaft/bushing/flange)
    sorted_dims = sorted(dims)
    bbox_vol_mm3 = max(dims[0] * dims[1] * dims[2], 1.0)
    bbox_fill_ratio = part_vol_mm3 / bbox_vol_mm3
    surf_to_vol_ratio = float(topo["total_surface_area_mm2"]) / max(part_vol_mm3, 1.0)
    near_square_cross = abs(sorted_dims[0] - sorted_dims[1]) <= max(2.0, 0.08 * max(sorted_dims[1], 1.0))
    near_cube = (sorted_dims[2] / max(sorted_dims[0], 0.1)) <= 1.06

    # Detect non-billet geometries (precision balls, helical springs, 3D bent hollow tubes)
    alt_advisory: dict[str, Any] | None = None
    sphere_pct = float(topo.get("sphere_area_pct") or 0.0)
    bspline_pct = float(topo.get("bspline_area_pct") or 0.0)
    torus_cnt = int((topo.get("face_counts_by_type") or {}).get("Torus", 0))
    if sphere_pct >= 90.0 and near_cube:
        alt_advisory = {
            "category": "COTS_BEARING_BALL",
            "recommended_process": "COTS Standard Ball / Cold Heading + Precision Lapping",
            "reason": (
                f"检测到纯球体几何（球面占比 {sphere_pct:.1f}%，填充率 {bbox_fill_ratio:.3f}）："
                "建议直接外购 GB/T 308 精密钢球/陶瓷球，切勿从实心棒料 CNC 车铣（可降本 95%+）。"
            ),
        }
    elif bspline_pct >= 75.0 and bbox_fill_ratio <= 0.22 and surf_to_vol_ratio >= 0.9 and len(holes) == 0:
        alt_advisory = {
            "category": "CNC_SPRING_COILING",
            "recommended_process": "CNC Wire Coiling + End Grinding (Spring Forming)",
            "reason": (
                f"检测到螺旋绕丝/弹簧几何（B-Spline 占比 {bspline_pct:.1f}%，填充率 {bbox_fill_ratio:.3f}，"
                f"比表面积 {surf_to_vol_ratio:.2f} mm⁻¹）：建议采用数控卷簧机绕制+端面磨平，切勿按实心块料 5 轴 CNC 铣削估算。"
            ),
        }
    elif torus_cnt >= 2 and topo["revolved_area_pct"] >= 70.0 and bbox_fill_ratio <= 0.14 and surf_to_vol_ratio >= 0.45:
        alt_advisory = {
            "category": "CNC_TUBE_BENDING",
            "recommended_process": "CNC Mandrel Tube Bending + Brazed/Welded Flanges",
            "reason": (
                f"检测到 3D 空间折弯空心管路（含 {torus_cnt} 处弯管环面，填充率 {bbox_fill_ratio:.4f}，"
                f"比表面积 {surf_to_vol_ratio:.2f} mm⁻¹）：建议采用标准无缝管数控弯管+端头焊接法兰工艺，切勿从实心块料 CNC 掏空（可降本 85%+）。"
            ),
        }

    is_turned = (
        topo["revolved_area_pct"] >= 62.0
        and near_square_cross
        and len(oblique_holes) == 0
        and topo["freeform_area_pct"] < 8.0
        and (alt_advisory is None or alt_advisory["category"] != "CNC_TUBE_BENDING")
    )

    has_oblique = (len(oblique_holes) > 0) or (topo["oblique_plane_count"] >= 2)
    if is_turned:
        has_off_axis_holes = len(hole_ortho_axes) > 1 or len(holes) >= 2
        machining_class = "CNC Turning + Live Tooling" if has_off_axis_holes else "2-Axis CNC Turning"
        setup_count = 2 if (len(holes) > 0 or len(bosses) > 2) else 1
        default_rate_usd = 72.0 if has_off_axis_holes else 58.0
    elif has_oblique or topo["freeform_area_pct"] >= 18.0:
        machining_class = "5-Axis Simultaneous / 3+2 Indexed CNC"
        setup_count = 2 if len(hole_ortho_axes) >= 2 else 1
        default_rate_usd = 115.0
    else:
        n_hole_axes = len(hole_ortho_axes)
        if n_hole_axes <= 1 and len(topo["planar_ortho_directions"]) <= 4:
            machining_class = "3-Axis CNC Milling (Standard)"
            setup_count = 2 if (len(holes) > 0 or topo["face_count"] > 14) else 1
            default_rate_usd = 65.0
        else:
            machining_class = "3-Axis Multi-Setup / 4-Axis Indexed Milling"
            setup_count = max(2, min(6, n_hole_axes + 1))
            default_rate_usd = 78.0

    rate_usd = float(hourly_rate_usd) if hourly_rate_usd is not None else default_rate_usd

    # 4. Stock billet & Buy-to-Fly ratio
    allow = max(1.0, float(stock_allowance_mm))
    if is_turned:
        od_stock = math.ceil((sorted_dims[1] + 2.0 * allow) / 5.0) * 5.0
        len_stock = math.ceil((sorted_dims[2] + 2.0 * allow) / 5.0) * 5.0
        stock_vol_mm3 = 0.25 * math.pi * (od_stock ** 2) * len_stock
        stock_desc = f"Round Bar Ø{od_stock:g} × {len_stock:g} mm"
        stock_dims = [od_stock, od_stock, len_stock]
    else:
        sx = math.ceil((dims[0] + 2.0 * allow) / 5.0) * 5.0
        sy = math.ceil((dims[1] + 2.0 * allow) / 5.0) * 5.0
        sz = math.ceil((dims[2] + 2.0 * allow) / 5.0) * 5.0
        stock_vol_mm3 = sx * sy * sz
        stock_desc = f"Rectangular Billet {sx:g} × {sy:g} × {sz:g} mm"
        stock_dims = [sx, sy, sz]

    removed_vol_mm3 = max(0.0, stock_vol_mm3 - part_vol_mm3)
    removed_vol_cm3 = removed_vol_mm3 / 1000.0
    buy_to_fly = stock_vol_mm3 / max(part_vol_mm3, 1.0)
    part_mass_kg = part_vol_mm3 * 1e-9 * mat["density_kg_m3"]
    stock_mass_kg = stock_vol_mm3 * 1e-9 * mat["density_kg_m3"]
    material_cost_usd = max(1.5, stock_mass_kg * mat["billet_usd_per_kg"])

    # 5. Physics-based cycle time (minutes/part)
    # Tight internal radii force smaller endmills -> slower roughing/finishing
    min_r = topo.get("min_curved_radius_mm")
    tool_r_factor = 1.0
    if min_r is not None and min_r < 3.0:
        tool_r_factor = min(2.2, 3.0 / max(min_r, 0.8))

    roughing_min = (removed_vol_cm3 / mat["mrr_cm3_min"]) * (1.0 + 0.15 * max(0, setup_count - 1))
    freeform_pen = 1.0 + (topo["freeform_area_pct"] / 100.0) * 1.4
    finishing_min = (surf_area_cm2 / mat["finish_cm2_min"]) * tier["finish_mult"] * tool_r_factor * freeform_pen
    drilling_min = (total_hole_depth / mat["drill_mm_min"]) + len(holes) * 0.14 + len(oblique_holes) * 0.45
    unique_hole_ds = len({round(float(h.get("diameter_mm") or 0.0), 1) for h in holes})
    n_tools = 2 + min(8, unique_hole_ds) + (1 if (min_r is not None and min_r < 3.0) else 0)
    tool_change_min = n_tools * 0.16
    load_unload_min = 0.75 + 0.35 * setup_count
    cycle_time_min = roughing_min + finishing_min + drilling_min + tool_change_min + load_unload_min

    # Non-recurring CAM programming + fixture setup time (minutes per batch)
    cam_prog_min = 25.0 + 12.0 * setup_count + (25.0 if has_oblique else 0.0) + (20.0 if topo["freeform_area_pct"] >= 15.0 else 0.0)
    fixture_setup_min = 18.0 * setup_count
    total_nre_min = cam_prog_min + fixture_setup_min
    nre_cost_usd = (total_nre_min / 60.0) * rate_usd

    # 6. Multi-quantity batch quotes
    quotes: list[dict[str, Any]] = []
    for qty in qtys:
        # Learning-curve / bulk material discount at higher volumes
        mat_disc = 1.0 if qty < 10 else (0.90 if qty < 100 else (0.80 if qty < 500 else 0.72))
        eff_cycle_min = cycle_time_min * (1.0 if qty < 10 else (0.94 if qty < 100 else 0.88))
        machining_usd = (eff_cycle_min / 60.0) * rate_usd
        insp_usd = (tier["insp_min"] / 60.0) * 55.0 * (1.0 if qty < 20 else 0.35)
        nre_per_part_usd = nre_cost_usd / qty
        scrap_mult = 1.0 + tier["scrap_pct"] / 100.0
        unit_usd = (material_cost_usd * mat_disc + machining_usd + insp_usd + nre_per_part_usd) * scrap_mult
        quotes.append({
            "qty": qty,
            "currency": cur,
            "unit_cost": round(unit_usd * fx, 2),
            "batch_total": round(unit_usd * qty * fx, 2),
            "breakdown_per_part": {
                "material": round(material_cost_usd * mat_disc * fx, 2),
                "machining": round(machining_usd * fx, 2),
                "setup_cam_amortized": round(nre_per_part_usd * fx, 2),
                "inspection": round(insp_usd * fx, 2),
            },
        })

    # 7. Actionable Design-for-Cost (DFC) recommendations
    dfc_tips: list[str] = []
    if alt_advisory is not None:
        dfc_tips.append(f"[非块料工艺推荐 · {alt_advisory['recommended_process']}] {alt_advisory['reason']}")
    if buy_to_fly >= 3.5:
        dfc_tips.append(
            f"高材料去除率（Buy-to-Fly = {buy_to_fly:.2f}×，去除体积 {removed_vol_cm3:.1f} cm³）："
            "批量 >= 100 件时建议改用近净成形铸造/锻造/型材毛坯二次机加，可显著降低粗加工工时与料损。"
        )
    if len(oblique_holes) > 0:
        dfc_tips.append(
            f"检测到 {len(oblique_holes)} 处非正交斜向孔（触发 5 轴/3+2 定位装夹）：若功能允许改为正交轴向孔，可降级为标准 3 轴加工（机时费率约降 35%）。"
        )
    if min_r is not None and min_r < 2.5:
        dfc_tips.append(
            f"检测到较小曲面/内拐角半径 R{min_r:.2f} mm（精加工惩罚系数 ×{tool_r_factor:.2f}）：若非关键装配清角，建议放大至 R3.0~R4.0 mm 以换用更大直径立铣刀。"
        )
    if setup_count >= 3 and not is_turned:
        dfc_tips.append(
            f"当前至少需要 {setup_count} 次翻面装夹（正交孔轴向 {sorted(hole_ortho_axes)}）：合并特征朝向至 1~2 个主面可大幅压缩装夹与换序成本。"
        )
    if mat_id in ("304", "Ti6Al4V"):
        dfc_tips.append(
            f"难加工材料 {mat['name']}（切削率仅为 6061 铝的 {mat['machinability_index']*100:.0f}%）：若无耐蚀/高温刚需，替换为 6061-T6 或 45 钢可成倍压缩加工费。"
        )
    if not dfc_tips:
        dfc_tips.append("结构紧凑、装夹面集中、材料去除率适中，具备良好的 CNC 经济性。")

    return {
        "ok": True,
        "engine": "aimr_cnc_cost_planner_v1",
        "sw_solver_calls": 0,
        "estimate_disclaimer": "Planning-grade B-rep machining & cost estimate (not a binding shop quote).",
        "estimated_at": datetime.now(timezone.utc).isoformat(),
        "step_path": str(sp),
        "material": {"material_id": mat_id, **mat},
        "tolerance_tier": {"tier": tier_key, **tier},
        "geometry_analysis": {
            "dims_mm": [round(v, 3) for v in dims],
            "part_volume_mm3": round(part_vol_mm3, 2),
            "part_mass_kg": round(part_mass_kg, 4),
            "bbox_fill_ratio": round(bbox_fill_ratio, 4),
            "surface_to_volume_ratio_mm_inv": round(surf_to_vol_ratio, 4),
            "surface_area_cm2": round(surf_area_cm2, 2),
            "hole_count": len(holes),
            "oblique_hole_count": len(oblique_holes),
            "hole_ortho_axes": sorted(hole_ortho_axes),
            "min_hole_diameter_mm": round(min_hole_d, 2) if math.isfinite(min_hole_d) else None,
            **topo,
        },
        "process_plan": {
            "machining_class": machining_class,
            "estimated_setups": setup_count,
            "estimated_tools": n_tools,
            "stock_description": stock_desc,
            "stock_dims_mm": stock_dims,
            "stock_mass_kg": round(stock_mass_kg, 4),
            "removed_volume_cm3": round(removed_vol_cm3, 2),
            "buy_to_fly_ratio": round(buy_to_fly, 2),
            "hourly_rate": round(rate_usd * fx, 2),
            "currency": cur,
            "non_billet_process_detected": alt_advisory is not None,
            "alternative_process_advisory": alt_advisory,
        },
        "cycle_time_min": {
            "roughing": round(roughing_min, 2),
            "finishing": round(finishing_min, 2),
            "drilling_boring": round(drilling_min, 2),
            "tool_changes": round(tool_change_min, 2),
            "load_unload": round(load_unload_min, 2),
            "total_per_part": round(cycle_time_min, 2),
            "cam_and_setup_nre_total": round(total_nre_min, 1),
        },
        "batch_quotes": quotes,
        "dfc_recommendations": dfc_tips,
    }
