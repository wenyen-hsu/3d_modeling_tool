import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { readFileSync, mkdirSync, mkdtempSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join, resolve } from "node:path";
import { homedir } from "node:os";
import { fileURLToPath } from "node:url";
import test from "node:test";
import vm from "node:vm";

const require = createRequire(import.meta.url);
const root = dirname(fileURLToPath(import.meta.url));
const html = readFileSync(join(root, "static/index.html"), "utf8");
const window = {};
vm.runInNewContext(readFileSync(join(root, "static/sketch-tools.js"), "utf8"), { window });
vm.runInNewContext(readFileSync(join(root, "static/ui-i18n.js"), "utf8"), { window });
const { specs, fields, buildCommand } = window.SketchTools;
const plain = (value) => JSON.parse(JSON.stringify(value));

test("every HTTP sketch action has a grouped toolbar button and bilingual label/hint/fields", () => {
  const source = readFileSync(join(root, "viewer.py"), "utf8").split("SKETCH_TOOL_ACTIONS = {")[1].split("\n}")[0];
  const actions = [...source.matchAll(/^    "([a-z_]+)":/gm)].map((m) => m[1]);
  assert.ok(actions.length >= 44);
  assert.deepEqual(Object.keys(specs).sort(), [...actions, "line", "circle", "spline"].sort());
  for (const action of Object.keys(specs)) {
    assert.match(html, new RegExp('<button[^>]*data-sketch-tool="' + action + '"[^>]*data-i18n="workbench.tool_' + action + '"'));
    for (const locale of ["en", "zh-TW"]) {
      const keys = window.WorkbenchUI.getMessageKeys("workbench", locale);
      assert.ok(keys.includes("tool_" + action), locale + ": " + action);
      assert.ok(keys.includes("hint_" + action), locale + ": hint " + action);
      for (const name of [...(specs[action][1] || []), ...(specs[action][2] || [])]) {
        assert.ok(keys.includes("sketch_field_" + name), locale + ": " + name);
      }
    }
  }
  for (const locale of ["en", "zh-TW"]) {
    const keys = window.WorkbenchUI.getMessageKeys("workbench", locale);
    for (const [, , choices] of Object.values(fields).filter(([type]) => type === "select")) {
      for (const choice of choices) assert.ok(keys.includes("sketch_field_" + choice));
    }
  }
  assert.match(html, /<details class="sketch-menu">/);
  assert.match(html, /LineDashedMaterial/);
  assert.match(html, /centerlines\.has\(id\)/);
});

test("tool commands preserve degree angles, numeric/point/entity arguments and reject empty/invalid input", () => {
  assert.deepEqual(plain(buildCommand("rectangle_three_point", [[1, 2], [5, 2], [5, 7]], {})),
    { action: "rectangle_three_point", a: [1, 2], b: [5, 2], third: [5, 7] });
  assert.deepEqual(plain(buildCommand("pattern_circular", [[0, 0]], { ids: "l1, a1", count: "3", total_angle: "180" })),
    { action: "pattern_circular", center: [0, 0], ids: ["l1", "a1"], count: 3, total_angle: 180 });
  assert.deepEqual(plain(buildCommand("move_copy", [], { ids: "l1", translation: "2,3", rotation: 90, copy: true })).translation, [2, 3]);
  assert.deepEqual(plain(buildCommand("change_parameters", [], { entity_id: "t1", parameter: "text", value: "<CAD>" })).params, { text: "<CAD>" });
  assert.equal(buildCommand("conic", [[0, 0], [3, 0], [2, 2]], { rho: "0.7" }).rho, 0.7);
  assert.equal(buildCommand("circle", [[0, 0], [3, 4]], {}).radius, 5);
  assert.deepEqual(plain(buildCommand("text_frame", [[0, 0], [10, 5]], { text: "CAD", height: 3 })).frame, [[0, 0], [10, 5]]);
  for (const [action, points, values, message] of [
    ["line", [], {}, /invalid_points/],
    ["line", [[0, 0], [NaN, 0]], {}, /invalid_points/],
    ["fillet", [], {}, /missing_entities/],
    ["conic", [[0, 0], [1, 0], [1, 1]], { rho: 1 }, /invalid_parameters/],
    ["polygon_edge", [[0, 0], [1, 0]], { sides: 3.5 }, /invalid_parameters/],
    ["offset", [], { ids: "l1", distance: "" }, /invalid_parameters/],
    ["move_copy", [], { ids: "l1", translation: "1,no" }, /invalid_parameters/],
    ["change_parameters", [], { entity_id: "c1", value: "bad" }, /invalid_parameters/],
  ]) assert.throws(() => buildCommand(action, points, values), message);
});

test("browser: all 49 sketch actions, exact-curve selection and slot extrusion", { timeout: 360000 }, async (t) => {
  const { chromium } = require("playwright");
  const THREE = require("three");
  const evidence = process.env.EVIDENCE_DIR || join(homedir(), "evidence");
  mkdirSync(evidence, { recursive: true });
  const isolated = mkdtempSync(join(evidence, "sketch-ui-home-"));
  const config = join(isolated, "config");
  mkdirSync(config);
  const python = process.env.PYTHON || "python3";
  const bootstrap = [
    "import sys",
    "sys.path.insert(0, " + JSON.stringify(root) + ")",
    "import viewer",
    "viewer._forbid_raw_kernel()",
    "viewer.SESSION.dag = viewer.HistoryDAG()",
    "sk = viewer._hist._sketch.empty_sketch()",
    "sk['points'] = {'seed0': [0., 0.], 'seed1': [60., 40.]}",
    "viewer.SESSION.apply('sketch', sk)",
    "server = viewer.ThreadingHTTPServer(('127.0.0.1', 0), viewer.Handler)",
    "print('READY ' + str(server.server_port), flush=True)",
    "server.serve_forever()",
  ].join("\n");
  const server = spawn(python, ["-u", "-c", bootstrap], {
    cwd: resolve(root, "../.."),
    env: { ...process.env, HOME: isolated, XDG_CONFIG_HOME: config },
    stdio: ["ignore", "pipe", "pipe"],
  });
  let serverLog = "";
  server.stdout.on("data", (data) => { serverLog += data; });
  server.stderr.on("data", (data) => { serverLog += data; });
  t.after(() => { server.kill("SIGTERM"); });
  const port = await new Promise((accept, reject) => {
    const timer = setTimeout(() => reject(new Error("Viewer startup timeout: " + serverLog)), 30000);
    server.once("error", reject);
    server.once("exit", (code) => reject(new Error("Viewer exited " + code + ": " + serverLog)));
    server.stdout.on("data", () => {
      const match = /READY (\d+)/.exec(serverLog);
      if (match) { clearTimeout(timer); accept(Number(match[1])); }
    });
  });
  const browser = await chromium.launch({
    headless: true,
    ...(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {}),
    args: ["--no-sandbox", "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
  });
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 } });
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  // Serve the exact import-map version locally so browser coverage does not require a CDN.
  const threeRoot = resolve(dirname(require.resolve("three")), "..");
  await page.route("https://cdn.jsdelivr.net/npm/three@0.170.0/**", async (route) => {
    const path = route.request().url().split("three@0.170.0/")[1];
    await route.fulfill({ body: readFileSync(join(threeRoot, path)), contentType: "application/javascript", headers: { "access-control-allow-origin": "*" } });
  });
  const base = "http://127.0.0.1:" + port;
  await page.goto(base);
  await page.waitForSelector("#view canvas");
  await page.waitForFunction(() => !document.getElementById("status-text").textContent.includes("Loading"));
  let mesh = await (await page.request.get(base + "/api/session")).json();

  async function choose(action) {
    const button = page.locator('[data-sketch-tool="' + action + '"]');
    const parent = button.locator("xpath=ancestor::details[@class='sketch-menu']");
    await parent.locator(":scope > summary").click();
    await button.locator("xpath=ancestor::details[1]").locator(":scope > summary").click();
    await button.click();
    assert.equal(await page.locator("#sketch-tool-panel").isVisible(), true);
  }
  async function param(name, value) {
    const input = page.locator('[data-sketch-param="' + name + '"]');
    if (typeof value === "boolean") await input.setChecked(value);
    else if (await input.evaluate((element) => element.tagName === "SELECT")) await input.selectOption(String(value));
    else await input.fill(String(value));
  }
  async function result(trigger) {
    const response = page.waitForResponse((r) => r.url().endsWith("/api/sketch") && r.request().method() === "POST");
    await trigger();
    const r = await response;
    const value = await r.json();
    await page.waitForFunction(() => !document.querySelector('[data-op="sketch"]').disabled);
    assert.equal(value.ok, true, JSON.stringify(value));
    mesh = value;
    return value.sketch;
  }
  const boundsStart = html.indexOf("function constructionPlaneVisualBounds(");
  const visualBounds = vm.runInNewContext(html.slice(boundsStart, html.indexOf("function fit(", boundsStart))
    + "\nconstructionPlaneVisualBounds");
  function screenPoint(uv, rect) {
    const xyz = Object.values(mesh.sketch?.points3 || {});
    let box = mesh.scene_bbox || mesh.bbox || { min: [0, 0, 0], max: [10, 10, 10] };
    if (xyz.length && (!mesh.faces || mesh.volume === 0)) box = {
      min: [0, 1, 2].map((i) => Math.min(...xyz.map((p) => p[i]))),
      max: [0, 1, 2].map((i) => Math.max(...xyz.map((p) => p[i]))),
    };
    const reference = mesh.scene_bbox || mesh.bbox;
    const planeSize = Math.max(40, 1.2 * Math.max(8, ...reference.max.map((value, i) => value - reference.min[i])));
    box = visualBounds(box, mesh.works?.planes, planeSize);
    const min = new THREE.Vector3().fromArray(box.min), max = new THREE.Vector3().fromArray(box.max);
    const center = min.clone().add(max).multiplyScalar(0.5);
    const size = Math.max(max.distanceTo(min), 1);
    const camera = new THREE.PerspectiveCamera(45, rect.width / rect.height, size / 200, size * 30);
    camera.position.copy(center).add(new THREE.Vector3(size * 0.9, size * 0.7, size * 1.15));
    camera.lookAt(center);
    camera.updateMatrixWorld();
    const plane = mesh.sketch?.plane || mesh.plane;
    const x = new THREE.Vector3().fromArray(plane.xdir).normalize();
    const y = new THREE.Vector3().crossVectors(new THREE.Vector3().fromArray(plane.normal).normalize(), x).normalize();
    const point = new THREE.Vector3().fromArray(plane.origin).addScaledVector(x, uv[0]).addScaledVector(y, uv[1]).project(camera);
    return { x: rect.x + (point.x + 1) * rect.width / 2, y: rect.y + (1 - point.y) * rect.height / 2 };
  }
  async function draw(action, points, values = {}) {
    await choose(action);
    for (const [name, value] of Object.entries(values)) await param(name, value);
    const rect = await page.locator("#view canvas").boundingBox();
    const screen = points.map((p) => screenPoint(p, rect));
    for (const p of screen.slice(0, -1)) await page.mouse.click(p.x, p.y);
    return result(() => page.mouse.click(screen.at(-1).x, screen.at(-1).y));
  }
  function near(actual, expected, tolerance = 0.12) {
    assert.ok(Math.abs(actual - expected) < tolerance, actual + " expected " + expected);
  }
  let sk = await draw("rectangle_three_point", [[2, 2], [12, 2], [12, 9]]);
  assert.equal(Object.keys(sk.lines).length, 4);
  const rectangleLines = Object.keys(sk.lines);
  sk = await draw("circle_three_point", [[20, 5], [17, 8], [14, 5]]);
  near(Object.values(sk.circles)[0].r, 3);
  sk = await draw("arc_center_point", [[25, 5], [29, 5], [25, 9]]);
  assert.equal(Object.keys(sk.arcs).length, 1);
  sk = await draw("polygon_edge", [[34, 2], [39, 2]], { sides: 5 });
  assert.equal(Object.keys(sk.lines).length, 9);
  sk = await draw("slot_overall", [[2, 15], [14, 15]], { width: 3 });
  assert.equal(Object.keys(sk.arcs).length, 3);
  sk = await draw("ellipse", [[20, 15], [25, 15], [20, 18]]);
  assert.equal(Object.keys(sk.ellipses).length, 1);
  sk = await draw("conic", [[29, 14], [38, 14], [34, 20]], { rho: 0.7 });
  assert.equal(Object.values(sk.conics)[0].rho, 0.7);
  sk = await draw("spline_fit", [[2, 24], [6, 28], [11, 23], [15, 27]]);
  assert.equal(Object.values(sk.splines)[0].kind, "fit");
  sk = await draw("text_frame", [[20, 24], [37, 30]], { text: "CAD", height: 4 });
  assert.ok(Object.values(sk.texts)[0].samples3[0].length > 3);
  await page.locator("#sketch-tool-cancel").click();
  await page.locator("#sketch-entity-ids").fill(rectangleLines.slice(0, 2).join(", "));
  await choose("fillet");
  assert.equal(await page.locator('[data-sketch-param="first"]').inputValue(), rectangleLines[0]);
  await param("radius", 1);
  sk = await result(() => page.locator("#sketch-tool-apply").click());
  assert.equal(Object.keys(sk.arcs).length, 4);
  await page.locator("#sketch-entity-ids").fill(Object.keys(sk.circles)[0]);
  await choose("pattern_rectangular");
  await param("nx", 2);
  await param("ny", 1);
  await param("dx", 9);
  await param("dy", 9);
  sk = await result(() => page.locator("#sketch-tool-apply").click());
  assert.equal(Object.keys(sk.circles).length, 2);
  const circleCenters = Object.values(sk.circles).map((circle) => sk.points[circle.center]);
  near(circleCenters[1][0] - circleCenters[0][0], 9);
  sk = await draw("centerline", [[1, 20], [40, 20]]);
  assert.equal(sk.centerlines.length, 1);
  await page.locator("#sketch-tool-cancel").click();
  const ellipseId = Object.keys(sk.ellipses)[0];
  await page.locator("#sketch-entity-ids").fill("");
  const pick = screenPoint(sk.ellipses[ellipseId].samples_uv[15], await page.locator("#view canvas").boundingBox());
  await page.mouse.click(pick.x, pick.y);
  assert.equal(await page.locator("#sketch-entity-ids").inputValue(), ellipseId);
  await choose("construction_toggle");
  sk = await result(() => page.locator("#sketch-tool-apply").click());
  assert.ok(sk.construction.includes(Object.keys(sk.ellipses)[0]));
  await page.locator("#sketch-tool-cancel").click();
  await page.screenshot({ path: join(evidence, "sketch-tools-en.png") });
  await page.selectOption("#workbench-locale", "zh-TW");
  await choose("conic");
  assert.equal(await page.locator("#sketch-tool-title").textContent(), "圓錐曲線");
  await page.screenshot({ path: join(evidence, "sketch-tools-zh-TW.png") });

  // Empty/local errors and rejected server commands must retain the sketch and entered points.
  const before = plain(mesh.sketch);
  await page.locator("#sketch-tool-apply").click();
  assert.match(await page.locator("#sketch-tool-error").textContent(), /UV/);
  await page.locator("#sketch-tool-points").fill("[[0,0],[0,0],[0,0]]");
  const rejected = page.waitForResponse((r) => r.url().endsWith("/api/sketch"));
  await page.locator("#sketch-tool-apply").click();
  assert.equal((await (await rejected).json()).ok, false);
  await page.waitForFunction(() => !document.querySelector('[data-op="sketch"]').disabled);
  assert.equal(await page.locator("#sketch-tool-points").inputValue(), "[[0,0],[0,0],[0,0]]");
  assert.deepEqual((await (await page.request.get(base + "/api/session")).json()).sketch, before);
  await page.locator("#sketch-tool-clear").click();
  await page.selectOption("#workbench-locale", "en");
  assert.equal(await page.locator("#sketch-tool-error").textContent(), "");
  assert.equal(await page.locator("#sketch-tool-title").textContent(), "Conic curve");
  await page.keyboard.press("Escape");
  assert.equal(await page.locator("#sketch-tool-panel").isVisible(), false);

  const covered = new Set();
  const screenshotNames = [];
  function point(actual, expected) {
    assert.equal(actual.length, expected.length);
    actual.forEach((value, i) => near(value, expected[i], 1e-7));
  }
  function additions(sketch, before, collection) {
    return Object.entries(sketch[collection]).filter(([id]) => !(id in before[collection]));
  }
  function endpoints(sketch, id) { return sketch.lines[id].map((pid) => sketch.points[pid]); }
  function length(sketch, id) { const [a, b] = endpoints(sketch, id); return Math.hypot(a[0]-b[0], a[1]-b[1]); }
  async function command(action, points = [], values = {}) {
    await choose(action);
    for (const [name, value] of Object.entries(values)) await param(name, value);
    if (points.length) await page.locator("#sketch-tool-points").fill(JSON.stringify(points));
    const submitted = page.waitForRequest((request) => request.url().endsWith("/api/sketch") && request.method() === "POST");
    const sketch = await result(() => page.locator("#sketch-tool-apply").click());
    assert.equal((await submitted).postDataJSON().action, action);
    return sketch;
  }
  async function action(name, points, values, verify) {
    let failure;
    await t.test("UI action: " + name, async () => {
      try {
        const before = plain(mesh.sketch);
        const sketch = await command(name, points, values);
        verify(sketch, before);
        covered.add(name);
      } catch (error) { failure = error; throw error; }
    });
    if (failure) throw failure;
    return mesh.sketch;
  }
  async function newSketch(bounds = [[-10, -10], [65, 45]], plane) {
    await page.keyboard.press("Escape");
    // Only the empty fixture is API-created; every tested tool and its prerequisites use the toolbar.
    const response = await page.request.post(base + "/api/session/apply", { data: { op: "sketch", args: {
      points: { seed0: bounds[0], seed1: bounds[1] }, lines: {}, circles: {}, constraints: [], parameters: {}, ...(plane ? { plane } : {}),
    } } });
    mesh = await response.json();
    assert.equal(mesh.ok, true, mesh.error);
    await page.reload();
    await page.waitForSelector("#view canvas");
    await page.waitForFunction(() => !document.getElementById("status-text").textContent.includes("Loading"));
  }
  async function fixtureLine(a, b) {
    const before = plain(mesh.sketch);
    const sketch = await command("line", [a, b]);
    return additions(sketch, before, "lines")[0][0];
  }
  async function renderedSelection(name, collection, id, index = 100) {
    await t.test("render/select: " + name, async () => {
      await page.keyboard.press("Escape");
      await page.locator("#sketch-entity-ids").fill("");
      const row = mesh.sketch[collection][id];
      assert.ok(row.samples3.length > 20);
      assert.ok(row.samples3.every((p) => p.length === 3 && p.every(Number.isFinite)));
      const pixel = screenPoint(row.samples_uv[index], await page.locator("#view canvas").boundingBox());
      await page.mouse.click(pixel.x, pixel.y);
      await page.waitForFunction((expected) => document.getElementById("sketch-entity-ids").value === expected, id);
      const nameOnDisk = "sketch-" + name.replaceAll(" ", "-") + ".png";
      await page.screenshot({ path: join(evidence, nameOnDisk) });
      screenshotNames.push(nameOnDisk);
    });
  }

  await newSketch();
  await action("line", [[0, 0], [3, 4]], {}, (sketch, before) => {
    const [[id]] = additions(sketch, before, "lines");
    near(length(sketch, id), 5, 1e-9);
    point(endpoints(sketch, id)[1], [3, 4]);
  });
  await action("midpoint_line", [[1, 2], [4, 6]], {}, (sketch, before) => {
    const [[id]] = additions(sketch, before, "lines");
    point(endpoints(sketch, id)[0], [-2, -2]);
    point(endpoints(sketch, id)[1], [4, 6]);
    assert.ok(sketch.constraints.some((c) => c.kind === "midpoint"));
  });
  await action("sketch_point", [[9, 7]], {}, (sketch, before) => {
    const rows = additions(sketch, before, "points");
    assert.equal(rows.length, 1);
    point(rows[0][1], [9, 7]);
  });
  for (const [name, points, corner, width, height] of [
    ["rectangle_two_point", [[0, 0], [6, 4]], [0, 0], 6, 4],
    ["rectangle_three_point", [[0, 0], [3, 4], [-1, 7]], [0, 0], 5, 5],
    ["rectangle_center", [[1, 2], [4, 4]], [-2, 0], 6, 4],
  ]) await action(name, points, {}, (sketch, before) => {
    const rows = additions(sketch, before, "lines");
    assert.equal(rows.length, 4);
    point(endpoints(sketch, rows[0][0])[0], corner);
    near(length(sketch, rows[0][0]), width, 1e-7);
    near(length(sketch, rows[1][0]), height, 1e-7);
  });

  await newSketch();
  for (const [name, points, values, center] of [
    ["circle", [[2, 3], [7, 3]], {}, [2, 3]],
    ["circle_center_diameter", [[2, 3]], { diameter: 10 }, [2, 3]],
    ["circle_two_point", [[-1, 2], [5, 10]], {}, [2, 6]],
    ["circle_three_point", [[6, 2], [1, 7], [-4, 2]], {}, [1, 2]],
  ]) await action(name, points, values, (sketch, before) => {
    const rows = additions(sketch, before, "circles");
    assert.equal(rows.length, 1);
    point(sketch.points[rows[0][1].center], center);
    near(rows[0][1].r, 5, 1e-7);
  });
  const tangentFirst = await fixtureLine([0, 0], [4, 0]);
  const tangentSecond = await fixtureLine([0, 0], [0, 3]);
  await action("circle_two_tangent", [], { first: tangentFirst, second: tangentSecond, radius: 2, tangent_sides: "1,-1" }, (sketch, before) => {
    const [[, row]] = additions(sketch, before, "circles");
    point(sketch.points[row.center], [2, 2]);
    near(row.r, 2, 1e-7);
  });
  const tangentThird = await fixtureLine([4, 0], [0, 3]);
  await action("circle_three_tangent", [], { first: tangentFirst, second: tangentSecond, third: tangentThird }, (sketch, before) => {
    const [[, row]] = additions(sketch, before, "circles");
    point(sketch.points[row.center], [1, 1]);
    near(row.r, 1, 1e-7);
  });

  await newSketch();
  for (const [name, points] of [
    ["arc_three_point", [[2, 0], [Math.SQRT2, Math.SQRT2], [0, 2]]],
    ["arc_center_point", [[0, 0], [2, 0], [0, 10]]],
  ]) await action(name, points, {}, (sketch, before) => {
    const rows = additions(sketch, before, "arcs");
    assert.equal(rows.length, 1);
    point(rows[0][1].samples_uv[128], [Math.SQRT2, Math.SQRT2]);
  });
  const tangentSource = await fixtureLine([-3, 0], [0, 0]);
  await action("arc_tangent", [[2, 2]], { source: tangentSource }, (sketch, before) => {
    const [[, row]] = additions(sketch, before, "arcs");
    point(sketch.points[row.center], [0, 2]);
    point(sketch.points[row.end], [2, 2]);
  });
  for (const [name, points, values, vertex, side] of [
    ["polygon_inscribed", [[1, 2]], { sides: 4, radius: 3, rotation: 90 }, [1, 5], 3*Math.SQRT2],
    ["polygon_circumscribed", [[0, 0]], { sides: 4, apothem: 2, rotation: 45 }, [2, 2], 4],
    ["polygon_edge", [[0, 0], [2, 0]], { sides: 4 }, [0, 0], 2],
  ]) await action(name, points, values, (sketch, before) => {
    const rows = additions(sketch, before, "lines");
    assert.equal(rows.length, 4);
    point(endpoints(sketch, rows[0][0])[0], vertex);
    rows.forEach(([id]) => near(length(sketch, id), side, 1e-7));
  });
  for (const [name, points] of [
    ["slot_center_to_center", [[0, 0], [6, 0]]],
    ["slot_overall", [[-1, 0], [7, 0]]],
    ["slot_center_point", [[3, 0], [6, 0]]],
  ]) await action(name, points, { width: 2 }, (sketch, before) => {
    const rows = additions(sketch, before, "arcs");
    assert.equal(rows.length, 2);
    assert.equal(additions(sketch, before, "lines").length, 2);
    const samples = rows.flatMap(([, row]) => row.samples_uv);
    near(Math.min(...samples.map((p) => p[0])), -1, 1e-7);
    near(Math.max(...samples.map((p) => p[0])), 7, 1e-7);
    near(Math.max(...samples.map((p) => p[1])), 1, 1e-7);
  });
  for (const [name, points] of [
    ["slot_arc_three_point", [[5, 0], [5/Math.SQRT2, 5/Math.SQRT2], [0, 5]]],
    ["slot_arc_center", [[0, 0], [5, 0], [0, 5]]],
  ]) await action(name, points, { width: 2 }, (sketch, before) => {
    const rows = additions(sketch, before, "arcs");
    assert.equal(rows.length, 4);
    point(rows[0][1].samples_uv[0], [6, 0]);
    const radii = rows.map(([, row]) => {
      const a = sketch.points[row.center], b = sketch.points[row.start];
      return Math.hypot(a[0]-b[0], a[1]-b[1]);
    }).sort((a, b) => a-b);
    point(radii, [1, 1, 4, 6]);
  });

  await newSketch();
  let ellipse;
  await action("ellipse", [[0, 0], [5, 0], [0, 3]], {}, (sketch, before) => {
    const [[id, row]] = additions(sketch, before, "ellipses");
    ellipse = id;
    near(row.minor_ratio, .6, 1e-9);
    point(row.samples_uv[64], [0, 3]);
  });
  await action("conic", [[-2, 0], [2, 0], [0, 4]], { rho: .7 }, (sketch, before) => {
    const [[, row]] = additions(sketch, before, "conics");
    assert.equal(row.rho, .7);
    point(row.samples_uv[128], [0, 2.8]);
  });
  for (const [name, points, kind, midpoint] of [
    ["spline", [[0, 0], [1, 2], [2, 0]], "fit", [1, 2]],
    ["spline_fit", [[0, 0], [1, 2], [2, 0]], "fit", [1, 2]],
    ["spline_control", [[0, 0], [0, 2], [2, 2], [2, 0]], "control", [1, 1.5]],
  ]) await action(name, points, name === "spline_control" ? {} : { closed: false }, (sketch, before) => {
    const [[, row]] = additions(sketch, before, "splines");
    assert.equal(row.kind, kind);
    point(row.samples_uv[Math.floor(row.samples_uv.length/2)], midpoint);
  });
  await action("text_frame", [[2, 3], [8, 6]], { text: "CAD", height: 10 }, (sketch, before) => {
    const [[, row]] = additions(sketch, before, "texts");
    assert.equal(row.mode, "frame");
    const samples = row.samples_uv.flat();
    assert.ok(samples.length > 10);
    assert.ok(samples.every(([x, y]) => x >= 2-1e-7 && x <= 8+1e-7 && y >= 3-1e-7 && y <= 6+1e-7));
  });
  const textPath = await fixtureLine([0, 10], [50, 10]);
  await action("text_on_path", [], { text: "CAD", path: textPath, height: 2 }, (sketch, before) => {
    const [[, row]] = additions(sketch, before, "texts");
    assert.equal(row.mode, "path");
    assert.equal(row.path, textPath);
    near(row.height, 2, 1e-9);
    assert.ok(row.samples_uv.flat().every(([x, y]) => x >= -1e-7 && x <= 50 && y >= 10-.1*row.height && y <= 10+row.height));
  });
  await action("construction_toggle", [], { ids: ellipse }, (sketch) => {
    assert.ok(sketch.construction.includes(ellipse));
    point(sketch.ellipses[ellipse].samples_uv[64], [0, 3]);
  });
  await action("centerline", [[0, -4], [8, -4]], {}, (sketch, before) => {
    const [[id]] = additions(sketch, before, "lines");
    assert.ok(sketch.centerlines.includes(id) && sketch.construction.includes(id));
    near(length(sketch, id), 8, 1e-9);
  });

  await newSketch();
  for (const [i, name, values, expectedLength] of [
    [0, "fillet", { radius: 2 }, null],
    [1, "chamfer_equal", { distance: 2 }, Math.sqrt(8)],
    [2, "chamfer_two_distance", { distance1: 2, distance2: 3 }, Math.sqrt(13)],
    [3, "chamfer_distance_angle", { distance: 2, angle: 30 }, 4/Math.sqrt(3)],
  ]) {
    const before = plain(mesh.sketch);
    const rectangle = await command("rectangle_two_point", [[i*20, 0], [i*20+10, 6]]);
    const [first, second] = additions(rectangle, before, "lines").map(([id]) => id);
    await action(name, [], { first, second, ...values }, (sketch, previous) => {
      if (name === "fillet") {
        const [[, row]] = additions(sketch, previous, "arcs");
        point(row.samples_uv[0], [8, 0]);
        point(row.samples_uv.at(-1), [10, 2]);
      } else {
        const rows = additions(sketch, previous, "lines");
        assert.equal(rows.length, 1);
        near(length(sketch, rows[0][0]), expectedLength, 1e-7);
      }
    });
  }

  await newSketch();
  const transformed = await fixtureLine([0, 0], [3, 4]);
  await action("offset", [], { ids: transformed, distance: 5 }, (sketch, before) => {
    const [[id]] = additions(sketch, before, "lines");
    point(endpoints(sketch, id)[0], [-4, 3]);
    near(length(sketch, id), 5, 1e-7);
  });
  await action("move_copy", [], { ids: transformed, translation: "3,4", rotation: 90, copy: true }, (sketch, before) => {
    const [[id]] = additions(sketch, before, "lines");
    point(endpoints(sketch, id)[0], [3, 4]);
    point(endpoints(sketch, id)[1], [-1, 7]);
  });
  await action("scale", [[0, 0]], { ids: transformed, factor: 2 }, (sketch) => point(endpoints(sketch, transformed)[1], [6, 8]));
  const axis = await fixtureLine([0, -10], [0, 10]);
  await action("mirror", [], { ids: transformed, axis }, (sketch, before) => {
    const [[id]] = additions(sketch, before, "lines");
    point(endpoints(sketch, id)[1], [-6, 8]);
  });
  await action("pattern_rectangular", [], { ids: transformed, nx: 2, ny: 2, dx: 10, dy: 20 }, (sketch, before) => {
    const rows = additions(sketch, before, "lines");
    assert.equal(rows.length, 3);
    point(endpoints(sketch, rows.at(-1)[0])[1], [16, 28]);
  });
  await action("pattern_circular", [[0, 0]], { ids: transformed, count: 3, total_angle: 180 }, (sketch, before) => {
    const rows = additions(sketch, before, "lines");
    assert.equal(rows.length, 2);
    point(endpoints(sketch, rows.at(-1)[0])[1], [-6, -8]);
  });
  const short = await fixtureLine([0, -5], [1, -5]);
  await fixtureLine([4, -7], [4, -3]);
  await action("extend", [], { entity_id: short, endpoint: "end" }, (sketch) => {
    assert.ok(sketch.lines[short]);
    point(endpoints(sketch, short)[1], [4, -5]);
  });
  let beforeCircle = plain(mesh.sketch);
  const withCircle = await command("circle", [[20, 5], [22, 5]]);
  const changedCircle = additions(withCircle, beforeCircle, "circles")[0][0];
  await action("change_parameters", [], { entity_id: changedCircle, parameter: "radius", value: 5 }, (sketch) => near(sketch.circles[changedCircle].r, 5, 1e-9));

  await newSketch([[-7, -4], [7, 4]]);
  await command("ellipse", [[0, 0], [5, 0], [0, 3]]);
  const originalEllipse = Object.keys(mesh.sketch.ellipses)[0];
  await fixtureLine([-5, 0], [5, 0]);
  let trimmedEllipse;
  await action("trim", [[0, 3]], { entity_id: originalEllipse }, (sketch, before) => {
    assert.equal(sketch.ellipses[originalEllipse], undefined);
    const [[id, row]] = additions(sketch, before, "ellipses");
    trimmedEllipse = id;
    assert.ok(row.start && row.end);
    point(row.samples_uv[128], [0, -3]);
    point(sketch.points[row.start], [-5, 0]);
    point(sketch.points[row.end], [5, 0]);
  });
  await renderedSelection("trimmed ellipse", "ellipses", trimmedEllipse);

  await newSketch([[-22, -2], [22, 42]]);
  await command("conic", [[-20, 0], [20, 0], [0, 40]], { rho: .75 });
  const originalConic = Object.keys(mesh.sketch.conics)[0];
  let brokenConic;
  await action("break_curve", [[-40/7, 180/7]], { entity_id: originalConic }, (sketch, before) => {
    assert.equal(sketch.conics[originalConic], undefined);
    const rows = additions(sketch, before, "conics");
    assert.equal(rows.length, 2);
    brokenConic = rows[0][0];
    near(rows[0][1].rho, 3/(3+Math.sqrt(7)), 1e-9);
    point(rows[0][1].samples_uv.at(-1), [-40/7, 180/7]);
    point(rows[1][1].samples_uv[0], [-40/7, 180/7]);
  });
  await renderedSelection("broken conic", "conics", brokenConic);

  await newSketch([[-6, -4], [18, 8]]);
  await command("ellipse", [[0, 0], [5, 0], [0, 3]]);
  const blendEllipse = Object.keys(mesh.sketch.ellipses)[0];
  const blendLine = await fixtureLine([12, 6], [16, 6]);
  let blendId;
  await action("blend_curve", [], { first: blendEllipse, second: blendLine, first_endpoint: "end", second_endpoint: "start" }, (sketch, before) => {
    const [[id, row]] = additions(sketch, before, "splines");
    blendId = id;
    assert.equal(row.kind, "blend");
    point(row.samples_uv[0], [5, 0]);
    point(row.samples_uv.at(-1), [12, 6]);
    const p = row.points.map((pid) => sketch.points[pid]);
    const d = p[1].map((v, i) => 5*(v-p[0][i]));
    const dd = p[2].map((v, i) => 20*(v-2*p[1][i]+p[0][i]));
    point(d.map((v) => v/Math.hypot(...d)), [0, 1]);
    near((d[0]*dd[1]-d[1]*dd[0])/Math.hypot(...d)**3, 5/9, 1e-9);
  });
  await renderedSelection("ellipse blend", "splines", blendId, 80);
  const cylinderResponse = await page.request.post(base + "/api/session/apply", { data: { op: "cylinder", args: { radius: 3, height: 10 } } });
  const cylinder = await cylinderResponse.json();
  assert.equal(cylinder.ok, true, cylinder.error);
  const sourceBody = cylinder.active_body_id;
  const projectionPlane = { origin: [0, 0, 5], normal: [0, 0, 1], xdir: [1, 0, 0] };
  for (const name of ["project", "intersect"]) {
    await newSketch([[-5, -5], [5, 5]], projectionPlane);
    await action(name, [], { sources: JSON.stringify([{ kind: "body", body_id: sourceBody }]), linked: true }, (sketch) => {
      assert.equal(Object.keys(sketch.circles).length, 1);
      const row = Object.values(sketch.circles)[0];
      near(row.r, 3, 1e-10);
      point(sketch.points[row.center], [0, 0]);
      assert.equal(Object.values(sketch.projected)[0].mode, name);
      assert.equal(Object.values(sketch.projected)[0].linked, true);
      assert.ok(Object.values(sketch.circles3).every((c) => c.center[2] === 5));
    });
    await page.screenshot({ path: join(evidence, "sketch-" + name + ".png") });
  }
  assert.deepEqual([...covered].sort(), Object.keys(specs).sort());
  console.log("Browser action coverage: " + covered.size + "/" + Object.keys(specs).length);
  console.log("Exact-curve screenshots: " + screenshotNames.map((name) => join(evidence, name)).join(", "));

  // Start an independent empty sketch; create the closed slot with exact keyboard coordinates.
  await page.request.post(base + "/api/session/apply", { data: { op: "sketch", args: {
    points: { seed0: [0, 0], seed1: [30, 20] }, lines: {}, circles: {}, constraints: [], parameters: {},
  } } });
  await page.reload();
  await page.waitForSelector("#view canvas");
  await page.waitForFunction(() => !document.getElementById("status-text").textContent.includes("Loading"));
  await choose("slot_overall");
  await param("width", 4);
  await page.locator("#sketch-tool-points").fill("[[0,0],[20,0]]");
  sk = await result(() => page.locator("#sketch-tool-apply").click());
  assert.equal(Object.keys(sk.lines).length, 2);
  assert.equal(Object.keys(sk.arcs).length, 2);
  await page.locator("#sketch-tool-cancel").click();
  const extruded = page.waitForResponse((r) => r.url().endsWith("/api/session/apply"));
  await page.locator('[data-op="sketch_extrude"]').click();
  if (await page.locator("#profile-panel").count()) await page.locator("#profile-apply").click();
  const solid = await (await extruded).json();
  assert.equal(solid.ok, true, solid.error);
  near(solid.volume, (16 * 4 + Math.PI * 4) * 4, 0.4);
  assert.ok(solid.positions.length > 0);
  await page.waitForFunction(() => !document.querySelector('[data-op="sketch"]').disabled);
  await page.screenshot({ path: join(evidence, "sketch-slot-extrude.png") });
  await t.test("configuration rule and Theme Table controls change native geometry, density and color", async () => {
    await page.keyboard.press("Escape");
    async function api(path, data) {
      const response = await page.request.post(base + path, { data });
      const value = await response.json();
      assert.equal(value.ok, true, JSON.stringify(value));
      return value;
    }
    await api("/api/session/apply", { op: "box", args: { origin: [0, 0, 0], length: 20, width: 16, height: 12 } });
    const holed = await api("/api/session/apply", { op: "hole", args: {
      origin: [10, 8, 12], direction: [0, 0, -1], diameter: 4, depth: 6,
    } });
    const hole = holed.history.at(-1).id;
    await api("/api/parameters", { action: "add_configuration", id: "RULED", rows: [] });
    await api("/api/parameters", { action: "put_configuration_asset", kind: "material", id: "AL",
      value: { name: "Aluminum", density_kg_m3: 2700 } });
    await api("/api/parameters", { action: "put_configuration_asset", kind: "appearance", id: "BLUE",
      value: { color: "#2255AA" } });
    await page.reload();
    await page.waitForSelector("#view canvas");
    await page.locator("#parameters-panel > summary").click();
    await page.locator("#configuration-aspects-panel details").nth(0).locator("summary").click();
    await page.locator("#configuration-asset-kind").selectOption("rule");
    await page.locator("#configuration-asset-id").fill("SOLID");
    await page.locator("#configuration-asset-value").fill(JSON.stringify({ process: "configuration",
      suppressed: [hole], material_id: "AL", appearance_id: "BLUE" }));
    async function parameters(trigger) {
      const response = page.waitForResponse((r) => r.url().endsWith("/api/parameters") && r.request().method() === "POST");
      await trigger();
      const value = await (await response).json();
      assert.equal(value.ok, true, JSON.stringify(value));
      await page.waitForFunction(() => !document.getElementById("configuration-aspects-apply").disabled);
      return value;
    }
    await parameters(() => page.locator("#configuration-asset-save").click());
    await page.locator("#configuration-aspects-panel details").nth(1).locator("summary").click();
    await page.locator("#theme-table-id").fill("Finish");
    await page.locator("#theme-variant-id").fill("AL");
    await page.locator("#theme-variant-value").fill(JSON.stringify({ rule_id: "SOLID" }));
    await parameters(() => page.locator("#theme-variant-save").click());
    await page.locator("#aspect-configuration").selectOption("RULED");
    await page.locator("#aspect-themes").fill(JSON.stringify({ Finish: "AL" }));
    await parameters(() => page.locator("#configuration-aspects-apply").click());
    await page.screenshot({ path: join(evidence, "configuration-rule-drilled.png") });
    const configured = await parameters(() => page.locator("#configuration-active").selectOption("RULED"));
    near(configured.volume, 3840, 1e-6);
    near(configured.physical.part.mass_kg, 3840 * 2700 / 1e9, 1e-9);
    assert.deepEqual(configured.configuration_aspects.active.suppressed, [hole]);
    assert.equal(configured.configuration_aspects.active.appearance.color, "#2255AA");
    assert.match(await page.locator("#configuration-aspects-active").textContent(), /#2255AA/);
    await page.screenshot({ path: join(evidence, "configuration-rule-solid-blue.png") });
  });
  assert.deepEqual(errors, []);
  console.log("Screenshots: " + ["sketch-tools-en.png", "sketch-tools-zh-TW.png", "sketch-slot-extrude.png"].map((name) => join(evidence, name)).join(", "));
  console.log("Slot volume: " + solid.volume.toFixed(6) + " mm³");
  for (const mode of ["three_point", "center_start_end"]) {
    await t.test("dedicated arc create/edit/reject/cancel: " + mode, async () => {
      await newSketch([[-8, -8], [8, 8]]);
      const button = mode === "three_point" ? "#sk-arc-three" : "#sk-arc-center";
      const fill = async (points) => {
        for (let i = 0; i < 3; i++) for (const [j, axis] of ["u", "v"].entries()) {
          await page.locator(`#arc-${i}-${axis}`).fill(String(points[i][j]));
        }
      };
      await page.locator(button).click();
      await fill(mode === "three_point" ? [[5, 0], [0, 5], [-5, 0]] : [[0, 0], [5, 0], [-5, 0]]);
      let created = await result(() => page.locator("#arc-apply").click());
      const id = Object.keys(created.arcs)[0];
      near(created.arcs[id].circle[2], 5, 1e-6);
      await page.locator(button).click();
      await page.locator("#arc-edit").selectOption(id);
      await fill(mode === "three_point" ? [[6, 0], [0, 6], [-6, 0]] : [[0, 0], [6, 0], [-6, 0]]);
      created = await result(() => page.locator("#arc-apply").click());
      near(created.arcs[id].circle[2], 6, 1e-6);
      await page.locator(button).click();
      await page.locator("#arc-edit").selectOption(id);
      const before = JSON.stringify((await (await page.request.get(base + "/api/session")).json()).history);
      await fill([[0, 0], [0, 0], [0, 0]]);
      await page.locator("#arc-apply").click();
      await page.waitForFunction(() => document.getElementById("arc-error").textContent.length > 0);
      assert.equal(JSON.stringify((await (await page.request.get(base + "/api/session")).json()).history), before);
      await page.screenshot({ path: join(evidence, "dedicated-arc-" + mode + ".png") });
      await page.keyboard.press("Escape");
      assert.equal(await page.locator("#arc-panel").isVisible(), false);
      assert.equal(JSON.stringify((await (await page.request.get(base + "/api/session")).json()).history), before);
    });
  }
  await t.test("spatial sketch panel adds point/line and rejects coincident endpoints atomically", async () => {
    await page.keyboard.press("Escape");
    const empty = await (await page.request.post(base + "/api/sketch3d", { data: { action: "new" } })).json();
    assert.equal(empty.ok, true, JSON.stringify(empty));
    await page.reload();
    await page.waitForSelector("#view canvas");
    async function submit() {
      const response = page.waitForResponse((r) => r.url().endsWith("/api/sketch3d") && r.request().method() === "POST");
      await page.locator("#sk3d-add").click();
      const value = await (await response).json();
      await page.waitForFunction(() => !document.getElementById("sk3d-add").disabled);
      return value;
    }
    await page.locator("#sk3d-kind").selectOption("point");
    await page.locator("#sk3d-point").fill("2, 3, 4");
    const point = await submit();
    assert.equal(point.ok, true, JSON.stringify(point));
    assert.deepEqual(point.sketch3d.entities.at(-1).points, [[2, 3, 4]]);
    await page.locator("#sk3d-kind").selectOption("line");
    await page.locator("#sk3d-start").fill("0, 0, 0");
    await page.locator("#sk3d-end").fill("10, 0, 5");
    const line = await submit();
    assert.equal(line.ok, true, JSON.stringify(line));
    near(line.sketch3d.entities.at(-1).length, Math.sqrt(125), 1e-7);
    await page.locator("#sk3d-end").fill("0, 0, 0");
    const rejected = await submit();
    assert.equal(rejected.ok, false);
    const after = await (await page.request.get(base + "/api/session")).json();
    assert.deepEqual(after.history, line.history);
    assert.deepEqual(after.sketch3d, line.sketch3d);
    assert.deepEqual(after.undo_redo, line.undo_redo);
    assert.equal(await page.locator("#sk3d-status").getAttribute("data-state"), "error");
    assert.equal(await page.locator("#sk3d-end").inputValue(), "0, 0, 0");
    await page.screenshot({ path: join(evidence, "spatial-sketch-rejection.png") });
  });
  assert.deepEqual(errors, []);
});
