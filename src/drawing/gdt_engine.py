# -*- coding: utf-8 -*-
"""Authoritative GB/T 1800.2 (ISO 286-2) Fits, 3-2-1 Datums, GD&T & Layout Engine (v4.6 P2 Modular Facade).

Modular architecture (100% backward-compatible public facade):
  - `gb_tolerance_standards.py`: ISO 286-2 / GB/T 1800.2 fit tables, GB/T 1804-2000 precision
    linkage, and material/process confirmation gates.
  - `part_dim_extractor.py`: B-rep part classifier, shop-floor feature/fillet/chamfer/thread
    dimension extractor, and drawing completeness auditor.
  - `gdt_engine.py`: 3-2-1 datum & GD&T drawing spec builder (`build_shop_floor_drawing_spec`),
    deterministic anti-overlap GB A3 layout planner (`plan_anti_overlap_a3_layout`), and facade re-exports.

Zero SolidWorks COM calls (`sw_solver_calls = 0`).
"""

from __future__ import annotations

import math
import re
from typing import Any

try:
    from core import manufacturing_primitives as mfg_prim
    from drawing.gb_tolerance_standards import (
        GB1804_LINEAR_TABLE_MM,
        GDT_SYMBOLS,
        SUPPORTED_HOLE_FITS,
        SUPPORTED_SHAFT_FITS,
        SURFACE_ROUGHNESS_GRADES,
        _FIT_CODE_RE,
        _GB1804_SIZE_BANDS,
        _HOLE_EXACT_UPPER_ES_UM,
        _HOLE_LOWER_EI_UM,
        _ISO_SIZE_BANDS,
        _IT_TABLE_UM,
        _SHAFT_LOWER_EI_UM,
        _SHAFT_UPPER_ES_UM,
        _UNCONFIRMED_TOKENS,
        _UNTRUSTED_MATERIAL_SOURCES,
        _decimal_places_of,
        _detect_condition_ht_conflict,
        _fmt_num,
        _size_band_index,
        evaluate_gb1800_fit_pair,
        format_dimension_with_tolerance,
        get_gdt_catalog,
        is_confirmed_manufacturing_value,
        lookup_gb1800_limit,
        lookup_gb1804_general_tolerance,
        match_feature_tolerance,
        resolve_dimension_precision_policy,
        resolve_manufacturing_process_spec,
        resolve_material_confirmation,
    )
    from drawing.part_dim_extractor import (
        _FACE_CODE_MAP,
        _cluster_coords,
        _extract_holes_from_instruction,
        _resolve_machining_face,
        audit_production_drawing_completeness,
        classify_part_geometry,
        extract_manufacturing_dimensions,
    )
except ImportError:
    from src.core import manufacturing_primitives as mfg_prim
    from src.drawing.gb_tolerance_standards import (
        GB1804_LINEAR_TABLE_MM,
        GDT_SYMBOLS,
        SUPPORTED_HOLE_FITS,
        SUPPORTED_SHAFT_FITS,
        SURFACE_ROUGHNESS_GRADES,
        _FIT_CODE_RE,
        _GB1804_SIZE_BANDS,
        _HOLE_EXACT_UPPER_ES_UM,
        _HOLE_LOWER_EI_UM,
        _ISO_SIZE_BANDS,
        _IT_TABLE_UM,
        _SHAFT_LOWER_EI_UM,
        _SHAFT_UPPER_ES_UM,
        _UNCONFIRMED_TOKENS,
        _UNTRUSTED_MATERIAL_SOURCES,
        _decimal_places_of,
        _detect_condition_ht_conflict,
        _fmt_num,
        _size_band_index,
        evaluate_gb1800_fit_pair,
        format_dimension_with_tolerance,
        get_gdt_catalog,
        is_confirmed_manufacturing_value,
        lookup_gb1800_limit,
        lookup_gb1804_general_tolerance,
        match_feature_tolerance,
        resolve_dimension_precision_policy,
        resolve_manufacturing_process_spec,
        resolve_material_confirmation,
    )
    from src.drawing.part_dim_extractor import (
        _FACE_CODE_MAP,
        _cluster_coords,
        _extract_holes_from_instruction,
        _resolve_machining_face,
        audit_production_drawing_completeness,
        classify_part_geometry,
        extract_manufacturing_dimensions,
    )


# ===========================================================================
# 3. Automatic 3-2-1 Datums, GD&T Frames & Roughness Ladder Planner
# ===========================================================================
def build_shop_floor_drawing_spec(
    *,
    part_name: str,
    drawing_no: str = "",
    part_type: str = "auto",  # shaft | sheet_metal | housing_plate | gear_hub | auto
    material: str = "",
    supply_condition: str = "",
    mass_kg: float | None = None,
    bbox_mm: list[float] | tuple[float, float, float] | None = None,
    instruction: dict[str, Any] | None = None,
    step_measurement: dict[str, Any] | None = None,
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
) -> dict[str, Any]:
    """Compile a shop-floor drawing & GD&T contract with R9.2/R10.2/R11.1-R11.4 feature dims, tolerance precision & confirmation gates."""
    instr = instruction if isinstance(instruction, dict) else {}
    feats = instr.get("features") if isinstance(instr.get("features"), list) else []
    mfg = instr.get("manufacturing") if isinstance(instr.get("manufacturing"), dict) else {}
    drw_blk = instr.get("drawing") if isinstance(instr.get("drawing"), dict) else {}
    proc_signoff = mfg.get("process_confirmation") if isinstance(mfg.get("process_confirmation"), dict) else {}

    eff_confirmed_by = str(confirmed_by or proc_signoff.get("confirmed_by") or mfg.get("confirmed_by") or "").strip()
    eff_unk_ack = bool(
        unknown_grade_acknowledged
        or proc_signoff.get("unknown_grade_acknowledged")
        or mfg.get("unknown_grade_acknowledged")
    )
    eff_custom_dens = custom_density_kg_m3
    if eff_custom_dens is None and isinstance(mfg.get("density_kg_m3"), (int, float)) and float(mfg["density_kg_m3"]) > 0:
        eff_custom_dens = float(mfg["density_kg_m3"])

    # Determine exact material value AND provenance source (never promote unverified drawing.material drafts!)
    if is_confirmed_manufacturing_value(material):
        raw_mat = material
        eff_mat_source = str(material_source or "explicit_arg").strip()
    elif is_confirmed_manufacturing_value(mfg.get("material")):
        raw_mat = mfg.get("material")
        eff_mat_source = str(material_source or mfg.get("material_source") or "instruction_manufacturing").strip()
    elif is_confirmed_manufacturing_value(drw_blk.get("material")):
        raw_mat = drw_blk.get("material")
        eff_mat_source = str(material_source or "instruction_drawing_draft").strip()
    else:
        raw_mat = ""
        eff_mat_source = "unconfirmed"

    if is_confirmed_manufacturing_value(supply_condition):
        raw_cond = supply_condition
        eff_cond_source = str(supply_condition_source or "explicit_arg").strip()
    elif is_confirmed_manufacturing_value(mfg.get("supply_condition")):
        raw_cond = mfg.get("supply_condition")
        eff_cond_source = str(supply_condition_source or mfg.get("supply_condition_source") or "instruction_manufacturing").strip()
    else:
        raw_cond = ""
        eff_cond_source = str(supply_condition_source or "").strip()

    if is_confirmed_manufacturing_value(heat_treatment):
        raw_ht = heat_treatment
        eff_ht_source = str(heat_treatment_source or "explicit_arg").strip()
    elif is_confirmed_manufacturing_value(mfg.get("heat_treatment")):
        raw_ht = mfg.get("heat_treatment")
        eff_ht_source = str(heat_treatment_source or mfg.get("heat_treatment_source") or "instruction_manufacturing").strip()
    else:
        raw_ht = ""
        eff_ht_source = str(heat_treatment_source or "").strip()

    if is_confirmed_manufacturing_value(surface_finish):
        raw_sf = surface_finish
        eff_sf_source = str(surface_finish_source or "explicit_arg").strip()
    elif is_confirmed_manufacturing_value(mfg.get("surface_finish")):
        raw_sf = mfg.get("surface_finish")
        eff_sf_source = str(surface_finish_source or mfg.get("surface_finish_source") or "instruction_manufacturing").strip()
    else:
        raw_sf = ""
        eff_sf_source = str(surface_finish_source or "").strip()

    if is_confirmed_manufacturing_value(general_tolerance):
        raw_tol = general_tolerance
        eff_tol_source = str(general_tolerance_source or "explicit_arg").strip()
    elif is_confirmed_manufacturing_value(mfg.get("general_tolerance")):
        raw_tol = mfg.get("general_tolerance")
        eff_tol_source = str(general_tolerance_source or mfg.get("general_tolerance_source") or "instruction_manufacturing").strip()
    else:
        raw_tol = ""
        eff_tol_source = str(general_tolerance_source or "").strip()

    proc_spec = resolve_manufacturing_process_spec(
        raw_material=raw_mat,
        material_source=eff_mat_source,
        supply_condition=raw_cond,
        supply_condition_source=eff_cond_source,
        heat_treatment=raw_ht,
        heat_treatment_source=eff_ht_source,
        surface_finish=raw_sf,
        surface_finish_source=eff_sf_source,
        general_tolerance=raw_tol,
        general_tolerance_source=eff_tol_source,
        confirmed_by=eff_confirmed_by,
        unknown_grade_acknowledged=eff_unk_ack,
        custom_density_kg_m3=eff_custom_dens,
        confirm_handbook_defaults=confirm_handbook_defaults,
    )
    mat_eval = proc_spec["material_eval"]
    pfields = proc_spec["fields"]

    mat_confirmed = bool(pfields["grade"]["confirmed"])
    cond_confirmed = bool(pfields["supply_condition"]["confirmed"])
    ht_confirmed = bool(pfields["heat_treatment"]["confirmed"])
    sf_confirmed = bool(pfields["surface_finish"]["confirmed"])
    tol_confirmed = bool(pfields["general_tolerance"]["confirmed"])
    fits_confirmed = bool(custom_fits) or bool(mfg.get("fits")) or bool(confirm_handbook_defaults)

    mat_str = str(pfields["grade"]["display"])
    cond_str = str(pfields["supply_condition"]["value"] or "")
    drw_no = str(drawing_no or mfg.get("drawing_no") or f"AIMR-{part_name[:14]}")
    ht_str = str(pfields["heat_treatment"]["value"] or "") if ht_confirmed else ""
    sf_str = str(pfields["surface_finish"]["value"] or "") if sf_confirmed else ""
    gen_tol = str(pfields["general_tolerance"]["display"])

    unconfirmed_fields = list(proc_spec["unconfirmed_fields"])
    mfg_confirmation = {
        "material_confirmed": mat_confirmed,
        "material_base_grade": pfields["grade"]["value"],
        "material_source": pfields["grade"]["source"],
        "material_grade_status": mat_eval["grade_status"],
        "material_known_in_catalog": mat_eval["known_in_catalog"],
        "unknown_grade_acknowledged": mat_eval["unknown_grade_acknowledged"],
        "supply_condition": cond_str,
        "supply_condition_confirmed": cond_confirmed,
        "supply_condition_source": pfields["supply_condition"]["source"],
        "density_kg_m3": mat_eval["density_kg_m3"],
        "density_source": mat_eval["density_source"],
        "heat_treatment_confirmed": ht_confirmed,
        "heat_treatment_source": pfields["heat_treatment"]["source"],
        "general_tolerance_confirmed": tol_confirmed,
        "general_tolerance_source": pfields["general_tolerance"]["source"],
        "surface_finish_confirmed": sf_confirmed,
        "surface_finish_source": pfields["surface_finish"]["source"],
        "fits_confirmed": fits_confirmed,
        "confirmed_by": eff_confirmed_by,
        "fields": pfields,
        "conflicts": list(proc_spec["conflicts"]),
        "all_core_confirmed": not unconfirmed_fields,
        "unconfirmed_fields": unconfirmed_fields,
        "formal_release_allowed": bool(proc_spec["formal_release_allowed"]),
        "blocker_messages": list(proc_spec["blocker_messages"]),
    }

    bb = [round(float(x), 3) for x in (bbox_mm or (100.0, 60.0, 40.0))[:3]]
    # R12.4: Always classify real 3D B-rep geometry; when part_type=='auto', drive archetype from real geometry (never name-hacks!)
    geom_cls = classify_part_geometry(
        step_measurement,
        instruction=instr,
        bbox_mm=bb,
        part_name=part_name,
    )
    ptype = str(part_type or "auto").strip().lower()
    if ptype == "auto":
        ptype = str(geom_cls["part_type"])

    all_dim_tols = [
        *(dimension_tolerances or []),
        *(mfg.get("dimension_tolerances") if isinstance(mfg.get("dimension_tolerances"), list) else []),
    ]
    all_user_fits = [
        *(custom_fits or []),
        *(mfg.get("fits") if isinstance(mfg.get("fits"), list) else []),
    ]
    precision_policy = resolve_dimension_precision_policy(
        gen_tol if tol_confirmed else "",
        tol_confirmed=tol_confirmed,
        custom_fits=all_user_fits,
        dimension_tolerances=all_dim_tols,
    )

    mfg_dims = extract_manufacturing_dimensions(step_measurement, instr, bbox_mm=bb, precision_policy=precision_policy)

    datums: list[dict[str, str]] = []
    gdt_frames: list[dict[str, Any]] = []
    fit_callouts: list[dict[str, Any]] = []
    roughness_spec: dict[str, Any] = {}
    detail_views: list[dict[str, Any]] = []
    tech_notes: list[str] = []

    tol_note = (
        f"1. 未注线性及角度尺寸公差按 {gen_tol} 执行；未注形位公差按 GB/T 1184-K 执行。"
        if tol_confirmed
        else "1. 未注尺寸与形位公差：待确认（设计未指定公差标准，禁止默认按 GB/T 1804-m 投产）。"
    )
    sf_note = (
        f"表面处理：{sf_str}"
        if sf_str
        else ("表面处理：待确认（未指定表面处理要求，发厂前请确认）。" if not sf_confirmed else "表面处理：按默认防锈处理。")
    )
    frame_origin = "confirmed_default" if confirm_handbook_defaults else "suggested_reference"

    if ptype == "shaft":
        datums = [
            {"label": "A", "feature": "左端轴承支承轴颈中心线", "role": "主定位轴线 (4 DOF)"},
            {"label": "B", "feature": "右端轴承支承轴颈中心线", "role": "公共基准轴线 A-B"},
            {"label": "C", "feature": "主定位轴肩端面", "role": "轴向定位基准 (1 DOF)"},
        ]
        undercuts = [f for f in feats if f.get("op") == "shaft_undercut"]
        meas_steps = list(mfg_dims.get("steps") or [])
        coax_bores = list(mfg_dims.get("coaxial_bores") or [])
        if undercuts:
            j_dia = float(undercuts[0]["shaft_diameter"])
            sh_dia = float(undercuts[0].get("shoulder_diameter") or max(bb[0], bb[1]))
        elif meas_steps:
            # R12.4: Use real measured B-rep step diameters instead of fabricated bbox heuristics!
            step_dias = sorted({round(float(s["diameter_mm"]), 3) for s in meas_steps if float(s.get("diameter_mm") or 0) > 0})
            j_dia = step_dias[0]
            sh_dia = step_dias[-1]
        else:
            j_dia = round(min(bb[0], bb[1]) * 0.8, 1)
            sh_dia = round(max(bb[0], bb[1]), 1)
        fit_code = "m6" if j_dia >= 45.0 else "k6"
        fit_callouts.append({
            "feature": "轴承配合轴颈",
            **lookup_gb1800_limit(j_dia, fit_code),
            "ra_um": 0.8,
            "confirmed": bool(confirm_handbook_defaults),
            "origin": frame_origin,
        })
        if abs(sh_dia - j_dia) > 0.2:
            fit_callouts.append({
                "feature": "轴肩定位外圆",
                **lookup_gb1800_limit(sh_dia, "h9"),
                "ra_um": 3.2,
                "confirmed": bool(confirm_handbook_defaults),
                "origin": frame_origin,
            })
        if coax_bores:
            cb_d = float(coax_bores[0]["diameter_mm"])
            fit_callouts.append({
                "feature": "中心同轴内孔",
                **lookup_gb1800_limit(cb_d, "H7"),
                "ra_um": 1.6,
                "confirmed": bool(confirm_handbook_defaults),
                "origin": frame_origin,
            })
        gdt_frames = [
            {"characteristic": "cylindricity", "symbol": "⌭", "name_zh": "圆柱度", "tolerance_mm": 0.008, "datums": [], "target": f"轴承轴颈 Ø{j_dia:g}{fit_code}", "frame_text": "⌭ | 0.008", "confirmed": bool(confirm_handbook_defaults), "origin": frame_origin},
            {"characteristic": "runout", "symbol": "↗", "name_zh": "径向圆跳动", "tolerance_mm": 0.015, "datums": ["A-B"], "target": f"传动/齿轮配合段 Ø{sh_dia:g}", "frame_text": "↗ | 0.015 | A-B", "confirmed": bool(confirm_handbook_defaults), "origin": frame_origin},
            {"characteristic": "perpendicularity", "symbol": "⊥", "name_zh": "端面垂直度", "tolerance_mm": 0.015, "datums": ["A-B"], "target": "轴承定位轴肩端面 C", "frame_text": "⊥ | 0.015 | A-B", "confirmed": bool(confirm_handbook_defaults), "origin": frame_origin},
        ]
        roughness_spec = {
            "default_ra_um": 3.2,
            "bearing_journal_ra_um": 0.8,
            "shoulder_face_ra_um": 1.6,
            "non_machined_ra_um": 6.3,
            "confirmed": bool(confirm_handbook_defaults),
            "summary_callout": (
                "其余 Ra 3.2（轴承位 Ra 0.8 / 轴肩端面 Ra 1.6）"
                if confirm_handbook_defaults
                else "参考建议：其余 Ra 3.2（待确认）"
            ),
        }
        for ui, uc in enumerate(undercuts, 1):
            detail_views.append({
                "id": f"DETAIL_{ui}",
                "title": f"局部放大 {chr(72 + ui)} (5:1) — GB/T 6403.5 Form {uc.get('form', 'F')} 砂轮越程槽",
                "scale": "5:1",
                "shaft_diameter_mm": uc.get("shaft_diameter"),
                "shoulder_diameter_mm": uc.get("shoulder_diameter"),
                "bearing_code": uc.get("bearing_code"),
                "form": uc.get("form", "F"),
            })
        ht_note = (
            f"2. 热处理：{ht_str or '调质处理 220~250 HBS'}，不得有裂纹、夹渣等冶金缺陷。"
            if ht_confirmed
            else "2. 热处理：待确认（未指定热处理要求，禁止默认按调质/淬火加工）。"
        )
        tech_notes = [
            tol_note,
            ht_note,
            f"3. 轴承安装轴颈（Ø{j_dia:g}）配合与粗糙度请按签审后的配合代号及 Ra 要求精磨加工。",
            "4. 磨削砂轮越程槽按 GB/T 6403.5-2008 加工，过渡光滑无刀痕。",
            f"5. 锐边去毛刺倒钝；{sf_note}",
        ]

    elif ptype == "sheet_metal":
        sm_feats = [f for f in feats if f.get("op") == "sheet_metal_base"]
        sm0 = sm_feats[0] if sm_feats else {}
        t_mm = float(sm0.get("thickness") or 2.0)
        r_mm = float(sm0.get("bend_radius") or t_mm)
        k_fac = float(sm0.get("k_factor") or 0.42)
        datums = [
            {"label": "A", "feature": "主安装底板贴合面", "role": "第一基准面 (3 DOF)"},
            {"label": "B", "feature": "折弯基准直边", "role": "第二定位边 (2 DOF)"},
            {"label": "C", "feature": "端面基准边/定位孔", "role": "第三定位基准 (1 DOF)"},
        ]
        gdt_frames = [
            {"characteristic": "flatness", "symbol": "⏥", "name_zh": "平面度", "tolerance_mm": 0.30, "datums": [], "target": "基准安装底面 A", "frame_text": "⏥ | 0.30", "confirmed": bool(confirm_handbook_defaults), "origin": frame_origin},
            {"characteristic": "perpendicularity", "symbol": "⊥", "name_zh": "折弯垂直度", "tolerance_mm": 0.50, "datums": ["A"], "target": "90° 折弯立边（折弯角 ±0.5°）", "frame_text": "⊥ | 0.50 | A", "confirmed": bool(confirm_handbook_defaults), "origin": frame_origin},
        ]
        roughness_spec = {
            "default_ra_um": 6.3,
            "confirmed": bool(confirm_handbook_defaults),
            "summary_callout": "板材原轧制面 Ra 6.3（激光割口去挂渣毛刺）" if confirm_handbook_defaults else "参考建议：板材原轧制面 Ra 6.3（待确认）",
        }
        detail_views.append({
            "id": "FLAT_PATTERN",
            "title": f"1:1 钣金展开参考（t={t_mm:g} mm, R={r_mm:g} mm, K={k_fac:g}）",
            "scale": "1:1",
            "thickness_mm": t_mm,
            "bend_radius_mm": r_mm,
            "k_factor": k_fac,
        })
        ht_note = f"2. 热处理：{ht_str}。" if ht_str else (
            "2. 热处理：无（冷轧钣金件默认不热处理）。" if confirm_handbook_defaults else "2. 热处理：待确认（未指定热处理要求）。"
        )
        tech_notes = [
            tol_note,
            ht_note,
            f"3. 板厚 t={t_mm:g} mm，内折弯半径 R={r_mm:g} mm，展开按中性层系数 K={k_fac:g}（详见随附 1:1 激光切割 _flat.dxf）。",
            "4. 激光下料割口须清除挂渣与氧化皮，所有锐边倒钝防割手。",
            f"5. {sf_note}",
        ]

    elif ptype == "gear_hub":
        coax_bores = list(mfg_dims.get("coaxial_bores") or [])
        bore_d = float(coax_bores[0]["diameter_mm"]) if coax_bores else round(min(bb[0], bb[1]) * 0.35, 1)
        datums = [
            {"label": "A", "feature": f"精密中心轴孔 Ø{bore_d:g}", "role": "主旋转基准轴线"},
            {"label": "B", "feature": "定位基准端面", "role": "轴向定位基准面"},
        ]
        fit_callouts.append({
            "feature": "中心基准孔",
            **lookup_gb1800_limit(bore_d, "H7"),
            "ra_um": 1.6,
            "confirmed": bool(confirm_handbook_defaults),
            "origin": frame_origin,
        })
        gdt_frames = [
            {"characteristic": "runout", "symbol": "↗", "name_zh": "径向圆跳动", "tolerance_mm": 0.020, "datums": ["A"], "target": "齿顶圆/外圆基准面", "frame_text": "↗ | 0.020 | A", "confirmed": bool(confirm_handbook_defaults), "origin": frame_origin},
            {"characteristic": "runout", "symbol": "↗", "name_zh": "端面圆跳动", "tolerance_mm": 0.015, "datums": ["A"], "target": "定位端面 B", "frame_text": "↗ | 0.015 | A", "confirmed": bool(confirm_handbook_defaults), "origin": frame_origin},
            {"characteristic": "symmetry", "symbol": "⌯", "name_zh": "键槽对称度", "tolerance_mm": 0.025, "datums": ["A"], "target": "内孔平键槽中心面", "frame_text": "⌯ | 0.025 | A", "confirmed": bool(confirm_handbook_defaults), "origin": frame_origin},
        ]
        roughness_spec = {
            "default_ra_um": 3.2,
            "bore_ra_um": 1.6,
            "tooth_flank_ra_um": 1.6,
            "confirmed": bool(confirm_handbook_defaults),
            "summary_callout": "其余 Ra 3.2（中心孔及齿面 Ra 1.6）" if confirm_handbook_defaults else "参考建议：其余 Ra 3.2（待确认）",
        }
        ht_note = (
            f"2. 热处理：{ht_str or '调质 220~260 HBS'}。"
            if ht_confirmed
            else "2. 热处理：待确认（未指定热处理要求，禁止默认按调质/淬火加工）。"
        )
        tech_notes = [
            tol_note,
            ht_note,
            "3. 轮齿与键槽配合精度须按确认后的公差标准检验。",
            f"4. 锐边去毛刺倒钝；{sf_note}",
        ]

    elif ptype == "bracket_housing":
        datums = [
            {"label": "A", "feature": "底板主安装贴合底面", "role": "第一基准面 (3 DOF)"},
            {"label": "B", "feature": "垂直立墙定位基准面", "role": "第二垂直基准 (2 DOF)"},
            {"label": "C", "feature": "侧端基准面/主定位孔", "role": "第三防转基准 (1 DOF)"},
        ]
        hgroups = list(mfg_dims.get("hole_groups") or [])
        if hgroups:
            hd = float(hgroups[0].get("diameter_mm") or 10.0)
            fit_callouts.append({
                "feature": f"参考定位孔 ({hgroups[0].get('setup_group_id', 'G1')})",
                **lookup_gb1800_limit(hd, "H7"),
                "ra_um": 1.6,
                "confirmed": bool(confirm_handbook_defaults),
                "origin": frame_origin,
            })
        gdt_frames = [
            {"characteristic": "flatness", "symbol": "⏥", "name_zh": "底面平面度", "tolerance_mm": 0.030, "datums": [], "target": "底板安装基准面 A", "frame_text": "⏥ | 0.030", "confirmed": bool(confirm_handbook_defaults), "origin": frame_origin},
            {"characteristic": "perpendicularity", "symbol": "⊥", "name_zh": "立墙垂直度", "tolerance_mm": 0.025, "datums": ["A"], "target": "垂直立墙定位面 B", "frame_text": "⊥ | 0.025 | A", "confirmed": bool(confirm_handbook_defaults), "origin": frame_origin},
            {"characteristic": "position", "symbol": "⌖", "name_zh": "多向孔系位置度", "tolerance_mm": 0.100, "datums": ["A", "B", "C"], "target": "底板及立墙多向孔群", "frame_text": "⌖ | Ø0.10 Ⓜ | A | B | C", "confirmed": bool(confirm_handbook_defaults), "origin": frame_origin},
        ]
        roughness_spec = {
            "default_ra_um": 3.2,
            "mating_face_ra_um": 1.6,
            "bore_ra_um": 1.6,
            "confirmed": bool(confirm_handbook_defaults),
            "summary_callout": "其余 Ra 3.2（安装底面及垂直立墙贴合面 Ra 1.6）" if confirm_handbook_defaults else "参考建议：其余 Ra 3.2（待确认）",
        }
        ht_note = (
            f"2. 热处理：{ht_str or '去应力退火'}。"
            if ht_confirmed
            else "2. 热处理：待确认（未指定热处理要求，禁止默认按退火/调质加工）。"
        )
        tech_notes = [
            tol_note,
            ht_note,
            "3. 多面机加工支座应以底面 A 为统一定位基准分序装夹加工，保证各向孔系垂直度与位置度。",
            f"4. 锐边去毛刺倒钝；{sf_note}",
        ]

    else:  # housing_plate (CNC milled block / flange / housing)
        datums = [
            {"label": "A", "feature": "底面主安装平面", "role": "第一基准面 (3 DOF)"},
            {"label": "B", "feature": "主定位销孔/侧基准面", "role": "第二定位基准 (2 DOF)"},
            {"label": "C", "feature": "辅助定位销孔/端面", "role": "第三防转基准 (1 DOF)"},
        ]
        hole_feats = [f for f in feats if f.get("op") == "hole"]
        if hole_feats:
            h0 = hole_feats[0]
            hd = float(h0.get("diameter") or 10.0)
            fit_callouts.append({
                "feature": f"参考定位孔 ({h0.get('id', 'H1')})",
                **lookup_gb1800_limit(hd, "H7"),
                "ra_um": 1.6,
                "confirmed": bool(confirm_handbook_defaults),
                "origin": frame_origin,
            })
        gdt_frames = [
            {"characteristic": "flatness", "symbol": "⏥", "name_zh": "底面平面度", "tolerance_mm": 0.030, "datums": [], "target": "底面安装基准 A", "frame_text": "⏥ | 0.030", "confirmed": bool(confirm_handbook_defaults), "origin": frame_origin},
            {"characteristic": "perpendicularity", "symbol": "⊥", "name_zh": "孔轴线垂直度", "tolerance_mm": 0.020, "datums": ["A"], "target": "主定位/安装孔", "frame_text": "⊥ | 0.020 | A", "confirmed": bool(confirm_handbook_defaults), "origin": frame_origin},
            {"characteristic": "position", "symbol": "⌖", "name_zh": "安装孔群位置度", "tolerance_mm": 0.100, "datums": ["A", "B", "C"], "target": "螺栓安装通孔/盲孔群", "frame_text": "⌖ | Ø0.10 Ⓜ | A | B | C", "confirmed": bool(confirm_handbook_defaults), "origin": frame_origin},
        ]
        roughness_spec = {
            "default_ra_um": 3.2,
            "mating_face_ra_um": 1.6,
            "bore_ra_um": 1.6,
            "confirmed": bool(confirm_handbook_defaults),
            "summary_callout": "其余 Ra 3.2（贴合面及定位孔 Ra 1.6）" if confirm_handbook_defaults else "参考建议：其余 Ra 3.2（待确认）",
        }
        ht_note = (
            f"2. 热处理：{ht_str or '去应力退火'}。"
            if ht_confirmed
            else "2. 热处理：待确认（未指定热处理要求，禁止默认按退火/调质加工）。"
        )
        tech_notes = [
            tol_note,
            ht_note,
            "3. 所有 CNC 内腔转角圆角须与工艺刀具半径匹配，禁止遗留尖角毛刺。",
            f"4. 锐边去毛刺倒钝；{sf_note}",
        ]

    # Merge any explicit user custom fits (marked confirmed!)
    for cf in (*(custom_fits or []), *(mfg.get("fits") if isinstance(mfg.get("fits"), list) else [])):
        if isinstance(cf, dict) and cf.get("nominal_mm") and cf.get("fit_code"):
            fit_callouts.append({
                "feature": str(cf.get("feature") or "指定配合尺寸"),
                **lookup_gb1800_limit(float(cf["nominal_mm"]), str(cf["fit_code"])),
                "ra_um": float(cf.get("ra_um") or 1.6),
                "confirmed": True,
                "origin": "user_confirmed",
            })

    for bmsg in proc_spec.get("blocker_messages") or []:
        warn_line = f"※ 工艺确认警告：{bmsg}"
        if warn_line not in tech_notes:
            tech_notes.append(warn_line)

    return {
        "engine_version": "3.9.0",
        "standard_basis": ["GB/T 14689-2008", "GB/T 10609.1-2008", "GB/T 1800.2-2020", "GB/T 1182-2018", "GB/T 1804-2000"],
        "part_name": part_name,
        "drawing_no": drw_no,
        "part_type": ptype,
        "geometry_classification": geom_cls,
        "material": mat_str,
        "supply_condition": pfields["supply_condition"]["display"],
        "material_process_spec": proc_spec,
        "mass_kg": (
            round(float(mass_kg), 4)
            if (mass_kg is not None and mat_confirmed and (mat_eval["known_in_catalog"] or mat_eval["density_kg_m3"] is not None))
            else None
        ),
        "bbox_mm": bb,
        "general_tolerance": gen_tol,
        "dimension_precision_policy": precision_policy,
        "heat_treatment": pfields["heat_treatment"]["display"],
        "surface_finish": pfields["surface_finish"]["display"],
        "manufacturing_confirmation": mfg_confirmation,
        "manufacturing_dimensions": mfg_dims,
        "revision": revision,
        "designer": designer,
        "datums": datums,
        "fit_callouts": fit_callouts,
        "gdt_frames": gdt_frames,
        "roughness": roughness_spec,
        "detail_views": detail_views,
        "tech_notes": tech_notes,
    }


# ===========================================================================
# 3. Deterministic Anti-Overlap A3 Sheet Layout Planner (420 x 297 mm)
# ===========================================================================
def _rects_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float], pad: float = 1.5) -> bool:
    return not (a[2] + pad <= b[0] or b[2] + pad <= a[0] or a[3] + pad <= b[1] or b[3] + pad <= a[1])


def plan_anti_overlap_a3_layout(bbox_mm: list[float] | tuple[float, float, float]) -> dict[str, Any]:
    """Compute crisp GB A3 (420x297 mm) 1st-angle 3-view boxes, scale, and collision-free zones.

    Sheet margins (GB/T 14689):
      Left binding margin = 25 mm, Top/Right/Bottom = 10 mm -> Printable area x=[25, 410], y=[10, 287]
      Bottom-right Title Block (GB/T 10609.1): x=[230, 410], y=[10, 66] (180x56 mm)
      Right-hand Technical Notes & GD&T Panel: x=[265, 406], y=[72, 280]
      Primary 3-View Drawing Zone:             x=[32, 258],  y=[24, 278]
    """
    dx = max(float(bbox_mm[0]), 1.0)
    dy = max(float(bbox_mm[1]), 1.0)
    dz = max(float(bbox_mm[2]), 1.0)

    # First-angle projection:
    #   Front view (top-left):   width = dx, height = dz
    #   Top view   (bottom-left): width = dx, height = dy
    #   Left view  (top-right):   width = dy, height = dz
    avail_w = 220.0 - 36.0  # leave >=36 mm for staggered dimension tiers & inter-view gap
    avail_h = 248.0 - 44.0
    raw_scale = min(avail_w / (dx + dy), avail_h / (dz + dy))
    # Snap down to standard GB/T 14690 drawing scale series
    std_scales = (5.0, 2.0, 1.0, 0.5, 0.4, 0.25, 0.2, 0.1, 0.05)
    scale = next((s for s in std_scales if s <= raw_scale + 1e-9), 0.05)
    scale_label = f"{int(scale)}:1" if scale >= 1.0 else f"1:{round(1.0 / scale):g}"

    fw, fh = dx * scale, dz * scale
    tw, th = dx * scale, dy * scale
    sw, sh = dy * scale, dz * scale

    gap_x = 26.0
    gap_y = 26.0
    # Center the 3-view block neatly inside x=[38, 254], y=[28, 272]
    total_w = fw + gap_x + sw
    total_h = fh + gap_y + th
    x0 = 38.0 + max(0.0, (216.0 - total_w) * 0.5)
    y_top = 270.0 - max(0.0, (240.0 - total_h) * 0.5)

    front_box = (round(x0, 2), round(y_top - fh, 2), round(x0 + fw, 2), round(y_top, 2))
    top_box = (round(x0, 2), round(front_box[1] - gap_y - th, 2), round(x0 + tw, 2), round(front_box[1] - gap_y, 2))
    side_box = (round(front_box[2] + gap_x, 2), front_box[1], round(front_box[2] + gap_x + sw, 2), front_box[3])

    title_block = (230.0, 10.0, 410.0, 66.0)
    notes_zone = (268.0, 72.0, 406.0, 174.0)
    gdt_zone = (268.0, 178.0, 406.0, 282.0)

    # Verify zero collisions between all major sheet boxes
    all_boxes = {
        "front_view": front_box,
        "top_view": top_box,
        "side_view": side_box,
        "title_block": title_block,
        "notes_zone": notes_zone,
        "gdt_zone": gdt_zone,
    }
    collisions: list[str] = []
    keys = list(all_boxes.keys())
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            if _rects_overlap(all_boxes[keys[i]], all_boxes[keys[j]], pad=1.0):
                collisions.append(f"{keys[i]}<->{keys[j]}")

    return {
        "paper": "A3",
        "sheet_mm": [420.0, 297.0],
        "scale": scale,
        "scale_label": scale_label,
        "views": {
            "front": {"box_mm": list(front_box), "label": "主视图 (Front)"},
            "top":   {"box_mm": list(top_box),   "label": "俯视图 (Top)"},
            "side":  {"box_mm": list(side_box),  "label": "左视图 (Left)"},
        },
        "zones": {
            "border_mm": [25.0, 10.0, 410.0, 287.0],
            "title_block_mm": list(title_block),
            "notes_zone_mm": list(notes_zone),
            "gdt_zone_mm": list(gdt_zone),
        },
        "overlap_count": len(collisions),
        "collisions": collisions,
    }

