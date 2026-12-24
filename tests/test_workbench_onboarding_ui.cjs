const test = require('node:test');
const assert = require('node:assert/strict');
const ob = require('../web/workbench/onboarding.js');

function makeElement(id, init = {}) {
  const listeners = new Map();
  return {
    id,
    value: init.value || '',
    textContent: init.textContent || '',
    innerHTML: init.innerHTML || '',
    hidden: Boolean(init.hidden),
    open: Boolean(init.open),
    showModal() { this.open = true; this.hidden = false; },
    close() { this.open = false; this.hidden = true; },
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

test('renderReadinessHtml, renderDemoCardsHtml & renderDemoLaunchReceiptHtml escape XSS', () => {
  const rdHtml = ob.renderReadinessHtml({
    readiness: {
      opencascade_ready: true,
      storage_mode: 'user_appdata',
      data_root: 'C:\\Users\\<script>bad</script>\\AIMR',
      disk_free_gb: 51.2,
      demo_count: 3,
    },
  });
  assert.match(rdHtml, /OpenCASCADE 3D 内核就绪/);
  assert.match(rdHtml, /%LOCALAPPDATA%/);
  assert.doesNotMatch(rdHtml, /<script>/);

  const cardsHtml = ob.renderDemoCardsHtml([
    {
      demo_id: 'demo_shaft_45_30211',
      title: '45# 阶梯轴 <img src=x onerror=alert(1)>',
      category: '车磨',
      material: '45钢',
      summary: '含越程槽',
      highlights: ['精确算重 2.925 kg'],
    },
  ]);
  assert.match(cardsHtml, /data-launch-demo="demo_shaft_45_30211"/);
  assert.doesNotMatch(cardsHtml, /<img/);

  const recHtml = ob.renderDemoLaunchReceiptHtml({
    demo: { title: 'Demo Shaft' },
    occ_build: {
      name: 'Demo_Shaft',
      manufacturing: { mass_properties: { mass_kg: 2.925, volume_mm3: 372593 } },
      urls: { step: '/api/step', flat_dxf: '/api/dxf' },
    },
    dfm: { score: 100, grade: 'READY_FOR_QUOTE', grade_label: '工艺可行' },
    drawing: { download_url: '/api/pdf' },
  });
  assert.match(recHtml, /2\.925 kg/);
  assert.match(recHtml, /100 \/ 100 · 工艺可行/);
  assert.match(recHtml, /\/api\/pdf/);
  assert.match(recHtml, /\/api\/dxf/);
});

test('mountOnboarding walks 3 steps, launches demo, persists completion, and triggers callback', async () => {
  const doc = makeMockDocument([
    'openOnboardingBtn', 'onboardingWizardDialog', 'onboardingStepIndicator',
    'onboardingStep0', 'onboardingStep1', 'onboardingStep2',
    'onboardingReadinessBox', 'onboardingModesBox', 'onboardingDemoGrid',
    'onboardingPrevBtn', 'onboardingNextBtn', 'onboardingFinishBtn',
    'onboardingSkipBtn', 'onboardingOpenAIBtn', 'onboardingStatus',
    'homeDemoProjectsGrid', 'homeDemoStatus', 'homeDemoReceiptBox',
  ]);
  doc.map.get('homeDemoReceiptBox').hidden = true;

  const posted = [];
  const mockFetch = async (url, opts = {}) => {
    if (url === '/api/workbench/onboarding/state' && (!opts.method || opts.method === 'GET')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          completed: false,
          dismissed: false,
          should_show_wizard: true,
          preferred_mode: 'opensource_local',
          readiness: { opencascade_ready: true, storage_mode: 'portable_workspace', data_root: 'C:\\AIMR', disk_free_gb: 52.0, demo_count: 3 },
        }),
      };
    }
    if (url === '/api/workbench/onboarding/state' && opts.method === 'POST') {
      const payload = JSON.parse(opts.body);
      posted.push({ url, payload });
      return {
        ok: true,
        status: 200,
        json: async () => ({ completed: Boolean(payload.completed), dismissed: Boolean(payload.dismissed), should_show_wizard: false }),
      };
    }
    if (url === '/api/workbench/demos') {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          demos: [
            { demo_id: 'demo_shaft_45_30211', title: '45# 钢车磨阶梯轴', category: '回转体', material: '45钢', summary: '测试', highlights: ['A'] },
            { demo_id: 'demo_sheet_metal_l_bracket', title: 'Q235 折弯支架', category: '钣金', material: 'Q235', summary: '测试', highlights: ['B'] },
          ],
        }),
      };
    }
    if (url.startsWith('/api/workbench/demos/demo_shaft_45_30211/launch')) {
      posted.push({ url, payload: JSON.parse(opts.body) });
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          demo: { demo_id: 'demo_shaft_45_30211', title: '45# 钢车磨阶梯轴' },
          instruction: { version: '2.0', name: 'Demo_Stepped_Shaft_45_30211' },
          occ_build: {
            build_id: 'OCC_DEMO_1',
            relative_step_path: 'occ_builds/OCC_DEMO_1/Demo_Stepped_Shaft_45_30211.step',
            relative_build_dir: 'occ_builds/OCC_DEMO_1',
            manufacturing: { mass_properties: { mass_kg: 2.9249, volume_mm3: 372593.16 } },
            urls: { step: '/api/workbench/occ-builds/OCC_DEMO_1/file/step' },
          },
          dfm: { score: 100, status: 'READY_FOR_QUOTE' },
          drawing: { download_url: '/api/workbench/production-drawings/DRW_1/pdf' },
        }),
      };
    }
    throw new Error(`Unexpected URL: ${url}`);
  };

  let launchedPayload = null;
  const ctrl = ob.mountOnboarding({
    document: doc,
    fetch: mockFetch,
    autoLoad: false,
    onDemoLaunched: async (d) => { launchedPayload = d; },
  });

  // 1. First run auto-opens wizard on Step 0
  await ctrl.loadStateAndDemos();
  assert.equal(doc.map.get('onboardingWizardDialog').open, true);
  assert.equal(ctrl.getStep(), 0);
  assert.equal(doc.map.get('onboardingStep0').hidden, false);
  assert.equal(doc.map.get('onboardingStep1').hidden, true);
  assert.match(doc.map.get('homeDemoProjectsGrid').innerHTML, /demo_sheet_metal_l_bracket/);

  // 2. Step navigation 0 -> 1 -> 2
  ctrl.showStep(1);
  assert.equal(doc.map.get('onboardingStep1').hidden, false);
  assert.equal(doc.map.get('onboardingPrevBtn').hidden, false);
  ctrl.showStep(2);
  assert.equal(doc.map.get('onboardingStep2').hidden, false);
  assert.equal(doc.map.get('onboardingFinishBtn').hidden, false);
  assert.equal(doc.map.get('onboardingNextBtn').hidden, true);

  // 3. Launch demo -> persists completion, closes dialog, renders receipt & triggers callback
  const res = await ctrl.launchDemo('demo_shaft_45_30211');
  assert.equal(res.ok, true);
  assert.equal(doc.map.get('onboardingWizardDialog').open, false);
  assert.equal(doc.map.get('homeDemoReceiptBox').hidden, false);
  assert.match(doc.map.get('homeDemoReceiptBox').innerHTML, /2\.9249 kg/);
  assert.equal(launchedPayload.occ_build.build_id, 'OCC_DEMO_1');
  assert.ok(posted.some((p) => p.url === '/api/workbench/onboarding/state' && p.payload.completed === true));
});
