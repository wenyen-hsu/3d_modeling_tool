"""Form commands through a real isolated loopback HTTP server."""

from __future__ import annotations

import copy
import json
import os
import selectors
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viewer

t = viewer._hist._form
ROOT = Path(__file__).resolve().parents[2]
PROFILE = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 0]]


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

            def request(path, data=None):
                raw = None if data is None else json.dumps(data).encode()
                req = urllib.request.Request(base + path, data=raw,
                                             headers={"Content-Type": "application/json"})
                try:
                    with urllib.request.urlopen(req, timeout=120) as response:
                        return response.status, json.load(response)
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
    return api("/api/form", {"action": "apply", "op": op, "params": params or {}})


def cage_form(api, cage):
    status, payload = apply(api, "form_from_quad_mesh", {
        "vertices": cage["vertices"], "faces": cage["faces"],
    })
    assert status == 200, payload.get("error")
    return payload["active_form_id"]


def saved(api):
    status, document = api("/api/document/save", {})
    assert status == 200, document
    return document


def assert_rejected(api, request, error):
    before = saved(api)
    before_payload = api("/api/session")[1]
    status, payload = api("/api/form", request)
    assert status == 400
    assert payload["ok"] is False and payload["error"] == error
    after = saved(api)
    assert after == before
    assert after["integrity"]["digest"] == before["integrity"]["digest"]
    assert api("/api/session")[1] == before_payload


CREATES = [
    ("box", {}, {"length": 0}, "length: must be positive"),
    ("cylinder", {}, {"sides": 2}, "sides: integer 3..128 required"),
    ("sphere", {}, {"latitude": 1}, "latitude: integer 2..128 required"),
    ("torus", {}, {"major_radius": .1}, "torus: major_radius must exceed minor_radius"),
    ("plane", {}, {"width": 0}, "width: must be positive"),
    ("quadball", {}, {"radius": 0}, "radius: must be positive"),
    ("pipe", {"path": [[0, 0, 0], [0, 0, 1]]}, {"path": []}, "path: requires at least two points"),
    ("face", {"points": PROFILE[:-1]}, {"points": []}, "face: expected three or four points"),
    ("sketch_extrude", {"profile": PROFILE}, {"distance": 0}, "distance: must be finite and nonzero"),
    ("sketch_revolve", {"profile": [[2, 0, 0], [3, 0, 0], [3, 0, 1], [2, 0, 1], [2, 0, 0]]}, {"segments": 1}, "segments: integer 3..128 required"),
    ("sketch_loft", {"profile": PROFILE}, {"scale": 0}, "scale: must be positive"),
    ("sketch_sweep", {"profile": PROFILE, "path": [[0, 0, 0], [0, 0, 1]]}, {"path": []}, "path: requires at least two points"),
    ("from_quad_mesh", {"vertices": PROFILE[:-1], "faces": [[0, 1, 2, 3]]}, {"faces": [[0, 1, 2]]}, "quad mesh: all faces must be quads"),
]


@pytest.mark.parametrize("name,valid,invalid,error", CREATES, ids=[x[0] for x in CREATES])
def test_http_creations(api, name, valid, invalid, error):
    before = saved(api)
    status, result = apply(api, "form_" + name, valid)
    assert status == 200 and result["ok"], result.get("error")
    assert result["forms"] and result["forms"][-1]["mesh"]["indices"]
    assert saved(api)["integrity"]["digest"] != before["integrity"]["digest"]
    assert_rejected(api, {"action": "apply", "op": "form_" + name,
                          "params": valid | invalid}, error)


def box():
    return t.form_box()


def plane():
    return t.form_plane(divisions=(2, 2))


def cut_box():
    cage = box()
    cage["faces"].pop()
    return cage


MODIFIES = [
    ("edit_form", box, {"vertex_ids": [0], "translate": [-.1, 0, 0]}, {"vertex_ids": [99]}, "vertex selection: index out of range"),
    ("insert_edge", box, {"edge": [0, 1], "t": .5}, {"t": 1}, "t: must be in (0,1)"),
    ("insert_point", box, {"edge": [0, 1], "t": .5}, {"t": 0}, "t: must be in (0,1)"),
    ("subdivide", box, {"face_ids": [0]}, {"face_ids": [99]}, "face selection: index out of range"),
    ("bevel_edge", box, {"edges": [[0, 1]], "width": .1}, {"width": .5}, "width: must be in (0,0.5)"),
    ("bridge", t.form_plane, {"loop_a": [0, 1, 3, 2], "loop_b": [0, 3, 2, 1], "segments": 2}, {"segments": 0}, "segments: integer 1..32 required"),
    ("crease", box, {"edges": [[0, 1]]}, {"edges": []}, "edges: selection required"),
    ("uncrease", box, {"edges": [[0, 1]]}, {"edges": []}, "edges: selection required"),
    ("cylindrify", lambda: t.form_cylinder(sides=4), {"vertex_ids": [0, 1, 2, 3], "radius": 2}, {"radius": 0}, "radius: must be positive"),
    ("edit_by_curve", plane, {"vertex_ids": [0, 1, 2], "curve": [[0, 0, .1], [1, 0, .1]], "falloff": .2}, {"falloff": 2}, "falloff: must be in [0,1]"),
    ("erase_fill", box, {"face_ids": [0]}, {"face_ids": list(range(6))}, "erase_fill: selected union must be a disk"),
    ("fill_hole", cut_box, {"boundary_vertex": 6}, {"mode": "bad"}, "fill_hole: mode must be single or quad_fan"),
    ("flatten", plane, {"vertex_ids": list(range(9))}, {"vertex_ids": [0, 1]}, "vertex selection: requires at least 3"),
    ("freeze", box, {"face_ids": [0]}, {"vertex_ids": [99], "face_ids": []}, "vertex selection: index out of range"),
    ("unfreeze", box, {"vertex_ids": [0]}, {"vertex_ids": []}, "vertex selection: requires at least 1"),
    ("interpolate", box, {"iterations": 3}, {"iterations": 0}, "iterations: integer 1..100 required"),
    ("match", t.form_plane, {"vertex_ids": [0, 1], "edge_id": 0}, {"edge_id": 99}, "match: edge_polyline: edge index out of range"),
    ("merge_edge", t.form_plane, {"chain_a": [1, 3], "chain_b": [0, 2]}, {"chain_b": [0, 1, 3]}, "boundary: chain lengths must match"),
    ("pull", box, {"vertex_ids": [0]}, {"vertex_ids": [99]}, "vertex selection: index out of range"),
    ("slide_edge", lambda: t.form_plane(divisions=(3, 2)), {"edge": [5, 6], "t": .2}, {"t": 1}, "t: must be in (-1,1)"),
    ("smooth", box, {"vertex_ids": [0], "factor": .2}, {"factor": 0}, "factor: must be in (0,1]"),
    ("straighten", plane, {"vertex_ids": [0, 1, 2]}, {"vertex_ids": [0, 1]}, "vertex selection: requires at least 3"),
    ("thicken", plane, {"thickness": .5}, {"thickness": 0}, "thickness: must be finite and nonzero"),
    ("unweld", lambda: t.form_plane(divisions=(2, 1)), {"edges": [[1, 4]]}, {"edges": [[0, 1]]}, "unweld: requires interior edges"),
    ("weld", t.form_plane, {"vertex_ids": [0, 1], "tolerance": 2}, {"tolerance": .1}, "weld: vertices exceed tolerance"),
]


@pytest.mark.parametrize("command,factory,valid,invalid,error", MODIFIES, ids=[x[0] for x in MODIFIES])
def test_http_modifications(api, command, factory, valid, invalid, error):
    fid = cage_form(api, factory())
    params = {"form_id": fid, "command": command, **valid}
    if command in ("bridge", "merge_edge"):
        other = (t.form_face([[0, 0, 1], [0, 1, 1], [1, 1, 1], [1, 0, 1]])
                 if command == "bridge" else t.form_plane(origin=(1, 0, 0)))
        params["form_id_b"] = cage_form(api, other)
    if command in ("match", "pull"):
        params["body_id"] = api("/api/session")[1]["active_body_id"]
    if command in ("uncrease", "unfreeze"):
        prerequisite = "crease" if command == "uncrease" else "freeze"
        assert apply(api, "form_modify", params | {"command": prerequisite})[0] == 200
    # Check the invalid request first, because valid topology edits can remove
    # the very elements referenced by that request.
    assert_rejected(api, {"action": "apply", "op": "form_modify", "params": params | invalid}, error)
    before = saved(api)
    status, payload = apply(api, "form_modify", params)
    assert status == 200 and payload["ok"], payload.get("error")
    assert saved(api)["integrity"]["digest"] != before["integrity"]["digest"]
    assert payload["active_form_id"] == fid
    if command in ("bridge", "merge_edge"):
        assert len(payload["forms"]) == 1


def test_http_brep_face_conversion(api):
    body_id = api("/api/session")[1]["active_body_id"]
    params = {"body_id": body_id, "face_id": 0, "nu": 3, "nv": 4}
    status, payload = apply(api, "form_from_brep_face", params)
    assert status == 200 and len(payload["forms"][-1]["cage"]["faces"]) == 6
    assert_rejected(api, {"action": "apply", "op": "form_from_brep_face", "params": params | {"face_id": 99}},
                    "face sampler: face_uv_grid: face index out of range")


def test_http_convert_undo_redo_roundtrip_recovery(api):
    initial_body = api("/api/session")[1]["active_body_id"]
    fid = cage_form(api, t.form_plane())
    assert_rejected(api, {"action": "apply", "op": "form_to_brep", "params": {"form_id": fid}},
                    "conversion: open form cannot become a solid")
    status, before = apply(api, "form_modify", {"form_id": fid, "command": "thicken", "thickness": .5})
    assert status == 200
    status, converted = apply(api, "form_to_brep", {"form_id": fid})
    assert status == 200 and converted["forms"] == []
    assert len(converted["bodies"]) == 2 and converted["active_body_id"] != initial_body
    assert api("/api/session/undo", {})[1]["forms"] == before["forms"]
    assert api("/api/session/redo", {})[1]["forms"] == []
    document = saved(api)
    assert api("/api/document/open", {"document": document})[0] == 200
    assert saved(api)["integrity"]["digest"] == document["integrity"]["digest"]
    assert apply(api, "form_box")[0] == 200
    assert api("/api/document/recover", {})[0] == 200
    assert saved(api)["integrity"]["digest"] == document["integrity"]["digest"]


def test_http_finish_edit_and_selection_filter(api):
    fid = cage_form(api, box())
    status, finished = apply(api, "form_finish", {"form_id": fid})
    assert status == 200 and finished["forms"][0]["finished"]
    assert_rejected(api, {"action": "apply", "op": "form_finish", "params": {"form_id": "missing"}},
                    "form_finish references missing form id 'missing'")
    assert_rejected(api, {"action": "apply", "op": "form_modify", "params": {"form_id": fid, "command": "smooth", "vertex_ids": [0]}},
                    "finish form: reopen with Edit Form")
    assert apply(api, "form_edit", {"form_id": fid})[1]["forms"][0]["finished"] is False
    assert_rejected(api, {"action": "apply", "op": "form_edit", "params": {"form_id": "missing"}},
                    "form_edit references missing form id 'missing'")
    other = cage_form(api, plane())
    assert other != fid
    before = saved(api)
    status, payload = api("/api/form", {"action": "select", "form_id": fid, "filter": "tspline_body"})
    assert status == 200 and payload["active_form_id"] == fid
    assert saved(api) == before
    body_id = payload["active_body_id"]
    assert_rejected(api, {"action": "select", "form_id": body_id, "filter": "tspline_body"},
                    f"form select: unknown form id {body_id!r}")


def test_http_references_and_sketch_snapshots(api):
    fid = cage_form(api, box())
    for op, params in [
        ("form_from_brep_face", {"body_id": "missing", "face_id": 0}),
        ("form_modify", {"form_id": fid, "command": "pull", "vertex_ids": [0], "body_id": "missing"}),
        ("form_modify", {"form_id": fid, "command": "match", "vertex_ids": [0, 1], "body_id": "missing", "edge_id": 0}),
    ]:
        assert_rejected(api, {"action": "apply", "op": op, "params": params}, f"{op} references missing body id 'missing'")
    before = api("/api/session")[1]["history"]
    status, sketch = api("/api/session/apply", {"op": "sketch"})
    assert status == 200 and sketch["history"][:len(before)] == before
    assert sketch["forms"][0]["id"] == fid
    status, payload = apply(api, "form_sketch_extrude", {"distance": 1})
    assert status == 200, payload.get("error")
    profile = copy.deepcopy(payload["history"][-1]["params"]["profile"])
    assert profile[0] == profile[-1]
    document = saved(api)
    assert api("/api/document/open", {"document": document})[0] == 200
    assert saved(api)["integrity"]["digest"] == document["integrity"]["digest"]
    # An ordinary replacement solid retains work features, not form nodes.
    status, replacement = api("/api/session/apply", {"op": "box"})
    assert status == 200 and not replacement["forms"]
