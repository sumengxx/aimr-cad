const test = require('node:test');
const assert = require('node:assert/strict');
const proj = require('../web/workbench/project-workspace.js');
const rel = require('../web/workbench/release-pack.js');

test('renderVersionDeliveryHtml and renderProjectDeliveriesHtml escape XSS and show R6 provenance', () => {
  const html = proj.renderVersionDeliveryHtml({
    package_id: 'REL_R6_<script>',
    project_name: '箱体<img onerror=1>',
    revision: 'V2',
    readiness_status: 'READY_WITH_ADVISORY',
    readiness_label: '已含 STEP 与 GB A3 PDF',
    zip_bytes: 204800,
    zip_integrity_verified: true,
    download_url: '/api/workbench/release-packages/REL_1/download',
    verify_url: '/api/workbench/release-packages/REL_1/verify',
    folder_counts: { '02_Neutral_STEP': 1, '04_Drawings_PDF': 1 },
    bom_summary: { total_line_items: 3 },
    dfm_summary: { total_fail: 0, total_warn: 1 },
    verification: { verified_files: 7, total_manifest_files: 7 },
    traceability: { version: 2 },
    missing_checklist: ['缺少原生 <SLDPRT>'],
  });
  assert.ok(!html.includes('<script>'));
  assert.ok(!html.includes('<img onerror'));
  assert.ok(html.includes('通过 (7/7)'));
  assert.ok(html.includes('data-verify-delivery="/api/workbench/release-packages/REL_1/verify"'));

  const hist = proj.renderProjectDeliveriesHtml([
    {
      version: 2,
      package_id: 'REL_R6_1',
      readiness_status: 'READY_FOR_MANUFACTURING',
      zip_bytes: 150000,
      download_url: '/api/workbench/release-packages/REL_R6_1/download',
      verify_url: '/api/workbench/release-packages/REL_R6_1/verify',
    },
  ]);
  assert.ok(hist.includes('V2'));
  assert.ok(hist.includes('REL_R6_1'));
  assert.ok(hist.includes('下载 ZIP'));

  const relSummary = rel.renderReleaseSummaryHtml({
    package_id: 'REL_R6_1',
    project_name: '阀体',
    revision: 'V2',
    readiness_status: 'READY_FOR_MANUFACTURING',
    readiness_label: '通过',
    zip_sha256: 'abcdef0123456789abcdef',
    zip_bytes: 120000,
    zip_integrity_verified: true,
    verification: { verified_files: 8 },
    traceability: { version: 2 },
    folder_counts: { '02_Neutral_STEP': 1, '04_Drawings_PDF': 1 },
    bom_summary: { custom_part_types: 1, cots_part_types: 0, total_mass_kg: 0.45 },
  });
  assert.ok(relSummary.includes('溯源 V2'));
  assert.ok(relSummary.includes('ZIP 自检通过 (8 文件)'));
});
