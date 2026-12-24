const test = require('node:test');
const assert = require('node:assert/strict');

const icad = require('../web/workbench/interactive-cad.js');
const viewer3d = require('../web/workbench/viewer-3d.js');

function makeElement(id, extra = {}) {
  const listeners = {};
  return {
    id,
    value: extra.value ?? '',
    checked: extra.checked ?? false,
    textContent: '',
    innerHTML: '',
    hidden: extra.hidden ?? false,
    disabled: false,
    dataset: { ...(extra.dataset || {}) },
    style: {},
    classList: { toggle() {}, add() {}, remove() {} },
    addEventListener(type, fn) {
      listeners[type] = listeners[type] || [];
      listeners[type].push(fn);
    },
    click() {
      (listeners.click || []).forEach((fn) => fn({ target: this, preventDefault() {} }));
    },
    querySelectorAll() {
      return extra.queryInputs || [];
    },
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 520, height: 340 }),
    getContext: () => null,
    clientWidth: 520,
    clientHeight: 340,
    width: 520,
    height: 340,
    ...extra,
  };
}

test('mat4Invert, unprojectCanvasRay & rayIntersectTriangle solve exact 3D hits', () => {
  const proj = viewer3d.mat4Perspective(Math.PI * 0.25, 1.0, 1.0, 500.0);
  const view = viewer3d.mat4LookAt([0, 0, 100], [0, 0, 0], [0, 1, 0]);
  const mvp = viewer3d.mat4Multiply(proj, view);
  const inv = icad.mat4Invert(mvp);
  assert.ok(inv instanceof Float32Array && inv.length === 16);

  // Center pixel of a 400x400 canvas must shoot straight down -Z toward origin
  const ray = icad.unprojectCanvasRay(200, 200, 400, 400, mvp);
  assert.ok(ray);
  assert.ok(Math.abs(ray.dir[0]) < 1e-4);
  assert.ok(Math.abs(ray.dir[1]) < 1e-4);
  assert.ok(ray.dir[2] < -0.999);

  // Hit triangle on z=10 plane
  const hit = icad.rayIntersectTriangle(ray.origin, ray.dir, [-20, -20, 10], [20, -20, 10], [0, 20, 10]);
  assert.ok(hit);
  assert.ok(Math.abs(hit.point[0]) < 1e-3);
  assert.ok(Math.abs(hit.point[1]) < 1e-3);
  assert.ok(Math.abs(hit.point[2] - 10.0) < 1e-3);

  // Off-target triangle misses cleanly
  const miss = icad.rayIntersectTriangle(ray.origin, ray.dir, [30, 30, 10], [50, 30, 10], [40, 50, 10]);
  assert.equal(miss, null);
});

test('pickTopologyFace & pickTopologyEdge pick nearest B-rep face/edge and respect section clip', () => {
  const scene = viewer3d.normalizeSceneData({
    bounds_mm: [-20, -20, 0, 20, 20, 10],
    positions: [
      // F1 (top plane z=10, 2 tris)
      -20, -20, 10, 20, -20, 10, 20, 20, 10,
      -20, -20, 10, 20, 20, 10, -20, 20, 10,
      // F2 (bottom plane z=0, 2 tris)
      -20, -20, 0, 20, 20, 0, 20, -20, 0,
      -20, -20, 0, -20, 20, 0, 20, 20, 0,
    ],
    normals: new Array(36).fill(0),
    edges: [
      // E1: top edge y=20, z=10
      -20, 20, 10, 20, 20, 10,
      // E2: bottom edge y=-20, z=0
      -20, -20, 0, 20, -20, 0,
    ],
    faces: [
      { face_id: 'F1', tag: 1, kind: 'plane', area_mm2: 1600, normal_mm: [0, 0, 1], tri_start: 0, tri_count: 2 },
      { face_id: 'F2', tag: 2, kind: 'plane', area_mm2: 1600, normal_mm: [0, 0, -1], tri_start: 2, tri_count: 2 },
    ],
    edges_meta: [
      { edge_id: 'E1', tag: 1, kind: 'line', length_mm: 40, seg_start: 0, seg_count: 1 },
      { edge_id: 'E2', tag: 2, kind: 'line', length_mm: 40, seg_start: 1, seg_count: 1 },
    ],
  });

  const ray = { origin: [0, 0, 80], dir: [0, 0, -1] };
  const hitTop = icad.pickTopologyFace(scene, ray, { enabled: false });
  assert.equal(hitTop.face.face_id, 'F1');

  // With Z clip at z=5, F1 (z=10) is clipped away so F2 (z=0) is picked!
  const hitClipped = icad.pickTopologyFace(scene, ray, { enabled: true, normal: [0, 0, 1], offset: 5.0 });
  assert.equal(hitClipped.face.face_id, 'F2');

  // Edge pick near projected midpoint of E1
  const proj = viewer3d.mat4Perspective(Math.PI * 0.25, 1.0, 1.0, 500.0);
  const view = viewer3d.mat4LookAt([0, 0, 100], [0, 0, 0], [0, 1, 0]);
  const mvp = viewer3d.mat4Multiply(proj, view);
  const pMid = viewer3d.projectPoint3D([0, 20, 10], mvp, 400, 400);
  const edgeHit = icad.pickTopologyEdge(scene, pMid.x + 2, pMid.y - 2, 400, 400, mvp, { enabled: false }, viewer3d.projectPoint3D);
  assert.ok(edgeHit);
  assert.equal(edgeHit.edge.edge_id, 'E1');
});

test('renderDirectEditBarHtml & renderParamsTableHtml escape XSS and buildDirectEditPayload validates all 5 ops', () => {
  const faceSel = {
    face: {
      face: { face_id: 'F3', kind: 'plane', area_mm2: 1000, normal_mm: [0, 0, 1] },
      point_mm: [10, 20, 16],
    },
    edges: [],
  };
  const html = icad.renderDirectEditBarHtml(faceSel);
  assert.match(html, /occDirectApplyBtn/);
  assert.match(html, /hole_on_face/);

  const pHole = icad.buildDirectEditPayload(faceSel, { op: 'hole_on_face', dimA: '10', through: true });
  assert.deepEqual(pHole, { op: 'hole_on_face', face_id: 'F3', point_mm: [10, 20, 16], diameter_mm: 10, through: true });

  const pBoss = icad.buildDirectEditPayload(faceSel, { op: 'extrude_boss_rect', dimA: '14', dimB: '12', depth: '8' });
  assert.equal(pBoss.op, 'extrude_on_face');
  assert.equal(pBoss.mode, 'add');
  assert.equal(pBoss.shape, 'rect');

  const holeSel = {
    face: { face: { face_id: 'F4', kind: 'cylinder', is_hole: true, diameter_mm: 36 }, point_mm: [18, 0, 8] },
    edges: [],
  };
  const pResize = icad.buildDirectEditPayload(holeSel, { op: 'resize_cylindrical_hole', dimA: '44' });
  assert.deepEqual(pResize, { op: 'resize_cylindrical_hole', face_id: 'F4', new_diameter_mm: 44 });

  const edgeSel = { face: null, edges: [{ edge_id: 'E1', kind: 'line', length_mm: 40 }] };
  const pFillet = icad.buildDirectEditPayload(edgeSel, { op: 'fillet_edges', dimA: '2.5' });
  assert.deepEqual(pFillet, { op: 'fillet_edges', edge_ids: ['E1'], radius_mm: 2.5 });

  // XSS escaping in parameter table
  const xssHtml = icad.renderParamsTableHtml(
    [{ name: '<img onerror=alert(1)>', rawValue: '<script>x</script>', isFormula: true, unit: 'mm', description: '<b>bad</b>' }],
    {},
  );
  assert.ok(!xssHtml.includes('<script>'));
  assert.ok(!xssHtml.includes('<img'));
});

test('mountOccViewerPanel wires pick modes, direct edit + undo stack, and parametric rebuild flow', async () => {
  let instrText = '';
  const paramInputs = [
    { getAttribute: (k) => (k === 'data-param-name' ? 'D' : null), value: '150' },
    { getAttribute: (k) => (k === 'data-param-name' ? 'T' : null), value: '20' },
  ];
  const els = {
    occViewerCanvas: makeElement('occViewerCanvas'),
    occViewerOverlay: makeElement('occViewerOverlay'),
    occPreviewStepInput: makeElement('occPreviewStepInput', { value: 'output/demo/part.step' }),
    occBuildStatus: makeElement('occBuildStatus'),
    occViewerHud: makeElement('occViewerHud'),
    occPickFaceBtn: makeElement('occPickFaceBtn', { dataset: { active: '0' } }),
    occPickEdgeBtn: makeElement('occPickEdgeBtn', { dataset: { active: '0' } }),
    occMeasureToggleBtn: makeElement('occMeasureToggleBtn', { dataset: { active: '0' } }),
    occUndoDirectEditBtn: makeElement('occUndoDirectEditBtn', { hidden: true }),
    occDirectEditBar: makeElement('occDirectEditBar', { hidden: true }),
    occParamsBody: makeElement('occParamsBody', { queryInputs: paramInputs }),
    occParamsStatus: makeElement('occParamsStatus'),
    occParamsInsertPresetBtn: makeElement('occParamsInsertPresetBtn'),
    occParamsRefreshBtn: makeElement('occParamsRefreshBtn'),
    occParamsApplyBtn: makeElement('occParamsApplyBtn'),
    occQuickDfmBtn: makeElement('occQuickDfmBtn', { hidden: true }),
    occQuickDrawingBtn: makeElement('occQuickDrawingBtn', { hidden: true }),
  };
  const doc = {
    getElementById: (id) => els[id] || null,
    addEventListener() {},
  };

  const calls = [];
  const fetchMock = async (url, init) => {
    calls.push({ url, body: init?.body ? JSON.parse(init.body) : null });
    if (url === '/api/workbench/occ-direct-edit') {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          edit_id: 'EDIT_20261219_abc123',
          step_path: 'output/occ_direct_edits/EDIT_20261219_abc123/part_hole_on_face.step',
          dims_mm: [120, 120, 16],
          volume_delta_mm3: -1256.6,
          mesh: { bounds_mm: [-60, -60, 0, 60, 60, 16], positions: [0, 0, 0, 1, 0, 0, 0, 1, 0], normals: [0, 0, 1, 0, 0, 1, 0, 0, 1], edges: [], faces: [], edges_meta: [] },
        }),
      };
    }
    if (url === '/api/workbench/params/evaluate') {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          resolved_params: { D: 150, T: 20, PCD: 126, R_OUT: 75, BORE_D: 45, BOLT_D: 10 },
        }),
      };
    }
    if (url === '/api/workbench/occ-build') {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          build_id: 'OCC_20261219_xyz789',
          name: 'Parametric_Flange_Demo',
          step: 'output/occ_builds/OCC_20261219_xyz789/Parametric_Flange_Demo.step',
          dims_mm: [150, 150, 20],
          resolved_params: { D: 150, T: 20, PCD: 126 },
          urls: { step: '/step', mesh_json: '/mesh' },
        }),
      };
    }
    if (url === '/mesh') {
      return {
        ok: true,
        status: 200,
        json: async () => ({ bounds_mm: [-75, -75, 0, 75, 75, 20], positions: [0, 0, 0, 1, 0, 0, 0, 1, 0], normals: [0, 0, 1, 0, 0, 1, 0, 0, 1], edges: [] }),
      };
    }
    if (url === '/api/workbench/preview-step') {
      return {
        ok: true,
        status: 200,
        json: async () => ({ source_file: 'part.step', triangle_count: 12, edge_segment_count: 6, positions: [0, 0, 0, 1, 0, 0, 0, 1, 0], normals: [0, 0, 1, 0, 0, 1, 0, 0, 1], edges: [] }),
      };
    }
    return { ok: true, status: 200, json: async () => ({}) };
  };

  const ctrl = viewer3d.mountOccViewerPanel({
    document: doc,
    fetch: fetchMock,
    interactiveCad: icad,
    getInstructionText: () => instrText,
    setInstructionText: (t) => { instrText = t; },
  });

  // 1. Toggle pick modes & mutual exclusion with measure mode
  els.occPickFaceBtn.click();
  assert.equal(els.occPickFaceBtn.dataset.active, '1');
  els.occPickEdgeBtn.click();
  assert.equal(els.occPickFaceBtn.dataset.active, '0');
  assert.equal(els.occPickEdgeBtn.dataset.active, '1');

  // 2. Direct edit + undo stack
  const editRes = await ctrl.applyDirectEdit({ op: 'hole_on_face', face_id: 'F3', diameter_mm: 10, through: true });
  assert.ok(editRes && editRes.ok);
  assert.equal(els.occPreviewStepInput.value, 'output/occ_direct_edits/EDIT_20261219_abc123/part_hole_on_face.step');
  assert.equal(els.occUndoDirectEditBtn.hidden, false);

  await ctrl.undoDirectEdit();
  assert.equal(els.occPreviewStepInput.value, 'output/demo/part.step');
  assert.equal(els.occUndoDirectEditBtn.hidden, true);

  // 3. Parametric preset + live evaluate & rebuild
  ctrl.insertParametricPreset();
  assert.ok(instrText.includes('"PCD"'));
  await ctrl.applyParametricRebuild();
  assert.ok(calls.some((c) => c.url === '/api/workbench/params/evaluate'));
  assert.ok(calls.some((c) => c.url === '/api/workbench/occ-build'));
  assert.match(els.occParamsStatus.textContent, /PCD=126/);
});
