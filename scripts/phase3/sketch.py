#!/usr/bin/env python3
"""Work-plane sketch that feeds scripts/phase0/safe.py.

Geometry lives in plane UV. The independent solver in solver.py owns
constraints. Closed loops become curves for extrude_contour / revolve_contour.
Splines and projected body edges are first-class sketch entities.
"""

from __future__ import annotations

import copy
import importlib.util
import math
import sys
from pathlib import Path

SOLVER_PATH = Path(__file__).resolve().parent / "solver.py"
SAFE_PATH = Path(__file__).resolve().parent.parent / "phase0" / "safe.py"


def _load_solver():
    spec = importlib.util.spec_from_file_location("phase3_solver", SOLVER_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {SOLVER_PATH}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["phase3_solver"] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_safe():
    spec = importlib.util.spec_from_file_location("phase0_safe_for_sketch", SAFE_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {SAFE_PATH}")
    mod = importlib.util.module_from_spec(spec)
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
        "splines": {},
        "projected": {},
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


def add_spline(
    sk: dict,
    points,
    *,
    closed: bool = False,
    sid: str | None = None,
    samples: int = 32,
) -> str:
    """Cubic-ish polyline spline through UV control points (Catmull-Rom sample)."""
    sk.setdefault("splines", {})
    ids: list[str] = []
    for pt in points:
        if isinstance(pt, (list, tuple)) and len(pt) == 2 and not isinstance(pt[0], str):
            ids.append(add_point(sk, float(pt[0]), float(pt[1])))
        else:
            ids.append(str(pt))
    if len(ids) < 2:
        raise SolverError("spline needs at least two control points")
    sid = sid or _nid(sk, "s")
    sk["splines"][sid] = {
        "points": ids,
        "closed": bool(closed),
        "samples": int(samples),
    }
    return sid


def _world_to_uv(plane: dict, xyz) -> list[float]:
    ox, oy, oz = plane["origin"]
    nx, ny, nz = plane["normal"]
    xx, xy, xz = plane.get("xdir") or (1.0, 0.0, 0.0)
    # ydir = normal × xdir
    yx = ny * xz - nz * xy
    yy = nz * xx - nx * xz
    yz = nx * xy - ny * xx
    yn = math.sqrt(yx * yx + yy * yy + yz * yz) or 1.0
    yx, yy, yz = yx / yn, yy / yn, yz / yn
    dx = float(xyz[0]) - float(ox)
    dy = float(xyz[1]) - float(oy)
    dz = float(xyz[2]) - float(oz)
    return [dx * xx + dy * xy + dz * xz, dx * yx + dy * yy + dz * yz]


def project_edges(
    sk: dict,
    body,
    edge_ids=None,
    plane: dict | None = None,
    *,
    safe=None,
) -> list[str]:
    """Project body edge polylines onto the sketch plane as sketch lines / chains.

    Returns ids of created projected entities (and the lines they own).
    """
    sk.setdefault("projected", {})
    sk.setdefault("lines", {})
    plane = plane or sk.get("plane")
    if plane is None:
        raise SolverError("project_edges needs a sketch plane")
    safe = safe or _load_safe()
    mesh = safe.tessellate(body)
    frames = mesh.get("edge_frames") or []
    edges = mesh.get("edges") or []
    if edge_ids is None:
        edge_ids = list(range(min(4, len(frames))))
    created: list[str] = []
    for eid in edge_ids:
        eid = int(eid)
        if eid < 0 or eid >= len(edges):
            raise SolverError(f"project_edges: edge {eid} out of range")
        poly = edges[eid]
        # edges are flat xyz triples
        pts3 = [(poly[i], poly[i + 1], poly[i + 2]) for i in range(0, len(poly), 3)]
        if len(pts3) < 2:
            continue
        # Decimate to endpoints + mid for short edges; keep denser for long.
        if len(pts3) > 8:
            step = max(1, len(pts3) // 6)
            keep = pts3[::step]
            if keep[-1] != pts3[-1]:
                keep.append(pts3[-1])
            pts3 = keep
        uv_pts = [_world_to_uv(plane, p) for p in pts3]
        line_ids: list[str] = []
        prev = add_point(sk, uv_pts[0][0], uv_pts[0][1])
        for uv in uv_pts[1:]:
            nxt = add_point(sk, uv[0], uv[1])
            lid = add_line(sk, prev, nxt)
            line_ids.append(lid)
            prev = nxt
        pid = _nid(sk, "proj")
        sk["projected"][pid] = {
            "edge_id": eid,
            "lines": line_ids,
            "source": "body-edge",
        }
        created.append(pid)
    return created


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


def _catmull_rom(pts: list[list[float]], samples: int, closed: bool) -> list[list[float]]:
    if len(pts) == 2:
        return [list(pts[0]), list(pts[1])]
    n = len(pts)
    out: list[list[float]] = []

    def at(i: int):
        if closed:
            return pts[i % n]
        return pts[max(0, min(n - 1, i))]

    seg_count = n if closed else n - 1
    per = max(2, samples // max(seg_count, 1))
    for s in range(seg_count):
        p0, p1, p2, p3 = at(s - 1), at(s), at(s + 1), at(s + 2)
        for k in range(per):
            t = k / per
            t2, t3 = t * t, t * t * t
            x = 0.5 * (
                (2 * p1[0])
                + (-p0[0] + p2[0]) * t
                + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2
                + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3
            )
            y = 0.5 * (
                (2 * p1[1])
                + (-p0[1] + p2[1]) * t
                + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2
                + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3
            )
            out.append([x, y])
    out.append(list(at(seg_count if not closed else 0)))
    return out


def sample_spline_uv(sk: dict, sid: str) -> list[list[float]]:
    sp = sk["splines"][sid]
    ctrl = [list(sk["points"][pid]) for pid in sp["points"]]
    return _catmull_rom(ctrl, int(sp.get("samples") or 32), bool(sp.get("closed")))


def closed_loop_uv(sk: dict) -> list[list[float]]:
    """Walk a closed polyline from shared line endpoints, closed spline, or circle."""
    sk.setdefault("splines", {})
    # Prefer a closed spline when present.
    for sid, sp in sk["splines"].items():
        if sp.get("closed"):
            return sample_spline_uv(sk, sid)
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
    if sk["splines"]:
        # Open spline cannot close a solid profile alone.
        sid = next(iter(sk["splines"]))
        pts = sample_spline_uv(sk, sid)
        if len(pts) >= 3 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-6:
            return pts[:-1]
    raise SolverError("sketch needs a closed loop, closed spline, or a circle")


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


def default_spline_sketch(plane: dict | None = None) -> dict:
    """Closed oval-ish spline suitable for extrude_contour."""
    sk = empty_sketch(plane)
    add_spline(
        sk,
        ((0.0, 2.0), (3.0, 0.0), (6.0, 2.0), (3.0, 4.0)),
        closed=True,
        sid="s0",
        samples=48,
    )
    return sk


def payload(sk: dict, solved: dict | None = None) -> dict:
    solved = solved or solve(sk)
    splines = {}
    for sid in (sk.get("splines") or {}):
        splines[sid] = {
            **copy.deepcopy(sk["splines"][sid]),
            "samples_uv": sample_spline_uv(sk, sid),
        }
    return {
        "plane": copy.deepcopy(sk.get("plane")),
        "points": copy.deepcopy(sk["points"]),
        "lines": copy.deepcopy(sk["lines"]),
        "circles": copy.deepcopy(sk["circles"]),
        "splines": splines,
        "projected": copy.deepcopy(sk.get("projected") or {}),
        "constraints": copy.deepcopy(sk["constraints"]),
        "status": solved.get("status"),
        "dof": solved.get("dof"),
        "can_drag": solved.get("can_drag"),
        "ok": solved.get("ok"),
        "diagnosis": solved.get("diagnosis"),
        "residual": solved.get("residual"),
    }
