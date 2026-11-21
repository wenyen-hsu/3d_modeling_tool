from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent / "phase0"))

import viewer
from test_mesh_operations import canonical, cube, planar_fan

ops = viewer._hist._mesh_operations


class MeshProcessingSessionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.backup = Path(self.temporary.name) / "last-saved.json"
        self.session = viewer.Session(document_backup_path=self.backup)

    def insert(self, mesh=None):
        mesh = cube() if mesh is None else mesh
        source = "\n".join("v " + " ".join(map(str, p)) for p in mesh["vertices"])
        source += "\n" + "\n".join("f " + " ".join(str(i + 1) for i in t) for t in mesh["triangles"])
        return self.session.import_mesh(source.encode(), "fixture.obj", "mm")["imported_mesh_id"]

    def run_op(self, command, target, **params):
        return self.session.mesh_operation(command, {"target_mesh_id": target, **params})

    def mesh(self, target):
        return self.session.dag.mesh_bodies[target]

    def row(self, target):
        return self.session.payload()["mesh_bodies"][target]

    def freeze(self):
        session = self.session
        saved = self.backup.read_bytes() if self.backup.exists() else None
        return copy.deepcopy({
            "payload": session.payload(),
            "document_bytes": session._document_bytes()[1],
            "definitions": viewer._history_definitions(session.dag),
            "mesh_bodies": session.dag.mesh_bodies,
            "body_ids": list(session.dag.bodies),
            "native_volumes": {bid: body.volume() for bid, body in session.dag.bodies.items()},
            "next_id": session.dag._next_id,
            "selection": session.dag.selection,
            "undo": session.undo_stack,
            "redo": session.redo_stack,
            "components": session.components,
            "assembly": session.assembly.definition() if session.assembly else None,
            "works": session.dag.works.as_dict(),
            "integrity": session._document_integrity_state,
            "digest": session._validated_document_digest,
            "persist_selection": session._persist_active_body_selection,
            "saved": saved,
            "saved_sha256": hashlib.sha256(saved).hexdigest() if saved is not None else None,
            "operation_results": session.dag.mesh_operation_results,
        })

    def refuse(self, command, target, **params):
        live_id = next(iter(self.session.dag.mesh_bodies))
        self.run_op("move_copy", live_id, offset=[0, 0, 0])
        self.session.undo()
        self.session.select("mesh_body", live_id)
        self.session.save_document_to_backup()
        self.session._mark_document_modified()
        self.assertTrue(self.session.undo_stack)
        self.assertTrue(self.session.redo_stack)
        before = self.freeze()
        with self.assertRaises(viewer.HistoryReplayError) as raised:
            self.run_op(command, target, **params)
        self.assertTrue(str(raised.exception))
        self.assertEqual(self.freeze(), before)

    def assert_closed(self, target, volume):
        row = self.row(target)
        self.assertTrue(row["watertight"])
        self.assertTrue(row["orientable"])
        self.assertEqual(row["free_edges"], 0)
        self.assertEqual(row["components"], 1)
        self.assertAlmostEqual(row["volume"], volume)

    def test_row_combine(self):
        target = self.insert()
        tool = self.insert(ops.move_copy(cube(), [20, 0, 0]))
        before = copy.deepcopy(self.mesh(target))
        result = self.run_op("combine", target, tool_mesh_ids=[tool], operation="cut")
        self.assertEqual(self.mesh(target), before)
        self.assertTrue(result["mesh_operation_result"]["no_change"])
        self.assertTrue(result["mesh_operation_result"]["empty_intersection"])
        self.assertNotIn(tool, self.session.dag.mesh_bodies)
        self.session.undo()
        self.assertIn(tool, self.session.dag.mesh_bodies)
        self.refuse("combine", target, tool_mesh_ids=["M-STALE"], operation="cut")
        for operation, volume in (("join", 1500), ("cut", 500), ("intersect", 500)):
            with self.subTest(operation=operation):
                target = self.insert()
                tool = self.insert(ops.move_copy(cube(), [5, 0, 0]))
                self.run_op("combine", target, tool_mesh_ids=[tool], operation=operation)
                self.assert_closed(target, volume)
                self.assertNotIn(tool, self.session.dag.mesh_bodies)

    def test_row_convert(self):
        target = self.insert()
        existing = list(self.session.dag.bodies)
        existing_volume = self.session.dag.body.volume()
        source = copy.deepcopy(self.mesh(target))
        result = self.run_op("convert", target, method="prismatic")["mesh_operation_result"]
        solid_id = result["solid_body_ids"][0]
        self.assertEqual(solid_id, result["node_id"])
        body = self.session.dag.bodies[solid_id]
        self.assertEqual(body.backend, "occt")
        self.assertAlmostEqual(self.session.dag.safe.validate_native_solid(body), 1000)
        rendered = self.session.dag.body_meshes[solid_id]
        self.assertEqual(rendered["faces"], 6)
        for axis in range(3):
            self.assertAlmostEqual(rendered["bbox"]["min"][axis], 0, places=6)
            self.assertAlmostEqual(rendered["bbox"]["max"][axis], 10, places=6)
        self.assertEqual(self.mesh(target), source)
        self.assertEqual(list(self.session.dag.bodies), existing + [solid_id])
        self.assertEqual(self.session.dag.body.volume(), existing_volume)
        opened = self.insert(ops.delete_faces(cube(), ["t2", "t3"]))
        self.refuse("convert", opened, method="prismatic")

    def test_row_delete_faces(self):
        target = self.insert()
        self.run_op("delete_faces", target, triangle_ids=["t2", "t3"])
        row = self.row(target)
        self.assertEqual(row["triangle_count"], 10)
        self.assertEqual(row["free_edges"], 4)
        self.assertEqual(len(row["measurements"]["boundary_loops"]), 1)
        self.assertEqual(len(row["measurements"]["boundary_loops"][0]), 4)
        self.assertFalse(row["watertight"])
        self.assertIsNone(row["volume"])
        self.refuse("delete_faces", target, triangle_ids=["t99"])

    def test_row_direct_edit(self):
        target = self.insert()
        self.run_op("direct_edit", target, vertex_id="v6", position=[10, 10, 12])
        self.assertEqual(self.mesh(target)["vertices"][6], [10, 10, 12])
        self.assertEqual((self.row(target)["vertex_count"], self.row(target)["triangle_count"]), (8, 12))
        self.assert_closed(target, 3200 / 3)
        self.refuse("direct_edit", target, vertex_id="v6", position=[0, 0, 0])

    def test_row_erase_fill(self):
        opened = ops.delete_faces(cube(), ["t2", "t3"])
        target = self.insert(opened)
        self.run_op("erase_fill", target, boundary_loop=["v4", "v5", "v6", "v7"])
        self.assertEqual(self.row(target)["triangle_count"], 12)
        self.assertAlmostEqual(self.row(target)["area"] - ops.area(opened), 100)
        self.assert_closed(target, 1000)
        target = self.insert(opened)
        self.refuse("erase_fill", target, boundary_loop=["v4", "v6", "v5", "v7"])

    def test_row_align(self):
        target = self.insert()
        source = [[0, 0, 0], [10, 0, 0], [0, 10, 0]]
        destination = [[100, 0, 0], [100, 10, 0], [90, 0, 0]]
        self.run_op("align", target, source_points=source, target_points=destination)
        self.assertEqual(self.mesh(target)["vertices"][:2], [[100, 0, 0], [100, 10, 0]])
        self.assertEqual(self.mesh(target)["vertices"], [[100-y, x, z] for x, y, z in cube()["vertices"]])
        self.assert_closed(target, 1000)
        self.refuse("align", target, source_points=[[0, 0, 0], [1, 0, 0], [2, 0, 0]], target_points=destination)

    def test_row_move_copy(self):
        target = self.insert()
        source = copy.deepcopy(self.mesh(target))
        for offset in ([0, 0, 0], [20, 0, 0]):
            result = self.run_op("move_copy", target, offset=offset, copy=True)["mesh_operation_result"]
            new_id = result["mesh_body_ids"][0]
            self.assertTrue(new_id.startswith(result["node_id"] + "-mesh-"))
            self.assertEqual(self.mesh(new_id)["vertices"][0], offset)
            self.assertEqual(self.row(new_id)["bbox"]["max"], [10 + offset[0], 10, 10])
            self.assertEqual(self.mesh(target), source)
            self.assert_closed(new_id, 1000)
        self.assertEqual(len(self.session.dag.mesh_bodies), 3)
        self.run_op("move_copy", target, offset=[1, 2, 3])
        self.assertEqual(self.mesh(target)["vertices"][0], [1, 2, 3])
        self.assertEqual(len(self.session.dag.mesh_bodies), 3)
        self.refuse("move_copy", "M-STALE", offset=[20, 0, 0], copy=True)

    def test_row_plane_cut(self):
        target = self.insert()
        result = self.run_op("plane_cut", target, point=[0, 0, 5], normal=[0, 0, 1], keep="both", cap=True)
        ids = result["mesh_operation_result"]["mesh_body_ids"]
        self.assertEqual(len(ids), 2)
        self.assertNotIn(target, self.session.dag.mesh_bodies)
        for body_id in ids:
            self.assert_closed(body_id, 500)
        original = self.insert()
        self.refuse("plane_cut", original, point=[0, 0, 20], normal=[0, 0, 1], keep="both")
        for keep in ("positive", "negative"):
            original = self.insert()
            result = self.run_op("plane_cut", original, point=[0, 0, 5], normal=[0, 0, 1], keep=keep)
            self.assertEqual(result["mesh_operation_result"]["mesh_body_ids"], [original])
            self.assert_closed(original, 500)

    def test_row_reduce(self):
        target = self.insert(planar_fan())
        self.run_op("generate_face_groups", target)
        group_id = self.mesh(target)["face_groups"][0]["id"]
        self.run_op("reduce", target, target_triangle_count=4)
        self.assertEqual(self.row(target)["triangle_count"], 4)
        self.assertLess(self.row(target)["vertex_count"], 9)
        self.assertAlmostEqual(self.row(target)["area"], 100)
        self.assertTrue(all(p[2] == 0 for p in self.mesh(target)["vertices"]))
        self.assertTrue({(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)} <= set(map(tuple, self.mesh(target)["vertices"])))
        self.assertEqual(self.mesh(target)["face_groups"][0]["id"], group_id)
        self.refuse("reduce", target, target_triangle_count=1, target_vertex_count=1)

    def test_row_remesh(self):
        target = self.insert()
        self.run_op("remesh", target, max_edge_length=2)
        row = self.row(target)
        self.assertLessEqual(row["measurements"]["max_edge_length"], 2)
        self.assertEqual(row["bbox"], {"min": [0, 0, 0], "max": [10, 10, 10]})
        self.assert_closed(target, 1000)
        self.refuse("remesh", target, max_edge_length=0)

    def test_row_reverse_normals(self):
        target = self.insert()
        original = copy.deepcopy(self.mesh(target))
        self.run_op("reverse_normals", target)
        self.assertEqual(self.mesh(target)["vertices"], original["vertices"])
        self.assertEqual((self.row(target)["vertex_count"], self.row(target)["triangle_count"]), (8, 12))
        self.assertAlmostEqual(self.row(target)["signed_volume"], -1000)
        self.run_op("reverse_normals", target)
        self.run_op("reverse_normals", target, triangle_ids=["t0"])
        self.assertIn("inconsistent_orientation", [w["code"] for w in self.mesh(target)["topology_warnings"]])
        self.assertFalse(self.row(target)["measurements"]["consistently_oriented"])
        self.refuse("reverse_normals", target, triangle_ids=["t99"])

    def test_row_scale(self):
        target = self.insert()
        self.run_op("mesh_scale", target, factor=0.5)
        self.assertEqual(self.row(target)["bbox"], {"min": [0, 0, 0], "max": [5, 5, 5]})
        self.assertEqual(self.row(target)["triangle_count"], 12)
        self.assert_closed(target, 125)
        self.refuse("scale", target, factor=0)

    def test_row_separate(self):
        first, second = cube(), ops.move_copy(cube(), [20, 0, 0])
        both = canonical(first["vertices"] + second["vertices"], first["triangles"] + [[i+8 for i in t] for t in second["triangles"]])
        target = self.insert(both)
        result = self.run_op("separate", target)["mesh_operation_result"]
        self.assertEqual(len(result["mesh_body_ids"]), 2)
        self.assertNotIn(target, self.session.dag.mesh_bodies)
        for body_id in result["mesh_body_ids"]:
            self.assertEqual((self.row(body_id)["vertex_count"], self.row(body_id)["triangle_count"]), (8, 12))
            self.assert_closed(body_id, 1000)
        self.refuse("separate", result["mesh_body_ids"][0])

    def test_row_shell(self):
        target = self.insert()
        self.run_op("shell", target, thickness=1, triangle_ids=["t2", "t3"])
        self.assert_closed(target, 424)
        self.assertAlmostEqual(1000 - self.row(target)["volume"], 576)
        original = self.insert()
        self.refuse("shell", original, thickness=11, triangle_ids=["t2", "t3"])

    def test_row_smooth(self):
        mesh = ops.direct_edit(planar_fan(), "v8", [5, 5, 1])
        target = self.insert(mesh)
        self.run_op("smooth", target, rate=0.4, iterations=3)
        self.assertLess(ops.roughness(self.mesh(target)), ops.roughness(mesh))
        self.assertEqual(self.mesh(target)["vertices"][:8], mesh["vertices"][:8])
        self.assertEqual(self.mesh(target)["triangles"], mesh["triangles"])
        self.assertAlmostEqual(self.mesh(target)["vertices"][8][2], 0.6**3)
        self.refuse("smooth", target, fixed_vertices=["v0"], moved_vertices={"v0": [0, 0, 2]})

    def test_row_generate_face_groups(self):
        target = self.insert()
        original = copy.deepcopy(self.mesh(target))
        self.run_op("generate_face_groups", target, angle_tolerance_degrees=1)
        self.assertEqual([g["triangles"] for g in self.row(target)["face_groups"]], [[f"t{i}", f"t{i+1}"] for i in range(0, 12, 2)])
        self.assertEqual(self.mesh(target)["vertices"], original["vertices"])
        self.assertEqual(self.mesh(target)["triangles"], original["triangles"])
        self.assertAlmostEqual(self.row(target)["area"], 600)
        self.assert_closed(target, 1000)
        self.refuse("generate_face_groups", target, angle_tolerance_degrees=0, merge_inconsistent_normals=True)

    def test_row_repair(self):
        mesh = cube()
        vertices = mesh["vertices"] + [list(mesh["vertices"][4])]
        triangles = [[8 if i == 4 else i for i in t] for j, t in enumerate(mesh["triangles"]) if j not in (2, 3)] + [[0, 0, 1]]
        target = self.insert(canonical(vertices, triangles))
        damaged = self.insert(canonical(vertices, triangles))
        self.run_op("repair", target, tolerance=0, merge_vertices=True, remove_degenerate=True, fill_holes=True)
        self.assertEqual((self.row(target)["vertex_count"], self.row(target)["triangle_count"]), (8, 12))
        self.assert_closed(target, 1000)
        self.refuse("repair", damaged, tolerance=-1)

    def test_face_group_edits(self):
        target = self.insert()
        self.run_op("generate_face_groups", target)
        self.run_op("create_face_group", target, triangle_ids=["t0", "t1"], group_id="base")
        other = next(g["id"] for g in self.mesh(target)["face_groups"] if g["id"] != "base")
        self.run_op("combine_face_groups", target, group_ids=["base", other], group_id="joined")
        self.assertEqual(len(next(g for g in self.mesh(target)["face_groups"] if g["id"] == "joined")["triangles"]), 4)
        self.assertEqual(sorted(t for g in self.mesh(target)["face_groups"] for t in g["triangles"]), sorted(f"t{i}" for i in range(12)))
        self.refuse("create_face_group", target, triangle_ids=["t99"], group_id="bad")
        self.refuse("combine_face_groups", target, group_ids=["joined", "missing"], group_id="bad")

    def model_state(self, session=None):
        session = session or self.session
        return copy.deepcopy({
            "history": viewer._history_definitions(session.dag),
            "meshes": session.dag.mesh_bodies,
            "solids": session.dag.body_meshes,
            "volumes": {bid: body.volume() for bid, body in session.dag.bodies.items()},
            "active": session.dag.active_body_id,
            "results": session.dag.mesh_operation_results,
            "bounds": session.dag.scene_bbox,
        })

    def test_chain_undo_redo_save_open_recover_exactness(self):
        box_id = self.session.dag.active_body_id
        box_volume = self.session.dag.body.volume()
        target = self.insert()
        self.run_op("generate_face_groups", target)
        self.run_op("scale", target, factor=0.5)
        copy_id = self.run_op("move_copy", target, offset=[20, 0, 0], copy=True)["mesh_operation_result"]["mesh_body_ids"][0]
        before_cut = self.model_state()
        cut_ids = self.run_op("plane_cut", copy_id, point=[0, 0, 2.5], normal=[0, 0, 1])["mesh_operation_result"]["mesh_body_ids"]
        after_cut = self.model_state()
        self.session.undo()
        self.assertEqual(self.model_state(), before_cut)
        self.session.redo()
        self.assertEqual(self.model_state(), after_cut)
        self.run_op("convert", target)
        self.run_op("repair", cut_ids[0], tolerance=0)
        expected = self.model_state()
        self.assertEqual(self.session.dag.active_body_id, box_id)
        self.assertAlmostEqual(self.session.dag.bodies[box_id].volume(), box_volume)
        document = self.session.save_document()
        saved = self.session.save_document_to_backup()
        self.assertEqual(json.loads(saved), document)
        for recover in (False, True):
            restored = viewer.Session(document_backup_path=self.backup)
            if recover:
                restored.recover_document()
            else:
                restored.load_document(copy.deepcopy(document))
            self.assertEqual(self.model_state(restored), expected)
            self.assertEqual(restored.save_document(), document)
            self.assertEqual(restored.undo_stack, self.session.undo_stack)
            self.assertEqual(restored.redo_stack, self.session.redo_stack)
            restored.recover_document()
            self.assertEqual(self.model_state(restored), expected)
            self.assertEqual(restored.save_document(), document)
            restored.undo()
            restored.redo()
            self.assertEqual(self.model_state(restored), expected)
        for node in viewer._history_definitions(self.session.dag):
            if node["op"] in viewer._hist.MESH_PROCESSING_OPS:
                self.assertNotIn("vertices", node["params"])
                self.assertNotIn("triangles", node["params"])

    def test_stale_references_rejected_on_replay_and_edit(self):
        target = self.insert()
        self.run_op("scale", target, factor=0.5)
        definitions = viewer._history_definitions(self.session.dag)
        invalid = copy.deepcopy(definitions)
        invalid[-1]["params"]["target_mesh_id"] = "M-STALE"
        with self.assertRaises(viewer.HistoryReplayError):
            viewer._fresh_dag(invalid)
        self.run_op("delete_faces", target, triangle_ids=["t2", "t3"])
        invalid = viewer._history_definitions(self.session.dag)
        invalid[-1]["params"]["triangle_ids"] = ["t99"]
        with self.assertRaises(viewer.HistoryReplayError):
            viewer._fresh_dag(invalid)
        invalid[-1]["params"]["vertices"] = [[0, 0, 0]]
        with self.assertRaises(viewer.HistoryReplayError):
            viewer._fresh_dag(invalid)
        self.refuse("move_copy", "M-STALE", offset=[0, 0, 0], copy=True)
        self.refuse("scale", target, factor=1, vertices=[[0, 0, 0]])
        self.refuse("unknown_command", target)
        self.refuse("combine", target, tool_mesh_ids=[])

    def test_mesh_history_survives_legacy_solid_retention(self):
        target = self.insert()
        self.run_op("scale", target, factor=0.5)
        native_id = self.run_op("convert", target)["mesh_operation_result"]["solid_body_ids"][0]
        expected_mesh = copy.deepcopy(self.mesh(target))
        self.session.apply("box", {"length": 2, "width": 3, "height": 4})
        self.assertEqual(self.mesh(target), expected_mesh)
        self.assertIn(native_id, self.session.dag.bodies)
        self.assertAlmostEqual(self.session.dag.bodies[native_id].volume(), 125)
        self.assertEqual([n.op for n in self.session.dag.nodes.values() if n.op in viewer._hist.MESH_OPS], ["mesh_insert", "mesh_scale", "mesh_convert"])
        self.session.sketch_action("new", {})
        self.assertEqual(self.mesh(target), expected_mesh)

    def test_assembly_coexistence_and_atomic_saveability_failure(self):
        self.session.assembly_action("slider")
        before_assembly = copy.deepcopy(self.session.assembly.definition())
        before_components = copy.deepcopy(self.session.components)
        target = self.insert()
        self.run_op("scale", target, factor=0.5)
        self.assertEqual(self.session.assembly.definition(), before_assembly)
        self.assertEqual(self.session.components, before_components)
        self.refuse("scale", target, factor=0)
        self.session.save_document_to_backup()
        before = self.freeze()
        with patch.object(self.session, "_document_bytes", side_effect=viewer.DocumentError("document_too_large", "fixture budget")):
            with self.assertRaises(viewer.DocumentError):
                self.run_op("scale", target, factor=2)
        self.assertEqual(self.freeze(), before)


if __name__ == "__main__":
    unittest.main()
