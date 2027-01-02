# -*- coding: utf-8 -*-
"""Zero-Server Standalone Interactive 3D WebGL Engineering Viewer Exporter (`export_interactive_3d_html`).

Exports ANY `.STEP/.STP` part/assembly, `.assembly.mesh.json`, or `.mechanism.mesh.json` into a single,
100% offline, zero-CDN, self-contained `.html` file using pure inline WebGL + base64 Float32 geometry:
  - 60 FPS hardware-accelerated orbit / pan / zoom + 3-point metallic studio lighting + B-rep feature edges
  - Real-time fragment-shader X / Y / Z 3D cross-section clipping plane (with flip toggle)
  - Smooth interactive Exploded-View slider (0% -> 100%) for multi-part assemblies
  - Built-in 6-DOF kinematic animation player (Play/Pause/Ping-Pong/Scrub) for `.mechanism.mesh.json`
  - Interactive component tree (per-part visibility, highlight, volume/bbox readout) & 1-click PNG snapshot
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import gc
from hashlib import sha256
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

# Visually distinct industrial CAD palette (normalized RGB 0..1)
_CAD_PALETTE: tuple[tuple[float, float, float], ...] = (
    (0.32, 0.50, 0.72),  # steel blue
    (0.24, 0.66, 0.56),  # emerald teal
    (0.84, 0.54, 0.24),  # warm amber
    (0.76, 0.36, 0.38),  # anodized crimson
    (0.54, 0.44, 0.74),  # slate violet
    (0.34, 0.68, 0.84),  # sky cyan
    (0.62, 0.68, 0.34),  # olive titanium
    (0.76, 0.48, 0.64),  # rose alloy
    (0.56, 0.62, 0.68),  # brushed silver
    (0.82, 0.68, 0.28),  # brass gold
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_file(path: Path) -> str:
    h = sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _f32_b64(arr: np.ndarray) -> str:
    a = np.ascontiguousarray(arr, dtype=np.float32)
    return base64.b64encode(a.tobytes()).decode("ascii")


def _extract_step_scene(step_path: Path, part_names: list[str] | None = None) -> dict[str, Any]:
    """Tessellate a single or multi-body .STEP/.STP via Gmsh OpenCASCADE into per-body render payloads."""
    import gmsh  # type: ignore

    if not gmsh.isInitialized():
        gmsh.initialize(interruptible=False)
    else:
        gmsh.clear()

    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setNumber("General.Verbosity", 1)
        gmsh.model.add("html_viewer_step")
        occ = gmsh.model.occ
        imported = occ.importShapes(str(step_path))
        occ.synchronize()
        vols = [(d, t) for d, t in imported if d == 3] or gmsh.model.getEntities(3)
        if not vols:
            raise ValueError(f"STEP 文件未包含有效 3D 实体：{step_path.name}")

        # Overall bounding box to pick clean display tessellation size
        gmin = np.array([math.inf, math.inf, math.inf], dtype=np.float64)
        gmax = np.array([-math.inf, -math.inf, -math.inf], dtype=np.float64)
        vol_meta: list[dict[str, Any]] = []
        for idx, (d, tag) in enumerate(vols):
            bb = occ.getBoundingBox(3, tag)
            b_lo = np.array([bb[0], bb[1], bb[2]], dtype=np.float64)
            b_hi = np.array([bb[3], bb[4], bb[5]], dtype=np.float64)
            gmin = np.minimum(gmin, b_lo)
            gmax = np.maximum(gmax, b_hi)
            try:
                mass = abs(float(occ.getMass(3, tag)))
                cm = list(occ.getCenterOfMass(3, tag))
            except Exception:
                mass = 0.0
                cm = ((b_lo + b_hi) * 0.5).tolist()
            pname = (part_names[idx] if (part_names and idx < len(part_names)) else f"Body_{idx + 1:02d}")
            vol_meta.append({
                "tag": tag,
                "id": f"P{idx + 1}",
                "name": str(pname),
                "volume_mm3": round(mass, 2),
                "center": cm,
                "bounds": [round(float(v), 3) for v in bb],
                "color": list(_CAD_PALETTE[idx % len(_CAD_PALETTE)]),
            })

        diag = float(np.linalg.norm(gmax - gmin))
        h_max = max(min(diag / 20.0, 12.0), 0.6)
        gmsh.option.setNumber("Mesh.ElementOrder", 1)
        gmsh.option.setNumber("Mesh.CharacteristicLengthMax", h_max)
        gmsh.option.setNumber("Mesh.CharacteristicLengthMin", max(h_max * 0.12, 0.2))
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 16)
        gmsh.option.setNumber("Mesh.Algorithm", 6)
        try:
            gmsh.model.mesh.generate(2)
        except Exception:
            gmsh.option.setNumber("Mesh.Algorithm", 1)
            gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 0)
            gmsh.model.mesh.clear()
            gmsh.model.mesh.generate(2)

        ntags, ncoords, _ = gmsh.model.mesh.getNodes()
        coords = np.asarray(ncoords, dtype=np.float64).reshape(-1, 3)
        max_tag = int(np.max(ntags)) if len(ntags) else 0
        tag_to_idx = np.full(max_tag + 1, -1, dtype=np.int64)
        if len(ntags):
            tag_to_idx[np.asarray(ntags, dtype=np.int64)] = np.arange(len(ntags), dtype=np.int64)

        asm_center = 0.5 * (gmin + gmax)
        parts_out: list[dict[str, Any]] = []
        total_tris = 0
        total_edges = 0

        for idx, meta in enumerate(vol_meta):
            vtag = meta["tag"]
            b_surfs = gmsh.model.getBoundary([(3, vtag)], combined=False, oriented=False, recursive=False)
            stags = sorted({int(t) for d, t in b_surfs if d == 2})
            tri_chunks: list[np.ndarray] = []
            for st in stags:
                etypes, _, enodes = gmsh.model.mesh.getElements(2, st)
                for et, en in zip(etypes, enodes):
                    if int(et) == 2 and len(en) > 0:
                        t3 = tag_to_idx[np.asarray(en, dtype=np.int64)].reshape(-1, 3)
                        valid = np.all(t3 >= 0, axis=1)
                        if np.any(valid):
                            tri_chunks.append(t3[valid])

            # Extract crisp CAD B-rep feature curves (1D entities on volume boundary)
            b_curves = gmsh.model.getBoundary([(2, st) for st in stags], combined=False, oriented=False, recursive=False)
            ctags = sorted({int(t) for d, t in b_curves if d == 1})
            edge_chunks: list[np.ndarray] = []
            for ct in ctags:
                etypes, _, enodes = gmsh.model.mesh.getElements(1, ct)
                for et, en in zip(etypes, enodes):
                    if int(et) == 1 and len(en) > 0:
                        e2 = tag_to_idx[np.asarray(en, dtype=np.int64)].reshape(-1, 2)
                        valid = np.all(e2 >= 0, axis=1)
                        if np.any(valid):
                            edge_chunks.append(coords[e2[valid]].reshape(-1, 3))

            if not tri_chunks:
                continue
            tris = np.vstack(tri_chunks)
            p_xyz = coords[tris]  # (T, 3, 3)
            e1 = p_xyz[:, 1] - p_xyz[:, 0]
            e2 = p_xyz[:, 2] - p_xyz[:, 0]
            fn = np.cross(e1, e2)
            fn /= np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)
            # Repeat face normal per vertex for crisp CAD flat/faceted shading (zero rounded-box mushiness!)
            n_xyz = np.repeat(fn[:, None, :], 3, axis=1)

            pos_flat = p_xyz.reshape(-1)
            nor_flat = n_xyz.reshape(-1)
            edge_flat = np.vstack(edge_chunks).reshape(-1) if edge_chunks else np.zeros(0, dtype=np.float32)

            # Compute radial explode vector outward from assembly centroid
            c_vec = np.asarray(meta["center"], dtype=np.float64) - asm_center
            c_norm = float(np.linalg.norm(c_vec))
            if len(vol_meta) <= 1:
                exp_vec = [0.0, 0.0, 0.0]
            elif c_norm > 1e-3:
                exp_vec = (c_vec / c_norm * max(diag * 0.35, 35.0)).tolist()
            else:
                exp_vec = [0.0, 0.0, max(diag * 0.25, 25.0) * (1 if idx % 2 == 0 else -1)]

            total_tris += len(tris)
            total_edges += len(edge_flat) // 6
            parts_out.append({
                "id": meta["id"],
                "name": meta["name"],
                "volume_mm3": meta["volume_mm3"],
                "bounds": meta["bounds"],
                "color": meta["color"],
                "explode": [round(float(v), 3) for v in exp_vec],
                "tri_count": int(len(tris)),
                "edge_count": int(len(edge_flat) // 6),
                "pos_b64": _f32_b64(pos_flat),
                "nor_b64": _f32_b64(nor_flat),
                "edge_b64": _f32_b64(edge_flat) if len(edge_flat) else "",
            })

        return {
            "source_kind": "step_brep",
            "title": step_path.stem,
            "bounds": [round(float(v), 3) for v in (*gmin.tolist(), *gmax.tolist())],
            "dims_mm": [round(float(gmax[i] - gmin[i]), 3) for i in range(3)],
            "triangle_count": total_tris,
            "edge_count": total_edges,
            "parts": parts_out,
            "stations": [],
            "driver_unit": "",
            "overall_status": "",
        }
    finally:
        try:
            if gmsh.isInitialized():
                gmsh.clear()
                gmsh.finalize()
        except Exception:
            pass
        gc.collect()


def _extract_mesh_json_scene(mesh_path: Path) -> dict[str, Any]:
    """Convert an AIMR `.assembly.mesh.json` or `.mechanism.mesh.json` into compact base64 Float32 viewer payload."""
    raw = json.loads(mesh_path.read_text(encoding="utf-8"))
    parts_in = raw.get("parts") or []
    if not parts_in:
        raise ValueError(f"mesh.json 中未包含 parts 数据：{mesh_path.name}")

    bounds = raw.get("bounds") or [0, 0, 0, 100, 100, 100]
    parts_out: list[dict[str, Any]] = []
    total_tris = 0
    total_edges = 0

    for idx, p in enumerate(parts_in):
        pos = np.asarray(p.get("positions") or [], dtype=np.float32)
        nor = np.asarray(p.get("normals") or [], dtype=np.float32)
        edg = np.asarray(p.get("edges") or [], dtype=np.float32)
        if len(pos) == 0:
            continue
        if len(nor) != len(pos):
            p3 = pos.reshape(-1, 3, 3)
            fn = np.cross(p3[:, 1] - p3[:, 0], p3[:, 2] - p3[:, 0])
            fn /= np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)
            nor = np.repeat(fn[:, None, :], 3, axis=1).reshape(-1).astype(np.float32)
        tri_c = len(pos) // 9
        edg_c = len(edg) // 6
        total_tris += tri_c
        total_edges += edg_c
        col = p.get("color") or list(_CAD_PALETTE[idx % len(_CAD_PALETTE)])
        exp = p.get("explode_vector") or [0.0, 0.0, 0.0]
        parts_out.append({
            "id": str(p.get("id") or f"P{idx + 1}"),
            "name": str(p.get("name") or f"Part_{idx + 1}"),
            "volume_mm3": p.get("volume_mm3"),
            "bounds": p.get("bounds") or bounds,
            "color": [float(c) for c in col[:3]],
            "explode": [float(v) for v in exp[:3]],
            "tri_count": int(tri_c),
            "edge_count": int(edg_c),
            "pos_b64": _f32_b64(pos),
            "nor_b64": _f32_b64(nor),
            "edge_b64": _f32_b64(edg) if len(edg) else "",
        })

    # Optional red clash overlay meshes (if present)
    for c_idx, ov in enumerate(raw.get("clash_overlays") or []):
        pos = np.asarray(ov.get("positions") or [], dtype=np.float32)
        if len(pos) == 0:
            continue
        p3 = pos.reshape(-1, 3, 3)
        fn = np.cross(p3[:, 1] - p3[:, 0], p3[:, 2] - p3[:, 0])
        fn /= np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)
        nor = np.repeat(fn[:, None, :], 3, axis=1).reshape(-1).astype(np.float32)
        parts_out.append({
            "id": f"CLASH_{c_idx + 1}",
            "name": f"[CLASH] {ov.get('label') or c_idx + 1}",
            "volume_mm3": ov.get("volume_mm3"),
            "bounds": bounds,
            "color": [0.95, 0.16, 0.18],
            "explode": [0.0, 0.0, 0.0],
            "tri_count": int(len(pos) // 9),
            "edge_count": 0,
            "pos_b64": _f32_b64(pos),
            "nor_b64": _f32_b64(nor),
            "edge_b64": "",
        })

    stations_out: list[dict[str, Any]] = []
    for st in raw.get("mechanism_stations") or []:
        poses = st.get("poses") or {}
        stations_out.append({
            "station": int(st.get("station", len(stations_out))),
            "driver_value": round(float(st.get("driver_value", 0.0)), 3),
            "clash_count": int(st.get("clash_count", 0)),
            "poses": {k: [round(float(x), 6) for x in v] for k, v in poses.items() if isinstance(v, list) and len(v) == 16},
        })

    dims = raw.get("bbox_mm") or [
        round(float(bounds[3] - bounds[0]), 3),
        round(float(bounds[4] - bounds[1]), 3),
        round(float(bounds[5] - bounds[2]), 3),
    ]
    return {
        "source_kind": "mechanism_animation" if stations_out else "assembly_mesh_json",
        "title": str(raw.get("assembly_name") or mesh_path.stem),
        "bounds": [round(float(v), 3) for v in bounds],
        "dims_mm": [round(float(v), 3) for v in dims],
        "triangle_count": total_tris,
        "edge_count": total_edges,
        "parts": parts_out,
        "stations": stations_out,
        "driver_unit": str(raw.get("driver_unit") or ""),
        "overall_status": str(raw.get("overall_status") or ""),
    }


_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__PAGE_TITLE__ — AIMR Interactive 3D CAD Viewer</title>
<style>
  :root { --bg:#0b1120; --panel:#111827; --card:#1e293b; --border:#334155; --txt:#f1f5f9; --muted:#94a3b8; --accent:#38bdf8; --ok:#10b981; }
  * { box-sizing:border-box; margin:0; padding:0; }
  body { font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif; background:var(--bg); color:var(--txt); overflow:hidden; height:100vh; display:flex; }
  #sidebar { width:300px; min-width:260px; background:var(--panel); border-right:1px solid var(--border); display:flex; flex-direction:column; z-index:10; }
  #header { padding:14px 16px; border-bottom:1px solid var(--border); }
  #header h1 { font-size:15px; font-weight:700; color:#fff; word-break:break-word; }
  #header .meta { font-size:11.5px; color:var(--muted); margin-top:4px; line-height:1.45; }
  .badge { display:inline-block; padding:2px 7px; border-radius:999px; font-size:10.5px; font-weight:600; background:rgba(56,189,248,.16); color:var(--accent); margin-right:5px; margin-top:5px; }
  .badge.ok { background:rgba(16,185,129,.18); color:var(--ok); }
  .section { padding:11px 16px; border-bottom:1px solid var(--border); }
  .section h2 { font-size:11px; text-transform:uppercase; letter-spacing:.08em; color:var(--muted); margin-bottom:8px; }
  .btn-row { display:flex; flex-wrap:wrap; gap:5px; }
  button { background:var(--card); color:var(--txt); border:1px solid var(--border); border-radius:6px; padding:5px 9px; font-size:11.5px; cursor:pointer; transition:.15s; }
  button:hover { border-color:var(--accent); color:#fff; }
  button.active { background:rgba(56,189,248,.22); border-color:var(--accent); color:#fff; }
  .ctrl { margin-top:8px; }
  .ctrl label { display:flex; justify-content:space-between; font-size:11.5px; color:var(--muted); margin-bottom:3px; }
  input[type=range] { width:100%; accent-color:var(--accent); }
  #part-list { flex:1; overflow-y:auto; padding:8px 12px; }
  .part-row { display:flex; align-items:center; gap:8px; padding:5px 7px; border-radius:6px; font-size:12px; cursor:pointer; user-select:none; }
  .part-row:hover { background:rgba(148,163,184,.12); }
  .part-row.selected { background:rgba(56,189,248,.18); outline:1px solid rgba(56,189,248,.5); }
  .swatch { width:11px; height:11px; border-radius:3px; flex-shrink:0; border:1px solid rgba(255,255,255,.35); }
  .part-name { flex:1; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
  .eye { font-size:11px; opacity:.85; padding:1px 5px; border-radius:4px; background:rgba(255,255,255,.06); }
  .part-row.hidden .part-name { opacity:.4; text-decoration:line-through; }
  #viewport { flex:1; position:relative; background:radial-gradient(circle at 50% 35%, #1e293b 0%, #0b1120 75%); }
  canvas { width:100%; height:100%; display:block; cursor:grab; }
  canvas:active { cursor:grabbing; }
  #hud { position:absolute; bottom:12px; left:14px; font-size:11.5px; color:var(--muted); background:rgba(15,23,42,.72); padding:6px 10px; border-radius:8px; border:1px solid rgba(148,163,184,.2); pointer-events:none; }
  #snap-btn { position:absolute; top:12px; right:14px; background:rgba(15,23,42,.82); }
</style>
</head>
<body>
<aside id="sidebar">
  <div id="header">
    <h1 id="doc-title"></h1>
    <div class="meta" id="doc-meta"></div>
    <div id="doc-badges"></div>
  </div>
  <div class="section">
    <h2>Camera &amp; Shading</h2>
    <div class="btn-row">
      <button onclick="setCam('iso')">ISO</button>
      <button onclick="setCam('front')">Front</button>
      <button onclick="setCam('top')">Top</button>
      <button onclick="setCam('right')">Right</button>
      <button onclick="setCam('back')">Back</button>
      <button id="btn-edges" class="active" onclick="toggleEdges()">Edges</button>
      <button id="btn-xray" onclick="toggleXray()">X-Ray</button>
    </div>
  </div>
  <div class="section" id="sec-anim" style="display:none">
    <h2>6-DOF Mechanism Playback</h2>
    <div class="btn-row">
      <button id="btn-play" class="active" onclick="togglePlay()">Pause</button>
      <button id="btn-pingpong" class="active" onclick="togglePingPong()">Ping-Pong</button>
    </div>
    <div class="ctrl">
      <label><span>Stroke Station</span><span id="lbl-station">0</span></label>
      <input id="sl-station" type="range" min="0" max="1000" value="0" oninput="onScrub(this.value)">
    </div>
  </div>
  <div class="section">
    <h2>3D Section Cut &amp; Explode</h2>
    <div class="btn-row">
      <button class="clip-btn active" data-axis="-1" onclick="setClipAxis(-1)">Off</button>
      <button class="clip-btn" data-axis="0" onclick="setClipAxis(0)">X</button>
      <button class="clip-btn" data-axis="1" onclick="setClipAxis(1)">Y</button>
      <button class="clip-btn" data-axis="2" onclick="setClipAxis(2)">Z</button>
      <button id="btn-flip" onclick="toggleClipFlip()">Flip</button>
    </div>
    <div class="ctrl">
      <label><span>Section Offset</span><span id="lbl-clip">0.0 mm</span></label>
      <input id="sl-clip" type="range" min="0" max="1000" value="500" oninput="onClipSlide(this.value)">
    </div>
    <div class="ctrl" id="wrap-explode">
      <label><span>Explode View</span><span id="lbl-exp">0%</span></label>
      <input id="sl-exp" type="range" min="0" max="100" value="0" oninput="onExplode(this.value)">
    </div>
  </div>
  <div class="section" style="padding-bottom:6px;border-bottom:none;display:flex;justify-content:space-between;align-items:center">
    <h2 style="margin:0">Parts (<span id="part-count">0</span>)</h2>
    <div class="btn-row"><button onclick="showAllParts()" style="padding:2px 6px;font-size:10.5px">Show All</button></div>
  </div>
  <div id="part-list"></div>
</aside>
<main id="viewport">
  <canvas id="glcanvas"></canvas>
  <button id="snap-btn" onclick="saveSnapshot()">Save PNG</button>
  <div id="hud">Left-drag: Orbit · Right/Shift-drag: Pan · Scroll: Zoom · Pure Offline WebGL (Zero CDN)</div>
</main>
<script>
const SCENE = __SCENE_JSON__;

function b64ToF32(b64) {
  if (!b64) return new Float32Array(0);
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Float32Array(bytes.buffer);
}

// Column-major 4x4 matrix math (WebGL standard)
function mat4Id() { return new Float32Array([1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]); }
function mat4Mul(a, b) {
  const o = new Float32Array(16);
  for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++)
    o[c*4+r] = a[r]*b[c*4] + a[4+r]*b[c*4+1] + a[8+r]*b[c*4+2] + a[12+r]*b[c*4+3];
  return o;
}
function mat4Persp(fovy, aspect, near, far) {
  const f = 1.0 / Math.tan(fovy * 0.5), nf = 1 / (near - far);
  return new Float32Array([f/aspect,0,0,0, 0,f,0,0, 0,0,(far+near)*nf,-1, 0,0,2*far*near*nf,0]);
}
function mat4LookAt(eye, tgt, up) {
  let zx = eye[0]-tgt[0], zy = eye[1]-tgt[1], zz = eye[2]-tgt[2];
  let zl = Math.hypot(zx,zy,zz) || 1; zx/=zl; zy/=zl; zz/=zl;
  let xx = up[1]*zz - up[2]*zy, xy = up[2]*zx - up[0]*zz, xz = up[0]*zy - up[1]*zx;
  let xl = Math.hypot(xx,xy,xz) || 1; xx/=xl; xy/=xl; xz/=xl;
  let yx = zy*xz - zz*xy, yy = zz*xx - zx*xz, yz = zx*xy - zy*xx;
  return new Float32Array([
    xx, yx, zx, 0,
    xy, yy, zy, 0,
    xz, yz, zz, 0,
    -(xx*eye[0]+xy*eye[1]+xz*eye[2]),
    -(yx*eye[0]+yy*eye[1]+yz*eye[2]),
    -(zx*eye[0]+zy*eye[1]+zz*eye[2]), 1
  ]);
}
function mat4Trans(tx, ty, tz) { return new Float32Array([1,0,0,0, 0,1,0,0, 0,0,1,0, tx,ty,tz,1]); }
function mat4Lerp(a, b, t) {
  const o = new Float32Array(16);
  for (let i = 0; i < 16; i++) o[i] = a[i] * (1 - t) + b[i] * t;
  return o;
}

const canvas = document.getElementById('glcanvas');
const gl = canvas.getContext('webgl', { antialias: true, preserveDrawingBuffer: true });
if (!gl) { alert('WebGL not available in this browser'); }

const VS_SOLID = `
attribute vec3 aPos;
attribute vec3 aNor;
uniform mat4 uProj;
uniform mat4 uView;
uniform mat4 uModel;
varying vec3 vWorldPos;
varying vec3 vWorldNor;
void main() {
  vec4 wp = uModel * vec4(aPos, 1.0);
  vWorldPos = wp.xyz;
  vWorldNor = normalize((uModel * vec4(aNor, 0.0)).xyz);
  gl_Position = uProj * uView * wp;
}`;

const FS_SOLID = `
precision highp float;
varying vec3 vWorldPos;
varying vec3 vWorldNor;
uniform vec3 uColor;
uniform float uAlpha;
uniform int uClipAxis;
uniform float uClipPos;
uniform float uClipSign;
uniform float uHighlight;
void main() {
  if (uClipAxis == 0 && (vWorldPos.x - uClipPos) * uClipSign > 0.0) discard;
  if (uClipAxis == 1 && (vWorldPos.y - uClipPos) * uClipSign > 0.0) discard;
  if (uClipAxis == 2 && (vWorldPos.z - uClipPos) * uClipSign > 0.0) discard;
  vec3 n = normalize(vWorldNor);
  if (!gl_FrontFacing) n = -n;
  vec3 l1 = normalize(vec3(0.55, -0.45, 0.70));
  vec3 l2 = normalize(vec3(-0.60, 0.50, 0.45));
  vec3 l3 = normalize(vec3(0.10, 0.25, -0.95));
  float diff = 0.26 + 0.52 * max(dot(n, l1), 0.0) + 0.24 * max(dot(n, l2), 0.0) + 0.14 * max(dot(n, l3), 0.0);
  vec3 base = gl_FrontFacing ? uColor : vec3(0.88, 0.44, 0.24);
  vec3 col = base * diff + vec3(uHighlight * 0.22);
  gl_FragColor = vec4(clamp(col, 0.0, 1.0), uAlpha);
}`;

const VS_EDGE = `
attribute vec3 aPos;
uniform mat4 uProj;
uniform mat4 uView;
uniform mat4 uModel;
varying vec3 vWorldPos;
void main() {
  vec4 wp = uModel * vec4(aPos, 1.0);
  vWorldPos = wp.xyz;
  gl_Position = uProj * uView * wp;
  gl_Position.z -= 0.0003 * gl_Position.w;
}`;

const FS_EDGE = `
precision highp float;
varying vec3 vWorldPos;
uniform int uClipAxis;
uniform float uClipPos;
uniform float uClipSign;
void main() {
  if (uClipAxis == 0 && (vWorldPos.x - uClipPos) * uClipSign > 0.0) discard;
  if (uClipAxis == 1 && (vWorldPos.y - uClipPos) * uClipSign > 0.0) discard;
  if (uClipAxis == 2 && (vWorldPos.z - uClipPos) * uClipSign > 0.0) discard;
  gl_FragColor = vec4(0.08, 0.12, 0.18, 0.78);
}`;

function mkProg(vsSrc, fsSrc) {
  const vs = gl.createShader(gl.VERTEX_SHADER); gl.shaderSource(vs, vsSrc); gl.compileShader(vs);
  const fs = gl.createShader(gl.FRAGMENT_SHADER); gl.shaderSource(fs, fsSrc); gl.compileShader(fs);
  const p = gl.createProgram(); gl.attachShader(p, vs); gl.attachShader(p, fs); gl.linkProgram(p);
  return p;
}

const progSolid = mkProg(VS_SOLID, FS_SOLID);
const progEdge  = mkProg(VS_EDGE, FS_EDGE);

const B = SCENE.bounds;
const center0 = [(B[0]+B[3])*0.5, (B[1]+B[4])*0.5, (B[2]+B[5])*0.5];
const diag = Math.hypot(B[3]-B[0], B[4]-B[1], B[5]-B[2]) || 100;

let camYaw = 0.75, camPitch = 0.48, camDist = diag * 1.45;
let camTarget = center0.slice();
let showEdges = true, xrayMode = false;
let clipAxis = -1, clipFrac = 0.5, clipSign = 1.0, explodeFrac = 0.0;
let selectedId = null;
let animPlaying = SCENE.stations && SCENE.stations.length > 1;
let animPingPong = true, animT = 0.0, animDir = 1.0, lastTs = 0;

// Upload buffers
const gpuParts = SCENE.parts.map(p => {
  const posArr = b64ToF32(p.pos_b64);
  const norArr = b64ToF32(p.nor_b64);
  const edgArr = b64ToF32(p.edge_b64);
  const posBuf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, posBuf); gl.bufferData(gl.ARRAY_BUFFER, posArr, gl.STATIC_DRAW);
  const norBuf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, norBuf); gl.bufferData(gl.ARRAY_BUFFER, norArr, gl.STATIC_DRAW);
  let edgBuf = null;
  if (edgArr.length > 0) {
    edgBuf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, edgBuf); gl.bufferData(gl.ARRAY_BUFFER, edgArr, gl.STATIC_DRAW);
  }
  return { ...p, visible: true, posBuf, norBuf, edgBuf, vertCount: posArr.length / 3, edgeVertCount: edgArr.length / 3 };
});

// Populate UI
document.getElementById('doc-title').textContent = SCENE.title;
document.getElementById('doc-meta').textContent =
  `Envelope: ${SCENE.dims_mm[0].toFixed(1)} × ${SCENE.dims_mm[1].toFixed(1)} × ${SCENE.dims_mm[2].toFixed(1)} mm · ${SCENE.triangle_count.toLocaleString()} tris`;
const badgesEl = document.getElementById('doc-badges');
badgesEl.innerHTML = `<span class="badge">${gpuParts.length} Body${gpuParts.length>1?'s':''}</span>` +
  (SCENE.stations.length > 1 ? `<span class="badge ok">6-DOF ${SCENE.stations.length} Stations</span>` : '') +
  (SCENE.overall_status ? `<span class="badge ok">${SCENE.overall_status}</span>` : '');

if (SCENE.stations.length > 1) {
  document.getElementById('sec-anim').style.display = 'block';
}
if (gpuParts.length <= 1) {
  document.getElementById('wrap-explode').style.display = 'none';
}
document.getElementById('part-count').textContent = gpuParts.length;

const listEl = document.getElementById('part-list');
function renderPartList() {
  listEl.innerHTML = '';
  gpuParts.forEach(p => {
    const row = document.createElement('div');
    row.className = 'part-row' + (p.visible ? '' : ' hidden') + (selectedId === p.id ? ' selected' : '');
    const rgb = p.color.map(c => Math.round(c * 255)).join(',');
    row.innerHTML = `<span class="swatch" style="background:rgb(${rgb})"></span>
      <span class="part-name" title="${p.name}">${p.name}</span>
      <span class="eye">${p.visible ? 'Hide' : 'Show'}</span>`;
    row.querySelector('.eye').onclick = e => { e.stopPropagation(); p.visible = !p.visible; renderPartList(); };
    row.onclick = () => { selectedId = (selectedId === p.id ? null : p.id); renderPartList(); };
    listEl.appendChild(row);
  });
}
renderPartList();

function showAllParts() { gpuParts.forEach(p => p.visible = true); selectedId = null; renderPartList(); }
function toggleEdges() { showEdges = !showEdges; document.getElementById('btn-edges').classList.toggle('active', showEdges); }
function toggleXray()  { xrayMode  = !xrayMode;  document.getElementById('btn-xray').classList.toggle('active', xrayMode); }
function togglePlay()  { animPlaying = !animPlaying; const b = document.getElementById('btn-play'); b.textContent = animPlaying ? 'Pause' : 'Play'; b.classList.toggle('active', animPlaying); }
function togglePingPong() { animPingPong = !animPingPong; document.getElementById('btn-pingpong').classList.toggle('active', animPingPong); }
function onScrub(v) { animT = parseFloat(v) / 1000.0; animPlaying = false; document.getElementById('btn-play').textContent = 'Play'; document.getElementById('btn-play').classList.remove('active'); }
function setClipAxis(ax) {
  clipAxis = ax;
  document.querySelectorAll('.clip-btn').forEach(b => b.classList.toggle('active', parseInt(b.dataset.axis) === ax));
  updateClipLabel();
}
function toggleClipFlip() { clipSign = -clipSign; document.getElementById('btn-flip').classList.toggle('active', clipSign < 0); }
function onClipSlide(v) { clipFrac = parseFloat(v) / 1000.0; updateClipLabel(); }
function updateClipLabel() {
  if (clipAxis < 0) { document.getElementById('lbl-clip').textContent = 'Off'; return; }
  const val = B[clipAxis] + clipFrac * (B[clipAxis+3] - B[clipAxis]);
  document.getElementById('lbl-clip').textContent = `${['X','Y','Z'][clipAxis]} = ${val.toFixed(1)} mm`;
}
function onExplode(v) { explodeFrac = parseFloat(v) / 100.0; document.getElementById('lbl-exp').textContent = `${v}%`; }
function setCam(preset) {
  camTarget = center0.slice();
  camDist = diag * 1.45;
  if (preset === 'iso')   { camYaw = 0.75; camPitch = 0.48; }
  if (preset === 'front') { camYaw = 0.0;  camPitch = 0.0; }
  if (preset === 'back')  { camYaw = Math.PI; camPitch = 0.0; }
  if (preset === 'right') { camYaw = Math.PI * 0.5; camPitch = 0.0; }
  if (preset === 'top')   { camYaw = 0.0;  camPitch = 1.54; }
}
function saveSnapshot() {
  const a = document.createElement('a');
  a.download = `${SCENE.title}_3d_view.png`;
  a.href = canvas.toDataURL('image/png');
  a.click();
}

// Mouse / wheel controls
let dragging = false, dragMode = 'orbit', lx = 0, ly = 0;
canvas.addEventListener('contextmenu', e => e.preventDefault());
canvas.addEventListener('mousedown', e => {
  dragging = true; lx = e.clientX; ly = e.clientY;
  dragMode = (e.button === 2 || e.shiftKey) ? 'pan' : 'orbit';
});
window.addEventListener('mouseup', () => dragging = false);
window.addEventListener('mousemove', e => {
  if (!dragging) return;
  const dx = e.clientX - lx, dy = e.clientY - ly; lx = e.clientX; ly = e.clientY;
  if (dragMode === 'orbit') {
    camYaw -= dx * 0.008;
    camPitch = Math.max(-1.55, Math.min(1.55, camPitch + dy * 0.008));
  } else {
    const panScale = camDist * 0.0014;
    const rx = Math.cos(camYaw), ry = Math.sin(camYaw);
    camTarget[0] -= (dx * rx) * panScale;
    camTarget[1] -= (dx * ry) * panScale;
    camTarget[2] += dy * panScale;
  }
});
canvas.addEventListener('wheel', e => {
  e.preventDefault();
  camDist *= (e.deltaY > 0 ? 1.1 : 0.91);
  camDist = Math.max(diag * 0.15, Math.min(diag * 8.0, camDist));
}, { passive: false });
canvas.addEventListener('dblclick', () => setCam('iso'));

function partModelMat(p) {
  let m = mat4Id();
  if (SCENE.stations.length > 1) {
    const n = SCENE.stations.length - 1;
    const f = Math.max(0, Math.min(n, animT * n));
    const i0 = Math.min(n, Math.floor(f)), i1 = Math.min(n, i0 + 1), alpha = f - i0;
    const m0 = SCENE.stations[i0].poses[p.id];
    const m1 = SCENE.stations[i1].poses[p.id];
    if (m0 && m1) m = mat4Lerp(m0, m1, alpha);
    else if (m0) m = new Float32Array(m0);
  }
  if (explodeFrac > 0.0001) {
    const t = mat4Trans(p.explode[0]*explodeFrac, p.explode[1]*explodeFrac, p.explode[2]*explodeFrac);
    m = mat4Mul(t, m);
  }
  return m;
}

function drawFrame(ts) {
  if (!lastTs) lastTs = ts;
  const dt = Math.min(0.05, (ts - lastTs) / 1000.0);
  lastTs = ts;

  if (animPlaying && SCENE.stations.length > 1) {
    animT += animDir * dt * 0.28;
    if (animT >= 1.0) { animT = animPingPong ? 1.0 : 0.0; if (animPingPong) animDir = -1.0; }
    if (animT <= 0.0) { animT = 0.0; animDir = 1.0; }
    document.getElementById('sl-station').value = Math.round(animT * 1000);
  }
  if (SCENE.stations.length > 1) {
    const idx = Math.round(animT * (SCENE.stations.length - 1));
    const st = SCENE.stations[idx];
    document.getElementById('lbl-station').textContent = `${st.driver_value} ${SCENE.driver_unit} (clash=${st.clash_count})`;
  }

  const dpr = window.devicePixelRatio || 1;
  const w = Math.floor(canvas.clientWidth * dpr), h = Math.floor(canvas.clientHeight * dpr);
  if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
  gl.viewport(0, 0, w, h);
  gl.clearColor(0.055, 0.085, 0.145, 1.0);
  gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
  gl.enable(gl.DEPTH_TEST);

  const eye = [
    camTarget[0] + camDist * Math.cos(camPitch) * Math.sin(camYaw),
    camTarget[1] - camDist * Math.cos(camPitch) * Math.cos(camYaw),
    camTarget[2] + camDist * Math.sin(camPitch)
  ];
  const proj = mat4Persp(0.68, w / Math.max(1, h), diag * 0.01, diag * 25.0);
  const view = mat4LookAt(eye, camTarget, [0, 0, 1]);
  const clipPos = clipAxis >= 0 ? (B[clipAxis] + clipFrac * (B[clipAxis+3] - B[clipAxis])) : 0.0;

  // Solid pass
  gl.useProgram(progSolid);
  gl.uniformMatrix4fv(gl.getUniformLocation(progSolid, 'uProj'), false, proj);
  gl.uniformMatrix4fv(gl.getUniformLocation(progSolid, 'uView'), false, view);
  gl.uniform1i(gl.getUniformLocation(progSolid, 'uClipAxis'), clipAxis);
  gl.uniform1f(gl.getUniformLocation(progSolid, 'uClipPos'), clipPos);
  gl.uniform1f(gl.getUniformLocation(progSolid, 'uClipSign'), clipSign);
  const aPosS = gl.getAttribLocation(progSolid, 'aPos');
  const aNorS = gl.getAttribLocation(progSolid, 'aNor');
  const uModelS = gl.getUniformLocation(progSolid, 'uModel');
  const uColorS = gl.getUniformLocation(progSolid, 'uColor');
  const uAlphaS = gl.getUniformLocation(progSolid, 'uAlpha');
  const uHighS  = gl.getUniformLocation(progSolid, 'uHighlight');

  if (xrayMode) { gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA); gl.depthMask(false); }
  else { gl.disable(gl.BLEND); gl.depthMask(true); }

  for (const p of gpuParts) {
    if (!p.visible) continue;
    const m = partModelMat(p);
    gl.uniformMatrix4fv(uModelS, false, m);
    gl.uniform3fv(uColorS, p.color);
    gl.uniform1f(uAlphaS, xrayMode ? 0.36 : 1.0);
    gl.uniform1f(uHighS, selectedId === p.id ? 1.0 : 0.0);
    gl.bindBuffer(gl.ARRAY_BUFFER, p.posBuf);
    gl.enableVertexAttribArray(aPosS); gl.vertexAttribPointer(aPosS, 3, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, p.norBuf);
    gl.enableVertexAttribArray(aNorS); gl.vertexAttribPointer(aNorS, 3, gl.FLOAT, false, 0, 0);
    gl.drawArrays(gl.TRIANGLES, 0, p.vertCount);
  }
  gl.depthMask(true);

  // Crisp edge pass
  if (showEdges) {
    gl.useProgram(progEdge);
    gl.uniformMatrix4fv(gl.getUniformLocation(progEdge, 'uProj'), false, proj);
    gl.uniformMatrix4fv(gl.getUniformLocation(progEdge, 'uView'), false, view);
    gl.uniform1i(gl.getUniformLocation(progEdge, 'uClipAxis'), clipAxis);
    gl.uniform1f(gl.getUniformLocation(progEdge, 'uClipPos'), clipPos);
    gl.uniform1f(gl.getUniformLocation(progEdge, 'uClipSign'), clipSign);
    const aPosE = gl.getAttribLocation(progEdge, 'aPos');
    const uModelE = gl.getUniformLocation(progEdge, 'uModel');
    gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
    for (const p of gpuParts) {
      if (!p.visible || !p.edgBuf) continue;
      gl.uniformMatrix4fv(uModelE, false, partModelMat(p));
      gl.bindBuffer(gl.ARRAY_BUFFER, p.edgBuf);
      gl.enableVertexAttribArray(aPosE); gl.vertexAttribPointer(aPosE, 3, gl.FLOAT, false, 0, 0);
      gl.drawArrays(gl.LINES, 0, p.edgeVertCount);
    }
    gl.disable(gl.BLEND);
  }
  requestAnimationFrame(drawFrame);
}
requestAnimationFrame(drawFrame);
</script>
</body>
</html>
"""


def export_interactive_3d_html(
    source_path: str | Path,
    *,
    out_dir: Path | None = None,
    output_name: str | None = None,
    title: str | None = None,
    part_names: list[str] | None = None,
) -> dict[str, Any]:
    """Export a standalone zero-server interactive 3D WebGL `.html` viewer for a STEP or mesh.json."""
    src = Path(source_path).resolve()
    if not src.is_file():
        raise FileNotFoundError(f"输入文件不存在：{src}")

    ext = src.suffix.casefold()
    if ext in {".step", ".stp"}:
        scene = _extract_step_scene(src, part_names=part_names)
    elif ext == ".json":
        scene = _extract_mesh_json_scene(src)
    else:
        raise ValueError(f"仅支持 .STEP/.STP 或 .mesh.json 输入，收到：{src.name}")

    if title:
        scene["title"] = str(title).strip()

    target_dir = Path(out_dir).resolve() if out_dir is not None else src.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    stem = output_name or f"{src.stem}_interactive_3d"
    html_path = target_dir / f"{stem}.html"

    safe_title = scene["title"].replace("<", "&lt;").replace(">", "&gt;")
    scene_json = json.dumps(scene, separators=(",", ":"), ensure_ascii=False)
    html_text = _HTML_TEMPLATE.replace("__PAGE_TITLE__", safe_title).replace("__SCENE_JSON__", scene_json)
    html_path.write_text(html_text, encoding="utf-8")

    return {
        "ok": True,
        "engine": "aimr_offline_webgl_html_v1",
        "sw_solver_calls": 0,
        "exported_at": _utc_now(),
        "source_path": str(src),
        "source_kind": scene["source_kind"],
        "html_path": str(html_path),
        "html_bytes": html_path.stat().st_size,
        "html_sha256": _sha256_file(html_path),
        "offline_zero_cdn": True,
        "part_count": len(scene["parts"]),
        "triangle_count": int(scene["triangle_count"]),
        "edge_count": int(scene["edge_count"]),
        "has_animation": len(scene["stations"]) > 1,
        "station_count": len(scene["stations"]),
        "dims_mm": scene["dims_mm"],
    }


_FEA_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>__PAGE_TITLE__ — AIMR 3D FEA Viewer</title>
<style>
  *{box-sizing:border-box;margin:0;padding:0}
  html,body{width:100%;height:100%;overflow:hidden;background:#0a1020;color:#e2e8f0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
  #glCanvas{position:fixed;inset:0;width:100%;height:100%;display:block;cursor:grab}
  #glCanvas:active{cursor:grabbing}
  .hud-top{position:fixed;top:14px;left:14px;right:14px;display:flex;justify-content:space-between;align-items:flex-start;gap:12px;pointer-events:none;z-index:10;flex-wrap:wrap}
  .card{pointer-events:auto;background:rgba(13,20,38,0.88);backdrop-filter:blur(10px);border:1px solid rgba(148,163,184,0.22);border-radius:12px;padding:10px 14px;box-shadow:0 12px 32px rgba(0,0,0,0.45)}
  .title{font-size:14px;font-weight:700;color:#f8fafc;margin-bottom:6px;max-width:560px}
  .kpis{display:flex;gap:8px;flex-wrap:wrap;font-size:12px}
  .kpi{background:rgba(30,41,59,0.75);border:1px solid rgba(148,163,184,0.18);border-radius:8px;padding:3px 8px;color:#cbd5e1}
  .kpi b{color:#38bdf8}
  .kpi.pass b{color:#34d399}
  .kpi.fail b{color:#fb7185}
  .panel{position:fixed;right:14px;top:92px;width:258px;max-height:calc(100vh - 110px);overflow-y:auto;z-index:10}
  .sec{margin-bottom:11px;padding-bottom:9px;border-bottom:1px solid rgba(148,163,184,0.14)}
  .sec:last-child{margin-bottom:0;padding-bottom:0;border-bottom:none}
  .sec-lbl{font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.05em;color:#94a3b8;margin-bottom:6px;display:flex;justify-content:space-between}
  .row{display:flex;gap:6px;align-items:center;flex-wrap:wrap}
  button{background:rgba(30,41,59,0.88);color:#e2e8f0;border:1px solid rgba(148,163,184,0.26);border-radius:8px;padding:5px 9px;font-size:12px;font-weight:600;cursor:pointer;transition:all 0.14s}
  button:hover{border-color:#38bdf8;background:rgba(56,189,248,0.18)}
  button.active{background:linear-gradient(135deg,#0ea5e9,#0284c7);border-color:#7dd3fc;color:#fff}
  button.play-on{background:linear-gradient(135deg,#10b981,#059669);border-color:#6ee7b7;color:#fff}
  input[type=range]{width:100%;accent-color:#38bdf8;cursor:pointer}
  .colorbar-wrap{position:fixed;left:14px;bottom:14px;width:236px;z-index:10}
  .cb-bar{height:14px;border-radius:6px;border:1px solid rgba(255,255,255,0.2);margin:5px 0}
  .cb-ticks{display:flex;justify-content:space-between;font-size:11px;color:#cbd5e1;font-variant-numeric:tabular-nums}
  .hint{position:fixed;left:50%;bottom:14px;transform:translateX(-50%);font-size:11px;color:#94a3b8;background:rgba(13,20,38,0.75);padding:5px 11px;border-radius:999px;border:1px solid rgba(148,163,184,0.16);pointer-events:none;z-index:9;white-space:nowrap}
  @media(max-width:740px){.panel{width:215px;top:auto;bottom:14px;right:10px}.hint{display:none}}
</style>
</head>
<body>
<canvas id="glCanvas"></canvas>

<div class="hud-top">
  <div class="card">
    <div class="title" id="feaTitle"></div>
    <div class="kpis" id="kpiRow"></div>
  </div>
</div>

<div class="card panel">
  <div class="sec">
    <div class="sec-lbl"><span>Contour Field</span></div>
    <div class="row">
      <button id="btnVM" class="active" type="button">Von Mises (MPa)</button>
      <button id="btnDisp" type="button">Displacement (mm)</button>
    </div>
  </div>
  <div class="sec">
    <div class="sec-lbl"><span>Deformation Scale</span><span id="defVal">1.0x</span></div>
    <input id="defSlider" type="range" min="0" max="3" step="0.05" value="1">
    <div class="row" style="margin-top:7px">
      <button id="btnAnim" class="play-on" type="button">Pause Pulse</button>
      <button id="btnGhost" class="active" type="button">Ghost Ref</button>
    </div>
  </div>
  <div class="sec">
    <div class="sec-lbl"><span>Section Cutaway</span><span id="clipVal">Off</span></div>
    <div class="row" style="margin-bottom:6px">
      <button class="clip-btn active" data-axis="0" type="button">Off</button>
      <button class="clip-btn" data-axis="1" type="button">X</button>
      <button class="clip-btn" data-axis="2" type="button">Y</button>
      <button class="clip-btn" data-axis="3" type="button">Z</button>
      <button id="btnFlip" type="button">Flip</button>
    </div>
    <input id="clipSlider" type="range" min="-1" max="1" step="0.01" value="0" disabled>
  </div>
  <div class="sec">
    <div class="row">
      <button id="btnReset" type="button">Reset View</button>
      <button id="btnSnap" type="button">PNG Snapshot</button>
    </div>
  </div>
</div>

<div class="card colorbar-wrap">
  <div class="sec-lbl" style="margin-bottom:2px"><span id="cbTitle">Von Mises Stress (MPa)</span><span id="cbTag">C3D10</span></div>
  <div class="cb-bar" id="cbBar"></div>
  <div class="cb-ticks"><span id="cbMin">0</span><span id="cbMid">0</span><span id="cbMax">0</span></div>
</div>

<div class="hint">Drag: Orbit · Right/Shift+Drag: Pan · Scroll: Zoom · Zero-CDN Offline WebGL FEA</div>

<script>
(function(){
  const DATA = __FEA_JSON__;
  document.getElementById("feaTitle").textContent = DATA.title;
  const kpi = document.getElementById("kpiRow");
  const sfCls = DATA.safety_factor >= 1.0 ? "pass" : "fail";
  const parts = [
    `<span class="kpi ${sfCls}">SF: <b>${DATA.safety_factor.toFixed(2)}</b></span>`,
    `<span class="kpi">P99.5 VM: <b>${DATA.eng_vm_mpa.toFixed(1)} MPa</b></span>`,
    `<span class="kpi">Yield: <b>${DATA.yield_mpa.toFixed(0)} MPa</b></span>`,
    `<span class="kpi">Max Disp: <b>${DATA.max_disp_mm.toFixed(4)} mm</b></span>`,
    `<span class="kpi">Tris: <b>${DATA.tri_count.toLocaleString()}</b></span>`
  ];
  if (DATA.first_freq_hz) parts.push(`<span class="kpi">f1: <b>${DATA.first_freq_hz.toFixed(1)} Hz</b></span>`);
  kpi.innerHTML = parts.join("");

  function b64ToF32(b64){
    const raw = atob(b64), len = raw.length, bytes = new Uint8Array(len);
    for (let i = 0; i < len; i++) bytes[i] = raw.charCodeAt(i);
    return new Float32Array(bytes.buffer);
  }

  const posArr = b64ToF32(DATA.pos_b64);
  const nrmArr = b64ToF32(DATA.nrm_b64);
  const dispArr = b64ToF32(DATA.disp_b64);
  const vmArr = b64ToF32(DATA.vm_b64);
  const umagArr = b64ToF32(DATA.umag_b64);
  const ghostArr = b64ToF32(DATA.ghost_b64);
  const vertCount = posArr.length / 3;
  const ghostCount = ghostArr.length / 3;

  const canvas = document.getElementById("glCanvas");
  const gl = canvas.getContext("webgl", {antialias:true, preserveDrawingBuffer:true});
  if (!gl) { document.body.innerHTML = "<h2 style='padding:24px'>WebGL not supported</h2>"; return; }

  const VS = `
    attribute vec3 aPos;
    attribute vec3 aNrm;
    attribute vec3 aDisp;
    attribute float aVal;
    uniform mat4 uMVP;
    uniform mat3 uNrmMat;
    uniform float uScale;
    varying vec3 vNrm;
    varying vec3 vWorld;
    varying float vVal;
    void main(){
      vec3 p = aPos + aDisp * uScale;
      vWorld = p;
      vNrm = normalize(uNrmMat * aNrm);
      vVal = aVal;
      gl_Position = uMVP * vec4(p, 1.0);
    }`;
  const FS = `
    precision mediump float;
    varying vec3 vNrm;
    varying vec3 vWorld;
    varying float vVal;
    uniform float uMinVal;
    uniform float uMaxVal;
    uniform int uMode;
    uniform int uClipAxis;
    uniform float uClipPos;
    uniform float uClipSign;
    vec3 turbo(float t){
      t = clamp(t, 0.0, 1.0);
      vec3 c0 = vec3(0.11, 0.20, 0.62);
      vec3 c1 = vec3(0.12, 0.68, 0.85);
      vec3 c2 = vec3(0.24, 0.84, 0.42);
      vec3 c3 = vec3(0.98, 0.82, 0.16);
      vec3 c4 = vec3(0.88, 0.18, 0.14);
      if (t < 0.25) return mix(c0, c1, t*4.0);
      if (t < 0.50) return mix(c1, c2, (t-0.25)*4.0);
      if (t < 0.75) return mix(c2, c3, (t-0.50)*4.0);
      return mix(c3, c4, (t-0.75)*4.0);
    }
    vec3 plasma(float t){
      t = clamp(t, 0.0, 1.0);
      vec3 c0 = vec3(0.11, 0.06, 0.42);
      vec3 c1 = vec3(0.55, 0.14, 0.64);
      vec3 c2 = vec3(0.88, 0.36, 0.36);
      vec3 c3 = vec3(0.98, 0.88, 0.22);
      if (t < 0.33) return mix(c0, c1, t*3.0);
      if (t < 0.66) return mix(c1, c2, (t-0.33)*3.0);
      return mix(c2, c3, (t-0.66)*3.0);
    }
    void main(){
      if (uClipAxis == 1 && (vWorld.x - uClipPos) * uClipSign > 0.0) discard;
      if (uClipAxis == 2 && (vWorld.y - uClipPos) * uClipSign > 0.0) discard;
      if (uClipAxis == 3 && (vWorld.z - uClipPos) * uClipSign > 0.0) discard;
      float t = (vVal - uMinVal) / max(uMaxVal - uMinVal, 1e-6);
      vec3 base = (uMode == 0) ? turbo(t) : plasma(t);
      vec3 n = normalize(vNrm);
      if (!gl_FrontFacing) n = -n;
      float diff1 = max(dot(n, normalize(vec3(0.55, 0.70, 0.85))), 0.0);
      float diff2 = max(dot(n, normalize(vec3(-0.6, -0.35, 0.45))), 0.0);
      float shade = 0.40 + 0.50 * diff1 + 0.18 * diff2;
      vec3 col = base * shade + vec3(0.08) * pow(diff1, 12.0);
      gl_FragColor = vec4(col, 1.0);
    }`;
  const GVS = `attribute vec3 aPos; uniform mat4 uMVP; void main(){ gl_Position = uMVP * vec4(aPos, 1.0); }`;
  const GFS = `precision mediump float; void main(){ gl_FragColor = vec4(0.55, 0.72, 0.90, 0.26); }`;

  function compile(src, type){
    const s = gl.createShader(type);
    gl.shaderSource(s, src);
    gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    return s;
  }
  function makeProg(vs, fs){
    const p = gl.createProgram();
    gl.attachShader(p, compile(vs, gl.VERTEX_SHADER));
    gl.attachShader(p, compile(fs, gl.FRAGMENT_SHADER));
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
    return p;
  }
  const prog = makeProg(VS, FS);
  const gProg = makeProg(GVS, GFS);

  function mkBuf(arr){
    const b = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, b);
    gl.bufferData(gl.ARRAY_BUFFER, arr, gl.STATIC_DRAW);
    return b;
  }
  const bPos = mkBuf(posArr), bNrm = mkBuf(nrmArr), bDisp = mkBuf(dispArr);
  const bVM = mkBuf(vmArr), bUM = mkBuf(umagArr), bGhost = mkBuf(ghostArr);

  const ctr = DATA.center, radius = Math.max(DATA.radius, 1.0);
  const bmin = DATA.bbox_min, bmax = DATA.bbox_max;
  let yaw = 0.68, pitch = 0.48, dist = radius * 2.8, panX = 0, panY = 0;
  let fieldMode = 0, userScale = 1.0, animOn = true, showGhost = true;
  let clipAxis = 0, clipFrac = 0.0, clipSign = 1.0;

  function updateLegend(){
    const isVM = fieldMode === 0;
    const vmax = isVM ? DATA.vm_scale_max : DATA.umag_max;
    document.getElementById("cbTitle").textContent = isVM ? "Von Mises Stress (MPa)" : "Total Displacement (mm)";
    document.getElementById("cbBar").style.background = isVM
      ? "linear-gradient(90deg,#1c339e,#1fadd9,#3dd66b,#fad129,#e02e24)"
      : "linear-gradient(90deg,#1c0f6b,#8c24a3,#e05c5c,#fae038)";
    document.getElementById("cbMin").textContent = "0";
    document.getElementById("cbMid").textContent = (vmax * 0.5).toFixed(isVM ? 1 : 4);
    document.getElementById("cbMax").textContent = vmax.toFixed(isVM ? 1 : 4);
  }
  updateLegend();

  document.getElementById("btnVM").onclick = () => { fieldMode = 0; document.getElementById("btnVM").classList.add("active"); document.getElementById("btnDisp").classList.remove("active"); updateLegend(); };
  document.getElementById("btnDisp").onclick = () => { fieldMode = 1; document.getElementById("btnDisp").classList.add("active"); document.getElementById("btnVM").classList.remove("active"); updateLegend(); };
  const defSlider = document.getElementById("defSlider");
  defSlider.oninput = () => { userScale = parseFloat(defSlider.value); document.getElementById("defVal").textContent = userScale.toFixed(2) + "x"; };
  const btnAnim = document.getElementById("btnAnim");
  btnAnim.onclick = () => { animOn = !animOn; btnAnim.textContent = animOn ? "Pause Pulse" : "Play Pulse"; btnAnim.classList.toggle("play-on", animOn); };
  const btnGhost = document.getElementById("btnGhost");
  btnGhost.onclick = () => { showGhost = !showGhost; btnGhost.classList.toggle("active", showGhost); };
  const clipSlider = document.getElementById("clipSlider");
  document.querySelectorAll(".clip-btn").forEach(btn => {
    btn.onclick = () => {
      document.querySelectorAll(".clip-btn").forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      clipAxis = parseInt(btn.dataset.axis, 10);
      clipSlider.disabled = (clipAxis === 0);
      document.getElementById("clipVal").textContent = clipAxis === 0 ? "Off" : (["","X","Y","Z"][clipAxis] + " " + Math.round(clipFrac*50+50) + "%");
    };
  });
  clipSlider.oninput = () => { clipFrac = parseFloat(clipSlider.value); if (clipAxis) document.getElementById("clipVal").textContent = ["","X","Y","Z"][clipAxis] + " " + Math.round(clipFrac*50+50) + "%"; };
  document.getElementById("btnFlip").onclick = () => { clipSign = -clipSign; };
  document.getElementById("btnReset").onclick = () => { yaw = 0.68; pitch = 0.48; dist = radius * 2.8; panX = 0; panY = 0; };
  document.getElementById("btnSnap").onclick = () => { const a = document.createElement("a"); a.download = "aimr_fea_3d_snapshot.png"; a.href = canvas.toDataURL("image/png"); a.click(); };

  let dragging = false, panning = false, lx = 0, ly = 0;
  canvas.addEventListener("contextmenu", e => e.preventDefault());
  canvas.addEventListener("mousedown", e => { dragging = true; panning = (e.button === 2 || e.shiftKey); lx = e.clientX; ly = e.clientY; });
  window.addEventListener("mouseup", () => { dragging = false; });
  window.addEventListener("mousemove", e => {
    if (!dragging) return;
    const dx = e.clientX - lx, dy = e.clientY - ly;
    lx = e.clientX; ly = e.clientY;
    if (panning) { panX += dx * dist * 0.0014; panY -= dy * dist * 0.0014; }
    else { yaw -= dx * 0.007; pitch = Math.max(-1.48, Math.min(1.48, pitch + dy * 0.007)); }
  });
  canvas.addEventListener("wheel", e => { e.preventDefault(); dist *= (e.deltaY > 0 ? 1.09 : 0.91); dist = Math.max(radius*0.4, Math.min(radius*14, dist)); }, {passive:false});

  function mul4(a,b){const o=new Float32Array(16);for(let c=0;c<4;c++)for(let r=0;r<4;r++)o[c*4+r]=a[r]*b[c*4]+a[4+r]*b[c*4+1]+a[8+r]*b[c*4+2]+a[12+r]*b[c*4+3];return o;}
  function persp(fov,asp,n,f){const t=1/Math.tan(fov/2),o=new Float32Array(16);o[0]=t/asp;o[5]=t;o[10]=(f+n)/(n-f);o[11]=-1;o[14]=2*f*n/(n-f);return o;}
  function lookAt(ex,ey,ez,tx,ty,tz){
    let zx=ex-tx,zy=ey-ty,zz=ez-tz,l=Math.hypot(zx,zy,zz)||1;zx/=l;zy/=l;zz/=l;
    let xx=-zy,xy=zx,xz=0;l=Math.hypot(xx,xy,xz)||1;xx/=l;xy/=l;xz/=l;
    const yx=zy*xz-zz*xy,yy=zz*xx-zx*xz,yz=zx*xy-zy*xx;
    return new Float32Array([xx,yx,zx,0, xy,yy,zy,0, xz,yz,zz,0, -(xx*ex+xy*ey+xz*ez),-(yx*ex+yy*ey+yz*ez),-(zx*ex+zy*ey+zz*ez),1]);
  }

  function resize(){
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.floor(window.innerWidth * dpr), h = Math.floor(window.innerHeight * dpr);
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; gl.viewport(0, 0, w, h); }
  }

  const tStart = performance.now();
  function frame(){
    resize();
    gl.clearColor(0.04, 0.065, 0.125, 1.0);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.enable(gl.DEPTH_TEST);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);

    const asp = canvas.width / Math.max(canvas.height, 1);
    const ex = ctr[0] + dist * Math.cos(pitch) * Math.cos(yaw);
    const ey = ctr[1] + dist * Math.cos(pitch) * Math.sin(yaw);
    const ez = ctr[2] + dist * Math.sin(pitch);
    const V = lookAt(ex, ey, ez, ctr[0], ctr[1], ctr[2]);
    const T = new Float32Array([1,0,0,0, 0,1,0,0, 0,0,1,0, panX,panY,0,1]);
    const P = persp(0.68, asp, radius*0.02, radius*40);
    const MVP = mul4(P, mul4(T, V));
    const nrmMat = new Float32Array([V[0],V[1],V[2], V[4],V[5],V[6], V[8],V[9],V[10]]);

    const phase = animOn ? (0.5 - 0.5 * Math.cos((performance.now() - tStart) * 0.0022)) : 1.0;
    const effScale = DATA.auto_deform_scale * userScale * phase;

    gl.useProgram(prog);
    gl.uniformMatrix4fv(gl.getUniformLocation(prog, "uMVP"), false, MVP);
    gl.uniformMatrix3fv(gl.getUniformLocation(prog, "uNrmMat"), false, nrmMat);
    gl.uniform1f(gl.getUniformLocation(prog, "uScale"), effScale);
    gl.uniform1f(gl.getUniformLocation(prog, "uMinVal"), 0.0);
    gl.uniform1f(gl.getUniformLocation(prog, "uMaxVal"), fieldMode === 0 ? DATA.vm_scale_max : DATA.umag_max);
    gl.uniform1i(gl.getUniformLocation(prog, "uMode"), fieldMode);
    gl.uniform1i(gl.getUniformLocation(prog, "uClipAxis"), clipAxis);
    const axIdx = Math.max(0, clipAxis - 1);
    const clipPos = 0.5 * (bmin[axIdx] + bmax[axIdx]) + 0.5 * (bmax[axIdx] - bmin[axIdx]) * clipFrac;
    gl.uniform1f(gl.getUniformLocation(prog, "uClipPos"), clipPos);
    gl.uniform1f(gl.getUniformLocation(prog, "uClipSign"), clipSign);

    function bindAttr(name, buf, sz){
      const loc = gl.getAttribLocation(prog, name);
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.enableVertexAttribArray(loc);
      gl.vertexAttribPointer(loc, sz, gl.FLOAT, false, 0, 0);
    }
    bindAttr("aPos", bPos, 3);
    bindAttr("aNrm", bNrm, 3);
    bindAttr("aDisp", bDisp, 3);
    bindAttr("aVal", fieldMode === 0 ? bVM : bUM, 1);
    gl.drawArrays(gl.TRIANGLES, 0, vertCount);

    if (showGhost && ghostCount > 0) {
      gl.useProgram(gProg);
      gl.uniformMatrix4fv(gl.getUniformLocation(gProg, "uMVP"), false, MVP);
      const gloc = gl.getAttribLocation(gProg, "aPos");
      gl.bindBuffer(gl.ARRAY_BUFFER, bGhost);
      gl.enableVertexAttribArray(gloc);
      gl.vertexAttribPointer(gloc, 3, gl.FLOAT, false, 0, 0);
      gl.drawArrays(gl.LINES, 0, ghostCount);
    }
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
})();
</script>
</body>
</html>
"""


def export_fea_interactive_html(
    nodes: np.ndarray,
    surface_tris: np.ndarray,
    node_vm: np.ndarray,
    out_html: str | Path,
    *,
    u_xyz: np.ndarray | None = None,
    title: str = "AIMR 3D C3D10 FEA",
    yield_mpa: float = 235.0,
    eng_vm_mpa: float = 0.0,
    max_disp_mm: float = 0.0,
    safety_factor: float = 0.0,
    first_freq_hz: float | None = None,
    deform_scale: float | None = None,
) -> dict[str, Any]:
    """Export a zero-CDN interactive 3D WebGL FEA Von Mises & Animated Deformation HTML viewer."""
    pts = np.asarray(nodes, dtype=np.float64)
    tris = np.asarray(surface_tris, dtype=np.int64)
    vm = np.asarray(node_vm, dtype=np.float64).reshape(-1)
    if u_xyz is None:
        disp = np.zeros_like(pts, dtype=np.float64)
    else:
        disp = np.asarray(u_xyz, dtype=np.float64).reshape(-1, 3)

    if len(tris) == 0:
        raise ValueError("surface_tris 为空，无法导出 3D FEA 交互 HTML")

    p0 = pts[tris[:, 0]]
    p1 = pts[tris[:, 1]]
    p2 = pts[tris[:, 2]]
    fn = np.cross(p1 - p0, p2 - p0)
    fl = np.linalg.norm(fn, axis=1, keepdims=True)
    fn = fn / np.maximum(fl, 1e-12)

    tri_pos = pts[tris].reshape(-1, 3)
    tri_disp = disp[tris].reshape(-1, 3)
    tri_nrm = np.repeat(fn, 3, axis=0)
    tri_vm = vm[tris].reshape(-1)
    umag = np.linalg.norm(disp, axis=1)
    tri_umag = umag[tris].reshape(-1)

    # Extract clean undeformed silhouette/sharp feature edges (> 28 deg dihedral) for reference ghost wireframe
    edge_map: dict[tuple[int, int], list[int]] = {}
    for ti in range(len(tris)):
        a, b, c = int(tris[ti, 0]), int(tris[ti, 1]), int(tris[ti, 2])
        for u, v in ((a, b), (b, c), (c, a)):
            k = (u, v) if u < v else (v, u)
            edge_map.setdefault(k, []).append(ti)
    ghost_seg: list[float] = []
    cos_thr = math.cos(math.radians(28.0))
    for (u, v), adj in edge_map.items():
        keep = len(adj) == 1
        if not keep and len(adj) >= 2:
            dot_v = float(np.dot(fn[adj[0]], fn[adj[1]]))
            keep = dot_v < cos_thr
        if keep:
            ghost_seg.extend(pts[u].tolist())
            ghost_seg.extend(pts[v].tolist())
    ghost_arr = np.asarray(ghost_seg, dtype=np.float32)

    bmin = np.min(tri_pos, axis=0)
    bmax = np.max(tri_pos, axis=0)
    center = 0.5 * (bmin + bmax)
    radius = max(float(np.linalg.norm(bmax - bmin)) * 0.5, 1.0)
    max_u = max(float(np.max(umag)) if len(umag) else 0.0, float(max_disp_mm))
    if deform_scale is not None and float(deform_scale) >= 0.0:
        auto_scale = float(deform_scale)
    else:
        auto_scale = (0.09 * (2.0 * radius) / max_u) if max_u > 1e-9 else 0.0
    vm_p995 = float(np.percentile(tri_vm, 99.5)) if len(tri_vm) else 1.0
    vm_scale_max = max(float(eng_vm_mpa), vm_p995, 1e-3)

    payload = {
        "title": str(title),
        "yield_mpa": float(yield_mpa),
        "eng_vm_mpa": float(eng_vm_mpa if eng_vm_mpa > 0.0 else vm_p995),
        "vm_scale_max": float(vm_scale_max),
        "max_disp_mm": float(max_u),
        "umag_max": max(float(max_u), 1e-6),
        "safety_factor": float(safety_factor),
        "first_freq_hz": float(first_freq_hz) if first_freq_hz else None,
        "auto_deform_scale": round(float(auto_scale), 4),
        "tri_count": int(len(tris)),
        "center": [round(float(c), 4) for c in center],
        "radius": round(float(radius), 4),
        "bbox_min": [round(float(v), 4) for v in bmin],
        "bbox_max": [round(float(v), 4) for v in bmax],
        "pos_b64": _f32_b64(tri_pos),
        "nrm_b64": _f32_b64(tri_nrm),
        "disp_b64": _f32_b64(tri_disp),
        "vm_b64": _f32_b64(tri_vm),
        "umag_b64": _f32_b64(tri_umag),
        "ghost_b64": _f32_b64(ghost_arr),
    }

    html_path = Path(out_html).resolve()
    html_path.parent.mkdir(parents=True, exist_ok=True)
    safe_title = str(title).replace("<", "&lt;").replace(">", "&gt;")
    html_text = _FEA_HTML_TEMPLATE.replace("__PAGE_TITLE__", safe_title).replace(
        "__FEA_JSON__", json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    )
    html_path.write_text(html_text, encoding="utf-8")
    return {
        "ok": True,
        "html_path": str(html_path),
        "html_bytes": html_path.stat().st_size,
        "html_sha256": _sha256_file(html_path),
        "offline_zero_cdn": True,
        "triangle_count": int(len(tris)),
        "auto_deform_scale": payload["auto_deform_scale"],
    }
