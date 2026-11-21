import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runInNewContext } from "node:vm";
import { createState, isDefault, resolveHits } from "./selection_filters.js";

const registry = ["body", "body_face", "sketch_point", "dimension", "work_geometry", "component", "mesh_body", "mesh_face", "text", "joint_origin", "mesh_face_group"]
  .map((id) => ({ id, labels: { en: id, "zh-TW": id } }));
const state = (enabled_kinds, select_through = false) => createState({ kinds: registry, enabled_kinds, select_through });
const hit = (kind, id, distance, occludes = true) => ({ kind, id, distance, occludes });

test("state mirrors the registry without mutating server payloads", () => {
  const payload = { kinds: registry };
  const mirror = createState(payload);
  assert.ok(isDefault(mirror));
  mirror.kinds[0].labels.en = "changed";
  mirror.enabled_kinds.pop();
  assert.equal(registry[0].labels.en, "body");
  assert.equal(isDefault(mirror), false);
  assert.equal(isDefault(state(["body"], true)), false);
});

test("invalid state is rejected and empty state resolves nothing", () => {
  assert.throws(() => state(["unknown"]), TypeError);
  assert.throws(() => createState({ kinds: registry, enabled_kinds: "body" }), TypeError);
  assert.throws(() => state(["body"], 1), TypeError);
  assert.equal(resolveHits([], state([])), null);
  assert.equal(resolveHits([hit("body", "A", 1)], state([])), null);
});

test("nearest occluder blocks disabled and enabled entities behind it", () => {
  const hits = [hit("body", "BACK", 8), hit("body_face", "FRONT", 2)];
  assert.equal(resolveHits(hits, state(["body"])), null);
  assert.equal(resolveHits(hits, state(["body_face"]))?.id, "FRONT");
  assert.equal(hits[0].id, "BACK");
});

test("non-occluding overlays in front participate without hiding the solid", () => {
  const hits = [hit("body", "A", 4), hit("dimension", "D", 2, false),
    hit("sketch_point", "P", 1, false), hit("work_geometry", "W", 6, false)];
  assert.equal(resolveHits(hits, state(["dimension", "body"]))?.id, "D");
  assert.equal(resolveHits(hits, state(["body"]))?.id, "A");
  assert.equal(resolveHits(hits, state(["work_geometry"])), null);
  assert.equal(resolveHits(hits, state(["sketch_point"]))?.id, "P");
});

test("select through reaches the far body/component and preserves kind", () => {
  for (const kind of ["body", "component", "mesh_body", "mesh_face"]) {
    const hits = [hit(kind, "BACK", 8), hit(kind, "FRONT", 2)];
    assert.equal(resolveHits(hits, state([kind]))?.id, "FRONT");
    assert.deepEqual(resolveHits(hits, state([kind], true)), hits[0]);
  }
});

test("malformed hits are ignored and equal distance ordering is stable", () => {
  const first = hit("body", "A", 1);
  const hits = [null, {}, hit("body", "bad", NaN), hit("body", "bad", -1), first, hit("body", "B", 1)];
  assert.equal(resolveHits(hits, state(["body"])), first);
});

test("imported meshes occlude solid picks unless selecting through", () => {
  const hits = [hit("body", "SOLID", 8), hit("mesh_body", "CUBE", 2)];
  assert.equal(resolveHits(hits, state(["body"])), null);
  assert.equal(resolveHits(hits, state(["body"], true))?.id, "SOLID");
});

test("viewport mesh hits map canonical triangle indices and remain occluders when disabled", () => {
  const html = readFileSync(new URL("./index.html", import.meta.url), "utf8");
  const source = html.slice(html.indexOf("function viewportSelectionHits()"), html.indexOf("async function pickFilteredFromViewport()"));
  const meshes = [];
  const context = {
    partGroup: { children: meshes }, selectionOverlayGroup: { children: [] }, workGroup: null, sketchGroup: null,
    filterState: { enabled_kinds: ["mesh_body"] },
    raycaster: { intersectObjects: (objects) => objects === meshes
      ? [{ object: { isMesh: true, userData: { meshBodyId: "CUBE", meshFaceGroups: { G_TOP: [0, 1] } } }, faceIndex: 0, distance: 2 }] : [] },
  };
  const hits = runInNewContext(`${source}; viewportSelectionHits`, context);
  assert.equal(hits()[0].id, "CUBE");
  assert.equal(hits()[0].kind, "mesh_body");
  context.filterState.enabled_kinds = ["mesh_face"];
  assert.equal(hits()[0].id, "CUBE:mesh_face:t0");
  assert.equal(hits()[0].triangleIndex, 0);
  context.filterState.enabled_kinds = ["mesh_face_group"];
  assert.equal(hits()[0].id, "CUBE:mesh_face_group:G_TOP");
  assert.equal(hits()[0].kind, "mesh_face_group");
  context.filterState.enabled_kinds = [];
  assert.equal(hits()[0].occludes, true);
});

test("text and joint origins remain distinct from dimensions, joints and components", () => {
  const text = hit("text", "TEXT_T1", 2, false);
  const origin = hit("joint_origin", "JO_A", 3, false);
  const hits = [hit("dimension", "DIM_D1", 1, false), text, hit("joint", "J_REV", 2, false),
    origin, hit("component", "C_LINK", 4)];
  assert.equal(resolveHits(hits, state(["text"])), text);
  assert.equal(resolveHits(hits, state(["joint_origin"])), origin);
  assert.equal(resolveHits([hits[0]], state(["text"])), null);
  assert.equal(resolveHits([], state(["joint_origin"])), null);
});

test("group highlight copies only member triangles and clears without modifying the mesh", () => {
  const html = readFileSync(new URL("./index.html", import.meta.url), "utf8");
  const source = html.slice(html.indexOf("function highlightFilteredSelection()"), html.indexOf("function showSelectionOverlays(mesh)"));
  const body = { vertices: [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
    triangles: [[0, 1, 2], [0, 2, 3], [0, 1, 3]], face_groups: { G_TOP: [0, 1] } };
  const original = JSON.stringify(body);
  const group = { children: [], add(object) { this.children.push(object); },
    remove(object) { this.children = this.children.filter((child) => child !== object); } };
  let disposed = 0;
  const context = {
    selectionOverlayGroup: group, current: { mesh_bodies: { CUBE: body } },
    filteredSelection: { kind: "mesh_face_group", owner: "CUBE", local_id: "G_TOP" },
    THREE: {
      BufferGeometry: class { setAttribute(name, data) { this[name] = data; } dispose() { disposed++; } },
      Float32BufferAttribute: class { constructor(values) { this.array = Array.from(values); } },
      MeshBasicMaterial: class { dispose() { disposed++; } },
      Mesh: class { constructor(geometry, material) { Object.assign(this, { geometry, material, userData: {} }); } },
    },
  };
  const highlight = runInNewContext(`${source}; highlightFilteredSelection`, context);
  highlight();
  assert.equal(group.children.length, 1);
  assert.deepEqual(group.children[0].geometry.position.array, [0, 0, 0, 1, 0, 0, 1, 1, 0, 0, 0, 0, 1, 1, 0, 0, 1, 0]);
  assert.equal(JSON.stringify(body), original);
  context.filteredSelection = null;
  highlight();
  assert.equal(group.children.length, 0);
  assert.equal(disposed, 2);
});

test("annotation overlays use text payloads and origin IDs at their authored anchors", () => {
  const html = readFileSync(new URL("./index.html", import.meta.url), "utf8");
  const source = html.slice(html.indexOf("function showSelectionOverlays(mesh)"), html.indexOf("function viewportSelectionHits()"));
  const markers = [];
  const context = {
    scene: { remove() {}, add() {} }, selectionOverlayGroup: { traverse() {} },
    THREE: { Group: class {} }, filterState: { enabled_kinds: ["text", "joint_origin"] },
    highlightFilteredSelection() {},
    addSelectionMarker: (group, kind, id, xyz, color, label) => {
      markers.push({ kind, id, xyz, label });
      return { scale: { set() {} }, userData: { baseScale: { copy() {} } } };
    },
  };
  const show = runInNewContext(`${source}; showSelectionOverlays`, context);
  show({ sketch: { texts: { TEXT_T1: { payload: "A1", xyz: [28, 6, 0], height: 2 } },
    constraint_anchors: [{ id: "DIM_D1", kind: "dimension" }] },
  assembly: { joint_origins: [{ id: "JO_A", xyz: [10, 0, 0] }, { id: "JO_B", xyz: [20, 0, 0] }] } });
  assert.deepEqual(markers.map(({ kind, id }) => ({ kind, id })), [
    { kind: "text", id: "TEXT_T1" }, { kind: "joint_origin", id: "JO_A" }, { kind: "joint_origin", id: "JO_B" },
  ]);
  assert.equal(markers[0].label, "A1");
  assert.deepEqual(markers[2].xyz, [20, 0, 0]);
});

test("workbench wires filter endpoints, metadata and localized rendering", () => {
  const html = readFileSync(new URL("./index.html", import.meta.url), "utf8");
  for (const token of ["/api/selection/filters", "/api/selection/pick", "vertex_frames", "constraint_anchors",
    "selection-filters-menu", "filtered-selection-readout", "resolveHits", "renderFilterControls"]) {
    assert.ok(html.includes(token), token);
  }
  assert.match(html, /workbench:languagechange[\s\S]*renderFilterControls/);
  assert.match(html, /if \(!selectionLogic\.isDefault\(filterState\)\)/);
});

function viewportRouter(chosen, accepted = true) {
  const html = readFileSync(new URL("./index.html", import.meta.url), "utf8");
  const source = html.slice(html.indexOf("async function pickFilteredFromViewport()"), html.indexOf("function renderBodies(mesh)"));
  const requests = [], legacy = [], sketchPick = [];
  const context = {
    selectionLogic: { resolveHits: () => chosen }, viewportSelectionHits: () => [],
    filterState: { select_through: true }, current: { active_body_id: "A" },
    pickFiltered: async (entity, ray) => { requests.push({ entity, ray }); return accepted; },
    selectFromPointer: async (entity) => legacy.push(entity), sketchPick,
    document: { getElementById: () => ({ value: "", addEventListener() {} }) },
  };
  const route = runInNewContext(`${source}; pickFilteredFromViewport`, context);
  return { route, requests, legacy, sketchPick };
}

test("viewport routing sends empty hits to the server for a localized rejection", async () => {
  const router = viewportRouter(null, false);
  await router.route();
  assert.deepEqual(router.requests, [{ entity: null, ray: true }]);
  assert.equal(router.legacy.length, 0);
});

test("viewport routing uses rays for through-body picks and preserves legacy face picks", async () => {
  for (const kind of ["body", "mesh_body", "mesh_face", "mesh_face_group"]) {
    const body = viewportRouter({ kind, id: "BACK" });
    await body.route();
    assert.equal(body.requests[0].ray, true);
  }
  const face = viewportRouter({ kind: "body_face", id: "A:body_face:4", owner: "A", localId: 4 });
  await face.route();
  assert.equal(face.requests[0].ray, false);
  assert.equal(face.legacy[0].kind, "face");
  assert.equal(face.legacy[0].id, 4);
});

test("rejected viewport picks leave legacy and sketch selection unchanged", async () => {
  const router = viewportRouter({ kind: "sketch_point", id: "P1" }, false);
  await router.route();
  assert.equal(router.requests[0].entity.id, "P1");
  assert.equal(router.sketchPick.length, 0);
  assert.equal(router.legacy.length, 0);
});
