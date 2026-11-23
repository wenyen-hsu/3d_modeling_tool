import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

const window = {};
runInNewContext(readFileSync(new URL("./static/hole-thread.js", import.meta.url), "utf8"), { window });
const tools = window.HoleThread;
const catalog = JSON.parse(readFileSync(new URL("../phase0/thread-standards.json", import.meta.url), "utf8"));
tools.configureCatalog(catalog);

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
function selectElement(value) {
  return {
    value, options: [], events: {},
    set innerHTML(_value) { this.options = []; this.value = ""; },
    appendChild(option) { this.options.push(option); if (this.options.length === 1) this.value = option.value; },
    addEventListener(event, callback) { this.events[event] = callback; },
  };
}
const selectorFunctions = ["localized", "setText", "setOptionText", "setThreadOptions", "refreshThreadSelectors", "updateThreadSpecification", "bindThreadEditor", "appendFeatureEditorField", "renderThreadCallout"]
  .map((name) => indexSource.match(new RegExp(`    function ${name}\\([^]*?\\n    \\}`))[0]).join("\n");
const editorMessages = ["featureFieldMessages", "featureOptionMessages"]
  .map((name) => indexSource.match(new RegExp(`    const ${name} = \\{[^]*?\\n    \\};`))[0]).join("\n");
function editorElement() {
  return {
    children: [], dataset: {}, attributes: {},
    appendChild(child) { this.children.push(child); },
    setAttribute(key, value) { this.attributes[key] = value; },
  };
}
for (const [locale, labels] of [
  ["en", ["Metric coarse", "Metric fine", "UNC", "UNF"]],
  ["zh-TW", ["公制粗牙", "公制細牙", "統一粗牙 UNC", "統一細牙 UNF"]],
]) {
  i18nWindow.WorkbenchUI.setLocale(locale);
  const series = tools.seriesOptions(i18nWindow.WorkbenchUI.t);
  assert.deepEqual(Array.from(series, (option) => option.label), labels);
  const elements = {};
  for (const prefix of ["thread", "hole-thread"]) {
    elements[`${prefix}-standard`] = selectElement("ISO metric coarse v1");
    elements[`${prefix}-designation`] = selectElement("M6x1");
    elements[`${prefix}-pitch`] = {};
    elements[`${prefix}-fit`] = {};
  }
  elements["hole-diameter"] = {};
  const selectorContext = { holeThreadTools: tools, workbenchUI: i18nWindow.WorkbenchUI,
    current: { selection: { internal: false } },
    document: { createElement: editorElement, getElementById: (id) => elements[id] } };
  runInNewContext(`${editorMessages}\n${selectorFunctions}`, selectorContext);
  assert.equal(typeof selectorContext.localized("workbench.thread_series_metric_coarse"), "object");
  for (const prefix of ["thread", "hole-thread"]) {
    selectorContext.refreshThreadSelectors(prefix);
    assert.deepEqual(elements[`${prefix}-standard`].options.map((option) => option.textContent), labels);
    assert.ok(elements[`${prefix}-standard`].options.every((option) => typeof option.textContent === "string"));
  }
  for (const op of ["thread", "hole"]) {
    const fields = editorElement();
    const key = op === "hole" ? "thread_standard" : "standard";
    selectorContext.appendFeatureEditorField(fields, { op, params: { [key]: "ISO metric coarse v1" } }, key, tools.fieldSchemas[op][key]);
    const options = fields.children[0].children[1].children;
    assert.deepEqual(options.map((option) => option.textContent), labels);
    assert.ok(options.every((option) => typeof option.textContent === "string"));
  }
  elements["thread-annotation"] = editorElement();
  selectorContext.threadCalloutReadout = editorElement();
  selectorContext.renderThreadCallout({ thread_callouts: [{ standard: "Unified UNC v1", designation: "1/4-20 UNC", pitch: 1.27,
    surface_diameter: 6.35, major_diameter: 6.35, fit_class: "2A", hand: "right", mode: "cosmetic" }] });
  assert.ok(selectorContext.threadCalloutReadout.textContent.startsWith(`${labels[2]} · 1/4-20 UNC`));
  assert.ok(!selectorContext.threadCalloutReadout.textContent.includes("[object Object]"));
  elements["thread-standard"].value = "Unified UNC v1";
  selectorContext.refreshThreadSelectors("thread");
  elements["thread-designation"].value = "1/4-20 UNC";
  selectorContext.updateThreadSpecification("thread");
  assert.equal(elements["thread-pitch"].value, 1.27);
  assert.equal(elements["thread-fit"].value, "2A");
  elements["hole-thread-standard"].value = "Unified UNF v1";
  selectorContext.refreshThreadSelectors("hole-thread");
  elements["hole-thread-designation"].value = "1/4-28 UNF";
  selectorContext.updateThreadSpecification("hole-thread");
  assert.equal(elements["hole-diameter"].value, 5.4102);
  assert.equal(elements["hole-thread-fit"].value, "2B");
  const editor = { standard: selectElement("ISO metric coarse v1"), designation: selectElement("M6x1"), pitch: {}, fit_class: {} };
  selectorContext.bindThreadEditor({ querySelector: (selector) => editor[selector.match(/data-field="([^"]+)"/)[1]] }, { op: "thread", query: { internal: false } });
  editor.standard.value = "ISO metric fine v1";
  editor.standard.events.change();
  assert.ok(editor.designation.options.some((option) => option.value === "M8x1"));
  assert.ok(!editor.designation.options.some((option) => option.value === "M6x1"));
  editor.designation.value = "M8x1";
  editor.designation.events.change();
  assert.equal(editor.pitch.value, 1);
  assert.equal(editor.fit_class.value, "6g");
  for (const [index, designation] of [[0, "M20x2.5"], [1, "M8x1"], [2, "1/4-20 UNC"], [3, "1/4-28 UNF"]]) {
    const standard = series[index].value;
    assert.ok(tools.sizeOptions(standard).includes(designation));
    const settings = tools.threadSettings(standard, designation, false);
    const values = { ...threadValues, ...settings };
    const payload = tools.buildThreadCommand({ selection: { ...threadSelection, internal: false }, activeBodyId: "body-a",
      faceSurfaces: [null, null, null, null, cylinder], fields: tools.fieldSchemas.thread, values });
    assert.equal(payload.args.standard, standard);
    assert.equal(payload.args.designation, designation);
    assert.equal(payload.args.fit_class, index < 2 ? "6g" : "2A");
    const repeatedSettings = tools.repeatThreadSettings([{ op: "thread", params: payload.args }]);
    assert.equal(repeatedSettings.standard, standard);
    assert.equal(repeatedSettings.designation, designation);
    assert.equal(repeatedSettings.pitch, settings.pitch);
    const holeDefaults = Object.fromEntries(Object.entries(tools.fieldSchemas.hole).map(([key, field]) => [key, field.default]));
    const internal = tools.threadSettings(standard, designation, true);
    const holePayload = tools.buildHoleCommand({ selection: planarSelection, activeBodyId: "body-a", faceSurfaces: [null, null, planar],
      fields: tools.fieldSchemas.hole, values: { ...holeDefaults, style: "tapped", diameter: internal.tap_drill,
        thread_standard: standard, thread_designation: designation, thread_pitch: internal.pitch, thread_fit_class: internal.fit_class } });
    assert.equal(holePayload.args.thread_fit_class, index < 2 ? "6H" : "2B");
  }
}
assert.equal(tools.threadSpecification("ISO metric coarse v1", "M8x1"), null);
assert.equal(tools.threadSettings("unknown", "missing", true), null);
assert.equal(tools.sizeOptions("unknown").length, 0);
assert.throws(() => tools.configureCatalog({ version: 2, series: [] }));
const mismatchedSeries = tools.buildThreadCommand({ selection: threadSelection, activeBodyId: "body-a",
  faceSurfaces: [null, null, null, null, cylinder], fields: tools.fieldSchemas.thread,
  values: { ...threadValues, standard: "Unified UNC v1" } });
assert.equal(mismatchedSeries, null);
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
const holePanelFunction = indexSource.match(/    function renderHolePanel\(\) \{[\s\S]*?\n    \}/)[0];
for (const [locale, message] of [["en", "Hole requires a planar face."], ["zh-TW", "孔洞需要平面。"]]) {
  i18nWindow.WorkbenchUI.setLocale(locale);
  const readout = {};
  const apply = {};
  const context = {
    holePanel: {}, holeFaceReadout: readout, holeApplyButton: apply,
    current: { selection: threadSelection, active_body_id: "body-a", face_surfaces: [null, null, null, null, cylinder] },
    assemblyDisplayed: false, featureSelectionInFlight: false, featureOperationInFlight: false,
    workbenchBusy: false, holePending: true, holeThreadTools: tools, holeFormValues: () => holeValues,
    holeError: null, holeErrorReadout: {}, holeTarget: null, holeTargetPicking: false, document: { getElementById: () => ({ value: "tapped" }) },
    setText: (element, key, params) => { element.textContent = i18nWindow.WorkbenchUI.t(key, params); },
  };
  runInNewContext(`${holePanelFunction}\nrenderHolePanel();`, context);
  assert.equal(readout.textContent, message);
  assert.equal(apply.disabled, true);
}
console.log("PASS hole/thread payloads, typed edits, pick guards, and repeat prefill");
console.log("PASS planar Thread pick requires cylindrical face in EN/zh-TW and disables Apply");
console.log("PASS metric coarse/fine and UNC/UNF series, sizes, tapped payloads and repeat in EN/zh-TW");
console.log("PASS Hole/Thread panel and timeline series labels are strings with the real localized() helper in EN/zh-TW");
console.log("PASS cylindrical Hole pick requires planar face in EN/zh-TW and disables Apply");

const setTextFunction = indexSource.match(/    function setText\(element, key, params = \{\}\) \{[\s\S]*?\n    \}/)[0];
const translationSource = readFileSync(new URL("./static/ui-i18n.js", import.meta.url), "utf8");
for (const feature of ["hole", "thread"]) {
  const validSelection = feature === "hole" ? planarSelection : threadSelection;
  const wrongSelection = feature === "hole" ? threadSelection : planarSelection;
  const scenarios = [
    { selection: null, key: feature === "hole" ? "workbench.feature_pick_planar" : "workbench.feature_pick_cylinder" },
    { selection: wrongSelection, key: feature === "hole" ? "workbench.hole_requires_planar_face" : "workbench.thread_requires_cylindrical_face" },
    { selection: validSelection, key: "workbench.feature_selected_face", params: { id: validSelection.id } },
    { selection: { ...validSelection, point: null }, key: "workbench.feature_no_face_hit" },
    { selection: validSelection, assembly: true, key: "workbench.feature_assembly_unsupported" },
    { selection: validSelection, selecting: true, key: "workbench.press_pull_selecting_face" },
  ];
  for (const scenario of scenarios) {
    for (const start of ["en", "zh-TW"]) {
      const tag = indexSource.match(new RegExp(`<([a-z]+)\\b[^>]*\\bid="${feature}-face-readout"[^>]*>`, "i"))[1];
      const attributes = new Map();
      const readout = { tagName: tag.toUpperCase(), textContent: "",
        setAttribute: (key, value) => attributes.set(key, String(value)),
        getAttribute: (key) => attributes.get(key) || null };
      const elements = {};
      const document = {
        querySelectorAll: (selector) => attributes.has(selector.slice(1, -1)) ? [readout] : [],
        getElementById: (id) => id === "workbench-locale" ? null : (elements[id] ||= { value: "tapped", checked: false, setAttribute() {} }),
      };
      const window = { document };
      runInNewContext(translationSource, { window });
      const ui = window.WorkbenchUI;
      ui.setLocale(start);
      const apply = {};
      const context = {
        document, workbenchUI: ui, current: { selection: scenario.selection, active_body_id: "body-a",
          face_surfaces: [null, null, planar, null, cylinder] },
        assemblyDisplayed: !!scenario.assembly, featureSelectionInFlight: !!scenario.selecting,
        featureOperationInFlight: false, workbenchBusy: false, holeThreadTools: tools,
        holePanel: {}, threadPanel: {}, holeFaceReadout: readout, threadFaceReadout: readout,
        holeApplyButton: apply, threadApplyButton: apply, threadRepeatButton: {},
        holePending: true, threadPending: true, threadRepeatAvailable: true, holeTarget: null, holeTargetPicking: false,
        holeFormValues: () => holeValues, threadFormValues: () => threadValues,
        holeError: null, threadError: null, holeErrorReadout: {}, threadErrorReadout: {},
        renderThreadCallout: () => {},
      };
      const panel = feature === "hole" ? holePanelFunction : panelFunction;
      runInNewContext(`${setTextFunction}\n${panel}\nrender${feature === "hole" ? "Hole" : "Thread"}Panel();`, context);
      assert.equal(attributes.get("data-i18n"), scenario.key);
      const params = scenario.params || {};
      assert.equal(readout.textContent, ui.t(scenario.key, params));
      const before = readout.textContent;
      const selection = JSON.stringify(context.current.selection);
      const disabled = apply.disabled;
      ui.setLocale(start === "en" ? "zh-TW" : "en");
      assert.equal(readout.textContent, ui.t(scenario.key, params));
      assert.notEqual(readout.textContent, before);
      assert.equal(attributes.get("data-i18n"), scenario.key);
      assert.equal(JSON.stringify(context.current.selection), selection);
      assert.equal(apply.disabled, disabled);
    }
  }
}
console.log("PASS existing Hole/Thread guidance re-translates EN→zh-TW and zh-TW→EN without repick, preserving keys, selection and Apply state");

const calloutFunction = indexSource.match(/    function renderThreadCallout\(mesh = current\) \{[\s\S]*?\n    \}/)[0];
const localeListener = indexSource.match(/    window\.addEventListener\("workbench:languagechange", \(\) => \{\n      refreshThreadSelectors\("hole-thread"\);[\s\S]*?\n    \}\);/)[0];
const localizedFunction = indexSource.match(/    function localized\(key, params = \{\}\) \{[\s\S]*?\n    \}/)[0];
for (const start of ["en", "zh-TW"]) {
  for (const callout of [
    { standard: "Unified UNC v1", designation: "1/4-20 UNC", pitch: 1.27, surface_diameter: 6.35,
      major_diameter: 6.35, fit_class: "2A", hand: "left", mode: "cosmetic" },
    { standard: "ISO metric fine v1", designation: "M8x1", pitch: 1, surface_diameter: 7,
      major_diameter: 8, fit_class: "6H", hand: "right", mode: "modeled", source: "hole" },
  ]) {
    const listeners = new Map();
    const annotation = editorElement();
    const readout = editorElement();
    const document = { getElementById: (id) => id === "thread-annotation" ? annotation : null, querySelectorAll: () => [] };
    const window = { document,
      CustomEvent: class { constructor(type) { this.type = type; } },
      addEventListener: (type, listener) => listeners.set(type, listener),
      dispatchEvent: (event) => listeners.get(event.type)?.(event),
    };
    runInNewContext(translationSource, { window });
    const ui = window.WorkbenchUI;
    ui.setLocale(start);
    const mesh = { thread_callouts: [callout] };
    const context = { window, document, workbenchUI: ui, holeThreadTools: tools,
      current: mesh, threadCalloutReadout: readout, refreshThreadSelectors: () => {} };
    runInNewContext(`${setTextFunction}\n${localizedFunction}\n${calloutFunction}\n${localeListener}\nrenderThreadCallout(current);`, context);
    const before = annotation.textContent;
    const expected = () => ui.t("workbench.thread_callout_summary", {
      ...callout,
      series: tools.seriesOptions(ui.t).find((series) => series.value === callout.standard).label,
      hand: ui.t(callout.hand === "left" ? "workbench.thread_left" : "workbench.thread_right"),
      mode: ui.t(callout.mode === "modeled" ? "workbench.thread_modeled" : "workbench.thread_cosmetic"),
    });
    ui.setLocale(start === "en" ? "zh-TW" : "en");
    assert.equal(annotation.textContent, expected());
    assert.equal(readout.textContent, expected());
    assert.notEqual(annotation.textContent, before);
    assert.equal(context.current, mesh);
    context.current = { thread_callouts: [] };
    ui.setLocale(start);
    assert.equal(annotation.hidden, true);
    assert.equal(annotation.textContent, "");
    assert.equal(readout.textContent, "");
  }
}
console.log("PASS Thread and tapped-Hole callouts re-render from current data on locale changes in both directions and clear stale overlays");
