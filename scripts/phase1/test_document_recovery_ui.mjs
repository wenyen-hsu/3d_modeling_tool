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
    "workbench.document_status_recovered",
    "workbench.document_error_invalid_json",
    "workbench.document_error_backup_corrupt",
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
  assert.doesNotMatch(html, /JSON\.parse\(await file\.text\(\)\)/);
  assert.doesNotMatch(html, /JSON\.stringify\(documentData, null, 2\)/);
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
