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

function loadWorkbench({ language = "en", storedLocale, storageThrows = false } = {}) {
  const translated = element("SPAN", { "data-i18n": "workbench.save_document" });
  const attributed = element("BUTTON", { "data-i18n-title": "workbench.new_sketch" });
  const untouched = element("INPUT", {}, "unsaved value");
  const selector = element("SELECT");
  const model = { name: "Untitled", dimensions: [1, 2, 3] };
  const camera = { position: [4, 5, 6], target: [0, 0, 0] };
  const elements = [translated, attributed, untouched, selector];
  const events = [];
  let fetchCount = 0;
  const document = {
    documentElement: { lang: "" },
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
    dispatchEvent(event) { events.push(event); },
    fetch() { fetchCount += 1; },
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
  return { ui: window.WorkbenchUI, window, document, translated, attributed, untouched, selector, model, camera, events, elements, get fetchCount() { return fetchCount; } };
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
  assert.equal(state.translated.textContent, "Save .cadworkbench.json");
  assert.equal(state.attributed.getAttribute("title"), "New sketch");
  assert.equal(state.selector.value, "en");
  assert.equal(state.events.at(-1).type, "workbench:languagechange");
  assert.deepEqual({ ...state.events.at(-1).detail }, { locale: "en" });
  assert.deepEqual(state.window.localStorage.last, ["cadworkbench.locale", "en"]);
});

test("navigator default and disabled storage do not block locale changes", () => {
  const state = loadWorkbench({ language: "zh-HK", storageThrows: true });
  assert.equal(state.ui.getLocale(), "zh-TW");
  assert.doesNotThrow(() => state.ui.setLocale("en"));
  assert.equal(state.ui.getLocale(), "en");
});

test("storage write failures do not block an in-page locale change", () => {
  const state = loadWorkbench({ language: "en" });
  state.window.localStorage.setItem = () => { throw new Error("quota exceeded"); };
  assert.doesNotThrow(() => state.ui.setLocale("zh-TW"));
  assert.equal(state.ui.getLocale(), "zh-TW");
  assert.equal(state.translated.textContent, "儲存 .cadworkbench.json");
});

test("locale changes do not mutate inputs, model, camera, or call the server", () => {
  const state = loadWorkbench({ language: "en" });
  const modelBefore = structuredClone(state.model);
  const cameraBefore = structuredClone(state.camera);
  state.ui.setLocale("zh-TW");
  assert.equal(state.untouched.value, "unsaved value");
  assert.deepEqual(state.model, modelBefore);
  assert.deepEqual(state.camera, cameraBefore);
  assert.equal(state.fetchCount, 0);
});
