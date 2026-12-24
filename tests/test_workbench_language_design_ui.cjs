const test = require('node:test');
const assert = require('node:assert/strict');

const l1 = require('../web/workbench/language-design.js');

test('summarizeSessionStatus maps every lifecycle state accurately', () => {
  const clar = l1.summarizeSessionStatus({status: 'needs_clarification'});
  assert.equal(clar.canClarify, true);
  assert.equal(clar.canOptimize, false);
  assert.equal(clar.canBuild, false);

  const ready = l1.summarizeSessionStatus({status: 'ready_to_optimize'});
  assert.equal(ready.canOptimize, true);
  assert.equal(ready.canBuild, false);

  const opt = l1.summarizeSessionStatus({status: 'optimized'});
  assert.equal(opt.canBuild, true);
  assert.equal(opt.stepIndex, 2);

  const inf = l1.summarizeSessionStatus({status: 'infeasible'});
  assert.equal(inf.tone, 'bad');
  assert.equal(inf.canBuild, false);

  const ver = l1.summarizeSessionStatus({status: 'verified_native'});
  assert.equal(ver.tone, 'ok');
  assert.equal(ver.stepIndex, 3);
});

test('formatOptimizationDelta formats mass reduction, baseline, and increase', () => {
  assert.equal(l1.formatOptimizationDelta(-23.74), '-23.74% (减重)');
  assert.equal(l1.formatOptimizationDelta(0), '0.00% (基准)');
  assert.equal(l1.formatOptimizationDelta(4.5), '+4.50% (增重)');
  assert.equal(l1.formatOptimizationDelta(null), '-');
});

test('buildClarifyPayload strips blanks and preserves structured answers & default flag', () => {
  const p = l1.buildClarifyPayload(
    '  承重 180 kg  ',
    {'interface.arm_reach': ' 85 ', 'meta.material_id': '   '},
    true,
  );
  assert.equal(p.answer_text, '承重 180 kg');
  assert.deepEqual(p.structured_answers, {'interface.arm_reach': '85'});
  assert.equal(p.confirm_defaults_for_remaining, true);
});

test('formatOriginLabel maps provenance origins cleanly', () => {
  assert.equal(l1.formatOriginLabel('user_stated'), '原句直提');
  assert.equal(l1.formatOriginLabel('user_form_confirmed'), '表单确认');
  assert.equal(l1.formatOriginLabel('user_confirmed_assumption'), '用户显式采纳基准');
});

test('summarizeOpenDomainSource distinguishes AI, local zero-quota, and fallback states', () => {
  const ai = l1.summarizeOpenDomainSource({synthesis_source: 'ai_llm', ai_model_used: 'discovery/kimi-k3.1-pro'});
  assert.equal(ai.tone, 'pareto');
  assert.match(ai.badge, /kimi-k3\.1-pro/);

  const loc = l1.summarizeOpenDomainSource({synthesis_source: 'local_parametric_compiler'});
  assert.equal(loc.tone, 'ok');
  assert.equal(loc.fallback, null);

  const fb = l1.summarizeOpenDomainSource({
    synthesis_source: 'local_parametric_compiler',
    ai_fallback_reason: 'HTTP 429 quota exceeded',
  });
  assert.equal(fb.tone, 'warn');
  assert.match(fb.fallback, /429/);

  const asmLoc = l1.summarizeOpenDomainSource({
    kind: 'assembly',
    synthesis_source: 'local_parametric_compiler',
  });
  assert.equal(asmLoc.isAssembly, true);
  assert.match(asmLoc.badge, /多件装配/);

  const asmAi = l1.summarizeOpenDomainSource({
    kind: 'assembly',
    synthesis_source: 'ai_llm',
    ai_model_used: 'discovery/kimi-k3.1-pro',
  });
  assert.equal(asmAi.isAssembly, true);
  assert.equal(asmAi.tone, 'pareto');
  assert.match(asmAi.badge, /多件装配/);
});

test('summarizeFeaVerification & summarizeSessionStatus reflect independent 3D FEA acceptance', () => {
  const passedSess = l1.summarizeSessionStatus({
    status: 'verified_native',
    mechanical_status: 'passed',
    engineering_accepted: true,
  });
  assert.equal(passedSess.tone, 'ok');
  assert.match(passedSess.text, /3D FEA/);

  const failedSess = l1.summarizeSessionStatus({
    status: 'verified_native',
    mechanical_status: 'failed',
    engineering_accepted: false,
  });
  assert.equal(failedSess.tone, 'bad');

  const fvOk = l1.summarizeFeaVerification({
    mechanical_status: 'passed',
    engineering_accepted: true,
    mesh_converged: true,
  });
  assert.equal(fvOk.tone, 'ok');
  assert.equal(fvOk.accepted, true);
  assert.equal(fvOk.converged, true);

  const fvStale = l1.summarizeFeaVerification({
    mechanical_status: 'stale',
    engineering_accepted: false,
    mesh_converged: false,
  });
  assert.equal(fvStale.tone, 'bad');
  assert.match(fvStale.badge, /失效/);

  const rdOk = l1.summarizeFeaRedesign({
    status: 'passed',
    converged_to_accepted: true,
    iterations_executed: 2,
    accepted_candidate_id: 'C04',
    iterations: [{iteration: 1}, {iteration: 2}],
  });
  assert.equal(rdOk.tone, 'ok');
  assert.match(rdOk.badge, /C04/);
});

test('clarification panel guides short answers, retains invalid input and supports corrections before optimization', async (t) => {
  let inputs = [];
  const els = {};
  for (const id of ['l1ParseBtn', 'l1PromptInput', 'l1ClarifyText', 'l1ClarifyCard', 'l1MissingQuestions',
                    'l1ClarifySubmitBtn', 'l1ConfirmDefaults', 'l1OptimizeBtn', 'l1Status']) {
    els[id] = {value: '', dataset: {}, addEventListener(evt, cb) { this[evt] = cb; },
      closest() { return null; }, querySelector() { return null; }};
  }
  els.l1MissingQuestions.replaceChildren = () => { inputs = []; };
  els.l1MissingQuestions.append = (box) => inputs.push(box);
  const doc = {
    getElementById: id => els[id] || null,
    createElement: () => ({querySelectorAll: () => []}),
    querySelectorAll: () => inputs.map(box => ({dataset: {qkey: 'interface.arm_reach'}, value: box.value || ''})),
  };
  const question = {bucket:'interface', key:'arm_reach', question:'伸出距离是多少？', suggestions:['85 mm']};
  const first = {session_id:'L1_A', status:'needs_clarification', missing_questions:[question]};
  const calls = [];
  const originalFetch = global.fetch;
  t.after(() => { global.fetch = originalFetch; });
  global.fetch = async (url, init) => {
    calls.push(JSON.parse(init.body));
    if (calls.length === 2) return {ok:false, json:async () => ({detail:'单位错误'})};
    return {ok:true, json:async () => ({session:calls.length === 1 ? first :
      {...first, status:'ready_to_optimize', missing_questions:[]}})};
  };
  l1.mount({document:doc});
  els.l1PromptInput.value = '悬臂支架';
  await els.l1ParseBtn.click();
  assert.equal(els.l1Status.textContent, question.question);
  inputs[0].value = '85 kg';
  await els.l1ClarifySubmitBtn.click();
  assert.equal(inputs[0].value, '85 kg');
  assert.match(els.l1Status.textContent, /单位错误/);
  inputs[0].value = '85 mm';
  await els.l1ClarifySubmitBtn.click();
  assert.equal(inputs.length, 0);
  assert.equal(els.l1ClarifyCard.hidden, false);
  assert.equal(els.l1ConfirmDefaults.disabled, true);
  assert.equal(els.l1OptimizeBtn.disabled, false);
  els.l1ClarifyText.value = '伸出改为9厘米';
  await els.l1OptimizeBtn.click();
  assert.equal(calls.length, 3);
  await els.l1ClarifySubmitBtn.click();
  assert.deepEqual(calls[3].structured_answers, {});
  assert.equal(calls[3].answer_text, '伸出改为9厘米');
});
