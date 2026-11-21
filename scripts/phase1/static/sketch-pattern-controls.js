export function validateSketchPattern(kind, params) {
  const fail = () => { throw new Error("workbench.sketch_pattern_invalid"); };
  const number = (n) => typeof n === "number" && Number.isFinite(n);
  const vector = (v) => Array.isArray(v) && v.length === 2 && v.every(number);
  const count = (n) => Number.isInteger(n) && n >= 1 && n <= 100;
  if (!Array.isArray(params.entities) || !params.entities.length || params.entities.some((id) => typeof id !== "string" || !id)) fail();
  if (new Set(params.entities).size !== params.entities.length) fail();
  let total = 2;
  if (kind === "mirror") {
    if (!params.axis_ref && (!vector(params.axis_start) || !vector(params.axis_end)
      || Math.hypot(...params.axis_start.map((v, i) => v - params.axis_end[i])) <= 1e-9)) fail();
  } else if (kind === "rect") {
    if (!count(params.count_u) || !count(params.count_v) || !number(params.spacing_u) || !number(params.spacing_v)) fail();
    total = params.count_u * params.count_v;
    if (total > 100 || !vector(params.dir_u) || !vector(params.dir_v)
      || (params.count_u > 1 && Math.hypot(...params.dir_u) <= 1e-9)
      || (params.count_v > 1 && Math.hypot(...params.dir_v) <= 1e-9)) fail();
  } else if (kind === "circ") {
    if (!count(params.count) || !vector(params.center) || !number(params.angle_deg) || !params.angle_deg || Math.abs(params.angle_deg) > 360) fail();
    total = params.count;
  } else fail();
  const suppressed = params.suppressed || [];
  if (!Array.isArray(suppressed) || suppressed.some((i) => !Number.isInteger(i) || i < 1 || i >= total)
    || new Set(suppressed).size !== suppressed.length) fail();
  return structuredClone(params);
}
