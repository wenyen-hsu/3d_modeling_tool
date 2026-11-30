const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const sm = require("./sheet-metal.js");
const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");
const defaults = op => Object.fromEntries(sm.commands.find(c => c.op === op).fields.map(f => [f.name, f.value]));
const values = op => ({ ...defaults(op), rule: "Default", body_id: "n3", bend_id: "b0", bend1: "b0", bend2: "b1", flat_id: "n5" });

test("all 13 commands build normal args without mutating form values", () => {
  assert.equal(sm.commands.length, 13);
  for (const { op } of sm.commands) {
    const input = values(op);
    const before = structuredClone(input);
    const args = sm.buildArgs(op, input);
    assert.equal(typeof args, "object", op);
    assert.deepEqual(input, before, op);
    assert.ok(!("snapshot" in args) && !("flat_source" in args), op);
    assert.throws(() => sm.buildArgs(op, {}), undefined, op);
    assert.throws(() => sm.buildArgs(op, null), undefined, op);
  }
  assert.throws(() => sm.buildArgs("unsupported", {}));
});

test("rule separates K from unfold method and supports named tables and all relief fields", () => {
  const v = values("sm_rule");
  const { rule } = sm.buildArgs("sm_rule", v);
  assert.equal(rule.thickness, 1.5);
  assert.equal(rule.k_factor, 0.42);
  assert.deepEqual(rule.unfold, { method: "k_factor" });
  assert.deepEqual(rule.bend_relief, { shape: "straight", width: 2, depth: 3, remnant: 0 });
  assert.deepEqual(rule.corner_relief_2, { shape: "round", size: 2 });
  assert.deepEqual(rule.corner_relief_3, { shape: "intersection", size: 2 });
  const table = sm.buildArgs("sm_rule", { ...v, method: "bend_table" });
  assert.deepEqual(table.rule.unfold, { method: "bend_table", table: "fixture" });
  assert.equal(table.tables.fixture[0].angle, 90);
  for (const patch of [{ thickness: 0 }, { k_factor: 2 }, { bend_radius: -1 }, { method: "unknown" }, { method: "bend_table", tables: "{" }]) {
    assert.throws(() => sm.buildArgs("sm_rule", { ...v, ...patch }));
  }
});

test("rectangle, polygon, contour and edge preserve fixture dimensions and optional overrides", () => {
  assert.deepEqual(sm.buildArgs("sm_base_flange", values("sm_base_flange")).profile, [[0,0],[100,0],[100,50],[0,50]]);
  const polygon = [[0,0],[12,0],[0,8]];
  assert.deepEqual(sm.buildArgs("sm_base_flange", { ...values("sm_base_flange"), mode: "polygon", profile: JSON.stringify(polygon) }).profile, polygon);
  const edge = sm.buildArgs("sm_edge_flange", { ...values("sm_edge_flange"), override_R: "3", override_K: "0" });
  assert.deepEqual(edge.override, { bend_radius: 3, k_factor: 0 });
  assert.deepEqual(edge.offsets, { start: 0, end: 0 });
  assert.equal(edge.height_datum, "tangent");
  assert.ok(!("override" in sm.buildArgs("sm_edge_flange", values("sm_edge_flange"))));
  const contour = sm.buildArgs("sm_contour_flange", values("sm_contour_flange"));
  assert.deepEqual(contour.path, [[0,0],[20,0],[20,30]]);
  assert.equal(contour.width, 100);
  for (const patch of [{ edge: 0.5 }, { angle: 180 }, { height: "" }, { height: " " }, { override_R: -1 }, { override_K: 1.2 }, { start: -1 }]) {
    assert.throws(() => sm.buildArgs("sm_edge_flange", { ...values("sm_edge_flange"), ...patch }));
  }
  for (const profile of ["[]", "[[0,0],[1,0],[null,1]]", "{", "[[0,0,0],[1,0],[1,1]]"]) {
    assert.throws(() => sm.buildArgs("sm_base_flange", { ...values("sm_base_flange"), mode: "polygon", profile }));
  }
});

test("fold, rip, bend and flat commands target the correct server identifiers", () => {
  assert.equal(sm.buildArgs("sm_fold", values("sm_fold")).location, "centerline");
  const rip = sm.buildArgs("sm_rip", values("sm_rip"));
  assert.deepEqual(rip, { body_id: "n3", start: [0,25], end: [100,25] });
  assert.equal(sm.buildArgs("sm_rip", { ...values("sm_rip"), gap: "0.5" }).gap, 0.5);
  assert.throws(() => sm.buildArgs("sm_rip", { ...values("sm_rip"), gap: 0 }));
  assert.deepEqual(sm.buildArgs("sm_unfold", values("sm_unfold")), { body_id: "n3", bend_id: "b0" });
  assert.deepEqual(sm.buildArgs("sm_corner_relief", values("sm_corner_relief")).bends, ["b0","b1"]);
  assert.deepEqual(sm.buildArgs("sm_flat_pattern", values("sm_flat_pattern")), { body_id: "n3" });
  assert.deepEqual(sm.buildArgs("sm_update_flat_pattern", values("sm_update_flat_pattern")), { flat_id: "n5" });
  assert.deepEqual(sm.buildArgs("sm_delete_flat_pattern", values("sm_delete_flat_pattern")), { flat_id: "n5" });
});

test("load/edit roundtrip restores contour, edge overrides, rule and polygon fields", () => {
  for (const op of ["sm_rule", "sm_base_flange", "sm_contour_flange", "sm_edge_flange", "sm_fold", "sm_rip", "sm_corner_relief"]) {
    const params = sm.buildArgs(op, values(op));
    const loaded = { ...values(op), ...sm.valuesFromNode({ op, params }) };
    assert.deepEqual(sm.buildArgs(op, loaded), params, op);
  }
  const params = sm.buildArgs("sm_contour_flange", values("sm_contour_flange"));
  const loaded = sm.valuesFromNode({ op: "sm_contour_flange", params });
  loaded.path = "[[0,0],[20,0],[20,35]]";
  assert.equal(sm.buildArgs("sm_contour_flange", loaded).path[2][1], 35);
});

test("readouts have stable per-cell keys, six-decimal numbers, stale status and bend directions", () => {
  assert.equal(sm.formatNumber(4.131194339), "4.131194");
  assert.equal(sm.formatNumber(NaN), "—");
  assert.equal(sm.messages.en.length, "Developed length across bends (mm)");
  assert.equal(sm.messages.en.width, "Width along bend lines (mm)");
  assert.deepEqual(sm.readoutRows(), []);
  const rows = sm.readoutRows({
    sheets: [{ id: "n3", rule: "Default", thickness: 1.5, bends: [{ id: "b0", state: "folded", angle: 90, R: 2, K: 0.42, BA: 4.131194339 }], measurements: { volume: 7500, gaps: { "f0/f1": 2.828427 } } }],
    flat_patterns: [{ id: "n5", source: "n3", stale: true, length: 54.131194339, width: 100, area: 5413.1194339, snapshot: { bend_lines: [{ id: "b0", direction: "up", line: [[20,0],[20,100]] }] } }]
  });
  assert.equal(new Set(rows.map(r => r.id)).size, rows.length);
  assert.equal(rows.find(r => r.id === "sheet-n3-bend-b0-BA").value, "4.131194");
  assert.equal(rows.find(r => r.id === "flat-n5-stale").value, "yes");
  assert.match(rows.find(r => r.id === "flat-n5-bend_lines").value, /up/);
});

test("delete targets include labelled flat patterns, formed sheets and other bodies without client-side type rejection", () => {
  assert.deepEqual(sm.deleteTargets(), []);
  assert.deepEqual(sm.deleteTargets({ bodies: [] }), []);
  const mesh = { bodies: [{ id: "n3" }, { id: "n7" }], sheet_metal: {
    sheets: [{ id: "n3" }], flat_patterns: [{ id: "n5" }]
  } };
  assert.deepEqual(sm.deleteTargets(mesh), [
    { id: "n5", label: "n5 · target_flat" },
    { id: "n3", label: "n3 · target_sheet" },
    { id: "n7", label: "n7 · target_body" }
  ]);
  for (const target of sm.deleteTargets(mesh)) {
    assert.deepEqual(sm.buildArgs("sm_delete_flat_pattern", { flat_id: target.id }), { flat_id: target.id });
  }
  assert.throws(() => sm.buildArgs("sm_delete_flat_pattern", { flat_id: "" }), /required/);
  assert.match(sm.deleteTargets(mesh, key => sm.messages["zh-TW"][key])[1].label, /已成形鈑金本體/);
  assert.match(html, /id="sm-delete_flat_pattern-flat_id"[^>]*data-sm-source="delete-targets"/);
  assert.match(html, /SheetMetal.deleteTargets\(mesh, smText\)/);
  assert.match(html, /option.textContent = labels\[value\] \|\| value/);
});

test("flat overlay is translated beside model, included in fit and excluded from picking", () => {
  const placement = sm.overlayPlacement({ min: [-5,0,0], max: [100,50,20] }, { min: [0,-24,0], max: [100,50,1.5] });
  assert.deepEqual(placement.offset, [115,24,0]);
  assert.equal(placement.bbox.min[0], 115);
  assert.match(html, /box = renderFlatPatterns\(mesh, box\);\s*fit\(box\)/);
  assert.match(html, /object\.raycast = \(\) => \{\}/);
  assert.match(html, /flatPatternGroup\.add\(group\)/);
  assert.match(html, /0xffc75c/);
  assert.doesNotMatch(html, /bodyFaceMeshes\.push\(solid\)/);
});

test("flange face choices follow body and signed outward tabs preserve face on edit", () => {
  assert.deepEqual(sm.faceChoices(), []);
  const state = { sheets: [{ id: "n3", face_ids: ["f0","f1","f2"] }, { id: "n4", face_ids: ["f0"] }] };
  assert.deepEqual(sm.faceChoices(state,"n3"),["f0","f1","f2"]);
  assert.deepEqual(sm.faceChoices(state,"n4"),["f0"]);
  assert.deepEqual(sm.faceChoices(state,"unknown"),[]);
  const args = sm.buildArgs("sm_edge_flange", {...values("sm_edge_flange"),face:"f1",edge:3,angle:-90});
  assert.equal(args.face,"f1");assert.equal(args.angle,-90);
  assert.equal(sm.valuesFromNode({op:"sm_edge_flange",params:args}).face,"f1");
  assert.equal(sm.valuesFromNode({op:"sm_edge_flange",params:{body_id:"n3",edge:0,angle:90,height:20}}).face,"f0");
  for (const patch of [{face:""},{angle:0},{angle:-180}]) assert.throws(()=>sm.buildArgs("sm_edge_flange",{...values("sm_edge_flange"),...patch}));
  assert.match(html,/id="sm-edge_flange-face"[^>]*data-sm-source="faces"/);
  assert.match(html,/SheetMetal.faceChoices\(current\?\.sheet_metal, body\)/);
});

test("all 3-bend modes build and load distinct bend targets with size validation and bilingual readouts", () => {
  for (const mode of ["no_replacement","intersection","full_round","round_with_radius"]) {
    const v={...values("sm_corner_relief"),bend_count:"3",bend3:"b2",mode3:mode,size:3};
    const args=sm.buildArgs("sm_corner_relief",v);
    assert.deepEqual(args,{body_id:"n3",bends:["b0","b1","b2"],shape:mode,size:3});
    assert.deepEqual(sm.buildArgs("sm_corner_relief",{...values("sm_corner_relief"),...sm.valuesFromNode({op:"sm_corner_relief",params:args})}),args);
    for (const patch of [{bend3:""},{bend3:"b1"},{size:0},{size:NaN}]) assert.throws(()=>sm.buildArgs("sm_corner_relief",{...v,...patch}));
    for(const locale of ["en","zh-TW"]) assert.equal(typeof sm.messages[locale][mode],"string");
    const ruleArgs=sm.buildArgs("sm_rule",{...values("sm_rule"),corner3_shape:mode,corner3_size:3});
    assert.deepEqual(ruleArgs.rule.corner_relief_3,{shape:mode,size:3});
  }
  const rows=sm.readoutRows({sheets:[{id:"n3",rule:"Default",thickness:1.5,bends:[],measurements:{relief_cut_area:19.66637,corner_clearances:{"f1/f2":2.828427},folded_valid:true,flat_valid:true}}]},key=>sm.messages["zh-TW"][key]||key);
  assert.match(rows.find(r=>r.id.endsWith("relief_cut_area")).label,/切除面積/);
  assert.match(rows.find(r=>r.id.endsWith("corner_clearances")).value,/2.828427/);
});

test("HTML loads helper after i18n and provides stable forms, controls, edit, errors and enabled three-bend control", () => {
  assert.ok(html.indexOf('src="/static/ui-i18n.js"') < html.indexOf('src="/static/sheet-metal.js"'));
  for (const command of sm.commands) {
    const prefix = command.op.replace("sm_", "sm-");
    assert.ok(html.includes('data-sm-op="' + command.op + '"'));
    assert.ok(html.includes('data-testid="' + prefix + '-apply"'));
    for (const field of command.fields) assert.ok(html.includes('data-testid="' + prefix + "-" + field.name + '"'), command.op + "." + field.name);
  }
  assert.match(html, /id="sm-three-bend"[^>]*type="button"/);
  assert.doesNotMatch(html, /id="sm-three-bend"[^>]*disabled/);
  assert.doesNotMatch(html,/sm-three-bend-reason|3-bend corner relief is out of scope/);
  assert.match(html,/getElementById\("sm-three-bend"\).addEventListener\("click"/);
  assert.match(html,/smCornerFields\(\)/);
  assert.match(html, /id="sm-error"[^>]*role="alert"/);
  assert.match(html, /await apply\(form\.dataset\.smOp, args\)/);
  assert.match(html, /await editNode\(id, args\)/);
  assert.match(html, /td\.dataset\.testid = td\.id/);
});

test("browser registers complete English and Traditional Chinese catalogs", () => {
  let captured;
  let translated = false;
  const context = { WorkbenchUI: { registerMessages: (namespace, messages) => { captured = { namespace, messages }; }, applyTranslations: () => { translated = true; } } };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "sheet-metal.js"), "utf8"), context);
  assert.equal(captured.namespace, "sheetmetal");
  assert.equal(translated, true);
  assert.doesNotMatch(html, /<(?!span)[a-z][^>]*data-i18n="sheetmetal\./);
  assert.deepEqual(Object.keys(captured.messages.en).sort(), Object.keys(captured.messages["zh-TW"]).sort());
  assert.equal(captured.messages.en.positive_field, "{name}: must be positive");
  assert.equal(captured.messages["zh-TW"].positive_field, "{name}: 必須為正值");
  assert.match(captured.messages["zh-TW"].three, /三折彎/);
  for (const match of html.matchAll(/data-i18n(?:-option)?="sheetmetal\.([^"]+)"/g)) {
    for (const locale of ["en", "zh-TW"]) assert.equal(typeof captured.messages[locale][match[1]], "string", locale + "." + match[1]);
  }
});
