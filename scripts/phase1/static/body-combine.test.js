"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const BodyCombine = require("./body-combine.js");

test("independent box and cylinder controls create offset bodies", () => {
  assert.deepEqual(
    BodyCombine.createBodyArgs("box", [20, 0, 3], { length: 8, width: 4, height: 2 }),
    { origin: [20, 0, 3], new_body: true, length: 8, width: 4, height: 2 },
  );
  assert.deepEqual(
    BodyCombine.createBodyArgs("cylinder", [0, 12, 0], { radius: 3, height: 9 }),
    { origin: [0, 12, 0], new_body: true, radius: 3, height: 9 },
  );
});

test("Combine control builds the explicit multi-tool contract", () => {
  assert.deepEqual(
    BodyCombine.buildCombineArgs("difference", "n1", ["n2", "n3"], false),
    {
      operation: "difference",
      target_body_id: "n1",
      tool_body_ids: ["n2", "n3"],
      keep_tools: false,
    },
  );
  assert.equal(BodyCombine.buildCombineArgs("union", "n1", ["n2"], true).keep_tools, true);
});

test("Combine controls reject empty, duplicate, self, invalid-operation, and non-boolean values", () => {
  for (const args of [
    ["union", "n1", [], false],
    ["union", "n1", ["n1"], false],
    ["union", "n1", ["n2", "n2"], false],
    ["xor", "n1", ["n2"], false],
    ["union", "n1", ["n2"], "false"],
  ]) {
    assert.throws(() => BodyCombine.buildCombineArgs(...args), TypeError);
  }
  assert.throws(() => BodyCombine.createBodyArgs("box", [0, 0, Infinity], { length: 1, width: 1, height: 1 }), TypeError);
});

test("workbench exposes real body controls instead of the sample Boolean button", () => {
  const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");
  for (const id of ["body-list", "new-body-kind", "combine-target", "combine-tools", "combine-keep-tools"]) {
    assert.match(html, new RegExp(`id="${id}"`));
  }
  assert.match(html, /\/static\/body-combine\.js/);
  assert.doesNotMatch(html, /data-op="boolean"/);
});
