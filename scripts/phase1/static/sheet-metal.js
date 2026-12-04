(function (root, factory) {
  "use strict";
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else {
    root.SheetMetal = api;
    root.WorkbenchUI.registerMessages("sheetmetal", api.messages);
    root.WorkbenchUI.applyTranslations();
  }
})(typeof globalThis === "undefined" ? this : globalThis, function () {
  "use strict";

  const commands = [
  {
    "op": "sm_rule",
    "en": "Save rule",
    "zh": "儲存規則",
    "fields": [
      {
        "name": "name",
        "en": "Name",
        "zh": "名稱",
        "type": "text",
        "value": "Default",
        "source": null
      },
      {
        "name": "description",
        "en": "Description",
        "zh": "說明",
        "type": "text",
        "value": "",
        "source": null
      },
      {
        "name": "material",
        "en": "Material",
        "zh": "材料",
        "type": "text",
        "value": "Steel",
        "source": null
      },
      {
        "name": "thickness",
        "en": "Thickness t (mm)",
        "zh": "厚度 t (mm)",
        "type": "number",
        "value": 1.5,
        "source": null
      },
      {
        "name": "bend_radius",
        "en": "Inner radius R (mm)",
        "zh": "內半徑 R (mm)",
        "type": "number",
        "value": 2,
        "source": null
      },
      {
        "name": "k_factor",
        "en": "K factor",
        "zh": "K 係數",
        "type": "number",
        "value": 0.42,
        "source": null
      },
      {
        "name": "min_gap",
        "en": "Minimum gap (mm)",
        "zh": "最小間隙 (mm)",
        "type": "number",
        "value": 0.5,
        "source": null
      },
      {
        "name": "method",
        "en": "Unfold method",
        "zh": "展開方法",
        "type": "select",
        "value": "k_factor",
        "source": [
          "k_factor",
          "bend_table"
        ]
      },
      {
        "name": "table",
        "en": "Table name",
        "zh": "折彎表名稱",
        "type": "text",
        "value": "fixture",
        "source": null
      },
      {
        "name": "tables",
        "en": "Named tables (JSON)",
        "zh": "命名折彎表 (JSON)",
        "type": "json",
        "value": "{\"fixture\":[{\"thickness\":1.5,\"bend_radius\":2,\"angle\":90,\"allowance\":4.131194339470578}]}",
        "source": null
      },
      {
        "name": "relief_shape",
        "en": "Bend relief shape",
        "zh": "折彎止裂形狀",
        "type": "select",
        "value": "straight",
        "source": [
          "straight",
          "round",
          "tear"
        ]
      },
      {
        "name": "relief_width",
        "en": "Relief width (mm)",
        "zh": "止裂寬度 (mm)",
        "type": "number",
        "value": 2,
        "source": null
      },
      {
        "name": "relief_depth",
        "en": "Relief depth (mm)",
        "zh": "止裂深度 (mm)",
        "type": "number",
        "value": 3,
        "source": null
      },
      {
        "name": "remnant",
        "en": "Remnant (mm)",
        "zh": "殘留 (mm)",
        "type": "number",
        "value": 0,
        "source": null
      },
      {
        "name": "corner_shape",
        "en": "Corner relief shape",
        "zh": "轉角止裂形狀",
        "type": "select",
        "value": "round",
        "source": [
          "round",
          "square"
        ]
      },
      {
        "name": "corner_size",
        "en": "Corner size (mm)",
        "zh": "轉角尺寸 (mm)",
        "type": "number",
        "value": 2,
        "source": null
      },
      {
        "name": "corner3_shape", "en": "3-bend relief mode", "zh": "三折彎止裂模式",
        "type": "select", "value": "intersection", "source": ["no_replacement", "intersection", "full_round", "round_with_radius"]
      },
      {
        "name": "corner3_size", "en": "3-bend radius (mm)", "zh": "三折彎半徑 (mm)",
        "type": "number", "value": 2, "source": null
      }
    ]
  },
  {
    "op": "sm_base_flange",
    "en": "Base flange",
    "zh": "基準翼板",
    "fields": [
      {
        "name": "rule",
        "en": "Rule",
        "zh": "規則",
        "type": "select",
        "value": "Default",
        "source": "rules"
      },
      {
        "name": "mode",
        "en": "Profile mode",
        "zh": "輪廓模式",
        "type": "select",
        "value": "rectangle",
        "source": [
          "rectangle",
          "polygon"
        ]
      },
      {
        "name": "width",
        "en": "Rectangle W (mm)",
        "zh": "矩形寬 W (mm)",
        "type": "number",
        "value": 100,
        "source": null
      },
      {
        "name": "height",
        "en": "Rectangle H (mm)",
        "zh": "矩形高 H (mm)",
        "type": "number",
        "value": 50,
        "source": null
      },
      {
        "name": "profile",
        "en": "Polygon [[x,y],…]",
        "zh": "多邊形 [[x,y],…]",
        "type": "json",
        "value": "[[0,0],[100,0],[100,50],[0,50]]",
        "source": null
      }
    ]
  },
  {
    "op": "sm_edge_flange",
    "en": "Edge flange",
    "zh": "邊線翼板",
    "fields": [
      {
        "name": "body_id",
        "en": "Body",
        "zh": "本體",
        "type": "select",
        "value": "",
        "source": "sheets"
      },
      {
        "name": "edge",
        "en": "Face edge index",
        "zh": "面邊線索引",
        "type": "number",
        "value": 0,
        "source": null
      },
      {
        "name": "face", "en": "Parent face", "zh": "父面",
        "type": "select", "value": "f0", "source": "faces"
      },
      {
        "name": "angle",
        "en": "Angle (°)",
        "zh": "角度 (°)",
        "type": "number",
        "value": 90,
        "source": null
      },
      {
        "name": "height",
        "en": "Tangent height (mm)",
        "zh": "切線高度 (mm)",
        "type": "number",
        "value": 20,
        "source": null
      },
      {
        "name": "start",
        "en": "Start inset (mm)",
        "zh": "起點內縮 (mm)",
        "type": "number",
        "value": 0,
        "source": null
      },
      {
        "name": "end",
        "en": "End inset (mm)",
        "zh": "終點內縮 (mm)",
        "type": "number",
        "value": 0,
        "source": null
      },
      {
        "name": "override_R",
        "en": "Override R (optional)",
        "zh": "覆寫 R（選填）",
        "type": "number",
        "value": "",
        "source": null
      },
      {
        "name": "override_K",
        "en": "Override K (optional)",
        "zh": "覆寫 K（選填）",
        "type": "number",
        "value": "",
        "source": null
      }
    ]
  },
  {
    "op": "sm_contour_flange",
    "en": "Contour flange",
    "zh": "輪廓翼板",
    "fields": [
      {
        "name": "rule",
        "en": "Rule",
        "zh": "規則",
        "type": "select",
        "value": "Default",
        "source": "rules"
      },
      {
        "name": "path",
        "en": "Path [[x,z],…]",
        "zh": "路徑 [[x,z],…]",
        "type": "json",
        "value": "[[0,0],[20,0],[20,30]]",
        "source": null
      },
      {
        "name": "width",
        "en": "Width along Y (mm)",
        "zh": "Y 向寬度 (mm)",
        "type": "number",
        "value": 100,
        "source": null
      },
      {
        "name": "override_R",
        "en": "Override R (optional)",
        "zh": "覆寫 R（選填）",
        "type": "number",
        "value": "",
        "source": null
      },
      {
        "name": "override_K",
        "en": "Override K (optional)",
        "zh": "覆寫 K（選填）",
        "type": "number",
        "value": "",
        "source": null
      }
    ]
  },
  {
    "op": "sm_convert",
    "en": "Convert plate",
    "zh": "轉換薄板",
    "fields": [
      {
        "name": "body_id",
        "en": "Body",
        "zh": "本體",
        "type": "select",
        "value": "",
        "source": "bodies"
      },
      {
        "name": "rule",
        "en": "Rule",
        "zh": "規則",
        "type": "select",
        "value": "Default",
        "source": "rules"
      }
    ]
  },
  {
    "op": "sm_fold",
    "en": "Fold",
    "zh": "折彎",
    "fields": [
      {
        "name": "body_id",
        "en": "Body",
        "zh": "本體",
        "type": "select",
        "value": "",
        "source": "sheets"
      },
      {
        "name": "face",
        "en": "Face ID",
        "zh": "面 ID",
        "type": "text",
        "value": "f0",
        "source": null
      },
      {
        "name": "line",
        "en": "Line [[x,y],[x,y]]",
        "zh": "折線 [[x,y],[x,y]]",
        "type": "json",
        "value": "[[50,0],[50,50]]",
        "source": null
      },
      {
        "name": "angle",
        "en": "Angle (°)",
        "zh": "角度 (°)",
        "type": "number",
        "value": 90,
        "source": null
      },
      {
        "name": "bend_radius",
        "en": "Inner radius (mm)",
        "zh": "內半徑 (mm)",
        "type": "number",
        "value": 2,
        "source": null
      }
    ]
  },
  {
    "op": "sm_unfold",
    "en": "Unfold bend",
    "zh": "展平折彎",
    "fields": [
      {
        "name": "body_id",
        "en": "Body",
        "zh": "本體",
        "type": "select",
        "value": "",
        "source": "sheets"
      },
      {
        "name": "bend_id",
        "en": "Bend ",
        "zh": "折彎 ",
        "type": "select",
        "value": "",
        "source": "bends"
      }
    ]
  },
  {
    "op": "sm_refold",
    "en": "Refold bend",
    "zh": "恢復折彎",
    "fields": [
      {
        "name": "body_id",
        "en": "Body",
        "zh": "本體",
        "type": "select",
        "value": "",
        "source": "sheets"
      },
      {
        "name": "bend_id",
        "en": "Bend ",
        "zh": "折彎 ",
        "type": "select",
        "value": "",
        "source": "bends"
      }
    ]
  },
  {
    "op": "sm_rip",
    "en": "Rip",
    "zh": "撕裂",
    "fields": [
      {
        "name": "body_id",
        "en": "Body",
        "zh": "本體",
        "type": "select",
        "value": "",
        "source": "sheets"
      },
      {
        "name": "start",
        "en": "Start [x,y]",
        "zh": "起點 [x,y]",
        "type": "json",
        "value": "[0,25]",
        "source": null
      },
      {
        "name": "end",
        "en": "End [x,y]",
        "zh": "終點 [x,y]",
        "type": "json",
        "value": "[100,25]",
        "source": null
      },
      {
        "name": "gap",
        "en": "Gap (mm; blank = rule)",
        "zh": "間隙（空白使用規則）",
        "type": "number",
        "value": "",
        "source": null
      }
    ]
  },
  {
    "op": "sm_corner_relief",
    "en": "Corner relief",
    "zh": "轉角止裂",
    "fields": [
      {
        "name": "body_id",
        "en": "Body",
        "zh": "本體",
        "type": "select",
        "value": "",
        "source": "sheets"
      },
      {
        "name": "bend1",
        "en": "Bend 1",
        "zh": "折彎 1",
        "type": "select",
        "value": "",
        "source": "bends"
      },
      {
        "name": "bend2",
        "en": "Bend 2",
        "zh": "折彎 2",
        "type": "select",
        "value": "",
        "source": "bends"
      },
      {
        "name": "shape",
        "en": "Shape",
        "zh": "形狀",
        "type": "select",
        "value": "round",
        "source": [
          "round",
          "square"
        ]
      },
      {
        "name": "bend_count", "en": "Bend count", "zh": "折彎數",
        "type": "select", "value": "2", "source": ["2", "3"]
      },
      {
        "name": "bend3", "en": "Bend 3", "zh": "折彎 3",
        "type": "select", "value": "", "source": "bends"
      },
      {
        "name": "mode3", "en": "3-bend relief mode", "zh": "三折彎止裂模式",
        "type": "select", "value": "intersection", "source": ["no_replacement", "intersection", "full_round", "round_with_radius"]
      },
      {
        "name": "size",
        "en": "Size / radius (mm)",
        "zh": "尺寸／半徑 (mm)",
        "type": "number",
        "value": 2,
        "source": null
      }
    ]
  },
  {
    "op": "sm_flat_pattern",
    "en": "Create flat pattern",
    "zh": "建立展開圖",
    "fields": [
      {
        "name": "body_id",
        "en": "Body",
        "zh": "本體",
        "type": "select",
        "value": "",
        "source": "sheets"
      }
    ]
  },
  {
    "op": "sm_update_flat_pattern",
    "en": "Update flat pattern",
    "zh": "更新展開圖",
    "fields": [
      {
        "name": "flat_id",
        "en": "Flat pattern",
        "zh": "展開圖",
        "type": "select",
        "value": "",
        "source": "flats"
      }
    ]
  },
  {
    "op": "sm_delete_flat_pattern",
    "en": "Delete flat pattern",
    "zh": "刪除展開圖",
    "fields": [
      {
        "name": "flat_id",
        "en": "Target",
        "zh": "目標",
        "type": "select",
        "value": "",
        "source": "delete-targets"
      }
    ]
  }
];
  const messages = { en: {}, "zh-TW": {} };
  const labels = {
    title: ["Sheet Metal / 鈑金", "鈑金 / Sheet Metal"],
    command: ["Command", "指令"], apply: ["Apply", "套用"], edit_node: ["History node to edit", "編輯歷史節點"],
    load: ["Load node", "載入節點"], edit: ["Save edit", "儲存編輯"], readouts: ["Measured sheets & flat patterns", "鈑金與展開圖量測"],
    empty: ["No sheet metal yet.", "尚無鈑金。"], rejected: ["Rejected command: {error}", "指令遭拒：{error}"],
    success: ["Sheet-metal command completed.", "鈑金指令已完成。"],
    positive_field: ["{name}: must be positive", "{name}: 必須為正值"],
    three: ["3-bend corner relief", "三折彎轉角止裂"],
    no_replacement: ["No replacement", "不取代"], intersection: ["Intersection", "交集"],
    full_round: ["Full round", "全圓"], round_with_radius: ["Round with radius", "指定半徑圓形"],
    corner3_hint: ["Intersection trims the bend-aligned rectangle enclosing the allowance-long corner zones. Full round radius: maximum bend allowance. Round with radius: size.", "交集：修剪沿折彎方向包住轉角折彎區的矩形，各區延伸長度為最大折彎展開長度。全圓：半徑為最大折彎展開長度。指定半徑圓形：半徑為尺寸值。"],
    relief_cut_area: ["Relief cut area (mm²)", "止裂切除面積 (mm²)"],
    corner_clearances: ["Flange-pair clearances (mm)", "翼板間淨距 (mm)"],
    folded_valid: ["Folded solid valid", "折彎實體有效"], flat_valid: ["Flat solid valid", "展開實體有效"],
    property: ["Property", "項目"], value: ["Value", "數值"], inspect: ["Expand measurements", "展開量測明細"],
    k_factor: ["K factor", "K 係數"], bend_table: ["Bend table", "折彎表"],
    straight: ["Straight", "直線"], round: ["Round", "圓形"], tear: ["Tear", "撕裂"], square: ["Square", "方形"],
    rectangle: ["Rectangle", "矩形"], polygon: ["Polygon", "多邊形"],
    rule: ["Rule", "規則"], thickness: ["Thickness (mm)", "厚度 (mm)"], state: ["State", "狀態"],
    angle: ["Angle (°)", "角度 (°)"], R: ["R (mm)", "R (mm)"], K: ["K", "K"], BA: ["BA (mm)", "BA (mm)"],
    folded: ["Folded", "已折彎"], unfolded: ["Unfolded", "已展平"],
    measurements: ["Measurements (mm, mm², mm³)", "量測（mm、mm²、mm³）"],
    length: ["Developed length across bends (mm)", "跨折彎展開長度 (mm)"], width: ["Width along bend lines (mm)", "沿折線寬度 (mm)"],
    area: ["Flat area (mm²)", "展開面積 (mm²)"], bend_lines: ["Bend lines / direction", "折線／方向"],
    stale: ["Stale", "已過期"], yes: ["Yes", "是"], no: ["No", "否"], source: ["Source body", "來源本體"],
    target_flat: ["Flat pattern", "展開圖"], target_sheet: ["Formed sheet body", "已成形鈑金本體"], target_body: ["Solid body", "實體本體"],
    overlay: ["Amber: frozen flat patterns (not selectable)", "琥珀色：凍結展開圖（不可選取）"],
    hint: ["mm · degrees · point lists and tables use JSON. Blank overrides use the rule. Select a command; load a history node to edit it.", "mm・度・點列與折彎表使用 JSON。空白覆寫值使用規則。選擇指令；載入歷史節點即可編輯。"]
  };
  for (const [key, pair] of Object.entries(labels)) {
    messages.en[key] = pair[0];
    messages["zh-TW"][key] = pair[1];
  }
  for (const command of commands) {
    for (const locale of ["en", "zh-TW"]) {
      messages[locale][command.op] = command[locale === "en" ? "en" : "zh"];
      for (const field of command.fields) messages[locale][command.op + "." + field.name] = field[locale === "en" ? "en" : "zh"];
    }
  }

  function numeric(value, name, minimum = -Infinity, maximum = Infinity) {
    if ((typeof value === "string" && value.trim() === "") || value === null || value === undefined || !Number.isFinite(Number(value))
        || Number(value) < minimum || Number(value) > maximum) throw new Error(name + ": invalid number");
    return Number(value);
  }
  function text(value, name) {
    if (typeof value !== "string" || !value.trim()) throw new Error(name + ": required");
    return value.trim();
  }
  function json(value, name) {
    try { return typeof value === "string" ? JSON.parse(value) : structuredClone(value); }
    catch (_) { throw new Error(name + ": invalid JSON"); }
  }
  function points(value, name, count, exact = false) {
    const result = json(value, name);
    if (!Array.isArray(result) || (exact ? result.length !== count : result.length < count)
        || result.some(p => !Array.isArray(p) || p.length !== 2 || p.some(v => typeof v !== "number" || !Number.isFinite(v)))) {
      throw new Error(name + ": expected finite 2D points");
    }
    return result;
  }
  function buildArgs(op, v) {
    if (!commands.some(c => c.op === op) || !v || typeof v !== "object") throw new Error("Unsupported sheet-metal command");
    const n = (key, min, max) => numeric(v[key], key, min, max);
    const positive = key => {
      const value = n(key, 0);
      if (value === 0) throw new Error(key + ": must be positive");
      return value;
    };
    const angle = (signed = false) => {
      const a = n("angle", signed ? -180 : 0, 180);
      if (a === 0 || Math.abs(a) === 180) throw new Error("angle: magnitude must be between 0 and 180 degrees");
      return a;
    };
    const override = () => {
      const o = {};
      if (v.override_R !== "" && v.override_R !== undefined) o.bend_radius = n("override_R", 0);
      if (v.override_K !== "" && v.override_K !== undefined) o.k_factor = n("override_K", 0, 1);
      return Object.keys(o).length ? { override: o } : {};
    };
    if (op === "sm_rule") {
      const unfold = { method: v.method };
      if (v.method === "bend_table") unfold.table = text(v.table, "table");
      else if (v.method !== "k_factor") throw new Error("Unsupported unfold method");
      const args = { rule: {
        name: text(v.name, "name"), description: v.description || "", material: v.material || "", units: "mm",
        thickness: positive("thickness"), bend_radius: n("bend_radius", 0), k_factor: n("k_factor", 0, 1), min_gap: positive("min_gap"),
        unfold, bend_relief: { shape: v.relief_shape, width: positive("relief_width"), depth: positive("relief_depth"), remnant: n("remnant", 0) },
        corner_relief_2: { shape: v.corner_shape, size: positive("corner_size") },
        corner_relief_3: { shape: v.corner3_shape, size: positive("corner3_size") }
      } };
      if (v.method === "bend_table") args.tables = json(v.tables, "tables");
      return args;
    }
    if (op === "sm_base_flange") {
      const profile = v.mode === "polygon" ? points(v.profile, "profile", 3)
        : [[0, 0], [positive("width"), 0], [positive("width"), positive("height")], [0, positive("height")]];
      return { rule: text(v.rule, "rule"), profile };
    }
    if (op === "sm_contour_flange") return { rule: text(v.rule, "rule"), path: points(v.path, "path", 2), width: positive("width"), leg_interpretation: "tangent", ...override() };
    if (op === "sm_update_flat_pattern" || op === "sm_delete_flat_pattern") return { flat_id: text(v.flat_id, "flat_id") };
    const args = { body_id: text(v.body_id, "body_id") };
    if (op === "sm_edge_flange") {
      const edge = n("edge", 0);
      if (!Number.isInteger(edge)) throw new Error("edge: expected integer index");
      return { ...args, face: text(v.face ?? "f0", "face"), edge, angle: angle(true), height: positive("height"), height_datum: "tangent", offsets: { start: n("start", 0), end: n("end", 0) }, ...override() };
    }
    if (op === "sm_convert") return { ...args, rule: text(v.rule, "rule") };
    if (op === "sm_fold") return { ...args, face: text(v.face, "face"), line: points(v.line, "line", 2, true), angle: angle(), bend_radius: n("bend_radius", 0), location: "centerline" };
    if (op === "sm_unfold" || op === "sm_refold") return { ...args, bend_id: text(v.bend_id, "bend_id") };
    if (op === "sm_rip") {
      const ends = points([json(v.start, "start"), json(v.end, "end")], "rip", 2, true);
      return { ...args, start: ends[0], end: ends[1], ...(v.gap === "" || v.gap === undefined ? {} : { gap: positive("gap") }) };
    }
    if (op === "sm_corner_relief") {
      const bends = [text(v.bend1, "bend1"), text(v.bend2, "bend2")];
      if (v.bend_count === "3") bends.push(text(v.bend3, "bend3"));
      else if (v.bend_count !== "2") throw new Error("Expected two or three bends");
      if (new Set(bends).size !== bends.length) throw new Error("Select distinct bends");
      return { ...args, bends, shape: v.bend_count === "3" ? v.mode3 : v.shape, size: positive("size") };
    }
    return args;
  }

  function valuesFromNode(node) {
    const p = structuredClone(node.params);
    if (node.op === "sm_rule") return { ...p.rule, method: p.rule.unfold.method, table: p.rule.unfold.table || "",
      tables: JSON.stringify(p.tables || {}), relief_shape: p.rule.bend_relief.shape, relief_width: p.rule.bend_relief.width,
      relief_depth: p.rule.bend_relief.depth, remnant: p.rule.bend_relief.remnant,
      corner_shape: p.rule.corner_relief_2.shape, corner_size: p.rule.corner_relief_2.size,
      corner3_shape: p.rule.corner_relief_3?.shape || "intersection", corner3_size: p.rule.corner_relief_3?.size ?? 2 };
    const v = { ...p, ...p.offsets, mode: "polygon", override_R: p.override?.bend_radius ?? "", override_K: p.override?.k_factor ?? "" };
    for (const key of ["profile", "path", "line", "start", "end"]) if (Array.isArray(p[key])) v[key] = JSON.stringify(p[key]);
    if (node.op === "sm_edge_flange") v.face = p.face || "f0";
    if (p.bends) {
      [v.bend1, v.bend2, v.bend3] = p.bends;
      v.bend_count = String(p.bends.length);
      if (p.bends.length === 3) v.mode3 = p.shape || "intersection";
    }
    return v;
  }

  function formatNumber(value) {
    return Number.isFinite(value) ? Number(value.toFixed(6)).toString() : "—";
  }
  function formatValue(value) {
    if (typeof value === "number") return formatNumber(value);
    if (Array.isArray(value)) return value.map(formatValue).join(", ");
    if (value && typeof value === "object") return Object.entries(value).map(([k, v]) => k + ": " + formatValue(v)).join("; ");
    return String(value ?? "—");
  }
  function readoutRows(state, t = key => key) {
    const rows = [];
    const measurements = [];
    for (const sheet of state?.sheets || []) {
      for (const key of ["rule", "thickness"]) rows.push({ id: "sheet-" + sheet.id + "-" + key, owner: sheet.id, label: t(key), value: formatValue(sheet[key]) });
      for (const bend of sheet.bends) for (const key of ["state", "angle", "R", "K", "BA"]) {
        rows.push({ id: "sheet-" + sheet.id + "-bend-" + bend.id + "-" + key, owner: sheet.id + " / " + bend.id,
          label: t(key), value: key === "state" ? t(bend[key]) : formatValue(bend[key]) });
      }
      for (const [key, value] of Object.entries(sheet.measurements)) measurements.push({ id: "sheet-" + sheet.id + "-measurement-" + key, owner: sheet.id, label: t("measurements") + " / " + (["relief_cut_area", "corner_clearances", "folded_valid", "flat_valid"].includes(key) ? t(key) : key), value: formatValue(value), detail: value !== null && typeof value === "object" });
    }
    for (const flat of state?.flat_patterns || []) for (const key of ["source", "length", "width", "area", "bend_lines", "stale"]) {
      rows.push({ id: "flat-" + flat.id + "-" + key, owner: flat.id, label: t(key),
        value: key === "stale" ? t(flat.stale ? "yes" : "no") : formatValue(flat[key] ?? flat.snapshot?.[key]) });
    }
    return rows.concat(measurements);
  }

  function deleteTargets(mesh = {}, t = key => key) {
    const state = mesh.sheet_metal || {};
    const sheets = new Set((state.sheets || []).map(item => item.id));
    return [
      ...(state.flat_patterns || []).map(item => ({ id: item.id, label: item.id + " · " + t("target_flat") })),
      ...(mesh.bodies || []).map(item => ({ id: item.id, label: item.id + " · " + t(sheets.has(item.id) ? "target_sheet" : "target_body") }))
    ];
  }

  function overlayPlacement(modelBox, flatBox, index = 0) {
    const offset = [modelBox.max[0] + 15 + index * (flatBox.max[0] - flatBox.min[0] + 15) - flatBox.min[0], modelBox.min[1] - flatBox.min[1], modelBox.min[2] - flatBox.min[2]];
    return { offset, bbox: { min: flatBox.min.map((v, i) => v + offset[i]), max: flatBox.max.map((v, i) => v + offset[i]) } };
  }
  function faceChoices(state, bodyId) {
    return [...(state?.sheets?.find(sheet => sheet.id === bodyId)?.face_ids || [])];
  }

  return Object.freeze({ commands, messages, buildArgs, valuesFromNode, formatNumber, formatValue, readoutRows, faceChoices, deleteTargets, overlayPlacement });
});
