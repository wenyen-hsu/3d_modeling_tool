(function (root, factory) {
  "use strict";
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.FormTools = api;
})(typeof globalThis === "undefined" ? this : globalThis, function () {
  "use strict";

  const CREATE = ["box", "cylinder", "sphere", "torus", "plane", "quadball", "pipe", "face",
    "sketch_extrude", "sketch_revolve", "sketch_loft", "sketch_sweep"].map((name) => `form_${name}`);
  const MODIFY = ["edit_form", "insert_edge", "insert_point", "subdivide", "bevel_edge", "bridge",
    "crease", "uncrease", "cylindrify", "edit_by_curve", "erase_fill", "fill_hole", "flatten",
    "freeze", "unfreeze", "interpolate", "match", "merge_edge", "pull", "slide_edge", "smooth",
    "straighten", "thicken", "unweld", "weld"];
  const CONVERT = ["form_to_brep", "form_from_brep_face", "form_from_quad_mesh"];
  const NAMES = {
    form_box: ["Box", "方塊"], form_cylinder: ["Cylinder", "圓柱"], form_sphere: ["Sphere", "球體"],
    form_torus: ["Torus", "圓環"], form_plane: ["Plane", "平面"], form_quadball: ["Quadball", "四邊球"],
    form_pipe: ["Pipe", "管體"], form_face: ["Face", "面"],
    form_sketch_extrude: ["From sketch: Extrude", "從草圖：擠出"],
    form_sketch_revolve: ["From sketch: Revolve", "從草圖：旋轉"],
    form_sketch_loft: ["From sketch: Loft", "從草圖：斷面混成"],
    form_sketch_sweep: ["From sketch: Sweep", "從草圖：掃掠"],
    edit_form: ["Edit Form", "編輯造型"], insert_edge: ["Insert Edge", "插入邊"],
    insert_point: ["Insert Point", "插入點"], subdivide: ["Subdivide", "細分"],
    bevel_edge: ["Bevel Edge", "斜切邊"], bridge: ["Bridge", "橋接"], crease: ["Crease", "銳化"],
    uncrease: ["Uncrease", "取消銳化"], cylindrify: ["Cylindrify", "圓柱化"],
    edit_by_curve: ["Edit by Curve", "依曲線編輯"], erase_fill: ["Erase and Fill", "刪除並填補"],
    fill_hole: ["Fill Hole", "填孔"], flatten: ["Flatten", "平面化"], freeze: ["Freeze", "凍結"],
    unfreeze: ["Unfreeze", "解除凍結"], interpolate: ["Interpolate", "插值"], match: ["Match", "匹配"],
    merge_edge: ["Merge Edge", "合併邊"], pull: ["Pull", "投影拉附"], slide_edge: ["Slide Edge", "滑動邊"],
    smooth: ["Smooth", "平滑"], straighten: ["Straighten", "拉直"], thicken: ["Thicken", "加厚"],
    unweld: ["Unweld Edges", "拆焊邊"], weld: ["Weld Vertices", "焊接頂點"],
    form_to_brep: ["T-spline → BRep", "T 樣條 → 邊界表示"],
    form_from_brep_face: ["BRep face → T-spline", "邊界面 → T 樣條"],
    form_from_quad_mesh: ["Quad mesh → T-spline", "四邊網格 → T 樣條"],
    form_finish: ["Finish Form", "完成造型"], form_edit: ["Reopen / Edit Form", "重新開啟／編輯造型"],
  };
  const LABELS = {
    origin: ["Origin [x,y,z]", "原點 [x,y,z]"], center: ["Center [x,y,z]", "中心 [x,y,z]"],
    length: ["Length", "長度"], width: ["Width", "寬度"], height: ["Height", "高度"],
    divisions: ["Divisions", "分割數"], radius: ["Radius / auto", "半徑／auto"], sides: ["Sides", "邊數"],
    height_divisions: ["Height divisions", "高度分割數"], longitude: ["Longitude", "經向分割數"],
    latitude: ["Latitude", "緯向分割數"], major_radius: ["Major radius", "主半徑"],
    minor_radius: ["Minor radius", "管半徑"], major_sides: ["Major sides", "主環邊數"],
    minor_sides: ["Minor sides", "管環邊數"], path: ["Path (JSON points)", "路徑（JSON 點列）"],
    points: ["Points (JSON)", "點列（JSON）"], profile: ["Profile (JSON; blank = latest sketch)", "輪廓（JSON；留白使用最新草圖）"],
    distance: ["Distance", "距離"], axis_origin: ["Axis origin [x,y,z]", "軸線原點 [x,y,z]"],
    axis_dir: ["Axis direction [x,y,z]", "軸線方向 [x,y,z]"], angle_deg: ["Angle (degrees)", "角度（度）"],
    segments: ["Segments", "分段數"], second_profile: ["Second profile (JSON; optional)", "第二輪廓（JSON；選填）"],
    offset: ["Offset [x,y,z]", "偏移 [x,y,z]"], scale: ["Scale", "比例"],
    diameters: ["Segment diameters [mm]", "各路徑區段直徑 [mm]"],
    weight: ["Binary crease weight (0 / 1)", "二元銳邊權重（0／1）"],
    direction: ["Direction (JSON; optional)", "方向（JSON；選填）"],
    translate: ["Translation [x,y,z]", "位移 [x,y,z]"], rotate_deg: ["Rotation (degrees)", "旋轉角度（度）"],
    pivot: ["Pivot [x,y,z]", "旋轉中心 [x,y,z]"], edge: ["Edge a-b", "邊 a-b"],
    edges: ["Edges a-b, c-d", "邊 a-b, c-d"], face_ids: ["Face IDs", "面 ID"], t: ["t", "t"],
    loop_a: ["Boundary loop A", "邊界環 A"], loop_b: ["Boundary loop B", "邊界環 B"],
    chain_a: ["Boundary chain A", "邊界鏈 A"], chain_b: ["Boundary chain B", "邊界鏈 B"],
    form_id_b: ["Other form ID (optional)", "另一造型 ID（選填）"],
    curve: ["Curve (JSON points)", "曲線（JSON 點列）"], falloff: ["Falloff", "衰減係數"],
    boundary_vertex: ["Boundary vertex ID", "邊界頂點 ID"], mode: ["Mode", "模式"],
    plane: ["Plane (JSON; blank = best fit)", "平面（JSON；留白自動擬合）"],
    iterations: ["Iterations", "迭代次數"], factor: ["Smoothing factor", "平滑係數"], body_id: ["Target solid ID", "目標實體 ID"],
    edge_id: ["BRep edge ID", "邊界邊 ID"], thickness: ["Thickness", "厚度"],
    tolerance: ["Tolerance", "公差"], face_id: ["BRep face ID", "邊界面 ID"],
    nu: ["U samples", "U 取樣數"], nv: ["V samples", "V 取樣數"],
    vertices: ["Vertices (JSON)", "頂點（JSON）"], faces: ["Quad faces (JSON)", "四邊面（JSON）"],
    caps: ["Cap ends (true / false)", "封閉端部（true / false）"],
    profile_id: ["Profile sketch ID", "輪廓草圖 ID"], source_sketch_id: ["Source sketch ID", "來源草圖 ID"],
    second_profile_id: ["Second profile sketch ID", "第二輪廓草圖 ID"], path_id: ["Path sketch ID", "路徑草圖 ID"],
    point_ids: ["Point IDs (JSON)", "點 ID（JSON）"], opposite_edge: ["Opposite edge", "相對邊"],
    fixed_vertex_ids: ["Fixed boundary vertex IDs", "固定邊界頂點 ID"],
    boundary_edge: ["Hole boundary edge ID", "洞口邊界邊 ID"],
    surface_point_ids: ["Surface point IDs (JSON)", "曲面點 ID（JSON）"],
    position: ["Bevel position", "斜切位置"], edge_count: ["Bevel edge count", "斜切邊數"],
    smoothing_rate: ["Smoothing rate", "平滑率"], associative: ["Associative (true / false)", "關聯（true / false）"],
    pull_type: ["Pull type: control_points / surface_points", "拉附類型：control_points / surface_points"],
    selection_mode: ["Selection mode: window", "選取模式：window"], weld_mode: ["Weld mode: average / first", "焊接模式：average / first"],
    window: ["Selection window (JSON min/max)", "選取視窗（JSON min/max）"],
    preserve_boundary: ["Preserve boundary (true / false)", "保留邊界（true / false）"],
  };
  const TEXT = {
    title: ["Form", "造型"], create: ["Create…", "建立…"], modify: ["Modify…", "修改…"],
    convert: ["Convert…", "轉換…"], active: ["Active form", "作用中造型"], none: ["No forms", "尚無造型"],
    vertices: ["Vertex IDs (click cage points)", "頂點 ID（點選控制籠頂點）"],
    apply: ["Apply", "套用"], completed: ["Completed: {command}", "已完成：{command}"],
    failed: ["{command} failed: {error}", "{command} 失敗：{error}"],
    ready: ["Choose a command, adjust its parameters, then Apply.", "選擇指令、調整參數，再按套用。"],
    filter: ["T-Spline Bodies", "T 樣條本體"],
    ignored: ["T-Spline Bodies filter: solid picks ignored. Click a form or cage vertex.", "T 樣條本體篩選：已忽略實體選取。請點選造型或控制籠頂點。"],
    selected: ["Selected form {id}", "已選取造型 {id}"],
    picked: ["Cage vertices: {ids}", "控制籠頂點：{ids}"],
    legend: ["Purple: limit surface · cream: cage · orange: crease · red: frozen · blue: selected vertex", "紫：極限曲面 · 米白：控制籠 · 橘：銳邊 · 紅：凍結 · 藍：所選頂點"],
    boundary_hint: ["Requires open boundary chains; edit the IDs or choose an open form.", "需要開放邊界鏈；請調整 ID 或選擇開放造型。"],
    open_hint: ["Requires an open form (for example Form Plane).", "需要開放造型（例如造型平面）。"],
    closed_hint: ["Requires a closed form. Existing solids are retained.", "需要封閉造型；既有實體將保留。"],
    busy: ["Wait for the current operation to finish.", "請等待目前操作完成。"],
    include: ["Include parameter", "使用參數"], target_id: ["Target form ID override (optional)", "覆寫目標造型 ID（選填）"],
  };

  function edgesOf(cage) {
    const result = new Map();
    for (const face of cage.faces || []) face.forEach((a, i) => {
      const b = face[(i + 1) % face.length];
      const key = [a, b].sort((x, y) => x - y).join("-");
      if (!result.has(key)) result.set(key, { edge: [a, b], faces: [] });
      result.get(key).faces.push(face);
    });
    return [...result.values()];
  }

  function renderMesh(form) {
    const mesh = form.mesh;
    if (!form.cage.creases.length) return mesh;
    const key = (a,b) => [a,b].sort((x,y)=>x-y).join("-");
    let faces=form.cage.faces, count=form.cage.vertices.length;
    let sharp=new Set(form.cage.creases.map(([a,b])=>key(a,b)));
    for(let level=0;count<mesh.positions.length/3&&level<5;level++) {
      const edges=edgesOf({faces}), mids=new Map(edges.map(({edge},i)=>[key(...edge),count+i]));
      const nextSharp=new Set();
      for(const edge of sharp){const [a,b]=edge.split("-").map(Number),mid=mids.get(edge);nextSharp.add(key(a,mid));nextSharp.add(key(b,mid));}
      const next=[];
      faces.forEach((face,fi)=>face.forEach((v,i)=>next.push([v,mids.get(key(v,face[(i+1)%face.length])),count+edges.length+fi,mids.get(key(face[(i+face.length-1)%face.length],v))])));
      count+=edges.length+faces.length;faces=next;sharp=nextSharp;
    }
    if(count!==mesh.positions.length/3)return mesh;
    const triangles=Array.from({length:mesh.indices.length/3},(_,i)=>mesh.indices.slice(i*3,i*3+3));
    const incident=Array.from({length:count},()=>[]),neighbors=Array.from({length:count},()=>new Map()),uses=new Map();
    const normals=triangles.map((tri,fi)=>{
      tri.forEach(v=>{incident[v].push(fi);neighbors[v].set(fi,[]);});
      tri.forEach((v,i)=>{const e=key(v,tri[(i+1)%3]);uses.set(e,[...(uses.get(e)||[]),fi]);});
      const [a,b,c]=tri.map(v=>mesh.positions.slice(v*3,v*3+3)),u=b.map((x,i)=>x-a[i]),v=c.map((x,i)=>x-a[i]);
      return [u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0]];
    });
    for(const [edge,owners]of uses)if(!sharp.has(edge))for(const v of edge.split("-").map(Number)){
      for(const fi of owners.slice(1)){neighbors[v].get(owners[0]).push(fi);neighbors[v].get(fi).push(owners[0]);}
    }
    const positions=[],smoothNormals=[],indices=mesh.indices.slice();
    // A normal fan may cross smooth triangle edges, never a declared crease.
    incident.forEach((owners,v)=>{
      const remaining=new Set(owners);
      while(remaining.size){
        const pending=[remaining.values().next().value],fan=[],normal=[0,0,0];
        while(pending.length){const fi=pending.pop();if(!remaining.delete(fi))continue;fan.push(fi);normals[fi].forEach((x,k)=>normal[k]+=x);pending.push(...neighbors[v].get(fi));}
        const index=positions.length/3,length=Math.hypot(...normal)||1;
        positions.push(...mesh.positions.slice(v*3,v*3+3));smoothNormals.push(...normal.map(x=>x/length));
        for(const fi of fan)indices[3*fi+triangles[fi].indexOf(v)]=index;
      }
    });
    return {positions,indices,normals:smoothNormals};
  }

  function defaults(command, state = {}) {
    const cage = (state.forms || []).find((f) => f.id === state.active_form_id)?.cage
      || { vertices: [[14, 0, 0], [24, 0, 0], [24, 10, 0], [14, 10, 0]], faces: [[0, 1, 2, 3]] };
    const face = cage.faces[0], edge = face.slice(0, 2), topology = edgesOf(cage);
    const boundary = topology.filter((e) => e.faces.length === 1);
    const chain = boundary[0]?.edge || edge;
    const other = (state.forms || []).find((f) => f.id !== state.active_form_id && edgesOf(f.cage).some((e) => e.faces.length === 1));
    const otherChain = other ? edgesOf(other.cage).find((e) => e.faces.length === 1).edge.slice().reverse() : boundary.find((e) => e.edge.every((v) => !chain.includes(v)))?.edge.slice().reverse() || face.slice(2, 4).reverse();
    const body = state.active_body_id || state.bodies?.[0]?.id || "";
    const profile = state.sketch ? "" : [[14, 0, 0], [24, 0, 0], [24, 10, 0], [14, 10, 0], [14, 0, 0]];
    const common = { profile };
    const specs = {
      form_box: { origin: [14, 0, 0], length: 10, width: 10, height: 10, divisions: [1, 1, 1] },
      form_cylinder: { origin: [19, 5, 0], radius: 4, height: 10, sides: 8, height_divisions: 1 },
      form_sphere: { center: [19, 5, 5], radius: 5, longitude: 8, latitude: 4 },
      form_torus: { center: [19, 5, 5], major_radius: 4, minor_radius: 1, major_sides: 8, minor_sides: 8 },
      form_plane: { origin: [14, 0, 0], length: 10, width: 10, divisions: [2, 2] },
      form_quadball: { center: [19, 5, 5], radius: 5, divisions: 2 },
      form_pipe: { path: [[14, 0, 0], [14, 0, 10], [20, 0, 15]], radius: 1, sides: 8 },
      form_face: { points: [[14, 0, 0], [24, 0, 0], [24, 10, 0], [14, 10, 0]] },
      form_sketch_extrude: { ...common, distance: 10 },
      form_sketch_revolve: { profile: state.sketch ? "" : [[16, 0, 0], [18, 0, 0], [18, 0, 2], [16, 0, 2], [16, 0, 0]], axis_origin: [14, 0, 0], axis_dir: [0, 0, 1], angle_deg: 360, segments: 8 },
      form_sketch_loft: { ...common, second_profile: "", offset: [0, 0, 10], scale: .8 },
      form_sketch_sweep: { ...common, path: [[14, 0, 0], [14, 0, 10], [20, 0, 15]] },
      edit_form: { vertex_ids: [0], translate: [0, 0, 2], rotate_deg: 0, axis_dir: [0, 0, 1], pivot: [0, 0, 0], scale: 1 },
      insert_edge: { edge, t: .5 }, insert_point: { edge, t: .5 }, subdivide: { face_ids: [0] },
      bevel_edge: { edges: [(topology.find((e) => e.faces.length === 2 && e.faces.every((f) => f.length === 4)) || { edge }).edge], width: .15 },
      bridge: { loop_a: chain, loop_b: otherChain, form_id_b: other?.id || "", segments: 1 },
      crease: { edges: [edge] }, uncrease: { edges: [edge] },
      cylindrify: { vertex_ids: face, axis_origin: [19, 5, 5], axis_dir: [0, 0, 1], radius: "auto" },
      edit_by_curve: { vertex_ids: edge, curve: edge.map((i) => cage.vertices[i].map((x, k) => x + (k === 2 ? 1 : 0))), falloff: .25 },
      erase_fill: { face_ids: [0] }, fill_hole: { boundary_vertex: chain[0], mode: "single" },
      flatten: { vertex_ids: face, plane: "" }, freeze: { vertex_ids: [0] }, unfreeze: { vertex_ids: [0] },
      interpolate: { iterations: 3 }, match: { vertex_ids: chain, body_id: body, edge_id: 0 },
      merge_edge: { chain_a: chain, chain_b: otherChain, form_id_b: other?.id || "" },
      pull: { vertex_ids: [0], body_id: body }, slide_edge: { edge, t: .2 },
      smooth: { vertex_ids: [0], iterations: 1, factor: .1 }, straighten: { vertex_ids: face.slice(0, 3) },
      thicken: { thickness: 1 }, unweld: { edges: face.map((a, i) => [a, face[(i + 1) % face.length]]) },
      weld: { vertex_ids: edge, tolerance: Math.hypot(...cage.vertices[edge[0]].map((x, k) => x - cage.vertices[edge[1]][k])) * 1.01 },
      form_to_brep: { tolerance: 1e-6 }, form_from_brep_face: { body_id: body, face_id: 0, nu: 4, nv: 4 },
      form_from_quad_mesh: cage.faces.every((f) => f.length === 4)
        ? { vertices: cage.vertices, faces: cage.faces }
        : { vertices: [[14, 0, 0], [24, 0, 0], [24, 10, 0], [14, 10, 0]], faces: [[0, 1, 2, 3]] },
      form_finish: {}, form_edit: {},
    };
    const optional = {
      form_cylinder: { caps: true }, form_pipe: { path_id: "", diameters: "", thickness: "" }, form_face: { point_ids: "" },
      form_sketch_extrude: { profile_id: "", source_sketch_id: "" },
      form_sketch_revolve: { profile_id: "", source_sketch_id: "" },
      form_sketch_sweep: { profile_id: "", source_sketch_id: "", path_id: "" },
      form_sketch_loft: { profile_id: "", source_sketch_id: "", second_profile_id: "" },
      edit_form: { face_ids: "", edges: "" }, freeze: { face_ids: "", edges: "" }, unfreeze: { face_ids: "", edges: "" },
      insert_edge: { mode: "" }, insert_point: { mode: "", opposite_edge: "" },
      bevel_edge: { position: "", edge_count: "" }, cylindrify: { face_ids: "" },
      edit_by_curve: { fixed_vertex_ids: "" }, erase_fill: { mode: "" }, fill_hole: { boundary_edge: "" },
      crease: { weight: "" }, uncrease: { weight: "" },
      interpolate: { vertex_ids: "", surface_point_ids: "", mode: "", curve: "" }, match: { associative: "" },
      pull: { pull_type: "", direction: "" }, smooth: { smoothing_rate: "" }, thicken: { preserve_boundary: "" },
      weld: { selection_mode: "", weld_mode: "", window: "" },
    };
    if (!(command in specs)) throw new TypeError(`Unknown form command: ${command}`);
    Object.assign(specs[command], optional[command]);
    return JSON.parse(JSON.stringify(specs[command]));
  }

  function ids(raw) {
    if (!raw.trim()) return [];
    const values = raw.trim().startsWith("[") ? JSON.parse(raw) : raw.split(/[\s,]+/).map(Number);
    if (!Array.isArray(values) || values.some((v) => !Number.isInteger(v) || v < 0) || new Set(values).size !== values.length) throw new TypeError("IDs must be distinct nonnegative integers");
    return values;
  }

  function parseField(key, raw, sample) {
    if (["profile_id", "source_sketch_id", "path_id", "second_profile_id", "pull_type", "selection_mode", "weld_mode"].includes(key)) return raw.trim();
    if (sample === "" && !raw.trim()) return undefined;
    if (["caps", "associative", "preserve_boundary"].includes(key)) {
      return JSON.parse(raw);
    }
    if (["point_ids", "surface_point_ids", "window", "diameters", "curve", "direction"].includes(key)) return JSON.parse(raw);
    if (["vertex_ids", "face_ids", "fixed_vertex_ids", "loop_a", "loop_b", "chain_a", "chain_b"].includes(key) && /[A-Za-z]/.test(raw)) {
      return raw.trim().startsWith("[") ? JSON.parse(raw) : raw.trim().split(/[\s,]+/);
    }
    if (["profile", "second_profile", "plane", "form_id_b"].includes(key) && !raw.trim()) return undefined;
    if (["vertex_ids", "face_ids", "fixed_vertex_ids", "loop_a", "loop_b", "chain_a", "chain_b"].includes(key)) return ids(raw);
    if (["edge", "edges", "opposite_edge", "boundary_edge"].includes(key)) {
      if (raw.trim().startsWith("[")) return JSON.parse(raw);
      if (/^E(?:[0-9a-f]{16}:)?\d+$/.test(raw.trim())) return key === "edges" ? [raw.trim()] : raw.trim();
      const pairs = raw.split(",").map((s) => {
        const match = s.trim().match(/^(\d+)\s*-\s*(\d+)$/);
        if (!match) throw new TypeError("Edges must use a-b, c-d notation");
        return [Number(match[1]), Number(match[2])];
      });
      if (key !== "edges" && pairs.length !== 1) throw new TypeError("Select one edge");
      return key !== "edges" ? pairs[0] : pairs;
    }
    if (key === "radius" && raw.trim() === "auto") return "auto";
    if (key === "scale" && raw.trim().startsWith("[")) return JSON.parse(raw);
    if (["body_id", "form_id_b", "mode"].includes(key)) return raw.trim();
    if (key === "position" && ["NaN", "Infinity", "-Infinity"].includes(raw.trim())) return Number(raw);
    if (Array.isArray(sample) || ["profile", "second_profile", "plane"].includes(key)) return JSON.parse(raw);
    const value = Number(raw);
    if (!raw.trim() || !Number.isFinite(value)) throw new TypeError(`${key}: finite number required`);
    return value;
  }

  function toggleVertex(raw, vertex) {
    if (!Number.isInteger(vertex) || vertex < 0) throw new TypeError("Invalid cage vertex");
    const selected = ids(raw);
    return (selected.includes(vertex) ? selected.filter((v) => v !== vertex) : [...selected, vertex]).join(", ");
  }

  function pickTarget(vertex, surface, solidDistance = Infinity, onlyForms = false) {
    const hit = vertex || surface;
    return hit && (onlyForms || hit.distance <= solidDistance + .02) ? hit : null;
  }

  function bounds(box, forms) {
    const boxes = [box, ...(forms || []).flatMap((f) => {
      const result = f.stats?.bbox ? [{ min: f.stats.bbox[0], max: f.stats.bbox[1] }] : [];
      if (f.cage?.vertices.length) result.push({
        min: [0, 1, 2].map((k) => Math.min(...f.cage.vertices.map((p) => p[k]))),
        max: [0, 1, 2].map((k) => Math.max(...f.cage.vertices.map((p) => p[k]))),
      });
      return result;
    })].filter(Boolean);
    return boxes.length ? {
      min: [0, 1, 2].map((k) => Math.min(...boxes.map((b) => b.min[k]))),
      max: [0, 1, 2].map((k) => Math.max(...boxes.map((b) => b.max[k]))),
    } : null;
  }

  function mount({ THREE, scene, post, show, getBusy, setBusy, ui }) {
    const messages = { en: {}, "zh-TW": {} };
    for (const [key, pair] of Object.entries({ ...NAMES, ...TEXT })) {
      messages.en[key] = pair[0]; messages["zh-TW"][key] = pair[1];
    }
    for (const [key, pair] of Object.entries(LABELS)) {
      messages.en[`param_${key}`] = pair[0]; messages["zh-TW"][`param_${key}`] = pair[1];
    }
    ui.registerMessages("form", messages);
    const tr = (key, params) => ui.t(`form.${key}`, params);
    const el = (tag, key, id) => {
      const node = document.createElement(tag);
      if (id) node.id = id;
      if (key) {
        if (tag === "span" || tag === "option") {
          node.dataset[tag === "option" ? "i18nOption" : "i18n"] = `form.${key}`;
          node.textContent = tr(key);
        } else node.append(el("span", key));
      }
      return node;
    };
    const toolbar = document.getElementById("form-toolbar");
    const title = el("div", "title"); title.className = "tg-name"; toolbar.append(title);
    const tools = el("div"); tools.className = "tg-tools"; toolbar.append(tools);
    const selectors = [];
    for (const [kind, commands] of [["create", CREATE], ["modify", MODIFY], ["convert", CONVERT]]) {
      const select = el("select", null, `form-${kind}`);
      select.setAttribute("aria-label", tr(kind)); select.dataset.i18nAriaLabel = `form.${kind}`;
      const placeholder = el("option", kind); placeholder.value = ""; select.append(placeholder);
      commands.forEach((cmd) => { const option = el("option", cmd); option.value = cmd; select.append(option); });
      select.addEventListener("change", () => { if (select.value) choose(select.value); select.value = ""; });
      tools.append(select); selectors.push(select);
    }
    const finish = el("button", "form_finish", "form-finish"); finish.type = "button";
    finish.addEventListener("click", () => { choose("form_finish"); void execute(); }); tools.append(finish);
    const panel = document.getElementById("form-panel");
    panel.append(el("h2", "title"));
    const fieldset = el("fieldset"); panel.append(fieldset);
    const activeLabel = el("label"); activeLabel.append(el("span", "active"));
    const active = el("select", null, "form-active"); activeLabel.append(active); fieldset.append(activeLabel);
    const targetLabel = el("label"); targetLabel.append(el("span", "target_id"));
    const targetInput = el("input", null, "form-target-id"); targetInput.value = "";
    targetLabel.append(targetInput); fieldset.append(targetLabel);
    const filterLabel = el("label"); filterLabel.className = "form-filter";
    const filter = el("input", null, "form-selection-filter"); filter.type = "checkbox";
    filterLabel.append(filter, el("span", "filter")); fieldset.append(filterLabel);
    const heading = el("h3", null, "form-command"); fieldset.append(heading);
    const hint = el("div"); hint.className = "hint"; fieldset.append(hint);
    const vertexLabel = el("label"); vertexLabel.append(el("span", "vertices"));
    const include = (key, checked) => {
      const input = el("input", null, `form-use-${key}`); input.type = "checkbox"; input.checked = checked;
      input.setAttribute("aria-label", tr("include")); input.dataset.i18nAriaLabel = "form.include";
      return input;
    };
    const useVertices = include("vertex_ids", true); vertexLabel.append(useVertices);
    const vertexInput = el("input", null, "form-vertex-ids"); vertexInput.value = "0"; vertexLabel.append(vertexInput); fieldset.append(vertexLabel);
    const fields = el("div", null, "form-fields"); fieldset.append(fields);
    const apply = el("button", "apply", "form-apply"); apply.type = "button"; fieldset.append(apply);
    const reopen = el("button", "form_edit", "form-reopen"); reopen.type = "button";
    reopen.addEventListener("click", () => { choose("form_edit"); void execute(); }); fieldset.append(reopen);
    const status = el("div", "ready", "form-status"); status.className = "readout"; status.setAttribute("role", "status"); status.setAttribute("aria-live", "polite"); panel.append(status);
    const legend = el("div", "legend"); legend.className = "hint"; panel.append(legend);
    let state = {}, command = "form_box", schema = {}, pending = false, group = null, overlayVisible = true;
    let statusState = { key: "ready", params: {} };
    let surfaces = [], pointClouds = [];
    const say = (key, params = {}) => {
      statusState = { key, params };
      status.removeAttribute("data-i18n");
      status.textContent = tr(key, params);
      status.classList.toggle("error", key === "failed");
    };
    const format = (key, value) => {
      if (value === "") return "";
      if (key === "edge") return value.join("-");
      if (key === "edges") return value.map((e) => e.join("-")).join(", ");
      if (["vertex_ids", "face_ids", "loop_a", "loop_b", "chain_a", "chain_b"].includes(key)) return value.join(", ");
      return typeof value === "object" ? JSON.stringify(value) : String(value);
    };
    function loadFields() {
      schema = defaults(command, state); fields.replaceChildren();
      heading.replaceChildren(el("span", command));
      const hintKey = ["bridge", "merge_edge", "match", "fill_hole"].includes(command) ? "boundary_hint"
        : command === "thicken" ? "open_hint" : command === "form_to_brep" ? "closed_hint" : null;
      hint.replaceChildren(...(hintKey ? [el("span", hintKey)] : []));
      for (const [key, value] of Object.entries(schema)) {
        if (key === "vertex_ids") { vertexInput.value = format(key, value); useVertices.checked = value !== ""; continue; }
        const label = el("label"); label.append(el("span", `param_${key}`));
        label.append(include(key, value !== ""));
        const input = el(["vertices", "faces", "path", "profile", "second_profile", "points", "curve", "plane"].includes(key) ? "textarea" : "input", null, `form-param-${key}`);
        input.value = format(key, value); input.dataset.param = key;
        if (input.tagName === "TEXTAREA") input.rows = 3;
        label.append(input); fields.append(label);
      }
    }
    function choose(cmd) {
      if (getBusy() || pending) return;
      command = cmd; loadFields(); panel.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
    async function run(request) {
      if (getBusy() || pending) { say("busy"); return null; }
      pending = true; fieldset.disabled = true; selectors.forEach((s) => { s.disabled = true; }); setBusy(true);
      try { const result = await post("/api/form", request); show(result); return result; }
      finally { pending = false; fieldset.disabled = false; selectors.forEach((s) => { s.disabled = false; }); setBusy(false); }
    }
    async function execute() {
      if (getBusy() || pending) return;
      const executing = command;
      try {
        const params = {};
        for (const [key, sample] of Object.entries(schema)) {
          if (!(key === "vertex_ids" ? useVertices : document.getElementById(`form-use-${key}`)).checked) continue;
          const raw = key === "vertex_ids" ? vertexInput.value : fields.querySelector(`[data-param="${key}"]`).value;
          const value = parseField(key, raw, sample);
          if (value !== undefined) params[key] = value;
        }
        const modify = MODIFY.includes(executing);
        if (modify || ["form_to_brep", "form_finish", "form_edit"].includes(executing)) params.form_id = targetInput.value.trim() || active.value;
        if (modify) params.command = executing;
        await run({ action: "apply", op: modify ? "form_modify" : executing, params });
        say("completed", { command: { $message: `form.${executing}` } });
      } catch (error) {
        const failure = error.payload && typeof ui.documentFailureStatus === "function"
          ? ui.documentFailureStatus(error.payload, error.message)
          : null;
        say("failed", {
          command: { $message: `form.${executing}` },
          error: failure ? failure.params.message : error.message,
        });
      }
    }
    apply.addEventListener("click", () => void execute());
    active.addEventListener("change", async () => {
      try { const result = await run({ action: "select", form_id: targetInput.value.trim() || active.value, filter: "tspline_body" });
        if (result) { loadFields(); say("selected", { id: active.value }); }
      } catch (error) { active.value = state.active_form_id || ""; say("failed", { command: { $message: "form.active" }, error: error.message }); }
    });
    filter.addEventListener("change", () => { if (filter.checked) say("ignored"); });
    vertexInput.addEventListener("input", () => draw());
    function draw() {
      if (group) {
        scene.remove(group);
        group.traverse((object) => { object.geometry?.dispose(); if (object.material) object.material.dispose(); });
      }
      group = new THREE.Group(); surfaces = []; pointClouds = [];
      let selected = [];
      try { selected = ids(vertexInput.value); } catch (_) { /* Keep invalid input editable. */ }
      for (const form of state.forms || []) {
        const cage = form.cage, isActive = form.id === state.active_form_id;
        const geometry = new THREE.BufferGeometry();
        const display = renderMesh(form);
        geometry.setAttribute("position", new THREE.Float32BufferAttribute(display.positions, 3)); geometry.setIndex(display.indices);
        if(display.normals)geometry.setAttribute("normal",new THREE.Float32BufferAttribute(display.normals,3));else geometry.computeVertexNormals();
        const surface = new THREE.Mesh(geometry, new THREE.MeshStandardMaterial({ color: isActive ? 0xb383ed : 0x956cb8, roughness: .5, metalness: .05, side: THREE.DoubleSide }));
        surface.userData.formId = form.id; group.add(surface); surfaces.push(surface);
        const sharp = new Set(cage.creases.map((e) => e.slice().sort((a, b) => a - b).join("-")));
        const wires = [[], []];
        for (const { edge } of edgesOf(cage)) wires[sharp.has(edge.slice().sort((a, b) => a - b).join("-")) ? 1 : 0].push(...cage.vertices[edge[0]], ...cage.vertices[edge[1]]);
        wires.forEach((positions, i) => {
          const g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
          const line = new THREE.LineSegments(g, new THREE.LineBasicMaterial({ color: i ? 0xff982e : 0xeee3c5, depthTest: false, transparent: true, opacity: i ? 1 : .65 })); line.userData = {...line.userData,formOverlay:true}; line.visible = overlayVisible; line.renderOrder = 2; group.add(line);
        });
        const frozen = new Set(cage.frozen), colors = [];
        cage.vertices.forEach((_, i) => { const color = new THREE.Color(frozen.has(i) ? 0xff5050 : isActive && selected.includes(i) ? 0x329dff : 0xfff0c8); colors.push(color.r, color.g, color.b); });
        const g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.Float32BufferAttribute(cage.vertices.flat(), 3)); g.setAttribute("color", new THREE.Float32BufferAttribute(colors, 3));
        const points = new THREE.Points(g, new THREE.PointsMaterial({ size: 8, sizeAttenuation: false, vertexColors: true, depthTest: false }));
        points.userData.formId = form.id; points.userData.formOverlay = true; points.visible = overlayVisible; points.renderOrder = 3; group.add(points); pointClouds.push(points);
      }
      scene.add(group);
    }
    function render(next) {
      const previous = state.active_form_id;
      state = next;
      active.replaceChildren();
      if (!(next.forms || []).length) { const option = el("option", "none"); option.value = ""; active.append(option); }
      for (const form of next.forms || []) { const option = el("option"); option.value = form.id; option.textContent = `${form.name} · ${form.id}${form.finished ? " ✓" : ""}`; active.append(option); }
      active.value = next.active_form_id || "";
      if (previous !== next.active_form_id && !CREATE.includes(command)) loadFields();
      draw();
    }
    async function pick(raycaster, solidDistance = Infinity) {
      if (getBusy() || pending) return filter.checked;
      const box = bounds(null, state.forms);
      raycaster.params.Points.threshold = box ? Math.hypot(...box.max.map((x, k) => x - box.min[k])) * .015 : .2;
      const vertex = raycaster.intersectObjects(pointClouds.filter(o=>o.visible!==false), false)[0];
      const surface = raycaster.intersectObjects(surfaces, false)[0];
      const hit = pickTarget(vertex, surface, solidDistance, filter.checked);
      if (!hit) {
        if (filter.checked) say("ignored");
        return filter.checked;
      }
      const fid = hit.object.userData.formId;
      try {
        await run({ action: "select", form_id: fid, filter: "tspline_body" });
        if (vertex) { vertexInput.value = toggleVertex(vertexInput.value, vertex.index); draw(); say("picked", { ids: vertexInput.value || "—" }); }
        else say("selected", { id: fid });
      } catch (error) { say("failed", { command: { $message: "form.active" }, error: error.message }); }
      return true;
    }
    window.addEventListener("workbench:languagechange", () => {
      say(statusState.key, statusState.params);
    });
    loadFields();
    ui.applyTranslations();
    const overlays = () => (group?.children || []).filter(o=>o.userData?.formOverlay);
    return { render, pick, bounds, overlays, setOverlayVisible: visible => {overlayVisible=visible;overlays().forEach(o=>o.visible=visible);}, filterEnabled: () => filter.checked };
  }

  return Object.freeze({ CREATE, MODIFY, CONVERT, NAMES, LABELS, TEXT, defaults, ids, parseField, toggleVertex, pickTarget, edgesOf, bounds, renderMesh, mount });
});
