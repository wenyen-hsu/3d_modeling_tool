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

EDITABLE: dict[str, tuple[str, ...]] = {
    "box": ("length", "width", "height"),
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
    "sweep": ("radius",),
}

# Feature fields that may be a number or an expression referencing document parameters.
EXPR_FIELDS: dict[str, tuple[str, ...]] = {
    "box": ("length", "width", "height"),
    "extrude": ("distance",),
    "revolve": ("outer", "height", "inner"),
    "contour": ("distance",),
    "fillet": ("radius",),
    "chamfer": ("distance",),
    "shell": ("distance",),
    "plane_offset": ("distance",),
    "sketch_extrude": ("distance",),
    "press_pull": ("distance",),
    "hole": ("diameter", "depth"),
    "pattern_rect": ("count_u", "count_v", "spacing_u", "spacing_v"),
    "pattern_circ": ("count", "angle_deg"),
    "sweep": ("radius",),
}
INT_EXPR_FIELDS = frozenset({"count_u", "count_v", "count"})


def _resolve_field(params: dict, key: str, default, env: dict[str, float], *, as_int: bool = False):
    raw = params.get(key, default)
    try:
        return _sketch.resolve_numeric(raw, env, default=default, as_int=as_int)
    except Exception as exc:
        raise HistoryReplayError(f"bad param {key}={raw!r}: {exc}") from exc


def _num(params: dict, key: str, default, env: dict[str, float]) -> float:
    return float(_resolve_field(params, key, default, env, as_int=False))


def _int(params: dict, key: str, default, env: dict[str, float]) -> int:
    return int(_resolve_field(params, key, default, env, as_int=True))

DEFAULT_PARAMS: dict[str, dict[str, Any]] = {
    "box": {"origin": [0.0, 0.0, 0.0], "length": 10.0, "width": 10.0, "height": 10.0},
    "extrude": {
        "size_xy": [2.0, 2.0],
        "direction": [1.0, 0.0, 1.0],
        "distance": 3.0,
    },
    "revolve": {"inner": 0.0, "outer": 2.0, "height": 10.0},
    "sweep": {
        "size_xy": [2.0, 2.0],
        "path": [[0.0, 0.0, 0.0], [0.0, 0.0, 10.0], [10.0, 0.0, 10.0]],
        "profile": "rect",
        "preset": None,
    },
    "loft": {},
    "contour": {"distance": 4.0},
    "boolean": {},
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


def _face_role(normal) -> str | None:
    """Dominant axis role for a planar face (+x/-x/+y/-y/+z/-z), or None."""
    n = _unit(normal)
    axes = (
        ("+x", (1.0, 0.0, 0.0)),
        ("-x", (-1.0, 0.0, 0.0)),
        ("+y", (0.0, 1.0, 0.0)),
        ("-y", (0.0, -1.0, 0.0)),
        ("+z", (0.0, 0.0, 1.0)),
        ("-z", (0.0, 0.0, -1.0)),
    )
    name, axis = max(axes, key=lambda item: _dot(n, item[1]))
    if _dot(n, axis) >= 0.9:
        return name
    return None


def query_from_selection(selection: dict | None, mesh: dict | None) -> dict | None:
    """Turn a current pick into a geometric query. Never store a kernel pointer.

    Face queries keep near + normal + optional axis ``role``. Edge queries keep
    mid + direction so replay can re-find the same semantic entity after
    upstream parameter edits move the geometry.
    """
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
            fr = frames[ident]
            q = {"kind": "edge", "near": list(fr["mid"])}
            if fr.get("direction") is not None:
                q["direction"] = list(_unit(fr["direction"]))
            if fr.get("start") is not None:
                q["start"] = list(fr["start"])
            if fr.get("end") is not None:
                q["end"] = list(fr["end"])
            return q
    if kind == "face":
        frames = mesh.get("face_frames") or []
        if 0 <= ident < len(frames):
            fr = frames[ident]
            q = {
                "kind": "face",
                "near": list(fr["centroid"]),
                "normal": list(fr["normal"]),
            }
            role = _face_role(fr["normal"])
            if role:
                q["role"] = role
            return q
    return None


def resolve_query(mesh: dict, query: dict | None) -> dict:
    """Match a stored semantic / near-point query against the current tessellation."""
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
        want_dir = query.get("direction")
        wdir = _unit(want_dir) if want_dir is not None else None

        def edge_score(fr):
            d = _dist(near, fr["mid"])
            if wdir is None or fr.get("direction") is None:
                return d
            align = abs(_dot(wdir, _unit(fr["direction"])))
            return d + (1.0 - align) * 8.0

        best = min(frames, key=edge_score)
        return {
            "edge_ids": [int(best["id"])],
            "resolved": {"kind": "edge", "id": int(best["id"]), "frame": best},
        }
    if kind == "face":
        frames = mesh.get("face_frames") or []
        if not frames:
            raise HistoryReplayError("selection query: no faces to match")
        role = query.get("role")

        def face_score(fr):
            d = _dist(near, fr["centroid"])
            nscore = 0.0
            if nrm is not None:
                nscore = (1.0 - abs(_dot(nrm, _unit(fr["normal"])))) * 4.0
            role_pen = 0.0
            if role:
                fr_role = _face_role(fr["normal"])
                if fr_role != role:
                    role_pen = 40.0
            return d + nscore + role_pen

        best = min(frames, key=face_score)
        return {
            "face_id": int(best["id"]),
            "point": list(best["centroid"]),
            "normal": list(best["normal"]),
            "resolved": {"kind": "face", "id": int(best["id"]), "frame": best},
        }
    raise HistoryReplayError(f"unknown query kind {kind!r}")


def refresh_query(query: dict | None, resolved: dict) -> dict | None:
    """Update stored near/normal from the matched frame so later edits stay stable."""
    if not query or not resolved.get("resolved"):
        return query
    frame = (resolved.get("resolved") or {}).get("frame")
    if not frame:
        return query
    updated = dict(query)
    kind = updated.get("kind")
    if kind == "edge":
        updated["near"] = list(frame["mid"])
        if frame.get("direction") is not None:
            updated["direction"] = list(_unit(frame["direction"]))
        if frame.get("start") is not None:
            updated["start"] = list(frame["start"])
        if frame.get("end") is not None:
            updated["end"] = list(frame["end"])
    elif kind == "face":
        updated["near"] = list(frame["centroid"])
        updated["normal"] = list(frame["normal"])
        role = _face_role(frame["normal"])
        if role:
            updated["role"] = role
    return updated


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


def run_node(
    safe,
    node: "HistoryNode",
    resolved: dict,
    body,
    pre_fillet,
    works: WorkBook,
    env: dict[str, float] | None = None,
):
    """Execute one node through safe.py only. Work features update ``works``."""
    op = node.op
    p = node.params
    env = env or {}
    plane = works.plane
    if op == "box":
        origin = _vec(p.get("origin") or (0.0, 0.0, 0.0))
        return safe.box(
            origin,
            _num(p, "length", 10.0, env),
            _num(p, "width", 10.0, env),
            _num(p, "height", 10.0, env),
        ), None
    if op == "extrude":
        size = tuple(p.get("size_xy") or (2.0, 2.0))
        if p.get("axis_ref"):
            direction = _vec(works.resolve_axis(p["axis_ref"])["direction"])
        else:
            direction = _vec(p.get("direction") or (1.0, 0.0, 1.0))
        return safe.extrude(size, direction, _num(p, "distance", 3.0, env)), None
    if op == "revolve":
        return (
            safe.revolve(
                inner=_num(p, "inner", 0.0, env),
                outer=_num(p, "outer", 2.0, env),
                height=_num(p, "height", 10.0, env),
            ),
            None,
        )
    if op == "sweep":
        size = p.get("size_xy") or (2.0, 2.0)
        path = p.get("path")
        radius = p.get("radius")
        if radius is not None and not isinstance(radius, (int, float)):
            radius = _num(p, "radius", 1.0, env)
        elif radius is not None:
            radius = float(radius)
        return (
            safe.sweep(
                (float(size[0]), float(size[1])),
                path,
                profile=str(p.get("profile") or "rect"),
                radius=radius,
                preset=p.get("preset"),
                transition=str(p.get("transition") or "right"),
            ),
            None,
        )
    if op == "loft":
        return safe.loft(p.get("sections")), None
    if op == "contour":
        used = p.get("plane") or (works.resolve_plane(p["plane_ref"]) if p.get("plane_ref") else plane)
        direction = None
        if p.get("axis_ref"):
            direction = works.resolve_axis(p["axis_ref"])["direction"]
        return (
            safe.extrude_contour(
                distance=_num(p, "distance", 4.0, env),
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
        radius = _num(p, "radius", 1.0, env)
        ids = resolved.get("edge_ids") or []
        if ids:
            return safe.fillet_by_ids(body, ids, radius=radius), kept
        return safe.fillet_own_edges(body, radius=radius), kept
    if op == "chamfer":
        if body is None:
            raise HistoryReplayError("chamfer needs a part")
        distance = _num(p, "distance", 1.0, env)
        ids = resolved.get("edge_ids") or []
        if ids:
            return safe.chamfer_by_ids(body, ids, distance=distance), pre_fillet
        return safe.chamfer_own_edges(body, distance=distance), pre_fillet
    if op == "shell":
        if body is None:
            raise HistoryReplayError("shell needs a part")
        return safe.shell(body, _num(p, "distance", -1.0, env)), pre_fillet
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
        return safe.press_pull(body, point, normal, _num(p, "distance", 2.0, env)), pre_fillet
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
                diameter=_num(p, "diameter", 4.0, env),
                depth=_num(p, "depth", 10.0, env),
            ),
            pre_fillet,
        )
    if op == "pattern_rect":
        if body is None:
            raise HistoryReplayError("pattern_rect needs a part")
        return (
            safe.pattern_rectangular(
                body,
                count_u=_int(p, "count_u", 3, env),
                count_v=_int(p, "count_v", 2, env),
                spacing_u=_num(p, "spacing_u", 12.0, env),
                spacing_v=_num(p, "spacing_v", 12.0, env),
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
                count=_int(p, "count", 4, env),
                angle_deg=_num(p, "angle_deg", 360.0, env),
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
        distance = _num(p, "distance", 2.0, env)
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
        keys = (
            "points",
            "lines",
            "circles",
            "arcs",
            "splines",
            "projected",
            "construction",
            "variables",
            "constraints",
        )
        node.params.update({k: copy.deepcopy(sk[k]) for k in keys if k in sk})
        if sk.get("_variables_eval") is not None:
            node.params["_variables_eval"] = copy.deepcopy(sk["_variables_eval"])
        node.params["_solved"] = {
            k: solved.get(k)
            for k in ("status", "dof", "can_drag", "ok", "diagnosis", "conflicts", "residual")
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
        sk.setdefault("arcs", {})
        sk.setdefault("construction", [])
        sk.setdefault("variables", {})
        if p.get("plane_ref"):
            sk["plane"] = plane
        # Document parameters seed sketch equations when names overlap.
        if env:
            merged = dict(sk.get("variables") or {})
            for name, value in env.items():
                if name not in merged:
                    merged[name] = {"value": float(value)}
            sk["variables"] = merged
        solved = _sketch.solve(sk)
        if solved["status"] == "overconstrained":
            conflicts = solved.get("conflicts") or []
            detail = solved.get("diagnosis") or "sketch over-constrained"
            if conflicts and "over-constrained:" not in str(detail):
                detail = f"over-constrained: {', '.join(conflicts)}"
            raise HistoryReplayError(detail)
        pts = _sketch.closed_loop_uv(sk)
        used = sk.get("plane") or plane
        if op == "sketch_extrude":
            direction = None
            if p.get("axis_ref"):
                direction = works.resolve_axis(p["axis_ref"])["direction"]
            return (
                safe.extrude_contour(pts, _num(p, "distance", 4.0, env), used, direction=direction),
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
        sk.setdefault("arcs", {})
        sk.setdefault("splines", {})
        sk.setdefault("projected", {})
        sk.setdefault("construction", [])
        sk.setdefault("variables", {})
        sk.setdefault("constraints", [])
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
    """Single-part command DAG. Roots have no parents; replay is root → tips."""

    def __init__(self, safe=None):
        self.safe = safe or _load_safe()
        self.nodes: dict[str, HistoryNode] = {}
        self.order: list[str] = []
        self._next_id = 1
        self.body = None
        self.works = WorkBook(self.safe)
        self.plane = self.works.plane
        self.axis = self.works.axis
        self.point = self.works.point
        self.mesh: dict | None = None
        self.selection: dict | None = None
        self.last_error: str | None = None
        self.failed_at: dict | None = None
        self._pre_fillet = None
        # Document-level user parameters (Fusion-style parameter table).
        self.parameters: dict[str, dict] = {}

    def _new_id(self) -> str:
        nid = f"n{self._next_id}"
        self._next_id += 1
        return nid

    def _retain(self, pred) -> None:
        kept = [nid for nid in self.order if pred(self.nodes[nid])]
        self.nodes = {nid: self.nodes[nid] for nid in kept}
        self.order = kept
        self.selection = None

    def to_list(self) -> list[dict]:
        rows = []
        for nid in self.order:
            row = self.nodes[nid].as_dict()
            if self.failed_at and self.failed_at.get("id") == nid:
                row["failed"] = True
            rows.append(row)
        return rows

    def _snapshot(self) -> dict:
        return {
            "nodes": copy.deepcopy(self.nodes),
            "order": list(self.order),
            "next_id": self._next_id,
            "body": self.body,
            "plane": copy.deepcopy(self.plane),
            "axis": copy.deepcopy(self.axis),
            "point": copy.deepcopy(self.point),
            "mesh": copy.deepcopy(self.mesh),
            "selection": copy.deepcopy(self.selection),
            "pre_fillet": self._pre_fillet,
            "last_error": self.last_error,
            "failed_at": copy.deepcopy(self.failed_at),
            "works": self.works,
            "parameters": copy.deepcopy(self.parameters),
        }

    def _restore(self, snap: dict) -> None:
        self.nodes = snap["nodes"]
        self.order = snap["order"]
        self._next_id = snap["next_id"]
        self.body = snap["body"]
        self.plane = snap["plane"]
        self.axis = snap.get("axis") or self.safe.work_axis("z")
        self.point = snap.get("point") or self.safe.work_point((0.0, 0.0, 0.0), name="origin")
        self.mesh = snap["mesh"]
        self.selection = snap["selection"]
        self._pre_fillet = snap["pre_fillet"]
        if "works" in snap and snap["works"] is not None:
            self.works = snap["works"]
        if "parameters" in snap:
            self.parameters = snap["parameters"]

    def eval_parameters(self) -> dict[str, float]:
        try:
            return _sketch.eval_specs(self.parameters)
        except Exception as exc:
            raise HistoryReplayError(f"parameter table: {exc}") from exc

    def parameters_payload(self) -> dict:
        evaluated = {}
        err = None
        try:
            evaluated = self.eval_parameters()
        except Exception as exc:
            err = str(exc)
        rows = []
        for name in sorted(self.parameters):
            spec = copy.deepcopy(self.parameters[name])
            rows.append(
                {
                    "name": name,
                    "value": spec.get("value"),
                    "expr": spec.get("expr"),
                    "evaluated": evaluated.get(name),
                }
            )
        return {"parameters": rows, "parameters_eval": evaluated, "parameters_error": err}

    def set_parameter(
        self,
        name: str,
        value: float | None = None,
        expr: str | None = None,
        *,
        rebuild: bool = True,
    ) -> dict:
        name = str(name).strip()
        if not _sketch._VAR_NAME.match(name):
            raise HistoryReplayError(f"bad parameter name {name!r}")
        if expr is not None and value is not None:
            raise HistoryReplayError("parameter takes value or expr, not both")
        if expr is None and value is None:
            raise HistoryReplayError("parameter needs value or expr")
        snap = self._snapshot()
        row: dict = {}
        if expr is not None:
            row["expr"] = str(expr).strip()
        else:
            row["value"] = float(value)
        self.parameters[name] = row
        if not rebuild:
            return self.mesh or empty_mesh()
        try:
            self.rebuild()
        except Exception as exc:
            failed_at = self.failed_at
            err = _exc_text(exc, f"set parameter {name} failed")
            self._restore(snap)
            self.last_error = err
            self.failed_at = failed_at
            raise HistoryReplayError(self.last_error) from exc
        return self.mesh or empty_mesh()

    def rename_parameter(self, old: str, new: str) -> dict:
        old = str(old).strip()
        new = str(new).strip()
        if old not in self.parameters:
            raise HistoryReplayError(f"unknown parameter {old!r}")
        if not _sketch._VAR_NAME.match(new):
            raise HistoryReplayError(f"bad parameter name {new!r}")
        if new != old and new in self.parameters:
            raise HistoryReplayError(f"parameter {new!r} already exists")
        snap = self._snapshot()
        spec = self.parameters.pop(old)
        self.parameters[new] = spec
        # Rewrite expressions in other parameters and feature fields.
        for name, row in list(self.parameters.items()):
            if name == new:
                continue
            if "expr" in row and isinstance(row["expr"], str):
                row["expr"] = _sketch.rename_in_expr(row["expr"], old, new)
        for nid in self.order:
            node = self.nodes[nid]
            fields = EXPR_FIELDS.get(node.op, ())
            for key in fields:
                raw = node.params.get(key)
                if isinstance(raw, str):
                    node.params[key] = _sketch.rename_in_expr(raw, old, new)
        try:
            self.rebuild()
        except Exception as exc:
            failed_at = self.failed_at
            err = _exc_text(exc, f"rename parameter {old}->{new} failed")
            self._restore(snap)
            self.last_error = err
            self.failed_at = failed_at
            raise HistoryReplayError(self.last_error) from exc
        return self.mesh or empty_mesh()

    def delete_parameter(self, name: str) -> dict:
        name = str(name).strip()
        if name not in self.parameters:
            raise HistoryReplayError(f"unknown parameter {name!r}")
        snap = self._snapshot()
        del self.parameters[name]
        try:
            self.rebuild()
        except Exception as exc:
            failed_at = self.failed_at
            err = _exc_text(exc, f"delete parameter {name} failed")
            self._restore(snap)
            self.last_error = err
            self.failed_at = failed_at
            raise HistoryReplayError(self.last_error) from exc
        return self.mesh or empty_mesh()

    def _commit_prefix(self, body, pre_fillet, works) -> None:
        """Keep last-good body/mesh as replay advances (stop-at-failure support)."""
        self.body = body
        self.works = works
        self.plane = works.plane
        self.axis = works.axis
        self.point = works.point
        self._pre_fillet = pre_fillet
        self.mesh = empty_mesh() if body is None else self.safe.tessellate(body)

    def rebuild(self) -> dict:
        """Replay the timeline from the root.

        On success, clears ``last_error`` / ``failed_at``. On failure, stops at
        the failing node, leaves the last successful prefix body in place, and
        records ``failed_at``. Callers that snapshot (``add`` / ``edit``) may
        still restore the pre-attempt graph afterward — that is the product
        last-good behavior.
        """
        body = None
        pre_fillet = None
        works = WorkBook(self.safe)
        self.failed_at = None
        env = self.eval_parameters()
        for nid in self.order:
            node = self.nodes[nid]
            resolved: dict = {}
            try:
                if node.query and body is not None:
                    mesh_now = self.safe.tessellate(body)
                    resolved = resolve_query(mesh_now, node.query)
                    refreshed = refresh_query(node.query, resolved)
                    if refreshed is not None:
                        node.query = refreshed
                body, pre_fillet = run_node(
                    self.safe, node, resolved, body, pre_fillet, works, env=env
                )
                self._commit_prefix(body, pre_fillet, works)
            except HistoryReplayError as exc:
                self.failed_at = {"id": nid, "op": node.op}
                self.last_error = _exc_text(exc, f"replay failed at {node.op} ({nid})")
                raise HistoryReplayError(self.last_error) from exc
            except Exception as exc:
                self.failed_at = {"id": nid, "op": node.op}
                self.last_error = _exc_text(exc, f"replay failed at {node.op} ({nid})")
                raise HistoryReplayError(self.last_error) from exc
        self.last_error = None
        self.failed_at = None
        return self.mesh or empty_mesh()

    def add(self, op: str, params: dict | None = None, query: dict | None = None) -> HistoryNode:
        if op not in ALL_OPS:
            raise HistoryReplayError(f"unknown op {op!r}")
        snap = self._snapshot()
        if op == "sketch":
            # Keep the solid + work features so Project Edges can see the part.
            # Drop prior sketches / sketch features only.
            self._retain(
                lambda n: n.op not in ("sketch", "sketch_extrude", "sketch_revolve")
            )
        elif op in CREATE_OPS and op not in ("sketch_extrude", "sketch_revolve"):
            self._retain(lambda n: n.op in WORK_OPS)
        elif op in ("sketch_extrude", "sketch_revolve"):
            last_sketch = None
            for nid in reversed(self.order):
                if self.nodes[nid].op == "sketch":
                    last_sketch = nid
                    break
            self._retain(lambda n: n.op in WORK_OPS or n.id == last_sketch)
            if last_sketch and (params is None or "sketch" not in params):
                params = dict(params or {})
                params["sketch"] = copy.deepcopy(self.nodes[last_sketch].params)
        node = HistoryNode(
            id=self._new_id(),
            op=op,
            params=default_params(op, params),
            query=copy.deepcopy(query),
            parents=[self.order[-1]] if self.order else [],
        )
        self.nodes[node.id] = node
        self.order.append(node.id)
        try:
            self.rebuild()
        except Exception as exc:
            failed_at = self.failed_at
            err = _exc_text(exc, f"apply {op} failed")
            self._restore(snap)
            self.last_error = err
            self.failed_at = failed_at or {"id": node.id, "op": op}
            raise HistoryReplayError(self.last_error) from exc
        return node

    def edit(self, node_id: str, params: dict) -> dict:
        """Change a committed feature's parameters and replay from the root.

        On failure: restore the last-good graph (params + body), keep
        ``last_error`` / ``failed_at`` pointing at the step that stopped.
        """
        if node_id not in self.nodes:
            raise HistoryReplayError(f"unknown history node {node_id!r}")
        snap = self._snapshot()
        merged = copy.deepcopy(self.nodes[node_id].params)
        merged.update(params)
        self.nodes[node_id].params = merged
        # Sketch edits must refresh dependent extrude/revolve copies so
        # equation variables and constraint changes replay the solid.
        if self.nodes[node_id].op == "sketch":
            for nid in self.order:
                dep = self.nodes[nid]
                if dep.op in ("sketch_extrude", "sketch_revolve"):
                    dep.params = dict(dep.params)
                    dep.params["sketch"] = copy.deepcopy(merged)
        try:
            self.rebuild()
        except Exception as exc:
            failed_at = self.failed_at
            err = _exc_text(exc, f"edit {node_id} failed")
            self._restore(snap)
            self.last_error = err
            self.failed_at = failed_at
            raise HistoryReplayError(self.last_error) from exc
        return self.mesh or empty_mesh()

    def reset(self) -> dict:
        self.nodes = {}
        self.order = []
        self.selection = None
        self.last_error = None
        self.failed_at = None
        self.parameters = {}
        self.add("box")
        return self.mesh or empty_mesh()

    def export_session(self) -> dict:
        """Serialize the command timeline (not a Fusion .f3d / B-Rep dump)."""
        history = []
        for nid in self.order:
            node = self.nodes[nid]
            history.append(
                {
                    "id": node.id,
                    "op": node.op,
                    "params": copy.deepcopy(node.params),
                    "query": copy.deepcopy(node.query),
                    "parents": list(node.parents),
                }
            )
        return {
            "format": "3d_modeling_tool.session",
            "version": 1,
            "history": history,
            "parameters": copy.deepcopy(self.parameters),
            "selection": copy.deepcopy(self.selection),
            "next_id": self._next_id,
        }

    def load_session(self, data: dict) -> dict:
        """Rebuild the DAG from an exported session. Solids come from replay only."""
        if not isinstance(data, dict):
            raise HistoryReplayError("session data must be an object")
        history = data.get("history")
        if not isinstance(history, list) or not history:
            raise HistoryReplayError("session needs a non-empty history list")
        self.nodes = {}
        self.order = []
        self.selection = copy.deepcopy(data.get("selection"))
        self.last_error = None
        self.failed_at = None
        params_in = data.get("parameters") or {}
        if not isinstance(params_in, dict):
            raise HistoryReplayError("session parameters must be an object")
        self.parameters = copy.deepcopy(params_in)
        max_n = 0
        for row in history:
            if not isinstance(row, dict) or "op" not in row:
                raise HistoryReplayError("session history row missing op")
            op = str(row["op"])
            if op not in ALL_OPS:
                raise HistoryReplayError(f"session unknown op {op!r}")
            nid = str(row.get("id") or self._new_id())
            if nid.startswith("n"):
                try:
                    max_n = max(max_n, int(nid[1:]))
                except ValueError:
                    pass
            node = HistoryNode(
                id=nid,
                op=op,
                params=copy.deepcopy(row.get("params") or {}),
                query=copy.deepcopy(row.get("query")),
                parents=list(row.get("parents") or []),
            )
            self.nodes[nid] = node
            self.order.append(nid)
        self._next_id = int(data.get("next_id") or (max_n + 1))
        if self._next_id <= max_n:
            self._next_id = max_n + 1
        self.rebuild()
        return self.mesh or empty_mesh()

    def current_sketch(self) -> dict | None:
        for nid in reversed(self.order):
            node = self.nodes[nid]
            if node.op == "sketch":
                return copy.deepcopy(node.params)
            if node.op in ("sketch_extrude", "sketch_revolve") and node.params.get("sketch"):
                return copy.deepcopy(node.params["sketch"])
        return None

    def sketch_node_id(self) -> str | None:
        for nid in reversed(self.order):
            if self.nodes[nid].op == "sketch":
                return nid
        return None
