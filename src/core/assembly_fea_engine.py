# -*- coding: utf-8 -*-
"""Multi-Material Conformal Bonded Assembly 3D C3D10 FEA Engine (v1.8.0).

Pure open-source, zero-COM (`sw_solver_calls = 0`) multi-body assembly finite element solver:
  - Imports 2..12 positioned `.STEP` solids into Gmsh OpenCASCADE and executes `occ.fragment()`
    so touching interfaces are split into exact shared conformal triangles (true C0 bonded contact
    with zero penalty-stiffness artifacts!).
  - Maps every fragmented volume back to its parent component material `(E_p, nu_p, yield_p, rho_p, cte_p)`.
  - Verifies full assembly mesh connectivity across bonded interfaces before solving.
  - Assembles vectorized C3D10 stiffness `K`, multi-material differential thermal expansion load
    `F_th = int B^T D_p (alpha_p * delta_T) dV`, and multi-material consistent mass `M(rho_p)`.
  - Recovers exact thermal-corrected per-element & per-component Von Mises stress, per-part
    safety factors `SF_p`, weakest-link `governing_part_id`, optional assembly modal frequencies,
    and renders a 2x2 Z-buffered Assembly Von Mises Stress + Exaggerated Deformation PNG.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import gc
import math
from pathlib import Path
import time
from typing import Any

import numpy as np

try:
    from core import workbench_fea_engine as wfea
except ImportError:
    from src.core import workbench_fea_engine as wfea

# Extended multi-material database (MPa, kg/m^3, 1/degC)
_ASM_MATERIALS: dict[str, dict[str, Any]] = {
    "Q235B": {"name": "Q235B 碳素结构钢", "E_mpa": 206000.0, "nu": 0.30, "yield_mpa": 235.0, "density_kg_m3": 7850.0, "cte_per_c": 1.20e-5},
    "45_QT": {"name": "45 钢（调质）", "E_mpa": 209000.0, "nu": 0.29, "yield_mpa": 355.0, "density_kg_m3": 7850.0, "cte_per_c": 1.15e-5},
    "40Cr_QT": {"name": "40Cr 合金钢（调质）", "E_mpa": 211000.0, "nu": 0.28, "yield_mpa": 785.0, "density_kg_m3": 7850.0, "cte_per_c": 1.18e-5},
    "304": {"name": "304 奥氏体不锈钢", "E_mpa": 193000.0, "nu": 0.29, "yield_mpa": 205.0, "density_kg_m3": 7930.0, "cte_per_c": 1.72e-5},
    "6061_T6": {"name": "6061-T6 铝合金", "E_mpa": 68900.0, "nu": 0.33, "yield_mpa": 240.0, "density_kg_m3": 2700.0, "cte_per_c": 2.36e-5},
    "7075_T6": {"name": "7075-T6 航空铝合金", "E_mpa": 71700.0, "nu": 0.33, "yield_mpa": 503.0, "density_kg_m3": 2810.0, "cte_per_c": 2.34e-5},
    "HT250": {"name": "HT250 灰铸铁", "E_mpa": 120000.0, "nu": 0.26, "yield_mpa": 150.0, "density_kg_m3": 7200.0, "cte_per_c": 1.05e-5},
    "C360_Brass": {"name": "C360 易切黄铜", "E_mpa": 97000.0, "nu": 0.34, "yield_mpa": 310.0, "density_kg_m3": 8500.0, "cte_per_c": 2.05e-5},
    "Ti6Al4V": {"name": "Ti-6Al-4V (TC4) 钛合金", "E_mpa": 114000.0, "nu": 0.34, "yield_mpa": 880.0, "density_kg_m3": 4430.0, "cte_per_c": 8.60e-6},
    "POM": {"name": "POM 聚甲醛 / 赛钢", "E_mpa": 2900.0, "nu": 0.35, "yield_mpa": 65.0, "density_kg_m3": 1410.0, "cte_per_c": 1.10e-4},
}

_MAT_ALIASES = {
    "q235": "Q235B", "q235b": "Q235B", "碳钢": "Q235B",
    "45": "45_QT", "45钢": "45_QT", "45_qt": "45_QT",
    "40cr": "40Cr_QT", "40cr_qt": "40Cr_QT", "4140": "40Cr_QT",
    "304": "304", "sus304": "304", "304不锈钢": "304",
    "6061": "6061_T6", "6061_t6": "6061_T6", "6061-t6": "6061_T6",
    "7075": "7075_T6", "7075_t6": "7075_T6", "7075-t6": "7075_T6",
    "ht250": "HT250", "灰铸铁": "HT250",
    "c360": "C360_Brass", "c360_brass": "C360_Brass", "黄铜": "C360_Brass",
    "tc4": "Ti6Al4V", "ti6al4v": "Ti6Al4V", "ti-6al-4v": "Ti6Al4V",
    "pom": "POM", "赛钢": "POM", "聚甲醛": "POM",
}


def _resolve_part_material(spec: dict[str, Any]) -> dict[str, Any]:
    raw_m = str(spec.get("material") or "45_QT").strip()
    key = _MAT_ALIASES.get(raw_m.lower().replace("-", "_").replace(" ", ""), raw_m)
    base = dict(_ASM_MATERIALS.get(key) or _ASM_MATERIALS["45_QT"])
    mat_id = key if key in _ASM_MATERIALS else raw_m
    if spec.get("e_mpa") is not None:
        base["E_mpa"] = float(spec["e_mpa"])
    if spec.get("nu") is not None:
        base["nu"] = float(spec["nu"])
    if spec.get("yield_mpa") is not None:
        base["yield_mpa"] = float(spec["yield_mpa"])
    if spec.get("density_kg_m3") is not None:
        base["density_kg_m3"] = float(spec["density_kg_m3"])
    if spec.get("cte_per_c") is not None:
        base["cte_per_c"] = float(spec["cte_per_c"])
    base["material_id"] = mat_id
    return base


def _mesh_conformal_assembly_c3d10(
    part_specs: list[dict[str, Any]],
    *,
    h_max_mm: float | None = None,
    max_dofs: int = 45000,
) -> dict[str, Any]:
    """Import, position, fragment (conformal bonded interfaces), and mesh multi-body assembly into C3D10."""
    import gmsh  # type: ignore

    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setNumber("Mesh.ElementOrder", 2)
        gmsh.option.setNumber("Mesh.HighOrderOptimize", 0)
        gmsh.model.add("aimr_asm_fea")
        occ = gmsh.model.occ

        all_input_vols: list[tuple[int, int]] = []
        vol_idx_to_part: list[int] = []

        for p_idx, spec in enumerate(part_specs):
            sp = Path(spec["step_path"]).resolve()
            if not sp.is_file():
                raise FileNotFoundError(f"装配体组件 STEP 不存在：{sp}")
            imp = occ.importShapes(str(sp))
            p_vols = [(d, t) for d, t in imp if d == 3]
            if not p_vols:
                raise ValueError(f"组件 {spec['id']} 未包含 3D 实体：{sp.name}")

            # Apply exact rigid XYZ Euler rotation + translation (matching occ_assembly.py)
            rot = [float(x) for x in (spec.get("rot_deg") or [0.0, 0.0, 0.0])]
            pos = [float(x) for x in (spec.get("pos_mm") or [0.0, 0.0, 0.0])]
            if abs(rot[0]) > 1e-9:
                occ.rotate(p_vols, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, math.radians(rot[0]))
            if abs(rot[1]) > 1e-9:
                occ.rotate(p_vols, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, math.radians(rot[1]))
            if abs(rot[2]) > 1e-9:
                occ.rotate(p_vols, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, math.radians(rot[2]))
            if any(abs(v) > 1e-9 for v in pos):
                occ.translate(p_vols, pos[0], pos[1], pos[2])

            for vt in p_vols:
                all_input_vols.append(vt)
                vol_idx_to_part.append(p_idx)

        # Conformal fragmentation: merges touching faces into exact shared interface triangles!
        out_dt, out_map = occ.fragment(all_input_vols, [], removeObject=True, removeTool=True)
        occ.synchronize()

        # Map each surviving fragmented 3D volume tag -> parent part index (0..P-1)
        frag_vol_to_part: dict[int, int] = {}
        overlap_vol_tags: set[int] = set()
        for inp_i, children in enumerate(out_map):
            p_idx = vol_idx_to_part[inp_i]
            for cdim, ctag in children:
                if cdim != 3:
                    continue
                if ctag not in frag_vol_to_part:
                    frag_vol_to_part[ctag] = p_idx
                elif frag_vol_to_part[ctag] != p_idx:
                    overlap_vol_tags.add(ctag)

        bb = gmsh.model.getBoundingBox(-1, -1)
        dims = [max(0.0, bb[3] - bb[0]), max(0.0, bb[4] - bb[1]), max(0.0, bb[5] - bb[2])]
        diag = math.sqrt(sum(d * d for d in dims))

        # Iterative adaptive mesh size keeping DOFs cleanly inside max_dofs
        cur_h = float(h_max_mm) if (h_max_mm is not None and float(h_max_mm) > 0) else max(1.5, diag / 12.0)
        nodes = None
        tets = None
        elem_part_ids = None
        for _attempt in range(5):
            gmsh.model.mesh.clear()
            gmsh.option.setNumber("Mesh.CharacteristicLengthMin", cur_h * 0.45)
            gmsh.option.setNumber("Mesh.CharacteristicLengthMax", cur_h)
            gmsh.option.setNumber("Mesh.CharacteristicLengthFromCurvature", 1)
            gmsh.option.setNumber("Mesh.MinimumCirclePoints", 12)
            gmsh.model.mesh.generate(3)

            ntags, ncoords, _ = gmsh.model.mesh.getNodes()
            n_dofs = 3 * len(ntags)
            if n_dofs == 0:
                cur_h *= 0.7
                continue
            if n_dofs > max_dofs and _attempt < 4:
                scale = (n_dofs / float(max_dofs)) ** (1.0 / 3.0) * 1.12
                cur_h *= max(1.15, scale)
                continue

            nodes_raw = np.asarray(ncoords, dtype=np.float64).reshape(-1, 3)
            tag_to_idx = {int(t): idx for idx, t in enumerate(ntags)}

            tet_chunks: list[np.ndarray] = []
            pid_chunks: list[np.ndarray] = []
            for vtag, p_idx in sorted(frag_vol_to_part.items()):
                etypes, _, enodes = gmsh.model.mesh.getElements(3, vtag)
                for et, nds in zip(etypes, enodes):
                    if int(et) != 11:  # 10-node quadratic tetrahedron C3D10
                        continue
                    arr = np.asarray([tag_to_idx[int(t)] for t in nds], dtype=np.int64).reshape(-1, 10)
                    tet_chunks.append(arr)
                    pid_chunks.append(np.full(len(arr), p_idx, dtype=np.int32))
            if not tet_chunks:
                cur_h *= 0.75
                continue
            tets = np.vstack(tet_chunks)
            elem_part_ids = np.concatenate(pid_chunks)
            # Compact unused nodes
            used_nodes = np.unique(tets.ravel())
            remap = np.full(len(nodes_raw), -1, dtype=np.int64)
            remap[used_nodes] = np.arange(len(used_nodes), dtype=np.int64)
            nodes = nodes_raw[used_nodes]
            tets = remap[tets]
            break

        if nodes is None or tets is None or elem_part_ids is None:
            raise RuntimeError("多体装配体 C3D10 四面体网格划分失败")

        return {
            "nodes": nodes,
            "tets": tets,
            "elem_part_ids": elem_part_ids,
            "bounds_mm": list(bb),
            "dims_mm": dims,
            "h_used_mm": round(cur_h, 3),
            "overlap_region_count": len(overlap_vol_tags),
        }
    finally:
        try:
            if gmsh.isInitialized():
                gmsh.clear()
                gmsh.finalize()
        except Exception:
            pass
        gc.collect()


def _check_bonded_connectivity(
    n_parts: int,
    part_ids_str: list[str],
    tets: np.ndarray,
    elem_part_ids: np.ndarray,
) -> dict[str, Any]:
    """Verify every assembly component shares conformal interface nodes with the connected assembly graph."""
    part_node_sets = [set(tets[elem_part_ids == p].ravel().tolist()) for p in range(n_parts)]
    adj: dict[int, set[int]] = {p: set() for p in range(n_parts)}
    bonded_pairs: list[dict[str, Any]] = []
    total_shared_nodes = 0
    for i in range(n_parts):
        for j in range(i + 1, n_parts):
            shared = part_node_sets[i] & part_node_sets[j]
            if shared:
                adj[i].add(j)
                adj[j].add(i)
                total_shared_nodes += len(shared)
                bonded_pairs.append({
                    "part_a": part_ids_str[i],
                    "part_b": part_ids_str[j],
                    "shared_interface_nodes": len(shared),
                })

    visited: set[int] = set()
    q: deque[int] = deque([0])
    while q:
        cur = q.popleft()
        if cur in visited:
            continue
        visited.add(cur)
        for nxt in adj[cur]:
            if nxt not in visited:
                q.append(nxt)

    disconnected = [part_ids_str[p] for p in range(n_parts) if p not in visited]
    return {
        "connected": len(disconnected) == 0,
        "disconnected_parts": disconnected,
        "bonded_pairs": bonded_pairs,
        "total_shared_interface_nodes": total_shared_nodes,
    }


def _assemble_multimaterial_consistent_mass(
    nodes: np.ndarray,
    tets: np.ndarray,
    elem_part_ids: np.ndarray,
    densities_kg_m3: list[float],
    chunk_size: int = 1200,
):
    """Assemble exact 14-point Keast consistent mass matrix M (in metric tonnes = N*s^2/mm) per-part density."""
    from scipy import sparse  # type: ignore

    n_nodes = nodes.shape[0]
    n_dofs = 3 * n_nodes
    n_parts = len(densities_kg_m3)
    loc_i, loc_j = np.meshgrid(np.arange(10), np.arange(10), indexing="ij")
    loc_i = loc_i.ravel()
    loc_j = loc_j.ravel()

    rows_all: list[np.ndarray] = []
    cols_all: list[np.ndarray] = []
    vals_all: list[np.ndarray] = []
    total_mass_kg = 0.0

    for p_idx in range(n_parts):
        p_tets = tets[elem_part_ids == p_idx]
        if len(p_tets) == 0:
            continue
        rho_tonne_mm3 = float(densities_kg_m3[p_idx]) * 1e-12  # kg/m^3 -> tonne/mm^3
        for start in range(0, len(p_tets), chunk_size):
            sub = p_tets[start : start + chunk_size]
            C = sub.shape[0]
            X = nodes[sub]
            Me_scalar = np.zeros((C, 10, 10), dtype=np.float64)
            for gp in range(len(wfea._TET_GAUSS14_W)):
                dN_xi = wfea._TET10_DN_G14[gp]
                N_gp = wfea._TET10_N_G14[gp]
                J = np.einsum("ak,ckb->cab", dN_xi, X)
                detJ = np.abs(np.linalg.det(J))
                w_det = wfea._TET_GAUSS14_W[gp] * detJ
                total_mass_kg += float(np.sum(w_det)) * float(densities_kg_m3[p_idx]) * 1e-9
                Me_scalar += np.einsum("i,j,c->cij", N_gp, N_gp, w_det * rho_tonne_mm3)

            r_node = sub[:, loc_i].ravel()
            c_node = sub[:, loc_j].ravel()
            v_flat = Me_scalar.ravel()
            for comp in range(3):
                rows_all.append(3 * r_node + comp)
                cols_all.append(3 * c_node + comp)
                vals_all.append(v_flat)

    M = sparse.coo_matrix(
        (np.concatenate(vals_all), (np.concatenate(rows_all), np.concatenate(cols_all))),
        shape=(n_dofs, n_dofs),
    ).tocsc()
    return M, total_mass_kg


def run_assembly_fea_c3d10(
    parts: list[dict[str, Any]],
    *,
    fixed_face: str | None = None,
    fixed_faces: list[str] | None = None,
    fixed_bores: list[dict[str, Any]] | None = None,
    load_face: str = "x_max",
    load_vector_n: list[float] | None = None,
    torque_nm: float = 0.0,
    torque_axis: str | None = None,
    torque_origin: list[float] | None = None,
    pressure_mpa: float = 0.0,
    pressure_face: str | None = None,
    pressure_region: str = "face",
    delta_temp_c: float = 0.0,
    n_modes: int = 0,
    h_max_mm: float | None = None,
    max_dofs: int = 45000,
    render_stress_png: bool = False,
    render_interactive_html: bool = False,
    deform_scale: float | None = None,
    out_dir: str | Path | None = None,
    assembly_name: str = "AIMR_MultiMaterial_Assembly",
) -> dict[str, Any]:
    """Solve multi-material conformal bonded assembly C3D10 thermo-elasticity (+ optional modal & PNG)."""
    from scipy import sparse  # type: ignore
    from scipy.sparse.linalg import splu  # type: ignore

    if not parts or len(parts) < 2:
        raise ValueError("多材料装配体有限元至少需要 2 个组件（单件请使用 run_fea_c3d10）")
    if len(parts) > 12:
        raise ValueError("多材料共形装配体有限元单次最多支持 12 个绑定组件")

    t0 = time.perf_counter()
    norm_parts: list[dict[str, Any]] = []
    part_mats: list[dict[str, Any]] = []
    for idx, p in enumerate(parts):
        pid = str(p.get("id") or p.get("name") or f"Part_{idx+1}")
        norm_parts.append({**p, "id": pid})
        part_mats.append(_resolve_part_material(p))
    part_ids = [p["id"] for p in norm_parts]
    n_parts = len(norm_parts)

    # 1. Conformal multi-body meshing via occ.fragment
    mesh = _mesh_conformal_assembly_c3d10(norm_parts, h_max_mm=h_max_mm, max_dofs=int(max_dofs))
    tets = wfea._orient_tet10_positive(mesh["nodes"], mesh["tets"])
    nodes = mesh["nodes"].copy()
    elem_part_ids = mesh["elem_part_ids"]

    # 2. Verify bonded interface connectivity across all parts
    conn = _check_bonded_connectivity(n_parts, part_ids, tets, elem_part_ids)
    if not conn["connected"]:
        raise ValueError(
            f"装配体未完全贴合连接：组件 {conn['disconnected_parts']} 与主结构无共享绑定界面节点（存在间隙）；"
            "请确保所有参与绑定有限元的零件在接触面处严格贴合（0 mm 间隙或轻微压入）。"
        )

    # 3. Conformal zero-negative-Jacobian high-order mid-edge untangling
    nodes, untangle_info = wfea._untangle_curved_tet10_nodes(nodes, tets)
    n_nodes = int(nodes.shape[0])
    n_elems = int(tets.shape[0])
    n_dofs = 3 * n_nodes

    # 4. Boundary conditions & external mechanical loads
    eff_fixed_faces: list[str] = list(fixed_faces or [])
    if fixed_face:
        if fixed_face not in eff_fixed_faces:
            eff_fixed_faces.append(fixed_face)
    if not eff_fixed_faces and not fixed_bores:
        eff_fixed_faces = ["x_min"]

    has_mech_force = load_vector_n is not None and any(abs(float(x)) > 1e-9 for x in load_vector_n)
    has_torque = abs(float(torque_nm)) > 1e-9
    has_press = abs(float(pressure_mpa)) > 1e-9
    has_thermal = abs(float(delta_temp_c)) > 1e-9
    if not (has_mech_force or has_torque or has_press or has_thermal):
        load_vector_n = [0.0, 0.0, -500.0]
        has_mech_force = True

    fixed_node_set: set[int] = set()
    mins, maxs = np.min(nodes, axis=0), np.max(nodes, axis=0)
    spans = np.maximum(maxs - mins, 1e-6)
    face_map = {
        "x_min": (0, mins[0], 0.012 * spans[0]),
        "x_max": (0, maxs[0], 0.012 * spans[0]),
        "y_min": (1, mins[1], 0.012 * spans[1]),
        "y_max": (1, maxs[1], 0.012 * spans[1]),
        "z_min": (2, mins[2], 0.012 * spans[2]),
        "z_max": (2, maxs[2], 0.012 * spans[2]),
    }
    for ff in eff_fixed_faces:
        if ff not in face_map:
            raise ValueError(f"不支持的固定面 {ff!r}")
        ax_i, val, tol = face_map[ff]
        idx_f = np.where(np.abs(nodes[:, ax_i] - val) <= max(tol, 0.15))[0]
        fixed_node_set.update(int(x) for x in idx_f)

    for fb in (fixed_bores or []):
        bnodes = wfea.select_bore_wall_nodes(
            nodes,
            tets,
            axis=str(fb["axis"]),
            center=tuple(float(v) for v in fb["center"]),
            radius_mm=float(fb["radius_mm"]),
            tol_mm=float(fb.get("tol_mm", 0.8)),
            axial_range_mm=tuple(fb["axial_range_mm"]) if fb.get("axial_range_mm") else None,
        )
        fixed_node_set.update(int(x) for x in bnodes)

    fixed_nodes = np.array(sorted(fixed_node_set), dtype=np.int64)
    if len(fixed_nodes) < 3:
        raise ValueError(f"固定约束节点不足（仅 {len(fixed_nodes)} 个），请检查 fixed_face/fixed_bores 设置")

    bdy_t6_all = wfea._extract_boundary_t6_faces(nodes, tets)
    surf_tris_all = bdy_t6_all[:, :3] if len(bdy_t6_all) else None

    force_vec = np.zeros(n_dofs, dtype=np.float64)
    load_node_count = 0
    if has_mech_force or has_torque:
        ax_l, val_l, tol_l = face_map[load_face]
        lnodes = np.where(np.abs(nodes[:, ax_l] - val_l) <= max(tol_l, 0.15))[0]
        if len(lnodes) == 0:
            raise ValueError(f"施加载荷面 {load_face} 未匹配到节点")
        load_node_count = int(len(lnodes))
        if has_mech_force:
            force_vec += wfea._apply_distributed_force(
                nodes, lnodes, (float(load_vector_n[0]), float(load_vector_n[1]), float(load_vector_n[2])),
                surface_tris=surf_tris_all,
            )
        if has_torque:
            t_ax_key = str(torque_axis or load_face[0]).lower()
            ax_dir_map = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}
            ax_dir = ax_dir_map.get(t_ax_key, (1.0, 0.0, 0.0))
            ax_orig = tuple(float(v) for v in torque_origin) if torque_origin else tuple(float(v) for v in np.mean(nodes[lnodes], axis=0))
            force_vec += wfea._apply_distributed_torque(
                nodes, lnodes, float(torque_nm), ax_orig, ax_dir,
                surface_tris=surf_tris_all,
            )

    if has_press:
        pf = pressure_face or load_face
        p_vec, _ = wfea.apply_surface_pressure(
            nodes, tets, float(pressure_mpa),
            pressure_region=str(pressure_region or "face"),
            pressure_face=pf,
        )
        force_vec += p_vec

    # 5. Multi-material vectorized C3D10 stiffness & differential thermal load assembly
    D_mats = [wfea._elasticity_matrix_3d(pm["E_mpa"], pm["nu"]) for pm in part_mats]
    loc_i, loc_j = np.meshgrid(np.arange(30), np.arange(30), indexing="ij")
    loc_i, loc_j = loc_i.ravel(), loc_j.ravel()

    rows_chunks: list[np.ndarray] = []
    cols_chunks: list[np.ndarray] = []
    vals_chunks: list[np.ndarray] = []
    f_thermal = np.zeros(n_dofs, dtype=np.float64)
    neg_jac_count = 0
    total_vol = 0.0
    part_vols = [0.0] * n_parts

    chunk_size = 1600
    for p_idx in range(n_parts):
        p_tets = tets[elem_part_ids == p_idx]
        if len(p_tets) == 0:
            continue
        D = D_mats[p_idx]
        cte_p = float(part_mats[p_idx]["cte_per_c"])
        p_has_th = has_thermal and abs(cte_p) > 1e-15
        eps_th_p = cte_p * float(delta_temp_c) if p_has_th else 0.0
        sig0_p = D @ np.array([eps_th_p, eps_th_p, eps_th_p, 0.0, 0.0, 0.0], dtype=np.float64) if p_has_th else None

        for start in range(0, len(p_tets), chunk_size):
            sub = p_tets[start : start + chunk_size]
            C = sub.shape[0]
            X = nodes[sub]
            Ke = np.zeros((C, 30, 30), dtype=np.float64)
            fe_th = np.zeros((C, 30), dtype=np.float64) if p_has_th else None

            for gp in range(4):
                dN_xi = wfea._TET10_DN_GAUSS[gp]
                J = np.einsum("ak,ckb->cab", dN_xi, X)
                detJ = np.linalg.det(J)
                if np.any(detJ <= 1e-12):
                    neg_jac_count += int(np.sum(detJ <= 1e-12))
                    detJ = np.where(detJ <= 1e-12, np.abs(detJ) + 1e-12, detJ)
                invJ = np.linalg.inv(J)
                dN_dx = np.einsum("cab,bk->cak", invJ, dN_xi)

                B = np.zeros((C, 6, 30), dtype=np.float64)
                B[:, 0, 0::3] = dN_dx[:, 0, :]
                B[:, 1, 1::3] = dN_dx[:, 1, :]
                B[:, 2, 2::3] = dN_dx[:, 2, :]
                B[:, 3, 0::3] = dN_dx[:, 1, :]
                B[:, 3, 1::3] = dN_dx[:, 0, :]
                B[:, 4, 1::3] = dN_dx[:, 2, :]
                B[:, 4, 2::3] = dN_dx[:, 1, :]
                B[:, 5, 0::3] = dN_dx[:, 2, :]
                B[:, 5, 2::3] = dN_dx[:, 0, :]

                DB = np.einsum("ij,cjk->cik", D, B)
                w_det = wfea._TET_GAUSS_W * detJ
                v_sum = float(np.sum(w_det))
                total_vol += v_sum
                part_vols[p_idx] += v_sum
                Ke += np.einsum("cji,cjk,c->cik", B, DB, w_det)
                if fe_th is not None and sig0_p is not None:
                    fe_th += np.einsum("cji,j,c->ci", B, sig0_p, w_det)

            edofs = np.empty((C, 30), dtype=np.int64)
            edofs[:, 0::3] = 3 * sub
            edofs[:, 1::3] = 3 * sub + 1
            edofs[:, 2::3] = 3 * sub + 2
            rows_chunks.append(edofs[:, loc_i].ravel())
            cols_chunks.append(edofs[:, loc_j].ravel())
            vals_chunks.append(Ke.ravel())
            if fe_th is not None:
                np.add.at(f_thermal, edofs, fe_th)

    K = sparse.coo_matrix(
        (np.concatenate(vals_chunks), (np.concatenate(rows_chunks), np.concatenate(cols_chunks))),
        shape=(n_dofs, n_dofs),
    ).tocsc()

    fixed_dofs = np.concatenate([3 * fixed_nodes, 3 * fixed_nodes + 1, 3 * fixed_nodes + 2])
    free_mask = np.ones(n_dofs, dtype=bool)
    free_mask[fixed_dofs] = False
    free_dofs = np.where(free_mask)[0]

    rhs_total = force_vec + f_thermal
    K_ff = K[free_dofs, :][:, free_dofs].tocsc()
    lu = splu(K_ff)
    u = np.zeros(n_dofs, dtype=np.float64)
    u[free_dofs] = lu.solve(rhs_total[free_dofs])

    r_free = float(np.linalg.norm(K_ff @ u[free_dofs] - rhs_total[free_dofs]))
    f_norm = max(float(np.linalg.norm(rhs_total[free_dofs])), 1e-12)
    rel_res = r_free / f_norm

    u_xyz = u.reshape(-1, 3)
    disp_mag = np.linalg.norm(u_xyz, axis=1)
    max_disp_mm = float(np.max(disp_mag))

    # 6. Per-element & per-component thermal-corrected Von Mises stress recovery
    elem_vm = np.zeros(n_elems, dtype=np.float64)
    elem_vol = np.zeros(n_elems, dtype=np.float64)
    node_vm_sum = np.zeros(n_nodes, dtype=np.float64)
    node_vm_w = np.zeros(n_nodes, dtype=np.float64)

    for p_idx in range(n_parts):
        e_indices = np.where(elem_part_ids == p_idx)[0]
        if len(e_indices) == 0:
            continue
        D = D_mats[p_idx]
        cte_p = float(part_mats[p_idx]["cte_per_c"])
        eps_th_p = (cte_p * float(delta_temp_c)) if (has_thermal and abs(cte_p) > 1e-15) else 0.0
        eps0_p = np.array([eps_th_p, eps_th_p, eps_th_p, 0.0, 0.0, 0.0], dtype=np.float64)

        sub = tets[e_indices]
        C = sub.shape[0]
        X = nodes[sub]
        edofs = np.empty((C, 30), dtype=np.int64)
        edofs[:, 0::3] = 3 * sub
        edofs[:, 1::3] = 3 * sub + 1
        edofs[:, 2::3] = 3 * sub + 2
        ue = u[edofs]  # (C, 30)

        vm_acc = np.zeros(C, dtype=np.float64)
        v_acc = np.zeros(C, dtype=np.float64)
        for gp in range(4):
            dN_xi = wfea._TET10_DN_GAUSS[gp]
            J = np.einsum("ak,ckb->cab", dN_xi, X)
            detJ = np.abs(np.linalg.det(J))
            invJ = np.linalg.inv(J)
            dN_dx = np.einsum("cab,bk->cak", invJ, dN_xi)
            B = np.zeros((C, 6, 30), dtype=np.float64)
            B[:, 0, 0::3] = dN_dx[:, 0, :]
            B[:, 1, 1::3] = dN_dx[:, 1, :]
            B[:, 2, 2::3] = dN_dx[:, 2, :]
            B[:, 3, 0::3] = dN_dx[:, 1, :]
            B[:, 3, 1::3] = dN_dx[:, 0, :]
            B[:, 4, 1::3] = dN_dx[:, 2, :]
            B[:, 4, 2::3] = dN_dx[:, 1, :]
            B[:, 5, 0::3] = dN_dx[:, 2, :]
            B[:, 5, 2::3] = dN_dx[:, 0, :]
            eps = np.einsum("cij,cj->ci", B, ue) - eps0_p[None, :]
            sig = np.einsum("ij,cj->ci", D, eps)
            sxx, syy, szz, sxy, syz, sxz = sig[:, 0], sig[:, 1], sig[:, 2], sig[:, 3], sig[:, 4], sig[:, 5]
            vm = np.sqrt(
                np.maximum(
                    0.0,
                    0.5 * ((sxx - syy) ** 2 + (syy - szz) ** 2 + (szz - sxx) ** 2)
                    + 3.0 * (sxy ** 2 + syz ** 2 + sxz ** 2),
                )
            )
            w_det = wfea._TET_GAUSS_W * detJ
            vm_acc += vm * w_det
            v_acc += w_det

        e_vm = vm_acc / np.maximum(v_acc, 1e-12)
        elem_vm[e_indices] = e_vm
        elem_vol[e_indices] = v_acc
        for k_v in range(10):
            np.add.at(node_vm_sum, sub[:, k_v], e_vm * v_acc)
            np.add.at(node_vm_w, sub[:, k_v], v_acc)

    node_vm = node_vm_sum / np.maximum(node_vm_w, 1e-12)

    # Per-part safety factor & engineering stress breakdown
    per_part_results: list[dict[str, Any]] = []
    min_sf = math.inf
    governing_part_id = part_ids[0]
    governing_yield = float(part_mats[0]["yield_mpa"])
    governing_vm = 0.0

    for p_idx in range(n_parts):
        e_idx = np.where(elem_part_ids == p_idx)[0]
        pm = part_mats[p_idx]
        p_vm = elem_vm[e_idx]
        p_vol = elem_vol[e_idx]
        p_nodes = np.unique(tets[e_idx].ravel())
        p_max_disp = float(np.max(disp_mag[p_nodes])) if len(p_nodes) else 0.0

        # Volume-weighted 99.5th percentile engineering stress
        ord_p = np.argsort(p_vm)
        cum_v = np.cumsum(p_vol[ord_p]) / max(float(np.sum(p_vol)), 1e-12)
        eng_vm = float(p_vm[ord_p[min(int(np.searchsorted(cum_v, 0.995)), len(ord_p) - 1)]])
        mean_vm = float(np.sum(p_vm * p_vol) / max(float(np.sum(p_vol)), 1e-12))
        raw_peak = float(np.max(p_vm))
        yld = float(pm["yield_mpa"])
        sf = yld / max(eng_vm, 1e-6)
        mass_kg = part_vols[p_idx] * 1e-9 * float(pm["density_kg_m3"])

        if sf < min_sf:
            min_sf = sf
            governing_part_id = part_ids[p_idx]
            governing_yield = yld
            governing_vm = eng_vm

        per_part_results.append({
            "part_id": part_ids[p_idx],
            "material_id": pm["material_id"],
            "material_name": pm["name"],
            "E_mpa": pm["E_mpa"],
            "cte_per_c": pm["cte_per_c"],
            "yield_mpa": yld,
            "element_count": int(len(e_idx)),
            "volume_mm3": round(part_vols[p_idx], 2),
            "mass_kg": round(mass_kg, 4),
            "mean_vm_mpa": round(mean_vm, 2),
            "engineering_vm_mpa": round(eng_vm, 2),
            "raw_peak_vm_mpa": round(raw_peak, 2),
            "max_displacement_mm": round(p_max_disp, 5),
            "safety_factor": round(sf, 3),
            "strength_pass": bool(sf >= 1.0),
        })

    # 7. Optional multi-material consistent-mass modal eigenvalues
    modal_res = None
    first_freq_hz: float | None = None
    if int(n_modes) > 0:
        M_global, tot_mass_kg = _assemble_multimaterial_consistent_mass(
            nodes, tets, elem_part_ids, [float(pm["density_kg_m3"]) for pm in part_mats]
        )
        M_ff = M_global[free_dofs, :][:, free_dofs].tocsc()
        modal_res = wfea._solve_modal_from_lu(K_ff, lu, M_ff, free_dofs, min(5, int(n_modes)))
        modal_res["total_mass_kg"] = round(tot_mass_kg, 4)
        first_freq_hz = modal_res.get("first_natural_freq_hz")

    # 8. Optional 2x2 Assembly Von Mises Stress PNG & Interactive 3D WebGL FEA HTML
    stress_png_path: str | None = None
    interactive_html_path: str | None = None
    if render_stress_png or render_interactive_html:
        bdy_t6 = wfea._extract_boundary_t6_faces(nodes, tets)
        surf_tris = bdy_t6[:, :3]
        target_dir = Path(out_dir).resolve() if out_dir else (Path(norm_parts[0]["step_path"]).resolve().parent / "assembly_fea")
        target_dir.mkdir(parents=True, exist_ok=True)
        load_tags = []
        if has_mech_force:
            load_tags.append(f"F={np.linalg.norm(load_vector_n):.0f}N")
        if has_torque:
            load_tags.append(f"T={float(torque_nm):g}N·m")
        if has_press:
            load_tags.append(f"P={float(pressure_mpa):g}MPa")
        if has_thermal:
            load_tags.append(f"ΔT={float(delta_temp_c):+g}°C")
        title_str = f"{assembly_name} ({n_parts} Parts Multi-Material C3D10 · {' + '.join(load_tags)} · Gov: {governing_part_id})"
        if render_stress_png:
            out_png = target_dir / f"{assembly_name}_assembly_fea_stress_3d.png"
            wfea.render_fea_stress_views(
                nodes,
                surf_tris,
                node_vm,
                out_png,
                title=title_str,
                yield_mpa=governing_yield,
                eng_vm_mpa=governing_vm,
                max_disp_mm=max_disp_mm,
                safety_factor=min_sf,
                mesh_converged=None,
                first_freq_hz=first_freq_hz,
                u_xyz=u_xyz,
                deform_scale=deform_scale,
            )
            stress_png_path = str(out_png)
        if render_interactive_html:
            try:
                from core import occ_html_viewer
            except ImportError:
                from src.core import occ_html_viewer
            out_html = target_dir / f"{assembly_name}_assembly_fea_3d.html"
            occ_html_viewer.export_fea_interactive_html(
                nodes,
                surf_tris,
                node_vm,
                out_html,
                u_xyz=u_xyz,
                title=title_str,
                yield_mpa=governing_yield,
                eng_vm_mpa=governing_vm,
                max_disp_mm=max_disp_mm,
                safety_factor=min_sf,
                first_freq_hz=first_freq_hz,
                deform_scale=deform_scale,
            )
            interactive_html_path = str(out_html)

    solve_s = round(time.perf_counter() - t0, 3)
    return {
        "ok": True,
        "engine": "aimr_assembly_fea_c3d10_multimaterial_v1",
        "sw_solver_calls": 0,
        "solved_at": datetime.now(timezone.utc).isoformat(),
        "assembly_name": assembly_name,
        "part_count": n_parts,
        "interface_connectivity": conn,
        "mesh": {
            "nodes": n_nodes,
            "elements": n_elems,
            "dofs": n_dofs,
            "h_used_mm": mesh["h_used_mm"],
            "total_volume_mm3": round(total_vol, 2),
            "negative_jacobians": neg_jac_count,
            "high_order_untangle": untangle_info,
            "overlap_region_count": mesh["overlap_region_count"],
        },
        "boundary_conditions": {
            "fixed_faces": eff_fixed_faces,
            "fixed_bores": fixed_bores or [],
            "fixed_node_count": int(len(fixed_nodes)),
            "load_face": load_face if (has_mech_force or has_torque) else None,
            "load_node_count": load_node_count,
            "load_vector_n": load_vector_n if has_mech_force else None,
            "torque_nm": float(torque_nm) if has_torque else 0.0,
            "pressure_mpa": float(pressure_mpa) if has_press else 0.0,
            "delta_temp_c": float(delta_temp_c),
        },
        "global_summary": {
            "governing_part_id": governing_part_id,
            "min_safety_factor": round(min_sf, 3),
            "strength_pass": bool(min_sf >= 1.0),
            "max_displacement_mm": round(max_disp_mm, 5),
            "free_dof_residual": rel_res,
            "total_mass_kg": round(sum(r["mass_kg"] for r in per_part_results), 4),
            "solve_s": solve_s,
        },
        "per_part_results": per_part_results,
        "modal_analysis": modal_res,
        "stress_png_path": stress_png_path,
        "interactive_html_path": interactive_html_path,
    }
