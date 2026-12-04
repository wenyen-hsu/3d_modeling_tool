(function (root, factory) {
  "use strict";
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else {
    root.AssemblyKinematics = api;
    root.WorkbenchUI.registerMessages("kinematics", api.messages);
  }
})(typeof globalThis === "undefined" ? this : globalThis, function () {
  "use strict";

  const messages = {
    en: {
      title: "Assembly kinematics", hint: "mm / degrees · native geometric contact stopping, not dynamics. Origin frames are component-local. Contact sets automatically stop move and drive at contact.",
      fixture: "F7 fixture", fixture_confirm: "Replace the kinematics assembly with BASE and LINK cubes? Modeled bodies and legacy assembly are kept.",
      components_fixture: "F7 components fixture", create_internal_component: "Internal Component", name: "Component name", local_point: "Local position X, Y, Z (mm)", local_transform: "Local transform", root_transform: "Root-space transform", volume: "Source volume (mm³)", external_link: "External document link", none: "None",
      operation: "Operation", apply: "Apply", ready: "Ready", running: "Working / playing frames…", done: "Completed", empty: "No kinematic components. Capture a modeled body or load the F7 fixture.",
      add_component: "Capture modeled body", ground: "Ground component", unground: "Unground component", delete_component: "Delete unused component",
      add_origin: "Create Joint Origin", delete_origin: "Delete unused Joint Origin", add_joint: "Joint existing components", as_built: "As-Built joint (keep poses)",
      constrain_components: "Constrain Components", rigid_group: "Create / merge Rigid Group", move_group: "Move Rigid Group", move_component: "Free comp. · contact stop",
      set_coordinates: "Set joint coordinate", drive: "Drive joint (contact-aware)", animate: "Animate and restore", edit_joint: "Edit coordinate limits",
      lock_joint: "Lock joint", unlock: "Unlock joint", suppress_joint: "Suppress joint", unsuppress: "Unsuppress joint", add_motion_link: "Create Motion Link", add_contact_set: "Add Contact Set pair", measure_dof: "Measure relative DOF",
      cid: "Component", new_cid: "New component ID", body_id: "Modeled source body", grounded: "Grounded", oid: "Origin", new_oid: "New origin ID", jid: "Joint", new_jid: "New joint ID", kind: "Joint type",
      parent: "Parent component", child: "Child component", parent_origin: "Parent origin", child_origin: "Child origin", point: "Point / translation X, Y, Z (mm)", z: "Z axis X, Y, Z", x: "Optional X axis (blank = automatic)",
      gid: "Group", new_gid: "New group ID", members: "Group members", translation: "Translation ΔX, ΔY, ΔZ (mm)", position: "World position X, Y, Z (mm)",
      coordinate: "Coordinate (degrees / mm)", angle: "Angle", distance: "Distance (mm)", slide: "Slide", slide_x: "X slide", slide_y: "Y slide", rx: "X rotation", ry: "Y rotation", rz: "Z rotation", value: "Value", start: "Start", end: "End", steps: "Intervals (1–100; samples = intervals + 1)", frame_ms: "Frame duration (ms)", minimum: "Minimum", maximum: "Maximum",
      lid: "New motion link ID", source: "Source joint", target: "Target joint", ratio: "Ratio", offset: "Offset", source_coordinate: "Source coordinate", target_coordinate: "Target coordinate",
      left: "Contact component A", right: "Contact component B", rid: "New constraint ID", relations: "Plane / axis relations", add_relation: "Add relation", remove: "Remove relation", relation_kind: "Relation type", plane: "Plane coincidence / distance", axis: "Axis alignment", relation_distance: "Plane distance (mm)", parent_point: "Parent plane/axis point", child_point: "Child plane/axis point", parent_z: "Parent normal / direction", child_z: "Child normal / direction",
      rigid: "Rigid", revolute: "Revolute", slider: "Slider", cylindrical: "Cylindrical", pin_slot: "Pin-Slot", planar: "Planar", ball: "Ball",
      matrix: "Component world matrices", state: "Joints / groups / links / contact pairs", dof: "Numerical relative DOF measurement", total: "Assembly DOF summary", fixed: "grounded", free: "ungrounded", invalid_vector: "Enter three finite numbers separated by commas.", invalid_number: "Enter a finite number.", invalid_identifier: "Identifier must be 1–64 characters long.", invalid_frame: "Origin axes must be nonzero and not parallel.", select: "Select…", members_required: "Select at least two group members.",
    },
    "zh-TW": {
      title: "組立運動學", hint: "毫米／度 · 原生幾何接觸停止，非動力學。原點座標架相對於元件。接觸集合會自動阻止移動與驅動穿透。",
      fixture: "載入 F7 治具", fixture_confirm: "以 BASE 與 LINK 立方體取代運動學組立？既有建模本體與舊版組立將保留。",
      components_fixture: "F7 元件治具", create_internal_component: "Internal 元件", name: "元件名稱", local_point: "區域位置 X、Y、Z（毫米）", local_transform: "區域轉換矩陣", root_transform: "根座標轉換矩陣", volume: "來源體積（立方毫米）", external_link: "外部文件連結", none: "無",
      operation: "操作", apply: "套用", ready: "就緒", running: "處理中／播放動畫影格…", done: "已完成", empty: "尚無運動學元件。請擷取建模本體或載入 F7 治具。",
      add_component: "擷取建模本體", ground: "固定元件至世界", unground: "解除元件固定", delete_component: "刪除未使用元件",
      add_origin: "建立關節原點", delete_origin: "刪除未使用關節原點", add_joint: "為既有元件建立關節", as_built: "依現況建立關節（保留位姿）",
      constrain_components: "約束元件", rigid_group: "建立／合併剛性群組", move_group: "移動剛性群組", move_component: "自由元件・接觸即停",
      set_coordinates: "設定關節座標", drive: "驅動關節（接觸停止）", animate: "播放動畫並還原", edit_joint: "編輯座標限位",
      lock_joint: "鎖定關節", unlock: "解除關節鎖定", suppress_joint: "抑制關節", unsuppress: "解除關節抑制", add_motion_link: "建立運動連結", add_contact_set: "新增接觸集合配對", measure_dof: "量測相對自由度",
      cid: "元件", new_cid: "新元件識別碼", body_id: "建模來源本體", grounded: "固定至世界", oid: "原點", new_oid: "新原點識別碼", jid: "關節", new_jid: "新關節識別碼", kind: "關節類型",
      parent: "父元件", child: "子元件", parent_origin: "父元件原點", child_origin: "子元件原點", point: "點／平移 X、Y、Z（毫米）", z: "Z 軸方向 X、Y、Z", x: "選用 X 軸方向（留空自動決定）",
      gid: "群組", new_gid: "新群組識別碼", members: "群組成員", translation: "平移 ΔX、ΔY、ΔZ（毫米）", position: "世界位置 X、Y、Z（毫米）",
      coordinate: "座標（度／毫米）", angle: "角度", distance: "距離（毫米）", slide: "滑移", slide_x: "X 方向滑移", slide_y: "Y 方向滑移", rx: "X 軸轉角", ry: "Y 軸轉角", rz: "Z 軸轉角", value: "數值", start: "起始值", end: "終止值", steps: "區間數（1–100；影格數為區間數加一）", frame_ms: "每影格時間（毫秒）", minimum: "最小值", maximum: "最大值",
      lid: "新運動連結識別碼", source: "來源關節", target: "目標關節", ratio: "比例", offset: "偏移量", source_coordinate: "來源座標", target_coordinate: "目標座標",
      left: "接觸元件 A", right: "接觸元件 B", rid: "新約束識別碼", relations: "平面／軸線約束", add_relation: "新增約束", remove: "移除此約束", relation_kind: "約束類型", plane: "平面重合／距離", axis: "軸線對齊", relation_distance: "平面距離（毫米）", parent_point: "父平面／軸線上的點", child_point: "子平面／軸線上的點", parent_z: "父法向量／方向", child_z: "子法向量／方向",
      rigid: "剛性", revolute: "轉動", slider: "滑動", cylindrical: "圓柱", pin_slot: "銷槽", planar: "平面", ball: "球形",
      matrix: "元件世界轉換矩陣", state: "關節／群組／運動連結／接觸配對", dof: "相對自由度數值量測", total: "組立自由度摘要", fixed: "已固定", free: "未固定", invalid_vector: "請輸入以逗號分隔的三個有限數值。", invalid_number: "請輸入有限數值。", invalid_identifier: "識別碼長度必須為 1 至 64 個字元。", invalid_frame: "原點方向軸不得為零向量或互相平行。", select: "請選取…", members_required: "請至少選取兩個群組成員。",
    },
  };

  const f = (key, type = "text", value = "", label = key) => ({ key, type, value, label });
  const cid = () => f("cid", "components", "LINK");
  const jid = () => f("jid", "joints");
  const parents = () => [f("parent", "components", "BASE"), f("child", "components", "LINK")];
  const origin = () => [f("point", "vector", "0, 0, 0"), f("z", "vector", "0, 0, 1"), f("x", "optional_vector")];
  const coordinates = { rigid: [], fixed: [], revolute: ["angle"], slider: ["distance"], prismatic: ["distance"], cylindrical: ["angle", "slide"], pin_slot: ["angle", "slide"], planar: ["slide_x", "slide_y", "angle"], spherical: ["rx", "ry", "rz"], ball: ["rx", "ry", "rz"] };
  const schemas = {
    create_internal_component: [f("cid", "text", "C1", "new_cid"), f("name", "text", "C1"), f("body_id", "bodies", "BODY-A"), f("parent", "text", "ROOT"), f("point", "vector", "0, 0, 0", "local_point"), f("z", "vector", "0, 0, 1"), f("x", "optional_vector")],
    add_component: [f("cid", "text", "C3", "new_cid"), f("body_id", "bodies"), f("position", "vector", "30, 0, 0"), f("grounded", "checkbox", false)],
    ground: [cid()], unground: [cid()], delete_component: [cid()],
    add_origin: [f("oid", "text", "origin1", "new_oid"), cid(), ...origin()], delete_origin: [f("oid", "origins")],
    add_joint: [f("jid", "text", "joint1", "new_jid"), f("kind", "kinds"), ...parents(), f("parent_origin", "origins", "base_origin"), f("child_origin", "origins", "link_origin")],
    as_built: [f("jid", "text", "joint1", "new_jid"), f("kind", "kinds"), ...parents(), ...origin()],
    constrain_components: [f("rid", "text", "constraint1"), ...parents(), f("relations", "relations")],
    rigid_group: [f("gid", "text", "group1", "new_gid"), f("members", "members")],
    move_group: [f("gid", "groups"), f("translation", "vector", "10, 0, 0")],
    move_component: [cid(), f("position", "vector", "10, 0, 0")],
    set_coordinates: [jid(), f("coordinate", "coordinate"), f("value", "number", "10")],
    drive: [jid(), f("coordinate", "coordinate"), f("start", "number", "0"), f("end", "number", "90"), f("steps", "number", "2")],
    animate: [jid(), f("coordinate", "coordinate"), f("start", "number", "0"), f("end", "number", "45"), f("steps", "number", "2"), f("frame_ms", "number", "350")],
    edit_joint: [jid(), f("coordinate", "coordinate"), f("minimum", "number", "-30"), f("maximum", "number", "60")],
    lock_joint: [jid()], unlock: [jid()], suppress_joint: [jid()], unsuppress: [jid()],
    add_motion_link: [f("lid", "text", "motion1"), f("source", "joints"), f("source_coordinate", "coordinate"), f("target", "joints"), f("target_coordinate", "coordinate"), f("ratio", "number", "-2"), f("offset", "number", "0")],
    add_contact_set: [f("left", "components", "BASE"), f("right", "components", "LINK")], measure_dof: parents(),
  };

  function vector(value, optional = false) {
    if (optional && !String(value).trim()) return undefined;
    const entries = String(value).split(/[,，]/).map((part) => part.trim());
    const result = entries.map(Number);
    if (entries.length !== 3 || entries.some((part) => !part) || result.some((v) => !Number.isFinite(v))) throw new Error("invalid_vector");
    return result;
  }
  function number(value) {
    if (!String(value).trim() || !Number.isFinite(Number(value))) throw new Error("invalid_number");
    return Number(value);
  }
  function frame(point, z, x) {
    const dot = (a, b) => a.reduce((sum, value, i) => sum + value * b[i], 0);
    const unit = (a) => { const n = Math.hypot(...a); if (n < 1e-12) throw new Error("invalid_frame"); return a.map((v) => v / n); };
    z = unit(z);
    x = x || (Math.abs(z[0]) < 0.8 ? [1, 0, 0] : [0, 1, 0]);
    x = unit(x.map((v, i) => v - dot(x, z) * z[i]));
    const y = [z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0]];
    return [0, 1, 2].map((i) => [x[i], y[i], z[i], point[i]]).concat([[0, 0, 0, 1]]);
  }
  function buildRequest(action, values, state) {
    const args = {};
    for (const spec of schemas[action] || []) {
      const value = values[spec.key];
      if (spec.type === "number") args[spec.key] = number(value);
      else if (["vector", "optional_vector"].includes(spec.type)) {
        const parsed = vector(value, spec.type === "optional_vector");
        if (parsed) args[spec.key] = parsed;
      } else args[spec.key] = value;
    }
    if (action === "add_component" || action === "move_component") {
      const previous = action === "move_component" && state?.components[args.cid]?.pose;
      args.pose = previous ? previous.map((row) => row.slice()) : frame([0, 0, 0], [0, 0, 1]);
      args.position.forEach((value, i) => { args.pose[i][3] = value; });
      delete args.position;
    }
    if (action === "as_built") { args.world_origin = frame(args.point, args.z, args.x); delete args.point; delete args.z; delete args.x; }
    if (action === "create_internal_component") { args.local_transform = frame(args.point, args.z, args.x); delete args.point; delete args.z; delete args.x; }
    if (action === "constrain_components") args.relations = values.relations.map((row) => ({ kind: row.kind, parent_frame: frame(vector(row.parent_point), vector(row.parent_z)), child_frame: frame(vector(row.child_point), vector(row.child_z)), ...(row.kind === "plane" ? { distance: number(row.distance) } : {}) }));
    if (action === "rigid_group" && args.members.length < 2) throw new Error("members_required");
    if (action === "set_coordinates") { args.coordinates = { [args.coordinate]: args.value }; delete args.coordinate; delete args.value; }
    if (action === "edit_joint") { args.limits = { [args.coordinate]: [args.minimum, args.maximum] }; delete args.coordinate; delete args.minimum; delete args.maximum; }
    if (action === "animate") { args.restore = true; delete args.frame_ms; }
    if (action === "unlock") { action = "lock_joint"; args.locked = false; }
    if (action === "unsuppress") { action = "suppress_joint"; args.suppressed = false; }
    if (action === "add_contact_set") { args.pairs = [[args.left, args.right]]; delete args.left; delete args.right; }
    return { action: "kin_" + action, ...args };
  }

  function transformedMesh(mesh, pose) {
    const transform = (values) => {
      const result = [];
      for (let index = 0; index < values.length; index += 3) {
        for (let row = 0; row < 3; row++) result.push(pose[row][3] + pose[row][0] * values[index] + pose[row][1] * values[index + 1] + pose[row][2] * values[index + 2]);
      }
      return result;
    };
    return { ...mesh, positions: transform(mesh.positions), edges: (mesh.edges || []).map(transform) };
  }
  function sceneGeometry(state) {
    const parts = Object.entries(state?.components || {}).map(([id, component]) => ({ id, ...transformedMesh(state.geometry[id], component.pose) }));
    const points = parts.flatMap((part) => part.positions);
    const min = [Infinity, Infinity, Infinity], max = [-Infinity, -Infinity, -Infinity];
    points.forEach((value, index) => { const axis = index % 3; min[axis] = Math.min(min[axis], value); max[axis] = Math.max(max[axis], value); });
    return { parts, bbox: parts.length ? { min, max } : null };
  }

  function mount({ root, document, ui, post, show, preview, isBusy, setBusy, confirm = () => true, delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms)) }) {
    let payload = null, measurement = null;
    const fields = new Map(), relations = [];
    let relationSerial = 0;
    const t = (key) => ui.t("kinematics." + key);
    function element(tag, key, parent = root) {
      const node = document.createElement(tag);
      if (key) { node.dataset.kinLabel = key; node.textContent = t(key); }
      parent.appendChild(node); return node;
    }
    element("h2", "title"); element("p", "hint").className = "hint";
    const fixture = element("button", "fixture"); fixture.type = "button"; fixture.id = "kin-fixture";
    const componentsFixture = element("button", "components_fixture"); componentsFixture.type = "button"; componentsFixture.id = "kin-components-fixture";
    const controls = element("fieldset");
    const actionLabel = element("label", null, controls); element("span", "operation", actionLabel);
    const action = element("select", null, actionLabel); action.id = "kin-operation";
    for (const key of Object.keys(schemas)) { const option = element("option", key, action); option.value = key; }
    const form = element("form", null, controls); form.id = "kin-form";
    const fieldHost = element("div", null, form);
    const submit = element("button", "apply", form); submit.type = "submit";
    const error = element("div"); error.id = "kin-error"; error.className = "readout error"; error.setAttribute("role", "alert");
    const status = element("div", "ready"); status.id = "kin-status"; status.setAttribute("role", "status");
    function setStatus(key) {
      status.dataset.kinLabel = key;
      status.textContent = t(key);
    }
    element("h3", "dof"); const dof = element("pre"); dof.id = "kin-dof";
    element("h3", "matrix"); const matrices = element("div"); matrices.id = "kin-matrices";
    const details = element("details"); element("summary", "state", details); const hierarchy = element("pre", null, details); hierarchy.id = "kin-state";

    function options(spec) {
      const state = payload?.kinematics;
      if (spec.type === "bodies") return (payload?.bodies || []).map((body) => [body.id, body.id]);
      if (spec.type === "kinds") return ["rigid", "revolute", "slider", "cylindrical", "pin_slot", "planar", "ball"].map((key) => [key, t(key)]);
      if (spec.type === "coordinate") {
        const owner = spec.key === "source_coordinate" ? "source" : spec.key === "target_coordinate" ? "target" : "jid";
        return Object.keys(state?.joints[fields.get(owner)?.value]?.coordinates || {}).map((key) => [key, t(key) + (["angle", "rx", "ry", "rz"].includes(key) ? " (°)" : " (mm)")]);
      }
      const category = spec.type === "members" ? "components" : spec.type;
      return Object.entries(state?.[category] || {}).map(([key, item]) => [key, item.component ? `${key} · ${item.component}` : key]);
    }
    function fill(select, choices, preferred) {
      select.replaceChildren();
      for (const [value, text] of choices) { const opt = element("option", null, select); opt.value = value; opt.textContent = text; }
      if (!choices.length) { const opt = element("option", "select", select); opt.value = ""; }
      select.value = choices.some(([value]) => value === preferred) ? preferred : (choices[0]?.[0] || "");
    }
    function input(spec, host, registry = fields) {
      const label = element("label", null, host); element("span", spec.label, label);
      const selects = ["components", "origins", "joints", "groups", "bodies", "kinds", "coordinate", "relation_kind"].includes(spec.type);
      const node = element(selects ? "select" : "input", null, label);
      node.id = `kin-${registry === fields ? "" : "relation-"}${spec.key}-${registry === fields ? "field" : relationSerial}`;
      node.setAttribute("aria-label", t(spec.label)); node.dataset.kinAria = spec.label;
      if (selects) fill(node, spec.type === "relation_kind" ? [["plane", t("plane")], ["axis", t("axis")]] : options(spec), spec.value);
      else { node.type = spec.type === "checkbox" ? "checkbox" : spec.type === "number" ? "number" : "text"; node.step = "any"; node.value = spec.value; node.checked = spec.value === true; }
      registry.set(spec.key, node); return node;
    }
    function addRelation(axis = "0, 0, 1", distance = "0") {
      relationSerial += 1;
      const row = element("fieldset", null, fieldHost); element("legend", "relations", row);
      const registry = new Map();
      for (const spec of [f("kind", "relation_kind", "plane", "relation_kind"), f("parent_point", "vector", "0, 0, 0"), f("parent_z", "vector", axis), f("child_point", "vector", "0, 0, 0"), f("child_z", "vector", axis), f("distance", "number", distance, "relation_distance")]) input(spec, row, registry);
      registry.get("kind").addEventListener("change", () => { registry.get("distance").disabled = registry.get("kind").value === "axis"; });
      const remove = element("button", "remove", row); remove.type = "button";
      const record = { row, registry }; relations.push(record);
      remove.addEventListener("click", () => { row.remove(); relations.splice(relations.indexOf(record), 1); });
    }
    function refreshOptions() {
      for (const spec of schemas[action.value]) {
        const node = fields.get(spec.key);
        if (node?.tagName === "SELECT") fill(node, options(spec), node.value || spec.value);
      }
    }
    function renderForm() {
      fields.clear(); relations.length = 0; fieldHost.replaceChildren();
      for (const spec of schemas[action.value]) {
        if (spec.type === "relations") {
          const add = element("button", "add_relation", fieldHost); add.type = "button";
          add.addEventListener("click", () => addRelation());
          addRelation("1, 0, 0", "15"); addRelation("0, 1, 0"); addRelation();
        } else if (spec.type === "members") {
          const group = element("fieldset", null, fieldHost); element("legend", "members", group);
          group.id = "kin-members-field";
          for (const [value] of options(spec)) { const label = element("label", null, group); const node = element("input", null, label); node.type = "checkbox"; node.value = value; label.appendChild(document.createTextNode(value)); }
          fields.set("members", group);
        } else input(spec, fieldHost);
      }
      fieldHost.querySelectorAll("select").forEach((node) => node.addEventListener("change", () => {
        for (const spec of schemas[action.value].filter((item) => item.type === "coordinate")) fill(fields.get(spec.key), options(spec), fields.get(spec.key).value);
      }));
    }
    function renderState() {
      const state = payload?.kinematics;
      matrices.replaceChildren();
      if (!Object.keys(state?.components || {}).length) element("p", "empty", matrices);
      for (const [cid, component] of Object.entries(state?.components || {})) {
        const heading = element("h4", null, matrices); heading.textContent = `${component.path || cid} · ${t(component.grounded ? "fixed" : "free")}`;
        if (component.kind === "internal") {
          const info = element("p", null, matrices); info.textContent = `${t("create_internal_component")} · ${component.source_body_id} · ${t("volume")}: ${component.volume_mm3} · ${t("external_link")}: ${t("none")}`;
          element("h4", "root_transform", matrices);
        }
        const value = element("pre", null, matrices); value.textContent = component.pose.map((row) => row.map((v) => Number(v).toFixed(6)).join("  ")).join("\n");
        if (component.kind === "internal") {
          element("h4", "local_transform", matrices);
          const local = element("pre", null, matrices); local.textContent = component.local_transform.map((row) => row.map((v) => Number(v).toFixed(6)).join("  ")).join("\n");
        }
      }
      hierarchy.textContent = JSON.stringify(state ? { components: state.components, joints: state.joints, groups: state.groups, links: state.links, contacts: state.contacts, origins: state.origins, constraints: state.constraints } : {}, null, 2);
      dof.textContent = `${t("total")}: ${state?.dof?.total ?? "—"}\n` + (measurement ? JSON.stringify(measurement, null, 2) : "—");
    }
    function update(next, measured) {
      payload = next; measurement = measured || null; refreshOptions();
      if (action.value === "rigid_group") renderForm();
      renderState();
    }
    function showError(failure) {
      const message = failure.payload?.error || failure.message;
      const key = message === "expected a 1–64 character identifier" ? "invalid_identifier"
        : messages.en[message] ? message : null;
      if (key) {
        error.dataset.kinLabel = key;
        error.textContent = t(key);
      } else {
        delete error.dataset.kinLabel;
        error.textContent = message;
      }
    }
    async function execute(body, animate = false, frameMs = 350) {
      if (isBusy()) return;
      setBusy(true); error.textContent = ""; delete error.dataset.kinLabel; setStatus("running");
      let result;
      try {
        result = await post("/api/assembly", body);
        if (animate) {
          try { for (const frame of result.frames || []) { preview(frame); await delay(frameMs); } }
          finally { preview(result.kinematics); }
        }
        show(result); update(result, body.action === "kin_measure_dof" ? result.result : null);
        setStatus("done");
        return result;
      } catch (failure) {
        showError(failure);
        setStatus("ready");
        if (result && animate) { show(result); update(result); }
      } finally { setBusy(false); }
    }
    action.addEventListener("change", renderForm);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (isBusy()) return;
      try {
        const values = {};
        for (const spec of schemas[action.value]) {
          const node = fields.get(spec.key);
          if (spec.type === "relations") values.relations = relations.map(({ registry }) => Object.fromEntries([...registry].map(([key, value]) => [key, value.value])));
          else if (spec.type === "members") values.members = [...node.querySelectorAll("input")].filter((input) => input.checked).map((input) => input.value);
          else values[spec.key] = spec.type === "checkbox" ? node.checked : node.value;
        }
        const body = buildRequest(action.value, values, payload?.kinematics);
        const ms = action.value === "animate" ? Math.min(5000, Math.max(50, number(values.frame_ms))) : 350;
        await execute(body, action.value === "animate", ms);
      } catch (failure) { showError(failure); }
    });
    fixture.addEventListener("click", async () => { if (!isBusy() && confirm(t("fixture_confirm"))) await execute({ action: "kin_fixture" }); });
    componentsFixture.addEventListener("click", async () => {
      const result = await execute({ action: "kin_components_fixture" });
      if (result) { action.value = "create_internal_component"; renderForm(); }
    });
    function translate() {
      root.querySelectorAll("[data-kin-label]").forEach((node) => { node.textContent = t(node.dataset.kinLabel); });
      root.querySelectorAll("[data-kin-aria]").forEach((node) => node.setAttribute("aria-label", t(node.dataset.kinAria)));
      refreshOptions(); renderState();
    }
    action.value = "add_component"; renderForm(); renderState();
    return { update, translate, setBusy: (busy) => { controls.disabled = busy; fixture.disabled = busy; componentsFixture.disabled = busy; }, execute };
  }

  return { messages, schemas, coordinates, vector, frame, buildRequest, transformedMesh, sceneGeometry, mount };
});
