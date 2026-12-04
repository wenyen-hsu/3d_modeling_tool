from __future__ import annotations

import copy
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from viewer import HistoryReplayError, Session, _encode_document_v2, _parse_document_bytes


class ModelingModesTests(unittest.TestCase):
    """FX-PARAM-TIMELINE: a 10 × 10 mm square extruded 10 mm from XY."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.backup = Path(temporary.name) / "last-saved.cadworkbench.json"
        self.session = Session(document_backup_path=self.backup)

    def profile_and_extrude(self):
        self.session.apply("sketch", {
            "points": {"a": [0, 0], "b": [10, 0], "c": [10, 10], "d": [0, 10]},
            "lines": {"ab": ["a", "b"], "bc": ["b", "c"], "cd": ["c", "d"], "da": ["d", "a"]},
            "circles": {},
        })
        return self.session.apply("sketch_extrude", {"distance": 10})

    def signature(self):
        return [
            (
                body_id,
                round(body.volume(), 8),
                tuple(round(value, 8) for corner in body.bounding_box(True) for value in corner),
                body.face_count(),
            )
            for body_id, body in self.session.dag.bodies.items()
        ]

    def assert_box(self, height, volume):
        self.assertAlmostEqual(self.session.dag.body.volume(), volume, delta=1e-6)
        low, high = self.session.dag.body.bounding_box(True)
        for value, expected in zip((*low, *high), (0, 0, 0, 10, 10, height)):
            self.assertAlmostEqual(value, expected, delta=1e-6)

    def pick_top(self, payload=None):
        state = self.session.payload() if payload is None else payload
        top = next(frame for frame in state["face_frames"] if frame["normal"][2] > 0.99)
        self.session.select("face", top["id"], state["active_body_id"], state["topology_revision"])
        return top

    def backup_hash(self):
        return hashlib.sha256(self.backup.read_bytes()).hexdigest()

    def assert_atomic_rejection(self, operation, error):
        self.session.save_document_to_backup()
        original = self.session.save_document()
        signature = self.signature()
        last_saved = self.backup_hash()
        revision = self.session.dag.topology_revision
        with self.assertRaisesRegex((HistoryReplayError, ValueError), error):
            operation()
        self.assertEqual(self.session.save_document(), original)
        self.assertEqual(self.signature(), signature)
        self.assertEqual(self.backup_hash(), last_saved)
        self.assertEqual(self.session.dag.topology_revision, revision)

    def test_parametric_modeling_mode(self):
        state = self.profile_and_extrude()
        self.assertEqual(state["modeling_mode"], "parametric")
        profile, feature = state["history"]
        self.assertEqual([profile["op"], feature["op"]], ["sketch", "sketch_extrude"])
        self.assertEqual(feature["parents"], [profile["id"]])
        self.assertEqual(feature["params"]["source_sketch_id"], profile["id"])
        self.assert_box(10, 1000)
        revised = self.session.edit(feature["id"], {"distance": 12})
        self.assertEqual([node["id"] for node in revised["history"]], [profile["id"], feature["id"]])
        self.assert_box(12, 1200)

        missing_profile = self.session.save_document()
        missing_profile["history"] = [copy.deepcopy(missing_profile["history"][-1])]
        missing_profile["history"][0]["parents"] = []
        self.assert_atomic_rejection(
            lambda: self.session.load_document(_encode_document_v2(missing_profile)[0]),
            "invalid source sketch reference",
        )

    def test_direct_modeling_mode(self):
        self.session.change_modeling_mode("direct")
        old_body = self.session.dag.active_body_id
        self.pick_top()
        state = self.session.apply("press_pull", {"distance": 2})
        self.assertEqual(state["modeling_mode"], "direct")
        self.assertEqual(state["history"], [])
        self.assertEqual(self.session.mcp_snapshot()["history"], [])
        self.assert_box(12, 1200)
        self.assertEqual(self.session.undo()["modeling_mode"], "direct")
        self.assert_box(10, 1000)
        self.assertEqual(self.session.redo()["history"], [])
        self.assert_box(12, 1200)

        self.session.apply("box")
        self.assertNotIn(old_body, self.session.dag.bodies)
        self.assert_atomic_rejection(
            lambda: self.session.apply("press_pull", {"body_id": old_body, "distance": 2}),
            "active body",
        )

    def test_change_to_direct_modeling_mode(self):
        state = self.profile_and_extrude()
        before = self.signature()
        self.assert_atomic_rejection(
            lambda: self.switch_with_failed_replay(), "recompute failed",
        )

        direct = self.session.change_modeling_mode("direct")
        self.assertEqual(self.signature(), before)
        self.assertEqual(direct["active_body_id"], state["active_body_id"])
        self.assertEqual(direct["modeling_mode"], "direct")
        self.assertEqual(direct["history"], [])
        self.assertEqual(direct["document_status"]["feature_count"], 0)
        self.assertFalse(direct["undo_redo"]["can_undo"])
        self.assertIsNone(direct["sketch"])
        self.assertEqual([node["op"] for node in self.session.save_document()["history"]], ["direct_model"])

    def switch_with_failed_replay(self):
        with patch.object(self.session.dag, "rebuild", side_effect=HistoryReplayError("recompute failed")):
            self.session.change_modeling_mode("direct")

    def test_change_to_parametric_modeling_mode(self):
        self.profile_and_extrude()
        self.session.change_modeling_mode("direct")
        old_state = self.session.payload()
        old_top = self.pick_top(old_state)
        self.session.apply("press_pull", {"distance": 2})
        before = self.signature()

        parametric = self.session.change_modeling_mode("parametric")
        self.assertEqual(parametric["modeling_mode"], "parametric")
        self.assertEqual(self.signature(), before)
        self.assertEqual([node["op"] for node in parametric["history"]], ["base_feature"])
        self.assertEqual(parametric["history"][0]["params"], {})
        self.assertIsNone(parametric["selection"])
        self.assert_atomic_rejection(
            lambda: self.session.select(
                "face", old_top["id"], old_state["active_body_id"], old_state["topology_revision"]
            ),
            "current face",
        )
        self.assert_atomic_rejection(
            lambda: self.session.apply("press_pull", {
                "distance": 2, "query": {
                    "kind": "face", "near": old_top["centroid"], "normal": old_top["normal"],
                },
            }),
            "current face",
        )
        self.pick_top()
        state = self.session.apply("press_pull", {"distance": 2})
        base, edit = state["history"]
        self.assertEqual([base["op"], edit["op"]], ["base_feature", "press_pull"])
        self.assertEqual(edit["parents"], [base["id"]])
        self.assert_box(14, 1400)

    def test_create_base_feature_requires_selected_body(self):
        direct = self.session.change_modeling_mode("direct")
        self.assert_box(10, 1000)
        self.assert_atomic_rejection(
            lambda: self.session.change_modeling_mode("create_base_feature"),
            "requires a selected",
        )
        base = self.session.change_modeling_mode("create_base_feature", direct["active_body_id"])
        self.assertEqual(base["active_body_id"], direct["active_body_id"])
        self.assertEqual(base["modeling_mode"], "parametric")
        self.assertEqual([node["op"] for node in base["history"]], ["base_feature"])
        self.assert_box(10, 1000)
        self.assert_atomic_rejection(
            lambda: self.session.edit(base["history"][0]["id"], {"distance": 123}),
            "no editable feature parameters",
        )

    def test_native_multibody_checkpoint_download_open_recovery(self):
        self.session.apply("cylinder", {"new_body": True, "origin": [30, 0, 0]})
        box, cylinder = self.session.dag.bodies
        self.session.select_body(box)
        before = self.signature()
        self.session.change_modeling_mode("direct")
        self.assertEqual(self.signature(), before)
        self.assertEqual(self.session.dag.active_body_id, box)
        self.assert_atomic_rejection(
            lambda: self.session.change_modeling_mode("create_base_feature", cylinder),
            "requires a selected",
        )
        saved = self.session.save_document_to_backup()
        self.assertEqual(self.session.backup_metadata()["feature_count"], 0)
        reopened = Session(document_backup_path=self.backup)
        with patch.dict(os.environ, {"CADWORKBENCH_REPLAY_CACHE": "0"}):
            initial = reopened.load_document(_parse_document_bytes(saved))
        self.assertEqual(initial["geometry_verification"]["status"], "unverified")
        reopened.wait_for_geometry_verification()
        self.session = reopened
        self.assertEqual(self.signature(), before)
        self.assertEqual(reopened.dag.active_body_id, box)
        reopened.change_modeling_mode("create_base_feature", box)
        parametric = reopened.save_document()
        reopened.load_document(parametric)
        self.assertEqual(reopened.undo()["modeling_mode"], "direct")
        self.assertEqual(reopened.redo()["modeling_mode"], "parametric")
        self.assertEqual(self.signature(), before)
        with patch.dict(os.environ, {"CADWORKBENCH_REPLAY_CACHE": "0"}):
            initial = reopened.recover_document()
        self.assertEqual(initial["geometry_verification"]["status"], "unverified")
        reopened.wait_for_geometry_verification()
        recovered = reopened.payload()
        self.assertEqual(recovered["modeling_mode"], "direct")
        self.assertEqual(self.signature(), before)
        self.assertEqual(self.backup.read_bytes(), saved)

    def test_invalid_checkpoint_does_not_replace_live_model(self):
        self.session.change_modeling_mode("direct")
        corrupt = self.session.save_document()
        corrupt["history"][0]["params"]["bodies"][0]["brep"] = "not a solid"
        self.assert_atomic_rejection(
            lambda: self.session.load_document(_encode_document_v2(corrupt)[0]),
            "invalid native solid snapshot",
        )


if __name__ == "__main__":
    unittest.main()
