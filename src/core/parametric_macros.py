# -*- coding: utf-8 -*-
"""Reusable Parametric Sub-Assembly & Feature Macros for Cross-Structure Transfer (v4.4 Stage C).

Provides concrete, zero-COM Schema v2 mechanical building blocks that transfer cleanly
across different host structures (valves, pumps, reducers, brackets) without manual
coordinate re-derivation:
  1. `flange_joint_macro`       — Standard mating flange + gasket + circular bolt pattern
                                  along ANY axis (`+x`, `-x`, `+y`, `-y`, `+z`, `-z`) using
                                  `axis_align`, `face_coincident`, and `bolt_circle_align`.
  2. `bearing_shaft_seat_macro` — Stepped shaft (with GB/T 6403.5 Form F undercut) +
                                  rolling bearing + coaxial flanged housing + 360° revolute joint.
  3. `gland_stuffing_box_macro` — Packing sleeve + gland flange + twin studs along ANY axis
                                  + axial adjustment prismatic joint.
  4. `bolted_boss_rib_feature_macro` — Reusable Schema v2 part-level feature macro (flange +
                                  boss neck + gusset rib + PCD holes) attachable to host parts.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

try:
    from core import occ_assembly, occ_builder
except ImportError:
    from src.core import occ_assembly, occ_builder


MACRO_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "macro_id": "flange_joint_macro",
        "title": "标准法兰连接组 (法兰 + 垫片 + 均布螺栓组)",
        "kind": "subassembly",
        "supports_axes": ["+z", "-z", "+x", "-x", "+y", "-y"],
        "summary": "通过多轴 axis_align / face_coincident / bolt_circle_align 配合自动适配主轴或侧面支管法兰。",
    },
    {
        "macro_id": "bearing_shaft_seat_macro",
        "title": "阶梯轴-轴承座-退刀槽配合组 (含 360° 旋转副)",
        "kind": "subassembly",
        "supports_axes": ["+z", "+x"],
        "summary": "生成带 GB/T 6403.5 F 型越程槽阶梯轴 + 轴承 + 同轴轴承座及 360° 旋转行程干涉校验。",
    },
    {
        "macro_id": "gland_stuffing_box_macro",
        "title": "填料函压盖密封组 (压盖 + 衬套 + 双螺柱)",
        "kind": "subassembly",
        "supports_axes": ["+z", "+x"],
        "summary": "可直接迁移至阀门、柱塞泵或搅拌轴封端口的标准化填料压盖子装配。",
    },
    {
        "macro_id": "bolted_boss_rib_feature_macro",
        "title": "带加强筋安装凸台特征宏 (Schema v2 特征级积木)",
        "kind": "feature_macro",
        "supports_axes": ["front"],
        "summary": "输出可直接拼入任意宿主零件 features[] 的法兰底板 + 中心凸台 + 加强筋 + 分度圆孔群。",
    },
)


def list_macros() -> list[dict[str, Any]]:
    return [dict(m) for m in MACRO_CATALOG]


def _sign_and_face(axis: str) -> tuple[str, str, str]:
    s = str(axis or "+z").strip().lower()
    if s in ("x", "+x"):
        return ("x", "+x", "-x")
    if s == "-x":
        return ("-x", "-x", "+x")
    if s in ("y", "+y"):
        return ("y", "+y", "-y")
    if s == "-y":
        return ("-y", "-y", "+y")
    if s == "-z":
        return ("-z", "-z", "+z")
    return ("z", "+z", "-z")


def flange_joint_macro(
    *,
    prefix: str = "flg",
    target_id: str,
    axis: str = "+z",
    target_face: str | None = None,
    center_mm: list[float] | None = None,
    od_mm: float = 120.0,
    bore_mm: float = 48.0,
    flange_thick_mm: float = 14.0,
    gasket_thick_mm: float = 2.0,
    pcd_mm: float = 92.0,
    bolt_count: int = 4,
    bolt_d_mm: float = 10.0,
    bolt_len_mm: float = 34.0,
    engage_host_mm: float = 0.0,
    phase_deg: float = 0.0,
    flange_material: str = "Q235",
    gasket_material: str = "H62",
    bolt_material: str = "45钢",
) -> dict[str, Any]:
    """Generate a reusable multi-axis flange + gasket + circular bolt sub-assembly spec."""
    ax_norm, def_t_face, def_s_face = _sign_and_face(axis)
    t_face = target_face or def_t_face
    s_face = def_s_face
    r_od = float(od_mm) * 0.5
    r_bore = float(bore_mm) * 0.5
    hole_d = round(float(bolt_d_mm) + 1.0, 2)
    r_pcd = float(pcd_mm) * 0.5
    n_bolts = max(2, int(bolt_count))
    hole_pts = [
        [
            round(r_pcd * math.cos(math.radians(phase_deg + 360.0 * k / n_bolts)), 4),
            round(r_pcd * math.sin(math.radians(phase_deg + 360.0 * k / n_bolts)), 4),
        ]
        for k in range(n_bolts)
    ]

    gasket_instr = {
        "version": "2.0",
        "unit": "mm",
        "name": f"{prefix}_Gasket",
        "manufacturing": {"material": gasket_material},
        "features": [
            {
                "id": "G1",
                "op": "extrude",
                "plane": "front",
                "start_offset": 0.0,
                "depth": float(gasket_thick_mm),
                "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(r_od - 2.0, 3)},
            },
            {
                "id": "GB1",
                "op": "hole",
                "on": "G1.top",
                "diameter": round(float(bore_mm) + 1.0, 3),
                "through": True,
                "positions": [[0.0, 0.0]],
            },
            {
                "id": "GH1",
                "op": "hole",
                "on": "G1.top",
                "diameter": hole_d,
                "through": True,
                "positions": hole_pts,
            },
        ],
    }

    flange_instr = {
        "version": "2.0",
        "unit": "mm",
        "name": f"{prefix}_MatingFlange",
        "manufacturing": {"material": flange_material},
        "features": [
            {
                "id": "FL1",
                "op": "extrude",
                "plane": "front",
                "start_offset": 0.0,
                "depth": float(flange_thick_mm),
                "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": r_od},
            },
            {
                "id": "FLB",
                "op": "hole",
                "on": "FL1.top",
                "diameter": float(bore_mm),
                "through": True,
                "positions": [[0.0, 0.0]],
            },
            {
                "id": "FLH",
                "op": "hole",
                "on": "FL1.top",
                "diameter": hole_d,
                "through": True,
                "positions": hole_pts,
            },
        ],
    }

    # Bolt modeled with hex head seated flush on outer face of mating flange and shank clearing through-holes
    head_h = round(max(4.0, float(bolt_d_mm) * 0.65), 2)
    head_r = round(float(bolt_d_mm) * 0.85, 2)
    shank_r = round(float(bolt_d_mm) * 0.48, 2)  # Slight clearance vs hole_d for zero structural clash
    shank_len = round(float(flange_thick_mm) + float(gasket_thick_mm) + max(0.0, float(engage_host_mm)), 2)
    bolt_instr = {
        "version": "2.0",
        "unit": "mm",
        "name": f"{prefix}_Bolt_M{int(round(bolt_d_mm))}",
        "manufacturing": {"material": bolt_material},
        "features": [
            {
                "id": "BS",
                "op": "extrude",
                "plane": "front",
                "start_offset": 0.0,
                "depth": shank_len,
                "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": shank_r},
            },
            {
                "id": "BH",
                "op": "extrude",
                "plane": "front",
                "start_offset": shank_len,
                "depth": head_h,
                "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": head_r},
            },
        ],
    }

    gasket_id = f"{prefix}_gasket"
    flange_id = f"{prefix}_flange"
    gasket_mate: dict[str, Any] = {
        "target": target_id,
        "align": "axis_align",
        "axis": ax_norm,
        "source_axis": "z",
        "target_face": t_face,
        "source_face": s_face,
        "offset_mm": 0.1,
    }
    if center_mm is not None:
        gasket_mate["center_mm"] = list(center_mm)

    flange_mate: dict[str, Any] = {
        "target": gasket_id,
        "align": "axis_align",
        "axis": ax_norm,
        "source_axis": "z",
        "target_face": t_face,
        "source_face": s_face,
        "offset_mm": 0.1,
    }
    if center_mm is not None:
        flange_mate["center_mm"] = list(center_mm)

    ax_sign = -1.0 if ax_norm.startswith("-") else 1.0
    exp_vec = [0.0, 0.0, 0.0]
    exp_idx = {"x": 0, "y": 1, "z": 2}[ax_norm.lstrip("-")]
    exp_vec[exp_idx] = ax_sign * 45.0

    parts: list[dict[str, Any]] = [
        {
            "id": gasket_id,
            "name": f"{prefix} 密封垫片 (Ø{int(od_mm - 4)})",
            "instruction": gasket_instr,
            "mate_to": gasket_mate,
            "color": "#eab308",
            "explode_mm": [c * 0.6 for c in exp_vec],
        },
        {
            "id": flange_id,
            "name": f"{prefix} 对接法兰 (Ø{int(od_mm)}×{int(flange_thick_mm)})",
            "instruction": flange_instr,
            "mate_to": flange_mate,
            "color": "#38bdf8",
            "explode_mm": [c * 1.4 for c in exp_vec],
        },
    ]

    # Bolt head sits flush on outer face of mating flange; bolt total length extends inward into clearance holes
    for k in range(n_bolts):
        bolt_id = f"{prefix}_bolt_{k + 1}"
        # Outer face of flange is `t_face`, bolt head sits beyond outer face so bolt `max` = flange `max` + head_h
        b_mate: dict[str, Any] = {
            "target": flange_id,
            "align": "bolt_circle_align",
            "axis": ax_norm,
            "source_axis": "z",
            "pcd_mm": float(pcd_mm),
            "count": n_bolts,
            "index": k,
            "phase_deg": float(phase_deg),
            "target_face": t_face,
            "source_face": t_face,
            "offset_mm": round(ax_sign * (head_h + 0.1), 3),
        }
        if center_mm is not None:
            b_mate["center_mm"] = list(center_mm)
        parts.append({
            "id": bolt_id,
            "name": f"{prefix} 法兰螺栓 M{int(round(bolt_d_mm))} #{k + 1}",
            "role": "fastener",
            "instruction": bolt_instr,
            "mate_to": b_mate,
            "color": "#475569",
            "explode_mm": [c * 2.1 for c in exp_vec],
        })

    return {
        "macro_id": "flange_joint_macro",
        "prefix": prefix,
        "axis": ax_norm,
        "parts": parts,
        "threaded_mates": [],
        "motion_joints": [],
    }


def bearing_shaft_seat_macro(
    *,
    prefix: str = "brg",
    axis: str = "+z",
    journal_d_mm: float = 40.0,
    shoulder_d_mm: float = 52.0,
    bearing_od_mm: float = 80.0,
    bearing_w_mm: float = 18.0,
    housing_od_mm: float = 124.0,
    bolt_count: int = 4,
    bolt_pcd_mm: float = 102.0,
    origin_mm: list[float] | None = None,
) -> dict[str, Any]:
    """Generate a coaxial stepped shaft (with GB/T 6403.5 Form F undercut) + bearing + housing + 360° revolute joint."""
    ax_norm, _, _ = _sign_and_face(axis)
    rot_base = [0.0, 90.0, 0.0] if ax_norm == "x" else [0.0, 0.0, 0.0]
    orig = list(origin_mm or [0.0, 0.0, 0.0])

    jr = float(journal_d_mm) * 0.5
    sr = float(shoulder_d_mm) * 0.5
    br = float(bearing_od_mm) * 0.5
    hr = float(housing_od_mm) * 0.5
    bw = float(bearing_w_mm)

    shaft_instr = {
        "version": "2.0",
        "unit": "mm",
        "name": f"{prefix}_SteppedShaft_45",
        "manufacturing": {"material": "45钢"},
        "features": [
            {"id": "J1", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 48.0,
             "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": jr}},
            {"id": "S1", "op": "extrude", "plane": "front", "start_offset": 48.0, "depth": 42.0,
             "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": sr}},
            {"id": "UC1", "op": "shaft_undercut", "shaft_axis": "z", "shaft_diameter": float(journal_d_mm),
             "shoulder_diameter": float(shoulder_d_mm), "z_shoulder": 48.0, "journal_side": "negative", "form": "F"},
        ],
    }
    bearing_instr = {
        "version": "2.0",
        "unit": "mm",
        "name": f"{prefix}_BearingRing",
        "manufacturing": {"material": "45钢"},
        "features": [
            {"id": "B1", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": bw,
             "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": br}},
            {"id": "BH", "op": "hole", "on": "B1.top", "positions": [[0.0, 0.0]],
             "diameter": round(float(journal_d_mm) + 0.4, 2), "through": True},
        ],
    }
    housing_instr = {
        "version": "2.0",
        "unit": "mm",
        "name": f"{prefix}_BearingHousing_6061",
        "manufacturing": {"material": "6061"},
        "features": [
            {"id": "FL1", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 14.0,
             "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": hr}},
            {"id": "HUB", "op": "extrude", "plane": "front", "start_offset": 14.0, "depth": bw,
             "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(br + 10.0, 2)}},
            {"id": "BORE", "op": "hole", "on": "HUB.top", "positions": [[0.0, 0.0]],
             "diameter": round(float(bearing_od_mm) + 0.4, 2), "through": True},
            {"id": "MH", "op": "hole", "on": "FL1.top", "positions": [[round(float(bolt_pcd_mm) * 0.5, 3), 0.0]],
             "diameter": 9.0, "through": True},
            {"id": "MP", "op": "pattern", "type": "circular", "source": ["MH"], "count": max(2, int(bolt_count)),
             "angle": 360, "center": [0.0, 0.0]},
        ],
    }

    shaft_id = f"{prefix}_shaft"
    bearing_id = f"{prefix}_bearing"
    housing_id = f"{prefix}_housing"
    ax_idx = 0 if ax_norm == "x" else 2
    axis_vec = [1.0, 0.0, 0.0] if ax_norm == "x" else [0.0, 0.0, 1.0]
    t_face = "+x" if ax_norm == "x" else "+z"
    s_face = "-x" if ax_norm == "x" else "-z"

    parts = [
        {
            "id": shaft_id,
            "name": f"{prefix} 阶梯传动轴 (Ø{int(journal_d_mm)}/Ø{int(shoulder_d_mm)})",
            "instruction": shaft_instr,
            "pos_mm": orig,
            "rot_deg": rot_base,
            "color": "#94a3b8",
            "explode_dir": [-c for c in axis_vec],
        },
        {
            "id": bearing_id,
            "name": f"{prefix} 滚动轴承 (Ø{int(journal_d_mm)}×Ø{int(bearing_od_mm)}×{int(bw)})",
            "instruction": bearing_instr,
            "mate_to": {
                "target": shaft_id,
                "align": "axis_align",
                "axis": ax_norm,
                "source_axis": "z",
                "target_face": s_face,
                "source_face": s_face,
                "offset_mm": 22.0,
            },
            "color": "#38bdf8",
            "explode_dir": [c * 0.15 for c in axis_vec],
        },
        {
            "id": housing_id,
            "name": f"{prefix} 法兰轴承座 (6061)",
            "instruction": housing_instr,
            "mate_to": {
                "target": bearing_id,
                "align": "axis_align",
                "axis": ax_norm,
                "source_axis": "z",
                "target_face": s_face,
                "source_face": s_face,
                "offset_mm": -14.0,
            },
            "color": "#10b981",
            "explode_dir": list(axis_vec),
        },
    ]

    pivot = list(orig)
    if ax_idx == 2:
        pivot = [orig[0], orig[1], orig[2]]
    motion_joints = [
        {
            "id": f"{prefix}_shaft_spin",
            "label": f"{prefix} 轴系 360° 旋转检查",
            "type": "revolute",
            "parts": [shaft_id],
            "axis": axis_vec,
            "pivot_mm": pivot,
            "min_val": 0.0,
            "max_val": 360.0,
            "steps": 5,
        }
    ]
    return {
        "macro_id": "bearing_shaft_seat_macro",
        "prefix": prefix,
        "axis": ax_norm,
        "parts": parts,
        "threaded_mates": [],
        "motion_joints": motion_joints,
        "end_face_target": housing_id,
        "end_face": t_face,
    }


def gland_stuffing_box_macro(
    *,
    prefix: str = "gld",
    target_id: str,
    axis: str = "+z",
    target_face: str | None = None,
    center_mm: list[float] | None = None,
    stem_d_mm: float = 22.0,
    gland_od_mm: float = 42.0,
    stud_spacing_mm: float = 72.0,
    stud_d_mm: float = 10.0,
    gland_lift_mm: float = 8.0,
) -> dict[str, Any]:
    """Generate a reusable packing gland + twin-stud stuffing-box sub-assembly with axial travel joint."""
    ax_norm, def_t_face, def_s_face = _sign_and_face(axis)
    t_face = target_face or def_t_face
    s_face = def_s_face
    r_od = float(gland_od_mm) * 0.5
    half_s = float(stud_spacing_mm) * 0.5
    hole_d = round(float(stud_d_mm) + 0.8, 2)

    gland_instr = {
        "version": "2.0",
        "unit": "mm",
        "name": f"{prefix}_PackingGland_H62",
        "manufacturing": {"material": "H62"},
        "features": [
            {"id": "GS", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 18.0,
             "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": r_od}},
            {"id": "GF", "op": "extrude", "plane": "front", "start_offset": 18.0, "depth": 12.0,
             "profile": {"type": "rect", "x": -(half_s + 14.0), "y": -r_od, "w": 2.0 * (half_s + 14.0), "h": float(gland_od_mm)}},
            {"id": "GB", "op": "hole", "on": "GF.top", "diameter": round(float(stem_d_mm) + 0.6, 2),
             "through": True, "positions": [[0.0, 0.0]]},
            {"id": "GH", "op": "hole", "on": "GF.top", "diameter": hole_d,
             "through": True, "positions": [[-half_s, 0.0], [half_s, 0.0]]},
        ],
    }
    stud_instr = {
        "version": "2.0",
        "unit": "mm",
        "name": f"{prefix}_GlandStud_M{int(round(stud_d_mm))}",
        "manufacturing": {"material": "45钢"},
        "features": [
            {"id": "ST", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 46.0,
             "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": round(float(stud_d_mm) * 0.48, 2)}},
        ],
    }

    gland_id = f"{prefix}_gland"
    gland_mate: dict[str, Any] = {
        "target": target_id,
        "align": "axis_align",
        "axis": ax_norm,
        "source_axis": "z",
        "target_face": t_face,
        "source_face": s_face,
        "offset_mm": 0.2,
    }
    if center_mm is not None:
        gland_mate["center_mm"] = list(center_mm)

    parts = [
        {
            "id": gland_id,
            "name": f"{prefix} 填料压盖 (H62)",
            "instruction": gland_instr,
            "mate_to": gland_mate,
            "color": "#22c55e",
            "explode_dir": [0, 0, 1] if ax_norm == "z" else [1, 0, 0],
        },
    ]
    for idx in range(2):
        st_mate: dict[str, Any] = {
            "target": gland_id,
            "align": "bolt_circle_align",
            "axis": ax_norm,
            "source_axis": "z",
            "pcd_mm": float(stud_spacing_mm),
            "count": 2,
            "index": idx,
            "phase_deg": 0.0,
            "target_face": s_face,
            "source_face": s_face,
            "offset_mm": 0.0,
        }
        if center_mm is not None:
            st_mate["center_mm"] = list(center_mm)
        parts.append({
            "id": f"{prefix}_stud_{idx + 1}",
            "name": f"{prefix} 压盖螺柱 #{idx + 1}",
            "role": "fastener",
            "instruction": stud_instr,
            "mate_to": st_mate,
            "color": "#64748b",
            "explode_dir": [0, 0, 1.3] if ax_norm == "z" else [1.3, 0, 0],
        })

    axis_vec = [1.0, 0.0, 0.0] if ax_norm == "x" else [0.0, 0.0, 1.0]
    motion_joints = [
        {
            "id": f"{prefix}_gland_travel",
            "label": f"{prefix} 填料压盖调节行程 (0–{gland_lift_mm:g} mm)",
            "type": "prismatic",
            "parts": [gland_id],
            "axis": axis_vec,
            "pivot_mm": list(center_mm or [0.0, 0.0, 0.0]),
            "min_val": 0.0,
            "max_val": float(gland_lift_mm),
            "steps": 5,
        }
    ]
    return {
        "macro_id": "gland_stuffing_box_macro",
        "prefix": prefix,
        "axis": ax_norm,
        "parts": parts,
        "threaded_mates": [],
        "motion_joints": motion_joints,
    }


def bolted_boss_rib_feature_macro(
    *,
    prefix: str = "MBR",
    flange_od_mm: float = 110.0,
    flange_thick_mm: float = 12.0,
    boss_od_mm: float = 56.0,
    boss_height_mm: float = 36.0,
    bore_mm: float = 28.0,
    bolt_pcd_mm: float = 84.0,
    bolt_d_mm: float = 9.0,
    bolt_count: int = 4,
    rib_thick_mm: float = 8.0,
) -> list[dict[str, Any]]:
    """Return reusable Schema v2 feature list (flange + boss + gusset ribs + PCD holes) for any host part."""
    r_fl = float(flange_od_mm) * 0.5
    r_boss = float(boss_od_mm) * 0.5
    ft = float(flange_thick_mm)
    bh = float(boss_height_mm)
    rt = float(rib_thick_mm)
    return [
        {
            "id": f"{prefix}_FL",
            "op": "extrude",
            "plane": "front",
            "start_offset": 0.0,
            "depth": ft,
            "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": r_fl},
        },
        {
            "id": f"{prefix}_BOSS",
            "op": "extrude",
            "plane": "front",
            "start_offset": ft,
            "depth": bh,
            "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": r_boss},
        },
        {
            "id": f"{prefix}_RIB1",
            "op": "extrude",
            "plane": "top",
            "start_offset": round(-rt * 0.5, 3),
            "depth": rt,
            "profile": {
                "type": "polygon",
                "points": [
                    [round(r_boss - 2.0, 3), -ft],
                    [round(r_fl - 4.0, 3), -ft],
                    [round(r_boss - 2.0, 3), -(ft + bh - 4.0)],
                ],
            },
        },
        {
            "id": f"{prefix}_RIB_PAT",
            "op": "pattern",
            "type": "circular",
            "source": [f"{prefix}_RIB1"],
            "count": 2,
            "angle": 360,
            "axis": "z",
            "center": [0.0, 0.0],
        },
        {
            "id": f"{prefix}_BORE",
            "op": "hole",
            "on": f"{prefix}_BOSS.top",
            "diameter": float(bore_mm),
            "through": True,
            "positions": [[0.0, 0.0]],
        },
        {
            "id": f"{prefix}_H1",
            "op": "hole",
            "on": f"{prefix}_FL.top",
            "diameter": float(bolt_d_mm),
            "through": True,
            "positions": [[round(float(bolt_pcd_mm) * 0.5, 3), 0.0]],
        },
        {
            "id": f"{prefix}_HPAT",
            "op": "pattern",
            "type": "circular",
            "source": [f"{prefix}_H1"],
            "count": max(2, int(bolt_count)),
            "angle": 360,
            "center": [0.0, 0.0],
        },
    ]


def build_macro_demo(
    macro_id: str,
    params: dict[str, Any] | None = None,
    *,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Build a live OpenCASCADE showcase for any registered macro (zero COM)."""
    p = dict(params or {})
    mid = str(macro_id or "").strip().lower()

    if mid == "bolted_boss_rib_feature_macro":
        feats = bolted_boss_rib_feature_macro(**{k: v for k, v in p.items() if k in {
            "prefix", "flange_od_mm", "flange_thick_mm", "boss_od_mm", "boss_height_mm",
            "bore_mm", "bolt_pcd_mm", "bolt_d_mm", "bolt_count", "rib_thick_mm",
        }})
        instr = {
            "version": "2.0",
            "unit": "mm",
            "name": str(p.get("name") or "Macro_BoltedBossRib"),
            "manufacturing": {"material": str(p.get("material") or "Q235")},
            "features": feats,
        }
        return occ_builder.build_part_occ(instr, project_root=project_root)

    if mid == "bearing_shaft_seat_macro":
        spec = bearing_shaft_seat_macro(**{k: v for k, v in p.items() if k in {
            "prefix", "axis", "journal_d_mm", "shoulder_d_mm", "bearing_od_mm",
            "bearing_w_mm", "housing_od_mm", "bolt_count", "bolt_pcd_mm", "origin_mm",
        }})
        return occ_assembly.build_occ_assembly(
            "Macro_Bearing_Shaft_Seat",
            spec["parts"],
            check_interference=True,
            motion_joints=spec["motion_joints"],
            project_root=project_root,
        )

    if mid == "flange_joint_macro":
        # Host multi-axis tee valve body (+Z barrel + +X side nozzle) + flange_joint_macro mounted on +X side nozzle!
        host_body = {
            "version": "2.0",
            "unit": "mm",
            "name": "Tee_Housing_Host",
            "manufacturing": {"material": "HT200"},
            "features": [
                {"id": "B_MAIN", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 140.0,
                 "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 46.0}},
                {"id": "B_SIDE", "op": "extrude", "plane": "right", "start_offset": 40.0, "depth": 50.0,
                 "profile": {"type": "circle", "cx": -70.0, "cy": 0.0, "r": 36.0}},
                {"id": "B_SFLG", "op": "extrude", "plane": "right", "start_offset": 90.0, "depth": 14.0,
                 "profile": {"type": "circle", "cx": -70.0, "cy": 0.0, "r": 60.0}},
                {"id": "B_Z_BORE", "op": "hole", "on": "B_MAIN.top", "diameter": 48.0, "through": True, "positions": [[0.0, 0.0]]},
                {"id": "B_X_BORE", "op": "cut", "plane": "right", "start_offset": 106.0, "depth": 106.0, "reverse": False,
                 "profile": {"type": "circle", "cx": -70.0, "cy": 0.0, "r": 24.0}},
            ],
        }
        sub = flange_joint_macro(
            prefix="side",
            target_id="host_tee",
            axis="+x",
            target_face="+x",
            center_mm=[104.0, 0.0, 70.0],
            od_mm=float(p.get("od_mm", 120.0)),
            bore_mm=float(p.get("bore_mm", 48.0)),
            pcd_mm=float(p.get("pcd_mm", 92.0)),
            bolt_count=int(p.get("bolt_count", 4)),
        )
        parts = [
            {"id": "host_tee", "name": "三通阀体宿主 (HT200)", "instruction": host_body, "pos_mm": [0, 0, 0], "color": "#22d3ee"},
            *sub["parts"],
        ]
        return occ_assembly.build_occ_assembly(
            "Macro_SideFlange_Tee_Assembly",
            parts,
            check_interference=True,
            project_root=project_root,
        )

    if mid == "gland_stuffing_box_macro":
        host_cover = {
            "version": "2.0",
            "unit": "mm",
            "name": "StuffingBox_Cover_Host",
            "manufacturing": {"material": "HT200"},
            "features": [
                {"id": "C1", "op": "extrude", "plane": "front", "start_offset": 0.0, "depth": 32.0,
                 "profile": {"type": "circle", "cx": 0.0, "cy": 0.0, "r": 58.0}},
                {"id": "CB", "op": "hole", "on": "C1.top", "diameter": 24.0, "through": True, "positions": [[0.0, 0.0]]},
            ],
        }
        sub = gland_stuffing_box_macro(
            prefix="top",
            target_id="cover_host",
            axis="+z",
            target_face="+z",
            gland_lift_mm=float(p.get("gland_lift_mm", 8.0)),
        )
        parts = [
            {"id": "cover_host", "name": "填料箱端盖宿主", "instruction": host_cover, "pos_mm": [0, 0, 0], "color": "#ef4444"},
            *sub["parts"],
        ]
        return occ_assembly.build_occ_assembly(
            "Macro_Gland_StuffingBox_Assembly",
            parts,
            check_interference=True,
            motion_joints=sub["motion_joints"],
            project_root=project_root,
        )

    raise ValueError(f"未知的参数化宏模板：{macro_id!r}")
