(function (window) {
  "use strict";

  const specs = {
    project: [[], ["sources", "linked", "unlink"]],
    intersect: [[], ["sources", "linked"]],
    line: [["a", "b"]],
    circle: [["center", "rim"]],
    spline: [["points"], ["closed", "point_count"]],
    midpoint_line: [["center", "end"]],
    sketch_point: [["p"]],
    rectangle_two_point: [["a", "b"]],
    rectangle_three_point: [["a", "b", "third"]],
    rectangle_center: [["center", "corner"]],
    circle_center_diameter: [["center"], ["diameter"]],
    circle_two_point: [["a", "b"]],
    circle_three_point: [["a", "b", "c"]],
    circle_two_tangent: [[], ["radius", "tangent_sides"], ["first", "second"]],
    circle_three_tangent: [[], [], ["first", "second", "third"]],
    arc_three_point: [["start", "through", "end"]],
    arc_center_point: [["center", "start", "end_angle_point"], ["ccw"]],
    arc_tangent: [["end"], [], ["source"]],
    polygon_inscribed: [["center"], ["sides", "radius", "rotation"]],
    polygon_circumscribed: [["center"], ["sides", "apothem", "rotation"]],
    polygon_edge: [["a", "b"], ["sides"]],
    slot_center_to_center: [["a", "b"], ["width"]],
    slot_overall: [["a", "b"], ["width"]],
    slot_center_point: [["center", "end_center"], ["width"]],
    slot_arc_three_point: [["start", "through", "end"], ["width"]],
    slot_arc_center: [["center", "start", "end"], ["width", "ccw"]],
    ellipse: [["center", "major", "minor"]],
    conic: [["start", "end", "apex"], ["rho"]],
    spline_control: [["points"], ["point_count"]],
    spline_fit: [["points"], ["closed", "point_count"]],
    text_frame: [["frame"], ["text", "height"]],
    text_on_path: [[], ["text", "height"], ["path"]],
    construction_toggle: [[], [], ["ids"]],
    centerline: [["a", "b"]],
    trim: [["pick"], [], ["entity_id"]],
    extend: [[], ["endpoint"], ["entity_id"]],
    break_curve: [["at"], [], ["entity_id"]],
    fillet: [[], ["radius"], ["first", "second"]],
    chamfer_equal: [[], ["distance"], ["first", "second"]],
    chamfer_two_distance: [[], ["distance1", "distance2"], ["first", "second"]],
    chamfer_distance_angle: [[], ["distance", "angle"], ["first", "second"]],
    offset: [[], ["distance"], ["ids"]],
    move_copy: [[], ["translation", "rotation", "center_uv", "copy"], ["ids"]],
    scale: [["center"], ["factor"], ["ids"]],
    change_parameters: [[], ["parameter", "value"], ["entity_id"]],
    blend_curve: [[], ["first_endpoint", "second_endpoint"], ["first", "second"]],
    mirror: [[], [], ["ids", "axis"]],
    pattern_rectangular: [[], ["nx", "ny", "dx", "dy"], ["ids"]],
    pattern_circular: [["center"], ["count", "total_angle"], ["ids"]],
  };
  const fields = {
    sources: ["json", '[{"kind":"body"}]'], linked: ["checkbox", true], unlink: ["text", ""],
    diameter: ["number", 10, 0.001], radius: ["number", 5, 0.001],
    sides: ["number", 6, 3, 1], apothem: ["number", 5, 0.001],
    width: ["number", 3, 0.001], rho: ["number", 0.5, 0.001, 0.001, 0.999],
    height: ["number", 3, 0.001], text: ["text", "Sketch"],
    rotation: ["number", 0], angle: ["number", 45, 0.001],
    distance: ["number", 1], distance1: ["number", 1, 0.001], distance2: ["number", 1, 0.001],
    factor: ["number", 2, 0.001], count: ["number", 4, 1, 1],
    nx: ["number", 2, 1, 1], ny: ["number", 2, 1, 1],
    dx: ["number", 10], dy: ["number", 10], total_angle: ["number", 360],
    translation: ["vector", "0, 0"], center_uv: ["vector", "0, 0"],
    tangent_sides: ["vector", "1, 1"],
    copy: ["checkbox", false], ccw: ["checkbox", true], closed: ["checkbox", false],
    point_count: ["number", 4, 2, 1, 100],
    endpoint: ["select", "end", ["start", "end"]],
    first_endpoint: ["select", "end", ["start", "end"]],
    second_endpoint: ["select", "start", ["start", "end"]],
    parameter: ["select", "radius", ["radius", "major_radius", "minor_radius", "rho", "width", "apothem", "text", "height"]],
    value: ["text", "5"],
  };

  function pointCount(action, values = {}) {
    const names = specs[action][0];
    return names[0] === "points" ? Number(values.point_count || 4) : names[0] === "frame" ? 2 : names.length;
  }

  function buildCommand(action, points, values) {
    const spec = specs[action];
    if (!spec) throw new Error("Unknown sketch tool");
    const body = { action };
    const names = spec[0];
    const minimum = names[0] === "points" ? 2 : pointCount(action, values);
    if (points.length < minimum || points.some((p) => !Array.isArray(p) || p.length !== 2 || p.some((v) => !Number.isFinite(v)))) {
      throw new Error("workbench.sketch_invalid_points");
    }
    if (names[0] === "points") body.points = points;
    else if (names[0] === "frame") body.frame = points.slice(0, 2);
    else names.forEach((name, i) => { body[name] = points[i]; });
    for (const name of spec[1] || []) {
      const type = fields[name][0];
      const raw = values[name] ?? fields[name][1];
      if (type === "number") {
        const n = Number(raw);
        const [, , min, step, max] = fields[name];
        if (String(raw).trim() === "" || !Number.isFinite(n) || (min !== undefined && n < min) ||
            (max !== undefined && n > max) || (step === 1 && !Number.isInteger(n))) throw new Error("workbench.sketch_invalid_parameters");
        if (name !== "point_count") body[name] = n;
      } else if (type === "checkbox") body[name] = Boolean(raw);
      else if (type === "vector") {
        const pair = String(raw).trim().split(/[\s,]+/).map(Number);
        if (pair.length !== 2 || pair.some((v) => !Number.isFinite(v)) ||
            (name === "tangent_sides" && pair.some((v) => ![-1, 1].includes(v)))) throw new Error("workbench.sketch_invalid_parameters");
        body[name === "center_uv" ? "center" : name === "tangent_sides" ? "sides" : name] = pair;
      } else if (type === "json") {
        try { body[name] = JSON.parse(String(raw)); }
        catch (_) { throw new Error("workbench.sketch_invalid_parameters"); }
        if (!Array.isArray(body[name]) || !body[name].length) throw new Error("workbench.sketch_invalid_parameters");
      } else body[name] = String(raw);
    }
    for (const name of spec[2] || []) {
      const raw = String(values[name] || "").trim();
      if (!raw) throw new Error("workbench.sketch_missing_entities");
      body[name] = name === "ids" ? raw.split(/[\s,]+/).filter(Boolean) : raw;
    }
    if (action === "project") {
      if (body.unlink.trim()) return { action, unlink: body.unlink.trim().split(/[\s,]+/) };
      delete body.unlink;
    }
    if (action === "circle") {
      body.radius = Math.hypot(body.center[0] - body.rim[0], body.center[1] - body.rim[1]);
      delete body.rim;
    }
    if (action === "change_parameters") {
      const value = body.parameter === "text" ? body.value : Number(body.value);
      if (body.parameter !== "text" && (!body.value.trim() || !Number.isFinite(value))) throw new Error("workbench.sketch_invalid_parameters");
      body.params = { [body.parameter]: value };
      delete body.parameter;
      delete body.value;
    }
    return body;
  }

  window.SketchTools = Object.freeze({ specs, fields, pointCount, buildCommand });
})(window);
