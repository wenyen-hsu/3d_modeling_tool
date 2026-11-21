import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import vm from "node:vm";

const require = createRequire(import.meta.url);
const native = require("./static/brep-features.js");
const source = readFileSync(new URL("./static/brep-analysis.js", import.meta.url), "utf8");

async function mount(locale = "en") {
  const nodes = [], listeners = new Map(), events = [], requests = [];
  class Node {
    constructor(tag) {
      this.tagName = tag.toUpperCase(); this.children = []; this.dataset = {}; this.style = {};
      this.listeners = new Map(); this.textContent = ""; this.disabled = false; this.checked = false;
      this._value = ""; nodes.push(this);
      if (this.tagName === "TEXTAREA") Object.defineProperty(this, "type", { get: () => "textarea" });
    }
    set value(value) { this._value = value; }
    get value() { return this._value || (this.tagName === "SELECT" ? this.children[0]?.value || "" : ""); }
    get options() { return this.children; }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = children; }
    setAttribute(key, value) { this[key] = value; }
    addEventListener(name, callback) { this.listeners.set(name, callback); }
    click() { if (!this.disabled) this.listeners.get("click")?.(); }
  }
  const host = new Node("section"); host.id = "native-analysis-panel";
  const document = { createElement: (tag) => new Node(tag), createTextNode: (text) => ({ textContent: text }), getElementById: (id) => nodes.find((node) => node.id === id) };
  const vector = { type: "vector3", default: [0,0,0], label: { en: "A", "zh-TW": "A" } };
  const tables = {};
  const window = { document, NativeBrep: native, WorkbenchUI: {
    registerMessages(namespace, entries) { tables[namespace] = entries; },
    t(key, args = {}) {
      const [namespace, ...parts] = key.split(".");
      return (tables[namespace]?.[locale]?.[parts.join(".")] || key).replace(/\{(\w+)\}/g, (_, name) => args[name]);
    },
  }, addEventListener: (name, callback) => listeners.set(name, callback), dispatchEvent: (event) => events.push(event) };
  let failure = false;
  const fetch = async (url, options) => {
    if (url === "/api/ops") return { json: async () => ({ analyses: {
      measure: { label: { en: "Measure", "zh-TW": "量測" }, params: { a: vector } },
      curvature_comb_map: { label: { en: "Curvature Comb / Map", "zh-TW": "曲率梳／圖" }, params: {
        face_id: { type: "integer", default: 0, reference: "face", label: { en: "Face", "zh-TW": "面" } },
        mode: { type: "string", enum: ["comb", "map"], default: "comb", label: { en: "Mode", "zh-TW": "模式" } },
      } },
      accessibility_minimum_radius: { label: { en: "Accessibility", "zh-TW": "可達性" }, params: {
        mode: { type: "enum", default: "visibility", enum: ["visibility"], label: { en: "Mode", "zh-TW": "模式" }, enum_labels: { visibility: { en: "Point-tool ray visibility", "zh-TW": "點工具射線可見性" } } },
      } },
    } }) };
    requests.push(JSON.parse(options.body));
    return { ok: !failure, json: async () => failure ? { error: "undefined direction" } : { analysis: "measure", read_only: true, distance_mm: 10, angle_deg: 90 } };
  };
  vm.runInNewContext(source, { window, document, fetch, CustomEvent: class { constructor(type, options) { this.type = type; this.detail = options.detail; } } });
  await listeners.get("DOMContentLoaded")();
  return { nodes, listeners, events, requests, setLocale(value) { locale = value; listeners.get("workbench:languagechange")(); }, fail: () => { failure = true; }, picker: document.getElementById("native-analysis-op"), input: nodes.find((node) => node.dataset.param === "a"), form: nodes.find((node) => node.tagName === "FORM"), results: document.getElementById("native-analysis-results"), clear: document.getElementById("native-analysis-clear") };
}

test("analysis vectors render as textareas without assigning their read-only type", async () => {
  const ui = await mount();
  assert.equal(ui.input.tagName, "TEXTAREA");
  assert.equal(ui.input.value, "[0,0,0]");
});

test("analysis schema-owned point-tool mode labels relocalize without changing mode", async () => {
  const ui = await mount();
  ui.picker.value = "accessibility_minimum_radius"; ui.picker.listeners.get("change")();
  const mode = ui.form.children[0].children[0].children[1];
  assert.equal(mode.options[0].textContent, "Point-tool ray visibility");
  ui.setLocale("zh-TW");
  assert.equal(mode.options[0].textContent, "點工具射線可見性");
  assert.equal(mode.value, "visibility");
});

test("analysis submits read-only request and invalidates layers even while clear is disabled", async () => {
  const ui = await mount();
  await ui.form.listeners.get("submit")({ preventDefault() {} });
  assert.equal(ui.requests[0].op, "measure");
  assert.match(ui.results.textContent, /"distance_mm": 10/);
  assert.equal(ui.events.at(-1).detail.length, 1);
  assert.ok(ui.nodes.some((node) => node.tagName === "SPAN" && node.textContent === "Measure"));
  ui.clear.disabled = true;
  ui.listeners.get("native-analysis:invalidate")();
  assert.equal(ui.events.at(-1).detail.length, 0);
  assert.equal(ui.results.textContent, "");
});

test("analysis dynamic selection buttons, enum labels, statuses and cached layers relocalize without resetting state", async () => {
  const ui = await mount("zh-TW");
  await ui.form.listeners.get("submit")({ preventDefault() {} });
  const status = ui.nodes.find((node) => node.role === "status");
  assert.equal(status.textContent, "不變更文件");
  ui.picker.value = "curvature_comb_map"; ui.picker.listeners.get("change")();
  const fields = ui.form.children[0], pick = fields.children.find((node) => node.tagName === "BUTTON");
  const face = ui.nodes.find((node) => node.dataset.param === "face_id"), mode = ui.nodes.find((node) => node.dataset.param === "mode");
  face.value = "7"; mode.value = "map";
  assert.equal(pick.textContent, "使用選取");
  assert.equal(mode.options[0].textContent, "曲率梳");
  const result = ui.results.textContent, events = ui.events.length;
  ui.setLocale("en");
  assert.equal(pick.textContent, "Use selection");
  assert.equal(fields.children[0].children[0].textContent, "Face");
  assert.equal(mode.options[0].textContent, "Curvature comb");
  assert.equal(status.textContent, "No document changes");
  assert.ok(ui.nodes.some((node) => node.tagName === "SPAN" && node.textContent === "Measure"));
  ui.setLocale("zh-TW");
  assert.equal(pick.textContent, "使用選取");
  assert.equal(status.textContent, "不變更文件");
  assert.equal(face.value, "7"); assert.equal(mode.value, "map");
  assert.equal(ui.results.textContent, result); assert.equal(ui.events.length, events);
  ui.fail(); await ui.form.listeners.get("submit")({ preventDefault() {} });
  assert.equal(status.textContent, "分析失敗：undefined direction");
  ui.setLocale("en");
  assert.equal(status.textContent, "Analysis failed: undefined direction");
});

test("analysis rejects empty vector locally and preserves last valid overlay on HTTP errors", async () => {
  const ui = await mount();
  await ui.form.listeners.get("submit")({ preventDefault() {} });
  const previous = ui.results.textContent, count = ui.events.length;
  ui.input.value = "[]";
  await ui.form.listeners.get("submit")({ preventDefault() {} });
  assert.equal(ui.requests.length, 1);
  ui.input.value = "[0,0,0]"; ui.fail();
  await ui.form.listeners.get("submit")({ preventDefault() {} });
  assert.equal(ui.events.length, count);
  assert.equal(ui.results.textContent, previous);
  assert.match(ui.nodes.find((node) => node.role === "status").textContent, /undefined direction/);
});
