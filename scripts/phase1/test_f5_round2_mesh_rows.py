from __future__ import annotations

import copy
import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase0"))

import viewer
import test_f2_thread_rows as thread_rows
from test_f5_mesh_rows import mesh_file, readback_metrics, saved_meshes
from test_mesh_operations import cube, planar_fan


class Round2MeshRowTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.session = viewer.Session(document_backup_path=Path(self.directory.name) / "saved.json")

    def insert(self, mesh):
        return self.session.import_mesh(mesh_file(mesh["vertices"], mesh["triangles"], "obj"), "fixture.obj", "mm")["imported_mesh_id"]

    def reject(self, command, message):
        before = copy.deepcopy(self.session.dag.mesh_bodies)
        error = thread_rows.ThreadRowTests.assert_rejected_unchanged(self, self.session, command)
        self.assertIn(message, error)
        self.assertEqual(self.session.dag.mesh_bodies, before)

    def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_MESH_MODIFICATION_REDUCE_closed_cube_atomic(self):
        fan = self.insert(planar_fan())
        self.session.mesh_operation("reduce", {"target_mesh_id": fan, "target_triangle_count": 4})
        measured = readback_metrics(saved_meshes(self.session).dag.mesh_bodies[fan])
        self.assertEqual(measured["triangles"], 4)
        self.assertFalse(measured["watertight"])
        self.assertAlmostEqual(measured["area"], 100, delta=1e-6)
        target = self.insert(cube())
        self.session.mesh_operation("generate_face_groups", {"target_mesh_id": target})
        self.reject(lambda: self.session.mesh_operation("reduce", {"target_mesh_id": target,
                    "target_triangle_count": 1, "target_vertex_count": 1}), "target vertex count must be at least three")
        measured = readback_metrics(saved_meshes(self.session).dag.mesh_bodies[target])
        self.assertEqual(measured["triangles"], 12)
        self.assertTrue(measured["watertight"])
        self.assertTrue(measured["oriented"])
        self.assertAlmostEqual(measured["area"], 600, delta=1e-6)
        self.assertAlmostEqual(measured["volume"], 1000, delta=1e-6)

    def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_MESH_MODIFICATION_SEPARATE_provenance_readback(self):
        first = cube()
        vertices = first["vertices"] + [[x+20, y, z] for x, y, z in first["vertices"]]
        triangles = first["triangles"] + [[i+8 for i in face] for face in first["triangles"]]
        target = self.insert({"vertices": vertices, "triangles": triangles})
        outcome = self.session.mesh_operation("separate", {"target_mesh_id": target})["mesh_operation_result"]
        node = outcome["node_id"]
        restored = saved_meshes(self.session)
        self.assertEqual(restored.dag.mesh_operation_results[node]["source_components"], outcome["source_components"])
        self.assertEqual(len(outcome["mesh_body_ids"]), 2)
        total = 0
        for index, ident in enumerate(outcome["mesh_body_ids"]):
            provenance = outcome["source_components"][ident]
            self.assertEqual(provenance, {"source_mesh_id": target, "component_index": index,
                             "triangle_ids": [f"t{i}" for i in range(12*index, 12*(index+1))]})
            mesh = restored.dag.mesh_bodies[ident]
            measured = readback_metrics(mesh)
            self.assertEqual((measured["vertices"], measured["triangles"]), (8, 12))
            self.assertTrue(measured["watertight"])
            self.assertTrue(measured["oriented"])
            self.assertAlmostEqual(measured["area"], 600, delta=1e-6)
            self.assertAlmostEqual(measured["volume"], 1000, delta=1e-6)
            source_faces = {tuple(tuple(vertices[i]) for i in triangles[int(t[1:])]) for t in provenance["triangle_ids"]}
            output_faces = {tuple(tuple(mesh["vertices"][i]) for i in face) for face in mesh["triangles"]}
            self.assertEqual(output_faces, source_faces)
            total += measured["volume"]
        self.assertAlmostEqual(total, 2000, delta=1e-6)
        self.reject(lambda: self.session.mesh_operation("separate", {"target_mesh_id": outcome["mesh_body_ids"][0]}),
                    "separate requires at least two disconnected components")

    def test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_MESH_MODIFICATION_TEXTURE_EXTRUDE_saved_bytes(self):
        self.session.apply("box", {"length": 10, "width": 10, "height": 10})
        for heights in ([[1, 2], [3]], [[1, float("nan")], [3, 4]]):
            self.reject(lambda: self.session.apply("texture_extrude", {"heights": heights}),
                        "height raster must be rectangular with finite heights")
        self.session.apply("texture_extrude", {"heights": [[1, 2], [3, 4]]})
        restored = saved_meshes(self.session)
        mesh = restored.dag.body_meshes[restored.dag.active_body_id]
        vertices = [mesh["positions"][i:i+3] for i in range(0, len(mesh["positions"]), 3)]
        triangles = [mesh["indices"][i:i+3] for i in range(0, len(mesh["indices"]), 3)]
        measured = readback_metrics({"vertices": vertices, "triangles": triangles})
        self.assertTrue(measured["watertight"])
        self.assertTrue(measured["oriented"])
        self.assertGreater(measured["triangles"], 12)
        self.assertAlmostEqual(measured["volume"], 1250, delta=1e-4)
        self.assertAlmostEqual(measured["area"], 600 + 100 * math.sqrt(1.05), delta=1e-4)
        self.assertTrue({(0, 0, 11), (10, 0, 12), (0, 10, 13), (10, 10, 14)} <= set(map(tuple, vertices)))
        print("TEXTURE_EXTRUDE saved mesh readback:", measured)


if __name__ == "__main__":
    unittest.main()
