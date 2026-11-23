"""Pure sheet-metal definitions and commands. Units: millimetres and degrees."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase0"))
import sheet_metal_kernel as kernel


CORNER_MODES = ("no_replacement", "intersection", "full_round", "round_with_radius")


def strict(value, required, optional=()):
    if type(value) is not dict or not set(required) <= set(value) or set(value) - set(required) - set(optional):
        raise ValueError(f"expected fields {sorted(required)}; optional {sorted(optional)}")


def number(value, name, minimum=None, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    if (positive and value <= 0) or (minimum is not None and value < minimum):
        raise ValueError(f"invalid {name}")
    return float(value)


def point(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError("expected a 2D point")
    return [number(v, "coordinate") for v in value]


def cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def intersect(a, b, c, d):
    a, b, c, d = [np.asarray(p, dtype=float) for p in (a, b, c, d)]
    ab, cd = b - a, d - c
    denominator = cross(ab, cd)
    if abs(denominator) < 1e-10:
        if abs(cross(c - a, ab)) > 1e-10:
            return False
        axis = int(abs(ab[1]) > abs(ab[0]))
        return max(min(a[axis], b[axis]), min(c[axis], d[axis])) <= min(max(a[axis], b[axis]), max(c[axis], d[axis])) + 1e-10
    return -1e-10 <= cross(c - a, cd) / denominator <= 1 + 1e-10 and -1e-10 <= cross(c - a, ab) / denominator <= 1 + 1e-10


def polygon(value, closed=True):
    if type(value) is not list:
        raise ValueError("profile must be a list")
    points = [point(p) for p in value]
    if closed and len(points) > 1 and points[0] == points[-1]:
        points.pop()
    if len(points) < (3 if closed else 2):
        raise ValueError("too few profile points")
    edges = list(zip(points, points[1:] + (points[:1] if closed else [])))
    if any(math.dist(a, b) < 1e-9 for a, b in edges):
        raise ValueError("zero-length profile edge")
    for i, (a, b) in enumerate(edges):
        for j in range(i + 1, len(edges)):
            c, d = edges[j]
            if j == i + 1 or (closed and i == 0 and j == len(edges) - 1):
                continue
            if intersect(a, b, c, d):
                raise ValueError("self-intersecting profile")
    for i in range(1, len(points) - (0 if closed else 1)):
        before = np.array(points[i]) - points[i - 1]
        after = np.array(points[(i + 1) % len(points)]) - points[i]
        if abs(cross(before, after)) < 1e-10 and before @ after < 0:
            raise ValueError("profile doubles back")
    if closed:
        area = sum(cross(a, b) for a, b in edges) / 2
        if abs(area) < 1e-9:
            raise ValueError("zero-area profile")
        if area < 0:
            points.reverse()
    return points


def default_rule():
    return {"name": "Default", "description": "", "units": "mm", "material": "Steel",
            "thickness": 1.5, "bend_radius": 2.0, "k_factor": 0.42, "min_gap": 0.5,
            "unfold": {"method": "k_factor"},
            "bend_relief": {"shape": "straight", "width": 2.0, "depth": 3.0, "remnant": 0.0},
            "corner_relief_2": {"shape": "round", "size": 2.0},
            "corner_relief_3": {"shape": "intersection", "size": 2.0}}


def validate_tables(tables):
    if type(tables) is not dict:
        raise ValueError("bend tables must be named")
    for name, rows in tables.items():
        if not isinstance(name, str) or not name.strip() or type(rows) is not list:
            raise ValueError("invalid bend table")
        seen = []
        for row in rows:
            strict(row, {"thickness", "bend_radius", "angle", "allowance"})
            number(row["thickness"], "thickness", positive=True)
            number(row["bend_radius"], "bend_radius", minimum=0)
            angle_value(row["angle"])
            number(row["allowance"], "allowance", positive=True)
            key = tuple(row[k] for k in ("thickness", "bend_radius", "angle"))
            if any(all(abs(a - b) <= 1e-9 for a, b in zip(key, old)) for old in seen):
                raise ValueError("duplicate bend table row")
            seen.append(key)


def validate_rule(rule, tables=None):
    strict(rule, set(default_rule()) - {"corner_relief_3"}, {"corner_relief_3"})
    for name in ("name", "description", "material"):
        if type(rule[name]) is not str or (name == "name" and not rule[name].strip()):
            raise ValueError(f"invalid rule {name}")
    if rule["units"] != "mm":
        raise ValueError("sheet-metal units must be mm")
    number(rule["thickness"], "thickness", positive=True)
    number(rule["bend_radius"], "bend_radius", minimum=0)
    if not 0 <= number(rule["k_factor"], "k_factor") <= 1:
        raise ValueError("k_factor must be between 0 and 1")
    number(rule["min_gap"], "min_gap", positive=True)
    relief = rule["bend_relief"]
    strict(relief, {"shape", "width", "depth", "remnant"})
    if relief["shape"] not in ("straight", "round", "tear"):
        raise ValueError("invalid bend relief shape")
    for key in ("width", "depth"):
        number(relief[key], key, positive=True)
    number(relief["remnant"], "remnant", minimum=0)
    corner = rule["corner_relief_2"]
    strict(corner, {"shape", "size"})
    if corner["shape"] not in ("round", "square"):
        raise ValueError("invalid corner relief shape")
    number(corner["size"], "size", positive=True)
    if "corner_relief_3" in rule:
        corner = rule["corner_relief_3"]
        strict(corner, {"shape", "size"})
        if corner["shape"] not in CORNER_MODES:
            raise ValueError("invalid 3-bend corner relief shape")
        number(corner["size"], "size", positive=True)
    method = rule["unfold"]
    if type(method) is not dict:
        raise ValueError("invalid unfold method")
    if method.get("method") == "k_factor":
        strict(method, {"method"})
    elif method.get("method") == "bend_table":
        strict(method, {"method", "table"})
        if type(method["table"]) is not str or method["table"] not in (tables or {}):
            raise ValueError("missing bend table")
    else:
        raise ValueError("unknown unfold method")
    validate_tables(tables or {})
    return copy.deepcopy(rule)


@dataclass
class RuleSet:
    rules: dict = field(default_factory=dict)
    tables: dict = field(default_factory=dict)


def sm_rule(model: RuleSet, rule):
    rule = validate_rule(rule, model.tables)
    result = copy.deepcopy(model)
    result.rules[rule["name"]] = rule
    return result


def angle_value(angle, signed=False):
    angle = number(angle, "angle")
    if not 0 < (abs(angle) if signed else angle) < 180:
        raise ValueError("bend angle must be strictly between 0 and 180 degrees")
    return angle


def bend_values(rule, angle, override=None, tables=None):
    validate_rule(rule, tables)
    angle_value(angle, signed=True)
    override = {} if override is None else override
    strict(override, set(), {"bend_radius", "k_factor"})
    radius = number(override.get("bend_radius", rule["bend_radius"]), "bend_radius", minimum=0)
    k = number(override.get("k_factor", rule["k_factor"]), "k_factor")
    if not 0 <= k <= 1:
        raise ValueError("k_factor must be between 0 and 1")
    neutral = radius + k * rule["thickness"]
    allowance = math.radians(abs(angle)) * neutral
    if rule["unfold"]["method"] == "bend_table":
        rows = (tables or {})[rule["unfold"]["table"]]
        match = [row for row in rows if all(abs(row[key] - value) <= 1e-9 for key, value in (
            ("thickness", rule["thickness"]), ("bend_radius", radius), ("angle", abs(angle))))]
        if not match:
            raise ValueError("missing bend table row for thickness, radius and angle")
        allowance = match[0]["allowance"]
    if allowance <= 0:
        raise ValueError("neutral bend allowance must be positive")
    return radius, k, allowance


@dataclass
class SheetModel:
    rule: dict
    thickness: float
    faces: list
    bends: list = field(default_factory=list)
    cuts: list = field(default_factory=list)
    tables: dict = field(default_factory=dict)
    id: str = "sheet1"
    frame: list = field(default_factory=lambda: np.eye(4).tolist())
    flat_patterns: dict = field(default_factory=dict)
    corner_reliefs: list = field(default_factory=list)

    @property
    def rule_name(self):
        return self.rule["name"]

    def source_definition(self):
        result = asdict(self)
        result.pop("flat_patterns")
        if not result["corner_reliefs"]:
            result.pop("corner_reliefs")
        return result

    @property
    def revision(self):
        return canonical_hash(self.source_definition())

    @property
    def solid(self):
        return kernel.build(self)["solid"]


def canonical_hash(value):
    if isinstance(value, SheetModel) or isinstance(value, RuleSet):
        value = asdict(value)
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def require_sheet(model):
    if not isinstance(model, SheetModel) or not model.faces:
        raise ValueError("requires a sheet body")


def validate_model(model):
    require_sheet(model)
    validate_rule(model.rule, model.tables)
    number(model.thickness, "thickness", positive=True)
    if type(model.id) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", model.id):
        raise ValueError("invalid sheet body id")
    if abs(model.thickness - model.rule["thickness"]) > 1e-6:
        raise ValueError("sheet thickness differs from rule")
    ids = set()
    for face in model.faces:
        strict(face, {"id", "polygon"})
        if type(face["id"]) is not str or not face["id"] or face["id"] in ids:
            raise ValueError("duplicate or invalid face id")
        ids.add(face["id"])
        polygon(face["polygon"])
    children = set()
    for bend in model.bends:
        strict(bend, {"id", "line", "parent", "child", "angle", "inner_radius", "k_factor", "allowance", "state", "override"})
        if bend["id"] in ids or type(bend["id"]) is not str:
            raise ValueError("duplicate bend id")
        ids.add(bend["id"])
        if bend["parent"] not in {f["id"] for f in model.faces} or bend["child"] not in {f["id"] for f in model.faces}:
            raise ValueError("bend references missing face")
        if bend["child"] in children:
            raise ValueError("face has multiple parent bends")
        children.add(bend["child"])
        polygon(bend["line"], closed=False)
        if len(bend["line"]) != 2:
            raise ValueError("bend line must have two endpoints")
        if bend["state"] not in ("folded", "unfolded"):
            raise ValueError("invalid bend state")
        r, k, ba = bend_values(model.rule, bend["angle"], bend["override"], model.tables)
        for key in ("inner_radius", "k_factor", "allowance"):
            number(bend[key], key, minimum=0)
        if any(abs(a - b) > 1e-9 for a, b in zip((r, k, ba), (bend["inner_radius"], bend["k_factor"], bend["allowance"]))):
            raise ValueError("inconsistent bend values")
    if len(children) != len(model.faces) - 1 or model.faces[0]["id"] in children:
        raise ValueError("sheet must be a connected face tree")
    for cut in model.cuts:
        if cut.get("shape") == "round":
            strict(cut, {"kind", "shape", "center", "radius"})
            point(cut["center"])
            number(cut["radius"], "radius", positive=True)
        else:
            strict(cut, {"kind", "polygon"}, {"round_end"})
            polygon(cut["polygon"])
            if "round_end" in cut:
                if cut["kind"] != "relief":
                    raise ValueError("rounded end is only valid for bend relief")
                strict(cut["round_end"], {"center", "radius"})
                point(cut["round_end"]["center"])
                number(cut["round_end"]["radius"], "radius", positive=True)
        if cut["kind"] not in ("relief", "corner_relief", "rip"):
            raise ValueError("invalid cut kind")
    for relief in model.corner_reliefs:
        strict(relief, {"bends", "shape", "size", "cut_area"})
        if (type(relief["bends"]) is not list or len(relief["bends"]) != 3
                or any(type(b) is not str for b in relief["bends"])
                or len(set(relief["bends"])) != 3
                or not set(relief["bends"]) <= {b["id"] for b in model.bends}):
            raise ValueError("3-bend corner relief needs three distinct known bends")
        if relief["shape"] not in CORNER_MODES:
            raise ValueError("invalid 3-bend corner relief shape")
        number(relief["size"], "size", positive=True)
        number(relief["cut_area"], "cut_area", minimum=0)
    frame = np.asarray(model.frame, dtype=float)
    if frame.shape != (4, 4) or not np.isfinite(frame).all() or not np.allclose(frame[3], [0, 0, 0, 1]) or not np.allclose(frame[:3, :3].T @ frame[:3, :3], np.eye(3)) or not math.isclose(np.linalg.det(frame[:3, :3]), 1):
        raise ValueError("sheet placement must be a rigid transform")
    if type(model.flat_patterns) is not dict or len(model.flat_patterns) > 1:
        raise ValueError("only one flat pattern per body")
    for flat_id, pattern in model.flat_patterns.items():
        if type(flat_id) is not str or not flat_id:
            raise ValueError("invalid flat pattern id")
        strict(pattern, {"source_body_id", "snapshot"})
        if type(pattern["source_body_id"]) is not str:
            raise ValueError("invalid flat pattern source")
        snapshot = pattern["snapshot"]
        strict(snapshot, {"outline", "length", "width", "area", "thickness", "bend_lines", "source_revision"})
        for key in ("length", "width", "area", "thickness"):
            number(snapshot[key], key, positive=True)
        if type(snapshot["source_revision"]) is not str or not re.fullmatch(r"[0-9a-f]{64}", snapshot["source_revision"]):
            raise ValueError("invalid flat source revision")
        if type(snapshot["bend_lines"]) is not list or type(snapshot["outline"]) is not list:
            raise ValueError("invalid flat pattern geometry")
        for line in snapshot["bend_lines"]:
            strict(line, {"id", "line", "direction"})
            if type(line["id"]) is not str or line["direction"] not in ("up", "down"):
                raise ValueError("invalid flat bend line")
            if len(line["line"]) != 2:
                raise ValueError("invalid flat bend line")
            polygon(line["line"], closed=False)
        for loop in snapshot["outline"]:
            if type(loop) is not list or not loop:
                raise ValueError("invalid flat outline loop")
            for edge in loop:
                strict(edge, {"kind", "points", "reversed"})
                if edge["kind"] not in ("line", "arc") or type(edge["reversed"]) is not bool or len(edge["points"]) != 3:
                    raise ValueError("invalid flat outline edge")
                for p in edge["points"]:
                    point(p)
    kernel.build(model)
    kernel.build(model, flat=True)
    return model


def sm_base_flange(rule, profile, *, tables=None, body_id="sheet1"):
    rule = validate_rule(rule, tables)
    result = SheetModel(rule, rule["thickness"], [{"id": "f0", "polygon": polygon(profile)}],
                        tables=copy.deepcopy(tables or {}), id=body_id)
    return validate_model(result)


def rectangle(p, u, v, length, width):
    return [list(p), list(p + u * length), list(p + u * length + v * width), list(p + v * width)]


def append_bend(model, parent, child_polygon, line, angle, override):
    radius, k, allowance = bend_values(model.rule, angle, override, model.tables)
    child = f"f{len(model.faces)}"
    bend = {"id": f"b{len(model.bends)}", "line": [point(list(p)) for p in line], "parent": parent,
            "child": child, "angle": angle, "inner_radius": radius, "k_factor": k,
            "allowance": allowance, "state": "folded", "override": copy.deepcopy(override or {})}
    model.faces.append({"id": child, "polygon": polygon(child_polygon)})
    model.bends.append(bend)
    return bend


def sm_edge_flange(model, edge, angle, height, *, face="f0", height_datum="tangent", offsets=None, override=None):
    require_sheet(model)
    angle_value(angle, signed=True)
    number(height, "height", positive=True)
    if height_datum != "tangent":
        raise ValueError("only tangent height datum is supported")
    base = next((item for item in model.faces if item["id"] == face), None)
    if base is None:
        raise ValueError("unknown flange face")
    points = base["polygon"]
    if type(edge) is not int or not 0 <= edge < len(points):
        raise ValueError("invalid face edge")
    offsets = {"start": 0, "end": 0} if offsets is None else offsets
    strict(offsets, {"start", "end"})
    for value in offsets.values():
        number(value, "offset", minimum=0)
    p, q = np.array(points[edge]), np.array(points[(edge + 1) % len(points)])
    length = float(np.linalg.norm(q - p))
    if length <= model.thickness or length - sum(offsets.values()) <= model.thickness:
        raise ValueError("edge is too short to support flange")
    winding = sum(cross(a, b) for a, b in zip(points, points[1:] + points[:1]))
    if winding < 0:
        p, q = q, p
        offsets = {"start": offsets["end"], "end": offsets["start"]}
    u = (q - p) / length
    v = np.array([u[1], -u[0]])
    p = p + u * offsets["start"]
    length -= sum(offsets.values())
    for existing in model.bends:
        line = np.array(existing["line"])
        if existing["child"] == face:
            direction = line[1] - line[0]
            normal = np.array([direction[1], -direction[0]]) / np.linalg.norm(direction)
            attached = line + normal * existing["allowance"]
            if all(abs(cross(a - p, u)) < 1e-8 for a in attached):
                raise ValueError("cannot flange on the face's attached parent-bend edge")
        if existing["parent"] == face and all(abs(cross(a - p, u)) < 1e-8 for a in line):
            raise ValueError("face edge already has a bend")
    _, _, ba = bend_values(model.rule, angle, override, model.tables)
    result = copy.deepcopy(model)
    append_bend(result, base["id"], rectangle(p + v * ba, u, v, length, height),
                [p, p + u * length], angle, override)
    if any(offsets.values()):
        relief = model.rule["bend_relief"]
        extent = max(-float((np.array(a) - p) @ v) for a in points)
        if relief["depth"] >= extent or 2 * relief["width"] >= length:
            raise ValueError("relief depth/width exceeds available base extent")
        for inset, offset in ((offsets["start"], 0), (offsets["end"], length - relief["width"])):
            if inset == 0:
                continue
            start = p + u * offset
            w, depth = relief["width"], relief["depth"]
            if relief["shape"] == "round":
                if depth <= w / 2:
                    raise ValueError("round relief depth must exceed half its width")
                center = start + u * w / 2 - v * (depth - w / 2)
                cut = {"kind": "relief", "polygon": rectangle(
                    start - v * (depth - w / 2), u, v, w, depth - w / 2 + ba),
                    "round_end": {"center": center.tolist(), "radius": w / 2}}
            elif relief["shape"] == "tear":
                cut = {"kind": "relief", "polygon": [start.tolist(),
                    (start + u * w / 2 - v * depth).tolist(), (start + u * w).tolist(),
                    (start + u * w + v * ba).tolist(), (start + v * ba).tolist()]}
            else:
                cut = {"kind": "relief", "polygon": rectangle(start - v * depth, u, v, w, depth + ba)}
            result.cuts.append(cut)
    return validate_model(result)


def sm_contour_flange(rule, path, width, *, leg_interpretation="tangent", override=None, tables=None, body_id="sheet1"):
    rule = validate_rule(rule, tables)
    path = polygon(path, closed=False)
    number(width, "width", positive=True)
    if leg_interpretation != "tangent":
        raise ValueError("only tangent contour legs are supported")
    lengths = [math.dist(a, b) for a, b in zip(path, path[1:])]
    directions = [(np.array(b) - a) / length for a, b, length in zip(path, path[1:], lengths)]
    result = sm_base_flange(rule, [[0, 0], [lengths[0], 0], [lengths[0], width], [0, width]], tables=tables, body_id=body_id)
    cursor = lengths[0]
    for i in range(1, len(lengths)):
        angle = math.degrees(math.atan2(cross(directions[i - 1], directions[i]), directions[i - 1] @ directions[i]))
        _, _, ba = bend_values(rule, angle, override, tables)
        append_bend(result, result.faces[-1]["id"],
                    [[cursor + ba, 0], [cursor + ba + lengths[i], 0],
                     [cursor + ba + lengths[i], width], [cursor + ba, width]],
                    [[cursor, 0], [cursor, width]], angle, override)
        cursor += ba + lengths[i]
    initial_angle = math.atan2(directions[0][1], directions[0][0])
    c, s = math.cos(initial_angle), math.sin(initial_angle)
    result.frame = [[c, 0, -s, path[0][0]], [0, 1, 0, 0], [s, 0, c, path[0][1]], [0, 0, 0, 1]]
    return validate_model(result)


def sm_convert(solid, rule, *, tables=None, body_id="sheet1"):
    rule = validate_rule(rule, tables)
    points, frame, thickness, _ = kernel.plate_definition(solid, rule["thickness"])
    result = SheetModel(rule, thickness, [{"id": "f0", "polygon": polygon(points)}],
                        tables=copy.deepcopy(tables or {}), frame=frame, id=body_id)
    return validate_model(result)


def clip(points, origin, normal, limit, keep_less):
    result = []
    for a, b in zip(points, points[1:] + points[:1]):
        a, b = np.array(a), np.array(b)
        da, db = (a - origin) @ normal - limit, (b - origin) @ normal - limit
        inside_a, inside_b = (da <= 1e-9, db <= 1e-9) if keep_less else (da >= -1e-9, db >= -1e-9)
        if inside_a:
            result.append(a.tolist())
        if inside_a != inside_b:
            result.append((a + (b - a) * da / (da - db)).tolist())
    cleaned = []
    for p in result:
        if not cleaned or math.dist(p, cleaned[-1]) > 1e-8:
            cleaned.append(p)
    if len(cleaned) > 1 and math.dist(cleaned[0], cleaned[-1]) < 1e-8:
        cleaned.pop()
    return polygon(cleaned)


def sm_fold(model, face, line, angle, *, bend_radius=None, location="centerline"):
    require_sheet(model)
    angle_value(angle)
    if location != "centerline":
        raise ValueError("only centerline fold location is supported")
    matches = [f for f in model.faces if f["id"] == face]
    if not matches or any(b["parent"] == face for b in model.bends):
        raise ValueError("fold requires an existing leaf face")
    if len(line) != 2:
        raise ValueError("fold line needs two endpoints")
    p, q = [np.array(point(a)) for a in line]
    length = float(np.linalg.norm(q - p))
    if length < 1e-9:
        raise ValueError("zero-length fold line")
    u = (q - p) / length
    v = np.array([u[1], -u[0]])
    override = {} if bend_radius is None else {"bend_radius": bend_radius}
    _, _, ba = bend_values(model.rule, angle, override, model.tables)
    points = matches[0]["polygon"]
    parent = clip(points, p, v, -ba / 2, True)
    child = clip(points, p, v, ba / 2, False)
    ends = [np.array(a) for a in parent if abs((np.array(a) - p) @ v + ba / 2) < 1e-7]
    if len(ends) != 2:
        raise ValueError("fold line must cross the face fully")
    ends.sort(key=lambda a: float((a - p) @ u))
    if (ends[0] - p) @ u < -1e-7 or (ends[1] - p) @ u > length + 1e-7:
        raise ValueError("fold line must cross the face fully")
    child_ends = [np.array(a) - v * ba for a in child if abs((np.array(a) - p) @ v - ba / 2) < 1e-7]
    if len(child_ends) != 2 or any(min(np.linalg.norm(a - b) for b in child_ends) > 1e-6 for a in ends):
        raise ValueError("fold needs a constant-width bend strip")
    result = copy.deepcopy(model)
    next(f for f in result.faces if f["id"] == face)["polygon"] = parent
    append_bend(result, face, child, ends, angle, override)
    return validate_model(result)


def set_bend_state(model, bend_id, state):
    require_sheet(model)
    result = copy.deepcopy(model)
    matches = [b for b in result.bends if b["id"] == bend_id]
    if not matches:
        raise ValueError("target is not a bend")
    if matches[0]["state"] == state:
        raise ValueError(f"bend is already {state}")
    matches[0]["state"] = state
    return validate_model(result)


def sm_unfold(model, bend_id):
    return set_bend_state(model, bend_id, "unfolded")


def sm_refold(model, bend_id):
    return set_bend_state(model, bend_id, "folded")


def sm_rip(model, start, end, gap=None):
    require_sheet(model)
    gap = model.rule["min_gap"] if gap is None else gap
    number(gap, "gap", positive=True)
    p, q = np.array(point(start)), np.array(point(end))
    length = float(np.linalg.norm(q - p))
    if length <= 1e-9:
        raise ValueError("rip needs a nonzero segment")
    u = (q - p) / length
    v = np.array([u[1], -u[0]])
    cut = {"kind": "rip", "polygon": rectangle(p - v * gap / 2, u, v, length, gap)}
    before = kernel.build(model, flat=True)["solid"].volume()
    result = copy.deepcopy(model)
    result.cuts.append(cut)
    validate_model(result)
    if before - kernel.build(result, flat=True)["solid"].volume() <= 1e-8:
        raise ValueError("rip does not intersect sheet")
    return result


def three_bend_corner(model, bends):
    if (type(bends) is not list or len(bends) != 3 or any(type(b) is not str for b in bends)
            or len(set(bends)) != 3 or not set(bends) <= {b["id"] for b in model.bends}):
        raise ValueError("3-bend corner relief needs three distinct known bends")
    selected = [next(b for b in model.bends if b["id"] == bid) for bid in bends]
    frames = kernel.face_frames(model, folded=True)
    lines = [np.array([(frames[b["parent"]] @ [*p, 0, 1])[:3] for p in b["line"]]) for b in selected]
    directions = [(line[1] - line[0]) / np.linalg.norm(line[1] - line[0]) for line in lines]
    for i in range(3):
        for j in range(i + 1, 3):
            if abs(directions[i] @ directions[j]) >= 1e-6:
                raise ValueError(f'degenerate 3-bend corner: bend {bends[i]} direction is collinear/parallel with bend {bends[j]}')
    tolerance = max(b["allowance"] for b in selected) + 1e-6
    candidates = [(frames[f["id"]] @ [*p, z, 1])[:3]
                  for f in model.faces for p in f["polygon"] for z in (0, model.thickness)]
    common = next((p for p in candidates if all(min(np.linalg.norm(line - p, axis=1)) <= tolerance for line in lines)), None)
    if common is None:
        raise ValueError("bend lines do not meet at one corner")
    endpoints = [int(np.argmin(np.linalg.norm(line - common, axis=1))) for line in lines]
    return selected, endpoints


def three_bend_relief(model, bends, shape, size):
    """Intersection cuts the root-bend-aligned rectangle enclosing the corner strips.

    Each strip extends max allowance from its corner-side bend endpoint.
    Full round uses a circle at the root-side corner with radius=max allowance.
    Round cuts retain the kernel's conservative full-strip removal through bends.
    """
    selected, endpoints = three_bend_corner(model, bends)
    defaults = model.rule.get("corner_relief_3", {"shape": "intersection", "size": 2.0})
    shape = defaults["shape"] if shape is None else shape
    if shape not in CORNER_MODES:
        raise ValueError("invalid 3-bend corner relief shape")
    size = defaults["size"] if size is None else size
    number(size, "size", positive=True)
    result = copy.deepcopy(model)
    radius = max(b["allowance"] for b in selected)
    before = kernel.build(model, flat=True)["solid"].volume()
    root = min(range(3), key=lambda i: next(j for j, b in enumerate(model.bends) if b["id"] == selected[i]["id"]))
    center = np.array(selected[root]["line"][endpoints[root]])
    if shape in ("full_round", "round_with_radius"):
        result.cuts.append({"kind": "corner_relief", "shape": "round", "center": center.tolist(),
                            "radius": radius if shape == "full_round" else size})
    elif shape == "intersection":
        points = []
        for bend, end in zip(selected, endpoints):
            p, u, v, length = kernel.bend_basis(bend)
            start = 0 if end == 0 else max(0, length - radius)
            points.extend(np.array(rectangle(p[:2] + u[:2] * start, u[:2], v[:2],
                                             min(length, radius), bend["allowance"])))
        _, u, v, _ = kernel.bend_basis(selected[root])
        basis = np.array([u[:2], v[:2]])
        aligned = np.array(points) @ basis.T
        low, high = aligned.min(axis=0), aligned.max(axis=0)
        result.cuts.append({"kind": "corner_relief", "polygon": rectangle(low @ basis, u[:2], v[:2],
                                                                         high[0] - low[0], high[1] - low[1])})
    after = kernel.build(result, flat=True)["solid"].volume()
    built = kernel.build(result)
    children = [b["child"] for b in selected]
    for i in range(3):
        for j in range(i + 1, 3):
            if kernel.distance(built["pieces"][children[i]], built["pieces"][children[j]]) <= 1e-8:
                raise ValueError("3-bend corner relief leaves contacting flange faces")
    result.corner_reliefs.append({"bends": list(bends), "shape": shape, "size": size,
                                  "cut_area": max(0, (before - after) / model.thickness)})
    return validate_model(result)


def sm_corner_relief(model, bends, *, shape=None, size=None):
    require_sheet(model)
    if len(bends) == 3:
        return three_bend_relief(model, bends, shape, size)
    if len(bends) != 2 or bends[0] == bends[1]:
        raise ValueError("corner relief needs two distinct bends")
    selected = [next((b for b in model.bends if b["id"] == bid), None) for bid in bends]
    if any(b is None for b in selected):
        raise ValueError("unknown corner bend")
    common = [a for a in selected[0]["line"] for b in selected[1]["line"] if math.dist(a, b) <= 1e-6]
    if len(common) != 1:
        raise ValueError("bend lines must meet at one common corner")
    d1 = np.array(selected[0]["line"][1]) - selected[0]["line"][0]
    d2 = np.array(selected[1]["line"][1]) - selected[1]["line"][0]
    if abs(cross(d1, d2)) < 1e-8:
        raise ValueError("corner bends must not be collinear")
    size = model.rule["corner_relief_2"]["size"] if size is None else size
    shape = "round" if shape is None else shape
    number(size, "size", positive=True)
    center = np.array(common[0])
    if shape == "round":
        cut = {"kind": "corner_relief", "shape": "round", "center": center.tolist(), "radius": size}
    elif shape == "square":
        cut = {"kind": "corner_relief", "polygon": rectangle(center - size, np.array([1, 0]), np.array([0, 1]), 2 * size, 2 * size)}
    else:
        raise ValueError("corner relief shape must be round or square")
    result = copy.deepcopy(model)
    result.cuts.append(cut)
    return validate_model(result)


def flat_snapshot(model):
    require_sheet(model)
    local = copy.deepcopy(model)
    local.frame = np.eye(4).tolist()
    solid = kernel.build(local, flat=True)["solid"]
    length, width = kernel.flat_dimensions(solid, model.bends[0]["line"] if model.bends else None)
    return {"outline": kernel.flat_outline(solid, model.thickness),
            "length": length, "width": width, "area": solid.volume() / model.thickness,
            "thickness": model.thickness,
            "bend_lines": [{"id": b["id"], "line": copy.deepcopy(b["line"]),
                            "direction": "up" if b["angle"] > 0 else "down"} for b in model.bends],
            "source_revision": model.revision}


def sm_flat_pattern(model):
    require_sheet(model)
    if model.flat_patterns:
        raise ValueError("only one flat pattern per body")
    result = copy.deepcopy(model)
    result.flat_patterns[f"flat_{model.id}"] = {"source_body_id": model.id, "snapshot": flat_snapshot(model)}
    return validate_model(result)


def flat_pattern_stale(model, flat_id):
    require_sheet(model)
    if flat_id not in model.flat_patterns:
        raise ValueError("target is not a flat pattern")
    item = model.flat_patterns[flat_id]
    return item["source_body_id"] != model.id or item["snapshot"]["source_revision"] != model.revision


def sm_update_flat_pattern(model, flat_id):
    require_sheet(model)
    if flat_id not in model.flat_patterns or model.flat_patterns[flat_id]["source_body_id"] != model.id:
        raise ValueError("flat pattern source sheet no longer exists")
    revision = model.flat_patterns[flat_id]["snapshot"].get("source_revision")
    if type(revision) is not str or not re.fullmatch(r"[0-9a-f]{64}", revision):
        raise ValueError("flat pattern source model version is missing or invalid")
    result = copy.deepcopy(model)
    result.flat_patterns[flat_id]["snapshot"] = flat_snapshot(model)
    return validate_model(result)


def sm_delete_flat_pattern(model, flat_id):
    require_sheet(model)
    if flat_id not in model.flat_patterns:
        raise ValueError("target is not a flat pattern")
    result = copy.deepcopy(model)
    del result.flat_patterns[flat_id]
    return validate_model(result)
