const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const vm = require('node:vm');

const root = path.resolve(__dirname, '..');
const htmlPath = path.join(root, 'web', 'workbench', 'index.html');
let html;
if (fs.existsSync(htmlPath)) {
  html = fs.readFileSync(htmlPath, 'utf8').replace(/\r\n/g, '\n');
} else {
  const source = fs.readFileSync(path.join(root, 'run_web.py'), 'utf8').replace(/\r\n/g, '\n');
  const literal = source.match(/^_INDEX_HTML = """([\s\S]*?)^"""/m)?.[1];
  assert.ok(literal, 'expected the workbench HTML file or Python string');
  const escapes = {n: '\n', r: '\r', t: '\t', '"': '"', "'": "'", '\\': '\\', '\n': ''};
  html = literal.replace(/\\(x[0-9a-f]{2}|u[0-9a-f]{4}|U[0-9a-f]{8}|[0-7]{1,3}|[\s\S])/gi,
    (match, token) => {
      if (Object.hasOwn(escapes, token)) return escapes[token];
      if (token.length > 1 && /^[xu]/i.test(token)) return String.fromCodePoint(parseInt(token.slice(1), 16));
      if (/^[0-7]+$/.test(token)) return String.fromCharCode(parseInt(token, 8));
      return match;
    });
}
const scripts = [...html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi)]
  .filter(([, attributes]) => !/\bsrc\s*=/.test(attributes)).map(match => match[2]);

test('both upload interfaces accept DXF and expose the vector controls', () => {
  for (const id of ['drawingFile', 'drawingReference', 'workshopImageInput']) {
    const input = html.match(new RegExp('<input[^>]*\\bid="' + id + '"[^>]*>'))?.[0];
    assert.ok(input, id);
    assert.ok(input.match(/\baccept="([^"]*)"/)?.[1].split(',').includes('.dxf'), id);
  }
  assert.match(html, /id="workshopVectorPlanBtn"[^>]*>📐 离线矢量读图（零额度）/);
  assert.match(html, /id="drawingVectorSummary"[^>]*role="status"/);
});

test('all inline scripts and workbench modules compile', () => {
  assert.ok(scripts.length > 0);
  scripts.forEach((script, index) => new vm.Script(script, {filename: `inline-${index + 1}.js`}));
  const dir = path.join(root, 'web', 'workbench');
  for (const file of fs.readdirSync(dir).filter(file => file.endsWith('.js'))) {
    new vm.Script(fs.readFileSync(path.join(dir, file), 'utf8'), {filename: file});
  }
});

function runVectorAction(response) {
  const script = scripts.find(source => source.includes('async function runWorkshopVectorPlan()'));
  const body = script.slice(script.indexOf('async function runWorkshopVectorPlan()'), script.indexOf('function parseInstr()'));
  const events = [];
  const handler = new Map();
  const fields = {
    instr: {value: 'previous'},
    nl: {value: ''},
    workshopVectorPlanBtn: {addEventListener(event, action) { handler.set(event, action); }},
  };
  const context = vm.createContext({
    events, fields, advancedBusy: false, lastAIInstruction: null, lastDrawingGeometryReqs: null,
    lastWorkshopReadId: 'vector id', workshopSupportsVectorPlan: () => true,
    workshopDrawingPage: () => 2, advancedAction: async action => action(),
    $: id => fields[id],
    post: async (...args) => { events.push(['post', ...args]); return response; },
    show: (...args) => events.push(['show', ...args]),
    showWorkshopVectorSummary: summary => events.push(['summary', summary]),
    window: {}, setBuiltBinding() {}, setBuiltStlUrl() {}, setRenderedViews() {},
    renderDeliverables() {}, setRepairContext() {}, setWorkflowStep() {},
    updateInstructionText(text) { fields.instr.value = text; events.push(['preview-input', text]); },
  });
  vm.runInContext(body, context);
  return Promise.resolve(handler.get('click')()).then(() => ({context, events, fields}));
}

test('offline action loads the instruction and binds STEP acceptance to the same plan', async () => {
  const instruction = {version: '2.0', features: [{op: 'extrude'}]};
  const requirements = {expected_dims_mm: [120, 80, 16]};
  const {context, events, fields} = await runVectorAction({status: 200, data: {
    vector_offline_used: true, instruction, geometry_requirements: requirements, compliance_ok: true,
  }});
  const call = events.find(([kind]) => kind === 'post');
  assert.equal(call[1], '/api/workbench/drawing-reads/vector%20id/vector-plan');
  assert.equal(call[2].page, 2);
  assert.equal(call[3]['X-AIMR-Drawing'], '1');
  assert.deepEqual(JSON.parse(fields.instr.value), instruction);
  assert.equal(context.lastDrawingGeometryReqs, requirements);
  assert.equal(context.lastAIInstruction, 'previous');
  assert.ok(events.some(([kind]) => kind === 'preview-input'));
  assert.equal(events.at(-1)[1], '已零额度离线矢量重建（0 次云端调用）');
});

test('offline rejection preserves the draft and routes diagnostics through text sinks', async () => {
  const reason = '<img src=x onerror=alert(1)>';
  const {events, fields} = await runVectorAction({status: 200, data: {
    vector_offline_used: false, reason, missing_dimensions: ['板厚'], conflicts: ['120 / 110 mm'],
  }});
  assert.equal(fields.instr.value, 'previous');
  assert.equal(events.at(-1)[1], reason);
  assert.match(events.at(-1)[2], /板厚[\s\S]*120 \/ 110/);
  const inline = scripts.find(source => source.includes('function show(head, body)'));
  assert.match(inline, /\$\('out'\)\.textContent\s*=/);
  assert.match(inline, /badge\.textContent\s*=\s*label/);
  const intake = fs.readFileSync(path.join(root, 'web', 'workbench', 'drawing.js'), 'utf8');
  assert.match(intake, /vectorSummary\.textContent\s*=\s*label/);
});
