import assert from "node:assert/strict";
import { test, after, afterEach } from "node:test";
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdir, mkdtemp, readFile, writeFile, rm } from "node:fs/promises";
import { createWriteStream } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createInterface } from "node:readline";
import ViewDisplay from "./static/view-display.js";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const python = process.env.PYTHON || join(root, ".venv/bin/python");
const sha = (bytes) => createHash("sha256").update(bytes).digest("hex");
const prefix = "CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-";
const threadPrefix = `${prefix}HOLE-AND-THREAD-`;
const patternPrefix = `${prefix}PATTERN-AND-MIRROR-`;
const selectionPrefix = "CMD-CV-CMDP-CV-CONSTRUCTION-AND-SELECTION-SELECTION-FILTERS-";
const meshPrefix = "CMD-SU-CMDP-SU-SURFACE-FORM-MESH-MESH-PREPARATION-";
const near = (actual, expected, tolerance = 1e-6) => {
  assert.ok(Number.isFinite(actual) && Math.abs(actual - expected) <= tolerance,
    `${actual} != ${expected} (tolerance ${tolerance})`);
};
const vector = (actual, expected, tolerance) => {
  assert.equal(actual.length, expected.length);
  actual.forEach((value, i) => near(value, expected[i], tolerance));
};

class CDP {
  constructor(socket) {
    this.socket = socket;
    this.next = 0;
    this.pending = new Map();
    this.errors = [];
    socket.addEventListener("message", ({ data }) => {
      const message = JSON.parse(data);
      if (message.method === "Runtime.exceptionThrown") this.errors.push(message.params.exceptionDetails);
      const pending = this.pending.get(message.id);
      if (!pending) return;
      this.pending.delete(message.id);
      clearTimeout(pending.timer);
      if (message.error) pending.reject(new Error(JSON.stringify(message.error)));
      else pending.resolve(message.result);
    });
    socket.addEventListener("close", () => {
      for (const pending of this.pending.values()) {
        clearTimeout(pending.timer);
        pending.reject(new Error("Chrome CDP connection closed"));
      }
      this.pending.clear();
    });
  }
  send(method, params = {}) {
    return new Promise((resolve, reject) => {
      const id = ++this.next;
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`CDP timeout: ${method}`));
      }, 30000);
      this.pending.set(id, { resolve, reject, timer });
      this.socket.send(JSON.stringify({ id, method, params }));
    });
  }
  async evaluate(expression) {
    const response = await this.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    assert.ok(!response.exceptionDetails, JSON.stringify(response.exceptionDetails));
    return response.result.value;
  }
}

let browser, server, cdp, url, directory, profile, documents, started;
const children = [];
async function request(path, data) {
  const options = data === undefined ? {} : {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(data),
  };
  const response = await fetch(`${url}${path}`, { ...options, signal: AbortSignal.timeout(60000) });
  const result = await response.json();
  assert.ok(response.ok && result.ok !== false, `${path}: ${JSON.stringify(result)}`);
  return result;
}
async function until(check, description, timeout = 30000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    const result = await check();
    if (result) return result;
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  const diagnostic = cdp ? await cdp.evaluate("({text:document.body.innerText.slice(-18000),canvas:document.querySelector('#view canvas')?.getBoundingClientRect().toJSON()})") : null;
  throw new Error(`Timed out: ${description}; browser errors: ${JSON.stringify(cdp?.errors)}; DOM: ${JSON.stringify(diagnostic)}`);
}
async function start() {
  if (started) return started;
  started = (async () => {
    const artifacts = process.env.F2_F5_BROWSER_ARTIFACTS || join(homedir(), "work", "f2-f5-browser");
    await mkdir(artifacts, { recursive: true });
    directory = await mkdtemp(join(artifacts, "run-"));
    await mkdir(join(directory, "backend-home"));
    await mkdir(join(directory, "backend-config"));
    server = spawn(python, ["-u", "scripts/phase1/smoke_f2_f5_browser_support.py", directory], {
      cwd: root, env: { ...process.env, HOME: join(directory, "backend-home"),
        XDG_CONFIG_HOME: join(directory, "backend-config"), PYTHONDONTWRITEBYTECODE: "1" },
      stdio: ["ignore", "pipe", "pipe"], detached: true,
    });
    children.push(server);
    let serverLog = "";
    server.stderr.on("data", (data) => { serverLog += data; });
    server.stderr.pipe(createWriteStream(join(directory, "viewer.stderr.log")));
    const ready = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error(`Viewer startup timed out: ${serverLog}`)), 60000);
      const lines = createInterface({ input: server.stdout });
      lines.on("line", (line) => {
        if (!line.startsWith('{"port":')) return;
        clearTimeout(timer);
        lines.close();
        resolve(JSON.parse(line));
      });
      server.once("error", reject);
      server.once("exit", (code) => { clearTimeout(timer); reject(new Error(`Viewer exited ${code}: ${serverLog}`)); });
    });
    process.stdout.write(`Backend: ${ready.backend}\nBrowser artifacts: ${directory}\n`);
    url = `http://127.0.0.1:${ready.port}`;
    documents = JSON.parse(await readFile(join(directory, "fixtures.json"), "utf8"));
    profile = await mkdtemp(join(tmpdir(), "f2-f5-chrome-"));
    browser = spawn(process.env.CHROME || "google-chrome", ["--headless=new", "--remote-debugging-port=0",
      "--use-angle=swiftshader", "--enable-unsafe-swiftshader", `--user-data-dir=${profile}`,
      "--no-first-run", "--no-default-browser-check", "--ignore-certificate-errors", "about:blank"],
    { stdio: ["ignore", "ignore", "pipe"], detached: true });
    children.push(browser);
    let chromeLog = "";
    browser.stderr.on("data", (data) => { chromeLog += data; });
    browser.on("error", (error) => { chromeLog += error.message; });
    const port = await until(async () => {
      if (browser.exitCode !== null) throw new Error(`Dedicated Chrome exited: ${chromeLog}`);
      try { return Number((await readFile(join(profile, "DevToolsActivePort"), "utf8")).split("\n")[0]); }
      catch (error) { if (error.code !== "ENOENT") throw error; return false; }
    }, "dedicated Chrome DevTools port");
    assert.notEqual(port, 29229, "must never attach to shared desktop Chrome");
    const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    const socket = new WebSocket(targets.find((target) => target.type === "page").webSocketDebuggerUrl);
    await new Promise((resolve, reject) => {
      socket.addEventListener("open", resolve, { once: true });
      socket.addEventListener("error", reject, { once: true });
    });
    cdp = new CDP(socket);
    await cdp.send("Page.enable");
    await cdp.send("Runtime.enable");
    await cdp.send("DOM.enable");
    await cdp.send("Emulation.setDeviceMetricsOverride", { width: 1800, height: 1200, deviceScaleFactor: 1, mobile: false });
    await cdp.send("Page.setInterceptFileChooserDialog", { enabled: true });
    process.on("exit", () => children.forEach((child) => {
      if (child.exitCode !== null || child.signalCode !== null) return;
      try { process.kill(-child.pid, "SIGKILL"); } catch (error) { if (error.code !== "ESRCH") throw error; }
    }));
    return directory;
  })();
  return started;
}
after(async () => {
  if (cdp) cdp.socket.close();
  if (url && server?.exitCode === null) {
    await fetch(`${url}/test-observation/shutdown`, { method: "POST", signal: AbortSignal.timeout(3000) }).catch(() => {});
  }
  await Promise.all(children.map((child) => new Promise((resolve) => {
    if (child.exitCode !== null || child.signalCode !== null) return resolve();
    child.once("exit", resolve);
    if (child !== server) process.kill(-child.pid, "SIGTERM");
    const timer = setTimeout(() => { try { process.kill(-child.pid, "SIGKILL"); } catch {} }, 3000);
    timer.unref();
  })));
  if (profile) await rm(profile, { recursive: true, force: true });
});
afterEach(async (t) => {
  if (cdp && !t.passed) {
    t.diagnostic(`failure screenshot: ${await screenshot(`failure-${t.name.replace(/[^a-zA-Z0-9-]/g, "_")}`)}`);
    await writeFile(join(directory, "failure-session.json"), JSON.stringify(await request("/api/session")));
  }
});

async function dom(selector) {
  return cdp.evaluate(`(() => {const e=document.querySelector(${JSON.stringify(selector)});return e ? {
    text:e.textContent, value:e.value, checked:e.checked, disabled:e.disabled, hidden:e.hidden,
    valid:e.validity?.valid, validationMessage:e.validationMessage,
    options:e.options ? Array.from(e.options,o=>({value:o.value,text:o.textContent,selected:o.selected,
      navigable:!o.hidden&&!o.closest("optgroup")?.hidden&&!o.matches(":disabled")})) : null,
    classes:e.className, visible:!!e.getClientRects().length} : null})()`);
}
async function clickAt(x, y, modifiers = 0) {
  await cdp.send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, modifiers });
  await cdp.send("Input.dispatchMouseEvent", { type: "mousePressed", button: "left", buttons: 1, clickCount: 1, x, y, modifiers });
  await cdp.send("Input.dispatchMouseEvent", { type: "mouseReleased", button: "left", buttons: 0, clickCount: 1, x, y, modifiers });
}
async function click(selector, modifiers = 0) {
  let previous;
  const box = await until(async () => {
    const target = await cdp.evaluate(`(() => {const e=document.querySelector(${JSON.stringify(selector)});
      if(!e || document.querySelector('#document-name')?.disabled) return null;
      e.scrollIntoView({behavior:'instant',block:'center',inline:'center'});const r=e.getBoundingClientRect();
      const x=r.x+r.width/2,y=r.y+r.height/2,hit=document.elementFromPoint(x,y);
      return r.width && r.height && (hit===e || e.contains(hit)) ? {x,y,w:r.width,h:r.height} : null;})()`);
    const settled = target && JSON.stringify(target) === JSON.stringify(previous);
    previous = target;
    return settled ? target : null;
  }, `visible idle control ${selector}`);
  assert.ok(box?.w > 0 && box.h > 0, `Control not visible: ${selector}`);
  await clickAt(box.x, box.y, modifiers);
}
async function key(key, code = key, modifiers = 0) {
  const windowsVirtualKeyCode = ({ a: 65, Home: 36, ArrowDown: 40, Enter: 13, Tab: 9, Backspace: 8 })[key] || 0;
  await cdp.send("Input.dispatchKeyEvent", { type: "rawKeyDown", key, code, modifiers, windowsVirtualKeyCode });
  await cdp.send("Input.dispatchKeyEvent", { type: "keyUp", key, code, modifiers, windowsVirtualKeyCode });
}
async function type(selector, value) {
  await until(async () => {
    await click(selector);
    return cdp.evaluate(`document.activeElement === document.querySelector(${JSON.stringify(selector)})`);
  }, `keyboard focus on ${selector}`);
  await key("a", "KeyA", 2);
  await key("Backspace");
  await cdp.send("Input.insertText", { text: String(value) });
  await key("Tab");
  assert.equal((await dom(selector)).value, String(value), `typed ${selector}`);
}
async function choose(selector, value) {
  const control = await dom(selector);
  const index = control.options.filter((option) => option.navigable).findIndex((option) => option.value === value);
  assert.ok(index >= 0, `Missing keyboard-selectable option ${selector}: ${value}`);
  await click(selector);
  await key("Home");
  for (let i = 0; i < index; i++) await key("ArrowDown");
  await key("Enter");
  await key("Tab");
  assert.equal((await dom(selector)).value, value);
}
async function check(selector, checked) {
  await until(async () => !(await dom(selector)).disabled, `enabled checkbox ${selector}`);
  if ((await dom(selector)).checked !== checked) await click(selector);
  await until(async () => {
    const control = await dom(selector);
    return control.checked === checked && !control.disabled;
  }, `checkbox ${selector} = ${checked}`);
}
async function load(name) {
  await start();
  await cdp.evaluate(`if (location.origin === ${JSON.stringify(url)}) localStorage.removeItem(${JSON.stringify(ViewDisplay.KEY)})`);
  await cdp.send("Page.navigate", { url: "about:blank" });
  await until(async () => cdp.evaluate("location.href==='about:blank' && document.readyState==='complete'"), "fresh page");
  await request("/api/document/open", { document: documents[name] });
  await until(async () => {
    const state = await request("/api/session");
    return state.geometry_verification?.status !== "unverified" && state;
  }, "native document verification");
  cdp.errors = [];
  await cdp.send("Page.navigate", { url: `${url}/?lang=en&fixture=${name}` });
  await until(async () => (name === "empty" || (await dom("#body-list button"))?.visible) &&
    (await cdp.evaluate("!!document.querySelector('#view canvas')")), "rendered workbench");
  assert.deepEqual(cdp.errors, [], "workbench runtime exceptions");
  return request("/api/session");
}
async function screenshot(name) {
  const { data } = await cdp.send("Page.captureScreenshot", { format: "png" });
  const path = join(directory, `${name}.png`);
  await writeFile(path, Buffer.from(data, "base64"));
  return path;
}
async function savedSnapshot() {
  const response = await fetch(`${url}/api/document/save`, { method: "POST", headers: { "content-type": "application/json" }, body: "{}" });
  assert.ok(response.ok, "save through product");
  const saved = Buffer.from(await response.arrayBuffer());
  return { saved: sha(saved), signature: await request("/test-observation/signature"),
    backup: sha(Buffer.from(await (await fetch(`${url}/api/document/backup`)).arrayBuffer())) };
}
async function unchanged(before) {
  assert.deepEqual(await request("/test-observation/signature"), before.signature, "server document signature before saving again");
  assert.deepEqual(await savedSnapshot(), before, "saved bytes, backup and signature unchanged");
}
async function native() {
  const result = await request("/test-observation/native");
  for (const body of Object.values(result.bodies)) {
    assert.equal(body.backend, "occt");
    assert.equal(body.valid, true);
    assert.equal(body.solids, 1);
  }
  return result;
}
async function historyNode(op) {
  return (await request("/api/session")).history.filter((node) => node.op === op).at(-1);
}
async function edit(node, field, value) {
  const selector = `#history li[data-id="${node.id}"]`;
  const fieldSelector = `${selector} [data-field="${field}"]`;
  const tag = await cdp.evaluate(`document.querySelector(${JSON.stringify(fieldSelector)})?.tagName`);
  if (typeof value === "boolean") await check(fieldSelector, value);
  else if (tag === "SELECT") await choose(fieldSelector, value);
  else await type(fieldSelector, value);
}
async function replay(node) { await click(`#history li[data-id="${node.id}"] .replay-one`); }
async function waitHistory(op, count) {
  return until(async () => {
    const state = await request("/api/session");
    const nodes = state.history.filter((node) => node.op === op);
    if (nodes.length !== count) return false;
    const row = `#history li[data-id="${nodes.at(-1).id}"]`;
    const ready = await cdp.evaluate(`!!document.querySelector(${JSON.stringify(row)}) && !document.querySelector('[data-op="hole"]').disabled`);
    return ready && state;
  }, `${op} history count ${count}`);
}

// Inspector reads the real camera matrices; it never invokes selection logic or changes the camera.
// Only the resulting canvas mouse gesture can create a selection.
async function pickPoint(point) {
  const prototype = await cdp.send("Runtime.evaluate", {
    expression: "import('three').then(m=>m.PerspectiveCamera.prototype)", awaitPromise: true, objectGroup: "camera-read",
  });
  assert.ok(prototype.result.objectId, "real Three camera prototype");
  const cameras = await cdp.send("Runtime.queryObjects", { prototypeObjectId: prototype.result.objectId, objectGroup: "camera-read" });
  const observation = await cdp.send("Runtime.callFunctionOn", { objectId: cameras.objects.objectId,
    functionDeclaration: "function(){return Array.from(this).filter(c=>c.isPerspectiveCamera && c.fov===45 && c.aspect!==1).map(c=>({view:c.matrixWorldInverse.elements,projection:c.projectionMatrix.elements}))}", returnByValue: true });
  assert.ok(!observation.exceptionDetails, JSON.stringify(observation));
  assert.equal(observation.result.value.length, 1);
  const camera = observation.result.value[0];
  await cdp.send("Runtime.releaseObjectGroup", { objectGroup: "camera-read" });
  const transform = (m, p) => [0,1,2,3].map((row) => p.reduce((sum, v, column) => sum + m[column*4+row]*v, 0));
  const clip = transform(camera.projection, transform(camera.view, [...point, 1]));
  const rect = await cdp.evaluate(`(() => {const e=document.querySelector('#view canvas');e.scrollIntoView();
    const r=e.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height}})()`);
  await clickAt(rect.x + (clip[0]/clip[3]+1)*rect.w/2, rect.y + (1-clip[1]/clip[3])*rect.h/2);
}
async function openHole(point = [3, 3, 10], target = [10, 10, 10]) {
  await click('[data-op="hole"]');
  await until(async () => !(await dom("#hole-panel")).hidden, "hole panel");
  await until(async () => !(await request("/api/session")).selection, "cleared old feature selection");
  await pickPoint(point);
  const selection = await until(async () => (await request("/api/session")).selection, "picked planar face");
  assert.equal(selection.kind, "face");
  assert.ok((await dom("#hole-face-readout"))?.text || (await dom("#hole-panel")).text.includes(String(selection.id)));
  const surface = (await request("/api/session")).face_surfaces.find((surface) => surface.id === selection.id);
  assert.equal(surface.kind, "plane");
  const delta = target.map((n, i) => n - selection.point[i]);
  const dot = (a, b) => a.reduce((sum, n, i) => sum + n*b[i], 0);
  await type("#hole-offset-u", dot(delta, surface.x_axis));
  await type("#hole-offset-v", dot(delta, surface.y_axis));
  await until(async () => !(await dom("#hole-apply")).disabled, "hole face selection rendered");
  return selection;
}

async function orbitBelow(below = true) {
  async function position() {
    const prototype = await cdp.send("Runtime.evaluate", { expression: "import('three').then(m=>m.PerspectiveCamera.prototype)", awaitPromise: true, objectGroup: "orbit-read" });
    const cameras = await cdp.send("Runtime.queryObjects", { prototypeObjectId: prototype.result.objectId, objectGroup: "orbit-read" });
    const result = await cdp.send("Runtime.callFunctionOn", { objectId: cameras.objects.objectId,
      functionDeclaration: "function(){return Array.from(this).find(c=>c.isPerspectiveCamera && c.fov===45 && c.aspect!==1).position.toArray()}", returnByValue: true });
    await cdp.send("Runtime.releaseObjectGroup", { objectGroup: "orbit-read" });
    return result.result.value;
  }
  if (((await position())[2] < 0) === below) return;
  const rect = await cdp.evaluate(`(() => {const r=document.querySelector('#view canvas').getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height}})()`);
  const x = rect.x + rect.w * .8, y = rect.y + rect.h * .4;
  await cdp.send("Input.dispatchMouseEvent", { type: "mousePressed", x, y, button: "left", buttons: 1, clickCount: 1 });
  for (let i = 1; i <= 12; i++) await cdp.send("Input.dispatchMouseEvent", {
    type: "mouseMoved", x: x - rect.h * .5 * i / 12, y, button: "left", buttons: 1,
  });
  await cdp.send("Input.dispatchMouseEvent", { type: "mouseReleased", x: x - rect.h * .5, y, button: "left", buttons: 0, clickCount: 1 });
  let previous = await position();
  await until(async () => {
    const next = await position(), stable = Math.hypot(...next.map((v, i) => v - previous[i])) < .001;
    previous = next;
    return stable && ((next[2] < 0) === below);
  }, "camera orbit settles on the selected side");
}

async function openSketchTool(action) {
  async function settledClick(selector) {
    let previousBox;
    const target = await until(async () => {
      const box = await cdp.evaluate(`(() => {
        const e=document.querySelector(${JSON.stringify(selector)});
        e.scrollIntoView({block:'nearest',inline:'nearest'});
        const r=e.getBoundingClientRect(), x=r.x+r.width/2,y=r.y+r.height/2;
        return r.width && r.height && e.contains(document.elementFromPoint(x,y)) ? {x,y} : null;
      })()`);
      const stable = box && previousBox && box.x === previousBox.x && box.y === previousBox.y;
      previousBox = box;
      return stable && box;
    }, `settled sketch menu control ${selector}`);
    await clickAt(target.x, target.y);
  }
  for (const menu of [`.sketch-menu:has([data-sketch-tool="${action}"])`, `.sketch-menu .sketch-flyout > details:has([data-sketch-tool="${action}"])`]) {
    if (!await cdp.evaluate(`document.querySelector(${JSON.stringify(menu)}).open`)) await settledClick(`${menu} > summary`);
    await until(() => cdp.evaluate(`document.querySelector(${JSON.stringify(menu)}).open`), "sketch submenu open");
  }
  await settledClick(`[data-sketch-tool="${action}"]`);
  await until(() => cdp.evaluate(`!document.querySelector('.sketch-menu:has([data-sketch-tool="${action}"])').open`), "sketch tool activated");
}

async function workPlanePoint(z, point = [0, 0]) {
  const state = await request("/api/session");
  await click("#construction-plane-open-panel");
  await choose("#construction-plane-method", "plane_offset");
  await choose('[data-plane-field="reference_mode"]', "plane");
  await choose('[data-plane-field="plane_ref"]', "world-xy");
  await type('[data-plane-field="distance"]', z);
  await click("#construction-plane-create");
  await waitHistory("plane_offset", state.history.filter((n) => n.op === "plane_offset").length + 1);
  await click('[data-op="sketch"]');
  await waitHistory("sketch", state.history.filter((n) => n.op === "sketch").length + 1);
  const sketch = await historyNode("sketch");
  const previous = Object.keys(sketch.params.points || {});
  await openSketchTool("sketch_point");
  await type("#sketch-tool-points", JSON.stringify([point]));
  await click("#sketch-tool-apply");
  const updated = await until(async () => {
    const n = await historyNode("sketch");
    return Object.keys(n.params.points || {}).some((id) => !previous.includes(id)) && n;
  }, "sketch point created through precision UI");
  const id = Object.keys(updated.params.points).find((id) => !previous.includes(id));
  vector(updated.params.points[id], point);
  assert.equal(updated.params.plane_ref, (await historyNode("plane_offset")).params.name || `plane:${(await historyNode("plane_offset")).id}`);
  return { sketch: updated.id, point: id };
}

async function sketchWedgeSupport() {
  const empty = await load("empty");
  assert.deepEqual(empty.history, [], "start with an empty document");
  assert.deepEqual((await native()).bodies, {}, "no support body loaded");
  await click("#construction-plane-open-panel");
  await choose("#construction-plane-method", "plane_offset");
  await choose('[data-plane-field="reference_mode"]', "plane");
  await choose('[data-plane-field="plane_ref"]', "world-xz");
  await type('[data-plane-field="distance"]', -5);
  await click("#construction-plane-create");
  await waitHistory("plane_offset", 1);
  await click('[data-op="sketch"]');
  await waitHistory("sketch", 1);
  const defaults = Object.keys((await historyNode("sketch")).params.lines);
  await openSketchTool("construction_toggle");
  await type('[data-sketch-param="ids"]', defaults.join(","));
  await click("#sketch-tool-apply");
  await until(async () => {
    const construction = (await historyNode("sketch")).params.construction || [];
    return defaults.every((id) => construction.includes(id));
  }, "default rectangle is construction geometry");
  const vertices = [[-5, 0], [45, 0], [45, -14.5], [-5, -9.5]];
  for (let i = 0; i < vertices.length; i++) {
    await openSketchTool("line");
    await type("#sketch-tool-points", JSON.stringify([vertices[i], vertices[(i + 1) % vertices.length]]));
    await click("#sketch-tool-apply");
    await until(async () => Object.keys((await historyNode("sketch")).params.lines).length === defaults.length + i + 1, "wedge profile line created");
  }
  await click('[data-op="sketch_extrude"]');
  await until(async () => (await dom("#profile-regions"))?.options.length === 1, "closed wedge profile region");
  const regions = (await dom("#profile-regions")).options;
  await choose("#profile-regions", regions[0].value);
  await type("#profile-depth-angle", 10);
  await choose("#profile-result-mode", "separate");
  await click("#profile-apply");
  await waitHistory("sketch_extrude", 1);
  assert.equal((await dom("#profile-panel")).hidden, true);
  const bodies = Object.values((await native()).bodies);
  assert.equal(bodies.length, 1);
  return bodies[0];
}

async function sketchToHole(placement, target, below = true) {
  await click('[data-op="hole"]');
  await type("#hole-sketch-id", placement.sketch);
  await type("#hole-sketch-entities", placement.point);
  await type("#hole-diameter", 2);
  await choose("#hole-depth-mode", "to_object");
  await orbitBelow(below);
  await click("#hole-target-pick");
  await pickPoint(target);
  await until(async () => /Termination face \d+/.test((await dom("#hole-target-readout")).text), "termination face shown");
  await until(async () => !(await dom("#hole-apply")).disabled, "To command ready");
}

test("browser: CMD-SO-HOLE-PLACEMENT-FROM-SKETCH: To sloped termination, unreachable and behind targets", async (t) => {
  await load("to-sloped");
  const support = Object.values((await native()).bodies)[0];
  const placement = await workPlanePoint(25);
  await sketchToHole(placement, [3, 2, 10.3]);
  await click("#hole-apply");
  await waitHistory("hole", 1);
  near(support.volume - Object.values((await native()).bodies)[0].volume, 10 * Math.PI);
  assert.equal((await historyNode("hole")).params.extent, "to_object");
  t.diagnostic(`valid screenshot: ${await screenshot("hole-to-sloped-valid")}`);
  await orbitBelow(false);
  const miss = await workPlanePoint(25, [80, 0]);
  await sketchToHole(miss, [3, 2, 10.3]);
  let before = await savedSnapshot();
  await click("#hole-apply");
  await until(async () => /unreachable/i.test((await dom("#hole-error")).text), "unreachable To rejection");
  await unchanged(before);
  t.diagnostic(`invalid screenshot: ${await screenshot("hole-to-unreachable")}`);
  await click("#hole-cancel");
  await orbitBelow(false);
  const behind = await workPlanePoint(-5);
  await sketchToHole(behind, [3, 2, 20], false);
  before = await savedSnapshot();
  await click("#hole-apply");
  await until(async () => /behind/i.test((await dom("#hole-error")).text), "behind To rejection");
  await unchanged(before);
  t.diagnostic(`invalid screenshot: ${await screenshot("hole-to-behind")}`);
});

const holeRows = [
  ["CMD-SO-HOLE-PLACEMENT-AT-POINT", "point", 40 * Math.PI],
  ["CMD-SO-HOLE-PLACEMENT-FROM-SKETCH", "sketch", 80 * Math.PI],
  ["CMD-SO-SIMPLE-HOLE", "simple", 40 * Math.PI],
  ["CMD-SO-COUNTERBORE-HOLE", "counterbore", 64 * Math.PI],
  ["CMD-SO-COUNTERSINK-HOLE", "countersink", 152 * Math.PI / 3],
  ["CMD-SO-HOLE-TAP-THREAD-DRILL-POINT-VARIANTS", "tapped", null],
];
for (const [id, style, removed] of holeRows) test(`browser: ${id}: real hole form, native geometry, transactional rejection`, async (t) => {
  await load(style === "sketch" ? "sketch" : "holes");
  const target = style === "point" ? [5, 5, 10] : [10, 10, 10];
  if (style === "sketch") {
    await click('[data-op="hole"]');
    const sketch = await historyNode("sketch");
    await type("#hole-sketch-id", sketch.id);
    await type("#hole-sketch-entities", "c1,c2");
  } else await openHole([3, 3, 10], target);
  await type("#hole-diameter", style === "tapped" ? 8.5 : 4);
  await type("#hole-depth", style === "tapped" ? 8 : 10);
  if (["counterbore", "countersink", "tapped"].includes(style)) await choose("#hole-style", style);
  if (style === "counterbore") {
    await type("#hole-counterbore-diameter", 8);
    await type("#hole-counterbore-depth", 2);
  } else if (style === "countersink") {
    await type("#hole-countersink-diameter", 8);
    await type("#hole-countersink-angle", 90);
  } else if (style === "tapped") {
    await choose("#hole-thread-designation", "M10x1.5");
    await type("#hole-thread-length", 8);
    await type("#hole-drill-tip-angle", 118);
  }
  await until(async () => !(await dom("#hole-apply")).disabled, "hole form ready after asynchronous selection clearing");
  assert.equal((await dom("#hole-apply")).disabled, false);
  await click("#hole-apply");
  await waitHistory("hole", 1);
  await until(async () => /complete|created|applied/i.test((await dom("#status")).text), "hole completion DOM");
  const observed = await native();
  const bodies = Object.values(observed.bodies);
  assert.equal(bodies.length, 1);
  const body = bodies[0];
  const centers = style === "sketch" ? [[15, 5], [5, 15]] : [target.slice(0, 2)];
  if (removed !== null) near(4000 - body.volume, removed);
  for (const center of centers) {
    assert.ok(body.cylinders.some((c) => Math.abs(c.origin[0] - center[0]) < 1e-6 && Math.abs(c.origin[1] - center[1]) < 1e-6));
  }
  if (style === "counterbore") {
    for (const [z, radius] of [[10, 4], [8, 4], [8, 2], [0, 2]])
      assert.ok(body.circles.some((c) => c.every((v, i) => Math.abs(v - [10, 10, z, radius][i]) < 1e-6)));
    assert.equal(body.cones.length, 0);
  } else if (style === "countersink") {
    assert.equal(body.cones.length, 1);
    near(body.cones[0].angle, Math.PI / 4);
  } else if (style === "tapped") {
    const radius = 4.25, exit = radius - 2 * Math.tan(59 * Math.PI / 180);
    near(4000 - body.volume, Math.PI * radius**2 * 8 + Math.PI * 2/3 * (radius**2 + radius*exit + exit**2));
    near(body.cones[0].angle, 59 * Math.PI / 180);
    near(body.cones[0].apex[2], 2 - radius / Math.tan(59 * Math.PI / 180));
    const callout = (await request("/api/session")).thread_callouts.at(-1);
    assert.equal(callout.designation, "M10x1.5");
    near(callout.length, 8);
  } else {
    assert.equal(body.cylinders.length, centers.length);
    for (const center of centers) for (const z of [0, 10])
      assert.ok(body.circles.some((c) => c.every((v, i) => Math.abs(v - [...center, z, 2][i]) < 1e-6)));
  }
  t.diagnostic(`valid screenshot: ${await screenshot(`${style}-valid`)}`);
  if (style !== "sketch") await openHole([3, 3, 10], target);
  else await click('[data-op="hole"]');
  const before = await savedSnapshot();
  if (style === "point") {
    const selection = (await request("/api/session")).selection;
    const surface = (await request("/api/session")).face_surfaces.find((s) => s.id === selection.id);
    const d = [25, 5, 10].map((v, i) => v - selection.point[i]);
    await type("#hole-offset-u", d.reduce((v, n, i) => v+n*surface.x_axis[i], 0));
    await type("#hole-offset-v", d.reduce((v, n, i) => v+n*surface.y_axis[i], 0));
  } else if (style === "sketch") await type("#hole-sketch-entities", "line");
  else await type(style === "counterbore" ? "#hole-counterbore-depth" : style === "countersink" ? "#hole-countersink-diameter" : style === "tapped" ? "#hole-diameter" : "#hole-depth",
    style === "counterbore" ? -1 : style === "countersink" ? 3 : style === "tapped" ? 10.5 : 0);
  if (["point", "sketch"].includes(style)) await until(async () => !(await dom("#hole-apply")).disabled, "invalid hole submission ready");
  await click("#hole-apply");
  if (!["point", "sketch"].includes(style)) assert.equal((await dom("#hole-apply")).disabled, true);
  await until(async () => /failed|invalid|outside|positive|match|circle|finite|point|face/i.test((await dom("#hole-error")).text), "visible hole rejection");
  await unchanged(before);
  t.diagnostic(`rejection screenshot: ${await screenshot(`${style}-invalid`)}`);
});

async function openThread(point = [5, 0, 5], repeat = false) {
  await click('[data-op="thread"]');
  if (repeat) await click("#thread-repeat");
  await until(async () => !(await dom("#thread-panel")).hidden, "thread panel");
  await until(async () => !(await request("/api/session")).selection, "cleared thread selection");
  await pickPoint(point);
  const selection = await until(async () => (await request("/api/session")).selection, "cylinder picked");
  const state = await request("/api/session");
  assert.equal(state.face_surfaces.find((s) => s.id === selection.id).kind, "cylinder");
  return selection;
}
async function configureThread(mode, length, full = false) {
  await choose("#thread-designation", "M10x1.5");
  await choose("#thread-mode", mode);
  await check("#thread-full-length", false);
  await type("#thread-length", length);
  await check("#thread-full-length", full);
  await type("#thread-offset", 0);
}
async function assertThread(bodyId, mode, length, baseline) {
  const state = await request("/api/session");
  const node = state.history.filter((n) => n.op === "thread" && n.params.body_id === bodyId).at(-1);
  for (const [field, value] of Object.entries({ mode, designation: "M10x1.5", pitch: 1.5, hand: "right", fit_class: "6g" }))
    assert.equal(node.params[field], value);
  near(node.params.length / node.params.pitch, length / 1.5);
  near(node.query.surface.radius * 2, 10);
  vector(node.query.surface.axis_direction, [0, 0, 1]);
  const observed = (await native()).bodies[bodyId];
  if (mode === "cosmetic") {
    near(observed.volume, baseline.volume);
    assert.equal(observed.brep_sha, baseline.brep_sha);
    assert.equal(observed.faces, baseline.faces);
    assert.equal(observed.edges, baseline.edges);
  } else {
    assert.ok(observed.volume < baseline.volume);
    assert.ok(observed.helical_faces.length > 0);
    if (observed.roots.length) {
      const roots = observed.roots;
      assert.equal(roots[0].length, length === 6 ? 4 : 7);
      for (const section of roots) for (let i = 1; i < section.length; i++) near(section[i][0] - section[i-1][0], 1.5, 2e-4);
      const phase = .75 - 1.5*Math.atan2(node.query.radial[1], node.query.radial[0])/(2*Math.PI);
      for (let angle = 0; angle < 2; angle++) roots[angle].forEach(([z, radius], turn) => {
        const start = ((phase + angle*.375)%1.5 + 1.5)%1.5;
        near(z, start + turn*1.5, 2e-4);
        near(2*radius, observed.root_diameter, 2e-4);
      });
      near(roots[1][0][0] - roots[0][0][0], .375, 2e-4);
      vector(observed.groove_extent, [0, length], 2e-5);
      if (length === 6) {
        near(observed.intact_remainder.volume, 100*Math.PI, 1e-5);
        near(observed.intact_remainder.bbox[0][2], 6);
        near(observed.intact_remainder.bbox[1][2], 10);
      }
    }
  }
  await until(async () => /M10|1.5/.test((await dom("#thread-callout-readout")).text), "thread callout DOM");
  return node;
}
async function pickGroove(bodyId) {
  const state = await request("/api/session");
  const mesh = state.bodies.find((body) => body.id === bodyId).mesh;
  const faces = (await native()).bodies[bodyId].helical_faces;
  const candidates = mesh.tri_face_ids.flatMap((face, index) => {
    if (!faces.includes(face)) return [];
    const vertices = mesh.indices.slice(index*3, index*3 + 3).map((vertex) => mesh.positions.slice(vertex*3, vertex*3 + 3));
    const center = [0, 1, 2].map((axis) => vertices.reduce((sum, point) => sum + point[axis]/3, 0));
    return center[0] > 2 && center[1] > 2 && center[2] > 2 && center[2] < 5 ? [center] : [];
  }).sort((a, b) => b[0] + b[1] - a[0] - a[1]);
  assert.ok(candidates.length, "triangulated groove hit target");
  await filterOnly("body_face");
  await pickPoint(candidates[0]);
  const selected = await until(async () => (await request("/api/session")).filtered_selection, "groove selected");
  assert.equal(selected.kind, "body_face");
  assert.ok(faces.includes(Number(selected.id.split(":").at(-1))), "real viewport hit selects a native BSpline groove face");
  await until(async () => (await dom("#filtered-selection-readout")).text.includes(selected.id), "groove selection DOM");
  assert.ok((await dom("#filtered-selection-readout")).text.includes(selected.id));
}
for (const suffix of ["THREAD", "COSMETIC-THREAD", "MODELED-THREAD", "REPEAT-THREAD", "FULL-PARTIAL-LENGTH"])
  test(`browser: ${threadPrefix}${suffix}: real thread controls and native session invariants`, async (t) => {
    for (const variant of suffix === "REPEAT-THREAD" ? ["modeled", "cosmetic"] : [suffix === "COSMETIC-THREAD" ? "cosmetic" : "modeled"]) {
      const initial = await load("thread");
      const ids = initial.bodies.map((body) => body.id);
      const baseline = (await native()).bodies;
      assert.equal(ids.length, 2);
      const mode = variant;
      const length = ["THREAD", "FULL-PARTIAL-LENGTH"].includes(suffix) ? 10 : 6;
      await openThread();
      await configureThread(mode, length, length === 10);
      await click("#thread-apply");
      await waitHistory("thread", 1);
      let node = await assertThread(ids[0], mode, length, baseline[ids[0]]);
      if (suffix === "MODELED-THREAD") await pickGroove(ids[0]);
      t.diagnostic(`valid screenshot: ${await screenshot(`${suffix}-${mode}-valid`)}`);
      if (suffix === "THREAD" || suffix === "FULL-PARTIAL-LENGTH") {
        await edit(node, "full_length", false);
        await edit(node, "length", 6);
        await replay(node);
        await until(async () => (await historyNode("thread")).params.length === 6, "edited partial thread");
        node = await assertThread(ids[0], mode, 6, baseline[ids[0]]);
      }
      if (suffix === "REPEAT-THREAD") {
        await click(`#body-list button:nth-of-type(2)`);
        await until(async () => (await request("/api/session")).active_body_id === ids[1], "second cylinder active");
        await openThread([35, 0, 5], true);
        assert.equal((await dom("#thread-mode")).value, mode);
        assert.equal((await dom("#thread-length")).value, "6");
        await click("#thread-apply");
        await waitHistory("thread", 2);
        await assertThread(ids[1], mode, 6, baseline[ids[1]]);
        await click('[data-op="thread"]');
        await click("#thread-repeat");
        await until(async () => !(await request("/api/session")).selection, "repeat clears selection");
        await pickPoint([30, 0, 10]);
        await until(async () => (await request("/api/session")).selection, "planar repeat target");
        const before = await savedSnapshot();
        await click("#thread-apply");
        assert.equal((await dom("#thread-apply")).disabled, true);
        assert.match((await dom("#thread-panel")).text, /cylindrical/i);
        await unchanged(before);
      } else {
        const before = await savedSnapshot();
        await edit(node, suffix === "COSMETIC-THREAD" ? "length" : "pitch", suffix === "COSMETIC-THREAD" ? 11 : 0);
        await replay(node);
        await until(async () => /outside|invalid|failed|positive|finite/i.test((await dom("#status")).text), "thread edit rejection");
        await unchanged(before);
      }
      t.diagnostic(`screenshot: ${await screenshot(`${suffix}-rejected`)}`);
    }
  });

async function patternField(op, name, value) {
  await type(`[data-pattern-fields="${op}"] [data-pattern-number="${name}"]`, value);
}
async function patternVector(op, name, values) {
  for (let i = 0; i < 3; i++)
    await type(`[data-pattern-fields="${op}"] [data-pattern-vector="${name}"] label:nth-child(${i+1}) input`, values[i]);
}
for (const [suffix, fixture, op] of [["RECTANGULAR-PATTERN", "rectangular", "pattern_rect"],
  ["CIRCULAR-PATTERN", "circular", "pattern_circ"], ["MIRROR", "mirror", "mirror"]])
  test(`browser: ${patternPrefix}${suffix}: actual pattern form, exact transforms and transactional rejection`, async (t) => {
    await load(fixture);
    const original = (await native()).bodies;
    await click(`[data-op="${op}"]`);
    assert.equal((await dom("#solid-pattern-panel")).hidden, false);
    if (op === "pattern_rect") {
      for (const [name, value] of Object.entries({ count_u: 3, count_v: 1, spacing_u: 20, spacing_v: 0 })) await patternField(op, name, value);
      await patternVector(op, "dir_u", [1, 0, 0]);
      await patternVector(op, "dir_v", [0, 1, 0]);
    } else if (op === "pattern_circ") {
      await patternField(op, "count", 4);
      await patternField(op, "angle_deg", 360);
      await patternVector(op, "axis_origin", [0, 0, 0]);
      await patternVector(op, "axis_dir", [0, 0, 1]);
    } else {
      await patternVector(op, "point", [0, 0, 0]);
      await patternVector(op, "normal", [1, 0, 0]);
      await check("#solid-pattern-keep-original", true);
    }
    await choose("#solid-pattern-result-mode", "separate");
    await click("#solid-pattern-apply");
    const state = await waitHistory(op, 1);
    const observed = (await native()).bodies;
    const bodies = Object.values(observed);
    const count = op === "pattern_rect" ? 3 : op === "pattern_circ" ? 4 : 2;
    assert.equal(bodies.length, count);
    near(bodies.reduce((sum, body) => sum+body.volume, 0), count*1000);
    const ident = Object.keys(original)[0];
    assert.equal(observed[ident].brep_sha, original[ident].brep_sha);
    if (op === "pattern_rect") {
      const boxes = bodies.map((b) => b.bbox).sort((a, b) => a[0][0]-b[0][0]);
      boxes.forEach(([low, high], i) => { vector(low, [i*20, 0, 0]); vector(high, [i*20+10, 10, 10]); });
    } else if (op === "pattern_circ") {
      for (const center of [[15,0,5],[0,15,5],[-15,0,5],[0,-15,5]])
        assert.ok(bodies.some((b) => b.center.every((v, i) => Math.abs(v-center[i]) < 1e-6)));
    } else {
      vector(bodies.find((b) => b.center[0] < 0).bbox[0], [-12, 0, 0]);
      vector(bodies.find((b) => b.center[0] < 0).bbox[1], [-2, 10, 10]);
    }
    assert.equal(await cdp.evaluate("document.querySelectorAll('#body-list button').length"), count);
    assert.ok((await dom("#history")).text.length > 0);
    t.diagnostic(`valid screenshot: ${await screenshot(`${suffix}-valid`)}`);
    await click(`[data-op="${op}"]`);
    const before = await savedSnapshot();
    if (op === "pattern_rect") await patternField(op, "count_u", 1.5);
    else await patternVector(op, op === "mirror" ? "normal" : "axis_dir", [0, 0, 0]);
    await click("#solid-pattern-apply");
    if (op === "pattern_rect") {
      const rejected = await dom('[data-pattern-fields="pattern_rect"] [data-pattern-number="count_u"]');
      assert.equal(rejected.valid, false);
      assert.ok(rejected.validationMessage, "native validation message for fractional instance count");
    }
    else await until(async () => /zero|nonzero|direction|normal|invalid/i.test((await dom("#solid-pattern-error")).text), "pattern rejection");
    await unchanged(before);
    assert.equal(state.bodies.length, count);
    t.diagnostic(`invalid screenshot: ${await screenshot(`${suffix}-invalid`)}`);
  });

test(`browser: ${patternPrefix}PATTERN-COMPUTE-OPTIMIZED-IDENTICAL-ADJUST: actual compute selector and wedge metrology`, async (t) => {
  await load("blind");
  await openHole([0, 0, 10], [0, 0, 10]);
  await type("#hole-diameter", 2);
  await type("#hole-depth", 6);
  await click("#hole-apply");
  await waitHistory("hole", 1);
  await click('[data-op="pattern_feature"]');
  await type('#feature-pattern-linear [data-pattern-number="count"]', 3);
  await type('#feature-pattern-linear [data-pattern-number="spacing"]', 20);
  await choose("#feature-pattern-compute", "identical");
  await click("#solid-pattern-apply");
  await waitHistory("pattern_feature", 1);
  const blindNode = await historyNode("pattern_feature");
  const identical = Object.values((await native()).bodies)[0];
  near(identical.volume, 5000 - 18 * Math.PI);
  await edit(blindNode, "compute", "optimized");
  await replay(blindNode);
  await until(async () => (await historyNode("pattern_feature")).params.compute === "optimized", "optimized compute edit");
  const optimized = Object.values((await native()).bodies)[0];
  near(optimized.volume, identical.volume);
  assert.equal(optimized.faces, identical.faces);
  assert.equal(optimized.edges, identical.edges);
  assert.deepEqual(optimized.shape_signature, identical.shape_signature);
  assert.equal((await dom(`#history li[data-id="${blindNode.id}"] [data-field="compute"]`)).value, "optimized");
  t.diagnostic(`valid screenshot: ${await screenshot("compute-optimized-valid")}`);
  const uiSupport = await sketchWedgeSupport(), referenceSupport = await request("/test-observation/wedge-support-reference");
  near(uiSupport.volume, referenceSupport.volume);
  assert.equal(uiSupport.faces, referenceSupport.faces);
  assert.equal(uiSupport.edges, referenceSupport.edges);
  assert.equal(JSON.stringify(uiSupport.shape_signature), JSON.stringify(referenceSupport.shape_signature), "UI wedge support face/edge signature equals the original fixture");
  uiSupport.bbox.forEach((corner, i) => vector(corner, referenceSupport.bbox[i]));
  t.diagnostic(`UI_SUPPORT_EQUALITY: ${JSON.stringify({ volume: [uiSupport.volume, referenceSupport.volume], faces: uiSupport.faces, edges: uiSupport.edges, shape_signature_sha256: sha(JSON.stringify(uiSupport.shape_signature)), bbox: uiSupport.bbox, reference_bbox: referenceSupport.bbox })}`);
  t.diagnostic(`valid screenshot: ${await screenshot("compute-ui-wedge-support")}`);
  const toPlacement = await workPlanePoint(25);
  await sketchToHole(toPlacement, [3, 2, 0]);
  await click("#hole-apply");
  await waitHistory("hole", 1);
  const uiSeed = Object.values((await native()).bodies)[0], referenceSeed = await request("/test-observation/wedge-reference");
  near(uiSeed.volume, referenceSeed.volume);
  assert.equal(JSON.stringify(uiSeed.shape_signature), JSON.stringify(referenceSeed.shape_signature), "UI seed exactly preserves the original row geometry");
  await click('[data-op="pattern_feature"]');
  await choose("#feature-pattern-layout", "linear");
  await type('#feature-pattern-linear [data-pattern-number="count"]', 3);
  await type('#feature-pattern-linear [data-pattern-number="spacing"]', 20);
  await choose("#feature-pattern-compute", "adjust");
  await click("#solid-pattern-apply");
  await waitHistory("pattern_feature", 1);
  vector((await request("/test-observation/depths")).depths, [10, 12, 14]);
  const node = await historyNode("pattern_feature");
  await edit(node, "compute", "identical");
  await replay(node);
  await until(async () => (await historyNode("pattern_feature")).params.compute === "identical", "identical compute edit");
  vector((await request("/test-observation/depths")).depths, [10, 10, 10]);
  assert.deepEqual((await dom(`#history li[data-id="${node.id}"] [data-field="compute"]`)).options.map((o) => o.value), ["adjust", "identical", "optimized"]);
  t.diagnostic(`valid screenshot: ${await screenshot("compute-valid")}`);
  await click('[data-op="pattern_feature"]');
  await choose("#feature-pattern-type", "extrude");
  assert.deepEqual((await dom("#feature-pattern-seed")).options, [], "no eligible extrusion seed in the wedge fixture");
  const before = await savedSnapshot();
  await click("#solid-pattern-apply");
  await until(async () => /choose an earlier supported feature/i.test((await dom("#solid-pattern-error")).text), "empty feature-seed rejection");
  await unchanged(before);
  assert.equal((await historyNode("pattern_feature")).params.compute, "identical");
  vector((await request("/test-observation/depths")).depths, [10, 10, 10]);
  t.diagnostic(`invalid screenshot: ${await screenshot("compute-invalid")}`);
  await choose("#feature-pattern-type", "hole");
  await choose("#feature-pattern-compute", "optimized");
  const beforeOptimized = await savedSnapshot();
  await click("#solid-pattern-apply");
  await until(async () => /fixed-distance termination.*use Adjust/i.test((await dom("#solid-pattern-error")).text), "To Object optimized server rejection");
  await unchanged(beforeOptimized);
  vector((await request("/test-observation/depths")).depths, [10, 10, 10]);
  t.diagnostic(`invalid screenshot: ${await screenshot("compute-optimized-invalid")}`);
  t.diagnostic("COVERAGE: Optimized equals Identical on a UI-created blind hole; wedge support is sketched and extruded through the UI from an empty document, with native volume, face/edge signature and bounding box equal to the original fixture. To Object seed uses a UI-created work plane and sketch point with a picked flat bottom, preserving wedge geometry and depths. Unknown compute stays Python/VM-only (no arbitrary selector values).");
});

async function filterOnly(kind) {
  await click('[popovertarget="selection-filters-menu"]');
  const inputs = await cdp.evaluate("Array.from(document.querySelectorAll('#selection-kind-options input'), e=>({value:e.value,checked:e.checked}))");
  for (const input of inputs) {
    await check(`#selection-kind-options input[value="${input.value}"]`, input.value === kind);
    await until(async () => !(await dom(`#selection-kind-options input[value="${input.value}"]`)).disabled, "filter update");
  }
  const state = await request("/api/session");
  assert.deepEqual(state.selection_filters.enabled_kinds, [kind]);
  await key("Escape");
}
for (const [suffix, kind] of [["MESH-BODIES", "mesh_body"], ["MESH-FACE-GROUPS", "mesh_face_group"], ["MESH-FACES", "mesh_face"]])
  test(`browser: ${selectionPrefix}${suffix}: real filter checkboxes and viewport picking`, async (t) => {
    const initial = await load("closed-mesh");
    const cube = Object.values(initial.mesh_bodies).find((b) => b.source_name === "closed_cube.obj");
    const patch = Object.values(initial.mesh_bodies).find((b) => b.source_name === "open_patch.stl");
    assert.equal(cube.triangle_count, 12);
    assert.equal(patch.triangle_count, 2);
    await filterOnly(kind);
    const before = await request("/api/session");
    const nativeBefore = (await native()).bodies;
    const meshGeometry = (body) => ({ vertices: body.vertices, triangles: body.triangles, normals: body.normals, face_groups: body.face_groups });
    await pickPoint([41.5, .5, 16]);
    let selected = await until(async () => (await request("/api/session")).filtered_selection && request("/api/session"), "filtered mesh pick");
    const entity = selected.filtered_selection;
    assert.equal(entity.kind, kind);
    assert.equal(entity.id, kind === "mesh_body" ? cube.id : `${cube.id}:${kind}:${kind === "mesh_face" ? "t0" : "G_TOP"}`);
    if (kind === "mesh_face_group") {
      assert.deepEqual(cube.face_groups.G_TOP, [0, 1]);
      await pickPoint([40.5, 1.5, 16]);
      await until(async () => (await request("/api/session")).filtered_selection?.id === entity.id, "both top triangles resolve to the unique group");
    }
    if (kind === "mesh_face") {
      assert.deepEqual(cube.triangles[0], [4, 5, 6]);
      vector(entity.normal, [0, 0, 1]);
    }
    assert.deepEqual(meshGeometry(selected.mesh_bodies[cube.id]), meshGeometry(before.mesh_bodies[cube.id]));
    await until(async () => (await dom("#filtered-selection-readout")).text.includes(kind === "mesh_body" ? cube.id : kind === "mesh_face" ? "t0" : "G_TOP"), "filtered mesh selection readout rendered");
    assert.ok((await dom("#filtered-selection-readout")).text.includes(kind === "mesh_body" ? cube.id : kind === "mesh_face" ? "t0" : "G_TOP"));
    if (kind === "mesh_body") {
      await pickPoint([61.5, .5, 5]);
      selected = await until(async () => {
        const s = await request("/api/session");
        return s.filtered_selection?.id === patch.id && s;
      }, "open patch mesh-body pick");
      assert.deepEqual(meshGeometry(selected.mesh_bodies[patch.id]), meshGeometry(before.mesh_bodies[patch.id]));
    }
    selected = await request("/api/session");
    for (const [id, body] of Object.entries(before.mesh_bodies)) assert.deepEqual(meshGeometry(selected.mesh_bodies[id]), meshGeometry(body));
    assert.deepEqual(selected.history, before.history, "selection performs no geometry/repair command");
    assert.deepEqual((await native()).bodies, nativeBefore, "selection leaves native geometry unchanged");
    t.diagnostic(`valid screenshot: ${await screenshot(`${suffix}-valid`)}`);
    await filterOnly("body");
    await pickPoint([5, 5, 10]);
    await until(async () => {
      const hit = (await request("/api/session")).filtered_selection;
      return hit?.kind === "body" && hit.id === "BODY_A";
    }, "wrong-kind target is a real selectable B-Rep body, not empty canvas");
    await filterOnly(kind);
    const selectionBefore = await request("/api/session");
    assert.equal(selectionBefore.filtered_selection, null);
    assert.equal((await dom("#filtered-selection-readout")).text, "Nothing selected");
    const invalidBefore = await savedSnapshot();
    await pickPoint([5, 5, 10]);
    await until(async () => /Selection rejected:/.test((await dom("#filtered-selection-error")).text), "wrong-kind B-Rep viewport pick rejected by mesh-only filter");
    assert.equal((await dom("#filtered-selection-readout")).text, "Nothing selected");
    const rejected = await request("/api/session");
    assert.deepEqual(rejected.filtered_selection, selectionBefore.filtered_selection);
    assert.deepEqual(rejected.selection, selectionBefore.selection);
    assert.deepEqual(rejected.selection_filters, selectionBefore.selection_filters);
    await unchanged(invalidBefore);
    t.diagnostic(`invalid screenshot: ${await screenshot(`${suffix}-invalid`)}`);
    t.diagnostic(`COVERAGE: real wrong-kind B-Rep viewport pick rejected. Arbitrary-ID clause ${kind === "mesh_body" ? "form/T-spline ID as mesh_body" : kind === "mesh_face_group" ? "G99" : "G_TOP group ID as mesh_face"} remains Python-only; no arbitrary-ID input exists.`);
  });

async function upload(path) {
  await click("#insert-mesh");
  const { root: document } = await cdp.send("DOM.getDocument");
  const { nodeId } = await cdp.send("DOM.querySelector", { nodeId: document.nodeId, selector: "#mesh-file-input" });
  assert.ok(nodeId);
  await cdp.send("DOM.setFileInputFiles", { nodeId, files: [path] });
}
async function importMesh(path) {
  const count = Object.keys((await request("/api/session")).mesh_bodies).length;
  await upload(path);
  assert.equal((await dom("#mesh-import-apply")).disabled, false);
  assert.equal(Object.keys((await request("/api/session")).mesh_bodies).length, count, "choosing a file does not import before confirmation");
  await choose("#mesh-units", "cm");
  await type("#mesh-scale", 2);
  await click("#mesh-import-apply");
}
test("browser: CMD-SU-SURFACE-FORM-MESH-MESH-INSERT: real file chooser, six imports and malformed-file rollback", async (t) => {
  const initial = await load("closed-mesh");
  const nativeBefore = (await native()).bodies;
  assert.equal((await dom("#mesh-import-apply")).disabled, true, "no file selected");
  let count = Object.keys(initial.mesh_bodies).length;
  for (const extension of ["stl", "obj", "3mf"]) for (const variant of ["open", "nonmanifold"]) {
    const name = `${variant}.${extension}`;
    await importMesh(join(directory, name));
    const state = await until(async () => {
      const s = await request("/api/session");
      return Object.keys(s.mesh_bodies).length === count + 1 && s;
    }, `imported ${name}`);
    count++;
    const body = Object.values(state.mesh_bodies).find((b) => b.source_name === name);
    assert.equal(body.selected_units, "cm");
    assert.equal(body.triangle_count, variant === "open" ? 2 : 3);
    near(body.scale, 2);
    vector(body.bbox.min, [0, 0, 0]);
    near(body.bbox.max[0], 20);
    near(body.bbox.max[1], 20);
    near(body.bbox.max[2], variant === "open" ? 0 : 20);
    assert.ok(body.topology_warnings.some((w) => w.code === (variant === "open" ? "open_surface" : "nonmanifold_edges")));
    assert.deepEqual(state.components, initial.components);
    await until(async () => (await dom("#mesh-import-status")).text.includes(name), "mesh import DOM status");
    assert.ok((await dom("#mesh-body-list")).text.includes(name));
  }
  assert.deepEqual((await native()).bodies, nativeBefore);
  t.diagnostic(`valid screenshot: ${await screenshot("insert-valid")}`);
  for (const name of ["corrupt.stl", "corrupt.obj", "corrupt.3mf", "range.obj", "range.3mf"]) {
    const before = await savedSnapshot();
    await importMesh(join(directory, name));
    await until(async () => /failed|invalid|malformed|out of range/i.test((await dom("#mesh-import-status")).text), `visible ${name} rejection`);
    await unchanged(before);
    assert.equal(Object.keys((await request("/api/session")).mesh_bodies).length, count);
  }
  t.diagnostic(`invalid screenshot: ${await screenshot("insert-invalid")}`);
});

for (const [suffix, command] of [["COMBINE-FACE-GROUPS", "mesh_combine_face_groups"], ["CREATE-FACE-GROUP", "mesh_create_face_group"]])
  test(`browser: ${meshPrefix}${suffix}: real mesh-processing panel and exact memberships`, async (t) => {
    const initial = await load("defects");
    const body = Object.values(initial.mesh_bodies)[0];
    await click("#mesh-body-list button");
    await until(async () => !(await dom("#mesh-tools-fields")).disabled, "mesh-body tools enabled");
    await choose("#mesh-command", command);
    assert.equal((await dom("#mesh-tools-fields")).disabled, false);
    if (command === "mesh_combine_face_groups") {
      const select = "#mesh-param-group_ids";
      // Native multiple-select options are real hit targets, not injected selections.
      await click(`${select} option[value="G_TOP"]`);
      await click(`${select} option[value="G_BOTTOM"]`, 2);
      await type("#mesh-param-group_id", "G_JOINED");
    } else {
      await type("#mesh-param-triangle_ids", "t0,t10");
      await type("#mesh-param-group_id", "G_USER");
    }
    await click("#mesh-operation-apply");
    const state = await until(async () => {
      const s = await request("/api/session");
      return s.mesh_bodies[body.id].face_groups[command === "mesh_create_face_group" ? "G_USER" : "G_JOINED"] && s;
    }, "new face group");
    const after = state.mesh_bodies[body.id];
    assert.deepEqual(after.vertices, body.vertices);
    assert.deepEqual(after.triangles, body.triangles);
    assert.equal(after.triangle_count, 12);
    if (command === "mesh_combine_face_groups") {
      assert.equal(Object.keys(after.face_groups).length, 5);
      assert.deepEqual(after.face_groups.G_JOINED, [0, 1, 2, 3]);
      assert.equal(after.watertight, true);
      assert.equal(after.orientable, true);
    } else {
      assert.deepEqual(after.face_groups.G_USER, [0, 10]);
      assert.deepEqual(after.face_groups.G_TOP, [1]);
      assert.deepEqual(after.face_groups.G_LEFT, [11]);
      const members = Object.values(after.face_groups).flat();
      assert.deepEqual([...members].sort((a, b) => a-b), Array.from({ length: 12 }, (_, i) => i));
      assert.equal(new Set(members).size, 12);
    }
    await until(async () => /complete|applied/i.test((await dom("#mesh-operation-status")).text), "mesh operation DOM completion");
    assert.ok((await dom("#mesh-body-list")).text.includes("defects-cube.obj"));
    t.diagnostic(`valid screenshot: ${await screenshot(`${suffix}-valid`)}`);
    if (command === "mesh_combine_face_groups") {
      assert.ok(!(await dom("#mesh-param-group_ids")).options.some((o) => o.value === "G99"));
      await click('#mesh-param-group_ids option[value="G_JOINED"]');
      assert.deepEqual((await dom("#mesh-param-group_ids")).options.filter((o) => o.selected).map((o) => o.value), ["G_JOINED"]);
      const before = await savedSnapshot();
      await click("#mesh-operation-apply");
      await until(async () => /at least two distinct existing face groups/i.test((await dom("#mesh-operation-status")).text), "one-group combine rejection");
      await unchanged(before);
      assert.deepEqual((await request("/api/session")).mesh_bodies[body.id].face_groups, after.face_groups);
      t.diagnostic(`invalid screenshot: ${await screenshot(`${suffix}-invalid`)}`);
      t.diagnostic("COVERAGE: one-group Combine rejected through the real panel. Arbitrary G99 clause remains Python-only; the multiple select only offers existing groups.");
    } else {
      const before = await savedSnapshot();
      await type("#mesh-param-triangle_ids", "t99");
      await click("#mesh-operation-apply");
      await until(async () => /unknown.*t99|failed/i.test((await dom("#mesh-operation-status")).text), "unknown triangle rejection");
      await unchanged(before);
      t.diagnostic(`invalid screenshot: ${await screenshot(`${suffix}-invalid`)}`);
    }
  });
