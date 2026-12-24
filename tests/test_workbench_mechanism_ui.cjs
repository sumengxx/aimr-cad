const test = require('node:test');
const assert = require('node:assert/strict');

const viewer3d = require('../web/workbench/viewer-3d.js');

function makeElement(id, extra = {}) {
  const listeners = {};
  return {
    id,
    value: extra.value ?? '',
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
    querySelectorAll: () => [],
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 520, height: 340 }),
    getContext: () => null,
    clientWidth: 520,
    clientHeight: 340,
    width: 520,
    height: 340,
    ...extra,
  };
}

test('interpolateMechanismMat4 produces exact orthonormal rigid-body rotation & translation', () => {
  const id = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1];
  const rot90 = [0, 1, 0, 0, -1, 0, 0, 0, 0, 0, 1, 0, 20, 10, 0, 1];
  const mid = viewer3d.interpolateMechanismMat4(id, rot90, 0.5);
  assert.equal(mid.length, 16);
  const s2 = Math.SQRT1_2;
  assert.ok(Math.abs(mid[0] - s2) < 1e-5);
  assert.ok(Math.abs(mid[1] - s2) < 1e-5);
  assert.ok(Math.abs(mid[4] - (-s2)) < 1e-5);
  assert.ok(Math.abs(mid[5] - s2) < 1e-5);
  assert.ok(Math.abs(mid[12] - 10.0) < 1e-5);
  assert.ok(Math.abs(mid[13] - 5.0) < 1e-5);
  // Check orthonormality: col0 . col1 == 0, |col0| == 1
  const dot = mid[0] * mid[4] + mid[1] * mid[5] + mid[2] * mid[6];
  assert.ok(Math.abs(dot) < 1e-5);
});

test('sampleMechanismStation & computePartMatrix drive 6-DOF closed-loop poses cleanly', () => {
  const sc = viewer3d.normalizeSceneData({
    assembly_name: 'SliderCrank',
    mechanism_mode: true,
    driver_constraint_id: 'J_CRANK',
    driver_unit: 'deg',
    bounds: [-40, -40, -10, 140, 40, 25],
    mechanism_stations: [
      {
        station: 0, fraction: 0.0, driver_value: 0, driver_unit: 'deg', converged: true, max_pos_err_mm: 0.0, clash_count: 0,
        poses: { slider: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1] },
      },
      {
        station: 1, fraction: 1.0, driver_value: 180, driver_unit: 'deg', converged: true, max_pos_err_mm: 0.001, clash_count: 0,
        poses: { slider: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, -60, 0, 0, 1] },
      },
    ],
    parts: [{ id: 'slider', name: 'Slider', positions: [0, 0, 0, 1, 0, 0, 0, 1, 0], normals: [0, 0, 1, 0, 0, 1, 0, 0, 1], edges: [] }],
  });

  const samp = viewer3d.sampleMechanismStation(sc, 0.5);
  assert.equal(samp.driverValue, 90);
  assert.equal(samp.converged, true);
  const mat = viewer3d.computePartMatrix(sc.parts[0], sc, 0.5);
  assert.ok(Math.abs(mat[12] - (-30.0)) < 1e-4);
});

test('mountOccViewerPanel loads closed-loop mechanism, shows play control & updates live telemetry', async () => {
  const els = {
    occViewerCanvas: makeElement('occViewerCanvas'),
    occViewerOverlay: makeElement('occViewerOverlay'),
    occPreviewStepInput: makeElement('occPreviewStepInput'),
    occBuildStatus: makeElement('occBuildStatus'),
    occViewerHud: makeElement('occViewerHud'),
    occMechanismPresetSelect: makeElement('occMechanismPresetSelect', { value: 'slider_crank' }),
    occLoadMechanismBtn: makeElement('occLoadMechanismBtn'),
    occMotionWrap: makeElement('occMotionWrap', { hidden: true }),
    occMotionTitle: makeElement('occMotionTitle'),
    occMotionSlider: makeElement('occMotionSlider', { value: '0' }),
    occMotionPlayBtn: makeElement('occMotionPlayBtn', { hidden: true }),
    occMotionLabel: makeElement('occMotionLabel'),
    occExplodeWrap: makeElement('occExplodeWrap', { hidden: true }),
    occAssemblyPartsBar: makeElement('occAssemblyPartsBar', { hidden: true }),
  };
  const doc = { getElementById: (id) => els[id] || null, addEventListener() {} };

  const calls = [];
  const fetchMock = async (url, init) => {
    calls.push({ url, body: init?.body ? JSON.parse(init.body) : null });
    if (url === '/api/workbench/mechanism/build') {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          mechanism_id: 'MECH_20261219_abc123',
          assembly_id: 'MECH_20261219_abc123',
          assembly_name: 'SliderCrank_3D_Mechanism',
          overall_status: 'CLEARANCE_OK',
          part_count: 4,
          step: 'output/occ_mechanisms/MECH_20261219_abc123/SliderCrank_3D_Mechanism.step',
          urls: { step: '/mech/step', mesh_json: '/mech/mesh' },
        }),
      };
    }
    if (url === '/mech/mesh') {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          assembly_name: 'SliderCrank_3D_Mechanism',
          mechanism_mode: true,
          driver_constraint_id: 'J_CRANK',
          driver_unit: 'deg',
          overall_status: 'CLEARANCE_OK',
          bounds: [-50, -32, -10, 155, 32, 22],
          mechanism_stations: [
            { station: 0, fraction: 0.0, driver_value: 0.0, driver_unit: 'deg', converged: true, max_pos_err_mm: 0.0, clash_count: 0, poses: { crank: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1] } },
            { station: 1, fraction: 1.0, driver_value: 360.0, driver_unit: 'deg', converged: true, max_pos_err_mm: 0.0, clash_count: 0, poses: { crank: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1] } },
          ],
          parts: [{ id: 'crank', name: 'Crank', positions: [0, 0, 0, 1, 0, 0, 0, 1, 0], normals: [0, 0, 1, 0, 0, 1, 0, 0, 1], edges: [] }],
        }),
      };
    }
    return { ok: true, status: 200, json: async () => ({}) };
  };

  const ctrl = viewer3d.mountOccViewerPanel({ document: doc, fetch: fetchMock });
  await ctrl.loadDemoMechanism('slider_crank');

  assert.ok(calls.some((c) => c.url === '/api/workbench/mechanism/build' && c.body.demo_preset === 'slider_crank'));
  assert.equal(els.occMotionWrap.hidden, false);
  assert.equal(els.occMotionPlayBtn.hidden, false);
  assert.equal(els.occMotionSlider.disabled, false);
  assert.match(els.occMotionLabel.textContent, /闭环无碰撞/);

  const playing = ctrl.toggleMotionPlay();
  assert.equal(playing, true);
  assert.equal(els.occMotionPlayBtn.textContent, '⏸ 暂停');
  const stopped = ctrl.toggleMotionPlay();
  assert.equal(stopped, false);
  assert.equal(els.occMotionPlayBtn.textContent, '▶ 播放');
});
