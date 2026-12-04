(function (root) {
  "use strict";

  const HOLE_STYLES = ["simple", "counterbore", "countersink", "tapped"];
  const DEPTH_MODES = ["blind", "through_all"];
  const THREAD_MODES = ["cosmetic", "modeled"];
  const THREAD_HANDS = ["right", "left"];
  const THREAD_DESIGNATIONS = [];
  const THREAD_STANDARDS = [];
  let threadSeries = [];
  const FIELD_SCHEMAS = {
    hole: {
      diameter: { type: "number", default: 4 },
      depth: { type: "number", default: 10 },
      placement_offset: { type: "vector2", default: [0, 0] },
      style: { type: "select", default: "simple", options: HOLE_STYLES },
      depth_mode: { type: "select", default: "blind", options: DEPTH_MODES },
      counterbore_diameter: { type: "number", default: 8 },
      counterbore_depth: { type: "number", default: 2 },
      countersink_diameter: { type: "number", default: 8 },
      countersink_angle: { type: "number", default: 90 },
      thread_standard: { type: "select", default: "ISO metric coarse v1", options: THREAD_STANDARDS },
      thread_designation: { type: "select", default: "M6x1", options: THREAD_DESIGNATIONS },
      thread_pitch: { type: "number", default: 1 },
      thread_fit_class: { type: "select", default: "6H", options: ["6H", "6g", "2B", "2A"] },
      thread_mode: { type: "select", default: "cosmetic", options: THREAD_MODES },
      thread_hand: { type: "select", default: "right", options: THREAD_HANDS },
      thread_length: { type: "number", default: 10 },
    },
    thread: {
      standard: { type: "select", default: "ISO metric coarse v1", options: THREAD_STANDARDS },
      designation: { type: "select", default: "M6x1", options: THREAD_DESIGNATIONS },
      pitch: { type: "number", default: 1 },
      fit_class: { type: "select", default: "6H", options: ["6H", "6g", "2B", "2A"] },
      mode: { type: "select", default: "cosmetic", options: THREAD_MODES },
      hand: { type: "select", default: "right", options: THREAD_HANDS },
      full_length: { type: "boolean", default: true },
      length: { type: "number", default: 10 },
      offset: { type: "number", default: 0 },
    },
  };

  function configureCatalog(catalog) {
    if (!catalog || catalog.version !== 1 || !Array.isArray(catalog.series) || !catalog.series.length) {
      throw new Error("Unsupported thread catalog");
    }
    threadSeries = catalog.series;
    THREAD_STANDARDS.splice(0, THREAD_STANDARDS.length, ...threadSeries.map((series) => series.id));
    THREAD_DESIGNATIONS.splice(0, THREAD_DESIGNATIONS.length, ...threadSeries.flatMap((series) => series.sizes.map((size) => size.designation)));
  }

  function seriesOptions(translate) {
    return threadSeries.map((series) => ({ value: series.id, label: translate(series.label_key) }));
  }

  function sizeOptions(standard) {
    const series = threadSeries.find((series) => series.id === standard);
    return series ? series.sizes.map((size) => size.designation) : [];
  }

  function threadSpecification(standard, designation) {
    const series = threadSeries.find((series) => series.id === standard);
    const size = series && series.sizes.find((size) => size.designation === designation);
    return size ? { ...size, internal_fit: series.internal_fit, external_fit: series.external_fit } : null;
  }

  function threadSettings(standard, designation, internal) {
    const size = threadSpecification(standard, designation || sizeOptions(standard)[0]);
    return size ? { standard, designation: size.designation, pitch: size.pitch,
      fit_class: internal ? size.internal_fit : size.external_fit, tap_drill: size.tap_drill } : null;
  }

  function finiteVector3(value) {
    const vector = value && typeof value.toArray === "function" ? value.toArray() : value;
    return Array.isArray(vector)
      && vector.length === 3
      && vector.every((component) => typeof component === "number" && Number.isFinite(component))
      ? [...vector]
      : null;
  }

  function readTypedFields(schema, values) {
    if (!schema || typeof schema !== "object" || !values || typeof values !== "object") return null;
    const result = {};
    for (const [key, definition] of Object.entries(schema)) {
      const raw = values[key];
      if (!definition || typeof definition.type !== "string") return null;
      if (definition.type === "number") {
        if ((typeof raw !== "string" && typeof raw !== "number") || String(raw).trim() === "") return null;
        const number = typeof raw === "number" ? raw : Number(raw);
        if (!Number.isFinite(number)) return null;
        result[key] = number;
      } else if (definition.type === "boolean") {
        if (typeof raw !== "boolean") return null;
        result[key] = raw;
      } else if (definition.type === "select") {
        if (typeof raw !== "string" || !definition.options.includes(raw)) return null;
        result[key] = raw;
      } else if (definition.type === "vector2") {
        if (!Array.isArray(raw) || raw.length !== 2 || raw.some((value) =>
          (typeof value !== "number" && typeof value !== "string") || String(value).trim() === "")) return null;
        const vector = raw.map((value) => typeof value === "number" ? value : Number(value));
        if (vector.some((value) => !Number.isFinite(value))) return null;
        result[key] = vector;
      } else {
        return null;
      }
    }
    return result;
  }

  function validFaceSelection(selection, activeBodyId, faceSurfaces, kind, assembly) {
    if (assembly || !selection || selection.kind !== "face" || selection.body_id !== activeBodyId) return null;
    if (!Number.isInteger(selection.id) || selection.id < 0) return null;
    const surface = Array.isArray(faceSurfaces) && faceSurfaces[selection.id];
    if (!surface || surface.id !== selection.id || surface.kind !== kind) return null;
    if (selection.surface && (selection.surface.id !== surface.id || selection.surface.kind !== surface.kind)) return null;
    const point = finiteVector3(selection.point);
    if (!point) return null;
    return { surface, point };
  }

  function facePickFromHit(hit, current, activeBodyId) {
    if (!hit || !current || typeof activeBodyId !== "string") return null;
    const triangle = hit.faceIndex;
    if (!Number.isInteger(triangle) || triangle < 0) return null;
    const triangleFaces = current.tri_face_ids;
    const indices = current.indices;
    if (!Array.isArray(triangleFaces) || !Array.isArray(indices) || triangleFaces.length !== indices.length / 3) return null;
    const id = triangleFaces[triangle];
    const surface = current.face_surfaces && current.face_surfaces[id];
    const point = finiteVector3(hit.point);
    if (!Number.isInteger(id) || id < 0 || !surface || surface.id !== id || !point) return null;
    return { kind: "face", id, point, body_id: activeBodyId };
  }

  function buildHoleCommand({ selection, activeBodyId, faceSurfaces, values, fields, busy = false, assembly = false }) {
    const sketchId = typeof values?.sketch_id === "string" ? values.sketch_id.trim() : "";
    const picked = validFaceSelection(selection, activeBodyId, faceSurfaces, "plane", assembly);
    if (busy || assembly || (!sketchId && !picked)) return null;
    const toFace = values.depth_mode === "to_object";
    const args = readTypedFields(fields, toFace ? { ...values, depth_mode: "blind", depth: 1 } : values);
    if (!args || args.diameter <= 0 || args.depth <= 0 || !HOLE_STYLES.includes(args.style) || !DEPTH_MODES.includes(args.depth_mode)) return null;
    if (args.style === "counterbore" && (args.counterbore_diameter <= args.diameter || args.counterbore_depth <= 0)) return null;
    if (args.style === "countersink" && (args.countersink_diameter <= args.diameter || args.countersink_angle <= 0 || args.countersink_angle >= 179)) return null;
    if (args.style === "tapped") {
      const size = threadSpecification(args.thread_standard, args.thread_designation);
      if (!size || args.thread_fit_class !== size.internal_fit || Math.abs(args.thread_pitch - size.pitch) > 1e-9
        || Math.abs(args.diameter - size.tap_drill) > 0.02 || !THREAD_MODES.includes(args.thread_mode) || !THREAD_HANDS.includes(args.thread_hand)) return null;
    }
    if (!toFace && values.drill_tip_angle !== undefined && String(values.drill_tip_angle).trim() !== "") {
      const angle = Number(values.drill_tip_angle);
      if (!Number.isFinite(angle) || angle <= 0 || angle >= 180 || args.depth_mode !== "blind") return null;
      args.drill_tip_angle = angle;
    }
    if (sketchId) {
      const ids = typeof values.sketch_entity_ids === "string"
        ? values.sketch_entity_ids.trim().split(/[\s,]+/).filter(Boolean) : values.sketch_entity_ids;
      if (!Array.isArray(ids) || !ids.length || ids.some((id) => typeof id !== "string" || !id.trim()) || args.style === "tapped") return null;
      args.sketch_id = sketchId;
      args.sketch_entity_ids = [...ids];
    }
    if (toFace) {
      const target = values.termination_face;
      const point = finiteVector3(target?.point), normal = finiteVector3(target?.normal);
      if (!target || target.body_id !== activeBodyId || !Number.isInteger(target.id) || target.id < 0
        || !point || !normal || !normal.some((n) => n !== 0) || args.style !== "simple") return null;
      args.extent = "to_object";
      args.target_point = point;
      args.target_normal = normal;
      args.target_face_point = [...point];
    }
    return { op: "hole", args };
  }

  function buildThreadCommand({ selection, activeBodyId, faceSurfaces, values, fields, busy = false, assembly = false }) {
    const picked = validFaceSelection(selection, activeBodyId, faceSurfaces, "cylinder", assembly);
    if (busy || !picked || typeof selection.internal !== "boolean") return null;
    const args = readTypedFields(fields, values);
    if (!args || !THREAD_DESIGNATIONS.includes(args.designation) || !THREAD_MODES.includes(args.mode) || !THREAD_HANDS.includes(args.hand)) return null;
    const size = threadSpecification(args.standard, args.designation);
    if (!size || Math.abs(args.pitch - size.pitch) > 1e-9 || args.fit_class !== (selection.internal ? size.internal_fit : size.external_fit)) return null;
    if (args.full_length !== true && args.length <= 0) return null;
    if (args.offset < 0) return null;
    return { op: "thread", args };
  }

  function repeatThreadSettings(history) {
    if (!Array.isArray(history)) return null;
    const previous = [...history].reverse().find((node) => node && node.op === "thread");
    if (!previous || !previous.params) return null;
    const keys = ["standard", "designation", "pitch", "fit_class", "mode", "hand", "full_length", "length", "offset"];
    const values = {};
    for (const key of keys) {
      if (Object.prototype.hasOwnProperty.call(previous.params, key)) values[key] = previous.params[key];
    }
    values.repeat = true;
    return values;
  }

  root.HoleThread = Object.freeze({
    configureCatalog,
    seriesOptions,
    sizeOptions,
    threadSpecification,
    threadSettings,
    fieldSchemas: FIELD_SCHEMAS,
    finiteVector3,
    readTypedFields,
    validFaceSelection,
    facePickFromHit,
    buildHoleCommand,
    buildThreadCommand,
    repeatThreadSettings,
  });
})(window);
