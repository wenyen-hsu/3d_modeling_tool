export function createState(payload = {}) {
  const kinds = (payload.kinds || []).map((entry) => ({ id: entry.id, labels: { ...entry.labels } }));
  const ids = new Set(kinds.map((entry) => entry.id));
  const enabled = payload.enabled_kinds === undefined ? [...ids] : payload.enabled_kinds;
  if (!Array.isArray(enabled) || enabled.some((id) => !ids.has(id))
      || (payload.select_through !== undefined && typeof payload.select_through !== "boolean")) {
    throw new TypeError("invalid filter state");
  }
  return { kinds, enabled_kinds: [...new Set(enabled)], select_through: payload.select_through || false };
}

export function isDefault(state) {
  return !state.select_through && state.kinds.length > 0
    && state.kinds.every(({ id }) => state.enabled_kinds.includes(id));
}

export function resolveHits(hits, state) {
  const ordered = hits.filter((hit) => hit && typeof hit.kind === "string" && typeof hit.id === "string"
    && Number.isFinite(hit.distance) && hit.distance >= 0 && typeof hit.occludes === "boolean")
    .slice().sort((a, b) => a.distance - b.distance);
  const enabled = new Set(state.enabled_kinds);
  if (state.select_through) {
    return ordered.filter((hit) => enabled.has(hit.kind)).at(-1) || null;
  }
  const barrier = ordered.find((hit) => hit.occludes);
  return ordered.find((hit) => (!barrier || hit.distance <= barrier.distance + 1e-8)
    && enabled.has(hit.kind)) || null;
}
