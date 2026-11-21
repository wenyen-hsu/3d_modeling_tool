from __future__ import annotations

import copy
import json
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from viewer import DocumentError, HistoryReplayError, Session, _document_content_digest


def add_box(
    session: Session,
    origin=(0.0, 0.0, 0.0),
    size=(10.0, 10.0, 10.0),
    *,
    new_body: bool = True,
) -> str:
    params = {
        "origin": list(origin),
        "length": size[0],
        "width": size[1],
        "height": size[2],
    }
    if new_body:
        params["new_body"] = True
    session.apply("box", params)
    return session.dag.active_body_id


def combine(session: Session, operation: str, target: str, tools: list[str], keep_tools=False):
    return session.apply(
        "combine",
        {
            "operation": operation,
            "target_body_id": target,
            "tool_body_ids": tools,
            "keep_tools": keep_tools,
        },
    )


def body_state(session: Session) -> dict:
    return {
        "history": copy.deepcopy(session.dag.to_list()),
        "active_body_id": session.dag.active_body_id,
        "selection": copy.deepcopy(session.dag.selection),
        "bodies": {
            body_id: (body.volume(), body.bounding_box())
            for body_id, body in session.dag.bodies.items()
        },
        "undo": copy.deepcopy(session.undo_stack),
        "redo": copy.deepcopy(session.redo_stack),
    }


def solid_state(body) -> tuple[float, tuple[tuple[float, ...], tuple[float, ...]]]:
    lo, hi = body.bounding_box()
    return body.volume(), (tuple(lo), tuple(hi))


class SolidCombineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.session = Session()

    def target_and_tool(self, tool_origin=(5.0, 0.0, 0.0), tool_size=(10.0, 10.0, 10.0)):
        target_id = add_box(self.session, new_body=False)
        tool_id = add_box(self.session, tool_origin, tool_size)
        return target_id, tool_id

    def test_box_and_cylinder_create_parameterized_stable_bodies(self) -> None:
        target_id = add_box(self.session, new_body=False)
        cylinder_origin = (20.0, 3.0, 4.0)
        self.session.apply(
            "cylinder",
            {
                "origin": list(cylinder_origin),
                "radius": 2.0,
                "height": 5.0,
                "new_body": True,
            },
        )
        cylinder_id = self.session.dag.active_body_id
        self.assertNotEqual(target_id, cylinder_id)
        self.assertEqual(set(self.session.dag.bodies), {target_id, cylinder_id})
        self.assertAlmostEqual(self.session.dag.bodies[cylinder_id].volume(), 20.0 * math.pi, places=5)
        lo, hi = self.session.dag.bodies[cylinder_id].bounding_box()
        for actual, expected in zip(lo, [18.0, 1.0, 4.0]):
            self.assertAlmostEqual(actual, expected, delta=0.02)
        for actual, expected in zip(hi, [22.0, 5.0, 9.0]):
            self.assertAlmostEqual(actual, expected, delta=0.02)
        self.assertEqual(self.session.dag.nodes[cylinder_id].params["origin"], list(cylinder_origin))
        self.assertEqual(self.session.dag.nodes[cylinder_id].params["radius"], 2.0)
        self.assertEqual(self.session.dag.nodes[cylinder_id].params["height"], 5.0)

        self.session.edit(cylinder_id, {"radius": 3.0, "origin": [25.0, 0.0, 0.0]})
        self.assertAlmostEqual(self.session.dag.bodies[cylinder_id].volume(), 45.0 * math.pi, places=5)
        self.assertEqual(self.session.dag.nodes[cylinder_id].id, cylinder_id)

    def test_parameterless_legacy_boolean_node_keeps_its_sample_result(self) -> None:
        self.session.apply("boolean", {})
        node = self.session.dag.nodes[self.session.dag.order[-1]]
        self.assertEqual(node.op, "boolean")
        self.assertEqual(node.params, {})
        expected = 4000.0 - 40.0 * math.pi
        self.assertAlmostEqual(self.session.dag.body.volume(), expected, places=5)
        self.session.replay()
        self.assertAlmostEqual(self.session.dag.body.volume(), expected, places=5)

    def test_face_and_edge_selection_requires_matching_active_body(self) -> None:
        target_id = add_box(self.session, new_body=False)
        tool_id = add_box(self.session, (20.0, 0.0, 0.0))
        face_id = self.session.dag.mesh["face_frames"][0]["id"]
        with self.assertRaises(ValueError):
            self.session.select("face", face_id)
        with self.assertRaises(ValueError):
            self.session.select("face", face_id, target_id)
        selected = self.session.select("face", face_id, self.session.dag.active_body_id)
        self.assertEqual(selected["selection"], {"kind": "face", "id": face_id})
        self.session.select_body(target_id)
        self.assertNotEqual(self.session.dag.active_body_id, tool_id)

    def test_selected_body_physical_payload_updates_volume_and_centroid(self) -> None:
        target_id = add_box(self.session, size=(2.0, 3.0, 4.0), new_body=False)
        tool_id = add_box(self.session, (20.0, 0.0, 0.0), (5.0, 6.0, 7.0))
        self.assertAlmostEqual(self.session.payload()["physical"]["part"]["volume_mm3"], 210.0, places=6)

        payload = self.session.select_body(target_id)
        part = payload["physical"]["part"]
        self.assertEqual(self.session.dag.active_body_id, target_id)
        self.assertAlmostEqual(part["volume_mm3"], 24.0, places=6)
        self.assertEqual(part["centroid_mm"], [1.0, 1.5, 2.0])
        self.assertNotEqual(target_id, tool_id)

    def test_payload_separates_active_body_bbox_from_scene_bbox(self) -> None:
        target_id = add_box(self.session, size=(2.0, 3.0, 4.0), new_body=False)
        add_box(self.session, (20.0, 0.0, 0.0), (5.0, 6.0, 7.0))
        scene_bbox = copy.deepcopy(self.session.dag.scene_bbox)
        payload = self.session.payload()
        self.assertEqual(payload["bbox"], self.session.dag.mesh["bbox"])
        self.assertEqual(payload["scene_bbox"], scene_bbox)
        self.assertGreater(payload["bbox"]["max"][0], payload["bbox"]["min"][0])

        payload = self.session.select_body(target_id)
        self.assertEqual(payload["bbox"], self.session.dag.mesh["bbox"])
        self.assertNotEqual(payload["bbox"], payload["scene_bbox"])
        self.assertEqual(payload["scene_bbox"], scene_bbox)

    def test_component_capture_preserves_selected_body_and_validates_document_references(self) -> None:
        target_id = add_box(self.session, size=(2.0, 3.0, 4.0), new_body=False)
        add_box(self.session, (20.0, 0.0, 0.0), (5.0, 6.0, 7.0))
        self.assertNotEqual(target_id, self.session.dag.order[-1])
        self.session.select_body(target_id)
        self.session.capture_component({"id": "base"})

        component = self.session.components["base"]
        self.assertEqual(component["body_id"], target_id)
        self.assertAlmostEqual(self.session.component_bodies["base"].volume(), 24.0, places=6)
        assembly = self.session.payload()["physical"]["assembly"]
        self.assertAlmostEqual(assembly["volume_mm3"], 24.0, places=6)
        self.assertAlmostEqual(assembly["mass_kg"], 24.0 * 7850.0 / 1_000_000_000.0)

        document = self.session.save_document()
        reopened = Session()
        reopened.load_document(copy.deepcopy(document))
        self.assertEqual(reopened.components["base"]["body_id"], target_id)
        self.assertAlmostEqual(reopened.component_bodies["base"].volume(), 24.0, places=6)
        self.assertAlmostEqual(reopened.payload()["physical"]["assembly"]["volume_mm3"], 24.0, places=6)

        for body_id in ("missing-body", True):
            with self.subTest(body_id=body_id):
                invalid = copy.deepcopy(document)
                invalid["components"][0]["body_id"] = body_id
                invalid["integrity"]["digest"] = _document_content_digest(invalid)
                before = reopened.save_document()
                with self.assertRaises(DocumentError):
                    reopened.load_document(invalid)
                self.assertEqual(reopened.save_document(), before)

        legacy = copy.deepcopy(document)
        legacy["components"][0].pop("body_id")
        legacy["integrity"]["digest"] = _document_content_digest(legacy)
        legacy_session = Session()
        legacy_session.load_document(legacy)
        self.assertNotIn("body_id", legacy_session.components["base"])
        self.assertNotIn("body_id", legacy_session.save_document()["components"][0])

    def test_single_body_component_capture_keeps_legacy_snapshot_shape(self) -> None:
        self.session.apply("translate", {"offset": [1.0, 0.0, 0.0]})
        self.session.capture_component({"id": "single"})
        component = self.session.components["single"]
        self.assertEqual(set(component), {"id", "name", "material", "history"})
        self.assertEqual(set(self.session.save_document()["components"][0]), set(component))

    def test_fresh_sketch_preserves_additive_sketch_bodies_and_combine_dependencies(self) -> None:
        self.session.apply("sketch_extrude", {"distance": 3.0})
        first_sketch_body = self.session.dag.active_body_id
        self.session.apply("box", {
            "origin": [20.0, 0.0, 0.0], "length": 4.0, "width": 4.0, "height": 4.0,
            "new_body": True,
        })
        second_body = self.session.dag.active_body_id

        self.session.apply("sketch", {})
        self.assertIn(first_sketch_body, self.session.dag.nodes)
        self.assertIn(second_body, self.session.dag.nodes)
        self.session.apply("sketch_extrude", {"distance": 3.0, "new_body": True})
        additive_sketch_body = self.session.dag.active_body_id
        self.assertEqual(set(self.session.dag.bodies), {first_sketch_body, second_body, additive_sketch_body})

        combine(self.session, "union", first_sketch_body, [second_body], keep_tools=False)
        combine_id = self.session.dag.order[-1]
        surviving_bodies = set(self.session.dag.bodies)
        self.session.apply("sketch", {})
        self.assertIn(combine_id, self.session.dag.nodes)
        self.assertEqual(set(self.session.dag.bodies), surviving_bodies)

        document = self.session.save_document()
        reopened = Session()
        reopened.load_document(copy.deepcopy(document))
        self.assertIn(combine_id, reopened.dag.nodes)
        self.assertEqual(set(reopened.dag.bodies), surviving_bodies)

    def test_pre_fillet_copies_are_retained_per_body(self) -> None:
        target_id = add_box(self.session, new_body=False)
        self.session.apply("fillet", {"radius": 0.5})
        self.assertIsNotNone(self.session.dag._pre_fillets[target_id])
        self.session.apply("box", {"origin": [20, 0, 0], "new_body": True})
        tool_id = self.session.dag.active_body_id
        self.assertIsNone(self.session.dag._pre_fillets[tool_id])
        filleted_volume = self.session.dag.bodies[target_id].volume()
        tool_state = solid_state(self.session.dag.bodies[tool_id])

        self.session.select_body(tool_id)
        with self.assertRaises(HistoryReplayError):
            self.session.apply("unfillet_replay", {})
        self.assertAlmostEqual(self.session.dag.bodies[target_id].volume(), filleted_volume, places=6)
        self.assertEqual(solid_state(self.session.dag.bodies[tool_id]), tool_state)

        self.session.select_body(target_id)
        self.session.apply("unfillet_replay", {})
        self.assertAlmostEqual(self.session.dag.bodies[target_id].volume(), 1000.0, places=6)
        self.assertEqual(solid_state(self.session.dag.bodies[tool_id]), tool_state)

    def test_reset_discards_registry_and_selects_the_default_body(self) -> None:
        add_box(self.session, new_body=False)
        add_box(self.session, (20.0, 0.0, 0.0))
        payload = self.session.reset()
        self.assertEqual(len(self.session.dag.bodies), 1)
        self.assertEqual(self.session.dag.active_body_id, self.session.dag.order[-1])
        self.assertEqual(payload["active_body_id"], self.session.dag.active_body_id)
        self.assertEqual(self.session.dag.scene_bbox, self.session.dag.mesh["bbox"])

    def test_overlapping_target_boolean_volumes_and_inputs_are_unchanged(self) -> None:
        for operation, expected in (("union", 1500.0), ("difference", 500.0), ("intersection", 500.0)):
            with self.subTest(operation=operation):
                session = Session()
                target_id = add_box(session, new_body=False)
                tool_id = add_box(session, (5.0, 0.0, 0.0))
                inputs = {body_id: solid_state(body) for body_id, body in session.dag.bodies.items()}
                references = dict(session.dag.bodies)
                result = session.apply(
                    "combine",
                    {
                        "operation": operation,
                        "target_body_id": target_id,
                        "tool_body_ids": [tool_id],
                        "keep_tools": False,
                    },
                )
                self.assertAlmostEqual(session.dag.body.volume(), expected, places=6)
                self.assertEqual(session.dag.active_body_id, target_id)
                self.assertEqual(set(session.dag.bodies), {target_id})
                self.assertEqual(result["active_body_id"], target_id)
                for body_id, body in references.items():
                    self.assertEqual(solid_state(body), inputs[body_id])

    def test_tool_bodies_are_unioned_before_multi_tool_combine(self) -> None:
        for operation, expected in (("intersection", 12.0), ("difference", 988.0)):
            with self.subTest(operation=operation):
                session = Session()
                target_id = add_box(session, new_body=False)
                tool_a = add_box(session, (4.0, 4.0, 4.0), (2.0, 2.0, 2.0))
                tool_b = add_box(session, (5.0, 4.0, 4.0), (2.0, 2.0, 2.0))
                result = session.apply(
                    "combine",
                    {
                        "operation": operation,
                        "target_body_id": target_id,
                        "tool_body_ids": [tool_a, tool_b],
                        "keep_tools": True,
                    },
                )
                self.assertAlmostEqual(session.dag.bodies[target_id].volume(), expected, places=6)
                self.assertEqual(set(session.dag.bodies), {target_id, tool_a, tool_b})
                self.assertEqual(len(result["bodies"]), 3)

    def test_keep_tools_false_and_true_preserve_target_identity(self) -> None:
        for keep_tools, expected_count in ((False, 1), (True, 2)):
            with self.subTest(keep_tools=keep_tools):
                session = Session()
                target_id = add_box(session, new_body=False)
                tool_id = add_box(session, (5.0, 0.0, 0.0))
                source_tool = session.dag.bodies[tool_id]
                source_state = solid_state(source_tool)
                combine(session, "union", target_id, [tool_id], keep_tools)
                self.assertEqual(session.dag.active_body_id, target_id)
                self.assertEqual(len(session.dag.bodies), expected_count)
                if keep_tools:
                    self.assertEqual(solid_state(session.dag.bodies[tool_id]), source_state)
                self.assertEqual(solid_state(source_tool), source_state)

    def test_disjoint_union_is_composite_and_disjoint_cut_leaves_target(self) -> None:
        for operation, expected in (("union", 2000.0), ("difference", 1000.0)):
            with self.subTest(operation=operation):
                session = Session()
                target_id = add_box(session, new_body=False)
                tool_id = add_box(session, (20.0, 0.0, 0.0))
                result = combine(session, operation, target_id, [tool_id])
                self.assertAlmostEqual(session.dag.body.volume(), expected, places=6)
                self.assertEqual(set(session.dag.bodies), {target_id})
                self.assertEqual(result["bodies"][0]["id"], target_id)

    def test_empty_full_subtraction_and_face_touch_fail_atomically(self) -> None:
        cases = (
            ("intersection", (20.0, 0.0, 0.0), (10.0, 10.0, 10.0)),
            ("difference", (0.0, 0.0, 0.0), (10.0, 10.0, 10.0)),
            ("intersection", (10.0, 0.0, 0.0), (10.0, 10.0, 10.0)),
        )
        for operation, tool_origin, tool_size in cases:
            with self.subTest(operation=operation, origin=tool_origin):
                session = Session()
                target_id = add_box(session, new_body=False)
                tool_id = add_box(session, tool_origin, tool_size)
                before = body_state(session)
                with self.assertRaises(HistoryReplayError):
                    combine(session, operation, target_id, [tool_id])
                self.assertEqual(body_state(session), before)

    def test_invalid_operand_ids_types_and_operations_fail_without_mutation(self) -> None:
        target_id, tool_id = self.target_and_tool()
        invalid = (
            {"operation": "xor", "target_body_id": target_id, "tool_body_ids": [tool_id], "keep_tools": False},
            {"operation": "union", "target_body_id": target_id, "tool_body_ids": [], "keep_tools": False},
            {"operation": "union", "target_body_id": target_id, "tool_body_ids": [target_id], "keep_tools": False},
            {"operation": "union", "target_body_id": target_id, "tool_body_ids": [tool_id, tool_id], "keep_tools": False},
            {"operation": "union", "target_body_id": "missing", "tool_body_ids": [tool_id], "keep_tools": False},
            {"operation": "union", "target_body_id": target_id, "tool_body_ids": ["missing"], "keep_tools": False},
            {"operation": "union", "target_body_id": target_id, "tool_body_ids": [tool_id], "keep_tools": "false"},
            {"operation": "union", "target_body_id": target_id, "tool_body_ids": [tool_id], "keep_tools": 1},
            {"operation": "union", "target_body_id": 3, "tool_body_ids": [tool_id], "keep_tools": False},
            {"operation": "union", "target_body_id": target_id, "tool_body_ids": (tool_id,), "keep_tools": False},
        )
        for params in invalid:
            with self.subTest(params=params):
                before = body_state(self.session)
                with self.assertRaises(HistoryReplayError):
                    self.session.apply("combine", params)
                self.assertEqual(body_state(self.session), before)

    def test_consumed_body_reference_fails_atomically(self) -> None:
        target_id, tool_id = self.target_and_tool()
        combine(self.session, "union", target_id, [tool_id], keep_tools=False)
        before = body_state(self.session)
        with self.assertRaises(HistoryReplayError):
            combine(self.session, "difference", target_id, [tool_id])
        self.assertEqual(body_state(self.session), before)

    def test_active_body_selection_is_non_model_and_modifiers_pin_selected_target(self) -> None:
        target_id = add_box(self.session, new_body=False)
        other_id = add_box(self.session, (20.0, 0.0, 0.0))
        history = copy.deepcopy(self.session.dag.to_list())
        undo = copy.deepcopy(self.session.undo_stack)
        self.session.select_body(target_id)
        self.assertEqual(self.session.dag.active_body_id, target_id)
        self.assertEqual(self.session.dag.to_list(), history)
        self.assertEqual(self.session.undo_stack, undo)

        before_target = solid_state(self.session.dag.bodies[target_id])
        before_other = solid_state(self.session.dag.bodies[other_id])
        self.session.select_body(other_id)
        self.session.apply("translate", {"offset": [0.0, 5.0, 0.0]})
        modifier = self.session.dag.nodes[self.session.dag.order[-1]]
        self.assertEqual(modifier.params["body_id"], other_id)
        self.assertEqual(solid_state(self.session.dag.bodies[target_id]), before_target)
        self.assertNotEqual(solid_state(self.session.dag.bodies[other_id]), before_other)
        self.assertEqual(self.session.dag.active_body_id, other_id)

    def test_upstream_edit_replays_combine_with_stable_creator_ids(self) -> None:
        target_id, tool_id = self.target_and_tool()
        combine(self.session, "union", target_id, [tool_id])
        combine_id = self.session.dag.order[-1]
        self.assertAlmostEqual(self.session.dag.body.volume(), 1500.0, places=6)
        self.session.edit(tool_id, {"length": 8.0})
        self.assertEqual(self.session.dag.order[-1], combine_id)
        self.assertEqual(self.session.dag.nodes[combine_id].params["target_body_id"], target_id)
        self.assertEqual(self.session.dag.nodes[combine_id].params["tool_body_ids"], [tool_id])
        self.assertAlmostEqual(self.session.dag.body.volume(), 1300.0, places=6)

    def test_undo_redo_and_saved_reopened_documents_rederive_consumed_bodies(self) -> None:
        target_id, tool_id = self.target_and_tool()
        combine(self.session, "difference", target_id, [tool_id])
        self.assertEqual(set(self.session.dag.bodies), {target_id})
        self.assertAlmostEqual(self.session.dag.body.volume(), 500.0, places=6)

        saved = self.session.save_document()
        reopened = Session()
        reopened.load_document(copy.deepcopy(saved))
        self.assertEqual(set(reopened.dag.bodies), {target_id})
        self.assertEqual(reopened.dag.active_body_id, target_id)
        self.assertAlmostEqual(reopened.dag.body.volume(), 500.0, places=6)

        self.session.undo()
        self.assertEqual(set(self.session.dag.bodies), {target_id, tool_id})
        self.assertAlmostEqual(self.session.dag.body.volume(), 1000.0, places=6)
        self.session.redo()
        self.assertEqual(set(self.session.dag.bodies), {target_id})
        self.assertAlmostEqual(self.session.dag.body.volume(), 500.0, places=6)

        reopened.undo()
        self.assertEqual(set(reopened.dag.bodies), {target_id, tool_id})
        reopened.redo()
        self.assertEqual(set(reopened.dag.bodies), {target_id})

    def test_multi_body_creation_and_combine_definitions_roundtrip(self) -> None:
        target_id = add_box(self.session, new_body=False)
        self.session.apply(
            "cylinder",
            {"origin": [5.0, 5.0, 0.0], "radius": 2.0, "height": 10.0, "new_body": True},
        )
        tool_id = self.session.dag.active_body_id
        combine(self.session, "difference", target_id, [tool_id], keep_tools=True)
        document = self.session.save_document()
        reopened = Session()
        payload = reopened.load_document(json.loads(json.dumps(document)))
        self.assertEqual(set(reopened.dag.bodies), {target_id, tool_id})
        self.assertEqual(payload["active_body_id"], target_id)
        self.assertEqual(reopened.save_document(), document)
        self.assertEqual(reopened.dag.nodes[tool_id].op, "cylinder")

    def test_active_body_selection_roundtrips_after_intersection_and_undo_redo(self) -> None:
        target_id = add_box(self.session, size=(10.0, 8.0, 6.0), new_body=False)
        tool_id = add_box(self.session, (6.0, 1.0, 1.0), (6.0, 6.0, 4.0))
        combine(self.session, "intersection", target_id, [tool_id], keep_tools=True)
        target_part = self.session.payload()["physical"]["part"]
        self.assertAlmostEqual(target_part["volume_mm3"], 96.0, places=6)
        self.assertEqual(target_part["centroid_mm"], [8.0, 4.0, 3.0])

        default_document = self.session.save_document()
        self.assertNotIn("active_body_id", default_document)
        opened = Session()
        opened.load_document(copy.deepcopy(default_document))
        history_before = copy.deepcopy(opened.dag.to_list())
        undo_before = copy.deepcopy(opened.undo_stack)
        redo_before = copy.deepcopy(opened.redo_stack)

        selected = opened.select_body(tool_id)
        self.assertEqual(opened.dag.to_list(), history_before)
        self.assertEqual(opened.undo_stack, undo_before)
        self.assertEqual(opened.redo_stack, redo_before)
        self.assertEqual(selected["document_status"]["state"], "modified")
        self.assertEqual(selected["active_body_id"], tool_id)
        tool_part = selected["physical"]["part"]
        self.assertAlmostEqual(tool_part["volume_mm3"], 144.0, places=6)
        self.assertEqual(tool_part["centroid_mm"], [9.0, 4.0, 3.0])

        saved_document = opened.save_document()
        self.assertEqual(saved_document["active_body_id"], tool_id)
        self.assertEqual(saved_document["integrity"]["digest"], _document_content_digest(saved_document))
        opened.select_body(target_id)
        self.assertEqual(opened.dag.active_body_id, target_id)

        restored = Session()
        payload = restored.load_document(copy.deepcopy(saved_document))
        self.assertEqual(payload["active_body_id"], tool_id)
        self.assertEqual(set(restored.dag.bodies), {target_id, tool_id})
        restored.undo()
        self.assertEqual(restored.dag.active_body_id, tool_id)
        self.assertEqual(set(restored.dag.bodies), {target_id, tool_id})
        restored.redo()
        self.assertEqual(restored.dag.active_body_id, tool_id)
        self.assertAlmostEqual(restored.payload()["physical"]["part"]["volume_mm3"], 144.0, places=6)

    def test_active_body_selection_roundtrips_with_multiple_retained_bodies(self) -> None:
        target_id = add_box(self.session, size=(10.0, 8.0, 6.0), new_body=False)
        tool_id = add_box(self.session, (6.0, 1.0, 1.0), (6.0, 6.0, 4.0))
        other_tool_id = add_box(self.session, (30.0, 0.0, 0.0), (2.0, 2.0, 2.0))
        combine(self.session, "intersection", target_id, [tool_id, other_tool_id], keep_tools=True)
        self.assertEqual(set(self.session.dag.bodies), {target_id, tool_id, other_tool_id})

        self.session.select_body(other_tool_id)
        document = self.session.save_document()
        reopened = Session()
        payload = reopened.load_document(copy.deepcopy(document))
        self.assertEqual(payload["active_body_id"], other_tool_id)
        self.assertEqual(set(reopened.dag.bodies), {target_id, tool_id, other_tool_id})
        part = payload["physical"]["part"]
        self.assertAlmostEqual(part["volume_mm3"], 8.0, places=6)
        for actual, expected in zip(part["centroid_mm"], [31.0, 1.0, 1.0]):
            self.assertAlmostEqual(actual, expected, places=6)

    def test_active_body_selection_field_preserves_legacy_and_empty_documents(self) -> None:
        single = Session()
        single_document = single.save_document()
        self.assertNotIn("active_body_id", single_document)
        single_reopened = Session()
        single_reopened.load_document(copy.deepcopy(single_document))
        self.assertEqual(single_reopened.dag.active_body_id, single.dag.active_body_id)
        self.assertNotIn("active_body_id", single_reopened.save_document())

        target_id = add_box(self.session, size=(10.0, 8.0, 6.0), new_body=False)
        tool_id = add_box(self.session, (6.0, 1.0, 1.0), (6.0, 6.0, 4.0))
        combine(self.session, "intersection", target_id, [tool_id], keep_tools=True)
        old_v2_document = self.session.save_document()
        self.assertNotIn("active_body_id", old_v2_document)
        old_v2_reopened = Session()
        old_v2_reopened.load_document(copy.deepcopy(old_v2_document))
        self.assertEqual(old_v2_reopened.dag.active_body_id, target_id)
        self.assertNotIn("active_body_id", old_v2_reopened.save_document())
        self.assertEqual(
            old_v2_reopened.save_document()["integrity"]["digest"],
            old_v2_document["integrity"]["digest"],
        )

        legacy_v1 = copy.deepcopy(single_document)
        legacy_v1["version"] = 1
        legacy_v1.pop("integrity")
        legacy_digest = _document_content_digest(legacy_v1)
        legacy_reopened = Session()
        payload = legacy_reopened.load_document(legacy_v1)
        self.assertEqual(legacy_reopened.dag.active_body_id, single.dag.active_body_id)
        self.assertNotIn("active_body_id", legacy_reopened.save_document())
        self.assertEqual(payload["document_status"]["checksum"], legacy_digest)

        empty_document = copy.deepcopy(single_document)
        empty_document["history"] = []
        empty_document["undo_redo"] = {"version": 1, "undo": [], "redo": []}
        empty_document["integrity"]["digest"] = _document_content_digest(empty_document)
        empty_reopened = Session()
        empty_payload = empty_reopened.load_document(empty_document)
        self.assertIsNone(empty_payload["active_body_id"])
        self.assertNotIn("active_body_id", empty_reopened.save_document())

        explicit_empty_document = copy.deepcopy(empty_document)
        explicit_empty_document["active_body_id"] = None
        explicit_empty_document["integrity"]["digest"] = _document_content_digest(explicit_empty_document)
        explicit_empty = Session()
        explicit_empty.load_document(explicit_empty_document)
        self.assertIsNone(explicit_empty.dag.active_body_id)
        self.assertIsNone(explicit_empty.save_document()["active_body_id"])

    def test_active_body_selection_field_rejects_invalid_values_atomically(self) -> None:
        target_id = add_box(self.session, size=(10.0, 8.0, 6.0), new_body=False)
        tool_id = add_box(self.session, (6.0, 1.0, 1.0), (6.0, 6.0, 4.0))
        combine(self.session, "intersection", target_id, [tool_id], keep_tools=True)
        self.session.select_body(tool_id)
        valid_document = self.session.save_document()
        reopened = Session()
        reopened.load_document(copy.deepcopy(valid_document))
        before_document = reopened.save_document()
        before_status = copy.deepcopy(reopened.payload()["document_status"])

        stale_digest = copy.deepcopy(valid_document)
        stale_digest["active_body_id"] = target_id
        with self.assertRaises(DocumentError) as caught:
            reopened.load_document(stale_digest)
        self.assertEqual(caught.exception.code, "integrity_mismatch")
        self.assertEqual(reopened.save_document(), before_document)

        for body_id in ("missing-body", True, 3, [], {}, None):
            with self.subTest(body_id=body_id):
                invalid = copy.deepcopy(valid_document)
                invalid["active_body_id"] = body_id
                invalid["integrity"]["digest"] = _document_content_digest(invalid)
                with self.assertRaises(DocumentError) as caught:
                    reopened.load_document(invalid)
                self.assertEqual(caught.exception.code, "invalid_document")
                self.assertEqual(reopened.save_document(), before_document)
                self.assertEqual(reopened.payload()["document_status"], before_status)


if __name__ == "__main__":
    unittest.main()
