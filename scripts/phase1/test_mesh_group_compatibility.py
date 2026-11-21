import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "phase0"))

import viewer
from test_mesh_operations import cube


class MeshGroupSessionCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.backup = Path(self.temporary.name) / "saved.json"
        self.session = viewer.Session(document_backup_path=self.backup)
        mesh = cube()
        source = "\n".join("v " + " ".join(map(str, point)) for point in mesh["vertices"])
        source += "\n" + "\n".join("f " + " ".join(str(i + 1) for i in face) for face in mesh["triangles"])
        self.mid = self.session.import_mesh(source.encode(), "cube.obj", "mm")["imported_mesh_id"]

    @staticmethod
    def encode(value):
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()

    def frozen_bytes(self):
        return {
            "document": self.session._document_bytes()[1],
            "history": self.encode(viewer._history_definitions(self.session.dag)),
            "backup": self.backup.read_bytes(),
            "selection": self.encode({
                "legacy": self.session.dag.selection,
                "filtered": self.session.selection_filter_payload(),
            }),
        }

    def operation(self, command, **params):
        return self.session.mesh_operation(command, {"target_mesh_id": self.mid, **params})

    def test_ambiguous_overlapping_and_noncovering_partition_edits_are_byte_atomic(self):
        cases = ({"only": [0, 1]}, {"all": list(range(12)), "overlap": [0]},
                 {" ": list(range(12))}, {})
        for groups in cases:
            with self.subTest(groups=groups):
                self.session.edit(self.mid, {"face_groups": groups})
                self.session.select("mesh_body", self.mid)
                self.session.set_selection_filters({"enabled_kinds": ["mesh_body", "mesh_face_group"]})
                self.session.pick_selection({"kind": "mesh_body", "id": self.mid})
                if groups and next(iter(groups)).strip():
                    group = next(iter(groups))
                    selected = self.session.pick_selection({
                        "kind": "mesh_face_group", "id": f"{self.mid}:mesh_face_group:{group}",
                    })
                    self.assertEqual(selected["selection"]["triangle_indices"], groups[group])
                self.session.save_document_to_backup()
                before = self.frozen_bytes()
                for command, params in (("create_face_group", {"triangle_ids": ["t0"], "group_id": "new"}),
                                        ("delete_faces", {"triangle_ids": ["t0"]}),
                                        ("remesh", {"max_edge_length": 8})):
                    with self.subTest(command=command), self.assertRaises(viewer.HistoryReplayError):
                        self.operation(command, **params)
                    self.assertEqual(self.frozen_bytes(), before)

    def test_sparse_named_groups_remain_selectable_after_geometry_only_processing(self):
        groups = {"G_TOP": [0, 1]}
        self.session.edit(self.mid, {"face_groups": groups})
        self.operation("scale", factor=2)
        self.assertEqual(self.session.dag.mesh_bodies[self.mid]["face_groups"], groups)
        self.session.set_selection_filters({"enabled_kinds": ["mesh_face_group"]})
        selected = self.session.pick_selection({"kind": "mesh_face_group", "id": f"{self.mid}:mesh_face_group:G_TOP"})
        self.assertEqual(selected["selection"]["members"], ["t0", "t1"])
        self.assertEqual(selected["selection"]["triangle_indices"], [0, 1])

    def test_processed_groups_save_open_and_replay_as_named_groups(self):
        self.operation("generate_face_groups")
        self.operation("create_face_group", triangle_ids=["t0", "t1"], group_id="top")
        self.operation("remesh", max_edge_length=8)
        expected = copy.deepcopy(self.session.dag.mesh_bodies)
        self.assertIsInstance(expected[self.mid]["face_groups"], dict)
        self.assertIn("top", expected[self.mid]["face_groups"])
        saved = self.session.save_document_to_backup()
        reopened = viewer.Session(document_backup_path=Path(self.temporary.name) / "reopened.json")
        reopened.load_document(json.loads(saved))
        self.assertEqual(reopened.dag.mesh_bodies, expected)
        replayed = viewer._fresh_dag(viewer._history_definitions(reopened.dag))
        self.assertEqual(replayed.mesh_bodies, expected)
        self.assertEqual(reopened.save_document(), self.session.save_document())
        reopened.set_selection_filters({"enabled_kinds": ["mesh_face_group"]})
        selected = reopened.pick_selection({"kind": "mesh_face_group", "id": f"{self.mid}:mesh_face_group:top"})
        self.assertEqual(selected["selection"]["triangle_indices"], expected[self.mid]["face_groups"]["top"])


if __name__ == "__main__":
    unittest.main()
