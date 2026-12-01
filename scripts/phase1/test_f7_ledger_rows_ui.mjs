import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import { inflateSync } from "node:zlib";
import { createState, resolveHits } from "./static/selection_filters.js";

const source = (name) => readFileSync(new URL(`./static/${name}`, import.meta.url), "utf8");
const index = source("index.html");
const openTriangle3mf = Buffer.from("UEsDBBQAAAAIAFm2dl2xehyzmAAAAMEAAAATAAAAW0NvbnRlbnRfVHlwZXNdLnhtbC2OwQ6CMBBEf4X0augaSTwY4KJn9eAPbNoFGum2aReify8gl0kmkzcz9esbKRcfP3Ju1CASLwDZDOQx6xCJl6QLyaMsNvUQ0byxJzgdj2cwgYVYSlk7VFs/ZkrJWSqemOSOnhoF1Q0q64OlUW+qiuufWocbhTGOzqC4wDCz1T6X+4ReMOSpQyNTctyXe81heaSgrWF73v4AUEsDBBQAAAAIAFm2dl3UCc5bkgAAANoAAAALAAAAX3JlbHMvLnJlbHNlz0EKwjAQBdCrlBygkxpwIW1XbtyKFxjSaRpsMmGSgt7eiAgVl/9/ePD7K61YPMe8+JSbR1hjHtRSSjoBZLtQwNxyoliXmSVgqVEcJLR3dAQHrY8ge0ON/d5sLtOgRKvm9kz0JwdvhTPPpbUcwEwB4zajLZv46CreGdDdu+eJ1mqgOCqDAnP+lu1ngrGHnyvjC1BLAwQUAAAACABZtnZdyS4hkccAAABuAQAAEAAAADNELzNkbW9kZWwubW9kZWx9j1GOwyAMRK+COECdpNqfCrhLStyGFYYKTJTu6TeBlcrX/lgjvbE9oygu6MVOPmQtV+bXDSDbFWnOF3I2xRwffLGR4LrQHMpjtlySC0+wMSFMw/gFwyRFCY61JOe9I2RM0qiEOZZkMRsV799oWbhFy1EKfr/w8J6fDxthXo3aMLGr3lPhLnYtBynedf6cE3o0/sMaGjsGn+uc3ByevpdiG+vSNtV021XLqW51XmgpoRU5RFfuXpxfjHKMJBpvPc8TfwxqWfMLUEsBAhQDFAAAAAgAWbZ2XbF6HLOYAAAAwQAAABMAAAAAAAAAAAAAAIABAAAAAFtDb250ZW50X1R5cGVzXS54bWxQSwECFAMUAAAACABZtnZd1AnOW5IAAADaAAAACwAAAAAAAAAAAAAAgAHJAAAAX3JlbHMvLnJlbHNQSwECFAMUAAAACABZtnZdyS4hkccAAABuAQAAEAAAAAAAAAAAAAAAgAGEAQAAM0QvM2Rtb2RlbC5tb2RlbFBLBQYAAAAAAwADALgAAAB5AgAAAAA=", "base64");
const clone = (value) => JSON.parse(JSON.stringify(value));
const cubeStep = inflateSync(Buffer.from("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", "base64"));
const tick = () => new Promise((resolve) => setImmediate(resolve));
function section(start, end) {
  const a = index.indexOf(start), b = index.indexOf(end, a + start.length);
  assert.ok(a >= 0 && b > a, `${start} ... ${end}`);
  return index.slice(a, b);
}
function declaration(prefix) {
  const start = index.indexOf(prefix);
  assert.ok(start >= 0, prefix);
  let depth = 0;
  for (let i = index.indexOf("{", start); i < index.length; i++) {
    if (index[i] === "{") depth++;
    if (index[i] === "}" && --depth === 0) return index.slice(start, i + 1);
  }
  throw new Error(prefix);
}

class Element {
  constructor(tag = "div") {
    this.tagName = tag.toUpperCase(); this.children = []; this.dataset = {};
    this.listeners = {}; this.value = ""; this.checked = false; this.disabled = false;
    this.attributes = {}; this.files = []; this.classes = new Set(); this._text = "";
  }
  classList = { toggle: (name, enabled) => enabled ? this.classes.add(name) : this.classes.delete(name) };
  appendChild(node) { node.parent = this; this.children.push(node); return node; }
  append(...nodes) { for (const node of nodes) this.appendChild(node); }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map((node) => node.textContent).join(""); }
  replaceChildren(...nodes) { this.children = []; this._text = ""; this.append(...nodes); if (this.tagName === "SELECT") this.value = nodes[0]?.value || ""; }
  setAttribute(key, value) { this.attributes[key] = String(value); }
  getAttribute(key) { return this.attributes[key] ?? null; }
  removeAttribute(key) { delete this.attributes[key]; }
  addEventListener(type, fn) { this.listeners[type] = fn; }
  async emit(type) { await this.listeners[type]?.({ target: this, preventDefault() {} }); await tick(); }
  click() { return this.emit("click"); }
  remove() { this.parent.children = this.parent.children.filter((child) => child !== this); }
  matches(selector) {
    if (selector.startsWith("#")) return this.id === selector.slice(1);
    if (selector.startsWith("[data-kin-")) return this.dataset[selector.includes("aria") ? "kinAria" : "kinLabel"] !== undefined;
    return this.tagName === selector.toUpperCase();
  }
  querySelectorAll(selector) { return this.children.flatMap((child) => [...(child.matches(selector) ? [child] : []), ...child.querySelectorAll(selector)]); }
  querySelector(selector) { return this.querySelectorAll(selector)[0]; }
  get rows() { return this.children.filter((child) => child.tagName === "TR"); }
  get selectedOptions() { return this.children.filter((child) => child.selected); }
  insertRow() { return this.appendChild(new Element("tr")); }
}
function Option(text, value, _default, selected = false) {
  const node = new Element("option"); node.textContent = text; node.value = value; node.selected = selected; return node;
}
function dom() {
  const elements = new Map();
  const document = {
    getElementById(id) {
      assert.ok(index.includes(`id="${id}"`), `real control ${id}`);
      if (!elements.has(id)) {
        const start = index.lastIndexOf("<", index.indexOf(`id="${id}"`));
        const tag = index.slice(start).match(/^<(\w+)/)[1];
        const node = new Element(tag); node.id = id; elements.set(id, node);
      }
      return elements.get(id);
    },
    createElement: (tag) => new Element(tag),
    createTextNode: (text) => { const node = new Element("text"); node.textContent = text; return node; },
    querySelectorAll: () => [],
  };
  return { document, elements, get: document.getElementById };
}
const pose = (x = 0, y = 0, z = 0) => [[1, 0, 0, x], [0, 1, 0, y], [0, 0, 1, z], [0, 0, 0, 1]];
function payload() {
  const geometry = { positions: [0, 0, 0, 10, 0, 0, 0, 10, 0], indices: [0, 1, 2], edges: [] };
  return { ok: true, bodies: [{ id: "n1" }], history: [{ id: "sketch-1", op: "sketch", params: { name: "Outline" } }],
    works: { planes: { "world-xy": {} } }, canvases: [], document_status: { name: "F7", feature_count: 1, checksum: "sha" },
    configurations: { ids: ["SMALL", "LARGE"], active_id: "SMALL" },
    kinematics: {
      components: Object.fromEntries(["BASE", "LINK", "C1", "C2", "SECOND", "SLIDE"].map((id) => [id, { pose: pose(["BASE", "C1"].includes(id) ? 0 : 15), grounded: ["BASE", "C1"].includes(id) }])),
      geometry: Object.fromEntries(["BASE", "LINK", "C1", "C2", "SECOND", "SLIDE"].map((id) => [id, clone(geometry)])),
      origins: { base_origin: { component: "BASE", frame: pose() }, link_origin: { component: "LINK", frame: pose() } },
      joints: { joint: { kind: "revolute", coordinates: { angle: 0 } }, second: { kind: "revolute", coordinates: { angle: 0 } }, slider: { kind: "prismatic", coordinates: { distance: 0 } }, rigid1: { kind: "fixed", coordinates: {} }, rigid2: { kind: "fixed", coordinates: {} } },
      groups: { group: { members: ["BASE", "LINK"] } }, links: {}, contacts: [], constraints: {}, dof: { total: 1 },
    } };
}
function transport() {
  const requests = [], shown = [], statuses = [];
  let next = payload(), failure = null;
  const state = { scene: payload(), selection: { kind: "component", id: "LINK" }, caches: { sampled: [1], static: [2] } };
  const post = async (path, body) => {
    requests.push({ method: "POST", path, body: clone(body) });
    if (failure) throw Object.assign(new Error(failure.error), { status: 400, payload: clone(failure) });
    return clone(next);
  };
  const fetch = async (path, options = {}) => {
    requests.push({ method: options.method || "GET", path, body: options.body, headers: options.headers ? clone(options.headers) : undefined });
    const data = clone(failure || next);
    return { ok: !failure, status: failure ? 400 : 200, json: async () => data, arrayBuffer: async () => new TextEncoder().encode(JSON.stringify(data)).buffer };
  };
  const show = (value) => { shown.push(clone(value)); state.scene = clone(value); };
  return { requests, shown, statuses, state, post, fetch, show,
    response: (value) => { next = clone(value); }, fail: (error = "F7 rejected input", reason = "entity_not_found") => { failure = { ok: false, error, reason, code: "invalid_request" }; },
  };
}
function snapshot(h) {
  return clone({ state: h.state, current: h.context?.current, forms: [...h.elements].map(([id, node]) => [id, node.value, node.checked, node.selectedOptions.map((option) => option.value)]) });
}
function indexHarness(code, extra = {}) {
  const d = dom(), h = transport();
  const context = vm.createContext({ ...d, ...h, Option, URLSearchParams, TextEncoder, TextDecoder, Blob,
    window: { confirm: () => true, addEventListener() {} }, console,
    current: payload(), workbenchBusy: false,
    setWorkbenchBusy(value) { context.workbenchBusy = value; },
    setStatus: (key, params) => h.statuses.push([key, clone(params || {})]),
    setText: (node, key, params) => { node.textContent = key + JSON.stringify(params || {}); },
    setTranslatedAttribute: (node, attr, key) => node.setAttribute(attr, key),
    setOptionText: (node, key) => { node.textContent = key; },
    showLoadedDocument: h.show, closeCreationPanels() {}, renderDocumentStatus() {},
    refreshBackupMetadata: async () => {}, cancelPressPull() {},
    surfaceFailure: (data, message) => h.statuses.push(["error", data?.error || message]),
    workbenchUI: { t: (key, params) => key + JSON.stringify(params || {}), getLocale: () => "en" },
    ...extra,
  });
  vm.runInContext(code, context);
  return { ...d, ...h, context };
}

const jointPrefix = "CMD-AS-CMDP-AS-ASSEMBLIES-INSPECTION-EXCHANGE-ASSEMBLY-";
function kinematicsHarness() {
  const root = new Element("section"), h = transport(); let busy = false;
  const context = vm.createContext({ WorkbenchUI: { registerMessages() {} } });
  vm.runInContext(source("assembly-kinematics.js"), context);
  const api = context.AssemblyKinematics;
  const document = { createElement: (tag) => new Element(tag), createTextNode: (text) => { const node = new Element("text"); node.textContent = text; return node; } };
  const previews = [];
  let panel;
  panel = api.mount({ root, document, ui: { t: (key) => api.messages.en[key.split(".")[1]] || key }, post: h.post, show: h.show,
    preview: (value) => previews.push(clone(value)), delay: async () => {}, isBusy: () => busy, setBusy: (value) => { busy = value; panel?.setBusy(value); } });
  const fixture = payload();
  panel.update(fixture);
  const get = (id) => { const node = root.querySelectorAll("#" + id)[0]; assert.ok(node, id); return node; };
  return { ...h, root, panel, get, previews, fixture,
    stale(category, id) {
      fixture.kinematics[category][id] = category === "origins" ? { component: "LINK", frame: pose() } : { pose: pose(), grounded: false };
      if (category === "components") fixture.kinematics.geometry[id] = clone(fixture.kinematics.geometry.LINK);
      panel.update(fixture);
    },
    async choose(action, values) {
      get("kin-operation").value = action; await get("kin-operation").emit("change");
      for (const [key, value] of Object.entries(values)) {
        const node = get(`kin-${key}-field`);
        if (key === "members") node.querySelectorAll("input").forEach((input) => { input.checked = value.includes(input.value); });
        else {
          if (node.tagName === "SELECT") assert.ok(node.children.some((option) => option.value === String(value)), `offered ${key}=${value}`);
          node.value = Array.isArray(value) ? value.join(", ") : String(value);
        }
        if (node.tagName === "SELECT") await node.emit("change");
      }
    },
    async submit() { await get("kin-form").emit("submit"); },
  };
}
function kinSnapshot(h) {
  return clone({ state: h.state, hierarchy: h.get("kin-state").textContent, matrices: h.get("kin-matrices").textContent,
    forms: h.root.querySelectorAll("input").concat(h.root.querySelectorAll("select")).map((node) => [node.id, node.value, node.checked]), previews: h.previews });
}
async function kinSend(h, action, values, expected, invalid = false) {
  await h.choose(action, values);
  const before = kinSnapshot(h), count = h.requests.length;
  if (invalid) h.fail();
  const response = clone(h.fixture);
  response.frames = (action === "drive" ? [0, 45, 90] : [0, 45]).map((angle) => {
    const frame = clone(response.kinematics); frame.joints.joint.coordinates.angle = angle; return frame;
  });
  h.response(response);
  await h.submit();
  assert.equal(h.requests.length, count + 1);
  assert.deepEqual(h.requests.at(-1), { method: "POST", path: "/api/assembly", body: { action: "kin_" + action, ...expected } });
  if (invalid) {
    assert.match(h.get("kin-error").textContent, /F7 rejected/); assert.deepEqual(kinSnapshot(h), before);
  } else {
    assert.equal(h.get("kin-status").textContent, "Completed");
    assert.deepEqual(h.shown.at(-1), response);
    assert.deepEqual(JSON.parse(h.get("kin-state").textContent).joints, response.kinematics.joints);
    for (const row of response.kinematics.components.LINK.pose)
      assert.ok(h.get("kin-matrices").textContent.includes(row.map((value) => value.toFixed(6)).join("  ")));
  }
}
const originValues = { oid: "at20", cid: "BASE", point: [20, 5, 5], z: [0, 0, 1], x: "" };
const originBody = { oid: "at20", cid: "BASE", point: [20, 5, 5], z: [0, 0, 1] };
const jointValues = (kind) => ({ jid: "joint", kind, parent: "BASE", child: "LINK", parent_origin: "base_origin", child_origin: "link_origin" });
for (const [suffix, kind] of [["RIGID", "rigid"], ["REVOLUTE", "revolute"], ["SLIDER", "slider"], ["CYLINDRICAL", "cylindrical"], ["PIN-SLOT", "pin_slot"], ["PLANAR", "planar"], ["BALL", "ball"]]) {
  test(jointPrefix + "JOINT-TYPES-" + suffix + " labeled joint and coordinate controls", async () => {
    const h = kinematicsHarness();
    h.fixture.kinematics.joints.joint = { kind, coordinates: Object.fromEntries(({ rigid: [], revolute: ["angle"], slider: ["distance"], cylindrical: ["angle", "slide"], pin_slot: ["angle", "slide"], planar: ["slide_x", "slide_y", "angle"], ball: ["rx", "ry", "rz"] }[kind]).map((key) => [key, 0])) };
    h.panel.update(h.fixture);
    const point = suffix === "RIGID" ? [20, 5, 5] : [0, 0, 0];
    const z = suffix === "SLIDER" ? [1, 0, 0] : [0, 0, 1];
    for (const [oid, cid] of [["base_origin", "BASE"], ["link_origin", "LINK"]])
      await kinSend(h, "add_origin", { oid, cid, point, z, x: "" }, { oid, cid, point, z });
    await kinSend(h, "add_joint", jointValues(kind), jointValues(kind));
    const coordinates = { REVOLUTE: [["angle", 10]], SLIDER: [["distance", 10]], CYLINDRICAL: [["slide", 10], ["angle", 10]], "PIN-SLOT": [["slide", 10], ["angle", 10]], PLANAR: [["slide_x", 10], ["slide_y", 10], ["angle", 10]], BALL: [["rx", 10], ["ry", 10], ["rz", 10]] };
    for (const [coordinate, value] of coordinates[suffix] || [])
      await kinSend(h, "set_coordinates", { jid: "joint", coordinate, value }, { jid: "joint", coordinates: { [coordinate]: value } });
    if (["RIGID", "BALL"].includes(suffix)) {
      await kinSend(h, "ground", { cid: "BASE" }, { cid: "BASE" }); await kinSend(h, "ground", { cid: "LINK" }, { cid: "LINK" });
      await kinSend(h, "add_joint", jointValues(kind), jointValues(kind), true);
    } else if (suffix === "PIN-SLOT") {
      h.stale("origins", "DELETED");
      await kinSend(h, "add_joint", { ...jointValues(kind), child_origin: "DELETED" }, { ...jointValues(kind), child_origin: "DELETED" }, true);
    } else if (suffix === "CYLINDRICAL") {
      await h.choose("add_origin", { ...originValues, point: "Infinity, 0, 0" });
      const before = kinSnapshot(h), count = h.requests.length; await h.submit();
      assert.equal(h.requests.length, count); assert.ok(h.get("kin-error").textContent); assert.deepEqual(kinSnapshot(h), before);
    } else {
      await kinSend(h, "add_origin", { ...originValues, z: [0, 0, 0] }, { ...originBody, z: [0, 0, 0] }, true);
    }
  });
}

const relationship = (name, fn) => test(jointPrefix + "RELATIONSHIPS-AND-MOTION-" + name, fn);
relationship("JOINT-ORIGIN", async () => {
  const h = kinematicsHarness(); await kinSend(h, "add_origin", originValues, originBody);
  await kinSend(h, "add_origin", { ...originValues, x: [0, 0, 1] }, { ...originBody, x: [0, 0, 1] }, true);
});
relationship("AS-BUILT-JOINT", async () => {
  const h = kinematicsHarness(), values = { jid: "joint", kind: "revolute", parent: "C1", child: "C2", point: [0, 0, 0], z: [0, 0, 1], x: "" };
  const body = { jid: "joint", kind: "revolute", parent: "C1", child: "C2", world_origin: pose() };
  await kinSend(h, "as_built", values, body);
  h.stale("components", "DELETED");
  await kinSend(h, "as_built", { ...values, child: "DELETED" }, { ...body, child: "DELETED" }, true);
});
relationship("RIGID-GROUP", async () => {
  const h = kinematicsHarness();
  await kinSend(h, "unground", { cid: "BASE" }, { cid: "BASE" });
  await kinSend(h, "rigid_group", { gid: "group", members: ["BASE", "LINK"] }, { gid: "group", members: ["BASE", "LINK"] });
  await kinSend(h, "move_group", { gid: "group", translation: [10, 0, 0] }, { gid: "group", translation: [10, 0, 0] });
  h.stale("components", "DELETED");
  await kinSend(h, "rigid_group", { gid: "bad", members: ["BASE", "DELETED"] }, { gid: "bad", members: ["BASE", "DELETED"] }, true);
});
relationship("DRIVE-JOINTS", async () => {
  const h = kinematicsHarness();
  await kinSend(h, "drive", { jid: "joint", coordinate: "angle", start: 0, end: 90, steps: 2 }, { jid: "joint", coordinate: "angle", start: 0, end: 90, steps: 2 });
  await kinSend(h, "drive", { jid: "joint", coordinate: "angle", start: 0, end: 120, steps: 3 }, { jid: "joint", coordinate: "angle", start: 0, end: 120, steps: 3 }, true);
});
relationship("MOTION-LINK", async () => {
  const h = kinematicsHarness(), values = { lid: "link", source: "joint", source_coordinate: "angle", target: "second", target_coordinate: "angle", ratio: -2, offset: 0 };
  await kinSend(h, "add_motion_link", values, values);
  for (const value of [30, -15]) await kinSend(h, "set_coordinates", { jid: "joint", coordinate: "angle", value }, { jid: "joint", coordinates: { angle: value } });
  const bad = { ...values, source: "rigid1", target: "rigid2", source_coordinate: "", target_coordinate: "" };
  await kinSend(h, "add_motion_link", bad, bad, true);
});
relationship("JOINT-LIMITS", async () => {
  const h = kinematicsHarness();
  for (const [jid, coordinate, minimum, maximum] of [["joint", "angle", -30, 60], ["slider", "distance", 0, 50]])
    await kinSend(h, "edit_joint", { jid, coordinate, minimum, maximum }, { jid, limits: { [coordinate]: [minimum, maximum] } });
  await kinSend(h, "edit_joint", { jid: "joint", coordinate: "angle", minimum: 60, maximum: -30 }, { jid: "joint", limits: { angle: [60, -30] } }, true);
});
relationship("LOCK-SUPPRESS-EDIT-ANIMATE", async () => {
  const h = kinematicsHarness();
  await kinSend(h, "lock_joint", { jid: "joint" }, { jid: "joint" });
  await h.choose("unlock", { jid: "joint" }); await h.submit(); assert.deepEqual(h.requests.at(-1).body, { action: "kin_lock_joint", jid: "joint", locked: false });
  await kinSend(h, "suppress_joint", { jid: "joint" }, { jid: "joint" });
  await kinSend(h, "edit_joint", { jid: "joint", coordinate: "angle", minimum: -30, maximum: 60 }, { jid: "joint", limits: { angle: [-30, 60] } });
  await h.choose("unsuppress", { jid: "joint" }); await h.submit(); assert.deepEqual(h.requests.at(-1).body, { action: "kin_suppress_joint", jid: "joint", suppressed: false });
  await kinSend(h, "animate", { jid: "joint", coordinate: "angle", start: 0, end: 45, steps: 1, frame_ms: 50 }, { jid: "joint", coordinate: "angle", start: 0, end: 45, steps: 1, restore: true });
  assert.equal(h.previews.length, 3);
  await kinSend(h, "suppress_joint", { jid: "joint" }, { jid: "joint" });
  await kinSend(h, "lock_joint", { jid: "joint" }, { jid: "joint" }, true);
});
relationship("CONSTRAIN-COMPONENTS", async () => {
  const h = kinematicsHarness(); await h.choose("constrain_components", { rid: "planes", parent: "BASE", child: "LINK" });
  const frameX = [[0, 0, 1, 0], [1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 0, 1]];
  const frameY = [[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]];
  const relations = [frameX, frameY, pose()].map((frame, i) => ({ kind: "plane", parent_frame: frame, child_frame: frame, distance: i === 0 ? 15 : 0 }));
  await h.submit(); assert.deepEqual(h.requests.at(-1).body, { action: "kin_constrain_components", rid: "planes", parent: "BASE", child: "LINK", relations });
  assert.equal(h.get("kin-status").textContent, "Completed"); assert.deepEqual(JSON.parse(h.get("kin-state").textContent).joints, payload().kinematics.joints);
  const fields = h.root.querySelectorAll("input");
  await h.root.querySelectorAll("button").filter((node) => node.dataset.kinLabel === "remove")[2].click();
  for (const node of fields) {
    if (node.id?.includes("relation-distance")) node.value = node.id.endsWith("1") ? "10" : "20";
    if (node.id?.includes("relation-parent_z") || node.id?.includes("relation-child_z")) node.value = "1, 0, 0";
  }
  const before = kinSnapshot(h); h.fail(); await h.submit();
  assert.deepEqual(h.requests.at(-1), { method: "POST", path: "/api/assembly", body: { action: "kin_constrain_components", rid: "planes", parent: "BASE", child: "LINK", relations: [10, 20].map((distance) => ({ kind: "plane", parent_frame: frameX, child_frame: frameX, distance })) } });
  assert.match(h.get("kin-error").textContent, /F7 rejected/); assert.deepEqual(kinSnapshot(h), before);
});
test("CMD-AS-ASSEMBLIES-INSPECTION-EXCHANGE-CONTACT-SETS", async () => {
  const h = kinematicsHarness();
  await kinSend(h, "add_contact_set", { left: "BASE", right: "LINK" }, { pairs: [["BASE", "LINK"]] });
  await kinSend(h, "move_component", { cid: "LINK", position: [10, 0, 0] }, { cid: "LINK", pose: pose(10) });
  h.stale("components", "C99");
  await kinSend(h, "add_contact_set", { left: "BASE", right: "C99" }, { pairs: [["BASE", "C99"]] }, true);
});

const selectionPrefix = "CMD-CV-CMDP-CV-CONSTRUCTION-AND-SELECTION-SELECTION-FILTERS-";
for (const [suffix, kind, ids, bad] of [
  ["COMPONENTS", "component", ["C_LINK"], "mesh:mesh_face:t0"],
  ["JOINT-ORIGINS", "joint_origin", ["JO_A", "JO_B"], "JO99"],
  ["JOINTS", "joint", ["J_REV"], "C_BASE"],
]) {
  test(selectionPrefix + suffix + " filter checkbox and viewport pick", async () => {
    const registry = ["component", "joint_origin", "joint"].map((id) => ({ id, labels: { en: id } }));
    let hits = [];
    const h = indexHarness(section("    function filterLabel(", '\n    document.getElementById("selection-all").addEventListener'), {
      selectionLogic: { createState, resolveHits }, filterState: createState({ kinds: registry, enabled_kinds: [] }),
      filterBusy: false, filteredSelection: null, filteredError: null,
      showSelectionOverlays() {}, highlightFilteredSelection() {},
      viewportSelectionHits: () => hits,
    });
    vm.runInContext(declaration("async function pickFilteredFromViewport()"), h.context);
    vm.runInContext("renderFilterControls()", h.context);
    const checkbox = h.get("selection-kind-options").querySelectorAll("input").find((input) => input.value === kind);
    checkbox.checked = true;
    h.response({ ...createState({ kinds: registry, enabled_kinds: [kind] }), selection: null });
    await checkbox.emit("change");
    assert.deepEqual(h.requests.at(-1), { method: "POST", path: "/api/selection/filters", body: { enabled_kinds: [kind] } });
    for (const id of ids) {
      const selection = { kind, id, owner: "C_LINK", ...(kind === "joint_origin" ? { xyz: id === "JO_A" ? [10, 0, 0] : [20, 0, 0] } : {}) };
      hits = [{ kind, id, distance: 1, occludes: false }]; h.response({ ok: true, selection });
      await h.context.pickFilteredFromViewport();
      assert.deepEqual(h.requests.at(-1), { method: "POST", path: "/api/selection/pick", body: { kind, id } });
      assert.match(h.get("filtered-selection-readout").textContent, new RegExp(id));
      if (selection.xyz) assert.ok(h.get("filtered-selection-readout").textContent.includes(selection.xyz.join(", ") + " mm"));
    }
    const before = snapshot(h), selected = clone(h.context.filteredSelection), displayed = h.get("filtered-selection-readout").textContent;
    hits = [{ kind, id: bad, distance: 1, occludes: false }]; h.fail("Rejected pick");
    await h.context.pickFilteredFromViewport();
    assert.deepEqual(h.requests.at(-1), { method: "POST", path: "/api/selection/pick", body: { kind, id: bad } });
    assert.deepEqual(clone(h.context.filteredSelection), selected); assert.deepEqual(snapshot(h), before);
    assert.equal(h.get("filtered-selection-readout").textContent, displayed);
    assert.match(h.get("filtered-selection-error").textContent, /entityNotFound/);
  });
}

function configurationHarness() {
  const h = indexHarness(
    declaration("async function parameterPost(body)") + "\n" + declaration("async function submitParameters(body)") + "\n"
    + section('    const configurationActive = document.getElementById("configuration-active")', '    document.getElementById("parameter-add")'),
    {
      tableCell: (row, value) => { const cell = row.appendChild(new Element("td")); if (value instanceof Element) cell.appendChild(value); else cell.textContent = value; },
      tableInput: (_name, value) => { const input = new Element("input"); input.value = value; return input; },
      parameterMessages: {}, userParameterRows: {}, tableFields: () => [],
    });
  const fixture = payload();
  fixture.configuration_columns = {
    user: [{ name: "width", unit: "mm", values: { SMALL: "20", LARGE: "30" } }, { name: "hole_count", unit: "", values: { SMALL: "2", LARGE: "4" } }],
    feature: [{ node_id: "extrude", field: "distance", unit: "mm", values: { SMALL: "10", LARGE: "15" } }, { node_id: "fillet", field: "radius", unit: "mm", values: { SMALL: "1", LARGE: "2" } }],
  };
  fixture.configuration_aspects = { features: ["RIB"], bodies: ["COVER"], aspects: { SMALL: {}, LARGE: {} }, assets: {}, active: {}, theme_tables: {} };
  h.context.current = fixture;
  vm.runInContext("renderConfigurations(current)", h.context);
  h.context.show = (value) => { h.show(value); h.context.current = clone(value); vm.runInContext("renderConfigurations(current)", h.context); };
  h.context.showLoadedDocument = h.context.show;
  return { ...h, fixture };
}
const configPrefix = "CMD-HI-CMDP-HI-SHEET-METAL-PARAMETERS-TIMELINE-CONFIGURATIONS-";
async function column(h, key, values, target, kind, unit, invalid = false) {
  h.get("configuration-column-target").value = key; await h.get("configuration-column-target").emit("change");
  h.get("configuration-column-values").rows.forEach((row) => { row.querySelector("input").value = values[row.dataset.configurationId]; });
  const before = snapshot(h), shown = h.shown.length;
  const expected = { action: "configure_column", kind, target, unit, values };
  h.response(h.fixture); if (invalid) h.fail("Invalid configured value");
  await h.get("configuration-column-apply").click();
  assert.deepEqual(h.requests.at(-1), { method: "POST", path: "/api/parameters", body: expected });
  if (invalid) { assert.deepEqual(snapshot(h), before); assert.equal(h.shown.length, shown); assert.deepEqual(h.statuses.at(-1), ["error", "Invalid configured value"]); }
  else {
    assert.deepEqual(h.shown.at(-1).configuration_columns, h.fixture.configuration_columns);
    assert.deepEqual(h.get("configuration-column-values").rows.map((row) => row.querySelector("input").value), Object.values(values));
  }
}
test(configPrefix + "CONFIGURE-USER-PARAMETERS", async () => {
  const h = configurationHarness();
  await column(h, "user:width", { SMALL: "20", LARGE: "30" }, "width", "user", "mm");
  await column(h, "user:hole_count", { SMALL: "2", LARGE: "4" }, "hole_count", "user", "");
  for (const id of ["SMALL", "LARGE"]) {
    h.get("configuration-active").value = id; const response = clone(h.fixture); response.configurations.active_id = id; h.response(response);
    await h.get("configuration-active").emit("change");
    assert.deepEqual(h.requests.at(-1).body, { action: "activate_configuration", id });
    assert.equal(h.shown.at(-1).configurations.active_id, id);
  }
  await column(h, "user:width", { SMALL: "not-a-number", LARGE: "30" }, "width", "user", "mm", true);
});
test(configPrefix + "CONFIGURE-FEATURE-PARAMETERS", async () => {
  const h = configurationHarness();
  await column(h, "feature:extrude:distance", { SMALL: "10", LARGE: "15" }, { node_id: "extrude", field: "distance" }, "feature", "mm");
  await column(h, "feature:fillet:radius", { SMALL: "1", LARGE: "2" }, { node_id: "fillet", field: "radius" }, "feature", "mm");
  await column(h, "feature:fillet:radius", { SMALL: "20", LARGE: "2" }, { node_id: "fillet", field: "radius" }, "feature", "mm", true);
});
async function aspects(h, id, value, invalid = false) {
  h.get("aspect-configuration").value = id;
  for (const [key, field] of [["suppressed", "aspect-suppressed"], ["hidden", "aspect-hidden"]])
    h.get(field).children.forEach((option) => { option.selected = (value[key] || []).includes(option.value); });
  h.get("aspect-properties").value = JSON.stringify(value.properties || {}); h.get("aspect-themes").value = JSON.stringify(value.themes || {});
  for (const kind of ["material", "appearance", "rule"]) h.get("aspect-" + kind).value = value[kind + "_id"] || "";
  const before = snapshot(h), shown = h.shown.length;
  const response = clone(h.fixture); response.configuration_aspects.active = value; h.response(response);
  if (invalid) h.fail("Unknown asset or theme");
  await h.get("configuration-aspects-apply").click();
  assert.deepEqual(h.requests.at(-1), { method: "POST", path: "/api/parameters", body: { action: "configure_aspects", id, value: { suppressed: [], hidden: [], properties: {}, themes: {}, ...value } } });
  if (invalid) { assert.deepEqual(snapshot(h), before); assert.equal(h.shown.length, shown); assert.match(h.get("configuration-aspects-result").textContent, /Unknown asset/); }
  else {
    assert.match(h.get("configuration-aspects-result").textContent, /configuration_aspect_saved/);
    assert.deepEqual(JSON.parse(h.get("configuration-aspects-active").textContent), value);
  }
}
test(configPrefix + "CONFIGURE-SUPPRESSION-VISIBILITY-MATERIAL-APPEARANCE-RULES-PROPERTIES", async () => {
  const h = configurationHarness();
  await aspects(h, "SMALL", { suppressed: [], hidden: [], material_id: "MAT-AL", appearance_id: "AP-BLUE", rule_id: "RULE-A", properties: { size: "small" } });
  await aspects(h, "LARGE", { suppressed: ["RIB"], hidden: ["COVER"], material_id: "MAT-STEEL", appearance_id: "AP-RED", rule_id: "RULE-B", properties: { size: "large" } });
  await aspects(h, "SMALL", { material_id: "MAT99" }, true);
});
test(configPrefix + "THEME-TABLES", async () => {
  const h = configurationHarness();
  for (const [id, density] of [["AL", 2700], ["STEEL", 7850]]) {
    h.get("configuration-asset-kind").value = "material"; h.get("configuration-asset-id").value = id;
    h.get("configuration-asset-value").value = JSON.stringify({ density_kg_m3: density }); h.response(h.fixture);
    await h.get("configuration-asset-save").click();
    assert.deepEqual(h.requests.at(-1).body, { action: "put_configuration_asset", kind: "material", id, value: { density_kg_m3: density } });
    h.get("theme-table-id").value = "Physical"; h.get("theme-variant-id").value = id; h.get("theme-variant-value").value = JSON.stringify({ material_id: id });
    await h.get("theme-variant-save").click();
    assert.deepEqual(h.requests.at(-1), { method: "POST", path: "/api/parameters", body: { action: "put_theme_variant", id: "Physical", variant: id, value: { material_id: id } } });
    assert.match(h.get("configuration-aspects-result").textContent, /configuration_aspect_saved/);
  }
  await aspects(h, "SMALL", { themes: { Physical: "AL" } }); await aspects(h, "LARGE", { themes: { Physical: "STEEL" } });
  await aspects(h, "SMALL", { themes: { UnknownPhysical: "STEEL" } }, true);
});

function exchangeHarness() {
  const h = transport(), d = dom(); let busy = false;
  class Group { children = []; add(child) { this.children.push(child); } remove(child) { this.children = this.children.filter((item) => item !== child); } }
  const scene = new Group();
  const window = { addEventListener() {}, FileReader: class { readAsDataURL(file) { this.result = "data:application/octet-stream;base64," + file.base64; this.onload(); } } };
  vm.runInNewContext(source("exchange-ui.js"), { window });
  const panel = window.WorkbenchExchange.mount({ document: d.document, window, THREE: { Group }, scene, post: h.post,
    show: (value) => { h.show(value); panel.update(value); }, translate: (key, params) => key + JSON.stringify(params || {}),
    isBusy: () => busy, setBusy: (value) => { busy = value; } });
  panel.update(payload());
  return { ...h, ...d, panel, scene };
}
const insertPrefix = "CMD-AS-CMDP-AS-ASSEMBLIES-INSPECTION-EXCHANGE-INSERT-TOOLS-SUPPLIER-CONTENT-INSERT-";
for (const extension of ["svg", "dxf"]) {
  test(insertPrefix + extension.toUpperCase(), async () => {
    const h = exchangeHarness();
    const raw = extension === "svg" ? '<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><rect width="10" height="10"/><circle cx="5" cy="5" r="2"/></svg>'
      : '0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n0\nLINE\n8\nCUT\n10\n0\n20\n0\n11\n20\n21\n0\n0\nCIRCLE\n8\nHOLE\n10\n10\n20\n5\n40\n2\n0\nENDSEC\n0\nEOF\n';
    const content = Buffer.from(raw).toString("base64"), name = "fixture." + extension;
    h.get("insert-file").files = [{ name, size: Buffer.byteLength(raw), base64: content }];
    h.get("insert-scale").value = "1"; h.get("insert-plane").value = "world-xy";
    const response = payload(); response.history.push({ id: "inserted", op: "insert_" + extension, params: { name } });
    h.response(response); await h.get("insert-submit").click();
    const body = { name, content, scale_mm_per_unit: 1, plane: "world-xy" };
    assert.deepEqual(h.requests.at(-1), { method: "POST", path: "/api/insert/" + extension, body });
    assert.deepEqual(h.shown.at(-1), response); assert.match(h.get("insert-result").textContent, /exchange_insert_done/);
    h.get("insert-file").files = [{ name, size: 7, base64: "Y29ycnVwdA==" }];
    const before = snapshot(h), shown = h.shown.length, scene = clone(h.scene);
    h.fail("Malformed " + extension); await h.get("insert-submit").click();
    assert.deepEqual(h.requests.at(-1).body, { ...body, content: "Y29ycnVwdA==" });
    assert.match(h.get("insert-result").textContent, /Malformed/); assert.ok(h.get("insert-result").classes.has("error"));
    assert.equal(h.shown.length, shown); assert.deepEqual(snapshot(h), before); assert.deepEqual(clone(h.scene), scene);
  });
}
for (const [format, name] of [["iges", "iges-export.igs"], ["obj", "obj-export.obj"], ["stl", "stl-export.stl"], ["3mf", "3mf-export.3mf"], ["usdz", "usd_usdz-export.usdz"], ["dxf", "two-entities-dxf-export.dxf"], ["sketch-dxf", "two-entities-sketch-dxf-export.dxf"]]) {
  const suffix = format === "usdz" ? "USD-USDZ" : format.toUpperCase();
  test("CMD-F7-FORMAT-EXPORT-" + suffix, async () => {
    const h = exchangeHarness(); h.get("export-format").value = format; h.get("export-path").value = "/saved/" + name;
    h.get("export-sketch").value = "sketch-1";
    const result = { ok: true, format, path: "/saved/" + name, size: 684, sha256: "f7-output-sha", writer: { unit: "mm" } };
    h.response(result); await h.get("export-submit").click();
    const request = { method: "POST", path: "/api/export", body: { format, path: result.path, sketch: format === "sketch-dxf" ? "sketch-1" : "" } };
    assert.deepEqual(h.requests.at(-1), request); assert.ok(h.get("export-result").textContent.includes(name)); assert.match(h.get("export-result").textContent, /684.*f7-output-sha/);
    const before = snapshot(h), scene = clone(h.scene); h.fail("Permission denied: existing target"); await h.get("export-submit").click();
    assert.deepEqual(h.requests.at(-1), request); assert.match(h.get("export-result").textContent, /Permission denied/);
    assert.ok(h.get("export-result").classes.has("error")); assert.deepEqual(snapshot(h), before); assert.deepEqual(clone(h.scene), scene);
  });
}

const openCode = section('    document.getElementById("open-document").addEventListener("change"', '    stepExportButton.addEventListener("click"');
function openHarness() {
  return indexHarness(declaration("async function postRawDocument(path, body, contentType") + "\n" + declaration("async function postRawStep(path, body)")
    + '\nconst sessionFileInput = document.getElementById("session-open");\nconst stepFileInput = document.getElementById("open-step");\n' + openCode);
}
for (const [suffix, name] of [["RHINO", "rhino-open.3dm"], ["IGES", "iges-open.igs"], ["SAT", "sat-open.sat"], ["STEP", "cube-step-open.step"], ["FBX", "fbx-open.fbx"], ["OBJ", "obj-open.obj"], ["STL", "stl-open.stl"], ["DXF", "two-entities-dxf-open.dxf"]]) {
  test("CMD-F7-FORMAT-OPEN-" + suffix, async () => {
    const h = openHarness();
    const raw = suffix === "STEP" ? cubeStep : readFileSync(new URL("./fixtures/legal-import/" + name, import.meta.url));
    const bytes = Uint8Array.from(raw).buffer;
    const file = { name, size: bytes.byteLength, arrayBuffer: async () => bytes };
    const control = h.get(suffix === "STEP" ? "open-step" : "open-document"); control.files = [file];
    h.response(payload()); await control.emit("change");
    const request = { method: "POST", path: suffix === "STEP" ? "/api/step/import" : "/api/exchange/open?filename=" + name,
      body: suffix === "STEP" ? bytes : file, headers: { "Content-Type": suffix === "STEP" ? "application/step" : "application/octet-stream" } };
    assert.deepEqual(h.requests.at(-1), request); assert.deepEqual(h.shown.at(-1), payload());
    assert.match(h.statuses.at(-1)[0], suffix === "STEP" ? /status_step_opened/ : /status_document_opened/);
    const invalidBytes = bytes.slice(0, 5), invalidFile = { name, size: 5, arrayBuffer: async () => invalidBytes };
    control.files = [invalidFile]; const before = snapshot(h), shown = h.shown.length;
    h.fail("Truncated source"); await control.emit("change");
    assert.deepEqual(h.requests.at(-1), { ...request, body: suffix === "STEP" ? invalidBytes : invalidFile });
    assert.deepEqual(h.statuses.at(-1), ["error", "Truncated source"]); assert.equal(h.shown.length, shown); assert.deepEqual(snapshot(h), before);
  });
}
test(insertPrefix + "MESH", async () => {
  const h = indexHarness(declaration("async function insertMeshFile(file)") + "\n"
    + section('    document.getElementById("insert-mesh").addEventListener', '    function createIndependentBody()'),
    { setMeshImportStatus: (key, params) => statuses.push([key, clone(params || {})]), meshImportReason: (value) => value });
  const statuses = [];
  for (const extension of ["obj", "stl", "3mf"]) {
    h.get("mesh-units").value = extension === "3mf" ? "file" : "mm"; h.get("mesh-scale").value = "1";
    const raw = extension === "3mf" ? openTriangle3mf : readFileSync(new URL("./fixtures/" + (extension === "obj" ? "mesh-nonmanifold.obj" : "mesh-open-ascii.stl"), import.meta.url));
    const file = new File([raw], "open." + extension);
    const response = { ...payload(), imported_mesh_id: "M1", mesh_bodies: { M1: { id: "M1", source_name: file.name, triangle_count: 1, topology_warnings: [{ code: "open_surface" }], selected_units: h.get("mesh-units").value } } };
    const requests = h.requests.length;
    h.response(response); h.get("mesh-file-input").files = [file]; await h.get("insert-mesh").click(); await h.get("mesh-file-input").emit("change");
    assert.equal(h.requests.length, requests);
    await h.get("mesh-import-apply").click();
    assert.deepEqual(h.requests.at(-1), { method: "POST", path: `/api/mesh/import?filename=open.${extension}&units=${h.get("mesh-units").value}&scale=1`, body: file, headers: { "Content-Type": "application/octet-stream" } });
    assert.deepEqual(h.shown.at(-1), response); assert.deepEqual(statuses.at(-1), ["workbench.mesh_imported", { name: file.name, triangles: 1 }]);
  }
  const replacement = new File([readFileSync(new URL("./fixtures/legal-import/obj-open.obj", import.meta.url))], "replacement.OBJ");
  const units = h.get("mesh-units"), apply = h.get("mesh-import-apply");
  assert.equal(units.value, "file");
  h.get("mesh-file-input").files = [replacement];
  const requestCount = h.requests.length;
  await h.get("mesh-file-input").emit("change");
  assert.equal(h.get("mesh-use-file-units").disabled, true);
  assert.equal(units.value, "");
  assert.equal(apply.disabled, true);
  assert.equal(h.requests.length, requestCount);
  units.value = "cm"; await units.emit("change");
  assert.equal(apply.disabled, false);
  h.response({ ...payload(), imported_mesh_id: "M2", mesh_bodies: { M2: { source_name: replacement.name, triangle_count: 12 } } });
  await apply.click();
  assert.deepEqual(h.requests.at(-1), { method: "POST", path: "/api/mesh/import?filename=replacement.OBJ&units=cm&scale=1", body: replacement, headers: { "Content-Type": "application/octet-stream" } });
  assert.equal(h.get("mesh-use-file-units").disabled, false);
  const invalidFile = new File(["v 0 0 0\nf 1 2 99\n"], "bad.obj");
  h.get("mesh-units").value = "mm"; h.get("mesh-file-input").files = [invalidFile];
  const before = snapshot(h), shown = h.shown.length; h.fail("Face index out of range"); await h.get("mesh-file-input").emit("change");
  await h.get("mesh-import-apply").click();
  assert.deepEqual(h.requests.at(-1), { method: "POST", path: "/api/mesh/import?filename=bad.obj&units=mm&scale=1", body: invalidFile, headers: { "Content-Type": "application/octet-stream" } });
  assert.match(statuses.at(-1)[1].reason, /Face index/); assert.equal(h.shown.length, shown); assert.deepEqual(snapshot(h), before);
});
test("CMD-F7-FORMAT-EXPORT-STEP", async () => {
  assert.match(index, /<option value="step" data-i18n-option="workbench.exchange_step">STEP<\/option>/);
  assert.equal([...source("ui-i18n.js").matchAll(/\bexchange_step: "STEP"/g)].length, 2);
  for (const scope of ["active", "all"]) {
    const h = exchangeHarness();
    h.get("export-format").value = "step";
    h.get("export-path").value = "/saved/cube-step-export.step";
    const result = { format: "step", path: h.get("export-path").value, size: 684, sha256: "f7-output-sha", writer: { unit: "mm" } };
    h.get("export-step-scope").value = scope;
    const request = { method: "POST", path: "/api/export", body: { format: "step", path: result.path, sketch: "", scope } };
    h.response(result); await h.get("export-submit").click();
    assert.deepEqual(h.requests.at(-1), request);
    assert.match(h.get("export-result").textContent, /cube-step-export\.step.*684.*f7-output-sha/);
    const before = snapshot(h), scene = clone(h.scene);
    h.fail("Permission denied: existing target"); await h.get("export-submit").click();
    assert.deepEqual(h.requests.at(-1), request);
    assert.match(h.get("export-result").textContent, /Permission denied/);
    assert.ok(h.get("export-result").classes.has("error"));
    assert.deepEqual(snapshot(h), before); assert.deepEqual(clone(h.scene), scene);
  }
});
