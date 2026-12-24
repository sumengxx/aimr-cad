const test = require('node:test');
const assert = require('node:assert/strict');
const projects = require('../web/workbench/project-workspace.js');
const viewer = require('../web/workbench/viewer-3d.js');

test('revision comparison aligns by feature ID and exposes order, parameters and results', () => {
  const a = { instruction: {features:[{id:'F1', depth:10}, {id:'F2',diameter:6}]}, volume_mm3:40000 };
  const b = { instruction: {features:[{id:'F2',diameter:6}, {id:'F1',depth:12}]}, volume_mm3:48000 };
  const diff = projects.versionDiff(a,b);
  assert.deepEqual(diff.find(x => x.path === '参数.特征.F1.depth'), {path:'参数.特征.F1.depth', before:10, after:12});
  assert.equal(diff.length,3);
  assert.deepEqual(projects.versionDiff(a,a),[]);
  assert.equal(projects.versionDiff(a, {instruction:{features:[]}}).some(x=>x.path==='参数.特征.F2'),true);
});

test('selected project follows both OCC build paths, resetting draft clears the old build', async () => {
  let context = {project_id:'PRJ_X',parent_version:3,save_version:true};
  const calls = [];
  const doc = {getElementById:()=>null,addEventListener(){}};
  const ctrl = viewer.mountOccViewerPanel({document:doc, getVersionContext:()=>context,
    fetch:async (url, init)=>{
      calls.push([url, JSON.parse(init.body),init.headers]);
      return {ok:true,json:async()=>({build_id:'OCC_A',name:'sample',urls:{}})};
    }});
  await ctrl.buildWithOpenCascade({name:'A'});
  assert.equal(ctrl.getLastBuild().build_id,'OCC_A');
  ctrl.resetForDraft();
  assert.equal(ctrl.getLastBuild(),null);
  assert.equal(ctrl.isBusy(),false);
  await ctrl.buildWithOpenCascade({name:'B'},{requirementsText:'底板',autoRepair:true});
  assert.ok(calls[1][0].endsWith('occ-build-verify'));
  for (const [,body,headers] of calls) {
    assert.equal(body.project_id,'PRJ_X');
    assert.equal(body.parent_version,3);
    assert.equal(headers['X-AIMR-Versions'],'1');
  }
  context = null;
  await ctrl.buildWithOpenCascade({name:'independent'});
  assert.equal(calls[2][1].save_version,undefined);
});
