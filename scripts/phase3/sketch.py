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
import keyword
import math
import operator
import re
import sys
from pathlib import Path
from types import SimpleNamespace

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


class ParameterError(SolverError):
    def __init__(self, code: str, message: str, **params):
        super().__init__(message)
        self.diagnostic = {"code": code, "params": params}


CONSTRAINT_KINDS = (
    "coincident",
    "horizontal",
    "vertical",
    "parallel",
    "perpendicular",
    "tangent",
    "equal",
    "distance",
    "horizontal_distance",
    "vertical_distance",
    "radius",
    "diameter",
    "angle",
    "fix",
    "midpoint",
    "concentric",
    "collinear",
    "symmetry",
    "curvature",
)

DIMENSION_KINDS = {
    "distance", "horizontal_distance", "vertical_distance", "radius", "diameter", "angle"
}
PARAMETER_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
ENTITY_COLLECTIONS = ("points", "lines", "circles", "splines", "projected", "arcs", "ellipses", "conics", "texts")
MAX_EXPRESSION_EVALUATION_NODES = 4096


def empty_sketch(plane: dict | None = None) -> dict:
    return {
        "plane": copy.deepcopy(plane) if plane else None,
        "points": {},
        "lines": {},
        "circles": {},
        "splines": {},
        "projected": {},
        "arcs": {},
        "ellipses": {},
        "conics": {},
        "texts": {},
        "construction": [],
        "centerlines": [],
        "tool_parameters": {},
        "constraints": [],
        "parameters": {},
        "_next": 1,
    }


def decode_legacy_sketch(sk: dict) -> dict:
    """Return the canonical solver view of an owner-format sketch snapshot."""
    if not isinstance(sk, dict):
        raise SolverError("sketch must be an object")
    canonical = copy.deepcopy(sk)
    constraints = canonical.setdefault("constraints", [])
    if not isinstance(constraints, list) or any(not isinstance(row, dict) for row in constraints):
        raise SolverError("sketch constraints must be a list of objects")
    variables = canonical.pop("variables", None)
    if variables is not None:
        if not isinstance(variables, dict):
            raise SolverError("legacy sketch variables must be an object")
        parameters = canonical.setdefault("parameters", {})
        if not isinstance(parameters, dict):
            raise SolverError("canonical sketch parameters must be an object")
        for name, spec in variables.items():
            if not isinstance(name, str) or not PARAMETER_NAME.fullmatch(name) or keyword.iskeyword(name):
                raise SolverError(f"bad variable name {name!r}")
            if isinstance(spec, dict) and set(spec) == {"expr"} and isinstance(spec["expr"], str):
                expression = spec["expr"]
            elif isinstance(spec, dict) and set(spec) == {"value"} and type(spec["value"]) in (int, float):
                expression = spec["value"]
            else:
                raise SolverError(f"invalid legacy sketch variable {name!r}")
            if name in parameters and parameters[name] != expression:
                raise SolverError(f"conflicting canonical and legacy sketch variable {name!r}")
            parameters[name] = expression
        for row in constraints:
            name = row.get("var")
            if name is None:
                continue
            if row.get("kind") not in DIMENSION_KINDS or name not in parameters:
                raise SolverError(f"invalid variable reference in constraint {row.get('id')!r}")
            if "expression" in row and row["expression"] != name:
                raise SolverError(f"conflicting variable expression in constraint {row.get('id')!r}")
            row["expression"] = name
            row.pop("var")
    construction = canonical.setdefault("construction", [])
    if not isinstance(construction, list):
        raise SolverError("sketch construction entities must be a list")
    canonical["construction"] = [str(entity_id) for entity_id in construction]
    arcs = canonical.setdefault("arcs", {})
    if not isinstance(arcs, dict):
        raise SolverError("sketch arcs must be an object")
    for row in arcs.values():
        if not isinstance(row, dict):
            raise SolverError("sketch arc rows must be objects")
        if "ccw" not in row and "clockwise" in row:
            row["ccw"] = not bool(row["clockwise"])
    if any(not {"center", "start", "end"}.issubset(row) for row in arcs.values()):
        _tools().refresh_three_point_arcs(canonical)
    return canonical


def encode_legacy_sketch(canonical: dict, source: dict) -> dict:
    """Restore owner-only variable and constraint fields after a canonical edit."""
    encoded = copy.deepcopy(canonical)
    if "variables" in source:
        encoded["variables"] = copy.deepcopy(source["variables"])
        if "parameters" not in source:
            encoded.pop("parameters", None)
        original_constraints = {
            row.get("id"): row for row in source.get("constraints", [])
            if isinstance(row, dict) and row.get("id") is not None
        }
        for row in encoded.get("constraints", []):
            original = original_constraints.get(row.get("id"))
            if original and "var" in original:
                row["var"] = original["var"]
                if "expression" not in original:
                    row.pop("expression", None)
    elif "parameters" not in source:
        encoded.pop("parameters", None)
    for arc_id, original in source.get("arcs", {}).items():
        if not isinstance(original, dict) or "r" not in original:
            continue
        arc = encoded.get("arcs", {}).get(arc_id, {})
        center_id, start_id = arc.get("center"), arc.get("start")
        if center_id in encoded.get("points", {}) and start_id in encoded.get("points", {}):
            arc["r"] = math.dist(encoded["points"][center_id], encoded["points"][start_id])
    return encoded


def _run_canonical_tool(sk: dict, name: str, *args, **kwargs):
    source = copy.deepcopy(sk)
    candidate = decode_legacy_sketch(sk)
    result = getattr(_tools(), name)(candidate, *args, **kwargs)
    sk.clear()
    sk.update(encode_legacy_sketch(candidate, source))
    return result


def _entity_ids(sk: dict) -> set[str]:
    return {
        str(entity_id)
        for collection in ENTITY_COLLECTIONS
        for entity_id in (sk.get(collection) or {})
    }


def _validate_entity_ids(sk: dict) -> None:
    seen = {}
    for collection in ENTITY_COLLECTIONS:
        for entity_id in (sk.get(collection) or {}):
            if not isinstance(entity_id, str) or not entity_id:
                raise SolverError(f"{collection} IDs must be non-empty strings")
            if entity_id in seen:
                raise SolverError(
                    f"entity ID {entity_id!r} is ambiguous between {seen[entity_id]} and {collection}"
                )
            seen[entity_id] = collection
    texts = sk.get("texts", {})
    if not isinstance(texts, dict):
        raise SolverError("sketch texts must be an object")
    for entry in texts.values():
        if isinstance(entry, dict) and "mode" in entry:
            continue
        if (not isinstance(entry, dict) or set(entry) != {"payload", "anchor", "height"}
                or not isinstance(entry["payload"], str) or not 1 <= len(entry["payload"]) <= 4096
                or not isinstance(entry["anchor"], (list, tuple)) or len(entry["anchor"]) != 2
                or any(type(v) not in (int, float) or not math.isfinite(v) for v in entry["anchor"])
                or type(entry["height"]) not in (int, float) or not math.isfinite(entry["height"])
                or entry["height"] <= 0):
            raise SolverError("invalid sketch text")


def add_text(sk: dict, tid: str, payload: str, anchor, height: float) -> dict:
    _ensure_entity_id_available(sk, tid, "texts")
    candidate = copy.deepcopy(sk)
    entry = {"payload": payload, "anchor": list(anchor), "height": height}
    candidate.setdefault("texts", {})[tid] = entry
    _validate_entity_ids(candidate)
    sk.setdefault("texts", {})[tid] = entry
    return {"id": tid, **copy.deepcopy(entry)}


def _ensure_entity_id_available(sk: dict, entity_id: str, collection: str) -> None:
    if not isinstance(entity_id, str) or not entity_id:
        raise SolverError("entity ID must be a non-empty string")
    for other in ENTITY_COLLECTIONS:
        if entity_id in (sk.get(other) or {}):
            raise SolverError(f"duplicate entity ID {entity_id!r} in {other} and {collection}")


def _nid(sk: dict, prefix: str) -> str:
    try:
        next_id = int(sk.get("_next", 1))
    except (TypeError, ValueError, OverflowError):
        next_id = 1
    if next_id < 1:
        next_id = 1
    occupied = _entity_ids(sk)
    occupied.update(
        str(row.get("id"))
        for row in (sk.get("constraints") or [])
        if isinstance(row, dict) and row.get("id") is not None
    )
    nid = f"{prefix}{next_id}"
    while nid in occupied:
        next_id += 1
        nid = f"{prefix}{next_id}"
    sk["_next"] = next_id + 1
    return nid


def _note_explicit_id(sk: dict, prefix: str, eid: str) -> None:
    """Keep auto-id counter above any explicit ``prefixN`` id."""
    eid = str(eid)
    if eid.startswith(prefix) and eid[len(prefix) :].isdigit():
        sk["_next"] = max(int(sk.get("_next") or 1), int(eid[len(prefix) :]) + 1)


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
    x, y = float(x), float(y)
    if not math.isfinite(x) or not math.isfinite(y):
        raise SolverError("point coordinates must be finite")
    pid = _nid(sk, "p") if pid is None else pid
    _ensure_entity_id_available(sk, pid, "points")
    sk["points"][pid] = [x, y]
    return pid


def validate_layer(layer) -> str:
    if (not isinstance(layer, str) or not layer or len(layer) > 255
            or any(ord(c) < 32 or c in '<>/\\":;?*|=,`' for c in layer)):
        raise SolverError("invalid sketch layer name")
    return layer


def line_points(line):
    return line["points"] if isinstance(line, dict) else line


def add_line(sk: dict, a, b, lid: str | None = None, *, layer: str = "0", construction: bool = False) -> str:
    validate_layer(layer)
    candidate = copy.deepcopy(sk)
    if lid is not None:
        _ensure_entity_id_available(candidate, lid, "lines")
    if isinstance(a, (list, tuple)):
        a = add_point(candidate, a[0], a[1])
    if isinstance(b, (list, tuple)):
        b = add_point(candidate, b[0], b[1])
    if a not in candidate["points"] or b not in candidate["points"]:
        raise SolverError("line references missing points")
    lid = lid or _nid(candidate, "l")
    _ensure_entity_id_available(candidate, lid, "lines")
    if a == b:
        raise SolverError("line endpoints must be distinct")
    candidate["lines"][lid] = [a, b] if layer == "0" else {"points": [a, b], "layer": layer}
    if construction:
        mark_construction(candidate, lid, True)
    sk.clear()
    sk.update(candidate)
    return lid


def add_circle(sk: dict, center, radius: float, cid: str | None = None, *, layer: str = "0", construction: bool = False) -> str:
    validate_layer(layer)
    candidate = copy.deepcopy(sk)
    if cid is not None:
        _ensure_entity_id_available(candidate, cid, "circles")
    if isinstance(center, (list, tuple)):
        center = add_point(candidate, center[0], center[1])
    radius = float(radius)
    if center not in candidate["points"]:
        raise SolverError("circle references missing center point")
    if not math.isfinite(radius) or radius <= 1e-10:
        raise SolverError("circle radius must be finite and positive")
    cid = cid or _nid(candidate, "k")
    _ensure_entity_id_available(candidate, cid, "circles")
    candidate["circles"][cid] = {"center": center, "r": radius}
    if layer != "0":
        candidate["circles"][cid]["layer"] = layer
    if construction:
        mark_construction(candidate, cid, True)
    sk.clear()
    sk.update(candidate)
    return cid


def _add_arc_entity(sk: dict, center, start, end, *, radius=None, ccw=True, aid=None, construction=False) -> str:
    source = copy.deepcopy(sk)
    candidate = decode_legacy_sketch(sk)
    _ensure_collections(candidate)
    if isinstance(center, (list, tuple)):
        center = add_point(candidate, center[0], center[1])
    if isinstance(start, (list, tuple)):
        start = add_point(candidate, start[0], start[1])
    if isinstance(end, (list, tuple)):
        end = add_point(candidate, end[0], end[1])
    cx, cy = candidate["points"][center]
    sx, sy = candidate["points"][start]
    ex, ey = candidate["points"][end]
    start_radius = math.hypot(sx - cx, sy - cy)
    end_radius = math.hypot(ex - cx, ey - cy)
    if radius is None:
        radius = 0.5 * (start_radius + end_radius) if start_radius + end_radius > 1e-9 else 1.0
    radius = float(radius)
    if not math.isfinite(radius) or radius <= 1e-10:
        raise SolverError("arc radius must be finite and positive")
    if start_radius > 1e-12:
        candidate["points"][start] = [cx + (sx - cx) * radius / start_radius,
                                      cy + (sy - cy) * radius / start_radius]
    else:
        candidate["points"][start] = [cx + radius, cy]
    if end_radius > 1e-12:
        candidate["points"][end] = [cx + (ex - cx) * radius / end_radius,
                                    cy + (ey - cy) * radius / end_radius]
    else:
        candidate["points"][end] = [cx, cy + radius]
    created = _tools()._arc(candidate, center, start, end, bool(ccw))
    if aid is not None and str(aid) != created:
        aid = str(aid)
        _ensure_entity_id_available(candidate, aid, "arcs")
        candidate["arcs"][aid] = candidate["arcs"].pop(created)
        _note_explicit_id(candidate, "a", aid)
    else:
        aid = created
    candidate["arcs"][aid]["r"] = radius
    if construction:
        mark_construction(candidate, aid, True)
    sk.clear()
    sk.update(encode_legacy_sketch(candidate, source))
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
    candidate = copy.deepcopy(sk)
    candidate.setdefault("splines", {})
    if sid is not None:
        _ensure_entity_id_available(candidate, sid, "splines")
    ids: list[str] = []
    for pt in points:
        if isinstance(pt, (list, tuple)) and len(pt) == 2 and not isinstance(pt[0], str):
            ids.append(add_point(candidate, float(pt[0]), float(pt[1])))
        else:
            ids.append(str(pt))
    if len(ids) < 2:
        raise SolverError("spline needs at least two control points")
    if any(pid not in candidate["points"] for pid in ids):
        raise SolverError("spline references missing control point")
    sid = sid or _nid(candidate, "s")
    _ensure_entity_id_available(candidate, sid, "splines")
    candidate["splines"][sid] = {
        "points": ids,
        "closed": bool(closed),
        "samples": int(samples),
    }
    sk.clear()
    sk.update(candidate)
    return sid


def add_rectangle(sk: dict, x: float, y: float, w: float, h: float, *, constrained=True, construction=False) -> dict:
    source = copy.deepcopy(sk)
    candidate = decode_legacy_sketch(sk)
    lines = _tools().rectangle_two_point(candidate, [x, y], [x + w, y + h])
    points = [line_points(candidate["lines"][lines[0]])[0],
              line_points(candidate["lines"][lines[0]])[1],
              line_points(candidate["lines"][lines[1]])[1],
              line_points(candidate["lines"][lines[2]])[1]]
    original_constraint_ids = {row.get("id") for row in source.get("constraints", [])}
    if construction or not constrained:
        candidate["constraints"] = [
            row for row in candidate.get("constraints", [])
            if row.get("id") in original_constraint_ids
        ]
    if construction:
        for lid in lines:
            mark_construction(candidate, lid, True)
    constraints = [
        row["id"] for row in candidate.get("constraints", [])
        if row.get("id") not in original_constraint_ids
    ]
    if constrained and not construction:
        constraints.extend((
            add_constraint(candidate, "distance", a=points[0], b=points[1], value=float(w))["id"],
            add_constraint(candidate, "distance", a=points[0], b=points[3], value=float(h))["id"],
        ))
    sk.clear()
    sk.update(encode_legacy_sketch(candidate, source))
    return {"points": points, "lines": lines, "constraints": constraints}
def add_polygon(sk: dict, center, radius: float, sides: int = 6, *, constrained=True, construction=False) -> dict:
    source = copy.deepcopy(sk)
    candidate = decode_legacy_sketch(sk)
    if isinstance(center, (list, tuple)):
        center = add_point(candidate, center[0], center[1])
    else:
        center = str(center)
        if center not in candidate.get("points", {}):
            raise SolverError(f"polygon center {center} missing")
    lines = _tools().polygon_inscribed(candidate, center, sides, radius, rotation=-math.pi / 2)
    points = list(dict.fromkeys(
        point_id for lid in lines for point_id in line_points(candidate["lines"][lid])
    ))
    if construction:
        for lid in lines:
            mark_construction(candidate, lid, True)
    original_constraint_ids = {row.get("id") for row in source.get("constraints", [])}
    constraints = []
    if constrained and not construction:
        side = 2 * float(radius) * math.sin(math.pi / int(sides))
        constraints.extend(
            add_constraint(candidate, "distance", a=lid, value=side)["id"] for lid in lines
        )
        constraints.append(
            add_constraint(candidate, "distance", a=center, b=points[0], value=float(radius))["id"]
        )
    sk.clear()
    sk.update(encode_legacy_sketch(candidate, source))
    return {"center": center, "points": points, "lines": lines, "constraints": constraints}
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
    """Project native edges without a history source; HTTP requests add replay links."""
    candidate = copy.deepcopy(sk)
    candidate["plane"] = plane or candidate.get("plane")
    safe = safe or _load_safe()
    ids = list(range(min(4, len(safe.tessellate(body)["edges"])))) if edge_ids is None else edge_ids
    projection = _tools()._projection()
    created = [projection.request(candidate, "project", [{"kind": "edge", "id": eid, "body_id": "body"}],
                                  sys.modules[__name__], linked=False) for eid in ids]
    projection.refresh(candidate, {"safe": safe, "bodies": {"body": body}, "sketches": {}, "works": SimpleNamespace()}, sys.modules[__name__])
    solved = solve(candidate)
    if not solved.get("ok"):
        raise SolverError(solved.get("diagnosis"))
    sk.clear()
    sk.update(candidate)
    return created


def evaluate_expression(
    sk: dict, expression, *, _stack: tuple[str, ...] = (), _context: dict | None = None
) -> float:
    """Evaluate bounded arithmetic and named scalar parameters without eval()."""
    if isinstance(sk, dict) and ("variables" in sk or any("var" in row for row in sk.get("constraints", []))):
        sk = decode_legacy_sketch(sk)
    if _context is None:
        _context = {"memo": {}, "nodes": 0}
    _context["nodes"] += 1
    if _context["nodes"] > MAX_EXPRESSION_EVALUATION_NODES:
        raise ParameterError("expression_complex", "parameter expression evaluation budget exceeded")
    if isinstance(expression, bool):
        raise ParameterError("expression", "dimension value must be a finite number or expression")
    if isinstance(expression, (int, float)):
        try:
            value = float(expression)
        except (OverflowError, ValueError):
            raise ParameterError("expression_range", "dimension value must be finite and within ±1e12") from None
        if math.isfinite(value) and abs(value) <= 1e12:
            return value
        raise ParameterError("expression_range", "dimension value must be finite and within ±1e12")
    if not isinstance(expression, str) or not expression.strip():
        raise ParameterError("expression", "dimension expression must be non-empty")
    try:
        tree = ast.parse(expression, mode="eval")
    except (SyntaxError, ValueError) as exc:
        raise ParameterError("expression", f"invalid dimension expression: {exc}") from exc
    if sum(1 for _ in ast.walk(tree)) > 64:
        raise ParameterError("expression_complex", "dimension expression is too complex")

    def bounded(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ParameterError("expression_range", "dimension expression must evaluate to a real number")
        try:
            value = float(value)
        except (OverflowError, ValueError):
            raise ParameterError("expression_range", "dimension expression must be finite and within ±1e12") from None
        if not math.isfinite(value) or abs(value) > 1e12:
            raise ParameterError("expression_range", "dimension expression must be finite and within ±1e12")
        return value

    def evaluate(node, depth=0):
        _context["nodes"] += 1
        if _context["nodes"] > MAX_EXPRESSION_EVALUATION_NODES:
            raise ParameterError("expression_complex", "parameter expression evaluation budget exceeded")
        if depth > 16:
            raise ParameterError("expression_complex", "dimension expression is too deeply nested")
        if isinstance(node, ast.Expression):
            return evaluate(node.body, depth + 1)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return bounded(node.value)
        if isinstance(node, ast.Name):
            name = node.id
            parameters = sk.get("parameters") or {}
            if name not in parameters:
                document_parameters = sk.get("_document_parameters") or {}
                if name in document_parameters:
                    row = document_parameters[name]
                    unit = _context.get("unit")
                    if unit is not None and row["unit"] not in ("", unit):
                        raise ParameterError("units", f"parameter {name!r} has incompatible units; expected {unit}",
                                             name=name, unit=unit)
                    return bounded(row["value"])
                raise ParameterError("missing", f"undefined sketch parameter {name!r}", name=name)
            if name in _stack:
                path = " → ".join((*_stack, name))
                raise ParameterError("cycle", f"parameter cycle: {path}", path=path)
            if len(_stack) >= 16:
                raise ParameterError("expression_complex", "parameter reference chain is too deep")
            if name not in _context["memo"]:
                _context["memo"][name] = evaluate_expression(
                    sk, parameters[name], _stack=(*_stack, name), _context=_context
                )
            return _context["memo"][name]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = evaluate(node.operand, depth + 1)
            return bounded(value if isinstance(node.op, ast.UAdd) else -value)
        if isinstance(node, ast.BinOp) and isinstance(
            node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)
        ):
            left = evaluate(node.left, depth + 1)
            right = evaluate(node.right, depth + 1)
            if isinstance(node.op, ast.Add):
                result = left + right
            elif isinstance(node.op, ast.Sub):
                result = left - right
            elif isinstance(node.op, ast.Mult):
                result = left * right
            elif isinstance(node.op, ast.Div):
                if right == 0:
                    raise ParameterError("division", "division by zero in dimension expression")
                result = left / right
            else:
                if abs(right) > 12:
                    raise ParameterError("exponent", "dimension exponent magnitude must be at most 12")
                try:
                    result = left**right
                except (OverflowError, ValueError, ZeroDivisionError) as exc:
                    raise ParameterError("exponent", f"invalid exponentiation: {exc}") from exc
            return bounded(result)
        raise ParameterError("expression", "dimension expressions allow only numbers, names, +, -, *, /, and **")

    return bounded(evaluate(tree))


def _validate_parameters(sk: dict) -> None:
    context = {"memo": {}, "nodes": 0}
    for name in sorted((sk.get("parameters") or {})):
        evaluate_expression(sk, name, _context=context)


def eval_variables(sk: dict) -> dict[str, float]:
    variables = sk.get("variables") or {}
    if not isinstance(variables, dict):
        raise SolverError("legacy sketch variables must be an object")
    return {name: evaluate_expression(sk, name) for name in sorted(variables)}


def _resolved_dimension(sk: dict, row: dict) -> float:
    kind = row["kind"]
    value = evaluate_expression(
        sk, row["expression"] if "expression" in row else row.get("value"),
        _context={"memo": {}, "nodes": 0, "unit": "deg" if kind == "angle" else "mm"},
    )
    if kind in {"distance", "radius", "diameter"} and value <= 0:
        raise ParameterError("positive", f"{kind} dimension must be positive", kind=kind)
    if kind == "angle":
        value = (value + 180.0) % 360.0 - 180.0
    return value


def _fixed_snapshot(sk: dict, entity: str, target=None) -> dict:
    snapshot = {"points": {}, "radii": {}}
    if target is not None and entity not in sk["points"]:
        raise SolverError("fixed target coordinates can only be applied to a point")
    if entity in sk["points"]:
        xy = list(sk["points"][entity])
        if target is not None:
            if not isinstance(target, (list, tuple)) or len(target) != 2:
                raise SolverError("fixed point target must be [u, v]")
            xy = [float(target[0]), float(target[1])]
            if any(not math.isfinite(value) for value in xy):
                raise SolverError("fixed point target must be finite")
        snapshot["points"][entity] = xy
    elif entity in sk["lines"]:
        for pid in line_points(sk["lines"][entity]):
            snapshot["points"][pid] = list(sk["points"][pid])
    elif entity in sk["circles"]:
        circle = sk["circles"][entity]
        snapshot["points"][circle["center"]] = list(sk["points"][circle["center"]])
        snapshot["radii"][entity] = float(circle["r"])
    elif entity in sk.get("splines", {}) or entity in sk.get("arcs", {}):
        for pid in _tools()._refs(sk, entity):
            snapshot["points"][pid] = list(sk["points"][pid])
    else:
        raise SolverError(f"fix needs a point, line, circle, or spline; got {entity!r}")
    return snapshot


def _capture_curvature_orientation(sk: dict, row: dict) -> None:
    system = to_system(sk)
    system._require("curvature", "spline", row["a"])
    _names, index = system._var_index()
    pos1, tangent1, _curv1 = system._spline_kinematics(
        row["a"], row["endpoint"], system._pack(), index
    )
    vx, vy = tangent1
    target = row["b"]
    if target in system.lines:
        _p1, _p2, _ax, _ay, _bx, _by, ux, uy, _length = system._line(
            system._pack(), index, target
        )
        row["orientation"] = 1.0 if vx * ux + vy * uy >= 0 else -1.0
    elif target in system.circles:
        _center, cx, cy, _radius = system._circle(system._pack(), index, target)
        rx, ry = pos1[0] - cx, pos1[1] - cy
        row["circle_direction"] = 1.0 if vx * -ry + vy * rx >= 0 else -1.0
        row["orientation"] = row["circle_direction"]
    elif target in system.splines:
        _pos2, tangent2, _curv2 = system._spline_kinematics(
            target, row.get("other_endpoint"), system._pack(), index
        )
        row["orientation"] = 1.0 if vx * tangent2[0] + vy * tangent2[1] >= 0 else -1.0
    else:
        raise SolverError("curvature target must be a line, circle, or open spline")


def _line_circle_pair(row: dict, lines: dict, circles: dict):
    a, b = row.get("a"), row.get("b")
    if a in lines and b in circles:
        return a, b
    if b in lines and a in circles:
        return b, a
    return None


def _nearest_line_circle_side(system: ConstraintSystem, line_id: str, circle_id: str) -> float:
    x = system._pack()
    _names, index = system._var_index()
    _p1, _p2, ax, ay, _bx, _by, ux, uy, _length = system._line(x, index, line_id)
    _center, cx, cy, _radius = system._circle(x, index, circle_id)
    return 1.0 if ux * (cy - ay) - uy * (cx - ax) >= 0.0 else -1.0


def _capture_tangent_side(sk: dict, row: dict, requested=None) -> None:
    pair = _line_circle_pair(row, sk.get("lines", {}), {**sk.get("circles", {}), **sk.get("arcs", {})})
    if pair is None:
        row.pop("line_side", None)
        return
    if requested in ("left", "right"):
        row["line_side"] = 1.0 if requested == "left" else -1.0
        return
    if isinstance(requested, bool) or requested not in (None, "auto", 1, -1, 1.0, -1.0):
        raise SolverError("line-circle tangent side must be auto, left, or right")
    if requested in (-1, -1.0):
        row["line_side"] = -1.0
        return
    if requested in (1, 1.0):
        row["line_side"] = 1.0
        return
    system = to_system(sk)
    row["line_side"] = _nearest_line_circle_side(system, *pair)


def _measured_distance(sk: dict, row: dict) -> float:
    a, b = row.get("a"), row.get("b")
    if b is None and a in sk.get("lines", {}):
        ends = [sk["points"][pid] for pid in line_points(sk["lines"][a])]
    elif a in sk.get("points", {}) and b in sk.get("points", {}):
        ends = [sk["points"][a], sk["points"][b]]
    else:
        raise SolverError("driven distance needs one line or two points")
    return math.dist(ends[0], ends[1])


def _refresh_driven(sk: dict) -> None:
    for con in sk.get("constraints", []):
        if con.get("driven"):
            con["value"] = _measured_distance(sk, con)


def _validate_candidate_constraint(sk: dict, row: dict) -> None:
    candidate = copy.deepcopy(sk)
    candidate.setdefault("constraints", []).append(copy.deepcopy(row))
    to_system(candidate).validate()


def add_constraint(sk: dict, kind: str, **kwargs) -> dict:
    if kind not in CONSTRAINT_KINDS:
        raise SolverError(f"unknown constraint {kind!r}")
    candidate = copy.deepcopy(sk)
    requested_id = kwargs.pop("id", None)
    if requested_id is None:
        cid = _nid(candidate, "c")
    else:
        if not isinstance(requested_id, str) or not requested_id:
            raise SolverError("constraint ID must be a non-empty string")
        cid = requested_id
    if any(existing.get("id") == cid for existing in candidate.get("constraints", [])):
        raise SolverError(f"duplicate constraint id {cid!r}")
    row = {"id": str(cid), "kind": kind, **kwargs}
    if kind == "tangent":
        row.setdefault("mode", "external")
        _capture_tangent_side(candidate, row, row.get("line_side"))
    if kind == "fix" and "snapshot" not in row:
        row["snapshot"] = _fixed_snapshot(candidate, row.get("a"), row.get("target"))
        row.pop("target", None)
    if "driven" in row:
        if row["driven"] is not True or kind != "distance":
            raise SolverError("driven dimensions are distance annotations with driven=true")
        if "value" in row or "expression" in row:
            raise SolverError("driven dimensions are measured, not entered")
        row["value"] = _measured_distance(candidate, row)
    elif kind in DIMENSION_KINDS:
        row["value"] = _resolved_dimension(candidate, row)
    if kind == "curvature":
        if row.get("endpoint") not in ("start", "end"):
            raise SolverError("curvature needs an explicit start/end spline endpoint")
        if row.get("b") in candidate.get("splines", {}) and row.get("other_endpoint") not in ("start", "end"):
            raise SolverError("curvature between splines needs an explicit endpoint on each spline")
        if row.get("b") in candidate.get("lines", {}) and row.get("other_endpoint") not in ("start", "end"):
            raise SolverError("curvature to a line needs an explicit line endpoint")
        _capture_curvature_orientation(candidate, row)
    _validate_candidate_constraint(candidate, row)
    candidate.setdefault("constraints", []).append(row)
    sk.clear()
    sk.update(candidate)
    return copy.deepcopy(row)


def to_system(sk: dict, *, allow_degenerate_lines=False) -> ConstraintSystem:
    sk = decode_legacy_sketch(sk)
    for key in ENTITY_COLLECTIONS:
        sk.setdefault(key, {})
    sk.setdefault("construction", [])
    sk.setdefault("centerlines", [])
    _tools().validate_entities(sk, allow_degenerate_lines=allow_degenerate_lines)
    _validate_entity_ids(sk)
    _validate_parameters(sk)
    sys_ = ConstraintSystem()
    for pid, xy in sk["points"].items():
        sys_.add_point(pid, xy[0], xy[1])
    for lid, ends in sk["lines"].items():
        if isinstance(ends, dict):
            validate_layer(ends.get("layer", "0"))
        ends = line_points(ends)
        sys_.add_line(lid, ends[0], ends[1])
    for cid, circ in sk["circles"].items():
        validate_layer(circ.get("layer", "0"))
        sys_.add_circle(cid, circ["center"], circ["r"])
    for aid, arc in sk["arcs"].items():
        center = sk["points"][arc["center"]]
        start = sk["points"][arc["start"]]
        sys_.add_circle(aid, arc["center"], math.dist(center, start))
        for endpoint in ("start", "end"):
            sys_.add_constraint("coincident", a=arc[endpoint], b=aid, id=f"{aid}:{endpoint}")
        if "points" in arc and arc.get("mode", "three_point") == "three_point":
            sys_.add_constraint("coincident", a=arc["points"][1], b=aid, id=f"{aid}:through")
    for sid, spline in (sk.get("splines") or {}).items():
        sys_.add_spline(sid, spline.get("points") or [], closed=spline.get("closed", False))
        sys_.splines[sid]["kind"] = spline.get("kind", "fit")
        for key in ("degree", "knots", "multiplicities", "weights"):
            if key in spline:
                sys_.splines[sid][key] = copy.deepcopy(spline[key])
    for con in sk["constraints"]:
        if con.get("driven"):
            _measured_distance(sk, con)
            continue
        payload = copy.deepcopy({k: v for k, v in con.items() if k != "kind"})
        tangent_pair = _line_circle_pair(con, sys_.lines, sys_.rounds) if con["kind"] == "tangent" else None
        if con["kind"] == "tangent" and payload.get("mode") is None:
            payload["mode"] = "internal" if payload.get("inner") else "external"
        if tangent_pair and payload.get("line_side") not in (1, -1, 1.0, -1.0):
            payload["line_side"] = _nearest_line_circle_side(sys_, *tangent_pair)
        if con["kind"] in DIMENSION_KINDS:
            payload["value"] = _resolved_dimension(sk, con)
        sys_.add_constraint(con["kind"], **payload)
    return sys_


def entity_pattern(sk: dict, kind: str, params: dict, pattern_id: str | None = None) -> dict:
    """Create or regenerate owned entities and solver relations atomically."""
    candidate = copy.deepcopy(sk)
    groups = candidate.setdefault("patterns", {})
    candidate.setdefault("arcs", {})
    if kind not in ("mirror", "rect", "circ"):
        raise SolverError("unknown sketch pattern type")
    allowed = {"entities", "suppressed"} | {
        "mirror": {"axis_ref", "axis_start", "axis_end"},
        "rect": {"count_u", "count_v", "spacing_u", "spacing_v", "dir_u", "dir_v"},
        "circ": {"count", "center", "angle_deg"},
    }[kind]
    if not isinstance(params, dict) or set(params) - allowed:
        raise SolverError("unknown sketch pattern parameters")
    if pattern_id is None:
        pattern_id = _nid(candidate, "pattern")
    elif pattern_id not in groups:
        raise SolverError("sketch pattern does not exist")
    previous = groups.get(pattern_id)
    config = copy.deepcopy(previous["params"] if previous else {})
    config.update(copy.deepcopy(params))
    if previous:
        for collection, ids in previous["owned"].items():
            for ident in ids:
                candidate[collection].pop(ident, None)
        candidate["constraints"] = [row for row in candidate["constraints"] if row.get("pattern_id") != pattern_id]
        candidate["construction_lines"] = [ident for ident in candidate.get("construction_lines", [])
                                           if ident not in previous["owned"]["lines"]]

    def number(value):
        if type(value) not in (int, float) or not math.isfinite(value):
            raise SolverError("sketch pattern requires finite numeric parameters")
        return float(value)

    def uv(value):
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            raise SolverError("sketch pattern requires UV vectors")
        return [number(v) for v in value]

    def count(value):
        if type(value) is not int or not 1 <= value <= 100:
            raise SolverError("sketch pattern counts must be integers from 1 to 100")
        return value

    entities = config.get("entities")
    if (not isinstance(entities, list) or not entities or any(type(ident) is not str for ident in entities)
            or len(set(entities)) != len(entities)):
        raise SolverError("select distinct sketch entities")
    sources = {}
    points = set()
    for ident in entities:
        collection = next((key for key in ("points", "lines", "circles", "splines", "arcs") if ident in candidate[key]), None)
        if collection is None:
            raise SolverError(f"missing sketch entity {ident!r}")
        sources[ident] = collection
        value = candidate[collection][ident]
        points.update(value["points"] if collection == "arcs" and "points" in value else _tools()._refs(candidate, ident))
    owned = {key: [] for key in ("points", "lines", "circles", "splines", "arcs")}

    def put(collection, ident, value):
        _ensure_entity_id_available(candidate, ident, collection)
        candidate[collection][ident] = value
        owned[collection].append(ident)
        return ident

    def relation(suffix, constraint_kind, **values):
        candidate["constraints"].append({"id": f"{pattern_id}-relation-{suffix}", "kind": constraint_kind,
                                         "pattern_id": pattern_id, **values})

    transforms = []
    axis = None
    if kind == "mirror":
        axis = config.get("axis_ref")
        if axis:
            if axis not in candidate["lines"] or axis in entities:
                raise SolverError("mirror axis must be an unselected sketch line")
            a, b = [candidate["points"][pid] for pid in line_points(candidate["lines"][axis])]
        else:
            a, b = uv(config.get("axis_start", [0, 0])), uv(config.get("axis_end", [0, 1]))
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        if length <= 1e-9:
            raise SolverError("mirror axis must have nonzero length")
        dx, dy = dx / length, dy / length
        matrix = [[2 * dx * dx - 1, 2 * dx * dy], [2 * dx * dy, 2 * dy * dy - 1]]
        offset = [a[i] - sum(matrix[i][j] * a[j] for j in range(2)) for i in range(2)]
        if not axis:
            p = put("points", f"{pattern_id}-axis-a", list(a))
            q = put("points", f"{pattern_id}-axis-b", list(b))
            axis = put("lines", f"{pattern_id}-axis", [p, q])
            candidate.setdefault("construction_lines", []).append(axis)
            relation("axis-fix", "fix", a=axis, snapshot=_fixed_snapshot(candidate, axis))
        transforms.append((1, matrix, offset))
    elif kind == "rect":
        nu, nv = count(config.get("count_u", 3)), count(config.get("count_v", 1))
        if nu * nv > 100:
            raise SolverError("sketch pattern total count exceeds 100")
        directions = [uv(config.get("dir_u", [1, 0])), uv(config.get("dir_v", [0, 1]))]
        spacings = [number(config.get("spacing_u", 5)), number(config.get("spacing_v", 5))]
        for i, n in enumerate((nu, nv)):
            length = math.hypot(*directions[i])
            if length <= 1e-9 and n > 1:
                raise SolverError("used sketch pattern directions must be nonzero")
            directions[i] = [v / length if length else 0 for v in directions[i]]
        for v in range(nv):
            for u in range(nu):
                if u or v:
                    transforms.append((v * nu + u, [[1, 0], [0, 1]],
                                       [u * spacings[0] * directions[0][i] + v * spacings[1] * directions[1][i] for i in range(2)]))
    else:
        n = count(config.get("count", 4))
        center = uv(config.get("center", [0, 0]))
        angle = number(config.get("angle_deg", 360))
        if not 0 < abs(angle) <= 360:
            raise SolverError("circular sketch pattern span must be nonzero within +/-360 degrees")
        for ident, collection in sources.items():
            value = candidate[collection][ident]
            ids = _tools()._refs(candidate, ident)
            reference = [sum(candidate["points"][pid][i] for pid in ids) / len(ids) for i in range(2)]
            if math.dist(reference, center) <= 1e-9:
                raise SolverError("circular sketch pattern radius must be nonzero")
        for i in range(1, n):
            theta = math.radians(angle * i / (n if abs(angle) == 360 else max(1, n - 1)))
            c, s = math.cos(theta), math.sin(theta)
            matrix = [[c, -s], [s, c]]
            transforms.append((i, matrix, [center[j] - sum(matrix[j][k] * center[k] for k in range(2)) for j in range(2)]))
    suppressed = config.get("suppressed", [])
    valid_instances = {instance for instance, _, _ in transforms}
    if (not isinstance(suppressed, list) or any(type(i) is not int or i not in valid_instances for i in suppressed)
            or len(set(suppressed)) != len(suppressed)):
        raise SolverError("suppression requires distinct non-seed instance indices")
    if len(points) * len(transforms) > 200:
        raise SolverError("sketch pattern exceeds 200 copied control points")
    for instance, matrix, offset in transforms:
        if instance in suppressed:
            continue
        mapping = {}
        for pid in sorted(points):
            point = candidate["points"][pid]
            copied = f"{pattern_id}-{instance}-{pid}"
            put("points", copied, [sum(matrix[i][j] * point[j] for j in range(2)) + offset[i] for i in range(2)])
            mapping[pid] = copied
            if kind == "mirror":
                relation(f"{instance}-{pid}", "symmetry", a=pid, b=copied, line=axis)
            else:
                relation(f"{instance}-{pid}", "pattern_transform", a=pid, b=copied, matrix=matrix, offset=offset)
        for ident, collection in sources.items():
            if collection == "points":
                continue
            value = candidate[collection][ident]
            copied = f"{pattern_id}-{instance}-{ident}"
            if collection == "lines":
                put(collection, copied, [mapping[pid] for pid in value])
            elif collection == "circles":
                put(collection, copied, {"center": mapping[value["center"]], "r": value["r"]})
                relation(f"radius-{instance}-{ident}", "equal", a=ident, b=copied)
            elif collection == "arcs":
                row = copy.deepcopy(value)
                for key in ("center", "start", "end"):
                    if row[key] in mapping:
                        row[key] = mapping[row[key]]
                    else:
                        del row[key]
                if "points" in row:
                    row["points"] = [mapping[pid] for pid in row["points"]]
                if kind == "mirror":
                    row["ccw"] = not row["ccw"]
                    if row.get("mode") == "center_start_end":
                        row["clockwise"] = not row.get("clockwise", False)
                put(collection, copied, row)
            else:
                put(collection, copied, {**copy.deepcopy(value), "points": [mapping[pid] for pid in value["points"]]})
    groups[pattern_id] = {"kind": kind, "params": config, "owned": owned}
    solved = _commit_candidate(sk, candidate)
    return {"id": pattern_id, **copy.deepcopy(groups[pattern_id]), "solved": solved}


def _commit_candidate(sk: dict, candidate: dict) -> dict:
    for con in candidate.get("constraints", []):
        if con.get("kind") in DIMENSION_KINDS:
            con["value"] = _resolved_dimension(candidate, con)
    solved = solve(candidate)
    if not solved.get("ok"):
        error = SolverError(solved.get("diagnosis") or "Sketch constraint update failed")
        error.sketch_diagnostics = {
            key: copy.deepcopy(solved.get(key)) for key in (
                "status", "dof", "can_drag", "ok", "diagnosis", "residual", "rank",
                "constraint_residuals", "constraint_row_residuals", "conflict_constraint_ids",
                "redundant_constraint_ids", "conflict_analysis", "failure_type",
            )
        }
        raise error
    sk.clear()
    sk.update(candidate)
    return solved


def update_constraint(sk: dict, cid: str, updates: dict) -> dict:
    candidate = copy.deepcopy(sk)
    row = next((con for con in candidate["constraints"] if con.get("id") == cid), None)
    if row is None:
        raise SolverError(f"unknown constraint {cid!r}")
    if "kind" in updates and updates["kind"] != row["kind"]:
        raise SolverError("constraint kind cannot be changed; delete and add a new constraint")
    if row["kind"] == "fix" and any(
        key in updates and updates[key] != row.get(key) for key in ("a", "b", "line", "snapshot")
    ):
        raise SolverError("fixed geometry cannot be retargeted; delete and add a new fix constraint")
    if row.get("driven") and any(key in updates for key in ("value", "expression", "driven")):
        raise SolverError("driven dimension is a read-only measurement and cannot move geometry")
    references_changed = any(
        key in updates and updates[key] != row.get(key) for key in ("a", "b")
    )
    if "value" in updates and "expression" not in updates:
        row.pop("expression", None)
    row.update({key: copy.deepcopy(value) for key, value in updates.items() if key not in ("id", "kind")})
    if row.get("driven"):
        row["value"] = _measured_distance(candidate, row)
    elif row["kind"] in DIMENSION_KINDS:
        row["value"] = _resolved_dimension(candidate, row)
    if row["kind"] == "curvature":
        _capture_curvature_orientation(candidate, row)
    if row["kind"] == "tangent":
        requested_side = updates.get("line_side")
        if requested_side is None and not references_changed:
            requested_side = row.get("line_side")
        _capture_tangent_side(candidate, row, requested_side)
    _validate_candidate_constraint({**candidate, "constraints": [
        con for con in candidate["constraints"] if con.get("id") != cid
    ]}, row)
    _commit_candidate(sk, candidate)
    return next(con for con in sk["constraints"] if con["id"] == cid)


def remove_constraints(sk: dict, *, cid: str | None = None, entity: str | None = None, kind: str | None = None) -> list[dict]:
    candidate = copy.deepcopy(sk)
    removed = []
    kept = []
    for con in candidate.get("constraints", []):
        snapshot = con.get("snapshot") or {}
        refs = {con.get(key) for key in ("a", "b", "line")}
        refs |= set(snapshot.get("points", {}))
        refs |= set(snapshot.get("radii", {}))
        matches = (cid is None or con.get("id") == cid) and (kind is None or con.get("kind") == kind)
        matches = matches and (entity is None or entity in refs)
        (removed if matches else kept).append(con)
    if not removed:
        raise SolverError("no matching sketch constraint")
    candidate["constraints"] = kept
    _commit_candidate(sk, candidate)
    return removed


def set_parameter(sk: dict, name: str, expression) -> dict:
    if not isinstance(name, str) or not PARAMETER_NAME.fullmatch(name) or keyword.iskeyword(name):
        raise SolverError("parameter name must be an ASCII identifier")
    candidate = copy.deepcopy(sk)
    candidate.setdefault("parameters", {})[name] = str(expression) if isinstance(expression, str) else expression
    _validate_parameters(candidate)
    _commit_candidate(sk, candidate)
    return {"name": name, "expression": candidate["parameters"][name], "value": evaluate_expression(candidate, name)}


def remove_parameter(sk: dict, name: str) -> dict:
    candidate = copy.deepcopy(sk)
    parameters = candidate.get("parameters") or {}
    if name not in parameters:
        raise SolverError(f"unknown sketch parameter {name!r}")
    del parameters[name]
    _validate_parameters(candidate)
    _commit_candidate(sk, candidate)
    return {"name": name, "removed": True}


def set_variable(sk: dict, name: str, value: float | None = None, expr: str | None = None) -> dict:
    name = str(name).strip()
    if not isinstance(name, str) or not PARAMETER_NAME.fullmatch(name) or keyword.iskeyword(name):
        raise SolverError(f"bad variable name {name!r}")
    if expr is not None and value is not None:
        raise SolverError("variable takes value or expr, not both")
    if expr is None and value is None:
        raise SolverError("variable needs value or expr")
    row = {"expr": str(expr).strip()} if expr is not None else {"value": float(value)}
    candidate = copy.deepcopy(sk)
    candidate.setdefault("variables", {})[name] = row
    if "parameters" in candidate:
        candidate["parameters"][name] = row.get("expr", row.get("value"))
    sk.clear()
    sk.update(candidate)
    return copy.deepcopy(row)


def apply_solved(sk: dict, solved: dict) -> dict:
    source = copy.deepcopy(sk)
    for pid, xy in solved.get("points", {}).items():
        if pid in sk["points"]:
            sk["points"][pid] = [float(xy[0]), float(xy[1])]
    for cid, circ in solved.get("circles", {}).items():
        if cid in sk["circles"]:
            sk["circles"][cid]["r"] = float(circ["r"])
    _tools().refresh_three_point_arcs(sk)
    encoded = encode_legacy_sketch(sk, source)
    sk.clear()
    sk.update(encoded)
    if "variables" in sk:
        sk["_variables_eval"] = eval_variables(sk)
    return sk


LINE_COLLAPSE_TOL = 1e-6


def _reject_collapsed_lines(sk: dict, out: dict) -> dict:
    if not out.get("ok"):
        return out
    points = {**sk["points"], **out.get("points", {})}
    for lid, row in sk.get("lines", {}).items():
        a, b = line_points(row)
        if math.dist(points[a], points[b]) <= LINE_COLLAPSE_TOL:
            return {**out, "ok": False, "status": "failed", "diagnosis": f"line {lid!r} would collapse to zero length"}
    return out


def solve(sk: dict, *, refine_accepted=False) -> dict:
    sys_ = to_system(sk, allow_degenerate_lines=True)
    out = _reject_collapsed_lines(sk, sys_.solve(refine_accepted=refine_accepted))
    if out["ok"]:
        apply_solved(sk, out)
        _refresh_driven(sk)
    return out


def drag(sk: dict, pid: str, u: float, v: float, *, refine_accepted=False) -> dict:
    sys_ = to_system(sk)
    out = _reject_collapsed_lines(sk, sys_.drag(pid, u, v, refine_accepted=refine_accepted))
    if out["ok"]:
        apply_solved(sk, out)
        _refresh_driven(sk)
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
    if sp.get("kind") in ("bezier", "blend"):
        degree = len(ctrl) - 1
        return [[sum(math.comb(degree, j) * (1-t)**(degree-j) * t**j * p[axis]
                     for j, p in enumerate(ctrl)) for axis in (0, 1)]
                for t in (i / 128 for i in range(129))]
    if sp.get("kind") == "control":
        from scipy.interpolate import BSpline
        degree = sp.get("degree", min(3, len(ctrl)-1))
        knots = ([k for k, n in zip(sp["knots"], sp["multiplicities"]) for _ in range(n)] if "knots" in sp else
                 [0.] * (degree+1) + [i/(len(ctrl)-degree) for i in range(1, len(ctrl)-degree)] + [1.] * (degree+1))
        weights = sp.get("weights", [1.] * len(ctrl))
        curve = BSpline(knots, [[p[axis]*w for axis in (0, 1)] for p, w in zip(ctrl, weights)], degree)
        denominator = BSpline(knots, weights, degree)
        lower, upper = knots[degree], knots[-degree-1]
        return [(curve(t)/denominator(t)).tolist() for t in (lower+(upper-lower)*i/128 for i in range(129))]
    return _catmull_rom(ctrl, int(sp.get("samples") or 32), bool(sp.get("closed")))


def _add_three_point_arc(sk: dict, points, aid: str | None = None, mode="three_point", *, update=False) -> str:
    candidate = copy.deepcopy(sk)
    _tools().refresh_three_point_arcs(candidate)
    if len(points) != 3:
        raise SolverError("arc requires three finite points")
    ids = [p if isinstance(p, str) and p in candidate["points"] else add_point(candidate, *p)
           if isinstance(p, (list, tuple)) and len(p) == 2 else None for p in points]
    if None in ids:
        raise SolverError("arc references missing points")
    coordinates = [candidate["points"][pid] for pid in ids]
    cx, cy, radius = _solver.arc_circle(coordinates, mode)
    if mode == "center_start_end":
        end = coordinates[-1]
        length = math.hypot(end[0]-cx, end[1]-cy)
        if length <= 1e-9:
            raise SolverError("arc radius and sweep must be nonzero")
        candidate["points"][ids[-1]] = [cx+(end[0]-cx)*radius/length, cy+(end[1]-cy)*radius/length]
        if math.dist(candidate["points"][ids[1]], candidate["points"][ids[2]]) <= 1e-9:
            raise SolverError("arc radius and sweep must be nonzero")
    aid = aid or _nid(candidate, "arc")
    previous = {}
    if update:
        if aid not in candidate.get("arcs", {}) or any(aid in group.get("owned", {}).get("arcs", []) for group in candidate.get("patterns", {}).values()):
            raise SolverError("edit patterned arcs through their source points")
        previous = candidate["arcs"][aid]
        if "points" in previous and previous.get("mode", "three_point") == mode:
            old = previous["points"]
        elif mode == "center_start_end":
            old = [previous["center"], previous["start"], previous["end"]]
        else:
            old = [previous["start"], add_point(candidate, *candidate["points"][ids[1]]), previous["end"]]
        for pid, xy in zip(old, [candidate["points"][pid] for pid in ids]):
            candidate["points"][pid] = list(xy)
        for pid in set(ids)-set(old)-set(sk["points"]):
            candidate["points"].pop(pid)
        ids = old
    else:
        _ensure_entity_id_available(candidate, aid, "arcs")
    candidate.setdefault("arcs", {})[aid] = {"points": ids, "mode": mode}
    if previous and mode == "three_point":
        candidate["arcs"][aid]["center"] = previous["center"]
    elif previous and (previous.get("mode") == mode or "points" not in previous):
        candidate["arcs"][aid]["clockwise"] = previous.get("clockwise", not previous.get("ccw", True))
    _tools().refresh_three_point_arcs(candidate)
    if update:
        for group_id, group in list(candidate.get("patterns", {}).items()):
            if aid in group.get("params", {}).get("entities", []):
                entity_pattern(candidate, group["kind"], {}, group_id)
    sk.clear()
    sk.update(candidate)
    return aid


def add_arc(sk: dict, *args, **kwargs) -> str:
    if {"center", "start", "end"} & set(kwargs):
        return _add_arc_entity(sk, *args, **kwargs)
    points = args[0] if args else kwargs.get("points")
    is_three_point = (
        isinstance(points, (list, tuple))
        and len(points) == 3
        and all(isinstance(point, str) or isinstance(point, (list, tuple)) and len(point) == 2 for point in points)
    )
    if is_three_point:
        return _add_three_point_arc(sk, *args, **kwargs)
    return _add_arc_entity(sk, *args, **kwargs)


def closed_loop_uv(sk: dict) -> list[list[float]]:
    """Walk a closed polyline from shared line endpoints, closed spline, or circle."""
    if sk.get("arcs") or sk.get("ellipses") or sk.get("construction"):
        return _tools().profile_uv(sk)
    sk.setdefault("splines", {})
    # Prefer a closed spline when present.
    for sid, sp in sk["splines"].items():
        if sp.get("closed"):
            return sample_spline_uv(sk, sid)
    lines = {lid: ends for lid, ends in sk["lines"].items() if lid not in sk.get("construction_lines", [])}
    if lines:
        adj: dict[str, list[tuple[str, str, str]]] = {}
        for lid, line in lines.items():
            a, b = line_points(line)
            adj.setdefault(a, []).append((b, "line", lid))
            adj.setdefault(b, []).append((a, "line", lid))
        start = line_points(next(iter(lines.values())))[0]
        loop = [start]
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


# ---------------------------------------------------------------------------
# Sketch edit tools (Option G): trim / extend / offset / fillet / mirror
# ---------------------------------------------------------------------------


def extend_to(sk: dict, target: str, to: str):
    if target not in sk.get("lines", {}):
        raise SolverError("extend currently supports lines")
    a, b = line_points(sk["lines"][target])
    before = {a: list(sk["points"][a]), b: list(sk["points"][b])}
    _run_canonical_tool(sk, "extend", target, "nearest", cutter_id=to)
    moved = next((pid for pid in (a, b) if sk["points"][pid] != before[pid]), None)
    if moved is None:
        raise SolverError(f"no extend intersection between {target} and {to}")
    return {"target": target, "to": to, "point": moved, "at": list(sk["points"][moved])}
def trim_to(sk: dict, target: str, cutter: str, keep=None):
    if target not in sk.get("lines", {}):
        raise SolverError("trim currently supports lines")
    source = copy.deepcopy(sk)
    if keep is None:
        canonical = decode_legacy_sketch(sk)
        a_id, b_id = line_points(canonical["lines"][target])
        start, end = canonical["points"][a_id], canonical["points"][b_id]
        keep = [(start[0] + end[0]) * 0.25, (start[1] + end[1]) * 0.25]
    else:
        if not isinstance(keep, (list, tuple)) or len(keep) != 2:
            raise SolverError("trim keep point must contain two coordinates")
        keep = [float(keep[0]), float(keep[1])]
    a_id, b_id = line_points(sk["lines"][target])
    a, b = sk["points"][a_id], sk["points"][b_id]
    pick = a_id if math.dist(a, keep) >= math.dist(b, keep) else b_id
    result = _run_canonical_tool(sk, "trim", target, pick, cutter_id=cutter)
    if not result:
        raise SolverError("trim removed the target without retaining a segment")
    selected = min(
        result,
        key=lambda entity_id: min(
            math.dist(sk["points"][pid], keep) for pid in line_points(sk["lines"][entity_id])
        ),
    )
    for entity_id in result:
        if entity_id != selected:
            sk["lines"].pop(entity_id, None)
    line = sk["lines"].pop(selected)
    sk["lines"][target] = line
    endpoint_ids = set(line_points(source["lines"][target]))
    intersection_id = next((pid for pid in line_points(line) if pid not in endpoint_ids), None)
    return {
        "target": target,
        "cutter": cutter,
        "point": intersection_id,
        "at": list(sk["points"][intersection_id]) if intersection_id else None,
    }
def offset_loop(sk: dict, distance: float):
    construction = {str(entity_id) for entity_id in (sk.get("construction") or [])}
    construction.update(str(entity_id) for entity_id in (sk.get("construction_lines") or []))
    lines = [entity_id for entity_id in sk.get("lines", {}) if entity_id not in construction]
    if len(lines) < 3:
        raise SolverError("offset needs a closed polyline of at least 3 lines")
    result = _run_canonical_tool(sk, "offset", lines, -float(distance))
    for entity_id in lines:
        sk["lines"].pop(entity_id, None)
    sk["constraints"] = [
        row for row in sk.get("constraints", [])
        if row.get("a") not in lines and row.get("b") not in lines
    ]
    points = list(dict.fromkeys(
        point_id for entity_id in result for point_id in line_points(sk["lines"][entity_id])
    ))
    return {"points": points, "lines": result, "distance": float(distance)}
def fillet_corner(sk: dict, a: str, b: str, radius: float) -> dict:
    aid = _run_canonical_tool(sk, "fillet", a, b, radius)
    arc = sk["arcs"][aid]
    return {"arc": aid, "a": a, "b": b, "radius": float(radius),
            "center": arc["center"], "start": arc["start"], "end": arc["end"]}
def mirror_entities(sk: dict, axis: str, entities: list[str] | None = None):
    if axis not in sk.get("lines", {}):
        raise SolverError("mirror axis must be a line")
    if entities is None:
        construction = {str(entity_id) for entity_id in (sk.get("construction") or [])}
        entities = (
            [eid for eid in sk.get("lines", {}) if eid != axis and eid not in construction]
            + [eid for eid in sk.get("circles", {}) if eid not in construction]
            + [eid for eid in sk.get("arcs", {}) if eid not in construction]
        )
    return _run_canonical_tool(sk, "mirror", entities, axis)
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
        **{key: {eid: {**copy.deepcopy(entity), "samples_uv": sample_entity_uv(sk, eid)}
                  for eid, entity in (sk.get(key) or {}).items()}
           for key in ("arcs", "ellipses", "conics", "texts")},
        "centerlines": list(sk.get("centerlines", [])),
        "tool_parameters": copy.deepcopy(sk.get("tool_parameters", {})),
        "plane": copy.deepcopy(sk.get("plane")),
        "points": copy.deepcopy(sk["points"]),
        "lines": copy.deepcopy(sk["lines"]),
        "circles": copy.deepcopy(sk["circles"]),
        "splines": splines,
        "projected": copy.deepcopy(sk.get("projected") or {}),
        "arcs": arcs,
        "construction": list(sk.get("construction") or []),
        "variables": copy.deepcopy(sk.get("variables") or {}),
        "variables_eval": copy.deepcopy(sk.get("_variables_eval") or eval_variables(sk)),
        "constraints": copy.deepcopy(sk["constraints"]),
        "status": solved.get("status"),
        "dof": solved.get("dof"),
        "rank": solved.get("rank"),
        "can_drag": solved.get("can_drag"),
        "ok": solved.get("ok"),
        "diagnosis": solved.get("diagnosis"),
        "conflicts": list(solved.get("conflicts") or []),
        "residual": solved.get("residual"),
        "constraint_residuals": copy.deepcopy(solved.get("constraint_residuals") or {}),
        "constraint_row_residuals": copy.deepcopy(solved.get("constraint_row_residuals") or {}),
        "conflict_constraint_ids": list(solved.get("conflict_constraint_ids") or []),
        "redundant_constraint_ids": list(solved.get("redundant_constraint_ids") or []),
        "conflict_analysis": solved.get("conflict_analysis"),
        "failure_type": solved.get("failure_type"),
        "parameters": copy.deepcopy(sk.get("parameters") or {}),
    }


def _tools():
    name = "phase3_sketch_tools"
    if name not in sys.modules:
        path = Path(__file__).with_name("sketch_tools.py")
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return sys.modules[name]


def sample_entity_uv(sk: dict, entity_id: str):
    return _tools().sample_entity_uv(sk, entity_id)


def sample_arc_uv(sk: dict, arc_id: str):
    return _tools().sample_entity_uv(sk, arc_id)
