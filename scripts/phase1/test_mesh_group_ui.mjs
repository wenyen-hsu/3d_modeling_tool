import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const html = readFileSync(new URL("./static/index.html", import.meta.url), "utf8");
const source = html.match(/    function addImportedMesh\(group, body, selected\) \{[\s\S]*?\n    \}/)[0];
const paintSelectionSource = html.match(/    function paintSelection\(sel\) \{[\s\S]*?\n    \}/)[0];

class BufferGeometry {
  constructor() { this.attributes = {}; this.index = null; }
  setAttribute(name, value) { this.attributes[name] = value; }
  setIndex(value) { this.index = value; }
  computeVertexNormals() {}
  toNonIndexed() { return new BufferGeometry(); }
  dispose() { this.disposed = true; }
}
class Color {
  constructor(hex = 0) { this.values = [hex >> 16 & 255, hex >> 8 & 255, hex & 255].map((value) => value / 255); }
  setHSL(...values) { this.values = values; return this; }
  toArray(target, offset) { target.set(this.values, offset); }
}
const THREE = {
  BufferGeometry, Color, DoubleSide: 2,
  Float32BufferAttribute: class { constructor(array) { this.array = array; } },
  MeshStandardMaterial: class { constructor(options) { Object.assign(this, options); } },
  Mesh: class { constructor(geometry, material) { Object.assign(this, { geometry, material, userData: {} }); } },
};
const makeBody = () => ({ id: "mesh-a", vertices: [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], triangles: [[0, 1, 2], [0, 2, 3]] });
function render(body, selected = false) {
  const group = { children: [], add(mesh) { this.children.push(mesh); } };
  const rendered = vm.runInNewContext(`${source}\naddImportedMesh(group, body, selected);`, {
    THREE, body, selected, group, annotate() {},
  });
  assert.equal(group.children[0], rendered);
  assert.equal(rendered.userData.meshBodyId, body.id);
  return rendered;
}

test("named sparse groups retain picking metadata and the base color of uncovered facets", () => {
  const body = { ...makeBody(), face_groups: { G_TOP: [0] } };
  const before = JSON.stringify(body);
  const mesh = render(body, true);
  assert.equal(mesh.userData.meshFaceGroups, body.face_groups);
  assert.equal(mesh.material.vertexColors, true);
  assert.equal(mesh.material.emissive, 0x553600);
  const colors = mesh.geometry.attributes.color.array;
  assert.equal(colors.length, 18);
  const expected = new Color(0xffc857).values;
  for (let i = 9; i < 18; i++) assert.ok(Math.abs(colors[i] - expected[i % 3]) < 1e-7);
  assert.notDeepEqual(Array.from(colors.slice(0, 3)), Array.from(colors.slice(9, 12)));
  assert.equal(JSON.stringify(body), before);
});

test("missing or empty groups keep indexed uncolored mesh rendering", () => {
  for (const body of [makeBody(), { ...makeBody(), face_groups: {} }]) {
    const mesh = render(body);
    assert.equal(mesh.material.vertexColors, false);
    assert.equal(mesh.material.color, 0x79b8c2);
    assert.equal(mesh.geometry.attributes.color, undefined);
    assert.deepEqual(mesh.geometry.index, body.triangles.flat());
    assert.deepEqual(Object.keys(mesh.userData.meshFaceGroups), []);
  }
});

test("overlapping named sets remain unchanged when their preview is rendered", () => {
  const body = { ...makeBody(), face_groups: { one: [0, 1], overlap: [0] } };
  const before = JSON.stringify(body);
  const mesh = render(body);
  assert.equal(mesh.userData.meshFaceGroups, body.face_groups);
  assert.equal(mesh.geometry.attributes.color.array.length, 18);
  assert.equal(JSON.stringify(body), before);
});

test("colorless face geometry still recolors selected edges", () => {
  const edge = { userData: { edgeId: "edge-a" }, material: { color: { setHex(value) { this.value = value; } } } };
  vm.runInNewContext(`${paintSelectionSource}\npaintSelection({ kind: "edge", id: "edge-a" });`, {
    faceMesh: { geometry: { getAttribute: () => undefined } },
    current: { indices: [], tri_face_ids: [] },
    edgeLines: [edge],
  });
  assert.equal(edge.material.color.value, 0xf0c040);
});
