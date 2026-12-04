"""Supplemental R2 measurements; reuse, rather than copy, the merged recipes."""
from __future__ import annotations

import io
import hashlib
import json
import math
import sys

import numpy as np
import pytest
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.GeomLib import GeomLib_IsPlanarSurface
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

from scripts.phase1 import test_form_f4_rows as f4
from scripts.phase1.test_form_f4_rows import api, http  # noqa: F401
from scripts.phase4.test_tspline_accuracy import project, refine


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


def native_measurements(api, form=None, *, planar_faces=None, sections=None):
    if form is not None:
        f4.apply(api, "form_to_brep", {"form_id": form["id"]})
    status, data = api("/api/step/export", raw_response=True)
    assert status == 200
    reader = STEPControl_Reader()
    assert reader.ReadStream("r2.step", io.BytesIO(data)) == IFSelect_RetDone
    assert reader.TransferRoots() == 1
    shape = reader.OneShape()
    assert not shape.IsNull() and BRepCheck_Analyzer(shape).IsValid()
    if sections is not None:
        for z, radius in sections:
            section = BRepAlgoAPI_Section(shape, gp_Pln(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1)), False)
            section.Build()
            assert section.IsDone()
            explorer = TopExp_Explorer(section.Shape(), TopAbs_EDGE)
            samples = []
            while explorer.More():
                curve = BRepAdaptor_Curve(TopoDS.Edge_s(explorer.Current()))
                for t in np.linspace(curve.FirstParameter(), curve.LastParameter(), 17):
                    p = curve.Value(float(t))
                    assert abs(p.Z()-z) < 1e-6
                    samples.append(math.hypot(p.X(), p.Y()))
                explorer.Next()
            assert len(samples) >= 64
            assert max(abs(r-radius) for r in samples) <= .1
            print("PIPE_OCCT_SECTION " + json.dumps(dict(z=z, minimum=min(samples), maximum=max(samples), target=radius)), file=sys.stderr)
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


def creased_native_recipe(api, finish):
    form = f4.creased_cube(api)
    if finish:
        form = f4.modify(api, form, "edit_form", face_ids=["F_TOP"], translate=[0, 0, 2])
        finished = f4.active(f4.apply(api, "form_finish", {"form_id": form["id"]}))
        assert finished["finished"]
        assert finished["cage"] == form["cage"] | {"finished": True}
        assert finished["mesh"] == form["mesh"]
        assert finished["stats"] == form["stats"]
        form = finished
    volume, bounds = native_measurements(api, form)
    print("R2_NATIVE_READBACK " + json.dumps(dict(finish=finish, occt_bbox=bounds,
          occt_volume=volume)), file=sys.stderr)
    for fixture in (f4.crossed_cube, f4.limit_crossing_form):
        invalid = fixture(api)
        f4.assert_rejected(api, "form_finish" if finish else "form_to_brep", {"form_id": invalid["id"]},
                           error="form: self-intersecting surface")
    return volume, bounds


def test_CMD_SU_FINISH_FORM_r2(api):
    volume, bounds = creased_native_recipe(api, True)
    assert volume == pytest.approx(1200, rel=1e-5)
    f4.assert_bbox(bounds, [[0, 0, 0], [10, 10, 12]], tol=1e-3)


def test_CMD_SU_CONVERT_T_SPLINE_TO_BREP_r2(api):
    volume, bounds = creased_native_recipe(api, False)
    assert volume == pytest.approx(1000, rel=1e-5)
    f4.assert_bbox(bounds, [[0, 0, 0], [10, 10, 10]], tol=1e-3)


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
    params = {"path": [[0, 0, 0], [0, 0, 40], [0, 0, 80]], "sides": 16, "diameters": [8, 12]}
    for diameters, error in (([0, 12], "diameters: must be positive"),
                             ([-8, 12], "diameters: must be positive"),
                             ([8], "diameters: expected one value per path segment"),
                             ([], "diameters: expected one value per path segment")):
        f4.assert_rejected(api, "form_pipe", params | {"diameters": diameters}, error=error)
    for wall in (-1, 0, 4, 5):
        f4.assert_rejected(api, "form_pipe", params | {"thickness": wall}, error=
                           "thickness: must be positive" if wall <= 0 else "thickness: must be less than outer radius")
    variable = f4.create(api, "form_pipe", **params)
    def evaluated_sections(form):
        for z, radius in ((20, 4), (60, 6)):
            samples = [math.hypot(p[0], p[1]) for p in f4.points(form) if abs(p[2]-z) < 1e-8]
            assert len(samples) >= 16
            assert max(abs(r-radius) for r in samples) <= .1
            print("PIPE_EVALUATED_SECTION " + json.dumps(dict(z=z, minimum=min(samples), maximum=max(samples), target=radius)), file=sys.stderr)
    evaluated_sections(variable)
    # Native conversion requires a closed solid; existing Fill Hole controls cap only the remote ends.
    for vertex in (0, next(i for i, p in enumerate(variable["cage"]["vertices"]) if p[2] == 80)):
        variable = f4.modify(api, variable, "fill_hole", boundary_vertex=vertex, mode="quad_fan")
    evaluated_sections(variable)
    native_measurements(api, variable, sections=[(20, 4), (60, 6)])
    assert api("/api/session/undo", {})[0] == 200
    document = api("/api/document/save", {})[1]
    assert '"diameters": [8, 12]' in json.dumps(document)
    status, payload = api("/api/document/open", {"document": document})
    assert status == 200
    reopened = f4.active(payload)
    assert reopened["mesh"] == variable["mesh"]
    assert api("/api/session/replay", {})[0] == 200
    replayed = f4.active(api("/api/session")[1])
    assert replayed["mesh"] == variable["mesh"]
    evaluated_sections(replayed)
    native_measurements(api, replayed, sections=[(20, 4), (60, 6)])


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_ERASE_AND_FILL_r2(api):
    form = f4.open_patch(api)
    def exterior(current):
        _, _, free = triangle_measurements(current)
        ps = f4.points(current)
        assert all(all(abs(ps[i][0]) < 1e-9 for i in edge)
                   or all(abs(ps[i][0]-10) < 1e-9 for i in edge)
                   or all(abs(ps[i][1]) < 1e-9 for i in edge)
                   or all(abs(ps[i][1]-10) < 1e-9 for i in edge) for edge in free), "no interior free edges"
        edges = sorted(tuple(sorted(tuple(round(v, 9) for v in ps[i]) for i in edge)) for edge in free)
        vertices = sorted({point for edge in edges for point in edge})
        return edges, vertices
    original_exterior = exterior(form)
    f4.reject_modify(api, form, "erase_fill", face_ids=[0, 3], mode="fill_star",
                     error="erase_fill: selected union must be a disk")
    edited = f4.modify(api, form, "erase_fill", face_ids=[0, 1], mode="fill_star")
    assert exterior(edited) == original_exterior
    print("ERASE_FILL_BOUNDARY " + json.dumps(dict(before_edges=len(original_exterior[0]), after_edges=len(exterior(edited)[0]),
          before_vertices=len(original_exterior[1]), after_vertices=len(exterior(edited)[1]), interior_free_edges=0,
          every_boundary_position_preserved=True)), file=sys.stderr)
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
    for command in ("crease", "uncrease"):
        for weight in (-1, 2):
            f4.reject_modify(api, form, command, **params, weight=weight, error="weight: must be in [0,1]")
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
    cube = f4.closed_cube(api)
    opened = f4.create(api, "form_from_quad_mesh", vertices=cube["cage"]["vertices"], faces=cube["cage"]["faces"][:-1])
    boundary = f4.topology(opened, closed=False, loops=1)
    removed = f4.element(opened, "edge", list(boundary[0]))
    filled = f4.modify(api, opened, "fill_hole", boundary_edge=removed, mode="fill_star")
    f4.topology(filled, closed=True, loops=0)
    assert removed not in filled["elements"]["edge"]
    f4.reject_modify(api, filled, "fill_hole", boundary_edge=removed, mode="fill_star", error="edge: not found")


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


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_SUBDIVIDE_r2(api):
    def guard(form, command, expected, label, **params):
        def signature():
            session = api("/api/session")[1]
            return hashlib.sha256(json.dumps(session, sort_keys=True, allow_nan=False).encode()).hexdigest()
        api("/api/document/save", {})
        before = signature()
        f4.reject_modify(api, form, command, error=expected, **params)
        assert signature() == before
        print("SUBDIVIDE_LIVE_GUARD " + json.dumps(dict(attempt=label, error=expected, signature=before)), file=sys.stderr)
    form = f4.quad_patch(api)
    for vertices in ([[i, 0, 0] for i in range(4)], [[0, 0, 0] for _ in range(4)]):
        cage = json.loads(json.dumps(form["cage"]))
        cage["vertices"] = vertices
        before = json.dumps(cage, sort_keys=True)
        with pytest.raises(f4.tspline.TSplineError, match="^face: degenerate polygon$"):
            f4.tspline.form_modify(cage, "subdivide", face_ids=[0])
        assert json.dumps(cage, sort_keys=True) == before
    high = [i for i, p in enumerate(form["cage"]["vertices"]) if p[1] == 10]
    guard(form, "edit_form", "face: degenerate polygon", "one-step line", vertex_ids=high, translate=[0, -10, 0])
    # Rigid translation cannot send distinct corners to a common point; scalar zero is the one-step point transform.
    for scale in (0, [0, 0, 0], [1, 0, 1], [0, 1, 1]):
        guard(form, "edit_form", "scale: must be positive", f"zero scale {scale}", face_ids=[0], scale=scale)
    guard(form, "weld", "weld: would break manifoldness", "all corners to point", vertex_ids=[0, 1, 2, 3], tolerance=15)
    for target in ("line", "point"):
        current = f4.quad_patch(api)
        vertices = current["cage"]["vertices"]
        ids = [i for i, p in enumerate(vertices) if p[1] == 10] if target == "line" else [i for i, p in enumerate(vertices) if p != [0, 0, 0]]
        for j, vertex in enumerate(ids):
            p = current["cage"]["vertices"][vertex]
            tr = [0, -p[1], 0] if target == "line" else [-v for v in p]
            if j == 0:
                current = f4.modify(api, current, "edit_form", vertex_ids=[vertex], translate=tr)
                assert len(current["cage"]["faces"][0]) == 4
            else:
                guard(current, "edit_form", "face: degenerate polygon", f"incremental {target}", vertex_ids=[vertex], translate=tr)
                break
    # No attempt can persist a zero-area face; retain the ordinary Subdivide recipe as its valid control.
    subdivided = f4.modify(api, form, "subdivide", face_ids=[0])
    assert len(subdivided["cage"]["faces"]) == 4
    assert triangle_measurements(subdivided)[0] == pytest.approx(100, abs=1e-9)


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_INTERPOLATE_r2(api):
    form = f4.open_patch(api)
    f4.reject_modify(api, form, "interpolate", curve=[[0, 0, 0], [0, 0, 0]],
                     error="path: consecutive points coincide")
    f4.reject_modify(api, form, "interpolate", curve=[[0, 0, 0], [10, 0, 0]],
                     error="interpolate: curve guides are not supported")


def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_FORM_T_SPLINE_MODIFY_PULL_r2(api):
    form = f4.open_patch(api)
    body = api("/api/session")[1]["active_body_id"]
    f4.reject_modify(api, form, "pull", vertex_ids=[0], body_id=body, direction=[0, 0, 0],
                     error="direction: must be nonzero")
    f4.reject_modify(api, form, "pull", vertex_ids=[0], body_id="", error="form_modify references missing body id ''")
    f4.reject_modify(api, form, "pull", vertex_ids=[0], body_id=body, direction=[0, 0, 1],
                     error="pull: directional projection is not supported")


ROW_TESTS = {name.removeprefix("test_").removesuffix("_r2").replace("_", "-"): name
             for name in list(globals()) if name.startswith("test_CMD_")}
