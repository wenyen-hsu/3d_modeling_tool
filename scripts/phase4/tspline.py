"""Editable polygon cages evaluated as Catmull-Clark surfaces, without T-junctions.

Insert Point makes n-gons, not Autodesk-style local T-spline refinement.
All operations return independent, deterministic JSON-serializable definitions.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math


class TSplineError(ValueError):
    pass


def _fail(condition, message):
    if not condition:
        raise TSplineError(message)


def _vec(p):
    _fail(isinstance(p, (list, tuple)) and len(p) == 3, "point: expected three coordinates")
    _fail(all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in p), "point: coordinates must be finite")
    return list(map(float, p))


def _add(a, b):
    return [x + y for x, y in zip(a, b)]


def _mul(a, s):
    return [x * s for x in a]


def _sub(a, b):
    return _add(a, _mul(b, -1))


def _dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def _cross(a, b):
    return [a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0]]


def _norm(a):
    return math.sqrt(_dot(a, a))


def _unit(a):
    a = _vec(a)
    _fail(_norm(a) > 1e-12, "direction: must be nonzero")
    return _mul(a, 1/_norm(a))


def _avg(points):
    return [sum(p[k] for p in points)/len(points) for k in range(3)]


def _lerp(a, b, t):
    return _add(_mul(a, 1-t), _mul(b, t))


def _integer(n, low, high, label):
    _fail(type(n) is int and low <= n <= high, f"{label}: integer {low}..{high} required")
    return n


def _positive(n, label):
    _fail(isinstance(n, (float, int)) and not isinstance(n, bool) and math.isfinite(n) and n > 0, f"{label}: must be positive")
    return float(n)


def _edges(faces):
    edges = {}
    for fi, f in enumerate(faces):
        for a, b in zip(f, f[1:]+f[:1]):
            edges.setdefault(tuple(sorted((a, b))), []).append((fi, a, b))
    return edges


def validate(cage):
    """Validate and normalize a cage; reject nonmanifold vertices as well as edges."""
    _fail(isinstance(cage, dict), "cage: expected object")
    _fail(isinstance(cage.get("vertices", []), (list, tuple)), "cage: vertices must be an array")
    vertices = [_vec(v) for v in cage.get("vertices", [])]
    _fail(0 < len(vertices) <= 4000, "cage: requires 1..4000 vertices")
    faces = copy.deepcopy(cage.get("faces", []))
    _fail(isinstance(faces, list) and bool(faces), "cage: requires faces")
    used = set()
    for f in faces:
        _fail(isinstance(f, list) and len(f) >= 3, "face: requires at least three distinct indices")
        _fail(all(type(i) is int and 0 <= i < len(vertices) for i in f), "face: index out of range")
        _fail(len(set(f)) == len(f), "face: requires at least three distinct indices")
        used.update(f)
        area = [0., 0., 0.]
        for a, b in zip(f, f[1:]+f[:1]):
            area = _add(area, _cross(vertices[a], vertices[b]))
        _fail(_norm(area) > 1e-12, "face: degenerate polygon")
    _fail(len(used) == len(vertices), "cage: unused vertices")
    edges = _edges(faces)
    for incidences in edges.values():
        _fail(len(incidences) <= 2, "cage: nonmanifold edge")
        if len(incidences) == 2:
            _fail(incidences[0][1:] == incidences[1][1:][::-1], "cage: inconsistent orientation")
    vertex_faces = [set() for _ in vertices]
    vertex_edges = [[] for _ in vertices]
    for fi, face in enumerate(faces):
        for v in face:
            vertex_faces[v].add(fi)
    for e, uses in edges.items():
        for v in e:
            vertex_edges[v].append(uses)
    for v in range(len(vertices)):
        incident = vertex_faces[v]
        reached = {min(incident)}
        pending = list(reached)
        while pending:
            f = pending.pop()
            for uses in vertex_edges[v]:
                if any(u[0] == f for u in uses):
                    for other, _, _ in uses:
                        if other not in reached:
                            reached.add(other)
                            pending.append(other)
        _fail(reached == incident, "cage: nonmanifold vertex")
        _fail(sum(len(u) == 1 for u in vertex_edges[v]) in (0, 2), "cage: nonmanifold boundary")
    creases = []
    _fail(isinstance(cage.get("creases", []), (list, tuple)), "crease: expected edge array")
    for e in cage.get("creases", []):
        _fail(isinstance(e, (list, tuple)) and len(e) == 2 and all(type(i) is int for i in e) and tuple(sorted(e)) in edges, "crease: edge not found")
        creases.append(tuple(sorted(e)))
    frozen = cage.get("frozen", [])
    _fail(isinstance(frozen, (list, tuple)) and all(type(i) is int and 0 <= i < len(vertices) for i in frozen), "frozen: index out of range")
    _fail(type(cage.get("finished", False)) is bool, "finished: expected boolean")
    return {"vertices": vertices, "faces": faces, "creases": [list(e) for e in sorted(set(creases))], "frozen": sorted(set(frozen)), "finished": bool(cage.get("finished", False))}


def _cage(vertices, faces, creases=(), frozen=(), finished=False):
    return validate(dict(vertices=vertices, faces=faces, creases=creases, frozen=frozen, finished=finished))


def _compact(c):
    used = sorted({i for f in c["faces"] for i in f})
    remap = {v: i for i, v in enumerate(used)}
    edges = _edges(c["faces"])
    return _cage([c["vertices"][i] for i in used], [[remap[i] for i in f] for f in c["faces"]],
                 [[remap[a], remap[b]] for a, b in c["creases"] if (a, b) in edges],
                 [remap[i] for i in c["frozen"] if i in remap], c["finished"])


def form_plane(origin=(0, 0, 0), length=1, width=1, divisions=(1, 1)):
    o = _vec(origin)
    length, width = _positive(length, "length"), _positive(width, "width")
    _fail(isinstance(divisions, (list, tuple)) and len(divisions) == 2, "divisions: expected two integers")
    nx, ny = [_integer(n, 1, 32, "divisions") for n in divisions]
    vertices = [_add(o, [length*i/nx, width*j/ny, 0]) for j in range(ny+1) for i in range(nx+1)]
    faces = [[j*(nx+1)+i, j*(nx+1)+i+1, (j+1)*(nx+1)+i+1, (j+1)*(nx+1)+i] for j in range(ny) for i in range(nx)]
    return _cage(vertices, faces)


def form_box(origin=(0, 0, 0), length=1, width=1, height=1, divisions=(1, 1, 1)):
    o = _vec(origin)
    sizes = [_positive(x, n) for x, n in zip((length, width, height), ("length", "width", "height"))]
    _fail(isinstance(divisions, (list, tuple)) and len(divisions) == 3, "divisions: expected three integers")
    ns = [_integer(n, 1, 32, "divisions") for n in divisions]
    vertices, faces, ids = [], [], {}
    for axis in range(3):
        u, v = (axis+1)%3, (axis+2)%3
        for side in (0, 1):
            for j in range(ns[v]):
                for i in range(ns[u]):
                    face = []
                    for a, b in ((i, j), (i+1, j), (i+1, j+1), (i, j+1)):
                        p = [0, 0, 0]
                        p[axis], p[u], p[v] = side*ns[axis], a, b
                        key = tuple(p)
                        if key not in ids:
                            ids[key] = len(vertices)
                            vertices.append([o[k]+sizes[k]*p[k]/ns[k] for k in range(3)])
                        face.append(ids[key])
                    faces.append(face if side else face[::-1])
    return _cage(vertices, faces)


def form_quadball(center=(0, 0, 0), radius=1, divisions=2):
    c, r = _vec(center), _positive(radius, "radius")
    cage = form_box((-1, -1, -1), 2, 2, 2, (divisions,)*3)
    cage["vertices"] = [_add(c, _mul(_unit(v), r)) for v in cage["vertices"]]
    return validate(cage)


def _rings(rings, caps=False):
    n = len(rings[0])
    faces = [[j*n+i, j*n+(i+1)%n, (j+1)*n+(i+1)%n, (j+1)*n+i] for j in range(len(rings)-1) for i in range(n)]
    if caps:
        faces += [list(range(n-1, -1, -1)), list(range((len(rings)-1)*n, len(rings)*n))]
    return _cage([p for ring in rings for p in ring], faces)


def form_cylinder(origin=(0, 0, 0), radius=1, height=1, sides=8, height_divisions=1, caps=True):
    o, r, h = _vec(origin), _positive(radius, "radius"), _positive(height, "height")
    n, d = _integer(sides, 3, 128, "sides"), _integer(height_divisions, 1, 32, "height_divisions")
    _fail(type(caps) is bool, "caps: expected boolean")
    cage = _rings([[_add(o, [r*math.cos(2*math.pi*i/n), r*math.sin(2*math.pi*i/n), h*j/d]) for i in range(n)] for j in range(d+1)], caps)
    if not caps:
        return form_modify(cage, "interpolate", iterations=20)
    if n > 4 and n % 2 == 0:
        cage["faces"] = cage["faces"][:-2]
        for j in (0, d):
            center = len(cage["vertices"])
            cage["vertices"].append(_add(o, [0, 0, h*j/d]))
            for i in range(0, n, 2):
                f = [center, j*n+i, j*n+(i+1)%n, j*n+(i+2)%n]
                cage["faces"].append(f if j else f[::-1])
    return validate(cage)


def form_sphere(center=(0, 0, 0), radius=1, longitude=8, latitude=4):
    o, r = _vec(center), _positive(radius, "radius")
    n, d = _integer(longitude, 3, 128, "longitude"), _integer(latitude, 2, 128, "latitude")
    rings = [[_add(o, [r*math.sin(math.pi*j/d)*math.cos(2*math.pi*i/n), r*math.sin(math.pi*j/d)*math.sin(2*math.pi*i/n), -r*math.cos(math.pi*j/d)]) for i in range(n)] for j in range(1, d)]
    vertices = [p for ring in rings for p in ring]+[_add(o, [0, 0, -r]), _add(o, [0, 0, r])]
    bottom, top = len(vertices)-2, len(vertices)-1
    faces = [[j*n+i, j*n+(i+1)%n, (j+1)*n+(i+1)%n, (j+1)*n+i] for j in range(d-2) for i in range(n)]
    faces += [[bottom, (i+1)%n, i] for i in range(n)]
    faces += [[top, (d-2)*n+i, (d-2)*n+(i+1)%n] for i in range(n)]
    return form_modify(_cage(vertices, faces), "interpolate", iterations=20)


def form_torus(center=(0, 0, 0), major_radius=2, minor_radius=0.5, major_sides=8, minor_sides=8):
    o, r, s = _vec(center), _positive(major_radius, "major_radius"), _positive(minor_radius, "minor_radius")
    _fail(r > s, "torus: major_radius must exceed minor_radius")
    n, m = _integer(major_sides, 3, 128, "major_sides"), _integer(minor_sides, 3, 128, "minor_sides")
    vertices = [_add(o, [(r+s*math.cos(2*math.pi*j/m))*math.cos(2*math.pi*i/n), (r+s*math.cos(2*math.pi*j/m))*math.sin(2*math.pi*i/n), s*math.sin(2*math.pi*j/m)]) for i in range(n) for j in range(m)]
    return form_modify(_cage(vertices, [[i*m+j, ((i+1)%n)*m+j, ((i+1)%n)*m+(j+1)%m, i*m+(j+1)%m] for i in range(n) for j in range(m)]),
                       "interpolate", iterations=20)


def _path(points):
    _fail(isinstance(points, (list, tuple)), "path: expected point array")
    pts = [_vec(p) for p in points]
    _fail(len(pts) >= 2, "path: requires at least two points")
    _fail(all(_norm(_sub(a, b)) > 1e-12 for a, b in zip(pts, pts[1:])), "path: consecutive points coincide")
    return pts


def form_pipe(path, radius=1, sides=8, diameters=None, thickness=None):
    pts, r, n = _path(path), _positive(radius, "radius"), _integer(sides, 3, 128, "sides")
    radii = None
    if diameters is not None:
        _fail(isinstance(diameters, (list, tuple)) and len(diameters) == len(pts)-1,
              "diameters: expected one value per path segment")
        values = [_positive(d, "diameters")/2 for d in diameters]
        expanded, radii = [pts[0]], [values[0]]
        for i, (a, b) in enumerate(zip(pts, pts[1:])):
            for t in (.25, .5, .75):
                expanded.append(_lerp(a, b, t))
                radii.append(values[i])
            expanded.append(b)
            radii.append((values[i]+values[i+1])/2 if i+1 < len(values) else values[i])
        pts = expanded
        radii = [v*3/(2+math.cos(2*math.pi/n)) for v in radii]
    if thickness is not None:
        wall = _positive(thickness, "thickness")
        outer = min(diameters)/2 if diameters is not None else r
        _fail(wall < outer, "thickness: must be less than outer radius")
    rings, x = [], None
    previous = None
    for i, p in enumerate(pts):
        z = _unit(_sub(pts[min(i+1, len(pts)-1)], pts[max(i-1, 0)]))
        if x is None:
            x = _unit(_cross(z, [1, 0, 0] if abs(z[0]) < .9 else [0, 1, 0]))
        else:
            axis = _cross(previous, z)
            sine, cosine = _norm(axis), _dot(previous, z)
            _fail(cosine > -1+1e-10, "path: reversing tangent")
            if sine > 1e-12:
                x = _rotate(x, _mul(axis, 1/sine), math.atan2(sine, cosine))
        y = _cross(z, x)
        current = r if radii is None else radii[i]
        rings.append([_add(p, _add(_mul(x, current*math.cos(2*math.pi*j/n)), _mul(y, current*math.sin(2*math.pi*j/n)))) for j in range(n)])
        previous = z
    cage = _rings(rings)
    return cage if thickness is None else form_modify(cage, "thicken", thickness=-wall)


def form_face(points):
    _fail(isinstance(points, (list, tuple)) and len(points) in (3, 4), "face: expected three or four points")
    return _cage(points, [list(range(len(points)))])


def _profile(profile):
    _fail(isinstance(profile, (list, tuple)) and len(profile) >= 4, "profile: requires a closed profile")
    pts = [_vec(p) for p in profile]
    _fail(_norm(_sub(pts[0], pts[-1])) < 1e-9, "profile: requires a closed profile")
    _cage(pts[:-1], [list(range(len(pts)-1))])
    normal = _polygon_normal(pts[:-1])
    _fail(all(abs(_dot(_sub(p, pts[0]), normal)) < 1e-8 for p in pts), "profile: points must be coplanar")
    return pts[:-1]


def _polygon_normal(points):
    normal = [0., 0., 0.]
    for a, b in zip(points, points[1:]+points[:1]):
        normal = _add(normal, _cross(a, b))
    return _unit(normal)


def form_sketch_extrude(profile=None, distance=1):
    _fail(isinstance(distance, (int, float)) and math.isfinite(distance) and distance != 0, "distance: must be finite and nonzero")
    if isinstance(profile, (list, tuple)) and len(profile) == 2:
        pts = _path(profile)
        return _cage(pts + [_add(p, [0, 0, distance]) for p in pts], [[0, 1, 3, 2]])
    pts = _profile(profile)
    n = _polygon_normal(pts)
    result = _rings([pts, [_add(p, _mul(n, distance)) for p in pts]], True)
    if distance < 0:
        result["faces"] = [f[::-1] for f in result["faces"]]
    return result


def _rotate(p, axis, angle):
    return _add(_add(_mul(p, math.cos(angle)), _mul(_cross(axis, p), math.sin(angle))), _mul(axis, _dot(axis, p)*(1-math.cos(angle))))


def form_sketch_revolve(profile=None, axis_origin=(0, 0, 0), axis_dir=(0, 0, 1), angle_deg=360, segments=8):
    open_profile = isinstance(profile, (list, tuple)) and len(profile) == 2
    pts, o, axis = (_path(profile) if open_profile else _profile(profile)), _vec(axis_origin), _unit(axis_dir)
    n = _integer(segments, 3, 128, "segments")
    _fail(isinstance(angle_deg, (int, float)) and math.isfinite(angle_deg) and 0 < angle_deg <= 360, "angle_deg: must be in (0,360]")
    closed = angle_deg == 360
    rings = [[_add(o, _rotate(_sub(p, o), axis, math.radians(angle_deg)*i/n)) for p in pts] for i in range(n if closed else n+1)]
    if open_profile:
        return _cage([p for ring in rings for p in ring],
                     [[2*i, 2*((i+1)%len(rings)), 2*((i+1)%len(rings))+1, 2*i+1]
                      for i in range(n)])
    cage = _rings(rings, not closed)
    if closed:
        m = len(pts)
        cage["faces"] += [[(n-1)*m+j, (n-1)*m+(j+1)%m, (j+1)%m, j] for j in range(m)]
    cage = validate(cage)
    if _signed_volume(display_mesh(cage, level=0)) < 0:
        cage["faces"] = [f[::-1] for f in cage["faces"]]
    return cage


def form_sketch_loft(profile=None, second_profile=None, offset=(0, 0, 1), scale=1):
    if isinstance(profile, (list, tuple)) and len(profile) == 2:
        a = _path(profile)
        if second_profile is None:
            s, o, c = _positive(scale, "scale"), _vec(offset), _avg(a)
            b = [_add(_add(c, o), _mul(_sub(p, c), s)) for p in a]
        else:
            b = _path(second_profile)
        _fail(len(b) == 2, "loft: profile counts must match")
        return _cage(a+b, [[0, 1, 3, 2]])
    a = _profile(profile)
    if second_profile is not None:
        b = _profile(second_profile)
    else:
        s, o, c = _positive(scale, "scale"), _vec(offset), _avg(a)
        b = [_add(_add(c, o), _mul(_sub(p, c), s)) for p in a]
    _fail(len(a) == len(b), "loft: profile counts must match")
    return _rings([a, b], True)


def form_sketch_sweep(profile=None, path=()):
    open_profile = isinstance(profile, (list, tuple)) and len(profile) == 2
    pts, path = (_path(profile) if open_profile else _profile(profile)), _path(path)
    center = _avg(pts)
    previous = _unit(_sub(path[1], path[0])) if open_profile else _polygon_normal(pts)
    relative = [_sub(p, center) for p in pts]
    rings = []
    for i, q in enumerate(path):
        tangent = _unit(_sub(path[min(i+1, len(path)-1)], path[max(i-1, 0)]))
        axis = _cross(previous, tangent)
        sine, cosine = _norm(axis), _dot(previous, tangent)
        if sine > 1e-12:
            relative = [_rotate(v, _mul(axis, 1/sine), math.atan2(sine, cosine)) for v in relative]
        elif cosine < 0:
            _fail(i == 0, "path: reversing tangent")
            axis = _unit(_cross(previous, [1, 0, 0] if abs(previous[0]) < .9 else [0, 1, 0]))
            relative = [_rotate(v, axis, math.pi) for v in relative]
        rings.append([_add(_add(center, _sub(q, path[0])), v) for v in relative])
        previous = tangent
    if open_profile:
        return _cage([p for ring in rings for p in ring],
                     [[2*i, 2*i+1, 2*i+3, 2*i+2] for i in range(len(rings)-1)])
    return _rings(rings, True)


def form_from_quad_mesh(vertices, faces):
    _fail(isinstance(faces, list) and all(isinstance(f, list) and len(f) == 4 for f in faces), "quad mesh: all faces must be quads")
    return _cage(vertices, faces)


def form_from_brep_face(body, face_id, nu=4, nv=4, *, sampler):
    _integer(nu, 2, 32, "nu")
    _integer(nv, 2, 32, "nv")
    grid = _call("face sampler", sampler, body, face_id, nu, nv)
    if isinstance(grid, dict):
        return validate(grid)
    _fail(isinstance(grid, (list, tuple)) and len(grid) == nu and all(isinstance(row, (list, tuple)) and len(row) == nv for row in grid), "face sampler: invalid grid")
    return _cage([p for row in grid for p in row], [[i*nv+j, (i+1)*nv+j, (i+1)*nv+j+1, i*nv+j+1] for i in range(nu-1) for j in range(nv-1)])


def _topology(c):
    edges = _edges(c["faces"])
    sharp = {tuple(e) for e in c["creases"]} | {e for e, u in edges.items() if len(u) == 1}
    neighbours = [set() for _ in c["vertices"]]
    incident = [[] for _ in c["vertices"]]
    for a, b in edges:
        neighbours[a].add(b)
        neighbours[b].add(a)
    for i, f in enumerate(c["faces"]):
        for v in f:
            incident[v].append(i)
    return edges, sharp, neighbours, incident


def _step(c):
    vs, fs = c["vertices"], c["faces"]
    edges, sharp, neighbours, incident = _topology(c)
    centers = [_avg([vs[v] for v in f]) for f in fs]
    vertices = []
    for i, p in enumerate(vs):
        sn = sorted(v for v in neighbours[i] if tuple(sorted((i, v))) in sharp)
        if len(sn) >= 3 or (len(sn) == 2 and len(neighbours[i]) == 2):
            q = p[:]
        elif len(sn) == 2:
            q = _add(_mul(p, .75), _mul(_add(vs[sn[0]], vs[sn[1]]), .125))
        else:
            n = len(neighbours[i])
            q = _mul(_add(_add(_avg([centers[j] for j in incident[i]]), _mul(_avg([_avg([p, vs[j]]) for j in sorted(neighbours[i])]), 2)), _mul(p, n-3)), 1/n)
        vertices.append(q)
    edge_ids = {}
    creases = []
    explicit_sharp = {tuple(x) for x in c["creases"]}
    for e, uses in edges.items():
        a, b = e
        edge_ids[e] = len(vertices)
        vertices.append(_avg([vs[a], vs[b]]) if e in sharp else _avg([vs[a], vs[b]]+[centers[u[0]] for u in uses]))
        if e in explicit_sharp:
            creases.extend([[a, edge_ids[e]], [b, edge_ids[e]]])
    faces, children = [], []
    for fi, f in enumerate(fs):
        center_id = len(vertices)
        vertices.append(centers[fi])
        child = []
        for j, a in enumerate(f):
            child.append(len(faces))
            faces.append([a, edge_ids[tuple(sorted((a, f[(j+1)%len(f)])))], center_id, edge_ids[tuple(sorted((f[j-1], a)))]])
        children.append(child)
    return dict(vertices=vertices, faces=faces, creases=[sorted(e) for e in creases], frozen=c["frozen"][:], finished=c["finished"]), children


def subdivide(cage, levels=1):
    """Uniform Catmull-Clark refinement; evaluation meshes may exceed cage limits."""
    c = validate(cage)
    _integer(levels, 0, 5, "levels")
    for _ in range(levels):
        c, _ = _step(c)
    return c


def _limit(c):
    vs = c["vertices"]
    edges, sharp, neighbours, incident = _topology(c)
    out = []
    for i, p in enumerate(vs):
        sn = sorted(v for v in neighbours[i] if tuple(sorted((i, v))) in sharp)
        if len(sn) >= 3 or (len(sn) == 2 and len(neighbours[i]) == 2):
            q = p[:]
        elif len(sn) == 2:
            q = _mul(_add(_mul(p, 4), _add(vs[sn[0]], vs[sn[1]])), 1/6)
        else:
            n = len(neighbours[i])
            diagonals = []
            for fi in incident[i]:
                f = c["faces"][fi]
                diagonals.append(vs[f[(f.index(i)+2)%4]])
            q = _mul(_add(_add(_mul(p, n*n), _mul([sum(vs[j][k] for j in sorted(neighbours[i])) for k in range(3)], 4)), [sum(d[k] for d in diagonals) for k in range(3)]), 1/(n*(n+5)))
        out.append(q)
    return out


def limit_positions(cage, levels=3):
    _integer(levels, 1, 5, "levels")
    c = subdivide(cage, levels)
    return _limit(c)[:len(cage["vertices"])]


def display_mesh(cage, level=None):
    c = validate(cage)
    if level is None:
        level = 2 if sum(len(f) for f in c["faces"])*8 <= 60000 else 1
    _integer(level, 0, 5, "level")
    for _ in range(level):
        c, _ = _step(c)
    if any(len(f) != 4 for f in c["faces"]):
        c, _ = _step(c)
    points = _limit(c)
    return {"positions": [x for p in points for x in p], "indices": [v for f in c["faces"] for tri in ((f[0], f[1], f[2]), (f[0], f[2], f[3])) for v in tri]}


def _signed_volume(mesh):
    ps = [mesh["positions"][i:i+3] for i in range(0, len(mesh["positions"]), 3)]
    volume = 0.
    for i in range(0, len(mesh["indices"]), 3):
        a, b, d = [ps[j] for j in mesh["indices"][i:i+3]]
        volume += _dot(a, _cross(b, d))/6
    return volume


def stats(cage, level=4):
    """Area and enclosed volume of the limit-projected mesh (level 4 by default)."""
    c = validate(cage)
    mesh = display_mesh(c, level)
    ps = [mesh["positions"][i:i+3] for i in range(0, len(mesh["positions"]), 3)]
    area, volume = 0., 0.
    for i in range(0, len(mesh["indices"]), 3):
        a, b, d = [ps[j] for j in mesh["indices"][i:i+3]]
        area += _norm(_cross(_sub(b, a), _sub(d, a)))/2
        volume += _dot(a, _cross(b, d))/6
    closed = all(len(u) == 2 for u in _edges(c["faces"]).values())
    return dict(closed=closed, vertex_count=len(c["vertices"]), face_count=len(c["faces"]), limit_area=area,
                limit_volume=abs(volume) if closed else None, bbox=[[min(p[k] for p in ps) for k in range(3)], [max(p[k] for p in ps) for k in range(3)]])


def limit_grids(cage, level=3):
    """One uniform, limit-projected grid per original quad face."""
    c = validate(cage)
    _integer(level, 1, 5, "level")
    if any(len(f) != 4 for f in c["faces"]):
        c, _ = _step(c)
    grids = [[[f[0], f[3]], [f[1], f[2]]] for f in c["faces"]]
    for _ in range(level):
        edges = _edges(c["faces"])
        edge_ids = {e: len(c["vertices"])+i for i, e in enumerate(edges)}
        center_ids = {tuple(sorted(f)): len(c["vertices"])+len(edges)+i for i, f in enumerate(c["faces"])}
        expanded = []
        for grid in grids:
            n = len(grid)
            g = [[None]*(2*n-1) for _ in range(2*n-1)]
            for i in range(n):
                for j in range(n):
                    g[2*i][2*j] = grid[i][j]
                    if i+1 < n:
                        g[2*i+1][2*j] = edge_ids[tuple(sorted((grid[i][j], grid[i+1][j])))]
                    if j+1 < n:
                        g[2*i][2*j+1] = edge_ids[tuple(sorted((grid[i][j], grid[i][j+1])))]
                    if i+1 < n and j+1 < n:
                        g[2*i+1][2*j+1] = center_ids[tuple(sorted((grid[i][j], grid[i+1][j], grid[i+1][j+1], grid[i][j+1])))]
            expanded.append(g)
        grids = expanded
        c, _ = _step(c)
    ps = _limit(c)
    return [[[ps[v] for v in row] for row in grid] for grid in grids]


def form_to_brep(cage, *, converter, tolerance=1e-6):
    c = validate(cage)
    _check_surface_intersections(c)
    _fail(all(len(u) == 2 for u in _edges(c["faces"]).values()), "conversion: open form cannot become a solid")
    _positive(tolerance, "tolerance")
    return _call("conversion", converter, limit_grids(c, level=4), closed=True, tolerance=tolerance)


def _call(label, function, *args, **kwargs):
    _fail(callable(function), f"{label}: callable required")
    try:
        return function(*args, **kwargs)
    except TSplineError:
        raise
    except Exception as exc:
        raise TSplineError(f"{label}: {exc}") from exc


def _check_cage_intersections(c):
    vertices, faces = c["vertices"], c["faces"]
    for fi, face in enumerate(faces):
        for a, b in zip(face, face[1:]+face[:1]):
            p, direction = vertices[a], _sub(vertices[b], vertices[a])
            for oi, other in enumerate(faces):
                if oi == fi:
                    continue
                for j in range(1, len(other)-1):
                    triangle = (other[0], other[j], other[j+1])
                    if a in triangle or b in triangle:
                        continue
                    origin, q, r = [vertices[k] for k in triangle]
                    e1, e2 = _sub(q, origin), _sub(r, origin)
                    h = _cross(direction, e2)
                    determinant = _dot(e1, h)
                    if abs(determinant) < 1e-12:
                        continue
                    s = _sub(p, origin)
                    u = _dot(s, h)/determinant
                    cross = _cross(s, e1)
                    v = _dot(direction, cross)/determinant
                    t = _dot(e2, cross)/determinant
                    _fail(not (1e-9 < t < 1-1e-9 and u > 1e-9 and v > 1e-9 and u+v < 1-1e-9),
                          "form: self-intersecting surface")


def _mesh_intersection(mesh):
    if not mesh["indices"]:
        return None
    ps = [mesh["positions"][i:i+3] for i in range(0, len(mesh["positions"]), 3)]
    triangles = [tuple(mesh["indices"][i:i+3]) for i in range(0, len(mesh["indices"]), 3)]
    boxes = [(tuple(min(ps[v][k] for v in tri) for k in range(3)),
              tuple(max(ps[v][k] for v in tri) for k in range(3))) for tri in triangles]
    eps = 1e-10 * max(1., max(max(p[k] for p in ps)-min(p[k] for p in ps) for k in range(3)))

    def overlap(a, b):
        return all(a[0][k] <= b[1][k]+eps and b[0][k] <= a[1][k]+eps for k in range(3))

    def tree(ids):
        box = (tuple(min(boxes[i][0][k] for i in ids) for k in range(3)),
               tuple(max(boxes[i][1][k] for i in ids) for k in range(3)))
        if len(ids) <= 8:
            return box, ids, None
        axis = max(range(3), key=lambda k: box[1][k]-box[0][k])
        ids.sort(key=lambda i: boxes[i][0][axis]+boxes[i][1][axis])
        mid = len(ids)//2
        return box, None, (tree(ids[:mid]), tree(ids[mid:]))

    def intersects(i, j):
        if set(triangles[i]) & set(triangles[j]) or not overlap(boxes[i], boxes[j]):
            return False
        a, b = [[ps[v] for v in triangles[k]] for k in (i, j)]
        ea = [_sub(a[(k+1)%3], a[k]) for k in range(3)]
        eb = [_sub(b[(k+1)%3], b[k]) for k in range(3)]
        na, nb = _cross(ea[0], ea[1]), _cross(eb[0], eb[1])
        axes = [na, nb] + [_cross(x, y) for x in ea for y in eb]
        # In-plane edge normals are also needed for coplanar triangles.
        axes += [_cross(na, edge) for edge in ea] + [_cross(nb, edge) for edge in eb]
        for axis in axes:
            length = math.sqrt(_dot(axis, axis))
            if length <= 1e-20:
                continue
            pa, pb = [[_dot(p, axis)/length for p in tri] for tri in (a, b)]
            if max(pa) < min(pb)-eps or max(pb) < min(pa)-eps:
                return False
        return True

    def pairs(a, b, same=False):
        if not overlap(a[0], b[0]):
            return None
        if a[1] is not None and b[1] is not None:
            for i in a[1]:
                for j in b[1]:
                    if (not same or i < j) and intersects(i, j):
                        return i, j
            return None
        if same:
            left, right = a[2]
            return pairs(left, left, True) or pairs(left, right) or pairs(right, right, True)
        if a[2] is not None:
            return pairs(a[2][0], b) or pairs(a[2][1], b)
        return pairs(a, b[2][0]) or pairs(a, b[2][1])

    root = tree(list(range(len(triangles))))
    return pairs(root, root, True)


def _check_surface_intersections(c):
    _check_cage_intersections(c)
    level = 4 if all(len(f) == 4 for f in c["faces"]) else 5
    _fail(_mesh_intersection(display_mesh(c, level=level)) is None, "form: self-intersecting surface")


def form_finish(cage):
    c = validate(cage)
    _check_surface_intersections(c)
    c["finished"] = True
    return c


def form_edit(cage):
    c = validate(cage)
    c["finished"] = False
    return c


def element_ids(c):
    """Topology-qualified IDs survive coordinate edits and reject stale topology."""
    version = hashlib.sha256(json.dumps(c["faces"]).encode()).hexdigest()[:16]
    return {
        "vertex": {f"v{version}:{i}": i for i in range(len(c["vertices"]))},
        "surface": {f"s{version}:{i}": i for i in range(len(c["vertices"]))},
        "face": {f"F{version}:{i}": i for i in range(len(c["faces"]))},
        "edge": {f"E{version}:{i}": list(e) for i, e in enumerate(sorted(_edges(c["faces"])))},
    }


def _ids(c, ids, kind="vertex", minimum=1):
    n = len(c["vertices"] if kind == "vertex" else c["faces"])
    _fail(isinstance(ids, (list, tuple)) and len(ids) >= minimum, f"{kind} selection: requires at least {minimum}")
    named = element_ids(c)[kind]
    named.update({f"{'v' if kind == 'vertex' else 'F'}{i}": i for i in range(n)})
    if kind == "face":
        z = max(p[2] for p in c["vertices"])
        tops = [i for i, f in enumerate(c["faces"]) if all(abs(c["vertices"][v][2]-z) < 1e-9 for v in f)]
        if len(tops) == 1:
            named["F_TOP"] = tops[0]
    ids = [named.get(i, -1) if isinstance(i, str) else i for i in ids]
    _fail(all(type(i) is int and 0 <= i < n for i in ids), f"{kind} selection: index out of range")
    _fail(len(set(ids)) == len(ids), f"{kind} selection: duplicate indices")
    return list(ids)


def _selected(c, p):
    ids = set(_ids(c, p["vertex_ids"]) if p.get("vertex_ids") else [])
    for fi in p.get("face_ids", []):
        fi = _ids(c, [fi], "face")[0]
        ids.update(c["faces"][fi])
    for edge in p.get("edges", []):
        ids.update(_edge(c, edge))
    return _ids(c, sorted(ids))


def _edge(c, edge):
    if isinstance(edge, str):
        named = element_ids(c)["edge"]
        named.update({f"E{i}": list(e) for i, e in enumerate(sorted(_edges(c["faces"])))})
        edge = named.get(edge)
    _fail(isinstance(edge, (list, tuple)) and len(edge) == 2 and all(type(i) is int for i in edge) and tuple(sorted(edge)) in _edges(c["faces"]), "edge: not found")
    return tuple(sorted(edge))


def _move(c, updates):
    updates = {i: _vec(p) for i, p in updates.items()}
    for i, p in updates.items():
        _fail(i not in c["frozen"] or _norm(_sub(p, c["vertices"][i])) <= 1e-12, "frozen vertex cannot move")
    for i, p in updates.items():
        c["vertices"][i] = _vec(p)


def _boundary_loop(c, vertex):
    boundary = {}
    for e, uses in _edges(c["faces"]).items():
        if len(uses) == 1:
            _, a, b = uses[0]
            boundary[a] = b
    _fail(vertex in boundary, "boundary: vertex is not on a hole")
    loop, v = [], vertex
    while v not in loop:
        loop.append(v)
        _fail(v in boundary, "boundary: broken chain")
        v = boundary[v]
    _fail(v == vertex, "boundary: broken loop")
    return loop


def _boundary_chain(c, chain):
    ids = _ids(c, chain, minimum=2)
    edges = _edges(c["faces"])
    _fail(all(tuple(sorted((a, b))) in edges and len(edges[tuple(sorted((a, b)))]) == 1 for a, b in zip(ids, ids[1:])), "boundary: expected consecutive boundary chain")
    return ids


def _resample(points, count):
    pts = _path(points)
    lengths = [0.]
    for a, b in zip(pts, pts[1:]):
        lengths.append(lengths[-1]+_norm(_sub(a, b)))
    result = []
    for i in range(count):
        d = lengths[-1]*i/(count-1)
        j = next((j for j in range(len(pts)-1) if lengths[j+1] >= d), len(pts)-2)
        result.append(_lerp(pts[j], pts[j+1], (d-lengths[j])/(lengths[j+1]-lengths[j])))
    return result


def _ring_edges(c, edge):
    """Propagate opposite edges of incident quads, including both directions."""
    first = _edge(c, edge)
    found, pending = {first}, [first]
    while pending:
        e = pending.pop()
        for fi, _, _ in _edges(c["faces"])[e]:
            f = c["faces"][fi]
            _fail(len(f) == 4, "edge loop: requires quads")
            j = next(j for j in range(4) if tuple(sorted((f[j], f[(j+1)%4]))) == e)
            opposite = tuple(sorted((f[(j+2)%4], f[(j+3)%4])))
            if opposite not in found:
                found.add(opposite)
                pending.append(opposite)
    return sorted(found)


def _edge_loop(c, edge):
    first = _edge(c, edge)
    edges, _, neighbours, incident = _topology(c)
    found, pending = {first}, [first]
    while pending:
        a, b = pending.pop()
        for v, previous in ((a, b), (b, a)):
            adjacent_faces = {u[0] for u in edges[tuple(sorted((v, previous)))]}
            candidates = [tuple(sorted((v, w))) for w in sorted(neighbours[v]) if w != previous and not adjacent_faces & {u[0] for u in edges[tuple(sorted((v, w)))]}]
            if len(candidates) == 1 and candidates[0] not in found:
                found.add(candidates[0])
                pending.append(candidates[0])
    return sorted(found)


def _insert_edges(c, edge, t):
    _fail(isinstance(t, (int, float)) and math.isfinite(t) and 0 < t < 1, "t: must be in (0,1)")
    ring = _ring_edges(c, edge)
    splits = {}
    for a, b in ring:
        splits[a, b] = len(c["vertices"])
        c["vertices"].append(_lerp(c["vertices"][a], c["vertices"][b], t))
    faces = []
    for f in c["faces"]:
        hits = [j for j in range(len(f)) if tuple(sorted((f[j], f[(j+1)%len(f)]))) in splits]
        if not hits:
            faces.append(f)
            continue
        _fail(len(hits) == 2 and len(f) == 4, "edge loop: requires opposite edges")
        j = hits[0]
        a, b, d, e = [f[(j+k)%4] for k in range(4)]
        m, n = splits[tuple(sorted((a, b)))], splits[tuple(sorted((d, e)))]
        faces.extend([[a, m, n, e], [m, b, d, n]])
    c["faces"] = faces
    c["creases"] = [s for a, b in c["creases"] for s in ([[a, splits[a, b]], [b, splits[a, b]]] if (a, b) in splits else [[a, b]])]
    return c


def _merge_forms(c, other):
    b = validate(other)
    _fail(not b["finished"], "finish form: reopen with Edit Form")
    offset = len(c["vertices"])
    c["vertices"] += b["vertices"]
    c["faces"] += [[v+offset for v in f] for f in b["faces"]]
    c["creases"] += [[v+offset for v in e] for e in b["creases"]]
    c["frozen"] += [v+offset for v in b["frozen"]]
    return offset


def _weld(c, groups):
    remap = {}
    updates = {}
    for group in groups:
        p = _avg([c["vertices"][i] for i in group])
        for i in group:
            updates[i] = p
            remap[i] = min(group)
    _move(c, updates)
    faces = []
    for f in c["faces"]:
        f = [remap.get(v, v) for v in f]
        f = [v for j, v in enumerate(f) if v != f[j-1]]
        _fail(len(f) >= 3 and len(set(f)) == len(f), "weld: would break manifoldness")
        faces.append(f)
    c["faces"] = faces
    c["creases"] = [sorted((remap.get(a, a), remap.get(b, b))) for a, b in c["creases"] if remap.get(a, a) != remap.get(b, b)]
    c["frozen"] = [remap.get(i, i) for i in c["frozen"]]
    try:
        return _compact(c)
    except TSplineError as exc:
        raise TSplineError(f"weld: would break manifoldness: {exc}") from exc


def _fit_selected(c, ids, target, iterations=100):
    for _ in range(iterations):
        current = limit_positions(c, 1)
        if max(_norm(_sub(q, current[i])) for i, q in zip(ids, target)) <= 1e-9:
            return
        _move(c, {i: _add(c["vertices"][i], _sub(q, current[i])) for i, q in zip(ids, target)})
    current = limit_positions(c, 1)
    _fail(max(_norm(_sub(q, current[i])) for i, q in zip(ids, target)) <= 1e-6,
          "surface fit: constraints did not converge")


def form_modify(cage, command, *, other=None, edge_sampler=None, projector=None, report=None, **params):
    """Apply a command atomically. B-rep access is injected, never imported.

    match: edge_sampler(body_id, edge_id, count) -> points.
    pull: projector(body_id, points) -> points.
    interpolate writes ``residual`` to an optional report dictionary on success.
    """
    c = validate(cage)
    _fail(not c["finished"], "finish form: reopen with Edit Form")
    _fail(report is None or isinstance(report, dict), "report: expected dictionary")
    p, vs = params, c["vertices"]
    if command in ("insert_edge", "insert_point") and "mode" in p:
        _fail(p["mode"] in ("exact", "simple"), "insert: mode must be exact or simple")
        if p["mode"] == "exact":
            edge = _edge(c, p.get("edge"))
            _fail(p.get("t", .5) == .5, "exact insert: midpoint required")
            if command == "insert_point":
                opposite = _edge(c, p.get("opposite_edge"))
                _fail(any(len(f) == 4 and set(edge) | set(opposite) == set(f) and not set(edge) & set(opposite)
                          for f in c["faces"]), "exact insert: opposite edges required")
            _fail(not c["frozen"], "frozen vertex cannot move")
            return validate(_step(c)[0])
    if command == "edit_form":
        ids = _selected(c, p)
        tr, pivot = _vec(p.get("translate", [0, 0, 0])), _vec(p.get("pivot", [0, 0, 0]))
        scale = p.get("scale", 1)
        if isinstance(scale, (int, float)):
            scale = [scale]*3
        scale = _vec(scale)
        _fail(all(s > 0 for s in scale), "scale: must be positive")
        angle = p.get("rotate_deg", 0)
        _fail(isinstance(angle, (int, float)) and math.isfinite(angle), "rotate_deg: must be finite")
        axis = _unit(p.get("axis_dir", [0, 0, 1]))
        _move(c, {i: _add(tr, _add(pivot, _rotate([x*s for x, s in zip(_sub(vs[i], pivot), scale)], axis, math.radians(angle)))) for i in ids})
    elif command in ("freeze", "unfreeze"):
        ids = set(_selected(c, p))
        c["frozen"] = sorted(set(c["frozen"]) | ids if command == "freeze" else set(c["frozen"])-ids)
    elif command in ("crease", "uncrease"):
        if "weight" in p:
            weight = p["weight"]
            _fail(type(weight) in (int, float) and math.isfinite(weight) and 0 <= weight <= 1,
                  "weight: must be in [0,1]")
            _fail(weight == (1 if command == "crease" else 0), "weight: must match binary crease operation")
        _fail(bool(p.get("edges")), "edges: selection required")
        edges = {_edge(c, e) for e in p["edges"]}
        current = {tuple(e) for e in c["creases"]}
        c["creases"] = [list(e) for e in sorted(current | edges if command == "crease" else current-edges)]
    elif command == "insert_point":
        a, b = _edge(c, p.get("edge"))
        t = p.get("t", .5)
        _fail(isinstance(t, (int, float)) and 0 < t < 1, "t: must be in (0,1)")
        m = len(vs)
        vs.append(_lerp(vs[a], vs[b], t))
        for f in c["faces"]:
            for j in range(len(f)):
                if {f[j], f[(j+1)%len(f)]} == {a, b}:
                    f.insert(j+1, m)
                    break
        c["creases"] = [e for e in c["creases"] if e != [a, b]]+([[a, m], [b, m]] if [a, b] in c["creases"] else [])
    elif command == "insert_edge":
        c = _insert_edges(c, p.get("edge"), p.get("t", .5))
    elif command == "subdivide":
        ids = set(_ids(c, p.get("face_ids"), "face"))
        selected_edges = {tuple(sorted((a, b))) for fi in ids for a, b in zip(c["faces"][fi], c["faces"][fi][1:]+c["faces"][fi][:1])}
        mids = {}
        for a, b in sorted(selected_edges):
            mids[a, b] = len(vs)
            vs.append(_avg([vs[a], vs[b]]))
        faces = []
        for fi, f in enumerate(c["faces"]):
            if fi in ids:
                center = len(vs)
                vs.append(_avg([vs[i] for i in f]))
                faces.extend([a, mids[tuple(sorted((a, f[(j+1)%len(f)])))], center, mids[tuple(sorted((f[j-1], a)))]] for j, a in enumerate(f))
            else:
                expanded = []
                for j, a in enumerate(f):
                    expanded.append(a)
                    e = tuple(sorted((a, f[(j+1)%len(f)])))
                    if e in mids:
                        expanded.append(mids[e])
                faces.append(expanded)
        c["faces"] = faces
        c["creases"] = [s for a, b in c["creases"] for s in ([[a, mids[a, b]], [b, mids[a, b]]] if (a, b) in mids else [[a, b]])]
    elif command == "bevel_edge":
        _fail(p.get("edge_count", 2) == 2, "bevel: edge_count must be 2")
        if "position" in p:
            _fail(isinstance(p["position"], (int, float)) and math.isfinite(p["position"]), "bevel position: must be finite")
        width = p.get("width", .1)
        if "position" in p:
            width = p["position"]
        _fail(isinstance(width, (int, float)) and 0 < width < .5, "width: must be in (0,0.5)")
        _fail(bool(p.get("edges")), "edges: selection required")
        for edge in p["edges"]:
            e = _edge(c, edge)
            uses = _edges(c["faces"])[e]
            _fail(len(uses) == 2 and all(len(c["faces"][u[0]]) == 4 for u in uses), "bevel: requires interior quad edge")
            _fail(not any(v in c["frozen"] for v in e), "frozen vertex cannot move")
            # Duplicate endpoints on each side, then close the end wedges.
            pairs = []
            edge_splits = {}
            for fi, a, b in uses:
                f = c["faces"][fi]
                j = f.index(a)
                aa, bb = len(c["vertices"]), len(c["vertices"])+1
                c["vertices"].extend([_lerp(c["vertices"][a], c["vertices"][f[j-1]], width), _lerp(c["vertices"][b], c["vertices"][f[(j+2)%4]], width)])
                edge_splits[tuple(sorted((a, f[j-1])))] = aa
                edge_splits[tuple(sorted((b, f[(j+2)%4])))] = bb
                c["faces"][fi] = [aa if v == a else bb if v == b else v for v in f]
                pairs.append((a, b, aa, bb))
            for fi, f in enumerate(c["faces"]):
                if fi in {u[0] for u in uses}:
                    continue
                expanded = []
                for j, v in enumerate(f):
                    expanded.append(v)
                    key = tuple(sorted((v, f[(j+1)%len(f)])))
                    if key in edge_splits:
                        expanded.append(edge_splits[key])
                c["faces"][fi] = expanded
            a, b, aa, bb = pairs[0]
            _, _, ba, ab = pairs[1]
            c["faces"].extend([[aa, ab, ba, bb], [a, ab, aa], [b, bb, ba]])
            c["creases"] = [e2 for e2 in c["creases"] if tuple(e2) != e]
    elif command in ("bridge", "merge_edge"):
        key_a, key_b = ("loop_a", "loop_b") if command == "bridge" else ("chain_a", "chain_b")
        a = _boundary_chain(c, p.get(key_a))
        if other is not None:
            b = _boundary_chain(validate(other), p.get(key_b))
            offset = _merge_forms(c, other)
            b = [i+offset for i in b]
        else:
            b = _boundary_chain(c, p.get(key_b))
        _fail(len(a) == len(b), "boundary: chain lengths must match")
        _fail(not set(a) & set(b), "boundary: chains must be disjoint")
        if command == "merge_edge":
            _move(c, {i: c["vertices"][j][:] for i, j in zip(a, b)})
            c = _weld(c, [[i, j] for i, j in zip(a, b)])
        else:
            n = _integer(p.get("segments", 1), 1, 32, "segments")
            edges = _edges(c["faces"])
            # a follows its existing face, b must run in the opposite direction.
            _fail(edges[tuple(sorted(a[:2]))][0][1:] == tuple(a[:2]) and edges[tuple(sorted(b[:2]))][0][1:] == tuple(b[:2][::-1]), "bridge: incompatible chain orientation")
            closed = tuple(sorted((a[-1], a[0]))) in edges and tuple(sorted((b[-1], b[0]))) in edges
            rows = [a]
            for j in range(1, n):
                row = []
                for x, y in zip(a, b):
                    row.append(len(c["vertices"]))
                    c["vertices"].append(_lerp(c["vertices"][x], c["vertices"][y], j/n))
                rows.append(row)
            rows.append(b)
            for x, y in zip(rows, rows[1:]):
                for j in range(len(a) if closed else len(a)-1):
                    k = (j+1)%len(a)
                    c["faces"].append([x[k], x[j], y[j], y[k]])
    elif command == "cylindrify":
        ids = _selected(c, p) if "face_ids" in p else _ids(c, p.get("vertex_ids"), minimum=3)
        o, axis = _vec(p.get("axis_origin", [0, 0, 0])), _unit(p.get("axis_dir", [0, 0, 1]))
        radial = {i: _sub(_sub(vs[i], o), _mul(axis, _dot(_sub(vs[i], o), axis))) for i in ids}
        _fail(all(_norm(r) > 1e-12 for r in radial.values()), "cylindrify: vertex lies on axis")
        radius = p.get("radius", "auto")
        r = sum(_norm(v) for v in radial.values())/len(ids) if radius == "auto" else _positive(radius, "radius")
        _move(c, {i: _add(_sub(vs[i], radial[i]), _mul(_unit(radial[i]), r)) for i in ids})
    elif command == "edit_by_curve":
        ids = _ids(c, p.get("vertex_ids"), minimum=2)
        falloff = p.get("falloff", 0)
        _fail(isinstance(falloff, (int, float)) and 0 <= falloff <= 1, "falloff: must be in [0,1]")
        targets = _resample(p.get("curve", []), len(ids))
        delta = {i: _sub(q, vs[i]) for i, q in zip(ids, targets)}
        neighbours = _topology(c)[2]
        updates = dict(zip(ids, targets))
        for j in sorted(set().union(*(neighbours[i] for i in ids))-set(ids)):
            updates[j] = _add(vs[j], _mul(_avg([delta[i] for i in ids if j in neighbours[i]]), falloff))
        fixed = _ids(c, p["fixed_vertex_ids"]) if p.get("fixed_vertex_ids") else []
        _fail(all(i not in updates or _norm(_sub(updates[i], vs[i])) <= 1e-9 for i in fixed),
              "edit_by_curve: fixed boundary conflicts with curve")
        _move(c, updates)
    elif command == "erase_fill":
        _fail(p.get("mode", "fill_star") == "fill_star", "erase_fill: mode must be fill_star")
        ids = set(_ids(c, p.get("face_ids"), "face"))
        fs = [f for i, f in enumerate(c["faces"]) if i in ids]
        es = _edges(fs)
        verts = {v for f in fs for v in f}
        _fail(len(verts)-len(es)+len(fs) == 1, "erase_fill: selected union must be a disk")
        boundary = {u[0][1]: u[0][2] for u in es.values() if len(u) == 1}
        _fail(bool(boundary), "erase_fill: selected union must be a disk")
        loop, v = [], min(boundary)
        while v not in loop and v in boundary:
            loop.append(v)
            v = boundary[v]
        _fail(v == loop[0] and len(loop) == len(boundary), "erase_fill: selected union must be a disk")
        _fail(not (verts-set(loop)) & set(c["frozen"]), "frozen vertex cannot move")
        c["faces"] = [f for i, f in enumerate(c["faces"]) if i not in ids]+[loop]
    elif command == "fill_hole":
        mode = p.get("mode", "single")
        _fail(mode in ("single", "quad_fan", "fill_star"), "fill_hole: mode must be single or quad_fan")
        vertex = _edge(c, p["boundary_edge"])[0] if "boundary_edge" in p else p.get("boundary_vertex")
        loop = _boundary_loop(c, vertex)
        loop.reverse()
        if mode in ("single", "fill_star"):
            c["faces"].append(loop)
        else:
            _fail(len(loop) % 2 == 0 and len(loop) >= 4, "fill_hole: quad_fan needs even boundary")
            center = len(vs)
            vs.append(_avg([vs[i] for i in loop]))
            c["faces"] += [[center, loop[i], loop[(i+1)%len(loop)], loop[(i+2)%len(loop)]] for i in range(0, len(loop), 2)]
    elif command == "flatten":
        ids = _ids(c, p.get("vertex_ids"), minimum=3)
        plane = p.get("plane")
        if plane is None:
            # Jacobi eigensolve of the symmetric covariance (no numpy dependency).
            o = _avg([vs[i] for i in ids])
            a = [[sum((vs[i][j]-o[j])*(vs[i][k]-o[k]) for i in ids) for k in range(3)] for j in range(3)]
            eigen = [[float(j == k) for k in range(3)] for j in range(3)]
            for _ in range(24):
                j, k = max(((0, 1), (0, 2), (1, 2)), key=lambda pair: abs(a[pair[0]][pair[1]]))
                if abs(a[j][k]) < 1e-14:
                    break
                angle = .5*math.atan2(2*a[j][k], a[k][k]-a[j][j])
                cs, sn = math.cos(angle), math.sin(angle)
                for row in a:
                    row[j], row[k] = cs*row[j]-sn*row[k], sn*row[j]+cs*row[k]
                for m in range(3):
                    a[j][m], a[k][m] = cs*a[j][m]-sn*a[k][m], sn*a[j][m]+cs*a[k][m]
                for row in eigen:
                    row[j], row[k] = cs*row[j]-sn*row[k], sn*row[j]+cs*row[k]
            k = min(range(3), key=lambda j: a[j][j])
            normal = _unit([row[k] for row in eigen])
        else:
            o, normal = _vec(plane["origin"]), _unit(plane["normal"])
        _move(c, {i: _sub(vs[i], _mul(normal, _dot(_sub(vs[i], o), normal))) for i in ids})
    elif command == "interpolate":
        if "curve" in p:
            _path(p["curve"])
            raise TSplineError("interpolate: curve guides are not supported")
        iterations = _integer(p.get("iterations", 5), 1, 100, "iterations")
        mode = p.get("mode", "surface_to_control")
        _fail(mode in ("control_to_surface", "surface_to_control"), "interpolate: unknown mode")
        ids = _ids(c, p["vertex_ids"]) if "vertex_ids" in p else list(range(len(vs)))
        if "surface_point_ids" in p:
            surface = element_ids(c)["surface"]
            _fail(isinstance(p["surface_point_ids"], list) and bool(p["surface_point_ids"]) and
                  all(isinstance(i, str) and i in surface for i in p["surface_point_ids"]),
                  "interpolate: missing surface point id")
            ids = [surface[i] for i in p["surface_point_ids"]]
        target = copy.deepcopy(vs)
        if mode == "control_to_surface":
            limit = limit_positions(c, 1)
            _move(c, {i: limit[i] for i in ids})
            return _compact(c)
        for _ in range(iterations):
            limit = limit_positions(c, 1)
            _move(c, {i: _add(vs[i], _sub(target[i], limit[i])) for i in ids})
        c["interpolation_residual"] = max(_norm(_sub(a, b)) for a, b in zip(target, limit_positions(c, 1)))
    elif command == "match":
        _fail(type(p.get("associative", False)) is bool, "match: associative must be boolean")
        ids = _boundary_chain(c, p.get("vertex_ids"))
        _fail(callable(edge_sampler), "match: edge sampler required")
        points = p["target_points"] if p.get("associative") is False and "target_points" in p else _call(
            "match", edge_sampler, p.get("body_id"), p.get("edge_id"), len(ids))
        _fail(isinstance(points, (list, tuple)) and len(points) == len(ids), "match: sampler count mismatch")
        _move(c, dict(zip(ids, points)))
    elif command == "pull":
        if "direction" in p:
            _unit(p["direction"])
            raise TSplineError("pull: directional projection is not supported")
        ids = _ids(c, p.get("vertex_ids"))
        _fail(callable(projector), "pull: surface projector required")
        pull_type = p.get("pull_type", "control_points")
        _fail(pull_type in ("control_points", "surface_points"), "pull: unknown pull_type")
        source = limit_positions(c, 1) if pull_type == "surface_points" else vs
        points = _call("pull", projector, p.get("body_id"), [source[i] for i in ids])
        _fail(isinstance(points, (list, tuple)) and len(points) == len(ids), "pull: projector count mismatch")
        if pull_type == "surface_points":
            _fit_selected(c, ids, points)
        else:
            _move(c, dict(zip(ids, points)))
    elif command == "slide_edge":
        t = p.get("t", 0)
        _fail(isinstance(t, (int, float)) and -1 < t < 1, "t: must be in (-1,1)")
        loop = _edge_loop(c, p.get("edge"))
        selected = {v for e in loop for v in e}
        neighbours = _topology(c)[2]
        updates = {}
        for i in sorted(selected):
            adjacent = sorted(neighbours[i]-selected)
            _fail(bool(adjacent), "slide_edge: no ring neighbours")
            updates[i] = _lerp(vs[i], vs[adjacent[0 if t < 0 else -1]], abs(t))
        _move(c, updates)
    elif command == "smooth":
        ids = _ids(c, p.get("vertex_ids"))
        iterations = _integer(p.get("iterations", 1), 1, 100, "iterations")
        factor = p.get("smoothing_rate", p.get("factor", .5))
        _fail(isinstance(factor, (int, float)) and 0 < factor <= 1, "factor: must be in (0,1]")
        neighbours = _topology(c)[2]
        for _ in range(iterations):
            _move(c, {i: _lerp(vs[i], _avg([vs[j] for j in sorted(neighbours[i])]), factor) for i in ids})
    elif command == "straighten":
        ids = _ids(c, p.get("vertex_ids"), minimum=3)
        o, d = vs[ids[0]], _unit(_sub(vs[ids[-1]], vs[ids[0]]))
        _move(c, {i: _add(o, _mul(d, _dot(_sub(vs[i], o), d))) for i in ids})
    elif command == "thicken":
        _fail(type(p.get("preserve_boundary", False)) is bool, "thicken: preserve_boundary must be boolean")
        thickness = p.get("thickness", 0)
        _fail(isinstance(thickness, (int, float)) and math.isfinite(thickness) and thickness != 0, "thickness: must be finite and nonzero")
        edges = _edges(c["faces"])
        _fail(any(len(u) == 1 for u in edges.values()), "thicken: requires an open form")
        normals = [[0., 0., 0.] for _ in vs]
        for f in c["faces"]:
            normal = _cross(_sub(vs[f[1]], vs[f[0]]), _sub(vs[f[2]], vs[f[0]]))
            for i in f:
                normals[i] = _add(normals[i], normal)
        _fail(not c["frozen"], "frozen vertex cannot move")
        n = len(vs)
        vs.extend([_add(vs[i], _mul(_unit(normals[i]), thickness)) for i in range(n)])
        original = c["faces"]
        c["faces"] = [f[::-1] for f in original]+[[i+n for i in f] for f in original]
        c["faces"] += [[a, b, b+n, a+n] for uses in edges.values() if len(uses) == 1 for _, a, b in uses]
        c["creases"] += [[a+n, b+n] for a, b in c["creases"]]
        if p.get("preserve_boundary", False):
            boundary = [e for e, uses in edges.items() if len(uses) == 1]
            c["creases"] += [list(e) for e in boundary]+[[a+n, b+n] for a, b in boundary]
            neighbours = {}
            for a, b in boundary:
                neighbours.setdefault(a, []).append(b)
                neighbours.setdefault(b, []).append(a)
            c["creases"] += [[v, v+n] for v, adjacent in neighbours.items()
                             if len(adjacent) == 2 and _norm(_cross(_sub(vs[adjacent[0]], vs[v]),
                                                                  _sub(vs[adjacent[1]], vs[v]))) > 1e-12]
        if thickness < 0:
            c["faces"] = [f[::-1] for f in c["faces"]]
    elif command == "unweld":
        _fail(bool(p.get("edges")), "edges: selection required")
        edges = {_edge(c, e) for e in p["edges"]}
        topology = _edges(c["faces"])
        _fail(all(len(topology[e]) == 2 for e in edges), "unweld: requires interior edges")
        degree = {}
        for a, b in edges:
            degree[a], degree[b] = degree.get(a, 0)+1, degree.get(b, 0)+1
        _fail(all(d <= 2 for d in degree.values()), "unweld: edges must form a chain")
        reached, pending = set(), [min(degree)]
        while pending:
            v = pending.pop()
            if v not in reached:
                reached.add(v)
                pending += [b if a == v else a for a, b in edges if v in (a, b)]
        _fail(reached == set(degree), "unweld: edges must form a connected chain")
        boundary_vertices = {v for e, uses in topology.items() if len(uses) == 1 for v in e}
        _fail(all(d == 2 or v in boundary_vertices for v, d in degree.items()), "unweld: open cut must end on boundary")
        source = list(range(len(vs)))
        original_creases = {tuple(e) for e in c["creases"]}
        # Cutting an edge chain separates face fans at each chain vertex.
        for v in sorted(degree):
            incident = {i for i, f in enumerate(c["faces"]) if v in f}
            components = []
            while incident:
                component, pending = set(), [min(incident)]
                while pending:
                    fi = pending.pop()
                    if fi not in incident:
                        continue
                    incident.remove(fi)
                    component.add(fi)
                    for e, uses in topology.items():
                        if v in e and e not in edges and any(u[0] == fi for u in uses):
                            pending += [u[0] for u in uses if u[0] in incident]
                components.append(component)
            _fail(len(components) > 1 or degree[v] == 1, "unweld: invalid cut")
            for component in components[1:]:
                new = len(vs)
                vs.append(vs[v][:])
                source.append(v)
                if v in c["frozen"]:
                    c["frozen"].append(new)
                for fi in component:
                    c["faces"][fi] = [new if i == v else i for i in c["faces"][fi]]
        c["creases"] = [list(e) for e in _edges(c["faces"]) if tuple(sorted((source[e[0]], source[e[1]]))) in original_creases]
    elif command == "weld":
        tolerance = _positive(p.get("tolerance", 1e-6), "tolerance")
        if p.get("selection_mode") == "window":
            _fail(p.get("weld_mode") in ("average", "first"), "weld: unknown weld mode")
            window = p.get("window", {})
            lo, hi = _vec(window.get("min")), _vec(window.get("max"))
            _fail(all(a <= b for a, b in zip(lo, hi)), "weld: invalid window")
            ids = [i for i, v in enumerate(vs) if all(a <= x <= b for a, x, b in zip(lo, v, hi))]
            groups = []
            for i in ids:
                group = next((g for g in groups if all(_norm(_sub(vs[i], vs[j])) <= tolerance for j in g)), None)
                if group is None:
                    groups.append([i])
                else:
                    group.append(i)
            groups = [g for g in groups if len(g) > 1]
            _fail(bool(groups), "weld: no vertices within tolerance")
            if p["weld_mode"] == "first":
                _move(c, {i: vs[g[0]][:] for g in groups for i in g})
            return _weld(c, groups)
        ids = _ids(c, p.get("vertex_ids"), minimum=2)
        _fail(max(_norm(_sub(vs[a], vs[b])) for a in ids for b in ids) <= tolerance, "weld: vertices exceed tolerance")
        c = _weld(c, [ids])
    else:
        raise TSplineError(f"modify: unknown command {command}")
    residual = c.pop("interpolation_residual", None)
    result = _compact(c)
    if command == "bevel_edge":
        _check_surface_intersections(result)
    if residual is not None and report is not None:
        report["residual"] = residual
    return result
