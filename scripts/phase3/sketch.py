#!/usr/bin/env python3
"""Work-plane sketch that feeds scripts/phase0/safe.py.

Geometry lives in plane UV. The independent solver in solver.py owns
constraints. Closed loops become curves for extrude_contour / revolve_contour.
Splines, arcs, rectangles, polygons, projected edges, construction geometry,
and named equation variables are first-class sketch entities.
"""

from __future__ import annotations

import ast
import copy
import importlib.util
import math
import operator
import re
import sys
from pathlib import Path

SOLVER_PATH = Path(__file__).resolve().parent / "solver.py"
SAFE_PATH = Path(__file__).resolve().parent.parent / "phase0" / "safe.py"

_VAR_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SAFE_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
}
_SAFE_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}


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
        "arcs": {},
        "splines": {},
        "projected": {},
        "construction": [],
        "variables": {},
        "constraints": [],
        "_next": 1,
    }


def _nid(sk: dict, prefix: str) -> str:
    nid = f"{prefix}{sk['_next']}"
    sk["_next"] += 1
    return nid


def _ensure_collections(sk: dict) -> None:
    sk.setdefault("arcs", {})
    sk.setdefault("splines", {})
    sk.setdefault("projected", {})
    sk.setdefault("construction", [])
    sk.setdefault("variables", {})
    sk.setdefault("constraints", [])
    sk.setdefault("lines", {})
    sk.setdefault("circles", {})
    sk.setdefault("points", {})


def is_construction(sk: dict, eid: str) -> bool:
    return str(eid) in {str(x) for x in (sk.get("construction") or [])}


def mark_construction(sk: dict, eid: str, on: bool = True) -> None:
    _ensure_collections(sk)
    eid = str(eid)
    cur = [str(x) for x in sk["construction"]]
    if on and eid not in cur:
        cur.append(eid)
    if not on:
        cur = [x for x in cur if x != eid]
    sk["construction"] = cur


def add_point(sk: dict, x: float, y: float, pid: str | None = None) -> str:
    _ensure_collections(sk)
    pid = pid or _nid(sk, "p")
    sk["points"][pid] = [float(x), float(y)]
    return pid


def add_line(
    sk: dict,
    a,
    b,
    lid: str | None = None,
    *,
    construction: bool = False,
) -> str:
    _ensure_collections(sk)
    if isinstance(a, (list, tuple)):
        a = add_point(sk, a[0], a[1])
    if isinstance(b, (list, tuple)):
        b = add_point(sk, b[0], b[1])
    lid = lid or _nid(sk, "l")
    sk["lines"][lid] = [a, b]
    if construction:
        mark_construction(sk, lid, True)
    return lid


def add_circle(
    sk: dict,
    center,
    radius: float,
    cid: str | None = None,
    *,
    construction: bool = False,
) -> str:
    _ensure_collections(sk)
    if isinstance(center, (list, tuple)):
        center = add_point(sk, center[0], center[1])
    cid = cid or _nid(sk, "k")
    sk["circles"][cid] = {"center": center, "r": float(radius)}
    if construction:
        mark_construction(sk, cid, True)
    return cid


def add_arc(
    sk: dict,
    center,
    start,
    end,
    *,
    radius: float | None = None,
    ccw: bool = True,
    aid: str | None = None,
    construction: bool = False,
) -> str:
    """Circular arc from start→end about center (UV). Constrainable via radius."""
    _ensure_collections(sk)
    if isinstance(center, (list, tuple)):
        center = add_point(sk, center[0], center[1])
    if isinstance(start, (list, tuple)):
        start = add_point(sk, start[0], start[1])
    if isinstance(end, (list, tuple)):
        end = add_point(sk, end[0], end[1])
    cx, cy = sk["points"][center]
    sx, sy = sk["points"][start]
    ex, ey = sk["points"][end]
    r0 = math.hypot(sx - cx, sy - cy)
    r1 = math.hypot(ex - cx, ey - cy)
    if radius is None:
        radius = 0.5 * (r0 + r1) if (r0 + r1) > 1e-9 else 1.0
    # Nudge endpoints onto the circle so the first solve starts consistent.
    if r0 > 1e-12:
        sk["points"][start] = [cx + (sx - cx) * radius / r0, cy + (sy - cy) * radius / r0]
    else:
        sk["points"][start] = [cx + radius, cy]
    if r1 > 1e-12:
        sk["points"][end] = [cx + (ex - cx) * radius / r1, cy + (ey - cy) * radius / r1]
    else:
        sk["points"][end] = [cx + radius * math.cos(math.pi / 2), cy + radius * math.sin(math.pi / 2)]
    aid = aid or _nid(sk, "a")
    sk["arcs"][aid] = {
        "center": center,
        "start": start,
        "end": end,
        "r": float(radius),
        "ccw": bool(ccw),
    }
    if construction:
        mark_construction(sk, aid, True)
    return aid


def add_spline(
    sk: dict,
    points,
    *,
    closed: bool = False,
    sid: str | None = None,
    samples: int = 32,
) -> str:
    """Cubic-ish polyline spline through UV control points (Catmull-Rom sample)."""
    _ensure_collections(sk)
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


def add_rectangle(
    sk: dict,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    constrained: bool = True,
    construction: bool = False,
) -> dict:
    """Axis-aligned rectangle into an existing sketch. Returns created ids."""
    _ensure_collections(sk)
    p0 = add_point(sk, x, y)
    p1 = add_point(sk, x + w, y)
    p2 = add_point(sk, x + w, y + h)
    p3 = add_point(sk, x, y + h)
    l0 = add_line(sk, p0, p1, construction=construction)
    l1 = add_line(sk, p1, p2, construction=construction)
    l2 = add_line(sk, p2, p3, construction=construction)
    l3 = add_line(sk, p3, p0, construction=construction)
    cons: list[str] = []
    if constrained and not construction:
        cons.append(add_constraint(sk, "horizontal", a=l0)["id"])
        cons.append(add_constraint(sk, "vertical", a=l1)["id"])
        cons.append(add_constraint(sk, "horizontal", a=l2)["id"])
        cons.append(add_constraint(sk, "vertical", a=l3)["id"])
        cons.append(add_constraint(sk, "distance", a=p0, b=p1, value=float(w))["id"])
        cons.append(add_constraint(sk, "distance", a=p0, b=p3, value=float(h))["id"])
    return {"points": [p0, p1, p2, p3], "lines": [l0, l1, l2, l3], "constraints": cons}


def add_polygon(
    sk: dict,
    center,
    radius: float,
    sides: int = 6,
    *,
    constrained: bool = True,
    construction: bool = False,
) -> dict:
    """Regular N-gon. Optional equal-side + radius constraints."""
    _ensure_collections(sk)
    sides = int(sides)
    if sides < 3:
        raise SolverError("polygon needs at least 3 sides")
    if isinstance(center, (list, tuple)):
        center = add_point(sk, center[0], center[1])
    else:
        center = str(center)
        if center not in sk["points"]:
            raise SolverError(f"polygon center {center} missing")
    cx, cy = sk["points"][center]
    r = float(radius)
    pts: list[str] = []
    for i in range(sides):
        ang = 2 * math.pi * i / sides - math.pi / 2
        pts.append(add_point(sk, cx + r * math.cos(ang), cy + r * math.sin(ang)))
    lines: list[str] = []
    for i in range(sides):
        lines.append(add_line(sk, pts[i], pts[(i + 1) % sides], construction=construction))
    cons: list[str] = []
    if constrained and not construction:
        # Equal side lengths + first vertex radius from center.
        side = 2 * r * math.sin(math.pi / sides)
        for lid in lines:
            cons.append(add_constraint(sk, "distance", a=lid, value=float(side))["id"])
        cons.append(add_constraint(sk, "distance", a=center, b=pts[0], value=float(r))["id"])
    return {"center": center, "points": pts, "lines": lines, "constraints": cons}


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
    _ensure_collections(sk)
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


def set_variable(
    sk: dict,
    name: str,
    value: float | None = None,
    expr: str | None = None,
) -> dict:
    """Named sketch variable. Either a numeric value or a simple expression."""
    _ensure_collections(sk)
    name = str(name).strip()
    if not _VAR_NAME.match(name):
        raise SolverError(f"bad variable name {name!r}")
    if expr is not None and value is not None:
        raise SolverError("variable takes value or expr, not both")
    if expr is None and value is None:
        raise SolverError("variable needs value or expr")
    row: dict = {}
    if expr is not None:
        row["expr"] = str(expr).strip()
    else:
        row["value"] = float(value)
    sk["variables"][name] = row
    return row


def _eval_expr(expr: str, env: dict[str, float]) -> float:
    try:
        tree = ast.parse(str(expr).strip(), mode="eval")
    except SyntaxError as exc:
        raise SolverError(f"bad equation {expr!r}: {exc}") from exc

    def walk(node):
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id not in env:
                raise SolverError(f"unknown variable {node.id!r} in {expr!r}")
            return float(env[node.id])
        if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BINOPS:
            return float(_SAFE_BINOPS[type(node.op)](walk(node.left), walk(node.right)))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARY:
            return float(_SAFE_UNARY[type(node.op)](walk(node.operand)))
        raise SolverError(f"unsupported equation syntax in {expr!r}")

    return float(walk(tree))


def eval_specs(specs: dict | None) -> dict[str, float]:
    """Resolve named dims / equations (e.g. d2 = d1/2) in dependency order."""
    if not specs:
        return {}
    pending = dict(specs)
    resolved: dict[str, float] = {}
    for name, spec in list(pending.items()):
        if not isinstance(spec, dict):
            raise SolverError(f"bad parameter spec for {name!r}")
        if "expr" not in spec:
            resolved[name] = float(spec["value"])
            pending.pop(name)
    progress = True
    while pending and progress:
        progress = False
        for name, spec in list(pending.items()):
            expr = str(spec.get("expr") or "")
            try:
                resolved[name] = _eval_expr(expr, resolved)
            except SolverError:
                continue
            pending.pop(name)
            progress = True
    if pending:
        raise SolverError("cannot resolve variables: " + ", ".join(sorted(pending)))
    return resolved


def eval_variables(sk: dict) -> dict[str, float]:
    """Resolve sketch-local named dims / equations."""
    _ensure_collections(sk)
    return eval_specs(sk.get("variables") or {})


def resolve_numeric(
    raw,
    env: dict[str, float] | None = None,
    *,
    default=None,
    as_int: bool = False,
) -> float | int:
    """Resolve a number, variable name, or expression against ``env``."""
    env = env or {}
    if raw is None:
        raw = default
    if isinstance(raw, bool):
        raise SolverError(f"bad numeric value {raw!r}")
    if isinstance(raw, (int, float)):
        val = float(raw)
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise SolverError("empty expression")
        if text in env:
            val = float(env[text])
        else:
            try:
                val = float(text)
            except ValueError:
                val = float(_eval_expr(text, env))
    else:
        raise SolverError(f"bad numeric value {raw!r}")
    if as_int:
        return int(round(val))
    return float(val)


def rename_in_expr(text: str, old: str, new: str) -> str:
    """Rewrite identifier ``old`` → ``new`` inside an expression string."""
    return re.sub(rf"\b{re.escape(old)}\b", new, str(text))


def constraint_numeric_value(sk: dict, con: dict, env: dict[str, float] | None = None) -> float | None:
    """Resolve distance/radius target from number, var name, or expression."""
    if "value" not in con and "var" not in con:
        return None
    env = env if env is not None else eval_variables(sk)
    if con.get("var"):
        name = str(con["var"])
        if name not in env:
            raise SolverError(f"constraint references unknown variable {name!r}")
        return float(env[name])
    return float(resolve_numeric(con.get("value"), env))


def apply_variables(sk: dict) -> dict[str, float]:
    """Write resolved variable numbers onto constraints that reference them.

    Constraints that still name an undefined variable keep their last numeric
    value so variables can be introduced one at a time.
    """
    env = eval_variables(sk)
    for con in sk.get("constraints") or []:
        if con.get("kind") not in ("distance", "radius"):
            continue
        if "var" not in con and not isinstance(con.get("value"), str):
            continue
        try:
            con["value"] = constraint_numeric_value(sk, con, env)
        except SolverError:
            # Still bootstrapping variables (e.g. d2 before d2 exists).
            continue
    # Stash evaluated numbers for UI / replay inspection.
    sk["_variables_eval"] = dict(env)
    return env


def _constraint_value_for_solve(sk: dict, con: dict) -> float | None:
    """Numeric dim for the solver, or None to skip until variables resolve."""
    if con.get("kind") not in ("distance", "radius"):
        return None
    if "var" in con or isinstance(con.get("value"), str):
        try:
            return float(constraint_numeric_value(sk, con))
        except SolverError:
            if isinstance(con.get("value"), (int, float)):
                return float(con["value"])
            return None
    return float(con["value"])


def add_constraint(sk: dict, kind: str, **kwargs) -> dict:
    if kind not in CONSTRAINT_KINDS:
        raise SolverError(f"unknown constraint {kind!r}")
    _ensure_collections(sk)
    row = {"id": kwargs.pop("id", None) or _nid(sk, "c"), "kind": kind, **kwargs}
    if kind in ("distance", "radius") and "var" in row and "value" not in row:
        env = eval_variables(sk)
        name = str(row["var"])
        if name in env:
            row["value"] = float(env[name])
    sk["constraints"].append(row)
    return row


def to_system(sk: dict) -> ConstraintSystem:
    _ensure_collections(sk)
    apply_variables(sk)
    sys_ = ConstraintSystem()
    for pid, xy in sk["points"].items():
        sys_.add_point(pid, xy[0], xy[1])
    for lid, ends in sk["lines"].items():
        sys_.add_line(lid, ends[0], ends[1])
    for cid, circ in sk["circles"].items():
        sys_.add_circle(cid, circ["center"], circ["r"])
    for aid, arc in sk["arcs"].items():
        sys_.add_arc(
            aid,
            arc["center"],
            arc["start"],
            arc["end"],
            float(arc["r"]),
            ccw=bool(arc.get("ccw", True)),
        )
    for con in sk["constraints"]:
        payload = {k: v for k, v in con.items() if k not in ("kind", "var")}
        if con["kind"] in ("distance", "radius"):
            resolved = _constraint_value_for_solve(sk, con)
            if resolved is None:
                continue
            payload["value"] = resolved
        sys_.add_constraint(con["kind"], **payload)
    return sys_


def apply_solved(sk: dict, solved: dict) -> dict:
    for pid, xy in solved.get("points", {}).items():
        if pid in sk["points"]:
            sk["points"][pid] = [float(xy[0]), float(xy[1])]
    for cid, circ in solved.get("circles", {}).items():
        if cid in sk["circles"]:
            sk["circles"][cid]["r"] = float(circ["r"])
    for aid, arc in solved.get("arcs", {}).items():
        if aid in sk["arcs"]:
            sk["arcs"][aid]["r"] = float(arc["r"])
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


def sample_arc_uv(sk: dict, aid: str, samples: int = 24) -> list[list[float]]:
    """Sample arc from start to end about center (inclusive endpoints)."""
    arc = sk["arcs"][aid]
    cx, cy = sk["points"][arc["center"]]
    sx, sy = sk["points"][arc["start"]]
    ex, ey = sk["points"][arc["end"]]
    r = float(arc.get("r") or math.hypot(sx - cx, sy - cy))
    a0 = math.atan2(sy - cy, sx - cx)
    a1 = math.atan2(ey - cy, ex - cx)
    ccw = bool(arc.get("ccw", True))
    if ccw:
        delta = a1 - a0
        if delta <= 1e-12:
            delta += 2 * math.pi
    else:
        delta = a0 - a1
        if delta <= 1e-12:
            delta += 2 * math.pi
        delta = -delta
    n = max(2, int(samples))
    out = []
    for i in range(n + 1):
        t = i / n
        ang = a0 + delta * t
        out.append([cx + r * math.cos(ang), cy + r * math.sin(ang)])
    return out


def _solid_edges(sk: dict) -> list[tuple[str, str, str, str]]:
    """Non-construction line/arc edges as (kind, id, a, b)."""
    _ensure_collections(sk)
    edges: list[tuple[str, str, str, str]] = []
    for lid, (a, b) in sk["lines"].items():
        if is_construction(sk, lid):
            continue
        edges.append(("line", lid, a, b))
    for aid, arc in sk["arcs"].items():
        if is_construction(sk, aid):
            continue
        edges.append(("arc", aid, arc["start"], arc["end"]))
    return edges


def closed_loop_uv(sk: dict) -> list[list[float]]:
    """Walk a closed polyline from shared endpoints, arc samples, closed spline, or circle.

    Construction lines/circles/arcs are excluded from solid contours.
    """
    _ensure_collections(sk)
    # Prefer a closed spline when present.
    for sid, sp in sk["splines"].items():
        if sp.get("closed"):
            return sample_spline_uv(sk, sid)

    edges = _solid_edges(sk)
    if edges:
        adj: dict[str, list[tuple[str, str, str]]] = {}
        for kind, eid, a, b in edges:
            adj.setdefault(a, []).append((b, kind, eid))
            adj.setdefault(b, []).append((a, kind, eid))
        start = edges[0][2]
        loop_ids = [start]
        used: set[str] = set()
        edge_path: list[tuple[str, str, str, str]] = []  # from, to, kind, eid
        cur = start
        while True:
            nxt = None
            chosen = None
            for other, kind, eid in adj.get(cur, []):
                if eid in used:
                    continue
                used.add(eid)
                nxt = other
                chosen = (kind, eid)
                break
            if nxt is None:
                break
            edge_path.append((cur, nxt, chosen[0], chosen[1]))
            if nxt == start:
                break
            loop_ids.append(nxt)
            cur = nxt
        if len(edge_path) < 2 or edge_path[-1][1] != start:
            raise SolverError("sketch has no closed polyline")
        # Build UV polyline; sample arcs between endpoints.
        pts: list[list[float]] = []
        for a, b, kind, eid in edge_path:
            if kind == "line":
                if not pts:
                    pts.append(list(sk["points"][a]))
                pts.append(list(sk["points"][b]))
            else:
                samples = sample_arc_uv(sk, eid)
                # Orient sample start→end matching walk direction.
                arc = sk["arcs"][eid]
                if a == arc["start"] and b == arc["end"]:
                    seq = samples
                elif a == arc["end"] and b == arc["start"]:
                    seq = list(reversed(samples))
                else:
                    seq = samples
                if not pts:
                    pts.extend(seq)
                else:
                    pts.extend(seq[1:])
        if len(pts) < 3:
            raise SolverError("sketch has no closed polyline")
        # Drop duplicate closing point if present.
        if math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-9:
            pts = pts[:-1]
        return pts

    solid_circles = {
        cid: circ
        for cid, circ in sk["circles"].items()
        if not is_construction(sk, cid)
    }
    if len(solid_circles) == 1:
        circ = next(iter(solid_circles.values()))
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


def default_arc_slot_sketch(plane: dict | None = None) -> dict:
    """Closed contour: two lines + two semicircle arcs (stadium / slot)."""
    sk = empty_sketch(plane)
    # Rectangle-like slot: left semicircle + right semicircle.
    add_point(sk, 0.0, 0.0, "pL0")
    add_point(sk, 0.0, 4.0, "pL1")
    add_point(sk, 8.0, 4.0, "pR1")
    add_point(sk, 8.0, 0.0, "pR0")
    add_point(sk, 0.0, 2.0, "cL")
    add_point(sk, 8.0, 2.0, "cR")
    add_line(sk, "pL1", "pR1", "ltop")
    add_line(sk, "pR0", "pL0", "lbot")
    add_arc(sk, "cL", "pL0", "pL1", radius=2.0, ccw=True, aid="aL")
    add_arc(sk, "cR", "pR1", "pR0", radius=2.0, ccw=True, aid="aR")
    add_constraint(sk, "horizontal", a="ltop")
    add_constraint(sk, "horizontal", a="lbot")
    add_constraint(sk, "radius", a="aL", value=2.0)
    add_constraint(sk, "radius", a="aR", value=2.0)
    return sk


def payload(sk: dict, solved: dict | None = None) -> dict:
    solved = solved or solve(sk)
    splines = {}
    for sid in (sk.get("splines") or {}):
        splines[sid] = {
            **copy.deepcopy(sk["splines"][sid]),
            "samples_uv": sample_spline_uv(sk, sid),
        }
    arcs = {}
    for aid in (sk.get("arcs") or {}):
        arcs[aid] = {
            **copy.deepcopy(sk["arcs"][aid]),
            "samples_uv": sample_arc_uv(sk, aid),
            "construction": is_construction(sk, aid),
        }
    return {
        "plane": copy.deepcopy(sk.get("plane")),
        "points": copy.deepcopy(sk["points"]),
        "lines": copy.deepcopy(sk["lines"]),
        "circles": copy.deepcopy(sk["circles"]),
        "arcs": arcs,
        "splines": splines,
        "projected": copy.deepcopy(sk.get("projected") or {}),
        "construction": list(sk.get("construction") or []),
        "variables": copy.deepcopy(sk.get("variables") or {}),
        "variables_eval": copy.deepcopy(sk.get("_variables_eval") or eval_variables(sk)),
        "constraints": copy.deepcopy(sk["constraints"]),
        "status": solved.get("status"),
        "dof": solved.get("dof"),
        "can_drag": solved.get("can_drag"),
        "ok": solved.get("ok"),
        "diagnosis": solved.get("diagnosis"),
        "conflicts": list(solved.get("conflicts") or []),
        "residual": solved.get("residual"),
    }
