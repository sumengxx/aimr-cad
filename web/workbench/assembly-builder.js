(function () {
  'use strict';
  const MATES = {coincident: '重合 / 面贴合', concentric: '同轴心', parallel: '平行', distance: '距离', angle: '角度'};
  const FACES = {plane: '平面', cylinder: '圆柱面', sphere: '球面'};
  const AXES = { '+X': [1, 0, 0], '−X': [-1, 0, 0], '+Y': [0, 1, 0], '−Y': [0, -1, 0], '+Z': [0, 0, 1], '−Z': [0, 0, -1] };
  const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
  const list = value => Array.isArray(value) ? value.filter(object) : [];
  const fileName = /^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}\.sldprt$/i;
  const reserved = /^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)/i;
  const measure = value => String(Number(value.toFixed(9)));
  const finite = values => values.every(Number.isFinite);

  function eulerToPose(position, angles) {
    if (!Array.isArray(position) || position.length !== 3 || !Array.isArray(angles) || angles.length !== 3 ||
        !finite([...position, ...angles]) || position.some(value => Math.abs(value) > 100000)) {
      throw new Error('位姿需填写有限数值，单轴平移绝对值最大 100000 mm。');
    }
    // Active right-handed rotations around fixed X, then Y, then Z.
    // SolidWorks applies p * R + t, so store the transpose of Rz * Ry * Rx.
    const radians = angles.map(angle => (angle % 360) * Math.PI / 180);
    const [x, y, z] = radians.map(Math.cos);
    const [a, b, c] = radians.map(Math.sin);
    return [
      y*z, y*c, -b,
      a*b*z - x*c, a*b*c + x*z, a*y,
      x*b*z + a*c, x*b*c - a*z, x*y,
      ...position.map(value => value / 1000), 1, 0, 0, 0,
    ].map(value => value === 0 ? 0 : value);
  }

  function poseToEuler(pose) {
    if (!Array.isArray(pose) || pose.length !== 16 || !finite(pose) ||
        pose.slice(12).some((value, i) => value !== (i === 0 ? 1 : 0)) ||
        pose.slice(9, 12).some(value => Math.abs(value) > 100)) {
      throw new Error('位姿需为规范的 16 项矩阵。');
    }
    const r = pose.slice(0, 9);
    const det = r[0]*(r[4]*r[8]-r[5]*r[7]) - r[1]*(r[3]*r[8]-r[5]*r[6]) + r[2]*(r[3]*r[7]-r[4]*r[6]);
    const axes = [0, 1, 2];
    if (Math.abs(det - 1) > 1e-6 || axes.some(i => axes.some(j =>
      Math.abs(axes.reduce((sum, k) => sum + r[i*3+k]*r[j*3+k], 0) - Number(i === j)) > 1e-6))) {
      throw new Error('位姿旋转矩阵必须右手正交。');
    }
    const cosine = Math.hypot(pose[0], pose[1]);
    const y = Math.atan2(-pose[2], cosine);
    // At gimbal lock use Rx=0 and encode the remaining rotation in Rz.
    const [x, z] = cosine > 1e-12
      ? [Math.atan2(pose[5], pose[8]), Math.atan2(pose[1], pose[0])]
      : [0, Math.atan2(-pose[3], pose[4])];
    return {position: pose.slice(9, 12).map(value => value * 1000),
      angles: [x, y, z].map(value => value * 180 / Math.PI)};
  }
  const identity = () => eulerToPose([0, 0, 0], [0, 0, 0]);
  const modeOf = row => Object.hasOwn(row, 'path') || Object.hasOwn(row, 'sha256') ? 'native' : 'task';
  const cleanNum = value => {
    const n = Number(Number(value).toFixed(6));
    return n === 0 ? 0 : n;
  };
  const FALLBACK_FACES = [
    {label: '原点 XY 平面 (+Z)', kind: 'plane', origin_mm: [0, 0, 0], axis: [0, 0, 1]},
    {label: '原点 XY 平面 (−Z)', kind: 'plane', origin_mm: [0, 0, 0], axis: [0, 0, -1]},
    {label: '原点 XZ 平面 (+Y)', kind: 'plane', origin_mm: [0, 0, 0], axis: [0, 1, 0]},
    {label: '原点 YZ 平面 (+X)', kind: 'plane', origin_mm: [0, 0, 0], axis: [1, 0, 0]},
  ];

  function filterSources(items, mode, query) {
    const tokens = String(query || '').trim().toLowerCase().split(/\s+/).filter(Boolean);
    const rows = Array.isArray(items) ? items : [];
    if (!tokens.length) return rows;
    return rows.filter(source => {
      const hay = (mode === 'native'
        ? `${source.file || ''} ${source.path || ''}`
        : `${source.label || ''} ${source.task_id || ''} v${source.version || ''} ${source.status || ''}`).toLowerCase();
      return tokens.every(token => hay.includes(token));
    });
  }

  function composePose(parentPose, childPose) {
    const a = Array.isArray(childPose) && childPose.length === 16 ? childPose : identity();
    const b = Array.isArray(parentPose) && parentPose.length === 16 ? parentPose : identity();
    // Row-vector convention: p_world = (p * Ra + ta) * Rb + tb = p * (Ra * Rb) + (ta * Rb + tb)
    const r = [];
    for (let i = 0; i < 3; i++) {
      for (let j = 0; j < 3; j++) {
        r.push(a[i * 3] * b[j] + a[i * 3 + 1] * b[3 + j] + a[i * 3 + 2] * b[6 + j]);
      }
    }
    const tx = a[9] * b[0] + a[10] * b[3] + a[11] * b[6] + b[9];
    const ty = a[9] * b[1] + a[10] * b[4] + a[11] * b[7] + b[10];
    const tz = a[9] * b[2] + a[10] * b[5] + a[11] * b[8] + b[11];
    return [...r, tx, ty, tz, 1, 0, 0, 0].map(v => v === 0 ? 0 : v);
  }

  function unit3(v) {
    if (!Array.isArray(v) || v.length !== 3 || !finite(v)) throw new Error('方向向量须为 3 个有限数。');
    const len = Math.hypot(v[0], v[1], v[2]);
    if (len < 1e-12) throw new Error('方向向量不能为零向量。');
    return [v[0] / len, v[1] / len, v[2] / len];
  }

  function rodriguesPose(originMm, axis, angleDeg) {
    if (!Array.isArray(originMm) || originMm.length !== 3 || !finite(originMm) || !Number.isFinite(angleDeg)) {
      throw new Error('旋转采样需要有限的轴心坐标和角度。');
    }
    const u = unit3(axis);
    const o = originMm.map(v => v / 1000);
    const rad = angleDeg * Math.PI / 180;
    const c = Math.cos(rad);
    const s = Math.sin(rad);
    const rotV = v => {
      const uv = u[0] * v[0] + u[1] * v[1] + u[2] * v[2];
      const cx = u[1] * v[2] - u[2] * v[1];
      const cy = u[2] * v[0] - u[0] * v[2];
      const cz = u[0] * v[1] - u[1] * v[0];
      return [
        v[0] * c + cx * s + u[0] * uv * (1 - c),
        v[1] * c + cy * s + u[1] * uv * (1 - c),
        v[2] * c + cz * s + u[2] * uv * (1 - c),
      ];
    };
    const r0 = rotV([1, 0, 0]);
    const r1 = rotV([0, 1, 0]);
    const r2 = rotV([0, 0, 1]);
    const ro = rotV(o);
    const t = [o[0] - ro[0], o[1] - ro[1], o[2] - ro[2]];
    return [...r0, ...r1, ...r2, ...t, 1, 0, 0, 0].map(v => Math.abs(v) < 1e-15 ? 0 : v);
  }

  function translatePose(axis, offsetMm) {
    if (!Number.isFinite(offsetMm) || Math.abs(offsetMm) > 100000) {
      throw new Error('平移采样距离须为有限数值且绝对值不超过 100000 mm。');
    }
    const u = unit3(axis);
    const d = offsetMm / 1000;
    return [1, 0, 0, 0, 1, 0, 0, 0, 1, u[0] * d, u[1] * d, u[2] * d, 1, 0, 0, 0]
      .map(v => Math.abs(v) < 1e-15 ? 0 : v);
  }

  function transformReferenceFace(localFace, pose) {
    const m = Array.isArray(pose) && pose.length === 16 && finite(pose) ? pose : identity();
    const o = Array.isArray(localFace?.origin_mm) && localFace.origin_mm.length === 3 ? localFace.origin_mm : [0, 0, 0];
    const worldOrigin = [
      cleanNum(o[0] * m[0] + o[1] * m[3] + o[2] * m[6] + m[9] * 1000),
      cleanNum(o[0] * m[1] + o[1] * m[4] + o[2] * m[7] + m[10] * 1000),
      cleanNum(o[0] * m[2] + o[1] * m[5] + o[2] * m[8] + m[11] * 1000),
    ];
    const result = {label: localFace?.label || '参考面', kind: localFace?.kind || 'plane', origin_mm: worldOrigin};
    if (result.kind !== 'sphere') {
      const d = Array.isArray(localFace?.axis) && localFace.axis.length === 3 ? localFace.axis : [0, 0, 1];
      const wx = d[0] * m[0] + d[1] * m[3] + d[2] * m[6];
      const wy = d[0] * m[1] + d[1] * m[4] + d[2] * m[7];
      const wz = d[0] * m[2] + d[1] * m[5] + d[2] * m[8];
      const len = Math.hypot(wx, wy, wz) || 1;
      result.axis = [cleanNum(wx / len), cleanNum(wy / len), cleanNum(wz / len)];
    }
    if (Number.isFinite(localFace?.radius_mm) && localFace.radius_mm > 0) {
      result.radius_mm = cleanNum(localFace.radius_mm);
    }
    return result;
  }

  function sourceRecordForFile(plan, file, sources) {
    if (!file || !sources) return null;
    const bom = list(plan?.parts).find(row => row.file === file);
    if (!bom) return null;
    const mode = modeOf(bom);
    return mode === 'native'
      ? (sources.native_parts || []).find(s => s.path === bom.path && (!bom.sha256 || s.sha256 === bom.sha256)) || null
      : (sources.tasks || []).find(s => s.task_id === bom.task_id && s.version === bom.version) || null;
  }

  function localBoundsForFile(plan, file, sources) {
    const matched = sourceRecordForFile(plan, file, sources);
    if (matched && Array.isArray(matched.bounds_mm) && matched.bounds_mm.length === 6 && finite(matched.bounds_mm)) {
      return matched.bounds_mm.map(cleanNum);
    }
    if (matched && Array.isArray(matched.dims_mm) && matched.dims_mm.length === 3 && finite(matched.dims_mm) &&
        matched.dims_mm.every(v => v > 0)) {
      return [0, 0, 0, ...matched.dims_mm.map(cleanNum)];
    }
    return null;
  }

  function transformBounds(bounds, pose) {
    const m = Array.isArray(pose) && pose.length === 16 && finite(pose) ? pose : identity();
    const [x0, y0, z0, x1, y1, z1] = bounds;
    let wx0 = Infinity, wy0 = Infinity, wz0 = Infinity;
    let wx1 = -Infinity, wy1 = -Infinity, wz1 = -Infinity;
    for (const x of [x0, x1]) {
      for (const y of [y0, y1]) {
        for (const z of [z0, z1]) {
          const px = x * m[0] + y * m[3] + z * m[6] + m[9] * 1000;
          const py = x * m[1] + y * m[4] + z * m[7] + m[10] * 1000;
          const pz = x * m[2] + y * m[5] + z * m[8] + m[11] * 1000;
          if (px < wx0) wx0 = px;
          if (py < wy0) wy0 = py;
          if (pz < wz0) wz0 = pz;
          if (px > wx1) wx1 = px;
          if (py > wy1) wy1 = py;
          if (pz > wz1) wz1 = pz;
        }
      }
    }
    return [cleanNum(wx0), cleanNum(wy0), cleanNum(wz0), cleanNum(wx1), cleanNum(wy1), cleanNum(wz1)];
  }

  function boundsForComponent(plan, componentId, sources) {
    if (!componentId || !plan?.assembly) return null;
    let file = '';
    let worldPose = identity();
    const top = list(plan.assembly.top_parts).find(row => row.alias === componentId);
    if (top) {
      file = top.file || '';
      worldPose = top.pose;
    } else if (componentId.includes('/')) {
      const [subAlias, childAlias] = componentId.split('/', 2);
      const sub = list(plan.assembly.subassemblies).find(row => row.alias === subAlias);
      const child = sub && list(sub.parts).find(row => row.alias === childAlias);
      if (child) {
        file = child.file || '';
        worldPose = composePose(sub.pose, child.pose);
      }
    }
    const raw = localBoundsForFile(plan, file, sources);
    const local = raw || [0, 0, 0, 50, 50, 20];
    return {local, world: transformBounds(local, worldPose), estimated: !raw};
  }

  function autoStackInstances(plan, sources, options = {}) {
    const axis = ['x', 'y', 'z'].includes(String(options.axis || '').toLowerCase())
      ? String(options.axis).toLowerCase() : 'z';
    const gapMm = Number.isFinite(options.gapMm) ? options.gapMm : 0;
    const axisIndex = axis === 'x' ? 0 : axis === 'y' ? 1 : 2;
    const otherAxes = [0, 1, 2].filter(k => k !== axisIndex);
    const instances = list(plan?.assembly?.top_parts);
    if (!instances.length) return {moved: 0, axis, estimated: 0};

    const validPose = pose => {
      try { poseToEuler(pose); return pose; } catch { return identity(); }
    };

    let estimated = 0;
    const first = instances[0];
    first.pose = validPose(first.pose);
    if (options.fixFirst !== false && !instances.some(inst => inst.fixed === true)) {
      first.fixed = true;
    }
    const loc0 = localBoundsForFile(plan, first.file, sources);
    if (!loc0) estimated++;
    let prevWorld = transformBounds(loc0 || [0, 0, 0, 50, 50, 20], first.pose);

    let moved = 0;
    for (let i = 1; i < instances.length; i++) {
      const inst = instances[i];
      const curPose = validPose(inst.pose);
      const loc = localBoundsForFile(plan, inst.file, sources);
      if (!loc) estimated++;
      const effLoc = loc || [0, 0, 0, 50, 50, 20];
      const rot = curPose.slice(0, 9);
      const rotOnly = [...rot, 0, 0, 0, 1, 0, 0, 0];
      const rotBounds = transformBounds(effLoc, rotOnly);
      const t = [0, 0, 0];
      t[axisIndex] = cleanNum(prevWorld[3 + axisIndex] + gapMm - rotBounds[axisIndex]);
      for (const k of otherAxes) {
        const prevCenter = (prevWorld[k] + prevWorld[3 + k]) / 2;
        const rotCenter = (rotBounds[k] + rotBounds[3 + k]) / 2;
        t[k] = cleanNum(prevCenter - rotCenter);
      }
      inst.pose = [...rot, t[0] / 1000, t[1] / 1000, t[2] / 1000, 1, 0, 0, 0].map(v => v === 0 ? 0 : v);
      prevWorld = transformBounds(effLoc, inst.pose);
      moved++;
    }
    return {moved, axis, estimated};
  }

  function referenceFacesForComponent(plan, componentId, sources) {
    if (!componentId || !plan?.assembly) return [];
    let file = '';
    let worldPose = identity();
    const top = list(plan.assembly.top_parts).find(row => row.alias === componentId);
    if (top) {
      file = top.file || '';
      worldPose = top.pose;
    } else if (componentId.includes('/')) {
      const [subAlias, childAlias] = componentId.split('/', 2);
      const sub = list(plan.assembly.subassemblies).find(row => row.alias === subAlias);
      const child = sub && list(sub.parts).find(row => row.alias === childAlias);
      if (child) {
        file = child.file || '';
        worldPose = composePose(sub.pose, child.pose);
      }
    }
    const matched = sourceRecordForFile(plan, file, sources);
    const localFaces = (Array.isArray(matched?.reference_faces) && matched.reference_faces.length)
      ? matched.reference_faces : [];
    const base = localFaces.length ? localFaces : FALLBACK_FACES;
    const isFallback = !localFaces.length;
    return base.map(face => {
      const transformed = transformReferenceFace(face, worldPose);
      if (isFallback) transformed._fallback = true;
      return transformed;
    });
  }

  function dot3(a, b) {
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  }
  function sub3(a, b) {
    return [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  }
  function crossNorm3(a, b) {
    const cx = a[1] * b[2] - a[2] * b[1];
    const cy = a[2] * b[0] - a[0] * b[2];
    const cz = a[0] * b[1] - a[1] * b[0];
    return Math.hypot(cx, cy, cz);
  }
  function sameMateSignature(existing, candidate, tolMm) {
    if (!existing || !candidate || existing.type !== candidate.type) return false;
    const ea = existing.a?.component, eb = existing.b?.component;
    const ca = candidate.a?.component, cb = candidate.b?.component;
    const sameOrder = ea === ca && eb === cb;
    const swapOrder = ea === cb && eb === ca;
    if (!sameOrder && !swapOrder) return false;
    const ref1 = sameOrder ? existing.a : existing.b;
    const ref2 = candidate.a;
    if (!Array.isArray(ref1?.axis) || !Array.isArray(ref2?.axis)) return false;
    if (Math.abs(dot3(ref1.axis, ref2.axis)) < 0.99) return false;
    if (!Array.isArray(ref1?.origin_mm) || !Array.isArray(ref2?.origin_mm)) return false;
    const d = sub3(ref1.origin_mm, ref2.origin_mm);
    if (candidate.type === 'coincident') {
      return Math.abs(dot3(d, ref2.axis)) <= tolMm;
    }
    if (candidate.type === 'concentric') {
      return crossNorm3(d, ref2.axis) <= tolMm;
    }
    return false;
  }

  function autoSuggestMates(plan, sources, options = {}) {
    const tolMm = Number.isFinite(options.tolMm) ? options.tolMm : 0.5;
    const allowFallback = Boolean(options.allowFallback);
    const includeFixedPairs = Boolean(options.includeFixedPairs);
    const assembly = plan?.assembly;
    if (!assembly) return {added: [], planar: 0, concentric: 0};
    const {roots, ids} = components(assembly);
    const fixedRoots = new Set(roots.filter(row => row.fixed === true && row.alias).map(row => row.alias));
    const entries = [...ids.entries()];
    const existing = list(assembly.mates);
    const faceCache = new Map();
    for (const [compId] of entries) {
      const faces = referenceFacesForComponent(plan, compId, sources);
      faceCache.set(compId, allowFallback ? faces : faces.filter(f => !f._fallback));
    }

    const suggestions = [];
    let planarCount = 0;
    let concentricCount = 0;

    const toMateRef = (compId, face) => {
      const ref = {component: compId, kind: face.kind, origin_mm: [...face.origin_mm]};
      if (face.axis) ref.axis = [...face.axis];
      if (Number.isFinite(face.radius_mm) && face.radius_mm > 0) ref.radius_mm = face.radius_mm;
      return ref;
    };

    for (let i = 0; i < entries.length; i++) {
      const [idA, rootA] = entries[i];
      const facesA = faceCache.get(idA) || [];
      if (!facesA.length) continue;
      for (let j = i + 1; j < entries.length; j++) {
        const [idB, rootB] = entries[j];
        if (rootA === rootB) continue;
        if (!includeFixedPairs && fixedRoots.has(rootA) && fixedRoots.has(rootB)) continue;
        const facesB = faceCache.get(idB) || [];
        if (!facesB.length) continue;

        const pairExisting = existing.filter(m =>
          (m.a?.component === idA && m.b?.component === idB) || (m.a?.component === idB && m.b?.component === idA));
        const hasPlanar = pairExisting.some(m => m.type === 'coincident');
        const existingConcCount = pairExisting.filter(m => m.type === 'concentric').length;

        // 1. Planar coincident candidates (prefer face-to-face opposite normals, cap 1 per pair)
        const planarCands = [];
        for (const fa of facesA) {
          if (hasPlanar || fa.kind !== 'plane' || !fa.axis) continue;
          for (const fb of facesB) {
            if (fb.kind !== 'plane' || !fb.axis) continue;
            const dDot = dot3(fa.axis, fb.axis);
            if (Math.abs(dDot) < 0.995) continue;
            const delta = sub3(fb.origin_mm, fa.origin_mm);
            const planeDist = Math.abs(dot3(delta, fa.axis));
            if (planeDist > tolMm) continue;
            const flip = dDot < 0;
            const originDist = Math.hypot(delta[0], delta[1], delta[2]);
            // Prioritize face-to-face mating (flip=true), then tighter plane gap, then closer origins
            const score = (flip ? 0 : 1000) + planeDist * 100 + originDist;
            planarCands.push({score, flip, fa, fb});
          }
        }
        planarCands.sort((x, y) => x.score - y.score);
        for (const cand of planarCands) {
          const mate = {type: 'coincident', a: toMateRef(idA, cand.fa), b: toMateRef(idB, cand.fb)};
          if (cand.flip) mate.flip = true;
          if ([...existing, ...suggestions].some(m => sameMateSignature(m, mate, tolMm))) continue;
          suggestions.push(mate);
          planarCount++;
          break;
        }

        // 2. Cylindrical concentric candidates (cap 2 total per pair to avoid bolt-pattern over-constraint)
        const concCands = [];
        for (const fa of facesA) {
          if (existingConcCount >= 2 || fa.kind !== 'cylinder' || !fa.axis) continue;
          for (const fb of facesB) {
            if (fb.kind !== 'cylinder' || !fb.axis) continue;
            const dDot = dot3(fa.axis, fb.axis);
            if (Math.abs(dDot) < 0.995) continue;
            const delta = sub3(fb.origin_mm, fa.origin_mm);
            const axisDist = crossNorm3(delta, fa.axis);
            if (axisDist > tolMm) continue;
            const rDiff = (Number.isFinite(fa.radius_mm) && Number.isFinite(fb.radius_mm))
              ? Math.abs(fa.radius_mm - fb.radius_mm) : 1.0;
            const axialDist = Math.abs(dot3(delta, fa.axis));
            const score = axisDist * 100 + rDiff * 10 + axialDist * 0.05;
            concCands.push({score, fa, fb});
          }
        }
        concCands.sort((x, y) => x.score - y.score);
        let addedConc = existingConcCount;
        for (const cand of concCands) {
          if (addedConc >= 2) break;
          const mate = {type: 'concentric', a: toMateRef(idA, cand.fa), b: toMateRef(idB, cand.fb)};
          if ([...existing, ...suggestions].some(m => sameMateSignature(m, mate, tolMm))) continue;
          suggestions.push(mate);
          concentricCount++;
          addedConc++;
        }
      }
    }

    if (suggestions.length && options.apply !== false) {
      assembly.mates ??= [];
      assembly.mates.push(...suggestions);
    }
    return {added: suggestions, planar: planarCount, concentric: concentricCount};
  }

  function cross3(a, b) {
    return [
      a[1] * b[2] - a[2] * b[1],
      a[2] * b[0] - a[0] * b[2],
      a[0] * b[1] - a[1] * b[0],
    ];
  }

  function inferMotionJoints(plan, sources) {
    const assembly = plan?.assembly;
    if (!assembly) return [];
    const {roots, ids} = components(assembly);
    const movableRoots = roots.filter(row => row.fixed !== true && row.alias);
    const mates = list(assembly.mates);
    const joints = [];

    for (const root of movableRoots) {
      const driver = root.alias;
      const touching = mates.filter(m => ids.get(m.a?.component) === driver || ids.get(m.b?.component) === driver);
      const endpointOf = m => (ids.get(m.a?.component) === driver ? m.a : m.b);
      const conc = touching.find(m => m.type === 'concentric' &&
        Array.isArray(endpointOf(m)?.origin_mm) && Array.isArray(endpointOf(m)?.axis) &&
        Math.hypot(...endpointOf(m).axis) > 1e-9);
      const planars = touching.filter(m => ['coincident', 'parallel'].includes(m.type) &&
        endpointOf(m)?.kind === 'plane' && Array.isArray(endpointOf(m)?.axis) &&
        Math.hypot(...endpointOf(m).axis) > 1e-9);

      const compBounds = boundsForComponent(plan, driver, sources);
      const center = compBounds
        ? [cleanNum((compBounds.world[0] + compBounds.world[3]) / 2),
           cleanNum((compBounds.world[1] + compBounds.world[4]) / 2),
           cleanNum((compBounds.world[2] + compBounds.world[5]) / 2)]
        : [0, 0, 0];

      if (conc) {
        const ref = endpointOf(conc);
        const ax = unit3(ref.axis).map(cleanNum);
        const orig = ref.origin_mm.map(cleanNum);
        const axialLocked = planars.some(m => Math.abs(dot3(unit3(endpointOf(m).axis), ax)) > 0.99);
        joints.push({
          driver,
          jointKind: axialLocked ? 'revolute' : 'cylindrical',
          label: axialLocked ? '旋转副（同轴 + 端面定位）' : '圆柱副（可旋转或轴向滑动）',
          defaultMotion: 'rotate',
          allowedMotions: axialLocked ? ['rotate'] : ['rotate', 'translate'],
          origin_mm: orig,
          axis: ax,
        });
        continue;
      }

      if (planars.length >= 2) {
        const n1 = unit3(endpointOf(planars[0]).axis);
        let slideAx = null;
        for (let k = 1; k < planars.length; k++) {
          const cr = cross3(n1, unit3(endpointOf(planars[k]).axis));
          if (Math.hypot(...cr) > 0.1) {
            slideAx = unit3(cr).map(cleanNum);
            break;
          }
        }
        if (slideAx) {
          joints.push({
            driver,
            jointKind: 'prismatic',
            label: '移动副（双平面导轨）',
            defaultMotion: 'translate',
            allowedMotions: ['translate'],
            origin_mm: center,
            axis: slideAx,
          });
          continue;
        }
      }

      if (planars.length === 1) {
        const n = unit3(endpointOf(planars[0]).axis);
        const candidates = [[1, 0, 0], [0, 1, 0], [0, 0, 1]];
        candidates.sort((a, b) => Math.abs(dot3(a, n)) - Math.abs(dot3(b, n)));
        const perp = cross3(n, cross3(candidates[0], n));
        const slideAx = Math.hypot(...perp) > 1e-6 ? unit3(perp).map(cleanNum) : [1, 0, 0];
        joints.push({
          driver,
          jointKind: 'planar',
          label: '平面副（面内滑动 / 绕法向旋转）',
          defaultMotion: 'translate',
          allowedMotions: ['translate', 'rotate'],
          origin_mm: center,
          axis: slideAx,
          normal_axis: n.map(cleanNum),
        });
        continue;
      }

      const faces = referenceFacesForComponent(plan, driver, sources).filter(f => !f._fallback);
      const cyl = faces.find(f => f.kind === 'cylinder' && Array.isArray(f.axis));
      joints.push({
        driver,
        jointKind: 'free',
        label: cyl ? '自由可动件（按圆柱参考轴）' : '自由可动件（默认 +Z 轴）',
        defaultMotion: 'rotate',
        allowedMotions: ['rotate', 'translate'],
        origin_mm: cyl ? [...cyl.origin_mm] : center,
        axis: cyl ? unit3(cyl.axis).map(cleanNum) : [0, 0, 1],
      });
    }
    return joints;
  }

  function generateMotionPoses(plan, options = {}) {
    const assembly = plan?.assembly;
    if (!assembly) throw new Error('缺少装配方案。');
    const {roots} = components(assembly);
    const movableRoots = roots.filter(row => row.fixed !== true && row.alias);
    if (!movableRoots.length) {
      throw new Error('当前没有可动实例（全部已固定）。请先取消驱动件的「固定基座」后再生成运动采样。');
    }
    const driver = options.driver || movableRoots[0].alias;
    const driverRoot = movableRoots.find(row => row.alias === driver);
    if (!driverRoot) throw new Error(`驱动件 ${driver} 不在可动实例列表中。`);

    const motion = options.motion === 'translate' ? 'translate' : 'rotate';
    const originMm = Array.isArray(options.origin_mm) && options.origin_mm.length === 3 && finite(options.origin_mm)
      ? options.origin_mm : [0, 0, 0];
    const axis = unit3(Array.isArray(options.axis) && options.axis.length === 3 ? options.axis : [0, 0, 1]);
    const start = Number.isFinite(options.start) ? options.start : 0;
    const end = Number.isFinite(options.end) ? options.end : (motion === 'rotate' ? 360 : 20);
    const steps = Math.max(2, Math.min(72, Math.round(Number.isFinite(options.steps)
      ? options.steps : (motion === 'rotate' ? 9 : 5))));
    if (Math.abs(end - start) < 1e-6) {
      throw new Error('运动起止值相同，无法生成有变化的驱动位姿。');
    }

    const posTol = Number.isFinite(options.positionTolMm) && options.positionTolMm > 0 && options.positionTolMm <= 0.5
      ? options.positionTolMm : 0.05;
    const rotTol = Number.isFinite(options.poseTol) && options.poseTol > 0 && options.poseTol <= 0.01
      ? options.poseTol : 0.0005;

    const validPose = pose => {
      try { poseToEuler(pose); return pose.slice(); } catch { return identity(); }
    };
    const initialByAlias = new Map(movableRoots.map(row => [row.alias, validPose(row.pose)]));
    const driverBase = initialByAlias.get(driver);

    const poses = [];
    const seenLabels = new Set();
    const seenDriverPoses = new Set();
    for (let k = 0; k < steps; k++) {
      const val = cleanNum(start + (end - start) * (k / (steps - 1)));
      const delta = motion === 'rotate' ? rodriguesPose(originMm, axis, val) : translatePose(axis, val);
      const targetPose = composePose(delta, driverBase);
      const key = targetPose.map(n => n.toFixed(6)).join(',');
      seenDriverPoses.add(key);

      let label = motion === 'rotate'
        ? `${driver} ${val}°`
        : `${driver} ${val > 0 ? '+' : ''}${val} mm`;
      let dup = 2;
      while (seenLabels.has(label)) label = `${label} (${dup++})`;
      seenLabels.add(label);

      const targets = {};
      for (const [alias, pose] of initialByAlias.entries()) {
        targets[alias] = alias === driver ? targetPose : pose.slice();
      }
      poses.push({
        label,
        driver,
        targets,
        check_interference: true,
        position_tol_mm: posTol,
        pose_tol: rotTol,
      });
    }
    if (seenDriverPoses.size < 2) {
      throw new Error('生成的运动采样姿态无有效位姿变化（例如仅包含 0° 与 360°），请增加采样点数或调整角度范围。');
    }
    if (options.apply !== false) {
      assembly.motion_poses = poses;
    }
    return {driver, motion, count: poses.length, poses};
  }

  function checkMateGeometry(plan) {
    const assembly = plan?.assembly;
    if (!assembly) return [];
    const {roots, ids} = components(assembly);
    const fixedRoots = new Set(roots.filter(r => r.fixed === true && r.alias).map(r => r.alias));
    const warnings = [];
    list(assembly.mates).forEach((mate, idx) => {
      const rA = ids.get(mate.a?.component);
      const rB = ids.get(mate.b?.component);
      if (rA && rB && fixedRoots.has(rA) && fixedRoots.has(rB)) {
        warnings.push(`配合 ${idx + 1}（${rA} ↔ ${rB}）两端均为固定组件，请解除至少一端的固定。`);
      }
      if (!Array.isArray(mate.a?.origin_mm) || !Array.isArray(mate.b?.origin_mm) ||
          !Array.isArray(mate.a?.axis) || !Array.isArray(mate.b?.axis)) return;
      const lenA = Math.hypot(...mate.a.axis), lenB = Math.hypot(...mate.b.axis);
      if (lenA < 1e-9 || lenB < 1e-9) return;
      const axA = mate.a.axis.map(v => v / lenA);
      const axB = mate.b.axis.map(v => v / lenB);
      const dDot = Math.abs(dot3(axA, axB));
      const delta = sub3(mate.b.origin_mm, mate.a.origin_mm);
      if (mate.type === 'coincident' && mate.a.kind === 'plane' && mate.b.kind === 'plane') {
        const gap = Math.abs(dot3(delta, axA));
        if (dDot < 0.99) warnings.push(`配合 ${idx + 1}（面贴合）两平面法向未平行，请检查姿态或方向。`);
        else if (gap > 0.5) warnings.push(`配合 ${idx + 1}（面贴合）当前位姿两平面间距 ${cleanNum(gap)} mm（>0.5 mm），请核对位姿或改用自动堆叠。`);
      } else if (mate.type === 'concentric' && mate.a.kind === 'cylinder' && mate.b.kind === 'cylinder') {
        const axDist = crossNorm3(delta, axA);
        if (dDot < 0.99) warnings.push(`配合 ${idx + 1}（同轴心）两圆柱轴向未平行，请检查姿态或方向。`);
        else if (axDist > 0.5) warnings.push(`配合 ${idx + 1}（同轴心）当前位姿两轴偏心 ${cleanNum(axDist)} mm（>0.5 mm），请核对初始位姿。`);
      }
    });
    return warnings;
  }

  function formatTimestamp(ts) {
    if (!Number.isFinite(ts) || ts <= 0) return '';
    const d = new Date(ts * 1000);
    if (Number.isNaN(d.getTime())) return '';
    const pad = n => String(n).padStart(2, '0');
    return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function formatAxisShort(axis) {
    if (!Array.isArray(axis) || axis.length !== 3) return '';
    for (const [label, vec] of Object.entries(AXES)) {
      if (Math.hypot(axis[0] - vec[0], axis[1] - vec[1], axis[2] - vec[2]) < 1e-3) return label;
    }
    return `(${axis.join(',')})`;
  }

  function bindSource(row, mode, source) {
    if (mode === 'native') {
      delete row.task_id;
      delete row.version;
      row.path = source?.path ?? '';
      row.sha256 = source?.sha256 ?? '';
      if (!row.file && source?.file && fileName.test(source.file) && !reserved.test(source.file)) row.file = source.file;
    } else {
      delete row.path;
      delete row.sha256;
      row.task_id = source?.task_id ?? '';
      row.version = source?.version ?? 1;
    }
    return row;
  }

  function components(assembly) {
    const roots = [...list(assembly.top_parts), ...list(assembly.subassemblies)];
    const ids = new Map(roots.filter(row => row.alias).map(row => [row.alias, row.alias]));
    for (const sub of list(assembly.subassemblies)) {
      for (const row of list(sub.parts)) if (sub.alias && row.alias) ids.set(sub.alias + '/' + row.alias, sub.alias);
    }
    return {roots, ids};
  }
  function leafCounts(assembly) {
    const leaves = [...list(assembly.top_parts), ...list(assembly.subassemblies).flatMap(sub => list(sub.parts))];
    const counts = new Map();
    for (const row of leaves) counts.set(row.file, (counts.get(row.file) || 0) + 1);
    return {counts, total: leaves.length};
  }
  function newAlias(assembly, base) {
    const stem = String(base || 'Part').replace(/\.sldprt$/i, '').replace(/[^A-Za-z0-9_-]/g, '_').slice(0, 56);
    const candidate = /^[A-Za-z0-9_]/.test(stem) && !reserved.test(stem) ? stem : 'Part';
    const used = components(assembly).ids;
    let alias = candidate;
    for (let i = 2; used.has(alias); i++) alias = candidate + '_' + i;
    return alias;
  }
  function addInstance(assembly, file = '', copy) {
    const alias = newAlias(assembly, copy?.alias || file);
    const fixed = components(assembly).roots.length === 0;
    const row = copy ? {...structuredClone(copy), alias} : {alias, file, fixed, pose: identity()};
    (assembly.top_parts ??= []).push(row);
    return row;
  }
  function fillInstances(plan) {
    const {counts, total} = leafCounts(plan.assembly);
    const files = new Set();
    const additions = [];
    for (const row of plan.parts) {
      if (!fileName.test(row.file || '') || reserved.test(row.file) || !Number.isInteger(row.quantity) ||
          row.quantity < 1 || row.quantity > 96 || files.has(row.file.toLowerCase())) {
        throw new Error('请先填写有效且唯一的 BOM 文件名和数量（1–96）。');
      }
      files.add(row.file.toLowerCase());
      const missing = Math.max(0, row.quantity - (counts.get(row.file) || 0));
      if (total + additions.length + missing > 96) throw new Error('装配最多允许 96 个零件实例。');
      for (let i = 0; i < missing; i++) additions.push(row.file);
    }
    for (const file of additions) addInstance(plan.assembly, file);
    return additions.length;
  }
  function editMate(assembly, action, index) {
    const mates = assembly.mates ??= [];
    if (action === 'remove') return mates.splice(index, 1);
    if (action === 'copy') return mates.splice(index + 1, 0, structuredClone(mates[index]));
    const ids = [...components(assembly).ids];
    const first = ids[0] || ['', ''];
    const second = ids.find(([, root]) => root !== first[1]) || ['', ''];
    const face = ([component]) => ({component, kind: 'plane', origin_mm: [0, 0, 0], axis: [0, 0, 1]});
    return mates.push({type: 'coincident', a: face(first), b: face(second)});
  }
  function inspectPlan(plan) {
    const assembly = plan.assembly;
    const {counts} = leafCounts(assembly);
    const expected = new Map();
    let unbound = 0;
    for (const row of plan.parts) {
      expected.set(row.file, (expected.get(row.file) || 0) + (Number.isInteger(row.quantity) ? row.quantity : 0));
      if (modeOf(row) === 'native' ? !row.path || !/^[a-f0-9]{64}$/.test(row.sha256 || '')
        : !row.task_id || !Number.isInteger(row.version) || row.version < 1) unbound++;
    }
    const missing = [], excess = [];
    for (const file of new Set([...expected.keys(), ...counts.keys()])) {
      const delta = (counts.get(file) || 0) - (expected.get(file) || 0);
      if (delta < 0) missing.push({file: file || '未命名文件', count: -delta});
      if (delta > 0) excess.push({file: file || '未命名文件', count: delta});
    }
    const {roots, ids} = components(assembly);
    const graph = new Map(roots.filter(row => row.alias).map(row => [row.alias, new Set()]));
    const fixed = roots.filter(row => row.fixed === true && row.alias).map(row => row.alias);
    const movable = roots.filter(row => row.fixed !== true).map(row => row.alias || '未命名实例');
    let invalidMates = 0;
    for (const mate of list(assembly.mates)) {
      const a = ids.get(mate.a?.component);
      const b = ids.get(mate.b?.component);
      const vector = items => Array.isArray(items) && items.length === 3 && finite(items);
      const face = ref => ref && Object.hasOwn(FACES, ref.kind) && vector(ref.origin_mm) &&
        (ref.kind === 'sphere' || (vector(ref.axis) && Math.hypot(...ref.axis) > 0)) &&
        (ref.kind === 'plane' || (Number.isFinite(ref.radius_mm) && ref.radius_mm > 0));
      if (!graph.has(a) || !graph.has(b) || a === b || !Object.hasOwn(MATES, mate.type) || !face(mate.a) || !face(mate.b) ||
          (mate.type === 'distance' && !Number.isFinite(mate.distance_mm)) ||
          (mate.type === 'angle' && !Number.isFinite(mate.angle_deg))) {
        invalidMates++;
        continue;
      }
      graph.get(a).add(b);
      graph.get(b).add(a);
    }
    const reached = new Set(fixed);
    const pending = [...fixed];
    while (pending.length) {
      for (const neighbor of graph.get(pending.pop())) {
        if (reached.has(neighbor)) continue;
        reached.add(neighbor);
        pending.push(neighbor);
      }
    }
    const motionCount = list(assembly.motion_poses).length;
    const mateWarnings = checkMateGeometry(plan);
    return {missing, excess, unbound, fixed, disconnected: movable.filter(id => !reached.has(id)), invalidMates,
      motionCount, needsMotion: motionCount === 1, mateWarnings};
  }

  function createStore(input) {
    function read() {
      if (!input.value.trim()) throw new Error('请载入或导入装配方案。');
      let plan;
      let unsafe = false;
      try {
        plan = JSON.parse(input.value, (_key, value) => {
          if (typeof value === 'number' && (!Number.isFinite(value) ||
              (Number.isInteger(value) && !Number.isSafeInteger(value)))) unsafe = true;
          return value;
        });
      } catch {
        throw new Error('方案 JSON 有语法错误，请修正。原文本已保留。');
      }
      if (unsafe) throw new Error('方案含超出浏览器安全精度的数值，请在高级 JSON 处理。');
      if (!object(plan) || !Array.isArray(plan.parts) || !plan.parts.every(object) || !object(plan.assembly) ||
          ['top_parts', 'mates'].some(key => Object.hasOwn(plan.assembly, key) &&
            (!Array.isArray(plan.assembly[key]) || !plan.assembly[key].every(object)))) {
        throw new Error('方案须含 parts 数组和 assembly 对象。实例和配合须为对象数组。');
      }
      return plan;
    }
    return {read, edit(change) {
      const plan = read();
      const result = change(plan);
      input.value = JSON.stringify(plan, null, 2);
      return result;
    }};
  }

  function mount(document, onChange) {
    const byId = id => document.getElementById(id);
    const pane = byId('wholeAssemblyEditor');
    const fields = byId('wholeEditorFields');
    const checks = byId('wholeEditorChecks');
    const input = byId('wholeEditorJson');
    const status = byId('wholeEditorStatus');
    const store = createStore(input);
    let sources = {tasks: [], native_parts: []};
    let sourceLoader;
    let sourceQuery = '';
    let stackAxis = 'z';
    let motionDraft = {driver: '', motion: 'rotate', start: 0, end: 360, steps: 9, origin_mm: [0, 0, 0], axis: [0, 0, 1]};
    const tell = text => { status.textContent = text; };
    function node(tag, text, style) {
      const element = document.createElement(tag);
      if (text) element.textContent = text;
      if (style) element.className = style;
      return element;
    }
    function button(text, action) {
      const element = node('button', text, 'button');
      element.type = 'button';
      element.onclick = action;
      return element;
    }
    function field(title, control) {
      const label = node('label', title);
      label.append(control);
      return label;
    }
    function valueField(title, value, set, type = 'text', step = 'any', update = 'change') {
      const control = node('input');
      control.type = type;
      control.value = value ?? '';
      if (type === 'number') control.step = step;
      control.addEventListener(update, () => set(type === 'number'
        ? (control.value === '' || !Number.isFinite(control.valueAsNumber) ? null : control.valueAsNumber)
        : control.value));
      return field(title, control);
    }
    function select(title, options, value, choose, missing) {
      const control = node('select');
      const items = options.some(([key]) => key === value) || !value ? options
        : [...options, [value, missing || `保留原值 · ${value}`, true]];
      for (const [key, title, disabled] of items) {
        const option = node('option', title);
        option.value = key;
        option.disabled = Boolean(disabled);
        control.append(option);
      }
      control.value = value || '';
      control.onchange = () => choose(control.value);
      return field(title, control);
    }
    function grid() { return node('div', '', 'assembly-builder-fields'); }
    function section(title) {
      const group = node('div', '', 'assembly-builder-step');
      group.append(node('h3', title));
      return group;
    }
    function card(key, title, open) {
      const item = node('details', '', 'assembly-builder-card');
      item.dataset.editorCard = key;
      item.open = open.has(key);
      item.append(node('summary', title));
      return item;
    }
    function change(edit, redraw = true) {
      try {
        const result = store.edit(edit);
        if (redraw) render();
        else updateChecks(store.read());
        tell(typeof result === 'string' ? result : '');
        onChange();
      } catch (error) { tell(error.message); }
    }
    function updateChecks(plan) {
      const result = inspectPlan(plan);
      const items = rows => rows.map(row => `${row.file} × ${row.count}`).join('、');
      const bom = [result.missing.length && '缺少 ' + items(result.missing),
        result.excess.length && '多出 ' + items(result.excess)].filter(Boolean).join('；');
      const messages = [
        [!!bom, bom || 'BOM 与实例数量一致（含子装内零件）。'],
        [result.unbound > 0, result.unbound ? `${result.unbound} 项零件等待来源绑定。` : '零件来源已填写。'],
        [!result.fixed.length, result.fixed.length ? `固定基座：${result.fixed.join('、')}` : '请至少固定一个顶层实例或子装。'],
        [result.disconnected.length > 0, result.disconnected.length ? '未通过配合连到基座：' + result.disconnected.join('、') : '无未连通的可动实例。'],
        [result.invalidMates > 0, result.invalidMates ? `${result.invalidMates} 条配合需检查实例、几何面或尺寸。` : '配合引用与面参数已填写。'],
        ...(result.mateWarnings || []).map(w => [true, w]),
        [result.needsMotion, result.needsMotion ? '运动核验至少需要两处采样。静态装配可以清空采样并保留原生配合。'
          : (result.motionCount ? `运动装配 · 已设 ${result.motionCount} 处运动采样（全姿态干涉核验）。`
            : result.fixed.length > 1 && result.fixed.length === components(plan.assembly).roots.length
              ? '所有顶层实例已固定。若要通过配合编辑位置，请解除子件固定并添加配合。'
              : '静态核验 · 核对初始位姿与干涉，原生配合可继续编辑。'),
          result.needsMotion],
      ];
      checks.replaceChildren(...messages.map(([bad, message, offerMotionActions]) => {
        const li = node('li', message, bad ? 'asm-fail' : 'asm-pass');
        if (offerMotionActions) {
          const genBtn = button('一键生成运动采样', () => change(p => {
            const joints = inferMotionJoints(p, sources);
            const j = joints[0];
            if (!j) throw new Error('未找到可动驱动件。');
            const m = j.defaultMotion;
            const res = generateMotionPoses(p, {
              driver: j.driver, motion: m, origin_mm: j.origin_mm, axis: j.axis,
              start: 0, end: m === 'rotate' ? 360 : 20, steps: m === 'rotate' ? 9 : 5, apply: true,
            });
            return `已为「${res.driver}」自动生成 ${res.count} 处${res.motion === 'rotate' ? '旋转' : '滑动'}采样（${j.label}）。`;
          }));
          genBtn.style.marginLeft = '8px';
          genBtn.style.padding = '2px 8px';
          genBtn.style.fontSize = '12px';
          li.append(genBtn);
        }
        return li;
      }));
      plan.parts.forEach((part, i) => {
        const title = fields.querySelector(`[data-editor-card="part-${i}"] summary`);
        if (title) title.textContent = partTitle(part, i);
      });
    }
    const partTitle = (part, i) => `${i + 1}. ${part.number || '新零件'} · ${part.file || '未命名'} × ${part.quantity ?? '待填'}`;
    function formatSourceOption(source, mode) {
      const time = formatTimestamp(source.updated);
      if (mode === 'native') {
        const refs = source.reference_faces?.length ? ` · ${source.reference_faces.length}个参考面` : '';
        return `${source.file}${time ? ' · ' + time : ''}${refs} · ${source.path}`;
      }
      const st = source.status === 'accepted' ? '已验收' : '已确认';
      const refs = source.reference_faces?.length ? ` · ${source.reference_faces.length}个参考面` : '';
      return `${source.label} · v${source.version} · ${st}${time ? ' · ' + time : ''}${refs}`;
    }
    function populateSourceSelect(control, part, mode) {
      const all = mode === 'native' ? sources.native_parts : sources.tasks;
      const filtered = filterSources(all, mode, sourceQuery);
      const matchInAll = all.findIndex(source => mode === 'native'
        ? source.path === part.path && source.sha256 === part.sha256
        : source.task_id === part.task_id && source.version === part.version);
      const listToShow = filtered.slice();
      if (matchInAll >= 0 && !listToShow.includes(all[matchInAll])) listToShow.unshift(all[matchInAll]);
      const old = mode === 'native' ? part.path : part.task_id && `${part.task_id} · v${part.version}`;
      const options = [['', listToShow.length ? `请选择（按最新排序 · 显示 ${listToShow.length}/${all.length} 项）` : '无匹配项，请调整筛选词']];
      for (const source of listToShow) {
        const origIdx = all.indexOf(source);
        options.push([String(origIdx), formatSourceOption(source, mode)]);
      }
      const value = matchInAll >= 0 ? String(matchInAll) : old ? '保留' : '';
      const items = options.some(([key]) => key === value) || !value ? options
        : [...options, [value, '保留原绑定 · ' + old, true]];
      control.replaceChildren();
      for (const [key, title, disabled] of items) {
        const option = node('option', title);
        option.value = key;
        option.disabled = Boolean(disabled);
        control.append(option);
      }
      control.value = value || '';
    }
    function sourceSection(plan, open) {
      const group = section('1. 绑定零件来源');
      const bar = node('div', '', 'asm-actions');
      const filterInput = node('input');
      filterInput.type = 'search';
      filterInput.placeholder = '筛选零件（文件名 / 路径 / 任务名，按最新优先）';
      filterInput.value = sourceQuery;
      filterInput.style.flex = '1 1 240px';
      filterInput.addEventListener('input', () => {
        sourceQuery = filterInput.value;
        let currentPlan;
        try { currentPlan = store.read(); } catch { return; }
        group.querySelectorAll('select[data-source-select]').forEach(sel => {
          const idx = Number(sel.dataset.sourceSelect);
          const part = currentPlan.parts?.[idx];
          if (part) populateSourceSelect(sel, part, modeOf(part));
        });
      });
      bar.append(filterInput, button('刷新可用零件', () => sourceLoader?.()));
      group.append(bar);
      group.append(node('p', `按最近修改优先排序 · 已确认任务 ${sources.tasks.length} 项 · 原生零件 ${sources.native_parts.length} 项`, 'action-hint'));
      plan.parts.forEach((part, i) => {
        const item = card('part-' + i, partTitle(part, i), open);
        const row = grid();
        const edit = (key, value, redraw = false) => change(p => { p.parts[i][key] = value; }, redraw);
        row.append(valueField('零件编号', part.number, value => edit('number', value)),
          valueField('装配文件名（.SLDPRT）', part.file, value => edit('file', value, true)),
          valueField('数量', part.quantity, value => edit('quantity', value), 'number', '1', 'input'),
          valueField('来源页码', part.source_page, value => edit('source_page', value), 'number', '1', 'input'));
        const mode = modeOf(part);
        row.append(select('来源模式', [['task', '已确认单件任务'], ['native', '本机原生 SLDPRT']], mode,
          value => change(p => { bindSource(p.parts[i], value); })));
        const available = mode === 'native' ? sources.native_parts : sources.tasks;
        const sourceSel = node('select');
        sourceSel.dataset.sourceSelect = String(i);
        populateSourceSelect(sourceSel, part, mode);
        sourceSel.onchange = () => change(p => {
          bindSource(p.parts[i], mode, sourceSel.value !== '' ? available[Number(sourceSel.value)] : undefined);
        });
        row.append(field('选用现有来源', sourceSel));
        item.append(row, button('删除绑定行', () => change(p => { p.parts.splice(i, 1); })));
        group.append(item);
      });
      group.append(button('新增零件绑定行', () => change(p => {
        p.parts.push({number: '', file: '', quantity: 1, source_page: 1, task_id: '', version: 1});
      })));
      return group;
    }
    function instanceSection(plan, open) {
      const group = section('2. 设置实例与位姿');
      group.append(node('p', '右手旋转依次绕固定坐标的 X、Y、Z 轴。位置用 mm，旋转用 °。', 'action-hint'));
      const meta = grid();
      meta.append(valueField('装配名称', plan.assembly.name, value => change(p => { p.assembly.name = value; })),
        select('核对范围', [['custom', '自由装配（无图册）'], ['all_bom', '图册全部 BOM'], ['reviewed_subset', '已核对的零件子集']],
          plan.scope, value => change(p => { p.scope = value; })));
      group.append(meta);
      const files = [...new Set(plan.parts.filter(part => part.file &&
        (modeOf(part) === 'native' ? part.path && part.sha256 : part.task_id && part.version)).map(part => part.file))];
      (plan.assembly.top_parts || []).forEach((instance, i) => {
        const locB = localBoundsForFile(plan, instance.file, sources);
        const dimTag = locB
          ? ` · ${cleanNum(locB[3] - locB[0])}×${cleanNum(locB[4] - locB[1])}×${cleanNum(locB[5] - locB[2])} mm`
          : '';
        const item = card('instance-' + i, `${instance.alias || '新实例'} · ${instance.file || '待选文件'}${dimTag}${instance.fixed ? ' · 固定' : ''}`, open);
        const row = grid();
        const edit = (key, value) => change(p => { p.assembly.top_parts[i][key] = value; });
        const fixed = node('input');
        fixed.type = 'checkbox';
        fixed.checked = instance.fixed === true;
        fixed.onchange = () => edit('fixed', fixed.checked);
        row.append(valueField('实例名', instance.alias, value => edit('alias', value)),
          select('零件文件', [['', '请选择已绑定零件'], ...files.map(file => [file, file])], instance.file,
            value => edit('file', value)), field('固定基座', fixed));
        let decoded;
        try { decoded = poseToEuler(instance.pose); }
        catch { item.append(node('p', '已有矩阵格式无效。可在高级 JSON 修正，或重置位姿。', 'action-hint')); }
        if (decoded) {
          for (const [type, labels] of [['position', ['X mm', 'Y mm', 'Z mm']], ['angles', ['Rx °', 'Ry °', 'Rz °']]]) {
            labels.forEach((label, j) => row.append(valueField(label, measure(decoded[type][j]), value => change(p => {
              const current = p.assembly.top_parts[i];
              if (!Number.isFinite(value)) throw new Error('请填写有限的位姿数值。原矩阵已保留。');
              if (type === 'position') {
                if (Math.abs(value) > 100000) throw new Error('单轴平移绝对值最大 100000 mm。');
                current.pose[9 + j] = value / 1000;
              } else {
                decoded.angles[j] = value;
                current.pose = eulerToPose(current.pose.slice(9, 12).map(n => n * 1000), decoded.angles);
              }
            }, false), 'number', 'any', 'input')));
          }
        }
        const actions = node('div', '', 'asm-actions');
        actions.append(button('重置单位姿态', () => edit('pose', identity())),
          button('复制实例', () => change(p => { addInstance(p.assembly, '', p.assembly.top_parts[i]); })),
          button('删除实例', () => change(p => { p.assembly.top_parts.splice(i, 1); })));
        item.append(row, actions);
        group.append(item);
      });
      const actions = node('div', '', 'asm-actions');
      const axisSel = node('select');
      axisSel.setAttribute('aria-label', '自动堆叠排位方向');
      for (const [val, label] of [['z', '沿 +Z 轴堆叠（上下）'], ['y', '沿 +Y 轴排列（前后）'], ['x', '沿 +X 轴排列（左右）']]) {
        const opt = node('option', label);
        opt.value = val;
        axisSel.append(opt);
      }
      axisSel.value = stackAxis;
      axisSel.onchange = () => { stackAxis = axisSel.value; };
      const stackAndMateBtn = button('一键自动堆叠 + 推荐配合', () => change(p => {
        const st = autoStackInstances(p, sources, {axis: stackAxis});
        if (!st.moved) return '至少需要 2 个顶层实例才能自动堆叠排位。';
        const axisLabel = `+${st.axis.toUpperCase()}`;
        const estNote = st.estimated ? `（其中 ${st.estimated} 件缺省按 50×50×20 mm 估算）` : '';
        const m = autoSuggestMates(p, sources, {apply: true});
        return m.added.length
          ? `已沿 ${axisLabel} 轴自动贴合排位 ${st.moved} 个实例${estNote}，并自动推荐 ${m.added.length} 条配合（${m.planar} 条面贴合、${m.concentric} 条同轴心）。`
          : `已沿 ${axisLabel} 轴自动贴合排位 ${st.moved} 个实例${estNote}；未找到新配合，请检查固定状态和参考面。`;
      }));
      stackAndMateBtn.className = 'button primary';
      actions.append(
        button('新增实例', () => change(p => { addInstance(p.assembly, files[0]); })),
        button('按 BOM 数量补齐实例', () => change(p => `已补齐 ${fillInstances(p)} 个顶层实例。`)),
        axisSel,
        button('一键自动堆叠排位', () => change(p => {
          const st = autoStackInstances(p, sources, {axis: stackAxis});
          if (!st.moved) return '至少需要 2 个顶层实例才能自动堆叠排位。';
          const estNote = st.estimated ? `（其中 ${st.estimated} 件缺省按 50×50×20 mm 估算）` : '';
          return `已沿 +${st.axis.toUpperCase()} 轴零间隙自动贴合排位 ${st.moved} 个实例${estNote}。`;
        })),
        stackAndMateBtn,
      );
      group.append(actions);
      return group;
    }
    function mateSection(plan, open) {
      const group = section('3. 设置配合');
      group.append(node('p', '先选实例再点「快捷选用参考面」，会自动按当前位姿换算装配坐标；面对面贴合可勾选反向对齐。', 'action-hint'));
      const aliases = [...components(plan.assembly).ids.keys()];
      (plan.assembly.mates || []).forEach((mate, i) => {
        const item = card('mate-' + i, `配合 ${i + 1} · ${MATES[mate.type] || '待选类型'} · ${mate.a?.component || 'A'} ↔ ${mate.b?.component || 'B'}${mate.flip ? ' · 反向' : ''}`, open);
        const meta = grid();
        function editMateField(edit, redraw = true) { change(p => edit(p.assembly.mates[i]), redraw); }
        meta.append(select('配合类型', Object.entries(MATES), mate.type, value => editMateField(m => {
          m.type = value;
          if (value === 'distance') m.distance_mm ??= 0;
          if (value === 'angle') m.angle_deg ??= 0;
        })));
        if (mate.type === 'distance' || mate.type === 'angle') {
          const key = mate.type === 'distance' ? 'distance_mm' : 'angle_deg';
          meta.append(valueField(mate.type === 'distance' ? '距离 mm' : '角度 °', mate[key],
            value => editMateField(m => { m[key] = value; }, false), 'number', 'any', 'input'));
        }
        const flipBox = node('input');
        flipBox.type = 'checkbox';
        flipBox.checked = mate.flip === true;
        flipBox.onchange = () => editMateField(m => {
          if (flipBox.checked) m.flip = true;
          else delete m.flip;
        });
        meta.append(field('反向对齐 (面对面)', flipBox));
        item.append(meta);
        for (const end of ['a', 'b']) {
          const ref = object(mate[end]) ? mate[end] : {};
          const row = grid();
          const edit = (apply, redraw) => editMateField(m => {
            if (!object(m[end])) m[end] = {};
            apply(m[end]);
          }, redraw);
          const vectorField = (key, j, value) => edit(r => {
            if (!Array.isArray(r[key])) r[key] = key === 'axis' ? [0, 0, 1] : [0, 0, 0];
            r[key][j] = value;
          }, false);
          row.append(select('实例', [['', '请选择'], ...aliases.map(id => [id, id])], ref.component,
            value => edit(r => { r.component = value; })));
          const presets = referenceFacesForComponent(plan, ref.component, sources);
          if (presets.length) {
            row.append(select('快捷选用参考面', [['', '按当前位姿选参考面…'], ...presets.map((f, idx) => [
              String(idx),
              `${f.label} · ${FACES[f.kind] || f.kind} (${f.origin_mm.join(', ')})${f.axis ? ' ' + formatAxisShort(f.axis) : ''}${f.radius_mm ? ' Ø' + cleanNum(f.radius_mm * 2) : ''}`,
            ])], '', value => {
              if (value === '') return;
              const picked = presets[Number(value)];
              if (!picked) return;
              change(p => {
                const m = p.assembly.mates[i];
                if (!object(m[end])) m[end] = {};
                m[end].kind = picked.kind;
                m[end].origin_mm = [...picked.origin_mm];
                if (picked.axis) m[end].axis = [...picked.axis];
                if (picked.radius_mm) m[end].radius_mm = picked.radius_mm;
                else delete m[end].radius_mm;
                const other = m[end === 'a' ? 'b' : 'a'];
                if (m.type === 'coincident' && picked.kind === 'plane' && other?.kind === 'plane' &&
                    Array.isArray(picked.axis) && Array.isArray(other.axis) && !Object.hasOwn(m, 'flip')) {
                  const dot = picked.axis[0] * other.axis[0] + picked.axis[1] * other.axis[1] + picked.axis[2] * other.axis[2];
                  if (dot < -0.5) {
                    m.flip = true;
                    return `已应用「${picked.label}」并自动勾选反向对齐（面对面贴合）。`;
                  }
                }
                return `已按当前位姿填入「${picked.label}」。`;
              });
            }));
          }
          row.append(select('面类型', [['', '请选择'], ...Object.entries(FACES)], ref.kind, value => edit(r => {
            r.kind = value;
            r.origin_mm ??= [0, 0, 0];
            if (value !== 'sphere') r.axis ??= [0, 0, 1];
            if (['cylinder', 'sphere'].includes(value)) r.radius_mm ??= 5;
          })));
          ['X', 'Y', 'Z'].forEach((axis, j) => row.append(valueField('原点 ' + axis + ' mm', ref.origin_mm?.[j],
            value => vectorField('origin_mm', j, value), 'number', 'any', 'input')));
          if (ref.kind !== 'sphere') {
            row.append(select('方向预设', [['', '选择轴向'], ...Object.keys(AXES).map(key => [key, key])], '',
              value => { if (value) edit(r => { r.axis = [...AXES[value]]; }); }));
            ['X', 'Y', 'Z'].forEach((axis, j) => row.append(valueField('方向 ' + axis, ref.axis?.[j],
              value => vectorField('axis', j, value), 'number', 'any', 'input')));
          }
          if (['cylinder', 'sphere'].includes(ref.kind)) row.append(valueField('半径 mm', ref.radius_mm,
            value => edit(r => { r.radius_mm = value; }, false), 'number', 'any', 'input'));
          const side = node('fieldset', '', 'assembly-builder-face');
          side.append(node('legend', '端点 ' + end.toUpperCase()), row);
          item.append(side);
        }
        const actions = node('div', '', 'asm-actions');
        actions.append(button('复制配合', () => change(p => { editMate(p.assembly, 'copy', i); })),
          button('删除配合', () => change(p => { editMate(p.assembly, 'remove', i); })));
        item.append(actions);
        group.append(item);
      });
      const mateActions = node('div', '', 'asm-actions');
      mateActions.append(
        button('新增配合', () => change(p => { editMate(p.assembly, 'add'); })),
        button('一键自动推荐配合', () => change(p => {
          const res = autoSuggestMates(p, sources, {apply: true});
          if (!res.added.length) {
            return '当前位姿下未检测到新的贴合平面或同轴圆柱面（请确认已选用含参考面的零件并摆好接触位姿）。';
          }
          return `已自动推荐 ${res.added.length} 条配合（${res.planar} 条面贴合、${res.concentric} 条同轴心），可直接微调或提交校验。`;
        })),
      );
      group.append(mateActions);
      return group;
    }
    function motionSection(plan, open) {
      const group = section('4. 运动副一键采样（机构运动与干涉核验）');
      const joints = inferMotionJoints(plan, sources);
      const existingPoses = list(plan.assembly.motion_poses);
      if (!joints.length) {
        group.append(node('p', '当前未找到可采样的运动副。要做旋转或滑动干涉核验，请为相应驱动件设置配合。', 'action-hint'));
        if (existingPoses.length) {
          group.append(button(`清空残留的 ${existingPoses.length} 条运动采样`, () => change(p => {
            p.assembly.motion_poses = [];
            return '已清空运动采样。';
          })));
        }
        return group;
      }
      const pickedJoint = joints.find(j => j.driver === motionDraft.driver) || joints[0];
      if (motionDraft.driver !== pickedJoint.driver) {
        motionDraft = {
          driver: pickedJoint.driver,
          motion: pickedJoint.defaultMotion,
          start: 0,
          end: pickedJoint.defaultMotion === 'rotate' ? 360 : 20,
          steps: pickedJoint.defaultMotion === 'rotate' ? 9 : 5,
          origin_mm: [...pickedJoint.origin_mm],
          axis: [...pickedJoint.axis],
        };
      }
      group.append(node('p', `已自动识别运动副：${joints.map(j => `${j.driver}（${j.label}）`).join('；')}。自动换算 SolidWorks 16 项刚体矩阵并逐姿态开启全件干涉核验。`, 'action-hint'));
      const row = grid();
      row.append(
        select('驱动件', joints.map(j => [j.driver, `${j.driver} · ${j.label}`]), motionDraft.driver, value => {
          const j = joints.find(item => item.driver === value) || joints[0];
          motionDraft = {
            driver: j.driver,
            motion: j.defaultMotion,
            start: 0,
            end: j.defaultMotion === 'rotate' ? 360 : 20,
            steps: j.defaultMotion === 'rotate' ? 9 : 5,
            origin_mm: [...j.origin_mm],
            axis: [...j.axis],
          };
          render();
        }),
        select('运动方式', [['rotate', '旋转扫掠 (°)'], ['translate', '直线滑动 (mm)']], motionDraft.motion, value => {
          motionDraft.motion = value;
          motionDraft.start = 0;
          motionDraft.end = value === 'rotate' ? 360 : 20;
          motionDraft.steps = value === 'rotate' ? 9 : 5;
          if (value === 'rotate' && pickedJoint.normal_axis) motionDraft.axis = [...pickedJoint.normal_axis];
          else motionDraft.axis = [...pickedJoint.axis];
          render();
        }),
        valueField(motionDraft.motion === 'rotate' ? '起始角 °' : '起始位移 mm', motionDraft.start,
          v => { if (Number.isFinite(v)) motionDraft.start = v; }, 'number', 'any', 'input'),
        valueField(motionDraft.motion === 'rotate' ? '终止角 °' : '终止位移 mm', motionDraft.end,
          v => { if (Number.isFinite(v)) motionDraft.end = v; }, 'number', 'any', 'input'),
        valueField('采样点数（2–72）', motionDraft.steps,
          v => { if (Number.isFinite(v)) motionDraft.steps = v; }, 'number', '1', 'input'),
      );
      if (motionDraft.motion === 'rotate') {
        ['X', 'Y', 'Z'].forEach((ax, j) => row.append(valueField(`轴心 ${ax} mm`, motionDraft.origin_mm[j],
          v => { if (Number.isFinite(v)) motionDraft.origin_mm[j] = v; }, 'number', 'any', 'input')));
      }
      ['X', 'Y', 'Z'].forEach((ax, j) => row.append(valueField(`轴向 ${ax}`, motionDraft.axis[j],
        v => { if (Number.isFinite(v)) motionDraft.axis[j] = v; }, 'number', 'any', 'input')));
      group.append(row);

      const act = node('div', '', 'asm-actions');
      const genBtn = button('一键生成运动采样', () => change(p => {
        const res = generateMotionPoses(p, {...motionDraft, apply: true});
        return `已为「${res.driver}」生成 ${res.count} 处${res.motion === 'rotate' ? '旋转' : '滑动'}采样（含全姿态干涉核验）。`;
      }));
      genBtn.className = 'button primary';
      act.append(
        genBtn,
        button('按配合重新推导轴线', () => {
          motionDraft = {
            driver: pickedJoint.driver,
            motion: pickedJoint.defaultMotion,
            start: 0,
            end: pickedJoint.defaultMotion === 'rotate' ? 360 : 20,
            steps: pickedJoint.defaultMotion === 'rotate' ? 9 : 5,
            origin_mm: [...pickedJoint.origin_mm],
            axis: [...pickedJoint.axis],
          };
          render();
          tell(`已从当前配合重新推导「${pickedJoint.driver}」的运动轴线（${pickedJoint.label}）。`);
        }),
      );
      if (existingPoses.length) {
        act.append(button(`清空运动采样（当前 ${existingPoses.length} 处）`, () => change(p => {
          p.assembly.motion_poses = [];
          return '已清空全部运动采样。';
        })));
      }
      group.append(act);
      if (existingPoses.length) {
        const preview = card('motion-list', `已生成 ${existingPoses.length} 处采样（${existingPoses[0].label} … ${existingPoses[existingPoses.length - 1].label}）`, open);
        const ul = node('ul', '');
        ul.style.margin = '6px 0 0 18px';
        ul.style.fontSize = '13px';
        existingPoses.forEach(mp => {
          ul.append(node('li', `${mp.label} · 驱动 ${mp.driver} · 干涉核验 ${mp.check_interference !== false ? '开' : '关'}`));
        });
        preview.append(ul);
        group.append(preview);
      }
      return group;
    }
    function advancedSection(assembly) {
      const keys = [['subassemblies', '刚性子装'], ['motion_poses', '运动采样'],
        ['stackup_checks', '尺寸链核验'], ['nominal_thread_overlaps', '名义螺纹重叠']];
      const group = section('高级方案摘要');
      const counts = node('div', '', 'assembly-builder-fields');
      for (const [key, label] of keys) {
        if (!Object.hasOwn(assembly, key)) continue;
        const data = assembly[key];
        counts.append(node('p', label + (Array.isArray(data) ? ` · ${data.length} 项` : ' · 已保留'), 'assembly-builder-card'));
      }
      group.append(counts, node('p', '这些内容可在高级 JSON 中编辑，表单操作会保留原值。', 'action-hint'));
      return group;
    }
    function render() {
      let plan;
      try { plan = store.read(); }
      catch (error) {
        fields.replaceChildren();
        checks.replaceChildren();
        tell(error.message);
        return;
      }
      const open = new Set([...fields.querySelectorAll('details[open]')].map(el => el.dataset.editorCard));
      fields.replaceChildren(sourceSection(plan, open), instanceSection(plan, open), mateSection(plan, open),
        motionSection(plan, open), advancedSection(plan.assembly));
      updateChecks(plan);
      tell('');
    }
    input.oninput = () => { render(); onChange(); };
    return {
      load(value) { input.value = typeof value === 'string' ? value : JSON.stringify(value, null, 2); pane.hidden = false; render(); onChange(); },
      clear() { input.value = ''; pane.hidden = true; fields.replaceChildren(); checks.replaceChildren(); tell(''); onChange(); },
      read: store.read,
      get loaded() { return !pane.hidden; },
      setSources(data) { sources = data; if (!pane.hidden) render(); },
      setSourceLoader(loader) { sourceLoader = loader; },
    };
  }

  const api = {
    eulerToPose, poseToEuler, bindSource, fillInstances, addInstance, editMate, inspectPlan, createStore, mount,
    filterSources, transformReferenceFace, referenceFacesForComponent, autoSuggestMates,
    transformBounds, boundsForComponent, autoStackInstances,
    rodriguesPose, translatePose, inferMotionJoints, generateMotionPoses, checkMateGeometry,
  };
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (typeof window !== 'undefined') window.assemblyBuilder = api;
})();
