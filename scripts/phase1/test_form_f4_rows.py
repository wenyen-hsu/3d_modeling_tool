"""Literal F4 row recipes over isolated HTTP, including native save bytes."""
from __future__ import annotations

import hashlib
import json
import math
import os
import selectors
import subprocess
import sys
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

import pytest

from scripts.phase4 import tspline
from scripts.phase0 import safe
from scripts.phase1.smoke_form_f4_fixtures import LIMIT_CROSSING_VERTICES, trimmed_solid, trim_boundary_errors

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def http(tmp_path_factory):
    home = tmp_path_factory.mktemp("form-http-home")
    env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / "config"))
    script = (
        "import sys; sys.path.insert(0, 'scripts/phase1'); import viewer; "
        "viewer.SESSION.reset(); "
        "server=viewer.ThreadingHTTPServer(('127.0.0.1',0),viewer.Handler); "
        "print(server.server_address[1],flush=True); server.serve_forever()"
    )
    with (home / "server.log").open("w+") as errors:
        process = subprocess.Popen([sys.executable, "-u", "-c", script], cwd=ROOT,
                                   env=env, stdout=subprocess.PIPE, stderr=errors, text=True)
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                assert selector.select(45), "form HTTP server did not start"
            line = process.stdout.readline().strip()
            assert line.isdigit(), f"server failed to start; see {home / 'server.log'}"
            base = f"http://127.0.0.1:{line}"

            def request(path, data=None, *, raw_response=False):
                raw = data if isinstance(data, bytes) else None if data is None else json.dumps(data).encode()
                req = urllib.request.Request(base + path, data=raw,
                                             headers={"Content-Type": "application/octet-stream" if isinstance(data, bytes)
                                                      else "application/json"})
                try:
                    with urllib.request.urlopen(req, timeout=120) as response:
                        body = response.read()
                        return response.status, body if raw_response else json.loads(body)
                except urllib.error.HTTPError as exc:
                    return exc.code, json.load(exc)

            yield request
        finally:
            process.terminate()
            process.wait(timeout=15)
            process.stdout.close()


@pytest.fixture
def api(http):
    assert http("/api/session/reset", {})[0] == 200
    return http


def apply(api, op, params=None):
    status, payload = api("/api/form", {"action": "apply", "op": op, "params": params or {}})
    assert status == 200 and payload["ok"], payload.get("error")
    return payload


def active(payload):
    return next(f for f in payload["forms"] if f["id"] == payload["active_form_id"])


def create(api, op, **params):
    return active(apply(api, op, params))


def modify(api, form, command, **params):
    return active(apply(api, "form_modify", {"form_id": form["id"], "command": command, **params}))


def assert_rejected(api, op=None, params=None, *, error, request=None):
    status, before_bytes = api("/api/document/save", {}, raw_response=True)
    assert status == 200
    before = json.loads(before_bytes)
    before_sha = hashlib.sha256(before_bytes).hexdigest()
    session = api("/api/session")[1]
    status, payload = api("/api/form", request or {
        "action": "apply", "op": op, "params": params or {},
    })
    assert status == 400, payload
    assert payload["ok"] is False and payload["error"] == error, payload
    assert api("/api/session")[1] == session
    status, after_bytes = api("/api/document/save", {}, raw_response=True)
    assert status == 200
    assert after_bytes == before_bytes
    assert hashlib.sha256(after_bytes).hexdigest() == before_sha
    assert json.loads(after_bytes)["integrity"]["digest"] == before["integrity"]["digest"]
    assert api("/api/session")[1] == session


def assert_document_rejected(api, document, error):
    status, before = api("/api/document/save", {}, raw_response=True)
    assert status == 200
    session = api("/api/session")[1]
    status, payload = api("/api/document/open", {"document": document})
    assert status == 400 and error in payload["error"], payload
    assert api("/api/session")[1] == session
    status, after = api("/api/document/save", {}, raw_response=True)
    assert status == 200 and after == before
    assert hashlib.sha256(after).digest() == hashlib.sha256(before).digest()
    assert json.loads(after)["integrity"] == json.loads(before)["integrity"]
    assert api("/api/session")[1] == session


def edges(cage):
    result = defaultdict(list)
    for face in cage["faces"]:
        for a, b in zip(face, face[1:] + face[:1]):
            result[tuple(sorted((a, b)))].append((a, b))
    return result


def topology(form, *, closed, loops):
    cage = form["cage"]
    uses = edges(cage)
    boundary = [e for e, u in uses.items() if len(u) == 1]
    assert all(len(u) in (1, 2) for u in uses.values())
    assert all(len(u) == 1 or u[0] == u[1][::-1] for u in uses.values()), "orientable"
    assert form["stats"]["closed"] is closed
    adjacency = defaultdict(set)
    for a, b in boundary:
        adjacency[a].add(b)
        adjacency[b].add(a)
    assert all(len(n) == 2 for n in adjacency.values())
    remaining = set(adjacency)
    components = 0
    while remaining:
        components += 1
        pending = [remaining.pop()]
        while pending:
            for v in adjacency[pending.pop()]:
                if v in remaining:
                    remaining.remove(v)
                    pending.append(v)
    assert components == loops
    if not closed:
        # Open surfaces have no enclosed solid volume; the API uses null, not 0.
        assert form["stats"]["limit_volume"] is None
    return boundary


def points(form):
    ps = form["mesh"]["positions"]
    return [ps[i:i+3] for i in range(0, len(ps), 3)]


def indexed_edges(faces):
    result = defaultdict(list)
    for fi, face in enumerate(faces):
        for a, b in zip(face, face[1:]+face[:1]):
            result[tuple(sorted((a, b)))].append((fi, a, b))
    return result


def evaluated_chain(form, chain):
    cage = form["cage"]
    # Display level 2 retains old vertex indices and appends edge midpoints in
    # face traversal order. Check that the resulting chain is a real mesh edge.
    for _ in range(2):
        mids = {edge: len(cage["vertices"])+i for i, edge in enumerate(edges(cage))}
        chain = [v for a, b in zip(chain, chain[1:])
                 for v in (a, mids[tuple(sorted((a, b)))])] + [chain[-1]]
        cage = tspline.subdivide(cage, 1)
    mesh_edges = indexed_edges([form["mesh"]["indices"][i:i+3]
                                for i in range(0, len(form["mesh"]["indices"]), 3)])
    assert all(tuple(sorted(e)) in mesh_edges for e in zip(chain, chain[1:]))
    return chain, mesh_edges


def assert_line_chain(form, chain, start, end):
    ids, uses = evaluated_chain(form, chain)
    ps = [points(form)[i] for i in ids]
    assert all(len(uses[tuple(sorted(e))]) == 1 for e in zip(ids, ids[1:]))
    assert ps[0] == pytest.approx(start, abs=1e-9)
    assert ps[-1] == pytest.approx(end, abs=1e-9)
    direction = [b-a for a, b in zip(start, end)]
    length = math.dist(start, end)
    for p in ps:
        parameter = sum((p[k]-start[k])*direction[k] for k in range(3))/length**2
        assert -1e-9 <= parameter <= 1+1e-9
        projection = [start[k]+parameter*direction[k] for k in range(3)]
        assert math.dist(p, projection) <= 1e-9
    for a, b in zip(ps, ps[1:]):
        tangent = [y-x for x, y in zip(a, b)]
        assert math.dist(a, b) > 0
        assert sum(x*y for x, y in zip(tangent, direction))/(math.dist(a, b)*length) == pytest.approx(1, abs=1e-9)
    assert sum(math.dist(a, b) for a, b in zip(ps, ps[1:])) == pytest.approx(length, abs=1e-9)
    return set(ids)


def curvature_proxy(form, edge):
    ids, uses = evaluated_chain(form, edge)
    ps = points(form)
    total, length = 0., 0.
    for a, b in zip(ids, ids[1:]):
        incident = uses[tuple(sorted((a, b)))]
        assert len(incident) == 2
        normals = []
        for fi, _, _ in incident:
            triangle = form["mesh"]["indices"][3*fi:3*fi+3]
            u, v = [[ps[j][k]-ps[triangle[0]][k] for k in range(3)] for j in triangle[1:]]
            n = [u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]]
            norm = math.sqrt(sum(x*x for x in n))
            assert norm > 0
            normals.append([x/norm for x in n])
        angle = math.acos(max(-1, min(1, sum(x*y for x, y in zip(*normals)))))
        segment = math.dist(ps[a], ps[b])
        total += segment*angle
        length += segment
    return total/length


def evaluation_support(cage, levels=2):
    """Conservative Catmull-Clark stencils, including the final limit projection."""
    support = [{i} for i in range(len(cage["vertices"]))]

    def dependencies(c):
        es = indexed_edges(c["faces"])
        sharp = {tuple(e) for e in c["creases"]} | {e for e, u in es.items() if len(u) == 1}
        neighbours = [set() for _ in c["vertices"]]
        incident = [set() for _ in c["vertices"]]
        for a, b in es:
            neighbours[a].add(b)
            neighbours[b].add(a)
        for face in c["faces"]:
            for v in face:
                incident[v].update(face)
        deps = []
        for i, ns in enumerate(neighbours):
            sn = {v for v in ns if tuple(sorted((i, v))) in sharp}
            deps.append({i} if len(sn) >= 3 or len(sn) == len(ns) == 2
                        else {i} | sn if len(sn) == 2 else incident[i])
        return deps, es, sharp

    for _ in range(levels):
        deps, es, sharp = dependencies(cage)
        for edge, uses in es.items():
            deps.append(set(edge) if edge in sharp else
                        set(edge).union(*(cage["faces"][u[0]] for u in uses)))
        deps.extend(set(face) for face in cage["faces"])
        support = [set().union(*(support[i] for i in dep)) for dep in deps]
        cage = tspline.subdivide(cage, 1)
    deps, _, _ = dependencies(cage)
    return [set().union(*(support[i] for i in dep)) for dep in deps]


def assert_outside_support_unchanged(before, after, selected):
    # Only points whose complete refinement + limit stencil excludes every moved
    # control vertex are independent; nearby unselected surface points may move.
    support = evaluation_support(before["cage"])
    a, b = points(before), points(after)
    assert len(a) == len(b) == len(support)
    outside = [i for i, stencil in enumerate(support) if not stencil.intersection(selected)]
    assert outside and len(outside) < len(a)
    assert max(math.dist(a[i], b[i]) for i in outside) <= 1e-9
    assert max(math.dist(p, q) for p, q in zip(a, b)) > 1e-6


def bbox(ps):
    return [[min(p[k] for p in ps) for k in range(3)],
            [max(p[k] for p in ps) for k in range(3)]]


def assert_bbox(actual, expected, tol=1e-9):
    for a, b in zip(actual, expected):
        assert a == pytest.approx(b, abs=tol, rel=0)


def symmetric(form, center):
    ps = points(form)
    for axis in range(3):
        cloud = {tuple(round(v, 8) for v in p) for p in ps}
        assert all(tuple(round(2*center[k]-p[k] if k == axis else p[k], 8)
                         for k in range(3)) in cloud for p in ps)


def closed_cube(api):
    return create(api, "form_box", length=10, width=10, height=10, divisions=[1, 1, 1])


def creased_cube(api):
    form = closed_cube(api)
    return modify(api, form, "crease", edges=[list(e) for e in edges(form["cage"])])


def open_patch(api):
    return create(api, "form_plane", length=10, width=10, divisions=[2, 2])


def source_sketch(api, points, *, closed=False):
    xz = all(p[1] == 0 for p in points)
    plane = {"origin": [0, 0, 0], "normal": [0, -1, 0] if xz else [0, 0, 1],
             "xdir": [1, 0, 0]}
    sketch = {"plane": plane,
              "points": {f"p{i}": [p[0], p[2] if xz else p[1]] for i, p in enumerate(points)},
              "lines": {f"l{i}": [f"p{i}", f"p{(i+1)%len(points)}"]
                        for i in range(len(points) if closed else len(points)-1)}}
    status, payload = api("/api/session/apply", {"op": "sketch", "args": sketch})
    assert status == 200, payload
    return payload["history"][-1]["id"]


def deleted_sketch(api):
    sid = source_sketch(api, [[0, 0, 0], [10, 0, 0]])
    status, payload = api("/api/session/apply", {"op": "delete_feature", "args": {"feature_id": sid}})
    assert status == 200, payload
    assert sid not in {row["id"] for row in payload["history"]}
    return sid


def rejected_source(api, op, params, sid):
    assert_rejected(api, op, {k: v for k, v in params.items() if k not in ("profile", "profile_id")}
                    | {"source_sketch_id": sid}, error=f"{op} references missing sketch id {sid!r}")


def crossed_cube(api):
    form = closed_cube(api)
    vertex = form["cage"]["vertices"].index([10, 10, 10])
    return modify(api, form, "edit_form", vertex_ids=[vertex], translate=[-7, -7, -15])


def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_T_SPLINE_BODY(api):
    cube, patch = closed_cube(api), open_patch(api)
    raw = b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"
    status, payload = api("/api/mesh/import?filename=M0.obj&units=mm", raw)
    assert status == 200, payload
    M0 = payload["imported_mesh_id"]
    for target in (cube, patch):
        before = api("/api/session")[1]
        status, after = api("/api/form", {"action": "select", "form_id": target["id"],
                                         "filter": "tspline_body"})
        assert status == 200
        assert after["active_form_id"] == target["id"]
        assert after["active_form_id"] not in after["mesh_bodies"]
        assert after["active_form_id"] not in {b["id"] for b in after["bodies"]}
        before["active_form_id"] = after["active_form_id"]
        assert after == before
    assert_rejected(api, error=f"form select: unknown form id {M0!r}",
                    request={"action": "select", "form_id": M0, "filter": "tspline_body"})


def test_CMD_SU_FORM_BOX(api):
    params = dict(length=10, width=20, height=30, divisions=[1, 1, 1])
    form = create(api, "form_box", **params)
    assert_rejected(api, "form_box", params | {"length": 0}, error="length: must be positive")
    assert len(form["cage"]["vertices"]) == 8
    assert len(form["cage"]["faces"]) == 6
    assert all(len(f) == 4 for f in form["cage"]["faces"])
    assert not form["cage"]["creases"]
    assert_bbox(bbox(form["cage"]["vertices"]), [[0, 0, 0], [10, 20, 30]])
    topology(form, closed=True, loops=0)
    symmetric(form, [5, 10, 15])
    evaluated = bbox(points(form))
    assert all(0 < evaluated[0][k] < evaluated[1][k] < [10, 20, 30][k] for k in range(3))
    control = create(api, "form_box", **params)
    all_edges = [list(e) for e in edges(control["cage"])]
    assert len(all_edges) == 12
    control = modify(api, control, "crease", edges=all_edges)
    assert_bbox(control["stats"]["bbox"], [[0, 0, 0], [10, 20, 30]])
    # Evaluated planar mesh quantities are numerical, not analytic guarantees.
    assert control["stats"]["limit_volume"] == pytest.approx(6000, abs=1e-6)
    payload = apply(api, "form_to_brep", {"form_id": control["id"]})
    body = next(b for b in payload["bodies"] if b["id"] == payload["active_body_id"])
    # Native fitting of evaluated grids is approximate even for this planar control.
    assert body["physical"]["volume_mm3"] == pytest.approx(6000, rel=1e-5)
    assert body["mesh"]["manifold"]
    assert_bbox([body["mesh"]["bbox"]["min"], body["mesh"]["bbox"]["max"]],
                [[0, 0, 0], [10, 20, 30]], tol=1e-3)


def test_CMD_SU_FORM_PLANE(api):
    """A planar open Form reports null (no closed volume), not a zero-volume solid."""
    form = open_patch(api)
    assert_rejected(api, "form_plane", {"length": 10, "width": 10, "divisions": [0, 2]},
                    error="divisions: integer 1..32 required")
    assert len(form["cage"]["vertices"]) == 9
    assert len(form["cage"]["faces"]) == 4
    assert len(topology(form, closed=False, loops=1)) == 8
    assert_bbox(bbox(form["cage"]["vertices"]), [[0, 0, 0], [10, 10, 0]])
    assert all(p[2] == 0 for p in points(form))
    assert form["stats"]["limit_volume"] is None, "An open plane has no closed-volume measurement"


def test_CMD_SU_FORM_CYLINDER(api):
    form = create(api, "form_cylinder", radius=5, height=10, sides=32, height_divisions=1, caps=False)
    assert_rejected(api, "form_cylinder", {"radius": 0, "height": 10},
                    error="radius: must be positive")
    assert_rejected(api, "form_cylinder", {"radius": 5, "height": 10, "caps": 0},
                    error="caps: expected boolean")
    topology(form, closed=False, loops=2)
    assert max(p[0] for p in form["cage"]["vertices"]) > 5
    radii = [math.hypot(p[0], p[1]) for p in points(form)]
    assert max(abs(r-5) for r in radii) <= .1
    assert max(radii)-min(radii) <= .1
    assert_bbox(bbox(points(form)), [[-5, -5, 0], [5, 5, 10]], tol=.1)


def test_CMD_SU_FORM_SPHERE(api):
    form = create(api, "form_sphere", radius=5, longitude=8, latitude=8)
    assert_rejected(api, "form_sphere", {"radius": -5, "longitude": 8, "latitude": 8},
                    error="radius: must be positive")
    topology(form, closed=True, loops=0)
    symmetric(form, [0, 0, 0])
    assert len(form["cage"]["vertices"]) == 8*7+2
    assert max(p[0] for p in form["cage"]["vertices"]) > 5
    assert_bbox(bbox(points(form)), [[-5, -5, -5], [5, 5, 5]], tol=.1)
    deviations = [abs(math.sqrt(sum(x*x for x in p))-5) for p in points(form)]
    assert max(deviations) <= .1, f"sampled radial error: {max(deviations)} mm"


def test_CMD_SU_FORM_TORUS(api):
    params = dict(major_radius=10, minor_radius=2, major_sides=8, minor_sides=8)
    form = create(api, "form_torus", **params)
    assert_rejected(api, "form_torus", params | {"minor_radius": 10},
                    error="torus: major_radius must exceed minor_radius")
    topology(form, closed=True, loops=0)
    cage = form["cage"]
    assert len(cage["vertices"]) == 64 and len(cage["faces"]) == 64
    assert len(cage["vertices"])-len(edges(cage))+len(cage["faces"]) == 0
    assert max(p[0] for p in cage["vertices"]) > 12
    assert_bbox(bbox(points(form)), [[-12, -12, -2], [12, 12, 2]], tol=.1)
    symmetric(form, [0, 0, 0])
    deviations = [abs(math.hypot(math.hypot(p[0], p[1])-10, p[2])-2) for p in points(form)]
    assert max(deviations) <= .1, f"sampled tube-radius error: {max(deviations)} mm"


def test_CMD_SU_FORM_QUADBALL(api):
    form = create(api, "form_quadball", center=[0, 0, 0], radius=5, divisions=2)
    assert_rejected(api, "form_modify",
                    {"form_id": form["id"], "command": "edit_form",
                     "vertex_ids": list(range(len(form["cage"]["vertices"]))), "scale": [0, 1, 1]},
                    error="scale: must be positive")
    topology(form, closed=True, loops=0)
    assert len(form["cage"]["faces"]) == 6*2*2
    assert all(len(f) == 4 for f in form["cage"]["faces"])
    symmetric(form, [0, 0, 0])
    assert all(0 < abs(v) <= 5 for p in form["stats"]["bbox"] for v in p)
    assert form["stats"]["limit_volume"] > 0


def test_CMD_SU_FORM_PIPE(api):
    sid = deleted_sketch(api)
    params = {"path": [[0, 0, 0], [0, 0, 10]], "radius": 3, "sides": 32}
    path_id = source_sketch(api, params["path"])
    references = {"path_id": path_id, "radius": 3, "sides": 32}
    form = create(api, "form_pipe", **references)
    assert_rejected(api, "form_pipe", references | {"path_id": sid},
                    error=f"form_pipe references missing sketch id {sid!r}")
    assert_rejected(api, "form_pipe", references | {"path_id": ""},
                    error="form_pipe references missing sketch id ''")
    for radius, current in [(3, form), (4, create(api, "form_pipe", **(references | {"radius": 4})))]:
        topology(current, closed=False, loops=2)
        assert_bbox(bbox(current["cage"]["vertices"]),
                    [[-radius, -radius, 0], [radius, radius, 10]])
        assert all(math.hypot(p[0], p[1]) == pytest.approx(radius, abs=1e-9)
                   for p in current["cage"]["vertices"])
        assert all(abs(math.hypot(p[0], p[1])-radius) < .1 for p in points(current))


def test_CMD_SU_FORM_FACE(api):
    sid = deleted_sketch(api)
    pts = [[0, 0, 0], [10, 0, 0], [10, 10, 0], [0, 10, 0]]
    source_id = source_sketch(api, pts, closed=True)
    ids = [f"{source_id}:p{i}" for i in range(4)]
    form = create(api, "form_face", point_ids=ids)
    assert_rejected(api, "form_face", {"point_ids": [sid+":p0"] + ids[1:]},
                    error=f"form_face references missing sketch id {sid!r}")
    missing = source_id+":missing"
    assert_rejected(api, "form_face", {"point_ids": [missing] + ids[1:]},
                    error=f"form_face references missing point id {missing!r}")
    assert_rejected(api, "form_face", {"point_ids": []},
                    error="face: expected three or four points")
    assert_rejected(api, "form_face", {"point_ids": [ids[i] for i in (0, 2, 1, 3)]},
                    error="face: degenerate polygon")
    assert_rejected(api, "form_face", {"points": [[0, 0, 0], [1, 0, 0], [2, 0, 0]]},
                    error="face: degenerate polygon")
    assert form["cage"]["vertices"] == pts and form["cage"]["faces"] == [[0, 1, 2, 3]]
    boundary = topology(form, closed=False, loops=1)
    assert sum(math.dist(pts[a], pts[b]) for a, b in boundary) == pytest.approx(40, abs=1e-9)
    assert form["stats"]["limit_area"] == pytest.approx(100, abs=1e-9)
    assert all(p[2] == 0 for p in points(form))


def test_CMD_SU_T_SPLINE_FROM_SKETCH_EXTRUDE(api):
    sid = deleted_sketch(api)
    params = {"profile": [[0, 0, 0], [10, 0, 0]], "distance": 20}
    profile_id = source_sketch(api, params["profile"])
    form = create(api, "form_sketch_extrude", profile_id=profile_id, distance=20)
    rejected_source(api, "form_sketch_extrude", params, sid)
    empty_id = source_sketch(api, [[0, 0, 0]])
    assert_rejected(api, "form_sketch_extrude", {"profile_id": empty_id, "distance": 20},
                    error="form_sketch_extrude: source sketch requires one open or closed polyline")
    assert_rejected(api, "form_sketch_extrude", params | {"profile": []},
                    error="profile: requires a closed profile")
    assert_rejected(api, "form_sketch_extrude", params | {"profile": [[0, 0, 0], [0, 0, 0]]},
                    error="path: consecutive points coincide")
    assert_rejected(api, "form_sketch_extrude", params | {"distance": 0},
                    error="distance: must be finite and nonzero")
    assert len(topology(form, closed=False, loops=1)) == 4
    assert_bbox(bbox(form["cage"]["vertices"]), [[0, 0, 0], [10, 0, 20]])
    assert_bbox(bbox(points(form)), [[0, 0, 0], [10, 0, 20]])
    assert form["stats"]["limit_area"] == pytest.approx(200, abs=1e-9)


def test_CMD_SU_T_SPLINE_FROM_SKETCH_REVOLVE(api):
    sid = deleted_sketch(api)
    params = {"profile": [[5, 0, 0], [5, 0, 10]], "axis_origin": [0, 0, 0],
              "axis_dir": [0, 0, 1], "angle_deg": 360, "segments": 32}
    profile_id = source_sketch(api, params["profile"])
    form = create(api, "form_sketch_revolve", **{k: v for k, v in params.items() if k != "profile"},
                  source_sketch_id=profile_id)
    rejected_source(api, "form_sketch_revolve", params, sid)
    assert_rejected(api, "form_sketch_revolve", params | {"profile": []},
                    error="profile: requires a closed profile")
    assert_rejected(api, "form_sketch_revolve", params | {"axis_dir": [0, 0, 0]},
                    error="direction: must be nonzero")
    topology(form, closed=False, loops=2)
    assert_bbox(bbox(form["cage"]["vertices"]), [[-5, -5, 0], [5, 5, 10]])
    assert_bbox(bbox(points(form)), [[-5, -5, 0], [5, 5, 10]], tol=.1)
    assert all(abs(math.hypot(p[0], p[1])-5) < .1 for p in points(form))


def test_CMD_SU_T_SPLINE_FROM_SKETCH_SWEEP(api):
    sid = deleted_sketch(api)
    params = {"profile": [[0, 0, 0], [2, 0, 0]], "path": [[0, 0, 0], [0, 0, 10]]}
    profile_id = source_sketch(api, params["profile"])
    path_id = source_sketch(api, params["path"])
    form = create(api, "form_sketch_sweep", profile_id=profile_id, path_id=path_id)
    rejected_source(api, "form_sketch_sweep", params, sid)
    assert_rejected(api, "form_sketch_sweep", {"profile_id": profile_id, "path_id": sid},
                    error=f"form_sketch_sweep references missing sketch id {sid!r}")
    assert_rejected(api, "form_sketch_sweep", params | {"profile": []},
                    error="profile: requires a closed profile")
    assert_rejected(api, "form_sketch_sweep", params | {"path": []},
                    error="path: requires at least two points")
    assert_rejected(api, "form_sketch_sweep", params | {"path": [[0, 0, 0], [0, 0, 0]]},
                    error="path: consecutive points coincide")
    assert len(topology(form, closed=False, loops=1)) == 4
    assert_bbox(bbox(form["cage"]["vertices"]), [[0, 0, 0], [2, 0, 10]])
    assert_bbox(bbox(points(form)), [[0, 0, 0], [2, 0, 10]])
    assert form["stats"]["limit_area"] == pytest.approx(20, abs=1e-9)


def test_CMD_SU_T_SPLINE_FROM_SKETCH_LOFT(api):
    sid = deleted_sketch(api)
    params = {"profile": [[0, 0, 0], [10, 0, 0]],
              "second_profile": [[0, 0, 10], [10, 0, 10]]}
    profile_id = source_sketch(api, params["profile"])
    second_id = source_sketch(api, params["second_profile"])
    form = create(api, "form_sketch_loft", profile_id=profile_id, second_profile_id=second_id)
    rejected_source(api, "form_sketch_loft", params, sid)
    assert_rejected(api, "form_sketch_loft", {"profile_id": profile_id, "second_profile_id": sid},
                    error=f"form_sketch_loft references missing sketch id {sid!r}")
    assert_rejected(api, "form_sketch_loft", params | {"profile": []},
                    error="profile: requires a closed profile")
    assert_rejected(api, "form_sketch_loft", params | {"second_profile": params["profile"]},
                    error="face: degenerate polygon")
    boundary = topology(form, closed=False, loops=1)
    assert len(boundary) == 4
    end_chains = []
    for z in (0, 10):
        chain = sorted((i for i, p in enumerate(form["cage"]["vertices"]) if p[2] == z),
                       key=lambda i: form["cage"]["vertices"][i][0])
        assert [form["cage"]["vertices"][i] for i in chain] == [[0, 0, z], [10, 0, z]]
        assert tuple(sorted(chain)) in boundary
        end_chains.append(assert_line_chain(form, chain, [0, 0, z], [10, 0, z]))
    assert end_chains[0].isdisjoint(end_chains[1])
    _, mesh_edges = evaluated_chain(form, chain)
    free = [e for e, uses in mesh_edges.items() if len(uses) == 1]
    adjacency = defaultdict(set)
    for a, b in free:
        adjacency[a].add(b)
        adjacency[b].add(a)
    assert all(len(ns) == 2 for ns in adjacency.values())
    seen, pending = set(), [next(iter(adjacency))]
    while pending:
        v = pending.pop()
        if v not in seen:
            seen.add(v)
            pending.extend(adjacency[v]-seen)
    assert seen == set(adjacency), "one evaluated perimeter loop, two open end chains"
    assert_bbox(bbox(points(form)), [[0, 0, 0], [10, 0, 10]])
    assert form["stats"]["limit_area"] == pytest.approx(100, abs=1e-9)


def test_CMD_SU_CONVERT_BREP_FACE_TO_T_SPLINE(api):
    triangle = {"edges": [[[0, 0, 0], [10, 0, 0]], [[10, 0, 0], [0, 10, 0]],
                          [[0, 10, 0], [0, 0, 0]]]}
    status, payload = api("/api/session/apply", {"op": "surface_patch", "args": triangle})
    assert status == 200, payload
    deleted_body = payload["active_body_id"]
    status, payload = api("/api/session/apply", {"op": "delete_feature", "args": {"feature_id": deleted_body}})
    assert status == 200, payload
    status, payload = api("/api/session/apply", {"op": "surface_patch", "args": triangle})
    assert status == 200, payload
    body_id = payload["active_body_id"]
    source_bodies = payload["bodies"]
    params = {"body_id": body_id, "face_id": 0, "nu": 3, "nv": 3}
    form = create(api, "form_from_brep_face", **params)
    assert api("/api/session")[1]["bodies"] == source_bodies
    assert_rejected(api, "form_from_brep_face", params | {"body_id": deleted_body},
                    error=f"form_from_brep_face references missing body id {deleted_body!r}")
    assert_rejected(api, "form_from_brep_face", params | {"face_id": 999},
                    error="face sampler: face_uv_grid: face index out of range")
    topology(form, closed=False, loops=1)
    assert all(abs(p[2]) < 1e-9 and p[0] >= -1e-9 and p[1] >= -1e-9
               and p[0]+p[1] <= 10+1e-9 for p in points(form)), "triangle trim must be preserved"
    boundary = topology(form, closed=False, loops=1)
    for a, b in boundary:
        assert all(abs(form["cage"]["vertices"][v][0]) < 1e-9 for v in (a, b)) or \
            all(abs(form["cage"]["vertices"][v][1]) < 1e-9 for v in (a, b)) or \
            all(abs(sum(form["cage"]["vertices"][v][:2])-10) < 1e-9 for v in (a, b))
    assert form["stats"]["limit_area"] == pytest.approx(50, abs=1e-9)
    for kind in ("disk", "annulus", "cylinder"):
        native, face_id = trimmed_solid(kind)
        # Exact curved/holed trim fixtures cannot be authored in the Form panel.
        status, payload = api("/api/session/apply", {"op": "import_step", "args": {
            "brep": safe.serialize_native_brep(native), "units": "mm", "new_body": True}})
        assert status == 200, payload
        body_id = payload["active_body_id"]
        if kind == "disk":
            # Sampling a full periodic cylinder at only two U stations collapses
            # its quad; the converter must reject that zero-area result atomically.
            assert_rejected(api, "form_from_brep_face", {"body_id": body_id, "face_id": 0, "nu": 2, "nv": 2},
                            error="face: degenerate polygon")
        form = create(api, "form_from_brep_face", body_id=body_id, face_id=face_id, nu=8, nv=8)
        errors = trim_boundary_errors(form["mesh"], kind)
        assert errors["loops"] == (1 if kind == "disk" else 2), errors
        # Bidirectional sampled Hausdorff bound in mm, not an exact trim claim.
        assert errors["to_trim"] < .1 and errors["from_trim"] < .1, errors
        if kind == "annulus":
            assert errors["min_radius"] > 2.9, "hole stays open"
        if kind != "cylinder":
            area = math.pi*(100-(9 if kind == "annulus" else 0))
            assert form["stats"]["limit_area"] == pytest.approx(area, rel=.01)
        assert_rejected(api, "form_from_brep_face", {"body_id": body_id, "face_id": 999},
                        error="face sampler: face_uv_grid: face index out of range")


def limit_crossing_form(api):
    form = closed_cube(api)
    for index, target in enumerate(LIMIT_CROSSING_VERTICES):
        delta = [a-b for a, b in zip(target, form["cage"]["vertices"][index])]
        form = modify(api, form, "edit_form", vertex_ids=[index], translate=delta)
    cage = form["cage"]
    tspline._check_cage_intersections(cage)
    triangles = [v for face in cage["faces"] for i in range(1, len(face)-1) for v in (face[0], face[i], face[i+1])]
    assert tspline._mesh_intersection({"positions": sum(cage["vertices"], []), "indices": triangles}) is None
    mesh = tspline.display_mesh(cage, level=4)
    witness = tspline._mesh_intersection(mesh)
    assert witness is not None
    ps = [mesh["positions"][i:i+3] for i in range(0, len(mesh["positions"]), 3)]
    triangles = [[ps[v] for v in mesh["indices"][3*i:3*i+3]] for i in witness]
    crossings = []
    # Independent segment/triangle barycentrics disprove a mere BVH/SAT near-hit.
    for a, b in (triangles, triangles[::-1]):
        e1, e2 = tspline._sub(b[1], b[0]), tspline._sub(b[2], b[0])
        for i in range(3):
            origin, direction = a[i], tspline._sub(a[(i+1)%3], a[i])
            h = tspline._cross(direction, e2)
            determinant = tspline._dot(e1, h)
            if abs(determinant) < 1e-15:
                continue
            s = tspline._sub(origin, b[0])
            q = tspline._cross(s, e1)
            u, v = tspline._dot(s, h)/determinant, tspline._dot(direction, q)/determinant
            t = tspline._dot(e2, q)/determinant
            if 1e-5 < t < 1-1e-5 and min(u, v, 1-u-v) > 1e-5:
                crossings.append((t, u, v))
    assert crossings, "strict interior intersection, not tolerance contact"
    return form


def test_CMD_SU_CONVERT_QUAD_MESH_TO_T_SPLINE(api):
    vertices = [[5*i, 5*j, 0] for j in range(3) for i in range(3)]
    faces = [[3*j+i, 3*j+i+1, 3*j+i+4, 3*j+i+3] for j in range(2) for i in range(2)]
    params = {"vertices": vertices, "faces": faces}
    form = create(api, "form_from_quad_mesh", **params)
    assert_rejected(api, "form_from_quad_mesh", params | {"faces": faces[:-1]+[faces[-1][:-1]]},
                    error="quad mesh: all faces must be quads")
    assert form["cage"]["vertices"] == vertices and form["cage"]["faces"] == faces
    assert len(topology(form, closed=False, loops=1)) == 8
    assert len(form["cage"]["vertices"]) == 9 and len(form["cage"]["faces"]) == 4


def test_CMD_SU_CONVERT_T_SPLINE_TO_BREP(api):
    invalid = crossed_cube(api)
    assert_rejected(api, "form_to_brep", {"form_id": invalid["id"]},
                    error="form: self-intersecting surface")
    invalid = limit_crossing_form(api)
    assert_rejected(api, "form_to_brep", {"form_id": invalid["id"]},
                    error="form: self-intersecting surface")
    form = creased_cube(api)
    payload = apply(api, "form_to_brep", {"form_id": form["id"]})
    assert form["id"] not in {f["id"] for f in payload["forms"]}
    body = next(b for b in payload["bodies"] if b["id"] == payload["active_body_id"])
    assert body["physical"]["volume_mm3"] == pytest.approx(1000, rel=1e-5)
    assert body["mesh"]["manifold"]
    assert_bbox([body["mesh"]["bbox"]["min"], body["mesh"]["bbox"]["max"]],
                [[0, 0, 0], [10, 10, 10]], tol=1e-3)
    assert body["mesh"]["indices"]


def test_CMD_SU_FINISH_FORM(api):
    form = creased_cube(api)
    top = [i for i, p in enumerate(form["cage"]["vertices"]) if p[2] == 10]
    assert len(top) == 4
    edited = modify(api, form, "edit_form", vertex_ids=top, translate=[0, 0, 2])
    finished = active(apply(api, "form_finish", {"form_id": form["id"]}))
    assert finished["finished"]
    for key in ("vertices", "faces", "creases", "frozen"):
        assert finished["cage"][key] == edited["cage"][key]
    assert_bbox(bbox(edited["cage"]["vertices"]), [[0, 0, 0], [10, 10, 12]])
    assert finished["stats"] == edited["stats"]
    assert finished["mesh"] == edited["mesh"]
    invalid = crossed_cube(api)
    assert_rejected(api, "form_finish", {"form_id": invalid["id"]},
                    error="form: self-intersecting surface")
    invalid = limit_crossing_form(api)
    assert_rejected(api, "form_finish", {"form_id": invalid["id"]},
                    error="form: self-intersecting surface")
    assert edited["stats"]["bbox"][1][2] == pytest.approx(12, abs=1e-9)
    assert finished["stats"]["bbox"][1][2] == pytest.approx(12, abs=1e-9)


def reject_modify(api, form, command, *, error, **params):
    assert_rejected(api, "form_modify", {"form_id": form["id"], "command": command, **params}, error=error)


def counts(form):
    return len(form["cage"]["vertices"]), len(edges(form["cage"])), len(form["cage"]["faces"])


def element(form, kind, value):
    return next(key for key, item in form["elements"][kind].items() if item == value)


def quad_patch(api):
    return create(api, "form_plane", length=10, width=10, divisions=[1, 1])


def guide_curve():
    return [[0, 0, 0], [5, 0, 2], [10, 0, 0]]


def mesh_body_M0(api):
    raw = b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"
    status, payload = api("/api/mesh/import?filename=M0.obj&units=mm", raw)
    assert status == 200, payload
    return payload["imported_mesh_id"]


def native_plane(api, z=2, y=0):
    corners = [[0, y, z], [10, y, z], [10, y+10, z], [0, y+10, z]]
    segments = [[a, b] for a, b in zip(corners, corners[1:]+corners[:1])]
    status, payload = api("/api/session/apply", {"op": "surface_patch", "args": {"edges": segments}})
    assert status == 200, payload
    return payload["active_body_id"], segments


def deleted_target(api):
    body_id, _ = native_plane(api)
    status, payload = api("/api/session/apply", {"op": "delete_feature", "args": {"feature_id": body_id}})
    assert status == 200, payload
    return body_id


def assert_planar_same(before, after):
    assert_bbox(bbox(points(before)), bbox(points(after)))
    for form in (before, after):
        assert all(abs(p[2]) < 1e-6 and -1e-6 <= p[0] <= 10+1e-6 and
                   -1e-6 <= p[1] <= 10+1e-6 for p in points(form))
    # Dyadic refinement retains every old evaluated sample on this planar patch.
    assert max(min(math.dist(p, q) for q in points(after)) for p in points(before)) <= 1e-6


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_EDIT_FORM(api):
    form = closed_cube(api)
    reject_modify(api, form, "edit_form", face_ids=["F99"], translate=[0, 0, 2],
                  error="face selection: index out of range")
    edited = modify(api, form, "edit_form", face_ids=["F_TOP"], translate=[0, 0, 2])
    assert counts(edited) == counts(form) == (8, 12, 6)
    top = [p for p in edited["cage"]["vertices"] if p[2] == 12]
    assert len(top) == 4 and sum(p[2] for p in top)/4 == 12
    assert edited["elements"] == form["elements"]
    topology(edited, closed=True, loops=0)
    assert edited["stats"]["limit_volume"] > form["stats"]["limit_volume"] > 0
    local = tspline.stats(edited["cage"])
    assert local["limit_volume"] == pytest.approx(edited["stats"]["limit_volume"], rel=1e-12)
    mesh = tspline.display_mesh(edited["cage"], level=4)
    ps = [mesh["positions"][i:i+3] for i in range(0, len(mesh["positions"]), 3)]
    terms = []
    for i in range(0, len(mesh["indices"]), 3):
        a, b, c = [ps[j] for j in mesh["indices"][i:i+3]]
        terms.append((a[0]*(b[1]*c[2]-b[2]*c[1]) + a[1]*(b[2]*c[0]-b[0]*c[2])
                      + a[2]*(b[0]*c[1]-b[1]*c[0]))/6)
    assert abs(math.fsum(terms)) == pytest.approx(edited["stats"]["limit_volume"], rel=1e-12)


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_EDIT_BY_CURVE(api):
    form = open_patch(api)
    fixed = [0, 2, 3, 5, 6, 8]
    params = {"vertex_ids": [0, 1, 2], "fixed_vertex_ids": fixed, "falloff": 0}
    reject_modify(api, form, "edit_by_curve", **params, curve=[[x+20, y, z] for x, y, z in guide_curve()],
                  error="edit_by_curve: fixed boundary conflicts with curve")
    edited = modify(api, form, "edit_by_curve", **params, curve=guide_curve())
    assert counts(edited) == counts(form)
    for i, p in zip(params["vertex_ids"], guide_curve()):
        assert math.dist(edited["cage"]["vertices"][i], p) <= 1e-6
    assert all(edited["cage"]["vertices"][i] == form["cage"]["vertices"][i] for i in fixed)


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_INSERT_EDGE(api):
    form = quad_patch(api)
    reject_modify(api, form, "insert_edge", edge="E99", mode="exact", t=.5, error="edge: not found")
    reject_modify(api, form, "insert_edge", edge=[0, 1], mode="exact", t=0,
                  error="exact insert: midpoint required")
    edited = modify(api, form, "insert_edge", edge=element(form, "edge", [0, 1]), mode="exact", t=.5)
    assert len(edges(edited["cage"])) > len(edges(form["cage"]))
    assert [5, 0, 0] in edited["cage"]["vertices"]
    assert_planar_same(form, edited)


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_SUBDIVIDE(api):
    form = quad_patch(api)
    persisted = create(api, "form_from_quad_mesh", vertices=[[0, 0, 0], [10, 0, 0], [10, 10, 0], [0, 10, 0]],
                       faces=[[0, 1, 2, 3]])
    document = api("/api/document/save", {})[1]
    node = next(node for node in document["history"] if node["id"] == persisted["id"])
    node["params"]["vertices"] = [[0, 0, 0], [10, 0, 0], [20, 0, 0], [30, 0, 0]]
    assert_document_rejected(api, document, "document SHA-256 integrity check failed")
    # Saves digest canonical content, not an authenticity signature. These bytes
    # follow the legitimate producer's digest algorithm without bypassing replay.
    content = {k: v for k, v in document.items() if k not in {"version", "integrity", "replay_artifact"}}
    def canonical(value):
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, list):
            return [canonical(v) for v in value]
        if isinstance(value, dict):
            return {k: canonical(v) for k, v in value.items()}
        return value
    document["integrity"]["digest"] = hashlib.sha256(json.dumps(
        canonical(content), sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()).hexdigest()
    assert_document_rejected(api, document, "face: degenerate polygon")
    # Collapse edits also reject before a zero-area cage can reach Subdivide.
    # Keep the ingress guard distinct from subdivision rejection coverage.
    reject_modify(api, form, "edit_form", vertex_ids=[2, 3], translate=[0, -10, 0],
                  error="face: degenerate polygon")
    reject_modify(api, form, "flatten", vertex_ids=[0, 1, 2, 3],
                  plane={"origin": [0, 0, 0], "normal": [0, 1, 0]}, error="face: degenerate polygon")
    reject_modify(api, form, "straighten", vertex_ids=[0, 2, 3, 1], error="face: degenerate polygon")
    assert_rejected(api, "form_from_quad_mesh", {"vertices": [[0, 0, 0], [1, 0, 0], [2, 0, 0], [3, 0, 0]],
                                               "faces": [[0, 1, 2, 3]]}, error="face: degenerate polygon")
    reject_modify(api, form, "subdivide", face_ids=["F99"], error="face selection: index out of range")
    edited = modify(api, form, "subdivide", face_ids=[element(form, "face", 0)])
    assert counts(edited) == (9, 12, 4)
    assert len(topology(edited, closed=False, loops=1)) == 8
    for face in edited["cage"]["faces"]:
        ps = [edited["cage"]["vertices"][i] for i in face]
        assert abs(sum(a[0]*b[1]-a[1]*b[0] for a, b in zip(ps, ps[1:]+ps[:1])))/2 == 25
    assert all(p in edited["cage"]["vertices"] for p in form["cage"]["vertices"])
    assert_bbox(bbox(edited["cage"]["vertices"]), [[0, 0, 0], [10, 10, 0]])


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_INSERT_POINT(api):
    form = quad_patch(api)
    reject_modify(api, form, "insert_point", edge="E99", opposite_edge=[2, 3], mode="exact", error="edge: not found")
    reject_modify(api, form, "insert_point", edge=[0, 1], opposite_edge=[1, 3], mode="exact",
                  error="exact insert: opposite edges required")
    edited = modify(api, form, "insert_point", edge=[0, 1], opposite_edge=[2, 3], t=.5, mode="exact")
    assert len(edges(edited["cage"])) > len(edges(form["cage"]))
    assert [5, 0, 0] in edited["cage"]["vertices"] and [5, 10, 0] in edited["cage"]["vertices"]
    assert any(edited["cage"]["vertices"][a][0] == edited["cage"]["vertices"][b][0] == 5
               for a, b in edges(edited["cage"]))
    assert_planar_same(form, edited)


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_MERGE_EDGE(api):
    removed = quad_patch(api)
    status, payload = api("/api/session/apply", {"op": "delete_feature", "args": {"feature_id": removed["id"]}})
    assert status == 200, payload
    first = quad_patch(api)
    second = create(api, "form_plane", origin=[10.01, 0, 0], length=10, width=10)
    params = {"chain_a": [1, 3], "chain_b": [0, 2]}
    reject_modify(api, first, "merge_edge", **params, form_id_b=removed["id"],
                  error=f"form_modify references missing form id {removed['id']!r}")
    edited = modify(api, first, "merge_edge", **params, form_id_b=second["id"])
    assert len(edited["cage"]["faces"]) == 2
    assert [10.01, 0, 0] in edited["cage"]["vertices"] and [10.01, 10, 0] in edited["cage"]["vertices"]
    common = [e for e, uses in edges(edited["cage"]).items() if len(uses) == 2]
    assert len(common) == 1
    assert all(edited["cage"]["vertices"][i][0] == 10.01 for i in common[0])
    topology(edited, closed=False, loops=1)


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_BRIDGE(api):
    first = create(api, "form_face", points=[[0, 0, 0], [10, 0, 0], [10, 10, 0], [0, 10, 0]])
    second = create(api, "form_face", points=[[0, 0, 10], [0, 10, 10], [10, 10, 10], [10, 0, 10]])
    modify(api, second, "edit_form", vertex_ids=[0], translate=[0, 0, 20])
    reject_modify(api, first, "bridge", form_id_b=second["id"], loop_a=[0, 1, 2, 3], loop_b=[1, 2, 3, 0],
                  error="bridge: incompatible chain orientation")
    assert api("/api/session/undo", {})[0] == 200
    edited = modify(api, first, "bridge", form_id_b=second["id"], loop_a=[0, 1, 2, 3], loop_b=[0, 3, 2, 1])
    assert counts(edited) == (8, 12, 6)
    assert len(edited["cage"]["faces"])-2 == 4
    topology(edited, closed=True, loops=0)
    for face in edited["cage"]["faces"][2:]:
        assert sorted(edited["cage"]["vertices"][i][2] for i in face) == [0, 0, 10, 10]
        assert len({tuple(edited["cage"]["vertices"][i][:2]) for i in face}) == 2


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_FILL_HOLE(api):
    cube = closed_cube(api)
    top = next(i for i, f in enumerate(cube["cage"]["faces"]) if all(cube["cage"]["vertices"][v][2] == 10 for v in f))
    opened = create(api, "form_from_quad_mesh", vertices=cube["cage"]["vertices"],
                    faces=[f for i, f in enumerate(cube["cage"]["faces"]) if i != top])
    stale = next(iter(cube["elements"]["edge"]))
    reject_modify(api, opened, "fill_hole", boundary_edge=stale, mode="fill_star", error="edge: not found")
    boundary = topology(opened, closed=False, loops=1)
    assert len(boundary) == 4
    edited = modify(api, opened, "fill_hole", boundary_edge=element(opened, "edge", list(boundary[0])), mode="fill_star")
    topology(edited, closed=True, loops=0)
    assert len(edited["cage"]["faces"]) == 6
    assert edited["cage"]["vertices"] == opened["cage"]["vertices"]
    assert edited["stats"]["limit_volume"] > 0
    reference = tspline.limit_grids(cube["cage"], level=2)[top]
    evaluated = tspline.display_mesh(edited["cage"], level=2)
    assert evaluated["indices"] == edited["mesh"]["indices"]
    assert evaluated["positions"] == pytest.approx(edited["mesh"]["positions"], abs=1e-9)
    grids = tspline.limit_grids(edited["cage"], level=2)
    flatten = lambda grid: sorted(tuple(round(v, 12) for v in p) for row in grid for p in row)
    assert max(math.dist(a, b) for a, b in zip(flatten(grids[-1]), flatten(reference))) <= 1e-9
    assert max(min(math.dist(p, q) for q in points(edited)) for row in grids[-1] for p in row) <= 1e-9
    for face in opened["cage"]["faces"]:
        if all(opened["cage"]["vertices"][v][2] == 0 for v in face):
            continue
        # The opposite (bottom) edge lies outside the added hole face's support;
        # samples nearer the hole legitimately change when the boundary closes.
        boundary_edge = next([a, b] for a, b in zip(face, face[1:]+face[:1])
                             if all(opened["cage"]["vertices"][v][2] == 0 for v in (a, b)))
        first, _ = evaluated_chain(opened, boundary_edge)
        second, _ = evaluated_chain(edited, boundary_edge)
        assert len(first) == len(second) == 5
        assert max(math.dist(points(opened)[a], points(edited)[b]) for a, b in zip(first, second)) <= 1e-9


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_ERASE_AND_FILL(api):
    form = open_patch(api)
    ids = [element(form, "face", i) for i in (0, 1)]
    edited = modify(api, form, "erase_fill", face_ids=ids, mode="fill_star")
    reject_modify(api, edited, "erase_fill", face_ids=ids, mode="fill_star", error="face selection: index out of range")
    topology(edited, closed=False, loops=1)
    assert_bbox(bbox(points(edited)), bbox(points(form)))
    assert edited["stats"]["limit_area"] == pytest.approx(100, abs=1e-9)
    assert all(p[2] == 0 for p in points(edited))
    assert all(p in edited["cage"]["vertices"] for p in form["cage"]["vertices"] if p[0] in (0, 10) or p[1] in (0, 10))


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_WELD_VERTICES(api):
    pts = [[0, 0, 0], [5, 0, 0], [5.01, 0, 0], [5.1, 0, 0], [10, 0, 0],
           [10, 10, 0], [5.01, 10, 0], [5, 10, 0], [0, 10, 0]]
    status, payload = api("/api/session/apply", {"op": "surface_patch", "args": {
        "edges": [[a, b] for a, b in zip(pts, pts[1:]+pts[:1])]}})
    assert status == 200, payload
    form = create(api, "form_from_brep_face", body_id=payload["active_body_id"], face_id=0, nu=3, nv=3)
    params = {"selection_mode": "window", "weld_mode": "average",
              "window": {"min": [4.8, -.1, -.1], "max": [5.2, .1, .1]}}
    reject_modify(api, form, "weld", **params, tolerance=-.02, error="tolerance: must be positive")
    reject_modify(api, form, "weld", **params, tolerance=.001, error="weld: no vertices within tolerance")
    edited = modify(api, form, "weld", **params, tolerance=.02)
    assert len(edited["cage"]["vertices"]) == len(form["cage"]["vertices"])-1
    assert any(math.dist(p, [5.005, 0, 0]) < 1e-9 for p in edited["cage"]["vertices"])
    for p in ([5.1, 0, 0], [5, 10, 0], [5.01, 10, 0]):
        assert p in edited["cage"]["vertices"]
    assert len(edited["cage"]["faces"]) == len(form["cage"]["faces"]) == 1
    topology(edited, closed=False, loops=1)


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_UNWELD_EDGES(api):
    form = create(api, "form_plane", length=10, width=10, divisions=[2, 1])
    reject_modify(api, form, "unweld", edges=[element(form, "edge", [0, 1])], error="unweld: requires interior edges")
    edited = modify(api, form, "unweld", edges=[element(form, "edge", [1, 4])])
    assert len(edited["cage"]["faces"]) == 2
    assert all(len(uses) == 1 for uses in edges(edited["cage"]).values())
    assert counts(edited) == (8, 8, 2)
    for p in ([5, 0, 0], [5, 10, 0]):
        assert edited["cage"]["vertices"].count(p) == 2
    topology(edited, closed=False, loops=2)


def mesh_normals(form):
    ps = points(form)
    ids = form["mesh"]["indices"]
    result = []
    for a, b, c in zip(ids[::3], ids[1::3], ids[2::3]):
        u, v = [[ps[j][k]-ps[a][k] for k in range(3)] for j in (b, c)]
        n = [u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]]
        length = math.sqrt(sum(x*x for x in n))
        if length > 1e-12:
            result.append([x/length for x in n])
    return result


def bevel_angle(form):
    """Maximum triangle dihedral along the middle half of the Y-directed E01 strip."""
    ps = points(form)
    corner = form["cage"]["vertices"][0]
    normals = mesh_normals(form)
    triangles = [form["mesh"]["indices"][i:i+3] for i in range(0, len(form["mesh"]["indices"]), 3)]
    assert len(normals) == len(triangles), "no degenerate rendered triangles"
    values = []
    for (a, b), incident in indexed_edges(triangles).items():
        midpoint = [(x+y)/2 for x, y in zip(ps[a], ps[b])]
        direction = [x-y for x, y in zip(ps[a], ps[b])]
        if (len(incident) == 2 and 2.5 < midpoint[1] < 7.5 and max(abs(midpoint[0]-corner[0]), abs(midpoint[2]-corner[2])) < 5
                and abs(direction[1]) > max(abs(direction[0]), abs(direction[2]))):
            dot = sum(x*y for x, y in zip(normals[incident[0][0]], normals[incident[1][0]]))
            values.append(math.degrees(math.acos(max(-1, min(1, dot)))))
    assert len(values) >= 10, "non-vacuous rendered-mesh edge strip"
    return max(values)


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_CREASE_UNCREASE(api):
    form = closed_cube(api)
    reject_modify(api, form, "crease", edges=["E99"], error="edge: not found")
    stale_source = closed_cube(api)
    deleted_edge = element(stale_source, "edge", [0, 1])
    stale_source = modify(api, stale_source, "insert_point", edge=[0, 1], t=.5)
    reject_modify(api, stale_source, "crease", edges=[deleted_edge], error="edge: not found")
    selected = list(form["elements"]["edge"])
    curvature = {"before": curvature_proxy(form, [0, 1])}
    sharp = modify(api, form, "crease", edges=selected)
    curvature["creased"] = curvature_proxy(sharp, [0, 1])
    assert curvature["creased"] == pytest.approx(math.pi/2, abs=1e-9)
    assert curvature["creased"] > curvature["before"] + .1
    assert counts(sharp) == counts(form)
    normals = mesh_normals(sharp)
    assert all(max(abs(x) for x in n) == pytest.approx(1, abs=1e-9) for n in normals)
    assert any(max(abs(x) for x in n) < .95 for n in mesh_normals(form))
    document = api("/api/document/save", {})[1]
    status, payload = api("/api/document/open", {"document": document})
    assert status == 200, payload
    assert mesh_normals(active(payload)) == normals
    curvature["reopened"] = curvature_proxy(active(payload), [0, 1])
    assert curvature["reopened"] == pytest.approx(curvature["creased"], abs=1e-12)
    restored = modify(api, sharp, "uncrease", edges=selected)
    curvature["uncreased"] = curvature_proxy(restored, [0, 1])
    assert curvature["uncreased"] == pytest.approx(curvature["before"], abs=1e-12)
    assert all(math.isfinite(value) for value in curvature.values()), curvature
    assert restored["mesh"] == form["mesh"]
    assert restored["cage"] == form["cage"]
    reject_modify(api, restored, "uncrease", edges=["E99"], error="edge: not found")


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_BEVEL_EDGE(api):
    form = closed_cube(api)
    edge = element(form, "edge", [0, 1])
    reject_modify(api, form, "bevel_edge", edges=[edge], position=float("nan"), edge_count=2,
                  error="bevel position: must be finite")
    reject_modify(api, form, "bevel_edge", edges=["E99"], position=.1, edge_count=2, error="edge: not found")
    edited = modify(api, form, "bevel_edge", edges=[edge], position=.1, edge_count=2)
    assert len(edges(edited["cage"])) > len(edges(form["cage"]))
    assert [0, 1] not in [list(e) for e in edges(edited["cage"])]
    topology(edited, closed=True, loops=0)
    # The bevel strip has two longitudinal neighbours of the replaced edge.
    old = form["cage"]["vertices"]
    new = edited["cage"]["vertices"]
    strips = [f for f in edited["cage"]["faces"] if len(f) == 4 and all(new[v] not in old for v in f)]
    assert len(strips) == 1
    direction = [old[1][k]-old[0][k] for k in range(3)]
    assert sum(abs(sum((new[b][k]-new[a][k])*direction[k] for k in range(3)))/10 > 9
               for a, b in zip(strips[0], strips[0][1:]+strips[0][:1])) == 2
    assert mesh_normals(edited) != mesh_normals(form)
    assert math.isfinite(bevel_angle(edited))
    # The original smooth cage is retained above. A separate sharp-edge control
    # measures smoothing, rather than claiming every bevel lowers curvature.
    status, payload = api("/api/session/undo", {})
    assert status == 200 and active(payload)["cage"] == form["cage"]
    oriented = modify(api, active(payload), "edit_form", vertex_ids=list(range(8)),
                      rotate_deg=180, axis_dir=[0, 1, 0], pivot=[5, 5, 5])
    sharp = modify(api, oriented, "crease", edges=[[0, 1]])
    beveled = modify(api, sharp, "bevel_edge", edges=[[0, 1]], position=.1, edge_count=2)
    assert bevel_angle(sharp) > 60
    assert bevel_angle(beveled) < min(40, bevel_angle(sharp))


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_SLIDE_EDGE(api):
    form = create(api, "form_plane", length=10, width=10, divisions=[2, 1])
    reject_modify(api, form, "slide_edge", edge=[1, 4], t=1.2, error="t: must be in (-1,1)")
    edited = modify(api, form, "slide_edge", edge=[1, 4], t=.2)
    assert counts(edited) == counts(form)
    assert edited["cage"]["vertices"][1] == [6, 0, 0]
    assert edited["cage"]["vertices"][4] == [6, 10, 0]
    for i in (0, 2, 3, 5):
        assert edited["cage"]["vertices"][i] == form["cage"]["vertices"][i]
    areas = []
    for face in edited["cage"]["faces"]:
        ps = [edited["cage"]["vertices"][i] for i in face]
        areas.append(abs(sum(a[0]*b[1]-a[1]*b[0] for a, b in zip(ps, ps[1:]+ps[:1])))/2)
    assert areas == [60, 40]


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_SMOOTH(api):
    form = open_patch(api)
    form = modify(api, form, "edit_form", vertex_ids=["v4"], translate=[0, 0, 1])
    reject_modify(api, form, "smooth", vertex_ids=["v4", "v4"], smoothing_rate=.3,
                  error="vertex selection: duplicate indices")
    results = [modify(api, create(api, "form_from_quad_mesh", vertices=form["cage"]["vertices"], faces=form["cage"]["faces"]),
                      "smooth", vertex_ids=["v4"], smoothing_rate=rate) for rate in (.2, .6)]
    assert 0 < results[1]["cage"]["vertices"][4][2] < results[0]["cage"]["vertices"][4][2] < 1
    for edited in results:
        assert counts(edited) == counts(form)
        assert all(edited["cage"]["vertices"][i] == p for i, p in enumerate(form["cage"]["vertices"]) if i != 4)
        assert sum(p[2]**2 for p in points(edited)) < sum(p[2]**2 for p in points(form))


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_CYLINDRIFY(api):
    form = create(api, "form_cylinder", radius=5, height=10, sides=16, height_divisions=2, caps=False)
    vertices = form["cage"]["vertices"]
    for i, p in enumerate(vertices):
        if i >= 16:
            scale = 1.12 if i % 2 else .88
            p[0] *= scale
            p[1] *= scale
    form = create(api, "form_from_quad_mesh", vertices=vertices, faces=form["cage"]["faces"])
    reject_modify(api, form, "cylindrify", face_ids=["F99"], error="face selection: index out of range")
    M0 = mesh_body_M0(api)
    reject_modify(api, form, "cylindrify", face_ids=[f"{M0}:F0"], error="face selection: index out of range")
    edited = modify(api, form, "cylindrify", face_ids=[element(form, "face", i) for i in range(16, 32)])
    assert edited["cage"]["vertices"][:16] == vertices[:16]
    assert counts(edited) == counts(form)
    def scatter(current):
        radii = [math.hypot(p[0], p[1]) for p in points(current) if p[2] > 5]
        mean = sum(radii)/len(radii)
        return sum((r-mean)**2 for r in radii)/len(radii)
    assert scatter(edited) < scatter(form)
    assert all(4 < math.hypot(p[0], p[1]) < 6 for p in points(edited))


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_PULL(api):
    removed = deleted_target(api)
    target, _ = native_plane(api, z=2)
    for mode in ("control_points", "surface_points"):
        form = open_patch(api)
        form = modify(api, form, "edit_form", vertex_ids=[4], translate=[0, 0, .7])
        reject_modify(api, form, "pull", body_id=removed, vertex_ids=[4], pull_type=mode,
                      error=f"form_modify references missing body id {removed!r}")
        edited = modify(api, form, "pull", body_id=target, vertex_ids=[4], pull_type=mode)
        coords = edited["cage"]["vertices"] if mode == "control_points" else edited["surface_points"]
        assert coords[4][2] == pytest.approx(2, abs=1e-6)
        assert coords[4][:2] == pytest.approx([5, 5], abs=1e-9)
        assert all(edited["cage"]["vertices"][i] == p for i, p in enumerate(form["cage"]["vertices"]) if i != 4)
        assert counts(edited) == counts(form)
        assert_outside_support_unchanged(form, edited, {4})


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_FLATTEN(api):
    form = create(api, "form_plane", length=10, width=10, divisions=[3, 2])
    chosen = [0, 1, 4, 5]
    form = modify(api, form, "edit_form", vertex_ids=chosen+[11], translate=[0, 0, 1])
    reject_modify(api, form, "flatten", vertex_ids=[f"v{i}" for i in chosen],
                  plane={"origin": [0, 0, 0], "normal": [0, 0, 0]}, error="direction: must be nonzero")
    edited = modify(api, form, "flatten", vertex_ids=[f"v{i}" for i in chosen],
                    plane={"origin": [0, 0, 0], "normal": [0, 0, 1]})
    assert max(abs(edited["cage"]["vertices"][i][2]) for i in chosen) == 0
    assert edited["cage"]["vertices"][11][2] == 1
    assert all(p[:2] == q[:2] for p, q in zip(form["cage"]["vertices"], edited["cage"]["vertices"]))
    assert counts(edited) == counts(form)


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_STRAIGHTEN(api):
    form = create(api, "form_plane", length=10, width=10, divisions=[3, 1])
    form = modify(api, form, "edit_form", vertex_ids=[1, 2], translate=[0, 0, 1])
    bad = create(api, "form_from_quad_mesh", vertices=form["cage"]["vertices"], faces=form["cage"]["faces"])
    bad = modify(api, bad, "edit_form", vertex_ids=[3], translate=[-10, 0, 0])
    reject_modify(api, bad, "straighten", vertex_ids=["v0", "v1", "v2", "v3"], error="direction: must be nonzero")
    outputs = []
    for order in ([0, 1, 2, 3], [3, 2, 1, 0]):
        source = create(api, "form_from_quad_mesh", vertices=form["cage"]["vertices"], faces=form["cage"]["faces"])
        outputs.append(modify(api, source, "straighten", vertex_ids=[f"v{i}" for i in order]))
    for p, q in zip(outputs[0]["cage"]["vertices"], outputs[1]["cage"]["vertices"]):
        assert p == pytest.approx(q, abs=1e-9, rel=0)
    assert outputs[0]["cage"]["faces"] == outputs[1]["cage"]["faces"]
    assert all(outputs[0]["cage"]["vertices"][i][1:] == [0, 0] for i in range(4))
    assert outputs[0]["cage"]["vertices"][0] == [0, 0, 0] and outputs[0]["cage"]["vertices"][3] == [10, 0, 0]
    assert counts(outputs[0]) == counts(form)


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_MATCH(api):
    removed = deleted_target(api)
    target, segments = native_plane(api, z=0, y=12)
    form = open_patch(api)
    top = [6, 7, 8]
    reject_modify(api, form, "match", vertex_ids=top, body_id=removed, edge_id=0, associative=True,
                  error=f"form_modify references missing body id {removed!r}")
    matched = modify(api, form, "match", vertex_ids=top, body_id=target, edge_id=0, associative=True)
    assert all(matched["cage"]["vertices"][i] == [5*j, 12, 0] for j, i in enumerate(top))
    assert_line_chain(matched, top, *segments[0])
    independent = open_patch(api)
    independent = modify(api, independent, "match", vertex_ids=top, body_id=target, edge_id=0, associative=False)
    shifted = [[[x, y, z+1] for x, y, z in edge] for edge in segments]
    status, payload = api("/api/session/edit", {"id": target, "params": {"edges": shifted}})
    assert status == 200, payload
    updated = next(f for f in payload["forms"] if f["id"] == form["id"])
    assert all(updated["cage"]["vertices"][i] == [5*j, 12, 1] for j, i in enumerate(top))
    assert_line_chain(updated, top, *shifted[0])
    assert updated["cage"]["vertices"][:3] == form["cage"]["vertices"][:3]
    assert counts(updated) == counts(form)
    assert next(f for f in payload["forms"] if f["id"] == independent["id"])["cage"] == independent["cage"]
    for i, j in zip(top, top[1:]):
        a, b = [updated["cage"]["vertices"][k] for k in (i, j)]
        assert [b[k]-a[k] for k in (1, 2)] == [0, 0]


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_INTERPOLATE(api):
    form = closed_cube(api)
    for mode in ("control_to_surface", "surface_to_control"):
        source = create(api, "form_from_quad_mesh", vertices=form["cage"]["vertices"], faces=form["cage"]["faces"])
        retired_id = next(iter(source["elements"]["surface"]))
        refined = modify(api, source, "subdivide", face_ids=[0])
        reject_modify(api, refined, "interpolate", surface_point_ids=[retired_id], mode=mode,
                      error="interpolate: missing surface point id")
        source = create(api, "form_from_quad_mesh", vertices=form["cage"]["vertices"], faces=form["cage"]["faces"])
        before = api("/api/session")[1]
        selected = [0, 1]
        surface_ids = [element(source, "surface", i) for i in selected]
        edited = modify(api, source, "interpolate", surface_point_ids=surface_ids, mode=mode, iterations=100)
        actual = edited["cage"]["vertices"] if mode == "control_to_surface" else edited["surface_points"]
        target = source["surface_points"] if mode == "control_to_surface" else source["cage"]["vertices"]
        assert max(math.dist(actual[i], target[i]) for i in selected) <= 1e-6
        assert all(p == source["cage"]["vertices"][i] for i, p in enumerate(edited["cage"]["vertices"]) if i not in selected)
        assert counts(edited) == counts(source)
        assert [n for n in api("/api/session")[1]["history"] if n["op"] == "sketch"] == [n for n in before["history"] if n["op"] == "sketch"]
        local = create(api, "form_plane", length=10, width=10, divisions=[6, 6])
        local = modify(api, local, "edit_form", vertex_ids=[24], translate=[0, 0, 1])
        local_id = element(local, "surface", 24)
        result = modify(api, local, "interpolate", surface_point_ids=[local_id], mode=mode, iterations=100)
        assert_outside_support_unchanged(local, result, {24})


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_THICKEN(api):
    form = quad_patch(api)
    assert form["stats"]["limit_volume"] is None
    reject_modify(api, form, "thicken", thickness=0, error="thickness: must be finite and nonzero")
    edited = modify(api, form, "thicken", thickness=2, preserve_boundary=True)
    topology(edited, closed=True, loops=0)
    assert_bbox(edited["stats"]["bbox"], [[0, 0, 0], [10, 10, 2]])
    assert edited["stats"]["limit_volume"] == pytest.approx(200, abs=1e-6)
    zs = [p[2] for p in points(edited)]
    assert max(zs)-min(zs) == pytest.approx(2, abs=1e-9)
    assert edited["cage"]["vertices"][:4] == form["cage"]["vertices"]


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_FREEZE_UNFREEZE(api):
    form = create(api, "form_plane", length=10, width=10, divisions=[2, 1])
    common = next(e for e, uses in edges(form["cage"]).items() if len(uses) == 2)
    # E3 is a fixture alias for this shared edge; use its exposed stable ID.
    E3 = element(form, "edge", list(common))
    reject_modify(api, form, "freeze", edges=["E99"], error="edge: not found")
    frozen = modify(api, form, "freeze", edges=[E3])
    reject_modify(api, frozen, "edit_form", vertex_ids=list(common), translate=[1, 0, 0], error="frozen vertex cannot move")
    assert frozen["cage"]["vertices"] == form["cage"]["vertices"]
    unfrozen = modify(api, frozen, "unfreeze", edges=[E3])
    moved = modify(api, unfrozen, "edit_form", vertex_ids=list(common), translate=[1, 0, 0])
    assert counts(moved) == counts(frozen) == counts(form)
    assert all(math.dist(moved["cage"]["vertices"][i], form["cage"]["vertices"][i]) == 1 for i in common)


ROW_TESTS = {
    name.removeprefix("test_").replace("_", "-"): name
    for name, value in list(globals().items())
    if name.startswith("test_CMD_") and callable(value)
}
