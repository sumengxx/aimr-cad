const test = require('node:test');
const assert = require('node:assert/strict');

const ai = require('../web/workbench/ai-settings.js');
const gdt = require('../web/workbench/gdt-drawing.js');
const viewer3d = require('../web/workbench/viewer-3d.js');

function makeEl(id, extra = {}) {
  const listeners = {};
  const el = {
    id,
    value: '',
    textContent: '',
    innerHTML: '',
    placeholder: '',
    hidden: false,
    disabled: false,
    checked: false,
    dataset: {},
    children: [],
    addEventListener(ev, fn) {
      listeners[ev] = listeners[ev] || [];
      listeners[ev].push(fn);
    },
    async trigger(ev, arg = {}) {
      for (const fn of (listeners[ev] || [])) await fn(arg);
    },
    appendChild(child) {
      this.children.push(child);
      return child;
    },
    replaceChildren() {
      this.children = [];
    },
    focus() {},
    ...extra,
  };
  return el;
}

test('ai-settings includes lmstudio, discovers local models, and shows 429 offline hint', async () => {
  const lms = ai.DEFAULT_PROVIDERS.find((p) => p.id === 'lmstudio');
  assert.ok(lms, 'lmstudio should exist in DEFAULT_PROVIDERS');
  assert.equal(lms.requires_api_key, false);

  const els = {
    workbenchAIForm: makeEl('workbenchAIForm'),
    partProvider: makeEl('partProvider', { value: 'discovery' }),
    partBaseUrlRow: makeEl('partBaseUrlRow', { hidden: true }),
    partBaseUrl: makeEl('partBaseUrl'),
    partModel: makeEl('partModel', { value: 'kimi-k3.1-pro' }),
    modelPresets: makeEl('modelPresets'),
    modelCapabilityHint: makeEl('modelCapabilityHint'),
    partFallbacks: makeEl('partFallbacks'),
    partKey: makeEl('partKey'),
    saveWorkbenchAI: makeEl('saveWorkbenchAI'),
    testWorkbenchAI: makeEl('testWorkbenchAI'),
    discoverLocalModelsBtn: makeEl('discoverLocalModelsBtn'),
    localModelsFoundBox: makeEl('localModelsFoundBox', { hidden: true }),
    workbenchAIStatus: makeEl('workbenchAIStatus'),
  };
  const doc = {
    getElementById: (id) => els[id] || null,
    querySelectorAll: () => [],
    createElement: (tag) => makeEl(tag),
  };
  const fetchFn = async (url) => {
    if (url === '/api/workbench/ai-providers') {
      return { ok: true, json: async () => ({ providers: ai.DEFAULT_PROVIDERS }) };
    }
    if (url === '/api/workbench/ai-settings') {
      return { ok: true, json: async () => ({ provider: 'discovery', model: 'kimi-k3.1-pro', has_key: true, fallback_models: [] }) };
    }
    if (url === '/api/workbench/ai-local-models') {
      return {
        ok: true,
        json: async () => ({
          ok: true,
          found_count: 1,
          models: [{ provider: 'ollama', id: 'qwen2.5vl:7b', label: 'qwen2.5vl:7b（视觉+文本）', base_url: 'http://127.0.0.1:11434/v1' }],
          offline_guidance: '已探测到 1 个本机离线模型',
        }),
      };
    }
    if (url === '/api/workbench/ai-settings/test') {
      return {
        ok: true,
        json: async () => ({
          text: { ok: false, error: 'HTTP 429 rate_limit', latency_ms: 400 },
          vision: { ok: false, error: 'HTTP 429 rate_limit', latency_ms: 410 },
        }),
      };
    }
    throw new Error(`Unexpected fetch: ${url}`);
  };

  const ctrl = ai.mountWorkbenchAI(doc, fetchFn, {});
  await ctrl.reload();
  await ctrl.testConnection();
  assert.match(els.workbenchAIStatus.textContent, /云端额度受限/);

  const res = await ctrl.discoverLocalModels();
  assert.equal(res.found_count, 1);
  assert.equal(els.localModelsFoundBox.hidden, false);
  assert.equal(els.localModelsFoundBox.children.length, 1);
  // Clicking the discovered local model button switches provider/model/base_url cleanly
  els.localModelsFoundBox.children[0].onclick();
  assert.equal(els.partProvider.value, 'ollama');
  assert.equal(els.partModel.value, 'qwen2.5vl:7b');
  assert.equal(els.partBaseUrl.value, 'http://127.0.0.1:11434/v1');
});

test('gdt-drawing renders A-A section badge, DXF download button, and escapes untrusted text', () => {
  const html = gdt.renderDrawingReceiptHtml({
    drawing_id: 'DRW_20261219_abc',
    pdf_bytes: 51200,
    dxf_bytes: 12800,
    download_url: '/api/workbench/production-drawings/DRW_20261219_abc/pdf',
    dxf_download_url: '/api/workbench/production-drawings/DRW_20261219_abc/dxf',
    step_wireframe_edges: 84,
    section_view: { enabled: true, plane_label: 'A-A (Y=30.0 mm)<script>', section_area_mm2: 1608.0 },
    layout: { scale_label: '1:1', overlap_count: 0 },
    spec: { drawing_no: 'SEC-01', part_name: 'ValveBlock', material: '45 钢', roughness: { summary_callout: 'Ra 3.2' }, gdt_frames: [] },
  });
  assert.match(html, /下载 GB A3 矢量工程图/);
  assert.match(html, /下载可编辑 CAD DXF/);
  assert.match(html, /1608/);
  assert.ok(!html.includes('<script>'), 'XSS payload must be escaped');
});

test('viewer-3d imports external STEP and triggers offline DFM, A3 PDF+DXF, and assembly drawing', async () => {
  const els = {
    occViewerCard: makeEl('occViewerCard'),
    occBuildStatus: makeEl('occBuildStatus'),
    occViewerHud: makeEl('occViewerHud'),
    occDownloadLinks: makeEl('occDownloadLinks'),
    occQuickResultBox: makeEl('occQuickResultBox', { hidden: true }),
    occPreviewStepInput: makeEl('occPreviewStepInput'),
    caseDfmStepPath: makeEl('caseDfmStepPath'),
    gdtStepPathInput: makeEl('gdtStepPathInput'),
    gdtPartNameInput: makeEl('gdtPartNameInput'),
    relScanDir: makeEl('relScanDir'),
    occQuickDfmBtn: makeEl('occQuickDfmBtn', { hidden: true }),
    occQuickDrawingBtn: makeEl('occQuickDrawingBtn', { hidden: true }),
  };
  const doc = { getElementById: (id) => els[id] || null };
  const calls = [];
  const fetchFn = async (url, opts) => {
    calls.push(url);
    if (url.startsWith('/api/workbench/import-step')) {
      return {
        ok: true,
        json: async () => ({
          import_id: 'IMP_20261219_001',
          source_filename: 'ExternalPart.step',
          part_name: 'ExternalPart',
          step_rel_path: 'output/imported_steps/IMP_20261219_001/ExternalPart.step',
          download_url: '/api/workbench/imported-steps/IMP_20261219_001/step',
          geometry_summary: { body_count: 1, dims_mm: [100, 60, 20], hole_count: 2, pocket_count: 1 },
          mesh: { positions: [0, 0, 0, 1, 0, 0, 0, 1, 0], triangle_count: 1, edge_segment_count: 3, bounds_mm: [0, 0, 0, 100, 60, 20], dims_mm: [100, 60, 20] },
        }),
      };
    }
    if (url === '/api/workbench/dfm-audit') {
      return { ok: true, json: async () => ({ score: 94, grade: 'A', findings: [] }) };
    }
    if (url === '/api/workbench/production-drawing') {
      return {
        ok: true,
        json: async () => ({
          drawing_id: 'DRW_001',
          download_url: '/api/workbench/production-drawings/DRW_001/pdf',
          dxf_download_url: '/api/workbench/production-drawings/DRW_001/dxf',
          section_view: { enabled: true, plane_label: 'A-A (Y=30.0 mm)' },
        }),
      };
    }
    if (url === '/api/workbench/occ-assembly/build') {
      return {
        ok: true,
        json: async () => ({
          assembly_id: 'ASM_001',
          assembly_name: 'Shaft_Bearing_Flange',
          part_count: 3,
          total_mass_kg: 1.25,
          overall_status: 'CLEARANCE_OK',
          urls: { step: '/step', mesh_json: '/mesh.json' },
        }),
      };
    }
    if (url === '/mesh.json') {
      return { ok: true, json: async () => ({ parts: [{ id: 'p1', positions: [0, 0, 0, 1, 0, 0, 0, 1, 0], edges: [] }], bounds_mm: [0, 0, 0, 50, 50, 50] }) };
    }
    if (url === '/api/workbench/assembly-drawing') {
      return {
        ok: true,
        json: async () => ({
          drawing_id: 'ASMDRW_001',
          download_url: '/api/workbench/production-drawings/ASMDRW_001/pdf',
          dxf_download_url: '/api/workbench/production-drawings/ASMDRW_001/dxf',
          bom_row_count: 3,
          balloon_count: 3,
        }),
      };
    }
    throw new Error(`Unexpected url: ${url}`);
  };

  const panel = viewer3d.mountOccViewerPanel({ document: doc, fetch: fetchFn });
  const fakeFile = { name: 'ExternalPart.step', arrayBuffer: async () => new Uint8Array([1, 2, 3]).buffer };
  const imp = await panel.importExternalStepFile(fakeFile);
  assert.equal(imp.import_id, 'IMP_20261219_001');
  assert.equal(els.occPreviewStepInput.value, 'output/imported_steps/IMP_20261219_001/ExternalPart.step');
  assert.equal(els.occQuickDfmBtn.hidden, false);
  assert.equal(els.occQuickDrawingBtn.hidden, false);

  await panel.runQuickDfm();
  assert.match(els.occQuickResultBox.innerHTML, /94/);

  await panel.runQuickDrawing();
  assert.match(els.occQuickResultBox.innerHTML, /下载可编辑 CAD DXF/);

  await panel.loadDemoAssembly('shaft_bearing_flange');
  await panel.generateCurrentAssemblyDrawing();
  assert.match(els.occQuickResultBox.innerHTML, /下载装配 CAD DXF/);
  assert.ok(calls.includes('/api/workbench/assembly-drawing'));
});
