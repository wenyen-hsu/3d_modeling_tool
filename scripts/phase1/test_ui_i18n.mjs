import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import test from "node:test";
import vm from "node:vm";
import { validateSketchPattern } from "./static/sketch-pattern-controls.js";
import { createSolidPatternController } from "./static/solid-pattern-controls.js";
import { arcDefinition } from "./static/sketch-arc-controls.js";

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

function element(tagName, attributes = {}, value = "") {
  const attrs = new Map(Object.entries(attributes));
  return {
    tagName,
    value,
    textContent: "",
    getAttribute(name) { return attrs.has(name) ? attrs.get(name) : null; },
    setAttribute(name, next) { attrs.set(name, String(next)); },
    removeAttribute(name) { attrs.delete(name); },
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

test("linked sketch path hints include both arc modes and sketch choices list arc IDs", () => {
  const state = loadWorkbench();
  const hint = element('SPAN', { 'data-i18n': 'workbench.pattern_path_seed_hint' });
  state.elements.push(hint);
  for (const locale of ['en', 'zh-TW', 'en']) {
    state.ui.setLocale(locale);
    assert.match(hint.textContent, locale === 'en' ? /arcs \(both modes\)/ : /兩種模式的草圖圓弧/);
  }
  const panel = declaration(indexSource, 'function openSolidPatternPanel(op) {');
  const label = panel.match(/option.textContent = (.*);/)[1];
  const text = vm.runInNewContext(label, { node: { id: 'sketch1', params: { arcs: { 'quarter-arc': {} } } } });
  assert.equal(text, 'sketch1: quarter-arc');
});

test("constraint panel exposes and submits tangent line side for arcs in either selection order", async () => {
  const nodes = new Map();
  const get = (id) => { if (!nodes.has(id)) nodes.set(id, { value: '', addEventListener(_event, listener) { this.click = listener; } }); return nodes.get(id); };
  const fields = ['line-side', 'tangent-mode', 'dimension'].map((key) => ({ dataset: { sketchField: key }, hidden: true }));
  const calls = [];
  const state = vm.createContext({ document: { getElementById: get, querySelectorAll() { return fields; } },
    current: { sketch: { points: {}, lines: { line: {} }, circles: { circle: {} }, arcs: { arc: {}, otherArc: {} } } },
    sketchIds: () => get('sketch-entity-ids').value.split(',').filter(Boolean), sketchPick: [],
    sketchPost: async (payload) => calls.push(payload) });
  const prefix = 'document.getElementById("sketch-apply-constraint").addEventListener("click", async () => {';
  vm.runInContext(declaration(indexSource, 'function updateSketchConstraintFields() {') + '\n' + declaration(indexSource, prefix) + ');', state);
  get('sketch-constraint-kind').value = 'tangent';
  for (const pair of [['line', 'arc'], ['arc', 'line'], ['line', 'circle']]) {
    get('sketch-entity-ids').value = pair.join(',');
    state.updateSketchConstraintFields();
    assert.equal(fields[0].hidden, false); assert.equal(fields[1].hidden, true);
    for (const side of ['left', 'right']) {
      get('sketch-line-side').value = side;
      await get('sketch-apply-constraint').click();
      assert.equal(calls.at(-1).line_side, side);
      assert.equal(calls.at(-1).a, pair[0]); assert.equal(calls.at(-1).b, pair[1]);
    }
  }
  get('sketch-entity-ids').value = 'arc,otherArc';
  get('sketch-tangent-mode').value = 'internal';
  get('sketch-constraint-id').value = 'existing-tangent';
  state.updateSketchConstraintFields();
  assert.equal(fields[0].hidden, true); assert.equal(fields[1].hidden, false);
  await get('sketch-apply-constraint').click();
  assert.equal(calls.at(-1).mode, 'internal'); assert.equal(calls.at(-1).action, 'update_constraint');
  for (const ids of ['', 'line', 'line,missing']) {
    get('sketch-entity-ids').value = ids;
    state.updateSketchConstraintFields();
    assert.equal(fields[0].hidden, true);
  }
});

test("document replacement and changed sources invalidate creation panels, not unchanged refreshes or failed opens", async () => {
  const nodes = new Map();
  const get = (id) => {
    if (!nodes.has(id)) nodes.set(id, { hidden: false, value: '', options: [],
      replaceChildren() { this.options = []; }, addEventListener(event, listener) { this[event] = listener; } });
    return nodes.get(id);
  };
  const base = { active_body_id: 'body1', sketch: { node_id: 'sketch1' }, history: [{ id: 'sketch1', op: 'sketch', params: { points: { p: [0, 0] } } }],
    document_status: { name: 'same IDs', feature_count: 1 } };
  let failOpen = false;
  let response = base;
  const state = vm.createContext({ current: structuredClone(base), sketchEditorNodeId: 'sketch1', workbenchBusy: false, backupAvailable: true,
    profileNode: null, arcEditNode: null, sketchPick: [], sketchTool: null, sketchPending: [],
    document: { getElementById: get }, documentRecoveryButton: get('recover'),
    closeSolidPatternPanel() { get('solid-pattern-panel').hidden = true; },
    clearArcPreview() {}, cancelPressPull() {}, clearInterferenceResult() {}, clearStaticInterferenceResult() {},
    clearSketchConstraintEditor() {}, clearModelingFailures() {}, renderDocumentStatus() {}, setStatus() {}, surfaceFailure() {}, refreshBackupMetadata() {},
    setWorkbenchBusy(busy) { state.workbenchBusy = busy; },
    post: async () => structuredClone(response),
    postRawDocument: async () => { if (failOpen) throw new Error('invalid document'); return structuredClone(base); } });
  const show = declaration(indexSource, 'function show(mesh) {');
  const openPrefix = 'document.getElementById("open-document").addEventListener("change", async (event) => {';
  const resetPrefix = 'document.getElementById("reset").addEventListener("click", async () => {';
  const recoverPrefix = 'documentRecoveryButton.addEventListener("click", async () => {';
  vm.runInContext([
    declaration(indexSource, 'function creationPanelSource(mesh) {'),
    declaration(indexSource, 'function closeCreationPanels({ preserveSketchTool = false } = {}) {'),
    declaration(indexSource, 'function invalidateCreationPanels(mesh) {'),
    declaration(indexSource, 'function cancelArc() {'),
    declaration(indexSource, 'async function runHistoryAction(action) {'),
    show.slice(0, show.indexOf('renderBodies(mesh);')) + '}',
    ...[openPrefix, resetPrefix, recoverPrefix].map((prefix) => declaration(indexSource, prefix) + ');'),
  ].join('\n'), state);
  const panels = ['profile-panel', 'solid-pattern-panel', 'sketch-pattern-panel', 'arc-panel'];
  const reopen = () => {
    for (const id of panels) get(id).hidden = false;
    get('profile-regions').options = [{ value: 'old-region', selected: true }];
    state.profileNode = { id: 'old-extrude' }; state.arcEditNode = 'old-sketch';
    state.sketchTool = 'arc'; state.sketchPending = [[1, 2]];
  };
  const assertClosed = () => {
    for (const id of panels) assert.equal(get(id).hidden, true, id);
    assert.equal(get('profile-regions').options.length, 0);
    assert.equal(state.profileNode, null); assert.equal(state.arcEditNode, null);
    assert.equal(state.sketchTool, null); assert.equal(state.sketchPending.length, 0);
  };
  reopen();
  state.show({ ...structuredClone(base), document_status: { name: 'renamed' } });
  assert.equal(get('profile-panel').hidden, false);
  assert.equal(state.sketchTool, 'arc');
  for (const mesh of [
    { ...structuredClone(base), sketch: { node_id: 'sketch2' } },
    { ...structuredClone(base), history: [{ ...base.history[0], params: { points: { p: [5, 0] } } }] },
    { ...structuredClone(base), history: [{ ...base.history[0], query: { kind: 'changed-reference' } }] },
    { ...structuredClone(base), history: [], sketch: null },
    structuredClone(base),
  ]) {
    reopen(); state.show(mesh); assertClosed();
  }
  const event = () => ({ target: { files: [{ size: 10, arrayBuffer: async () => new ArrayBuffer(0) }], value: 'file' } });
  for (const action of [() => get('open-document').change(event()), () => get('reset').click(), () => get('recover').click()]) {
    state.current = structuredClone(base);
    reopen(); await action(); assertClosed();
  }
  for (const action of ['undo', 'redo']) {
    response = action === 'undo' ? { ...structuredClone(base), history: [], sketch: null } : base;
    reopen(); await state.runHistoryAction(action); assertClosed();
  }
  reopen(); failOpen = true;
  await get('open-document').change(event());
  assert.equal(get('profile-panel').hidden, false);
  assert.equal(state.profileNode.id, 'old-extrude');
  assert.equal(get('profile-regions').options[0].value, 'old-region');
  state.current = structuredClone(base); state.sketchTool = 'line'; state.sketchPending = [[1, 2]];
  state.show({ ...structuredClone(base), history: [{ ...base.history[0], params: { points: { p: [1, 0] } } }] });
  assert.equal(state.sketchTool, 'line'); assert.equal(state.sketchPending.length, 1);
});

test("profile region picker preserves selected fingerprints and translates creation and timeline choices", () => {
  const state = loadWorkbench();
  const regions = [
    { id: "outer", area: 87.433629, centroid_uv: [5, 5], default_selected: true },
    { id: "inner", area: 12.566371, centroid_uv: [5, 5], default_selected: false },
  ];
  const select = { options: [], replaceChildren() { this.options = []; }, appendChild(option) { this.options.push(option); state.elements.push(option); } };
  const selectors = new Map([['profile-regions', select], ...['panel', 'depth-angle', 'result-mode', 'error'].map((key) => [`profile-${key}`, element('DIV')])]);
  const context = vm.createContext({ workbenchUI: state.ui, workbenchBusy: false, profileOperation: "sketch_extrude", profileNode: null,
    current: { sketch: { regions } }, document: { getElementById(id) { return selectors.get(id); }, createElement(tag) { return element(tag.toUpperCase()); } },
  });
  vm.runInContext(["function setOptionText(element, key, params = {}) {", "function setText(element, key, params = {}) {",
    "function populateRegionOptions(select, regions, selected) {", "function renderProfileError(sketch) {", "function openProfilePanel(op, node = null) {"].map((signature) => declaration(indexSource, signature)).join('\n'), context);
  vm.runInContext("openProfilePanel('sketch_extrude')", context);
  assert.deepEqual(select.options.map((option) => [option.value, option.selected]), [["outer", true], ["inner", false]]);
  context.node = { id: "feature", params: { region_ids: ["inner"], distance: 2, result_mode: "fused" }, profile_summary: { regions } };
  vm.runInContext("openProfilePanel('sketch_extrude', node)", context);
  for (const locale of ['en', 'zh-TW', 'en']) {
    state.ui.setLocale(locale);
    assert.equal(select.options[0].textContent, state.ui.t('workbench.profile_region_option', { index: 1, area: '87.433629' }));
    assert.ok(select.options.every((option) => !option.textContent.includes('[object Object]')));
    assert.deepEqual(select.options.map((option) => option.selected), [false, true]);
  }
  context.current = { sketch: { regions: [], region_error: 'open contour' } };
  vm.runInContext("openProfilePanel('sketch_revolve')", context);
  assert.equal(select.options.length, 0);
  assert.equal(selectors.get('profile-error').textContent, 'open contour');
});

test("Sketch Regions heading, hint and specific contour errors translate live and survive Apply rejection", async () => {
  const state = loadWorkbench({ language: "zh-TW" });
  const markup = indexSource.match(/<section\b[^>]*id="profile-panel"[\s\S]*?<\/section>/)[0];
  assert.match(markup, /<h2>\s*<span data-i18n="workbench.profile_regions">/);
  assert.match(markup, /<p class="hint">\s*<span data-i18n="workbench.profile_hint">/);
  assert.match(markup, /<span id="profile-error"><\/span>/);
  const labels = Array.from(markup.matchAll(/<span data-i18n="(workbench\.profile_[^"]+)">/g),
    (match) => element("SPAN", { "data-i18n": match[1] }));
  const error = element("SPAN");
  state.elements.push(...labels, error);
  const select = { options: [], replaceChildren() { this.options = []; }, appendChild(option) { this.options.push(option); },
    get selectedOptions() { return this.options.filter((option) => option.selected); } };
  const selectors = new Map([['profile-regions', select], ['profile-error', error],
    ...['panel', 'depth-angle', 'result-mode'].map((key) => [`profile-${key}`, element('DIV')])]);
  selectors.get('profile-depth-angle').valueAsNumber = 4;
  const requests = [];
  const invalid = { regions: [], region_error: 'sketch has an open contour or zero-area profile' };
  const context = vm.createContext({ workbenchUI: state.ui, workbenchBusy: false, profileOperation: 'sketch_extrude', profileNode: null,
    current: { sketch: invalid }, node: { id: 'feature', params: {}, profile_summary: invalid },
    document: { getElementById(id) { return selectors.get(id); }, createElement(tag) { return element(tag.toUpperCase()); } },
    apply: async (op, args) => requests.push({ op, args }), editNode: async (id, args) => requests.push({ id, args }),
  });
  vm.runInContext(['function setOptionText(element, key, params = {}) {', 'function setText(element, key, params = {}) {',
    'function populateRegionOptions(select, regions, selected) {', 'function renderProfileError(sketch) {',
    'function openProfilePanel(op, node = null) {', 'async function submitProfile() {'].map((signature) => declaration(indexSource, signature)).join('\n'), context);
  for (const editing of [false, true]) {
    vm.runInContext(`openProfilePanel('sketch_extrude', ${editing ? 'node' : 'null'})`, context);
    for (const locale of ['zh-TW', 'en', 'zh-TW']) {
      state.ui.setLocale(locale);
      for (const label of labels) assert.equal(label.textContent, state.ui.t(label.getAttribute('data-i18n')));
      assert.equal(labels[0].textContent, locale === 'zh-TW' ? '草圖區域' : 'Sketch regions');
      assert.equal(error.textContent, locale === 'zh-TW' ? '草圖含有未封閉的輪廓或零面積的輪廓。' : 'Sketch has an open contour or zero-area profile.');
      const reason = error.textContent;
      await vm.runInContext('submitProfile()', context);
      assert.equal(error.textContent, reason);
      assert.equal(requests.length, 0);
    }
  }
  for (const [sketch, key] of [[undefined, 'profile_missing_sketch'],
    [{ regions: [], region_error: 'sketch has no closed profile regions' }, 'profile_no_closed_regions'],
    [{ regions: [], region_error: null }, 'profile_select_region']]) {
    context.current = { sketch };
    vm.runInContext("openProfilePanel('sketch_extrude')", context);
    await vm.runInContext('submitProfile()', context);
    for (const locale of ['en', 'zh-TW']) {
      state.ui.setLocale(locale);
      assert.equal(error.textContent, state.ui.t(`workbench.${key}`));
    }
    assert.equal(requests.length, 0);
  }
  context.current = { sketch: { regions: [], region_error: 'native diagnostic' } };
  vm.runInContext("openProfilePanel('sketch_extrude')", context);
  await vm.runInContext('submitProfile()', context);
  state.ui.setLocale('en');
  assert.equal(error.textContent, 'native diagnostic');
  context.current = { sketch: { regions: [{ id: 'region-1', area: 1, centroid_uv: [0, 0], default_selected: true }] } };
  vm.runInContext("openProfilePanel('sketch_extrude')", context);
  await vm.runInContext('submitProfile()', context);
  assert.equal(error.textContent, '');
  assert.deepEqual(JSON.parse(JSON.stringify(requests)), [{ op: 'sketch_extrude', args: { region_ids: ['region-1'], result_mode: 'separate', distance: 4 } }]);
});

test("structured server rejections translate in active panels, timeline edits and status", async () => {
  const state = loadWorkbench();
  function dom(tag) {
    const node = element(tag.toUpperCase());
    node.dataset = {};
    node.children = [];
    node.appendChild = (child) => node.children.push(child);
    node.addEventListener = () => {};
    Object.defineProperty(node, 'innerHTML', { set() { node.children = []; } });
    state.elements.push(node);
    return node;
  }
  const ids = new Map(['history', 'solid-pattern-panel', 'profile-panel', 'sketch-pattern-panel'].map((id) => [id, dom('div')]));
  for (const id of ['solid-pattern-error', 'profile-error', 'skpat-error']) ids.set(id, dom('span'));
  const status = dom('span');
  const row = { id: 'pattern', op: 'pattern_feature', params: { count: 2 }, editable: ['count'] };
  const payload = { ok: false, positions: [], history: [row], code: 'feature_pattern_rejected', sketch_diagnostics: { conflict_constraint_ids: ['unrelated'] },
    error: 'feature pattern instance 3 (fillet): edge fingerprint is missing, ambiguous, or stale',
    params: { instance: 3, feature_type: 'fillet', reason_code: 'edge_fingerprint_stale', operation: 'pattern_feature', node_id: 'pattern', edit_node_id: 'pattern' } };
  const failures = new Map();
  let reject = true;
  const context = vm.createContext({ workbenchUI: state.ui, modelingFailures: failures, current: { history: [row] }, statusText: status,
    operationMessages: { pattern_feature: 'workbench.feature_pattern' }, parameterMessages: { count: 'workbench.count' }, historyParameterDefaults: {},
    document: { getElementById(id) { return ids.get(id); }, createElement: dom },
    cancelPressPull() {}, setWorkbenchBusy() {}, operationLabel: (op) => op,
    post: async () => {
      if (!reject) return { ok: true, history: [row] };
      const error = new Error(payload.error); error.payload = payload; throw error;
    },
    show(data) { context.current = data; context.renderHistory(data.history); },
  });
  vm.runInContext(['function setText(element, key, params = {}) {', 'function setTranslatedAttribute(element, attribute, key, params = {}) {',
    'function setStatus(key, params = {}) {', 'function fieldValue(node, key) {', 'function renderHistory(nodes) {',
    'function clearModelingFailures() {', 'function renderModelingFailure(data) {', 'function surfaceFailure(data, fallback) {', 'async function apply(op, args) {',
    'async function editNode(id, params) {'].map((signature) => declaration(indexSource, signature)).join('\n'), context);
  await vm.runInContext("editNode('pattern', {count: 4})", context);
  for (const locale of ['zh-TW', 'en', 'zh-TW']) {
    state.ui.setLocale(locale);
    const panel = ids.get('solid-pattern-error').textContent;
    const timeline = ids.get('history').children[0].children.find((child) => child.className === 'error modeling-error').textContent;
    assert.equal(timeline, panel);
    assert.ok(status.textContent.includes(panel));
    assert.match(panel, /3/);
    assert.ok(panel.includes(locale === 'zh-TW' ? '圓角' : 'Fillet'));
    assert.ok(panel.includes(locale === 'zh-TW' ? '邊線指紋遺失、不明確或已失效' : 'edge fingerprint is missing, ambiguous, or stale'));
    assert.ok(!panel.includes('[object Object]'));
  }
  for (const [code, operation, reason, target] of [
    ['construction_pattern_rejected', 'pattern_construction', 'invalid_count', 'solid-pattern-error'],
    ['sketch_region_rejected', 'sketch_extrude', 'invalid_region_selection', 'profile-error'],
    ['sketch_pattern_rejected', 'sketch_pattern', 'invalid_direction', 'skpat-error'],
  ]) {
    Object.assign(payload, { code, params: { operation, reason_code: reason } });
    await vm.runInContext(`apply('${operation}', {})`, context);
    const expected = state.ui.modelingFailureMessage(payload);
    for (const locale of ['en', 'zh-TW']) {
      state.ui.setLocale(locale);
      assert.equal(ids.get(target).textContent, state.ui.t(expected.key, expected.params));
      assert.ok(status.textContent.includes(ids.get(target).textContent));
    }
    assert.equal(failures.size, 0);
  }
  assert.equal(state.ui.modelingFailureMessage({ code: 'unknown' }), null);
  assert.equal(state.ui.modelingFailureMessage({ code: {} }), null);
  const fallback = state.ui.documentFailureStatus({ error: 'Legacy English diagnostic' });
  assert.ok(state.ui.t(fallback.key, fallback.params).includes('Legacy English diagnostic'));
  const generic = state.ui.modelingFailureMessage({ code: 'feature_pattern_rejected', params: null });
  assert.ok(!state.ui.t(generic.key, generic.params).includes('undefined'));
  reject = false;
  await vm.runInContext("editNode('pattern', {count: 2})", context);
  assert.equal(failures.size, 0);
  for (const id of ['solid-pattern-error', 'profile-error', 'skpat-error']) assert.equal(ids.get(id).textContent, '');
  assert.ok(!ids.get('history').children[0].children.some((child) => child.className === 'error modeling-error'));
});

test("feature panel filters eligible same-body seeds and switches layouts with translated options", () => {
  const state = loadWorkbench();
  const selectors = new Map();
  const type = element("SELECT", {}, "all");
  const layout = element("SELECT", {}, "linear");
  const seeds = { options: [], replaceChildren() { this.options = []; }, appendChild(option) { this.options.push(option); state.elements.push(option); } };
  selectors.set("feature-pattern-type", type);
  selectors.set("feature-pattern-layout", layout);
  selectors.set("feature-pattern-seed", seeds);
  const linear = { hidden: false };
  selectors.set("feature-pattern-linear", linear);
  const constructionLayout = element("SELECT", {}, "linear");
  selectors.set("construction-pattern-layout", constructionLayout);
  selectors.set("construction-pattern-linear", { hidden: false });
  selectors.set("construction-pattern-axis-row", { hidden: true });
  const sections = ["pattern_feature", "pattern_construction", "pattern_rect", "pattern_circ", "pattern_path", "mirror"].map((op) => ({ dataset: { patternFields: op }, hidden: true }));
  const history = [
    ...["hole", "press_pull", "fillet", "chamfer"].map((op, i) => ({ id: `n${i}`, op, params: { body_id: "body" } })),
    { id: "extrude", op: "extrude", params: { body_id: "body", operation: "cut" } },
    { id: "sketch_extrude", op: "sketch_extrude", params: { body_id: "body", operation: "join" } },
    { id: "foreign", op: "hole", params: { body_id: "other" } },
    { id: "unsupported", op: "shell", params: { body_id: "body" } },
    { id: "new", op: "extrude", params: { body_id: "body" } },
  ];
  const context = vm.createContext({ workbenchUI: state.ui, solidPatternOperation: "pattern_feature",
    operationLabel: (op) => ({ $message: `workbench.${op === "sketch_extrude" ? "extrude_sketch" : op}` }),
    current: { active_body_id: "body", history }, solidPatternForm: { querySelectorAll() { return sections; } },
    document: { getElementById(id) { return selectors.get(id); }, createElement(tag) { return element(tag.toUpperCase()); } },
  });
  vm.runInContext([
    "function setOptionText(element, key, params = {}) {", "function featureLayoutOperation() {",
    "function updateFeatureLayout() {", "function populateFeatureSeeds() {",
  ].map((signature) => declaration(indexSource, signature)).join("\n"), context);
  vm.runInContext("populateFeatureSeeds()", context);
  assert.equal(seeds.options.length, 6);
  for (const locale of ["en", "zh-TW", "en"]) {
    state.ui.setLocale(locale);
    assert.ok(seeds.options.every((option) => !option.textContent.includes("[object Object]")));
    assert.equal(seeds.options[0].textContent, `n0 · ${state.ui.t("workbench.hole")}`);
  }
  type.value = "fillet";
  vm.runInContext("populateFeatureSeeds()", context);
  assert.deepEqual(seeds.options.map((option) => option.value), ["n2"]);
  for (const [value, expected] of [["linear", "pattern_feature"], ["rectangular", "pattern_rect"], ["circular", "pattern_circ"], ["path", "pattern_path"]]) {
    layout.value = value;
    vm.runInContext("updateFeatureLayout()", context);
    assert.equal(vm.runInContext("featureLayoutOperation()", context), expected);
    assert.equal(linear.hidden, value !== "linear");
    assert.deepEqual(sections.filter((section) => !section.hidden).map((section) => section.dataset.patternFields),
      value === "linear" ? ["pattern_feature"] : ["pattern_feature", expected]);
    assert.ok(state.ui.t(`workbench.feature_layout_${value}`).length > 0);
  }
  context.solidPatternOperation = "pattern_construction";
  for (const [value, expected] of [["linear", "pattern_construction"], ["circular", "pattern_circ"], ["path", "pattern_path"]]) {
    constructionLayout.value = value;
    vm.runInContext("updateFeatureLayout()", context);
    assert.equal(vm.runInContext("featureLayoutOperation()", context), expected);
    assert.equal(selectors.get("construction-pattern-linear").hidden, value !== "linear");
    assert.equal(selectors.get("construction-pattern-axis-row").hidden, value !== "circular");
    assert.deepEqual(sections.filter((section) => !section.hidden).map((section) => section.dataset.patternFields),
      value === "linear" ? ["pattern_construction"] : ["pattern_construction", expected]);
  }
});

test("path orientation uses its own create and timeline labels independently of feature compute labels", () => {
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
    ["en", ["Keep source orientation", "Follow path direction"], "Copy seed tool"],
    ["zh-TW", ["維持來源方向", "沿路徑方向"], "複製來源工具"],
    ["en", ["Keep source orientation", "Follow path direction"], "Copy seed tool"],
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

test("arc toolbar controller creates, edits and cancels both modes with localized failures", async () => {
  const workbench = loadWorkbench();
  const nodes = new Map();
  const get = (id) => {
    if (!nodes.has(id)) {
      const node = element('INPUT', {}, ''); node.hidden = false; node.children = [];
      node.replaceChildren = (...children) => { node.children = children; }; node.appendChild = (child) => node.children.push(child);
      nodes.set(id, node); workbench.elements.push(node);
    }
    return nodes.get(id);
  };
  const calls = [];
  const state = vm.createContext({ document: { getElementById: get }, workbenchUI: workbench.ui, arcDefinition,
    Option: function (text, value) { Object.assign(this, element('OPTION', {}, value)); this.textContent = text; },
    sketchPost: async (body) => { calls.push(body); return { ok: true }; },
    setStatus() {}, localized: (key, params = {}) => ({ key, params }),
    workbenchBusy: false, current: { sketch: { points: {}, arcs: {} } }, arcPreview: null, arcEditNode: null, sketchPending: [], sketchTool: null,
    modelingFailures: new Map(), renderHistory() {} });
  vm.runInContext([declaration(indexSource, 'function setText(element, key, params = {}) {'),
    declaration(indexSource, 'function renderModelingFailure(data) {'),
    ...['function clearArcPreview() {', 'function arcLabels() {', 'function arcSketch() {', 'function loadArcDefinition() {', 'function openArcEditor(node) {', 'function renderArcTools(mesh) {', 'function startArc(mode) {', 'async function submitArc(points) {', 'function cancelArc() {'].map((prefix) => declaration(indexSource, prefix))].join('\n'), state);
  for (const mode of ['three_point', 'center_start_end']) {
    state.startArc(mode);
    assert.equal(state.sketchTool, 'arc');
    assert.equal(get('arc-panel').hidden, false);
    const points = mode === 'three_point' ? [[5, 0], [0, 5], [-5, 0]] : [[0, 0], [5, 0], [0, 5]];
    await state.submitArc(points);
    assert.equal(calls.at(-1).action, 'arc'); assert.equal(calls.at(-1).mode, mode);
    get('arc-edit').value = 'saved-arc';
    await state.submitArc(points);
    assert.equal(calls.at(-1).action, 'update_arc'); assert.equal(calls.at(-1).id, 'saved-arc');
    state.cancelArc(); assert.equal(state.sketchTool, null); assert.equal(get('arc-panel').hidden, true);
  }
  for (const locale of ['en', 'zh-TW']) {
    workbench.ui.setLocale(locale); state.startArc('three_point');
    await state.submitArc([[0, 0], [1, 1], [2, 2]]);
    assert.equal(get('arc-error').textContent, workbench.ui.t('workbench.modeling_reason_invalid_arc'));
    assert.equal(get('arc-point-0').textContent, workbench.ui.t('workbench.arc_start'));
    for (const [code, reason] of [['sketch_arc_rejected', 'invalid_arc'], ['path_pattern_rejected', 'invalid_banking']]) {
      const message = workbench.ui.modelingFailureMessage({ code, params: { reason_code: reason } });
      const text = workbench.ui.t(message.key, message.params);
      assert.ok(!text.includes('[object Object]')); assert.ok(text.includes(workbench.ui.t(`workbench.modeling_reason_${reason}`)));
    }
  }
  const source = { id: 'historic-sketch', op: 'sketch', params: { points: { a: [0, 0], b: [5, 0], c: [0, 5] }, arcs: { saved: { points: ['a', 'b', 'c'], mode: 'center_start_end' } } } };
  state.current.history = [source]; state.openArcEditor(source);
  assert.equal(get('arc-mode').value, 'center_start_end'); assert.equal(get('arc-1-u').value, 5);
  await state.submitArc([[0, 0], [6, 0], [0, 6]]);
  assert.equal(calls.at(-1).node_id, source.id);
  state.renderModelingFailure({ code: 'sketch_region_rejected', params: { edit_node_id: source.id, editor: 'sketch_arc', reason_code: 'open_profile' } });
  assert.ok(get('arc-error').textContent.includes(workbench.ui.t('workbench.modeling_reason_open_profile')));
  assert.ok(state.modelingFailures.has(source.id));
  state.workbenchBusy = true; state.renderArcTools(state.current);
  assert.equal(get('sk-arc-three').disabled, true);
  state.workbenchBusy = false; state.renderArcTools(state.current);
  assert.equal(get('sk-arc-three').disabled, false);
  state.current = { assembly: {} }; state.renderArcTools(state.current);
  assert.equal(get('sk-arc-three').disabled, true);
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
