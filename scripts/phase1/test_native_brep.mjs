import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { readFileSync } from "node:fs";

const require = createRequire(import.meta.url);
const panel = require("./static/brep-features.js");

test("native schema parsers reject empty and invalid numeric/vector fields", () => {
  assert.equal(panel.parseValue({ type: "number", exclusiveMinimum: 0 }, { value: "2.5" }), 2.5);
  for (const value of ["", "NaN", "Infinity", "0", "-1"]) {
    assert.throws(() => panel.parseValue({ type: "number", exclusiveMinimum: 0 }, { value }));
  }
  assert.throws(() => panel.parseValue({ type: "integer" }, { value: "1.5" }));
  assert.deepEqual(panel.parseValue({ type: "vector3" }, { value: "[1,2,3]" }), [1, 2, 3]);
  for (const value of ["[]", "[1,2,null]", "not json"]) {
    assert.throws(() => panel.parseValue({ type: "vector3" }, { value }));
  }
  assert.equal(panel.parseValue({ type: "boolean" }, { checked: true }), true);
});

test("native reference fields use explicit current body/face/edge selection", () => {
  const state = { active_body_id: "n5", selection: { kind: "face", id: 3 } };
  assert.equal(panel.selectionValue({ reference: "body" }, state), "n5");
  assert.equal(panel.selectionValue({ reference: "face" }, state), 3);
  assert.deepEqual(panel.selectionValue({ reference: "bodies" }, state, ["n1", "n5"]), ["n1", "n5"]);
  assert.equal(panel.selectionValue({ reference: "edge" }, { selection: { kind: "edge", id: 7 } }), 7);
  assert.throws(() => panel.selectionValue({ reference: "face" }, { selection: null }));
  assert.throws(() => panel.selectionValue({ reference: "body" }, {}));
});

test("patch captures a native edge with its own continuity and support body", () => {
  const spec = { reference: "patch_edges" };
  const body = (id, kind = "sheet") => ({ id, kind, mesh: { edge_frames: [{ path_ref: "edge" }] } });
  const state = (id, kind) => ({ active_body_id: id, bodies: [body(id, kind)], selection: { kind: "edge", id: 0 } });
  const first = panel.selectionValue(spec, state("n1"), [], "g0");
  const second = panel.selectionValue(spec, state("n2"), first, "g1");
  assert.deepEqual(second, [
    { body_id: "n1", edge_ref: "edge", continuity: "g0" },
    { body_id: "n2", edge_ref: "edge", continuity: "g1" },
  ]);
  assert.deepEqual(panel.selectionValue(spec, state("n2"), second, "g0"), [
    second[0], { body_id: "n2", edge_ref: "edge", continuity: "g0" },
  ]);
  assert.throws(() => panel.selectionValue(spec, state("n3", "solid"), second, "g0"), /Select a native surface edge/);
});

function mockWorkbench() {
  class Element {
    constructor(tag) {
      this.tagName = tag;
      this.children = [];
      this.listeners = {};
      this.value = "";
      this.textContent = "";
    }
    appendChild(node) {
      this.children.push(node);
      if (this.tagName === "select" && this.children.length === 1) this.value = node.value;
      return node;
    }
    append(...nodes) { nodes.forEach((node) => this.appendChild(node)); }
    replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
    setAttribute(name, value) { this[name] = value; }
    addEventListener(name, listener) { this.listeners[name] = listener; }
    get options() { return this.children; }
  }
  const host = new Element("section");
  const listeners = {};
  const tables = {};
  let locale = "en";
  const root = {
    document: { createElement: (tag) => new Element(tag), getElementById: () => host },
    WorkbenchUI: {
      registerMessages(namespace, entries) { tables[namespace] = entries; },
      t(key, args = {}) {
        const [namespace, ...parts] = key.split(".");
        return (tables[namespace]?.[locale]?.[parts.join(".")] || key)
          .replace(/\{(\w+)\}/g, (_, name) => args[name]);
      },
    },
    addEventListener(name, listener) { listeners[name] = listener; },
    dispatchEvent(event) { listeners[event.type](event); },
    CustomEvent: class { constructor(type, init) { this.type = type; this.detail = init.detail; } },
    fetch: async () => ({ ok: true, json: async () => ({ native_brep: {
      sphere: { label: { en: "Sphere", "zh-TW": "球體" }, params: {
        radius: { type: "number", default: 5, exclusiveMinimum: 0, label: { en: "Radius", "zh-TW": "半徑" } },
      } },
    } }) }),
  };
  return { root, host, listeners, setLocale(value) { locale = value; } };
}

test("generic native panel renders fetched schemas, localizes without resetting inputs, and submits/error-handles", async () => {
  const { root, host, listeners, setLocale } = mockWorkbench();
  await panel.mount(root);
  const [title, pickerLabel, form, status] = host.children;
  const [fields, apply] = form.children;
  const input = fields.children[0].children[1];
  assert.equal(title.textContent, "Native B-rep");
  assert.equal(pickerLabel.children[1].options[0].textContent, "Sphere");
  input.value = "7";
  setLocale("zh-TW");
  listeners["workbench:languagechange"]();
  assert.equal(title.textContent, "原生 B-rep");
  assert.equal(fields.children[0].children[0].textContent, "半徑");
  assert.equal(input.value, "7");
  let command;
  listeners["native-brep:apply"] = ({ detail }) => { command = detail; detail.resolve(); };
  await form.listeners.submit({ preventDefault() {} });
  assert.equal(command.op, "sphere");
  assert.deepEqual(command.args, { radius: 7 });
  assert.equal(status.textContent, "已套用特徵");
  setLocale("en"); listeners["workbench:languagechange"]();
  assert.equal(status.textContent, "Feature applied");
  setLocale("zh-TW"); listeners["workbench:languagechange"]();
  assert.equal(status.textContent, "已套用特徵");
  assert.equal(apply.disabled, false);
  listeners["native-brep:apply"] = ({ detail }) => detail.reject(new Error("kernel failure"));
  await form.listeners.submit({ preventDefault() {} });
  assert.match(status.textContent, /kernel failure/);
  setLocale("en"); listeners["workbench:languagechange"]();
  assert.equal(status.textContent, "Native feature failed: kernel failure");
  assert.equal(apply.disabled, false);
  input.value = "";
  command = null;
  await form.listeners.submit({ preventDefault() {} });
  assert.equal(command, null);
  assert.match(status.textContent, /number is required/);
});

test("structured backend rejection stays localizable in the native panel", async () => {
  const { root, host, listeners, setLocale } = mockWorkbench();
  const original = root.WorkbenchUI.t;
  root.WorkbenchUI.t = (key, args = {}) => original(key, Object.fromEntries(Object.entries(args).map(([name, value]) =>
    [name, value?.$message ? root.WorkbenchUI.t(value.$message, value.params) : value])));
  root.WorkbenchUI.registerMessages("testReason", { en: { rejected: "Requires surface bodies; {id} is a solid." }, "zh-TW": { rejected: "需要曲面本體；{id} 是實體。" } });
  root.WorkbenchUI.modelingFailureMessage = (payload) => payload?.code === "native_feature_rejected"
    ? { key: "testReason.rejected", params: { id: payload.params.entity_id } } : null;
  await panel.mount(root);
  listeners["native-brep:apply"] = ({ detail }) => detail.reject(Object.assign(new Error("English diagnostic"), {
    payload: { code: "native_feature_rejected", params: { entity_id: "n42" } },
  }));
  await host.children[2].listeners.submit({ preventDefault() {} });
  for (const locale of ["zh-TW", "en", "zh-TW"]) {
    setLocale(locale); listeners["workbench:languagechange"]();
    assert.ok(host.children[3].textContent.includes("n42"));
    assert.ok(host.children[3].textContent.includes(locale === "en" ? "Requires surface bodies" : "需要曲面本體"));
    assert.ok(!host.children[3].textContent.includes("English diagnostic"));
  }
});

test("patch continuity grade options localize in both supported languages", async () => {
  const { root, host, listeners, setLocale } = mockWorkbench();
  root.fetch = async () => ({ ok: true, json: async () => ({ native_brep: {
    surface_continuity_patch: { label: { en: "Patch continuity", "zh-TW": "曲面連續性" }, params: {
      continuity: { type: "string", default: "g0", enum: ["g0", "g1", "g2"],
        label: { en: "Continuity", "zh-TW": "連續性" } },
    } },
  } }) });
  await panel.mount(root);
  const grades = host.children[2].children[0].children[0].children[1];
  assert.deepEqual(grades.options.map((option) => option.textContent), [
    "G0 · Position", "G1 · Tangent", "G2 · Curvature",
  ]);
  grades.value = "g2";
  setLocale("zh-TW");
  listeners["workbench:languagechange"]();
  assert.deepEqual(grades.options.map((option) => option.textContent), [
    "G0 · 位置", "G1 · 切線", "G2 · 曲率",
  ]);
  assert.equal(grades.value, "g2");
});

test("native schema load failure is visible and relocalizes; index connects Apply to the existing transaction path", async () => {
  const { root, host, listeners, setLocale } = mockWorkbench();
  root.fetch = async () => { throw new Error("offline"); };
  await panel.mount(root);
  assert.match(host.children[0].textContent, /offline/);
  setLocale("zh-TW"); listeners["workbench:languagechange"]();
  assert.equal(host.children[0].textContent, "原生特徵失敗：offline");
  const source = readFileSync(new URL("./static/index.html", import.meta.url), "utf8");
  assert.match(source, /id="native-brep-panel"/);
  assert.match(source, /src="\/static\/brep-features.js"/);
  assert.match(source, /addEventListener\("native-brep:apply"/);
  assert.match(source, /post\("\/api\/session\/apply", \{ op: detail.op, args: detail.args \}\)/);
});

test("schema-owned enum labels support new sweep/loft modes without hard-coded UI translations", async () => {
  const { root, host, listeners, setLocale } = mockWorkbench();
  root.fetch = async () => ({ ok: true, json: async () => ({ native_brep: {
    native_sweep: { label: { en: "Sweep", "zh-TW": "掃掠" }, params: {
      guide_mode: { type: "string", default: "rail", enum: ["rail", "surface"],
        label: { en: "Guide", "zh-TW": "導引" }, enumLabels: {
          rail: { en: "Guide rail", "zh-TW": "導軌" }, surface: { en: "Guide surface", "zh-TW": "導引面" },
        } },
      body_id: { type: "string", default: "n2", reference: "body", label: { en: "Body", "zh-TW": "本體" } },
    } },
  } }) });
  await panel.mount(root);
  const input = host.children[2].children[0].children[0].children[1];
  assert.deepEqual(input.options.map((option) => option.textContent), ["Guide rail", "Guide surface"]);
  input.value = "surface";
  setLocale("zh-TW");
  listeners["workbench:languagechange"]();
  assert.deepEqual(input.options.map((option) => option.textContent), ["導軌", "導引面"]);
  assert.equal(input.value, "surface");
  const selection = host.children[2].children[0].children.at(-1);
  assert.equal(selection.textContent, "使用目前選取");
  setLocale("en"); listeners["workbench:languagechange"]();
  assert.equal(selection.textContent, "Use selection");
  assert.equal(input.value, "surface");
});

test("Native B-rep enum and range-error messages cover both locales", () => {
  const source = readFileSync(new URL("./static/brep-features.js", import.meta.url), "utf8");
  for (const [english, chinese] of [
    ['face: "Face"', 'face: "面"'], ['body: "Body"', 'body: "本體"'],
    ['outside: "Outside"', 'outside: "外側"'], ['inside: "Inside"', 'inside: "內側"'],
    ['edge: "Edge"', 'edge: "邊"'], ['numberOutsideRange: "Number outside range"', 'numberOutsideRange: "數值超出範圍"'],
  ]) {
    assert.ok(source.includes(english), english);
    assert.ok(source.includes(chinese), chinese);
  }
});
