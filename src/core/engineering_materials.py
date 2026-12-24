"""Authoritative GB/T engineering materials, bolt grades, and computable fit pre-check utilities.

All mechanical/strength formulas provided here are explicit *analytical pre-check* calculations
(closed-form mechanics of materials) and NEVER substitute for finite element analysis (FEA)
or physical qualification. Every material constant cites its GB/T standard and state.
"""

from __future__ import annotations

import math
import re
from typing import Any

from core import paired_fit
from validation import gb_data

# Authoritative GB/T standard engineering materials (room temperature nominal baseline).
# Shear modulus G = E / (2 * (1 + nu)).
MATERIALS: dict[str, dict[str, Any]] = {
    "Q235B": {
        "id": "Q235B",
        "name": "Q235B 碳素结构钢",
        "standard": "GB/T 700-2006（厚度 ≤16 mm 热轧态）",
        "condition": "热轧",
        "temp_range_c": [-20, 200],
        "ductile": True,
        "E_gpa": 206.0,
        "nu": 0.30,
        "G_gpa": round(206.0 / (2.0 * 1.30), 2),
        "density_kg_m3": 7850.0,
        "yield_mpa": 235.0,
        "tensile_mpa": 375.0,
        "allowable_bearing_mpa": 140.0,
        "notes": "通用焊接与结构支座钢；厚板（>16 mm）屈服强度按 GB/T 700 折减，需按实板厚核对。",
    },
    "45_QT": {
        "id": "45_QT",
        "name": "45 钢（调质）",
        "standard": "GB/T 699-2015（优质碳素结构钢，调质态参考值）",
        "condition": "调质",
        "temp_range_c": [-20, 250],
        "ductile": True,
        "E_gpa": 209.0,
        "nu": 0.29,
        "G_gpa": round(209.0 / (2.0 * 1.29), 2),
        "density_kg_m3": 7850.0,
        "yield_mpa": 355.0,
        "tensile_mpa": 600.0,
        "allowable_bearing_mpa": 210.0,
        "notes": "常用传动轴、法兰与中等载荷机械零件；大截面轴应按热处理淬透性复核屈服值。",
    },
    "40Cr_QT": {
        "id": "40Cr_QT",
        "name": "40Cr 合金结构钢（调质）",
        "standard": "GB/T 3077-2015（合金结构钢，调质态参考值）",
        "condition": "调质",
        "temp_range_c": [-30, 300],
        "ductile": True,
        "E_gpa": 211.0,
        "nu": 0.28,
        "G_gpa": round(211.0 / (2.0 * 1.28), 2),
        "density_kg_m3": 7850.0,
        "yield_mpa": 785.0,
        "tensile_mpa": 980.0,
        "allowable_bearing_mpa": 320.0,
        "notes": "高强传动轴、齿轮轴与重载连接件；交变载荷下仍需补充疲劳校核与应力集中系数。",
    },
    "304": {
        "id": "304",
        "name": "06Cr19Ni10（304 不锈钢）",
        "standard": "GB/T 3280-2015（奥氏体不锈钢，固溶态）",
        "condition": "固溶",
        "temp_range_c": [-40, 350],
        "ductile": True,
        "E_gpa": 193.0,
        "nu": 0.29,
        "G_gpa": round(193.0 / (2.0 * 1.29), 2),
        "density_kg_m3": 7930.0,
        "yield_mpa": 205.0,
        "tensile_mpa": 520.0,
        "allowable_bearing_mpa": 130.0,
        "notes": "耐蚀结构件与阀件；屈服以 Rp0.2 计，不锈钢螺纹配合应防咬合。",
    },
    "6061_T6": {
        "id": "6061_T6",
        "name": "6061-T6 铝合金",
        "standard": "GB/T 3880.2-2012（铝及铝合金轧制板材，T6 态）",
        "condition": "T6 固溶人工时效",
        "temp_range_c": [-40, 120],
        "ductile": True,
        "E_gpa": 68.9,
        "nu": 0.33,
        "G_gpa": round(68.9 / (2.0 * 1.33), 2),
        "density_kg_m3": 2700.0,
        "yield_mpa": 240.0,
        "tensile_mpa": 290.0,
        "allowable_bearing_mpa": 120.0,
        "notes": "轻量化支座、法兰与自动化夹具；弹性模量约为钢的 1/3，设计时需重点校核刚度与挠度。",
    },
    "HT250": {
        "id": "HT250",
        "name": "HT250 灰铸铁",
        "standard": "GB/T 9439-2010（灰铸铁件，单铸试棒）",
        "condition": "铸态",
        "temp_range_c": [-20, 250],
        "ductile": False,
        "E_gpa": 120.0,
        "nu": 0.26,
        "G_gpa": round(120.0 / (2.0 * 1.26), 2),
        "density_kg_m3": 7200.0,
        "yield_mpa": 150.0,
        "tensile_mpa": 250.0,
        "allowable_bearing_mpa": 160.0,
        "notes": "脆性铸造材料（支承座/箱体减振优），不宜承受大拉弯冲击；解析校核采用保守拉应力基准并提示壁厚敏感性。",
    },
}

# GB/T 3098.1-2010 bolt mechanical property classes.
BOLT_GRADES: dict[str, dict[str, Any]] = {
    "4.8": {
        "grade": "4.8",
        "standard": "GB/T 3098.1-2010",
        "tensile_mpa": 420.0,
        "yield_mpa": 340.0,
        "proof_mpa": 310.0,
    },
    "8.8": {
        "grade": "8.8",
        "standard": "GB/T 3098.1-2010",
        "tensile_mpa": 800.0,
        "yield_mpa": 640.0,
        "proof_mpa": 580.0,
    },
    "10.9": {
        "grade": "10.9",
        "standard": "GB/T 3098.1-2010",
        "tensile_mpa": 1040.0,
        "yield_mpa": 940.0,
        "proof_mpa": 830.0,
    },
    "12.9": {
        "grade": "12.9",
        "standard": "GB/T 3098.1-2010",
        "tensile_mpa": 1220.0,
        "yield_mpa": 1100.0,
        "proof_mpa": 970.0,
    },
}

# GB/T 1800.1-2020 / ISO 286-1 Table 2 shaft fundamental deviations (in um, >3..250 mm).
# Negative = upper deviation es (f, g); Positive = lower deviation ei (k, m, n, s).
_SHAFT_FUNDAMENTAL_UM: dict[str, list[tuple[float, float, float]]] = {
    "f": [
        (3, 6, -10.0), (6, 10, -13.0), (10, 18, -16.0), (18, 30, -20.0),
        (30, 50, -25.0), (50, 80, -30.0), (80, 120, -36.0), (120, 180, -43.0), (180, 250, -50.0),
    ],
    "g": [
        (3, 6, -4.0), (6, 10, -5.0), (10, 18, -6.0), (18, 30, -7.0),
        (30, 50, -9.0), (50, 80, -10.0), (80, 120, -12.0), (120, 180, -14.0), (180, 250, -15.0),
    ],
    # k shaft: positive ei applies to IT4..IT7 per GB/T 1800.1 Table 2 (IT<=3 or IT>=8 -> 0)
    "k": [
        (3, 6, 1.0), (6, 10, 1.0), (10, 18, 1.0), (18, 30, 2.0),
        (30, 50, 2.0), (50, 80, 2.0), (80, 120, 3.0), (120, 180, 3.0), (180, 250, 4.0),
    ],
    "m": [
        (3, 6, 4.0), (6, 10, 6.0), (10, 18, 7.0), (18, 30, 8.0),
        (30, 50, 9.0), (50, 80, 11.0), (80, 120, 13.0), (120, 180, 15.0), (180, 250, 17.0),
    ],
    "n": [
        (3, 6, 8.0), (6, 10, 10.0), (10, 18, 12.0), (18, 30, 15.0),
        (30, 50, 17.0), (50, 80, 20.0), (80, 120, 23.0), (120, 180, 27.0), (180, 250, 31.0),
    ],
    "s": [
        (3, 6, 19.0), (6, 10, 23.0), (10, 18, 28.0), (18, 30, 35.0),
        (30, 50, 43.0), (50, 65, 53.0), (65, 80, 59.0), (80, 100, 71.0),
        (100, 120, 79.0), (120, 140, 92.0), (140, 160, 100.0), (160, 180, 108.0),
        (180, 200, 122.0), (200, 225, 130.0), (225, 250, 140.0),
    ],
}

# Computable fit presets backed directly by GB/T 1800.1-2020 & GB/T 1800.2-2020.
COMPUTABLE_FIT_PRESETS: list[dict[str, str]] = [
    {"code": "H7/g6", "label": "H7/g6（基孔制精密滑动间隙配合，GB/T 1800.1/2）"},
    {"code": "H8/f7", "label": "H8/f7（基孔制一般转动/油膜间隙配合，GB/T 1800.1/2）"},
    {"code": "H7/h6", "label": "H7/h6（基孔制精密滑移/定位配合，GB/T 1800.2）"},
    {"code": "H8/h7", "label": "H8/h7（基孔制一般定位间隙配合，GB/T 1800.2）"},
    {"code": "H7/js6", "label": "H7/js6（基孔制轻过渡精准对中，GB/T 1800.2）"},
    {"code": "H7/k6", "label": "H7/k6（轴承内圈/轮毂常用轻过渡配合，GB/T 1800.1/2）"},
    {"code": "H7/m6", "label": "H7/m6（中过渡定位配合，GB/T 1800.1/2）"},
    {"code": "H7/n6", "label": "H7/n6（紧过渡定位配合，GB/T 1800.1/2）"},
    {"code": "H7/s6", "label": "H7/s6（压装过盈配合，GB/T 1800.1/2）"},
    {"code": "K7/h6", "label": "K7/h6（基轴制轻过渡定位，GB/T 1800.1/2）"},
    {"code": "M7/h6", "label": "M7/h6（基轴制中过渡定位，GB/T 1800.1/2）"},
    {"code": "N7/h6", "label": "N7/h6（基轴制紧过渡定位，GB/T 1800.1/2）"},
]

_FIT_PAIR_RE = re.compile(r"^\s*([A-Z]{1,2}\d{1,2})\s*/\s*([a-z]{1,2}\d{1,2})\s*$")
_SINGLE_BAND_RE = re.compile(r"^\s*([A-Za-z]{1,2})(\d{1,2})\s*$")


def _shaft_extended_deviations_um(nominal_mm: float, band: str) -> tuple[float, float] | None:
    """Resolve shaft bands f/g/k/m/n/s using GB/T 1800.1-2020 Table 2 + GB/T 1800.2 IT."""
    m = _SINGLE_BAND_RE.fullmatch(str(band or ""))
    if not m:
        return None
    letter, grade = m.group(1), int(m.group(2))
    if letter not in _SHAFT_FUNDAMENTAL_UM:
        return None
    if grade < 4 or grade > 11:
        return None
    it = gb_data.it_value_um(nominal_mm, grade)
    if it is None:
        return None
    fund = None
    for lo, hi, val in _SHAFT_FUNDAMENTAL_UM[letter]:
        if lo < nominal_mm <= hi:
            fund = val
            break
    if fund is None:
        return None
    if letter == "k" and grade > 7:
        fund = 0.0
    if letter in ("f", "g"):
        # Negative fundamental deviation is upper deviation es
        es = fund
        ei = es - float(it)
        return (ei, es)
    # Positive fundamental deviation is lower deviation ei
    ei = fund
    es = ei + float(it)
    return (ei, es)


def estimate_stress_concentration(
    kind: str,
    *,
    fillet_r_mm: float = 0.0,
    section_mm: float = 10.0,
    step_ratio: float = 1.3,
) -> dict[str, Any]:
    """Conservative closed-form Peterson-style stress concentration estimate Kt (not FEA).

    Provides engineering warning & notch-adjusted reference stress alongside nominal stress.
    """
    sec = max(float(section_mm), 1.0)
    r = max(float(fillet_r_mm), 0.0)
    if r <= 0.05:
        kt = 2.4 if kind == "stepped_shaft" else 2.2
        note = "当前几何未设根部过渡圆角（按 R≈0 尖角保守取 Kt 参考值，实件加工必须增加退刀槽/过渡圆角并做 FEA 细网格核验）。"
    else:
        ratio = max(r / sec, 0.01)
        if kind == "stepped_shaft":
            # Smooth stepped shoulder Peterson approximation bounded [1.15, 2.6]
            step_factor = min(max(float(step_ratio) - 1.0, 0.1), 1.0)
            kt = min(2.6, max(1.15, 1.0 + (0.65 * math.sqrt(step_factor)) / math.pow(ratio, 0.28) * 0.42))
            note = f"按阶梯轴肩过渡圆角 r/d={ratio:.3f}、D/d={step_ratio:.2f} 估算弯曲/扭转应力集中参考系数 Kt。"
        else:
            kt = min(2.4, max(1.12, 1.0 + 0.38 / math.pow(ratio, 0.25)))
            note = f"按转角过渡圆角 r/t={ratio:.3f} 估算局部应力集中参考系数 Kt。"
    return {
        "kind": kind,
        "kt": round(kt, 2),
        "fillet_r_mm": round(r, 2),
        "note": note,
    }


def list_materials() -> list[dict[str, Any]]:
    """Return all standard engineering materials in stable order."""
    return [dict(v) for v in MATERIALS.values()]


def get_material(material_id: str) -> dict[str, Any]:
    """Lookup an engineering material by id, raising ValueError if unknown."""
    key = str(material_id or "").strip()
    if key not in MATERIALS:
        raise ValueError(f"未知材料牌号：{material_id!r}（可选：{' / '.join(MATERIALS)}）")
    return dict(MATERIALS[key])


def list_bolt_grades() -> list[dict[str, Any]]:
    """Return GB/T 3098.1 bolt grades."""
    return [dict(v) for v in BOLT_GRADES.values()]


def bolt_stress_area_mm2(spec: str) -> tuple[float, float, float]:
    """Return (nominal_d_mm, pitch_mm, tensile_stress_area_As_mm2) per GB/T 196 & GB/T 3098.1."""
    clean = str(spec or "").upper().strip()
    tap_d, pitch = gb_data.tap_drill_diameter(clean)
    if tap_d is None or pitch is None:
        raise ValueError(f"不支持的螺栓规格：{spec!r}（支持 M4–M24 粗牙或显式螺距）")
    nom_d = round(tap_d + pitch, 4)
    # GB/T 3098.1-2010 Eq. As = pi/4 * (d - 0.9382 * P)^2
    d_eff = nom_d - 0.9382 * pitch
    area = math.pi * 0.25 * d_eff * d_eff
    return nom_d, pitch, round(area, 3)


def check_bolt_group(
    spec: str,
    count: int,
    grade: str = "8.8",
    *,
    axial_total_n: float = 0.0,
    shear_total_n: float = 0.0,
    min_sf: float = 1.5,
) -> dict[str, Any]:
    """Analytical strength pre-check for a symmetric bolt group (GB/T 3098.1 + GB/T 5277)."""
    if count < 1:
        raise ValueError("螺栓数量必须 ≥ 1")
    grade_key = str(grade or "8.8").strip()
    if grade_key not in BOLT_GRADES:
        raise ValueError(f"不支持的螺栓性能等级：{grade!r}（可选：4.8 / 8.8 / 10.9 / 12.9）")
    bolt_mat = BOLT_GRADES[grade_key]
    nom_d, pitch, area_s = bolt_stress_area_mm2(spec)
    clr_d = gb_data.clearance_hole_diameter(spec, "medium")

    f_t = abs(float(axial_total_n)) / count
    f_v = abs(float(shear_total_n)) / count
    sigma_t = f_t / area_s if area_s > 0 else 0.0
    tau_v = f_v / area_s if area_s > 0 else 0.0
    # Combined equivalent stress (von Mises) on bolt stress area
    sigma_eq = math.hypot(sigma_t, math.sqrt(3.0) * tau_v)
    sf = (bolt_mat["yield_mpa"] / sigma_eq) if sigma_eq > 1e-9 else 999.0
    passed = sf >= min_sf

    return {
        "spec": str(spec).upper().strip(),
        "grade": grade_key,
        "standard": bolt_mat["standard"],
        "count": int(count),
        "nominal_d_mm": nom_d,
        "pitch_mm": pitch,
        "clearance_hole_d_mm": clr_d,
        "stress_area_mm2": area_s,
        "per_bolt_tension_n": round(f_t, 2),
        "per_bolt_shear_n": round(f_v, 2),
        "tensile_stress_mpa": round(sigma_t, 2),
        "shear_stress_mpa": round(tau_v, 2),
        "equivalent_stress_mpa": round(sigma_eq, 2),
        "yield_mpa": bolt_mat["yield_mpa"],
        "safety_factor": round(min(sf, 999.0), 3),
        "min_required_sf": float(min_sf),
        "passed": bool(passed),
        "note": "解析初算（按均布受力与 GB/T 3098.1 应力截面积 As 校核，不含预紧松弛与偏心撬力有限元分析）。",
    }


def nearest_gb_fillet(value_mm: float) -> float:
    """Return the nearest GB/T 6403.4-2008 table-1 standard radius/chamfer value."""
    v = float(value_mm)
    return min(gb_data.GB6403_4_RADII, key=lambda r: (abs(r - v), r))


def evaluate_hole_shaft_fit(
    nominal_mm: float,
    fit_code: str | None = None,
    *,
    hole_limits_mm: dict[str, float] | None = None,
    shaft_limits_mm: dict[str, float] | None = None,
    nominal_clearance_mm: float | None = None,
    required_clearance_mm: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Evaluate hole/shaft fit strictly from GB/T 1800.2 computable bands or explicit limits.

    Never invents uningested ISO fundamental deviations (e.g., g6/s6). Uses core.paired_fit
    for exact Decimal extreme-size interval arithmetic.
    """
    d = float(nominal_mm)
    if not math.isfinite(d) or d <= 0:
        raise ValueError("公称配合直径必须为正数")

    hole_nom = d
    shaft_nom = d if nominal_clearance_mm is None else round(d - float(nominal_clearance_mm), 6)
    h_lim = hole_limits_mm
    s_lim = shaft_limits_mm
    source_note = "explicit_limits"

    code = str(fit_code or "").strip()
    if code and h_lim is None and s_lim is None:
        m = _FIT_PAIR_RE.fullmatch(code)
        if not m:
            return {
                "status": "invalid_fit_code",
                "fit_code": code,
                "nominal_mm": d,
                "computable": False,
                "engineering_accepted": False,
                "message": f"配合代号格式无效：{code!r}（示例：H7/h6、H8/h7、H7/js6）",
            }
        hole_band, shaft_band = m.group(1), m.group(2)
        h_dev = gb_data.limit_deviations_um(d, hole_band)
        s_dev = gb_data.limit_deviations_um(d, shaft_band)
        used_ext = False
        if s_dev is None:
            s_dev = _shaft_extended_deviations_um(d, shaft_band)
            used_ext = s_dev is not None
        if h_dev is None or s_dev is None:
            missing = []
            if h_dev is None:
                missing.append(hole_band)
            if s_dev is None:
                missing.append(shaft_band)
            return {
                "status": "not_ingested",
                "fit_code": f"{hole_band}/{shaft_band}",
                "nominal_mm": d,
                "computable": False,
                "engineering_accepted": False,
                "missing_bands": missing,
                "computable_presets": [p["code"] for p in COMPUTABLE_FIT_PRESETS],
                "message": (
                    f"公差带 {'、'.join(missing)} 尚未在 GB/T 1800.1 权威数据表入库，拒绝臆造数值；"
                    f"可改选已入库配合（{', '.join(p['code'] for p in COMPUTABLE_FIT_PRESETS)}）或手填显式上下极限尺寸。"
                ),
            }
        h_lim = {"lower": round(d + h_dev[0] / 1000.0, 6), "upper": round(d + h_dev[1] / 1000.0, 6)}
        s_lim = {"lower": round(d + s_dev[0] / 1000.0, 6), "upper": round(d + s_dev[1] / 1000.0, 6)}
        shaft_nom = d
        std_tag = "GB/T 1800.1/2-2020" if used_ext else "GB/T 1800.2-2020"
        source_note = f"{std_tag} ({hole_band}/{shaft_band})"

    pair_payload: dict[str, Any] = {
        "id": f"fit_D{d:g}_{code or 'nominal'}",
        "hole": {
            "component_id": "housing",
            "feature_id": "bore",
            "source": source_note,
            "dimension_kind": "diameter",
            "unit": "mm",
            "nominal": hole_nom,
            "limits": h_lim,
        },
        "shaft": {
            "component_id": "shaft",
            "feature_id": "journal",
            "source": source_note,
            "dimension_kind": "diameter",
            "unit": "mm",
            "nominal": shaft_nom,
            "limits": s_lim,
        },
    }
    if required_clearance_mm is not None:
        pair_payload["required_diametral_clearance_mm"] = required_clearance_mm

    audit_res = paired_fit.audit(pair_payload)
    audit_res["fit_code"] = code or "nominal_only"
    audit_res["nominal_mm"] = d
    audit_res["source"] = source_note
    audit_res["hole_limits_mm"] = h_lim
    audit_res["shaft_limits_mm"] = s_lim
    audit_res["computable"] = audit_res.get("limit_clearance_mm") is not None
    return audit_res


# ---------------------------------------------------------------------------
# 4. GB/T 1095-2003 Flat Key & Fillet Weld Closed-Form Pre-Checks (v3.3.0)
# ---------------------------------------------------------------------------

# (d_min_excl, d_max_incl, b_mm, h_mm, t1_shaft_mm, t2_hub_mm) per GB/T 1095-2003 Table 1
_GB1095_KEYS: list[tuple[float, float, float, float, float, float]] = [
    (6.0, 8.0, 2.0, 2.0, 1.2, 1.0),
    (8.0, 10.0, 3.0, 3.0, 1.8, 1.4),
    (10.0, 12.0, 4.0, 4.0, 2.5, 1.8),
    (12.0, 17.0, 5.0, 5.0, 3.0, 2.3),
    (17.0, 22.0, 6.0, 6.0, 3.5, 2.8),
    (22.0, 30.0, 8.0, 7.0, 4.0, 3.3),
    (30.0, 38.0, 10.0, 8.0, 5.0, 3.3),
    (38.0, 44.0, 12.0, 8.0, 5.0, 3.3),
    (44.0, 50.0, 14.0, 9.0, 5.5, 3.8),
    (50.0, 58.0, 16.0, 10.0, 6.0, 4.3),
    (58.0, 65.0, 18.0, 11.0, 7.0, 4.4),
    (65.0, 75.0, 20.0, 12.0, 7.5, 4.9),
    (75.0, 85.0, 22.0, 14.0, 9.0, 5.4),
    (85.0, 95.0, 25.0, 14.0, 9.0, 5.4),
    (95.0, 110.0, 28.0, 16.0, 10.0, 6.4),
]


def lookup_gb1095_key(shaft_d_mm: float) -> dict[str, Any]:
    """Lookup standard flat key cross-section (b, h, t1, t2) per GB/T 1095-2003."""
    d = float(shaft_d_mm)
    for lo, hi, b, h, t1, t2 in _GB1095_KEYS:
        if lo < d <= hi:
            return {
                "standard": "GB/T 1095-2003",
                "shaft_d_mm": round(d, 3),
                "range_mm": [lo, hi],
                "b_mm": b,
                "h_mm": h,
                "t1_shaft_mm": t1,
                "t2_hub_mm": t2,
                "found": True,
            }
    return {
        "standard": "GB/T 1095-2003",
        "shaft_d_mm": round(d, 3),
        "range_mm": None,
        "b_mm": None,
        "h_mm": None,
        "t1_shaft_mm": None,
        "t2_hub_mm": None,
        "found": False,
    }


def check_flat_key(
    shaft_d_mm: float,
    hub_length_mm: float,
    torque_nm: float,
    *,
    hub_material_yield_mpa: float = 235.0,
    key_yield_mpa: float = 355.0,
    min_sf: float = 1.5,
    key_type: str = "A",
) -> dict[str, Any]:
    """Closed-form bearing pressure & shear check for a GB/T 1095-2003 ordinary flat key."""
    spec = lookup_gb1095_key(shaft_d_mm)
    if not spec["found"]:
        return {
            **spec,
            "applicable": False,
            "key_spec": None,
            "passed": False,
            "safety_factor": 0.0,
            "note": f"轴径 Ø{shaft_d_mm:g} mm 超出 GB/T 1095-2003 表内常用范围 (6..110 mm]。",
        }
    d = float(shaft_d_mm)
    b = float(spec["b_mm"])
    h = float(spec["h_mm"])
    t1 = float(spec["t1_shaft_mm"])
    ktype = str(key_type or "A").upper()
    # Working contact height k = h - t1 (classic mechanical design formula)
    k_mm = max(h - t1, 0.5)
    # Effective working length l_eff: round-end Type A deducts b; flat-end Type B uses full key length
    l_key = max(float(hub_length_mm) - 4.0, b * 1.5)
    l_eff = max(l_key - b, 4.0) if ktype == "A" else max(l_key, 4.0)
    t_nmm = abs(float(torque_nm)) * 1000.0
    f_tan_n = (2.0 * t_nmm) / max(d, 1.0)
    # Bearing (crushing) stress on weaker member (hub vs key) and key shear stress
    sigma_p_mpa = f_tan_n / (k_mm * l_eff)
    tau_k_mpa = f_tan_n / (b * l_eff)
    # Conservative allowable bearing stress (~0.65 * min yield) and shear (~0.577 * key_yield)
    allow_p_ref = min(float(hub_material_yield_mpa), float(key_yield_mpa)) * 0.65
    sf_bearing = allow_p_ref / sigma_p_mpa if sigma_p_mpa > 1e-9 else 999.0
    sf_shear = (float(key_yield_mpa) / math.sqrt(3.0)) / tau_k_mpa if tau_k_mpa > 1e-9 else 999.0
    sf = min(sf_bearing, sf_shear)
    return {
        **spec,
        "applicable": True,
        "key_type": ktype,
        "key_spec": f"GB/T 1095 {ktype}{b:g}×{h:g}",
        "key_length_mm": round(l_key, 2),
        "effective_length_mm": round(l_eff, 2),
        "contact_height_mm": round(k_mm, 2),
        "tangential_force_n": round(f_tan_n, 2),
        "bearing_stress_mpa": round(sigma_p_mpa, 2),
        "shear_stress_mpa": round(tau_k_mpa, 2),
        "safety_factor": round(min(sf, 999.0), 3),
        "min_required_sf": float(min_sf),
        "passed": bool(sf >= min_sf),
        "note": "按 GB/T 1095-2003 键截面查表，校核键侧面挤压应力与键截面剪应力（保守初算，冲击/双向交变载荷须独立 FEA 与疲劳核验）。",
    }


def check_fillet_weld(
    leg_size_mm: float,
    total_weld_length_mm: float,
    *,
    shear_force_n: float = 0.0,
    bending_moment_nmm: float = 0.0,
    section_arm_mm: float = 20.0,
    electrode_yield_mpa: float = 235.0,
    min_sf: float = 2.0,
) -> dict[str, Any]:
    """Conservative fillet weld throat shear/bending stress pre-check (GB 50017 effective throat a = 0.7 * K)."""
    k_mm = max(float(leg_size_mm), 1.0)
    a_mm = 0.7 * k_mm
    l_mm = max(float(total_weld_length_mm), 5.0)
    arm = max(float(section_arm_mm), 4.0)
    area_w = a_mm * l_mm
    tau_v = abs(float(shear_force_n)) / area_w
    # Conservative bending equivalent shear on throat group
    tau_m = abs(float(bending_moment_nmm)) / max(area_w * arm * 0.5, 1.0)
    tau_eq = math.hypot(tau_v, tau_m)
    allow_tau = float(electrode_yield_mpa) / math.sqrt(3.0)
    sf = allow_tau / tau_eq if tau_eq > 1e-9 else 999.0
    return {
        "standard": "GB 50017 / 角焊缝有效喉厚法 (a=0.7K)",
        "leg_size_mm": round(k_mm, 2),
        "leg_mm": round(k_mm, 2),
        "throat_mm": round(a_mm, 2),
        "total_length_mm": round(l_mm, 2),
        "throat_area_mm2": round(area_w, 2),
        "equivalent_throat_stress_mpa": round(tau_eq, 2),
        "combined_throat_stress_mpa": round(tau_eq, 2),
        "safety_factor": round(min(sf, 999.0), 3),
        "min_required_sf": float(min_sf),
        "passed": bool(sf >= min_sf),
        "note": "按角焊缝有效喉厚 a=0.7K 进行保守合成应力初算（未含焊趾残余应力与疲劳评估）。",
    }
