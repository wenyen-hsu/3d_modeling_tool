"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const GUIDE_SOURCE = fs.readFileSync(path.join(__dirname, "static", "guide.js"), "utf8");

class FakeEventTarget {
  constructor() {
    this.listeners = new Map();
  }

  addEventListener(type, callback, options = {}) {
    const listeners = this.listeners.get(type) || [];
    listeners.push({ callback, once: Boolean(options && options.once) });
    this.listeners.set(type, listeners);
  }

  dispatchEvent(event) {
    for (const listener of [...(this.listeners.get(event.type) || [])]) {
      listener.callback.call(this, event);
      if (listener.once) {
        const listeners = this.listeners.get(event.type) || [];
        this.listeners.set(event.type, listeners.filter((candidate) => candidate !== listener));
      }
    }
    return true;
  }
}

class FakeNode {
  constructor() {
    this.parentNode = null;
    this.childNodes = [];
  }

  appendChild(node) {
    if (node.parentNode) {
      node.parentNode.childNodes = node.parentNode.childNodes.filter((child) => child !== node);
    }
    node.parentNode = this;
    this.childNodes.push(node);
    return node;
  }

  get children() {
    return this.childNodes.filter((node) => node.nodeType === 1);
  }

  get textContent() {
    return this.childNodes.map((node) => node.textContent).join("");
  }
}

class FakeTextNode extends FakeNode {
  constructor(value) {
    super();
    this.nodeType = 3;
    this.nodeValue = value;
  }

  get textContent() {
    return this.nodeValue;
  }
}

class FakeElement extends FakeNode {
  constructor(document, tagName) {
    super();
    this.nodeType = 1;
    this.document = document;
    this.tagName = tagName.toUpperCase();
    this.attributes = new Map();
    this.open = false;
    this.id = "";
    this.className = "";
  }

  setAttribute(name, value) {
    this.attributes.set(name, String(value));
    if (name === "id") this.id = String(value);
    if (name === "class") this.className = String(value);
  }

  getAttribute(name) {
    return this.attributes.get(name) || null;
  }

  set textContent(value) {
    this.childNodes = [];
    if (value !== "") this.appendChild(this.document.createTextNode(String(value)));
  }

  get textContent() {
    return super.textContent;
  }

  focus() {
    this.document.activeElement = this;
  }
}

class FakeDocument extends FakeEventTarget {
  constructor({ host = true, readyState = "loading" } = {}) {
    super();
    this.readyState = readyState;
    this.activeElement = null;
    this.documentElement = this.createElement("html");
    this.head = this.createElement("head");
    this.body = this.createElement("body");
    this.documentElement.appendChild(this.head);
    this.documentElement.appendChild(this.body);
    if (host) {
      const panelHost = this.createElement("div");
      panelHost.id = "help-panel-host";
      this.body.appendChild(panelHost);
    }
  }

  createElement(tagName) {
    return new FakeElement(this, tagName);
  }

  createTextNode(value) {
    return new FakeTextNode(value);
  }

  getElementById(id) {
    function visit(node) {
      if (node.nodeType === 1 && node.id === id) return node;
      for (const child of node.childNodes) {
        const match = visit(child);
        if (match) return match;
      }
      return null;
    }
    return visit(this.documentElement);
  }
}

function createWorkbenchUI(locale = "en") {
  return {
    locale,
    registered: null,
    registrations: 0,
    translationCalls: [],
    appliedRoots: [],
    setLocaleCalls: 0,
    getLocale() {
      return this.locale;
    },
    setLocale() {
      this.setLocaleCalls += 1;
    },
    registerMessages(namespace, messages) {
      assert.equal(namespace, "guide");
      this.registrations += 1;
      this.registered = messages;
    },
    t(key) {
      this.translationCalls.push(key);
      const messageKey = key.slice("guide.".length);
      return this.registered[this.locale][messageKey] || key;
    },
    applyTranslations(root) {
      this.appliedRoots.push(root);
    },
  };
}

function createEnvironment({ host = true, locale = "en", readyState = "loading", workbenchUI = true } = {}) {
  const document = new FakeDocument({ host, readyState });
  const window = new FakeEventTarget();
  const ui = workbenchUI ? createWorkbenchUI(locale) : null;
  if (ui) window.WorkbenchUI = ui;
  let fetchCalls = 0;
  const sandbox = {
    document,
    window,
    fetch() {
      fetchCalls += 1;
      throw new Error("guide must not fetch");
    },
  };
  vm.runInNewContext(GUIDE_SOURCE, sandbox, { filename: "guide.js" });
  return { document, window, ui, fetchCalls: () => fetchCalls };
}

function descendants(node, tagName) {
  const matches = [];
  for (const child of node.childNodes) {
    if (child.nodeType === 1 && child.tagName === tagName.toUpperCase()) matches.push(child);
    matches.push(...descendants(child, tagName));
  }
  return matches;
}

function mountReady(env) {
  env.document.dispatchEvent({ type: "DOMContentLoaded" });
  return env.document.getElementById("help-panel-host");
}

test("renders complete English and Traditional Chinese guide content", () => {
  const env = createEnvironment({ readyState: "complete" });
  const host = env.document.getElementById("help-panel-host");
  const panel = host.children[0];

  assert.equal(panel.tagName, "SECTION");
  assert.match(panel.textContent, /Basic CAD feature guide/);
  assert.match(panel.textContent, /Save \.cadworkbench\.json/);
  assert.match(panel.textContent, /open-chain kinematics only/);
  assert.equal(descendants(panel, "details").length, 7);
  assert.equal(descendants(panel, "summary").length, 7);
  assert.ok(env.ui.registered.en && env.ui.registered["zh-TW"]);
  assert.deepEqual(Object.keys(env.ui.registered.en).sort(), Object.keys(env.ui.registered["zh-TW"]).sort());
  assert.ok(Object.values(env.ui.registered.en).every((value) => value.length > 0));
  assert.ok(Object.values(env.ui.registered.en).every((value) => panel.textContent.includes(value)));
  assert.ok(Object.values(env.ui.registered["zh-TW"]).every((value) => value.length > 0));
  const zh = env.ui.registered["zh-TW"];
  assert.ok(zh.startBox.includes("建立（Create）"));
  assert.ok(zh.startBox.includes("方塊（Box）"));
  assert.ok(zh.startEdit.includes("length（長度）") && zh.startEdit.includes("width（寬度）") && zh.startEdit.includes("height（高度）"));
  assert.ok(zh.startEdit.includes("重播（Replay）"));
  assert.ok(zh.startEdge.includes("倒圓角（Fillet）") && zh.startEdge.includes("倒角（Chamfer）"));
  assert.ok(zh.startEdge.includes("radius（半徑）") && zh.startEdge.includes("distance（距離）"));
  assert.ok(zh.sketchGeometry.includes("先選圓心，再選取圓周"));
  assert.ok(zh.sketchClosed.includes("草圖擠出（Sketch Extrude）"));
  assert.ok(zh.featuresFaces.includes("偏移工作平面（Offset Work Plane）") && zh.featuresFaces.includes("目前平面"));
  assert.ok(zh.materialsAssembly.includes("不扣除重疊部分") && zh.materialsAssembly.includes("轉換至目前剛體姿態") && zh.materialsAssembly.includes("按質量加權"));
  assert.ok(env.ui.appliedRoots.includes(panel));
});

test("language change updates text nodes in place and preserves open section and focus", () => {
  const env = createEnvironment();
  const host = mountReady(env);
  const panel = host.children[0];
  const details = descendants(panel, "details");
  const summary = descendants(details[0], "summary")[0];
  const summaryText = summary.childNodes[0];
  details[0].open = true;
  summary.focus();

  env.ui.locale = "zh-TW";
  env.window.dispatchEvent({ type: "workbench:languagechange", detail: { locale: "zh-TW" } });

  assert.equal(host.children[0], panel);
  assert.equal(descendants(panel, "details")[0], details[0]);
  assert.equal(descendants(details[0], "summary")[0], summary);
  assert.equal(summary.childNodes[0], summaryText);
  assert.equal(summaryText.nodeValue, env.ui.registered["zh-TW"].startHeading);
  assert.equal(details[0].open, true);
  assert.equal(env.document.activeElement, summary);
  assert.match(panel.textContent, /開始使用/);
  assert.ok(Object.values(env.ui.registered["zh-TW"]).every((value) => panel.textContent.includes(value)));
});

test("mount is idempotent, including scoped style injection", () => {
  const env = createEnvironment({ readyState: "complete" });
  const host = env.document.getElementById("help-panel-host");
  const panel = host.children[0];
  const detail = descendants(panel, "details")[0];
  detail.open = true;

  assert.equal(env.window.WorkbenchGuide.mount(), true);
  assert.equal(env.window.WorkbenchGuide.mount(), true);
  assert.equal(host.children.length, 1);
  assert.equal(host.children[0], panel);
  assert.equal(descendants(panel, "details")[0].open, true);
  assert.equal(descendants(env.document.head, "style").length, 1);
  assert.equal(env.ui.registrations, 1);
});

test("missing host or WorkbenchUI is harmless and explicit mount can retry", () => {
  const noHost = createEnvironment({ host: false });
  assert.doesNotThrow(() => noHost.document.dispatchEvent({ type: "DOMContentLoaded" }));
  assert.equal(noHost.window.WorkbenchGuide.mount(), false);

  const noService = createEnvironment({ workbenchUI: false });
  const host = mountReady(noService);
  assert.equal(host.children.length, 0);
  assert.doesNotThrow(() => noService.window.dispatchEvent({
    type: "workbench:languagechange",
    detail: { locale: "zh-TW" },
  }));
  noService.window.WorkbenchUI = createWorkbenchUI("zh-TW");
  assert.equal(noService.window.WorkbenchGuide.mount(), true);
  assert.match(host.textContent, /基本 CAD 特徵指南/);
});

test("host translation failures fall back safely and guide makes no model calls", () => {
  const env = createEnvironment({ readyState: "complete" });
  const panel = env.document.getElementById("help-panel-host").children[0];
  env.ui.getLocale = () => { throw new Error("locale unavailable"); };
  env.ui.t = () => { throw new Error("translator unavailable"); };
  env.ui.applyTranslations = () => { throw new Error("translation pass unavailable"); };

  assert.doesNotThrow(() => env.window.dispatchEvent({
    type: "workbench:languagechange",
    detail: { locale: "zh-TW" },
  }));
  assert.match(panel.textContent, /基本 CAD 特徵指南/);
  assert.equal(env.fetchCalls(), 0);
  assert.equal(env.ui.setLocaleCalls, 0);
});
