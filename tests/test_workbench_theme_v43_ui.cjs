const test = require('node:test');
const assert = require('node:assert/strict');
const theme = require('../web/workbench/theme-switcher.js');
const { mountOnboarding } = require('../web/workbench/onboarding.js');
const { createViewer3D, mountOccViewerPanel } = require('../web/workbench/viewer-3d.js');

class DetailEvent extends Event {
  constructor(type, options) {
    super(type, options);
    this.detail = options.detail;
  }
}

function makeElement() {
  const listeners = new Map();
  const attributes = new Map();
  return {
    dataset: {},
    addEventListener: (type, listener) => listeners.set(type, listener),
    click: () => listeners.get('click')?.(),
    setAttribute: (name, value) => attributes.set(name, value),
    getAttribute: (name) => attributes.get(name),
    removeAttribute: (name) => attributes.delete(name),
    showModal() { this.open = true; },
    close() { this.open = false; },
  };
}

function makeDocument(ids, storage) {
  const doc = new EventTarget();
  const elements = new Map(ids.map((id) => [id, makeElement()]));
  doc.getElementById = (id) => elements.get(id);
  doc.documentElement = { dataset: {} };
  doc.defaultView = { CustomEvent: DetailEvent, localStorage: storage };
  return doc;
}

test('theme defaults, toggles, emits events, and restores classic on reload', () => {
  const values = new Map([['aimr_theme', 'invalid']]);
  const storage = {
    getItem: (key) => values.get(key),
    setItem: (key, value) => values.set(key, value),
  };
  const doc = makeDocument(['themeToggleBtn'], storage);
  const changed = [];
  doc.addEventListener('aimr:themechange', (event) => changed.push(event.detail));
  assert.equal(theme.DEFAULT_THEME, 'anime_sky');
  assert.equal(theme.normalizeTheme('constructor'), 'anime_sky');
  assert.equal(theme.normalizeTheme(['classic']), 'anime_sky');
  const button = theme.mountThemeSwitcher({ document: doc });
  assert.equal(doc.documentElement.dataset.theme, 'anime_sky');
  assert.equal(button.textContent, '🎨 晴空绘境');
  button.click();
  assert.equal(doc.documentElement.dataset.theme, 'classic');
  assert.equal(values.get('aimr_theme'), 'classic');
  assert.equal(button.textContent, '📐 经典蓝图');
  assert.match(button.getAttribute('aria-label'), /经典工业蓝图/);

  const reloaded = makeDocument(['themeToggleBtn'], storage);
  assert.equal(theme.mountThemeSwitcher({ document: reloaded }).textContent, '📐 经典蓝图');
  assert.equal(reloaded.documentElement.dataset.theme, 'classic');
  button.click();
  assert.equal(values.get('aimr_theme'), 'anime_sky');
  assert.deepEqual(changed, [{ theme: 'anime_sky' }, { theme: 'classic' }, { theme: 'anime_sky' }]);
});

test('theme control works with blocked localStorage and can be imported without a DOM', () => {
  assert.equal(theme.applyTheme('classic'), 'classic');
  assert.equal(theme.mountThemeSwitcher(), null);
  const doc = makeDocument(['themeToggleBtn']);
  Object.defineProperty(doc.defaultView, 'localStorage', {
    get() { throw new Error('Storage is blocked'); },
  });
  const button = theme.mountThemeSwitcher({ document: doc });
  button.click();
  assert.equal(doc.documentElement.dataset.theme, 'classic');
  assert.equal(button.textContent, '📐 经典蓝图');
});

test('theme changes repaint WebGL with the exact clear colors', () => {
  const doc = makeDocument([]);
  const colors = [];
  const noop = () => {};
  const gl = {
    createShader: () => ({}), shaderSource: noop, compileShader: noop,
    createProgram: () => ({}), attachShader: noop, linkProgram: noop,
    viewport: noop, clear: noop, clearColor: (...rgba) => colors.push(rgba),
  };
  createViewer3D({ ownerDocument: doc, getContext: () => gl });
  theme.applyTheme('anime_sky', { document: doc });
  theme.applyTheme('classic', { document: doc });
  assert.deepEqual(colors, [[0.918, 0.958, 0.996, 1], [0.935, 0.952, 0.975, 1]]);
  createViewer3D({ getContext: () => gl }).render();
  assert.deepEqual(colors.at(-1), [0.935, 0.952, 0.975, 1]);
});

test('step 3 completes onboarding, closes the modal and launches the existing valve preset once', async () => {
  const doc = makeDocument([
    'onboardingWizardDialog', 'onboardingLaunchValveBtn',
    'onboardingProgress0', 'onboardingProgress1', 'onboardingProgress2',
    'occLoadValveAsmBtn', 'occBuildStatus',
  ]);
  const dialog = doc.getElementById('onboardingWizardDialog');
  const actions = [];
  const fetch = async (url, opts) => {
    actions.push([url, JSON.parse(opts.body)]);
    if (url === '/api/workbench/onboarding/state') {
      return { ok: true, json: async () => ({ completed: true }) };
    }
    return {
      ok: true,
      json: async () => ({ part_count: 24, interference_free: true, assembly_name: '截止止回阀' }),
    };
  };
  let viewerOpened = false;
  const viewerReady = new Promise((resolve) => {
    mountOccViewerPanel({ document: doc, fetch, onArtifactCreated: resolve });
  });
  const ctrl = mountOnboarding({
    document: doc, fetch, autoLoad: false,
    onOpenValveViewer: () => { viewerOpened = !dialog.open; },
  });
  ctrl.openWizard(0);
  assert.equal(doc.getElementById('onboardingProgress0').getAttribute('aria-current'), 'step');
  ctrl.showStep(2);
  assert.equal(doc.getElementById('onboardingProgress0').dataset.state, 'done');
  assert.equal(doc.getElementById('onboardingProgress0').getAttribute('aria-current'), undefined);
  assert.equal(doc.getElementById('onboardingProgress2').getAttribute('aria-current'), 'step');
  const shortcut = doc.getElementById('onboardingLaunchValveBtn');
  const launch = shortcut.click();
  await shortcut.click();
  await launch;
  assert.equal((await viewerReady).part_count, 24);
  assert.equal(dialog.open, false);
  assert.equal(viewerOpened, true);
  assert.deepEqual(actions, [
    ['/api/workbench/onboarding/state', { completed: true, preferred_mode: 'opensource_local' }],
    ['/api/workbench/occ-assembly/build', { demo_preset: 'feed_check_valve', check_interference: true }],
  ]);
});
