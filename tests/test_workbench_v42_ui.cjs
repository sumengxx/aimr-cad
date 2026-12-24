'use strict';

const assert = require('assert');
const batch = require('../web/workbench/batch-parts.js');
const viewer = require('../web/workbench/viewer-3d.js');

let passed = 0;
function check(name, fn) {
  const r = fn();
  if (r && typeof r.then === 'function') {
    return r.then(() => { passed += 1; });
  }
  passed += 1;
  return Promise.resolve();
}

(async () => {
  await check('detectCotsShortcut detects ISO/GB standard nuts, bolts & bearings and ignores custom bodies', () => {
    const m16 = batch.detectCotsShortcut('Hexagon Nut ISO 4034 - M16 - C', '6');
    assert.strictEqual(m16.family, 'hex_nut');
    assert.strictEqual(m16.spec, 'M16');

    const shcs = batch.detectCotsShortcut('GB/T 70.1 内六角螺钉 M8x25', '12');
    assert.strictEqual(shcs.family, 'socket_head_cap_screw');
    assert.strictEqual(shcs.spec, 'M8');
    assert.strictEqual(shcs.length_mm, 25);

    const brg = batch.detectCotsShortcut('SKF Bearing 30211', '3');
    assert.strictEqual(brg.family, 'rolling_bearing');
    assert.strictEqual(brg.spec, '30211');

    assert.strictEqual(batch.detectCotsShortcut('1.Body Valve Cast Iron', '1'), null);
  });

  await check('groupRegionsByPart merges scattered views sharing the same part_number into multi-box groups', () => {
    const regs = [
      {part_number: '1', name: '1.Body', quantity: 1, selected: true, box: {x: 0.01, y: 0.02, w: 0.25, h: 0.30}},
      {part_number: '1', name: '1.Body', quantity: 1, selected: true, box: {x: 0.01, y: 0.36, w: 0.25, h: 0.50}},
      {part_number: '1', name: '1.Body', quantity: 1, selected: true, box: {x: 0.28, y: 0.36, w: 0.22, h: 0.45}},
      {part_number: '6', name: 'Hexagon Nut ISO 4034 M16', quantity: 6, selected: true, box: {x: 0.60, y: 0.10, w: 0.20, h: 0.25}},
    ];
    const groups = batch.groupRegionsByPart(regs);
    assert.strictEqual(groups.length, 2);
    assert.strictEqual(groups[0].part_number, '1');
    assert.strictEqual(groups[0].boxes.length, 3);
    assert.strictEqual(groups[1].part_number, '6');
    assert.strictEqual(groups[1].boxes.length, 1);
    assert.strictEqual(groups[1].cots_shortcut.spec, 'M16');

    const payload = batch.buildCropBatchPayload(regs, 1, {auto_upscale: true});
    assert.strictEqual(payload.auto_upscale, true);
    assert.strictEqual(payload.items.length, 2);
    assert.strictEqual(payload.items[0].boxes.length, 3);
    assert.strictEqual(payload.items[1].boxes, undefined);
  });

  await check('createQueueItems surfaces multi-view count, 2x HD factor & COTS shortcut tag', () => {
    const q = batch.createQueueItems({
      items: [
        {part_number: '1', name: '1.Body', quantity: 1, read_id: 'r1', view_count: 3, upscale_factor: 2.0, box: {x: 0.01, y: 0.01, w: 0.2, h: 0.3}},
        {part_number: '6', name: 'Hexagon Nut ISO 4034 M16', quantity: 6, read_id: 'r2', view_count: 1, upscale_factor: 2.0, box: {x: 0.5, y: 0.1, w: 0.2, h: 0.2}},
      ],
    });
    assert.strictEqual(q[0].view_count, 3);
    assert.ok(q[0].message.includes('合并 3 视图'));
    assert.ok(q[0].message.includes('2×高清'));
    assert.ok(q[1].message.includes('可直调国标库(M16)'));
  });

  await check('viewer-3d renders thread-engagement badge separately from structural clearance OK', () => {
    const mesh = {
      assembly_name: 'Demo_Feed_Check_Valve_24pcs',
      bounds: [-103, -103, 0, 161, 103, 385],
      bbox_mm: [264, 206, 385],
      total_mass_kg: 31.538,
      triangle_count: 12000,
      interference_free: true,
      interference_status: 'CLEARANCE_OK', failed_pairs: [], thread_candidates: [],
      interferences: [],
      thread_engagement_count: 18,
      thread_engagements: Array.from({length: 18}, (_, i) => ({part_a_id: 'body', part_b_id: `stud_${i}`, volume_mm3: 356})),
      parts: [
        {id: 'body', name: '1. 阀体', color: [0.1, 0.8, 0.9], mass_kg: 19.4, positions: [], normals: [], edges: []},
      ],
    };
    const sum = viewer.summarizeMesh(mesh);
    assert.ok(sum.includes('零干涉'));
    assert.ok(sum.includes('螺纹配合 18 处'));

    const sc = viewer.normalizeSceneData(mesh);
    assert.strictEqual(sc.thread_engagement_count, 18);
    const html = viewer.renderAssemblyPartsHtml(sc, null);
    assert.ok(html.includes('零干涉'));
    assert.ok(html.includes('螺纹配合 18 处'));
    assert.ok(html.includes('未校验牙型'));
  });

  await check('mountOccViewerPanel wires occLoadValveAsmBtn to feed_check_valve preset', async () => {
    const els = {};
    const makeEl = (id) => {
      const listeners = {};
      const el = {
        id, value: '', textContent: '', innerHTML: '', hidden: false, disabled: false, dataset: {},
        width: 520, height: 340,
        getContext: () => null,
        addEventListener: (ev, fn) => { listeners[ev] = fn; },
        querySelectorAll: () => [],
        _listeners: listeners,
      };
      els[id] = el;
      return el;
    };
    ['occViewerCanvas', 'occViewerHud', 'occBuildStatus', 'occLoadDemoAsmBtn', 'occLoadValveAsmBtn', 'occExplodeWrap', 'occAssemblyPartsBar'].forEach(makeEl);

    let lastPreset = null;
    const fakeFetch = async (url, opts) => {
      if (url.endsWith('/occ-assembly/build')) {
        lastPreset = JSON.parse(opts.body).demo_preset;
        return {
          ok: true,
          json: async () => ({
            assembly_id: 'ASM_FCV_TEST',
            assembly_name: 'Demo_Feed_Check_Valve_24pcs',
            part_count: 24,
            total_mass_kg: 31.538,
            interference_free: true,
            interference_status: 'CLEARANCE_OK', failed_pairs: [], thread_candidates: [],
            interferences: [],
            thread_engagement_count: 18,
            urls: {step: '/fcv.step', mesh_json: '/fcv.mesh.json'},
          }),
        };
      }
      return {
        ok: true,
        json: async () => ({
          assembly_name: 'Demo_Feed_Check_Valve_24pcs',
          bounds: [-103, -103, 0, 161, 103, 385],
          bbox_mm: [264, 206, 385],
          total_mass_kg: 31.538,
          interference_free: true,
          interference_status: 'CLEARANCE_OK', failed_pairs: [], thread_candidates: [],
          interferences: [],
          thread_engagement_count: 18,
          parts: [{id: 'body', name: '1. 阀体', color: [0.1, 0.8, 0.9], positions: [], normals: [], edges: []}],
        }),
      };
    };

    viewer.mountOccViewerPanel({
      document: {getElementById: (id) => els[id] || null},
      fetch: fakeFetch,
    });
    assert.strictEqual(typeof els.occLoadValveAsmBtn._listeners.click, 'function');
    await els.occLoadValveAsmBtn._listeners.click();
    assert.strictEqual(lastPreset, 'feed_check_valve');
    assert.ok(els.occBuildStatus.textContent.includes('螺纹配合 18 处'));
  });

  console.log(`test_workbench_v42_ui.cjs PASS (${passed}/5 assertions)`);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
