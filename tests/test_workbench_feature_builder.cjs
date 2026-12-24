const test = require('node:test');
const assert = require('node:assert/strict');
const templates = require('../web/workbench/feature-templates.json');
const {createStore, readInstruction, referenceIssues, drawingPrompt, canEdit} =
  require('../web/workbench/feature-builder.js');

function editor(instruction) {
  const input = {value: instruction ? JSON.stringify(instruction) : ''};
  return {input, store: createStore(input)};
}

test('adds seven tile types with unique, ordered default features', () => {
  const {store} = editor();
  assert.throws(() => store.add('pattern'), /种子/);
  assert.throws(() => store.add('chamfer'), /拉伸/);
  const ops = ['extrude', 'cut', 'hole', 'pattern', 'fillet', 'chamfer', 'revolve', 'extrude'];
  assert.deepEqual(ops.map(op => store.add(op)), ['F1', 'C1', 'H1', 'P1', 'R1', 'CH1', 'REV1', 'F2']);
  const {instruction} = store.read();
  assert.equal(instruction.unit, 'mm');
  assert.equal(instruction.version, '2.0');
  assert.equal(instruction.features[3].source[0], 'H1');
  assert.equal(instruction.features[5].angle, 45);
  assert.equal(instruction.features[6].angle, 360);
  assert.deepEqual(referenceIssues(instruction.features), []);
});

test('copies and removes independently with no duplicate IDs or accidental mutation', () => {
  const {store} = editor(templates.boss_plate);
  const newId = store.copy(1);
  assert.equal(newId, 'F3');
  store.edit(2, f => { f.profile.w = 30; });
  const features = store.read().instruction.features;
  assert.equal(features[1].profile.w, 56);
  assert.equal(features[2].profile.w, 30);
  assert.equal(features[2].on, 'F1.top');
  store.remove(2);
  assert.deepEqual(store.read().instruction, templates.boss_plate);
});

test('blocks moves or deletes that break on, target, source and after references', () => {
  for (const [field, dependent] of [
    ['on', {id: 'H1', op: 'hole', on: {target: 'F1', kind: 'top', author: 'fixture'}}],
    ['target', {id: 'R1', op: 'fillet', target: 'F1.vertical_corners'}],
    ['target', {id: 'CH1', op: 'chamfer', target: 'F1.top_edges'}],
    ['source', {id: 'P1', op: 'pattern', source: ['F1']}],
    ['after', {id: 'S1', op: 'sphere', after: ['F1']}],
  ]) {
    const base = {...templates.boss_plate, features: [templates.boss_plate.features[0], dependent]};
    const {input, store} = editor(base);
    const before = input.value;
    assert.throws(() => store.move(0, 1), new RegExp(field + ' 引用 F1'));
    assert.throws(() => store.remove(0), new RegExp(field + ' 引用 F1'));
    assert.equal(input.value, before);
  }
});

test('allows independent reordering and repairs an existing forward reference', () => {
  const {store} = editor(templates.round_flange);
  store.move(2, -1);
  assert.deepEqual(store.read().instruction.features.map(f => f.id), ['F1', 'H2', 'H1']);
  const broken = {...templates.round_flange, features: [templates.round_flange.features[1], templates.round_flange.features[0]]};
  store.importText(JSON.stringify(broken));
  store.move(0, 1);
  assert.deepEqual(referenceIssues(store.read().instruction.features), []);
  const implicitFillet = {id: 'R1', op: 'fillet', radius: 2};
  const withLegacyAlias = {...templates.boss_plate, features: [templates.boss_plate.features[0], implicitFillet]};
  store.importText(JSON.stringify(withLegacyAlias));
  assert.throws(() => store.move(0, 1), /target 引用 base/);
});

test('legacy implicit IDs stay associated with their own features during reorder', () => {
  const features = [
    {op: 'extrude', depth: 9, profile: {type: 'rect'}},
    {op: 'extrude', depth: 11, profile: {type: 'rect'}},
    {op: 'hole', on: 'F1.top'},
  ];
  const {store} = editor({...templates.round_flange, features});
  store.move(0, 1);
  const result = store.read().instruction.features;
  assert.deepEqual(result.map(f => [f.id, f.depth]), [['F2', 11], ['F1', 9], ['F3', undefined]]);
  assert.equal(result[2].on, 'F1.top');
});

test('syncs form edits back to JSON and reads user-entered JSON without changing drafts', () => {
  const {input, store} = editor(templates.connector_block);
  store.name('连接块变型');
  store.edit(1, feature => { feature.positions.push([56, 24]); });
  assert.equal(JSON.parse(input.value).name, '连接块变型');
  assert.deepEqual(JSON.parse(input.value).features[1].positions.at(-1), [56, 24]);
  const raw = '  ' + JSON.stringify({...templates.stepped_shaft, name: '手写版本'}) + '\n';
  input.value = raw;
  assert.equal(store.read().instruction.name, '手写版本');
  assert.equal(input.value, raw);
  input.value = '{"features": [';
  assert.match(store.read().hint, /原文本已保留/);
  assert.throws(() => store.add('hole'), /语法错误/);
  assert.throws(() => store.importText('42'), /JSON 对象/);
  assert.equal(input.value, '{"features": [');
});

test('preserves unknown fields and advanced curves while editing ordinary features', () => {
  const advanced = [
    {id: 'S1', op: 'sphere', diameter: 10, extension: {note: '原样保留'}},
    {id: 'CS1', op: 'cut_sweep', path: {type: 'spline', points: [[0, 0]]}, checks: [1]},
    {id: 'CR1', op: 'cut_revolve', axis: 'x', verification_checks: ['CHECK-1']},
    {id: 'F9', op: 'extrude', profile: {type: 'path', segments: [{type: 'arc'}]}, depth: 12},
  ];
  const base = structuredClone(templates.boss_plate);
  Object.assign(base, {tolerances: [{band: 'H7'}], dimensions: [{id: 'D1'}], drawing: {size: 'A3'}, custom: {values: [null, true]}});
  base.features[0].custom = {purpose: '构造面'};
  base.features[0].profile.extra = 'profile metadata';
  base.features.push(...advanced);
  const {store} = editor(base);
  assert.equal(canEdit(base.features[0]), true);
  assert.ok(advanced.every(f => !canEdit(f)));
  assert.throws(() => store.edit(3, f => { f.diameter = 3; }), /高级 JSON/);
  store.edit(0, f => { f.profile.w += 10; });
  const expected = structuredClone(base);
  expected.features[0].profile.w += 10;
  assert.deepEqual(store.read().instruction, expected);
  const id = store.copy(3);
  assert.deepEqual(store.read().instruction.features[4], {...advanced[0], id});
});

test('imports Schema v1 and large unknown integers for read-only use without rewriting', () => {
  const {input, store} = editor();
  const v1 = '{"version":"1.0","name":"旧配方","base_feature":{"profile":{"type":"rect"}}}';
  store.importText(v1);
  assert.equal(store.read().kind, 'readonly');
  assert.throws(() => store.name('误改'), /Schema v1/);
  assert.equal(input.value, v1);
  const large = '{"version":"2.0","unit":"mm","features":[],"extra":9007199254740993}';
  store.importText(large);
  assert.equal(readInstruction(large).kind, 'readonly');
  assert.equal(input.value, large);
});

test('draws the handoff prompt from original marks, numbering, source pages and real units', () => {
  const text = drawingPrompt({
    family: null, label: '需复核图纸', drawing: 'valve.pdf', unit: null,
    scope: {part_number: 'P-04', pages: [5, 2, 2]},
    annotations: [
      {label: '外径', mark: 'Ø18 ±0.1', page: 2, view: 'A-A'},
      {label: '螺纹', mark: 'M8×1', page: 5, view: '俯视'},
      {label: '空值', mark: '', page: 8},
    ],
    blockers: ['厚度未标注'],
  });
  assert.match(text, /零件名称：valve.pdf/);
  assert.match(text, /零件编号：P-04/);
  assert.match(text, /来源页码：第 2 页、第 5 页/);
  assert.match(text, /外径：Ø18 ±0.1（第 2 页 · A-A）/);
  assert.match(text, /M8×1/);
  assert.match(text, /图纸通用单位待确认/);
  assert.match(text, /厚度未标注/);
  assert.match(text, /不猜测未标注尺寸/);
  assert.doesNotMatch(text, /第 8 页|需复核图纸/);
});

test('draws a useful prompt when an unsupported part has no annotations', () => {
  const text = drawingPrompt({}, {drawing: 'part.png', partNumber: 'A-15', scope: {pages: [1]}});
  assert.match(text, /零件编号：A-15/);
  assert.match(text, /来源页码：第 1 页/);
  assert.match(text, /没有可带入的原始尺寸标注/);
});

const {computePreview} = require('../web/workbench/feature-preview.js');

test('2D preview computes accurate dimensions and hole counts for all 5 templates', () => {
  const flange = computePreview(templates.round_flange);
  assert.equal(flange.empty, false);
  assert.equal(flange.dims.w, 90);
  assert.equal(flange.dims.h, 90);
  assert.equal(flange.dims.z, 12);
  assert.equal(flange.holeCount, 5);
  assert.deepEqual(flange.warnings, []);

  const boss = computePreview(templates.boss_plate);
  assert.equal(boss.dims.w, 120);
  assert.equal(boss.dims.h, 60);
  assert.equal(boss.dims.z, 24);
  assert.equal(boss.holeCount, 4);

  const shaft = computePreview(templates.stepped_shaft);
  assert.equal(shaft.dims.z, 76);
});

test('2D preview expands circular/linear patterns, supports Schema v1, and warns on out-of-bounds holes', () => {
  const patterned = computePreview({
    version: '2.0', unit: 'mm', name: '阵列预览',
    features: [
      {id: 'F1', op: 'extrude', plane: 'front', profile: {type: 'circle', cx: 0, cy: 0, r: 40}, depth: 10},
      {id: 'H1', op: 'hole', on: 'F1.top', spec: 'M6', positions: [[25, 0]], through: true},
      {id: 'P1', op: 'pattern', type: 'circular', source: ['H1'], center: [0, 0], count: 4, angle: 360},
    ],
  });
  assert.equal(patterned.holeCount, 4);
  assert.deepEqual(patterned.warnings, []);

  const oob = computePreview({
    version: '2.0', unit: 'mm', name: '越界孔',
    features: [
      {id: 'F1', op: 'extrude', plane: 'front', profile: {type: 'rect', x: 0, y: 0, w: 50, h: 40}, depth: 8},
      {id: 'H1', op: 'hole', on: 'F1.top', diameter: 10, positions: [[52, 20]], through: true},
    ],
  });
  assert.equal(oob.warnings.length, 1);
  assert.match(oob.warnings[0], /H1/);

  const v1 = computePreview({
    version: '1.0', unit: 'mm', name: '旧底板',
    base_feature: {plane: 'front', profile: {type: 'rect', x: 0, y: 0, w: 100, h: 50}, depth: 10, holes: [{spec: 'M6', pos: [15, 15]}]},
  });
  assert.equal(v1.empty, false);
  assert.equal(v1.dims.w, 100);
  assert.equal(v1.holeCount, 1);
});

const {detectBearingCode, filterHistoryParts} = require('../web/workbench/part-wizard.js');

test('part-wizard detects bearing handoff codes and filters history parts', () => {
  assert.equal(detectBearingCode('生成一个6612深沟球轴承'), '6612');
  assert.equal(detectBearingCode('做一个 6206-2RS 轴承'), '6206');
  assert.equal(detectBearingCode('做一个深沟球轴承'), '');
  assert.equal(detectBearingCode('生成一个 120x80x10 矩形底板'), null);

  const hist = [{name: '带凸台底板'}, {name: '深沟球轴承_6212_包络'}, {name: 'shaft'}];
  assert.deepEqual(filterHistoryParts(hist, '6212 轴承').map(x => x.name), ['深沟球轴承_6212_包络']);
  assert.deepEqual(filterHistoryParts(hist, 'SHAFT').map(x => x.name), ['shaft']);
  assert.equal(filterHistoryParts(hist, '').length, 3);
});

test('supports shell, mirror, loft, and sweep tiles, dependency checks, and 2D preview', () => {
  const {store} = editor();
  assert.throws(() => store.add('shell'), /基体/);
  assert.throws(() => store.add('mirror'), /镜像/);
  assert.equal(store.add('loft'), 'LF1');
  assert.equal(store.add('shell'), 'SH1');
  assert.equal(store.add('mirror'), 'M1');
  assert.equal(store.add('sweep'), 'SW1');
  const {instruction} = store.read();
  assert.equal(instruction.features[1].open_faces[0], 'LF1.top');
  assert.equal(instruction.features[2].mirror_body, true);
  assert.deepEqual(referenceIssues(instruction.features), []);
  assert.ok(instruction.features.every(f => canEdit(f)));
  assert.throws(() => store.remove(0), /open_faces 引用 LF1/);

  // 2D preview reflects mirrored width and loft height
  const mirPrev = computePreview({
    version: '2.0', unit: 'mm', name: '对称支架',
    features: [
      {id: 'F1', op: 'extrude', plane: 'front', profile: {type: 'rect', x: 0, y: 0, w: 40, h: 30}, depth: 12},
      {id: 'M1', op: 'mirror', mirror_plane: 'right', plane_offset: 0, mirror_body: true, merge: true},
    ],
  });
  assert.equal(mirPrev.empty, false);
  assert.equal(mirPrev.dims.w, 80);
  assert.equal(mirPrev.dims.h, 30);
  assert.equal(mirPrev.dims.z, 12);

  const loftPrev = computePreview({
    version: '2.0', unit: 'mm', name: '放样抽壳',
    features: [
      {id: 'LF1', op: 'loft', plane: 'front', sections: [
        {offset: 0, profile: {type: 'rect', x: -25, y: -25, w: 50, h: 50}},
        {offset: 60, profile: {type: 'circle', cx: 0, cy: 0, r: 16}},
      ]},
      {id: 'SH1', op: 'shell', thickness: 3, open_faces: ['LF1.top', 'LF1.bottom']},
    ],
  });
  assert.equal(loftPrev.empty, false);
  assert.equal(loftPrev.dims.w, 50);
  assert.equal(loftPrev.dims.z, 60);
});

test('supports rib, helix, and angled tiles and 2D preview', () => {
  const {store} = editor();
  assert.throws(() => store.add('rib'), /主体/);
  assert.equal(store.add('extrude'), 'F1');
  assert.equal(store.add('rib'), 'RB1');
  assert.equal(store.add('helix'), 'HX1');
  assert.equal(store.add('angled'), 'AG1');
  const {instruction} = store.read();
  assert.equal(instruction.features.length, 4);
  assert.ok(instruction.features.every(f => canEdit(f)));
  assert.deepEqual(referenceIssues(instruction.features), []);

  const springPrev = computePreview({
    version: '2.0', unit: 'mm', name: '弹簧',
    features: [
      {id: 'HX1', op: 'helix', mode: 'add', plane: 'front', diameter: 20, pitch: 6, revolutions: 5, section: {type: 'circle', diameter: 2.5}},
    ],
  });
  assert.equal(springPrev.empty, false);
  assert.equal(springPrev.dims.w, 22.5);
  assert.equal(springPrev.dims.z, 32.5);
});
