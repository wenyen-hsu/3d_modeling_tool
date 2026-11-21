import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viewer


class NativeBrepCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.session = viewer.Session(document_backup_path=Path(self.temporary.name) / "saved.json")
        self.session.dag.load_definitions([])

    def test_empty_model_and_typed_copy(self):
        self.assertEqual(self.session.payload()["body_components"], {})
        self.assertFalse(self.session.payload()["physical"]["model"]["available"])
        self.session.apply("surface_patch", {})
        sheet = self.session.dag.body
        self.assertEqual(sheet.copy().kind, "sheet")
        self.assertFalse(self.session.payload()["physical"]["part"]["available"])

    def test_native_provenance_roundtrip_and_mixed_compound(self):
        self.session.apply("native_extrude", {"output_mode": "new_component"})
        body = self.session.dag.body
        self.assertTrue(body.native_exact)
        self.assertTrue(body.copy().native_exact)
        self.assertTrue(self.session.component_bodies[self.session.dag.active_body_id].native_exact)
        reopened = viewer.Session(document_backup_path=Path(self.temporary.name) / "reopened.json")
        reopened.load_document(json.loads(self.session.save_document_to_backup()))
        self.assertTrue(reopened.dag.body.native_exact)
        safe = self.session.dag.safe
        faceted = safe.Solid("occt", body.copy().raw)
        self.assertFalse(safe.native_compound({"exact": body, "faceted": faceted}, ["exact", "faceted"]).native_exact)
        self.assertFalse(safe.native_modify("scale", {"factor": 2, "origin": [0, 0, 0]}, faceted).native_exact)

    def test_hole_and_thread_rejections_remain_atomic_in_native_assembly(self):
        self.session.apply("native_extrude", {"output_mode": "new_component"})
        self.session.save_document_to_backup()
        before = self.session._document_bytes()[1]
        backup = self.session.document_backup_path.read_bytes()
        selection = json.dumps(self.session.selection_filter_payload(), sort_keys=True)
        for op, params in (("hole", {"origin": [5, 5, 0]}), ("thread", {})):
            with self.subTest(op=op), self.assertRaisesRegex(viewer.HistoryReplayError, "unavailable while an assembly is displayed"):
                self.session.apply(op, params)
            self.assertEqual(self.session._document_bytes()[1], before)
            self.assertEqual(self.session.document_backup_path.read_bytes(), backup)
            self.assertEqual(json.dumps(self.session.selection_filter_payload(), sort_keys=True), selection)


if __name__ == "__main__":
    unittest.main()
