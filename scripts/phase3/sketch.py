#!/usr/bin/env python3
"""Work-plane sketch that feeds scripts/phase0/safe.py.

Geometry lives in plane UV. The independent solver in solver.py owns
constraints. Closed loops become curves for extrude_contour / revolve_contour.
"""

from __future__ import annotations

import copy
import importlib.util
import math
import sys
from pathlib import Path

SOLVER_PATH = Path(__file__).resolve().parent / "solver.py"


def _load_solver():
    spec = importlib.util.spec_from_file_location("phase3_solver", SOLVER_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {SOLVER_PATH}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["phase3_solver"] = mod
    spec.loader.exec_module(mod)
    return mod


_solver = _load_solver()
ConstraintSystem = _solver.ConstraintSystem
SolverError = _solver.SolverError

CONSTRAINT_KINDS = (
    "coincident",
    "horizontal",
    "vertical",
    "parallel",
    "tangent",
    "distance",
    "radius",
)


def empty_sketch(plane: dict | None = None) -> dict:
    return {
        "plane": copy.deepcopy(plane) if plane else None,
        "points": {},
        "lines": {},
        "circles": {},
        "constraints": [],
        "_next": 1,
    }


def _nid(sk: dict, prefix: str) -> str:
    nid = f"{prefix}{sk['_next']}"
    sk["_next"] += 1
    return nid


def add_point(sk: dict, x: float, y: float, pid: str | None = None) -> str:
    pid = pid or _nid(sk, "p")
    sk["points"][pid] = [float(x), float(y)]
    return pid


def add_line(sk: dict, a, b, lid: str | None = None) -> str:
    if isinstance(a, (list, tuple)):
        a = add_point(sk, a[0], a[1])
    if isinstance(b, (list, tuple)):
        b = add_point(sk, b[0], b[1])
    lid = lid or _nid(sk, "l")
    sk["lines"][lid] = [a, b]
    return lid


def add_circle(sk: dict, center, radius: float, cid: str | None = None) -> str:
    if isinstance(center, (list, tuple)):
        center = add_point(sk, center[0], center[1])
    cid = cid or _nid(sk, "k")
    sk["circles"][cid] = {"center": center, "r": float(radius)}
    return cid


def add_constraint(sk: dict, kind: str, **kwargs) -> dict:
    if kind not in CONSTRAINT_KINDS:
        raise SolverError(f"unknown constraint {kind!r}")
    row = {"id": kwargs.pop("id", None) or _nid(sk, "c"), "kind": kind, **kwargs}
    sk["constraints"].append(row)
    return row


def to_system(sk: dict) -> ConstraintSystem:
    sys_ = ConstraintSystem()
    for pid, xy in sk["points"].items():
        sys_.add_point(pid, xy[0], xy[1])
    for lid, ends in sk["lines"].items():
        sys_.add_line(lid, ends[0], ends[1])
    for cid, circ in sk["circles"].items():
        sys_.add_circle(cid, circ["center"], circ["r"])
    for con in sk["constraints"]:
        payload = {k: v for k, v in con.items() if k != "kind"}
        sys_.add_constraint(con["kind"], **payload)
    return sys_


def apply_solved(sk: dict, solved: dict) -> dict:
    for pid, xy in solved.get("points", {}).items():
        if pid in sk["points"]:
            sk["points"][pid] = [float(xy[0]), float(xy[1])]
    for cid, circ in solved.get("circles", {}).items():
        if cid in sk["circles"]:
            sk["circles"][cid]["r"] = float(circ["r"])
    return sk


def solve(sk: dict) -> dict:
    sys_ = to_system(sk)
    out = sys_.solve()
    if out["ok"]:
        apply_solved(sk, out)
    return out


def drag(sk: dict, pid: str, u: float, v: float) -> dict:
    sys_ = to_system(sk)
    out = sys_.drag(pid, u, v)
    if out["ok"]:
        apply_solved(sk, out)
    return out


def closed_loop_uv(sk: dict) -> list[list[float]]:
    """Walk a closed polyline from shared line endpoints. Circle-only → sampled."""
    if sk["lines"]:
        adj: dict[str, list[tuple[str, str]]] = {}
        for lid, (a, b) in sk["lines"].items():
            adj.setdefault(a, []).append((b, lid))
            adj.setdefault(b, []).append((a, lid))
        start = next(iter(sk["lines"].values()))[0]
        loop = [start]
        used: set[str] = set()
        cur = start
        while True:
            nxt = None
            for other, lid in adj.get(cur, []):
                if lid in used:
                    continue
                used.add(lid)
                nxt = other
                break
            if nxt is None or nxt == start:
                break
            loop.append(nxt)
            cur = nxt
        if len(loop) < 3:
            raise SolverError("sketch has no closed polyline")
        return [list(sk["points"][pid]) for pid in loop]
    if len(sk["circles"]) == 1:
        circ = next(iter(sk["circles"].values()))
        cx, cy = sk["points"][circ["center"]]
        r = float(circ["r"])
        return [
            [cx + r * math.cos(2 * math.pi * i / 32), cy + r * math.sin(2 * math.pi * i / 32)]
            for i in range(32)
        ]
    raise SolverError("sketch needs a closed loop or a circle")


def rectangle(x: float, y: float, w: float, h: float, *, constrained: bool = True, plane=None) -> dict:
    """Axis-aligned rectangle. Constrained: H/V + two linear dimensions."""
    sk = empty_sketch(plane)
    p0 = add_point(sk, x, y, "p0")
    p1 = add_point(sk, x + w, y, "p1")
    p2 = add_point(sk, x + w, y + h, "p2")
    p3 = add_point(sk, x, y + h, "p3")
    l0 = add_line(sk, p0, p1, "l0")
    l1 = add_line(sk, p1, p2, "l1")
    l2 = add_line(sk, p2, p3, "l2")
    l3 = add_line(sk, p3, p0, "l3")
    if constrained:
        add_constraint(sk, "horizontal", a=l0, id="c_h0")
        add_constraint(sk, "vertical", a=l1, id="c_v1")
        add_constraint(sk, "horizontal", a=l2, id="c_h2")
        add_constraint(sk, "vertical", a=l3, id="c_v3")
        add_constraint(sk, "distance", a=p0, b=p1, value=float(w), id="c_w")
        add_constraint(sk, "distance", a=p0, b=p3, value=float(h), id="c_h")
    return sk


def default_extrude_sketch(plane: dict | None = None) -> dict:
    return rectangle(0.0, 0.0, 8.0, 4.0, constrained=True, plane=plane)


def default_revolve_sketch(plane: dict | None = None) -> dict:
    if plane is None:
        plane = {
            "name": "world-xz",
            "kind": "xz",
            "origin": (0.0, 0.0, 0.0),
            "normal": (0.0, 1.0, 0.0),
            "xdir": (1.0, 0.0, 0.0),
        }
    return rectangle(1.0, 0.0, 2.0, 10.0, constrained=True, plane=plane)


def payload(sk: dict, solved: dict | None = None) -> dict:
    solved = solved or solve(sk)
    return {
        "plane": copy.deepcopy(sk.get("plane")),
        "points": copy.deepcopy(sk["points"]),
        "lines": copy.deepcopy(sk["lines"]),
        "circles": copy.deepcopy(sk["circles"]),
        "constraints": copy.deepcopy(sk["constraints"]),
        "status": solved.get("status"),
        "dof": solved.get("dof"),
        "can_drag": solved.get("can_drag"),
        "ok": solved.get("ok"),
        "diagnosis": solved.get("diagnosis"),
        "residual": solved.get("residual"),
    }
