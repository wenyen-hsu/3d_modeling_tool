import copy
import hashlib
import math
import unittest

import viewer


class NativeExtensionTests(unittest.TestCase):
    def state(self, session):
        _, encoded = session._document_bytes()
        view = session.payload()
        return hashlib.sha256(encoded).hexdigest(), {
            key: view[key] for key in ("bodies", "selection", "assembly", "physical", "history", "document")
        }

    def unchanged_rejection(self, session, error, action):
        before = self.state(session)
        with self.assertRaisesRegex((ValueError, viewer.HistoryReplayError), error):
            action()
        self.assertEqual(self.state(session), before)

    def build_link_fixture(self):
        source = viewer.Session()
        source.set_document_name("DOC-PART-A")
        body_id = source.apply("box")["active_body_id"]
        source.assembly_action("publish_link_source")
        source_doc = source.save_document()
        target = viewer.Session()
        target.apply("box", {"length": 5})
        target.capture_component({"id": "ROOT"})
        target.capture_component({"id": "C1", "parent": "ROOT", "kind": "fixed", "origin": [5, 0, 0]})
        return source, source_doc, body_id, target

    def assert_occurrence(self, session, pid, x_min, x_max, volume):
        view = session.payload()
        part = next(row for row in view["assembly"]["parts"] if row["id"] == pid)
        self.assertAlmostEqual(part["bbox"]["min"][0], x_min, places=5)
        self.assertAlmostEqual(part["bbox"]["max"][0], x_max, places=5)
        measured = next(row for row in view["physical"]["assembly"]["components"] if row["id"] == pid)
        self.assertAlmostEqual(measured["volume_mm3"], volume)

    def roundtrip(self, session):
        restored = viewer.Session()
        restored.load_document(session.save_document())
        self.assertEqual(restored._document_bytes()[1], session._document_bytes()[1])
        return restored

    def test_external_link_identity_refresh_and_unresolved_source(self):
        source, source_doc, body_id, target = self.build_link_fixture()
        old_bytes = source._document_bytes()[1]
        data = {"id": "C2", "source": source_doc, "origin": [20, 0, 0]}
        target.assembly_action("external_component", data)
        target.assembly_action("insert_component", {**data, "id": "FrozenCopy", "origin": [40, 0, 0]})
        target.assembly_action("break_link", {"id": "FrozenCopy"})
        self.assert_occurrence(target, "C2", 20, 30, 1000)
        self.assertEqual(source._document_bytes()[1], old_bytes)
        reference = target.components["C2"]["external"]
        self.assertEqual(reference["source_id"], source_doc["link_source_id"])
        self.assertTrue(reference["linked"])
        missing = copy.deepcopy(source_doc)
        del missing["link_source_id"]
        missing, _ = viewer._encode_document_v2(missing)
        self.unchanged_rejection(target, "published link ID", lambda: target.assembly_action(
            "external_component", {**data, "id": "Missing", "source": missing}
        ))
        source.edit(body_id, {"length": 12})
        new_source = source.save_document()
        target = self.roundtrip(target)
        target.assembly_action("refresh_link", {"id": "C2", "source": new_source})
        self.assert_occurrence(target, "C2", 20, 32, 1200)
        self.assert_occurrence(target, "FrozenCopy", 40, 50, 1000)
        self.unchanged_rejection(target, "active external link", lambda: target.assembly_action(
            "refresh_link", {"id": "FrozenCopy", "source": new_source}
        ))
        other = viewer.Session()
        other.apply("box")
        other.assembly_action("publish_link_source")
        self.unchanged_rejection(target, "does not match", lambda: target.assembly_action(
            "refresh_link", {"id": "C2", "source": other.save_document()}
        ))

    def test_insert_component_adds_one_occurrence_and_rejects_nonfinite_placement(self):
        _, source_doc, body_id, target = self.build_link_fixture()
        original_parts = target.payload()["assembly"]["parts"]
        data = {"id": "C_NEW", "body_id": body_id, "source": source_doc, "origin": [20, 0, 0]}
        result = target.assembly_action("insert_component", data)
        self.assertEqual(result["assembly"]["parts"][:-1], original_parts)
        self.assertEqual(len(result["assembly"]["parts"]), len(original_parts) + 1)
        self.assert_occurrence(target, "C_NEW", 20, 30, 1000)
        self.unchanged_rejection(target, "finite", lambda: target.assembly_action(
            "insert_component", {**data, "id": "Bad", "origin": [math.inf, 0, 0]}
        ))

    def test_derive_selected_solid_preserves_source_and_rejects_empty_selection(self):
        source, source_doc, body_id, target = self.build_link_fixture()
        source_before = self.state(source)
        data = {"id": "Derived", "body_id": body_id, "source": source_doc, "parent": "C1",
                "origin": [30, 0, 0]}
        result = target.assembly_action("insert_derive", data)
        self.assert_occurrence(target, "Derived", 30, 40, 1000)
        self.assertEqual(target.components["Derived"]["external"]["body_id"], body_id)
        self.assertEqual(result["assembly"]["joints"][-1]["parent"], "C1")
        self.assertEqual(self.state(source), source_before)
        self.unchanged_rejection(target, "select a source solid", lambda: target.assembly_action(
            "insert_derive", {**data, "id": "Empty", "body_id": None}
        ))

    def test_fastener_stack_native_bore_intervals_and_missing_layer(self):
        session = viewer.Session()
        session.apply("cylinder", {"radius": 3, "height": 8, "origin": [5, 5, 0]})
        session.capture_component({"id": "M6"})
        for pid, height, offset in (("P1", 2, 0), ("P2", 3, 2), ("W", 1, 5), ("OVER", 3, 1)):
            plate = viewer.Session()
            plate.apply("box", {"height": height})
            plate.apply("hole", {"origin": [5, 5, -1], "diameter": 6.5, "depth": height + 2})
            plate.assembly_action("publish_link_source")
            session.assembly_action("insert_component", {
                "id": pid, "parent": "M6", "origin": [0, 0, offset],
                "source": plate.save_document(), "body_id": plate.dag.active_body_id,
            })
        before = self.state(session)
        data = {"bolt": "M6", "diameter_mm": 6, "layers": ["W", "P2", "P1"]}
        report = session.assembly_action("fastener_stack", data)["fastener_stack"]
        self.assertEqual([row["id"] for row in report["layers"]], ["P1", "P2", "W"])
        for row, expected in zip(report["layers"], (2, 3, 1), strict=True):
            self.assertAlmostEqual(row["thickness_mm"], expected)
        self.assertAlmostEqual(report["thickness_mm"], 6)
        self.assertAlmostEqual(report["exposed_mm"], 2)
        self.assertTrue(report["coaxial"])
        self.assertEqual(self.state(session), before)
        for layers in (["P1", "W"], ["P1", "OVER", "W"]):
            self.unchanged_rejection(session, "missing or overlapping", lambda: session.assembly_action(
                "fastener_stack", {**data, "layers": layers}
            ))

    def test_raster_relief_corner_heights_volume_replay_undo_and_invalid_grid(self):
        session = viewer.Session()
        session.apply("box")
        self.unchanged_rejection(session, "rectangular", lambda: session.apply(
            "texture_extrude", {"heights": [[1, 2], [3]]},
        ))
        self.unchanged_rejection(session, "finite heights", lambda: session.apply(
            "texture_extrude", {"heights": [[1, math.nan], [3, 4]]},
        ))
        result = session.apply("texture_extrude", {"heights": [[1, 2], [3, 4]]})
        for key, expected in (("base", 1000), ("added", 250), ("total", 1250)):
            self.assertAlmostEqual(result["texture_extrude"][key + "_volume_mm3"], expected)
        points = set(zip(*(iter(result["positions"]),) * 3))
        self.assertTrue({(0, 0, 11), (10, 0, 12), (0, 10, 13), (10, 10, 14)} <= points)
        restored = self.roundtrip(session)
        self.assertAlmostEqual(restored.replay()["volume"], 1250)
        self.assertAlmostEqual(restored.undo()["volume"], 1000)
        self.assertAlmostEqual(restored.redo()["volume"], 1250)


if __name__ == "__main__":
    unittest.main()
