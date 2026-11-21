from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from viewer import HistoryReplayError, Session, _document_content_digest


FIXTURE = Path(__file__).resolve().parent / "fixtures" / "hi005-box.cadworkbench.json"


class UndoRedoTests(unittest.TestCase):
    def setUp(self) -> None:
        self.session = Session()
        self.session.load_document(json.loads(FIXTURE.read_text(encoding="utf-8")))

    def state(self, session: Session | None = None) -> dict:
        session = session or self.session
        return {
            "history": copy.deepcopy(session.dag.to_list()),
            "node_count": len(session.dag.order),
            "volume": session.dag.body.volume() if session.dag.body is not None else 0.0,
            "works": copy.deepcopy(session.dag.works.as_dict()),
            "selection": copy.deepcopy(session.dag.selection),
            "undo": copy.deepcopy(session.undo_stack),
            "redo": copy.deepcopy(session.redo_stack),
        }

    def test_three_edits_two_undo_one_redo_and_roundtrip(self) -> None:
        session = self.session
        before_invalid_press_pull = self.state()
        with self.assertRaises(HistoryReplayError):
            session.apply(
                "press_pull",
                {
                    "distance": 0.0,
                    "query": {"kind": "face", "near": [4.0, 1.5, 1.0], "normal": [1.0, 0.0, 0.0]},
                },
            )
        self.assertEqual(self.state(), before_invalid_press_pull)

        recorded = [(1, 24.0)]
        for operation, expected_count, expected_volume in (
            (lambda: session.edit("n1", {"length": 5.0}), 1, 30.0),
            (
                lambda: session.apply(
                    "press_pull",
                    {
                        "distance": 5.0 / 3.0,
                        "query": {"kind": "face", "near": [5.0, 1.5, 1.0], "normal": [1.0, 0.0, 0.0]},
                    },
                ),
                2,
                40.0,
            ),
            (lambda: session.edit("n2", {"distance": 2.5}), 2, 45.0),
        ):
            operation()
            recorded.append((len(session.dag.order), session.dag.body.volume()))
            self.assertEqual(recorded[-1][0], expected_count)
            self.assertAlmostEqual(recorded[-1][1], expected_volume, places=6)

        session.undo()
        self.assertEqual((len(session.dag.order), session.dag.body.volume()), recorded[2])
        session.undo()
        self.assertEqual((len(session.dag.order), session.dag.body.volume()), recorded[1])
        session.redo()
        self.assertEqual((len(session.dag.order), session.dag.body.volume()), recorded[2])

        document = session.save_document()
        reopened = Session()
        reopened.load_document(copy.deepcopy(document))
        self.assertEqual(reopened.save_document(), document)
        self.assertEqual(self.state(reopened), self.state(session))
        reopened.undo()
        self.assertEqual((len(reopened.dag.order), reopened.dag.body.volume()), recorded[1])
        reopened.redo()
        self.assertEqual((len(reopened.dag.order), reopened.dag.body.volume()), recorded[2])

    def test_failed_edit_and_apply_restore_model_works_selection_and_stacks(self) -> None:
        session = self.session
        session.edit("n1", {"length": 5.0})
        session.edit("n1", {"width": 4.0})
        session.undo()
        session.dag.selection = {"kind": "face", "id": 0}
        before = self.state()

        with self.assertRaises(HistoryReplayError):
            session.edit("n1", {"length": 0.0})
        self.assertEqual(self.state(), before)

        with self.assertRaises(HistoryReplayError):
            session.apply("box", {"length": 0.0})
        self.assertEqual(self.state(), before)

    def test_failed_sketch_result_is_atomic_and_keeps_redo(self) -> None:
        session = self.session
        session.sketch_action("line", {"a": [0.0, 0.0], "b": [4.0, 0.0]})
        sketch_id = session.dag.sketch_node_id()
        sketch = session.dag.nodes[sketch_id].params
        line_id, endpoints = next(iter(sketch["lines"].items()))
        session.sketch_action("constrain", {"kind": "horizontal", "a": line_id})
        session.sketch_action(
            "constrain",
            {"kind": "distance", "a": endpoints[0], "b": endpoints[1], "value": 4.0},
        )
        session.apply("translate", {"offset": [1.0, 0.0, 0.0]})
        session.undo()
        session.dag.selection = {"kind": "face", "id": 0}
        before = self.state()
        self.assertTrue(before["undo"])
        self.assertTrue(before["redo"])

        result = session.sketch_action("constrain", {"kind": "vertical", "a": line_id})
        self.assertFalse(result["ok"])
        self.assertIn("unsatisfied constraints", result["error"].lower())
        diagnostics = result["sketch_diagnostics"]
        self.assertEqual(diagnostics["failure_type"], "inconsistent_constraints")
        self.assertEqual(set(diagnostics["conflict_constraint_ids"]), {"c_w", "c8"})
        self.assertEqual(self.state(), before)

    def test_sketch_action_coalesces_nested_apply_and_edit(self) -> None:
        session = self.session
        before = copy.deepcopy(session.log)
        session.sketch_action("circle", {"center": [2.0, 2.0], "radius": 2.0})
        self.assertEqual(len(session.undo_stack), 1)
        self.assertEqual(session.undo_stack[0], [
            {key: node[key] for key in ("id", "op", "params", "query", "parents")}
            for node in before
        ])

        session.apply("sketch_extrude", {"distance": 3.0})
        stack_length = len(session.undo_stack)
        point_id = next(iter(session.dag.current_sketch()["points"]))
        result = session.sketch_action("drag", {"id": point_id, "u": 3.0, "v": 3.0})
        self.assertTrue(result["ok"])
        self.assertEqual(len(session.undo_stack), stack_length + 1)

    def test_new_edit_invalidates_redo_branch(self) -> None:
        session = self.session
        session.edit("n1", {"length": 5.0})
        session.edit("n1", {"width": 4.0})
        session.undo()
        self.assertTrue(session.redo_stack)

        session.edit("n1", {"height": 3.0})
        self.assertFalse(session.redo_stack)
        current = self.state()
        session.redo()
        self.assertEqual(self.state(), current)

    def test_noop_selection_replay_and_save_do_not_record(self) -> None:
        session = self.session
        session.edit("n1", {"length": 5.0})
        session.undo()
        undo_before = copy.deepcopy(session.undo_stack)
        redo_before = copy.deepcopy(session.redo_stack)

        session.edit("n1", {"length": 4.0})
        session.select("face", 0)
        session.replay()
        session.save_document()
        self.assertEqual(session.undo_stack, undo_before)
        self.assertEqual(session.redo_stack, redo_before)

    def test_reset_starts_a_fresh_history(self) -> None:
        session = self.session
        session.edit("n1", {"length": 5.0})
        session.undo()
        self.assertTrue(session.undo_stack or session.redo_stack)

        payload = session.reset()
        self.assertEqual(session.undo_stack, [])
        self.assertEqual(session.redo_stack, [])
        self.assertEqual(len(session.dag.order), 1)
        self.assertAlmostEqual(session.dag.body.volume(), 1000.0, places=6)
        self.assertEqual(payload["undo_redo"], {"can_undo": False, "can_redo": False})

    def test_empty_undo_and_redo_are_noops(self) -> None:
        session = self.session
        before = self.state()
        session.undo()
        session.redo()
        self.assertEqual(self.state(), before)
        self.assertEqual(session.payload()["undo_redo"], {"can_undo": False, "can_redo": False})

    def test_undo_redo_depth_is_bounded_to_fifty_snapshots(self) -> None:
        session = self.session
        volumes = [session.dag.body.volume()]
        for index in range(55):
            session.edit("n1", {"length": 4.01 + index * 0.01})
            volumes.append(session.dag.body.volume())

        self.assertEqual(len(session.undo_stack), 50)
        for _ in range(50):
            session.undo()
        self.assertEqual(len(session.undo_stack), 0)
        self.assertEqual(len(session.redo_stack), 50)
        self.assertEqual(session.dag.body.volume(), volumes[5])

        for _ in range(50):
            session.redo()
        self.assertEqual(len(session.undo_stack), 50)
        self.assertEqual(len(session.redo_stack), 0)
        self.assertEqual(session.dag.body.volume(), volumes[-1])

    def test_serialized_budget_evicts_old_snapshots_and_keeps_model_savable(self) -> None:
        session = self.session
        session.edit("n1", {"length": 5.0})
        snapshot_size = len(
            json.dumps(session.undo_stack[0], allow_nan=False, separators=(",", ":")).encode("utf-8")
        )
        empty_block_size = len(
            json.dumps(
                {"version": 1, "undo": [], "redo": []},
                allow_nan=False,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        byte_budget = empty_block_size + 3 * snapshot_size + 2

        with patch("viewer.MAX_UNDO_REDO_BYTES", byte_budget):
            volumes = []
            for index in range(10):
                length = 6.0 if index % 2 == 0 else 5.0
                session.edit("n1", {"length": length})
                volumes.append(session.dag.body.volume())
                document = session.save_document()
                encoded = json.dumps(
                    document["undo_redo"], allow_nan=False, separators=(",", ":")
                ).encode("utf-8")
                self.assertLessEqual(len(encoded), byte_budget)

            self.assertEqual(len(session.undo_stack), 3)
            session.undo()
            self.assertEqual(session.dag.body.volume(), volumes[-2])
            self.assertLessEqual(
                len(json.dumps(session.save_document()["undo_redo"], separators=(",", ":")).encode("utf-8")),
                byte_budget,
            )
            session.redo()
            self.assertEqual(session.dag.body.volume(), volumes[-1])
            self.assertLessEqual(
                len(json.dumps(session.save_document()["undo_redo"], separators=(",", ":")).encode("utf-8")),
                byte_budget,
            )

    def test_failed_candidate_undo_and_redo_preserve_live_state(self) -> None:
        session = self.session
        session.edit("n1", {"length": 5.0})
        session.dag.selection = {"kind": "face", "id": 0}
        session.undo_stack[-1][0]["op"] = "invalid_candidate"
        before = self.state()
        before_error = session.dag.last_error
        before_surface = copy.deepcopy(session._surface_measurement)
        before_measurements = copy.deepcopy(session._measurement_cache)
        with self.assertRaises(HistoryReplayError):
            session.undo()
        self.assertEqual(self.state(), before)
        self.assertEqual(session.dag.last_error, before_error)
        self.assertEqual(session._surface_measurement, before_surface)
        self.assertEqual(session._measurement_cache, before_measurements)

        redo_session = Session()
        redo_session.load_document(json.loads(FIXTURE.read_text(encoding="utf-8")))
        redo_session.edit("n1", {"length": 5.0})
        redo_session.undo()
        redo_session.dag.selection = {"kind": "face", "id": 0}
        redo_session.redo_stack[-1][0]["op"] = "invalid_candidate"
        before = self.state(redo_session)
        before_error = redo_session.dag.last_error
        before_surface = copy.deepcopy(redo_session._surface_measurement)
        before_measurements = copy.deepcopy(redo_session._measurement_cache)
        with self.assertRaises(HistoryReplayError):
            redo_session.redo()
        self.assertEqual(self.state(redo_session), before)
        self.assertEqual(redo_session.dag.last_error, before_error)
        self.assertEqual(redo_session._surface_measurement, before_surface)
        self.assertEqual(redo_session._measurement_cache, before_measurements)

    def test_legacy_document_loads_with_empty_stacks(self) -> None:
        document = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertNotIn("undo_redo", document)
        self.session.edit("n1", {"length": 5.0})
        self.session.load_document(document)
        self.assertEqual(self.session.undo_stack, [])
        self.assertEqual(self.session.redo_stack, [])

    def test_malformed_undo_redo_load_is_atomic(self) -> None:
        session = self.session
        session.edit("n1", {"length": 5.0})
        baseline = session.save_document()
        malformed = []

        wrong_version = copy.deepcopy(baseline)
        wrong_version["undo_redo"]["version"] = 2
        wrong_version["integrity"]["digest"] = _document_content_digest(wrong_version)
        malformed.append(wrong_version)

        invalid_history = copy.deepcopy(baseline)
        invalid_history["undo_redo"]["undo"][0][0]["op"] = "unknown_operation"
        invalid_history["integrity"]["digest"] = _document_content_digest(invalid_history)
        malformed.append(invalid_history)

        invalid_shape = copy.deepcopy(baseline)
        invalid_shape["undo_redo"]["undo"][0][0]["editable"] = ["length"]
        invalid_shape["integrity"]["digest"] = _document_content_digest(invalid_shape)
        malformed.append(invalid_shape)

        excessive_depth = copy.deepcopy(baseline)
        excessive_depth["undo_redo"]["undo"] *= 51
        excessive_depth["integrity"]["digest"] = _document_content_digest(excessive_depth)
        malformed.append(excessive_depth)

        excessive_history_nodes = copy.deepcopy(baseline)
        snapshot = excessive_history_nodes["undo_redo"]["undo"][0]
        excessive_history_nodes["undo_redo"]["undo"][0] = snapshot * 1001
        excessive_history_nodes["integrity"]["digest"] = _document_content_digest(excessive_history_nodes)
        malformed.append(excessive_history_nodes)

        excessive_size = copy.deepcopy(baseline)
        excessive_size["undo_redo"] = {
            "version": 1,
            "undo": [[{
                "id": "n1",
                "op": "box",
                "params": {"payload": "x" * (8 * 1024 * 1024 + 1)},
                "query": None,
                "parents": [],
            }]],
            "redo": [],
        }
        excessive_size["integrity"]["digest"] = _document_content_digest(excessive_size)
        malformed.append(excessive_size)

        for candidate in malformed:
            with self.subTest(candidate=candidate["undo_redo"].get("version")):
                with self.assertRaises(ValueError):
                    session.load_document(candidate)
                self.assertEqual(session.save_document(), baseline)


if __name__ == "__main__":
    unittest.main()
