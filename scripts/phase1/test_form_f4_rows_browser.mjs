import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { once, EventEmitter } from "node:events";
import { createWriteStream } from "node:fs";
import { mkdir, mkdtemp, readFile, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import net from "node:net";
import path from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import test, { before, after } from "node:test";
import Form from "./static/form.js";
import View from "./static/view-display.js";
import { expectedFormFailureMessage } from "./test_form_status_oracle.mjs";

const ROOT = fileURLToPath(new URL("../../", import.meta.url));
const PYTHON = process.env.FORM_PYTHON || path.join(ROOT, ".venv/bin/python");
const RECIPE_FILE = process.env.FORM_F4_RECIPE_FILE || "scripts/phase1/test_form_f4_rows.py";
const ROWS = JSON.parse(execFileSync(PYTHON, ["-c",
  "import json,runpy,sys; print(json.dumps(runpy.run_path(sys.argv[1])['ROW_TESTS']))", RECIPE_FILE], { cwd: ROOT }));
const expectedRows = process.env.FORM_F4_RECIPE_FILE ? 22 : 40;
assert.equal(Object.keys(ROWS).length, expectedRows);
assert.equal(new Set(Object.values(ROWS)).size, expectedRows);
const sha = (bytes) => createHash("sha256").update(bytes).digest("hex");
const q = JSON.stringify;

// Run the existing literal recipes and independent numerical oracles against
// browser-generated requests. No Form request can take the HTTP fixture path.
const RECIPE_DRIVER = String.raw`
import base64, inspect, json, math, os, runpy, sys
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
module = runpy.run_path(os.environ.get("FORM_F4_RECIPE_FILE", "scripts/phase1/test_form_f4_rows.py"))
module[sys.argv[1]](api)
`;

function unpack(value) {
  if (value && typeof value === "object" && "$bytes" in value) return Buffer.from(value.$bytes, "base64");
  if (value && typeof value === "object" && "$float" in value) return Number(value.$float.replace("nan", "NaN").replace("inf", "Infinity"));
  if (Array.isArray(value)) return value.map(unpack);
  if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, unpack(v)]));
  return value;
}

class CDP extends EventEmitter {
  constructor(socket) {
    super(); this.socket = socket; this.sequence = 0; this.pending = new Map();
    socket.addEventListener("message", ({ data }) => {
      const message = JSON.parse(data);
      if (message.id) {
        const pending = this.pending.get(message.id);
        if (!pending) return;
        this.pending.delete(message.id); clearTimeout(pending.timer);
        if (message.error) pending.reject(new Error(`${pending.method}: ${JSON.stringify(message.error)}`));
        else pending.resolve(message.result);
      } else this.emit(message.method, message.params);
    });
    socket.addEventListener("close", () => {
      for (const pending of this.pending.values()) { clearTimeout(pending.timer); pending.reject(new Error("Chrome disconnected")); }
      this.pending.clear();
    });
  }
  static async connect(url) {
    const socket = new WebSocket(url);
    await once(socket, "open");
    return new CDP(socket);
  }
  send(method, params = {}) {
    return new Promise((resolve, reject) => {
      const id = ++this.sequence;
      const timer = setTimeout(() => { this.pending.delete(id); reject(new Error(`CDP timeout: ${method}`)); }, 120000);
      this.pending.set(id, { resolve, reject, timer, method });
      this.socket.send(JSON.stringify({ id, method, params }));
    });
  }
  async evaluate(expression) {
    const result = await this.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    assert.ok(!result.exceptionDetails, JSON.stringify(result.exceptionDetails));
    return result.result.value;
  }
  event(method, predicate = () => true) {
    let listener, timer;
    const cancel = () => { clearTimeout(timer); this.off(method, listener); };
    const promise = new Promise((resolve, reject) => {
      listener = (params) => { if (predicate(params)) { cancel(); resolve(params); } };
      timer = setTimeout(() => { cancel(); reject(new Error(`CDP event timeout: ${method}`)); }, 120000);
      this.on(method, listener);
    });
    promise.catch(() => {});
    return { promise, cancel };
  }
}

let server, chrome, cdp, browser, directory, lastDownload;
const browserErrors = [];

async function freePort() {
  const listener = net.createServer(); listener.listen(0, "127.0.0.1");
  await once(listener, "listening");
  const port = listener.address().port;
  await new Promise((resolve, reject) => listener.close((error) => error ? reject(error) : resolve()));
  assert.notEqual(port, 29229);
  return port;
}

async function waitFor(expression) {
  return cdp.evaluate(`(async () => {
    const deadline = Date.now() + 90000;
    while (Date.now() < deadline) {
      if (${expression}) return true;
      await new Promise(resolve => setTimeout(resolve, 30));
    }
    throw new Error(${q(`Timed out waiting for ${expression}`)});
  })()`);
}

async function ready() {
  await waitFor(`document.querySelector('#form-apply') && document.querySelector('#form-active option') &&
    document.querySelector('#native-brep-op') && !document.querySelector('#reset').disabled`);
}

async function navigate(reload = false) {
  const loaded = cdp.event("Page.loadEventFired");
  try {
    if (reload) await cdp.send("Page.reload", { ignoreCache: false });
    else await cdp.send("Page.navigate", { url: server.url });
    await loaded.promise;
    await ready();
  } finally { loaded.cancel(); }
}

before(async () => {
  directory = await mkdtemp(path.join(homedir(), ".form-f4-browser-"));
  const home = path.join(directory, "server-home"); await mkdir(home);
  await mkdir(path.join(directory, "downloads"));
  await mkdir(path.join(directory, "screenshots"));
  const log = createWriteStream(path.join(directory, "server.log"));
  const script = "import sys;sys.path.insert(0,'scripts/phase1');import viewer;viewer.SESSION.reset();s=viewer.ThreadingHTTPServer(('127.0.0.1',0),viewer.Handler);print(s.server_address[1],flush=True);s.serve_forever()";
  const child = spawn(PYTHON, ["-u", "-c", script], { cwd: ROOT,
    env: { ...process.env, HOME: home, XDG_CONFIG_HOME: path.join(home, "config") }, stdio: ["ignore", "pipe", "pipe"] });
  child.stderr.pipe(log);
  const lines = createInterface({ input: child.stdout });
  server = { child, lines, log };
  const port = await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`Viewer startup timeout: ${directory}/server.log`)), 45000);
    lines.once("line", (line) => { clearTimeout(timer); resolve(Number(line)); });
    child.once("error", (error) => { clearTimeout(timer); reject(error); });
    child.once("exit", (code) => { clearTimeout(timer); reject(new Error(`Viewer exited: ${code}`)); });
  });
  assert.ok(Number.isInteger(port) && port > 0);
  server.url = `http://127.0.0.1:${port}`;
  const chromeLog = createWriteStream(path.join(directory, "chrome.log"));
  const chromeChild = spawn(process.env.FORM_CHROME || "google-chrome", ["--headless=new",
    `--remote-debugging-port=${await freePort()}`, `--user-data-dir=${path.join(directory, "chrome-profile")}`,
    "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--no-first-run", "--no-default-browser-check",
    "--window-size=1440,1080", "about:blank"], { stdio: ["ignore", "ignore", "pipe"] });
  chrome = { child: chromeChild, log: chromeLog };
  chromeChild.stderr.pipe(chromeLog);
  const websocket = await new Promise((resolve, reject) => {
    let output = "";
    const timer = setTimeout(() => reject(new Error(`Chrome startup timeout: ${directory}/chrome.log`)), 45000);
    chromeChild.stderr.on("data", (chunk) => {
      output += chunk;
      const match = output.match(/DevTools listening on (ws:\/\/[^\s]+)/);
      if (match) { clearTimeout(timer); resolve(match[1]); }
    });
    chromeChild.once("error", (error) => { clearTimeout(timer); reject(error); });
    chromeChild.once("exit", (code) => { clearTimeout(timer); reject(new Error(`Chrome exited: ${code}`)); });
  });
  browser = await CDP.connect(websocket);
  const targets = await browser.send("Target.getTargets");
  const target = targets.targetInfos.find((info) => info.type === "page");
  assert.ok(target);
  const endpoint = new URL(websocket);
  cdp = await CDP.connect(`ws://${endpoint.host}/devtools/page/${target.targetId}`);
  cdp.on("Runtime.exceptionThrown", (event) => browserErrors.push(event.exceptionDetails.text + ": " + (event.exceptionDetails.exception?.description || "")));
  await Promise.all([cdp.send("Page.enable"), cdp.send("Runtime.enable"), cdp.send("Network.enable"),
    cdp.send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1080, deviceScaleFactor: 1, mobile: false })]);
  await browser.send("Browser.setDownloadBehavior", { behavior: "allowAndName", downloadPath: path.join(directory, "downloads"), eventsEnabled: true });
  console.log(`F4 real Chrome evidence: ${directory}`);
  await navigate();
});

after(async () => {
  if (cdp) cdp.socket.close();
  if (browser) browser.socket.close();
  for (const process of [chrome, server]) {
    if (!process) continue;
    if (process.child.exitCode === null) { const closed = once(process.child, "close"); process.child.kill(); await closed; }
    process.lines?.close(); process.log.end();
  }
});

async function http(endpoint, data) {
  assert.notEqual(endpoint, "/api/form", "Form operations must be generated by trusted browser input");
  const response = await fetch(server.url + endpoint, { method: data === null || data === undefined ? "GET" : "POST",
    headers: Buffer.isBuffer(data) ? { "Content-Type": "application/octet-stream" } : { "Content-Type": "application/json" },
    body: data === null || data === undefined ? undefined : Buffer.isBuffer(data) ? data : JSON.stringify(data) });
  const bytes = Buffer.from(await response.arrayBuffer());
  return { status: response.status, payload: JSON.parse(bytes), bytes };
}

async function snapshot(selector) {
  return cdp.evaluate(`(() => { const e = document.querySelector(${q(selector)});
    if (!e) return null;
    return { value: e.value, checked: e.checked, disabled: e.disabled, text: e.textContent,
      options: e.options ? Array.from(e.options, o => ({ value: o.value, text: o.textContent })) : null };
  })()`);
}

async function click(selector) {
  const point = await cdp.evaluate(`(async () => {
    const e = document.querySelector(${q(selector)});
    if (!e || e.disabled) throw new Error('Missing/disabled control: ' + ${q(selector)});
    e.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' });
    await new Promise(requestAnimationFrame);
    const r = e.getBoundingClientRect(), style = getComputedStyle(e);
    if (!r.width || !r.height || style.visibility === 'hidden') throw new Error('Invisible control: ' + ${q(selector)});
    const x = Math.max(0, r.left) + (Math.min(innerWidth, r.right) - Math.max(0, r.left)) / 2;
    const y = Math.max(0, r.top) + (Math.min(innerHeight, r.bottom) - Math.max(0, r.top)) / 2;
    const hit = document.elementFromPoint(x, y);
    if (hit !== e && !e.contains(hit)) throw new Error('Obscured control: ' + ${q(selector)} + ' by ' + hit?.outerHTML.slice(0, 150));
    return { x, y };
  })()`);
  await cdp.send("Input.dispatchMouseEvent", { type: "mousePressed", button: "left", clickCount: 1, ...point });
  await cdp.send("Input.dispatchMouseEvent", { type: "mouseReleased", button: "left", clickCount: 1, ...point });
}

async function key(key, code = key, windowsVirtualKeyCode, modifiers = 0) {
  const params = { key, code, windowsVirtualKeyCode, modifiers };
  await cdp.send("Input.dispatchKeyEvent", { type: "keyDown", ...params });
  await cdp.send("Input.dispatchKeyEvent", { type: "keyUp", ...params });
}

async function type(selector, value) {
  await click(selector);
  await key("a", "KeyA", 65, 2);
  await cdp.send("Input.insertText", { text: value });
  await key("Tab", "Tab", 9);
  assert.equal((await snapshot(selector)).value, value, `Typed panel value ${selector}`);
}

async function check(selector, checked) {
  if ((await snapshot(selector)).checked !== checked) await click(selector);
  assert.equal((await snapshot(selector)).checked, checked, `Visible checkbox ${selector}`);
}

async function select(selector, value) {
  const state = await snapshot(selector);
  assert.ok(state?.options, `Visible select ${selector}`);
  const index = state.options.findIndex((option) => option.value === value);
  assert.ok(index >= 0, `${selector} lacks option ${value}`);
  if (state.value === value) return;
  await click(selector);
  await key("Home", "Home", 36);
  for (let i = 0; i < index; i++) await key("ArrowDown", "ArrowDown", 40);
  await key("Enter", "Enter", 13);
}

async function generated(endpoint, action) {
  const requests = new Map();
  const onRequest = (event) => { if (new URL(event.request.url).pathname === endpoint && event.request.method === "POST") requests.set(event.requestId, event.request); };
  cdp.on("Network.requestWillBeSent", onRequest);
  const finished = cdp.event("Network.loadingFinished", (event) => requests.has(event.requestId));
  const responses = new Map();
  const onResponse = (event) => { if (requests.has(event.requestId)) responses.set(event.requestId, event.response.status); };
  cdp.on("Network.responseReceived", onResponse);
  try {
    await action();
    const event = await finished.promise;
    const body = await cdp.send("Network.getResponseBody", { requestId: event.requestId });
    const bytes = Buffer.from(body.body, body.base64Encoded ? "base64" : "utf8");
    await ready();
    return { status: responses.get(event.requestId), payload: JSON.parse(bytes), bytes,
      request: JSON.parse(requests.get(event.requestId).postData || "{}") };
  } finally {
    finished.cancel(); cdp.off("Network.requestWillBeSent", onRequest); cdp.off("Network.responseReceived", onResponse);
  }
}

async function save() {
  await ready();
  const began = browser.event("Browser.downloadWillBegin");
  const completed = browser.event("Browser.downloadProgress", (event) => event.state === "completed");
  try {
    const result = await generated("/api/document/save", () => click("#save-document"));
    assert.equal(result.status, 200);
    const download = await began.promise;
    assert.match(download.suggestedFilename, /\.cadworkbench\.json$/);
    assert.equal((await completed.promise).guid, download.guid);
    lastDownload = path.join(directory, "downloads", download.guid);
    const bytes = await readFile(lastDownload);
    assert.deepEqual(bytes, result.bytes, "Save download must contain the actual HTTP document bytes");
    return { ...result, bytes };
  } finally { began.cancel(); completed.cancel(); }
}

async function panelCounts(session) {
  const state = await snapshot("#form-active");
  assert.deepEqual(state.options.map((option) => option.value), session.forms.length ? session.forms.map((form) => form.id) : [""]);
  assert.equal(state.value, session.active_form_id || "");
  for (const form of session.forms) assert.ok(state.options.find((option) => option.value === form.id).text.includes(form.name));
  for (const [kind, commands] of [["create", Form.CREATE], ["modify", Form.MODIFY], ["convert", Form.CONVERT]]) {
    assert.deepEqual((await snapshot(`#form-${kind}`)).options.map((option) => option.value), ["", ...commands]);
  }
}

function boundaryLoops(mesh) {
  const uses = new Map();
  for (let i = 0; i < mesh.indices.length; i += 3) {
    const triangle = mesh.indices.slice(i, i + 3);
    for (let j = 0; j < 3; j++) {
      const edge = [triangle[j], triangle[(j + 1) % 3]].sort((a, b) => a - b).join(":");
      uses.set(edge, (uses.get(edge) || 0) + 1);
    }
  }
  const adjacency = new Map();
  for (const [key, count] of uses) if (count === 1) {
    const [a, b] = key.split(":").map(Number);
    for (const [x, y] of [[a, b], [b, a]]) adjacency.set(x, [...(adjacency.get(x) || []), y]);
  }
  for (const neighbours of adjacency.values()) assert.equal(neighbours.length, 2);
  const pending = new Set(adjacency.keys());
  let loops = 0;
  while (pending.size) {
    loops++;
    const stack = [pending.values().next().value];
    while (stack.length) {
      const vertex = stack.pop();
      if (!pending.delete(vertex)) continue;
      stack.push(...adjacency.get(vertex));
    }
  }
  return { loops, vertices: [...adjacency.keys()].map((i) => mesh.positions.slice(3 * i, 3 * i + 3)) };
}

function bevelAngle(form) {
  const mesh=form.mesh,corner=form.cage.vertices[0];
  const points = Array.from({ length: mesh.positions.length / 3 }, (_, i) => mesh.positions.slice(3 * i, 3 * i + 3));
  const sub = (a, b) => a.map((x, k) => x - b[k]);
  const dot = (a, b) => a.reduce((sum, x, k) => sum + x * b[k], 0);
  const cross = (a, b) => [a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0]];
  const normals = [], uses = new Map();
  for (let i = 0; i < mesh.indices.length; i += 3) {
    const [a, b, c] = mesh.indices.slice(i, i + 3);
    const n = cross(sub(points[b], points[a]), sub(points[c], points[a]));
    normals.push(n.map((x) => x / Math.hypot(...n)));
    for (const [x, y] of [[a, b], [b, c], [c, a]]) {
      const edge = [x, y].sort((a, b) => a - b).join(":");
      uses.set(edge, [...(uses.get(edge) || []), i / 3]);
    }
  }
  const angles = [];
  for (const [edge, faces] of uses) {
    const [a, b] = edge.split(":").map((id) => points[Number(id)]);
    const m = a.map((x, k) => (x + b[k]) / 2), v = sub(a, b);
    if (faces.length === 2 && m[1] > 2.5 && m[1] < 7.5 && Math.max(Math.abs(m[0]-corner[0]), Math.abs(m[2]-corner[2])) < 5 &&
        Math.abs(v[1]) > Math.max(Math.abs(v[0]), Math.abs(v[2]))) {
      angles.push(Math.acos(Math.max(-1, Math.min(1, dot(normals[faces[0]], normals[faces[1]])))) * 180 / Math.PI);
    }
  }
  assert.ok(angles.length >= 10, "Non-vacuous central edge strip in rendered mesh packet");
  const maximum = Math.max(...angles);
  assert.ok(Number.isFinite(maximum));
  return maximum;
}

async function screenshot(row, state) {
  const result = await cdp.send("Page.captureScreenshot", { format: "png" });
  await writeFile(path.join(directory, "screenshots", `${row}.${state}.png`), Buffer.from(result.data, "base64"));
}

async function viewportScreenshot(row, state) {
  const clip = await cdp.evaluate(`(() => {
    const r = document.querySelector('#view canvas').getBoundingClientRect();
    return { x: r.x, y: r.y, width: r.width, height: r.height, scale: 1 };
  })()`);
  const result = await cdp.send("Page.captureScreenshot", { format: "png", clip });
  await writeFile(path.join(directory, "screenshots", `${row}.viewport-${state}.png`), Buffer.from(result.data, "base64"));
  return result.data;
}

async function edgeShade(png, edge) {
  const projected = await cdp.evaluate(`window.WorkbenchView.project(${q(edge)})`);
  return cdp.evaluate(`(async () => {
    const image = new Image(); image.src = 'data:image/png;base64,' + ${q(png)}; await image.decode();
    const canvas = new OffscreenCanvas(image.width, image.height), ctx = canvas.getContext('2d');
    ctx.drawImage(image,0,0); const data = ctx.getImageData(0,0,image.width,image.height).data;
    const edge=${q(projected)},profiles=Array.from({length:97},()=>[]);
    const luminance = (x,y) => {const i=4*(y*image.width+x); return .2126*data[i]+.7152*data[i+1]+.0722*data[i+2];};
    for(let j=0;j<100;j++) {
      const index=(j+.5)/100*(edge.length-1),segment=Math.floor(index),t=index-segment;
      const a=edge[segment],b=edge[segment+1],dx=b[0]-a[0],dy=b[1]-a[1],length=Math.hypot(dx,dy);
      const normal=[-dy/length,dx/length],c=[a[0]+dx*t,a[1]+dy*t];
      for(let k=-48;k<=48;k++){
        const x=Math.round(c[0]+normal[0]*k),y=Math.round(c[1]+normal[1]*k);
        if(x<0||y<0||x>=image.width||y>=image.height)continue;
        const i=4*(y*image.width+x);
        if(!(data[i]>data[i+1]+8 && data[i+2]>data[i]+6))continue;
        profiles[k+48].push(luminance(x,y));
      }
    }
    const means=profiles.map(ps=>ps.length===100?ps.reduce((a,b)=>a+b,0)/ps.length:null);
    const steps=means.slice(1).flatMap((v,i)=>v!==null&&means[i]!==null?[Math.abs(v-means[i])]:[]);
    return {max_step:Math.max(...steps),pairs:steps.length,raw_pairs:steps.length*100,projected_edge:edge};
  })()`);
}

function evaluatedE01(form) {
  // Match the rendered limit surface to the central half of the original cage
  // edge. Cage endpoints themselves lie outside the evaluated surface.
  const [a,b]=form.cage.vertices,ps=Array.from({length:form.mesh.positions.length/3},(_,i)=>form.mesh.positions.slice(3*i,3*i+3));
  const chain=[];
  for(let j=0;j<=20;j++){
    const t=.25+.5*j/20,target=a.map((v,i)=>v+(b[i]-v)*t);
    const point=ps.reduce((best,p)=>{
      const distance=q=>q.reduce((sum,v,i)=>sum+(v-target[i])**2,0);
      return distance(p)<distance(best)?p:best;
    });
    if(!chain.length||point.some((v,i)=>v!==chain.at(-1)[i]))chain.push(point);
  }
  assert.ok(chain.length>=3,"Non-vacuous evaluated E01 surface correspondence");
  return chain;
}

async function hideResetBody() {
  const state = (await http("/api/session")).payload, id = "f4-bevel-view";
  const body = state.bodies[0]?.id;
  if (!body || state.configuration_aspects?.active?.hidden?.includes(body)) return;
  if (!await cdp.evaluate("document.querySelector('#parameters-panel').open")) await click("#parameters-panel > summary");
  if (!(await snapshot("#configuration-active")).options.some((option) => option.value === id)) {
    await type("#configuration-id", id);
    assert.equal((await generated("/api/parameters", () => click("#configuration-add"))).status, 200);
  }
  await select("#aspect-configuration", id);
  await select("#aspect-hidden", body);
  assert.equal((await generated("/api/parameters", () => click("#configuration-aspects-apply"))).status, 200);
  const activated = await generated("/api/parameters", () => select("#configuration-active", id));
  assert.equal(activated.status, 200);
  assert.ok(activated.payload.configuration_aspects.active.hidden.includes(body));
  await click("#parameters-panel > summary");
}

async function cleanEdgeView() {
  if(!await cdp.evaluate("document.querySelector('#view-display').open"))await click("#view-display > summary");
  for(const key of ["grid","planes","cage"])if((await snapshot("#view-"+key)).checked)await click("#view-"+key);
  await click("#view-iso");await click("#view-fit");await click("#view-display > summary");
  await cdp.evaluate("new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))");
}

async function viaPanel(row, request, rejected) {
  const before = rejected ? { saved: await save(), session: (await http("/api/session")).payload } : null;
  const params = request.params || {};
  if (request.op === "form_modify" && params.command === "bevel_edge" && !rejected) await hideResetBody();
  let command, action;
  await type("#form-target-id", params.form_id || request.form_id || "");
  if (request.action === "select") {
    command = "active";
    await check("#form-selection-filter", true);
    const active = await snapshot("#form-active");
    const option = active.options.find((option) => option.value !== active.value);
    assert.ok(option, "Selection recipe needs two real Form options");
    action = () => select("#form-active", option.value);
  } else {
    command = request.op === "form_modify" ? params.command : request.op;
    if (command === "form_finish") action = () => click("#form-finish");
    else {
      const kind = Form.CREATE.includes(command) ? "create" : Form.MODIFY.includes(command) ? "modify" : "convert";
      assert.ok([...Form.CREATE, ...Form.MODIFY, ...Form.CONVERT].includes(command), command);
      await select(`#form-${kind}`, command);
      const schema = Form.defaults(command, (await http("/api/session")).payload);
      for (const key of Object.keys(params)) assert.ok(key === "command" || key === "form_id" || key in schema, `${command}: missing visible ${key}`);
      for (const name of Object.keys(schema)) {
        const included = Object.hasOwn(params, name);
        await check(`#form-use-${name}`, included);
        if (included) await type(name === "vertex_ids" ? "#form-vertex-ids" : `#form-param-${name}`,
          typeof params[name] === "object" ? JSON.stringify(params[name]) : String(params[name]));
      }
      assert.equal((await snapshot("#form-target-id")).value, params.form_id || "");
      action = () => click("#form-apply");
    }
  }
  const bevel = command === "bevel_edge" && !rejected;
  const bevelSource = bevel ? (await http("/api/session")).payload.forms.find((f) => f.id === params.form_id) : null;
  let shadeBefore,edge;
  // Observational evidence only: cage/point overlays cross the shaded edge and
  // show() auto-fits the camera. A gradient difference is not a smoothness oracle.
  if (bevel) {
    if (bevelSource.cage.creases.length) {
      await cleanEdgeView();
      edge=evaluatedE01(bevelSource);
      shadeBefore = await edgeShade(await viewportScreenshot(row, "before"),edge);
    }
  }
  const result = await generated("/api/form", action);
  assert.deepEqual(result.request, JSON.parse(JSON.stringify(request)), "Trusted inputs must build the literal recipe request");
  await waitFor(`document.querySelector('#form-status').textContent && !document.querySelector('#form-apply').disabled`);
  await click("#form-status");
  const visible = (await snapshot("#form-status")).text;
  const expectedKey = rejected ? "form.failed" : request.action === "select" ? "form.selected" : "form.completed";
  const expectedParams = rejected
    ? { command: { $message: `form.${command}` }, error: expectedFormFailureMessage(
      await cdp.evaluate("window.WorkbenchUI.getLocale()"), result.payload.error,
    ) }
    : request.action === "select" ? { id: result.payload.active_form_id } : { command: { $message: `form.${command}` } };
  const expected = await cdp.evaluate(`window.WorkbenchUI.t(${q(expectedKey)}, ${q(expectedParams)})`);
  assert.equal(visible, expected, "Visible Form status");
  if (rejected) {
    assert.equal(result.status, 400);
    assert.deepEqual((await http("/api/session")).payload, before.session);
    await panelCounts(before.session);
    await screenshot(row, "invalid");
    const saved = await save();
    assert.deepEqual(saved.bytes, before.saved.bytes);
    assert.equal(sha(saved.bytes), sha(before.saved.bytes));
    assert.equal(saved.payload.integrity.digest, before.saved.payload.integrity.digest);
    assert.deepEqual((await http("/api/session")).payload, before.session);
  } else {
    assert.equal(result.status, 200, result.payload.error);
    assert.deepEqual((await http("/api/session")).payload, result.payload);
    await panelCounts(result.payload);
    if (request.op === "form_from_brep_face") {
      const source = result.payload.bodies.find((body) => body.id === params.body_id);
      if (source?.op === "import_step") {
        const face = source.mesh.face_surfaces.find((face) => face.id === params.face_id);
        const form = result.payload.forms.find((form) => form.id === result.payload.active_form_id);
        const boundary = boundaryLoops(form.mesh);
        assert.equal(boundary.loops, face.kind === "plane" ? face.wire_count : 2);
        for (const p of boundary.vertices) {
          const radius = Math.hypot(p[0], p[1]);
          assert.ok(Math.min(Math.abs(radius - 10), face.wire_count === 2 ? Math.abs(radius - 3) : Infinity) < .1);
        }
      }
    }
    await screenshot(row, "success");
    if (bevel) {
      const form = result.payload.forms.find((f) => f.id === params.form_id);
      const angles = { before: bevelAngle(bevelSource), after: bevelAngle(form), threshold_degrees: 40,
        control: bevelSource.cage.creases.length ? "sharp-edge" : "original-smooth" };
      if (angles.control === "sharp-edge") {
        assert.ok(angles.before > 60 && angles.after < Math.min(angles.before, angles.threshold_degrees));
      }
      console.log("BEVEL_NORMAL_ANGLE " + JSON.stringify(angles));
      if(edge){
        const shadeAfter = await edgeShade(await viewportScreenshot(row, "after"),evaluatedE01(form));
        console.log("BEVEL_PIXEL_ROI " + JSON.stringify({before:shadeBefore,after:shadeAfter,margin_fraction:.15,
          profile:"Mean of 100 longitudinal cross-sections, one-pixel adjacent steps across projected E01"}));
        assert.ok(shadeBefore.pairs>=50&&shadeAfter.pairs>=50,"At least 50 adjacent cross-edge pixel pairs in both captures");
        assert.ok(shadeAfter.max_step<shadeBefore.max_step*.85,"Maximum cross-edge luma step drops by at least 15%");
      }
    }
  }
  return result;
}

async function fixtureOrDocument(endpoint, data) {
  if (endpoint === "/api/step/export") {
    await select("#export-step-scope", "active");
    const began = browser.event("Browser.downloadWillBegin");
    const completed = browser.event("Browser.downloadProgress", (event) => event.state === "completed");
    try {
      await click("#export-step");
      const download = await began.promise;
      assert.match(download.suggestedFilename, /\.step$/i);
      assert.equal((await completed.promise).guid, download.guid);
      const bytes = await readFile(path.join(directory, "downloads", download.guid));
      assert.ok(bytes.length > 0);
      return {status: 200, payload: null, bytes};
    } finally { began.cancel(); completed.cancel(); }
  }
  if (endpoint === "/api/document/save") return save();
  if (endpoint === "/api/document/open") {
    assert.ok(lastDownload);
    const saved = await save(), session = (await http("/api/session")).payload;
    const same = JSON.stringify(JSON.parse(await readFile(lastDownload, "utf8"))) === JSON.stringify(data.document);
    const file = same ? lastDownload : path.join(directory, `degenerate-${sha(Buffer.from(JSON.stringify(data.document)))}.cadworkbench.json`);
    if (!same) await writeFile(file, JSON.stringify(data.document));
    const result = await generated("/api/document/import", async () => {
      await cdp.send("Page.setInterceptFileChooserDialog", { enabled: true });
      await click("label.file-button:has(#open-document)");
      const { root } = await cdp.send("DOM.getDocument");
      const { nodeId } = await cdp.send("DOM.querySelector", { nodeId: root.nodeId, selector: "#open-document" });
      await cdp.send("DOM.setFileInputFiles", { nodeId, files: [file] });
      await cdp.send("Page.setInterceptFileChooserDialog", { enabled: false });
    });
    if (!same) {
      assert.equal(result.status, 400);
      await waitFor(`(() => {
        const status = window.WorkbenchUI.documentFailureStatus(${q(result.payload)}, ${q(result.payload.error)});
        return !document.querySelector('#reset').disabled && document.querySelector('#status-text').textContent === window.WorkbenchUI.t(status.key, status.params);
      })()`);
      assert.deepEqual((await http("/api/session")).payload, session);
      await screenshot("CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-SUBDIVIDE", result.payload.code || "open-rejected");
      const after = await save();
      assert.deepEqual(after.bytes, saved.bytes);
      assert.equal(sha(after.bytes), sha(saved.bytes));
      assert.equal(after.payload.integrity.digest, saved.payload.integrity.digest);
      console.log("SUBDIVIDE_OPEN_REJECTION " + JSON.stringify({ code: result.payload.code, error: result.payload.error }));
    }
    return result;
  }
  if (endpoint === "/api/session/undo") return generated(endpoint, () => click("#undo"));
  if (endpoint === "/api/session/replay") return generated("/api/parameters", () => click("#replay"));
  if (endpoint === "/api/session/edit") {
    const selector = `#history li[data-id="${data.id}"]`;
    for (const [key, value] of Object.entries(data.params)) await type(`${selector} [data-field="${key}"]`, JSON.stringify(value));
    return generated(endpoint, () => click(`${selector} .replay-one`));
  }
  if (endpoint === "/api/session/apply" && data.op === "surface_patch") {
    await select("#native-brep-op", data.op);
    for (const [key, value] of Object.entries(data.args)) await type(`#native-brep-${key}`, JSON.stringify(value));
    return generated(endpoint, () => click("#native-brep-panel button[type=submit]"));
  }
  // The Form panel cannot author exact named sketch entities (p0/l0 etc.),
  // import raw mesh fixture bytes, or delete fixture history nodes. Only these
  // fixture operations and exact analytic trimmed-solid BReps use HTTP;
  // the Form panel cannot author curved/holed native trim wires. All Form recipes, native plane creation,
  // target replay, Undo, Save/download and Open exercise the real browser UI.
  assert.ok(endpoint === "/api/session" || endpoint.startsWith("/api/mesh/import?") ||
    (endpoint === "/api/session/apply" && ["sketch", "delete_feature", "import_step"].includes(data.op)), `Unmapped browser operation ${endpoint}`);
  const result = await http(endpoint, data);
  if (data !== null && data !== undefined) { assert.equal(result.status, 200, result.payload.error); await navigate(true); }
  return result;
}

test("Viewer display controls, preset poses, persistence and responsive layout browser", {timeout:180000}, async()=>{
  await generated("/api/session/reset",()=>click("#reset"));
  await viaPanel("VIEW-DISPLAY",{action:"apply",op:"form_plane",params:{length:10,width:10,divisions:[1,1]}},false);
  const before=await save(),session=(await http("/api/session")).payload;
  await click("#view-display > summary");
  for(const key of ["grid","planes","cage"])if(!(await snapshot("#view-"+key)).checked)await click("#view-"+key);
  const visible=await viewportScreenshot("VIEW-DISPLAY","visible");
  for(const key of ["grid","planes","cage"])await click("#view-"+key);
  const hidden=await viewportScreenshot("VIEW-DISPLAY","hidden");
  const diff=await cdp.evaluate(`(async()=>{
    const read=async(data)=>{const image=new Image();image.src='data:image/png;base64,'+data;await image.decode();
      const c=new OffscreenCanvas(image.width,image.height),ctx=c.getContext('2d');ctx.drawImage(image,0,0);return {data:ctx.getImageData(0,0,image.width,image.height).data,w:image.width,h:image.height};};
    const a=await read(${q(visible)}),b=await read(${q(hidden)});let pixels=0;
    for(let y=320;y<a.h;y++)for(let x=0;x<a.w;x++){const i=4*(y*a.w+x);if(Math.max(...[0,1,2].map(k=>Math.abs(a.data[i+k]-b.data[i+k])))>5)pixels++;}
    return pixels;})()`);
  assert.ok(diff>1000,"Grid/planes disappear in viewport pixels, excluding the display-control UI");
  let state=await cdp.evaluate("window.WorkbenchView.snapshot()");
  assert.ok(state.objects.cage.length>=3);
  for(const key of ["grid","planes","cage"]){assert.equal(state[key],false);assert.ok(state.objects[key].every(v=>v===false));}
  const near=(actual,expected)=>actual.forEach((v,i)=>assert.ok(Math.abs(v-expected[i])<1e-8,`${v} != ${expected[i]}`));
  for(const preset of ["front","top","right","iso"]){
    await click("#view-"+preset);
    const observed=await cdp.evaluate("({state:window.WorkbenchView.snapshot(),bounds:window.WorkbenchView.bounds(),width:document.querySelector('#view canvas').width,height:document.querySelector('#view canvas').height})");
    const expected=View.pose(observed.bounds,preset,observed.width/observed.height);
    for(const key of ["position","target","up"])near(observed.state.camera[key],expected[key]);
    const projected=await cdp.evaluate(`window.WorkbenchView.project(${q([observed.bounds.min,observed.bounds.max])})`);
    for(const p of projected)assert.ok(p[0]>=0&&p[0]<=observed.width&&p[1]>=0&&p[1]<=observed.height&&p[2]>-1&&p[2]<1);
  }
  await click("#view-fit");state=await cdp.evaluate("window.WorkbenchView.snapshot()");
  await select("#workbench-locale","zh-TW");
  await navigate(true);
  const reloaded=await cdp.evaluate("window.WorkbenchView.snapshot()");
  for(const key of ["grid","planes","cage"])assert.equal(reloaded[key],false);
  for(const key of ["position","target","up"])near(reloaded.camera[key],state.camera[key]);
  for(const locale of ["en","zh-TW"]){
    await select("#workbench-locale",locale);
    assert.equal((await snapshot("#view-display > summary")).text,View.LABELS.settings[locale==="en"?0:1]);
    if(!await cdp.evaluate("document.querySelector('#view-display').open"))await click("#view-display > summary");
    for(const [key,labels]of Object.entries(View.LABELS).filter(([key])=>key!=="settings")){
      const text=await cdp.evaluate(`(()=>{const e=document.querySelector('#view-'+${q(key)});return e.tagName==='INPUT'?e.closest('label').textContent.trim():e.textContent;})()`);
      assert.equal(text,labels[locale==="en"?0:1]);
    }
    for(const width of [1024,1440,1920]){
      await cdp.send("Emulation.setDeviceMetricsOverride",{width,height:1080,deviceScaleFactor:1,mobile:false});
      await cdp.evaluate("new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))");
      assert.equal(await cdp.evaluate(`(()=>{
        const root=document.querySelector('#view').getBoundingClientRect(),panel=document.querySelector('#view-display').getBoundingClientRect();
        const buttons=Array.from(document.querySelectorAll('#view-display button')).map(e=>e.getBoundingClientRect());
        return panel.left>=root.left&&panel.right<=root.right&&panel.top>=root.top&&panel.bottom<=root.bottom&&
          buttons.every(b=>b.width>=20&&b.height>=20&&b.left>=panel.left&&b.right<=panel.right)&&
          buttons.every((a,i)=>buttons.slice(i+1).every(b=>a.right<=b.left||b.right<=a.left||a.bottom<=b.top||b.bottom<=a.top));
      })()`),true,`Display controls fit without overlapping at ${locale} ${width}`);
    }
  }
  await cdp.send("Emulation.setDeviceMetricsOverride",{width:1440,height:1080,deviceScaleFactor:1,mobile:false});
  assert.deepEqual((await http("/api/session")).payload,session);
  const after=await save();assert.deepEqual(after.bytes,before.bytes);assert.equal(sha(after.bytes),sha(before.bytes));
  console.log("VIEW_DISPLAY_PIXELS "+JSON.stringify({changed_pixels:diff,persistence:true,geometry_and_save_bytes_unchanged:true,layout_widths:[1024,1440,1920]}));
  for(const key of ["grid","planes","cage"])await click("#view-"+key);
  await click("#view-display > summary");
});

for (const [index, [row, functionName]] of Object.entries(ROWS).entries()) {
  test(`${row}${process.env.FORM_F4_RECIPE_FILE ? " r2" : ""} browser`, { timeout: 600000 }, async (t) => {
    await ready();
    browserErrors.length = 0;
    const reset = await generated("/api/session/reset", () => click("#reset"));
    assert.equal(reset.status, 200);
    assert.equal(reset.payload.forms.length, 0);
    await panelCounts(reset.payload);
    await select("#workbench-locale", index % 2 ? "zh-TW" : "en");
    let accepted = 0, rejected = 0;
    const driver = spawn(PYTHON, ["-u", "-c", RECIPE_DRIVER, functionName], { cwd: ROOT, stdio: ["pipe", "pipe", "pipe"] });
    t.after(() => { if (driver.exitCode === null) driver.kill(); });
    let errors = ""; driver.stderr.on("data", (chunk) => { errors += chunk; });
    const exit = once(driver, "close");
    const lines = createInterface({ input: driver.stdout });
    try {
      for await (const line of lines) {
        const message = JSON.parse(line), data = unpack(message.data);
        try {
          const result = message.path === "/api/form" ? await viaPanel(row, data, message.rejected) : await fixtureOrDocument(message.path, data);
          if (message.path === "/api/form") { if (message.rejected) rejected++; else accepted++; }
          driver.stdin.write(JSON.stringify({ status: result.status, payload: message.raw ? { $bytes: result.bytes.toString("base64") } : result.payload }) + "\n");
        } catch (error) {
          driver.stdin.write(JSON.stringify({ error: error.stack }) + "\n");
          throw error;
        }
      }
      const [code] = await exit;
      assert.equal(code, 0, `Literal recipe/geometry/atomicity oracle failed:\n${errors}`);
      assert.ok(accepted > 0 && rejected > 0, "Each row must exercise successful and invalid trusted Form input");
      assert.deepEqual(browserErrors, [], "No uncaught page exceptions");
    } catch (error) {
      await screenshot(row, "failure").catch(() => {});
      throw error;
    } finally { lines.close(); driver.stdin.end(); }
  });
}
