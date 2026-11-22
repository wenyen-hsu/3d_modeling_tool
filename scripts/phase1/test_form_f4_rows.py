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
    form = open_patch(api)
    assert_rejected(api, "form_plane", {"length": 10, "width": 10, "divisions": [0, 2]},
                    error="divisions: integer 1..32 required")
    assert len(form["cage"]["vertices"]) == 9
    assert len(form["cage"]["faces"]) == 4
    assert len(topology(form, closed=False, loops=1)) == 8
    assert_bbox(bbox(form["cage"]["vertices"]), [[0, 0, 0], [10, 10, 0]])
    assert all(p[2] == 0 for p in points(form))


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
    # The two open line ends are part of one perimeter, not two fictional loops.
    for z in (0, 10):
        assert sum(all(form["cage"]["vertices"][v][2] == z for v in e) for e in boundary) == 1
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
    assert edited["stats"]["bbox"][1][2] == pytest.approx(12, abs=1e-9)
    assert finished["stats"]["bbox"][1][2] == pytest.approx(12, abs=1e-9)


ROW_TESTS = {
    name.removeprefix("test_").replace("_", "-"): name
    for name, value in list(globals().items())
    if name.startswith("test_CMD_") and callable(value)
}
