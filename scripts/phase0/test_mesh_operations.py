from __future__ import annotations

import copy
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import mesh_operations as ops
from mesh_import import MeshImportError, _finish, validate_canonical_mesh


def canonical(vertices, triangles):
    return _finish(vertices, triangles, filename="fixture.obj", mesh_format="obj",
                   selected_units="mm", source_units="mm", scale=1.0)


def cube():
    vertices = [[0, 0, 0], [10, 0, 0], [10, 10, 0], [0, 10, 0],
                [0, 0, 10], [10, 0, 10], [10, 10, 10], [0, 10, 10]]
    triangles = [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7],
                 [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5],
                 [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]]
    return canonical(vertices, triangles)


def planar_fan():
    vertices = [[0, 0, 0], [5, 0, 0], [10, 0, 0], [10, 5, 0],
                [10, 10, 0], [5, 10, 0], [0, 10, 0], [0, 5, 0], [5, 5, 0]]
    return canonical(vertices, [[i, (i + 1) % 8, 8] for i in range(8)])


def square_tube():
    ring = [[0, 0], [10, 0], [10, 10], [0, 10], [3, 3], [7, 3], [7, 7], [3, 7]]
    vertices = [[x, y, z] for z in (0, 10) for x, y in ring]
    faces = []
    for a in range(4):
        b = (a + 1) % 4
        for quad in ([a, b, b + 8, a + 8], [b + 4, a + 4, a + 12, b + 12],
                     [a + 8, b + 8, b + 12, a + 12], [b, a, a + 4, b + 4]):
            faces.extend([[quad[0], quad[1], quad[2]], [quad[0], quad[2], quad[3]]])
    return canonical(vertices, faces)


class MeshOperationsTests(unittest.TestCase):
    def run_op(self, function, mesh, *args, **kwargs):
        before = copy.deepcopy(mesh)
        result = function(mesh, *args, **kwargs)
        self.assertEqual(mesh, before)
        self.assertEqual(result, function(mesh, *args, **kwargs))
        for part in result if isinstance(result, list) else [result]:
            self.assertEqual(part, validate_canonical_mesh(part))
            self.assertIsNot(part, mesh)
            self.assertIsNot(part["vertices"], mesh["vertices"])
            self.assertIsNot(part["triangles"], mesh["triangles"])
        return result

    def refuse(self, function, mesh, *args, **kwargs):
        before = copy.deepcopy(mesh)
        with self.assertRaises(ops.MeshOperationError) as raised:
            function(mesh, *args, **kwargs)
        self.assertTrue(str(raised.exception))
        self.assertEqual(mesh, before)

    def assert_cube(self, mesh, volume=1000):
        measures = ops.measure_mesh(mesh)
        self.assertTrue(measures["watertight"])
        self.assertTrue(measures["orientable"])
        self.assertTrue(measures["consistently_oriented"])
        self.assertEqual(measures["boundary_loops"], [])
        self.assertEqual(measures["free_edge_count"], 0)
        self.assertEqual(len(measures["connected_components"]), 1)
        self.assertAlmostEqual(measures["signed_volume"], volume)

    def test_measurements_closed_cube(self):
        mesh = cube()
        self.assert_cube(mesh)
        self.assertEqual(ops.area(mesh), 600)
        self.assertEqual(ops.signed_volume(mesh), 1000)
        self.assertEqual(ops.free_edge_count(mesh), 0)
        self.assertEqual(ops.boundary_edge_count(mesh), 0)
        self.assertEqual(ops.boundary_loops(mesh), [])
        self.assertEqual(ops.connected_components(mesh), [[f"t{i}" for i in range(12)]])
        self.assertTrue(ops.is_watertight(mesh))
        self.assertTrue(ops.is_orientable(mesh))
        self.assertAlmostEqual(ops.max_edge_length(mesh), math.sqrt(200))

    def test_delete_top_two_faces(self):
        mesh = cube()
        result = self.run_op(ops.delete_faces, mesh, ["t2", "t3"])
        self.assertEqual(len(result["triangles"]), 10)
        self.assertEqual(ops.boundary_edge_count(result), 4)
        self.assertEqual(len(ops.boundary_loops(result)), 1)
        self.assertEqual(set(ops.boundary_loops(result)[0]), {"v4", "v5", "v6", "v7"})
        self.assertFalse(ops.is_watertight(result))
        self.refuse(ops.delete_faces, mesh, ["t99"])
        self.refuse(ops.delete_faces, mesh, [f"t{i}" for i in range(12)])
        self.refuse(ops.delete_faces, mesh, [])

    def test_direct_edit_vertex_six(self):
        mesh = cube()
        result = self.run_op(ops.direct_edit, mesh, "v6", [10, 10, 12])
        self.assertEqual(result["vertices"][6], [10, 10, 12])
        self.assertEqual((len(result["vertices"]), len(result["triangles"])), (8, 12))
        self.assert_cube(result, 3200 / 3)
        self.refuse(ops.direct_edit, mesh, "v6", [0, 0, 0])
        self.refuse(ops.direct_edit, mesh, "v6", [5, 0, 10])
        self.refuse(ops.direct_edit, mesh, "v99", [0, 0, 1])

    def test_fill_one_loop_and_reject_crossing(self):
        mesh = ops.delete_faces(cube(), ["t2", "t3"])
        result = self.run_op(ops.erase_and_fill, mesh, ["v4", "v5", "v6", "v7"])
        self.assertEqual(len(result["triangles"]), 12)
        self.assertAlmostEqual(ops.area(result) - ops.area(mesh), 100)
        self.assert_cube(result)
        reversed_loop = self.run_op(ops.erase_and_fill, mesh, ["v7", "v6", "v5", "v4"])
        self.assert_cube(reversed_loop)
        self.refuse(ops.erase_and_fill, mesh, ["v4", "v6", "v5", "v7"])
        self.refuse(ops.erase_and_fill, mesh, [])
        self.refuse(ops.erase_and_fill, cube(), ["v4", "v5", "v6", "v7"])

    def test_three_point_rigid_alignment(self):
        mesh = cube()
        source = [[0, 0, 0], [10, 0, 0], [0, 10, 0]]
        target = [[100, 0, 0], [100, 10, 0], [90, 0, 0]]
        result = self.run_op(ops.align_three_point, mesh, source, target)
        self.assertEqual(result["vertices"], [[100 - y, x, z] for x, y, z in mesh["vertices"]])
        self.assert_cube(result)
        self.refuse(ops.align_three_point, mesh, [[0, 0, 0], [1, 0, 0], [2, 0, 0]], target)
        self.refuse(ops.align_three_point, mesh, source, [[0, 0, 0], [20, 0, 0], [0, 10, 0]])

    def test_move_copy_zero_and_nonzero(self):
        mesh = cube()
        source, copied = self.run_op(ops.move_copy, mesh, [0, 0, 0], copy=True)
        self.assertEqual(source, copied)
        source, moved = self.run_op(ops.move_copy, mesh, [20, 0, 0], copy=True)
        self.assertEqual(source, mesh)
        self.assertEqual(ops.measure_mesh(moved)["bbox"], {"min": [20, 0, 0], "max": [30, 10, 10]})
        self.assert_cube(moved)
        copied["vertices"][0][0] = -99
        self.assertEqual(source, mesh)
        translated = self.run_op(ops.move_copy, mesh, [1, 2, 3])
        self.assertEqual(translated["vertices"][0], [1, 2, 3])
        self.refuse(ops.move_copy, None, [20, 0, 0], copy=True)
        self.refuse(ops.move_copy, mesh, [float("nan"), 0, 0])

    def test_uniform_scale_about_point(self):
        mesh = cube()
        result = self.run_op(ops.scale, mesh, 0.5)
        self.assertEqual(ops.measure_mesh(result)["bbox"], {"min": [0, 0, 0], "max": [5, 5, 5]})
        self.assert_cube(result, 125)
        self.assertEqual(len(result["triangles"]), 12)
        centered = self.run_op(ops.scale, mesh, 0.5, center=[10, 10, 10])
        self.assertEqual(centered["vertices"][0], [5, 5, 5])
        for value in (0, -1, True, float("inf"), 1e100):
            self.refuse(ops.scale, mesh, value)

    def test_reverse_all_and_one_face(self):
        mesh = cube()
        result = self.run_op(ops.reverse_normals, mesh)
        self.assertEqual(result["vertices"], mesh["vertices"])
        self.assert_cube(result, -1000)
        self.assertEqual(ops.reverse_normals(result), mesh)
        local = self.run_op(ops.reverse_normals, mesh, ["t0"])
        self.assertIn({"code": "inconsistent_orientation", "count": 3}, local["topology_warnings"])
        self.assertFalse(ops.measure_mesh(local)["consistently_oriented"])
        self.assertTrue(ops.is_orientable(local))
        self.refuse(ops.reverse_normals, mesh, ["t99"])
        self.refuse(ops.reverse_normals, mesh, [])

    def test_separate_two_cubes(self):
        first = cube()
        second = ops.move_copy(first, [20, 0, 0])
        mesh = canonical(first["vertices"] + second["vertices"],
                         first["triangles"] + [[v + 8 for v in t] for t in second["triangles"]])
        result = self.run_op(ops.separate, mesh)
        self.assertEqual(len(result), 2)
        for part in result:
            self.assertEqual((len(part["vertices"]), len(part["triangles"])), (8, 12))
            self.assert_cube(part)
        self.assertEqual(sum(ops.signed_volume(p) for p in result), 2000)
        self.refuse(ops.separate, first)

    def test_remesh_maximum_edge_two(self):
        mesh = ops.generate_face_groups(cube())
        result = self.run_op(ops.remesh, mesh, 2)
        self.assert_cube(result)
        self.assertLessEqual(ops.max_edge_length(result), 2)
        self.assertEqual(ops.measure_mesh(result)["bbox"], {"min": [0, 0, 0], "max": [10, 10, 10]})
        self.assertEqual(ops.area(result), 600)
        self.assertEqual(len(result["face_groups"]), 6)
        self.refuse(ops.remesh, mesh, 0)
        self.refuse(ops.remesh, mesh, 1e-100)

    def test_reduce_planar_eight_face_fan_to_four(self):
        mesh = ops.generate_face_groups(planar_fan())
        result = self.run_op(ops.reduce, mesh, 4)
        self.assertEqual(len(result["triangles"]), 4)
        self.assertLess(len(result["vertices"]), len(mesh["vertices"]))
        self.assertAlmostEqual(ops.area(result), 100)
        self.assertEqual({tuple(v) for v in result["vertices"] if v[:2] in ([0, 0], [10, 0], [10, 10], [0, 10])},
                         {(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)})
        self.assertTrue(all(v[2] == 0 for v in result["vertices"]))
        self.assertEqual(len(ops.boundary_loops(result)), 1)
        self.assertEqual(result["face_groups"][0]["id"], mesh["face_groups"][0]["id"])
        self.refuse(ops.reduce, ops.generate_face_groups(cube()), 1, target_vertex_count=1)
        self.refuse(ops.reduce, mesh, 1)
        self.refuse(ops.reduce, mesh, 0)

    def test_generate_groups_by_angle(self):
        mesh = cube()
        result = self.run_op(ops.generate_face_groups, mesh, 1)
        self.assertEqual(len(result["face_groups"]), 6)
        self.assertEqual([g["triangles"] for g in result["face_groups"]],
                         [[f"t{i}", f"t{i + 1}"] for i in range(0, 12, 2)])
        self.assertEqual(result["vertices"], mesh["vertices"])
        self.assertEqual(result["triangles"], mesh["triangles"])
        self.assertEqual(ops.area(result), 600)
        self.assert_cube(result)
        self.run_op(ops.generate_face_groups, mesh, 0)
        self.refuse(ops.generate_face_groups, mesh, 0, merge_inconsistent_normals=True)
        self.refuse(ops.generate_face_groups, mesh, -1)

    def test_create_and_combine_face_groups(self):
        mesh = cube()
        grouped = self.run_op(ops.create_face_group, mesh, ["t2", "t3"], "top")
        self.assertEqual(grouped["face_groups"][-1], {"id": "top", "triangles": ["t2", "t3"]})
        self.assertEqual(len(grouped["face_groups"]), 2)
        updated = self.run_op(ops.create_face_group, grouped, ["t4", "t5"], "front")
        combined = self.run_op(ops.combine_face_groups, updated, ["top", "front"], "merged")
        self.assertEqual(combined["face_groups"][-1], {"id": "merged", "triangles": ["t2", "t3", "t4", "t5"]})
        self.assertEqual(combined["triangles"], mesh["triangles"])
        self.refuse(ops.create_face_group, grouped, ["t0"], "top")
        self.refuse(ops.create_face_group, grouped, ["t99"], "new")
        self.refuse(ops.combine_face_groups, grouped, ["top", "stale"], "new")
        self.refuse(ops.combine_face_groups, grouped, [], "new")

    def test_groups_partition_validation_and_legacy_compatibility(self):
        mesh = cube()
        self.assertEqual(validate_canonical_mesh(mesh), mesh)
        groups = ops.generate_face_groups(mesh)
        malformed = [[], [{"id": "g", "triangles": ["t0"]}],
                     [{"id": "g", "triangles": [f"t{i}" for i in range(12)] + ["t0"]}],
                     [{"id": "g", "triangles": [f"t{i}" for i in range(11)] + ["t99"]}],
                     [{"id": "g", "triangles": [f"t{i}" for i in range(12)], "extra": 1}],
                     [{"id": "", "triangles": [f"t{i}" for i in range(12)]}]]
        for value in malformed:
            candidate = dict(mesh, face_groups=value)
            with self.assertRaises(MeshImportError):
                validate_canonical_mesh(candidate)
            self.refuse(ops.reverse_normals, candidate)
        duplicate_ids = copy.deepcopy(groups)
        duplicate_ids["face_groups"][1]["id"] = duplicate_ids["face_groups"][0]["id"]
        self.refuse(ops.reverse_normals, duplicate_ids)
        flipped = ops.reverse_normals(mesh, ["t0"])
        legacy = dict(flipped, topology_warnings=[])
        self.assertEqual(validate_canonical_mesh(legacy), legacy)
        invalid_warning = dict(flipped, topology_warnings=[{"code": "inconsistent_orientation", "count": 99}])
        self.refuse(ops.reverse_normals, invalid_warning)

    def test_groups_survive_deletion_filling_and_separation(self):
        grouped = ops.generate_face_groups(cube())
        opened = self.run_op(ops.delete_faces, grouped, ["t2", "t3"])
        self.assertEqual(len(opened["face_groups"]), 5)
        filled = self.run_op(ops.erase_and_fill, opened, ["v4", "v5", "v6", "v7"])
        self.assertEqual(len(filled["face_groups"]), 6)
        self.assertEqual(filled["face_groups"][-1]["triangles"], ["t10", "t11"])
        second = ops.move_copy(grouped, [20, 0, 0])
        joined = canonical(grouped["vertices"] + second["vertices"],
                           grouped["triangles"] + [[i + 8 for i in face] for face in second["triangles"]])
        joined = ops.create_face_group(joined, [f"t{i}" for i in range(12)], "first")
        parts = self.run_op(ops.separate, joined)
        self.assertEqual(parts[0]["face_groups"], [{"id": "first", "triangles": [f"t{i}" for i in range(12)]}])

    def test_invalid_canonical_inputs_are_operation_errors(self):
        functions = [(ops.delete_faces, (["t0"],)), (ops.direct_edit, ("v0", [1, 1, 1])),
                     (ops.erase_and_fill, (["v0", "v1", "v2"],)),
                     (ops.align_three_point, ([], [])), (ops.move_copy, ([0, 0, 0],)),
                     (ops.scale, (1,)), (ops.reverse_normals, ()), (ops.separate, ()),
                     (ops.remesh, (2,)), (ops.reduce, (4,)), (ops.generate_face_groups, ()),
                     (ops.create_face_group, (["t0"], "g")), (ops.combine_face_groups, (["a", "b"], "g")),
                     (ops.measure_mesh, ()), (ops.plane_cut, ([0, 0, 5], [0, 0, 1])),
                     (ops.shell, (1,)), (ops.smooth, ()), (ops.roughness, ()),
                     (ops.repair, ()), (ops.convert_mesh, ()), (ops.combine, ([],))]
        bad_index = cube()
        bad_index["triangles"][0][0] = 99
        for mesh in (None, {}, "M-STALE", bad_index):
            for function, args in functions:
                self.refuse(function, mesh, *args)

    def test_nonmanifold_and_nonorientable_measurements(self):
        mesh = canonical([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1]],
                         [[0, 1, 2], [1, 0, 3], [0, 1, 4]])
        self.assertFalse(ops.is_watertight(mesh))
        self.assertFalse(ops.is_orientable(mesh))
        self.assertIsNone(ops.measure_mesh(mesh)["boundary_loops"])
        self.refuse(ops.boundary_loops, mesh)
        vertices = []
        for i in range(5):
            angle = 2 * math.pi * i / 5
            for width in (-0.2, 0.2):
                radius = 2 + width * math.cos(angle / 2)
                vertices.append([radius * math.cos(angle), radius * math.sin(angle), width * math.sin(angle / 2)])
        faces = []
        for i in range(5):
            a, b = 2 * i, 2 * i + 1
            c, d = (2 * i + 2, 2 * i + 3) if i < 4 else (1, 0)
            faces.extend([[a, c, b], [b, c, d]])
        mobius = canonical(vertices, faces)
        self.assertFalse(ops.is_orientable(mobius))
        self.assertFalse(ops.is_watertight(mobius))

    def test_plane_cut_cube_capped_halves(self):
        mesh = ops.generate_face_groups(cube())
        positive, negative = self.run_op(ops.plane_cut, mesh, [0, 0, 5], [0, 0, 1])
        for part in (positive, negative):
            self.assert_cube(part, 500)
            self.assertAlmostEqual(ops.area(part), 400)
            self.assertEqual(ops.free_edge_count(part), 0)
        self.assertEqual(ops.measure_mesh(positive)["bbox"], {"min": [0, 0, 5], "max": [10, 10, 10]})
        self.assertEqual(ops.measure_mesh(negative)["bbox"], {"min": [0, 0, 0], "max": [10, 10, 5]})
        self.assertEqual(self.run_op(ops.plane_cut, mesh, [0, 0, 5], [0, 0, 2], keep="positive"), positive)
        self.assertEqual(self.run_op(ops.plane_cut, mesh, [0, 0, 5], [0, 0, 1], keep="negative"), negative)
        opened = self.run_op(ops.plane_cut, mesh, [0, 0, 5], [0, 0, 1], cap=False)
        self.assertTrue(all(ops.free_edge_count(part) > 0 for part in opened))
        self.refuse(ops.plane_cut, mesh, [0, 0, 20], [0, 0, 1])
        self.refuse(ops.plane_cut, mesh, [0, 0, 5], [0, 0, 0])
        self.refuse(ops.plane_cut, mesh, [0, 0, 5], [0, 0, 1], keep="invalid")
        self.refuse(ops.plane_cut, ops.delete_faces(mesh, ["t2", "t3"]), [0, 0, 5], [0, 0, 1])

    def test_plane_cut_oblique_through_vertices_and_reject_holes(self):
        mesh = cube()
        halves = self.run_op(ops.plane_cut, mesh, [0, 0, 0], [1, -1, 0])
        for part in halves:
            self.assert_cube(part, 500)
        tube = square_tube()
        self.assert_cube(tube, 840)
        self.refuse(ops.plane_cut, tube, [0, 0, 5], [0, 0, 1])
        self.run_op(ops.plane_cut, tube, [0, 0, 5], [0, 0, 1], cap=False)

    def test_shell_one_mm_open_top_cube(self):
        mesh = ops.generate_face_groups(cube())
        result = self.run_op(ops.shell, mesh, 1, triangle_ids=["t2", "t3"])
        self.assert_cube(result, 424)
        self.assertEqual(1000 - ops.signed_volume(result), 576)
        self.assertEqual(ops.measure_mesh(result)["bbox"], {"min": [0, 0, 0], "max": [10, 10, 10]})
        inner_points = [p for p in result["vertices"] if p[0] in (1, 9) and p[1] in (1, 9)]
        self.assertEqual(len(inner_points), 8)
        self.assertEqual({p[2] for p in inner_points}, {1, 10})
        via_group = self.run_op(ops.shell, mesh, 1, open_group="fg1")
        self.assertEqual(via_group, result)
        for thickness in (11, 10, 6, 5, 0, -1):
            self.refuse(ops.shell, mesh, thickness, triangle_ids=["t2", "t3"])
        self.refuse(ops.shell, mesh, 1, open_group="stale")
        self.refuse(ops.shell, mesh, 1, open_group="fg1", triangle_ids=["t2"])
        self.refuse(ops.shell, ops.delete_faces(mesh, ["t2", "t3"]), 1)

    def test_shell_without_opening_is_closed_hollow_material(self):
        mesh = cube()
        result = self.run_op(ops.shell, mesh, 1)
        measured = ops.measure_mesh(result)
        self.assertTrue(measured["watertight"])
        self.assertEqual(len(measured["connected_components"]), 2)
        self.assertAlmostEqual(measured["signed_volume"], 488)
        self.assertEqual(measured["boundary_edge_count"], 0)

    def test_smooth_bump_with_fixed_boundary_and_roughness(self):
        flat = planar_fan()
        mesh = ops.direct_edit(flat, "v8", [5, 5, 1])
        before = ops.roughness(mesh)
        result = self.run_op(ops.smooth, mesh, rate=0.4, iterations=3)
        self.assertAlmostEqual(before, 1)
        self.assertLess(ops.roughness(result), before)
        self.assertAlmostEqual(result["vertices"][8][2], 0.6**3)
        self.assertEqual(result["vertices"][:8], mesh["vertices"][:8])
        self.assertEqual(result["triangles"], mesh["triangles"])
        self.assertEqual(ops.boundary_edge_count(result), ops.boundary_edge_count(mesh))
        self.refuse(ops.smooth, mesh, rate=0.5, fixed_vertices=["v0"], moved_vertices={"v0": [0, 0, 2]})
        self.refuse(ops.smooth, mesh, moved_vertices={"v0": [0, 0, 2]})
        self.refuse(ops.smooth, mesh, rate=-1)
        self.refuse(ops.smooth, mesh, iterations=0)
        moved = self.run_op(ops.smooth, mesh, fixed_vertices=[], moved_vertices={"v8": [5, 5, 2]})
        self.assertEqual(moved["vertices"][8], [5, 5, 2])

    def test_repair_exact_duplicates_degenerate_and_top_hole(self):
        mesh = cube()
        vertices = mesh["vertices"] + [list(mesh["vertices"][4])]
        faces = [[8 if i == 4 else i for i in face] for j, face in enumerate(mesh["triangles"]) if j not in (2, 3)]
        faces.append([0, 0, 1])
        damaged = canonical(vertices, faces)
        result = self.run_op(ops.repair, damaged, tolerance=0,
                             merge_vertices=True, remove_degenerate=True, fill_holes=True)
        self.assert_cube(result)
        self.assertEqual((len(result["vertices"]), len(result["triangles"])), (8, 12))
        self.assertEqual(result["topology_warnings"], [])
        self.refuse(ops.repair, damaged, tolerance=-1)
        untouched = self.run_op(ops.repair, damaged, merge_vertices=False, remove_degenerate=False, fill_holes=False)
        self.assertEqual(untouched, damaged)
        self.refuse(ops.repair, damaged, merge_vertices="yes")

    def test_repair_nonzero_tolerance_and_group_remapping(self):
        mesh = cube()
        duplicate = [1e-5, 0, 10]
        damaged = canonical(mesh["vertices"] + [duplicate],
                            [[8 if i == 4 else i for i in face] for face in mesh["triangles"]])
        damaged = ops.generate_face_groups(damaged)
        result = self.run_op(ops.repair, damaged, tolerance=1e-4, fill_holes=False)
        self.assert_cube(result)
        self.assertEqual(len(result["vertices"]), 8)
        self.assertEqual(len(result["face_groups"]), 6)

    def test_convert_prismatic_cube_to_native_six_faces(self):
        mesh = ops.generate_face_groups(cube())
        before = copy.deepcopy(mesh)
        for _ in range(2):
            body = ops.convert_mesh(mesh)
            self.assertEqual(body.backend, "occt")
            self.assertTrue(body.is_manifold_solid())
            self.assertEqual(body.face_count(), 6)
            self.assertAlmostEqual(body.volume(), 1000, places=6)
            lo, hi = body.bounding_box()
            for value in lo:
                self.assertAlmostEqual(value, 0, places=6)
            for value in hi:
                self.assertAlmostEqual(value, 10, places=6)
        self.assertEqual(mesh, before)
        self.refuse(ops.convert_mesh, ops.delete_faces(mesh, ["t2", "t3"]))
        self.refuse(ops.convert_mesh, mesh, method="unknown")
        crossing = ops.direct_edit(cube(), "v6", [2, 2, -2])
        self.refuse(ops.convert_mesh, crossing)

    def test_native_conversion_preserves_disconnected_solids_and_cavities(self):
        first = cube()
        second = ops.move_copy(first, [20, 0, 0])
        joined = canonical(first["vertices"] + second["vertices"],
                           first["triangles"] + [[i + 8 for i in face] for face in second["triangles"]])
        body = ops.convert_mesh(joined)
        self.assertEqual(body.face_count(), 12)
        self.assertAlmostEqual(body.volume(), 2000)
        hollow = ops.shell(first, 1)
        body = ops.convert_mesh(hollow)
        self.assertEqual(body.face_count(), 12)
        self.assertAlmostEqual(body.volume(), 488)
        result = ops.combine(first, [second], "join")
        self.assertTrue(ops.is_watertight(result["mesh"]))
        self.assertEqual(len(ops.connected_components(result["mesh"])), 2)
        self.assertAlmostEqual(ops.signed_volume(result["mesh"]), 2000)

    def test_mesh_booleans_disjoint_cut_and_intersecting_volumes(self):
        target = ops.generate_face_groups(cube())
        disjoint = ops.move_copy(target, [20, 0, 0])
        overlapping = ops.move_copy(target, [5, 0, 0])
        target_before, tool_before = copy.deepcopy(target), copy.deepcopy(overlapping)
        no_op = ops.combine(target, [disjoint], "cut")
        self.assertTrue(no_op["no_change"])
        self.assertTrue(no_op["empty_intersection"])
        self.assertEqual(no_op["mesh"], target)
        self.assertIsNot(no_op["mesh"], target)
        for operation, volume in (("cut", 500), ("intersect", 500), ("join", 1500)):
            with self.subTest(operation=operation):
                result = ops.combine(target, [overlapping], operation)
                self.assertFalse(result["no_change"])
                self.assertFalse(result["empty_intersection"])
                self.assert_cube(result["mesh"], volume)
                self.assertEqual(result["mesh"], validate_canonical_mesh(result["mesh"]))
                self.assertEqual(result, ops.combine(target, [overlapping], operation))
        self.assertEqual(target, target_before)
        self.assertEqual(overlapping, tool_before)
        self.refuse(ops.combine, target, ["M-STALE"], "cut")
        self.refuse(ops.combine, target, [ops.delete_faces(overlapping, ["t2", "t3"])], "cut")
        self.refuse(ops.combine, ops.delete_faces(target, ["t2", "t3"]), [overlapping], "join")
        self.refuse(ops.combine, target, [], "join")
        self.refuse(ops.combine, target, [overlapping], "invalid")
        self.refuse(ops.combine, target, [disjoint], "intersect")


if __name__ == "__main__":
    unittest.main()
