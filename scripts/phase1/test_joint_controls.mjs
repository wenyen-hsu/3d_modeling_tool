import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import test from "node:test";
import vm from "node:vm";

const indexSource = readFileSync(
  fileURLToPath(new URL("./static/index.html", import.meta.url)),
  "utf8"
);

function declaration(source, prefix) {
  const start = source.indexOf(prefix);
  assert.notEqual(start, -1, `${prefix} exists`);
  const open = source.indexOf("{", start);
  let depth = 0;
  for (let index = open; index < source.length; index += 1) {
    if (source[index] === "{") depth += 1;
    if (source[index] === "}") depth -= 1;
    if (depth === 0) return source.slice(start, index + 1);
  }
  throw new Error(`unterminated declaration: ${prefix}`);
}

const specsStart = indexSource.indexOf("const jointControlSpecs = ");
const specsEnd = indexSource.indexOf("\n    const jointCoordinateKeys", specsStart);
assert.ok(specsStart >= 0 && specsEnd > specsStart);
const specsSource = `${indexSource.slice(specsStart, specsEnd)}\nglobalThis.result = jointControlSpecs;`;
const specContext = vm.createContext({});
vm.runInContext(specsSource, specContext);
const specs = JSON.parse(JSON.stringify(specContext.result));

function invokeHandler(name, { joint, values = {}, poseFields = [], busy = false } = {}) {
  const elements = new Map();
  for (const [id, value] of Object.entries(values)) elements.set(id, { value: String(value) });
  const caches = {
    sampled: { status: "cached sampled result" },
    static: { status: "cached static result" },
  };
  const requests = [];
  const statuses = [];
  const childTransform = [[1, 0, 0, 4], [0, 1, 0, 5], [0, 0, 1, 6], [0, 0, 0, 1]];
  const liveState = {
    targets: joint,
    transforms: { child: childTransform },
    documentDirty: false,
    documentRevision: 17,
  };
  const initialLiveState = structuredClone(liveState);
  const document = {
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, { value: "" });
      return elements.get(id);
    },
    querySelectorAll() { return poseFields; },
  };
  const context = vm.createContext({
    document,
    current: { assembly: { joints: joint ? [joint] : [] } },
    workbenchBusy: busy,
    jointControlSpecs: specs,
    setStatus: (key) => statuses.push(key),
    assemblyPost: (body) => {
      requests.push(body);
      liveState.documentDirty = true;
      liveState.documentRevision += 1;
      caches.sampled = null;
      caches.static = null;
    },
  });
  vm.runInContext(`${declaration(indexSource, `function ${name}() {`)}\nglobalThis.handler = ${name};`, context);
  context.handler();
  return { requests, statuses, caches, liveState, initialLiveState };
}

test("selected joint DOF maps expose exactly its supported drive and pose coordinates", () => {
  assert.deepEqual(Object.fromEntries(Object.entries(specs).map(([kind, spec]) => [kind, [spec.dof, spec.drives, spec.pose]])), {
    fixed: [0, [], []],
    revolute: [1, ["angle"], ["angle"]],
    prismatic: [1, ["distance"], ["distance"]],
    cylindrical: [2, ["angle", "slide"], ["angle", "slide"]],
    pin_slot: [2, ["angle", "slide"], ["angle", "slide"]],
    planar: [3, ["angle", "slide_x", "slide_y"], ["angle", "slide_x", "slide_y"]],
    spherical: [3, ["rx", "ry", "rz"], ["rx", "ry", "rz"]],
  });
});

test("AS-002 controls and matrix readout fit the fixed-width panel", () => {
  const style = indexSource.match(/<style>([\s\S]*?)<\/style>/)?.[1];
  assert.ok(style);
  assert.match(style, /#app\s*\{[^}]*grid-template-columns:\s*minmax\(190px,\s*248px\)/);
  assert.match(style, /\.workbench-panel\s*\{[^}]*min-width:\s*0/);
  assert.match(style, /\.workbench-panel\s+\.field-row\s*\{[^}]*grid-template-columns:\s*repeat\(3,\s*minmax\(0,\s*1fr\)\)/);
  assert.match(style, /\.workbench-panel\s+\.joint-drive-controls\s*\{[^}]*grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\)/);
  assert.match(style, /\.workbench-panel\s+\.joint-drive-controls\s*>\s*\*\s*\{[^}]*min-width:\s*0/);
  assert.match(style, /#joint-transform-readout\s*\{[^}]*max-width:\s*100%[^}]*overflow-wrap:\s*anywhere[^}]*font:\s*12px[^}]*white-space:\s*pre-wrap/);
  assert.doesNotMatch(style, /#joint-transform-readout\s*\{[^}]*overflow:\s*hidden/);
  assert.doesNotMatch(style, /#joint-transform-readout\s*\{[^}]*overflow-x:\s*auto/);
  assert.match(indexSource, /row\.slice\(0,\s*2\)/);
  assert.match(indexSource, /row\.slice\(2\)/);
});

test("rendered coordinate options, pose fields, target readout, and fixed-joint disabling follow selection", () => {
  const start = indexSource.indexOf("const jointControlSpecs = ");
  const end = indexSource.indexOf("\n    function setStatus", start);
  assert.ok(start >= 0 && end > start);
  const elements = new Map();
  const makeElement = (tagName) => ({
    tagName: tagName.toUpperCase(),
    value: "",
    textContent: "",
    disabled: false,
    dataset: {},
    children: [],
    options: [],
    attributes: {},
    replaceChildren(...children) {
      this.children = children;
      this.options = this.tagName === "SELECT" ? children : this.options;
    },
    appendChild(child) {
      this.children.push(child);
      if (this.tagName === "SELECT") this.options = this.children;
      return child;
    },
    append(...children) { this.children.push(...children); },
    setAttribute(name, value) { this.attributes[name] = String(value); },
  });
  for (const id of [
    "drive-joint", "drive-axis", "drive-start", "drive-end", "drive-steps",
    "drive-selected-joint", "set-joint-pose", "joint-pose-fields", "joint-dof-readout",
    "joint-frame-details", "joint-frame-convention", "joint-limit-readout",
    "joint-target-readout", "joint-transform-readout", "joint-coordinate-hint",
  ]) elements.set(id, makeElement(id.includes("drive-joint") || id === "drive-axis" ? "select" : "div"));
  const document = {
    getElementById(id) { return elements.get(id); },
    createElement(tagName) { return makeElement(tagName); },
    createTextNode(textContent) { return { tagName: "#text", textContent }; },
  };
  const localeListeners = new Map();
  let activeLocale = "en";
  const context = vm.createContext({
    document,
    window: { addEventListener(type, listener) { localeListeners.set(type, listener); } },
    current: null,
    workbenchBusy: false,
    jointTypeLabel: (joint) => `${activeLocale}:${joint.kind}`,
    setOptionText: (option, key) => { option.textContent = key; },
    setText: (element, key, params = {}) => { element.textContent = key; element.params = params; },
    localized: (key) => `${activeLocale}:${key}`,
    setTranslatedAttribute: (element, name, key) => element.setAttribute(name, key),
  });
  const localeRegistration = indexSource.match(/window\.addEventListener\("workbench:languagechange", refreshJointReadoutsOnLocaleChange\);/);
  assert.ok(localeRegistration);
  vm.runInContext(`${indexSource.slice(start, end)}\nglobalThis.render = renderJointControls;\n${localeRegistration[0]}`, context);

  const coordinates = {
    fixed: [0, [], []],
    revolute: [1, ["angle"], ["value"]],
    prismatic: [1, ["distance"], ["value"]],
    cylindrical: [2, ["angle", "slide"], ["value", "slide"]],
    pin_slot: [2, ["angle", "slide"], ["value", "slide"]],
    planar: [3, ["angle", "slide_x", "slide_y"], ["value", "slide", "slide_y"]],
    spherical: [3, ["rx", "ry", "rz"], ["rx", "ry", "rz"]],
  };
  for (const [kind, [dof, drives, arguments_]] of Object.entries(coordinates)) {
    const joint = {
      id: kind,
      kind,
      parent: "root",
      child: `child_${kind}`,
      origin: [1, 2, 3],
      axis: [0, 0, 1],
      target: kind === "spherical" ? [10, 20, 30] : 15,
      slide: 1.25,
      slide_y: -0.5,
      lower: -40,
      upper: 40,
    };
    elements.get("drive-joint").value = kind;
    const matrix = [[1, 0, 0, 4], [0, 1, 0, 5], [0, 0, 1, 6], [0, 0, 0, 1]];
    context.render({
      assembly: {
        joints: [joint],
        parts: [{ id: joint.child, xform: matrix }],
      },
    });
    assert.deepEqual(elements.get("drive-axis").options.map((option) => option.value), drives.length ? drives : [""]);
    assert.equal(elements.get("joint-dof-readout").params.dof, dof);
    assert.equal(elements.get("joint-frame-convention").textContent, specs[kind].frame);
    const expectedLimitKey = kind === "fixed"
      ? "workbench.joint_limits_fixed"
      : kind === "spherical"
        ? "workbench.joint_limits_ball"
        : kind === "prismatic"
          ? "workbench.joint_limits_range_linear"
          : "workbench.joint_limits_range_angular";
    assert.equal(elements.get("joint-limit-readout").textContent, expectedLimitKey);
    if (kind !== "fixed" && kind !== "spherical") {
      assert.equal(elements.get("joint-limit-readout").params.lower, "-40");
      assert.equal(elements.get("joint-limit-readout").params.upper, "40");
    }
    assert.equal(elements.get("joint-transform-readout").textContent.includes("4.000000"), true);
    assert.deepEqual(
      elements.get("joint-pose-fields").children.map((label) => label.children.at(-1).dataset.coordinate),
      arguments_
    );
    assert.equal(elements.get("drive-selected-joint").disabled, dof === 0);
    assert.equal(elements.get("set-joint-pose").disabled, dof === 0);
    const values = elements.get("joint-target-readout").children
      .filter((child) => child.tagName === "SPAN").map((child) => child.params.value);
    const expectedValues = kind === "spherical"
      ? [10, 20, 30]
      : dof
        ? [15, ...(kind === "cylindrical" || kind === "pin_slot" ? [1.25] : kind === "planar" ? [1.25, -0.5] : [])]
        : [];
    assert.deepEqual(values, expectedValues.map((value) => Number(value).toFixed(6)));
  }

  const joint = {
    id: "planar", kind: "planar", parent: "root", child: "child_planar",
    origin: [1, 2, 3], axis: [0, 0, 1], target: 10, slide: 2, slide_y: -3,
    lower: -45, upper: 45,
  };
  const mesh = { assembly: { joints: [joint], parts: [{ id: joint.child, xform: [[1, 0, 0, 4], [0, 1, 0, 5], [0, 0, 1, 6], [0, 0, 0, 1]] }] } };
  elements.get("drive-joint").value = "planar";
  context.current = mesh;
  context.render(mesh);
  const poseFields = elements.get("joint-pose-fields").children;
  const poseInputs = poseFields.map((label) => label.children.at(-1));
  ["12.5", "2.25", "-3.75"].forEach((value, index) => { poseInputs[index].value = value; });
  elements.get("drive-axis").value = "slide_y";
  elements.get("drive-start").value = "-3.75";
  elements.get("drive-end").value = "4.5";
  activeLocale = "zh-TW";
  localeListeners.get("workbench:languagechange")();
  assert.equal(elements.get("joint-pose-fields").children, poseFields);
  assert.deepEqual(poseInputs.map((input) => input.value), ["12.5", "2.25", "-3.75"]);
  assert.equal(elements.get("drive-axis").value, "slide_y");
  assert.equal(elements.get("drive-start").value, "-3.75");
  assert.equal(elements.get("drive-end").value, "4.5");
  assert.equal(elements.get("joint-dof-readout").params.kind, "zh-TW:planar");
  assert.ok(elements.get("joint-target-readout").children.find((child) => child.tagName === "SPAN").params.coordinate.startsWith("zh-TW:"));
});

test("single-coordinate drive validates values and leaves UI result caches alone on rejection", () => {
  const joint = { id: "pin", kind: "pin_slot" };
  const valid = invokeHandler("driveSelectedJoint", {
    joint,
    values: { "drive-joint": "pin", "drive-axis": "slide", "drive-start": "1.25", "drive-end": "2.75", "drive-steps": "3" },
  });
  assert.deepEqual(JSON.parse(JSON.stringify(valid.requests[0])), {
    action: "drive", joint: "pin", axis: "slide", start: 1.25, end: 2.75, steps: 3,
  });

  for (const input of ["", "NaN", "Infinity"]) {
    const invalid = invokeHandler("driveSelectedJoint", {
      joint,
      values: { "drive-joint": "pin", "drive-axis": "slide", "drive-start": "0", "drive-end": input, "drive-steps": "3" },
    });
    assert.equal(invalid.requests.length, 0);
    assert.deepEqual(invalid.caches, {
      sampled: { status: "cached sampled result" },
      static: { status: "cached static result" },
    });
    assert.deepEqual(invalid.liveState, invalid.initialLiveState);
    assert.equal(invalid.statuses[0], "workbench.status_joint_invalid_number");
  }

  const unsupported = invokeHandler("driveSelectedJoint", {
    joint: { id: "cyl", kind: "cylindrical" },
    values: { "drive-joint": "cyl", "drive-axis": "slide_y", "drive-start": "0", "drive-end": "1", "drive-steps": "3" },
  });
  assert.equal(unsupported.requests.length, 0);
  assert.deepEqual(unsupported.caches, {
    sampled: { status: "cached sampled result" },
    static: { status: "cached static result" },
  });
  assert.deepEqual(unsupported.liveState, unsupported.initialLiveState);

  const rigid = invokeHandler("driveSelectedJoint", {
    joint: { id: "fixed", kind: "fixed" },
    values: { "drive-joint": "fixed", "drive-axis": "", "drive-start": "0", "drive-end": "1", "drive-steps": "3" },
  });
  assert.equal(rigid.requests.length, 0);
  assert.deepEqual(rigid.liveState, rigid.initialLiveState);
});

test("Set pose submits every joint coordinate together and rejects blank fields", () => {
  const fields = [
    { value: "25", dataset: { coordinate: "value" } },
    { value: "2.5", dataset: { coordinate: "slide" } },
    { value: "-1.25", dataset: { coordinate: "slide_y" } },
  ];
  const valid = invokeHandler("setSelectedJointPose", {
    joint: { id: "plane", kind: "planar" },
    values: { "drive-joint": "plane" },
    poseFields: fields,
  });
  assert.deepEqual(JSON.parse(JSON.stringify(valid.requests[0])), {
    action: "set_q", joint: "plane", value: 25, slide: 2.5, slide_y: -1.25,
  });

  for (const value of ["", "NaN", "Infinity"]) {
    const invalid = invokeHandler("setSelectedJointPose", {
      joint: { id: "plane", kind: "planar" },
      values: { "drive-joint": "plane" },
      poseFields: [{ value, dataset: { coordinate: "value" } }, fields[1], fields[2]],
    });
    assert.equal(invalid.requests.length, 0);
    assert.deepEqual(invalid.caches, {
      sampled: { status: "cached sampled result" },
      static: { status: "cached static result" },
    });
    assert.deepEqual(invalid.liveState, invalid.initialLiveState);
  }
});

test("assembly busy guard runs before draft cancellation", async () => {
  const source = declaration(indexSource, "async function assemblyPost(body) {");
  const events = [];
  const context = vm.createContext({
    workbenchBusy: true,
    cancelPressPull: () => events.push("cancel"),
    setWorkbenchBusy: (value) => events.push(`busy:${value}`),
    setStatus: () => events.push("status"),
    actionLabel: () => "drive",
    post: async () => { events.push("post"); return {}; },
    show: () => events.push("show"),
    surfaceFailure: () => events.push("failure"),
  });
  vm.runInContext(`${source}\nglobalThis.run = assemblyPost;`, context);
  await context.run({ action: "drive" });
  assert.deepEqual(events, []);

  context.workbenchBusy = false;
  await context.run({ action: "drive" });
  assert.deepEqual(events, ["cancel", "busy:true", "status", "post", "show", "busy:false"]);
});
