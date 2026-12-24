'use strict';

const assert = require('assert');
const mod = require('../web/workbench/viewer-3d.js');

let passed = 0;
function check(name, fn) {
  fn();
  passed += 1;
}

check('mat4Perspective & mat4LookAt produce finite 4x4 WebGL matrices', () => {
  const proj = mod.mat4Perspective(Math.PI / 4, 1.6, 0.1, 1000);
  const view = mod.mat4LookAt([100, -100, 80], [0, 0, 0], [0, 0, 1]);
  const mvp = mod.mat4Multiply(proj, view);
  assert.strictEqual(mvp.length, 16);
  for (let i = 0; i < 16; i += 1) {
    assert.ok(Number.isFinite(mvp[i]), `mvp[${i}] must be finite`);
  }
});

check('computeCameraPose frames bounding box cleanly for all view presets', () => {
  for (const [key, preset] of Object.entries(mod.VIEW_PRESETS)) {
    const pose = mod.computeCameraPose([0, 0, 0, 68, 68, 120], { yaw: preset.yaw, pitch: preset.pitch, zoom: 1.0 });
    assert.deepStrictEqual(pose.target, [34, 34, 60]);
    const dist = Math.hypot(pose.eye[0] - 34, pose.eye[1] - 34, pose.eye[2] - 60);
    assert.ok(dist > 100, `preset ${key} camera should sit outside bounding sphere`);
  }
});

check('parseAsciiStl extracts triangles, normals & bounding box', () => {
  const stl = `solid tri
facet normal 0 0 1
  outer loop
    vertex 0 0 0
    vertex 10 0 0
    vertex 0 20 5
  endloop
endfacet
endsolid tri`;
  const mesh = mod.parseAsciiStl(stl);
  assert.strictEqual(mesh.triangle_count, 1);
  assert.deepStrictEqual(mesh.bbox_mm, [10, 20, 5]);
  assert.strictEqual(mesh.positions.length, 9);
});

check('summarizeMesh formats bbox, volume, mass & triangle count', () => {
  const txt = mod.summarizeMesh({
    bbox_mm: [68, 68, 120],
    volume_mm3: 372593.2,
    mass_kg: 2.9249,
    triangle_count: 2781,
    edge_segment_count: 144,
  });
  assert.ok(txt.includes('68.00 × 68.00 × 120.00'));
  assert.ok(txt.includes('2.9249 kg'));
  assert.ok(txt.includes('2781'));
});

check('mountOccViewerPanel runs OpenCASCADE build -> loads mesh -> syncs downstream inputs', async () => {
  const els = {};
  const makeEl = (id, value = '') => {
    const listeners = {};
    const el = {
      id, value, textContent: '', innerHTML: '', width: 520, height: 320,
      getContext: (kind) => (kind === '2d' ? { fillStyle: '', font: '', fillRect: () => {}, fillText: () => {} } : null),
      addEventListener: (ev, fn) => { listeners[ev] = fn; },
    };
    els[id] = el;
    return el;
  };
  ['occViewerCanvas', 'occViewerHud', 'occDownloadLinks', 'occBuildStatus', 'occBuildBtn',
   'occPreviewStepInput', 'occPreviewStepBtn', 'occViewIsoBtn', 'occViewFrontBtn',
   'occViewTopBtn', 'occViewLeftBtn', 'occModeSelect',
   'caseDfmStepPath', 'gdtStepPathInput', 'gdtPartNameInput', 'relScanDir'].forEach((id) => makeEl(id));

  const fakeFetch = async (url) => {
    if (url.endsWith('/occ-build')) {
      return {
        ok: true,
        json: async () => ({
          build_id: 'OCC_MOCK_01',
          name: 'Demo_Bracket',
          relative_step_path: 'occ_builds/OCC_MOCK_01/Demo_Bracket.step',
          relative_build_dir: 'occ_builds/OCC_MOCK_01',
          urls: { step: '/s', stl: '/t', mesh_json: '/m', flat_dxf: '/d' },
          manufacturing: { mass_properties: { volume_mm3: 10070, mass_kg: 0.0785 } },
        }),
      };
    }
    if (url === '/m' || url.endsWith('/preview-step')) {
      return {
        ok: true,
        json: async () => ({
          source_file: 'Demo_Bracket.step',
          bounds_mm: [0, 0, 0, 62, 42, 50],
          bbox_mm: [62, 42, 50],
          volume_mm3: 10070,
          mass_kg: 0.0785,
          triangle_count: 120,
          edge_segment_count: 48,
          positions: [0, 0, 0, 1, 0, 0, 0, 1, 0],
          normals: [0, 0, 1, 0, 0, 1, 0, 0, 1],
          edges: [0, 0, 0, 1, 0, 0],
        }),
      };
    }
    throw new Error('Unexpected URL ' + url);
  };

  const ctrl = mod.mountOccViewerPanel({
    document: { getElementById: (id) => els[id] || null },
    fetch: fakeFetch,
    getInstructionText: () => JSON.stringify({ version: '2.0', unit: 'mm', name: 'Demo_Bracket', features: [] }),
  });

  const rep = await ctrl.buildWithOpenCascade();
  assert.strictEqual(rep.build_id, 'OCC_MOCK_01');
  assert.strictEqual(els.caseDfmStepPath.value, 'occ_builds/OCC_MOCK_01/Demo_Bracket.step');
  assert.strictEqual(els.relScanDir.value, 'occ_builds/OCC_MOCK_01');
  assert.ok(els.occDownloadLinks.innerHTML.includes('下载 1:1 激光 DXF'));

  const mesh = await ctrl.previewExistingStep('occ_builds/OCC_MOCK_01/Demo_Bracket.step');
  assert.strictEqual(mesh.triangle_count, 120);
});

setTimeout(() => {
  console.log(`test_workbench_occ_viewer_ui.cjs PASS (${passed}/5 assertions)`);
}, 20);
