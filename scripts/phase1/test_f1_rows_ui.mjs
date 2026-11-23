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
import ViewDisplay from "./static/view-display.js";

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
    { kind: "distance", ids: "L", value: "12", editDriven: true, error: /driven dimension is a read-only measurement and cannot move geometry/ }],
  ["SKETCH_CONSTRAINTS_HORIZONTAL_VERTICAL", sketch({ A: [0, 0], B: [10, 3] }, { H: ["A", "B"] }, { C: ["A", 2] }, {}, ["A"]),
    "horizontal", "H", {}, (s) => near(s.points.B[1], 0), { kind: "horizontal", ids: "C" }],
  ["SKETCH_CONSTRAINTS_COINCIDENT", sketch({ Q: [7, 9], P: [2, 3], R: [0, 0] }, { L: ["R", "P"] }, {}, {}, ["Q"]),
    "coincident", "P Q", {}, (s) => near(dist(s.points.P, [7, 9]), 0),
    { setup: sketch({ Q: [7, 9], P: [2, 3], R: [0, 0] }, { L: ["R", "P"] }, {}, {}, ["Q"],
      "h.session.apply('box', {'origin': [0, 0, 0], 'length': 10, 'width': 10, 'height': 10})\nout['faces'] = ' '.join('face:%s' % f['id'] for f in h.session.payload()['face_frames'][:2])\n"),
      kind: "coincident", ids: (fx) => fx.faces, error: /coincident supports point-point, point-line, or point-circle/ }],
  ["SKETCH_CONSTRAINTS_TANGENT", sketch({ A: [-20, 6], B: [20, 6], O: [0, 0] }, { L: ["A", "B"] }, { C: ["O", 5] }, {}, ["A", "B"], "h.constrain('radius', a='C', value=5)"),
    "tangent", "L C", {}, (s) => near(Math.abs(6 - s.points.O[1]), 5),
    { setup: sketch({ A: [-20, 6], B: [20, 6], O: [0, 0] }, { L: ["A", "B"] }, { C: ["O", 5] }, {}, ["A", "B", "O"], "h.constrain('radius', a='C', value=5)"),
      kind: "tangent", ids: "L C", error: /^Unsatisfied constraints: c1, c2, c3, c4, c5$/ }],
  ["SKETCH_CONSTRAINTS_EQUAL", sketch({ A: [0, 0], B: [10, 0], C: [0, 5], D: [15, 5] }, { L1: ["A", "B"], L2: ["C", "D"] }, {}, {}, ["A", "B"]),
    "equal", "L1 L2", {}, (s) => near(dist(s.points.C, s.points.D), 10), { kind: "equal", ids: "C L1" }],
  ["SKETCH_CONSTRAINTS_PARALLEL", sketch({ A: [0, 0], B: [10, 0], C: [0, 5], D: [4, 8], O: [20, 20] }, { LA: ["A", "B"], LB: ["C", "D"] }, { K: ["O", 2] }, {}, [],
    "h.constrain('distance', a='LA', value=10)\nh.constrain('distance', a='LB', value=5)"),
    "parallel", "LA LB", {}, (s) => {
      const [a, b, c, d] = ["A", "B", "C", "D"].map((k) => s.points[k]); const la = dist(a, b), lb = dist(c, d);
      near(la, 10); near(lb, 5); assert.ok(Math.abs(((b[0] - a[0]) * (d[1] - c[1]) - (b[1] - a[1]) * (d[0] - c[0])) / (la * lb)) <= 1e-6);
    }, { kind: "parallel", ids: "LA K", error: /^parallel requires line references; 'K' is a circle$/ }],
  ["SKETCH_CONSTRAINTS_PERPENDICULAR", sketch({ A: [0, 0], B: [10, 0], C: [0, 5], D: [4, 8], O: [20, 20], Q: [30, 20] }, { LA: ["A", "B"], LB: ["C", "D"] }, { K1: ["O", 2], K2: ["Q", 3] }, {}, ["A", "B", "C"]),
    "perpendicular", "LA LB", {}, (s) => {
      const [a, b, c, d] = ["A", "B", "C", "D"].map((k) => s.points[k]);
      near(s.points.D[0], 0); assert.ok(Math.abs(((b[0] - a[0]) * (d[0] - c[0]) + (b[1] - a[1]) * (d[1] - c[1])) / (dist(a, b) * dist(c, d))) <= 1e-6);
    }, { kind: "perpendicular", ids: "K1 K2", error: /^perpendicular requires line references; 'K1' is a circle$/ }],
  ["SKETCH_CONSTRAINTS_FIX_UNFIX", sketch({ A: [1, 2], B: [11, 2] }, { L: ["A", "B"] }),
    "fix", "L", {}, (s) => assert.ok(s.constraints.some((c) => c.kind === "fix" && c.a === "L")),
    { setup: sketch({ A: [1, 2], B: [11, 2], G0: [20, 0], G1: [25, 0] }, { L: ["A", "B"], G: ["G0", "G1"] }), remove: ["G"],
      kind: "fix", ids: "G", error: /^fix needs a point, line, circle, or spline; got 'G'$/ }],
  ["SKETCH_CONSTRAINTS_MIDPOINT", sketch({ A: [0, 0], B: [10, 10], M: [7, 5], O: [20, 0] }, { L: ["A", "B"] }, { K: ["O", 2] }, {}, ["A", "B"]),
    "midpoint", "M L", {}, (s) => near(dist(s.points.M, [5, 5]), 0), { kind: "midpoint", ids: "K L" }],
  ["SKETCH_CONSTRAINTS_CONCENTRIC", sketch({ O1: [0, 0], O2: [3, 4], A: [20, 0], B: [30, 0], P: [40, 4] }, { L: ["A", "B"] }, { K1: ["O1", 5], K2: ["O2", 2] }, {}, ["O1"]),
    "concentric", "K1 K2", {}, (s) => near(dist(s.points.O2, [0, 0]), 0), { kind: "concentric", ids: "L P" }],
  ["SKETCH_CONSTRAINTS_COLLINEAR", sketch({ A0: [0, 0], A1: [10, 0], B0: [3, 4], B1: [8, 4], O: [20, 20] }, { A: ["A0", "A1"], B: ["B0", "B1"] }, { K: ["O", 2] }, {}, ["A"],
    "h.constrain('distance', a='B', value=5)\nh.session.sketch_action('text_frame', {'text': 'T', 'frame': [[30, 6], [40, 12]], 'height': 2})\nout['text'] = next(iter(h.session.dag.current_sketch()['texts']))\n"),
    "collinear", "A B", {}, (s) => {
      for (const k of ["A0", "A1", "B0", "B1"]) near(s.points[k][1], 0);
      near(dist(s.points.A0, s.points.A1), 10); near(dist(s.points.B0, s.points.B1), 5);
    }, { kind: "collinear", ids: (fx) => "K " + fx.text, error: /^collinear requires line references; 'K' is a circle$/ }],
  ["SKETCH_CONSTRAINTS_SYMMETRY", sketch({ P: [-4, 3], Q: [7, 5], X0: [1, -10], X1: [1, 10] }, { AX: ["X0", "X1"] }, {}, {}, ["P", "AX"]),
    "symmetry", "P Q", { axis: "AX" }, (s) => near(dist(s.points.Q, [6, 3]), 0),
    // A zero-length line cannot be stored in a sketch, so the axis is collapsed to zero length through the UI.
    { setup: sketch({ P: [-4, 3], Q: [7, 5], X0: [1, -10], X1: [1, 10] }, { AX: ["X0", "X1"] }, {}, {}, ["P"], "h.constrain('symmetry', a='P', b='Q', line='AX')"),
      kind: "coincident", ids: "X0 X1", error: /^Unsatisfied constraints: c2, c3$/ }],
  ["SKETCH_CONSTRAINTS_CURVATURE", sketch({ a0: [0, 0], a1: [3, 0], a2: [6, 1], a3: [9, 3], b0: [9, 3], b1: [12, 5], b2: [16, 5], b3: [20, 4], m0: [0, 10], m1: [10, 10], m2: [0, 20], m3: [10, 20] },
    { LA: ["m0", "m1"], LB: ["m2", "m3"] }, {},
    { S1: BEZ(["a0", "a1", "a2", "a3"]), S2: BEZ(["b0", "b1", "b2", "b3"]) }, [], "h.constrain('coincident', a='a3', b='b0')"),
    "curvature", "S1 S2", { endpoint: "end", other: "start" }, (s) => assert.ok(s.constraints.some((c) => c.kind === "curvature")), { kind: "curvature", ids: "LA LB", endpoint: "end", other: "start", error: /^curvature requires spline references; 'LA' is a line$/ }],
];

// Viewport clicks: [row suffix, enabled kind, click target, expected selection, invalid click target, entity the filter must not return].
// `hit` = a pixel whose product hit list resolves to that entity; `raw` = a pixel where that entity is rendered and visible
// (or its anchor xyz when the filter hides it); `timeline` = the history row.
const SELECTION = [
  ["BODIES", "body", { hit: ["body", "BODY_A"], via: ["body_face", "face_top"] }, ["body", "BODY_A"], { raw: ["body_face", "face_top"], expect: { selection: ["body", "BODY_A"] } }, ["body_face", "face_top"]],
  ["BODY_EDGES", "body_edge", { hit: ["body_edge", "edge_e1"] }, ["body_edge", "edge_e1"], { raw: ["sketch_curve", "S1"], expect: { error: "no_hit" } }, ["sketch_curve", "S1"]],
  ["BODY_FACES", "body_face", { hit: ["body_face", "face_top"] }, ["body_face", "face_top"], { raw: ["work_geometry", "planes:W1"], expect: { error: "no_hit" } }, ["work_geometry", "planes:W1"]],
  ["BODY_VERTICES", "body_vertex", { hit: ["body_vertex", "vertex_v1"] }, ["body_vertex", "vertex_v1"], { raw: ["body", "BODY_A"], expect: { error: "occluder_filtered_out" } }, ["body", "BODY_A"]],
  ["DIMENSIONS", "dimension", { hit: ["dimension", "DIM_D1"] }, ["dimension", "DIM_D1"], { raw: ["sketch_curve", "S1"], expect: { error: "no_hit" } }, ["sketch_curve", "S1"]],
  ["FEATURES", "feature", { timeline: "FEATURE_EXTRUDE_1" }, ["feature", "FEATURE_EXTRUDE_1"], { raw: ["body_face", "face_top"], expect: { error: "occluder_filtered_out" } }, ["body_face", "face_top"]],
  ["SKETCH_CURVES", "sketch_curve", { hit: ["sketch_curve", "S1"], near: "DIM_D1" }, ["sketch_curve", "S1"], { raw: ["body", "BODY_A"], expect: { error: "occluder_filtered_out" } }, ["body", "BODY_A"]],
  ["SKETCH_GEOMETRY_CONSTRAINT", "sketch_constraint", { hit: ["sketch_constraint", "CONSTRAINT_COINCIDENT_1"] }, ["sketch_constraint", "CONSTRAINT_COINCIDENT_1"], { raw: ["sketch_point", "P1"], expect: { selection: ["sketch_constraint", "CONSTRAINT_COINCIDENT_1"] } }, ["sketch_point", "P1"]],
  ["SKETCH_POINTS", "sketch_point", { hit: ["sketch_point", "P1"] }, ["sketch_point", "P1"], { raw: ["sketch_constraint", "CONSTRAINT_COINCIDENT_1"], expect: { selection: ["sketch_point", "P1"] } }, ["sketch_constraint", "CONSTRAINT_COINCIDENT_1"]],
  ["SKETCH_PROFILES", "sketch_profile", { hit: ["sketch_profile", "profile_p1"] }, ["sketch_profile", "profile_p1"], { raw: ["sketch_curve", "S1"], expect: { error: "no_hit" } }, ["sketch_curve", "S1"]],
  ["TEXT_SELECTION", "text", { hit: ["text", "TEXT_T1"] }, ["text", "TEXT_T1"], { raw: ["dimension", "DIM_D1"], expect: { error: "no_hit" } }, ["dimension", "DIM_D1"]],
  ["WORK_GEOMETRY", "work_geometry", { hit: ["work_geometry", "planes:W1"] }, ["work_geometry", "planes:W1"], { raw: ["body_face", "face_top"], expect: { error: "occluder_filtered_out" } }, ["body_face", "face_top"]],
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
  const server = spawn(process.env.PYTHON || "python3", ["-u", join(root, "smoke_f1_ui_server.py")], {
    cwd: resolve(root, "../.."), env: { ...process.env, HOME: isolated, XDG_CONFIG_HOME: join(isolated, "config"), CADWORKBENCH_F1_TEST_HOOKS: "1" }, stdio: ["ignore", "pipe", "pipe"],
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
    await page.evaluate((key) => localStorage.removeItem(key), ViewDisplay.KEY);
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
    if (extra.id) await page.locator(".sketch-constraint-row").filter({ hasText: extra.id + " · " }).getByRole("button").first().click();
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
  const why = (r) => String(r.body.error || r.body.sketch_diagnostics || JSON.stringify(r.body));
  const removeEntities = async (ids) => {  // the sketch-entity delete action, as the workbench API exposes it
    const r = await page.request.post(base + "/api/sketch", { data: { action: "delete_entities", ids } });
    const body = await r.json();
    assert.ok(r.ok() && body.ok !== false, JSON.stringify(body).slice(0, 300));
    const sk = (await session()).sketch;
    assert.ok(ids.every((id) => !(id in sk.lines) && !(id in sk.points)), "entities still present: " + ids);
  };
  for (const [suffix, code, kind, ids, extra, check, invalid] of CONSTRAINTS) {
    await t.test(SK + suffix, async () => {
      const fx = await setup(code);
      accepted(await constrainUI(kind, ids, extra));
      check((await session()).sketch);
      const bad = invalid.setup ? await setup(invalid.setup) : fx;
      if (invalid.remove) await removeEntities(invalid.remove);
      const badIds = typeof invalid.ids === "function" ? invalid.ids(bad) : invalid.ids;
      const edit = invalid.editDriven ? { ...invalid, id: (await session()).sketch.constraints.find((c) => c.driven).id } : invalid;
      await rejectsUnchanged(async () => {
        const r = await constrainUI(invalid.kind, badIds, edit);
        if (invalid.error) assert.match(why(r), invalid.error);
        return r;
      });
      if (invalid.editDriven) { const { points } = (await session()).sketch; near(dist(points.A, points.B), 10); }
    });
  }

  await t.test("CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_SOLIDS_FROM_SKETCHES_REVOLVE", async () => {
    await setup("h.session.dag.load_definitions([])\n");
    accepted(await press('button[data-op="revolve"]', "/api/session/apply"));
    const row = '#history li[data-id="' + (await session()).history.at(-1).id + '"]';
    for (const [field, value] of [["inner", 10], ["outer", 20], ["height", 10]]) await page.fill(row + ' [data-field="' + field + '"]', String(value));
    accepted(await press(row + " .replay-one", "/api/session/edit"));
    const occt = await (await page.request.post(base + "/__f1/occt", { data: {} })).json();
    assert.ok(Math.abs(occt.volume - 3000 * Math.PI) <= 1e-6 * 3000 * Math.PI, "OCCT volume " + occt.volume);
    occt.bbox[0].forEach((v, i) => near(v, [-20, -20, 0][i]));
    occt.bbox[1].forEach((v, i) => near(v, [20, 20, 10][i]));
    // Invalid: inner -5 makes the XZ profile x in [-5, 20] cross the revolve axis.
    await page.fill(row + ' [data-field="inner"]', "-5");
    await rejectsUnchanged(async () => {
      const r = await press(row + " .replay-one", "/api/session/edit");
      assert.match(why(r), /invalid inner/); return r;
    });
  });

  const CHANGE_PARAMETERS = [
    "row = lambda e, unit='mm': {'name': 'p', 'type': 'number', 'unit': unit, 'expression': e}",
    "h.session.parameters_action('replace', {'rows': [row('10')]})",
    "h.session.apply('box', {'origin': [40, 0, 0], 'length': 10, 'width': 10, 'height': 10})",  // unlinked node
    "skmod = rows.skmod",
    "sk = skmod.empty_sketch(h.session.dag.plane)",
    "sk['points'].update({'A': [0.0, 0.0], 'B': [10.0, 0.0], 'C': [0.0, 5.0], 'D': [5.0, 5.0], 'E': [0.0, 9.0], 'F': [3.0, 9.0]})",
    "sk['lines'].update({'L': ['A', 'B'], 'M': ['C', 'D'], 'N': ['E', 'F']})",
    "for kind, a in (('fix', 'A'), ('fix', 'C'), ('fix', 'E'), ('horizontal', 'L'), ('horizontal', 'M'), ('horizontal', 'N')): skmod.add_constraint(sk, kind, a=a)",
    "skmod.add_constraint(sk, 'distance', a='L', value=10.0, id='DL')",
    "skmod.add_constraint(sk, 'distance', a='M', value=5.0, id='DM')",
    "skmod.add_constraint(sk, 'distance', a='N', value=3.0, id='DN')",
    "for c in sk['constraints']: c.update({'DL': {'expression': 'p'}, 'DM': {'expression': 'p / 2'}}.get(c.get('id'), {}))",
    "h.session.apply('sketch', sk)",
  ].join("\n") + "\n";
  await t.test(SK + "SKETCH_MODIFICATION_TOOLS_CHANGE_PARAMETERS", async () => {
    await setup(CHANGE_PARAMETERS);
    const length = (sk, l) => { const [a, b] = Array.isArray(sk.lines[l]) ? sk.lines[l] : sk.lines[l].points; return dist(sk.points[a], sk.points[b]); };
    if (!await page.evaluate(() => document.getElementById("parameters-panel").open)) await page.click("#parameters-panel > summary");
    const prow = page.locator("#user-parameter-rows tr").first();
    assert.equal(await prow.locator('[data-field="name"]').inputValue(), "p");
    const recompute = async () => (await page.request.post(base + "/__f1/recompute", { data: {} })).json();
    const before = await recompute();
    const nodeOf = (op) => Object.keys(before.ops).find((n) => before.ops[n] === op);
    const [boxNode, sketchNode] = [nodeOf("box"), nodeOf("sketch")];
    const occtBefore = await (await page.request.post(base + "/__f1/occt", { data: {} })).json();
    await prow.locator('[data-field="expression"]').fill("12");
    accepted(await press("#parameter-apply", "/api/parameters"));
    const sk = (await session()).sketch;
    near(length(sk, "L"), 12); near(length(sk, "M"), 6); near(length(sk, "N"), 3);
    // Dependency-limited recompute: the linked sketch node re-executes once, the unlinked box is reused.
    const after = await recompute();
    assert.ok(after.recomputed.includes(sketchNode) && !after.recomputed.includes(boxNode), JSON.stringify(after));
    assert.equal(after.evaluations[sketchNode], before.evaluations[sketchNode] + 1);
    assert.equal(after.evaluations[boxNode], before.evaluations[boxNode]);
    assert.deepEqual(await (await page.request.post(base + "/__f1/occt", { data: {} })).json(), occtBefore);
    // Invalid: p becomes an angle, which the linked length expressions cannot consume.
    await prow.locator('[data-field="unit"]').selectOption("deg");
    await rejectsUnchanged(async () => {
      const r = await press("#parameter-apply", "/api/parameters");
      assert.match(why(r), /incompatible units/); return r;
    });
  });

  // Filter controls are operated with real mouse clicks at each control's bounding-box centre.
  async function mouseClick(selector) {
    const control = page.locator(selector);
    await control.scrollIntoViewIfNeeded();
    const box = await control.boundingBox();
    const x = box.x + box.width / 2, y = box.y + box.height / 2;
    assert.ok(await page.evaluate(([sel, px, py]) => document.querySelector(sel).contains(document.elementFromPoint(px, py)), [selector, x, y]), selector + " is covered at its centre");
    await page.mouse.click(x, y);
  }
  const filtersIdle = () => page.waitForFunction(() => !document.querySelector("#selection-kind-options input:disabled") && !document.getElementById("selection-clear").disabled);
  async function enableKind(kind, through = false) {
    if (!(await page.evaluate(() => document.getElementById("selection-filters-menu").matches(":popover-open")))) await mouseClick("button[popovertarget='selection-filters-menu']");
    await page.waitForFunction(() => document.getElementById("selection-filters-menu").matches(":popover-open"));
    await mouseClick("#selection-clear");
    await page.waitForFunction(() => !document.querySelector("#selection-kind-options input:checked"));
    await filtersIdle();
    await mouseClick("#selection-kind-options input[value='" + kind + "']");
    await page.waitForFunction((k) => document.querySelector("#selection-kind-options input[value='" + k + "']").checked, kind);
    await filtersIdle();
    if (through && !(await page.locator("#selection-through").isChecked())) {
      await mouseClick("#selection-through");
      await page.waitForFunction(() => document.getElementById("selection-through").checked);
      await filtersIdle();
    }
    await page.keyboard.press("Escape");
    await page.waitForFunction(() => !document.getElementById("selection-filters-menu").matches(":popover-open"));
    const filters = (await (await page.request.get(base + "/api/selection/filters")).json());
    assert.deepEqual(filters.enabled_kinds, [kind]);
  }
  // Real viewport picking: the camera and scene are read from the running Three.js renderer, a target's world
  // geometry is projected to a canvas pixel, and page.mouse clicks that pixel so the product's own pointer handler
  // raycasts and sends the pick.
  async function hookThree() {
    await page.evaluate(async () => {
      const THREE = await import("three");
      if (!window.__f1Hooked) {
        window.__f1Hooked = true;
        const lookAt = THREE.Object3D.prototype.lookAt;
        THREE.Object3D.prototype.lookAt = function (...args) { if (this.isPerspectiveCamera) window.__f1Camera = this; return lookAt.apply(this, args); };
        const update = THREE.Object3D.prototype.updateMatrixWorld;
        THREE.Object3D.prototype.updateMatrixWorld = function (...args) { if (this.isScene) window.__f1Scene = this; return update.apply(this, args); };
      }
    });
    await page.waitForFunction(() => window.__f1Camera && window.__f1Scene);
    await settle();
  }
  const settle = () => page.waitForFunction(() => new Promise((done) => {
    const c = window.__f1Camera, key = () => c.matrixWorld.elements.map((v) => v.toFixed(6)).join();
    const first = key(); let frames = 0;
    const step = () => (++frames < 8 ? requestAnimationFrame(step) : done(key() === first)); requestAnimationFrame(step);
  }), null, { polling: 100 });
  const LOCATE = async ({ spec, ids, xyz }) => {
    const THREE = await import("three");
    const logic = await import("/static/selection_filters.js");
    const state = await (await fetch("/api/selection/filters")).json();
    const camera = window.__f1Camera, scene = window.__f1Scene, canvas = document.querySelector("#view canvas");
    const rect = canvas.getBoundingClientRect(), raycaster = new THREE.Raycaster();
    scene.updateMatrixWorld(); camera.updateMatrixWorld();
    const id = (v) => ids[v] ?? v;
    const identities = (hit) => {
      const d = hit.object.userData, out = [];
      if (d.bodyId && hit.object.isMesh && d.bodyMesh) {
        out.push(["body", d.bodyId]);
        const face = d.bodyMesh.tri_face_ids?.[hit.faceIndex];
        if (face !== undefined) out.push(["body_face", `${d.bodyId}:body_face:${face}`]);
      } else if (d.bodyId && d.edgeId !== undefined) out.push(["body_edge", `${d.bodyId}:body_edge:${d.edgeId}`]);
      if (d.sketchId) out.push([d.sketchKind === "point" ? "sketch_point" : "sketch_curve", d.sketchId]);
      else if (d.selectionKind) out.push([d.selectionKind, d.selectionId]);
      return out;
    };
    const productHit = (hit) => {  // the same mapping index.html viewportSelectionHits() applies
      const d = hit.object.userData;
      if (d.bodyId && hit.object.isMesh && d.bodyMesh) {
        const bodyKind = state.enabled_kinds.includes("body"), face = d.bodyMesh.tri_face_ids[hit.faceIndex];
        return { kind: bodyKind ? "body" : "body_face", id: bodyKind ? d.bodyId : `${d.bodyId}:body_face:${face}`, distance: hit.distance, occludes: true };
      }
      if (d.bodyId && d.edgeId !== undefined) return { kind: "body_edge", id: `${d.bodyId}:body_edge:${d.edgeId}`, distance: hit.distance, occludes: false };
      if (d.sketchId) return { kind: d.sketchKind === "point" ? "sketch_point" : "sketch_curve", id: d.sketchId, distance: hit.distance, occludes: false };
      if (d.selectionKind) return { kind: d.selectionKind, id: d.selectionId, distance: hit.distance, occludes: false };
      return null;
    };
    const castAt = (px, py) => {
      raycaster.setFromCamera(new THREE.Vector2((px - rect.left) / rect.width * 2 - 1, -((py - rect.top) / rect.height) * 2 + 1), camera);
      return raycaster.intersectObjects(scene.children, true).filter((h) => h.object.visible && identities(h).length);
    };
    const toPixel = (v) => { const p = v.clone().project(camera); return [rect.left + (p.x + 1) * rect.width / 2, rect.top + (1 - p.y) * rect.height / 2, p.z]; };
    const matches = (h, [kind, ident]) => identities(h).some(([k, i]) => k === kind && i === id(ident));
    const objectsFor = (target) => { const found = []; scene.traverse((o) => { if (o.visible && o.geometry && identities({ object: o, faceIndex: 0 }).length) found.push(o); }); return found.filter((o) => {
      const [kind, ident] = target, full = id(ident), d = o.userData;
      if (kind === "body_face") return d.bodyId && o.isMesh && full.startsWith(d.bodyId + ":");
      if (kind === "body") return d.bodyId === full && o.isMesh;
      return identities({ object: o, faceIndex: 0 }).some(([k, i]) => k === kind && i === full);
    }); };
    const samples = (o, target) => {
      const pos = o.geometry.attributes.position, idx = o.geometry.index, pts = [], world = (i) => new THREE.Vector3().fromBufferAttribute(pos, i).applyMatrix4(o.matrixWorld);
      const local = target && target[0] === "body_face" ? id(target[1]).split(":").pop() : null;
      if (o.isMesh && !o.isSprite && pos) {
        const count = idx ? idx.count / 3 : pos.count / 3;
        for (let t = 0; t < count; t++) {
          if (local !== null && String(o.userData.bodyMesh?.tri_face_ids?.[t]) !== local) continue;
          const v = [0, 1, 2].map((k) => world(idx ? idx.getX(3 * t + k) : 3 * t + k));
          for (const w of [[1 / 3, 1 / 3, 1 / 3], [0.6, 0.2, 0.2], [0.2, 0.6, 0.2], [0.2, 0.2, 0.6]]) pts.push(v[0].clone().multiplyScalar(w[0]).addScaledVector(v[1], w[1]).addScaledVector(v[2], w[2]));
        }
      } else if (o.isLine && pos) {
        const step = o.isLineSegments ? 2 : 1;
        for (let i = 0; i + 1 < pos.count; i += step) for (const t of [0.2, 0.35, 0.5, 0.65, 0.8]) pts.push(world(i).lerp(world(i + 1), t));
      }
      pts.push(new THREE.Vector3().setFromMatrixPosition(o.matrixWorld));
      return pts;
    };
    const offsets = [[0, 0]]; for (const r of [2, 4, 7, 11]) for (const [dx, dy] of [[1, 0], [-1, 0], [0, 1], [0, -1], [1, 1], [-1, -1], [1, -1], [-1, 1]]) offsets.push([dx * r, dy * r]);
    const usable = (px, py) => px > rect.left + 20 && px < rect.right - 20 && py > rect.top + 20 && py < rect.bottom - 20 && document.elementFromPoint(px, py) === canvas;
    // the outcome the product computes for this ray: viewport resolveHits(), else the backend ray pick over body meshes
    const predict = (hits) => {
      const ordered = hits.map(productHit).filter(Boolean).sort((a, b) => a.distance - b.distance);
      const chosen = logic.resolveHits(ordered, state);
      if (chosen) {
        const rival = ordered.find((h) => h !== chosen && state.enabled_kinds.includes(h.kind) && h.id !== chosen.id && Math.abs(h.distance - chosen.distance) > 1e-9 && h.distance <= chosen.distance + 1e-3);
        return rival ? { ambiguous: true } : { selection: [chosen.kind, chosen.id] };
      }
      return { error: hits.some((h) => h.object.isMesh && !h.object.isSprite && h.object.userData.bodyMesh) ? "occluder_filtered_out" : "no_hit" };
    };
    const expected = (hits) => {
      if (!spec.expect) return true;
      const got = predict(hits);
      return spec.expect.error ? got.error === spec.expect.error
        : !!got.selection && got.selection[0] === spec.expect.selection[0] && got.selection[1] === id(spec.expect.selection[1]);
    };
    const firstOccluder = (hits, except) => hits.find((h) => h.object.isMesh && !h.object.isSprite && h.object.userData.bodyId && !except(h));
    let seeds = [], test;
    if (spec.empty) {
      for (let y = rect.top + 40; y < rect.bottom - 40; y += 40) for (let x = rect.left + 40; x < rect.right - 40; x += 40) seeds.push([x, y]);
      test = (hits) => hits.length === 0 && expected(hits);
    } else if (spec.through) {
      objectsFor(["body", spec.through[1]]).forEach((o) => samples(o).forEach((v) => seeds.push(toPixel(v))));
      test = (hits) => {
        const bodies = hits.filter((h) => h.object.isMesh && h.object.userData.bodyId).map((h) => h.object.userData.bodyId);
        const chosen = logic.resolveHits(hits.map(productHit).filter(Boolean), state);
        return bodies[0] === spec.through[0] && bodies.includes(spec.through[1]) && chosen?.kind === "body" && chosen.id === spec.through[1];
      };
    } else if (spec.hit) {
      objectsFor(spec.via || spec.hit).forEach((o) => samples(o, spec.via || spec.hit).forEach((v) => seeds.push(toPixel(v))));
      if (spec.near && xyz[spec.near]) { const [nx, ny] = toPixel(new THREE.Vector3(...xyz[spec.near])); seeds.sort((a, b) => Math.hypot(a[0] - nx, a[1] - ny) - Math.hypot(b[0] - nx, b[1] - ny)); }
      test = (hits) => {
        if (spec.via && !hits.some((h) => matches(h, spec.via))) return false;
        const ordered = hits.map(productHit).filter(Boolean).sort((a, b) => a.distance - b.distance);
        const chosen = logic.resolveHits(ordered, state);
        if (!chosen || chosen.kind !== spec.hit[0] || chosen.id !== id(spec.hit[1])) return false;
        const barrier = ordered.find((h) => h.occludes && h !== chosen);
        const rival = ordered.find((h) => h !== chosen && state.enabled_kinds.includes(h.kind) && h.id !== chosen.id);
        // an exact tie is coincident geometry (P1 on P2), ordered the same way the product orders it
        const ambiguous = rival && Math.abs(rival.distance - chosen.distance) > 1e-9 && rival.distance <= chosen.distance + 1e-3;
        return (!barrier || chosen.occludes || chosen.distance < barrier.distance - 1e-3) && !ambiguous;
      };
    } else if (spec.raw) {
      const objects = objectsFor(spec.raw);
      if (objects.length) {
        objects.forEach((o) => samples(o, spec.raw).forEach((v) => seeds.push(toPixel(v))));
        test = (hits) => {
          const mine = hits.find((h) => matches(h, spec.raw));
          if (!mine) return false;
          const front = firstOccluder(hits, (h) => matches(h, spec.raw));
          return (!front || mine.distance <= front.distance + 1e-3) && expected(hits);
        };
      } else {  // the filter hides this entity's marker: click its catalog anchor
        const anchor = new THREE.Vector3(...xyz[id(spec.raw[1])]), range = anchor.distanceTo(camera.position);
        const pixel = range * 2 * Math.tan(camera.fov * Math.PI / 360) / rect.height;
        seeds.push(toPixel(anchor)); spec = { ...spec, anchor: anchor.toArray() };
        // visible when no body face is nearer than the hidden marker's own radius (glyph 0.24, label half-height 0.31)
        test = (hits) => { const front = hits.find((h) => h.object.isMesh && h.object.userData.bodyId); return (!front || front.distance >= range - 0.2) && raycaster.ray.distanceToPoint(anchor) < 1.5 * pixel && expected(hits); };
        offsets.splice(1, offsets.length, [1, 0], [-1, 0], [0, 1], [0, -1]);
      }
    }
    for (const [sx, sy, sz] of seeds) {
      if (sz !== undefined && (sz < -1 || sz > 1)) continue;
      for (const [dx, dy] of offsets) {
        const px = Math.round(sx + dx), py = Math.round(sy + dy);
        if (!usable(px, py)) continue;
        // sub-pixel jitter keeps the pick off grazing rays where float noise could flip the product's own raycast
        if (![[0.3, 0], [-0.3, 0], [0, 0.3], [0, -0.3]].every(([jx, jy]) => test(castAt(px + jx, py + jy)))) continue;
        const hits = castAt(px, py);
        if (test(hits, px, py)) return { x: px, y: py, anchor: spec.anchor || null,
          hits: hits.slice(0, 6).map((h) => identities(h).map((p) => p.join("=")).join("|") + "@" + h.distance.toFixed(3)) };
      }
    }
    return null;
  };
  async function locate(spec, fx) {
    const xyz = fx.xyz || {};
    // orbit in steps over the full polar range (below the sketch plane included), then around it
    const drags = [[0, 0], ...Array(6).fill([0, 200]), [0, -1200], ...Array(6).fill([0, -200]), ...Array(4).fill([300, 0])];
    for (const [dx, dy] of drags) {
      if (dx || dy) {
        const start = await page.evaluate(LOCATE, { spec: { empty: true }, ids: fx, xyz });
        assert.ok(start, "no empty viewport pixel to start an orbit drag");
        await page.mouse.move(start.x, start.y); await page.mouse.down();
        await page.mouse.move(start.x + dx, start.y + dy, { steps: 12 }); await page.mouse.up();
        await settle();
      }
      const at = await page.evaluate(LOCATE, { spec, ids: fx, xyz });
      if (at) return at;
    }
    throw new Error("no visible viewport pixel for " + JSON.stringify(spec));
  }
  async function clickViewport(spec, fx) {
    const at = await locate(spec, fx);
    const response = page.waitForResponse((r) => r.url().endsWith("/api/selection/pick") && r.request().method() === "POST");
    await page.mouse.click(at.x, at.y);
    const r = await response;
    const body = await r.json().catch(() => ({}));
    console.log("F1-VIEWPORT-CLICK " + JSON.stringify({ spec, x: at.x, y: at.y, anchor: at.anchor, hits: at.hits, request: r.request().postDataJSON(), status: r.status(), selection: body.selection ? [body.selection.kind, body.selection.id] : null, error: body.error || null }));
    return { status: r.status(), body };
  }
  async function clickTimeline(node) {
    const row = page.locator(`#history li[data-id="${node}"]`);
    await row.scrollIntoViewIfNeeded();
    const box = await row.boundingBox();
    const response = page.waitForResponse((r) => r.url().endsWith("/api/selection/pick") && r.request().method() === "POST");
    await page.mouse.click(box.x + 12, box.y + box.height / 2);
    const r = await response;
    return { status: r.status(), body: await r.json().catch(() => ({})) };
  }
  // The invalid click has one exact expected outcome per row: a named rejection reason, or the named entity of the
  // enabled kind that the filter resolves the same pixel to. Either way the document and saved bytes are unchanged.
  async function invalidExact(drive, expect, ids, forbidden, row) {
    const before = await state(true);
    const r = await drive();
    const selection = r.body.selection;
    console.log("F1-INVALID-OUTCOME " + JSON.stringify({ row, expect, status: r.status, reason: r.body.reason || null, selection: selection ? [selection.kind, selection.id] : null }));
    if (expect.error) {
      assert.ok(r.status >= 400, "invalid click accepted: " + JSON.stringify(r).slice(0, 300));
      assert.equal(r.body.reason, expect.error);
    } else {
      assert.equal(r.status, 200, JSON.stringify(r).slice(0, 300));
      assert.deepEqual([selection.kind, selection.id], [expect.selection[0], ids[expect.selection[1]] ?? expect.selection[1]]);
    }
    assert.ok(!(selection && selection.kind === forbidden[0] && selection.id === forbidden[1]), "filter returned the forbidden entity");
    const after = await state(false);
    assert.deepEqual(after.signature, before.signature);
    assert.equal(after.saved, before.saved);
  }
  const fixtureIds = "viewer.SESSION = selection_fixture(BACKUP)\nimport selection_filters as filters\n"
    + "mesh = viewer.SESSION.dag.body_meshes['BODY_A']\ntop = next(f for f in mesh['face_frames'] if f['normal'][2] > 0.99)\n"
    + "vertex = next(v for v in filters.body_vertices(mesh) if v['xyz'] == [0, 0, 0])\n"
    + "out.update(face_top=f\"BODY_A:body_face:{top['id']}\", edge_e1=f\"BODY_A:body_edge:{mesh['edge_frames'][0]['id']}\", "
    + "vertex_v1=f\"BODY_A:{vertex['id']}\", profile_p1=viewer.SESSION.payload()['sketch']['profiles'][0]['id'])\n"
    + "out['xyz'] = {i: e['xyz'] for group in filters._catalog(viewer.SESSION).values() for i, e in group.items() if isinstance(e.get('xyz'), list)}\n";
  for (const [suffix, kind, target, expected, invalid, forbidden] of SELECTION) {
    await t.test(SEL + suffix, async () => {
      const fx = await setup(fixtureIds);
      const id = (v) => fx[v] ?? v;
      await hookThree();
      await enableKind(kind);
      const before = await state(false);
      const hit = target.timeline ? await clickTimeline(target.timeline) : await clickViewport(target, fx);
      assert.equal(hit.status, 200, JSON.stringify(hit));
      assert.deepEqual([hit.body.selection.kind, hit.body.selection.id], [expected[0], id(expected[1])]);
      const entity = hit.body.selection;
      if (suffix === "BODY_FACES") assert.equal(entity.owner, "BODY_A");
      if (suffix === "BODY_VERTICES") assert.deepEqual(entity.xyz, [0, 0, 0]);
      if (suffix === "SKETCH_POINTS") assert.deepEqual(entity.xyz.map((v) => Math.round(v * 1e9) / 1e9), [2, 3, 0]);
      if (suffix === "DIMENSIONS") assert.equal(entity.value, 10);
      if (suffix === "TEXT_SELECTION") assert.ok(JSON.stringify(entity).includes("\"A1\""), JSON.stringify(entity));
      const after = await state(false);
      assert.deepEqual(after.signature, before.signature, "selection changed geometry, topology or solve state");
      await invalidExact(() => clickViewport(invalid, fx), invalid.expect, fx, [forbidden[0], id(forbidden[1])], suffix);
    });
  }
  await t.test(SEL + "SELECT_THROUGH", async () => {
    const fx = await setup(fixtureIds);
    await hookThree();
    await enableKind("body", true);
    const before = await state(false);
    const hit = await clickViewport({ through: ["B_FRONT", "B_BACK"] }, fx);
    assert.equal(hit.status, 200, JSON.stringify(hit));
    assert.deepEqual([hit.body.selection.kind, hit.body.selection.id], ["body", "B_BACK"]);
    assert.deepEqual((await state(false)).signature, before.signature);
    await invalidExact(() => clickViewport({ empty: true, expect: { error: "no_hit" } }, fx), { error: "no_hit" }, fx, ["body", "B_BACK"], "SELECT_THROUGH");
  });


  // F1-018..F1-028 sketch tools: menu clicks pick the tool, keyboard fills the exact recipe values and points,
  // the Apply button sends the command; the valid geometry is read back from /api/session.
  async function chooseTool(action) {
    await page.locator("#sketch-tool-cancel").evaluate((el) => { if (el.offsetParent) el.click(); });
    const button = page.locator('[data-sketch-tool="' + action + '"]');
    await button.locator("xpath=ancestor::details[@class='sketch-menu']").locator(":scope > summary").click();
    await button.locator("xpath=ancestor::details[1]").locator(":scope > summary").click();
    await button.click();
    assert.equal(await page.locator("#sketch-tool-panel").isVisible(), true);
  }
  async function runTool({ action, points = [], values = {} }) {
    await chooseTool(action);
    for (const [name, value] of Object.entries(values)) {
      const input = page.locator('[data-sketch-param="' + name + '"]');
      if (typeof value === "boolean") await input.setChecked(value);
      else if (await input.evaluate((el) => el.tagName === "SELECT")) await input.selectOption(String(value));
      else await input.fill(String(value));
    }
    if (await page.locator("#sketch-tool-points").isVisible()) await page.fill("#sketch-tool-points", JSON.stringify(points));
    return press("#sketch-tool-apply", "/api/sketch", "#sketch-tool-error");
  }
  const KEYS = ["points", "lines", "circles", "arcs", "splines", "ellipses", "texts"];
  const fresh = (a, b) => Object.fromEntries(KEYS.map((k) => [k, Object.fromEntries(Object.entries(b[k] || {}).filter(([id]) => !(id in (a[k] || {}))))]));
  const P = (sk, id) => sk.points[id];
  const ends = (sk, lid) => sk.lines[lid].slice(0, 2).map((id) => sk.points[id]);
  const len = (sk, lid) => dist(...ends(sk, lid));
  const hasPoints = (actual, expected) => {
    assert.equal(actual.length, expected.length, JSON.stringify(actual));
    for (const e of expected) assert.ok(Math.min(...actual.map((a) => dist(a, e))) <= TOL, JSON.stringify(e) + " not in " + JSON.stringify(actual));
  };
  const area = (loop) => Math.abs(loop.reduce((s, a, i) => { const b = loop[(i + 1) % loop.length]; return s + a[0] * b[1] - a[1] * b[0]; }, 0)) / 2;
  const centers = (sk, circles) => Object.values(circles).map((c) => sk.points[c.center]);
  const rect = (sk, add, corners) => {
    assert.equal(Object.keys(add.lines).length, 4);
    hasPoints([...new Set(Object.values(add.lines).flatMap((l) => l.slice(0, 2)))].map((id) => sk.points[id]), corners);
    assert.deepEqual(Object.keys(add.lines).map((l) => Math.round(len(sk, l) * 1e9) / 1e9).sort((a, b) => a - b), [10, 10, 20, 20]);
    near(area(corners), 200);
  };
  const slot = (sk, add, caps, radius, bx, by) => {
    const arcs = Object.values(add.arcs);
    hasPoints(arcs.map((a) => sk.points[a.center]), caps);
    for (const a of arcs) near(dist(sk.points[a.center], sk.points[a.start]), radius);
    const xs = arcs.flatMap((a) => [sk.points[a.center][0] - radius, sk.points[a.center][0] + radius]);
    const ys = Object.keys(add.lines).flatMap((l) => ends(sk, l).map((p) => p[1]));
    assert.deepEqual([Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)], [...bx, ...by]);
  };
  const arcSlot = (sk, add) => {
    const arcs = Object.values(add.arcs).map((a) => [sk.points[a.center], dist(sk.points[a.center], sk.points[a.start])]);
    const main = arcs.filter(([c]) => dist(c, [0, 0]) <= 1e-9).map(([, r]) => Math.round(r * 1e9) / 1e9).sort((a, b) => a - b);
    assert.deepEqual(main, [8, 12]);
    const caps = arcs.filter(([c]) => dist(c, [0, 0]) > 1e-9);
    hasPoints(caps.map(([c]) => c), [[10, 0], [0, 10]]);
    for (const [, r] of caps) near(r, 2);
  };
  const SEED = sketch({ seed: [-100, -100] });
  const CORNER = sketch({ A: [0, 0], B: [10, 0], C: [10, 10] }, { H: ["A", "B"], V: ["B", "C"] });
  const TRIANGLE = sketch({ A: [0, 0], B: [2, 0], C: [0, 1] }, { L1: ["A", "B"], L2: ["B", "C"], L3: ["C", "A"] });
  const SQUARE = sketch({ A: [0, 0], B: [10, 0], C: [10, 10], D: [0, 10] }, { L1: ["A", "B"], L2: ["B", "C"], L3: ["C", "D"], L4: ["D", "A"] });
  const chamfer = (trims, length) => (sk, add) => {
    const [cid] = Object.keys(add.lines);
    hasPoints(ends(sk, cid), trims); near(len(sk, cid), length);
  };
  const R50 = Math.sqrt(50);
  const CLIENT = /Enter valid finite parameter values within the shown limits/;  // rejected before any request is sent
  const TOOLS = [
    ["CONTROL_POINT_SPLINE", SEED, { action: "spline_control", points: [[0, 0], [3, 6], [7, 6], [10, 0]] }, (sk, add) => {
      const [s] = Object.values(add.splines);
      assert.equal(s.kind, "control");
      s.samples_uv.forEach((p, i) => { const t = i / (s.samples_uv.length - 1), u = 1 - t;
        assert.ok(dist(p, [3 * u * u * t * 3 + 3 * u * t * t * 7 + t ** 3 * 10, 3 * u * u * t * 6 + 3 * u * t * t * 6]) <= 1e-9); });
    }, { action: "spline_control", points: [[0, 0], [0, 0], [7, 6], [10, 0]] }, /end tangent is zero/],
    ["FIT_POINT_SPLINE", SEED, { action: "spline_fit", points: [[0, 0], [5, 5], [10, 0]], values: { point_count: 3 } }, (sk, add) => {
      const [s] = Object.values(add.splines);
      for (const f of [[0, 0], [5, 5], [10, 0]]) assert.ok(Math.min(...s.samples_uv.map((p) => dist(p, f))) <= 1e-6);
    }, { action: "spline_fit", points: [[0, 0]], values: { point_count: 3 } }, /invalid_points|points/],
    ["SKETCH_CIRCULAR_PATTERN", sketch({ c: [10, 0] }, {}, { C: ["c", 1] }), { action: "pattern_circular", points: [[0, 0]], values: { ids: "C", count: 4, total_angle: 360 } }, (sk) => {
      hasPoints(centers(sk, sk.circles), [[10, 0], [0, 10], [-10, 0], [0, -10]]);
    }, { action: "pattern_circular", points: [[10, 0]], values: { ids: "C", count: 4, total_angle: 360 } }, /pattern radius must be nonzero/],
    ["SKETCH_MIRROR", sketch({ A: [2, 1], B: [6, 1], X0: [0, -5], X1: [0, 5] }, { S: ["A", "B"], X: ["X0", "X1"] }), { action: "mirror", values: { ids: "S", axis: "X" } }, (sk, add) => {
      const [m] = Object.keys(add.lines);
      hasPoints(ends(sk, m), [[-2, 1], [-6, 1]]); hasPoints(ends(sk, "S"), [[2, 1], [6, 1]]);
    }, { action: "mirror", values: { ids: "S", axis: "X0" } }, /mirror axis must be a line of non-zero length/],
    ["SKETCH_RECTANGULAR_PATTERN", sketch({ c: [0, 0] }, {}, { C: ["c", 1] }), { action: "pattern_rectangular", values: { ids: "C", nx: 3, ny: 1, dx: 5, dy: 0 } }, (sk) => {
      hasPoints(centers(sk, sk.circles), [[0, 0], [5, 0], [10, 0]]);
    }, { action: "pattern_rectangular", values: { ids: "C", nx: 3, ny: 1, dx: 0, dy: 0 } }, /spacing must be nonzero/],
    ["SKETCH_CREATE_MODIFY_ELLIPSE", SEED, { action: "ellipse", points: [[0, 0], [10, 0], [0, 5]] }, (sk, add) => {
      const [e] = Object.values(add.ellipses);
      near(dist(P(sk, e.center), P(sk, e.major)), 10); near(10 * e.minor_ratio, 5);
      for (const [x, y] of e.samples_uv) assert.ok(Math.abs((x / 10) ** 2 + (y / 5) ** 2 - 1) <= 1e-9);
    }, { action: "ellipse", points: [[0, 0], [10, 0], [0, 0]] }, /minor radius/],
    ["SKETCH_CREATE_MODIFY_SKETCH_POINT", SEED, { action: "sketch_point", points: [[3, 4]] }, (sk, add) => {
      assert.deepEqual(Object.values(add.points), [[3, 4]]);
      assert.ok(KEYS.filter((k) => k !== "points").every((k) => !Object.keys(add[k]).length));
    }, { action: "sketch_point", points: [[NaN, 4]] }, /Pick the required UV points/],
    ["CMDP_SK_SKETCH_CREATE_MODIFY_RECTANGLE_2_POINT_RECTANGLE", SEED, { action: "rectangle_two_point", points: [[0, 0], [20, 10]] },
      (sk, add) => rect(sk, add, [[0, 0], [20, 0], [20, 10], [0, 10]]), { action: "rectangle_two_point", points: [[0, 0], [0, 0]] }, /finite and positive/],
    ["CMDP_SK_SKETCH_CREATE_MODIFY_RECTANGLE_3_POINT_RECTANGLE", SEED, { action: "rectangle_three_point", points: [[0, 0], [20, 0], [20, 10]] },
      (sk, add) => rect(sk, add, [[0, 0], [20, 0], [20, 10], [0, 10]]), { action: "rectangle_three_point", points: [[0, 0], [20, 0], [30, 0]] }, /height must be finite and positive/],
    ["CMDP_SK_SKETCH_CREATE_MODIFY_RECTANGLE_CENTER_RECTANGLE", SEED, { action: "rectangle_center", points: [[5, 5], [15, 10]] },
      (sk, add) => rect(sk, add, [[-5, 0], [15, 0], [15, 10], [-5, 10]]), { action: "rectangle_center", points: [[5, 5], [5, 5]] }, /finite and positive/],
    ["CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_BLEND_CURVE", sketch({ A: [0, 0], B: [10, 0], C: [20, 0], D: [30, 0] }, { L1: ["A", "B"], L2: ["C", "D"] }),
      { action: "blend_curve", values: { first: "L1", second: "L2", first_endpoint: "end", second_endpoint: "start" } }, (sk, add) => {
        const [s] = Object.values(add.splines);
        assert.ok(dist(s.samples_uv[0], [10, 0]) <= 1e-6 && dist(s.samples_uv.at(-1), [20, 0]) <= 1e-6);
        assert.ok(s.samples_uv.every((p) => p[0] >= 10 - 1e-9 && p[0] <= 20 + 1e-9 && Math.abs(p[1]) <= 1e-9));
      }, { action: "blend_curve", remove: ["L2"], values: { first: "L1", second: "L2", first_endpoint: "end", second_endpoint: "start" } }, /unsupported curve L2/],
    ["CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_BREAK", sketch({ A: [0, 0], B: [10, 0] }, { L: ["A", "B"] }), { action: "break_curve", points: [[4, 0]], values: { entity_id: "L" } }, (sk, add) => {
      assert.deepEqual(Object.keys(add.lines).map((l) => Math.round(len(sk, l) * 1e9) / 1e9).sort(), [4, 6]);
    }, (sk) => ({ action: "break_curve", points: [[7, 3]], values: { entity_id: Object.keys(sk.lines).find((l) => Math.abs(len(sk, l) - 6) <= TOL) } }), /not on the curve/],
    ["CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_DISTANCE_AND_ANGLE_CHAMFER", CORNER, { action: "chamfer_distance_angle", values: { first: "H", second: "V", distance: 2, angle: 45 } },
      chamfer([[8, 0], [10, 2]], 2 * Math.SQRT2), { action: "chamfer_distance_angle", values: { first: "H", second: "V", distance: 2, angle: 0 } }, CLIENT],
    ["CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_EQUAL_DISTANCE_CHAMFER", CORNER, { action: "chamfer_equal", values: { first: "H", second: "V", distance: 2 } },
      chamfer([[8, 0], [10, 2]], 2 * Math.SQRT2), { action: "chamfer_equal", values: { first: "H", second: "V", distance: 11 } }, /exceeds line length/],
    ["CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_EXTEND", sketch({ A: [0, 0], B: [5, 0], C: [10, -5], D: [10, 5] }, { L: ["A", "B"], X: ["C", "D"] }),
      { action: "extend", values: { entity_id: "L", endpoint: "end" } }, (sk) => { hasPoints(ends(sk, "L"), [[0, 0], [10, 0]]); near(len(sk, "L"), 10); },
      { action: "extend", values: { entity_id: "X", endpoint: "end" } }, /no curve intersects/],
    ["CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_FILLET", CORNER, { action: "fillet", values: { first: "H", second: "V", radius: 2 } }, (sk, add) => {
      const [a] = Object.values(add.arcs);
      hasPoints([P(sk, a.center)], [[8, 2]]); hasPoints([P(sk, a.start), P(sk, a.end)], [[8, 0], [10, 2]]);
    }, { action: "fillet", values: { first: "H", second: "V", radius: 11 } }, /exceeds line length/],
    ["CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_MOVE_COPY", TRIANGLE, { action: "move_copy", values: { ids: "L1, L2, L3", translation: "5, 3", copy: true } }, (sk, add) => {
      hasPoints(["A", "B", "C"].map((p) => P(sk, p)), [[0, 0], [2, 0], [0, 1]]);
      hasPoints(Object.values(add.points), [[5, 3], [7, 3], [5, 4]]);
    }, { action: "move_copy", values: { ids: "L1, L2, L3", translation: "Infinity, 3" } }, CLIENT],
    ["CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_OFFSET", SQUARE, { action: "offset", values: { ids: "L1, L2, L3, L4", distance: -2 } }, (sk, add) => {
      const loop = Object.values(add.points);
      hasPoints(loop, [[-2, -2], [12, -2], [12, 12], [-2, 12]]); near(area([[-2, -2], [12, -2], [12, 12], [-2, 12]]), 196);
    }, { action: "offset", values: { ids: "L1, L2, L3, L4", distance: 0 } }, /nonzero/],
    ["CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_SKETCH_SCALE", TRIANGLE, { action: "scale", points: [[0, 0]], values: { ids: "L1, L2, L3", factor: 2 } }, (sk) => {
      const loop = ["A", "B", "C"].map((p) => P(sk, p));
      hasPoints(loop, [[0, 0], [4, 0], [0, 2]]); near(area(loop), 4);
    }, { action: "scale", points: [[0, 0]], values: { ids: "L1, L2, L3", factor: 0 } }, CLIENT],
    ["CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_TRIM", sketch({ H0: [0, 5], H1: [10, 5], V0: [5, 0], V1: [5, 10], I0: [20, 20], I1: [30, 20] }, { H: ["H0", "H1"], V: ["V0", "V1"], I: ["I0", "I1"] }),
      { action: "trim", points: [[2, 5]], values: { entity_id: "H" } }, (sk, add) => {
        const [h] = Object.keys(add.lines);
        assert.equal(sk.lines.H, undefined); hasPoints(ends(sk, h), [[5, 5], [10, 5]]); hasPoints(ends(sk, "V"), [[5, 0], [5, 10]]);
      }, { action: "trim", points: [[25, 20]], values: { entity_id: "I" } }, /no intersections/],
    ["CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_TWO_DISTANCE_CHAMFER", CORNER, { action: "chamfer_two_distance", values: { first: "H", second: "V", distance1: 2, distance2: 3 } },
      chamfer([[8, 0], [10, 3]], Math.sqrt(13)), { action: "chamfer_two_distance", values: { first: "H", second: "V", distance1: 11, distance2: 3 } }, /exceeds line length/],
    ["CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_TEXT_TEXT_IN_FRAME", SEED, { action: "text_frame", points: [[0, 0], [20, 10]], values: { text: "A1", height: 4 } }, (sk, add) => {
      const [t] = Object.values(add.texts);
      assert.deepEqual([t.text, t.mode, t.height, t.path], ["A1", "frame", 4, undefined]);
      const [a, b] = t.frame.map((id) => P(sk, id));
      assert.deepEqual([Math.abs(b[0] - a[0]), Math.abs(b[1] - a[1])], [20, 10]);
    }, { action: "text_frame", points: [[0, 0], [0, 10]], values: { text: "A1", height: 4 } }, /frame width must be finite and positive/],
    ["CMDP_SK_SKETCH_CREATE_MODIFY_SLOT_CENTER_POINT_ARC_SLOT", SEED, { action: "slot_arc_center", points: [[0, 0], [10, 0], [0, 10]], values: { width: 4 } },
      arcSlot, { action: "slot_arc_center", points: [[0, 0], [0, 0], [0, 10]], values: { width: 4 } }, /finite and positive/],
    ["CMDP_SK_SKETCH_CREATE_MODIFY_SLOT_CENTER_POINT_SLOT", SEED, { action: "slot_center_point", points: [[0, 0], [10, 0]], values: { width: 6 } },
      (sk, add) => slot(sk, add, [[-10, 0], [10, 0]], 3, [-13, 13], [-3, 3]), { action: "slot_center_point", points: [[0, 0], [0, 0]], values: { width: 6 } }, /degenerate direction/],
    ["CMDP_SK_SKETCH_CREATE_MODIFY_SLOT_CENTER_TO_CENTER_SLOT", SEED, { action: "slot_center_to_center", points: [[-10, 0], [10, 0]], values: { width: 6 } },
      (sk, add) => slot(sk, add, [[-10, 0], [10, 0]], 3, [-13, 13], [-3, 3]), { action: "slot_center_to_center", points: [[-10, 0], [10, 0]], values: { width: 0 } }, CLIENT],
    ["CMDP_SK_SKETCH_CREATE_MODIFY_SLOT_OVERALL_SLOT", SEED, { action: "slot_overall", points: [[0, 3], [20, 3]], values: { width: 6 } },
      (sk, add) => slot(sk, add, [[3, 3], [17, 3]], 3, [0, 20], [0, 6]), { action: "slot_overall", points: [[0, 3], [6, 3]], values: { width: 6 } }, /straight slot length/],
    ["CMDP_SK_SKETCH_CREATE_MODIFY_SLOT_THREE_POINT_ARC_SLOT", SEED, { action: "slot_arc_three_point", points: [[10, 0], [R50, R50], [0, 10]], values: { width: 4 } },
      arcSlot, { action: "slot_arc_three_point", points: [[10, 0], [R50, R50], [0, 10]], values: { width: 20 } }, /inner radius/],
  ];
  const errorText = (r) => String(r.body.error || r.body.sketch_diagnostics || JSON.stringify(r.body));
  for (const [suffix, fixture, valid, check, invalid, message] of TOOLS) {
    await t.test("CMD_SK_" + suffix, async () => {
      await setup(fixture);
      const before = (await session()).sketch;
      accepted(await runTool(valid));
      const after = (await session()).sketch;
      check(after, fresh(before, after));
      const bad = typeof invalid === "function" ? invalid(after) : invalid;
      if (/^(fillet|chamfer_)/.test(valid.action) || bad.remove) await setup(fixture);  // the valid run changed the fixture
      if (bad.remove) await removeEntities(bad.remove);
      await rejectsUnchanged(async () => { const r = await runTool(bad); assert.match(errorText(r), message); return r; });
    });
  }
  // Mirror / Symmetry / Text on Path against a zero-length line, axis or path: every entry point rejects it.
  const ZERO_LENGTH = [
    ["CMD_SK_SKETCH_MIRROR", "h.act('mirror', params={'entities': ['S'], 'axis_ref': 'ZX'})"],
    [SK + "SKETCH_CONSTRAINTS_SYMMETRY", "h.constrain('symmetry', a='P', b='Q', line='ZX')"],
    [SK + "SKETCH_TEXT_TEXT_ON_PATH", "h.act('text_on_path', text='AB', path='ZX', height=1)"],
  ];
  const ZERO_DOCS = "import copy\ndoc = h.session.save_document()\n"
    + "def collapse(history):\n    history = copy.deepcopy(history)\n    for node in history:\n"
    + "        if node['op'] == 'sketch':\n            node['params']['points']['Z1'] = list(node['params']['points']['Z0'])\n    return history\n"
    + "def seal(d):\n    d['integrity']['digest'] = viewer._document_content_digest(d)\n    return d\n"
    + "out['crafted'] = seal({**copy.deepcopy(doc), 'history': collapse(doc['history'])})\n"
    + "for stack in ('undo', 'redo'):\n    d = copy.deepcopy(doc)\n    d['undo_redo'][stack].append(collapse(doc['history']))\n    out[stack] = seal(d)\n";
  async function openFile(doc) {
    const response = page.waitForResponse((r) => r.url().endsWith("/api/document/import") && r.request().method() === "POST", { timeout: 0 });
    await page.setInputFiles("#open-document", { name: "zero.cadworkbench.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(doc)) });
    const r = await response;
    let body = {}; try { body = await r.json(); } catch (_) { /* non-JSON error */ }
    return { status: r.status(), body };
  }
  const api = async (path, data) => { const r = await page.request.post(base + path, { data }); return { status: r.status(), body: await r.json() }; };
  for (const [name, op] of ZERO_LENGTH) {
    await t.test(name + "_ZERO_LENGTH_ENTRY_POINTS", async () => {
      const fx = await setup(sketch({ P: [-4, 3], Q: [6, 3], S0: [2, 1], S1: [6, 1], Z0: [1, 0], Z1: [1, 5] }, { S: ["S0", "S1"], ZX: ["Z0", "Z1"] }, {}, {}, [], op + "\n" + ZERO_DOCS));
      const sk = (await session()).sketch;
      near(len(sk, "ZX"), 5);
      const crafted = fx.crafted.history.find((n) => n.op === "sketch").params.points;
      assert.deepEqual(crafted.Z1, crafted.Z0);
      const degenerate = /^line 'ZX' is degenerate$/, collapsed = /^line 'ZX' would collapse to zero length$/;
      const expect = async (drive, pattern) => { let r; await rejectsUnchanged(async () => (r = await drive())); assert.match(why(r), pattern); return r; };
      // (a) open the crafted native file through the Open control
      await expect(() => openFile(fx.crafted), degenerate);
      // (b) create a zero-length line with the Line tool
      await expect(() => runTool({ action: "line", points: [[1, 0], [1, 0]] }), /^line 'l\d+' is degenerate$|^line endpoints coincide$/);
      // (c) edit: a coincident constraint that collapses the axis/path
      await expect(() => constrainUI("coincident", "Z0 Z1", {}), collapsed);
      // (d) the HTTP API: open, line create and drag
      await expect(() => api("/api/document/open", { document: fx.crafted }), degenerate);
      await expect(() => api("/api/sketch", { action: "line", a: [1, 0], b: [1, 0] }), /^line 'l\d+' is degenerate$/);
      await expect(() => api("/api/sketch", { action: "drag", id: "Z1", u: sk.points.Z0[0], v: sk.points.Z0[1] }), collapsed);
      // (e) replay: Undo / Redo rebuild a stored history holding the zero-length entity
      for (const stack of ["undo", "redo"]) {
        accepted(await openFile(fx[stack]));
        await expect(() => press("#" + stack, "/api/session/" + stack), degenerate);
        await expect(() => api("/api/session/" + stack, {}), degenerate);
      }
    });
  }
  await t.test("CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_TEXT_TEXT_ON_PATH", async () => {
    await setup(SEED);
    let before = (await session()).sketch;
    accepted(await runTool({ action: "arc_center_point", points: [[0, 0], [10, 0], [-10, 0]], values: { ccw: true } }));
    let after = (await session()).sketch;
    const [arc] = Object.keys(fresh(before, after).arcs);
    assert.ok(after.arcs[arc].samples_uv.every((p) => Math.abs(Math.hypot(...p) - 10) <= 1e-9 && p[1] >= -1e-9));
    before = after;
    accepted(await runTool({ action: "text_on_path", values: { text: "AB", height: 2, path: arc } }));
    after = (await session()).sketch;
    const [[textId, text]] = Object.entries(fresh(before, after).texts);
    assert.deepEqual([text.text, text.mode, text.path], ["AB", "path", arc]);
    // Each glyph's placement frame, fitted from the font glyph onto the saved outline (test_f1_rows.glyph_frames).
    const frames = (await (await page.request.post(base + "/__f1/glyphs", { data: {} })).json())[textId];
    assert.deepEqual(frames.map((f) => f.char), ["A", "B"]);
    assert.ok(dist(frames[0].origin, [10, 0]) <= 1e-9, "first glyph origin " + frames[0].origin);
    for (const f of frames) {
      assert.ok(f.residual <= 1e-9, "glyph " + f.char + " residual " + f.residual);
      const r = Math.hypot(...f.origin), radial = f.origin.map((c) => c / r);
      assert.ok(Math.abs(r - 10) <= 1e-3, "glyph " + f.char + " baseline origin radius " + r);
      assert.ok(Math.abs(Math.hypot(...f.x) - 1) <= 1e-9);
      assert.ok(Math.abs(radial[0] * f.x[0] + radial[1] * f.x[1]) <= 1e-2, "baseline tangent " + f.x);
      assert.ok(-(radial[0] * f.y[0] + radial[1] * f.y[1]) > 0.99, "glyph up " + f.y);
    }
    const [seed] = Object.keys(after.points).filter((id) => dist(after.points[id], [-100, -100]) <= TOL);
    await rejectsUnchanged(async () => {
      const r = await runTool({ action: "text_on_path", values: { text: "AB", height: 2, path: seed } });
      assert.match(errorText(r), /text path must be a line, arc, or spline/); return r;
    });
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
      const panel = await page.locator("#combine-target").isVisible();
      await mouseClick("#combine-apply");
      await page.waitForTimeout(1000);
      page.off("request", watch);
      assert.equal(sent, false, "a real click on disabled combine must not send a request");
      assert.equal(await page.locator("#combine-apply").isDisabled(), true, "combine-apply must stay disabled after the click");
      assert.equal(await page.locator("#combine-target").isVisible(), panel, "a real click on disabled combine must not change the panel");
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
