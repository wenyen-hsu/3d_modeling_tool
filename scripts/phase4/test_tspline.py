"""Core form commands, subdivision invariants, and native conversion contracts."""

import copy
import hashlib
import json
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.phase0 import safe
from scripts.phase4 import tspline as t


PROFILE = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 0]]


def test_pipe_segment_diameters_and_uniform_byte_compatibility():
    path = [[0, 0, 0], [0, 0, 40], [0, 0, 80]]
    uniform = t.form_pipe(path, radius=3, sides=16)
    encoded = json.dumps(uniform, sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(encoded).hexdigest() == "793d45725a1782279647ac9fa3b892235323525012f04fc48fe0ec2556f21b05"
    assert t.form_pipe(path, radius=3, sides=16, diameters=None) == uniform
    before = copy.deepcopy(path)
    cage = t.form_pipe(path, sides=16, diameters=[8, 12])
    points = t.display_mesh(cage)["positions"]
    for z, radius in ((20, 4), (60, 6)):
        samples = [math.hypot(points[i], points[i+1]) for i in range(0, len(points), 3) if abs(points[i+2]-z) < 1e-8]
        assert len(samples) >= 16 and max(abs(r-radius) for r in samples) < .1
    for diameters, error in (([], "diameters: expected one value per path segment"),
                             ([8], "diameters: expected one value per path segment"),
                             ([0, 12], "diameters: must be positive"),
                             ([-8, 12], "diameters: must be positive")):
        with pytest.raises(t.TSplineError, match="^"+error+"$"):
            t.form_pipe(path, sides=16, diameters=diameters)
    assert t.stats(t.form_pipe(path, sides=8, diameters=[8, 12], thickness=.5))["closed"]
    for wall in (-1, 0, 4, 5):
        with pytest.raises(t.TSplineError, match="thickness: must be positive" if wall <= 0 else "thickness: must be less than outer radius"):
            t.form_pipe(path, diameters=[8, 12], thickness=wall)
    assert path == before


def test_legacy_parameter_validation_does_not_mutate_cages():
    cage = t.form_box()
    sharp = t.form_modify(cage, "crease", edges=[[0, 1]], weight=1)
    assert [0, 1] in sharp["creases"]
    assert [0, 1] not in t.form_modify(sharp, "uncrease", edges=[[0, 1]], weight=0)["creases"]
    for command, params, error in (
        ("crease", dict(edges=[[0, 1]], weight=""), "weight: must be in [0,1]"),
        ("uncrease", dict(edges=[[0, 1]], weight=2), "weight: must be in [0,1]"),
        ("crease", dict(edges=[[0, 1]], weight=.5), "weight: must match binary crease operation"),
        ("interpolate", dict(curve=[]), "path: requires at least two points"),
        ("interpolate", dict(curve=[[0, 0, 0], [0, 0, 0]]), "path: consecutive points coincide"),
        ("interpolate", dict(curve=[[0, 0, 0], [1, 0, 0]]), "interpolate: curve guides are not supported"),
        ("pull", dict(direction=[0, 0, 0]), "direction: must be nonzero"),
        ("pull", dict(direction=[0, 0, 1]), "pull: directional projection is not supported"),
    ):
        before = copy.deepcopy(cage)
        with pytest.raises(t.TSplineError) as exc:
            t.form_modify(cage, command, **params)
        assert str(exc.value) == error
        assert cage == before
REVOLVE_PROFILE = [[2, 0, 0], [3, 0, 0], [3, 0, 1], [2, 0, 1], [2, 0, 0]]


@pytest.mark.parametrize("other,intersects", [
    ([[.2, .2, -1], [.2, .2, 1], [.8, .2, 0]], True),
    ([[.2, .2, 0], [.8, .2, 0], [.2, .8, 0]], True),
    ([[2, 2, 0], [3, 2, 0], [2, 3, 0]], False),
    ([[0, 0, 1e-5], [1, 0, 1e-5], [0, 1, 1e-5]], False),
])
def test_evaluated_triangle_intersection(other, intersects):
    positions = [[0, 0, 0], [1, 0, 0], [0, 1, 0]]+other
    mesh = {"positions": sum(positions, []), "indices": [0, 1, 2, 3, 4, 5]}
    assert (t._mesh_intersection(mesh) is not None) == intersects


def test_intersection_ignores_shared_vertices_and_empty_mesh():
    assert t._mesh_intersection({"positions": [], "indices": []}) is None
    mesh = {"positions": [0, 0, 0, 1, 0, 0, 0, 1, 0, .2, .2, -1, .2, .2, 1],
            "indices": [0, 1, 2, 0, 3, 4]}
    assert t._mesh_intersection(mesh) is None


CREATES = [
    (t.form_box, {}, {"length": 0}, "length: must be positive"),
    (t.form_cylinder, {}, {"sides": 2}, "sides: integer 3..128 required"),
    (t.form_sphere, {}, {"latitude": 1}, "latitude: integer 2..128 required"),
    (t.form_torus, {}, {"major_radius": .1}, "torus: major_radius must exceed minor_radius"),
    (t.form_plane, {}, {"divisions": [0, 1]}, "divisions: integer 1..32 required"),
    (t.form_quadball, {}, {"radius": -1}, "radius: must be positive"),
    (t.form_pipe, {"path": [[0, 0, 0], [0, 0, 1], [1, 0, 2]]}, {"path": [[0, 0, 0]]}, "path: requires at least two points"),
    (t.form_face, {"points": PROFILE[:-1]}, {"points": [[0, 0, 0]]*3}, "face: degenerate polygon"),
    (t.form_sketch_extrude, {"profile": PROFILE}, {"profile": PROFILE[:-1]}, "profile: requires a closed profile"),
    (t.form_sketch_revolve, {"profile": REVOLVE_PROFILE}, {"axis_dir": [0, 0, 0]}, "direction: must be nonzero"),
    (t.form_sketch_loft, {"profile": PROFILE}, {"scale": 0}, "scale: must be positive"),
    (t.form_sketch_sweep, {"profile": PROFILE, "path": [[0, 0, 0], [0, 0, 1]]}, {"path": []}, "path: requires at least two points"),
    (t.form_from_quad_mesh, {"vertices": PROFILE[:-1], "faces": [[0, 1, 2, 3]]}, {"faces": [[0, 1, 2]]}, "quad mesh: all faces must be quads"),
    (t.form_from_brep_face, {"body": None, "face_id": 0, "nu": 2, "nv": 2,
                             "sampler": lambda *_: [[[0, 0, 0], [0, 1, 0]], [[1, 0, 0], [1, 1, 0]]]},
     {"nu": 1}, "nu: integer 2..32 required"),
]


@pytest.mark.parametrize("create,valid,invalid,error", CREATES, ids=[x[0].__name__ for x in CREATES])
def test_creation_commands(create, valid, invalid, error):
    a, b = create(**valid), create(**valid)
    assert t.validate(a) == a
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    assert t.validate(json.loads(json.dumps(a))) == a
    with pytest.raises(t.TSplineError) as exc:
        create(**(valid | invalid))
    assert error in str(exc.value)


def test_bevel_rejects_self_intersecting_result_without_mutation():
    cube = t.form_box(length=10, width=10, height=10)
    crossed = t.form_modify(cube, "edit_form", vertex_ids=[cube["vertices"].index([10, 10, 10])],
                            translate=[-7, -7, -15])
    before = json.dumps(crossed, sort_keys=True)
    with pytest.raises(t.TSplineError, match="^form: self-intersecting surface$"):
        t.form_modify(crossed, "bevel_edge", edges=[[0, 1]], position=.1, edge_count=2)
    assert json.dumps(crossed, sort_keys=True) == before
    with pytest.raises(t.TSplineError, match="^edges: selection required$"):
        t.form_modify(crossed, "bevel_edge", edges=[], position=.1, edge_count=2)
    assert json.dumps(crossed, sort_keys=True) == before


def box():
    return t.form_box()


def plane():
    return t.form_plane(divisions=(2, 2))


def pipe():
    return t.form_pipe([[0, 0, 0], [0, 0, 1]], sides=4)


def cut_box():
    c = box()
    c["faces"].pop()
    return t.validate(c)


def bridge_other():
    return t.form_face([[0, 0, 1], [0, 1, 1], [1, 1, 1], [1, 0, 1]])


def two_planes():
    return t.form_plane()


MODIFIES = [
    ("edit_form", box, {"vertex_ids": [0], "translate": [1, 0, 0]}, {"vertex_ids": [99]}, "vertex selection: index out of range"),
    ("insert_edge", box, {"edge": [0, 1], "t": .5}, {"t": 1}, "t: must be in (0,1)"),
    ("insert_point", box, {"edge": [0, 1], "t": .5}, {"t": 0}, "t: must be in (0,1)"),
    ("subdivide", box, {"face_ids": [0]}, {"face_ids": [99]}, "face selection: index out of range"),
    ("bevel_edge", box, {"edges": [[0, 1]], "width": .1}, {"width": .5}, "width: must be in (0,0.5)"),
    ("bridge", two_planes, {"loop_a": [0, 1, 3, 2], "loop_b": [0, 3, 2, 1], "other": bridge_other(), "segments": 2}, {"segments": 0}, "segments: integer 1..32 required"),
    ("crease", box, {"edges": [[0, 1]]}, {"edges": [[0, 99]]}, "edge: not found"),
    ("uncrease", lambda: t.form_modify(box(), "crease", edges=[[0, 1]]), {"edges": [[0, 1]]}, {"edges": []}, "edges: selection required"),
    ("cylindrify", lambda: t.form_cylinder(sides=4), {"vertex_ids": [0, 1, 2, 3], "radius": 2}, {"radius": 0}, "radius: must be positive"),
    ("edit_by_curve", plane, {"vertex_ids": [0, 1, 2], "curve": [[0, 0, .2], [1, 0, .2]], "falloff": .2}, {"falloff": 2}, "falloff: must be in [0,1]"),
    ("erase_fill", box, {"face_ids": [0]}, {"face_ids": list(range(6))}, "erase_fill: selected union must be a disk"),
    ("fill_hole", cut_box, {"boundary_vertex": 6}, {"mode": "bad"}, "fill_hole: mode must be single or quad_fan"),
    ("flatten", plane, {"vertex_ids": [0, 1, 2, 3, 4, 5, 6, 7, 8]}, {"vertex_ids": [0, 1]}, "vertex selection: requires at least 3"),
    ("freeze", box, {"face_ids": [0]}, {"vertex_ids": [99]}, "vertex selection: index out of range"),
    ("unfreeze", lambda: t.form_modify(box(), "freeze", vertex_ids=[0]), {"vertex_ids": [0]}, {"vertex_ids": []}, "vertex selection: requires at least 1"),
    ("interpolate", box, {"iterations": 3}, {"iterations": 0}, "iterations: integer 1..100 required"),
    ("match", two_planes, {"vertex_ids": [0, 1], "body_id": 1, "edge_id": 0, "edge_sampler": lambda *_: [[0, 0, .1], [1, 0, .1]]}, {"edge_sampler": None}, "match: edge sampler required"),
    ("merge_edge", two_planes, {"chain_a": [1, 3], "chain_b": [0, 2], "other": t.form_plane(origin=(1, 0, 0))}, {"chain_b": [0, 1, 3]}, "boundary: chain lengths must match"),
    ("pull", box, {"vertex_ids": [0], "body_id": 1, "projector": lambda _, pts: [[p[0]-.1, p[1], p[2]] for p in pts]}, {"projector": None}, "pull: surface projector required"),
    ("slide_edge", lambda: t.form_plane(divisions=(3, 2)), {"edge": [5, 6], "t": .2}, {"t": 1}, "t: must be in (-1,1)"),
    ("smooth", box, {"vertex_ids": [0], "factor": .2, "iterations": 2}, {"factor": 0}, "factor: must be in (0,1]"),
    ("straighten", plane, {"vertex_ids": [0, 1, 2]}, {"vertex_ids": [0, 1]}, "vertex selection: requires at least 3"),
    ("thicken", plane, {"thickness": .5}, {"thickness": 0}, "thickness: must be finite and nonzero"),
    ("unweld", lambda: t.form_plane(divisions=(2, 1)), {"edges": [[1, 4]]}, {"edges": [[0, 1]]}, "unweld: requires interior edges"),
    ("weld", two_planes, {"vertex_ids": [0, 1], "tolerance": 2}, {"tolerance": .1}, "weld: vertices exceed tolerance"),
]


@pytest.mark.parametrize("command,factory,valid,invalid,error", MODIFIES, ids=[x[0] for x in MODIFIES])
def test_modify_commands(command, factory, valid, invalid, error):
    c = factory()
    before = copy.deepcopy(c)
    result = t.form_modify(c, command, **valid)
    assert t.validate(result)["faces"] == result["faces"]
    assert c == before
    assert json.dumps(result, sort_keys=True) == json.dumps(t.form_modify(c, command, **valid), sort_keys=True)
    with pytest.raises(t.TSplineError) as exc:
        t.form_modify(c, command, **(valid | invalid))
    assert error in str(exc.value)
    assert c == before


def test_finish_and_reopen():
    c = box()
    done = t.form_finish(c)
    assert done["finished"] and not c["finished"]
    with pytest.raises(t.TSplineError, match="finish form: reopen with Edit Form"):
        t.form_modify(done, "edit_form", vertex_ids=[0])
    assert not t.form_edit(done)["finished"]
    for operation in (t.form_finish, t.form_edit):
        with pytest.raises(t.TSplineError, match="cage: requires 1..4000 vertices"):
            operation({})


@pytest.mark.parametrize("change,error", [
    ({"vertices": [[float("nan"), 0, 0]]}, "point: coordinates must be finite"),
    ({"faces": [[0, 1, 99]]}, "face: index out of range"),
    ({"faces": [[0, 1, 1]]}, "face: requires at least three distinct indices"),
    ({"faces": [[0, 1, 3, 2], [0, 1, 3, 2]]}, "cage: inconsistent orientation"),
    ({"frozen": [99]}, "frozen: index out of range"),
    ({"creases": [[0, 99]]}, "crease: edge not found"),
])
def test_validation(change, error):
    with pytest.raises(t.TSplineError) as exc:
        t.validate(t.form_plane() | change)
    assert error in str(exc.value)


def test_empty_and_nonmanifold():
    with pytest.raises(t.TSplineError, match="cage: requires 1..4000 vertices"):
        t.form_from_quad_mesh([], [])
    c = t.form_plane()
    c["faces"] *= 3
    with pytest.raises(t.TSplineError, match="cage: nonmanifold edge"):
        t.validate(c)
    c = t.form_plane()
    c["vertices"].append([4, 4, 4])
    with pytest.raises(t.TSplineError, match="cage: unused vertices"):
        t.validate(c)


def test_frozen_atomic_and_finished():
    c = t.form_modify(box(), "freeze", vertex_ids=[0])
    before = copy.deepcopy(c)
    with pytest.raises(t.TSplineError, match="frozen vertex cannot move"):
        t.form_modify(c, "edit_form", vertex_ids=[0], translate=[1, 0, 0])
    assert c == before
    with pytest.raises(t.TSplineError, match="modify: unknown command bogus"):
        t.form_modify(box(), "bogus")


def test_subdivision_symmetry_and_bounds():
    c = t.form_box(origin=(-1, -1, -1), length=2, width=2, height=2)
    mesh = t.display_mesh(c)
    pts = [mesh["positions"][i:i+3] for i in range(0, len(mesh["positions"]), 3)]
    assert all(-1 <= x <= 1 for p in pts for x in p)
    rounded = {tuple(round(x, 9) for x in p) for p in pts}
    assert all(tuple(round(-x, 9) for x in p) in rounded for p in pts)
    assert t.stats(c)["closed"]
    assert t.stats(c)["limit_area"] > 0
    assert len(t.subdivide(c)["faces"]) == 24
    assert t.stats(t.form_plane())["limit_volume"] is None
    assert t.stats(t.form_plane())["bbox"] == [[0, 0, 0], [1, 1, 0]]


def test_crease_and_boundary_masks():
    c = box()
    c["creases"] = [list(e) for e in t._edges(c["faces"])]
    refined = t.subdivide(c)
    assert refined["vertices"][:8] == c["vertices"]
    assert t.limit_positions(c) == c["vertices"]
    plane = t.form_plane(divisions=(2, 2))
    plane["vertices"][1][1] = -.2
    limit = t.limit_positions(plane)
    assert limit[0] == plane["vertices"][0]
    assert limit[1] == pytest.approx([.5, -.8/6, 0])
    assert t.stats(t.form_quadball(divisions=6))["limit_volume"] == pytest.approx(4*math.pi/3, rel=.08)


def test_interpolation_residual_and_point_insertion():
    c = box()
    a, b = {}, {}
    t.form_modify(c, "interpolate", iterations=1, report=a)
    result = t.form_modify(c, "interpolate", iterations=8, report=b)
    assert b["residual"] < a["residual"]
    assert t.validate(result) == result
    inserted = t.form_modify(c, "insert_point", edge=[0, 1], t=.25)
    assert sum(len(f) == 5 for f in inserted["faces"]) == 2
    assert t.stats(inserted)["closed"]


@pytest.mark.parametrize("factory", [box, lambda: t.form_quadball(divisions=2), t.form_torus,
                                    t.form_cylinder, lambda: t.form_modify(t.form_plane(), "thicken", thickness=.5)],
                         ids=["box", "quadball", "torus", "cylinder", "thickened-plane"])
def test_native_conversion(factory):
    c = factory()
    before = copy.deepcopy(c)
    solid = t.form_to_brep(c, converter=safe.tspline_patches_to_solid)
    assert solid.backend == "occt" and solid.is_manifold_solid()
    assert solid.volume() == pytest.approx(t.stats(c)["limit_volume"], rel=.01)
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    exp = TopExp_Explorer(solid.raw, TopAbs_FACE)
    count = 0
    while exp.More():
        count += 1
        exp.Next()
    assert count == len(c["faces"])
    assert c == before


def test_open_conversion_and_grids():
    with pytest.raises(t.TSplineError, match="conversion: open form cannot become a solid"):
        t.form_to_brep(t.form_plane(), converter=safe.tspline_patches_to_solid)
    grids = t.limit_grids(box())
    assert len(grids) == 6 and all(len(g) == 9 and all(len(row) == 9 for row in g) for g in grids)
    with pytest.raises(safe.KernelAssertError, match="open form cannot become a solid"):
        safe.tspline_patches_to_solid(grids, closed=False)
    with pytest.raises(safe.KernelAssertError, match="grids required"):
        safe.tspline_patches_to_solid([], closed=True)
    with pytest.raises(safe.KernelAssertError, match="square grids of size >=4 required"):
        safe.tspline_patches_to_solid([[[[0, 0, 0]]]], closed=True)
    assert len(t.limit_grids(t.form_sphere())) == sum(map(len, t.form_sphere()["faces"]))
    with pytest.raises(safe.KernelAssertError, match="tolerance must be positive"):
        safe.tspline_patches_to_solid(grids, closed=True, tolerance=0)


def test_native_sampling():
    body = safe.box(length=2, width=3, height=4)
    assert body.backend == "occt"
    grid = safe.face_uv_grid(body, 0, 4, 5)
    assert len(grid) == 4 and all(len(row) == 5 for row in grid)
    cage = t.form_from_brep_face(body, 0, 4, 5, sampler=safe.face_uv_grid)
    assert len(cage["faces"]) == 12
    points = safe.closest_points_on_body(body, [[-1, 1, 1], [1, 1, 1]])
    assert points[0] == pytest.approx([0, 1, 1])
    assert min(abs(x) for x in points[1]) == pytest.approx(0)
    assert safe.closest_points_on_body(body, []) == []
    edge = safe.edge_polyline(body, 0, 5)
    distances = [math.dist(a, b) for a, b in zip(edge, edge[1:])]
    assert distances == pytest.approx([distances[0]]*4)
    for fn, args, error in [
        (safe.face_uv_grid, (body, 99, 4, 4), "face index out of range"),
        (safe.face_uv_grid, (body, 0, 1, 4), "sample counts must be integers"),
        (safe.closest_points_on_body, (body, [[math.inf, 0, 0]]), "finite 3D points required"),
        (safe.edge_polyline, (body, 99, 5), "edge index out of range"),
        (safe.edge_polyline, (body, 0, 1), "count must be an integer"),
    ]:
        with pytest.raises(safe.KernelAssertError) as exc:
            fn(*args)
        assert error in str(exc.value)


def test_selection_transform_and_freeze():
    c = t.form_plane()
    a = t.form_modify(c, "edit_form", edges=[[0, 1]], translate=[0, 0, 1],
                      rotate_deg=90, axis_dir=[0, 0, 1], scale=2)
    assert a["vertices"][0] == pytest.approx([0, 0, 1])
    assert a["vertices"][1] == pytest.approx([0, 2, 1])
    assert a["vertices"][2:] == c["vertices"][2:]
    frozen = t.form_modify(c, "freeze", face_ids=[0])
    assert frozen["frozen"] == [0, 1, 2, 3]
    unfrozen = t.form_modify(frozen, "unfreeze", face_ids=[0])
    assert unfrozen == c


def test_topology_changes_and_locality():
    c = box()
    assert len(t.form_modify(c, "insert_edge", edge=[0, 1], t=.25)["faces"]) == 10
    assert len(t.form_modify(c, "subdivide", face_ids=[0])["faces"]) == 9
    beveled = t.form_modify(c, "bevel_edge", edges=[[0, 1]], width=.1)
    assert t.stats(beveled, level=1)["closed"]
    cut = cut_box()
    for mode in ("single", "quad_fan"):
        filled = t.form_modify(cut, "fill_hole", boundary_vertex=6, mode=mode)
        assert t.stats(filled, level=1)["closed"]
    c = t.form_plane(divisions=(3, 2))
    slid = t.form_modify(c, "slide_edge", edge=[5, 6], t=.25)
    assert slid["vertices"][:4] == c["vertices"][:4]
    assert slid["vertices"][8:] == c["vertices"][8:]
    assert all(slid["vertices"][i][1] == pytest.approx(.625) for i in range(4, 8))
    c = t.form_plane(divisions=(2, 1))
    cut = t.form_modify(c, "unweld", edges=[[1, 4]])
    assert len(cut["vertices"]) == 8
    assert len(t._edges(cut["faces"])) == 8
    with pytest.raises(t.TSplineError, match="unweld: open cut must end on boundary"):
        t.form_modify(box(), "unweld", edges=[[0, 1]])


def test_flatten_best_fit_and_curve_falloff():
    c = plane()
    c["vertices"][4][2] = .1
    flattened = t.form_modify(c, "flatten", vertex_ids=list(range(9)))
    assert all(v[2] == pytest.approx(.1/9) for v in flattened["vertices"])
    changed = t.form_modify(plane(), "edit_by_curve", vertex_ids=[0, 1, 2],
                            curve=[[0, 0, 1], [1, 0, 1]], falloff=.25)
    assert all(changed["vertices"][i][2] == pytest.approx(1) for i in range(3))
    assert all(changed["vertices"][i][2] == pytest.approx(.25) for i in range(3, 6))
    assert all(changed["vertices"][i][2] == 0 for i in range(6, 9))


def test_callback_errors_and_frozen_projection_are_atomic():
    def failed(*args, **kwargs):
        raise RuntimeError("target missing")

    with pytest.raises(t.TSplineError, match="face sampler: target missing"):
        t.form_from_brep_face(None, 0, sampler=failed)
    with pytest.raises(t.TSplineError, match="conversion: target missing"):
        t.form_to_brep(box(), converter=failed)
    c = t.form_plane()
    for command, kwargs, message in [
        ("match", dict(vertex_ids=[0, 1], edge_sampler=failed), "match: target missing"),
        ("pull", dict(vertex_ids=[0], projector=failed), "pull: target missing"),
        ("pull", dict(vertex_ids=[0], projector=lambda *_: []), "pull: projector count mismatch"),
    ]:
        before = copy.deepcopy(c)
        with pytest.raises(t.TSplineError) as exc:
            t.form_modify(c, command, **kwargs)
        assert message in str(exc.value)
        assert c == before
    frozen = t.form_modify(c, "freeze", vertex_ids=[0])
    with pytest.raises(t.TSplineError, match="frozen vertex cannot move"):
        t.form_modify(frozen, "pull", vertex_ids=[0], projector=lambda *_: [[0, 0, 1]])


def test_shared_patch_boundaries_and_reversed_volume():
    c = box()
    grids = t.limit_grids(c)
    curves = {}
    for f, grid in zip(c["faces"], grids):
        for e, points in zip(zip(f, f[1:]+f[:1]),
                             ([row[0] for row in grid], grid[-1], [row[-1] for row in grid][::-1], grid[0][::-1])):
            key = tuple(sorted(e))
            canonical = points if e == key else points[::-1]
            if key in curves:
                assert curves[key] == canonical
            curves[key] = canonical
    c["faces"] = [f[::-1] for f in c["faces"]]
    assert t.stats(c, level=2)["limit_volume"] > 0


def test_profile_planarity_and_sweep_frames():
    with pytest.raises(t.TSplineError, match="profile: points must be coplanar"):
        t.form_sketch_extrude([[0, 0, 0], [1, 0, 0], [1, 1, .2], [0, 1, 0], [0, 0, 0]])
    c = t.form_sketch_sweep(PROFILE, [[0, 0, 0], [0, 0, 2], [2, 0, 4]])
    assert t.stats(c, level=1)["closed"]
    assert len(c["vertices"]) == 12


def test_display_budget_and_pure_module():
    import ast

    tree = ast.parse(Path(t.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(not name.name.startswith("OCP") for name in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert not (node.module or "").startswith("OCP")
    mesh = t.display_mesh(t.form_box(divisions=(18, 18, 18)))
    assert len(mesh["indices"])//3 <= 60000


@pytest.mark.parametrize("cage", [t.form_sphere(), t.form_modify(box(), "insert_point", edge=[0, 1], t=.5)], ids=["sphere", "insert-point"])
def test_nonquad_conversion(cage):
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer

    before = copy.deepcopy(cage)
    solid = t.form_to_brep(cage, converter=safe.tspline_patches_to_solid)
    assert solid.is_manifold_solid() and solid.volume() > 0
    exp = TopExp_Explorer(solid.raw, TopAbs_FACE)
    count = 0
    while exp.More():
        count += 1
        exp.Next()
    assert count == sum(map(len, cage["faces"]))
    assert solid.volume() == pytest.approx(t.stats(cage)["limit_volume"], rel=.01)
    assert cage == before
