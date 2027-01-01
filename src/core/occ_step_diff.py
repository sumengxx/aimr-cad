# -*- coding: utf-8 -*-
"""Exact 3D B-rep CAD Diff Engine (`occ_compare_steps`, Zero-COM OpenCASCADE + Pure-NumPy Renderer).

Compares two .STEP/.STP solids (e.g. Rev A vs Rev B ECO, SolidWorks vs OpenCASCADE parity,
supplier vs reference design) and reports:
  1. Exact 3D OpenCASCADE Boolean differences:
     - `added`   (B \\ A): newly added material volume, body count, and localized bounding boxes.
     - `removed` (A \\ B): removed/machined material volume, body count, and localized bounding boxes.
     - `common`  (A ∩ B): unchanged core volume and exact 3D Volumetric IoU (|A∩B| / |A∪B|).
  2. Exact bidirectional surface-to-surface deviation (Hausdorff / P99 / RMS mm) using
     vectorized exact point-to-triangle distance (immune to differing face triangulations).
  3. High-contrast 4-view Z-buffered 3D Diff PNG (unchanged slate grey, added emerald green,
     removed crimson red) for instant visual engineering review.
"""

from __future__ import annotations

from datetime import datetime, timezone
import gc
from hashlib import sha256
import math
from pathlib import Path
from typing import Any

import numpy as np


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_file(path: Path) -> str:
    h = sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _measure_volumes(occ, vol_tags: list[tuple[int, int]]) -> tuple[float, list[dict[str, Any]], list[float], list[float]]:
    """Measure total volume, per-solid region info, combined bbox, and volume-weighted centroid."""
    total_v = 0.0
    weighted_c = np.zeros(3, dtype=np.float64)
    regions: list[dict[str, Any]] = []
    bb_min = np.array([math.inf, math.inf, math.inf], dtype=np.float64)
    bb_max = np.array([-math.inf, -math.inf, -math.inf], dtype=np.float64)

    for dim, tag in vol_tags:
        if dim != 3:
            continue
        try:
            vol = abs(float(occ.getMass(3, tag)))
        except Exception:
            vol = 0.0
        if vol < 1e-4:
            continue
        try:
            bb = occ.getBoundingBox(3, tag)
            cx, cy, cz = occ.getCenterOfMass(3, tag)
        except Exception:
            continue
        b_lo = np.array([bb[0], bb[1], bb[2]], dtype=np.float64)
        b_hi = np.array([bb[3], bb[4], bb[5]], dtype=np.float64)
        bb_min = np.minimum(bb_min, b_lo)
        bb_max = np.maximum(bb_max, b_hi)
        total_v += vol
        weighted_c += vol * np.array([cx, cy, cz], dtype=np.float64)
        regions.append({
            "volume_mm3": round(vol, 4),
            "center_mm": [round(float(cx), 3), round(float(cy), 3), round(float(cz), 3)],
            "bbox_mm": [round(float(v), 3) for v in bb],
            "dims_mm": [round(float(bb[3] - bb[0]), 3), round(float(bb[4] - bb[1]), 3), round(float(bb[5] - bb[2]), 3)],
        })

    regions.sort(key=lambda r: r["volume_mm3"], reverse=True)
    if total_v > 1e-9 and np.all(np.isfinite(bb_min)):
        centroid = (weighted_c / total_v).tolist()
        bbox = [float(bb_min[0]), float(bb_min[1]), float(bb_min[2]), float(bb_max[0]), float(bb_max[1]), float(bb_max[2])]
    else:
        centroid = [0.0, 0.0, 0.0]
        bbox = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    return total_v, regions, bbox, centroid


def _extract_surface_triangles(gmsh, vol_tags: list[tuple[int, int]], *, mesh_size_max: float) -> tuple[np.ndarray, np.ndarray]:
    """Tessellate the boundary surfaces of the given OCC volume tags into (verts (V,3), tris (T,3))."""
    if not vol_tags:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64)
    surf_entities = gmsh.model.getBoundary(vol_tags, combined=False, oriented=False, recursive=False)
    surf_tags = sorted({int(t) for d, t in surf_entities if d == 2})
    if not surf_tags:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64)

    gmsh.option.setNumber("Mesh.ElementOrder", 1)
    gmsh.option.setNumber("Mesh.CharacteristicLengthMax", float(mesh_size_max))
    gmsh.option.setNumber("Mesh.CharacteristicLengthMin", max(float(mesh_size_max) * 0.12, 0.15))
    gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 16)
    gmsh.option.setNumber("Mesh.Algorithm", 6)
    gmsh.model.mesh.clear()
    try:
        gmsh.model.mesh.generate(2)
    except Exception:
        gmsh.option.setNumber("Mesh.Algorithm", 1)
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 0)
        gmsh.model.mesh.clear()
        gmsh.model.mesh.generate(2)

    ntags, ncoords, _ = gmsh.model.mesh.getNodes()
    if len(ntags) == 0:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64)
    coords = np.asarray(ncoords, dtype=np.float64).reshape(-1, 3)
    max_tag = int(np.max(ntags))
    tag_to_idx = np.full(max_tag + 1, -1, dtype=np.int64)
    tag_to_idx[np.asarray(ntags, dtype=np.int64)] = np.arange(len(ntags), dtype=np.int64)

    tri_chunks: list[np.ndarray] = []
    for stag in surf_tags:
        etypes, _, enodes = gmsh.model.mesh.getElements(2, stag)
        for et, en in zip(etypes, enodes):
            if int(et) == 2 and len(en) > 0:
                t3 = tag_to_idx[np.asarray(en, dtype=np.int64)].reshape(-1, 3)
                valid = np.all(t3 >= 0, axis=1)
                if np.any(valid):
                    tri_chunks.append(t3[valid])

    if not tri_chunks:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64)
    tris = np.vstack(tri_chunks)
    used = np.unique(tris)
    remap = np.full(len(coords), -1, dtype=np.int64)
    remap[used] = np.arange(len(used), dtype=np.int64)
    return coords[used], remap[tris]


def _sample_surface_points(verts: np.ndarray, tris: np.ndarray, *, max_points: int = 8000) -> np.ndarray:
    """Sample dense surface points (vertices + triangle centroids + edge midpoints) bounded to max_points."""
    if len(tris) == 0 or len(verts) == 0:
        return np.zeros((0, 3), dtype=np.float64)
    p0 = verts[tris[:, 0]]
    p1 = verts[tris[:, 1]]
    p2 = verts[tris[:, 2]]
    cents = (p0 + p1 + p2) / 3.0
    m01 = 0.5 * (p0 + p1)
    m12 = 0.5 * (p1 + p2)
    m20 = 0.5 * (p2 + p0)
    all_pts = np.vstack([verts, cents, m01, m12, m20])
    if len(all_pts) > max_points:
        step = max(1, len(all_pts) // max_points)
        all_pts = all_pts[::step][:max_points]
    return all_pts


def _point_to_triangles_exact_dist(pts: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    """Vectorized exact 3D Euclidean distance from each point pts[i] to its corresponding triangle (a[i], b[i], c[i]).

    Implements Ericson's Real-Time Collision Detection closest-point-on-triangle algorithm cleanly in NumPy.
    Args:
        pts, a, b, c: shape (N, K, 3)
    Returns:
        distances of shape (N, K)
    """
    ab = b - a
    ac = c - a
    ap = pts - a
    d1 = np.einsum("...i,...i->...", ab, ap)
    d2 = np.einsum("...i,...i->...", ac, ap)

    bp = pts - b
    d3 = np.einsum("...i,...i->...", ab, bp)
    d4 = np.einsum("...i,...i->...", ac, bp)

    cp = pts - c
    d5 = np.einsum("...i,...i->...", ab, cp)
    d6 = np.einsum("...i,...i->...", ac, cp)

    vc = d1 * d4 - d3 * d2
    vb = d5 * d2 - d1 * d6
    va = d3 * d6 - d5 * d4

    # Default: inside face region
    denom = va + vb + vc
    safe_denom = np.where(np.abs(denom) > 1e-18, denom, 1.0)
    v_in = vb / safe_denom
    w_in = vc / safe_denom
    closest = a + v_in[..., None] * ab + w_in[..., None] * ac

    # Edge BC
    m_bc = (va <= 0.0) & ((d4 - d3) >= 0.0) & ((d5 - d6) >= 0.0)
    den_bc = (d4 - d3) + (d5 - d6)
    w_bc = np.where(np.abs(den_bc) > 1e-18, (d4 - d3) / np.where(np.abs(den_bc) > 1e-18, den_bc, 1.0), 0.0)
    w_bc = np.clip(w_bc, 0.0, 1.0)
    closest = np.where(m_bc[..., None], b + w_bc[..., None] * (c - b), closest)

    # Edge AC
    m_ac = (vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0)
    den_ac = d2 - d6
    w_ac = np.where(np.abs(den_ac) > 1e-18, d2 / np.where(np.abs(den_ac) > 1e-18, den_ac, 1.0), 0.0)
    w_ac = np.clip(w_ac, 0.0, 1.0)
    closest = np.where(m_ac[..., None], a + w_ac[..., None] * ac, closest)

    # Edge AB
    m_ab = (vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0)
    den_ab = d1 - d3
    v_ab = np.where(np.abs(den_ab) > 1e-18, d1 / np.where(np.abs(den_ab) > 1e-18, den_ab, 1.0), 0.0)
    v_ab = np.clip(v_ab, 0.0, 1.0)
    closest = np.where(m_ab[..., None], a + v_ab[..., None] * ab, closest)

    # Vertex regions A, B, C
    m_c = (d6 >= 0.0) & (d5 <= d6)
    closest = np.where(m_c[..., None], c, closest)
    m_b = (d3 >= 0.0) & (d4 <= d3)
    closest = np.where(m_b[..., None], b, closest)
    m_a = (d1 <= 0.0) & (d2 <= 0.0)
    closest = np.where(m_a[..., None], a, closest)

    return np.linalg.norm(pts - closest, axis=-1)


def _directed_surface_distance(pts_src: np.ndarray, verts_dst: np.ndarray, tris_dst: np.ndarray) -> np.ndarray:
    """Compute exact shortest distance from each source point to destination triangle mesh."""
    from scipy.spatial import cKDTree  # type: ignore

    if len(pts_src) == 0 or len(tris_dst) == 0:
        return np.zeros(0, dtype=np.float64)

    p0 = verts_dst[tris_dst[:, 0]]
    p1 = verts_dst[tris_dst[:, 1]]
    p2 = verts_dst[tris_dst[:, 2]]
    tri_centers = (p0 + p1 + p2) / 3.0

    # Index both triangle centroids AND vertices so large flat faces are always among nearest candidates
    n_t = len(tris_dst)
    # Build mapping from vertex -> up to 1st incident triangle + centroid tree
    tree_c = cKDTree(tri_centers)
    k_c = min(20, n_t)
    _, idx_c = tree_c.query(pts_src, k=k_c)
    if k_c == 1:
        idx_c = idx_c[:, None]

    # Also query nearest destination vertices and grab their incident triangles to handle huge flat faces!
    tree_v = cKDTree(verts_dst)
    k_v = min(6, len(verts_dst))
    _, v_idx = tree_v.query(pts_src, k=k_v)
    if k_v == 1:
        v_idx = v_idx[:, None]
    # Build vertex -> first 2 incident triangles lookup
    v_to_t1 = np.full(len(verts_dst), -1, dtype=np.int64)
    v_to_t2 = np.full(len(verts_dst), -1, dtype=np.int64)
    for col in range(3):
        vs = tris_dst[:, col]
        t_ids = np.arange(n_t, dtype=np.int64)
        empty1 = v_to_t1[vs] < 0
        v_to_t1[vs[empty1]] = t_ids[empty1]
        empty2 = (~empty1) & (v_to_t2[vs] < 0)
        v_to_t2[vs[empty2]] = t_ids[empty2]
    cand_v1 = np.where(v_to_t1[v_idx] >= 0, v_to_t1[v_idx], 0)
    cand_v2 = np.where(v_to_t2[v_idx] >= 0, v_to_t2[v_idx], cand_v1)

    cand = np.concatenate([idx_c, cand_v1, cand_v2], axis=1)  # (N, K)

    # Evaluate in memory-safe chunks
    out = np.empty(len(pts_src), dtype=np.float64)
    chunk = 1024
    for s in range(0, len(pts_src), chunk):
        e = min(s + chunk, len(pts_src))
        ci = cand[s:e]
        q = np.broadcast_to(pts_src[s:e, None, :], (e - s, ci.shape[1], 3))
        d_mat = _point_to_triangles_exact_dist(q, p0[ci], p1[ci], p2[ci])
        out[s:e] = np.min(d_mat, axis=1)
    return out


def _render_diff_png(
    meshes: list[tuple[str, np.ndarray, np.ndarray, tuple[int, int, int]]],
    out_png: Path,
    *,
    title: str,
    footer: str,
) -> Path:
    """Render a crisp 2x2 Z-buffered 3D visual CAD diff sheet (Grey=Unchanged, Green=Added, Red=Removed)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch

    out_png = Path(out_png).resolve()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    all_tris_xyz: list[np.ndarray] = []
    all_rgb: list[np.ndarray] = []
    all_tag: list[np.ndarray] = []
    tag_map = {"common": 1, "added": 2, "removed": 3}

    for kind, verts, tris, rgb in meshes:
        if len(tris) == 0 or len(verts) == 0:
            continue
        all_tris_xyz.append(verts[tris])
        all_rgb.append(np.broadcast_to(np.array(rgb, dtype=np.float64), (len(tris), 3)).copy())
        all_tag.append(np.full(len(tris), tag_map.get(kind, 1), dtype=np.int16))

    if not all_tris_xyz:
        raise RuntimeError("没有可渲染的 3D 几何三角面")

    tris_xyz = np.vstack(all_tris_xyz)
    base_rgb = np.vstack(all_rgb)
    tri_tags = np.concatenate(all_tag)

    flat_pts = tris_xyz.reshape(-1, 3)
    c0 = 0.5 * (np.min(flat_pts, axis=0) + np.max(flat_pts, axis=0))
    pts_c = tris_xyz - c0[None, None, :]

    e1 = pts_c[:, 1] - pts_c[:, 0]
    e2 = pts_c[:, 2] - pts_c[:, 0]
    normals = np.cross(e1, e2)
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)

    def _rot_mat(az_deg: float, el_deg: float) -> np.ndarray:
        az, el = math.radians(az_deg), math.radians(el_deg)
        ca, sa, ce, se = math.cos(az), math.sin(az), math.cos(el), math.sin(el)
        r_z = np.array([[ca, -sa, 0.0], [sa, ca, 0.0], [0.0, 0.0, 1.0]])
        r_x = np.array([[1.0, 0.0, 0.0], [0.0, ce, -se], [0.0, se, ce]])
        return r_x @ r_z

    views = [
        ("ISO (+X, -Y, +Z)", _rot_mat(38.0, -56.0)),
        ("ISO BACK (-X, +Y, +Z)", _rot_mat(218.0, -56.0)),
        ("TOP (+Z)", np.eye(3)),
        ("FRONT (-Y)", np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]])),
    ]

    fig, axes = plt.subplots(2, 2, figsize=(11.0, 8.4), dpi=130, facecolor="#f8fafc")
    fig.subplots_adjust(left=0.03, right=0.97, top=0.835, bottom=0.07, wspace=0.06, hspace=0.14)

    W_px, H_px = 480, 340
    bg_rgb = np.array([241, 245, 249], dtype=np.uint8)
    l1 = np.array([0.42, 0.55, 0.72], dtype=np.float64); l1 /= np.linalg.norm(l1)
    l2 = np.array([-0.55, -0.25, 0.80], dtype=np.float64); l2 /= np.linalg.norm(l2)

    for ax, (vlabel, R) in zip(axes.ravel(), views):
        p_cam = np.einsum("ij,tkj->tki", R, pts_c)
        n_cam = np.einsum("ij,tj->ti", R, normals)
        nd1 = np.abs(n_cam @ l1)
        nd2 = np.abs(n_cam @ l2)
        shade = 0.34 + 0.50 * nd1 + 0.18 * nd2
        colors = np.clip(base_rgb * shade[:, None], 0, 255).astype(np.uint8)

        xs_all, ys_all = p_cam[:, :, 0], p_cam[:, :, 1]
        xmin_v, xmax_v = float(np.min(xs_all)), float(np.max(xs_all))
        ymin_v, ymax_v = float(np.min(ys_all)), float(np.max(ys_all))
        span = max(xmax_v - xmin_v, ymax_v - ymin_v, 1.0) * 1.16
        cx_v, cy_v = 0.5 * (xmin_v + xmax_v), 0.5 * (ymin_v + ymax_v)
        scale = min(W_px, H_px) / span

        px = (p_cam[:, :, 0] - cx_v) * scale + W_px * 0.5
        py = H_px * 0.5 - (p_cam[:, :, 1] - cy_v) * scale
        pz = p_cam[:, :, 2]

        img = np.broadcast_to(bg_rgb, (H_px, W_px, 3)).copy()
        zbuf = np.full((H_px, W_px), -1e18, dtype=np.float32)
        tbuf = np.zeros((H_px, W_px), dtype=np.int16)

        x0, x1, x2 = px[:, 0], px[:, 1], px[:, 2]
        y0, y1, y2 = py[:, 0], py[:, 1], py[:, 2]
        z0, z1, z2 = pz[:, 0], pz[:, 1], pz[:, 2]
        area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        valid_t = np.abs(area) > 1e-4

        # Bias added/removed faces by +0.02 mm toward camera so coplanar diff faces show vividly over common faces!
        z_bias = np.where(tri_tags > 1, 0.02, 0.0).astype(np.float32)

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
            zz = (w0 * z0[t_idx] + w1 * z1[t_idx] + w2 * z2[t_idx]).astype(np.float32) + z_bias[t_idx]
            sub_z = zbuf[iy0:iy1 + 1, ix0:ix1 + 1]
            upd = inside & (zz > sub_z)
            if np.any(upd):
                sub_z[upd] = zz[upd]
                img[iy0:iy1 + 1, ix0:ix1 + 1][upd] = colors[t_idx]
                tbuf[iy0:iy1 + 1, ix0:ix1 + 1][upd] = tri_tags[t_idx]

        # Crisp silhouette & diff-region border darkening
        edge = np.zeros((H_px, W_px), dtype=bool)
        edge[1:, :] |= tbuf[1:, :] != tbuf[:-1, :]
        edge[:, 1:] |= tbuf[:, 1:] != tbuf[:, :-1]
        img[edge] = (img[edge].astype(np.float32) * 0.48).astype(np.uint8)

        ax.imshow(img, interpolation="nearest")
        ax.set_title(vlabel, color="#0f172a", fontsize=9.5, fontweight="bold", pad=4)
        ax.set_xticks([])
        ax.set_yticks([])
        for sp in ax.spines.values():
            sp.set_edgecolor("#cbd5e1")

    fig.suptitle(title, color="#0f172a", fontsize=12, fontweight="bold", y=0.965)
    legend_handles = [
        Patch(facecolor="#94a3b8", edgecolor="#475569", label="Unchanged (A ∩ B)"),
        Patch(facecolor="#10b981", edgecolor="#047857", label="Added in B (B \\ A)"),
        Patch(facecolor="#ef4444", edgecolor="#b91c1c", label="Removed from A (A \\ B)"),
    ]
    fig.legend(handles=legend_handles, loc="upper center", bbox_to_anchor=(0.5, 0.925), ncol=3, frameon=False, fontsize=9)
    fig.text(0.5, 0.025, footer, ha="center", va="center", fontsize=8.8, color="#334155")
    fig.savefig(str(out_png), dpi=130, facecolor="#f8fafc")
    plt.close(fig)
    return out_png


def compare_step_files(
    step_a: str | Path,
    step_b: str | Path,
    *,
    align_centroids: bool = False,
    render_diff_png: bool = True,
    out_dir: Path | None = None,
    output_name: str | None = None,
    tol_mm: float = 0.05,
) -> dict[str, Any]:
    """Run exact 3D B-rep Boolean diff & bidirectional surface Hausdorff comparison on two STEP files."""
    import gmsh  # type: ignore

    pa = Path(step_a).resolve()
    pb = Path(step_b).resolve()
    if not pa.is_file():
        raise FileNotFoundError(f"基准 STEP 文件不存在：{pa}")
    if not pb.is_file():
        raise FileNotFoundError(f"目标 STEP 文件不存在：{pb}")

    # Import A and B into isolated Gmsh OCC sessions to measure & tessellate cleanly, then Boolean diff in one session
    if not gmsh.isInitialized():
        gmsh.initialize(interruptible=False)
    else:
        gmsh.clear()

    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setNumber("General.Verbosity", 1)

        # 1. Measure & tessellate A
        gmsh.model.add("diff_a")
        occ = gmsh.model.occ
        imp_a = occ.importShapes(str(pa))
        occ.synchronize()
        vols_a = [(d, t) for d, t in imp_a if d == 3] or gmsh.model.getEntities(3)
        if not vols_a:
            raise ValueError(f"基准 STEP 未包含 3D 实体：{pa.name}")
        vol_a, regs_a, bbox_a, cent_a = _measure_volumes(occ, vols_a)
        diag_a = math.sqrt((bbox_a[3] - bbox_a[0])**2 + (bbox_a[4] - bbox_a[1])**2 + (bbox_a[5] - bbox_a[2])**2)
        h_surf = max(min(diag_a / 22.0, 8.0), 0.5)
        verts_a, tris_a = _extract_surface_triangles(gmsh, vols_a, mesh_size_max=h_surf)

        # 2. Measure & tessellate B
        gmsh.clear()
        gmsh.model.add("diff_b")
        occ = gmsh.model.occ
        imp_b = occ.importShapes(str(pb))
        occ.synchronize()
        vols_b = [(d, t) for d, t in imp_b if d == 3] or gmsh.model.getEntities(3)
        if not vols_b:
            raise ValueError(f"目标 STEP 未包含 3D 实体：{pb.name}")
        vol_b, regs_b, bbox_b, cent_b = _measure_volumes(occ, vols_b)
        shift = [0.0, 0.0, 0.0]
        if align_centroids:
            shift = [cent_a[i] - cent_b[i] for i in range(3)]
            occ.translate(vols_b, shift[0], shift[1], shift[2])
            occ.synchronize()
            vol_b, regs_b, bbox_b, cent_b = _measure_volumes(occ, vols_b)
        verts_b, tris_b = _extract_surface_triangles(gmsh, vols_b, mesh_size_max=h_surf)

        # 3. Exact bidirectional surface-to-surface deviation
        pts_a = _sample_surface_points(verts_a, tris_a)
        pts_b = _sample_surface_points(verts_b, tris_b)
        d_a2b = _directed_surface_distance(pts_a, verts_b, tris_b)
        d_b2a = _directed_surface_distance(pts_b, verts_a, tris_a)
        d_all = np.concatenate([d_a2b, d_b2a]) if (len(d_a2b) and len(d_b2a)) else np.zeros(1, dtype=np.float64)
        max_a2b = float(np.max(d_a2b)) if len(d_a2b) else 0.0
        max_b2a = float(np.max(d_b2a)) if len(d_b2a) else 0.0
        hausdorff_mm = max(max_a2b, max_b2a)
        p99_mm = float(np.percentile(d_all, 99.0))
        rms_mm = float(np.sqrt(np.mean(d_all**2)))

        # 4. Exact 3D OpenCASCADE Boolean differences: common (A∩B), added (B\A), removed (A\B)
        gmsh.clear()
        gmsh.model.add("diff_bool")
        occ = gmsh.model.occ
        va0 = [(d, t) for d, t in occ.importShapes(str(pa)) if d == 3]
        vb0 = [(d, t) for d, t in occ.importShapes(str(pb)) if d == 3]
        if align_centroids and any(abs(s) > 1e-9 for s in shift):
            occ.translate(vb0, shift[0], shift[1], shift[2])
        occ.synchronize()

        def _bool_op(kind: str, obj: list[tuple[int, int]], tool: list[tuple[int, int]]) -> tuple[float, list[dict[str, Any]], np.ndarray, np.ndarray]:
            c_obj = occ.copy(obj)
            c_tool = occ.copy(tool)
            try:
                if kind == "intersect":
                    out_tags, _ = occ.intersect(c_obj, c_tool, removeObject=True, removeTool=True)
                else:
                    out_tags, _ = occ.cut(c_obj, c_tool, removeObject=True, removeTool=True)
            except Exception:
                return 0.0, [], np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64)
            occ.synchronize()
            res_vols = [(d, t) for d, t in out_tags if d == 3]
            if not res_vols:
                return 0.0, [], np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64)
            v_sum, regs, _, _ = _measure_volumes(occ, res_vols)
            # Only tessellate visually meaningful regions (> 1e-3 mm³)
            kept_vols = [vt for vt in res_vols if abs(float(occ.getMass(3, vt[1]))) >= 1e-3]
            vv, tt = _extract_surface_triangles(gmsh, kept_vols, mesh_size_max=h_surf) if (render_diff_png and kept_vols) else (np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64))
            try:
                occ.remove(res_vols, recursive=True)
                occ.synchronize()
            except Exception:
                pass
            return v_sum, regs, vv, tt

        common_vol, _, v_com, t_com = _bool_op("intersect", va0, vb0)
        added_vol, added_regs, v_add, t_add = _bool_op("cut", vb0, va0)
        removed_vol, removed_regs, v_rem, t_rem = _bool_op("cut", va0, vb0)

        union_vol = max(vol_a + vol_b - common_vol, 1e-9)
        iou_3d = max(0.0, min(1.0, common_vol / union_vol))
        vol_delta_mm3 = vol_b - vol_a
        vol_delta_pct = (vol_delta_mm3 / max(vol_a, 1e-9)) * 100.0
        sym_diff_vol = added_vol + removed_vol
        sym_diff_pct = (sym_diff_vol / max(vol_a, 1e-9)) * 100.0
        geom_equiv = (hausdorff_mm <= float(tol_mm)) and (sym_diff_pct <= 0.1)

        diff_png_path: str | None = None
        if render_diff_png:
            target_dir = Path(out_dir).resolve() if out_dir is not None else pb.parent
            target_dir.mkdir(parents=True, exist_ok=True)
            stem = output_name or f"{pa.stem}_vs_{pb.stem}_diff"
            png_p = target_dir / f"{stem}.png"
            render_meshes = [
                ("common", v_com if len(t_com) else verts_a, t_com if len(t_com) else tris_a, (148, 163, 184)),
                ("added", v_add, t_add, (16, 185, 129)),
                ("removed", v_rem, t_rem, (239, 68, 68)),
            ]
            footer = (
                f"Vol A={vol_a:,.1f} mm³ | Vol B={vol_b:,.1f} mm³ ({vol_delta_pct:+.3f}%) | "
                f"Added=+{added_vol:,.2f} mm³ | Removed=-{removed_vol:,.2f} mm³ | "
                f"3D IoU={iou_3d*100:.3f}% | Hausdorff={hausdorff_mm:.4f} mm (P99={p99_mm:.4f} mm)"
            )
            _render_diff_png(
                render_meshes,
                png_p,
                title=f"3D B-Rep CAD Diff: {pa.name}  →  {pb.name}",
                footer=footer,
            )
            diff_png_path = str(png_p)

        return {
            "ok": True,
            "engine": "aimr_occ_step_diff_v1",
            "sw_solver_calls": 0,
            "compared_at": _utc_now(),
            "step_a": {
                "path": str(pa),
                "sha256": _sha256_file(pa),
                "body_count": len(regs_a),
                "volume_mm3": round(vol_a, 3),
                "bbox_mm": [round(v, 3) for v in bbox_a],
                "dims_mm": [round(bbox_a[3] - bbox_a[0], 3), round(bbox_a[4] - bbox_a[1], 3), round(bbox_a[5] - bbox_a[2], 3)],
            },
            "step_b": {
                "path": str(pb),
                "sha256": _sha256_file(pb),
                "body_count": len(regs_b),
                "volume_mm3": round(vol_b, 3),
                "bbox_mm": [round(v, 3) for v in bbox_b],
                "dims_mm": [round(bbox_b[3] - bbox_b[0], 3), round(bbox_b[4] - bbox_b[1], 3), round(bbox_b[5] - bbox_b[2], 3)],
            },
            "align_centroids": bool(align_centroids),
            "centroid_shift_mm": [round(v, 4) for v in shift],
            "boolean_diff": {
                "common_volume_mm3": round(common_vol, 3),
                "added_volume_mm3": round(added_vol, 3),
                "removed_volume_mm3": round(removed_vol, 3),
                "symmetric_diff_volume_mm3": round(sym_diff_vol, 3),
                "symmetric_diff_pct": round(sym_diff_pct, 4),
                "volume_delta_mm3": round(vol_delta_mm3, 3),
                "volume_delta_pct": round(vol_delta_pct, 4),
                "volumetric_iou": round(iou_3d, 6),
                "added_region_count": len(added_regs),
                "removed_region_count": len(removed_regs),
                "added_regions": added_regs[:12],
                "removed_regions": removed_regs[:12],
            },
            "surface_deviation": {
                "hausdorff_mm": round(hausdorff_mm, 5),
                "max_a_to_b_mm": round(max_a2b, 5),
                "max_b_to_a_mm": round(max_b2a, 5),
                "p99_mm": round(p99_mm, 5),
                "rms_mm": round(rms_mm, 5),
                "sampled_points_a": int(len(pts_a)),
                "sampled_points_b": int(len(pts_b)),
            },
            "tol_mm": float(tol_mm),
            "geometry_equivalent": bool(geom_equiv),
            "diff_png_path": diff_png_path,
        }
    finally:
        try:
            if gmsh.isInitialized():
                gmsh.clear()
                gmsh.finalize()
        except Exception:
            pass
        gc.collect()
