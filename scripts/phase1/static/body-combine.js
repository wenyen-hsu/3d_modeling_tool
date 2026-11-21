(function (root, factory) {
  "use strict";
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.BodyCombine = api;
})(typeof globalThis === "undefined" ? this : globalThis, function () {
  "use strict";

  const OPERATIONS = new Set(["union", "difference", "intersection"]);

  function finiteVector(value, name) {
    if (!Array.isArray(value) || value.length !== 3 || value.some((entry) => !Number.isFinite(entry))) {
      throw new TypeError(`${name} must contain three finite numbers`);
    }
    return value.slice();
  }

  function positiveNumber(value, name) {
    if (!Number.isFinite(value) || value <= 0) throw new TypeError(`${name} must be positive and finite`);
    return value;
  }

  function createBodyArgs(kind, origin, dimensions) {
    const args = { origin: finiteVector(origin, "origin"), new_body: true };
    if (!dimensions || typeof dimensions !== "object" || Array.isArray(dimensions)) {
      throw new TypeError("dimensions must be an object");
    }
    if (kind === "box") {
      args.length = positiveNumber(dimensions.length, "length");
      args.width = positiveNumber(dimensions.width, "width");
      args.height = positiveNumber(dimensions.height, "height");
    } else if (kind === "cylinder") {
      args.radius = positiveNumber(dimensions.radius, "radius");
      args.height = positiveNumber(dimensions.height, "height");
    } else {
      throw new TypeError("kind must be box or cylinder");
    }
    return args;
  }

  function buildCombineArgs(operation, targetBodyId, toolBodyIds, keepTools) {
    if (!OPERATIONS.has(operation)) throw new TypeError("unsupported combine operation");
    if (typeof targetBodyId !== "string" || !targetBodyId) throw new TypeError("target body is required");
    if (!Array.isArray(toolBodyIds) || toolBodyIds.length === 0) throw new TypeError("at least one tool body is required");
    if (toolBodyIds.some((id) => typeof id !== "string" || !id)) throw new TypeError("tool body ids must be strings");
    if (toolBodyIds.includes(targetBodyId) || new Set(toolBodyIds).size !== toolBodyIds.length) {
      throw new TypeError("target and tool body ids must be distinct");
    }
    if (typeof keepTools !== "boolean") throw new TypeError("keep tools must be a boolean");
    return {
      operation,
      target_body_id: targetBodyId,
      tool_body_ids: toolBodyIds.slice(),
      keep_tools: keepTools,
    };
  }

  function formatBodyLabel(shape, id, translate) {
    if (typeof translate !== "function") throw new TypeError("translate must be a function");
    return translate("workbench.combine_body_label", { shape, id });
  }

  return Object.freeze({ buildCombineArgs, createBodyArgs, formatBodyLabel });
});
