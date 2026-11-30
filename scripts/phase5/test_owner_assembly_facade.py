from __future__ import annotations

import copy
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "phase1"))

import viewer


JOINTS = viewer._joints
KINEMATICS = viewer._kinematics


class OwnerAssemblyFacadeTests(unittest.TestCase):
    def setUp(self):
        self.assembly = JOINTS.Assembly("owner facade proof")
        body = JOINTS._safe.box((0.0, 0.0, 0.0), 4.0, 3.0, 2.0)
        self.assembly.add_part("root", body=body)
        for ident in ("driver_part", "follower_part", "compound_part"):
            body = JOINTS._safe.box((0.0, 0.0, 0.0), 3.0, 2.0, 1.0)
            self.assembly.add_part(ident, body=body)
        self.assembly.add_joint(
            "driver", "revolute", "root", "driver_part", axis=(0.0, 3.0, 4.0), upper=50.0
        )
        self.assembly.add_joint(
            "follower", "revolute", "root", "follower_part", lower=-10.0, upper=45.0
        )
        self.assembly.add_joint(
            "compound", "cylindrical", "root", "compound_part", lower=-45.0, upper=45.0
        )

    def test_owner_mutations_update_the_forest_engine_and_legacy_workflows(self):
        engine = self.assembly.engine
        self.assertIsInstance(engine, KINEMATICS.Assembly)
        self.assertIs(self.assembly.model, engine.model)
        self.assertIs(self.assembly.data, engine.data)
        self.assertEqual(self.assembly.q.tolist(), engine.q.tolist())
        self.assertEqual(engine.model.nq, 4)
        self.assertEqual(self.assembly.joints["driver"].axis, (0.0, 3.0, 4.0))
        self.assertEqual(engine.joints["driver"]["owner_axis"], (0.0, 3.0, 4.0))
        self.assertEqual(engine.joints["driver"]["limits"]["angle"], [None, 50.0])

        self.assembly.add_motion_link("driver", "follower", 2.0, offset=3.0)
        link = next(iter(engine.links.values()))
        self.assertTrue(link["owner_compatible_clamp"])
        self.assembly.set_q("driver", 30.0)
        self.assembly.set_q("compound", 25.0, slide=4.0)

        self.assertEqual(engine.joints["driver"]["coordinates"]["angle"], 30.0)
        self.assertEqual(engine.joints["follower"]["coordinates"]["angle"], 45.0)
        self.assertEqual(engine.joints["compound"]["coordinates"], {"angle": 25.0, "slide": 4.0})
        self.assertEqual(engine.links[next(iter(engine.links))]["target"], "follower")
        self.assertEqual(self.assembly.motion_links[0]["driven"], "follower")
        self.assertIn("rank", engine.measure_dof("root", "follower_part"))

        frames = self.assembly.drive_sequence([
            {"joint": "driver", "start": 10.0, "end": 20.0, "steps": 2}
        ])
        self.assertEqual(len(frames), 3)
        self.assertEqual(engine.joints["driver"]["coordinates"]["angle"], 20.0)
        self.assertEqual(engine.joints["follower"]["coordinates"]["angle"], 43.0)
        snapshot = self.assembly.snapshot()
        self.assertEqual(snapshot["q"], [float(value) for value in self.assembly.q])
        self.assertEqual(snapshot["joints"][0]["target"], 20.0)
        self.assertEqual(self.assembly.definition()["motion_links"][0]["driven"], "follower")

        stage = self.assembly.author_usd()
        self.assertTrue(stage.GetPrimAtPath("/World/joints/driver").IsValid())
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "owner-facade.usda"
            self.assembly.export_usd(output)
            self.assertTrue(output.is_file())
        self.assertIs(self.assembly.model, engine.model)

    def test_rejected_owner_operations_leave_canonical_state_unchanged(self):
        before = {
            "definition": copy.deepcopy(self.assembly.definition()),
            "components": copy.deepcopy(self.assembly.engine.components),
            "joints": copy.deepcopy(self.assembly.engine.joints),
            "origins": copy.deepcopy(self.assembly.engine.origins),
            "links": copy.deepcopy(self.assembly.engine.links),
            "q": self.assembly.q.copy(),
        }
        with self.assertRaises(JOINTS.JointError):
            self.assembly.set_q("driver", slide=1.0)
        with self.assertRaises(JOINTS.JointError):
            self.assembly.add_joint("cycle", "fixed", "driver_part", "root")

        self.assertEqual(self.assembly.definition(), before["definition"])
        self.assertEqual(self.assembly.engine.components, before["components"])
        self.assertEqual(self.assembly.engine.joints, before["joints"])
        self.assertEqual(self.assembly.engine.origins, before["origins"])
        self.assertEqual(self.assembly.engine.links, before["links"])
        self.assertEqual(self.assembly.q.tolist(), before["q"].tolist())

    def test_owner_q_layout_preserves_fixed_slots_compound_indices_and_planar_y(self):
        assembly = JOINTS.Assembly("owner q layout")
        body = JOINTS._safe.box((0.0, 0.0, 0.0), 1.0, 1.0, 1.0)
        assembly.add_part("root", body=body)
        kinds = ("fixed", "revolute", "prismatic", "cylindrical", "pin_slot", "planar", "spherical")
        for index, kind in enumerate(kinds):
            part = f"part_{kind}"
            assembly.add_part(part, body=JOINTS._safe.box((0.0, 0.0, 0.0), 1.0, 1.0, 1.0))
            limits = {"lower": -5.0, "upper": 5.0} if kind == "fixed" else (
                {"lower": -20.0, "upper": 30.0} if kind == "spherical" else {}
            )
            assembly.add_joint(kind, kind, "root", part, **limits)

        expected = {"fixed": (0, None, None, 0), "revolute": (1, None, None, 1),
                    "prismatic": (2, None, None, 1), "cylindrical": (3, 4, None, 2),
                    "pin_slot": (5, 6, None, 2), "planar": (7, 7, 8, 4),
                    "spherical": (11, None, None, 4)}
        for kind, (q_index, slide_index, slide_y_index, nq) in expected.items():
            self.assertEqual(assembly.joints[kind].q_index, q_index)
            self.assertEqual(assembly.joints[kind].slide_index, slide_index)
            self.assertEqual(assembly.joints[kind].slide_y_index, slide_y_index)
            self.assertEqual(assembly.joints[kind].nq, nq)
        self.assertEqual(assembly.joint_limits("fixed"), (-5.0, 5.0))
        self.assertEqual(assembly.joint_limits("spherical"), (-20.0, 30.0))
        self.assertEqual(len(assembly.q), 15)
        self.assertEqual(assembly.q[0], 0.0)
        self.assertEqual(assembly.snapshot()["q"], assembly.q.tolist())
        assembly.set_q("revolute", 13.0)
        stage = assembly.author_usd()
        self.assertIs(stage, assembly.engine.stage)
        self.assertTrue(stage.GetPrimAtPath("/World").HasAPI(JOINTS.UsdPhysics.ArticulationRootAPI))
        self.assertEqual(stage.GetPrimAtPath("/World/joints/revolute").GetTypeName(), "PhysicsRevoluteJoint")
        self.assertEqual(stage.GetPrimAtPath("/World/joints/cylindrical_rev").GetTypeName(), "PhysicsRevoluteJoint")
        self.assertEqual(stage.GetPrimAtPath("/World/joints/cylindrical_slide").GetTypeName(), "PhysicsPrismaticJoint")
        self.assertEqual(stage.GetPrimAtPath("/World/joints/pin_slot_rev").GetTypeName(), "PhysicsRevoluteJoint")
        self.assertEqual(stage.GetPrimAtPath("/World/joints/pin_slot_slide").GetTypeName(), "PhysicsPrismaticJoint")
        transform = stage.GetPrimAtPath("/World/part_revolute").GetAttribute("xformOp:transform").Get()
        expected_transform = np.asarray(assembly.engine.components["part_revolute"]["pose"], dtype=float)
        np.testing.assert_allclose(np.asarray(transform), expected_transform.T, atol=1e-9)
        with self.assertRaises(ValueError):
            assembly.q[0] = 2.0
        with tempfile.TemporaryDirectory() as directory:
            session = viewer.Session(document_backup_path=Path(directory) / "backup.json")
            session.assembly = assembly
            result = session.mcp_snapshot()["assembly"]
        self.assertEqual(result["configuration"], assembly.q.tolist())
        for row in result["joints"]:
            joint = assembly.joints[row["id"]]
            expected_q = assembly.q[joint.q_index:joint.q_index + joint.nq].tolist()
            self.assertEqual(row["configuration"], expected_q)

    def test_late_mutation_failures_restore_the_canonical_usd_stage(self):
        engine = self.assembly.engine
        engine_stage = engine.stage
        owner_stage = self.assembly.author_usd()
        self.assertIs(owner_stage, engine_stage)
        usd_text = engine_stage.GetRootLayer().ExportToString()
        engine_model, engine_data, engine_q = engine.model, engine.data, engine.q
        engine_state = engine.__dict__.copy()
        before = copy.deepcopy((engine.components, engine.joints, engine.origins, engine.links, engine.q))

        with self.assertRaises(JOINTS.JointError):
            self.assembly.drive_sequence([
                {"joint": "driver", "start": 0.0, "end": 20.0, "steps": 2},
                {"joint": "follower", "start": 0.0, "end": 10.0, "steps": 2, "axis": "unsupported"},
            ])
        self.assertIs(engine.stage, engine_stage)
        self.assertEqual(engine.stage.GetRootLayer().ExportToString(), usd_text)

        original = self.assembly._replace_engine_candidate
        def fail_after_commit(candidate):
            original(candidate)
            raise JOINTS.JointError("late canonical USD commit failure")
        self.assembly._replace_engine_candidate = fail_after_commit
        try:
            with self.assertRaises(JOINTS.JointError):
                self.assembly.set_q("driver", 15.0)
        finally:
            del self.assembly._replace_engine_candidate
        self.assertIs(engine.stage, engine_stage)
        self.assertIs(engine.model, engine_model)
        self.assertIs(engine.data, engine_data)
        self.assertIs(engine.q, engine_q)
        for key, value in engine_state.items():
            self.assertIs(engine.__dict__[key], value)
        self.assertEqual(engine.stage.GetRootLayer().ExportToString(), usd_text)
        self.assertEqual((engine.components, engine.joints, engine.origins, engine.links), before[:4])
        self.assertEqual(engine.q.tolist(), before[4].tolist())

    def test_direct_engine_changes_refresh_owner_stage_and_neutral_cache(self):
        owner_stage = self.assembly.author_usd()
        self.assertIs(owner_stage, self.assembly.engine.stage)
        self.assembly._joint_world_frame("driver")
        neutral_cache = self.assembly._neutral_joint_frames
        old_text = owner_stage.GetRootLayer().ExportToString()
        self.assembly.engine.set_coordinates("driver", angle=12.0)
        refreshed = self.assembly.stage
        self.assembly._joint_world_frame("driver")
        self.assertIs(refreshed, self.assembly.engine.stage)
        self.assertIsNot(refreshed, owner_stage)
        self.assertNotEqual(refreshed.GetRootLayer().ExportToString(), old_text)
        self.assertIsNot(self.assembly._neutral_joint_frames, neutral_cache)

    def test_spherical_set_limits_rolls_back_late_canonical_usd_failure(self):
        assembly = JOINTS.Assembly("limits rollback")
        body = JOINTS._safe.box((0.0, 0.0, 0.0), 2.0, 2.0, 2.0)
        assembly.add_part("root", body=body)
        assembly.add_part("ball", body=body)
        assembly.add_joint("ball_joint", "spherical", "root", "ball")
        engine_stage = assembly.engine.stage
        owner_stage = assembly.author_usd()
        self.assertIs(owner_stage, engine_stage)
        usd_text = engine_stage.GetRootLayer().ExportToString()
        engine_state = assembly.engine.__dict__.copy()
        original = assembly._replace_engine_candidate

        def fail_after_commit(candidate):
            original(candidate)
            raise JOINTS.JointError("late set_limits USD commit failure")

        assembly._replace_engine_candidate = fail_after_commit
        try:
            with self.assertRaises(JOINTS.JointError):
                assembly.set_limits("ball_joint", lower=-5.0, upper=5.0)
        finally:
            del assembly._replace_engine_candidate

        self.assertIs(assembly.engine.stage, engine_stage)
        self.assertEqual(assembly.engine.stage.GetRootLayer().ExportToString(), usd_text)
        for key, value in engine_state.items():
            self.assertIs(assembly.engine.__dict__[key], value)
        self.assertEqual((assembly.joints["ball_joint"].lower, assembly.joints["ball_joint"].upper), (None, None))

    def test_mesh_only_part_does_not_create_native_placeholder(self):
        assembly = JOINTS.Assembly("mesh only")
        body = JOINTS._safe.box((0.0, 0.0, 0.0), 2.0, 2.0, 2.0)
        assembly.add_part("root", body=body)
        mesh = JOINTS._safe.tessellate(body)
        assembly.add_part("display", mesh=mesh)
        self.assertIsNone(assembly.engine.bodies["display"])
        self.assertEqual(assembly.parts["display"].mesh, mesh)
        with self.assertRaises(JOINTS.JointError):
            assembly.engine.add_contact_set([("root", "display")])
        default_part = JOINTS.Assembly("default part")
        default_part.add_part("box")
        self.assertIsNotNone(default_part.engine.bodies["box"])
        self.assertAlmostEqual(default_part.parts["box"].mesh["volume"], 200.0)

    def test_owner_q_order_matches_legacy_nested_traversal(self):
        assembly = JOINTS.Assembly("owner q traversal")
        body = JOINTS._safe.box((0.0, 0.0, 0.0), 1.0, 1.0, 1.0)
        for part in ("root", "a", "b", "a_leaf", "b_leaf"):
            assembly.add_part(part, body=body)
        for jid, parent, child in (("root_a", "root", "a"), ("root_b", "root", "b"),
                                   ("a_child", "a", "a_leaf"), ("b_child", "b", "b_leaf")):
            assembly.add_joint(jid, "revolute", parent, child)
        for jid, value in (("root_a", 10.0), ("root_b", 20.0), ("a_child", 40.0), ("b_child", 30.0)):
            assembly.set_q(jid, value)
        self.assertEqual([assembly.joints[jid].q_index for jid in
                          ("root_a", "root_b", "b_child", "a_child")], [0, 1, 2, 3])
        np.testing.assert_allclose(assembly.q, np.radians([10.0, 20.0, 30.0, 40.0]))


if __name__ == "__main__":
    unittest.main()
