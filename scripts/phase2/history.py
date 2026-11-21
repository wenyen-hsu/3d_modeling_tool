#!/usr/bin/env python3
"""Phase 2 application-layer history.

Each node is an op + params + a geometric selection query (not a pointer
and not a USD index). Editing a parameter replays from the root through
``scripts/phase0/safe.py`` only. Failed replay restores the last good
graph and raises; it must not look like success.

Sketch is a replay node, so the viewer list may be labeled 時間軸.
"""

from __future__ import annotations

import copy
import importlib.util
import math
import re
from pathlib import Path
from typing import Any

SAFE_PATH = Path(__file__).resolve().parent.parent / "phase0" / "safe.py"
SKETCH_PATH = Path(__file__).resolve().parent.parent / "phase3" / "sketch.py"


def _load_sketch():
    spec = importlib.util.spec_from_file_location("phase3_sketch", SKETCH_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {SKETCH_PATH}")
    import sys

    mod = importlib.util.module_from_spec(spec)
    sys.modules["phase3_sketch"] = mod
    spec.loader.exec_module(mod)
    return mod


_sketch = _load_sketch()

CREATE_OPS = (
    "box",
    "cylinder",
    "sphere",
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
CONSTRUCTION_PLANE_OPS = (
    "plane_offset",
    "plane_angle",
    "plane_tangent",
    "plane_midplane",
    "plane_perpendicular",
    "plane_two_edges",
    "plane_points",
    "plane_along_path",
)
WORK_OPS = PLANE_OPS + (
    "plane_angle",
    "plane_tangent",
    "plane_midplane",
    "plane_perpendicular",
    "plane_two_edges",
    "plane_points",
    "plane_along_path",
    "plane_axis_point",
    "plane_mid",
    "plane_select",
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

BODY_TARGET_OPS = MODIFY_OPS + (
    "plane_offset", "plane_tangent", "plane_perpendicular", "axis_edge", "sketch"
)

EDITABLE: dict[str, tuple[str, ...]] = {
    "box": ("length", "width", "height"),
    "cylinder": ("radius", "height"),
    "sphere": ("radius",),
    "loft": ("sections",),
    "extrude": ("distance",),
    "revolve": ("outer", "height"),
    "contour": ("distance",),
    "fillet": ("radius",),
    "chamfer": ("distance",),
    "shell": ("distance",),
    "translate": ("offset",),
    "plane_offset": ("reference_mode", "plane_ref", "distance"),
    "plane_angle": ("plane_ref", "axis_mode", "axis_ref", "axis_a", "axis_b", "angle_deg"),
    "plane_tangent": ("point",),
    "plane_midplane": ("plane_a_ref", "plane_b_ref"),
    "plane_perpendicular": ("reference_mode", "plane_ref", "direction_u", "direction_v", "u", "v", "point", "angle_deg"),
    "plane_two_edges": (
        "edge_a_mode", "edge_a_ref", "edge_a_start", "edge_a_end",
        "edge_b_mode", "edge_b_ref", "edge_b_start", "edge_b_end",
    ),
    "plane_points": ("a", "b", "c"),
    "plane_along_path": (
        "path_mode", "axis_ref", "start", "end", "extent_mode",
        "distance", "fraction", "target_point",
    ),
    "sketch_extrude": ("distance",),
    "press_pull": ("distance",),
    "hole": ("diameter", "depth"),
    "pattern_rect": ("count_u", "count_v", "spacing_u", "spacing_v"),
    "pattern_circ": ("count", "angle_deg"),
    "point_xyz": ("origin",),
}

DEFAULT_PARAMS: dict[str, dict[str, Any]] = {
    "box": {"origin": [0.0, 0.0, 0.0], "length": 10.0, "width": 10.0, "height": 10.0},
    "cylinder": {"origin": [0.0, 0.0, 0.0], "radius": 5.0, "height": 10.0},
    "sphere": {"center": [0.0, 0.0, 0.0], "radius": 5.0},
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
    "plane_offset": {"reference_mode": "current", "distance": 2.0},
    "plane_points": {
        "a": [0.0, 0.0, 0.0],
        "b": [10.0, 0.0, 0.0],
        "c": [0.0, 10.0, 0.0],
    },
    "plane_angle": {"plane_ref": "world-xy", "axis_mode": "named", "axis_ref": "world-x", "angle_deg": 30.0},
    "plane_tangent": {"point": [5.0, 0.0, 5.0]},
    "plane_midplane": {"plane_a_ref": "world-xy", "plane_b_ref": "world-xy"},
    "plane_perpendicular": {
        "reference_mode": "plane", "plane_ref": "world-xy",
        "direction_u": 1.0, "direction_v": 0.0, "u": 0.0, "v": 0.0,
    },
    "plane_two_edges": {
        "edge_a_mode": "points", "edge_a_start": [0.0, 0.0, 0.0], "edge_a_end": [10.0, 0.0, 0.0],
        "edge_b_mode": "points", "edge_b_start": [0.0, 0.0, 0.0], "edge_b_end": [0.0, 10.0, 0.0],
    },
    "plane_along_path": {
        "path_mode": "segment", "start": [0.0, 0.0, 0.0], "end": [10.0, 0.0, 0.0],
        "extent_mode": "distance", "distance": 5.0, "fraction": 0.5, "target_point": [5.0, 0.0, 0.0],
    },
    "plane_select": {"plane_ref": "world-xy"},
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
        "vertices": [],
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
    if kind == "vertex":
        vertices = mesh.get("vertices") or []
        if 0 <= ident < len(vertices):
            return {"kind": "vertex", "near": list(vertices[ident]["position"])}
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


def _relative_reference(mesh: dict, kind: str, frame: dict, samples=True, exact=True) -> list:
    bounds = mesh.get("reference_bbox", mesh["bbox"]) if exact else mesh["bbox"]
    low, high = bounds["min"], bounds["max"]
    points = [frame["position"]] if kind == "vertex" else (frame.get("reference_points") if samples else None) or [frame["start"], frame["end"]]
    return [[(point[i]-low[i])/(high[i]-low[i]) if high[i] != low[i] else 0.0 for i in range(3)] for point in points]


def picked_query_from_selection(selection: dict, mesh: dict) -> dict:
    query = query_from_selection(selection, mesh)
    kind = selection.get("kind")
    if kind not in ("edge", "vertex") or query is None:
        raise HistoryReplayError("picked reference requires an available edge or vertex")
    frames = mesh["vertices" if kind == "vertex" else "edge_frames"]
    index = int(selection["id"])
    return {**query, "index": index, "count": len(frames), "bounds": "exact", "relative": _relative_reference(mesh, kind, frames[index])}


def resolve_query(mesh: dict, query: dict | None) -> dict:
    """Match a stored near-point / normal query against the current tessellation."""
    if not query:
        return {}
    kind = query.get("kind")
    near = _vec(query.get("near"))
    normal = query.get("normal")
    nrm = _unit(normal) if normal is not None else None
    if "index" in query:
        frames = mesh.get("vertices" if kind == "vertex" else "edge_frames") or []
        index = query["index"]
        if type(index) is not int or type(query.get("count")) is not int or query["count"] != len(frames) or not 0 <= index < len(frames):
            raise HistoryReplayError("picked reference topology changed or is unavailable; pick the reference again")
        relative = query.get("relative")
        if kind not in ("vertex", "edge") or not isinstance(relative, list) or len(relative) not in ((1,) if kind == "vertex" else (2, 5)):
            raise HistoryReplayError("picked reference requires a normalized geometric query")
        if any(not isinstance(point, (list, tuple)) or len(point) != 3 or
               any(type(value) not in (int, float) or not math.isfinite(value) for value in point) for point in relative):
            raise HistoryReplayError("picked reference coordinates must be finite")
        matches = []
        for frame in frames:
            points = _relative_reference(mesh, kind, frame, samples=len(relative) == 5, exact=query.get("bounds") == "exact")
            if min(max(_dist(a, b) for a, b in zip(points, target)) for target in (relative, relative[::-1])) <= 1e-7:
                matches.append(frame)
        if len(matches) != 1:
            raise HistoryReplayError("picked reference geometry is missing or ambiguous; pick the reference again")
        index = int(matches[0]["id"])
        if kind == "vertex":
            return {"point": list(frames[index]["position"]), "resolved": {"kind": kind, "id": index}}
        if kind == "edge":
            return {"edge_ids": [index], "resolved": {"kind": kind, "id": index}}
        raise HistoryReplayError("picked reference must be an edge or vertex")
    if kind == "vertex":
        vertices = mesh.get("vertices") or []
        if not vertices:
            raise HistoryReplayError("selection query: no vertices to match")
        best = min(vertices, key=lambda vertex: _dist(near, vertex["position"]))
        return {"point": list(best["position"]), "resolved": {"kind": kind, "id": best["id"]}}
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
            plane["id"] = plane["ref"] = plane["name"]
            self.planes[plane["name"]] = plane
            self.planes[kind] = plane
        for kind in ("x", "y", "z"):
            axis = self.safe.work_axis(kind)
            axis["id"] = axis["ref"] = axis["name"]
            self.axes[axis["name"]] = axis
            self.axes[kind] = axis
        origin = self.safe.work_point((0.0, 0.0, 0.0), name="origin")
        self.points["origin"] = origin
        self.plane = self.planes["world-xy"]
        self.axis = self.axes["world-z"]

    def put_plane(self, plane: dict) -> dict:
        ref = plane.get("ref") or plane.get("id")
        if not ref:
            ref = f"plane:{plane.get('name', 'custom')}"
            plane["id"] = plane["ref"] = ref
        name = str(plane.get("name") or ref)
        existing = self.planes.get(name)
        if existing is not None and existing.get("ref") != ref:
            name = f"{name}-{str(ref).split(':')[-1]}"
            plane["name"] = name
        self.planes[str(ref)] = plane
        self.planes[name] = plane
        self.plane = plane
        return plane

    def put_axis(self, axis: dict) -> dict:
        ref = axis.get("ref") or axis.get("id")
        if not ref:
            ref = f"axis:{axis.get('name', 'custom')}"
            axis["id"] = axis["ref"] = ref
        name = str(axis.get("name") or ref)
        existing = self.axes.get(name)
        if existing is not None and existing.get("ref") != ref:
            name = f"{name}-{str(ref).split(':')[-1]}"
            axis["name"] = name
        self.axes[str(ref)] = axis
        self.axes[name] = axis
        self.axis = axis
        return axis

    def put_point(self, point: dict) -> dict:
        self.points[point["name"]] = point
        self.point = point
        return point

    def resolve_plane(self, ref) -> dict:
        if isinstance(ref, dict) and "origin" in ref and "normal" in ref:
            return ref
        if isinstance(ref, str) and ref in self.planes:
            return self.planes[ref]
        raise HistoryReplayError(f"unknown work plane {ref!r}")

    def resolve_axis(self, ref) -> dict:
        if isinstance(ref, dict) and "direction" in ref:
            return ref
        if isinstance(ref, str) and ref in self.axes:
            return self.axes[ref]
        raise HistoryReplayError(f"unknown work axis {ref!r}")

    def select_plane(self, ref) -> dict:
        if not isinstance(ref, str):
            raise HistoryReplayError("plane selection requires a named plane reference")
        self.plane = self.resolve_plane(ref)
        return self.plane

    def resolve_point(self, ref) -> dict:
        if isinstance(ref, dict) and "origin" in ref:
            return ref
        if isinstance(ref, (list, tuple)):
            return self.safe.work_point(ref, name="anon")
        if ref in self.points:
            return self.points[ref]
        raise HistoryReplayError(f"unknown work point {ref!r}")

    def as_dict(self) -> dict:
        def unique_named(items):
            output = {}
            seen = set()
            for item in items.values():
                identity = item.get("ref") or id(item)
                if identity in seen:
                    continue
                seen.add(identity)
                name = str(item.get("name") or identity)
                key = name if name not in output else str(identity)
                output[key] = copy.deepcopy(item)
            return output

        return {
            "planes": unique_named(self.planes),
            "axes": unique_named(self.axes),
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


def _named_reference(value, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise HistoryReplayError(f"{label} must reference a named work feature")
    return value


def _identified_plane(plane: dict, node: "HistoryNode", name: str | None = None) -> dict:
    result = copy.deepcopy(plane)
    result["name"] = str(name or result.get("name") or f"plane-{node.id}")
    result["id"] = result["ref"] = f"plane:{node.id}"
    return result


def _identified_axis(axis: dict, node: "HistoryNode") -> dict:
    result = copy.deepcopy(axis)
    result["id"] = result["ref"] = f"axis:{node.id}"
    return result


def _line_from_params(safe, works: WorkBook, params: dict, prefix: str) -> dict:
    mode = params.get(f"{prefix}_mode", "points")
    if mode == "axis":
        return works.resolve_axis(_named_reference(params.get(f"{prefix}_ref"), f"{prefix} axis"))
    if mode != "points":
        raise HistoryReplayError(f"{prefix} must use named axis or endpoint coordinates")
    try:
        return safe.axis_from_points(
            params.get(f"{prefix}_start"),
            params.get(f"{prefix}_end"),
            name=f"{prefix}-{params.get('name', 'line')}",
        )
    except Exception as exc:
        raise HistoryReplayError(f"{prefix} endpoints are invalid: {exc}") from exc


def run_node(safe, node: "HistoryNode", resolved: dict, body, pre_fillet, works: WorkBook):
    """Execute one node through safe.py only. Work features update ``works``."""
    op = node.op
    p = dict(node.params)
    for slot, value in resolved.get("picked_refs", {}).items():
        if slot in ("a", "b", "c"):
            p[slot], p[f"{slot}_ref"] = value, None
        elif slot == "axis":
            p.update(axis_mode="endpoints", axis_a=value[0], axis_b=value[1])
        elif slot == "path":
            p.update(path_mode="segment", start=value[0], end=value[1])
        else:
            p.update({f"{slot}_mode": "points", f"{slot}_start": value[0], f"{slot}_end": value[1]})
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
    if op == "sphere":
        return safe.sphere(radius=float(p.get("radius", 5.0)), center=_vec(p.get("center") or (0, 0, 0))), None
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
        works.select_plane("world-xy")
        return body, pre_fillet
    if op == "plane_xz":
        works.select_plane("world-xz")
        return body, pre_fillet
    if op == "plane_yz":
        works.select_plane("world-yz")
        return body, pre_fillet
    if op == "plane_offset":
        distance = p.get("distance", 2.0)
        face_id = resolved.get("face_id")
        reference_mode = p.get("reference_mode")
        if reference_mode == "face" or (reference_mode is None and face_id is not None):
            if face_id is None or not isinstance(node.query, dict) or node.query.get("kind") != "face":
                raise HistoryReplayError("offset plane requires a selected planar face")
            if body is None:
                raise HistoryReplayError("face offset plane needs a part")
            nxt = safe.planar_face_work_plane(body, int(face_id), distance)
        elif reference_mode == "plane" or (reference_mode is None and p.get("plane_ref")):
            if not p.get("plane_ref"):
                raise HistoryReplayError("offset plane requires a named reference plane")
            nxt = safe.offset_work_plane(works.resolve_plane(_named_reference(p["plane_ref"], "offset plane")), distance)
        elif reference_mode in (None, "current"):
            nxt = safe.offset_work_plane(plane, distance)
        else:
            raise HistoryReplayError("offset plane reference mode must be plane, face, or current")
        works.put_plane(_identified_plane(nxt, node, p.get("name") or f"plane-offset-{node.id}"))
        return body, pre_fillet
    if op == "plane_points":
        result = safe.plane_from_points(
            _xyz(works, p.get("a_ref") or p.get("a")),
            _xyz(works, p.get("b_ref") or p.get("b"), (10.0, 0.0, 0.0)),
            _xyz(works, p.get("c_ref") or p.get("c"), (0.0, 10.0, 0.0)),
            name=p.get("name") or f"plane-three-points-{node.id}",
        )
        works.put_plane(_identified_plane(result, node, result["name"]))
        return body, pre_fillet
    if op == "plane_angle":
        reference = works.resolve_plane(_named_reference(p.get("plane_ref"), "angle reference plane"))
        axis_mode = p.get("axis_mode", "named")
        if axis_mode == "named":
            axis = works.resolve_axis(_named_reference(p.get("axis_ref"), "angle axis"))
        elif axis_mode == "endpoints":
            axis = safe.axis_from_points(p.get("axis_a"), p.get("axis_b"), name=f"angle-axis-{node.id}")
        else:
            raise HistoryReplayError("angle axis must use a named axis or two endpoints")
        result = safe.plane_at_angle(reference, axis, p.get("angle_deg", 30.0), name=f"plane-angle-{node.id}")
        works.put_plane(_identified_plane(result, node, result["name"]))
        return body, pre_fillet
    if op == "plane_tangent":
        if body is None or not isinstance(node.query, dict) or node.query.get("kind") != "face":
            raise HistoryReplayError("tangent plane requires a selected face")
        face_id = resolved.get("face_id")
        if face_id is None:
            raise HistoryReplayError("tangent plane face query does not resolve")
        result = safe.tangent_plane_on_face(body, int(face_id), p.get("point"), name=f"plane-tangent-{node.id}")
        works.put_plane(_identified_plane(result, node, result["name"]))
        return body, pre_fillet
    if op == "plane_midplane":
        first = works.resolve_plane(_named_reference(p.get("plane_a_ref"), "first midplane reference"))
        second = works.resolve_plane(_named_reference(p.get("plane_b_ref"), "second midplane reference"))
        result = safe.midplane_between_planes(first, second, name=f"plane-midplane-{node.id}")
        works.put_plane(_identified_plane(result, node, result["name"]))
        return body, pre_fillet
    if op == "plane_perpendicular":
        face_id = resolved.get("face_id")
        reference_mode = p.get("reference_mode", "plane")
        if reference_mode == "face":
            if body is None or face_id is None or not isinstance(node.query, dict) or node.query.get("kind") != "face":
                raise HistoryReplayError("perpendicular plane requires a selected face")
            if p.get("point") is not None:
                result = safe.perpendicular_plane_on_face(body, int(face_id), p["point"], p.get("angle_deg", 0.0),
                                                          name=f"plane-perpendicular-{node.id}")
                works.put_plane(_identified_plane(result, node, result["name"]))
                return body, pre_fillet
            reference = safe.planar_face_work_plane(body, int(face_id))
        elif p.get("plane_ref"):
            reference = works.resolve_plane(_named_reference(p["plane_ref"], "perpendicular reference plane"))
        else:
            raise HistoryReplayError("perpendicular plane requires a named plane or planar face")
        result = safe.perpendicular_plane(
            reference,
            (p.get("direction_u", 1.0), p.get("direction_v", 0.0)),
            (p.get("u", 0.0), p.get("v", 0.0)),
            name=f"plane-perpendicular-{node.id}",
        )
        works.put_plane(_identified_plane(result, node, result["name"]))
        return body, pre_fillet
    if op == "plane_two_edges":
        first = _line_from_params(safe, works, p, "edge_a")
        second = _line_from_params(safe, works, p, "edge_b")
        result = safe.plane_through_two_lines(first, second, name=f"plane-two-edges-{node.id}")
        works.put_plane(_identified_plane(result, node, result["name"]))
        return body, pre_fillet
    if op == "plane_along_path":
        if resolved.get("path_edges") is not None:
            result = safe.plane_on_wire(resolved["path_edges"], extent_mode=p.get("extent_mode", "distance"),
                distance=p.get("distance", 5), fraction=p.get("fraction", .5), target_point=p.get("target_point"),
                name=f"plane-along-path-{node.id}")
            works.put_plane(_identified_plane(result, node, result["name"]))
            return body, pre_fillet
        path_mode = p.get("path_mode", "segment")
        if path_mode == "axis":
            axis = works.resolve_axis(_named_reference(p.get("axis_ref"), "path axis"))
            start, direction, end = axis["origin"], axis["direction"], None
        elif path_mode == "segment":
            start, direction, end = p.get("start"), None, p.get("end")
        else:
            raise HistoryReplayError("along path supports a line segment or named axis only")
        result = safe.plane_along_path(
            start,
            direction=direction,
            end=end,
            extent_mode=p.get("extent_mode", "distance"),
            distance=p.get("distance", 5.0),
            fraction=p.get("fraction", 0.5),
            target_point=p.get("target_point"),
            name=f"plane-along-path-{node.id}",
        )
        works.put_plane(_identified_plane(result, node, result["name"]))
        return body, pre_fillet
    if op == "plane_select":
        works.select_plane(p.get("plane_ref"))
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
            _identified_axis(
                safe.axis_from_points(
                    _xyz(works, p.get("a_ref") or p.get("a")),
                    _xyz(works, p.get("b_ref") or p.get("b"), (0.0, 0.0, 10.0)),
                    name=p.get("name") or "axis-pts",
                ),
                node,
            )
        )
        return body, pre_fillet
    if op == "axis_planes":
        works.put_axis(
            _identified_axis(
                safe.axis_from_planes(
                    works.resolve_plane(p.get("a_ref") or "world-xy"),
                    works.resolve_plane(p.get("b_ref") or "world-xz"),
                    name=p.get("name") or "axis-pln",
                ),
                node,
            )
        )
        return body, pre_fillet
    if op == "axis_edge":
        if body is None:
            raise HistoryReplayError("axis_edge needs a part")
        edge_id = (resolved.get("edge_ids") or [0])[0]
        works.put_axis(_identified_axis(
            safe.axis_from_edge(body, int(edge_id), name=p.get("name") or "axis-edge"), node
        ))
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
            plane = works.resolve_plane(_named_reference(p["plane_ref"], "sketch plane"))
        sk = _sketch_doc(p, plane)
        if p.get("plane_ref"):
            sk["plane"] = copy.deepcopy(plane)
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
        snapshot = p.get("sketch") or p
        linked_plane_ref = None
        if p.get("source_sketch_id") and isinstance(snapshot, dict):
            linked_plane_ref = snapshot.get("plane_ref")
        if linked_plane_ref:
            plane = works.resolve_plane(_named_reference(linked_plane_ref, "source sketch plane"))
        elif p.get("plane_ref"):
            plane = works.resolve_plane(_named_reference(p["plane_ref"], "feature plane"))
        sk = _sketch_doc(snapshot, plane)
        sk.setdefault("splines", {})
        sk.setdefault("projected", {})
        if linked_plane_ref or p.get("plane_ref"):
            sk["plane"] = copy.deepcopy(plane)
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
        dependent_indexes = []
        for nid in kept:
            node = self.nodes[nid]
            if node.params.get("path_edges") or node.params.get("sketch_path"):
                dependent_indexes.append(self.order.index(nid))
            if node.params.get("picked_refs"):
                dependent_indexes.append(self.order.index(nid))
                referenced.update(ref.get("body_id") for ref in node.params["picked_refs"].values() if isinstance(ref, dict) and isinstance(ref.get("body_id"), str))
            if node.op == "combine" and isinstance(node.params, dict):
                target = node.params.get("target_body_id")
                tools = node.params.get("tool_body_ids")
                if isinstance(target, str):
                    referenced.add(target)
                if isinstance(tools, list):
                    referenced.update(tool for tool in tools if isinstance(tool, str))
            body_id = node.params.get("body_id") if isinstance(node.params, dict) else None
            if node.query is not None and isinstance(body_id, str):
                referenced.add(body_id)
                dependent_indexes.append(self.order.index(nid))
        indexes = [self.order.index(body_id) for body_id in referenced if body_id in self.order]
        indexes.extend(dependent_indexes)
        if indexes:
            protected = set(self.order[: max(indexes) + 1])
            kept_ids = set(kept) | protected
            kept = [nid for nid in self.order if nid in kept_ids]
        self.nodes = {nid: self.nodes[nid] for nid in kept}
        self.order = kept
        for index, nid in enumerate(kept):
            self.nodes[nid].parents = [] if index == 0 else [kept[index - 1]]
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
            if op not in ALL_OPS:
                raise HistoryReplayError(f"history node {nid!r} has unknown op {op!r}")
            params, query, parents = row.get("params"), row.get("query"), row.get("parents")
            if not isinstance(params, dict):
                raise HistoryReplayError(f"history node {nid!r} params must be an object")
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
        requested_active = self.active_body_id
        bodies: dict[str, Any] = {}
        pre_fillets: dict[str, Any] = {}
        replay_active: str | None = None
        works = WorkBook(self.safe)
        sketches = {}
        for nid in self.order:
            node = self.nodes[nid]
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
                refs = node.params.get("picked_refs", {})
                slots = {"plane_angle": {"axis": "edge"}, "plane_two_edges": {"edge_a": "edge", "edge_b": "edge"},
                         "plane_points": dict.fromkeys(("a", "b", "c"), "vertex"), "plane_along_path": {"path": "edge"}}
                if not isinstance(refs, dict) or any(slot not in slots.get(node.op, {}) for slot in refs):
                    raise HistoryReplayError("invalid construction reference slots")
                picked = {}
                for slot, ref in refs.items():
                    if not isinstance(ref, dict) or not isinstance(ref.get("body_id"), str) or ref["body_id"] not in bodies:
                        raise HistoryReplayError("picked reference body is unavailable")
                    query = ref.get("query")
                    if not isinstance(query, dict) or query.get("kind") != slots[node.op][slot]:
                        raise HistoryReplayError("picked reference has the wrong selection kind")
                    if "index" not in query:
                        raise HistoryReplayError("picked reference requires a captured geometric query")
                    source = bodies[ref["body_id"]]
                    match = resolve_query(self.safe.tessellate(source), query)
                    if node.op == "plane_along_path":
                        resolved["path_edges"] = self.safe.model_path_edges(source, match["edge_ids"])
                    else:
                        picked[slot] = match["point"] if query["kind"] == "vertex" else self.safe.straight_edge_endpoints(source, match["edge_ids"][0])
                resolved["picked_refs"] = picked
                if node.params.get("path_edges") is not None or node.params.get("sketch_path") is not None or (node.op == "plane_along_path" and node.params.get("path_mode") in ("edges", "sketch")):
                    if node.op != "plane_along_path" or "path_edges" in resolved or (node.params.get("path_edges") is not None and node.params.get("sketch_path") is not None):
                        raise HistoryReplayError("conflicting path sources")
                    if node.params.get("path_edges") is not None or node.params.get("path_mode") == "edges":
                        refs = node.params.get("path_edges")
                        if not isinstance(refs, list) or not refs:
                            raise HistoryReplayError("path requires ordered edge references")
                        ids, source_id = [], None
                        for ref in refs:
                            if not isinstance(ref, dict) or not isinstance(ref.get("body_id"), str) or ref["body_id"] not in bodies:
                                raise HistoryReplayError("path source body is unavailable")
                            if source_id is not None and source_id != ref["body_id"]:
                                raise HistoryReplayError("path edges must belong to the same body")
                            source_id = ref["body_id"]
                            query = ref.get("query")
                            if not isinstance(query, dict) or query.get("kind") != "edge" or "index" not in query:
                                raise HistoryReplayError("path requires captured edge queries")
                            ids.extend(resolve_query(self.safe.tessellate(bodies[source_id]), query)["edge_ids"])
                        resolved["path_edges"] = self.safe.model_path_edges(bodies[source_id], ids)
                    else:
                        ref = node.params.get("sketch_path")
                        if not isinstance(ref, dict) or not isinstance(ref.get("sketch_id"), str) or ref["sketch_id"] not in sketches:
                            raise HistoryReplayError("path source sketch is unavailable")
                        sk = sketches[ref["sketch_id"]]
                        ids = ref.get("entity_ids")
                        if not isinstance(ids, list) or not ids or any(not isinstance(i, str) for i in ids) or len(set(ids)) != len(ids):
                            raise HistoryReplayError("sketch path needs distinct ordered entity IDs")
                        frame = sk["plane"]
                        def world(uv):
                            ydir = frame.get("ydir") or self.safe._cross(frame["normal"], frame["xdir"])
                            return [frame["origin"][i] + uv[0]*frame["xdir"][i] + uv[1]*ydir[i] for i in range(3)]
                        entities = []
                        for ident in ids:
                            if ident in sk["lines"]:
                                entities.append({"kind": "line", "points": [world(sk["points"][p]) for p in sk["lines"][ident]]})
                            elif ident in sk["splines"]:
                                entities.append({"kind": "spline", "points": [world(uv) for uv in _sketch.sample_spline_uv(sk, ident)],
                                                 "closed": sk["splines"][ident].get("closed", False)})
                            elif ident in sk["circles"]:
                                circle = sk["circles"][ident]
                                entities.append({"kind": "circle", "center": world(sk["points"][circle["center"]]),
                                                 "normal": frame["normal"], "xdir": frame["xdir"], "radius": circle["r"]})
                            else:
                                raise HistoryReplayError("sketch path entity is unavailable or unsupported")
                        resolved["path_edges"] = self.safe.sketch_path_edges(entities)
                result, pre_fillet = run_node(
                    self.safe,
                    node,
                    resolved,
                    target_body,
                    pre_fillets.get(target_id) if target_id is not None else None,
                    works,
                )
                if node.op == "sketch":
                    sketches[nid] = _sketch_doc(node.params, works.plane)
                    sketches[nid]["plane"] = copy.deepcopy(works.plane)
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
        boxes = [body_mesh.get("bbox") for body_mesh in body_meshes.values() if body_mesh.get("bbox")]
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
        if op == "plane_offset" and "reference_mode" not in params:
            if params.get("plane_ref"):
                params["reference_mode"] = "plane"
            elif isinstance(query, dict) and query.get("kind") == "face":
                params["reference_mode"] = "face"
        elif (
            op == "plane_perpendicular"
            and "reference_mode" not in params
            and isinstance(query, dict)
            and query.get("kind") == "face"
        ):
            params["reference_mode"] = "face"
            params["plane_ref"] = None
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
            self._retain(lambda n: n.op in WORK_OPS)
        elif op in ("sketch_extrude", "sketch_revolve"):
            last_sketch = None
            for nid in reversed(self.order):
                if self.nodes[nid].op == "sketch":
                    last_sketch = nid
                    break
            if "source_sketch_id" in params and params["source_sketch_id"] != last_sketch:
                raise HistoryReplayError("source_sketch_id must reference the latest earlier sketch")
            if not new_body:
                self._retain(lambda n: n.op in WORK_OPS or n.id == last_sketch)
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

    def edit(self, node_id: str, params: dict, query: dict | None = None) -> dict:
        if node_id not in self.nodes:
            raise HistoryReplayError(f"unknown history node {node_id!r}")
        node = self.nodes[node_id]
        if node.op in ("plane_offset", "plane_perpendicular", "plane_tangent") and (
            node.query is not None or query is not None
        ):
            captured_body_id = node.params.get("body_id")
            if query is not None and not isinstance(captured_body_id, str):
                raise HistoryReplayError("construction-plane face rebind requires a captured body")
            if "body_id" in params and params["body_id"] != captured_body_id:
                raise HistoryReplayError("construction-plane face binding cannot change its captured body")
        snap = self._snapshot()
        original = copy.deepcopy(self.nodes[node_id].params)
        merged = copy.deepcopy(self.nodes[node_id].params)
        merged.update(params)
        self.nodes[node_id].params = merged
        try:
            if query is not None:
                self.nodes[node_id].query = copy.deepcopy(query)
            if self.nodes[node_id].op == "sketch":
                self._sync_downstream_sketches(node_id, original, merged)
            self.rebuild()
        except Exception as exc:
            self._restore(snap)
            self.last_error = _exc_text(exc, f"edit {node_id} failed")
            raise HistoryReplayError(self.last_error) from exc
        return self.mesh or empty_mesh()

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
                snapshot = copy.deepcopy(node.params)
                break
            if (
                snapshot is None
                and node.op in ("sketch_extrude", "sketch_revolve")
                and isinstance(node.params.get("sketch"), dict)
            ):
                snapshot = copy.deepcopy(node.params["sketch"])
        if snapshot and snapshot.get("plane_ref"):
            snapshot["plane"] = copy.deepcopy(self.works.resolve_plane(snapshot["plane_ref"]))
        return snapshot

    def sketch_node_id(self) -> str | None:
        for nid in reversed(self.order):
            if self.nodes[nid].op == "sketch":
                return nid
        return None
