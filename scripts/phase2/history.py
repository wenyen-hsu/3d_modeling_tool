#!/usr/bin/env python3
"""Phase 2 application-layer history.

Each node is an op + params + a geometric selection query (not a pointer
and not a USD index). Editing a parameter replays from the root through
``scripts/phase0/safe.py`` only. Failed replay restores the last good
graph and raises; it must not look like success.

Sketch is a replay node, so the viewer list may be labeled 時間軸.
"""

from __future__ import annotations

import ast
import copy
import importlib.util
import keyword
import re
from pathlib import Path
from typing import Any

SAFE_PATH = Path(__file__).resolve().parent.parent / "phase0" / "safe.py"
SKETCH_PATH = Path(__file__).resolve().parent.parent / "phase3" / "sketch.py"
CONFIGURATIONS_PATH = Path(__file__).with_name("configurations.py")
CONFIGURATION_COLUMNS_PATH = Path(__file__).with_name("configuration_columns.py")


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    import sys

    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_sketch = _load_module("phase3_sketch", SKETCH_PATH)
_configurations = _load_module("phase2_configurations", CONFIGURATIONS_PATH)
_columns = _load_module("phase2_configuration_columns", CONFIGURATION_COLUMNS_PATH)
ParameterError = _sketch.ParameterError
ConfigurationError = _configurations.ConfigurationError

CREATE_OPS = (
    "box",
    "cylinder",
    "extrude",
    "revolve",
    "sweep",
    "loft",
    "contour",
    "boolean",
    "mirror",
    "sketch_extrude",
    "sketch_revolve",
)
SKETCH_OPS = ("sketch",)
MODIFY_OPS = (
    "fillet",
    "chamfer",
    "shell",
    "planar_cut",
    "translate",
    "press_pull",
    "hole",
    "pattern_rect",
    "pattern_circ",
    "unfillet_recognized",
    "unfillet_replay",
)
PLANE_OPS = ("plane_xy", "plane_xz", "plane_yz", "plane_offset")
WORK_OPS = PLANE_OPS + (
    "plane_points",
    "plane_axis_point",
    "plane_mid",
    "axis_x",
    "axis_y",
    "axis_z",
    "axis_points",
    "axis_planes",
    "axis_edge",
    "point_origin",
    "point_xyz",
    "point_mid",
    "point_intersect",
)
ALL_OPS = CREATE_OPS + MODIFY_OPS + WORK_OPS + SKETCH_OPS
ALL_OPS += ("combine",)
PARAMETER_NODE = "document_parameters"

BODY_TARGET_OPS = MODIFY_OPS + ("plane_offset", "axis_edge", "sketch")

EDITABLE: dict[str, tuple[str, ...]] = {
    "box": ("length", "width", "height"),
    "cylinder": ("radius", "height"),
    "extrude": ("distance",),
    "revolve": ("outer", "height"),
    "contour": ("distance",),
    "fillet": ("radius",),
    "chamfer": ("distance",),
    "shell": ("distance",),
    "translate": ("offset",),
    "plane_offset": ("distance",),
    "sketch_extrude": ("distance",),
    "press_pull": ("distance",),
    "hole": ("diameter", "depth"),
    "pattern_rect": ("count_u", "count_v", "spacing_u", "spacing_v"),
    "pattern_circ": ("count", "angle_deg"),
    "point_xyz": ("origin",),
}


def model_parameter_unit(field: str) -> str | None:
    if field in ("offset", "origin"):
        return None
    if field.startswith("count"):
        return ""
    return "deg" if field == "angle_deg" else "mm"


def _check_expression_units(expression, units, unit):
    if not isinstance(expression, str) or len(expression) > 256:
        return
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except SyntaxError:
        return
    for ref in (node.id for node in ast.walk(tree) if isinstance(node, ast.Name)):
        if ref not in units:
            continue
        if units[ref] not in ("", unit):
            raise ParameterError("units", f"parameter {ref!r} has incompatible units; expected {unit or 'unitless'}",
                                 name=ref, unit=unit)


def parameter_rows(rows: list) -> dict[str, dict]:
    if not isinstance(rows, list) or len(rows) > 128:
        raise ParameterError("rows", "parameter table must be a list of at most 128 rows")
    definitions = {}
    numeric = {}
    units = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"name", "type", "unit", "expression"}:
            raise ParameterError("rows", "parameter rows require name, type, unit, and expression")
        name, kind, unit, expression = (row[key] for key in ("name", "type", "unit", "expression"))
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name) or keyword.iskeyword(name):
            raise ParameterError("name", "parameter name must be an ASCII identifier")
        if name in definitions:
            raise ParameterError("duplicate", f"duplicate parameter {name!r}", name=name)
        definitions[name] = dict(row)
        if kind == "text":
            if unit != "" or not isinstance(expression, str) or len(expression) > 1024:
                raise ParameterError("text", "text parameters require a string and no unit")
            definitions[name]["value"] = expression
        elif kind == "number":
            if unit not in ("mm", "deg", "") or type(expression) not in (int, float, str):
                raise ParameterError("numeric", "numeric parameters require a numeric expression in mm, deg, or unitless")
            if isinstance(expression, str) and len(expression) > 256:
                raise ParameterError("expression_length", "parameter expressions must contain at most 256 characters")
            numeric[name] = expression.strip() if isinstance(expression, str) else expression
            units[name] = unit
        else:
            raise ParameterError("type", f"invalid parameter type {kind!r}", kind=str(kind))
    context = {"memo": {}, "nodes": 0}
    for name, expression in numeric.items():
        _check_expression_units(expression, units, units[name])
        definitions[name]["value"] = _sketch.evaluate_expression(
            {"parameters": numeric}, name, _context=context
        )
    return definitions


def resolve_sketch_inputs(sketch: dict, parameters: dict) -> dict:
    sk = copy.deepcopy(sketch)
    sk.pop("_document_parameters", None)
    numeric = {name: row for name, row in parameters.items() if row["type"] == "number"}
    if numeric:
        sk["_document_parameters"] = numeric
    return sk


def resolve_sketch_text(sketch: dict, parameters: dict) -> list[dict]:
    labels = sketch.get("text_labels", [])
    if not isinstance(labels, list) or len(labels) > 100:
        raise ParameterError("labels", "sketch text must be a list of at most 100 labels")

    def substitute(match):
        name = match[1]
        row = parameters.get(name)
        if not row or row["type"] != "text":
            raise ParameterError("text_missing", f"undefined text parameter {name!r}", name=name)
        return row["value"]

    result = []
    for label in labels:
        if not isinstance(label, dict) or set(label) != {"template", "position"}:
            raise ParameterError("labels", "sketch text requires a template and position")
        template, position = label["template"], label["position"]
        if not isinstance(template, str) or len(template) > 1024:
            raise ParameterError("label_length", "sketch text template must contain at most 1024 characters")
        if not isinstance(position, list) or len(position) != 2:
            raise ParameterError("labels", "sketch text position must contain two coordinates")
        text = re.sub(r"\$\{([^{}]*)\}", substitute, template)
        if len(text) > 8192:
            raise ParameterError("resolved_length", "resolved sketch text exceeds 8192 characters")
        result.append({
            "text": text,
            "position": [_sketch.evaluate_expression({}, coord) for coord in position],
        })
    return result

DEFAULT_PARAMS: dict[str, dict[str, Any]] = {
    "box": {"origin": [0.0, 0.0, 0.0], "length": 10.0, "width": 10.0, "height": 10.0},
    "cylinder": {"origin": [0.0, 0.0, 0.0], "radius": 5.0, "height": 10.0},
    "extrude": {
        "size_xy": [2.0, 2.0],
        "direction": [1.0, 0.0, 1.0],
        "distance": 3.0,
    },
    "revolve": {"inner": 0.0, "outer": 2.0, "height": 10.0},
    "sweep": {},
    "loft": {},
    "contour": {"distance": 4.0},
    "boolean": {},
    "combine": {},
    "mirror": {},
    "fillet": {"radius": 1.0},
    "chamfer": {"distance": 1.0},
    "shell": {"distance": -1.0},
    "planar_cut": {"point": [5.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0]},
    "translate": {"offset": [5.0, 0.0, 0.0]},
    "hole": {
        "origin": [10.0, 10.0, 0.0],
        "direction": [0.0, 0.0, 1.0],
        "diameter": 4.0,
        "depth": 10.0,
    },
    "pattern_rect": {
        "count_u": 3,
        "count_v": 2,
        "spacing_u": 12.0,
        "spacing_v": 12.0,
    },
    "pattern_circ": {
        "count": 4,
        "angle_deg": 360.0,
        "axis_origin": [0.0, 0.0, 0.0],
        "axis_dir": [0.0, 0.0, 1.0],
    },
    "unfillet_recognized": {},
    "unfillet_replay": {},
    "press_pull": {"distance": 2.0, "point": [10.0, 5.0, 5.0], "normal": [1.0, 0.0, 0.0]},
    "plane_xy": {},
    "plane_xz": {},
    "plane_yz": {},
    "plane_offset": {"distance": 2.0},
    "plane_points": {
        "a": [0.0, 0.0, 0.0],
        "b": [10.0, 0.0, 0.0],
        "c": [0.0, 10.0, 0.0],
        "name": "plane-3pt",
    },
    "plane_axis_point": {"axis_ref": "z", "point": [1.0, 0.0, 0.0], "name": "plane-axis"},
    "plane_mid": {"a": [0.0, 0.0, 0.0], "b": [10.0, 0.0, 0.0], "name": "midplane"},
    "axis_x": {},
    "axis_y": {},
    "axis_z": {},
    "axis_points": {"a": [0.0, 0.0, 0.0], "b": [0.0, 0.0, 10.0], "name": "axis-pts"},
    "axis_planes": {"a_ref": "world-xy", "b_ref": "world-xz", "name": "axis-pln"},
    "axis_edge": {"name": "axis-edge"},
    "point_origin": {},
    "point_xyz": {"origin": [5.0, 5.0, 5.0], "name": "pt"},
    "point_mid": {"a": [0.0, 0.0, 0.0], "b": [10.0, 0.0, 0.0], "name": "midpoint"},
    "point_intersect": {"axis_ref": "z", "plane_ref": "world-xy", "name": "intersect"},
    "sketch": {},
    "sketch_extrude": {"distance": 4.0},
    "sketch_revolve": {},
}


def validate_combine_params(params: dict) -> dict:
    required = {"operation", "target_body_id", "tool_body_ids", "keep_tools"}
    if type(params) is not dict or set(params) != required:
        raise HistoryReplayError("combine requires operation, target_body_id, tool_body_ids, and keep_tools")
    operation = params["operation"]
    if type(operation) is not str or operation not in ("union", "difference", "intersection"):
        raise HistoryReplayError("combine operation must be union, difference, or intersection")
    target = params["target_body_id"]
    if type(target) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", target):
        raise HistoryReplayError("combine target_body_id must be a valid body id")
    tools = params["tool_body_ids"]
    if type(tools) is not list or not tools:
        raise HistoryReplayError("combine requires one or more tool body ids")
    if any(type(tool) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tool) for tool in tools):
        raise HistoryReplayError("combine tool body ids must be valid body ids")
    if target in tools or len(set(tools)) != len(tools):
        raise HistoryReplayError("combine target and tool body ids must be distinct")
    if type(params["keep_tools"]) is not bool:
        raise HistoryReplayError("combine keep_tools must be a boolean")
    return copy.deepcopy(params)


def combine_bodies(safe, bodies: dict[str, Any], params: dict):
    params = validate_combine_params(params)
    target_id = params["target_body_id"]
    tool_ids = params["tool_body_ids"]
    missing = [body_id for body_id in [target_id, *tool_ids] if body_id not in bodies]
    if missing:
        raise HistoryReplayError(f"combine references missing body ids: {', '.join(missing)}")
    tool_union = bodies[tool_ids[0]].copy()
    for tool_id in tool_ids[1:]:
        tool_union = safe.boolean_union(tool_union.copy(), bodies[tool_id].copy())
    operation = {
        "union": safe.boolean_union,
        "difference": safe.boolean_difference,
        "intersection": safe.boolean_intersection,
    }[params["operation"]]
    result = operation(bodies[target_id].copy(), tool_union.copy())
    safe.assert_solid(result, label=f"combine_{params['operation']}")
    return result


class HistoryReplayError(RuntimeError):
    """Replay from the root failed; the last good graph was restored."""


def _exc_text(exc: BaseException, what: str) -> str:
    text = str(exc).strip()
    if text:
        return text
    return f"{type(exc).__name__}: {what}"


def _load_safe():
    spec = importlib.util.spec_from_file_location("phase0_safe", SAFE_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {SAFE_PATH}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _vec(value) -> tuple[float, float, float]:
    if value is None:
        return (0.0, 0.0, 0.0)
    return (float(value[0]), float(value[1]), float(value[2]))


def _dist(a, b) -> float:
    ax, ay, az = _vec(a)
    bx, by, bz = _vec(b)
    return ((ax - bx) ** 2 + (ay - by) ** 2 + (az - bz) ** 2) ** 0.5


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _unit(v):
    x, y, z = _vec(v)
    length = (x * x + y * y + z * z) ** 0.5
    if length == 0:
        return (0.0, 0.0, 1.0)
    return (x / length, y / length, z / length)


def empty_mesh() -> dict:
    return {
        "positions": [],
        "indices": [],
        "edges": [],
        "tri_face_ids": [],
        "face_frames": [],
        "edge_frames": [],
        "volume": 0.0,
        "faces": 0,
        "manifold": False,
        "backend": "none",
        "bbox": {"min": [0, 0, 0], "max": [1, 1, 1]},
    }


def query_from_selection(selection: dict | None, mesh: dict | None) -> dict | None:
    """Turn a current pick into a geometric query. Never store a kernel pointer."""
    if not selection or not mesh:
        return None
    kind = selection.get("kind")
    ident = selection.get("id")
    if ident is None:
        return None
    ident = int(ident)
    if kind == "edge":
        frames = mesh.get("edge_frames") or []
        if 0 <= ident < len(frames):
            return {"kind": "edge", "near": list(frames[ident]["mid"])}
    if kind == "face":
        frames = mesh.get("face_frames") or []
        if 0 <= ident < len(frames):
            return {
                "kind": "face",
                "near": list(frames[ident]["centroid"]),
                "normal": list(frames[ident]["normal"]),
            }
    return None


def resolve_query(mesh: dict, query: dict | None) -> dict:
    """Match a stored near-point / normal query against the current tessellation."""
    if not query:
        return {}
    kind = query.get("kind")
    near = _vec(query.get("near"))
    normal = query.get("normal")
    nrm = _unit(normal) if normal is not None else None
    if kind == "edge":
        frames = mesh.get("edge_frames") or []
        if not frames:
            raise HistoryReplayError("selection query: no edges to match")
        best = min(frames, key=lambda fr: _dist(near, fr["mid"]))
        return {
            "edge_ids": [int(best["id"])],
            "resolved": {"kind": "edge", "id": int(best["id"])},
        }
    if kind == "face":
        frames = mesh.get("face_frames") or []
        if not frames:
            raise HistoryReplayError("selection query: no faces to match")

        def score(fr):
            d = _dist(near, fr["centroid"])
            if nrm is None:
                return d
            return d + (1.0 - abs(_dot(nrm, _unit(fr["normal"])))) * 2.0

        best = min(frames, key=score)
        return {
            "face_id": int(best["id"]),
            "point": list(best["centroid"]),
            "normal": list(best["normal"]),
            "resolved": {"kind": "face", "id": int(best["id"])},
        }
    raise HistoryReplayError(f"unknown query kind {kind!r}")


class WorkBook:
    """Named planes / axes / points. World defaults always exist so sketches
    and features can reference them without a prior node."""

    def __init__(self, safe):
        self.safe = safe
        self.planes: dict[str, dict] = {}
        self.axes: dict[str, dict] = {}
        self.points: dict[str, dict] = {}
        self.plane = safe.work_plane("xy")
        self.axis = safe.work_axis("z")
        self.point = safe.work_point((0.0, 0.0, 0.0), name="origin")
        self._seed()

    def _seed(self) -> None:
        for kind in ("xy", "xz", "yz"):
            plane = self.safe.work_plane(kind)
            self.planes[plane["name"]] = plane
            self.planes[kind] = plane
        for kind in ("x", "y", "z"):
            axis = self.safe.work_axis(kind)
            self.axes[axis["name"]] = axis
            self.axes[kind] = axis
        origin = self.safe.work_point((0.0, 0.0, 0.0), name="origin")
        self.points["origin"] = origin

    def put_plane(self, plane: dict) -> dict:
        self.planes[plane["name"]] = plane
        self.plane = plane
        return plane

    def put_axis(self, axis: dict) -> dict:
        self.axes[axis["name"]] = axis
        self.axis = axis
        return axis

    def put_point(self, point: dict) -> dict:
        self.points[point["name"]] = point
        self.point = point
        return point

    def resolve_plane(self, ref) -> dict:
        if isinstance(ref, dict) and "origin" in ref and "normal" in ref:
            return ref
        if ref in self.planes:
            return self.planes[ref]
        raise HistoryReplayError(f"unknown work plane {ref!r}")

    def resolve_axis(self, ref) -> dict:
        if isinstance(ref, dict) and "direction" in ref:
            return ref
        if ref in self.axes:
            return self.axes[ref]
        raise HistoryReplayError(f"unknown work axis {ref!r}")

    def resolve_point(self, ref) -> dict:
        if isinstance(ref, dict) and "origin" in ref:
            return ref
        if isinstance(ref, (list, tuple)):
            return self.safe.work_point(ref, name="anon")
        if ref in self.points:
            return self.points[ref]
        raise HistoryReplayError(f"unknown work point {ref!r}")

    def as_dict(self) -> dict:
        seen_planes = {k: v for k, v in self.planes.items() if k.startswith("world-") or k not in ("xy", "xz", "yz")}
        seen_axes = {k: v for k, v in self.axes.items() if k.startswith("world-") or k not in ("x", "y", "z")}
        return {
            "planes": copy.deepcopy(seen_planes),
            "axes": copy.deepcopy(seen_axes),
            "points": copy.deepcopy(self.points),
            "current": {
                "plane": copy.deepcopy(self.plane),
                "axis": copy.deepcopy(self.axis),
                "point": copy.deepcopy(self.point),
            },
        }


def _xyz(works: WorkBook, value, fallback=(0.0, 0.0, 0.0)):
    if value is None:
        return _vec(fallback)
    if isinstance(value, str):
        return _vec(works.resolve_point(value)["origin"])
    return _vec(value)


def default_params(op: str, extra: dict | None = None) -> dict:
    params = copy.deepcopy(DEFAULT_PARAMS.get(op, {}))
    extra = dict(extra or {})
    extra.pop("query", None)
    extra.pop("edge_ids", None)
    extra.pop("face_id", None)
    if op == "sketch" and "points" not in extra:
        plane = extra.get("plane")
        params = _sketch.default_extrude_sketch(plane)
        params.update(extra)
        return params
    if op == "sketch_extrude" and "sketch" not in extra:
        params["sketch"] = _sketch.default_extrude_sketch(extra.get("plane"))
    if op == "sketch_revolve" and "sketch" not in extra:
        params["sketch"] = _sketch.default_revolve_sketch(extra.get("plane"))
    params.update(extra)
    return params


def run_node(safe, node: "HistoryNode", resolved: dict, body, pre_fillet, works: WorkBook):
    """Execute one node through safe.py only. Work features update ``works``."""
    op = node.op
    p = node.params
    plane = works.plane
    if op == "box":
        origin = _vec(p.get("origin") or (0.0, 0.0, 0.0))
        return safe.box(
            origin,
            float(p.get("length", 10.0)),
            float(p.get("width", 10.0)),
            float(p.get("height", 10.0)),
        ), None
    if op == "cylinder":
        return (
            safe.cylinder(
                _vec(p.get("origin") or (0.0, 0.0, 0.0)),
                float(p.get("radius", 5.0)),
                float(p.get("height", 10.0)),
            ),
            None,
        )
    if op == "extrude":
        size = tuple(p.get("size_xy") or (2.0, 2.0))
        if p.get("axis_ref"):
            direction = _vec(works.resolve_axis(p["axis_ref"])["direction"])
        else:
            direction = _vec(p.get("direction") or (1.0, 0.0, 1.0))
        return safe.extrude(size, direction, float(p.get("distance", 3.0))), None
    if op == "revolve":
        return (
            safe.revolve(
                inner=float(p.get("inner", 0.0)),
                outer=float(p.get("outer", 2.0)),
                height=float(p.get("height", 10.0)),
            ),
            None,
        )
    if op == "sweep":
        return safe.sweep(), None
    if op == "loft":
        return safe.loft(p.get("sections")), None
    if op == "contour":
        used = p.get("plane") or (works.resolve_plane(p["plane_ref"]) if p.get("plane_ref") else plane)
        direction = None
        if p.get("axis_ref"):
            direction = works.resolve_axis(p["axis_ref"])["direction"]
        return (
            safe.extrude_contour(
                distance=float(p.get("distance", 4.0)),
                plane=used,
                direction=direction,
            ),
            None,
        )
    if op == "boolean":
        slab = safe.box((0.0, 0.0, 0.0), 20.0, 20.0, 10.0)
        hole = safe.cylinder((10.0, 10.0, 0.0), 2.0, 10.0)
        return safe.boolean_difference(slab, hole), None
    if op == "mirror":
        if body is not None and p.get("plane_ref"):
            pl = works.resolve_plane(p["plane_ref"])
            return safe.mirror_union(body, pl["origin"], pl["normal"]), None
        return (
            safe.mirror_union(
                safe.official_symmetric_part(), (0.0, 0.0, 0.0), (1.0, 0.0, 0.0)
            ),
            None,
        )
    if op == "fillet":
        if body is None:
            raise HistoryReplayError("fillet needs a part")
        kept = body.copy()
        radius = float(p.get("radius", 1.0))
        ids = resolved.get("edge_ids") or []
        if ids:
            return safe.fillet_by_ids(body, ids, radius=radius), kept
        return safe.fillet_own_edges(body, radius=radius), kept
    if op == "chamfer":
        if body is None:
            raise HistoryReplayError("chamfer needs a part")
        distance = float(p.get("distance", 1.0))
        ids = resolved.get("edge_ids") or []
        if ids:
            return safe.chamfer_by_ids(body, ids, distance=distance), pre_fillet
        return safe.chamfer_own_edges(body, distance=distance), pre_fillet
    if op == "shell":
        if body is None:
            raise HistoryReplayError("shell needs a part")
        return safe.shell(body, float(p.get("distance", -1.0))), pre_fillet
    if op == "planar_cut":
        if body is None:
            raise HistoryReplayError("planar_cut needs a part")
        if p.get("plane_ref"):
            pl = works.resolve_plane(p["plane_ref"])
            point, normal = tuple(pl["origin"]), tuple(pl["normal"])
        else:
            point = tuple(resolved.get("point") or p.get("point") or (5.0, 0.0, 0.0))
            normal = tuple(resolved.get("normal") or p.get("normal") or (1.0, 0.0, 0.0))
        return safe.planar_cut(body, point, normal), pre_fillet
    if op == "translate":
        if body is None:
            raise HistoryReplayError("translate needs a part")
        offset = _vec(p.get("offset") or (5.0, 0.0, 0.0))
        return safe.translate(body, offset), pre_fillet
    if op == "press_pull":
        if body is None:
            raise HistoryReplayError("press_pull needs a part")
        point = tuple(resolved.get("point") or p.get("point") or (10.0, 5.0, 5.0))
        normal = tuple(resolved.get("normal") or p.get("normal") or (1.0, 0.0, 0.0))
        return safe.press_pull(body, point, normal, float(p.get("distance", 2.0))), pre_fillet
    if op == "hole":
        if body is None:
            raise HistoryReplayError("hole needs a part")
        origin = _vec(p.get("origin") or (10.0, 10.0, 0.0))
        direction = _vec(p.get("direction") or (0.0, 0.0, 1.0))
        if resolved.get("point"):
            origin = _vec(resolved["point"])
        if resolved.get("normal"):
            direction = _vec(resolved["normal"])
        return (
            safe.hole(
                body,
                origin,
                direction,
                diameter=float(p.get("diameter", 4.0)),
                depth=float(p.get("depth", 10.0)),
            ),
            pre_fillet,
        )
    if op == "pattern_rect":
        if body is None:
            raise HistoryReplayError("pattern_rect needs a part")
        return (
            safe.pattern_rectangular(
                body,
                count_u=int(p.get("count_u", 3)),
                count_v=int(p.get("count_v", 2)),
                spacing_u=float(p.get("spacing_u", 12.0)),
                spacing_v=float(p.get("spacing_v", 12.0)),
                dir_u=_vec(p.get("dir_u") or (1.0, 0.0, 0.0)),
                dir_v=_vec(p.get("dir_v") or (0.0, 1.0, 0.0)),
            ),
            pre_fillet,
        )
    if op == "pattern_circ":
        if body is None:
            raise HistoryReplayError("pattern_circ needs a part")
        return (
            safe.pattern_circular(
                body,
                count=int(p.get("count", 4)),
                angle_deg=float(p.get("angle_deg", 360.0)),
                axis_origin=_vec(p.get("axis_origin") or (0.0, 0.0, 0.0)),
                axis_dir=_vec(p.get("axis_dir") or (0.0, 0.0, 1.0)),
            ),
            pre_fillet,
        )
    if op == "unfillet_recognized":
        if body is None:
            raise HistoryReplayError("unfillet needs a part")
        return safe.remove_recognized_fillets(body), None
    if op == "unfillet_replay":
        return safe.replay_unfillet(pre_fillet), None
    if op == "plane_xy":
        works.put_plane(safe.work_plane("xy"))
        return body, pre_fillet
    if op == "plane_xz":
        works.put_plane(safe.work_plane("xz"))
        return body, pre_fillet
    if op == "plane_yz":
        works.put_plane(safe.work_plane("yz"))
        return body, pre_fillet
    if op == "plane_offset":
        distance = float(p.get("distance") or 2.0)
        face_id = resolved.get("face_id")
        name = p.get("name") or f"plane-off{distance:g}"
        if face_id is None:
            nxt = safe.offset_work_plane(plane, distance)
        else:
            if body is None:
                raise HistoryReplayError("face offset plane needs a part")
            nxt = safe.face_work_plane(body, int(face_id), distance)
        nxt["name"] = name
        works.put_plane(nxt)
        return body, pre_fillet
    if op == "plane_points":
        works.put_plane(
            safe.plane_from_points(
                _xyz(works, p.get("a_ref") or p.get("a")),
                _xyz(works, p.get("b_ref") or p.get("b"), (10.0, 0.0, 0.0)),
                _xyz(works, p.get("c_ref") or p.get("c"), (0.0, 10.0, 0.0)),
                name=p.get("name") or "plane-3pt",
            )
        )
        return body, pre_fillet
    if op == "plane_axis_point":
        axis = works.resolve_axis(p.get("axis_ref") or "z")
        works.put_plane(
            safe.plane_from_axis_point(
                axis,
                _xyz(works, p.get("point_ref") or p.get("point"), (1.0, 0.0, 0.0)),
                name=p.get("name") or "plane-axis",
            )
        )
        return body, pre_fillet
    if op == "plane_mid":
        works.put_plane(
            safe.midplane(
                _xyz(works, p.get("a_ref") or p.get("a")),
                _xyz(works, p.get("b_ref") or p.get("b"), (10.0, 0.0, 0.0)),
                name=p.get("name") or "midplane",
            )
        )
        return body, pre_fillet
    if op == "axis_x":
        works.put_axis(safe.work_axis("x"))
        return body, pre_fillet
    if op == "axis_y":
        works.put_axis(safe.work_axis("y"))
        return body, pre_fillet
    if op == "axis_z":
        works.put_axis(safe.work_axis("z"))
        return body, pre_fillet
    if op == "axis_points":
        works.put_axis(
            safe.axis_from_points(
                _xyz(works, p.get("a_ref") or p.get("a")),
                _xyz(works, p.get("b_ref") or p.get("b"), (0.0, 0.0, 10.0)),
                name=p.get("name") or "axis-pts",
            )
        )
        return body, pre_fillet
    if op == "axis_planes":
        works.put_axis(
            safe.axis_from_planes(
                works.resolve_plane(p.get("a_ref") or "world-xy"),
                works.resolve_plane(p.get("b_ref") or "world-xz"),
                name=p.get("name") or "axis-pln",
            )
        )
        return body, pre_fillet
    if op == "axis_edge":
        if body is None:
            raise HistoryReplayError("axis_edge needs a part")
        edge_id = (resolved.get("edge_ids") or [0])[0]
        works.put_axis(safe.axis_from_edge(body, int(edge_id), name=p.get("name") or "axis-edge"))
        return body, pre_fillet
    if op == "point_origin":
        works.put_point(safe.work_point((0.0, 0.0, 0.0), name="origin"))
        return body, pre_fillet
    if op == "point_xyz":
        works.put_point(
            safe.work_point(_vec(p.get("origin") or (5.0, 5.0, 5.0)), name=p.get("name") or "pt")
        )
        return body, pre_fillet
    if op == "point_mid":
        works.put_point(
            safe.point_midpoint(
                _xyz(works, p.get("a_ref") or p.get("a")),
                _xyz(works, p.get("b_ref") or p.get("b"), (10.0, 0.0, 0.0)),
                name=p.get("name") or "midpoint",
            )
        )
        return body, pre_fillet
    if op == "point_intersect":
        works.put_point(
            safe.point_axis_plane(
                works.resolve_axis(p.get("axis_ref") or "z"),
                works.resolve_plane(p.get("plane_ref") or "world-xy"),
                name=p.get("name") or "intersect",
            )
        )
        return body, pre_fillet
    if op == "sketch":
        if p.get("plane_ref"):
            plane = works.resolve_plane(p["plane_ref"])
        sk = _sketch_doc(p, plane)
        solved = _sketch.solve(sk)
        if not solved.get("ok"):
            raise HistoryReplayError(solved.get("diagnosis") or "sketch solve failed")
        keys = ("points", "lines", "circles", "splines", "projected", "constraints", "parameters")
        node.params.update({k: copy.deepcopy(sk[k]) for k in keys if k in sk})
        node.params["_solved"] = {
            k: copy.deepcopy(solved.get(k)) for k in (
                "status", "dof", "can_drag", "ok", "diagnosis", "residual", "rank",
                "constraint_residuals", "constraint_row_residuals", "conflict_constraint_ids",
                "redundant_constraint_ids", "conflict_analysis", "failure_type",
            )
        }
        used = sk.get("plane") or plane
        works.plane = used
        return body, pre_fillet
    if op in ("sketch_extrude", "sketch_revolve"):
        if p.get("plane_ref"):
            plane = works.resolve_plane(p["plane_ref"])
        sk = _sketch_doc(p.get("sketch") or p, plane)
        sk.setdefault("splines", {})
        sk.setdefault("projected", {})
        if p.get("plane_ref"):
            sk["plane"] = plane
        solved = _sketch.solve(sk)
        if not solved.get("ok"):
            raise HistoryReplayError(solved.get("diagnosis") or "sketch solve failed")
        pts = _sketch.closed_loop_uv(sk)
        used = sk.get("plane") or plane
        if op == "sketch_extrude":
            direction = None
            if p.get("axis_ref"):
                direction = works.resolve_axis(p["axis_ref"])["direction"]
            return (
                safe.extrude_contour(pts, float(p.get("distance", 4.0)), used, direction=direction),
                None,
            )
        axis_origin = axis_dir = None
        if p.get("axis_ref"):
            axis = works.resolve_axis(p["axis_ref"])
            axis_origin, axis_dir = axis["origin"], axis["direction"]
        elif used is None or used.get("kind") == "xy":
            used = safe.work_plane("xz")
            sk["plane"] = used
        return safe.revolve_contour(pts, used, axis_origin=axis_origin, axis_dir=axis_dir), None
    raise HistoryReplayError(f"unknown op {op!r}")


def _sketch_doc(raw, plane) -> dict:
    if isinstance(raw, dict) and raw.get("points"):
        sk = copy.deepcopy(raw)
        sk.setdefault("plane", copy.deepcopy(plane))
        sk.setdefault("splines", {})
        sk.setdefault("projected", {})
        sk.setdefault("constraints", [])
        sk.setdefault("parameters", {})
        return sk
    return _sketch.default_extrude_sketch(plane)


class HistoryNode:
    def __init__(
        self,
        id: str,
        op: str,
        params: dict,
        query: dict | None = None,
        parents: list[str] | None = None,
    ):
        self.id = id
        self.op = op
        self.params = params
        self.query = query
        self.parents = list(parents or [])

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "op": self.op,
            "params": copy.deepcopy(self.params),
            "query": copy.deepcopy(self.query),
            "parents": list(self.parents),
            "editable": list(EDITABLE.get(self.op, ())),
        }


class HistoryDAG:
    """Single-part command DAG with replay-derived solid bodies."""

    def __init__(self, safe=None):
        self.safe = safe or _load_safe()
        self.nodes: dict[str, HistoryNode] = {}
        self.order: list[str] = []
        self._next_id = 1
        self.body = None
        self.bodies: dict[str, Any] = {}
        self.body_meshes: dict[str, dict] = {}
        self.active_body_id: str | None = None
        self.scene_bbox: dict | None = None
        self.works = WorkBook(self.safe)
        self.plane = self.works.plane
        self.axis = self.works.axis
        self.point = self.works.point
        self.mesh: dict | None = None
        self.selection: dict | None = None
        self.last_error: str | None = None
        self._pre_fillet = None
        self._pre_fillets: dict[str, Any] = {}

    def _new_id(self) -> str:
        nid = f"n{self._next_id}"
        self._next_id += 1
        return nid

    def _retain(self, pred) -> None:
        kept = [nid for nid in self.order if pred(self.nodes[nid])]
        referenced = set()
        for nid in kept:
            node = self.nodes[nid]
            if node.op == "combine" and isinstance(node.params, dict):
                target = node.params.get("target_body_id")
                tools = node.params.get("tool_body_ids")
                if isinstance(target, str):
                    referenced.add(target)
                if isinstance(tools, list):
                    referenced.update(tool for tool in tools if isinstance(tool, str))
        indexes = [self.order.index(body_id) for body_id in referenced if body_id in self.order]
        if indexes:
            protected = set(self.order[: max(indexes) + 1])
            kept_ids = set(kept) | protected
            kept = [nid for nid in self.order if nid in kept_ids]
        self.nodes = {nid: self.nodes[nid] for nid in kept}
        self.order = kept
        for index, nid in enumerate(kept):
            self.nodes[nid].parents = [] if index == 0 else [kept[index - 1]]
        table = self._configuration_table()
        columns = table.get("feature_columns", [])
        if columns:
            retained = [column for column in columns if column["node_id"] in self.nodes]
            if len(retained) != len(columns):
                self._set_configuration_table(self._with_feature_columns(table, retained))
        table = self._configuration_table()
        retained = _configurations.retain_aspect_targets(table, self.nodes.keys())
        if retained != table:
            self._set_configuration_table(retained)
        self.selection = None

    def to_list(self) -> list[dict]:
        return [self.nodes[nid].as_dict() for nid in self.order]

    @staticmethod
    def _validate_source_sketch_reference(
        node_id: str, op: str, params: dict, latest_sketch_id: str | None
    ) -> None:
        if "source_sketch_id" not in params:
            return
        source_sketch_id = params["source_sketch_id"]
        if (
            op not in ("sketch_extrude", "sketch_revolve")
            or not isinstance(source_sketch_id, str)
            or source_sketch_id != latest_sketch_id
            or not isinstance(params.get("sketch"), dict)
        ):
            raise HistoryReplayError(
                f"history node {node_id!r} has an invalid source sketch reference"
            )

    def _validate_source_sketch_references(self) -> None:
        latest_sketch_id = None
        for node_id in self.order:
            node = self.nodes[node_id]
            self._validate_source_sketch_reference(
                node_id, node.op, node.params, latest_sketch_id
            )
            if node.op == "sketch":
                latest_sketch_id = node_id

    def load_definitions(self, definitions: list[dict], active_body_id: str | None = None) -> dict:
        if not isinstance(definitions, list):
            raise HistoryReplayError("history must be a list")
        if len(definitions) > 1000:
            raise HistoryReplayError("history exceeds 1000 nodes")
        nodes: dict[str, HistoryNode] = {}
        order: list[str] = []
        latest_sketch_id = None
        for index, row in enumerate(definitions):
            if not isinstance(row, dict):
                raise HistoryReplayError(f"history node {index} must be an object")
            nid, op = row.get("id"), row.get("op")
            if not isinstance(nid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", nid):
                raise HistoryReplayError(f"history node {index} has an invalid id")
            if nid in nodes:
                raise HistoryReplayError(f"duplicate history node id {nid!r}")
            if op == PARAMETER_NODE or nid == PARAMETER_NODE:
                if index != 0 or op != PARAMETER_NODE or nid != PARAMETER_NODE:
                    raise HistoryReplayError("document parameters must be the first history node")
            elif op not in ALL_OPS:
                raise HistoryReplayError(f"history node {nid!r} has unknown op {op!r}")
            params, query, parents = row.get("params"), row.get("query"), row.get("parents")
            if not isinstance(params, dict):
                raise HistoryReplayError(f"history node {nid!r} params must be an object")
            if op == PARAMETER_NODE and "configurations" in params:
                _configurations.validate(params["configurations"], parameter_rows)
                if "rows" in params:
                    parameter_rows(params["rows"])
            self._validate_source_sketch_reference(nid, op, params, latest_sketch_id)
            if query is not None and not isinstance(query, dict):
                raise HistoryReplayError(f"history node {nid!r} query must be an object or null")
            expected = [] if index == 0 else [order[-1]]
            if parents != expected:
                raise HistoryReplayError(
                    f"history node {nid!r} parents must be {expected!r}"
                )
            nodes[nid] = HistoryNode(
                nid,
                op,
                copy.deepcopy(params),
                copy.deepcopy(query),
                list(parents),
            )
            order.append(nid)
            if op == "sketch":
                latest_sketch_id = nid
        self.nodes = nodes
        self.order = order
        self._validate_configuration_columns()
        self._validate_configuration_aspects()
        numeric_ids = [int(match.group(1)) for nid in order if (match := re.fullmatch(r"n(\d+)", nid))]
        self._next_id = max(numeric_ids, default=0) + 1
        self.selection = None
        self.active_body_id = active_body_id
        self.last_error = None
        return self.rebuild()

    def _snapshot(self) -> dict:
        return {
            "nodes": copy.deepcopy(self.nodes),
            "order": list(self.order),
            "next_id": self._next_id,
            "body": self.body,
            "bodies": dict(self.bodies),
            "body_meshes": copy.deepcopy(self.body_meshes),
            "active_body_id": self.active_body_id,
            "scene_bbox": copy.deepcopy(self.scene_bbox),
            "plane": copy.deepcopy(self.plane),
            "axis": copy.deepcopy(self.axis),
            "point": copy.deepcopy(self.point),
            "mesh": copy.deepcopy(self.mesh),
            "selection": copy.deepcopy(self.selection),
            "pre_fillet": self._pre_fillet,
            "pre_fillets": dict(self._pre_fillets),
            "works": copy.deepcopy({
                "planes": self.works.planes,
                "axes": self.works.axes,
                "points": self.works.points,
                "plane": self.works.plane,
                "axis": self.works.axis,
                "point": self.works.point,
            }),
            "last_error": self.last_error,
        }

    def _restore(self, snap: dict) -> None:
        self.nodes = snap["nodes"]
        self.order = snap["order"]
        self._next_id = snap["next_id"]
        self.body = snap["body"]
        self.bodies = snap["bodies"]
        self.body_meshes = snap["body_meshes"]
        self.active_body_id = snap["active_body_id"]
        self.scene_bbox = snap["scene_bbox"]
        self.plane = snap["plane"]
        self.axis = snap.get("axis") or self.safe.work_axis("z")
        self.point = snap.get("point") or self.safe.work_point((0.0, 0.0, 0.0), name="origin")
        self.mesh = snap["mesh"]
        self.selection = snap["selection"]
        self._pre_fillet = snap["pre_fillet"]
        self._pre_fillets = snap["pre_fillets"]
        work_snap = snap["works"]
        self.works.planes = work_snap["planes"]
        self.works.axes = work_snap["axes"]
        self.works.points = work_snap["points"]
        self.works.plane = work_snap["plane"]
        self.works.axis = work_snap["axis"]
        self.works.point = work_snap["point"]
        self.plane = self.works.plane
        self.axis = self.works.axis
        self.point = self.works.point
        self.last_error = snap["last_error"]

    def rebuild(self) -> dict:
        self._validate_source_sketch_references()
        parameters = self.document_parameters()
        overrides = self._feature_overrides()
        aspects = self.active_aspects()
        suppressed = set(aspects["suppressed"])
        requested_active = self.active_body_id
        bodies: dict[str, Any] = {}
        pre_fillets: dict[str, Any] = {}
        replay_active: str | None = None
        works = WorkBook(self.safe)
        for nid in self.order:
            node = self.nodes[nid]
            if node.op == PARAMETER_NODE or nid in suppressed:
                continue
            resolved: dict = {}
            try:
                if node.op == "combine":
                    params = validate_combine_params(node.params)
                    result = combine_bodies(self.safe, bodies, params)
                    target_id = params["target_body_id"]
                    bodies[target_id] = result
                    pre_fillets[target_id] = None
                    if not params["keep_tools"]:
                        for tool_id in params["tool_body_ids"]:
                            del bodies[tool_id]
                            pre_fillets.pop(tool_id, None)
                    replay_active = target_id
                    continue

                target_id = node.params.get("body_id", replay_active)
                target_body = bodies.get(target_id) if target_id is not None else None
                if node.op in MODIFY_OPS and target_body is None:
                    raise HistoryReplayError(
                        f"{node.op} references missing body id {target_id!r}"
                    )
                if node.query and target_body is not None:
                    resolved = resolve_query(self.safe.tessellate(target_body), node.query)
                replay_node = copy.copy(node)
                replay_node.params = dict(node.params)
                for field in EDITABLE.get(node.op, ()):
                    expression = overrides.get((nid, field), node.params.get(field))
                    if (nid, field) in overrides or (
                        isinstance(expression, str) and model_parameter_unit(field) is not None
                    ):
                        replay_node.params[field] = self._model_value(field, expression, parameters)
                if node.op == "sketch":
                    replay_node.params = resolve_sketch_inputs(node.params, parameters)
                    resolve_sketch_text(replay_node.params, parameters)
                elif node.op in ("sketch_extrude", "sketch_revolve"):
                    if isinstance(node.params.get("sketch"), dict):
                        replay_node.params["sketch"] = resolve_sketch_inputs(node.params["sketch"], parameters)
                        resolve_sketch_text(replay_node.params["sketch"], parameters)
                result, pre_fillet = run_node(
                    self.safe,
                    replay_node,
                    resolved,
                    target_body,
                    pre_fillets.get(target_id) if target_id is not None else None,
                    works,
                )
                if node.op == "sketch":
                    replay_node.params.pop("_document_parameters", None)
                    node.params = replay_node.params
                if node.op in CREATE_OPS:
                    if node.params.get("new_body") is not True:
                        bodies.clear()
                        pre_fillets.clear()
                    bodies[nid] = result
                    pre_fillets[nid] = pre_fillet
                    replay_active = nid
                elif node.op in MODIFY_OPS:
                    body_id = node.params.get("body_id", replay_active)
                    if body_id not in bodies:
                        raise HistoryReplayError(
                            f"{node.op} references missing body id {body_id!r}"
                        )
                    bodies[body_id] = result
                    pre_fillets[body_id] = pre_fillet
                    replay_active = body_id
                elif target_id in bodies:
                    bodies[target_id] = result
            except HistoryReplayError:
                raise
            except Exception as exc:
                raise HistoryReplayError(
                    _exc_text(exc, f"replay failed at {node.op} ({nid})")
                ) from exc
        active_body_id = requested_active if requested_active in bodies else replay_active
        body_meshes = {
            body_id: self.safe.tessellate(body)
            for body_id, body in bodies.items()
        }
        mesh = body_meshes.get(active_body_id, empty_mesh())
        hidden = set(aspects["hidden"])
        boxes = [body_mesh["bbox"] for ident, body_mesh in body_meshes.items()
                 if ident not in hidden and body_mesh.get("bbox")]
        scene_bbox = None
        if boxes:
            scene_bbox = {
                "min": [min(box["min"][axis] for box in boxes) for axis in range(3)],
                "max": [max(box["max"][axis] for box in boxes) for axis in range(3)],
            }
        self.bodies = bodies
        self._pre_fillets = pre_fillets
        self.active_body_id = active_body_id
        self.body = bodies.get(active_body_id)
        self.works = works
        self.plane = works.plane
        self.axis = works.axis
        self.point = works.point
        self._pre_fillet = pre_fillets.get(active_body_id)
        self.body_meshes = body_meshes
        self.mesh = mesh
        self.scene_bbox = scene_bbox
        self.last_error = None
        return self.mesh

    def add(self, op: str, params: dict | None = None, query: dict | None = None) -> HistoryNode:
        if op not in ALL_OPS:
            raise HistoryReplayError(f"unknown op {op!r}")
        params = dict(params or {})
        if "new_body" in params and type(params["new_body"]) is not bool:
            raise HistoryReplayError("new_body must be a boolean")
        if "source_sketch_id" in params and op not in ("sketch_extrude", "sketch_revolve"):
            raise HistoryReplayError("source_sketch_id is only valid for sketch features")
        if params.get("new_body") and op not in CREATE_OPS:
            raise HistoryReplayError("new_body is only valid for a body creation operation")
        if op == "combine":
            params = validate_combine_params(params)
        elif op in MODIFY_OPS:
            if self.active_body_id is None:
                raise HistoryReplayError(f"{op} requires an active body")
            params["body_id"] = self.active_body_id
        elif op in BODY_TARGET_OPS:
            if self.active_body_id is not None:
                params["body_id"] = self.active_body_id
        snap = self._snapshot()
        new_body = params.get("new_body") is True
        multibody_mode = any(
            node.op == "combine" or node.params.get("new_body") is True
            for node in self.nodes.values()
        )
        if op == "sketch":
            # Keep the solid + work features so Project Edges can see the part.
            # Drop prior sketches / sketch features only.
            if not multibody_mode:
                self._retain(
                    lambda n: n.op not in ("sketch", "sketch_extrude", "sketch_revolve")
                )
        elif op in CREATE_OPS and op not in ("sketch_extrude", "sketch_revolve") and not new_body:
            self._retain(lambda n: n.op in WORK_OPS or n.op == PARAMETER_NODE)
        elif op in ("sketch_extrude", "sketch_revolve"):
            last_sketch = None
            for nid in reversed(self.order):
                if self.nodes[nid].op == "sketch":
                    last_sketch = nid
                    break
            if "source_sketch_id" in params and params["source_sketch_id"] != last_sketch:
                raise HistoryReplayError("source_sketch_id must reference the latest earlier sketch")
            if not new_body:
                self._retain(lambda n: n.op in WORK_OPS or n.id == last_sketch or n.op == PARAMETER_NODE)
            if last_sketch and "sketch" not in params:
                params = dict(params or {})
                params["sketch"] = copy.deepcopy(self.nodes[last_sketch].params)
                params["source_sketch_id"] = last_sketch
        node = HistoryNode(
            id=self._new_id(),
            op=op,
            params=default_params(op, params),
            query=copy.deepcopy(query),
            parents=[self.order[-1]] if self.order else [],
        )
        self.nodes[node.id] = node
        self.order.append(node.id)
        if op in CREATE_OPS:
            self.active_body_id = node.id
        elif op == "combine":
            self.active_body_id = node.params["target_body_id"]
        elif op in BODY_TARGET_OPS + MODIFY_OPS and node.params.get("body_id"):
            self.active_body_id = node.params["body_id"]
        try:
            self.rebuild()
        except Exception as exc:
            self._restore(snap)
            self.last_error = _exc_text(exc, f"apply {op} failed")
            raise HistoryReplayError(self.last_error) from exc
        return node

    @staticmethod
    def _sketch_snapshot_matches(snapshot: dict, source: dict) -> bool:
        if not isinstance(snapshot, dict) or not isinstance(source, dict):
            return False
        snapshot = {key: value for key, value in snapshot.items() if key != "_solved"}
        source = {key: value for key, value in source.items() if key != "_solved"}
        return snapshot == source

    def _sync_downstream_sketches(self, node_id: str, original: dict, updated: dict) -> None:
        start = self.order.index(node_id) + 1
        for downstream_id in self.order[start:]:
            downstream = self.nodes[downstream_id]
            if downstream.op == "sketch":
                break
            if downstream.op not in ("sketch_extrude", "sketch_revolve"):
                continue
            source_sketch_id = downstream.params.get("source_sketch_id")
            if source_sketch_id == node_id:
                linked = True
            elif "source_sketch_id" not in downstream.params:
                linked = self._sketch_snapshot_matches(
                    downstream.params.get("sketch"), original
                )
                if linked:
                    downstream.params["source_sketch_id"] = node_id
            else:
                linked = False
            if linked:
                downstream.params["sketch"] = copy.deepcopy(updated)

    def edit(self, node_id: str, params: dict) -> dict:
        if node_id not in self.nodes or node_id == PARAMETER_NODE:
            raise HistoryReplayError(f"unknown history node {node_id!r}")
        snap = self._snapshot()
        original = copy.deepcopy(self.nodes[node_id].params)
        merged = copy.deepcopy(self.nodes[node_id].params)
        merged.update(params)
        self.nodes[node_id].params = merged
        try:
            if self.nodes[node_id].op == "sketch":
                self._sync_downstream_sketches(node_id, original, merged)
            self.rebuild()
        except Exception as exc:
            self._restore(snap)
            self.last_error = _exc_text(exc, f"edit {node_id} failed")
            raise HistoryReplayError(self.last_error) from exc
        return self.mesh or empty_mesh()

    def _parameter_table(self) -> dict:
        node = self.nodes.get(PARAMETER_NODE)
        if node is None:
            return {"rows": []}
        if set(node.params) not in ({"rows"}, {"rows", "configurations"}) or node.query is not None:
            raise HistoryReplayError("invalid document parameter table")
        return node.params

    def document_parameters(self) -> dict:
        table = self._parameter_table()
        configurations = table.get("configurations")
        if configurations and configurations["active_id"] is not None:
            return parameter_rows(configurations["rows"][configurations["active_id"]])
        return parameter_rows(table["rows"])

    def configurations(self) -> dict:
        table = self._configuration_table()
        return {"active_id": table["active_id"], "ids": list(table["rows"])}

    def _configuration_table(self) -> dict:
        return self._parameter_table().get("configurations", {"active_id": None, "rows": {}})

    def _set_configuration_table(self, table: dict) -> None:
        self._set_parameter_table({**self._parameter_table(), "configurations": table})

    def active_aspects(self) -> dict:
        table = self._configuration_table()
        return _configurations.resolve_aspects(table, table["active_id"])

    def _aspect_targets(self):
        features = [ident for ident, node in self.nodes.items()
                    if node.op in MODIFY_OPS or node.op in CREATE_OPS and node.params.get("new_body") is True]
        bodies = [ident for ident, node in self.nodes.items() if node.op in CREATE_OPS]
        return features, bodies

    def _validate_configuration_aspects(self):
        features, bodies = self._aspect_targets()
        _configurations.validate_aspects(self._configuration_table(), set(features), set(bodies))

    def configuration_aspects(self):
        table = self._configuration_table()
        features, bodies = self._aspect_targets()
        return {
            "active": self.active_aspects(),
            "aspects": table.get("aspects", {}),
            "assets": table.get("assets", {}),
            "theme_tables": table.get("theme_tables", {}),
            "features": features,
            "bodies": bodies,
        }

    def configure_aspect_entry(self, action, data):
        original = self._configuration_table()
        candidate = _configurations.set_aspect_entry(original, action, data)
        active = candidate["active_id"]
        snapshot = self._snapshot()
        try:
            self._set_configuration_table(candidate)
            self._validate_configuration_aspects()
            changed = []
            for ident in candidate["rows"]:
                before = _configurations.resolve_aspects(original, ident)
                after = _configurations.resolve_aspects(candidate, ident)
                if any(set(before[key]) != set(after[key]) for key in _configurations.STATE_FIELDS):
                    changed.append(ident)
            for ident in changed:
                if ident != active:
                    staging = self._snapshot()
                    try:
                        self._set_configuration_table(_configurations.activate(candidate, ident))
                        self.rebuild()
                    finally:
                        self._restore(staging)
            if active in changed:
                self.rebuild()
                self.selection = None
        except Exception:
            self._restore(snapshot)
            raise

    @staticmethod
    def _with_feature_columns(table, columns):
        table = {key: value for key, value in table.items() if key != "feature_columns"}
        if columns:
            table["feature_columns"] = columns
        return table

    @staticmethod
    def _column_error():
        return ConfigurationError("column", "invalid configuration parameter column or values")

    def _feature_parameter(self, node_id, field):
        if isinstance(node_id, str) and isinstance(field, str):
            node = self.nodes.get(node_id)
            if (
                node and field in EDITABLE.get(node.op, ()) and model_parameter_unit(field) is not None
                and type(node.params.get(field)) in (str, int, float)
            ):
                return node
        raise self._column_error()

    def _validate_configuration_columns(self):
        table = self._configuration_table()
        columns = table.get("feature_columns", [])
        if not isinstance(columns, list):
            raise self._column_error()
        seen = set()
        parameters = {}
        for column in columns:
            if not isinstance(column, dict) or set(column) != {"node_id", "field", "values"}:
                raise self._column_error()
            key = (column["node_id"], column["field"])
            self._feature_parameter(*key)
            if key in seen:
                raise self._column_error()
            seen.add(key)
            _columns.validate_values(column["values"], table["rows"].keys(), self._column_error)
            for configuration_id, expression in column["values"].items():
                if configuration_id not in parameters:
                    parameters[configuration_id] = parameter_rows(table["rows"][configuration_id])
                self._model_value(key[1], expression, parameters[configuration_id])

    def configuration_columns(self) -> dict:
        table = self._configuration_table()
        if not table["rows"]:
            return {"user": [], "feature": []}
        values = _columns.feature_values(table.get("feature_columns", []))
        return {
            "user": _columns.user_columns(table["rows"]),
            "feature": [
                {"node_id": nid, "field": field, "op": node.op, "unit": model_parameter_unit(field),
                 "default_expression": node.params[field], "values": dict(values.get((nid, field), {}))}
                for nid in self.order for node in (self.nodes[nid],)
                for field in EDITABLE.get(node.op, ()) if model_parameter_unit(field) is not None
                and type(node.params.get(field)) in (str, int, float)
            ],
        }

    def _feature_overrides(self) -> dict:
        table = self._configuration_table()
        active = table["active_id"]
        return {
            key: values[active] for key, values in _columns.feature_values(table.get("feature_columns", [])).items()
            if active in values
        }

    def configure_column(self, kind, target, unit, values):
        table = self._configuration_table()
        original_rows = table["rows"]
        if kind == "user":
            column = next((col for col in _columns.user_columns(original_rows) if col["name"] == target), None)
            if column is None or unit != column["unit"]:
                raise self._column_error()
            _columns.validate_values(values, original_rows.keys(), self._column_error)
            candidate = {**table, "rows": _columns.set_user_column(original_rows, target, values)}
        elif kind == "feature":
            if not isinstance(target, dict) or set(target) != {"node_id", "field"}:
                raise self._column_error()
            key = (target["node_id"], target["field"])
            self._feature_parameter(*key)
            if unit != model_parameter_unit(key[1]):
                raise self._column_error()
            _columns.validate_values(values, original_rows.keys(), self._column_error, inherit=True)
            candidate = self._with_feature_columns(
                table, _columns.set_feature_column(table.get("feature_columns", []), key, values)
            )
        else:
            raise self._column_error()

        for configuration_id in values:
            if configuration_id == table["active_id"]:
                continue
            snapshot = self._snapshot()
            try:
                self._set_configuration_table(_configurations.activate(candidate, configuration_id))
                self.rebuild()
            finally:
                self._restore(snapshot)
        snapshot = self._snapshot()
        try:
            self._set_configuration_table(candidate)
            if table["active_id"] in values:
                self.rebuild()
                self.selection = None
        except Exception:
            self._restore(snapshot)
            raise

    def _set_parameter_table(self, table: dict) -> None:
        if table["rows"] or "configurations" in table:
            if PARAMETER_NODE not in self.nodes:
                if len(self.order) >= 1000:
                    raise HistoryReplayError("history exceeds 1000 nodes")
                if self.order:
                    self.nodes[self.order[0]].parents = [PARAMETER_NODE]
                self.order.insert(0, PARAMETER_NODE)
            self.nodes[PARAMETER_NODE] = HistoryNode(
                PARAMETER_NODE, PARAMETER_NODE, copy.deepcopy(table)
            )
        elif PARAMETER_NODE in self.nodes:
            del self.nodes[PARAMETER_NODE]
            self.order.pop(0)
            if self.order:
                self.nodes[self.order[0]].parents = []

    def add_configuration(self, configuration_id, rows) -> None:
        table = self._parameter_table()
        configurations = _configurations.add(
            table.get("configurations", {"active_id": None, "rows": {}}), configuration_id, rows
        )
        snapshot = self._snapshot()
        try:
            self._set_parameter_table({
                **table, "configurations": _configurations.activate(configurations, configuration_id)
            })
            self.rebuild()
        finally:
            self._restore(snapshot)
        self._set_parameter_table({**table, "configurations": configurations})

    def activate_configuration(self, configuration_id) -> None:
        table = self._parameter_table()
        configurations = table.get("configurations", {"active_id": None, "rows": {}})
        if configurations["active_id"] == configuration_id:
            return
        candidate = _configurations.activate(configurations, configuration_id)
        snapshot = self._snapshot()
        try:
            self._set_parameter_table({**table, "configurations": candidate})
            self.rebuild()
            self.selection = None
        except Exception:
            self._restore(snapshot)
            raise

    def update_parameters(self, rows: list | None = None, model_edits: list | None = None) -> None:
        snap = self._snapshot()
        try:
            if rows is not None:
                if self.configurations()["active_id"] is not None:
                    raise ConfigurationError("read_only", "switch to Default to edit the document parameter table")
                self._set_parameter_table({**self._parameter_table(), "rows": rows})
            parameters = self.document_parameters()
            if model_edits is not None:
                self._stage_model_parameters(model_edits, parameters)
            self.rebuild()
        except Exception:
            self._restore(snap)
            raise

    @staticmethod
    def _model_value(field: str, expression, parameters: dict):
        unit = model_parameter_unit(field)
        if isinstance(expression, str) and len(expression) > 256:
            raise ParameterError("expression_length", "parameter expressions must contain at most 256 characters")
        numeric = {name: row for name, row in parameters.items() if row["type"] == "number"}
        _check_expression_units(expression, {name: row["unit"] for name, row in numeric.items()}, unit)
        expression = expression.strip() if isinstance(expression, str) else expression
        value = _sketch.evaluate_expression(
            {"parameters": {name: row["value"] for name, row in numeric.items()}}, expression
        )
        if unit == "":
            if not value.is_integer():
                raise ParameterError("model_integer", f"model parameter {field!r} must be an integer", field=field)
            return int(value)
        return value

    def model_parameters(self, parameters: dict) -> list[dict]:
        overrides = self._feature_overrides()
        return [
            {"node_id": nid, "op": node.op, "field": field, "unit": model_parameter_unit(field),
             "expression": expression, "value": self._model_value(field, expression, parameters)
             if isinstance(expression, str) else expression,
             **({"configuration_override": True} if (nid, field) in overrides else {})}
            for nid in self.order
            for node in (self.nodes[nid],)
            for field in EDITABLE.get(node.op, ())
            if model_parameter_unit(field) is not None
            for expression in (overrides.get((nid, field), node.params.get(field)),)
            if type(expression) in (int, float, str)
        ]

    def _stage_model_parameters(self, edits: list, parameters: dict) -> None:
        seen = set()
        overrides = self._feature_overrides()
        for edit in edits:
            if not isinstance(edit, dict) or set(edit) != {"node_id", "field", "unit", "expression"}:
                raise ParameterError("model_edits", "invalid model parameter edit")
            node_id, field = edit["node_id"], edit["field"]
            if not isinstance(node_id, str) or not isinstance(field, str) or (node_id, field) in seen:
                raise ParameterError("model_edits", "invalid or duplicate model parameter edit")
            seen.add((node_id, field))
            if (node_id, field) in overrides:
                raise ConfigurationError("feature_override", "edit the configured feature in the parameter columns table")
            node = self.nodes.get(node_id)
            unit = model_parameter_unit(field)
            if not node or field not in EDITABLE.get(node.op, ()) or unit is None:
                raise ParameterError("model", "unknown model parameter", field=field)
            if edit["unit"] != unit:
                raise ParameterError("units", f"incompatible unit for model parameter {field!r}",
                                     name=field, unit=unit)
            expression = edit["expression"]
            self._model_value(field, expression, parameters)
            node.params[field] = expression

    def reset(self) -> dict:
        self.nodes = {}
        self.order = []
        self.selection = None
        self.bodies = {}
        self.body_meshes = {}
        self.active_body_id = None
        self.scene_bbox = None
        self._pre_fillets = {}
        self.body = None
        self.mesh = empty_mesh()
        self._pre_fillet = None
        self.last_error = None
        self.add("box")
        return self.mesh or empty_mesh()

    def select_body(self, body_id: str) -> dict:
        if body_id not in self.bodies:
            raise HistoryReplayError(f"unknown body id {body_id!r}")
        self.active_body_id = body_id
        self.body = self.bodies[body_id]
        self.mesh = self.body_meshes[body_id]
        self._pre_fillet = self._pre_fillets.get(body_id)
        self.selection = None
        return self.mesh

    def current_sketch(self) -> dict | None:
        snapshot = None
        for nid in reversed(self.order):
            node = self.nodes[nid]
            if node.op == "sketch":
                return copy.deepcopy(node.params)
            if (
                snapshot is None
                and node.op in ("sketch_extrude", "sketch_revolve")
                and isinstance(node.params.get("sketch"), dict)
            ):
                snapshot = copy.deepcopy(node.params["sketch"])
        return snapshot

    def sketch_node_id(self) -> str | None:
        for nid in reversed(self.order):
            if self.nodes[nid].op == "sketch":
                return nid
        return None
