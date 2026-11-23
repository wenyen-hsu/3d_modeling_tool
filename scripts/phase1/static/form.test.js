"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const Form = require("./form.js");

const cage = {
  vertices: [[14, 0, 0], [24, 0, 0], [24, 10, 0], [14, 10, 0], [14, 0, 10], [24, 0, 10], [24, 10, 10], [14, 10, 10]],
  faces: [[0, 3, 2, 1], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]],
  creases: [], frozen: [], finished: false,
};
const state = { active_form_id: "n2", forms: [{ id: "n2", cage }], active_body_id: "n1" };

test("optional segment diameters are bilingual, preserve uniform defaults and parse JSON", () => {
  assert.equal(Form.defaults("form_pipe").diameters, "");
  assert.equal(Form.parseField("diameters", "", ""), undefined);
  assert.deepEqual(Form.parseField("diameters", "[8,12]", ""), [8, 12]);
  assert.deepEqual(Form.parseField("diameters", "[]", ""), []);
  assert.deepEqual(Form.parseField("diameters", "[0,12]", ""), [0, 12]);
  assert.throws(() => Form.parseField("diameters", "[8,", ""), SyntaxError);
  assert.deepEqual(Form.LABELS.diameters, ["Segment diameters [mm]", "各路徑區段直徑 [mm]"]);
  for (const [command, key, raw, expected] of [["form_pipe", "thickness", "5", 5], ["crease", "weight", "-1", -1],
    ["uncrease", "weight", "2", 2], ["interpolate", "curve", "[[0,0,0],[0,0,0]]", [[0,0,0],[0,0,0]]],
    ["pull", "direction", "[0,0,0]", [0,0,0]]]) {
    assert.equal(Form.defaults(command)[key], "");
    assert.deepEqual(Form.parseField(key, raw, ""), expected);
  }
});

test("all 12 creations, 25 modifiers, conversions and finish/reopen have localized labels and defaults", () => {
  assert.equal(Form.CREATE.length, 12);
  assert.equal(Form.MODIFY.length, 25);
  assert.equal(Form.CONVERT.length, 3);
  for (const cmd of [...Form.CREATE, ...Form.MODIFY, ...Form.CONVERT, "form_finish", "form_edit"]) {
    assert.equal(Form.NAMES[cmd].length, 2);
    assert.ok(Form.NAMES[cmd].every((label) => label.length));
    for (const [key, value] of Object.entries(Form.defaults(cmd, state))) {
      if (key === "vertex_ids") continue;
      assert.ok(Form.LABELS[key]?.every((label) => label.length), `${cmd}.${key}`);
      const raw = typeof value === "object" ? JSON.stringify(value) : String(value);
      assert.doesNotThrow(() => Form.parseField(key, raw, value), `${cmd}.${key}`);
    }
  }
  for (const labels of Object.values(Form.TEXT)) assert.ok(labels.every((label) => label.length));
});

test("defaults work without a form and reject unknown commands", () => {
  assert.deepEqual(Form.defaults("form_box").divisions, [1, 1, 1]);
  assert.deepEqual(Form.defaults("form_finish"), {});
  assert.equal(Form.defaults("form_from_brep_face").body_id, "");
  assert.throws(() => Form.defaults("missing"), /Unknown form command/);
});

test("defaults follow active cage IDs, referenced bodies, sketch availability and independent copies", () => {
  assert.deepEqual(Form.defaults("edit_form", state).vertex_ids, [0]);
  assert.deepEqual(Form.defaults("insert_edge", state).edge, [0, 3]);
  assert.equal(Form.defaults("pull", state).body_id, "n1");
  assert.equal(Form.defaults("form_sketch_extrude", { ...state, sketch: { node_id: "n3" } }).profile, "");
  assert.deepEqual(Form.defaults("form_sketch_extrude", state).profile[0], [14, 0, 0]);
  const copy = Form.defaults("form_from_quad_mesh", state);
  copy.vertices[0][0] = 999;
  assert.equal(cage.vertices[0][0], 14);
  const triangular = { forms: [{ id: "n2", cage: { vertices: cage.vertices, faces: [[0, 1, 2]] } }], active_form_id: "n2" };
  const fallback = Form.defaults("form_from_quad_mesh", triangular);
  assert.equal(fallback.vertices.length, 4);
  assert.deepEqual(fallback.faces, [[0, 1, 2, 3]]);
});

test("boundary defaults use actual directed edges and another open form when available", () => {
  const plane = { vertices: cage.vertices.slice(0, 4), faces: [[0, 1, 2, 3]] };
  const open = { active_form_id: "a", forms: [{ id: "a", cage: plane }, { id: "b", cage: plane }] };
  const params = Form.defaults("bridge", open);
  assert.equal(params.form_id_b, "b");
  assert.deepEqual(params.loop_a, [0, 1]);
  assert.deepEqual(params.loop_b, [1, 0]);
  assert.equal(Form.edgesOf(cage).length, 12);
  assert.ok(Form.edgesOf(cage).every((edge) => edge.faces.length === 2));
  assert.deepEqual(Form.edgesOf({}), []);
});

test("vertex toggles preserve chain order, accept JSON, support empty selection and reject invalid input", () => {
  assert.equal(Form.toggleVertex("", 3), "3");
  assert.equal(Form.toggleVertex("3, 1", 5), "3, 1, 5");
  assert.equal(Form.toggleVertex("[3,1]", 3), "1");
  assert.equal(Form.toggleVertex("1", 1), "");
  assert.deepEqual(Form.ids(""), []);
  for (const value of ["-1", "0, 0", "1.5", "abc", "{}", '["1"]']) assert.throws(() => Form.ids(value));
  assert.throws(() => Form.toggleVertex("", -1), /Invalid cage vertex/);
});

test("parameter parser preserves editable invalid backend values and handles optional inputs", () => {
  assert.equal(Form.parseField("length", "-4", 10), -4);
  assert.equal(Form.parseField("body_id", " missing ", "n1"), "missing");
  assert.equal(Form.parseField("radius", "auto", "auto"), "auto");
  assert.equal(Form.parseField("radius", "3", "auto"), 3);
  assert.deepEqual(Form.parseField("translate", "[0,1,2]", [0, 0, 2]), [0, 1, 2]);
  for (const key of ["loop_a", "loop_b", "chain_a", "chain_b"]) {
    assert.deepEqual(Form.parseField(key, '["V558b5de1afbf436e:0","V558b5de1afbf436e:2"]', [0, 1]),
      ["V558b5de1afbf436e:0", "V558b5de1afbf436e:2"]);
    assert.deepEqual(Form.parseField(key, "v0, v2", [0, 1]), ["v0", "v2"]);
    assert.deepEqual(Form.parseField(key, "", [0, 1]), []);
    assert.throws(() => Form.parseField(key, '["Vbroken",', [0, 1]), SyntaxError);
  }
  assert.deepEqual(Form.parseField("edge", "2-4", [0, 1]), [2, 4]);
  assert.deepEqual(Form.parseField("edges", "2-4, 3-5", [[0, 1]]), [[2, 4], [3, 5]]);
  assert.deepEqual(Form.parseField("edges", "[[2,4]]", [[0, 1]]), [[2, 4]]);
  for (const key of ["profile", "second_profile", "plane", "form_id_b"]) assert.equal(Form.parseField(key, " ", ""), undefined);
  for (const value of ["", "no", "Infinity"]) assert.throws(() => Form.parseField("length", value, 10), /finite number/);
  assert.throws(() => Form.parseField("edge", "0-1, 1-2", [0, 1]), /one edge/);
  assert.throws(() => Form.parseField("edges", "oops", [[0, 1]]), /a-b/);
  assert.throws(() => Form.parseField("translate", "[", [0, 0, 0]), SyntaxError);
});

test("viewport bounds include native bodies, limit surface and outer control cage", () => {
  const form = { cage, stats: { bbox: [[15, 1, 1], [23, 9, 9]] } };
  assert.deepEqual(Form.bounds({ min: [0, 0, 0], max: [10, 10, 10] }, [form]), { min: [0, 0, 0], max: [24, 10, 10] });
  assert.deepEqual(Form.bounds(null, [form]), { min: [14, 0, 0], max: [24, 10, 10] });
  assert.equal(Form.bounds(null, []), null);
  const box = { min: [0, 0, 0], max: [1, 1, 1] };
  assert.deepEqual(Form.bounds(box), box);
});

test("form-only picks ignore nearer solids, prioritize cage vertices and return no target for solid-only hits", () => {
  const vertex = { distance: 12, index: 3 }, surface = { distance: 10 };
  assert.equal(Form.pickTarget(vertex, surface), vertex);
  assert.equal(Form.pickTarget(null, surface), surface);
  assert.equal(Form.pickTarget(vertex, surface, 5), null);
  assert.equal(Form.pickTarget(vertex, surface, 5, true), vertex);
  assert.equal(Form.pickTarget(null, surface, 5, true), surface);
  assert.equal(Form.pickTarget(null, null, 5, true), null);
  assert.equal(Form.pickTarget(undefined, undefined), null);
});
