(function () {
  'use strict';

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const SPEC_DIAMETERS = {
    M1: 1.2, 'M1.2': 1.4, 'M1.4': 1.6, 'M1.6': 1.8, 'M1.8': 2.1, M2: 2.4, 'M2.5': 2.9,
    M3: 3.4, 'M3.5': 3.9, M4: 4.5, 'M4.5': 5.0, M5: 5.5, M6: 6.6, M7: 7.6, M8: 9.0,
    M10: 11.0, M12: 13.5, M14: 15.5, M16: 17.5, M18: 20.0, M20: 22.0, M22: 24.0, M24: 26.0,
  };
  const isObj = v => Boolean(v && typeof v === 'object' && !Array.isArray(v));
  const num = (v, fallback = null) => (typeof v === 'number' && Number.isFinite(v) ? v : fallback);
  const fmt = v => String(Number(v.toFixed(2)));
  const faceRef = on => {
    if (typeof on === 'string' && on.includes('.')) {
      const idx = on.lastIndexOf('.');
      return {target: on.slice(0, idx).trim(), kind: on.slice(idx + 1).trim()};
    }
    if (isObj(on) && typeof on.target === 'string') return {target: on.target.trim(), kind: String(on.kind || 'top').trim()};
    return null;
  };
  const profileBounds = p => {
    if (!isObj(p)) return null;
    if (p.type === 'rect') {
      const x = num(p.x, 0), y = num(p.y, 0), w = num(p.w), h = num(p.h);
      if (w == null || h == null || w <= 0 || h <= 0) return null;
      return {x0: x, y0: y, x1: x + w, y1: y + h};
    }
    if (p.type === 'circle') {
      const cx = num(p.cx, 0), cy = num(p.cy, 0), r = num(p.r);
      if (r == null || r <= 0) return null;
      return {x0: cx - r, y0: cy - r, x1: cx + r, y1: cy + r};
    }
    if (p.type === 'polygon' && Array.isArray(p.points) && p.points.length >= 3) {
      const pts = p.points.filter(pt => Array.isArray(pt) && pt.length >= 2 && num(pt[0]) != null && num(pt[1]) != null);
      if (pts.length < 3) return null;
      const xs = pts.map(pt => pt[0]), ys = pts.map(pt => pt[1]);
      return {x0: Math.min(...xs), y0: Math.min(...ys), x1: Math.max(...xs), y1: Math.max(...ys)};
    }
    return null;
  };
  const holeDiameter = f => {
    const explicit = num(f.diameter) ?? num(f.tap_drill) ?? num(f.thread_diameter);
    if (explicit != null && explicit > 0) return explicit;
    if (typeof f.spec === 'string') {
      const key = f.spec.trim().toUpperCase();
      if (SPEC_DIAMETERS[key]) return SPEC_DIAMETERS[key];
    }
    return 6;
  };
  const translateShape = (shape, dx, dy) => {
    const copy = structuredClone(shape);
    copy.patterned = true;
    if (copy.kind === 'rect') { copy.x += dx; copy.y += dy; }
    else if (copy.kind === 'circle' || copy.kind === 'hole') { copy.cx += dx; copy.cy += dy; }
    else if (copy.kind === 'polygon') copy.points = copy.points.map(([x, y]) => [x + dx, y + dy]);
    copy.bounds = {x0: copy.bounds.x0 + dx, y0: copy.bounds.y0 + dy, x1: copy.bounds.x1 + dx, y1: copy.bounds.y1 + dy};
    return copy;
  };
  const rotatePoint = (x, y, cx, cy, rad) => {
    const c = Math.cos(rad), s = Math.sin(rad);
    const dx = x - cx, dy = y - cy;
    return [cx + dx * c - dy * s, cy + dx * s + dy * c];
  };
  const rotateShape = (shape, cx, cy, rad) => {
    const copy = structuredClone(shape);
    copy.patterned = true;
    if (copy.kind === 'circle' || copy.kind === 'hole') {
      const [nx, ny] = rotatePoint(copy.cx, copy.cy, cx, cy, rad);
      copy.cx = nx; copy.cy = ny;
      const r = copy.r;
      copy.bounds = {x0: nx - r, y0: ny - r, x1: nx + r, y1: ny + r};
      return copy;
    }
    const pts = copy.kind === 'rect'
      ? [[copy.x, copy.y], [copy.x + copy.w, copy.y], [copy.x + copy.w, copy.y + copy.h], [copy.x, copy.y + copy.h]]
      : copy.kind === 'polygon' ? copy.points : [];
    if (!pts.length) return copy;
    const rotated = pts.map(([x, y]) => rotatePoint(x, y, cx, cy, rad));
    copy.kind = 'polygon';
    copy.points = rotated;
    const xs = rotated.map(p => p[0]), ys = rotated.map(p => p[1]);
    copy.bounds = {x0: Math.min(...xs), y0: Math.min(...ys), x1: Math.max(...xs), y1: Math.max(...ys)};
    return copy;
  };

  function computePreview(instruction) {
    if (!isObj(instruction)) return {empty: true, hint: '暂无可预览的特征。'};
    let features;
    if (Array.isArray(instruction.features)) {
      features = instruction.features;
    } else if (isObj(instruction.base_feature)) {
      const bf = instruction.base_feature;
      features = [{id: 'BASE', op: 'extrude', plane: bf.plane || 'front', profile: bf.profile, depth: bf.depth}];
      if (Array.isArray(bf.holes) && bf.holes.length) {
        bf.holes.forEach((h, i) => features.push({
          id: `H${i + 1}`, op: 'hole', on: 'BASE.top', spec: h.spec, diameter: h.diameter,
          positions: Array.isArray(h.pos) ? [h.pos] : [], through: true,
        }));
      }
      if (Array.isArray(instruction.cuts)) {
        instruction.cuts.forEach((c, i) => features.push({
          id: `C${i + 1}`, op: 'cut', on: 'BASE.top', profile: c.profile, through: c.through_all, depth: c.depth,
        }));
      }
    } else {
      return {empty: true, hint: '暂无可预览的几何特征。'};
    }

    const shapes = [];
    const byId = new Map();
    const zSpans = new Map();
    let maxZ = 0, minZ = 0;
    const warnings = [];
    let skipped = 0;

    for (let idx = 0; idx < features.length; idx++) {
      const f = features[idx];
      if (!isObj(f)) continue;
      const id = String(f.id || `F${idx + 1}`);
      const ref = faceRef(f.on);
      const refSpan = ref ? zSpans.get(ref.target) : null;
      let zBase = num(f.start_offset, 0);
      if (refSpan) zBase = ref.kind === 'bottom' ? refSpan[0] : refSpan[1];

      if (f.op === 'extrude' || f.op === 'cut') {
        const b = profileBounds(f.profile);
        if (!b) { skipped++; continue; }
        const depth = f.op === 'cut' && (f.through || f.through_all)
          ? Math.max(maxZ - minZ, 10)
          : (num(f.depth) ?? 8);
        const z0 = f.op === 'cut'
          ? (f.through || f.through_all ? minZ : Math.max(minZ, zBase - depth))
          : zBase;
        const z1 = f.op === 'cut'
          ? (f.through || f.through_all ? Math.max(maxZ, zBase) : zBase)
          : zBase + depth;
        if (f.op === 'extrude') {
          zSpans.set(id, [Math.min(z0, z1), Math.max(z0, z1)]);
          minZ = Math.min(minZ, z0, z1);
          maxZ = Math.max(maxZ, z0, z1);
        }
        const entry = {
          id, role: f.op === 'cut' ? 'cut' : 'solid', kind: f.profile.type,
          bounds: b, z0: Math.min(z0, z1), z1: Math.max(z0, z1), patterned: false,
          ...(f.profile.type === 'rect' ? {x: num(f.profile.x, 0), y: num(f.profile.y, 0), w: num(f.profile.w), h: num(f.profile.h)} : {}),
          ...(f.profile.type === 'circle' ? {cx: num(f.profile.cx, 0), cy: num(f.profile.cy, 0), r: num(f.profile.r)} : {}),
          ...(f.profile.type === 'polygon' ? {points: f.profile.points.map(([x, y]) => [x, y])} : {}),
        };
        shapes.push(entry);
        byId.set(id, [entry]);
      } else if (f.op === 'revolve') {
        const b = profileBounds(f.profile);
        if (!b) { skipped++; continue; }
        const axis = typeof f.axis === 'string' ? f.axis : (f.axis?.kind || 'x');
        let rb, z0, z1;
        if (axis === 'y') {
          const rMax = Math.max(Math.abs(b.x0), Math.abs(b.x1));
          rb = {x0: -rMax, y0: b.y0, x1: rMax, y1: b.y1};
          z0 = -rMax; z1 = rMax;
        } else {
          const rMax = Math.max(Math.abs(b.y0), Math.abs(b.y1));
          rb = {x0: b.x0, y0: -rMax, x1: b.x1, y1: rMax};
          z0 = -rMax; z1 = rMax;
        }
        zSpans.set(id, [z0, z1]);
        minZ = Math.min(minZ, z0);
        maxZ = Math.max(maxZ, z1);
        const entry = {
          id, role: 'solid', kind: 'rect', x: rb.x0, y: rb.y0, w: rb.x1 - rb.x0, h: rb.y1 - rb.y0,
          bounds: rb, z0, z1, patterned: false,
        };
        shapes.push(entry);
        byId.set(id, [entry]);
      } else if (f.op === 'hole' && Array.isArray(f.positions)) {
        const d = holeDiameter(f);
        const r = d / 2;
        const outerD = num(f.cb_diameter) ?? num(f.cs_diameter);
        const through = Boolean(f.through ?? f.through_all);
        const depth = through ? Math.max(maxZ - minZ, 1) : (num(f.depth) ?? Math.max(maxZ - minZ, 4));
        const zTop = refSpan ? refSpan[1] : (maxZ || depth);
        const z0 = through ? minZ : Math.max(minZ, zTop - depth);
        const z1 = through ? Math.max(maxZ, zTop) : zTop;
        const list = [];
        for (const pos of f.positions) {
          if (!Array.isArray(pos) || pos.length < 2 || num(pos[0]) == null || num(pos[1]) == null) continue;
          const [cx, cy] = [pos[0], pos[1]];
          const outerR = outerD && outerD > d ? outerD / 2 : null;
          const rr = outerR || r;
          const entry = {
            id, role: 'hole', kind: 'hole', cx, cy, r, outerR,
            bounds: {x0: cx - rr, y0: cy - rr, x1: cx + rr, y1: cy + rr},
            z0, z1, patterned: false,
          };
          shapes.push(entry);
          list.push(entry);
        }
        byId.set(id, list);
      } else if (f.op === 'pattern') {
        const count = num(f.count);
        const srcs = Array.isArray(f.source) ? f.source : f.source ? [f.source] : [];
        if (count == null || count < 2 || !srcs.length) continue;
        const seeds = srcs.flatMap(sid => byId.get(String(sid)) || []);
        const copies = [];
        if (f.type === 'circular') {
          const [cx, cy] = Array.isArray(f.center) && f.center.length >= 2
            ? [num(f.center[0], 0), num(f.center[1], 0)] : [0, 0];
          const totalAngle = num(f.angle, 360);
          const stepDeg = totalAngle === 360 ? 360 / count : totalAngle / Math.max(1, count - 1);
          for (let i = 1; i < count; i++) {
            const rad = (stepDeg * i) * Math.PI / 180;
            for (const seed of seeds) copies.push(rotateShape(seed, cx, cy, rad));
          }
        } else {
          const spacing = num(f.spacing, 0);
          let dir = [1, 0];
          if (f.direction === 'y') dir = [0, 1];
          else if (f.direction === 'z') dir = [0, 0];
          else if (Array.isArray(f.direction) && f.direction.length >= 2) {
            const len = Math.hypot(num(f.direction[0], 0), num(f.direction[1], 0)) || 1;
            dir = [num(f.direction[0], 0) / len, num(f.direction[1], 0) / len];
          }
          for (let i = 1; i < count; i++) {
            for (const seed of seeds) copies.push(translateShape(seed, dir[0] * spacing * i, dir[1] * spacing * i));
          }
        }
        shapes.push(...copies);
        byId.set(id, copies);
      } else if (f.op === 'loft' && Array.isArray(f.sections) && f.sections.length >= 2) {
        const offs = f.sections.map(s => num(s?.offset, 0));
        const z0 = Math.min(...offs), z1 = Math.max(...offs);
        zSpans.set(id, [z0, z1]);
        minZ = Math.min(minZ, z0);
        maxZ = Math.max(maxZ, z1);
        const list = [];
        for (const sec of f.sections) {
          const b = profileBounds(sec?.profile);
          if (!b) continue;
          const p = sec.profile;
          const entry = {
            id, role: 'solid', kind: p.type, bounds: b, z0, z1, patterned: false,
            ...(p.type === 'rect' ? {x: num(p.x, 0), y: num(p.y, 0), w: num(p.w), h: num(p.h)} : {}),
            ...(p.type === 'circle' ? {cx: num(p.cx, 0), cy: num(p.cy, 0), r: num(p.r)} : {}),
            ...(p.type === 'polygon' ? {points: p.points.map(([x, y]) => [x, y])} : {}),
          };
          shapes.push(entry);
          list.push(entry);
        }
        byId.set(id, list);
      } else if (f.op === 'sweep' && isObj(f.path) && Array.isArray(f.path.segments)) {
        const b = profileBounds(f.profile);
        const pts = [f.path.start, ...f.path.segments.flatMap(s => s?.type === 'arc' ? [s.mid, s.to] : [s?.to])]
          .filter(p => Array.isArray(p) && p.length === 3 && p.every(v => num(v) != null));
        if (b && pts.length) {
          const r = Math.max((b.x1 - b.x0) / 2, (b.y1 - b.y0) / 2);
          const xs = pts.map(p => p[0]), ys = pts.map(p => p[1]), zs = pts.map(p => p[2]);
          const sb = {x0: Math.min(...xs) - r, y0: Math.min(...ys) - r, x1: Math.max(...xs) + r, y1: Math.max(...ys) + r};
          const z0 = Math.min(...zs), z1 = Math.max(...zs);
          zSpans.set(id, [z0, z1]);
          minZ = Math.min(minZ, z0);
          maxZ = Math.max(maxZ, z1);
          const entry = {
            id, role: 'solid', kind: 'rect', x: sb.x0, y: sb.y0, w: sb.x1 - sb.x0, h: sb.y1 - sb.y0,
            bounds: sb, z0, z1, patterned: false,
          };
          shapes.push(entry);
          byId.set(id, [entry]);
        } else {
          skipped++;
        }
      } else if (f.op === 'mirror') {
        const off = num(f.plane_offset, 0);
        const mp = typeof f.mirror_plane === 'string' ? f.mirror_plane.toLowerCase() : 'right';
        const seeds = f.mirror_body
          ? shapes.slice()
          : (Array.isArray(f.source) ? f.source : f.source ? [f.source] : []).flatMap(sid => byId.get(String(sid)) || []);
        const copies = [];
        for (const seed of seeds) {
          const copy = structuredClone(seed);
          copy.patterned = true;
          if (mp === 'right') {
            const nx0 = 2 * off - copy.bounds.x1, nx1 = 2 * off - copy.bounds.x0;
            copy.bounds = {x0: Math.min(nx0, nx1), y0: copy.bounds.y0, x1: Math.max(nx0, nx1), y1: copy.bounds.y1};
            if (copy.kind === 'rect') copy.x = copy.bounds.x0;
            else if (copy.kind === 'circle' || copy.kind === 'hole') copy.cx = 2 * off - copy.cx;
            else if (copy.kind === 'polygon') copy.points = copy.points.map(([x, y]) => [2 * off - x, y]);
          } else if (mp === 'top') {
            const ny0 = 2 * off - copy.bounds.y1, ny1 = 2 * off - copy.bounds.y0;
            copy.bounds = {x0: copy.bounds.x0, y0: Math.min(ny0, ny1), x1: copy.bounds.x1, y1: Math.max(ny0, ny1)};
            if (copy.kind === 'rect') copy.y = copy.bounds.y0;
            else if (copy.kind === 'circle' || copy.kind === 'hole') copy.cy = 2 * off - copy.cy;
            else if (copy.kind === 'polygon') copy.points = copy.points.map(([x, y]) => [x, 2 * off - y]);
          } else if (mp === 'front') {
            const nz0 = 2 * off - copy.z1, nz1 = 2 * off - copy.z0;
            copy.z0 = Math.min(nz0, nz1); copy.z1 = Math.max(nz0, nz1);
            minZ = Math.min(minZ, copy.z0); maxZ = Math.max(maxZ, copy.z1);
          }
          copies.push(copy);
        }
        shapes.push(...copies);
        byId.set(id, copies);
      } else if (f.op === 'shell') {
        const t = num(f.thickness);
        const firstSolid = shapes.find(s => s.role === 'solid');
        if (t != null && t > 0 && firstSolid && !f.outward) {
          const b = firstSolid.bounds;
          if (b.x1 - b.x0 > 2 * t && b.y1 - b.y0 > 2 * t) {
            shapes.push({
              id, role: 'cut', kind: 'rect',
              x: b.x0 + t, y: b.y0 + t, w: (b.x1 - b.x0) - 2 * t, h: (b.y1 - b.y0) - 2 * t,
              bounds: {x0: b.x0 + t, y0: b.y0 + t, x1: b.x1 - t, y1: b.y1 - t},
              z0: firstSolid.z0 + t, z1: firstSolid.z1, patterned: false,
            });
          }
        }
      } else if (f.op === 'rib' && Array.isArray(f.points) && f.points.length >= 2) {
        const pts = f.points.filter(p => Array.isArray(p) && p.length >= 2 && num(p[0]) != null && num(p[1]) != null);
        const t = num(f.thickness, 4);
        const off = num(f.start_offset, 0);
        if (pts.length >= 2) {
          const xs = pts.map(p => p[0]), ys = pts.map(p => p[1]);
          const rb = {x0: Math.min(...xs), y0: Math.min(...ys), x1: Math.max(...xs), y1: Math.max(...ys)};
          const z0 = off - t / 2, z1 = off + t / 2;
          const entry = {
            id, role: 'solid', kind: 'polygon', points: pts.map(([x, y]) => [x, y]),
            bounds: rb, z0, z1, patterned: true,
          };
          shapes.push(entry);
          byId.set(id, [entry]);
        }
      } else if (f.op === 'helix' && num(f.diameter) != null && num(f.pitch) != null && num(f.revolutions) != null) {
        const cx = num(f.cx, 0), cy = num(f.cy, 0);
        const rCoil = num(f.diameter) / 2;
        const wireR = f.section?.type === 'circle' ? num(f.section.diameter, 2) / 2 : 1;
        const rOut = rCoil + wireR;
        const off = num(f.start_offset, 0);
        const h = num(f.pitch) * num(f.revolutions);
        const z0 = f.reverse ? off - h - wireR : off - wireR;
        const z1 = f.reverse ? off + wireR : off + h + wireR;
        const isCut = f.mode === 'cut';
        if (!isCut) {
          zSpans.set(id, [z0, z1]);
          minZ = Math.min(minZ, z0);
          maxZ = Math.max(maxZ, z1);
        }
        const entry = {
          id, role: isCut ? 'cut' : 'solid', kind: 'circle', cx, cy, r: rOut,
          bounds: {x0: cx - rOut, y0: cy - rOut, x1: cx + rOut, y1: cy + rOut},
          z0, z1, patterned: false,
        };
        shapes.push(entry);
        byId.set(id, [entry]);
      } else if (f.op === 'angled' && f.profile) {
        const b = profileBounds(f.profile);
        if (!b) { skipped++; continue; }
        const isCut = f.mode === 'cut';
        const d = num(f.depth, 10);
        const off = num(f.plane_offset, 0);
        const z0 = off, z1 = off + d;
        if (!isCut) {
          zSpans.set(id, [z0, z1]);
          minZ = Math.min(minZ, z0);
          maxZ = Math.max(maxZ, z1);
        }
        const entry = {
          id, role: isCut ? 'cut' : 'solid', kind: f.profile.type, bounds: b, z0, z1, patterned: true,
          ...(f.profile.type === 'rect' ? {x: num(f.profile.x, 0), y: num(f.profile.y, 0), w: num(f.profile.w), h: num(f.profile.h)} : {}),
          ...(f.profile.type === 'circle' ? {cx: num(f.profile.cx, 0), cy: num(f.profile.cy, 0), r: num(f.profile.r)} : {}),
          ...(f.profile.type === 'polygon' ? {points: f.profile.points.map(([x, y]) => [x, y])} : {}),
        };
        shapes.push(entry);
        byId.set(id, [entry]);
      } else if (!['fillet', 'chamfer', 'cosmetic_thread'].includes(f.op)) {
        skipped++;
      }
    }

    if (!shapes.length) {
      return {empty: true, hint: skipped ? '当前特征暂不支持 2D 草图预览，请以国标校验与 SolidWorks 建模为准。' : '添加拉伸、旋转体或选用模板后，这里实时显示轮廓与孔位。'};
    }

    const solids = shapes.filter(s => s.role === 'solid');
    const allX0 = Math.min(...shapes.map(s => s.bounds.x0));
    const allX1 = Math.max(...shapes.map(s => s.bounds.x1));
    const allY0 = Math.min(...shapes.map(s => s.bounds.y0));
    const allY1 = Math.max(...shapes.map(s => s.bounds.y1));

    if (solids.length) {
      const sx0 = Math.min(...solids.map(s => s.bounds.x0));
      const sx1 = Math.max(...solids.map(s => s.bounds.x1));
      const sy0 = Math.min(...solids.map(s => s.bounds.y0));
      const sy1 = Math.max(...solids.map(s => s.bounds.y1));
      const outHoles = shapes.filter(s => s.role === 'hole' && (
        s.cx - s.r < sx0 - 1e-6 || s.cx + s.r > sx1 + 1e-6 || s.cy - s.r < sy0 - 1e-6 || s.cy + s.r > sy1 + 1e-6
      ));
      if (outHoles.length) {
        const ids = [...new Set(outHoles.map(h => h.id))].join('、');
        warnings.push(`注意：${ids} 有孔位超出实心外形包围盒，请核对坐标或孔径。`);
      }
    }

    const solidW = solids.length ? Math.max(...solids.map(s => s.bounds.x1)) - Math.min(...solids.map(s => s.bounds.x0)) : allX1 - allX0;
    const solidH = solids.length ? Math.max(...solids.map(s => s.bounds.y1)) - Math.min(...solids.map(s => s.bounds.y0)) : allY1 - allY0;
    const solidZ = Math.max(0, maxZ - minZ);
    const holeCount = shapes.filter(s => s.role === 'hole').length;

    return {
      empty: false,
      shapes,
      bounds: {x0: allX0, x1: allX1, y0: allY0, y1: allY1, z0: minZ, z1: maxZ},
      dims: {w: solidW, h: solidH, z: solidZ},
      holeCount,
      warnings,
      skipped,
    };
  }

  function svgEl(doc, tag, attrs = {}, text) {
    const el = doc.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
    if (text != null) el.textContent = text;
    return el;
  }

  function renderPlanSvg(doc, data) {
    const W = 280, H = 200, PAD = 24;
    const {x0, x1, y0, y1} = data.bounds;
    const spanX = Math.max(x1 - x0, 1);
    const spanY = Math.max(y1 - y0, 1);
    const scale = Math.min((W - PAD * 2) / spanX, (H - PAD * 2) / spanY);
    const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
    const sx = x => W / 2 + (x - cx) * scale;
    const sy = y => H / 2 - (y - cy) * scale;

    const svg = svgEl(doc, 'svg', {viewBox: `0 0 ${W} ${H}`, class: 'preview-svg', role: 'img', 'aria-label': '俯视 X-Y 实时轮廓草图'});
    svg.append(svgEl(doc, 'rect', {x: 0, y: 0, width: W, height: H, fill: '#f7f8f3', rx: 6}));
    // Subtle origin crosshair
    svg.append(svgEl(doc, 'line', {x1: 0, y1: sy(0), x2: W, y2: sy(0), stroke: '#d8dfd1', 'stroke-width': 1, 'stroke-dasharray': '3 3'}));
    svg.append(svgEl(doc, 'line', {x1: sx(0), y1: 0, x2: sx(0), y2: H, stroke: '#d8dfd1', 'stroke-width': 1, 'stroke-dasharray': '3 3'}));

    const ordered = [
      ...data.shapes.filter(s => s.role === 'solid'),
      ...data.shapes.filter(s => s.role === 'cut'),
      ...data.shapes.filter(s => s.role === 'hole'),
    ];
    for (const s of ordered) {
      if (s.kind === 'rect') {
        svg.append(svgEl(doc, 'rect', {
          x: sx(s.x), y: sy(s.y + s.h), width: s.w * scale, height: s.h * scale,
          fill: s.role === 'cut' ? '#ffffff' : 'rgba(43, 108, 86, 0.14)',
          stroke: s.role === 'cut' ? '#a24a38' : '#255a47',
          'stroke-width': s.patterned ? 1.2 : 1.6,
          'stroke-dasharray': s.role === 'cut' ? '4 2' : (s.patterned ? '2 2' : ''),
        }));
      } else if (s.kind === 'circle') {
        svg.append(svgEl(doc, 'circle', {
          cx: sx(s.cx), cy: sy(s.cy), r: Math.max(1.5, s.r * scale),
          fill: s.role === 'cut' ? '#ffffff' : 'rgba(43, 108, 86, 0.14)',
          stroke: s.role === 'cut' ? '#a24a38' : '#255a47',
          'stroke-width': s.patterned ? 1.2 : 1.6,
          'stroke-dasharray': s.role === 'cut' ? '4 2' : '',
        }));
      } else if (s.kind === 'polygon') {
        const pts = s.points.map(([x, y]) => `${sx(x).toFixed(1)},${sy(y).toFixed(1)}`).join(' ');
        svg.append(svgEl(doc, 'polygon', {
          points: pts,
          fill: s.role === 'cut' ? '#ffffff' : 'rgba(43, 108, 86, 0.14)',
          stroke: s.role === 'cut' ? '#a24a38' : '#255a47',
          'stroke-width': 1.5,
          'stroke-dasharray': s.role === 'cut' ? '4 2' : '',
        }));
      } else if (s.kind === 'hole') {
        const px = sx(s.cx), py = sy(s.cy);
        const rr = Math.max(2, s.r * scale);
        if (s.outerR) {
          svg.append(svgEl(doc, 'circle', {
            cx: px, cy: py, r: Math.max(rr + 1.5, s.outerR * scale),
            fill: 'none', stroke: '#8c5630', 'stroke-width': 1, 'stroke-dasharray': '2 2',
          }));
        }
        svg.append(svgEl(doc, 'circle', {
          cx: px, cy: py, r: rr,
          fill: '#ffffff', stroke: s.patterned ? '#2c6882' : '#a24a38', 'stroke-width': 1.4,
        }));
        svg.append(svgEl(doc, 'line', {x1: px - rr - 2, y1: py, x2: px + rr + 2, y2: py, stroke: '#9aa59b', 'stroke-width': 0.8}));
        svg.append(svgEl(doc, 'line', {x1: px, y1: py - rr - 2, x2: px, y2: py + rr + 2, stroke: '#9aa59b', 'stroke-width': 0.8}));
      }
    }
    svg.append(svgEl(doc, 'text', {x: 8, y: 14, fill: '#4f5d52', 'font-size': 10}, `X–Y 俯视 · ${fmt(x1 - x0)} × ${fmt(y1 - y0)} mm`));
    return svg;
  }

  function renderSideSvg(doc, data) {
    const W = 280, H = 120, PAD = 22;
    const {x0, x1, z0, z1} = data.bounds;
    const spanX = Math.max(x1 - x0, 1);
    const spanZ = Math.max(z1 - z0, 1);
    const scale = Math.min((W - PAD * 2) / spanX, (H - PAD * 2) / spanZ);
    const cx = (x0 + x1) / 2, cz = (z0 + z1) / 2;
    const sx = x => W / 2 + (x - cx) * scale;
    const sz = z => H / 2 - (z - cz) * scale;

    const svg = svgEl(doc, 'svg', {viewBox: `0 0 ${W} ${H}`, class: 'preview-svg', role: 'img', 'aria-label': '侧视 X-Z 高度剖面草图'});
    svg.append(svgEl(doc, 'rect', {x: 0, y: 0, width: W, height: H, fill: '#f7f8f3', rx: 6}));
    svg.append(svgEl(doc, 'line', {x1: 0, y1: sz(0), x2: W, y2: sz(0), stroke: '#d8dfd1', 'stroke-width': 1, 'stroke-dasharray': '3 3'}));

    for (const s of data.shapes.filter(item => item.role === 'solid')) {
      const h = Math.max(2, (s.z1 - s.z0) * scale);
      svg.append(svgEl(doc, 'rect', {
        x: sx(s.bounds.x0), y: sz(s.z1), width: Math.max(2, (s.bounds.x1 - s.bounds.x0) * scale), height: h,
        fill: 'rgba(43, 108, 86, 0.14)', stroke: '#255a47', 'stroke-width': 1.5,
      }));
    }
    for (const s of data.shapes.filter(item => item.role !== 'solid')) {
      const h = Math.max(2, (s.z1 - s.z0) * scale);
      svg.append(svgEl(doc, 'rect', {
        x: sx(s.bounds.x0), y: sz(s.z1), width: Math.max(2, (s.bounds.x1 - s.bounds.x0) * scale), height: h,
        fill: 'rgba(255, 255, 255, 0.72)', stroke: '#a24a38', 'stroke-width': 1.1, 'stroke-dasharray': '3 2',
      }));
    }
    svg.append(svgEl(doc, 'text', {x: 8, y: 14, fill: '#4f5d52', 'font-size': 10}, `X–Z 侧视高度 · 高 ${fmt(z1 - z0)} mm`));
    return svg;
  }

  function init(doc) {
    const input = doc.getElementById('instr');
    const stage = doc.getElementById('featurePreviewStage');
    const meta = doc.getElementById('featurePreviewMeta');
    const warn = doc.getElementById('featurePreviewWarn');
    if (!input || !stage) return null;

    function update() {
      const raw = input.value.trim();
      if (!raw) {
        stage.replaceChildren();
        if (meta) meta.textContent = '选用模板、添加积木或用 AI 生成后，这里会实时画出轮廓与孔位。';
        if (warn) { warn.hidden = true; warn.textContent = ''; }
        return;
      }
      let parsed;
      try { parsed = JSON.parse(raw); }
      catch {
        if (meta) meta.textContent = '等待合法 JSON 以刷新 2D 实时预览。';
        return;
      }
      const data = computePreview(parsed);
      if (data.empty) {
        stage.replaceChildren();
        if (meta) meta.textContent = data.hint;
        if (warn) { warn.hidden = true; warn.textContent = ''; }
        return;
      }
      stage.replaceChildren(renderPlanSvg(doc, data), renderSideSvg(doc, data));
      if (meta) {
        const parts = [`外形约 ${fmt(data.dims.w)} × ${fmt(data.dims.h)} × ${fmt(data.dims.z)} mm`];
        if (data.holeCount) parts.push(`共 ${data.holeCount} 个孔`);
        if (data.skipped) parts.push(`${data.skipped} 项高级特征未在 2D 展开`);
        meta.textContent = parts.join(' · ');
      }
      if (warn) {
        warn.hidden = !data.warnings.length;
        warn.textContent = data.warnings.join(' ');
      }
    }

    input.addEventListener('input', update);
    update();
    return {update};
  }

  const api = {computePreview};
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (typeof document !== 'undefined') window.featurePreview = {...api, ...init(document)};
})();
