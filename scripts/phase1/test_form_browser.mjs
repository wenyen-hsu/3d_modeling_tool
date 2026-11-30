import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { createWriteStream } from "node:fs";
import { homedir } from "node:os";
import { createRequire } from "node:module";
import path from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import test from "node:test";
import Form from "./static/form.js";
import { expectedFormFailureMessage } from "./test_form_status_oracle.mjs";

const ROOT = fileURLToPath(new URL("../../", import.meta.url));
const ROWS = [
  ["CMD-CV-CMDP-CV-CONSTRUCTION-AND-SELECTION-SELECTION-FILTERS-T-SPLINE-BODY", "T-Spline Bodies filter", "filter"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-BEVEL-EDGE", "Bevel Edge", "bevel_edge"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-BRIDGE", "Bridge", "bridge"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-CREASE-UNCREASE", "Crease / Uncrease", "crease"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-CYLINDRIFY", "Cylindrify", "cylindrify"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-EDIT-BY-CURVE", "Edit by Curve", "edit_by_curve"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-EDIT-FORM", "Edit Form", "edit_form"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-ERASE-AND-FILL", "Erase and Fill", "erase_fill"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-FILL-HOLE", "Fill Hole", "fill_hole"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-FLATTEN", "Flatten", "flatten"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-FREEZE-UNFREEZE", "Freeze / Unfreeze", "freeze"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-INSERT-EDGE", "Insert Edge", "insert_edge"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-INSERT-POINT", "Insert Point", "insert_point"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-INTERPOLATE", "Interpolate", "interpolate"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-MATCH", "Match", "match"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-MERGE-EDGE", "Merge Edge", "merge_edge"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-PULL", "Pull", "pull"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-SLIDE-EDGE", "Slide Edge", "slide_edge"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-SMOOTH", "Smooth", "smooth"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-STRAIGHTEN", "Straighten", "straighten"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-SUBDIVIDE", "Subdivide", "subdivide"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-THICKEN", "Thicken", "thicken"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-UNWELD-EDGES", "Unweld Edges", "unweld"],
  ["CMD-SU-CMDP-SU-SURFACE-FORM-MESH-FORM-T-SPLINE-MODIFY-WELD-VERTICES", "Weld Vertices", "weld"],
  ["CMD-SU-CONVERT-BREP-FACE-TO-T-SPLINE", "BRep face → T-spline", "form_from_brep_face"],
  ["CMD-SU-CONVERT-QUAD-MESH-TO-T-SPLINE", "Quad mesh → T-spline", "form_from_quad_mesh"],
  ["CMD-SU-CONVERT-T-SPLINE-TO-BREP", "T-spline → BRep", "form_to_brep"],
  ["CMD-SU-FINISH-FORM", "Finish Form", "form_finish"],
  ["CMD-SU-FORM-BOX", "Box", "form_box"],
  ["CMD-SU-FORM-CYLINDER", "Cylinder", "form_cylinder"],
  ["CMD-SU-FORM-FACE", "Face", "form_face"],
  ["CMD-SU-FORM-PIPE", "Pipe", "form_pipe"],
  ["CMD-SU-FORM-PLANE", "Plane", "form_plane"],
  ["CMD-SU-FORM-QUADBALL", "Quadball", "form_quadball"],
  ["CMD-SU-FORM-SPHERE", "Sphere", "form_sphere"],
  ["CMD-SU-FORM-TORUS", "Torus", "form_torus"],
  ["CMD-SU-T-SPLINE-FROM-SKETCH-EXTRUDE", "Sketch Extrude", "form_sketch_extrude"],
  ["CMD-SU-T-SPLINE-FROM-SKETCH-LOFT", "Sketch Loft", "form_sketch_loft"],
  ["CMD-SU-T-SPLINE-FROM-SKETCH-REVOLVE", "Sketch Revolve", "form_sketch_revolve"],
  ["CMD-SU-T-SPLINE-FROM-SKETCH-SWEEP", "Sketch Sweep", "form_sketch_sweep"],
];

const BOX = {
  vertices: [[14, 0, 0], [14, 10, 0], [14, 10, 10], [14, 0, 10], [24, 0, 0], [24, 10, 0], [24, 10, 10], [24, 0, 10]],
  faces: [[3, 2, 1, 0], [4, 5, 6, 7], [4, 7, 3, 0], [1, 2, 6, 5], [1, 5, 4, 0], [3, 7, 6, 2]],
};
const INVALID = {
  form_box: [{ length: 0 }, "length: must be positive"],
  form_cylinder: [{ sides: 2 }, "sides: integer 3..128 required"],
  form_face: [{ points: [] }, "face: expected three or four points"],
  form_pipe: [{ path: [] }, "path: requires at least two points"],
  form_plane: [{ width: 0 }, "width: must be positive"],
  form_quadball: [{ radius: 0 }, "radius: must be positive"],
  form_sphere: [{ latitude: 1 }, "latitude: integer 2..128 required"],
  form_torus: [{ major_radius: .1 }, "torus: major_radius must exceed minor_radius"],
  form_sketch_extrude: [{ distance: 0 }, "distance: must be finite and nonzero"],
  form_sketch_loft: [{ scale: 0 }, "scale: must be positive"],
  form_sketch_revolve: [{ segments: 1 }, "segments: integer 3..128 required"],
  form_sketch_sweep: [{ path: [] }, "path: requires at least two points"],
  form_from_quad_mesh: [{ faces: [[0, 1, 2]] }, "quad mesh: all faces must be quads"],
  form_from_brep_face: [{ face_id: 99 }, "face sampler: face_uv_grid: face index out of range"],
  form_to_brep: [{}, "conversion: open form cannot become a solid"],
  form_finish: [{}, "form_finish references missing form id ''"],
  bevel_edge: [{ width: .5 }, "width: must be in (0,0.5)"],
  bridge: [{ segments: 0 }, "segments: integer 1..32 required"],
  crease: [{ edges: [] }, "edges: selection required"],
  uncrease: [{ edges: [] }, "edges: selection required"],
  cylindrify: [{ radius: 0 }, "radius: must be positive"],
  edit_by_curve: [{ falloff: 2 }, "falloff: must be in [0,1]"],
  edit_form: [{ vertex_ids: [99] }, "vertex selection: index out of range"],
  erase_fill: [{ face_ids: [0, 1, 2, 3, 4, 5] }, "erase_fill: selected union must be a disk"],
  fill_hole: [{ mode: "bad" }, "fill_hole: mode must be single or quad_fan"],
  flatten: [{ vertex_ids: [0, 1] }, "vertex selection: requires at least 3"],
  freeze: [{ vertex_ids: [99] }, "vertex selection: index out of range"],
  unfreeze: [{ vertex_ids: [99] }, "vertex selection: index out of range"],
  insert_edge: [{ t: 1 }, "t: must be in (0,1)"],
  insert_point: [{ t: 0 }, "t: must be in (0,1)"],
  interpolate: [{ iterations: 0 }, "iterations: integer 1..100 required"],
  match: [{ edge_id: 99 }, "match: edge_polyline: edge index out of range"],
  merge_edge: [{ chain_b: [0, 1, 3] }, "boundary: chain lengths must match"],
  pull: [{ vertex_ids: [99] }, "vertex selection: index out of range"],
  slide_edge: [{ t: 1 }, "t: must be in (-1,1)"],
  smooth: [{ factor: 0 }, "factor: must be in (0,1]"],
  straighten: [{ vertex_ids: [0, 1] }, "vertex selection: requires at least 3"],
  subdivide: [{ face_ids: [99] }, "face selection: index out of range"],
  thicken: [{ thickness: 0 }, "thickness: must be finite and nonzero"],
  unweld: [{ edges: [[0, 1]] }, "unweld: requires interior edges"],
  weld: [{ tolerance: .1 }, "weld: vertices exceed tolerance"],
};
const VALID = {
  bevel_edge: { edges: [[0, 1]], width: .1 },
  bridge: { loop_a: [0, 1, 3, 2], loop_b: [0, 3, 2, 1], segments: 2 },
  crease: { edges: [[0, 1]] }, uncrease: { edges: [[0, 1]] },
  cylindrify: { vertex_ids: [0, 1, 2, 3], radius: 2 },
  edit_by_curve: { vertex_ids: [0, 1, 2], curve: [[14, 0, 1], [24, 0, 1]], falloff: .2 },
  edit_form: { vertex_ids: [0], translate: [-1, 0, 0] },
  erase_fill: { face_ids: [0] }, fill_hole: { boundary_vertex: 6 },
  flatten: { vertex_ids: [0, 1, 2, 3, 4, 5, 6, 7, 8], plane: { origin: [0, 0, 1], normal: [0, 0, 1] } },
  freeze: { vertex_ids: [0] }, unfreeze: { vertex_ids: [0] }, interpolate: { iterations: 3 },
  match: { vertex_ids: [0, 1], edge_id: 0 }, merge_edge: { chain_a: [1, 3], chain_b: [0, 2] },
  pull: { vertex_ids: [0] }, slide_edge: { edge: [5, 6], t: .2 }, smooth: { vertex_ids: [0], factor: .2 },
  straighten: { vertex_ids: [0, 1, 2] }, thicken: { thickness: .5 }, unweld: { edges: [[1, 4]] },
  weld: { vertex_ids: [0, 1], tolerance: 11 },
  form_from_quad_mesh: BOX, form_from_brep_face: { face_id: 0, nu: 3, nv: 4 },
  form_sketch_revolve: { axis_origin: [14, 0, 0], axis_dir: [0, 1, 0] },
};

class NotRunnable extends Error {}

async function startViewer(directory) {
  const home = path.join(directory, "server-home");
  await mkdir(home, { recursive: true });
  const script = "import sys;sys.path.insert(0,'scripts/phase1');import viewer;viewer.SESSION.reset();server=viewer.ThreadingHTTPServer(('127.0.0.1',0),viewer.Handler);print(server.server_address[1],flush=True);server.serve_forever()";
  const log = createWriteStream(path.join(directory, "server.log"));
  const child = spawn(process.env.FORM_PYTHON || path.join(homedir(), ".venvs/as002-py312/bin/python"), ["-u", "-c", script], {
    cwd: ROOT, env: { ...process.env, HOME: home, XDG_CONFIG_HOME: path.join(home, "config") }, stdio: ["ignore", "pipe", "pipe"],
  });
  child.stderr.pipe(log);
  const lines = createInterface({ input: child.stdout });
  try {
    const port = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("Viewer startup timed out; see server.log")), 45000);
      lines.once("line", (line) => { clearTimeout(timer); resolve(Number(line)); });
      child.once("error", (error) => { clearTimeout(timer); reject(error); });
      child.once("exit", (code) => { clearTimeout(timer); reject(new Error(`Viewer exited at startup: ${code}`)); });
    });
    assert.ok(Number.isInteger(port) && port > 0, "Viewer did not report a free port");
    return { child, log, lines, url: `http://127.0.0.1:${port}` };
  } catch (error) { child.kill(); lines.close(); log.end(); throw error; }
}

async function main() {
  const git = (...args) => execFileSync("git", args, { cwd: ROOT, encoding: "utf8" }).trim();
  assert.equal(git("status", "--porcelain"), "", "Commit changes before collecting SHA-specific evidence");
  const sha = git("rev-parse", "HEAD");
  const pushedRef = process.env.FORM_PUSHED_REF || "@{upstream}";
  assert.equal(git("rev-parse", pushedRef), sha, "Push HEAD before collecting evidence");
  const manifestPath = process.env.FORM_CAPABILITY_MANIFEST || path.join(homedir(), "memory/devin_745886/files/fusion-capabilities/core-convergence/next-blocked-groups.json");
  const manifest = JSON.parse(await readFile(manifestPath, "utf8"));
  assert.deepEqual(ROWS.map(([id]) => id), manifest.groups.find((g) => g.name === "Form/T-spline foundation").member_ids);
  const directory = process.env.FORM_EVIDENCE_DIR || path.join(homedir(), "work/form-evidence", sha);
  await mkdir(directory, { recursive: true });
  const reportPath = path.join(directory, "browser.json");
  const report = { sha, pushed_ref: pushedRef, browser: "Google Chrome", browser_version: null, headed: true, display: ":0", started_at: new Date().toISOString(),
    manifest: manifestPath, interaction_policy: "All mutations via visible UI; observations from DOM, UI-triggered responses and Save downloads only.",
    rows: Object.fromEntries(ROWS.map(([id, name]) => [id, { name, valid: null, invalid: null, result: "not_run", reason: "Not reached yet" }])) };
  const persist = () => writeFile(reportPath, JSON.stringify(report, null, 2) + "\n");
  await persist();
  let server, browser;
  try {
    server = await startViewer(directory);
    report.viewer_url = server.url;
    const { chromium } = createRequire(import.meta.url)("playwright");
    browser = await chromium.launch({ ...(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : { channel: "chrome" }), headless: false, env: { ...process.env, DISPLAY: ":0" },
      args: ["--no-sandbox", "--disable-dev-shm-usage", "--enable-unsafe-swiftshader", "--use-gl=angle", "--use-angle=swiftshader"] });
    report.browser_version = browser.version();
    const context = await browser.newContext({ viewport: { width: 1440, height: 1100 }, deviceScaleFactor: 1, acceptDownloads: true });
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    const consoleErrors = [];
    page.on("pageerror", (error) => consoleErrors.push(error.message));
    let model = null;
    const requests = [];
    page.on("request", (request) => {
      if (request.method() === "POST" && new URL(request.url()).pathname === "/api/form") requests.push(request.postDataJSON());
    });
    const idle = () => page.waitForFunction(() => !document.getElementById("save-document").disabled && !document.getElementById("form-apply").disabled);
    async function clickResponse(endpoint, action) {
      const responsePromise = page.waitForResponse((r) => new URL(r.url()).pathname === endpoint && r.request().method() === "POST", { timeout: 120000 });
      await action();
      const response = await responsePromise, payload = await response.json();
      await idle();
      if (payload.forms) model = payload;
      return { http_status: response.status(), payload };
    }
    async function snapshot() {
      const downloadPromise = page.waitForEvent("download");
      const response = await clickResponse("/api/document/save", () => page.locator("#save-document").click());
      const download = await downloadPromise;
      const document = JSON.parse(await readFile(await download.path(), "utf8"));
      await download.delete();
      assert.equal(response.http_status, 200);
      assert.equal(document.integrity.digest, response.payload.integrity.digest);
      const forms = await page.locator("#form-active option").evaluateAll((options) => options.filter((option) => option.value).length);
      const bodies = await page.locator("#body-list button").count();
      assert.equal(forms, model.forms.length); assert.equal(bodies, model.bodies.length);
      return { digest: document.integrity.digest, form_count: forms, body_count: bodies,
        active_form_id: model.active_form_id, active_body_id: model.active_body_id };
    }
    async function reset() {
      await clickResponse("/api/session/reset", () => page.locator("#reset").click());
      await page.locator("#form-selection-filter").uncheck();
      assert.equal(model.forms.length, 0);
    }
    async function choose(command) {
      const category = Form.CREATE.includes(command) ? "create" : Form.MODIFY.includes(command) ? "modify" : "convert";
      if (!Form[category.toUpperCase()].includes(command)) throw new NotRunnable(`No visible toolbar command: ${command}`);
      if (await page.locator(`#form-${category} option[value="${command}"]`).count() !== 1) throw new NotRunnable(`Toolbar does not expose ${command}`);
      await page.locator(`#form-${category}`).selectOption(command);
      await page.locator("#form-command").waitFor({ state: "visible" });
    }
    async function fill(params) {
      for (const [key, value] of Object.entries(params)) {
        const selector = key === "vertex_ids" ? "#form-vertex-ids" : `#form-param-${key}`;
        if (await page.locator(selector).count() !== 1) throw new NotRunnable(`The visible Form panel does not expose parameter ${key}`);
        const raw = typeof value === "object" ? JSON.stringify(value) : String(value);
        await page.locator(selector).fill(raw);
      }
    }
    async function apply(command, params = {}, expectedError = null) {
      if (command !== "form_finish") { await choose(command); await fill(params); }
      const requestStart = requests.length;
      const response = await clickResponse("/api/form", () => page.locator(command === "form_finish" ? "#form-finish" : "#form-apply").click());
      const status = await page.locator("#form-status").innerText();
      const expected = expectedError
        ? await page.evaluate(({ command, error }) => {
          return window.WorkbenchUI.t("form.failed", {
            command: { $message: `form.${command}` }, error,
          });
        }, { command, error: expectedFormFailureMessage(await page.evaluate(() => window.WorkbenchUI.getLocale()), expectedError) })
        : `Completed: ${Form.NAMES[command][0]}`;
      assert.equal(status, expected);
      assert.equal(response.http_status, expectedError ? 400 : 200);
      if (expectedError) assert.equal(response.payload.error, expectedError);
      else {
        assert.ok(response.payload.ok);
        for (const form of model.forms) assert.ok(form.mesh.indices.length > 0);
      }
      return { status, http_status: response.http_status, requests: requests.slice(requestStart) };
    }
    async function create(command, params = {}) { await apply(command, params); return model.active_form_id; }
    async function select(formId) {
      const result = await clickResponse("/api/form", () => page.locator("#form-active").selectOption(formId));
      assert.equal(result.http_status, 200); assert.equal(model.active_form_id, formId);
    }
    async function fixture(command, invalid) {
      if (command.startsWith("form_sketch_")) {
        const result = await clickResponse("/api/session/apply", () => page.locator('button[data-op="sketch"]').click());
        assert.equal(result.http_status, 200); assert.ok(model.sketch);
      } else if (command === "form_finish") {
        if (!invalid) await create("form_box");
      } else if (command === "form_to_brep") await create(invalid ? "form_plane" : "form_box");
      else if (command === "filter") await create("form_box");
      else if (command === "fill_hole") await create("form_from_quad_mesh", { ...BOX, faces: BOX.faces.slice(0, -1) });
      else if (["bridge", "merge_edge"].includes(command)) {
        const first = await create("form_plane", { divisions: [1, 1] });
        const other = command === "bridge"
          ? await create("form_face", { points: [[14, 0, 10], [14, 10, 10], [24, 10, 10], [24, 0, 10]] })
          : await create("form_plane", { origin: [24, 0, 0], divisions: [1, 1] });
        await select(first);
        return { ...VALID[command], form_id_b: other };
      } else if (command === "cylindrify") await create("form_cylinder", { sides: 4 });
      else if (command === "slide_edge") await create("form_plane", { divisions: [3, 2] });
      else if (command === "unweld") await create("form_plane", { divisions: [2, 1] });
      else if (["match", "weld"].includes(command)) await create("form_plane", { divisions: [1, 1] });
      else if (["edit_by_curve", "flatten", "straighten", "thicken"].includes(command)) await create("form_plane");
      else if (Form.MODIFY.includes(command)) await create("form_box");
      return VALID[command] || {};
    }
    async function screenshot(filename) {
      const destination = path.join(directory, filename);
      await page.locator("#form-panel").scrollIntoViewIfNeeded();
      await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      await page.screenshot({ path: destination });
      return destination;
    }
    async function worldClick(point) {
      const box = Form.bounds(model.scene_bbox || model.bbox, model.forms);
      const sub = (a, b) => a.map((x, i) => x - b[i]);
      const dot = (a, b) => a.reduce((sum, x, i) => sum + x * b[i], 0);
      const norm = (a) => { const length = Math.hypot(...a); return a.map((x) => x / length); };
      const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
      const center = box.min.map((x, i) => (x + box.max[i]) / 2), size = Math.max(Math.hypot(...sub(box.max, box.min)), 1);
      const position = center.map((x, i) => x + [.9, .7, 1.15][i] * size);
      const forward = norm(sub(center, position)), right = norm(cross(forward, [0, 1, 0])), up = cross(right, forward);
      const delta = sub(point, position), depth = dot(delta, forward), tangent = Math.tan(Math.PI / 8);
      const canvas = await page.locator("#view canvas").boundingBox();
      assert.ok(canvas, "Viewport is not visible");
      const x = canvas.x + canvas.width * (1 + dot(delta, right) / (depth * tangent * canvas.width / canvas.height)) / 2;
      const y = canvas.y + canvas.height * (1 - dot(delta, up) / (depth * tangent)) / 2;
      await page.mouse.click(x, y);
      return { x, y, world_point: point };
    }
    async function runCase(id, command, kind) {
      const invalid = kind === "invalid";
      const result = { result: "failed", status: null, screenshot: null };
      try {
        await reset();
        const params = await fixture(command, invalid);
        result.before = await snapshot();
        const steps = [];
        if (command === "filter") {
          await page.locator("#form-selection-filter").check();
          const start = requests.length;
          if (invalid) {
            const box = model.bodies[0].mesh.bbox;
            result.click = await worldClick(box.min.map((x, i) => (x + box.max[i]) / 2));
            await page.waitForFunction(() => document.getElementById("form-status").textContent.includes("solid picks ignored"));
            assert.equal(requests.length, start, "Filtered solid click must not issue a form or solid selection");
          } else {
            const box = model.forms[0].stats.bbox;
            await clickResponse("/api/form", async () => { result.click = await worldClick(box[0].map((x, i) => (x + box[1][i]) / 2)); });
            assert.deepEqual(requests.at(-1), { action: "select", form_id: model.active_form_id, filter: "tspline_body" });
          }
          result.status = await page.locator("#form-status").innerText();
          assert.ok(result.status.startsWith(invalid ? "T-Spline Bodies filter: solid picks ignored." : "Selected form "));
          result.requests = requests.slice(start);
          result.invalid_semantics = invalid ? "Solid pick rejected by the visible checkbox filter; no selection request is sent." : undefined;
        } else {
          const commands = command === "crease" ? ["crease", "uncrease"] : command === "freeze" ? ["freeze", "unfreeze"] : [command];
          for (const cmd of commands) {
            const overrides = invalid ? INVALID[cmd][0] : {};
            const step = await apply(cmd, { ...params, ...overrides }, invalid ? INVALID[cmd][1] : null);
            if (commands.length > 1) step.screenshot = await screenshot(`${id}.${kind}.${cmd}.png`);
            steps.push({ command: cmd, ...step });
          }
          result.steps = steps;
          result.status = steps.map((step) => step.status).join(" / ");
          if (!invalid && command.startsWith("form_sketch_")) {
            const node = model.history.at(-1);
            assert.ok(Array.isArray(node.params.profile) && node.params.profile.length >= 4, "Sketch profile must be copied into the form history node");
            result.sketch_profile_copied = true;
          }
        }
        result.after = await snapshot();
        result.digest_changed = result.before.digest !== result.after.digest;
        if (invalid || command === "filter") {
          assert.equal(result.after.digest, result.before.digest, "Rejected commands and transient selections must preserve the document digest");
          assert.equal(result.after.form_count, result.before.form_count); assert.equal(result.after.body_count, result.before.body_count);
        } else assert.ok(result.digest_changed, "Successful modeling command must change document history");
        if (!invalid && command === "form_to_brep") {
          assert.equal(result.after.form_count, result.before.form_count - 1);
          assert.equal(result.after.body_count, result.before.body_count + 1);
          assert.ok(model.volume > 0);
        }
        result.result = "passed";
      } catch (error) {
        result.error = error.stack;
        if (error instanceof NotRunnable) { result.result = "not_run"; result.reason = error.message; }
        result.status = await page.locator("#form-status").innerText().catch(() => null);
      }
      result.screenshot = await screenshot(`${id}.${kind}.png`).catch((error) => { result.screenshot_error = error.message; result.result = "failed"; return null; });
      return result;
    }
    const initial = page.waitForResponse((r) => new URL(r.url()).pathname === "/api/session");
    await page.goto(server.url);
    model = await (await initial).json();
    await page.locator("#form-apply").waitFor({ state: "visible" });
    await idle();
    for (const [id, name, command] of ROWS) {
      const row = { name, valid: await runCase(id, command, "valid"), invalid: await runCase(id, command, "invalid") };
      row.result = [row.valid, row.invalid].some((r) => r.result === "not_run") ? "not_run"
        : row.valid.result === "passed" && row.invalid.result === "passed" ? "passed" : "failed";
      if (row.result === "not_run") row.reason = [row.valid.reason, row.invalid.reason].filter(Boolean).join("; ");
      report.rows[id] = row;
      await persist();
      console.log(`${row.result.toUpperCase()} ${id}\n  valid: ${row.valid.status}\n  invalid: ${row.invalid.status}`);
    }
    report.console_errors = consoleErrors;
    report.counts = { passed: Object.values(report.rows).filter((r) => r.result === "passed").length,
      failed: Object.values(report.rows).filter((r) => r.result === "failed").length,
      not_run: Object.values(report.rows).filter((r) => r.result === "not_run").length };
    if (report.counts.passed !== 40 || consoleErrors.length) process.exitCode = 1;
  } catch (error) { report.error = error.stack; process.exitCode = 1; }
  finally {
    for (const row of Object.values(report.rows)) if (row.reason === "Not reached yet") row.reason = report.error || "Run interrupted before this row";
    report.finished_at = new Date().toISOString(); await persist();
    await browser?.close();
    if (server) { server.lines.close(); server.child.kill(); server.log.end(); }
  }
  const cases = Object.values(report.rows).flatMap((row) => [row.valid, row.invalid]);
  const passed = cases.filter((item) => item?.result === "passed").length;
  const failed = cases.filter((item) => item?.result === "failed").length;
  console.log(`FORM_BROWSER_CASES passed=${passed} failed=${failed} not_run=${cases.length - passed - failed}`);
  console.log(`Evidence: ${reportPath}\n${JSON.stringify(report.counts || {})}`);
}

if (process.env.NODE_TEST_CONTEXT) {
  test("Form Chrome evidence inventory covers the 40 capability rows and all command variants", () => {
    assert.equal(ROWS.length, 40); assert.equal(new Set(ROWS.map(([id]) => id)).size, 40);
    const commands = ROWS.map(([, , command]) => command);
    for (const command of [...Form.CREATE, ...Form.CONVERT, ...Form.MODIFY.filter((c) => !["uncrease", "unfreeze"].includes(c)), "form_finish"]) {
      assert.ok(commands.includes(command), command); assert.ok(INVALID[command], command);
    }
    assert.equal(commands.filter((command) => command === "filter").length, 1);
    assert.ok(INVALID.uncrease); assert.ok(INVALID.unfreeze);
  });
} else await main();
