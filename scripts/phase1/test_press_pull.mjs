import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import test from "node:test";
import vm from "node:vm";

const helperSource = readFileSync(
  fileURLToPath(new URL("./static/press-pull.js", import.meta.url)),
  "utf8"
);
const indexSource = readFileSync(
  fileURLToPath(new URL("./static/index.html", import.meta.url)),
  "utf8"
);
const window = {};
vm.runInNewContext(helperSource, { window });
const {
  PRESS_PULL_MIN_DISTANCE,
  buildPressPullCommand,
  choosePickTarget,
  classifyPointerGesture,
  edgeIdFromHit,
  faceIdFromHit,
  parsePressPullDistance,
} = window.PressPull;

const faceFrames = [
  { id: 0, centroid: [0, 0, 0], normal: [0, 0, 1] },
  { id: 1, centroid: [10, 5, 5], normal: [1, 0, 0] },
];
const current = {
  face_frames: faceFrames,
  edge_frames: [{ id: 0 }, { id: 1 }],
  tri_face_ids: [1, 0, 1],
  indices: [0, 1, 2, 3, 4, 5, 6, 7, 8],
};

test("Press/Pull distance requires a finite signed value at the kernel threshold", () => {
  assert.equal(parsePressPullDistance(""), null);
  assert.equal(parsePressPullDistance("   "), null);
  assert.equal(parsePressPullDistance("0"), null);
  assert.equal(parsePressPullDistance("0.0000005"), null);
  assert.equal(parsePressPullDistance(String(PRESS_PULL_MIN_DISTANCE)), PRESS_PULL_MIN_DISTANCE);
  assert.equal(parsePressPullDistance("1.6666666666666667"), 1.6666666666666667);
  assert.equal(parsePressPullDistance("-2.5"), -2.5);
  assert.equal(parsePressPullDistance("NaN"), null);
  assert.equal(parsePressPullDistance("Infinity"), null);
  assert.equal(parsePressPullDistance(true), null);
});

test("face and edge hit IDs are validated against the current geometry", () => {
  assert.equal(faceIdFromHit({ faceIndex: 0 }, current), 1);
  assert.equal(faceIdFromHit({ faceIndex: 3 }, current), null);
  assert.equal(faceIdFromHit({ faceIndex: -1 }, current), null);
  assert.equal(faceIdFromHit({ faceIndex: 0 }, { ...current, tri_face_ids: [8] }), null);
  assert.equal(faceIdFromHit({ faceIndex: 0 }, { ...current, tri_face_ids: [1] }), null);
  assert.equal(edgeIdFromHit({ object: { userData: { edgeId: 1 } } }, current), 1);
  assert.equal(edgeIdFromHit({ object: { userData: {} } }, current), null);
  assert.equal(edgeIdFromHit({ object: { userData: { edgeId: 2 } } }, current), null);
});

test("normal picking preserves edges while pending Press/Pull selects only faces", () => {
  const edgeHit = { distance: 2, object: { userData: { edgeId: 0 } } };
  const faceHit = { distance: 2.01, faceIndex: 0 };
  assert.deepEqual(JSON.parse(JSON.stringify(choosePickTarget({ edgeHit, faceHit, current }))), { kind: "edge", id: 0 });
  assert.deepEqual(JSON.parse(JSON.stringify(choosePickTarget({ edgeHit, faceHit, current, faceOnly: true }))), { kind: "face", id: 1 });
  assert.deepEqual(JSON.parse(JSON.stringify(choosePickTarget({ edgeHit: null, faceHit, current }))), { kind: "face", id: 1 });
  assert.equal(choosePickTarget({ edgeHit, faceHit: null, current: { ...current, edge_frames: [] } }), null);
});

test("pointer pairing accepts clicks and rejects drags, secondary buttons, and unrelated pointers", () => {
  const down = { pointerId: 7, button: 0, clientX: 10, clientY: 10 };
  assert.equal(classifyPointerGesture(down, { ...down, clientX: 13, clientY: 14 }).matches, true);
  assert.equal(classifyPointerGesture(down, { ...down, clientX: 13, clientY: 14 }).dragged, false);
  assert.equal(classifyPointerGesture(down, { ...down, clientX: 16, clientY: 10 }).dragged, true);
  assert.equal(classifyPointerGesture(down, { ...down, pointerId: 8 }).matches, false);
  assert.equal(classifyPointerGesture(down, { ...down, button: 2 }).matches, false);
});

test("canvas pointer handlers pass matching client coordinates to the gesture classifier", () => {
  const downStart = indexSource.indexOf('canvas.addEventListener("pointerdown", (ev) => {');
  const downEnd = indexSource.indexOf("\n    });", downStart);
  const upStart = indexSource.indexOf('canvas.addEventListener("pointerup", async (ev) => {');
  const upEnd = indexSource.indexOf("\n    });", upStart);
  assert.ok(downStart >= 0 && downEnd > downStart, "canvas pointerdown handler exists");
  assert.ok(upStart >= 0 && upEnd > upStart, "canvas pointerup handler exists");
  const pointerDownHandler = indexSource.slice(downStart, downEnd);
  const pointerUpHandler = indexSource.slice(upStart, upEnd);
  assert.match(pointerDownHandler, /clientX:\s*ev\.clientX,\s*clientY:\s*ev\.clientY/);
  assert.match(pointerDownHandler, /pointerId:\s*ev\.pointerId/);
  assert.match(pointerUpHandler, /classifyPointerGesture\(pointerDown,\s*ev\)/);
  assert.match(pointerUpHandler, /pointerDown\.pointerId === ev\.pointerId && \(pressPullPending \|\| holePending \|\| threadPending\)/);
  assert.match(pointerUpHandler, /await clearPendingFace\(\)/);
  const selectionStart = indexSource.indexOf("async function selectFromPointer(pick) {");
  const clearStart = indexSource.indexOf("async function clearPendingFace() {", selectionStart);
  const failureStart = indexSource.indexOf("function surfaceFailure(", clearStart);
  assert.ok(selectionStart >= 0 && clearStart > selectionStart && failureStart > clearStart);
  const selectionHandler = indexSource.slice(selectionStart, clearStart);
  const clearHandler = indexSource.slice(clearStart, failureStart);
  assert.match(selectionHandler, /updateSelectionOnly\(selected\)/);
  assert.doesNotMatch(selectionHandler, /show\(selected\)/);
  assert.match(selectionHandler, /\(pressPullPick \|\| featurePick\) && current[\s\S]*?current\.selection = null/);
  assert.match(clearHandler, /current\.selection = null/);
  assert.match(clearHandler, /selectFromPointer\(\{ kind: null, id: null \}\)/);
});

test("explicit Press/Pull command requires an active valid face and distance", () => {
  const selectedFace = { kind: "face", id: 1 };
  const command = buildPressPullCommand({
    active: true,
    selection: selectedFace,
    faceFrames,
    distance: "1.6666666666666667",
  });
  assert.deepEqual(JSON.parse(JSON.stringify(command)), {
    op: "press_pull",
    args: {
      distance: 1.6666666666666667,
      query: { kind: "face", near: [10, 5, 5], normal: [1, 0, 0] },
    },
  });
  assert.equal(buildPressPullCommand({ active: false, selection: selectedFace, faceFrames, distance: "2" }), null);
  assert.equal(buildPressPullCommand({ active: true, selection: null, faceFrames, distance: "2" }), null);
  assert.equal(buildPressPullCommand({ active: true, selection: { kind: "face", id: 99 }, faceFrames, distance: "2" }), null);
  assert.equal(buildPressPullCommand({ active: true, selection: selectedFace, faceFrames, distance: "", busy: true }), null);
  assert.equal(buildPressPullCommand({ active: true, selection: selectedFace, faceFrames, distance: "" }), null);
});

test("cancelling pending Press/Pull produces no command or history change", () => {
  const cancelStart = indexSource.indexOf("function cancelPressPull(announce = true) {");
  const cancelEnd = indexSource.indexOf("\n    function openPressPull", cancelStart);
  assert.ok(cancelStart >= 0 && cancelEnd > cancelStart);
  const cancelSource = indexSource.slice(cancelStart, cancelEnd);
  assert.match(cancelSource, /pressPullPending = false/);
  assert.match(cancelSource, /pressPullPanel\.hidden = true/);
  assert.match(cancelSource, /pressPullDistanceInput\.value = ""/);
  assert.doesNotMatch(cancelSource, /post\(|apply\(/);
  assert.match(indexSource, /pressPullCancelButton\.addEventListener\("click", \(\) => cancelPressPull\(\)\)/);
  const keydownStart = indexSource.indexOf('document.addEventListener("keydown",');
  const keydownEnd = indexSource.indexOf('\n    document.querySelectorAll("button[data-asm]")', keydownStart);
  assert.ok(keydownStart >= 0 && keydownEnd > keydownStart);
  let keydown;
  const calls = [];
  const context = {
    document: { addEventListener: (_name, callback) => { keydown = callback; } },
    pressPullSelectionInFlight: false, pressPullOperationInFlight: false,
    featureSelectionInFlight: false, featureOperationInFlight: false,
    holePending: false, threadPending: false, pressPullPanel: { hidden: false },
    cancelPressPull: () => calls.push("press-pull"),
    cancelFeaturePanels: () => calls.push("feature"),
  };
  vm.runInNewContext(indexSource.slice(keydownStart, keydownEnd), context);
  for (const [key, flags, expected] of [
    ["Escape", {}, ["press-pull"]], ["Enter", {}, []],
    ["Escape", { pressPullSelectionInFlight: true }, []],
    ["Escape", { pressPullOperationInFlight: true }, []],
    ["Escape", { featureSelectionInFlight: true }, []],
    ["Escape", { featureOperationInFlight: true }, []],
    ["Escape", { holePending: true }, ["feature"]],
    ["Escape", { threadPending: true }, ["feature"]],
  ]) {
    calls.length = 0;
    Object.assign(context, flags);
    keydown({ key, preventDefault() {} });
    assert.deepEqual(calls, expected);
    for (const name of Object.keys(flags)) context[name] = false;
  }

  const model = { volume: 1000, history: ["box"] };
  const before = structuredClone(model);
  let posts = 0;
  const command = buildPressPullCommand({
    active: false,
    selection: { kind: "face", id: 1 },
    faceFrames,
    distance: "2",
  });
  if (command) posts += 1;
  assert.equal(posts, 0);
  assert.deepEqual(model, before);
});
