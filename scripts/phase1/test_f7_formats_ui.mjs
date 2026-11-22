import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const index = fs.readFileSync(new URL("./static/index.html", import.meta.url), "utf8");
const source = fs.readFileSync(new URL("./static/exchange-ui.js", import.meta.url), "utf8");

test("DWG is selectable for export and accepted/routed by Open", () => {
  const select = index.match(/<select id="export-format"[^>]*>([\s\S]*?)<\/select>/)[1];
  assert.match(select, /<option value="dwg">DWG<\/option>/);
  const picker = index.match(/<input id="open-document"[^>]*>/)[0];
  assert.match(picker, /accept="[^"]*\.dwg(?:,|")/);
  const routing = index.match(/const isExchange = (\/.*?\/i)\.test\(file.name\);/)[1];
  assert.equal(vm.runInNewContext(`${routing}.test("original.DWG")`), true);
});

test("choosing DWG posts format dwg to the export API", async () => {
  const elements = new Map();
  const get = (id) => {
    if (!elements.has(id)) elements.set(id, {
      value: "", files: [], children: [], listeners: {}, textContent: "",
      classList: { toggle() {} },
      addEventListener(event, fn) { this.listeners[event] = fn; },
      replaceChildren(...children) { this.children = children; this.value = children[0]?.value || ""; },
    });
    return elements.get(id);
  };
  const document = { getElementById: get, createElement: () => ({ value: "" }), querySelectorAll: () => [] };
  const window = { addEventListener() {} };
  const requests = [];
  vm.runInNewContext(source, { window, console });
  window.WorkbenchExchange.mount({
    document, window,
    THREE: { Group: class { children = []; add() {} remove() {} } },
    scene: { add() {} },
    post: async (path, data) => {
      requests.push(JSON.parse(JSON.stringify({ path, data })));
      return { path: "/saved.dwg", size: 1, sha256: "hash" };
    },
    show() {}, translate: (key) => key, isBusy: () => false, setBusy() {},
  });
  get("export-format").value = "dwg";
  get("export-path").value = "/saved.dwg";
  await get("export-submit").listeners.click();
  assert.deepEqual(requests, [{ path: "/api/export", data: { format: "dwg", path: "/saved.dwg", sketch: "" } }]);
});
