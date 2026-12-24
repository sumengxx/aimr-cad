'use strict';

const assert = require('assert');
const mod = require('../web/workbench/viewer-3d.js');

let passed = 0;
function check(name, fn) {
  const res = fn();
  if (res && typeof res.then === 'function') {
    return res.then(() => { passed += 1; });
  }
  passed += 1;
  return Promise.resolve();
}

(async () => {
  await check('computeMeasurement computes exact 3D Euclidean distance and deltas', () => {
    const m = mod.computeMeasurement([10, 20, 5], [13, 24, 5]);
    assert.strictEqual(m.distance_mm, 5);
    assert.strictEqual(m.dx_mm, 3);
    assert.strictEqual(m.dy_mm, 4);
    assert.strictEqual(m.dz_mm, 0);
    assert.strictEqual(mod.computeMeasurement(null, [1, 2, 3]), null);
  });

  await check('computeClipPlane generates exact XYZ cut plane normals & cut_mm', () => {
    const b = [0, -20, 10, 100, 60, 90];
    const off = mod.computeClipPlane(b, 'none', 0.5);
    assert.strictEqual(off.enabled, false);

    const cx = mod.computeClipPlane(b, 'x', 0.25);
    assert.strictEqual(cx.enabled, true);
    assert.deepStrictEqual(cx.normal, [1, 0, 0]);
    assert.strictEqual(cx.cut_mm, 25);

    const cz = mod.computeClipPlane(b, 'z', 0.5);
    assert.deepStrictEqual(cz.normal, [0, 0, 1]);
    assert.strictEqual(cz.cut_mm, 50);
  });

  await check('computeExplodedOffset scales explode_vector safely within 0..1.5', () => {
    const p = { explode_vector: [10, -20, 40] };
    assert.deepStrictEqual(mod.computeExplodedOffset(p, 0), [0, 0, 0]);
    assert.deepStrictEqual(mod.computeExplodedOffset(p, 0.5), [5, -10, 20]);
    assert.deepStrictEqual(mod.computeExplodedOffset(p, 2.0), [15, -30, 60]);
  });

  await check('normalizeSceneData distinguishes single-part mesh vs multi-part assembly', () => {
    const single = mod.normalizeSceneData({
      part_name: 'Flange',
      bounds_mm: [0, 0, 0, 50, 50, 10],
      positions: [0, 0, 0, 1, 0, 0, 0, 1, 0],
      normals: [0, 0, 1, 0, 0, 1, 0, 0, 1],
      edges: [],
    });
    assert.strictEqual(single.isAssembly, false);
    assert.strictEqual(single.parts.length, 1);

    const asm = mod.normalizeSceneData({
      assembly_name: 'Shaft_Asm',
      bounds: [-62, -62, 0, 62, 62, 90],
      bbox_mm: [124, 124, 90],
      total_mass_kg: 2.0735,
      interference_free: true,
      interference_status: 'CLEARANCE_OK', failed_pairs: [], thread_candidates: [],
      interferences: [],
      parts: [
        { id: 'shaft', name: 'Shaft', color: [0.5, 0.6, 0.7], positions: [0, 0, 0], normals: [0, 0, 1], edges: [], explode_vector: [0, 0, -40] },
        { id: 'hub', name: 'Hub', color: [0.1, 0.7, 0.5], positions: [0, 0, 10], normals: [0, 0, 1], edges: [], explode_vector: [0, 0, 40] },
      ],
    });
    assert.strictEqual(asm.isAssembly, true);
    assert.strictEqual(asm.parts.length, 2);
  });

  await check('projectPoint3D maps 3D point through MVP into finite canvas coordinates', () => {
    const proj = mod.mat4Perspective(Math.PI * 0.25, 1.5, 1, 1000);
    const view = mod.mat4LookAt([100, -100, 80], [0, 0, 0], [0, 0, 1]);
    const mvp = mod.mat4Multiply(proj, view);
    const pt = mod.projectPoint3D([0, 0, 0], mvp, 600, 400);
    assert.strictEqual(pt.visible, true);
    assert.ok(Math.abs(pt.x - 300) < 1.0);
    assert.ok(Math.abs(pt.y - 200) < 1.0);
  });

  await check('renderAssemblyPartsHtml shows clash badges and escapes XSS payloads', () => {
    const cleanHtml = mod.renderAssemblyPartsHtml({
      isAssembly: true,
      interference_free: true,
      interference_status: 'CLEARANCE_OK', failed_pairs: [], thread_candidates: [],
      interferences: [],
      parts: [{ id: 'p1', name: '<img src=x onerror=alert(1)>', color: [0.2, 0.6, 0.8], mass_kg: 0.5 }],
    }, 'p1');
    assert.ok(cleanHtml.includes('零干涉'));
    assert.ok(!cleanHtml.includes('<img src=x'), 'must escape HTML in part names');
    assert.ok(cleanHtml.includes('&lt;img src=x'));

    const clashHtml = mod.renderAssemblyPartsHtml({
      isAssembly: true,
      interference_free: false,
      interferences: [{ part_a_name: 'A', part_b_name: 'B', volume_mm3: 2000 }],
      parts: [{ id: 'a', name: 'A', color: [1, 0, 0] }],
    }, null);
    assert.ok(clashHtml.includes('检出 1 处干涉'));
    assert.ok(clashHtml.includes('2000 mm³'));
  });

  await check('mountOccViewerPanel drives demo assembly, explode slider, section plane & measure mode', async () => {
    const els = {};
    const makeEl = (id, value = '') => {
      const listeners = {};
      const el = {
        id, value, textContent: '', innerHTML: '', hidden: false, disabled: false,
        dataset: {}, width: 520, height: 340,
        getContext: (kind) => (kind === '2d' ? {
          fillStyle: '', strokeStyle: '', lineWidth: 1, font: '', textAlign: '', textBaseline: '',
          clearRect: () => {}, fillRect: () => {}, fillText: () => {},
          beginPath: () => {}, arc: () => {}, fill: () => {}, stroke: () => {},
          moveTo: () => {}, lineTo: () => {}, save: () => {}, restore: () => {},
          setLineDash: () => {}, measureText: (t) => ({ width: t.length * 7 }),
        } : null),
        addEventListener: (ev, fn) => { listeners[ev] = fn; },
        querySelectorAll: () => [],
        _listeners: listeners,
      };
      els[id] = el;
      return el;
    };
    [
      'occViewerCanvas', 'occViewerOverlay', 'occViewerHud', 'occDownloadLinks', 'occBuildStatus',
      'occLoadDemoAsmBtn', 'occSectionAxis', 'occSectionSlider', 'occSectionLabel',
      'occExplodeWrap', 'occExplodeSlider', 'occExplodeLabel', 'occAssemblyPartsBar',
      'occMeasureToggleBtn', 'occMeasureClearBtn', 'occMeasureReadout',
    ].forEach((id) => makeEl(id));
    els.occExplodeWrap.hidden = true;
    els.occAssemblyPartsBar.hidden = true;

    const fakeFetch = async (url) => {
      if (url.endsWith('/occ-assembly/build')) {
        return {
          ok: true,
          json: async () => ({
            assembly_id: 'ASM_TEST_01',
            assembly_name: 'Demo_Coaxial_Shaft_Bearing_Housing',
            part_count: 3,
            total_mass_kg: 2.0735,
            interference_free: true,
            interference_status: 'CLEARANCE_OK', failed_pairs: [], thread_candidates: [],
            interferences: [],
            urls: { step: '/asm.step', mesh_json: '/asm.mesh.json' },
          }),
        };
      }
      if (url === '/asm.mesh.json') {
        return {
          ok: true,
          json: async () => ({
            format: 'aimr_occ_assembly_mesh_v1',
            assembly_name: 'Demo_Coaxial_Shaft_Bearing_Housing',
            bounds: [-62, -62, 0, 62, 62, 90],
            bbox_mm: [124, 124, 90],
            total_mass_kg: 2.0735,
            triangle_count: 2812,
            edge_segment_count: 420,
            interference_free: true,
            interference_status: 'CLEARANCE_OK', failed_pairs: [], thread_candidates: [],
            interferences: [],
            parts: [
              { id: 'shaft', name: '45# 阶梯轴', color: [0.6, 0.7, 0.8], mass_kg: 1.2, positions: [0, 0, 0, 1, 0, 0, 0, 1, 0], normals: [0, 0, 1, 0, 0, 1, 0, 0, 1], edges: [], explode_vector: [0, 0, -50] },
              { id: 'bearing', name: '6208 轴承', color: [0.2, 0.7, 0.9], mass_kg: 0.4, positions: [0, 0, 20, 1, 0, 20, 0, 1, 20], normals: [0, 0, 1, 0, 0, 1, 0, 0, 1], edges: [], explode_vector: [0, 0, 10] },
              { id: 'housing', name: '6061 法兰座', color: [0.1, 0.7, 0.5], mass_kg: 0.47, positions: [0, 0, 16, 1, 0, 16, 0, 1, 16], normals: [0, 0, 1, 0, 0, 1, 0, 0, 1], edges: [], explode_vector: [0, 0, 50] },
            ],
          }),
        };
      }
      throw new Error('Unexpected URL ' + url);
    };

    const ctrl = mod.mountOccViewerPanel({
      document: { getElementById: (id) => els[id] || null },
      fetch: fakeFetch,
    });

    const asm = await ctrl.loadDemoAssembly('shaft_bearing_flange');
    assert.strictEqual(asm.assembly_id, 'ASM_TEST_01');
    assert.strictEqual(els.occExplodeWrap.hidden, false);
    assert.strictEqual(els.occAssemblyPartsBar.hidden, false);
    assert.ok(els.occAssemblyPartsBar.innerHTML.includes('零干涉'));
    assert.ok(els.occViewerHud.textContent.includes('装配 (3 件)'));

    const clip = ctrl.setSection('z', 0.5);
    assert.strictEqual(clip.enabled, true);
    assert.strictEqual(clip.cut_mm, 45);

    ctrl.setExplode(0.8);
    assert.strictEqual(ctrl.setMeasureMode(true), true);
    assert.strictEqual(ctrl.setMeasureMode(false), false);
  });

  console.log(`test_workbench_occ_viewer_v41_ui.cjs PASS (${passed}/7 assertions)`);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
