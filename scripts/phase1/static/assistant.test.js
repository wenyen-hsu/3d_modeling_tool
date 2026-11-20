import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const source = await readFile(new URL("./assistant.js", import.meta.url), "utf8");
const sourcePath = fileURLToPath(new URL("./assistant.js", import.meta.url));

class FakeElement {
  constructor(tagName) {
    this.tagName = tagName.toUpperCase();
    this.children = [];
    this.attributes = new Map();
    this.listeners = new Map();
    this.parentNode = null;
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
    this.textContent = "";
    this.className = "";
  }

  appendChild(child) {
    child.parentNode = this;
    this.children.push(child);
    return child;
  }

  removeChild(child) {
    const index = this.children.indexOf(child);
    if (index >= 0) this.children.splice(index, 1);
    child.parentNode = null;
    return child;
  }

  setAttribute(name, value) {
    this.attributes.set(name, String(value));
  }

  getAttribute(name) {
    return this.attributes.get(name) ?? null;
  }

  addEventListener(type, listener) {
    const listeners = this.listeners.get(type) || [];
    listeners.push(listener);
    this.listeners.set(type, listeners);
  }

  async dispatch(type, extra = {}) {
    const event = { type, target: this, detail: undefined, ...extra };
    const listeners = this.listeners.get(type) || [];
    await Promise.all(listeners.map((listener) => listener(event)));
    return event;
  }

  querySelector(selector) {
    const match = selector.match(/^\[data-assistant-control="([^"]+)"\]$/);
    if (!match) return null;
    const wanted = match[1];
    const visit = (node) => {
      if (node.getAttribute("data-assistant-control") === wanted) return node;
      for (const child of node.children) {
        const found = visit(child);
        if (found) return found;
      }
      return null;
    };
    return visit(this);
  }

  set innerHTML(_value) {
    throw new Error("assistant must not render through innerHTML");
  }

  get innerHTML() {
    throw new Error("assistant must not read innerHTML");
  }
}

class FakeDocument {
  constructor(readyState = "complete") {
    this.readyState = readyState;
    this.head = new FakeElement("head");
    this.host = new FakeElement("div");
    this.host.setAttribute("id", "assistant-panel-host");
    this.listeners = new Map();
  }

  createElement(tagName) {
    return new FakeElement(tagName);
  }

  getElementById(id) {
    return id === "assistant-panel-host" ? this.host : null;
  }

  addEventListener(type, listener) {
    const listeners = this.listeners.get(type) || [];
    listeners.push(listener);
    this.listeners.set(type, listeners);
  }

  async dispatch(type, extra = {}) {
    const event = { type, target: this, ...extra };
    await Promise.all((this.listeners.get(type) || []).map((listener) => listener(event)));
    return event;
  }
}

function makeWorkbenchUi(initialLocale = "en") {
  let locale = initialLocale;
  const catalogs = new Map();
  return {
    catalogs,
    getLocale: () => locale,
    setLocale(next) { locale = next; },
    registerMessages(namespace, messages) { catalogs.set(namespace, messages); },
    t(key, params) {
      const [namespace, ...parts] = key.split(".");
      let value = catalogs.get(namespace)?.[locale]?.[parts.join(".")];
      if (typeof value !== "string") return key;
      for (const [name, replacement] of Object.entries(params || {})) {
        value = value.replaceAll(`{${name}}`, String(replacement));
      }
      return value;
    },
    applyTranslations() {},
  };
}

function createHarness({ locale = "en", readyState = "complete", fetch = async () => { throw new Error("unexpected fetch"); }, timeoutMs } = {}) {
  const document = new FakeDocument(readyState);
  const windowListeners = new Map();
  const ui = makeWorkbenchUi(locale);
  const window = {
    document,
    WorkbenchUI: ui,
    fetch,
    AbortController,
    setTimeout,
    clearTimeout,
    addEventListener(type, listener) {
      const listeners = windowListeners.get(type) || [];
      listeners.push(listener);
      windowListeners.set(type, listeners);
    },
    removeEventListener(type, listener) {
      windowListeners.set(type, (windowListeners.get(type) || []).filter((entry) => entry !== listener));
    },
    async dispatch(type, extra = {}) {
      const event = { type, target: window, ...extra };
      await Promise.all((windowListeners.get(type) || []).map((listener) => listener(event)));
      return event;
    },
  };
  const context = vm.createContext({
    window,
    document,
    URL,
    TextEncoder,
    TextDecoder,
    Uint8Array,
    Number,
    setTimeout,
    clearTimeout,
  });
  vm.runInContext(source, context, { filename: sourcePath });
  const instance = readyState === "loading"
    ? null
    : window.WorkbenchAssistant.mount(document.host, timeoutMs ? { timeoutMs } : undefined);
  const control = (name) => {
    const root = document.host.children.find((child) => child.getAttribute("data-workbench-assistant") !== null);
    assert.ok(root, "assistant root should be mounted");
    const node = root.querySelector(`[data-assistant-control="${name}"]`);
    assert.ok(node, `missing assistant control: ${name}`);
    return node;
  };
  return { document, window, ui, instance, control };
}

function configureAi(harness, { question = "How should I model this?", endpoint = "https://ai.example/v1/chat/completions", model = "chosen-model", token = "" } = {}) {
  const { control } = harness;
  control("question").value = question;
  control("endpoint").value = endpoint;
  control("model").value = model;
  control("token").value = token;
  control("consent").checked = true;
}

function aiResponse(content, init = {}) {
  return new Response(JSON.stringify({ choices: [{ message: { content } }] }), {
    status: 200,
    headers: { "content-type": "application/json" },
    ...init,
  });
}

test("offline keyword routing covers both languages and general guidance", () => {
  const h = createHarness();
  const classify = h.window.WorkbenchAssistant.classifyOfflineQuestion;
  assert.equal(classify("bracket support"), "bracket");
  assert.equal(classify("支架底板"), "bracket");
  assert.equal(classify("repeated hole pattern"), "holes");
  assert.equal(classify("螺絲孔位陣列"), "holes");
  assert.equal(classify("axisymmetric shaft"), "shaft");
  assert.equal(classify("軸對稱轉軸"), "shaft");
  assert.equal(classify("open-chain assembly joints"), "assembly");
  assert.equal(classify("開鏈關節組裝"), "assembly");
  assert.equal(classify("something else"), "general");
  assert.equal(classify(""), "general");
});

test("endpoint validation accepts HTTPS and loopback HTTP only", () => {
  const validate = createHarness().window.WorkbenchAssistant.validateEndpoint;
  for (const endpoint of [
    "https://ai.example/v1/chat/completions",
    "http://localhost:1234/v1/chat/completions",
    "http://127.0.0.1:1234/v1/chat/completions",
    "http://[::1]:1234/v1/chat/completions",
  ]) {
    assert.equal(validate(endpoint).ok, true, endpoint);
  }
  for (const endpoint of [
    "",
    "http://ai.example/v1/chat/completions",
    "https://user:pass@ai.example/v1/chat/completions",
    "https://@ai.example/v1/chat/completions",
    "https://ai.example/v1/chat/completions?key=secret",
    "https://ai.example/v1/chat/completions#fragment",
    "https://ai.example/api/session/apply",
    "https://ai.example/v1/chat/completions/extra",
  ]) {
    assert.equal(validate(endpoint).ok, false, endpoint);
  }
});

test("classic script auto-mounts once at DOM ready after WorkbenchUI exists", async () => {
  const h = createHarness({ readyState: "loading" });
  assert.equal(h.document.host.children.length, 0);
  await h.document.dispatch("DOMContentLoaded");
  assert.equal(h.document.host.children.length, 1);
  const first = h.window.WorkbenchAssistant.mount(h.document.host);
  const second = h.window.WorkbenchAssistant.mount(h.document.host);
  assert.equal(first, second);
  assert.equal(h.document.host.children.length, 1);
  assert.equal(h.document.head.children.length, 1);
  assert.ok(h.ui.catalogs.has("assistant"));
});

test("offline advice is local, has provenance, and updates language without losing inputs", async () => {
  let fetchCount = 0;
  const h = createHarness({ fetch: async () => { fetchCount += 1; throw new Error("must not fetch"); } });
  const question = h.control("question");
  const endpoint = h.control("endpoint");
  const model = h.control("model");
  const token = h.control("token");
  const consent = h.control("consent");
  question.value = "bracket plate support";
  endpoint.value = "http://localhost:1234/v1/chat/completions";
  model.value = "my-model";
  token.value = "private-token";
  consent.checked = true;

  await h.control("offline-button").dispatch("click");
  assert.match(h.control("provenance").textContent, /Offline reference \(not AI\)/);
  assert.match(h.control("answer").textContent, /Bracket \/ plate workflow/);
  assert.match(h.control("answer").textContent, /FEA, contact or collision response, physics dynamics, gravity simulation, CAM/);
  assert.equal(fetchCount, 0);

  h.ui.setLocale("zh-TW");
  await h.window.dispatch("workbench:languagechange", { detail: { locale: "zh-TW" } });
  assert.match(h.control("provenance").textContent, /離線參考（非 AI）/);
  assert.match(h.control("answer").textContent, /支架／板件流程/);
  assert.match(h.control("answer").textContent, /不提供 FEA、接觸或碰撞回應、物理動力學、重力模擬、CAM/);
  assert.equal(question.value, "bracket plate support");
  assert.equal(endpoint.value, "http://localhost:1234/v1/chat/completions");
  assert.equal(model.value, "my-model");
  assert.equal(token.value, "private-token");
  assert.equal(consent.checked, true);
  assert.equal(fetchCount, 0);
});

test("workflow advice distinguishes whole-solid patterns, separate holes, and supported sketch/Boolean operations", async () => {
  const h = createHarness();
  h.control("question").value = "bracket support";
  await h.control("offline-button").dispatch("click");
  const englishBracket = h.control("answer").textContent;
  assert.match(englishBracket, /supported sketch and extrude/);
  assert.match(englishBracket, /separate, individually placed Hole operation/);
  assert.match(englishBracket, /entire current solid, not hole-feature patterns/);
  assert.match(englishBracket, /built-in subtractive example/);

  h.ui.setLocale("zh-TW");
  await h.window.dispatch("workbench:languagechange", { detail: { locale: "zh-TW" } });
  const chineseBracket = h.control("answer").textContent;
  assert.match(chineseBracket, /支援的草圖與擠出操作/);
  assert.match(chineseBracket, /每個孔位分別使用一個/);
  assert.match(chineseBracket, /融合整個目前實體的複本/);
  assert.match(chineseBracket, /內建的固定減法範例/);

  h.control("question").value = "repeated hole layout";
  await h.control("offline-button").dispatch("click");
  assert.match(h.control("answer").textContent, /不會陣列個別孔切削/);
  assert.match(h.control("answer").textContent, /不要用來建立重複孔位/);

  h.ui.setLocale("en");
  await h.window.dispatch("workbench:languagechange", { detail: { locale: "en" } });
  assert.match(h.control("answer").textContent, /do not pattern individual hole cuts/);
  assert.match(h.control("answer").textContent, /do not use them to create a repeated-hole layout/);

  h.control("question").value = "shaft";
  await h.control("offline-button").dispatch("click");
  assert.match(h.control("answer").textContent, /existing Revolve operation/);
  assert.doesNotMatch(h.control("answer").textContent, /cylinder primitive/i);
  h.ui.setLocale("zh-TW");
  await h.window.dispatch("workbench:languagechange", { detail: { locale: "zh-TW" } });
  assert.match(h.control("answer").textContent, /現有支援的「旋轉」操作/);
  assert.doesNotMatch(h.control("answer").textContent, /圓柱原語/);
});

test("AI request requires consent and sends only fixed prompt plus current question", async () => {
  const requests = [];
  const h = createHarness({
    fetch: async (url, options) => {
      requests.push({ url, options });
      return aiResponse("<img src=x onerror=alert(1)> advice");
    },
  });
  configureAi(h, { question: "Recommend a safe bracket workflow.", token: "secret-token" });
  h.control("consent").checked = false;
  await h.control("ask-button").dispatch("click");
  assert.equal(requests.length, 0);
  assert.match(h.control("status").textContent, /consent box/i);

  h.control("consent").checked = true;
  await h.control("ask-button").dispatch("click");
  assert.equal(requests.length, 1);
  const { url, options } = requests[0];
  assert.equal(url, "https://ai.example/v1/chat/completions");
  assert.equal(options.method, "POST");
  assert.equal(options.credentials, "omit");
  assert.equal(options.redirect, "error");
  assert.equal(options.referrerPolicy, "no-referrer");
  assert.equal(options.headers.Authorization, "Bearer secret-token");
  const payload = JSON.parse(options.body);
  assert.deepEqual(Object.keys(payload).sort(), ["messages", "model"]);
  assert.equal(payload.model, "chosen-model");
  assert.deepEqual(payload.messages.map(({ role }) => role), ["system", "user"]);
  assert.equal(payload.messages[1].content, "Recommend a safe bracket workflow.");
  assert.match(payload.messages[0].content, /no access to CAD state/);
  assert.match(payload.messages[0].content, /Closed assembly loops are refused/);
  assert.match(payload.messages[0].content, /sketches with lines, circles, closed splines, and projected body edges/);
  assert.match(payload.messages[0].content, /Patterns translate or rotate and fuse copies of the entire current solid/);
  assert.match(payload.messages[0].content, /Hole operation cuts one hole at a time/);
  assert.match(payload.messages[0].content, /Boolean action is only its built-in sample difference/);
  assert.match(payload.messages[0].content, /Do not invent a cylinder primitive operation/);
  assert.equal(options.body.includes("secret-token"), false);
  assert.equal(options.body.includes("assistant-panel-host"), false);
  assert.match(h.control("provenance").textContent, /AI response received \(unverified advice\)/);
  assert.equal(h.control("answer").textContent, "<img src=x onerror=alert(1)> advice");
  assert.equal(h.control("status").textContent.includes("unverified advice"), true);
});

test("optional token is omitted from Authorization when blank", async () => {
  let requestOptions;
  const h = createHarness({
    fetch: async (_url, options) => {
      requestOptions = options;
      return aiResponse("answer");
    },
  });
  configureAi(h);
  await h.control("ask-button").dispatch("click");
  assert.equal(Object.hasOwn(requestOptions.headers, "Authorization"), false);
});

test("endpoint and model changes reset consent; overlong questions never fetch", async () => {
  let fetchCount = 0;
  const h = createHarness({ fetch: async () => { fetchCount += 1; return aiResponse("answer"); } });
  configureAi(h);
  await h.control("endpoint").dispatch("input");
  assert.equal(h.control("consent").checked, false);
  h.control("consent").checked = true;
  await h.control("model").dispatch("input");
  assert.equal(h.control("consent").checked, false);

  configureAi(h, { question: "q".repeat(4001) });
  await h.control("ask-button").dispatch("click");
  assert.equal(fetchCount, 0);
  assert.match(h.control("status").textContent, /4,000 characters or fewer/);
});

test("AI input validation requires a question, valid endpoint, and model", async () => {
  let fetchCount = 0;
  const h = createHarness({ fetch: async () => { fetchCount += 1; return aiResponse("answer"); } });
  assert.equal(h.control("endpoint").value, "");
  assert.equal(h.control("model").value, "");
  assert.equal(h.control("token").value, "");
  assert.equal(h.control("consent").checked, false);

  h.control("consent").checked = true;
  await h.control("ask-button").dispatch("click");
  assert.match(h.control("status").textContent, /Enter a question/);

  h.control("question").value = "How should I start?";
  await h.control("ask-button").dispatch("click");
  assert.match(h.control("status").textContent, /Enter an endpoint/);

  h.control("endpoint").value = "http://ai.example/v1/chat/completions";
  h.control("model").value = "model";
  await h.control("ask-button").dispatch("click");
  assert.match(h.control("status").textContent, /Endpoint must be an HTTPS/);

  h.control("endpoint").value = "https://ai.example/v1/chat/completions";
  h.control("model").value = "";
  await h.control("ask-button").dispatch("click");
  assert.match(h.control("status").textContent, /Enter a model name/);
  assert.equal(fetchCount, 0);
  assert.equal(h.control("provenance").textContent, "Request not sent");
  assert.doesNotMatch(h.control("provenance").textContent, /AI request failed/);
  assert.equal(h.control("answer").textContent, "");
  assert.equal(h.control("status").getAttribute("aria-live"), "polite");
});

test("Traditional Chinese initial UI and local validation errors are localized", async () => {
  let fetchCount = 0;
  const h = createHarness({ locale: "zh-TW", fetch: async () => { fetchCount += 1; return aiResponse("answer"); } });
  const root = h.document.host.children[0];
  const title = root.children.find((child) => child.className === "wa-title");
  assert.equal(title.textContent, "建模助理");
  assert.equal(h.control("offline-button").textContent, "取得離線建議");
  assert.match(h.control("status").textContent, /選擇離線建議/);

  await h.control("ask-button").dispatch("click");
  assert.match(h.control("status").textContent, /請先輸入問題/);
  h.control("question").value = "支架孔位";
  await h.control("ask-button").dispatch("click");
  assert.match(h.control("status").textContent, /請在設定中輸入端點/);
  h.control("endpoint").value = "http://ai.example/v1/chat/completions";
  h.control("model").value = "chosen-model";
  await h.control("ask-button").dispatch("click");
  assert.match(h.control("status").textContent, /端點必須是 HTTPS/);
  h.control("endpoint").value = "https://ai.example/v1/chat/completions";
  await h.control("ask-button").dispatch("click");
  assert.match(h.control("status").textContent, /傳送問題前，請先勾選同意選項/);
  assert.equal(fetchCount, 0);
  assert.equal(h.control("provenance").textContent, "請求未送出");
  assert.doesNotMatch(h.control("provenance").textContent, /AI 請求失敗/);
  assert.equal(h.control("answer").textContent, "");
  assert.equal(h.control("status").getAttribute("aria-live"), "polite");
});

test("request failures are announced once and keep failure provenance in both locales", async (t) => {
  for (const [locale, badge, error] of [
    ["en", "AI request failed (no fallback)", "The AI request failed. No offline advice was generated. Choose Get offline advice to request local guidance."],
    ["zh-TW", "AI 請求失敗（未改用離線回答）", "AI 請求失敗。未產生離線建議；若要取得本機指引，請另按「取得離線建議」。"],
  ]) {
    await t.test(locale, async () => {
      let fetchCount = 0;
      let requestSignal;
      const h = createHarness({
        locale,
        fetch: async (_url, options) => {
          fetchCount += 1;
          requestSignal = options.signal;
          return new Response("raw server secret response", { status: 500 });
        },
      });
      configureAi(h, { token: "very-secret-token" });
      await h.control("ask-button").dispatch("click");
      assert.equal(fetchCount, 1);
      assert.equal(requestSignal.aborted, true);
      assert.equal(h.control("provenance").textContent, badge);
      assert.equal(h.control("answer").textContent, "");
      assert.equal(h.control("status").textContent, error);
      assert.doesNotMatch(h.control("answer").textContent, /raw server secret|very-secret-token/);
      assert.doesNotMatch(h.control("status").textContent, /raw server secret|very-secret-token/);
      assert.doesNotMatch(h.control("answer").textContent, /Bracket \/ plate workflow/);
      assert.equal(h.control("status").getAttribute("aria-live"), "polite");
    });
  }
});

test("invalid response shapes and oversized responses show generic errors", async (t) => {
  for (const [name, fetch] of [
    ["malformed JSON", async () => new Response("not-json")],
    ["wrong response shape", async () => new Response(JSON.stringify({ choices: [] }))],
    ["oversized body", async () => new Response("x".repeat(256 * 1024 + 1))],
  ]) {
    await t.test(name, async () => {
      const h = createHarness({ fetch });
      configureAi(h);
      await h.control("ask-button").dispatch("click");
      assert.match(h.control("provenance").textContent, /AI request failed \(no fallback\)/);
      assert.equal(h.control("answer").textContent, "");
      assert.notEqual(h.control("status").textContent, "");
      assert.doesNotMatch(h.control("answer").textContent, /not-json|choices|xxxx/);
    });
  }
});

test("Content-Length oversize aborts the unread response stream", async () => {
  let requestSignal;
  const h = createHarness({
    fetch: async (_url, options) => {
      requestSignal = options.signal;
      return new Response("body must remain unread", {
        headers: { "content-length": String(256 * 1024 + 1) },
      });
    },
  });
  configureAi(h);
  await h.control("ask-button").dispatch("click");
  assert.equal(requestSignal.aborted, true);
  assert.equal(h.control("answer").textContent, "");
  assert.match(h.control("status").textContent, /response exceeded the allowed size/);
});

test("settings changes abort in-flight requests and suppress stale responses", async () => {
  let resolveFetch;
  let requestSignal;
  const h = createHarness({
    fetch: (_url, options) => {
      requestSignal = options.signal;
      return new Promise((resolve) => { resolveFetch = resolve; });
    },
  });
  configureAi(h);
  const pending = h.control("ask-button").dispatch("click");
  await new Promise((resolve) => setImmediate(resolve));
  assert.ok(requestSignal);
  h.control("model").value = "changed-model";
  await h.control("model").dispatch("input");
  assert.equal(requestSignal.aborted, true);
  assert.equal(h.control("consent").checked, false);
  resolveFetch(aiResponse("stale answer"));
  await pending;
  assert.equal(h.control("answer").textContent, "");
  assert.match(h.control("status").textContent, /Inputs changed/);
  assert.doesNotMatch(h.control("answer").textContent, /stale answer/);
});

test("duplicate submits are ignored and cancelling an old request cannot finish a newer one", async () => {
  const resolvers = [];
  const signals = [];
  const h = createHarness({
    fetch: (_url, options) => new Promise((resolve) => {
      signals.push(options.signal);
      resolvers.push(resolve);
    }),
  });
  configureAi(h);
  const cancelledRequest = h.control("ask-button").dispatch("click");
  await new Promise((resolve) => setImmediate(resolve));
  await h.control("ask-button").dispatch("click");
  assert.equal(signals.length, 1);
  assert.equal(h.control("ask-button").disabled, true);

  await h.control("cancel-button").dispatch("click");
  assert.equal(signals[0].aborted, true);
  assert.match(h.control("status").textContent, /Request cancelled/);

  const newerRequest = h.control("ask-button").dispatch("click");
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(signals.length, 2);
  assert.equal(signals[1].aborted, false);
  resolvers[0](aiResponse("stale answer"));
  await cancelledRequest;
  assert.equal(h.control("ask-button").disabled, true);
  assert.match(h.control("provenance").textContent, /AI request in progress/);
  assert.equal(h.control("answer").textContent, "");

  resolvers[1](aiResponse("current answer"));
  await newerRequest;
  assert.equal(h.control("answer").textContent, "current answer");
});

test("timeout is generic, aborts the request, and does not run offline advice", async () => {
  let requestSignal;
  const h = createHarness({
    readyState: "loading",
    timeoutMs: 5,
    fetch: (_url, options) => new Promise((_resolve, reject) => {
      requestSignal = options.signal;
      options.signal.addEventListener("abort", () => reject(new Error("network detail secret")), { once: true });
    }),
  });
  h.window.WorkbenchAssistant.mount(h.document.host, { timeoutMs: 5 });
  configureAi(h);
  await h.control("ask-button").dispatch("click");
  assert.equal(requestSignal.aborted, true);
  assert.equal(h.control("answer").textContent, "");
  assert.match(h.control("status").textContent, /timed out/);
  assert.doesNotMatch(h.control("status").textContent, /network detail secret|Bracket \/ plate workflow/);
});

test("clear settings wipes configuration and cancels an active request", async () => {
  let resolveFetch;
  let requestSignal;
  const h = createHarness({
    fetch: (_url, options) => {
      requestSignal = options.signal;
      return new Promise((resolve) => { resolveFetch = resolve; });
    },
  });
  configureAi(h, { token: "temporary-secret" });
  const pending = h.control("ask-button").dispatch("click");
  await new Promise((resolve) => setImmediate(resolve));
  await h.control("clear-settings").dispatch("click");
  assert.equal(requestSignal.aborted, true);
  assert.equal(h.control("endpoint").value, "");
  assert.equal(h.control("model").value, "");
  assert.equal(h.control("token").value, "");
  assert.equal(h.control("consent").checked, false);
  resolveFetch(aiResponse("stale answer"));
  await pending;
  assert.equal(h.control("answer").textContent, "");
  assert.match(h.control("status").textContent, /Settings cleared/);
});

test("locale changes preserve an AI response as text and preserve configuration", async () => {
  const h = createHarness({ fetch: async () => aiResponse("Unverified recommendation") });
  configureAi(h, { question: "How do I make a shaft?", token: "private-token" });
  await h.control("ask-button").dispatch("click");
  const question = h.control("question").value;
  const endpoint = h.control("endpoint").value;
  const model = h.control("model").value;
  const token = h.control("token").value;
  h.ui.setLocale("zh-TW");
  await h.window.dispatch("workbench:languagechange", { detail: { locale: "zh-TW" } });
  assert.equal(h.control("answer").textContent, "Unverified recommendation");
  assert.match(h.control("provenance").textContent, /已收到 AI 回覆（未驗證建議）/);
  assert.match(h.control("status").textContent, /未驗證建議/);
  assert.equal(h.control("question").value, question);
  assert.equal(h.control("endpoint").value, endpoint);
  assert.equal(h.control("model").value, model);
  assert.equal(h.control("token").value, token);
});
