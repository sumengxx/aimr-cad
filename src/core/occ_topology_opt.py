# -*- coding: utf-8 -*-
"""Pure Open-Source 3D SIMP Topology Optimization & OpenCASCADE B-rep Reconstruction Engine (Breakthrough 5).

Zero SolidWorks COM required (`sw_solver_calls = 0`), zero cloud AI quota, zero new third-party dependencies:
  - Uses already-bundled `numpy` + `scipy.sparse` (`spsolve`) + `gmsh` (OpenCASCADE).
  - Exact 3D 8-node hexahedral (`HEX8` / `C3D8`) linear elasticity element stiffness via 2x2x2 Gauss quadrature.
  - Genuine 3D SIMP penalization (`E(rho) = E_min + rho^p * (E_0 - E_min)`, `p = 3.0`), cone sensitivity filtering
    (eliminating checkerboarding & mesh dependency), Optimality Criteria (OC) bisection enforcing exact target
    volume fraction, multi-load-case superposition, optional plane symmetry, and passive keep-out solid zones
    preserving bolt-hole / mounting / load interfaces.
  - Supports both 3 zero-quota industrial presets (`cantilever_beam`, `mbb_bridge`, `l_bracket`) AND arbitrary
    external `.STEP` B-rep voxelization (`gmsh.model.isInside`).
  - Honest engineering verification:
      1. Exact static equilibrium residual (`||K u - f|| / ||f||`).
      2. Load-to-support 6-neighbor BFS structural connectivity check (`STRUCTURAL_DISCONNECTED` if broken).
      3. Zero-grey-material binary 0/1 FEA re-verification on the exact exported structural solid (`compliance_binary`,
         `binary_max_disp_mm`, `stiffness_efficiency_gain` vs uniform mass reduction).
      4. Fast 3D maximal merged-box OpenCASCADE `occ.fuse` export to watertight ISO 10303-21 `.STEP` + crisp
         silhouette-edged WebGL `topo.mesh.json` for direct inspection in the 3D viewport.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import time
from typing import Any
from uuid import uuid4

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import spsolve

try:
    from core import app_paths, occ_builder
except ImportError:
    from src.core import app_paths, occ_builder


PROJECT_ROOT = Path(__file__).resolve().parents[2]
_SAFE_RE = re.compile(r"[^A-Za-z0-9_\u4e00-\u9fff.-]+")
_TOPO_ID_RE = re.compile(r"^TOPO_[A-Za-z0-9_-]{4,64}$")

MAX_ACTIVE_ELEMENTS = 4000
MAX_ITERATIONS = 80
EQUILIBRIUM_TOL = 1e-5

# 8-node hexahedron local coordinates in [-1, +1]^3
_HEX8_NODES = np.array(
    [
        [-1.0, -1.0, -1.0],
        [+1.0, -1.0, -1.0],
        [+1.0, +1.0, -1.0],
        [-1.0, +1.0, -1.0],
        [-1.0, -1.0, +1.0],
        [+1.0, -1.0, +1.0],
        [+1.0, +1.0, +1.0],
        [-1.0, +1.0, +1.0],
    ],
    dtype=np.float64,
)

# Material quick lookup (MPa, Poisson, kg/m^3)
_MATERIAL_PROPS: dict[str, tuple[float, float, float]] = {
    "6061-t6": (69000.0, 0.33, 2700.0),
    "6061": (69000.0, 0.33, 2700.0),
    "7075-t6": (71700.0, 0.33, 2810.0),
    "7075": (71700.0, 0.33, 2810.0),
    "45": (206000.0, 0.30, 7850.0),
    "45#": (206000.0, 0.30, 7850.0),
    "q235": (206000.0, 0.30, 7850.0),
    "q355": (206000.0, 0.30, 7850.0),
    "304": (193000.0, 0.29, 7930.0),
    "tc4": (110000.0, 0.34, 4430.0),
    "ti-6al-4v": (110000.0, 0.34, 4430.0),
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_slug(text: str, default: str = "AIMR_TopoOpt") -> str:
    s = _SAFE_RE.sub("_", str(text or "").strip()).strip("._")
    return (s or default)[:64]


def _sha256_file(path: Path) -> str:
    h = sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _resolve_material(material: str | None, E_mpa: float | None, nu: float | None, density_kg_m3: float | None) -> dict[str, Any]:
    key = str(material or "6061-T6").strip()
    base_E, base_nu, base_rho = _MATERIAL_PROPS.get(key.lower(), (206000.0, 0.30, 7850.0))
    return {
        "name": key or "6061-T6",
        "E_mpa": float(E_mpa) if E_mpa is not None and float(E_mpa) > 0 else base_E,
        "nu": float(nu) if nu is not None and 0.0 < float(nu) < 0.495 else base_nu,
        "density_kg_m3": float(density_kg_m3) if density_kg_m3 is not None and float(density_kg_m3) > 0 else base_rho,
    }


# ---------------------------------------------------------------------------
# Exact 3D HEX8 Element Stiffness (2x2x2 Gauss Quadrature)
# ---------------------------------------------------------------------------

def compute_hex8_unit_stiffness(hx: float, hy: float, hz: float, nu: float = 0.30) -> np.ndarray:
    """Compute exact 24x24 unit-modulus (E=1) stiffness matrix for a 3D rectangular HEX8 voxel."""
    if hx <= 0 or hy <= 0 or hz <= 0:
        raise ValueError(f"单元尺寸必须为正：({hx}, {hy}, {hz})")
    if not (0.0 < nu < 0.495):
        raise ValueError(f"泊松比 nu 必须在 (0, 0.495) 范围内：{nu}")

    lam0 = nu / ((1.0 + nu) * (1.0 - 2.0 * nu))
    mu0 = 1.0 / (2.0 * (1.0 + nu))
    D0 = np.zeros((6, 6), dtype=np.float64)
    D0[:3, :3] = lam0
    D0[0, 0] = D0[1, 1] = D0[2, 2] = lam0 + 2.0 * mu0
    D0[3, 3] = D0[4, 4] = D0[5, 5] = mu0

    gp = 1.0 / math.sqrt(3.0)
    detJ = (hx * hy * hz) / 8.0
    inv_jx = 2.0 / hx
    inv_jy = 2.0 / hy
    inv_jz = 2.0 / hz

    Ke = np.zeros((24, 24), dtype=np.float64)
    xi_a = _HEX8_NODES[:, 0]
    eta_a = _HEX8_NODES[:, 1]
    zeta_a = _HEX8_NODES[:, 2]

    for xi in (-gp, gp):
        for eta in (-gp, gp):
            for zeta in (-gp, gp):
                dN_dx = 0.125 * xi_a * (1.0 + eta_a * eta) * (1.0 + zeta_a * zeta) * inv_jx
                dN_dy = 0.125 * (1.0 + xi_a * xi) * eta_a * (1.0 + zeta_a * zeta) * inv_jy
                dN_dz = 0.125 * (1.0 + xi_a * xi) * (1.0 + eta_a * eta) * zeta_a * inv_jz

                B = np.zeros((6, 24), dtype=np.float64)
                B[0, 0::3] = dN_dx
                B[1, 1::3] = dN_dy
                B[2, 2::3] = dN_dz
                B[3, 0::3] = dN_dy
                B[3, 1::3] = dN_dx
                B[4, 1::3] = dN_dz
                B[4, 2::3] = dN_dy
                B[5, 0::3] = dN_dz
                B[5, 2::3] = dN_dx

                Ke += (B.T @ D0 @ B) * detJ

    # Symmetrize floating-point noise
    Ke = 0.5 * (Ke + Ke.T)
    return Ke


# ---------------------------------------------------------------------------
# Built-in Industrial Presets (Zero Cloud Quota, Fast & Visually Dramatic)
# ---------------------------------------------------------------------------

def get_topology_presets_catalog() -> list[dict[str, Any]]:
    return [
        {
            "preset": "cantilever_beam",
            "title": "3D 轻量化悬臂梁（斜腹杆桁架演化）",
            "domain_mm": [120.0, 24.0, 48.0],
            "grid": [20, 4, 8],
            "volume_fraction": 0.45,
            "material": "6061-T6",
            "description": "左端全固支、右端下缘 -1000 N 集中加载，保留支承与载荷区，自动演化斜腹杆轻量化桁架。",
        },
        {
            "preset": "mbb_bridge",
            "title": "3D MBB 对称简支梁（拱形桁架演化）",
            "domain_mm": [120.0, 20.0, 40.0],
            "grid": [24, 4, 8],
            "volume_fraction": 0.42,
            "material": "45#",
            "description": "经典半对称 MBB 简支梁（左端 X 对称、右下角 Z 滚支、左上角 -1200 N），演化出经典拉压拱桥桁架。",
        },
        {
            "preset": "l_bracket",
            "title": "3D 航空 L 型安装支座（非矩形域加强筋演化）",
            "domain_mm": [80.0, 20.0, 80.0],
            "grid": [16, 4, 16],
            "volume_fraction": 0.45,
            "material": "7075-T6",
            "description": "顶臂固支、右耳尖端加载 -800 N，内拐角避空区域自动去除，演化出带弧形承力肋的轻量化支座。",
        },
    ]


def get_topology_preset_spec(preset: str = "cantilever_beam") -> dict[str, Any]:
    key = str(preset or "cantilever_beam").strip().lower()
    if key == "cantilever_beam":
        return {
            "preset": "cantilever_beam",
            "name": "TopoOpt_Cantilever_Beam",
            "description": "3D 轻量化悬臂梁（120×24×48 mm，6061-T6，左端固支、右下缘 -1000 N 加载）",
            "origin_mm": [0.0, 0.0, 0.0],
            "domain_mm": [120.0, 24.0, 48.0],
            "grid": [20, 4, 8],
            "material": "6061-T6",
            "volume_fraction": 0.45,
            "penalty": 3.0,
            "filter_radius_voxels": 1.6,
            "max_iterations": 32,
            "symmetry": "y",
            "supports": [
                {"box": [-0.5, -0.5, -0.5, 0.5, 24.5, 48.5], "dofs": ["x", "y", "z"]},
            ],
            "loads": [
                {"box": [119.5, -0.5, -0.5, 120.5, 24.5, 6.5], "force_n": [0.0, 0.0, -1000.0]},
            ],
            "passive_boxes": [
                [0.0, 0.0, 0.0, 6.0, 24.0, 48.0],        # fixed root plate
                [114.0, 0.0, 0.0, 120.0, 24.0, 12.0],    # load lug pad
            ],
            "void_boxes": [],
        }
    if key == "mbb_bridge":
        return {
            "preset": "mbb_bridge",
            "name": "TopoOpt_MBB_Bridge",
            "description": "3D 半对称 MBB 简支梁（120×20×40 mm，45# 钢，左端 X 对称、右下 Z 滚支、左上 -1200 N）",
            "origin_mm": [0.0, 0.0, 0.0],
            "domain_mm": [120.0, 20.0, 40.0],
            "grid": [24, 4, 8],
            "material": "45#",
            "volume_fraction": 0.42,
            "penalty": 3.0,
            "filter_radius_voxels": 1.6,
            "max_iterations": 32,
            "symmetry": "y",
            "supports": [
                {"box": [-0.5, -0.5, -0.5, 0.5, 20.5, 40.5], "dofs": ["x"]},
                {"box": [-0.5, -0.5, -0.5, 0.5, 0.5, 0.5], "dofs": ["y"]},
                {"box": [114.5, -0.5, -0.5, 120.5, 20.5, 0.5], "dofs": ["z"]},
            ],
            "loads": [
                {"box": [-0.5, -0.5, 39.5, 5.5, 20.5, 40.5], "force_n": [0.0, 0.0, -1200.0]},
            ],
            "passive_boxes": [
                [0.0, 0.0, 35.0, 5.0, 20.0, 40.0],       # central load pad
                [115.0, 0.0, 0.0, 120.0, 20.0, 5.0],     # roller bearing pad
            ],
            "void_boxes": [],
        }
    if key == "l_bracket":
        return {
            "preset": "l_bracket",
            "name": "TopoOpt_L_Bracket",
            "description": "3D 航空 L 型安装支座（80×20×80 mm，7075-T6，顶臂固支、右耳 -800 N 加载）",
            "origin_mm": [0.0, 0.0, 0.0],
            "domain_mm": [80.0, 20.0, 80.0],
            "grid": [16, 4, 16],
            "material": "7075-T6",
            "volume_fraction": 0.45,
            "penalty": 3.0,
            "filter_radius_voxels": 1.5,
            "max_iterations": 32,
            "symmetry": "y",
            "supports": [
                {"box": [-0.5, -0.5, 79.5, 32.5, 20.5, 80.5], "dofs": ["x", "y", "z"]},
            ],
            "loads": [
                {"box": [79.5, -0.5, 24.5, 80.5, 20.5, 32.5], "force_n": [0.0, 0.0, -800.0]},
            ],
            "passive_boxes": [
                [0.0, 0.0, 75.0, 30.0, 20.0, 80.0],      # top mounting flange
                [75.0, 0.0, 20.0, 80.0, 20.0, 30.0],     # right loading clevis
            ],
            "void_boxes": [
                [30.0, -1.0, 30.0, 81.0, 21.0, 81.0],    # L-bracket upper-right cutout
            ],
        }
    raise ValueError(f"未知拓扑优化预设：{preset!r}（可选：cantilever_beam / mbb_bridge / l_bracket）")


# ---------------------------------------------------------------------------
# Domain Voxelization (Analytic or External STEP B-rep via OpenCASCADE)
# ---------------------------------------------------------------------------

def _voxelize_step_domain(step_path: Path, grid: tuple[int, int, int]) -> tuple[np.ndarray, list[float], list[float]]:
    """Voxelize an external `.STEP` B-rep into a 3D boolean design mask via OpenCASCADE."""
    import gmsh  # type: ignore

    nx, ny, nz = grid
    with occ_builder._OCC_BUILD_LOCK:
        we_init = not gmsh.isInitialized()
        if we_init:
            gmsh.initialize(interruptible=False)
        gmsh.option.setNumber("General.Terminal", 0)
        try:
            gmsh.model.add(f"topo_vox_{uuid4().hex[:8]}")
            imported = gmsh.model.occ.importShapes(str(step_path))
            gmsh.model.occ.synchronize()
            vols = [tag for dim, tag in imported if dim == 3]
            if not vols:
                vols = [tag for _dim, tag in gmsh.model.getEntities(3)]
            if not vols:
                raise ValueError(f"导入的 STEP 文件未包含有效 3D 实体：{step_path.name}")
            xmin, ymin, zmin, xmax, ymax, zmax = gmsh.model.getBoundingBox(-1, -1)
            lx = max(1e-3, xmax - xmin)
            ly = max(1e-3, ymax - ymin)
            lz = max(1e-3, zmax - zmin)
            hx, hy, hz = lx / nx, ly / ny, lz / nz

            mask = np.zeros((nx, ny, nz), dtype=bool)
            for ix in range(nx):
                cx = xmin + (ix + 0.5) * hx
                for iy in range(ny):
                    cy = ymin + (iy + 0.5) * hy
                    for iz in range(nz):
                        cz = zmin + (iz + 0.5) * hz
                        for vt in vols:
                            if gmsh.model.isInside(3, vt, [cx, cy, cz]):
                                mask[ix, iy, iz] = True
                                break
            return mask, [float(xmin), float(ymin), float(zmin)], [float(lx), float(ly), float(lz)]
        finally:
            try:
                gmsh.model.remove()
            except Exception:
                pass
            if we_init:
                try:
                    gmsh.finalize()
                except Exception:
                    pass


def _box_from_face(face: str, origin: list[float], domain: list[float], tol: float) -> list[float]:
    x0, y0, z0 = origin
    x1, y1, z1 = x0 + domain[0], y0 + domain[1], z0 + domain[2]
    f = str(face or "").strip().lower()
    if f == "x_min":
        return [x0 - tol, y0 - tol, z0 - tol, x0 + tol, y1 + tol, z1 + tol]
    if f == "x_max":
        return [x1 - tol, y0 - tol, z0 - tol, x1 + tol, y1 + tol, z1 + tol]
    if f == "y_min":
        return [x0 - tol, y0 - tol, z0 - tol, x1 + tol, y0 + tol, z1 + tol]
    if f == "y_max":
        return [x0 - tol, y1 - tol, z0 - tol, x1 + tol, y1 + tol, z1 + tol]
    if f == "z_min":
        return [x0 - tol, y0 - tol, z0 - tol, x1 + tol, y1 + tol, z0 + tol]
    if f == "z_max":
        return [x0 - tol, y0 - tol, z1 - tol, x1 + tol, y1 + tol, z1 + tol]
    raise ValueError(f"不支持的边界面名：{face!r}（可选：x_min/x_max/y_min/y_max/z_min/z_max）")


# ---------------------------------------------------------------------------
# Sparse Cone Sensitivity Filter (Sigmund 2001, Vectorized O(N * r^3))
# ---------------------------------------------------------------------------

def _build_cone_filter(
    active_ijk: np.ndarray,
    grid: tuple[int, int, int],
    rmin: float,
) -> tuple[sparse.csr_matrix, np.ndarray]:
    """Build sparse convolution matrix H for 3D cone sensitivity filter without O(N^2) memory."""
    nx, ny, nz = grid
    n_act = active_ijk.shape[0]
    idx_map = np.full((nx, ny, nz), -1, dtype=np.int32)
    idx_map[active_ijk[:, 0], active_ijk[:, 1], active_ijk[:, 2]] = np.arange(n_act, dtype=np.int32)

    r_rad = max(0.0, float(rmin))
    if r_rad <= 1.0:
        H = sparse.eye(n_act, format="csr", dtype=np.float64)
        return H, np.ones(n_act, dtype=np.float64)

    rmax = int(math.ceil(r_rad)) - 1
    rows_list: list[np.ndarray] = []
    cols_list: list[np.ndarray] = []
    vals_list: list[np.ndarray] = []

    ax, ay, az = active_ijk[:, 0], active_ijk[:, 1], active_ijk[:, 2]
    src_ids = np.arange(n_act, dtype=np.int32)

    for dx in range(-rmax, rmax + 1):
        for dy in range(-rmax, rmax + 1):
            for dz in range(-rmax, rmax + 1):
                dist = math.sqrt(dx * dx + dy * dy + dz * dz)
                w = r_rad - dist
                if w <= 0.0:
                    continue
                tx = ax + dx
                ty = ay + dy
                tz = az + dz
                inb = (tx >= 0) & (tx < nx) & (ty >= 0) & (ty < ny) & (tz >= 0) & (tz < nz)
                if not np.any(inb):
                    continue
                nbr = idx_map[tx[inb], ty[inb], tz[inb]]
                valid = nbr >= 0
                if not np.any(valid):
                    continue
                r_ids = src_ids[inb][valid]
                c_ids = nbr[valid]
                rows_list.append(r_ids)
                cols_list.append(c_ids)
                vals_list.append(np.full(r_ids.shape[0], w, dtype=np.float64))

    H = sparse.csr_matrix(
        (np.concatenate(vals_list), (np.concatenate(rows_list), np.concatenate(cols_list))),
        shape=(n_act, n_act),
        dtype=np.float64,
    )
    Hs = np.asarray(H.sum(axis=1)).ravel()
    Hs = np.maximum(Hs, 1e-12)
    return H, Hs


# ---------------------------------------------------------------------------
# Sparse FEA Assembly & Exact Solve
# ---------------------------------------------------------------------------

def _solve_hex8_fea(
    edof_mat: np.ndarray,
    Ke0: np.ndarray,
    E_elem: np.ndarray,
    n_dofs: int,
    free_dofs: np.ndarray,
    load_vectors: list[np.ndarray],
) -> tuple[list[np.ndarray], float]:
    """Assemble global stiffness K(E_elem), solve K_ff u_f = f_f for all load cases, return (U_list, max_eq_res)."""
    n_el = edof_mat.shape[0]
    iK = np.repeat(edof_mat, 24, axis=1).ravel()
    jK = np.tile(edof_mat, (1, 24)).ravel()
    sK = (E_elem[:, None] * Ke0.ravel()[None, :]).ravel()

    K = sparse.csc_matrix((sK, (iK, jK)), shape=(n_dofs, n_dofs))
    K_ff = K[free_dofs, :][:, free_dofs].tocsc()

    U_list: list[np.ndarray] = []
    max_res = 0.0
    for f_vec in load_vectors:
        f_free = f_vec[free_dofs]
        f_norm = float(np.linalg.norm(f_free))
        if f_norm <= 0.0:
            U_list.append(np.zeros(n_dofs, dtype=np.float64))
            continue
        u_free = spsolve(K_ff, f_free)
        if not np.all(np.isfinite(u_free)):
            raise RuntimeError("有限元刚度矩阵奇异（可能存在未约束刚体自由度或结构完全断开）。")
        res = float(np.linalg.norm(K_ff @ u_free - f_free)) / max(f_norm, 1e-12)
        max_res = max(max_res, res)
        u = np.zeros(n_dofs, dtype=np.float64)
        u[free_dofs] = u_free
        U_list.append(u)
    return U_list, max_res


# ---------------------------------------------------------------------------
# 6-Neighbor BFS Connectivity & Floating-Island Pruning
# ---------------------------------------------------------------------------

def _analyze_voxel_connectivity(
    solid_mask_3d: np.ndarray,
    support_voxels: set[tuple[int, int, int]],
    load_voxels: set[tuple[int, int, int]],
) -> tuple[np.ndarray, bool, int, int]:
    """Check load-to-support connectivity over 6-neighbor face-adjacent solid voxels.

    Returns `(cleaned_mask_3d, load_support_connected, component_count, pruned_voxels)`.
    """
    nx, ny, nz = solid_mask_3d.shape
    visited = np.zeros_like(solid_mask_3d, dtype=np.int32)
    components: list[list[tuple[int, int, int]]] = []
    comp_id = 0

    for ix in range(nx):
        for iy in range(ny):
            for iz in range(nz):
                if not solid_mask_3d[ix, iy, iz] or visited[ix, iy, iz] > 0:
                    continue
                comp_id += 1
                q: deque[tuple[int, int, int]] = deque([(ix, iy, iz)])
                visited[ix, iy, iz] = comp_id
                cells: list[tuple[int, int, int]] = []
                while q:
                    x, y, z = q.popleft()
                    cells.append((x, y, z))
                    for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
                        nx_, ny_, nz_ = x + dx, y + dy, z + dz
                        if 0 <= nx_ < nx and 0 <= ny_ < ny and 0 <= nz_ < nz:
                            if solid_mask_3d[nx_, ny_, nz_] and visited[nx_, ny_, nz_] == 0:
                                visited[nx_, ny_, nz_] = comp_id
                                q.append((nx_, ny_, nz_))
                components.append(cells)

    if not components:
        return np.zeros_like(solid_mask_3d, dtype=bool), False, 0, 0

    # Find components touching supports and loads
    sup_comps = {visited[p] for p in support_voxels if visited[p] > 0}
    load_comps = {visited[p] for p in load_voxels if visited[p] > 0}
    shared = sup_comps & load_comps
    # One face-connected body must span the interfaces, even for multiple load cases.
    connected = len(shared) == 1

    keep_comps = shared or {1 + int(np.argmax([len(c) for c in components]))}
    cleaned = np.zeros_like(solid_mask_3d, dtype=bool)
    kept_voxels = 0
    for cid in keep_comps:
        for (x, y, z) in components[cid - 1]:
            cleaned[x, y, z] = True
            kept_voxels += 1
    total_before = int(np.count_nonzero(solid_mask_3d))
    return cleaned, connected, len(components), max(0, total_before - kept_voxels)


# ---------------------------------------------------------------------------
# Core 3D SIMP Solver
# ---------------------------------------------------------------------------

def solve_topology_optimization_3d(
    *,
    preset: str | None = None,
    name: str | None = None,
    origin_mm: list[float] | None = None,
    domain_mm: list[float] | None = None,
    grid: list[int] | None = None,
    step_path: str | Path | None = None,
    material: str | None = None,
    E_mpa: float | None = None,
    nu: float | None = None,
    density_kg_m3: float | None = None,
    volume_fraction: float | None = None,
    penalty: float = 3.0,
    filter_radius_voxels: float = 1.5,
    max_iterations: int = 32,
    tol_change: float = 0.01,
    symmetry: str | None = None,
    supports: list[dict[str, Any]] | None = None,
    loads: list[dict[str, Any]] | None = None,
    passive_boxes: list[list[float]] | None = None,
    void_boxes: list[list[float]] | None = None,
) -> dict[str, Any]:
    """Run genuine 3D HEX8 SIMP topology optimization with binary physical FEA verification."""
    t0 = time.perf_counter()

    # Merge preset defaults if requested
    base: dict[str, Any] = {}
    if preset:
        base = get_topology_preset_spec(preset)

    topo_name = str(name or base.get("name") or "AIMR_TopoOpt").strip()
    mat = _resolve_material(
        material or base.get("material"),
        E_mpa,
        nu,
        density_kg_m3,
    )
    E0 = mat["E_mpa"]
    E_min = E0 * 1e-6
    nu_val = mat["nu"]
    rho_mat = mat["density_kg_m3"]

    vfrac = float(volume_fraction if volume_fraction is not None else base.get("volume_fraction", 0.45))
    if not (0.12 <= vfrac <= 0.90):
        raise ValueError(f"目标体积保留率 volume_fraction 必须在 [0.12, 0.90] 之间：{vfrac}")
    pen = float(penalty if penalty is not None else base.get("penalty", 3.0))
    if not (1.0 <= pen <= 5.0):
        raise ValueError(f"SIMP 惩罚系数 penalty 必须在 [1.0, 5.0] 之间：{pen}")
    rmin = float(filter_radius_voxels if filter_radius_voxels is not None else base.get("filter_radius_voxels", 1.5))
    n_iter_max = max(3, min(MAX_ITERATIONS, int(max_iterations if max_iterations is not None else base.get("max_iterations", 32))))
    sym_axis = (symmetry if symmetry is not None else base.get("symmetry")) or ""
    sym_axis = str(sym_axis).strip().lower()

    raw_grid = grid or base.get("grid") or [16, 4, 8]
    if len(raw_grid) != 3:
        raise ValueError("grid 必须为 [nx, ny, nz] 三个正整数。")
    nx, ny, nz = (int(raw_grid[0]), int(raw_grid[1]), int(raw_grid[2]))
    if min(nx, ny, nz) < 1:
        raise ValueError(f"网格分段数必须 >= 1：{raw_grid}")

    # Build design_mask, origin, domain
    if step_path is not None and str(step_path).strip():
        sp = Path(step_path).resolve()
        if not sp.is_file():
            raise FileNotFoundError(f"找不到输入 STEP 文件：{sp}")
        design_mask, origin, domain = _voxelize_step_domain(sp, (nx, ny, nz))
    else:
        origin = [float(v) for v in (origin_mm or base.get("origin_mm") or [0.0, 0.0, 0.0])]
        domain = [float(v) for v in (domain_mm or base.get("domain_mm") or [120.0, 24.0, 48.0])]
        if len(origin) != 3 or len(domain) != 3 or any(d <= 0 for d in domain):
            raise ValueError(f"设计域尺寸非法：origin={origin}, domain={domain}")
        design_mask = np.ones((nx, ny, nz), dtype=bool)

    hx, hy, hz = domain[0] / nx, domain[1] / ny, domain[2] / nz
    voxel_vol_mm3 = hx * hy * hz

    # Apply void boxes
    use_voids = void_boxes if void_boxes is not None else base.get("void_boxes", [])
    cx = origin[0] + (np.arange(nx) + 0.5) * hx
    cy = origin[1] + (np.arange(ny) + 0.5) * hy
    cz = origin[2] + (np.arange(nz) + 0.5) * hz
    CX, CY, CZ = np.meshgrid(cx, cy, cz, indexing="ij")

    for vb in use_voids or []:
        if len(vb) == 6:
            in_vb = (
                (CX >= vb[0]) & (CX <= vb[3])
                & (CY >= vb[1]) & (CY <= vb[4])
                & (CZ >= vb[2]) & (CZ <= vb[5])
            )
            design_mask[in_vb] = False

    n_active = int(np.count_nonzero(design_mask))
    if n_active < 4:
        raise ValueError(f"有效设计域体素数过少（{n_active}），无法执行 3D 拓扑优化。")
    if n_active > MAX_ACTIVE_ELEMENTS:
        raise ValueError(f"有效体素单元数 {n_active} 超过轻量实时求解上限 {MAX_ACTIVE_ELEMENTS}，请适度降低 grid 分辨率。")

    # Apply passive solid boxes (keep-out zones)
    use_passive = passive_boxes if passive_boxes is not None else base.get("passive_boxes", [])
    passive_mask_3d = np.zeros((nx, ny, nz), dtype=bool)
    for pb in use_passive or []:
        if len(pb) == 6:
            in_pb = (
                (CX >= pb[0]) & (CX <= pb[3])
                & (CY >= pb[1]) & (CY <= pb[4])
                & (CZ >= pb[2]) & (CZ <= pb[5])
                & design_mask
            )
            passive_mask_3d[in_pb] = True

    active_ijk = np.argwhere(design_mask)
    passive_vec = passive_mask_3d[design_mask]
    passive_frac = float(np.count_nonzero(passive_vec)) / float(n_active)
    if passive_frac >= vfrac:
        raise ValueError(
            f"非设计保形区占比 {passive_frac:.3f} 已大于或等于目标体积分数 {vfrac:.3f}，无剩余可减重空间。"
        )

    # Compact active node mapping
    node_used = np.zeros((nx + 1, ny + 1, nz + 1), dtype=bool)
    ax, ay, az = active_ijk[:, 0], active_ijk[:, 1], active_ijk[:, 2]
    for dx in (0, 1):
        for dy in (0, 1):
            for dz in (0, 1):
                node_used[ax + dx, ay + dy, az + dz] = True

    active_nijk = np.argwhere(node_used)
    n_nodes = active_nijk.shape[0]
    n_dofs = 3 * n_nodes
    node_id_map = np.full((nx + 1, ny + 1, nz + 1), -1, dtype=np.int32)
    node_id_map[active_nijk[:, 0], active_nijk[:, 1], active_nijk[:, 2]] = np.arange(n_nodes, dtype=np.int32)

    node_coords = np.column_stack(
        [
            origin[0] + active_nijk[:, 0] * hx,
            origin[1] + active_nijk[:, 1] * hy,
            origin[2] + active_nijk[:, 2] * hz,
        ]
    )

    # Element DOF connectivity (n_active x 24)
    offsets = ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1))
    edof_mat = np.empty((n_active, 24), dtype=np.int32)
    for local_i, (dx, dy, dz) in enumerate(offsets):
        gn = node_id_map[ax + dx, ay + dy, az + dz]
        edof_mat[:, 3 * local_i + 0] = 3 * gn + 0
        edof_mat[:, 3 * local_i + 1] = 3 * gn + 1
        edof_mat[:, 3 * local_i + 2] = 3 * gn + 2

    # Build Dirichlet supports
    use_supports = supports if supports is not None else base.get("supports", [])
    if not use_supports:
        raise ValueError("必须至少指定一个固定/支承边界条件（supports）。")
    bc_tol = 0.25 * min(hx, hy, hz)
    fixed_mask = np.zeros(n_dofs, dtype=bool)
    support_node_mask = np.zeros(n_nodes, dtype=bool)
    dof_map = {"x": 0, "y": 1, "z": 2}
    for sup in use_supports:
        box = sup.get("box")
        if not box and sup.get("face"):
            box = _box_from_face(sup["face"], origin, domain, bc_tol)
        if not box or len(box) != 6:
            raise ValueError(f"支承条件缺少有效 box 或 face：{sup}")
        in_box = (
            (node_coords[:, 0] >= box[0] - 1e-6) & (node_coords[:, 0] <= box[3] + 1e-6)
            & (node_coords[:, 1] >= box[1] - 1e-6) & (node_coords[:, 1] <= box[4] + 1e-6)
            & (node_coords[:, 2] >= box[2] - 1e-6) & (node_coords[:, 2] <= box[5] + 1e-6)
        )
        matched = np.where(in_box)[0]
        if matched.size == 0:
            raise ValueError(f"支承区域未命中任何有效有限元节点：{box}")
        support_node_mask[matched] = True
        dofs = sup.get("dofs") or ["x", "y", "z"]
        for d in dofs:
            axis_i = dof_map.get(str(d).strip().lower())
            if axis_i is not None:
                fixed_mask[3 * matched + axis_i] = True

    free_dofs = np.where(~fixed_mask)[0]
    if free_dofs.size == 0:
        raise ValueError("所有节点自由度均被锁死，无法求解。")

    # Build load vectors (supports single or multi-load-case)
    use_loads = loads if loads is not None else base.get("loads", [])
    if not use_loads:
        raise ValueError("必须至少指定一个载荷工况（loads）。")

    # Group loads by optional `case_id` (default single case 0)
    case_forces: dict[Any, np.ndarray] = {}
    load_node_mask = np.zeros(n_nodes, dtype=bool)
    for ld in use_loads:
        cid = ld.get("case_id", 0)
        if cid not in case_forces:
            case_forces[cid] = np.zeros(n_dofs, dtype=np.float64)
        box = ld.get("box")
        if not box and ld.get("face"):
            box = _box_from_face(ld["face"], origin, domain, bc_tol)
        if not box or len(box) != 6:
            raise ValueError(f"载荷条件缺少有效 box 或 face：{ld}")
        force_n = ld.get("force_n") or [0.0, 0.0, -1000.0]
        if len(force_n) != 3 or float(np.linalg.norm(force_n)) <= 0.0:
            raise ValueError(f"载荷力向量 force_n 必须为非零三维向量：{force_n}")
        in_box = (
            (node_coords[:, 0] >= box[0] - 1e-6) & (node_coords[:, 0] <= box[3] + 1e-6)
            & (node_coords[:, 1] >= box[1] - 1e-6) & (node_coords[:, 1] <= box[4] + 1e-6)
            & (node_coords[:, 2] >= box[2] - 1e-6) & (node_coords[:, 2] <= box[5] + 1e-6)
        )
        matched = np.where(in_box)[0]
        if matched.size == 0:
            raise ValueError(f"载荷区域未命中任何有效有限元节点：{box}")
        load_node_mask[matched] = True
        per_node = np.asarray(force_n, dtype=np.float64) / float(matched.size)
        for ax_i in range(3):
            if per_node[ax_i] != 0.0:
                case_forces[cid][3 * matched + ax_i] += per_node[ax_i]

    load_vectors = list(case_forces.values())
    if not any(np.linalg.norm(fv[free_dofs]) > 0.0 for fv in load_vectors):
        raise ValueError("所有载荷均作用在被约束自由度上，有效自由度载荷为零。")

    # Identify voxels adjacent to support & load nodes for connectivity verification
    elem_nodes = edof_mat[:, 0::3] // 3
    sup_el_mask = np.any(support_node_mask[elem_nodes], axis=1)
    load_el_mask = np.any(load_node_mask[elem_nodes], axis=1)
    support_voxels = {tuple(int(v) for v in active_ijk[i]) for i in np.where(sup_el_mask)[0]}
    load_voxels = {tuple(int(v) for v in active_ijk[i]) for i in np.where(load_el_mask)[0]}

    # Precompute unit HEX8 stiffness & sparse cone filter
    Ke0 = compute_hex8_unit_stiffness(hx, hy, hz, nu_val)
    H_filter, Hs_filter = _build_cone_filter(active_ijk, (nx, ny, nz), rmin)

    # Symmetry mirror index if requested
    sym_partner: np.ndarray | None = None
    if sym_axis in ("x", "y", "z"):
        idx_map_3d = np.full((nx, ny, nz), -1, dtype=np.int32)
        idx_map_3d[ax, ay, az] = np.arange(n_active, dtype=np.int32)
        mx = (nx - 1 - ax) if sym_axis == "x" else ax
        my = (ny - 1 - ay) if sym_axis == "y" else ay
        mz = (nz - 1 - az) if sym_axis == "z" else az
        partner = idx_map_3d[mx, my, mz]
        if np.all(partner >= 0):
            sym_partner = partner

    # 1. Baseline full-solid (rho=1.0) compliance
    U_solid, eq_res_solid = _solve_hex8_fea(
        edof_mat, Ke0, np.full(n_active, E0, dtype=np.float64), n_dofs, free_dofs, load_vectors
    )
    compliance_solid = float(sum(float(fv @ uv) for fv, uv in zip(load_vectors, U_solid)))
    max_disp_solid = float(max(float(np.max(np.linalg.norm(uv.reshape(-1, 3), axis=1))) for uv in U_solid))

    # 2. Initialize density field respecting target vfrac and passive solid regions
    free_el_mask = ~passive_vec
    free_target = (vfrac * n_active - float(np.count_nonzero(passive_vec))) / max(1, int(np.count_nonzero(free_el_mask)))
    free_target = max(0.01, min(1.0, free_target))
    rho = np.full(n_active, free_target, dtype=np.float64)
    rho[passive_vec] = 1.0

    # Uniform-density baseline compliance (SIMP penalized at uniform density)
    E_unif = E_min + (rho ** pen) * (E0 - E_min)
    U_unif, eq_res_uniform = _solve_hex8_fea(edof_mat, Ke0, E_unif, n_dofs, free_dofs, load_vectors)
    compliance_uniform = float(sum(float(fv @ uv) for fv, uv in zip(load_vectors, U_unif)))

    # 3. 3D SIMP + Sensitivity Filtering + OC Iteration Loop
    compliance_history: list[float] = []
    vfrac_history: list[float] = []
    max_change = 1.0
    max_eq_res = max(eq_res_solid, eq_res_uniform)
    converged = False
    iters_done = 0

    for it in range(1, n_iter_max + 1):
        iters_done = it
        E_elem = E_min + (rho ** pen) * (E0 - E_min)
        U_list, eq_res = _solve_hex8_fea(edof_mat, Ke0, E_elem, n_dofs, free_dofs, load_vectors)
        max_eq_res = max(max_eq_res, eq_res)

        ce_total = np.zeros(n_active, dtype=np.float64)
        c_iter = 0.0
        for fv, uv in zip(load_vectors, U_list):
            Ue = uv[edof_mat]  # (n_active, 24)
            ce = np.einsum("ij,jk,ik->i", Ue, Ke0, Ue)
            ce = np.maximum(ce, 0.0)
            ce_total += ce
            c_iter += float(np.sum(E_elem * ce))

        compliance_history.append(round(c_iter, 6))
        vfrac_history.append(round(float(np.mean(rho)), 5))

        # Raw & cone-filtered sensitivity
        dc = -pen * (rho ** (pen - 1.0)) * (E0 - E_min) * ce_total
        dc_filt = (H_filter @ (rho * dc)) / (np.maximum(1e-3, rho) * Hs_filter)
        if sym_partner is not None:
            dc_filt = 0.5 * (dc_filt + dc_filt[sym_partner])

        # Optimality Criteria (OC) bisection enforcing exact target volume fraction
        l1 = 1e-12
        l2 = 1e9
        move = 0.2
        rho_new = rho.copy()
        for _ in range(48):
            lmid = 0.5 * (l1 + l2)
            B_e = np.sqrt(np.maximum(0.0, -dc_filt / max(lmid, 1e-30)))
            cand = np.maximum(0.001, np.maximum(rho - move, np.minimum(1.0, np.minimum(rho + move, rho * B_e))))
            cand[passive_vec] = 1.0
            if float(np.mean(cand)) > vfrac:
                l1 = lmid
            else:
                l2 = lmid
            rho_new = cand
            if (l2 - l1) / (l1 + l2 + 1e-30) < 1e-4:
                break

        if sym_partner is not None:
            rho_new = 0.5 * (rho_new + rho_new[sym_partner])
            rho_new[passive_vec] = 1.0

        max_change = float(np.max(np.abs(rho_new - rho)))
        rho = rho_new
        if it >= 8 and max_change <= tol_change:
            converged = True
            break

    # OC updates rho after each solve. Report compliance for the returned field.
    E_final = E_min + (rho ** pen) * (E0 - E_min)
    U_final, eq_final = _solve_hex8_fea(edof_mat, Ke0, E_final, n_dofs, free_dofs, load_vectors)
    max_eq_res = max(max_eq_res, eq_final)
    compliance_opt = float(sum(fv @ uv for fv, uv in zip(load_vectors, U_final)))

    # 4. Binary 0/1 Structural Thresholding + Connectivity & Floating-Island Pruning
    rho_3d = np.zeros((nx, ny, nz), dtype=np.float64)
    rho_3d[design_mask] = rho

    # Pick exact quantile threshold matching vfrac (clamped to [0.25, 0.65] for physical sharpness)
    free_rhos = rho[free_el_mask]
    n_target_total = max(int(np.count_nonzero(passive_vec)) + 1, int(round(vfrac * n_active)))
    n_target_free = max(1, n_target_total - int(np.count_nonzero(passive_vec)))
    if free_rhos.size > 0 and n_target_free < free_rhos.size:
        sorted_desc = np.sort(free_rhos)[::-1]
        q_thresh = float(sorted_desc[n_target_free - 1])
    else:
        q_thresh = 0.5
    rho_thresh = max(0.20, min(0.75, q_thresh))

    raw_solid_3d = (rho_3d >= rho_thresh) & design_mask
    raw_solid_3d[passive_mask_3d] = True
    # A distributed patch can span low-density cells. Retain the densest
    # incident cell of each otherwise unsupported force node before pruning.
    # Binary remapping below still rejects any load lost to disconnected islands.
    retained = raw_solid_3d[design_mask]
    covered = np.zeros(n_nodes, dtype=bool)
    covered[elem_nodes[retained]] = True
    for node in np.flatnonzero(load_node_mask & ~covered):
        if covered[node]:
            continue
        incident = np.flatnonzero(np.any(elem_nodes == node, axis=1))
        chosen = incident[np.argmax(rho[incident])]
        retained[chosen] = True
        covered[elem_nodes[chosen]] = True
    raw_solid_3d[design_mask] = retained
    solid_3d, load_support_connected, comp_count, pruned_islands = _analyze_voxel_connectivity(
        raw_solid_3d, support_voxels, load_voxels
    )

    # 5. Exact Binary 0/1 FEA Re-Verification (Zero soft-void cheating!)
    compliance_binary: float | None = None
    binary_max_disp_mm: float | None = None
    binary_eq_residual: float | None = None
    stiffness_efficiency_gain: float | None = None

    # Island pruning must never silently delete protected material or part of a load.
    if np.any(passive_mask_3d & ~solid_3d) or np.count_nonzero(solid_3d) < 2:
        load_support_connected = False
    if load_support_connected:
        bin_ijk = np.argwhere(solid_3d)
        n_bin = bin_ijk.shape[0]
        bnode_used = np.zeros((nx + 1, ny + 1, nz + 1), dtype=bool)
        bax, bay, baz = bin_ijk[:, 0], bin_ijk[:, 1], bin_ijk[:, 2]
        for dx in (0, 1):
            for dy in (0, 1):
                for dz in (0, 1):
                    bnode_used[bax + dx, bay + dy, baz + dz] = True
        bin_nijk = np.argwhere(bnode_used)
        bn_nodes = bin_nijk.shape[0]
        bn_dofs = 3 * bn_nodes
        bnode_map = np.full((nx + 1, ny + 1, nz + 1), -1, dtype=np.int32)
        bnode_map[bin_nijk[:, 0], bin_nijk[:, 1], bin_nijk[:, 2]] = np.arange(bn_nodes, dtype=np.int32)

        # Map original active node index -> binary node index
        old_to_new = bnode_map[active_nijk[:, 0], active_nijk[:, 1], active_nijk[:, 2]]
        bin_edof = np.empty((n_bin, 24), dtype=np.int32)
        for local_i, (dx, dy, dz) in enumerate(offsets):
            gn = bnode_map[bax + dx, bay + dy, baz + dz]
            bin_edof[:, 3 * local_i + 0] = 3 * gn + 0
            bin_edof[:, 3 * local_i + 1] = 3 * gn + 1
            bin_edof[:, 3 * local_i + 2] = 3 * gn + 2

        bin_fixed = np.zeros(bn_dofs, dtype=bool)
        for old_n in range(n_nodes):
            new_n = int(old_to_new[old_n])
            if new_n >= 0:
                for a in range(3):
                    if fixed_mask[3 * old_n + a]:
                        bin_fixed[3 * new_n + a] = True
        bin_free = np.where(~bin_fixed)[0]

        bin_loads: list[np.ndarray] = []
        for fv in load_vectors:
            bf = np.zeros(bn_dofs, dtype=np.float64)
            for old_n in range(n_nodes):
                new_n = int(old_to_new[old_n])
                if new_n >= 0:
                    bf[3 * new_n : 3 * new_n + 3] += fv[3 * old_n : 3 * old_n + 3]
            bin_loads.append(bf)

        lost_load = any(np.any(fv.reshape(-1, 3)[old_to_new < 0]) for fv in load_vectors)
        if lost_load or not bin_free.size or not any(np.linalg.norm(bf[bin_free]) > 0.0 for bf in bin_loads):
            load_support_connected = False
        else:
            try:
                U_bin, bin_res = _solve_hex8_fea(
                    bin_edof, Ke0, np.full(n_bin, E0, dtype=np.float64), bn_dofs, bin_free, bin_loads
                )
                compliance_binary = float(sum(float(bf @ bu) for bf, bu in zip(bin_loads, U_bin)))
                binary_max_disp_mm = float(max(float(np.max(np.linalg.norm(bu.reshape(-1, 3), axis=1))) for bu in U_bin))
                binary_eq_residual = bin_res
            except RuntimeError:
                load_support_connected = False

    retained_count = int(np.count_nonzero(solid_3d))
    actual_vfrac = retained_count / float(n_active)
    mass_reduction_pct = (1.0 - actual_vfrac) * 100.0
    initial_vol_mm3 = n_active * voxel_vol_mm3
    opt_vol_mm3 = retained_count * voxel_vol_mm3
    initial_mass_kg = (initial_vol_mm3 * 1e-9) * rho_mat
    opt_mass_kg = (opt_vol_mm3 * 1e-9) * rho_mat

    # Specific stiffness ratio vs full solid: (1/(C_bin * M_opt)) / (1/(C_solid * M_init))
    if compliance_binary and compliance_binary > 0 and actual_vfrac > 0:
        stiffness_efficiency_gain = (compliance_solid / (compliance_binary * actual_vfrac))

    if not load_support_connected:
        overall_status = "STRUCTURAL_DISCONNECTED"
    elif max_eq_res > EQUILIBRIUM_TOL or (binary_eq_residual is not None and binary_eq_residual > EQUILIBRIUM_TOL):
        overall_status = "EQUILIBRIUM_WARNING"
    else:
        overall_status = "OPTIMIZED_VERIFIED"

    elapsed_s = round(time.perf_counter() - t0, 3)
    return {
        "ok": True,
        "engine": "aimr_simp_3d_hex8_v4.8",
        "sw_solver_calls": 0,
        "solidworks_required": False,
        "name": topo_name,
        "preset": preset or "",
        "description": base.get("description") or f"3D SIMP 拓扑优化（{nx}×{ny}×{nz} 网格，目标保留率 {vfrac:.0%}）",
        "overall_status": overall_status,
        "material": mat,
        "origin_mm": [round(v, 4) for v in origin],
        "domain_mm": [round(v, 4) for v in domain],
        "grid": [nx, ny, nz],
        "voxel_size_mm": [round(hx, 4), round(hy, 4), round(hz, 4)],
        "active_elements": n_active,
        "active_nodes": n_nodes,
        "active_dofs": n_dofs,
        "retained_voxels": retained_count,
        "passive_voxels_requested": int(np.count_nonzero(passive_mask_3d)),
        "passive_voxels": int(np.count_nonzero(passive_mask_3d & solid_3d)),
        "pruned_island_voxels": pruned_islands,
        "volume_fraction_target": round(vfrac, 4),
        "volume_fraction_actual": round(actual_vfrac, 4),
        "mass_reduction_pct": round(mass_reduction_pct, 2),
        "initial_volume_mm3": round(initial_vol_mm3, 3),
        "optimized_volume_mm3": round(opt_vol_mm3, 3),
        "initial_mass_kg": round(initial_mass_kg, 5),
        "optimized_mass_kg": round(opt_mass_kg, 5),
        "penalty": pen,
        "filter_radius_voxels": rmin,
        "rho_threshold": round(rho_thresh, 4),
        "iterations": iters_done,
        "converged": converged,
        "max_rho_change": round(max_change, 5),
        "compliance_solid_nmm": round(compliance_solid, 6),
        "compliance_uniform_nmm": round(compliance_uniform, 6),
        "compliance_opt_nmm": round(compliance_opt, 6),
        "compliance_binary_nmm": round(compliance_binary, 6) if compliance_binary is not None else None,
        "solid_max_disp_mm": round(max_disp_solid, 6),
        "binary_max_disp_mm": round(binary_max_disp_mm, 6) if binary_max_disp_mm is not None else None,
        "beats_uniform_thinning": bool(compliance_opt < compliance_uniform),
        "stiffness_efficiency_gain": round(stiffness_efficiency_gain, 4) if stiffness_efficiency_gain is not None else None,
        "load_support_connected": load_support_connected,
        "connected_components_before_prune": comp_count,
        "equilibrium_residual": max_eq_res,
        "binary_equilibrium_residual": binary_eq_residual,
        "compliance_history": compliance_history,
        "volume_fraction_history": vfrac_history,
        "solve_seconds": elapsed_s,
        # Internal arrays for geometry export (stripped before JSON serialization)
        "_solid_mask_3d": solid_3d,
        "_passive_mask_3d": passive_mask_3d & solid_3d,
        "_design_mask_3d": design_mask,
        "_rho_3d": rho_3d,
    }


# ---------------------------------------------------------------------------
# Fast 3D Maximal Box Merging + OpenCASCADE Watertight .STEP Export
# ---------------------------------------------------------------------------

def merge_voxels_to_boxes(
    solid_mask_3d: np.ndarray,
    origin_mm: list[float],
    voxel_size_mm: list[float],
) -> list[tuple[float, float, float, float, float, float]]:
    """Greedily merge contiguous retained voxels into maximal 3D boxes `(x, y, z, dx, dy, dz)`."""
    nx, ny, nz = solid_mask_3d.shape
    hx, hy, hz = float(voxel_size_mm[0]), float(voxel_size_mm[1]), float(voxel_size_mm[2])
    ox, oy, oz = float(origin_mm[0]), float(origin_mm[1]), float(origin_mm[2])

    used = np.zeros_like(solid_mask_3d, dtype=bool)
    boxes: list[tuple[float, float, float, float, float, float]] = []

    for ix in range(nx):
        for iy in range(ny):
            for iz in range(nz):
                if not solid_mask_3d[ix, iy, iz] or used[ix, iy, iz]:
                    continue
                # Extend along X
                ex = ix + 1
                while ex < nx and solid_mask_3d[ex, iy, iz] and not used[ex, iy, iz]:
                    ex += 1
                # Extend along Y
                ey = iy + 1
                while ey < ny and np.all(solid_mask_3d[ix:ex, ey, iz] & (~used[ix:ex, ey, iz])):
                    ey += 1
                # Extend along Z
                ez = iz + 1
                while ez < nz and np.all(solid_mask_3d[ix:ex, iy:ey, ez] & (~used[ix:ex, iy:ey, ez])):
                    ez += 1

                used[ix:ex, iy:ey, iz:ez] = True
                boxes.append((
                    ox + ix * hx,
                    oy + iy * hy,
                    oz + iz * hz,
                    (ex - ix) * hx,
                    (ey - iy) * hy,
                    (ez - iz) * hz,
                ))
    return boxes


def _export_boxes_to_step_occ(
    boxes: list[tuple[float, float, float, float, float, float]],
    step_path: Path,
) -> dict[str, Any]:
    """Fuse merged 3D boxes in OpenCASCADE into a watertight ISO 10303-21 `.STEP` file."""
    import gmsh  # type: ignore

    if not boxes:
        raise ValueError("没有可导出的拓扑优化实体体素。")

    with occ_builder._OCC_BUILD_LOCK:
        we_init = not gmsh.isInitialized()
        if we_init:
            gmsh.initialize(interruptible=False)
        gmsh.option.setNumber("General.Terminal", 0)
        try:
            gmsh.model.add(f"topo_step_{uuid4().hex[:8]}")
            tags = [(3, gmsh.model.occ.addBox(x, y, z, dx, dy, dz)) for (x, y, z, dx, dy, dz) in boxes]
            if len(tags) > 1:
                fused, _ = gmsh.model.occ.fuse([tags[0]], tags[1:], removeObject=True, removeTool=True)
                gmsh.model.occ.synchronize()
                out_vols = [t for d, t in fused if d == 3] or [t for _d, t in gmsh.model.getEntities(3)]
            else:
                gmsh.model.occ.synchronize()
                out_vols = [tags[0][1]]

            vol_mm3 = sum(float(gmsh.model.occ.getMass(3, t)) for t in out_vols)
            xmin, ymin, zmin, xmax, ymax, zmax = gmsh.model.getBoundingBox(-1, -1)
            step_path.parent.mkdir(parents=True, exist_ok=True)
            gmsh.write(str(step_path))
            return {
                "body_count": len(out_vols),
                "step_volume_mm3": round(vol_mm3, 3),
                "merged_box_count": len(boxes),
                "bounds": [round(v, 3) for v in (xmin, ymin, zmin, xmax, ymax, zmax)],
                "bbox_mm": [round(xmax - xmin, 3), round(ymax - ymin, 3), round(zmax - zmin, 3)],
            }
        finally:
            try:
                gmsh.model.remove()
            except Exception:
                pass
            if we_init:
                try:
                    gmsh.finalize()
                except Exception:
                    pass


# ---------------------------------------------------------------------------
# Fast Boundary-Surface + Crisp Feature-Edge WebGL Mesh Extraction
# ---------------------------------------------------------------------------

def _extract_voxel_surface_part(
    mask_3d: np.ndarray,
    full_solid_3d: np.ndarray,
    origin_mm: list[float],
    voxel_size_mm: list[float],
    *,
    part_id: str,
    part_name: str,
    color: list[float],
) -> dict[str, Any] | None:
    """Extract watertight outer triangles + crisp 90-deg silhouette edges for WebGL."""
    nx, ny, nz = mask_3d.shape
    if not np.any(mask_3d):
        return None
    hx, hy, hz = float(voxel_size_mm[0]), float(voxel_size_mm[1]), float(voxel_size_mm[2])
    ox, oy, oz = float(origin_mm[0]), float(origin_mm[1]), float(origin_mm[2])

    positions: list[float] = []
    normals: list[float] = []
    # Map edge key (sorted pair of quantized int node coords) -> set of face normal dirs
    edge_normals: dict[tuple[tuple[int, int, int], tuple[int, int, int]], set[int]] = {}

    # 6 outward faces: (dir_id, (dx,dy,dz), normal, 4 CCW corner offsets in grid coords)
    face_defs = (
        (0, (-1, 0, 0), (-1.0, 0.0, 0.0), ((0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0))),
        (1, (+1, 0, 0), (+1.0, 0.0, 0.0), ((1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1))),
        (2, (0, -1, 0), (0.0, -1.0, 0.0), ((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1))),
        (3, (0, +1, 0), (0.0, +1.0, 0.0), ((0, 1, 0), (0, 1, 1), (1, 1, 1), (1, 1, 0))),
        (4, (0, 0, -1), (0.0, 0.0, -1.0), ((0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0))),
        (5, (0, 0, +1), (0.0, 0.0, +1.0), ((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1))),
    )

    xs, ys, zs = np.where(mask_3d)
    for ix, iy, iz in zip(xs.tolist(), ys.tolist(), zs.tolist()):
        for fid, (dx, dy, dz), nrm, corners in face_defs:
            nx_, ny_, nz_ = ix + dx, iy + dy, iz + dz
            # Emit face if neighbor is outside `mask_3d` (and also show seam between passive & design)
            if 0 <= nx_ < nx and 0 <= ny_ < ny and 0 <= nz_ < nz and mask_3d[nx_, ny_, nz_]:
                continue
            pts_grid = [(ix + cx_, iy + cy_, iz + cz_) for (cx_, cy_, cz_) in corners]
            pts_world = [(ox + p[0] * hx, oy + p[1] * hy, oz + p[2] * hz) for p in pts_grid]
            # Two triangles: (0,1,2) and (0,2,3)
            for tri in ((0, 1, 2), (0, 2, 3)):
                for vi in tri:
                    positions.extend(pts_world[vi])
                    normals.extend(nrm)
            # Track edges on exterior faces for crisp sharp-edge rendering (no flat interior grid clutter!)
            if not (0 <= nx_ < nx and 0 <= ny_ < ny and 0 <= nz_ < nz and full_solid_3d[nx_, ny_, nz_]):
                for ei in range(4):
                    a, b = pts_grid[ei], pts_grid[(ei + 1) % 4]
                    ek = (a, b) if a < b else (b, a)
                    edge_normals.setdefault(ek, set()).add(fid)

    edges: list[float] = []
    for (a, b), fids in edge_normals.items():
        # Emit only sharp feature edges (where adjacent faces have different normals, or boundary)
        if len(fids) != 1:
            edges.extend([
                round(ox + a[0] * hx, 3), round(oy + a[1] * hy, 3), round(oz + a[2] * hz, 3),
                round(ox + b[0] * hx, 3), round(oy + b[1] * hy, 3), round(oz + b[2] * hz, 3),
            ])

    if not positions:
        return None
    pts_arr = np.asarray(positions, dtype=np.float64).reshape(-1, 3)
    bmin = np.min(pts_arr, axis=0)
    bmax = np.max(pts_arr, axis=0)
    return {
        "id": part_id,
        "name": part_name,
        "color": color,
        "positions": [round(v, 3) for v in positions],
        "normals": [round(v, 4) for v in normals],
        "edges": edges,
        "bounds": [round(float(bmin[0]), 3), round(float(bmin[1]), 3), round(float(bmin[2]), 3),
                   round(float(bmax[0]), 3), round(float(bmax[1]), 3), round(float(bmax[2]), 3)],
        "triangle_count": len(positions) // 9,
        "edge_segment_count": len(edges) // 6,
    }


def _domain_wireframe_edges(origin_mm: list[float], domain_mm: list[float]) -> list[float]:
    x0, y0, z0 = origin_mm
    x1, y1, z1 = x0 + domain_mm[0], y0 + domain_mm[1], z0 + domain_mm[2]
    corners = [
        (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
        (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
    ]
    segs = (
        (0, 1), (1, 2), (2, 3), (3, 0),
        (4, 5), (5, 6), (6, 7), (7, 4),
        (0, 4), (1, 5), (2, 6), (3, 7),
    )
    out: list[float] = []
    for a, b in segs:
        out.extend([round(v, 3) for v in corners[a]])
        out.extend([round(v, 3) for v in corners[b]])
    return out


# ---------------------------------------------------------------------------
# End-to-End 3D Topology Optimization + OpenCASCADE STEP + WebGL Mesh Pipeline
# ---------------------------------------------------------------------------

def run_topology_optimization_3d(
    *,
    preset: str | None = None,
    name: str | None = None,
    origin_mm: list[float] | None = None,
    domain_mm: list[float] | None = None,
    grid: list[int] | None = None,
    step_path: str | Path | None = None,
    material: str | None = None,
    E_mpa: float | None = None,
    nu: float | None = None,
    density_kg_m3: float | None = None,
    volume_fraction: float | None = None,
    penalty: float = 3.0,
    filter_radius_voxels: float = 1.5,
    max_iterations: int = 32,
    tol_change: float = 0.01,
    symmetry: str | None = None,
    supports: list[dict[str, Any]] | None = None,
    loads: list[dict[str, Any]] | None = None,
    passive_boxes: list[list[float]] | None = None,
    void_boxes: list[list[float]] | None = None,
    export_step: bool = True,
    include_voxel_fields: bool = False,
    out_dir: str | Path | None = None,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Run 3D SIMP topology optimization, fuse watertight OpenCASCADE `.STEP`, and emit `topo.mesh.json`."""
    res = solve_topology_optimization_3d(
        preset=preset,
        name=name,
        origin_mm=origin_mm,
        domain_mm=domain_mm,
        grid=grid,
        step_path=step_path,
        material=material,
        E_mpa=E_mpa,
        nu=nu,
        density_kg_m3=density_kg_m3,
        volume_fraction=volume_fraction,
        penalty=penalty,
        filter_radius_voxels=filter_radius_voxels,
        max_iterations=max_iterations,
        tol_change=tol_change,
        symmetry=symmetry,
        supports=supports,
        loads=loads,
        passive_boxes=passive_boxes,
        void_boxes=void_boxes,
    )

    solid_3d = res.pop("_solid_mask_3d")
    passive_3d = res.pop("_passive_mask_3d")
    design_3d = res.pop("_design_mask_3d")
    rho_3d = res.pop("_rho_3d")
    if include_voxel_fields:
        res["voxel_fields"] = {
            "design": design_3d.tolist(), "density": rho_3d.tolist(),
            "solid": solid_3d.tolist(), "passive": passive_3d.tolist(),
        }

    root = Path(project_root or PROJECT_ROOT).resolve()
    out_root = app_paths.get_output_root(root)
    topo_id = f"TOPO_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{uuid4().hex[:6]}"
    target_dir = Path(out_dir).resolve() if out_dir else (out_root / "occ_topology" / topo_id).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    slug = _safe_slug(res["name"], "AIMR_TopoOpt")

    # 1. Merge voxels to maximal boxes & export watertight STEP via OpenCASCADE
    boxes = merge_voxels_to_boxes(solid_3d, res["origin_mm"], res["voxel_size_mm"])
    step_out = target_dir / f"{slug}.step"
    step_meta: dict[str, Any] = {}
    if export_step and boxes:
        step_meta = _export_boxes_to_step_occ(boxes, step_out)

    # 2. Extract 2-part WebGL mesh (optimized load-bearing ribs + passive mounting interfaces)
    design_only_3d = solid_3d & (~passive_3d)
    mesh_parts: list[dict[str, Any]] = []
    p_opt = _extract_voxel_surface_part(
        design_only_3d,
        solid_3d,
        res["origin_mm"],
        res["voxel_size_mm"],
        part_id="topo_structure",
        part_name="拓扑优化承力骨架 (SIMP)",
        color=[0.14, 0.60, 0.88],
    )
    if p_opt:
        # Add subtle original design domain envelope edges onto primary structure for visual scale reference
        p_opt["edges"].extend(_domain_wireframe_edges(res["origin_mm"], res["domain_mm"]))
        p_opt["edge_segment_count"] = len(p_opt["edges"]) // 6
        mesh_parts.append(p_opt)

    p_pass = _extract_voxel_surface_part(
        passive_3d,
        solid_3d,
        res["origin_mm"],
        res["voxel_size_mm"],
        part_id="topo_passive",
        part_name="保形安装/载荷接口区 (Passive)",
        color=[0.90, 0.62, 0.16],
    )
    if p_pass:
        mesh_parts.append(p_pass)

    tot_tris = sum(p["triangle_count"] for p in mesh_parts)
    tot_edges = sum(p["edge_segment_count"] for p in mesh_parts)
    x0, y0, z0 = res["origin_mm"]
    dx, dy, dz = res["domain_mm"]
    domain_bounds = [round(x0, 3), round(y0, 3), round(z0, 3), round(x0 + dx, 3), round(y0 + dy, 3), round(z0 + dz, 3)]

    mesh_out = target_dir / f"{slug}.topo.mesh.json"
    topo_summary = {
        "topo_id": topo_id,
        "preset": res["preset"],
        "material": res["material"]["name"],
        "grid": res["grid"],
        "overall_status": res["overall_status"],
        "volume_fraction_target": res["volume_fraction_target"],
        "volume_fraction_actual": res["volume_fraction_actual"],
        "mass_reduction_pct": res["mass_reduction_pct"],
        "initial_mass_kg": res["initial_mass_kg"],
        "optimized_mass_kg": res["optimized_mass_kg"],
        "compliance_solid_nmm": res["compliance_solid_nmm"],
        "compliance_uniform_nmm": res["compliance_uniform_nmm"],
        "compliance_binary_nmm": res["compliance_binary_nmm"],
        "binary_max_disp_mm": res["binary_max_disp_mm"],
        "stiffness_efficiency_gain": res["stiffness_efficiency_gain"],
        "load_support_connected": res["load_support_connected"],
        "iterations": res["iterations"],
        "converged": res["converged"],
    }
    mesh_payload = {
        "assembly_name": res["name"],
        "topo_mode": True,
        "topo_summary": topo_summary,
        "bounds": domain_bounds,
        "bbox_mm": [round(dx, 3), round(dy, 3), round(dz, 3)],
        "triangle_count": tot_tris,
        "edge_segment_count": tot_edges,
        "overall_status": res["overall_status"],
        "interference_free": bool(res["load_support_connected"]),
        "parts": mesh_parts,
    }
    mesh_out.write_text(json.dumps(mesh_payload, ensure_ascii=False), encoding="utf-8")

    rel_step = step_out.relative_to(out_root).as_posix() if (step_out.is_file() and step_out.is_relative_to(out_root)) else ""
    res.update({
        "topo_id": topo_id,
        "built_at": _utc_now(),
        "merged_box_count": len(boxes),
        "step_body_count": step_meta.get("body_count", 0),
        "step_volume_mm3": step_meta.get("step_volume_mm3"),
        "bounds": domain_bounds,
        "bbox_mm": [round(dx, 3), round(dy, 3), round(dz, 3)],
        "step_path": str(step_out) if step_out.is_file() else "",
        "step": str(step_out) if step_out.is_file() else "",
        "relative_step_path": rel_step,
        "step_bytes": step_out.stat().st_size if step_out.is_file() else 0,
        "step_sha256": _sha256_file(step_out) if step_out.is_file() else "",
        "mesh_path": str(mesh_out),
        "mesh_json": str(mesh_out),
        "triangle_count": tot_tris,
        "edge_segment_count": tot_edges,
        "urls": {
            "step": f"/api/workbench/topology/{topo_id}/file/step" if step_out.is_file() else "",
            "mesh_json": f"/api/workbench/topology/{topo_id}/file/mesh",
        },
    })
    (target_dir / "topology_report.json").write_text(
        json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return res


def get_topology_opt_file(topo_id: str, kind: str, *, project_root: Path | None = None) -> Path:
    """Safely locate an output file (`step` / `mesh`) for a topology optimization `topo_id`."""
    tid = str(topo_id or "").strip()
    if not _TOPO_ID_RE.match(tid):
        raise ValueError(f"非法拓扑优化编号：{topo_id!r}")
    ext_map = {"step": "*.step", "mesh": "*.topo.mesh.json"}
    pat = ext_map.get(str(kind or "").lower())
    if not pat:
        raise ValueError(f"不支持的文件类型：{kind!r}（可选：step / mesh）")
    root = Path(project_root or PROJECT_ROOT).resolve()
    base = (app_paths.get_output_root(root) / "occ_topology").resolve()
    tdir = (base / tid).resolve()
    if not tdir.is_dir() or not tdir.is_relative_to(base):
        raise FileNotFoundError(f"未找到拓扑优化记录：{tid}")
    matches = sorted(tdir.glob(pat))
    if not matches:
        raise FileNotFoundError(f"拓扑优化记录 {tid} 中不存在 {kind} 文件")
    return matches[0]
