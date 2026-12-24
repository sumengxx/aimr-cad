/**
 * Pure Open-Source Interactive 3D CAD Math, B-rep Ray Picking & Parametric Equations UI Helpers.
 * Zero CDN · Zero external dependencies · UMD (Browser + Node CommonJS).
 */
(function (root, factory) {
  const api = factory();
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.workbenchInteractiveCad = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  function esc(s) {
    return String(s ?? '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  // ---- Exact 4x4 Column-Major Matrix Inverse ----
  function mat4Invert(m) {
    if (!m || m.length < 16) return null;
    const out = new Float32Array(16);
    const a00 = m[0], a01 = m[1], a02 = m[2], a03 = m[3];
    const a10 = m[4], a11 = m[5], a12 = m[6], a13 = m[7];
    const a20 = m[8], a21 = m[9], a22 = m[10], a23 = m[11];
    const a30 = m[12], a31 = m[13], a32 = m[14], a33 = m[15];

    const b00 = a00 * a11 - a01 * a10;
    const b01 = a00 * a12 - a02 * a10;
    const b02 = a00 * a13 - a03 * a10;
    const b03 = a01 * a12 - a02 * a11;
    const b04 = a01 * a13 - a03 * a11;
    const b05 = a02 * a13 - a03 * a12;
    const b06 = a20 * a31 - a21 * a30;
    const b07 = a20 * a32 - a22 * a30;
    const b08 = a20 * a33 - a23 * a30;
    const b09 = a21 * a32 - a22 * a31;
    const b10 = a21 * a33 - a23 * a31;
    const b11 = a22 * a33 - a23 * a32;

    let det = b00 * b11 - b01 * b10 + b02 * b09 + b03 * b08 - b04 * b07 + b05 * b06;
    if (!Number.isFinite(det) || Math.abs(det) < 1e-12) return null;
    det = 1.0 / det;

    out[0] = (a11 * b11 - a12 * b10 + a13 * b09) * det;
    out[1] = (a02 * b10 - a01 * b11 - a03 * b09) * det;
    out[2] = (a31 * b05 - a32 * b04 + a33 * b03) * det;
    out[3] = (a22 * b04 - a21 * b05 - a23 * b03) * det;
    out[4] = (a12 * b08 - a10 * b11 - a13 * b07) * det;
    out[5] = (a00 * b11 - a02 * b08 + a03 * b07) * det;
    out[6] = (a32 * b02 - a30 * b05 - a33 * b01) * det;
    out[7] = (a20 * b05 - a22 * b02 + a23 * b01) * det;
    out[8] = (a10 * b10 - a11 * b08 + a13 * b06) * det;
    out[9] = (a01 * b08 - a00 * b10 - a03 * b06) * det;
    out[10] = (a30 * b04 - a31 * b02 + a33 * b00) * det;
    out[11] = (a21 * b02 - a20 * b04 - a23 * b00) * det;
    out[12] = (a11 * b07 - a10 * b09 - a12 * b06) * det;
    out[13] = (a00 * b09 - a01 * b07 + a02 * b06) * det;
    out[14] = (a31 * b01 - a30 * b03 - a32 * b00) * det;
    out[15] = (a20 * b03 - a21 * b01 + a22 * b00) * det;
    return out;
  }

  function _transformVec4(inv, x, y, z, w) {
    const ox = inv[0] * x + inv[4] * y + inv[8] * z + inv[12] * w;
    const oy = inv[1] * x + inv[5] * y + inv[9] * z + inv[13] * w;
    const oz = inv[2] * x + inv[6] * y + inv[10] * z + inv[14] * w;
    const ow = inv[3] * x + inv[7] * y + inv[11] * z + inv[15] * w;
    if (Math.abs(ow) < 1e-12) return null;
    return [ox / ow, oy / ow, oz / ow];
  }

  function unprojectCanvasRay(canvasX, canvasY, width, height, mvp) {
    const inv = mat4Invert(mvp);
    if (!inv || !width || !height) return null;
    const ndcX = (2.0 * canvasX) / width - 1.0;
    const ndcY = 1.0 - (2.0 * canvasY) / height;
    const pNear = _transformVec4(inv, ndcX, ndcY, -1.0, 1.0);
    const pFar = _transformVec4(inv, ndcX, ndcY, 1.0, 1.0);
    if (!pNear || !pFar) return null;
    const dx = pFar[0] - pNear[0];
    const dy = pFar[1] - pNear[1];
    const dz = pFar[2] - pNear[2];
    const len = Math.hypot(dx, dy, dz);
    if (len < 1e-10) return null;
    return {
      origin: pNear,
      dir: [dx / len, dy / len, dz / len],
    };
  }

  // ---- Exact Möller–Trumbore Ray-Triangle Intersection ----
  function rayIntersectTriangle(origin, dir, a, b, c) {
    const e1x = b[0] - a[0], e1y = b[1] - a[1], e1z = b[2] - a[2];
    const e2x = c[0] - a[0], e2y = c[1] - a[1], e2z = c[2] - a[2];
    const hx = dir[1] * e2z - dir[2] * e2y;
    const hy = dir[2] * e2x - dir[0] * e2z;
    const hz = dir[0] * e2y - dir[1] * e2x;
    const det = e1x * hx + e1y * hy + e1z * hz;
    if (Math.abs(det) < 1e-9) return null;
    const invDet = 1.0 / det;
    const sx = origin[0] - a[0], sy = origin[1] - a[1], sz = origin[2] - a[2];
    const u = invDet * (sx * hx + sy * hy + sz * hz);
    if (u < -1e-6 || u > 1.0 + 1e-6) return null;
    const qx = sy * e1z - sz * e1y;
    const qy = sz * e1x - sx * e1z;
    const qz = sx * e1y - sy * e1x;
    const v = invDet * (dir[0] * qx + dir[1] * qy + dir[2] * qz);
    if (v < -1e-6 || u + v > 1.0 + 1e-6) return null;
    const t = invDet * (e2x * qx + e2y * qy + e2z * qz);
    if (t <= 1e-6) return null;
    return {
      t,
      point: [
        origin[0] + dir[0] * t,
        origin[1] + dir[1] * t,
        origin[2] + dir[2] * t,
      ],
    };
  }

  function _distPointToSegment2D(px, py, ax, ay, bx, by) {
    const dx = bx - ax;
    const dy = by - ay;
    const len2 = dx * dx + dy * dy;
    if (len2 < 1e-9) return { dist: Math.hypot(px - ax, py - ay), t: 0 };
    const t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / len2));
    return { dist: Math.hypot(px - (ax + t * dx), py - (ay + t * dy)), t };
  }

  // ---- B-rep Face Raycast Picking ----
  function pickTopologyFace(scene, ray, clip, getOffsetFn) {
    if (!scene || !ray || !Array.isArray(scene.parts)) return null;
    let best = null;
    for (const part of scene.parts) {
      const faces = Array.isArray(part.faces) ? part.faces : [];
      const pos = part.positions || [];
      if (!faces.length || pos.length < 9) continue;
      const off = typeof getOffsetFn === 'function' ? getOffsetFn(part) : [0, 0, 0];

      for (const face of faces) {
        const triStart = Number(face.tri_start || 0);
        const triCount = Number(face.tri_count || 0);
        if (triCount <= 0) continue;
        for (let ti = 0; ti < triCount; ti++) {
          const base = (triStart + ti) * 9;
          if (base + 8 >= pos.length) break;
          const a = [pos[base] + off[0], pos[base + 1] + off[1], pos[base + 2] + off[2]];
          const b = [pos[base + 3] + off[0], pos[base + 4] + off[1], pos[base + 5] + off[2]];
          const c = [pos[base + 6] + off[0], pos[base + 7] + off[1], pos[base + 8] + off[2]];
          const hit = rayIntersectTriangle(ray.origin, ray.dir, a, b, c);
          if (!hit) continue;
          if (clip && clip.enabled) {
            const p = hit.point;
            if (p[0] * clip.normal[0] + p[1] * clip.normal[1] + p[2] * clip.normal[2] > clip.offset + 0.05) {
              continue;
            }
          }
          if (!best || hit.t < best.t) {
            best = {
              t: hit.t,
              partId: part.id || 'main',
              face,
              point_mm: hit.point.map((v) => Math.round(v * 1000) / 1000),
            };
          }
        }
      }
    }
    return best;
  }

  // ---- B-rep Edge Screen-Space Segment Picking ----
  function pickTopologyEdge(scene, canvasX, canvasY, width, height, mvp, clip, projectPoint3DFn, getOffsetFn, maxPx = 16) {
    if (!scene || !mvp || typeof projectPoint3DFn !== 'function' || !Array.isArray(scene.parts)) return null;
    let best = null;
    for (const part of scene.parts) {
      const edgesMeta = Array.isArray(part.edges_meta) ? part.edges_meta : [];
      const segs = part.edges || [];
      if (!edgesMeta.length || segs.length < 6) continue;
      const off = typeof getOffsetFn === 'function' ? getOffsetFn(part) : [0, 0, 0];

      for (const edge of edgesMeta) {
        const segStart = Number(edge.seg_start || 0);
        const segCount = Number(edge.seg_count || 0);
        if (segCount <= 0) continue;
        for (let si = 0; si < segCount; si++) {
          const base = (segStart + si) * 6;
          if (base + 5 >= segs.length) break;
          const p0 = [segs[base] + off[0], segs[base + 1] + off[1], segs[base + 2] + off[2]];
          const p1 = [segs[base + 3] + off[0], segs[base + 4] + off[1], segs[base + 5] + off[2]];
          const mid = [0.5 * (p0[0] + p1[0]), 0.5 * (p0[1] + p1[1]), 0.5 * (p0[2] + p1[2])];
          if (clip && clip.enabled) {
            if (mid[0] * clip.normal[0] + mid[1] * clip.normal[1] + mid[2] * clip.normal[2] > clip.offset + 0.05) {
              continue;
            }
          }
          const pr0 = projectPoint3DFn(p0, mvp, width, height);
          const pr1 = projectPoint3DFn(p1, mvp, width, height);
          if (!pr0.visible && !pr1.visible) continue;
          const d = _distPointToSegment2D(canvasX, canvasY, pr0.x, pr0.y, pr1.x, pr1.y);
          if (d.dist <= maxPx) {
            const depth = pr0.depth * (1 - d.t) + pr1.depth * d.t;
            const score = d.dist + (depth + 1.0) * 2.5;
            if (!best || score < best.score) {
              const hitPt = [
                p0[0] + (p1[0] - p0[0]) * d.t,
                p0[1] + (p1[1] - p0[1]) * d.t,
                p0[2] + (p1[2] - p0[2]) * d.t,
              ];
              best = {
                score,
                distPx: d.dist,
                partId: part.id || 'main',
                edge,
                point_mm: hitPt.map((v) => Math.round(v * 1000) / 1000),
              };
            }
          }
        }
      }
    }
    return best;
  }

  // ---- Human-Readable Descriptions & Direct-Edit Form Builder ----
  function describePickedFace(face) {
    if (!face) return '';
    const fid = face.face_id || `F${face.tag || '?'}`;
    if (face.kind === 'plane') {
      const n = Array.isArray(face.normal_mm) ? face.normal_mm.map((v) => Number(v).toFixed(2)).join(', ') : '-';
      return `平面 ${fid} · 面积 ${Number(face.area_mm2 || 0).toFixed(1)} mm² · 法向 (${n})`;
    }
    if (face.kind === 'cylinder') {
      const role = face.is_hole ? '内孔圆柱面' : '外圆柱面';
      const dia = face.diameter_mm != null ? `Ø${Number(face.diameter_mm).toFixed(2)} mm` : '';
      const h = face.height_mm != null ? ` · 高 ${Number(face.height_mm).toFixed(1)} mm` : '';
      return `${role} ${fid} · ${dia}${h}`;
    }
    return `曲面 ${fid} (${face.kind || 'surface'}) · 面积 ${Number(face.area_mm2 || 0).toFixed(1)} mm²`;
  }

  function describePickedEdges(edges) {
    if (!Array.isArray(edges) || !edges.length) return '';
    const ids = edges.map((e) => e.edge_id || `E${e.tag}`).join(', ');
    if (edges.length === 1) {
      const e = edges[0];
      const extra = e.kind === 'circle' && e.diameter_mm ? `圆弧 Ø${Number(e.diameter_mm).toFixed(2)} mm` : `长 ${Number(e.length_mm || 0).toFixed(1)} mm`;
      return `棱边 ${ids} (${extra})`;
    }
    return `已选 ${edges.length} 条棱边：${ids}`;
  }

  function renderDirectEditBarHtml(selection) {
    const faceSel = selection?.face || null;
    const edges = Array.isArray(selection?.edges) ? selection.edges : [];
    if (!faceSel && !edges.length) return '';

    if (faceSel && faceSel.face) {
      const f = faceSel.face;
      const ptTxt = Array.isArray(faceSel.point_mm) ? faceSel.point_mm.map((v) => Number(v).toFixed(1)).join(', ') : '-';
      if (f.kind === 'plane') {
        return `
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-bottom:6px">
            <strong style="font-size:12px;color:#0369a1">🎯 ${esc(describePickedFace(f))}</strong>
            <span class="note" style="font-size:11px">拾取点 (${esc(ptTxt)}) mm</span>
          </div>
          <div class="row" style="gap:6px;flex-wrap:wrap;align-items:center;font-size:12px">
            <select id="occDirectOpSelect" style="font-size:12px;padding:3px 6px">
              <option value="hole_on_face">在此面打圆孔</option>
              <option value="extrude_boss_circle">在此面拉伸圆柱凸台</option>
              <option value="extrude_boss_rect">在此面拉伸矩形凸台</option>
              <option value="extrude_cut_rect">在此面挖矩形盲槽</option>
            </select>
            <label style="display:inline-flex;align-items:center;gap:3px">Ø/宽(mm)<input id="occDirectDimA" type="number" step="0.5" min="0.5" value="10" style="width:62px;font-size:12px;padding:2px 4px"></label>
            <label style="display:inline-flex;align-items:center;gap:3px">高(mm)<input id="occDirectDimB" type="number" step="0.5" min="0.5" value="16" style="width:62px;font-size:12px;padding:2px 4px"></label>
            <label style="display:inline-flex;align-items:center;gap:3px">深(mm)<input id="occDirectDepth" type="number" step="0.5" min="0.5" value="10" style="width:62px;font-size:12px;padding:2px 4px"></label>
            <label style="display:inline-flex;align-items:center;gap:3px"><input id="occDirectThrough" type="checkbox" checked> 贯穿</label>
            <button type="button" class="button primary" id="occDirectApplyBtn" style="padding:3px 10px;font-size:12px">⚡ 应用至 3D 实体</button>
            <button type="button" class="button" id="occDirectClearBtn" style="padding:3px 8px;font-size:12px">取消选中</button>
          </div>
        `;
      }
      if (f.kind === 'cylinder' && f.is_hole) {
        const curD = Number(f.diameter_mm || 10);
        const sugD = Math.round((curD + 4) * 10) / 10;
        return `
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-bottom:6px">
            <strong style="font-size:12px;color:#0369a1">🎯 ${esc(describePickedFace(f))}</strong>
            <span class="note" style="font-size:11px">可直接扩大或缩小此圆柱孔径</span>
          </div>
          <div class="row" style="gap:6px;flex-wrap:wrap;align-items:center;font-size:12px">
            <input type="hidden" id="occDirectOpSelect" value="resize_cylindrical_hole">
            <label style="display:inline-flex;align-items:center;gap:4px">新孔径 Ø(mm)<input id="occDirectDimA" type="number" step="0.5" min="1" value="${esc(sugD)}" style="width:74px;font-size:12px;padding:2px 4px"></label>
            <button type="button" class="button primary" id="occDirectApplyBtn" style="padding:3px 10px;font-size:12px">⚡ 应用改孔径</button>
            <button type="button" class="button" id="occDirectClearBtn" style="padding:3px 8px;font-size:12px">取消选中</button>
          </div>
        `;
      }
      return `
        <div class="row" style="gap:8px;align-items:center;justify-content:space-between;font-size:12px">
          <strong style="color:#0369a1">🎯 ${esc(describePickedFace(f))}</strong>
          <span class="note">当前曲面类型仅支持查看属性，请点选平面打孔/拉伸或点选内孔圆柱面改孔径。</span>
          <button type="button" class="button" id="occDirectClearBtn" style="padding:3px 8px;font-size:12px">取消</button>
        </div>
      `;
    }

    return `
      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-bottom:6px">
        <strong style="font-size:12px;color:#c2410c">✏️ ${esc(describePickedEdges(edges))}</strong>
        <span class="note" style="font-size:11px">按住 Shift 可连续多选棱边</span>
      </div>
      <div class="row" style="gap:6px;flex-wrap:wrap;align-items:center;font-size:12px">
        <select id="occDirectOpSelect" style="font-size:12px;padding:3px 6px">
          <option value="fillet_edges">棱边圆角 (R)</option>
          <option value="chamfer_edges">棱边倒角 (C)</option>
        </select>
        <label style="display:inline-flex;align-items:center;gap:4px">半径/倒角距(mm)<input id="occDirectDimA" type="number" step="0.5" min="0.2" value="2" style="width:68px;font-size:12px;padding:2px 4px"></label>
        <button type="button" class="button primary" id="occDirectApplyBtn" style="padding:3px 10px;font-size:12px">⚡ 应用至 3D 实体</button>
        <button type="button" class="button" id="occDirectClearBtn" style="padding:3px 8px;font-size:12px">取消选中</button>
      </div>
    `;
  }

  function buildDirectEditPayload(selection, form) {
    const opSel = String(form?.op || '').trim();
    const dimA = Number(form?.dimA);
    const dimB = Number(form?.dimB);
    const depth = Number(form?.depth);
    const through = Boolean(form?.through);

    if (selection?.face?.face) {
      const f = selection.face.face;
      const pt = selection.face.point_mm;
      if (opSel === 'hole_on_face') {
        if (!Number.isFinite(dimA) || dimA < 0.4) throw new Error('孔径必须 ≥ 0.4 mm');
        if (!through && (!Number.isFinite(depth) || depth < 0.2)) throw new Error('盲孔深度必须 ≥ 0.2 mm');
        return {
          op: 'hole_on_face',
          face_id: f.face_id,
          point_mm: pt,
          diameter_mm: dimA,
          through,
          ...(through ? {} : { depth_mm: depth }),
        };
      }
      if (opSel === 'extrude_boss_circle') {
        if (!Number.isFinite(dimA) || dimA < 0.4) throw new Error('凸台直径必须 ≥ 0.4 mm');
        if (!Number.isFinite(depth) || depth < 0.2) throw new Error('拉伸高度必须 ≥ 0.2 mm');
        return {
          op: 'extrude_on_face',
          face_id: f.face_id,
          point_mm: pt,
          mode: 'add',
          shape: 'circle',
          diameter_mm: dimA,
          depth_mm: depth,
        };
      }
      if (opSel === 'extrude_boss_rect' || opSel === 'extrude_cut_rect') {
        if (!Number.isFinite(dimA) || dimA < 0.4 || !Number.isFinite(dimB) || dimB < 0.4) {
          throw new Error('矩形宽/高必须 ≥ 0.4 mm');
        }
        if (!Number.isFinite(depth) || depth < 0.2) throw new Error('拉伸/挖槽深度必须 ≥ 0.2 mm');
        return {
          op: 'extrude_on_face',
          face_id: f.face_id,
          point_mm: pt,
          mode: opSel === 'extrude_boss_rect' ? 'add' : 'cut',
          shape: 'rect',
          width_mm: dimA,
          height_mm: dimB,
          depth_mm: depth,
        };
      }
      if (opSel === 'resize_cylindrical_hole') {
        if (!Number.isFinite(dimA) || dimA < 0.4) throw new Error('新孔径必须 ≥ 0.4 mm');
        return {
          op: 'resize_cylindrical_hole',
          face_id: f.face_id,
          new_diameter_mm: dimA,
        };
      }
    }

    const edges = Array.isArray(selection?.edges) ? selection.edges : [];
    if (edges.length > 0) {
      const edgeIds = edges.map((e) => e.edge_id);
      if (opSel === 'fillet_edges') {
        if (!Number.isFinite(dimA) || dimA < 0.1) throw new Error('圆角半径必须 ≥ 0.1 mm');
        return { op: 'fillet_edges', edge_ids: edgeIds, radius_mm: dimA };
      }
      if (opSel === 'chamfer_edges') {
        if (!Number.isFinite(dimA) || dimA < 0.1) throw new Error('倒角距必须 ≥ 0.1 mm');
        return { op: 'chamfer_edges', edge_ids: edgeIds, distance_mm: dimA };
      }
    }
    throw new Error('请先在 3D 视窗中点选一个面或棱边。');
  }

  // ---- Global Parametric Equations Helpers ----
  const PARAMETRIC_FLANGE_PRESET = {
    version: '2.0',
    unit: 'mm',
    name: 'Parametric_Flange_Demo',
    manufacturing: { material: '6061-T6' },
    params: {
      D: { value: 120, min: 60, max: 300, unit: 'mm', description: '法兰外径' },
      T: { value: 16, min: 6, max: 60, unit: 'mm', description: '法兰厚度' },
      PCD: { value: 'D - 24', unit: 'mm', description: '螺栓分度圆直径' },
      R_OUT: { value: 'D / 2', unit: 'mm', description: '外轮廓半径' },
      BORE_D: { value: 'round(D * 0.3)', unit: 'mm', description: '中心通孔直径' },
      BOLT_D: { value: 10, min: 4, max: 24, unit: 'mm', description: '安装孔直径' },
    },
    features: [
      {
        id: 'FLANGE_BODY',
        op: 'extrude',
        plane: 'front',
        profile: { type: 'circle', cx: 0, cy: 0, r: 'R_OUT' },
        depth: 'T',
      },
      {
        id: 'CENTER_BORE',
        op: 'hole',
        plane: 'front',
        start_offset: 'T',
        diameter: 'BORE_D',
        through: true,
        positions: [[0, 0]],
      },
      {
        id: 'BOLT_RING',
        op: 'hole',
        plane: 'front',
        start_offset: 'T',
        diameter: 'BOLT_D',
        through: true,
        positions: [
          ['=PCD / 2', 0],
          ['=-PCD / 2', 0],
          [0, '=PCD / 2'],
          [0, '=-PCD / 2'],
        ],
      },
    ],
  };

  function extractParamEntries(instruction) {
    if (!instruction || typeof instruction !== 'object') return [];
    const raw = (instruction.params && typeof instruction.params === 'object')
      ? instruction.params
      : ((instruction.variables && typeof instruction.variables === 'object') ? instruction.variables : null);
    if (!raw) return [];
    return Object.entries(raw).map(([name, val]) => {
      if (val && typeof val === 'object') {
        const inner = val.value !== undefined ? val.value : (val.$expr ?? val.expr ?? '');
        const isFormula = typeof inner === 'string';
        return {
          name,
          rawValue: inner,
          isFormula,
          unit: val.unit || 'mm',
          description: val.description || '',
          min: val.min ?? null,
          max: val.max ?? null,
        };
      }
      return {
        name,
        rawValue: val,
        isFormula: typeof val === 'string',
        unit: 'mm',
        description: '',
        min: null,
        max: null,
      };
    });
  }

  function applyParamEditsToInstruction(instruction, edits) {
    if (!instruction || typeof instruction !== 'object') return null;
    const copy = JSON.parse(JSON.stringify(instruction));
    const target = (copy.params && typeof copy.params === 'object')
      ? copy.params
      : ((copy.variables && typeof copy.variables === 'object') ? copy.variables : {});
    for (const [k, raw] of Object.entries(edits || {})) {
      const s = String(raw ?? '').trim();
      const parsed = (s !== '' && Number.isFinite(Number(s))) ? Number(s) : s;
      if (target[k] && typeof target[k] === 'object') {
        target[k] = { ...target[k], value: parsed };
      } else {
        target[k] = parsed;
      }
    }
    copy.params = target;
    delete copy.variables;
    return copy;
  }

  function renderParamsTableHtml(entries, resolvedValues) {
    if (!Array.isArray(entries) || entries.length === 0) {
      return '<p class="note" style="margin:4px 0;font-size:12px">当前指令尚未定义全局参数方程（<code>params</code>）。可点击「＋ 载入参数法兰示例」立即体验改主尺寸全特征自动联动。</p>';
    }
    const resMap = resolvedValues && typeof resolvedValues === 'object' ? resolvedValues : {};
    const rows = entries.map((e) => {
      const resolved = resMap[e.name] !== undefined ? ` → <strong>${esc(resMap[e.name])}</strong> ${esc(e.unit)}` : '';
      const badge = e.isFormula
        ? `<span style="color:#0f766e;font-family:monospace;font-size:11px">公式${resolved}</span>`
        : `<span style="color:#475569;font-size:11px">${esc(e.unit)}</span>`;
      return `
        <div style="display:flex;align-items:center;gap:6px;margin-bottom:4px;flex-wrap:wrap;font-size:12px">
          <code style="min-width:70px;font-weight:700">${esc(e.name)}</code>
          <input type="text" data-param-name="${esc(e.name)}" value="${esc(e.rawValue)}" style="width:118px;font-size:12px;padding:2px 6px;font-family:monospace">
          ${badge}
          ${e.description ? `<span class="note" style="font-size:11px">${esc(e.description)}</span>` : ''}
        </div>
      `;
    }).join('');
    return rows;
  }

  return {
    mat4Invert,
    unprojectCanvasRay,
    rayIntersectTriangle,
    pickTopologyFace,
    pickTopologyEdge,
    describePickedFace,
    describePickedEdges,
    renderDirectEditBarHtml,
    buildDirectEditPayload,
    PARAMETRIC_FLANGE_PRESET,
    extractParamEntries,
    applyParamEditsToInstruction,
    renderParamsTableHtml,
  };
});
