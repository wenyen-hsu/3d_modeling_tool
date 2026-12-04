const solidPatternOps = new Set(["mirror", "pattern_rect", "pattern_circ", "pattern_path", "pattern_feature", "pattern_construction"]);

function fail(key) {
  throw new TypeError(key);
}

function finiteNumber(value) {
  return typeof value === "number" && Number.isFinite(value);
}

function count(value) {
  return Number.isInteger(value) && value >= 1 && value <= 100;
}

function vector(value) {
  return Array.isArray(value) && value.length === 3 && value.every(finiteNumber);
}

function nonzero(value) {
  return Math.hypot(...value) > 1e-12;
}

export function constructionPatternDirection(kind, seed) {
  const direction = kind === "plane" ? seed?.normal : kind === "axis" ? seed?.direction : [1, 0, 0];
  if (!["plane", "axis", "point"].includes(kind) || !vector(direction) || !nonzero(direction)) {
    fail("workbench.solid_pattern_invalid_direction");
  }
  return [...direction];
}

export function capturePathEdge(mesh, bodyId, edgeId) {
  const body = (mesh?.bodies || []).find((item) => item.id === bodyId);
  const reference = body?.mesh?.edge_frames?.[edgeId]?.path_ref;
  if (!reference) fail("workbench.solid_pattern_invalid_path");
  return { path_source: "edge", path_body_id: bodyId, path_edge_ref: reference };
}

export function validateSolidPatternCommand(op, args) {
  if (!solidPatternOps.has(op) || !args || typeof args !== "object" || Array.isArray(args)) {
    fail("workbench.solid_pattern_invalid_number");
  }
  if (op === "pattern_construction") {
    if (!["plane", "axis", "point"].includes(args.seed_kind)
        || typeof args.seed_ref !== "string" || !args.seed_ref.trim()) {
      fail("workbench.construction_pattern_missing_seed");
    }
    const layout = args.layout ?? "linear";
    if (!["linear", "circular", "path"].includes(layout)) fail("workbench.feature_pattern_invalid_layout");
    if (layout !== "linear") {
      let parameters = args;
      if (layout === "circular" && args.axis_ref) {
        if (typeof args.axis_ref !== "string" || !args.axis_ref.trim()) fail("workbench.solid_pattern_invalid_direction");
        parameters = { ...args, axis_origin: [0, 0, 0], axis_dir: [0, 0, 1] };
      } else if (layout === "circular" && (!vector(args.axis_dir) || !nonzero(args.axis_dir))) {
        fail("workbench.solid_pattern_invalid_direction");
      }
      validateSolidPatternCommand(layout === "circular" ? "pattern_circ" : "pattern_path", { ...parameters, result_mode: "separate" });
      return args;
    }
    if (!count(args.count)) fail("workbench.solid_pattern_invalid_count");
    if (!finiteNumber(args.spacing)) fail("workbench.solid_pattern_invalid_spacing");
    if (args.direction != null && (!vector(args.direction) || !nonzero(args.direction))) {
      fail("workbench.solid_pattern_invalid_direction");
    }
    return args;
  }
  if (op === "pattern_feature") {
    const seed = args.seed_feature_id || args.seed_hole_id;
    if (typeof seed !== "string" || !seed.trim()
        || (args.seed_feature_id && args.seed_hole_id && args.seed_feature_id !== args.seed_hole_id)) {
      fail("workbench.feature_pattern_missing_seed");
    }
    if (!["identical", "adjust", "optimized"].includes(args.compute)) fail("workbench.feature_pattern_invalid_compute");
    const layout = args.layout ?? "linear";
    if (!["linear", "rectangular", "circular", "path"].includes(layout)) fail("workbench.feature_pattern_invalid_layout");
    if (layout !== "linear") {
      validateSolidPatternCommand({ rectangular: "pattern_rect", circular: "pattern_circ", path: "pattern_path" }[layout], { ...args, result_mode: "separate" });
      return args;
    }
    if (!count(args.count)) fail("workbench.solid_pattern_invalid_count");
    if (!finiteNumber(args.spacing)) fail("workbench.solid_pattern_invalid_spacing");
    if (!vector(args.direction) || (args.count > 1 && !nonzero(args.direction))) {
      fail("workbench.solid_pattern_invalid_direction");
    }
    return args;
  }
  if (!["separate", "fused"].includes(args.result_mode)) {
    fail("workbench.solid_pattern_invalid_number");
  }
  if (op === "pattern_rect") {
    if (!count(args.count_u) || !count(args.count_v) || args.count_u * args.count_v > 100) {
      fail("workbench.solid_pattern_invalid_count");
    }
    if (!finiteNumber(args.spacing_u) || !finiteNumber(args.spacing_v)) {
      fail("workbench.solid_pattern_invalid_spacing");
    }
    if (!vector(args.dir_u) || !vector(args.dir_v)
        || (args.count_u > 1 && !nonzero(args.dir_u))
        || (args.count_v > 1 && !nonzero(args.dir_v))) {
      fail("workbench.solid_pattern_invalid_direction");
    }
  } else if (op === "pattern_circ") {
    if (!count(args.count)) fail("workbench.solid_pattern_invalid_count");
    if (!finiteNumber(args.angle_deg) || args.angle_deg === 0 || Math.abs(args.angle_deg) > 360) {
      fail("workbench.solid_pattern_invalid_angle");
    }
    if (!vector(args.axis_origin) || !vector(args.axis_dir)
        || (args.count > 1 && !nonzero(args.axis_dir))) {
      fail("workbench.solid_pattern_invalid_direction");
    }
  } else if (op === "pattern_path") {
    if (!count(args.count)) fail("workbench.solid_pattern_invalid_count");
    const source = args.path_source === undefined ? "segment" : args.path_source;
    const orientation = args.orientation === undefined ? "identical" : args.orientation;
    const fraction = args.path_fraction === undefined ? 1 : args.path_fraction;
    const banking = args.banking ?? "minimal", bank = args.bank_deg ?? 0;
    if (!["minimal", "frenet", "fixed_up"].includes(banking) || !finiteNumber(bank)
        || (orientation !== "path_direction" && (banking !== "minimal" || bank !== 0))
        || (banking === "fixed_up" && (!vector(args.up_vector) || !nonzero(args.up_vector)))) fail("workbench.modeling_reason_invalid_banking");
    if (!["segment", "edge", "sketch"].includes(source)
        || !["identical", "path_direction"].includes(orientation)
        || (args.reverse !== undefined && typeof args.reverse !== "boolean")
        || !finiteNumber(fraction) || fraction <= 0 || fraction > 1) {
      fail("workbench.solid_pattern_invalid_path");
    }
    if (source !== "segment") {
      const refs = source === "edge" ? [args.path_body_id, args.path_edge_ref] : [args.path_sketch_id, args.path_curve_ref];
      if (refs.some((ref) => typeof ref !== "string" || !ref.trim())) fail("workbench.solid_pattern_invalid_path");
      return args;
    }
    const validEndpoints = vector(args.path_start) && vector(args.path_end);
    const delta = validEndpoints ? args.path_end.map((value, index) => value - args.path_start[index]) : [];
    if (!validEndpoints || !delta.every(finiteNumber) || Math.hypot(...delta) <= 1e-9) {
      fail("workbench.solid_pattern_invalid_path");
    }
  } else {
    if (!vector(args.point) || !vector(args.normal) || !nonzero(args.normal)) {
      fail("workbench.solid_pattern_invalid_direction");
    }
    if (typeof args.keep_original !== "boolean") {
      fail("workbench.solid_pattern_invalid_number");
    }
    if (args.result_mode === "fused" && !args.keep_original) {
      fail("workbench.solid_pattern_invalid_number");
    }
  }
  return args;
}

export function createSolidPatternController(applyOperation) {
  if (typeof applyOperation !== "function") throw new TypeError("applyOperation must be a function");
  let operation = null;
  return {
    get operation() {
      return operation;
    },
    open(op) {
      if (!solidPatternOps.has(op)) fail("workbench.solid_pattern_invalid_number");
      operation = op;
    },
    cancel() {
      operation = null;
    },
    async apply(args) {
      if (!operation) fail("workbench.solid_pattern_invalid_number");
      validateSolidPatternCommand(operation, args);
      const result = await applyOperation(operation, args);
      if (result && result.ok === true) operation = null;
      return result;
    },
  };
}
