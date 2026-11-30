const assert = require("node:assert/strict");
const test = require("node:test");
const fs = require("node:fs");
const vm = require("node:vm");
const api = require("./assembly-kinematics.js");

class Element {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.dataset = {}; this.listeners = {}; this.value = ""; this.checked = false; this.disabled = false; this.attributes = {}; this._text = ""; }
  appendChild(node) { node.parent = this; this.children.push(node); return node; }
  set textContent(text) { this._text = String(text); this.children = []; }
  get textContent() { return this._text + this.children.map((node) => node.textContent).join(""); }
  replaceChildren() { this.children = []; this._text = ""; }
  setAttribute(key, value) { this.attributes[key] = value; }
  getAttribute(key) { return this.attributes[key] || null; }
  addEventListener(event, callback) { this.listeners[event] = callback; }
  async emit(event) { await this.listeners[event]?.({ preventDefault() {} }); }
  remove() { this.parent.children = this.parent.children.filter((child) => child !== this); }
  matches(selector) {
    if (selector.startsWith("#")) return this.id === selector.slice(1);
    if (selector.startsWith("[data-kin-")) return this.dataset[selector.includes("aria") ? "kinAria" : "kinLabel"] !== undefined;
    return this.tagName === selector.toUpperCase();
  }
  querySelectorAll(selector) { return this.children.flatMap((child) => [...(child.matches(selector) ? [child] : []), ...child.querySelectorAll(selector)]); }
}
const pose = (x = 0) => [[1, 0, 0, x], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]];
const mesh = { positions: [0, 0, 0, 10, 0, 0, 0, 10, 0], indices: [0, 1, 2], edges: [[0, 0, 0, 10, 0, 0]] };
function payload() {
  return { ok: true, bodies: [{ id: "n1" }], kinematics: {
    components: { BASE: { pose: pose(), grounded: true }, LINK: { pose: pose(15), grounded: false } },
    geometry: { BASE: structuredClone(mesh), LINK: structuredClone(mesh) },
    origins: { base_origin: { component: "BASE" }, link_origin: { component: "LINK" } },
    joints: { j1: { kind: "revolute", coordinates: { angle: 0 } }, j2: { kind: "cylindrical", coordinates: { angle: 0, slide: 0 } } },
    groups: { g1: { members: ["BASE", "LINK"] } }, links: {}, contacts: [], constraints: {}, dof: { total: 6 },
  } };
}
function harness(response = payload()) {
  const root = new Element("section"), requests = [], shown = [], previews = [], delays = [];
  const document = { createElement: (tag) => new Element(tag), createTextNode: (text) => { const node = new Element("text"); node.textContent = text; return node; }, querySelectorAll: () => [], getElementById: () => null };
  const window = { document, navigator: { language: "en" }, addEventListener() {}, dispatchEvent() {}, CustomEvent: class {}, localStorage: { getItem: () => "en", setItem() {} } };
  vm.runInNewContext(fs.readFileSync(__dirname + "/ui-i18n.js", "utf8"), { window });
  const ui = window.WorkbenchUI;
  ui.registerMessages("kinematics", api.messages);
  let busy = false, panel;
  const fetch = async (url, options) => { requests.push({ url, body: JSON.parse(options.body) }); return typeof response === "function" ? response() : { ok: response.ok !== false, json: async () => response }; };
  const post = async (url, body) => { const res = await fetch(url, { body: JSON.stringify(body) }); const value = await res.json(); if (!res.ok || value.ok === false) { const err = new Error(value.error); err.payload = value; throw err; } return value; };
  panel = api.mount({ root, document, ui, post, show: (value) => shown.push(value), preview: (frame) => previews.push(structuredClone(frame)), isBusy: () => busy, setBusy: (value) => { busy = value; panel.setBusy(value); }, delay: async (ms) => { assert.equal(busy, true); delays.push(ms); } });
  panel.update(payload());
  const get = (id) => root.querySelectorAll("#" + id)[0];
  const field = (key) => get(`kin-${key}-field`);
  const choose = async (operation) => { get("kin-operation").value = operation; await get("kin-operation").emit("change"); };
  return { root, document, ui, panel, requests, shown, previews, delays, get, field, choose, submit: () => get("kin-form").emit("submit"), busy: () => busy };
}

test("kinematics completion status remains completed after locale changes", async () => {
  const h = harness();
  await h.panel.execute({action:"kin_measure_dof"});
  for (const locale of ["zh-TW","en"]) {
    h.ui.setLocale(locale); h.panel.translate();
    assert.equal(h.get("kin-status").textContent,api.messages[locale].done);
  }
});

test("captured identifier validation errors localize and relocalize", async () => {
  const h = harness({ ok: false, error: "expected a 1–64 character identifier" });
  await h.panel.execute({ action: "kin_add_component" });
  assert.equal(h.get("kin-error").textContent, api.messages.en.invalid_identifier);
  h.ui.setLocale("zh-TW"); h.panel.translate();
  assert.equal(h.get("kin-error").textContent, api.messages["zh-TW"].invalid_identifier);
});

test("every kinematics operation is reachable through labeled typed forms and POST", async () => {
  const h = harness();
  for (const action of Object.keys(api.schemas)) {
    await h.choose(action);
    if (action === "rigid_group") h.field("members").querySelectorAll("input").forEach((node) => { node.checked = true; });
    await h.submit();
    assert.equal(h.get("kin-error").textContent, "", action);
    assert.equal(h.requests.at(-1).url, "/api/assembly");
    const expected = action === "unlock" ? "lock_joint" : action === "unsuppress" ? "suppress_joint" : action;
    assert.equal(h.requests.at(-1).body.action, "kin_" + expected);
  }
  await h.get("kin-fixture").emit("click");
  assert.deepEqual(h.requests.at(-1).body, { action: "kin_fixture" });
  assert.equal(h.requests.length, Object.keys(api.schemas).length + 1);
});

test("Internal Component fixture selects BODY-A and posts a local frame under ROOT", async () => {
  const response = payload(); response.bodies.push({ id: "BODY-A" });
  const h = harness(response);
  await h.get("kin-components-fixture").emit("click");
  assert.deepEqual(h.requests[0].body, { action: "kin_components_fixture" });
  assert.equal(h.get("kin-operation").value, "create_internal_component");
  assert.equal(h.field("body_id").value, "BODY-A");
  assert.equal(h.field("parent").value, "ROOT");
  h.field("point").value = "10, 20, 30";
  h.field("x").value = "0, 1, 0";
  await h.submit();
  assert.deepEqual(h.requests.at(-1).body, {
    action: "kin_create_internal_component", cid: "C1", name: "C1", body_id: "BODY-A", parent: "ROOT",
    local_transform: [[0, -1, 0, 10], [1, 0, 0, 20], [0, 0, 1, 30], [0, 0, 0, 1]],
  });
  assert.equal(h.get("kin-components-fixture").disabled, false);
});

test("Internal Component shows unique path, local/root transforms, native volume and no external link in both locales", () => {
  const h = harness(), response = payload();
  response.kinematics.components.C1 = { pose: pose(10), local_transform: pose(5), root_transform: pose(10), path: "ROOT/PARENT/C1", kind: "internal", external_link: null, source_body_id: "BODY-A", volume_mm3: 1000 };
  h.panel.update(response);
  for (const locale of ["en", "zh-TW"]) {
    h.ui.setLocale(locale); h.panel.translate();
    const text = h.get("kin-matrices").textContent;
    assert.match(text, /ROOT\/PARENT\/C1/); assert.match(text, /1000/);
    assert.ok(text.includes(api.messages[locale].local_transform));
    assert.ok(text.includes(api.messages[locale].root_transform));
    assert.ok(text.includes(api.messages[locale].external_link));
    assert.ok(text.includes(api.messages[locale].none));
    assert.match(text, /10\.000000/); assert.match(text, /5\.000000/);
  }
  assert.equal(api.messages["zh-TW"].create_internal_component, "Internal 元件");
});

test("Internal Component P99 server rejection preserves draft and accepted hierarchy", async () => {
  const h = harness({ ok: false, error: "unknown component 'P99'" });
  await h.choose("create_internal_component"); h.field("parent").value = "P99";
  const hierarchy = h.get("kin-state").textContent;
  await h.submit();
  assert.equal(h.requests[0].body.parent, "P99");
  assert.equal(h.get("kin-error").textContent, "unknown component 'P99'");
  assert.equal(h.field("parent").value, "P99");
  assert.equal(h.get("kin-state").textContent, hierarchy);
  assert.equal(h.shown.length, 0);
  await h.get("kin-components-fixture").emit("click");
  assert.equal(h.field("parent").value, "P99");
});

test("Internal Component empty source and nonfinite local frame cannot mutate the scene", async () => {
  const h = harness(); h.panel.update({ bodies: [], kinematics: null });
  await h.choose("create_internal_component");
  assert.equal(h.field("body_id").value, "");
  h.field("point").value = "Infinity, 0, 0"; await h.submit();
  assert.equal(h.requests.length, 0); assert.equal(h.shown.length, 0);
  assert.match(h.get("kin-error").textContent, /finite/);
});

test("all seven joint kinds use existing component and origin selectors", async () => {
  const h = harness(); await h.choose("add_joint");
  for (const kind of ["rigid", "revolute", "slider", "cylindrical", "pin_slot", "planar", "ball"]) {
    h.field("kind").value = kind; await h.submit();
    assert.deepEqual(h.requests.at(-1).body, { action: "kin_add_joint", jid: "joint1", kind, parent: "BASE", child: "LINK", parent_origin: "base_origin", child_origin: "link_origin" });
  }
});

test("origins, As-Built, contact-aware move and coordinate limits preserve units and frames", () => {
  const origin = api.buildRequest("add_origin", { oid: "p", cid: "LINK", point: "20,5,5", z: "0,0,1", x: "" });
  assert.deepEqual(origin.point, [20, 5, 5]); assert.equal("x" in origin, false);
  const built = api.buildRequest("as_built", { jid: "j", kind: "ball", parent: "BASE", child: "LINK", point: "20,5,5", z: "0,0,1", x: "2,1,0" });
  assert.deepEqual(built.world_origin.map((row) => row[3]), [20, 5, 5, 1]);
  const moved = payload().kinematics; moved.components.LINK.pose = [[0, -1, 0, 15], [1, 0, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]];
  const request = api.buildRequest("move_component", { cid: "LINK", position: "10,0,0" }, moved);
  assert.deepEqual(request.pose[0], [0, -1, 0, 10]); assert.equal(moved.components.LINK.pose[0][3], 15);
  for (const [coordinate, min, max] of [["angle", -30, 60], ["distance", 0, 50]]) assert.deepEqual(api.buildRequest("edit_joint", { jid: "j", coordinate, minimum: String(min), maximum: String(max) }).limits, { [coordinate]: [min, max] });
});

test("plane and axis rows can be added, edited and removed without JSON", async () => {
  const h = harness(); await h.choose("constrain_components");
  await h.submit(); const rows = h.requests.at(-1).body.relations;
  assert.equal(rows.length, 3); assert.deepEqual(rows.map((row) => row.distance), [15, 0, 0]);
  const add = h.root.querySelectorAll("button").find((node) => node.dataset.kinLabel === "add_relation");
  await add.emit("click");
  const select = h.root.querySelectorAll("select").filter((node) => node.id?.startsWith("kin-relation-kind")).at(-1);
  select.value = "axis"; await select.emit("change");
  await h.submit(); assert.equal(h.requests.at(-1).body.relations[3].kind, "axis"); assert.equal("distance" in h.requests.at(-1).body.relations[3], false);
  const remove = h.root.querySelectorAll("button").filter((node) => node.dataset.kinLabel === "remove").at(-1);
  await remove.emit("click"); await h.submit(); assert.equal(h.requests.at(-1).body.relations.length, 3);
});

const rejectionRows = [
  ["rigid", "add_joint"], ["revolute", "add_origin"], ["slider", "add_origin"], ["cylindrical", "add_origin"], ["pin_slot", "add_joint"], ["planar", "add_origin"], ["ball", "add_joint"],
  ["constrain_components", "constrain_components"], ["as_built", "as_built"], ["joint_origin", "add_origin"], ["rigid_group", "rigid_group"], ["drive", "drive"], ["motion_link", "add_motion_link"], ["limits", "edit_joint"], ["lock_suppress", "lock_joint"], ["contact_sets", "add_contact_set"],
];
for (const [row, operation] of rejectionRows) test(`${row} server rejection preserves forms, viewport, matrices and state`, async () => {
  const h = harness({ ok: false, error: "Server rejected <unsafe> " + row }); await h.choose(operation);
  if (operation === "rigid_group") h.field("members").querySelectorAll("input").forEach((node) => { node.checked = true; });
  const before = h.root.querySelectorAll("input").map((node) => [node.id, node.value, node.checked]);
  const matrices = h.get("kin-matrices").textContent, dof = h.get("kin-dof").textContent, hierarchy = h.get("kin-state").textContent;
  await h.submit();
  assert.equal(h.requests.length, 1);
  assert.equal(h.get("kin-error").textContent, "Server rejected <unsafe> " + row);
  assert.deepEqual(h.root.querySelectorAll("input").map((node) => [node.id, node.value, node.checked]), before);
  assert.equal(h.get("kin-matrices").textContent, matrices); assert.equal(h.get("kin-dof").textContent, dof); assert.equal(h.get("kin-state").textContent, hierarchy);
  assert.equal(h.shown.length, 0); assert.equal(h.previews.length, 0); assert.equal(h.busy(), false);
});

test("Animate plays every returned world pose then restores without server mutation", async () => {
  const response = payload(); response.frames = [0, 45, 90].map((x) => { const state = payload().kinematics; state.components.LINK.pose = pose(x); return state; });
  const h = harness(response); await h.choose("animate"); await h.submit();
  assert.equal(h.requests[0].body.restore, true);
  assert.deepEqual(h.previews.map((state) => state.components.LINK.pose[0][3]), [0, 45, 90, 15]);
  assert.deepEqual(h.delays, [350, 350, 350]); assert.equal(h.shown.length, 1); assert.equal(h.requests.length, 1);
  assert.equal(h.busy(), false);
});

test("DOF endpoint result and all component matrices are displayed after success", async () => {
  const response = payload(); response.result = { rank: 2, allowed: { Tx: true, Rz: true, Ty: false } };
  const h = harness(response); await h.choose("measure_dof"); await h.submit();
  assert.equal(h.requests[0].body.action, "kin_measure_dof"); assert.match(h.get("kin-dof").textContent, /"rank": 2/);
  assert.match(h.get("kin-matrices").textContent, /BASE/); assert.match(h.get("kin-matrices").textContent, /LINK/); assert.match(h.get("kin-matrices").textContent, /15\.000000/);
});

test("viewport transforms vertices and edges once, uses world bounds and never mutates source meshes", () => {
  const state = payload().kinematics, before = structuredClone(state);
  const rendered = api.sceneGeometry(state);
  assert.deepEqual(rendered.parts[1].positions.slice(0, 6), [15, 0, 0, 25, 0, 0]);
  assert.deepEqual(rendered.parts[1].edges[0], [15, 0, 0, 25, 0, 0]);
  assert.deepEqual(rendered.bbox, { min: [0, 0, 0], max: [25, 10, 0] }); assert.deepEqual(state, before);
  assert.deepEqual(api.sceneGeometry(null), { parts: [], bbox: null });
  const rotated = api.transformedMesh(mesh, [[0, -1, 0, 10], [1, 0, 0, 5], [0, 0, 1, 0], [0, 0, 0, 1]]);
  assert.deepEqual(rotated.positions.slice(0, 6), [10, 5, 0, 10, 15, 0]);
});

test("locale switches translate actual controls without destroying inputs or changing values", async () => {
  const h = harness(); await h.choose("add_origin"); h.field("point").value = "20,5,5";
  for (const locale of ["zh-TW", "en", "zh-TW"]) {
    h.ui.setLocale(locale); h.panel.translate();
    assert.ok(h.get("kin-operation")); assert.equal(h.field("point").value, "20,5,5");
    assert.equal(h.get("kin-fixture").textContent, api.messages[locale].fixture);
    for (const node of h.root.querySelectorAll("[data-kin-label]")) assert.equal(node.textContent, h.ui.t("kinematics." + node.dataset.kinLabel));
  }
  assert.equal(h.requests.length, 0);
  assert.deepEqual(Object.keys(api.messages.en).sort(), Object.keys(api.messages["zh-TW"]).sort());
  for (const [key, value] of Object.entries(api.messages["zh-TW"])) assert.match(value, /[\u3400-\u9fff]/, key);
  assert.match(h.ui.t("workbench.document_status_saved"), /v3/);
});

test("empty assembly and local parse errors leave scene and requests unchanged", async () => {
  const h = harness(); h.panel.update({ bodies: [], kinematics: null });
  assert.match(h.get("kin-matrices").textContent, /No kinematic/);
  h.field("position").value = "NaN,0,0"; await h.submit();
  assert.equal(h.requests.length, 0); assert.match(h.get("kin-error").textContent, /finite/);
  assert.throws(() => api.frame([0, 0, 0], [0, 0, 1], [0, 0, 2]), /invalid_frame/);
});

test("in-flight actions disable the panel and reject duplicate submission", async () => {
  let resolve;
  const h = harness(() => new Promise((done) => { resolve = () => done({ ok: true, json: async () => payload() }); }));
  const first = h.submit(); await h.submit();
  assert.equal(h.busy(), true); assert.equal(h.get("kin-fixture").disabled, true); assert.equal(h.requests.length, 1);
  resolve(); await first; assert.equal(h.busy(), false); assert.equal(h.get("kin-fixture").disabled, false);
});

test("viewport integration prioritizes kinematics and keeps animation preview independent of live selection", () => {
  const source = fs.readFileSync(__dirname + "/index.html", "utf8");
  assert.match(source, /assembly-kinematics\.js/);
  assert.match(source, /kinematicsPanel\.update\(mesh\)/);
  assert.match(source, /if \(button\.closest\("#kinematics-panel"\)\) return;/);
  assert.match(source, /kinematicBox = addKinematicParts\(mesh\.kinematics\)/);
  assert.match(source, /let box = kinematicBox \|\|/);
  const preview = source.slice(source.indexOf("function previewKinematics("), source.indexOf("function show(mesh)"));
  assert.match(preview, /addKinematicParts\(state\)/); assert.doesNotMatch(preview, /current\s*=|fit\(/);
});

test("compact kinematics labels preserve both operation choices", () => {
  const source = fs.readFileSync(__dirname + "/assembly-kinematics.js", "utf8");
  assert.match(source, /add_joint: "Joint existing components"/);
  assert.match(source, /move_component: "Free comp\. · contact stop"/);
  assert.match(source, /add_joint: "為既有元件建立關節"/);
  assert.match(source, /move_component: "自由元件・接觸即停"/);
  assert.match(source, /add_joint: \[f\(/);
  assert.match(source, /move_component: \[cid\(\)/);
});
