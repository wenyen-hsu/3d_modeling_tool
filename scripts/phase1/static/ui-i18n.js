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
    const message = errorKey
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
      if (String(element.tagName || "").toUpperCase() !== "SPAN") return;
      element.textContent = t(element.getAttribute("data-i18n"), translationParams(element));
    });
    matchingElements(scope, "[data-i18n-option]").forEach((element) => {
      element.textContent = t(element.getAttribute("data-i18n-option"), translationParams(element));
    });
    [
      ["title", "data-i18n-title"],
      ["placeholder", "data-i18n-placeholder"],
      ["aria-label", "data-i18n-aria-label"],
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
      tool_line: "Line",
      hint_line: "Click start, then end.",
      tool_circle: "Center-radius circle",
      hint_circle: "Click center, then rim.",
      tool_spline: "Closed spline",
      hint_spline: "Click fit points; Apply finishes the closed spline.",
      tool_midpoint_line: "Midpoint line",
      hint_midpoint_line: "Click midpoint, then an endpoint.",
      tool_sketch_point: "Point",
      hint_sketch_point: "Click a point on the work plane.",
      tool_rectangle_two_point: "2-point rectangle",
      hint_rectangle_two_point: "Click opposite corners.",
      tool_rectangle_three_point: "3-point rectangle",
      hint_rectangle_three_point: "Click both ends of an edge, then the opposite side.",
      tool_rectangle_center: "Center rectangle",
      hint_rectangle_center: "Click center, then corner.",
      tool_circle_center_diameter: "Center-diameter circle",
      hint_circle_center_diameter: "Set diameter; click center.",
      tool_circle_two_point: "2-point circle",
      hint_circle_two_point: "Click diameter endpoints.",
      tool_circle_three_point: "3-point circle",
      hint_circle_three_point: "Click three points on the circle.",
      tool_circle_two_tangent: "2-tangent circle",
      hint_circle_two_tangent: "Select two line IDs; set radius and tangent sides (±1), then Apply.",
      tool_circle_three_tangent: "3-tangent circle",
      hint_circle_three_tangent: "Select three line IDs, then Apply.",
      tool_arc_three_point: "3-point arc",
      hint_arc_three_point: "Click start, a point on the arc, then end.",
      tool_arc_center_point: "Center-point arc",
      hint_arc_center_point: "Click center, start, then end-angle point; choose direction.",
      tool_arc_tangent: "Tangent arc",
      hint_arc_tangent: "Select a source line/arc ID; click the new endpoint.",
      tool_polygon_inscribed: "Inscribed polygon",
      hint_polygon_inscribed: "Set sides, radius and rotation (degrees); click center.",
      tool_polygon_circumscribed: "Circumscribed polygon",
      hint_polygon_circumscribed: "Set sides, apothem and rotation (degrees); click center.",
      tool_polygon_edge: "Edge polygon",
      hint_polygon_edge: "Set sides; click the two ends of an edge.",
      tool_slot_center_to_center: "Center-to-center slot",
      hint_slot_center_to_center: "Set width; click both cap centers.",
      tool_slot_overall: "Overall slot",
      hint_slot_overall: "Set width; click the two overall endpoints.",
      tool_slot_center_point: "Center-point slot",
      hint_slot_center_point: "Set width; click slot center, then an end-cap center.",
      tool_slot_arc_three_point: "3-point arc slot",
      hint_slot_arc_three_point: "Set width; click start, through, then end on the center arc.",
      tool_slot_arc_center: "Center arc slot",
      hint_slot_arc_center: "Set width; click arc center, start, then end.",
      tool_ellipse: "Ellipse",
      hint_ellipse: "Click center, major-axis endpoint, then minor-axis point.",
      tool_conic: "Conic curve",
      hint_conic: "Set 0 < rho < 1; click start, end, then tangent apex.",
      tool_spline_control: "Control-point spline",
      hint_spline_control: "Click control points; set point count or Apply to finish.",
      tool_spline_fit: "Fit-point spline",
      hint_spline_fit: "Click fit points; set point count or Apply to finish.",
      tool_text_frame: "Text in frame",
      hint_text_frame: "Set text and height; click opposite frame corners.",
      tool_text_on_path: "Text on path",
      hint_text_on_path: "Select path ID; set text and height, then Apply.",
      tool_construction_toggle: "Construction toggle",
      hint_construction_toggle: "Select entity IDs, then Apply to toggle construction.",
      tool_centerline: "Centerline",
      hint_centerline: "Click two endpoints; centerlines are construction geometry.",
      tool_trim: "Trim",
      hint_trim: "Select curve ID; click the segment to remove.",
      tool_extend: "Extend",
      hint_extend: "Select line ID and endpoint, then Apply.",
      tool_break_curve: "Break",
      hint_break_curve: "Select line/arc ID; click the split point.",
      tool_fillet: "Fillet",
      hint_fillet: "Select two lines sharing a corner; set radius, then Apply.",
      tool_chamfer_equal: "Equal-distance chamfer",
      hint_chamfer_equal: "Select two corner lines; set distance, then Apply.",
      tool_chamfer_two_distance: "2-distance chamfer",
      hint_chamfer_two_distance: "Select two corner lines; set both distances, then Apply.",
      tool_chamfer_distance_angle: "Distance-angle chamfer",
      hint_chamfer_distance_angle: "Select two corner lines; set distance and angle in degrees.",
      tool_offset: "Offset",
      hint_offset: "Select ordered chain/circle/arc IDs; set signed distance, then Apply.",
      tool_move_copy: "Move / Copy",
      hint_move_copy: "Select entity IDs; set UV translation, rotation (degrees), center and Copy.",
      tool_scale: "Scale",
      hint_scale: "Select entity IDs; set factor and click scale center.",
      tool_change_parameters: "Change parameters",
      hint_change_parameters: "Select entity ID and parameter; enter value, then Apply.",
      tool_blend_curve: "Blend curve (G2)",
      hint_blend_curve: "Select two curve IDs and their endpoints, then Apply.",
      tool_mirror: "Mirror",
      hint_mirror: "Select entity IDs and axis line ID, then Apply; last selection is the axis.",
      tool_pattern_rectangular: "Rectangular pattern",
      hint_pattern_rectangular: "Select entity IDs; set X/Y counts and spacings, then Apply.",
      tool_project: "Project",
      hint_project: 'Select body edges/faces or enter sources as JSON: [{"kind":"edge","body_id":"n1","id":0}], sketch (sketch_id + id), axis/point (id). Linked updates on replay; enter projection IDs to break links.',
      tool_intersect: "Intersect",
      hint_intersect: 'Select a body/face or enter sources as JSON: [{"kind":"body","body_id":"n1"}]. Creates its exact sketch-plane section; linked updates on replay.',
      sketch_references: "Project / Intersect ▸",
      sketch_field_sources: "Sources (JSON)",
      sketch_field_linked: "Associative link",
      sketch_field_unlink: "Break links (projection IDs; optional)",
      tool_pattern_circular: "Circular pattern",
      hint_pattern_circular: "Select entity IDs; set count and total angle (degrees), then click center.",
      sketch_create: "Create ▾",
      sketch_modify: "Modify ▾",
      sketch_lines: "Line / Point ▸",
      sketch_rectangles: "Rectangle ▸",
      sketch_circles: "Circle ▸",
      sketch_arcs: "Arc ▸",
      sketch_polygons: "Polygon ▸",
      sketch_slots: "Slot ▸",
      sketch_curves: "Curves / Spline ▸",
      sketch_text: "Text ▸",
      sketch_repeat: "Mirror / Pattern ▸",
      sketch_cut: "Trim / Extend / Break ▸",
      sketch_corners: "Fillet / Chamfer ▸",
      sketch_transform: "Transform / Parameters ▸",
      sketch_precision_points: "UV points (JSON, mm; optional keyboard entry)",
      sketch_tool_apply: "Apply tool",
      sketch_tool_clear: "Clear points",
      sketch_tool_cancel: "Select / Esc",
      sketch_tool_progress: "Points: {count} / {total} · lengths mm, angles degrees",
      sketch_invalid_points: "Pick the required UV points, or enter a JSON list of [u,v] pairs.",
      sketch_invalid_parameters: "Enter valid finite parameter values within the shown limits.",
      sketch_missing_entities: "Select or enter the required entity IDs.",
      sketch_entity_arc: "Arc",
      sketch_entity_ellipse: "Ellipse",
      sketch_entity_conic: "Conic",
      sketch_entity_text: "Text",
      sketch_field_diameter: "Diameter (mm)",
      sketch_field_radius: "Radius (mm)",
      sketch_field_sides: "Sides",
      sketch_field_apothem: "Apothem (mm)",
      sketch_field_width: "Width (mm)",
      sketch_field_rho: "Rho (0–1)",
      sketch_field_height: "Height (mm)",
      sketch_field_text: "Text",
      sketch_field_rotation: "Rotation (degrees)",
      sketch_field_angle: "Angle (degrees)",
      sketch_field_distance: "Distance (mm)",
      sketch_field_distance1: "First distance (mm)",
      sketch_field_distance2: "Second distance (mm)",
      sketch_field_factor: "Scale factor",
      sketch_field_count: "Count",
      sketch_field_nx: "X count",
      sketch_field_ny: "Y count",
      sketch_field_dx: "X spacing (mm)",
      sketch_field_dy: "Y spacing (mm)",
      sketch_field_total_angle: "Total angle (degrees)",
      sketch_field_translation: "Translation U,V (mm)",
      sketch_field_center_uv: "Center U,V (mm)",
      sketch_field_tangent_sides: "Line sides (±1, ±1)",
      sketch_field_copy: "Copy",
      sketch_field_ccw: "Counterclockwise",
      sketch_field_closed: "Closed",
      sketch_field_point_count: "Point count",
      sketch_field_endpoint: "Endpoint",
      sketch_field_first_endpoint: "First endpoint",
      sketch_field_second_endpoint: "Second endpoint",
      sketch_field_parameter: "Parameter",
      sketch_field_value: "Value / text",
      sketch_field_first: "First entity ID",
      sketch_field_second: "Second entity ID",
      sketch_field_third: "Third entity ID",
      sketch_field_source: "Source line / arc ID",
      sketch_field_path: "Path ID",
      sketch_field_ids: "Entity IDs (comma-separated)",
      sketch_field_entity_id: "Entity ID",
      sketch_field_axis: "Axis line ID",
      sketch_field_start: "Start",
      sketch_field_end: "End",
      sketch_field_major_radius: "Major radius (mm)",
      sketch_field_minor_radius: "Minor radius (mm)",
      language_label: "Language / 語言", part_tab: "Part 1", meta: "mm · solids via safe.py",
      save_document: "Save + download", open_document: "Open",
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
      fillet: "Fillet", chamfer: "Chamfer", shell: "Shell", planar_cut: "Planar cut", cut: "Cut",
      move: "Move", press_pull: "Press/Pull", hole: "Hole", rectangular_pattern: "Rectangular pattern",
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
      tool_line: "線段",
      hint_line: "點選起點，再點選終點。",
      tool_circle: "圓心半徑圓",
      hint_circle: "先選圓心，再選取圓周上的點。",
      tool_spline: "封閉樣條",
      hint_spline: "點選擬合點；套用以完成封閉樣條。",
      tool_midpoint_line: "中點線",
      hint_midpoint_line: "點選中點，再選端點。",
      tool_sketch_point: "草圖點",
      hint_sketch_point: "在工作平面點選位置。",
      tool_rectangle_two_point: "兩點矩形",
      hint_rectangle_two_point: "點選兩個對角。",
      tool_rectangle_three_point: "三點矩形",
      hint_rectangle_three_point: "點選一條邊的兩端，再選對邊位置。",
      tool_rectangle_center: "中心矩形",
      hint_rectangle_center: "點選中心，再選角點。",
      tool_circle_center_diameter: "圓心直徑圓",
      hint_circle_center_diameter: "輸入直徑，再點選圓心。",
      tool_circle_two_point: "兩點圓",
      hint_circle_two_point: "點選直徑的兩端。",
      tool_circle_three_point: "三點圓",
      hint_circle_three_point: "點選圓周上的三個點。",
      tool_circle_two_tangent: "兩切線圓",
      hint_circle_two_tangent: "選取兩條直線 ID，輸入半徑與切線側（±1），再套用。",
      tool_circle_three_tangent: "三切線圓",
      hint_circle_three_tangent: "選取三條直線 ID，再套用。",
      tool_arc_three_point: "三點弧",
      hint_arc_three_point: "點選起點、弧上點與終點。",
      tool_arc_center_point: "圓心弧",
      hint_arc_center_point: "點選圓心、起點、終止角度點，並選擇方向。",
      tool_arc_tangent: "相切弧",
      hint_arc_tangent: "選取來源線段／弧 ID，再點選新終點。",
      tool_polygon_inscribed: "內接多邊形",
      hint_polygon_inscribed: "輸入邊數、半徑、旋轉角度（度），再點選中心。",
      tool_polygon_circumscribed: "外切多邊形",
      hint_polygon_circumscribed: "輸入邊數、邊心距與旋轉角度（度），再點選中心。",
      tool_polygon_edge: "邊多邊形",
      hint_polygon_edge: "輸入邊數，再點選一條邊的兩端。",
      tool_slot_center_to_center: "兩圓心槽",
      hint_slot_center_to_center: "輸入寬度，再點選兩端圓心。",
      tool_slot_overall: "總長槽",
      hint_slot_overall: "輸入寬度，再點選總長的兩個端點。",
      tool_slot_center_point: "中心點槽",
      hint_slot_center_point: "輸入寬度，再點選槽中心及一端圓心。",
      tool_slot_arc_three_point: "三點弧槽",
      hint_slot_arc_three_point: "輸入寬度，再點選中心弧的起點、通過點與終點。",
      tool_slot_arc_center: "圓心弧槽",
      hint_slot_arc_center: "輸入寬度，再點選圓心、起點與終點。",
      tool_ellipse: "橢圓",
      hint_ellipse: "點選中心、長軸端點與短軸點。",
      tool_conic: "圓錐曲線",
      hint_conic: "輸入 0 < rho < 1，再點選起點、終點與切線交點。",
      tool_spline_control: "控制點樣條",
      hint_spline_control: "點選控制點；設定點數或套用以完成。",
      tool_spline_fit: "擬合點樣條",
      hint_spline_fit: "點選擬合點；設定點數或套用以完成。",
      tool_text_frame: "框內文字",
      hint_text_frame: "輸入文字與高度，再點選文字框的兩個對角。",
      tool_text_on_path: "路徑文字",
      hint_text_on_path: "選取路徑 ID，輸入文字與高度，再套用。",
      tool_construction_toggle: "切換建構線",
      hint_construction_toggle: "選取圖元 ID，再套用以切換建構幾何。",
      tool_centerline: "中心線",
      hint_centerline: "點選兩個端點；中心線屬於建構幾何。",
      tool_trim: "修剪",
      hint_trim: "選取曲線 ID，再點選要刪除的區段。",
      tool_extend: "延伸",
      hint_extend: "選取線段 ID 與端點，再套用。",
      tool_break_curve: "打斷",
      hint_break_curve: "選取線段／弧 ID，再點選打斷位置。",
      tool_fillet: "圓角",
      hint_fillet: "選取共用角點的兩條線，輸入半徑，再套用。",
      tool_chamfer_equal: "等距倒角",
      hint_chamfer_equal: "選取角點的兩條線，輸入距離，再套用。",
      tool_chamfer_two_distance: "兩距倒角",
      hint_chamfer_two_distance: "選取角點的兩條線，輸入兩個距離，再套用。",
      tool_chamfer_distance_angle: "距離角度倒角",
      hint_chamfer_distance_angle: "選取角點的兩條線，輸入距離與角度（度）。",
      tool_offset: "偏移",
      hint_offset: "依序選取鏈／圓／弧 ID，輸入正負距離，再套用。",
      tool_move_copy: "移動／複製",
      hint_move_copy: "選取圖元 ID，輸入 UV 位移、旋轉角度（度）、中心並選擇是否複製。",
      tool_scale: "縮放",
      hint_scale: "選取圖元 ID，輸入比例，再點選縮放中心。",
      tool_change_parameters: "變更參數",
      hint_change_parameters: "選取圖元 ID 與參數，輸入數值，再套用。",
      tool_blend_curve: "混接曲線（G2）",
      hint_blend_curve: "選取兩條曲線 ID 與各自端點，再套用。",
      tool_mirror: "鏡射",
      hint_mirror: "選取圖元 ID 與軸線 ID，再套用；最後選取者作為軸線。",
      tool_pattern_rectangular: "矩形陣列",
      hint_pattern_rectangular: "選取圖元 ID，輸入 X/Y 數量與間距，再套用。",
      tool_project: "投影",
      hint_project: '選取實體邊或面，或以 JSON 輸入來源：[{"kind":"edge","body_id":"n1","id":0}]；草圖使用 sketch_id 與 id，軸／點使用 id。連結會隨上游更新；輸入投影 ID 可解除連結。',
      tool_intersect: "相交",
      hint_intersect: '選取實體或面，或以 JSON 輸入來源：[{"kind":"body","body_id":"n1"}]。建立與草圖平面的精確交線；連結會隨上游更新。',
      sketch_references: "投影／相交 ▸",
      sketch_field_sources: "來源（JSON）",
      sketch_field_linked: "關聯連結",
      sketch_field_unlink: "解除連結（投影 ID，可留白）",
      tool_pattern_circular: "環形陣列",
      hint_pattern_circular: "選取圖元 ID，輸入數量與總角度（度），再點選中心。",
      sketch_create: "建立 ▾",
      sketch_modify: "修改 ▾",
      sketch_lines: "線段／點 ▸",
      sketch_rectangles: "矩形 ▸",
      sketch_circles: "圓 ▸",
      sketch_arcs: "弧 ▸",
      sketch_polygons: "多邊形 ▸",
      sketch_slots: "槽 ▸",
      sketch_curves: "曲線／樣條 ▸",
      sketch_text: "文字 ▸",
      sketch_repeat: "鏡射／陣列 ▸",
      sketch_cut: "修剪／延伸／打斷 ▸",
      sketch_corners: "圓角／倒角 ▸",
      sketch_transform: "轉換／參數 ▸",
      sketch_precision_points: "UV 點（JSON，mm；可選的鍵盤輸入）",
      sketch_tool_apply: "套用工具",
      sketch_tool_clear: "清除點",
      sketch_tool_cancel: "選取／Esc",
      sketch_tool_progress: "點數：{count}／{total} · 長度 mm，角度為度",
      sketch_invalid_points: "請點選所需的 UV 點，或輸入 [u,v] 陣列的 JSON 清單。",
      sketch_invalid_parameters: "請輸入指定範圍內的有效有限數值。",
      sketch_missing_entities: "請選取或輸入所需的圖元 ID。",
      sketch_entity_arc: "弧",
      sketch_entity_ellipse: "橢圓",
      sketch_entity_conic: "圓錐曲線",
      sketch_entity_text: "文字",
      sketch_field_diameter: "直徑（mm）",
      sketch_field_radius: "半徑（mm）",
      sketch_field_sides: "邊數",
      sketch_field_apothem: "邊心距（mm）",
      sketch_field_width: "寬度（mm）",
      sketch_field_rho: "Rho（0–1）",
      sketch_field_height: "高度（mm）",
      sketch_field_text: "文字",
      sketch_field_rotation: "旋轉（度）",
      sketch_field_angle: "角度（度）",
      sketch_field_distance: "距離（mm）",
      sketch_field_distance1: "第一距離（mm）",
      sketch_field_distance2: "第二距離（mm）",
      sketch_field_factor: "縮放比例",
      sketch_field_count: "數量",
      sketch_field_nx: "X 數量",
      sketch_field_ny: "Y 數量",
      sketch_field_dx: "X 間距（mm）",
      sketch_field_dy: "Y 間距（mm）",
      sketch_field_total_angle: "總角度（度）",
      sketch_field_translation: "位移 U,V（mm）",
      sketch_field_center_uv: "中心 U,V（mm）",
      sketch_field_tangent_sides: "直線側（±1, ±1）",
      sketch_field_copy: "複製",
      sketch_field_ccw: "逆時針",
      sketch_field_closed: "封閉",
      sketch_field_point_count: "點數",
      sketch_field_endpoint: "端點",
      sketch_field_first_endpoint: "第一端點",
      sketch_field_second_endpoint: "第二端點",
      sketch_field_parameter: "參數",
      sketch_field_value: "數值／文字",
      sketch_field_first: "第一圖元 ID",
      sketch_field_second: "第二圖元 ID",
      sketch_field_third: "第三圖元 ID",
      sketch_field_source: "來源線段／弧 ID",
      sketch_field_path: "路徑 ID",
      sketch_field_ids: "圖元 ID（逗號分隔）",
      sketch_field_entity_id: "圖元 ID",
      sketch_field_axis: "軸線 ID",
      sketch_field_start: "起點",
      sketch_field_end: "終點",
      sketch_field_major_radius: "長半徑（mm）",
      sketch_field_minor_radius: "短半徑（mm）",
      language_label: "Language / 語言", part_tab: "零件 1", meta: "mm · 透過 safe.py 建立實體",
      save_document: "儲存並下載", open_document: "開啟",
      recover_document: "復原最近儲存",
      document_backup_scope: "此裝置只保留最近一次明確儲存的備份；開啟文件不會覆寫它。",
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
      planar_cut: "平面切割", cut: "切割", move: "移動", press_pull: "按壓／拉動", hole: "孔洞",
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

  currentLocale = initialLocale();
  applyTranslations();
})(window);
