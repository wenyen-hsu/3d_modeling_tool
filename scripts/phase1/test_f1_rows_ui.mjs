// Browser acceptance for the F1 ledger rows: each subtest drives the workbench controls for one row,
// checks the product result, then drives the row's invalid case and proves the active document
// signature and saved bytes are unchanged.
import { spawn } from "node:child_process";
import { createRequire } from "node:module";
import { mkdirSync, mkdtempSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import assert from "node:assert/strict";

const require = createRequire(import.meta.url);
const root = dirname(fileURLToPath(import.meta.url));
const SK = "CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_";
const SEL = "CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_";
const py = (value) => "__import__('json').loads(" + JSON.stringify(JSON.stringify(value)) + ")";
const sketch = (points, lines = {}, circles = {}, splines = {}, fixes = [], extra = "") =>
  "h.sketch(" + [points, lines, circles, splines].map(py).join(", ") + ")\nh.fix(*" + py(fixes) + ")\n" + extra;

const SKETCH3D = [
  ["3D_SKETCH_MODE_3D_SKETCH_LINE", { kind: "line", start: [0, 0, 0], end: [10, 0, 5] }, { kind: "line", start: [0, 0, 0], end: [0, 0, 0] }],
  ["3D_SKETCH_MODE_3D_SKETCH_ARC", { kind: "arc", center: [0, 0, 0], radius: 5, normal: [0, 0, 1], start: [5, 0, 0], end: [0, 5, 0] }, { kind: "arc", center: [0, 0, 0], radius: 5, normal: [0, 0, 1], start: [5, 0, 0], end: [5, 0, 0] }],
  ["3D_SKETCH_MODE_3D_SKETCH_SPLINE", { kind: "spline", points: [[0, 0, 0], [5, 0, 5], [10, 5, 10]] }, { kind: "spline", points: [[0, 0, 0], [0, 0, 0]] }],
  ["3D_SKETCH_MODE_3D_SKETCH_RECTANGLE", { kind: "rectangle", origin: [0, 0, 0], u: [10, 0, 5], v: [0, 10, 0] }, { kind: "rectangle", origin: [0, 0, 0], u: [10, 0, 5], v: [20, 0, 10] }],
  ["3D_SKETCH_MODE_3D_SKETCH_CIRCLE", { kind: "circle", center: [0, 0, 0], radius: 5, normal: [1, 0, 0] }, { kind: "circle", center: [0, 0, 0], radius: 0, normal: [1, 0, 0] }],
  ["3D_SKETCH_MODE_3D_SKETCH_ELLIPSE", { kind: "ellipse", center: [0, 0, 0], major: [0, 10, 0], minor: [0, 0, 5] }, { kind: "ellipse", center: [0, 0, 0], major: [0, 10, 0], minor: [0, 5, 0] }],
  ["3D_SKETCH_MODE_3D_SKETCH_POINT", { kind: "point", point: [2, 3, 4] }, { kind: "point", point: [2, 3, NaN] }],
  ["3D_SKETCH_MODE_3D_SKETCH_TEXT", { kind: "text", text: "F1", anchor: [0, 0, 5], normal: [0, 0, 1], height: 4 }, { kind: "text", text: "", anchor: [0, 0, 5], normal: [0, 0, 1], height: 4 }],
  ["3D_SKETCH_MODE_3D_SKETCH_CONIC_CURVE", { kind: "conic", start: [0, 0, 0], shoulder: [5, 5, 5], end: [10, 0, 10], rho: 0.5 }, { kind: "conic", start: [0, 0, 0], shoulder: [5, 5, 5], end: [10, 0, 10], rho: 1 }],
];

const INCLUDE = "h.session.apply('extrude', {'size_xy': [2, 2], 'direction': [1, 0, 1], 'distance': 10 * 2 ** 0.5})\n"
  + "h.session.apply('translate', {'offset': [1, 1, 0]})\nimport math\n"
  + "out['edge'] = next(f['id'] for f in h.session.payload()['edge_frames'] if math.dist(f['start'], (0, 0, 0)) < 1e-6 and math.dist(f['end'], (10, 0, 10)) < 1e-6)\n";
const CYLINDER = "h.session.apply('cylinder', {'origin': [0, 0, 0], 'radius': 5, 'height': 10})\n"
  + "out['face'] = next(f['id'] for f in h.session.payload()['face_frames'] if 0 < f['centroid'][2] < 10)\n";
const BEZ = (ids) => ({ points: ids, closed: false, kind: "bezier" });

// [row suffix, setup, constraint kind, entity ids, extra controls, product check(sketch), invalid {kind, ids}]
const CONSTRAINTS = [
  ["SKETCH_DIMENSION_DRIVING_DIMENSION", sketch({ A: [0, 0], B: [10, 0] }, { L: ["A", "B"] }, {}, {}, ["A"], "h.constrain('horizontal', a='L')"),
    "distance", "L", { value: "12" }, (s) => near(dist(s.points.A, s.points.B), 12), { kind: "distance", ids: "L", value: "-1" }],
  ["SKETCH_DIMENSION_DRIVEN_DIMENSION", sketch({ A: [0, 0], B: [10, 0] }, { L: ["A", "B"] }, {}, {}, ["A", "B"]),
    "distance", "L", { driven: true }, (s) => { const c = s.constraints.find((r) => r.driven); assert.ok(c); near(c.value, 10); near(dist(s.points.B, [10, 0]), 0); },
    { kind: "distance", ids: "A", driven: true }],
  ["SKETCH_CONSTRAINTS_HORIZONTAL_VERTICAL", sketch({ A: [0, 0], B: [10, 3] }, { H: ["A", "B"] }, { C: ["A", 2] }, {}, ["A"]),
    "horizontal", "H", {}, (s) => near(s.points.B[1], 0), { kind: "horizontal", ids: "C" }],
  ["SKETCH_CONSTRAINTS_COINCIDENT", sketch({ Q: [7, 9], P: [2, 3], R: [0, 0] }, { L: ["R", "P"] }, {}, {}, ["Q"]),
    "coincident", "P Q", {}, (s) => near(dist(s.points.P, [7, 9]), 0), { kind: "coincident", ids: "P NOPE" }],
  ["SKETCH_CONSTRAINTS_TANGENT", sketch({ A: [-20, 6], B: [20, 6], O: [0, 0] }, { L: ["A", "B"] }, { C: ["O", 5] }, {}, ["A", "B"], "h.constrain('radius', a='C', value=5)"),
    "tangent", "L C", {}, (s) => near(Math.abs(6 - s.points.O[1]), 5), { kind: "tangent", ids: "L A" }],
  ["SKETCH_CONSTRAINTS_EQUAL", sketch({ A: [0, 0], B: [10, 0], C: [0, 5], D: [15, 5] }, { L1: ["A", "B"], L2: ["C", "D"] }, {}, {}, ["A", "B"]),
    "equal", "L1 L2", {}, (s) => near(dist(s.points.C, s.points.D), 10), { kind: "equal", ids: "C L1" }],
  ["SKETCH_CONSTRAINTS_PARALLEL", sketch({ A: [0, 0], B: [10, 0], C: [0, 5], D: [4, 8] }, { LA: ["A", "B"], LB: ["C", "D"] }, {}, {}, ["A", "B", "C"]),
    "parallel", "LA LB", {}, (s) => near(s.points.D[1], 5), { kind: "parallel", ids: "LA C" }],
  ["SKETCH_CONSTRAINTS_PERPENDICULAR", sketch({ A: [0, 0], B: [10, 0], C: [0, 5], D: [4, 8] }, { LA: ["A", "B"], LB: ["C", "D"] }, {}, {}, ["A", "B", "C"]),
    "perpendicular", "LA LB", {}, (s) => near(s.points.D[0], 0), { kind: "perpendicular", ids: "LA A" }],
  ["SKETCH_CONSTRAINTS_FIX_UNFIX", sketch({ A: [1, 2], B: [11, 2] }, { L: ["A", "B"] }),
    "fix", "L", {}, (s) => assert.ok(s.constraints.some((c) => c.kind === "fix" && c.a === "L")), { kind: "fix", ids: "deleted" }],
  ["SKETCH_CONSTRAINTS_MIDPOINT", sketch({ A: [0, 0], B: [10, 10], M: [7, 5], O: [20, 0] }, { L: ["A", "B"] }, { K: ["O", 2] }, {}, ["A", "B"]),
    "midpoint", "M L", {}, (s) => near(dist(s.points.M, [5, 5]), 0), { kind: "midpoint", ids: "K L" }],
  ["SKETCH_CONSTRAINTS_CONCENTRIC", sketch({ O1: [0, 0], O2: [3, 4], A: [20, 0], B: [30, 0], P: [40, 4] }, { L: ["A", "B"] }, { K1: ["O1", 5], K2: ["O2", 2] }, {}, ["O1"]),
    "concentric", "K1 K2", {}, (s) => near(dist(s.points.O2, [0, 0]), 0), { kind: "concentric", ids: "L P" }],
  ["SKETCH_CONSTRAINTS_COLLINEAR", sketch({ A0: [0, 0], A1: [10, 0], B0: [3, 4], B1: [8, 4] }, { A: ["A0", "A1"], B: ["B0", "B1"] }, {}, {}, ["A"]),
    "collinear", "A B", {}, (s) => { near(s.points.B0[1], 0); near(s.points.B1[1], 0); }, { kind: "collinear", ids: "A NOPE" }],
  ["SKETCH_CONSTRAINTS_SYMMETRY", sketch({ P: [-4, 3], Q: [7, 5], X0: [1, -10], X1: [1, 10] }, { AX: ["X0", "X1"] }, {}, {}, ["P", "AX"]),
    "symmetry", "P Q", { axis: "AX" }, (s) => near(dist(s.points.Q, [6, 3]), 0), { kind: "symmetry", ids: "P Q", axis: "NOPE" }],
  ["SKETCH_CONSTRAINTS_CURVATURE", sketch({ a0: [0, 0], a1: [3, 0], a2: [6, 1], a3: [9, 3], b0: [9, 3], b1: [12, 5], b2: [16, 5], b3: [20, 4] }, {}, {},
    { S1: BEZ(["a0", "a1", "a2", "a3"]), S2: BEZ(["b0", "b1", "b2", "b3"]) }, [], "h.constrain('coincident', a='a3', b='b0')"),
    "curvature", "S1 S2", { endpoint: "end", other: "start" }, (s) => assert.ok(s.constraints.some((c) => c.kind === "curvature")), { kind: "curvature", ids: "S1 NOPE", endpoint: "end", other: "start" }],
];

const SELECTION = [
  ["BODIES", "body", "body", "BODY_A", "body_face", "face_top"],
  ["BODY_EDGES", "body_edge", "body_edge", "edge_e1", "sketch_curve", "S1"],
  ["BODY_FACES", "body_face", "body_face", "face_top", "work_geometry", "planes:W1"],
  ["BODY_VERTICES", "body_vertex", "body_vertex", "vertex_v1", "body", "BODY_A"],
  ["DIMENSIONS", "dimension", "dimension", "DIM_D1", "sketch_curve", "S1"],
  ["FEATURES", "feature", "feature", "FEATURE_EXTRUDE_1", "body_face", "face_top"],
  ["SKETCH_CURVES", "sketch_curve", "sketch_curve", "S1", "body", "BODY_A"],
  ["SKETCH_GEOMETRY_CONSTRAINT", "sketch_constraint", "sketch_constraint", "CONSTRAINT_COINCIDENT_1", "sketch_point", "P1"],
  ["SKETCH_POINTS", "sketch_point", "sketch_point", "P1", "sketch_constraint", "CONSTRAINT_COINCIDENT_1"],
  ["SKETCH_PROFILES", "sketch_profile", "sketch_profile", "profile_p1", "sketch_profile", "S1"],
  ["TEXT_SELECTION", "text", "text", "TEXT_T1", "text", "DIM_D1"],
  ["WORK_GEOMETRY", "work_geometry", "work_geometry", "planes:W1", "body_face", "face_top"],
];

const TOL = 1e-6;
const dist = (a, b) => Math.hypot(...a.map((v, i) => v - b[i]));
const near = (actual, expected) => assert.ok(Math.abs(actual - expected) <= TOL, actual + " != " + expected);

test("browser: F1 ledger rows through workbench controls", { timeout: 900000 }, async (t) => {
  const { chromium } = require("playwright");
  const evidence = process.env.EVIDENCE_DIR || join(homedir(), "evidence");
  mkdirSync(evidence, { recursive: true });
  const isolated = mkdtempSync(join(evidence, "f1-ui-home-"));
  mkdirSync(join(isolated, "config"));
  const server = spawn(process.env.PYTHON || "python3", ["-u", join(root, "f1_ui_server.py")], {
    cwd: resolve(root, "../.."), env: { ...process.env, HOME: isolated, XDG_CONFIG_HOME: join(isolated, "config") }, stdio: ["ignore", "pipe", "pipe"],
  });
  let log = "";
  server.stdout.on("data", (d) => { log += d; });
  server.stderr.on("data", (d) => { log += d; });
  t.after(() => server.kill("SIGTERM"));
  const port = await new Promise((ok, fail) => {
    const timer = setTimeout(() => fail(new Error("startup timeout: " + log)), 60000);
    server.once("exit", (code) => fail(new Error("server exited " + code + ": " + log)));
    server.stdout.on("data", () => { const m = /READY (\d+)/.exec(log); if (m) { clearTimeout(timer); ok(Number(m[1])); } });
  });
  const browser = await chromium.launch({ headless: true, ...(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {}), args: ["--no-sandbox", "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"] });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 } });
  page.setDefaultTimeout(15000);
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const threeRoot = resolve(dirname(require.resolve("three")), "..");
  await page.route("https://cdn.jsdelivr.net/npm/three@0.170.0/**", (route) => route.fulfill({
    body: readFileSync(join(threeRoot, route.request().url().split("three@0.170.0/")[1])), contentType: "application/javascript", headers: { "access-control-allow-origin": "*" } }));
  const base = "http://127.0.0.1:" + port;
  const ready = () => page.waitForFunction(() => !document.getElementById("status-text").textContent.includes("Loading"));
  await page.goto(base); await page.waitForSelector("#view canvas"); await ready();

  async function setup(code) {
    const response = await page.request.post(base + "/__f1/exec", { data: { code } });
    const body = await response.json();
    assert.equal(response.status(), 200, JSON.stringify(body));
    await page.reload(); await page.waitForSelector("#view canvas"); await ready();
    return body;
  }
  const state = async (save) => (await page.request.post(base + "/__f1/state", { data: { save } })).json();
  const session = async () => (await page.request.get(base + "/api/session")).json();
  // `readout` names the control that shows a rejection the UI makes before sending any request.
  async function press(selector, path, readout = null) {
    let sent = false;
    const watch = (request) => { if (request.url().endsWith(path) && request.method() === "POST") sent = true; };
    page.on("request", watch);
    const response = page.waitForResponse((r) => r.url().endsWith(path) && r.request().method() === "POST", { timeout: 0 });
    await page.locator(selector).scrollIntoViewIfNeeded();
    await page.click(selector);
    try {
      let r = response;
      if (readout) {
        const quiet = new Promise((resolve) => setTimeout(() => resolve(null), 3000));
        r = await Promise.race([response, quiet]);
        if (r === null && !sent) {
          response.catch(() => {});
          const message = (await page.locator(readout).textContent()).trim();
          assert.ok(message, "client-side rejection must be shown in " + readout);
          return { status: 0, body: { ok: false, error: message } };
        }
        if (r === null) r = await response;
      } else r = await response;
      let body = {}; try { body = await r.json(); } catch (_) { /* non-JSON error */ }
      return { status: r.status(), body };
    } finally { page.off("request", watch); }
  }
  const accepted = (r) => assert.ok(r.status < 400 && r.body.ok !== false, JSON.stringify(r));
  async function rejectsUnchanged(drive) {
    const before = await state(true);
    const r = await drive();
    assert.ok(r.status >= 400 || r.body.ok === false, "invalid case accepted: " + JSON.stringify(r).slice(0, 300));
    const after = await state(false);
    assert.deepEqual(after.signature, before.signature);
    assert.equal(after.saved, before.saved);
  }
  async function fill3d(entity) {
    await page.selectOption("#sk3d-kind", entity.kind);
    for (const [field, value] of Object.entries(entity)) {
      if (field === "kind") continue;
      const text = field === "points" ? value.map((p) => p.join(", ")).join("; ") : Array.isArray(value) ? value.join(", ") : String(value);
      const input = page.locator("#sk3d-" + field.replace("_", "-"));
      if (!(await input.isVisible())) continue; // the control set for this kind does not send the field
      if (await input.evaluate((el) => el.tagName === "SELECT")) await input.selectOption(text); else await input.fill(text);
    }
    return press("#sk3d-add", "/api/sketch3d");
  }
  const entities3d = async () => ((await session()).sketch3d || {}).entities || [];

  for (const [suffix, valid, invalid] of SKETCH3D) {
    await t.test(SK + suffix, async () => {
      await setup("");
      accepted(await fill3d(valid));
      const list = await entities3d();
      assert.equal(list.length, 1); assert.equal(list[0].kind, valid.kind);
      await rejectsUnchanged(() => fill3d(invalid));
    });
  }
  await t.test(SK + "PROJECT_INCLUDE_INTERSECT_INCLUDE_3D_GEOMETRY", async () => {
    const { edge } = await setup(INCLUDE);
    accepted(await fill3d({ kind: "include", edge_id: edge }));
    const [e] = await entities3d();
    assert.equal(e.reference, true); near(e.length, 10 * Math.SQRT2);
    await rejectsUnchanged(() => fill3d({ kind: "include", edge_id: 0, element: "face" }));
  });
  await t.test(SK + "PROJECT_INCLUDE_INTERSECT_INTERSECTION_CURVE", async () => {
    const { face } = await setup(CYLINDER);
    accepted(await fill3d({ kind: "intersection", plane_origin: [3, 0, 0], plane_normal: [1, 0, 0], face_id: face }));
    const [e] = await entities3d();
    assert.equal(e.metrics.count, 2); e.metrics.lengths.forEach((l) => near(l, 10));
    await rejectsUnchanged(() => fill3d({ kind: "intersection", plane_origin: [6, 0, 0], plane_normal: [1, 0, 0], face_id: face }));
  });

  async function constrainUI(kind, ids, extra) {
    await page.selectOption("#sketch-constraint-kind", kind);
    await page.fill("#sketch-entity-ids", ids);
    if (extra.value !== undefined) await page.fill("#sketch-dimension-value", extra.value);
    if (kind === "distance") await page.setChecked("#sketch-dimension-driven", !!extra.driven);
    if (extra.axis) await page.locator("#sketch-axis-line").evaluate((el, v) => { if (el.tagName === "SELECT" && ![...el.options].some((o) => o.value === v)) el.add(new Option(v, v)); el.value = v; }, extra.axis);
    for (const [selector, value] of [["#sketch-endpoint", extra.endpoint], ["#sketch-other-endpoint", extra.other]]) {
      if (value && await page.locator(selector).isVisible()) await page.selectOption(selector, value);
    }
    return press("#sketch-apply-constraint", "/api/sketch");
  }
  for (const [suffix, code, kind, ids, extra, check, invalid] of CONSTRAINTS) {
    await t.test(SK + suffix, async () => {
      await setup(code);
      accepted(await constrainUI(kind, ids, extra));
      check((await session()).sketch);
      await rejectsUnchanged(() => constrainUI(invalid.kind, invalid.ids, invalid));
    });
  }

  async function enableKind(kind, through = false) {
    await page.evaluate(() => { const menu = document.getElementById("selection-filters-menu"); if (!menu.matches(":popover-open")) menu.showPopover(); });
    while (await page.locator("#selection-kind-options input:checked").count()) {
      await page.locator("#selection-kind-options input:checked").first().evaluate((el) => el.click());
      await page.waitForFunction(() => !document.querySelector("#selection-kind-options input:disabled"));
    }
    await page.locator("#selection-kind-options input[value='" + kind + "']").evaluate((el) => el.click());
    await page.waitForFunction((k) => !document.querySelector("#selection-kind-options input:disabled") && document.querySelector("#selection-kind-options input[value='" + k + "']").checked, kind);
    if (through) await page.locator("#selection-through").evaluate((el) => { if (!el.checked) el.click(); });
    await page.evaluate(() => document.getElementById("selection-filters-menu").hidePopover());
    const filters = (await (await page.request.get(base + "/api/selection/filters")).json());
    assert.deepEqual(filters.enabled_kinds, [kind]);
  }
  const pickInPage = (payload) => page.evaluate(async (body) => {
    const r = await fetch("/api/selection/pick", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
    return { status: r.status, body: await r.json().catch(() => ({})) };
  }, payload);
  const fixtureIds = "viewer.SESSION = selection_fixture(BACKUP)\nimport selection_filters as filters\n"
    + "mesh = viewer.SESSION.dag.body_meshes['BODY_A']\ntop = next(f for f in mesh['face_frames'] if f['normal'][2] > 0.99)\n"
    + "vertex = next(v for v in filters.body_vertices(mesh) if v['xyz'] == [0, 0, 0])\n"
    + "out.update(face_top=f\"BODY_A:body_face:{top['id']}\", edge_e1=f\"BODY_A:body_edge:{mesh['edge_frames'][0]['id']}\", "
    + "vertex_v1=f\"BODY_A:{vertex['id']}\", profile_p1=viewer.SESSION.payload()['sketch']['profiles'][0]['id'])\n";
  for (const [suffix, kind, pickKind, pickId, badKind, badId] of SELECTION) {
    await t.test(SEL + suffix, async () => {
      const fx = await setup(fixtureIds);
      const id = (v) => fx[v] ?? v;
      await enableKind(kind);
      const hit = await pickInPage({ kind: pickKind, id: id(pickId) });
      assert.equal(hit.status, 200, JSON.stringify(hit));
      assert.deepEqual([hit.body.selection.kind, hit.body.selection.id], [pickKind, id(pickId)]);
      await rejectsUnchanged(() => pickInPage({ kind: badKind, id: id(badId) }));
    });
  }
  await t.test(SEL + "SELECT_THROUGH", async () => {
    await setup(fixtureIds);
    await enableKind("body", true);
    const hit = await pickInPage({ ray: { origin: [45, 5, 30], direction: [0, 0, -1] } });
    assert.equal(hit.status, 200, JSON.stringify(hit));
    assert.ok(hit.body.selection.id, JSON.stringify(hit.body));
    await rejectsUnchanged(() => pickInPage({ ray: { origin: [100, 100, 30], direction: [0, 0, -1] } }));
  });

  await t.test("CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_SOLID_MODIFY_COMBINE_JOIN_CUT_INTERSECT", async () => {
    for (const [operation, volume] of [["union", 1500], ["difference", 500], ["intersection", 500]]) {
      for (const keep of [false, true]) {
        const { a, b } = await setup("out['a'], out['b'] = h.boxes()\n");
        await page.click("#open-combine-panel");
        await page.selectOption("#combine-operation", operation);
        await page.selectOption("#combine-target", a);
        await page.check("#combine-tools input[value='" + b + "']");
        await page.setChecked("#combine-keep-tools", keep);
        accepted(await press("#combine-apply", "/api/session/apply"));
        const { signature } = await state(false);
        near(signature.bodies[a][0], volume);
        assert.equal(b in signature.bodies, keep);
      }
    }
    const { a } = await setup("out['a'], out['b'] = h.boxes()\n");
    await page.click("#open-combine-panel");
    await page.selectOption("#combine-target", a);
    for (const box of await page.locator("#combine-tools input:checked").all()) await box.uncheck();
    await rejectsUnchanged(async () => {
      let sent = false;
      const watch = (request) => { if (request.url().endsWith("/api/session/apply")) sent = true; };
      page.on("request", watch);
      assert.equal(await page.locator("#combine-apply").isDisabled(), true, "combine without tools must be blocked");
      await page.locator("#combine-apply").evaluate((el) => el.click());
      await page.waitForTimeout(1000);
      page.off("request", watch);
      assert.equal(sent, false, "disabled combine must not send a request");
      return { status: 0, body: { ok: false, error: "combine-apply disabled without tool bodies" } };
    });
  });

  const PNG = "open(HOME / 'canvas.png', 'wb').write(rows.image_png())\n";
  async function insertCanvas(scale, readout = null, image = true) {
    await page.setInputFiles("#canvas-file", image ? join(isolated, "canvas.png") : []);
    await page.fill("#canvas-scale", scale);
    return press("#canvas-submit", "/api/insert/canvas", readout);
  }
  await t.test("CMD_CV_INSERT_CANVAS", async () => {
    await setup(PNG);
    const bodies = (await state(false)).signature.bodies;
    accepted(await insertCanvas("0.1"));
    const [canvas] = (await session()).canvases;
    assert.deepEqual([canvas.width_px, canvas.height_px, canvas.scale_mm_per_px], [1000, 500, 0.1]);
    assert.deepEqual((await state(false)).signature.bodies, bodies);
    await rejectsUnchanged(() => insertCanvas("0.1", "#canvas-result", false));
  });
  async function calibrate(p1, p2, distance) {
    await page.fill("#calibrate-p1", p1); await page.fill("#calibrate-p2", p2); await page.fill("#calibrate-distance", distance);
    return press("#calibrate-submit", "/api/canvas/calibrate");
  }
  await t.test("CMD_CV_CALIBRATE_CANVAS", async () => {
    await setup(PNG + "h.session.insert_canvas(rows.image_png(), scale_mm_per_px=0.1)\n");
    const [first] = (await session()).canvases;
    await page.selectOption("#calibrate-canvas", first.id);
    accepted(await calibrate("100, 100", "500, 100", "20"));
    near((await session()).canvases[0].scale_mm_per_px, 0.05);
    await rejectsUnchanged(() => calibrate("100, 100", "100, 100", "20"));
  });
  assert.deepEqual(errors, []);
});
