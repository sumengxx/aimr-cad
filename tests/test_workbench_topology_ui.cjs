const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const viewer3d = require(path.join(__dirname, '..', 'web', 'workbench', 'viewer-3d.js'));

function makeEl(id, extra = {}) {
  const listeners = {};
  return {
    id,
    hidden: false,
    disabled: false,
    value: '',
    textContent: '',
    innerHTML: '',
    dataset: {},
    style: {},
    classList: { toggle() {}, add() {}, remove() {} },
    addEventListener(ev, fn) { (listeners[ev] ||= []).push(fn); },
    click() { for (const fn of listeners.click || []) fn(); },
    querySelectorAll() { return []; },
    getBoundingClientRect() { return { left: 0, top: 0, width: 320, height: 240 }; },
    getContext() { return null; },
    ...extra,
  };
}

test('normalizeSceneData preserves topo_mode and topo_summary & renderAssemblyPartsHtml renders escaped telemetry', () => {
  const raw = {
    assembly_name: 'TopoOpt_Cantilever_Beam',
    topo_mode: true,
    topo_summary: {
      overall_status: 'OPTIMIZED_VERIFIED',
      mass_reduction_pct: 55.0,
      initial_mass_kg: 0.37325,
      optimized_mass_kg: 0.16796,
      material: '6061-T6<script>alert(1)</script>',
      stiffness_efficiency_gain: 1.19,
      binary_max_disp_mm: 0.084,
    },
    bounds: [0, 0, 0, 120, 24, 48],
    parts: [
      { id: 'topo_structure', name: '拓扑优化承力骨架 (SIMP)', color: [0.14, 0.6, 0.88], positions: [0, 0, 0, 1, 0, 0, 0, 1, 0], normals: [0, 0, 1, 0, 0, 1, 0, 0, 1], edges: [] },
      { id: 'topo_passive', name: '保形安装接口区', color: [0.9, 0.62, 0.16], positions: [0, 0, 0, 1, 0, 0, 0, 1, 0], normals: [0, 0, 1, 0, 0, 1, 0, 0, 1], edges: [] },
    ],
  };
  const sc = viewer3d.normalizeSceneData(raw);
  assert.equal(sc.topo_mode, true);
  assert.equal(sc.topo_summary.mass_reduction_pct, 55.0);

  const html = viewer3d.renderAssemblyPartsHtml(sc, null);
  assert.match(html, /tone-ok/);
  assert.match(html, /3D SIMP 拓扑优化/);
  assert.match(html, /减重 55%/);
  assert.match(html, /比刚度增益 1\.19×/);
  assert.doesNotMatch(html, /<script>/);

  // summarizeMesh must show topology telemetry, NEVER a false "装配综合检查未通过" warning!
  const hudTxt = viewer3d.summarizeMesh({ ...raw, bbox_mm: [120, 24, 48], triangle_count: 1420 });
  assert.match(hudTxt, /3D SIMP 拓扑优化/);
  assert.match(hudTxt, /0\/1 二值物理复核通过/);
  assert.doesNotMatch(hudTxt, /装配综合检查未通过/);

  // Disconnected warning renders tone-bad
  sc.topo_summary.overall_status = 'STRUCTURAL_DISCONNECTED';
  const badHtml = viewer3d.renderAssemblyPartsHtml(sc, null);
  assert.match(badHtml, /tone-bad/);
  assert.match(badHtml, /STRUCTURAL_DISCONNECTED/);
});

test('mountOccViewerPanel wires 3D topology button, posts volume_fraction, and loads mesh', async () => {
  const els = {
    occViewerCanvas: makeEl('occViewerCanvas', { width: 320, height: 240, clientWidth: 320, clientHeight: 240 }),
    occBuildStatus: makeEl('occBuildStatus'),
    occAssemblyPartsBar: makeEl('occAssemblyPartsBar', { hidden: true }),
    occTopoPresetSelect: makeEl('occTopoPresetSelect', { value: 'l_bracket' }),
    occTopoVfracInput: makeEl('occTopoVfracInput', { value: '0.40' }),
    occRunTopoBtn: makeEl('occRunTopoBtn'),
  };
  const doc = { getElementById: (id) => els[id] || null, addEventListener() {} };
  const calls = [];
  const fetchMock = async (url, init) => {
    calls.push({ url, body: init?.body ? JSON.parse(init.body) : null });
    if (url === '/api/workbench/topology/optimize') {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          topo_id: 'TOPO_TEST_01',
          name: 'TopoOpt_L_Bracket',
          overall_status: 'OPTIMIZED_VERIFIED',
          mass_reduction_pct: 54.8,
          initial_mass_kg: 0.219,
          optimized_mass_kg: 0.099,
          stiffness_efficiency_gain: 1.34,
          urls: { step: '/api/workbench/topology/TOPO_TEST_01/file/step', mesh_json: '/api/workbench/topology/TOPO_TEST_01/file/mesh' },
        }),
      };
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({
        assembly_name: 'TopoOpt_L_Bracket',
        topo_mode: true,
        topo_summary: {
          overall_status: 'OPTIMIZED_VERIFIED',
          mass_reduction_pct: 54.8,
          initial_mass_kg: 0.219,
          optimized_mass_kg: 0.099,
          material: '7075-T6',
          stiffness_efficiency_gain: 1.34,
        },
        bounds: [0, 0, 0, 80, 20, 80],
        parts: [
          { id: 'topo_structure', name: '拓扑优化承力骨架 (SIMP)', color: [0.14, 0.6, 0.88], positions: [0, 0, 0, 1, 0, 0, 0, 1, 0], normals: [0, 0, 1, 0, 0, 1, 0, 0, 1], edges: [] },
        ],
      }),
    };
  };

  const panel = viewer3d.mountOccViewerPanel({ document: doc, fetch: fetchMock });
  assert.ok(panel, 'expected panel controller');
  await panel.runDemoTopologyOpt();

  assert.equal(calls.length, 2);
  assert.equal(calls[0].url, '/api/workbench/topology/optimize');
  assert.equal(calls[0].body.preset, 'l_bracket');
  assert.equal(calls[0].body.volume_fraction, 0.4);
  assert.equal(calls[1].url, '/api/workbench/topology/TOPO_TEST_01/file/mesh');
  assert.match(els.occBuildStatus.textContent, /3D SIMP 拓扑优化完成/);
  assert.match(els.occBuildStatus.textContent, /54\.8%/);
  assert.equal(els.occAssemblyPartsBar.hidden, false);
  assert.match(els.occAssemblyPartsBar.innerHTML, /3D SIMP 拓扑优化/);
});

test('externalized web/workbench/index.html exposes 3D topology optimization controls', () => {
  const html = fs.readFileSync(path.join(__dirname, '..', 'web', 'workbench', 'index.html'), 'utf8');
  assert.match(html, /id="occTopoPresetSelect"/);
  assert.match(html, /value="cantilever_beam"/);
  assert.match(html, /value="mbb_bridge"/);
  assert.match(html, /value="l_bracket"/);
  assert.match(html, /id="occTopoVfracInput"/);
  assert.match(html, /id="occRunTopoBtn"[^>]*>🦴 3D 拓扑优化/);
});
