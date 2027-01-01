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
