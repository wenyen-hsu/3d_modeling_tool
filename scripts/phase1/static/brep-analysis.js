(function () {
  "use strict";
  window.addEventListener("DOMContentLoaded", async () => {
    const host = document.getElementById("native-analysis-panel");
    const ui = window.WorkbenchUI;
    ui.registerMessages("nativeAnalysis", {
      en: { title: "Inspect & measure (read-only)", run: "Analyze", clear: "Clear overlays", selection: "Use selection", ready: "No document changes", failed: "Analysis failed: {reason}", section_normal_nonzero: "Section normal must be nonzero", environment: "Environment", isocurve: "Isocurves", zebra: "Zebra", comb: "Curvature comb", map: "Curvature map", draft: "Draft angles", accessibility: "Accessibility", minimum_radius: "Minimum radius" },
      "zh-TW": { title: "檢查與量測（唯讀）", run: "分析", clear: "清除疊圖", selection: "使用選取", ready: "不變更文件", failed: "分析失敗：{reason}", section_normal_nonzero: "剖面法向量不得為零", environment: "環境反射", isocurve: "等參線", zebra: "斑馬紋", comb: "曲率梳", map: "曲率圖", draft: "拔模角度", accessibility: "可達性", minimum_radius: "最小半徑" },
    });
    const t = (key, args) => ui.t(`nativeAnalysis.${key}`, args);
    function failureReason(error) {
      return error.message === "section normal must be nonzero"
        ? { $message: "nativeAnalysis.section_normal_nonzero" } : error.message;
    }
    const element = (tag) => document.createElement(tag);
    const title = element("h2"), picker = element("select"), form = element("form");
    const fields = element("div"), run = element("button"), clear = element("button");
    const status = element("div"), results = element("pre"), layers = element("div");
    picker.id = "native-analysis-op";
    clear.id = "native-analysis-clear";
    results.id = "native-analysis-results";
    results.style.whiteSpace = "pre-wrap";
    results.style.overflowWrap = "anywhere";
    status.setAttribute("role", "status");
    clear.type = "button";
    run.type = "submit";
    form.append(fields, run);
    host.append(title, picker, form, clear, status, layers, results);
    const cached = new Map(), inputs = new Map(), labels = [];
    let statusMessage;
    const renderStatus = () => { status.textContent = statusMessage ? t(statusMessage.key, statusMessage.args) : ""; };
    const setStatus = (key, args) => { statusMessage = { key, args }; renderStatus(); };
    let schemas;
    const render = () => window.dispatchEvent(new CustomEvent("native-analysis:render", {
      detail: [...cached.values()].filter((layer) => layer.toggle.checked).map((layer) => layer.result),
    }));
    const localize = () => {
      renderStatus();
      title.textContent = t("title"); run.textContent = t("run"); clear.textContent = t("clear");
      for (const option of picker.options) option.textContent = ui.t(`analysisSchema.op.${option.value}`);
      for (const [name, field] of inputs) field.label.textContent = ui.t(`analysisSchema.${picker.value}.${name}`);
      for (const layer of cached.values()) layer.label.textContent = layer.result.mode ? modeLabel(layer.result.analysis, layer.result.mode) : ui.t(`analysisSchema.op.${layer.result.analysis}`);
      for (const { node, key, op } of labels) node.textContent = op ? modeLabel(op, key) : t(key);
    };
    const modeLabel = (op, value) => schemas[op]?.params.mode?.enum_labels?.[value]
      ? ui.t(`analysisSchema.${op}.mode.${value}`) : t(value);
    function buildFields() {
      fields.replaceChildren(); inputs.clear(); labels.length = 0;
      for (const [name, spec] of Object.entries(schemas[picker.value].params)) {
        const label = element("label"), text = element("span");
        const input = element(spec.enum ? "select" : ["json", "vector3"].includes(spec.type) ? "textarea" : "input");
        input.dataset.param = name;
        if (spec.enum) for (const value of spec.enum) {
          const option = element("option"); option.value = value; input.append(option); labels.push({ node: option, key: value, op: name === "mode" ? picker.value : null });
        }
        else if (input.tagName === "INPUT") input.type = spec.type === "boolean" ? "checkbox" : ["number", "integer"].includes(spec.type) ? "number" : "text";
        if (input.type === "number") input.step = spec.type === "integer" ? "1" : "any";
        input.value = typeof spec.default === "object" ? JSON.stringify(spec.default) : String(spec.default);
        input.checked = spec.default === true;
        label.append(text, input); fields.append(label);
        inputs.set(name, { spec, input, label: text });
        if (spec.reference) {
          const select = element("button"); select.type = "button"; labels.push({ node: select, key: "selection" }); fields.append(select);
          select.addEventListener("click", async () => {
            try {
              const state = await (await fetch("/api/session")).json();
              const previous = window.NativeBrep.parseValue(spec, input);
              const value = window.NativeBrep.selectionValue(spec, state, previous);
              input.value = typeof value === "object" ? JSON.stringify(value) : String(value);
            } catch (error) { setStatus("failed", { reason: failureReason(error) }); }
          });
        }
      }
      localize();
    }
    const clearLayers = () => { cached.clear(); layers.replaceChildren(); results.textContent = ""; render(); };
    clear.addEventListener("click", clearLayers);
    window.addEventListener("native-analysis:invalidate", clearLayers);
    window.addEventListener("workbench:languagechange", localize);
    picker.addEventListener("change", buildFields);
    form.addEventListener("submit", async (event) => {
      event.preventDefault(); run.disabled = true;
      try {
        const params = Object.fromEntries([...inputs].map(([name, { spec, input }]) => [name, window.NativeBrep.parseValue(spec, input)]));
        const response = await fetch("/api/session/analyze", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ op: picker.value, params }) });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error);
        const key = `${result.analysis}:${result.mode || "result"}`;
        let layer = cached.get(key);
        if (!layer) {
          const label = element("label"), toggle = element("input"), text = element("span"); toggle.type = "checkbox"; toggle.checked = true;
          label.style.display = "flex"; label.style.gap = "6px"; label.style.overflowWrap = "anywhere";
          toggle.style.width = "auto"; toggle.style.flex = "0 0 auto";
          label.append(toggle, text); layers.append(label);
          toggle.addEventListener("change", render); layer = { toggle, label: text }; cached.set(key, layer);
        }
        layer.result = result; layer.toggle.checked = true; localize();
        const { scalar_maps, samples, polylines, loops, ...summary } = result;
        results.textContent = JSON.stringify({ ...summary, ...(scalar_maps && { scalar_maps: scalar_maps.map(({ vertex_indices, values, rgb, ...rest }) => ({ ...rest, vertices: vertex_indices.length, minimum: Math.min(...values), maximum: Math.max(...values) })) }), ...(samples && { samples }), ...(polylines && { isocurve_count: polylines.length }), ...(loops && { section_loops: loops.length }) }, null, 2);
        setStatus("ready"); render();
      } catch (error) { setStatus("failed", { reason: failureReason(error) }); }
      finally { run.disabled = false; }
    });
    try {
      schemas = (await (await fetch("/api/ops")).json()).analyses;
      const tables = { en: {}, "zh-TW": {} };
      for (const [op, schema] of Object.entries(schemas)) {
        const option = element("option"); option.value = op; picker.append(option);
        for (const locale of Object.keys(tables)) {
          tables[locale][`op.${op}`] = schema.label[locale];
          for (const [name, spec] of Object.entries(schema.params)) {
            tables[locale][`${op}.${name}`] = spec.label[locale];
            for (const [value, label] of Object.entries(spec.enum_labels || {})) tables[locale][`${op}.${name}.${value}`] = label[locale];
          }
        }
      }
      ui.registerMessages("analysisSchema", tables); buildFields();
    } catch (error) { setStatus("failed", { reason: failureReason(error) }); }
  });
})();
