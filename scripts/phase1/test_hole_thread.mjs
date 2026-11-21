import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

const window = {};
runInNewContext(readFileSync(new URL("./static/hole-thread.js", import.meta.url), "utf8"), { window });
const tools = window.HoleThread;

const holeFields = {
  diameter: { type: "number" },
  depth: { type: "number" },
  placement_offset: { type: "vector2" },
  style: { type: "select", options: ["simple", "counterbore", "countersink", "tapped"] },
  depth_mode: { type: "select", options: ["blind", "through_all"] },
  thread_standard: { type: "select", options: ["ISO metric coarse v1"] },
  thread_designation: { type: "select", options: ["M6x1"] },
  thread_pitch: { type: "number" },
  thread_fit_class: { type: "select", options: ["6H", "6g"] },
  thread_mode: { type: "select", options: ["cosmetic", "modeled"] },
  thread_hand: { type: "select", options: ["right", "left"] },
  thread_length: { type: "number" },
};
const holeValues = {
  diameter: "6", depth: "12", placement_offset: ["2.5", "-1.25"], style: "simple",
  depth_mode: "blind", thread_standard: "ISO metric coarse v1", thread_designation: "M6x1",
  thread_pitch: "1", thread_fit_class: "6H", thread_mode: "cosmetic", thread_hand: "right", thread_length: "12",
};
const planar = { id: 2, kind: "plane" };
const cylinder = { id: 4, kind: "cylinder" };
const planarSelection = { kind: "face", id: 2, body_id: "body-a", point: [4, 5, 6], surface: planar };

const hole = tools.buildHoleCommand({
  selection: planarSelection,
  activeBodyId: "body-a",
  faceSurfaces: [null, null, planar],
  fields: holeFields,
  values: holeValues,
});
assert.equal(hole.op, "hole");
assert.equal(hole.args.diameter, 6);
assert.equal(hole.args.style, "simple");
assert.deepEqual(JSON.parse(JSON.stringify(hole.args.placement_offset)), [2.5, -1.25]);
assert.equal(tools.buildHoleCommand({ selection: null, activeBodyId: "body-a", fields: holeFields, values: holeValues }), null);
assert.equal(tools.buildHoleCommand({ selection: { ...planarSelection, body_id: "body-b" }, activeBodyId: "body-a", fields: holeFields, values: holeValues }), null);
assert.equal(tools.buildHoleCommand({ selection: { ...planarSelection, point: [NaN, 0, 0] }, activeBodyId: "body-a", fields: holeFields, values: holeValues }), null);
assert.equal(tools.buildHoleCommand({ selection: planarSelection, activeBodyId: "body-a", assembly: true, fields: holeFields, values: holeValues }), null);
assert.equal(tools.buildHoleCommand({ selection: { ...planarSelection, surface: cylinder }, activeBodyId: "body-a", fields: holeFields, values: holeValues }), null);

const threadFields = {
  standard: { type: "select", options: ["ISO metric coarse v1"] },
  designation: { type: "select", options: ["M6x1"] },
  pitch: { type: "number" },
  fit_class: { type: "select", options: ["6H", "6g"] },
  mode: { type: "select", options: ["cosmetic", "modeled"] },
  hand: { type: "select", options: ["right", "left"] },
  full_length: { type: "boolean" },
  length: { type: "number" },
  offset: { type: "number" },
};
const threadValues = {
  standard: "ISO metric coarse v1", designation: "M6x1", pitch: "1", fit_class: "6H",
  mode: "modeled", hand: "left", full_length: false, length: "12", offset: "1.5",
};
const threadSelection = {
  kind: "face", id: 4, body_id: "body-a", point: [1, 2, 3], surface: cylinder, internal: true,
};
const thread = tools.buildThreadCommand({
  selection: threadSelection,
  activeBodyId: "body-a",
  faceSurfaces: [null, null, null, null, cylinder],
  fields: threadFields,
  values: threadValues,
});
assert.equal(thread.op, "thread");
assert.equal(thread.args.full_length, false);
assert.equal(thread.args.mode, "modeled");
assert.equal(thread.args.hand, "left");
assert.equal(typeof thread.args.designation, "string");
assert.equal(tools.buildThreadCommand({ selection: { ...threadSelection, surface: planar }, activeBodyId: "body-a", fields: threadFields, values: threadValues }), null);
assert.equal(tools.buildThreadCommand({ selection: { ...threadSelection, internal: false }, activeBodyId: "body-a", fields: threadFields, values: threadValues }), null);

const typed = tools.readTypedFields(threadFields, { ...threadValues, full_length: "false" });
assert.equal(typed, null);
assert.equal(tools.readTypedFields(threadFields, { ...threadValues, mode: "3" }), null);
assert.equal(tools.facePickFromHit({ faceIndex: 0, point: { toArray: () => [7, 8, 9] } }, {
  tri_face_ids: [2], indices: [0, 1, 2], face_surfaces: [null, null, planar],
}, "body-a").id, 2);
assert.equal(tools.facePickFromHit({ faceIndex: 0, point: [Infinity, 0, 0] }, {
  tri_face_ids: [2], indices: [0, 1, 2], face_surfaces: [null, null, planar],
}, "body-a"), null);

const repeated = tools.repeatThreadSettings([{ op: "thread", params: thread.args }]);
assert.equal(repeated.repeat, true);
assert.equal(repeated.hand, "left");
assert.equal(tools.repeatThreadSettings([]), null);
assert.equal(tools.readTypedFields({ placement_offset: { type: "vector2" } }, { placement_offset: [null, true] }), null);
assert.equal(tools.validFaceSelection(threadSelection, "body-a", [], "cylinder", false), null);
const indexSource = readFileSync(new URL("./static/index.html", import.meta.url), "utf8");
const i18nWindow = {};
runInNewContext(readFileSync(new URL("./static/ui-i18n.js", import.meta.url), "utf8"), { window: i18nWindow });
const panelFunction = indexSource.match(/    function renderThreadPanel\(\) \{[\s\S]*?\n    \}/)[0];
for (const [locale, message] of [["en", "Thread requires a cylindrical face."], ["zh-TW", "螺紋需要圓柱面。"]]) {
  i18nWindow.WorkbenchUI.setLocale(locale);
  const readout = {};
  const apply = {};
  const context = {
    threadPanel: {}, threadFaceReadout: readout, threadApplyButton: apply,
    current: { selection: planarSelection, active_body_id: "body-a", face_surfaces: [null, null, planar] },
    assemblyDisplayed: false, featureSelectionInFlight: false, featureOperationInFlight: false,
    workbenchBusy: false, threadPending: true, threadRepeatAvailable: true,
    holeThreadTools: tools, threadFormValues: () => threadValues,
    threadRepeatButton: {}, threadError: null, threadErrorReadout: {},
    document: { getElementById: () => ({ checked: false }) },
    setText: (element, key, params) => { element.textContent = i18nWindow.WorkbenchUI.t(key, params); },
    renderThreadCallout: () => {},
  };
  runInNewContext(`${panelFunction}\nrenderThreadPanel();`, context);
  assert.equal(readout.textContent, message);
  assert.equal(apply.disabled, true);
}
console.log("PASS hole/thread payloads, typed edits, pick guards, and repeat prefill");
console.log("PASS planar Thread pick requires cylindrical face in EN/zh-TW and disables Apply");
