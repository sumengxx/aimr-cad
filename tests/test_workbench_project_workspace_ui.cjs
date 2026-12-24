const test = require('node:test');
const assert = require('node:assert/strict');
const pw = require('../web/workbench/project-workspace.js');

function makeElement(id, init = {}) {
  const listeners = new Map();
  return {
    id,
    value: init.value || '',
    textContent: init.textContent || '',
    innerHTML: init.innerHTML || '',
    hidden: Boolean(init.hidden),
    _listeners: listeners,
    addEventListener(ev, fn) {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    trigger(ev, eventObj = {}) {
      for (const fn of (listeners.get(ev) || [])) fn(eventObj);
    },
    querySelectorAll() {
      return [];
    },
  };
}

function makeMockDocument(ids) {
  const map = new Map();
  for (const id of ids) map.set(id, makeElement(id));
  return {
    map,
    getElementById(id) {
      return map.get(id) || null;
    },
  };
}

test('renderStorageSummaryHtml & renderProjectListHtml escape XSS cleanly', () => {
  const stHtml = pw.renderStorageSummaryHtml({
    mode: 'user_appdata',
    is_separated: true,
    data_root: 'C:\\Users\\<script>x</script>\\AIMR',
    disk_free_gb: 52.8,
    db_stats: { project_count: 3, artifact_total: 14 },
  });
  assert.match(stHtml, /%LOCALAPPDATA%/);
  assert.match(stHtml, /52\.8 GB/);
  assert.doesNotMatch(stHtml, /<script>/);

  const listHtml = pw.renderProjectListHtml([
    {
      project_id: 'PRJ_01',
      name: '减速轴 <img src=x onerror=alert(1)>',
      description: '45钢',
      process_type: 'turning',
      tags: ['45钢', '<b>重要</b>'],
      artifact_count: 4,
    },
  ], 'PRJ_01');
  assert.match(listHtml, /车磨回转体/);
  assert.match(listHtml, /查看全部/);
  assert.doesNotMatch(listHtml, /<img/);
  assert.doesNotMatch(listHtml, /<b>/);
});

test('buildSelectOptionsHtml & populatePickerSelect preserve selection safely', () => {
  const sel = makeElement('occPreviewStepSelect', { value: 'demo/a.step' });
  const count = pw.populatePickerSelect(sel, [
    { rel_path: 'demo/a.step', label: 'a.step · 12 KB [demo/a.step]' },
    { rel_path: 'demo/b.step', label: 'b.step · 20 KB [demo/b.step]' },
  ], '-- 选 STEP --');
  assert.equal(count, 2);
  assert.equal(sel.value, 'demo/a.step');
  assert.match(sel.innerHTML, /demo\/b\.step/);
});

test('mountProjectWorkspace syncs all 5 visual dropdown pickers and fills target inputs', async () => {
  const doc = makeMockDocument([
    'projStorageInfoBox', 'projWorkspaceStatus', 'projListBox', 'projDiagResultBox',
    'projNameInput', 'projProcessSelect', 'projTagsInput', 'projDescInput',
    'projSearchInput', 'projCreateBtn', 'projSearchBtn', 'projSyncArtifactsBtn', 'projExportDiagBtn',
    'occPreviewStepSelect', 'occPreviewStepInput',
    'caseDfmStepSelect', 'caseDfmStepPath',
    'gdtStepSelect', 'gdtStepPathInput',
    'gdtDxfSelect', 'gdtDxfPathInput',
    'relScanDirSelect', 'relScanDir',
  ]);
  doc.map.get('projProcessSelect').value = 'sheet_metal';
  doc.map.get('projNameInput').value = '控制柜门板项目';
  doc.map.get('projTagsInput').value = 'Q235, 钣金';

  const calls = [];
  const mockFetch = async (url, opts = {}) => {
    calls.push({ url, method: opts.method || 'GET', body: opts.body });
    if (url.startsWith('/api/workbench/storage-info')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          mode: 'portable_workspace',
          is_separated: false,
          data_root: 'C:\\AIMR',
          disk_free_gb: 53.1,
          db_stats: { project_count: 1, artifact_total: 4 },
        }),
      };
    }
    if (url.startsWith('/api/workbench/projects/sync-artifacts')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          total_artifacts: 4,
          counts_by_kind: { step: 1, dxf: 1, pdf_drawing: 1, scan_dir: 1 },
        }),
      };
    }
    if (url === '/api/workbench/projects' && opts.method === 'POST') {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          project_id: 'PRJ_20261209_a1b2c3',
          name: '控制柜门板项目',
          process_type: 'sheet_metal',
          tags: ['Q235', '钣金'],
          artifact_count: 0,
        }),
      };
    }
    if (url.startsWith('/api/workbench/projects')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          projects: [{
            project_id: 'PRJ_20261209_a1b2c3',
            name: '控制柜门板项目',
            process_type: 'sheet_metal',
            tags: ['Q235', '钣金'],
            artifact_count: 2,
          }],
        }),
      };
    }
    if (url.startsWith('/api/workbench/artifacts')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          artifacts: [
            { kind: 'step', rel_path: 'occ_builds/OCC_1/bracket.step', label: 'bracket.step' },
            { kind: 'dxf', rel_path: 'occ_builds/OCC_1/bracket_flat.dxf', label: 'bracket_flat.dxf' },
            { kind: 'scan_dir', rel_path: 'occ_builds/OCC_1', label: 'OCC_1 (2 个交付件)' },
          ],
        }),
      };
    }
    if (url.startsWith('/api/workbench/diagnostics/export')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          diagnostic_id: 'DIAG_20261209_999999',
          zip_bytes: 4096,
          zip_sha256: '0123456789abcdef0123456789abcdef',
          redactions_applied: 7,
          included_log_files: 1,
          download_url: '/api/workbench/diagnostics/DIAG_20261209_999999/download',
        }),
      };
    }
    throw new Error(`Unexpected URL: ${url}`);
  };

  let viewerLoadedStep = null;
  const ctrl = pw.mountProjectWorkspace({
    document: doc,
    fetch: mockFetch,
    autoLoad: false,
    onStepSelected: (p) => { viewerLoadedStep = p; },
  });

  // 1. Create project
  const created = await ctrl.createProject();
  assert.equal(created.project_id, 'PRJ_20261209_a1b2c3');
  assert.equal(doc.map.get('projNameInput').value, '');

  // 2. Sync artifacts & populate all 5 dropdowns
  const synced = await ctrl.syncArtifacts();
  assert.equal(synced.total_artifacts, 4);
  assert.match(doc.map.get('occPreviewStepSelect').innerHTML, /bracket\.step/);
  assert.match(doc.map.get('caseDfmStepSelect').innerHTML, /bracket\.step/);
  assert.match(doc.map.get('gdtStepSelect').innerHTML, /bracket\.step/);
  assert.match(doc.map.get('gdtDxfSelect').innerHTML, /bracket_flat\.dxf/);
  assert.match(doc.map.get('relScanDirSelect').innerHTML, /occ_builds\/OCC_1/);

  // 3. Selecting in each dropdown fills its corresponding text input (zero typing!)
  doc.map.get('occPreviewStepSelect').value = 'occ_builds/OCC_1/bracket.step';
  doc.map.get('occPreviewStepSelect').trigger('change');
  assert.equal(doc.map.get('occPreviewStepInput').value, 'occ_builds/OCC_1/bracket.step');
  assert.equal(viewerLoadedStep, 'occ_builds/OCC_1/bracket.step');

  doc.map.get('caseDfmStepSelect').value = 'occ_builds/OCC_1/bracket.step';
  doc.map.get('caseDfmStepSelect').trigger('change');
  assert.equal(doc.map.get('caseDfmStepPath').value, 'occ_builds/OCC_1/bracket.step');

  doc.map.get('gdtStepSelect').value = 'occ_builds/OCC_1/bracket.step';
  doc.map.get('gdtStepSelect').trigger('change');
  assert.equal(doc.map.get('gdtStepPathInput').value, 'occ_builds/OCC_1/bracket.step');

  doc.map.get('gdtDxfSelect').value = 'occ_builds/OCC_1/bracket_flat.dxf';
  doc.map.get('gdtDxfSelect').trigger('change');
  assert.equal(doc.map.get('gdtDxfPathInput').value, 'occ_builds/OCC_1/bracket_flat.dxf');

  doc.map.get('relScanDirSelect').value = 'occ_builds/OCC_1';
  doc.map.get('relScanDirSelect').trigger('change');
  assert.equal(doc.map.get('relScanDir').value, 'occ_builds/OCC_1');

  // 4. Export sanitized diagnostic bundle renders safe download card
  const diag = await ctrl.exportDiagnosticBundle();
  assert.equal(diag.diagnostic_id, 'DIAG_20261209_999999');
  assert.equal(doc.map.get('projDiagResultBox').hidden, false);
  assert.match(doc.map.get('projDiagResultBox').innerHTML, /已脱敏 7 处/);
  assert.match(doc.map.get('projDiagResultBox').innerHTML, /DIAG_20261209_999999\/download/);
});
