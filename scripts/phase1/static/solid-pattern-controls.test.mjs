import assert from "node:assert/strict";
import test from "node:test";
import { createSolidPatternController, validateSolidPatternCommand } from "./solid-pattern-controls.js";

const rectangular = {
  count_u: 3,
  count_v: 1,
  spacing_u: -20,
  spacing_v: 12,
  dir_u: [1, 1, 0],
  dir_v: [0, 1, 0],
  result_mode: "separate",
};

test("validates arbitrary-direction rectangular commands and rejects invalid counts", () => {
  assert.equal(validateSolidPatternCommand("pattern_rect", rectangular), rectangular);
  for (const count of [true, 1.5, "3", 101]) {
    assert.throws(
      () => validateSolidPatternCommand("pattern_rect", { ...rectangular, count_u: count }),
      /solid_pattern_invalid_count/
    );
  }
  assert.throws(
    () => validateSolidPatternCommand("pattern_rect", { ...rectangular, count_u: 11, count_v: 10 }),
    /solid_pattern_invalid_count/
  );
});

test("validates signed circles, straight paths, and mirror result modes", () => {
  assert.doesNotThrow(() => validateSolidPatternCommand("pattern_circ", {
    count: 4, angle_deg: -360, axis_origin: [0, 0, 0], axis_dir: [1, 2, 3], result_mode: "separate",
  }));
  assert.throws(() => validateSolidPatternCommand("pattern_circ", {
    count: 4, angle_deg: 0, axis_origin: [0, 0, 0], axis_dir: [0, 0, 1], result_mode: "separate",
  }), /solid_pattern_invalid_angle/);
  assert.doesNotThrow(() => validateSolidPatternCommand("pattern_path", {
    count: 3, path_start: [0, 0, 0], path_end: [0, 24, 0], result_mode: "separate",
  }));
  assert.throws(() => validateSolidPatternCommand("pattern_path", {
    count: 3, path_start: [0, 0, 0], path_end: [0, 0, 0], result_mode: "separate",
  }), /solid_pattern_invalid_path/);
  assert.throws(() => validateSolidPatternCommand("pattern_path", {
    count: 3, path_start: [-1e308, 0, 0], path_end: [1e308, 0, 0], result_mode: "separate",
  }), /solid_pattern_invalid_path/);
  assert.doesNotThrow(() => validateSolidPatternCommand("mirror", {
    point: [0, 0, 0], normal: [1, 1, 0], keep_original: false, result_mode: "separate",
  }));
  assert.throws(() => validateSolidPatternCommand("mirror", {
    point: [0, 0, 0], normal: [1, 0, 0], keep_original: false, result_mode: "fused",
  }), /solid_pattern_invalid_number/);
});

test("opening and cancelling is non-mutating; only a valid apply dispatches", async () => {
  const calls = [];
  const controller = createSolidPatternController(async (op, args) => {
    calls.push({ op, args });
    return { ok: true };
  });
  controller.open("pattern_rect");
  assert.equal(controller.operation, "pattern_rect");
  controller.cancel();
  assert.equal(controller.operation, null);
  assert.deepEqual(calls, []);
  controller.open("pattern_rect");
  await assert.rejects(controller.apply({ ...rectangular, count_u: 1.2 }), /solid_pattern_invalid_count/);
  assert.deepEqual(calls, []);
  await controller.apply(rectangular);
  assert.equal(controller.operation, null);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].op, "pattern_rect");
});
