import test from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import fs from "node:fs";
import vm from "node:vm";

const source = fs.readFileSync(new URL("./static/exchange-ui.js", import.meta.url), "utf8");
const index = fs.readFileSync(new URL("./static/index.html", import.meta.url), "utf8");
const i18n = fs.readFileSync(new URL("./static/ui-i18n.js", import.meta.url), "utf8");
const clone = (value) => JSON.parse(JSON.stringify(value));
const canvas = {
  id: "canvas-1", name: "Reference", image_sha256: "abc", image_base64: "aW1hZ2U=", mime: "image/png",
  width_px: 1000, height_px: 500, scale_mm_per_px: 0.1,
  origin: [0, 0, 0], plane: { xdir: [1, 0, 0], normal: [0, 0, 1] },
};
const payload = {
  history: [{ id: "sketch-1", op: "insert_svg", params: { name: "Part.svg" } }],
  works: { planes: { "world-xy": {}, "world-xz": {} } },
  bodies: [{ id: "body-1", mesh: { face_frames: [{ id: 0 }] } }], canvases: [],
};

function load(translateOverride = null, postOverride = null) {
  class Element {
    constructor() { this.value = ""; this.files = []; this.children = []; this.listeners = {}; this.textContent = ""; this.classes = new Set(); }
    classList = { toggle: (name, enabled) => enabled ? this.classes.add(name) : this.classes.delete(name) };
    replaceChildren(...children) { this.children = children; this.value = children[0]?.value || ""; }
    addEventListener(type, fn) { this.listeners[type] = fn; }
    async click() { return this.listeners.click(); }
  }
  class Group {
    children = [];
    add(child) { this.children.push(child); }
    remove(child) { this.children = this.children.filter((value) => value !== child); }
  }
  class Geometry {
    attributes = {};
    setAttribute(name, value) { this.attributes[name] = value; }
    setIndex(value) { this.index = value; }
    computeVertexNormals() {}
    dispose() { this.disposed = true; }
  }
  const textures = [];
  const THREE = {
    Group, BufferGeometry: Geometry,
    Float32BufferAttribute: class { constructor(array, size) { this.array = clone(array); this.itemSize = size; } },
    TextureLoader: class { load(url) { const texture = { url, dispose() { this.disposed = true; } }; textures.push(texture); return texture; } },
    MeshBasicMaterial: class { constructor(data) { Object.assign(this, data); } dispose() { this.disposed = true; } },
    Mesh: class { constructor(geometry, material) { Object.assign(this, { geometry, material, userData: {} }); } },
    DoubleSide: 2, SRGBColorSpace: "srgb",
  };
  const elements = new Map();
  const document = {
    getElementById(id) { if (!elements.has(id)) elements.set(id, new Element()); return elements.get(id); },
    createElement() { return new Element(); },
    querySelectorAll() { return [...elements.values()]; },
  };
  document.getElementById("export-format").value = "step";
  const listeners = new Map();
  const window = {
    addEventListener(type, fn) { listeners.set(type, fn); },
    FileReader: class { readAsDataURL(file) { this.result = "data:application/octet-stream;base64," + file.base64; this.onload(); } },
  };
  const context = vm.createContext({ window, console });
  vm.runInContext(source, context);
  const requests = [], shown = [], scene = new Group();
  let busy = false, error = null, locale = "en", mainStatus = null;
  const translate = (key, params = {}) => translateOverride
    ? translateOverride(locale, key, params)
    : locale + ":" + key + ":" + JSON.stringify(params);
  const api = window.WorkbenchExchange.mount({
    document, window, THREE, scene,
    post: async (path, data) => {
      requests.push({ path, data: clone(data) });
      if (error) throw error;
      if (postOverride) return postOverride(path, data);
      return path === "/api/export" ? { path: data.format === "usd" ? "/saved.usda" : "/saved.stl", size: 684, sha256: "hash" } : clone(payload);
    },
    show: (data) => { shown.push(data); api.update(data); },
    translate,
    isBusy: () => busy, setBusy: (value) => { busy = value; },
    setStatus: (key, params = {}) => { mainStatus = { key, params: clone(params) }; },
  });
  const get = document.getElementById.bind(document);
  api.update(clone(payload));
  return { api, get, requests, shown, scene, textures, window, listeners,
    mainStatus: () => mainStatus,
    mainStatusText: () => mainStatus ? translate(mainStatus.key, mainStatus.params) : "",
    setBusy: (value) => { busy = value; }, setError: (value) => { error = value; },
    setLocale: (value) => { locale = value; listeners.get("workbench:languagechange")(); } };
}

test("exchange controls are wired with stable ids and bilingual message keys", () => {
  const referenced = [...source.matchAll(/(?:get|file|number|point|options|status|run)\("([a-z]+-[a-z0-9-]+)"/g)].map((match) => match[1]);
  for (const id of referenced) assert.ok(index.includes('id="' + id + '"'), id);
  assert.match(index, /src="\/static\/exchange-ui.js"/);
  assert.match(index, /exchangeUI.update\(mesh\)/);
  assert.match(index, /WorkbenchExchange\.mount\(\{[\s\S]*?setStatus,\s*\}\);/);
  assert.match(index, /showSketch\(mesh.sketch\)/);
  assert.match(index, /canvasQuad\(canvas\)/);
  assert.match(index, /const referencePoints = \[\.\.\.xyz, \.\.\.canvasPoints\]/);
  assert.match(index, /Math.min\(value, \.\.\.referencePoints.map/);
  assert.match(index, /Math.max\(value, \.\.\.referencePoints.map/);
  const keys = new Set([...source.matchAll(/"(exchange_[a-z_]+)"/g)].map((match) => match[1]));
  for (const key of keys) assert.equal([...i18n.matchAll(new RegExp("\\b" + key + ":", "g"))].length, 2, key);
  assert.equal([...i18n.matchAll(/\bstatus_exchange_exported:/g)].length, 2);
  assert.match(i18n, /status_exchange_exported: "Exported \{format\} → \{path\}"/);
  assert.match(i18n, /status_exchange_exported: "已匯出 \{format\} → \{path\}"/);
});

test("exports send the chosen format/path/sketch and show metadata or visible errors", async () => {
  const { get, requests, setError } = load();
  get("export-format").value = "sketch-dxf";
  get("export-path").value = "/saved.dxf";
  await get("export-submit").click();
  assert.deepEqual(requests[0], { path: "/api/export", data: { format: "sketch-dxf", path: "/saved.dxf", sketch: "sketch-1" } });
  assert.match(get("export-result").textContent, /saved.stl.*684.*hash/);
  setError(Object.assign(new Error("Permission denied"), { payload: { code: "export_failed" } }));
  await get("export-submit").click();
  assert.ok(get("export-result").classes.has("error"));
  assert.match(get("export-result").textContent, /export_failed.*Permission denied/);
});

test("successful STL/USD toolbar exports localize main path feedback and retain export details", async () => {
  const h = load();
  for (const [button, format, path] of [
    ["export-stl", "STL", "/saved.stl"],
    ["export-usd", "USD", "/saved.usda"],
  ]) {
    await h.get(button).click();
    assert.deepEqual(h.requests.at(-1), { path: "/api/export", data: { format: format.toLowerCase(), sketch: "" } });
    const expected = { key: "workbench.status_exchange_exported", params: { format, path } };
    assert.deepEqual(h.mainStatus(), expected);
    assert.equal(h.mainStatusText(), "en:workbench.status_exchange_exported:" + JSON.stringify(expected.params));
    assert.ok(h.get("export-result").textContent.includes(path));
    assert.match(h.get("export-result").textContent, /684.*hash/);
    h.setLocale("zh-TW");
    assert.equal(h.mainStatusText(), "zh-TW:workbench.status_exchange_exported:" + JSON.stringify(expected.params));
    assert.match(h.get("export-result").textContent, /zh-TW:workbench.exchange_export_done/);
    h.setLocale("en");
  }
});

test("toolbar exports use format defaults and preserve both cross-format panel destinations", async () => {
  const files = new Map();
  const defaults = {
    stl: "/Application Support/exports/part.stl",
    usd: "/Application Support/exports/assembly.usda",
  };
  const post = async (route, data) => {
    if (route !== "/api/export") return clone(payload);
    const requestedPath = data.path || defaults[data.format];
    const destination = data.format === "usd" && !/\.(?:usd|usda|usdc)$/i.test(requestedPath)
      ? requestedPath.replace(/(?:\.[^/.]+)?$/, ".usda")
      : requestedPath;
    const bytes = Buffer.from(data.format === "usd" ? "#usda 1.0\n" : "solid stl\nendsolid stl\n");
    files.set(destination, bytes);
    const sha256 = createHash("sha256").update(bytes).digest("hex");
    return { path: destination, size: bytes.length, sha256, export: { path: destination, size: bytes.length, sha256 } };
  };
  const h = load(null, post);
  const format = h.get("export-format");
  const path = h.get("export-path");
  const usdPath = "/tmp/cross-format/nested/sweep-relative.usda";
  const stlPath = "/tmp/cross-format/nested/foo.stl";
  const usdSiblingPath = "/tmp/cross-format/nested/foo.usda";
  const originalUsdSibling = Buffer.from("pre-existing sibling USDA");
  files.set(usdSiblingPath, originalUsdSibling);

  format.value = "usd";
  await format.listeners.change();
  path.value = usdPath;
  await h.get("export-submit").click();
  const originalUsd = Buffer.from(files.get(usdPath));
  assert.deepEqual(h.requests.at(-1).data, { format: "usd", path: usdPath, sketch: "" });

  await h.get("export-stl").click();
  assert.deepEqual(h.requests.at(-1).data, { format: "stl", sketch: "" });
  assert.ok(files.get(usdPath).equals(originalUsd));
  assert.ok(files.has(defaults.stl));
  assert.deepEqual(h.mainStatus(), {
    key: "workbench.status_exchange_exported", params: { format: "STL", path: defaults.stl },
  });
  assert.ok(h.get("export-result").textContent.includes(defaults.stl));
  assert.ok(h.get("export-result").textContent.includes(String(files.get(defaults.stl).length)));
  assert.ok(h.get("export-result").textContent.includes(createHash("sha256").update(files.get(defaults.stl)).digest("hex")));
  assert.equal(format.value, "usd");
  assert.equal(path.value, usdPath);

  format.value = "stl";
  await format.listeners.change();
  assert.equal(path.value, "");
  path.value = stlPath;
  await h.get("export-submit").click();
  const originalStl = Buffer.from(files.get(stlPath));
  const siblingBeforeToolbarUsd = Buffer.from(files.get(usdSiblingPath));
  assert.deepEqual(h.requests.at(-1).data, { format: "stl", path: stlPath, sketch: "" });
  assert.ok(originalUsdSibling.equals(siblingBeforeToolbarUsd));

  await h.get("export-usd").click();
  assert.deepEqual(h.requests.at(-1).data, { format: "usd", sketch: "" });
  assert.ok(files.get(stlPath).equals(originalStl));
  assert.ok(files.get(usdSiblingPath).equals(siblingBeforeToolbarUsd));
  assert.ok(files.has(defaults.usd));
  assert.deepEqual(h.mainStatus(), {
    key: "workbench.status_exchange_exported", params: { format: "USD", path: defaults.usd },
  });
  assert.ok(h.get("export-result").textContent.includes(defaults.usd));
  assert.ok(h.get("export-result").textContent.includes(String(files.get(defaults.usd).length)));
  assert.ok(h.get("export-result").textContent.includes(createHash("sha256").update(files.get(defaults.usd)).digest("hex")));
  assert.equal(format.value, "stl");
  assert.equal(path.value, stlPath);

  format.value = "usd";
  await format.listeners.change();
  assert.equal(path.value, usdPath);
  format.value = "stl";
  await format.listeners.change();
  assert.equal(path.value, stlPath);
});

test("catalog validation errors retain deferred localization across locale changes", async () => {
  const required = {
    en: "Select a local catalog entry, enter a Component ID and finite XYZ placement; fasteners also require a host component and hole feature ID.",
    "zh-TW": "請選擇本機目錄品項、輸入元件 ID 與有限的 XYZ 位置；緊固件另需宿主元件與孔特徵 ID。",
  };
  const translate = (locale, key, params = {}) => {
    if (key === "workbench.exchange_catalog_required") return required[locale];
    if (key === "workbench.exchange_error") {
      const message = params.message && typeof params.message === "object" && params.message.$message
        ? translate(locale, params.message.$message, params.message.params)
        : params.message;
      return locale === "zh-TW"
        ? "錯誤（" + params.code + "）：" + message
        : "Error (" + params.code + "): " + message;
    }
    return locale + ":" + key + ":" + JSON.stringify(params);
  };
  const h = load(translate);
  h.get("catalog-entry").value = "ISO-4017-M6x20";
  await h.get("catalog-insert").click();
  const english = "Error (invalid_input): " + required.en;
  const chinese = "錯誤（invalid_input）：" + required["zh-TW"];
  assert.equal(h.get("catalog-result").textContent, english);
  h.setLocale("zh-TW");
  assert.equal(h.get("catalog-result").textContent, chinese);
  await h.get("catalog-insert").click();
  assert.equal(h.get("catalog-result").textContent, chinese);
  h.setLocale("en");
  assert.equal(h.get("catalog-result").textContent, english);
});

test("SVG/DXF file insertion, optional scale, canvas target, and calibration send payloads", async () => {
  const { api, get, requests, shown } = load();
  for (const extension of ["svg", "dxf"]) {
    get("insert-file").files = [{ name: "part." + extension, size: 10, base64: "c291cmNl" }];
    get("insert-scale").value = extension === "svg" ? "" : "2.54";
    get("insert-plane").value = "world-xz";
    await get("insert-submit").click();
    assert.equal(requests.at(-1).path, "/api/insert/" + extension);
    assert.equal(requests.at(-1).data.content, "c291cmNl");
    assert.equal(requests.at(-1).data.plane, "world-xz");
    assert.equal(requests.at(-1).data.scale_mm_per_unit, extension === "svg" ? undefined : 2.54);
  }
  get("canvas-file").files = [{ name: "ref.png", size: 50, base64: "aW1hZ2U=" }];
  get("canvas-scale").value = "0.1";
  get("canvas-target").value = JSON.stringify({ kind: "face", body_id: "body-1", face_id: 0 });
  await get("canvas-submit").click();
  assert.deepEqual(requests.at(-1), { path: "/api/insert/canvas", data: {
    image: "aW1hZ2U=", name: "ref.png", scale: 0.1, target: { kind: "face", body_id: "body-1", face_id: 0 },
  } });
  api.update({ ...clone(payload), canvases: [clone(canvas)] });
  get("calibrate-p1").value = "100,100";
  get("calibrate-p2").value = "500,100";
  get("calibrate-distance").value = "20";
  await get("calibrate-submit").click();
  assert.deepEqual(requests.at(-1), { path: "/api/canvas/calibrate", data: {
    canvas: "canvas-1", p1: [100, 100], p2: [500, 100], distance_mm: 20,
  } });
  assert.equal(shown.length, 4);
});

test("empty, oversize, invalid input and busy actions do not dispatch; errors remain visible", async () => {
  const { get, requests, setBusy } = load();
  await get("insert-submit").click();
  assert.ok(get("insert-result").classes.has("error"));
  get("insert-file").files = [{ name: "huge.svg", size: 4 * 1024 * 1024 + 1 }];
  await get("insert-submit").click();
  assert.match(get("insert-result").textContent, /exchange_file_limit/);
  get("canvas-file").files = [{ name: "ref.png", size: 20, base64: "YQ==" }];
  get("canvas-scale").value = "NaN";
  await get("canvas-submit").click();
  assert.match(get("canvas-result").textContent, /exchange_bad_number/);
  get("calibrate-p1").value = "1,";
  await get("calibrate-submit").click();
  assert.match(get("calibrate-result").textContent, /exchange_bad_point/);
  setBusy(true);
  await get("export-submit").click();
  assert.equal(requests.length, 0);
});

test("canvas textured quads use pixel scale and attachment axes; calibration and undo dispose old textures", () => {
  const { api, scene, textures, get, setLocale } = load();
  api.update({ ...clone(payload), canvases: [clone(canvas)] });
  let quad = scene.children[0].children[0];
  assert.deepEqual(quad.geometry.attributes.position.array, [0, 0, 0, 100, 0, 0, 100, -50, 0, 0, -50, 0]);
  assert.deepEqual(quad.geometry.attributes.uv.array, [0, 1, 1, 1, 1, 0, 0, 0]);
  assert.equal(quad.material.map.url, "data:image/png;base64,aW1hZ2U=");
  assert.match(get("canvas-list").textContent, /1000.*500.*100.*50.*0.1/);
  get("insert-scale").value = "2.2";
  setLocale("zh-TW");
  assert.match(get("canvas-list").textContent, /^zh-TW:/);
  assert.equal(get("insert-scale").value, "2.2");
  assert.equal(textures.length, 1);
  api.update({ ...clone(payload), canvases: [{ ...clone(canvas), scale_mm_per_px: 0.05,
    origin: [1, 2, 3], plane: { xdir: [0, 0, 1], normal: [1, 0, 0] } }] });
  quad = scene.children[0].children[0];
  assert.deepEqual(quad.geometry.attributes.position.array, [1, 2, 3, 1, 2, 53, 1, 27, 53, 1, 27, 3]);
  assert.ok(textures[0].disposed);
  api.update(clone(payload));
  assert.ok(textures[1].disposed);
  assert.equal(scene.children[0].children.length, 0);
  assert.ok(get("calibrate-submit").disabled);
});
