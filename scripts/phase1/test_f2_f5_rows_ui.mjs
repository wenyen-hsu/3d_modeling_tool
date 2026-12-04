import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { File } from "node:buffer";
import test from "node:test";
import vm from "node:vm";

const read = (path) => readFileSync(new URL(path, import.meta.url), "utf8");
const html = read("./static/index.html");
const plain = (value) => JSON.parse(JSON.stringify(value));
function moduleFunctions(path) {
  const source = read(path);
  const names = [...source.matchAll(/export function (\w+)/g)].map((match) => match[1]);
  return vm.runInNewContext(`${source.replaceAll("export function", "function")}\n({${names.join(",")}})`);
}
const patterns = moduleFunctions("./static/solid-pattern-controls.js");
const filters = moduleFunctions("./static/selection_filters.js");
function inline(name) {
  const source = html.match(new RegExp(`    (?:async )?function ${name}\\([^]*?\\n    \\}`));
  assert.ok(source, `real inline handler ${name}`);
  return source[0];
}
function element() {
  return { value: "", checked: false, textContent: "", attributes: {}, children: [],
    classList: { toggle() {} }, setAttribute(key, value) { this.attributes[key] = value; },
    append(...children) { this.children.push(...children); }, appendChild(child) { this.children.push(child); },
    replaceChildren() { this.children = []; }, addEventListener() {} };
}
function zipParts(parts) {
  const records = [], directory = [];
  let offset = 0;
  for (const [path, text] of Object.entries(parts)) {
    const name = Buffer.from(path), data = Buffer.from(text);
    let crc = 0xffffffff;
    for (const byte of data) {
      crc ^= byte;
      for (let bit = 0; bit < 8; bit++) crc = (crc >>> 1) ^ (crc & 1 ? 0xedb88320 : 0);
    }
    crc = (crc ^ 0xffffffff) >>> 0;
    const local = Buffer.alloc(30), central = Buffer.alloc(46);
    local.writeUInt32LE(0x04034b50);
    local.writeUInt16LE(20, 4);
    local.writeUInt32LE(crc, 14);
    local.writeUInt32LE(data.length, 18);
    local.writeUInt32LE(data.length, 22);
    local.writeUInt16LE(name.length, 26);
    central.writeUInt32LE(0x02014b50);
    central.writeUInt16LE(20, 4);
    central.writeUInt16LE(20, 6);
    central.writeUInt32LE(crc, 16);
    central.writeUInt32LE(data.length, 20);
    central.writeUInt32LE(data.length, 24);
    central.writeUInt16LE(name.length, 28);
    central.writeUInt32LE(offset, 42);
    records.push(local, name, data);
    directory.push(central, name);
    offset += local.length + name.length + data.length;
  }
  const end = Buffer.alloc(22), central = Buffer.concat(directory);
  end.writeUInt32LE(0x06054b50);
  end.writeUInt16LE(directory.length / 2, 8);
  end.writeUInt16LE(directory.length / 2, 10);
  end.writeUInt32LE(central.length, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...records, central, end]);
}
function mockMeshFile(topology, extension, badIndex = false) {
  const vertices = [[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1]];
  const triangles = badIndex ? [[0, 1, 99]] : topology === "open" ? [[0, 1, 2]] : [[0, 1, 2], [1, 0, 3], [0, 1, 4]];
  let content;
  if (extension === "obj") content = vertices.map((v) => `v ${v.join(" ")}`).join("\n") + "\n"
    + triangles.map((t) => `f ${t.map((i) => i + 1).join(" ")}`).join("\n");
  else if (extension === "stl") content = "solid mock\n" + triangles.map((t) => "facet normal 0 0 0\nouter loop\n"
    + t.map((i) => `vertex ${vertices[i].join(" ")}`).join("\n") + "\nendloop\nendfacet").join("\n") + "\nendsolid mock\n";
  else content = zipParts({
    "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/3D/3dmodel.model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>',
    "_rels/.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rel0" Target="/3D/3dmodel.model" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>',
    "3D/3dmodel.model": '<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" unit="centimeter"><resources><object id="1" type="model"><mesh><vertices>'
      + vertices.map(([x, y, z]) => `<vertex x="${x}" y="${y}" z="${z}"/>`).join("") + '</vertices><triangles>'
      + triangles.map(([a, b, c]) => `<triangle v1="${a}" v2="${b}" v3="${c}"/>`).join("")
      + '</triangles></mesh></object></resources><build><item objectid="1"/></build></model>',
  });
  return new File([content], `${topology}.${extension}`);
}
function harness(names) {
  const window = {};
  vm.runInNewContext(read("./static/hole-thread.js"), { window });
  vm.runInNewContext(read("./static/ui-i18n.js"), { window });
  window.HoleThread.configureCatalog(JSON.parse(read("../phase0/thread-standards.json")));
  window.WorkbenchUI.setLocale("en");
  // Register the actual inline dictionaries, including server rejection reasons.
  vm.runInNewContext(html.match(/    workbenchUI.registerMessages\("selectionFilters", \{[^]*?\n    \}\);/)[0],
    { workbenchUI: window.WorkbenchUI });
  const elements = {};
  const get = (id) => elements[id] ||= element();
  const calls = [];
  const context = {
    URLSearchParams, holeThreadTools: window.HoleThread, workbenchUI: window.WorkbenchUI,
    document: { getElementById: get, createElement: element, createTextNode: (text) => text },
    current: { active_body_id: "plate", selection: null, history: [], mesh_bodies: {} },
    workbenchBusy: false, assemblyDisplayed: false, featureSelectionInFlight: false,
    featureOperationInFlight: false, holePending: true, threadPending: true,
    threadRepeatMode: false, threadRepeatAvailable: true, holeError: null, threadError: null, holeTarget: null, holeTargetPicking: false,
    holePanel: {}, threadPanel: {}, holeFaceReadout: get("hole-face-readout"),
    holeApplyButton: get("hole-apply"), holeErrorReadout: get("hole-error"),
    threadFaceReadout: get("thread-face-readout"), threadApplyButton: get("thread-apply"),
    threadRepeatButton: get("thread-repeat"), threadErrorReadout: get("thread-error"),
    threadCalloutReadout: get("thread-callout"), filterBusy: false, filteredError: null,
    filteredSelection: null, meshOperationStatus: null, meshImportStatus: null,
    setWorkbenchBusy(value) { context.workbenchBusy = value; },
    setStatus(key, params) { context.status = { key, params }; },
    show(payload) { context.current = payload; },
    highlightFilteredSelection() {},
    operationLabel(command) { return command; },
    async post(url, body) {
      calls.push({ url, body: plain(body) });
      if (context.rejection) throw Object.assign(new Error(context.rejection), { payload: { reason: "entity_not_found" } });
      return context.response || context.current;
    },
  };
  vm.createContext(context);
  vm.runInContext(["setText", "localized", ...names].map(inline).join("\n"), context);
  return { c: context, get, calls, tools: window.HoleThread };
}
const featureHandlers = ["holeFormValues", "threadFormValues", "renderHolePanel", "renderThreadPanel",
  "renderThreadCallout", "applyPendingFeature", "openThread"];
function feature(kind, changes = {}) {
  const h = harness(featureHandlers);
  for (const type of ["hole", "thread"]) {
    for (const [key, schema] of Object.entries(h.tools.fieldSchemas[type])) {
      if (key === "placement_offset") continue;
      const id = `${type}-${key.replaceAll("_", "-").replace("fit-class", "fit")}`;
      h.get(id)[schema.type === "boolean" ? "checked" : "value"] = schema.type === "boolean" ? schema.default : String(schema.default);
    }
  }
  h.get("hole-offset-u").value = "0";
  h.get("hole-offset-v").value = "0";
  for (const [key, value] of Object.entries(changes)) h.get(`${kind}-${key}`).value = String(value);
  const surface = { id: 0, kind: kind === "hole" ? "plane" : "cylinder" };
  h.c.current.face_surfaces = [surface];
  h.c.current.selection = { kind: "face", id: 0, body_id: "plate", point: [10, 10, 10], surface, internal: false };
  return h;
}
async function dispatchFeature(h, kind, expected) {
  const before = plain(h.c.current);
  await h.c.applyPendingFeature(kind);
  assert.deepEqual(h.calls.at(-1), { url: "/api/session/apply", body: { op: kind, args: expected } });
  assert.deepEqual(plain(h.c.current), before);
  assert.equal(h.c.workbenchBusy, false);
}
async function serverReject(h, kind, expected, reason) {
  const before = plain(h.c.current);
  h.c.rejection = reason;
  await dispatchFeature(h, kind, expected);
  assert.deepEqual(plain(h.c.current), before);
  assert.equal(h.get(`${kind}-error`).attributes["data-i18n"], "workbench.feature_failed");
  assert.ok(h.get(`${kind}-error`).textContent.includes(reason));
}
const holeArgs = { diameter: 4, depth: 10, placement_offset: [0, 0], style: "simple", depth_mode: "blind",
  counterbore_diameter: 8, counterbore_depth: 2, countersink_diameter: 8, countersink_angle: 90,
  thread_standard: "ISO metric coarse v1", thread_designation: "M6x1", thread_pitch: 1,
  thread_fit_class: "6H", thread_mode: "cosmetic", thread_hand: "right", thread_length: 10 };
const threadArgs = { standard: "ISO metric coarse v1", designation: "M10x1.5", pitch: 1.5,
  fit_class: "6g", mode: "modeled", hand: "right", full_length: false, length: 6, offset: 0 };
async function locallyReject(h, kind) {
  const before = plain(h.c.current), count = h.calls.length;
  await h.c.applyPendingFeature(kind);
  assert.equal(h.calls.length, count);
  assert.deepEqual(plain(h.c.current), before);
  assert.equal(h.get(`${kind}-error`).attributes["data-i18n"], "workbench.feature_invalid_typed_edit");
}

test("CMD-SO-HOLE-PLACEMENT-FROM-SKETCH: To fields, point placement and transactional server errors", async () => {
  const h = feature("hole", { "sketch-id": "sketch1", "sketch-entities": "p1", "depth-mode": "to_object" });
  h.c.current.selection = null;
  await locallyReject(h, "hole");
  h.c.holeTarget = { id: 2, body_id: "plate", point: [3, 2, 10.3], normal: [-.1, 0, 1] };
  const args = { ...holeArgs, depth: 1, sketch_id: "sketch1", sketch_entity_ids: ["p1"], extent: "to_object",
    target_point: [3, 2, 10.3], target_normal: [-.1, 0, 1], target_face_point: [3, 2, 10.3] };
  await dispatchFeature(h, "hole", args);
  assert.equal(h.get("hole-target-fields").hidden, false);
  assert.match(h.get("hole-target-readout").textContent, /Termination face 2/);
  for (const reason of ["To termination face is unreachable", "To termination face is behind the origin"]) {
    await serverReject(h, "hole", args, reason);
    assert.equal(h.c.holeTarget.id, 2);
  }
  h.c.holeTargetPicking = true;
  h.get("hole-depth-mode").value = "blind";
  h.c.renderHolePanel();
  assert.equal(h.c.holeTargetPicking, false);
  assert.equal(h.get("hole-target-fields").hidden, true);
  assert.equal(h.get("hole-depth").disabled, false);
  h.get("hole-depth-mode").value = "to_object";
  h.c.renderHolePanel();
  assert.equal(h.get("hole-depth").disabled, true);
  h.c.holeTarget.body_id = "other";
  await locallyReject(h, "hole");
  for (const [locale, labels] of [["en", ["Distance", "To", "All", "Termination face"]], ["zh-TW", ["距離", "至", "全部", "終止面"]]]) {
    h.c.workbenchUI.setLocale(locale);
    for (const [i, key] of ["hole_extent_distance", "hole_extent_to", "hole_extent_all", "hole_termination_face"].entries()) {
      assert.equal(h.c.workbenchUI.t(`workbench.${key}`), labels[i]);
    }
  }
});

test("CMD-SO-HOLE-PLACEMENT-AT-POINT: picked point and outside-face server rejection", async () => {
  const h = feature("hole");
  h.c.current.selection.point = [5, 5, 10];
  await dispatchFeature(h, "hole", holeArgs);
  h.c.current.selection.point = [25, 5, 10];
  await serverReject(h, "hole", holeArgs, "picked point is not on the selected face");
});
test("CMD-SO-HOLE-PLACEMENT-FROM-SKETCH: circle references and server-validated entity kind", async () => {
  const h = feature("hole", { "sketch-id": "sketch1", "sketch-entities": "circle1, circle2" });
  h.c.current.selection = null;
  const args = { ...holeArgs, sketch_id: "sketch1", sketch_entity_ids: ["circle1", "circle2"] };
  await dispatchFeature(h, "hole", args);
  h.get("hole-sketch-entities").value = "line1";
  await serverReject(h, "hole", { ...args, sketch_entity_ids: ["line1"] }, "hole placement requires selected sketch circles");
  h.get("hole-sketch-entities").value = "";
  await locallyReject(h, "hole");
  assert.equal(h.tools.buildHoleCommand({ selection: null, activeBodyId: "plate", assembly: true,
    fields: h.tools.fieldSchemas.hole, values: { ...holeArgs, sketch_id: "sketch1", sketch_entity_ids: ["circle1"] } }), null);
  for (const id of ["hole-sketch-id", "hole-sketch-entities"]) assert.ok(html.includes(`id="${id}"`));
  assert.notEqual(h.c.workbenchUI.t("workbench.hole_sketch_id"), "workbench.hole_sketch_id");
});
for (const [suffix, values, invalid] of [
  ["SIMPLE-HOLE", {}, { depth: 0 }],
  ["COUNTERBORE-HOLE", { style: "counterbore", "counterbore-diameter": 8, "counterbore-depth": 2 }, { "counterbore-depth": -1 }],
  ["COUNTERSINK-HOLE", { style: "countersink", "countersink-diameter": 8, "countersink-angle": 90 }, { "countersink-diameter": 3 }],
]) {
  test(`CMD-SO-${suffix}: exact styled-hole command and invalid dimensions blocked`, async () => {
    const h = feature("hole", values);
    const expected = { ...holeArgs, ...Object.fromEntries(Object.entries(values).map(([key, value]) => [key.replaceAll("-", "_"), value])) };
    assert.equal(expected.diameter, 4);
    assert.equal(expected.depth, 10);
    assert.deepEqual(expected.placement_offset, [0, 0]);
    await dispatchFeature(h, "hole", expected);
    for (const [key, value] of Object.entries(invalid)) h.get(`hole-${key}`).value = String(value);
    await locallyReject(h, "hole");
  });
}
test("CMD-SO-HOLE-TAP-THREAD-DRILL-POINT-VARIANTS: independent M10 drill and tip fields", async () => {
  const h = feature("hole", { style: "tapped", diameter: 8.5, depth: 8, "thread-designation": "M10x1.5",
    "thread-pitch": 1.5, "thread-length": 8, "drill-tip-angle": 118 });
  const args = { ...holeArgs, style: "tapped", diameter: 8.5, depth: 8, thread_designation: "M10x1.5",
    thread_pitch: 1.5, thread_length: 8, drill_tip_angle: 118 };
  assert.equal(args.thread_standard, "ISO metric coarse v1");
  assert.equal(args.thread_fit_class, "6H");
  await dispatchFeature(h, "hole", args);
  assert.ok(html.includes('id="hole-drill-tip-angle"'));
  const english = h.c.workbenchUI.t("workbench.hole_drill_tip_angle");
  h.c.workbenchUI.setLocale("zh-TW");
  assert.notEqual(h.c.workbenchUI.t("workbench.hole_drill_tip_angle"), english);
  h.c.workbenchUI.setLocale("en");
  for (const angle of [0, 180, "bad"]) {
    h.get("hole-drill-tip-angle").value = String(angle);
    await locallyReject(h, "hole");
  }
  h.get("hole-drill-tip-angle").value = "118";
  h.get("hole-diameter").value = "10.5";
  await locallyReject(h, "hole");
});

const threadPrefix = "CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-HOLE-AND-THREAD-";
function thread(mode = "modeled", length = 6) {
  const h = feature("thread", { designation: "M10x1.5", pitch: 1.5, fit: "6g", mode, length });
  h.get("thread-full-length").checked = false;
  return h;
}
for (const [suffix, mode, length] of [["THREAD", "modeled", 10], ["COSMETIC-THREAD", "cosmetic", 6],
  ["MODELED-THREAD", "modeled", 6], ["FULL-PARTIAL-LENGTH", "modeled", 10]]) {
  test(`${threadPrefix}${suffix}: M10 settings, lengths and invalid pitch/length`, async () => {
    const h = thread(mode, length);
    if (suffix === "FULL-PARTIAL-LENGTH") h.get("thread-full-length").checked = true;
    const expected = { standard: "ISO metric coarse v1", designation: "M10x1.5", pitch: 1.5,
      fit_class: "6g", mode, hand: "right", full_length: suffix === "FULL-PARTIAL-LENGTH", length, offset: 0 };
    await dispatchFeature(h, "thread", expected);
    if (["THREAD", "FULL-PARTIAL-LENGTH"].includes(suffix)) {
      h.get("thread-full-length").checked = false;
      h.get("thread-length").value = "6";
      await dispatchFeature(h, "thread", { ...expected, full_length: false, length: 6 });
    }
    if (suffix === "COSMETIC-THREAD") {
      h.get("thread-length").value = "11";
      await serverReject(h, "thread", { ...expected, length: 11 }, "thread length is outside the selected cylinder");
    } else {
      h.get("thread-pitch").value = "0";
      await locallyReject(h, "thread");
    }
  });
}
test(`${threadPrefix}REPEAT-THREAD: repeated modeled/cosmetic settings and planar target blocked`, async () => {
  for (const mode of ["modeled", "cosmetic"]) {
    const h = thread(mode);
    const previous = { ...threadArgs, mode };
    const settings = plain(h.tools.repeatThreadSettings([{ op: "thread", params: previous }]));
    assert.deepEqual(settings, { ...previous, repeat: true });
    const selection = h.c.current.selection;
    h.c.current.history = [{ op: "thread", params: previous }];
    Object.assign(h.c, { cancelPressPull() {}, cancelFeaturePanels() {}, paintSelection() {},
      renderSelectionReadout() {}, refreshThreadSelectors() {}, async clearFeatureSelection() {} });
    h.c.openThread(true);
    assert.equal(h.c.threadRepeatMode, true);
    h.c.current.active_body_id = "second-cylinder";
    h.c.current.selection = { ...selection, body_id: "second-cylinder" };
    await dispatchFeature(h, "thread", settings);
    h.c.current.face_surfaces[0].kind = "plane";
    await locallyReject(h, "thread");
  }
});

const patternPrefix = "CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-PATTERN-AND-MIRROR-";
for (const [suffix, op, args, invalid] of [
  ["RECTANGULAR-PATTERN", "pattern_rect", { count_u: 3, count_v: 1, spacing_u: 20, spacing_v: 0,
    dir_u: [1, 0, 0], dir_v: [0, 1, 0], result_mode: "separate" }, { count_u: 1.5 }],
  ["CIRCULAR-PATTERN", "pattern_circ", { count: 4, angle_deg: 360, axis_origin: [0, 0, 0],
    axis_dir: [0, 0, 1], result_mode: "separate" }, { axis_dir: [0, 0, 0] }],
  ["MIRROR", "mirror", { point: [0, 0, 0], normal: [1, 0, 0], result_mode: "separate", keep_original: true }, { normal: [0, 0, 0] }],
]) {
  test(`${patternPrefix}${suffix}: exact controller dispatch and degenerate input blocked`, async () => {
    const calls = [];
    const expected = { op, args: plain(args) };
    const controller = patterns.createSolidPatternController(async (op, args) => { calls.push(plain({ op, args })); return { ok: true }; });
    controller.open(op);
    await controller.apply(args);
    assert.deepEqual(calls, [expected]);
    controller.open(op);
    await assert.rejects(controller.apply({ ...args, ...invalid }));
    assert.equal(calls.length, 1);
    assert.equal(controller.operation, op);
  });
}
test(`${patternPrefix}PATTERN-COMPUTE-OPTIMIZED-IDENTICAL-ADJUST: linked seed compute and unsupported modes`, async () => {
  const calls = [];
  const controller = patterns.createSolidPatternController(async (op, args) => { calls.push(plain({ op, args })); return { ok: true }; });
  for (const compute of ["adjust", "identical"]) {
    const args = { seed_hole_id: "to-object-seed", count: 3, spacing: 20, direction: [1, 0, 0], compute };
    const expected = { op: "pattern_feature", args: plain(args) };
    controller.open("pattern_feature");
    await controller.apply(args);
    assert.deepEqual(calls.at(-1), expected);
    for (const invalid of ["unknown"]) {
      controller.open("pattern_feature");
      const before = plain(calls);
      await assert.rejects(controller.apply({ ...args, compute: invalid }), /feature_pattern_invalid_compute/);
      assert.deepEqual(calls, before);
      assert.equal(controller.operation, "pattern_feature");
    }
  }
  const blind = { seed_feature_id: "blind-seed", count: 3, spacing: 20, direction: [1, 0, 0], compute: "optimized" };
  controller.open("pattern_feature");
  await controller.apply(blind);
  assert.deepEqual(calls.at(-1), { op: "pattern_feature", args: blind });
  const h = harness(["apply", "surfaceFailure", "renderModelingFailure"]);
  h.c.clearModelingFailures = () => {};
  h.c.cancelPressPull = () => {};
  h.c.cancelFeaturePanels = () => {};
  h.c.setWorkbenchBusy = (busy) => { h.c.workbenchBusy = busy; };
  h.c.modelingFailures = new Map();
  const message = "Optimized compute requires a fixed-distance termination; instance terminations may differ — use Adjust";
  h.c.post = async (url, body) => {
    h.calls.push({ url, body: plain(body) });
    throw Object.assign(new Error(message), { payload: { ok: false, error: message,
      code: "feature_pattern_rejected", params: { reason_code: "optimized_termination" } } });
  };
  const before = plain(h.c.current);
  const rejected = patterns.createSolidPatternController((op, args) => h.c.apply(op, args));
  rejected.open("pattern_feature");
  const args = { ...blind, seed_feature_id: "to-object-seed" };
  await rejected.apply(args);
  assert.deepEqual(h.calls, [{ url: "/api/session/apply", body: { op: "pattern_feature", args } }]);
  assert.ok(h.get("solid-pattern-error").textContent.includes(message));
  assert.deepEqual(plain(h.c.current), before);
  assert.equal(rejected.operation, "pattern_feature");
});

const selectionPrefix = "CMD-CV-CMDP-CV-CONSTRUCTION-AND-SELECTION-SELECTION-FILTERS-";
for (const [suffix, kind, ids, invalid] of [
  ["MESH-BODIES", "mesh_body", ["closed_cube", "open_patch"], "form-box"],
  ["MESH-FACE-GROUPS", "mesh_face_group", ["closed_cube:mesh_face_group:G_TOP"], "closed_cube:mesh_face_group:G99"],
  ["MESH-FACES", "mesh_face", ["closed_cube:mesh_face:t0"], "closed_cube:mesh_face_group:G_TOP"],
]) {
  test(`${selectionPrefix}${suffix}: single enabled kind, exact pick POST and server rejection rendered`, async () => {
    const h = harness(["filterLabel", "renderFilteredSelection", "renderFilterControls", "pickFiltered"]);
    h.c.filterState = filters.createState({ kinds: ["mesh_body", "mesh_face", "mesh_face_group", "body", "tspline_body"]
      .map((id) => ({ id, labels: { en: id } })), enabled_kinds: [kind] });
    for (const id of ids) {
      const hit = { kind, id, distance: 1, occludes: true };
      assert.equal(filters.resolveHits([{ kind: "body", id: "solid", distance: 2, occludes: true }, hit], h.c.filterState), hit);
      h.c.response = { selection: { kind, id } };
      assert.equal(await h.c.pickFiltered(hit), true);
      assert.deepEqual(h.calls.at(-1), { url: "/api/selection/pick", body: { kind, id } });
    }
    assert.equal(filters.resolveHits([{ kind: "tspline_body", id: "form-box", distance: 0, occludes: false }], h.c.filterState), null);
    const before = plain(h.c.current), selection = plain(h.c.filteredSelection);
    h.c.rejection = "wrong type or missing target";
    assert.equal(await h.c.pickFiltered({ kind, id: invalid }), false);
    assert.deepEqual(h.calls.at(-1).body, { kind, id: invalid });
    assert.deepEqual(plain(h.c.current), before);
    assert.deepEqual(plain(h.c.filteredSelection), selection);
    assert.equal(h.get("filtered-selection-error").textContent,
      "Selection rejected: The entity no longer exists or has the wrong type.");
  });
}

test("CMD-SU-SURFACE-FORM-MESH-MESH-INSERT: six file uploads with explicit units/scale; malformed files defer to server", async () => {
  const h = harness(["renderMeshImportStatus", "setMeshImportStatus", "meshImportReason", "insertMeshFile"]);
  h.get("mesh-units").value = "cm";
  h.get("mesh-scale").value = "2";
  const uploads = [];
  h.c.fetch = async (url, options) => {
    uploads.push({ url, options });
    return { ok: !h.c.rejection, json: async () => h.c.rejection ? { ok: false, error: h.c.rejection } :
      { imported_mesh_id: "new-mesh", mesh_bodies: { "new-mesh": { source_name: options.body.name, triangle_count: 2 } } } };
  };
  for (const extension of ["stl", "obj", "3mf"]) {
    for (const topology of ["open", "nonmanifold"]) {
      const file = mockMeshFile(topology, extension);
      await h.c.insertMeshFile(file);
      const request = uploads.at(-1);
      assert.equal(request.url, `/api/mesh/import?filename=${file.name}&units=cm&scale=2`);
      assert.equal(request.options.method, "POST");
      assert.equal(request.options.headers["Content-Type"], "application/octet-stream");
      assert.equal(request.options.body, file);
      assert.ok(h.get("mesh-import-status").textContent.includes(file.name));
    }
  }
  for (const [reason, file] of [["corrupt syntax", new File(["corrupt syntax"], "invalid.obj")],
    ["face index out of range", mockMeshFile("open", "obj", true)]]) {
    const before = plain(h.c.current);
    h.c.rejection = reason;
    await h.c.insertMeshFile(file);
    assert.deepEqual(plain(h.c.current), before);
    assert.equal(h.get("mesh-import-status").attributes["data-i18n"], "workbench.mesh_import_failed");
    assert.ok(h.get("mesh-import-status").textContent.includes(reason));
    assert.equal(h.c.workbenchBusy, false);
    assert.equal(h.get("mesh-file-input").value, "");
  }
});

for (const [suffix, command, args, invalid] of [
  ["COMBINE-FACE-GROUPS", "mesh_combine_face_groups", { group_ids: ["G_TOP", "G_BOTTOM"], group_id: "G_JOINED" }, { group_ids: ["G_TOP", "G99"] }],
  ["CREATE-FACE-GROUP", "mesh_create_face_group", { triangle_ids: ["t0", "t10"], group_id: "G_USER" }, { triangle_ids: ["t99"] }],
]) {
  test(`CMD-SU-CMDP-SU-SURFACE-FORM-MESH-MESH-PREPARATION-${suffix}: exact panel POST and server rejection`, async () => {
    const h = harness(["selectedMeshBody", "meshInputError", "readMeshOperationParams", "applyMeshOperation",
      "renderMeshOperationStatus", "setMeshOperationStatus"]);
    vm.runInContext(html.match(/    const meshToolCommands = \{[^]*?\n    \};/)[0], h.c);
    h.c.current.selection = { kind: "mesh_body", id: "cube" };
    h.c.current.mesh_bodies.cube = { id: "cube" };
    h.get("mesh-command").value = command;
    function set(args) {
      for (const [key, value] of Object.entries(args)) {
        const input = h.get(`mesh-param-${key}`);
        input.value = Array.isArray(value) ? value.join(",") : value;
        input.multiple = key === "group_ids";
        input.selectedOptions = Array.isArray(value) ? value.map((value) => ({ value })) : [];
      }
    }
    set(args);
    await h.c.applyMeshOperation({ preventDefault() {} });
    assert.deepEqual(h.calls.at(-1), { url: "/api/mesh/operation", body: { command, params: { target_mesh_id: "cube", ...args } } });
    const before = plain(h.c.current);
    set({ ...args, ...invalid });
    h.c.rejection = "unknown mesh member";
    // Operation errors include the unchanged document payload in the real API.
    h.c.post = async (url, body) => {
      h.calls.push({ url, body: plain(body) });
      throw Object.assign(new Error(h.c.rejection), { payload: before });
    };
    await h.c.applyMeshOperation({ preventDefault() {} });
    assert.deepEqual(h.calls.at(-1).body, { command, params: { target_mesh_id: "cube", ...args, ...invalid } });
    assert.deepEqual(plain(h.c.current), before);
    assert.ok(h.get("mesh-operation-status").textContent.includes("unknown mesh member"));
    assert.equal(h.c.workbenchBusy, false);
  });
}
