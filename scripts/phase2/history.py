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
    "contour",
    "boolean",
    "mirror",
    "sketch_extrude",
    "sketch_revolve",
)
SKETCH_OPS = ("sketch",)
MODIFY_OPS = (
    "fillet",
    "shell",
    "planar_cut",
    "translate",
    "unfillet_recognized",
    "unfillet_replay",
)
PLANE_OPS = ("plane_xy", "plane_xz", "plane_yz", "plane_offset")
ALL_OPS = CREATE_OPS + MODIFY_OPS + PLANE_OPS + SKETCH_OPS

EDITABLE: dict[str, tuple[str, ...]] = {
    "box": ("length", "width", "height"),
    "extrude": ("distance",),
    "revolve": ("outer", "height"),
    "contour": ("distance",),
    "fillet": ("radius",),
    "shell": ("distance",),
    "translate": ("offset",),
    "plane_offset": ("distance",),
    "sketch_extrude": ("distance",),
}

DEFAULT_PARAMS: dict[str, dict[str, Any]] = {
    "box": {"origin": [0.0, 0.0, 0.0], "length": 10.0, "width": 10.0, "height": 10.0},
    "extrude": {
        "size_xy": [2.0, 2.0],
        "direction": [1.0, 0.0, 1.0],
        "distance": 3.0,
    },
    "revolve": {"inner": 0.0, "outer": 2.0, "height": 10.0},
    "sweep": {},
    "contour": {"distance": 4.0},
    "boolean": {},
    "mirror": {},
    "fillet": {"radius": 1.0},
    "shell": {"distance": -1.0},
    "planar_cut": {"point": [5.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0]},
    "translate": {"offset": [5.0, 0.0, 0.0]},
    "unfillet_recognized": {},
    "unfillet_replay": {},
    "plane_xy": {},
    "plane_xz": {},
    "plane_yz": {},
    "plane_offset": {"distance": 2.0},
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


def run_node(safe, node: "HistoryNode", resolved: dict, body, pre_fillet, plane):
    """Execute one node through safe.py only."""
    op = node.op
    p = node.params
    if op == "box":
        origin = _vec(p.get("origin") or (0.0, 0.0, 0.0))
        return (
            safe.box(
                origin,
                float(p.get("length", 10.0)),
                float(p.get("width", 10.0)),
                float(p.get("height", 10.0)),
            ),
            None,
            plane,
        )
    if op == "extrude":
        size = tuple(p.get("size_xy") or (2.0, 2.0))
        direction = _vec(p.get("direction") or (1.0, 0.0, 1.0))
        return safe.extrude(size, direction, float(p.get("distance", 3.0))), None, plane
    if op == "revolve":
        return (
            safe.revolve(
                inner=float(p.get("inner", 0.0)),
                outer=float(p.get("outer", 2.0)),
                height=float(p.get("height", 10.0)),
            ),
            None,
            plane,
        )
    if op == "sweep":
        return safe.sweep(), None, plane
    if op == "contour":
        used = p.get("plane") or plane
        return (
            safe.extrude_contour(distance=float(p.get("distance", 4.0)), plane=used),
            None,
            plane,
        )
    if op == "boolean":
        slab = safe.box((0.0, 0.0, 0.0), 20.0, 20.0, 10.0)
        hole = safe.cylinder((10.0, 10.0, 0.0), 2.0, 10.0)
        return safe.boolean_difference(slab, hole), None, plane
    if op == "mirror":
        return (
            safe.mirror_union(
                safe.official_symmetric_part(), (0.0, 0.0, 0.0), (1.0, 0.0, 0.0)
            ),
            None,
            plane,
        )
    if op == "fillet":
        if body is None:
            raise HistoryReplayError("fillet needs a part")
        kept = body.copy()
        radius = float(p.get("radius", 1.0))
        ids = resolved.get("edge_ids") or []
        if ids:
            return safe.fillet_by_ids(body, ids, radius=radius), kept, plane
        return safe.fillet_own_edges(body, radius=radius), kept, plane
    if op == "shell":
        if body is None:
            raise HistoryReplayError("shell needs a part")
        return safe.shell(body, float(p.get("distance", -1.0))), pre_fillet, plane
    if op == "planar_cut":
        if body is None:
            raise HistoryReplayError("planar_cut needs a part")
        point = tuple(resolved.get("point") or p.get("point") or (5.0, 0.0, 0.0))
        normal = tuple(resolved.get("normal") or p.get("normal") or (1.0, 0.0, 0.0))
        return safe.planar_cut(body, point, normal), pre_fillet, plane
    if op == "translate":
        if body is None:
            raise HistoryReplayError("translate needs a part")
        offset = _vec(p.get("offset") or (5.0, 0.0, 0.0))
        return safe.translate(body, offset), pre_fillet, plane
    if op == "unfillet_recognized":
        if body is None:
            raise HistoryReplayError("unfillet needs a part")
        return safe.remove_recognized_fillets(body), None, plane
    if op == "unfillet_replay":
        return safe.replay_unfillet(pre_fillet), None, plane
    if op == "plane_xy":
        return body, pre_fillet, safe.work_plane("xy")
    if op == "plane_xz":
        return body, pre_fillet, safe.work_plane("xz")
    if op == "plane_yz":
        return body, pre_fillet, safe.work_plane("yz")
    if op == "plane_offset":
        if body is None:
            raise HistoryReplayError("offset plane needs a part")
        distance = float(p.get("distance") or 2.0)
        face_id = resolved.get("face_id")
        if face_id is None:
            nxt = safe.offset_work_plane(plane, distance)
        else:
            nxt = safe.face_work_plane(body, int(face_id), distance)
        return body, pre_fillet, nxt
    if op == "sketch":
        sk = _sketch_doc(p, plane)
        solved = _sketch.solve(sk)
        node.params.update({k: copy.deepcopy(sk[k]) for k in ("points", "lines", "circles", "constraints") if k in sk})
        node.params["_solved"] = {k: solved.get(k) for k in ("status", "dof", "can_drag", "ok", "diagnosis", "residual")}
        used = sk.get("plane") or plane
        return body, pre_fillet, used
    if op in ("sketch_extrude", "sketch_revolve"):
        sk = _sketch_doc(p.get("sketch") or p, plane)
        solved = _sketch.solve(sk)
        if solved["status"] == "overconstrained":
            raise HistoryReplayError(solved.get("diagnosis") or "sketch over-constrained")
        pts = _sketch.closed_loop_uv(sk)
        used = sk.get("plane") or plane
        if op == "sketch_extrude":
            return (
                safe.extrude_contour(pts, float(p.get("distance", 4.0)), used),
                None,
                used,
            )
        if used is None or used.get("kind") == "xy":
            used = safe.work_plane("xz")
            sk["plane"] = used
        return safe.revolve_contour(pts, used), None, used
    raise HistoryReplayError(f"unknown op {op!r}")


def _sketch_doc(raw, plane) -> dict:
    if isinstance(raw, dict) and raw.get("points"):
        sk = copy.deepcopy(raw)
        sk.setdefault("plane", copy.deepcopy(plane))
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
        self.plane = self.safe.work_plane("xy")
        self.mesh: dict | None = None
        self.selection: dict | None = None
        self.last_error: str | None = None
        self._pre_fillet = None

    def _new_id(self) -> str:
        nid = f"n{self._next_id}"
        self._next_id += 1
        return nid

    def to_list(self) -> list[dict]:
        return [self.nodes[nid].as_dict() for nid in self.order]

    def _snapshot(self) -> dict:
        return {
            "nodes": copy.deepcopy(self.nodes),
            "order": list(self.order),
            "next_id": self._next_id,
            "body": self.body,
            "plane": copy.deepcopy(self.plane),
            "mesh": copy.deepcopy(self.mesh),
            "selection": copy.deepcopy(self.selection),
            "pre_fillet": self._pre_fillet,
            "last_error": self.last_error,
        }

    def _restore(self, snap: dict) -> None:
        self.nodes = snap["nodes"]
        self.order = snap["order"]
        self._next_id = snap["next_id"]
        self.body = snap["body"]
        self.plane = snap["plane"]
        self.mesh = snap["mesh"]
        self.selection = snap["selection"]
        self._pre_fillet = snap["pre_fillet"]

    def rebuild(self) -> dict:
        body = None
        pre_fillet = None
        plane = self.safe.work_plane("xy")
        for nid in self.order:
            node = self.nodes[nid]
            resolved: dict = {}
            try:
                if node.query and body is not None:
                    resolved = resolve_query(self.safe.tessellate(body), node.query)
                body, pre_fillet, plane = run_node(
                    self.safe, node, resolved, body, pre_fillet, plane
                )
            except HistoryReplayError:
                raise
            except Exception as exc:
                raise HistoryReplayError(
                    _exc_text(exc, f"replay failed at {node.op} ({nid})")
                ) from exc
        self.body = body
        self.plane = plane
        self._pre_fillet = pre_fillet
        self.mesh = empty_mesh() if body is None else self.safe.tessellate(body)
        self.last_error = None
        return self.mesh

    def add(self, op: str, params: dict | None = None, query: dict | None = None) -> HistoryNode:
        if op not in ALL_OPS:
            raise HistoryReplayError(f"unknown op {op!r}")
        snap = self._snapshot()
        if op == "sketch" or (op in CREATE_OPS and op not in ("sketch_extrude", "sketch_revolve")):
            self.nodes = {}
            self.order = []
            self.selection = None
        elif op in ("sketch_extrude", "sketch_revolve"):
            kept = [nid for nid in self.order if self.nodes[nid].op == "sketch"]
            if kept:
                last = kept[-1]
                self.nodes = {last: self.nodes[last]}
                self.order = [last]
                self.selection = None
                if params is None or "sketch" not in params:
                    params = dict(params or {})
                    params["sketch"] = copy.deepcopy(self.nodes[last].params)
            else:
                self.nodes = {}
                self.order = []
                self.selection = None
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
            self._restore(snap)
            self.last_error = _exc_text(exc, f"apply {op} failed")
            raise HistoryReplayError(self.last_error) from exc
        return node

    def edit(self, node_id: str, params: dict) -> dict:
        if node_id not in self.nodes:
            raise HistoryReplayError(f"unknown history node {node_id!r}")
        snap = self._snapshot()
        merged = copy.deepcopy(self.nodes[node_id].params)
        merged.update(params)
        self.nodes[node_id].params = merged
        try:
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
        self.last_error = None
        self.add("box")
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
