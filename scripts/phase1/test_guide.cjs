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
    this.listeners = new Map();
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

  addEventListener(type, callback) {
    const listeners = this.listeners.get(type) || [];
    listeners.push(callback);
    this.listeners.set(type, listeners);
  }

  dispatchEvent(event) {
    for (const listener of [...(this.listeners.get(event.type) || [])]) {
      listener.call(this, event);
    }
    return true;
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
  const sections = panel.children.filter((child) => child.tagName === "DETAILS");
  const connect = sections[0];
  const optionalConfig = descendants(connect, "details")[0];

  assert.equal(panel.tagName, "SECTION");
  assert.match(panel.textContent, /Basic CAD feature guide/);
  assert.match(connect.textContent, /Connect Claude Code/);
  assert.equal(connect.open, true);
  assert.match(panel.textContent, /Save \.cadworkbench\.json/);
  assert.match(panel.textContent, /open-chain kinematics only/);
  assert.equal(sections.length, 8);
  assert.equal(descendants(panel, "details").length, 9);
  assert.equal(descendants(panel, "summary").length, 9);
  assert.equal(optionalConfig.open, false);
  assert.equal(optionalConfig.parentNode, descendants(connect, "ol")[0].children[0]);
  assert.equal(descendants(connect, "ol")[0].children.length, 3);
  assert.ok(env.ui.registered.en && env.ui.registered["zh-TW"]);
  assert.deepEqual(Object.keys(env.ui.registered.en).sort(), Object.keys(env.ui.registered["zh-TW"]).sort());
  assert.ok(Object.values(env.ui.registered.en).every((value) => value.length > 0));
  assert.ok(Object.entries(env.ui.registered.en)
    .filter(([key]) => key !== "copySuccess" && key !== "copyFailure")
    .every(([, value]) => panel.textContent.includes(value)));
  assert.ok(Object.values(env.ui.registered["zh-TW"]).every((value) => value.length > 0));
  assert.ok(env.ui.registered["zh-TW"].connectHeading.includes("Claude Code"));
  assert.ok(env.ui.registered["zh-TW"].connectIntro.includes("/Applications") && env.ui.registered["zh-TW"].connectIntro.includes("沒有 CAD API 金鑰"));
  assert.equal(env.ui.registered["zh-TW"].connectCopySetup, "複製終端機設定指令");
  assert.ok(env.ui.registered["zh-TW"].connectJsonStep.includes(".mcp.json") && env.ui.registered["zh-TW"].connectJsonStep.includes("專案"));
  assert.ok(env.ui.registered["zh-TW"].connectJsonInstructions.includes("合併") && env.ui.registered["zh-TW"].connectJsonInstructions.includes("保留其他伺服器"));
  assert.ok(env.ui.registered["zh-TW"].connectJsonApproval.includes("啟動 Claude Code") && env.ui.registered["zh-TW"].connectJsonApproval.includes("核准此伺服器"));
  assert.ok(env.ui.registered["zh-TW"].connectSamplePrompt.includes("目前零件及組合件") && env.ui.registered["zh-TW"].connectSamplePrompt.includes("不要估算"));
  assert.ok(env.ui.registered.en.connectVerify.includes("cannot confirm Claude Code login or connection"));
  assert.ok(env.ui.registered.en.connectTestLimit.includes("tested with an SDK client") && env.ui.registered.en.connectTestLimit.includes("has not yet been verified"));
  assert.ok(env.ui.registered["zh-TW"].connectTestLimit.includes("SDK 用戶端") && env.ui.registered["zh-TW"].connectTestLimit.includes("尚未"));
  assert.ok(env.ui.registered["zh-TW"].sketchGeometry.includes("投影實體邊線"));
  assert.match(connect.textContent, /get_model_summary/);
  assert.match(connect.textContent, /get_history_page/);
  assert.match(connect.textContent, /get_mass_properties/);
  assert.match(connect.textContent, /get_assembly_state/);
  assert.doesNotMatch(connect.textContent, /8765|https?:\/\//);

  const setup = descendants(connect, "pre").find((pre) => pre.textContent.startsWith("claude mcp add"));
  assert.equal(
    setup.textContent,
    'claude mcp add --transport stdio --scope user 3d-modeling-tool -- "/Applications/3D Modeling Tool.app/Contents/Resources/Backend/ModelingBackend" --mcp',
  );
  const configText = descendants(connect, "pre").find((pre) => pre.textContent.includes('"mcpServers"')).textContent;
  const config = JSON.parse(configText);
  assert.deepEqual(config, {
    mcpServers: {
      "3d-modeling-tool": {
        type: "stdio",
        command: "/Applications/3D Modeling Tool.app/Contents/Resources/Backend/ModelingBackend",
        args: ["--mcp"],
      },
    },
  });
  assert.equal(descendants(connect, "button").length, descendants(connect, "pre").length);
  assert.ok(descendants(connect, "button").every((button) => button.getAttribute("type") === "button"));
  assert.ok(descendants(connect, "span").filter((span) => span.getAttribute("role") === "status")
    .every((status) => status.getAttribute("aria-live") === "polite"));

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
  const details = panel.children.filter((child) => child.tagName === "DETAILS");
  const connect = details[0];
  const start = details[1];
  const summary = descendants(start, "summary")[0];
  const summaryText = summary.childNodes[0];
  const optionalConfig = descendants(connect, "details")[0];
  const setupBlock = descendants(connect, "pre").find((pre) => pre.textContent.startsWith("claude mcp add")).parentNode;
  const copyButton = descendants(setupBlock, "button")[0];
  const sampleCode = descendants(connect, "pre").find((pre) => pre.textContent.includes("Use get_mass_properties")).childNodes[0].childNodes[0];
  connect.open = true;
  start.open = true;
  optionalConfig.open = true;
  copyButton.focus();

  env.ui.locale = "zh-TW";
  env.window.dispatchEvent({ type: "workbench:languagechange", detail: { locale: "zh-TW" } });

  assert.equal(host.children[0], panel);
  assert.equal(descendants(panel, "details")[0], connect);
  assert.equal(descendants(connect, "summary")[0].childNodes[0].nodeValue, env.ui.registered["zh-TW"].connectHeading);
  assert.equal(summary.childNodes[0], summaryText);
  assert.equal(summaryText.nodeValue, env.ui.registered["zh-TW"].startHeading);
  assert.equal(connect.open, true);
  assert.equal(start.open, true);
  assert.equal(optionalConfig.open, true);
  assert.equal(env.document.activeElement, copyButton);
  assert.equal(copyButton.textContent, env.ui.registered["zh-TW"].connectCopySetup);
  assert.equal(sampleCode.nodeValue, env.ui.registered["zh-TW"].connectSamplePrompt);
  assert.match(panel.textContent, /開始使用/);
  assert.ok(Object.entries(env.ui.registered["zh-TW"])
    .filter(([key]) => key !== "copySuccess" && key !== "copyFailure")
    .every(([, value]) => panel.textContent.includes(value)));
});

test("copy uses the clipboard only on click and reports success in the latest locale", async () => {
  const env = createEnvironment({ readyState: "complete" });
  const connect = descendants(env.document.getElementById("help-panel-host").children[0], "details")[0];
  const setupPre = descendants(connect, "pre").find((pre) => pre.textContent.startsWith("claude mcp add"));
  const setupBlock = setupPre.parentNode;
  const button = descendants(setupBlock, "button")[0];
  const status = descendants(setupBlock, "span").find((span) => span.getAttribute("role") === "status");
  const copies = [];
  let resolveWrite;
  env.window.navigator = {
    clipboard: {
      writeText(value) {
        copies.push(value);
        return new Promise((resolve) => { resolveWrite = resolve; });
      },
    },
  };

  assert.equal(copies.length, 0);
  button.dispatchEvent({ type: "click" });
  assert.equal(copies[0], setupPre.textContent);
  assert.equal(status.textContent, "");

  env.ui.locale = "zh-TW";
  env.window.dispatchEvent({ type: "workbench:languagechange", detail: { locale: "zh-TW" } });
  resolveWrite();
  await new Promise((resolve) => setImmediate(resolve));

  assert.equal(status.textContent, env.ui.registered["zh-TW"].copySuccess);
  assert.equal(env.fetchCalls(), 0);
});

test("clipboard rejection or absence keeps selectable code and gives manual-copy guidance", async () => {
  const rejected = createEnvironment({ readyState: "complete" });
  const rejectedConnect = descendants(rejected.document.getElementById("help-panel-host").children[0], "details")[0];
  const rejectedPre = descendants(rejectedConnect, "pre").find((pre) => pre.textContent.startsWith("claude mcp add"));
  const rejectedBlock = rejectedPre.parentNode;
  const rejectedStatus = descendants(rejectedBlock, "span").find((span) => span.getAttribute("role") === "status");
  rejected.window.navigator = { clipboard: { writeText: () => Promise.reject(new Error("denied")) } };
  descendants(rejectedBlock, "button")[0].dispatchEvent({ type: "click" });
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(rejectedStatus.textContent, rejected.ui.registered.en.copyFailure);
  assert.equal(rejectedPre.textContent, 'claude mcp add --transport stdio --scope user 3d-modeling-tool -- "/Applications/3D Modeling Tool.app/Contents/Resources/Backend/ModelingBackend" --mcp');

  const unavailable = createEnvironment({ readyState: "complete" });
  const unavailableConnect = descendants(unavailable.document.getElementById("help-panel-host").children[0], "details")[0];
  const unavailableBlock = descendants(unavailableConnect, "pre").find((pre) => pre.textContent.startsWith("claude mcp add")).parentNode;
  const unavailableStatus = descendants(unavailableBlock, "span").find((span) => span.getAttribute("role") === "status");
  unavailable.window.navigator = {};
  descendants(unavailableBlock, "button")[0].dispatchEvent({ type: "click" });
  assert.equal(unavailableStatus.textContent, unavailable.ui.registered.en.copyFailure);
});

test("mount is idempotent, including scoped style injection", () => {
  const env = createEnvironment({ readyState: "complete" });
  const host = env.document.getElementById("help-panel-host");
  const panel = host.children[0];
  const details = panel.children.filter((child) => child.tagName === "DETAILS");
  const detail = details[1];
  detail.open = true;
  assert.equal(details[0].open, true);

  assert.equal(env.window.WorkbenchGuide.mount(), true);
  assert.equal(env.window.WorkbenchGuide.mount(), true);
  assert.equal(host.children.length, 1);
  assert.equal(host.children[0], panel);
  assert.equal(details[0].open, true);
  assert.equal(detail.open, true);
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
