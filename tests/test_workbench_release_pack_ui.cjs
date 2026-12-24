'use strict';

const assert = require('assert');
const mod = require('../web/workbench/release-pack.js');

let passed = 0;
function check(name, fn) {
  fn();
  passed += 1;
}

check('readinessTone maps statuses cleanly', () => {
  assert.strictEqual(mod.readinessTone('READY_FOR_MANUFACTURING'), 'ok');
  assert.strictEqual(mod.readinessTone('READY_WITH_ADVISORY'), 'warn');
  assert.strictEqual(mod.readinessTone('DFM_BLOCKED'), 'bad');
  assert.strictEqual(mod.readinessTone('MISSING_ARTIFACTS'), 'bad');
});

check('formatBytes formats B, KB, and MB accurately', () => {
  assert.strictEqual(mod.formatBytes(512), '512 B');
  assert.strictEqual(mod.formatBytes(2048), '2.0 KB');
  assert.strictEqual(mod.formatBytes(1048576), '1.00 MB');
});

check('renderCotsPreviewHtml renders SKU, mass, and escapes XSS', () => {
  const html = mod.renderCotsPreviewHtml({
    standard: 'GB/T 70.1-2008',
    name: '内六角螺钉 <script>x</script>',
    sku: 'GB/T 70.1-M8×25-12.9',
    material: 'SCM435 / 40Cr',
    surface_finish: '发黑防锈',
    unit_mass_kg: 0.01663,
    dimensions_mm: { d: 8, dk: 13, L: 25 },
  });
  assert.ok(html.includes('GB/T 70.1-M8×25-12.9'));
  assert.ok(html.includes('0.01663 kg'));
  assert.ok(!html.includes('<script>'));
});

check('renderReleaseSummaryHtml renders 6-folder metrics, EBOM table & download CTA', () => {
  const html = mod.renderReleaseSummaryHtml({
    package_id: 'REL_20261208_demo',
    project_name: 'Winch_Kit',
    revision: 'Rev.A',
    readiness_status: 'READY_FOR_MANUFACTURING',
    readiness_label: '生产 6 件套齐备',
    zip_bytes: 40960,
    zip_sha256: 'abcdef1234567890abcdef',
    download_url: '/api/workbench/release-packages/REL_20261208_demo/download',
    folder_counts: { '01_Native_CAD': 2, '02_Neutral_STEP': 2, '03_Laser_DXF': 1, '04_Drawings_PDF': 1 },
    bom: {
      summary: { custom_part_types: 2, cots_part_types: 3, total_mass_kg: 4.567 },
      items: [
        { item_no: 1, drawing_no: 'AIMR-SH01', name: '阶梯轴', spec_or_standard: '自制', category: '自制件', is_purchased: false, qty: 1, material: '45钢', process: 'CNC', total_mass_kg: 2.925 },
        { item_no: 2, drawing_no: 'GB/T 297 30211', name: '轴承 30211', spec_or_standard: 'GB/T 297', category: '外购标准件', is_purchased: true, qty: 2, material: 'GCr15', process: '外购标准件', total_mass_kg: 1.4088 },
      ],
    },
  });
  assert.ok(html.includes('READY_FOR_MANUFACTURING'));
  assert.ok(html.includes('40.0 KB'));
  assert.ok(html.includes('AIMR-SH01'));
  assert.ok(html.includes('GB/T 297 30211'));
  assert.ok(html.includes('/api/workbench/release-packages/REL_20261208_demo/download'));
});

check('mountReleasePanel drives preview -> add BOM -> load workshop -> build ZIP', async () => {
  const els = {};
  const makeEl = (id, value = '') => {
    const listeners = {};
    const el = {
      id, value, hidden: true, textContent: '', innerHTML: '',
      addEventListener: (ev, fn) => { listeners[ev] = fn; },
      click: () => listeners.click && listeners.click(),
    };
    els[id] = el;
    return el;
  };
  ['cotsFamilySelect', 'cotsSpecInput', 'cotsLengthInput', 'cotsQtyInput', 'cotsStatus', 'cotsPreviewBox',
   'cotsGenerateBtn', 'cotsAddBomBtn', 'cotsLoadWorkshopBtn', 'relCotsQueue', 'relProjectName', 'relRevision',
   'relScanDir', 'relBuildZipBtn', 'relStatus', 'relResultBox', 'caseDfmProcess'].forEach((id) => makeEl(id));
  els.cotsFamilySelect.value = 'socket_head_cap_screw';
  els.cotsSpecInput.value = 'M8';
  els.cotsLengthInput.value = '25';
  els.cotsQtyInput.value = '4';
  els.relProjectName.value = 'Test_Release';
  els.relRevision.value = 'Rev.A';

  let loadedInstr = null;
  const fakeFetch = async (url) => {
    if (url.endsWith('/cots-part')) {
      return {
        ok: true,
        json: async () => ({
          family: 'socket_head_cap_screw', spec: 'M8', sku: 'GB/T 70.1-M8×25-12.9',
          name: '内六角圆柱头螺钉 M8×25', material: '40Cr', surface_finish: '发黑', unit_mass_kg: 0.0166,
          dimensions_mm: { L: 25 },
          instruction_v2: { version: '2.0', unit: 'mm', name: 'M8x25', features: [] },
        }),
      };
    }
    return {
      ok: true,
      json: async () => ({
        package_id: 'REL_MOCK_01', project_name: 'Test_Release', revision: 'Rev.A',
        readiness_status: 'READY_FOR_MANUFACTURING', readiness_label: '齐备',
        zip_bytes: 12345, zip_sha256: '1234567890abcdef', download_url: '/dl',
        folder_counts: {}, bom: { summary: { custom_part_types: 0, cots_part_types: 1, total_mass_kg: 0.066 }, items: [] },
      }),
    };
  };

  const ctrl = mod.mountReleasePanel({
    document: { getElementById: (id) => els[id] || null },
    fetch: fakeFetch,
    loadIntoWorkshop: (instr) => { loadedInstr = instr; },
  });
  await ctrl.previewCotsPart();
  assert.strictEqual(els.cotsPreviewBox.hidden, false);
  ctrl.addLastCotsToBom();
  assert.strictEqual(ctrl.getQueuedCots().length, 1);
  ctrl.sendLastCotsToWorkshop();
  assert.strictEqual(loadedInstr.name, 'M8x25');
  const rel = await ctrl.buildReleasePackage();
  assert.strictEqual(rel.package_id, 'REL_MOCK_01');
  assert.strictEqual(els.relResultBox.hidden, false);
});

setTimeout(() => {
  console.log(`test_workbench_release_pack_ui.cjs PASS (${passed}/5 assertions)`);
}, 20);
