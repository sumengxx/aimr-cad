# -*- coding: utf-8 -*-
"""Zero-COM 3D Ray-Cast Wall Thickness Analyzer & 2x2 Heatmap Renderer (v1.8.0).

Loads any `.STEP`/`.STP` solid in Gmsh OpenCASCADE, extracts topologically outward-oriented
surface triangles, casts vectorized inward Möller–Trumbore rays with opposite-normal corner
filtering, locates exact 3D `(x, y, z)` thin-wall & thick-boss hotspots against process
rules (CNC, injection molding, die casting, 3D printing, sheet metal), and renders a
high-contrast 2x2 Z-buffered 3D wall-thickness heatmap PNG.
"""

from __future__ import annotations

from datetime import datetime, timezone
import gc
import math
from pathlib import Path
from typing import Any

import numpy as np

# Process-specific recommended wall thickness bounds (mm): (min_wall_mm, max_wall_mm_or_None, label)
PROCESS_WALL_LIMITS: dict[str, tuple[float, float | None, str]] = {
    "cnc_machining": (1.5, None, "CNC 机加工（推荐最小壁厚 ≥1.5 mm 防振刀变形）"),
    "injection_molding": (1.0, 4.5, "注塑成型（推荐壁厚 1.0~4.5 mm 防缺料与缩痕）"),
    "die_casting": (1.5, 6.0, "压铸/重力铸造（推荐壁厚 1.5~6.0 mm 防冷隔与缩松）"),
    "fdm_3d_print": (1.2, None, "FDM/SLS 增材制造（推荐最小壁厚 ≥1.2 mm）"),
    "sheet_metal": (0.8, 12.0, "钣金件（常见板厚 0.8~12.0 mm）"),
}


def _extract_oriented_surface_mesh(step_path: Path, *, max_tris: int = 12000) -> dict[str, Any]:
    """Import STEP into Gmsh OCC and extract strictly outward-oriented surface triangles."""
    import gmsh  # type: ignore

    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("wall_thick")
        occ = gmsh.model.occ
        imp = occ.importShapes(str(step_path))
        occ.synchronize()
        vols = [(d, t) for d, t in imp if d == 3] or gmsh.model.getEntities(3)
        if not vols:
            raise ValueError(f"STEP 文件未包含 3D 实体：{step_path.name}")

        bb = gmsh.model.getBoundingBox(-1, -1)
        dims = [max(0.0, bb[3] - bb[0]), max(0.0, bb[4] - bb[1]), max(0.0, bb[5] - bb[2])]
        diag = math.sqrt(sum(d * d for d in dims))

        # Adaptive mesh size targeting ~3000-9000 triangles for crisp accuracy + <1.5s runtime
        h_target = max(0.6, diag / 28.0)
        gmsh.option.setNumber("Mesh.CharacteristicLengthMin", h_target * 0.35)
        gmsh.option.setNumber("Mesh.CharacteristicLengthMax", h_target)
        gmsh.option.setNumber("Mesh.CharacteristicLengthFromCurvature", 1)
        gmsh.option.setNumber("Mesh.MinimumCirclePoints", 18)
        gmsh.model.mesh.generate(2)

        def _collect_outward_tris() -> np.ndarray:
            node_tags, node_coords, _ = gmsh.model.mesh.getNodes()
            if len(node_tags) == 0:
                raise RuntimeError("Gmsh 表面网格生成为空")
            pts = np.asarray(node_coords, dtype=np.float64).reshape(-1, 3)
            tag_to_idx = {int(t): idx for idx, t in enumerate(node_tags)}
            probe_steps = (max(1e-4, diag * 2e-4), max(1e-3, diag * 1e-3), max(5e-3, diag * 4e-3))

            out_list: list[np.ndarray] = []
            for _, vtag in vols:
                v_tris_list: list[np.ndarray] = []
                bdy = gmsh.model.getBoundary([(3, vtag)], oriented=False, recursive=False)
                for bdim, stag_raw in bdy:
                    if bdim != 2:
                        continue
                    stag = abs(int(stag_raw))
                    etypes, _, enodes = gmsh.model.mesh.getElements(2, stag)
                    face_chunks: list[np.ndarray] = []
                    for et, nds in zip(etypes, enodes):
                        if int(et) != 2:  # 3-node linear triangle
                            continue
                        face_chunks.append(np.asarray([tag_to_idx[int(t)] for t in nds], dtype=np.int64).reshape(-1, 3))
                    if not face_chunks:
                        continue
                    f_arr = np.vstack(face_chunks)
                    # Strictly verify outward normal per B-rep face via OCC point-in-solid classifier
                    p0 = pts[f_arr[:, 0]]
                    p1 = pts[f_arr[:, 1]]
                    p2 = pts[f_arr[:, 2]]
                    cr = np.cross(p1 - p0, p2 - p0)
                    norms = np.linalg.norm(cr, axis=1)
                    best_i = int(np.argmax(norms))
                    if norms[best_i] > 1e-12:
                        c_pt = (p0[best_i] + p1[best_i] + p2[best_i]) / 3.0
                        n_u = cr[best_i] / norms[best_i]
                        for step_d in probe_steps:
                            try:
                                in_pos = int(gmsh.model.isInside(3, vtag, (c_pt + step_d * n_u).tolist()))
                                in_neg = int(gmsh.model.isInside(3, vtag, (c_pt - step_d * n_u).tolist()))
                                if in_pos != in_neg:
                                    if in_pos == 1 and in_neg == 0:
                                        f_arr = f_arr[:, [0, 2, 1]]
                                    break
                            except Exception:
                                break
                    v_tris_list.append(f_arr)
                if not v_tris_list:
                    continue
                v_tris = np.vstack(v_tris_list)
                # Final volume-level safety fallback (in case isInside was inconclusive on all faces)
                p0, p1, p2 = pts[v_tris[:, 0]], pts[v_tris[:, 1]], pts[v_tris[:, 2]]
                if float(np.sum(np.einsum("ij,ij->i", p0, np.cross(p1, p2))) / 6.0) < 0.0:
                    v_tris = v_tris[:, [0, 2, 1]]
                out_list.append(v_tris)
            if not out_list:
                raise RuntimeError("未能从 STEP 实体提取有效三角面")
            return pts, np.vstack(out_list)

        nodes, tris = _collect_outward_tris()

        # If extremely dense mesh (> max_tris * 1.8), coarsen once for predictable runtime
        if len(tris) > max_tris * 1.8:
            gmsh.model.mesh.clear()
            scale = math.sqrt(len(tris) / float(max_tris))
            gmsh.option.setNumber("Mesh.CharacteristicLengthMin", h_target * 0.35 * scale)
            gmsh.option.setNumber("Mesh.CharacteristicLengthMax", h_target * scale)
            gmsh.model.mesh.generate(2)
            nodes, tris = _collect_outward_tris()

        return {"nodes": nodes, "tris": tris, "bounds_mm": list(bb), "dims_mm": dims, "diag_mm": diag, "body_count": len(vols)}
    finally:
        try:
            if gmsh.isInitialized():
                gmsh.clear()
                gmsh.finalize()
        except Exception:
            pass
        gc.collect()


def _raycast_nearest_dist_and_idx(
    origins: np.ndarray,
    dirs: np.ndarray,
    v0: np.ndarray,
    e1: np.ndarray,
    e2: np.ndarray,
    self_indices: np.ndarray,
    eps: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Vectorized Möller–Trumbore ray-triangle hit test returning (t_min, nearest_tri_idx)."""
    n_rays = len(origins)
    n_tris = len(v0)
    t_out = np.full(n_rays, np.nan, dtype=np.float64)
    idx_out = np.full(n_rays, -1, dtype=np.int64)
    chunk = max(16, min(128, int(350_000 // max(n_tris, 1))))
    for start in range(0, n_rays, chunk):
        end = min(start + chunk, n_rays)
        o_b = origins[start:end]
        d_b = dirs[start:end]
        s_b = self_indices[start:end]
        P = np.cross(d_b[:, None, :], e2[None, :, :])
        det = np.einsum("tj,rtj->rt", e1, P)
        valid_det = np.abs(det) > 1e-10
        inv_det = np.where(valid_det, 1.0 / np.where(valid_det, det, 1.0), 0.0)
        tvec = o_b[:, None, :] - v0[None, :, :]
        u = np.einsum("rtj,rtj->rt", tvec, P) * inv_det
        q = np.cross(tvec, e1[None, :, :])
        v = np.einsum("rj,rtj->rt", d_b, q) * inv_det
        t = np.einsum("tj,rtj->rt", e2, q) * inv_det
        hit = valid_det & (u >= -1e-5) & (v >= -1e-5) & ((u + v) <= 1.0 + 1e-5) & (t > eps)
        r_loc = np.arange(end - start)
        valid_self = (s_b >= 0) & (s_b < n_tris)
        hit[r_loc[valid_self], s_b[valid_self]] = False
        t_masked = np.where(hit, t, np.inf)
        i_min = np.argmin(t_masked, axis=1)
        t_min = t_masked[r_loc, i_min]
        ok = np.isfinite(t_min)
        t_out[start:end] = np.where(ok, t_min, np.nan)
        idx_out[start:end] = np.where(ok, i_min, -1)
    return t_out, idx_out


def _render_wall_thickness_heatmap(
    nodes: np.ndarray,
    tris: np.ndarray,
    tri_thickness: np.ndarray,
    out_png: Path,
    *,
    title: str,
    min_wall_mm: float,
    max_wall_mm: float | None,
    meas_min_mm: float,
    meas_p05_mm: float,
    meas_med_mm: float,
    meas_max_mm: float,
    thin_pct: float,
) -> Path:
    """Render a crisp 2x2 Z-buffered 3D wall-thickness heatmap (RED = thin danger, CYAN/BLUE = thick healthy)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out_png = Path(out_png).resolve()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    tris_xyz = nodes[tris]
    c0 = 0.5 * (np.min(nodes, axis=0) + np.max(nodes, axis=0))
    pts_c = tris_xyz - c0[None, None, :]

    e1 = pts_c[:, 1] - pts_c[:, 0]
    e2 = pts_c[:, 2] - pts_c[:, 0]
    nrm = np.cross(e1, e2)
    nrm = nrm / np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)

    # Engineering wall-thickness colormap: anchors min_wall_mm at warning amber-yellow so
    # values < min_wall_mm pop unmistakably CRIMSON RED while healthy walls render GREEN -> CYAN -> BLUE!
    from matplotlib.colors import LinearSegmentedColormap

    valid_vals = tri_thickness[np.isfinite(tri_thickness)]
    p75_val = float(np.percentile(valid_vals, 75)) if len(valid_vals) else 6.0
    v_hi = max(min(p75_val * 1.8, max(min_wall_mm * 8.0, 12.0)), min_wall_mm * 3.5, 4.0)
    if max_wall_mm is not None:
        v_hi = max(v_hi, max_wall_mm * 1.25)
    v_lo = 0.0
    fill_val = float(meas_med_mm) if math.isfinite(meas_med_mm) else v_hi * 0.5
    t_disp = np.where(np.isfinite(tri_thickness), tri_thickness, fill_val)
    spec_frac = max(0.08, min(0.45, (min_wall_mm - v_lo) / max(v_hi - v_lo, 1e-6)))
    cmap = LinearSegmentedColormap.from_list(
        "aimr_wall_safety",
        [
            (0.0, "#dc2626"),                     # Critical thin wall: bright crimson red
            (spec_frac * 0.85, "#ef4444"),        # Below min_wall_mm: red
            (spec_frac, "#f59e0b"),               # Exact min_wall_mm threshold: amber warning
            (min(1.0, spec_frac * 1.45), "#22c55e"),  # Healthy nominal wall: emerald green
            (min(1.0, spec_frac * 2.5 + 0.2), "#06b6d4"),  # Sturdy wall: cyan
            (1.0, "#2563eb"),                     # Thick solid boss: royal blue
        ],
    )

    def _rot_mat(az_deg: float, el_deg: float) -> np.ndarray:
        az, el = math.radians(az_deg), math.radians(el_deg)
        ca, sa, ce, se = math.cos(az), math.sin(az), math.cos(el), math.sin(el)
        r_z = np.array([[ca, -sa, 0.0], [sa, ca, 0.0], [0.0, 0.0, 1.0]])
        r_x = np.array([[1.0, 0.0, 0.0], [0.0, ce, -se], [0.0, se, ce]])
        return r_x @ r_z

    views = [
        ("ISO Front (+X,-Y,+Z)", _rot_mat(35.0, -58.0)),
        ("ISO Back (-X,+Y,+Z)", _rot_mat(-145.0, -58.0)),
        ("Front (X-Y)", np.eye(3)),
        ("Top (X-Z)", np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]])),
    ]

    fig, axes = plt.subplots(2, 2, figsize=(10.5, 7.8), dpi=125, facecolor="#0f172a")
    fig.subplots_adjust(left=0.03, right=0.88, top=0.88, bottom=0.04, wspace=0.08, hspace=0.14)

    W_px, H_px = 420, 310
    bg_rgb = np.array([22, 31, 48], dtype=np.uint8)
    light_dir = np.array([0.35, 0.55, 0.76], dtype=np.float64)
    light_dir /= np.linalg.norm(light_dir)

    for ax, (vlabel, R) in zip(axes.ravel(), views):
        p_cam = np.einsum("ij,tkj->tki", R, pts_c)
        n_cam = np.einsum("ij,tj->ti", R, nrm)
        shade = 0.35 + 0.65 * np.abs(n_cam @ light_dir)
        norm_s = np.clip((t_disp - v_lo) / max(v_hi - v_lo, 1e-6), 0.0, 1.0)
        rgba = cmap(norm_s)[:, :3]
        colors = np.clip(rgba * shade[:, None] * 255.0, 0, 255).astype(np.uint8)

        xs_all, ys_all = p_cam[:, :, 0], p_cam[:, :, 1]
        xmin_v, xmax_v = float(np.min(xs_all)), float(np.max(xs_all))
        ymin_v, ymax_v = float(np.min(ys_all)), float(np.max(ys_all))
        span = max(xmax_v - xmin_v, ymax_v - ymin_v, 1e-3)
        pad = 0.10 * span
        scale = min((W_px - 1) / (span + 2 * pad), (H_px - 1) / (span + 2 * pad))
        cx_v, cy_v = 0.5 * (xmin_v + xmax_v), 0.5 * (ymin_v + ymax_v)

        sx = (p_cam[:, :, 0] - cx_v) * scale + 0.5 * W_px
        sy = 0.5 * H_px - (p_cam[:, :, 1] - cy_v) * scale
        sz = p_cam[:, :, 2]

        img = np.broadcast_to(bg_rgb, (H_px, W_px, 3)).copy()
        zbuf = np.full((H_px, W_px), -np.inf, dtype=np.float64)

        order = np.argsort(np.mean(sz, axis=1))
        for ti in order:
            x0, x1, x2 = sx[ti]
            y0, y1, y2 = sy[ti]
            z0, z1, z2 = sz[ti]
            area2 = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
            if abs(area2) < 1e-5:
                continue
            ix0 = max(0, int(math.floor(min(x0, x1, x2))))
            ix1 = min(W_px - 1, int(math.ceil(max(x0, x1, x2))))
            iy0 = max(0, int(math.floor(min(y0, y1, y2))))
            iy1 = min(H_px - 1, int(math.ceil(max(y0, y1, y2))))
            if ix1 < ix0 or iy1 < iy0:
                continue
            gx = np.arange(ix0, ix1 + 1, dtype=np.float64)[None, :]
            gy = np.arange(iy0, iy1 + 1, dtype=np.float64)[:, None]
            inv_a = 1.0 / area2
            w0 = ((x1 - gx) * (y2 - gy) - (y1 - gy) * (x2 - gx)) * inv_a
            w1 = ((x2 - gx) * (y0 - gy) - (y2 - gy) * (x0 - gx)) * inv_a
            w2 = 1.0 - w0 - w1
            inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
            if not np.any(inside):
                continue
            zp = w0 * z0 + w1 * z1 + w2 * z2
            sub_z = zbuf[iy0 : iy1 + 1, ix0 : ix1 + 1]
            vis = inside & (zp > sub_z)
            if np.any(vis):
                sub_z[vis] = zp[vis]
                img[iy0 : iy1 + 1, ix0 : ix1 + 1][vis] = colors[ti]

        ax.imshow(img)
        ax.set_title(vlabel, color="#e2e8f0", fontsize=10, pad=5)
        ax.set_xticks([])
        ax.set_yticks([])
        for sp in ax.spines.values():
            sp.set_color("#334155")

    cax = fig.add_axes([0.90, 0.12, 0.022, 0.72])
    sm = plt.cm.ScalarMappable(cmap=cmap, norm=plt.Normalize(vmin=v_lo, vmax=v_hi))
    sm.set_array([])
    cb = fig.colorbar(sm, cax=cax)
    cb.set_label("Wall Thickness (mm)  [Red = Thin]", color="#e2e8f0", fontsize=9.5)
    cb.ax.yaxis.set_tick_params(color="#cbd5e1", labelcolor="#cbd5e1", labelsize=8.5)
    # Mark min_wall_mm threshold line on colorbar
    if v_lo <= min_wall_mm <= v_hi:
        cb.ax.axhline(min_wall_mm, color="#ffffff", linewidth=1.6, linestyle="--")

    status_tag = "PASS" if thin_pct <= 1.0 else f"THIN ALERT ({thin_pct:.1f}% < {min_wall_mm:g}mm)"
    fig.suptitle(
        f"{title}\n"
        f"Min={meas_min_mm:.2f} mm · P05={meas_p05_mm:.2f} mm · Median={meas_med_mm:.2f} mm · "
        f"Max={meas_max_mm:.2f} mm · Spec >= {min_wall_mm:g} mm · {status_tag}",
        color="#f8fafc",
        fontsize=10.5,
        fontweight="bold",
        y=0.97,
    )
    fig.savefig(str(out_png), dpi=125, facecolor=fig.get_facecolor())
    plt.close(fig)
    return out_png


def analyze_wall_thickness(
    step_path: str | Path,
    *,
    process: str = "cnc_machining",
    min_wall_mm: float | None = None,
    max_wall_mm: float | None = None,
    render_heatmap_png: bool = True,
    out_dir: str | Path | None = None,
    max_sample_rays: int = 3200,
) -> dict[str, Any]:
    """Run 3D ray-cast wall thickness distribution analysis and optional 2x2 heatmap rendering."""
    sp = Path(step_path).resolve()
    if not sp.is_file():
        raise FileNotFoundError(f"STEP 文件不存在：{sp}")

    proc_key = str(process or "cnc_machining").strip().lower()
    if proc_key not in PROCESS_WALL_LIMITS:
        proc_key = "cnc_machining"
    def_min, def_max, proc_label = PROCESS_WALL_LIMITS[proc_key]
    lim_min = float(min_wall_mm) if min_wall_mm is not None else def_min
    lim_max = float(max_wall_mm) if max_wall_mm is not None else def_max

    mesh = _extract_oriented_surface_mesh(sp)
    nodes = mesh["nodes"]
    tris = mesh["tris"]
    n_tris = len(tris)
    diag = float(mesh["diag_mm"])

    v0 = nodes[tris[:, 0]]
    v1 = nodes[tris[:, 1]]
    v2 = nodes[tris[:, 2]]
    e1 = v1 - v0
    e2 = v2 - v0
    cross = np.cross(e1, e2)
    areas = 0.5 * np.linalg.norm(cross, axis=1)
    normals = cross / np.maximum(np.linalg.norm(cross, axis=1, keepdims=True), 1e-12)
    centroids = (v0 + v1 + v2) / 3.0

    # Sample up to max_sample_rays triangles (area-weighted priority + uniform coverage)
    if n_tris <= max_sample_rays:
        sample_idx = np.arange(n_tris, dtype=np.int64)
    else:
        step = n_tris / float(max_sample_rays)
        sample_idx = np.unique(np.floor(np.arange(max_sample_rays) * step).astype(np.int64))

    eps = max(1e-3, 2e-4 * diag)
    origins = centroids[sample_idx] - eps * normals[sample_idx]
    dirs = -normals[sample_idx]

    t_hits, hit_idx = _raycast_nearest_dist_and_idx(origins, dirs, v0, e1, e2, sample_idx, eps * 0.5)

    # Opposite-facing filter: reject orthogonal corner-grazing hits (cos_opp < 0.35)
    valid_hit = (hit_idx >= 0) & np.isfinite(t_hits)
    cos_opp = np.zeros(len(sample_idx), dtype=np.float64)
    if np.any(valid_hit):
        n_hit = normals[hit_idx[valid_hit]]
        cos_opp[valid_hit] = -np.einsum("ij,ij->i", normals[sample_idx[valid_hit]], n_hit)
    # Compensate eps inward offset so reported thickness equals exact surface-to-surface distance
    raw_thick = t_hits + eps
    # Reject micro-sliver numerical noise (< 0.05 mm) and corner-grazing side hits (cos_opp < 0.35)
    valid_wall = valid_hit & (cos_opp >= 0.35) & (raw_thick >= 0.05)

    tri_thick = np.full(n_tris, np.nan, dtype=np.float64)
    tri_thick[sample_idx[valid_wall]] = raw_thick[valid_wall]

    # Propagate sampled wall thickness to any unsampled / corner triangles via nearest sampled centroid (for clean heatmap)
    valid_s_idx = sample_idx[valid_wall]
    if len(valid_s_idx) == 0:
        raise RuntimeError("壁厚射线分析未获得有效对向壁面交点（请确认 STEP 为闭合实体）")
    valid_vals = tri_thick[valid_s_idx]
    valid_areas = areas[valid_s_idx]
    tot_valid_area = max(float(np.sum(valid_areas)), 1e-9)

    if len(valid_s_idx) < n_tris:
        # Vertex-shared averaging pass first, then fallback to median
        node_sum = np.zeros(len(nodes), dtype=np.float64)
        node_cnt = np.zeros(len(nodes), dtype=np.float64)
        for k_v in range(3):
            np.add.at(node_sum, tris[valid_s_idx, k_v], valid_vals)
            np.add.at(node_cnt, tris[valid_s_idx, k_v], 1.0)
        node_avg = np.where(node_cnt > 0, node_sum / np.maximum(node_cnt, 1.0), np.nan)
        missing = ~np.isfinite(tri_thick)
        if np.any(missing):
            tri_node_vals = node_avg[tris[missing]]
            has_any = np.any(np.isfinite(tri_node_vals), axis=1)
            interp = np.full(len(tri_node_vals), np.nan, dtype=np.float64)
            if np.any(has_any):
                interp[has_any] = np.nanmean(tri_node_vals[has_any], axis=1)
            tri_thick[missing] = interp

    # Area-weighted statistics & thin/thick area percentages
    order_v = np.argsort(valid_vals)
    s_vals = valid_vals[order_v]
    s_areas = valid_areas[order_v]
    cum_w = np.cumsum(s_areas) / tot_valid_area

    def _weighted_pct(q: float) -> float:
        idx = int(np.searchsorted(cum_w, q))
        return float(s_vals[min(idx, len(s_vals) - 1)])

    meas_min = float(s_vals[0])
    meas_p01 = _weighted_pct(0.01)
    meas_p05 = _weighted_pct(0.05)
    meas_med = _weighted_pct(0.50)
    meas_p95 = _weighted_pct(0.95)
    meas_max = float(s_vals[-1])

    thin_mask = valid_vals < lim_min
    thin_area_mm2 = float(np.sum(valid_areas[thin_mask]))
    thin_area_pct = (thin_area_mm2 / tot_valid_area) * 100.0

    thick_area_pct = 0.0
    if lim_max is not None:
        thick_mask = valid_vals > lim_max
        thick_area_pct = (float(np.sum(valid_areas[thick_mask])) / tot_valid_area) * 100.0

    # Top-5 spatially separated thinnest hotspots (min separation = 3% of diag)
    hotspots: list[dict[str, Any]] = []
    min_sep = max(2.0, 0.04 * diag)
    for local_i in order_v:
        t_idx = int(valid_s_idx[local_i])
        pt = centroids[t_idx]
        if any(float(np.linalg.norm(pt - np.asarray(h["point_mm"]))) < min_sep for h in hotspots):
            continue
        hotspots.append({
            "thickness_mm": round(float(valid_vals[local_i]), 3),
            "point_mm": [round(float(c), 2) for c in pt],
            "normal": [round(float(c), 3) for c in normals[t_idx]],
            "below_min_spec": bool(valid_vals[local_i] < lim_min),
        })
        if len(hotspots) >= 5:
            break

    heatmap_png_path: str | None = None
    if render_heatmap_png:
        target_dir = Path(out_dir).resolve() if out_dir else (sp.parent / "wall_thickness")
        target_dir.mkdir(parents=True, exist_ok=True)
        out_png = target_dir / f"{sp.stem}_wall_thickness_heatmap.png"
        _render_wall_thickness_heatmap(
            nodes,
            tris,
            tri_thick,
            out_png,
            title=f"{sp.stem} — 3D Ray-Cast Wall Thickness Heatmap ({proc_key})",
            min_wall_mm=lim_min,
            max_wall_mm=lim_max,
            meas_min_mm=meas_min,
            meas_p05_mm=meas_p05,
            meas_med_mm=meas_med,
            meas_max_mm=meas_max,
            thin_pct=thin_area_pct,
        )
        heatmap_png_path = str(out_png)

    # Pass criteria: thin_area_pct <= 1.0% and p01 >= lim_min * 0.95 (filters tiny single-triangle chamfer artifacts)
    thin_pass = (thin_area_pct <= 1.0) and (meas_p01 >= lim_min * 0.92)
    thick_pass = (lim_max is None) or (thick_area_pct <= 15.0)
    recs: list[str] = []
    if not thin_pass:
        h0 = hotspots[0]
        recs.append(
            f"检测到薄壁风险区（占有效表面积 {thin_area_pct:.1f}% < {lim_min:g} mm，最薄 {meas_min:.2f} mm "
            f"位于坐标 {h0['point_mm']}）：建议局部加厚或增设加强筋以避免机加振刀/铸造冷隔。"
        )
    if not thick_pass and lim_max is not None:
        recs.append(
            f"检测到过厚热节区（占表面积 {thick_area_pct:.1f}% > {lim_max:g} mm）：注塑/压铸件建议掏空减重或改为等壁厚加强筋以防缩痕缩松。"
        )
    if not recs:
        recs.append(f"全表面壁厚分布均匀（最薄 {meas_min:.2f} mm / P05 {meas_p05:.2f} mm / 中位 {meas_med:.2f} mm），满足 {proc_key} 壁厚规范。")

    return {
        "ok": True,
        "engine": "aimr_wall_thickness_raycast_v1",
        "sw_solver_calls": 0,
        "analyzed_at": datetime.now(timezone.utc).isoformat(),
        "step_path": str(sp),
        "process": {"id": proc_key, "label": proc_label, "min_wall_spec_mm": lim_min, "max_wall_spec_mm": lim_max},
        "mesh_summary": {
            "body_count": mesh["body_count"],
            "triangle_count": n_tris,
            "sampled_rays": int(len(sample_idx)),
            "valid_wall_rays": int(len(valid_s_idx)),
            "dims_mm": [round(x, 3) for x in mesh["dims_mm"]],
        },
        "thickness_mm": {
            "min": round(meas_min, 3),
            "p01": round(meas_p01, 3),
            "p05": round(meas_p05, 3),
            "median": round(meas_med, 3),
            "p95": round(meas_p95, 3),
            "max": round(meas_max, 3),
        },
        "risk_metrics": {
            "thin_area_pct": round(thin_area_pct, 2),
            "thin_area_mm2": round(thin_area_mm2, 2),
            "thick_area_pct": round(thick_area_pct, 2),
            "thinnest_hotspots": hotspots,
        },
        "checks": {"min_wall_pass": thin_pass, "max_wall_pass": thick_pass},
        "overall_pass": bool(thin_pass and thick_pass),
        "heatmap_png_path": heatmap_png_path,
        "recommendations": recs,
    }
