# -*- coding: utf-8 -*-
"""Pure Open-Source Closed-Loop 3D Mechanism Assembly & Full-Cycle Collision Engine (Breakthrough 4).

Zero SolidWorks COM required (`sw_solver_calls = 0`):
  - Couples `occ_kinematics_gcs` (SciPy 6-DOF SE(3) closed-loop GCS solver) with OpenCASCADE (Gmsh OCC)
    multi-body 3D geometry & exact Boolean collision sweeping (`occ.intersect`) across a full cycle.
  - Exports combined multi-body `.STEP` at station 0 + compact `mechanism.mesh.json` carrying
    per-station 4x4 relative rigid-body transforms (`mechanism_stations`) for 60 FPS WebGL 6-DOF
    coupled mechanism animation AND real 3D red `clash_overlays` at colliding stations.
  - Includes 3 ready-to-run zero-quota industrial demo presets:
      * `slider_crank` — 曲柄滑块闭环机构（机架导轨 + 曲柄 R30 + 连杆 L90 + 滑块，360° 联动）
      * `four_bar`     — Grashof 曲柄摇杆四连杆机构（L1=100 / L2=30 / L3=85 / L4=60，360° 联动）
      * `gear_train`   — 外啮合双级直齿圆柱齿轮机构（z1=16 / z2=24 / m=3，中心距 60 mm，-2/3 定传动比）
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

import numpy as np

try:
    from core import app_paths, factory_release_pack, occ_builder, occ_kinematics_gcs as gcs
except ImportError:
    from src.core import app_paths, factory_release_pack, occ_builder, occ_kinematics_gcs as gcs


PROJECT_ROOT = Path(__file__).resolve().parents[2]
_SAFE_RE = re.compile(r"[^A-Za-z0-9_\u4e00-\u9fff.-]+")
_MECH_ID_RE = re.compile(r"^MECH_[A-Za-z0-9_-]{4,64}$")
_MIN_CLASH_MM3 = 0.05

_MECH_PALETTE: tuple[list[float], ...] = (
    [0.56, 0.63, 0.72],  # Ground frame slate steel
    [0.14, 0.66, 0.90],  # Driven crank / input gear cyan
    [0.90, 0.60, 0.18],  # Coupler / rod bronze-gold
    [0.16, 0.74, 0.54],  # Output slider / rocker / driven gear emerald
    [0.72, 0.48, 0.84],  # Extra link violet
    [0.86, 0.42, 0.42],  # Obstacle / cam crimson-rose
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_slug(text: str, default: str = "AIMR_Mechanism") -> str:
    s = _SAFE_RE.sub("_", str(text or "").strip()).strip("._")
    return (s or default)[:64]


def _sha256_file(path: Path) -> str:
    h = sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _normalize_color(raw: Any, idx: int) -> list[float]:
    if isinstance(raw, (list, tuple)) and len(raw) == 3:
        vals = [float(c) for c in raw]
        if max(vals) > 1.0:
            vals = [v / 255.0 for v in vals]
        return [round(max(0.0, min(1.0, v)), 4) for v in vals]
    return list(_MECH_PALETTE[idx % len(_MECH_PALETTE)])


def _col_major_to_row_major_16(col_mat: list[float]) -> list[float]:
    M = np.asarray(col_mat, dtype=np.float64).reshape(4, 4).T
    return [float(v) for v in M.ravel()]


def _aabb_overlap(bb1: list[float], bb2: list[float], tol: float = 0.02) -> bool:
    return not (
        bb1[3] <= bb2[0] + tol or bb2[3] <= bb1[0] + tol
        or bb1[4] <= bb2[1] + tol or bb2[4] <= bb1[1] + tol
        or bb1[5] <= bb2[2] + tol or bb2[5] <= bb1[2] + tol
    )


def _extract_volumes_mesh(gmsh_mod, vols: list[tuple[int, int]], coord_map: dict[int, tuple[float, float, float]]) -> dict[str, Any]:
    """Extract surface triangles and B-rep edges for a specific volume list from the shared Gmsh mesh."""
    tri_pos: list[float] = []
    tri_nrm: list[float] = []
    face_ents = gmsh_mod.model.getBoundary(vols, combined=False, oriented=False, recursive=False)
    seen_f: set[int] = set()
    for d, t in face_ents:
        ft = abs(int(t))
        if d != 2 or ft in seen_f:
            continue
        seen_f.add(ft)
        try:
            etypes, _etags, enodes = gmsh_mod.model.mesh.getElements(2, ft)
        except Exception:
            continue
        for et, nlist in zip(etypes, enodes):
            if int(et) != 2:
                continue
            for k in range(0, len(nlist), 3):
                p0 = coord_map[int(nlist[k])]
                p1 = coord_map[int(nlist[k + 1])]
                p2 = coord_map[int(nlist[k + 2])]
                ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
                vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
                nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
                nl = math.hypot(nx, ny, nz) or 1.0
                nx, ny, nz = round(nx / nl, 4), round(ny / nl, 4), round(nz / nl, 4)
                tri_pos.extend([
                    round(p0[0], 3), round(p0[1], 3), round(p0[2], 3),
                    round(p1[0], 3), round(p1[1], 3), round(p1[2], 3),
                    round(p2[0], 3), round(p2[1], 3), round(p2[2], 3),
                ])
                tri_nrm.extend([nx, ny, nz, nx, ny, nz, nx, ny, nz])

    edge_segs: list[float] = []
    edge_ents = gmsh_mod.model.getBoundary([(2, f) for f in seen_f], combined=False, oriented=False, recursive=False)
    seen_e: set[int] = set()
    for d, t in edge_ents:
        et = abs(int(t))
        if d != 1 or et in seen_e:
            continue
        seen_e.add(et)
        try:
            t_min, t_max = gmsh_mod.model.getParametrizationBounds(1, et)
            t0, t1 = float(t_min[0]), float(t_max[0])
            if not (math.isfinite(t0) and math.isfinite(t1)) or abs(t1 - t0) < 1e-12:
                continue
            ctype = gmsh_mod.model.getType(1, et).lower()
            n_pts = 2 if "line" in ctype else 12
            pts = [gmsh_mod.model.getValue(1, et, [t0 + (t1 - t0) * (k / (n_pts - 1))]) for k in range(n_pts)]
            for a, b in zip(pts[:-1], pts[1:]):
                edge_segs.extend([
                    round(float(a[0]), 3), round(float(a[1]), 3), round(float(a[2]), 3),
                    round(float(b[0]), 3), round(float(b[1]), 3), round(float(b[2]), 3),
                ])
        except Exception:
            continue

    return {
        "positions": tri_pos,
        "normals": tri_nrm,
        "edges": edge_segs,
        "triangle_count": len(tri_pos) // 9,
        "edge_segment_count": len(edge_segs) // 6,
    }


def _extract_clash_mesh_isolated(gmsh_mod, clash_vols: list[tuple[int, int]]) -> dict[str, Any]:
    """Mesh small clash intersection solid(s) in place for 3D crimson highlight overlay."""
    if not clash_vols:
        return {"positions": [], "normals": [], "edges": []}
    gmsh_mod.model.mesh.generate(2)
    tags, coords, _ = gmsh_mod.model.mesh.getNodes()
    cmap = {int(tag): (float(coords[3 * i]), float(coords[3 * i + 1]), float(coords[3 * i + 2])) for i, tag in enumerate(tags)}
    m = _extract_volumes_mesh(gmsh_mod, clash_vols, cmap)
    gmsh_mod.model.mesh.clear()
    return m


# ---------------------------------------------------------------------------
# Built-in Zero-Quota Industrial Closed-Loop Mechanism Presets
# ---------------------------------------------------------------------------

def _spur_gear_polygon_points(z: int, module_mm: float = 3.0, phase_deg: float = 0.0) -> list[list[float]]:
    """Generate clean backlash-cleared spur gear 2D polygon contour for real toothed meshing."""
    rp = 0.5 * module_mm * z
    r_root = rp - 1.12 * module_mm
    r_tip = rp + 0.78 * module_mm
    pitch_step = 2.0 * math.pi / z
    # Slightly slimmed tooth angular widths guarantee clean positive backlash clearance across 360°
    half_root = 0.255 * pitch_step
    half_tip = 0.145 * pitch_step
    ph = math.radians(phase_deg)
    pts: list[list[float]] = []
    for k in range(z):
        c = ph + k * pitch_step
        for ang, rad in (
            (c - half_root, r_root),
            (c - half_tip, r_tip),
            (c + half_tip, r_tip),
            (c + half_root, r_root),
        ):
            pts.append([round(rad * math.cos(ang), 4), round(rad * math.sin(ang), 4)])
    return pts


def _link_bar_instruction(name: str, length_mm: float, width_mm: float, z0: float, thickness: float, bore_d: float = 6.0) -> dict[str, Any]:
    hw = width_mm * 0.5
    pad = max(6.0, hw)
    return {
        "version": "2.0",
        "unit": "mm",
        "name": name,
        "manufacturing": {"material": "6061-T6"},
        "features": [
            {
                "id": "BAR",
                "op": "extrude",
                "plane": "front",
                "start_offset": z0,
                "profile": {"type": "rect", "x": -pad, "y": -hw, "w": length_mm + 2.0 * pad, "h": width_mm},
                "depth": thickness,
            },
            {
                "id": "BORES",
                "op": "hole",
                "plane": "front",
                "start_offset": z0 + thickness,
                "diameter": bore_d,
                "through": True,
                "positions": [[0.0, 0.0], [length_mm, 0.0]],
            },
        ],
    }


def get_demo_mechanism_spec(preset: str) -> dict[str, Any]:
    """Return full parts + 3D GCS constraints + driver spec for built-in closed-loop mechanism demos."""
    key = str(preset or "slider_crank").strip().lower()

    if key == "slider_crank":
        R, L = 30.0, 90.0
        ground_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "SC_Ground_Rail",
            "manufacturing": {"material": "Q235B"},
            "features": [
                {
                    "id": "BASE",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": -10,
                    "profile": {"type": "rect", "x": -50, "y": -32, "w": 205, "h": 64},
                    "depth": 10,
                },
                {
                    "id": "RAIL_TOP",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0,
                    "profile": {"type": "rect", "x": 46, "y": 16, "w": 104, "h": 10},
                    "depth": 11,
                },
                {
                    "id": "RAIL_BOT",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0,
                    "profile": {"type": "rect", "x": 46, "y": -26, "w": 104, "h": 10},
                    "depth": 11,
                },
                {
                    "id": "CRANK_BORE",
                    "op": "hole",
                    "plane": "front",
                    "start_offset": 0,
                    "diameter": 8,
                    "through": True,
                    "positions": [[0, 0]],
                },
            ],
        }
        slider_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "SC_Slider_Piston",
            "manufacturing": {"material": "6061-T6"},
            "features": [
                {
                    "id": "BLOCK",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 2,
                    "profile": {"type": "rect", "x": -13, "y": -13.5, "w": 26, "h": 27},
                    "depth": 8,
                },
                {
                    "id": "WRIST_BORE",
                    "op": "hole",
                    "plane": "front",
                    "start_offset": 10,
                    "diameter": 6,
                    "through": True,
                    "positions": [[0, 0]],
                },
            ],
        }
        return {
            "mechanism_name": "SliderCrank_3D_Mechanism",
            "preset": "slider_crank",
            "description": "曲柄滑块闭环机构（R=30 mm 曲柄 + L=90 mm 连杆 + 滑块导轨，360° 全周闭环联动）",
            "parts": [
                {"id": "ground", "name": "机架导轨 (Ground)", "fixed": True, "pos_mm": [0, 0, 0], "color": [0.54, 0.62, 0.72], "instruction": ground_instr},
                {"id": "crank", "name": "曲柄 R30 (Crank)", "pos_mm": [0, 0, 0], "color": [0.14, 0.66, 0.90], "instruction": _link_bar_instruction("SC_Crank_R30", R, 14.0, 2.0, 8.0)},
                {"id": "rod", "name": "连杆 L90 (Rod)", "pos_mm": [R, 0, 0], "color": [0.90, 0.60, 0.18], "instruction": _link_bar_instruction("SC_Rod_L90", L, 12.0, 12.0, 8.0)},
                {"id": "slider", "name": "往复滑块 (Slider)", "pos_mm": [R + L, 0, 0], "color": [0.16, 0.74, 0.54], "instruction": slider_instr},
            ],
            "constraints": [
                {"id": "J_CRANK", "type": "revolute", "body_a": "ground", "body_b": "crank", "anchor_a": [0, 0, 0], "anchor_b": [0, 0, 0], "axis": [0, 0, 1], "ref_a": [1, 0, 0], "ref_b": [1, 0, 0]},
                {"id": "J_PIN", "type": "revolute", "body_a": "crank", "body_b": "rod", "anchor_a": [R, 0, 0], "anchor_b": [0, 0, 0], "axis": [0, 0, 1]},
                {"id": "J_WRIST", "type": "revolute", "body_a": "rod", "body_b": "slider", "anchor_a": [L, 0, 0], "anchor_b": [0, 0, 0], "axis": [0, 0, 1]},
                {"id": "J_RAIL", "type": "prismatic", "body_a": "ground", "body_b": "slider", "anchor_a": [0, 0, 0], "anchor_b": [0, 0, 0], "axis": [1, 0, 0], "ref_a": [0, 1, 0], "ref_b": [0, 1, 0]},
            ],
            "driver": {"constraint_id": "J_CRANK", "start": 0.0, "end": 360.0, "steps": 37},
        }

    if key == "four_bar":
        L1, L2, L3, L4 = 100.0, 30.0, 85.0, 60.0
        dx = L1 - L2
        cx = L2 + (L3 * L3 + dx * dx - L4 * L4) / (2.0 * dx)
        cy = math.sqrt(max(0.0, L3 * L3 - (cx - L2) ** 2))
        ang_coupler = math.degrees(math.atan2(cy, cx - L2))
        ang_rocker = math.degrees(math.atan2(cy, cx - L1))
        ground_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "FB_Ground_Frame",
            "manufacturing": {"material": "Q235B"},
            "features": [
                {
                    "id": "FRAME",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": -10,
                    "profile": {"type": "rect", "x": -35, "y": -30, "w": 170, "h": 60},
                    "depth": 10,
                },
                {
                    "id": "PIVOTS",
                    "op": "hole",
                    "plane": "front",
                    "start_offset": 0,
                    "diameter": 8,
                    "through": True,
                    "positions": [[0, 0], [L1, 0]],
                },
            ],
        }
        return {
            "mechanism_name": "FourBar_Grashof_Mechanism",
            "preset": "four_bar",
            "description": "Grashof 曲柄摇杆四连杆闭环机构（机架 100 / 曲柄 30 / 连杆 85 / 摇杆 60 mm，360° 全周连续联动）",
            "parts": [
                {"id": "ground", "name": "机架 L1=100 (Ground)", "fixed": True, "pos_mm": [0, 0, 0], "color": [0.54, 0.62, 0.72], "instruction": ground_instr},
                {"id": "crank", "name": "曲柄 L2=30 (Crank)", "pos_mm": [0, 0, 0], "color": [0.14, 0.66, 0.90], "instruction": _link_bar_instruction("FB_Crank_L30", L2, 14.0, 2.0, 8.0)},
                {"id": "coupler", "name": "连杆 L3=85 (Coupler)", "pos_mm": [L2, 0, 0], "rot_deg": [0, 0, ang_coupler], "color": [0.90, 0.60, 0.18], "instruction": _link_bar_instruction("FB_Coupler_L85", L3, 12.0, 12.0, 8.0)},
                {"id": "rocker", "name": "摇杆 L4=60 (Rocker)", "pos_mm": [L1, 0, 0], "rot_deg": [0, 0, ang_rocker], "color": [0.16, 0.74, 0.54], "instruction": _link_bar_instruction("FB_Rocker_L60", L4, 14.0, 22.0, 8.0)},
            ],
            "constraints": [
                {"id": "J1", "type": "revolute", "body_a": "ground", "body_b": "crank", "anchor_a": [0, 0, 0], "anchor_b": [0, 0, 0], "axis": [0, 0, 1], "ref_a": [1, 0, 0], "ref_b": [1, 0, 0]},
                {"id": "J2", "type": "revolute", "body_a": "crank", "body_b": "coupler", "anchor_a": [L2, 0, 0], "anchor_b": [0, 0, 0], "axis": [0, 0, 1]},
                {"id": "J3", "type": "revolute", "body_a": "coupler", "body_b": "rocker", "anchor_a": [L3, 0, 0], "anchor_b": [L4, 0, 0], "axis": [0, 0, 1]},
                {"id": "J4", "type": "revolute", "body_a": "ground", "body_b": "rocker", "anchor_a": [L1, 0, 0], "anchor_b": [0, 0, 0], "axis": [0, 0, 1]},
            ],
            "driver": {"constraint_id": "J1", "start": 0.0, "end": 360.0, "steps": 37},
        }

    if key == "gear_train":
        z1, z2, m = 16, 24, 3.0
        cd = 0.5 * m * (z1 + z2)  # 60.0 mm
        ground_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "GT_Gearbox_Base",
            "manufacturing": {"material": "Q235B"},
            "features": [
                {
                    "id": "PLATE",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": -10,
                    "profile": {"type": "rect", "x": -40, "y": -48, "w": 152, "h": 96},
                    "depth": 10,
                },
                {
                    "id": "SHAFT_HOLES",
                    "op": "hole",
                    "plane": "front",
                    "start_offset": 0,
                    "diameter": 12,
                    "through": True,
                    "positions": [[0, 0], [cd, 0]],
                },
            ],
        }
        g1_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "GT_Pinion_Z16",
            "manufacturing": {"material": "45"},
            "features": [
                {
                    "id": "TEETH1",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 2,
                    "profile": {"type": "polygon", "points": _spur_gear_polygon_points(z1, m, phase_deg=0.0)},
                    "depth": 12,
                },
                {
                    "id": "BORE1",
                    "op": "hole",
                    "plane": "front",
                    "start_offset": 14,
                    "diameter": 12,
                    "through": True,
                    "positions": [[0, 0]],
                },
                {
                    "id": "INDEX1",
                    "op": "hole",
                    "plane": "front",
                    "start_offset": 14,
                    "diameter": 5,
                    "through": True,
                    "positions": [[14, 0]],
                },
            ],
        }
        g2_instr = {
            "version": "2.0",
            "unit": "mm",
            "name": "GT_Gear_Z24",
            "manufacturing": {"material": "45"},
            "features": [
                {
                    "id": "TEETH2",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 2,
                    "profile": {"type": "polygon", "points": _spur_gear_polygon_points(z2, m, phase_deg=180.0 / z2)},
                    "depth": 12,
                },
                {
                    "id": "BORE2",
                    "op": "hole",
                    "plane": "front",
                    "start_offset": 14,
                    "diameter": 14,
                    "through": True,
                    "positions": [[0, 0]],
                },
                {
                    "id": "INDEX2",
                    "op": "hole",
                    "plane": "front",
                    "start_offset": 14,
                    "diameter": 6,
                    "through": True,
                    "positions": [[-22, 0]],
                },
            ],
        }
        return {
            "mechanism_name": "GearTrain_Z16_Z24_Mechanism",
            "preset": "gear_train",
            "description": "外啮合双级齿轮定传动比机构（z1=16 / z2=24 / m=3，中心距 60 mm，传动比 -2/3 精确反相啮合）",
            "parts": [
                {"id": "ground", "name": "齿轮箱底板 (Ground)", "fixed": True, "pos_mm": [0, 0, 0], "color": [0.54, 0.62, 0.72], "instruction": ground_instr},
                {"id": "gear1", "name": "主动小齿轮 z1=16", "pos_mm": [0, 0, 0], "color": [0.14, 0.66, 0.90], "instruction": g1_instr},
                {"id": "gear2", "name": "从动大齿轮 z2=24", "pos_mm": [cd, 0, 0], "color": [0.90, 0.60, 0.18], "instruction": g2_instr},
            ],
            "constraints": [
                {"id": "J_G1", "type": "revolute", "body_a": "ground", "body_b": "gear1", "anchor_a": [0, 0, 0], "anchor_b": [0, 0, 0], "axis": [0, 0, 1], "ref_a": [1, 0, 0], "ref_b": [1, 0, 0]},
                {"id": "J_G2", "type": "revolute", "body_a": "ground", "body_b": "gear2", "anchor_a": [cd, 0, 0], "anchor_b": [0, 0, 0], "axis": [0, 0, 1], "ref_a": [1, 0, 0], "ref_b": [1, 0, 0]},
                {"id": "G_MESH", "type": "gear_ratio", "body_a": "gear1", "body_b": "gear2", "axis": [0, 0, 1], "ref_a": [1, 0, 0], "ref_b": [1, 0, 0], "ratio": -float(z1) / float(z2)},
            ],
            "driver": {"constraint_id": "J_G1", "start": 0.0, "end": 360.0, "steps": 37},
        }

    raise ValueError(f"未知闭环机构演示预设：{preset!r}（可选：slider_crank / four_bar / gear_train）")


# ---------------------------------------------------------------------------
# Full 3D Closed-Loop Mechanism Builder + Multi-Station 3D Boolean Clash Sweep
# ---------------------------------------------------------------------------

def build_occ_mechanism_assembly(
    mechanism_name: str,
    parts: list[dict[str, Any]],
    constraints: list[dict[str, Any]],
    *,
    driver: dict[str, Any] | None = None,
    check_collision: bool = True,
    collision_samples: int = 12,
    ignored_pairs: list[list[str]] | None = None,
    out_dir: str | Path | None = None,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Solve 3D GCS closed-loop kinematics, assemble 3D OpenCASCADE solids, sweep full-cycle
    3D Boolean collisions, and emit combined `.STEP` + 6-DOF animation `mechanism.mesh.json`."""
    import gmsh  # type: ignore

    if not isinstance(parts, list) or len(parts) < 2:
        raise ValueError("闭环机构仿真至少需要 2 个刚体零件。")
    if len(parts) > 24:
        raise ValueError("单次闭环机构 3D 仿真最多支持 24 个刚体零件。")

    # 1. Solve full-cycle 3D SE(3) kinematics via SciPy GCS
    body_specs = [
        {
            "id": str(p.get("id") or f"P{i + 1}").strip(),
            "name": str(p.get("name") or p.get("id") or f"Part_{i + 1}").strip(),
            "fixed": bool(p.get("fixed", False)),
            "pos_mm": p.get("pos_mm") or [0.0, 0.0, 0.0],
            "rot_deg": p.get("rot_deg") or [0.0, 0.0, 0.0],
        }
        for i, p in enumerate(parts)
    ]
    gcs_res = gcs.solve_mechanism_trajectory(body_specs, constraints, driver=driver)
    stations = gcs_res["stations"]
    st0 = stations[0]

    root = Path(project_root or PROJECT_ROOT).resolve()
    out_root = app_paths.get_output_root(root, create=True).resolve()
    mech_id = f"MECH_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{uuid4().hex[:6]}"
    safe_name = _safe_slug(mechanism_name or "AIMR_Mechanism")
    target_dir = Path(out_dir).resolve() if out_dir else (out_root / "occ_mechanisms" / mech_id).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    sub_parts_dir = target_dir / "_parts"
    sub_parts_dir.mkdir(parents=True, exist_ok=True)

    # 2. Build / resolve every member part STEP in part-local coordinates
    resolved_parts: list[dict[str, Any]] = []
    for idx, (raw_p, bspec) in enumerate(zip(parts, body_specs)):
        pid = bspec["id"]
        pname = bspec["name"]
        if raw_p.get("step_path"):
            sp = factory_release_pack.resolve_safe_artifact(raw_p["step_path"], project_root=root, must_exist=True)
            if sp.suffix.lower() not in (".step", ".stp"):
                raise ValueError(f"零件 {pname} 必须是 .step/.stp 文件：{sp.name}")
        elif isinstance(raw_p.get("instruction"), dict):
            built = occ_builder.build_part_occ(
                raw_p["instruction"],
                out_dir=sub_parts_dir / f"{idx + 1:02d}_{_safe_slug(pid)}",
                project_root=root,
            )
            sp = Path(built["step"]).resolve()
        else:
            raise ValueError(f"零件 {pname} 必须提供 step_path 或 instruction。")
        resolved_parts.append({
            "id": pid,
            "name": pname,
            "fixed": bspec["fixed"],
            "step_path": sp,
            "color": _normalize_color(raw_p.get("color"), idx),
            "material": str(raw_p.get("material") or (raw_p.get("instruction") or {}).get("manufacturing", {}).get("material") or "").strip(),
        })

    ignored_set = {frozenset((str(a), str(b))) for pair in (ignored_pairs or []) if isinstance(pair, (list, tuple)) and len(pair) == 2 for a, b in [pair]}

    step_out = target_dir / f"{safe_name}.step"
    mesh_out = target_dir / f"{safe_name}.mechanism.mesh.json"
    collision_report: list[dict[str, Any]] = []
    clash_overlays: list[dict[str, Any]] = []
    total_clash_stations = 0

    with occ_builder._OCC_BUILD_LOCK:
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add(safe_name)
            occ = gmsh.model.occ

            # Load every part at station 0 world pose
            comp_vols: list[list[tuple[int, int]]] = []
            part_records: list[dict[str, Any]] = []
            for idx, rp in enumerate(resolved_parts):
                before = set(gmsh.model.getEntities(3))
                occ.importShapes(str(rp["step_path"]))
                occ.synchronize()
                after = set(gmsh.model.getEntities(3))
                new_vols = sorted(after - before)
                if not new_vols:
                    raise ValueError(f"零件 {rp['name']} STEP 中未包含有效三维实体。")

                mat0_row = _col_major_to_row_major_16(st0["poses"][rp["id"]]["mat4_col"])
                occ.affineTransform(new_vols, mat0_row)
                occ.synchronize()
                comp_vols.append(new_vols)

                bb = gmsh.model.getBoundingBox(new_vols[0][0], new_vols[0][1])
                for d, t in new_vols[1:]:
                    b2 = gmsh.model.getBoundingBox(d, t)
                    bb = (min(bb[0], b2[0]), min(bb[1], b2[1]), min(bb[2], b2[2]), max(bb[3], b2[3]), max(bb[4], b2[4]), max(bb[5], b2[5]))
                vol_mm3 = sum(abs(float(occ.getMass(d, t))) for d, t in new_vols)
                part_records.append({
                    "id": rp["id"],
                    "name": rp["name"],
                    "fixed": rp["fixed"],
                    "material": rp["material"],
                    "color": rp["color"],
                    "volume_mm3": round(vol_mm3, 2),
                    "bounds_mm": [round(float(v), 3) for v in bb],
                })

            # Export station-0 multi-body STEP BEFORE collision copies / meshing
            gmsh.write(str(step_out))

            # Full-cycle coupled 3D Boolean collision sweep across sampled converged stations
            if check_collision:
                conv_stations = [st for st in stations if st["converged"]]
                if len(conv_stations) <= collision_samples:
                    sample_list = conv_stations
                else:
                    idxs = sorted({int(round(k * (len(conv_stations) - 1) / max(1, collision_samples - 1))) for k in range(collision_samples)})
                    sample_list = [conv_stations[i] for i in idxs]

                n_parts = len(resolved_parts)
                for st in sample_list:
                    station_clashes: list[dict[str, Any]] = []
                    # Clone all parts to this station's exact SE(3) pose
                    cloned_vols: list[list[tuple[int, int]]] = []
                    cloned_bbs: list[list[float]] = []
                    try:
                        for p_idx, rp in enumerate(resolved_parts):
                            copies = occ.copy(comp_vols[p_idx])
                            rel_row = _col_major_to_row_major_16(st["poses"][rp["id"]]["rel_mat4_col"])
                            occ.affineTransform(copies, rel_row)
                            cloned_vols.append(copies)
                        occ.synchronize()
                        for p_idx in range(n_parts):
                            vs = cloned_vols[p_idx]
                            bb = list(gmsh.model.getBoundingBox(vs[0][0], vs[0][1]))
                            for d, t in vs[1:]:
                                b2 = gmsh.model.getBoundingBox(d, t)
                                bb = [min(bb[0], b2[0]), min(bb[1], b2[1]), min(bb[2], b2[2]), max(bb[3], b2[3]), max(bb[4], b2[4]), max(bb[5], b2[5])]
                            cloned_bbs.append(bb)

                        for i in range(n_parts):
                            for j in range(i + 1, n_parts):
                                pid_i, pid_j = resolved_parts[i]["id"], resolved_parts[j]["id"]
                                if resolved_parts[i]["fixed"] and resolved_parts[j]["fixed"]:
                                    continue
                                if frozenset((pid_i, pid_j)) in ignored_set:
                                    continue
                                if not _aabb_overlap(cloned_bbs[i], cloned_bbs[j]):
                                    continue
                                inter, _ = occ.intersect(cloned_vols[i], cloned_vols[j], removeObject=False, removeTool=False)
                                occ.synchronize()
                                inter_3d = [(d, t) for d, t in inter if d == 3]
                                if inter_3d:
                                    ov_vol = sum(abs(float(occ.getMass(d, t))) for d, t in inter_3d)
                                    if ov_vol >= _MIN_CLASH_MM3:
                                        station_clashes.append({
                                            "part_a_id": pid_i,
                                            "part_b_id": pid_j,
                                            "volume_mm3": round(ov_vol, 3),
                                            "station": st["station"],
                                            "driver_value": st["driver_value"],
                                        })
                                        if len(clash_overlays) < 24:
                                            cm = _extract_clash_mesh_isolated(gmsh, inter_3d)
                                            if cm["positions"]:
                                                clash_overlays.append({
                                                    "id": f"mech_clash_{st['station']}_{pid_i}_{pid_j}",
                                                    "kind": "motion_clash",
                                                    "station": st["station"],
                                                    "station_fraction": st["fraction"],
                                                    "part_a_id": pid_i,
                                                    "part_b_id": pid_j,
                                                    "volume_mm3": round(ov_vol, 3),
                                                    "positions": cm["positions"],
                                                    "normals": cm["normals"],
                                                    "edges": cm["edges"],
                                                })
                                    occ.remove(inter_3d, recursive=True)
                                    occ.synchronize()
                    finally:
                        all_clones = [ent for grp in cloned_vols for ent in grp]
                        if all_clones:
                            occ.remove(all_clones, recursive=True)
                            occ.synchronize()

                    if station_clashes:
                        total_clash_stations += 1
                    collision_report.append({
                        "station": st["station"],
                        "fraction": st["fraction"],
                        "driver_value": st["driver_value"],
                        "clash_count": len(station_clashes),
                        "clashes": station_clashes,
                        "status": "INTERFERENCE_DETECTED" if station_clashes else "CLEARANCE_OK",
                    })

            # Mesh reference station-0 assembly once for 60 FPS WebGL 6-DOF animation
            all_bb = gmsh.model.getBoundingBox(-1, -1)
            diag = max(20.0, math.hypot(all_bb[3] - all_bb[0], all_bb[4] - all_bb[1], all_bb[5] - all_bb[2]))
            gmsh.option.setNumber("Mesh.CharacteristicLengthMin", max(0.8, diag / 55.0))
            gmsh.option.setNumber("Mesh.CharacteristicLengthMax", max(2.2, diag / 20.0))
            gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 12)
            gmsh.model.mesh.generate(2)
            tags, coords, _ = gmsh.model.mesh.getNodes()
            coord_map = {int(tag): (float(coords[3 * i]), float(coords[3 * i + 1]), float(coords[3 * i + 2])) for i, tag in enumerate(tags)}

            mesh_parts: list[dict[str, Any]] = []
            tot_tris = 0
            tot_edges = 0
            for idx, vols in enumerate(comp_vols):
                m = _extract_volumes_mesh(gmsh, vols, coord_map)
                rec = part_records[idx]
                mesh_parts.append({
                    "id": rec["id"],
                    "name": rec["name"],
                    "material": rec["material"],
                    "color": rec["color"],
                    "bounds": rec["bounds_mm"],
                    "explode_vector": [0.0, 0.0, round(idx * 14.0, 2)],
                    "positions": m["positions"],
                    "normals": m["normals"],
                    "edges": m["edges"],
                })
                tot_tris += m["triangle_count"]
                tot_edges += m["edge_segment_count"]
        finally:
            gmsh.finalize()

    # Compute swept overall bounds across all stations so camera frames full mechanism motion cleanly!
    all_pts = []
    for st in stations:
        for pr in part_records:
            bb = pr["bounds_mm"]
            M = np.asarray(st["poses"][pr["id"]]["rel_mat4_col"], dtype=np.float64).reshape(4, 4).T
            for cx in (bb[0], bb[3]):
                for cy in (bb[1], bb[4]):
                    for cz in (bb[2], bb[5]):
                        p = M @ np.array([cx, cy, cz, 1.0])
                        all_pts.append(p[:3])
    pts_arr = np.asarray(all_pts, dtype=np.float64)
    swept_bounds = [
        round(float(np.min(pts_arr[:, 0])), 3),
        round(float(np.min(pts_arr[:, 1])), 3),
        round(float(np.min(pts_arr[:, 2])), 3),
        round(float(np.max(pts_arr[:, 0])), 3),
        round(float(np.max(pts_arr[:, 1])), 3),
        round(float(np.max(pts_arr[:, 2])), 3),
    ]
    swept_bbox = [round(swept_bounds[k + 3] - swept_bounds[k], 3) for k in range(3)]

    clash_by_station = {c["station"]: c["clash_count"] for c in collision_report}
    compact_stations = [
        {
            "station": st["station"],
            "fraction": st["fraction"],
            "driver_value": st["driver_value"],
            "driver_unit": st["driver_unit"],
            "converged": st["converged"],
            "max_pos_err_mm": st["max_pos_err_mm"],
            "clash_count": clash_by_station.get(st["station"], 0),
            "poses": {pid: pdata["rel_mat4_col"] for pid, pdata in st["poses"].items()},
        }
        for st in stations
    ]

    if not gcs_res["all_converged"]:
        overall_status = "KINEMATIC_UNREACHABLE"
    elif total_clash_stations > 0:
        overall_status = "INTERFERENCE_DETECTED"
    else:
        overall_status = "CLEARANCE_OK"

    mesh_payload = {
        "assembly_name": mechanism_name,
        "mechanism_mode": True,
        "driver_constraint_id": gcs_res["driver_constraint_id"],
        "driver_unit": gcs_res["driver_unit"],
        "bounds": swept_bounds,
        "bbox_mm": swept_bbox,
        "triangle_count": tot_tris,
        "edge_segment_count": tot_edges,
        "overall_status": overall_status,
        "interference_free": total_clash_stations == 0 and gcs_res["all_converged"],
        "clash_overlays": clash_overlays,
        "mechanism_stations": compact_stations,
        "parts": mesh_parts,
    }
    mesh_out.write_text(json.dumps(mesh_payload, ensure_ascii=False), encoding="utf-8")

    rel_step = step_out.relative_to(out_root).as_posix() if step_out.is_relative_to(out_root) else ""
    report = {
        "ok": True,
        "engine": "opencascade_closed_loop_mechanism_v4.8",
        "sw_solver_calls": 0,
        "solidworks_required": False,
        "mechanism_id": mech_id,
        "assembly_id": mech_id,
        "mechanism_name": mechanism_name,
        "assembly_name": mechanism_name,
        "built_at": _utc_now(),
        "part_count": len(part_records),
        "parts": part_records,
        "kinematics": {
            "status": gcs_res["status"],
            "all_converged": gcs_res["all_converged"],
            "converged_count": gcs_res["converged_count"],
            "station_count": gcs_res["station_count"],
            "unreachable_stations": gcs_res["unreachable_stations"],
            "max_pos_err_mm": gcs_res["max_pos_err_mm"],
            "max_ang_err_deg": gcs_res["max_ang_err_deg"],
            "driver_constraint_id": gcs_res["driver_constraint_id"],
            "driver_unit": gcs_res["driver_unit"],
        },
        "collision_check": {
            "enabled": bool(check_collision),
            "sampled_stations": len(collision_report),
            "clashing_stations": total_clash_stations,
            "clash_overlay_count": len(clash_overlays),
            "interference_free": total_clash_stations == 0,
            "stations": collision_report,
        },
        "overall_status": overall_status,
        "interference_free": total_clash_stations == 0 and gcs_res["all_converged"],
        "swept_bounds_mm": swept_bounds,
        "bbox_mm": swept_bbox,
        "step_path": str(step_out),
        "step": str(step_out),
        "relative_step_path": rel_step,
        "step_bytes": step_out.stat().st_size,
        "step_sha256": _sha256_file(step_out),
        "mesh_path": str(mesh_out),
        "mesh_json": str(mesh_out),
        "triangle_count": tot_tris,
        "edge_segment_count": tot_edges,
        "urls": {
            "step": f"/api/workbench/mechanism/{mech_id}/file/step",
            "mesh_json": f"/api/workbench/mechanism/{mech_id}/file/mesh",
        },
    }
    (target_dir / "mechanism_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return report


def build_demo_mechanism(
    preset: str = "slider_crank",
    *,
    check_collision: bool = True,
    collision_samples: int = 12,
    out_dir: str | Path | None = None,
    project_root: Path | None = None,
) -> dict[str, Any]:
    spec = get_demo_mechanism_spec(preset)
    res = build_occ_mechanism_assembly(
        spec["mechanism_name"],
        spec["parts"],
        spec["constraints"],
        driver=spec["driver"],
        check_collision=check_collision,
        collision_samples=collision_samples,
        out_dir=out_dir,
        project_root=project_root,
    )
    res["preset"] = spec["preset"]
    res["description"] = spec["description"]
    return res


def get_occ_mechanism_file(mech_id: str, kind: str, *, project_root: Path | None = None) -> Path:
    """Safely locate an output file (`step` / `mesh`) for a closed-loop mechanism_id."""
    mid = str(mech_id or "").strip()
    if not _MECH_ID_RE.match(mid):
        raise ValueError(f"非法机构仿真编号：{mech_id!r}")
    ext_map = {"step": "*.step", "mesh": "*.mechanism.mesh.json"}
    pat = ext_map.get(str(kind or "").lower())
    if not pat:
        raise ValueError(f"不支持的文件类型：{kind!r}（可选：step / mesh）")
    root = Path(project_root or PROJECT_ROOT).resolve()
    base = (app_paths.get_output_root(root) / "occ_mechanisms").resolve()
    mdir = (base / mid).resolve()
    if not mdir.is_dir() or not mdir.is_relative_to(base):
        raise FileNotFoundError(f"未找到机构仿真记录：{mid}")
    matches = sorted(mdir.glob(pat))
    if not matches:
        raise FileNotFoundError(f"机构仿真记录 {mid} 中不存在 {kind} 文件")
    return matches[0]
