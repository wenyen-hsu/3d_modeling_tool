import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { once } from "node:events";
import { createWriteStream, readFileSync } from "node:fs";
import { mkdir, mkdtemp } from "node:fs/promises";
import { homedir } from "node:os";
import path from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import vm from "node:vm";
import test, { before, after } from "node:test";
import Form from "./static/form.js";

const ROOT = fileURLToPath(new URL("../../", import.meta.url));
const PYTHON = process.env.FORM_PYTHON || path.join(ROOT, ".venv/bin/python");
const ROWS = JSON.parse(execFileSync(PYTHON, ["-c",
  "import json,runpy; print(json.dumps(runpy.run_path('scripts/phase1/test_form_f4_rows.py')['ROW_TESTS']))"], { cwd: ROOT }));
assert.equal(Object.keys(ROWS).length, 40);
assert.equal(new Set(Object.values(ROWS)).size, 40);

// Reuse the literal recipes and their full geometry oracles, not a second fixture
// inventory. Every Form request crosses the mounted panel before reaching HTTP.
const RECIPE_DRIVER = String.raw`
import base64, inspect, json, math, runpy, sys
def pack(value):
    if isinstance(value, bytes): return {"$bytes": base64.b64encode(value).decode()}
    if isinstance(value, float) and not math.isfinite(value): return {"$float": str(value)}
    if isinstance(value, dict): return {k: pack(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)): return [pack(v) for v in value]
    return value
def unpack(value):
    if isinstance(value, dict) and "$bytes" in value: return base64.b64decode(value["$bytes"])
    return value
def api(path, data=None, *, raw_response=False):
    rejected = path == "/api/form" and any(f.function == "assert_rejected" for f in inspect.stack())
    print(json.dumps({"path": path, "data": pack(data), "raw": raw_response, "rejected": rejected}), flush=True)
    answer = json.loads(sys.stdin.readline())
    if "error" in answer: raise AssertionError(answer["error"])
    return answer["status"], unpack(answer["payload"])
module = runpy.run_path("scripts/phase1/test_form_f4_rows.py")
module[sys.argv[1]](api)
`;

class Element {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.dataset = {}; this.attrs = new Map();
    this.listeners = new Map(); this.value = ""; this._text = ""; this.textListeners = new Set();
    this.classList = { toggle() {} };
  }
  set textContent(value) { this._text = String(value); this.children = []; for (const fn of this.textListeners) fn(this._text); }
  get textContent() { return this._text + this.children.map((n) => n.textContent).join(""); }
  append(...nodes) { for (const node of nodes) { node.parentElement = this; this.children.push(node); } }
  replaceChildren(...nodes) { this.children = []; this._text = ""; this.append(...nodes); }
  setAttribute(key, value) { this.attrs.set(key, String(value)); }
  getAttribute(key) {
    if (key.startsWith("data-")) {
      const name = key.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
      if (name in this.dataset) return this.dataset[name];
    }
    return this.attrs.get(key) ?? null;
  }
  hasAttribute(key) { return this.getAttribute(key) !== null; }
  removeAttribute(key) { this.attrs.delete(key); }
  addEventListener(type, fn) { if (!this.listeners.has(type)) this.listeners.set(type, []); this.listeners.get(type).push(fn); }
  emit(type) { for (const fn of this.listeners.get(type) || []) fn({ target: this }); }
  scrollIntoView() {}
  all() { return [this, ...this.children.flatMap((n) => n.all())]; }
  matches(selector) {
    const match = /^\[([^=\]]+)(?:="([^"]*)")?\]$/.exec(selector);
    return Boolean(match && this.hasAttribute(match[1]) && (match[2] === undefined || this.getAttribute(match[1]) === match[2]));
  }
  querySelectorAll(selector) { return this.all().filter((n) => n !== this && n.matches(selector)); }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}

class Object3D {
  constructor(geometry, material) { this.geometry = geometry; this.material = material; this.children = []; this.userData = {}; }
  add(object) { this.children.push(object); }
  remove(object) { this.children = this.children.filter((n) => n !== object); }
  traverse(fn) { fn(this); for (const child of this.children) child.traverse(fn); }
}
class Geometry {
  setAttribute() {} setIndex() {} computeVertexNormals() {} dispose() {}
}
class Material { dispose() {} }
const THREE = { Group: Object3D, BufferGeometry: Geometry, Mesh: Object3D, LineSegments: Object3D, Points: Object3D,
  MeshStandardMaterial: Material, LineBasicMaterial: Material, PointsMaterial: Material,
  Float32BufferAttribute: class {}, Color: class { constructor() { this.r = this.g = this.b = 1; } }, DoubleSide: 2 };

function mountPanel(post, initial, locale) {
  const root = new Element("body");
  for (const id of ["form-toolbar", "form-panel"]) { const n = new Element("div"); n.id = id; root.append(n); }
  const document = { documentElement: new Element("html"), createElement: (tag) => new Element(tag),
    getElementById: (id) => root.all().find((n) => n.id === id) || null,
    querySelectorAll: (selector) => root.querySelectorAll(selector) };
  const events = new Element("window");
  const window = { document, navigator: { language: locale },
    addEventListener: (type, fn) => events.addEventListener(type, fn),
    dispatchEvent: (event) => events.emit(event.type),
    CustomEvent: class { constructor(type) { this.type = type; } } };
  vm.runInNewContext(readFileSync(path.join(ROOT, "scripts/phase1/static/ui-i18n.js"), "utf8"), { window });
  globalThis.document = document; globalThis.window = window;
  let busy = false;
  const ui = window.WorkbenchUI;
  const panel = Form.mount({ THREE, scene: new Object3D(), post,
    show: (model) => panel.render(model), getBusy: () => busy, setBusy: (value) => { busy = value; }, ui });
  panel.render(initial); ui.setLocale(locale);
  return { panel, ui, document, root };
}

let server;
before(async () => {
  const directory = await mkdtemp(path.join(homedir(), ".form-f4-ui-"));
  const home = path.join(directory, "server-home"); await mkdir(home);
  const script = "import sys;sys.path.insert(0,'scripts/phase1');import viewer;viewer.SESSION.reset();s=viewer.ThreadingHTTPServer(('127.0.0.1',0),viewer.Handler);print(s.server_address[1],flush=True);s.serve_forever()";
  const log = createWriteStream(path.join(directory, "server.log"));
  const child = spawn(PYTHON, ["-u", "-c", script], { cwd: ROOT,
    env: { ...process.env, HOME: home, XDG_CONFIG_HOME: path.join(home, "config") }, stdio: ["ignore", "pipe", "pipe"] });
  child.stderr.pipe(log);
  const lines = createInterface({ input: child.stdout });
  server = { child, lines, log, directory };
  const port = await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`Viewer startup timeout: ${directory}/server.log`)), 45000);
    lines.once("line", (line) => { clearTimeout(timer); resolve(Number(line)); });
    child.once("error", (error) => { clearTimeout(timer); reject(error); });
    child.once("exit", (code) => { clearTimeout(timer); reject(new Error(`Viewer startup exit ${code}`)); });
  });
  assert.ok(Number.isInteger(port) && port > 0);
  server.url = `http://127.0.0.1:${port}`;
  console.log(`F4 panel server logs: ${directory}`);
});
after(async () => {
  if (!server) return;
  if (server.child.exitCode === null) { const closed = once(server.child, "close"); server.child.kill(); await closed; }
  server.lines.close(); server.log.end(); delete globalThis.document; delete globalThis.window;
});

async function http(endpoint, data) {
  const response = await fetch(server.url + endpoint, { method: data == null ? "GET" : "POST",
    headers: { "Content-Type": Buffer.isBuffer(data) ? "application/octet-stream" : "application/json" },
    body: data == null ? undefined : Buffer.isBuffer(data) ? data : JSON.stringify(data), signal: AbortSignal.timeout(120000) });
  const bytes = Buffer.from(await response.arrayBuffer());
  return { status: response.status, payload: JSON.parse(bytes.toString()), bytes };
}
const sha = (bytes) => createHash("sha256").update(bytes).digest("hex");
function unpack(value) {
  if (value && typeof value === "object" && "$bytes" in value) return Buffer.from(value.$bytes, "base64");
  if (value && typeof value === "object" && "$float" in value) return Number(value.$float.replace("nan", "NaN").replace("inf", "Infinity"));
  if (Array.isArray(value)) return value.map(unpack);
  if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, unpack(v)]));
  return value;
}

function nextStatus(node, action) {
  return new Promise((resolve, reject) => {
    const listener = (text) => { if (text) { clearTimeout(timer); node.textListeners.delete(listener); resolve(text); } };
    const timer = setTimeout(() => { node.textListeners.delete(listener); reject(new Error("Panel did not report completion/failure")); }, 120000);
    node.textListeners.add(listener);
    try { action(); } catch (error) { clearTimeout(timer); node.textListeners.delete(listener); reject(error); }
  });
}

for (const [index, [rowId, functionName]] of Object.entries(ROWS).entries()) {
  test(`${rowId} ui`, { timeout: 240000 }, async (t) => {
    const initial = await http("/api/session/reset", {});
    assert.equal(initial.status, 200);
    let captured = null, accepted = 0, rejected = 0;
    const { panel, ui, document } = mountPanel(async (endpoint, request) => {
      assert.equal(endpoint, "/api/form");
      const result = await http(endpoint, request);
      captured = { request: JSON.parse(JSON.stringify(request)), result };
      if (result.status !== 200) throw new Error(result.payload.error);
      return result.payload;
    }, initial.payload, index % 2 ? "zh-TW" : "en");
    const get = (id) => { const node = document.getElementById(id); assert.ok(node, `Visible panel field ${id}`); return node; };
    async function viaPanel(request, expectRejected) {
      captured = null;
      let before;
      if (expectRejected) {
        const saved = await http("/api/document/save", {});
        assert.equal(saved.status, 200);
        before = { saved, session: (await http("/api/session")).payload };
      }
      const params = request.params || {};
      get("form-target-id").value = params.form_id || "";
      let command, action;
      if (request.action === "select") {
        command = "active";
        get("form-selection-filter").checked = true; get("form-selection-filter").emit("change");
        get("form-target-id").value = request.form_id;
        action = () => get("form-active").emit("change");
      } else {
        command = request.op === "form_modify" ? params.command : request.op;
        if (command === "form_finish") action = () => get("form-finish").emit("click");
        else {
          const kind = Form.CREATE.includes(command) ? "create" : Form.MODIFY.includes(command) ? "modify" : "convert";
          assert.ok([...Form.CREATE, ...Form.MODIFY, ...Form.CONVERT].includes(command), `Panel command ${command}`);
          get(`form-${kind}`).value = command; get(`form-${kind}`).emit("change");
          const schema = Form.defaults(command, (await http("/api/session")).payload);
          for (const key of Object.keys(schema)) {
            const included = Object.hasOwn(params, key);
            get(`form-use-${key}`).checked = included;
            if (included) get(key === "vertex_ids" ? "form-vertex-ids" : `form-param-${key}`).value =
              typeof params[key] === "object" ? JSON.stringify(params[key]) : String(params[key]);
          }
          for (const key of Object.keys(params)) assert.ok(key === "form_id" || key === "command" || key in schema, `${command}: missing visible ${key}`);
          action = () => get("form-apply").emit("click");
        }
      }
      const visible = await nextStatus(get("form-status"), action);
      assert.ok(captured, `${command} must send a real HTTP request, not only validate locally: ${visible}`);
      assert.deepEqual(captured.request, JSON.parse(JSON.stringify(request)), "Apply must build the literal recipe request");
      const result = captured.result;
      const label = { $message: `form.${command}` };
      if (expectRejected) {
        assert.equal(result.status, 400);
        assert.equal(visible, ui.t("form.failed", { command: label, error: result.payload.error }));
        assert.deepEqual((await http("/api/session")).payload, before.session);
        const saved = await http("/api/document/save", {});
        assert.equal(saved.status, 200); assert.deepEqual(saved.bytes, before.saved.bytes);
        assert.equal(sha(saved.bytes), sha(before.saved.bytes));
        assert.equal(saved.payload.integrity.digest, before.saved.payload.integrity.digest);
        rejected++;
      } else {
        assert.equal(result.status, 200, result.payload.error);
        assert.equal(visible, request.action === "select" ? ui.t("form.selected", { id: request.form_id }) : ui.t("form.completed", { command: label }));
        if (request.action === "select") assert.equal(result.payload.active_form_id, request.form_id);
        else if (request.op === "form_to_brep") assert.ok(result.payload.bodies.some((b) => b.id === result.payload.active_body_id));
        else {
          const form = result.payload.forms.find((f) => f.id === result.payload.active_form_id);
          assert.ok(form && form.mesh.indices.length && form.cage.faces.length);
          assert.equal(form.stats.vertex_count, form.cage.vertices.length);
          if (request.op === "form_finish") assert.equal(form.finished, true);
        }
        accepted++;
      }
      return result;
    }

    const driver = spawn(PYTHON, ["-u", "-c", RECIPE_DRIVER, functionName], { cwd: ROOT, stdio: ["pipe", "pipe", "pipe"] });
    t.after(() => { if (driver.exitCode === null) driver.kill(); });
    let errors = ""; driver.stderr.on("data", (chunk) => { errors += chunk; });
    const exit = once(driver, "close");
    const lines = createInterface({ input: driver.stdout });
    try {
      for await (const line of lines) {
        const message = JSON.parse(line), data = unpack(message.data);
        let result;
        try {
          result = message.path === "/api/form" ? await viaPanel(data, message.rejected) : await http(message.path, data);
          if (message.path !== "/api/form" && Array.isArray(result.payload.forms)) panel.render(result.payload);
          driver.stdin.write(JSON.stringify({ status: result.status, payload: message.raw ? { $bytes: result.bytes.toString("base64") } : result.payload }) + "\n");
        } catch (error) {
          driver.stdin.write(JSON.stringify({ error: error.stack }) + "\n");
          throw error;
        }
      }
      const [code] = await exit;
      assert.equal(code, 0, `Literal geometry/atomicity oracle failed:\n${errors}`);
      assert.ok(accepted > 0 && rejected > 0, "Each row exercises success and failure through the panel");
    } finally { lines.close(); driver.stdin.end(); }
  });
}
