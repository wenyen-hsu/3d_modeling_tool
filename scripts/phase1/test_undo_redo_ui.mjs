import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import test from "node:test";
import vm from "node:vm";

const uiSource = readFileSync(
  fileURLToPath(new URL("./static/ui-i18n.js", import.meta.url)),
  "utf8"
);
const shortcutsSource = readFileSync(
  fileURLToPath(new URL("./static/history-shortcuts.js", import.meta.url)),
  "utf8"
);
const indexSource = readFileSync(
  fileURLToPath(new URL("./static/index.html", import.meta.url)),
  "utf8"
);

function loadUi() {
  const document = {
    documentElement: {
      getAttribute() { return null; },
      setAttribute() {},
    },
    getElementById() { return null; },
    querySelectorAll() { return []; },
  };
  const window = {
    document,
    navigator: { language: "en" },
    localStorage: { getItem() { return null; }, setItem() {} },
    fetch() { return Promise.resolve({ ok: true }); },
  };
  vm.runInNewContext(uiSource, { window });
  return window.WorkbenchUI;
}

function loadHistoryShortcuts() {
  const listeners = new Map();
  const document = {
    addEventListener(type, listener) { listeners.set(type, listener); },
    removeEventListener(type) { listeners.delete(type); },
  };
  const window = {};
  vm.runInNewContext(shortcutsSource, { window });
  return { api: window.WorkbenchHistory, document, listeners };
}

function keydown(listener, overrides = {}) {
  let prevented = false;
  listener({
    key: "z",
    ctrlKey: false,
    metaKey: false,
    shiftKey: false,
    altKey: false,
    target: { tagName: "DIV" },
    preventDefault() { prevented = true; },
    ...overrides,
  });
  return prevented;
}

test("Undo and Redo labels are localized and attached to timeline buttons", () => {
  const ui = loadUi();
  assert.match(indexSource, /id="undo"[^>]*data-i18n-title="workbench\.undo"/);
  assert.match(indexSource, /id="redo"[^>]*data-i18n-title="workbench\.redo"/);
  assert.equal(ui.t("workbench.undo"), "Undo");
  assert.equal(ui.t("workbench.redo"), "Redo");
  ui.setLocale("zh-TW");
  assert.equal(ui.t("workbench.undo"), "復原");
  assert.equal(ui.t("workbench.redo"), "重做");
});

test("undo/redo buttons follow availability and busy state", () => {
  const { api } = loadHistoryShortcuts();
  const undo = { disabled: true };
  const redo = { disabled: true };
  api.updateButtons(undo, redo, { can_undo: true, can_redo: false }, false);
  assert.equal(undo.disabled, false);
  assert.equal(redo.disabled, true);
  api.updateButtons(undo, redo, { can_undo: true, can_redo: true }, true);
  assert.equal(undo.disabled, true);
  assert.equal(redo.disabled, true);
});

test("busy state restores buttons and refreshes history and Press/Pull controls", () => {
  const busyStart = indexSource.indexOf("function setWorkbenchBusy(busy) {");
  const busyEnd = indexSource.indexOf("const operationMessages", busyStart);
  assert.ok(busyStart >= 0 && busyEnd > busyStart);
  const busySource = indexSource.slice(busyStart, busyEnd);

  assert.equal((indexSource.match(/let workbenchBusy = false;/g) || []).length, 1);
  assert.match(busySource, /workbenchBusy = !!busy/);
  assert.match(busySource, /busyButtonStates\.set\([\s\S]*?busyButtonStates\.delete/);
  assert.match(busySource, /updateHistoryButtons\(\);\s*renderPressPullPanel\(\);/);

  const showStart = indexSource.indexOf("function show(mesh) {");
  const showEnd = indexSource.indexOf("\n    function ", showStart + 1);
  const showSource = indexSource.slice(showStart, showEnd);
  assert.match(showSource, /cancelPressPull\(false\)/);
  assert.match(showSource, /updateHistoryButtons\(mesh\)/);
});

test("sketch pattern buttons recompute availability after opening or creating a sketch while busy", () => {
  const busyStart = indexSource.indexOf("function setWorkbenchBusy(busy) {");
  const busyEnd = indexSource.indexOf("const operationMessages", busyStart);
  const patternsStart = indexSource.indexOf("function renderSketchPatterns(mesh) {");
  const patternsEnd = indexSource.indexOf("function displaySketchPatternKind", patternsStart);
  assert.ok(busyStart >= 0 && busyEnd > busyStart);
  assert.ok(patternsStart >= 0 && patternsEnd > patternsStart);
  for (const initial of [{}, { faces: 6, sketch: null }]) {
    const buttons = ["mirror", "rect", "circ"].map(() => ({ disabled: false, closest() { return null; } }));
    const unrelated = { disabled: true, closest() { return null; } };
    const field = { value: "", closest() { return { setAttribute() {} }; } };
    const select = { value: "", replaceChildren() {}, appendChild() {} };
    const exchangeBusy = [];
    const context = {
      current: initial, workbenchBusy: false, geometryVerificationPending: false, busyButtonStates: new Map(), backupAvailable: false,
      documentRecoveryButton: {}, documentFileInput: field, sketchPatternPanel: { hidden: true },
      stepFileInput: field, stepExportScope: field, stepExportButton: field,
      document: {
        querySelectorAll(selector) { return selector === "[data-sketch-pattern]" ? buttons : [...buttons, unrelated]; },
        getElementById() { return field; },
      },
      skpat() { return select; }, Option: function () {}, localized() {}, sketchPatternLabels: {},
      renderBodies() {}, renderMeshBodies() {}, renderMeshTools() {}, updateJointControlDisabledState() {}, updateHistoryButtons() {}, renderPressPullPanel() {},
      renderHolePanel() {}, renderThreadPanel() {},
      exchangeUI: { setBusy(value) { exchangeBusy.push(value); } },
      kinematicsPanel: null,
    };
    vm.createContext(context);
    vm.runInContext(indexSource.slice(busyStart, busyEnd) + indexSource.slice(patternsStart, patternsEnd), context);
    const assertDisabled = (disabled) => buttons.forEach((button) => assert.equal(button.disabled, disabled));
    context.renderSketchPatterns(context.current);
    assertDisabled(true);
    context.setWorkbenchBusy(true);
    assert.equal(exchangeBusy.at(-1), true);
    context.current = { sketch: { patterns: {} } };
    context.renderSketchPatterns(context.current);
    assertDisabled(true);
    context.setWorkbenchBusy(false);
    assert.equal(exchangeBusy.at(-1), false);
    assertDisabled(false);
    assert.equal(unrelated.disabled, true);

    // A failed operation keeps the existing sketch available after busy ends.
    context.setWorkbenchBusy(true);
    assertDisabled(true);
    context.setWorkbenchBusy(false);
    assertDisabled(false);
    for (const mesh of [{ sketch: {}, assembly: { joints: [] } }, { sketch: null }]) {
      context.setWorkbenchBusy(true);
      context.current = mesh;
      context.renderSketchPatterns(mesh);
      context.setWorkbenchBusy(false);
      assertDisabled(true);
    }
  }
});

test("history and sketch/model actions cancel drafts after busy guards", () => {
  const assertGuardedCancellation = (startMarker, endMarker) => {
    const start = indexSource.indexOf(startMarker);
    const end = indexSource.indexOf(endMarker, start);
    assert.ok(start >= 0 && end > start, `handler exists: ${startMarker}`);
    const handler = indexSource.slice(start, end);
    assert.match(handler, /if \(workbenchBusy\) return;\s*cancelPressPull\(false\);\s*setWorkbenchBusy\(true\);/);
    assert.doesNotMatch(handler, /buildPressPullCommand\(/);
  };

  assertGuardedCancellation("async function runHistoryAction(action) {", '\n    document.getElementById("undo")');
  assertGuardedCancellation("async function sketchPost(body) {", "\n    async function constrain(kind)");
  assertGuardedCancellation('document.getElementById("replay").addEventListener("click", async () => {', "\n    document.getElementById(\"reset\")");
  assertGuardedCancellation('document.getElementById("reset").addEventListener("click", async () => {', "\n\n    let pointerDown");
});

test("keyboard shortcuts dispatch undo and redo when available", () => {
  const { api, document, listeners } = loadHistoryShortcuts();
  let busy = false;
  let canUndo = true;
  let canRedo = true;
  const calls = [];
  api.bindShortcuts({
    document,
    isBusy: () => busy,
    canUndo: () => canUndo,
    canRedo: () => canRedo,
    undo: () => calls.push("undo"),
    redo: () => calls.push("redo"),
  });
  const listener = listeners.get("keydown");

  assert.equal(keydown(listener, { ctrlKey: true }), true);
  assert.equal(keydown(listener, { metaKey: true, shiftKey: true }), true);
  assert.equal(keydown(listener, { key: "y", ctrlKey: true }), true);
  assert.deepEqual(calls, ["undo", "redo", "redo"]);

  canUndo = false;
  assert.equal(keydown(listener, { ctrlKey: true }), false);
  canUndo = true;
  busy = true;
  assert.equal(keydown(listener, { ctrlKey: true }), false);
  assert.deepEqual(calls, ["undo", "redo", "redo"]);
});

test("keyboard shortcuts preserve native editing in inputs and contenteditable", () => {
  const { api, document, listeners } = loadHistoryShortcuts();
  const calls = [];
  api.bindShortcuts({
    document,
    isBusy: () => false,
    canUndo: () => true,
    canRedo: () => true,
    undo: () => calls.push("undo"),
    redo: () => calls.push("redo"),
  });
  const listener = listeners.get("keydown");

  for (const tagName of ["INPUT", "TEXTAREA", "SELECT"]) {
    assert.equal(keydown(listener, { ctrlKey: true, target: { tagName } }), false);
  }
  const content = {
    tagName: "DIV",
    isContentEditable: true,
    getAttribute() { return null; },
  };
  assert.equal(keydown(listener, { metaKey: true, target: content }), false);
  assert.equal(keydown(listener, { ctrlKey: true, altKey: true }), false);
  assert.deepEqual(calls, []);
});
