"""Unified Level 2 Engineering Case Library (built-in parametric families + archived M4 + user custom cases).

Every built-in case provides:
  - Explicit provenance, functional taxonomy, load modes, and applicability boundaries.
  - Closed-form analytical engineering pre-check (mechanics of materials + GB/T 5277/6403.4/1800.2/3098.1/276).
  - Native Schema v2 single-part or multi-part declarative assembly generator.
  - Strict separation of geometry_status, analytical_precheck_status, and mechanical_status
    (analytical pre-check NEVER sets mechanical_status='passed' or engineering_accepted=True).
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

from core import engineering_materials as matlib
from core import standard_parts
from core.schema import validate_instruction
from validation import gb_data

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LEGACY_CASE_INDEX = PROJECT_ROOT / "output" / "m4_completion_20261028" / "case_evidence_index.json"
DEFAULT_CUSTOM_CASES_DIR = PROJECT_ROOT / "output" / "workbench_cases"

_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_file(path: Path) -> str:
    h = sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha256_json(payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256(raw).hexdigest()


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _num(val: Any, default: float) -> float:
    if val is None or val == "" or isinstance(val, bool):
        return float(default)
    v = float(val)
    if not math.isfinite(v):
        raise ValueError(f"无效数值：{val!r}")
    return v


# ---------------------------------------------------------------------------
# Case 1: Cantilever Mount Bracket (single part · bending + shear + bolt)
# ---------------------------------------------------------------------------

def _cantilever_build_instruction(p: dict[str, Any], name: str) -> dict[str, Any]:
    B = round(float(p["base_width"]), 4)
    H = round(float(p["wall_h"]), 4)
    L_reach = round(float(p["arm_reach"]), 4)
    t = round(float(p["plate_t"]), 4)
    rib_t = round(float(p.get("rib_t", 0.0)), 4)
    load_d = round(float(p["load_hole_d"]), 4)
    bolt_spec = str(p["wall_bolt_spec"]).upper().strip()
    bolt_clr = gb_data.clearance_hole_diameter(bolt_spec, "medium")
    if bolt_clr is None:
        raise ValueError(f"不支持的墙面安装螺栓规格：{bolt_spec}")

    end_pad = max(load_d * 1.4, 16.0)
    arm_len = round(L_reach + end_pad, 4)
    bolt_span = round(float(p.get("wall_bolt_span") or (B - max(3.6 * bolt_clr, 34.0))), 4)
    bolt_y = round(t + (H - t) * 0.62, 4)
    z1 = round((B - bolt_span) / 2.0, 4)
    z2 = round((B + bolt_span) / 2.0, 4)

    features: list[dict[str, Any]] = [
        {
            "id": "F1",
            "op": "extrude",
            "plane": "front",
            "start_offset": 0.0,
            "profile": {
                "type": "polygon",
                "points": [[0, 0], [arm_len, 0], [arm_len, t], [t, t], [t, H], [0, H]],
            },
            "depth": B,
            "merge": False,
        }
    ]
    if rib_t >= 3.0:
        rib_top_y = round(min(H - 6.0, t + (H - t) * 0.78), 4)
        rib_tip_x = round(min(L_reach - load_d * 0.9 - 3.0, arm_len - 10.0), 4)
        if rib_top_y > t + 8.0 and rib_tip_x > t + 8.0:
            features.append(
                {
                    "id": "RB1",
                    "op": "rib",
                    "plane": "front",
                    "start_offset": round(B / 2.0, 4),
                    "points": [[t, rib_top_y], [rib_tip_x, t]],
                    "thickness": rib_t,
                    "side": "both",
                    "direction": "parallel",
                }
            )

    # Wall mounting bolt holes along -X through vertical flange (plane=right uses world Y, Z)
    for idx, z_pos in enumerate((z1, z2), 1):
        features.append(
            {
                "id": f"C_WALL{idx}",
                "op": "cut",
                "plane": "right",
                "from_plane": True,
                "start_offset": round(t + 2.0, 4),
                "depth": round(t + 4.0, 4),
                "reverse": False,
                "profile": {"type": "circle", "cx": bolt_y, "cy": z_pos, "r": round(bolt_clr / 2.0, 4)},
            }
        )

    # Load pin hole along -Y through horizontal arm (plane=top uses world X, Z)
    features.append(
        {
            "id": "C_LOAD",
            "op": "cut",
            "plane": "top",
            "from_plane": True,
            "start_offset": round(t + 2.0, 4),
            "depth": round(t + 4.0, 4),
            "reverse": False,
            "profile": {"type": "circle", "cx": L_reach, "cy": round(B / 2.0, 4), "r": round(load_d / 2.0, 4)},
        }
    )

    return {"version": "2.0", "unit": "mm", "name": name, "features": features}


def _cantilever_analyze(
    p: dict[str, Any],
    material: dict[str, Any],
    loads: dict[str, Any],
    limits: dict[str, Any],
) -> dict[str, Any]:
    B = float(p["base_width"])
    H = float(p["wall_h"])
    L_reach = float(p["arm_reach"])
    t = float(p["plate_t"])
    rib_t = float(p.get("rib_t", 0.0))
    load_d = float(p["load_hole_d"])
    bolt_spec = str(p["wall_bolt_spec"]).upper().strip()
    bolt_grade = str(p.get("bolt_grade") or "8.8")
    bolt_clr = gb_data.clearance_hole_diameter(bolt_spec, "medium") or 9.0

    end_pad = max(load_d * 1.4, 16.0)
    arm_len = L_reach + end_pad
    bolt_span = float(p.get("wall_bolt_span") or (B - max(3.6 * bolt_clr, 34.0)))
    bolt_y = t + (H - t) * 0.62

    F_n = abs(_num(loads.get("vertical_load_n"), 1200.0))
    min_sf = _num(limits.get("min_safety_factor"), 1.8)
    max_defl = _num(limits.get("max_deflection_mm"), 0.5)

    # Effective cantilever span measured from inner root of vertical flange
    L_eff = max(L_reach - t, 5.0)
    M_nmm = F_n * L_eff  # N·mm

    # Root section inertia & section modulus (rectangular arm or T-section with central rib)
    rib_h = 0.0
    rib_tip_x = t
    if rib_t >= 3.0:
        rib_top_y = min(H - 6.0, t + (H - t) * 0.78)
        rib_tip_x = min(L_reach - load_d * 0.9 - 3.0, arm_len - 10.0)
        if rib_top_y > t + 8.0 and rib_tip_x > t + 8.0:
            # Conservative effective rib height at 20% of cantilever root
            rib_h = max(0.0, (rib_top_y - t) * 0.75)

    if rib_h > 0.0:
        a1 = B * t
        y1 = t / 2.0
        a2 = rib_t * rib_h
        y2 = t + rib_h / 2.0
        yc = (a1 * y1 + a2 * y2) / (a1 + a2)
        i1 = B * t**3 / 12.0 + a1 * (y1 - yc) ** 2
        i2 = rib_t * rib_h**3 / 12.0 + a2 * (y2 - yc) ** 2
        ix_mm4 = i1 + i2
        c_max = max(yc, t + rib_h - yc)
        area_mm2 = a1 + a2
    else:
        ix_mm4 = B * t**3 / 12.0
        c_max = t / 2.0
        area_mm2 = B * t

    wx_mm3 = ix_mm4 / max(c_max, 1e-6)
    sigma_b = M_nmm / max(wx_mm3, 1e-6)  # MPa (N/mm^2)
    tau_s = 1.5 * F_n / max(area_mm2, 1e-6)
    sigma_eq = math.hypot(sigma_b, math.sqrt(3.0) * tau_s)
    sf = material["yield_mpa"] / sigma_eq if sigma_eq > 1e-9 else 999.0

    # Euler-Bernoulli cantilever tip deflection (mm): delta = F * L^3 / (3 * E * I)
    e_mpa = material["E_gpa"] * 1000.0
    defl_mm = (F_n * L_eff**3) / (3.0 * e_mpa * max(ix_mm4, 1e-6))

    # Wall mounting bolt group check (prying lever arm h_lever = bolt_y - t/2)
    h_lever = max(bolt_y - t * 0.5, 10.0)
    bolt_axial_total = M_nmm / h_lever
    bolt_chk = matlib.check_bolt_group(
        bolt_spec, 2, bolt_grade,
        axial_total_n=bolt_axial_total, shear_total_n=F_n, min_sf=min_sf,
    )

    # Exact nominal volume & mass
    rib_vol = 0.0
    if rib_t >= 3.0 and rib_h > 0.0:
        rib_top_y = min(H - 6.0, t + (H - t) * 0.78)
        rib_vol = 0.5 * rib_t * max(0.0, rib_tip_x - t) * max(0.0, rib_top_y - t)
    vol_mm3 = (
        B * (arm_len * t + (H - t) * t)
        + rib_vol
        - 2.0 * (math.pi * 0.25 * bolt_clr**2 * t)
        - (math.pi * 0.25 * load_d**2 * t)
    )
    mass_kg = vol_mm3 * material["density_kg_m3"] * 1e-9

    # Manufacturability & geometric clearance checks
    mfg_checks = []
    wall_edge_margin = (B - bolt_span - bolt_clr) / 2.0
    mfg_checks.append({
        "name": "墙面孔边距 ≥ 1.2×d孔",
        "actual_mm": round(wall_edge_margin, 2),
        "limit_mm": round(bolt_clr * 1.2, 2),
        "passed": wall_edge_margin >= bolt_clr * 1.2 - 1e-6,
    })
    wrench_clear = bolt_y - t - bolt_clr / 2.0
    mfg_checks.append({
        "name": "螺栓扳手与悬臂避让 ≥ 1.2×d孔",
        "actual_mm": round(wrench_clear, 2),
        "limit_mm": round(bolt_clr * 1.2, 2),
        "passed": wrench_clear >= bolt_clr * 1.2 - 1e-6,
    })
    rib_bolt_clear = bolt_span / 2.0 - bolt_clr / 2.0 - rib_t / 2.0
    mfg_checks.append({
        "name": "墙面螺栓与中央筋板避让 ≥ 4 mm",
        "actual_mm": round(rib_bolt_clear, 2),
        "limit_mm": 4.0,
        "passed": rib_bolt_clear >= 4.0 - 1e-6,
    })
    load_edge_margin = arm_len - L_reach - load_d / 2.0
    mfg_checks.append({
        "name": "加载孔端部边距 ≥ 0.7×d孔",
        "actual_mm": round(load_edge_margin, 2),
        "limit_mm": round(load_d * 0.7, 2),
        "passed": load_edge_margin >= load_d * 0.7 - 1e-6,
    })

    checks_failed = []
    if sf < min_sf:
        checks_failed.append("SAFETY_FACTOR_BELOW_LIMIT")
    if defl_mm > max_defl:
        checks_failed.append("DEFLECTION_EXCEEDS_LIMIT")
    if not bolt_chk["passed"]:
        checks_failed.append("BOLT_GROUP_SAFETY_BELOW_LIMIT")
    if any(not c["passed"] for c in mfg_checks):
        checks_failed.append("MANUFACTURING_CLEARANCE_FAILED")

    kt_info = matlib.estimate_stress_concentration("cantilever_root", fillet_r_mm=0.0, section_mm=t)
    peak_stress_est = round(sigma_eq * kt_info["kt"], 2)

    return {
        "formula_basis": "欧拉-伯努利悬臂梁弯曲/剪切解析公式 + 第四强度理论(von Mises) + 根部 Kt 估算 + GB/T 3098.1 螺栓组初算",
        "load_summary": f"悬臂端垂直载荷 F={F_n:g} N，有效力臂 L_eff={L_eff:.1f} mm，根部弯矩 M={M_nmm/1000.0:.2f} N·m",
        "max_stress_mpa": round(sigma_eq, 2),
        "peak_stress_est_mpa": peak_stress_est,
        "kt_estimate": kt_info,
        "bending_stress_mpa": round(sigma_b, 2),
        "shear_stress_mpa": round(tau_s, 2),
        "safety_factor": round(min(sf, 999.0), 3),
        "min_required_sf": round(min_sf, 3),
        "max_deflection_mm": round(defl_mm, 4),
        "max_allowed_deflection_mm": round(max_defl, 4),
        "estimated_volume_mm3": round(vol_mm3, 2),
        "estimated_mass_kg": round(mass_kg, 4),
        "envelope_mm": [round(arm_len, 2), round(H, 2), round(B, 2)],
        "outer_margin_mm": round(min(wall_edge_margin, load_edge_margin), 2),
        "bolt_check": bolt_chk,
        "manufacturing_checks": mfg_checks,
        "analytical_passed": not checks_failed,
        "failure_codes": checks_failed,
        "caveats": [
            f"名义等效应力 {sigma_eq:.1f} MPa；按根部转角 Kt≈{kt_info['kt']} 估算局部峰值约 {peak_stress_est:.1f} MPa。{kt_info['note']}"
        ] + ([] if material["ductile"] else ["当前选用脆性铸铁材料，悬臂受拉区不建议承受冲击载荷。"]),
    }


# ---------------------------------------------------------------------------
# Case 2: Stepped Drive Shaft (single part · torsion + bending + GB/T 276)
# ---------------------------------------------------------------------------

def _shaft_resolve_bearing(p: dict[str, Any]) -> tuple[str, float, float, float]:
    code = str(p.get("bearing_code") or "6205").strip()
    info = standard_parts.lookup_bearing(code)
    if not info["found"]:
        raise ValueError(info["message"])
    return info["code"], float(info["d"]), float(info["D"]), float(info["B"])


def _shaft_build_instruction(p: dict[str, Any], name: str) -> dict[str, Any]:
    _code, d_brg, _D_brg, w_brg = _shaft_resolve_bearing(p)
    d_drive = round(float(p["drive_d"]), 4)
    l_drive = round(float(p["drive_len"]), 4)
    d_shld = round(float(p["shoulder_d"]), 4)
    l_span = round(float(p["main_span"]), 4)
    l_brg = round(max(w_brg + 2.0, float(p.get("journal_len") or (w_brg + 4.0))), 4)

    features = [
        {"id": "F1", "op": "extrude", "plane": "front",
         "profile": {"type": "circle", "cx": 0, "cy": 0, "r": round(d_drive / 2.0, 4)}, "depth": l_drive},
        {"id": "F2", "op": "extrude", "on": "F1.top",
         "profile": {"type": "circle", "cx": 0, "cy": 0, "r": round(d_brg / 2.0, 4)}, "depth": l_brg},
        {"id": "F3", "op": "extrude", "on": "F2.top",
         "profile": {"type": "circle", "cx": 0, "cy": 0, "r": round(d_shld / 2.0, 4)}, "depth": l_span},
        {"id": "F4", "op": "extrude", "on": "F3.top",
         "profile": {"type": "circle", "cx": 0, "cy": 0, "r": round(d_brg / 2.0, 4)}, "depth": l_brg},
    ]
    return {"version": "2.0", "unit": "mm", "name": name, "features": features}


def _shaft_analyze(
    p: dict[str, Any],
    material: dict[str, Any],
    loads: dict[str, Any],
    limits: dict[str, Any],
) -> dict[str, Any]:
    code, d_brg, D_brg, w_brg = _shaft_resolve_bearing(p)
    d_drive = float(p["drive_d"])
    l_drive = float(p["drive_len"])
    d_shld = float(p["shoulder_d"])
    l_span = float(p["main_span"])
    l_brg = max(w_brg + 2.0, float(p.get("journal_len") or (w_brg + 4.0)))
    total_l = l_drive + 2.0 * l_brg + l_span

    # Torque: either explicit torque_nm or derived from power_kw & speed_rpm
    torque_nm = _num(loads.get("torque_nm"), 0.0)
    power_kw = _num(loads.get("power_kw"), 0.0)
    speed_rpm = _num(loads.get("speed_rpm"), 0.0)
    if torque_nm <= 0.0 and power_kw > 0.0 and speed_rpm > 0.0:
        torque_nm = 9550.0 * power_kw / speed_rpm
    if torque_nm <= 0.0:
        torque_nm = 80.0
    fr_n = abs(_num(loads.get("radial_load_n"), 1500.0))

    min_sf = _num(limits.get("min_safety_factor"), 2.0)
    max_twist_deg_m = _num(limits.get("max_twist_deg_per_m"), 0.5)

    T_nmm = torque_nm * 1000.0
    # Simply supported between bearing centers
    eff_span = l_span + l_brg
    M_mid_nmm = fr_n * eff_span / 4.0

    # Critical section 1: drive input/output end (pure torsion)
    tau_drive = 16.0 * T_nmm / (math.pi * d_drive**3)
    eq_drive = math.sqrt(3.0) * tau_drive

    # Critical section 2: mid-span main body (combined bending + torsion)
    sigma_mid = 32.0 * M_mid_nmm / (math.pi * d_shld**3)
    tau_mid = 16.0 * T_nmm / (math.pi * d_shld**3)
    eq_mid = math.hypot(sigma_mid, math.sqrt(3.0) * tau_mid)

    # Critical section 3: bearing journal (torsion + transverse shear)
    tau_brg = 16.0 * T_nmm / (math.pi * d_brg**3) + (4.0 / 3.0) * (fr_n / 2.0) / (math.pi * 0.25 * d_brg**2)
    eq_brg = math.sqrt(3.0) * tau_brg

    sigma_eq = max(eq_drive, eq_mid, eq_brg)
    sf = material["yield_mpa"] / sigma_eq if sigma_eq > 1e-9 else 999.0

    # Torsional stiffness (deg/m) on governing drive section
    g_mpa = material["G_gpa"] * 1000.0
    j_drive = math.pi * d_drive**4 / 32.0
    twist_rad_per_mm = T_nmm / (g_mpa * j_drive)
    twist_deg_per_m = math.degrees(twist_rad_per_mm * 1000.0)

    # Mid-span bending deflection (mm)
    e_mpa = material["E_gpa"] * 1000.0
    i_main = math.pi * d_shld**4 / 64.0
    defl_mm = (fr_n * eff_span**3) / (48.0 * e_mpa * i_main)

    vol_mm3 = (
        math.pi * 0.25 * (d_drive**2 * l_drive + 2.0 * d_brg**2 * l_brg + d_shld**2 * l_span)
    )
    mass_kg = vol_mm3 * material["density_kg_m3"] * 1e-9

    shoulder_step = (d_shld - d_brg) / 2.0
    max_inner_ring_step = (D_brg - d_brg) * 0.35
    mfg_checks = [
        {
            "name": f"轴肩单边高度 ≥ 2.5 mm（匹配 GB/T 276 {code} 内圈定位）",
            "actual_mm": round(shoulder_step, 2),
            "limit_mm": 2.5,
            "passed": shoulder_step >= 2.5 - 1e-6,
        },
        {
            "name": "轴肩不干涉轴承外圈挡边",
            "actual_mm": round(shoulder_step, 2),
            "limit_mm": round(max_inner_ring_step, 2),
            "passed": shoulder_step <= max_inner_ring_step + 1e-6,
        },
        {
            "name": "伸出端直径 ≤ 轴承轴颈直径（便于轴承装拆）",
            "actual_mm": round(d_drive, 2),
            "limit_mm": round(d_brg, 2),
            "passed": d_drive <= d_brg + 1e-6,
        },
    ]

    checks_failed = []
    if sf < min_sf:
        checks_failed.append("SAFETY_FACTOR_BELOW_LIMIT")
    if twist_deg_per_m > max_twist_deg_m:
        checks_failed.append("TORSIONAL_TWIST_EXCEEDS_LIMIT")
    if any(not c["passed"] for c in mfg_checks):
        checks_failed.append("BEARING_SHOULDER_CONSTRAINT_FAILED")

    fit_code = str(p.get("fit_code") or "H7/k6").strip()
    fit_eval = matlib.evaluate_hole_shaft_fit(d_brg, fit_code) if fit_code else None
    kt_info = matlib.estimate_stress_concentration(
        "stepped_shaft", fillet_r_mm=0.0, section_mm=d_brg, step_ratio=d_shld / max(d_brg, 1.0)
    )
    peak_stress_est = round(sigma_eq * kt_info["kt"], 2)

    return {
        "formula_basis": "圆轴弯扭组合强度(von Mises) + 扭转刚度 θ=T/(GJ) + 简支梁挠度 + 轴肩 Kt 估算 + GB/T 276/1800.1",
        "load_summary": f"扭矩 T={torque_nm:.1f} N·m，径向力 Fr={fr_n:g} N，配套 GB/T 276 {code}（d=Ø{d_brg:g}, D=Ø{D_brg:g}, B={w_brg:g}）",
        "max_stress_mpa": round(sigma_eq, 2),
        "peak_stress_est_mpa": peak_stress_est,
        "kt_estimate": kt_info,
        "bending_stress_mpa": round(sigma_mid, 2),
        "shear_stress_mpa": round(max(tau_drive, tau_mid, tau_brg), 2),
        "safety_factor": round(min(sf, 999.0), 3),
        "min_required_sf": round(min_sf, 3),
        "max_deflection_mm": round(defl_mm, 4),
        "twist_deg_per_m": round(twist_deg_per_m, 4),
        "max_allowed_twist_deg_per_m": round(max_twist_deg_m, 4),
        "estimated_volume_mm3": round(vol_mm3, 2),
        "estimated_mass_kg": round(mass_kg, 4),
        "envelope_mm": [round(d_shld, 2), round(d_shld, 2), round(total_l, 2)],
        "outer_margin_mm": round(shoulder_step, 2),
        "fit_check": fit_eval,
        "manufacturing_checks": mfg_checks,
        "analytical_passed": not checks_failed,
        "failure_codes": checks_failed,
        "caveats": [
            f"轴肩处按 Kt≈{kt_info['kt']} 估算局部峰值约 {peak_stress_est:.1f} MPa；高周交变载荷需另做疲劳寿命与键槽应力集中校核。"
        ],
    }


# ---------------------------------------------------------------------------
# Case 3: Bolted Flange Coupling (single part · axial tension + torque + GB)
# ---------------------------------------------------------------------------

def _flange_build_instruction(p: dict[str, Any], name: str) -> dict[str, Any]:
    outer_d = round(float(p["outer_d"]), 4)
    thickness = round(float(p["thickness"]), 4)
    bore_d = round(float(p["bore_d"]), 4)
    bolt_pcd = round(float(p["bolt_pcd"]), 4)
    bolt_count = int(p["bolt_count"])
    bolt_spec = str(p["bolt_spec"]).upper().strip()
    hub_h = round(float(p.get("hub_h", 0.0)), 4)
    hub_d = round(float(p.get("hub_d") or (bore_d + 16.0)), 4)

    features: list[dict[str, Any]] = [
        {
            "id": "F1",
            "op": "extrude",
            "plane": "front",
            "profile": {"type": "circle", "cx": 0, "cy": 0, "r": round(outer_d / 2.0, 4)},
            "depth": thickness,
        }
    ]
    top_ref = "F1.top"
    if hub_h >= 2.0:
        features.append(
            {
                "id": "F2",
                "op": "extrude",
                "on": "F1.top",
                "profile": {"type": "circle", "cx": 0, "cy": 0, "r": round(hub_d / 2.0, 4)},
                "depth": hub_h,
            }
        )
        top_ref = "F2.top"

    features.extend([
        {
            "id": "H_BORE",
            "op": "hole",
            "type": "simple",
            "on": top_ref,
            "diameter": bore_d,
            "positions": [[0, 0]],
            "through": True,
        },
        {
            "id": "H_BOLT",
            "op": "hole",
            "type": "simple",
            "on": "F1.top",
            "spec": bolt_spec,
            "positions": [[round(bolt_pcd / 2.0, 4), 0]],
            "through": True,
        },
        {
            "id": "P_BOLT",
            "op": "pattern",
            "type": "circular",
            "source": "H_BOLT",
            "center": [0, 0],
            "count": bolt_count,
        },
    ])
    return {"version": "2.0", "unit": "mm", "name": name, "features": features}


def _flange_analyze(
    p: dict[str, Any],
    material: dict[str, Any],
    loads: dict[str, Any],
    limits: dict[str, Any],
) -> dict[str, Any]:
    outer_d = float(p["outer_d"])
    thickness = float(p["thickness"])
    bore_d = float(p["bore_d"])
    bolt_pcd = float(p["bolt_pcd"])
    bolt_count = int(p["bolt_count"])
    bolt_spec = str(p["bolt_spec"]).upper().strip()
    bolt_grade = str(p.get("bolt_grade") or "8.8")
    hub_h = float(p.get("hub_h", 0.0))
    hub_d = float(p.get("hub_d") or (bore_d + 16.0))
    bolt_clr = gb_data.clearance_hole_diameter(bolt_spec, "medium") or 9.0
    nom_bolt_d, _, _ = matlib.bolt_stress_area_mm2(bolt_spec)

    F_axial = abs(_num(loads.get("axial_load_n"), 6000.0))
    T_nm = abs(_num(loads.get("torque_nm"), 120.0))
    min_sf = _num(limits.get("min_safety_factor"), 1.8)
    min_margin = _num(limits.get("min_edge_margin_mm"), 4.0)

    # Bolt shear force from torque + axial tension
    F_shear_total = (2.0 * T_nm * 1000.0) / max(bolt_pcd, 1.0)
    bolt_chk = matlib.check_bolt_group(
        bolt_spec, bolt_count, bolt_grade,
        axial_total_n=F_axial, shear_total_n=F_shear_total, min_sf=min_sf,
    )

    # Flange ring bending under axial load between hub radius and bolt PCD
    r_inner = (hub_d if hub_h >= 2.0 else bore_d) / 2.0
    r_pcd = bolt_pcd / 2.0
    lever = max(r_pcd - r_inner, 2.0)
    circ_root = math.pi * (2.0 * r_inner)
    # Unit-circumference radial plate bending moment M_r = (F_axial / circ_root) * lever
    sigma_b = (6.0 * (F_axial / max(circ_root, 1.0)) * lever) / max(thickness**2, 1e-6)
    # Tear-out shear at bolt hole ligament
    outer_margin = (outer_d - bolt_pcd - bolt_clr) / 2.0
    tau_tear = (F_shear_total / bolt_count) / max(2.0 * max(outer_margin, 0.5) * thickness, 1e-6)
    sigma_eq = math.hypot(sigma_b, math.sqrt(3.0) * tau_tear)
    sf = material["yield_mpa"] / sigma_eq if sigma_eq > 1e-9 else 999.0

    # Annular deflection estimate
    e_mpa = material["E_gpa"] * 1000.0
    defl_mm = ((F_axial / max(circ_root, 1.0)) * lever**3) / (3.0 * e_mpa * (thickness**3 / 12.0))

    vol_mm3 = (
        math.pi * 0.25 * (outer_d**2 - bore_d**2) * thickness
        + (math.pi * 0.25 * (hub_d**2 - bore_d**2) * hub_h if hub_h >= 2.0 else 0.0)
        - bolt_count * (math.pi * 0.25 * bolt_clr**2 * thickness)
    )
    mass_kg = vol_mm3 * material["density_kg_m3"] * 1e-9

    pitch_arc = math.pi * bolt_pcd / bolt_count
    inner_clear = (bolt_pcd - (hub_d if hub_h >= 2.0 else bore_d) - bolt_clr) / 2.0
    mfg_checks = [
        {
            "name": f"法兰外缘孔边距 ≥ {min_margin:g} mm",
            "actual_mm": round(outer_margin, 2),
            "limit_mm": round(min_margin, 2),
            "passed": outer_margin >= min_margin - 1e-6,
        },
        {
            "name": "内侧凸台/孔壁至螺栓孔避让 ≥ 3.5 mm",
            "actual_mm": round(inner_clear, 2),
            "limit_mm": 3.5,
            "passed": inner_clear >= 3.5 - 1e-6,
        },
        {
            "name": "相邻螺栓周向扳手空间 ≥ 3×d螺栓",
            "actual_mm": round(pitch_arc, 2),
            "limit_mm": round(3.0 * nom_bolt_d, 2),
            "passed": pitch_arc >= 3.0 * nom_bolt_d - 1e-6,
        },
    ]

    checks_failed = []
    if sf < min_sf:
        checks_failed.append("SAFETY_FACTOR_BELOW_LIMIT")
    if not bolt_chk["passed"]:
        checks_failed.append("BOLT_GROUP_SAFETY_BELOW_LIMIT")
    if outer_margin < min_margin - 1e-6:
        checks_failed.append("EDGE_MARGIN_INSUFFICIENT")
    if any(not c["passed"] for c in mfg_checks):
        checks_failed.append("MANUFACTURING_CLEARANCE_FAILED")

    return {
        "formula_basis": "法兰环形悬臂弯曲初算 + 螺栓孔剪切撕裂校核 + GB/T 3098.1 螺栓组校核 + GB/T 5277 通孔",
        "load_summary": f"轴向力 Fa={F_axial:g} N，扭矩 T={T_nm:g} N·m，{bolt_count}×{bolt_spec}（{bolt_grade} 级）@ PCD Ø{bolt_pcd:g}",
        "max_stress_mpa": round(sigma_eq, 2),
        "bending_stress_mpa": round(sigma_b, 2),
        "shear_stress_mpa": round(tau_tear, 2),
        "safety_factor": round(min(sf, 999.0), 3),
        "min_required_sf": round(min_sf, 3),
        "max_deflection_mm": round(defl_mm, 4),
        "estimated_volume_mm3": round(vol_mm3, 2),
        "estimated_mass_kg": round(mass_kg, 4),
        "envelope_mm": [round(outer_d, 2), round(outer_d, 2), round(thickness + (hub_h if hub_h >= 2.0 else 0.0), 2)],
        "outer_margin_mm": round(outer_margin, 2),
        "bolt_check": bolt_chk,
        "manufacturing_checks": mfg_checks,
        "analytical_passed": not checks_failed,
        "failure_codes": checks_failed,
        "caveats": [
            "解析初算按刚性对接与均布螺栓受载计，不含垫片密封比压与螺栓预紧接触非线性分析。"
        ],
    }


# ---------------------------------------------------------------------------
# Case 4: Coaxial Housing + Shaft Assembly (2-part mated + 360° motion + fit!)
# ---------------------------------------------------------------------------

def _coaxial_build_assembly_bundle(p: dict[str, Any], name: str) -> dict[str, Any]:
    outer_d = round(float(p["outer_d"]), 4)
    base_t = round(float(p["base_t"]), 4)
    neck_d = round(float(p["neck_d"]), 4)
    neck_h = round(float(p["neck_h"]), 4)
    bore_d = round(float(p["bore_d"]), 4)
    bolt_pcd = round(float(p["bolt_pcd"]), 4)
    bolt_d = round(float(p["bolt_d"]), 4)
    clr_rad = round(float(p.get("nominal_radial_clearance_mm", 0.1)), 4)
    shaft_d = round(bore_d - 2.0 * clr_rad, 4)
    collar_d = round(min(outer_d - 4.0, bore_d + 12.0), 4)
    collar_h = round(float(p.get("collar_h", 8.0)), 4)
    journal_l = round(base_t + neck_h + 6.0, 4)

    housing_instr = {
        "version": "2.0",
        "unit": "mm",
        "name": f"{name}_housing",
        "features": [
            {"id": "F1", "op": "extrude", "plane": "front",
             "profile": {"type": "circle", "cx": 0, "cy": 0, "r": round(outer_d / 2.0, 4)}, "depth": base_t},
            {"id": "F2", "op": "extrude", "on": "F1.top",
             "profile": {"type": "circle", "cx": 0, "cy": 0, "r": round(neck_d / 2.0, 4)}, "depth": neck_h},
            {"id": "H_BORE", "op": "hole", "type": "simple", "on": "F2.top",
             "diameter": bore_d, "positions": [[0, 0]], "through": True},
            {"id": "H_BOLT", "op": "hole", "type": "simple", "on": "F1.top",
             "diameter": bolt_d, "positions": [[round(bolt_pcd / 2.0, 4), 0]], "through": True},
            {"id": "P_BOLT", "op": "pattern", "type": "circular", "source": "H_BOLT",
             "center": [0, 0], "count": 4},
        ],
    }

    shaft_instr = {
        "version": "2.0",
        "unit": "mm",
        "name": f"{name}_shaft",
        "features": [
            {"id": "S1", "op": "extrude", "plane": "front",
             "profile": {"type": "circle", "cx": 0, "cy": 0, "r": round(collar_d / 2.0, 4)}, "depth": collar_h},
            {"id": "S2", "op": "extrude", "on": "S1.top",
             "profile": {"type": "circle", "cx": 0, "cy": 0, "r": round(shaft_d / 2.0, 4)}, "depth": journal_l},
        ],
    }

    # World assembly poses (SolidWorks 16-element row-vector matrix):
    # housing at identity; shaft shifted by -collar_h along Z so collar shoulder sits at Z=0 face-to-face with housing!
    def _rot_z_pose(deg: float, tz_mm: float) -> list[float]:
        rad = math.radians(deg)
        c, s = math.cos(rad), math.sin(rad)
        return [
            round(c, 12), round(s, 12), 0.0,
            round(-s, 12), round(c, 12), 0.0,
            0.0, 0.0, 1.0,
            0.0, 0.0, round(tz_mm / 1000.0, 9),
            1.0, 0.0, 0.0, 0.0,
        ]

    id_pose = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]
    shaft_pose0 = _rot_z_pose(0.0, -collar_h)
    ring_pick_x = round((bore_d / 2.0 + collar_d / 2.0) / 2.0, 4)
    cyl_pick_z = round(base_t + neck_h / 2.0, 4)

    mates = [
        {
            "name": "M1_Coaxial_Bore_Shaft",
            "type": "concentric",
            "a": {
                "component": "housing_1",
                "kind": "cylinder",
                "origin_mm": [0.0, 0.0, cyl_pick_z],
                "axis": [0.0, 0.0, 1.0],
                "radius_mm": round(bore_d / 2.0, 4),
            },
            "b": {
                "component": "shaft_1",
                "kind": "cylinder",
                "origin_mm": [0.0, 0.0, cyl_pick_z],
                "axis": [0.0, 0.0, 1.0],
                "radius_mm": round(shaft_d / 2.0, 4),
            },
        },
        {
            "name": "M2_Axial_Collar_Seat",
            "type": "coincident",
            "flip": True,
            "a": {
                "component": "housing_1",
                "kind": "plane",
                "origin_mm": [ring_pick_x, 0.0, 0.0],
                "axis": [0.0, 0.0, -1.0],
            },
            "b": {
                "component": "shaft_1",
                "kind": "plane",
                "origin_mm": [ring_pick_x, 0.0, 0.0],
                "axis": [0.0, 0.0, 1.0],
            },
        },
    ]

    motion_poses = [
        {
            "label": f"rot_{deg:03d}deg",
            "driver": "shaft_1",
            "targets": {
                "housing_1": list(id_pose),
                "shaft_1": _rot_z_pose(float(deg), -collar_h),
            },
            "check_interference": True,
        }
        for deg in (0, 45, 90, 135, 180, 225, 270, 315, 360)
    ]

    return {
        "parts": {
            "housing": housing_instr,
            "shaft": shaft_instr,
        },
        "housing_instruction": housing_instr,
        "shaft_instruction": shaft_instr,
        "assembly_template": {
            "name": name,
            "top_assembly": "assembly.SLDASM",
            "top_parts": [
                {"alias": "housing_1", "file": "housing.sldprt", "fixed": True, "pose": id_pose},
                {"alias": "shaft_1", "file": "shaft.sldprt", "fixed": False, "pose": shaft_pose0},
            ],
            "subassemblies": [],
            "mates": mates,
            "motion_poses": motion_poses,
            "stackup_checks": [
                {
                    "name": "radial_clearance_positive",
                    "lhs_mm": [bore_d],
                    "rhs_mm": [shaft_d, round(2.0 * clr_rad, 4)],
                    "tol_mm": 0.001,
                }
            ],
        },
    }


def _coaxial_analyze(
    p: dict[str, Any],
    material: dict[str, Any],
    loads: dict[str, Any],
    limits: dict[str, Any],
) -> dict[str, Any]:
    outer_d = float(p["outer_d"])
    base_t = float(p["base_t"])
    neck_d = float(p["neck_d"])
    neck_h = float(p["neck_h"])
    bore_d = float(p["bore_d"])
    bolt_pcd = float(p["bolt_pcd"])
    bolt_d = float(p["bolt_d"])
    clr_rad = float(p.get("nominal_radial_clearance_mm", 0.1))
    shaft_d = bore_d - 2.0 * clr_rad
    collar_d = min(outer_d - 4.0, bore_d + 12.0)
    collar_h = float(p.get("collar_h", 8.0))
    journal_l = base_t + neck_h + 6.0

    fr_n = abs(_num(loads.get("radial_load_n"), 2000.0))
    min_sf = _num(limits.get("min_safety_factor"), 1.8)
    min_margin = _num(limits.get("min_edge_margin_mm"), 4.0)
    fit_code = str(p.get("fit_code") or "H7/h6").strip()

    # Exact GB/T 1800.2 + paired_fit evaluation
    fit_eval = matlib.evaluate_hole_shaft_fit(
        bore_d,
        fit_code if fit_code.lower() != "nominal" else None,
        nominal_clearance_mm=(2.0 * clr_rad) if fit_code.lower() == "nominal" else None,
    )

    # Bearing contact pressure p = Fr / (d * L_bear)
    L_bear = base_t + neck_h
    p_bear = fr_n / max(bore_d * L_bear, 1e-6)
    sf_bear = material["allowable_bearing_mpa"] / p_bear if p_bear > 1e-9 else 999.0

    # Shaft shear + bending under radial load at protruding tip
    overhang = 6.0
    sigma_shaft_b = 32.0 * (fr_n * overhang) / (math.pi * max(shaft_d, 1.0) ** 3)
    tau_shaft = (4.0 / 3.0) * fr_n / (math.pi * 0.25 * max(shaft_d, 1.0) ** 2)
    sigma_shaft_eq = math.hypot(sigma_shaft_b, math.sqrt(3.0) * tau_shaft)
    sf_shaft = material["yield_mpa"] / sigma_shaft_eq if sigma_shaft_eq > 1e-9 else 999.0

    # Neck hoop/bending estimate
    neck_wall = (neck_d - bore_d) / 2.0
    sigma_neck = fr_n / max(2.0 * max(neck_wall, 0.5) * L_bear, 1e-6)
    sf_neck = material["yield_mpa"] / sigma_neck if sigma_neck > 1e-9 else 999.0

    sigma_eq = max(sigma_shaft_eq, sigma_neck, p_bear)
    sf = min(sf_bear, sf_shaft, sf_neck)

    # Volumes
    vol_housing = (
        math.pi * 0.25 * (outer_d**2 - bore_d**2) * base_t
        + math.pi * 0.25 * (neck_d**2 - bore_d**2) * neck_h
        - 4.0 * math.pi * 0.25 * bolt_d**2 * base_t
    )
    vol_shaft = math.pi * 0.25 * (collar_d**2 * collar_h + shaft_d**2 * journal_l)
    total_vol = vol_housing + vol_shaft
    mass_kg = total_vol * material["density_kg_m3"] * 1e-9

    outer_margin = (outer_d - bolt_pcd - bolt_d) / 2.0
    inner_margin = (bolt_pcd - neck_d - bolt_d) / 2.0
    mfg_checks = [
        {
            "name": f"法兰安装孔外缘余量 ≥ {min_margin:g} mm",
            "actual_mm": round(outer_margin, 2),
            "limit_mm": round(min_margin, 2),
            "passed": outer_margin >= min_margin - 1e-6,
        },
        {
            "name": "螺栓孔至颈部外圆避让 ≥ 2.0 mm",
            "actual_mm": round(inner_margin, 2),
            "limit_mm": 2.0,
            "passed": inner_margin >= 2.0 - 1e-6,
        },
        {
            "name": "颈部径向壁厚 ≥ 4.0 mm",
            "actual_mm": round(neck_wall, 2),
            "limit_mm": 4.0,
            "passed": neck_wall >= 4.0 - 1e-6,
        },
        {
            "name": "孔轴配合间隙（非负间隙，确保360°自由旋转）",
            "actual_mm": round(clr_rad, 3),
            "limit_mm": 0.02,
            "passed": clr_rad >= 0.02 - 1e-9,
        },
    ]

    checks_failed = []
    if sf < min_sf:
        checks_failed.append("SAFETY_FACTOR_BELOW_LIMIT")
    if outer_margin < min_margin - 1e-6:
        checks_failed.append("EDGE_MARGIN_INSUFFICIENT")
    if any(not c["passed"] for c in mfg_checks):
        checks_failed.append("MANUFACTURING_CLEARANCE_FAILED")
    if fit_eval.get("status") in ("not_ingested", "invalid_fit_code"):
        checks_failed.append("FIT_TOLERANCE_NOT_INGESTED")

    return {
        "formula_basis": "滑动支承比压 p=Fr/(d·L) + 轴剪弯校核 + 颈部壁厚校核 + GB/T 1800.2/paired_fit 极限间隙核算",
        "load_summary": f"径向载荷 Fr={fr_n:g} N，支承孔 Ø{bore_d:g}×{L_bear:g} mm，配合 {fit_code}，单边名义间隙 {clr_rad:g} mm",
        "max_stress_mpa": round(sigma_eq, 2),
        "bearing_pressure_mpa": round(p_bear, 2),
        "allowable_bearing_mpa": round(material["allowable_bearing_mpa"], 2),
        "safety_factor": round(min(sf, 999.0), 3),
        "min_required_sf": round(min_sf, 3),
        "estimated_volume_mm3": round(total_vol, 2),
        "housing_volume_mm3": round(vol_housing, 2),
        "shaft_volume_mm3": round(vol_shaft, 2),
        "estimated_mass_kg": round(mass_kg, 4),
        "envelope_mm": [round(outer_d, 2), round(outer_d, 2), round(collar_h + journal_l, 2)],
        "outer_margin_mm": round(outer_margin, 2),
        "fit_check": fit_eval,
        "manufacturing_checks": mfg_checks,
        "analytical_passed": not checks_failed,
        "failure_codes": checks_failed,
        "caveats": [
            "名义装配间隙与 360° 旋转采样属几何运动学验证，不替代装配接触有限元分析与润滑磨损寿命评估。"
        ],
    }


# ---------------------------------------------------------------------------
# Case 5: Bearing Pedestal Block (single part · GB/T 276 housing + load)
# ---------------------------------------------------------------------------

def _pedestal_build_instruction(p: dict[str, Any], name: str) -> dict[str, Any]:
    _code, _d_brg, D_brg, w_brg = _shaft_resolve_bearing(p)
    center_h = round(float(p["center_h"]), 4)
    base_t = round(float(p["base_t"]), 4)
    wall = round(float(p["housing_wall"]), 4)
    housing_w = round(max(w_brg, float(p["housing_w"])), 4)
    pitch_x = round(float(p["mount_pitch_x"]), 4)
    bolt_spec = str(p["bolt_spec"]).upper().strip()
    bolt_clr = gb_data.clearance_hole_diameter(bolt_spec, "medium")
    if bolt_clr is None:
        raise ValueError(f"不支持的底座安装螺栓规格：{bolt_spec}")

    block_w = round(D_brg + 2.0 * wall, 4)
    total_h = round(center_h + D_brg / 2.0 + wall, 4)
    base_len = round(pitch_x + max(3.0 * bolt_clr, 28.0), 4)
    half_b = round(base_len / 2.0, 4)
    half_k = round(block_w / 2.0, 4)

    pts = [
        [-half_b, 0.0],
        [half_b, 0.0],
        [half_b, base_t],
        [half_k, base_t],
        [half_k, total_h],
        [-half_k, total_h],
        [-half_k, base_t],
        [-half_b, base_t],
    ]
    features: list[dict[str, Any]] = [
        {
            "id": "F1",
            "op": "extrude",
            "plane": "front",
            "profile": {"type": "polygon", "points": pts},
            "depth": housing_w,
        },
        {
            "id": "H_BEARING",
            "op": "hole",
            "type": "simple",
            "on": "F1.top",
            "diameter": D_brg,
            "positions": [[0.0, center_h]],
            "through": True,
        },
        {
            "id": "C_MOUNT1",
            "op": "cut",
            "plane": "top",
            "from_plane": True,
            "start_offset": round(base_t + 2.0, 4),
            "depth": round(base_t + 4.0, 4),
            "reverse": False,
            "profile": {"type": "circle", "cx": round(-pitch_x / 2.0, 4), "cy": round(housing_w / 2.0, 4), "r": round(bolt_clr / 2.0, 4)},
        },
        {
            "id": "C_MOUNT2",
            "op": "cut",
            "plane": "top",
            "from_plane": True,
            "start_offset": round(base_t + 2.0, 4),
            "depth": round(base_t + 4.0, 4),
            "reverse": False,
            "profile": {"type": "circle", "cx": round(pitch_x / 2.0, 4), "cy": round(housing_w / 2.0, 4), "r": round(bolt_clr / 2.0, 4)},
        },
    ]
    return {"version": "2.0", "unit": "mm", "name": name, "features": features}


def _pedestal_analyze(
    p: dict[str, Any],
    material: dict[str, Any],
    loads: dict[str, Any],
    limits: dict[str, Any],
) -> dict[str, Any]:
    code, d_brg, D_brg, w_brg = _shaft_resolve_bearing(p)
    center_h = float(p["center_h"])
    base_t = float(p["base_t"])
    wall = float(p["housing_wall"])
    housing_w = float(p["housing_w"])
    pitch_x = float(p["mount_pitch_x"])
    bolt_spec = str(p["bolt_spec"]).upper().strip()
    bolt_grade = str(p.get("bolt_grade") or "8.8")
    bolt_clr = gb_data.clearance_hole_diameter(bolt_spec, "medium") or 11.0

    block_w = D_brg + 2.0 * wall
    total_h = center_h + D_brg / 2.0 + wall
    base_len = pitch_x + max(3.0 * bolt_clr, 28.0)

    fr_n = abs(_num(loads.get("radial_load_n"), 4500.0))
    fa_n = abs(_num(loads.get("axial_load_n"), 800.0))
    min_sf = _num(limits.get("min_safety_factor"), 2.0)

    # Bearing outer-ring contact pressure & ring hoop tension
    p_contact = fr_n / max(D_brg * w_brg, 1e-6)
    sigma_ring = fr_n / max(2.0 * wall * housing_w, 1e-6)
    # Foot bending under radial uplift / overturning
    foot_lever = max((pitch_x - block_w) / 2.0, 4.0)
    sigma_foot = (6.0 * (fr_n / 2.0) * foot_lever) / max(housing_w * base_t**2, 1e-6)
    # Axial overturning bending at upright root
    sigma_axial_root = (6.0 * fa_n * max(center_h - base_t, 5.0)) / max(block_w * housing_w**2, 1e-6)

    sigma_eq = max(sigma_ring, sigma_foot, sigma_axial_root)
    sf = min(
        material["yield_mpa"] / sigma_eq if sigma_eq > 1e-9 else 999.0,
        material["allowable_bearing_mpa"] / p_contact if p_contact > 1e-9 else 999.0,
    )

    bolt_chk = matlib.check_bolt_group(
        bolt_spec, 2, bolt_grade,
        axial_total_n=fr_n, shear_total_n=fa_n, min_sf=min_sf,
    )

    vol_mm3 = (
        housing_w * (base_len * base_t + block_w * (total_h - base_t) - math.pi * 0.25 * D_brg**2)
        - 2.0 * math.pi * 0.25 * bolt_clr**2 * base_t
    )
    mass_kg = vol_mm3 * material["density_kg_m3"] * 1e-9

    side_clear = (pitch_x - block_w - bolt_clr) / 2.0
    foot_edge = (base_len - pitch_x - bolt_clr) / 2.0
    bottom_wall = center_h - D_brg / 2.0 - base_t
    mfg_checks = [
        {
            "name": f"轴承座宽 ≥ 轴承宽度 B ({w_brg:g} mm)",
            "actual_mm": round(housing_w, 2),
            "limit_mm": round(w_brg, 2),
            "passed": housing_w >= w_brg - 1e-6,
        },
        {
            "name": "轴承座环壁厚 ≥ max(6, 0.14×D)",
            "actual_mm": round(wall, 2),
            "limit_mm": round(max(6.0, 0.14 * D_brg), 2),
            "passed": wall >= max(6.0, 0.14 * D_brg) - 1e-6,
        },
        {
            "name": "底脚螺栓与立座侧壁扳手避让 ≥ 6.0 mm",
            "actual_mm": round(side_clear, 2),
            "limit_mm": 6.0,
            "passed": side_clear >= 6.0 - 1e-6,
        },
        {
            "name": "轴承孔底缘高于底板上表面 ≥ 3.0 mm",
            "actual_mm": round(bottom_wall, 2),
            "limit_mm": 3.0,
            "passed": bottom_wall >= 3.0 - 1e-6,
        },
    ]

    fit_code = str(p.get("fit_code") or "H7/h6").strip()
    fit_eval = matlib.evaluate_hole_shaft_fit(D_brg, fit_code) if fit_code else None

    checks_failed = []
    if sf < min_sf:
        checks_failed.append("SAFETY_FACTOR_BELOW_LIMIT")
    if not bolt_chk["passed"]:
        checks_failed.append("BOLT_GROUP_SAFETY_BELOW_LIMIT")
    if any(not c["passed"] for c in mfg_checks):
        checks_failed.append("MANUFACTURING_CLEARANCE_FAILED")

    return {
        "formula_basis": "轴承外圈支承比压 + 环壁拉伸 + 底脚/立座抗弯初算 + GB/T 276 轴承座尺寸链",
        "load_summary": f"径向力 Fr={fr_n:g} N，轴向力 Fa={fa_n:g} N，配套 GB/T 276 {code}（d=Ø{d_brg:g}, D=Ø{D_brg:g}, B={w_brg:g}）",
        "max_stress_mpa": round(sigma_eq, 2),
        "bearing_pressure_mpa": round(p_contact, 2),
        "safety_factor": round(min(sf, 999.0), 3),
        "min_required_sf": round(min_sf, 3),
        "estimated_volume_mm3": round(vol_mm3, 2),
        "estimated_mass_kg": round(mass_kg, 4),
        "envelope_mm": [round(base_len, 2), round(total_h, 2), round(housing_w, 2)],
        "outer_margin_mm": round(min(side_clear, foot_edge), 2),
        "bolt_check": bolt_chk,
        "fit_check": fit_eval,
        "manufacturing_checks": mfg_checks,
        "analytical_passed": not checks_failed,
        "failure_codes": checks_failed,
        "caveats": [
            "解析初算按刚性底座支承与均布接触压力计，不含轴承外圈过盈/游隙非线性与地脚螺栓预紧分析。"
        ],
    }


# ---------------------------------------------------------------------------
# Case 6: 3-Part Bearing + Pedestal + Stepped Drive Shaft Assembly (4 mates + 360°)
# ---------------------------------------------------------------------------

def _bearing_shaft_asm_build_bundle(p: dict[str, Any], name: str) -> dict[str, Any]:
    _code, d_brg, D_brg, w_brg = _shaft_resolve_bearing(p)
    center_h = round(float(p["center_h"]), 4)
    base_t = round(float(p["base_t"]), 4)
    wall = round(float(p["housing_wall"]), 4)
    housing_w = round(max(w_brg, float(p["housing_w"])), 4)
    drive_d = round(float(p["drive_d"]), 4)
    drive_len = round(float(p["drive_len"]), 4)
    shoulder_d = round(float(p["shoulder_d"]), 4)
    shoulder_len = round(float(p.get("shoulder_len", 10.0)), 4)

    # 1) Pedestal housing (reuses verified inverted-T pedestal geometry)
    pedestal_instr = _pedestal_build_instruction(p, f"{name}_pedestal")

    # 2) GB/T 276 bearing envelope (0.05 mm radial CAD clearance on OD for rigid zero-interference audit)
    D_cad = round(D_brg - 0.1, 4)
    bearing_instr = {
        "version": "2.0",
        "unit": "mm",
        "name": f"{name}_bearing",
        "features": [
            {"id": "B1", "op": "extrude", "plane": "front",
             "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(D_cad / 2.0, 4)}, "depth": w_brg},
            {"id": "B_BORE", "op": "hole", "type": "simple", "on": "B1.top",
             "diameter": d_brg, "positions": [[0.0, 0.0]], "through": True},
        ],
    }

    # 3) 3-stage coaxial drive shaft (0.05 mm radial CAD clearance in bearing bore)
    journal_d = round(d_brg - 0.1, 4)
    journal_len = round(housing_w + 12.0, 4)
    shaft_instr = {
        "version": "2.0",
        "unit": "mm",
        "name": f"{name}_shaft",
        "features": [
            {"id": "S1", "op": "extrude", "plane": "front",
             "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(drive_d / 2.0, 4)}, "depth": drive_len},
            {"id": "S2", "op": "extrude", "on": "S1.top",
             "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(shoulder_d / 2.0, 4)}, "depth": shoulder_len},
            {"id": "S3", "op": "extrude", "on": "S2.top",
             "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(journal_d / 2.0, 4)}, "depth": journal_len},
        ],
    }

    def _pose_rot_z(deg: float, tx_mm: float, ty_mm: float, tz_mm: float) -> list[float]:
        rad = math.radians(deg)
        c, s = math.cos(rad), math.sin(rad)
        return [
            round(c, 12), round(s, 12), 0.0,
            round(-s, 12), round(c, 12), 0.0,
            0.0, 0.0, 1.0,
            round(tx_mm / 1000.0, 9), round(ty_mm / 1000.0, 9), round(tz_mm / 1000.0, 9),
            1.0, 0.0, 0.0, 0.0,
        ]

    id_pose = _pose_rot_z(0.0, 0.0, 0.0, 0.0)
    brg_pose = _pose_rot_z(0.0, 0.0, center_h, 0.0)
    shaft_z0 = -(drive_len + shoulder_len)
    shaft_pose0 = _pose_rot_z(0.0, 0.0, center_h, shaft_z0)

    ped_face_y = round(center_h + D_brg / 2.0 + wall / 2.0, 4)
    brg_face_y = round(center_h + (d_brg + D_cad) / 4.0, 4)
    shld_pick_y = round(center_h + (d_brg + min(shoulder_d, D_cad)) / 4.0, 4)

    mates = [
        {
            "name": "M1_Pedestal_Bearing_Concentric",
            "type": "concentric",
            "a": {
                "component": "pedestal_1",
                "kind": "cylinder",
                "origin_mm": [0.0, center_h, round(housing_w / 2.0, 4)],
                "axis": [0.0, 0.0, 1.0],
                "radius_mm": round(D_brg / 2.0, 4),
            },
            "b": {
                "component": "bearing_1",
                "kind": "cylinder",
                "origin_mm": [0.0, center_h, round(w_brg / 2.0, 4)],
                "axis": [0.0, 0.0, 1.0],
                "radius_mm": round(D_cad / 2.0, 4),
            },
        },
        {
            "name": "M2_Pedestal_Bearing_Flush",
            "type": "coincident",
            "flip": False,
            "a": {
                "component": "pedestal_1",
                "kind": "plane",
                "origin_mm": [0.0, ped_face_y, 0.0],
                "axis": [0.0, 0.0, -1.0],
            },
            "b": {
                "component": "bearing_1",
                "kind": "plane",
                "origin_mm": [0.0, brg_face_y, 0.0],
                "axis": [0.0, 0.0, -1.0],
            },
        },
        {
            "name": "M3_Bearing_Shaft_Concentric",
            "type": "concentric",
            "a": {
                "component": "bearing_1",
                "kind": "cylinder",
                "origin_mm": [0.0, center_h, round(w_brg / 2.0, 4)],
                "axis": [0.0, 0.0, 1.0],
                "radius_mm": round(d_brg / 2.0, 4),
            },
            "b": {
                "component": "shaft_1",
                "kind": "cylinder",
                "origin_mm": [0.0, center_h, round(w_brg / 2.0, 4)],
                "axis": [0.0, 0.0, 1.0],
                "radius_mm": round(journal_d / 2.0, 4),
            },
        },
        {
            "name": "M4_Bearing_Shaft_Shoulder",
            "type": "coincident",
            "flip": True,
            "a": {
                "component": "bearing_1",
                "kind": "plane",
                "origin_mm": [0.0, shld_pick_y, 0.0],
                "axis": [0.0, 0.0, -1.0],
            },
            "b": {
                "component": "shaft_1",
                "kind": "plane",
                "origin_mm": [0.0, shld_pick_y, 0.0],
                "axis": [0.0, 0.0, 1.0],
            },
        },
    ]

    motion_poses = [
        {
            "label": f"rot_{deg:03d}deg",
            "driver": "shaft_1",
            "targets": {
                "pedestal_1": list(id_pose),
                "bearing_1": list(brg_pose),
                "shaft_1": _pose_rot_z(float(deg), 0.0, center_h, shaft_z0),
            },
            "check_interference": True,
        }
        for deg in (0, 45, 90, 135, 180, 225, 270, 315, 360)
    ]

    return {
        "parts": {
            "pedestal": pedestal_instr,
            "bearing": bearing_instr,
            "shaft": shaft_instr,
        },
        "assembly_template": {
            "name": name,
            "top_assembly": "assembly.SLDASM",
            "top_parts": [
                {"alias": "pedestal_1", "file": "pedestal.sldprt", "fixed": True, "pose": id_pose},
                {"alias": "bearing_1", "file": "bearing.sldprt", "fixed": False, "pose": brg_pose},
                {"alias": "shaft_1", "file": "shaft.sldprt", "fixed": False, "pose": shaft_pose0},
            ],
            "subassemblies": [],
            "mates": mates,
            "motion_poses": motion_poses,
            "stackup_checks": [
                {
                    "name": "bearing_housing_radial_clearance",
                    "lhs_mm": [D_brg],
                    "rhs_mm": [D_cad, 0.1],
                    "tol_mm": 0.001,
                },
                {
                    "name": "shaft_bearing_radial_clearance",
                    "lhs_mm": [d_brg],
                    "rhs_mm": [journal_d, 0.1],
                    "tol_mm": 0.001,
                },
            ],
        },
    }


def _bearing_shaft_asm_analyze(
    p: dict[str, Any],
    material: dict[str, Any],
    loads: dict[str, Any],
    limits: dict[str, Any],
) -> dict[str, Any]:
    code, d_brg, D_brg, w_brg = _shaft_resolve_bearing(p)
    ped_ana = _pedestal_analyze(p, material, loads, limits)

    drive_d = float(p["drive_d"])
    drive_len = float(p["drive_len"])
    shoulder_d = float(p["shoulder_d"])
    shoulder_len = float(p.get("shoulder_len", 10.0))
    housing_w = float(p["housing_w"])
    journal_d = d_brg - 0.1
    journal_len = housing_w + 12.0
    D_cad = D_brg - 0.1

    torque_nm = abs(_num(loads.get("torque_nm"), 40.0))
    fr_n = abs(_num(loads.get("radial_load_n"), 3200.0))
    min_sf = _num(limits.get("min_safety_factor"), 2.0)
    max_twist = _num(limits.get("max_twist_deg_per_m"), 1.0)

    # Shaft combined torsion + overhang bending at bearing face
    T_nmm = torque_nm * 1000.0
    arm = shoulder_len + drive_len * 0.5
    M_nmm = fr_n * arm
    sigma_sh_b = 32.0 * M_nmm / (math.pi * max(drive_d, 1.0) ** 3)
    tau_sh_t = 16.0 * T_nmm / (math.pi * max(drive_d, 1.0) ** 3)
    sigma_sh_eq = math.hypot(sigma_sh_b, math.sqrt(3.0) * tau_sh_t)
    sf_shaft = material["yield_mpa"] / sigma_sh_eq if sigma_sh_eq > 1e-9 else 999.0

    g_mpa = material["G_gpa"] * 1000.0
    j_drive = math.pi * drive_d**4 / 32.0
    twist_deg_m = math.degrees((T_nmm / (g_mpa * j_drive)) * 1000.0)

    # Dual GB/T 1800.1/2 fit checks: shaft/inner-ring + housing/outer-ring
    shaft_fit_code = str(p.get("shaft_fit_code") or "H7/k6").strip()
    housing_fit_code = str(p.get("fit_code") or "H7/h6").strip()
    fit_shaft = matlib.evaluate_hole_shaft_fit(d_brg, shaft_fit_code)
    fit_housing = matlib.evaluate_hole_shaft_fit(D_brg, housing_fit_code)

    kt_info = matlib.estimate_stress_concentration(
        "stepped_shaft", fillet_r_mm=0.0, section_mm=d_brg, step_ratio=shoulder_d / max(d_brg, 1.0)
    )

    vol_brg = math.pi * 0.25 * (D_cad**2 - d_brg**2) * w_brg
    vol_shaft = math.pi * 0.25 * (drive_d**2 * drive_len + shoulder_d**2 * shoulder_len + journal_d**2 * journal_len)
    total_vol = ped_ana["estimated_volume_mm3"] + vol_brg + vol_shaft
    total_mass = total_vol * material["density_kg_m3"] * 1e-9

    shoulder_step = (shoulder_d - d_brg) / 2.0
    max_step = (D_cad - d_brg) * 0.42
    mfg_checks = list(ped_ana["manufacturing_checks"]) + [
        {
            "name": f"轴肩单边定位高度 ∈ [2.5, {max_step:.1f}] mm（不挡轴承外圈）",
            "actual_mm": round(shoulder_step, 2),
            "limit_mm": 2.5,
            "passed": (2.5 - 1e-6 <= shoulder_step <= max_step + 1e-6),
        },
        {
            "name": "伸出端直径 ≤ 轴承内径（确保轴承可装入）",
            "actual_mm": round(drive_d, 2),
            "limit_mm": round(d_brg, 2),
            "passed": drive_d <= d_brg + 1e-6,
        },
    ]

    sigma_eq = max(ped_ana["max_stress_mpa"], sigma_sh_eq)
    sf = min(ped_ana["safety_factor"], sf_shaft)

    checks_failed = list(ped_ana["failure_codes"])
    if sf < min_sf and "SAFETY_FACTOR_BELOW_LIMIT" not in checks_failed:
        checks_failed.append("SAFETY_FACTOR_BELOW_LIMIT")
    if twist_deg_m > max_twist:
        checks_failed.append("TORSIONAL_TWIST_EXCEEDS_LIMIT")
    if any(not c["passed"] for c in mfg_checks) and "MANUFACTURING_CLEARANCE_FAILED" not in checks_failed:
        checks_failed.append("MANUFACTURING_CLEARANCE_FAILED")
    if fit_shaft.get("status") in ("not_ingested", "invalid_fit_code") or fit_housing.get("status") in ("not_ingested", "invalid_fit_code"):
        checks_failed.append("FIT_TOLERANCE_NOT_INGESTED")

    ped_env = ped_ana["envelope_mm"]
    total_z = round(drive_len + shoulder_len + journal_len, 2)

    return {
        "formula_basis": "3件轴系总成综合解析：圆轴弯扭+扭角+Kt + 支座比压/环壁/底脚抗弯 + 双配合(GB/T 1800.1/2)",
        "load_summary": f"扭矩 T={torque_nm:g} N·m，径向力 Fr={fr_n:g} N，配套 GB/T 276 {code}（轴配 {shaft_fit_code} / 座配 {housing_fit_code}）",
        "max_stress_mpa": round(sigma_eq, 2),
        "peak_stress_est_mpa": round(sigma_sh_eq * kt_info["kt"], 2),
        "kt_estimate": kt_info,
        "bearing_pressure_mpa": ped_ana["bearing_pressure_mpa"],
        "twist_deg_per_m": round(twist_deg_m, 4),
        "max_allowed_twist_deg_per_m": round(max_twist, 4),
        "safety_factor": round(min(sf, 999.0), 3),
        "min_required_sf": round(min_sf, 3),
        "estimated_volume_mm3": round(total_vol, 2),
        "estimated_mass_kg": round(total_mass, 4),
        "envelope_mm": [ped_env[0], ped_env[1], total_z],
        "outer_margin_mm": ped_ana["outer_margin_mm"],
        "bolt_check": ped_ana["bolt_check"],
        "fit_check": fit_shaft,
        "housing_fit_check": fit_housing,
        "manufacturing_checks": mfg_checks,
        "analytical_passed": not checks_failed,
        "failure_codes": checks_failed,
        "caveats": [
            f"轴肩 Kt≈{kt_info['kt']}；3 件总成刚体 360° 采样采用 0.05 mm 径向 CAD 间隙包络，真实轴承滚道接触与温升预紧需独立 FEA 复核。"
        ],
    }


# ---------------------------------------------------------------------------
# Built-in Engineering Case Registry
# ---------------------------------------------------------------------------

BUILTIN_CASES: dict[str, dict[str, Any]] = {
    "cantilever_mount_bracket": {
        "id": "cantilever_mount_bracket",
        "title": "L 型载荷悬臂安装支座",
        "kind": "part",
        "source": "工程机械结构设计通用案例库 · GB/T 5277 / GB/T 3098.1 / GB/T 6403.4",
        "function": "cantilever_load_support",
        "function_label": "悬臂垂直载荷支承（墙面螺栓固定）",
        "load_modes": ["bending", "shear", "bolt_prying"],
        "summary": "L 型悬臂承重支座，含可选中央三角加强筋、双墙面螺栓通孔与悬臂端加载孔，按弯剪等效应力与挠度自动比选。",
        "limitations": [
            "仅覆盖静态悬臂垂直载荷的解析初算；冲击、疲劳与根部局部应力集中需独立 FEA 校核。",
            "加强筋按单中央三角筋建模，双侧筋或焊接坡口不在本案例几何模板内。",
        ],
        "default_material": "Q235B",
        "default_loads": {"vertical_load_n": 1800.0},
        "default_limits": {"min_safety_factor": 1.8, "max_deflection_mm": 0.35, "max_mass_kg": 3.0},
        "default_envelope": {"max_x_mm": 180.0, "max_y_mm": 140.0, "max_z_mm": 120.0},
        "default_interface": {
            "base_width": 90.0,
            "wall_h": 78.0,
            "arm_reach": 85.0,
            "load_hole_d": 12.0,
            "wall_bolt_spec": "M8",
            "bolt_grade": "8.8",
        },
        "default_variants": {
            "plate_t": [8.0, 10.0, 12.0],
            "rib_t": [0.0, 8.0],
        },
        "parameter_bounds": {
            "base_width": [44.0, 300.0],
            "wall_h": [45.0, 260.0],
            "arm_reach": [35.0, 250.0],
            "plate_t": [5.0, 30.0],
            "rib_t": [0.0, 25.0],
            "load_hole_d": [5.0, 40.0],
        },
        "interface_fields": [
            {"key": "base_width", "label": "支座宽度 B", "unit": "mm", "type": "number"},
            {"key": "wall_h", "label": "立板高度 H", "unit": "mm", "type": "number"},
            {"key": "arm_reach", "label": "载荷悬臂距 L", "unit": "mm", "type": "number"},
            {"key": "load_hole_d", "label": "载荷加载孔径", "unit": "mm", "type": "number"},
            {"key": "wall_bolt_spec", "label": "墙面固定螺栓", "unit": "", "type": "select", "options": ["M6", "M8", "M10", "M12"]},
            {"key": "bolt_grade", "label": "螺栓性能等级", "unit": "", "type": "select", "options": ["4.8", "8.8", "10.9", "12.9"]},
        ],
        "variant_fields": [
            {"key": "plate_t", "label": "候选板厚序列", "unit": "mm"},
            {"key": "rib_t", "label": "候选加强筋厚序列（0=无筋）", "unit": "mm"},
        ],
        "load_fields": [
            {"key": "vertical_load_n", "label": "悬臂端垂直载荷 F", "unit": "N"},
        ],
        "limit_fields": [
            {"key": "min_safety_factor", "label": "最小解析安全系数", "unit": ""},
            {"key": "max_deflection_mm", "label": "允许最大端挠度", "unit": "mm"},
            {"key": "max_mass_kg", "label": "最大质量上限", "unit": "kg"},
        ],
        "build_instruction": _cantilever_build_instruction,
        "analyze": _cantilever_analyze,
    },
    "stepped_drive_shaft": {
        "id": "stepped_drive_shaft",
        "title": "阶梯传动轴（挂接 GB/T 276 轴承）",
        "kind": "part",
        "source": "机械设计轴系通用案例库 · GB/T 276-2013 / GB/T 1800.2-2020",
        "function": "torque_transmission_shaft",
        "function_label": "扭矩传递与双轴承支承传动轴",
        "load_modes": ["torsion", "bending"],
        "summary": "四段式阶梯传动轴，输入 GB/T 276 轴承型号自动锁定轴颈与轴肩定位约束，按弯扭复合强度与扭转刚度多候选比选。",
        "limitations": [
            "按光滑阶梯圆轴静态弯扭初算，不含键槽/花键/退刀槽应力集中与高周疲劳寿命校核。",
        ],
        "default_material": "45_QT",
        "default_loads": {"torque_nm": 45.0, "radial_load_n": 1600.0},
        "default_limits": {"min_safety_factor": 2.0, "max_twist_deg_per_m": 1.0, "max_mass_kg": 4.0},
        "default_envelope": {"max_x_mm": 90.0, "max_y_mm": 90.0, "max_z_mm": 260.0},
        "default_interface": {
            "bearing_code": "6205",
            "drive_len": 35.0,
            "main_span": 80.0,
            "fit_code": "H7/js6",
        },
        "default_variants": {
            "drive_d": [18.0, 22.0, 25.0],
            "shoulder_d": [32.0, 36.0],
        },
        "parameter_bounds": {
            "drive_d": [10.0, 80.0],
            "drive_len": [15.0, 150.0],
            "shoulder_d": [16.0, 140.0],
            "main_span": [20.0, 400.0],
        },
        "interface_fields": [
            {"key": "bearing_code", "label": "支承轴承型号 (GB/T 276)", "unit": "", "type": "select", "options": ["6004", "6204", "6205", "6206", "6207", "6208", "6305", "6306"]},
            {"key": "drive_len", "label": "输出轴伸长度", "unit": "mm", "type": "number"},
            {"key": "main_span", "label": "主段跨距", "unit": "mm", "type": "number"},
            {"key": "fit_code", "label": "轴承内圈配合", "unit": "", "type": "select", "options": ["H7/k6", "H7/js6", "H7/m6", "H7/n6", "H7/h6", "K7/h6"]},
        ],
        "variant_fields": [
            {"key": "drive_d", "label": "候选轴伸直径序列", "unit": "mm"},
            {"key": "shoulder_d", "label": "候选定位轴肩直径序列", "unit": "mm"},
        ],
        "load_fields": [
            {"key": "torque_nm", "label": "传递扭矩 T", "unit": "N·m"},
            {"key": "radial_load_n", "label": "跨中径向力 Fr", "unit": "N"},
        ],
        "limit_fields": [
            {"key": "min_safety_factor", "label": "最小解析安全系数", "unit": ""},
            {"key": "max_twist_deg_per_m", "label": "允许扭转角上限", "unit": "°/m"},
            {"key": "max_mass_kg", "label": "最大质量上限", "unit": "kg"},
        ],
        "build_instruction": _shaft_build_instruction,
        "analyze": _shaft_analyze,
    },
    "bolted_flange_coupling": {
        "id": "bolted_flange_coupling",
        "title": "螺栓连接安装法兰盘",
        "kind": "part",
        "source": "法兰接口标准案例库 · GB/T 5277 / GB/T 3098.1",
        "function": "flange_mounting_interface",
        "function_label": "圆形螺栓法兰连接（拉扭载荷接口）",
        "load_modes": ["axial", "torsion", "bolt_shear"],
        "summary": "带可选中央凸台的圆形螺栓法兰盘，锁定中心孔与分度圆接口，按螺栓拉剪安全系数、环板弯曲、外缘余量与扳手空间综合寻优。",
        "limitations": [
            "解析初算按均布螺栓与环板弯曲计，不含法兰垫片密封比压与偏心撬力有限元分析。",
        ],
        "default_material": "45_QT",
        "default_loads": {"axial_load_n": 8000.0, "torque_nm": 150.0},
        "default_limits": {"min_safety_factor": 1.8, "min_edge_margin_mm": 5.0, "max_mass_kg": 3.5},
        "default_envelope": {"max_x_mm": 140.0, "max_y_mm": 140.0, "max_z_mm": 45.0},
        "default_interface": {
            "bore_d": 28.0,
            "bolt_pcd": 82.0,
            "bolt_count": 6,
            "bolt_spec": "M8",
            "bolt_grade": "8.8",
            "hub_d": 48.0,
        },
        "default_variants": {
            "outer_d": [100.0, 108.0, 116.0],
            "thickness": [10.0, 14.0],
            "hub_h": [0.0, 12.0],
        },
        "parameter_bounds": {
            "outer_d": [50.0, 400.0],
            "thickness": [6.0, 60.0],
            "bore_d": [8.0, 260.0],
            "bolt_pcd": [30.0, 360.0],
            "hub_h": [0.0, 80.0],
            "hub_d": [16.0, 300.0],
        },
        "interface_fields": [
            {"key": "bore_d", "label": "中心通孔径", "unit": "mm", "type": "number"},
            {"key": "bolt_pcd", "label": "螺栓分度圆 PCD", "unit": "mm", "type": "number"},
            {"key": "bolt_count", "label": "均布螺栓数", "unit": "个", "type": "select", "options": ["4", "6", "8"]},
            {"key": "bolt_spec", "label": "连接螺栓规格", "unit": "", "type": "select", "options": ["M6", "M8", "M10", "M12"]},
            {"key": "bolt_grade", "label": "螺栓性能等级", "unit": "", "type": "select", "options": ["4.8", "8.8", "10.9", "12.9"]},
            {"key": "hub_d", "label": "中央凸台外径", "unit": "mm", "type": "number"},
        ],
        "variant_fields": [
            {"key": "outer_d", "label": "候选法兰外径序列", "unit": "mm"},
            {"key": "thickness", "label": "候选法兰厚度序列", "unit": "mm"},
            {"key": "hub_h", "label": "候选凸台高度序列（0=平板）", "unit": "mm"},
        ],
        "load_fields": [
            {"key": "axial_load_n", "label": "轴向拉力 Fa", "unit": "N"},
            {"key": "torque_nm", "label": "传递扭矩 T", "unit": "N·m"},
        ],
        "limit_fields": [
            {"key": "min_safety_factor", "label": "最小解析安全系数", "unit": ""},
            {"key": "min_edge_margin_mm", "label": "最小外缘孔边距", "unit": "mm"},
            {"key": "max_mass_kg", "label": "最大质量上限", "unit": "kg"},
        ],
        "build_instruction": _flange_build_instruction,
        "analyze": _flange_analyze,
    },
    "coaxial_housing_shaft_assembly": {
        "id": "coaxial_housing_shaft_assembly",
        "title": "同轴定位法兰座与轴总成（2 件装配 + 360° 旋转核验）",
        "kind": "assembly",
        "source": "M4 同轴定位装配基准升级版 · GB/T 1800.2-2020 / paired_fit",
        "function": "coaxial_shaft_location",
        "function_label": "同轴孔轴定位与旋转支承装配体",
        "load_modes": ["radial_bearing", "fit_clearance", "rotary_motion"],
        "summary": "继承并通用化 M4 阶梯法兰定位基准：联动生成法兰套筒座 + 带止口轴 2 个原生零件、同心+端面贴合 2 条原生配合与 9 姿态 360° 旋转干涉核验，同步输出 GB/T 1800.2 极限配合间隙。",
        "limitations": [
            "装配配合与 360° 采样仅验证刚体几何无干涉与自由度；接触摩擦、温升变形及疲劳承载需外部 FEA 独立核验。",
        ],
        "default_material": "45_QT",
        "default_loads": {"radial_load_n": 2400.0},
        "default_limits": {"min_safety_factor": 2.0, "min_edge_margin_mm": 4.0, "max_mass_kg": 2.5},
        "default_envelope": {"max_x_mm": 76.0, "max_y_mm": 76.0, "max_z_mm": 64.0},
        "default_interface": {
            "bore_d": 14.0,
            "bolt_pcd": 52.0,
            "bolt_d": 8.0,
            "base_t": 10.0,
            "neck_d": 38.0,
            "neck_h": 26.0,
            "collar_h": 8.0,
            "nominal_radial_clearance_mm": 0.1,
            "fit_code": "H7/h6",
        },
        "default_variants": {
            "outer_d": [66.0, 72.0, 74.0, 80.0],
        },
        "parameter_bounds": {
            "outer_d": [45.0, 220.0],
            "base_t": [6.0, 40.0],
            "neck_d": [18.0, 140.0],
            "neck_h": [10.0, 120.0],
            "bore_d": [8.0, 100.0],
            "bolt_pcd": [28.0, 190.0],
            "bolt_d": [4.0, 24.0],
            "nominal_radial_clearance_mm": [0.02, 1.0],
        },
        "interface_fields": [
            {"key": "bore_d", "label": "基准配合孔径", "unit": "mm", "type": "number"},
            {"key": "bolt_pcd", "label": "4 孔分度圆 PCD", "unit": "mm", "type": "number"},
            {"key": "bolt_d", "label": "安装通孔径", "unit": "mm", "type": "number"},
            {"key": "base_t", "label": "底座法兰厚度", "unit": "mm", "type": "number"},
            {"key": "neck_d", "label": "套筒颈部外径", "unit": "mm", "type": "number"},
            {"key": "neck_h", "label": "套筒颈部高度", "unit": "mm", "type": "number"},
            {"key": "nominal_radial_clearance_mm", "label": "单边名义装配间隙", "unit": "mm", "type": "number"},
            {"key": "fit_code", "label": "GB/T 1800.1/2 配合代号", "unit": "", "type": "select", "options": ["H7/g6", "H8/f7", "H7/h6", "H8/h7", "H7/js6", "H7/k6", "H7/s6", "nominal"]},
        ],
        "variant_fields": [
            {"key": "outer_d", "label": "候选法兰外径序列（可含拒绝对照）", "unit": "mm"},
        ],
        "load_fields": [
            {"key": "radial_load_n", "label": "径向支承载荷 Fr", "unit": "N"},
        ],
        "limit_fields": [
            {"key": "min_safety_factor", "label": "最小解析安全系数", "unit": ""},
            {"key": "min_edge_margin_mm", "label": "最小安装孔外缘余量", "unit": "mm"},
            {"key": "max_mass_kg", "label": "总成最大质量上限", "unit": "kg"},
        ],
        "build_assembly_bundle": _coaxial_build_assembly_bundle,
        "analyze": _coaxial_analyze,
    },
    "bearing_pedestal_block": {
        "id": "bearing_pedestal_block",
        "title": "立式滚动轴承支承座（挂接 GB/T 276）",
        "kind": "part",
        "source": "通用支承座工程案例库 · GB/T 276-2013 / GB/T 5277",
        "function": "bearing_pillow_support",
        "function_label": "滚动轴承立式支承与底座安装",
        "load_modes": ["radial_bearing", "axial", "bending"],
        "summary": "输入标准轴承型号自动锁定轴承孔径 D 与最小座宽 B，按轴承接触比压、环壁拉伸、底脚抗弯与地脚螺栓扳手避让多候选比选。",
        "limitations": [
            "为整体式立座简化结构（不含剖分瓦盖螺栓与油路槽），仅做静态解析初算。",
        ],
        "default_material": "HT250",
        "default_loads": {"radial_load_n": 4500.0, "axial_load_n": 800.0},
        "default_limits": {"min_safety_factor": 2.0, "max_mass_kg": 5.0},
        "default_envelope": {"max_x_mm": 180.0, "max_y_mm": 120.0, "max_z_mm": 50.0},
        "default_interface": {
            "bearing_code": "6205",
            "center_h": 54.0,
            "mount_pitch_x": 116.0,
            "bolt_spec": "M10",
            "bolt_grade": "8.8",
            "fit_code": "H7/h6",
        },
        "default_variants": {
            "base_t": [12.0, 16.0],
            "housing_wall": [10.0, 14.0],
            "housing_w": [22.0, 28.0],
        },
        "parameter_bounds": {
            "center_h": [25.0, 200.0],
            "base_t": [6.0, 45.0],
            "housing_wall": [5.0, 50.0],
            "housing_w": [10.0, 120.0],
            "mount_pitch_x": [60.0, 400.0],
        },
        "interface_fields": [
            {"key": "bearing_code", "label": "安装轴承型号 (GB/T 276)", "unit": "", "type": "select", "options": ["6004", "6204", "6205", "6206", "6207", "6208", "6305", "6306"]},
            {"key": "center_h", "label": "轴承中心高 H", "unit": "mm", "type": "number"},
            {"key": "mount_pitch_x", "label": "底脚安装孔距", "unit": "mm", "type": "number"},
            {"key": "bolt_spec", "label": "底脚安装螺栓", "unit": "", "type": "select", "options": ["M8", "M10", "M12", "M16"]},
            {"key": "bolt_grade", "label": "螺栓性能等级", "unit": "", "type": "select", "options": ["4.8", "8.8", "10.9", "12.9"]},
            {"key": "fit_code", "label": "轴承孔配合代号", "unit": "", "type": "select", "options": ["H7/h6", "H7/g6", "H7/js6", "K7/h6", "M7/h6"]},
        ],
        "variant_fields": [
            {"key": "base_t", "label": "候选底座厚度序列", "unit": "mm"},
            {"key": "housing_wall", "label": "候选座环壁厚序列", "unit": "mm"},
            {"key": "housing_w", "label": "候选轴承座宽度序列", "unit": "mm"},
        ],
        "load_fields": [
            {"key": "radial_load_n", "label": "径向轴承力 Fr", "unit": "N"},
            {"key": "axial_load_n", "label": "轴向推力 Fa", "unit": "N"},
        ],
        "limit_fields": [
            {"key": "min_safety_factor", "label": "最小解析安全系数", "unit": ""},
            {"key": "max_mass_kg", "label": "最大质量上限", "unit": "kg"},
        ],
        "build_instruction": _pedestal_build_instruction,
        "analyze": _pedestal_analyze,
    },
    "bearing_shaft_support_assembly": {
        "id": "bearing_shaft_support_assembly",
        "title": "轴承-支承座-传动轴 3 件轴系总成（4 配合 + 360° 旋转）",
        "kind": "assembly",
        "source": "多件机械轴系工程案例库 · GB/T 276-2013 / GB/T 1800.1-2020 / GB/T 5277",
        "function": "shaft_bearing_pedestal_system",
        "function_label": "多件滚动轴承立式轴系支承与扭矩传动总成",
        "load_modes": ["torsion", "radial_bearing", "axial", "rotary_motion"],
        "summary": "3 件式真实轴系装配总成（立式支承座 + GB/T 276 深沟球轴承包络 + 阶梯传动轴），自动生成 4 条原生 SolidWorks 配合、9 姿态 360° 零干涉旋转采样、轴/座双公差配合（H7/k6 + H7/h6）与 GB A3 总装工程图。",
        "limitations": [
            "轴承为精确内外径与宽度装配包络件（不含保持架/滚珠），刚体采样采用 0.05 mm 径向 CAD 间隙；滚动接触寿命 L10h 需另行校核。",
        ],
        "default_material": "45_QT",
        "default_loads": {"torque_nm": 40.0, "radial_load_n": 3200.0, "axial_load_n": 600.0},
        "default_limits": {"min_safety_factor": 2.0, "max_twist_deg_per_m": 1.0, "max_mass_kg": 4.5},
        "default_envelope": {"max_x_mm": 185.0, "max_y_mm": 120.0, "max_z_mm": 110.0},
        "default_interface": {
            "bearing_code": "6205",
            "center_h": 54.0,
            "mount_pitch_x": 116.0,
            "bolt_spec": "M10",
            "bolt_grade": "8.8",
            "drive_len": 30.0,
            "shoulder_d": 32.0,
            "shoulder_len": 10.0,
            "housing_w": 22.0,
            "shaft_fit_code": "H7/k6",
            "fit_code": "H7/h6",
        },
        "default_variants": {
            "drive_d": [18.0, 22.0, 25.0],
            "base_t": [14.0, 18.0],
            "housing_wall": [10.0, 14.0],
        },
        "parameter_bounds": {
            "center_h": [30.0, 200.0],
            "base_t": [8.0, 45.0],
            "housing_wall": [6.0, 50.0],
            "housing_w": [14.0, 120.0],
            "mount_pitch_x": [70.0, 400.0],
            "drive_d": [10.0, 80.0],
            "drive_len": [15.0, 120.0],
            "shoulder_d": [18.0, 140.0],
        },
        "interface_fields": [
            {"key": "bearing_code", "label": "轴承型号 (GB/T 276)", "unit": "", "type": "select", "options": ["6004", "6204", "6205", "6206", "6207", "6305"]},
            {"key": "center_h", "label": "轴系中心高 H", "unit": "mm", "type": "number"},
            {"key": "mount_pitch_x", "label": "底座安装孔距", "unit": "mm", "type": "number"},
            {"key": "bolt_spec", "label": "地脚螺栓规格", "unit": "", "type": "select", "options": ["M8", "M10", "M12"]},
            {"key": "drive_len", "label": "轴伸长度", "unit": "mm", "type": "number"},
            {"key": "shoulder_d", "label": "轴肩定位直径", "unit": "mm", "type": "number"},
            {"key": "housing_w", "label": "轴承座宽度", "unit": "mm", "type": "number"},
            {"key": "shaft_fit_code", "label": "轴-轴承内圈配合", "unit": "", "type": "select", "options": ["H7/k6", "H7/js6", "H7/m6", "H7/n6"]},
            {"key": "fit_code", "label": "座孔-轴承外圈配合", "unit": "", "type": "select", "options": ["H7/h6", "H7/g6", "H8/f7", "H7/js6"]},
        ],
        "variant_fields": [
            {"key": "drive_d", "label": "候选轴伸直径序列", "unit": "mm"},
            {"key": "base_t", "label": "候选底座厚度序列", "unit": "mm"},
            {"key": "housing_wall", "label": "候选座环壁厚序列", "unit": "mm"},
        ],
        "load_fields": [
            {"key": "torque_nm", "label": "轴传递扭矩 T", "unit": "N·m"},
            {"key": "radial_load_n", "label": "径向轴承载荷 Fr", "unit": "N"},
            {"key": "axial_load_n", "label": "轴向推力 Fa", "unit": "N"},
        ],
        "limit_fields": [
            {"key": "min_safety_factor", "label": "最小解析安全系数", "unit": ""},
            {"key": "max_twist_deg_per_m", "label": "允许扭转角上限", "unit": "°/m"},
            {"key": "max_mass_kg", "label": "3件总成质量上限", "unit": "kg"},
        ],
        "build_assembly_bundle": _bearing_shaft_asm_build_bundle,
        "analyze": _bearing_shaft_asm_analyze,
    },
}


def _public_builtin_case(case: dict[str, Any]) -> dict[str, Any]:
    return {
        k: v
        for k, v in case.items()
        if not callable(v)
    }


def load_archived_legacy_cases(project_root: Path = PROJECT_ROOT) -> list[dict[str, Any]]:
    """Read-only inspection of archived Oct 2026 M4 geometry evidence index (never modifies files)."""
    index_path = Path(project_root).resolve() / "output" / "m4_completion_20261028" / "case_evidence_index.json"
    if not index_path.is_file():
        return []
    try:
        data = json.loads(index_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    cases = data.get("cases")
    if not isinstance(cases, list):
        return []
    root = Path(project_root).resolve()
    out: list[dict[str, Any]] = []
    for row in cases:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        ev = row.get("evidence") or {}
        native_binding = ev.get("native") or {}
        rel = str(native_binding.get("path") or "")
        expected_sha = str(native_binding.get("sha256") or "")
        integrity_ok = False
        if rel and expected_sha:
            fp = (root / rel).resolve()
            if fp.is_relative_to(root) and fp.is_file():
                integrity_ok = _sha256_file(fp) == expected_sha
        out.append({
            "id": str(row["id"]),
            "family": str(row.get("family") or ""),
            "kind": "archived_geometry_benchmark",
            "origin": "legacy_m4_archive",
            "parameters": dict(row.get("parameters") or {}),
            "geometry_evidence_status": str(row.get("geometry_evidence_status") or "unknown"),
            "mechanical_status": str(row.get("mechanical_status") or "not_run"),
            "engineering_accepted": False,
            "native_path": rel,
            "native_sha256": expected_sha,
            "integrity_verified": integrity_ok,
            "applicability_note": str(row.get("applicability_note") or "历史归档受控几何案例；不含客户材料与工况。"),
        })
    return out


def _custom_store_path(custom_dir: Path | None = None) -> Path:
    base = Path(custom_dir).resolve() if custom_dir is not None else DEFAULT_CUSTOM_CASES_DIR
    return base / "custom_cases.json"


def load_custom_cases(custom_dir: Path | None = None) -> list[dict[str, Any]]:
    """Load user-registered reusable cases from persistent store."""
    store = _custom_store_path(custom_dir)
    if not store.is_file():
        return []
    try:
        data = json.loads(store.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    rows = data.get("cases") if isinstance(data, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def extract_custom_parametric_vars(instruction: dict[str, Any]) -> list[dict[str, Any]]:
    """Discover safe, editable numeric design parameters from any Schema v2 feature tree."""
    feats = instruction.get("features") if isinstance(instruction, dict) else None
    if not isinstance(feats, list):
        return []
    out: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    def _add(fid: str, field: str, label: str, val: Any, *, nested: str | None = None, low_floor: float = 0.5):
        if len(out) >= 8:
            return
        if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(val) or val <= 0:
            return
        v = round(float(val), 4)
        key = f"{fid}__{field}"
        if key in seen_keys:
            return
        seen_keys.add(key)
        lo = round(max(low_floor, v * 0.4), 2)
        hi = round(max(v * 2.5, v + 20.0), 2)
        out.append({
            "key": key,
            "feature_id": fid,
            "field": field,
            "nested": nested,
            "label": label,
            "default_value": v,
            "bounds": [lo, hi],
            "unit": "mm",
        })

    for idx, f in enumerate(feats):
        if not isinstance(f, dict):
            continue
        fid = str(f.get("id") or f"F{idx + 1}")
        op = str(f.get("op") or "").lower()
        if op == "extrude":
            _add(fid, "depth", f"{fid} 拉伸深度/厚度", f.get("depth"), low_floor=1.0)
            prof = f.get("profile") if isinstance(f.get("profile"), dict) else {}
            ptype = str(prof.get("type") or "").lower()
            if ptype == "rect":
                _add(fid, "w", f"{fid} 轮廓宽度 w", prof.get("w"), nested="profile", low_floor=4.0)
                _add(fid, "h", f"{fid} 轮廓高度 h", prof.get("h"), nested="profile", low_floor=4.0)
            elif ptype == "circle":
                _add(fid, "r", f"{fid} 外圆半径 r", prof.get("r"), nested="profile", low_floor=2.0)
        elif op == "rib":
            _add(fid, "thickness", f"{fid} 加强筋厚度", f.get("thickness"), low_floor=2.0)
        elif op == "hole" and not f.get("spec"):
            _add(fid, "diameter", f"{fid} 孔径", f.get("diameter"), low_floor=1.5)
        elif op == "fillet":
            _add(fid, "radius", f"{fid} 圆角半径", f.get("radius"), low_floor=0.5)
        elif op == "chamfer":
            _add(fid, "size", f"{fid} 倒角尺寸", f.get("size"), low_floor=0.5)
    return out


def _profile_area_mm2(profile: dict[str, Any]) -> float:
    if not isinstance(profile, dict):
        return 0.0
    pt = str(profile.get("type") or "").lower()
    if pt == "rect":
        return max(0.0, float(profile.get("w") or 0.0) * float(profile.get("h") or 0.0))
    if pt == "circle":
        r = float(profile.get("r") or 0.0)
        return max(0.0, math.pi * r * r)
    if pt == "polygon":
        pts = profile.get("points") or []
        if len(pts) >= 3:
            area2 = 0.0
            for i in range(len(pts)):
                x1, y1 = float(pts[i][0]), float(pts[i][1])
                x2, y2 = float(pts[(i + 1) % len(pts)][0]), float(pts[(i + 1) % len(pts)][1])
                area2 += x1 * y2 - x2 * y1
            return abs(area2) * 0.5
    return 0.0


def _estimate_custom_geometry(instr: dict[str, Any]) -> tuple[list[float], float, float]:
    """Return (envelope_mm [dx, dy, dz], estimated_volume_mm3, min_section_area_mm2) for any v2 part."""
    from core import workbench_assembly

    bounds = workbench_assembly._extract_part_bounds(instr)
    if bounds and len(bounds) == 6:
        dx = max(1.0, round(float(bounds[3] - bounds[0]), 2))
        dy = max(1.0, round(float(bounds[4] - bounds[1]), 2))
        dz = max(1.0, round(float(bounds[5] - bounds[2]), 2))
    else:
        dx, dy, dz = 50.0, 50.0, 20.0

    vol = 0.0
    min_sec = None
    for f in instr.get("features") or []:
        if not isinstance(f, dict):
            continue
        op = str(f.get("op") or "").lower()
        if op == "extrude":
            a = _profile_area_mm2(f.get("profile") or {})
            d = float(f.get("depth") or 0.0)
            if a > 0 and d > 0:
                vol += a * d
                # Conservative governing cross-section area estimate
                sec = min(a, math.sqrt(a) * d)
                min_sec = sec if min_sec is None else min(min_sec, sec)
        elif op == "cut":
            a = _profile_area_mm2(f.get("profile") or {})
            d = float(f.get("depth") or min(dx, dy, dz))
            if a > 0 and d > 0:
                vol = max(100.0, vol - a * min(d, max(dx, dy, dz)))
        elif op == "hole":
            dia = float(f.get("diameter") or 0.0)
            if dia <= 0 and f.get("spec"):
                dia = float(gb_data.clearance_hole_diameter(str(f["spec"]), "medium") or 0.0)
            cnt = max(1, len(f.get("positions") or []))
            d = float(f.get("depth") or dz)
            if dia > 0 and d > 0:
                vol = max(100.0, vol - cnt * math.pi * 0.25 * dia * dia * min(d, max(dx, dy, dz)))
        elif op == "rib":
            pts = f.get("points") or []
            thk = float(f.get("thickness") or 0.0)
            if len(pts) >= 2 and thk > 0:
                dxr = abs(float(pts[-1][0]) - float(pts[0][0]))
                dyr = abs(float(pts[-1][1]) - float(pts[0][1]))
                vol += 0.5 * thk * dxr * dyr
    if vol <= 0.0:
        vol = dx * dy * dz * 0.5
    if min_sec is None or min_sec <= 0.0:
        min_sec = max(10.0, min(dx * dy, dy * dz, dx * dz) * 0.25)
    return [dx, dy, dz], round(vol, 2), round(min_sec, 2)


def _apply_custom_param_overrides(base_instr: dict[str, Any], pvars: list[dict[str, Any]], params: dict[str, Any], name: str) -> dict[str, Any]:
    instr = json.loads(json.dumps(base_instr))
    instr["name"] = name
    by_id = {str(f.get("id")): f for f in instr.get("features") or [] if isinstance(f, dict)}
    for pv in pvars:
        key = pv["key"]
        if key not in params or params[key] in (None, ""):
            continue
        val = round(float(params[key]), 4)
        feat = by_id.get(pv["feature_id"])
        if not feat:
            continue
        if pv.get("nested"):
            sub = feat.get(pv["nested"])
            if isinstance(sub, dict):
                sub[pv["field"]] = val
        else:
            feat[pv["field"]] = val
    return instr


def build_custom_case_runtime(record: dict[str, Any]) -> dict[str, Any]:
    """Promote a user-registered custom part record into a parametric Level 2 case descriptor."""
    base_instr = record["instruction"]
    pvars = list(record.get("parametric_vars") or extract_custom_parametric_vars(base_instr))
    env0, vol0, _sec0 = _estimate_custom_geometry(base_instr)

    default_interface: dict[str, Any] = {}
    default_variants: dict[str, list[float]] = {}
    param_bounds: dict[str, list[float]] = {}
    interface_fields: list[dict[str, Any]] = []
    variant_fields: list[dict[str, Any]] = []

    for idx, pv in enumerate(pvars):
        key = pv["key"]
        val = float(pv["default_value"])
        param_bounds[key] = list(pv["bounds"])
        if idx == 0:
            # First discovered parameter becomes the default sweep variable (0.8x, 1.0x, 1.25x, 1.5x)
            sweep = sorted({
                round(max(pv["bounds"][0], val * 0.8), 2),
                round(val, 2),
                round(min(pv["bounds"][1], val * 1.25), 2),
            })
            default_variants[key] = sweep
            variant_fields.append({"key": key, "label": f"候选 {pv['label']} 序列", "unit": pv.get("unit", "mm")})
        else:
            default_interface[key] = val
            interface_fields.append({"key": key, "label": pv["label"], "unit": pv.get("unit", "mm"), "type": "number"})

    if not variant_fields and pvars:
        pv0 = pvars[0]
        default_variants[pv0["key"]] = [pv0["default_value"]]
        variant_fields.append({"key": pv0["key"], "label": pv0["label"], "unit": "mm"})

    def _build_instr(p: dict[str, Any], name: str) -> dict[str, Any]:
        return _apply_custom_param_overrides(base_instr, pvars, p, name)

    def _analyze(
        p: dict[str, Any],
        material: dict[str, Any],
        loads: dict[str, Any],
        limits: dict[str, Any],
    ) -> dict[str, Any]:
        cand_instr = _apply_custom_param_overrides(base_instr, pvars, p, str(record.get("title") or "custom"))
        env, vol_mm3, min_sec_mm2 = _estimate_custom_geometry(cand_instr)
        mass_kg = vol_mm3 * material["density_kg_m3"] * 1e-9
        f_nom = abs(_num(loads.get("nominal_load_n"), 2000.0))
        min_sf = _num(limits.get("min_safety_factor"), 1.8)
        sigma_nom = f_nom / max(min_sec_mm2, 1.0)
        sf = material["yield_mpa"] / sigma_nom if sigma_nom > 1e-9 else 999.0
        fail_codes: list[str] = []
        if sf < min_sf:
            fail_codes.append("SAFETY_FACTOR_BELOW_LIMIT")
        return {
            "formula_basis": "自定义沉淀案例特征树参变 + 名义截面承载初算 σ=F/Amin（复杂局部应力须独立 FEA）",
            "load_summary": f"名义外载 F={f_nom:g} N，最小估算截面 Amin={min_sec_mm2:.1f} mm²",
            "max_stress_mpa": round(sigma_nom, 2),
            "safety_factor": round(min(sf, 999.0), 3),
            "min_required_sf": round(min_sf, 3),
            "estimated_volume_mm3": round(vol_mm3, 2),
            "estimated_mass_kg": round(mass_kg, 4),
            "envelope_mm": env,
            "outer_margin_mm": round(min(env) * 0.1, 2),
            "manufacturing_checks": [
                {
                    "name": "Schema v2 参变后几何与国标合规预检",
                    "actual_mm": round(min(env), 2),
                    "limit_mm": 1.0,
                    "passed": min(env) >= 1.0,
                }
            ],
            "analytical_passed": not fail_codes,
            "failure_codes": fail_codes,
            "caveats": [
                "自定义沉淀案例仅按名义截面面积与包络体积做轻量化初算，不代表弯曲/冲击/应力集中有限元校核。"
            ],
        }

    base_mat = str(record.get("material_id") or "Q235B")
    if base_mat not in matlib.MATERIALS:
        base_mat = "Q235B"

    return {
        "id": record["id"],
        "title": f"[自定义] {record['title']}",
        "kind": "part",
        "origin": "user_registered",
        "source": str(record.get("source") or "用户工作台沉淀"),
        "function": str(record.get("function") or "custom_part_reuse"),
        "function_label": str(record.get("function_label") or "用户沉淀自定义参数化零件"),
        "load_modes": ["nominal_section"],
        "summary": f"由自由零件工坊沉淀的可参变案例（自动提取 {len(pvars)} 项尺寸变量，原基准体积约 {vol0:g} mm³）。",
        "limitations": list(record.get("limitations") or ["用户沉淀几何案例：跨参数迁移需重新做独立 FEA 与工艺复核。"]),
        "default_material": base_mat,
        "default_loads": {"nominal_load_n": 2000.0},
        "default_limits": {"min_safety_factor": 1.8, "max_mass_kg": round(max(1.0, vol0 * 7850e-9 * 2.5), 2)},
        "default_envelope": {
            "max_x_mm": round(env0[0] * 1.4 + 10.0, 1),
            "max_y_mm": round(env0[1] * 1.4 + 10.0, 1),
            "max_z_mm": round(env0[2] * 1.4 + 10.0, 1),
        },
        "default_interface": default_interface,
        "default_variants": default_variants,
        "parameter_bounds": param_bounds,
        "interface_fields": interface_fields,
        "variant_fields": variant_fields,
        "load_fields": [{"key": "nominal_load_n", "label": "名义承载外力 F", "unit": "N"}],
        "limit_fields": [
            {"key": "min_safety_factor", "label": "最小名义安全系数", "unit": ""},
            {"key": "max_mass_kg", "label": "最大质量上限", "unit": "kg"},
        ],
        "parametric_vars": pvars,
        "build_instruction": _build_instr,
        "analyze": _analyze,
    }


def list_all_executable_cases(*, custom_dir: Path | None = None) -> dict[str, dict[str, Any]]:
    """Return built-in cases plus parametric-enabled user custom cases."""
    merged: dict[str, dict[str, Any]] = dict(BUILTIN_CASES)
    for rec in load_custom_cases(custom_dir):
        pvars = rec.get("parametric_vars") or extract_custom_parametric_vars(rec.get("instruction") or {})
        if pvars:
            merged[rec["id"]] = build_custom_case_runtime(rec)
    return merged


def register_custom_case(
    payload: dict[str, Any],
    *,
    project_root: Path = PROJECT_ROOT,
    custom_dir: Path | None = None,
) -> dict[str, Any]:
    """Register a verified Workbench part/instruction into the persistent Level 2 case library."""
    title = str(payload.get("title") or "").strip()
    if not title or len(title) > 100:
        raise ValueError("案例名称必填且不超过 100 字。")
    function = str(payload.get("function") or "custom_part_reuse").strip()
    source = str(payload.get("source") or "用户工作台沉淀").strip()
    notes = str(payload.get("notes") or "").strip()
    instr = payload.get("instruction")
    if not isinstance(instr, dict):
        raise ValueError("必须提供有效的 Schema v2 instruction 对象。")
    validated = validate_instruction(instr)

    native_path_raw = str(payload.get("native_path") or "").strip()
    native_sha = None
    native_rel = None
    root = Path(project_root).resolve()
    if native_path_raw:
        cand = Path(native_path_raw)
        if not cand.is_absolute():
            cand = (root / cand).resolve()
        else:
            cand = cand.resolve()
        if not cand.is_relative_to(root):
            raise ValueError("原生模型路径超出项目边界。")
        if cand.is_file():
            native_sha = _sha256_file(cand)
            native_rel = cand.relative_to(root).as_posix()

    raw_id = str(payload.get("id") or "").strip()
    slug = _SAFE_ID_RE.sub("_", raw_id or title).strip("_")[:36] or "case"
    case_id = f"custom_{slug}_{uuid4().hex[:6]}"

    pvars = extract_custom_parametric_vars(validated)
    record = {
        "id": case_id,
        "title": title,
        "kind": "custom_part",
        "origin": "user_registered",
        "function": function,
        "function_label": str(payload.get("function_label") or function),
        "source": source,
        "material_id": str(payload.get("material_id") or "").strip() or None,
        "notes": notes,
        "limitations": list(payload.get("limitations") or ["用户沉淀几何案例：跨参数迁移需重新做独立工程校核。"]),
        "instruction": validated,
        "instruction_sha256": _sha256_json(validated),
        "parametric_vars": pvars,
        "native_path": native_rel,
        "native_sha256": native_sha,
        "measured_dims_mm": payload.get("measured_dims_mm"),
        "measured_volume_mm3": payload.get("measured_volume_mm3"),
        "geometry_status": "verified" if native_sha else "instruction_only",
        "mechanical_status": "not_run",
        "engineering_accepted": False,
        "created_at": _utc_now(),
    }

    cases = load_custom_cases(custom_dir)
    cases.insert(0, record)
    _atomic_write_json(
        _custom_store_path(custom_dir),
        {"schema_version": 1, "updated_at": _utc_now(), "cases": cases[:128]},
    )
    return record


def get_builtin_case(case_id: str) -> dict[str, Any]:
    cid = str(case_id or "").strip()
    if cid not in BUILTIN_CASES:
        raise ValueError(f"未知工程案例族：{case_id!r}（可选：{' / '.join(BUILTIN_CASES)}）")
    return BUILTIN_CASES[cid]


def full_library_snapshot(
    *,
    project_root: Path = PROJECT_ROOT,
    custom_dir: Path | None = None,
) -> dict[str, Any]:
    """Return complete Level 2 case library + materials + bolt grades + fit presets for UI/API."""
    raw_custom = load_custom_cases(custom_dir)
    custom_parametric = []
    for rec in raw_custom:
        pvars = rec.get("parametric_vars") or extract_custom_parametric_vars(rec.get("instruction") or {})
        if pvars:
            custom_parametric.append(_public_builtin_case(build_custom_case_runtime(rec)))
    return {
        "schema_version": 2,
        "builtin_cases": [_public_builtin_case(c) for c in BUILTIN_CASES.values()],
        "custom_parametric_cases": custom_parametric,
        "archived_cases": load_archived_legacy_cases(project_root),
        "custom_cases": raw_custom,
        "materials": matlib.list_materials(),
        "bolt_grades": matlib.list_bolt_grades(),
        "computable_fits": list(matlib.COMPUTABLE_FIT_PRESETS),
        "bearings": [
            {"code": code, "d": d, "D": D, "B": B}
            for code, (d, D, B) in standard_parts.BEARING_GB276.items()
        ],
    }
