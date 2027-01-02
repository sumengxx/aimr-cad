# -*- coding: utf-8 -*-
"""Exact OpenCASCADE B-Rep Mass Properties, 3x3 Inertia Tensor & Robotics URDF/MJCF Exporter (v1.9.0, Zero COM).

Computes SolidWorks-parity analytical B-rep mass properties directly from `.STEP/.STP` solids
(zero triangle-mesh approximation error):
  - Exact B-rep volume (mm^3 / cm^3 / m^3) & surface area (mm^2 / cm^2)
  - Exact Center of Mass (mm & m)
  - Exact symmetric 3x3 Inertia Tensor about CoM AND about World Origin (kg*mm^2 & SI kg*m^2)
  - Principal Moments of Inertia (I1 <= I2 <= I3), Right-Handed Principal Axes R in SO(3),
    exact Unit Quaternion (w, x, y, z), and Radii of Gyration (mm)
  - Multi-part / multi-material assembly aggregation via 3D Parallel Axis Theorem (Steiner's theorem)
  - Physics-engine stability verification (positive mass, SPD inertia tensor, triangle inequality)
  - Ready-to-paste ROS/Gazebo/Isaac URDF `<inertial>` / `<link>` XML and MuJoCo MJCF `<inertial>` XML
"""

from __future__ import annotations

import math
from pathlib import Path
import re
from typing import Any

import numpy as np

try:
    from core import manufacturing_primitives as mfg_prim
except ImportError:
    from src.core import manufacturing_primitives as mfg_prim


_EXTRA_DENSITIES_KG_M3: dict[str, tuple[str, float]] = {
    "45": ("45 钢", 7850.0),
    "45_QT": ("45 钢 (调质)", 7850.0),
    "40CR": ("40Cr 合金结构钢", 7850.0),
    "40CR_QT": ("40Cr 调质", 7850.0),
    "Q235": ("Q235B 碳素结构钢", 7850.0),
    "Q235B": ("Q235B 碳素结构钢", 7850.0),
    "304": ("304 不锈钢", 7930.0),
    "SUS304": ("304 不锈钢", 7930.0),
    "316": ("316L 不锈钢", 7980.0),
    "316L": ("316L 不锈钢", 7980.0),
    "6061": ("6061-T6 铝合金", 2700.0),
    "6061_T6": ("6061-T6 铝合金", 2700.0),
    "7075": ("7075-T6 铝合金", 2810.0),
    "7075_T6": ("7075-T6 铝合金", 2810.0),
    "ADC12": ("ADC12 压铸铝", 2700.0),
    "HT200": ("HT200 灰铸铁", 7200.0),
    "HT250": ("HT250 灰铸铁", 7250.0),
    "QT450": ("QT450-10 球墨铸铁", 7100.0),
    "C360": ("C360 易切黄铜", 8500.0),
    "C360_BRASS": ("C360 易切黄铜", 8500.0),
    "BRASS": ("黄铜", 8500.0),
    "BRONZE": ("锡青铜", 8800.0),
    "TI6AL4V": ("Ti-6Al-4V 钛合金", 4430.0),
    "TC4": ("TC4 (Ti-6Al-4V) 钛合金", 4430.0),
    "POM": ("POM 聚甲醛 (赛钢)", 1410.0),
    "PA66": ("PA66 尼龙", 1140.0),
    "ABS": ("ABS 工程塑料", 1050.0),
    "PLA": ("PLA 3D打印耗材", 1240.0),
    "PETG": ("PETG 3D打印耗材", 1270.0),
    "NBR70": ("NBR 70A 丁腈橡胶", 1250.0),
    "GCR15": ("GCr15 轴承钢", 7810.0),
}


def resolve_material_density(
    material: str | None = None,
    density_kg_m3: float | None = None,
) -> tuple[str, float, str]:
    """Resolve (material_label, density_kg_m3, source_note) without silently fabricating unknown alloys."""
    if density_kg_m3 is not None:
        rho = float(density_kg_m3)
        if not (math.isfinite(rho) and 10.0 <= rho <= 25000.0):
            raise ValueError(f"density_kg_m3={rho} 超出物理合理范围 [10, 25000] kg/m³")
        lbl = str(material or f"Custom({rho:g} kg/m³)").strip()
        return lbl, rho, "explicit_density_kg_m3"

    raw = str(material or "45").strip()
    if not raw:
        raw = "45"
    # 1. Exact lookup in manufacturing_primitives.MATERIAL_LIBRARY
    lib = getattr(mfg_prim, "MATERIAL_LIBRARY", {}) or {}
    if raw in lib and "density_kg_m3" in lib[raw]:
        return raw, float(lib[raw]["density_kg_m3"]), "material_library"
    norm = re.sub(r"[\s\-/]+", "_", raw.upper()).strip("_")
    for k, entry in lib.items():
        if re.sub(r"[\s\-/]+", "_", str(k).upper()).strip("_") == norm and "density_kg_m3" in entry:
            return str(k), float(entry["density_kg_m3"]), "material_library"
    if norm in _EXTRA_DENSITIES_KG_M3:
        lbl, rho = _EXTRA_DENSITIES_KG_M3[norm]
        return lbl, rho, "standard_engineering_density_table"
    raise ValueError(
        f"未识别的材料牌号 {material!r}（为防瞎猜不自动降级；请选用内置牌号如 45/40Cr/Q235B/304/6061/7075/HT250/C360/POM/Ti6Al4V/PLA 或显式传入 density_kg_m3）"
    )


def _parallel_axis_shift(mass: float, d_vec: np.ndarray) -> np.ndarray:
    """Steiner parallel-axis shift matrix: m * (||d||^2 * I_3 - d * d^T)."""
    d = np.asarray(d_vec, dtype=np.float64).reshape(3)
    return float(mass) * (float(np.dot(d, d)) * np.eye(3, dtype=np.float64) - np.outer(d, d))


def _rotmat_to_quat_wxyz(R: np.ndarray) -> tuple[float, float, float, float]:
    """Convert a proper right-handed 3x3 rotation matrix R in SO(3) to unit quaternion (w, x, y, z)."""
    m = np.asarray(R, dtype=np.float64).reshape(3, 3)
    tr = float(m[0, 0] + m[1, 1] + m[2, 2])
    if tr > 0.0:
        s = math.sqrt(tr + 1.0) * 2.0
        w = 0.25 * s
        x = (m[2, 1] - m[1, 2]) / s
        y = (m[0, 2] - m[2, 0]) / s
        z = (m[1, 0] - m[0, 1]) / s
    elif m[0, 0] >= m[1, 1] and m[0, 0] >= m[2, 2]:
        s = math.sqrt(max(1e-18, 1.0 + m[0, 0] - m[1, 1] - m[2, 2])) * 2.0
        w = (m[2, 1] - m[1, 2]) / s
        x = 0.25 * s
        y = (m[0, 1] + m[1, 0]) / s
        z = (m[0, 2] + m[2, 0]) / s
    elif m[1, 1] >= m[2, 2]:
        s = math.sqrt(max(1e-18, 1.0 + m[1, 1] - m[0, 0] - m[2, 2])) * 2.0
        w = (m[0, 2] - m[2, 0]) / s
        x = (m[0, 1] + m[1, 0]) / s
        y = 0.25 * s
        z = (m[1, 2] + m[2, 1]) / s
    else:
        s = math.sqrt(max(1e-18, 1.0 + m[2, 2] - m[0, 0] - m[1, 1])) * 2.0
        w = (m[1, 0] - m[0, 1]) / s
        x = (m[0, 2] + m[2, 0]) / s
        y = (m[1, 2] + m[2, 1]) / s
        z = 0.25 * s
    norm = math.sqrt(w * w + x * x + y * y + z * z)
    if norm <= 1e-15:
        return (1.0, 0.0, 0.0, 0.0)
    if w < 0.0:
        w, x, y, z = -w, -x, -y, -z
    return (w / norm, x / norm, y / norm, z / norm)


def _extract_step_brep_moments(step_path: Path) -> dict[str, Any]:
    """Read a STEP file in Gmsh OpenCASCADE and return exact unit-density B-rep volume, area, CoM, bbox & CoM inertia (mm^5)."""
    import gmsh

    if not step_path.is_file():
        raise FileNotFoundError(f"STEP 文件不存在：{step_path}")

    started_here = not gmsh.isInitialized()
    if started_here:
        gmsh.initialize()
    gmsh.option.setNumber("General.Terminal", 0)
    model_name = f"aimr_mass_{abs(hash((str(step_path), step_path.stat().st_mtime_ns))) % 10**9}"
    try:
        gmsh.model.add(model_name)
        occ = gmsh.model.occ
        occ.importShapes(str(step_path))
        occ.synchronize()
        vols = occ.getEntities(3)
        if not vols:
            raise ValueError(f"STEP 文件未包含任何 3D 实体 (Volume)：{step_path.name}")

        total_vol = 0.0
        total_area = 0.0
        com_accum = np.zeros(3, dtype=np.float64)
        bodies_raw: list[tuple[float, np.ndarray, np.ndarray]] = []
        bbs: list[tuple[float, float, float, float, float, float]] = []

        for dim, vtag in vols:
            vol_i = abs(float(occ.getMass(3, vtag)))
            if not math.isfinite(vol_i) or vol_i <= 1e-9:
                continue
            com_i = np.array(occ.getCenterOfMass(3, vtag), dtype=np.float64)
            mat_i = np.array(occ.getMatrixOfInertia(3, vtag), dtype=np.float64).reshape(3, 3)
            # Symmetrize tiny floating-point asymmetry
            mat_i = 0.5 * (mat_i + mat_i.T)
            total_vol += vol_i
            com_accum += vol_i * com_i
            bodies_raw.append((vol_i, com_i, mat_i))
            bbs.append(tuple(float(v) for v in gmsh.model.getBoundingBox(3, vtag)))
            bfaces = gmsh.model.getBoundary([(3, vtag)], combined=False, oriented=False, recursive=False)
            seen_f: set[int] = set()
            for fd, ft in bfaces:
                aft = abs(int(ft))
                if fd == 2 and aft not in seen_f:
                    seen_f.add(aft)
                    try:
                        total_area += abs(float(occ.getMass(2, aft)))
                    except Exception:
                        pass

        if total_vol <= 1e-9 or not bodies_raw:
            raise ValueError(f"STEP 文件有效体积为零：{step_path.name}")

        com_total = com_accum / total_vol
        I_unit_com = np.zeros((3, 3), dtype=np.float64)
        for vol_i, com_i, mat_i in bodies_raw:
            I_unit_com += mat_i + _parallel_axis_shift(vol_i, com_i - com_total)
        I_unit_com = 0.5 * (I_unit_com + I_unit_com.T)

        bbox = (
            min(b[0] for b in bbs),
            min(b[1] for b in bbs),
            min(b[2] for b in bbs),
            max(b[3] for b in bbs),
            max(b[4] for b in bbs),
            max(b[5] for b in bbs),
        )
        return {
            "body_count": len(bodies_raw),
            "volume_mm3": total_vol,
            "surface_area_mm2": total_area,
            "com_mm": com_total,
            "I_unit_com_mm5": I_unit_com,
            "bbox_mm": bbox,
        }
    finally:
        try:
            gmsh.model.remove()
        except Exception:
            pass
        if started_here:
            try:
                gmsh.finalize()
            except Exception:
                pass


def _finalize_inertia_report(
    *,
    link_name: str,
    total_mass_kg: float,
    total_vol_mm3: float,
    total_area_mm2: float,
    com_mm: np.ndarray,
    I_com_kg_mm2: np.ndarray,
    bbox_mm: tuple[float, float, float, float, float, float],
    mesh_filename: str,
    scale_to_meters: float = 0.001,
) -> dict[str, Any]:
    s = float(scale_to_meters)
    s2 = s * s
    I_com_kg_mm2 = 0.5 * (I_com_kg_mm2 + I_com_kg_mm2.T)
    I_com_si = I_com_kg_mm2 * s2  # kg*m^2
    com_m = com_mm * s

    I_origin_kg_mm2 = I_com_kg_mm2 + _parallel_axis_shift(total_mass_kg, com_mm)
    I_origin_si = I_origin_kg_mm2 * s2

    # Eigen-decomposition for principal moments & right-handed principal axes
    eigvals, eigvecs = np.linalg.eigh(I_com_si)
    # Sort ascending I1 <= I2 <= I3
    order = np.argsort(eigvals)
    eigvals = eigvals[order]
    R = eigvecs[:, order]
    if np.linalg.det(R) < 0.0:
        R[:, 2] = -R[:, 2]
    quat_wxyz = _rotmat_to_quat_wxyz(R)

    i1, i2, i3 = float(eigvals[0]), float(eigvals[1]), float(eigvals[2])
    spd_ok = bool(total_mass_kg > 0.0 and i1 > 0.0)
    tri_ok = bool((i1 + i2) >= i3 * (1.0 - 1e-6))

    radii_gyr_mm = [
        round(math.sqrt(max(0.0, float(I_com_kg_mm2[k, k]) / max(total_mass_kg, 1e-18))), 4)
        for k in range(3)
    ]

    def _fmt_si(v: float) -> str:
        return f"{0.0 if abs(v) < 1e-15 else v:.8g}"

    ixx, iyy, izz = float(I_com_si[0, 0]), float(I_com_si[1, 1]), float(I_com_si[2, 2])
    ixy, ixz, iyz = float(I_com_si[0, 1]), float(I_com_si[0, 2]), float(I_com_si[1, 2])

    urdf_inertial = (
        f'<inertial>\n'
        f'  <origin xyz="{_fmt_si(com_m[0])} {_fmt_si(com_m[1])} {_fmt_si(com_m[2])}" rpy="0 0 0"/>\n'
        f'  <mass value="{total_mass_kg:.6g}"/>\n'
        f'  <inertia ixx="{_fmt_si(ixx)}" ixy="{_fmt_si(ixy)}" ixz="{_fmt_si(ixz)}" '
        f'iyy="{_fmt_si(iyy)}" iyz="{_fmt_si(iyz)}" izz="{_fmt_si(izz)}"/>\n'
        f'</inertial>'
    )
    safe_link = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(link_name or "cad_link")).strip("_") or "cad_link"
    urdf_link = (
        f'<link name="{safe_link}">\n'
        + "\n".join("  " + ln for ln in urdf_inertial.splitlines())
        + "\n"
        + f'  <visual>\n'
        + f'    <origin xyz="0 0 0" rpy="0 0 0"/>\n'
        + f'    <geometry><mesh filename="package://robot_description/meshes/{mesh_filename}" scale="{s:g} {s:g} {s:g}"/></geometry>\n'
        + f'  </visual>\n'
        + f'  <collision>\n'
        + f'    <origin xyz="0 0 0" rpy="0 0 0"/>\n'
        + f'    <geometry><mesh filename="package://robot_description/meshes/{mesh_filename}" scale="{s:g} {s:g} {s:g}"/></geometry>\n'
        + f'  </collision>\n'
        + f'</link>'
    )
    mujoco_inertial = (
        f'<inertial pos="{_fmt_si(com_m[0])} {_fmt_si(com_m[1])} {_fmt_si(com_m[2])}" '
        f'quat="{quat_wxyz[0]:.6f} {quat_wxyz[1]:.6f} {quat_wxyz[2]:.6f} {quat_wxyz[3]:.6f}" '
        f'mass="{total_mass_kg:.6g}" '
        f'diaginertia="{_fmt_si(i1)} {_fmt_si(i2)} {_fmt_si(i3)}"/>'
    )

    return {
        "volume_mm3": round(total_vol_mm3, 4),
        "volume_cm3": round(total_vol_mm3 * 1e-3, 5),
        "surface_area_mm2": round(total_area_mm2, 4),
        "surface_area_cm2": round(total_area_mm2 * 1e-2, 5),
        "mass_kg": round(total_mass_kg, 6),
        "mass_g": round(total_mass_kg * 1000.0, 3),
        "bbox_mm": [round(v, 4) for v in bbox_mm],
        "dims_mm": [round(bbox_mm[3] - bbox_mm[0], 4), round(bbox_mm[4] - bbox_mm[1], 4), round(bbox_mm[5] - bbox_mm[2], 4)],
        "center_of_mass_mm": [round(float(v), 5) for v in com_mm],
        "center_of_mass_m": [round(float(v), 7) for v in com_m],
        "inertia_com_kg_mm2": {
            "Ixx": round(float(I_com_kg_mm2[0, 0]), 4),
            "Iyy": round(float(I_com_kg_mm2[1, 1]), 4),
            "Izz": round(float(I_com_kg_mm2[2, 2]), 4),
            "Ixy": round(float(I_com_kg_mm2[0, 1]), 4),
            "Ixz": round(float(I_com_kg_mm2[0, 2]), 4),
            "Iyz": round(float(I_com_kg_mm2[1, 2]), 4),
        },
        "inertia_com_kg_m2": {
            "ixx": float(f"{ixx:.8g}"),
            "iyy": float(f"{iyy:.8g}"),
            "izz": float(f"{izz:.8g}"),
            "ixy": float(f"{ixy:.8g}"),
            "ixz": float(f"{ixz:.8g}"),
            "iyz": float(f"{iyz:.8g}"),
        },
        "inertia_origin_kg_m2": {
            "ixx": float(f"{float(I_origin_si[0, 0]):.8g}"),
            "iyy": float(f"{float(I_origin_si[1, 1]):.8g}"),
            "izz": float(f"{float(I_origin_si[2, 2]):.8g}"),
            "ixy": float(f"{float(I_origin_si[0, 1]):.8g}"),
            "ixz": float(f"{float(I_origin_si[0, 2]):.8g}"),
            "iyz": float(f"{float(I_origin_si[1, 2]):.8g}"),
        },
        "principal_moments_kg_m2": [float(f"{i1:.8g}"), float(f"{i2:.8g}"), float(f"{i3:.8g}")],
        "principal_axes_matrix": [[round(float(R[r, c]), 6) for c in range(3)] for r in range(3)],
        "principal_quat_wxyz": [round(float(q), 6) for q in quat_wxyz],
        "radii_of_gyration_mm": radii_gyr_mm,
        "physics_validity": {
            "positive_definite_inertia": spd_ok,
            "triangle_inequality_ok": tri_ok,
            "simulator_ready": bool(spd_ok and tri_ok),
        },
        "urdf_inertial_xml": urdf_inertial,
        "urdf_link_xml": urdf_link,
        "mujoco_inertial_xml": mujoco_inertial,
    }


def analyze_mass_properties_and_urdf(
    *,
    step_path: str | Path | None = None,
    material: str | None = "45",
    density_kg_m3: float | None = None,
    components: list[dict[str, Any]] | None = None,
    link_name: str | None = None,
    scale_to_meters: float = 0.001,
) -> dict[str, Any]:
    """Compute exact OpenCASCADE B-rep mass properties, 3x3 inertia tensor & URDF/MuJoCo XML."""
    if components:
        if not isinstance(components, list) or len(components) == 0:
            raise ValueError("components 必须是非空零件列表")
        comp_reports: list[dict[str, Any]] = []
        total_mass = 0.0
        total_vol = 0.0
        total_area = 0.0
        com_accum = np.zeros(3, dtype=np.float64)
        comp_raw: list[tuple[float, np.ndarray, np.ndarray]] = []
        bbs: list[tuple[float, float, float, float, float, float]] = []

        for idx, comp in enumerate(components):
            sp = Path(str(comp.get("step_path") or "")).resolve()
            cname = str(comp.get("name") or sp.stem or f"part_{idx + 1}")
            mlbl, rho, msrc = resolve_material_density(comp.get("material"), comp.get("density_kg_m3"))
            rho_mm3 = rho * 1e-9
            m_data = _extract_step_brep_moments(sp)
            mass_i = m_data["volume_mm3"] * rho_mm3
            I_i = m_data["I_unit_com_mm5"] * rho_mm3
            total_mass += mass_i
            total_vol += m_data["volume_mm3"]
            total_area += m_data["surface_area_mm2"]
            com_accum += mass_i * m_data["com_mm"]
            comp_raw.append((mass_i, m_data["com_mm"], I_i))
            bbs.append(m_data["bbox_mm"])
            comp_reports.append({
                "name": cname,
                "step_file": sp.name,
                "material": mlbl,
                "density_kg_m3": rho,
                "density_source": msrc,
                "body_count": m_data["body_count"],
                "volume_mm3": round(m_data["volume_mm3"], 4),
                "mass_kg": round(mass_i, 6),
                "center_of_mass_mm": [round(float(v), 4) for v in m_data["com_mm"]],
            })

        com_total = com_accum / max(total_mass, 1e-18)
        I_total_com = np.zeros((3, 3), dtype=np.float64)
        for mass_i, com_i, I_i in comp_raw:
            I_total_com += I_i + _parallel_axis_shift(mass_i, com_i - com_total)
        bbox_all = (
            min(b[0] for b in bbs),
            min(b[1] for b in bbs),
            min(b[2] for b in bbs),
            max(b[3] for b in bbs),
            max(b[4] for b in bbs),
            max(b[5] for b in bbs),
        )
        lname = link_name or "assembly_link"
        summary = _finalize_inertia_report(
            link_name=lname,
            total_mass_kg=total_mass,
            total_vol_mm3=total_vol,
            total_area_mm2=total_area,
            com_mm=com_total,
            I_com_kg_mm2=I_total_com,
            bbox_mm=bbox_all,
            mesh_filename=f"{lname}.stl",
            scale_to_meters=scale_to_meters,
        )
        return {
            "ok": True,
            "mode": "multi_component_assembly",
            "engine": "opencascade_brep_exact_inertia_v1.9",
            "sw_solver_calls": 0,
            "component_count": len(comp_reports),
            "components": comp_reports,
            **summary,
        }

    if not step_path:
        raise ValueError("必须提供 step_path 或 components 参数")
    sp = Path(step_path).resolve()
    mlbl, rho, msrc = resolve_material_density(material, density_kg_m3)
    rho_mm3 = rho * 1e-9
    m_data = _extract_step_brep_moments(sp)
    mass_kg = m_data["volume_mm3"] * rho_mm3
    I_com_kg_mm2 = m_data["I_unit_com_mm5"] * rho_mm3
    lname = link_name or sp.stem
    summary = _finalize_inertia_report(
        link_name=lname,
        total_mass_kg=mass_kg,
        total_vol_mm3=m_data["volume_mm3"],
        total_area_mm2=m_data["surface_area_mm2"],
        com_mm=m_data["com_mm"],
        I_com_kg_mm2=I_com_kg_mm2,
        bbox_mm=m_data["bbox_mm"],
        mesh_filename=f"{sp.stem}.stl",
        scale_to_meters=scale_to_meters,
    )
    return {
        "ok": True,
        "mode": "single_part",
        "engine": "opencascade_brep_exact_inertia_v1.9",
        "sw_solver_calls": 0,
        "step_file": sp.name,
        "body_count": m_data["body_count"],
        "material": mlbl,
        "density_kg_m3": rho,
        "density_source": msrc,
        **summary,
    }
