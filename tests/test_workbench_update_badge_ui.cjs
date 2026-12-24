const test = require('node:test');
const assert = require('node:assert/strict');
const ub = require('../web/workbench/update-badge.js');

function makeElement(id, init = {}) {
  const listeners = new Map();
  return {
    id,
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

test('renderUpdateStatusHtml rejects non-GitHub URLs and escapes XSS cleanly', () => {
  assert.equal(ub.safeExternalReleaseUrl('https://evil.example/x.exe'), '');
  assert.equal(ub.safeExternalReleaseUrl('javascript:alert(1)'), '');
  assert.equal(ub.safeExternalReleaseUrl('https://github.com/aimr-cad/ai-modeling-robot/releases'), 'https://github.com/aimr-cad/ai-modeling-robot/releases');

  const html = ub.renderUpdateStatusHtml({
    status: 'update_available',
    update_available: true,
    current_version: '4.0.0-m4',
    latest_version: '4.0.0',
    message: '发现新版 <script>alert(1)</script>',
    repo: 'aimr-cad/ai-modeling-robot',
    release_url: 'https://evil.example/bad.exe',
  });
  assert.match(html, /发现新版 v4\.0\.0/);
  assert.doesNotMatch(html, /<script>/);
  assert.doesNotMatch(html, /evil\.example/);
});

test('renderSwCompatHtml & mountUpdateBadge run strictly on-demand checks', async () => {
  const doc = makeMockDocument([
    'openSystemCompatBtn', 'closeSystemCompatBtn', 'systemCompatDialog',
    'sysCompatSwBox', 'sysCompatUpdateBox', 'sysCompatStatus', 'checkUpdatesBtn',
  ]);
  const requestedUrls = [];
  const mockFetch = async (url) => {
    requestedUrls.push(url);
    if (url === '/api/workbench/sw-compat') {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          supported_years: [2020, 2021, 2022, 2023, 2024, 2025],
          supported_locales: ['zh-CN', 'en-US'],
          detected_year: 2024,
          detected_major: 32,
          drawing_templates: { A3: 'C:\\ProgramData\\SolidWorks\\SOLIDWORKS 2024\\templates\\gb_a3.drwdot' },
          capabilities: {
            bilingual_en_zh_planes: true,
            sheet_metal_legacy_fallback: true,
            opencascade_zero_com_fallback: true,
          },
        }),
      };
    }
    if (url.startsWith('/api/workbench/updates/check')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          status: 'up_to_date',
          update_available: false,
          current_version: '4.0.0-m4',
          latest_version: '4.0.0-m4',
          message: '当前已是最新版本 v4.0.0-m4。',
          repo: 'aimr-cad/ai-modeling-robot',
          release_url: 'https://github.com/aimr-cad/ai-modeling-robot/releases/tag/v4.0.0-m4',
        }),
      };
    }
    throw new Error(`Unexpected URL: ${url}`);
  };

  const ctrl = ub.mountUpdateBadge({ document: doc, fetch: mockFetch });
  // Zero network requests on mount!
  assert.equal(requestedUrls.length, 0);

  ctrl.openDialog();
  assert.equal(doc.map.get('systemCompatDialog').open, true);
  await ctrl.loadSwCompat();
  assert.match(doc.map.get('sysCompatSwBox').innerHTML, /SW 2024/);
  assert.match(doc.map.get('sysCompatSwBox').innerHTML, /2020 \/ 2021 \/ 2022 \/ 2023 \/ 2024 \/ 2025/);

  const res = await ctrl.checkUpdates(true);
  assert.equal(res.status, 'up_to_date');
  assert.match(doc.map.get('sysCompatUpdateBox').innerHTML, /github\.com\/aimr-cad\/ai-modeling-robot/);
  assert.ok(requestedUrls.includes('/api/workbench/updates/check?force=1'));
});
