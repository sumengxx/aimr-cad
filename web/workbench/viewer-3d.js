/* Zero-CDN Interactive WebGL 3D CAD Viewport, Section Cut, Measurement & Assembly Controller (v4.1.0)
 * Supports:
 *   - Single-part & multi-part OpenCASCADE assemblies with per-part colors & exploded-view slider
 *   - Real-time GPU XYZ Cross-Section Cut Plane with interior wall highlight
 *   - Interactive 3D Vertex-Snap Point-to-Point Measurement (D, ΔX, ΔY, ΔZ in mm)
 *   - Live rotating 3D XYZ Orientation Triad Gizmo & Bounding-Box HUD
 *   - Shaded+Edges, Shaded, Wireframe, X-Ray, Orbit/Pan/Zoom, ISO/Front/Top/Left presets
 * UMD-compatible for both browser workbench and Node UI verification tests.
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.workbenchViewer3D = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  function esc(s) {
    return String(s ?? '').replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  // ---- Pure 4x4 Column-Major Matrix Math (WebGL / OpenGL convention) ----
  function mat4Multiply(a, b) {
    const out = new Float32Array(16);
    for (let c = 0; c < 4; c += 1) {
      for (let r = 0; r < 4; r += 1) {
        out[c * 4 + r] =
          a[0 * 4 + r] * b[c * 4 + 0] +
          a[1 * 4 + r] * b[c * 4 + 1] +
          a[2 * 4 + r] * b[c * 4 + 2] +
          a[3 * 4 + r] * b[c * 4 + 3];
      }
    }
    return out;
  }

  function mat4Perspective(fovRad, aspect, near, far) {
    const f = 1.0 / Math.tan(fovRad * 0.5);
    const nf = 1.0 / (near - far);
    const out = new Float32Array(16);
    out[0] = f / Math.max(aspect, 0.01);
    out[5] = f;
    out[10] = (far + near) * nf;
    out[11] = -1;
    out[14] = 2 * far * near * nf;
    return out;
  }

  function mat4LookAt(eye, target, up) {
    let zx = eye[0] - target[0];
    let zy = eye[1] - target[1];
    let zz = eye[2] - target[2];
    const zl = Math.hypot(zx, zy, zz) || 1;
    zx /= zl; zy /= zl; zz /= zl;

    let xx = up[1] * zz - up[2] * zy;
    let xy = up[2] * zx - up[0] * zz;
    let xz = up[0] * zy - up[1] * zx;
    const xl = Math.hypot(xx, xy, xz) || 1;
    xx /= xl; xy /= xl; xz /= xl;

    const yx = zy * xz - zz * xy;
    const yy = zz * xx - zx * xz;
    const yz = zx * xy - zy * xx;

    const out = new Float32Array(16);
    out[0] = xx; out[4] = xy; out[8] = xz; out[12] = -(xx * eye[0] + xy * eye[1] + xz * eye[2]);
    out[1] = yx; out[5] = yy; out[9] = yz; out[13] = -(yx * eye[0] + yy * eye[1] + yz * eye[2]);
    out[2] = zx; out[6] = zy; out[10] = zz; out[14] = -(zx * eye[0] + zy * eye[1] + zz * eye[2]);
    out[3] = 0;  out[7] = 0;  out[11] = 0;  out[15] = 1;
    return out;
  }

  const VIEW_PRESETS = {
    iso:   { yaw: Math.PI * 0.25, pitch: Math.PI * 0.19, label: '等轴测 ISO' },
    front: { yaw: 0.0,            pitch: 0.0,            label: '前视 Front' },
    top:   { yaw: 0.0,            pitch: Math.PI * 0.495, label: '俯视 Top' },
    left:  { yaw: -Math.PI * 0.5, pitch: 0.0,            label: '左视 Left' },
    right: { yaw: Math.PI * 0.5,  pitch: 0.0,            label: '右视 Right' },
  };

  function computeCameraPose(bounds, camState) {
    const b = Array.isArray(bounds) && bounds.length === 6 ? bounds : [-50, -50, -50, 50, 50, 50];
    const cx = 0.5 * (b[0] + b[3]);
    const cy = 0.5 * (b[1] + b[4]);
    const cz = 0.5 * (b[2] + b[5]);
    const diag = Math.max(10.0, Math.hypot(b[3] - b[0], b[4] - b[1], b[5] - b[2]));
    const dist = diag * 1.65 / Math.max(0.15, camState.zoom || 1.0);
    const yaw = Number(camState.yaw || 0);
    const pitch = Math.max(-1.54, Math.min(1.54, Number(camState.pitch || 0)));
    const cp = Math.cos(pitch);
    const sp = Math.sin(pitch);
    const sy = Math.sin(yaw);
    const cyaw = Math.cos(yaw);
    const tx = cx + (camState.panX || 0) * diag * 0.002;
    const ty = cy + (camState.panY || 0) * diag * 0.002;
    const tz = cz + (camState.panZ || 0) * diag * 0.002;
    const eye = [
      tx + dist * cp * sy,
      ty - dist * cp * cyaw,
      tz + dist * sp,
    ];
    const up = Math.abs(pitch) > 1.50 ? [Math.sin(yaw), -Math.cos(yaw), 0] : [0, 0, 1];
    return { eye, target: [tx, ty, tz], up, diag };
  }

  function projectPoint3D(pt, mvp, width, height) {
    const x = pt[0], y = pt[1], z = pt[2];
    const cx = mvp[0] * x + mvp[4] * y + mvp[8] * z + mvp[12];
    const cy = mvp[1] * x + mvp[5] * y + mvp[9] * z + mvp[13];
    const cz = mvp[2] * x + mvp[6] * y + mvp[10] * z + mvp[14];
    const cw = mvp[3] * x + mvp[7] * y + mvp[11] * z + mvp[15];
    if (Math.abs(cw) < 1e-6) return { x: 0, y: 0, depth: 999, visible: false };
    const ndcX = cx / cw;
    const ndcY = cy / cw;
    const ndcZ = cz / cw;
    return {
      x: (ndcX * 0.5 + 0.5) * width,
      y: (0.5 - ndcY * 0.5) * height,
      depth: ndcZ,
      visible: cw > 0 && ndcZ >= -1.05 && ndcZ <= 1.05,
    };
  }

  function computeMeasurement(p1, p2) {
    if (!Array.isArray(p1) || !Array.isArray(p2) || p1.length < 3 || p2.length < 3) return null;
    const dx = Number(p2[0]) - Number(p1[0]);
    const dy = Number(p2[1]) - Number(p1[1]);
    const dz = Number(p2[2]) - Number(p1[2]);
    const dist = Math.hypot(dx, dy, dz);
    return {
      distance_mm: Number(dist.toFixed(3)),
      dx_mm: Number(Math.abs(dx).toFixed(3)),
      dy_mm: Number(Math.abs(dy).toFixed(3)),
      dz_mm: Number(Math.abs(dz).toFixed(3)),
      p1: [Number(p1[0].toFixed(2)), Number(p1[1].toFixed(2)), Number(p1[2].toFixed(2))],
      p2: [Number(p2[0].toFixed(2)), Number(p2[1].toFixed(2)), Number(p2[2].toFixed(2))],
      midpoint: [
        Number(((p1[0] + p2[0]) * 0.5).toFixed(3)),
        Number(((p1[1] + p2[1]) * 0.5).toFixed(3)),
        Number(((p1[2] + p2[2]) * 0.5).toFixed(3)),
      ],
    };
  }

  function computeClipPlane(bounds, axis, ratio01) {
    const ax = String(axis || 'none').toLowerCase();
    if (!['x', 'y', 'z'].includes(ax)) {
      return { enabled: false, axis: 'none', normal: [0, 0, 1], offset: 1e9, cut_mm: 0 };
    }
    const b = Array.isArray(bounds) && bounds.length === 6 ? bounds : [-50, -50, -50, 50, 50, 50];
    const idx = ax === 'x' ? 0 : (ax === 'y' ? 1 : 2);
    const lo = b[idx];
    const hi = b[idx + 3];
    const r = Math.max(0.01, Math.min(0.99, Number(ratio01 ?? 0.5)));
    const cutVal = lo + (hi - lo) * r;
    const normal = ax === 'x' ? [1, 0, 0] : (ax === 'y' ? [0, 1, 0] : [0, 0, 1]);
    return {
      enabled: true,
      axis: ax,
      normal,
      offset: Number(cutVal.toFixed(3)),
      cut_mm: Number(cutVal.toFixed(2)),
    };
  }

  function computeExplodedOffset(part, factor) {
    const f = Math.max(0, Math.min(1.5, Number(factor || 0)));
    if (f === 0) return [0, 0, 0];
    const v = Array.isArray(part?.explode_vector) && part.explode_vector.length >= 3 ? part.explode_vector : [0, 0, 0];
    return [v[0] * f || 0, v[1] * f || 0, v[2] * f || 0];
  }

  function computeMotionOffset(part, scene, motionFraction) {
    const frac = Math.max(0, Math.min(1, Number(motionFraction || 0)));
    if (!scene || !Array.isArray(scene.motion_joints) || scene.motion_joints.length === 0) {
      return [0, 0, 0];
    }
    const pid = part?.id;
    let dx = 0, dy = 0, dz = 0;
    for (const joint of scene.motion_joints) {
      if (!Array.isArray(joint.parts) || !joint.parts.includes(pid)) continue;
      const minV = Number(joint.min_val || 0);
      const maxV = Number(joint.max_val || 0);
      const val = minV + frac * (maxV - minV);
      const ax = Array.isArray(joint.axis) && joint.axis.length >= 3 ? joint.axis : [0, 0, 1];
      if (String(joint.type || 'prismatic').toLowerCase() === 'prismatic') {
        dx += ax[0] * val;
        dy += ax[1] * val;
        dz += ax[2] * val;
      }
    }
    return [dx, dy, dz];
  }

  const MAT4_IDENTITY = new Float32Array([
    1, 0, 0, 0,
    0, 1, 0, 0,
    0, 0, 1, 0,
    0, 0, 0, 1,
  ]);

  function interpolateMechanismMat4(m0, m1, alpha) {
    if (!Array.isArray(m0) || m0.length < 16) return MAT4_IDENTITY;
    if (!Array.isArray(m1) || m1.length < 16 || alpha <= 1e-6) return new Float32Array(m0);
    if (alpha >= 1.0 - 1e-6) return new Float32Array(m1);
    const out = new Float32Array(16);
    const t = Math.max(0, Math.min(1, Number(alpha)));
    // Linearly blend columns 0,1,2 and orthonormalize (Gram-Schmidt) so rigid body never shears!
    let c0x = m0[0] + (m1[0] - m0[0]) * t;
    let c0y = m0[1] + (m1[1] - m0[1]) * t;
    let c0z = m0[2] + (m1[2] - m0[2]) * t;
    const l0 = Math.hypot(c0x, c0y, c0z) || 1.0;
    c0x /= l0; c0y /= l0; c0z /= l0;

    let c1x = m0[4] + (m1[4] - m0[4]) * t;
    let c1y = m0[5] + (m1[5] - m0[5]) * t;
    let c1z = m0[6] + (m1[6] - m0[6]) * t;
    const dot01 = c0x * c1x + c0y * c1y + c0z * c1z;
    c1x -= dot01 * c0x; c1y -= dot01 * c0y; c1z -= dot01 * c0z;
    const l1 = Math.hypot(c1x, c1y, c1z) || 1.0;
    c1x /= l1; c1y /= l1; c1z /= l1;

    const c2x = c0y * c1z - c0z * c1y;
    const c2y = c0z * c1x - c0x * c1z;
    const c2z = c0x * c1y - c0y * c1x;

    out[0] = c0x; out[1] = c0y; out[2] = c0z; out[3] = 0;
    out[4] = c1x; out[5] = c1y; out[6] = c1z; out[7] = 0;
    out[8] = c2x; out[9] = c2y; out[10] = c2z; out[11] = 0;
    out[12] = m0[12] + (m1[12] - m0[12]) * t;
    out[13] = m0[13] + (m1[13] - m0[13]) * t;
    out[14] = m0[14] + (m1[14] - m0[14]) * t;
    out[15] = 1;
    return out;
  }

  function sampleMechanismStation(scene, motionFraction) {
    const stations = scene?.mechanism_stations;
    if (!Array.isArray(stations) || stations.length === 0) return null;
    if (stations.length === 1) {
      const s = stations[0];
      return {
        s0: s,
        s1: s,
        alpha: 0,
        driverValue: Number(s.driver_value || 0),
        driverUnit: s.driver_unit || scene.driver_unit || 'deg',
        maxPosErrMm: Number(s.max_pos_err_mm || 0),
        converged: s.converged !== false,
        clashCount: Number(s.clash_count || 0),
      };
    }
    const f = Math.max(0, Math.min(1, Number(motionFraction || 0)));
    const scaled = f * (stations.length - 1);
    const i0 = Math.min(stations.length - 2, Math.floor(scaled));
    const i1 = i0 + 1;
    const alpha = scaled - i0;
    const s0 = stations[i0];
    const s1 = stations[i1];
    const nearest = alpha < 0.5 ? s0 : s1;
    return {
      s0,
      s1,
      alpha,
      driverValue: Number(s0.driver_value || 0) + (Number(s1.driver_value || 0) - Number(s0.driver_value || 0)) * alpha,
      driverUnit: nearest.driver_unit || scene.driver_unit || 'deg',
      maxPosErrMm: Math.max(Number(s0.max_pos_err_mm || 0), Number(s1.max_pos_err_mm || 0)),
      converged: Boolean(s0.converged !== false && s1.converged !== false),
      clashCount: Math.max(Number(s0.clash_count || 0), Number(s1.clash_count || 0)),
    };
  }

  function computePartMatrix(part, scene, motionFraction) {
    const sample = sampleMechanismStation(scene, motionFraction);
    if (!sample || !part?.id) return MAT4_IDENTITY;
    const m0 = sample.s0?.poses?.[part.id];
    const m1 = sample.s1?.poses?.[part.id];
    if (!m0) return MAT4_IDENTITY;
    return interpolateMechanismMat4(m0, m1 || m0, sample.alpha);
  }

  function computePartOffset(part, explodeFactor, scene, motionFraction) {
    const ex = computeExplodedOffset(part, explodeFactor);
    const mo = computeMotionOffset(part, scene, motionFraction);
    return [ex[0] + mo[0], ex[1] + mo[1], ex[2] + mo[2]];
  }

  function normalizeSceneData(data) {
    if (!data || typeof data !== 'object') return null;
    if (Array.isArray(data.parts) && data.parts.length > 0) {
      const bounds = data.bounds || data.bounds_mm || [-50, -50, -50, 50, 50, 50];
      return {
        isAssembly: true,
        name: data.assembly_name || 'OpenCASCADE Assembly',
        bounds,
        bbox_mm: data.bbox_mm || [bounds[3] - bounds[0], bounds[4] - bounds[1], bounds[5] - bounds[2]],
        total_mass_kg: data.total_mass_kg,
        triangle_count: data.triangle_count || 0,
        edge_segment_count: data.edge_segment_count || 0,
        interference_free: data.interference_free,
        interference_status: data.interference_status,
        overall_status: data.overall_status,
        motion_status: data.motion_status,
        failed_pairs: data.failed_pairs,
        thread_candidates: data.thread_candidates,
        warnings: data.warnings || [],
        volume_threshold_mm3: data.volume_threshold_mm3,
        interferences: data.interferences || [],
        thread_engagements: data.thread_engagements || [],
        thread_engagement_count: Number(data.thread_engagement_count || (data.thread_engagements || []).length || 0),
        mate_report: Array.isArray(data.mate_report) ? data.mate_report : [],
        motion_joints: Array.isArray(data.motion_joints) ? data.motion_joints : [],
        motion_sweeps: Array.isArray(data.motion_sweeps) ? data.motion_sweeps : [],
        mechanism_mode: Boolean(data.mechanism_mode),
        driver_constraint_id: data.driver_constraint_id || null,
        driver_unit: data.driver_unit || 'deg',
        mechanism_stations: Array.isArray(data.mechanism_stations) ? data.mechanism_stations : [],
        topo_mode: Boolean(data.topo_mode),
        topo_summary: (data.topo_summary && typeof data.topo_summary === 'object') ? data.topo_summary : null,
        clash_overlays: Array.isArray(data.clash_overlays) ? data.clash_overlays : [],
        parts: data.parts.map((p, i) => ({
          id: p.id || `P${i + 1}`,
          name: p.name || `Part ${i + 1}`,
          material: p.material || '',
          mass_kg: p.mass_kg,
          color: Array.isArray(p.color) && p.color.length === 3 ? p.color : [0.54, 0.66, 0.78],
          positions: p.positions || [],
          normals: p.normals || [],
          edges: p.edges || [],
          faces: Array.isArray(p.faces) ? p.faces : [],
          edges_meta: Array.isArray(p.edges_meta) ? p.edges_meta : [],
          bounds: p.bounds || bounds,
          explode_vector: p.explode_vector || [0, 0, 0],
        })),
      };
    }
    const bounds = data.bounds_mm || data.bounds || [-50, -50, -50, 50, 50, 50];
    const faces = Array.isArray(data.faces) ? data.faces : [];
    const edgesMeta = Array.isArray(data.edges_meta) ? data.edges_meta : [];
    return {
      isAssembly: false,
      name: data.part_name || data.source_file || '3D Part',
      bounds,
      bbox_mm: data.bbox_mm || [bounds[3] - bounds[0], bounds[4] - bounds[1], bounds[5] - bounds[2]],
      total_mass_kg: data.mass_kg,
      triangle_count: data.triangle_count || Math.floor((data.positions || []).length / 9),
      edge_segment_count: data.edge_segment_count || Math.floor((data.edges || []).length / 6),
      interference_free: true,
      interferences: [],
      clash_overlays: [],
      faces,
      edges_meta: edgesMeta,
      topology_summary: data.topology_summary || null,
      parts: [{
        id: 'main',
        name: data.part_name || 'Main Solid',
        material: '',
        mass_kg: data.mass_kg,
        color: [0.52, 0.64, 0.77],
        positions: data.positions || [],
        normals: data.normals || [],
        edges: data.edges || [],
        faces,
        edges_meta: edgesMeta,
        bounds,
        explode_vector: [0, 0, 0],
      }],
    };
  }

  function parseAsciiStl(text) {
    const positions = [];
    const normals = [];
    const lines = String(text || '').split(/\r?\n/);
    let curN = [0, 0, 1];
    let minX = Infinity, minY = Infinity, minZ = Infinity;
    let maxX = -Infinity, maxY = -Infinity, maxZ = -Infinity;
    for (const raw of lines) {
      const s = raw.trim();
      if (s.startsWith('facet normal')) {
        const parts = s.split(/\s+/);
        curN = [Number(parts[2]) || 0, Number(parts[3]) || 0, Number(parts[4]) || 1];
      } else if (s.startsWith('vertex')) {
        const parts = s.split(/\s+/);
        const x = Number(parts[1]) || 0;
        const y = Number(parts[2]) || 0;
        const z = Number(parts[3]) || 0;
        positions.push(x, y, z);
        normals.push(curN[0], curN[1], curN[2]);
        if (x < minX) minX = x; if (y < minY) minY = y; if (z < minZ) minZ = z;
        if (x > maxX) maxX = x; if (y > maxY) maxY = y; if (z > maxZ) maxZ = z;
      }
    }
    if (!Number.isFinite(minX)) {
      minX = minY = minZ = 0; maxX = maxY = maxZ = 0;
    }
    return {
      triangle_count: Math.floor(positions.length / 9),
      edge_segment_count: 0,
      bounds_mm: [minX, minY, minZ, maxX, maxY, maxZ],
      bbox_mm: [
        Number((maxX - minX).toFixed(3)),
        Number((maxY - minY).toFixed(3)),
        Number((maxZ - minZ).toFixed(3)),
      ],
      positions,
      normals,
      edges: [],
    };
  }

  function stationProblem(st) {
    if (st?.status === 'INTERFERENCE_DETECTED' || st?.clash_count || st?.clashes?.length) return '干涉';
    if (st?.failed_pairs || st?.failure_details?.length) return '计算失败';
    if (st?.thread_candidates?.length || st?.status === 'REVIEW_REQUIRED') return '待复核';
    if (st?.status !== 'CLEARANCE_OK' || st.failed_pairs !== 0 || st.clash_count !== 0 ||
        !Array.isArray(st.clashes)) return '检查未完成';
    return '';
  }

  function motionReview(data) {
    const joints = data.motion_joints || [], sweeps = data.motion_sweeps || [];
    const details = [];
    let incomplete = joints.length !== sweeps.length, hits = 0, samples = 0;
    for (const joint of joints) {
      const sweep = sweeps.find(s => s.id === joint.id);
      const stations = Array.isArray(sweep?.stations) ? sweep.stations : [];
      if (!stations.length || stations.length !== joint.steps || sweep?.all_clear !== true) incomplete = true;
      stations.forEach((st, i) => {
        samples++;
        if (st?.station !== i) incomplete = true;
        const problem = stationProblem(st);
        if (!problem) return;
        incomplete = true;
        if (problem === '干涉') hits++;
        const position = `${joint.label || joint.id} · ${st?.value ?? '?'} ${joint.unit || ''}`;
        const pairs = [...(st?.clashes || []), ...(st?.failure_details || []), ...(st?.thread_candidates || [])];
        const names = pairs.map(x => `${x.part_a_id} ↔ ${x.part_b_id}${x.volume_mm3 != null ? ' · ' + x.volume_mm3 + ' mm³' : ''}`);
        details.push(`${position} ${problem} ${names.join('、')}`.trim());
      });
    }
    let warning = '';
    if (hits || data.motion_status === 'INTERFERENCE_DETECTED') warning = hits ? `行程干涉 ${hits} 个工位` : '行程干涉';
    else if (data.motion_status === 'NOT_CHECKED') warning = '行程未检查';
    else if (incomplete || (data.motion_status && data.motion_status !== 'CLEARANCE_OK')) warning = '行程检查未完成或待复核';
    return { warning, details, samples };
  }

  function inspectionSummary(data) {
    const count = data.interferences?.length || 0;
    const failed = data.failed_pairs?.length || 0;
    const possible = data.thread_candidates?.length || 0;
    const status = data.interference_status;
    const messages = [];
    if (count) messages.push(`检出 ${count} 处干涉`);
    if (status === 'NOT_CHECKED') messages.push('未执行干涉检查');
    if (status === 'INCOMPLETE' || failed) messages.push(`干涉检查未完成${failed ? '，' + failed + ' 对计算失败' : ''}`);
    if (possible) messages.push(`疑似螺纹配合 ${possible} 处，需复核`);
    if (data.warnings?.length) messages.push(`建模警告 ${data.warnings.length} 项，需复核`);
    const motion = motionReview(data);
    if (motion.warning) messages.push(motion.warning);
    const details = motion.details;
    const mates = (data.mate_report || []).filter(m => m.ok !== true ||
      (['axis_align', 'bolt_circle_align'].includes(m.mate_type) && m.axis_verified !== true));
    if (mates.length) messages.push(`配合待复核 ${mates.length} 项`);
    for (const m of mates) {
      const axis = ['axis_align', 'bolt_circle_align'].includes(m.mate_type);
      const measurement = axis && m.axis_verified !== true ? '未能实测唯一轴线'
        : `位置偏差 ${m.pos_error_mm} mm` + (axis ? ` · 轴线夹角 ${m.angle_error_deg}° · 基准角偏差 ${m.datum_angle_deg}°` : '');
      details.push(`${m.part_id} ↔ ${m.target} · ${measurement}`);
    }
    if (!messages.length && data.overall_status && data.overall_status !== 'CLEARANCE_OK') messages.push('装配综合检查未通过');
    if (!messages.length && data.interference_free === true) {
      if (status === 'CLEARANCE_OK' && Array.isArray(data.failed_pairs) && Array.isArray(data.thread_candidates)) {
        const text = motion.samples ? `✅ 初始姿态零干涉 · 行程独立采样 ${motion.samples} 个工位通过` : '✅ 结构零干涉';
        return { ok: true, text, details };
      }
      messages.push('干涉回执缺少完整检查记录，请重新检查');
    }
    if (!messages.length) messages.push(status === 'REVIEW_REQUIRED' ? '干涉结果待复核' : '无完整干涉结论');
    return { ok: false, text: '⚠️ ' + messages.join(' · '), details };
  }

  function summarizeMesh(mesh) {
    if (!mesh || typeof mesh !== 'object') return '暂无三维网格';
    const bb = Array.isArray(mesh.bbox_mm) ? mesh.bbox_mm.map((v) => Number(v).toFixed(2)).join(' × ') : '-';
    const tris = mesh.triangle_count ?? Math.floor((mesh.positions || []).length / 9);
    const edges = mesh.edge_segment_count ?? Math.floor((mesh.edges || []).length / 6);
    if (mesh.topo_mode && mesh.topo_summary) {
      const ts = mesh.topo_summary;
      const ok = ts.overall_status === 'OPTIMIZED_VERIFIED';
      const stTxt = ok ? '✅ 0/1 二值物理复核通过' : `⚠️ 拓扑告警 (${ts.overall_status || 'UNVERIFIED'})`;
      const massTxt = ts.optimized_mass_kg != null ? ` · 优化后 ${ts.optimized_mass_kg} kg` : '';
      return `3D SIMP 拓扑优化 (${(mesh.parts || []).length} 分区) · ${stTxt} · 包络 ${bb} mm${massTxt} · ${tris} 面`;
    }
    if (Array.isArray(mesh.parts) && mesh.parts.length > 0) {
      const clashTxt = inspectionSummary(mesh).text;
      const thCnt = Number(mesh.thread_engagement_count || (mesh.thread_engagements || []).length || 0);
      const thTxt = thCnt > 0 ? ` · 🔩 螺纹配合 ${thCnt} 处` : '';
      const mass = mesh.total_mass_kg !== undefined ? ` · 总重 ${mesh.total_mass_kg} kg` : '';
      return `装配 (${mesh.parts.length} 件) · ${clashTxt}${thTxt} · 包络 ${bb} mm${mass} · ${tris} 面`;
    }
    const mass = mesh.mass_kg !== undefined && mesh.mass_kg !== null ? ` · 质量 ${mesh.mass_kg} kg` : '';
    return `包络 ${bb} mm${mass} · ${tris} 三角面 · ${edges} 棱边段`;
  }

  function renderAssemblyPartsHtml(scene, selectedPartId) {
    if (!scene || !scene.isAssembly || !scene.parts.length) return '';
    let headerBadge = '';
    if (scene.topo_mode && scene.topo_summary) {
      const ts = scene.topo_summary;
      const ok = ts.overall_status === 'OPTIMIZED_VERIFIED';
      const tone = ok ? 'tone-ok' : 'tone-bad';
      const gainStr = ts.stiffness_efficiency_gain != null ? ` · 比刚度增益 ${ts.stiffness_efficiency_gain}×` : '';
      const dispStr = ts.binary_max_disp_mm != null ? ` · 0/1 实模最大位移 ${ts.binary_max_disp_mm} mm` : '';
      const stateText = ok ? '🦴 3D SIMP 拓扑优化 · 0/1 二值复核通过' : `⚠️ 拓扑优化告警 (${ts.overall_status || 'UNVERIFIED'})`;
      const detailText = `减重 ${ts.mass_reduction_pct ?? '—'}%（${ts.initial_mass_kg ?? '—'} → ${ts.optimized_mass_kg ?? '—'} kg，${ts.material || ''}）${gainStr}${dispStr}`;
      headerBadge = `<span class="case-pill ${tone}">${esc(stateText)}</span> ${esc(detailText)}`;
    } else {
      const summary = inspectionSummary(scene);
      const details = [
        ...(scene.interferences || []).map(x => `${x.part_a_name} ↔ ${x.part_b_name} · ${x.volume_mm3} mm³`),
        ...(scene.failed_pairs || []).map(x => `${x.part_a_id} ↔ ${x.part_b_id} 计算失败`),
        ...(scene.thread_candidates || []).map(x => `${x.part_a_id} ↔ ${x.part_b_id} 待复核`),
        ...summary.details,
        ...(scene.warnings || []),
      ];
      if (scene.volume_threshold_mm3 != null) details.push(`报告体积大于 ${scene.volume_threshold_mm3} mm³ 的重叠`);
      const clashBadge = `<span class="case-pill ${summary.ok ? 'tone-ok' : 'tone-bad'}">${esc(summary.text)}</span> ${esc(details.join('；'))}`;
      const thCnt = Number(scene.thread_engagement_count || (scene.thread_engagements || []).length || 0);
      const threadBadge = thCnt > 0
        ? ` <span class="case-pill" style="background:rgba(2,132,199,0.12);color:#0369a1;border:1px solid rgba(2,132,199,0.35)">🔩 螺纹配合 ${esc(thCnt)} 处（简化几何，未校验牙型）</span>`
        : '';
      headerBadge = `${clashBadge}${threadBadge}`;
    }
    const chips = scene.parts.map((p) => {
      const rgb = `rgb(${Math.round(p.color[0] * 255)},${Math.round(p.color[1] * 255)},${Math.round(p.color[2] * 255)})`;
      const active = selectedPartId === p.id;
      return `<button type="button" class="button" data-occ-part-id="${esc(p.id)}" style="padding:3px 8px;font-size:12px;display:inline-flex;align-items:center;gap:5px;border:${active ? '2px solid #0f6a52' : '1px solid var(--border)'}"><span style="width:10px;height:10px;border-radius:3px;background:${rgb};display:inline-block"></span>${esc(p.name)}${p.mass_kg !== undefined ? ` (${esc(p.mass_kg)}kg)` : ''}</button>`;
    }).join(' ');
    return `<div style="margin-bottom:5px">${headerBadge}</div><div class="row" style="gap:5px;flex-wrap:wrap">${chips}</div>`;
  }

  // ---- Pure WebGL 1.0 + 2D HUD Overlay CAD Viewport ----
  function createViewer3D(canvas, opts = {}) {
    const doc = opts.document || canvas.ownerDocument || (typeof document !== 'undefined' ? document : null);
    const overlayCanvas = opts.overlayCanvas || null;
    const onMeasureChange = opts.onMeasureChange || null;
    const onTopologySelect = opts.onTopologySelect || null;
    const onMotionTick = opts.onMotionTick || null;
    const icad = opts.interactiveCad || (typeof globalThis !== 'undefined' ? globalThis.workbenchInteractiveCad : null);
    const gl = canvas.getContext ? (canvas.getContext('webgl', { antialias: true, preserveDrawingBuffer: true }) || canvas.getContext('experimental-webgl')) : null;
    const ctx2d = !gl && canvas.getContext ? canvas.getContext('2d') : null;
    const hudCtx = overlayCanvas && overlayCanvas.getContext ? overlayCanvas.getContext('2d') : null;

    const cam = {
      yaw: VIEW_PRESETS.iso.yaw,
      pitch: VIEW_PRESETS.iso.pitch,
      zoom: 1.0,
      panX: 0,
      panY: 0,
      panZ: 0,
    };
    let mode = 'shaded_edges';
    let scene = null;
    let rawMesh = null;
    let sectionAxis = 'none';
    let sectionRatio = 0.5;
    let explodeFactor = 0.0;
    let motionFraction = 0.0;
    let selectedPartId = null;
    let measureMode = false;
    let measurePoints = [];
    let pickMode = 'none'; // 'none' | 'face' | 'edge'
    let selectedFace = null; // { face, partId, point_mm }
    let selectedEdges = []; // [{ edge, partId, point_mm }, ...]
    let showClashes = true;
    let isPlaying = false;
    let playRafId = null;
    let playLastTs = 0;
    let lastMvp = null;
    let lastW = 520;
    let lastH = 320;

    let solidProg = null;
    let lineProg = null;
    let gpuParts = [];
    let gpuClashes = [];

    function compileShader(type, src) {
      const sh = gl.createShader(type);
      gl.shaderSource(sh, src);
      gl.compileShader(sh);
      return sh;
    }

    if (gl) {
      const vsSolid = `
        attribute vec3 aPos;
        attribute vec3 aNrm;
        uniform mat4 uMvp;
        uniform mat4 uPartMat4;
        uniform vec3 uPartOffset;
        varying vec3 vNrm;
        varying vec3 vWorldPos;
        void main() {
          vec3 wp = (uPartMat4 * vec4(aPos, 1.0)).xyz + uPartOffset;
          vWorldPos = wp;
          vNrm = normalize((uPartMat4 * vec4(aNrm, 0.0)).xyz);
          gl_Position = uMvp * vec4(wp, 1.0);
        }
      `;
      const fsSolid = `
        precision mediump float;
        varying vec3 vNrm;
        varying vec3 vWorldPos;
        uniform float uAlpha;
        uniform vec3 uBaseColor;
        uniform vec3 uClipNormal;
        uniform float uClipOffset;
        uniform float uClipEnabled;
        void main() {
          if (uClipEnabled > 0.5 && dot(vWorldPos, uClipNormal) > uClipOffset) {
            discard;
          }
          vec3 n = normalize(vNrm);
          if (!gl_FrontFacing) n = -n;
          vec3 l1 = normalize(vec3(0.55, -0.65, 0.85));
          vec3 l2 = normalize(vec3(-0.60, 0.50, -0.35));
          vec3 l3 = normalize(vec3(0.10, 0.80, 0.45));
          float d1 = max(dot(n, l1), 0.0);
          float d2 = max(dot(n, l2), 0.0);
          float d3 = max(dot(n, l3), 0.0);
          vec3 base = gl_FrontFacing ? uBaseColor : vec3(0.86, 0.34, 0.24);
          vec3 col = base * (0.28 + 0.58 * d1 + 0.22 * d2 + 0.16 * d3) + vec3(0.14) * pow(d1, 10.0);
          gl_FragColor = vec4(clamp(col, 0.0, 1.0), uAlpha);
        }
      `;
      solidProg = gl.createProgram();
      gl.attachShader(solidProg, compileShader(gl.VERTEX_SHADER, vsSolid));
      gl.attachShader(solidProg, compileShader(gl.FRAGMENT_SHADER, fsSolid));
      gl.linkProgram(solidProg);

      const vsLine = `
        attribute vec3 aPos;
        uniform mat4 uMvp;
        uniform mat4 uPartMat4;
        uniform vec3 uPartOffset;
        varying vec3 vWorldPos;
        void main() {
          vec3 wp = (uPartMat4 * vec4(aPos, 1.0)).xyz + uPartOffset;
          vWorldPos = wp;
          gl_Position = uMvp * vec4(wp, 1.0);
        }
      `;
      const fsLine = `
        precision mediump float;
        varying vec3 vWorldPos;
        uniform vec4 uColor;
        uniform vec3 uClipNormal;
        uniform float uClipOffset;
        uniform float uClipEnabled;
        void main() {
          if (uClipEnabled > 0.5 && dot(vWorldPos, uClipNormal) > uClipOffset) {
            discard;
          }
          gl_FragColor = uColor;
        }
      `;
      lineProg = gl.createProgram();
      gl.attachShader(lineProg, compileShader(gl.VERTEX_SHADER, vsLine));
      gl.attachShader(lineProg, compileShader(gl.FRAGMENT_SHADER, fsLine));
      gl.linkProgram(lineProg);
    }

    function clearGpuParts() {
      if (gl) {
        for (const gp of [...gpuParts, ...gpuClashes]) {
          if (gp.posBuf) gl.deleteBuffer(gp.posBuf);
          if (gp.nrmBuf) gl.deleteBuffer(gp.nrmBuf);
          if (gp.edgeBuf) gl.deleteBuffer(gp.edgeBuf);
        }
      }
      gpuParts = [];
      gpuClashes = [];
    }

    function activeClashOverlays() {
      if (!showClashes || !scene || !Array.isArray(scene.clash_overlays) || !scene.clash_overlays.length) return [];
      return scene.clash_overlays.filter((co) => {
        if (co.kind !== 'motion_clash' || co.station_fraction == null) return true;
        return Math.abs(Number(co.station_fraction) - motionFraction) <= 0.16;
      });
    }

    function setMesh(data) {
      rawMesh = data;
      scene = normalizeSceneData(data);
      explodeFactor = 0;
      motionFraction = 0;
      sectionAxis = 'none';
      sectionRatio = 0.5;
      selectedPartId = null;
      measurePoints = [];
      selectedFace = null;
      selectedEdges = [];
      showClashes = true;
      setPlaying(false);
      clearGpuParts();

      if (gl && scene) {
        for (const p of scene.parts) {
          const posArr = new Float32Array(p.positions || []);
          const nrmArr = new Float32Array(p.normals || []);
          const edgeArr = new Float32Array(p.edges || []);
          const posBuf = gl.createBuffer();
          const nrmBuf = gl.createBuffer();
          const edgeBuf = gl.createBuffer();
          gl.bindBuffer(gl.ARRAY_BUFFER, posBuf);
          gl.bufferData(gl.ARRAY_BUFFER, posArr, gl.STATIC_DRAW);
          gl.bindBuffer(gl.ARRAY_BUFFER, nrmBuf);
          gl.bufferData(gl.ARRAY_BUFFER, nrmArr, gl.STATIC_DRAW);
          gl.bindBuffer(gl.ARRAY_BUFFER, edgeBuf);
          gl.bufferData(gl.ARRAY_BUFFER, edgeArr, gl.STATIC_DRAW);
          gpuParts.push({
            part: p,
            posBuf,
            nrmBuf,
            edgeBuf,
            triVertCount: Math.floor(posArr.length / 3),
            edgeVertCount: Math.floor(edgeArr.length / 3),
          });
        }
        for (const co of (scene.clash_overlays || [])) {
          const posArr = new Float32Array(co.positions || []);
          const nrmArr = new Float32Array(co.normals || []);
          const edgeArr = new Float32Array(co.edges || []);
          const posBuf = gl.createBuffer();
          const nrmBuf = gl.createBuffer();
          const edgeBuf = gl.createBuffer();
          gl.bindBuffer(gl.ARRAY_BUFFER, posBuf);
          gl.bufferData(gl.ARRAY_BUFFER, posArr, gl.STATIC_DRAW);
          gl.bindBuffer(gl.ARRAY_BUFFER, nrmBuf);
          gl.bufferData(gl.ARRAY_BUFFER, nrmArr, gl.STATIC_DRAW);
          gl.bindBuffer(gl.ARRAY_BUFFER, edgeBuf);
          gl.bufferData(gl.ARRAY_BUFFER, edgeArr, gl.STATIC_DRAW);
          gpuClashes.push({
            clash: co,
            posBuf,
            nrmBuf,
            edgeBuf,
            triVertCount: Math.floor(posArr.length / 3),
            edgeVertCount: Math.floor(edgeArr.length / 3),
          });
        }
      }
      if (typeof onMeasureChange === 'function') onMeasureChange(null, []);
      if (typeof onTopologySelect === 'function') onTopologySelect({ face: null, edges: [] });
      setView('iso');
    }

    function setView(presetName) {
      const pr = VIEW_PRESETS[presetName] || VIEW_PRESETS.iso;
      cam.yaw = pr.yaw;
      cam.pitch = pr.pitch;
      cam.zoom = 1.0;
      cam.panX = 0; cam.panY = 0; cam.panZ = 0;
      render();
    }

    function setMode(nextMode) {
      mode = nextMode || 'shaded_edges';
      render();
    }

    function setSection(axis, ratio) {
      sectionAxis = String(axis || 'none').toLowerCase();
      if (ratio !== undefined && ratio !== null) {
        sectionRatio = Math.max(0.01, Math.min(0.99, Number(ratio)));
      }
      render();
      return scene ? computeClipPlane(scene.bounds, sectionAxis, sectionRatio) : null;
    }

    function setExplode(factor) {
      explodeFactor = Math.max(0, Math.min(1.5, Number(factor || 0)));
      render();
    }

    function setMotion(fraction) {
      motionFraction = Math.max(0, Math.min(1.0, Number(fraction || 0)));
      render();
      return motionFraction;
    }

    function _playFrame(ts) {
      if (!isPlaying) return;
      const dt = playLastTs ? Math.min(0.08, Math.max(0.005, (ts - playLastTs) / 1000.0)) : 0.016;
      playLastTs = ts;
      motionFraction = (motionFraction + dt * 0.22) % 1.0;
      render();
      if (typeof onMotionTick === 'function') onMotionTick(motionFraction, scene);
      if (typeof requestAnimationFrame === 'function') {
        playRafId = requestAnimationFrame(_playFrame);
      }
    }

    function setPlaying(on) {
      const next = Boolean(on);
      if (!next) {
        isPlaying = false;
        if (playRafId !== null && typeof cancelAnimationFrame === 'function') {
          cancelAnimationFrame(playRafId);
        }
        playRafId = null;
        playLastTs = 0;
        return false;
      }
      if (!scene || !(scene.mechanism_stations?.length > 1 || scene.motion_joints?.length > 0)) {
        isPlaying = false;
        return false;
      }
      isPlaying = true;
      playLastTs = 0;
      if (typeof requestAnimationFrame === 'function') {
        playRafId = requestAnimationFrame(_playFrame);
      }
      return true;
    }

    function selectPart(partId) {
      selectedPartId = selectedPartId === partId ? null : (partId || null);
      render();
      return selectedPartId;
    }

    function setMeasureMode(on) {
      measureMode = Boolean(on);
      if (measureMode) {
        pickMode = 'none';
      } else {
        measurePoints = [];
        if (typeof onMeasureChange === 'function') onMeasureChange(null, []);
      }
      render();
      return measureMode;
    }

    function setPickMode(nextMode) {
      const m = ['face', 'edge'].includes(String(nextMode || '').toLowerCase()) ? String(nextMode).toLowerCase() : 'none';
      pickMode = m;
      if (pickMode !== 'none') {
        measureMode = false;
        measurePoints = [];
        if (typeof onMeasureChange === 'function') onMeasureChange(null, []);
      }
      if (canvas?.style) {
        canvas.style.cursor = pickMode !== 'none' ? 'crosshair' : 'grab';
      }
      render();
      return pickMode;
    }

    function clearTopologySelection() {
      selectedFace = null;
      selectedEdges = [];
      if (typeof onTopologySelect === 'function') onTopologySelect({ face: null, edges: [] });
      render();
    }

    function getTopologySelection() {
      return {
        face: selectedFace,
        edges: selectedEdges.map((item) => item.edge),
        edgeHits: selectedEdges.slice(),
      };
    }

    function pickTopologyAtCanvasXY(canvasX, canvasY, pickOpts = {}) {
      if (!scene || !lastMvp || !icad) return null;
      const modeNow = pickOpts.mode || pickMode;
      if (modeNow !== 'face' && modeNow !== 'edge') return null;
      const clip = computeClipPlane(scene.bounds, sectionAxis, sectionRatio);
      const getOff = (p) => computePartOffset(p, explodeFactor, scene, motionFraction);

      if (modeNow === 'face') {
        const ray = icad.unprojectCanvasRay(canvasX, canvasY, lastW, lastH, lastMvp);
        const hit = icad.pickTopologyFace(scene, ray, clip, getOff);
        if (!hit) return null;
        selectedFace = hit;
        selectedEdges = [];
        const sel = getTopologySelection();
        if (typeof onTopologySelect === 'function') onTopologySelect(sel);
        render();
        return hit;
      }

      const hit = icad.pickTopologyEdge(scene, canvasX, canvasY, lastW, lastH, lastMvp, clip, projectPoint3D, getOff, 16);
      if (!hit) return null;
      selectedFace = null;
      const eid = hit.edge.edge_id;
      if (pickOpts.multi) {
        const exists = selectedEdges.findIndex((x) => x.edge.edge_id === eid);
        if (exists >= 0) selectedEdges.splice(exists, 1);
        else selectedEdges.push(hit);
      } else {
        selectedEdges = [hit];
      }
      const sel = getTopologySelection();
      if (typeof onTopologySelect === 'function') onTopologySelect(sel);
      render();
      return hit;
    }

    function clearMeasurement() {
      measurePoints = [];
      if (typeof onMeasureChange === 'function') onMeasureChange(null, []);
      render();
    }

    function pickPointAtCanvasXY(canvasX, canvasY) {
      if (!scene || !lastMvp) return null;
      const clip = computeClipPlane(scene.bounds, sectionAxis, sectionRatio);
      let bestPt = null;
      let bestScore = Infinity;
      const maxPx = 22.0;

      for (const part of scene.parts) {
        const off = computePartOffset(part, explodeFactor, scene, motionFraction);
        const srcArr = (part.edges && part.edges.length >= 6) ? part.edges : (part.positions || []);
        const stride = srcArr.length > 9000 ? Math.max(3, Math.floor(srcArr.length / 9000) * 3) : 3;
        for (let i = 0; i + 2 < srcArr.length; i += stride) {
          const wx = srcArr[i] + off[0];
          const wy = srcArr[i + 1] + off[1];
          const wz = srcArr[i + 2] + off[2];
          if (clip.enabled && (wx * clip.normal[0] + wy * clip.normal[1] + wz * clip.normal[2]) > clip.offset + 0.05) {
            continue;
          }
          const pr = projectPoint3D([wx, wy, wz], lastMvp, lastW, lastH);
          if (!pr.visible) continue;
          const distPx = Math.hypot(pr.x - canvasX, pr.y - canvasY);
          if (distPx <= maxPx) {
            const score = distPx + (pr.depth + 1.0) * 3.0;
            if (score < bestScore) {
              bestScore = score;
              bestPt = [wx, wy, wz];
            }
          }
        }
      }
      if (!bestPt) return null;
      if (measurePoints.length >= 2) measurePoints = [bestPt];
      else measurePoints.push(bestPt);
      const meas = measurePoints.length === 2 ? computeMeasurement(measurePoints[0], measurePoints[1]) : null;
      if (typeof onMeasureChange === 'function') onMeasureChange(meas, measurePoints.slice());
      render();
      return { point: bestPt, measurement: meas };
    }

    function drawOverlayHud(ctx, w, h, mvp, viewMat) {
      if (!ctx) return;
      ctx.clearRect(0, 0, w, h);

      // 1. Live Rotating 3D XYZ Triad Gizmo (bottom-left)
      const ox = 42, oy = h - 42, len = 26;
      const axes = [
        { label: 'X', vec: [1, 0, 0], color: '#ef4444' },
        { label: 'Y', vec: [0, 1, 0], color: '#10b981' },
        { label: 'Z', vec: [0, 0, 1], color: '#3b82f6' },
      ];
      ctx.save();
      ctx.beginPath();
      ctx.arc(ox, oy, 33, 0, Math.PI * 2);
      ctx.fillStyle = 'rgba(255,255,255,0.78)';
      ctx.fill();
      ctx.strokeStyle = 'rgba(148,163,184,0.6)';
      ctx.lineWidth = 1;
      ctx.stroke();

      if (viewMat) {
        const projAxes = axes.map((a) => {
          const sx = viewMat[0] * a.vec[0] + viewMat[4] * a.vec[1] + viewMat[8] * a.vec[2];
          const sy = viewMat[1] * a.vec[0] + viewMat[5] * a.vec[1] + viewMat[9] * a.vec[2];
          const sz = viewMat[2] * a.vec[0] + viewMat[6] * a.vec[1] + viewMat[10] * a.vec[2];
          return { ...a, ex: ox + sx * len, ey: oy - sy * len, z: sz };
        }).sort((a, b) => a.z - b.z);
        ctx.font = 'bold 11px sans-serif';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        for (const a of projAxes) {
          ctx.strokeStyle = a.color;
          ctx.lineWidth = 2.2;
          ctx.beginPath();
          ctx.moveTo(ox, oy);
          ctx.lineTo(a.ex, a.ey);
          ctx.stroke();
          ctx.fillStyle = a.color;
          ctx.fillText(a.label, ox + (a.ex - ox) * 1.24, oy + (a.ey - oy) * 1.24);
        }
      }
      ctx.restore();

      // 2. Measurement pins & distance callout
      if (mvp && measurePoints.length > 0) {
        const pts2d = measurePoints.map((p) => projectPoint3D(p, mvp, w, h));
        ctx.save();
        if (pts2d.length === 2) {
          ctx.strokeStyle = '#059669';
          ctx.lineWidth = 2.2;
          ctx.setLineDash([5, 3]);
          ctx.beginPath();
          ctx.moveTo(pts2d[0].x, pts2d[0].y);
          ctx.lineTo(pts2d[1].x, pts2d[1].y);
          ctx.stroke();
          ctx.setLineDash([]);
          const meas = computeMeasurement(measurePoints[0], measurePoints[1]);
          if (meas) {
            const mx = 0.5 * (pts2d[0].x + pts2d[1].x);
            const my = 0.5 * (pts2d[0].y + pts2d[1].y) - 14;
            const txt = `D = ${meas.distance_mm.toFixed(2)} mm`;
            ctx.font = 'bold 12px monospace';
            const tw = ctx.measureText(txt).width + 12;
            ctx.fillStyle = 'rgba(15, 23, 42, 0.88)';
            ctx.fillRect(mx - tw * 0.5, my - 10, tw, 20);
            ctx.fillStyle = '#34d399';
            ctx.textAlign = 'center';
            ctx.textBaseline = 'middle';
            ctx.fillText(txt, mx, my);
          }
        }
        pts2d.forEach((p, idx) => {
          ctx.fillStyle = idx === 0 ? '#10b981' : '#0284c7';
          ctx.strokeStyle = '#ffffff';
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.arc(p.x, p.y, 5, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
        });
        ctx.restore();
      }

      // 3. P1 Assembly Clash Highlight HUD Badge (top-left)
      const activeClashes = activeClashOverlays();
      if (activeClashes.length > 0 && explodeFactor < 0.02) {
        ctx.save();
        const totVol = activeClashes.reduce((s, c) => s + Number(c.volume_mm3 || 0), 0);
        const badge = `🔴 干涉区 3D 高亮: ${activeClashes.length} 处 (${totVol.toFixed(1)} mm³)`;
        ctx.font = 'bold 12px sans-serif';
        const bw = ctx.measureText(badge).width + 16;
        ctx.fillStyle = 'rgba(185, 28, 28, 0.90)';
        ctx.fillRect(10, 10, bw, 24);
        ctx.fillStyle = '#ffffff';
        ctx.textAlign = 'left';
        ctx.textBaseline = 'middle';
        ctx.fillText(badge, 18, 22);
        ctx.restore();
      }

      // 4. B3 Interactive Face / Edge Pick HUD Badge & Pin
      if (mvp && (selectedFace || selectedEdges.length > 0)) {
        ctx.save();
        const badgeText = selectedFace
          ? `🎯 ${icad ? icad.describePickedFace(selectedFace.face) : selectedFace.face.face_id}`
          : `✏️ ${icad ? icad.describePickedEdges(selectedEdges.map((x) => x.edge)) : `${selectedEdges.length} edges`}`;
        ctx.font = 'bold 12px sans-serif';
        const bw = ctx.measureText(badgeText).width + 16;
        const yOff = (activeClashes.length > 0 && explodeFactor < 0.02) ? 40 : 10;
        ctx.fillStyle = selectedFace ? 'rgba(3, 105, 161, 0.92)' : 'rgba(194, 65, 12, 0.92)';
        ctx.fillRect(10, yOff, bw, 24);
        ctx.fillStyle = '#ffffff';
        ctx.textAlign = 'left';
        ctx.textBaseline = 'middle';
        ctx.fillText(badgeText, 18, yOff + 12);

        const pins = selectedFace ? [selectedFace.point_mm] : selectedEdges.map((x) => x.point_mm);
        for (const pt3 of pins) {
          if (!Array.isArray(pt3) || pt3.length < 3) continue;
          const p2 = projectPoint3D(pt3, mvp, w, h);
          if (!p2.visible) continue;
          ctx.fillStyle = selectedFace ? '#0ea5e9' : '#f97316';
          ctx.strokeStyle = '#ffffff';
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.arc(p2.x, p2.y, 5, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
        }
        ctx.restore();
      }
    }

    function render() {
      const w = canvas.clientWidth || canvas.width || 640;
      const h = canvas.clientHeight || canvas.height || 380;
      lastW = w;
      lastH = h;
      if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w;
        canvas.height = h;
      }
      if (overlayCanvas && (overlayCanvas.width !== w || overlayCanvas.height !== h)) {
        overlayCanvas.width = w;
        overlayCanvas.height = h;
      }

      const animeSky = doc?.documentElement?.dataset?.theme === 'anime_sky';
      if (!gl) {
        if (ctx2d) {
          ctx2d.fillStyle = animeSky ? '#eaf4fe' : '#eef2f7';
          ctx2d.fillRect(0, 0, w, h);
          ctx2d.fillStyle = '#334155';
          ctx2d.font = '13px sans-serif';
          ctx2d.fillText(rawMesh ? summarizeMesh(rawMesh) : 'WebGL 不可用，请下载 STEP/STL 查看', 16, 28);
        }
        return;
      }

      gl.viewport(0, 0, w, h);
      if (animeSky) gl.clearColor(0.918, 0.958, 0.996, 1.0);
      else gl.clearColor(0.935, 0.952, 0.975, 1.0);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      if (!scene || gpuParts.length === 0) {
        drawOverlayHud(hudCtx, w, h, null, null);
        return;
      }

      const pose = computeCameraPose(scene.bounds, cam);
      const proj = mat4Perspective(Math.PI * 0.24, w / Math.max(h, 1), pose.diag * 0.01, pose.diag * 25.0);
      const view = mat4LookAt(pose.eye, pose.target, pose.up);
      const mvp = mat4Multiply(proj, view);
      lastMvp = mvp;

      const clip = computeClipPlane(scene.bounds, sectionAxis, sectionRatio);
      gl.enable(gl.DEPTH_TEST);

      // 1. Shaded multi-part / single-part solid pass
      if (mode !== 'wireframe') {
        gl.useProgram(solidProg);
        gl.uniformMatrix4fv(gl.getUniformLocation(solidProg, 'uMvp'), false, mvp);
        gl.uniform3f(gl.getUniformLocation(solidProg, 'uClipNormal'), clip.normal[0], clip.normal[1], clip.normal[2]);
        gl.uniform1f(gl.getUniformLocation(solidProg, 'uClipOffset'), clip.offset);
        gl.uniform1f(gl.getUniformLocation(solidProg, 'uClipEnabled'), clip.enabled ? 1.0 : 0.0);
        gl.enable(gl.POLYGON_OFFSET_FILL);
        gl.polygonOffset(1.0, 1.0);

        const aPos = gl.getAttribLocation(solidProg, 'aPos');
        const aNrm = gl.getAttribLocation(solidProg, 'aNrm');

        for (const gp of gpuParts) {
          if (gp.triVertCount === 0) continue;
          const off = computePartOffset(gp.part, explodeFactor, scene, motionFraction);
          const isDimmed = selectedPartId && selectedPartId !== gp.part.id;
          const isSelected = selectedPartId && selectedPartId === gp.part.id;
          const alpha = mode === 'xray' ? 0.34 : (isDimmed ? 0.28 : 1.0);
          if (alpha < 0.99) {
            gl.enable(gl.BLEND);
            gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
            gl.depthMask(false);
          } else {
            gl.disable(gl.BLEND);
            gl.depthMask(true);
          }
          const c = gp.part.color || [0.52, 0.64, 0.77];
          const boost = isSelected ? 1.18 : 1.0;
          const pMat = computePartMatrix(gp.part, scene, motionFraction);
          gl.uniformMatrix4fv(gl.getUniformLocation(solidProg, 'uPartMat4'), false, pMat);
          gl.uniform3f(gl.getUniformLocation(solidProg, 'uPartOffset'), off[0], off[1], off[2]);
          gl.uniform3f(gl.getUniformLocation(solidProg, 'uBaseColor'), Math.min(1, c[0] * boost), Math.min(1, c[1] * boost), Math.min(1, c[2] * boost));
          gl.uniform1f(gl.getUniformLocation(solidProg, 'uAlpha'), alpha);

          gl.bindBuffer(gl.ARRAY_BUFFER, gp.posBuf);
          gl.enableVertexAttribArray(aPos);
          gl.vertexAttribPointer(aPos, 3, gl.FLOAT, false, 0, 0);

          gl.bindBuffer(gl.ARRAY_BUFFER, gp.nrmBuf);
          gl.enableVertexAttribArray(aNrm);
          gl.vertexAttribPointer(aNrm, 3, gl.FLOAT, false, 0, 0);

          gl.drawArrays(gl.TRIANGLES, 0, gp.triVertCount);
        }
        gl.disable(gl.POLYGON_OFFSET_FILL);
        gl.depthMask(true);
        gl.disable(gl.BLEND);
      }

      // 2. Crisp B-rep CAD Edge Wireframe overlay
      if (mode === 'shaded_edges' || mode === 'wireframe' || mode === 'xray') {
        gl.useProgram(lineProg);
        gl.uniformMatrix4fv(gl.getUniformLocation(lineProg, 'uMvp'), false, mvp);
        gl.uniform3f(gl.getUniformLocation(lineProg, 'uClipNormal'), clip.normal[0], clip.normal[1], clip.normal[2]);
        gl.uniform1f(gl.getUniformLocation(lineProg, 'uClipOffset'), clip.offset);
        gl.uniform1f(gl.getUniformLocation(lineProg, 'uClipEnabled'), clip.enabled ? 1.0 : 0.0);
        const aPos = gl.getAttribLocation(lineProg, 'aPos');

        for (const gp of gpuParts) {
          if (gp.edgeVertCount === 0) continue;
          const off = computePartOffset(gp.part, explodeFactor, scene, motionFraction);
          const isSelected = selectedPartId && selectedPartId === gp.part.id;
          const pMat = computePartMatrix(gp.part, scene, motionFraction);
          gl.uniformMatrix4fv(gl.getUniformLocation(lineProg, 'uPartMat4'), false, pMat);
          gl.uniform3f(gl.getUniformLocation(lineProg, 'uPartOffset'), off[0], off[1], off[2]);
          gl.uniform4f(
            gl.getUniformLocation(lineProg, 'uColor'),
            isSelected ? 0.04 : 0.08,
            isSelected ? 0.52 : 0.12,
            isSelected ? 0.36 : 0.20,
            1.0,
          );
          gl.bindBuffer(gl.ARRAY_BUFFER, gp.edgeBuf);
          gl.enableVertexAttribArray(aPos);
          gl.vertexAttribPointer(aPos, 3, gl.FLOAT, false, 0, 0);
          gl.drawArrays(gl.LINES, 0, gp.edgeVertCount);
        }
      }

      // 3. P1 Assembly Clash Intersection Volume Crimson Highlight (translucent red solid + always-on-top wireframe)
      if (showClashes && gpuClashes.length > 0 && explodeFactor < 0.02) {
        const activeIds = new Set(activeClashOverlays().map((c) => c.id));
        const visibleClashes = gpuClashes.filter((gc) => activeIds.has(gc.clash.id));
        if (visibleClashes.length > 0) {
          gl.useProgram(solidProg);
          gl.uniformMatrix4fv(gl.getUniformLocation(solidProg, 'uMvp'), false, mvp);
          gl.uniform3f(gl.getUniformLocation(solidProg, 'uClipNormal'), clip.normal[0], clip.normal[1], clip.normal[2]);
          gl.uniform1f(gl.getUniformLocation(solidProg, 'uClipOffset'), clip.offset);
          gl.uniform1f(gl.getUniformLocation(solidProg, 'uClipEnabled'), clip.enabled ? 1.0 : 0.0);
          gl.enable(gl.BLEND);
          gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
          gl.disable(gl.DEPTH_TEST);
          const aPosS = gl.getAttribLocation(solidProg, 'aPos');
          const aNrmS = gl.getAttribLocation(solidProg, 'aNrm');
          for (const gc of visibleClashes) {
            if (gc.triVertCount === 0) continue;
            gl.uniformMatrix4fv(gl.getUniformLocation(solidProg, 'uPartMat4'), false, MAT4_IDENTITY);
            gl.uniform3f(gl.getUniformLocation(solidProg, 'uPartOffset'), 0, 0, 0);
            gl.uniform3f(gl.getUniformLocation(solidProg, 'uBaseColor'), 0.96, 0.12, 0.14);
            gl.uniform1f(gl.getUniformLocation(solidProg, 'uAlpha'), 0.68);
            gl.bindBuffer(gl.ARRAY_BUFFER, gc.posBuf);
            gl.enableVertexAttribArray(aPosS);
            gl.vertexAttribPointer(aPosS, 3, gl.FLOAT, false, 0, 0);
            gl.bindBuffer(gl.ARRAY_BUFFER, gc.nrmBuf);
            gl.enableVertexAttribArray(aNrmS);
            gl.vertexAttribPointer(aNrmS, 3, gl.FLOAT, false, 0, 0);
            gl.drawArrays(gl.TRIANGLES, 0, gc.triVertCount);
          }
          gl.useProgram(lineProg);
          gl.uniformMatrix4fv(gl.getUniformLocation(lineProg, 'uMvp'), false, mvp);
          gl.uniform3f(gl.getUniformLocation(lineProg, 'uClipNormal'), clip.normal[0], clip.normal[1], clip.normal[2]);
          gl.uniform1f(gl.getUniformLocation(lineProg, 'uClipOffset'), clip.offset);
          gl.uniform1f(gl.getUniformLocation(lineProg, 'uClipEnabled'), clip.enabled ? 1.0 : 0.0);
          const aPosL = gl.getAttribLocation(lineProg, 'aPos');
          for (const gc of visibleClashes) {
            if (gc.edgeVertCount === 0) continue;
            gl.uniformMatrix4fv(gl.getUniformLocation(lineProg, 'uPartMat4'), false, MAT4_IDENTITY);
            gl.uniform3f(gl.getUniformLocation(lineProg, 'uPartOffset'), 0, 0, 0);
            gl.uniform4f(gl.getUniformLocation(lineProg, 'uColor'), 1.0, 0.10, 0.12, 0.98);
            gl.bindBuffer(gl.ARRAY_BUFFER, gc.edgeBuf);
            gl.enableVertexAttribArray(aPosL);
            gl.vertexAttribPointer(aPosL, 3, gl.FLOAT, false, 0, 0);
            gl.drawArrays(gl.LINES, 0, gc.edgeVertCount);
          }
          gl.enable(gl.DEPTH_TEST);
          gl.disable(gl.BLEND);
        }
      }

      // 4. B3 Picked B-rep Face / Edge Glowing Highlight Pass (zero extra GPU buffers!)
      if (selectedFace && selectedFace.face && selectedFace.face.tri_count > 0) {
        const gp = gpuParts.find((g) => g.part.id === selectedFace.partId) || gpuParts[0];
        if (gp && gp.triVertCount > 0) {
          const off = computePartOffset(gp.part, explodeFactor, scene, motionFraction);
          gl.useProgram(solidProg);
          gl.uniformMatrix4fv(gl.getUniformLocation(solidProg, 'uMvp'), false, mvp);
          gl.uniform3f(gl.getUniformLocation(solidProg, 'uClipNormal'), clip.normal[0], clip.normal[1], clip.normal[2]);
          gl.uniform1f(gl.getUniformLocation(solidProg, 'uClipOffset'), clip.offset);
          gl.uniform1f(gl.getUniformLocation(solidProg, 'uClipEnabled'), clip.enabled ? 1.0 : 0.0);
          gl.uniformMatrix4fv(gl.getUniformLocation(solidProg, 'uPartMat4'), false, computePartMatrix(gp.part, scene, motionFraction));
          gl.uniform3f(gl.getUniformLocation(solidProg, 'uPartOffset'), off[0], off[1], off[2]);
          gl.uniform3f(gl.getUniformLocation(solidProg, 'uBaseColor'), 0.05, 0.72, 0.98);
          gl.uniform1f(gl.getUniformLocation(solidProg, 'uAlpha'), 0.78);
          gl.enable(gl.BLEND);
          gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
          gl.enable(gl.POLYGON_OFFSET_FILL);
          gl.polygonOffset(-2.0, -2.0);
          const aPosH = gl.getAttribLocation(solidProg, 'aPos');
          const aNrmH = gl.getAttribLocation(solidProg, 'aNrm');
          gl.bindBuffer(gl.ARRAY_BUFFER, gp.posBuf);
          gl.enableVertexAttribArray(aPosH);
          gl.vertexAttribPointer(aPosH, 3, gl.FLOAT, false, 0, 0);
          gl.bindBuffer(gl.ARRAY_BUFFER, gp.nrmBuf);
          gl.enableVertexAttribArray(aNrmH);
          gl.vertexAttribPointer(aNrmH, 3, gl.FLOAT, false, 0, 0);
          gl.drawArrays(gl.TRIANGLES, selectedFace.face.tri_start * 3, selectedFace.face.tri_count * 3);
          gl.disable(gl.POLYGON_OFFSET_FILL);
          gl.disable(gl.BLEND);
        }
      }
      if (selectedEdges.length > 0) {
        gl.useProgram(lineProg);
        gl.uniformMatrix4fv(gl.getUniformLocation(lineProg, 'uMvp'), false, mvp);
        gl.uniform3f(gl.getUniformLocation(lineProg, 'uClipNormal'), clip.normal[0], clip.normal[1], clip.normal[2]);
        gl.uniform1f(gl.getUniformLocation(lineProg, 'uClipOffset'), clip.offset);
        gl.uniform1f(gl.getUniformLocation(lineProg, 'uClipEnabled'), clip.enabled ? 1.0 : 0.0);
        gl.disable(gl.DEPTH_TEST);
        const aPosE = gl.getAttribLocation(lineProg, 'aPos');
        for (const item of selectedEdges) {
          if (!item?.edge || item.edge.seg_count <= 0) continue;
          const gp = gpuParts.find((g) => g.part.id === item.partId) || gpuParts[0];
          if (!gp || gp.edgeVertCount === 0) continue;
          const off = computePartOffset(gp.part, explodeFactor, scene, motionFraction);
          gl.uniformMatrix4fv(gl.getUniformLocation(lineProg, 'uPartMat4'), false, computePartMatrix(gp.part, scene, motionFraction));
          gl.uniform3f(gl.getUniformLocation(lineProg, 'uPartOffset'), off[0], off[1], off[2]);
          gl.uniform4f(gl.getUniformLocation(lineProg, 'uColor'), 0.98, 0.45, 0.08, 1.0);
          gl.bindBuffer(gl.ARRAY_BUFFER, gp.edgeBuf);
          gl.enableVertexAttribArray(aPosE);
          gl.vertexAttribPointer(aPosE, 3, gl.FLOAT, false, 0, 0);
          gl.drawArrays(gl.LINES, item.edge.seg_start * 2, item.edge.seg_count * 2);
        }
        gl.enable(gl.DEPTH_TEST);
      }

      drawOverlayHud(hudCtx, w, h, mvp, view);
    }

    function setShowClashes(on) {
      showClashes = Boolean(on);
      render();
      return showClashes;
    }

    function exportScreenshotDataUrl(scaleFactor = 2) {
      render();
      if (!doc || typeof doc.createElement !== 'function') {
        return typeof canvas.toDataURL === 'function' ? canvas.toDataURL('image/png') : '';
      }
      const sc = Math.max(1, Math.min(3, Number(scaleFactor || 2)));
      const w = canvas.width || lastW || 640;
      const h = canvas.height || lastH || 380;
      const out = doc.createElement('canvas');
      out.width = Math.round(w * sc);
      out.height = Math.round(h * sc);
      const octx = out.getContext ? out.getContext('2d') : null;
      if (!octx) {
        return typeof canvas.toDataURL === 'function' ? canvas.toDataURL('image/png') : '';
      }
      const animeSky = doc?.documentElement?.dataset?.theme === 'anime_sky';
      octx.fillStyle = animeSky ? '#eaf4fe' : '#eef2f7';
      octx.fillRect(0, 0, out.width, out.height);
      octx.drawImage(canvas, 0, 0, out.width, out.height);
      if (overlayCanvas) {
        octx.drawImage(overlayCanvas, 0, 0, out.width, out.height);
      }
      return typeof out.toDataURL === 'function' ? out.toDataURL('image/png') : '';
    }

    // Mouse orbit / pan / zoom & click-to-measure bindings
    let dragMode = null;
    let downX = 0;
    let downY = 0;
    let lastX = 0;
    let lastY = 0;
    let movedDist = 0;
    canvas.addEventListener?.('contextmenu', (e) => e.preventDefault());
    canvas.addEventListener?.('mousedown', (e) => {
      dragMode = (e.button === 2 || e.shiftKey) ? 'pan' : 'orbit';
      downX = lastX = e.clientX;
      downY = lastY = e.clientY;
      movedDist = 0;
    });
    const onMove = (e) => {
      if (!dragMode) return;
      const dx = e.clientX - lastX;
      const dy = e.clientY - lastY;
      movedDist += Math.hypot(dx, dy);
      lastX = e.clientX;
      lastY = e.clientY;
      if (dragMode === 'orbit') {
        cam.yaw -= dx * 0.009;
        cam.pitch = Math.max(-1.54, Math.min(1.54, cam.pitch + dy * 0.009));
      } else {
        cam.panX -= dx * 0.5 / Math.max(0.2, cam.zoom);
        cam.panZ += dy * 0.5 / Math.max(0.2, cam.zoom);
      }
      render();
    };
    const onUp = (e) => {
      if (dragMode && movedDist < 5 && canvas.getBoundingClientRect) {
        const rect = canvas.getBoundingClientRect();
        const cx = e.clientX - rect.left;
        const cy = e.clientY - rect.top;
        if (pickMode !== 'none') {
          pickTopologyAtCanvasXY(cx, cy, { multi: Boolean(e.shiftKey) });
        } else if (measureMode) {
          pickPointAtCanvasXY(cx, cy);
        }
      }
      dragMode = null;
    };
    if (typeof window !== 'undefined' && window.addEventListener) {
      window.addEventListener('mousemove', onMove);
      window.addEventListener('mouseup', onUp);
    }
    doc?.addEventListener?.('aimr:themechange', render);
    canvas.addEventListener?.('wheel', (e) => {
      e.preventDefault();
      const factor = e.deltaY > 0 ? 0.88 : 1.13;
      cam.zoom = Math.max(0.2, Math.min(8.0, cam.zoom * factor));
      render();
    }, { passive: false });

    return {
      setMesh,
      setView,
      setMode,
      setSection,
      setExplode,
      setMotion,
      setPlaying,
      isPlaying: () => isPlaying,
      selectPart,
      setMeasureMode,
      clearMeasurement,
      setPickMode,
      getPickMode: () => pickMode,
      clearTopologySelection,
      getTopologySelection,
      pickTopologyAtCanvasXY,
      setShowClashes,
      exportScreenshotDataUrl,
      pickPointAtCanvasXY,
      render,
      getCamera: () => ({ ...cam }),
      getScene: () => scene,
    };
  }

  // ---- Workbench OCC Build + Engineering 3D Viewport + Pure OSS Assembly Controller ----
  function mountOccViewerPanel(deps = {}) {
    const doc = deps.document || (typeof document !== 'undefined' ? document : null);
    const fetchFn = deps.fetch || (typeof fetch === 'function' ? fetch.bind(globalThis) : null);
    const getInstructionText = deps.getInstructionText || (() => doc?.getElementById('instr')?.value || '');
    const setInstructionText = typeof deps.setInstructionText === 'function'
      ? deps.setInstructionText
      : ((txt) => {
          const el = doc?.getElementById('instr');
          if (el) el.value = String(txt ?? '');
        });
    const getRequirementsText = deps.getRequirementsText || (() => doc?.getElementById('nl')?.value || '');
    const getGeometryRequirements = typeof deps.getGeometryRequirements === 'function' ? deps.getGeometryRequirements : (() => null);
    const getDrawingRef = typeof deps.getDrawingRef === 'function' ? deps.getDrawingRef : (() => null);
    const onInstructionRepaired = typeof deps.onInstructionRepaired === 'function' ? deps.onInstructionRepaired : null;
    const accMod = deps.acceptanceModule || (typeof globalThis !== 'undefined' ? globalThis.workbenchOccAcceptance : null);
    const icad = deps.interactiveCad || (typeof globalThis !== 'undefined' ? globalThis.workbenchInteractiveCad : null);
    if (!doc || !fetchFn) return null;
    const $ = (id) => doc.getElementById(id);

    const canvas = $('occViewerCanvas');
    const overlayCanvas = $('occViewerOverlay');
    let lastBuild = null;
    let buildContext = null;
    let requestId = 0;
    const directEditHistory = [];
    let currentTopologySelection = { face: null, edges: [] };
    let lastLoadedMesh = null;

    // A cleared control is authoritative. Never resurrect old drawing IDs or requirements.
    function editorKey() {
      return JSON.stringify([getInstructionText(), getRequirementsText(), getDrawingRef(), getGeometryRequirements()]);
    }

    function pendingReview(acc) {
      return Boolean(acc?.review_items?.length ||
        ['REVIEW_REQUIRED', 'PASS_WITH_REVIEW', 'NOT_APPLICABLE'].includes(acc?.status));
    }

    function updateMeasureUi(meas, pts) {
      const el = $('occMeasureReadout');
      if (!el) return;
      if (meas) {
        el.textContent = `📏 实测距离 D = ${meas.distance_mm.toFixed(2)} mm (ΔX=${meas.dx_mm.toFixed(2)}, ΔY=${meas.dy_mm.toFixed(2)}, ΔZ=${meas.dz_mm.toFixed(2)} mm)`;
      } else if (pts && pts.length === 1) {
        el.textContent = `📍 已拾取起点 P1 (${pts[0].map((v) => v.toFixed(1)).join(', ')})，请再点选终点 P2…`;
      } else {
        el.textContent = '';
      }
    }

    function syncPickModeButtons() {
      const pm = viewer?.getPickMode ? viewer.getPickMode() : 'none';
      const fBtn = $('occPickFaceBtn');
      const eBtn = $('occPickEdgeBtn');
      const mBtn = $('occMeasureToggleBtn');
      if (fBtn) {
        fBtn.dataset.active = pm === 'face' ? '1' : '0';
        fBtn.textContent = pm === 'face' ? '🎯 选面中' : '🎯 选面';
      }
      if (eBtn) {
        eBtn.dataset.active = pm === 'edge' ? '1' : '0';
        eBtn.textContent = pm === 'edge' ? '✏️ 选边中' : '✏️ 选边';
      }
      if (mBtn && pm !== 'none') {
        mBtn.dataset.active = '0';
        mBtn.textContent = '📏 点选测距';
      }
      const undoBtn = $('occUndoDirectEditBtn');
      if (undoBtn) undoBtn.hidden = directEditHistory.length === 0;
    }

    function updateDirectEditUi(sel) {
      currentTopologySelection = sel || { face: null, edges: [] };
      const bar = $('occDirectEditBar');
      if (!bar || !icad) return;
      const html = icad.renderDirectEditBarHtml(currentTopologySelection);
      if (!html) {
        bar.hidden = true;
        bar.innerHTML = '';
        return;
      }
      bar.hidden = false;
      bar.innerHTML = html;
      $('occDirectApplyBtn')?.addEventListener('click', () => applyDirectEdit());
      $('occDirectClearBtn')?.addEventListener('click', () => viewer?.clearTopologySelection());
    }

    const viewer = canvas ? createViewer3D(canvas, {
      document: doc,
      overlayCanvas,
      interactiveCad: icad,
      onMeasureChange: updateMeasureUi,
      onTopologySelect: updateDirectEditUi,
      onMotionTick: (frac, sc) => {
        const slider = $('occMotionSlider');
        if (slider) slider.value = String(Math.round(frac * 100));
        showMotionPosition(sc, frac);
      },
    }) : null;
    if (viewer && typeof ResizeObserver !== 'undefined') {
      new ResizeObserver(() => viewer.render()).observe(canvas);
    }
    const fullscreen = $('occFullscreenBtn');
    const card = $('occViewerCard');
    if (fullscreen && doc.fullscreenEnabled && card?.requestFullscreen) {
      fullscreen.hidden = false;
      fullscreen.addEventListener('click', async () => {
        try {
          if (doc.fullscreenElement === card) await doc.exitFullscreen();
          else await card.requestFullscreen();
        } catch {
          if ($('occBuildStatus')) $('occBuildStatus').textContent = '当前窗口不支持全屏，可继续在视窗内缩放。';
        }
      });
      doc.addEventListener('fullscreenchange', () => {
        fullscreen.textContent = doc.fullscreenElement === card ? '退出全屏' : '全屏查看';
      });
    }

    function showMotionPosition(sc, frac) {
      const label = $('occMotionLabel');
      if (!label) return;
      if (sc?.mechanism_mode && Array.isArray(sc.mechanism_stations) && sc.mechanism_stations.length > 0) {
        const samp = sampleMechanismStation(sc, frac);
        if (!samp) return;
        const u = samp.driverUnit === 'deg' ? '°' : ` ${samp.driverUnit}`;
        const stTxt = !samp.converged
          ? '⚠ 死点/不可达'
          : (samp.clashCount > 0 ? `🔴 碰撞 ${samp.clashCount} 处` : '✅ 闭环无碰撞');
        label.textContent = `${samp.driverValue.toFixed(1)}${u} · 误差 ${samp.maxPosErrMm.toFixed(3)} mm · ${stTxt}`;
        return;
      }
      const joint = sc?.motion_joints?.[0];
      if (!joint) return;
      if (sc.motion_joints.length > 1) {
        label.textContent = `${Math.round(frac * 100)}% · 各运动副独立检查，组合姿态未检查`;
        return;
      }
      if (joint.type === 'revolute') {
        label.textContent = '转动副仅显示采样结果';
        return;
      }
      const val = joint.min_val + frac * (joint.max_val - joint.min_val);
      const sweep = sc.motion_sweeps.find(s => s.id === joint.id);
      const station = sweep?.stations?.find(s => Math.abs(s.fraction - frac) < 0.00005);
      const result = station ? (stationProblem(station) || '该工位通过') : (sweep ? '未采样' : '未检查');
      label.textContent = `${Math.round(frac * 100)}% · ${Number(val.toFixed(6))} ${joint.unit || 'mm'} · ${result}`;
    }

    function refreshAssemblyLegend() {
      const box = $('occAssemblyPartsBar');
      const expWrap = $('occExplodeWrap');
      const motWrap = $('occMotionWrap');
      const sc = viewer?.getScene?.();
      const clashBtn = $('occClashToggleBtn');
      const hasClashes = Boolean(sc && Array.isArray(sc.clash_overlays) && sc.clash_overlays.length > 0);
      if (clashBtn) {
        clashBtn.hidden = !hasClashes;
        if (hasClashes) {
          clashBtn.dataset.active = '1';
          clashBtn.textContent = `🔴 干涉高亮 (${sc.clash_overlays.length})`;
        }
      }
      if (!sc || !sc.isAssembly) {
        if (box) { box.hidden = true; box.innerHTML = ''; }
        if (expWrap) expWrap.hidden = true;
        if (motWrap) motWrap.hidden = true;
        return;
      }
      if (expWrap) expWrap.hidden = false;
      if (motWrap) {
        const hasMech = Boolean(sc.mechanism_mode && Array.isArray(sc.mechanism_stations) && sc.mechanism_stations.length > 1);
        const hasMotion = hasMech || (Array.isArray(sc.motion_joints) && sc.motion_joints.length > 0);
        motWrap.hidden = !hasMotion;
        const playBtn = $('occMotionPlayBtn');
        if (playBtn) {
          playBtn.hidden = !hasMech;
          playBtn.textContent = viewer?.isPlaying?.() ? '⏸ 暂停' : '▶ 播放';
        }
        if (hasMotion && $('occMotionTitle')) {
          $('occMotionTitle').textContent = hasMech
            ? (sc.driver_unit === 'deg' ? '驱动角:' : '驱动行程:')
            : (sc.motion_joints[0].label || '行程预览');
          const slider = $('occMotionSlider');
          if (slider) {
            slider.disabled = !hasMech && sc.motion_joints.every(j => j.type === 'revolute');
            slider.value = '0';
          }
          showMotionPosition(sc, 0);
        }
      }
      if (box) {
        const renderLegend = (activeId) => {
          box.hidden = false;
          box.innerHTML = renderAssemblyPartsHtml(sc, activeId);
          for (const btn of box.querySelectorAll('[data-occ-part-id]')) {
            btn.addEventListener('click', () => {
              const sel = viewer.selectPart(btn.getAttribute('data-occ-part-id'));
              renderLegend(sel);
            });
          }
        };
        renderLegend(null);
      }
    }

    function renderAcceptanceCard(reportOrAcc) {
      const cardEl = $('occAcceptanceCard');
      const bodyEl = $('occAcceptanceBody');
      const repairBtn = $('occRepairByDeviationBtn');
      const reverifyBtn = $('occReverifyBtn');
      if (!cardEl || !bodyEl) return null;
      const summary = (reportOrAcc && accMod?.summarizeAcceptance)
        ? accMod.summarizeAcceptance(reportOrAcc)
        : null;
      if (!summary) {
        cardEl.hidden = true;
        delete cardEl.dataset.state;
        bodyEl.innerHTML = '';
        if (repairBtn) repairBtn.hidden = true;
        if (reverifyBtn) reverifyBtn.hidden = true;
        return null;
      }
      cardEl.hidden = false;
      cardEl.dataset.state = summary.state;
      bodyEl.innerHTML = accMod.renderAcceptanceCardHtml(summary);
      if (repairBtn) {
        repairBtn.hidden = !summary.canRepair;
        repairBtn.disabled = viewerBusy || buildBlocked;
      }
      if (reverifyBtn) {
        const hasTarget = Boolean((lastBuild?.build_id && !lastBuild?.assembly_id) || $('occPreviewStepInput')?.value?.trim());
        reverifyBtn.hidden = !hasTarget;
        reverifyBtn.disabled = viewerBusy;
      }
      return summary;
    }

    function beginRequest() {
      requestId += 1;
      lastBuild = null;
      buildContext = null;
      setBusy(true);
      viewer?.setMesh(null);
      updateHud(null, null);
      renderAcceptanceCard(null);
      return requestId;
    }

    let buildBlocked = false;
    let viewerBusy = false;
    function setBusy(active) {
      viewerBusy = active;
      for (const id of ['occBuildBtn', 'occPreviewStepBtn', 'occLoadDemoAsmBtn', 'occLoadValveAsmBtn', 'occLoadMechanismBtn', 'occRunTopoBtn', 'occRepairByDeviationBtn', 'occReverifyBtn']) {
        if ($(id)) {
          $(id).disabled = active || ((id === 'occBuildBtn' || id === 'occRepairByDeviationBtn') && buildBlocked);
        }
      }
    }

    function updateHud(mesh, report) {
      const hud = $('occViewerHud');
      if (hud) hud.textContent = summarizeMesh(mesh);
      if ($('occConfirmedNotice')) $('occConfirmedNotice').hidden = !(report?.source_task && report.instruction);
      if ($('occExplodeSlider')) $('occExplodeSlider').value = '0';
      if ($('occExplodeLabel')) $('occExplodeLabel').textContent = '0%';
      if ($('occMotionSlider')) $('occMotionSlider').value = '0';
      if ($('occMotionLabel')) $('occMotionLabel').textContent = '0%';
      if ($('occSectionAxis')) $('occSectionAxis').value = 'none';
      if ($('occSectionSlider')) {
        $('occSectionSlider').disabled = true;
        $('occSectionSlider').value = '50';
      }
      if ($('occSectionLabel')) $('occSectionLabel').textContent = '关闭';
      const links = $('occDownloadLinks');
      if (links) links.innerHTML = '';
      if (links && report && report.urls) {
        const items = [];
        if (report.urls.step) items.push(`<a class="button" href="${esc(report.urls.step)}" style="text-decoration:none">⬇ 下载 STEP</a>`);
        if (report.urls.stl) items.push(`<a class="button" href="${esc(report.urls.stl)}" style="text-decoration:none">⬇ 下载 STL</a>`);
        if (report.urls.flat_dxf) items.push(`<a class="button" href="${esc(report.urls.flat_dxf)}" style="text-decoration:none">⬇ 下载 1:1 激光 DXF</a>`);
        if (report.assembly_id) {
          items.push('<button type="button" class="button primary" id="occGenAsmDrwBtn">📐 生成装配工程图 + BOM (PDF+DXF)</button>');
        }
        links.innerHTML = items.join(' ');
        $('occGenAsmDrwBtn')?.addEventListener('click', () => generateCurrentAssemblyDrawing());
      }
      const hasStep = Boolean(String($('occPreviewStepInput')?.value || '').trim());
      if ($('occQuickDfmBtn')) $('occQuickDfmBtn').hidden = !hasStep || Boolean(report?.assembly_id);
      if ($('occQuickDrawingBtn')) $('occQuickDrawingBtn').hidden = !hasStep || Boolean(report?.assembly_id);
      refreshAssemblyLegend();
    }

    async function showBuild(data, ticket = beginRequest()) {
      if (ticket !== requestId) return null;
      const statusEl = $('occBuildStatus');
      const mp = data.manufacturing?.mass_properties || data.build?.manufacturing?.mass_properties || {};
      const threads = Number(data.thread_engagement_count || 0);
      const accFailed = data.acceptance?.passed === false || data.accepted === false;
      let summary;
      if (data.topo_id) {
        const gain = data.stiffness_efficiency_gain != null ? ` · 比刚度增益 ${data.stiffness_efficiency_gain}×` : '';
        summary = `🦴 3D SIMP 拓扑优化完成 · ${data.name}（减重 ${data.mass_reduction_pct ?? '—'}%，${data.initial_mass_kg ?? '—'} → ${data.optimized_mass_kg ?? '—'} kg${gain}，${data.overall_status || ''}）`;
      } else if (data.assembly_id) {
        summary = `装配已生成 · ${data.assembly_name}（${data.part_count} 件，${data.total_mass_kg} kg） · ${inspectionSummary(data).text}${threads ? ' · 螺纹配合 ' + threads + ' 处' : ''}`;
      } else if (!accFailed && pendingReview(data.acceptance)) {
        summary = `⚠️ 已生成 ${data.name} · 几何需求尚未全部核验，请复核验收卡片`;
      } else if (!accFailed && data.repaired && data.accepted) {
        summary = `✅ AI 第 ${data.repair_rounds || 1} 轮偏差修模后验收通过 · ${data.name}${mp.volume_mm3 != null ? ` · 体积 ${mp.volume_mm3} mm³` : ''}`;
      } else if (accFailed && data.acceptance) {
        summary = `⚠️ 建后 STEP 几何验收未通过（已拒收） · ${data.name}${mp.volume_mm3 != null ? ` · 体积 ${mp.volume_mm3} mm³` : ''}`;
      } else {
        summary = `已生成 ${data.name}${data.source_task ? ' · 确认方案 v' + data.source_task.plan_version : ''} · 体积 ${mp.volume_mm3 ?? '-'} mm³`;
      }
      const warnings = data.warnings?.length ? ' · 需复核 ' + data.warnings.join('；') : '';
      lastBuild = data;
      const relStep = data.relative_step_path || data.build?.relative_step_path;
      const relDir = data.relative_build_dir || data.build?.relative_build_dir;
      if (relStep) {
        for (const id of ['occPreviewStepInput', 'caseDfmStepPath', 'gdtStepPathInput']) {
          if ($(id)) $(id).value = relStep;
        }
        if ($('gdtPartNameInput')) $('gdtPartNameInput').value = data.assembly_name || data.name || '';
        if ($('relScanDir')) $('relScanDir').value = relDir || relStep.split('/').slice(0, -1).join('/');
      }
      try {
        if (!data.urls?.mesh_json) throw new Error('未提供预览文件');
        const response = await fetchFn(data.urls.mesh_json);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const mesh = await response.json();
        if (ticket !== requestId) return null;
        if (!mesh || !(mesh.parts?.length || mesh.positions?.length)) throw new Error('预览网格为空');
        lastLoadedMesh = mesh;
        viewer?.setMesh(mesh);
        updateHud(mesh, data);
        renderAcceptanceCard(data);
        if (data?.resolved_params) refreshParamsPanel(data.resolved_params);
        if (statusEl) statusEl.textContent = summary + warnings;
      } catch (err) {
        if (ticket !== requestId) return null;
        viewer?.setMesh(null);
        updateHud(null, data);
        renderAcceptanceCard(data);
        if (statusEl) statusEl.textContent = `${summary}${warnings} · 3D 预览失败（${err.message || err}），可下载文件或重新预览。`;
      } finally {
        if (ticket === requestId) setBusy(false);
      }
      return data;
    }

    async function buildWithOpenCascade(explicitInstr, opts = {}) {
      if (buildBlocked) return null;
      const statusEl = $('occBuildStatus');
      let instr = explicitInstr;
      if (!instr) {
        const raw = String(getInstructionText() || '').trim();
        if (!raw) {
          if (statusEl) statusEl.textContent = '请先在建模车间输入或载入 JSON 指令（支持全 18 类特征：拉伸/抽壳/镜像/放样/扫描/加强筋/螺旋/斜面/折弯钣金/退刀槽）。';
          return null;
        }
        try {
          instr = JSON.parse(raw);
        } catch (err) {
          if (statusEl) statusEl.textContent = `JSON 格式错误：${err.message}`;
          return null;
        }
      }
      const reqText = String(opts.requirementsText !== undefined ? opts.requirementsText : (getRequirementsText() || '')).trim();
      const rawGeomReqs = opts.geometryRequirements !== undefined ? opts.geometryRequirements : getGeometryRequirements();
      const geomReqs = (rawGeomReqs && typeof rawGeomReqs === 'object' && Object.keys(rawGeomReqs).length) ? rawGeomReqs : null;
      const drawingRef = opts.drawingRef !== undefined ? opts.drawingRef : getDrawingRef();
      const readId = String(opts.readId || drawingRef?.readId || '').trim();
      const page = Math.max(1, Number(opts.page || drawingRef?.page || 1) || 1);
      const hasCriteria = Boolean(reqText || geomReqs);
      const autoVerify = opts.autoVerify !== undefined
        ? Boolean(opts.autoVerify)
        : ($('occAutoVerifyCheck') ? Boolean($('occAutoVerifyCheck').checked) : false);
      const autoRepair = opts.autoRepair !== undefined
        ? Boolean(opts.autoRepair)
        : Boolean($('occAutoRepairCheck')?.checked);
      const useVerifyEndpoint = Boolean(autoRepair && hasCriteria);
      const endpoint = useVerifyEndpoint ? '/api/workbench/occ-build-verify' : '/api/workbench/occ-build';
      const payload = (accMod?.buildOccVerifyRequest)
        ? accMod.buildOccVerifyRequest({
            instruction: instr,
            requirementsText: (autoVerify || useVerifyEndpoint) ? reqText : '',
            geometryRequirements: (autoVerify || useVerifyEndpoint) ? geomReqs : null,
            readId: useVerifyEndpoint ? readId : '',
            page,
            autoRepair: useVerifyEndpoint,
            maxRepairRounds: opts.maxRepairRounds || 2,
            useVerifyEndpoint,
          })
        : {
            instruction: instr,
            ...((autoVerify || useVerifyEndpoint) && reqText ? { requirements_text: reqText } : {}),
            ...((autoVerify || useVerifyEndpoint) && geomReqs ? { geometry_requirements: geomReqs } : {}),
            ...(useVerifyEndpoint ? {
              auto_repair: true,
              max_repair_rounds: Math.max(1, Math.min(2, Number(opts.maxRepairRounds || 2) || 2)),
              ...(readId ? { read_id: readId, page } : {}),
            } : {}),
          };
      const headers = { 'Content-Type': 'application/json' };
      if (useVerifyEndpoint) headers['X-AIMR-AI-Settings'] = '1';
      const revision = deps.getVersionContext?.();
      if (revision) {
        Object.assign(payload, revision, {version_text: reqText});
        headers['X-AIMR-Versions'] = '1';
      }

      const key = editorKey();
      const submitted = JSON.stringify(payload);
      const ticket = beginRequest();
      if (statusEl) {
        statusEl.textContent = useVerifyEndpoint
          ? (readId
              ? '正在执行 OpenCASCADE 建模、读图蓝图 STEP 几何验收与多模态看图偏差修模（最多 2 轮）…'
              : '正在执行 OpenCASCADE 建模、独立 STEP 几何验收与实测偏差 AI 定点修模（最多 2 轮）…')
          : (autoVerify && hasCriteria
              ? '正在用纯开源 OpenCASCADE 生成 3D 实体并独立重开 STEP 核验轴向/孔位/盲深/壁厚…'
              : '正在用纯开源 OpenCASCADE 内核生成 3D 实体（无需 SolidWorks）…');
      }
      try {
        const resp = await fetchFn(endpoint, {
          method: 'POST',
          headers,
          body: submitted,
        });
        const data = await resp.json();
        if (ticket !== requestId) return null;
        if (key !== editorKey()) {
          setBusy(false);
          if (statusEl) statusEl.textContent = '输入或图纸已改变，已忽略旧建模结果。请按当前输入重新生成。';
          return null;
        }
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        const repaired = useVerifyEndpoint && data.repaired && data.accepted ? data.instruction : null;
        if (repaired && onInstructionRepaired) onInstructionRepaired(data.instruction, data);
        buildContext = {
          key: editorKey(), instruction: repaired || JSON.parse(submitted).instruction,
          requirementsText: reqText, geometryRequirements: geomReqs,
          drawingRef: readId ? { readId, page } : null,
        };
        if (typeof deps.onArtifactCreated === 'function') deps.onArtifactCreated(data);
        return await showBuild(data, ticket);
      } catch (err) {
        if (ticket !== requestId) return null;
        setBusy(false);
        if (statusEl) statusEl.textContent = `OpenCASCADE 建模失败：${err.message || err}`;
        return null;
      }
    }

    async function repairLastBuildWithAI() {
      const statusEl = $('occBuildStatus');
      if (viewerBusy || buildBlocked) return null;
      if (!lastBuild || !buildContext || buildContext.key !== editorKey()) {
        if (statusEl) statusEl.textContent = '原建模任务已失效或输入已改变，请先按当前特征树和图纸重新生成。';
        return null;
      }
      const { instruction, requirementsText, geometryRequirements, drawingRef } = buildContext;
      if (!requirementsText && !geometryRequirements) {
        if (statusEl) statusEl.textContent = '缺少验收依据，请先填写需求或解析图纸后重新生成。';
        return null;
      }
      return await buildWithOpenCascade(instruction, {
        requirementsText, geometryRequirements, drawingRef,
        autoVerify: true,
        autoRepair: true,
        maxRepairRounds: 2,
      });
    }

    async function reverifyCurrentStep() {
      const statusEl = $('occBuildStatus');
      if (viewerBusy || lastBuild?.assembly_id) return null;
      const key = editorKey();
      const sameInputs = buildContext?.key === key;
      const reqText = String(sameInputs ? buildContext.requirementsText : (getRequirementsText() || '')).trim();
      const rawGeom = sameInputs ? buildContext.geometryRequirements : getGeometryRequirements();
      const geomReqs = (rawGeom && typeof rawGeom === 'object' && Object.keys(rawGeom).length) ? rawGeom : null;
      const buildId = (lastBuild && !lastBuild.assembly_id) ? lastBuild.build_id : null;
      const stepPath = String($('occPreviewStepInput')?.value || '').trim();
      if (!buildId && !stepPath) {
        if (statusEl) statusEl.textContent = '请先生成或加载一个 STEP 实体后再执行独立几何复验。';
        return null;
      }
      if (!reqText && !geomReqs) {
        if (statusEl) statusEl.textContent = '请先在下方「中文描述」框填写待核验的坐标方向、孔位、盲深或壁厚要求，或先执行一次读图解析。';
        return null;
      }
      const ticket = requestId;
      setBusy(true);
      if (statusEl) statusEl.textContent = '正在独立重开 STEP 核验坐标方向、孔位、盲深与剩余壁厚…';
      try {
        const resp = await fetchFn('/api/workbench/occ-accept', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            ...(buildId ? { build_id: buildId } : { step_path: stepPath }),
            ...(reqText ? { requirements_text: reqText } : {}),
            ...(geomReqs ? { geometry_requirements: geomReqs } : {}),
          }),
        });
        const acc = await resp.json();
        if (ticket !== requestId) return null;
        if (key !== editorKey() || (!buildId && stepPath !== String($('occPreviewStepInput')?.value || '').trim())) {
          if (statusEl) statusEl.textContent = '复验期间输入已改变，请重新复验。';
          return null;
        }
        if (!resp.ok) throw new Error(acc.detail || `HTTP ${resp.status}`);
        // A new measurement is not a new build. Keep its immutable receipt and any unresolved findings.
        const original = lastBuild && (lastBuild.originalReceipt || {
          accepted: lastBuild.accepted, acceptance: lastBuild.acceptance,
        });
        const rejected = original?.accepted === false || original?.acceptance?.passed === false ||
          original?.acceptance?.failures?.length;
        const retain = (rejected || pendingReview(original?.acceptance)) && acc.passed === true;
        if (lastBuild) {
          lastBuild = {
            ...lastBuild, originalReceipt: original, reverification: acc,
            acceptance: retain && original.acceptance ? original.acceptance : acc,
            accepted: retain ? original.accepted : acc.passed === true,
          };
        }
        const summary = renderAcceptanceCard(lastBuild || acc);
        if (statusEl && summary) {
          const note = retain ? (acc.status === 'PASS' ? '本次测量符合当前要求，原记录仍有效。' : '本次复验未全部通过。') : '';
          statusEl.textContent = note + summary.badgeText;
        }
        return acc;
      } catch (err) {
        if (ticket === requestId && statusEl) statusEl.textContent = `独立 STEP 复验失败：${err.message || err}`;
        return null;
      } finally {
        if (ticket === requestId) setBusy(false);
      }
    }

    async function previewExistingStep(stepPathOverride) {
      const stepPath = String(stepPathOverride ?? ($('occPreviewStepInput')?.value || '')).trim();
      const statusEl = $('occBuildStatus');
      if (!stepPath) {
        if (statusEl) statusEl.textContent = '请输入或从下拉框选择项目 output/ 内的 .step 路径。';
        return null;
      }
      const ticket = beginRequest();
      if (statusEl) statusEl.textContent = `正在解析 STEP 三维实体 (${stepPath})…`;
      try {
        const resp = await fetchFn('/api/workbench/preview-step', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ step_path: stepPath }),
        });
        const mesh = await resp.json();
        if (ticket !== requestId) return null;
        if (!resp.ok) throw new Error(mesh.detail || `HTTP ${resp.status}`);
        lastLoadedMesh = mesh;
        viewer?.setMesh(mesh);
        updateHud(mesh, null);
        if (statusEl) statusEl.textContent = `已加载 3D 视窗：${mesh.source_file}（${mesh.triangle_count} 三角面，${mesh.edge_segment_count} 棱边段）`;
        return mesh;
      } catch (err) {
        if (ticket === requestId && statusEl) statusEl.textContent = `STEP 3D 预览失败：${err.message || err}`;
        return null;
      } finally {
        if (ticket === requestId) setBusy(false);
      }
    }

    async function loadDemoAssembly(preset = 'shaft_bearing_flange') {
      const ticket = beginRequest();
      const statusEl = $('occBuildStatus');
      if (statusEl) {
        const assembly = preset === 'feed_check_valve' ? '24 件截止止回阀' : '3 件套（阶梯轴 + 轴承 + 法兰座）';
        statusEl.textContent = `正在用纯开源 OpenCASCADE 装配 ${assembly}并执行精确布尔干涉校验…`;
      }
      try {
        const resp = await fetchFn('/api/workbench/occ-assembly/build', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ demo_preset: preset, check_interference: true }),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        if (typeof deps.onArtifactCreated === 'function') deps.onArtifactCreated(data);
        return await showBuild(data, ticket);
      } catch (err) {
        if (ticket !== requestId) return null;
        setBusy(false);
        if (statusEl) statusEl.textContent = `开源装配失败：${err.message || err}`;
        return null;
      }
    }

    async function importExternalStepFile(file) {
      const statusEl = $('occBuildStatus');
      if (!file || !file.name) {
        if (statusEl) statusEl.textContent = '请选择本地 .step 或 .stp 实体文件。';
        return null;
      }
      const lower = String(file.name).toLowerCase();
      if (!lower.endsWith('.step') && !lower.endsWith('.stp')) {
        if (statusEl) statusEl.textContent = `仅支持导入 .step / .stp 文件（当前：${file.name}）。`;
        return null;
      }
      const ticket = beginRequest();
      if (statusEl) statusEl.textContent = `正在导入并解析外部 STEP 实体（${file.name}）…`;
      try {
        const buf = typeof file.arrayBuffer === 'function' ? await file.arrayBuffer() : file;
        const resp = await fetchFn(`/api/workbench/import-step?filename=${encodeURIComponent(file.name)}`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/octet-stream' },
          body: buf,
        });
        const data = await resp.json();
        if (ticket !== requestId) return null;
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        const relStep = data.step_rel_path || '';
        const relDir = relStep ? relStep.split('/').slice(0, -1).join('/') : '';
        if (relStep) {
          for (const id of ['occPreviewStepInput', 'caseDfmStepPath', 'gdtStepPathInput']) {
            if ($(id)) $(id).value = relStep;
          }
          if ($('gdtPartNameInput')) $('gdtPartNameInput').value = data.part_name || '';
          if ($('relScanDir') && relDir) $('relScanDir').value = relDir;
        }
        lastBuild = {
          import_id: data.import_id,
          name: data.part_name,
          relative_step_path: relStep,
          urls: { step: data.download_url },
          geometry_summary: data.geometry_summary,
        };
        if (data.mesh) {
          lastLoadedMesh = data.mesh;
          viewer?.setMesh(data.mesh);
        }
        updateHud(data.mesh || null, lastBuild);
        const gs = data.geometry_summary || {};
        const d = Array.isArray(gs.dims_mm) ? gs.dims_mm.join('×') : '-';
        if (statusEl) {
          statusEl.textContent = `已导入外部 STEP：${data.source_filename}（外形 ${d} mm · ${gs.body_count ?? 1} 实体 · ${gs.hole_count ?? 0} 孔 · ${gs.pocket_count ?? 0} 盲腔）· 可直接离线 DFM 体检或一键出 A3 工程图。`;
        }
        if ($('occQuickResultBox')) $('occQuickResultBox').hidden = true;
        if (typeof deps.onArtifactCreated === 'function') deps.onArtifactCreated(data);
        return data;
      } catch (err) {
        if (ticket === requestId && statusEl) statusEl.textContent = `外部 STEP 导入失败：${err.message || err}`;
        return null;
      } finally {
        if (ticket === requestId) setBusy(false);
      }
    }

    async function runQuickDfm() {
      const stepPath = String($('occPreviewStepInput')?.value || '').trim();
      const statusEl = $('occBuildStatus');
      const boxEl = $('occQuickResultBox');
      if (!stepPath) {
        if (statusEl) statusEl.textContent = '请先导入或加载一个 STEP 文件再执行 DFM 体检。';
        return null;
      }
      if (statusEl) statusEl.textContent = '正在执行纯开源 OpenCASCADE B-rep 离线 DFM 体检（零额度）…';
      try {
        const resp = await fetchFn('/api/workbench/dfm-audit', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ step_path: stepPath, process: 'cnc_machining' }),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        const score = data.score ?? '-';
        const grade = data.grade || data.status || 'DONE';
        const findings = Array.isArray(data.findings) ? data.findings : [];
        if (boxEl) {
          boxEl.hidden = false;
          const itemsHtml = findings.slice(0, 5).map((f) =>
            `<li><strong>[${esc(f.severity || 'INFO')}]</strong> ${esc(f.title || f.rule_id || '')}：${esc(f.message || f.detail || '')}</li>`
          ).join('');
          boxEl.innerHTML = `<div class="note"><strong>🔍 离线 B-rep DFM 体检</strong>：评分 <strong>${esc(score)}</strong>（${esc(grade)}）· 共 ${esc(findings.length)} 项提示</div>${itemsHtml ? `<ul style="margin:4px 0 0;padding-left:18px;font-size:12px">${itemsHtml}</ul>` : ''}`;
        }
        if (statusEl) statusEl.textContent = `离线 DFM 体检完成：评分 ${score}（${grade}，发现 ${findings.length} 项工艺提示）。`;
        return data;
      } catch (err) {
        if (statusEl) statusEl.textContent = `离线 DFM 体检失败：${err.message || err}`;
        return null;
      }
    }

    async function runQuickDrawing() {
      const stepPath = String($('occPreviewStepInput')?.value || '').trim();
      const partName = String($('gdtPartNameInput')?.value || lastBuild?.name || 'Imported_Part').trim();
      const statusEl = $('occBuildStatus');
      const boxEl = $('occQuickResultBox');
      if (!stepPath) {
        if (statusEl) statusEl.textContent = '请先导入或加载一个 STEP 文件再生成工程图。';
        return null;
      }
      if (statusEl) statusEl.textContent = '正在自动切片生成 A-A 剖视图、GB A3 矢量 PDF 与可编辑 CAD .DXF 工程图（零额度）…';
      try {
        const resp = await fetchFn('/api/workbench/production-drawing', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            part_name: partName,
            drawing_no: partName.slice(0, 20),
            part_type: 'auto',
            step_path: stepPath,
            include_section_view: true,
            export_dxf: true,
          }),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        const secTag = data.section_view?.enabled ? ` · 含实测 A-A 剖视图（${data.section_view.plane_label}）` : '';
        const pdfLink = data.download_url ? `<a class="button primary" href="${esc(data.download_url)}" style="text-decoration:none;font-size:12px">⬇ 下载 GB A3 PDF</a>` : '';
        const dxfLink = data.dxf_download_url ? `<a class="button" href="${esc(data.dxf_download_url)}" style="text-decoration:none;font-size:12px">⬇ 下载可编辑 CAD DXF</a>` : '';
        if (boxEl) {
          boxEl.hidden = false;
          boxEl.innerHTML = `<div class="row" style="gap:6px;align-items:center;flex-wrap:wrap"><span class="note"><strong>📐 工程图已生成</strong>（${esc(data.drawing_id)}${esc(secTag)}）</span>${pdfLink}${dxfLink}</div>`;
        }
        if (statusEl) statusEl.textContent = `GB A3 工程图 ${data.drawing_id}（PDF + 可编辑 DXF）已生成${secTag}。`;
        if (typeof deps.onArtifactCreated === 'function') deps.onArtifactCreated(data);
        return data;
      } catch (err) {
        if (statusEl) statusEl.textContent = `工程图生成失败：${err.message || err}`;
        return null;
      }
    }

    async function generateCurrentAssemblyDrawing() {
      const statusEl = $('occBuildStatus');
      const boxEl = $('occQuickResultBox');
      const asmId = lastBuild?.assembly_id;
      if (!asmId) {
        if (statusEl) statusEl.textContent = '请先加载一个开源装配体再生成装配工程图。';
        return null;
      }
      if (statusEl) statusEl.textContent = `正在生成装配体 ${lastBuild.assembly_name || asmId} 的 GB A3 装配工程图（含爆炸序号引出 + BOM + 可编辑 DXF）…`;
      try {
        const resp = await fetchFn('/api/workbench/assembly-drawing', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            assembly_id: asmId,
            assembly_name: lastBuild.assembly_name || asmId,
            export_dxf: true,
          }),
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || `HTTP ${resp.status}`);
        const pdfLink = data.download_url ? `<a class="button primary" href="${esc(data.download_url)}" style="text-decoration:none;font-size:12px">⬇ 下载装配工程图 PDF</a>` : '';
        const dxfLink = data.dxf_download_url ? `<a class="button" href="${esc(data.dxf_download_url)}" style="text-decoration:none;font-size:12px">⬇ 下载装配 CAD DXF</a>` : '';
        if (boxEl) {
          boxEl.hidden = false;
          boxEl.innerHTML = `<div class="row" style="gap:6px;align-items:center;flex-wrap:wrap"><span class="note"><strong>🧩 装配工程图已生成</strong>（${esc(data.drawing_id)} · ${esc(data.bom_row_count ?? 0)} 项 BOM · ${esc(data.balloon_count ?? 0)} 个序号引出）</span>${pdfLink}${dxfLink}</div>`;
        }
        if (statusEl) statusEl.textContent = `GB A3 装配工程图 ${data.drawing_id}（PDF + 可编辑 DXF）已生成。`;
        if (typeof deps.onArtifactCreated === 'function') deps.onArtifactCreated(data);
        return data;
      } catch (err) {
        if (statusEl) statusEl.textContent = `装配工程图生成失败：${err.message || err}`;
        return null;
      }
    }

    $('occBuildBtn')?.addEventListener('click', () => buildWithOpenCascade());
    $('occRepairByDeviationBtn')?.addEventListener('click', () => repairLastBuildWithAI());
    $('occReverifyBtn')?.addEventListener('click', () => reverifyCurrentStep());
    $('occPreviewStepBtn')?.addEventListener('click', () => previewExistingStep());
    $('occImportStepBtn')?.addEventListener('click', () => $('occImportStepFile')?.click());
    $('occImportStepFile')?.addEventListener('change', (e) => {
      const f = e?.target?.files?.[0];
      if (f) importExternalStepFile(f);
      if (e?.target) e.target.value = '';
    });
    $('occQuickDfmBtn')?.addEventListener('click', () => runQuickDfm());
    $('occQuickDrawingBtn')?.addEventListener('click', () => runQuickDrawing());
    const viewerCard = $('occViewerCard');
    if (viewerCard && typeof viewerCard.addEventListener === 'function') {
      viewerCard.addEventListener('dragover', (e) => {
        if (e?.preventDefault) e.preventDefault();
      });
      viewerCard.addEventListener('drop', (e) => {
        const f = e?.dataTransfer?.files?.[0];
        if (f && /\.(step|stp)$/i.test(String(f.name || ''))) {
          if (e.preventDefault) e.preventDefault();
          importExternalStepFile(f);
        }
      });
    }
    $('occLoadDemoAsmBtn')?.addEventListener('click', () => loadDemoAssembly('shaft_bearing_flange'));
    $('occLoadValveAsmBtn')?.addEventListener('click', () => loadDemoAssembly('feed_check_valve'));
    $('occViewIsoBtn')?.addEventListener('click', () => viewer?.setView('iso'));
    $('occViewFrontBtn')?.addEventListener('click', () => viewer?.setView('front'));
    $('occViewTopBtn')?.addEventListener('click', () => viewer?.setView('top'));
    $('occViewLeftBtn')?.addEventListener('click', () => viewer?.setView('left'));
    $('occModeSelect')?.addEventListener('change', (e) => viewer?.setMode(e.target.value));

    const updateSection = () => {
      const axis = $('occSectionAxis')?.value || 'none';
      const ratio = Number($('occSectionSlider')?.value || 50) / 100.0;
      const slider = $('occSectionSlider');
      if (slider) slider.disabled = axis === 'none';
      const clip = viewer?.setSection(axis, ratio);
      const lbl = $('occSectionLabel');
      if (lbl) lbl.textContent = clip && clip.enabled ? `${axis.toUpperCase()}=${clip.cut_mm}mm` : '关闭';
    };
    $('occSectionAxis')?.addEventListener('change', updateSection);
    $('occSectionSlider')?.addEventListener('input', updateSection);

    $('occExplodeSlider')?.addEventListener('input', (e) => {
      const v = Number(e.target.value || 0) / 100.0;
      viewer?.setExplode(v);
      const lbl = $('occExplodeLabel');
      if (lbl) lbl.textContent = `${Math.round(v * 100)}%`;
    });

    $('occMotionSlider')?.addEventListener('input', (e) => {
      const frac = Number(e.target.value || 0) / 100.0;
      viewer?.setMotion(frac);
      showMotionPosition(viewer?.getScene?.(), frac);
    });

    $('occMeasureToggleBtn')?.addEventListener('click', () => {
      const btn = $('occMeasureToggleBtn');
      const nextOn = !(btn?.dataset?.active === '1');
      if (btn) {
        btn.dataset.active = nextOn ? '1' : '0';
        btn.textContent = nextOn ? '📏 退出测距' : '📏 点选测距';
      }
      viewer?.setMeasureMode(nextOn);
      syncPickModeButtons();
      if (nextOn && $('occMeasureReadout')) {
        $('occMeasureReadout').textContent = '📏 测距模式已开启：请在 3D 视窗依次点击两个顶点/棱边端点。';
      }
    });
    $('occMeasureClearBtn')?.addEventListener('click', () => viewer?.clearMeasurement());

    $('occPickFaceBtn')?.addEventListener('click', () => {
      const cur = viewer?.getPickMode ? viewer.getPickMode() : 'none';
      viewer?.setPickMode(cur === 'face' ? 'none' : 'face');
      syncPickModeButtons();
    });
    $('occPickEdgeBtn')?.addEventListener('click', () => {
      const cur = viewer?.getPickMode ? viewer.getPickMode() : 'none';
      viewer?.setPickMode(cur === 'edge' ? 'none' : 'edge');
      syncPickModeButtons();
    });
    $('occUndoDirectEditBtn')?.addEventListener('click', () => undoDirectEdit());

    async function applyDirectEdit(explicitOperation) {
      const statusEl = $('occBuildStatus');
      const stepPath = String($('occPreviewStepInput')?.value || lastBuild?.step || lastBuild?.step_path || '').trim();
      if (!stepPath) {
        if (statusEl) statusEl.textContent = '请先建模或加载一个 .STEP 模型后再执行直接建模。';
        return null;
      }
      let opPayload = explicitOperation;
      if (!opPayload) {
        if (!icad) return null;
        try {
          opPayload = icad.buildDirectEditPayload(currentTopologySelection, {
            op: $('occDirectOpSelect')?.value,
            dimA: $('occDirectDimA')?.value,
            dimB: $('occDirectDimB')?.value,
            depth: $('occDirectDepth')?.value,
            through: $('occDirectThrough')?.checked,
          });
        } catch (err) {
          if (statusEl) statusEl.textContent = `直接建模参数有误：${err.message || err}`;
          return null;
        }
      }

      const prevStep = stepPath;
      const prevMesh = lastLoadedMesh || viewer?.getScene?.();
      const ticket = beginRequest();
      setBusy(true);
      if (statusEl) statusEl.textContent = `正在执行 OpenCASCADE 3D 直接建模（${opPayload.op}）…`;
      try {
        const resp = await fetchFn('/api/workbench/occ-direct-edit', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ step_path: stepPath, operation: opPayload }),
        });
        const data = await resp.json();
        if (ticket !== requestId) return null;
        if (!resp.ok || data.detail) {
          if (statusEl) statusEl.textContent = `直接建模失败：${data.detail || resp.status}`;
          return null;
        }
        directEditHistory.push({ stepPath: prevStep, mesh: prevMesh, label: opPayload.op });
        lastBuild = data;
        if ($('occPreviewStepInput') && data.step_path) $('occPreviewStepInput').value = data.step_path;
        if (data.mesh) {
          lastLoadedMesh = data.mesh;
          viewer?.setMesh(data.mesh);
          updateHud(data.mesh, data);
        }
        if ($('occQuickDfmBtn')) $('occQuickDfmBtn').hidden = false;
        if ($('occQuickDrawingBtn')) $('occQuickDrawingBtn').hidden = false;
        if (statusEl) {
          const dv = Number(data.volume_delta_mm3 || 0);
          const sign = dv >= 0 ? '+' : '';
          statusEl.textContent = `✅ 直接建模完成（${opPayload.op}）：体积变化 ${sign}${dv.toFixed(1)} mm³，新包络 ${(data.dims_mm || []).join('×')} mm（可点「↩ 撤销直接编辑」回退）。`;
        }
        syncPickModeButtons();
        if (typeof deps.onArtifactCreated === 'function') deps.onArtifactCreated(data);
        return data;
      } catch (err) {
        if (ticket === requestId && statusEl) statusEl.textContent = `直接建模请求失败：${err.message || err}`;
        return null;
      } finally {
        if (ticket === requestId) setBusy(false);
      }
    }

    async function undoDirectEdit() {
      const statusEl = $('occBuildStatus');
      if (!directEditHistory.length) return null;
      const prev = directEditHistory.pop();
      if ($('occPreviewStepInput') && prev.stepPath) $('occPreviewStepInput').value = prev.stepPath;
      if (prev.mesh && Array.isArray(prev.mesh.positions)) {
        lastLoadedMesh = prev.mesh;
        viewer?.setMesh(prev.mesh);
        updateHud(prev.mesh, null);
      } else if (prev.stepPath) {
        await previewExistingStep(prev.stepPath);
      }
      syncPickModeButtons();
      if (statusEl) statusEl.textContent = `↩ 已撤销上一步直接建模（${prev.label}），恢复至前一版本 STEP。`;
      return prev;
    }

    function refreshParamsPanel(resolvedValues) {
      const body = $('occParamsBody');
      if (!body || !icad) return [];
      let parsed = null;
      try {
        parsed = JSON.parse(String(getInstructionText() || '').trim() || '{}');
      } catch (_e) {
        parsed = null;
      }
      const entries = icad.extractParamEntries(parsed);
      body.innerHTML = icad.renderParamsTableHtml(entries, resolvedValues);
      return entries;
    }

    function insertParametricPreset() {
      if (!icad) return null;
      const txt = JSON.stringify(icad.PARAMETRIC_FLANGE_PRESET, null, 2);
      setInstructionText(txt);
      refreshParamsPanel();
      const st = $('occParamsStatus');
      if (st) st.textContent = '已载入参数化法兰示例（改 D 或 T 自动联动 PCD / R_OUT / BORE_D），点击「⚡ 参数联动重建 3D」立即生成！';
      return icad.PARAMETRIC_FLANGE_PRESET;
    }

    async function applyParametricRebuild() {
      const st = $('occParamsStatus');
      if (!icad) return null;
      let instr = null;
      try {
        instr = JSON.parse(String(getInstructionText() || '').trim());
      } catch (err) {
        if (st) st.textContent = `当前建模指令 JSON 解析失败：${err.message || err}`;
        return null;
      }
      const body = $('occParamsBody');
      const edits = {};
      if (body && typeof body.querySelectorAll === 'function') {
        body.querySelectorAll('input[data-param-name]').forEach((inp) => {
          const nm = inp.getAttribute('data-param-name');
          if (nm) edits[nm] = inp.value;
        });
      }
      const updated = icad.applyParamEditsToInstruction(instr, edits);
      try {
        const resp = await fetchFn('/api/workbench/params/evaluate', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ instruction: updated }),
        });
        const evalData = await resp.json();
        if (!resp.ok || evalData.detail) {
          if (st) st.textContent = `参数方程校验失败：${evalData.detail || resp.status}`;
          return null;
        }
        setInstructionText(JSON.stringify(updated, null, 2));
        refreshParamsPanel(evalData.resolved_params || {});
        if (st) {
          const pairs = Object.entries(evalData.resolved_params || {}).map(([k, v]) => `${k}=${v}`).join(' · ');
          st.textContent = `✅ 参数方程求值通过：${pairs}，正在重建 3D 实体…`;
        }
        return await buildWithOpenCascade(updated);
      } catch (err) {
        if (st) st.textContent = `参数求值请求失败：${err.message || err}`;
        return null;
      }
    }

    async function loadDemoMechanism(preset) {
      const sel = String(preset || $('occMechanismPresetSelect')?.value || 'slider_crank').trim();
      const statusEl = $('occBuildStatus');
      const ticket = beginRequest();
      setBusy(true);
      if (statusEl) statusEl.textContent = `正在通过 SciPy 3D GCS 求解闭环机构（${sel}）并执行全周期 3D 碰撞扫掠…`;
      try {
        const resp = await fetchFn('/api/workbench/mechanism/build', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ demo_preset: sel, check_collision: true, collision_samples: 12 }),
        });
        const data = await resp.json();
        if (ticket !== requestId) return null;
        if (!resp.ok || data.detail) {
          if (statusEl) statusEl.textContent = `闭环机构仿真失败：${data.detail || resp.status}`;
          return null;
        }
        return await showBuild(data, ticket);
      } catch (err) {
        if (ticket === requestId && statusEl) statusEl.textContent = `闭环机构请求失败：${err.message || err}`;
        return null;
      } finally {
        if (ticket === requestId) setBusy(false);
      }
    }

    function toggleMotionPlay() {
      const next = !(viewer?.isPlaying?.());
      const active = viewer?.setPlaying ? viewer.setPlaying(next) : false;
      const btn = $('occMotionPlayBtn');
      if (btn) btn.textContent = active ? '⏸ 暂停' : '▶ 播放';
      return active;
    }

    async function runDemoTopologyOpt(preset, volumeFraction) {
      const sel = String(preset || $('occTopoPresetSelect')?.value || 'cantilever_beam').trim();
      const rawVf = volumeFraction !== undefined ? Number(volumeFraction) : Number($('occTopoVfracInput')?.value || 0.45);
      const vf = Number.isFinite(rawVf) ? Math.max(0.20, Math.min(0.80, rawVf)) : 0.45;
      const statusEl = $('occBuildStatus');
      const ticket = beginRequest();
      setBusy(true);
      if (statusEl) statusEl.textContent = `正在运行纯开源 3D SIMP 轻量拓扑优化（${sel}，留重 ${Math.round(vf * 100)}%）并重构水密 STEP…`;
      try {
        const resp = await fetchFn('/api/workbench/topology/optimize', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ preset: sel, volume_fraction: vf, export_step: true }),
        });
        const data = await resp.json();
        if (ticket !== requestId) return null;
        if (!resp.ok || data.detail) {
          if (statusEl) statusEl.textContent = `3D 拓扑优化失败：${data.detail || resp.status}`;
          return null;
        }
        return await showBuild(data, ticket);
      } catch (err) {
        if (ticket === requestId && statusEl) statusEl.textContent = `3D 拓扑优化请求失败：${err.message || err}`;
        return null;
      } finally {
        if (ticket === requestId) setBusy(false);
      }
    }

    $('occLoadMechanismBtn')?.addEventListener('click', () => loadDemoMechanism());
    $('occMotionPlayBtn')?.addEventListener('click', () => toggleMotionPlay());
    $('occRunTopoBtn')?.addEventListener('click', () => runDemoTopologyOpt());

    $('occParamsRefreshBtn')?.addEventListener('click', () => refreshParamsPanel());
    $('occParamsInsertPresetBtn')?.addEventListener('click', () => insertParametricPreset());
    $('occParamsApplyBtn')?.addEventListener('click', () => applyParametricRebuild());
    refreshParamsPanel();

    function exportScreenshotPng(scaleFactor = 2) {
      const statusEl = $('occBuildStatus');
      const sc = viewer?.getScene?.();
      if (!viewer || !sc) {
        if (statusEl) statusEl.textContent = '请先建模或加载一个 3D 模型再导出高清截图。';
        return '';
      }
      const url = viewer.exportScreenshotDataUrl(scaleFactor);
      if (!url) {
        if (statusEl) statusEl.textContent = '当前环境不支持 3D 视窗导出 PNG。';
        return '';
      }
      const rawName = String(lastBuild?.assembly_name || lastBuild?.name || sc.name || 'AIMR_3D_View').replace(/[^A-Za-z0-9_\u4e00-\u9fff.-]+/g, '_');
      if (typeof doc.createElement === 'function') {
        const a = doc.createElement('a');
        a.href = url;
        a.download = `${rawName}_3D.png`;
        if (typeof a.click === 'function') a.click();
      }
      if (statusEl) statusEl.textContent = `已导出高清 3D 截图：${rawName}_3D.png（${scaleFactor}× 分辨率，含坐标轴与测距/干涉标注）。`;
      return url;
    }

    $('occScreenshotBtn')?.addEventListener('click', () => exportScreenshotPng(2));
    $('occClashToggleBtn')?.addEventListener('click', () => {
      const btn = $('occClashToggleBtn');
      const nextOn = !(btn?.dataset?.active === '1');
      const sc = viewer?.getScene?.();
      const cnt = Array.isArray(sc?.clash_overlays) ? sc.clash_overlays.length : 0;
      viewer?.setShowClashes(nextOn);
      if (btn) {
        btn.dataset.active = nextOn ? '1' : '0';
        btn.textContent = nextOn ? `🔴 干涉高亮 (${cnt})` : `⚪ 显示干涉 (${cnt})`;
      }
    });

    return {
      buildWithOpenCascade,
      repairLastBuildWithAI,
      reverifyCurrentStep,
      renderAcceptanceCard,
      setBuildBlocked(blocked) {
        buildBlocked = Boolean(blocked);
        if ($('occBuildBtn')) $('occBuildBtn').disabled = viewerBusy || buildBlocked;
        if ($('occRepairByDeviationBtn')) $('occRepairByDeviationBtn').disabled = viewerBusy || buildBlocked;
      },
      showBuild,
      previewExistingStep,
      importExternalStepFile,
      runQuickDfm,
      runQuickDrawing,
      generateCurrentAssemblyDrawing,
      exportScreenshotPng,
      setShowClashes: (on) => viewer?.setShowClashes(on),
      loadDemoAssembly,
      loadDemoMechanism,
      runDemoTopologyOpt,
      toggleMotionPlay,
      setView: (v) => viewer?.setView(v),
      setMode: (m) => viewer?.setMode(m),
      setSection: (a, r) => viewer?.setSection(a, r),
      setExplode: (f) => viewer?.setExplode(f),
      setMotion: (f) => viewer?.setMotion(f),
      setMeasureMode: (on) => {
        const r = viewer?.setMeasureMode(on);
        syncPickModeButtons();
        return r;
      },
      setPickMode: (m) => {
        const r = viewer?.setPickMode(m);
        syncPickModeButtons();
        return r;
      },
      getTopologySelection: () => viewer?.getTopologySelection?.() || { face: null, edges: [] },
      applyDirectEdit,
      undoDirectEdit,
      refreshParamsPanel,
      insertParametricPreset,
      applyParametricRebuild,
      isBusy: () => viewerBusy,
      resetForDraft() {
        beginRequest();
        setBusy(false);
        if ($('occPreviewStepInput')) $('occPreviewStepInput').value = '';
        if ($('occBuildStatus')) $('occBuildStatus').textContent = '历史参数已载入，等待重新建模。';
      },
      getLastBuild: () => lastBuild,
    };
  }

  return {
    VIEW_PRESETS,
    mat4Multiply,
    mat4Perspective,
    mat4LookAt,
    computeCameraPose,
    projectPoint3D,
    computeMeasurement,
    computeClipPlane,
    computeExplodedOffset,
    computeMotionOffset,
    computePartOffset,
    interpolateMechanismMat4,
    sampleMechanismStation,
    computePartMatrix,
    normalizeSceneData,
    parseAsciiStl,
    summarizeMesh,
    renderAssemblyPartsHtml,
    createViewer3D,
    mountOccViewerPanel,
  };
});
