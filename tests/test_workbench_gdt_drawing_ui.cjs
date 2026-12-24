'use strict';

const assert = require('assert');
const mod = require('../web/workbench/gdt-drawing.js');

let passed = 0;
function check(name, fn) {
  fn();
  passed += 1;
}

check('fitTone classifies clearance, transition, and interference', () => {
  assert.strictEqual(mod.fitTone('clearance'), 'ok');
  assert.strictEqual(mod.fitTone('transition'), 'warn');
  assert.strictEqual(mod.fitTone('interference'), 'info');
});

check('renderFitResultHtml renders pair callout and escapes XSS', () => {
  const html = mod.renderFitResultHtml({
    pair_code: 'Ø55 H7/m6',
    fit_type: 'transition',
    fit_type_zh: '过渡配合',
    standard: 'GB/T 1800.2-2020',
    min_clearance_um: -30,
    max_clearance_um: 19,
    hole: { callout: 'Ø55H7 (+0.030 / 0)' },
    shaft: { callout: 'Ø55m6 (+0.030 / +0.011)<script>bad()</script>' },
  });
  assert.ok(html.includes('Ø55 H7/m6'));
  assert.ok(html.includes('过渡配合'));
  assert.ok(html.includes('-30 μm ~ 19 μm'));
  assert.ok(!html.includes('<script>'));
});

check('renderFitResultHtml renders single limit callout cleanly', () => {
  const html = mod.renderFitResultHtml({
    it_grade: 'IT6',
    callout: 'Ø30k6 (+0.015 / +0.002)',
    min_limit_mm: 30.002,
    max_limit_mm: 30.015,
    tolerance_um: 13,
  });
  assert.ok(html.includes('IT6'));
  assert.ok(html.includes('30.002 ~ 30.015 mm'));
});

check('renderDrawingReceiptHtml renders A3 badge, GD&T table and PDF download link', () => {
  const html = mod.renderDrawingReceiptHtml({
    drawing_id: 'DRW_20261208_demo',
    pdf_bytes: 131539,
    download_url: '/api/workbench/production-drawings/DRW_20261208_demo/pdf',
    step_wireframe_edges: 26,
    layout: { scale_label: '1:1', overlap_count: 0 },
    spec: {
      drawing_no: 'AIMR-V37-SH01',
      part_name: 'Stepped_Shaft_45',
      material: '45 钢',
      roughness: { summary_callout: '其余 Ra 3.2（轴承位 Ra 0.8）' },
      gdt_frames: [
        { frame_text: '↗ | 0.015 | A-B', name_zh: '径向圆跳动', target: 'Ø68 轴段' },
      ],
    },
  });
  assert.ok(html.includes('A3 1:1 · 重叠=0'));
  assert.ok(html.includes('AIMR-V37-SH01'));
  assert.ok(html.includes('128.5 KB'));
  assert.ok(html.includes('/api/workbench/production-drawings/DRW_20261208_demo/pdf'));
});

check('mountGdtDrawingPanel handles calcFit and generateDrawing interactions', async () => {
  const els = {};
  const makeEl = (id, value = '') => {
    const listeners = {};
    const el = {
      id, value, hidden: true, textContent: '', innerHTML: '',
      addEventListener: (ev, fn) => { listeners[ev] = fn; },
    };
    els[id] = el;
    return el;
  };
  ['gdtNominalInput', 'gdtHoleFitSelect', 'gdtShaftFitSelect', 'gdtFitStatus', 'gdtFitResultBox',
   'gdtCalcFitBtn', 'gdtPartNameInput', 'gdtDrawingNoInput', 'gdtPartTypeSelect', 'gdtMaterialInput',
   'gdtStepPathInput', 'gdtDxfPathInput', 'gdtDrwStatus', 'gdtDrwResultBox', 'gdtGenDrwBtn'].forEach((id) => makeEl(id));
  els.gdtNominalInput.value = '55';
  els.gdtHoleFitSelect.value = 'H7';
  els.gdtShaftFitSelect.value = 'm6';
  els.gdtPartNameInput.value = 'Shaft_45';
  els.gdtDrawingNoInput.value = 'AIMR-SH01';

  const fakeFetch = async (url) => {
    if (url.endsWith('/gdt-fit')) {
      return { ok: true, json: async () => ({ pair_code: 'Ø55 H7/m6', fit_type: 'transition', fit_type_zh: '过渡配合', min_clearance_um: -30, max_clearance_um: 19 }) };
    }
    return {
      ok: true,
      json: async () => ({
        drawing_id: 'DRW_MOCK_01', pdf_bytes: 120000, download_url: '/pdf',
        step_wireframe_edges: 26, layout: { scale_label: '1:1', overlap_count: 0 },
        spec: { drawing_no: 'AIMR-SH01', part_name: 'Shaft_45', material: '45钢', gdt_frames: [] },
      }),
    };
  };

  const ctrl = mod.mountGdtDrawingPanel({
    document: { getElementById: (id) => els[id] || null },
    fetch: fakeFetch,
  });
  const fit = await ctrl.calcFit();
  assert.strictEqual(fit.pair_code, 'Ø55 H7/m6');
  assert.strictEqual(els.gdtFitResultBox.hidden, false);
  const drw = await ctrl.generateDrawing();
  assert.strictEqual(drw.drawing_id, 'DRW_MOCK_01');
  assert.strictEqual(els.gdtDrwResultBox.hidden, false);
});

setTimeout(() => {
  console.log(`test_workbench_gdt_drawing_ui.cjs PASS (${passed}/5 assertions)`);
}, 20);
