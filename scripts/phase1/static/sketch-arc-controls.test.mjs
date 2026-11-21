import assert from 'node:assert/strict';
import test from 'node:test';
import { arcDefinition, arcPreviewPoints, snapSketchPoint } from './sketch-arc-controls.js';
import { validateSolidPatternCommand as validateSolidPattern } from './solid-pattern-controls.js';

test('three-point and center-start-end arc definitions and rubber-band previews', () => {
  const definition = arcDefinition('three_point', [[10, 0], [Math.sqrt(50), Math.sqrt(50)], [0, 10]]);
  assert.ok(Math.hypot(...definition.center) < 1e-10);
  assert.ok(Math.abs(definition.radius-10) < 1e-10);
  const center = arcDefinition('center_start_end', [[0, 0], [5, 0], [0, 9]]);
  assert.equal(center.radius, 5);
  assert.ok(Math.abs(center.samples.at(-1)[1]-5) < 1e-10);
  assert.equal(arcPreviewPoints('center_start_end', [[0, 0]], [5, 0]).length, 2);
  assert.equal(arcPreviewPoints('center_start_end', [[0, 0], [5, 0]], [0, 5]).length, 49);
  assert.deepEqual(arcPreviewPoints('three_point', [[0, 0], [1, 1]], [2, 2]), [[0, 0], [1, 1], [2, 2]]);
});

test('arc invalid and empty definitions reject without mutating control points', () => {
  for (const [mode, points] of [['three_point', []], ['three_point', [[0, 0], [1, 1], [2, 2]]],
    ['center_start_end', [[0, 0], [0, 0], [1, 0]]], ['center_start_end', [[0, 0], [5, 0], [5, 0]]],
    ['three_point', [[0, 0], [NaN, 0], [2, 2]]]]) {
    const before = structuredClone(points);
    assert.throws(() => arcDefinition(mode, points), /modeling_reason_invalid_arc/);
    assert.deepEqual(points, before);
  }
  assert.deepEqual(snapSketchPoint([1.01, .01], { p1: [1, 0], p2: [2, 0] }, .1), [1, 0]);
  assert.deepEqual(snapSketchPoint([1.01, .01], {}, .1), [1.01, .01]);
});

test('path banking validation covers defaults, follow modes, finite twist and up vectors', () => {
  const base = { count: 3, path_start: [0, 0, 0], path_end: [24, 0, 0], result_mode: 'separate', orientation: 'path_direction' };
  for (const banking of ['minimal', 'frenet', 'fixed_up']) {
    assert.doesNotThrow(() => validateSolidPattern('pattern_path', { ...base, banking, up_vector: [0, 0, 1], bank_deg: 90 }));
  }
  for (const args of [{ bank_deg: Infinity }, { banking: 'unknown' }, { banking: 'fixed_up', up_vector: [0, 0, 0] }, { banking: 'frenet', orientation: 'identical' }]) {
    assert.throws(() => validateSolidPattern('pattern_path', { ...base, ...args }), /invalid_banking/);
  }
});
