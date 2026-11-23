import assert from "node:assert/strict";
import test from "node:test";
import { capturePathEdge, constructionPatternDirection, createSolidPatternController, validateSolidPatternCommand } from "./solid-pattern-controls.js";

const rectangular = {
  count_u: 3,
  count_v: 1,
  spacing_u: -20,
  spacing_v: 12,
  dir_u: [1, 1, 0],
  dir_v: [0, 1, 0],
  result_mode: "separate",
};

test("construction circular and linked-path layouts validate independently of linear spacing", () => {
  const seed = { seed_kind: "point", seed_ref: "seed" };
  const circular = { ...seed, layout: "circular", count: 4, angle_deg: -360, axis_origin: [0, 0, 0], axis_dir: [0, 0, 1] };
  assert.equal(validateSolidPatternCommand("pattern_construction", circular), circular);
  assert.doesNotThrow(() => validateSolidPatternCommand("pattern_construction", { ...seed, layout: "circular", count: 3, angle_deg: 180, axis_ref: "world-z" }));
  const path = { ...seed, layout: "path", count: 3, path_source: "sketch", path_sketch_id: "n1", path_curve_ref: "circle", path_fraction: 0.25, reverse: true, orientation: "path_direction" };
  assert.equal(validateSolidPatternCommand("pattern_construction", path), path);
  for (const invalid of [{ axis_dir: [0, 0, 0] }, { count: 1, axis_dir: [0, 0, 0] }, { angle_deg: Infinity }, { count: 1.5 }, { layout: "rectangular" }]) {
    assert.throws(() => validateSolidPatternCommand("pattern_construction", { ...circular, ...invalid }));
  }
  assert.throws(() => validateSolidPatternCommand("pattern_construction", { ...path, path_curve_ref: "" }));
  assert.throws(() => validateSolidPatternCommand("pattern_construction", { ...seed, layout: "path", count: 3, path_start: [0, 0, 0], path_end: [0, 0, 0] }));
});

test("feature seeds use legacy or generalized IDs and validate all layouts transactionally", async () => {
  const commands = [
    { layout: "linear", count: 3, spacing: 5, direction: [1, 0, 0] },
    { ...rectangular, layout: "rectangular" },
    { layout: "circular", count: 4, angle_deg: 360, axis_origin: [20, 20, 0], axis_dir: [0, 0, 1] },
    { layout: "path", count: 3, path_source: "edge", path_body_id: "n1", path_edge_ref: "fingerprint" },
  ];
  const applied = [];
  const controller = createSolidPatternController(async (op, args) => applied.push({ op, args }));
  for (const layout of commands) {
    assert.doesNotThrow(() => validateSolidPatternCommand("pattern_feature", { ...layout, compute: "optimized", seed_feature_id: "n2" }));
    for (const compute of ["adjust", "identical"]) {
      const args = { ...layout, compute, seed_feature_id: "n2" };
      assert.equal(validateSolidPatternCommand("pattern_feature", args), args);
      controller.open("pattern_feature");
      await controller.apply(args);
      assert.deepEqual(applied.at(-1), { op: "pattern_feature", args });
      for (const invalid of [{ seed_feature_id: "" }, { compute: "unknown" }, { layout: "unknown" }]) {
        assert.throws(() => validateSolidPatternCommand("pattern_feature", { ...args, ...invalid }));
      }
    }
  }
  assert.equal(applied.length, 8);
  assert.throws(() => validateSolidPatternCommand("pattern_feature", { ...commands[0], compute: "adjust", seed_feature_id: "n1", seed_hole_id: "n2" }), /missing_seed/);
});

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

test("hole feature patterns require a seed and an explicit supported compute mode", async () => {
  const args = { seed_hole_id: "n3", count: 3, spacing: 20, direction: [1, 0, 0], compute: "adjust" };
  for (const compute of ["adjust", "identical", "optimized"]) {
    assert.doesNotThrow(() => validateSolidPatternCommand("pattern_feature", { ...args, compute }));
  }
  for (const compute of ["unknown", null]) {
    assert.throws(() => validateSolidPatternCommand("pattern_feature", { ...args, compute }), /invalid_compute/);
  }
  assert.throws(() => validateSolidPatternCommand("pattern_feature", { ...args, seed_hole_id: "" }), /missing_seed/);
  assert.throws(() => validateSolidPatternCommand("pattern_feature", { ...args, count: true }), /invalid_count/);
  assert.throws(() => validateSolidPatternCommand("pattern_feature", { ...args, direction: [0, 0, 0] }), /invalid_direction/);
  assert.throws(() => validateSolidPatternCommand("pattern_feature", { ...args, spacing: Infinity }), /invalid_spacing/);
  assert.doesNotThrow(() => validateSolidPatternCommand("pattern_feature", { ...args, count: 1, direction: [0, 0, 0] }));
  const calls = [];
  const controller = createSolidPatternController(async (op, params) => {
    calls.push({ op, params });
    return { ok: true };
  });
  controller.open("pattern_feature");
  controller.cancel();
  assert.deepEqual(calls, []);
  controller.open("pattern_feature");
  await assert.rejects(controller.apply({ ...args, compute: "unknown" }), /invalid_compute/);
  assert.deepEqual(calls, []);
  await controller.apply(args);
  assert.deepEqual(calls, [{ op: "pattern_feature", params: args }]);
});

test("construction patterns validate seeds, default directions, and geometry-free dispatch", async () => {
  assert.deepEqual(constructionPatternDirection("plane", { normal: [0, 1, 0] }), [0, 1, 0]);
  assert.deepEqual(constructionPatternDirection("axis", { direction: [1, 0, 0] }), [1, 0, 0]);
  assert.deepEqual(constructionPatternDirection("point", { origin: [1, 2, 3] }), [1, 0, 0]);
  const args = { seed_kind: "plane", seed_ref: "world-xy", count: 3, spacing: 5, direction: null };
  assert.equal(validateSolidPatternCommand("pattern_construction", args), args);
  assert.doesNotThrow(() => validateSolidPatternCommand("pattern_construction", { ...args, count: 1 }));
  for (const seed_kind of ["plane", "axis", "point"]) {
    assert.doesNotThrow(() => validateSolidPatternCommand("pattern_construction", { ...args, seed_kind, direction: [1, 2, 3] }));
  }
  for (const spacing of [Infinity, NaN, true, "5"]) {
    assert.throws(() => validateSolidPatternCommand("pattern_construction", { ...args, spacing }), /invalid_spacing/);
  }
  for (const count of [0, -1, 1.5, true, "3", 101]) {
    assert.throws(() => validateSolidPatternCommand("pattern_construction", { ...args, count }), /invalid_count/);
  }
  assert.throws(() => validateSolidPatternCommand("pattern_construction", { ...args, count: 1, direction: [0, 0, 0] }), /invalid_direction/);
  assert.throws(() => validateSolidPatternCommand("pattern_construction", { ...args, seed_ref: "" }), /missing_seed/);
  assert.throws(() => validateSolidPatternCommand("pattern_construction", { ...args, seed_kind: "sketch" }), /missing_seed/);
  const calls = [];
  const controller = createSolidPatternController(async (op, params) => {
    calls.push({ op, params });
    return { ok: true };
  });
  controller.open("pattern_construction");
  controller.cancel();
  assert.deepEqual(calls, []);
  controller.open("pattern_construction");
  await assert.rejects(controller.apply({ ...args, spacing: Infinity }), /invalid_spacing/);
  assert.deepEqual(calls, []);
  await controller.apply(args);
  assert.deepEqual(calls, [{ op: "pattern_construction", params: args }]);
});

test("linked paths require stable references and validate orientation and partial distance", () => {
  const args = { count: 3, path_source: "edge", path_body_id: "n1", path_edge_ref: "fingerprint",
    orientation: "path_direction", reverse: true, path_fraction: 0.25, result_mode: "separate" };
  assert.doesNotThrow(() => validateSolidPatternCommand("pattern_path", args));
  assert.doesNotThrow(() => validateSolidPatternCommand("pattern_path", { ...args, path_source: "sketch", path_sketch_id: "n2", path_curve_ref: "l1,l2" }));
  for (const invalid of [{ path_edge_ref: "" }, { path_body_id: "" }, { orientation: "roll" },
    { path_fraction: 0 }, { path_fraction: Infinity }, { path_fraction: 2 }, { reverse: 1 }, { count: 1.5 },
    { path_fraction: null }, { orientation: null }, { path_source: null }]) {
    assert.throws(() => validateSolidPatternCommand("pattern_path", { ...args, ...invalid }));
  }
});

test("capturing another body's edge preserves the seed and selection", () => {
  const mesh = { active_body_id: "seed", selection: { kind: "face", id: 2 },
    bodies: [{ id: "path", mesh: { edge_frames: [{ path_ref: "stable" }] } }] };
  const before = structuredClone(mesh);
  assert.deepEqual(capturePathEdge(mesh, "path", 0), { path_source: "edge", path_body_id: "path", path_edge_ref: "stable" });
  assert.deepEqual(mesh, before);
  assert.throws(() => capturePathEdge(mesh, "missing", 0));
  assert.deepEqual(mesh, before);
});
