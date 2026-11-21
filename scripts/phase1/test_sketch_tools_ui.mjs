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

test("browser: point-picked sketch tools, error retention, selection prefill, patterns and slot extrusion", { timeout: 180000 }, async (t) => {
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
  function screenPoint(uv, rect) {
    const xyz = Object.values(mesh.sketch?.points3 || {});
    let box = mesh.scene_bbox || mesh.bbox || { min: [0, 0, 0], max: [10, 10, 10] };
    if (xyz.length && (!mesh.faces || mesh.volume === 0)) box = {
      min: [0, 1, 2].map((i) => Math.min(...xyz.map((p) => p[i]))),
      max: [0, 1, 2].map((i) => Math.max(...xyz.map((p) => p[i]))),
    };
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
  const solid = await (await extruded).json();
  assert.equal(solid.ok, true, solid.error);
  near(solid.volume, (16 * 4 + Math.PI * 4) * 4, 0.4);
  assert.ok(solid.positions.length > 0);
  await page.waitForFunction(() => !document.querySelector('[data-op="sketch"]').disabled);
  await page.screenshot({ path: join(evidence, "sketch-slot-extrude.png") });
  assert.deepEqual(errors, []);
  console.log("Screenshots: " + ["sketch-tools-en.png", "sketch-tools-zh-TW.png", "sketch-slot-extrude.png"].map((name) => join(evidence, name)).join(", "));
  console.log("Slot volume: " + solid.volume.toFixed(6) + " mm³");
});
