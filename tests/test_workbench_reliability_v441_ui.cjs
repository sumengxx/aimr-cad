'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const viewer = require('../web/workbench/viewer-3d.js');
const batch = require('../web/workbench/batch-parts.js');

function stroke() {
  const stations = [0, 7.5, 15].map((value, station) => ({
    station, value, fraction: station / 2, unit: 'mm', status: 'CLEARANCE_OK',
    clashes: [], failed_pairs: 0, clash_count: 0,
  }));
  return {
    parts: [{id: 'moving'}, {id: 'fixed'}],
    interference_status: 'CLEARANCE_OK', interference_free: true, interferences: [],
    failed_pairs: [], thread_candidates: [],
    motion_joints: [{id: 'travel', steps: 3, unit: 'mm'}],
    motion_sweeps: [{id: 'travel', all_clear: true, stations}],
  };
}

function checkWarning(data, message) {
  const html = viewer.renderAssemblyPartsHtml(viewer.normalizeSceneData(data));
  for (const text of [viewer.summarizeMesh(data), html]) {
    assert.match(text, message);
    assert.doesNotMatch(text, /零干涉|tone-ok/);
  }
  return html;
}

test('legacy static clearance cannot hide a 2000 cubic mm stroke clash', () => {
  const data = stroke();
  const sweep = data.motion_sweeps[0];
  sweep.all_clear = false;
  Object.assign(sweep.stations[2], {status: 'INTERFERENCE_DETECTED', clash_count: 1,
    clashes: [{part_a_id: '<moving>', part_b_id: 'fixed', volume_mm3: 2000}]});
  const html = checkWarning(data, /行程干涉/);
  assert.match(html, /15 mm.*&lt;moving&gt; ↔ fixed.*2000 mm³/);
});

test('sampling is explicitly scoped and missing or failed stations require review', () => {
  const data = stroke();
  assert.match(viewer.summarizeMesh(data), /采样 3 个工位通过/);
  data.motion_sweeps[0].stations[0].failed_pairs = 1;
  assert.match(checkWarning(data, /未完成/), /0 mm 计算失败/);
  data.motion_sweeps[0].stations.shift();
  checkWarning(data, /未完成/);
  data.motion_sweeps = [];
  data.motion_status = 'NOT_CHECKED';
  checkWarning(data, /行程未检查/);
  checkWarning({...stroke(), overall_status: 'INCOMPLETE'}, /综合检查未通过/);
  assert.deepEqual(viewer.computeMotionOffset({id: 'A'}, {motion_joints: [
    {parts: ['A'], min_val: 4, max_val: 8, axis: [1, 0, 0]},
  ]}, 0), [4, 0, 0]);
});

test('an unmeasured old axis and a measured right angle cannot pass', () => {
  const data = stroke();
  const mate = {part_id: 'moving', target: 'fixed', mate_type: 'axis_align', ok: true, angle_error_deg: 0};
  data.mate_report = [mate];
  assert.match(checkWarning(data, /配合待复核/), /未能实测/);
  Object.assign(mate, {axis_verified: true, ok: false, angle_error_deg: 90, datum_angle_deg: 90, pos_error_mm: 0});
  assert.match(checkWarning(data, /配合待复核/), /夹角 90°/);
});

test('batch planning and repairs stop when a draft still requires confirmation', () => {
  for (const fields of [{protocol_status: 'clarify_required'}, {protocol_status: 'audit_failed'},
      {spec_card: {ready_to_build: false}}, {clarify_blockers: [{message: '板厚'}]}, {out_of_scope: true}]) {
    assert.ok(batch.planningBlock({status: 200, data: {...fields, instruction: {features: []}}}));
  }
  assert.match(batch.planningBlock({status: 422, data: {detail: '请先确认建模要求。单位'}}), /单位/);
  assert.equal(batch.planningBlock({status: 200, data: {instruction: {}, protocol_status: 'ready'}}), '');
});
