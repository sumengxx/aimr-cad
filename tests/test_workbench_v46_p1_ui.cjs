const test = require('node:test');
const assert = require('node:assert/strict');

const viewer3d = require('../web/workbench/viewer-3d.js');

function makeEl(id, extra = {}) {
  const listeners = {};
  return {
    id,
    value: '',
    textContent: '',
    innerHTML: '',
    hidden: false,
    disabled: false,
    dataset: {},
    children: [],
    addEventListener(ev, fn) {
      listeners[ev] = listeners[ev] || [];
      listeners[ev].push(fn);
    },
    async trigger(ev, arg = {}) {
      for (const fn of (listeners[ev] || [])) await fn(arg);
    },
    querySelectorAll() {
      return [];
    },
    ...extra,
  };
}

test('normalizeSceneData preserves assembly clash_overlays for 3D highlight rendering', () => {
  const scene = viewer3d.normalizeSceneData({
    parts: [
      { id: 'p1', name: '底座', positions: [0, 0, 0, 10, 0, 0, 0, 10, 0], edges: [] },
      { id: 'p2', name: '滑块', positions: [5, 0, 0, 15, 0, 0, 5, 10, 0], edges: [] },
    ],
    bounds_mm: [0, 0, 0, 15, 10, 10],
    clash_overlays: [
      {
        id: 'clash_01',
        kind: 'static_clash',
        pair_label: '底座 × 滑块',
        volume_mm3: 1000,
        color: [0.96, 0.12, 0.14],
        positions: [5, 0, 0, 10, 0, 0, 5, 5, 0],
        normals: [0, 0, 1, 0, 0, 1, 0, 0, 1],
        edges: [5, 0, 0, 10, 0, 0],
      },
    ],
  });
  assert.equal(scene.isAssembly, true);
  assert.equal(scene.clash_overlays.length, 1);
  assert.equal(scene.clash_overlays[0].volume_mm3, 1000);
  assert.equal(scene.clash_overlays[0].pair_label, '底座 × 滑块');
});

test('viewer-3d shows clash toggle button, toggles highlight, and exports composited 2x HD PNG', async () => {
  const drawCalls = [];
  const downloads = [];

  function makeCanvas(w = 640, h = 380) {
    return makeEl('canvas', {
      width: w,
      height: h,
      clientWidth: w,
      clientHeight: h,
      getContext(kind) {
        if (kind !== '2d') return null;
        return {
          fillStyle: '',
          strokeStyle: '',
          lineWidth: 1,
          font: '',
          clearRect() {},
          fillRect(x, y, rw, rh) { drawCalls.push(['fillRect', rw, rh]); },
          drawImage(src, x, y, dw, dh) { drawCalls.push(['drawImage', src.id || 'canvas', dw, dh]); },
          beginPath() {},
          moveTo() {},
          lineTo() {},
          stroke() {},
          fill() {},
          arc() {},
          fillText() {},
          strokeRect() {},
          setLineDash() {},
        };
      },
      toDataURL(mime) {
        return `data:${mime};base64,FAKEPNG_${this.width}x${this.height}`;
      },
    });
  }

  const mainCanvas = makeCanvas(640, 380);
  mainCanvas.id = 'occViewerCanvas';
  const overlayCanvas = makeCanvas(640, 380);
  overlayCanvas.id = 'occViewerOverlay';

  const els = {
    occViewerCard: makeEl('occViewerCard'),
    occViewerCanvas: mainCanvas,
    occViewerOverlay: overlayCanvas,
    occBuildStatus: makeEl('occBuildStatus'),
    occViewerHud: makeEl('occViewerHud'),
    occDownloadLinks: makeEl('occDownloadLinks'),
    occAssemblyPartsBar: makeEl('occAssemblyPartsBar', { hidden: true }),
    occExplodeWrap: makeEl('occExplodeWrap', { hidden: true }),
    occMotionWrap: makeEl('occMotionWrap', { hidden: true }),
    occClashToggleBtn: makeEl('occClashToggleBtn', { hidden: true }),
    occScreenshotBtn: makeEl('occScreenshotBtn'),
  };

  const doc = {
    documentElement: { dataset: { theme: 'engineering' } },
    getElementById: (id) => els[id] || null,
    createElement(tag) {
      if (tag === 'canvas') return makeCanvas(10, 10);
      if (tag === 'a') {
        const link = {
          href: '',
          download: '',
          click() { downloads.push({ href: this.href, download: this.download }); },
        };
        return link;
      }
      return makeEl(tag);
    },
  };

  const fetchFn = async (url) => {
    if (url === '/api/workbench/occ-assembly/build') {
      return {
        ok: true,
        json: async () => ({
          assembly_id: 'ASM_CLASH_01',
          assembly_name: 'ClashDemoAsm',
          part_count: 2,
          total_mass_kg: 0.42,
          overall_status: 'INTERFERENCE_DETECTED',
          urls: { step: '/step', mesh_json: '/clash.mesh.json' },
        }),
      };
    }
    if (url === '/clash.mesh.json') {
      return {
        ok: true,
        json: async () => ({
          parts: [
            { id: 'a', name: '底座', positions: [0, 0, 0, 20, 0, 0, 0, 20, 0], edges: [0, 0, 0, 20, 0, 0] },
            { id: 'b', name: '滑块', positions: [10, 0, 0, 30, 0, 0, 10, 20, 0], edges: [10, 0, 0, 30, 0, 0] },
          ],
          bounds_mm: [0, 0, 0, 30, 20, 20],
          clash_overlays: [
            {
              id: 'clash_01',
              kind: 'static_clash',
              pair_label: '底座 × 滑块',
              volume_mm3: 1000,
              color: [0.96, 0.12, 0.14],
              positions: [10, 0, 0, 20, 0, 0, 10, 10, 0],
              normals: [0, 0, 1, 0, 0, 1, 0, 0, 1],
              edges: [10, 0, 0, 20, 0, 0],
            },
          ],
        }),
      };
    }
    throw new Error(`Unexpected fetch: ${url}`);
  };

  const panel = viewer3d.mountOccViewerPanel({ document: doc, fetch: fetchFn });
  await panel.loadDemoAssembly('shaft_bearing_flange');

  // Clash toggle button auto-reveals with clash count
  assert.equal(els.occClashToggleBtn.hidden, false);
  assert.equal(els.occClashToggleBtn.dataset.active, '1');
  assert.match(els.occClashToggleBtn.textContent, /干涉高亮 \(1\)/);

  // Clicking toggle turns highlight off and back on
  await els.occClashToggleBtn.trigger('click');
  assert.equal(els.occClashToggleBtn.dataset.active, '0');
  assert.match(els.occClashToggleBtn.textContent, /显示干涉 \(1\)/);

  await els.occClashToggleBtn.trigger('click');
  assert.equal(els.occClashToggleBtn.dataset.active, '1');

  // Clicking HD screenshot button composites WebGL + HUD overlay at 2x resolution & triggers PNG download
  await els.occScreenshotBtn.trigger('click');
  assert.equal(downloads.length, 1);
  assert.equal(downloads[0].download, 'ClashDemoAsm_3D.png');
  assert.match(downloads[0].href, /^data:image\/png;base64,FAKEPNG_1280x760$/);
  assert.ok(drawCalls.some((c) => c[0] === 'drawImage' && c[1] === 'occViewerCanvas' && c[2] === 1280 && c[3] === 760));
  assert.ok(drawCalls.some((c) => c[0] === 'drawImage' && c[1] === 'occViewerOverlay' && c[2] === 1280 && c[3] === 760));
  assert.match(els.occBuildStatus.textContent, /已导出高清 3D 截图/);
});
