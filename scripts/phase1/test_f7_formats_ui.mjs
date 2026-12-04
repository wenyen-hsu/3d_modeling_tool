import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const index = fs.readFileSync(new URL("./static/index.html", import.meta.url), "utf8");
const source = fs.readFileSync(new URL("./static/exchange-ui.js", import.meta.url), "utf8");

test("DWG, FBX and SAT are selectable for export; DWG is accepted/routed by Open", () => {
  const select = index.match(/<select id="export-format"[^>]*>([\s\S]*?)<\/select>/)[1];
  assert.match(select, /<option value="dwg">DWG<\/option>/);
  assert.match(select, /<option value="fbx">FBX<\/option>/);
  assert.match(select, /<option value="sat">SAT<\/option>/);
  const picker = index.match(/<input id="open-document"[^>]*>/)[0];
  assert.match(picker, /accept="[^"]*\.dwg(?:,|")/);
  const routing = index.match(/const isExchange = (\/.*?\/i)\.test\(file.name\);/)[1];
  assert.equal(vm.runInNewContext(`${routing}.test("original.DWG")`), true);
});

for (const format of ["dwg", "fbx", "sat"]) {
test(`choosing ${format.toUpperCase()} posts format ${format} to the export API`, async () => {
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
  get("export-format").value = format;
  get("export-path").value = `/saved.${format}`;
  await get("export-submit").listeners.click();
  assert.deepEqual(requests, [{ path: "/api/export", data: { format, path: `/saved.${format}`, sketch: "" } }]);
});
}

test("local catalog controls label samples honestly and dispatch validated catalog identities", async () => {
  assert.match(index, /id="catalog-entry"/);
  assert.match(index, /standard-dimension sample \(not supplier content\)/);
  assert.match(index, /SUP-PLATE-001 — local mock plate/);
  const options = index.match(/<select id="catalog-entry">([\s\S]*?)<\/select>/)[1];
  assert.match(options, /<option value="ISO-4017-M6x20">ISO-4017-M6x20<\/option>/);
  assert.match(options, /<option value="SUP-PLATE-001">SUP-PLATE-001<\/option>/);
  assert.ok(!options.includes("data-i18n"));
  assert.match(index, /<p class="hint" data-i18n="workbench.exchange_fastener_sample">/);
  const elements = new Map();
  const get = (id) => {
    if (!elements.has(id)) elements.set(id, {
      value: "", files: [], listeners: {}, textContent: "", classes: new Set(),
      classList: { toggle(name, value) { value ? get(id).classes.add(name) : get(id).classes.delete(name); } },
      addEventListener(event, fn) { this.listeners[event] = fn; },
    });
    return elements.get(id);
  };
  const document = { getElementById: get, querySelectorAll: () => [] };
  const window = { addEventListener() {} };
  const requests = [], shown = [];
  let error = null, busy = false;
  vm.runInNewContext(source, { window, console });
  window.WorkbenchExchange.mount({
    document, window, post: async (path, data) => {
      requests.push(JSON.parse(JSON.stringify({ path, data })));
      if (error) throw new Error(error);
      return { components: [data.id] };
    }, show: (data) => shown.push(data),
    translate: (key, params) => key + JSON.stringify(params),
    isBusy: () => busy, setBusy: (value) => { busy = value; },
  });
  get("catalog-entry").value = "ISO-4017-M6x20";
  get("link-component").value = "SCREW";
  get("catalog-host").value = "HOST";
  get("catalog-hole").value = "n3";
  get("link-x").value = "0";
  get("link-y").value = "0";
  get("link-z").value = "0";
  await get("catalog-insert").listeners.click();
  assert.deepEqual(requests[0], { path: "/api/assembly", data: {
    action: "insert_catalog_component", catalog_id: "iso4017-dimensions", version: "2022.1",
    source: "standard-dimension table", entry_id: "ISO-4017-M6x20", id: "SCREW",
    host_component: "HOST", hole_id: "n3", parent: "", origin: [0, 0, 0],
  } });
  assert.equal(shown.length, 1);
  get("catalog-entry").value = "SUP-PLATE-001";
  get("link-component").value = "MOCK";
  get("link-parent").value = "HOST";
  get("link-x").value = "40";
  await get("catalog-insert").listeners.click();
  assert.deepEqual(requests[1].data, {
    action: "insert_catalog_component", catalog_id: "local-mock-parts", version: "1",
    source: "local mock", entry_id: "SUP-PLATE-001", id: "MOCK",
    host_component: "HOST", hole_id: "n3", parent: "HOST", origin: [40, 0, 0],
  });
  error = "source unavailable: catalog source/version mismatch";
  await get("catalog-insert").listeners.click();
  assert.equal(shown.length, 2);
  assert.match(get("catalog-result").textContent, /source unavailable/);
  assert.ok(get("catalog-result").classes.has("error"));
  const count = requests.length;
  get("link-component").value = "";
  await get("catalog-insert").listeners.click();
  assert.equal(requests.length, count);
  get("link-component").value = "SCREW";
  get("catalog-entry").value = "ISO-4017-M6x20";
  get("catalog-hole").value = "";
  await get("catalog-insert").listeners.click();
  assert.equal(requests.length, count);
  get("catalog-hole").value = "n3";
  busy = true;
  await get("catalog-insert").listeners.click();
  assert.equal(requests.length, count);
});
