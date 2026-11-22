import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("./static/index.html", import.meta.url), "utf8");
const start = source.indexOf("function updateModelingModeControls() {");
const end = source.indexOf("async function apply(op, args)", start);

function harness() {
  const buttons = [{disabled:false}, {disabled:false}, {disabled:false}];
  const parametric = [{hidden:false}], direct = [{hidden:true}];
  const calls = [];
  const context = {
    current:{modeling_mode:"direct", active_body_id:"n1"}, workbenchBusy:false,
    geometryVerificationPending:false,
    document:{getElementById() {return {};}, querySelectorAll(selector) {
      return selector === "[data-modeling-mode]" ? buttons : selector === "[data-parametric-only]" ? parametric : direct;
    }},
    setText() {}, window:{confirm() {return true;}}, workbenchUI:{t(key) {return key;}},
    cancelPressPull() {}, setWorkbenchBusy(busy) {context.workbenchBusy = busy;},
    async post(path,data) {calls.push({path,data});return {};}, show() {}, surfaceFailure() {},
  };
  vm.createContext(context);
  vm.runInContext(source.slice(start,end), context);
  return {context,buttons,parametric,direct,calls};
}

test("mode controls are disabled and cannot post while geometry verification is pending", async () => {
  const {context,buttons,calls} = harness();
  context.geometryVerificationPending = true;
  context.updateModelingModeControls();
  assert(buttons.every(button => button.disabled));
  await context.changeModelingMode("parametric");
  assert.equal(calls.length,0);
  context.geometryVerificationPending = false;
  context.updateModelingModeControls();
  assert(buttons.every(button => !button.disabled));
  await context.changeModelingMode("parametric");
  assert.equal(calls[0].path,"/api/session/modeling-mode");
  assert.equal(calls[0].data.action,"parametric");
});

test("mode controls preserve direct/parametric visibility and disable empty/assembly models", () => {
  const {context,buttons,parametric,direct} = harness();
  context.updateModelingModeControls();
  assert.equal(parametric[0].hidden,true);
  assert.equal(direct[0].hidden,false);
  context.current.modeling_mode="parametric";
  context.updateModelingModeControls();
  assert.equal(parametric[0].hidden,false);
  assert.equal(direct[0].hidden,true);
  for (const current of [null,{}, {active_body_id:"n1",assembly:{}}]) {
    context.current=current;
    context.updateModelingModeControls();
    assert(buttons.every(button => button.disabled));
  }
});

test("failed mode requests release busy state and surface the original failure", async () => {
  const {context} = harness();
  const failure = {code:"geometry_verifying"};
  let surfaced;
  context.post=async () => {throw Object.assign(new Error("blocked"),{payload:failure});};
  context.surfaceFailure=data => {surfaced=data;};
  await context.changeModelingMode("parametric");
  assert.equal(surfaced,failure);
  assert.equal(context.workbenchBusy,false);
});
