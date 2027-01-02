# -*- coding: utf-8 -*-
"""Extended Textbook Standard & Transmission Parts Generators (v1.4.0, Zero COM).

Adds 5 high-frequency mechanical design textbook families to `cots_standard_parts.py`:
  8. `spur_gear`       — GB/T 1357 / ISO 53 Analytical Involute Spur Gear (m, z, alpha=20 deg, optional bore & keyway)
  9. `double_end_stud` — GB/T 898-1988 / DIN 939 Double-Ended Stud (bm=1.25d, M6–M24)
 10. `dowel_pin`       — GB/T 119.1-2000 / ISO 2338 Cylindrical Locating Pin (Ø3–Ø20, m6/h8)
 11. `bore_circlip`    — GB/T 893.1-2017 / DIN 472 Internal Retaining Ring for Bores (Ø12–Ø80)
 12. `o_ring`          — GB/T 3452.1-2005 / ISO 3601 Elastomeric O-Ring Seal + Static/Dynamic Gland Groove Specs
"""

from __future__ import annotations

import math
import re
from typing import Any

_STEEL_DENSITY_KG_MM3 = 7.85e-6
_NBR_DENSITY_KG_MM3 = 1.25e-6  # NBR 70 Shore A nitrile rubber ~1250 kg/m^3

# 9. GB/T 898-1988 / DIN 939 Double-Ended Stud (bm=1.25d for steel/cast iron)
GB898_DOUBLE_END_STUD: dict[str, dict[str, float]] = {
    "M6":  {"d": 6.0,  "pitch": 1.00, "bm": 7.5,  "b_nut": 18.0, "default_l": 35.0, "c": 0.5},
    "M8":  {"d": 8.0,  "pitch": 1.25, "bm": 10.0, "b_nut": 22.0, "default_l": 45.0, "c": 0.5},
    "M10": {"d": 10.0, "pitch": 1.50, "bm": 12.5, "b_nut": 26.0, "default_l": 55.0, "c": 0.6},
    "M12": {"d": 12.0, "pitch": 1.75, "bm": 15.0, "b_nut": 30.0, "default_l": 65.0, "c": 0.8},
    "M14": {"d": 14.0, "pitch": 2.00, "bm": 17.5, "b_nut": 34.0, "default_l": 70.0, "c": 0.8},
    "M16": {"d": 16.0, "pitch": 2.00, "bm": 20.0, "b_nut": 38.0, "default_l": 75.0, "c": 1.0},
    "M20": {"d": 20.0, "pitch": 2.50, "bm": 25.0, "b_nut": 46.0, "default_l": 95.0, "c": 1.2},
    "M24": {"d": 24.0, "pitch": 3.00, "bm": 30.0, "b_nut": 54.0, "default_l": 110.0, "c": 1.5},
}

# 10. GB/T 119.1-2000 / ISO 2338 Cylindrical Dowel Pin (d, c_end_chamfer, default_l)
GB119_DOWEL_PIN: dict[str, dict[str, float]] = {
    "3":  {"d": 3.0,  "c": 0.5, "default_l": 16.0},
    "4":  {"d": 4.0,  "c": 0.6, "default_l": 20.0},
    "5":  {"d": 5.0,  "c": 0.8, "default_l": 24.0},
    "6":  {"d": 6.0,  "c": 1.0, "default_l": 28.0},
    "8":  {"d": 8.0,  "c": 1.2, "default_l": 32.0},
    "10": {"d": 10.0, "c": 1.5, "default_l": 40.0},
    "12": {"d": 12.0, "c": 1.8, "default_l": 50.0},
    "16": {"d": 16.0, "c": 2.0, "default_l": 60.0},
    "20": {"d": 20.0, "c": 2.5, "default_l": 80.0},
}

# 11. GB/T 893.1-2017 / DIN 472 Internal Bore Circlip (D_bore, s_thick, d2_groove, m_groove_w, inner_d, d3_free)
GB893_BORE_CIRCLIP: dict[str, dict[str, float]] = {
    "12": {"D": 12.0, "s": 1.0,  "d2": 12.5, "m": 1.10, "inner_d": 8.5,  "d3": 13.0},
    "16": {"D": 16.0, "s": 1.0,  "d2": 16.8, "m": 1.10, "inner_d": 12.0, "d3": 17.3},
    "20": {"D": 20.0, "s": 1.0,  "d2": 21.0, "m": 1.10, "inner_d": 15.6, "d3": 21.5},
    "25": {"D": 25.0, "s": 1.2,  "d2": 26.2, "m": 1.30, "inner_d": 19.6, "d3": 26.9},
    "30": {"D": 30.0, "s": 1.2,  "d2": 31.4, "m": 1.30, "inner_d": 24.0, "d3": 32.1},
    "32": {"D": 32.0, "s": 1.2,  "d2": 33.7, "m": 1.30, "inner_d": 25.6, "d3": 34.4},
    "35": {"D": 35.0, "s": 1.5,  "d2": 37.0, "m": 1.60, "inner_d": 28.0, "d3": 37.8},
    "40": {"D": 40.0, "s": 1.75, "d2": 42.5, "m": 1.85, "inner_d": 32.0, "d3": 43.5},
    "47": {"D": 47.0, "s": 1.75, "d2": 49.5, "m": 1.85, "inner_d": 38.0, "d3": 50.5},
    "52": {"D": 52.0, "s": 2.0,  "d2": 55.0, "m": 2.15, "inner_d": 42.5, "d3": 56.2},
    "62": {"D": 62.0, "s": 2.0,  "d2": 65.0, "m": 2.15, "inner_d": 51.5, "d3": 66.2},
    "72": {"D": 72.0, "s": 2.5,  "d2": 75.0, "m": 2.65, "inner_d": 60.0, "d3": 76.5},
    "80": {"D": 80.0, "s": 2.5,  "d2": 83.5, "m": 2.65, "inner_d": 67.0, "d3": 85.5},
}

# 12. GB/T 3452.1-2005 / ISO 3601 Standard O-Ring Cross-Sections (cs_mm -> static/dynamic gland specs)
GB3452_ORING_CS_SPECS: dict[float, dict[str, float]] = {
    1.80: {"static_depth": 1.35, "dynamic_depth": 1.48, "groove_width": 2.40, "groove_r": 0.4},
    2.65: {"static_depth": 2.00, "dynamic_depth": 2.20, "groove_width": 3.60, "groove_r": 0.6},
    3.55: {"static_depth": 2.70, "dynamic_depth": 2.95, "groove_width": 4.80, "groove_r": 0.8},
    5.30: {"static_depth": 4.10, "dynamic_depth": 4.50, "groove_width": 7.10, "groove_r": 1.0},
    7.00: {"static_depth": 5.50, "dynamic_depth": 6.00, "groove_width": 9.50, "groove_r": 1.2},
}

EXTENDED_COTS_FAMILIES: dict[str, dict[str, Any]] = {
    "spur_gear": {
        "id": "spur_gear",
        "label": "渐开线圆柱直齿轮",
        "standard": "GB/T 1357 / ISO 53",
        "default_spec": "m2z20",
        "default_length_mm": 20.0,
        "specs": ["m1z20", "m1.5z24", "m2z20", "m2.5z24", "m3z20", "m4z18"],
        "has_length": True,
    },
    "double_end_stud": {
        "id": "double_end_stud",
        "label": "双头螺柱 (bm=1.25d)",
        "standard": "GB/T 898-1988 / DIN 939",
        "default_spec": "M12",
        "default_length_mm": 65.0,
        "specs": list(GB898_DOUBLE_END_STUD.keys()),
        "has_length": True,
    },
    "dowel_pin": {
        "id": "dowel_pin",
        "label": "圆柱定位销 (m6/h8)",
        "standard": "GB/T 119.1-2000 / ISO 2338",
        "default_spec": "8",
        "default_length_mm": 32.0,
        "specs": list(GB119_DOWEL_PIN.keys()),
        "has_length": True,
    },
    "bore_circlip": {
        "id": "bore_circlip",
        "label": "孔用弹性挡圈",
        "standard": "GB/T 893.1-2017 / DIN 472",
        "default_spec": "47",
        "specs": list(GB893_BORE_CIRCLIP.keys()),
        "has_length": False,
    },
    "o_ring": {
        "id": "o_ring",
        "label": "O形橡胶密封圈",
        "standard": "GB/T 3452.1-2005 / ISO 3601",
        "default_spec": "25x2.65",
        "specs": ["15x1.8", "25x2.65", "40x3.55", "60x3.55", "80x5.3"],
        "has_length": False,
    },
    "helical_gear": {
        "id": "helical_gear",
        "label": "渐开线斜齿圆柱齿轮 (3D螺旋齿)",
        "standard": "GB/T 1357 / ISO 53",
        "default_spec": "m2z20b15",
        "default_length_mm": 22.0,
        "specs": ["m1.5z24b15", "m2z20b15", "m2z24b20L", "m2.5z20b15", "m3z18b15"],
        "has_length": True,
    },
    "bevel_gear": {
        "id": "bevel_gear",
        "label": "直齿圆锥齿轮 (90° 伞齿轮)",
        "standard": "GB/T 12368 / ISO 677",
        "default_spec": "m2z20:20",
        "default_length_mm": 12.0,
        "specs": ["m1.5z20:20", "m2z20:20", "m2z16:32", "m2.5z20:20", "m3z18:36"],
        "has_length": True,
    },
    "timing_pulley": {
        "id": "timing_pulley",
        "label": "工业同步带轮 (GT2 / 3M / HTD5M / 8M)",
        "standard": "ISO 13050 / GB/T 11616",
        "default_spec": "5M-20T",
        "default_length_mm": 16.5,
        "specs": ["GT2-20T", "GT2-36T", "3M-24T", "5M-20T", "5M-30T", "8M-22T"],
        "has_length": True,
    },
    "shaft_coupling": {
        "id": "shaft_coupling",
        "label": "梅花弹性 / 刚性凸缘联轴器",
        "standard": "GB/T 5272 / GB/T 5843",
        "default_spec": "D40-10x12",
        "default_length_mm": 55.0,
        "specs": ["D30-8x10", "D40-10x12", "D55-14x16", "FLANGE-D80-20", "FLANGE-D100-25"],
        "has_length": True,
    },
}


def _involute_gear_polygon_custom(
    m_t: float,
    teeth: int,
    pressure_angle_t_deg: float,
    addendum_mm: float,
    dedendum_mm: float,
    *,
    flank_samples: int = 3,
    rot_rad: float = 0.0,
    scale: float = 1.0,
) -> tuple[list[list[float]], dict[str, float]]:
    """General planar involute gear tooth polygon with optional rotation & uniform scale (for helical/bevel lofts)."""
    mt = float(m_t)
    z = int(teeth)
    alpha = math.radians(float(pressure_angle_t_deg))
    r_pitch = 0.5 * mt * z
    r_base = r_pitch * math.cos(alpha)
    r_tip = r_pitch + float(addendum_mm)
    r_root = max(r_pitch - float(dedendum_mm), 0.45 * mt)

    inv_alpha = math.tan(alpha) - alpha
    half_tooth_pitch = math.pi / (2.0 * z)
    half_tooth_base = half_tooth_pitch + inv_alpha

    r_start = max(r_root, r_base)
    radii = [r_start + (r_tip - r_start) * (k / max(1, flank_samples - 1)) for k in range(flank_samples)]

    def _inv_angle(rr: float) -> float:
        if rr <= r_base + 1e-9:
            return 0.0
        phi = math.acos(min(1.0, max(-1.0, r_base / rr)))
        return math.tan(phi) - phi

    half_tip_ang = max(0.002, half_tooth_base - _inv_angle(r_tip))
    half_root_ang = min(math.pi / z - 0.003, half_tooth_base + 0.04 / z)
    include_root_fillet = r_root < r_base - 1e-4

    pts: list[list[float]] = []
    pitch_step = 2.0 * math.pi / z
    for k in range(z):
        theta_c = k * pitch_step + rot_rad
        th_valley = theta_c - 0.5 * pitch_step
        pts.append([round(scale * r_root * math.cos(th_valley), 5), round(scale * r_root * math.sin(th_valley), 5)])
        if include_root_fillet:
            th_r0 = theta_c - half_root_ang
            pts.append([round(scale * r_root * math.cos(th_r0), 5), round(scale * r_root * math.sin(th_r0), 5)])
        for rr in radii:
            ang_off = max(half_tip_ang, half_tooth_base - _inv_angle(rr))
            th = theta_c - ang_off
            pts.append([round(scale * rr * math.cos(th), 5), round(scale * rr * math.sin(th), 5)])
        pts.append([round(scale * r_tip * math.cos(theta_c), 5), round(scale * r_tip * math.sin(theta_c), 5)])
        for rr in reversed(radii):
            ang_off = max(half_tip_ang, half_tooth_base - _inv_angle(rr))
            th = theta_c + ang_off
            pts.append([round(scale * rr * math.cos(th), 5), round(scale * rr * math.sin(th), 5)])
        if include_root_fillet:
            th_r1 = theta_c + half_root_ang
            pts.append([round(scale * r_root * math.cos(th_r1), 5), round(scale * r_root * math.sin(th_r1), 5)])

    dims = {
        "m_t_mm": round(mt, 5),
        "teeth": z,
        "alpha_t_deg": round(float(pressure_angle_t_deg), 4),
        "d_pitch_mm": round(2.0 * r_pitch, 4),
        "da_tip_mm": round(2.0 * r_tip, 4),
        "df_root_mm": round(2.0 * r_root, 4),
        "db_base_mm": round(2.0 * r_base, 4),
    }
    return pts, dims


_TIMING_BELT_TABLE: dict[str, dict[str, float]] = {
    "GT2": {"pitch": 2.0, "u": 0.254, "tooth_depth": 0.75, "tooth_w_frac": 0.52, "default_bw": 7.5, "flange_h": 1.6, "flange_t": 1.2},
    "3M":  {"pitch": 3.0, "u": 0.381, "tooth_depth": 1.14, "tooth_w_frac": 0.54, "default_bw": 10.5, "flange_h": 2.0, "flange_t": 1.5},
    "5M":  {"pitch": 5.0, "u": 0.5715, "tooth_depth": 2.06, "tooth_w_frac": 0.55, "default_bw": 16.5, "flange_h": 2.8, "flange_t": 2.0},
    "8M":  {"pitch": 8.0, "u": 0.686, "tooth_depth": 3.38, "tooth_w_frac": 0.55, "default_bw": 22.0, "flange_h": 3.5, "flange_t": 2.5},
}


def _timing_pulley_polygon(pitch_mm: float, teeth: int, u_mm: float, tooth_depth_mm: float, tooth_w_frac: float) -> tuple[list[list[float]], dict[str, float]]:
    """Build a crisp curvilinear HTD/GT2 timing pulley rim polygon."""
    dp = pitch_mm * teeth / math.pi
    ro = 0.5 * dp - u_mm
    rr = max(ro - tooth_depth_mm, 0.35 * ro)
    rm = 0.5 * (ro + rr)
    step = 2.0 * math.pi / teeth
    gw = step * float(tooth_w_frac) * 0.5  # half angular width of belt-tooth groove
    pts: list[list[float]] = []
    for k in range(teeth):
        tc = k * step
        for ang, rad in (
            (tc - 0.5 * step, ro),
            (tc - gw, ro),
            (tc - 0.62 * gw, rm),
            (tc, rr),
            (tc + 0.62 * gw, rm),
            (tc + gw, ro),
        ):
            pts.append([round(rad * math.cos(ang), 5), round(rad * math.sin(ang), 5)])
    return pts, {
        "pitch_mm": pitch_mm,
        "teeth": teeth,
        "d_pitch_mm": round(dp, 4),
        "d_outer_mm": round(2.0 * ro, 4),
        "d_root_mm": round(2.0 * rr, 4),
    }


def _parse_helical_spec(spec: str, module_mm: float | None, teeth: int | None, helix_angle_deg: float | None, hand: str | None) -> tuple[float, int, float, str]:
    s = str(spec or "").strip()
    sl = s.lower().replace("×", "x").replace(" ", "")
    m_val, z_val = _parse_gear_spec(re.sub(r"b\d+(?:\.\d+)?[lr]?", "", sl), module_mm, teeth)
    beta = helix_angle_deg
    if beta is None:
        bm = re.search(r"b(\d+(?:\.\d+)?)", sl)
        beta = float(bm.group(1)) if bm else 15.0
    if not (5.0 <= float(beta) <= 35.0):
        raise ValueError(f"斜齿轮螺旋角 helix_angle_deg={beta} 超出支持范围 [5, 35]°")
    h_str = str(hand or "").strip().lower()
    if not h_str:
        h_str = "left" if sl.endswith("l") or "left" in sl else "right"
    h_norm = "left" if h_str in ("l", "left", "左", "左旋") else "right"
    return m_val, z_val, float(beta), h_norm


def _parse_bevel_spec(spec: str, module_mm: float | None, teeth: int | None, mate_teeth: int | None) -> tuple[float, int, int]:
    s = str(spec or "").strip().lower().replace("×", "x").replace(" ", "")
    z_mate = mate_teeth
    if ":" in s or "/" in s:
        left, right = re.split(r"[:/]", s, maxsplit=1)
        if z_mate is None and right.isdigit():
            z_mate = int(right)
        s = left
    m_val, z_val = _parse_gear_spec(s, module_mm, teeth)
    z2 = int(z_mate) if z_mate is not None else z_val
    if not (10 <= z2 <= 120):
        raise ValueError(f"配对锥齿轮齿数 mate_teeth={z2} 超出范围 [10, 120]")
    return m_val, z_val, z2


def _parse_timing_pulley_spec(spec: str, teeth: int | None) -> tuple[str, int]:
    s = str(spec or "").strip().upper().replace(" ", "").replace("_", "-")
    belt = "5M"
    for key in ("GT2", "HTD8M", "HTD5M", "HTD3M", "8M", "5M", "3M"):
        if key in s:
            belt = key.replace("HTD", "")
            break
    z_val = teeth
    if z_val is None:
        tm = re.search(r"[-xX](\d+)T?$", s) or re.search(r"(\d+)T", s)
        z_val = int(tm.group(1)) if tm else 20
    if not (12 <= int(z_val) <= 90):
        raise ValueError(f"同步带轮齿数 teeth={z_val} 超出支持范围 [12, 90]")
    return belt, int(z_val)


def _parse_coupling_spec(spec: str, bore_d_mm: float | None, shaft_d_mm: float | None, coupling_type: str | None) -> tuple[str, float, float, float]:
    s = str(spec or "").strip().upper().replace("×", "X").replace(" ", "")
    ctype = str(coupling_type or "").strip().lower()
    if not ctype:
        ctype = "flange" if ("FLANGE" in s or "GY" in s or "凸缘" in s) else "jaw"
    dm = re.search(r"D(\d+(?:\.\d+)?)", s)
    od = float(dm.group(1)) if dm else (80.0 if ctype == "flange" else 40.0)
    bm = re.search(r"(\d+(?:\.\d+)?)X(\d+(?:\.\d+)?)", s)
    if bm:
        d1, d2 = float(bm.group(1)), float(bm.group(2))
    else:
        tail = re.search(r"-(\d+(?:\.\d+)?)$", s)
        d_def = float(bore_d_mm or shaft_d_mm or (float(tail.group(1)) if tail else (20.0 if ctype == "flange" else 12.0)))
        d1 = d2 = d_def
    if bore_d_mm is not None:
        d1 = float(bore_d_mm)
    if not (20.0 <= od <= 260.0):
        raise ValueError(f"联轴器外径 D={od:g} mm 超出支持范围 [20, 260]")
    if not (4.0 <= d1 <= od * 0.55) or not (4.0 <= d2 <= od * 0.55):
        raise ValueError(f"联轴器轴孔 d1={d1:g}/d2={d2:g} mm 须在 [4, {od * 0.55:.1f}] mm 内")
    return ctype, od, d1, d2


def _involute_spur_gear_polygon(
    module_mm: float,
    teeth: int,
    pressure_angle_deg: float = 20.0,
    flank_samples: int = 5,
) -> tuple[list[list[float]], dict[str, float]]:
    """Build an exact, strictly non-self-intersecting 2D involute spur gear tooth polygon."""
    m = float(module_mm)
    z = int(teeth)
    alpha = math.radians(float(pressure_angle_deg))
    r_pitch = 0.5 * m * z
    r_base = r_pitch * math.cos(alpha)
    r_tip = r_pitch + m
    r_root = max(r_pitch - 1.25 * m, 0.5 * m)

    # Half tooth thickness angle on pitch circle + involute angle inv(alpha)
    inv_alpha = math.tan(alpha) - alpha
    half_tooth_pitch = math.pi / (2.0 * z)
    half_tooth_base = half_tooth_pitch + inv_alpha

    r_start = max(r_root, r_base)
    radii = [r_start + (r_tip - r_start) * (k / max(1, flank_samples - 1)) for k in range(flank_samples)]

    def _inv_angle(rr: float) -> float:
        if rr <= r_base + 1e-9:
            return 0.0
        phi = math.acos(min(1.0, max(-1.0, r_base / rr)))
        return math.tan(phi) - phi

    # Clamp angular half-width so tip never self-intersects on small tooth counts
    half_tip_ang = max(0.002, half_tooth_base - _inv_angle(r_tip))
    half_root_ang = min(math.pi / z - 0.003, half_tooth_base + 0.04 / z)

    pts: list[list[float]] = []
    pitch_step = 2.0 * math.pi / z
    for k in range(z):
        theta_c = k * pitch_step
        # 1) Root valley midpoint before this tooth
        th_valley = theta_c - 0.5 * pitch_step
        pts.append([round(r_root * math.cos(th_valley), 5), round(r_root * math.sin(th_valley), 5)])
        # 2) Root fillet entry on right (-angle) flank
        if r_root < r_base - 1e-4:
            th_r0 = theta_c - half_root_ang
            pts.append([round(r_root * math.cos(th_r0), 5), round(r_root * math.sin(th_r0), 5)])
        # 3) Rising involute flank (from base/root to tip)
        for rr in radii:
            ang_off = max(half_tip_ang, half_tooth_base - _inv_angle(rr))
            th = theta_c - ang_off
            pts.append([round(rr * math.cos(th), 5), round(rr * math.sin(th), 5)])
        # 4) Tip crest midpoint
        pts.append([round(r_tip * math.cos(theta_c), 5), round(r_tip * math.sin(theta_c), 5)])
        # 5) Falling involute flank (from tip to base/root)
        for rr in reversed(radii):
            ang_off = max(half_tip_ang, half_tooth_base - _inv_angle(rr))
            th = theta_c + ang_off
            pts.append([round(rr * math.cos(th), 5), round(rr * math.sin(th), 5)])
        # 6) Root fillet exit on left (+angle) flank
        if r_root < r_base - 1e-4:
            th_r1 = theta_c + half_root_ang
            pts.append([round(r_root * math.cos(th_r1), 5), round(r_root * math.sin(th_r1), 5)])

    dims = {
        "module_mm": m,
        "teeth": z,
        "pressure_angle_deg": float(pressure_angle_deg),
        "d_pitch_mm": round(2.0 * r_pitch, 4),
        "da_tip_mm": round(2.0 * r_tip, 4),
        "df_root_mm": round(2.0 * r_root, 4),
        "db_base_mm": round(2.0 * r_base, 4),
        "addendum_mm": round(m, 4),
        "dedendum_mm": round(1.25 * m, 4),
        "tooth_height_mm": round(2.25 * m, 4),
    }
    return pts, dims


def _parse_gear_spec(spec: str, module_mm: float | None, teeth: int | None) -> tuple[float, int]:
    s = str(spec or "").strip().lower().replace("×", "x").replace(" ", "")
    m_val = module_mm
    z_val = teeth
    if m_val is None or z_val is None:
        m_match = re.search(r"m(\d+(?:\.\d+)?)", s)
        z_match = re.search(r"z(\d+)", s)
        if m_match and z_match:
            if m_val is None:
                m_val = float(m_match.group(1))
            if z_val is None:
                z_val = int(z_match.group(1))
        else:
            x_match = re.match(r"^(\d+(?:\.\d+)?)[x*-](\d+)$", s)
            if x_match:
                if m_val is None:
                    m_val = float(x_match.group(1))
                if z_val is None:
                    z_val = int(x_match.group(2))
    if m_val is None or z_val is None:
        raise ValueError(f"直齿轮规格格式应为 'm2z20' / '2x20' 或显式传入 module_mm 与 teeth，收到 {spec!r}")
    if not (0.5 <= float(m_val) <= 20.0):
        raise ValueError(f"齿轮模数 module_mm={m_val} 超出支持范围 [0.5, 20.0]")
    if not (8 <= int(z_val) <= 120):
        raise ValueError(f"齿轮齿数 teeth={z_val} 超出支持范围 [8, 120]")
    return float(m_val), int(z_val)


def _parse_oring_spec(spec: str) -> tuple[float, float]:
    s = str(spec or "").strip().lower().replace("×", "x").replace("id", "").replace("cs", "").replace(" ", "")
    m = re.match(r"^(\d+(?:\.\d+)?)[x*-](\d+(?:\.\d+)?)$", s)
    if not m:
        raise ValueError(f"O形圈规格格式应为 '内径x线径'（如 '25x2.65' 或 '40x3.55'），收到 {spec!r}")
    id_mm = float(m.group(1))
    cs_mm = float(m.group(2))
    if not (2.0 <= id_mm <= 600.0) or not (0.8 <= cs_mm <= 15.0):
        raise ValueError(f"O形圈尺寸超出合理范围：ID={id_mm} mm, CS={cs_mm} mm")
    return id_mm, cs_mm


def generate_extended_cots_part(
    fam: str,
    spec: str,
    *,
    length_mm: float | None = None,
    grade: str | None = None,
    shaft_d_mm: float | None = None,
    module_mm: float | None = None,
    teeth: int | None = None,
    face_width_mm: float | None = None,
    bore_d_mm: float | None = None,
    pressure_angle_deg: float = 20.0,
    keyway: bool = False,
    helix_angle_deg: float | None = None,
    hand: str | None = None,
    mate_teeth: int | None = None,
    coupling_type: str | None = None,
    lookup_key_fn=None,
) -> dict[str, Any]:
    """Build metadata & Schema v2 instruction for the 9 extended textbook & drivetrain COTS families."""

    # 8. Involute Spur Gear (GB/T 1357 / ISO 53)
    if fam == "spur_gear":
        m, z = _parse_gear_spec(spec, module_mm, teeth)
        fw = float(face_width_mm if face_width_mm is not None else (length_mm if length_mm is not None else max(8.0, round(10.0 * m, 1))))
        if not (2.0 <= fw <= 200.0):
            raise ValueError(f"齿宽 face_width_mm={fw:g} 超出合理范围 [2, 200] mm")
        poly_pts, gdims = _involute_spur_gear_polygon(m, z, pressure_angle_deg=pressure_angle_deg)
        df = gdims["df_root_mm"]
        bore = float(bore_d_mm if bore_d_mm is not None else (shaft_d_mm if shaft_d_mm is not None else round(max(6.0, min(df * 0.42, 40.0)), 1)))
        if bore < 0.0 or bore >= df - 2.0 * m:
            raise ValueError(f"齿轮中心孔径 bore_d_mm={bore:g} 过大，须小于齿根圆 {df:g} - 2m")
        features: list[dict[str, Any]] = [
            {
                "id": "GEAR_BODY",
                "op": "extrude",
                "plane": "front",
                "start_offset": 0.0,
                "depth": fw,
                "profile": {"type": "polygon", "points": poly_pts},
            }
        ]
        kw_meta: dict[str, float] = {}
        if bore > 0.0:
            features.append({
                "id": "CENTER_BORE",
                "op": "cut",
                "plane": "front",
                "from_plane": True,
                "start_offset": fw + 1.0,
                "depth": fw + 2.0,
                "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(bore * 0.5, 4)},
            })
            if keyway and lookup_key_fn is not None and 6.0 <= bore <= 130.0:
                krow = lookup_key_fn(bore)
                kb, kt2 = float(krow["b"]), float(krow["t2"])
                if bore * 0.5 + kt2 < df * 0.5 - 1.5:
                    features.append({
                        "id": "HUB_KEYWAY",
                        "op": "cut",
                        "plane": "front",
                        "from_plane": True,
                        "start_offset": fw + 1.0,
                        "depth": fw + 2.0,
                        "profile": {
                            "type": "rect",
                            "x": round(-kb * 0.5, 4),
                            "y": round(bore * 0.5 - 1.0, 4),
                            "w": kb,
                            "h": round(kt2 + 1.0, 4),
                        },
                    })
                    kw_meta = {"keyway_b_mm": kb, "keyway_t2_mm": kt2}
        r_p = gdims["d_pitch_mm"] * 0.5
        vol = math.pi * (r_p ** 2 - (bore * 0.5) ** 2) * fw
        mass_kg = round(max(vol, 1.0) * _STEEL_DENSITY_KG_MM3, 5)
        sku = f"GB/T 1357-m{m:g}-z{z}-b{fw:g}"
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": f"GB1357_SpurGear_m{str(m).replace('.', 'p')}_z{z}",
            "manufacturing": {
                "material": "40Cr",
                "drawing_no": sku,
                "heat_treatment": "调质 HB240~280 + 齿面高频淬火 HRC48~55",
                "surface_finish": "齿面精滚/磨齿 IT7",
                "general_tolerance": "GB/T 10095.1-2022 7级",
                "surface_roughness": "齿面 Ra1.6",
                "process": "标准渐开线直齿轮",
            },
            "features": features,
        }
        return {
            "family": fam,
            "family_label": EXTENDED_COTS_FAMILIES[fam]["label"],
            "standard": "GB/T 1357 / ISO 53",
            "spec": f"m{m:g}z{z}",
            "sku": sku,
            "designation": f"渐开线直齿轮 m={m:g} z={z} α={pressure_angle_deg:g}° b={fw:g} (分度圆 Ø{gdims['d_pitch_mm']:g})",
            "name": f"渐开线直齿轮 m{m:g} z{z}",
            "is_purchased": False,
            "category": "标准传动件",
            "material": "40Cr / 45钢",
            "grade": "GB/T 10095 7级",
            "heat_treatment": "调质 + 齿面高频淬火",
            "surface_finish": "精滚/磨齿",
            "process": "齿轮加工",
            "unit_mass_kg": mass_kg,
            "dimensions_mm": {**gdims, "face_width_mm": fw, "bore_d_mm": bore, **kw_meta},
            "instruction_v2": instr,
        }

    # 9. Double-Ended Stud (GB/T 898-1988 / DIN 939)
    if fam == "double_end_stud":
        m = str(spec or "").strip().upper()
        if m.isdigit():
            m = f"M{m}"
        m = m.split("X")[0].split("×")[0].strip()
        if m not in GB898_DOUBLE_END_STUD:
            raise ValueError(f"GB/T 898 不支持螺柱规格 {spec!r}（可选：{', '.join(GB898_DOUBLE_END_STUD)}）")
        row = GB898_DOUBLE_END_STUD[m]
        L = float(length_mm) if length_mm is not None else row["default_l"]
        min_l = row["bm"] + row["d"]
        if L < min_l or L > 400.0:
            raise ValueError(f"双头螺柱总长 L={L:g} mm 超出合理范围 [{min_l:g}, 400]")
        gr = str(grade or "8.8").strip()
        r = row["d"] * 0.5
        c = row["c"]
        sku = f"GB/T 898-{m}×{L:g}-{gr}"
        vol = math.pi * (r ** 2) * L * 0.94
        mass_kg = round(vol * _STEEL_DENSITY_KG_MM3, 5)
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": f"GB898_Stud_{m}x{int(round(L))}",
            "manufacturing": {
                "material": "45",
                "drawing_no": sku,
                "heat_treatment": f"{gr}级调质处理",
                "surface_finish": "氧化发黑或镀锌",
                "general_tolerance": "GB/T 898-1988",
                "surface_roughness": "外购标准件",
                "process": "外购标准件 (COTS)",
            },
            "features": [
                {
                    "id": "STUD_BODY",
                    "op": "revolve",
                    "plane": "top",
                    "angle": 360.0,
                    "axis": {"from": [0.0, 0.0], "to": [0.0, -10.0]},
                    "profile": {
                        "type": "path",
                        "start": [0.0, 0.0],
                        "segments": [
                            {"type": "line", "to": [round(r - c, 4), 0.0]},
                            {"type": "line", "to": [round(r, 4), -c]},
                            {"type": "line", "to": [round(r, 4), round(-(L - c), 4)]},
                            {"type": "line", "to": [round(r - c, 4), round(-L, 4)]},
                            {"type": "line", "to": [0.0, round(-L, 4)]},
                            {"type": "line", "to": [0.0, 0.0]},
                        ],
                    },
                }
            ],
        }
        return {
            "family": fam,
            "family_label": EXTENDED_COTS_FAMILIES[fam]["label"],
            "standard": "GB/T 898-1988 / DIN 939",
            "spec": m,
            "sku": sku,
            "designation": f"双头螺柱 GB/T 898 {m}×{L:g} ({gr}级, bm={row['bm']:g})",
            "name": f"双头螺柱 {m}×{L:g}",
            "is_purchased": True,
            "category": "外购标准件",
            "material": f"碳钢/合金钢 {gr}级",
            "grade": gr,
            "heat_treatment": f"{gr}级调质",
            "surface_finish": "发黑防锈",
            "process": "外购标准件",
            "unit_mass_kg": mass_kg,
            "dimensions_mm": {"d": row["d"], "pitch": row["pitch"], "bm_tap_end": row["bm"], "b_nut_end": min(row["b_nut"], L - row["bm"]), "L": L},
            "instruction_v2": instr,
        }

    # 10. Cylindrical Dowel Pin (GB/T 119.1 / ISO 2338)
    if fam == "dowel_pin":
        key_str = str(spec or "").strip().replace("Ø", "").replace("d", "").replace("D", "")
        if key_str.endswith(".0"):
            key_str = key_str[:-2]
        if key_str not in GB119_DOWEL_PIN:
            raise ValueError(f"GB/T 119.1 不支持定位销直径 {spec!r}（可选：{', '.join(GB119_DOWEL_PIN)}）")
        row = GB119_DOWEL_PIN[key_str]
        L = float(length_mm) if length_mm is not None else row["default_l"]
        if L < row["d"] * 1.5 or L > 200.0:
            raise ValueError(f"定位销长度 L={L:g} mm 超出合理范围 [{row['d']*1.5:g}, 200]")
        r = row["d"] * 0.5
        c = row["c"]
        sku = f"GB/T 119.1-{key_str}m6×{L:g}"
        vol = math.pi * (r ** 2) * L
        mass_kg = round(vol * _STEEL_DENSITY_KG_MM3, 5)
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": f"GB119_DowelPin_d{key_str}x{int(round(L))}",
            "manufacturing": {
                "material": "45",
                "drawing_no": sku,
                "heat_treatment": "淬火回火 HRC58~62 (磨削)",
                "surface_finish": "精磨 Ra0.8 防锈油",
                "general_tolerance": "GB/T 119.1-2000 (m6)",
                "surface_roughness": "Ra0.8",
                "process": "外购标准件 (COTS)",
            },
            "features": [
                {
                    "id": "PIN_BODY",
                    "op": "revolve",
                    "plane": "top",
                    "angle": 360.0,
                    "axis": {"from": [0.0, 0.0], "to": [0.0, -10.0]},
                    "profile": {
                        "type": "path",
                        "start": [0.0, 0.0],
                        "segments": [
                            {"type": "line", "to": [round(r - c, 4), 0.0]},
                            {"type": "line", "to": [round(r, 4), -c]},
                            {"type": "line", "to": [round(r, 4), round(-(L - c), 4)]},
                            {"type": "line", "to": [round(r - c, 4), round(-L, 4)]},
                            {"type": "line", "to": [0.0, round(-L, 4)]},
                            {"type": "line", "to": [0.0, 0.0]},
                        ],
                    },
                }
            ],
        }
        return {
            "family": fam,
            "family_label": EXTENDED_COTS_FAMILIES[fam]["label"],
            "standard": "GB/T 119.1-2000 / ISO 2338",
            "spec": key_str,
            "sku": sku,
            "designation": f"圆柱销 GB/T 119.1 {key_str}m6×{L:g} (推荐销孔 H7)",
            "name": f"圆柱定位销 Ø{key_str}×{L:g}",
            "is_purchased": True,
            "category": "外购标准件",
            "material": "45 / GCr15 轴承钢",
            "grade": "m6 精磨",
            "heat_treatment": "淬火 HRC58~62",
            "surface_finish": "精磨涂油",
            "process": "外购标准件",
            "unit_mass_kg": mass_kg,
            "dimensions_mm": {"d": row["d"], "L": L, "chamfer_c": c, "recommended_hole_fit": f"Ø{key_str}H7"},
            "instruction_v2": instr,
        }

    # 11. Bore Circlip (GB/T 893.1-2017 / DIN 472)
    if fam == "bore_circlip":
        key_str = str(spec or "").strip().replace("Ø", "").replace("d", "").replace("D", "")
        if key_str.endswith(".0"):
            key_str = key_str[:-2]
        if key_str not in GB893_BORE_CIRCLIP:
            raise ValueError(f"GB/T 893.1 不支持孔径规格 {spec!r}（可选：{', '.join(GB893_BORE_CIRCLIP)}）")
        row = GB893_BORE_CIRCLIP[key_str]
        sku = f"GB/T 893.1-{key_str}"
        vol = math.pi * ((row["d2"] * 0.5) ** 2 - (row["inner_d"] * 0.5) ** 2) * row["s"] * 0.88
        mass_kg = round(vol * _STEEL_DENSITY_KG_MM3, 5)
        gap_w = round(max(1.8, row["D"] * 0.12), 2)
        lug_hole_d = round(max(1.5, min(3.0, row["D"] * 0.06)), 2)
        lug_r = round(0.5 * (row["inner_d"] + row["d2"]) * 0.5, 3)
        lug_ang = math.radians(72.0)
        lx, ly = round(lug_r * math.cos(lug_ang), 3), round(lug_r * math.sin(lug_ang), 3)
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": f"GB893_BoreCirclip_D{key_str}",
            "manufacturing": {
                "material": "45",
                "drawing_no": sku,
                "heat_treatment": "65Mn 弹簧钢淬火回火 HRC44~51",
                "surface_finish": "氧化发黑",
                "general_tolerance": "GB/T 893.1-2017",
                "surface_roughness": "外购标准件",
                "process": "外购标准件 (COTS)",
            },
            "features": [
                {
                    "id": "RING",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0.0,
                    "depth": row["s"],
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(row["d2"] * 0.5, 4)},
                },
                {
                    "id": "INNER_BORE",
                    "op": "cut",
                    "plane": "front",
                    "from_plane": True,
                    "start_offset": row["s"] + 1.0,
                    "depth": row["s"] + 2.0,
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(row["inner_d"] * 0.5, 4)},
                },
                {
                    "id": "OPEN_SLOT",
                    "op": "cut",
                    "plane": "front",
                    "from_plane": True,
                    "start_offset": row["s"] + 1.0,
                    "depth": row["s"] + 2.0,
                    "profile": {
                        "type": "rect",
                        "x": round(-gap_w * 0.5, 4),
                        "y": round(row["inner_d"] * 0.4, 4),
                        "w": gap_w,
                        "h": round(row["d2"] * 0.5, 4),
                    },
                },
                {
                    "id": "PLIER_HOLES",
                    "op": "hole",
                    "on": "RING.top",
                    "type": "simple",
                    "diameter": lug_hole_d,
                    "through": True,
                    "positions": [[-lx, ly], [lx, ly]],
                },
            ],
        }
        return {
            "family": fam,
            "family_label": EXTENDED_COTS_FAMILIES[fam]["label"],
            "standard": "GB/T 893.1-2017 / DIN 472",
            "spec": key_str,
            "sku": sku,
            "designation": f"孔用挡圈 GB/T 893.1 {key_str} (沟槽 Ø{row['d2']:g} × 槽宽 {row['m']:g})",
            "name": f"孔用弹性挡圈 Ø{key_str}",
            "is_purchased": True,
            "category": "外购标准件",
            "material": "65Mn 弹簧钢",
            "grade": "A型",
            "heat_treatment": "淬火回火 HRC44~51",
            "surface_finish": "氧化发黑",
            "process": "外购标准件",
            "unit_mass_kg": mass_kg,
            "dimensions_mm": dict(row),
            "instruction_v2": instr,
        }

    # 12. O-Ring Seal (GB/T 3452.1-2005 / ISO 3601)
    if fam == "o_ring":
        id_mm, cs_mm = _parse_oring_spec(spec)
        r_tube = cs_mm * 0.5
        r_center = id_mm * 0.5 + r_tube
        od_mm = round(id_mm + 2.0 * cs_mm, 4)
        # Match nearest standard CS for static/dynamic gland groove guidance
        nearest_cs = min(GB3452_ORING_CS_SPECS.keys(), key=lambda c: abs(c - cs_mm))
        if abs(nearest_cs - cs_mm) <= 0.2:
            gland = dict(GB3452_ORING_CS_SPECS[nearest_cs])
        else:
            gland = {
                "static_depth": round(cs_mm * 0.78, 2),
                "dynamic_depth": round(cs_mm * 0.85, 2),
                "groove_width": round(cs_mm * 1.35, 2),
                "groove_r": round(max(0.3, cs_mm * 0.2), 2),
            }
        vol = 2.0 * (math.pi ** 2) * r_center * (r_tube ** 2)
        mass_kg = round(vol * _NBR_DENSITY_KG_MM3, 6)
        sku = f"GB/T 3452.1-{id_mm:g}×{cs_mm:g}-NBR70"
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": f"GB3452_ORing_{str(id_mm).replace('.', 'p')}x{str(cs_mm).replace('.', 'p')}",
            "manufacturing": {
                "material": "NBR70",
                "drawing_no": sku,
                "heat_treatment": "无（模压硫化）",
                "surface_finish": "无飞边",
                "general_tolerance": "GB/T 3452.1-2005",
                "surface_roughness": "配合沟槽 Ra1.6",
                "process": "外购标准件 (COTS)",
            },
            "features": [
                {
                    "id": "ORING_TORUS",
                    "op": "revolve",
                    "plane": "top",
                    "angle": 360.0,
                    "axis": {"from": [0.0, 0.0], "to": [0.0, -10.0]},
                    "profile": {"type": "circle", "cx": round(r_center, 5), "cy": 0.0, "r": round(r_tube, 5)},
                }
            ],
        }
        return {
            "family": fam,
            "family_label": EXTENDED_COTS_FAMILIES[fam]["label"],
            "standard": "GB/T 3452.1-2005 / ISO 3601",
            "spec": f"{id_mm:g}x{cs_mm:g}",
            "sku": sku,
            "designation": f"O形密封圈 GB/T 3452.1 {id_mm:g}×{cs_mm:g} (外径 Ø{od_mm:g}, 静密封槽深 {gland['static_depth']}×槽宽 {gland['groove_width']})",
            "name": f"O形密封圈 {id_mm:g}×{cs_mm:g}",
            "is_purchased": True,
            "category": "外购密封件",
            "material": "NBR 70A 丁腈橡胶 (可选 FKM)",
            "grade": "70 Shore A",
            "heat_treatment": "无",
            "surface_finish": "模压光滑",
            "process": "外购标准件",
            "unit_mass_kg": mass_kg,
            "dimensions_mm": {"id_mm": id_mm, "cs_mm": cs_mm, "od_mm": od_mm, "pitch_d_mm": round(2.0 * r_center, 4), **gland},
            "instruction_v2": instr,
        }

    # 13. 3D Helical Involute Gear (GB/T 1357 / ISO 53, multi-section twisted loft)
    if fam == "helical_gear":
        mn, z, beta_deg, hand_norm = _parse_helical_spec(spec, module_mm, teeth, helix_angle_deg, hand)
        beta_rad = math.radians(beta_deg)
        mt = mn / math.cos(beta_rad)
        alpha_t_deg = math.degrees(math.atan(math.tan(math.radians(pressure_angle_deg)) / math.cos(beta_rad)))
        fw = float(face_width_mm if face_width_mm is not None else (length_mm if length_mm is not None else max(10.0, round(11.0 * mn, 1))))
        if not (4.0 <= fw <= 200.0):
            raise ValueError(f"斜齿轮齿宽 face_width_mm={fw:g} 超出范围 [4, 200] mm")
        _, base_gdims = _involute_gear_polygon_custom(mt, z, alpha_t_deg, mn, 1.25 * mn, flank_samples=2)
        dp = base_gdims["d_pitch_mm"]
        df = base_gdims["df_root_mm"]
        bore = float(bore_d_mm if bore_d_mm is not None else (shaft_d_mm if shaft_d_mm is not None else round(max(6.0, min(df * 0.40, 40.0)), 1)))
        if bore < 0.0 or bore >= df - 2.0 * mn:
            raise ValueError(f"斜齿轮中心孔径 bore_d_mm={bore:g} 过大，须小于齿根圆 {df:g} - 2mn")
        sign = 1.0 if hand_norm == "right" else -1.0
        total_twist = sign * (2.0 * fw * math.tan(beta_rad) / dp)
        # Use 3-section smooth C1 helical loft (single continuous BSpline per tooth flank — 6x fewer faces & faster STEP!)
        n_sec = 3 if abs(math.degrees(total_twist)) <= 35.0 else 4
        sections: list[dict[str, Any]] = []
        for idx in range(n_sec):
            frac = idx / float(n_sec - 1)
            pts_k, _ = _involute_gear_polygon_custom(
                mt, z, alpha_t_deg, mn, 1.25 * mn, flank_samples=2, rot_rad=total_twist * frac
            )
            sections.append({"offset": round(fw * frac, 5), "profile": {"type": "polygon", "points": pts_k}})
        features = [
            {
                "id": "HELICAL_BODY",
                "op": "loft",
                "plane": "front",
                "ruled": False,
                "sections": sections,
            }
        ]
        kw_meta: dict[str, float] = {}
        if bore > 0.0:
            features.append({
                "id": "CENTER_BORE",
                "op": "cut",
                "plane": "front",
                "from_plane": True,
                "start_offset": fw + 1.0,
                "depth": fw + 2.0,
                "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(bore * 0.5, 4)},
            })
            if keyway and lookup_key_fn is not None and 6.0 <= bore <= 130.0:
                krow = lookup_key_fn(bore)
                kb, kt2 = float(krow["b"]), float(krow["t2"])
                if bore * 0.5 + kt2 < df * 0.5 - 1.5:
                    features.append({
                        "id": "HUB_KEYWAY",
                        "op": "cut",
                        "plane": "front",
                        "from_plane": True,
                        "start_offset": fw + 1.0,
                        "depth": fw + 2.0,
                        "profile": {
                            "type": "rect",
                            "x": round(-kb * 0.5, 4),
                            "y": round(bore * 0.5 - 1.0, 4),
                            "w": kb,
                            "h": round(kt2 + 1.0, 4),
                        },
                    })
                    kw_meta = {"keyway_b_mm": kb, "keyway_t2_mm": kt2}
        vol = math.pi * ((dp * 0.5) ** 2 - (bore * 0.5) ** 2) * fw
        mass_kg = round(max(vol, 1.0) * _STEEL_DENSITY_KG_MM3, 5)
        h_code = "RH" if hand_norm == "right" else "LH"
        sku = f"GB/T 1357-Helical-mn{mn:g}-z{z}-b{beta_deg:g}deg-{h_code}-W{fw:g}"
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": f"GB1357_HelicalGear_mn{str(mn).replace('.', 'p')}_z{z}_b{int(round(beta_deg))}_{h_code}",
            "manufacturing": {
                "material": "40Cr",
                "drawing_no": sku,
                "heat_treatment": "调质 HB240~280 + 齿面高频淬火 HRC48~55",
                "surface_finish": "磨齿 Ra0.8 (GB/T 10095 7级)",
                "general_tolerance": "GB/T 10095.1-2008 7级",
                "surface_roughness": "Ra1.6 (齿面 Ra0.8)",
                "process": "滚齿 + 磨齿 (传动标准件)",
            },
            "features": features,
        }
        return {
            "family": fam,
            "family_label": EXTENDED_COTS_FAMILIES[fam]["label"],
            "standard": "GB/T 1357 / ISO 53",
            "spec": f"m{mn:g}z{z}b{beta_deg:g}{'R' if hand_norm == 'right' else 'L'}",
            "sku": sku,
            "designation": f"斜齿圆柱齿轮 mn={mn:g} z={z} β={beta_deg:g}°({h_code}) 齿宽={fw:g} (分度圆 Ø{dp:g}, 孔 Ø{bore:g})",
            "name": f"渐开线斜齿轮 mn{mn:g} Z{z} β{beta_deg:g}°",
            "is_purchased": False,
            "category": "标准传动件",
            "material": "40Cr / 20CrMnTi",
            "grade": "GB/T 10095 7级",
            "heat_treatment": "齿面淬火 HRC48~55",
            "surface_finish": "精滚/磨齿",
            "process": "滚齿/插齿/磨齿",
            "unit_mass_kg": mass_kg,
            "dimensions_mm": {
                "m_n_mm": mn,
                "helix_angle_deg": beta_deg,
                "hand": hand_norm,
                "face_width_mm": fw,
                "bore_d_mm": bore,
                "axial_twist_deg": round(math.degrees(total_twist), 3),
                **base_gdims,
                **kw_meta,
            },
            "instruction_v2": instr,
        }

    # 14. Straight Bevel Gear (GB/T 12368 / ISO 677, tapered involute cone loft + rear hub)
    if fam == "bevel_gear":
        m, z, z_mate = _parse_bevel_spec(spec, module_mm, teeth, mate_teeth)
        delta_rad = math.atan2(float(z), float(z_mate))
        delta_deg = math.degrees(delta_rad)
        de = m * z
        re_cone = de / (2.0 * math.sin(delta_rad))
        fw_def = round(max(5.0, min(re_cone * 0.28, 12.0 * m)), 2)
        fw = float(face_width_mm if face_width_mm is not None else (length_mm if length_mm is not None else fw_def))
        fw = min(fw, round(re_cone * 0.34, 3))
        if fw < 3.0:
            raise ValueError(f"圆锥齿轮齿宽 face_width_mm={fw:g} 过小（需 >= 3 mm）")
        k_toe = max(0.55, (re_cone - fw) / re_cone)
        h_tooth = round(max(3.5, fw * math.cos(delta_rad)), 4)

        pts_heel, gdims = _involute_gear_polygon_custom(m, z, pressure_angle_deg, m, 1.25 * m, flank_samples=2, scale=1.0)
        pts_toe, _ = _involute_gear_polygon_custom(m, z, pressure_angle_deg, m, 1.25 * m, flank_samples=2, scale=k_toe)
        df = gdims["df_root_mm"]
        df_toe = df * k_toe
        bore = float(bore_d_mm if bore_d_mm is not None else (shaft_d_mm if shaft_d_mm is not None else round(max(6.0, min(df_toe * 0.48, 32.0)), 1)))
        if bore < 0.0 or bore >= df_toe - 2.0:
            raise ValueError(f"圆锥齿轮中心孔径 bore_d_mm={bore:g} 过大，须小于小端齿根圆 {df_toe:.2f} - 2 mm")
        hub_d = round(min(df * 0.82, max(bore * 1.65, df_toe * 0.85)), 3)
        hub_h = round(max(6.0, min(h_tooth * 0.85, 22.0)), 2)

        features = [
            {
                "id": "BEVEL_TEETH",
                "op": "loft",
                "plane": "front",
                "ruled": True,
                "sections": [
                    {"offset": 0.0, "profile": {"type": "polygon", "points": pts_heel}},
                    {"offset": h_tooth, "profile": {"type": "polygon", "points": pts_toe}},
                ],
            },
            {
                "id": "REAR_HUB",
                "op": "extrude",
                "plane": "front",
                "start_offset": -hub_h,
                "depth": round(hub_h + 0.6, 4),
                "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(hub_d * 0.5, 4)},
            },
        ]
        kw_meta = {}
        if bore > 0.0:
            features.append({
                "id": "CENTER_BORE",
                "op": "cut",
                "plane": "front",
                "from_plane": True,
                "start_offset": h_tooth + 1.0,
                "depth": round(h_tooth + hub_h + 2.0, 4),
                "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(bore * 0.5, 4)},
            })
            if keyway and lookup_key_fn is not None and 6.0 <= bore <= 130.0:
                krow = lookup_key_fn(bore)
                kb, kt2 = float(krow["b"]), float(krow["t2"])
                if bore * 0.5 + kt2 < min(hub_d, df_toe) * 0.5 - 1.2:
                    features.append({
                        "id": "HUB_KEYWAY",
                        "op": "cut",
                        "plane": "front",
                        "from_plane": True,
                        "start_offset": h_tooth + 1.0,
                        "depth": round(h_tooth + hub_h + 2.0, 4),
                        "profile": {
                            "type": "rect",
                            "x": round(-kb * 0.5, 4),
                            "y": round(bore * 0.5 - 1.0, 4),
                            "w": kb,
                            "h": round(kt2 + 1.0, 4),
                        },
                    })
                    kw_meta = {"keyway_b_mm": kb, "keyway_t2_mm": kt2}
        r1 = de * 0.5
        r2 = r1 * k_toe
        vol_cone = (math.pi * h_tooth / 3.0) * (r1 * r1 + r1 * r2 + r2 * r2)
        vol_hub = math.pi * (hub_d * 0.5) ** 2 * hub_h
        vol_bore = math.pi * (bore * 0.5) ** 2 * (h_tooth + hub_h)
        mass_kg = round(max(vol_cone + vol_hub - vol_bore, 1.0) * _STEEL_DENSITY_KG_MM3, 5)
        sku = f"GB/T 12368-Bevel-m{m:g}-z{z}x{z_mate}-b{fw:g}"
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": f"GB12368_BevelGear_m{str(m).replace('.', 'p')}_z{z}_{z_mate}",
            "manufacturing": {
                "material": "40Cr",
                "drawing_no": sku,
                "heat_treatment": "调质 + 齿面高频淬火 HRC48~55",
                "surface_finish": "刨齿/铣齿 Ra1.6",
                "general_tolerance": "GB/T 11365 7级",
                "surface_roughness": "Ra1.6",
                "process": "锥齿轮刨齿/数控铣齿 (标准传动件)",
            },
            "features": features,
        }
        return {
            "family": fam,
            "family_label": EXTENDED_COTS_FAMILIES[fam]["label"],
            "standard": "GB/T 12368 / ISO 677",
            "spec": f"m{m:g}z{z}:{z_mate}",
            "sku": sku,
            "designation": f"直齿圆锥齿轮 m={m:g} z={z}/{z_mate} 分度圆锥角 δ={delta_deg:.2f}° (大端 Ø{de:g}, 孔 Ø{bore:g})",
            "name": f"直齿圆锥齿轮 m{m:g} Z{z}:{z_mate}",
            "is_purchased": False,
            "category": "标准传动件",
            "material": "40Cr / 20CrMnTi",
            "grade": "GB/T 11365 7级",
            "heat_treatment": "齿面淬火 HRC48~55",
            "surface_finish": "刨齿/研齿",
            "process": "锥齿轮刨齿/铣齿",
            "unit_mass_kg": mass_kg,
            "dimensions_mm": {
                "module_mm": m,
                "teeth": z,
                "mate_teeth": z_mate,
                "pitch_cone_angle_deg": round(delta_deg, 4),
                "outer_cone_distance_mm": round(re_cone, 4),
                "face_width_mm": fw,
                "axial_tooth_height_mm": h_tooth,
                "toe_scale_ratio": round(k_toe, 4),
                "hub_d_mm": hub_d,
                "hub_h_mm": hub_h,
                "bore_d_mm": bore,
                **gdims,
                **kw_meta,
            },
            "instruction_v2": instr,
        }

    # 15. Industrial Timing Belt Pulley (ISO 13050 / GB/T 11616: GT2, 3M, 5M, 8M)
    if fam == "timing_pulley":
        belt_code, z = _parse_timing_pulley_spec(spec, teeth)
        bt = _TIMING_BELT_TABLE[belt_code]
        bw = float(face_width_mm if face_width_mm is not None else (length_mm if length_mm is not None else bt["default_bw"]))
        if not (4.0 <= bw <= 120.0):
            raise ValueError(f"同步带轮齿面宽度={bw:g} 超出范围 [4, 120] mm")
        poly_pts, pdims = _timing_pulley_polygon(bt["pitch"], z, bt["u"], bt["tooth_depth"], bt["tooth_w_frac"])
        d_root = pdims["d_root_mm"]
        d_outer = pdims["d_outer_mm"]
        fl_t = bt["flange_t"]
        fl_r = round(d_outer * 0.5 + bt["flange_h"], 4)
        bore = float(bore_d_mm if bore_d_mm is not None else (shaft_d_mm if shaft_d_mm is not None else round(max(5.0, min(d_root * 0.36, 25.0)), 1)))
        if bore < 0.0 or bore >= d_root - 2.4:
            raise ValueError(f"同步带轮孔径 bore_d_mm={bore:g} 过大，须小于齿根圆 {d_root:.2f} - 2.4 mm")
        hub_d = round(min(d_root * 0.88, max(bore * 1.75, bore + 6.0)), 3)
        hub_l = round(max(6.0, min(bw * 0.65, 16.0)), 2)
        total_h = round(hub_l + 2.0 * fl_t + bw, 4)

        features = [
            {
                "id": "PULLEY_TEETH",
                "op": "extrude",
                "plane": "front",
                "start_offset": fl_t,
                "depth": bw,
                "profile": {"type": "polygon", "points": poly_pts},
            },
            {
                "id": "FLANGE_BOT",
                "op": "extrude",
                "plane": "front",
                "start_offset": 0.0,
                "depth": round(fl_t + 0.25, 4),
                "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": fl_r},
            },
            {
                "id": "FLANGE_TOP",
                "op": "extrude",
                "plane": "front",
                "start_offset": round(fl_t + bw - 0.25, 4),
                "depth": round(fl_t + 0.25, 4),
                "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": fl_r},
            },
            {
                "id": "REAR_HUB",
                "op": "extrude",
                "plane": "front",
                "start_offset": -hub_l,
                "depth": round(hub_l + 0.4, 4),
                "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(hub_d * 0.5, 4)},
            },
        ]
        kw_meta = {}
        if bore > 0.0:
            features.append({
                "id": "CENTER_BORE",
                "op": "cut",
                "plane": "front",
                "from_plane": True,
                "start_offset": round(2.0 * fl_t + bw + 1.0, 4),
                "depth": round(total_h + 2.0, 4),
                "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(bore * 0.5, 4)},
            })
            if keyway and lookup_key_fn is not None and 6.0 <= bore <= 130.0:
                krow = lookup_key_fn(bore)
                kb, kt2 = float(krow["b"]), float(krow["t2"])
                if bore * 0.5 + kt2 < min(hub_d, d_root) * 0.5 - 1.2:
                    features.append({
                        "id": "HUB_KEYWAY",
                        "op": "cut",
                        "plane": "front",
                        "from_plane": True,
                        "start_offset": round(2.0 * fl_t + bw + 1.0, 4),
                        "depth": round(total_h + 2.0, 4),
                        "profile": {
                            "type": "rect",
                            "x": round(-kb * 0.5, 4),
                            "y": round(bore * 0.5 - 1.0, 4),
                            "w": kb,
                            "h": round(kt2 + 1.0, 4),
                        },
                    })
                    kw_meta = {"keyway_b_mm": kb, "keyway_t2_mm": kt2}
        # Radial set-screw hole on rear hub
        set_d = 3.0 if bore <= 8.0 else (4.0 if bore <= 14.0 else 5.0)
        if hub_l >= set_d + 2.5 and (hub_d - bore) * 0.5 >= 2.2:
            features.append({
                "id": "SET_SCREW",
                "op": "hole",
                "plane": "right",
                "start_offset": round(hub_d * 0.5 + 1.0, 4),
                "depth": round((hub_d - bore) * 0.5 + 2.0, 4),
                "diameter": set_d,
                "positions": [[0.0, round(-hub_l * 0.5, 4)]],
            })
        al_density = 2.70e-6  # 6061-T6 aluminum alloy
        vol = (
            math.pi * (d_outer * 0.5) ** 2 * bw * 0.92
            + math.pi * fl_r ** 2 * (2.0 * fl_t)
            + math.pi * (hub_d * 0.5) ** 2 * hub_l
            - math.pi * (bore * 0.5) ** 2 * total_h
        )
        mass_kg = round(max(vol, 1.0) * al_density, 5)
        sku = f"ISO 13050-{belt_code}-{z}T-W{bw:g}-B{bore:g}"
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": f"ISO13050_TimingPulley_{belt_code}_{z}T",
            "manufacturing": {
                "material": "6061",
                "drawing_no": sku,
                "heat_treatment": "T6 固溶时效",
                "surface_finish": "本色/黑色阳极氧化",
                "general_tolerance": "ISO 13050 / GB/T 11616",
                "surface_roughness": "Ra1.6",
                "process": "CNC 车削 + 滚齿 (外购传动件)",
            },
            "features": features,
        }
        return {
            "family": fam,
            "family_label": EXTENDED_COTS_FAMILIES[fam]["label"],
            "standard": "ISO 13050 / GB/T 11616",
            "spec": f"{belt_code}-{z}T",
            "sku": sku,
            "designation": f"同步带轮 {belt_code}-{z}齿 带宽 {bw:g} (节圆 Ø{pdims['d_pitch_mm']:g}, 挡边 Ø{2.0 * fl_r:g}, 孔 Ø{bore:g})",
            "name": f"同步带轮 {belt_code}-{z}T",
            "is_purchased": True,
            "category": "外购传动件",
            "material": "6061-T6 铝合金 (可选 45 钢)",
            "grade": "标准级",
            "heat_treatment": "T6",
            "surface_finish": "阳极氧化",
            "process": "外购标准件",
            "unit_mass_kg": mass_kg,
            "dimensions_mm": {
                "belt_type": belt_code,
                "belt_width_mm": bw,
                "flange_od_mm": round(2.0 * fl_r, 4),
                "flange_t_mm": fl_t,
                "hub_d_mm": hub_d,
                "hub_l_mm": hub_l,
                "total_length_mm": total_h,
                "bore_d_mm": bore,
                "set_screw_m": f"M{int(set_d)}",
                **pdims,
                **kw_meta,
            },
            "instruction_v2": instr,
        }

    # 16. Industrial Shaft Coupling — GB/T 5272 Jaw Elastomeric Spider Coupling OR GB/T 5843 Rigid Flange Coupling
    if fam == "shaft_coupling":
        ctype, od, d1, d2 = _parse_coupling_spec(spec, bore_d_mm, shaft_d_mm, coupling_type)
        r_od = od * 0.5
        kw_meta = {}
        if ctype == "flange":
            fl_t = round(max(10.0, od * 0.16), 2)
            hub_d = round(max(d1 * 1.65, od * 0.48), 2)
            hub_l = float(length_mm) if length_mm is not None else round(max(18.0, d1 * 1.35), 2)
            spigot_h = 3.0
            spigot_d = round(max(d1 + 8.0, od * 0.52), 2)
            pcd = round(0.5 * (hub_d + od), 2)
            n_bolts = 6 if od >= 100.0 else 4
            bolt_hole_d = 11.0 if od >= 100.0 else (9.0 if od >= 70.0 else 6.6)
            bolt_pts = [
                [round(pcd * 0.5 * math.cos(2.0 * math.pi * k / n_bolts), 4), round(pcd * 0.5 * math.sin(2.0 * math.pi * k / n_bolts), 4)]
                for k in range(n_bolts)
            ]
            features = [
                {
                    "id": "FLANGE_DISK",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0.0,
                    "depth": fl_t,
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": r_od},
                },
                {
                    "id": "COUPLING_HUB",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": round(fl_t - 0.5, 4),
                    "depth": round(hub_l + 0.5, 4),
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(hub_d * 0.5, 4)},
                },
                {
                    "id": "SPIGOT",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": -spigot_h,
                    "depth": round(spigot_h + 0.5, 4),
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(spigot_d * 0.5, 4)},
                },
                {
                    "id": "CENTER_BORE",
                    "op": "cut",
                    "plane": "front",
                    "from_plane": True,
                    "start_offset": round(fl_t + hub_l + 1.0, 4),
                    "depth": round(spigot_h + fl_t + hub_l + 2.0, 4),
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(d1 * 0.5, 4)},
                },
                {
                    "id": "BOLT_CIRCLE",
                    "op": "hole",
                    "on": "FLANGE_DISK.top",
                    "type": "simple",
                    "diameter": bolt_hole_d,
                    "through": True,
                    "positions": bolt_pts,
                },
            ]
            if keyway and lookup_key_fn is not None and 6.0 <= d1 <= 130.0:
                krow = lookup_key_fn(d1)
                kb, kt2 = float(krow["b"]), float(krow["t2"])
                if d1 * 0.5 + kt2 < hub_d * 0.5 - 1.5:
                    features.append({
                        "id": "HUB_KEYWAY",
                        "op": "cut",
                        "plane": "front",
                        "from_plane": True,
                        "start_offset": round(fl_t + hub_l + 1.0, 4),
                        "depth": round(spigot_h + fl_t + hub_l + 2.0, 4),
                        "profile": {
                            "type": "rect",
                            "x": round(-kb * 0.5, 4),
                            "y": round(d1 * 0.5 - 1.0, 4),
                            "w": kb,
                            "h": round(kt2 + 1.0, 4),
                        },
                    })
                    kw_meta = {"keyway_b_mm": kb, "keyway_t2_mm": kt2}
            total_l = round(spigot_h + fl_t + hub_l, 3)
            vol = (
                math.pi * r_od ** 2 * fl_t
                + math.pi * (hub_d * 0.5) ** 2 * hub_l
                + math.pi * (spigot_d * 0.5) ** 2 * spigot_h
                - math.pi * (d1 * 0.5) ** 2 * total_l
                - n_bolts * math.pi * (bolt_hole_d * 0.5) ** 2 * fl_t
            )
            mass_kg = round(max(vol, 1.0) * _STEEL_DENSITY_KG_MM3, 5)
            sku = f"GB/T 5843-GY-D{od:g}-d{d1:g}"
            instr = {
                "version": "2.0",
                "unit": "mm",
                "name": f"GB5843_FlangeCoupling_D{int(round(od))}_d{int(round(d1))}",
                "manufacturing": {
                    "material": "45",
                    "drawing_no": sku,
                    "heat_treatment": "正火 / 调质 HB210~240",
                    "surface_finish": "发黑防锈",
                    "general_tolerance": "GB/T 5843-2003",
                    "surface_roughness": "Ra1.6",
                    "process": "CNC 车削 + 钻孔拉键槽 (标准联轴器)",
                },
                "features": features,
            }
            return {
                "family": fam,
                "family_label": EXTENDED_COTS_FAMILIES[fam]["label"],
                "standard": "GB/T 5843-2003 (刚性凸缘联轴器)",
                "spec": f"FLANGE-D{od:g}-{d1:g}",
                "sku": sku,
                "designation": f"凸缘联轴器半联轴器 GB/T 5843 Ø{od:g} 轴孔 Ø{d1:g} ({n_bolts}×Ø{bolt_hole_d:g} on PCD Ø{pcd:g})",
                "name": f"刚性凸缘联轴器 Ø{od:g}",
                "is_purchased": True,
                "category": "外购传动件",
                "material": "45 钢",
                "grade": "GY 型",
                "heat_treatment": "调质",
                "surface_finish": "氧化发黑",
                "process": "外购标准件",
                "unit_mass_kg": mass_kg,
                "dimensions_mm": {
                    "coupling_type": "flange",
                    "od_mm": od,
                    "bore_d1_mm": d1,
                    "flange_t_mm": fl_t,
                    "hub_d_mm": hub_d,
                    "hub_l_mm": hub_l,
                    "spigot_d_mm": spigot_d,
                    "spigot_h_mm": spigot_h,
                    "bolt_pcd_mm": pcd,
                    "bolt_count": n_bolts,
                    "bolt_hole_d_mm": bolt_hole_d,
                    "total_half_length_mm": total_l,
                    **kw_meta,
                },
                "instruction_v2": instr,
            }

        # Jaw elastomeric spider coupling half-hub (GB/T 5272 / DIN 740)
        total_asm_l = float(length_mm) if length_mm is not None else round(max(30.0, od * 1.35), 1)
        hub_l = round(total_asm_l * 0.36, 3)
        jaw_h = round(total_asm_l * 0.24, 3)
        r_jaw_in = round(max(d1 * 0.5 + 1.8, r_od * 0.52), 4)
        # Single curved annular sector jaw spanning 48 deg, circularly patterned x3 (120 deg spacing)
        half_ang = math.radians(24.0)
        n_arc = 5
        jaw_pts: list[list[float]] = []
        for k in range(n_arc + 1):
            a = -half_ang + 2.0 * half_ang * (k / n_arc)
            jaw_pts.append([round(r_od * math.cos(a), 5), round(r_od * math.sin(a), 5)])
        for k in range(n_arc, -1, -1):
            a = -half_ang + 2.0 * half_ang * (k / n_arc)
            jaw_pts.append([round(r_jaw_in * math.cos(a), 5), round(r_jaw_in * math.sin(a), 5)])
        features = [
            {
                "id": "HUB_BASE",
                "op": "extrude",
                "plane": "front",
                "start_offset": 0.0,
                "depth": hub_l,
                "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": r_od},
            },
            {
                "id": "JAW_LUG",
                "op": "extrude",
                "plane": "front",
                "start_offset": round(hub_l - 0.5, 4),
                "depth": round(jaw_h + 0.5, 4),
                "profile": {"type": "polygon", "points": jaw_pts},
            },
            {
                "id": "JAW_PATTERN",
                "op": "pattern",
                "type": "circular",
                "source": ["JAW_LUG"],
                "count": 3,
                "angle": 360.0,
                "center": [0.0, 0.0],
            },
            {
                "id": "CENTER_BORE",
                "op": "cut",
                "plane": "front",
                "from_plane": True,
                "start_offset": round(hub_l + jaw_h + 1.0, 4),
                "depth": round(hub_l + jaw_h + 2.0, 4),
                "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(d1 * 0.5, 4)},
            },
        ]
        if keyway and lookup_key_fn is not None and 6.0 <= d1 <= 130.0:
            krow = lookup_key_fn(d1)
            kb, kt2 = float(krow["b"]), float(krow["t2"])
            if d1 * 0.5 + kt2 < r_od - 2.0:
                features.append({
                    "id": "HUB_KEYWAY",
                    "op": "cut",
                    "plane": "front",
                    "from_plane": True,
                    "start_offset": round(hub_l + jaw_h + 1.0, 4),
                    "depth": round(hub_l + jaw_h + 2.0, 4),
                    "profile": {
                        "type": "rect",
                        "x": round(-kb * 0.5, 4),
                        "y": round(d1 * 0.5 - 1.0, 4),
                        "w": kb,
                        "h": round(kt2 + 1.0, 4),
                    },
                })
                kw_meta = {"keyway_b_mm": kb, "keyway_t2_mm": kt2}
        set_d = 4.0 if od <= 35.0 else (5.0 if od <= 55.0 else 6.0)
        if hub_l >= set_d + 4.0:
            features.append({
                "id": "SET_SCREW",
                "op": "hole",
                "plane": "right",
                "start_offset": round(r_od + 1.0, 4),
                "depth": round(r_od - d1 * 0.5 + 2.0, 4),
                "diameter": set_d,
                "positions": [[0.0, round(hub_l * 0.5, 4)]],
            })
        al_density = 2.70e-6
        vol_hub = math.pi * (r_od ** 2 - (d1 * 0.5) ** 2) * hub_l
        vol_jaws = 3.0 * (48.0 / 360.0) * math.pi * (r_od ** 2 - r_jaw_in ** 2) * jaw_h
        mass_kg = round(max(vol_hub + vol_jaws, 1.0) * al_density, 5)
        rated_t = round(0.015 * (od ** 2.2) * 0.08, 1)
        sku = f"GB/T 5272-ML-D{od:g}xL{total_asm_l:g}-{d1:g}x{d2:g}"
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": f"GB5272_JawCoupling_D{int(round(od))}_d{int(round(d1))}",
            "manufacturing": {
                "material": "6061",
                "drawing_no": sku,
                "heat_treatment": "T6 (配 98A 聚氨酯梅花弹性体)",
                "surface_finish": "阳极氧化",
                "general_tolerance": "GB/T 5272 / DIN 740",
                "surface_roughness": "Ra1.6",
                "process": "CNC 车铣复合 (外购标准联轴器)",
            },
            "features": features,
        }
        return {
            "family": fam,
            "family_label": EXTENDED_COTS_FAMILIES[fam]["label"],
            "standard": "GB/T 5272 / DIN 740 (梅花形弹性联轴器)",
            "spec": f"D{od:g}-{d1:g}x{d2:g}",
            "sku": sku,
            "designation": f"梅花弹性联轴器半联轴器 Ø{od:g}×L{total_asm_l:g} 轴孔 Ø{d1:g}/Ø{d2:g} (配 98A 梅花垫, 额定扭矩 ~{rated_t:g} N·m)",
            "name": f"梅花弹性联轴器 Ø{od:g} ({d1:g}×{d2:g})",
            "is_purchased": True,
            "category": "外购传动件",
            "material": "6061-T6 / 45 钢 + 98A 聚氨酯弹性体",
            "grade": "ML 型",
            "heat_treatment": "T6",
            "surface_finish": "阳极氧化",
            "process": "外购标准件",
            "unit_mass_kg": mass_kg,
            "dimensions_mm": {
                "coupling_type": "jaw",
                "od_mm": od,
                "bore_d1_mm": d1,
                "bore_d2_mm": d2,
                "assembly_total_length_mm": total_asm_l,
                "hub_l_mm": hub_l,
                "jaw_h_mm": jaw_h,
                "half_total_length_mm": round(hub_l + jaw_h, 3),
                "jaw_count": 3,
                "spider_elastomer": "PU 98 Shore A",
                "rated_torque_nm": rated_t,
                "set_screw_m": f"M{int(set_d)}",
                **kw_meta,
            },
            "instruction_v2": instr,
        }

    raise ValueError(f"不支持的扩展标准件类别：{fam!r}")
