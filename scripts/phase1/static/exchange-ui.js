(function (window) {
  "use strict";

  function canvasQuad(canvas) {
    const normalize = (v) => {
      const length = Math.hypot(...v);
      return v.map((x) => x / length);
    };
    const x = normalize(canvas.plane.xdir);
    const n = normalize(canvas.plane.normal);
    const y = normalize([n[1] * x[2] - n[2] * x[1], n[2] * x[0] - n[0] * x[2], n[0] * x[1] - n[1] * x[0]]);
    const width = canvas.width_px * canvas.scale_mm_per_px;
    const height = canvas.height_px * canvas.scale_mm_per_px;
    const point = (u, v) => canvas.origin.map((o, i) => o + x[i] * u - y[i] * v);
    return {
      positions: [point(0, 0), point(width, 0), point(width, height), point(0, height)].flat(),
      indices: [0, 2, 1, 0, 3, 2], uv: [0, 1, 1, 1, 1, 0, 0, 0],
    };
  }

  function mount({ document, window, THREE, scene, post, show, translate, isBusy, setBusy, setStatus: setMainStatus = () => {} }) {
    const get = (id) => document.getElementById(id);
    const statuses = new Map();
    let current = null;
    let canvasGroup = null;
    let canvasSignature = null;
    let localBusy = false;
    const exportPaths = new Map();
    let selectedExportFormat = get("export-format").value;
    const text = (key, params) => translate("workbench." + key, params);

    function status(id, key, params = {}, error = false) {
      statuses.set(id, { key, params, error });
      get(id).textContent = text(key, params);
      get(id).classList.toggle("error", error);
    }

    function catalogRequiredError() {
      const error = new Error(text("exchange_catalog_required"));
      error.messageDescriptor = { $message: "workbench.exchange_catalog_required", params: {} };
      return error;
    }

    function number(id, optional = false) {
      const value = get(id).value.trim();
      if (optional && !value) return undefined;
      const parsed = Number(value);
      if (!value || !Number.isFinite(parsed) || parsed <= 0) throw new Error(text("exchange_bad_number"));
      return parsed;
    }

    function point(id) {
      const values = get(id).value.split(",").map((value) => value.trim());
      if (values.length !== 2 || values.some((value) => !value || !Number.isFinite(Number(value)))) {
        throw new Error(text("exchange_bad_point"));
      }
      return values.map(Number);
    }

    async function file(id, limit) {
      const selected = get(id).files && get(id).files[0];
      if (!selected) throw new Error(text("exchange_select_file"));
      if (selected.size > limit * 1024 * 1024) throw new Error(text("exchange_file_limit", { size: limit }));
      const content = await new Promise((resolve, reject) => {
        const reader = new window.FileReader();
        reader.onload = () => resolve(String(reader.result).split(",")[1]);
        reader.onerror = () => reject(new Error(text("exchange_select_file")));
        reader.readAsDataURL(selected);
      });
      return { name: selected.name, content };
    }

    function options(id, rows, emptyKey) {
      const select = get(id), previous = select.value;
      if (!rows.length && emptyKey) rows = [["", text(emptyKey)]];
      select.replaceChildren(...rows.map(([value, label]) => {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = label;
        return option;
      }));
      if (rows.some(([value]) => value === previous)) select.value = previous;
    }

    function busy(value) {
      localBusy = !!value;
      document.querySelectorAll("#export-panel input, #export-panel select, #export-panel button, #insert-panel input, #insert-panel select, #insert-panel button, #catalog-entry, #catalog-host, #catalog-hole, #catalog-insert")
        .forEach((element) => { element.disabled = localBusy; });
      get("calibrate-submit").disabled = localBusy || !get("calibrate-canvas").value;
      get("export-sketch").disabled = localBusy || get("export-format").value !== "sketch-dxf";
    }

    async function run(id, operation) {
      if (localBusy || isBusy()) return;
      setBusy(true);
      busy(true);
      status(id, "exchange_wait");
      try {
        await operation();
      } catch (error) {
        status(id, "exchange_error", {
          code: error.payload && error.payload.code || "invalid_input",
          message: error.messageDescriptor || error.message,
        }, true);
      } finally {
        setBusy(false);
        busy(false);
      }
    }

    function renderCanvases(canvases) {
      const signature = JSON.stringify(canvases.map((canvas) => [
        canvas.id, canvas.image_sha256, canvas.scale_mm_per_px, canvas.origin, canvas.plane,
      ]));
      if (signature === canvasSignature) return;
      canvasSignature = signature;
      if (canvasGroup) {
        scene.remove(canvasGroup);
        canvasGroup.children.forEach((quad) => {
          quad.geometry.dispose();
          quad.material.map.dispose();
          quad.material.dispose();
        });
      }
      canvasGroup = new THREE.Group();
      canvasGroup.name = "reference-canvases";
      for (const canvas of canvases) {
        const data = canvasQuad(canvas);
        const geometry = new THREE.BufferGeometry();
        geometry.setAttribute("position", new THREE.Float32BufferAttribute(data.positions, 3));
        geometry.setAttribute("uv", new THREE.Float32BufferAttribute(data.uv, 2));
        geometry.setIndex(data.indices);
        geometry.computeVertexNormals();
        const texture = new THREE.TextureLoader().load("data:" + canvas.mime + ";base64," + canvas.image_base64);
        texture.colorSpace = THREE.SRGBColorSpace;
        const material = new THREE.MeshBasicMaterial({
          map: texture, side: THREE.DoubleSide, transparent: true, opacity: 0.85,
          depthWrite: false, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1,
        });
        const quad = new THREE.Mesh(geometry, material);
        quad.name = canvas.id;
        quad.userData.canvasId = canvas.id;
        canvasGroup.add(quad);
      }
      scene.add(canvasGroup);
    }

    function update(mesh) {
      current = mesh;
      const planes = Object.keys(mesh.works && mesh.works.planes || {});
      options("insert-plane", planes.map((name) => [name, name]));
      const targets = planes.map((name) => [JSON.stringify({ kind: "plane", name }), name]);
      for (const body of mesh.bodies || []) {
        for (const face of body.mesh && body.mesh.face_frames || []) {
          targets.push([JSON.stringify({ kind: "face", body_id: body.id, face_id: face.id }),
            text("exchange_face", { body: body.id, face: face.id })]);
        }
      }
      options("canvas-target", targets);
      const sketches = (mesh.history || []).filter((node) => ["sketch", "insert_svg", "insert_dxf"].includes(node.op));
      options("export-sketch", sketches.map((node) => [node.id, node.params.name || node.id]), "exchange_no_sketch");
      const canvases = mesh.canvases || [];
      options("calibrate-canvas", canvases.map((canvas) => [canvas.id, canvas.name]), "exchange_no_canvas");
      get("canvas-list").textContent = canvases.length ? canvases.map((canvas) => text("exchange_canvas_item", {
        name: canvas.name, width: canvas.width_px, height: canvas.height_px,
        mmWidth: Number((canvas.width_px * canvas.scale_mm_per_px).toPrecision(8)),
        mmHeight: Number((canvas.height_px * canvas.scale_mm_per_px).toPrecision(8)),
        scale: canvas.scale_mm_per_px,
      })).join("\n") : text("exchange_no_canvas");
      renderCanvases(canvases);
      busy(localBusy || isBusy());
    }

    get("catalog-insert").addEventListener("click", () => run("catalog-result", async () => {
      const entry_id = get("catalog-entry").value;
      const catalogs = {
        "ISO-4017-M6x20": { catalog_id: "iso4017-dimensions", version: "2022.1", source: "standard-dimension table" },
        "SUP-PLATE-001": { catalog_id: "local-mock-parts", version: "1", source: "local mock" },
      };
      const id = get("link-component").value.trim();
      const host_component = get("catalog-host").value.trim();
      const hole_id = get("catalog-hole").value.trim();
      if (!catalogs[entry_id] || !id || (entry_id === "ISO-4017-M6x20" && (!host_component || !hole_id))) {
        throw catalogRequiredError();
      }
      const origin = ["link-x", "link-y", "link-z"].map((name) => {
        const value = get(name).value.trim();
        if (!value || !Number.isFinite(Number(value))) throw catalogRequiredError();
        return Number(value);
      });
      const data = await post("/api/assembly", {
        action: "insert_catalog_component", ...catalogs[entry_id], entry_id, id,
        host_component, hole_id, parent: get("link-parent").value, origin,
      });
      show(data);
      status("catalog-result", "exchange_insert_done", { name: entry_id });
    }));
    async function exportFormat(format, path = "") {
      const data = await post("/api/export", {
        format, ...(path ? { path } : {}),
        sketch: format === "sketch-dxf" ? get("export-sketch").value : "",
        ...(format === "step" ? { scope: get("export-step-scope").value } : {}),
      });
      status("export-result", "exchange_export_done", data);
      if (format === "stl" || format === "usd") {
        setMainStatus("workbench.status_exchange_exported", {
          format: format.toUpperCase(), path: data.export?.path || data.path || "",
        });
      }
    }

    get("export-submit").addEventListener("click", () => {
      const format = get("export-format").value;
      const path = get("export-path").value;
      selectedExportFormat = format;
      exportPaths.set(format, path);
      return run("export-result", () => exportFormat(format, path.trim()));
    });
    get("export-stl").addEventListener("click", () => run("export-result", () => exportFormat("stl")));
    get("export-usd").addEventListener("click", () => run("export-result", () => exportFormat("usd")));
    get("insert-submit").addEventListener("click", () => run("insert-result", async () => {
      const selected = await file("insert-file", 4);
      const extension = selected.name.split(".").pop().toLowerCase();
      if (!["svg", "dxf"].includes(extension)) throw new Error(text("exchange_bad_vector"));
      const data = await post("/api/insert/" + extension, {
        ...selected, scale_mm_per_unit: number("insert-scale", true), plane: get("insert-plane").value,
      });
      show(data);
      status("insert-result", "exchange_insert_done", { name: selected.name });
    }));
    get("canvas-submit").addEventListener("click", () => run("canvas-result", async () => {
      const selected = await file("canvas-file", 8);
      const data = await post("/api/insert/canvas", {
        image: selected.content, name: selected.name, scale: number("canvas-scale"),
        target: JSON.parse(get("canvas-target").value),
      });
      show(data);
      status("canvas-result", "exchange_insert_done", { name: selected.name });
    }));
    get("calibrate-submit").addEventListener("click", () => run("calibrate-result", async () => {
      const data = await post("/api/canvas/calibrate", {
        canvas: get("calibrate-canvas").value, p1: point("calibrate-p1"), p2: point("calibrate-p2"),
        distance_mm: number("calibrate-distance"),
      });
      show(data);
      status("calibrate-result", "exchange_calibrate_done");
    }));
    get("export-format").addEventListener("change", () => {
      const format = get("export-format").value;
      exportPaths.set(selectedExportFormat, get("export-path").value);
      selectedExportFormat = format;
      get("export-path").value = exportPaths.get(format) || "";
      busy(localBusy || isBusy());
    });
    window.addEventListener("workbench:languagechange", () => {
      if (current) update(current);
      statuses.forEach(({ key, params, error }, id) => status(id, key, params, error));
    });
    return { update, setBusy: busy };
  }

  window.WorkbenchExchange = Object.freeze({ mount, canvasQuad });
})(window);
