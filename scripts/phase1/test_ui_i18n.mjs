import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import test from "node:test";
import vm from "node:vm";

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
    hasAttribute(name) { return attrs.has(name); },
    matches(selector) {
      const match = /^\[([^\]]+)\]$/.exec(selector);
      return !!match && attrs.has(match[1]);
    },
  };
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
  const selector = element("SELECT");
  const model = { name: "Untitled", dimensions: [1, 2, 3] };
  const camera = { position: [4, 5, 6], target: [0, 0, 0] };
  const elements = [translated, attributed, untouched, selector];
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
    getElementById(id) { return id === "workbench-locale" ? selector : null; },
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
      getItem(key) { return key === "cadworkbench.locale" ? storedLocale || null : null; },
      setItem(key, value) { this.last = [key, value]; },
    };
  }
  vm.runInNewContext(moduleSource, { window });
  return { ui: window.WorkbenchUI, window, document, translated, attributed, untouched, selector, model, camera, events, elements, requests, listeners };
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
