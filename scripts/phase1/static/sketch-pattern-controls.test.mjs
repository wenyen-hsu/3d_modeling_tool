import test from "node:test";
import assert from "node:assert/strict";
import { validateSketchPattern } from "./sketch-pattern-controls.js";

test("sketch mirror validates axis and keeps caller parameters intact", () => {
  const params = { entities: ["line"], axis_start: [0, 0], axis_end: [0, 1] };
  assert.deepEqual(validateSketchPattern("mirror", params), params);
  assert.throws(() => validateSketchPattern("mirror", { ...params, axis_end: [0, 0] }));
  assert.deepEqual(params.axis_end, [0, 1]);
  assert.throws(() => validateSketchPattern("mirror", { ...params, entities: [] }));
});

test("rectangular sketch patterns validate two directions and suppression indices", () => {
  const params = { entities: ["circle"], count_u: 3, count_v: 2, spacing_u: 5, spacing_v: -5, dir_u: [1, 0], dir_v: [0, 1], suppressed: [1, 4] };
  assert.deepEqual(validateSketchPattern("rect", params), params);
  for (const patch of [{ count_u: 0 }, { count_u: 1.5 }, { dir_v: [0, 0] }, { spacing_u: Infinity }, { suppressed: [0] }, { suppressed: [6] }, { entities: [] }]) {
    assert.throws(() => validateSketchPattern("rect", { ...params, ...patch }));
  }
});

test("circular sketch patterns validate counts and signed full or partial spans", () => {
  const params = { entities: ["circle"], count: 4, center: [0, 0], angle_deg: -360, suppressed: [] };
  assert.deepEqual(validateSketchPattern("circ", params), params);
  assert.equal(validateSketchPattern("circ", { ...params, angle_deg: 90 }).angle_deg, 90);
  for (const patch of [{ count: 0 }, { count: "4" }, { angle_deg: 0 }, { angle_deg: 361 }, { center: [NaN, 0] }]) {
    assert.throws(() => validateSketchPattern("circ", { ...params, ...patch }));
  }
});
