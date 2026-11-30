(function (root, factory) {
  "use strict";
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else {
    root.NativeBrep = api;
    root.addEventListener("DOMContentLoaded", () => api.mount(root));
  }
})(typeof window === "undefined" ? globalThis : window, function () {
  "use strict";

  function parseValue(spec, input) {
    if (spec.type === "boolean") return input.checked;
    if (["json", "vector3"].includes(spec.type)) {
      const value = JSON.parse(input.value);
      if (spec.type === "vector3" && (!Array.isArray(value) || value.length !== 3
        || value.some((entry) => !Number.isFinite(entry)))) throw new Error("Invalid vector");
      return value;
    }
    if (["number", "integer"].includes(spec.type)) {
      if (spec.optional && !input.value.trim()) return undefined;
      if (!input.value.trim()) throw new Error("A number is required");
      const value = Number(input.value);
      if (!Number.isFinite(value) || (spec.type === "integer" && !Number.isInteger(value))) {
        throw new Error("Invalid number");
      }
      if ((spec.minimum !== undefined && value < spec.minimum)
        || (spec.exclusiveMinimum !== undefined && value <= spec.exclusiveMinimum)
        || (spec.maximum !== undefined && value > spec.maximum)) throw new Error("Number outside range");
      return value;
    }
    return input.value;
  }

  function selectionValue(spec, state, previous, continuity) {
    if (spec.reference === "patch_edges") {
      const body = state.bodies?.find((entry) => entry.id === state.active_body_id);
      const edge = state.selection?.kind === "edge" && body?.mesh?.edge_frames?.[state.selection.id];
      if (!edge?.path_ref || body.kind !== "sheet") throw new Error("Select a native surface edge");
      return [...previous.filter((ref) => ref.body_id !== body.id || ref.edge_ref !== edge.path_ref),
        { body_id: body.id, edge_ref: edge.path_ref, continuity }];
    }
    if (spec.reference === "edge_ref") {
      if (!state.active_body_id || state.selection?.kind !== "edge") throw new Error("Select an edge");
      return { body_id: state.active_body_id, edge_id: state.selection.id };
    }
    if (spec.reference === "body") {
      if (!state.active_body_id) throw new Error("Select a body");
      return state.active_body_id;
    }
    if (spec.reference === "bodies") {
      if (!state.active_body_id) throw new Error("Select a body");
      return [...new Set([...(Array.isArray(previous) ? previous : []), state.active_body_id])];
    }
    if (state.selection && state.selection.kind === spec.reference) return state.selection.id;
    throw new Error(`Select a ${spec.reference}`);
  }

  async function mount(root) {
    const doc = root.document;
    const host = doc.getElementById("native-brep-panel");
    if (!host) return;
    const ui = root.WorkbenchUI;
    ui.registerMessages("nativeBrep", {
      en: { title: "Native B-rep", operation: "Operation", apply: "Apply", selection: "Use selection",
        loading: "Loading native features…", failed: "Native feature failed: {reason}", done: "Feature applied",
        one: "One side", two: "Two sides", symmetric_whole: "Symmetric · whole length",
        symmetric_half: "Symmetric · half length", profile: "Profile plane", offset: "Offset", object: "Object",
        distance: "Distance", all: "Through all (target body)", new_body: "New Body", new_component: "New Component",
        union: "Join", difference: "Cut", intersection: "Intersect",
        addEdge: "Add selected edge", edgeContinuity: "Selected edge continuity",
        face: "Face", body: "Body", outside: "Outside", inside: "Inside", edge: "Edge",
        g0: "G0 · Position", g1: "G1 · Tangent", g2: "G2 · Curvature",
        numberOutsideRange: "Number outside range" },
      "zh-TW": { title: "原生 B-rep", operation: "運算", apply: "套用", selection: "使用目前選取",
        loading: "載入原生特徵…", failed: "原生特徵失敗：{reason}", done: "已套用特徵",
        one: "單側", two: "雙側", symmetric_whole: "對稱・整體長度", symmetric_half: "對稱・半長度",
        profile: "輪廓平面", offset: "偏移", object: "物件", distance: "距離", all: "貫穿全部（目標本體）",
        new_body: "新本體", new_component: "新元件", union: "接合", difference: "切除", intersection: "交集",
        addEdge: "加入選取邊", edgeContinuity: "選取邊連續性",
        face: "面", body: "本體", outside: "外側", inside: "內側", edge: "邊",
        g0: "G0 · 位置", g1: "G1 · 切線", g2: "G2 · 曲率",
        numberOutsideRange: "數值超出範圍" },
    });
    const t = (key, args) => ui.t(`nativeBrep.${key}`, args);
    const failureReason = (error) => error.message === "Number outside range"
      ? { $message: "nativeBrep.numberOutsideRange" } : error.message;
    const element = (tag, text) => {
      const node = doc.createElement(tag);
      if (text !== undefined) node.textContent = text;
      return node;
    };
    const status = element("div");
    let statusMessage;
    const renderStatus = () => { status.textContent = statusMessage ? t(statusMessage.key, statusMessage.args) : ""; };
    const setStatus = (key, args) => { statusMessage = key ? { key, args } : null; renderStatus(); };
    let localize = renderStatus;
    root.addEventListener("workbench:languagechange", () => localize());
    setStatus("loading");
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");
    host.appendChild(status);
    try {
      const response = await root.fetch("/api/ops");
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const schemas = (await response.json()).native_brep;
      if (!schemas || !Object.keys(schemas).length) throw new Error("No native feature schemas");
      const tables = { en: {}, "zh-TW": {} };
      for (const [op, schema] of Object.entries(schemas)) {
        for (const locale of Object.keys(tables)) {
          tables[locale][`op.${op}`] = schema.label[locale];
          for (const [name, spec] of Object.entries(schema.params)) {
            tables[locale][`field.${op}.${name}`] = spec.label[locale];
            for (const [value, labels] of Object.entries(spec.enumLabels || {})) {
              tables[locale][`choice.${op}.${name}.${value}`] = labels[locale];
            }
          }
        }
      }
      ui.registerMessages("nativeBrepSchema", tables);
      const title = element("h2");
      const pickerLabel = element("label");
      const pickerText = element("span");
      const picker = element("select");
      picker.id = "native-brep-op";
      pickerLabel.append(pickerText, picker);
      const form = element("form");
      const fields = element("div");
      const apply = element("button");
      apply.type = "submit";
      form.append(fields, apply);
      host.replaceChildren(title, pickerLabel, form, status);
      setStatus(null);
      for (const op of Object.keys(schemas)) {
        const option = element("option");
        option.value = op;
        picker.appendChild(option);
      }
      const inputs = new Map();
      const labels = [];
      let busy = false;
      localize = () => {
        renderStatus();
        title.textContent = t("title");
        pickerText.textContent = t("operation");
        apply.textContent = t("apply");
        for (const option of picker.options) option.textContent = ui.t(`nativeBrepSchema.op.${option.value}`);
        for (const { node, key, prefix } of labels) node.textContent = ui.t(`${prefix}.${key}`);
      };
      function renderFields() {
        fields.replaceChildren();
        inputs.clear();
        labels.length = 0;
        for (const [name, spec] of Object.entries(schemas[picker.value].params)) {
          const label = element("label");
          const text = element("span");
          labels.push({ node: text, key: `field.${picker.value}.${name}`, prefix: "nativeBrepSchema" });
          const input = element(spec.enum ? "select" : spec.type === "json" ? "textarea" : "input");
          input.id = `native-brep-${name}`;
          label.setAttribute("for", input.id);
          if (spec.enum) {
            for (const value of spec.enum) {
              const option = element("option", value);
              option.value = value;
              input.appendChild(option);
              labels.push(spec.enumLabels?.[value]
                ? { node: option, key: `choice.${picker.value}.${name}.${value}`, prefix: "nativeBrepSchema" }
                : { node: option, key: value, prefix: "nativeBrep" });
            }
          } else if (spec.type === "boolean") input.type = "checkbox";
          else if (["number", "integer"].includes(spec.type)) {
            input.type = "number";
            input.step = spec.type === "integer" ? "1" : "any";
          }
          input.value = spec.optional ? "" : typeof spec.default === "object" ? JSON.stringify(spec.default) : String(spec.default);
          input.checked = spec.default === true;
          inputs.set(name, { spec, input });
          label.append(text, input);
          fields.appendChild(label);
          if (spec.reference) {
            const patchEdges = spec.reference === "patch_edges";
            const continuity = patchEdges ? element("select") : null;
            if (continuity) {
              continuity.id = "native-brep-boundary-edge-continuity";
              const gradeLabel = element("label");
              const gradeText = element("span");
              gradeLabel.setAttribute("for", continuity.id);
              labels.push({ node: gradeText, key: "edgeContinuity", prefix: "nativeBrep" });
              for (const grade of ["g0", "g1"]) {
                const option = element("option", grade.toUpperCase());
                option.value = grade;
                continuity.appendChild(option);
              }
              gradeLabel.append(gradeText, continuity);
              fields.appendChild(gradeLabel);
            }
            const pick = element("button");
            pick.type = "button";
            if (patchEdges) pick.id = "native-brep-add-boundary-edge";
            labels.push({ node: pick, key: patchEdges ? "addEdge" : "selection", prefix: "nativeBrep" });
            fields.appendChild(pick);
            pick.addEventListener("click", async () => {
              if (busy || pick.disabled) return;
              pick.disabled = true;
              const grade = continuity?.value;
              try {
                const selected = await root.fetch("/api/session");
                if (!selected.ok) throw new Error(`HTTP ${selected.status}`);
                const state = await selected.json();
                const previous = patchEdges || spec.reference === "bodies" ? JSON.parse(input.value) : null;
                const value = selectionValue(spec, state, previous, grade);
                input.value = typeof value === "object" ? JSON.stringify(value) : String(value);
                const face = inputs.get(name.replace(/body_id$/, "face_id"));
                if (spec.reference === "body" && face && state.selection?.kind === "face") {
                  face.input.value = String(state.selection.id);
                }
              } catch (error) { setStatus("failed", { reason: failureReason(error) }); }
              finally { pick.disabled = false; }
            });
          }
        }
        localize();
      }
      picker.addEventListener("change", renderFields);
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (busy) return;
        busy = true;
        apply.disabled = picker.disabled = true;
        try {
          const args = Object.fromEntries([...inputs].map(([name, { spec, input }]) => [name, parseValue(spec, input)]));
          await new Promise((resolve, reject) => root.dispatchEvent(new root.CustomEvent("native-brep:apply", {
            detail: { op: picker.value, args, resolve, reject },
          })));
          setStatus("done");
        } catch (error) {
          const message = ui.modelingFailureMessage?.(error.payload);
          setStatus("failed", { reason: message ? { $message: message.key, params: message.params } : failureReason(error) });
        }
        finally { busy = false; apply.disabled = picker.disabled = false; }
      });
      renderFields();
    } catch (error) { setStatus("failed", { reason: failureReason(error) }); }
  }

  return Object.freeze({ parseValue, selectionValue, mount });
});
