from __future__ import annotations

import copy
import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import viewer
from viewer import DocumentError, Session
MeshImportError = viewer._hist._mesh_import.MeshImportError


ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "fixtures"


class MeshInsertSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.backup_path = Path(self.temporary.name) / "last-saved-document.json"
        self.session = Session(document_backup_path=self.backup_path)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def state(self) -> dict:
        return {
            "history": copy.deepcopy(viewer._history_definitions(self.session.dag)),
            "bodies": list(self.session.dag.bodies),
            "body_volumes": {
                body_id: body.volume() for body_id, body in self.session.dag.bodies.items()
            },
            "mesh_bodies": copy.deepcopy(self.session.dag.mesh_bodies),
            "scene_bbox": copy.deepcopy(self.session.dag.scene_bbox),
            "selection": copy.deepcopy(self.session.dag.selection),
            "undo": copy.deepcopy(self.session.undo_stack),
            "redo": copy.deepcopy(self.session.redo_stack),
            "components": copy.deepcopy(self.session.components),
            "assembly": self.session.assembly.definition() if self.session.assembly else None,
        }

    def test_mesh_import_is_additive_separate_and_replays_without_source(self) -> None:
        solid_ids = list(self.session.dag.bodies)
        solid_volume = self.session.dag.body.volume()
        raw = (FIXTURES / "mesh-open-ascii.stl").read_bytes()

        result = self.session.import_mesh(raw, "open.stl", "cm", 2)
        body_id = result["imported_mesh_id"]
        body = self.session.dag.mesh_bodies[body_id]
        self.assertEqual(list(self.session.dag.bodies), solid_ids)
        self.assertAlmostEqual(self.session.dag.body.volume(), solid_volume)
        self.assertEqual(body["source_name"], "open.stl")
        self.assertEqual(body["selected_units"], "cm")
        self.assertEqual(body["scale"], 2.0)
        self.assertEqual(body["vertices"][1][0], 40.0)
        self.assertEqual(body["topology_warnings"][0]["code"], "open_surface")
        self.assertEqual(result["selection"], {"kind": "mesh_body", "id": body_id})
        self.assertEqual(self.session.dag.nodes[body_id].op, "mesh_insert")
        self.assertNotIn("mesh_insert", viewer._hist.CREATE_OPS)
        self.assertIsNone(self.session.assembly)
        self.assertEqual(self.session.components, {})

        document = self.session.save_document()
        reopened = Session(document_backup_path=self.backup_path)
        reopened.load_document(copy.deepcopy(document))
        self.assertEqual(reopened.dag.mesh_bodies, self.session.dag.mesh_bodies)
        self.assertEqual(viewer._history_definitions(reopened.dag), viewer._history_definitions(self.session.dag))
        reopened.undo()
        self.assertNotIn(body_id, reopened.dag.mesh_bodies)
        reopened.redo()
        self.assertEqual(reopened.dag.mesh_bodies[body_id], body)

        self.session.save_document_to_backup()
        recovered = Session(document_backup_path=self.backup_path)
        recovered.recover_document()
        self.assertEqual(recovered.dag.mesh_bodies[body_id], body)
        self.assertEqual(viewer._history_definitions(recovered.dag), viewer._history_definitions(self.session.dag))

    def test_invalid_mesh_preserves_session_and_last_saved_backup(self) -> None:
        self.session.apply("translate", {"offset": [1.0, 0.0, 0.0]})
        self.session.undo()
        self.session.dag.selection = {"kind": "face", "id": 0}
        saved = self.session.save_document_to_backup()
        before = self.state()
        backup_digest = hashlib.sha256(saved).hexdigest()

        with self.assertRaises(MeshImportError):
            self.session.import_mesh(b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 4\n", "bad.obj", "mm")

        self.assertEqual(self.state(), before)
        self.assertEqual(hashlib.sha256(self.backup_path.read_bytes()).hexdigest(), backup_digest)

    def test_mesh_import_coexists_with_an_assembly_without_becoming_a_component(self) -> None:
        self.session.assembly_action("slider")
        assembly = self.session.assembly.snapshot()
        components = copy.deepcopy(self.session.components)
        solid_ids = list(self.session.dag.bodies)

        result = self.session.import_mesh(
            (FIXTURES / "mesh-open-ascii.stl").read_bytes(), "open.stl", "mm"
        )

        self.assertEqual(self.session.assembly.snapshot(), assembly)
        self.assertEqual(self.session.components, components)
        self.assertEqual(list(self.session.dag.bodies), solid_ids)
        self.assertEqual(set(result["mesh_bodies"]), {result["imported_mesh_id"]})

    def test_repeated_mesh_imports_add_distinct_stable_history_bodies(self) -> None:
        source = (FIXTURES / "mesh-open-ascii.stl").read_bytes()
        first = self.session.import_mesh(source, "first.stl", "mm")["imported_mesh_id"]
        second = self.session.import_mesh(source, "second.stl", "mm")["imported_mesh_id"]

        self.assertNotEqual(first, second)
        self.assertEqual(set(self.session.dag.mesh_bodies), {first, second})
        self.assertEqual([node.id for node in self.session.dag.nodes.values() if node.op == "mesh_insert"], [first, second])
        self.session.undo()
        self.assertEqual(set(self.session.dag.mesh_bodies), {first})
        self.session.redo()
        self.assertEqual(set(self.session.dag.mesh_bodies), {first, second})

    def test_loaded_mesh_history_revalidates_indices_and_warnings(self) -> None:
        self.session.import_mesh(
            (FIXTURES / "mesh-open-ascii.stl").read_bytes(), "open.stl", "mm"
        )
        definitions = viewer._history_definitions(self.session.dag)
        mesh_node = next(node for node in definitions if node["op"] == "mesh_insert")
        mesh_node["params"]["triangles"][0][0] = len(mesh_node["params"]["vertices"])
        with self.assertRaises((DocumentError, viewer.HistoryReplayError)):
            viewer._fresh_dag(definitions)


if __name__ == "__main__":
    unittest.main()
