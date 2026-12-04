import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import test from "node:test";
import vm from "node:vm";

const root = new URL(".", import.meta.url);
const html = readFileSync(fileURLToPath(new URL("./static/index.html", root)), "utf8");
const i18n = readFileSync(fileURLToPath(new URL("./static/ui-i18n.js", root)), "utf8");

function loadMessages() {
  const document = {
    documentElement: {
      getAttribute() { return ""; },
      setAttribute() {},
    },
    getElementById() { return null; },
    querySelectorAll() { return []; },
  };
  const window = {
    document,
    navigator: { language: "en" },
    localStorage: { getItem() { return null; }, setItem() {} },
    CustomEvent: class CustomEvent {},
    dispatchEvent() {},
    fetch() { return Promise.resolve({ ok: true }); },
  };
  vm.runInNewContext(i18n, { window });
  return window.WorkbenchUI;
}

test("document bar wraps without clipping file controls", () => {
  const style = html.match(/<style>([\s\S]*?)<\/style>/)[1];
  assert.match(style, /#app\s*\{[^}]*grid-template-rows:\s*minmax\(30px, max-content\) auto 1fr 22px/);
  assert.match(style, /#docbar\s*\{[^}]*flex-wrap:\s*wrap/);
  assert.match(style, /#docbar\s*\{[^}]*padding:\s*4px 10px/);
  assert.match(style, /#docbar\s*>\s*\*\s*\{[^}]*flex-shrink:\s*0/);
  assert.doesNotMatch(style, /#docbar\s*\{[^}]*(?:overflow|height):/);
  assert.doesNotMatch(style, /#docbar\s*\{[^}]*overflow-x:/);
});

test("document controls and backup scope are bilingual", () => {
  const ui = loadMessages();
  for (const key of [
    "workbench.save_document",
    "workbench.recover_document",
    "workbench.document_backup_scope",
    "workbench.document_status_saved",
    "workbench.status_document_saved",
    "workbench.document_status_migrated",
    "workbench.document_status_verified",
    "workbench.document_status_replay_verified",
    "workbench.document_status_recovered",
    "workbench.document_error_invalid_json",
    "workbench.document_error_backup_corrupt",
    "workbench.geometry_verifying",
    "workbench.geometry_replaced",
    "workbench.geometry_replayed",
    "workbench.geometry_rejected",
    "workbench.document_error_geometry_verifying",
  ]) {
    const english = ui.t(key);
    ui.setLocale("zh-TW");
    const chinese = ui.t(key);
    assert.notEqual(english, key, `missing English translation: ${key}`);
    assert.notEqual(chinese, key, `missing Traditional Chinese translation: ${key}`);
    assert.notEqual(english, chinese, `locale strings should differ: ${key}`);
    ui.setLocale("en");
  }
});

test("unverified geometry polls authoritative status, blocks controls and hides provisional volume", () => {
  assert.match(html, /workbenchBusy = !!busy \|\| geometryVerificationPending/);
  assert.match(html, /verification.status === "unverified"/);
  assert.match(html, /fetch\("\/api\/document\/verification"\)/);
  assert.match(html, /show\(await finalResponse.json\(\)\)/);
  assert.match(html, /body.mesh.volume == null \? "—"/);
  assert.match(html, /mesh.volume == null \? "—"/);
  const ui = loadMessages();
  assert.equal(ui.documentFailureStatus({code: "geometry_verifying"}).params.message.$message, "workbench.document_error_geometry_verifying");
});

test("save downloads server response bytes and import posts raw file bytes", () => {
  assert.match(html, /id="save-document"/);
  assert.match(html, /id="open-document"/);
  assert.match(html, /id="recover-document"/);
  assert.match(html, /id="document-status" aria-live="polite"><span id="document-status-text"/);
  assert.ok(html.includes('fetch("/api/document/save", { method: "POST" })'));
  assert.match(html, /id="document-backup-scope"[^>]*tabindex="0"[^>]*data-i18n-title="workbench\.document_backup_scope"[^>]*data-i18n-aria-label="workbench\.document_backup_scope"/);
  assert.doesNotMatch(html, /id="document-backup-scope"[^>]*>Only the latest explicit Save/);
  assert.match(html, /#docbar \.backup-scope[\s\S]*?width: 18px/);
  assert.match(html, /new Blob\(\[responseBytes\]/);
  assert.match(html, /postRawDocument\("\/api\/document\/import", await file\.arrayBuffer\(\)\)/);
  const documentOpenHandler = html.match(/    document\.getElementById\("open-document"\)\.addEventListener\("change", async \(event\) => \{[\s\S]*?\n    \}\);/)[0];
  assert.doesNotMatch(documentOpenHandler, /JSON\.parse\(await file\.text\(\)\)/);
  assert.doesNotMatch(html, /JSON\.stringify\(documentData, null, 2\)/);
});

test("pending verification locks and polls, then shows localized replacement and rejection notices", async () => {
  for (const locale of ["en", "zh-TW"]) {
    const ui = loadMessages();
    ui.setLocale(locale);
    const notices = [];
    const busy = [];
    const requests = [];
    const context = {
      geometryVerificationPending: false, geometryVerificationPoll: null,
      setTimeout(fn) { context.next = fn; return 1; },
      setWorkbenchBusy() { busy.push(context.geometryVerificationPending); },
      setDocumentStatus(key, params) { notices.push(ui.t(key, params)); },
      async fetch(path) {
        requests.push(path);
        return {ok: true, async json() {
          return path.endsWith("verification") ? {status: "verified"}
            : {document_status: {state: "verified", geometry_verification: {status: "verified", notice_key: "geometry_replaced"}}};
        }};
      },
      show(mesh) { context.renderDocumentStatus(mesh.document_status); },
    };
    vm.createContext(context);
    const renderFrom = html.indexOf("    function renderDocumentStatus(status)");
    const pollFrom = html.indexOf("    function pollGeometryVerification()", renderFrom);
    const pollTo = html.indexOf("    function ", pollFrom + 20);
    vm.runInContext(html.slice(renderFrom, pollTo), context);
    context.renderDocumentStatus({state: "unverified", geometry_verification: {status: "unverified", notice_key: "geometry_verifying"}});
    assert.equal(context.geometryVerificationPending, true);
    assert.equal(busy.at(-1), true);
    assert.equal(notices.at(-1), ui.t("workbench.geometry_verifying"));
    await context.next();
    assert.deepEqual(requests, ["/api/document/verification", "/api/session"]);
    assert.equal(context.geometryVerificationPending, false);
    assert.equal(busy.at(-1), false);
    assert.equal(notices.at(-1), ui.t("workbench.geometry_replaced"));
    context.renderDocumentStatus({state: "verified", name: "Honest", feature_count: 10, checksum: "abc", geometry_verification: {status: "verified", source: "history_replay", replaced: true, mismatch: false, notice_key: null}});
    assert.equal(notices.at(-1), ui.t("workbench.document_status_replay_verified", {name: "Honest", features: 10, checksum: "abc"}));
    assert.equal(context.geometryVerificationPending, false);
    context.renderDocumentStatus({state: "rejected", geometry_verification: {status: "rejected", notice_key: "geometry_rejected"}});
    assert.equal(notices.at(-1), ui.t("workbench.geometry_rejected"));
  }
});

test("open, save, and recovery use busy guards and recovery requires a saved backup", () => {
  assert.match(html, /if \(workbenchBusy\) return;\s*setWorkbenchBusy\(true\);[\s\S]*?fetch\("\/api\/document\/save"/);
  assert.match(html, /if \(!file \|\| workbenchBusy\) return;/);
  assert.match(html, /if \(workbenchBusy \|\| !backupAvailable\) return;/);
  assert.match(html, /documentFileInput\.disabled = workbenchBusy;/);
  assert.match(html, /document\.getElementById\("document-name"\)\.disabled = workbenchBusy;/);
  assert.match(html, /fetch\("\/api\/document\/backup"\)/);
  assert.match(html, /documentRecoveryButton\.disabled = workbenchBusy \|\| !backupAvailable;/);
  assert.match(html, /post\("\/api\/document\/recover", \{\}\)/);
});

function openSceneHarness(loaded, failure = null) {
  const draws = [];
  const failures = [];
  const callouts = [];
  const oldGroup = {
    children: [{ modified: true }],
    traverse(visitor) { visitor(this); this.children.forEach(visitor); },
  };
  class Group {
    constructor() { this.children = []; }
    add(child) { this.children.push(child); }
  }
  class BufferGeometry {
    constructor() { this.attributes = {}; }
    setAttribute(key, value) { this.attributes[key] = value; return this; }
  }
  class Float32BufferAttribute {
    constructor(array) { this.array = array; }
  }
  class Line {
    constructor(geometry) { this.geometry = geometry; }
  }
  class Points extends Line {
    constructor(geometry) { super(geometry); this.isPoints = true; }
  }
  let open;
  const input = { addEventListener: (_event, listener) => { open = listener; } };
  const document = { getElementById: (id) => id === "open-document" ? input : {}, querySelectorAll: () => [] };
  const scene = { children: [oldGroup],
    remove(group) { this.children = this.children.filter((item) => item !== group); },
    add(group) { this.children.push(group); },
  };
  const noOp = () => {};
  const context = {
    document, scene, partGroup: oldGroup, current: { modified: true }, workbenchBusy: false,
    sketchEditorNodeId: null, sketchPick: [], camera: {}, controls: { update: noOp },
    renderer: { render() { draws.push({ group: context.partGroup, current: context.current, callouts: callouts.at(-1) }); } },
    THREE: { Group, BufferGeometry, Float32BufferAttribute, Line, LineBasicMaterial: class {}, Points, PointsMaterial: class {} },
    addSolid(group, positions) {
      const solid = { positions, geometry: new BufferGeometry(), userData: {} };
      group.add(solid);
      return solid;
    },
    cancelPressPull: noOp, cancelFeaturePanels: noOp, clearInterferenceResult: noOp,
    clearStaticInterferenceResult: noOp, clearSketchConstraintEditor: noOp,
    invalidateCreationPanels: noOp, clearArcPreview: noOp, closeCreationPanels: noOp,
    clearNativeAnalysis: noOp, window: { dispatchEvent: noOp }, CustomEvent: class {},
    selectionLogic: { createState: (state) => state }, filterState: {}, renderFilterControls: noOp,
    renderSolidPatternActiveBody: noOp, syncConstructionPlanePicker: noOp, constructionPickSlot: null,
    showSelectionOverlays: noOp, showSketch3d: noOp, exchangeUI: { update: noOp },
    kinematicsPanel: { update: noOp },
    formUI: { render: noOp, bounds: (box) => box },
    renderSheetMetal: noOp, renderFlatPatterns: (mesh, box) => box,
    renderParameters: noOp, renderConfigurations: noOp, renderSketchPatterns: noOp, renderArcTools: noOp,
    constructionPlaneVisualBounds: (box) => box, constructionPlaneSize: 100, sketchTextViews: [],
    renderBodies: noOp, renderMeshBodies: noOp, renderMeshTools: noOp, renderDocumentStatus: noOp, paintSelection: noOp,
    showPlane: noOp, showWorks: noOp, showSketch: noOp, renderSketchConstraints: noOp,
    fit: noOp, renderSelectionReadout: noOp, renderHistory: noOp, updateHistoryButtons: noOp,
    renderLinkAndStackPanels: noOp,
    renderThreadCallout: (mesh) => callouts.push(mesh.thread_callouts || []),
    planeText: {}, statusText: {}, setText: noOp, operationLabel: () => "test", localized: noOp,
    renderWorkbenchState: noOp, setStatus: noOp,
    setWorkbenchBusy: (busy) => { context.workbenchBusy = busy; },
    postRawDocument: async (url, bytes) => {
      assert.equal(url, "/api/document/import");
      assert.equal(bytes, "saved bytes");
      if (failure) throw failure;
      return loaded;
    },
    surfaceFailure: (...args) => failures.push(args), refreshBackupMetadata: async () => {},
  };
  const functions = ["clearPartGroup", "geometryStatus", "show", "showLoadedDocument", "renderScene"]
    .map((name) => html.match(new RegExp(`    function ${name}\\([^]*?\\n    \\}`))[0]).join("\n");
  const listener = html.match(/    document\.getElementById\("open-document"\)\.addEventListener\("change", async \(event\) => \{[\s\S]*?\n    \}\);/)[0];
  vm.runInNewContext(`${functions}\n${listener}`, context);
  return { context, draws, failures, oldGroup, scene,
    open: () => open({ target: { files: [{ name: "saved.cadworkbench.json", size: 12, arrayBuffer: async () => "saved bytes" }], value: "saved.cadworkbench.json" } }),
  };
}

for (const empty of [false, true]) {
  test(`Open immediately rebuilds and paints ${empty ? "empty" : "saved"} geometry and overlays without an animation tick`, async () => {
    const points = [1, 0, 0, 1, 0, 1];
    const loaded = {
      positions: empty ? [] : [1, 2, 3], indices: [], edges: [], active_body_id: "body-a",
      thread_overlays: empty ? [] : [{ points }],
      thread_callouts: empty ? [] : [{ designation: "M6x1" }],
      plane: { name: "XY" }, volume: empty ? 0 : 12, faces: empty ? 0 : 1,
      document_status: { name: "Saved", feature_count: 1, checksum: "saved" },
    };
    const harness = openSceneHarness(loaded);
    await harness.open();
    assert.equal(harness.context.current, loaded);
    assert.equal(harness.scene.children.includes(harness.oldGroup), false);
    assert.equal(harness.draws.length, 1);
    const draw = harness.draws[0];
    assert.equal(draw.current, loaded);
    assert.equal(draw.group, harness.scene.children[0]);
    assert.equal(draw.group.children[0].positions, loaded.positions);
    assert.equal(draw.callouts, loaded.thread_callouts);
    assert.equal(draw.group.children.length, empty ? 2 : 3);
    assert.equal(draw.group.children.at(-1).isPoints, true);
    if (!empty) assert.equal(draw.group.children[1].geometry.attributes.position.array, points);
    assert.equal(harness.context.workbenchBusy, false);
    assert.equal(harness.failures.length, 0);
  });
}

test("failed Open leaves the previous scene intact and does not draw rejected data", async () => {
  const harness = openSceneHarness(null, new Error("invalid document"));
  const previous = harness.context.current;
  await harness.open();
  assert.equal(harness.context.current, previous);
  assert.equal(harness.scene.children[0], harness.oldGroup);
  assert.equal(harness.draws.length, 0);
  assert.equal(harness.failures.length, 1);
  assert.equal(harness.context.workbenchBusy, false);
});
