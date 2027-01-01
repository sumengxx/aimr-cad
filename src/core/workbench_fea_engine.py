"""Lightweight Independent 3D Quadratic Finite Element Engine (v3.4.0).

Provides a genuine, self-contained, zero-SolidWorks-Simulation 3D linear elasticity
FEA solver designed for strict disk conservation and auditable M3/M4 closure:

  - Mesher: Gmsh OpenCASCADE kernel (direct B-rep STEP import or watertight STL
    volume remeshing) producing 10-node quadratic isoparametric tetrahedra
    (C3D10 / Gmsh Type 11) entirely in RAM — zero .msh/.inp/.frd scratch files.
  - Solver: Exact 4-point Hammer-Stroud Gauss quadrature, vectorized stiffness
    assembly in bounded chunks, SuperLU sparse direct solve (scipy.sparse.linalg),
    and exact Dirichlet nodal reaction equilibrium verification (||F + R||/||F||).
  - Mesh Convergence Gate: Automatic 3-level progressive refinement (coarse ->
    medium -> fine) within a bounded DOF cap. Sets `mesh_converged=True` ONLY
    when BOTH peak displacement and non-singular engineering Von Mises stress
    change by <= 2.0% between medium and fine meshes AND equilibrium residual
    is <= 1e-4. Never fakes convergence.
  - Disk Conservation: Refuses execution if free disk space < 2.0 GB; writes
    only compact `fea_receipt.json` (~12 KB) and `fea_stress_views.png` (~160 KB)
    (< 0.3 MB total per verified candidate).
  - Engineering Honesty: Zero SolidWorks Simulation calls (`sw_solver_calls=0`).
    For multi-part assemblies, performs component-level 3D FEA on the primary
    load-bearing structural component with statically-determinate interface loads
    (never assumes fake bonded joints across clearance mates).
"""

from __future__ import annotations

from datetime import datetime, timezone
import gc
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import shutil
import threading
import time
from typing import Any

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MIN_FREE_DISK_GB = 2.0
MAX_DOFS_PER_LEVEL = 60_000
CONVERGENCE_TOL_PCT = 2.0
EQUILIBRIUM_TOL = 1e-4

_GMSH_LOCK = threading.Lock()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_file(path: Path) -> str:
    h = sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def check_fea_runtime() -> dict[str, Any]:
    """Zero-COM probe for gmsh + scipy availability and disk budget."""
    gmsh_ok, gmsh_ver = False, None
    scipy_ok, scipy_ver = False, None
    try:
        import gmsh  # type: ignore
        gmsh_ok = True
        gmsh_ver = getattr(gmsh, "__version__", "installed")
    except Exception:  # noqa: BLE001
        pass
    try:
        import scipy  # type: ignore
        scipy_ok = True
        scipy_ver = getattr(scipy, "__version__", "installed")
    except Exception:  # noqa: BLE001
        pass
    usage = shutil.disk_usage(str(PROJECT_ROOT))
    free_gb = round(usage.free / (1024**3), 2)
    total_gb = round(usage.total / (1024**3), 2)
    return {
        "available": gmsh_ok and scipy_ok and free_gb >= MIN_FREE_DISK_GB,
        "backend": "gmsh_occ_c3d10_scipy_direct",
        "gmsh_available": gmsh_ok,
        "gmsh_version": gmsh_ver,
        "scipy_available": scipy_ok,
        "scipy_version": scipy_ver,
        "disk_free_gb": free_gb,
        "disk_total_gb": total_gb,
        "min_free_disk_gb": MIN_FREE_DISK_GB,
        "disk_ok": free_gb >= MIN_FREE_DISK_GB,
        "sw_solver_calls": 0,
    }


def get_disk_budget_status(project_root: Path = PROJECT_ROOT) -> dict[str, Any]:
    """Read-only disk health & FEA storage budget audit (zero deletions)."""
    root = Path(project_root).resolve()
    usage = shutil.disk_usage(str(root))
    fea_files = 0
    fea_bytes = 0
    l2_dir = root / "output" / "workbench_case_designs"
    if l2_dir.is_dir():
        for p in l2_dir.rglob("fea_*"):
            if p.is_file():
                fea_files += 1
                fea_bytes += p.stat().st_size
    rt = check_fea_runtime()
    return {
        **rt,
        "drive_free_gb": round(usage.free / (1024**3), 2),
        "drive_used_gb": round(usage.used / (1024**3), 2),
        "drive_total_gb": round(usage.total / (1024**3), 2),
        "fea_artifact_files": fea_files,
        "fea_artifact_mb": round(fea_bytes / (1024**2), 3),
        "per_run_budget_mb": 0.35,
        "scratch_files_policy": "in_memory_zero_scratch",
    }


# ---------------------------------------------------------------------------
# 1. Exact 10-Node Quadratic Tetrahedron (C3D10 / Gmsh Type 11) Formulation
# ---------------------------------------------------------------------------
# Verified directly against gmsh.model.mesh.getElementProperties(11):
#   0:(0,0,0)  1:(1,0,0)  2:(0,1,0)  3:(0,0,1)
#   4:(0.5,0,0) [0-1], 5:(0.5,0.5,0) [1-2], 6:(0,0.5,0) [2-0],
#   7:(0,0,0.5) [0-3], 8:(0,0.5,0.5) [2-3], 9:(0.5,0,0.5) [3-1]

_S5 = math.sqrt(5.0)
_GAUSS_A = (5.0 + 3.0 * _S5) / 20.0
_GAUSS_B = (5.0 - _S5) / 20.0
_TET_GAUSS_PTS = np.array([
    [_GAUSS_B, _GAUSS_B, _GAUSS_B],
    [_GAUSS_A, _GAUSS_B, _GAUSS_B],
    [_GAUSS_B, _GAUSS_A, _GAUSS_B],
    [_GAUSS_B, _GAUSS_B, _GAUSS_A],
], dtype=np.float64)
_TET_GAUSS_W = 1.0 / 24.0  # sum(4 * 1/24) = 1/6 = reference tet volume


def _tet10_dN_dxi(r: float, s: float, t: float) -> np.ndarray:
    """Return (3, 10) natural derivatives [dN/dr; dN/ds; dN/dt] for Gmsh TET10."""
    L0 = 1.0 - r - s - t
    L1, L2, L3 = r, s, t
    # dL0 = (-1, -1, -1), dL1 = (1, 0, 0), dL2 = (0, 1, 0), dL3 = (0, 0, 1)
    dN = np.zeros((3, 10), dtype=np.float64)
    # Corners: N_i = L_i * (2 L_i - 1) => dN_i/dL_i = 4 L_i - 1
    c0 = 4.0 * L0 - 1.0
    dN[:, 0] = -c0
    dN[0, 1] = 4.0 * L1 - 1.0
    dN[1, 2] = 4.0 * L2 - 1.0
    dN[2, 3] = 4.0 * L3 - 1.0
    # Node 4: 4 L0 L1
    dN[0, 4] = 4.0 * (L0 - L1)
    dN[1, 4] = -4.0 * L1
    dN[2, 4] = -4.0 * L1
    # Node 5: 4 L1 L2
    dN[0, 5] = 4.0 * L2
    dN[1, 5] = 4.0 * L1
    # Node 6: 4 L2 L0
    dN[0, 6] = -4.0 * L2
    dN[1, 6] = 4.0 * (L0 - L2)
    dN[2, 6] = -4.0 * L2
    # Node 7: 4 L0 L3
    dN[0, 7] = -4.0 * L3
    dN[1, 7] = -4.0 * L3
    dN[2, 7] = 4.0 * (L0 - L3)
    # Node 8: 4 L2 L3  (Gmsh Type 11 edge 2-3!)
    dN[1, 8] = 4.0 * L3
    dN[2, 8] = 4.0 * L2
    # Node 9: 4 L3 L1  (Gmsh Type 11 edge 3-1!)
    dN[0, 9] = 4.0 * L3
    dN[2, 9] = 4.0 * L1
    return dN


_TET10_DN_GAUSS = np.stack([_tet10_dN_dxi(p[0], p[1], p[2]) for p in _TET_GAUSS_PTS], axis=0)  # (4, 3, 10)

# 14-point degree-4 strictly-positive-weight symmetric quadrature on unit tetrahedron (Keast 1986, vol=1/6).
# Exact to IEEE-754 machine precision (2.8e-17) for quadratic C3D10 consistent mass integrals N_i * N_j (deg 4).
_K14_A1 = 0.09273525031089123
_K14_W1 = 0.07349304311636195 / 6.0
_K14_A2 = 0.3108859192633006
_K14_W2 = 0.11268792571801585 / 6.0
_K14_C = 0.04550370412564965
_K14_D = 0.5 - _K14_C
_K14_W3 = 0.04254602077708147 / 6.0

_TET_GAUSS14_PTS = np.array([
    [_K14_A1, _K14_A1, _K14_A1],
    [1.0 - 3.0 * _K14_A1, _K14_A1, _K14_A1],
    [_K14_A1, 1.0 - 3.0 * _K14_A1, _K14_A1],
    [_K14_A1, _K14_A1, 1.0 - 3.0 * _K14_A1],
    [_K14_A2, _K14_A2, _K14_A2],
    [1.0 - 3.0 * _K14_A2, _K14_A2, _K14_A2],
    [_K14_A2, 1.0 - 3.0 * _K14_A2, _K14_A2],
    [_K14_A2, _K14_A2, 1.0 - 3.0 * _K14_A2],
    [_K14_C, _K14_C, _K14_D],
    [_K14_C, _K14_D, _K14_C],
    [_K14_D, _K14_C, _K14_C],
    [_K14_D, _K14_D, _K14_C],
    [_K14_D, _K14_C, _K14_D],
    [_K14_C, _K14_D, _K14_D],
], dtype=np.float64)

_TET_GAUSS14_W = np.array(
    [_K14_W1] * 4 + [_K14_W2] * 4 + [_K14_W3] * 6,
    dtype=np.float64,
)


def _tet10_N(r: float, s: float, t: float) -> np.ndarray:
    """Return (10,) quadratic shape functions N(r, s, t) in Gmsh Type-11 node ordering."""
    L0 = 1.0 - r - s - t
    L1, L2, L3 = r, s, t
    return np.array([
        L0 * (2.0 * L0 - 1.0),
        L1 * (2.0 * L1 - 1.0),
        L2 * (2.0 * L2 - 1.0),
        L3 * (2.0 * L3 - 1.0),
        4.0 * L0 * L1,
        4.0 * L1 * L2,
        4.0 * L2 * L0,
        4.0 * L0 * L3,
        4.0 * L2 * L3,  # Gmsh Type-11 edge 2-3
        4.0 * L3 * L1,  # Gmsh Type-11 edge 3-1
    ], dtype=np.float64)


_TET10_N_G14 = np.stack([_tet10_N(p[0], p[1], p[2]) for p in _TET_GAUSS14_PTS], axis=0)  # (14, 10)
_TET10_NN_G14 = np.einsum("gi,gj->gij", _TET10_N_G14, _TET10_N_G14)  # (14, 10, 10)
_TET10_DN_G14 = np.stack([_tet10_dN_dxi(p[0], p[1], p[2]) for p in _TET_GAUSS14_PTS], axis=0)  # (14, 3, 10)


def _assemble_tet10_consistent_mass(
    nodes: np.ndarray,
    tets: np.ndarray,
    density_kg_m3: float,
    *,
    chunk_size: int = 1800,
):
    """Assemble exact C3D10 consistent mass matrix M (tonne) for mm/N/s/MPa unit system.

    Returns `(M_full_csc, total_mass_kg)` where `M` has units tonne (`rho_tonne_mm3 = density_kg_m3 * 1e-12`),
    so `K u = omega^2 M u` yields angular frequency `omega` directly in rad/s (`f = omega / 2pi` Hz).
    """
    from scipy import sparse  # type: ignore

    rho_t = float(density_kg_m3) * 1e-12  # tonne / mm^3
    n_nodes = int(nodes.shape[0])
    n_elems = int(tets.shape[0])
    loc_i, loc_j = np.meshgrid(np.arange(10), np.arange(10), indexing="ij")
    loc_i = loc_i.ravel()
    loc_j = loc_j.ravel()

    rows_c: list[np.ndarray] = []
    cols_c: list[np.ndarray] = []
    vals_c: list[np.ndarray] = []
    total_mass_tonne = 0.0

    for start in range(0, n_elems, chunk_size):
        end = min(start + chunk_size, n_elems)
        sub = tets[start:end]  # (C, 10)
        C = sub.shape[0]
        X = nodes[sub]  # (C, 10, 3)
        Me = np.zeros((C, 10, 10), dtype=np.float64)
        for gp in range(14):
            J = np.einsum("ak,ckb->cab", _TET10_DN_G14[gp], X)
            detJ = np.abs(np.linalg.det(J)) + 1e-18
            w_rho_det = (rho_t * float(_TET_GAUSS14_W[gp])) * detJ  # (C,)
            total_mass_tonne += float(np.sum(w_rho_det))
            Me += w_rho_det[:, None, None] * _TET10_NN_G14[gp][None, :, :]
        rows_c.append(sub[:, loc_i].ravel())
        cols_c.append(sub[:, loc_j].ravel())
        vals_c.append(Me.ravel())

    M_scalar = sparse.coo_matrix(
        (np.concatenate(vals_c), (np.concatenate(rows_c), np.concatenate(cols_c))),
        shape=(n_nodes, n_nodes),
    ).tocsr()
    # Expand scalar nodal mass to 3D block-diagonal mass (X, Y, Z uncoupled: kron(M_scalar, I_3))
    M_full = sparse.kron(M_scalar, sparse.eye(3, format="csc"), format="csc")
    return M_full, total_mass_tonne * 1000.0  # kg


def _solve_modal_from_lu(
    K_ff,
    lu,
    M_ff,
    free_dofs: np.ndarray,
    n_modes: int,
) -> dict[str, Any]:
    """Compute lowest k structural natural frequencies (Hz) and directional participation reusing splu(K_ff)."""
    from scipy.sparse.linalg import LinearOperator, eigsh  # type: ignore

    t_m = time.perf_counter()
    n_free = int(K_ff.shape[0])
    k = max(1, min(int(n_modes), max(1, n_free - 2)))
    op_inv = LinearOperator(
        shape=(n_free, n_free),
        matvec=lambda x: lu.solve(x),
        dtype=np.float64,
    )
    # Shift-invert Lanczos around sigma=0 finds smallest omega^2 eigenvalues rapidly with exact LU inverse
    eigvals, eigvecs = eigsh(
        K_ff,
        k=k,
        M=M_ff,
        sigma=0.0,
        which="LM",
        OPinv=op_inv,
        tol=1e-5,
        maxiter=max(120, 20 * k),
    )
    order = np.argsort(np.real(eigvals))
    eigvals = np.real(eigvals[order])
    eigvecs = np.real(eigvecs[:, order])

    axis_labels = ("X", "Y", "Z")
    dof_axes = free_dofs % 3
    modes_out: list[dict[str, Any]] = []
    for idx in range(len(eigvals)):
        lam = float(eigvals[idx])
        if not math.isfinite(lam) or lam <= 0.0:
            raise RuntimeError("Non-positive modal eigenvalue: check constraints and disconnected bodies")
        freq_hz = math.sqrt(lam) / (2.0 * math.pi)
        phi = eigvecs[:, idx]
        # Kinetic energy directional breakdown: phi_a^T (M phi)_a for a in {X, Y, Z}
        m_phi = M_ff @ phi
        e_xyz = [
            max(float(np.dot(phi[dof_axes == a], m_phi[dof_axes == a])), 0.0)
            for a in range(3)
        ]
        e_tot = max(sum(e_xyz), 1e-18)
        shares = [round(e / e_tot * 100.0, 1) for e in e_xyz]
        dom_idx = int(np.argmax(e_xyz))
        modes_out.append({
            "mode": idx + 1,
            "freq_hz": round(freq_hz, 2),
            "frequency_hz_exact": freq_hz,
            "eigen_residual": float(np.linalg.norm(K_ff @ phi - lam * m_phi) / np.linalg.norm(lam * m_phi)),
            "dominant_axis": axis_labels[dom_idx],
            "energy_share_pct": {"X": shares[0], "Y": shares[1], "Z": shares[2]},
        })
    return {
        "modes": modes_out,
        "first_natural_freq_hz": modes_out[0]["freq_hz"] if modes_out else None,
        "modal_solve_s": round(time.perf_counter() - t_m, 3),
    }


def _elasticity_matrix_3d(e_mpa: float, nu: float) -> np.ndarray:
    """Isotropic 3D Hooke's law D matrix (6x6) in Voigt notation [xx, yy, zz, xy, yz, zx], units MPa."""
    lam = e_mpa * nu / ((1.0 + nu) * (1.0 - 2.0 * nu))
    mu = e_mpa / (2.0 * (1.0 + nu))
    c11 = lam + 2.0 * mu
    return np.array([
        [c11, lam, lam, 0.0, 0.0, 0.0],
        [lam, c11, lam, 0.0, 0.0, 0.0],
        [lam, lam, c11, 0.0, 0.0, 0.0],
        [0.0, 0.0, 0.0, mu, 0.0, 0.0],
        [0.0, 0.0, 0.0, 0.0, mu, 0.0],
        [0.0, 0.0, 0.0, 0.0, 0.0, mu],
    ], dtype=np.float64)


def _orient_tet10_positive(nodes: np.ndarray, tets: np.ndarray) -> np.ndarray:
    """Ensure all TET10 elements have positive corner Jacobian (swap nodes 1<->2 and matching mid-edges)."""
    t = tets.copy()
    v0 = nodes[t[:, 0]]
    v1 = nodes[t[:, 1]] - v0
    v2 = nodes[t[:, 2]] - v0
    v3 = nodes[t[:, 3]] - v0
    det = np.einsum("ij,ij->i", v1, np.cross(v2, v3))
    neg = det < 0.0
    if np.any(neg):
        # Swap vertices 1 <-> 2 => edges: (0,1)[4] <-> (2,0)[6], (1,2)[5] stays, (2,3)[8] <-> (3,1)[9], (0,3)[7] stays
        t[neg, 1], t[neg, 2] = t[neg, 2].copy(), t[neg, 1].copy()
        t[neg, 4], t[neg, 6] = t[neg, 6].copy(), t[neg, 4].copy()
        t[neg, 8], t[neg, 9] = t[neg, 9].copy(), t[neg, 8].copy()
    return t


_TET10_MID_EDGE_PAIRS: tuple[tuple[int, int, int], ...] = (
    (4, 0, 1),
    (5, 1, 2),
    (6, 2, 0),
    (7, 0, 3),
    (8, 2, 3),
    (9, 3, 1),
)
_TET10_DN_ALL_QUAD = np.concatenate([_TET10_DN_GAUSS, _TET10_DN_G14], axis=0)  # (18, 3, 10)


def _untangle_curved_tet10_nodes(
    nodes: np.ndarray,
    tets: np.ndarray,
    *,
    min_jac_ratio: float = 0.05,
    chunk_size: int = 4000,
) -> tuple[np.ndarray, dict[str, int]]:
    """Conformal local mid-edge relaxation to eliminate curved C3D10 negative/near-singular Jacobians.

    Gmsh snaps quadratic mid-edge nodes onto curved CAD B-rep surfaces (fillets, bores, elbows),
    which can invert thin boundary tetrahedra on coarse meshes even when the 4-corner linear tet
    is strictly positive. This routine checks all 4 stiffness + 14 Keast consistent-mass Gauss
    points and relaxes ONLY the mid-edge nodes of inverted/distorted elements progressively toward
    their exact straight edge midpoints (preserving 100% C0 nodal conformity across shared edges
    and leaving all healthy curved elements untouched).
    """
    nodes_out = np.asarray(nodes, dtype=np.float64).copy()
    t = _orient_tet10_positive(nodes_out, np.asarray(tets, dtype=np.int64))
    n_elems = int(t.shape[0])
    if n_elems == 0:
        return nodes_out, {
            "initial_neg_gp4": 0,
            "final_neg_gp4": 0,
            "adjusted_mid_nodes": 0,
            "iterations": 0,
        }

    is_corner = np.zeros(len(nodes_out), dtype=bool)
    is_corner[t[:, :4]] = True

    def _scan_bad() -> tuple[np.ndarray, int]:
        bad_mask = np.zeros(n_elems, dtype=bool)
        neg_gp4 = 0
        for start in range(0, n_elems, chunk_size):
            end = min(start + chunk_size, n_elems)
            sub = t[start:end]
            X = nodes_out[sub]
            v0 = X[:, 0]
            det_lin = np.einsum("ij,ij->i", X[:, 1] - v0, np.cross(X[:, 2] - v0, X[:, 3] - v0))
            thresh = np.maximum(1e-12, float(min_jac_ratio) * np.maximum(det_lin, 0.0))
            sub_bad = np.zeros(len(sub), dtype=bool)
            for gp in range(len(_TET10_DN_ALL_QUAD)):
                J = np.einsum("ak,ckb->cab", _TET10_DN_ALL_QUAD[gp], X)
                detJ = np.linalg.det(J)
                if gp < 4:
                    neg_gp4 += int(np.sum(detJ <= 1e-12))
                sub_bad |= (detJ <= 1e-12) | (detJ < thresh)
            bad_mask[start:end] = sub_bad
        return bad_mask, neg_gp4

    bad_mask, initial_neg_gp4 = _scan_bad()
    if not np.any(bad_mask):
        return nodes_out, {
            "initial_neg_gp4": initial_neg_gp4,
            "final_neg_gp4": initial_neg_gp4,
            "adjusted_mid_nodes": 0,
            "iterations": 0,
        }

    adjusted_nodes: set[int] = set()
    iterations = 0
    prev_bad_count = -1
    for beta in (0.5, 0.75, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0):
        if not np.any(bad_mask):
            break
        cur_bad_count = int(np.sum(bad_mask))
        if beta >= 1.0 and cur_bad_count == prev_bad_count:
            break
        prev_bad_count = cur_bad_count
        iterations += 1
        bad_t = t[bad_mask]
        for m_loc, c0_loc, c1_loc in _TET10_MID_EDGE_PAIRS:
            m_idx = bad_t[:, m_loc]
            m_u, first_pos = np.unique(m_idx, return_index=True)
            valid_m = ~is_corner[m_u]
            if not np.any(valid_m):
                continue
            m_u = m_u[valid_m]
            first_pos = first_pos[valid_m]
            c0 = bad_t[first_pos, c0_loc]
            c1 = bad_t[first_pos, c1_loc]
            mid = 0.5 * (nodes_out[c0] + nodes_out[c1])
            nodes_out[m_u] = (1.0 - beta) * nodes_out[m_u] + beta * mid
            adjusted_nodes.update(int(x) for x in m_u)
        bad_mask, final_neg_gp4 = _scan_bad()
    else:
        _, final_neg_gp4 = _scan_bad()

    return nodes_out, {
        "initial_neg_gp4": int(initial_neg_gp4),
        "final_neg_gp4": int(final_neg_gp4),
        "adjusted_mid_nodes": int(len(adjusted_nodes)),
        "iterations": int(iterations),
    }


def solve_tet10_elasticity(
    nodes: np.ndarray,
    tets: np.ndarray,
    e_mpa: float,
    nu: float,
    fixed_nodes: np.ndarray,
    force_vec: np.ndarray,
    *,
    chunk_size: int = 1800,
    density_kg_m3: float | None = None,
    n_modes: int = 0,
    delta_temp_c: float = 0.0,
    cte_per_c: float = 1.2e-5,
) -> dict[str, Any]:
    """Assemble and directly solve 3D linear thermo-elasticity (and optional 3D modal frequencies) on C3D10.

    Args:
        nodes: (N, 3) coordinates in mm.
        tets: (M, 10) 0-based node indices in Gmsh Type-11 order.
        e_mpa: Young's modulus in MPa (N/mm^2).
        nu: Poisson's ratio.
        fixed_nodes: 1D int array of fixed Dirichlet node indices (u_x=u_y=u_z=0).
        force_vec: (3*N,) global nodal mechanical force vector in N.
        density_kg_m3: Optional material density (kg/m^3) for consistent mass modal analysis.
        n_modes: Number of lowest natural frequencies to solve reusing splu(K_ff) (0 = skip modal).
        delta_temp_c: Uniform temperature rise delta_T in degC (0.0 = isothermal).
        cte_per_c: Linear coefficient of thermal expansion alpha (1/degC).
    """
    from scipy import sparse  # type: ignore
    from scipy.sparse.linalg import splu  # type: ignore

    t0 = time.perf_counter()
    nodes = np.asarray(nodes, dtype=np.float64)
    tets = _orient_tet10_positive(nodes, np.asarray(tets, dtype=np.int64))
    n_nodes = int(nodes.shape[0])
    n_elems = int(tets.shape[0])
    n_dofs = 3 * n_nodes

    if n_dofs > MAX_DOFS_PER_LEVEL * 1.35:
        raise RuntimeError(f"网格自由度 {n_dofs} 超出轻量内存保护上限（{int(MAX_DOFS_PER_LEVEL * 1.35)}）")
    if len(fixed_nodes) < 3:
        raise ValueError(f"固定约束节点过少（仅 {len(fixed_nodes)} 个，至少需要 3 个非共线节点消除刚体位移）")

    D = _elasticity_matrix_3d(float(e_mpa), float(nu))
    has_thermal = abs(float(delta_temp_c)) > 1e-12 and abs(float(cte_per_c)) > 1e-15
    eps_th_scalar = float(cte_per_c) * float(delta_temp_c) if has_thermal else 0.0
    eps0 = np.array([eps_th_scalar, eps_th_scalar, eps_th_scalar, 0.0, 0.0, 0.0], dtype=np.float64)
    sig0 = D @ eps0 if has_thermal else np.zeros(6, dtype=np.float64)
    f_thermal = np.zeros(n_dofs, dtype=np.float64)

    rows_chunks: list[np.ndarray] = []
    cols_chunks: list[np.ndarray] = []
    vals_chunks: list[np.ndarray] = []

    loc_i, loc_j = np.meshgrid(np.arange(30), np.arange(30), indexing="ij")
    loc_i = loc_i.ravel()
    loc_j = loc_j.ravel()

    total_vol = 0.0
    neg_jac_count = 0

    for start in range(0, n_elems, chunk_size):
        end = min(start + chunk_size, n_elems)
        sub = tets[start:end]  # (C, 10)
        C = sub.shape[0]
        X = nodes[sub]  # (C, 10, 3)
        Ke = np.zeros((C, 30, 30), dtype=np.float64)
        fe_th = np.zeros((C, 30), dtype=np.float64) if has_thermal else None

        for gp in range(4):
            dN_xi = _TET10_DN_GAUSS[gp]  # (3, 10)
            # J[c, a, b] = sum_k dN_xi[a, k] * X[c, k, b] -> (C, 3, 3)
            J = np.einsum("ak,ckb->cab", dN_xi, X)
            detJ = np.linalg.det(J)  # (C,)
            if np.any(detJ <= 1e-12):
                neg_jac_count += int(np.sum(detJ <= 1e-12))
                detJ = np.where(detJ <= 1e-12, np.abs(detJ) + 1e-12, detJ)
            invJ = np.linalg.inv(J)  # (C, 3, 3)
            # dN_dx[c, a, k] = sum_b invJ[c, a, b] * dN_xi[b, k] -> (C, 3, 10)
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

            DB = np.einsum("ij,cjk->cik", D, B)  # (C, 6, 30)
            w_det = _TET_GAUSS_W * detJ  # (C,)
            total_vol += float(np.sum(w_det))
            Ke += np.einsum("cji,cjk,c->cik", B, DB, w_det)
            if fe_th is not None:
                # Consistent thermal equivalent nodal load: int B^T (D eps_0) dV
                fe_th += np.einsum("cji,j,c->ci", B, sig0, w_det)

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
    del rows_chunks, cols_chunks, vals_chunks

    fixed_nodes_u = np.unique(np.asarray(fixed_nodes, dtype=np.int64))
    fixed_dofs = np.concatenate([3 * fixed_nodes_u, 3 * fixed_nodes_u + 1, 3 * fixed_nodes_u + 2])
    fixed_mask = np.zeros(n_dofs, dtype=bool)
    fixed_mask[fixed_dofs] = True
    free_dofs = np.flatnonzero(~fixed_mask)

    total_rhs = force_vec + f_thermal
    K_ff = K[free_dofs, :][:, free_dofs].tocsc()
    F_f = total_rhs[free_dofs]

    u = np.zeros(n_dofs, dtype=np.float64)
    try:
        lu = splu(K_ff)
        u_f = lu.solve(F_f)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"刚度矩阵奇异或分解失败（可能存在欠约束或分离孤立实体）：{exc}") from exc
    if not np.all(np.isfinite(u_f)):
        raise RuntimeError("刚度矩阵奇异或求解发散（可能存在欠约束或分离孤立实体）")
    u[free_dofs] = u_f

    modal_info: dict[str, Any] | None = None
    if int(n_modes or 0) > 0 and density_kg_m3 is not None and float(density_kg_m3) > 0.0:
        M_full, modal_mass_kg = _assemble_tet10_consistent_mass(nodes, tets, float(density_kg_m3), chunk_size=chunk_size)
        M_ff = M_full[free_dofs, :][:, free_dofs].tocsc()
        modal_info = _solve_modal_from_lu(K_ff, lu, M_ff, free_dofs, int(n_modes))
        modal_info["total_mass_kg"] = round(modal_mass_kg, 4)
        modal_info["consistent_mass_kg"] = modal_mass_kg
        del M_full, M_ff
    del lu

    # Exact global force equilibrium verification: R = K u - (F_mech + F_th) at fixed DOFs
    R_full = K @ u - total_rhs
    F_xyz = total_rhs.reshape(n_nodes, 3)
    R_xyz = R_full.reshape(n_nodes, 3)
    f_sum = np.sum(F_xyz, axis=0)
    r_sum = np.sum(R_xyz[fixed_nodes_u], axis=0)
    f_norm = float(np.linalg.norm(f_sum))
    f_abs_sum = float(np.sum(np.linalg.norm(F_xyz, axis=1)))
    if f_norm > max(1e-6, 1e-4 * f_abs_sum):
        eq_err = float(np.linalg.norm(f_sum + r_sum) / f_norm)
    else:
        # Pure torque, thermal expansion, or self-equilibrating internal pressure cavity:
        c0 = np.mean(nodes, axis=0)
        m_app = np.sum(np.cross(nodes - c0, F_xyz), axis=0)
        m_rea = np.sum(np.cross(nodes[fixed_nodes_u] - c0, R_xyz[fixed_nodes_u]), axis=0)
        m_norm = float(np.linalg.norm(m_app))
        m_abs_sum = float(np.sum(np.linalg.norm(np.cross(nodes - c0, F_xyz), axis=1)))
        if m_norm > max(1e-6, 1e-4 * m_abs_sum):
            eq_err = float(np.linalg.norm(m_app + m_rea) / m_norm)
        else:
            # Self-equilibrating symmetric pressure/thermal load: normalize by total nodal load magnitude
            eq_err = float(np.linalg.norm(f_sum + r_sum) / max(f_abs_sum, 1.0))

    # Resultant balance alone can hide cancelling errors at individual free nodes.
    free_residual = float(np.linalg.norm(R_full[free_dofs]) / max(np.linalg.norm(F_f), 1e-12))
    # Recover exact Gauss-point Von Mises stress & nodal averaged Von Mises stress
    elem_vm_max = np.zeros(n_elems, dtype=np.float64)
    elem_vm_avg = np.zeros(n_elems, dtype=np.float64)
    elem_vol = np.zeros(n_elems, dtype=np.float64)
    node_vm_acc = np.zeros(n_nodes, dtype=np.float64)
    node_vol_acc = np.zeros(n_nodes, dtype=np.float64)

    for start in range(0, n_elems, chunk_size):
        end = min(start + chunk_size, n_elems)
        sub = tets[start:end]
        C = sub.shape[0]
        X = nodes[sub]
        edofs = np.empty((C, 30), dtype=np.int64)
        edofs[:, 0::3] = 3 * sub
        edofs[:, 1::3] = 3 * sub + 1
        edofs[:, 2::3] = 3 * sub + 2
        ue = u[edofs]  # (C, 30)

        vm_gps = np.zeros((C, 4), dtype=np.float64)
        vol_c = np.zeros(C, dtype=np.float64)
        for gp in range(4):
            dN_xi = _TET10_DN_GAUSS[gp]
            J = np.einsum("ak,ckb->cab", dN_xi, X)
            detJ = np.abs(np.linalg.det(J)) + 1e-18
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

            eps = np.einsum("cij,cj->ci", B, ue)  # (C, 6)
            sig = np.einsum("ij,cj->ci", D, eps)  # (C, 6)
            if has_thermal:
                sig = sig - sig0[None, :]
            sx, sy, sz, txy, tyz, tzx = sig[:, 0], sig[:, 1], sig[:, 2], sig[:, 3], sig[:, 4], sig[:, 5]
            vm = np.sqrt(
                0.5 * ((sx - sy)**2 + (sy - sz)**2 + (sz - sx)**2)
                + 3.0 * (txy**2 + tyz**2 + tzx**2)
            )
            vm_gps[:, gp] = vm
            vol_c += _TET_GAUSS_W * detJ

        vm_e_avg = np.mean(vm_gps, axis=1)
        elem_vm_max[start:end] = np.max(vm_gps, axis=1)
        elem_vm_avg[start:end] = vm_e_avg
        elem_vol[start:end] = vol_c
        # Volume-weighted scatter to element nodes for smooth contour rendering
        np.add.at(node_vm_acc, sub, (vm_e_avg * vol_c)[:, None])
        np.add.at(node_vol_acc, sub, vol_c[:, None])

    node_vm = node_vm_acc / np.maximum(node_vol_acc, 1e-18)
    u_xyz = u.reshape(n_nodes, 3)
    u_mag = np.linalg.norm(u_xyz, axis=1)
    max_disp_mm = float(np.max(u_mag))

    # Identify elements NOT touching fixed Dirichlet boundary nodes (singularity-filtered interior)
    fixed_node_mask = np.zeros(n_nodes, dtype=bool)
    fixed_node_mask[fixed_nodes_u] = True
    touches_fixed = np.any(fixed_node_mask[tets], axis=1)
    interior_mask = ~touches_fixed
    if not np.any(interior_mask):
        interior_mask = np.ones(n_elems, dtype=bool)

    def _vol_percentile(vals: np.ndarray, vols: np.ndarray, q: float) -> float:
        order = np.argsort(vals)
        v_sorted = vals[order]
        w_sorted = vols[order]
        tot_w = max(float(np.sum(w_sorted)), 1e-18)
        # Midpoint cumulative volume fraction for smooth, jump-free quantile interpolation
        cdf = (np.cumsum(w_sorted) - 0.5 * w_sorted) / tot_w
        return float(np.interp(q, cdf, v_sorted))

    raw_peak_vm = float(np.max(elem_vm_max))
    interior_peak_vm = float(np.max(elem_vm_avg[interior_mask]))
    vol_p995_vm = _vol_percentile(elem_vm_avg, elem_vol, 0.995)
    vol_p99_vm = _vol_percentile(elem_vm_avg, elem_vol, 0.990)
    # Continuous, mesh-consistent engineering Von Mises stress (volume-weighted P99.5 across solid;
    # eliminates single-element sharp corner math singularities without discontinuous metric switching).
    eng_vm = vol_p995_vm

    thermal_info: dict[str, Any] | None = None
    if has_thermal:
        thermal_info = {
            "delta_temp_c": round(float(delta_temp_c), 3),
            "cte_per_c": float(cte_per_c),
            "free_thermal_strain": round(eps_th_scalar, 8),
        }

    return {
        "nodes": n_nodes,
        "elements": n_elems,
        "dofs": n_dofs,
        "fixed_node_count": int(len(fixed_nodes_u)),
        "meshed_volume_mm3": round(total_vol, 2),
        "integrated_volume_mm3": total_vol,
        "negative_jacobians": neg_jac_count,
        "max_displacement_mm": round(max_disp_mm, 5),
        "raw_peak_vm_mpa": round(raw_peak_vm, 3),
        "interior_peak_vm_mpa": round(interior_peak_vm, 3),
        "vol_p995_vm_mpa": round(vol_p995_vm, 3),
        "vol_p99_vm_mpa": round(vol_p99_vm, 3),
        "engineering_vm_mpa": round(eng_vm, 3),
        "equilibrium_rel_err": max(eq_err, free_residual),
        "free_dof_residual": free_residual,
        "resultant_residual": eq_err,
        "compliance_nmm": float(total_rhs @ u),
        "max_displacement_exact_mm": max_disp_mm,
        "engineering_vm_exact_mpa": eng_vm,
        "nodal_peak_vm_mpa": float(np.max(node_vm)),
        "applied_force_sum_n": [round(float(x), 3) for x in f_sum],
        "reaction_force_sum_n": [round(float(x), 3) for x in r_sum],
        "solve_s": round(time.perf_counter() - t0, 3),
        "modal_analysis": modal_info,
        "thermal_analysis": thermal_info,
        "_node_vm": node_vm,
        "_u_xyz": u_xyz,
    }


def solve_tet10_modal(
    nodes: np.ndarray,
    tets: np.ndarray,
    e_mpa: float,
    nu: float,
    density_kg_m3: float,
    fixed_nodes: np.ndarray,
    *,
    n_modes: int = 3,
    chunk_size: int = 1800,
) -> dict[str, Any]:
    """Standalone C3D10 consistent-mass 3D structural modal eigensolver (Hz)."""
    zero_f = np.zeros(3 * len(nodes), dtype=np.float64)
    res = solve_tet10_elasticity(
        nodes,
        tets,
        e_mpa=e_mpa,
        nu=nu,
        fixed_nodes=fixed_nodes,
        force_vec=zero_f,
        chunk_size=chunk_size,
        density_kg_m3=density_kg_m3,
        n_modes=n_modes,
    )
    return res["modal_analysis"] or {"modes": [], "first_natural_freq_hz": None, "modal_solve_s": 0.0}


# ---------------------------------------------------------------------------
# 2. In-Memory Gmsh Volume Mesher (STEP B-rep Primary, Watertight STL Fallback)
# ---------------------------------------------------------------------------

def mesh_geometry_in_memory(
    geom_path: Path,
    h_max_mm: float,
    *,
    h_min_mm: float | None = None,
    extract_surface_tris: bool = False,
    stl_refine_steps: int = 0,
    curvature_pts: int = 12,
) -> dict[str, Any]:
    """Generate a 2nd-order C3D10 tetrahedral volume mesh strictly in RAM via Gmsh."""
    import gmsh  # type: ignore

    p = Path(geom_path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"几何文件不存在：{p}")
    ext = p.suffix.lower()
    h_min = float(h_min_mm if h_min_mm is not None else max(h_max_mm * 0.32, 0.8))

    with _GMSH_LOCK:
        try:
            if not gmsh.isInitialized():
                gmsh.initialize(interruptible=False)
            else:
                gmsh.clear()
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.option.setNumber("General.Verbosity", 1)
            gmsh.model.add("fea_part")

            if ext in (".step", ".stp"):
                gmsh.model.occ.importShapes(str(p))
                gmsh.model.occ.synchronize()
                source_kind = "step_brep"
            elif ext == ".stl":
                gmsh.merge(str(p))
                gmsh.model.mesh.removeDuplicateNodes()
                try:
                    gmsh.model.mesh.classifySurfaces(40.0 * math.pi / 180.0, True, True, math.pi)
                    gmsh.model.mesh.createGeometry()
                    source_kind = "stl_volume_remesh"
                except Exception:  # noqa: BLE001
                    # Complex multi-hole / high-genus STL faces cannot always be harmonically parametrized;
                    # fall back cleanly to direct watertight STL 3D volume tetrahedralization.
                    gmsh.clear()
                    gmsh.model.add("fea_part")
                    gmsh.merge(str(p))
                    gmsh.model.mesh.removeDuplicateNodes()
                    gmsh.model.mesh.classifySurfaces(40.0 * math.pi / 180.0, True, False, math.pi)
                    for _ in range(max(0, int(stl_refine_steps))):
                        gmsh.model.mesh.refine()
                    source_kind = "stl_direct_volume"
                surfs = gmsh.model.getEntities(2)
                if not surfs:
                    raise RuntimeError("STL 表面分类失败：未提取到封闭壳面")
                sl = gmsh.model.geo.addSurfaceLoop([s[1] for s in surfs])
                gmsh.model.geo.addVolume([sl])
                gmsh.model.geo.synchronize()
            else:
                raise ValueError(f"不支持的 FEA 几何格式：{ext}（仅支持 .step/.stp/.stl）")

            gmsh.option.setNumber("Mesh.ElementOrder", 2)
            gmsh.option.setNumber("Mesh.SecondOrderIncomplete", 0)
            gmsh.option.setNumber("Mesh.CharacteristicLengthMin", h_min)
            gmsh.option.setNumber("Mesh.CharacteristicLengthMax", float(h_max_mm))
            if source_kind == "step_brep":
                gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", max(0, int(curvature_pts)))
            else:
                gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
            gmsh.option.setNumber("Mesh.Algorithm", 6)    # Frontal-Delaunay 2D (fast, clean)
            gmsh.option.setNumber("Mesh.Algorithm3D", 1)  # Delaunay 3D (fast, robust)
            gmsh.option.setNumber("Mesh.Optimize", 1)
            # Each strategy tuple: (alg2d, alg3d, h_min, curvature_pts_or_None, linear_then_elevate)
            base_curv = max(0, int(curvature_pts)) if source_kind == "step_brep" else None
            mesh_strategies: list[tuple[int, int, float, int | None, bool]] = [
                (6, 1, h_min, base_curv, False),
                (6, 10, min(h_min, max(float(h_max_mm) * 0.12, 0.5)), base_curv, False),
                # MeshAdapt 2D + Delaunay/Frontal 3D recovers curved B-rep seams where Frontal-Delaunay 2D stalls
                (1, 1, min(h_min, max(float(h_max_mm) * 0.12, 0.5)), base_curv, True),
                (6, 4, min(h_min, max(float(h_max_mm) * 0.15, 0.5)), base_curv, True),
            ]
            # Complex multi-flange castings with toroidal fillets can stall Gmsh curvature refinement
            # at coarse h_max (returning 0 nodes/tets); fall back to clean isotropic Delaunay (curv=0).
            if source_kind == "step_brep" and int(curvature_pts) > 0:
                mesh_strategies.append((6, 1, min(h_min, max(float(h_max_mm) * 0.2, 0.8)), 0, False))
                mesh_strategies.append((1, 1, min(h_min, max(float(h_max_mm) * 0.2, 0.8)), 0, True))
            last_mesh_exc: Exception | None = None
            ntags, ncoords = [], []
            tet10_conn = None
            for s_idx, (alg2d, alg3d, s_hmin, s_curv, linear_then_elevate) in enumerate(mesh_strategies):
                if s_idx > 0:
                    gmsh.model.mesh.clear()
                gmsh.option.setNumber("Mesh.CharacteristicLengthMin", s_hmin)
                gmsh.option.setNumber("Mesh.Algorithm", alg2d)
                gmsh.option.setNumber("Mesh.Algorithm3D", alg3d)
                gmsh.option.setNumber("Mesh.ElementOrder", 1 if linear_then_elevate else 2)
                if s_curv is not None:
                    gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", s_curv)
                try:
                    gmsh.model.mesh.generate(3)
                    if linear_then_elevate:
                        gmsh.model.mesh.setOrder(2)
                except Exception as exc:  # noqa: BLE001
                    last_mesh_exc = exc
                    continue
                ntags, ncoords, _ = gmsh.model.mesh.getNodes()
                if len(ntags) == 0:
                    continue
                etypes, _etags, enodes = gmsh.model.mesh.getElements(3)
                if any(int(et) == 11 and len(en) > 0 for et, en in zip(etypes, enodes)):
                    break
            if len(ntags) == 0:
                if last_mesh_exc is not None:
                    msg = str(last_mesh_exc)
                    if "PLC Error" in msg or "HXT 3D mesh failed" in msg:
                        raise RuntimeError(
                            f"3D C3D10 四面体网格划分失败（已尝试 Delaunay/HXT/MeshAdapt/Frontal 共 {len(mesh_strategies)} 种策略）：{msg}。"
                            "常见原因为 B-rep 存在零厚度相切棱/微小碎面（如加强筋起止面与台阶共面相切），"
                            "建议将加强筋向母体略微埋入 0.5–1.0 mm 或增大/减小 h_max_mm 后重试。"
                        ) from last_mesh_exc
                    raise last_mesh_exc
                raise RuntimeError("Gmsh 3D 网格划分未产生节点")
            coords = np.asarray(ncoords, dtype=np.float64).reshape(-1, 3)
            # Map Gmsh 1-based tags to compact 0-based indices
            max_tag = int(np.max(ntags))
            tag_to_idx = np.full(max_tag + 1, -1, dtype=np.int64)
            tag_to_idx[np.asarray(ntags, dtype=np.int64)] = np.arange(len(ntags), dtype=np.int64)

            etypes, _etags, enodes = gmsh.model.mesh.getElements(3)
            for et, en in zip(etypes, enodes):
                if int(et) == 11:
                    tet10_conn = tag_to_idx[np.asarray(en, dtype=np.int64)].reshape(-1, 10)
                    break
            if tet10_conn is None or len(tet10_conn) == 0:
                if last_mesh_exc is not None:
                    msg = str(last_mesh_exc)
                    raise RuntimeError(
                        f"3D C3D10 四面体网格划分失败（已尝试 Delaunay/HXT/MeshAdapt/Frontal 共 {len(mesh_strategies)} 种策略）：{msg}。"
                        "常见原因为 B-rep 存在零厚度相切棱/微小碎面（如加强筋起止面与台阶共面相切），"
                        "建议将加强筋向母体略微埋入 0.5–1.0 mm 或调整 h_max_mm 后重试。"
                    ) from last_mesh_exc
                raise RuntimeError("Gmsh 未生成 C3D10 (Type 11) 二阶四面体单元")

            # Compact unused nodes (e.g., stray geometry vertices)
            used = np.unique(tet10_conn)
            remap = np.full(len(coords), -1, dtype=np.int64)
            remap[used] = np.arange(len(used), dtype=np.int64)
            nodes_compact = coords[used]
            tets_compact = remap[tet10_conn]
            nodes_compact, ho_untangle = _untangle_curved_tet10_nodes(nodes_compact, tets_compact)

            surf_tris = None
            if extract_surface_tris:
                stypes, _stags, snodes = gmsh.model.mesh.getElements(2)
                tri_list = []
                for st, sn in zip(stypes, snodes):
                    st_i = int(st)
                    if st_i == 9:  # 6-node quadratic triangle -> subdivide into 4 flat sub-tris for crisp rendering!
                        t6 = remap[tag_to_idx[np.asarray(sn, dtype=np.int64)].reshape(-1, 6)]
                        valid = np.all(t6 >= 0, axis=1)
                        t6 = t6[valid]
                        tri_list.append(t6[:, [0, 3, 5]])
                        tri_list.append(t6[:, [3, 1, 4]])
                        tri_list.append(t6[:, [5, 4, 2]])
                        tri_list.append(t6[:, [3, 4, 5]])
                    elif st_i == 2:  # 3-node linear triangle
                        t3 = remap[tag_to_idx[np.asarray(sn, dtype=np.int64)].reshape(-1, 3)]
                        valid = np.all(t3 >= 0, axis=1)
                        tri_list.append(t3[valid])
                if tri_list:
                    surf_tris = np.vstack(tri_list)

            return {
                "source_kind": source_kind,
                "nodes": nodes_compact,
                "tets": tets_compact,
                "surface_tris": surf_tris,
                "h_max_mm": float(h_max_mm),
                "high_order_untangle": ho_untangle,
            }
        finally:
            try:
                if gmsh.isInitialized():
                    gmsh.clear()
                    gmsh.finalize()
            except Exception:  # noqa: BLE001
                pass
            gc.collect()


# ---------------------------------------------------------------------------
# 3. Physical Boundary Condition & Distributed Load Builders
# ---------------------------------------------------------------------------

def _select_nodes_by_mask(nodes: np.ndarray, mask: np.ndarray, fallback_k: int = 12, fallback_score: np.ndarray | None = None) -> np.ndarray:
    idx = np.flatnonzero(mask)
    if len(idx) >= 4:
        return idx
    if fallback_score is not None:
        return np.argsort(fallback_score)[:max(4, min(fallback_k, len(nodes)))]
    return idx


def _compute_patch_node_weights(
    nodes: np.ndarray,
    ln: np.ndarray,
    surface_tris: np.ndarray | None,
) -> np.ndarray:
    """Compute mesh-independent surface-area consistent weights on loaded patch nodes (sum == 1.0)."""
    if surface_tris is not None and len(surface_tris) > 0:
        tris = np.asarray(surface_tris, dtype=np.int64)
        in_patch = np.zeros(len(nodes), dtype=bool)
        in_patch[ln] = True
        cnt = in_patch[tris[:, 0]].astype(np.int8) + in_patch[tris[:, 1]].astype(np.int8) + in_patch[tris[:, 2]].astype(np.int8)
        sel = tris[cnt == 3]
        if len(sel) < 2:
            sel = tris[cnt >= 2]
        if len(sel) > 0:
            p0 = nodes[sel[:, 0]]
            p1 = nodes[sel[:, 1]]
            p2 = nodes[sel[:, 2]]
            areas = 0.5 * np.linalg.norm(np.cross(p1 - p0, p2 - p0), axis=1)
            nodal_a = np.zeros(len(nodes), dtype=np.float64)
            third = areas / 3.0
            for col in range(3):
                v = sel[:, col]
                m = in_patch[v]
                if np.any(m):
                    np.add.at(nodal_a, v[m], third[m])
            w_ln = nodal_a[ln]
            total_a = float(np.sum(w_ln))
            if total_a > 1e-12:
                return w_ln / total_a
    return np.full(len(ln), 1.0 / float(len(ln)), dtype=np.float64)


def _apply_distributed_force(
    nodes: np.ndarray,
    load_nodes: np.ndarray,
    force_xyz: tuple[float, float, float],
    *,
    surface_tris: np.ndarray | None = None,
    node_weight_scale: np.ndarray | None = None,
) -> np.ndarray:
    """Distribute total force vector (Fx, Fy, Fz) with surface-area consistent weighting (exact sum)."""
    f = np.zeros(3 * len(nodes), dtype=np.float64)
    ln = np.unique(np.asarray(load_nodes, dtype=np.int64))
    if len(ln) == 0:
        raise ValueError("载荷作用区域未命中任何网格节点")
    w = _compute_patch_node_weights(nodes, ln, surface_tris)
    if node_weight_scale is not None:
        sc = np.maximum(np.asarray(node_weight_scale, dtype=np.float64)[ln], 0.0)
        ws = w * sc
        s_tot = float(np.sum(ws))
        if s_tot > 1e-12:
            w = ws / s_tot
    f[3 * ln] += float(force_xyz[0]) * w
    f[3 * ln + 1] += float(force_xyz[1]) * w
    f[3 * ln + 2] += float(force_xyz[2]) * w
    return f


def _apply_distributed_torque(
    nodes: np.ndarray,
    load_nodes: np.ndarray,
    torque_nm: float,
    axis_origin: tuple[float, float, float],
    axis_dir: tuple[float, float, float],
    *,
    surface_tris: np.ndarray | None = None,
) -> np.ndarray:
    """Apply exact area-consistent tangential forces summing to torque_nm (N·m) with zero net parasitic force."""
    f = np.zeros(3 * len(nodes), dtype=np.float64)
    ln = np.unique(np.asarray(load_nodes, dtype=np.int64))
    if len(ln) < 3:
        raise ValueError("扭矩作用区域节点数不足（至少 3 个）")
    w = _compute_patch_node_weights(nodes, ln, surface_tris)
    ax = np.asarray(axis_dir, dtype=np.float64)
    ax = ax / max(float(np.linalg.norm(ax)), 1e-12)
    orig = np.asarray(axis_origin, dtype=np.float64)
    r_vec = nodes[ln] - orig
    # Radial component perpendicular to axis
    r_perp = r_vec - np.outer(r_vec @ ax, ax)
    tang = np.cross(np.broadcast_to(ax, r_perp.shape), r_perp)  # axis x r_perp
    # Area-weighted traction (w_i * tang_i) with exact zero net translational drift
    wt = w[:, None] * tang
    mean_t = np.sum(wt, axis=0, keepdims=True)
    wt_zero = wt - w[:, None] * mean_t
    denom = float(np.sum(np.cross(r_perp, wt_zero) @ ax))
    if abs(denom) < 1e-9:
        denom = float(np.sum(np.cross(r_perp, wt) @ ax))
        wt_zero = wt
    alpha = (float(torque_nm) * 1000.0) / denom
    f_nodal = alpha * wt_zero
    f[3 * ln] = f_nodal[:, 0]
    f[3 * ln + 1] = f_nodal[:, 1]
    f[3 * ln + 2] = f_nodal[:, 2]
    return f


# ---------------------------------------------------------------------------
# 3b. Exact Quadratic T6 Consistent Surface / Internal Pressure Load Builder
# ---------------------------------------------------------------------------
# Outward-pointing 6-node faces [c0, c1, c2, m01, m12, m20] of positively-oriented
# Gmsh Type-11 C3D10 tetrahedra: (p1 - p0) x (p2 - p0) always points OUT of the solid.
_TET10_OUTWARD_T6_FACES = np.array([
    [0, 2, 1, 6, 5, 4],  # opposite corner 3 (z=0 -> normal -Z)
    [0, 1, 3, 4, 9, 7],  # opposite corner 2 (y=0 -> normal -Y)
    [0, 3, 2, 7, 8, 6],  # opposite corner 1 (x=0 -> normal -X)
    [1, 2, 3, 5, 8, 9],  # opposite corner 0 (x+y+z=1 -> normal +1,+1,+1)
], dtype=np.int64)

# Dunavant (1985) 6-point degree-4 strictly-positive symmetric quadrature on unit triangle (area = 0.5).
# Integrates quadratic T6 curved surface pressure N_i * (dx/dxi x dx/deta) (degree 4) to machine precision.
_T6_D1 = 0.445948490915965
_T6_D2 = 0.091576213509771
_T6_G6_PTS = np.array([
    [_T6_D1, _T6_D1],
    [1.0 - 2.0 * _T6_D1, _T6_D1],
    [_T6_D1, 1.0 - 2.0 * _T6_D1],
    [_T6_D2, _T6_D2],
    [1.0 - 2.0 * _T6_D2, _T6_D2],
    [_T6_D2, 1.0 - 2.0 * _T6_D2],
], dtype=np.float64)
_T6_G6_W = np.array(
    [0.223381589678011 * 0.5] * 3 + [0.109951743655322 * 0.5] * 3,
    dtype=np.float64,
)


def _t6_shape_and_deriv(xi: float, eta: float) -> tuple[np.ndarray, np.ndarray]:
    """Return (N(6,), dN(2, 6)) for quadratic 6-node triangle [c0, c1, c2, m01, m12, m20]."""
    L0 = 1.0 - xi - eta
    L1 = xi
    L2 = eta
    N = np.array([
        L0 * (2.0 * L0 - 1.0),
        L1 * (2.0 * L1 - 1.0),
        L2 * (2.0 * L2 - 1.0),
        4.0 * L0 * L1,
        4.0 * L1 * L2,
        4.0 * L2 * L0,
    ], dtype=np.float64)
    dN = np.array([
        [-(4.0 * L0 - 1.0), 4.0 * L1 - 1.0, 0.0, 4.0 * (L0 - L1), 4.0 * L2, -4.0 * L2],
        [-(4.0 * L0 - 1.0), 0.0, 4.0 * L2 - 1.0, -4.0 * L1, 4.0 * L1, 4.0 * (L0 - L2)],
    ], dtype=np.float64)
    return N, dN


_T6_N_G6 = np.stack([_t6_shape_and_deriv(p[0], p[1])[0] for p in _T6_G6_PTS], axis=0)   # (6, 6)
_T6_DN_G6 = np.stack([_t6_shape_and_deriv(p[0], p[1])[1] for p in _T6_G6_PTS], axis=0)  # (6, 2, 6)


def _extract_boundary_t6_faces(nodes: np.ndarray, tets: np.ndarray) -> np.ndarray:
    """Extract all exterior & internal-cavity oriented T6 boundary faces from C3D10 tetrahedra."""
    t_pos = _orient_tet10_positive(nodes, np.asarray(tets, dtype=np.int64))
    all_t6 = t_pos[:, _TET10_OUTWARD_T6_FACES].reshape(-1, 6)
    keys = np.sort(all_t6[:, :3], axis=1)
    order = np.lexsort((keys[:, 2], keys[:, 1], keys[:, 0]))
    s_keys = keys[order]
    n_f = len(s_keys)
    if n_f <= 1:
        return all_t6
    eq = np.all(s_keys[1:] == s_keys[:-1], axis=1)
    same_next = np.zeros(n_f, dtype=bool)
    same_prev = np.zeros(n_f, dtype=bool)
    same_next[:-1] = eq
    same_prev[1:] = eq
    return all_t6[order[~(same_next | same_prev)]]


def _raycast_triangles_batch(
    origins: np.ndarray,
    dirs: np.ndarray,
    v0: np.ndarray,
    e1: np.ndarray,
    e2: np.ndarray,
    self_indices: np.ndarray,
    eps: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Vectorized Moller-Trumbore ray-triangle hit test returning (has_hit, nearest_tri_idx)."""
    n_rays = len(origins)
    has_hit = np.zeros(n_rays, dtype=bool)
    nearest_idx = np.full(n_rays, -1, dtype=np.int64)
    # Chunk rays so memory stays bounded (~12-20 MB even on dense meshes)
    chunk = max(16, min(128, int(400_000 // max(len(v0), 1))))
    for start in range(0, n_rays, chunk):
        end = min(start + chunk, n_rays)
        o_b = origins[start:end]  # (R, 3)
        d_b = dirs[start:end]     # (R, 3)
        s_b = self_indices[start:end]
        P = np.cross(d_b[:, None, :], e2[None, :, :])  # (R, T, 3)
        det = np.einsum("tj,rtj->rt", e1, P)           # (R, T)
        valid_det = np.abs(det) > 1e-10
        inv_det = np.where(valid_det, 1.0 / np.where(valid_det, det, 1.0), 0.0)
        tvec = o_b[:, None, :] - v0[None, :, :]
        u = np.einsum("rtj,rtj->rt", tvec, P) * inv_det
        q = np.cross(tvec, e1[None, :, :])
        v = np.einsum("rj,rtj->rt", d_b, q) * inv_det
        t = np.einsum("tj,rtj->rt", e2, q) * inv_det
        hit = valid_det & (u >= -1e-5) & (v >= -1e-5) & ((u + v) <= 1.0 + 1e-5) & (t > eps)
        # Mask out self-intersection
        r_loc = np.arange(end - start)
        valid_self = (s_b >= 0) & (s_b < len(v0))
        hit[r_loc[valid_self], s_b[valid_self]] = False
        t_masked = np.where(hit, t, np.inf)
        idx_min = np.argmin(t_masked, axis=1)
        t_min = t_masked[r_loc, idx_min]
        ok = np.isfinite(t_min)
        has_hit[start:end] = ok
        nearest_idx[start:end] = np.where(ok, idx_min, -1)
    return has_hit, nearest_idx


def _detect_internal_cavity_faces(
    nodes: np.ndarray,
    boundary_t6: np.ndarray,
    centroids: np.ndarray,
    normals: np.ndarray,
) -> np.ndarray:
    """Detect internal cavity, valve chamber, and cylindrical bore faces via outward hemisphere ray enclosure."""
    n_f = len(boundary_t6)
    if n_f == 0:
        return np.zeros(0, dtype=bool)
    v0 = nodes[boundary_t6[:, 0]]
    e1 = nodes[boundary_t6[:, 1]] - v0
    e2 = nodes[boundary_t6[:, 2]] - v0
    bbox_span = float(np.linalg.norm(np.max(nodes, axis=0) - np.min(nodes, axis=0)))
    eps = max(bbox_span * 1e-4, 1e-3)
    origins = centroids + eps * normals
    all_idx = np.arange(n_f, dtype=np.int64)

    # Pass 1: central ray along outward normal must hit an opposing cavity wall
    c_hit, c_idx = _raycast_triangles_batch(origins, normals, v0, e1, e2, all_idx, eps)
    opp_dot = np.where(c_hit, np.einsum("ij,ij->i", normals, normals[np.maximum(c_idx, 0)]), 1.0)
    cand_mask = c_hit & (opp_dot < -0.15)
    cand_indices = np.flatnonzero(cand_mask)
    if len(cand_indices) == 0:
        return np.zeros(n_f, dtype=bool)

    # Pass 2: 6 rays on a 45-deg cone around +n_out for candidates only (eliminates open exterior ledges)
    c_norm = normals[cand_indices]
    c_orig = origins[cand_indices]
    ref = np.where(np.abs(c_norm[:, 0:1]) < 0.85, np.array([[1.0, 0.0, 0.0]]), np.array([[0.0, 1.0, 0.0]]))
    u_vec = np.cross(c_norm, ref)
    u_vec /= np.maximum(np.linalg.norm(u_vec, axis=1, keepdims=True), 1e-12)
    v_vec = np.cross(c_norm, u_vec)

    cone_hits = np.zeros(len(cand_indices), dtype=np.int32)
    cos45 = math.sqrt(0.5)
    sin45 = math.sqrt(0.5)
    for k in range(6):
        ang = k * (math.pi / 3.0)
        d_k = cos45 * c_norm + sin45 * (math.cos(ang) * u_vec + math.sin(ang) * v_vec)
        h_k, _ = _raycast_triangles_batch(c_orig, d_k, v0, e1, e2, cand_indices, eps)
        cone_hits += h_k.astype(np.int32)

    selected = np.zeros(n_f, dtype=bool)
    # Central opposing hit (1) + at least 3 of 6 cone hits => >= 4/7 hemisphere enclosed
    selected[cand_indices[cone_hits >= 3]] = True
    return selected


def apply_surface_pressure(
    nodes: np.ndarray,
    tets: np.ndarray,
    pressure_mpa: float,
    *,
    pressure_region: str = "face",
    pressure_face: str = "x_max",
    bore_axis: str = "z",
    bore_center: tuple[float, float, float] | list[float] | None = None,
    bore_radius_mm: float | None = None,
    fixed_nodes: np.ndarray | None = None,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Integrate exact quadratic C3D10 consistent nodal forces for uniform normal surface pressure.

    Sign convention:
        `pressure_mpa > 0` pushes INWARD into the solid along `-n_out` (compressive pressure on
        exterior faces; radial outward hydraulic expansion on internal bores and pressure cavities).
        `pressure_mpa < 0` pulls outward along `+n_out` (suction / vacuum).
    """
    nodes = np.asarray(nodes, dtype=np.float64)
    region = str(pressure_region or "face").strip().lower()
    if region not in {"face", "internal_cavities", "radial_bore"}:
        raise ValueError(f"无效 pressure_region：{pressure_region!r}（支持 face / internal_cavities / radial_bore）")

    boundary_t6 = _extract_boundary_t6_faces(nodes, tets)
    if len(boundary_t6) == 0:
        raise ValueError("未能从 C3D10 四面体网格提取到任何边界面")

    p0 = nodes[boundary_t6[:, 0]]
    p1 = nodes[boundary_t6[:, 1]]
    p2 = nodes[boundary_t6[:, 2]]
    centroids = (p0 + p1 + p2) / 3.0
    raw_n = np.cross(p1 - p0, p2 - p0)
    raw_norm = np.linalg.norm(raw_n, axis=1)
    valid_n = raw_norm > 1e-12
    normals = np.zeros_like(raw_n)
    normals[valid_n] = raw_n[valid_n] / raw_norm[valid_n, None]

    sel_mask = np.zeros(len(boundary_t6), dtype=bool)
    axis_map = {"x": 0, "y": 1, "z": 2}
    if region == "face":
        pf = str(pressure_face or "x_max").strip().lower()
        if pf not in {"x_min", "x_max", "y_min", "y_max", "z_min", "z_max"}:
            raise ValueError(f"无效 pressure_face：{pressure_face!r}")
        ax = axis_map[pf[0]]
        is_min = pf.endswith("_min")
        face_dir = np.zeros(3, dtype=np.float64)
        face_dir[ax] = -1.0 if is_min else 1.0
        c_min = float(np.min(nodes[:, ax]))
        c_max = float(np.max(nodes[:, ax]))
        span = max(c_max - c_min, 1e-6)
        target = c_min if is_min else c_max
        tol = max(0.02 * span, 0.25)
        corner_coords = nodes[boundary_t6[:, :3], ax]
        on_plane = np.all(np.abs(corner_coords - target) <= tol, axis=1)
        aligned = (normals @ face_dir) > 0.70
        sel_mask = valid_n & on_plane & aligned
        if not np.any(sel_mask):
            sel_mask = valid_n & (np.abs(centroids[:, ax] - target) <= tol) & ((normals @ face_dir) > 0.50)
    elif region == "internal_cavities":
        sel_mask = valid_n & _detect_internal_cavity_faces(nodes, boundary_t6, centroids, normals)
    elif region == "radial_bore":
        ba = str(bore_axis or "z").strip().lower()
        if ba not in axis_map:
            raise ValueError(f"无效 bore_axis：{bore_axis!r}（仅支持 x / y / z）")
        ax = axis_map[ba]
        if bore_center is not None:
            if len(bore_center) != 3:
                raise ValueError("bore_center 必须为长度为 3 的坐标 [x, y, z]")
            center = np.array([float(bore_center[0]), float(bore_center[1]), float(bore_center[2])], dtype=np.float64)
        else:
            center = 0.5 * (np.min(nodes, axis=0) + np.max(nodes, axis=0))
        r_vec = centroids - center[None, :]
        r_vec[:, ax] = 0.0
        r_mag = np.linalg.norm(r_vec, axis=1)
        e_r = r_vec / np.maximum(r_mag[:, None], 1e-12)
        inward_radial = np.einsum("ij,ij->i", normals, e_r) < -0.65
        non_axial = np.abs(normals[:, ax]) < 0.45
        sel_mask = valid_n & inward_radial & non_axial & (r_mag > 1e-3)
        if bore_radius_mm is not None:
            br = float(bore_radius_mm)
            if br <= 0.0:
                raise ValueError("bore_radius_mm 必须 > 0")
            r_tol = max(0.08 * br, 1.0)
            sel_mask &= np.abs(r_mag - br) <= r_tol

    # Exclude boundary faces whose corners are completely fixed (cannot deform under load)
    if fixed_nodes is not None and len(fixed_nodes) > 0:
        f_mask = np.zeros(len(nodes), dtype=bool)
        f_mask[np.asarray(fixed_nodes, dtype=np.int64)] = True
        all_corners_fixed = np.all(f_mask[boundary_t6[:, :3]], axis=1)
        sel_mask &= ~all_corners_fixed

    sel_t6 = boundary_t6[sel_mask]
    if len(sel_t6) == 0:
        raise ValueError(
            f"压力作用区域 pressure_region={region!r} 未命中任何有效边界面（请检查几何是否含内腔/孔壁或调整参数）"
        )

    X = nodes[sel_t6]  # (S, 6, 3)
    fe = np.zeros((len(sel_t6), 6, 3), dtype=np.float64)
    wetted_area = 0.0
    p_val = float(pressure_mpa)
    for gp in range(6):
        N_g = _T6_N_G6[gp]          # (6,)
        dN_xi = _T6_DN_G6[gp, 0]    # (6,)
        dN_eta = _T6_DN_G6[gp, 1]   # (6,)
        w_g = float(_T6_G6_W[gp])
        dx_dxi = np.einsum("k,skj->sj", dN_xi, X)
        dx_deta = np.einsum("k,skj->sj", dN_eta, X)
        j_vec = np.cross(dx_dxi, dx_deta)  # outward surface Jacobian vector
        wetted_area += float(np.sum(w_g * np.linalg.norm(j_vec, axis=1)))
        fe += (-p_val * w_g) * (N_g[None, :, None] * j_vec[:, None, :])

    f_xyz = np.zeros((len(nodes), 3), dtype=np.float64)
    for k in range(6):
        np.add.at(f_xyz, sel_t6[:, k], fe[:, k, :])
    force_vec = f_xyz.reshape(-1)
    loaded_nodes = np.unique(sel_t6)
    meta: dict[str, Any] = {
        "pressure_mpa": round(p_val, 6),
        "pressure_region": region,
        "pressure_face": str(pressure_face).strip().lower() if region == "face" else None,
        "bore_axis": str(bore_axis).strip().lower() if region == "radial_bore" else None,
        "bore_radius_mm": float(bore_radius_mm) if (region == "radial_bore" and bore_radius_mm is not None) else None,
        "loaded_face_count": int(len(sel_t6)),
        "loaded_node_count": int(len(loaded_nodes)),
        "wetted_area_mm2": round(wetted_area, 3),
        "pressure_force_sum_n": [round(float(x), 3) for x in np.sum(f_xyz, axis=0)],
        "pressure_force_abs_sum_n": round(float(np.sum(np.linalg.norm(f_xyz, axis=1))), 3),
    }
    return force_vec, meta


def build_case_boundary_conditions(
    nodes: np.ndarray,
    case_id: str,
    params: dict[str, Any],
    loads: dict[str, Any],
    *,
    archetype_id: str = "",
    part_key: str = "",
    surface_tris: np.ndarray | None = None,
) -> dict[str, Any]:
    """Map real SolidWorks part coordinates to physical Dirichlet fixtures and area-consistent loads."""
    x, y, z = nodes[:, 0], nodes[:, 1], nodes[:, 2]
    xmin, xmax = float(np.min(x)), float(np.max(x))
    ymin, ymax = float(np.min(y)), float(np.max(y))
    zmin, zmax = float(np.min(z)), float(np.max(z))
    lx, ly, lz = max(xmax - xmin, 1.0), max(ymax - ymin, 1.0), max(zmax - zmin, 1.0)
    # Keep geometric surface tolerance tight (0.25 mm) so quadratic C3D10 interior mid-edge nodes
    # at distance ~h/2 never leak into Dirichlet/Neumann boundary sets during mesh refinement!
    tol = 0.25

    def _df(
        ln_arr: np.ndarray,
        xyz: tuple[float, float, float],
        *,
        weight_scale: np.ndarray | None = None,
    ) -> np.ndarray:
        return _apply_distributed_force(
            nodes, ln_arr, xyz, surface_tris=surface_tris, node_weight_scale=weight_scale
        )

    def _dt(ln_arr: np.ndarray, t_nm: float, orig: tuple[float, float, float], axis: tuple[float, float, float]) -> np.ndarray:
        return _apply_distributed_torque(nodes, ln_arr, t_nm, orig, axis, surface_tris=surface_tris)

    def _f(key: str, default: float = 0.0) -> float:
        try:
            return float(loads.get(key) if loads.get(key) is not None else default)
        except (TypeError, ValueError):
            return default

    def _p(key: str, default: float = 0.0) -> float:
        try:
            return float(params.get(key) if params.get(key) is not None else default)
        except (TypeError, ValueError):
            return default

    tag = archetype_id or case_id
    F_gen = abs(_f("design_load_n", _f("vertical_load_n", _f("radial_load_n", _f("axial_load_n", 1500.0)))))
    T_nm = abs(_f("torque_nm", 0.0))

    # 1. Cantilever Mount Bracket & Twin-Rib Gusset Bracket (L-bracket on wall X=xmin, load on horizontal arm)
    if tag in ("cantilever_mount_bracket", "twin_rib_gusset_bracket"):
        F_v = abs(_f("vertical_load_n", F_gen))
        fixed = _select_nodes_by_mask(nodes, x <= xmin + tol, fallback_score=x - xmin)
        if tag == "cantilever_mount_bracket":
            reach = _p("arm_reach", xmin + lx * 0.8)
            load_d = _p("load_hole_d", 12.0)
            cz = (zmin + zmax) * 0.5
            r_h = np.hypot(x - reach, z - cz)
            load_mask = (r_h <= load_d * 0.6 + tol * 2.0) & (y <= ymin + _p("plate_t", 14.0) + tol) & (x > xmin + lx * 0.25)
            load_nodes = _select_nodes_by_mask(nodes, load_mask, fallback_k=24, fallback_score=r_h + np.where(x > xmin + lx * 0.4, 0.0, 1e6))
            bc_desc = f"墙面安装面 X={xmin:.1f} mm 固支；悬臂载荷孔 (X={reach:.1f}) 均布垂向载荷 Fy=-{F_v:g} N"
        else:
            load_mask = (x >= xmin + lx * 0.60) & (y <= ymin + _p("plate_t", 14.0) + tol)
            load_nodes = _select_nodes_by_mask(nodes, load_mask, fallback_k=30, fallback_score=-(x - xmin) + 2.0 * (y - ymin))
            bc_desc = f"墙面立板背面 X={xmin:.1f} mm 固支；水平承力端面 (X≥60%) 均布垂向载荷 Fy=-{F_v:g} N"
        fvec = _df(load_nodes, (0.0, -F_v, 0.0))
        return {"fixed_nodes": fixed, "force_vec": fvec, "load_nodes": load_nodes, "bc_summary": bc_desc}

    # 2. Stepped Drive Shaft (Z-axis shaft: fix drive end Z=zmin, apply torque T + radial load Fy)
    if tag == "stepped_drive_shaft":
        F_r = abs(_f("radial_load_n", 1200.0))
        T_use = T_nm if T_nm > 1e-6 else 40.0
        cx, cy = (xmin + xmax) * 0.5, (ymin + ymax) * 0.5
        fixed = _select_nodes_by_mask(nodes, z <= zmin + max(tol, lz * 0.06), fallback_score=z - zmin)
        end_nodes = _select_nodes_by_mask(nodes, z >= zmax - max(tol, lz * 0.14), fallback_score=zmax - z)
        mid_nodes = _select_nodes_by_mask(nodes, (z >= zmin + lz * 0.40) & (z <= zmin + lz * 0.65), fallback_score=np.abs(z - (zmin + lz * 0.52)))
        fvec = _dt(end_nodes, T_use, (cx, cy, zmin), (0.0, 0.0, 1.0))
        fvec += _df(mid_nodes, (0.0, -F_r, 0.0))
        return {
            "fixed_nodes": fixed,
            "force_vec": fvec,
            "load_nodes": np.unique(np.concatenate([end_nodes, mid_nodes])),
            "bc_summary": f"输入端 Z={zmin:.1f} mm 固支；输出端分布扭矩 T={T_use:g} N·m + 中段径向载荷 Fy=-{F_r:g} N",
        }

    # 3. Bolted Flange Coupling (circular Z-axis flange: fix rear bolt ring Z=zmin, axial pull +Z on inner hub)
    if tag == "bolted_flange_coupling":
        F_ax = abs(_f("axial_load_n", F_gen))
        cx, cy = (xmin + xmax) * 0.5, (ymin + ymax) * 0.5
        r_xy = np.hypot(x - cx, y - cy)
        r_max = float(np.max(r_xy))
        pcd_r = _p("bolt_pcd", r_max * 1.45) * 0.5
        fixed = _select_nodes_by_mask(nodes, (z <= zmin + tol) & (r_xy >= pcd_r * 0.78), fallback_score=(z - zmin) + np.maximum(0.0, pcd_r - r_xy))
        bore_r = _p("bore_d", r_max * 0.45) * 0.5
        load_mask = (z >= zmax - tol) & (r_xy <= max(bore_r * 1.85, r_max * 0.58))
        load_nodes = _select_nodes_by_mask(nodes, load_mask, fallback_k=30, fallback_score=(zmax - z) + r_xy)
        fvec = _df(load_nodes, (0.0, 0.0, F_ax))
        return {
            "fixed_nodes": fixed,
            "force_vec": fvec,
            "load_nodes": load_nodes,
            "bc_summary": f"法兰背面螺栓环带 Z={zmin:.1f} mm 固支；中心轮毂端面 Z={zmax:.1f} mm 分布轴向拉力 Fz=+{F_ax:g} N",
        }

    # 4. Bearing Pedestal Block / Bearing-Shaft Support / Coaxial Housing (primary housing component)
    if tag in ("bearing_pedestal_block", "bearing_shaft_support_assembly", "coaxial_housing_shaft_assembly"):
        F_r = abs(_f("radial_load_n", F_gen))
        if tag == "coaxial_housing_shaft_assembly":
            cx, cy = (xmin + xmax) * 0.5, (ymin + ymax) * 0.5
            r_xy = np.hypot(x - cx, y - cy)
            r_max = float(np.max(r_xy))
            # Fix exact rear flange mounting face Z=zmin (mesh-independent planar boundary)
            fixed = _select_nodes_by_mask(nodes, z <= zmin + tol, fallback_score=z - zmin)
            bore_r = _p("bore_d", r_max * 0.4) * 0.5
            # Load exact lower cylindrical bearing bore surface with cosine bearing pressure p ~ max(0, cos(theta))
            load_mask = (r_xy <= bore_r + tol) & (y <= cy + tol)
            load_nodes = _select_nodes_by_mask(nodes, load_mask, fallback_k=24, fallback_score=np.abs(r_xy - bore_r) + np.maximum(0.0, y - cy))
            cos_w = np.maximum(0.0, (cy - y) / np.maximum(r_xy, 1e-6))
            fvec = _df(load_nodes, (0.0, -F_r, 0.0), weight_scale=cos_w)
            bc_desc = f"法兰定位座背面安装面 Z={zmin:.1f} mm 固支；同轴内孔下半圆余弦轴承压载 Fy=-{F_r:g} N（单件静定载荷，不假定伪绑定）"
        else:
            cx = (xmin + xmax) * 0.5
            ch = _p("center_h", ymin + ly * 0.52)
            brg_d = _p("bearing_od", ly * 0.55)
            fixed = _select_nodes_by_mask(nodes, y <= ymin + tol, fallback_score=y - ymin)
            r_bore = np.hypot(x - cx, y - ch)
            load_mask = (r_bore <= brg_d * 0.5 + tol) & (y <= ch) & (y >= ymin + ly * 0.15)
            load_nodes = _select_nodes_by_mask(nodes, load_mask, fallback_k=28, fallback_score=np.abs(r_bore - brg_d * 0.5) + np.maximum(0.0, y - ch))
            cos_w = np.maximum(0.0, (ch - y) / np.maximum(r_bore, 1e-6))
            fvec = _df(load_nodes, (0.0, -F_r, 0.0), weight_scale=cos_w)
            bc_desc = f"轴承座底面 Y={ymin:.1f} mm 固支；轴承孔下半弧余弦轴承压载 Fy=-{F_r:g} N"
        return {"fixed_nodes": fixed, "force_vec": fvec, "load_nodes": load_nodes, "bc_summary": bc_desc}

    # 5. Stepped Gear Blank Hub with GB/T 1095 Keyway (fix bore+keyway, apply exact torque T on outer rim!)
    if tag == "stepped_gear_blank_hub":
        T_use = T_nm if T_nm > 1e-6 else max(F_gen * 0.04, 100.0)
        cx, cy = (xmin + xmax) * 0.5, (ymin + ymax) * 0.5
        r_xy = np.hypot(x - cx, y - cy)
        r_od = float(np.max(r_xy))
        bore_r = _p("bore_d_mm", r_od * 0.5) * 0.5
        # Fix inner bore + keyway surface nodes (within bore_r + keyway height)
        fixed = _select_nodes_by_mask(
            nodes,
            (r_xy <= bore_r + 0.6) | ((np.abs(x - cx) <= bore_r * 0.45) & (y >= cy) & (y <= cy + bore_r + 5.0) & (r_xy <= bore_r + 4.5)),
            fallback_score=r_xy,
        )
        load_mask = r_xy >= r_od - max(tol, 0.8)
        load_nodes = _select_nodes_by_mask(nodes, load_mask, fallback_k=40, fallback_score=r_od - r_xy)
        fvec = _dt(load_nodes, T_use, (cx, cy, zmin), (0.0, 0.0, 1.0))
        return {
            "fixed_nodes": fixed,
            "force_vec": fvec,
            "load_nodes": load_nodes,
            "bc_summary": f"轴孔 Ø{2*bore_r:g} 与 GB/T 1095 平键槽内壁固支；外轮缘 Ø{2*r_od:.1f} mm 施加均布切向扭矩 T={T_use:g} N·m",
        }

    # 6. U-Clevis Bracket, Lifting Eye Lug, & 3-Part Clevis Hinge Assembly (clevis_base)
    if tag in ("u_clevis_bracket", "lifting_eye_lug", "clevis_pin_hinge_assembly"):
        fixed = _select_nodes_by_mask(nodes, y <= ymin + tol, fallback_score=y - ymin)
        ch = _p("center_h_mm", ymin + ly * 0.65)
        pin_r = _p("pin_d_mm", 16.0) * 0.5
        if tag == "clevis_pin_hinge_assembly":
            # Pin bore is along Z-axis centered at (X=0, Y=ch)
            cx = (xmin + xmax) * 0.5
            r_pin = np.hypot(x - cx, y - ch)
            load_mask = (r_pin <= pin_r + 0.45) & (y >= ch)
            load_nodes = _select_nodes_by_mask(nodes, load_mask, fallback_k=28, fallback_score=np.abs(r_pin - pin_r) + np.maximum(0.0, ch - y))
        else:
            # Pin bore is along X-axis centered at (Y=ch, Z=cz)
            cz = (zmin + zmax) * 0.5
            r_pin = np.hypot(y - ch, z - cz)
            load_mask = (r_pin <= pin_r + 0.45) & (y >= ch)
            load_nodes = _select_nodes_by_mask(nodes, load_mask, fallback_k=28, fallback_score=np.abs(r_pin - pin_r) + np.maximum(0.0, ch - y))
        # Physical sinusoidal pin-bearing pressure p(theta) ~ max(0, cos(theta)) vanishes smoothly at equator y=ch
        cos_w = np.maximum(0.0, (y - ch) / np.maximum(r_pin, 1e-6))
        fvec = _df(load_nodes, (0.0, F_gen, 0.0), weight_scale=cos_w)
        return {
            "fixed_nodes": fixed,
            "force_vec": fvec,
            "load_nodes": load_nodes,
            "bc_summary": f"耳座底面 Y={ymin:.1f} mm 固支；销孔上半弧 (Ø{2*pin_r:g} mm) 余弦销轴接触压载 Fy=+{F_gen:g} N",
        }

    # 7. Motor Mount L-Plate & 3-Part Motor Coupling Assembly (motor_mount)
    if tag in ("motor_mount_l_plate", "motor_coupling_shaft_assembly"):
        F_r = abs(_f("radial_load_n", F_gen))
        fixed = _select_nodes_by_mask(nodes, y <= ymin + tol, fallback_score=y - ymin)
        if tag == "motor_mount_l_plate":
            # Vertical motor face at X=xmin, pilot bore along X centered at (Y=ch, Z=cz)
            cz = (zmin + zmax) * 0.5
            ch = ymax - (zmax - zmin) * 0.5
            r_p = np.hypot(y - ch, z - cz)
            pilot_r = _p("pilot_d_mm", 38.5) * 0.5
            load_mask = (x <= xmin + _p("plate_t", 12.0) + tol) & (r_p <= pilot_r + 12.0) & (r_p >= pilot_r - tol)
            load_nodes = _select_nodes_by_mask(nodes, load_mask, fallback_k=32, fallback_score=np.abs(r_p - pilot_r) + (x - xmin))
            fvec = _df(load_nodes, (0.0, -F_r, 0.0))
        else:
            # Vertical motor face at Z=zmin, pilot bore along Z centered at (X=0, Y=ch)
            cx = (xmin + xmax) * 0.5
            ch = ymax - (xmax - xmin) * 0.5
            r_p = np.hypot(x - cx, y - ch)
            pilot_r = _p("pilot_d_mm", 38.5) * 0.5
            load_mask = (z <= zmin + _p("plate_t", 12.0) + tol) & (r_p <= pilot_r + 12.0) & (r_p >= pilot_r - tol)
            load_nodes = _select_nodes_by_mask(nodes, load_mask, fallback_k=32, fallback_score=np.abs(r_p - pilot_r) + (z - zmin))
            fvec = _df(load_nodes, (0.0, -F_r, 0.0))
            if T_nm > 1e-6:
                fvec += _dt(load_nodes, T_nm, (cx, ch, zmin), (0.0, 0.0, 1.0))
        return {
            "fixed_nodes": fixed,
            "force_vec": fvec,
            "load_nodes": load_nodes,
            "bc_summary": f"电机座底脚底面 Y={ymin:.1f} mm 固支；止口环带分布径向力 Fy=-{F_r:g} N" + (f" + 反扭矩 T={T_nm:g} N·m" if (tag == "motor_coupling_shaft_assembly" and T_nm > 1e-6) else ""),
        }

    # 8. Pipe Clamp Block
    if tag == "pipe_clamp_block":
        fixed = _select_nodes_by_mask(nodes, y <= ymin + tol, fallback_score=y - ymin)
        cx, cy = (xmin + xmax) * 0.5, (ymin + ymax) * 0.5
        clamp_r = _p("clamp_d_mm", 32.0) * 0.5
        r_p = np.hypot(x - cx, y - cy)
        load_mask = (r_p <= clamp_r + tol) & (y >= cy)
        load_nodes = _select_nodes_by_mask(nodes, load_mask, fallback_k=28, fallback_score=np.abs(r_p - clamp_r) + np.maximum(0.0, cy - y))
        fvec = _df(load_nodes, (0.0, F_gen, 0.0))
        return {
            "fixed_nodes": fixed,
            "force_vec": fvec,
            "load_nodes": load_nodes,
            "bc_summary": f"管夹底脚底面 Y={ymin:.1f} mm 固支；管孔上半弧 (Ø{2*clamp_r:g} mm) 分布管路拉载 Fy=+{F_gen:g} N",
        }

    # 9. Pocketed Adapter Plate & Hollow Enclosure Box (fix corner mounting pads at Z=zmin, apply -Z load at center/top)
    if tag in ("pocketed_adapter_plate", "hollow_enclosure_box"):
        cx, cy = (xmin + xmax) * 0.5, (ymin + ymax) * 0.5
        # Fix outer mounting corners / ears on Z=zmin
        dx_edge = np.minimum(x - xmin, xmax - x)
        dy_edge = np.minimum(y - ymin, ymax - y)
        if tag == "hollow_enclosure_box":
            fixed = _select_nodes_by_mask(nodes, (z <= zmin + tol) & (dx_edge <= lx * 0.16), fallback_score=(z - zmin) + dx_edge)
            load_mask = (z >= zmax - tol)
            load_nodes = _select_nodes_by_mask(nodes, load_mask, fallback_k=36, fallback_score=zmax - z)
        else:
            fixed = _select_nodes_by_mask(
                nodes,
                (z <= zmin + tol) & (dx_edge <= lx * 0.22) & (dy_edge <= ly * 0.22),
                fallback_score=(z - zmin) + dx_edge + dy_edge,
            )
            r_c = np.hypot(x - cx, y - cy)
            load_mask = (z >= zmax - tol) & (r_c <= min(lx, ly) * 0.34)
            load_nodes = _select_nodes_by_mask(nodes, load_mask, fallback_k=32, fallback_score=(zmax - z) + r_c)
        fvec = _df(load_nodes, (0.0, 0.0, -F_gen))
        return {
            "fixed_nodes": fixed,
            "force_vec": fvec,
            "load_nodes": load_nodes,
            "bc_summary": f"四角/双耳底面 Z={zmin:.1f} mm 固支；中心承载面分布垂直载荷 Fz=-{F_gen:g} N",
        }

    # 10. Guide Slider Block & Linear Rail Slider Assembly (slider_carriage)
    if tag in ("guide_slider_block", "linear_rail_slider_assembly"):
        # Inner guide roof / rail seat fixed; top carriage mounting face loaded downward -Y
        cx = (xmin + xmax) * 0.5
        slot_w = _p("rail_w_mm", _p("slot_w_mm", lx * 0.48))
        # Fix underside of top bridge & inner guide walls (away from top surface)
        fixed = _select_nodes_by_mask(
            nodes,
            (np.abs(x - cx) <= slot_w * 0.52) & (y <= ymin + ly * 0.62),
            fallback_score=np.maximum(0.0, np.abs(x - cx) - slot_w * 0.5) + (y - ymin),
        )
        load_nodes = _select_nodes_by_mask(nodes, y >= ymax - tol, fallback_k=36, fallback_score=ymax - y)
        fvec = _df(load_nodes, (0.0, -F_gen, 0.0))
        return {
            "fixed_nodes": fixed,
            "force_vec": fvec,
            "load_nodes": load_nodes,
            "bc_summary": f"滑槽导轨贴合面固支；滑块顶安装面 Y={ymax:.1f} mm 分布垂向工作载荷 Fy=-{F_gen:g} N",
        }

    # 11. Generic fallback (arbitrary custom / AI-synthesized part)
    fixed = _select_nodes_by_mask(nodes, y <= ymin + tol, fallback_score=y - ymin)
    load_nodes = _select_nodes_by_mask(nodes, y >= ymax - tol, fallback_k=30, fallback_score=ymax - y)
    fvec = _df(load_nodes, (0.0, -F_gen, 0.0))
    return {
        "fixed_nodes": fixed,
        "force_vec": fvec,
        "load_nodes": load_nodes,
        "bc_summary": f"通用边界：底面 Y={ymin:.1f} mm 固支；顶面 Y={ymax:.1f} mm 分布载荷 Fy=-{F_gen:g} N",
    }


# ---------------------------------------------------------------------------
# 4. Crisp 2x2 Z-Buffer 3D Von Mises Stress Contour Renderer
# ---------------------------------------------------------------------------

def select_bore_wall_nodes(
    nodes: np.ndarray,
    tets: np.ndarray,
    *,
    axis: str = "z",
    center: tuple[float, float, float] | list[float],
    radius_mm: float,
    tol_mm: float | None = None,
    axial_range_mm: tuple[float, float] | None = None,
) -> np.ndarray:
    """Select boundary mesh nodes lying on an internal cylindrical bore wall (for realistic pin/bolt clamping)."""
    ax_idx = {"x": 0, "y": 1, "z": 2}.get(str(axis or "z").lower(), 2)
    ax_vec = np.zeros(3, dtype=np.float64)
    ax_vec[ax_idx] = 1.0
    c = np.asarray(center, dtype=np.float64).reshape(3)
    r_target = float(radius_mm)
    tol = float(tol_mm) if tol_mm is not None else max(0.35, 0.12 * r_target)

    bt6 = _extract_boundary_t6_faces(nodes, tets)
    if len(bt6) == 0:
        return np.array([], dtype=np.int64)
    p0 = nodes[bt6[:, 0]]
    p1 = nodes[bt6[:, 1]]
    p2 = nodes[bt6[:, 2]]
    cents = (p0 + p1 + p2) / 3.0
    fn = np.cross(p1 - p0, p2 - p0)
    fn /= np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)

    rel = cents - c[None, :]
    ax_proj = rel @ ax_vec
    rad_vec = rel - ax_proj[:, None] * ax_vec[None, :]
    rad_dist = np.linalg.norm(rad_vec, axis=1)
    rad_dir = rad_vec / np.maximum(rad_dist[:, None], 1e-12)

    # Bore wall faces have outward normal pointing INWARD toward bore axis (dot(fn, rad_dir) < -0.5)
    # and radial distance matching r_target within tolerance.
    mask = (np.abs(rad_dist - r_target) <= tol) & (np.einsum("ij,ij->i", fn, rad_dir) < -0.45)
    if axial_range_mm is not None and len(axial_range_mm) == 2:
        lo, hi = min(float(axial_range_mm[0]), float(axial_range_mm[1])), max(float(axial_range_mm[0]), float(axial_range_mm[1]))
        mask &= (cents[:, ax_idx] >= lo - tol) & (cents[:, ax_idx] <= hi + tol)
    if np.any(mask):
        return np.unique(bt6[mask].ravel())

    # Fallback: boundary nodes directly at radius r_target +/- tol (handles coarse faceted holes)
    b_nodes = np.unique(bt6.ravel())
    n_rel = nodes[b_nodes] - c[None, :]
    n_ax = n_rel @ ax_vec
    n_rad = np.linalg.norm(n_rel - n_ax[:, None] * ax_vec[None, :], axis=1)
    n_mask = np.abs(n_rad - r_target) <= max(tol * 1.5, 0.5)
    if axial_range_mm is not None and len(axial_range_mm) == 2:
        lo, hi = min(float(axial_range_mm[0]), float(axial_range_mm[1])), max(float(axial_range_mm[0]), float(axial_range_mm[1]))
        n_mask &= (nodes[b_nodes, ax_idx] >= lo - tol) & (nodes[b_nodes, ax_idx] <= hi + tol)
    return np.unique(b_nodes[n_mask])


def render_fea_stress_views(
    nodes: np.ndarray,
    surface_tris: np.ndarray,
    node_vm: np.ndarray,
    out_png: Path,
    *,
    title: str = "3D FEA Von Mises Stress (MPa)",
    yield_mpa: float = 235.0,
    eng_vm_mpa: float = 0.0,
    max_disp_mm: float = 0.0,
    safety_factor: float = 0.0,
    mesh_converged: bool | None = False,
    first_freq_hz: float | None = None,
    u_xyz: np.ndarray | None = None,
    deform_scale: float | None = None,
) -> Path:
    """Render a crisp 2x2 Z-buffer shaded 3D Von Mises stress + optional deformed-shape contour sheet."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import cm

    out_png = Path(out_png).resolve()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    tris_xyz = nodes[surface_tris]  # (T, 3, 3)
    tri_vm = np.mean(node_vm[surface_tris], axis=1)  # (T,)
    c0 = 0.5 * (np.min(nodes, axis=0) + np.max(nodes, axis=0))
    diag = float(np.linalg.norm(np.max(nodes, axis=0) - np.min(nodes, axis=0)))
    pts_c = tris_xyz - c0[None, None, :]

    # Optional exaggerated deformed-shape geometry for 4th viewport
    def_pts_c = None
    eff_scale = 0.0
    if u_xyz is not None and len(u_xyz) == len(nodes) and max_disp_mm > 1e-9:
        if deform_scale is not None and float(deform_scale) > 0.0:
            eff_scale = float(deform_scale)
        else:
            eff_scale = max(1.0, (0.075 * max(diag, 1.0)) / max_disp_mm)
        nodes_def = nodes + eff_scale * np.asarray(u_xyz, dtype=np.float64)
        def_pts_c = nodes_def[surface_tris] - c0[None, None, :]

    # Cap colorbar at max(eng_vm_mpa * 1.15, p99_tri, 1.0) so local single-corner spikes don't wash out the whole plot
    p995_tri = float(np.percentile(tri_vm, 99.5)) if len(tri_vm) else 1.0
    vmax = max(float(eng_vm_mpa) * 1.1, p995_tri, 1.0)
    cmap = plt.get_cmap("turbo")

    def _compute_normals(arr: np.ndarray) -> np.ndarray:
        e1 = arr[:, 1] - arr[:, 0]
        e2 = arr[:, 2] - arr[:, 0]
        n = np.cross(e1, e2)
        return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)

    normals = _compute_normals(pts_c)
    def_normals = _compute_normals(def_pts_c) if def_pts_c is not None else normals

    def _rot_mat(az_deg: float, el_deg: float) -> np.ndarray:
        az, el = math.radians(az_deg), math.radians(el_deg)
        ca, sa, ce, se = math.cos(az), math.sin(az), math.cos(el), math.sin(el)
        # World -> camera (X right, Y up, Z towards viewer)
        r_z = np.array([[ca, -sa, 0.0], [sa, ca, 0.0], [0.0, 0.0, 1.0]])
        r_x = np.array([[1.0, 0.0, 0.0], [0.0, ce, -se], [0.0, se, ce]])
        return r_x @ r_z

    iso_r = _rot_mat(35.0, -58.0)
    views = [
        ("Isometric 3D (Von Mises MPa)", iso_r, False),
        ("Front (X-Y)", np.eye(3), False),
        ("Top (X-Z)", np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]]), False),
        (
            f"Deformed ISO (×{eff_scale:.0f} Exaggerated)" if def_pts_c is not None else "Right (Z-Y)",
            iso_r if def_pts_c is not None else np.array([[0.0, 0.0, -1.0], [0.0, 1.0, 0.0], [1.0, 0.0, 0.0]]),
            def_pts_c is not None,
        ),
    ]

    fig, axes = plt.subplots(2, 2, figsize=(10.5, 7.8), dpi=125, facecolor="#0f172a")
    fig.subplots_adjust(left=0.03, right=0.88, top=0.89, bottom=0.04, wspace=0.08, hspace=0.14)

    W_px, H_px = 420, 310
    bg_rgb = np.array([22, 31, 48], dtype=np.uint8)
    light_dir = np.array([0.35, 0.55, 0.76], dtype=np.float64)
    light_dir /= np.linalg.norm(light_dir)

    for ax, (vlabel, R, use_def) in zip(axes.ravel(), views):
        src_pts = def_pts_c if (use_def and def_pts_c is not None) else pts_c
        src_n = def_normals if (use_def and def_pts_c is not None) else normals
        p_cam = np.einsum("ij,tkj->tki", R, src_pts)
        n_cam = np.einsum("ij,tj->ti", R, src_n)
        # Backface illumination (abs dot so both sides shaded cleanly)
        shade = 0.35 + 0.65 * np.abs(n_cam @ light_dir)
        norm_s = np.clip(tri_vm / vmax, 0.0, 1.0)
        rgba = cmap(norm_s)[:, :3]
        colors = np.clip(rgba * shade[:, None] * 255.0, 0, 255).astype(np.uint8)

        # Painter's + fast scanline Z-buffer rasterizer
        xs_all, ys_all = p_cam[:, :, 0], p_cam[:, :, 1]
        xmin_v, xmax_v = float(np.min(xs_all)), float(np.max(xs_all))
        ymin_v, ymax_v = float(np.min(ys_all)), float(np.max(ys_all))
        span = max(xmax_v - xmin_v, ymax_v - ymin_v, 1.0) * 1.15
        cx_v, cy_v = 0.5 * (xmin_v + xmax_v), 0.5 * (ymin_v + ymax_v)
        scale = min(W_px, H_px) / span

        px = (p_cam[:, :, 0] - cx_v) * scale + W_px * 0.5
        py = H_px * 0.5 - (p_cam[:, :, 1] - cy_v) * scale
        pz = p_cam[:, :, 2]

        img = np.broadcast_to(bg_rgb, (H_px, W_px, 3)).copy()
        zbuf = np.full((H_px, W_px), -1e18, dtype=np.float32)

        # Rasterize triangles (vectorized bounding box loop — <0.15s for 15k tris!)
        x0, x1, x2 = px[:, 0], px[:, 1], px[:, 2]
        y0, y1, y2 = py[:, 0], py[:, 1], py[:, 2]
        z0, z1, z2 = pz[:, 0], pz[:, 1], pz[:, 2]
        area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        valid_t = np.abs(area) > 1e-4

        for t_idx in np.flatnonzero(valid_t):
            ix0 = max(0, int(math.floor(min(x0[t_idx], x1[t_idx], x2[t_idx]))))
            ix1 = min(W_px - 1, int(math.ceil(max(x0[t_idx], x1[t_idx], x2[t_idx]))))
            iy0 = max(0, int(math.floor(min(y0[t_idx], y1[t_idx], y2[t_idx]))))
            iy1 = min(H_px - 1, int(math.ceil(max(y0[t_idx], y1[t_idx], y2[t_idx]))))
            if ix1 < ix0 or iy1 < iy0:
                continue
            gx, gy = np.meshgrid(np.arange(ix0, ix1 + 1, dtype=np.float64), np.arange(iy0, iy1 + 1, dtype=np.float64))
            inv_a = 1.0 / area[t_idx]
            w0 = ((x1[t_idx] - gx) * (y2[t_idx] - gy) - (x2[t_idx] - gx) * (y1[t_idx] - gy)) * inv_a
            w1 = ((x2[t_idx] - gx) * (y0[t_idx] - gy) - (x0[t_idx] - gx) * (y2[t_idx] - gy)) * inv_a
            w2 = 1.0 - w0 - w1
            inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
            if not np.any(inside):
                continue
            zz = (w0 * z0[t_idx] + w1 * z1[t_idx] + w2 * z2[t_idx]).astype(np.float32)
            sub_z = zbuf[iy0:iy1 + 1, ix0:ix1 + 1]
            upd = inside & (zz > sub_z)
            if np.any(upd):
                sub_z[upd] = zz[upd]
                img[iy0:iy1 + 1, ix0:ix1 + 1][upd] = colors[t_idx]

        ax.imshow(img, interpolation="nearest")
        ax.set_title(vlabel, color="#e2e8f0", fontsize=10, pad=4)
        ax.set_xticks([])
        ax.set_yticks([])
        for sp in ax.spines.values():
            sp.set_edgecolor("#334155")

    if mesh_converged is None:
        conv_tag = "C3D10 单级精确求解"
    elif mesh_converged:
        conv_tag = "网格收敛 PASS (≤2%)"
    else:
        conv_tag = "网格未收敛 (UNVERIFIED)"
    freq_tag = f" · 一阶模态 f1={first_freq_hz:.1f} Hz" if first_freq_hz is not None else ""
    sf_txt = f"SF={safety_factor:.2f}" if (safety_factor and safety_factor > 0) else "SF=∞"
    fig.suptitle(
        f"{title}\n工程应力 {eng_vm_mpa:.2f} MPa · 屈服 {yield_mpa:g} MPa · {sf_txt} · 最大位移 {max_disp_mm:.4f} mm{freq_tag} · {conv_tag}",
        color="#f8fafc",
        fontsize=11,
        fontweight="bold",
        y=0.97,
    )
    sm = cm.ScalarMappable(cmap=cmap, norm=plt.Normalize(vmin=0.0, vmax=vmax))
    sm.set_array([])
    cax = fig.add_axes([0.90, 0.12, 0.022, 0.74])
    cb = fig.colorbar(sm, cax=cax)
    cb.set_label("Von Mises Stress (MPa)", color="#e2e8f0", fontsize=9)
    cb.ax.yaxis.set_tick_params(color="#cbd5e1", labelcolor="#cbd5e1", labelsize=8)
    if 0.0 < yield_mpa <= vmax:
        cb.ax.axhline(yield_mpa, color="#ffffff", linestyle="--", linewidth=1.2)

    fig.savefig(str(out_png), dpi=125, facecolor="#0f172a")
    plt.close(fig)
    return out_png


# ---------------------------------------------------------------------------
# 5. End-to-End 3-Level Mesh Convergence Runner & Audit Receipt Builder
# ---------------------------------------------------------------------------

def run_independent_3d_fea(
    geom_path: Path,
    *,
    material: dict[str, Any],
    case_id: str,
    params: dict[str, Any],
    loads: dict[str, Any],
    limits: dict[str, Any],
    native_sha256: str,
    load_signature: str,
    out_dir: Path,
    archetype_id: str = "",
    part_key: str = "",
    scope: str = "engineering",
    title: str = "Independent 3D C3D10 FEA",
    n_levels: int = 3,
    mesh_scales: tuple[float, ...] | None = None,
) -> dict[str, Any]:
    """Run 3-level C3D10 mesh refinement FEA on a real STEP/STL solid and emit an auditable receipt."""
    t_all = time.perf_counter()
    rt = check_fea_runtime()
    if not rt["gmsh_available"] or not rt["scipy_available"]:
        raise RuntimeError("独立 3D FEA 依赖缺失：请先安装 gmsh 与 scipy（pip install --no-cache-dir gmsh scipy）。")
    if not rt["disk_ok"]:
        raise RuntimeError(f"磁盘可用空间不足（当前仅余 {rt['disk_free_gb']} GB < 保护阈值 {MIN_FREE_DISK_GB} GB），已拒绝启动 FEA。")

    gpath = Path(geom_path).resolve()
    if not gpath.is_file():
        raise FileNotFoundError(f"找不到用于 3D 有限元划分的几何文件：{gpath}")
    geom_sha = _sha256_file(gpath)
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    e_mpa = (
        float(material["E_mpa"])
        if material.get("E_mpa") is not None
        else float(material["E_gpa"]) * 1000.0
    )
    nu = float(material.get("nu") or material.get("poisson") or 0.30)
    yield_mpa = float(material["yield_mpa"])
    density_kg_m3 = float(material.get("density_kg_m3") or 7850.0)
    min_sf = float(limits.get("min_safety_factor") or 1.5)
    max_defl_lim = limits.get("max_deflection_mm")
    min_freq_lim = limits.get("min_natural_freq_hz")
    exc_hz = None
    if loads.get("excitation_hz") is not None and float(loads["excitation_hz"]) > 0:
        exc_hz = float(loads["excitation_hz"])
    elif loads.get("rpm") is not None and float(loads["rpm"]) > 0:
        exc_hz = float(loads["rpm"]) / 60.0

    # Initial probe mesh to measure bounding box & calibrate safe 3-level mesh sizes within DOF budget
    probe = mesh_geometry_in_memory(gpath, 16.0, h_min_mm=3.0)
    pnodes = probe["nodes"]
    bbox = np.max(pnodes, axis=0) - np.min(pnodes, axis=0)
    diag = float(np.linalg.norm(bbox))
    min_span = float(np.min(bbox))
    # Choose coarse characteristic length so fine mesh lands around ~3,000-10,000 C3D10 tets (~18k-50k DOFs)
    h0 = max(min(diag / 12.5, max(min_span * 0.50, 4.2)), 3.2)
    if mesh_scales is None:
        scales = [1.0, 0.74, 0.56][:max(2, min(int(n_levels), 3))]
    else:
        scales = [float(s) for s in mesh_scales]

    levels: list[dict[str, Any]] = []
    finest_mesh: dict[str, Any] | None = None
    finest_res: dict[str, Any] | None = None
    bc_summary = ""

    def _run_level(idx_num: int, label_str: str, h_target: float, want_surf: bool) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        h_cur = round(max(h_target, 1.6), 3)
        prev_dofs = levels[-1]["dofs"] if levels else 0
        prev_elems = levels[-1]["elements"] if levels else 0
        stl_ref = 0
        if probe["source_kind"] == "stl_direct_volume":
            # Progressive surface subdivision for unparametrizable multi-hole STLs while staying under DOF budget
            if idx_num >= 2 and prev_dofs * 4.8 <= MAX_DOFS_PER_LEVEL * 1.15 and (levels[-1].get("_stl_ref", 0) == 0):
                stl_ref = 1
            elif levels and levels[-1].get("_stl_ref", 0) > 0:
                stl_ref = int(levels[-1]["_stl_ref"])
                if idx_num >= 3 and prev_dofs * 4.5 <= MAX_DOFS_PER_LEVEL * 1.15:
                    stl_ref += 1
        mesh = mesh_geometry_in_memory(
            gpath,
            h_cur,
            h_min_mm=max(h_cur * 0.30, 0.8),
            extract_surface_tris=True,
            stl_refine_steps=stl_ref,
        )
        if 3 * len(mesh["nodes"]) > MAX_DOFS_PER_LEVEL:
            grow = ((3 * len(mesh["nodes"])) / (MAX_DOFS_PER_LEVEL * 0.82)) ** (1.0 / 3.0)
            h_cur = round(h_cur * grow, 3)
            mesh = mesh_geometry_in_memory(
                gpath,
                h_cur,
                h_min_mm=max(h_cur * 0.35, 1.0),
                extract_surface_tris=True,
                stl_refine_steps=stl_ref,
            )
        # If stl_direct_volume still didn't refine interior enough on level 3, tighten interior h_cur
        if mesh["source_kind"] == "stl_direct_volume" and prev_elems > 0 and len(mesh["tets"]) < int(prev_elems * 1.15):
            h_try = round(max(h_cur * 0.55, 1.2), 3)
            mesh2 = mesh_geometry_in_memory(
                gpath,
                h_try,
                h_min_mm=max(h_try * 0.35, 0.7),
                extract_surface_tris=True,
                stl_refine_steps=stl_ref,
            )
            if len(mesh2["tets"]) > len(mesh["tets"]) and 3 * len(mesh2["nodes"]) <= MAX_DOFS_PER_LEVEL * 1.15:
                mesh = mesh2
                h_cur = h_try
        bcs = build_case_boundary_conditions(
            mesh["nodes"],
            case_id,
            params,
            loads,
            archetype_id=archetype_id,
            part_key=part_key,
            surface_tris=mesh.get("surface_tris"),
        )
        sol = solve_tet10_elasticity(
            mesh["nodes"],
            mesh["tets"],
            e_mpa=e_mpa,
            nu=nu,
            fixed_nodes=bcs["fixed_nodes"],
            force_vec=bcs["force_vec"],
            density_kg_m3=density_kg_m3 if want_surf else None,
            n_modes=3 if want_surf else 0,
        )
        lvl_row = {
            "level": idx_num,
            "label": label_str,
            "h_max_mm": h_cur,
            "source_kind": mesh["source_kind"],
            "_stl_ref": stl_ref,
            "nodes": sol["nodes"],
            "elements": sol["elements"],
            "dofs": sol["dofs"],
            "fixed_node_count": sol["fixed_node_count"],
            "meshed_volume_mm3": sol["meshed_volume_mm3"],
            "max_displacement_mm": sol["max_displacement_mm"],
            "engineering_vm_mpa": sol["engineering_vm_mpa"],
            "raw_peak_vm_mpa": sol["raw_peak_vm_mpa"],
            "interior_peak_vm_mpa": sol["interior_peak_vm_mpa"],
            "vol_p995_vm_mpa": sol["vol_p995_vm_mpa"],
            "equilibrium_rel_err": sol["equilibrium_rel_err"],
            "free_dof_residual": sol["free_dof_residual"],
            "resultant_residual": sol["resultant_residual"],
            "solve_s": sol["solve_s"],
        }
        return lvl_row, mesh, {**sol, "_bc_summary": bcs["bc_summary"]}

    for idx, sc in enumerate(scales, 1):
        lbl = ("coarse", "medium", "fine")[min(idx - 1, 2)]
        lvl_row, mesh, sol = _run_level(idx, lbl, h0 * sc, idx == len(scales))
        bc_summary = sol.pop("_bc_summary")
        if levels:
            p_row = levels[-1]
            lvl_row["disp_change_pct"] = round(
                abs(lvl_row["max_displacement_mm"] - p_row["max_displacement_mm"])
                / max(lvl_row["max_displacement_mm"], 1e-9) * 100.0,
                3,
            )
            lvl_row["stress_change_pct"] = round(
                abs(lvl_row["engineering_vm_mpa"] - p_row["engineering_vm_mpa"])
                / max(lvl_row["engineering_vm_mpa"], 1e-9) * 100.0,
                3,
            )
        else:
            lvl_row["disp_change_pct"] = None
            lvl_row["stress_change_pct"] = None
        levels.append(lvl_row)
        finest_mesh = mesh
        finest_res = sol

    assert finest_mesh is not None and finest_res is not None
    prev = levels[-2]
    curr = levels[-1]
    disp_chg = abs(curr["max_displacement_mm"] - prev["max_displacement_mm"]) / max(curr["max_displacement_mm"], 1e-9) * 100.0
    stress_chg = abs(curr["engineering_vm_mpa"] - prev["engineering_vm_mpa"]) / max(curr["engineering_vm_mpa"], 1e-9) * 100.0

    # Adaptive 4th refinement pass if close to convergence and still well inside our RAM/DOF budget
    if (disp_chg > CONVERGENCE_TOL_PCT or stress_chg > CONVERGENCE_TOL_PCT) and curr["dofs"] < int(MAX_DOFS_PER_LEVEL * 0.60):
        lvl4, mesh4, sol4 = _run_level(len(levels) + 1, "fine_adaptive", curr["h_max_mm"] * 0.78, True)
        bc_summary = sol4.pop("_bc_summary")
        lvl4["disp_change_pct"] = round(
            abs(lvl4["max_displacement_mm"] - curr["max_displacement_mm"])
            / max(lvl4["max_displacement_mm"], 1e-9) * 100.0,
            3,
        )
        lvl4["stress_change_pct"] = round(
            abs(lvl4["engineering_vm_mpa"] - curr["engineering_vm_mpa"])
            / max(lvl4["engineering_vm_mpa"], 1e-9) * 100.0,
            3,
        )
        levels.append(lvl4)
        finest_mesh = mesh4
        finest_res = sol4
        prev = levels[-2]
        curr = levels[-1]
        disp_chg = abs(curr["max_displacement_mm"] - prev["max_displacement_mm"]) / max(curr["max_displacement_mm"], 1e-9) * 100.0
        stress_chg = abs(curr["engineering_vm_mpa"] - prev["engineering_vm_mpa"]) / max(curr["engineering_vm_mpa"], 1e-9) * 100.0
    eq_ok = float(curr["equilibrium_rel_err"]) <= EQUILIBRIUM_TOL
    # Strict honesty guard: require genuine mesh refinement (>= +12% elements or DOFs) between last two levels!
    refinement_ok = bool(
        curr["dofs"] >= int(prev["dofs"] * 1.12) or curr["elements"] >= int(prev["elements"] * 1.12)
    )
    mesh_converged = bool(disp_chg <= CONVERGENCE_TOL_PCT and stress_chg <= CONVERGENCE_TOL_PCT and eq_ok and refinement_ok)
    # Strip private helper field from serialized mesh_levels
    for lv in levels:
        lv.pop("_stl_ref", None)

    eng_vm = float(curr["engineering_vm_mpa"])
    sf_fea = yield_mpa / eng_vm if eng_vm > 1e-9 else 999.0
    raw_sf = yield_mpa / float(curr["raw_peak_vm_mpa"]) if float(curr["raw_peak_vm_mpa"]) > 1e-9 else 999.0
    defl_ok = True
    if max_defl_lim is not None and float(max_defl_lim) > 0:
        defl_ok = float(curr["max_displacement_mm"]) <= float(max_defl_lim)

    # Structural modal & resonance avoidance evaluation (on finest mesh reusing splu(K_ff))
    modal_raw = finest_res.get("modal_analysis") or {}
    f1_hz = modal_raw.get("first_natural_freq_hz")
    req_freqs = []
    if min_freq_lim is not None and float(min_freq_lim) > 0:
        req_freqs.append(float(min_freq_lim))
    if exc_hz is not None and exc_hz > 0:
        req_freqs.append(exc_hz * 1.4)
    min_req_freq = round(max(req_freqs), 2) if req_freqs else None
    resonance_ratio = round(float(f1_hz) / exc_hz, 2) if (f1_hz is not None and exc_hz and exc_hz > 0) else None
    modal_ok = min_req_freq is None or (f1_hz is not None and float(f1_hz) >= min_req_freq)
    modal_summary = {
        "modes": modal_raw.get("modes") or [],
        "first_natural_freq_hz": f1_hz,
        "excitation_hz": round(exc_hz, 2) if exc_hz is not None else None,
        "resonance_ratio": resonance_ratio,
        "min_required_freq_hz": min_req_freq,
        "modal_passed": modal_ok,
        "modal_solve_s": modal_raw.get("modal_solve_s"),
        "total_mass_kg": modal_raw.get("total_mass_kg"),
        "consistent_mass_kg": modal_raw.get("consistent_mass_kg"),
    }

    # Render crisp 2x2 3D Von Mises Stress Contour Sheet (< 180 KB)
    stress_png_path = ""
    if finest_mesh.get("surface_tris") is not None and len(finest_mesh["surface_tris"]) > 0:
        png_out = out_dir / "fea_stress_views.png"
        render_fea_stress_views(
            finest_mesh["nodes"],
            finest_mesh["surface_tris"],
            finest_res["_node_vm"],
            png_out,
            title=title,
            yield_mpa=yield_mpa,
            eng_vm_mpa=eng_vm,
            max_disp_mm=float(curr["max_displacement_mm"]),
            safety_factor=round(min(sf_fea, 999.0), 3),
            mesh_converged=mesh_converged,
            first_freq_hz=f1_hz,
        )
        stress_png_path = str(png_out)

    # Free heavy NumPy arrays immediately
    finest_mesh.clear()
    finest_res.clear()
    gc.collect()

    diagnostics: list[str] = []
    if not eq_ok:
        diagnostics.append(f"力平衡残差 {curr['equilibrium_rel_err']:.2e} 超出 1e-4")
    if not refinement_ok:
        diagnostics.append(f"末两级网格未有效加密（DOFs {prev['dofs']} -> {curr['dofs']}，不足 +12%），建议导出 .STEP 精确 B-rep 后重算")
    if disp_chg > CONVERGENCE_TOL_PCT:
        diagnostics.append(f"位移网格变化 {disp_chg:.2f}% > {CONVERGENCE_TOL_PCT:.1f}%")
    if stress_chg > CONVERGENCE_TOL_PCT:
        diagnostics.append(f"工程应力网格变化 {stress_chg:.2f}% > {CONVERGENCE_TOL_PCT:.1f}%")
    if not defl_ok:
        diagnostics.append(f"3D 有限元最大位移 {curr['max_displacement_mm']:.4f} mm > 限值 {float(max_defl_lim):g} mm")
    if not modal_ok and f1_hz is not None and min_req_freq is not None:
        diagnostics.append(f"一阶固有频率 f1={f1_hz:.1f} Hz < 避振/频率下限 {min_req_freq:.1f} Hz（存在共振风险）")
    if not modal_ok and f1_hz is None:
        diagnostics.append("缺少一阶固有频率，无法验证频率下限")
    if sf_fea < min_sf:
        diagnostics.append(f"工程应力 {eng_vm:.3f} MPa，屈服安全系数 {sf_fea:.3f} < {min_sf:g}")
    if raw_sf < min_sf and sf_fea >= min_sf:
        diagnostics.append(
            f"提示：无圆角尖角/约束边界局部峰值应力 {curr['raw_peak_vm_mpa']:.1f} MPa（局部 SF={raw_sf:.2f}），建议制造时按 GB/T 6403.4 加过渡圆角。"
        )

    receipt: dict[str, Any] = {
        "schema_version": 2,
        "id": f"fea_c3d10_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}",
        "ran_at": _utc_now(),
        "backend": "gmsh_occ_c3d10_scipy_direct",
        "element_type": "C3D10 (10-node quadratic tetrahedron, 4-pt Gauss / 14-pt consistent mass)",
        "sw_solver_calls": 0,
        "scope": scope,
        "joint_model": (
            f"statically_determinate_component_interface_loads ({part_key})"
            if part_key
            else "monolithic_single_solid"
        ),
        "native_sha256": str(native_sha256).lower(),
        "geometry_source_path": str(gpath),
        "geometry_source_kind": curr["source_kind"],
        "geometry_source_sha256": geom_sha,
        "material_id": str(material["id"]),
        "material_E_mpa": e_mpa,
        "material_poisson": nu,
        "material_yield_mpa": yield_mpa,
        "material_density_kg_m3": density_kg_m3,
        "load_signature": str(load_signature),
        "bc_summary": bc_summary,
        "solver_error": 0,
        "mesh_levels": levels,
        "disp_change_pct": round(disp_chg, 3),
        "stress_change_pct": round(stress_chg, 3),
        "convergence_limit_pct": CONVERGENCE_TOL_PCT,
        "mesh_converged": mesh_converged,
        "max_stress_mpa": round(eng_vm, 3),
        "raw_peak_stress_mpa": round(float(curr["raw_peak_vm_mpa"]), 3),
        "max_displacement_mm": round(float(curr["max_displacement_mm"]), 5),
        "max_allowed_deflection_mm": float(max_defl_lim) if max_defl_lim is not None else None,
        "deflection_passed": defl_ok,
        "safety_factor": round(min(sf_fea, 999.0), 3),
        "raw_peak_safety_factor": round(min(raw_sf, 999.0), 3),
        "min_required_sf": min_sf,
        "safety_factor_passed": sf_fea >= min_sf,
        "modal_analysis": modal_summary,
        "first_natural_freq_hz": f1_hz,
        "modal_passed": modal_ok,
        "equilibrium_rel_err": curr["equilibrium_rel_err"],
        "stress_views_path": stress_png_path,
        "diagnostics": diagnostics,
        "elapsed_s": round(time.perf_counter() - t_all, 2),
    }

    receipt_path = out_dir / "fea_receipt.json"
    png_bytes = Path(stress_png_path).stat().st_size if stress_png_path and Path(stress_png_path).is_file() else 0
    receipt["disk_total_kb"] = 0.0
    tmp = receipt_path.with_suffix(".json.tmp")
    raw_json = json.dumps(receipt, ensure_ascii=False, indent=2).encode("utf-8")
    receipt["disk_total_kb"] = round((len(raw_json) + png_bytes) / 1024.0, 1)
    tmp.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(receipt_path)
    receipt["receipt_path"] = str(receipt_path)
    return receipt
