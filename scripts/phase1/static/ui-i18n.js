(function (window) {
  "use strict";

  const LOCALES = ["en", "zh-TW"];
  const STORAGE_KEY = "cadworkbench.locale";
  const own = (object, key) => Object.prototype.hasOwnProperty.call(object, key);
  const messages = Object.create(null);
  const documentErrorKeys = Object.freeze({
    invalid_json: "workbench.document_error_invalid_json",
    duplicate_key: "workbench.document_error_invalid_json",
    invalid_document: "workbench.document_error_invalid_json",
    invalid_request: "workbench.document_error_invalid_json",
    unsupported_fields: "workbench.document_error_invalid_json",
    integrity_mismatch: "workbench.document_error_integrity",
    invalid_integrity: "workbench.document_error_integrity",
    invalid_version: "workbench.document_error_version",
    unsupported_version: "workbench.document_error_version",
    document_too_large: "workbench.document_error_too_large",
    invalid_step: "workbench.step_error_invalid",
    invalid_step_request: "workbench.step_error_invalid",
    step_too_large: "workbench.step_error_too_large",
    step_export_failed: "workbench.step_error_export",
    invalid_step_scope: "workbench.step_error_scope",
    backup_missing: "workbench.document_error_backup_missing",
    backup_corrupt: "workbench.document_error_backup_corrupt",
    backup_write_failed: "workbench.document_error_backup_write",
  });
  let currentLocale;

  function isPlainObject(value) {
    if (!value || typeof value !== "object" || Array.isArray(value)) return false;
    const prototype = Object.getPrototypeOf(value);
    const plainPrototype = prototype === null || (
      Object.getPrototypeOf(prototype) === null
      && own(prototype, "constructor")
      && typeof prototype.constructor === "function"
      && prototype.constructor.name === "Object"
    );
    return plainPrototype
      && Object.prototype.toString.call(value) === "[object Object]";
  }

  function validIdentifier(value) {
    return typeof value === "string"
      && /^[A-Za-z][A-Za-z0-9_-]*$/.test(value)
      && !["constructor", "prototype", "__proto__"].includes(value.toLowerCase());
  }

  function validNamespace(value) {
    return validIdentifier(value);
  }

  function validMessageKey(value) {
    return typeof value === "string" && value.split(".").every(validIdentifier);
  }

  function registerMessages(namespace, tables) {
    if (!validNamespace(namespace)) throw new TypeError("Invalid message namespace");
    if (!isPlainObject(tables) || Object.keys(tables).some((locale) => !LOCALES.includes(locale))) {
      throw new TypeError("Message tables must use supported locales");
    }
    if (own(messages, namespace)) throw new TypeError(`Message namespace already registered: ${namespace}`);
    const normalized = Object.create(null);
    for (const locale of LOCALES) {
      const table = tables[locale];
      if (!own(tables, locale) || !isPlainObject(table)) throw new TypeError(`Missing or invalid ${locale} message table`);
      const safeTable = Object.create(null);
      for (const key of Object.keys(table)) {
        if (!validMessageKey(key) || typeof table[key] !== "string") {
          throw new TypeError(`Invalid message entry: ${namespace}.${key}`);
        }
        safeTable[key] = table[key];
      }
      normalized[locale] = Object.freeze(safeTable);
    }
    messages[namespace] = Object.freeze(normalized);
  }

  function getMessageKeys(namespace, locale) {
    const tables = messages[namespace];
    const table = tables && tables[LOCALES.includes(locale) ? locale : "en"];
    return Object.freeze(table ? Object.keys(table).sort() : []);
  }

  function resolveParameter(value, depth) {
    if (depth > 8) return String(value);
    if (Array.isArray(value)) return value.map((item) => resolveParameter(item, depth + 1)).join("");
    if (isPlainObject(value) && typeof value.$message === "string" && own(value, "$message")) {
      return translate(value.$message, value.params, depth + 1);
    }
    return String(value);
  }

  function translate(key, params, depth) {
    if (typeof key !== "string") return String(key);
    const separator = key.indexOf(".");
    if (separator < 1) return key;
    const namespace = key.slice(0, separator);
    const messageKey = key.slice(separator + 1);
    const tables = messages[namespace];
    let message = tables && tables[currentLocale] && own(tables[currentLocale], messageKey)
      ? tables[currentLocale][messageKey]
      : tables && tables.en && own(tables.en, messageKey)
        ? tables.en[messageKey]
        : key;
    const values = isPlainObject(params) ? params : {};
    return message.replace(/\{([a-zA-Z0-9_]+)\}/g, (placeholder, name) =>
      own(values, name) && values[name] !== undefined && values[name] !== null
        ? resolveParameter(values[name], depth || 0)
        : placeholder
    );
  }

  function t(key, params) {
    return translate(key, params, 0);
  }

  function documentFailureStatus(data, fallback) {
    const errorKey = data && typeof data.code === "string" && own(documentErrorKeys, data.code)
      ? documentErrorKeys[data.code]
      : null;
    const detail = data && data.parameter_error;
    const detailKey = detail && `parameter_error_${detail.code}`;
    const detailParams = { ...(detail && detail.params) };
    if (detail && detail.code === "units" && detailParams.unit === "") {
      detailParams.unit = { $message: "workbench.parameter_unitless" };
    }
    if (detail && detail.code === "positive" && ["distance", "radius", "diameter"].includes(detailParams.kind)) {
      detailParams.kind = { $message: `workbench.parameter_${detailParams.kind}` };
    }
    const message = detailKey && own(messages.workbench.en, detailKey)
      ? { $message: `workbench.${detailKey}`, params: detailParams }
      : errorKey
      ? { $message: errorKey, params: {} }
      : String((data && data.error) || fallback || "Replay failed");
    return { key: "workbench.status_error", params: { message } };
  }

  function currentDocument() {
    return window.document || null;
  }

  function matchingElements(root, selector) {
    const elements = [];
    if (!root) return elements;
    if (typeof root.matches === "function" && root.matches(selector)) elements.push(root);
    if (typeof root.querySelectorAll === "function") elements.push(...root.querySelectorAll(selector));
    return elements;
  }

  function translationParams(element) {
    const serialized = element.getAttribute("data-i18n-params");
    if (!serialized) return {};
    try {
      const parsed = JSON.parse(serialized);
      return isPlainObject(parsed) ? parsed : {};
    } catch (_) {
      return {};
    }
  }

  function applyTranslations(root) {
    const document = currentDocument();
    const scope = root || document;
    if (!scope) return;

    matchingElements(scope, "[data-i18n]").forEach((element) => {
      if (element.childElementCount > 0) return;
      element.textContent = t(element.getAttribute("data-i18n"), translationParams(element));
    });
    matchingElements(scope, "[data-i18n-option]").forEach((element) => {
      element.textContent = t(element.getAttribute("data-i18n-option"), translationParams(element));
    });
    [
      ["title", "data-i18n-title"],
      ["placeholder", "data-i18n-placeholder"],
      ["aria-label", "data-i18n-aria-label"],
      ["label", "data-i18n-label"],
    ].forEach(([attribute, marker]) => {
      matchingElements(scope, `[${marker}]`).forEach((element) => {
        element.setAttribute(attribute, t(element.getAttribute(marker), translationParams(element)));
      });
    });

    if (document && document.documentElement) {
      document.documentElement.lang = currentLocale;
      if (typeof document.documentElement.setAttribute === "function") {
        document.documentElement.setAttribute("data-workbench-locale", currentLocale);
      }
    }
    if (document && typeof document.getElementById === "function") {
      const selector = document.getElementById("workbench-locale");
      if (selector) selector.value = currentLocale;
    }
  }

  function availableStorage() {
    try {
      return window.localStorage;
    } catch (_) {
      return null;
    }
  }

  function initialLocale() {
    const document = currentDocument();
    const serverLocale = document && document.documentElement
      && typeof document.documentElement.getAttribute === "function"
      ? document.documentElement.getAttribute("data-workbench-locale")
      : null;
    if (LOCALES.includes(serverLocale)) return serverLocale;

    const storage = availableStorage();
    try {
      const stored = storage && storage.getItem(STORAGE_KEY);
      if (LOCALES.includes(stored)) return stored;
    } catch (_) {
      // Storage may be disabled by the browser.
    }
    const language = (window.navigator && window.navigator.language) || "";
    return language.toLowerCase().startsWith("zh") ? "zh-TW" : "en";
  }

  function persistLocale(locale) {
    try {
      if (typeof window.fetch !== "function") return;
      const request = window.fetch("/api/preferences", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ locale }),
        keepalive: true,
      });
      if (request && typeof request.catch === "function") request.catch(() => {});
    } catch (_) {
      // The page-local locale remains usable if persistence is unavailable.
    }
  }

  function setLocale(locale) {
    if (!LOCALES.includes(locale)) throw new TypeError("Unsupported workbench locale");
    currentLocale = locale;
    const storage = availableStorage();
    try {
      if (storage) storage.setItem(STORAGE_KEY, locale);
    } catch (_) {
      // The selected language remains active for this page even without storage.
    }
    applyTranslations();
    persistLocale(locale);
    if (typeof window.dispatchEvent === "function" && typeof window.CustomEvent === "function") {
      window.dispatchEvent(new window.CustomEvent("workbench:languagechange", { detail: { locale } }));
    }
    return currentLocale;
  }

  const api = Object.freeze({
    getLocale: () => currentLocale,
    setLocale,
    t,
    documentFailureStatus,
    registerMessages,
    applyTranslations,
    getMessageKeys,
  });
  window.WorkbenchUI = api;

  registerMessages("workbench", {
    en: {
      language_label: "Language / 語言", part_tab: "Part 1", meta: "mm · solids via safe.py",
      save_document: "Save + download", open_document: "Open",
      open_step: "Open STEP", export_step: "Export STEP", export_step_scope: "Export scope",
      export_step_active: "Active body", export_step_all: "All model bodies",
      step_limitations_label: "STEP limits",
      import_step: "Imported STEP solid",
      step_limitations: "STEP keeps geometry only: placements are flattened; source assembly structure and poses, names, colors, metadata, and design history are lost. Each closed solid becomes a separate fixed-shape history node. Export includes model bodies only, not assembly components or poses.",
      step_replace_confirm: "Open this STEP file and replace the entire current document, including part bodies, components, assembly, and undo/redo? Unsaved changes will be lost. The last-saved backup will remain unchanged.",
      step_error_invalid: "STEP could not be read as valid closed solids, or it contains unsupported loose geometry. The current document and saved backup were not changed.",
      step_error_too_large: "STEP exceeds the 8 MiB upload or 5 MiB embedded-BRep limit. The current document and saved backup were not changed.",
      step_error_export: "STEP export requires at least one valid native OCCT solid. Non-native shapes are not tessellated; assembly components and poses are excluded.",
      step_error_scope: "Choose Active body or All model bodies for STEP export.",
      status_step_opened: "Opened STEP; replaced the entire document with {bodies} imported solid bodies.",
      status_step_exported: "Exported STEP: {scope}. Assembly components and poses were excluded.",
      recover_document: "Recover last saved",
      document_backup_scope: "Only the latest explicit Save is kept on this device; Open does not overwrite it.",
      document_backup_available: "Last saved backup: {name} · {features} features · SHA-256 {checksum}",
      document_backup_none: "No last-saved backup is available on this device.",
      document_status_saved: "Local backup saved (v2): {name} · {features} features · SHA-256 {checksum}",
      document_status_migrated: "Migrated v1 → v2: {name} · {features} features · SHA-256 {checksum}",
      document_status_verified: "Verified v2: {name} · {features} features · SHA-256 {checksum}",
      document_status_recovered: "Recovered saved backup: {name} · {features} features · SHA-256 {checksum}",
      document_status_recovered_migrated: "Recovered and migrated v1 → v2: {name} · {features} features · SHA-256 {checksum}",
      document_status_modified: "Modified; Save to refresh the checksum and local backup.",
      document_error_invalid_json: "The document is truncated, invalid, or contains unsupported fields. Active document and backup were not changed.",
      document_error_integrity: "Document integrity verification failed. Active document and backup were not changed.",
      document_error_version: "This document version is not supported. Active document and backup were not changed.",
      document_error_too_large: "The document exceeds the 16 MiB limit. Active document and backup were not changed.",
      document_error_backup_missing: "No saved backup is available to recover.",
      document_error_backup_corrupt: "The saved backup is corrupt and was not recovered.",
      document_error_backup_write: "The saved backup could not be written; the previous backup was preserved.",
      sketch_group: "Sketch", create_group: "Create", modify_group: "Modify", planes_group: "Planes",
      axes_group: "Axes", points_group: "Points", joints_group: "Joints",
      new_sketch: "New sketch", sketch: "Sketch", line: "Line", circle: "Circle",
      closed_spline: "Closed spline", spline: "Spline", project_body: "Project body edges",
      project: "Project", coincident: "Coincident", coinc_short: "Coinc.", horizontal: "Horizontal",
      horizontal_short: "Horiz", vertical: "Vertical", vertical_short: "Vert", parallel: "Parallel", perpendicular: "Perpendicular",
      parallel_short: "Par", tangent: "Tangent", tangent_short: "Tan", linear_dimension: "Linear dimension",
      dimension_short: "Dim", radial_dimension: "Radial dimension", radius_short: "R dim",
      extrude_sketch: "Extrude sketch", sketch_extrude_short: "Sk ext", revolve_sketch: "Revolve sketch",
      sketch_revolve_short: "Sk rev", box: "Box", extrude: "Extrude", revolve: "Revolve", sweep: "Sweep",
      loft: "Loft", contour_extrude: "Contour extrude", contour: "Contour", boolean: "Boolean", legacy_boolean: "Legacy sample Boolean", mirror: "Mirror",
      cylinder: "Cylinder", combine: "Combine", combine_join: "Join", combine_cut: "Cut", combine_intersect: "Intersect",
      pattern_path: "Pattern on path", pattern_path_short: "Pat path",
      path_source: "Path source", path_segment: "Segment", path_edge: "Body edge", path_sketch: "Sketch curve",
      path_capture_hint: "Click an edge on any body; the active seed body will stay unchanged.",
      sketch_mirror: "Sketch mirror", sketch_pattern_rect: "Sketch rectangular pattern", sketch_pattern_circ: "Sketch circular pattern",
      sketch_pattern_edit: "Pattern to edit (blank = new)", sketch_pattern_axis: "Axis line ID (blank = fixed UV axis below)",
      sketch_pattern_axis_start: "Axis start U / V", sketch_pattern_axis_end: "Axis end U / V",
      sketch_pattern_count: "U / circular count (includes seed)", sketch_pattern_suppressed: "Suppressed copy indices (comma separated)",
      sketch_pattern_dir_u: "U direction (U / V)", sketch_pattern_dir_v: "V direction (U / V)", sketch_pattern_center: "Center U / V",
      sketch_pattern_hint: "Source is kept. Mirror adds solver symmetry relations. Edit saved groups here; changes rebuild downstream profiles.",
      sketch_pattern_invalid: "Choose sketch entities, a nonzero mirror axis, integer counts 1–100, finite spacing/directions and valid non-seed suppression indices.",
      pattern_transform: "Pattern transform",
      sketch_pattern_count_v: "V count", sketch_pattern_angle: "Span (degrees)",
      sketch_pattern_spacing_u: "U spacing", sketch_pattern_spacing_v: "V spacing",
      path_body_id: "Path body ID", path_edge_ref: "Stable edge reference", path_sketch_id: "Sketch ID",
      path_curve_ref: "Curve ID / ordered line IDs", path_orientation: "Orientation",
      path_orientation_identical: "Keep source orientation", path_orientation_direction: "Follow path direction",
      path_reverse: "Reverse", path_fraction: "Fraction of total length (0–1]", path_use_edge: "Capture path edge",
      sphere: "Sphere",
      loft_sections: "Loft sections (JSON XYZ rings; null = default)",
      loft_sections_invalid: "Enter valid JSON for loft sections. The model was not changed.",
      vertex_kind: "vertex", plane_pick_slot: "Pick {slot}", plane_pick_filled: "{slot}: picked #{id} (pick again)",
      plane_pick_prompt: "Pick a model {kind} for {slot}. References capture the active body; switch bodies between picks if needed.",
      plane_pick_straight_only: "This reference requires a straight edge. Curved edges are not supported here.",
      plane_clear_picks: "Clear picked references / use typed values",
      plane_path_edges: "Picked edge chain", plane_path_sketch: "Sketch path",
      plane_path_entities: "Ordered entity IDs (comma separated)",
      plane_path_pick_invalid: "Pick distinct edges from the same body, in connected path order. Clear picks to restart.",
      plane_path_picked: "path: picked #{id} ({count} edges; click more)",
      bodies_panel_title: "Solid bodies", body_list_hint: "Click a body to make it active for later modeling actions.",
      body_list_empty: "No solid bodies", body_entry: "{shape} · {id} · {volume} mm³",
      combine_body_label: "{shape} · {id}",
      body_entry_active: "Active · {shape} · {id} · {volume} mm³", active_body_physical_scope: "Mass properties and single-body exports apply to the active body only; save the document for all bodies.",
      create_independent_body: "Create independent body", body_shape: "Shape", body_origin_hint: "Origin offset (mm): X, Y, Z",
      create_body: "Create body", combine_target: "Target body", combine_operation: "Operation", combine_tools: "Tool bodies",
      combine_keep_tools: "Keep tools", combine_selected: "Combine selected bodies",
      composite_body_hint: "Disconnected positive-volume results stay one composite body; fragments are not separately editable.",
      assembly_body_scope: "Assembly components remain separate; they are not Combine operands.",
      body_parameters_invalid: "Enter finite coordinates and positive dimensions.",
      combine_invalid_selection: "Choose one target and at least one different tool body.",
      solid_pattern_panel_title: "Pattern and mirror", solid_pattern_scope: "Patterns copy the active whole solid, not individual features or faces.",
      feature_pattern: "Hole feature pattern", feature_pattern_seed: "Seed hole",
      construction_pattern: "Construction pattern", construction_seed_kind: "Seed type",
      construction_seed_ref: "Construction seed", construction_plane: "Plane", construction_axis: "Axis", construction_point: "Point",
      construction_pattern_scope: "Translate construction planes, axes, or points only. Count includes the seed; no sketch curves or solid bodies are created. No active body is required.",
      construction_auto_direction: "Use seed normal / axis direction (points: +X)",
      construction_pattern_missing_seed: "Choose an existing construction plane, axis, or point.",
      feature_pattern_scope: "Replay a planar To Object hole on the same body. Count includes the seed; optimized is unsupported.",
      feature_pattern_spacing: "Spacing (mm)", feature_pattern_direction: "Station direction",
      parameter_direction: "Direction",
      feature_pattern_compute: "Compute", compute_adjust: "Adjust each depth", compute_identical: "Identical seed depth",
      feature_pattern_missing_seed: "Choose an earlier To Object hole on the active body. Edit the hole extent in the timeline first.",
      feature_pattern_invalid_compute: "Choose adjust or identical; optimized is unsupported.",
      hole_extent: "Hole extent", hole_distance: "Distance", hole_to_object: "To Object (plane)",
      hole_target_point: "Target plane point", hole_target_normal: "Target plane normal",
      solid_pattern_count_hint: "Pattern counts include the unchanged source body, with at most 100 total instances.",
      solid_pattern_active_body: "Active body: {body}", solid_pattern_no_active_body: "No active body",
      solid_pattern_assembly_unsupported: "Pattern and mirror are unavailable while an assembly is displayed.",
      solid_pattern_result_mode: "Result mode", result_separate: "Separate bodies", result_fused: "Fused composite",
      solid_pattern_mode_hint: "Separate is the default; fused preserves legacy pattern behavior.",
      solid_pattern_apply: "Apply", solid_pattern_cancel: "Cancel", pattern_direction_u: "Direction U",
      pattern_direction_v: "Direction V", pattern_axis_origin: "Axis origin",
      pattern_axis_direction: "Axis direction", pattern_path_start: "Path start",
      pattern_path_end: "Path end",
      pattern_path_seed_hint: "Count includes the unchanged seed at the chosen path start. Equal-distance copies keep the seed's initial offset; reversing starts at the other end. Sketch circles, ordered lines and sampled splines are supported.",
      mirror_plane_point: "Plane point", mirror_plane_normal: "Plane normal",
      mirror_keep_original: "Keep original body", mirror_result_hint: "Keep original off returns only the reflection. With it on, choose separate bodies or a fused result.",
      solid_pattern_invalid_number: "Enter finite numeric values.", solid_pattern_invalid_count: "Counts must be integers from 1 to 100, with at most 100 total instances.",
      solid_pattern_invalid_spacing: "Enter finite spacing values.", solid_pattern_invalid_angle: "Enter a non-zero span from -360 to 360 degrees.",
      solid_pattern_invalid_direction: "A used direction or plane normal must be non-zero.",
      solid_pattern_invalid_path: "Choose a valid path reference or finite distinct segment endpoints, a supported orientation, and a length fraction in (0, 1].",
      solid_pattern_no_body: "Select an active solid body before applying this operation.",
      fillet: "Fillet", chamfer: "Chamfer", shell: "Shell", planar_cut: "Planar cut", cut: "Cut",
      move: "Move", press_pull: "Press/Pull", hole: "Hole", rectangular_pattern: "Rectangular pattern",
      thread: "Thread", hole_panel_title: "Hole", thread_panel_title: "Thread",
      feature_pick_planar: "Select a planar face and click its actual location.",
      feature_pick_cylinder: "Select a tap-drill bore or nominal major-diameter external cylinder (M6: 6 mm). Modeled threads cut grooves; cosmetic threads leave geometry unchanged.",
      thread_requires_cylindrical_face: "Thread requires a cylindrical face.",
      feature_selected_face: "Selected face {id} on active body.", feature_wrong_face: "This operation requires a {surface} face.",
      feature_no_face: "Click a face on the active body to continue.", feature_assembly_unsupported: "Hole and Thread are unavailable while an assembly is displayed.",
      feature_no_face_hit: "No valid face hit was found; select a finite point on the active body.",
      feature_apply: "Apply", feature_cancel: "Cancel", feature_failed: "Feature failed: {reason}",
      feature_invalid_typed_edit: "Enter finite numeric values and valid typed options.",
      thread_repeat_unavailable: "Repeat Thread needs an earlier successful Thread feature.",
      status_hole_open: "Hole is pending: select a planar face and edit its parameters.",
      status_thread_open: "Thread is pending: select a cylindrical face and edit its parameters.",
      status_hole_cancelled: "Hole cancelled; the model was not changed.", status_thread_cancelled: "Thread cancelled; the model was not changed.",
      status_hole_complete: "Hole applied.", status_thread_complete: "Thread applied.",
      hole_diameter: "Diameter (mm)", hole_depth: "Depth (mm)", hole_offset_u: "Placement U (mm)", hole_offset_v: "Placement V (mm)",
      hole_style: "Style", hole_simple: "Simple", hole_counterbore: "Counterbore", hole_countersink: "Countersink", hole_tapped: "Tapped",
      hole_depth_mode: "Depth mode", hole_blind: "Blind", hole_through_all: "Through all",
      hole_counterbore_diameter: "Counterbore diameter (mm)", hole_counterbore_depth: "Counterbore depth (mm)",
      hole_countersink_diameter: "Countersink diameter (mm)", hole_countersink_angle: "Countersink angle (degrees)",
      thread_standard: "Series", thread_designation: "Size", thread_pitch: "Pitch (mm)", thread_fit_class: "Fit class",
      thread_series_metric_coarse: "Metric coarse", thread_series_metric_fine: "Metric fine",
      thread_series_unc: "UNC", thread_series_unf: "UNF",
      thread_mode: "Thread mode", thread_cosmetic: "Cosmetic", thread_modeled: "Modeled", thread_hand: "Hand",
      thread_right: "Right-hand", thread_left: "Left-hand", thread_full_length: "Use full cylindrical face length",
      thread_length: "Length (mm)", thread_offset: "Offset (mm)", thread_repeat: "Repeat Thread",
      thread_callout_summary: "{series} · {designation} · pitch {pitch} mm · {fit_class} · {hand} · {mode} · surface Ø{surface_diameter} / nominal major Ø{major_diameter} mm",
      press_pull_panel_title: "Press/Pull", press_pull_face_label: "Target face",
      press_pull_pick_face: "Select a face in the model.", press_pull_selected_face: "Selected face {id}",
      press_pull_selecting_face: "Selecting face…", press_pull_distance: "Signed distance (mm)",
      press_pull_hint: "Enter a signed distance in mm. Positive grows outward; negative cuts inward.",
      press_pull_assembly_unsupported: "Press/Pull is unavailable while an assembly is displayed. Return to the part view.",
      press_pull_invalid_distance: "Enter a finite non-zero distance with magnitude at least 0.000001 mm.",
      press_pull_no_face_hit: "No face was hit. Click the visible face, not an edge or sketch entity.",
      press_pull_failed: "Press/Pull failed: {reason}", press_pull_apply: "Apply Press/Pull",
      press_pull_cancel: "Cancel", status_press_pull_open: "Press/Pull is pending: select a face and enter a signed distance.",
      status_press_pull_submitting: "Applying Press/Pull…", status_press_pull_complete: "Press/Pull applied.",
      status_press_pull_failed: "Press/Pull failed.",
      status_press_pull_cancelled: "Press/Pull cancelled; the model was not changed.",
      pattern_rect: "Pat rect", circular_pattern: "Circular pattern", pattern_circ: "Pat circ",
      unfillet_recognized: "Unfillet (recognized)", unfillet: "Unfillet",
      unfillet_replay: "Unfillet (replay copy)", replay_unfillet: "Replay UF", world_xy: "World XY",
      world_xz: "World XZ", world_yz: "World YZ", offset_plane: "Offset from face / plane",
      offset: "Offset", plane_three_points: "Plane from 3 points", plane_3pt: "3-pt",
      plane_axis_point: "Plane from axis + point", plane_axispt: "Axis-pt", midplane: "Midplane", mid: "Mid",
      construction_plane: "Construction plane", plane_method: "Method", create_plane: "Create plane",
      update_plane: "Update plane", plane_input_invalid: "Enter finite values for all required coordinates and numbers.",
      construction_plane_cancel: "Cancel", plane_for_next_sketch: "Plane for next sketch",
      select_plane_for_sketch: "Use plane for next sketch", plane_rebind_face: "Rebind to selected face",
      plane_rebind_pending: "Select a face on the captured body, then update the plane.",
      plane_limitations: "Pick slots capture body-bound edges/vertices; Along Path appends curved edges in connected order on one body. Sketch paths use a source sketch ID and ordered line/spline/circle IDs. Station by arc length, fraction or nearest target (ties reject). Corners use the outgoing tangent. Angle/Two Edges require straight edges. Clear picks for typed inputs. Missing/ambiguous references reject; topology changes may require repicking.",
      world_plane_xy: "World XY plane", world_plane_xz: "World XZ plane", world_plane_yz: "World YZ plane",
      plane_offset: "Offset Plane", plane_angle: "Plane At Angle", plane_tangent: "Tangent Plane",
      plane_midplane: "Midplane", plane_perpendicular: "Perpendicular Plane",
      legacy_point_midplane: "Legacy point-bisector plane",
      plane_two_edges: "Plane Through Two Edges", plane_three_points_command: "Plane Through Three Points",
      plane_along_path: "Plane Along Path", plane_reference_mode: "Reference", plane_reference_plane: "Named plane",
      plane_reference_current: "Current plane", plane_reference_face: "Selected face",
      plane_face_placement: "Face placement", plane_face_legacy: "Planar frame (legacy)",
      plane_face_point: "Surface point and angle", plane_use_picked_point: "Use picked point",
      plane_reference_hint: "Face references use the selected face on the captured active body.",
      plane_ref: "Reference plane", plane_first_ref: "First plane", plane_second_ref: "Second plane",
      plane_axis_mode: "Axis source", plane_axis_named: "Named axis", plane_axis_endpoints: "Two endpoints",
      plane_axis_ref: "Axis", plane_axis_a: "Axis endpoint A", plane_axis_b: "Axis endpoint B",
      plane_angle_degrees: "Angle (degrees)", plane_tangent_point: "Tangent point X, Y, Z",
      plane_point_a: "Point A X, Y, Z", plane_point_b: "Point B X, Y, Z", plane_point_c: "Point C X, Y, Z",
      plane_direction_u: "In-plane line direction U", plane_direction_v: "In-plane line direction V",
      plane_placement_u: "Placement U", plane_placement_v: "Placement V",
      plane_edge_a_mode: "First line source", plane_edge_b_mode: "Second line source",
      plane_line_named_axis: "Named axis", plane_line_endpoints: "Two endpoints",
      plane_edge_a_axis: "First line axis", plane_edge_b_axis: "Second line axis",
      plane_edge_a_start: "First line start X, Y, Z", plane_edge_a_end: "First line end X, Y, Z",
      plane_edge_b_start: "Second line start X, Y, Z", plane_edge_b_end: "Second line end X, Y, Z",
      plane_path_mode: "Path source", plane_path_segment: "Line segment", plane_path_axis: "Named axis",
      plane_path_start: "Path start X, Y, Z", plane_path_end: "Path end X, Y, Z",
      plane_offset_distance: "Signed normal distance", plane_extent_mode: "Station mode", plane_extent_distance: "Absolute distance", plane_extent_fraction: "Proportion (bounded segment)",
      plane_extent_object: "To Object point", plane_distance: "Distance along path", plane_fraction: "Proportion (0–1)",
      plane_target_point: "Target point X, Y, Z", plane_edit: "Edit plane",
      world_x: "World X", world_y: "World Y", world_z: "World Z", axis_two_points: "Axis from 2 points",
      axis_2pt: "2-pt", axis_two_planes: "Axis from 2 planes", axis_2pl: "2-pl", axis_from_edge: "Axis from edge",
      edge: "Edge", origin: "Origin", point_xyz: "Point XYZ", midpoint: "Midpoint", axis_plane: "Axis ∩ plane",
      revolute_demo: "Load revolute demo", revolute_demo_short: "Revolute demo",
      slider_demo: "Load slider demo", slider_demo_short: "Slider demo", rigid_demo: "Load rigid demo",
      rigid_demo_short: "Rigid demo", cylindrical_demo: "Load cylindrical demo", cylindrical_short: "Cyl demo",
      ball_demo: "Load ball demo", ball_demo_short: "Ball demo", pin_slot_demo: "Load pin-slot demo",
      pin_slot_short: "Pin-Slot demo", planar_demo: "Load planar demo", drive_selected: "Drive selected joint",
      drive_selected_short: "Drive selected", part_properties: "Part properties · mm / kg/m³", material: "Material",
      density: "Density", apply_material: "Apply material", physical_loading: "Mass properties loading…",
      assembly_editor: "Assembly · kinematic only", component_id: "Component ID", part_name: "Part name",
      parent: "Parent", first_grounded: "First part (grounded)", joint_id: "Joint ID", joint_type: "Joint type",
      rigid: "Rigid", slider: "Slider", pin_slot: "Pin-Slot", ball: "Ball",
      joint_frame_hint: "Global joint origin (mm), axis and optional limits (degrees except Slider: mm)",
      joint_dof_summary: "{kind} · {dof} DOF", joint_frame_details: "Origin ({origin}) mm · axis ({axis})",
      joint_frame_fixed: "Fixed transform; no physical drive coordinate.",
      joint_frame_revolute: "Rotate about local Z, aligned with the joint axis.",
      joint_frame_prismatic: "Translate along local Z.",
      joint_frame_cylindrical: "Angle about local Z plus slide along local Z.",
      joint_frame_pin_slot: "RZ then PX: slide follows the pin along rotated local X; not full Fusion equivalence.",
      joint_frame_planar: "Translate along local X/Y then rotate about local Z.",
      joint_frame_spherical: "Ball RPY uses Rz(yaw)·Ry(pitch)·Rx(roll); one-axis drive preserves the other angles.",
      joint_limits_fixed: "Rigid limits do not create motion.",
      joint_limits_primary: "Limits apply only to the primary coordinate; secondary slide limits are unsupported.",
      joint_limits_range_angular: "Effective angle limits: {lower} to {upper} {unit}. Omitted bounds default to -180 and 180 deg; secondary slide limits are unsupported.",
      joint_limits_range_linear: "Effective distance limits: {lower} to {upper} {unit}. Omitted bounds default to -1,000,000 and 1,000,000 mm.",
      joint_limits_ball: "Ball limits are unsupported.",
      joint_limits_scalar: "Limits apply to this coordinate.",
      joint_current_targets: "Current targets: {values}", joint_target_value: "{coordinate}: {value}", child_transform: "Child transform (4×4, mm)",
      joint_coordinate_empty: "Select a joint to inspect its coordinates and pose.",
      set_joint_pose: "Set pose", drive_coordinate: "Drive coordinate",
      drive_unit_hint: "Drive start/end values use {coordinate}.",
      coordinate_angle: "Angle (deg)", coordinate_distance: "Distance (mm)", coordinate_slide: "Slide (mm)",
      coordinate_slide_x: "Slide X (mm)", coordinate_slide_y: "Slide Y (mm)",
      coordinate_rx: "Rx (deg)", coordinate_ry: "Ry (deg)", coordinate_rz: "Rz (deg)",
      coordinate_none: "No coordinate",
      status_joint_select: "Select a movable joint first.",
      status_joint_invalid_number: "Enter a finite number for every required coordinate.",
      status_drive_invalid_steps: "Drive steps must be an integer from 1 to 100.",
      joint_origin: "Joint origin", joint_axis: "Joint axis", origin_x: "Origin X", origin_y: "Origin Y",
      origin_z: "Origin Z", axis_x: "Axis X", axis_y: "Axis Y", axis_z: "Axis Z", lower_limit: "Lower",
      upper_limit: "Upper", joint_lower_limit: "Joint lower limit", joint_upper_limit: "Joint upper limit",
      capture_part: "Capture current part", apply_part_material: "Apply part material", select_joint: "Select joint",
      joint_to_drive: "Joint to drive", drive_start: "Drive start", drive_end: "Drive end", ball_x: "Ball X",
      ball_y: "Ball Y", ball_z: "Ball Z", drive_steps: "Drive steps", interference_samples: "Sample poses",
      check_interference: "Check sampled travel",
      interference_controls_hint: "Checks authored limits for Slider/Revolute only. Sampled poses only; collisions between samples may be missed. Face/edge contact is excluded.",
      interference_result_empty: "No sampled travel result.",
      interference_unavailable: "Sampled interference unavailable: {reason}",
      interference_too_complex: "Sampled interference exceeds the safe operation budget: {reason}",
      interference_no_pairs: "No component pairs to compare.",
      interference_clear_summary: "No volumetric interference found. Samples: {sample_count}; range: {range} {unit}; spacing: {spacing} {unit}; cutoff: {threshold} mm³. Clearance between samples is not guaranteed.",
      interference_overlap_summary: "Found {total} overlapping component-pair/sample-pose combinations. Samples: {sample_count}; joint: {joint} ({kind}); range: {range} {unit}; spacing: {spacing} {unit}; threshold: {threshold} mm³.",
      interference_pair_detail: "{left_name} [{left_id}] × {right_name} [{right_id}]: first at {first_coordinate} {unit} ({first_volume} mm³); maximum at {max_coordinate} {unit} ({max_volume} mm³), across {count} sampled poses.",
      static_interference_button: "Check current pose",
      static_interference_hint: "Checks current pose only for volumetric overlap; face/edge contact is excluded. No clearance or dynamics guarantee.",
      static_interference_result_empty: "No current-pose result.",
      static_interference_unavailable: "Current-pose interference unavailable: {reason}",
      static_interference_too_complex: "Current-pose interference exceeds the safe operation budget: {reason}",
      static_interference_no_pairs: "No component pairs to compare at the current pose. Cutoff: {threshold} mm³.",
      static_interference_clear_summary: "Current pose only: no volumetric overlap ({overlapping_pair_count} overlapping pairs of {pair_count}; cutoff {threshold} mm³). Face/edge contact is excluded; this is not a clearance or dynamics guarantee.",
      static_interference_overlap_summary: "Current pose only: {overlapping_pair_count} of {pair_count} component pairs have volumetric overlap (cutoff {threshold} mm³). Face/edge contact is excluded; this is not a clearance or dynamics guarantee.",
      static_interference_pair_detail: "{left_name} [{left_id}] × {right_name} [{right_id}]: {volume} mm³ overlap.",
      status_checking_static_interference: "Checking current-pose interference…",
      status_static_interference_complete: "Current-pose interference check complete",
      status_static_interference_failed: "Current-pose interference check failed",
      clear_assembly: "Clear assembly (keep part)",
      no_assembly: "No assembly. Capture a modeled part to ground it as the assembly root.",
      kinematic_hint: "Joint-drive kinematics only; no contact, collision response, gravity or FEA.",
      timeline: "Timeline", undo: "Undo", redo: "Redo", replay: "Replay", reset: "Reset", nothing_picked: "Nothing picked",
      parameters: "Parameters", user_parameters: "User and text parameters", model_parameters: "Model parameters",
      configurations: "Configurations", configuration_active: "Active configuration", configuration_default: "Default",
      configuration_id: "Configuration ID", configuration_add: "Add Configuration",
      configuration_columns: "Configuration parameter columns", configuration_column_target: "Parameter column",
      configuration_user_columns: "User parameters", configuration_feature_columns: "Feature parameters",
      configuration_feature_option: "{node} · {field}", configuration_column_apply: "Apply column",
      configuration_column_cell: "Expression for {id}",
      configuration_column_feature_hint: "Leave a feature cell blank to inherit the default expression.",
      parameter_error_configuration_column: "Choose a valid parameter column, matching unit, and configuration values.",
      parameter_error_configuration_feature_override: "Edit this feature value in the configuration columns table.",
      configuration_hint: "Add saves a copy of the parameter inputs below without changing the active configuration. Switch to Default to edit the inputs.",
      parameter_error_configuration_id: "Use 1–64 ASCII letters, digits, underscores, or hyphens for the configuration ID.",
      parameter_error_configuration_duplicate: "Duplicate configuration ID: {id}.",
      parameter_error_configuration_missing: "Unknown configuration ID: {id}.",
      parameter_error_configuration_limit: "A document supports at most 32 configurations.",
      parameter_error_configuration_read_only: "Switch to Default to edit the document parameter table.",
      parameter_name: "Name", parameter_type: "Type", parameter_unit: "Unit", parameter_expression: "Expression or text",
      parameter_value: "Value", parameter_number: "Number", parameter_text: "Text", parameter_unitless: "Unitless",
      parameter_add: "Add parameter", parameter_remove: "Remove", parameter_apply: "Apply", compute_all: "Compute All",
      parameter_import: "Import CSV", parameter_export: "Export CSV", sketch_text: "Sketch text",
      sketch_text_hint: "Use ${NAME} to insert a text parameter. Labels do not change the profile.",
      sketch_text_add: "Add label", sketch_text_u: "U (mm)", sketch_text_v: "V (mm)",
      parameter_error_replay: "{detail}",
      parameter_error_rows: "Provide at most 128 parameter rows, each with a name, type, unit, and expression.",
      parameter_error_name: "Use an ASCII identifier for the parameter name.",
      parameter_error_duplicate: "Duplicate parameter: {name}.",
      parameter_error_units: "Parameter {name} has incompatible units; expected {unit}.",
      parameter_error_text: "Text parameters must contain at most 1024 characters and have no unit.",
      parameter_error_numeric: "Enter a numeric expression in mm, deg, or unitless.",
      parameter_error_expression_length: "Parameter expressions must contain at most 256 characters.",
      parameter_error_type: "Invalid parameter type: {kind}.",
      parameter_error_labels: "Provide at most 100 sketch labels, each with a template and two coordinates.",
      parameter_error_text_missing: "Undefined text parameter: {name}.",
      parameter_error_label_length: "Sketch text templates can contain at most 1024 characters.",
      parameter_error_resolved_length: "Resolved sketch text exceeds 8192 characters.",
      parameter_error_model: "Unknown model parameter: {field}.",
      parameter_error_model_integer: "Model parameter {field} must be an integer.",
      parameter_error_csv: "Use a UTF-8 CSV of at most 512 KiB with the columns name,type,unit,expression.",
      parameter_error_csv_conflict: "Incompatible type or unit for parameter {name}.",
      parameter_error_missing: "Undefined numeric parameter: {name}.",
      parameter_error_cycle: "Parameter cycle: {path}.",
      parameter_error_expression: "Invalid numeric expression. Use numbers, parameter names, and supported arithmetic operators.",
      parameter_error_expression_range: "The expression must evaluate to a finite real number within ±1e12.",
      parameter_error_expression_complex: "The expression or parameter reference chain is too complex.",
      parameter_error_division: "Division by zero in the expression.",
      parameter_error_exponent: "Invalid exponentiation; exponent magnitude must be at most 12.",
      parameter_error_positive: "{kind} must be positive.",
      parameter_error_model_edits: "Provide a list of model parameter edits with one edit per feature and field.",
      face_edge_disabled: "Face/edge picking is disabled for assemblies to avoid mismapped topology IDs",
      picked: "Picked {kind} {id}", plane_summary: "Plane {plane} · axis {axis} · point {point}",
      sketch_summary: " · sketch {status} · DOF={dof} · max residual={residual}", joint_target: "{joint} {id}={target}",
      joint_option: "{kind} · {id}",
      volume: "volume", faces: "faces", manifold: "manifold", not_manifold: "not manifold",
      status_summary: "{operation} · Volume {volume} mm³ · {faces} faces · {topology} · {backend}{details}",
      status_sketch_diagnosis: " · {diagnosis}", status_running_op: "Running {operation} via safe.py…",
      status_replaying: "Replaying from root via safe.py…", status_saved: "Document downloaded as .cadworkbench.json",
      status_document_saved: "Local backup saved; download started: {name} · {features} features · SHA-256 {checksum}",
      status_document_opened: "Opened {name} · {features} features · SHA-256 {checksum}",
      status_document_recovered: "Recovered {name} · {features} features · SHA-256 {checksum}",
      status_opened: "Opened {name}", status_select_joint: "Select a joint before driving",
      status_running_assembly: "Running {action} via Pinocchio FK…",
      status_checking_interference: "Checking sampled joint travel…",
      status_interference_complete: "Sampled joint travel check complete.",
      status_interference_failed: "Sampled joint travel check failed.",
      status_sketch_line: "Sketch line: click two points on the work plane",
      status_sketch_circle: "Sketch circle: click center, then a rim point",
      status_open_spline: "Open spline: click four control points on the work plane",
      status_spline_added: "Closed spline added on the work plane",
      status_projected: "Projected body edges onto the sketch plane",
      status_pick_two: "Pick two sketch entities, then {constraint}",
      status_pick_one: "Pick a sketch point, line, circle, or spline, then {constraint}", status_sketch_pick: "Sketch pick {entities}",
      status_sketch_rejected: "Sketch change rejected · related constraint IDs: {ids}",
      status_error: "Error: {message}", status_replay_failed: "Replay failed",
      title_document: "{name} — {part}", operation_raw: "{value}", face: "face", edge_kind: "edge",
      part_mass: "Mass: {mass} kg", volume_mm3: "Volume: {volume} mm³",
      geometric_centroid: "Geometric centroid: ({center}) mm", unavailable: "Unavailable: {reason}",
      unsupported_measurement: "accurate B-Rep measurement is unsupported", exact_component_unsupported: "exact component measurement is unsupported",
      total_mass: "Total mass: {mass} kg", additive_volume: "Additive volume: {volume} mm³",
      weighted_com: "Mass-weighted COM: ({center}) mm",
      additive_overlap_note: "Component volumes are additive; overlaps are not subtracted.",
      component_mass_com: "Mass: {mass} kg · World COM: ({center}) mm",
      component_unavailable: "Mass/COM unavailable: {reason}", grounded: "grounded",
      material_density_label: "{id} material name", component_density_label: "{id} density kg/m³",
      timeline_query: "{kind} near ({near})", timeline_replay: "Replay", timeline_edit: "Edit {parameter}",
      help_heading: "Help", assistant_heading: "Assistant",
      timeline_note: "Sketch is a replay node. Edit a parameter and replay from the root. Selection is a geometric query, not a pointer. Click a face or edge to pick. Fillet / axis-from-edge use a picked edge; cut / offset / Press/Pull use a picked face. Sketches and extrude/revolve can reference the current work plane or axis. Under-constrained sketch points can drag; over-constrained sketches diagnose.",
      document_name: "Document name", component_density: "Density kg/m³", revolute: "Revolute",
      cylindrical: "Cylindrical", planar: "Planar", status_loading: "Loading…", ball_drive_axis: "Ball drive axis",
      part_mass_readout: "Mass: {mass} kg\nVolume: {volume} mm³\nGeometric centroid: ({centroid}) mm\n{material} · {density} kg/m³",
      approximate_mass_unavailable: "Approximate geometry — exact mass properties unavailable: {reason}",
      exact_inertia_readout: "Exact native OCCT · centroidal inertia (kg·mm²):\n{inertia}",
      model_mass_readout: "All live bodies · exact OCCT (additive, no overlap subtraction)\nVolume: {volume} mm³ · Mass: {mass} kg\nCentroid: ({centroid}) mm",
      assembly_mass_readout: "Total mass: {mass} kg\nAdditive volume: {volume} mm³\nMass-weighted COM: ({centroid}) mm\nComponent volumes are additive; overlaps are not subtracted.",
      component_material_name: "{id} material name", component_title: "{id} · {name}",
      component_title_grounded: "{id} · {name} · grounded",
      parameter_dx: "ΔX (mm)", parameter_dy: "ΔY (mm)", parameter_dz: "ΔZ (mm)",
      parameter_height: "Height (mm)", parameter_width: "Width (mm)", parameter_depth: "Depth (mm)",
      parameter_radius: "Radius (mm)", parameter_angle: "Angle (deg)", parameter_distance: "Distance (mm)",
      parameter_thickness: "Thickness (mm)", parameter_count: "Count", parameter_pitch: "Pitch (mm)",
      parameter_offset: "Offset (mm)", parameter_origin: "Origin (mm)", parameter_axis: "Axis",
      parameter_rotation: "Rotation (deg)", parameter_segments: "Segments", parameter_scale: "Scale",
      parameter_length: "Length (mm)", sketch_solved: "Solved", sketch_underconstrained: "Under-constrained",
      parameter_outer: "Outer radius (mm)", parameter_diameter: "Diameter (mm)",
      parameter_count_u: "Count U", parameter_count_v: "Count V", parameter_spacing_u: "Spacing U (mm)",
      parameter_spacing_v: "Spacing V (mm)",
      sketch_overconstrained: "Over-constrained", sketch_failed: "Failed",
      sketch_constraints: "Sketch constraints and dimensions", sketch_selection_hint: "Pick entities in the viewport or enter IDs (comma-separated) for unambiguous selection.",
      sketch_entity_ids: "Available entity IDs", sketch_no_entities: "No sketch geometry",
      sketch_entity_point: "Point", sketch_entity_line: "Line", sketch_entity_circle: "Circle", sketch_entity_spline: "Spline",
      sketch_entities: "Entity IDs", sketch_ids_placeholder: "p1, l1, k1", sketch_constraint_id: "Constraint ID (edit)",
      sketch_other_endpoint: "Target line / spline endpoint", sketch_constraint_kind: "Constraint / dimension",
      sketch_value: "Value / expression", sketch_axis_line: "Symmetry axis line ID", sketch_tangent_mode: "Circle tangency",
      sketch_line_side: "Line side", automatic: "Nearest side", left: "Left", right: "Right",
      sketch_endpoint: "Spline endpoint", sketch_apply: "Apply / edit constraint", sketch_fix_origin: "Fix point at origin",
      sketch_new: "New / cancel edit",
      sketch_unfix: "Unfix selected", sketch_parameter_name: "Parameter name", sketch_parameter_expression: "Parameter expression",
      sketch_set_parameter: "Add / update parameter", sketch_delete_parameter: "Delete parameter", open_spline: "Open spline",
      open_spline_short: "Open spline", equal: "Equal", fix: "Fix", midpoint_constraint: "Midpoint", concentric: "Concentric",
      collinear: "Collinear", symmetry: "Symmetry", curvature: "Curvature (G2)", horizontal_distance: "Horizontal distance",
      vertical_distance: "Vertical distance", diameter: "Diameter", angle_dimension: "Directed angle (deg)",
      external: "External", internal: "Internal", start: "Start", end: "End", edit: "Edit", delete: "Delete",
      sketch_list_empty: "No constraints or parameters yet.",
      sketch_status_summary: "{status} · DOF {dof} · residual {residual}",
      sketch_conflict_ids: "Conflicts: {ids}", sketch_redundancy_ids: "Redundant: {ids}",
    },
    "zh-TW": {
      language_label: "Language / 語言", part_tab: "零件 1", meta: "mm · 透過 safe.py 建立實體",
      save_document: "儲存並下載", open_document: "開啟",
      recover_document: "復原最近儲存",
      document_backup_scope: "此裝置只保留最近一次明確儲存的備份；開啟文件不會覆寫它。",
      open_step: "開啟 STEP", export_step: "匯出 STEP", export_step_scope: "匯出範圍",
      export_step_active: "作用中實體", export_step_all: "所有模型實體",
      step_limitations_label: "STEP 限制",
      import_step: "匯入的 STEP 實體",
      step_limitations: "STEP 僅保留幾何：位置會展平至世界座標；來源組立結構與姿態、名稱、顏色、中繼資料及設計歷史均不會保留。每個封閉實體會成為獨立的固定形狀歷史節點。匯出僅包含模型實體，不包含組立元件或姿態。",
      step_replace_confirm: "開啟此 STEP 檔會取代整份目前文件，包含實體、元件、組立與復原／重做歷史。尚未儲存的變更將會遺失；最近一次儲存的備份不會變更。是否繼續？",
      step_error_invalid: "無法將 STEP 讀取為有效的封閉實體，或檔案含有不支援的獨立幾何。現有文件與儲存備份均未變更。",
      step_error_too_large: "STEP 超過 8 MiB 上傳限制或 5 MiB 內嵌 BRep 限制。現有文件與儲存備份均未變更。",
      step_error_export: "STEP 匯出至少需要一個有效的原生 OCCT 實體。不會將非原生形狀轉為網格；也不會匯出組立元件或姿態。",
      step_error_scope: "請選擇「作用中實體」或「所有模型實體」作為 STEP 匯出範圍。",
      status_step_opened: "已開啟 STEP；整份文件已替換為 {bodies} 個匯入實體。",
      status_step_exported: "已匯出 STEP：{scope}。組立元件與姿態未包含。",
      document_backup_available: "最近儲存的備份：{name} · {features} 個特徵 · SHA-256 {checksum}",
      document_backup_none: "此裝置沒有可用的最近儲存備份。",
      document_status_saved: "本機備份已儲存（v2）：{name} · {features} 個特徵 · SHA-256 {checksum}",
      document_status_migrated: "已從 v1 遷移至 v2：{name} · {features} 個特徵 · SHA-256 {checksum}",
      document_status_verified: "已驗證 v2：{name} · {features} 個特徵 · SHA-256 {checksum}",
      document_status_recovered: "已復原儲存的備份：{name} · {features} 個特徵 · SHA-256 {checksum}",
      document_status_recovered_migrated: "已復原並將 v1 遷移至 v2：{name} · {features} 個特徵 · SHA-256 {checksum}",
      document_status_modified: "文件已修改；請儲存以更新校驗碼與本機備份。",
      document_error_invalid_json: "文件已截斷、格式錯誤或含不支援欄位。現有文件與備份均未變更。",
      document_error_integrity: "文件完整性驗證失敗。現有文件與備份均未變更。",
      document_error_version: "不支援此文件版本。現有文件與備份均未變更。",
      document_error_too_large: "文件超過 16 MiB 限制。現有文件與備份均未變更。",
      document_error_backup_missing: "沒有可復原的儲存備份。",
      document_error_backup_corrupt: "儲存備份已損毀，未進行復原。",
      document_error_backup_write: "無法寫入儲存備份；先前的備份已保留。",
      sketch_group: "草圖", create_group: "建立", modify_group: "修改", planes_group: "基準面",
      axes_group: "軸線", points_group: "點", joints_group: "接頭",
      new_sketch: "新增草圖", sketch: "草圖", line: "直線", circle: "圓", closed_spline: "閉合樣條曲線",
      spline: "樣條曲線", project_body: "投影實體邊線", project: "投影", coincident: "重合", coinc_short: "重合",
      horizontal: "水平", horizontal_short: "水平", vertical: "垂直", vertical_short: "垂直", parallel: "平行", perpendicular: "垂直相交",
      parallel_short: "平行", tangent: "相切", tangent_short: "相切", linear_dimension: "線性尺寸",
      dimension_short: "尺寸", radial_dimension: "半徑尺寸", radius_short: "半徑", extrude_sketch: "草圖拉伸",
      sketch_extrude_short: "草圖拉伸", revolve_sketch: "草圖旋轉", sketch_revolve_short: "草圖旋轉",
      box: "方塊", extrude: "拉伸", revolve: "旋轉", sweep: "掃掠", loft: "放樣", contour_extrude: "輪廓拉伸",
      contour: "輪廓", boolean: "布林運算", legacy_boolean: "舊版範例布林運算", mirror: "鏡射", fillet: "圓角", chamfer: "倒角", shell: "抽殼",
      cylinder: "圓柱體", combine: "組合", combine_join: "合併", combine_cut: "切割", combine_intersect: "相交",
      pattern_path: "路徑陣列", pattern_path_short: "路徑陣列",
      path_source: "路徑來源", path_segment: "直線段", path_edge: "實體邊線", path_sketch: "草圖曲線",
      path_capture_hint: "點選任一實體的邊線；目前的來源實體將保持不變。",
      sketch_mirror: "草圖鏡射", sketch_pattern_rect: "草圖矩形陣列", sketch_pattern_circ: "草圖環形陣列",
      sketch_pattern_edit: "編輯既有陣列（留白為新增）", sketch_pattern_axis: "軸線 ID（留白則使用下方固定 UV 軸）",
      sketch_pattern_axis_start: "軸線起點 U / V", sketch_pattern_axis_end: "軸線終點 U / V",
      sketch_pattern_count: "U／環形數量（含來源）", sketch_pattern_suppressed: "抑制複本索引（以逗號分隔）",
      sketch_pattern_dir_u: "U 方向（U / V）", sketch_pattern_dir_v: "V 方向（U / V）", sketch_pattern_center: "中心 U / V",
      sketch_pattern_hint: "保留來源。鏡射會加入求解器對稱關係；可在此編輯已儲存陣列，並重建下游輪廓特徵。",
      sketch_pattern_invalid: "請選擇草圖圖元、非零鏡射軸、1–100 的整數數量、有限間距與方向，以及不含來源的有效抑制索引。",
      pattern_transform: "陣列轉換",
      sketch_pattern_count_v: "V 數量", sketch_pattern_angle: "角度範圍（度）",
      sketch_pattern_spacing_u: "U 間距", sketch_pattern_spacing_v: "V 間距",
      path_body_id: "路徑實體 ID", path_edge_ref: "穩定邊線參照", path_sketch_id: "草圖 ID",
      path_curve_ref: "曲線 ID／依序排列的線段 ID", path_orientation: "方向模式",
      path_orientation_identical: "維持來源方向", path_orientation_direction: "沿路徑方向",
      path_reverse: "反向", path_fraction: "總長度比例（0–1]", path_use_edge: "擷取路徑邊線",
      sphere: "球體",
      loft_sections: "放樣截面（JSON XYZ 封閉環；null 為預設）",
      loft_sections_invalid: "請輸入有效的放樣截面 JSON。模型未變更。",
      vertex_kind: "頂點", plane_pick_slot: "選取 {slot}", plane_pick_filled: "{slot}：已選 #{id}（重新選取）",
      plane_pick_prompt: "請為 {slot} 選取模型{kind}。參考會固定作用中實體；可在選取之間切換實體。",
      plane_pick_straight_only: "此參考需要直線邊。目前此處不支援曲線邊。",
      plane_clear_picks: "清除選取參考／使用輸入值",
      plane_path_edges: "已選邊線鏈", plane_path_sketch: "草圖路徑",
      plane_path_entities: "依序輸入圖元 ID（逗號分隔）",
      plane_path_pick_invalid: "請依連接順序選取同一實體上不重複的邊；清除選取可重新開始。",
      plane_path_picked: "路徑：已選 #{id}（{count} 條邊，可繼續選取）",
      bodies_panel_title: "實體列表", body_list_hint: "點選實體可將其設為後續建模操作的作用中實體。",
      body_list_empty: "沒有實體", body_entry: "{shape} · {id} · {volume} mm³",
      combine_body_label: "{shape} · {id}",
      body_entry_active: "作用中 · {shape} · {id} · {volume} mm³", active_body_physical_scope: "質量屬性與單一實體匯出僅適用於作用中實體；請儲存文件以保留所有實體。",
      create_independent_body: "建立獨立實體", body_shape: "形狀", body_origin_hint: "原點偏移（mm）：X、Y、Z",
      create_body: "建立實體", combine_target: "目標實體", combine_operation: "操作", combine_tools: "工具實體",
      combine_keep_tools: "保留工具", combine_selected: "組合所選實體",
      composite_body_hint: "不相連但體積為正的結果會保留為單一複合實體；片段無法分別編輯。",
      assembly_body_scope: "組立元件維持獨立，不會作為組合運算的操作物件。",
      body_parameters_invalid: "請輸入有限座標與正值尺寸。",
      combine_invalid_selection: "請選取一個目標及至少一個不同的工具實體。",
      solid_pattern_panel_title: "陣列與鏡射", solid_pattern_scope: "陣列會複製作用中的整個實體，不會複製個別特徵或面。",
      feature_pattern: "孔洞特徵陣列", feature_pattern_seed: "來源孔洞",
      construction_pattern: "建構幾何陣列", construction_seed_kind: "來源類型",
      construction_seed_ref: "來源建構幾何", construction_plane: "平面", construction_axis: "軸線", construction_point: "點",
      construction_pattern_scope: "僅平移建構平面、軸線或點。數量包含來源；不會建立草圖曲線或實體，也不需要作用中的實體。",
      construction_auto_direction: "使用來源法線／軸線方向（點：+X）",
      construction_pattern_missing_seed: "請選擇既有的建構平面、軸線或點。",
      feature_pattern_scope: "在同一實體重播終止於平面的「至物件」孔洞。數量包含來源孔洞；不支援最佳化模式。",
      feature_pattern_spacing: "間距（mm）", feature_pattern_direction: "站點方向",
      parameter_direction: "方向",
      feature_pattern_compute: "計算模式", compute_adjust: "調整各孔深度", compute_identical: "沿用來源深度",
      feature_pattern_missing_seed: "請選取作用中實體上較早的「至物件」孔洞；可先在時間軸編輯孔洞範圍。",
      feature_pattern_invalid_compute: "請選擇調整或相同模式；不支援最佳化模式。",
      hole_extent: "孔洞範圍", hole_distance: "距離", hole_to_object: "至物件（平面）",
      hole_target_point: "目標平面點", hole_target_normal: "目標平面法線",
      solid_pattern_count_hint: "陣列數量包含保持原位的來源實體，總實例最多為 100 個。",
      solid_pattern_active_body: "作用中實體：{body}", solid_pattern_no_active_body: "沒有作用中實體",
      solid_pattern_assembly_unsupported: "顯示組立時無法使用陣列與鏡射。",
      solid_pattern_result_mode: "結果模式", result_separate: "分離實體", result_fused: "融合複合體",
      solid_pattern_mode_hint: "預設為分離實體；融合模式保留舊版陣列行為。",
      solid_pattern_apply: "套用", solid_pattern_cancel: "取消", pattern_direction_u: "U 方向",
      pattern_direction_v: "V 方向", pattern_axis_origin: "軸線原點",
      pattern_axis_direction: "軸線方向", pattern_path_start: "路徑起點",
      pattern_path_end: "路徑終點",
      pattern_path_seed_hint: "數量包含位於所選路徑起點且不移動的來源。複本以等弧長分布並保留初始偏移；反向會從另一端開始。支援草圖圓、依序線段及取樣樣條線。",
      mirror_plane_point: "平面點", mirror_plane_normal: "平面法線",
      mirror_keep_original: "保留原始實體", mirror_result_hint: "取消保留原始實體時僅保留鏡射結果；勾選時可選擇分離實體或融合結果。",
      solid_pattern_invalid_number: "請輸入有限的數值。", solid_pattern_invalid_count: "數量須為 1 至 100 的整數，總實例不得超過 100。",
      solid_pattern_invalid_spacing: "請輸入有限的間距數值。", solid_pattern_invalid_angle: "請輸入 -360 至 360 度之間的非零角度。",
      solid_pattern_invalid_direction: "使用中的方向或平面法線不得為零。",
      solid_pattern_invalid_path: "請選擇有效路徑參照或有限且不同的直線端點、支援的方向模式，以及 (0, 1] 範圍內的長度比例。",
      solid_pattern_no_body: "套用此操作前請先選取作用中的實體。",
      planar_cut: "平面切割", cut: "切割", move: "移動", press_pull: "按壓／拉動", hole: "孔洞",
      thread: "螺紋", hole_panel_title: "孔洞", thread_panel_title: "螺紋",
      feature_pick_planar: "請選取平面並點擊實際位置。", feature_pick_cylinder: "請選取攻牙底孔或公稱大徑的外圓柱面（M6：6 mm）。實體螺紋切除螺旋槽；外觀螺紋不改變幾何。",
      feature_selected_face: "已選取作用中實體的面 {id}。", feature_wrong_face: "此操作需要 {surface} 面。",
      thread_requires_cylindrical_face: "螺紋需要圓柱面。",
      feature_no_face: "請點擊作用中實體上的面以繼續。", feature_assembly_unsupported: "顯示組立時無法使用孔洞與螺紋。",
      feature_no_face_hit: "找不到有效面點；請在作用中實體上選取有限座標點。",
      feature_apply: "套用", feature_cancel: "取消", feature_failed: "特徵失敗：{reason}",
      feature_invalid_typed_edit: "請輸入有限數值與有效的型別選項。",
      thread_repeat_unavailable: "重複螺紋需要先有成功的螺紋特徵。",
      status_hole_open: "孔洞待套用：選取平面並編輯參數。", status_thread_open: "螺紋待套用：選取圓柱面並編輯參數。",
      status_hole_cancelled: "已取消孔洞；模型未變更。", status_thread_cancelled: "已取消螺紋；模型未變更。",
      status_hole_complete: "已建立孔洞。", status_thread_complete: "已建立螺紋。",
      hole_diameter: "直徑（mm）", hole_depth: "深度（mm）", hole_offset_u: "位置 U（mm）", hole_offset_v: "位置 V（mm）",
      hole_style: "樣式", hole_simple: "簡單孔", hole_counterbore: "沉頭孔", hole_countersink: "沉角孔", hole_tapped: "攻牙孔",
      hole_depth_mode: "深度模式", hole_blind: "盲孔", hole_through_all: "貫穿全部",
      hole_counterbore_diameter: "沉頭直徑（mm）", hole_counterbore_depth: "沉頭深度（mm）",
      hole_countersink_diameter: "沉角直徑（mm）", hole_countersink_angle: "沉角（度）",
      thread_standard: "系列", thread_designation: "尺寸", thread_pitch: "螺距（mm）", thread_fit_class: "配合等級",
      thread_series_metric_coarse: "公制粗牙", thread_series_metric_fine: "公制細牙",
      thread_series_unc: "統一粗牙 UNC", thread_series_unf: "統一細牙 UNF",
      thread_mode: "螺紋模式", thread_cosmetic: "外觀螺紋", thread_modeled: "實體螺紋", thread_hand: "旋向",
      thread_right: "右旋", thread_left: "左旋", thread_full_length: "使用圓柱面全長",
      thread_length: "長度（mm）", thread_offset: "偏移（mm）", thread_repeat: "重複螺紋",
      thread_callout_summary: "{series} · {designation} · 螺距 {pitch} mm · {fit_class} · {hand} · {mode} · 面直徑 Ø{surface_diameter}／公稱大徑 Ø{major_diameter} mm",
      press_pull_panel_title: "按壓／拉動", press_pull_face_label: "目標面",
      press_pull_pick_face: "請在模型中選取一個面。", press_pull_selected_face: "已選取面 {id}",
      press_pull_selecting_face: "正在選取面…", press_pull_distance: "有正負號的距離（mm）",
      press_pull_hint: "輸入有正負號的 mm 距離。正值向外增長；負值向內切除。",
      press_pull_assembly_unsupported: "顯示組立時無法使用按壓／拉動。請返回零件視圖。",
      press_pull_invalid_distance: "請輸入有限且非零的距離，絕對值至少為 0.000001 mm。",
      press_pull_no_face_hit: "未選取到面。請點選可見的面，不要點邊線或草圖圖元。",
      press_pull_failed: "按壓／拉動失敗：{reason}", press_pull_apply: "套用按壓／拉動",
      press_pull_cancel: "取消", status_press_pull_open: "按壓／拉動待處理：請選取面並輸入有正負號的距離。",
      status_press_pull_submitting: "正在套用按壓／拉動…", status_press_pull_complete: "已套用按壓／拉動。",
      status_press_pull_failed: "按壓／拉動失敗。",
      status_press_pull_cancelled: "已取消按壓／拉動；模型未變更。",
      rectangular_pattern: "矩形陣列", pattern_rect: "矩形陣列", circular_pattern: "圓形陣列", pattern_circ: "圓形陣列",
      unfillet_recognized: "移除圓角（辨識）", unfillet: "移除圓角", unfillet_replay: "移除圓角（重播副本）",
      replay_unfillet: "重播移除圓角", world_xy: "世界 XY", world_xz: "世界 XZ", world_yz: "世界 YZ",
      offset_plane: "面／基準面偏移", offset: "偏移", plane_three_points: "三點建立基準面", plane_3pt: "三點",
      plane_axis_point: "軸線與點建立基準面", plane_axispt: "軸點", midplane: "中間基準面", mid: "中間",
      construction_plane: "建構基準面", plane_method: "方法", create_plane: "建立基準面",
      update_plane: "更新基準面", plane_input_invalid: "請為所有必要座標和數值輸入有限數值。",
      construction_plane_cancel: "取消", plane_for_next_sketch: "下一個草圖使用的基準面",
      select_plane_for_sketch: "將基準面設為下一個草圖使用", plane_rebind_face: "重新連結至選取的面",
      plane_rebind_pending: "請在已擷取的實體上選取面，再更新基準面。",
      plane_limitations: "選取欄位會固定邊／頂點所屬實體；沿路徑依連接順序累加同一實體的曲線邊。草圖路徑使用草圖 ID 與依序排列的線／樣條／圓 ID。可用弧長、比例或最近目標定位（等距時拒絕）；轉角使用離開線段的切向。角度／兩邊線仍需直線邊。清除選取可改用輸入值；遺失或不明確參考會拒絕，拓撲改變可能需重選。",
      world_plane_xy: "世界 XY 基準面", world_plane_xz: "世界 XZ 基準面", world_plane_yz: "世界 YZ 基準面",
      plane_offset: "偏移基準面", plane_angle: "角度基準面", plane_tangent: "切線基準面",
      plane_midplane: "中間基準面", plane_perpendicular: "垂直基準面",
      legacy_point_midplane: "舊版兩點中分基準面",
      plane_two_edges: "兩邊線基準面", plane_three_points_command: "三點基準面",
      plane_along_path: "沿路徑基準面", plane_reference_mode: "參考", plane_reference_plane: "命名基準面",
      plane_reference_current: "目前基準面", plane_reference_face: "選取的面",
      plane_face_placement: "面定位", plane_face_legacy: "平面座標框架（舊版）",
      plane_face_point: "曲面點與角度", plane_use_picked_point: "使用選取點",
      plane_reference_hint: "面參考會使用已擷取作用中實體中的選取面。",
      plane_ref: "參考基準面", plane_first_ref: "第一個基準面", plane_second_ref: "第二個基準面",
      plane_axis_mode: "軸線來源", plane_axis_named: "命名軸線", plane_axis_endpoints: "兩個端點",
      plane_axis_ref: "軸線", plane_axis_a: "軸線端點 A", plane_axis_b: "軸線端點 B",
      plane_angle_degrees: "角度（度）", plane_tangent_point: "切線點 X、Y、Z",
      plane_point_a: "點 A X、Y、Z", plane_point_b: "點 B X、Y、Z", plane_point_c: "點 C X、Y、Z",
      plane_direction_u: "平面內直線方向 U", plane_direction_v: "平面內直線方向 V",
      plane_placement_u: "放置位置 U", plane_placement_v: "放置位置 V",
      plane_edge_a_mode: "第一條直線來源", plane_edge_b_mode: "第二條直線來源",
      plane_line_named_axis: "命名軸線", plane_line_endpoints: "兩個端點",
      plane_edge_a_axis: "第一條直線軸線", plane_edge_b_axis: "第二條直線軸線",
      plane_edge_a_start: "第一條直線起點 X、Y、Z", plane_edge_a_end: "第一條直線終點 X、Y、Z",
      plane_edge_b_start: "第二條直線起點 X、Y、Z", plane_edge_b_end: "第二條直線終點 X、Y、Z",
      plane_path_mode: "路徑來源", plane_path_segment: "直線段", plane_path_axis: "命名軸線",
      plane_path_start: "路徑起點 X、Y、Z", plane_path_end: "路徑終點 X、Y、Z",
      plane_offset_distance: "沿法線的正負距離", plane_extent_mode: "位置模式", plane_extent_distance: "絕對距離", plane_extent_fraction: "比例（有限直線段）",
      plane_extent_object: "至物件點", plane_distance: "沿路徑距離", plane_fraction: "比例（0–1）",
      plane_target_point: "目標點 X、Y、Z", plane_edit: "編輯基準面",
      world_x: "世界 X", world_y: "世界 Y", world_z: "世界 Z", axis_two_points: "兩點建立軸線", axis_2pt: "兩點",
      axis_two_planes: "兩平面建立軸線", axis_2pl: "兩平面", axis_from_edge: "依邊線建立軸線", edge: "邊線",
      origin: "原點", point_xyz: "XYZ 點", midpoint: "中點", axis_plane: "軸線 ∩ 基準面",
      revolute_demo: "載入旋轉接頭示範", revolute_demo_short: "旋轉示範",
      slider_demo: "載入滑動接頭示範", slider_demo_short: "滑動示範", rigid_demo: "載入固定接頭示範",
      rigid_demo_short: "固定示範", cylindrical_demo: "載入圓柱接頭示範", cylindrical_short: "圓柱示範",
      ball_demo: "載入球面接頭示範", ball_demo_short: "球面示範", pin_slot_demo: "載入銷槽接頭示範",
      pin_slot_short: "銷槽示範", planar_demo: "載入平面接頭示範", drive_selected: "驅動選取的接頭",
      drive_selected_short: "驅動選取項目", part_properties: "零件屬性 · mm / kg/m³", material: "材質",
      density: "密度", apply_material: "套用材質", physical_loading: "正在載入質量屬性…",
      assembly_editor: "組立 · 僅運動學", component_id: "元件 ID", part_name: "零件名稱", parent: "父元件",
      first_grounded: "第一個零件（固定）", joint_id: "接頭 ID", joint_type: "接頭類型", rigid: "固定",
      slider: "滑動", pin_slot: "銷槽", ball: "球面", joint_frame_hint: "全域接頭原點（mm）、軸線與選用限位（角度；滑動為 mm）",
      joint_dof_summary: "{kind} · {dof} 個自由度", joint_frame_details: "原點（{origin}）mm · 軸線（{axis}）",
      joint_frame_fixed: "固定變換；沒有可驅動的物理座標。",
      joint_frame_revolute: "繞與接頭軸線對齊的局部 Z 軸旋轉。",
      joint_frame_prismatic: "沿局部 Z 軸平移。",
      joint_frame_cylindrical: "繞局部 Z 軸旋轉，並沿局部 Z 軸滑動。",
      joint_frame_pin_slot: "先 RZ 再 PX：滑動沿隨銷旋轉的局部 X 軸；不代表完整 Fusion 等價性。",
      joint_frame_planar: "沿局部 X/Y 軸平移，再繞局部 Z 軸旋轉。",
      joint_frame_spherical: "球面 RPY 使用 Rz（偏航）·Ry（俯仰）·Rx（翻滾）；單軸驅動會保留其他角度。",
      joint_limits_fixed: "固定接頭限位不會產生運動。",
      joint_limits_primary: "限位僅套用於主要座標；不支援次要滑動限位。",
      joint_limits_range_angular: "有效角度限位：{lower} 至 {upper} {unit}。未指定的限位預設為 -180 和 180 度；不支援次要滑動限位。",
      joint_limits_range_linear: "有效距離限位：{lower} 至 {upper} {unit}。未指定的限位預設為 -1,000,000 和 1,000,000 mm。",
      joint_limits_ball: "不支援球面接頭限位。",
      joint_limits_scalar: "限位套用於此座標。",
      joint_current_targets: "目前目標：{values}", joint_target_value: "{coordinate}：{value}", child_transform: "子元件變換（4×4，mm）",
      joint_coordinate_empty: "請先選取接頭以檢視座標與姿勢。",
      set_joint_pose: "設定姿勢", drive_coordinate: "驅動座標",
      drive_unit_hint: "驅動起點／終點使用{coordinate}。",
      coordinate_angle: "角度（度）", coordinate_distance: "距離（mm）", coordinate_slide: "滑動（mm）",
      coordinate_slide_x: "滑動 X（mm）", coordinate_slide_y: "滑動 Y（mm）",
      coordinate_rx: "Rx（度）", coordinate_ry: "Ry（度）", coordinate_rz: "Rz（度）",
      coordinate_none: "無座標",
      status_joint_select: "請先選取可動接頭。",
      status_joint_invalid_number: "請為每個必要座標輸入有限數值。",
      status_drive_invalid_steps: "驅動步數必須為 1 至 100 的整數。",
      joint_origin: "接頭原點", joint_axis: "接頭軸線", origin_x: "原點 X", origin_y: "原點 Y", origin_z: "原點 Z",
      axis_x: "軸線 X", axis_y: "軸線 Y", axis_z: "軸線 Z", lower_limit: "下限", upper_limit: "上限",
      joint_lower_limit: "接頭下限", joint_upper_limit: "接頭上限", capture_part: "擷取目前零件",
      apply_part_material: "套用零件材質", select_joint: "選取接頭", joint_to_drive: "要驅動的接頭",
      drive_start: "驅動起點", drive_end: "驅動終點", ball_x: "球面 X", ball_y: "球面 Y", ball_z: "球面 Z",
      drive_steps: "驅動步數", interference_samples: "取樣姿勢數", check_interference: "檢查取樣行程",
      interference_controls_hint: "僅檢查滑動／旋轉接頭的已定義限位。只檢查取樣姿勢；取樣點之間的干涉可能被漏掉。不計算面／邊接觸。",
      interference_result_empty: "尚無取樣行程結果。",
      interference_unavailable: "無法使用取樣干涉檢查：{reason}",
      interference_too_complex: "取樣干涉檢查超出安全運算量：{reason}",
      interference_no_pairs: "沒有可比較的元件配對。",
      interference_clear_summary: "未發現體積干涉。取樣數：{sample_count}；範圍：{range} {unit}；間距：{spacing} {unit}；門檻：{threshold} mm³。取樣點之間不保證無干涉。",
      interference_overlap_summary: "共發現 {total} 個元件配對／取樣姿勢干涉組合。取樣數：{sample_count}；接頭：{joint}（{kind}）；範圍：{range} {unit}；間距：{spacing} {unit}；門檻：{threshold} mm³。",
      interference_pair_detail: "{left_name} [{left_id}] × {right_name} [{right_id}]：首次於 {first_coordinate} {unit} 發現（{first_volume} mm³）；最大於 {max_coordinate} {unit}（{max_volume} mm³），共 {count} 個取樣姿勢。",
      static_interference_button: "檢查目前姿勢",
      static_interference_hint: "僅檢查目前姿勢的體積重疊；不計算面／邊接觸。這不代表保證間隙或動態分析。",
      static_interference_result_empty: "尚無目前姿勢結果。",
      static_interference_unavailable: "無法使用目前姿勢干涉檢查：{reason}",
      static_interference_too_complex: "目前姿勢干涉檢查超出安全運算量：{reason}",
      static_interference_no_pairs: "目前姿勢沒有可比較的元件配對。門檻：{threshold} mm³。",
      static_interference_clear_summary: "僅檢查目前姿勢：沒有體積重疊（{pair_count} 個配對中有 {overlapping_pair_count} 個重疊；門檻 {threshold} mm³）。不計算面／邊接觸；不保證間隙或動態結果。",
      static_interference_overlap_summary: "僅檢查目前姿勢：{pair_count} 個元件配對中有 {overlapping_pair_count} 個存在體積重疊（門檻 {threshold} mm³）。不計算面／邊接觸；不保證間隙或動態結果。",
      static_interference_pair_detail: "{left_name} [{left_id}] × {right_name} [{right_id}]：重疊 {volume} mm³。",
      status_checking_static_interference: "正在檢查目前姿勢的干涉…",
      status_static_interference_complete: "目前姿勢干涉檢查完成",
      status_static_interference_failed: "目前姿勢干涉檢查失敗",
      clear_assembly: "清除組立（保留零件）",
      no_assembly: "尚無組立。擷取建模零件以將其設為固定的組立根元件。",
      kinematic_hint: "僅提供接頭驅動運動學；不含接觸、碰撞回應、重力或有限元素分析。",
      timeline: "時間軸", undo: "復原", redo: "重做", replay: "重播", reset: "重設", nothing_picked: "尚未選取",
      parameters: "參數", user_parameters: "使用者與文字參數", model_parameters: "模型參數",
      configurations: "組態", configuration_active: "作用中的組態", configuration_default: "預設",
      configuration_id: "組態 ID", configuration_add: "新增組態",
      configuration_columns: "組態參數欄", configuration_column_target: "參數欄",
      configuration_user_columns: "使用者參數", configuration_feature_columns: "特徵參數",
      configuration_feature_option: "{node} · {field}", configuration_column_apply: "套用欄位",
      configuration_column_cell: "{id} 的算式",
      configuration_column_feature_hint: "將特徵欄位留空即可沿用預設算式。",
      parameter_error_configuration_column: "請選擇有效的參數欄，並提供相符的單位與組態值。",
      parameter_error_configuration_feature_override: "請在組態參數欄表格中編輯此特徵值。",
      configuration_hint: "新增時會複製下方輸入的參數，不會變更作用中的組態。切換至預設即可編輯輸入。",
      parameter_error_configuration_id: "組態 ID 須包含 1–64 個 ASCII 英文字母、數字、底線或連字號。",
      parameter_error_configuration_duplicate: "組態 ID 重複：{id}。",
      parameter_error_configuration_missing: "找不到組態 ID：{id}。",
      parameter_error_configuration_limit: "每份文件最多支援 32 個組態。",
      parameter_error_configuration_read_only: "切換至預設即可編輯文件參數表。",
      parameter_name: "名稱", parameter_type: "類型", parameter_unit: "單位", parameter_expression: "算式或文字",
      parameter_value: "數值", parameter_number: "數值", parameter_text: "文字", parameter_unitless: "無單位",
      parameter_add: "新增參數", parameter_remove: "移除", parameter_apply: "套用", compute_all: "全部計算",
      parameter_import: "匯入 CSV", parameter_export: "匯出 CSV", sketch_text: "草圖文字",
      sketch_text_hint: "使用 ${NAME} 插入文字參數。標籤不會改變輪廓。",
      sketch_text_add: "新增標籤", sketch_text_u: "U（毫米）", sketch_text_v: "V（毫米）",
      parameter_error_replay: "無法重新計算模型，原有參數與幾何已保留。請檢查參數值及其相依特徵。",
      parameter_error_rows: "最多可提供 128 筆參數，每筆需含名稱、類型、單位及算式。",
      parameter_error_name: "參數名稱須使用 ASCII 識別字。",
      parameter_error_duplicate: "參數名稱重複：{name}。",
      parameter_error_units: "參數 {name} 的單位不相容；預期為 {unit}。",
      parameter_error_text: "文字參數最多可含 1024 個字元，且不得指定單位。",
      parameter_error_numeric: "請輸入單位為 mm、deg 或無單位的數值算式。",
      parameter_error_expression_length: "參數算式最多可含 256 個字元。",
      parameter_error_type: "參數類型無效：{kind}。",
      parameter_error_labels: "最多可提供 100 個草圖標籤，每個標籤需含範本及兩個座標。",
      parameter_error_text_missing: "未定義的文字參數：{name}。",
      parameter_error_label_length: "草圖文字範本最多可含 1024 個字元。",
      parameter_error_resolved_length: "替換參數後的草圖文字超過 8192 個字元。",
      parameter_error_model: "找不到模型參數：{field}。",
      parameter_error_model_integer: "模型參數 {field} 必須是整數。",
      parameter_error_csv: "請使用小於或等於 512 KiB 的 UTF-8 CSV，並提供 name,type,unit,expression 欄位。",
      parameter_error_csv_conflict: "參數 {name} 的類型或單位不相容。",
      parameter_error_missing: "未定義的數值參數：{name}。",
      parameter_error_cycle: "參數發生循環參照：{path}。",
      parameter_error_expression: "數值算式無效。請使用數字、參數名稱及支援的算術運算子。",
      parameter_error_expression_range: "算式的結果必須是 ±1e12 範圍內的有限實數。",
      parameter_error_expression_complex: "算式或參數參照鏈過於複雜。",
      parameter_error_division: "算式的除數不可為零。",
      parameter_error_exponent: "次方運算無效；指數絕對值不得超過 12。",
      parameter_error_positive: "{kind}必須為正值。",
      parameter_error_model_edits: "請提供模型參數編輯清單；同一特徵的欄位只能編輯一次。",
      face_edge_disabled: "組立中已停用面／邊線選取，避免將錯誤的拓樸 ID 對應至建模零件",
      picked: "已選取{kind} {id}", plane_summary: "基準面 {plane} · 軸線 {axis} · 點 {point}",
      sketch_summary: " · 草圖 {status} · 自由度={dof} · 最大殘差={residual}", joint_target: "{joint} {id}={target}",
      joint_option: "{kind} · {id}",
      volume: "體積", faces: "面", manifold: "流形", not_manifold: "非流形",
      status_summary: "{operation} · 體積 {volume} mm³ · {faces} 個面 · {topology} · {backend}{details}",
      status_sketch_diagnosis: " · {diagnosis}", status_running_op: "透過 safe.py 執行 {operation}…",
      status_replaying: "透過 safe.py 從根節點重播…", status_saved: "文件已下載為 .cadworkbench.json",
      status_document_saved: "本機備份已儲存；已開始下載：{name} · {features} 個特徵 · SHA-256 {checksum}",
      status_document_opened: "已開啟 {name} · {features} 個特徵 · SHA-256 {checksum}",
      status_document_recovered: "已復原 {name} · {features} 個特徵 · SHA-256 {checksum}",
      status_opened: "已開啟 {name}", status_select_joint: "請先選取要驅動的接頭",
      status_running_assembly: "透過 Pinocchio FK 執行 {action}…",
      status_checking_interference: "正在檢查接頭取樣行程…",
      status_interference_complete: "接頭取樣行程檢查完成。",
      status_interference_failed: "接頭取樣行程檢查失敗。",
      status_sketch_line: "草圖直線：在工作平面點選兩個點",
      status_sketch_circle: "草圖圓：先點選圓心，再點選圓周上的點",
      status_open_spline: "開放樣條曲線：在工作平面點選四個控制點",
      status_spline_added: "已在工作平面新增閉合樣條曲線",
      status_projected: "已將實體邊線投影至草圖平面",
      status_pick_two: "請先選取兩個草圖圖元，再套用{constraint}",
      status_pick_one: "請先選取草圖點、直線、圓或樣條曲線，再套用{constraint}", status_sketch_pick: "草圖選取 {entities}",
      status_sketch_rejected: "草圖變更已拒絕 · 相關約束 ID：{ids}",
      status_error: "錯誤：{message}", status_replay_failed: "重播失敗",
      title_document: "{name} — {part}", operation_raw: "{value}", face: "面", edge_kind: "邊線",
      part_mass: "質量：{mass} kg", volume_mm3: "體積：{volume} mm³",
      geometric_centroid: "幾何質心：({center}) mm", unavailable: "無法使用：{reason}",
      unsupported_measurement: "不支援精確 B-Rep 測量", exact_component_unsupported: "不支援精確元件測量",
      total_mass: "總質量：{mass} kg", additive_volume: "加總體積：{volume} mm³",
      weighted_com: "質量加權質心：({center}) mm", additive_overlap_note: "元件體積直接相加；不扣除重疊部分。",
      component_mass_com: "質量：{mass} kg · 全域質心：({center}) mm",
      component_unavailable: "無法取得質量／質心：{reason}", grounded: "固定",
      material_density_label: "{id} 材質名稱", component_density_label: "{id} 密度 kg/m³",
      timeline_query: "{kind} 鄰近 ({near})", timeline_replay: "重播", timeline_edit: "編輯{parameter}",
      help_heading: "說明", assistant_heading: "助理",
      timeline_note: "草圖是可重播的時間軸節點。修改參數後請從根節點重播。選取是幾何查詢，不是指標。點選面或邊線即可選取。圓角／依邊線建立軸線會使用所選邊線；切割／偏移／按壓拉動會使用所選面。草圖與拉伸／旋轉可參照目前工作平面或軸線。欠約束草圖點可拖曳；過度約束草圖會顯示診斷資訊。",
      document_name: "文件名稱", component_density: "密度 kg/m³", revolute: "旋轉",
      cylindrical: "圓柱", planar: "平面", status_loading: "載入中…", ball_drive_axis: "球面驅動軸線",
      part_mass_readout: "質量：{mass} kg\n體積：{volume} mm³\n幾何質心：({centroid}) mm\n{material} · {density} kg/m³",
      approximate_mass_unavailable: "近似幾何 — 無法提供精確質量性質：{reason}",
      exact_inertia_readout: "精確原生 OCCT · 質心慣性張量（kg·mm²）：\n{inertia}",
      model_mass_readout: "所有實體 · 精確 OCCT（加總，不扣除重疊）\n體積：{volume} mm³ · 質量：{mass} kg\n質心：({centroid}) mm",
      assembly_mass_readout: "總質量：{mass} kg\n加總體積：{volume} mm³\n質量加權質心：({centroid}) mm\n元件體積直接相加；不扣除重疊部分。",
      component_material_name: "{id} 材質名稱", component_title: "{id} · {name}",
      component_title_grounded: "{id} · {name} · 固定",
      parameter_dx: "ΔX (mm)", parameter_dy: "ΔY (mm)", parameter_dz: "ΔZ (mm)",
      parameter_height: "高度 (mm)", parameter_width: "寬度 (mm)", parameter_depth: "深度 (mm)",
      parameter_radius: "半徑 (mm)", parameter_angle: "角度 (deg)", parameter_distance: "距離 (mm)",
      parameter_thickness: "厚度 (mm)", parameter_count: "數量", parameter_pitch: "間距 (mm)",
      parameter_offset: "偏移 (mm)", parameter_origin: "原點 (mm)", parameter_axis: "軸線",
      parameter_rotation: "旋轉 (deg)", parameter_segments: "分段數", parameter_scale: "比例",
      parameter_length: "長度 (mm)", sketch_solved: "已求解", sketch_underconstrained: "欠約束",
      parameter_outer: "外半徑 (mm)", parameter_diameter: "直徑 (mm)",
      parameter_count_u: "U 數量", parameter_count_v: "V 數量", parameter_spacing_u: "U 間距 (mm)",
      parameter_spacing_v: "V 間距 (mm)",
      sketch_overconstrained: "過度約束", sketch_failed: "失敗",
      sketch_constraints: "草圖約束與尺寸", sketch_selection_hint: "可在視埠選取圖元，或輸入 ID（以逗號分隔）以明確指定。",
      sketch_entity_ids: "可用圖元 ID", sketch_no_entities: "沒有草圖幾何",
      sketch_entity_point: "點", sketch_entity_line: "直線", sketch_entity_circle: "圓", sketch_entity_spline: "樣條曲線",
      sketch_entities: "圖元 ID", sketch_ids_placeholder: "p1, l1, k1", sketch_constraint_id: "約束 ID（編輯）",
      sketch_other_endpoint: "目標直線／樣條端點", sketch_constraint_kind: "約束／尺寸",
      sketch_value: "數值／運算式", sketch_axis_line: "對稱軸線 ID", sketch_tangent_mode: "圓相切模式",
      sketch_line_side: "直線側", automatic: "最近側", left: "左側", right: "右側",
      sketch_endpoint: "樣條端點", sketch_apply: "套用／編輯約束", sketch_fix_origin: "固定點於原點",
      sketch_new: "新增／取消編輯",
      sketch_unfix: "解除所選固定", sketch_parameter_name: "參數名稱", sketch_parameter_expression: "參數運算式",
      sketch_set_parameter: "新增／更新參數", sketch_delete_parameter: "刪除參數", open_spline: "開放樣條曲線",
      open_spline_short: "開放樣條", equal: "相等", fix: "固定", midpoint_constraint: "中點", concentric: "同心",
      collinear: "共線", symmetry: "對稱", curvature: "曲率（G2）", horizontal_distance: "水平距離",
      vertical_distance: "垂直距離", diameter: "直徑", angle_dimension: "有向角度（度）",
      external: "外切", internal: "內切", start: "起點", end: "終點", edit: "編輯", delete: "刪除",
      sketch_list_empty: "尚無約束或參數。",
      sketch_status_summary: "{status} · 自由度 {dof} · 殘差 {residual}",
      sketch_conflict_ids: "衝突：約束 ID {ids}", sketch_redundancy_ids: "冗餘：約束 ID {ids}",
    },
  });

  registerMessages("construction", {
    en: {
      axis_normal: "Axis perpendicular to face", axis_analytic: "Axis through cylinder / cone / torus",
      point_vertex: "Point at vertex", point_edges: "Point through two edges", point_planes: "Point through three planes",
      point_center: "Center of circle / sphere / torus", point_edge_plane: "Point at edge and plane", point_path: "Point along path", ucs: "User coordinate system",
      inputs: "Construction parameters (JSON). Topology indices are zero-based; plane references accept names or origin/normal objects.",
    },
    "zh-TW": {
      axis_normal: "垂直於面的軸", axis_analytic: "穿過圓柱／圓錐／環面的軸",
      point_vertex: "頂點建構點", point_edges: "兩邊交點", point_planes: "三平面交點",
      point_center: "圓／球／環面中心", point_edge_plane: "邊與平面交點", point_path: "沿路徑距離建構點", ucs: "使用者座標系統",
      inputs: "建構參數（JSON）。拓撲索引從 0 開始；平面參考可使用名稱或 origin/normal 物件。",
    },
  });

  currentLocale = initialLocale();
  applyTranslations();
})(window);
