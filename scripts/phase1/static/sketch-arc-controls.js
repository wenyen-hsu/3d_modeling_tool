export function arcDefinition(mode, points) {
  if (!['three_point', 'center_start_end'].includes(mode) || points.length !== 3
      || points.some((p) => !Array.isArray(p) || p.length !== 2 || p.some((v) => !Number.isFinite(v)))) {
    throw new Error('workbench.modeling_reason_invalid_arc');
  }
  const [a, b, c] = points;
  let center;
  if (mode === 'center_start_end') center = [...a];
  else {
    const [bx, by, cx, cy] = [b[0]-a[0], b[1]-a[1], c[0]-a[0], c[1]-a[1]];
    const det = 2*(bx*cy-by*cx);
    if (Math.abs(det) <= 1e-9*Math.max(1, Math.hypot(bx, by)*Math.hypot(cx, cy))) throw new Error('workbench.modeling_reason_invalid_arc');
    const u = bx*bx+by*by, v = cx*cx+cy*cy;
    center = [a[0]+(cy*u-by*v)/det, a[1]+(bx*v-cx*u)/det];
  }
  const start = mode === 'three_point' ? a : b;
  const radius = Math.hypot(start[0]-center[0], start[1]-center[1]);
  if (radius <= 1e-9 || Math.hypot(c[0]-center[0], c[1]-center[1]) <= 1e-9) throw new Error('workbench.modeling_reason_invalid_arc');
  const angle = (p) => Math.atan2(p[1]-center[1], p[0]-center[0]);
  const positive = (value) => ((value % (2*Math.PI))+2*Math.PI) % (2*Math.PI);
  const begin = angle(start);
  let sweep = positive(angle(c)-begin);
  if (sweep <= 1e-9) throw new Error('workbench.modeling_reason_invalid_arc');
  if (mode === 'three_point' && positive(angle(b)-begin) > sweep) sweep -= 2*Math.PI;
  return { center, radius, samples: Array.from({ length: 49 }, (_, i) => [center[0]+radius*Math.cos(begin+sweep*i/48), center[1]+radius*Math.sin(begin+sweep*i/48)]) };
}

export function snapSketchPoint(uv, points, tolerance) {
  const nearby = Object.values(points || {}).filter((point) => Math.hypot(point[0]-uv[0], point[1]-uv[1]) <= tolerance);
  return nearby.length ? [...nearby.reduce((a, b) => Math.hypot(a[0]-uv[0], a[1]-uv[1]) <= Math.hypot(b[0]-uv[0], b[1]-uv[1]) ? a : b)] : uv;
}

export function arcPreviewPoints(mode, pending, cursor) {
  const points = [...pending, cursor];
  if (points.length === 3) {
    try { return arcDefinition(mode, points).samples; } catch { return points; }
  }
  return points;
}
