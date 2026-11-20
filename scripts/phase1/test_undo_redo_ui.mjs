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
