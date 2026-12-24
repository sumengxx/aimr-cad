const test = require('node:test');
const assert = require('node:assert/strict');
const viewer3d = require('../web/workbench/viewer-3d.js');

test('normalizeSceneData preserves motion_joints, motion_sweeps, and mate_report', () => {
  const scene = viewer3d.normalizeSceneData({
    assembly_name: 'Valve_Motion_Test',
    bounds: [-50, -50, 0, 50, 50, 200],
    mate_report: [{ part_id: 'spindle', target: 'valve', mate_type: 'on_top', pos_error_mm: 0, ok: true }],
    motion_joints: [{
      id: 'spindle_stroke',
      label: '阀杆开度行程 (0–12 mm)',
      type: 'prismatic',
      parts: ['spindle', 'valve'],
      axis: [0, 0, 1],
      min_val: 0,
      max_val: 12,
      unit: 'mm',
    }],
    motion_sweeps: [{ id: 'spindle_stroke', all_clear: true, station_count: 5 }],
    parts: [
      { id: 'body', name: 'Body', positions: [0, 0, 0], normals: [0, 0, 1], edges: [], explode_vector: [0, 0, -20] },
      { id: 'spindle', name: 'Spindle', positions: [0, 0, 10], normals: [0, 0, 1], edges: [], explode_vector: [0, 0, 50] },
    ],
  });

  assert.equal(scene.isAssembly, true);
  assert.equal(scene.mate_report.length, 1);
  assert.equal(scene.motion_joints.length, 1);
  assert.equal(scene.motion_sweeps[0].all_clear, true);
});

test('computeMotionOffset and computePartOffset combine explode and prismatic stroke accurately', () => {
  const scene = {
    motion_joints: [{
      id: 'spindle_stroke',
      type: 'prismatic',
      parts: ['spindle'],
      axis: [0, 0, 1],
      min_val: 0,
      max_val: 12,
    }],
  };
  const body = { id: 'body', explode_vector: [0, 0, -20] };
  const spindle = { id: 'spindle', explode_vector: [0, 0, 40] };

  assert.deepEqual(viewer3d.computeMotionOffset(body, scene, 1.0), [0, 0, 0]);
  assert.deepEqual(viewer3d.computeMotionOffset(spindle, scene, 0.5), [0, 0, 6]);
  assert.deepEqual(viewer3d.computeMotionOffset(spindle, scene, 1.0), [0, 0, 12]);
  assert.deepEqual(viewer3d.computePartOffset(spindle, 0.5, scene, 0.5), [0, 0, 26]);
});
