import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import test from "node:test";
import vm from "node:vm";
import { validateSketchPattern } from "./static/sketch-pattern-controls.js";
import { createSolidPatternController } from "./static/solid-pattern-controls.js";

const require = createRequire(import.meta.url);
const BodyCombine = require("./static/body-combine.js");

const moduleSource = readFileSync(
  fileURLToPath(new URL("./static/ui-i18n.js", import.meta.url)),
  "utf8"
);
const indexSource = readFileSync(
  fileURLToPath(new URL("./static/index.html", import.meta.url)),
  "utf8"
);

test("construction commands and parameter dialogs resolve in both locales", () => {
  const { ui } = loadWorkbench();
  const commands = ["axis_normal", "axis_analytic", "point_vertex", "point_edges", "point_planes", "point_center", "point_edge_plane", "point_path", "ucs"];
  for (const locale of ["en", "zh-TW"]) {
    ui.setLocale(locale);
    for (const command of commands) {
      assert.ok(indexSource.includes(`data-op="${command}"`));
      assert.notEqual(ui.t(`construction.${command}`), `construction.${command}`);
    }
    assert.notEqual(ui.t("construction.inputs"), "construction.inputs");
  }
});

function element(tagName, attributes = {}, value = "") {
  const attrs = new Map(Object.entries(attributes));
  return {
    tagName,
    value,
    textContent: "",
    getAttribute(name) { return attrs.has(name) ? attrs.get(name) : null; },
    setAttribute(name, next) { attrs.set(name, String(next)); },
    hasAttribute(name) { return attrs.has(name); },
    matches(selector) {
      const match = /^\[([^\]]+)\]$/.exec(selector);
      return !!match && attrs.has(match[1]);
    },
  };
}

function declaration(source, prefix) {
  const start = source.indexOf(prefix);
  assert.notEqual(start, -1, `${prefix} exists`);
  const open = prefix.startsWith("function ")
    ? start + prefix.lastIndexOf("{")
    : source.indexOf("{", start);
  let depth = 0;
  for (let index = open; index < source.length; index += 1) {
    if (source[index] === "{") depth += 1;
    if (source[index] === "}") depth -= 1;
    if (depth === 0) return source.slice(start, index + 1);
  }
  throw new Error(`unterminated declaration: ${prefix}`);
}

function jointAuthoringHintRenderer(workbench) {
  const source = [
    `${declaration(indexSource, "const jointControlSpecs = ")};`,
    declaration(indexSource, "function setText(element, key, params = {}) {"),
    declaration(indexSource, "function renderJointAuthoringLimitHint() {"),
    "globalThis.specs = jointControlSpecs;",
    "globalThis.render = renderJointAuthoringLimitHint;",
  ].join("\n");
  const context = vm.createContext({ document: workbench.document, workbenchUI: workbench.ui });
  vm.runInContext(source, context);
  return { render: context.render, specs: JSON.parse(JSON.stringify(context.specs)) };
}

function loadWorkbench({
  language = "en",
  storedLocale,
  storageThrows = false,
  serverLocale = "",
  fetchRejects = false,
} = {}) {
  const translated = element("SPAN", { "data-i18n": "workbench.save_document" });
  const attributed = element("BUTTON", { "data-i18n-title": "workbench.new_sketch" });
  const untouched = element("INPUT", {}, "unsaved value");
  const jointPose = element("INPUT", { "data-i18n-aria-label": "workbench.coordinate_angle" }, "23.75");
  const authoringHint = element("SPAN");
  const jointKind = element("SELECT", {}, "fixed");
  const driveJoint = element("SELECT", {}, "joint_1");
  const driveAxis = element("SELECT", {}, "slide_y");
  const driveStart = element("INPUT", {}, "-3.75");
  const driveEnd = element("INPUT", {}, "4.5");
  const selector = element("SELECT");
  const model = { name: "Untitled", dimensions: [1, 2, 3] };
  const camera = { position: [4, 5, 6], target: [0, 0, 0] };
  const elements = [
    translated, attributed, untouched, jointPose, authoringHint, jointKind,
    driveJoint, driveAxis, driveStart, driveEnd, selector,
  ];
  const byId = new Map([
    ["joint-authoring-limit-hint", authoringHint], ["joint-kind", jointKind],
    ["drive-joint", driveJoint], ["drive-axis", driveAxis],
    ["drive-start", driveStart], ["drive-end", driveEnd],
  ]);
  let persistedLocale = storedLocale || null;
  const events = [];
  const requests = [];
  const htmlAttributes = new Map([["data-workbench-locale", serverLocale]]);
  const listeners = new Map();
  const document = {
    documentElement: {
      lang: "",
      getAttribute(name) { return htmlAttributes.has(name) ? htmlAttributes.get(name) : null; },
      setAttribute(name, value) { htmlAttributes.set(name, String(value)); },
    },
    getElementById(id) { return id === "workbench-locale" ? selector : byId.get(id) || null; },
    querySelectorAll(selectorText) {
      const match = /^\[([^\]]+)\]$/.exec(selectorText);
      return match ? elements.filter((item) => item.hasAttribute(match[1])) : [];
    },
  };
  const window = {
    document,
    navigator: { language },
    CustomEvent: class CustomEvent {
      constructor(type, init) { this.type = type; this.detail = init.detail; }
    },
    addEventListener(type, callback) {
      const callbacks = listeners.get(type) || [];
      callbacks.push(callback);
      listeners.set(type, callbacks);
    },
    dispatchEvent(event) {
      events.push(event);
      for (const callback of listeners.get(event.type) || []) callback(event);
    },
    fetch(url, options) {
      requests.push({ url, options });
      return fetchRejects
        ? Promise.reject(new Error("preference service unavailable"))
        : Promise.resolve({ ok: true });
    },
  };
  if (storageThrows) {
    Object.defineProperty(window, "localStorage", { get() { throw new Error("storage disabled"); } });
  } else {
    window.localStorage = {
      getItem(key) { return key === "cadworkbench.locale" ? persistedLocale : null; },
      setItem(key, value) {
        if (key === "cadworkbench.locale") persistedLocale = value;
        this.last = [key, value];
      },
    };
  }
  vm.runInNewContext(moduleSource, { window });
  return {
    ui: window.WorkbenchUI, window, document, translated, attributed, untouched, jointPose,
    authoringHint, jointKind, driveJoint, driveAxis, driveStart, driveEnd,
    selector, model, camera, events, elements, requests, listeners,
  };
}

test("construction history Replay labels update in both directions without rerendering", () => {
  const workbench = loadWorkbench();
  const createElement = (tagName) => {
    const node = element(tagName.toUpperCase());
    node.children = [];
    node.dataset = {};
    node.appendChild = (child) => node.children.push(child);
    node.addEventListener = () => {};
    workbench.elements.push(node);
    return node;
  };
  const history = createElement("ol");
  const getElementById = workbench.document.getElementById;
  workbench.document.getElementById = (id) => id === "history" ? history : getElementById(id);
  workbench.document.createElement = createElement;
  const context = vm.createContext({
    document: workbench.document, workbenchUI: workbench.ui, operationMessages: {},
    filterState: { enabled_kinds: ["feature"] },
  });
  vm.runInContext([
    indexSource.match(/const constructionPlaneOperations = new Set\(\[[\s\S]*?\]\);/)[0],
    declaration(indexSource, "function setText(element, key, params = {}) {"),
    declaration(indexSource, "function renderHistory(nodes) {"),
    "globalThis.render = renderHistory;",
  ].join("\n"), context);
  const commands = ["axis_normal", "axis_analytic", "axis_points", "axis_planes", "axis_edge", "point_vertex", "point_edges", "point_planes", "point_center", "point_edge_plane", "point_path", "ucs"];
  context.render(commands.map((op, index) => ({ id: `n${index}`, op, editable: ["name"], params: { name: op } })));
  const labels = history.children.map((item) => item.children[1].children[0]);
  assert.equal(labels.length, commands.length);
  for (const locale of ["en", "zh-TW", "en"]) {
    workbench.ui.setLocale(locale);
    for (const label of labels) {
      assert.equal(label.tagName, "SPAN");
      assert.equal(label.getAttribute("data-i18n"), "workbench.replay");
      assert.equal(label.textContent, locale === "en" ? "Replay" : "重播");
    }
  }
});

test("built-in English and Traditional Chinese dictionaries have matching keys", () => {
  const { ui } = loadWorkbench();
  assert.deepEqual(ui.getMessageKeys("workbench", "en"), ui.getMessageKeys("workbench", "zh-TW"));
});

test("workbench message references resolve in both locales", () => {
  const { ui } = loadWorkbench();
  const keys = new Set([...indexSource.matchAll(/[\"'=]workbench\.([a-zA-Z0-9_.-]+)/g)]
    .map((match) => `workbench.${match[1]}`));
  assert.ok(keys.size > 0);
  for (const locale of ["en", "zh-TW"]) {
    ui.setLocale(locale);
    for (const key of keys) assert.notEqual(ui.t(key), key, `missing ${locale} message: ${key}`);
  }
});

test("construction-plane timeline edit label follows the selected locale", () => {
  const historyRenderer = declaration(indexSource, "function renderHistory(nodes) {");
  assert.match(historyRenderer, /const editLabel = document\.createElement\("span"\)/);
  assert.match(historyRenderer, /setText\(editLabel, "workbench\.plane_edit"\)/);
  const state = loadWorkbench();
  const label = element("SPAN");
  label.setAttribute("data-i18n", "workbench.plane_edit");
  state.elements.push(label);
  state.ui.setLocale("zh-TW");
  assert.equal(label.textContent, "編輯基準面");
  state.ui.setLocale("en");
  assert.equal(label.textContent, "Edit plane");
});

test("construction-plane fit bounds include quad corners and label extents", () => {
  const boundsSource = declaration(indexSource, "function constructionPlaneVisualBounds(bbox, planes, planeSize) {");
  const context = vm.createContext({});
  vm.runInContext(`${boundsSource}\nglobalThis.measureBounds = constructionPlaneVisualBounds;`, context);
  const body = { min: [0, 0, 0], max: [10, 10, 10] };
  const empty = context.measureBounds(body, {}, 40);
  assert.deepEqual(Array.from(empty.min), body.min);
  assert.deepEqual(Array.from(empty.max), body.max);

  const distant = context.measureBounds(body, {
    distant: { origin: [0, 0, 100], normal: [0, 0, 1], xdir: [1, 0, 0], name: "distant" },
  }, 40);
  assert.ok(distant.min[0] <= -20 && distant.max[0] >= 20, "includes plane quad corners");
  assert.ok(distant.min[2] < 100 && distant.max[2] > 110, "includes plane location and label extents");

  const rotated = context.measureBounds(body, {
    rotated: { origin: [30, -20, 40], normal: [1, 0, 0], xdir: [0, 1, 0], name: "rotated" },
  }, 20);
  assert.ok(rotated.min[0] < 30 && rotated.max[0] > 30);
  assert.ok(rotated.min[1] <= -30 && rotated.max[1] >= -10);
  assert.ok(rotated.min[2] <= 30 && rotated.max[2] >= 50);
  assert.match(declaration(indexSource, "function fit(bbox) {"), /camera\.position\.clone\(\)\.sub\(controls\.target\)/);
});

test("path orientation uses its own create and timeline labels without changing hole compute labels", () => {
  const state = loadWorkbench();
  const createSource = indexSource.match(/<select id="path-orientation">([\s\S]*?)<\/select>/)[1];
  const createOptions = [...createSource.matchAll(/<option value="([^"]+)" data-i18n-option="([^"]+)">/g)]
    .map(([, value, key]) => element("OPTION", { "data-i18n-option": key }, value));
  state.elements.push(...createOptions);
  const start = indexSource.indexOf('const options = key === "compute"');
  const end = indexSource.indexOf("input.value = value;", start) + "input.value = value;".length;
  assert.ok(start >= 0 && end > start);
  const renderTimeline = (key, value) => {
    const input = { options: [], appendChild(option) { this.options.push(option); state.elements.push(option); } };
    const context = vm.createContext({
      workbenchUI: state.ui, key, value, input,
      document: { createElement(tag) { return element(tag.toUpperCase()); } },
    });
    vm.runInContext(declaration(indexSource, "function setOptionText(element, key, params = {}) {") + "\n"
      + indexSource.slice(start, end), context);
    return input;
  };
  const timelines = ["identical", "path_direction"].map((value) => renderTimeline("orientation", value));
  const hole = renderTimeline("compute", "identical");
  for (const [locale, labels, depthLabel] of [
    ["en", ["Keep source orientation", "Follow path direction"], "Identical seed depth"],
    ["zh-TW", ["維持來源方向", "沿路徑方向"], "沿用來源深度"],
    ["en", ["Keep source orientation", "Follow path direction"], "Identical seed depth"],
  ]) {
    state.ui.setLocale(locale);
    for (const options of [createOptions, ...timelines.map((input) => input.options)]) {
      assert.deepEqual(options.map((option) => option.textContent), labels);
      assert.deepEqual(options.map((option) => option.value), ["identical", "path_direction"]);
    }
    assert.deepEqual(timelines.map((input) => input.value), ["identical", "path_direction"]);
    assert.equal(hole.options[1].textContent, depthLabel);
    assert.equal(hole.value, "identical");
  }
});

test("loft history accepts section JSON and rejects malformed text without coercion", () => {
  const context = vm.createContext({});
  vm.runInContext(declaration(indexSource, "function collectParams(li, node) {"), context);
  const input = { value: "[[[0,0,0]],[[1,1,5]]]" };
  const row = { querySelector: () => input };
  assert.equal(JSON.stringify(context.collectParams(row, { editable: ["sections"] })),
    '{"sections":[[[0,0,0]],[[1,1,5]]]}');
  input.value = "null";
  assert.equal(context.collectParams(row, { editable: ["sections"] }).sections, null);
  input.value = "[]";
  assert.equal(JSON.stringify(context.collectParams(row, { editable: ["sections"] }).sections), "[]");
  input.value = "not JSON";
  assert.throws(() => context.collectParams(row, { editable: ["sections"] }), /JSON/);
});

test("curved face controls honor combined placement conditions", () => {
  const controls = { reference_mode: { value: "face" }, face_mode: { value: "point" } };
  const fields = ["reference_mode=plane|face_mode=legacy", "reference_mode=face&face_mode=point", "missing=point"]
    .map((condition) => ({ dataset: { planeCondition: condition }, hidden: false }));
  const root = {
    querySelectorAll: () => fields,
    querySelector: (selector) => controls[selector.match(/="([^"]+)"/)[1]],
  };
  const context = vm.createContext({ document: { getElementById: () => root } });
  vm.runInContext(declaration(indexSource, "function updateConstructionPlaneFieldVisibility() {"), context);
  context.updateConstructionPlaneFieldVisibility();
  assert.deepEqual(fields.map((field) => field.hidden), [true, false, true]);
  controls.reference_mode.value = "plane";
  context.updateConstructionPlaneFieldVisibility();
  assert.deepEqual(fields.map((field) => field.hidden), [false, true, true]);
  controls.reference_mode.value = "face";
  controls.face_mode.value = "legacy";
  context.updateConstructionPlaneFieldVisibility();
  assert.deepEqual(fields.map((field) => field.hidden), [false, true, true]);
});

test("Use picked point follows face selection even when its panel was already open", () => {
  const button = { disabled: false };
  const context = vm.createContext({ document: { getElementById: () => button }, current: null });
  vm.runInContext(declaration(indexSource, "function syncConstructionPlanePickedPoint() {"), context);
  context.syncConstructionPlanePickedPoint();
  assert.equal(button.disabled, true);
  context.current = { selection: { kind: "face", point: [1, 2, 3] } };
  context.syncConstructionPlanePickedPoint();
  assert.equal(button.disabled, false);
  for (const selection of [null, { kind: "edge", point: [1, 2, 3] }, { kind: "face" }]) {
    context.current.selection = selection;
    context.syncConstructionPlanePickedPoint();
    assert.equal(button.disabled, true);
  }
});

test("construction reference arming exposes vertices only for vertex slots and can cancel", () => {
  const buttons = ["a", "edge_a"].map((slot) => ({ dataset: { constructionPick: slot }, active: false,
    classList: { toggle(name, active) { buttons.find((button) => button.classList === this).active = active; } } }));
  const context = vm.createContext({ document: { querySelectorAll: () => buttons }, vertexPoints: { visible: false },
    constructionPickSlot: null, selectionKindMessages: {}, enumLabel: (kind) => kind, setStatus() {} });
  vm.runInContext(declaration(indexSource, "function armConstructionReference(slot, kind) {"), context);
  context.armConstructionReference("a", "vertex");
  assert.equal(context.vertexPoints.visible, true);
  assert.deepEqual(buttons.map((button) => button.active), [true, false]);
  context.armConstructionReference("edge_a", "edge");
  assert.equal(context.vertexPoints.visible, false);
  assert.deepEqual(buttons.map((button) => button.active), [false, true]);
  context.armConstructionReference(null, null);
  assert.equal(context.constructionPickSlot, null);
  assert.deepEqual(buttons.map((button) => button.active), [false, false]);
});

test("language changes relabel typed joint coordinates without replacing their values", () => {
  const workbench = loadWorkbench();
  workbench.jointPose.value = "31.25";
  workbench.ui.setLocale("zh-TW");
  assert.equal(workbench.jointPose.value, "31.25");
  assert.equal(
    workbench.jointPose.getAttribute("aria-label"),
    workbench.ui.t("workbench.coordinate_angle", {}, "workbench")
  );
});

test("Combine target and tool labels render localized body text across locale switches", () => {
  const { ui } = loadWorkbench();
  const shape = { $message: "workbench.box", params: {} };
  const labels = [{ textContent: "" }, { textContent: "" }];
  for (const [locale, expected] of [
    ["en", "Box · n2"],
    ["zh-TW", "方塊 · n2"],
    ["en", "Box · n2"],
  ]) {
    ui.setLocale(locale);
    labels.forEach((label) => {
      label.textContent = BodyCombine.formatBodyLabel(
        shape,
        "n2",
        (key, params) => ui.t(key, params)
      );
    });
    assert.deepEqual(labels.map((label) => label.textContent), [expected, expected]);
  }
});
test("sketch panel text markers use the translator's span contract", () => {
  const panelStart = indexSource.indexOf('<section class="workbench-panel"');
  const panelEnd = indexSource.indexOf("</section>", panelStart);
  assert.ok(panelStart >= 0 && panelEnd > panelStart);
  const panel = indexSource.slice(panelStart, panelEnd);
  const markers = [...panel.matchAll(/<([a-z][a-z0-9]*)\b[^>]*\bdata-i18n="([^"]+)"/gi)];
  assert.ok(markers.length > 0);
  for (const [, tagName, key] of markers) {
    assert.equal(tagName.toUpperCase(), "SPAN", `${key} must use a span for text translation`);
  }
  assert.ok(markers.some(([, , key]) => key === "workbench.sketch_selection_hint"));
  assert.ok(markers.some(([, , key]) => key === "workbench.sketch_entity_ids"));
});
test("sketch sidebar status interpolates the translated state and DOF", () => {
  const { ui } = loadWorkbench();
  const summary = ui.t("workbench.sketch_status_summary", {
    status: ui.t("workbench.sketch_underconstrained"),
    dof: 2,
    residual: "—",
  });
  assert.equal(summary, "Under-constrained · DOF 2 · residual —");
  assert.notEqual(summary, "[object Object]");
  assert.match(indexSource, /const summaryLines = \[workbenchUI\.t\("workbench\.sketch_status_summary"/);
  assert.match(indexSource, /summaryLines\.push\(workbenchUI\.t\("workbench\.sketch_conflict_ids"/);
  assert.match(indexSource, /summaryLines\.push\(workbenchUI\.t\("workbench\.sketch_redundancy_ids"/);
});

test("sketch node changes reset constraint and parameter drafts", () => {
  const showStart = indexSource.indexOf("function show(mesh) {");
  const showEnd = indexSource.indexOf("\n    function ", showStart + 1);
  const showSource = indexSource.slice(showStart, showEnd);
  assert.match(showSource, /clearSketchConstraintEditor\(\{ clearEntities: true, clearParameters: true \}\)/);
  assert.match(showSource, /sketchPick = \[\];/);

  const clearStart = indexSource.indexOf("function clearSketchConstraintEditor");
  const clearEnd = indexSource.indexOf("\n    function fieldValue", clearStart);
  const clearSource = indexSource.slice(clearStart, clearEnd);
  for (const field of [
    '"sketch-constraint-kind"', '"sketch-dimension-value"', '"sketch-axis-line"',
    '"sketch-tangent-mode"', '"sketch-line-side"', '"sketch-endpoint"',
    '"sketch-other-endpoint"', '"sketch-parameter-name"', '"sketch-parameter-expression"',
  ]) assert.match(clearSource, new RegExp(`getElementById\\(${field}\\)`));
  assert.match(clearSource, /if \(clearParameters\)/);
  assert.match(indexSource, /sketch-new-constraint[\s\S]*clearSketchConstraintEditor\(\{ clearEntities: true \}\)/);
});

test("locale changes rerender dynamic sketch UI from current accepted state", () => {
  const state = loadWorkbench();
  const sketch = { constraints: [{ id: "c1", kind: "horizontal" }], points: { p1: [1, 2] } };
  const current = { sketch, history: [{ op: "sketch" }] };
  const selection = ["p1"];
  const drafts = { dimension: "width*3/4", parameter: "width=16" };
  const renders = [];
  const helperStart = indexSource.indexOf("function rerenderSketchConstraintsForLocale() {");
  const helperEnd = indexSource.indexOf("\n    function ", helperStart + 1);
  assert.ok(helperStart >= 0 && helperEnd > helperStart);
  const binding = 'window.addEventListener("workbench:languagechange", rerenderSketchConstraintsForLocale);';
  assert.ok(indexSource.includes(binding));
  const context = vm.createContext({
    window: state.window,
    current,
    sketchPick: selection,
    editorDrafts: drafts,
    renderSketchConstraints: (value) => renders.push(value),
  });
  vm.runInContext(indexSource.slice(helperStart, helperEnd) + `\n${binding}`, context);

  state.ui.setLocale("zh-TW");
  state.ui.setLocale("en");

  assert.deepEqual(renders, [sketch, sketch]);
  assert.equal(context.current, current);
  assert.equal(context.current.sketch, sketch);
  assert.deepEqual(Array.from(context.sketchPick), selection);
  assert.equal(context.editorDrafts, drafts);
  assert.equal(state.listeners.get("workbench:languagechange").length, 1);
});

test("pattern submit validation renders strings and keeps errors translated in both locales", async () => {
  assert.match(indexSource, /<span id="skpat-error">/);
  assert.match(indexSource, /<span id="solid-pattern-error">/);
  const sketchStart = indexSource.indexOf('sketchPatternForm.addEventListener("submit"');
  const sketchEnd = indexSource.indexOf('window.addEventListener("workbench:languagechange"', sketchStart);
  const solidStart = indexSource.indexOf('solidPatternForm.addEventListener("submit"');
  const solidEnd = indexSource.indexOf('document.getElementById("solid-pattern-cancel")', solidStart);
  const cases = [
    ...["mirror", "rect", "circ"].map((op) => ({ sketch: true, op, key: "sketch_pattern_invalid" })),
    { op: "mirror", args: { normal: [0,0,0], point: [0,0,0] }, key: "solid_pattern_invalid_direction" },
    { op: "pattern_rect", args: { count_u: 0, count_v: 1 }, key: "solid_pattern_invalid_count" },
    { op: "pattern_circ", args: { count: 4, angle_deg: 0 }, key: "solid_pattern_invalid_angle" },
    { op: "pattern_path", args: { count: 3, path_start: [0,0,0], path_end: [0,0,0] }, key: "solid_pattern_invalid_path" },
    { op: "pattern_feature", args: { seed_hole_id: "hole", compute: "unknown" }, key: "feature_pattern_invalid_compute" },
    { op: "pattern_construction", args: { seed_kind: "plane", seed_ref: "world-xy", count: 0 }, key: "solid_pattern_invalid_count" },
  ];
  for (const fixture of cases) {
    const state = loadWorkbench();
    const readout = element("SPAN");
    state.elements.push(readout);
    const fields = new Map([["error", readout]]);
    const field = (name) => {
      if (!fields.has(name)) fields.set(name, { value: name === "entities" ? "seed" : "", valueAsNumber: 0 });
      return fields.get(name);
    };
    let submit;
    const form = { addEventListener(type, handler) { assert.equal(type, "submit"); submit = handler; } };
    const controller = createSolidPatternController(() => assert.fail("invalid parameters must not be submitted"));
    if (!fixture.sketch) controller.open(fixture.op);
    const context = vm.createContext({
      workbenchUI: state.ui, workbenchBusy: false, current: { active_body_id: "seed", sketch: {} },
      skpat: field, sketchPatternKind: fixture.op, sketchPatternForm: form, solidPatternForm: form,
      sketchPatternPanel: {}, solidPatternError: readout, solidPatternOperation: fixture.op,
      solidPatternController: controller, validateSketchPattern,
      collectSolidPatternArgs: () => ({ result_mode: "separate", ...fixture.args }),
      setWorkbenchBusy() {}, closeSolidPatternPanel() {}, show() {},
      post() { assert.fail("invalid parameters must not be submitted"); },
    });
    vm.runInContext(declaration(indexSource, "function localized(key, params = {}) {") + "\n"
      + declaration(indexSource, "function setText(element, key, params = {}) {") + "\n"
      + (fixture.sketch ? indexSource.slice(sketchStart, sketchEnd) : indexSource.slice(solidStart, solidEnd)), context);
    for (const locale of ["en", "zh-TW"]) {
      state.ui.setLocale(locale);
      await submit({ preventDefault() {} });
      const key = `workbench.${fixture.key}`;
      assert.equal(readout.textContent, state.ui.t(key), `${fixture.op} ${locale}`);
      assert.equal(typeof readout.textContent, "string");
      assert.notEqual(readout.textContent, key);
      assert.doesNotMatch(readout.textContent, /\[object Object\]/);
      state.ui.setLocale(locale === "en" ? "zh-TW" : "en");
      assert.equal(readout.textContent, state.ui.t(key));
    }
    vm.runInContext('setText(solidPatternError, "backend rejected <input>");', context);
    state.ui.setLocale("zh-TW");
    assert.equal(readout.textContent, "backend rejected <input>");
    vm.runInContext('setText(solidPatternError, "");', context);
    state.ui.setLocale("en");
    assert.equal(readout.textContent, "");
  }
});

test("saved sketch pattern options render translated labels and preserve selection on language changes", () => {
  const state = loadWorkbench();
  const mesh = { sketch: { patterns: { pattern1: { kind: "mirror" }, pattern2: { kind: "circ" }, pattern3: { kind: "rect" } } } };
  const before = JSON.stringify(mesh);
  const select = {
    value: "pattern2", options: [],
    replaceChildren(...options) { this.options = options; this.value = ""; },
    appendChild(option) { this.options.push(option); },
  };
  const start = indexSource.indexOf('window.addEventListener("workbench:languagechange"', indexSource.indexOf("const sketchPatternPanel"));
  const end = indexSource.indexOf("\n\n", start);
  const context = vm.createContext({
    workbenchUI: state.ui, window: state.window, current: mesh, workbenchBusy: false,
    sketchPatternLabels: { mirror: "workbench.sketch_mirror", rect: "workbench.sketch_pattern_rect", circ: "workbench.sketch_pattern_circ" },
    sketchPatternKind: "circ", displaySketchPatternKind() {}, sketchPatternPanel: {},
    skpat() { return select; }, document: { querySelectorAll() { return []; } },
    Option: function (text, value) { this.textContent = String(text); this.value = value; },
  });
  vm.runInContext(declaration(indexSource, "function localized(key, params = {}) {") + "\n"
    + declaration(indexSource, "function renderSketchPatterns(mesh) {") + "\n" + indexSource.slice(start, end), context);
  context.renderSketchPatterns(mesh);
  for (const locale of ["en", "zh-TW", "en"]) {
    state.ui.setLocale(locale);
    assert.equal(select.value, "pattern2");
    assert.deepEqual(Array.from(select.options, (option) => option.textContent), ["—", ...Object.entries(mesh.sketch.patterns)
      .map(([id, group]) => `${id} · ${state.ui.t(context.sketchPatternLabels[group.kind])}`)]);
    assert.ok(select.options.every((option) => !option.textContent.includes("[object Object]")));
  }
  assert.equal(JSON.stringify(mesh), before);
  context.renderSketchPatterns({ sketch: { patterns: {} } });
  assert.equal(select.options.length, 1);
  assert.equal(select.options[0].textContent, "—");
});

test("substitution, English fallback, and key fallback are safe", () => {
  const state = loadWorkbench();
  const { ui } = state;
  ui.registerMessages("sample", {
    en: { greeting: "Hello {name}", only_english: "Fallback {value}", nested: "Value: {value}" },
    "zh-TW": { greeting: "你好 {name}", nested: "值：{value}" },
  });
  ui.setLocale("zh-TW");
  assert.equal(ui.t("sample.greeting", { name: "<b>Ada</b>" }), "你好 <b>Ada</b>");
  assert.equal(ui.t("sample.only_english", { value: 7 }), "Fallback 7");
  assert.equal(ui.t("sample.nested", {
    value: { $message: "sample.greeting", params: { name: "Ada" } },
  }), "值：你好 Ada");
  const dynamic = element("SPAN", {
    "data-i18n": "sample.nested",
    "data-i18n-params": JSON.stringify({
      value: { $message: "sample.greeting", params: { name: "Ada" } },
    }),
  });
  ui.applyTranslations(dynamic);
  assert.equal(dynamic.textContent, "值：你好 Ada");
  state.elements.push(dynamic);
  ui.setLocale("en");
  assert.equal(dynamic.textContent, "Value: Hello Ada");
  assert.equal(ui.t("missing.key"), "missing.key");
});

test("document failure status retranslates truncation and integrity errors", () => {
  const state = loadWorkbench({ language: "en" });
  const statusElement = element("SPAN");
  statusElement.innerHTML = "";
  state.elements.push(statusElement);

  function renderFailure(data, fallback) {
    const status = state.ui.documentFailureStatus(data, fallback);
    statusElement.setAttribute("data-i18n", status.key);
    statusElement.setAttribute("data-i18n-params", JSON.stringify(status.params));
    statusElement.textContent = state.ui.t(status.key, status.params);
    return status;
  }

  const truncated = renderFailure({ code: "invalid_json" }, "file could not be read");
  assert.equal(truncated.params.message.$message, "workbench.document_error_invalid_json");
  assert.equal(statusElement.textContent,
    "Error: The document is truncated, invalid, or contains unsupported fields. Active document and backup were not changed.");
  assert.ok(indexSource.includes(
    "const failureStatus = workbenchUI.documentFailureStatus(data, fallback);\n      setStatus(failureStatus.key, failureStatus.params);"
  ));

  state.ui.setLocale("zh-TW");
  assert.equal(statusElement.textContent,
    "錯誤：文件已截斷、格式錯誤或含不支援欄位。現有文件與備份均未變更。");
  state.ui.setLocale("en");
  assert.equal(statusElement.textContent,
    "Error: The document is truncated, invalid, or contains unsupported fields. Active document and backup were not changed.");

  state.ui.setLocale("zh-TW");
  const integrity = renderFailure({ code: "integrity_mismatch" }, "file could not be verified");
  assert.equal(integrity.params.message.$message, "workbench.document_error_integrity");
  assert.equal(statusElement.textContent,
    "錯誤：文件完整性驗證失敗。現有文件與備份均未變更。");
  state.ui.setLocale("en");
  assert.equal(statusElement.textContent,
    "Error: Document integrity verification failed. Active document and backup were not changed.");

  const untrustedError = "<img src=x onerror=alert(1)>";
  const fallback = renderFailure({ code: "future_error", error: untrustedError }, "safe fallback");
  assert.equal(fallback.params.message, untrustedError);
  assert.equal(statusElement.textContent, `Error: ${untrustedError}`);
  assert.equal(statusElement.innerHTML, "");
});

function parameterControls(workbench, { empty = false, stepError = null } = {}) {
  const byId = new Map();
  class Control {
    constructor(tag) {
      Object.assign(this, element(tag.toUpperCase()));
      this.dataset = {};
      this.children = [];
      this.listeners = {};
      workbench.elements.push(this);
    }
    get childElementCount() { return this.children.length; }
    get rows() { return this.children; }
    insertRow() { return this.appendChild(new Control("tr")); }
    insertCell() { return this.appendChild(new Control("td")); }
    add(option) { this.appendChild(option); }
    appendChild(child) { this.children.push(child); return child; }
    append(child) { this.appendChild(child); }
    replaceChildren() { this.children = []; }
    addEventListener(event, listener) { this.listeners[event] = listener; }
    querySelectorAll(selector) {
      return this.children.flatMap((child) => [
        ...(child.dataset && child.dataset.field && (selector === "[data-field]" ||
          selector === `[data-field="${child.dataset.field}"]`) ? [child] : []),
        ...(child.querySelectorAll ? child.querySelectorAll(selector) : []),
      ]);
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0]; }
  }
  const control = (id) => {
    if (!byId.has(id)) byId.set(id, new Control("div"));
    return byId.get(id);
  };
  const submitted = [];
  const failures = [];
  const sourceSlice = (start, end) => {
    const offset = indexSource.indexOf(start);
    const finish = indexSource.indexOf(end, offset);
    assert.ok(offset >= 0 && finish > offset);
    return indexSource.slice(offset, finish);
  };
  const context = vm.createContext({
    document: { getElementById: control, createElement: (tag) => new Control(tag) },
    HTMLElement: Control,
    Option: class extends Control { constructor() { super("option"); } },
    workbenchUI: workbench.ui, parameterMessages: {},
    workbenchBusy: false, cancelPressPull() {}, setWorkbenchBusy() {},
    setStatus() {}, renderDocumentStatus() {}, refreshBackupMetadata: async () => {},
    surfaceFailure(error, message) { if (stepError) failures.push(message); else assert.fail(message); },
    postRawDocument: async () => mesh,
    postRawStep: async () => { if (stepError) throw stepError; return importedMesh; },
    stepFileInput: control("open-step"), window: { confirm: () => true },
    submitParameters: async (body) => submitted.push(JSON.parse(JSON.stringify(body))),
  });
  vm.runInContext([
    declaration(indexSource, "function setText(element, key, params = {}) {"),
    declaration(indexSource, "function setOptionText(element, key, params = {}) {"),
    declaration(indexSource, "function setTranslatedAttribute(element, attribute, key, params = {}) {"),
    sourceSlice("    const userParameterRows =", "    async function parameterPost("),
    declaration(indexSource, 'document.getElementById("open-document").addEventListener') + ");",
    declaration(indexSource, 'stepFileInput.addEventListener("change"') + ");",
    sourceSlice('    document.getElementById("replay").addEventListener', '    document.getElementById("reset").addEventListener'),
    "function show(mesh) { current = mesh; renderParameters(mesh); }",
  ].join("\n"), context);
  const mesh = {
    parameters: {
      user: [{ name: "width", type: "number", unit: "mm", expression: "20", value: 20 }],
      model: [{ node_id: "n3", field: "distance", unit: "mm", expression: "10", value: 10 }],
    },
    sketch: { node_id: "n2", text_labels: [{ template: "Saved label", position: [0, 0] }] },
    document_status: { name: "Saved", feature_count: 3 },
  };
  const importedMesh = { parameters: { user: [], model: [] }, sketch: null,
    document_status: { name: "Imported", feature_count: 1 } };
  if (empty) Object.assign(mesh, importedMesh);
  context.show(mesh);
  return { control, submitted, failures, appendUser: context.appendUserParameter };
}

test("parameter panel controls and dynamic row buttons switch locale without losing drafts", () => {
  const workbench = loadWorkbench();
  const { control } = parameterControls(workbench);
  const panel = indexSource.split('<details id="parameters-panel">')[1].split("</details>")[0];
  const markers = new Set([...panel.matchAll(/<([a-z0-9]+)\b[^>]*\bdata-i18n="([^"]+)"/g)]
    .map(([, tag, key]) => element(tag.toUpperCase(), { "data-i18n": key })));
  assert.ok(markers.size >= 16);
  workbench.elements.push(...markers);
  const remove = control("user-parameter-rows").rows[0].children.at(-1).children[0];
  const apply = control("model-parameter-rows").rows[0].children.at(-1).children[0];
  const draft = control("model-parameter-rows").querySelector('[data-field="expression"]');
  draft.value = "12";
  workbench.ui.setLocale("zh-TW");
  for (const marker of markers) {
    assert.equal(marker.textContent, workbench.ui.t(marker.getAttribute("data-i18n")));
    assert.match(marker.textContent, /[\u3400-\u9fff]/u);
  }
  assert.deepEqual([remove.textContent, apply.textContent, draft.value], ["移除", "套用", "12"]);
  workbench.ui.setLocale("en");
  assert.deepEqual([remove.textContent, apply.textContent, draft.value], ["Remove", "Apply", "12"]);
});

test("parameter validation detail switches locale with the status prefix", () => {
  const { ui, elements } = loadWorkbench();
  const status = ui.documentFailureStatus({
    error: "duplicate parameter 'width'",
    parameter_error: { code: "duplicate", params: { name: "width" } },
  });
  const readout = element("SPAN", {
    "data-i18n": status.key, "data-i18n-params": JSON.stringify(status.params),
  });
  elements.push(readout);
  ui.setLocale("zh-TW");
  assert.equal(readout.textContent, "錯誤：參數名稱重複：width。");
  ui.setLocale("en");
  assert.equal(readout.textContent, "Error: Duplicate parameter: width.");
});

test("duplicate configuration feedback translates without changing the ID", () => {
  const { ui } = loadWorkbench();
  const status = ui.documentFailureStatus({
    parameter_error: { code: "configuration_duplicate", params: { id: "SMALL" } },
  });
  assert.equal(ui.t(status.key, status.params), "Error: Duplicate configuration ID: SMALL.");
  ui.setLocale("zh-TW");
  assert.equal(ui.t(status.key, status.params), "錯誤：組態 ID 重複：SMALL。");
});

test("configuration column option, cell and validation feedback translate", () => {
  const { ui, elements } = loadWorkbench();
  const option = element("OPTION", {
    "data-i18n-option": "workbench.configuration_feature_option",
    "data-i18n-params": JSON.stringify({ node: "n2", field: { $message: "workbench.parameter_radius" } }),
  });
  const cell = element("INPUT", {
    "data-i18n-aria-label": "workbench.configuration_column_cell",
    "data-i18n-params": JSON.stringify({ id: "SMALL" }),
  });
  const group = element("OPTGROUP", { "data-i18n-label": "workbench.configuration_feature_columns" });
  elements.push(option, cell, group);
  ui.setLocale("zh-TW");
  assert.equal(option.textContent, "n2 · 半徑 (mm)");
  assert.equal(cell.getAttribute("aria-label"), "SMALL 的算式");
  assert.equal(group.getAttribute("label"), "特徵參數");
  const { key, params } = ui.documentFailureStatus({ parameter_error: { code: "configuration_column" } });
  assert.equal(ui.t(key, params), "錯誤：請選擇有效的參數欄，並提供相符的單位與組態值。");
});

test("opening the exact same document clears user, model, and label drafts before Compute All", async () => {
  const { control, submitted } = parameterControls(loadWorkbench());
  const field = (id, name) => control(id).querySelector(`[data-field="${name}"]`);
  field("user-parameter-rows", "expression").value = "24";
  field("model-parameter-rows", "expression").value = "12";
  field("sketch-text-rows", "template").value = "Unsaved label";
  const file = { size: 10, arrayBuffer: async () => new ArrayBuffer(10) };
  await control("open-document").listeners.change({ target: { files: [file] } });
  assert.equal(field("user-parameter-rows", "expression").value, "20");
  assert.equal(field("model-parameter-rows", "expression").value, "10");
  assert.equal(field("sketch-text-rows", "template").value, "Saved label");
  await control("replay").listeners.click();
  assert.deepEqual(submitted, [{ action: "compute_all" }]);
});

test("Open STEP clears unapplied parameter drafts, including when the saved tables are empty", async () => {
  for (const empty of [false, true]) {
    const { control, submitted, appendUser } = parameterControls(loadWorkbench(), { empty });
    appendUser({ name: "draft", expression: "24" });
    assert.ok(control("user-parameter-rows").rows.length > 0);
    const file = { size: 10, arrayBuffer: async () => new ArrayBuffer(10) };
    await control("open-step").listeners.change({ target: { files: [file] } });
    assert.equal(control("user-parameter-rows").rows.length, 0);
    assert.equal(control("model-parameter-rows").rows.length, 0);
    await control("replay").listeners.click();
    assert.deepEqual(submitted, [{ action: "compute_all" }]);
  }
});

test("failed Open STEP preserves unapplied user and model parameter drafts", async () => {
  const { control, failures } = parameterControls(loadWorkbench(), { stepError: new Error("invalid STEP") });
  const user = control("user-parameter-rows").querySelector('[data-field="expression"]');
  const model = control("model-parameter-rows").querySelector('[data-field="expression"]');
  user.value = "24";
  model.value = "12";
  const file = { size: 10, arrayBuffer: async () => new ArrayBuffer(10) };
  await control("open-step").listeners.change({ target: { files: [file] } });
  assert.deepEqual(failures, ["invalid STEP"]);
  assert.equal(control("user-parameter-rows").querySelector('[data-field="expression"]'), user);
  assert.equal(control("model-parameter-rows").querySelector('[data-field="expression"]'), model);
  assert.deepEqual([user.value, model.value], ["24", "12"]);
});

test("Compute All submits staged user and model expressions together", async () => {
  const { control, submitted } = parameterControls(loadWorkbench());
  control("user-parameter-rows").querySelector('[data-field="expression"]').value = "24";
  control("model-parameter-rows").querySelector('[data-field="expression"]').value = "12";
  await control("replay").listeners.click();
  assert.deepEqual(submitted, [{
    action: "compute_all",
    rows: [{ name: "width", type: "number", unit: "mm", expression: "24" }],
    model_edits: [{ node_id: "n3", field: "distance", unit: "mm", expression: "12" }],
  }]);
});

test("registration rejects unsafe namespaces, invalid locale tables, and prototype keys", () => {
  const { ui } = loadWorkbench();
  const tables = { en: { valid: "ok" }, "zh-TW": { valid: "好" } };
  assert.throws(() => ui.registerMessages("__proto__", tables), /namespace/i);
  assert.throws(() => ui.registerMessages("unsafe", { en: { valid: "ok" } }), /message table/i);
  assert.throws(() => ui.registerMessages("unsafe", {
    en: JSON.parse('{"__proto__":"bad"}'), "zh-TW": { safe: "好" },
  }), /message entry/i);
  ui.registerMessages("extension", { en: { ready: "Ready" }, "zh-TW": { ready: "就緒" } });
  assert.equal(ui.t("extension.ready"), "Ready");
});

test("module namespaces accept camelCase and dotted message keys", () => {
  const { ui } = loadWorkbench();
  ui.registerMessages("guide", {
    en: { startHeading: "Getting started", "section.introTitle": "Introduction" },
    "zh-TW": { startHeading: "開始使用", "section.introTitle": "簡介" },
  });
  ui.registerMessages("assistant", {
    en: { questionLabel: "Question" },
    "zh-TW": { questionLabel: "問題" },
  });
  assert.equal(ui.t("guide.startHeading"), "Getting started");
  assert.equal(ui.t("guide.section.introTitle"), "Introduction");
  assert.equal(ui.t("assistant.questionLabel"), "Question");
});

test("locale selection persists, updates DOM translations, lang, selector, and event", () => {
  const state = loadWorkbench({ language: "en-US", storedLocale: "zh-TW" });
  assert.equal(state.ui.getLocale(), "zh-TW");
  assert.equal(state.document.documentElement.lang, "zh-TW");
  state.ui.setLocale("en");
  assert.equal(state.translated.textContent, "Save + download");
  assert.equal(state.attributed.getAttribute("title"), "New sketch");
  assert.equal(state.selector.value, "en");
  assert.equal(state.events.at(-1).type, "workbench:languagechange");
  assert.deepEqual({ ...state.events.at(-1).detail }, { locale: "en" });
  assert.deepEqual(state.window.localStorage.last, ["cadworkbench.locale", "en"]);
  assert.deepEqual(JSON.parse(state.requests.at(-1).options.body), { locale: "en" });
  assert.equal(state.requests.at(-1).url, "/api/preferences");
  assert.equal(state.requests.at(-1).options.keepalive, true);
});

test("server locale bootstrap wins over stale origin storage", () => {
  const state = loadWorkbench({ language: "en-US", storedLocale: "en", serverLocale: "zh-TW" });
  assert.equal(state.ui.getLocale(), "zh-TW");
  assert.equal(state.document.documentElement.lang, "zh-TW");
  assert.equal(state.selector.value, "zh-TW");
});

test("AS-002 authoring limits follow persisted locale through startup, recovery, and reload", () => {
  assert.match(indexSource, /<span id="joint-authoring-limit-hint" class="hint"><\/span>/);
  const directions = [["zh-TW", "en"], ["en", "zh-TW"]];
  for (const [initialLocale, otherLocale] of directions) {
    const workbench = loadWorkbench({
      language: "en-US",
      storedLocale: otherLocale,
      serverLocale: initialLocale,
    });
    const renderer = jointAuthoringHintRenderer(workbench);
    assert.equal(workbench.ui.getLocale(), initialLocale);

    const controlValues = () => ({
      pose: workbench.jointPose.value,
      driveJoint: workbench.driveJoint.value,
      coordinate: workbench.driveAxis.value,
      start: workbench.driveStart.value,
      end: workbench.driveEnd.value,
    });
    const valuesBefore = controlValues();
    for (const [kind, spec] of Object.entries(renderer.specs)) {
      workbench.jointKind.value = kind;
      renderer.render();
      assert.equal(workbench.authoringHint.getAttribute("data-i18n"), spec.limits);
      assert.equal(workbench.authoringHint.textContent, workbench.ui.t(spec.limits));
      workbench.ui.setLocale(otherLocale);
      assert.equal(workbench.authoringHint.textContent, workbench.ui.t(spec.limits));
      assert.equal(controlValues().pose, valuesBefore.pose);
      assert.equal(controlValues().driveJoint, valuesBefore.driveJoint);
      assert.equal(controlValues().coordinate, valuesBefore.coordinate);
      assert.equal(controlValues().start, valuesBefore.start);
      assert.equal(controlValues().end, valuesBefore.end);
      workbench.ui.setLocale(initialLocale);
      assert.equal(workbench.authoringHint.textContent, workbench.ui.t(spec.limits));
    }

    workbench.jointKind.value = "fixed";
    renderer.render();
    workbench.ui.setLocale(otherLocale);
    workbench.jointKind.value = "fixed";
    renderer.render();
    assert.equal(workbench.authoringHint.textContent, workbench.ui.t("workbench.joint_limits_fixed"));

    const reloaded = loadWorkbench({
      language: "en-US",
      storedLocale: workbench.window.localStorage.getItem("cadworkbench.locale"),
    });
    const reloadRenderer = jointAuthoringHintRenderer(reloaded);
    reloadRenderer.render();
    assert.equal(reloaded.ui.getLocale(), otherLocale);
    assert.equal(reloaded.authoringHint.textContent, reloaded.ui.t("workbench.joint_limits_fixed"));
    reloaded.ui.setLocale(initialLocale);
    assert.equal(reloaded.authoringHint.textContent, reloaded.ui.t("workbench.joint_limits_fixed"));
    assert.equal(reloaded.jointPose.value, "23.75");
    assert.equal(reloaded.driveJoint.value, "joint_1");
    assert.equal(reloaded.driveAxis.value, "slide_y");
    assert.equal(reloaded.driveStart.value, "-3.75");
    assert.equal(reloaded.driveEnd.value, "4.5");
  }
});

test("navigator default and disabled storage do not block locale changes", () => {
  const state = loadWorkbench({ language: "zh-HK", storageThrows: true });
  assert.equal(state.ui.getLocale(), "zh-TW");
  assert.doesNotThrow(() => state.ui.setLocale("en"));
  assert.equal(state.ui.getLocale(), "en");
});

test("invalid persisted locales fall back to the browser language", () => {
  const traditionalChinese = loadWorkbench({
    language: "zh-Hant",
    storedLocale: "ja",
    serverLocale: "not-a-locale",
  });
  assert.equal(traditionalChinese.ui.getLocale(), "zh-TW");
  const english = loadWorkbench({ language: "en-US", storedLocale: "fr" });
  assert.equal(english.ui.getLocale(), "en");
});

test("storage write failures do not block an in-page locale change", () => {
  const state = loadWorkbench({ language: "en" });
  state.window.localStorage.setItem = () => { throw new Error("quota exceeded"); };
  assert.doesNotThrow(() => state.ui.setLocale("zh-TW"));
  assert.equal(state.ui.getLocale(), "zh-TW");
  assert.equal(state.translated.textContent, "儲存並下載");
});

test("server persistence failure does not block an in-page locale change", async () => {
  const state = loadWorkbench({ language: "en", fetchRejects: true });
  assert.doesNotThrow(() => state.ui.setLocale("zh-TW"));
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(state.ui.getLocale(), "zh-TW");
});

test("locale changes preserve inputs, model, and camera and persist locale only", () => {
  const state = loadWorkbench({ language: "en" });
  const modelBefore = structuredClone(state.model);
  const cameraBefore = structuredClone(state.camera);
  state.ui.setLocale("zh-TW");
  assert.equal(state.untouched.value, "unsaved value");
  assert.deepEqual(state.model, modelBefore);
  assert.deepEqual(state.camera, cameraBefore);
  assert.deepEqual(state.requests.map((request) => request.url), ["/api/preferences"]);
  assert.deepEqual(JSON.parse(state.requests[0].options.body), { locale: "zh-TW" });
});
