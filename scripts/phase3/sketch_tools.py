"""Transactional UV sketch constructors and edits.

Coordinates are UV pairs, angles are radians, distances are model units.
Constructors return entity IDs; compound tools return lists of entity IDs.
"""
from __future__ import annotations

import copy
import functools
import importlib.util
import math
import shutil
import subprocess
import sys
from pathlib import Path


def _api():
    for name in ("sketch", "phase3_sketch"):
        if name in sys.modules:
            return sys.modules[name]
    spec = importlib.util.spec_from_file_location("phase3_sketch", Path(__file__).with_name("sketch.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


s = _api()
SolverError = s.SolverError
EPS = 1e-9


def _profiles():
    name = "phase3_sketch_profiles"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name("sketch_profiles.py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def _projection():
    name = "phase3_sketch_projection"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name("sketch_projection.py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def transactional(fn):
    @functools.wraps(fn)
    def wrapped(sk, *args, **kwargs):
        candidate = copy.deepcopy(sk)
        for key in s.ENTITY_COLLECTIONS:
            candidate.setdefault(key, {})
        candidate.setdefault("construction", [])
        candidate.setdefault("centerlines", [])
        try:
            result = fn(candidate, *args, **kwargs)
            s._commit_candidate(sk, candidate)
        except (ValueError, TypeError, KeyError, IndexError, ZeroDivisionError, OverflowError) as exc:
            raise SolverError(str(exc)) from exc
        return result
    return wrapped


def add(a, b):
    return [a[0]+b[0], a[1]+b[1]]


def sub(a, b):
    return [a[0]-b[0], a[1]-b[1]]


def mul(a, k):
    return [a[0]*k, a[1]*k]


def dot(a, b):
    return a[0]*b[0]+a[1]*b[1]


def cross(a, b):
    return a[0]*b[1]-a[1]*b[0]


def unit(a):
    length = math.hypot(*a)
    if length < EPS:
        raise SolverError("degenerate direction")
    return mul(a, 1/length)


def normal(a):
    return [-a[1], a[0]]


def positive(value, name="distance"):
    value = float(value)
    if not math.isfinite(value) or value <= EPS:
        raise SolverError(f"{name} must be finite and positive")
    return value


def point(sk, p):
    if isinstance(p, str):
        if p not in sk["points"]:
            raise SolverError("missing point")
        return p
    return s.add_point(sk, *p)


def xy(sk, p):
    return sk["points"][p] if isinstance(p, str) else list(p)


def entity(sk, collection, data, prefix):
    eid = s._nid(sk, prefix)
    sk[collection][eid] = data
    return eid


def _line(sk, a, b):
    if math.dist(xy(sk, a), xy(sk, b)) < EPS:
        raise SolverError("line endpoints coincide")
    return s.add_line(sk, a, b)


def _arc(sk, center, start, end, ccw=True):
    c, a, b = xy(sk, center), xy(sk, start), xy(sk, end)
    radius = positive(math.dist(c, a), "radius")
    if abs(radius-math.dist(c, b)) > 1e-7*max(radius, 1):
        raise SolverError("arc endpoints must have equal radius")
    if math.dist(a, b) < EPS:
        raise SolverError("arc endpoints coincide")
    return entity(sk, "arcs", {"center": point(sk, center), "start": point(sk, start),
                              "end": point(sk, end), "ccw": bool(ccw)}, "a")


@transactional
def line(sk, a, b):
    return _line(sk, a, b)


@transactional
def sketch_point(sk, p):
    return point(sk, p)


@transactional
def midpoint_line(sk, center, end):
    c, e = xy(sk, center), xy(sk, end)
    lid = _line(sk, sub(mul(c, 2), e), end)
    s.add_constraint(sk, "midpoint", a=point(sk, center), b=lid)
    return lid


def _polygon(sk, vertices, rectangular=False):
    ids = [point(sk, v) for v in vertices]
    lines = [_line(sk, ids[i], ids[(i+1) % len(ids)]) for i in range(len(ids))]
    if rectangular:
        for i in range(4):
            s.add_constraint(sk, "perpendicular", a=lines[i], b=lines[(i+1) % 4])
        s.add_constraint(sk, "parallel", a=lines[0], b=lines[2])
        s.add_constraint(sk, "parallel", a=lines[1], b=lines[3])
    return lines


@transactional
def rectangle_two_point(sk, a, b):
    a, b = xy(sk, a), xy(sk, b)
    positive(abs(b[0]-a[0]), "width")
    positive(abs(b[1]-a[1]), "height")
    ids = _polygon(sk, [a, [b[0], a[1]], b, [a[0], b[1]]])
    for i, lid in enumerate(ids):
        s.add_constraint(sk, "horizontal" if i % 2 == 0 else "vertical", a=lid)
    return ids


@transactional
def rectangle_three_point(sk, a, b, third):
    a, b, c = xy(sk, a), xy(sk, b), xy(sk, third)
    n = normal(unit(sub(b, a)))
    height = dot(sub(c, b), n)
    positive(abs(height), "height")
    return _polygon(sk, [a, b, add(b, mul(n, height)), add(a, mul(n, height))], True)


@transactional
def rectangle_center(sk, center, corner):
    c, p = xy(sk, center), xy(sk, corner)
    return rectangle_two_point(sk, sub(mul(c, 2), p), p)


@transactional
def circle_center_diameter(sk, center, diameter):
    return s.add_circle(sk, center, positive(diameter)/2)


@transactional
def circle_two_point(sk, a, b):
    a, b = xy(sk, a), xy(sk, b)
    return s.add_circle(sk, mul(add(a, b), .5), positive(math.dist(a, b))/2)


def circumcircle(a, b, c):
    u, v = sub(b, a), sub(c, a)
    det = 2*cross(u, v)
    if abs(det) < EPS:
        raise SolverError("three points are collinear")
    offset = [(dot(u, u)*v[1]-dot(v, v)*u[1])/det,
              (u[0]*dot(v, v)-v[0]*dot(u, u))/det]
    return add(a, offset), math.hypot(*offset)


@transactional
def circle_three_point(sk, a, b, c):
    center, radius = circumcircle(xy(sk, a), xy(sk, b), xy(sk, c))
    return s.add_circle(sk, center, radius)


def line_points(sk, lid):
    return [sk["points"][pid] for pid in s.line_points(sk["lines"][lid])]


def intersection(a, u, b, v):
    det = cross(u, v)
    if abs(det) < EPS:
        raise SolverError("parallel lines do not have a unique intersection")
    return add(a, mul(u, cross(sub(b, a), v)/det))


@transactional
def circle_two_tangent(sk, first, second, radius, sides=(1, 1), near=None):
    radius = positive(radius, "radius")
    a, b = line_points(sk, first)
    c, d = line_points(sk, second)
    u, v = unit(sub(b, a)), unit(sub(d, c))
    if abs(cross(u, v)) < EPS:
        if near is None:
            raise SolverError("tangent circle between parallel lines needs a near point")
        offset = add(a, mul(normal(u), radius*sides[0]))
        center = add(offset, mul(u, dot(sub(near, offset), u)))
        if abs(abs(dot(sub(center, c), normal(v)))-radius) > 1e-7*max(radius, 1):
            raise SolverError("radius does not fit between the parallel lines")
    else:
        center = intersection(add(a, mul(normal(u), radius*sides[0])), u,
                              add(c, mul(normal(v), radius*sides[1])), v)
    cid = s.add_circle(sk, center, radius)
    for lid in (first, second):
        s.add_constraint(sk, "tangent", a=lid, b=cid)
    return cid


@transactional
def circle_three_tangent(sk, first, second, third):
    rows = [line_points(sk, lid) for lid in (first, second, third)]
    vertices = [intersection(rows[i][0], sub(rows[i][1], rows[i][0]),
                             rows[(i+1)%3][0], sub(rows[(i+1)%3][1], rows[(i+1)%3][0]))
                for i in range(3)]
    lengths = [math.dist(vertices[(i+1)%3], vertices[(i+2)%3]) for i in range(3)]
    perimeter = sum(lengths)
    center = [sum(lengths[i]*vertices[i][axis] for i in range(3))/perimeter for axis in (0, 1)]
    radius = abs(cross(sub(vertices[1], vertices[0]), sub(vertices[2], vertices[0])))/perimeter
    cid = s.add_circle(sk, center, positive(radius))
    for lid in (first, second, third):
        s.add_constraint(sk, "tangent", a=lid, b=cid)
    return cid


@transactional
def arc_three_point(sk, start, through, end):
    a, b, c = xy(sk, start), xy(sk, through), xy(sk, end)
    center, _ = circumcircle(a, b, c)
    return _arc(sk, center, start, end, cross(sub(b, a), sub(c, b)) > 0)


@transactional
def arc_center_point(sk, center, start, end_angle_point, ccw=True):
    c, a, b = xy(sk, center), xy(sk, start), xy(sk, end_angle_point)
    end = add(c, mul(unit(sub(b, c)), positive(math.dist(c, a))))
    return _arc(sk, center, start, end, ccw)


@transactional
def arc_tangent(sk, source, end):
    if source not in sk["lines"] and source not in sk["arcs"]:
        raise SolverError(f"tangent source {source} does not exist")
    if source in sk["lines"]:
        a, b = line_points(sk, source)
        tangent = unit(sub(b, a))
        start = s.line_points(sk["lines"][source])[1]
    else:
        arc = sk["arcs"][source]
        b, c = xy(sk, arc["end"]), xy(sk, arc["center"])
        tangent = mul(normal(unit(sub(b, c))), 1 if arc["ccw"] else -1)
        start = arc["end"]
    chord = sub(xy(sk, end), b)
    n = normal(tangent)
    denominator = 2*dot(chord, n)
    if abs(denominator) < EPS:
        raise SolverError("tangent arc is straight or degenerate")
    offset = dot(chord, chord)/denominator
    center = add(b, mul(n, offset))
    aid = _arc(sk, center, start, end, offset > 0)
    if source in sk["lines"]:
        s.add_constraint(sk, "tangent", a=source, b=aid)
    else:
        old_center, old_radius = _circle_data(sk, source)
        distance = math.dist(center, old_center)
        if distance < EPS:
            s.add_constraint(sk, "concentric", a=source, b=aid)
            s.add_constraint(sk, "equal", a=source, b=aid)
        else:
            mode = "external" if abs(distance-old_radius-abs(offset)) < 1e-7 else "internal"
            s.add_constraint(sk, "tangent", a=source, b=aid, mode=mode)
    return aid


@transactional
def polygon_inscribed(sk, center, sides, radius, rotation=0.):
    if isinstance(sides, bool) or int(sides) != sides or sides < 3:
        raise SolverError("polygon needs at least three sides")
    radius = positive(radius, "radius")
    c = xy(sk, center)
    result = _polygon(sk, [add(c, [radius*math.cos(rotation+2*math.pi*i/sides),
                                  radius*math.sin(rotation+2*math.pi*i/sides)]) for i in range(int(sides))])
    sk.setdefault("tool_parameters", {})[result[0]] = {
        "kind": "polygon", "radius": radius, "center": c, "sides": int(sides),
        "points": list(dict.fromkeys(pid for lid in result for pid in sk["lines"][lid]))}
    return result


@transactional
def polygon_circumscribed(sk, center, sides, apothem, rotation=0.):
    if int(sides) != sides or sides < 3:
        raise SolverError("polygon needs at least three sides")
    return polygon_inscribed(sk, center, sides, positive(apothem)/math.cos(math.pi/sides), rotation)


@transactional
def polygon_edge(sk, a, b, sides):
    if int(sides) != sides or sides < 3:
        raise SolverError("polygon needs at least three sides")
    a, b = xy(sk, a), xy(sk, b)
    edge = sub(b, a)
    center = add(mul(add(a, b), .5), mul(normal(unit(edge)), math.hypot(*edge)/(2*math.tan(math.pi/sides))))
    return polygon_inscribed(sk, center, sides, math.dist(a, center), math.atan2(a[1]-center[1], a[0]-center[0]))


@transactional
def slot_center_to_center(sk, a, b, width):
    radius = positive(width, "width")/2
    a, b = xy(sk, a), xy(sk, b)
    n = mul(normal(unit(sub(b, a))), radius)
    p, q, r, t = [point(sk, v) for v in (add(a, n), add(b, n), sub(b, n), sub(a, n))]
    result = [_line(sk, p, q), _arc(sk, b, q, r, False), _line(sk, r, t), _arc(sk, a, t, p, False)]
    sk.setdefault("tool_parameters", {})[result[0]] = {
        "kind": "slot", "width": width,
        "points": {pid: {"base": base, "direction": unit(sub(xy(sk, pid), base))}
                   for pid, base in ((p, a), (q, b), (r, b), (t, a))}}
    return result


@transactional
def slot_overall(sk, a, b, width):
    a, b = xy(sk, a), xy(sk, b)
    radius = positive(width)/2
    u = unit(sub(b, a))
    positive(math.dist(a, b)-width, "straight slot length")
    return slot_center_to_center(sk, add(a, mul(u, radius)), sub(b, mul(u, radius)), width)


@transactional
def slot_center_point(sk, center, end_center, width):
    c, e = xy(sk, center), xy(sk, end_center)
    return slot_center_to_center(sk, sub(mul(c, 2), e), e, width)


@transactional
def slot_arc_center(sk, center, start, end, width, ccw=True):
    c, a, b = xy(sk, center), xy(sk, start), xy(sk, end)
    radius, half = positive(math.dist(c, a)), positive(width)/2
    positive(radius-half, "inner radius")
    b = add(c, mul(unit(sub(b, c)), radius))
    u, v = unit(sub(a, c)), unit(sub(b, c))
    p, q, r, t = [point(sk, z) for z in (add(a, mul(u, half)), add(b, mul(v, half)),
                                        sub(b, mul(v, half)), sub(a, mul(u, half)))]
    result = [_arc(sk, c, p, q, ccw), _arc(sk, b, q, r, ccw),
              _arc(sk, c, r, t, not ccw), _arc(sk, a, t, p, ccw)]
    sk.setdefault("tool_parameters", {})[result[0]] = {
        "kind": "slot", "width": width, "max_width": 2*radius,
        "points": {pid: {"base": base, "direction": unit(sub(xy(sk, pid), base))}
                   for pid, base in ((p, a), (q, b), (r, b), (t, a))}}
    return result


@transactional
def slot_arc_three_point(sk, start, through, end, width):
    a, b, c = xy(sk, start), xy(sk, through), xy(sk, end)
    center, _ = circumcircle(a, b, c)
    return slot_arc_center(sk, center, a, c, width, cross(sub(b, a), sub(c, b)) > 0)


@transactional
def ellipse(sk, center, major, minor):
    c, a, b = xy(sk, center), xy(sk, major), xy(sk, minor)
    axis = sub(a, c)
    radius = positive(math.hypot(*axis), "major radius")
    minor_radius = positive(abs(dot(sub(b, c), normal(unit(axis)))), "minor radius")
    if minor_radius > radius:
        raise SolverError("minor radius exceeds major radius")
    return entity(sk, "ellipses", {"center": point(sk, center), "major": point(sk, major),
                                  "minor_ratio": minor_radius/radius}, "e")


@transactional
def conic(sk, start, end, apex, rho):
    rho = float(rho)
    if not 0 < rho < 1:
        raise SolverError("conic rho must be between zero and one")
    a, b, c = xy(sk, start), xy(sk, end), xy(sk, apex)
    if abs(cross(sub(b, a), sub(c, a))) < EPS:
        raise SolverError("conic control points are collinear")
    return entity(sk, "conics", {"start": point(sk, start), "end": point(sk, end),
                                "apex": point(sk, apex), "rho": rho}, "q")


@transactional
def spline_fit(sk, points, closed=False):
    sid = s.add_spline(sk, points, closed=closed, samples=128)
    if len({tuple(xy(sk, p)) for p in sk["splines"][sid]["points"]}) < 2:
        raise SolverError("spline points coincide")
    sk["splines"][sid]["kind"] = "fit"
    return sid


@transactional
def spline_control(sk, points):
    sid = s.add_spline(sk, points, samples=128)
    sk["splines"][sid]["kind"] = "control"
    controls = [xy(sk, p) for p in sk["splines"][sid]["points"]]
    if len({tuple(p) for p in controls}) < 2:
        raise SolverError("spline points coincide")
    if math.dist(controls[0], controls[1]) < EPS or math.dist(controls[-1], controls[-2]) < EPS:
        raise SolverError("control spline end tangent is zero")
    return sid


@transactional
def construction_toggle(sk, ids):
    for eid in ids:
        if eid not in s._entity_ids(sk):
            raise SolverError(f"unknown entity {eid}")
        if eid in sk["construction"]:
            sk["construction"].remove(eid)
            if eid in sk["centerlines"]:
                sk["centerlines"].remove(eid)
        else:
            sk["construction"].append(eid)
    return list(ids)


@transactional
def centerline(sk, a, b):
    lid = _line(sk, a, b)
    sk["construction"].append(lid)
    sk["centerlines"].append(lid)
    return lid


def sample_entity_uv(sk, eid, samples=256):
    if eid in sk["lines"]:
        return [list(p) for p in line_points(sk, eid)]
    if eid in sk.get("splines", {}):
        return s.sample_spline_uv(sk, eid)
    if eid in sk.get("texts", {}):
        return copy.deepcopy(sk["texts"][eid].get("outlines_uv", []))
    if eid in sk.get("conics", {}):
        q = sk["conics"][eid]
        a, b, c = [xy(sk, q[key]) for key in ("start", "apex", "end")]
        w = q["rho"]/(1-q["rho"])
        return [[((1-t)**2*a[k]+2*w*t*(1-t)*b[k]+t*t*c[k])/((1-t)**2+2*w*t*(1-t)+t*t)
                 for k in (0, 1)] for t in (i/samples for i in range(samples+1))]
    if eid in sk.get("ellipses", {}):
        e = sk["ellipses"][eid]
        if "start" in e:
            return [_profiles().curve_point(sk, eid, i/samples) for i in range(samples+1)]
        c, a = xy(sk, e["center"]), xy(sk, e["major"])
        u = sub(a, c)
        v = mul(normal(u), e["minor_ratio"])
        return [add(c, add(mul(u, math.cos(t)), mul(v, math.sin(t))))
                for t in (2*math.pi*i/samples for i in range(samples+1))]
    arc = sk.get("arcs", {}).get(eid)
    if arc:
        c, a, b = [xy(sk, arc[key]) for key in ("center", "start", "end")]
        radius = math.dist(c, a)
        angle = math.atan2(a[1]-c[1], a[0]-c[0])
        stop = math.atan2(b[1]-c[1], b[0]-c[0])
        sweep = (stop-angle) % (2*math.pi) if arc["ccw"] else -((angle-stop) % (2*math.pi))
    else:
        circle = sk["circles"][eid]
        c, radius = xy(sk, circle["center"]), circle["r"]
        angle, sweep = 0., 2*math.pi
    return [[c[0]+radius*math.cos(angle+sweep*i/samples), c[1]+radius*math.sin(angle+sweep*i/samples)]
            for i in range(samples+1)]


def profile_uv(sk):
    excluded = set(sk.get("construction", []))
    for collection in ("ellipses", "circles", "splines"):
        available = [(eid, row) for eid, row in sk.get(collection, {}).items() if eid not in excluded]
        if len(available) == 1 and (collection != "splines" or available[0][1].get("closed")):
            return sample_entity_uv(sk, available[0][0])[:-1]
    edges = []
    for collection in ("lines", "arcs"):
        edges.extend(sample_entity_uv(sk, eid) for eid in sk.get(collection, {}) if eid not in excluded)
    if not edges:
        raise SolverError("sketch has no non-construction closed profile")
    loop = edges.pop(0)
    while edges and math.dist(loop[0], loop[-1]) > 1e-7:
        for index, edge in enumerate(edges):
            if math.dist(loop[-1], edge[-1]) < 1e-7:
                edge = list(reversed(edge))
            if math.dist(loop[-1], edge[0]) < 1e-7:
                loop.extend(edge[1:])
                edges.pop(index)
                break
        else:
            raise SolverError("sketch profile is open")
    if math.dist(loop[0], loop[-1]) > 1e-7:
        raise SolverError("sketch profile is open")
    return loop[:-1]


@transactional
def delete_entities(sk, ids):
    if not isinstance(ids, list) or not ids:
        raise SolverError("delete needs at least one sketch entity id")
    for eid in ids:
        if not isinstance(eid, str) or not any(eid in sk[key] for key in s.ENTITY_COLLECTIONS):
            raise SolverError(f"unknown sketch entity {eid!r}")
    _delete(sk, ids)


def _delete(sk, ids):
    ids = set(ids)
    ids.update(eid for eid, row in sk["texts"].items() if row.get("path") in ids)
    for key in s.ENTITY_COLLECTIONS:
        for eid in ids:
            sk[key].pop(eid, None)
    sk["constraints"] = [c for c in sk["constraints"]
                         if not ids.intersection({c.get(k) for k in ("a", "b", "line")})
                         and not ids.intersection((c.get("snapshot") or {}).get("points", {}))
                         and not ids.intersection((c.get("snapshot") or {}).get("radii", {}))]
    for key in ("construction", "centerlines"):
        sk[key] = [eid for eid in sk[key] if eid not in ids]
    for eid in ids:
        sk.get("tool_parameters", {}).pop(eid, None)


def _corner(sk, first, second):
    shared = set(s.line_points(sk["lines"][first])).intersection(s.line_points(sk["lines"][second]))
    if not shared:
        first_points = s.line_points(sk["lines"][first])
        second_points = s.line_points(sk["lines"][second])
        matches = [(left, right) for left in first_points for right in second_points
                   if math.dist(xy(sk, left), xy(sk, right)) <= EPS]
        if len(matches) == 1:
            left, right = matches[0]
            if any(right in {constraint.get(key) for key in ("a", "b", "line")}
                   for constraint in sk.get("constraints", [])):
                raise SolverError("coincident corner point is constrained independently")
            line = sk["lines"][second]
            ends = [left if point_id == right else point_id for point_id in second_points]
            if isinstance(line, dict):
                line["points"] = ends
            else:
                sk["lines"][second] = ends
            shared = {left}
    if len(shared) != 1:
        raise SolverError("lines must share exactly one corner point")
    corner = shared.pop()
    others = [next(p for p in s.line_points(sk["lines"][lid]) if p != corner) for lid in (first, second)]
    c = xy(sk, corner)
    directions = [unit(sub(xy(sk, p), c)) for p in others]
    if abs(cross(*directions)) < EPS:
        raise SolverError("corner is collinear")
    return corner, others, directions


def _trim_corner(sk, first, second, distances):
    corner, others, directions = _corner(sk, first, second)
    c = xy(sk, corner)
    endpoints = []
    for lid, other, direction, distance in zip((first, second), others, directions, distances):
        positive(distance)
        if distance >= math.dist(c, xy(sk, other))-EPS:
            raise SolverError("corner trim exceeds line length")
        pid = point(sk, add(c, mul(direction, distance)))
        line = sk["lines"][lid]
        ends = [pid if p == corner else p for p in s.line_points(line)]
        if isinstance(line, dict):
            line["points"] = ends
        else:
            sk["lines"][lid] = ends
        endpoints.append(pid)
    return endpoints


@transactional
def fillet(sk, first, second, radius):
    radius = positive(radius, "radius")
    corner, _, directions = _corner(sk, first, second)
    cosine = max(-1., min(1., dot(*directions)))
    half = math.acos(cosine)/2
    distance = radius/math.tan(half)
    center = add(xy(sk, corner), mul(unit(add(*directions)), radius/math.sin(half)))
    a, b = _trim_corner(sk, first, second, (distance, distance))
    ccw = cross(sub(xy(sk, a), center), sub(xy(sk, b), center)) > 0
    aid = _arc(sk, center, a, b, ccw)
    for lid in (first, second):
        s.add_constraint(sk, "tangent", a=lid, b=aid)
    return aid


@transactional
def chamfer_two_distance(sk, first, second, distance1, distance2):
    a, b = _trim_corner(sk, first, second, (positive(distance1), positive(distance2)))
    return _line(sk, a, b)


@transactional
def chamfer_equal(sk, first, second, distance):
    return chamfer_two_distance(sk, first, second, distance, distance)


@transactional
def chamfer_distance_angle(sk, first, second, distance, angle):
    _, _, directions = _corner(sk, first, second)
    theta = math.acos(max(-1., min(1., dot(*directions))))
    if not 0 < angle < math.pi-theta:
        raise SolverError("chamfer angle must be inside the corner triangle")
    other_distance = positive(distance)*math.sin(angle)/math.sin(math.pi-theta-angle)
    return chamfer_two_distance(sk, first, second, distance, other_distance)


def _circle_data(sk, eid):
    if eid in sk["circles"]:
        row = sk["circles"][eid]
        return xy(sk, row["center"]), row["r"]
    row = sk["arcs"][eid]
    center = xy(sk, row["center"])
    return center, math.dist(center, xy(sk, row["start"]))


def _parameter(sk, eid, p):
    if eid in sk["lines"]:
        a, b = line_points(sk, eid)
        v = sub(b, a)
        return dot(sub(p, a), v)/dot(v, v)
    if eid in {**sk["ellipses"], **sk["conics"], **sk["splines"]}:
        return _profiles().parameter(sk, eid, p)
    c, _ = _circle_data(sk, eid)
    angle = math.atan2(p[1]-c[1], p[0]-c[0])
    if eid in sk["circles"]:
        return angle % (2*math.pi)/(2*math.pi)
    row = sk["arcs"][eid]
    a, b = xy(sk, row["start"]), xy(sk, row["end"])
    start, end = math.atan2(a[1]-c[1], a[0]-c[0]), math.atan2(b[1]-c[1], b[0]-c[0])
    direction = 1 if row["ccw"] else -1
    sweep = (direction*(end-start)) % (2*math.pi)
    return ((direction*(angle-start)) % (2*math.pi))/sweep


def _curve_point(sk, eid, t):
    if eid in sk["lines"]:
        a, b = line_points(sk, eid)
        return add(a, mul(sub(b, a), t))
    if eid in {**sk["ellipses"], **sk["conics"], **sk["splines"]}:
        return _profiles().curve_point(sk, eid, t)
    center, radius = _circle_data(sk, eid)
    if eid in sk["circles"]:
        angle = t*2*math.pi
    else:
        row = sk["arcs"][eid]
        a, b = xy(sk, row["start"]), xy(sk, row["end"])
        start, end = math.atan2(a[1]-center[1], a[0]-center[0]), math.atan2(b[1]-center[1], b[0]-center[0])
        direction = 1 if row["ccw"] else -1
        angle = start+direction*((direction*(end-start)) % (2*math.pi))*t
    return add(center, [radius*math.cos(angle), radius*math.sin(angle)])


def _intersections(sk, first, second, extend_first=False):
    return _profiles().intersections(sk, first, second, extend_first)


def _all_intersections(sk, eid, extend=False, cutter_id=None):
    points = []
    for collection in ("lines", "arcs", "circles", "ellipses", "splines", "conics"):
        for other in sk[collection]:
            if other != eid and (cutter_id is None or other == cutter_id):
                points.extend(_intersections(sk, eid, other, extend))
    values = sorted(_parameter(sk, eid, p) for p in points)
    return [t for i, t in enumerate(values) if i == 0 or t-values[i-1] > 1e-12]


def _piece(sk, eid, lower, upper):
    start, end = _curve_point(sk, eid, lower), _curve_point(sk, eid, upper)
    def shared_point(p):
        return next((pid for pid, value in sk["points"].items() if math.dist(p, value) < 1e-11), None) or point(sk, p)
    start, end = shared_point(start), shared_point(end)
    if eid in sk["lines"]:
        return _line(sk, start, end)
    if eid in sk["ellipses"]:
        row = copy.deepcopy(sk["ellipses"][eid])
        row.update(start=start, end=end, ccw=row.get("ccw", True))
        return entity(sk, "ellipses", row, "e")
    if eid in sk["conics"] or eid in sk["splines"]:
        data = _profiles().segment(sk, eid, lower, upper)
        controls = data.pop("points")
        ids = [start]+[point(sk, p) for p in controls[1:-1]]+[end]
        if eid in sk["conics"]:
            return entity(sk, "conics", dict(start=ids[0], apex=ids[1], end=ids[2], **data), "q")
        return entity(sk, "splines", dict(points=ids, kind="control", closed=False, samples=128, **data), "s")
    center, _ = _circle_data(sk, eid)
    return _arc(sk, center, start, end, sk["arcs"][eid]["ccw"] if eid in sk["arcs"] else True)


@transactional
def break_curve(sk, eid, at=None):
    if eid not in {**sk["lines"], **sk["arcs"], **sk["ellipses"], **sk["conics"], **sk["splines"]}:
        raise SolverError("break requires a line, arc, ellipse, conic or spline")
    cuts = [_parameter(sk, eid, xy(sk, at))] if at is not None else _all_intersections(sk, eid)
    cuts = sorted(set(t for t in cuts if EPS < t < 1-EPS))
    if not cuts:
        raise SolverError("no interior break points")
    if at is not None and math.dist(_curve_point(sk, eid, cuts[0]), xy(sk, at)) > 1e-6:
        raise SolverError("break point is not on the curve")
    bounds = [0.] + cuts + [1.]
    result = [_piece(sk, eid, a, b) for a, b in zip(bounds, bounds[1:])]
    _delete(sk, [eid])
    return result


@transactional
def trim(sk, eid, pick, cutter_id=None):
    t = _parameter(sk, eid, xy(sk, pick))
    cuts = _all_intersections(sk, eid, cutter_id=cutter_id)
    if (eid in sk["circles"] or eid in sk["ellipses"] and "start" not in sk["ellipses"][eid]
            or eid in sk["splines"] and sk["splines"][eid].get("closed")):
        if len(cuts) < 2:
            raise SolverError("closed curve trim needs two intersections")
        lower = max((c for c in cuts if c < t), default=cuts[-1]-1)
        upper = min((c for c in cuts if c > t), default=cuts[0]+1)
        result = [_piece(sk, eid, upper, lower+1)]
    else:
        if not cuts:
            raise SolverError("trim curve has no intersections")
        lower = max((c for c in cuts if c < t-EPS), default=0.)
        upper = min((c for c in cuts if c > t+EPS), default=1.)
        result = []
        if lower > EPS:
            result.append(_piece(sk, eid, 0, lower))
        if upper < 1-EPS:
            result.append(_piece(sk, eid, upper, 1))
    _delete(sk, [eid])
    return result


@transactional
def extend(sk, eid, endpoint="end", cutter_id=None):
    if eid not in sk["lines"] or endpoint not in ("start", "end", "nearest"):
        raise SolverError("extend requires a line endpoint")
    cuts = _all_intersections(sk, eid, True, cutter_id)
    if endpoint == "nearest":
        candidates = [t for t in cuts if t < -EPS or t > 1+EPS]
        if candidates:
            endpoint = "start" if min(candidates, key=lambda t: abs(t) if t < 0 else abs(t - 1)) < 0 else "end"
    candidates = [t for t in cuts if t > 1+EPS] if endpoint == "end" else [t for t in cuts if t < -EPS]
    if not candidates:
        raise SolverError("no curve intersects the extension")
    t = min(candidates) if endpoint == "end" else max(candidates)
    pid = s.line_points(sk["lines"][eid])[1 if endpoint == "end" else 0]
    sk["points"][pid] = _curve_point(sk, eid, t)
    return eid


def _refs(sk, eid):
    if eid in sk["points"]:
        return [eid]
    if eid in sk["lines"]:
        return list(s.line_points(sk["lines"][eid]))
    for key, fields in (("circles", ("center",)), ("arcs", ("center", "start", "end")),
                        ("ellipses", ("center", "major", "start", "end")), ("conics", ("start", "apex", "end"))):
        if eid in sk[key]:
            row = sk[key][eid]
            return list(dict.fromkeys([row[field] for field in fields if field in row]
                                      + (row.get("points", []) if key == "arcs" else [])))
    if eid in sk["splines"]:
        return sk["splines"][eid]["points"]
    if eid in sk["texts"]:
        return sk["texts"][eid].get("frame", [])
    raise SolverError(f"unknown entity {eid}")


def _transform(sk, ids, transform, copy_entities=False, scale_factor=1., reflected=False, rotated=False):
    ids = list(dict.fromkeys(ids))
    if not ids:
        raise SolverError("select at least one entity")
    pids = set(p for eid in ids for p in _refs(sk, eid))
    constraints = copy.deepcopy(sk["constraints"])
    mapping = {}
    if copy_entities:
        for pid in pids:
            mapping[pid] = point(sk, transform(xy(sk, pid)))
        for eid in ids:
            if eid in sk["points"]:
                continue
            collection = next(key for key in s.ENTITY_COLLECTIONS if eid in sk[key])
            row = copy.deepcopy(sk[collection][eid])
            if collection == "lines":
                row = [mapping[p] for p in row]
            else:
                for key, value in list(row.items()):
                    if isinstance(value, str) and value in mapping:
                        row[key] = mapping[value]
                    elif key in ("points", "frame"):
                        row[key] = [mapping[p] for p in value]
            mapping[eid] = entity(sk, collection, row, eid[0])
        selected = [mapping[eid] for eid in ids]
        for key in ("construction", "centerlines"):
            sk[key].extend(mapping[eid] for eid in ids if eid in sk[key])
    else:
        for pid in pids:
            sk["points"][pid] = transform(xy(sk, pid))
        selected = ids
    for eid in selected:
        if eid in sk["circles"]:
            sk["circles"][eid]["r"] *= abs(scale_factor)
        if reflected and eid in sk["arcs"]:
            sk["arcs"][eid]["ccw"] = not sk["arcs"][eid]["ccw"]
        if reflected and eid in sk["ellipses"] and "start" in sk["ellipses"][eid]:
            sk["ellipses"][eid]["ccw"] = not sk["ellipses"][eid].get("ccw", True)
        if eid in sk["texts"]:
            row = sk["texts"][eid]
            row["outlines_uv"] = [[transform(p) for p in loop] for loop in row["outlines_uv"]]
            row["height"] *= abs(scale_factor)
    parameters = sk.setdefault("tool_parameters", {})
    for old_id in ids:
        if old_id not in parameters:
            continue
        data = copy.deepcopy(parameters[old_id])
        if copy_entities and not set(data["points"]) <= set(mapping):
            continue
        if data["kind"] == "polygon":
            data["center"] = transform(data["center"])
            data["radius"] *= abs(scale_factor)
            if copy_entities:
                data["points"] = [mapping[p] for p in data["points"]]
        else:
            data["width"] *= abs(scale_factor)
            if "max_width" in data:
                data["max_width"] *= abs(scale_factor)
            transformed = {}
            for pid, row in data["points"].items():
                origin = transform(row["base"])
                direction = unit(sub(transform(add(row["base"], row["direction"])), origin))
                transformed[mapping[pid] if copy_entities else pid] = {"base": origin, "direction": direction}
            data["points"] = transformed
        parameters[mapping[old_id] if copy_entities else old_id] = data
    available = set(ids) | pids
    axis = None
    if (rotated or reflected) and any(con["kind"] in ("horizontal", "vertical")
                                     and con.get("a") in ids for con in constraints):
        axis = _line(sk, (0, 0), (1, 0))
        sk["construction"].append(axis)
        s.add_constraint(sk, "fix", a=axis)
    for con in constraints:
        refs = {con[k] for k in ("a", "b", "line") if con.get(k) is not None}
        snapshot = con.get("snapshot", {})
        refs.update(snapshot.get("points", {}))
        refs.update(snapshot.get("radii", {}))
        if not refs or not refs <= available:
            continue
        if copy_entities:
            row = copy.deepcopy(con)
            row["id"] = s._nid(sk, "c")
            for key in ("a", "b", "line"):
                if row.get(key) in mapping:
                    row[key] = mapping[row[key]]
            sk["constraints"].append(row)
        else:
            row = next(c for c in sk["constraints"] if c["id"] == con["id"])
        if snapshot:
            row["snapshot"] = {
                "points": {(mapping[p] if copy_entities else p): transform(value)
                           for p, value in snapshot.get("points", {}).items()},
                "radii": {(mapping[p] if copy_entities else p): radius*abs(scale_factor)
                          for p, radius in snapshot.get("radii", {}).items()}}
        kind = row["kind"]
        if kind in ("horizontal", "vertical") and (rotated or reflected):
            a, b = line_points(sk, row["a"])
            direction = sub(b, a)
            row.update(kind="angle", b=axis, value=math.degrees(math.atan2(-direction[1], direction[0])))
        elif kind in ("distance", "radius", "diameter") and scale_factor != 1:
            if "expression" in row:
                raise SolverError("edit named dimension parameters before scaling")
            row["value"] *= abs(scale_factor)
        elif kind in ("horizontal_distance", "vertical_distance"):
            if "expression" in row and (rotated or reflected or scale_factor != 1):
                raise SolverError("edit named dimension parameters before transforming")
            if row.get("a") in sk["lines"] and row.get("b") is None:
                a, b = line_points(sk, row["a"])
            else:
                a, b = xy(sk, row["a"]), xy(sk, row["b"])
            row["value"] = b[0]-a[0] if kind == "horizontal_distance" else b[1]-a[1]
        elif kind == "angle" and reflected:
            if "expression" in row:
                raise SolverError("edit named angle parameters before reflecting")
            row["value"] *= -1
        if kind == "tangent":
            row.pop("line_side", None)
    system = s.to_system(sk)
    residuals, _ = system._residuals(system._pack(), include_pins=False)
    if residuals and max(abs(value) for value in residuals) > 1e-6:
        raise SolverError("existing constraints prevent the requested transform")
    return selected


@transactional
def move_copy(sk, ids, translation=(0., 0.), rotation=0., center=(0., 0.), copy=False):
    c = xy(sk, center)
    cosine, sine = math.cos(rotation), math.sin(rotation)
    def transform(p):
        x, y = sub(p, c)
        return add(add(c, translation), [cosine*x-sine*y, sine*x+cosine*y])
    return _transform(sk, ids, transform, copy, rotated=abs(rotation) > EPS)


@transactional
def scale(sk, ids, center, factor):
    factor = positive(factor, "scale factor")
    c = xy(sk, center)
    return _transform(sk, ids, lambda p: add(c, mul(sub(p, c), factor)), scale_factor=factor)


@transactional
def mirror(sk, ids, axis):
    if axis not in sk["lines"] or math.dist(*line_points(sk, axis)) < EPS:
        raise SolverError("mirror axis must be a line of non-zero length")
    a, b = line_points(sk, axis)
    u = unit(sub(b, a))
    original_points = list(dict.fromkeys(p for eid in ids for p in _refs(sk, eid)))
    before = set(sk["points"])
    result = _transform(sk, ids, lambda p: sub(add(a, mul(u, 2*dot(sub(p, a), u))), sub(p, a)), True, reflected=True)
    new_points = set(sk["points"])-before
    for pid in original_points:
        p = xy(sk, pid)
        target = sub(add(a, mul(u, 2*dot(sub(p, a), u))), sub(p, a))
        other = min(new_points, key=lambda q: math.dist(xy(sk, q), target))
        s.add_constraint(sk, "symmetry", a=pid, b=other, line=axis)
    return result


@transactional
def pattern_rectangular(sk, ids, nx, ny, dx, dy):
    if int(nx) != nx or int(ny) != ny or nx < 1 or ny < 1:
        raise SolverError("pattern counts must be positive integers")
    if any(math.hypot(i*dx, j*dy) < EPS for j in range(int(ny)) for i in range(int(nx)) if i or j):
        raise SolverError("pattern spacing must be nonzero")
    result = []
    for j in range(int(ny)):
        for i in range(int(nx)):
            if i or j:
                result.extend(move_copy(sk, ids, (i*dx, j*dy), copy=True))
    return result


@transactional
def pattern_circular(sk, ids, center, count, total_angle=2*math.pi):
    if int(count) != count or count < 1:
        raise SolverError("pattern count must be a positive integer")
    c = xy(sk, center)
    if count > 1 and all(math.dist(xy(sk, p), c) < EPS for eid in ids for p in _refs(sk, eid)):
        raise SolverError("pattern radius must be nonzero")
    step = total_angle/(count if abs(abs(total_angle)-2*math.pi) < EPS else max(1, count-1))
    result = []
    for i in range(1, int(count)):
        result.extend(move_copy(sk, ids, rotation=i*step, center=center, copy=True))
    return result


@transactional
def offset(sk, ids, distance):
    distance = float(distance)
    if not math.isfinite(distance) or abs(distance) < EPS:
        raise SolverError("offset distance must be finite and nonzero")
    ids = [ids] if isinstance(ids, str) else list(ids)
    if not ids:
        raise SolverError("select at least one curve")
    if len(ids) == 1 and ids[0] in {**sk["circles"], **sk["arcs"]}:
        eid = ids[0]
        c, radius = _circle_data(sk, eid)
        new_radius = positive(radius+distance, "offset radius")
        if eid in sk["circles"]:
            return [s.add_circle(sk, c, new_radius)]
        row = sk["arcs"][eid]
        return [_arc(sk, c, add(c, mul(sub(xy(sk, row["start"]), c), new_radius/radius)),
                     add(c, mul(sub(xy(sk, row["end"]), c), new_radius/radius)), row["ccw"])]
    rows = []
    for eid in ids:
        a, b = line_points(sk, eid)
        direction = unit(sub(b, a))
        delta = mul(normal(direction), distance)
        rows.append((add(a, delta), add(b, delta), direction))
    for i in range(1, len(ids)):
        if math.dist(line_points(sk, ids[i-1])[1], line_points(sk, ids[i])[0]) > 1e-7:
            raise SolverError("offset lines must form an ordered chain")
    closed = math.dist(line_points(sk, ids[0])[0], line_points(sk, ids[-1])[1]) < 1e-7
    vertices = [rows[0][0]]
    for i in range(1, len(rows)):
        vertices.append(intersection(rows[i-1][0], rows[i-1][2], rows[i][0], rows[i][2]))
    if closed:
        vertices[0] = intersection(rows[-1][0], rows[-1][2], rows[0][0], rows[0][2])
        return _polygon(sk, vertices)
    vertices.append(rows[-1][1])
    pids = [point(sk, p) for p in vertices]
    return [_line(sk, a, b) for a, b in zip(pids, pids[1:])]


@transactional
def change_parameters(sk, eid, **params):
    stored = sk.get("tool_parameters", {}).get(eid)
    if stored:
        if stored["kind"] == "slot":
            if set(params) != {"width"}:
                raise SolverError("slot parameters: width")
            half = positive(params["width"], "width")/2
            if "max_width" in stored and 2*half >= stored["max_width"]-EPS:
                raise SolverError("slot width must be smaller than its centerline diameter")
            for pid, row in stored["points"].items():
                sk["points"][pid] = add(row["base"], mul(row["direction"], half))
            stored["width"] = 2*half
        else:
            if set(params) not in ({"radius"}, {"apothem"}):
                raise SolverError("polygon parameters: radius or apothem")
            radius = positive(params["radius"]) if "radius" in params else positive(params["apothem"])/math.cos(math.pi/stored["sides"])
            for pid in stored["points"]:
                sk["points"][pid] = add(stored["center"], mul(sub(xy(sk, pid), stored["center"]), radius/stored["radius"]))
            stored["radius"] = radius
    elif eid in sk["circles"]:
        if set(params) != {"radius"}:
            raise SolverError("circle parameters: radius")
        sk["circles"][eid]["r"] = positive(params["radius"], "radius")
    elif eid in sk["arcs"]:
        if set(params) != {"radius"}:
            raise SolverError("arc parameters: radius")
        c, radius = _circle_data(sk, eid)
        factor = positive(params["radius"], "radius")/radius
        for key in ("start", "end"):
            pid = sk["arcs"][eid][key]
            sk["points"][pid] = add(c, mul(sub(xy(sk, pid), c), factor))
    elif eid in sk["conics"]:
        if set(params) != {"rho"} or not 0 < float(params["rho"]) < 1:
            raise SolverError("conic parameters: 0 < rho < 1")
        sk["conics"][eid]["rho"] = float(params["rho"])
    elif eid in sk["ellipses"]:
        if not set(params) <= {"major_radius", "minor_radius"}:
            raise SolverError("ellipse parameters: major_radius, minor_radius")
        row = sk["ellipses"][eid]
        c, a = xy(sk, row["center"]), xy(sk, row["major"])
        old_major = math.dist(c, a)
        major = positive(params.get("major_radius", old_major))
        minor = positive(params.get("minor_radius", old_major*row["minor_ratio"]))
        if minor > major:
            raise SolverError("minor radius exceeds major radius")
        sk["points"][row["major"]] = add(c, mul(sub(a, c), major/old_major))
        row["minor_ratio"] = minor/major
    elif eid in sk["texts"]:
        if not set(params) <= {"text", "height"}:
            raise SolverError("text parameters: text, height")
        row = sk["texts"][eid]
        args = (params.get("text", row["text"]), row.get("frame") if row["mode"] == "frame" else row["path"],
                params.get("height", row["height"]), row.get("font"))
        new_id = (text_frame if row["mode"] == "frame" else text_on_path)(sk, *args)
        sk["texts"][eid] = sk["texts"].pop(new_id)
    else:
        raise SolverError("entity has no supported editable parameters")
    if "radius" in params:
        for row in sk["constraints"]:
            if row.get("a") == eid and row["kind"] in ("radius", "diameter"):
                if "expression" in row:
                    raise SolverError("edit the named radius parameter instead")
                row["value"] = params["radius"]*(2 if row["kind"] == "diameter" else 1)
    return eid


def _differential(sk, eid, endpoint):
    if endpoint not in ("start", "end"):
        raise SolverError("endpoint must be start or end")
    return _profiles().differential(sk, eid, endpoint)


@transactional
def blend_curve(sk, first, second, first_endpoint="end", second_endpoint="start"):
    a, u, ka = _differential(sk, first, first_endpoint)
    b, v, kb = _differential(sk, second, second_endpoint)
    length = positive(math.dist(a, b), "blend span")
    if first_endpoint == "start":
        u, ka = mul(u, -1), -ka
    if second_endpoint == "end":
        v, kb = mul(v, -1), -kb
    p1, p4 = add(a, mul(u, length/5)), sub(b, mul(v, length/5))
    p2 = add(sub(mul(p1, 2), a), mul(normal(u), ka*length*length/20))
    p3 = add(sub(mul(p4, 2), b), mul(normal(v), kb*length*length/20))
    sid = s.add_spline(sk, [a, p1, p2, p3, p4, b], samples=128)
    sk["splines"][sid]["kind"] = "blend"
    return sid


def _font(font, height):
    from OCP.NCollection import NCollection_Utf8String
    from OCP.StdPrs import StdPrs_BRepFont
    path = Path(font) if font else None
    if path is None or not path.is_file():
        if not shutil.which("fc-match"):
            raise SolverError("No font found: install a system TrueType font and fontconfig, or supply a font file")
        result = subprocess.run(["fc-match", "-f", "%{file}", font or "sans"], capture_output=True, text=True, check=False)
        path = Path(result.stdout.strip())
    if not path.is_file():
        raise SolverError("No font found: supply a valid TrueType font file")
    try:
        return StdPrs_BRepFont(NCollection_Utf8String(str(path)), height), str(path)
    except Exception as exc:
        raise SolverError(f"Cannot load font {path.name}") from exc


def _outlines(font, text):
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepTools import BRepTools_WireExplorer
    from OCP.NCollection import NCollection_Utf8String
    from OCP.StdPrs import StdPrs_BRepTextBuilder
    from OCP.TopAbs import TopAbs_WIRE, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    shape = StdPrs_BRepTextBuilder().Perform(font, NCollection_Utf8String(text))
    explorer = TopExp_Explorer(shape, TopAbs_WIRE)
    loops = []
    while explorer.More():
        wire = TopoDS.Wire_s(explorer.Current())
        edges = BRepTools_WireExplorer(wire)
        loop = []
        while edges.More():
            edge = edges.Current()
            curve = BRepAdaptor_Curve(edge)
            lower, upper = curve.FirstParameter(), curve.LastParameter()
            points = [curve.Value(lower+(upper-lower)*i/16) for i in range(17)]
            if edge.Orientation() == TopAbs_REVERSED:
                points.reverse()
            loop.extend([[p.X(), p.Y()] for p in points][:-1])
            edges.Next()
        if loop:
            loop.append(list(loop[0]))
            loops.append(loop)
        explorer.Next()
    return loops


@transactional
def text_frame(sk, text, frame, height, font=None):
    height = positive(height, "text height")
    if not isinstance(text, str) or not text.strip():
        raise SolverError("text must not be empty")
    if len(frame) != 2:
        raise SolverError("text frame needs two corners")
    a, b = [xy(sk, p) for p in frame]
    width, available_height = positive(abs(b[0]-a[0]), "frame width"), positive(abs(b[1]-a[1]), "frame height")
    brep_font, path = _font(font, height)
    loops = _outlines(brep_font, text)
    if not loops:
        raise SolverError("font produced no text outlines")
    points = [p for loop in loops for p in loop]
    xmin, ymin = [min(p[k] for p in points) for k in (0, 1)]
    xmax, ymax = [max(p[k] for p in points) for k in (0, 1)]
    factor = min(1., width/positive(xmax-xmin), available_height/positive(ymax-ymin))
    origin = [min(a[0], b[0]), min(a[1], b[1])]
    loops = [[add(origin, mul(sub(p, [xmin, ymin]), factor)) for p in loop] for loop in loops]
    return entity(sk, "texts", {"text": text, "height": height, "mode": "frame",
                               "frame": [point(sk, p) for p in frame], "font": path,
                               "outlines_uv": loops}, "t")


@transactional
def text_on_path(sk, text, path, height, font=None):
    height = positive(height, "text height")
    if not isinstance(text, str) or not text.strip():
        raise SolverError("text must not be empty")
    if path not in {**sk["lines"], **sk["arcs"], **sk["splines"]}:
        raise SolverError("text path must be a line, arc, or spline")
    brep_font, font_path = _font(font, height)
    points = sample_entity_uv(sk, path)
    distances = [0.]
    for a, b in zip(points, points[1:]):
        distances.append(distances[-1]+math.dist(a, b))
    positive(distances[-1], "path length")
    advances = [brep_font.AdvanceX(char, text[i+1] if i+1 < len(text) else "\0") for i, char in enumerate(text)]
    if sum(advances) > distances[-1]+EPS:
        raise SolverError("text does not fit on path")
    loops, cursor = [], 0.
    for char, advance in zip(text, advances):
        index = next((i for i in range(len(points)-1) if distances[i+1] >= cursor), len(points)-2)
        tangent = unit(sub(points[index+1], points[index]))
        origin = add(points[index], mul(tangent, cursor-distances[index]))
        for loop in _outlines(brep_font, char):
            loops.append([add(origin, add(mul(tangent, p[0]), mul(normal(tangent), p[1]))) for p in loop])
        cursor += advance
    if not loops:
        raise SolverError("font produced no text outlines")
    return entity(sk, "texts", {"text": text, "height": height, "mode": "path", "path": path,
                               "font": font_path, "outlines_uv": loops}, "t")


def refresh_three_point_arcs(sk):
    for row in sk.get("arcs", {}).values():
        if "points" not in row:
            continue
        points = row["points"]
        if len(points) != 3:
            raise SolverError("arc requires start, middle and end sketch point IDs")
        if row.get("mode") == "center_start_end":
            row.update(center=points[0], start=points[1], end=points[2], ccw=not row.get("clockwise", False))
            continue
        a, b, c = [xy(sk, pid) for pid in points]
        center, _ = circumcircle(a, b, c)
        if "center" not in row:
            row["center"] = point(sk, center)
        else:
            sk["points"][row["center"]] = center
        row.update(start=points[0], end=points[2], ccw=cross(sub(b, a), sub(c, b)) > 0)


def validate_entities(sk, *, allow_degenerate_lines=False):
    try:
        refresh_three_point_arcs(sk)
        for lid in sk.get("lines", {}):
            if math.dist(*line_points(sk, lid)) <= EPS and not allow_degenerate_lines:
                raise SolverError(f"line {lid!r} is degenerate")
        for row in sk.get("arcs", {}).values():
            c, a, b = [xy(sk, row[key]) for key in ("center", "start", "end")]
            positive(math.dist(c, a), "arc radius")
            positive(math.dist(a, b), "arc chord")
            if not isinstance(row["ccw"], bool):
                raise SolverError("arc ccw must be boolean")
        for row in sk.get("ellipses", {}).values():
            positive(math.dist(xy(sk, row["center"]), xy(sk, row["major"])), "major radius")
            if not 0 < row["minor_ratio"] <= 1:
                raise SolverError("ellipse minor_ratio must be in (0, 1]")
            if "start" in row or "end" in row:
                center, major = xy(sk, row["center"]), xy(sk, row["major"])
                axis = sub(major, center)
                radius = math.hypot(*axis)
                u = unit(axis)
                for key in ("start", "end"):
                    v = sub(xy(sk, row[key]), center)
                    residual = (dot(v, u)/radius)**2+(dot(v, normal(u))/(radius*row["minor_ratio"]))**2-1
                    if abs(residual) > 1e-7:
                        raise SolverError("elliptical arc endpoint is not on the ellipse")
                if not isinstance(row.get("ccw", True), bool):
                    raise SolverError("elliptical arc ccw must be boolean")
                positive(math.dist(xy(sk, row["start"]), xy(sk, row["end"])), "elliptical arc chord")
        for row in sk.get("conics", {}).values():
            if not 0 < row["rho"] < 1:
                raise SolverError("conic rho must be between zero and one")
            a, b, c = [xy(sk, row[key]) for key in ("start", "end", "apex")]
            if abs(cross(sub(b, a), sub(c, a))) < EPS:
                raise SolverError("conic points are collinear")
        for row in sk.get("splines", {}).values():
            if row.get("kind", "fit") not in ("fit", "control", "bezier", "blend"):
                raise SolverError("unknown spline kind")
            if row.get("kind") == "blend" and len(row["points"]) != 6:
                raise SolverError("blend requires six quintic control points")
            if "knots" in row:
                knots, mults, degree = row["knots"], row["multiplicities"], row["degree"]
                if (row.get("kind") != "control" or type(degree) is not int or not 1 <= degree <= 25
                        or len(knots) < 2 or len(knots) != len(mults)
                        or any(not math.isfinite(k) for k in knots)
                        or any(b <= a for a, b in zip(knots, knots[1:]))
                        or any(type(n) is not int or not 1 <= n <= degree+1 for n in mults)
                        or sum(mults) != len(row["points"])+degree+1
                        or mults[0] != degree+1 or mults[-1] != degree+1):
                    raise SolverError("invalid exact spline knots")
        for row in sk.get("texts", {}).values():
            if set(row) == {"payload", "anchor", "height"}:
                continue
            positive(row["height"], "text height")
            if not isinstance(row["text"], str) or not row["text"].strip():
                raise SolverError("text must not be empty")
            if row["mode"] == "frame":
                if len(row["frame"]) != 2:
                    raise SolverError("text frame needs two points")
                for pid in row["frame"]:
                    xy(sk, pid)
            elif row["mode"] == "path":
                if row["path"] not in {**sk["lines"], **sk["arcs"], **sk["splines"]}:
                    raise SolverError("text path is missing")
            else:
                raise SolverError("invalid text mode")
            if not row["outlines_uv"] or any(not math.isfinite(v) for loop in row["outlines_uv"] for p in loop for v in p):
                raise SolverError("text outlines must be nonempty and finite")
    except (KeyError, TypeError, ValueError) as exc:
        raise SolverError(f"invalid sketch entity: {exc}") from exc
