"""Strict history boundary for pure sheet-metal commands and frozen flat sources."""

from __future__ import annotations

import copy
import re

import sheet_metal as sm


CREATE_OPS = ("sm_base_flange", "sm_contour_flange")
BODY_OPS = ("sm_edge_flange", "sm_convert", "sm_fold", "sm_unfold", "sm_refold", "sm_rip", "sm_corner_relief", "sm_flat_pattern")
OPS = ("sm_rule",) + CREATE_OPS + BODY_OPS + ("sm_update_flat_pattern", "sm_delete_flat_pattern")
SCHEMAS = {
    "sm_rule": ({"rule"}, {"tables", "id"}),
    "sm_base_flange": ({"rule", "profile"}, {"new_body"}),
    "sm_contour_flange": ({"rule", "path", "width"}, {"leg_interpretation", "override", "new_body"}),
    "sm_edge_flange": ({"body_id", "edge", "angle", "height"}, {"face", "height_datum", "offsets", "override"}),
    "sm_convert": ({"body_id", "rule"}, set()),
    "sm_fold": ({"body_id", "face", "line", "angle"}, {"bend_radius", "location"}),
    "sm_unfold": ({"body_id", "bend_id"}, set()),
    "sm_refold": ({"body_id", "bend_id"}, set()),
    "sm_rip": ({"body_id", "start", "end"}, {"gap"}),
    "sm_corner_relief": ({"body_id", "bends"}, {"shape", "size"}),
    "sm_flat_pattern": ({"body_id"}, set()),
    "sm_update_flat_pattern": ({"flat_id"}, set()),
    "sm_delete_flat_pattern": ({"flat_id"}, set()),
}
FROZEN_OPS = ("sm_flat_pattern", "sm_update_flat_pattern")


def empty_state():
    return {"rules": sm.RuleSet(), "sheets": {}, "flat_patterns": {}}


def validate_params(op, params, persisted=False):
    required, optional = SCHEMAS[op]
    if persisted and op in FROZEN_OPS:
        required = required | {"snapshot", "flat_source"}
    sm.strict(params, required, optional)
    for key in ("body_id", "flat_id", "face", "bend_id"):
        if key in params and (type(params[key]) is not str or not params[key]):
            raise ValueError(f"{key} must be a non-empty string")
    if op == "sm_rule":
        tables = params.get("tables", {})
        sm.validate_tables(tables)
        # Existing tables are resolved during replay.
        if type(params["rule"]) is not dict:
            raise ValueError("rule must be an object")
        if "id" in params and params["id"] != params["rule"].get("name"):
            raise ValueError("rule id must equal its stable name")
    elif "rule" in params and (type(params["rule"]) is not str or not params["rule"]):
        raise ValueError("rule must name a registered sheet-metal rule")
    if "new_body" in params and params["new_body"] is not True:
        raise ValueError("sheet creation always creates a new body")
    if "bends" in params and (type(params["bends"]) is not list or any(type(b) is not str for b in params["bends"])):
        raise ValueError("bends must be a list of bend ids")


def require_sheet(state, body_id):
    if body_id not in state["sheets"]:
        raise ValueError("requires a sheet body")
    return state["sheets"][body_id]


def require_flat(state, flat_id):
    if flat_id not in state["flat_patterns"]:
        raise ValueError("target is not a flat pattern")
    return state["flat_patterns"][flat_id]


def prepare(op, params, state):
    validate_params(op, params)
    params = copy.deepcopy(params)
    if op in CREATE_OPS:
        params["new_body"] = True
    if op in FROZEN_OPS:
        if op == "sm_flat_pattern":
            body_id = params["body_id"]
            if any(item["source_body_id"] == body_id for item in state["flat_patterns"].values()):
                raise ValueError("only one flat pattern per body")
        else:
            flat = require_flat(state, params["flat_id"])
            revision = flat["snapshot"].get("source_revision")
            if type(revision) is not str or not re.fullmatch(r"[0-9a-f]{64}", revision):
                raise ValueError("flat pattern source model version is missing or invalid")
            body_id = flat["source_body_id"]
        source = require_sheet(state, body_id)
        params["snapshot"] = sm.flat_snapshot(source)
        params["flat_source"] = source.source_definition()
    return params


def frozen_model(params):
    definition = params["flat_source"]
    sm.strict(definition, {"rule", "thickness", "faces", "bends", "cuts", "tables", "id", "frame"}, {"corner_reliefs"})
    model = sm.SheetModel(**copy.deepcopy(definition))
    sm.validate_model(model)
    pattern = {"source_body_id": model.id, "snapshot": copy.deepcopy(params["snapshot"])}
    model.flat_patterns["validation"] = pattern
    sm.validate_model(model)
    if sm.canonical_hash(sm.flat_snapshot(model)) != sm.canonical_hash(params["snapshot"]):
        raise ValueError("flat snapshot does not match its frozen source")
    return model


def replay(op, params, node_id, state, bodies, safe):
    validate_params(op, params, persisted=True)
    p = copy.deepcopy(params)
    if op == "sm_rule":
        rules = copy.deepcopy(state["rules"])
        rules.tables.update(p.get("tables", {}))
        state["rules"] = sm.sm_rule(rules, p["rule"])
        return None
    if op in FROZEN_OPS:
        if op == "sm_flat_pattern":
            body_id, flat_id = p["body_id"], node_id
            require_sheet(state, body_id)
            if any(item["source_body_id"] == body_id for item in state["flat_patterns"].values()):
                raise ValueError("only one flat pattern per body")
        else:
            flat_id = p["flat_id"]
            body_id = require_flat(state, flat_id)["source_body_id"]
            require_sheet(state, body_id)
        frozen = frozen_model(p)
        if frozen.id != body_id:
            raise ValueError("flat snapshot source body does not match")
        state["flat_patterns"][flat_id] = {
            "id": flat_id, "source_body_id": body_id, "snapshot": p["snapshot"],
            "mesh": safe.tessellate(sm.kernel.build(frozen, flat=True)["solid"]),
        }
        return None
    if op == "sm_delete_flat_pattern":
        require_flat(state, p["flat_id"])
        del state["flat_patterns"][p["flat_id"]]
        return None
    if op in CREATE_OPS or op == "sm_convert":
        rule_name = p.pop("rule")
        if rule_name not in state["rules"].rules:
            raise ValueError(f"unknown sheet-metal rule {rule_name!r}")
        rule = state["rules"].rules[rule_name]
        tables = state["rules"].tables
        if op == "sm_convert":
            body_id = p["body_id"]
            if body_id not in bodies:
                raise ValueError("conversion references missing body")
            if body_id in state["sheets"]:
                raise ValueError("body is already sheet metal")
            model = sm.sm_convert(bodies[body_id], rule, tables=tables, body_id=body_id)
        else:
            body_id = node_id
            p.pop("new_body", None)
            if op == "sm_base_flange":
                model = sm.sm_base_flange(rule, tables=tables, body_id=body_id, **p)
            else:
                model = sm.sm_contour_flange(rule, tables=tables, body_id=body_id, **p)
    else:
        body_id = p.pop("body_id")
        model = require_sheet(state, body_id)
        if op == "sm_edge_flange":
            model = sm.sm_edge_flange(model, **p)
        elif op == "sm_fold":
            model = sm.sm_fold(model, **p)
        elif op == "sm_unfold":
            model = sm.sm_unfold(model, **p)
        elif op == "sm_refold":
            model = sm.sm_refold(model, **p)
        elif op == "sm_rip":
            model = sm.sm_rip(model, **p)
        elif op == "sm_corner_relief":
            model = sm.sm_corner_relief(model, **p)
    state["sheets"][body_id] = model
    solid = model.solid
    bodies[body_id] = safe.Solid(solid.backend, solid.raw, native_exact=solid.native_exact)
    return body_id


def payload(state):
    sheets = []
    for body_id, model in state["sheets"].items():
        built = sm.kernel.build(model)
        measurements = sm.kernel.measurements(built["solid"])
        measurements["gaps"] = built["gaps"]
        measurements["relief_cut_area"] = sum(r["cut_area"] for r in model.corner_reliefs)
        measurements["corner_clearances"] = {}
        for relief in model.corner_reliefs:
            faces = [next(b["child"] for b in model.bends if b["id"] == bid) for bid in relief["bends"]]
            for i in range(3):
                for j in range(i + 1, 3):
                    measurements["corner_clearances"][f"{faces[i]}/{faces[j]}"] = sm.kernel.distance(
                        built["pieces"][faces[i]], built["pieces"][faces[j]])
        if model.corner_reliefs:
            sm.kernel.build(model, flat=True)
            if any(b["state"] != "folded" for b in model.bends):
                folded = copy.deepcopy(model)
                for bend in folded.bends:
                    bend["state"] = "folded"
                sm.kernel.build(folded)
            measurements["folded_valid"] = True
            measurements["flat_valid"] = True
        sheets.append({"id": body_id, "thickness": model.thickness, "rule": model.rule_name,
                       "faces": len(model.faces), "face_ids": [f["id"] for f in model.faces], "revision": model.revision,
                       "corner_reliefs": copy.deepcopy(model.corner_reliefs),
                       "bends": [dict(b, R=b["inner_radius"], K=b["k_factor"], BA=b["allowance"]) for b in copy.deepcopy(model.bends)],
                       "measurements": measurements})
    flats = []
    for item in state["flat_patterns"].values():
        item = copy.deepcopy(item)
        source = state["sheets"].get(item["source_body_id"])
        item["stale"] = source is None or source.revision != item["snapshot"]["source_revision"]
        item["source"] = item["source_body_id"]
        for key in ("length", "width", "area", "thickness", "source_revision"):
            item[key] = item["snapshot"][key]
        flats.append(item)
    return {"rules": copy.deepcopy(state["rules"].rules), "tables": copy.deepcopy(state["rules"].tables),
            "sheets": sheets, "flat_patterns": flats}
