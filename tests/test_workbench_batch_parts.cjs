const test = require('node:test');
const assert = require('node:assert/strict');
const batch = require('../web/workbench/batch-parts.js');

test('normalizeBox clamps boundaries and rejects degenerate boxes', () => {
  assert.deepEqual(batch.normalizeBox({x: -0.1, y: 0.2, w: 0.5, h: 0.9}), {x: 0, y: 0.2, w: 0.5, h: 0.8});
  assert.equal(batch.normalizeBox({x: 0.1, y: 0.1, w: 0.01, h: 0.5}), null);
  assert.equal(batch.normalizeBox({x: NaN, y: 0, w: 0.4, h: 0.4}), null);
  assert.equal(batch.clampQuantity(0), 1);
  assert.equal(batch.clampQuantity(3.6), 4);
  assert.equal(batch.clampQuantity(999), 1);
});

test('mergeDetectedRegions deduplicates high-IoU overlaps and caps at MAX_BATCH_ITEMS', () => {
  const manual = [
    {part_number: '4', name: 'Valve Seat', quantity: 1, box: {x: 0.1, y: 0.1, w: 0.3, h: 0.3}},
  ];
  const detected = [
    // Near duplicate of manual box -> must be deduplicated
    {part_number: '4-dup', name: 'Seat Dup', quantity: 1, box: {x: 0.105, y: 0.105, w: 0.295, h: 0.295}},
    // Distinct part
    {part_number: '6', name: 'Gland', quantity: 2, box: {x: 0.5, y: 0.1, w: 0.3, h: 0.3}},
    // Tiny invalid box -> dropped
    {part_number: 'tiny', name: 'Noise', quantity: 1, box: {x: 0.9, y: 0.9, w: 0.01, h: 0.01}},
  ];
  const merged = batch.mergeDetectedRegions(manual, detected);
  assert.equal(merged.length, 2);
  assert.equal(merged[0].part_number, '4');
  assert.equal(merged[1].part_number, '6');
  assert.equal(merged[1].quantity, 2);
});

test('buildCropBatchPayload filters selected items and validates limits', () => {
  const regions = [
    {selected: true, part_number: '4', name: 'Valve Seat', quantity: 1, box: {x: 0.1, y: 0.1, w: 0.3, h: 0.3}},
    {selected: false, part_number: '5', name: 'Skip Me', quantity: 1, box: {x: 0.5, y: 0.1, w: 0.2, h: 0.2}},
    {selected: true, part_number: '7', name: 'Spindle', quantity: 3, box: {x: 0.1, y: 0.5, w: 0.4, h: 0.3}},
  ];
  const payload = batch.buildCropBatchPayload(regions, 2);
  assert.equal(payload.page, 2);
  assert.equal(payload.items.length, 2);
  assert.equal(payload.items[0].part_number, '4');
  assert.equal(payload.items[1].quantity, 3);

  assert.throws(() => batch.buildCropBatchPayload([{selected: false, box: {x: 0, y: 0, w: 0.3, h: 0.3}}]), /至少勾选/);
  const tooMany = Array.from({length: 17}, (_, i) => ({
    selected: true, part_number: `P${i + 1}`, box: {x: 0.05, y: 0.05, w: 0.2, h: 0.2},
  }));
  assert.throws(() => batch.buildCropBatchPayload(tooMany), /最多支持 16/);
});

test('createQueueItems, buildPartPrompt, queueSummary, and toStagedAssemblyItems carry part numbers and quantities', () => {
  const queue = batch.createQueueItems({
    items: [
      {part_number: '4', name: 'Valve Seat', quantity: 1, read_id: 'aaaa1111bbbb2222cccc3333dddd4444', box: {x: 0.1, y: 0.1, w: 0.2, h: 0.2}},
      {part_number: '6', name: 'Gland', quantity: 2, read_id: 'bbbb2222cccc3333dddd4444eeee5555', box: {x: 0.4, y: 0.1, w: 0.2, h: 0.2}},
      {part_number: '7', name: 'Spindle', quantity: 1, read_id: 'cccc3333dddd4444eeee5555ffff6666', box: {x: 0.7, y: 0.1, w: 0.2, h: 0.2}},
    ],
  });
  assert.equal(queue.length, 3);
  assert.match(batch.buildPartPrompt(queue[0]), /件号 4 · Valve Seat/);
  assert.deepEqual(batch.queueSummary(queue), {total: 3, pending: 3, running: 0, done: 0, failed: 0, readyForAssembly: 0});

  queue[0].status = 'done';
  queue[0].dims_mm = [102, 46, 102];
  queue[0].binding = {path: 'output/runs/r1/seat.sldprt', sha256: 'a'.repeat(64), file: 'seat.sldprt'};
  queue[1].status = 'done';
  queue[1].dims_mm = [102, 57, 50];
  queue[1].binding = {path: 'output/runs/r2/gland.sldprt', sha256: 'b'.repeat(64), file: 'gland.sldprt'};
  queue[2].status = 'failed';

  assert.deepEqual(batch.queueSummary(queue), {total: 3, pending: 0, running: 0, done: 2, failed: 1, readyForAssembly: 2});
  const staged = batch.toStagedAssemblyItems(queue);
  assert.equal(staged.length, 2);
  assert.equal(staged[0].number, '4');
  assert.equal(staged[0].quantity, 1);
  assert.equal(staged[1].number, '6');
  assert.equal(staged[1].quantity, 2);
  assert.deepEqual(staged[1].dims_mm, [102, 57, 50]);

  // Clean single-body solid with needs_review note is accepted for visual audit & staging; multi-body/warned is rejected
  assert.equal(batch.isBuiltSolidReady({ok: true}), true);
  assert.equal(batch.isBuiltSolidReady({
    ok: false,
    report: {save_ok: true, bodies: 1, dims_ok: true, warnings: [], delivery_status: 'needs_review'},
    native_binding: {path: 'output/_diagnostics/x/part.sldprt', sha256: 'a'.repeat(64)},
  }), true);
  assert.equal(batch.isBuiltSolidReady({
    ok: false,
    report: {save_ok: true, bodies: 2, dims_ok: true, warnings: ['2 bodies']},
    native_binding: {path: 'output/_diagnostics/x/part.sldprt', sha256: 'a'.repeat(64)},
  }), false);
});
