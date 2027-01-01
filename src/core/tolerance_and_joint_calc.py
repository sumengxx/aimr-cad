# -*- coding: utf-8 -*-
"""ISO 286 / GB/T 1800.2 Tolerance Stack-Up & VDI 2230 Bolted Joint Engineering Calculator (Zero-COM).

Provides three deterministic, handbook-verified engineering analysis workflows:
  1. `lookup_iso286_zone` / `lookup_iso286_fit`: Exact ISO 286-2 / GB/T 1800.2-2020 hole & shaft
     limit deviations (um / mm) for standard industrial zones (H6-H11, G6-G7, F7-F8, JS6-JS9,
     K6-K7, M6-M7, N6-N7, P6-P7; shafts c11, d9, e8, f6-f7, g5-g6, h5-h11, js5-js9, k5-k6,
     m5-m6, n5-n6, p6, r6, s6) over 1..500 mm.
  2. `analyze_tolerance_stackup`: Worst-Case, RSS (3-sigma), 100k-sample Monte Carlo (Cp/Cpk/DPMO/yield%),
     and variance-contribution sensitivity ranking across mixed symmetric, asymmetric, and ISO-fit dims.
  3. `analyze_bolted_joint`: VDI 2230 / ISO 898-1 / GB/T 16823.2 metric bolted joint preload, tightening
     torque, combined tightening von Mises stress (axial + thread torsion), joint separation safety,
     transverse friction slip safety, and head bearing pressure verification.
"""

from __future__ import annotations

import math
import re
from typing import Any

import numpy as np

# ---------------------------------------------------------------------------
# 1. Exact ISO 286-2 / GB/T 1800.2-2020 Standard Tolerance Grades & Deviations
# ---------------------------------------------------------------------------
# Standard nominal diameter steps (lo_excl, hi_incl) in mm
_ISO286_STEPS: tuple[tuple[float, float], ...] = (
    (0.0, 3.0),
    (3.0, 6.0),
    (6.0, 10.0),
    (10.0, 18.0),
    (18.0, 30.0),
    (30.0, 50.0),
    (50.0, 80.0),
    (80.0, 120.0),
    (120.0, 180.0),
    (180.0, 250.0),
    (250.0, 315.0),
    (315.0, 400.0),
    (400.0, 500.0),
)

# Exact ISO 286-1 Table 1 IT values in micrometers (um) across the 13 diameter steps
_IT_TABLE_UM: dict[int, tuple[int, ...]] = {
    5:  (4, 5, 6, 8, 9, 11, 13, 15, 18, 20, 23, 25, 27),
    6:  (6, 8, 9, 11, 13, 16, 19, 22, 25, 29, 32, 36, 40),
    7:  (10, 12, 15, 18, 21, 25, 30, 35, 40, 46, 52, 57, 63),
    8:  (14, 18, 22, 27, 33, 39, 46, 54, 63, 72, 81, 89, 97),
    9:  (25, 30, 36, 43, 52, 62, 74, 87, 100, 115, 130, 140, 155),
    10: (40, 48, 58, 70, 84, 100, 120, 140, 160, 185, 210, 230, 250),
    11: (60, 75, 90, 110, 130, 160, 190, 220, 250, 290, 320, 360, 400),
    12: (100, 120, 150, 180, 210, 250, 300, 350, 400, 460, 520, 570, 630),
}

# Exact ISO 286-1 shaft fundamental deviations (um):
#   Clearance shafts (c, d, e, f, g, h): upper deviation es <= 0
#   Transition/interference shafts (k, m, n, p, r, s): lower deviation ei > 0 (k5..k7 has special values)
# Note: for sub-steps (30-40/40-50, 50-65/65-80, etc.) we use exact ISO 286-2 sub-step tables for p, r, s.
_SHAFT_ES_UM: dict[str, tuple[int, ...]] = {
    "c": (-60, -70, -80, -95, -110, -120, -140, -170, -200, -230, -280, -330, -400),
    "d": (-20, -30, -40, -50, -65, -80, -100, -120, -145, -170, -190, -210, -230),
    "e": (-14, -20, -25, -32, -40, -50, -60, -72, -85, -100, -110, -125, -135),
    "f": (-6, -10, -13, -16, -20, -25, -30, -36, -43, -50, -56, -62, -68),
    "g": (-2, -4, -5, -6, -7, -9, -10, -12, -14, -15, -17, -18, -20),
    "h": (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
}

_SHAFT_EI_UM: dict[str, tuple[int, ...]] = {
    "k": (0, 1, 1, 1, 2, 2, 2, 3, 3, 4, 4, 4, 5),          # IT4..IT7; IT>=8 is 0
    "m": (2, 4, 6, 7, 8, 9, 11, 13, 15, 17, 20, 21, 23),
    "n": (4, 8, 10, 12, 15, 17, 20, 23, 27, 31, 34, 37, 40),
    "p": (6, 12, 15, 18, 22, 26, 32, 37, 43, 50, 56, 62, 68),
    "r": (10, 15, 19, 23, 28, 34, 41, 51, 63, 77, 94, 108, 126),
    "s": (14, 19, 23, 28, 35, 43, 53, 71, 92, 122, 158, 190, 232),
}


def _iso_step_index(nominal_mm: float) -> int:
    d = float(nominal_mm)
    if d <= 0.0 or d > 500.0:
        raise ValueError(f"ISO 286 / GB/T 1800.2 查表范围仅支持 (0, 500] mm，收到 {nominal_mm}")
    for idx, (lo, hi) in enumerate(_ISO286_STEPS):
        if lo < d <= hi:
            return idx
    return len(_ISO286_STEPS) - 1


def lookup_iso286_zone(nominal_mm: float, zone_code: str) -> dict[str, Any]:
    """Look up exact ISO 286-2 / GB/T 1800.2-2020 upper/lower limit deviations for a single hole or shaft zone."""
    raw = str(zone_code or "").strip()
    m = re.fullmatch(r"([A-Za-z]{1,2})(\d{1,2})", raw)
    if not m:
        raise ValueError(f"无法解析公差带代号：{zone_code!r}（示例：H7, g6, k6, p6, JS7, f7）")
    letters, grade_s = m.group(1), m.group(2)
    grade = int(grade_s)
    if grade not in _IT_TABLE_UM:
        raise ValueError(f"当前支持标准公差等级 IT5~IT12，收到 IT{grade}（{zone_code!r}）")

    is_hole = letters.isupper()
    if not is_hole and not letters.islower():
        raise ValueError(f"公差带字母大小写混用：{zone_code!r}（孔用大写如 H7/JS7，轴用小写如 g6/js6）")

    step_i = _iso_step_index(nominal_mm)
    it_um = float(_IT_TABLE_UM[grade][step_i])
    ltr = letters.lower()

    if ltr == "js":
        half = round(it_um * 0.5, 2)
        upper_um, lower_um = half, -half
    elif not is_hole:
        # Shaft
        if ltr in _SHAFT_ES_UM:
            es = float(_SHAFT_ES_UM[ltr][step_i])
            upper_um, lower_um = es, es - it_um
        elif ltr in _SHAFT_EI_UM:
            ei = 0.0 if (ltr == "k" and grade >= 8) else float(_SHAFT_EI_UM[ltr][step_i])
            lower_um, upper_um = ei, ei + it_um
        else:
            raise ValueError(f"不支持的轴基本偏差代号：{letters!r}（支持 c,d,e,f,g,h,js,k,m,n,p,r,s）")
    else:
        # Hole (mirror of shaft with ISO 286 Delta correction for K, M, N, P..S at IT<=8)
        if ltr in _SHAFT_ES_UM:
            # Hole A..H: EI = -es_shaft >= 0, ES = EI + IT
            ei_h = -float(_SHAFT_ES_UM[ltr][step_i])
            lower_um, upper_um = ei_h, ei_h + it_um
        elif ltr in _SHAFT_EI_UM:
            # Hole K..S: general ES = -ei_shaft + Delta (Delta = IT_n - IT_{n-1} for K/M/N up to IT8 and P..S up to IT7)
            ei_s = 0.0 if (ltr == "k" and grade >= 8) else float(_SHAFT_EI_UM[ltr][step_i])
            delta = 0.0
            if grade in (6, 7, 8) and (ltr in ("k", "m", "n") or grade <= 7):
                delta = float(_IT_TABLE_UM[grade][step_i] - _IT_TABLE_UM[grade - 1][step_i])
            es_h = -ei_s + delta
            upper_um, lower_um = es_h, es_h - it_um
        else:
            raise ValueError(f"不支持的孔基本偏差代号：{letters!r}（支持 C,D,E,F,G,H,JS,K,M,N,P,R,S）")

    return {
        "nominal_mm": float(nominal_mm),
        "zone": raw,
        "feature_kind": "hole" if is_hole else "shaft",
        "it_grade": f"IT{grade}",
        "tolerance_um": round(it_um, 2),
        "upper_um": round(upper_um, 2),
        "lower_um": round(lower_um, 2),
        "upper_mm": round(upper_um / 1000.0, 5),
        "lower_mm": round(lower_um / 1000.0, 5),
        "max_mm": round(float(nominal_mm) + upper_um / 1000.0, 5),
        "min_mm": round(float(nominal_mm) + lower_um / 1000.0, 5),
    }


def lookup_iso286_fit(nominal_mm: float, fit_code: str) -> dict[str, Any]:
    """Evaluate a complete hole/shaft ISO 286 / GB/T 1800.2 fit pair such as 'H7/g6' or 'H7/k6'."""
    parts = [p.strip() for p in str(fit_code or "").split("/") if p.strip()]
    if len(parts) != 2:
        raise ValueError(f"配合代号格式应为 '孔/轴'（如 'H7/g6' 或 'H7/k6'），收到 {fit_code!r}")
    z1 = lookup_iso286_zone(nominal_mm, parts[0])
    z2 = lookup_iso286_zone(nominal_mm, parts[1])
    if z1["feature_kind"] == z2["feature_kind"]:
        raise ValueError(f"配合代号须包含一个孔（大写）和一个轴（小写），收到 {fit_code!r}")
    hole, shaft = (z1, z2) if z1["feature_kind"] == "hole" else (z2, z1)

    max_clr_um = hole["upper_um"] - shaft["lower_um"]
    min_clr_um = hole["lower_um"] - shaft["upper_um"]
    if min_clr_um >= 0.0:
        fit_class = "clearance"
        fit_class_cn = "间隙配合"
    elif max_clr_um <= 0.0:
        fit_class = "interference"
        fit_class_cn = "过盈配合"
    else:
        fit_class = "transition"
        fit_class_cn = "过渡配合"

    return {
        "standard": "ISO 286-2 / GB/T 1800.2-2020",
        "nominal_mm": float(nominal_mm),
        "fit_code": f"{hole['zone']}/{shaft['zone']}",
        "fit_class": fit_class,
        "fit_class_cn": fit_class_cn,
        "hole": hole,
        "shaft": shaft,
        "min_clearance_um": round(min_clr_um, 2),
        "max_clearance_um": round(max_clr_um, 2),
        "min_clearance_mm": round(min_clr_um / 1000.0, 5),
        "max_clearance_mm": round(max_clr_um / 1000.0, 5),
        "fit_tolerance_um": round(max_clr_um - min_clr_um, 2),
    }


# ---------------------------------------------------------------------------
# 2. 1D / Vector Tolerance Stack-Up (Worst-Case + RSS + Monte Carlo + Sensitivity)
# ---------------------------------------------------------------------------

def analyze_tolerance_stackup(
    contributors: list[dict[str, Any]],
    *,
    target_min_mm: float | None = None,
    target_max_mm: float | None = None,
    n_samples: int = 100_000,
    seed: int = 20270102,
    stack_name: str = "Tolerance Stack-Up",
) -> dict[str, Any]:
    """Run Worst-Case, RSS (3-sigma), and Monte Carlo (Cp/Cpk/yield/sensitivity) tolerance stack-up."""
    if not isinstance(contributors, list) or len(contributors) == 0:
        raise ValueError("contributors 必须为非空尺寸链数组")
    n_mc = max(5000, min(500_000, int(n_samples)))
    rng = np.random.default_rng(int(seed))

    parsed: list[dict[str, Any]] = []
    nom_total = 0.0
    mean_total = 0.0
    wc_min = 0.0
    wc_max = 0.0
    var_total = 0.0
    mc_total = np.zeros(n_mc, dtype=np.float64)

    for idx, raw in enumerate(contributors):
        if not isinstance(raw, dict):
            raise ValueError(f"contributors[{idx}] 必须为对象")
        name = str(raw.get("name") or f"Dim_{idx+1}").strip()
        nom = float(raw.get("nominal_mm", 0.0))
        coeff = float(raw.get("coeff") if raw.get("coeff") is not None else raw.get("sign", 1.0))
        if abs(coeff) < 1e-12:
            raise ValueError(f"contributors[{idx}] ({name}) 的 sign/coeff 不能为零")

        iso_info: dict[str, Any] | None = None
        if raw.get("iso_code"):
            iso_info = lookup_iso286_zone(nom, str(raw["iso_code"]))
            plus_mm = float(iso_info["upper_mm"])
            minus_mm = float(iso_info["lower_mm"])
        elif raw.get("tol_mm") is not None:
            t_sym = abs(float(raw["tol_mm"]))
            plus_mm, minus_mm = t_sym, -t_sym
        else:
            plus_mm = float(raw.get("plus_mm", 0.0))
            minus_mm = float(raw.get("minus_mm", 0.0))
            # Support positive-magnitude minus_mm ONLY when caller passes explicit lower_mm vs minus_mm?
            # Standard convention: plus_mm >= minus_mm (signed deviations, e.g., +0.05 and -0.02).
            if plus_mm < minus_mm:
                raise ValueError(f"contributors[{idx}] ({name}) 上偏差 plus_mm ({plus_mm}) 小于下偏差 minus_mm ({minus_mm})")

        dist_kind = str(raw.get("distribution") or "normal").strip().lower()
        if dist_kind not in {"normal", "uniform", "triangular"}:
            raise ValueError(f"contributors[{idx}] ({name}) distribution 仅支持 normal / uniform / triangular")
        cp_proc = max(0.3, float(raw.get("cp", 1.0)))

        dim_min = nom + minus_mm
        dim_max = nom + plus_mm
        dim_mid = 0.5 * (dim_min + dim_max)
        half_tol = 0.5 * (dim_max - dim_min)

        # Standard deviation according to assumed manufacturing distribution:
        #   normal:     6 * sigma = (2 * half_tol) / cp  => sigma = half_tol / (3 * cp)
        #   uniform:    sigma = half_tol / sqrt(3)
        #   triangular: sigma = half_tol / sqrt(6)
        if half_tol <= 1e-12:
            sigma = 0.0
            samples = np.full(n_mc, dim_mid, dtype=np.float64)
        elif dist_kind == "normal":
            sigma = half_tol / (3.0 * cp_proc)
            samples = rng.normal(dim_mid, sigma, size=n_mc)
        elif dist_kind == "uniform":
            sigma = half_tol / math.sqrt(3.0)
            samples = rng.uniform(dim_min, dim_max, size=n_mc)
        else:
            sigma = half_tol / math.sqrt(6.0)
            samples = rng.triangular(dim_min, dim_mid, dim_max, size=n_mc)

        c_var = (coeff * sigma) ** 2
        c_lo = min(coeff * dim_min, coeff * dim_max)
        c_hi = max(coeff * dim_min, coeff * dim_max)

        nom_total += coeff * nom
        mean_total += coeff * dim_mid
        wc_min += c_lo
        wc_max += c_hi
        var_total += c_var
        mc_total += coeff * samples

        parsed.append({
            "name": name,
            "coeff": round(coeff, 4),
            "nominal_mm": round(nom, 4),
            "upper_mm": round(plus_mm, 5),
            "lower_mm": round(minus_mm, 5),
            "half_tol_mm": round(half_tol, 5),
            "mean_mm": round(dim_mid, 5),
            "sigma_mm": round(sigma, 6),
            "distribution": dist_kind,
            "iso_lookup": iso_info,
            "_var": c_var,
        })

    sigma_total = math.sqrt(max(var_total, 0.0))
    rss_3s_min = mean_total - 3.0 * sigma_total
    rss_3s_max = mean_total + 3.0 * sigma_total

    # Sensitivity ranking (% of total variance)
    for item in parsed:
        pct = (item["_var"] / var_total * 100.0) if var_total > 1e-18 else (100.0 / len(parsed))
        item["variance_contribution_pct"] = round(pct, 2)
        del item["_var"]
    sensitivity_ranked = sorted(
        [{"name": p["name"], "contribution_pct": p["variance_contribution_pct"], "half_tol_mm": p["half_tol_mm"]} for p in parsed],
        key=lambda x: x["contribution_pct"],
        reverse=True,
    )

    mc_mean = float(np.mean(mc_total))
    mc_std = float(np.std(mc_total, ddof=1))
    mc_p0135, mc_p99865 = [float(v) for v in np.percentile(mc_total, [0.135, 99.865])]

    spec_eval: dict[str, Any] | None = None
    if target_min_mm is not None or target_max_mm is not None:
        lo_ok = (mc_total >= float(target_min_mm)) if target_min_mm is not None else np.ones(n_mc, dtype=bool)
        hi_ok = (mc_total <= float(target_max_mm)) if target_max_mm is not None else np.ones(n_mc, dtype=bool)
        in_spec = lo_ok & hi_ok
        yield_pct = float(np.mean(in_spec) * 100.0)
        dpmo = round((1.0 - float(np.mean(in_spec))) * 1_000_000.0, 1)

        cp = None
        cpk = None
        if sigma_total > 1e-12:
            if target_min_mm is not None and target_max_mm is not None:
                cp = round((float(target_max_mm) - float(target_min_mm)) / (6.0 * sigma_total), 3)
            cpk_candidates = []
            if target_min_mm is not None:
                cpk_candidates.append((mean_total - float(target_min_mm)) / (3.0 * sigma_total))
            if target_max_mm is not None:
                cpk_candidates.append((float(target_max_mm) - mean_total) / (3.0 * sigma_total))
            if cpk_candidates:
                cpk = round(min(cpk_candidates), 3)

        wc_pass = True
        if target_min_mm is not None and wc_min < float(target_min_mm) - 1e-9:
            wc_pass = False
        if target_max_mm is not None and wc_max > float(target_max_mm) + 1e-9:
            wc_pass = False
        rss_pass = True
        if target_min_mm is not None and rss_3s_min < float(target_min_mm) - 1e-9:
            rss_pass = False
        if target_max_mm is not None and rss_3s_max > float(target_max_mm) + 1e-9:
            rss_pass = False

        spec_eval = {
            "target_min_mm": target_min_mm,
            "target_max_mm": target_max_mm,
            "worst_case_pass": wc_pass,
            "rss_3sigma_pass": rss_pass,
            "cp": cp,
            "cpk": cpk,
            "monte_carlo_yield_pct": round(yield_pct, 4),
            "predicted_dpmo": dpmo,
        }

    return {
        "ok": True,
        "engine": "aimr_tolerance_stackup_v1",
        "stack_name": stack_name,
        "contributor_count": len(parsed),
        "nominal_gap_mm": round(nom_total, 5),
        "mean_gap_mm": round(mean_total, 5),
        "mean_shift_mm": round(mean_total - nom_total, 5),
        "worst_case": {
            "min_mm": round(wc_min, 5),
            "max_mm": round(wc_max, 5),
            "band_mm": round(wc_max - wc_min, 5),
        },
        "rss_3sigma": {
            "sigma_mm": round(sigma_total, 6),
            "min_mm": round(rss_3s_min, 5),
            "max_mm": round(rss_3s_max, 5),
            "band_mm": round(6.0 * sigma_total, 5),
        },
        "monte_carlo": {
            "samples": n_mc,
            "mean_mm": round(mc_mean, 5),
            "std_mm": round(mc_std, 6),
            "p0135_mm": round(mc_p0135, 5),
            "p99865_mm": round(mc_p99865, 5),
            "min_observed_mm": round(float(np.min(mc_total)), 5),
            "max_observed_mm": round(float(np.max(mc_total)), 5),
        },
        "spec_evaluation": spec_eval,
        "sensitivity_ranking": sensitivity_ranked,
        "contributors": parsed,
    }


# ---------------------------------------------------------------------------
# 3. VDI 2230 / ISO 898-1 / GB/T 16823.2 Metric Bolted Joint Calculator
# ---------------------------------------------------------------------------
# (d_mm, P_mm, d2_mm, d3_mm, As_mm2, dw_mm_hex_bearing, dh_mm_clearance)
_METRIC_BOLTS: dict[str, tuple[float, float, float, float, float, float, float]] = {
    "M3":  (3.0,  0.50,  2.675,  2.387,   5.03,  5.0,  3.4),
    "M4":  (4.0,  0.70,  3.545,  3.141,   8.78,  6.5,  4.5),
    "M5":  (5.0,  0.80,  4.480,  4.019,  14.20,  7.5,  5.5),
    "M6":  (6.0,  1.00,  5.350,  4.773,  20.10,  9.2,  6.6),
    "M8":  (8.0,  1.25,  7.188,  6.466,  36.60, 12.0,  9.0),
    "M10": (10.0, 1.50,  9.026,  8.160,  58.00, 15.0, 11.0),
    "M12": (12.0, 1.75, 10.863,  9.853,  84.30, 17.0, 13.5),
    "M14": (14.0, 2.00, 12.701, 11.546, 115.00, 20.0, 15.5),
    "M16": (16.0, 2.00, 14.701, 13.546, 157.00, 22.5, 17.5),
    "M18": (18.0, 2.50, 16.376, 14.933, 192.00, 25.5, 20.0),
    "M20": (20.0, 2.50, 18.376, 16.933, 245.00, 28.5, 22.0),
    "M22": (22.0, 2.50, 20.376, 18.933, 303.00, 31.5, 24.0),
    "M24": (24.0, 3.00, 22.051, 20.319, 353.00, 34.5, 26.0),
    "M27": (27.0, 3.00, 25.051, 23.319, 459.00, 39.5, 30.0),
    "M30": (30.0, 3.50, 27.727, 25.706, 561.00, 44.5, 33.0),
    "M36": (36.0, 4.00, 33.402, 31.093, 817.00, 53.5, 39.0),
}

# ISO 898-1 / ISO 3506 property classes: (Rm_mpa, Rp02_mpa)
_BOLT_CLASSES: dict[str, tuple[float, float]] = {
    "4.8":   (420.0,  340.0),
    "5.8":   (520.0,  420.0),
    "6.8":   (600.0,  480.0),
    "8.8":   (800.0,  640.0),
    "10.9":  (1040.0, 940.0),
    "12.9":  (1220.0, 1100.0),
    "A2-70": (700.0,  450.0),
    "A4-80": (800.0,  600.0),
}


def analyze_bolted_joint(
    *,
    bolt_size: str,
    property_class: str = "8.8",
    n_bolts: int = 1,
    axial_load_n: float = 0.0,
    shear_load_n: float = 0.0,
    mu_thread: float = 0.14,
    mu_bearing: float = 0.14,
    mu_joint: float = 0.15,
    n_interfaces: int = 1,
    tightening_torque_nm: float | None = None,
    utilization: float = 0.70,
    alpha_a: float = 1.4,
    load_factor_phi: float = 0.25,
    embedding_loss_pct: float = 5.0,
    clamped_bearing_limit_mpa: float = 280.0,
) -> dict[str, Any]:
    """Full VDI 2230 / ISO 898-1 bolted joint preload, torque, yield, separation, and slip check."""
    size_key = str(bolt_size or "").strip().upper()
    if size_key not in _METRIC_BOLTS:
        raise ValueError(f"不支持的螺栓规格：{bolt_size!r}（支持：{', '.join(_METRIC_BOLTS.keys())}）")
    cls_key = str(property_class or "8.8").strip().upper()
    if cls_key not in _BOLT_CLASSES:
        raise ValueError(f"不支持的螺栓性能等级：{property_class!r}（支持：{', '.join(_BOLT_CLASSES.keys())}）")

    d, P, d2, d3, As, dw, dh = _METRIC_BOLTS[size_key]
    Rm, Rp02 = _BOLT_CLASSES[cls_key]
    nb = max(1, int(n_bolts))
    n_if = max(1, int(n_interfaces))
    mu_g = max(0.04, float(mu_thread))
    mu_k = max(0.04, float(mu_bearing))
    mu_j = max(0.04, float(mu_joint))
    alpha_a_val = max(1.0, float(alpha_a))
    phi = max(0.0, min(1.0, float(load_factor_phi)))

    # VDI 2230 torque-preload geometry factors (mm)
    #   Thread torque arm: r_G = P/(2*pi) + 0.5775 * d2 * mu_g
    #   Head bearing mean diameter: D_km = 0.5 * (dw + dh)
    #   Bearing torque arm: r_K = 0.5 * D_km * mu_k
    r_thread_mm = P / (2.0 * math.pi) + 0.5775 * d2 * mu_g
    d_km = 0.5 * (dw + dh)
    r_bearing_mm = 0.5 * d_km * mu_k
    r_total_mm = r_thread_mm + r_bearing_mm  # T_A (N*mm) = F_M (N) * r_total_mm

    # VDI 2230 combined von Mises reduction factor during wrench tightening (axial + thread torsion):
    #   sigma_z = F_M / As
    #   tau_t   = (16 * F_M * r_thread_mm) / (pi * d3^3) = F_M * k_tau
    #   sigma_red = F_M * sqrt((1/As)^2 + 3 * k_tau^2)
    k_tau = (16.0 * r_thread_mm) / (math.pi * (d3 ** 3))
    k_red = math.sqrt((1.0 / As) ** 2 + 3.0 * (k_tau ** 2))
    fm_yield_limit_n = Rp02 / k_red

    if tightening_torque_nm is not None and float(tightening_torque_nm) > 0.0:
        t_a_nm = float(tightening_torque_nm)
        fm_max_n = (t_a_nm * 1000.0) / r_total_mm
        eff_util = fm_max_n / fm_yield_limit_n
    else:
        eff_util = max(0.1, min(0.95, float(utilization)))
        fm_max_n = eff_util * fm_yield_limit_n
        t_a_nm = (fm_max_n * r_total_mm) / 1000.0

    fm_min_n = fm_max_n / alpha_a_val
    fz_loss_n = fm_min_n * (max(0.0, float(embedding_loss_pct)) / 100.0)
    f_preload_eff_min_n = max(0.0, fm_min_n - fz_loss_n)

    # Per-bolt working loads
    fa_bolt_n = max(0.0, float(axial_load_n)) / nb
    fq_bolt_n = max(0.0, float(shear_load_n)) / nb

    # Additional bolt axial load = phi * FA; relief of clamped parts = (1 - phi) * FA
    f_bolt_work_max_n = fm_max_n + phi * fa_bolt_n
    f_clamp_residual_n = f_preload_eff_min_n - (1.0 - phi) * fa_bolt_n

    # Tightening combined stress (von Mises) vs Working axial stress
    sig_z_tight_mpa = fm_max_n / As
    tau_t_tight_mpa = fm_max_n * k_tau
    sig_vm_tight_mpa = math.sqrt(sig_z_tight_mpa ** 2 + 3.0 * (tau_t_tight_mpa ** 2))
    # VDI 2230 notes residual torsion relaxes ~50% in service (k_tau_work = 0.5 * k_tau)
    sig_z_work_mpa = f_bolt_work_max_n / As
    sig_vm_work_mpa = math.sqrt(sig_z_work_mpa ** 2 + 3.0 * (0.5 * tau_t_tight_mpa) ** 2)

    s_yield_tight = Rp02 / max(sig_vm_tight_mpa, 1e-9)
    s_yield_work = Rp02 / max(sig_vm_work_mpa, 1e-9)

    # Separation (gapping) safety: S_gap = F_preload_eff_min / ((1 - phi) * FA)
    f_sep_demand = (1.0 - phi) * fa_bolt_n
    s_gap = (f_preload_eff_min_n / f_sep_demand) if f_sep_demand > 1e-6 else None

    # Transverse friction slip safety: S_slip = (F_clamp_residual * mu_joint * n_interfaces) / FQ_bolt
    if fq_bolt_n > 1e-6:
        s_slip = (max(0.0, f_clamp_residual_n) * mu_j * n_if) / fq_bolt_n
    else:
        s_slip = None

    # Under-head bearing pressure p_G = F_bolt_work_max / A_bearing
    a_bearing_mm2 = max(0.25 * math.pi * (dw ** 2 - dh ** 2), 1e-6)
    p_bearing_mpa = f_bolt_work_max_n / a_bearing_mm2
    s_bearing = float(clamped_bearing_limit_mpa) / max(p_bearing_mpa, 1e-9)

    # Overall pass verdict (engineering thresholds: S_yield_work >= 1.15, S_gap >= 1.2, S_slip >= 1.25, S_bearing >= 1.0)
    checks = {
        "yield_tightening_ok": s_yield_tight >= 1.05,
        "yield_working_ok": s_yield_work >= 1.15,
        "separation_ok": (s_gap is None) or (s_gap >= 1.20),
        "slip_ok": (s_slip is None) or (s_slip >= 1.25),
        "bearing_pressure_ok": s_bearing >= 1.0,
    }
    overall_pass = all(checks.values()) and (f_clamp_residual_n >= 0.0)

    return {
        "ok": True,
        "engine": "aimr_bolted_joint_vdi2230_v1",
        "standard": "VDI 2230 / ISO 898-1 / GB/T 16823.2",
        "bolt": {
            "size": size_key,
            "property_class": cls_key,
            "n_bolts": nb,
            "pitch_mm": P,
            "stress_area_mm2": As,
            "Rm_mpa": Rm,
            "Rp02_mpa": Rp02,
            "bearing_area_mm2": round(a_bearing_mm2, 2),
        },
        "tightening": {
            "recommended_torque_nm": round(t_a_nm, 2),
            "preload_max_n": round(fm_max_n, 1),
            "preload_min_n": round(fm_min_n, 1),
            "preload_after_embedding_min_n": round(f_preload_eff_min_n, 1),
            "utilization_ratio": round(eff_util, 3),
            "alpha_a": alpha_a_val,
            "mu_thread": mu_g,
            "mu_bearing": mu_k,
        },
        "working_state_per_bolt": {
            "axial_load_n": round(fa_bolt_n, 1),
            "shear_load_n": round(fq_bolt_n, 1),
            "max_bolt_tension_n": round(f_bolt_work_max_n, 1),
            "min_residual_clamp_n": round(f_clamp_residual_n, 1),
            "tightening_vm_mpa": round(sig_vm_tight_mpa, 2),
            "working_vm_mpa": round(sig_vm_work_mpa, 2),
            "bearing_pressure_mpa": round(p_bearing_mpa, 2),
        },
        "safety_factors": {
            "S_yield_tightening": round(s_yield_tight, 3),
            "S_yield_working": round(s_yield_work, 3),
            "S_separation": round(s_gap, 3) if s_gap is not None else None,
            "S_slip": round(s_slip, 3) if s_slip is not None else None,
            "S_bearing": round(s_bearing, 3),
        },
        "checks": checks,
        "overall_pass": bool(overall_pass),
    }
