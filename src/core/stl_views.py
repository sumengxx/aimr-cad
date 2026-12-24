"""Zero-COM 4-view shaded STL renderer and Vision AI visual-audit helper."""

from __future__ import annotations

from base64 import b64encode
from io import BytesIO
import json
import math
from pathlib import Path
import struct
from typing import Any

import numpy as np
from PIL import Image


VISUAL_AUDIT_SYSTEM = """\
你是一名严谨的机械工程图与 3D 建模质检专家。你会收到：
1. 生成的 3D 零件四视图渲染图（等轴测、主视 X-Y、俯视 X-Z、右视 Z-Y，附总外包围盒 BBox 尺寸）；
2. 若提供，还会收到原始工程图页，以及当前 Schema v2 特征树摘要。

请严格对比 3D 零件四视图与原始工程图（或描述），核查以下关键几何特征是否缺失或变形：
- 主体外形与拓扑（L 型/阶梯/斜面/圆弧耳板/加强筋/凸台是否齐全）
- 槽道、切除与凹腔（是否被误填平或切偏）
- 孔特征（数量、位置、贯穿状态）
- 总外包围盒 BBox 应与工程图各段尺寸之和一致（不要把单段局部尺寸误当成整体总长/总高，且坐标系旋转导致 X/Y/Z 轴序互换属于正常）
- 仅在发现明确的结构缺失、错位、多体分裂或明显尺寸失调时判 "mismatch"；如果主体拓扑、孔槽、筋板与总包络均与原图吻合，应判 "match"。

只输出一个 JSON 对象（禁止解释文字或 markdown 围栏）：
{
  "verdict": "match" | "mismatch" | "uncertain",
  "summary": "一句简明中文结论",
  "discrepancies": ["逐条列出明确差异；若完全一致返回空数组 []"],
  "repair_instruction": "若 verdict 为 mismatch，写一句可直接用于增量修改特征树的明确中文修模指令；否则返回空字符串"
}
"""


def load_stl_triangles(stl_path: Path) -> np.ndarray:
    """Load binary or ASCII STL into shape (N, 3, 3) float64 vertex array."""
    raw = Path(stl_path).read_bytes()
    if len(raw) >= 84:
        count = struct.unpack_from("<I", raw, 80)[0]
        if 84 + count * 50 == len(raw) and count > 0:
            dt = np.dtype([
                ("normal", "<f4", (3,)),
                ("v", "<f4", (3, 3)),
                ("attr", "<u2"),
            ])
            arr = np.frombuffer(raw, dtype=dt, count=count, offset=84)
            return arr["v"].astype(np.float64)

    # ASCII STL fallback
    verts: list[list[float]] = []
    for line in raw.decode("utf-8", errors="ignore").splitlines():
        parts = line.strip().split()
        if len(parts) == 4 and parts[0].lower() == "vertex":
            try:
                verts.append([float(parts[1]), float(parts[2]), float(parts[3])])
            except ValueError:
                continue
    n = len(verts) // 3
    if n == 0:
        raise ValueError("STL 文件不包含有效三角面片。")
    return np.asarray(verts[: n * 3], dtype=np.float64).reshape(n, 3, 3)


def _camera_basis(azim_deg: float, elev_deg: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return orthonormal (right, up, view_dir) vectors looking from camera toward origin."""
    az = math.radians(azim_deg)
    el = math.radians(elev_deg)
    # Camera position direction in SolidWorks Y-up world coordinates
    cam = np.array([
        math.cos(el) * math.sin(az),
        math.sin(el),
        math.cos(el) * math.cos(az),
    ], dtype=np.float64)
    cam /= np.linalg.norm(cam)
    world_up = np.array([0.0, 1.0, 0.0], dtype=np.float64)
    if abs(float(np.dot(cam, world_up))) > 0.999:
        world_up = np.array([0.0, 0.0, -1.0], dtype=np.float64)
    right = np.cross(world_up, cam)
    right /= np.linalg.norm(right)
    up = np.cross(cam, right)
    up /= np.linalg.norm(up)
    return right, up, cam


def _extract_sharp_edges(shifted: np.ndarray, normals: np.ndarray, cos_thresh: float = 0.90) -> np.ndarray:
    """Return (E, 2, 3) array of sharp crease / boundary edges (dihedral > ~25 deg)."""
    q = np.round(shifted * 1000.0).astype(np.int64)
    edge_map: dict[tuple[tuple[int, int, int], tuple[int, int, int]], list[int]] = {}
    for ti in range(len(shifted)):
        pts = (tuple(q[ti, 0]), tuple(q[ti, 1]), tuple(q[ti, 2]))
        for a, b in ((0, 1), (1, 2), (2, 0)):
            pa, pb = pts[a], pts[b]
            key = (pa, pb) if pa <= pb else (pb, pa)
            edge_map.setdefault(key, []).append(ti)

    sharp: list[tuple[np.ndarray, np.ndarray]] = []
    for (ka, kb), tris_idx in edge_map.items():
        if len(tris_idx) == 1:
            is_sharp = True
        else:
            n0 = normals[tris_idx[0]]
            is_sharp = any(float(np.dot(n0, normals[t])) < cos_thresh for t in tris_idx[1:])
        if is_sharp:
            sharp.append((np.array(ka, dtype=np.float64) / 1000.0, np.array(kb, dtype=np.float64) / 1000.0))
    if not sharp:
        return np.zeros((0, 2, 3), dtype=np.float64)
    return np.array(sharp, dtype=np.float64)


def _rasterize_view(
    shifted: np.ndarray,
    normals: np.ndarray,
    sharp_edges: np.ndarray,
    azim: float,
    elev: float,
    width: int = 440,
    height: int = 330,
) -> tuple[np.ndarray, tuple[float, float, float, float]]:
    """Pure-numpy per-pixel Z-buffer shaded renderer with depth-tested CAD sharp edges."""
    right, up, cam = _camera_basis(azim, elev)
    light1 = 0.60 * cam + 0.50 * up + 0.35 * right
    light1 /= np.linalg.norm(light1)
    light2 = 0.45 * cam - 0.35 * up - 0.55 * right
    light2 /= np.linalg.norm(light2)

    u_all = shifted @ right
    v_all = shifted @ up
    z_all = shifted @ cam

    u_min, u_max = float(u_all.min()), float(u_all.max())
    v_min, v_max = float(v_all.min()), float(v_all.max())
    u_mid, v_mid = (u_min + u_max) / 2.0, (v_min + v_max) / 2.0
    aspect = width / float(height)
    half_v = max((v_max - v_min) * 0.62, (u_max - u_min) * 0.62 / aspect, 1.0)
    half_u = half_v * aspect
    x0, x1 = u_mid - half_u, u_mid + half_u
    y0, y1 = v_mid - half_v, v_mid + half_v

    img = np.empty((height, width, 3), dtype=np.float64)
    img[:, :, 0] = 0.102
    img[:, :, 1] = 0.141
    img[:, :, 2] = 0.200
    zbuf = np.full((height, width), -1e18, dtype=np.float64)

    sx = (width - 1) / (x1 - x0)
    sy = (height - 1) / (y1 - y0)
    px = (u_all - x0) * sx
    py = (v_all - y0) * sy

    base_rgb = np.array([0.66, 0.78, 0.90], dtype=np.float64)
    facing = normals @ cam
    vis_idx = np.where(facing > -1e-4)[0]
    if len(vis_idx) == 0:
        vis_idx = np.arange(len(shifted))

    for ti in vis_idx:
        x_a, x_b, x_c = px[ti, 0], px[ti, 1], px[ti, 2]
        y_a, y_b, y_c = py[ti, 0], py[ti, 1], py[ti, 2]
        z_a, z_b, z_c = z_all[ti, 0], z_all[ti, 1], z_all[ti, 2]
        denom = (y_b - y_c) * (x_a - x_c) + (x_c - x_b) * (y_a - y_c)
        if abs(denom) < 1e-6:
            continue
        bx0 = max(0, int(math.floor(min(x_a, x_b, x_c))))
        bx1 = min(width - 1, int(math.ceil(max(x_a, x_b, x_c))))
        by0 = max(0, int(math.floor(min(y_a, y_b, y_c))))
        by1 = min(height - 1, int(math.ceil(max(y_a, y_b, y_c))))
        if bx1 < bx0 or by1 < by0:
            continue

        xs = np.arange(bx0, bx1 + 1, dtype=np.float64)[None, :]
        ys = np.arange(by0, by1 + 1, dtype=np.float64)[:, None]
        w0 = ((y_b - y_c) * (xs - x_c) + (x_c - x_b) * (ys - y_c)) / denom
        w1 = ((y_c - y_a) * (xs - x_c) + (x_a - x_c) * (ys - y_c)) / denom
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
        if not np.any(inside):
            continue

        z_tri = w0 * z_a + w1 * z_b + w2 * z_c
        sub_z = zbuf[by0:by1 + 1, bx0:bx1 + 1]
        upd = inside & (z_tri > sub_z)
        if not np.any(upd):
            continue
        sub_z[upd] = z_tri[upd]

        n = normals[ti]
        nd1 = max(0.0, abs(float(np.dot(n, light1))))
        nd2 = max(0.0, abs(float(np.dot(n, light2))))
        shade = min(1.0, 0.24 + 0.62 * nd1 + 0.22 * nd2)
        col = np.clip(shade * base_rgb, 0.0, 1.0)
        sub_img = img[by0:by1 + 1, bx0:bx1 + 1]
        sub_img[upd] = col

    if len(sharp_edges) > 0:
        z_span = max(float(z_all.max() - z_all.min()), 1.0)
        z_eps = z_span * 0.012
        eu = (sharp_edges @ right - x0) * sx
        ev = (sharp_edges @ up - y0) * sy
        ez = sharp_edges @ cam
        edge_col = np.array([0.07, 0.11, 0.16], dtype=np.float64)
        for ei in range(len(sharp_edges)):
            steps = int(max(abs(eu[ei, 1] - eu[ei, 0]), abs(ev[ei, 1] - ev[ei, 0]), 1.0)) + 1
            t = np.linspace(0.0, 1.0, min(steps, 600))
            ex = np.rint(eu[ei, 0] + (eu[ei, 1] - eu[ei, 0]) * t).astype(np.int32)
            ey = np.rint(ev[ei, 0] + (ev[ei, 1] - ev[ei, 0]) * t).astype(np.int32)
            ezs = ez[ei, 0] + (ez[ei, 1] - ez[ei, 0]) * t
            ok = (ex >= 0) & (ex < width) & (ey >= 0) & (ey < height)
            ex, ey, ezs = ex[ok], ey[ok], ezs[ok]
            vis = ezs >= (zbuf[ey, ex] - z_eps)
            img[ey[vis], ex[vis]] = edge_col

    return (np.clip(img, 0.0, 1.0) * 255.0).astype(np.uint8), (x0, x1, y0, y1)


def render_four_view_sheet(stl_path: Path, out_png: Path, *, title: str = "") -> dict[str, Any]:
    """Render a crisp 2x2 Z-buffered shaded orthographic + isometric inspection sheet (zero COM)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    tris = load_stl_triangles(stl_path)
    vmin = tris.reshape(-1, 3).min(axis=0)
    vmax = tris.reshape(-1, 3).max(axis=0)
    center = (vmin + vmax) / 2.0
    dims = vmax - vmin
    shifted = tris - center

    e1 = shifted[:, 1] - shifted[:, 0]
    e2 = shifted[:, 2] - shifted[:, 0]
    normals = np.cross(e1, e2)
    nlen = np.linalg.norm(normals, axis=1, keepdims=True)
    nlen[nlen < 1e-12] = 1.0
    normals = normals / nlen
    sharp_edges = _extract_sharp_edges(shifted, normals)

    views = [
        ("Isometric (3D)", 38.0, 28.0),
        ("Front (X-Y)", 0.0, 0.0),
        ("Top (X-Z)", 0.0, 90.0),
        ("Right (Z-Y)", 90.0, 0.0),
    ]

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    fig, axes = plt.subplots(2, 2, figsize=(10, 7.5), dpi=120, facecolor="#141c27")
    head = title or Path(stl_path).stem
    fig.suptitle(
        f"{head}   |   BBox: {dims[0]:.1f} x {dims[1]:.1f} x {dims[2]:.1f} mm   |   Triangles: {len(tris)}",
        color="#e6eef8", fontsize=11, fontweight="bold", y=0.97,
    )

    for ax, (label, azim, elev) in zip(axes.flat, views):
        buf, extent = _rasterize_view(shifted, normals, sharp_edges, azim, elev)
        ax.imshow(buf, extent=extent, origin="lower", aspect="equal", interpolation="bilinear")
        ax.set_facecolor("#1a2433")
        ax.set_title(label, color="#cfe0f5", fontsize=10, pad=6)
        ax.tick_params(colors="#6f85a3", labelsize=7)
        for spine in ax.spines.values():
            spine.set_color("#2e3f57")

    fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.94))
    out_png = Path(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=120, facecolor=fig.get_facecolor())
    plt.close(fig)

    return {
        "path": str(out_png),
        "triangles": int(len(tris)),
        "dims_mm": [round(float(d), 3) for d in dims],
    }


def _image_data_url(source: Path | str | bytes | bytearray, *, max_side: int = 1280) -> str:
    opener = BytesIO(source) if isinstance(source, (bytes, bytearray)) else Path(source)
    with Image.open(opener) as img:
        rgb = img.convert("RGB")
        if max(rgb.size) > max_side:
            rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = BytesIO()
        rgb.save(buf, format="JPEG", quality=84)
    return "data:image/jpeg;base64," + b64encode(buf.getvalue()).decode("ascii")


def _has_drawing(drawing_png: Path | str | bytes | bytearray | None) -> bool:
    if drawing_png is None:
        return False
    if isinstance(drawing_png, (bytes, bytearray)):
        return len(drawing_png) > 0
    return Path(drawing_png).is_file()


def run_visual_audit(
    views_png: Path | str | bytes | bytearray,
    *,
    provider: str,
    model: str,
    authorization: str,
    drawing_png: Path | str | bytes | bytearray | None = None,
    instruction: dict[str, Any] | None = None,
    notes: str = "",
    timeout: int = 120,
    base_url: str | None = None,
    fallback_models: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Send 4-view STL render (+ optional original drawing) to Vision AI for structured self-check."""
    from core import part_intake

    parts: list[dict[str, Any]] = []
    prompt_lines = ["请对照以下图像质检当前 3D 建模结果："]
    has_orig = _has_drawing(drawing_png)
    if has_orig:
        prompt_lines.append("- 图 1 为原始工程图，图 2 为 SolidWorks 生成零件的四视图渲染（等轴测/主视/俯视/右视）。")
    else:
        prompt_lines.append("- 图 1 为 SolidWorks 生成零件的四视图渲染（等轴测/主视/俯视/右视），请结合下方特征树摘要检查是否有明显几何异常、悬空或漏切。")
    if isinstance(instruction, dict):
        brief = {
            "name": instruction.get("name"),
            "feature_count": len(instruction.get("features") or []),
            "features": [
                {"id": f.get("id"), "op": f.get("op"), "plane": f.get("plane"), "on": f.get("on"),
                 "start_offset": f.get("start_offset"), "depth": f.get("depth"),
                 "through": f.get("through"), "from_plane": f.get("from_plane"), "reverse": f.get("reverse")}
                for f in (instruction.get("features") or [])[:20] if isinstance(f, dict)
            ],
        }
        prompt_lines.append("当前特征树摘要：" + json.dumps(brief, ensure_ascii=False))
    if notes.strip():
        prompt_lines.append("用户补充要求：" + notes.strip()[:600])

    parts.append({"type": "text", "text": "\n".join(prompt_lines)})
    if has_orig and drawing_png is not None:
        from core import drawing_planner
        parts.append({"type": "image_url", "image_url": {"url": drawing_planner.prepare_drawing_image(drawing_png)}})
    parts.append({"type": "image_url", "image_url": {"url": _image_data_url(views_png)}})

    extra_kw: dict[str, Any] = {}
    if base_url:
        extra_kw["base_url"] = base_url
    if fallback_models:
        extra_kw["fallback_models"] = fallback_models
    raw = part_intake.complete_vision_json(
        provider, model, authorization, VISUAL_AUDIT_SYSTEM, parts, timeout=timeout, temperature=0, **extra_kw
    )
    verdict = str(raw.get("verdict") or "uncertain").strip().lower()
    if verdict not in ("match", "mismatch", "uncertain"):
        verdict = "uncertain"
    discrepancies = [str(x).strip() for x in (raw.get("discrepancies") or []) if str(x).strip()]
    return {
        "verdict": verdict,
        "summary": str(raw.get("summary") or "已完成视觉对照检查。").strip(),
        "discrepancies": discrepancies,
        "repair_instruction": str(raw.get("repair_instruction") or "").strip(),
    }
