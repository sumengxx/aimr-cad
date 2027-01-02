# -*- coding: utf-8 -*-
"""Real COTS (Commercial Off-The-Shelf) GB/ISO Standard Parts Library & CAD Generator (v3.8.0).

Provides authoritative Chinese National Standard (GB/T) dimensional tables, ERP/BOM
procurement designations, accurate physical unit mass estimation, and valid Schema v2
3D modeling instructions for the 7 highest-frequency industrial purchased hardware families:

  1. `socket_head_cap_screw`  — GB/T 70.1-2008  内六角圆柱头螺钉 (M3–M20, 12.9级)
  2. `hex_bolt`               — GB/T 5782-2016  六角头螺栓 (M4–M24, 8.8级)
  3. `hex_nut`                — GB/T 6170-2015  I型六角螺母 (M3–M24, 8级)
  4. `flat_washer`            — GB/T 97.1-2002  平垫圈 A级 (M3–M24, 200HV)
  5. `parallel_key`           — GB/T 1096-2003  普通平键 A型/B型 (轴径 Ø6–130 mm)
  6. `rolling_bearing`        — GB/T 276-2013 深沟球轴承 & GB/T 297-2015 圆锥滚子轴承
  7. `shaft_circlip`          — GB/T 894-2017   轴用弹性挡圈 (Ø12–Ø80 mm)

Zero SolidWorks COM required for catalog lookup, fastener kit matching, mass calculation,
and Schema v2 instruction generation; generated instructions pass `schema.validate_instruction`
and `compiler.compile_plan` cleanly and can be built directly in SolidWorks 2024.
"""

from __future__ import annotations

import math
from typing import Any

try:
    from core import cots_transmission_parts as _cots_ext, standard_parts as std_parts
    from validation.dfm_audit import SKF_BEARING_MOUNTING_TABLE
except ImportError:
    from src.core import cots_transmission_parts as _cots_ext, standard_parts as std_parts
    from src.validation.dfm_audit import SKF_BEARING_MOUNTING_TABLE


_STEEL_DENSITY_KG_MM3 = 7.85e-6  # 7850 kg/m^3

# Standard commercial fastener lengths (mm)
STANDARD_BOLT_LENGTHS_MM: tuple[int, ...] = (
    6, 8, 10, 12, 16, 20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75, 80, 90, 100, 110, 120, 140, 160,
)

# 1. GB/T 70.1-2008 Socket Head Cap Screw (d, pitch, dk, k, s_hex, t_socket_min, default_L)
GB70_1_SHCS: dict[str, dict[str, float]] = {
    "M3":  {"d": 3.0,  "pitch": 0.50, "dk": 5.5,  "k": 3.0,  "s": 2.5,  "t": 1.3,  "default_l": 12.0},
    "M4":  {"d": 4.0,  "pitch": 0.70, "dk": 7.0,  "k": 4.0,  "s": 3.0,  "t": 2.0,  "default_l": 16.0},
    "M5":  {"d": 5.0,  "pitch": 0.80, "dk": 8.5,  "k": 5.0,  "s": 4.0,  "t": 2.5,  "default_l": 20.0},
    "M6":  {"d": 6.0,  "pitch": 1.00, "dk": 10.0, "k": 6.0,  "s": 5.0,  "t": 3.0,  "default_l": 20.0},
    "M8":  {"d": 8.0,  "pitch": 1.25, "dk": 13.0, "k": 8.0,  "s": 6.0,  "t": 4.0,  "default_l": 25.0},
    "M10": {"d": 10.0, "pitch": 1.50, "dk": 16.0, "k": 10.0, "s": 8.0,  "t": 5.0,  "default_l": 30.0},
    "M12": {"d": 12.0, "pitch": 1.75, "dk": 18.0, "k": 12.0, "s": 10.0, "t": 6.0,  "default_l": 35.0},
    "M14": {"d": 14.0, "pitch": 2.00, "dk": 21.0, "k": 14.0, "s": 12.0, "t": 7.0,  "default_l": 45.0},
    "M16": {"d": 16.0, "pitch": 2.00, "dk": 24.0, "k": 16.0, "s": 14.0, "t": 8.0,  "default_l": 50.0},
    "M20": {"d": 20.0, "pitch": 2.50, "dk": 30.0, "k": 20.0, "s": 17.0, "t": 10.0, "default_l": 60.0},
}

# 1b. DIN 7984 Low-Head Socket Head Cap Screw (d, pitch, dk, k_low, s_hex, t_socket_min, default_L)
DIN7984_LOW_HEAD_SHCS: dict[str, dict[str, float]] = {
    "M4":  {"d": 4.0,  "pitch": 0.70, "dk": 7.0,  "k": 2.8,  "s": 2.5, "t": 1.6, "default_l": 12.0},
    "M5":  {"d": 5.0,  "pitch": 0.80, "dk": 8.5,  "k": 3.5,  "s": 3.0, "t": 2.1, "default_l": 16.0},
    "M6":  {"d": 6.0,  "pitch": 1.00, "dk": 10.0, "k": 4.0,  "s": 4.0, "t": 2.5, "default_l": 16.0},
    "M8":  {"d": 8.0,  "pitch": 1.25, "dk": 13.0, "k": 5.0,  "s": 5.0, "t": 3.2, "default_l": 20.0},
    "M10": {"d": 10.0, "pitch": 1.50, "dk": 16.0, "k": 6.0,  "s": 7.0, "t": 3.8, "default_l": 25.0},
    "M12": {"d": 12.0, "pitch": 1.75, "dk": 18.0, "k": 7.0,  "s": 8.0, "t": 4.5, "default_l": 20.0},
    "M16": {"d": 16.0, "pitch": 2.00, "dk": 24.0, "k": 9.0,  "s": 12.0, "t": 6.0, "default_l": 35.0},
    "M20": {"d": 20.0, "pitch": 2.50, "dk": 30.0, "k": 11.0, "s": 14.0, "t": 7.5, "default_l": 45.0},
}

# 2. GB/T 5782-2016 / GB/T 5783 Hex Head Bolt (d, pitch, s_across_flats, e_across_corners, k_head_h, default_L)
GB5782_HEX_BOLT: dict[str, dict[str, float]] = {
    "M4":  {"d": 4.0,  "pitch": 0.70, "s": 7.0,  "e": 7.66,  "k": 2.8,  "default_l": 16.0},
    "M5":  {"d": 5.0,  "pitch": 0.80, "s": 8.0,  "e": 8.79,  "k": 3.5,  "default_l": 20.0},
    "M6":  {"d": 6.0,  "pitch": 1.00, "s": 10.0, "e": 11.05, "k": 4.0,  "default_l": 25.0},
    "M8":  {"d": 8.0,  "pitch": 1.25, "s": 13.0, "e": 14.38, "k": 5.3,  "default_l": 30.0},
    "M10": {"d": 10.0, "pitch": 1.50, "s": 16.0, "e": 17.77, "k": 6.4,  "default_l": 35.0},
    "M12": {"d": 12.0, "pitch": 1.75, "s": 18.0, "e": 20.03, "k": 7.5,  "default_l": 45.0},
    "M14": {"d": 14.0, "pitch": 2.00, "s": 21.0, "e": 23.36, "k": 8.8,  "default_l": 50.0},
    "M16": {"d": 16.0, "pitch": 2.00, "s": 24.0, "e": 26.75, "k": 10.0, "default_l": 55.0},
    "M20": {"d": 20.0, "pitch": 2.50, "s": 30.0, "e": 33.53, "k": 12.5, "default_l": 70.0},
    "M24": {"d": 24.0, "pitch": 3.00, "s": 36.0, "e": 39.98, "k": 15.0, "default_l": 80.0},
}

# 3. GB/T 6170-2015 Style 1 Hex Nut (d, pitch, s, e, m_height, bore_d1)
GB6170_HEX_NUT: dict[str, dict[str, float]] = {
    "M3":  {"d": 3.0,  "pitch": 0.50, "s": 5.5,  "e": 6.01,  "m": 2.4,  "d1": 2.5},
    "M4":  {"d": 4.0,  "pitch": 0.70, "s": 7.0,  "e": 7.66,  "m": 3.2,  "d1": 3.3},
    "M5":  {"d": 5.0,  "pitch": 0.80, "s": 8.0,  "e": 8.79,  "m": 4.7,  "d1": 4.2},
    "M6":  {"d": 6.0,  "pitch": 1.00, "s": 10.0, "e": 11.05, "m": 5.2,  "d1": 5.0},
    "M8":  {"d": 8.0,  "pitch": 1.25, "s": 13.0, "e": 14.38, "m": 6.8,  "d1": 6.8},
    "M10": {"d": 10.0, "pitch": 1.50, "s": 16.0, "e": 17.77, "m": 8.4,  "d1": 8.5},
    "M12": {"d": 12.0, "pitch": 1.75, "s": 18.0, "e": 20.03, "m": 10.8, "d1": 10.2},
    "M14": {"d": 14.0, "pitch": 2.00, "s": 21.0, "e": 23.36, "m": 12.8, "d1": 12.0},
    "M16": {"d": 16.0, "pitch": 2.00, "s": 24.0, "e": 26.75, "m": 14.8, "d1": 14.0},
    "M20": {"d": 20.0, "pitch": 2.50, "s": 30.0, "e": 33.53, "m": 18.0, "d1": 17.5},
    "M24": {"d": 24.0, "pitch": 3.00, "s": 36.0, "e": 39.98, "m": 21.5, "d1": 21.0},
}

# 4. GB/T 97.1-2002 Plain Washer Grade A (nominal, d1_inner, d2_outer, h_thick)
GB97_1_WASHER: dict[str, dict[str, float]] = {
    "M3":  {"d": 3.0,  "d1": 3.2,  "d2": 7.0,  "h": 0.5},
    "M4":  {"d": 4.0,  "pitch": 0.7, "d1": 4.3,  "d2": 9.0,  "h": 0.8},
    "M5":  {"d": 5.0,  "d1": 5.3,  "d2": 10.0, "h": 1.0},
    "M6":  {"d": 6.0,  "d1": 6.4,  "d2": 12.0, "h": 1.6},
    "M8":  {"d": 8.0,  "d1": 8.4,  "d2": 16.0, "h": 1.6},
    "M10": {"d": 10.0, "d1": 10.5, "d2": 20.0, "h": 2.0},
    "M12": {"d": 12.0, "d1": 13.0, "d2": 24.0, "h": 2.5},
    "M14": {"d": 14.0, "d1": 15.0, "d2": 28.0, "h": 2.5},
    "M16": {"d": 16.0, "d1": 17.0, "d2": 30.0, "h": 3.0},
    "M20": {"d": 20.0, "d1": 21.0, "d2": 37.0, "h": 3.0},
    "M24": {"d": 24.0, "d1": 25.0, "d2": 44.0, "h": 4.0},
}

# 5. GB/T 1096-2003 Parallel Key (d_min_excl, d_max_incl, b, h, t1_shaft, t2_hub, default_L)
GB1096_PARALLEL_KEYS: tuple[dict[str, float], ...] = (
    {"d_min": 6.0,  "d_max": 8.0,   "b": 2.0,  "h": 2.0,  "t1": 1.2,  "t2": 1.0, "default_l": 10.0},
    {"d_min": 8.0,  "d_max": 10.0,  "b": 3.0,  "h": 3.0,  "t1": 1.8,  "t2": 1.4, "default_l": 14.0},
    {"d_min": 10.0, "d_max": 12.0,  "b": 4.0,  "h": 4.0,  "t1": 2.5,  "t2": 1.8, "default_l": 18.0},
    {"d_min": 12.0, "d_max": 17.0,  "b": 5.0,  "h": 5.0,  "t1": 3.0,  "t2": 2.3, "default_l": 22.0},
    {"d_min": 17.0, "d_max": 22.0,  "b": 6.0,  "h": 6.0,  "t1": 3.5,  "t2": 2.8, "default_l": 28.0},
    {"d_min": 22.0, "d_max": 30.0,  "b": 8.0,  "h": 7.0,  "t1": 4.0,  "t2": 3.3, "default_l": 36.0},
    {"d_min": 30.0, "d_max": 38.0,  "b": 10.0, "h": 8.0,  "t1": 5.0,  "t2": 3.3, "default_l": 45.0},
    {"d_min": 38.0, "d_max": 44.0,  "b": 12.0, "h": 8.0,  "t1": 5.0,  "t2": 3.3, "default_l": 50.0},
    {"d_min": 44.0, "d_max": 50.0,  "b": 14.0, "h": 9.0,  "t1": 5.5,  "t2": 3.8, "default_l": 56.0},
    {"d_min": 50.0, "d_max": 58.0,  "b": 16.0, "h": 10.0, "t1": 6.0,  "t2": 4.3, "default_l": 63.0},
    {"d_min": 58.0, "d_max": 65.0,  "b": 18.0, "h": 11.0, "t1": 7.0,  "t2": 4.4, "default_l": 70.0},
    {"d_min": 65.0, "d_max": 75.0,  "b": 20.0, "h": 12.0, "t1": 7.5,  "t2": 4.9, "default_l": 80.0},
    {"d_min": 75.0, "d_max": 85.0,  "b": 22.0, "h": 14.0, "t1": 9.0,  "t2": 5.4, "default_l": 90.0},
    {"d_min": 85.0, "d_max": 95.0,  "b": 25.0, "h": 14.0, "t1": 9.0,  "t2": 5.4, "default_l": 100.0},
    {"d_min": 95.0, "d_max": 110.0, "b": 28.0, "h": 16.0, "t1": 10.0, "t2": 6.4, "default_l": 110.0},
    {"d_min": 110.0, "d_max": 130.0, "b": 32.0, "h": 18.0, "t1": 11.0, "t2": 7.4, "default_l": 125.0},
)

# 6. GB/T 894-2017 External Retaining Ring / Circlip for Shafts
# key = shaft_d_mm (str) -> (d1_shaft, d2_groove, m_groove_w, s_thick, d3_free_inner, outer_approx)
GB894_SHAFT_CIRCLIP: dict[str, dict[str, float]] = {
    "12": {"d1": 12.0, "d2": 11.5, "m": 1.10, "s": 1.0, "outer_d": 18.5},
    "15": {"d1": 15.0, "d2": 14.3, "m": 1.10, "s": 1.0, "outer_d": 22.0},
    "17": {"d1": 17.0, "d2": 16.2, "m": 1.10, "s": 1.0, "outer_d": 24.5},
    "20": {"d1": 20.0, "d2": 19.0, "m": 1.30, "s": 1.2, "outer_d": 28.0},
    "25": {"d1": 25.0, "d2": 23.9, "m": 1.30, "s": 1.2, "outer_d": 34.0},
    "30": {"d1": 30.0, "d2": 28.6, "m": 1.60, "s": 1.5, "outer_d": 40.0},
    "35": {"d1": 35.0, "d2": 33.0, "m": 1.60, "s": 1.5, "outer_d": 46.0},
    "40": {"d1": 40.0, "d2": 37.5, "m": 1.85, "s": 1.75, "outer_d": 52.0},
    "45": {"d1": 45.0, "d2": 42.5, "m": 1.85, "s": 1.75, "outer_d": 58.0},
    "50": {"d1": 50.0, "d2": 47.0, "m": 2.15, "s": 2.0, "outer_d": 64.0},
    "55": {"d1": 55.0, "d2": 52.0, "m": 2.15, "s": 2.0, "outer_d": 70.0},
    "60": {"d1": 60.0, "d2": 57.0, "m": 2.15, "s": 2.0, "outer_d": 76.0},
    "65": {"d1": 65.0, "d2": 62.0, "m": 2.65, "s": 2.5, "outer_d": 82.0},
    "70": {"d1": 70.0, "d2": 67.0, "m": 2.65, "s": 2.5, "outer_d": 88.0},
    "80": {"d1": 80.0, "d2": 76.5, "m": 2.65, "s": 2.5, "outer_d": 100.0},
}

COTS_FAMILIES: dict[str, dict[str, Any]] = {
    "socket_head_cap_screw": {
        "id": "socket_head_cap_screw",
        "label": "内六角圆柱头螺钉",
        "standard": "GB/T 70.1-2008",
        "default_spec": "M8",
        "default_length_mm": 25.0,
        "specs": list(GB70_1_SHCS.keys()),
        "has_length": True,
    },
    "hex_bolt": {
        "id": "hex_bolt",
        "label": "六角头螺栓",
        "standard": "GB/T 5782-2016",
        "default_spec": "M10",
        "default_length_mm": 35.0,
        "specs": list(GB5782_HEX_BOLT.keys()),
        "has_length": True,
    },
    "hex_nut": {
        "id": "hex_nut",
        "label": "I型六角螺母",
        "standard": "GB/T 6170-2015",
        "default_spec": "M10",
        "specs": list(GB6170_HEX_NUT.keys()),
        "has_length": False,
    },
    "flat_washer": {
        "id": "flat_washer",
        "label": "平垫圈 A级",
        "standard": "GB/T 97.1-2002",
        "default_spec": "M10",
        "specs": list(GB97_1_WASHER.keys()),
        "has_length": False,
    },
    "parallel_key": {
        "id": "parallel_key",
        "label": "普通平键 (A/B型)",
        "standard": "GB/T 1096-2003",
        "default_spec": "8x7",
        "default_length_mm": 36.0,
        "specs": [f"{int(r['b'])}x{int(r['h'])}" for r in GB1096_PARALLEL_KEYS],
        "has_length": True,
    },
    "rolling_bearing": {
        "id": "rolling_bearing",
        "label": "滚动轴承 (深沟球/圆锥滚子)",
        "standard": "GB/T 276 / GB/T 297",
        "default_spec": "6206",
        "specs": sorted(set(list(std_parts.BEARING_GB276.keys()) + list(SKF_BEARING_MOUNTING_TABLE.keys()))),
        "has_length": False,
    },
    "shaft_circlip": {
        "id": "shaft_circlip",
        "label": "轴用弹性挡圈",
        "standard": "GB/T 894-2017",
        "default_spec": "30",
        "specs": list(GB894_SHAFT_CIRCLIP.keys()),
        "has_length": False,
    },
    **_cots_ext.EXTENDED_COTS_FAMILIES,
}


def _regular_hex_polygon(across_flats_s: float) -> list[list[float]]:
    """Return 6-vertex regular hexagon polygon points (mm) for across-flats width `s`."""
    r_circ = float(across_flats_s) / math.sqrt(3.0)
    pts: list[list[float]] = []
    for k in range(6):
        ang = math.radians(k * 60.0)
        pts.append([round(r_circ * math.cos(ang), 4), round(r_circ * math.sin(ang), 4)])
    return pts


def _hex_area_mm2(across_flats_s: float) -> float:
    return (math.sqrt(3.0) / 2.0) * (float(across_flats_s) ** 2)


def _norm_metric_spec(spec: str) -> str:
    s = str(spec or "").strip().upper()
    if s.isdigit():
        s = f"M{s}"
    return s.split("X")[0].split("×")[0].strip()


def lookup_parallel_key_by_shaft(shaft_d_mm: float) -> dict[str, float]:
    """Select GB/T 1096 parallel key cross-section (b x h) & slot depths (t1, t2) by shaft diameter."""
    d = float(shaft_d_mm)
    for row in GB1096_PARALLEL_KEYS:
        if row["d_min"] < d <= row["d_max"] or (d == 6.0 and row["d_min"] == 6.0):
            return dict(row)
    raise ValueError(f"轴径 Ø{d:g} mm 超出 GB/T 1096 常用平键范围 (6–130 mm)")


def get_cots_catalog() -> dict[str, Any]:
    """Return full v3.8.0 COTS standard parts catalog metadata."""
    return {
        "engine_version": "3.8.0",
        "families": list(COTS_FAMILIES.values()),
        "standard_bolt_lengths_mm": list(STANDARD_BOLT_LENGTHS_MM),
        "tables": {
            "gb70_1_shcs": GB70_1_SHCS,
            "gb5782_hex_bolt": GB5782_HEX_BOLT,
            "gb6170_hex_nut": GB6170_HEX_NUT,
            "gb97_1_washer": GB97_1_WASHER,
            "gb1096_keys": list(GB1096_PARALLEL_KEYS),
            "gb894_circlips": GB894_SHAFT_CIRCLIP,
        },
    }


def generate_cots_part(
    family: str,
    spec: str,
    *,
    length_mm: float | None = None,
    grade: str | None = None,
    key_form: str = "A",
    shaft_d_mm: float | None = None,
    head_style: str = "standard",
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
) -> dict[str, Any]:
    """Generate authentic COTS GB/DIN standard & transmission part metadata, ERP SKU, unit mass & Schema v2 CAD."""
    fam = str(family or "").strip().lower()
    if fam not in COTS_FAMILIES:
        raise ValueError(f"不支持的标准件类别：{family!r}（可选：{', '.join(COTS_FAMILIES)}）")
    if fam in _cots_ext.EXTENDED_COTS_FAMILIES:
        return _cots_ext.generate_extended_cots_part(
            fam,
            spec,
            length_mm=length_mm,
            grade=grade,
            shaft_d_mm=shaft_d_mm,
            module_mm=module_mm,
            teeth=teeth,
            face_width_mm=face_width_mm,
            bore_d_mm=bore_d_mm,
            pressure_angle_deg=pressure_angle_deg,
            keyway=keyway,
            helix_angle_deg=helix_angle_deg,
            hand=hand,
            mate_teeth=mate_teeth,
            coupling_type=coupling_type,
            lookup_key_fn=lookup_parallel_key_by_shaft,
        )

    # 1. Socket Head Cap Screw (GB/T 70.1 or DIN 7984 Low-Head)
    if fam == "socket_head_cap_screw":
        m = _norm_metric_spec(spec)
        hs = str(head_style or "standard").strip().lower()
        is_low_head = hs in ("low", "low_head", "din7984", "din_7984")
        table = DIN7984_LOW_HEAD_SHCS if is_low_head else GB70_1_SHCS
        std_label = "DIN 7984" if is_low_head else "GB/T 70.1-2008"
        if m not in table:
            raise ValueError(f"{std_label} 不支持规格 {spec!r}（可选：{', '.join(table)}）")
        row = table[m]
        L = float(length_mm) if length_mm is not None else row["default_l"]
        if L < row["d"] or L > 300.0:
            raise ValueError(f"螺钉公称长度 L={L:g} mm 超出合理范围 [{row['d']:g}, 300]")
        gr = str(grade or ("8.8" if is_low_head else "12.9")).strip()
        sku = f"{'DIN 7984' if is_low_head else 'GB/T 70.1'}-{m}×{L:g}-{gr}"
        vol_head = math.pi * (row["dk"] * 0.5) ** 2 * row["k"] - _hex_area_mm2(row["s"]) * row["t"]
        vol_shank = math.pi * (row["d"] * 0.5) ** 2 * L * 0.94  # slight thread root factor
        mass_kg = round((vol_head + vol_shank) * _STEEL_DENSITY_KG_MM3, 5)
        name_prefix = "DIN7984_LowSHCS" if is_low_head else "GB70_1_SHCS"
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": f"{name_prefix}_{m}x{int(L) if L.is_integer() else L}",
            "manufacturing": {
                "material": "40Cr",
                "drawing_no": sku,
                "heat_treatment": f"性能等级 {gr} 级（调质）",
                "surface_finish": "氧化发黑",
                "general_tolerance": std_label,
                "surface_roughness": "外购标准件",
                "process": "外购标准件 (COTS)",
            },
            "features": [
                {
                    "id": "HEAD",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0.0,
                    "depth": row["k"],
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(row["dk"] * 0.5, 4)},
                },
                {
                    "id": "SHANK",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": row["k"],
                    "depth": L,
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(row["d"] * 0.5, 4)},
                },
                {
                    "id": "HEX_SOCKET",
                    "op": "cut",
                    "plane": "front",
                    "from_plane": True,
                    "start_offset": 0.0,
                    "reverse": True,
                    "depth": row["t"],
                    "profile": {"type": "polygon", "points": _regular_hex_polygon(row["s"])},
                },
            ],
        }
        return {
            "family": fam,
            "family_label": "薄圆柱头内六角螺钉" if is_low_head else COTS_FAMILIES[fam]["label"],
            "standard": std_label,
            "head_style": "din7984" if is_low_head else "standard",
            "spec": m,
            "sku": sku,
            "designation": f"螺钉 {'DIN 7984' if is_low_head else 'GB/T 70.1'} {m}×{L:g} ({gr}级)",
            "name": f"{'低头' if is_low_head else ''}内六角圆柱头螺钉 {m}×{L:g}",
            "is_purchased": True,
            "category": "外购标准件",
            "material": "SCM435 / 40Cr",
            "grade": gr,
            "heat_treatment": f"{gr}级调质",
            "surface_finish": "发黑防锈",
            "process": "外购标准件",
            "unit_mass_kg": mass_kg,
            "dimensions_mm": {**row, "L": L, "total_length": round(row["k"] + L, 2)},
            "instruction_v2": instr,
        }

    # 2. Hex Head Bolt (GB/T 5782)
    if fam == "hex_bolt":
        m = _norm_metric_spec(spec)
        if m not in GB5782_HEX_BOLT:
            raise ValueError(f"GB/T 5782 不支持规格 {spec!r}（可选：{', '.join(GB5782_HEX_BOLT)}）")
        row = GB5782_HEX_BOLT[m]
        L = float(length_mm) if length_mm is not None else row["default_l"]
        if L < row["d"] or L > 400.0:
            raise ValueError(f"螺栓公称长度 L={L:g} mm 超出合理范围 [{row['d']:g}, 400]")
        gr = str(grade or "8.8").strip()
        sku = f"GB/T 5782-{m}×{L:g}-{gr}"
        vol_head = _hex_area_mm2(row["s"]) * row["k"]
        vol_shank = math.pi * (row["d"] * 0.5) ** 2 * L * 0.95
        mass_kg = round((vol_head + vol_shank) * _STEEL_DENSITY_KG_MM3, 5)
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": f"GB5782_HexBolt_{m}x{int(L) if L.is_integer() else L}",
            "manufacturing": {
                "material": "45",
                "drawing_no": sku,
                "heat_treatment": f"性能等级 {gr} 级",
                "surface_finish": "镀蓝白锌",
                "general_tolerance": "GB/T 5782-2016",
                "surface_roughness": "外购标准件",
                "process": "外购标准件 (COTS)",
            },
            "features": [
                {
                    "id": "HEX_HEAD",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0.0,
                    "depth": row["k"],
                    "profile": {"type": "polygon", "points": _regular_hex_polygon(row["s"])},
                },
                {
                    "id": "SHANK",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": row["k"],
                    "depth": L,
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(row["d"] * 0.5, 4)},
                },
            ],
        }
        return {
            "family": fam,
            "family_label": COTS_FAMILIES[fam]["label"],
            "standard": "GB/T 5782-2016",
            "spec": m,
            "sku": sku,
            "designation": f"螺栓 GB/T 5782 {m}×{L:g} ({gr}级)",
            "name": f"六角头螺栓 {m}×{L:g}",
            "is_purchased": True,
            "category": "外购标准件",
            "material": "35CrMo / 45钢",
            "grade": gr,
            "heat_treatment": f"{gr}级调质",
            "surface_finish": "镀锌钝化",
            "process": "外购标准件",
            "unit_mass_kg": mass_kg,
            "dimensions_mm": {**row, "L": L, "total_length": round(row["k"] + L, 2)},
            "instruction_v2": instr,
        }

    # 3. Hex Nut Style 1 (GB/T 6170)
    if fam == "hex_nut":
        m = _norm_metric_spec(spec)
        if m not in GB6170_HEX_NUT:
            raise ValueError(f"GB/T 6170 不支持规格 {spec!r}（可选：{', '.join(GB6170_HEX_NUT)}）")
        row = GB6170_HEX_NUT[m]
        gr = str(grade or "8").strip()
        sku = f"GB/T 6170-{m}-{gr}"
        vol = (_hex_area_mm2(row["s"]) - math.pi * (row["d1"] * 0.5) ** 2) * row["m"]
        mass_kg = round(vol * _STEEL_DENSITY_KG_MM3, 5)
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": f"GB6170_HexNut_{m}",
            "manufacturing": {
                "material": "45",
                "drawing_no": sku,
                "heat_treatment": f"性能等级 {gr} 级",
                "surface_finish": "镀蓝白锌",
                "general_tolerance": "GB/T 6170-2015",
                "surface_roughness": "外购标准件",
                "process": "外购标准件 (COTS)",
            },
            "features": [
                {
                    "id": "HEX_BODY",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0.0,
                    "depth": row["m"],
                    "profile": {"type": "polygon", "points": _regular_hex_polygon(row["s"])},
                },
                {
                    "id": "THREAD_BORE",
                    "op": "hole",
                    "on": "HEX_BODY.top",
                    "type": "simple",
                    "diameter": row["d1"],
                    "through": True,
                    "positions": [[0.0, 0.0]],
                },
            ],
        }
        return {
            "family": fam,
            "family_label": COTS_FAMILIES[fam]["label"],
            "standard": "GB/T 6170-2015",
            "spec": m,
            "sku": sku,
            "designation": f"螺母 GB/T 6170 {m} ({gr}级)",
            "name": f"I型六角螺母 {m}",
            "is_purchased": True,
            "category": "外购标准件",
            "material": "35 / 45钢",
            "grade": gr,
            "heat_treatment": f"{gr}级",
            "surface_finish": "镀锌钝化",
            "process": "外购标准件",
            "unit_mass_kg": mass_kg,
            "dimensions_mm": dict(row),
            "instruction_v2": instr,
        }

    # 4. Flat Washer Grade A (GB/T 97.1)
    if fam == "flat_washer":
        m = _norm_metric_spec(spec)
        if m not in GB97_1_WASHER:
            raise ValueError(f"GB/T 97.1 不支持规格 {spec!r}（可选：{', '.join(GB97_1_WASHER)}）")
        row = GB97_1_WASHER[m]
        gr = str(grade or "200HV").strip()
        nom_int = int(row["d"])
        sku = f"GB/T 97.1-{nom_int}-{gr}"
        vol = math.pi * ((row["d2"] * 0.5) ** 2 - (row["d1"] * 0.5) ** 2) * row["h"]
        mass_kg = round(vol * _STEEL_DENSITY_KG_MM3, 5)
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": f"GB97_1_Washer_{nom_int}",
            "manufacturing": {
                "material": "Q235",
                "drawing_no": sku,
                "heat_treatment": gr,
                "surface_finish": "镀蓝白锌",
                "general_tolerance": "GB/T 97.1-2002",
                "surface_roughness": "外购标准件",
                "process": "外购标准件 (COTS)",
            },
            "features": [
                {
                    "id": "RING",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0.0,
                    "depth": row["h"],
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(row["d2"] * 0.5, 4)},
                },
                {
                    "id": "BORE",
                    "op": "hole",
                    "on": "RING.top",
                    "type": "simple",
                    "diameter": row["d1"],
                    "through": True,
                    "positions": [[0.0, 0.0]],
                },
            ],
        }
        return {
            "family": fam,
            "family_label": COTS_FAMILIES[fam]["label"],
            "standard": "GB/T 97.1-2002",
            "spec": m,
            "sku": sku,
            "designation": f"垫圈 GB/T 97.1 {nom_int} ({gr})",
            "name": f"平垫圈 A级 Ø{nom_int}",
            "is_purchased": True,
            "category": "外购标准件",
            "material": "Q235 / 45钢",
            "grade": gr,
            "heat_treatment": gr,
            "surface_finish": "镀锌钝化",
            "process": "外购标准件",
            "unit_mass_kg": mass_kg,
            "dimensions_mm": {"d": row["d"], "d1": row["d1"], "d2": row["d2"], "h": row["h"]},
            "instruction_v2": instr,
        }

    # 5. Parallel Key (GB/T 1096)
    if fam == "parallel_key":
        if shaft_d_mm is not None:
            row = lookup_parallel_key_by_shaft(shaft_d_mm)
        else:
            s_clean = str(spec or "").strip().lower().replace("×", "x").replace("*", "x")
            matched = [r for r in GB1096_PARALLEL_KEYS if f"{int(r['b'])}x{int(r['h'])}" == s_clean]
            if not matched:
                raise ValueError(f"GB/T 1096 不支持平键规格 {spec!r}（例如 8x7, 10x8, 16x10 或传入 shaft_d_mm）")
            row = dict(matched[0])
        b, h = row["b"], row["h"]
        L = float(length_mm) if length_mm is not None else row["default_l"]
        if L <= b or L > 400.0:
            raise ValueError(f"平键长度 L={L:g} mm 必须大于键宽 b={b:g} mm 且 ≤ 400 mm")
        form = "B" if str(key_form or "A").strip().upper() == "B" else "A"
        sku = f"GB/T 1096 键 {form}{int(b)}×{int(h)}×{int(L) if L.is_integer() else L}"
        if form == "A":
            # Rounded ends: stadium area = (L - b)*b + pi*(b/2)^2
            area = (L - b) * b + math.pi * (b * 0.5) ** 2
            r_end = b * 0.5
            straight = (L - b) * 0.5
            profile = {
                "type": "path",
                "start": [-straight, -r_end],
                "segments": [
                    {"type": "line", "to": [straight, -r_end]},
                    {"type": "arc", "center": [straight, 0.0], "to": [straight, r_end], "clockwise": False},
                    {"type": "line", "to": [-straight, r_end]},
                    {"type": "arc", "center": [-straight, 0.0], "to": [-straight, -r_end], "clockwise": False},
                ],
            }
        else:
            area = L * b
            profile = {"type": "rect", "x": round(-L * 0.5, 4), "y": round(-b * 0.5, 4), "w": L, "h": b}
        mass_kg = round(area * h * _STEEL_DENSITY_KG_MM3, 5)
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": f"GB1096_Key_{form}_{int(b)}x{int(h)}x{int(L) if L.is_integer() else L}",
            "manufacturing": {
                "material": "45",
                "drawing_no": sku,
                "heat_treatment": "45钢抗拉强度 ≥ 600 MPa",
                "surface_finish": "本色防锈油",
                "general_tolerance": "GB/T 1096-2003 (h9/h11)",
                "surface_roughness": "Ra 1.6",
                "process": "外购标准件 (COTS)",
            },
            "features": [
                {
                    "id": "KEY_BODY",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0.0,
                    "depth": h,
                    "profile": profile,
                },
            ],
        }
        return {
            "family": fam,
            "family_label": COTS_FAMILIES[fam]["label"],
            "standard": "GB/T 1096-2003",
            "spec": f"{int(b)}x{int(h)}",
            "sku": sku,
            "designation": sku,
            "name": f"普通平键 {form}型 {int(b)}×{int(h)}×{L:g}",
            "is_purchased": True,
            "category": "外购标准件",
            "material": "45 钢",
            "grade": f"{form}型",
            "heat_treatment": "调质/冷拉精制",
            "surface_finish": "防锈油",
            "process": "外购标准件",
            "unit_mass_kg": mass_kg,
            "dimensions_mm": {**row, "L": L, "form": form},
            "instruction_v2": instr,
        }

    # 6. Rolling Bearing (GB/T 276 Deep Groove & GB/T 297 Tapered Roller)
    if fam == "rolling_bearing":
        code = str(spec or "").strip().upper()
        skf = SKF_BEARING_MOUNTING_TABLE.get(code)
        if skf is not None:
            d, D, B = float(skf["d_mm"]), float(skf["D_mm"]), float(skf["B_mm"])
            std_name = "GB/T 297-2015" if code.startswith("30") else "GB/T 276-2013"
            btype = skf["type"]
            fit_meta = {
                "rs_min_mm": skf["rs_min_mm"],
                "ra_max_mm": skf["ra_max_mm"],
                "shoulder_d_min_mm": skf["shoulder_d_min_mm"],
                "shoulder_d_max_mm": skf["shoulder_d_max_mm"],
                "shaft_fit": skf["shaft_fit"],
                "housing_fit": skf["housing_fit"],
            }
        elif code in std_parts.BEARING_GB276:
            d, D, B = std_parts.BEARING_GB276[code]
            std_name = "GB/T 276-2013"
            btype = "深沟球轴承 (GB/T 276)"
            fit_meta = {"shaft_fit": "k5 / k6", "housing_fit": "H7"}
        else:
            raise ValueError(f"未在 GB/T 276 / GB/T 297 库中查到轴承型号 {spec!r}")
        sku = f"{std_name.split('-')[0]} {code}"
        # Realistic fill factor ~0.72 for bearing rings + rolling elements (GCr15 steel)
        vol = math.pi * ((D * 0.5) ** 2 - (d * 0.5) ** 2) * B * 0.72
        mass_kg = round(vol * _STEEL_DENSITY_KG_MM3, 4)
        # Multi-ring envelope (outer ring + inner ring + recessed seal/raceway groove)
        radial_span = (D - d) * 0.5
        r_in_ring_out = round(d * 0.5 + radial_span * 0.30, 3)
        r_out_ring_in = round(D * 0.5 - radial_span * 0.30, 3)
        recess_d = round(min(2.0, B * 0.14), 3)
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": f"Bearing_{code}_{int(d)}x{int(D)}x{B:g}",
            "manufacturing": {
                "material": "40Cr",
                "drawing_no": sku,
                "heat_treatment": "GCr15 整体淬火 HRC60~65",
                "surface_finish": "精密磨削防锈",
                "general_tolerance": std_name,
                "surface_roughness": "外购标准件",
                "process": "外购标准件 (COTS)",
            },
            "features": [
                {
                    "id": "OUTER_ENVELOPE",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0.0,
                    "depth": B,
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(D * 0.5, 4)},
                },
                {
                    "id": "BORE",
                    "op": "hole",
                    "on": "OUTER_ENVELOPE.top",
                    "type": "simple",
                    "diameter": d,
                    "through": True,
                    "positions": [[0.0, 0.0]],
                },
                {
                    "id": "RACE_RECESS_TOP",
                    "op": "cut",
                    "on": "OUTER_ENVELOPE.top",
                    "depth": recess_d,
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": r_out_ring_in},
                },
                {
                    "id": "INNER_RING_TOP",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": round(B - recess_d, 4),
                    "depth": recess_d,
                    "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": r_in_ring_out},
                },
            ],
        }
        return {
            "family": fam,
            "family_label": COTS_FAMILIES[fam]["label"],
            "standard": std_name,
            "spec": code,
            "sku": sku,
            "designation": f"{btype} {code} ({d:g}×{D:g}×{B:g})",
            "name": f"滚动轴承 {code}",
            "is_purchased": True,
            "category": "外购标准件",
            "material": "GCr15 轴承钢",
            "grade": "P0 / P6",
            "heat_treatment": "淬火 HRC61~65",
            "surface_finish": "精磨涂油封装",
            "process": "外购标准件",
            "unit_mass_kg": mass_kg,
            "dimensions_mm": {"d": d, "D": D, "B": B, **fit_meta},
            "instruction_v2": instr,
        }

    # 7. Shaft Circlip (GB/T 894)
    key_str = str(spec or "").strip().replace("Ø", "").replace("d", "").replace("D", "")
    if key_str.endswith(".0"):
        key_str = key_str[:-2]
    if key_str not in GB894_SHAFT_CIRCLIP:
        raise ValueError(f"GB/T 894 不支持轴径规格 {spec!r}（可选：{', '.join(GB894_SHAFT_CIRCLIP)}）")
    row = GB894_SHAFT_CIRCLIP[key_str]
    sku = f"GB/T 894-{key_str}"
    vol = math.pi * ((row["outer_d"] * 0.5) ** 2 - (row["d2"] * 0.5) ** 2) * row["s"] * 0.88
    mass_kg = round(vol * _STEEL_DENSITY_KG_MM3, 5)
    gap_w = round(max(1.5, row["d1"] * 0.12), 2)
    instr = {
        "version": "2.0",
        "unit": "mm",
        "name": f"GB894_ShaftCirclip_d{key_str}",
        "manufacturing": {
            "material": "45",
            "drawing_no": sku,
            "heat_treatment": "65Mn 弹簧钢淬火回火 HRC44~51",
            "surface_finish": "氧化发黑",
            "general_tolerance": "GB/T 894-2017",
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
                "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(row["outer_d"] * 0.5, 4)},
            },
            {
                "id": "INNER_BORE",
                "op": "hole",
                "on": "RING.top",
                "type": "simple",
                "diameter": row["d2"],
                "through": True,
                "positions": [[0.0, 0.0]],
            },
            {
                "id": "OPEN_SLOT",
                "op": "cut",
                "on": "RING.top",
                "through": True,
                "profile": {"type": "rect", "x": round(-gap_w * 0.5, 4), "y": round(row["d2"] * 0.4, 4), "w": gap_w, "h": round(row["outer_d"] * 0.5, 4)},
            },
        ],
    }
    return {
        "family": fam,
        "family_label": COTS_FAMILIES[fam]["label"],
        "standard": "GB/T 894-2017",
        "spec": key_str,
        "sku": sku,
        "designation": f"挡圈 GB/T 894 {key_str} (槽径 Ø{row['d2']:g} × 槽宽 {row['m']:g})",
        "name": f"轴用弹性挡圈 Ø{key_str}",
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


def match_fastener_kit(
    spec: str,
    *,
    grip_mm: float,
    bolt_family: str = "socket_head_cap_screw",
    include_nut: bool = True,
    washer_count: int = 2,
    qty_sets: int = 1,
) -> dict[str, Any]:
    """Recommend exact commercial bolt length + matched GB nut & washers for a clamped joint."""
    m = _norm_metric_spec(spec)
    if m not in GB6170_HEX_NUT or m not in GB97_1_WASHER:
        raise ValueError(f"暂不支持规格 {spec!r} 的紧固件套装配对")
    grip = float(grip_mm)
    if grip <= 0.0 or grip > 250.0:
        raise ValueError("被连接件总夹紧厚度 grip_mm 须在 (0, 250] mm 内")
    sets = max(1, int(qty_sets))
    w_cnt = max(0, min(2, int(washer_count)))

    nut_row = GB6170_HEX_NUT[m]
    w_row = GB97_1_WASHER[m]
    pitch = nut_row["pitch"]
    # Standard engineering rule: L >= grip + w_cnt*h + (m_nut + 2.5*P if through-nut else 1.5*d)
    min_len = grip + w_cnt * w_row["h"] + ((nut_row["m"] + 2.5 * pitch) if include_nut else (1.5 * nut_row["d"]))
    chosen_l = next((float(L) for L in STANDARD_BOLT_LENGTHS_MM if float(L) >= min_len - 1e-6), float(STANDARD_BOLT_LENGTHS_MM[-1]))

    bfam = "hex_bolt" if str(bolt_family).strip().lower() == "hex_bolt" else "socket_head_cap_screw"
    bolt = generate_cots_part(bfam, m, length_mm=chosen_l)
    items: list[dict[str, Any]] = [
        {**{k: v for k, v in bolt.items() if k != "instruction_v2"}, "qty": sets, "subtotal_mass_kg": round(bolt["unit_mass_kg"] * sets, 5)}
    ]
    if include_nut:
        nut = generate_cots_part("hex_nut", m)
        items.append({**{k: v for k, v in nut.items() if k != "instruction_v2"}, "qty": sets, "subtotal_mass_kg": round(nut["unit_mass_kg"] * sets, 5)})
    if w_cnt > 0:
        washer = generate_cots_part("flat_washer", m)
        w_qty = sets * w_cnt
        items.append({**{k: v for k, v in washer.items() if k != "instruction_v2"}, "qty": w_qty, "subtotal_mass_kg": round(washer["unit_mass_kg"] * w_qty, 5)})

    total_mass = round(sum(it["subtotal_mass_kg"] for it in items), 5)
    return {
        "spec": m,
        "grip_mm": grip,
        "min_required_bolt_length_mm": round(min_len, 2),
        "selected_bolt_length_mm": chosen_l,
        "include_nut": bool(include_nut),
        "washer_count_per_set": w_cnt,
        "qty_sets": sets,
        "total_mass_kg": total_mass,
        "bom_items": items,
    }
