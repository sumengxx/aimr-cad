'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const caseDesign = require('../web/workbench/case-design.js');

test('parseNumberList parses comma, Chinese comma, and space separated numbers with dedup', () => {
  assert.deepEqual(caseDesign.parseNumberList('8, 10，12; 10  14'), [8, 10, 12, 14]);
  assert.deepEqual(caseDesign.parseNumberList(''), []);
  assert.deepEqual(caseDesign.parseNumberList([66, '72', 'bad', 74]), [66, 72, 74]);
});

test('summarizeCandidateStatus keeps analytical precheck distinct from external FEA', () => {
  const s1 = caseDesign.summarizeCandidateStatus({
    geometry_status: 'planned',
    analytical_precheck_status: 'passed',
    mechanical_status: 'not_run',
    engineering_accepted: false,
  });
  assert.equal(s1.analytical.tone, 'ok');
  assert.equal(s1.mechanical.tone, 'warn');
  assert.equal(s1.engineeringAccepted, false);

  const s2 = caseDesign.summarizeCandidateStatus({
    geometry_status: 'passed',
    analytical_precheck_status: 'passed',
    mechanical_status: 'stale',
    engineering_accepted: false,
  });
  assert.equal(s2.geometry.tone, 'ok');
  assert.equal(s2.mechanical.tone, 'bad');
  assert.match(s2.mechanical.text, /失效/);
});

test('buildPlanRequestFromValues structures numeric and select fields cleanly', () => {
  const caseDef = {
    id: 'cantilever_mount_bracket',
    title: 'L 型载荷悬臂安装支座',
    function: 'cantilever_load_support',
    default_material: 'Q235B',
    interface_fields: [
      {key: 'base_width', type: 'number'},
      {key: 'wall_bolt_spec', type: 'select'},
    ],
    variant_fields: [{key: 'plate_t'}, {key: 'rib_t'}],
    load_fields: [{key: 'vertical_load_n'}],
    limit_fields: [{key: 'min_safety_factor'}],
  };
  const req = caseDesign.buildPlanRequestFromValues(caseDef, {
    task_name: '悬臂支座比选',
    material_id: 'Q235B',
    ranking_mode: 'balanced',
    interface: {base_width: '90', wall_bolt_spec: 'M8'},
    variants: {plate_t: '8, 10, 12', rib_t: '0, 8'},
    loads: {vertical_load_n: '1800'},
    limits: {min_safety_factor: '1.8'},
    envelope: {max_x_mm: '180', max_y_mm: '140', max_z_mm: '120'},
  });
  assert.equal(req.case_id, 'cantilever_mount_bracket');
  assert.equal(req.interface.base_width, 90);
  assert.equal(req.interface.wall_bolt_spec, 'M8');
  assert.deepEqual(req.variants.plate_t, [8, 10, 12]);
  assert.deepEqual(req.variants.rib_t, [0, 8]);
  assert.equal(req.loads.vertical_load_n, 1800);
  assert.equal(req.envelope.max_x_mm, 180);
});

test('summarizeFeaAudit reports passed, failed, stale, and convergence metrics accurately', () => {
  const empty = caseDesign.summarizeFeaAudit(null);
  assert.equal(empty.tone, 'warn');
  assert.equal(empty.accepted, false);

  const ok = caseDesign.summarizeFeaAudit({
    mechanical_status: 'passed',
    engineering_accepted: true,
    mesh_converged: true,
    disp_change_pct: 0.92,
    stress_change_pct: 1.45,
  });
  assert.equal(ok.tone, 'ok');
  assert.equal(ok.accepted, true);
  assert.equal(ok.converged, true);
  assert.match(ok.convergenceText, /0\.92%/);
  assert.match(ok.convergenceText, /已收敛/);

  const bad = caseDesign.summarizeFeaAudit({
    mechanical_status: 'failed',
    engineering_accepted: false,
    mesh_converged: true,
    disp_change_pct: 0.5,
    stress_change_pct: 1.1,
  });
  assert.equal(bad.tone, 'bad');
  assert.equal(bad.accepted, false);

  const stale = caseDesign.summarizeFeaAudit({
    mechanical_status: 'stale',
    engineering_accepted: false,
    mesh_converged: false,
  });
  assert.equal(stale.tone, 'bad');
  assert.match(stale.statusText, /失效/);
});

test('summarizeModalAnalysis & summarizeFeaRedesign format v3.5 modal and redesign loop states', () => {
  const mOk = caseDesign.summarizeModalAnalysis({
    modes: [{mode: 1, freq_hz: 209.15, dominant_axis: 'Z'}, {mode: 2, freq_hz: 209.16, dominant_axis: 'Y'}],
    excitation_hz: 50,
    resonance_ratio: 4.18,
    modal_passed: true,
  });
  assert.equal(mOk.available, true);
  assert.equal(mOk.tone, 'ok');
  assert.match(mOk.text, /f1=209\.15Hz\(Z\)/);
  assert.match(mOk.text, /4\.18x/);

  const mFail = caseDesign.summarizeModalAnalysis({
    modes: [{mode: 1, freq_hz: 45, dominant_axis: 'Y'}],
    modal_passed: false,
  });
  assert.equal(mFail.tone, 'bad');

  const rOk = caseDesign.summarizeFeaRedesign({
    status: 'passed',
    converged_to_accepted: true,
    iterations_executed: 2,
    accepted_candidate_id: 'C03',
    iterations: [{iteration: 1}, {iteration: 2}],
  });
  assert.equal(rOk.tone, 'ok');
  assert.match(rOk.badge, /C03/);

  const rInf = caseDesign.summarizeFeaRedesign({
    status: 'infeasible_after_fea',
    converged_to_accepted: false,
    iterations_executed: 2,
    iterations: [{iteration: 1}, {iteration: 2}],
  });
  assert.equal(rInf.tone, 'bad');
  assert.match(rInf.badge, /无 3D FEA 可行/);
});
