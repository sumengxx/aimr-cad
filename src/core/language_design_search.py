# -*- coding: utf-8 -*-
"""Controlled-Space Multi-Round Variant Expansion, Local Fine Grid & Infeasibility Diagnosis.

Extracted from `workbench_language_design.py` (P2 modular architecture):
  - Deterministically expands parameter grids in response to active physical failure codes
    (`_expand_variants_for_bottleneck`).
  - Builds local fine refinement grids around winning candidates (`_local_fine_grid_around_winner`).
  - Produces honest physical infeasibility reports with concrete relaxation suggestions when no
    candidate satisfies user constraints (`_build_infeasibility_report`).

Zero SolidWorks COM calls (`sw_solver_calls = 0`).
"""

from __future__ import annotations

from typing import Any

try:
    from core import engineering_materials as matlib
    from core import standard_parts
except ImportError:
    from src.core import engineering_materials as matlib
    from src.core import standard_parts


# Ordered bearing series upgrade path for torsional/radial bottleneck guidance
_BEARING_UPGRADE_CHAIN = ("6004", "6204", "6205", "6206", "6207", "6208", "6306")


# ---------------------------------------------------------------------------
# 2. Controlled-Space Multi-Round Iterative Optimizer (M5 Core)
# ---------------------------------------------------------------------------

def _expand_variants_for_bottleneck(
    case_def: dict[str, Any],
    cur_variants: dict[str, list[float]],
    dominant_codes: list[str],
    confirmed: dict[str, dict[str, Any]],
) -> tuple[dict[str, list[float]], str]:
    """Deterministically adjust the search grid based on active physical failure codes."""
    bounds = case_def.get("parameter_bounds") or {}
    cid = case_def["id"]
    nxt = {k: list(v) for k, v in cur_variants.items()}

    def _clamp(k: str, vals: list[float]) -> list[float]:
        lo, hi = bounds.get(k, [1.0, 500.0])
        out = sorted({round(min(hi, max(lo, x)), 2) for x in vals})
        return out

    if any(c in dominant_codes for c in ("SAFETY_FACTOR_BELOW_LIMIT", "DEFLECTION_EXCEEDS_LIMIT")):
        if cid == "cantilever_mount_bracket":
            hi_t = max(nxt.get("plate_t", [12.0]))
            nxt["plate_t"] = _clamp("plate_t", [hi_t, hi_t + 3.0, hi_t + 6.0, hi_t + 10.0])
            nxt["rib_t"] = _clamp("rib_t", [8.0, 12.0, 16.0])
            return nxt, "检测到弯曲强度或端挠度不满足，自动上调板厚与中央加强筋厚度搜索区间"
        if cid == "bearing_pedestal_block":
            hi_b = max(nxt.get("base_t", [16.0]))
            hi_w = max(nxt.get("housing_wall", [14.0]))
            nxt["base_t"] = _clamp("base_t", [hi_b, hi_b + 4.0, hi_b + 8.0])
            nxt["housing_wall"] = _clamp("housing_wall", [hi_w, hi_w + 4.0])
            nxt["housing_w"] = _clamp("housing_w", [max(nxt.get("housing_w", [28.0])), max(nxt.get("housing_w", [28.0])) + 8.0])
            return nxt, "检测到轴承座比压或抗弯余量不足，自动增厚底座、环壁与座宽"
        if cid == "bearing_shaft_support_assembly":
            brg_code = str((confirmed.get("interface") or {}).get("bearing_code", {}).get("value") or case_def["default_interface"]["bearing_code"])
            d_brg = float(standard_parts.lookup_bearing(brg_code).get("d") or 25.0)
            nxt["drive_d"] = _clamp("drive_d", [max(14.0, d_brg - 3.0), d_brg - 1.0, d_brg])
            hi_b = max(nxt.get("base_t", [18.0]))
            nxt["base_t"] = _clamp("base_t", [hi_b, hi_b + 4.0, hi_b + 8.0])
            nxt["housing_wall"] = _clamp("housing_wall", [12.0, 16.0])
            return nxt, "检测到轴系弯扭或底座安全系数不足，自动逼近轴承内径上限并加厚底座与座环"
        if cid == "bolted_flange_coupling":
            hi_t = max(nxt.get("thickness", [14.0]))
            nxt["thickness"] = _clamp("thickness", [hi_t, hi_t + 4.0, hi_t + 8.0])
            nxt["hub_h"] = _clamp("hub_h", [12.0, 20.0])
            return nxt, "检测到法兰弯曲安全系数不足，自动增厚法兰并增加中央凸台高度"
        if str(case_def.get("origin") or "").startswith("open_domain"):
            for k, vals in list(nxt.items()):
                if "pocket" in k:
                    lo_p = min(vals)
                    nxt[k] = _clamp(k, [0.0, max(0.0, lo_p - 3.0), lo_p])
                else:
                    hi_v = max(vals)
                    nxt[k] = _clamp(k, [hi_v, hi_v + 4.0, hi_v + 8.0])
            return nxt, "检测到开放域方案强度或挠度不足，自动增大承力壁厚/板厚/轴径并减小减重槽深"

    if "KEY_SAFETY_BELOW_LIMIT" in dominant_codes:
        if "hub_l" in nxt:
            hi_l = max(nxt["hub_l"])
            nxt["hub_l"] = _clamp("hub_l", [hi_l, hi_l + 8.0, hi_l + 16.0])
            return nxt, "检测到 GB/T 1095 平键挤压/剪切安全系数不足，自动加长轮毂键槽有效长度"

    if "TORSIONAL_TWIST_EXCEEDS_LIMIT" in dominant_codes:
        if "out_shaft_d" in nxt:
            hi_d = max(nxt["out_shaft_d"])
            nxt["out_shaft_d"] = _clamp("out_shaft_d", [hi_d, hi_d + 4.0, hi_d + 8.0])
            return nxt, "检测到开放域传动轴扭转角超限，自动增大输出轴径搜索区间"
        brg_code = str((confirmed.get("interface") or {}).get("bearing_code", {}).get("value") or case_def["default_interface"].get("bearing_code", "6205"))
        d_brg = float(standard_parts.lookup_bearing(brg_code).get("d") or 25.0)
        if "drive_d" in nxt:
            nxt["drive_d"] = _clamp("drive_d", [round(d_brg - 2.0, 1), round(d_brg - 1.0, 1), round(d_brg, 1)])
            return nxt, f"检测到扭转刚度超限，将轴伸直径上探至轴承内径上限 Ø{d_brg:g} mm"

    if "EDGE_MARGIN_INSUFFICIENT" in dominant_codes and "outer_d" in nxt:
        hi_d = max(nxt["outer_d"])
        nxt["outer_d"] = _clamp("outer_d", [hi_d, hi_d + 6.0, hi_d + 12.0])
        return nxt, "检测到外缘孔边距不足，自动扩大法兰外径搜索区间"

    if "MASS_LIMIT_EXCEEDED" in dominant_codes:
        for k, vals in nxt.items():
            lo_v = min(vals)
            nxt[k] = _clamp(k, [lo_v * 0.75, lo_v * 0.85, lo_v * 0.95, lo_v])
        return nxt, "检测到估算质量超限，自动向薄壁轻量化下界收缩扫参空间"

    # Generic widening fallback
    for k, vals in nxt.items():
        lo_v, hi_v = min(vals), max(vals)
        nxt[k] = _clamp(k, [lo_v * 0.85, lo_v, (lo_v + hi_v) / 2.0, hi_v * 1.2])
    return nxt, "通用扩窗重算：同时向轻量化下界与高强上界扩展受控搜索空间"


def _local_fine_grid_around_winner(
    case_def: dict[str, Any],
    winner_overrides: dict[str, float],
    ranking_mode: str,
) -> tuple[dict[str, list[float]], str]:
    """Generate a bounded fine-step refinement grid around the Round-1 feasible optimum."""
    bounds = case_def.get("parameter_bounds") or {}
    fine: dict[str, list[float]] = {}
    keys = sorted(winner_overrides.keys())
    # Keep cartesian product <= 18
    for idx, k in enumerate(keys):
        v = float(winner_overrides[k])
        lo, hi = bounds.get(k, [1.0, 500.0])
        step = 1.0 if v <= 40.0 else 2.0
        if idx < 2:
            if ranking_mode == "min_mass":
                pts = [v - 2.0 * step, v - step, v, v + step] if v > 0 else [0.0, 4.0, 6.0]
            elif ranking_mode == "max_safety_factor":
                pts = [v, v + step, v + 2.0 * step]
            else:
                pts = [v - step, v, v + step]
        else:
            pts = [v - step, v] if (ranking_mode == "min_mass" and v > step) else [v]
        cleaned = sorted({round(min(hi, max(lo, x)), 2) for x in pts})
        if v >= lo and v <= hi and round(v, 2) not in cleaned:
            cleaned = sorted(cleaned + [round(v, 2)])
        fine[k] = cleaned

    label = (
        f"局部精细寻优：围绕首轮最优解 {winner_overrides} 按 1–2 mm 步长精扫以进一步减重/提裕"
    )
    return fine, label


def _build_infeasibility_report(
    case_def: dict[str, Any],
    last_plan: dict[str, Any],
    confirmed: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Construct a transparent physical-bottleneck & relaxation report when constraints conflict."""
    rejected = last_plan.get("rejected") or []
    code_counts: dict[str, int] = {}
    for r in rejected:
        for c in r.get("failure_codes") or []:
            code_counts[c] = code_counts.get(c, 0) + 1
    ranked_codes = [k for k, _ in sorted(code_counts.items(), key=lambda kv: -kv[1])]

    mat_id = last_plan["material"]["id"]
    suggestions: list[str] = []
    if "SAFETY_FACTOR_BELOW_LIMIT" in ranked_codes or "DEFLECTION_EXCEEDS_LIMIT" in ranked_codes:
        if mat_id in ("Q235B", "6061_T6", "304"):
            suggestions.append("将材料升级为高强钢（45钢调质 σs=355 MPa 或 40Cr调质 σs=785 MPa）")
        suggestions.append("适当放宽最大质量上限（max_mass_kg）或空间包络上限以允许更厚截面/加强筋")
    if "BOLT_GROUP_SAFETY_BELOW_LIMIT" in ranked_codes:
        suggestions.append("提高安装螺栓性能等级（如 GB/T 3098.1 10.9 级）或增大螺栓规格/增加螺栓数量")
    if "MASS_LIMIT_EXCEEDED" in ranked_codes:
        min_rejected_mass = min(
            (r["analysis"].get("estimated_mass_kg", 999.0) for r in rejected if r.get("analysis")),
            default=None,
        )
        if min_rejected_mass is not None and min_rejected_mass < 999.0:
            suggestions.append(f"当前边界内最低估算质量约为 {min_rejected_mass:.3f} kg，建议放宽质量上限或改用 6061-T6 铝合金")
    if "TORSIONAL_TWIST_EXCEEDS_LIMIT" in ranked_codes:
        cur_brg = str((confirmed.get("interface") or {}).get("bearing_code", {}).get("value") or case_def["default_interface"].get("bearing_code", "6205"))
        if cur_brg in _BEARING_UPGRADE_CHAIN:
            idx = _BEARING_UPGRADE_CHAIN.index(cur_brg)
            if idx + 1 < len(_BEARING_UPGRADE_CHAIN):
                suggestions.append(f"将轴承型号由 {cur_brg} 升级为 {_BEARING_UPGRADE_CHAIN[idx + 1]} 以增大允许轴颈直径")
    if "ENVELOPE_EXCEEDED" in ranked_codes:
        suggestions.append("适当放宽空间包络限制（max_x / max_y / max_z）")
    if not suggestions:
        suggestions.append("检查输入载荷量级、固定接口尺寸与空间包络是否互相矛盾")

    return {
        "dominant_failure_codes": ranked_codes,
        "failure_code_counts": code_counts,
        "evaluated_in_final_round": len(rejected),
        "message": (
            f"在受控设计空间内完成多轮迭代搜索后，仍无候选可同时满足全部约束（主要瓶颈：{'、'.join(ranked_codes)}）。"
            "系统拒绝静默放宽您的载荷、安全系数或质量/空间门槛，请按下方物理建议调整条件后重算。"
        ),
        "relaxation_suggestions": suggestions,
    }

