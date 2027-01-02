# -*- coding: utf-8 -*-
"""Authoritative Mechanical Drivetrain, Bearing Life, High-Cycle Fatigue & Spring Calculator (v1.8.0).

Zero-COM deterministic engineering verification suite covering four core industrial design domains:
  1. `gear_iso6336`    — ISO 6336 / GB/T 3480 external spur & helical gear contact (σ_H) & root bending (σ_F)
  2. `bearing_iso281`  — ISO 281 / GB/T 6391 rolling bearing dynamic equivalent load P, static S0, L10 & L10h life
  3. `fatigue_goodman` — High-cycle fatigue Marin factors (ka..ke), Neuber Kf, Modified Goodman / Gerber / Soderberg & Basquin N
  4. `helical_spring`  — Compression spring stiffness k, Wahl stress τ_max, solid height, buckling & surge frequency

All calculations cite explicit handbook constants and carry clear engineering-precheck disclaimers.
"""

from __future__ import annotations

import math
from typing import Any

# ===========================================================================
# 1. ISO 6336 / GB/T 3480 Spur & Helical Gear Strength
# ===========================================================================
_GEAR_MATERIALS: dict[str, dict[str, Any]] = {
    "45_QT": {
        "name": "45 钢（调质 220~250 HBS）",
        "standard": "GB/T 3480 / ISO 6336-5 (MQ)",
        "e_mpa": 209000.0,
        "nu": 0.29,
        "sigma_hlim_mpa": 550.0,
        "sigma_flim_mpa": 215.0,
    },
    "40Cr_QT": {
        "name": "40Cr 合金钢（调质 260~280 HBS）",
        "standard": "GB/T 3480 / ISO 6336-5 (MQ)",
        "e_mpa": 211000.0,
        "nu": 0.28,
        "sigma_hlim_mpa": 620.0,
        "sigma_flim_mpa": 250.0,
    },
    "42CrMo_QT": {
        "name": "42CrMo 合金钢（调质 280~320 HBS）",
        "standard": "GB/T 3480 / ISO 6336-5 (MQ)",
        "e_mpa": 212000.0,
        "nu": 0.28,
        "sigma_hlim_mpa": 690.0,
        "sigma_flim_mpa": 280.0,
    },
    "20CrMnTi_Carb": {
        "name": "20CrMnTi 渗碳淬火（58~62 HRC）",
        "standard": "GB/T 3480 / ISO 6336-5 (MQ)",
        "e_mpa": 210000.0,
        "nu": 0.29,
        "sigma_hlim_mpa": 1450.0,
        "sigma_flim_mpa": 430.0,
    },
    "HT250": {
        "name": "HT250 灰铸铁",
        "standard": "GB/T 9439 / ISO 6336-5",
        "e_mpa": 120000.0,
        "nu": 0.26,
        "sigma_hlim_mpa": 330.0,
        "sigma_flim_mpa": 95.0,
    },
    "C360_Brass": {
        "name": "C360 易切黄铜",
        "standard": "ASTM B16 / 参考估算",
        "e_mpa": 97000.0,
        "nu": 0.34,
        "sigma_hlim_mpa": 280.0,
        "sigma_flim_mpa": 100.0,
    },
    "POM": {
        "name": "POM 聚甲醛（干运转参考）",
        "standard": "VDI 2736 参考估算",
        "e_mpa": 2900.0,
        "nu": 0.35,
        "sigma_hlim_mpa": 45.0,
        "sigma_flim_mpa": 24.0,
    },
}

_GEAR_MAT_ALIASES = {
    "45": "45_QT", "45钢": "45_QT", "45_qt": "45_QT",
    "40cr": "40Cr_QT", "40cr_qt": "40Cr_QT", "4140": "40Cr_QT",
    "42crmo": "42CrMo_QT", "42crmo_qt": "42CrMo_QT",
    "20crmnti": "20CrMnTi_Carb", "20crmnti_carb": "20CrMnTi_Carb", "渗碳钢": "20CrMnTi_Carb",
    "ht250": "HT250", "c360": "C360_Brass", "c360_brass": "C360_Brass", "pom": "POM",
}

# ISO 6336-3 standard rack (alpha_n=20 deg, ha*=1.0, c*=0.25, x=0) Y_Fa & Y_Sa lookup by virtual teeth z_v
_ISO6336_YF_YS_TABLE: tuple[tuple[float, float, float], ...] = (
    (14.0, 3.22, 1.49),
    (17.0, 2.97, 1.53),
    (20.0, 2.80, 1.56),
    (24.0, 2.65, 1.59),
    (30.0, 2.52, 1.63),
    (40.0, 2.40, 1.67),
    (60.0, 2.28, 1.73),
    (100.0, 2.19, 1.79),
    (200.0, 2.12, 1.85),
)


def _interp_table(x: float, rows: tuple[tuple[float, ...], ...], col: int) -> float:
    if x <= rows[0][0]:
        return float(rows[0][col])
    if x >= rows[-1][0]:
        return float(rows[-1][col])
    for i in range(len(rows) - 1):
        x0, x1 = rows[i][0], rows[i + 1][0]
        if x0 <= x <= x1:
            t = (x - x0) / (x1 - x0)
            return float(rows[i][col] * (1.0 - t) + rows[i + 1][col] * t)
    return float(rows[-1][col])


def _resolve_gear_material(mat_name: str) -> tuple[str, dict[str, Any]]:
    key_raw = str(mat_name or "40Cr_QT").strip().lower().replace("-", "_").replace(" ", "")
    canon = _GEAR_MAT_ALIASES.get(key_raw)
    if canon and canon in _GEAR_MATERIALS:
        return canon, dict(_GEAR_MATERIALS[canon])
    for k in _GEAR_MATERIALS:
        if k.lower() == key_raw:
            return k, dict(_GEAR_MATERIALS[k])
    raise ValueError(f"不支持的齿轮材料牌号 {mat_name!r}，可选：{sorted(_GEAR_MATERIALS.keys())}")


def calculate_gear_iso6336(
    *,
    module_mm: float,
    z1: int,
    z2: int,
    face_width_mm: float,
    torque_nm: float | None = None,
    power_kw: float | None = None,
    rpm1: float = 1500.0,
    helix_angle_deg: float = 0.0,
    pressure_angle_deg: float = 20.0,
    material_pinion: str = "40Cr_QT",
    material_wheel: str | None = None,
    sigma_hlim_mpa: float | None = None,
    sigma_flim_mpa: float | None = None,
    k_a: float = 1.25,
    k_v: float = 1.10,
    k_h_beta: float = 1.15,
    k_f_beta: float = 1.15,
    min_sf_h: float = 1.10,
    min_sf_f: float = 1.40,
) -> dict[str, Any]:
    """Evaluate ISO 6336 / GB/T 3480 external spur or helical gear pair contact and root bending strength."""
    mn = float(module_mm)
    z1_i, z2_i = int(z1), int(z2)
    b = float(face_width_mm)
    beta_deg = abs(float(helix_angle_deg))
    alpha_n_deg = float(pressure_angle_deg)
    if mn <= 0 or z1_i < 6 or z2_i < 6 or b <= 0:
        raise ValueError("模数、齿数（>=6）和齿宽必须为正值")
    if beta_deg >= 45.0:
        raise ValueError("螺旋角 beta 须小于 45°")

    n1 = float(rpm1)
    if torque_nm is None:
        if power_kw is None or n1 <= 0:
            raise ValueError("必须提供 torque_nm 或 (power_kw + rpm1 > 0)")
        t1_nm = 9549.2966 * float(power_kw) / n1
    else:
        t1_nm = abs(float(torque_nm))
    if t1_nm <= 0:
        raise ValueError("输入扭矩 torque_nm 必须大于 0")
    p_kw = (t1_nm * n1 / 9549.2966) if n1 > 0 else 0.0

    m1_id, m1 = _resolve_gear_material(material_pinion)
    m2_id, m2 = _resolve_gear_material(material_wheel or material_pinion)
    if sigma_hlim_mpa is not None:
        m1["sigma_hlim_mpa"] = float(sigma_hlim_mpa)
        m2["sigma_hlim_mpa"] = float(sigma_hlim_mpa)
    if sigma_flim_mpa is not None:
        m1["sigma_flim_mpa"] = float(sigma_flim_mpa)
        m2["sigma_flim_mpa"] = float(sigma_flim_mpa)

    beta = math.radians(beta_deg)
    alpha_n = math.radians(alpha_n_deg)
    cos_b = math.cos(beta)
    sin_b = math.sin(beta)
    tan_at = math.tan(alpha_n) / cos_b
    alpha_t = math.atan(tan_at)
    cos_at = math.cos(alpha_t)
    beta_b = math.atan(math.tan(beta) * cos_at)

    mt = mn / cos_b
    d1 = mt * z1_i
    d2 = mt * z2_i
    a_mm = 0.5 * (d1 + d2)
    u = z2_i / z1_i
    da1 = d1 + 2.0 * mn
    da2 = d2 + 2.0 * mn
    db1 = d1 * cos_at
    db2 = d2 * cos_at

    # Transverse & overlap contact ratios
    eps_alpha = (
        math.sqrt(max(0.0, (0.5 * da1) ** 2 - (0.5 * db1) ** 2))
        + math.sqrt(max(0.0, (0.5 * da2) ** 2 - (0.5 * db2) ** 2))
        - a_mm * math.sin(alpha_t)
    ) / (math.pi * mt * cos_at)
    eps_beta = (b * sin_b) / (math.pi * mn) if beta_deg > 1e-6 else 0.0
    eps_gamma = eps_alpha + eps_beta

    # Undercut check (unmodified standard tooth ha*=1)
    z_min_undercut = (2.0 * (cos_b ** 3)) / (math.sin(alpha_n) ** 2)
    undercut_risk_z1 = z1_i < math.floor(z_min_undercut)

    # Pitch-line velocity and gear mesh forces (N)
    v_ms = (math.pi * d1 * n1) / 60000.0 if n1 > 0 else 0.0
    ft_n = 2000.0 * t1_nm / d1
    fr_n = ft_n * tan_at
    fa_n = ft_n * math.tan(beta)

    # Contact Hertz stress (ISO 6336-2)
    ze = math.sqrt(
        1.0 / (math.pi * (((1.0 - m1["nu"] ** 2) / m1["e_mpa"]) + ((1.0 - m2["nu"] ** 2) / m2["e_mpa"])))
    )
    zh = math.sqrt((2.0 * math.cos(beta_b)) / ((cos_at ** 2) * tan_at))
    if eps_beta <= 1e-6:
        z_eps = math.sqrt(max(0.5, (4.0 - eps_alpha) / 3.0))
    elif eps_beta < 1.0:
        z_eps = math.sqrt(max(0.5, ((4.0 - eps_alpha) / 3.0) * (1.0 - eps_beta) + (eps_beta / max(eps_alpha, 0.5))))
    else:
        z_eps = math.sqrt(1.0 / max(eps_alpha, 0.5))
    z_beta = math.sqrt(cos_b)

    sigma_h0 = zh * ze * z_eps * z_beta * math.sqrt((ft_n / (d1 * b)) * ((u + 1.0) / u))
    sigma_h = sigma_h0 * math.sqrt(float(k_a) * float(k_v) * float(k_h_beta))

    # Root bending stress (ISO 6336-3) for pinion & wheel
    zv1 = z1_i / (cos_b ** 3)
    zv2 = z2_i / (cos_b ** 3)
    yfa1 = _interp_table(zv1, _ISO6336_YF_YS_TABLE, 1)
    ysa1 = _interp_table(zv1, _ISO6336_YF_YS_TABLE, 2)
    yfa2 = _interp_table(zv2, _ISO6336_YF_YS_TABLE, 1)
    ysa2 = _interp_table(zv2, _ISO6336_YF_YS_TABLE, 2)
    eps_alpha_n = eps_alpha / (math.cos(beta_b) ** 2)
    y_eps = 0.25 + 0.75 / max(eps_alpha_n, 0.8)
    y_beta = max(0.75, 1.0 - min(eps_beta, 1.0) * (beta_deg / 120.0))

    k_f_prod = float(k_a) * float(k_v) * float(k_f_beta)
    sigma_f1 = (ft_n / (b * mn)) * yfa1 * ysa1 * y_eps * y_beta * k_f_prod
    sigma_f2 = (ft_n / (b * mn)) * yfa2 * ysa2 * y_eps * y_beta * k_f_prod

    # Safety factors (ISO 6336 Method B simplified baseline with Z_N = Y_N = 1.0 for endurance)
    sf_h1 = m1["sigma_hlim_mpa"] / max(sigma_h, 1e-6)
    sf_h2 = m2["sigma_hlim_mpa"] / max(sigma_h, 1e-6)
    sf_h = min(sf_h1, sf_h2)
    # ISO 6336-3 endurance limit sigma_FE = sigma_Flim * Y_ST (Y_ST = 2.0)
    sf_f1 = (m1["sigma_flim_mpa"] * 2.0) / max(sigma_f1, 1e-6)
    sf_f2 = (m2["sigma_flim_mpa"] * 2.0) / max(sigma_f2, 1e-6)
    sf_f = min(sf_f1, sf_f2)

    contact_ok = sf_h >= float(min_sf_h)
    bending_ok = sf_f >= float(min_sf_f)
    tips: list[str] = []
    if undercut_risk_z1:
        tips.append(f"小齿轮齿数 z1={z1_i} < 最小不根切齿数 {z_min_undercut:.1f}：建议采用正变位 x1 >= +0.25 或增加齿数至 >= 17。")
    if not contact_ok:
        tips.append(f"齿面接触安全系数 S_H={sf_h:.2f} < {min_sf_h:.2f}：建议增大中心距/齿宽，或升级至 20CrMnTi 渗碳淬火（σ_Hlim=1450 MPa）。")
    if not bending_ok:
        tips.append(f"齿根弯曲安全系数 S_F={sf_f:.2f} < {min_sf_f:.2f}：建议增大模数 mn 或齿宽 b。")
    if not tips:
        tips.append("齿面接触与齿根弯曲安全系数均满足 ISO 6336 校核基准。")

    return {
        "ok": True,
        "mode": "gear_iso6336",
        "standard": "ISO 6336-2/3 / GB/T 3480-1997 (Analytical Pre-Check)",
        "geometry": {
            "module_n_mm": mn,
            "module_t_mm": round(mt, 4),
            "z1": z1_i,
            "z2": z2_i,
            "ratio_u": round(u, 4),
            "helix_angle_deg": beta_deg,
            "pressure_angle_n_deg": alpha_n_deg,
            "pitch_d1_mm": round(d1, 3),
            "pitch_d2_mm": round(d2, 3),
            "center_distance_mm": round(a_mm, 3),
            "face_width_mm": b,
            "contact_ratio_alpha": round(eps_alpha, 3),
            "overlap_ratio_beta": round(eps_beta, 3),
            "total_contact_ratio": round(eps_gamma, 3),
            "undercut_risk_z1": undercut_risk_z1,
        },
        "loads": {
            "torque_pinion_nm": round(t1_nm, 3),
            "rpm_pinion": n1,
            "power_kw": round(p_kw, 3),
            "pitch_velocity_m_s": round(v_ms, 3),
            "tangential_force_ft_n": round(ft_n, 2),
            "radial_force_fr_n": round(fr_n, 2),
            "axial_force_fa_n": round(fa_n, 2),
        },
        "materials": {"pinion": {"id": m1_id, **m1}, "wheel": {"id": m2_id, **m2}},
        "stresses_mpa": {
            "contact_sigma_h": round(sigma_h, 2),
            "bending_sigma_f1_pinion": round(sigma_f1, 2),
            "bending_sigma_f2_wheel": round(sigma_f2, 2),
            "Z_E": round(ze, 2),
            "Z_H": round(zh, 3),
            "Z_eps": round(z_eps, 3),
            "Y_Fa1": round(yfa1, 3),
            "Y_Sa1": round(ysa1, 3),
        },
        "safety_factors": {
            "S_H_pinion": round(sf_h1, 3),
            "S_H_wheel": round(sf_h2, 3),
            "S_H_min": round(sf_h, 3),
            "S_F_pinion": round(sf_f1, 3),
            "S_F_wheel": round(sf_f2, 3),
            "S_F_min": round(sf_f, 3),
            "min_required_S_H": float(min_sf_h),
            "min_required_S_F": float(min_sf_f),
        },
        "checks": {"contact_ok": contact_ok, "bending_ok": bending_ok, "no_undercut_z1": not undercut_risk_z1},
        "overall_pass": bool(contact_ok and bending_ok),
        "recommendations": tips,
    }


# ===========================================================================
# 2. ISO 281 / GB/T 6391 Rolling Bearing Rating Life (L10 / L10h)
# ===========================================================================
# Authoritative SKF / GB/T 276 & 297 nominal ratings: (d_mm, D_mm, B_mm, C_kn, C0_kn, f0_or_e, type)
_BEARING_CATALOG: dict[str, dict[str, Any]] = {
    "6000": {"d": 10, "D": 26, "B": 8, "C_kn": 4.75, "C0_kn": 1.96, "f0": 12.0, "type": "deep_groove_ball"},
    "6001": {"d": 12, "D": 28, "B": 8, "C_kn": 5.40, "C0_kn": 2.36, "f0": 13.0, "type": "deep_groove_ball"},
    "6002": {"d": 15, "D": 32, "B": 9, "C_kn": 5.85, "C0_kn": 2.85, "f0": 14.0, "type": "deep_groove_ball"},
    "6003": {"d": 17, "D": 35, "B": 10, "C_kn": 6.37, "C0_kn": 3.25, "f0": 14.0, "type": "deep_groove_ball"},
    "6004": {"d": 20, "D": 42, "B": 12, "C_kn": 9.95, "C0_kn": 5.00, "f0": 14.0, "type": "deep_groove_ball"},
    "6005": {"d": 25, "D": 47, "B": 12, "C_kn": 11.90, "C0_kn": 6.55, "f0": 15.0, "type": "deep_groove_ball"},
    "6006": {"d": 30, "D": 55, "B": 13, "C_kn": 13.80, "C0_kn": 8.30, "f0": 15.0, "type": "deep_groove_ball"},
    "6008": {"d": 40, "D": 68, "B": 15, "C_kn": 17.80, "C0_kn": 11.00, "f0": 15.0, "type": "deep_groove_ball"},
    "6202": {"d": 15, "D": 35, "B": 11, "C_kn": 8.06, "C0_kn": 3.75, "f0": 13.0, "type": "deep_groove_ball"},
    "6203": {"d": 17, "D": 40, "B": 12, "C_kn": 9.95, "C0_kn": 4.75, "f0": 13.0, "type": "deep_groove_ball"},
    "6204": {"d": 20, "D": 47, "B": 14, "C_kn": 13.50, "C0_kn": 6.55, "f0": 13.0, "type": "deep_groove_ball"},
    "6205": {"d": 25, "D": 52, "B": 15, "C_kn": 14.80, "C0_kn": 7.80, "f0": 14.0, "type": "deep_groove_ball"},
    "6206": {"d": 30, "D": 62, "B": 16, "C_kn": 20.30, "C0_kn": 11.20, "f0": 14.0, "type": "deep_groove_ball"},
    "6208": {"d": 40, "D": 80, "B": 18, "C_kn": 32.50, "C0_kn": 19.00, "f0": 14.0, "type": "deep_groove_ball"},
    "6305": {"d": 25, "D": 62, "B": 17, "C_kn": 23.40, "C0_kn": 11.60, "f0": 13.0, "type": "deep_groove_ball"},
    "6306": {"d": 30, "D": 72, "B": 19, "C_kn": 29.60, "C0_kn": 16.00, "f0": 13.0, "type": "deep_groove_ball"},
    "6308": {"d": 40, "D": 90, "B": 23, "C_kn": 42.30, "C0_kn": 24.00, "f0": 13.0, "type": "deep_groove_ball"},
    "7204": {"d": 20, "D": 47, "B": 14, "C_kn": 14.30, "C0_kn": 8.00, "e": 1.14, "X": 0.35, "Y": 0.57, "type": "angular_contact_ball"},
    "7205": {"d": 25, "D": 52, "B": 15, "C_kn": 15.60, "C0_kn": 9.50, "e": 1.14, "X": 0.35, "Y": 0.57, "type": "angular_contact_ball"},
    "7206": {"d": 30, "D": 62, "B": 16, "C_kn": 22.50, "C0_kn": 14.30, "e": 1.14, "X": 0.35, "Y": 0.57, "type": "angular_contact_ball"},
    "30204": {"d": 20, "D": 47, "B": 15.25, "C_kn": 27.50, "C0_kn": 28.00, "e": 0.35, "X": 0.40, "Y": 1.70, "type": "tapered_roller"},
    "30205": {"d": 25, "D": 52, "B": 16.25, "C_kn": 31.40, "C0_kn": 34.00, "e": 0.37, "X": 0.40, "Y": 1.60, "type": "tapered_roller"},
    "30206": {"d": 30, "D": 62, "B": 17.25, "C_kn": 40.20, "C0_kn": 44.00, "e": 0.37, "X": 0.40, "Y": 1.60, "type": "tapered_roller"},
    "30208": {"d": 40, "D": 80, "B": 19.75, "C_kn": 61.60, "C0_kn": 68.00, "e": 0.37, "X": 0.40, "Y": 1.60, "type": "tapered_roller"},
}

# ISO 281 Table for Deep-Groove Ball Bearing (f0 * Fa / C0 -> e, Y)
_DGBB_E_Y_TABLE: tuple[tuple[float, float, float], ...] = (
    (0.172, 0.19, 2.30),
    (0.345, 0.22, 1.99),
    (0.689, 0.26, 1.71),
    (1.030, 0.28, 1.55),
    (1.380, 0.30, 1.45),
    (2.070, 0.34, 1.31),
    (3.450, 0.38, 1.15),
    (5.170, 0.42, 1.04),
    (6.890, 0.44, 1.00),
)

# ISO 281 reliability factor a1
_ISO281_A1: tuple[tuple[float, float], ...] = (
    (90.0, 1.00),
    (95.0, 0.64),
    (96.0, 0.55),
    (97.0, 0.47),
    (98.0, 0.37),
    (99.0, 0.25),
)


def calculate_bearing_iso281(
    *,
    bearing_code: str = "6002",
    radial_load_n: float = 0.0,
    axial_load_n: float = 0.0,
    rpm: float = 1500.0,
    target_hours: float = 20000.0,
    reliability_pct: float = 90.0,
    c_kn: float | None = None,
    c0_kn: float | None = None,
    bearing_type: str | None = None,
) -> dict[str, Any]:
    """Compute ISO 281 rolling bearing equivalent dynamic load P, static safety S0, L10 and L10h hours."""
    code = str(bearing_code or "custom").strip().upper()
    fr = abs(float(radial_load_n))
    fa = abs(float(axial_load_n))
    n_rpm = float(rpm)
    if fr <= 0 and fa <= 0:
        raise ValueError("径向载荷 radial_load_n 与轴向载荷 axial_load_n 不能同时为 0")
    if n_rpm <= 0:
        raise ValueError("转速 rpm 必须大于 0")

    if code in _BEARING_CATALOG:
        cat = dict(_BEARING_CATALOG[code])
        c_n = float(c_kn) * 1000.0 if c_kn is not None else cat["C_kn"] * 1000.0
        c0_n = float(c0_kn) * 1000.0 if c0_kn is not None else cat["C0_kn"] * 1000.0
        btype = str(bearing_type or cat["type"])
    else:
        if c_kn is None or c0_kn is None:
            raise ValueError(f"内置目录无轴承 {code!r}（支持 {sorted(_BEARING_CATALOG.keys())}），请显式传入 c_kn 与 c0_kn")
        cat = {"d": None, "D": None, "B": None, "f0": 14.0}
        c_n = float(c_kn) * 1000.0
        c0_n = float(c0_kn) * 1000.0
        btype = str(bearing_type or "deep_groove_ball")

    is_roller = "roller" in btype.lower()
    p_exp = (10.0 / 3.0) if is_roller else 3.0

    # Determine ISO 281 X, Y factors
    if "deep_groove" in btype.lower() or btype.lower() == "ball":
        f0 = float(cat.get("f0", 14.0))
        ratio_c0 = (f0 * fa) / max(c0_n, 1.0)
        e_val = _interp_table(ratio_c0, _DGBB_E_Y_TABLE, 1)
        y_tab = _interp_table(ratio_c0, _DGBB_E_Y_TABLE, 2)
        if fr <= 1e-6 or (fa / fr) > e_val:
            x_fac, y_fac = 0.56, y_tab
        else:
            x_fac, y_fac = 1.0, 0.0
        p0_n = max(fr, 0.6 * fr + 0.5 * fa)
    else:
        e_val = float(cat.get("e", 0.37 if is_roller else 1.14))
        if fr <= 1e-6 or (fa / fr) > e_val:
            x_fac = float(cat.get("X", 0.40 if is_roller else 0.35))
            y_fac = float(cat.get("Y", 1.60 if is_roller else 0.57))
        else:
            x_fac, y_fac = 1.0, 0.0
        p0_n = max(fr, 0.5 * fr + (0.9 * fa if is_roller else 0.26 * fa))

    p_eq_n = max(x_fac * fr + y_fac * fa, 1.0)
    s0 = c0_n / max(p0_n, 1.0)
    l10_mrev = (c_n / p_eq_n) ** p_exp
    l10h = (1e6 / (60.0 * n_rpm)) * l10_mrev

    rel = max(90.0, min(99.0, float(reliability_pct)))
    a1 = _interp_table(rel, _ISO281_A1, 1)
    l_rel_h = a1 * l10h

    life_ok = l_rel_h >= float(target_hours)
    static_ok = s0 >= 1.5
    return {
        "ok": True,
        "mode": "bearing_iso281",
        "standard": "ISO 281:2007 / GB/T 6391-2010",
        "bearing": {
            "code": code,
            "type": btype,
            "bore_d_mm": cat.get("d"),
            "od_D_mm": cat.get("D"),
            "width_B_mm": cat.get("B"),
            "C_kn": round(c_n / 1000.0, 3),
            "C0_kn": round(c0_n / 1000.0, 3),
            "life_exponent_p": round(p_exp, 4),
        },
        "loads": {
            "radial_fr_n": round(fr, 2),
            "axial_fa_n": round(fa, 2),
            "rpm": n_rpm,
            "threshold_e": round(e_val, 3),
            "X_factor": round(x_fac, 3),
            "Y_factor": round(y_fac, 3),
            "equivalent_dynamic_P_n": round(p_eq_n, 2),
            "equivalent_static_P0_n": round(p0_n, 2),
        },
        "life_and_safety": {
            "L10_million_revs": round(l10_mrev, 2),
            "L10h_hours": round(l10h, 1),
            "reliability_pct": rel,
            "reliability_factor_a1": round(a1, 3),
            "L_rel_hours": round(l_rel_h, 1),
            "target_hours": float(target_hours),
            "static_safety_S0": round(s0, 3),
        },
        "checks": {"life_ok": life_ok, "static_ok": static_ok},
        "overall_pass": bool(life_ok and static_ok),
    }


# ===========================================================================
# 3. High-Cycle Fatigue Life (Marin + Neuber + Modified Goodman / Gerber / Soderberg)
# ===========================================================================
_FATIGUE_MATERIALS: dict[str, dict[str, Any]] = {
    "Q235B": {"sut_mpa": 375.0, "sy_mpa": 235.0, "ferrous": True, "sqrt_a_mm05": 0.24},
    "45_QT": {"sut_mpa": 600.0, "sy_mpa": 355.0, "ferrous": True, "sqrt_a_mm05": 0.17},
    "40Cr_QT": {"sut_mpa": 980.0, "sy_mpa": 785.0, "ferrous": True, "sqrt_a_mm05": 0.11},
    "42CrMo_QT": {"sut_mpa": 1080.0, "sy_mpa": 930.0, "ferrous": True, "sqrt_a_mm05": 0.10},
    "304": {"sut_mpa": 520.0, "sy_mpa": 205.0, "ferrous": True, "sqrt_a_mm05": 0.19},
    "6061_T6": {"sut_mpa": 290.0, "sy_mpa": 240.0, "ferrous": False, "sqrt_a_mm05": 0.28},
    "7075_T6": {"sut_mpa": 570.0, "sy_mpa": 503.0, "ferrous": False, "sqrt_a_mm05": 0.20},
    "C360_Brass": {"sut_mpa": 385.0, "sy_mpa": 310.0, "ferrous": False, "sqrt_a_mm05": 0.25},
}

_SURFACE_KA: dict[str, tuple[float, float]] = {
    "ground": (1.58, -0.085),
    "machined": (4.51, -0.265),
    "cold_drawn": (4.51, -0.265),
    "hot_rolled": (57.7, -0.718),
    "forged": (272.0, -0.995),
}

_KE_TABLE: tuple[tuple[float, float], ...] = (
    (50.0, 1.000),
    (90.0, 0.897),
    (95.0, 0.868),
    (99.0, 0.814),
    (99.9, 0.753),
    (99.99, 0.702),
)


def calculate_fatigue_goodman(
    *,
    sigma_max_mpa: float | None = None,
    sigma_min_mpa: float | None = None,
    sigma_a_mpa: float | None = None,
    sigma_m_mpa: float | None = None,
    material: str = "40Cr_QT",
    sut_mpa: float | None = None,
    sy_mpa: float | None = None,
    surface_finish: str = "machined",
    diameter_mm: float = 20.0,
    load_type: str = "bending",
    temp_c: float = 25.0,
    reliability_pct: float = 95.0,
    kt: float = 1.0,
    notch_radius_mm: float | None = None,
    min_sf_fatigue: float = 1.5,
) -> dict[str, Any]:
    """Evaluate high-cycle fatigue via Marin endurance factors, Neuber Kf, Modified Goodman/Gerber/Soderberg & Basquin N."""
    if sigma_a_mpa is None or sigma_m_mpa is None:
        if sigma_max_mpa is None or sigma_min_mpa is None:
            raise ValueError("必须提供 (sigma_max_mpa, sigma_min_mpa) 或 (sigma_a_mpa, sigma_m_mpa)")
        smax, smin = float(sigma_max_mpa), float(sigma_min_mpa)
        sa = 0.5 * abs(smax - smin)
        sm = 0.5 * (smax + smin)
    else:
        sa = abs(float(sigma_a_mpa))
        sm = float(sigma_m_mpa)

    m_key = next((k for k in _FATIGUE_MATERIALS if k.lower() == str(material).strip().lower()), None)
    base = dict(_FATIGUE_MATERIALS[m_key]) if m_key else {"sut_mpa": 600.0, "sy_mpa": 355.0, "ferrous": True, "sqrt_a_mm05": 0.17}
    sut = float(sut_mpa) if sut_mpa is not None else base["sut_mpa"]
    sy = float(sy_mpa) if sy_mpa is not None else base["sy_mpa"]
    ferrous = bool(base["ferrous"])

    # Uncorrected endurance limit Se'
    se_prime = min(0.5 * sut, 700.0) if ferrous else (0.4 * sut)

    # Marin factors ka..ke
    sf_key = str(surface_finish or "machined").strip().lower()
    a_ka, b_ka = _SURFACE_KA.get(sf_key, _SURFACE_KA["machined"])
    ka = min(1.0, a_ka * (sut ** b_ka))

    lt = str(load_type or "bending").strip().lower()
    d = max(1.0, float(diameter_mm))
    if lt == "axial":
        kb = 1.0
        kc = 0.85
    else:
        if d <= 2.79:
            kb = 1.0
        elif d <= 51.0:
            kb = min(1.0, 1.24 * (d ** -0.107))
        else:
            kb = max(0.6, 1.51 * (d ** -0.157))
        kc = 0.59 if lt == "torsion" else 1.0

    t_c = float(temp_c)
    kd = 1.0 if t_c <= 250.0 else max(0.6, 1.0 - 0.0012 * (t_c - 250.0))
    ke = _interp_table(float(reliability_pct), _KE_TABLE, 1)
    se = se_prime * ka * kb * kc * kd * ke

    # Neuber notch factor Kf
    kt_v = max(1.0, float(kt))
    if kt_v > 1.0 and notch_radius_mm is not None and float(notch_radius_mm) > 0:
        q = 1.0 / (1.0 + base["sqrt_a_mm05"] / math.sqrt(float(notch_radius_mm)))
        kf = 1.0 + q * (kt_v - 1.0)
    else:
        q = 1.0
        kf = kt_v

    sa_eff = kf * sa
    sm_eff = kf * sm
    sm_pos = max(0.0, sm_eff)

    # Goodman, Soderberg, Gerber & Langer Yield safety factors
    denom_g = (sa_eff / max(se, 1e-6)) + (sm_pos / max(sut, 1e-6))
    n_goodman = (1.0 / denom_g) if denom_g > 1e-9 else 999.0

    denom_s = (sa_eff / max(se, 1e-6)) + (sm_pos / max(sy, 1e-6))
    n_soderberg = (1.0 / denom_s) if denom_s > 1e-9 else 999.0

    if sa_eff > 1e-9 and sm_pos > 1e-9:
        a_g = (sm_pos / sut) ** 2
        b_g = sa_eff / se
        n_gerber = 0.5 * ((sut / sm_pos) ** 2) * b_g * (-1.0 + math.sqrt(1.0 + 4.0 * a_g / (b_g ** 2)))
    elif sa_eff > 1e-9:
        n_gerber = se / sa_eff
    else:
        n_gerber = 999.0

    n_yield = sy / max(sa_eff + abs(sm_eff), 1e-6)

    # Finite-life Basquin estimate when n_goodman < 1.0 (using Goodman equivalent reversed stress sigma_rev)
    f_1e3 = 0.90 if sut <= 490.0 else max(0.77, 0.90 - 0.00018 * (sut - 490.0))
    a_basq = ((f_1e3 * sut) ** 2) / max(se, 1.0)
    b_basq = -(1.0 / 3.0) * math.log10((f_1e3 * sut) / max(se, 1.0))
    if sm_pos < sut * 0.98:
        sigma_rev = sa_eff / max(1.0 - sm_pos / sut, 0.02)
    else:
        sigma_rev = 1e9
    if n_goodman >= 1.0:
        est_cycles = None  # Infinite life (> 10^6 cycles for steel / > 5e8 for non-ferrous)
        life_regime = "infinite_life" if ferrous else "high_cycle_endurance_gt_5e8"
    else:
        est_cycles = float(max(1.0, (sigma_rev / a_basq) ** (1.0 / b_basq))) if b_basq < -1e-6 else 1.0
        life_regime = "finite_life"

    fat_ok = n_goodman >= float(min_sf_fatigue)
    yld_ok = n_yield >= 1.2
    return {
        "ok": True,
        "mode": "fatigue_goodman",
        "standard": "Shigley Marin Factors + Modified Goodman / Gerber / Soderberg / Basquin S-N",
        "material": {"id": m_key or material, "Sut_mpa": sut, "Sy_mpa": sy, "ferrous": ferrous},
        "stress_state_mpa": {
            "sigma_a_nominal": round(sa, 3),
            "sigma_m_nominal": round(sm, 3),
            "Kt": round(kt_v, 3),
            "neuber_q": round(q, 3),
            "Kf": round(kf, 3),
            "sigma_a_eff": round(sa_eff, 3),
            "sigma_m_eff": round(sm_eff, 3),
        },
        "marin_factors": {
            "Se_prime_mpa": round(se_prime, 2),
            "ka_surface": round(ka, 4),
            "kb_size": round(kb, 4),
            "kc_load": round(kc, 4),
            "kd_temp": round(kd, 4),
            "ke_reliability": round(ke, 4),
            "Se_corrected_mpa": round(se, 2),
        },
        "safety_factors": {
            "n_goodman": round(n_goodman, 3),
            "n_gerber": round(n_gerber, 3),
            "n_soderberg": round(n_soderberg, 3),
            "n_langer_yield": round(n_yield, 3),
            "min_required_fatigue_sf": float(min_sf_fatigue),
        },
        "life_prediction": {
            "regime": life_regime,
            "estimated_cycles_N": round(est_cycles, 0) if est_cycles is not None else "infinite (>=1e6)",
        },
        "checks": {"fatigue_ok": fat_ok, "yield_ok": yld_ok},
        "overall_pass": bool(fat_ok and yld_ok),
    }


# ===========================================================================
# 4. Helical Compression Spring Calculator (Rate, Wahl Stress, Buckling, Surge)
# ===========================================================================
# Shigley ASTM/GB wire power law Sut = A / d^m (MPa, d in mm), shear modulus G (MPa), density (kg/m3)
_SPRING_MATERIALS: dict[str, dict[str, Any]] = {
    "65Mn": {"name": "65Mn 弹簧钢丝 (GB/T 4357)", "A": 1855.0, "m": 0.187, "G_mpa": 79000.0, "density": 7850.0, "allow_frac": 0.45},
    "piano_wire": {"name": "ASTM A228 琴钢丝", "A": 2211.0, "m": 0.145, "G_mpa": 81000.0, "density": 7850.0, "allow_frac": 0.45},
    "oil_tempered": {"name": "ASTM A229 油淬火回火钢丝", "A": 1855.0, "m": 0.187, "G_mpa": 77200.0, "density": 7850.0, "allow_frac": 0.45},
    "304": {"name": "304 不锈钢弹簧丝", "A": 1690.0, "m": 0.146, "G_mpa": 69000.0, "density": 7930.0, "allow_frac": 0.35},
}


def calculate_helical_spring(
    *,
    wire_d_mm: float,
    mean_d_mm: float,
    active_coils: float,
    free_length_mm: float,
    working_force_n: float | None = None,
    deflection_mm: float | None = None,
    material: str = "65Mn",
    end_type: str = "squared_ground",
) -> dict[str, Any]:
    """Evaluate helical compression spring stiffness, Wahl shear stress, solid height, buckling & surge frequency."""
    d = float(wire_d_mm)
    D = float(mean_d_mm)
    na = float(active_coils)
    l0 = float(free_length_mm)
    if d <= 0 or D <= d or na <= 0 or l0 <= 0:
        raise ValueError("弹簧丝径 d、中径 D (>d)、有效圈数 Na 及自由高度 L0 必须为正值")

    m_key = next((k for k in _SPRING_MATERIALS if k.lower() == str(material).strip().lower()), "65Mn")
    mat = _SPRING_MATERIALS[m_key]
    G = float(mat["G_mpa"])
    rho = float(mat["density"])

    C = D / d
    if C < 3.0:
        raise ValueError(f"旋绕比 C=D/d={C:.2f} 过小（<3.0 不可冷卷）")
    kw = (4.0 * C - 1.0) / (4.0 * C - 4.0) + 0.615 / C
    k_n_mm = (G * (d ** 4)) / (8.0 * (D ** 3) * na)

    et = str(end_type or "squared_ground").strip().lower()
    nt = na + (2.0 if "squared" in et else 0.0)
    ls = d * (nt if "ground" in et else (nt + 1.0))
    if l0 <= ls:
        raise ValueError(f"自由高度 L0={l0} mm 必须大于并紧高度 Ls={ls:.2f} mm")

    if working_force_n is not None:
        fw = abs(float(working_force_n))
        yw = fw / k_n_mm
    elif deflection_mm is not None:
        yw = abs(float(deflection_mm))
        fw = k_n_mm * yw
    else:
        raise ValueError("必须提供 working_force_n 或 deflection_mm")

    f_solid = k_n_mm * (l0 - ls)
    l_work = l0 - yw
    clash_allowance_pct = ((l_work - ls) / max(yw, 1e-6)) * 100.0 if yw > 0 else 100.0

    tau_work = kw * (8.0 * fw * D) / (math.pi * (d ** 3))
    tau_solid = kw * (8.0 * f_solid * D) / (math.pi * (d ** 3))
    sut_wire = mat["A"] / (d ** mat["m"])
    tau_allow = mat["allow_frac"] * sut_wire

    sf_work = tau_allow / max(tau_work, 1e-6)
    sf_solid = (0.50 * sut_wire) / max(tau_solid, 1e-6)

    # Buckling check (flat parallel ends, alpha=0.5 -> critical L0/D ≈ 5.26 for steel)
    l0_over_d = l0 / D
    buckling_stable = l0_over_d <= 5.26

    # Fundamental surge natural frequency (Hz), G in Pa = G*1e6, dims in m
    f_surge_hz = ((d * 1e-3) / (2.0 * math.pi * na * ((D * 1e-3) ** 2))) * math.sqrt((G * 1e6) / (2.0 * rho))

    stress_ok = sf_work >= 1.2 and l_work > ls
    return {
        "ok": True,
        "mode": "helical_spring",
        "standard": "GB/T 23935-2009 / Shigley Helical Compression Spring",
        "material": {"id": m_key, "name": mat["name"], "G_mpa": G, "Sut_wire_mpa": round(sut_wire, 1), "tau_allow_mpa": round(tau_allow, 1)},
        "geometry": {
            "wire_d_mm": d,
            "mean_d_mm": D,
            "outer_d_mm": round(D + d, 3),
            "inner_d_mm": round(D - d, 3),
            "spring_index_C": round(C, 3),
            "active_coils_Na": na,
            "total_coils_Nt": nt,
            "free_length_L0_mm": l0,
            "solid_height_Ls_mm": round(ls, 2),
            "working_length_Lw_mm": round(l_work, 2),
            "pitch_mm": round((l0 - (2.0 * d if "squared" in et else d)) / na, 3),
        },
        "performance": {
            "spring_rate_n_mm": round(k_n_mm, 4),
            "wahl_factor_Kw": round(kw, 4),
            "working_force_n": round(fw, 2),
            "working_deflection_mm": round(yw, 3),
            "solid_force_n": round(f_solid, 2),
            "clash_allowance_pct": round(clash_allowance_pct, 1),
            "tau_working_mpa": round(tau_work, 2),
            "tau_solid_mpa": round(tau_solid, 2),
            "sf_working_shear": round(sf_work, 3),
            "sf_solid_shear": round(sf_solid, 3),
            "slenderness_L0_over_D": round(l0_over_d, 2),
            "buckling_stable_unassisted": buckling_stable,
            "surge_natural_freq_hz": round(f_surge_hz, 1),
        },
        "checks": {
            "spring_index_ok": 4.0 <= C <= 12.0,
            "stress_ok": stress_ok,
            "no_coil_bind": l_work > ls,
            "buckling_ok": buckling_stable,
        },
        "overall_pass": bool(stress_ok and buckling_stable),
    }
