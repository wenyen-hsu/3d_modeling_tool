from __future__ import annotations

import copy
import json
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "phase1"))

from viewer import Session


FIXTURE = ROOT / "scripts" / "phase1" / "fixtures" / "cumulative-modeling-v1.cadworkbench.json"
EXPECTED = ROOT / "scripts" / "phase1" / "fixtures" / "cumulative-modeling-expected.json"


def close_vector(actual, expected, tolerance=1e-8):
    return len(actual) == len(expected) and all(
        math.isclose(float(a), float(e), rel_tol=0.0, abs_tol=tolerance)
        for a, e in zip(actual, expected)
    )


class CumulativeModelingTests(unittest.TestCase):
    def setUp(self):
        self.expected = json.loads(EXPECTED.read_text())
        self.document = json.loads(FIXTURE.read_text())
        self.session = Session()
        self.session.load_document(copy.deepcopy(self.document))

    def volumes(self, session):
        return {
            body_id: float(body.volume())
            for body_id, body in session.dag.bodies.items()
        }

    def assert_volumes(self, session, expected):
        actual = self.volumes(session)
        self.assertEqual(set(actual), set(expected))
        for body_id, volume in expected.items():
            self.assertAlmostEqual(actual[body_id], volume, places=6, msg=body_id)

    def test_sketch_edit_combine_roundtrip_and_slider_snapshot(self):
        expected = self.expected["expected_states"]
        self.assertEqual(self.document["version"], 1)
        self.assertEqual(set(self.session.dag.bodies), {"n1", "n3", "n4"})
        self.assert_volumes(self.session, expected["fixture_open"]["volumes_mm3"])

        sketch_node = self.session.dag.sketch_node_id()
        self.assertEqual(sketch_node, "n2")
        edited = self.session.sketch_action(
            "set_parameter", {"name": "width", "expression": "12"}
        )
        self.assertTrue(edited["ok"], edited.get("error"))
        self.assertEqual(self.session.dag.nodes["n3"].params["source_sketch_id"], sketch_node)
        self.assert_volumes(self.session, expected["width_parameter_12"]["volumes_mm3"])

        self.session.dag.select_body("n3")
        self.session.apply("combine", {
            "operation": "difference",
            "target_body_id": "n3",
            "tool_body_ids": ["n4"],
            "keep_tools": False,
        })
        self.assert_volumes(
            self.session, expected["difference_keep_tools_false"]["volumes_mm3"]
        )
        self.assertEqual(set(self.session.dag.bodies), {"n1", "n3"})
        combined_measurement = self.session.dag.safe.measure_solid(
            self.session.dag.bodies["n3"]
        )
        self.assertTrue(combined_measurement["available"], combined_measurement)
        self.assertTrue(close_vector(
            combined_measurement["centroid_mm"],
            expected["difference_keep_tools_false"]["centroids_mm"]["n3"],
            tolerance=1e-6,
        ))

        self.session.undo()
        self.assert_volumes(self.session, expected["undo_combine"]["volumes_mm3"])
        self.session.redo()
        self.assert_volumes(self.session, expected["redo_combine"]["volumes_mm3"])

        saved = self.session.save_document()
        reopened = Session()
        reopened.load_document(copy.deepcopy(saved))
        self.assertEqual(saved["version"], expected["saved_reopened"]["document_version"])
        self.assertEqual(set(reopened.dag.bodies), set(expected["saved_reopened"]["live_body_ids"]))
        self.assertEqual(reopened.dag.nodes["n3"].params["source_sketch_id"], "n2")
        self.assert_volumes(reopened, expected["redo_combine"]["volumes_mm3"])

        reopened.capture_component({
            "id": "unrelated_root",
            "name": "Unrelated root",
            "body_id": "n1",
        })
        reopened.capture_component({
            "id": "combined_child",
            "name": "Combined child",
            "body_id": "n3",
            "parent": "unrelated_root",
            "joint_id": "root_slider",
            "kind": "prismatic",
            "origin": [0.0, 0.0, 0.0],
            "axis": [0.0, 0.0, 1.0],
            "lower": -5.0,
            "upper": 5.0,
        })
        reopened.assembly_action("drive", {
            "joint": "root_slider",
            "axis": "distance",
            "start": 0.0,
            "end": 3.0,
            "steps": 2,
        })

        assembly_expected = expected["assembly_slider_plus_z_3"]
        physical = reopened.payload()["physical"]["assembly"]
        self.assertTrue(physical["available"], physical.get("reason"))
        self.assertAlmostEqual(physical["volume_mm3"], assembly_expected["volume_mm3"], places=6)
        self.assertAlmostEqual(physical["mass_kg"], assembly_expected["mass_kg"], delta=1e-11)
        self.assertTrue(close_vector(
            physical["centroid_mm"], assembly_expected["center_of_mass_mm"], tolerance=1e-6
        ))
        records = {row["id"]: row for row in physical["components"]}
        for component_id, centroid in assembly_expected["component_centroids_mm"].items():
            self.assertTrue(close_vector(
                records[component_id]["centroid_world_mm"], centroid, tolerance=1e-6
            ))

        snapshot = reopened.mcp_snapshot()
        self.assertEqual(set(reopened.dag.bodies), {"n1", "n3"})
        self.assertEqual(snapshot["assembly"]["joints"][0]["configuration"], [3.0])
        parts = {part["id"]: part["pose_matrix"] for part in snapshot["assembly"]["parts"]}
        self.assertTrue(close_vector([parts["unrelated_root"][i][j] for i, j in (
            (0, 0), (0, 1), (0, 2), (0, 3),
            (1, 0), (1, 1), (1, 2), (1, 3),
            (2, 0), (2, 1), (2, 2), (2, 3),
            (3, 0), (3, 1), (3, 2), (3, 3),
        )], [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]))
        self.assertTrue(close_vector(
            [parts["combined_child"][i][j] for i, j in ((0, 3), (1, 3), (2, 3))],
            [0, 0, 3],
        ))

        assembly_snapshot = copy.deepcopy(snapshot["assembly"])
        assembly_physical = copy.deepcopy(snapshot["physical"]["assembly"])
        reopened.undo()
        after_modeling_undo = reopened.mcp_snapshot()
        self.assertEqual(after_modeling_undo["assembly"], assembly_snapshot)
        self.assertEqual(after_modeling_undo["physical"]["assembly"], assembly_physical)
        self.assertEqual(set(reopened.dag.bodies), {"n1", "n3", "n4"})

    def test_intersection_retained_tool_selection_roundtrips(self):
        session = Session()
        target_id = session.apply("box", {
            "origin": [0.0, 0.0, 0.0],
            "length": 10.0,
            "width": 8.0,
            "height": 6.0,
        })["active_body_id"]
        tool_id = session.apply("box", {
            "origin": [6.0, 1.0, 1.0],
            "length": 6.0,
            "width": 6.0,
            "height": 4.0,
            "new_body": True,
        })["active_body_id"]
        combined = session.apply("combine", {
            "operation": "intersection",
            "target_body_id": target_id,
            "tool_body_ids": [tool_id],
            "keep_tools": True,
        })
        self.assertEqual(set(session.dag.bodies), {target_id, tool_id})
        self.assertEqual(combined["active_body_id"], target_id)
        target_part = combined["physical"]["part"]
        self.assertAlmostEqual(target_part["volume_mm3"], 96.0, places=6)
        self.assertEqual(target_part["centroid_mm"], [8.0, 4.0, 3.0])

        history = copy.deepcopy(session.dag.to_list())
        undo_stack = copy.deepcopy(session.undo_stack)
        redo_stack = copy.deepcopy(session.redo_stack)
        selected_tool = session.select_body(tool_id)
        self.assertEqual(session.dag.to_list(), history)
        self.assertEqual(session.undo_stack, undo_stack)
        self.assertEqual(session.redo_stack, redo_stack)
        self.assertEqual(selected_tool["document_status"]["state"], "modified")
        self.assertAlmostEqual(selected_tool["physical"]["part"]["volume_mm3"], 144.0, places=6)
        self.assertEqual(selected_tool["physical"]["part"]["centroid_mm"], [9.0, 4.0, 3.0])

        saved = session.save_document()
        self.assertEqual(saved["active_body_id"], tool_id)
        switched = session.select_body(target_id)
        self.assertEqual(switched["active_body_id"], target_id)
        self.assertAlmostEqual(switched["physical"]["part"]["volume_mm3"], 96.0, places=6)

        reopened = Session()
        payload = reopened.load_document(copy.deepcopy(saved))
        self.assertEqual(payload["active_body_id"], tool_id)
        self.assertEqual(set(reopened.dag.bodies), {target_id, tool_id})
        self.assertAlmostEqual(payload["physical"]["part"]["volume_mm3"], 144.0, places=6)
        self.assertEqual(payload["physical"]["part"]["centroid_mm"], [9.0, 4.0, 3.0])


if __name__ == "__main__":
    unittest.main()
