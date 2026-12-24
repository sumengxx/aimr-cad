'use strict';

const assert = require('node:assert/strict');
const dfmUi = require('../web/workbench/dfm-audit.js');

// 1. Tone classification
assert.equal(dfmUi.gradeTone('READY_FOR_QUOTE'), 'ok');
assert.equal(dfmUi.gradeTone('NEEDS_DFM_POLISH'), 'warn');
assert.equal(dfmUi.gradeTone('BLOCKED_UNMANUFACTURABLE'), 'bad');
assert.equal(dfmUi.severityTone('FAIL'), 'bad');
assert.equal(dfmUi.severityTone('WARN'), 'warn');
assert.equal(dfmUi.severityTone('INFO'), 'info');

// 2. HTML rendering with B-rep metrics + findings table
const html = dfmUi.renderDfmReportHtml({
  score: 71,
  grade: 'BLOCKED_UNMANUFACTURABLE',
  grade_label: '存在不可加工/高风险项（须先整改）',
  process: 'cnc_machining',
  process_label: 'CNC 机加工（车/铣）',
  material: '6061',
  fail_count: 1,
  warn_count: 1,
  info_count: 0,
  geometry_metrics: {
    bbox_mm: [100, 80, 30],
    estimated_mass_kg: 0.485,
    material_utilization_pct: 74.8,
    buy_to_fly_ratio: 1.34,
    internal_hole_count: 1,
    concave_sharp_edge_count: 8,
    zero_draft_wall_pct: 100.0,
  },
  findings: [
    {
      severity: 'FAIL',
      code: 'DFM-BREP-SHARP-CORNER',
      title: 'B-rep 实测检出 4 条竖直内腔 90° 尖角棱',
      message: '立铣刀无法清角',
      actual: '4 条',
      limit: '0 条',
      fix_suggestion: '加 R≥3 mm 圆角',
    },
  ],
});

assert.ok(html.includes('71 / 100'), 'score badge missing');
assert.ok(html.includes('tone-bad'), 'bad tone class missing');
assert.ok(html.includes('74.8% (1.34:1)'), 'buy-to-fly metric missing');
assert.ok(html.includes('DFM-BREP-SHARP-CORNER'), 'finding code missing');
assert.ok(html.includes('sw_solver_calls=0'), 'zero-solver honesty note missing');

console.log('test_workbench_dfm_ui.cjs PASS (5/5 assertions)');
