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
const SheetMetal = require("./static/sheet-metal.js");

const moduleSource = readFileSync(
  fileURLToPath(new URL("./static/ui-i18n.js", import.meta.url)),
  "utf8"
);
const indexSource = readFileSync(
  fileURLToPath(new URL("./static/index.html", import.meta.url)),
  "utf8"
);
const analysisSource = readFileSync(
  fileURLToPath(new URL("./static/brep-analysis.js", import.meta.url)),
  "utf8"
);
const formSource = readFileSync(
  fileURLToPath(new URL("./static/form.js", import.meta.url)),
  "utf8"
);

test("mesh import reasons translate recursively and preserve unknown diagnostics", () => {
  const {ui, elements} = loadWorkbench();
  const status = element("DIV");
  elements.push(status);
  const context = vm.createContext({workbenchUI:ui});
  vm.runInContext([declaration(indexSource, "function localized(key, params = {}) {"),
    declaration(indexSource, "function meshImportReason(message) {"),
    declaration(indexSource, "function setText(element, key, params = {}) {")].join("\n"), context);
  for (const [diagnostic, en, zh] of [
    ["supported mesh formats are STL, OBJ, and 3MF", "Supported mesh formats are STL, OBJ, and 3MF.", "支援的網格格式為 STL、OBJ 與 3MF。"],
    ["select mm, cm, m, in, ft, or file units for a 3MF", "Choose mm, cm, m, in, or ft. Only 3MF files support file units.", "請選擇 mm、cm、m、in 或 ft。只有 3MF 檔案支援使用檔案單位。"],
  ]) {
    context.setText(status,"workbench.mesh_import_failed",{reason:context.meshImportReason(diagnostic)});
    for (const locale of ["en","zh-TW","en"]) {
      ui.setLocale(locale);
      assert.equal(status.textContent, locale==="en" ? "Mesh import failed: "+en : "網格匯入失敗："+zh);
    }
  }
  for (const reason of ["", "Unexpected facet 42", undefined]) assert.equal(context.meshImportReason(reason),reason);
});

test("sheet-metal completion, failure and cleared status follow locale changes", async () => {
  const {ui, elements} = loadWorkbench();
  const sheet = require("./static/sheet-metal.js");
  ui.registerMessages("sheetmetal",sheet.messages);
  const status = element("P");
  elements.push(status);
  const context = vm.createContext({workbenchUI:ui, workbenchBusy:false,
    document:{getElementById:()=>status}, SheetMetal:{buildArgs:()=>({})},
    smFormValues:()=>({}), apply:async()=>({ok:true}), setStatus() {}});
  vm.runInContext([declaration(indexSource,"function setText(element, key, params = {}) {"),
    declaration(indexSource,"function smFailure(error) {"),
    declaration(indexSource,"async function smSubmit(form, edit = false) {")].join("\n"),context);
  await context.smSubmit({dataset:{smOp:"sm_rule"}});
  for (const locale of ["zh-TW","en"]) {
    ui.setLocale(locale);
    assert.equal(status.textContent,ui.t("sheetmetal.success"));
  }
  context.smFailure("diagnostic");
  ui.setLocale("zh-TW");
  assert.equal(status.textContent,ui.t("sheetmetal.rejected",{error:"diagnostic"}));
  context.setText(status,"");
  ui.setLocale("en");
  assert.equal(status.textContent,"");
});

test("narrow workbench panels reserve usable fields and wrapping labels", () => {
  const css = indexSource.match(/<style>([\s\S]*?)<\/style>/)[1];
  assert.match(css, /external-component-heading"\]\s+label,[\s\S]*?#hole-form label, #sheet-metal-panel label\s*\{\s*grid-template-columns: minmax\(0, 1fr\)/);
  assert.match(css, /#hole-form \.field-row\s*\{\s*grid-template-columns: repeat\(2, minmax\(0, 1fr\)\)/);
  assert.match(css, /external-component-heading"\]\s+button\s*\{\s*white-space: normal; overflow-wrap: anywhere/);
  assert.match(css, /#hole-form input, #sheet-metal-panel input, #sheet-metal-panel select\s*\{\s*box-sizing: border-box/);
  assert.match(css, /"PingFang TC", "Heiti TC", "Noto Sans CJK TC", "Microsoft JhengHei", ui-sans-serif/);
});

test("independent-body dimensions stack above usable inputs and sidebar checkboxes do not overflow", () => {
  const css = indexSource.match(/<style>([\s\S]*?)<\/style>/)[1];
  assert.match(css, /\.workbench-panel \.body-fields\s*\{\s*grid-template-columns: repeat\(auto-fit, minmax\(60px, 1fr\)\)/);
  assert.match(css, /\.body-fields label\s*\{\s*display: grid; grid-template-columns: minmax\(0, 1fr\); gap: 3px/);
  assert.match(css, /\.workbench-panel input, \.workbench-panel select, \.workbench-panel textarea\s*\{\s*box-sizing: border-box/);
  assert.match(css, /\.workbench-panel input\[type=checkbox\]\s*\{\s*width: auto; justify-self: start/);
  for (const id of ["box-body-fields", "cylinder-body-fields"]) {
    assert.match(indexSource, new RegExp(`id="${id}" class="field-row body-fields"`));
  }
});

test("sidebar pickers stack to show selected text and empty-list placeholders at full panel width", () => {
  const css = indexSource.match(/<style>([\s\S]*?)<\/style>/)[1];
  assert.match(css, /\.workbench-panel label:has\(> select\)\s*\{\s*grid-template-columns: minmax\(0, 1fr\); gap: 3px; min-width: 0/);
  assert.match(indexSource, /<section id="mesh-tools-panel" class="workbench-panel"/);
  assert.match(indexSource, /<label><span[^>]*>Command<\/span><select id="mesh-command"/);
  assert.match(indexSource, /input\.multiple = field\.type === "tools" \|\| field\.type === "groups"/);
  assert.match(indexSource, /label\.appendChild\(input\);\s*fields\.appendChild\(label\)/);
});

test("native file and numeric controls reserve full-width tracks for browser-owned text and decimal values", () => {
  const css = indexSource.match(/<style>([\s\S]*?)<\/style>/)[1];
  assert.match(css, /\.workbench-panel label:has\(> input\[type=file\]\),\s*\.workbench-panel label:has\(> input\[type=number\]\)\s*\{\s*grid-template-columns: minmax\(0, 1fr\); gap: 3px; min-width: 0/);
  for (const id of ["insert-file", "canvas-file", "texture-file", "link-file"]) {
    assert.match(indexSource, new RegExp(`id="${id}" type="file"`));
  }
  for (const id of ["arc-1-u", "arc-1-v"]) {
    assert.match(indexSource, new RegExp(`id="${id}" type="number"`));
  }
});

test("Form checkboxes cancel native margins and catalog identifiers wrap inside the sidebar", () => {
  assert.match(indexSource, /#form-panel input\[type=checkbox\]\s*\{ width: auto; margin: 0; justify-self: start;/);
  assert.match(indexSource, /#link-components li, #link-identity\s*\{ white-space: pre-wrap; overflow-wrap: anywhere; min-width: 0;/);
  assert.match(indexSource, /ref.catalog && !ref.linked \? "catalog_snapshot" : ref.linked \? "active_link" : "broken_link"/);
  const { ui } = loadWorkbench();
  for (const locale of ["en", "zh-TW"]) {
    ui.setLocale(locale);
    assert.notEqual(ui.t("workbench.catalog_snapshot"), ui.t("workbench.broken_link"));
    assert.equal(ui.t("workbench.catalog_snapshot"), locale === "en" ? "Unlinked catalog snapshot" : "未連結的目錄快照");
  }
});

test("catalog snapshots, broken links and active links retranslate without rebuilding rows", () => {
  const workbench = loadWorkbench();
  const { ui } = workbench;
  const fields = new Map();
  const createElement = (tagName) => {
    const node = element(tagName);
    node.children = [];
    node.appendChild = (child) => node.children.push(child);
    node.append = (...children) => node.children.push(...children);
    node.replaceChildren = (...children) => { node.children = children; };
    workbench.elements.push(node);
    return node;
  };
  const field = (id) => {
    if (!fields.has(id)) {
      const node = createElement("DIV");
      node.selectedOptions = [];
      fields.set(id, node);
    }
    return fields.get(id);
  };
  const context = vm.createContext({ field, workbenchUI: ui, decimal: (value) => value,
    showPanelResult: (id, message) => { field(id).textContent = message; },
    document: { createElement }, Option: function (text, value, _defaultSelected, selected) {
      this.textContent = text;
      this.value = value;
      this.selected = selected;
    } });
  vm.runInContext([declaration(indexSource, "function setText(element, key, params = {}) {"),
    declaration(indexSource, "function renderLinkAndStackPanels(mesh) {")].join("\n"), context);
  const parts = [
    { id: "CAT", external: { catalog: {}, linked: false, source_id: "a".repeat(64), body_id: "n42", revision: "rev" } },
    { id: "BROKEN", external: { linked: false, source_id: "source", body_id: "n1", revision: "rev" } },
    { id: "LIVE", external: { linked: true, source_id: "source", body_id: "n2", revision: "rev" } },
  ];
  const list = field("link-components");
  const assertStatusLocale = (rows, locale) => {
    const keys = ["catalog_snapshot", "broken_link", "active_link"];
    assert.deepEqual(rows.map((row) => row.children[1].textContent), keys.map((key) => {
      ui.setLocale(locale);
      return ui.t(`workbench.${key}`);
    }));
  };
  ui.setLocale("en");
  context.renderLinkAndStackPanels({ document: { components: parts } });
  const rows = [...list.children];
  assertStatusLocale(rows, "en");
  assert.equal(rows[0].children[0].textContent, "CAT: ");
  assert.match(rows[0].children[2].textContent, /a{64} \/ n42 · rev/);
  const selected = { value: "LIVE" };
  field("stack-bolt").selectedOptions = [selected];
  field("stack-bolt").value = "LIVE";
  field("link-parent").value = "parent-draft";
  for (const locale of ["zh-TW", "en"]) {
    ui.setLocale(locale);
    assertStatusLocale(rows, locale);
    rows.forEach((row, index) => assert.equal(list.children[index], row));
    assert.equal(field("stack-bolt").selectedOptions[0], selected);
    assert.equal(field("stack-bolt").value, "LIVE");
    assert.equal(field("link-parent").value, "parent-draft");
  }
  ui.setLocale("zh-TW");
  context.renderLinkAndStackPanels({ document: { components: parts } });
  const chineseRows = [...list.children];
  assertStatusLocale(chineseRows, "zh-TW");
  ui.setLocale("en");
  assertStatusLocale(chineseRows, "en");
  chineseRows.forEach((row, index) => assert.equal(list.children[index], row));
  assert.equal(field("stack-bolt").selectedOptions[0], selected);
  assert.equal(field("stack-bolt").value, "LIVE");
  assert.equal(field("link-parent").value, "parent-draft");
  context.renderLinkAndStackPanels({});
  assert.equal(list.children.length, 0);
});

test("native and Optimized rejection codes localize reasons, preserve entity ids and safely handle unknown metadata", () => {
  const { ui } = loadWorkbench();
  for (const locale of ["en", "zh-TW"]) {
    ui.setLocale(locale);
    for (const [code, params] of [
      ["native_feature_rejected", { operation: "surface_reverse_normal", reason_code: "surface_body_required", entity_id: "n116", body_kind: "solid" }],
      ["native_feature_rejected", { operation: "surface_continuity_patch", reason_code: "surface_face_unavailable", entity_id: "F5" }],
      ["native_feature_rejected", { operation: "surface_continuity_patch", reason_code: "surface_boundary_gap", limit: "1e-06" }],
      ["native_feature_rejected", { operation: "surface_continuity_patch", reason_code: "surface_boundary_angle", limit: "0.0001" }],
      ["native_feature_rejected", { operation: "surface_reverse_normal", reason_code: "surface_normal_undefined" }],
      ["native_feature_rejected", { operation: "surface_untrim", reason_code: "surface_untrim_edge_mismatch" }],
      ["native_feature_rejected", { reason_code: "surface_body_required", entity_id: "n42", body_kind: "solid" }],
      ["native_feature_rejected", { reason_code: "surface_body_required", entity_id: "n9", body_kind: "curve" }],
      ["feature_pattern_rejected", { reason_code: "optimized_termination" }],
      ["native_feature_rejected", { reason_code: "invalid_number" }],
      ["native_feature_rejected", { reason_code: "unrecognized" }],
      ["native_feature_rejected", null],
    ]) {
      const message = ui.modelingFailureMessage({ code, params, error: "Do not display this English backend diagnostic" });
      const text = ui.t(message.key, message.params);
      assert.ok(!/\[object Object\]|Do not display/.test(text));
      if (params?.reason_code !== "surface_normal_undefined") assert.ok(!/\bundefined\b/.test(text));
      if (params?.entity_id) assert.ok(text.includes(params.entity_id));
      if (locale === "en" && params?.operation === "surface_reverse_normal" && params?.reason_code === "surface_body_required") {
        assert.ok(text.includes("surface_reverse_normal requires surface bodies; n116 is a solid"));
      }
      if (locale === "en" && params?.reason_code === "surface_face_unavailable") {
        assert.ok(text.includes("continuity patch source face F5 is unavailable"));
      }
      if (locale === "en" && params?.reason_code === "surface_boundary_gap") {
        assert.ok(text.includes("patch boundary position gap exceeds 1e-06 mm"));
      }
      if (locale === "en" && params?.reason_code === "surface_boundary_angle") {
        assert.ok(text.includes("patch boundary tangent angle exceeds 0.0001 rad"));
      }
      if (locale === "en" && params?.reason_code === "surface_normal_undefined") {
        assert.ok(text.includes("surface normal is undefined (degenerate surface)"));
      }
      if (locale === "en" && params?.reason_code === "surface_untrim_edge_mismatch") {
        assert.ok(text.includes("selected edge does not belong to the untrim source surface"));
      }
      if (locale === "zh-TW") assert.ok(!/[A-Za-z]{3,}/.test(text), text);
      if (params?.reason_code === "optimized_termination") assert.ok(text.includes(locale === "en" ? "fixed-distance" : "固定距離"));
    }
  }
});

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
    filterState: { enabled_kinds: ["feature"] }, current: null,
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

test("mixed solid/sheet bodies group by kind and show localized area instead of a manifold warning", () => {
  const { ui } = loadWorkbench();
  function node(tag) {
    return { tag, value: "", children: [], textContent: "", classList: { toggle() {} },
      appendChild(child) { this.children.push(child); }, append(...children) { this.children.push(...children); },
      replaceChildren() { this.children = []; }, addEventListener(name, listener) { this[name] = listener; },
      querySelectorAll() { return this.children.flatMap((child) => child.children || []).filter((child) => child.type === "checkbox"); },
    };
  }
  const nodes = Object.fromEntries(["body-list", "combine-target", "combine-tools", "combine-apply"].map((id) => [id, node("div")]));
  let selected;
  const context = { document: { createElement: node, getElementById: (id) => nodes[id] }, workbenchUI: ui, BodyCombine,
    combineToolSelection: new Set(), operationLabel: (op) => op, localized: (key) => ui.t(key),
    selectBody: (id) => { selected = id; }, setText: (node, key, params) => { node.textContent = ui.t(key, params); },
    setOptionText: (node, key, params) => { node.textContent = ui.t(key, params); },
  };
  vm.createContext(context);
  vm.runInContext([declaration(indexSource, "function bodyPresentation(body, activeBodyId) {"),
    declaration(indexSource, "function geometryStatus(mesh, details) {"),
    declaration(indexSource, "function renderBodies(mesh) {")].join("\n"), context);
  const sheet = { id: "s2", op: "surface_extrude", kind: "sheet", mesh: { kind: "sheet", volume: 0, geometry_measurement: { area_mm2: 100 } } };
  const solid = { id: "s1", op: "box", mesh: { volume: 1000 } };
  const payload = { bodies: [solid, sheet], active_body_id: "s2" };
  for (const locale of ["en", "zh-TW"]) {
    ui.setLocale(locale); context.renderBodies(payload);
    const [solids, surfaces] = nodes["body-list"].children;
    assert.equal(solids.children[0].textContent, locale === "en" ? "Solid bodies" : "實體主體");
    assert.equal(surfaces.children[0].textContent, locale === "en" ? "Surface bodies" : "曲面主體");
    assert.match(surfaces.children[1].textContent, /100\.000 mm²/);
    assert.doesNotMatch(surfaces.children[1].textContent, /mm³/);
    surfaces.children[1].click(); assert.equal(selected, "s2");
    const status = context.geometryStatus({ ...sheet.mesh, op: sheet.op, faces: 1, manifold: false, backend: "occt" }, []);
    const text = ui.t(status.key, status.params);
    assert.match(text, /100\.000 mm²/); assert.doesNotMatch(text, /not manifold|非流形|mm³/);
    const solidStatus = context.geometryStatus({ ...solid.mesh, op: "box", faces: 6, manifold: true, backend: "occt" }, []);
    assert.match(ui.t(solidStatus.key, solidStatus.params), /1000\.000 mm³/);
  }
  context.renderBodies({ bodies: [], active_body_id: null });
  assert.equal(nodes["body-list"].children[0].textContent, "沒有主體");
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
    clearArcPreview() {}, cancelPressPull() {}, cancelFeaturePanels() {}, clearInterferenceResult() {}, clearStaticInterferenceResult() {},
    clearNativeAnalysis() {}, window: { dispatchEvent() {} }, CustomEvent: class {},
    filterState: {}, filteredSelection: null, filteredError: null,
    selectionLogic: { createState: (value) => value }, renderFilterControls() {},
    kinematicsPanel: { update() {} },
    clearSketchConstraintEditor() {}, clearModelingFailures() {}, renderDocumentStatus() {}, setStatus() {}, surfaceFailure() {}, refreshBackupMetadata() {},
    setWorkbenchBusy(busy) { state.workbenchBusy = busy; },
    post: async () => structuredClone(response),
    postRawDocument: async () => { if (failOpen) throw new Error('invalid document'); return structuredClone(base); } });
  state.showLoadedDocument = (mesh) => state.show(mesh);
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
    filterState: { enabled_kinds: [] }, pressPullPending: null,
    operationMessages: { pattern_feature: 'workbench.feature_pattern' }, parameterMessages: { count: 'workbench.count' }, historyParameterDefaults: {},
    document: { getElementById(id) { return ids.get(id); }, createElement: dom },
    cancelPressPull() {}, cancelFeaturePanels() {}, setWorkbenchBusy() {}, operationLabel: (op) => op,
    post: async () => {
      if (!reject) return { ok: true, history: [row] };
      const error = new Error(payload.error); error.payload = payload; throw error;
    },
    show(data) { context.current = data; context.renderHistory(data.history); },
  });
  vm.runInContext([indexSource.match(/const constructionPlaneOperations = new Set\(\[[\s\S]*?\]\);/)[0], ...['function setText(element, key, params = {}) {', 'function setTranslatedAttribute(element, attribute, key, params = {}) {',
    'function setStatus(key, params = {}) {', 'function fieldValue(node, key) {', 'function renderHistory(nodes) {',
    'function clearModelingFailures() {', 'function renderModelingFailure(data) {', 'function surfaceFailure(data, fallback) {', 'async function apply(op, args) {',
    'async function editNode(id, params, rebindFace = false) {'].map((signature) => declaration(indexSource, signature))].join('\n'), context);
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

test("ordinary legacy profile edits do not implicitly opt into region selection", () => {
  const context = vm.createContext({ fieldValue: (node, key) => node.params[key] });
  vm.runInContext(declaration(indexSource, "function collectParams(li, node) {"), context);
  const node = { op: "sketch_extrude", editable: ["distance", "region_ids", "result_mode"], params: { distance: 2 } };
  const row = { querySelector(selector) {
    assert.equal(selector, '[data-field="distance"]');
    return { value: "3" };
  } };
  assert.equal(JSON.stringify(context.collectParams(row, node)), '{"distance":3}');
  node.params.region_ids = ["region"];
  node.params.result_mode = "fused";
  const fields = {
    '[data-field="distance"]': { value: "3" },
    '[data-field="region_ids"]': { selectedOptions: [{ value: "region" }] },
    '[data-field="result_mode"]': { value: "fused" },
  };
  assert.equal(JSON.stringify(context.collectParams({ querySelector: (selector) => fields[selector] }, node)),
    '{"distance":3,"region_ids":["region"],"result_mode":"fused"}');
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
  const panelStart = indexSource.indexOf('<section class="workbench-panel" aria-labelledby="sketch-constraints-heading"');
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
test("current modeling mode can retranslate without another model operation", () => {
  const workbench = loadWorkbench();
  const tag = indexSource.match(/<([a-z]+) id="modeling-mode-current"/i)?.[1];
  assert.ok(tag, "mode readout is rendered");
  const readout = element(tag, { "data-i18n": "workbench.parametric_mode" });
  for (const [key, expected] of [
    ["parametric_mode", "參數化建模模式"],
    ["direct_mode", "直接建模模式"],
  ]) {
    workbench.ui.setLocale("en");
    readout.setAttribute("data-i18n", `workbench.${key}`);
    workbench.ui.applyTranslations(readout);
    assert.match(readout.textContent, /Modeling Mode/);
    workbench.ui.setLocale("zh-TW");
    workbench.ui.applyTranslations(readout);
    assert.equal(readout.textContent, expected);
  }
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

test("Form Pipe positive-diameter failures use the existing localized field label", () => {
  const state = loadWorkbench({ language: "en" });
  if (!state.ui.getMessageKeys("form", "en").length) {
    state.ui.registerMessages("form", {
      en: {
        failed: "{command} failed: {error}",
        form_pipe: "Pipe",
        diameters: "Segment diameters [mm]",
      },
      "zh-TW": {
        failed: "{command} 失敗：{error}",
        form_pipe: "管體",
        diameters: "各路徑區段直徑 [mm]",
      },
    });
  }
  const failure = state.ui.documentFailureStatus({ error: "diameters: must be positive" });
  assert.equal(JSON.stringify(failure.params.message), JSON.stringify({
    $message: "workbench.parameter_error_positive",
    params: { kind: { $message: "form.diameters" } },
  }));
  const formFailure = () => state.ui.t("form.failed", {
    command: { $message: "form.form_pipe" }, error: failure.params.message,
  });
  assert.equal(formFailure(), "Pipe failed: Segment diameters [mm] must be positive.");
  state.ui.setLocale("zh-TW");
  assert.equal(formFailure(), "管體 失敗：各路徑區段直徑 [mm]必須為正值。");
  assert.match(formSource, /diameters: \["Segment diameters \[mm\]", "各路徑區段直徑 \[mm\]"\]/);
  assert.match(formSource, /ui\.documentFailureStatus\(error\.payload,\s*error\.message\)/);
});

test("captured Sweep undefined-parameter errors localize without rewriting the invalid name", () => {
  const { ui } = loadWorkbench();
  const status = ui.documentFailureStatus({ error: "undefined sketch parameter 'undefined'" }, "");
  ui.setLocale("en");
  assert.equal(ui.t(status.key, status.params), "Error: Undefined sketch parameter 'undefined'.");
  ui.setLocale("zh-TW");
  assert.equal(ui.t(status.key, status.params), "錯誤：未定義的草圖參數「undefined」。");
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
    workbenchBusy: false, cancelPressPull() {}, closeCreationPanels() {}, setWorkbenchBusy() {},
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
    clearSketchTool() { state.sketchTool = null; state.sketchPending = []; },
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

test("history lists and nested arrays use JSON instead of three numeric vector fields", () => {
  const context = vm.createContext({});
  vm.runInContext(declaration(indexSource, "function collectParams(li, node) {"), context);
  const edges = [[[0, 0, 0], [10, 0, 0]], [[10, 0, 0], [10, 10, 0]]];
  for (const [key, original] of [["edges", edges], ["boundary_curve_ids", []], ["curve_ids", ["a", "b", "c"]]]) {
    const node = { op: "surface_patch", params: { [key]: original }, editable: [key] };
    for (const value of [original, []]) {
      const li = { querySelector(selector) {
        assert.equal(selector, `[data-field="${key}"]`);
        return { value: JSON.stringify(value) };
      } };
      assert.deepEqual(JSON.parse(JSON.stringify(context.collectParams(li, node))), { [key]: value });
    }
    assert.equal(context.collectParams({ querySelector: () => ({ value: "[invalid" }) }, node), null);
  }
});

test("absent optional timeline fields render blank and replay omits only the absent value", () => {
  const context = vm.createContext({ historyParameterDefaults: {} });
  vm.runInContext([
    declaration(indexSource, "function fieldValue(node, key) {"),
    declaration(indexSource, "function collectParams(li, node) {"),
  ].join("\n"), context);
  const node = { op: "sweep", params: {}, editable: ["radius"] };
  const input = { value: "" };
  const li = { querySelector: () => input };
  assert.deepEqual(JSON.parse(JSON.stringify(context.collectParams(li, node))), {});
  input.value = "2";
  assert.deepEqual(JSON.parse(JSON.stringify(context.collectParams(li, node))), { radius: 2 });
  input.value = "undefined";
  assert.deepEqual(JSON.parse(JSON.stringify(context.collectParams(li, node))), { radius: "undefined" });
  input.value = "";
  const explicitNull = { op: "sweep", params: { radius: null }, editable: ["radius"] };
  assert.equal(context.fieldValue(explicitNull, "radius"), null);
  assert.deepEqual(JSON.parse(JSON.stringify(context.collectParams(li, explicitNull))), { radius: null });
  assert.match(indexSource, /input\.value = value \?\? ""/);
});

test("narrow sidebar and vector controls retain readable localized content", () => {
  const guideSource = readFileSync(fileURLToPath(new URL("./static/guide.js", import.meta.url)), "utf8");
  assert.match(indexSource, /\.tree-head \{ display: grid; grid-template-columns: repeat\(2, minmax\(0, 1fr\)\)/);
  assert.match(guideSource, /copy-button\{flex:0 1 auto;min-width:0;max-width:100%;white-space:normal;overflow-wrap:anywhere\}/);
  assert.match(indexSource, /#construction-plane-fields \.plane-two-edge-vector \.field-row input\[type=number\] \{ min-width: 5em; \}/);
  assert.match(indexSource, /key\.startsWith\("edge_a_"\).*plane-two-edge-vector/);
  assert.match(indexSource, /<textarea id="sk3d-points" rows="3"/);
  assert.match(indexSource, /field\.type === "points" \? "textarea"/);
  const { ui } = loadWorkbench();
  ui.setLocale("zh-TW");
  assert.equal(ui.t("workbench.sketch_dimension_value_placeholder"), "10 或 width/2");
  assert.equal(ui.t("workbench.choose_link_source"), "請選擇已儲存的來源模型。");
  const sourceError = ui.documentFailureStatus({ error: "Choose a saved source model." }, "");
  assert.equal(ui.t(sourceError.key, sourceError.params), "錯誤：請選擇已儲存的來源模型。");
});

test("missing external source guidance remains deferred across locale changes", () => {
  const workbench = loadWorkbench();
  const result = element("SPAN");
  workbench.elements.push(result);
  const context = vm.createContext({
    field: (id) => id === "link-result" ? result : null,
    document: workbench.document,
    workbenchUI: workbench.ui,
  });
  vm.runInContext([
    declaration(indexSource, "function localized(key, params = {}) {"),
    declaration(indexSource, "function setText(element, key, params = {}) {"),
    declaration(indexSource, "function showPanelResult(id, message) {"),
    declaration(indexSource, "function linkSourceRequiredError() {"),
  ].join("\n"), context);
  assert.match(indexSource, /throw linkSourceRequiredError\(\)/);
  assert.match(indexSource, /showPanelResult\("link-result", err\.messageDescriptor \|\| err\.message\)/);
  const failure = context.linkSourceRequiredError();
  assert.deepEqual(JSON.parse(JSON.stringify(failure.messageDescriptor)), {
    $message: "workbench.choose_link_source",
    params: {},
  });
  context.showPanelResult("link-result", failure.messageDescriptor);
  assert.equal(result.textContent, "Choose a saved source model.");
  workbench.ui.setLocale("zh-TW");
  assert.equal(result.textContent, "請選擇已儲存的來源模型。");
  context.showPanelResult("link-result", context.linkSourceRequiredError().messageDescriptor);
  assert.equal(result.textContent, "請選擇已儲存的來源模型。");
  workbench.ui.setLocale("en");
  assert.equal(result.textContent, "Choose a saved source model.");
  assert.match(indexSource, /showPanelResult\("link-result", localized\("workbench\.link_updated"\)\)/);
  assert.match(indexSource, /showPanelResult\("link-result", ""\)/);
  context.showPanelResult("link-result", context.localized("workbench.link_updated"));
  assert.equal(result.textContent, "External reference updated.");
  workbench.ui.setLocale("zh-TW");
  assert.equal(result.textContent, "已更新外部參照。");
  context.showPanelResult("link-result", "");
  assert.equal(result.textContent, "");
  workbench.ui.setLocale("en");
  assert.equal(result.textContent, "");
});

test("sheet-metal positive validation uses a deferred localized field label", () => {
  const { ui, elements } = loadWorkbench();
  ui.registerMessages("sheetmetal", SheetMetal.messages);
  const error = element("P"), statuses = [];
  elements.push(error);
  const context = vm.createContext({
    workbenchUI: ui,
    document: { getElementById: () => error },
    setStatus: (key, params) => statuses.push({ key, params }),
  });
  vm.runInContext([
    declaration(indexSource, "function localized(key, params = {}) {"),
    declaration(indexSource, "function setText(element, key, params = {}) {"),
    declaration(indexSource, "function smFailure(error) {"),
  ].join("\n"), context);
  assert.deepEqual(JSON.parse(JSON.stringify(context.localized("sheetmetal.thickness"))),
    { $message: "sheetmetal.thickness", params: {} });
  context.smFailure("thickness: must be positive");
  assert.deepEqual(JSON.parse(JSON.stringify(statuses[0].params.error)), {
    $message: "sheetmetal.positive_field",
    params: { name: { $message: "sheetmetal.thickness", params: {} } },
  });
  assert.equal(error.textContent, "Rejected command: Thickness (mm): must be positive");
  ui.setLocale("en");
  assert.equal(ui.t(statuses[0].key, statuses[0].params), "Rejected command: Thickness (mm): must be positive");
  ui.setLocale("zh-TW");
  assert.equal(error.textContent, "指令遭拒：厚度 (mm): 必須為正值");
  assert.equal(ui.t(statuses[0].key, statuses[0].params), "指令遭拒：厚度 (mm): 必須為正值");
});

test("analysis section-normal rejection uses the localized structured reason", () => {
  const context = vm.createContext({});
  vm.runInContext(declaration(analysisSource, "function failureReason(error) {"), context);
  assert.deepEqual(JSON.parse(JSON.stringify(context.failureReason(new Error("section normal must be nonzero")))),
    { $message: "nativeAnalysis.section_normal_nonzero" });
});
