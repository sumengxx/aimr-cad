# -*- coding: utf-8 -*-
"""Authoritative GB/T 1800.2 (ISO 286-2) Fits, GB/T 1804-2000 General Tolerances & Material Confirmation.

Extracted from `gdt_engine.py` (P2 modular architecture):
  - Exact ISO 286-1/2 / GB/T 1800.2-2020 IT5–IT11 hole & shaft fit tables and clearance/interference lookup.
  - GB/T 1804-2000 (ISO 2768-1) general tolerance classes (`f/m/c/v`), feature tolerance matching,
    and precision-linked dimension formatting.
  - Single-source-of-truth material grade, supply condition, heat treatment, surface finish,
    and general-tolerance confirmation gates (`resolve_material_confirmation`, `resolve_manufacturing_process_spec`).

Zero SolidWorks COM calls (`sw_solver_calls = 0`).
"""

from __future__ import annotations

import math
import re
from typing import Any

try:
    from core import manufacturing_primitives as mfg_prim
except ImportError:
    from src.core import manufacturing_primitives as mfg_prim


# ===========================================================================
# 1. Exact ISO 286-1 / GB/T 1800.1-2020 Standard Tolerance Grades (microns, um)
# ===========================================================================
# Basic size ranges (d_min_excl, d_max_incl) in mm (first band includes 3.0 mm)
_ISO_SIZE_BANDS: tuple[tuple[float, float], ...] = (
    (0.0,   3.0),
    (3.0,   6.0),
    (6.0,   10.0),
    (10.0,  18.0),
    (18.0,  30.0),
    (30.0,  50.0),
    (50.0,  80.0),
    (80.0,  120.0),
    (120.0, 180.0),
    (180.0, 250.0),
    (250.0, 315.0),
    (315.0, 400.0),
    (400.0, 500.0),
)

# Exact IT grades in micrometers (um) per ISO 286-1 Table 1 / GB/T 1800.1
_IT_TABLE_UM: dict[int, tuple[int, ...]] = {
    5:  (4,  5,  6,  8,  9,  11, 13, 15, 18, 20, 23, 25, 27),
    6:  (6,  8,  9,  11, 13, 16, 19, 22, 25, 29, 32, 36, 40),
    7:  (10, 12, 15, 18, 21, 25, 30, 35, 40, 46, 52, 57, 63),
    8:  (14, 18, 22, 27, 33, 39, 46, 54, 63, 72, 81, 89, 97),
    9:  (25, 30, 36, 43, 52, 62, 74, 87, 100, 115, 130, 140, 155),
    10: (40, 48, 58, 70, 84, 100, 120, 140, 160, 185, 210, 230, 250),
    11: (60, 75, 90, 110, 130, 160, 190, 220, 250, 290, 320, 360, 400),
}

# Exact Shaft Fundamental Deviations (um) per ISO 286-2 / GB/T 1800.2
# For clearance shafts (f, g, h): upper deviation `es` (<= 0), lower = es - IT
# For transition/interference shafts (k, m, n, p, r): lower deviation `ei` (>= 0), upper = ei + IT
_SHAFT_UPPER_ES_UM: dict[str, tuple[int, ...]] = {
    "f": (-6, -10, -13, -16, -20, -25, -30, -36, -43, -50, -56, -62, -68),
    "g": (-2, -4,  -5,  -6,  -7,  -9,  -10, -12, -14, -15, -17, -18, -20),
    "h": (0,  0,   0,   0,   0,   0,   0,   0,   0,   0,   0,   0,   0),
}

_SHAFT_LOWER_EI_UM: dict[str, tuple[int, ...]] = {
    "k": (0,  1,   1,   1,   2,   2,   2,   3,   3,   4,   4,   4,   5),
    "m": (2,  4,   6,   7,   8,   9,   11,  13,  15,  17,  20,  21,  23),
    "n": (4,  8,   10,  12,  15,  17,  20,  23,  27,  31,  34,  37,  40),
    "p": (6,  12,  15,  18,  22,  26,  32,  37,  43,  50,  56,  62,  68),
    "r": (10, 15,  19,  23,  28,  34,  41,  51,  63,  77,  94,  108, 126),
}

# Exact Hole Fundamental Deviations (um) per ISO 286-2 / GB/T 1800.2
# For H/G/F: lower deviation `EI` (>= 0), upper = EI + IT
_HOLE_LOWER_EI_UM: dict[str, tuple[int, ...]] = {
    "F": (6,  10,  13,  16,  20,  25,  30,  36,  43,  50,  56,  62,  68),
    "G": (2,  4,   5,   6,   7,   9,   10,  12,  14,  15,  17,  18,  20),
    "H": (0,  0,   0,   0,   0,   0,   0,   0,   0,   0,   0,   0,   0),
}

# Exact Hole Upper Deviation `ES` for J7, K7, N7 (ISO 286-2 Table values, um)
_HOLE_EXACT_UPPER_ES_UM: dict[str, tuple[int, ...]] = {
    "J7": (4,  6,  8,  10, 12, 14, 18, 22, 26, 30, 36, 39, 43),
    "K7": (0,  3,  5,  6,  6,  7,  9,  10, 12, 13, 16, 17, 18),
    "N7": (-4, -4, -4, -5, -7, -8, -9, -10, -12, -14, -14, -16, -17),
}

_FIT_CODE_RE = re.compile(r"^([A-Za-z]{1,2})(\d{1,2})$")

SUPPORTED_HOLE_FITS: tuple[str, ...] = ("H6", "H7", "H8", "H9", "JS7", "J7", "K7", "N7", "F8", "G7")
SUPPORTED_SHAFT_FITS: tuple[str, ...] = ("h6", "h7", "h9", "g6", "f7", "js6", "k5", "k6", "m5", "m6", "n6", "p6", "r6")

# ISO 1101 / GB/T 1182 GD&T Symbol Catalog
GDT_SYMBOLS: dict[str, dict[str, str]] = {
    "flatness":         {"symbol": "⏥", "ascii": "FLAT", "name_zh": "平面度", "needs_datum": "no"},
    "cylindricity":     {"symbol": "⌭", "ascii": "CYL",  "name_zh": "圆柱度", "needs_datum": "no"},
    "circularity":      {"symbol": "○", "ascii": "CIRC", "name_zh": "圆度",   "needs_datum": "no"},
    "perpendicularity": {"symbol": "⊥", "ascii": "PERP", "name_zh": "垂直度", "needs_datum": "yes"},
    "parallelism":      {"symbol": "∥", "ascii": "PARA", "name_zh": "平行度", "needs_datum": "yes"},
    "concentricity":    {"symbol": "◎", "ascii": "CONC", "name_zh": "同轴度", "needs_datum": "yes"},
    "position":         {"symbol": "⌖", "ascii": "POS",  "name_zh": "位置度", "needs_datum": "yes"},
    "runout":           {"symbol": "↗", "ascii": "RUN",  "name_zh": "圆跳动", "needs_datum": "yes"},
    "total_runout":     {"symbol": "⌰", "ascii": "TRUN", "name_zh": "全跳动", "needs_datum": "yes"},
    "symmetry":         {"symbol": "⌯", "ascii": "SYM",  "name_zh": "对称度", "needs_datum": "yes"},
}

SURFACE_ROUGHNESS_GRADES: tuple[dict[str, Any], ...] = (
    {"ra_um": 0.4,  "process": "精密磨削 / 珩磨", "usage": "高速精密主轴、液压密封滑动面"},
    {"ra_um": 0.8,  "process": "外圆精磨 / 精镗", "usage": "滚动轴承安装轴颈（k6/m6）、齿轮精基准孔"},
    {"ra_um": 1.6,  "process": "精车 / 精铣 / 半精磨", "usage": "轴承箱孔（H7）、轴肩定位端面、关键密封贴合面"},
    {"ra_um": 3.2,  "process": "半精车 / 常规 CNC 铣削", "usage": "一般配合面、安装底面、键槽侧面"},
    {"ra_um": 6.3,  "process": "粗车 / 粗铣 / 激光切割", "usage": "非配合外表面、钣金折弯面、倒角退刀面"},
    {"ra_um": 12.5, "process": "铸造 / 锻造 / 锯切毛坯", "usage": "非加工表面（铸件外壁、毛坯端面）"},
)


def _size_band_index(nominal_mm: float) -> int:
    d = float(nominal_mm)
    if d <= 0.0 or d > 500.0:
        raise ValueError(f"公称尺寸 Ø{d:g} mm 超出 GB/T 1800.2 查表范围 (0, 500] mm")
    for idx, (lo, hi) in enumerate(_ISO_SIZE_BANDS):
        if (idx == 0 and d <= hi) or (lo < d <= hi):
            return idx
    raise ValueError(f"公称尺寸 Ø{d:g} mm 无法匹配尺寸分段")


def lookup_gb1800_limit(nominal_mm: float, fit_code: str) -> dict[str, Any]:
    """Look up exact ISO 286-2 / GB/T 1800.2 upper & lower deviations for a single hole or shaft fit."""
    code = str(fit_code or "").strip()
    m = _FIT_CODE_RE.match(code)
    if not m:
        raise ValueError(f"非法公差带代号：{fit_code!r}（示例：H7, k6, m6, js6, g6）")
    letter, grade_s = m.group(1), m.group(2)
    grade = int(grade_s)
    if grade not in _IT_TABLE_UM:
        raise ValueError(f"暂不支持公差等级 IT{grade}（支持 IT5–IT11）")

    band_i = _size_band_index(nominal_mm)
    it_um = _IT_TABLE_UM[grade][band_i]
    is_hole = letter[0].isupper()

    if is_hole:
        L = letter.upper()
        if L == "JS":
            upper_um = round(it_um / 2.0, 1)
            lower_um = -upper_um
        elif L in _HOLE_LOWER_EI_UM:
            lower_um = float(_HOLE_LOWER_EI_UM[L][band_i])
            upper_um = lower_um + it_um
        elif f"{L}{grade}" in _HOLE_EXACT_UPPER_ES_UM:
            upper_um = float(_HOLE_EXACT_UPPER_ES_UM[f"{L}{grade}"][band_i])
            lower_um = upper_um - it_um
        else:
            raise ValueError(f"暂不支持孔公差带 {code!r}（支持：{', '.join(SUPPORTED_HOLE_FITS)}）")
    else:
        l = letter.lower()
        if l == "js":
            upper_um = round(it_um / 2.0, 1)
            lower_um = -upper_um
        elif l in _SHAFT_UPPER_ES_UM:
            upper_um = float(_SHAFT_UPPER_ES_UM[l][band_i])
            lower_um = upper_um - it_um
        elif l in _SHAFT_LOWER_EI_UM:
            lower_um = float(_SHAFT_LOWER_EI_UM[l][band_i])
            upper_um = lower_um + it_um
        else:
            raise ValueError(f"暂不支持轴公差带 {code!r}（支持：{', '.join(SUPPORTED_SHAFT_FITS)}）")

    d = float(nominal_mm)
    up_mm = round(upper_um / 1000.0, 4)
    lo_mm = round(lower_um / 1000.0, 4)
    sign_up = f"+{up_mm:.3f}" if up_mm > 0 else (f"{up_mm:.3f}" if up_mm < 0 else "0")
    sign_lo = f"+{lo_mm:.3f}" if lo_mm > 0 else (f"{lo_mm:.3f}" if lo_mm < 0 else "0")
    return {
        "standard": "GB/T 1800.2-2020 / ISO 286-2",
        "nominal_mm": d,
        "fit_code": code,
        "kind": "hole" if is_hole else "shaft",
        "it_grade": f"IT{grade}",
        "tolerance_um": it_um,
        "upper_dev_um": upper_um,
        "lower_dev_um": lower_um,
        "upper_dev_mm": up_mm,
        "lower_dev_mm": lo_mm,
        "min_limit_mm": round(d + lo_mm, 4),
        "max_limit_mm": round(d + up_mm, 4),
        "bilateral_mm": [lo_mm, up_mm],
        "callout": f"Ø{d:g}{code} ({sign_up} / {sign_lo})",
    }


def evaluate_gb1800_fit_pair(nominal_mm: float, hole_fit: str, shaft_fit: str) -> dict[str, Any]:
    """Evaluate a complete hole/shaft mating fit (e.g. Ø55 H7/m6) with clearance/interference limits."""
    hole = lookup_gb1800_limit(nominal_mm, hole_fit)
    shaft = lookup_gb1800_limit(nominal_mm, shaft_fit)
    if hole["kind"] != "hole":
        raise ValueError(f"孔公差带须以大写字母开头，收到 {hole_fit!r}")
    if shaft["kind"] != "shaft":
        raise ValueError(f"轴公差带须以小写字母开头，收到 {shaft_fit!r}")

    # Clearance = Hole - Shaft (positive = clearance, negative = interference)
    max_clr_um = round(hole["upper_dev_um"] - shaft["lower_dev_um"], 1)
    min_clr_um = round(hole["lower_dev_um"] - shaft["upper_dev_um"], 1)
    if min_clr_um >= 0.0:
        fit_type = "clearance"
        fit_type_zh = "间隙配合"
    elif max_clr_um <= 0.0:
        fit_type = "interference"
        fit_type_zh = "过盈配合"
    else:
        fit_type = "transition"
        fit_type_zh = "过渡配合"

    return {
        "standard": "GB/T 1800.2-2020 / ISO 286-2",
        "nominal_mm": float(nominal_mm),
        "pair_code": f"Ø{float(nominal_mm):g} {hole['fit_code']}/{shaft['fit_code']}",
        "fit_type": fit_type,
        "fit_type_zh": fit_type_zh,
        "hole": hole,
        "shaft": shaft,
        "min_clearance_um": min_clr_um,
        "max_clearance_um": max_clr_um,
        "min_clearance_mm": round(min_clr_um / 1000.0, 4),
        "max_clearance_mm": round(max_clr_um / 1000.0, 4),
    }


# ===========================================================================
# 2. Manufacturing Confirmation Gate (R9.3) & Feature Dimension Extractor (R9.2)
# ===========================================================================
_UNCONFIRMED_TOKENS = frozenset({
    "", "none", "null", "n/a", "na", "tbd", "todo", "unknown", "unspecified",
    "未指定", "待确认", "待定", "未知", "默认", "按默认", "按国标/默认", "未确认",
})


def is_confirmed_manufacturing_value(val: Any) -> bool:
    """Return True only when a manufacturing requirement carries an explicit non-placeholder value."""
    if val is None:
        return False
    s = str(val).strip()
    if not s:
        return False
    low = s.lower()
    if low in _UNCONFIRMED_TOKENS:
        return False
    if s.startswith(("待确认", "未指定", "未确认")):
        return False
    return True


_UNTRUSTED_MATERIAL_SOURCES = frozenset({
    "unconfirmed", "ai_inferred", "build_report_default", "instruction_drawing_draft", "fallback_default",
})


def resolve_material_confirmation(
    raw_material: Any,
    *,
    material_source: str = "",
    supply_condition: str = "",
    confirmed_by: str = "",
    unknown_grade_acknowledged: bool = False,
    custom_density_kg_m3: float | None = None,
) -> dict[str, Any]:
    """R10.1 + R11.1 Single-source-of-truth material grade, condition & provenance evaluator.

    - Never silently rewrites unknown grades (e.g. TC4, 316L, Inconel 718, 20CrMnTi) to Q235.
    - Never fabricates `-T6` temper when bare `6061` / `7075` is given without condition.
    - Never treats untrusted draft/fallback sources (`instruction_drawing_draft`, `build_report_default`,
      `ai_inferred`) as confirmed formal manufacturing requirements.
    - Requires explicit `unknown_grade_acknowledged=True` + non-empty `confirmed_by` sign-off before an
      out-of-catalog grade can pass formal release confirmation.
    """
    src = str(material_source or "").strip().lower()
    signoff = str(confirmed_by or "").strip()
    has_val = is_confirmed_manufacturing_value(raw_material)
    if not has_val:
        return {
            "raw_input": "" if raw_material is None else str(raw_material).strip(),
            "display_material": "待确认（未指定）",
            "canonical_key": None,
            "base_grade": "",
            "supply_condition": "",
            "condition_confirmed_in_input": False,
            "embedded_heat_treatment": "",
            "embedded_surface_finish": "",
            "standard_ref": "",
            "requires_condition_confirmation": False,
            "grade_status": "unconfirmed",
            "known_in_catalog": False,
            "material_source": src or "unconfirmed",
            "source_trusted": False,
            "material_confirmed": False,
            "unknown_grade_acknowledged": False,
            "confirmed_by": signoff,
            "density_kg_m3": None,
            "density_source": "unconfirmed",
            "blocker_code": "material",
            "blocker_message": "材料牌号未指定或未确认，禁止默认填充 Q235/45 钢作为正式制造要求。",
        }

    resolved = mfg_prim.resolve_sw_material(
        str(raw_material).strip(),
        supply_condition=supply_condition,
        custom_density_kg_m3=custom_density_kg_m3,
    )
    src_eff = src or "explicit_arg"
    source_trusted = src_eff not in _UNTRUSTED_MATERIAL_SOURCES
    known = bool(resolved.get("known_in_catalog"))
    g_status = str(resolved.get("grade_status") or ("catalog_known" if known else "unknown_grade"))

    common_decomposed = {
        "base_grade": resolved.get("base_grade") or "",
        "supply_condition": resolved.get("supply_condition") or "",
        "condition_confirmed_in_input": bool(resolved.get("condition_confirmed_in_input")),
        "embedded_heat_treatment": resolved.get("embedded_heat_treatment") or "",
        "embedded_surface_finish": resolved.get("embedded_surface_finish") or "",
        "standard_ref": resolved.get("standard_ref") or "",
        "requires_condition_confirmation": bool(resolved.get("requires_condition_confirmation")),
    }

    if not source_trusted:
        return {
            **common_decomposed,
            "raw_input": resolved["input"],
            "display_material": f"{resolved['gb_grade']}（草案来源待确认）",
            "canonical_key": resolved.get("canonical_key"),
            "grade_status": "draft_unconfirmed" if known else "unknown_grade",
            "known_in_catalog": known,
            "material_source": src_eff,
            "source_trusted": False,
            "material_confirmed": False,
            "unknown_grade_acknowledged": False,
            "confirmed_by": signoff,
            "density_kg_m3": None,
            "density_source": "unconfirmed",
            "blocker_code": "material",
            "blocker_message": f"材料「{resolved['input']}」仅来自未签审来源（{src_eff}），须人工确认后方可作为正式制造要求。",
        }

    if not known:
        ack_ok = bool(unknown_grade_acknowledged and signoff)
        return {
            **common_decomposed,
            "raw_input": resolved["input"],
            "display_material": resolved["gb_grade"] if ack_ok else f"{resolved['gb_grade']}（非库牌号·待核实）",
            "canonical_key": None,
            "grade_status": "unknown_grade",
            "known_in_catalog": False,
            "material_source": src_eff,
            "source_trusted": True,
            "material_confirmed": ack_ok,
            "unknown_grade_acknowledged": ack_ok,
            "confirmed_by": signoff,
            "density_kg_m3": resolved.get("density_kg_m3"),
            "density_source": resolved.get("density_source") or "unknown",
            "blocker_code": None if ack_ok else "material_unknown_grade",
            "blocker_message": (
                ""
                if ack_ok
                else f"材料牌号「{resolved['input']}」不在内置国标材料库中（未静默替换为 Q235），须由工艺人员显式签审确认牌号、密度与工艺规范后方可正式放行。"
            ),
        }

    return {
        **common_decomposed,
        "raw_input": resolved["input"],
        "display_material": resolved["gb_grade"],
        "canonical_key": resolved.get("canonical_key"),
        "grade_status": g_status,
        "known_in_catalog": True,
        "material_source": src_eff,
        "source_trusted": True,
        "material_confirmed": True,
        "unknown_grade_acknowledged": False,
        "confirmed_by": signoff,
        "density_kg_m3": resolved.get("density_kg_m3"),
        "density_source": resolved.get("density_source") or "catalog_gb_table",
        "blocker_code": None,
        "blocker_message": "",
    }


def _detect_condition_ht_conflict(supply_condition: str, heat_treatment: str) -> str | None:
    """Detect physical contradictions between material supply temper/condition and heat treatment (R11.1 + R12.7)."""
    cond = str(supply_condition or "").strip().upper()
    ht = str(heat_treatment or "").strip()
    ht_up = ht.upper()
    if not cond or not ht:
        return None
    if cond == "O" and re.search(r"T[456]\d*|固溶时效|人工时效|淬火", ht_up):
        return f"交货状态「{supply_condition}」（退火软态）与热处理「{heat_treatment}」存在工艺矛盾，请核实最终强化状态。"
    if cond.startswith("T6") and re.search(r"(?:^无$|^不热处理$|^无热处理$|退火|T4\b|\bO态)", ht, re.I):
        return f"交货状态「{supply_condition}」（固溶人工时效态）与热处理「{heat_treatment}」存在矛盾，请确认最终状态。"
    if cond.startswith("T4") and re.search(r"T6\d*", ht_up):
        return f"交货状态「{supply_condition}」与热处理「{heat_treatment}」状态代号不一致，请统一明确最终状态。"
    if re.match(r"^H\d{2,3}$", cond) and re.search(r"淬火|调质|完全退火|T[46]\d*", ht, re.I):
        return f"交货状态「{supply_condition}」（加工硬化态）与热处理「{heat_treatment}」存在工艺矛盾，请确认最终状态。"
    if "退火" in supply_condition and re.search(r"淬火|调质|HRC\s*[3-6]\d", ht) and "退火后" not in ht:
        return f"交货状态「{supply_condition}」与热处理「{heat_treatment}」存在矛盾，请明确热处理先后工序。"
    if "调质" in supply_condition and re.search(r"(?:^无$|^不热处理$|^无热处理$|退火|正火)", ht) and "调质后" not in ht:
        return f"交货状态「{supply_condition}」与热处理「{heat_treatment}」存在工艺矛盾，请核实最终热处理状态。"
    if "正火" in supply_condition and re.search(r"淬火|调质|HRC\s*[3-6]\d", ht) and "正火后" not in ht:
        return f"交货状态「{supply_condition}」与热处理「{heat_treatment}」存在工艺矛盾，请明确热处理先后工序。"
    if "固溶" in supply_condition and re.search(r"(?:淬火|渗碳|碳氮共渗)", ht):
        return f"交货状态「{supply_condition}」与热处理「{heat_treatment}」存在冶金工艺冲突，请工艺复核。"
    return None


def resolve_manufacturing_process_spec(
    *,
    raw_material: Any = "",
    material_source: str = "",
    supply_condition: Any = "",
    supply_condition_source: str = "",
    heat_treatment: Any = "",
    heat_treatment_source: str = "",
    surface_finish: Any = "",
    surface_finish_source: str = "",
    general_tolerance: Any = "",
    general_tolerance_source: str = "",
    confirmed_by: str = "",
    unknown_grade_acknowledged: bool = False,
    custom_density_kg_m3: float | None = None,
    confirm_handbook_defaults: bool = False,
) -> dict[str, Any]:
    """R11.1 Independent per-field management of grade, supply condition, heat treatment, finish & tolerance.

    Every field tracks its own `(value, display, confirmed, source, source_trusted, confirmed_by, status)`.
    """
    signoff = str(confirmed_by or "").strip()

    def _source_trusted(src: str) -> bool:
        return str(src or "").strip().lower() not in _UNTRUSTED_MATERIAL_SOURCES

    # 1. Base material grade + embedded condition/HT decomposition
    cond_raw_str = str(supply_condition or "").strip() if is_confirmed_manufacturing_value(supply_condition) else ""
    cond_src_in = str(supply_condition_source or "").strip().lower()
    mat_eval = resolve_material_confirmation(
        raw_material,
        material_source=material_source,
        supply_condition=cond_raw_str if (not cond_src_in or _source_trusted(cond_src_in)) else "",
        confirmed_by=signoff,
        unknown_grade_acknowledged=unknown_grade_acknowledged,
        custom_density_kg_m3=custom_density_kg_m3,
    )

    # 2. Heat treatment (independent source + optional extraction from composite material string)
    ht_explicit = is_confirmed_manufacturing_value(heat_treatment)
    ht_src = str(heat_treatment_source or "").strip().lower()
    if ht_explicit:
        ht_val = str(heat_treatment).strip()
        ht_src_eff = ht_src or "explicit_arg"
        ht_trusted = _source_trusted(ht_src_eff)
        ht_confirmed = ht_trusted
    elif mat_eval.get("embedded_heat_treatment") and mat_eval.get("source_trusted"):
        ht_val = str(mat_eval["embedded_heat_treatment"]).strip()
        ht_src_eff = f"material_designation_embedded:{mat_eval['material_source']}"
        ht_trusted = True
        ht_confirmed = True
    elif confirm_handbook_defaults:
        ht_val = ""
        ht_src_eff = "handbook_default_confirmed"
        ht_trusted = True
        ht_confirmed = True
    else:
        ht_val = ""
        ht_src_eff = ht_src or "unconfirmed"
        ht_trusted = False
        ht_confirmed = False

    # 3. Supply / temper condition (independent from base grade — NEVER auto-fabricates -T6!)
    if cond_raw_str:
        cond_val = cond_raw_str
        cond_src_eff = cond_src_in or "explicit_arg"
        cond_trusted = _source_trusted(cond_src_eff)
        cond_confirmed = cond_trusted
    elif mat_eval.get("supply_condition"):
        cond_val = str(mat_eval["supply_condition"]).strip()
        cond_src_eff = f"material_designation_suffix:{mat_eval['material_source']}" if mat_eval["source_trusted"] else mat_eval["material_source"]
        cond_trusted = bool(mat_eval["source_trusted"])
        cond_confirmed = cond_trusted
    else:
        # Check if confirmed heat_treatment itself states an explicit temper (e.g. 'T6 时效' on 6061)
        m_ht_tmp = re.search(r"\b(T\d{1,4}|H\d{2,3})\b", ht_val, re.I) if ht_confirmed else None
        if m_ht_tmp and mat_eval.get("canonical_key") in ("6061", "7075"):
            cond_val = m_ht_tmp.group(1).upper()
            cond_src_eff = f"heat_treatment_aligned:{ht_src_eff}"
            cond_trusted = True
            cond_confirmed = True
        elif confirm_handbook_defaults:
            cond_val = ""
            cond_src_eff = "handbook_default_confirmed"
            cond_trusted = True
            cond_confirmed = True
        else:
            cond_val = ""
            cond_src_eff = cond_src_in or "unconfirmed"
            cond_trusted = False
            cond_confirmed = not bool(mat_eval.get("requires_condition_confirmation"))

    # 4. Surface finish (independent source + optional embedded finish)
    sf_explicit = is_confirmed_manufacturing_value(surface_finish)
    sf_src = str(surface_finish_source or "").strip().lower()
    if sf_explicit:
        sf_val = str(surface_finish).strip()
        sf_src_eff = sf_src or "explicit_arg"
        sf_trusted = _source_trusted(sf_src_eff)
        sf_confirmed = sf_trusted
    elif mat_eval.get("embedded_surface_finish") and mat_eval.get("source_trusted"):
        sf_val = str(mat_eval["embedded_surface_finish"]).strip()
        sf_src_eff = f"material_designation_embedded:{mat_eval['material_source']}"
        sf_trusted = True
        sf_confirmed = True
    elif confirm_handbook_defaults:
        sf_val = ""
        sf_src_eff = "handbook_default_confirmed"
        sf_trusted = True
        sf_confirmed = True
    else:
        sf_val = ""
        sf_src_eff = sf_src or "unconfirmed"
        sf_trusted = False
        sf_confirmed = False

    # 5. General tolerance (independent source)
    tol_explicit = is_confirmed_manufacturing_value(general_tolerance)
    tol_src = str(general_tolerance_source or "").strip().lower()
    if tol_explicit:
        tol_val = str(general_tolerance).strip()
        tol_src_eff = tol_src or "explicit_arg"
        tol_trusted = _source_trusted(tol_src_eff)
        tol_confirmed = tol_trusted
    elif confirm_handbook_defaults:
        tol_val = "GB/T 1804-m"
        tol_src_eff = "handbook_default_confirmed"
        tol_trusted = True
        tol_confirmed = True
    else:
        tol_val = ""
        tol_src_eff = tol_src or "unconfirmed"
        tol_trusted = False
        tol_confirmed = False

    # 6. Cross-field physical conflict audit
    conflicts: list[str] = []
    c_msg = _detect_condition_ht_conflict(cond_val, ht_val)
    if c_msg:
        conflicts.append(c_msg)

    unconfirmed_fields: list[str] = []
    blocker_messages: list[str] = []
    if not mat_eval["material_confirmed"]:
        unconfirmed_fields.append(mat_eval["blocker_code"] or "material")
        if mat_eval.get("blocker_message"):
            blocker_messages.append(mat_eval["blocker_message"])
    if mat_eval.get("requires_condition_confirmation") and not cond_confirmed:
        unconfirmed_fields.append("material_condition")
        blocker_messages.append(
            f"材料「{mat_eval.get('base_grade') or mat_eval.get('raw_input')}」须独立明确交货/强化状态（如 T6/T651/T4/O），禁止默认按 T6 放行。"
        )
    elif cond_raw_str and not cond_trusted:
        unconfirmed_fields.append("material_condition")
        blocker_messages.append(f"材料状态「{cond_raw_str}」来自未签审来源（{cond_src_eff}），须人工确认。")
    if not ht_confirmed:
        unconfirmed_fields.append("heat_treatment")
        if ht_explicit and not ht_trusted:
            blocker_messages.append(f"热处理「{ht_val}」来自未签审来源（{ht_src_eff}），须人工确认。")
    if sf_explicit and not sf_trusted:
        unconfirmed_fields.append("surface_finish")
        blocker_messages.append(f"表面处理「{sf_val}」来自未签审来源（{sf_src_eff}），须人工确认。")
    if not tol_confirmed:
        unconfirmed_fields.append("general_tolerance")
        if tol_explicit and not tol_trusted:
            blocker_messages.append(f"未注公差「{tol_val}」来自未签审来源（{tol_src_eff}），须人工确认。")
    if conflicts:
        unconfirmed_fields.append("condition_heat_treatment_conflict")
        blocker_messages.extend(conflicts)

    fields = {
        "grade": {
            "value": mat_eval.get("base_grade") or "",
            "canonical_key": mat_eval.get("canonical_key"),
            "display": mat_eval["display_material"],
            "standard_ref": mat_eval.get("standard_ref") or "",
            "confirmed": bool(mat_eval["material_confirmed"]),
            "source": mat_eval["material_source"],
            "source_trusted": bool(mat_eval["source_trusted"]),
            "confirmed_by": signoff,
            "status": mat_eval["grade_status"],
        },
        "supply_condition": {
            "value": cond_val,
            "display": cond_val if cond_val else ("待确认（未指定）" if mat_eval.get("requires_condition_confirmation") else "未另行指定"),
            "required": bool(mat_eval.get("requires_condition_confirmation")),
            "confirmed": bool(cond_confirmed),
            "source": cond_src_eff,
            "source_trusted": bool(cond_trusted),
            "confirmed_by": signoff,
            "status": "confirmed" if (cond_confirmed and cond_val) else ("not_required" if cond_confirmed else "unconfirmed"),
        },
        "heat_treatment": {
            "value": ht_val,
            "display": ht_val if (ht_val and ht_trusted) else (f"{ht_val}（草案待确认）" if ht_val else ("按默认" if confirm_handbook_defaults else "待确认（未指定）")),
            "confirmed": bool(ht_confirmed),
            "source": ht_src_eff,
            "source_trusted": bool(ht_trusted),
            "confirmed_by": signoff,
            "status": "confirmed" if ht_confirmed else ("draft_unconfirmed" if ht_val else "unconfirmed"),
        },
        "surface_finish": {
            "value": sf_val,
            "display": sf_val if (sf_val and sf_trusted) else (f"{sf_val}（草案待确认）" if sf_val else ("按默认" if confirm_handbook_defaults else "待确认（未指定）")),
            "confirmed": bool(sf_confirmed),
            "source": sf_src_eff,
            "source_trusted": bool(sf_trusted),
            "confirmed_by": signoff,
            "status": "confirmed" if sf_confirmed else ("draft_unconfirmed" if sf_val else "unconfirmed"),
        },
        "general_tolerance": {
            "value": tol_val,
            "display": tol_val if (tol_val and tol_trusted) else (f"{tol_val}（草案待确认）" if tol_val else "待确认（未指定）"),
            "confirmed": bool(tol_confirmed),
            "source": tol_src_eff,
            "source_trusted": bool(tol_trusted),
            "confirmed_by": signoff,
            "status": "confirmed" if tol_confirmed else ("draft_unconfirmed" if tol_val else "unconfirmed"),
        },
    }

    return {
        "material_eval": mat_eval,
        "fields": fields,
        "conflicts": conflicts,
        "unconfirmed_fields": unconfirmed_fields,
        "blocker_messages": blocker_messages,
        "formal_release_allowed": len(unconfirmed_fields) == 0,
        "confirmed_by": signoff,
    }


def _fmt_num(v: float, *, decimals: int | None = None, fixed: bool = False) -> str:
    if decimals is not None and fixed:
        return f"{round(float(v), decimals):.{decimals}f}"
    prec = 3 if decimals is None else max(0, min(4, int(decimals)))
    rv = round(float(v), prec)
    if abs(rv - round(rv)) < 1e-4:
        return str(int(round(rv)))
    if decimals is not None and decimals >= 2:
        # Preserve meaningful trailing zeros when high-precision tolerance class is active on fractional dims
        s_fix = f"{rv:.{prec}f}"
        return s_fix
    return f"{rv:g}"


# ===========================================================================
# 2b. R11.3 GB/T 1804-2000 (ISO 2768-1) General Tolerance & Precision Linkage
# ===========================================================================
_GB1804_SIZE_BANDS: tuple[tuple[float, float], ...] = (
    (0.5, 3.0),
    (3.0, 6.0),
    (6.0, 30.0),
    (30.0, 120.0),
    (120.0, 400.0),
    (400.0, 1000.0),
    (1000.0, 2000.0),
)
GB1804_LINEAR_TABLE_MM: dict[str, tuple[float | None, ...]] = {
    "f": (0.05, 0.05, 0.1,  0.15, 0.2, 0.3, 0.5),
    "m": (0.1,  0.1,  0.2,  0.3,  0.5, 0.8, 1.2),
    "c": (0.2,  0.3,  0.5,  0.8,  1.2, 2.0, 3.0),
    "v": (None, 0.5,  1.0,  1.5,  2.5, 4.0, 6.0),
}


def lookup_gb1804_general_tolerance(nominal_mm: float, tol_class: str) -> float | None:
    """Look up exact GB/T 1804-2000 (ISO 2768-1) ±linear deviation in mm for class f/m/c/v."""
    cls = str(tol_class or "").strip().lower()
    row = GB1804_LINEAR_TABLE_MM.get(cls)
    if not row:
        return None
    val = abs(float(nominal_mm))
    for idx, (lo, hi) in enumerate(_GB1804_SIZE_BANDS):
        if (idx == 0 and val <= hi) or (lo < val <= hi):
            return row[idx]
    return row[-1] if val > 2000.0 else row[0]


def _decimal_places_of(val: float) -> int:
    s = f"{abs(float(val)):.4f}".rstrip("0").rstrip(".")
    return len(s.split(".")[1]) if "." in s else 0


def resolve_dimension_precision_policy(
    general_tolerance: str | None,
    *,
    tol_confirmed: bool = False,
    custom_fits: list[dict[str, Any]] | None = None,
    dimension_tolerances: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """R11.3 Link drawing dimension display precision directly to user/GB tolerance specifications."""
    raw_tol = str(general_tolerance or "").strip()
    std_class: str | None = None
    explicit_bilat_mm: float | None = None
    explicit_asym_mm: tuple[float, float] | None = None
    mode = "unconfirmed_reference"
    default_decimals = 2
    fixed_decimals: int | None = None

    if tol_confirmed and raw_tol:
        m_cls = re.search(r"(?:GB/T\s*1804|ISO\s*2768)[-\s]*([fmcv])", raw_tol, re.I)
        m_pm = re.search(r"±\s*(\d+(?:\.\d+)?)", raw_tol)
        m_asym = re.search(r"\+\s*(\d+(?:\.\d+)?)\s*/\s*-\s*(\d+(?:\.\d+)?)", raw_tol)
        if m_pm:
            explicit_bilat_mm = float(m_pm.group(1))
            fixed_decimals = max(1, min(4, _decimal_places_of(explicit_bilat_mm)))
            default_decimals = fixed_decimals
            mode = "explicit_bilateral"
        elif m_asym:
            up_v, lo_v = float(m_asym.group(1)), -abs(float(m_asym.group(2)))
            explicit_asym_mm = (up_v, lo_v)
            fixed_decimals = max(1, min(4, max(_decimal_places_of(up_v), _decimal_places_of(lo_v))))
            default_decimals = fixed_decimals
            mode = "explicit_asymmetric"
        elif m_cls:
            std_class = m_cls.group(1).lower()
            mode = f"gb1804_{std_class}"
            default_decimals = {"f": 2, "m": 1, "c": 1, "v": 1}[std_class]
        else:
            mode = "custom_confirmed"
            default_decimals = 2

    # Index user-specified per-feature tolerances & ISO fits (R11.3 + R12.5 scoped per-feature / per-coordinate linkage!)
    feature_tols: dict[str, dict[str, Any]] = {}
    scoped_feature_tols: list[dict[str, Any]] = []
    for entry in (dimension_tolerances or []):
        if not isinstance(entry, dict):
            continue
        tgt = str(entry.get("target") or "").strip().lower()
        centers_raw = entry.get("centers_2d_mm")
        has_scope = bool(
            (isinstance(centers_raw, list) and centers_raw)
            or entry.get("axis")
            or entry.get("machining_face_code")
            or entry.get("entry_side")
            or entry.get("tags")
        )
        if not tgt and not has_scope:
            continue
        spec_t: dict[str, Any] = {"target": tgt, "source": "user_dimension_tolerance"}
        if isinstance(entry.get("nominal_mm"), (int, float)):
            spec_t["nominal_mm"] = float(entry["nominal_mm"])
        if entry.get("fit_code") and isinstance(entry.get("nominal_mm"), (int, float)):
            lim = lookup_gb1800_limit(float(entry["nominal_mm"]), str(entry["fit_code"]))
            spec_t.update({
                "kind": "iso_fit",
                "fit_code": lim["fit_code"],
                "upper_dev_mm": lim["upper_dev_mm"],
                "lower_dev_mm": lim["lower_dev_mm"],
                "decimals": 3,
                "suffix": f"{lim['fit_code']}({lim['upper_dev_mm']:+.3f}/{lim['lower_dev_mm']:+.3f})",
            })
        elif isinstance(entry.get("plus_mm"), (int, float)) and isinstance(entry.get("minus_mm"), (int, float)):
            up_v = float(entry["plus_mm"])
            lo_v = -abs(float(entry["minus_mm"])) if float(entry["minus_mm"]) > 0 else float(entry["minus_mm"])
            dec = max(1, min(4, max(_decimal_places_of(up_v), _decimal_places_of(lo_v))))
            spec_t.update({
                "kind": "asymmetric",
                "upper_dev_mm": up_v,
                "lower_dev_mm": lo_v,
                "decimals": dec,
                "suffix": f"({up_v:+.{dec}f}/{lo_v:+.{dec}f})",
            })
        elif isinstance(entry.get("tol_mm"), (int, float)) and float(entry["tol_mm"]) > 0:
            tv = float(entry["tol_mm"])
            dec = max(1, min(4, _decimal_places_of(tv)))
            spec_t.update({
                "kind": "bilateral",
                "tol_mm": tv,
                "decimals": dec,
                "suffix": f"±{tv:.{dec}f}",
            })
        if "kind" not in spec_t:
            continue
        if has_scope:
            scoped = dict(spec_t)
            if isinstance(centers_raw, list) and centers_raw:
                scoped["centers_2d_mm"] = [
                    [float(p[0]), float(p[1])]
                    for p in centers_raw
                    if isinstance(p, (list, tuple)) and len(p) == 2
                ]
            if entry.get("axis"):
                scoped["axis"] = str(entry["axis"]).strip().lower()
            if entry.get("machining_face_code"):
                scoped["machining_face_code"] = str(entry["machining_face_code"]).strip().upper()
            if entry.get("entry_side"):
                scoped["entry_side"] = str(entry["entry_side"]).strip().lower()
            if isinstance(entry.get("tags"), list) and entry["tags"]:
                scoped["tags"] = [str(t).strip() for t in entry["tags"]]
            scoped["pos_tol_mm"] = float(entry.get("pos_tol_mm") or 0.25)
            scoped_feature_tols.append(scoped)
        elif tgt:
            feature_tols[tgt] = spec_t

    for cf in (custom_fits or []):
        if isinstance(cf, dict) and isinstance(cf.get("nominal_mm"), (int, float)) and cf.get("fit_code"):
            nom = float(cf["nominal_mm"])
            lim = lookup_gb1800_limit(nom, str(cf["fit_code"]))
            centers_cf = cf.get("centers_2d_mm")
            if isinstance(centers_cf, list) and centers_cf:
                scoped_feature_tols.append({
                    "target": str(cf.get("target") or f"dia_{_fmt_num(nom)}").strip().lower(),
                    "source": "user_custom_fit",
                    "nominal_mm": nom,
                    "kind": "iso_fit",
                    "fit_code": lim["fit_code"],
                    "upper_dev_mm": lim["upper_dev_mm"],
                    "lower_dev_mm": lim["lower_dev_mm"],
                    "decimals": 3,
                    "suffix": f"{lim['fit_code']}({lim['upper_dev_mm']:+.3f}/{lim['lower_dev_mm']:+.3f})",
                    "centers_2d_mm": [
                        [float(p[0]), float(p[1])]
                        for p in centers_cf
                        if isinstance(p, (list, tuple)) and len(p) == 2
                    ],
                    "axis": str(cf.get("axis") or "").strip().lower(),
                    "pos_tol_mm": float(cf.get("pos_tol_mm") or 0.25),
                })
            else:
                key_d = str(cf.get("target") or f"dia_{_fmt_num(nom)}").strip().lower()
                feature_tols.setdefault(key_d, {
                    "target": key_d,
                    "source": "user_custom_fit",
                    "nominal_mm": nom,
                    "kind": "iso_fit",
                    "fit_code": lim["fit_code"],
                    "upper_dev_mm": lim["upper_dev_mm"],
                    "lower_dev_mm": lim["lower_dev_mm"],
                    "decimals": 3,
                    "suffix": f"{lim['fit_code']}({lim['upper_dev_mm']:+.3f}/{lim['lower_dev_mm']:+.3f})",
                })

    return {
        "mode": mode,
        "confirmed": bool(tol_confirmed),
        "raw_general_tolerance": raw_tol,
        "gb1804_class": std_class,
        "explicit_bilateral_mm": explicit_bilat_mm,
        "explicit_asymmetric_mm": list(explicit_asym_mm) if explicit_asym_mm else None,
        "default_decimals": default_decimals,
        "fixed_decimals": fixed_decimals,
        "feature_tolerances": feature_tols,
        "scoped_feature_tolerances": scoped_feature_tols,
    }


def match_feature_tolerance(
    policy: dict[str, Any] | None,
    *,
    target: str = "",
    val_mm: float | None = None,
    is_diameter: bool = False,
    axis: str = "",
    face_code: str = "",
    entry_side: str = "",
    center_2d_mm: list[float] | tuple[float, float] | None = None,
) -> dict[str, Any] | None:
    """R12.5 Resolve exact per-feature tolerance matching scoped coordinates/faces first, then global feature targets."""
    if not isinstance(policy, dict):
        return None
    tgt = str(target or "").strip().lower()
    ax = str(axis or "").strip().lower()
    fc = str(face_code or "").strip().upper()
    es = str(entry_side or "").strip().lower()

    # 1. Scoped feature tolerances (spatial centers / face / axis) take strict precedence
    for sc in (policy.get("scoped_feature_tolerances") or []):
        if not isinstance(sc, dict):
            continue
        sc_tgt = str(sc.get("target") or "").strip().lower()
        if sc_tgt:
            dia_key = f"dia_{_fmt_num(val_mm)}" if (is_diameter and val_mm is not None) else ""
            if sc_tgt != tgt and (not dia_key or sc_tgt != dia_key):
                continue
        if sc.get("nominal_mm") is not None and val_mm is not None:
            if abs(float(sc["nominal_mm"]) - float(val_mm)) > 0.15:
                continue
        if sc.get("axis") and ax and sc["axis"] != ax:
            continue
        if sc.get("machining_face_code") and fc and sc["machining_face_code"] != fc:
            continue
        if sc.get("entry_side") and es and sc["entry_side"] != es:
            continue
        sc_pts = sc.get("centers_2d_mm")
        if isinstance(sc_pts, list) and sc_pts:
            if not (isinstance(center_2d_mm, (list, tuple)) and len(center_2d_mm) == 2):
                continue
            ptol = float(sc.get("pos_tol_mm") or 0.25)
            if not any(math.hypot(float(center_2d_mm[0]) - p[0], float(center_2d_mm[1]) - p[1]) <= ptol for p in sc_pts):
                continue
        return sc

    # 2. Unscoped feature tolerances by exact target, then diameter key
    ftols = policy.get("feature_tolerances") if isinstance(policy.get("feature_tolerances"), dict) else {}
    ft = ftols.get(tgt) if tgt else None
    if ft is None and is_diameter and val_mm is not None:
        ft = ftols.get(f"dia_{_fmt_num(val_mm)}")
    return ft if isinstance(ft, dict) else None


def format_dimension_with_tolerance(
    val_mm: float,
    policy: dict[str, Any] | None = None,
    *,
    target: str = "",
    prefix: str = "",
    is_diameter: bool = False,
    tolerance_spec: dict[str, Any] | None = None,
    skip_feature_lookup: bool = False,
) -> str:
    """Format a drawing dimension string synchronized to user/GB tolerance precision (R11.3 + R12.5)."""
    pol = policy if isinstance(policy, dict) else {}
    if isinstance(tolerance_spec, dict):
        ft = tolerance_spec
    elif skip_feature_lookup:
        ft = None
    else:
        ft = match_feature_tolerance(pol, target=target, val_mm=val_mm, is_diameter=is_diameter)

    if isinstance(ft, dict):
        dec = int(ft.get("decimals") or 2)
        if ft.get("kind") == "iso_fit":
            # Standard GB/T 4458.4 fit notation: Ø20H7(+0.021/+0.000)
            return f"{prefix}{_fmt_num(val_mm)}{ft['suffix']}"
        return f"{prefix}{_fmt_num(val_mm, decimals=dec, fixed=True)}{ft['suffix']}"

    # Global explicit bilateral/asymmetric tolerance applies matched decimals
    if pol.get("fixed_decimals") is not None:
        dec = int(pol["fixed_decimals"])
        base = _fmt_num(val_mm, decimals=dec, fixed=True)
        if pol.get("explicit_bilateral_mm") is not None:
            return f"{prefix}{base}±{float(pol['explicit_bilateral_mm']):.{dec}f}"
        if isinstance(pol.get("explicit_asymmetric_mm"), list) and len(pol["explicit_asymmetric_mm"]) == 2:
            up_v, lo_v = float(pol["explicit_asymmetric_mm"][0]), float(pol["explicit_asymmetric_mm"][1])
            return f"{prefix}{base}({up_v:+.{dec}f}/{lo_v:+.{dec}f})"
        return f"{prefix}{base}"

    # GB/T 1804 class (f/m/c/v): preserve non-lossy fractional precision
    def_dec = int(pol.get("default_decimals") or 2)
    rv = round(float(val_mm), 3)
    if abs(rv - round(rv)) < 1e-4:
        return f"{prefix}{int(round(rv))}"
    # Avoid lossy truncation when actual dimension has 2+ decimals (e.g. 12.25 under GB/T 1804-m -> keep 12.25!)
    actual_dec = _decimal_places_of(rv)
    use_dec = max(def_dec, actual_dec) if pol.get("gb1804_class") == "f" else max(1, actual_dec)
    return f"{prefix}{rv:.{min(3, use_dec)}f}" if pol.get("gb1804_class") == "f" else f"{prefix}{_fmt_num(rv)}"



def get_gdt_catalog() -> dict[str, Any]:
    """Return full v3.9.0 GD&T, GB/T 1800.2 fits & roughness reference catalog."""
    return {
        "engine_version": "3.9.0",
        "standards": ["GB/T 1800.2-2020 (ISO 286-2)", "GB/T 1182-2018 (ISO 1101)", "GB/T 14689-2008", "GB/T 10609.1-2008"],
        "supported_hole_fits": list(SUPPORTED_HOLE_FITS),
        "supported_shaft_fits": list(SUPPORTED_SHAFT_FITS),
        "gdt_symbols": GDT_SYMBOLS,
        "surface_roughness_grades": list(SURFACE_ROUGHNESS_GRADES),
        "part_types": [
            {"id": "auto", "label": "自动识别工艺类型"},
            {"id": "shaft", "label": "车磨阶梯轴类（SKF/GB 越程槽 + 跳动）"},
            {"id": "sheet_metal", "label": "钣金折弯件（K因子展开 + 垂直度/平面度）"},
            {"id": "housing_plate", "label": "CNC 铣削板/箱体件（3-2-1 基准 + 孔群位置度）"},
            {"id": "bracket_housing", "label": "多面机加工支座/L型支架（底面+立墙垂直度+多向孔系）"},
            {"id": "gear_hub", "label": "齿轮/轮毂回转盘类（基准孔 H7 + 端面跳动）"},
        ],
    }
