"""Supplemental R2 measurements; reuse, rather than copy, the merged recipes."""
from __future__ import annotations

import io
import json
import math
import sys

import numpy as np
import pytest
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Tool
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.GeomLib import GeomLib_IsPlanarSurface
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS

from scripts.phase1 import test_form_f4_rows as f4
from scripts.phase1.test_form_f4_rows import api, http  # noqa: F401
from scripts.phase4.test_tspline_accuracy import project, reference_volumes, refine


def triangle_measurements(form):
    points = f4.points(form)
    area, volume = [], []
    uses = {}
    ids = form["mesh"]["indices"]
    for i in range(0, len(ids), 3):
        a, b, c = (points[j] for j in ids[i:i+3])
        ab, ac = ([b[k]-a[k] for k in range(3)], [c[k]-a[k] for k in range(3)])
        cross = [ab[1]*ac[2]-ab[2]*ac[1], ab[2]*ac[0]-ab[0]*ac[2], ab[0]*ac[1]-ab[1]*ac[0]]
        area.append(math.sqrt(sum(v*v for v in cross))/2)
        volume.append(sum(a[k]*cross[k] for k in range(3))/6)
        tri = ids[i:i+3]
        for x, y in zip(tri, tri[1:]+tri[:1]):
            uses.setdefault(tuple(sorted((x, y))), []).append((x, y))
    assert all(len(u) in (1, 2) for u in uses.values())
    assert all(len(u) == 1 or u[0] == u[1][::-1] for u in uses.values())
    free = [edge for edge, u in uses.items() if len(u) == 1]
    return math.fsum(area), abs(math.fsum(volume)), free


def planar_recipe(api, name, area, perimeter):
    measured = []

    def observe(path, data=None, **kwargs):
        status, payload = api(path, data, **kwargs)
        if path == "/api/form" and status == 200 and data.get("op"):
            form = f4.active(payload)
            actual_area, volume, free = triangle_measurements(form)
            ps = f4.points(form)
            assert actual_area == pytest.approx(area, abs=1e-9)
            assert volume == pytest.approx(0, abs=1e-9)
            assert sum(math.dist(ps[a], ps[b]) for a, b in free) == pytest.approx(perimeter, abs=1e-9)
            assert free, "uncapped surface, not a solid"
            measured.append(form["id"])
        return status, payload

    getattr(f4, name)(observe)
    assert measured


def test_CMD_SU_FORM_PLANE_r2(api):
    planar_recipe(api, "test_CMD_SU_FORM_PLANE", 100, 40)


def test_CMD_SU_FORM_FACE_r2(api):
    planar_recipe(api, "test_CMD_SU_FORM_FACE", 100, 40)


def test_CMD_SU_T_SPLINE_FROM_SKETCH_EXTRUDE_r2(api):
    planar_recipe(api, "test_CMD_SU_T_SPLINE_FROM_SKETCH_EXTRUDE", 200, 60)


def test_CMD_SU_T_SPLINE_FROM_SKETCH_LOFT_r2(api):
    planar_recipe(api, "test_CMD_SU_T_SPLINE_FROM_SKETCH_LOFT", 100, 40)


def test_CMD_SU_T_SPLINE_FROM_SKETCH_SWEEP_r2(api):
    planar_recipe(api, "test_CMD_SU_T_SPLINE_FROM_SKETCH_SWEEP", 20, 24)


def native_measurements(api, form=None, *, planar_faces=None):
    if form is not None:
        f4.apply(api, "form_to_brep", {"form_id": form["id"]})
    status, data = api("/api/step/export", raw_response=True)
    assert status == 200
    reader = STEPControl_Reader()
    assert reader.ReadStream("r2.step", io.BytesIO(data)) == IFSelect_RetDone
    assert reader.TransferRoots() == 1
    shape = reader.OneShape()
    assert not shape.IsNull() and BRepCheck_Analyzer(shape).IsValid()
    solids = TopExp_Explorer(shape, TopAbs_SOLID)
    assert solids.More()
    solids.Next()
    assert not solids.More(), "exactly one native solid"
    shells = TopExp_Explorer(shape, TopAbs_SHELL)
    assert shells.More()
    while shells.More():
        assert BRep_Tool.IsClosed_s(TopoDS.Shell_s(shells.Current()))
        shells.Next()
    if planar_faces is not None:
        faces = TopExp_Explorer(shape, TopAbs_FACE)
        count = 0
        while faces.More():
            surface = BRep_Tool.Surface_s(TopoDS.Face_s(faces.Current()))
            assert GeomLib_IsPlanarSurface(surface, 1e-6).IsPlanar()
            count += 1
            faces.Next()
        assert count == planar_faces
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, bounds, False, False)
    values = bounds.Get()
    return props.Mass(), [list(values[:3]), list(values[3:])]


def uncreased_native_recipe(api, finish):
    form = f4.closed_cube(api)
    assert not form["cage"]["creases"]
    if finish:
        form = f4.modify(api, form, "edit_form", face_ids=["F_TOP"], translate=[0, 0, 2])
        finished = f4.active(f4.apply(api, "form_finish", {"form_id": form["id"]}))
        assert finished["finished"]
        assert finished["cage"] == form["cage"] | {"finished": True}
        assert finished["mesh"] == form["mesh"]
        assert finished["stats"] == form["stats"]
        form = finished
    reference = reference_volumes(form["cage"], levels=(4, 7, 8))
    assert abs(reference[8]-reference[7])/reference[8] < .0001
    assert reference[4] == pytest.approx(form["stats"]["limit_volume"], rel=1e-12)
    volume, bounds = native_measurements(api, form)
    assert abs(volume-reference[8])/reference[8] < .001
    f4.assert_bbox(bounds, form["stats"]["bbox"], tol=1e-3)
    print("R2_NATIVE_READBACK " + json.dumps(dict(finish=finish, occt_bbox=bounds,
          occt_volume=volume, independent_limit_volumes=reference)), file=sys.stderr)
    invalid = f4.crossed_cube(api)
    f4.assert_rejected(api, "form_finish" if finish else "form_to_brep", {"form_id": invalid["id"]},
                       error="form: self-intersecting surface")


def test_CMD_SU_FINISH_FORM_r2(api):
    uncreased_native_recipe(api, True)


def test_CMD_SU_CONVERT_T_SPLINE_TO_BREP_r2(api):
    uncreased_native_recipe(api, False)


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_THICKEN_r2(api):
    form = f4.quad_patch(api)
    f4.reject_modify(api, form, "thicken", thickness=0, error="thickness: must be finite and nonzero")
    solid = f4.modify(api, form, "thicken", thickness=2, preserve_boundary=True)
    area, volume, free = triangle_measurements(solid)
    assert not free
    assert area == pytest.approx(280, abs=1e-9)
    assert volume == pytest.approx(200, abs=1e-9)
    ps = f4.points(solid)
    bottom, top = ([p for p in ps if abs(p[2]-z) < 1e-9] for z in (0, 2))
    assert bottom and top
    assert min(math.dist(a, b) for a in bottom for b in top) == pytest.approx(2, abs=1e-9)
    volume, bounds = native_measurements(api, solid)
    assert volume == pytest.approx(200, rel=1e-5)
    f4.assert_bbox(bounds, [[0, 0, 0], [10, 10, 2]], tol=1e-3)


def test_CMD_SU_FORM_PIPE_r2(api):
    measured = []

    def observe(path, data=None, **kwargs):
        status, payload = api(path, data, **kwargs)
        if path == "/api/form" and status == 200 and data.get("op") == "form_pipe":
            form = f4.active(payload)
            _, _, free = triangle_measurements(form)
            ps = f4.points(form)
            ends = []
            for z in (0, 10):
                vertices = {i for a, b in free for i in (a, b) if abs(ps[i][2]-z) < 1e-9}
                assert vertices
                assert all(a in vertices and b in vertices for a, b in free if a in vertices or b in vertices)
                diameter = max(math.dist(ps[a], ps[b]) for a in vertices for b in vertices)
                assert diameter == pytest.approx(2*data["params"]["radius"], abs=.1)
                ends.append(vertices)
            assert ends[0].isdisjoint(ends[1])
            assert min(ps[i][2] for i in ends[1])-max(ps[i][2] for i in ends[0]) == 10
            assert len(ends[0] | ends[1]) == len({i for edge in free for i in edge})
            measured.append(data["params"]["radius"])
        return status, payload

    f4.test_CMD_SU_FORM_PIPE(observe)
    assert measured == [3, 4]
    f4.assert_rejected(api, "form_pipe", {"path": [[0, 0, 0], [0, 0, 0]], "radius": 3},
                       error="path: consecutive points coincide")


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_ERASE_AND_FILL_r2(api):
    form = f4.open_patch(api)
    f4.reject_modify(api, form, "erase_fill", face_ids=[0, 3], mode="fill_star",
                     error="erase_fill: selected union must be a disk")
    edited = f4.modify(api, form, "erase_fill", face_ids=[0, 1], mode="fill_star")
    area, volume, free = triangle_measurements(edited)
    assert area == pytest.approx(100, abs=1e-9)
    assert volume == pytest.approx(0, abs=1e-9)
    assert free, "the fixed exterior of open_patch remains open"
    ps = f4.points(edited)
    assert sum(math.dist(ps[a], ps[b]) for a, b in free) == pytest.approx(40, abs=1e-9)


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_MERGE_EDGE_r2(api):
    first = f4.quad_patch(api)
    second = f4.create(api, "form_plane", origin=[10.01, 0, 0], length=10, width=10)
    stale = [f4.element(second, "vertex", i) for i in (0, 2)]
    changed = f4.modify(api, second, "subdivide", face_ids=[0])
    f4.reject_modify(api, first, "merge_edge", form_id_b=changed["id"], chain_a=[1, 3], chain_b=stale,
                     error="vertex selection: index out of range")
    f4.reject_modify(api, first, "merge_edge", form_id_b=changed["id"], chain_a=[1, 3], chain_b=[0, 1, 2],
                     error="boundary: expected consecutive boundary chain")
    second = f4.create(api, "form_plane", origin=[10.01, 0, 0], length=10, width=10)
    edited = f4.modify(api, first, "merge_edge", form_id_b=second["id"], chain_a=[1, 3], chain_b=[0, 2])
    area, _, _ = triangle_measurements(edited)
    assert area == pytest.approx(200.1, abs=1e-9)
    common = [edge for edge, uses in f4.edges(edited["cage"]).items() if len(uses) == 2]
    assert len(common) == 1
    assert [edited["cage"]["vertices"][i] for i in common[0]] == [[10.01, 0, 0], [10.01, 10, 0]]
    chain, uses = f4.evaluated_chain(edited, list(common[0]))
    assert all(len(uses[tuple(sorted(e))]) == 2 for e in zip(chain, chain[1:]))
    ps = [f4.points(edited)[i] for i in chain]
    assert all(10 <= p[0] <= 10.01 and p[2] == 0 for p in ps)
    assert ps[0][1] == 0 and ps[-1][1] == 10


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_CREASE_UNCREASE_r2(api):
    form = f4.closed_cube(api)
    params = {"edges": [f4.element(form, "edge", [0, 1])]}
    f4.reject_modify(api, form, "crease", edges=["E99"], error="edge: not found")
    before = f4.curvature_proxy(form, [0, 1])
    sharp = f4.modify(api, form, "crease", **params)
    after = f4.curvature_proxy(sharp, [0, 1])
    assert after != pytest.approx(before, abs=1e-9)
    document = api("/api/document/save", {})[1]
    status, payload = api("/api/document/open", {"document": document})
    assert status == 200
    assert f4.curvature_proxy(f4.active(payload), [0, 1]) == pytest.approx(after, abs=1e-12)
    restored = f4.modify(api, sharp, "uncrease", **params)
    assert f4.curvature_proxy(restored, [0, 1]) == pytest.approx(before, abs=1e-12)
    assert restored["mesh"] == form["mesh"]


def test_CMD_SU_FORM_BOX_r2(api):
    measured = []

    def observe(path, data=None, **kwargs):
        status, payload = api(path, data, **kwargs)
        if path == "/api/form" and status == 200 and data.get("op") == "form_to_brep":
            volume, bounds = native_measurements(api, planar_faces=6)
            assert volume == pytest.approx(6000, rel=1e-5)
            f4.assert_bbox(bounds, [[0, 0, 0], [10, 20, 30]], tol=1e-3)
            measured.append(volume)
        return status, payload

    f4.test_CMD_SU_FORM_BOX(observe)
    assert len(measured) == 1


def test_CMD_SU_CONVERT_QUAD_MESH_TO_T_SPLINE_r2(api):
    planar_recipe(api, "test_CMD_SU_CONVERT_QUAD_MESH_TO_T_SPLINE", 100, 40)


def test_CMD_SU_CONVERT_BREP_FACE_TO_T_SPLINE_r2(api):
    measured = []

    def observe(path, data=None, **kwargs):
        status, payload = api(path, data, **kwargs)
        if not measured and path == "/api/form" and status == 200 and data.get("op") == "form_from_brep_face":
            form = f4.active(payload)
            area, volume, free = triangle_measurements(form)
            ps = f4.points(form)
            assert area == pytest.approx(50, abs=1e-9)
            assert volume == pytest.approx(0, abs=1e-9)
            assert sum(math.dist(ps[a], ps[b]) for a, b in free) == pytest.approx(20+math.sqrt(200), abs=1e-9)
            measured.append(area)
        return status, payload

    f4.test_CMD_SU_CONVERT_BREP_FACE_TO_T_SPLINE(observe)
    assert len(measured) == 1


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_FILL_HOLE_r2(api):
    original, measured = [], []

    def observe(path, data=None, **kwargs):
        status, payload = api(path, data, **kwargs)
        if path == "/api/form" and status == 200:
            if data.get("op") == "form_box":
                original.append(f4.active(payload)["cage"])
            if data.get("op") == "form_modify" and data["params"]["command"] == "fill_hole":
                source = original[0]
                vertices = np.array(source["vertices"], dtype=float)
                faces = np.array(source["faces"], dtype=np.int64)
                creases = np.array(source["creases"], dtype=np.int64).reshape(-1, 2)
                for _ in range(2):
                    vertices, faces, creases = refine(vertices, faces, creases)
                expected = project(vertices, faces, creases)
                actual = np.array(f4.points(f4.active(payload)))
                distances = np.linalg.norm(actual[:, None, :]-expected[None, :, :], axis=2)
                assert len(actual) == len(expected)
                assert distances.min(axis=0).max() <= 1e-9
                assert distances.min(axis=1).max() <= 1e-9
                measured.append(len(actual))
        return status, payload

    f4.test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_FILL_HOLE(observe)
    assert measured


def tube_recipe(api, name, op):
    measured = []

    def observe(path, data=None, **kwargs):
        status, payload = api(path, data, **kwargs)
        if path == "/api/form" and status == 200 and data.get("op") == op:
            form = f4.active(payload)
            _, _, free = triangle_measurements(form)
            ps = f4.points(form)
            ends = []
            for z in (0, 10):
                boundary = [(a, b) for a, b in free if abs(ps[a][2]-z) < 1e-9 and abs(ps[b][2]-z) < 1e-9]
                vertices = {i for edge in boundary for i in edge}
                adjacency = {i: {b if a == i else a for a, b in boundary if i in (a, b)} for i in vertices}
                assert adjacency and all(len(ns) == 2 for ns in adjacency.values())
                seen, pending = set(), [next(iter(vertices))]
                while pending:
                    i = pending.pop()
                    if i not in seen:
                        seen.add(i)
                        pending.extend(adjacency[i]-seen)
                assert seen == vertices, "each end is one connected cycle"
                assert all(abs(math.hypot(ps[i][0], ps[i][1])-5) <= .1 for i in vertices)
                ends.append(vertices)
            assert ends[0].isdisjoint(ends[1])
            assert ends[0] | ends[1] == {i for edge in free for i in edge}
            assert max(ps[i][2] for i in ends[1])-min(ps[i][2] for i in ends[0]) == 10
            measured.append(form["id"])
        return status, payload

    getattr(f4, name)(observe)
    assert len(measured) == 1


def test_CMD_SU_FORM_CYLINDER_r2(api):
    tube_recipe(api, "test_CMD_SU_FORM_CYLINDER", "form_cylinder")


def test_CMD_SU_T_SPLINE_FROM_SKETCH_REVOLVE_r2(api):
    tube_recipe(api, "test_CMD_SU_T_SPLINE_FROM_SKETCH_REVOLVE", "form_sketch_revolve")


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_BEVEL_EDGE_r2(api):
    invalid = f4.crossed_cube(api)
    f4.reject_modify(api, invalid, "bevel_edge", edges=[[0, 1]], position=.1, edge_count=2,
                     error="form: self-intersecting surface")
    form = f4.closed_cube(api)
    f4.reject_modify(api, form, "bevel_edge", edges=[[0, 1]], position=.5, edge_count=2,
                     error="width: must be in (0,0.5)")
    edited = f4.modify(api, form, "bevel_edge", edges=[[0, 1]], position=.1, edge_count=2)
    area, volume, free = triangle_measurements(edited)
    assert area > 0 and volume > 0 and not free


ROW_TESTS = {name.removeprefix("test_").removesuffix("_r2").replace("_", "-"): name
             for name in list(globals()) if name.startswith("test_CMD_")}
