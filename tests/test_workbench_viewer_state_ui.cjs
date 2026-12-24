'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const viewer = require('../web/workbench/viewer-3d.js');

test('incomplete, skipped, ambiguous and absent results never display clearance', () => {
  for (const [status, message] of [
    ['INCOMPLETE', '未完成'], ['NOT_CHECKED', '未执行'], ['REVIEW_REQUIRED', '待复核'], [undefined, '无完整'],
  ]) {
    const data = {parts: [{id: 'A'}], interference_status: status};
    const html = viewer.renderAssemblyPartsHtml(viewer.normalizeSceneData(data));
    for (const text of [viewer.summarizeMesh(data), html]) {
      assert.ok(text.includes(message));
      assert.doesNotMatch(text, /零干涉/);
    }
  }
  const scene = viewer.normalizeSceneData({parts: [{id: 'a'}], interference_status: 'INCOMPLETE',
    failed_pairs: [{part_a_id: '<b>', part_b_id: 'b'}],
    interferences: [{part_a_name: 'A', part_b_name: 'B', volume_mm3: 2}]});
  const html = viewer.renderAssemblyPartsHtml(scene);
  assert.match(html, /检出 1 处干涉/);
  assert.match(html, /&lt;b&gt; ↔ b 计算失败/);
});

test('legacy clearance cannot prove that checks ran', () => {
  const old = {parts: [{id: 'a'}], interference_free: true, interference_status: 'CLEARANCE_OK', interferences: []};
  for (const text of [viewer.summarizeMesh(old), viewer.renderAssemblyPartsHtml(viewer.normalizeSceneData(old))]) {
    assert.match(text, /重新检查/);
    assert.doesNotMatch(text, /零干涉/);
  }
});

function fixture(fetch) {
  const els = {occViewerHud: {}, occDownloadLinks: {}, occBuildStatus: {}, occBuildBtn: {addEventListener() {}}};
  const ctrl = viewer.mountOccViewerPanel({document: {getElementById: id => els[id]}, fetch});
  return {ctrl, els};
}

test('a failed mesh fetch keeps only the actual new export, then clears it on STEP selection', async () => {
  const {ctrl, els} = fixture(async url => url === '/bad' ? {ok: false, status: 404} :
    {ok: true, json: async () => ({positions: [0, 0, 0], source_file: 'picked.step', triangle_count: 1})});
  await ctrl.showBuild({build_id: 'A', urls: {step: '/old', mesh_json: '/mesh'}});
  await ctrl.showBuild({build_id: 'B', warnings: ['未创建倒角'], urls: {step: '/new', mesh_json: '/bad'}});
  assert.match(els.occBuildStatus.textContent, /未创建倒角.+预览失败.+404/);
  assert.match(els.occDownloadLinks.innerHTML, /\/new/);
  assert.doesNotMatch(els.occDownloadLinks.innerHTML, /\/old/);
  assert.equal(els.occBuildBtn.disabled, false);
  await ctrl.previewExistingStep('picked.step');
  assert.equal(els.occDownloadLinks.innerHTML, '');
  assert.equal(ctrl.getLastBuild(), null);
});

test('an earlier build arriving late cannot replace the selected model', async () => {
  let resolveFirst;
  const {ctrl, els} = fixture(url => url === '/slow' ? new Promise(resolve => { resolveFirst = resolve; }) :
    Promise.resolve({ok: true, json: async () => ({positions: [1, 2, 3]})}));
  const pending = ctrl.showBuild({build_id: 'A', urls: {step: '/a', mesh_json: '/slow'}});
  assert.equal(els.occBuildBtn.disabled, true);
  await ctrl.showBuild({build_id: 'B', urls: {step: '/b', mesh_json: '/fast'}});
  resolveFirst({ok: true, json: async () => ({positions: [0, 0, 0]})});
  assert.equal(await pending, null);
  assert.equal(ctrl.getLastBuild().build_id, 'B');
  assert.match(els.occDownloadLinks.innerHTML, /\/b"/);
  assert.doesNotMatch(els.occDownloadLinks.innerHTML, /\/a"/);
});
