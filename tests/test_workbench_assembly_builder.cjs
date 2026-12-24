const test = require('node:test');
const assert = require('node:assert/strict');
const builder = require('../web/workbench/assembly-builder.js');
const {
  eulerToPose, poseToEuler, bindSource, fillInstances, addInstance, editMate, inspectPlan, createStore,
  filterSources, transformReferenceFace, referenceFacesForComponent,
} = builder;

const identity = eulerToPose([0, 0, 0], [0, 0, 0]);
const close = (x, y, tol = 1e-10) => assert.ok(Math.abs(x - y) < tol, `${x} != ${y}`);
const binding = (file, quantity) => ({file, quantity, task_id: 'a'.repeat(32), version: 1});
const part = (alias, file, fixed) => ({alias, file, fixed, pose: identity.slice()});
const face = component => ({component, kind: 'plane', origin_mm: [0, 0, 0], axis: [0, 0, 1]});

test('Euler conversion produces proper SolidWorks row matrices and metre offsets', () => {
  for (const angles of [[13, 27, -119], [-179, 127, 249], [73, 90, 121], [73, -90, 121], [10, 89.9999, 20]]) {
    const pose = eulerToPose([123.55, -380, 895], angles);
    const r = pose.slice(0, 9);
    for (let row = 0; row < 3; row++) for (let col = 0; col < 3; col++) {
      close([0, 1, 2].reduce((sum, k) => sum + r[row * 3 + k] * r[col * 3 + k], 0), +(row === col));
    }
    close(r[0]*(r[4]*r[8]-r[5]*r[7]) - r[1]*(r[3]*r[8]-r[5]*r[6]) + r[2]*(r[3]*r[7]-r[4]*r[6]), 1);
    assert.deepEqual(pose.slice(9), [.12355, -.38, .895, 1, 0, 0, 0]);
    const back = poseToEuler(pose);
    const roundTrip = eulerToPose(back.position, back.angles);
    roundTrip.forEach((value, index) => close(value, pose[index]));
  }
});

test('positive quarter-turns use right-hand signs and invalid coordinates are rejected', () => {
  close(eulerToPose([0, 0, 0], [0, 0, 90])[1], 1);
  close(eulerToPose([0, 0, 0], [90, 0, 0])[5], 1);
  close(eulerToPose([0, 0, 0], [0, 90, 0])[2], -1);
  assert.throws(() => eulerToPose([100001, 0, 0], [0, 0, 0]), /100000/);
  assert.throws(() => poseToEuler([1, 2]), /16 项/);
  assert.throws(() => poseToEuler([-1, ...identity.slice(1)]), /右手正交/);
});

test('source binding keeps task and native keys mutually exclusive', () => {
  const row = {number: 'A-1', source_page: 2, quantity: 1, file: '', extra: {preserve: true}};
  const src = {path: 'output/plate.SLDPRT', file: 'plate.SLDPRT', sha256: 'a'.repeat(64)};
  bindSource(row, 'native', src);
  assert.equal(row.file, src.file);
  assert.equal(row.sha256, src.sha256);
  assert.equal(row.path, src.path);
  assert.equal(Object.hasOwn(row, 'task_id'), false);
  bindSource(row, 'task', {task_id: 'b'.repeat(32), version: 5});
  assert.equal(row.version, 5);
  assert.equal(row.task_id, 'b'.repeat(32));
  assert.equal(Object.hasOwn(row, 'path'), false);
  assert.equal(Object.hasOwn(row, 'sha256'), false);
  assert.deepEqual(row.extra, {preserve: true});
  assert.equal(row.file, src.file);
});

test('BOM fill counts child parts and adds only missing top-level instances', () => {
  const plan = {scope: 'all_bom', parts: [binding('A.SLDPRT', 3), binding('B.SLDPRT', 1)],
    assembly: {top_parts: [part('A', 'A.SLDPRT', true)],
      subassemblies: [{alias: 'sub', fixed: true, parts: [part('inner', 'A.SLDPRT', false)]}]}};
  assert.equal(fillInstances(plan), 2);
  assert.deepEqual(plan.assembly.top_parts.map(row => row.alias), ['A', 'A_2', 'B']);
  assert.equal(fillInstances(plan), 0);
  assert.deepEqual(inspectPlan(plan).missing, []);
  assert.deepEqual(inspectPlan(plan).excess, []);
  const source = plan.assembly.top_parts[0];
  const duplicate = addInstance(plan.assembly, '', source);
  assert.notEqual(source.pose, duplicate.pose);
  assert.deepEqual(inspectPlan(plan).excess, [{file: 'A.SLDPRT', count: 1}]);
});

test('BOM fill starts with a fixed ground and refuses over-limit plans atomically', () => {
  const plan = {parts: [binding('Base.sldprt', 1)], assembly: {}};
  fillInstances(plan);
  assert.equal(plan.assembly.top_parts[0].fixed, true);
  const bad = {parts: [binding('A.sldprt', 95), binding('B.sldprt', 2)], assembly: {}};
  assert.throws(() => fillInstances(bad), /96/);
  assert.equal(Object.hasOwn(bad.assembly, 'top_parts'), false);
});

test('mate changes update base connectivity, accounting for child component paths', () => {
  const plan = {parts: [binding('A.sldprt', 2), binding('B.sldprt', 1)], assembly: {
    top_parts: [part('ground', 'A.sldprt', true)],
    subassemblies: [{alias: 'moving', fixed: false, parts: [part('leaf', 'B.sldprt', false)]}],
    motion_poses: [],
  }};
  const first = inspectPlan(plan);
  assert.deepEqual(first.missing, [{file: 'A.sldprt', count: 1}]);
  assert.deepEqual(first.disconnected, ['moving']);
  assert.equal(first.needsMotion, false);
  editMate(plan.assembly, 'add');
  plan.assembly.mates[0].b = face('moving/leaf');
  assert.deepEqual(inspectPlan(plan).disconnected, []);
  editMate(plan.assembly, 'copy', 0);
  assert.equal(plan.assembly.mates.length, 2);
  assert.notEqual(plan.assembly.mates[0].b, plan.assembly.mates[1].b);
  editMate(plan.assembly, 'remove', 1);
  editMate(plan.assembly, 'remove', 0);
  assert.deepEqual(inspectPlan(plan).disconnected, ['moving']);
  plan.assembly.subassemblies[0].fixed = true;
  assert.equal(inspectPlan(plan).needsMotion, false);
});

test('ignores invalid face/mate connections and detects populated motion samples', () => {
  const plan = {parts: [], assembly: {top_parts: [part('A', 'A.sldprt', true), part('B', 'B.sldprt', false)],
    mates: [{type: 'distance', a: face('A'), b: face('B')}], motion_poses: [{label: 'a'}, {label: 'b'}]}};
  assert.equal(inspectPlan(plan).invalidMates, 1);
  assert.equal(inspectPlan(plan).needsMotion, false);
  assert.deepEqual(inspectPlan(plan).disconnected, ['B']);
  plan.assembly.mates[0].distance_mm = 1;
  assert.equal(inspectPlan(plan).invalidMates, 0);
  assert.deepEqual(inspectPlan(plan).disconnected, []);
});

test('editor sync and form changes keep high-precision pose, advanced and extension fields intact', () => {
  const pose = eulerToPose([0.00000003245, -2.0000345, 14], [23.75, 0.00000003, -45.987654321]);
  const plan = {scope: 'reviewed_subset', metadata: {owner: 'fixture'}, parts: [binding('A.sldprt', 1)], assembly: {
    name: '台架', unknown_option: true,
    top_parts: [{alias: 'base', fixed: true, file: 'A.sldprt', pose, author: 'fixture'}],
    subassemblies: [{alias: 'sub', extension: 12, pose, parts: []}],
    motion_poses: [{label: 'start', targets: {sub: pose}}],
    stackup_checks: [{name: '间距', lhs_mm: [2, 3], rhs_mm: [5]}],
    nominal_thread_overlaps: [{note: '保留'}],
  }};
  const input = {value: JSON.stringify(plan)};
  const store = createStore(input);
  store.edit(p => { p.assembly.name = '原位保留'; p.assembly.top_parts[0].fixed = false; });
  const expected = structuredClone(plan);
  expected.assembly.name = '原位保留';
  expected.assembly.top_parts[0].fixed = false;
  assert.deepEqual(JSON.parse(input.value), expected);
  input.value = JSON.stringify(plan);
  assert.deepEqual(store.read(), plan);
  input.value = '{';
  assert.throws(() => store.edit(() => {}), /原文本已保留/);
  assert.equal(input.value, '{');
});

test('static native mates do not need motion samples; a single supplied sample is incomplete', () => {
  const plan = {
    parts: [binding('A.SLDPRT', 1), binding('B.SLDPRT', 1)],
    assembly: {
      top_parts: [part('A', 'A.SLDPRT', true), part('B', 'B.SLDPRT', false)],
      mates: [{type: 'coincident', a: face('A'), b: face('B')}],
      motion_poses: [],
    },
  };
  const report = inspectPlan(plan);
  assert.equal(report.needsMotion, false);
  assert.deepEqual(report.fixed, ['A']);
  assert.deepEqual(report.disconnected, []);
  plan.assembly.motion_poses = [{label: 'start'}];
  assert.equal(inspectPlan(plan).needsMotion, true);
});

test('filterSources matches multi-token queries', () => {
  const native = [
    {file: '带凸台底板.SLDPRT', path: 'output/runs/20261129/带凸台底板.SLDPRT'},
    {file: 'Flange.SLDPRT', path: 'deliverables/Flange.SLDPRT'},
  ];
  assert.equal(filterSources(native, 'native', '').length, 2);
  assert.deepEqual(filterSources(native, 'native', '凸台 20261129').map(x => x.file), ['带凸台底板.SLDPRT']);
  assert.deepEqual(filterSources(native, 'native', 'FLANGE').map(x => x.file), ['Flange.SLDPRT']);
  assert.deepEqual(filterSources(native, 'native', '不存在'), []);
});

test('referenceFacesForComponent transforms local faces into assembly world coordinates and falls back cleanly', () => {
  const sha = 'b'.repeat(64);
  const sources = {
    native_parts: [{
      file: 'Boss.SLDPRT', path: 'output/Boss.SLDPRT', sha256: sha,
      reference_faces: [{label: 'F2 顶面 (Z=24)', kind: 'plane', origin_mm: [60, 30, 24], axis: [0, 0, 1]}],
    }],
    tasks: [{
      task_id: 'a'.repeat(32), version: 5, label: '矩形安装板',
      reference_faces: [{label: 'BASE 底面 (Z=0)', kind: 'plane', origin_mm: [0, 0, 0], axis: [0, 0, -1]}],
    }],
  };
  const plan = {
    parts: [
      {file: 'Boss.SLDPRT', quantity: 1, path: 'output/Boss.SLDPRT', sha256: sha},
      {file: 'Plate.SLDPRT', quantity: 1, task_id: 'a'.repeat(32), version: 5},
      {file: 'Plain.SLDPRT', quantity: 1, task_id: 'c'.repeat(32), version: 1},
    ],
    assembly: {
      top_parts: [
        {alias: 'Boss', file: 'Boss.SLDPRT', fixed: true, pose: eulerToPose([0, 0, 0], [0, 0, 0])},
        {alias: 'Plate', file: 'Plate.SLDPRT', fixed: true, pose: eulerToPose([60, 30, 24], [0, 0, 90])},
        {alias: 'Plain', file: 'Plain.SLDPRT', fixed: true, pose: eulerToPose([10, 20, 30], [0, 0, 0])},
      ],
    },
  };
  const bossFaces = referenceFacesForComponent(plan, 'Boss', sources);
  assert.equal(bossFaces.length, 1);
  assert.deepEqual(bossFaces[0].origin_mm, [60, 30, 24]);
  assert.deepEqual(bossFaces[0].axis, [0, 0, 1]);

  const plateFaces = referenceFacesForComponent(plan, 'Plate', sources);
  assert.equal(plateFaces.length, 1);
  assert.deepEqual(plateFaces[0].origin_mm, [60, 30, 24]);
  assert.deepEqual(plateFaces[0].axis, [0, 0, -1]);

  // Verify 90-degree rotation around Z transforms local (10, 0, 0) +X -> world (0, 10, 0) +Y
  const rotated = transformReferenceFace(
    {label: '侧面', kind: 'plane', origin_mm: [10, 0, 0], axis: [1, 0, 0]},
    eulerToPose([5, 0, 0], [0, 0, 90]),
  );
  assert.deepEqual(rotated.origin_mm, [5, 10, 0]);
  assert.deepEqual(rotated.axis, [0, 1, 0]);

  // Part without metadata still receives translated fallback coordinate planes
  const plainFaces = referenceFacesForComponent(plan, 'Plain', sources);
  assert.equal(plainFaces.length, 4);
  assert.deepEqual(plainFaces[0].origin_mm, [10, 20, 30]);
});

test('autoSuggestMates detects face-to-face coincident and concentric holes without over-constraining or duplicating', () => {
  const {autoSuggestMates} = builder;
  const shaA = 'a'.repeat(64);
  const shaB = 'b'.repeat(64);
  const sources = {
    native_parts: [
      {
        file: 'Base.SLDPRT', path: 'output/Base.SLDPRT', sha256: shaA,
        reference_faces: [
          {label: '顶面', kind: 'plane', origin_mm: [60, 30, 24], axis: [0, 0, 1]},
          {label: '底面', kind: 'plane', origin_mm: [60, 30, 0], axis: [0, 0, -1]},
          {label: '孔1', kind: 'cylinder', origin_mm: [12, 6, 24], axis: [0, 0, 1], radius_mm: 4.0},
          {label: '孔2', kind: 'cylinder', origin_mm: [108, 6, 24], axis: [0, 0, 1], radius_mm: 4.0},
          {label: '孔3', kind: 'cylinder', origin_mm: [108, 54, 24], axis: [0, 0, 1], radius_mm: 4.0},
          {label: '孔4', kind: 'cylinder', origin_mm: [12, 54, 24], axis: [0, 0, 1], radius_mm: 4.0},
        ],
      },
      {
        file: 'Cover.SLDPRT', path: 'output/Cover.SLDPRT', sha256: shaB,
        reference_faces: [
          {label: '底面', kind: 'plane', origin_mm: [0, 0, 0], axis: [0, 0, -1]},
          {label: '孔1', kind: 'cylinder', origin_mm: [-48, -24, 0], axis: [0, 0, 1], radius_mm: 4.0},
          {label: '孔2', kind: 'cylinder', origin_mm: [48, -24, 0], axis: [0, 0, 1], radius_mm: 4.0},
          {label: '孔3', kind: 'cylinder', origin_mm: [48, 24, 0], axis: [0, 0, 1], radius_mm: 4.0},
          {label: '孔4', kind: 'cylinder', origin_mm: [-48, 24, 0], axis: [0, 0, 1], radius_mm: 4.0},
        ],
      },
    ],
    tasks: [],
  };
  const plan = {
    scope: 'custom',
    parts: [
      {file: 'Base.SLDPRT', quantity: 1, path: 'output/Base.SLDPRT', sha256: shaA},
      {file: 'Cover.SLDPRT', quantity: 1, path: 'output/Cover.SLDPRT', sha256: shaB},
    ],
    assembly: {
      name: 'AutoMateDemo',
      top_parts: [
        {alias: 'Base', file: 'Base.SLDPRT', fixed: true, pose: eulerToPose([0, 0, 0], [0, 0, 0])},
        {alias: 'Cover', file: 'Cover.SLDPRT', fixed: false, pose: eulerToPose([60, 30, 24], [0, 0, 0])},
      ],
      mates: [],
    },
  };

  const first = autoSuggestMates(plan, sources, {apply: true});
  // Expect 1 face-to-face coincident (flip: true) + at most 2 concentric holes (capped to avoid over-constraining!)
  assert.equal(first.planar, 1);
  assert.equal(first.concentric, 2);
  assert.equal(plan.assembly.mates.length, 3);
  const coinc = plan.assembly.mates.find(m => m.type === 'coincident');
  assert.equal(coinc.flip, true);
  assert.deepEqual(coinc.a.origin_mm, [60, 30, 24]);
  assert.deepEqual(coinc.b.origin_mm, [60, 30, 24]);

  // Running a second time must not add duplicate mates
  const second = autoSuggestMates(plan, sources, {apply: true});
  assert.equal(second.added.length, 0);
  assert.equal(plan.assembly.mates.length, 3);
});

test('autoStackInstances aligns flush along Z/Y/X with negative-origin bounds and chains into autoSuggestMates', () => {
  const {autoStackInstances, autoSuggestMates, boundsForComponent} = builder;
  const sha1 = '1'.repeat(64);
  const sha2 = '2'.repeat(64);
  const sha3 = '3'.repeat(64);
  const sources = {
    native_parts: [
      {
        file: 'Bracket.sldprt', path: 'output/Bracket.sldprt', sha256: sha1,
        bounds_mm: [-40, 0, 0, 40, 30, 12], dims_mm: [80, 30, 12],
        reference_faces: [
          {label: 'F1 底面 (Z=0)', kind: 'plane', origin_mm: [0, 15, 0], axis: [0, 0, -1]},
          {label: 'F1 顶面 (Z=12)', kind: 'plane', origin_mm: [0, 15, 12], axis: [0, 0, 1]},
        ],
      },
      {
        file: 'ShellBox.sldprt', path: 'output/ShellBox.sldprt', sha256: sha2,
        bounds_mm: [0, 0, 0, 60, 40, 30], dims_mm: [60, 40, 30],
        reference_faces: [
          {label: 'F1 底面 (Z=0)', kind: 'plane', origin_mm: [30, 20, 0], axis: [0, 0, -1]},
          {label: 'F1 顶面 (Z=30)', kind: 'plane', origin_mm: [30, 20, 30], axis: [0, 0, 1]},
        ],
      },
      {
        file: 'LoftDuct.sldprt', path: 'output/LoftDuct.sldprt', sha256: sha3,
        bounds_mm: [-25, -25, 0, 25, 25, 60], dims_mm: [50, 50, 60],
        reference_faces: [
          {label: 'L1 放样底面 (0)', kind: 'plane', origin_mm: [0, 0, 0], axis: [0, 0, -1]},
          {label: 'L1 放样顶面 (60)', kind: 'plane', origin_mm: [0, 0, 60], axis: [0, 0, 1]},
        ],
      },
    ],
    tasks: [],
  };
  const plan = {
    scope: 'custom',
    parts: [
      {number: 'P-01', file: 'Bracket.sldprt', quantity: 1, path: 'output/Bracket.sldprt', sha256: sha1},
      {number: 'P-02', file: 'ShellBox.sldprt', quantity: 1, path: 'output/ShellBox.sldprt', sha256: sha2},
      {number: 'P-03', file: 'LoftDuct.sldprt', quantity: 1, path: 'output/LoftDuct.sldprt', sha256: sha3},
    ],
    assembly: {
      name: 'AutoStack3',
      top_parts: [
        {alias: 'P01', file: 'Bracket.sldprt', fixed: true, pose: eulerToPose([0, 0, 0], [0, 0, 0])},
        {alias: 'P02', file: 'ShellBox.sldprt', fixed: false, pose: eulerToPose([0, 0, 0], [0, 0, 0])},
        {alias: 'P03', file: 'LoftDuct.sldprt', fixed: false, pose: eulerToPose([0, 0, 0], [0, 0, 0])},
      ],
      mates: [],
    },
  };

  const st = autoStackInstances(plan, sources, {axis: 'z'});
  assert.equal(st.moved, 2);
  assert.equal(st.estimated, 0);
  // Bracket [-40..40, 0..30, 0..12] center=(0,15), top Z=12
  // ShellBox [0..60, 0..40, 0..30] shifted to [-30, -5, 12] -> world [-30..30, -5..35, 12..42]
  assert.deepEqual(boundsForComponent(plan, 'P02', sources).world, [-30, -5, 12, 30, 35, 42]);
  // LoftDuct [-25..25, -25..25, 0..60] shifted to [0, 15, 42] -> world [-25..25, -10..40, 42..102]
  assert.deepEqual(boundsForComponent(plan, 'P03', sources).world, [-25, -10, 42, 25, 40, 102]);

  // Chaining into autoSuggestMates finds BOTH flush face-to-face coincident mates (Z=12 and Z=42)
  const mates = autoSuggestMates(plan, sources, {apply: true});
  assert.equal(mates.planar, 2);
  assert.equal(mates.added.every(m => m.type === 'coincident' && m.flip === true), true);

  // When all components are fixed (static assembly), autoSuggestMates safely skips fixed-to-fixed pairs
  plan.assembly.mates = [];
  plan.assembly.top_parts.forEach(p => { p.fixed = true; });
  assert.equal(autoSuggestMates(plan, sources, {apply: true}).added.length, 0);

  // Also test stacking along +X axis
  const stX = autoStackInstances(plan, sources, {axis: 'x'});
  assert.equal(stX.moved, 2);
  const w1 = boundsForComponent(plan, 'P01', sources).world;
  const w2 = boundsForComponent(plan, 'P02', sources).world;
  const w3 = boundsForComponent(plan, 'P03', sources).world;
  assert.equal(w2[0], w1[3]); // flush X min == prev X max (40)
  assert.equal(w3[0], w2[3]); // flush X min == prev X max (100)
});

test('rodriguesPose and translatePose match SolidWorks row-vector kinematics and keep pivot invariant', () => {
  const {rodriguesPose, translatePose, transformReferenceFace} = builder;
  const pivot = [10, 20, 30];
  const rot90 = rodriguesPose(pivot, [0, 0, 1], 90);
  // Orthonormal right-hand rotation check via poseToEuler
  assert.doesNotThrow(() => poseToEuler(rot90));
  // Pivot point must stay invariant under rotation around itself
  const pPivot = transformReferenceFace({kind: 'plane', origin_mm: pivot, axis: [1, 0, 0]}, rot90);
  pPivot.origin_mm.forEach((v, i) => close(v, pivot[i], 1e-6));
  pPivot.axis.forEach((v, i) => close(v, [0, 1, 0][i], 1e-6));
  // Point (20, 20, 30) (+10 X from pivot) rotates +90 deg around +Z to (10, 30, 30) (+10 Y from pivot)
  const pArm = transformReferenceFace({kind: 'plane', origin_mm: [20, 20, 30], axis: [1, 0, 0]}, rot90);
  pArm.origin_mm.forEach((v, i) => close(v, [10, 30, 30][i], 1e-6));

  // Translation along unnormalized [3, 4, 0] by 25 mm => +15 mm X, +20 mm Y
  const tr = translatePose([3, 4, 0], 25);
  close(tr[9], 0.015, 1e-12);
  close(tr[10], 0.020, 1e-12);
  close(tr[11], 0, 1e-12);
});

test('inferMotionJoints detects revolute, cylindrical, and prismatic joints and generateMotionPoses builds valid sweeps', () => {
  const {inferMotionJoints, generateMotionPoses} = builder;
  const shaA = 'a'.repeat(64);
  const shaB = 'b'.repeat(64);
  const basePlan = () => ({
    scope: 'custom',
    parts: [
      {number: 'P-01', file: 'Housing.sldprt', quantity: 1, path: 'output/Housing.sldprt', sha256: shaA},
      {number: 'P-02', file: 'Shaft.sldprt', quantity: 1, path: 'output/Shaft.sldprt', sha256: shaB},
    ],
    assembly: {
      name: 'KinematicTest',
      top_parts: [
        {alias: 'Housing', file: 'Housing.sldprt', fixed: true, pose: eulerToPose([0, 0, 0], [0, 0, 0])},
        {alias: 'Shaft', file: 'Shaft.sldprt', fixed: false, pose: eulerToPose([10, 20, 5], [0, 0, 0])},
      ],
      mates: [
        {
          type: 'concentric',
          a: {component: 'Housing', kind: 'cylinder', origin_mm: [10, 20, 0], axis: [0, 0, 1], radius_mm: 10},
          b: {component: 'Shaft', kind: 'cylinder', origin_mm: [10, 20, 5], axis: [0, 0, 1], radius_mm: 9.8},
        },
        {
          type: 'coincident', flip: true,
          a: {component: 'Housing', kind: 'plane', origin_mm: [10, 20, 5], axis: [0, 0, 1]},
          b: {component: 'Shaft', kind: 'plane', origin_mm: [10, 20, 5], axis: [0, 0, -1]},
        },
      ],
      motion_poses: [],
    },
  });

  // 1) Revolute (concentric + axial planar coincident)
  const revPlan = basePlan();
  const revJoints = inferMotionJoints(revPlan, {tasks: [], native_parts: []});
  assert.equal(revJoints.length, 1);
  assert.equal(revJoints[0].jointKind, 'revolute');
  assert.deepEqual(revJoints[0].origin_mm, [10, 20, 5]);
  assert.deepEqual(revJoints[0].axis, [0, 0, 1]);

  const revRes = generateMotionPoses(revPlan, {
    driver: 'Shaft', motion: 'rotate', origin_mm: revJoints[0].origin_mm, axis: revJoints[0].axis,
    start: 0, end: 360, steps: 9, apply: true,
  });
  assert.equal(revRes.count, 9);
  assert.equal(revPlan.assembly.motion_poses.length, 9);
  assert.equal(inspectPlan(revPlan).needsMotion, false);
  // Every pose targets ONLY movable roots (Shaft), checks interference, and keeps pivot (10,20,5) invariant
  for (const pose of revPlan.assembly.motion_poses) {
    assert.deepEqual(Object.keys(pose.targets), ['Shaft']);
    assert.equal(pose.check_interference, true);
    assert.ok(pose.position_tol_mm > 0 && pose.position_tol_mm <= 0.5);
    assert.ok(pose.pose_tol > 0 && pose.pose_tol <= 0.01);
    close(pose.targets.Shaft[9], 0.010, 1e-9);
    close(pose.targets.Shaft[10], 0.020, 1e-9);
    close(pose.targets.Shaft[11], 0.005, 1e-9);
  }
  // 90 deg pose (index 2) has R[1] == +1 (row-vector +Z rotation)
  close(revPlan.assembly.motion_poses[2].targets.Shaft[1], 1, 1e-9);

  // Degenerate 0..360 with 2 steps must be rejected
  assert.throws(() => generateMotionPoses(revPlan, {
    driver: 'Shaft', motion: 'rotate', origin_mm: [10, 20, 0], axis: [0, 0, 1], start: 0, end: 360, steps: 2,
  }), /无有效位姿变化/);

  // 2) Cylindrical (concentric only -> supports linear stroke)
  const cylPlan = basePlan();
  cylPlan.assembly.mates.pop();
  const cylJoints = inferMotionJoints(cylPlan, {tasks: [], native_parts: []});
  assert.equal(cylJoints[0].jointKind, 'cylindrical');
  assert.deepEqual(cylJoints[0].allowedMotions, ['rotate', 'translate']);
  const trRes = generateMotionPoses(cylPlan, {
    driver: 'Shaft', motion: 'translate', axis: [0, 0, 1], start: 0, end: 20, steps: 5, apply: true,
  });
  assert.equal(trRes.count, 5);
  close(cylPlan.assembly.motion_poses[0].targets.Shaft[11], 0.005, 1e-9);
  close(cylPlan.assembly.motion_poses[4].targets.Shaft[11], 0.025, 1e-9);

  // 3) Prismatic (two orthogonal planar mates -> slide axis is n1 x n2 = [1, 0, 0])
  const prisPlan = basePlan();
  prisPlan.assembly.mates = [
    {
      type: 'coincident',
      a: {component: 'Housing', kind: 'plane', origin_mm: [0, 0, 0], axis: [0, 0, 1]},
      b: {component: 'Shaft', kind: 'plane', origin_mm: [0, 0, 0], axis: [0, 0, -1]},
    },
    {
      type: 'coincident',
      a: {component: 'Housing', kind: 'plane', origin_mm: [0, 0, 0], axis: [0, 1, 0]},
      b: {component: 'Shaft', kind: 'plane', origin_mm: [0, 0, 0], axis: [0, -1, 0]},
    },
  ];
  const prisJoints = inferMotionJoints(prisPlan, {tasks: [], native_parts: []});
  assert.equal(prisJoints[0].jointKind, 'prismatic');
  assert.equal(prisJoints[0].defaultMotion, 'translate');
  assert.equal(Math.abs(prisJoints[0].axis[0]), 1);
});

test('checkMateGeometry catches fixed-fixed overdefinition, planar gap, and concentric eccentricity', () => {
  const {checkMateGeometry} = builder;
  const plan = {
    parts: [],
    assembly: {
      top_parts: [part('Base', 'A.sldprt', true), part('Fix2', 'B.sldprt', true), part('Mov', 'C.sldprt', false)],
      mates: [
        // 1) Good aligned planar mate (no warning)
        {
          type: 'coincident',
          a: {component: 'Base', kind: 'plane', origin_mm: [0, 0, 10], axis: [0, 0, 1]},
          b: {component: 'Mov', kind: 'plane', origin_mm: [5, -3, 10], axis: [0, 0, -1]},
        },
        // 2) Fixed-to-fixed mate + planar gap 4 mm
        {
          type: 'coincident',
          a: {component: 'Base', kind: 'plane', origin_mm: [0, 0, 10], axis: [0, 0, 1]},
          b: {component: 'Fix2', kind: 'plane', origin_mm: [0, 0, 14], axis: [0, 0, -1]},
        },
        // 3) Eccentric concentric mate (offset 3 mm)
        {
          type: 'concentric',
          a: {component: 'Base', kind: 'cylinder', origin_mm: [0, 0, 0], axis: [0, 0, 1], radius_mm: 10},
          b: {component: 'Mov', kind: 'cylinder', origin_mm: [3, 0, 0], axis: [0, 0, 1], radius_mm: 10},
        },
      ],
    },
  };
  const warnings = checkMateGeometry(plan);
  assert.equal(warnings.length, 3);
  assert.ok(warnings.some(w => /解除至少一端的固定/.test(w)));
  assert.ok(warnings.some(w => /间距 4 mm/.test(w)));
  assert.ok(warnings.some(w => /偏心 3 mm/.test(w)));
  assert.deepEqual(inspectPlan(plan).mateWarnings, warnings);
});
