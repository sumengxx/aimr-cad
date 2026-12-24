'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');

const occAcc = require('../web/workbench/occ-acceptance.js');
const viewerMod = require('../web/workbench/viewer-3d.js');

function makeElement(id, initial = {}) {
  const listeners = new Map();
  return {
    id,
    hidden: Boolean(initial.hidden),
    disabled: Boolean(initial.disabled),
    checked: Boolean(initial.checked),
    value: initial.value ?? '',
    textContent: '',
    innerHTML: '',
    dataset: {},
    addEventListener(evt, fn) {
      if (!listeners.has(evt)) listeners.set(evt, []);
      listeners.get(evt).push(fn);
    },
    async click() {
      for (const fn of listeners.get('click') || []) {
        await fn({ target: this });
      }
    },
    querySelectorAll() { return []; },
  };
}

function makeFakeDoc(overrides = {}) {
  const els = new Map();
  const defs = {
    instr: { value: JSON.stringify({ version: '2.0', unit: 'mm', name: 'BadFlange', features: [] }) },
    nl: { value: '沿全局Z轴同轴阶梯圆盘，底盘外径112厚13，顶部外径58高17，中心通孔26。' },
    occBuildBtn: {},
    occAutoVerifyCheck: { checked: true },
    occAutoRepairCheck: { checked: false },
    occBuildStatus: {},
    occViewerHud: {},
    occDownloadLinks: {},
    occAcceptanceCard: { hidden: true },
    occAcceptanceBody: {},
    occRepairByDeviationBtn: { hidden: true },
    occReverifyBtn: { hidden: true },
    occPreviewStepInput: { value: '' },
    ...overrides,
  };
  for (const [k, v] of Object.entries(defs)) {
    els.set(k, makeElement(k, v));
  }
  return {
    els,
    getElementById(id) { return els.get(id) || null; },
    addEventListener() {},
  };
}

test('summarizeAcceptance enforces engineering honesty and never marks rejected builds green', () => {
  const rejectedWithoutAcc = occAcc.summarizeAcceptance({
    accepted: false,
    warnings: ['几何特征跳过'],
    acceptance: { ok: true, passed: false, status: 'FAIL', checks: [], failures: [], review_items: [], measurement: { body_count: 1 } },
  });
  assert.equal(rejectedWithoutAcc.state, 'fail');
  assert.equal(rejectedWithoutAcc.canRepair, true);

  const reviewCase = occAcc.summarizeAcceptance({
    accepted: true,
    acceptance: {
      ok: true,
      passed: true,
      status: 'PASS_WITH_REVIEW',
      checks: [{ id: 'body_count', ok: true, detail: '单一实体 (1)' }],
      failures: [],
      review_items: ['需求提及圆角特征：建议复核圆角半径。'],
      measurement: { body_count: 1, dominant_axis: 'z', dims_mm: [120, 60, 10], bounds_mm: [0, 0, 0, 120, 60, 10], holes: [], pockets: [], wall_summary: {} },
    },
  });
  assert.equal(reviewCase.state, 'review');
  assert.equal(reviewCase.canRepair, false);
  assert.equal(reviewCase.reviewItems.length, 1);
});

test('renderAcceptanceCardHtml escapes untrusted HTML and renders initial vs repaired comparison', () => {
  const summary = occAcc.summarizeAcceptance({
    accepted: true,
    repaired: true,
    repair_rounds: 1,
    step_sha256: 'ede858bdb812b834000442af5810aa72',
    initial_attempt: {
      accepted: false,
      dims_mm: [146, 92, 26],
      step_sha256: '11112222333344445555',
      acceptance: {
        passed: false,
        failures: [{ code: 'BLIND_HOLE_PIERCED', message: '<script>alert(1)</script>' }],
      },
    },
    repair_history: [
      {
        round: 1,
        status: 'passed',
        adopted: true,
        improved: true,
        failure_codes_before: ['BLIND_HOLE_PIERCED'],
        failure_codes_after: [],
      },
    ],
    acceptance: {
      ok: true,
      passed: true,
      status: 'PASS',
      checks: [{ id: 'hole_1', ok: true, detail: '孔 [16, 18] Ø9 盲孔深 12 / 留底 14 mm' }],
      failures: [],
      review_items: ['<img src=x onerror=alert(2)>'],
      measurement: {
        body_count: 1,
        dominant_axis: 'z',
        dims_mm: [146, 92, 26],
        bounds_mm: [0, 0, 0, 146, 92, 26],
        holes: [{ diameter_mm: 9 }],
        pockets: [{ depth_mm: 9 }],
        wall_summary: { min_blind_floor_mm: 9, min_hole_to_edge_mm: 10.5, min_hole_to_hole_mm: 52, min_pocket_side_wall_mm: 22 },
      },
    },
  });
  const html = occAcc.renderAcceptanceCardHtml(summary);
  assert.ok(!html.includes('<script>'));
  assert.ok(!html.includes('<img '));
  assert.ok(html.includes('&lt;img src=x onerror=alert(2)&gt;'));
  assert.ok(html.includes('初版构建（已留存）'));
  assert.ok(html.includes('BLIND_HOLE_PIERCED'));
  assert.ok(html.includes('ede858bdb8'));
  assert.ok(html.includes('1111222233'));
  assert.ok(html.includes('最小盲底厚'));
});

test('mountOccViewerPanel wires auto-verify fail -> one-click AI deviation repair -> pass & reverify', async () => {
  const doc = makeFakeDoc();
  const calls = [];
  let repairedHookInstr = null;

  const sampleMesh = { positions: [0, 0, 0, 1, 0, 0, 0, 1, 0], indices: [0, 1, 2], bbox_mm: [112, 112, 30], triangle_count: 1, edge_segment_count: 0 };
  const fakeFetch = async (url, init) => {
    const body = init?.body ? JSON.parse(init.body) : null;
    calls.push({ url, headers: init?.headers || {}, body });
    if (url === '/api/workbench/occ-build') {
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            ok: true,
            accepted: false,
            build_id: 'OCC_BAD_1',
            name: 'BadFlange',
            step_sha256: 'aaaa1111bbbb2222',
            relative_step_path: 'occ_builds/OCC_BAD_1/BadFlange.step',
            urls: { step: '/step/bad', mesh_json: '/mesh/bad' },
            warnings: ['[STEP 验收失败/AXIS_MISMATCH] 主轴实测 Y 非 Z'],
            manufacturing: { mass_properties: { volume_mm3: 154450.1 } },
            acceptance: {
              ok: true,
              passed: false,
              status: 'FAIL',
              checks: [{ id: 'body_count', ok: true, detail: '单一实体 (1)' }],
              failures: [{ code: 'AXIS_MISMATCH', message: '实测主轴为 Y，与要求的 Z 轴不符。', repair_hint: '改用 plane=front 沿 +Z 拉伸。' }],
              review_items: [],
              measurement: { body_count: 1, dominant_axis: 'y', dims_mm: [112, 30, 112], bounds_mm: [-56, 0, -56, 56, 30, 56], holes: [], pockets: [], wall_summary: {} },
            },
          };
        },
      };
    }
    if (url === '/api/workbench/occ-build-verify') {
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            ok: true,
            accepted: true,
            repaired: true,
            repair_rounds: 1,
            build_id: 'OCC_GOOD_2',
            name: 'FixedZFlange',
            step_sha256: 'cccc3333dddd4444',
            instruction: { version: '2.0', unit: 'mm', name: 'FixedZFlange', features: [{ id: 'F1', op: 'extrude', plane: 'front', depth: 13 }] },
            urls: { step: '/step/good', mesh_json: '/mesh/good' },
            warnings: [],
            initial_attempt: {
              accepted: false,
              dims_mm: [112, 30, 112],
              step_sha256: 'aaaa1111bbbb2222',
              acceptance: { passed: false, failures: [{ code: 'AXIS_MISMATCH' }] },
            },
            repair_history: [{ round: 1, status: 'passed', adopted: true, improved: true, failure_codes_before: ['AXIS_MISMATCH'], failure_codes_after: [] }],
            acceptance: {
              ok: true,
              passed: true,
              status: 'PASS',
              checks: [{ id: 'primary_axis', ok: true, detail: '主轴符合全局 Z 轴' }],
              failures: [],
              review_items: [],
              measurement: { body_count: 1, dominant_axis: 'z', dims_mm: [112, 112, 30], bounds_mm: [-56, -56, 0, 56, 56, 30], holes: [{ diameter_mm: 26 }], pockets: [], wall_summary: {} },
            },
          };
        },
      };
    }
    if (url === '/api/workbench/occ-accept') {
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            ok: true,
            passed: true,
            status: 'PASS',
            checks: [{ id: 'primary_axis', ok: true, detail: '主轴符合全局 Z 轴' }],
            failures: [],
            review_items: [],
            measurement: { body_count: 1, dominant_axis: 'z', dims_mm: [112, 112, 30], bounds_mm: [-56, -56, 0, 56, 56, 30], holes: [{ diameter_mm: 26 }], pockets: [], wall_summary: {} },
          };
        },
      };
    }
    if (url.startsWith('/mesh/')) {
      return { ok: true, status: 200, async json() { return sampleMesh; } };
    }
    throw new Error('Unexpected fetch url: ' + url);
  };

  const ctrl = viewerMod.mountOccViewerPanel({
    document: doc,
    fetch: fakeFetch,
    acceptanceModule: occAcc,
    onInstructionRepaired: (instr) => { repairedHookInstr = instr; },
  });

  // 1. Default build sends requirements_text to /api/workbench/occ-build (zero AI spend) & displays red failure + repair button
  await ctrl.buildWithOpenCascade();
  assert.equal(calls[0].url, '/api/workbench/occ-build');
  assert.ok(calls[0].body.requirements_text.includes('底盘外径112'));
  assert.equal(doc.els.get('occAcceptanceCard').hidden, false);
  assert.equal(doc.els.get('occAcceptanceCard').dataset.state, 'fail');
  assert.equal(doc.els.get('occRepairByDeviationBtn').hidden, false);
  assert.equal(doc.els.get('occReverifyBtn').hidden, false);
  assert.ok(doc.els.get('occAcceptanceBody').innerHTML.includes('AXIS_MISMATCH'));

  // 2. One-click deviation repair calls /api/workbench/occ-build-verify with X-AIMR-AI-Settings header & updates tree + UI
  await doc.els.get('occRepairByDeviationBtn').click();
  const verifyCall = calls.find((c) => c.url === '/api/workbench/occ-build-verify');
  assert.ok(verifyCall);
  assert.equal(verifyCall.headers['X-AIMR-AI-Settings'], '1');
  assert.equal(verifyCall.body.auto_repair, true);
  assert.equal(verifyCall.body.max_repair_rounds, 2);
  assert.equal(doc.els.get('occAcceptanceCard').dataset.state, 'pass');
  assert.equal(doc.els.get('occRepairByDeviationBtn').hidden, true);
  assert.equal(repairedHookInstr?.name, 'FixedZFlange');
  assert.ok(doc.els.get('occAcceptanceBody').innerHTML.includes('初版构建（已留存）'));

  // 3. One-click reverify calls /api/workbench/occ-accept on current build_id
  await doc.els.get('occReverifyBtn').click();
  const accCall = calls.find((c) => c.url === '/api/workbench/occ-accept');
  assert.ok(accCall);
  assert.equal(accCall.body.build_id, 'OCC_GOOD_2');
  assert.equal(doc.els.get('occAcceptanceCard').dataset.state, 'pass');
});

test('mountOccViewerPanel forwards drawing geometry_requirements & read_id even when text box is blank', async () => {
  const doc = makeFakeDoc({
    nl: { value: '' },
    occAutoVerifyCheck: { checked: true },
    occAutoRepairCheck: { checked: true },
  });
  const calls = [];
  const sampleMesh = { positions: [0, 0, 0, 1, 0, 0, 0, 1, 0], indices: [0, 1, 2], bbox_mm: [100, 60, 56], triangle_count: 1, edge_segment_count: 0 };
  const fakeFetch = async (url, init) => {
    const body = init?.body ? JSON.parse(init.body) : null;
    calls.push({ url, headers: init?.headers || {}, body });
    if (url === '/api/workbench/occ-build-verify') {
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            ok: true,
            accepted: true,
            repaired: false,
            repair_rounds: 0,
            build_id: 'OCC_DRAW_1',
            name: 'LBracket',
            urls: { step: '/step/draw1', mesh_json: '/mesh/draw1' },
            acceptance: {
              ok: true,
              passed: true,
              status: 'PASS',
              checks: [{ id: 'dims', ok: true, detail: '三向外形尺寸符合 [100, 60, 56]' }],
              failures: [],
              review_items: [],
              measurement: { body_count: 1, dominant_axis: 'z', dims_mm: [100, 60, 56], bounds_mm: [0, 0, 0, 100, 60, 56], holes: [], pockets: [], wall_summary: {} },
            },
          };
        },
      };
    }
    if (url === '/api/workbench/occ-accept') {
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            ok: true,
            passed: true,
            status: 'PASS',
            checks: [{ id: 'dims', ok: true, detail: '三向外形尺寸符合 [100, 60, 56]' }],
            failures: [],
            review_items: [],
            measurement: { body_count: 1, dominant_axis: 'z', dims_mm: [100, 60, 56], bounds_mm: [0, 0, 0, 100, 60, 56], holes: [], pockets: [], wall_summary: {} },
          };
        },
      };
    }
    if (url.startsWith('/mesh/')) {
      return { ok: true, status: 200, async json() { return sampleMesh; } };
    }
    throw new Error('Unexpected fetch url: ' + url);
  };

  const drawingGeomReqs = { expected_bodies: 1, expected_dims_mm: [100, 60, 56] };
  const ctrl = viewerMod.mountOccViewerPanel({
    document: doc,
    fetch: fakeFetch,
    acceptanceModule: occAcc,
    getGeometryRequirements: () => drawingGeomReqs,
    getDrawingRef: () => ({ readId: 'READ_LBRACKET_443', page: 1 }),
  });

  await ctrl.buildWithOpenCascade();
  assert.equal(calls[0].url, '/api/workbench/occ-build-verify');
  assert.deepEqual(calls[0].body.geometry_requirements, drawingGeomReqs);
  assert.equal(calls[0].body.read_id, 'READ_LBRACKET_443');
  assert.equal(calls[0].body.page, 1);
  assert.equal(calls[0].headers['X-AIMR-AI-Settings'], '1');

  await doc.els.get('occReverifyBtn').click();
  const accCall = calls.find((c) => c.url === '/api/workbench/occ-accept');
  assert.ok(accCall);
  assert.deepEqual(accCall.body.geometry_requirements, drawingGeomReqs);
});

function reviewPanel() {
  const doc = makeFakeDoc();
  const calls = [];
  const hooks = [];
  const source = { ref: { readId: 'A', page: 1 }, geometry: { expected_dims_mm: [80, 40, 20] } };
  const rejected = {
    ok: true, build_id: 'PART_A', name: 'A', urls: {}, accepted: false,
    warnings: ['跳过特征 F2'],
    acceptance: { status: 'FAIL', passed: false, failures: [{ code: 'HOLE_MISSING' }] },
  };
  const pass = { status: 'PASS', passed: true, checks: [{ id: 'dims' }], failures: [], measurement: {} };
  const ctrl = viewerMod.mountOccViewerPanel({
    document: doc, acceptanceModule: occAcc,
    getDrawingRef: () => source.ref, getGeometryRequirements: () => source.geometry,
    onInstructionRepaired: (instr) => hooks.push(instr.name),
    onArtifactCreated: (data) => hooks.push(data.build_id),
    fetch: async (url, init) => {
      calls.push({ url, body: JSON.parse(init.body) });
      const data = url.endsWith('occ-accept') ? pass : rejected;
      return { ok: true, json: async () => data };
    },
  });
  return { doc, ctrl, calls, source, hooks, rejected, pass };
}

test('clearing or switching a drawing invalidates AI repair without sending a stale read_id', async () => {
  for (const ref of [null, { readId: 'B', page: 1 }, { readId: 'A', page: 2 }]) {
    const { ctrl, calls, source, doc } = reviewPanel();
    await ctrl.buildWithOpenCascade();
    source.ref = ref;
    source.geometry = null;
    doc.els.get('nl').value = '新零件长 50';
    await doc.els.get('occRepairByDeviationBtn').click();
    assert.equal(calls.length, 1);
    await ctrl.reverifyCurrentStep();
    assert.equal(calls.length, 2);
    assert.equal(calls[1].body.build_id, 'PART_A');
    assert.equal(calls[1].body.requirements_text, '新零件长 50');
    assert.ok(!('geometry_requirements' in calls[1].body));
  }
});

test('rechecking a rejected build keeps the rejection and evidence after a passing measurement', async () => {
  const { ctrl, doc } = reviewPanel();
  await ctrl.buildWithOpenCascade();
  const current = await ctrl.reverifyCurrentStep();
  assert.equal(current.status, 'PASS');
  assert.equal(ctrl.getLastBuild().accepted, false);
  assert.equal(ctrl.getLastBuild().acceptance.failures[0].code, 'HOLE_MISSING');
  assert.equal(ctrl.getLastBuild().reverification.status, 'PASS');
  assert.equal(doc.els.get('occAcceptanceCard').dataset.state, 'fail');
});

test('a changed feature tree, cleared text or an unrelated preview cannot reuse the old repair request', async () => {
  for (const field of ['instr', 'nl']) {
    const { ctrl, calls, doc } = reviewPanel();
    await ctrl.buildWithOpenCascade();
    doc.els.get(field).value = '';
    await ctrl.repairLastBuildWithAI();
    assert.equal(calls.length, 1);
    await ctrl.previewExistingStep('replacement.step');
    await ctrl.repairLastBuildWithAI();
    assert.equal(calls.length, 2);
  }
});

test('late repair cannot update the feature tree after a new request or drawing selection', async () => {
  for (const change of ['ref', 'request']) {
    const { ctrl, hooks, source, rejected } = reviewPanel();
    Object.assign(rejected, { accepted: true, repaired: true, instruction: { name: 'stale' } });
    const pending = ctrl.buildWithOpenCascade(undefined, { autoRepair: true });
    if (change === 'ref') source.ref = null;
    else await ctrl.showBuild({ build_id: 'NEW', urls: {}, name: 'new' });
    await pending;
    assert.deepEqual(hooks, []);
    assert.equal(ctrl.getLastBuild()?.build_id, change === 'ref' ? undefined : 'NEW');
  }
});

test('review flags remain visible even after an otherwise successful repair or recheck', async () => {
  const { ctrl, doc, pass, rejected } = reviewPanel();
  Object.assign(rejected, { accepted: true, warnings: [], repaired: true, repair_rounds: 1, initial_attempt: { accepted: false },
    acceptance: { ...pass, status: 'PASS_WITH_REVIEW', review_items: ['倒角需复核'] } });
  await ctrl.buildWithOpenCascade();
  assert.equal(doc.els.get('occAcceptanceCard').dataset.state, 'review');
  assert.doesNotMatch(doc.els.get('occBuildStatus').textContent, /验收通过/);
  await ctrl.reverifyCurrentStep();
  assert.equal(doc.els.get('occAcceptanceCard').dataset.state, 'review');
  assert.equal(occAcc.summarizeAcceptance(ctrl.getLastBuild()).repairComparison.finalAccepted, false);
});

test('a failing recheck of a previously good build is visible without losing the first receipt', async () => {
  const { ctrl, doc, rejected, pass } = reviewPanel();
  Object.assign(rejected, { accepted: true, warnings: [], acceptance: { ...pass } });
  await ctrl.buildWithOpenCascade();
  Object.assign(pass, { passed: false, status: 'FAIL', failures: [{ code: 'HOLE_PCD_SPACING' }] });
  await ctrl.reverifyCurrentStep();
  assert.equal(ctrl.getLastBuild().accepted, false);
  assert.equal(ctrl.getLastBuild().originalReceipt.acceptance.status, 'PASS');
  assert.equal(doc.els.get('occAcceptanceCard').dataset.state, 'fail');
});

test('a skipped feature remains rejected even if the initial build had no measurement', async () => {
  const { ctrl, doc, rejected } = reviewPanel();
  rejected.acceptance = null;
  await ctrl.buildWithOpenCascade();
  await ctrl.reverifyCurrentStep();
  assert.equal(ctrl.getLastBuild().accepted, false);
  assert.equal(doc.els.get('occAcceptanceCard').dataset.state, 'fail');
  assert.equal(ctrl.getLastBuild().originalReceipt.acceptance, null);
});
