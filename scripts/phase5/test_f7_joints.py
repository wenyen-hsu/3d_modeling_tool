from __future__ import annotations

import copy
import hashlib
import json
import math
import unittest
from fractions import Fraction
from unittest.mock import patch

import numpy as np

import kinematics as kernel


def pose(x=0.0, y=0.0, z=0.0):
    result = np.eye(4)
    result[:3, 3] = [x, y, z]
    return result.tolist()


class F7JointTests(unittest.TestCase):
    def setUp(self):
        self.asm = kernel.Assembly("FX-F7-JOINTS")
        self.box = kernel.legacy._safe.box((0, 0, 0), 10, 10, 10)
        self.asm.add_component("BASE", self.box, grounded=True)
        self.asm.add_component("LINK", self.box, pose(15))
        self.asm.add_origin("base_origin", "BASE")
        self.asm.add_origin("link_origin", "LINK")

    def add_joint(self, kind="revolute", jid="joint", child="LINK", origin="link_origin"):
        self.asm.add_joint(jid, kind, "BASE", child, "base_origin", origin)

    def assert_atomic(self, operation):
        snapshot = self.asm.snapshot()
        saved = json.dumps(snapshot, sort_keys=True, allow_nan=False).encode()
        digest = hashlib.sha256(saved).hexdigest()
        model, data, stage = self.asm.model, self.asm.data, self.asm.stage
        with self.assertRaises((kernel.JointError, ValueError)):
            operation()
        self.assertEqual(self.asm.snapshot(), snapshot)
        self.assertEqual(hashlib.sha256(json.dumps(self.asm.snapshot(), sort_keys=True, allow_nan=False).encode()).hexdigest(), digest)
        self.assertIs(self.asm.model, model)
        self.assertIs(self.asm.data, data)
        self.assertIs(self.asm.stage, stage)

    def assert_dof(self, rank, directions, parent="BASE", child="LINK"):
        before = self.asm.snapshot()
        measured = self.asm.measure_dof(parent, child)
        self.assertEqual(measured["rank"], rank, measured)
        self.assertEqual({key for key, allowed in measured["allowed"].items() if allowed}, set(directions), measured)
        self.assertEqual(self.asm.snapshot(), before)

    def test_rigid_valid(self):
        self.asm.add_origin("at20", "BASE", (20, 5, 5))
        self.asm.add_joint("joint", "rigid", "BASE", "LINK", "at20", "link_origin")
        np.testing.assert_allclose(self.asm.components["LINK"]["pose"], pose(20, 5, 5), atol=1e-10)
        self.assert_dof(0, [])

    def test_internal_component_valid_root_nested_transforms_native_volume_and_roundtrip(self):
        rotated = kernel.frame((5, 6, 7), (0, 0, 1), (0, 1, 0))
        self.asm.create_internal_component("C1", self.box, local_transform=rotated, source_body_id="BODY-A")
        self.asm.create_internal_component("C2", self.box, parent="C1", local_transform=pose(10), source_body_id="BODY-A")
        c1, c2 = self.asm.components["C1"], self.asm.components["C2"]
        self.assertEqual(c1["path"], "ROOT/C1")
        self.assertEqual(c2["path"], "ROOT/C1/C2")
        self.assertEqual(c1["kind"], "internal")
        self.assertIsNone(c1["external_link"])
        self.assertAlmostEqual(c1["volume_mm3"], 1000, places=9)
        np.testing.assert_allclose(c1["local_transform"], rotated, atol=1e-12)
        np.testing.assert_allclose(c2["root_transform"], np.array(rotated) @ pose(10), atol=1e-12)
        self.asm.create_internal_component("C3", self.box, name="C2", source_body_id="BODY-A")
        self.assertEqual(self.asm.components["C3"]["path"], "ROOT/C2")
        rebuilt = kernel.Assembly.from_definition(self.asm.definition(), self.asm.bodies)
        self.assertEqual(rebuilt.components, self.asm.components)
        usd = self.asm.stage.GetPrimAtPath("/World/C2")
        self.assertEqual(json.loads(usd.GetCustomDataByKey("internalComponent"))["path"], "ROOT/C1/C2")
        moved = np.array(rotated)
        moved[0, 3] += 20
        self.asm.move_component("C1", moved)
        np.testing.assert_allclose(self.asm.components["C2"]["pose"], moved @ pose(10), atol=1e-10)
        np.testing.assert_allclose(self.asm.components["C2"]["local_transform"], pose(10), atol=1e-10)
        self.asm.move_component("C2", pose(40))
        np.testing.assert_allclose(self.asm.components["C2"]["pose"], pose(40), atol=1e-10)

    def test_internal_component_invalid_parent_duplicate_empty_source_and_nonfinite_are_atomic(self):
        self.asm.create_internal_component("C1", self.box, source_body_id="BODY-A")
        invalid = [
            lambda: self.asm.create_internal_component("C2", self.box, parent="P99", source_body_id="BODY-A"),
            lambda: self.asm.create_internal_component("C2", self.box, name="C1", source_body_id="BODY-A"),
            lambda: self.asm.create_internal_component("C1", self.box, source_body_id="BODY-A"),
            lambda: self.asm.create_internal_component("ROOT", self.box, source_body_id="BODY-A"),
            lambda: self.asm.create_internal_component("C2", None, source_body_id="C99"),
            lambda: self.asm.create_internal_component("C2", self.box, source_body_id=""),
            lambda: self.asm.create_internal_component("C2", self.box),
            lambda: self.asm.create_internal_component("C2", self.box, local_transform=pose(float("nan")), source_body_id="BODY-A"),
            lambda: self.asm.add_component("C1", self.box),
        ]
        for operation in invalid:
            with self.subTest(operation=operation):
                self.assert_atomic(operation)
        self.asm.create_internal_component("C2", self.box, parent="C1", source_body_id="BODY-A")
        self.assert_atomic(lambda: self.asm.delete_component("C1"))

    def test_internal_component_invalid_persisted_hierarchy_is_rejected(self):
        self.asm.create_internal_component("C1", self.box, source_body_id="BODY-A")
        self.asm.create_internal_component("C2", self.box, parent="C1", source_body_id="BODY-A")
        for key, value in (("parent", "P99"), ("parent", "C2"), ("path", "ROOT/WRONG"),
                           ("local_transform", pose(9)), ("root_transform", pose(9)),
                           ("volume_mm3", 123), ("external_link", "external.cadworkbench.json")):
            definition = self.asm.definition()
            definition["components"]["C1"][key] = value
            with self.subTest(key=key, value=value), self.assertRaises((kernel.JointError, ValueError)):
                kernel.Assembly.from_definition(definition, self.asm.bodies)

    def test_rigid_invalid_grounded_conflict(self):
        self.asm.ground("LINK")
        self.assert_atomic(lambda: self.add_joint("rigid"))

    def test_revolute_valid(self):
        self.add_joint()
        np.testing.assert_allclose(self.asm.components["LINK"]["pose"], np.eye(4))
        self.asm.set_coordinates("joint", angle=10)
        rotation = np.array(self.asm.components["LINK"]["pose"])[:3, :3]
        self.assertAlmostEqual(math.degrees(math.atan2(rotation[1, 0], rotation[0, 0])), 10)
        self.assert_dof(1, ["Rz"])

    def test_revolute_invalid_zero_axis(self):
        self.assert_atomic(lambda: self.asm.add_origin("bad", "BASE", z=(0, 0, 0)))

    def test_slider_valid(self):
        self.asm.add_origin("x", "BASE", z=(1, 0, 0))
        self.asm.add_origin("child_x", "LINK", z=(1, 0, 0))
        self.asm.add_joint("joint", "slider", "BASE", "LINK", "x", "child_x")
        self.asm.set_coordinates("joint", distance=10)
        self.assertAlmostEqual(self.asm.components["LINK"]["pose"][0][3], 10)
        self.assert_dof(1, ["Tx"])
        measured = self.asm.measure_dof("BASE", "LINK")
        self.assertLess(measured["errors"]["Tx"], 1e-6)

    def test_slider_invalid_zero_direction(self):
        self.assert_atomic(lambda: self.asm.add_origin("bad", "LINK", z=(0, 0, 0)))

    def test_cylindrical_valid(self):
        self.add_joint("cylindrical")
        self.asm.set_coordinates("joint", angle=10, slide=10)
        self.assertAlmostEqual(self.asm.components["LINK"]["pose"][2][3], 10)
        self.assert_dof(2, ["Tz", "Rz"])

    def test_cylindrical_invalid_nonfinite_origin(self):
        self.assert_atomic(lambda: self.asm.add_origin("bad", "BASE", (math.inf, 0, 0)))

    def test_pin_slot_valid(self):
        self.add_joint("pin_slot")
        self.assert_dof(2, ["Tx", "Rz"])
        self.asm.set_coordinates("joint", angle=90, slide=10)
        np.testing.assert_allclose(np.array(self.asm.components["LINK"]["pose"])[:3, 3], [0, 10, 0], atol=1e-9)

    def test_pin_slot_invalid_deleted_origin(self):
        self.asm.delete_origin("link_origin")
        self.assert_atomic(lambda: self.add_joint("pin_slot"))
        self.assert_atomic(lambda: self.asm.add_origin("zero", "LINK", z=(0, 0, 0)))

    def test_planar_valid(self):
        self.add_joint("planar")
        self.assert_dof(3, ["Tx", "Ty", "Rz"])
        self.asm.set_coordinates("joint", slide_x=10, slide_y=10, angle=10)
        np.testing.assert_allclose(np.array(self.asm.components["LINK"]["pose"])[:3, 3], [10, 10, 0], atol=1e-9)

    def test_planar_invalid_zero_normal(self):
        self.assert_atomic(lambda: self.asm.add_origin("bad", "BASE", z=(0, 0, 0)))

    def test_ball_valid(self):
        self.add_joint("ball")
        self.assert_dof(3, ["Rx", "Ry", "Rz"])
        for key in ("rx", "ry", "rz"):
            self.asm.set_coordinates("joint", **{name: 10 if name == key else 0 for name in ("rx", "ry", "rz")})
            np.testing.assert_allclose(np.array(self.asm.components["LINK"]["pose"])[:3, 3], [0, 0, 0], atol=1e-6)

    def test_ball_invalid_grounded_conflict(self):
        self.asm.ground("LINK")
        self.assert_atomic(lambda: self.add_joint("ball"))

    def planes(self, distance_x=15):
        return [{"kind": "plane", "parent_frame": kernel.frame(z=axis),
                 "child_frame": kernel.frame(z=axis), "distance": distance}
                for axis, distance in (((1, 0, 0), distance_x), ((0, 1, 0), 0), ((0, 0, 1), 0))]

    def test_constrain_components_valid(self):
        before = copy.deepcopy(self.asm.components)
        rank = self.asm.constrain_components("relations", "BASE", "LINK", self.planes())
        self.assertEqual(rank, 6)
        self.assertEqual(self.asm.components, before)
        self.assert_dof(0, [])

    def test_constrain_components_invalid_contradiction(self):
        rows = self.planes(10)
        rows.append(dict(rows[0], distance=20))
        self.assert_atomic(lambda: self.asm.constrain_components("relations", "BASE", "LINK", rows))

    def test_as_built_joint_valid(self):
        before = copy.deepcopy(self.asm.components)
        self.asm.as_built("joint", "revolute", "BASE", "LINK", kernel.frame((20, 5, 5)))
        self.assertEqual(self.asm.components, before)
        self.assertEqual(len(self.asm.joints), 1)
        self.assert_dof(1, ["Rz"])

    def test_as_built_joint_invalid_deleted_references(self):
        self.asm.add_component("DELETED", self.box)
        self.asm.delete_component("DELETED")
        self.assert_atomic(lambda: self.asm.as_built("joint", "revolute", "BASE", "DELETED", np.eye(4)))
        self.asm.delete_origin("link_origin")
        self.assert_atomic(lambda: self.asm.as_built("joint", "revolute", "BASE", "LINK", "link_origin"))

    def test_joint_origin_valid(self):
        self.asm.add_origin("at20", "LINK", (20, 5, 5), (0, 0, 2), (2, 1, 0))
        local = np.array(self.asm.origins["at20"]["frame"])
        np.testing.assert_allclose(local[:3, :3].T @ local[:3, :3], np.eye(3), atol=1e-12)
        self.assertAlmostEqual(np.linalg.det(local[:3, :3]), 1)
        np.testing.assert_allclose((np.array(self.asm.components["LINK"]["pose"]) @ local)[:3, 3], [35, 5, 5])

    def test_joint_origin_invalid_parallel_axes(self):
        self.assert_atomic(lambda: self.asm.add_origin("bad", "BASE", x=(0, 0, 2)))
        self.assert_atomic(lambda: self.asm.add_origin("bad", "BASE", (math.nan, 0, 0)))

    def test_rigid_group_valid_merge_and_move(self):
        self.asm.ground("BASE", False)
        self.asm.add_component("THIRD", self.box, pose(30))
        self.assertEqual(self.asm.rigid_group("group", ["BASE", "LINK"]), 2)
        relative = np.linalg.inv(np.array(self.asm.components["BASE"]["pose"])) @ np.array(self.asm.components["LINK"]["pose"])
        self.assert_dof(0, [])
        self.asm.move_group("group", [10, 0, 0])
        self.assertEqual(self.asm.components["BASE"]["pose"][0][3], 10)
        self.assertEqual(self.asm.components["LINK"]["pose"][0][3], 25)
        np.testing.assert_allclose(np.linalg.inv(np.array(self.asm.components["BASE"]["pose"])) @ np.array(self.asm.components["LINK"]["pose"]), relative)
        self.assertEqual(self.asm.rigid_group("merged", ["LINK", "THIRD"]), 3)
        self.assertEqual(set(self.asm.groups), {"merged"})

    def test_rigid_group_invalid_deleted_id(self):
        self.asm.rigid_group("group", ["BASE", "LINK"])
        self.assert_atomic(lambda: self.asm.rigid_group("bad", ["LINK", "C99"]))

    def test_drive_joints_valid_samples(self):
        self.add_joint()
        frames = self.asm.drive("joint", "angle", 0, 90, steps=2)
        for snapshot, angle in zip(frames, (0, 45, 90)):
            rotation = np.array(snapshot["components"]["LINK"]["pose"])[:3, :3]
            self.assertLessEqual(abs(math.degrees(math.atan2(rotation[1, 0], rotation[0, 0])) - angle), 0.01)
            self.assertEqual(snapshot["joints"]["joint"]["kind"], "revolute")
        self.assertEqual(self.asm.joints["joint"]["coordinates"]["angle"], 90)
        self.assert_dof(1, ["Rz"])

    def test_drive_joints_invalid_limit(self):
        self.add_joint()
        self.asm.edit_joint("joint", limits={"angle": [-30, 90]})
        self.assert_atomic(lambda: self.asm.drive("joint", "angle", 0, 120))

    def two_hinges(self):
        self.add_joint()
        self.asm.add_component("SECOND", self.box, pose(30))
        self.asm.add_origin("second_origin", "SECOND")
        self.add_joint(jid="second", child="SECOND", origin="second_origin")

    def test_motion_link_valid(self):
        self.two_hinges()
        self.asm.add_motion_link("link", "joint", "second", -2)
        for angle, expected in ((30, -60), (-15, 30)):
            self.asm.set_coordinates("joint", angle=angle)
            self.assertEqual(self.asm.joints["second"]["coordinates"]["angle"], expected)
            rotation = np.array(self.asm.components["SECOND"]["pose"])
            self.assertAlmostEqual(math.degrees(math.atan2(rotation[1, 0], rotation[0, 0])), expected)
        frames = self.asm.drive("joint", "angle", 0, 30)
        self.assertEqual(frames[-1]["joints"]["second"]["coordinates"]["angle"], -60)

    def test_motion_link_invalid_rigid_locked_cycle_and_limits(self):
        self.add_joint("rigid")
        self.assert_atomic(lambda: self.asm.add_motion_link("link", "joint", "joint", -2))
        other = F7JointTests()
        other.setUp()
        self.asm = other.asm
        self.two_hinges()
        self.asm.lock_joint("second")
        self.assert_atomic(lambda: self.asm.add_motion_link("link", "joint", "second", -2))
        self.asm.lock_joint("second", False)
        self.asm.add_motion_link("link", "joint", "second", -2)
        self.assert_atomic(lambda: self.asm.add_motion_link("cycle", "second", "joint", 1))
        self.asm.edit_joint("second", limits={"angle": [-40, 40]})
        self.assert_atomic(lambda: self.asm.set_coordinates("joint", angle=30))
        self.assert_atomic(lambda: self.asm.set_coordinates("second", angle=10))

    def test_joint_limits_valid_per_coordinate_endpoints(self):
        self.two_hinges()
        self.asm.edit_joint("joint", limits={"angle": [-30, 60]})
        for value in (-30, 60):
            self.asm.set_coordinates("joint", angle=value)
            self.assertEqual(self.asm.joints["joint"]["coordinates"]["angle"], value)
        self.asm.add_component("SLIDE", self.box)
        self.asm.add_origin("slide_origin", "SLIDE")
        self.add_joint("slider", "slide", "SLIDE", "slide_origin")
        self.asm.edit_joint("slide", limits={"distance": [0, 50]})
        for value in (0, 50):
            self.asm.set_coordinates("slide", distance=value)
            self.assertAlmostEqual(self.asm.components["SLIDE"]["pose"][2][3], value)
        self.assertEqual(self.asm.joints["joint"]["limits"], {"angle": [-30, 60]})
        self.assertEqual(self.asm.joints["slide"]["limits"], {"distance": [0, 50]})
        prim = self.asm.stage.GetPrimAtPath("/World/joints/slide")
        self.assertEqual(prim.GetCustomDataByKey("units_distance"), "mm")
        self.assert_dof(1, ["Tz"], child="SLIDE")

    def test_joint_limits_invalid_intervals_and_out_of_range(self):
        self.add_joint("cylindrical")
        self.asm.edit_joint("joint", limits={"angle": [-30, 60], "slide": [0, 50]})
        self.assert_atomic(lambda: self.asm.edit_joint("joint", limits={"angle": [60, -30]}))
        self.assert_atomic(lambda: self.asm.set_coordinates("joint", angle=61))
        self.assert_atomic(lambda: self.asm.set_coordinates("joint", slide=-1))
        self.assert_atomic(lambda: self.asm.edit_joint("joint", limits={"distance": [0, 50]}))

    def test_lock_suppress_edit_animate_valid(self):
        self.add_joint()
        self.asm.set_coordinates("joint", angle=15)
        self.asm.lock_joint("joint")
        self.assert_dof(0, [])
        self.assert_atomic(lambda: self.asm.set_coordinates("joint", angle=20))
        self.asm.lock_joint("joint", False)
        before_pose = copy.deepcopy(self.asm.components)
        self.asm.suppress_joint("joint")
        self.assertEqual(self.asm.components, before_pose)
        self.assert_dof(6, ["Tx", "Ty", "Tz", "Rx", "Ry", "Rz"])
        self.asm.suppress_joint("joint", False)
        before = copy.deepcopy(self.asm.joints["joint"])
        self.asm.edit_joint("joint", limits={"angle": [0, 90]})
        after = copy.deepcopy(self.asm.joints["joint"])
        self.assertEqual(after.pop("limits"), {"angle": [0, 90]})
        before.pop("limits")
        self.assertEqual(after, before)
        initial = self.asm.snapshot()
        frames = self.asm.animate("joint", "angle", 0, 45, steps=1, restore=True)
        self.assertEqual([f["joints"]["joint"]["coordinates"]["angle"] for f in frames], [0, 45])
        self.assertEqual(self.asm.snapshot(), initial)

    def test_lock_suppress_edit_animate_invalid_mutually_exclusive(self):
        self.add_joint()
        self.asm.suppress_joint("joint")
        self.assert_atomic(lambda: self.asm.lock_joint("joint"))
        self.assert_atomic(lambda: self.asm.drive("joint", "angle", 0, 45))
        self.assert_atomic(lambda: self.asm.animate("joint", "angle", 0, 45))

    def test_contact_sets_valid_free_move_no_penetration(self):
        self.asm.add_contact_set([("BASE", "LINK")])
        self.asm.move_component("LINK", pose(-20))
        self.assertAlmostEqual(self.asm.components["LINK"]["pose"][0][3], 10, delta=1e-6)
        measured = self.asm.contact_distances()
        self.assertLessEqual(measured["gap_mm"], 1e-6)
        self.assertLessEqual(measured["overlap_mm3"], 1e-9)
        self.assertNotIn("forces", self.asm.snapshot())

    def test_contact_sets_invalid_unknown_component(self):
        self.assert_atomic(lambda: self.asm.add_contact_set([("BASE", "C99")]))

    def test_contact_sets_drive_stops_even_with_disjoint_endpoints(self):
        self.asm.as_built("joint", "slider", "BASE", "LINK", kernel.frame((15, 0, 0), z=(-1, 0, 0)))
        self.asm.add_component("DISPLAY_ONLY", None, geometry_optional=True)
        self.asm.add_contact_set([("BASE", "LINK")])
        frames = self.asm.drive("joint", "distance", 0, 40, steps=1)
        self.assertAlmostEqual(self.asm.joints["joint"]["coordinates"]["distance"], 5, delta=1e-6)
        self.assertAlmostEqual(frames[-1]["components"]["LINK"]["pose"][0][3], 10, delta=1e-6)
        self.assertIsNone(frames[-1]["geometry"]["DISPLAY_ONLY"])
        self.assertLessEqual(self.asm.contact_distances()["overlap_mm3"], 1e-9)

    def test_free_flyer_multiple_grounds_nested_and_usd_frames(self):
        self.assertEqual(self.asm.model.nv, 6)
        self.assertIn("JointModelFreeFlyer", self.asm.model.joints[self.asm.model.getJointId("component_LINK")].shortname())
        self.assert_dof(6, ["Tx", "Ty", "Tz", "Rx", "Ry", "Rz"])
        self.asm.ground("LINK")
        self.assertEqual(self.asm.model.nv, 0)
        self.assert_dof(0, [])
        self.asm.ground("LINK", False)
        self.asm.as_built("joint", "revolute", "BASE", "LINK", kernel.frame((20, 5, 5)))
        self.asm.add_component("LEAF", self.box, pose(30, 2, 1))
        self.asm.as_built("nested", "rigid", "LINK", "LEAF", kernel.frame((25, 2, 1)))
        relative = np.linalg.inv(np.array(self.asm.components["LINK"]["pose"])) @ np.array(self.asm.components["LEAF"]["pose"])
        self.asm.set_coordinates("joint", angle=30)
        np.testing.assert_allclose(np.linalg.inv(np.array(self.asm.components["LINK"]["pose"])) @ np.array(self.asm.components["LEAF"]["pose"]), relative, atol=1e-10)
        joint = kernel.UsdPhysics.RevoluteJoint(self.asm.stage.GetPrimAtPath("/World/joints/joint"))
        np.testing.assert_allclose(joint.GetLocalPos0Attr().Get(), [20, 5, 5])
        np.testing.assert_allclose(joint.GetLocalPos1Attr().Get(), [5, 5, 5])

    def test_constrain_components_solves_pose_and_partial_rank(self):
        self.assertEqual(self.asm.constrain_components("full", "BASE", "LINK", self.planes(10)), 6)
        self.assertAlmostEqual(self.asm.components["LINK"]["pose"][0][3], 10, delta=1e-7)
        self.asm.add_component("PLANE", self.box, pose(0, 0, 5))
        row = {"kind": "plane", "parent_frame": np.eye(4).tolist(), "child_frame": np.eye(4).tolist()}
        self.assertEqual(self.asm.constrain_components("partial", "BASE", "PLANE", [row]), 3)
        self.assert_dof(3, ["Tx", "Ty", "Rz"], child="PLANE")

    def test_atomic_native_and_usd_failures(self):
        self.add_joint()
        original = kernel.Assembly._author_usd
        def fail_after_update(assembly):
            if assembly.joints["joint"]["coordinates"]["angle"] == 10:
                raise kernel.JointError("author failure")
            return original(assembly)
        with patch.object(kernel.Assembly, "_author_usd", fail_after_update):
            self.assert_atomic(lambda: self.asm.set_coordinates("joint", angle=10))
        with patch.object(kernel.legacy._safe, "transform_native_solid", side_effect=kernel.JointError("native failure")):
            self.assert_atomic(lambda: self.asm.add_contact_set([("BASE", "LINK")]))

    def test_empty_invalid_requests_are_atomic(self):
        self.assertEqual(kernel.Assembly().snapshot()["components"], {})
        self.add_joint()
        operations = (
            lambda: self.asm.set_coordinates("joint"),
            lambda: self.asm.set_coordinates("joint", angle=math.nan),
            lambda: self.asm.add_contact_set([]),
            lambda: self.asm.rigid_group("empty", []),
            lambda: self.asm.constrain_components("empty", "BASE", "LINK", []),
            lambda: self.asm.edit_joint("joint", limits={}),
            lambda: self.asm.drive("joint", "angle", 0, 10, steps=0),
            lambda: self.asm.move_component("BASE", pose(5)),
            lambda: self.asm.add_joint("loop", "revolute", "LINK", "BASE", "link_origin", "base_origin"),
            lambda: self.asm.add_origin("bad", "C99"),
        )
        for operation in operations:
            with self.subTest(operation=operation):
                self.assert_atomic(operation)


class F7ExactCubeContactDriveTests(unittest.TestCase):
    def cube_slider(self, link_body=None, home=15):
        from history import HistoryDAG

        source = HistoryDAG()
        source.reset()
        cube = source.body
        asm = kernel.Assembly()
        asm.add_component("BASE", cube, grounded=True)
        asm.add_component("LINK", cube if link_body is None else link_body, pose(home))
        asm.as_built("joint1", "prismatic", "BASE", "LINK",
                     kernel.frame(z=(1, 0, 0), x=(0, 1, 0)))
        asm.add_contact_set([["BASE", "LINK"]])
        return asm

    def assert_exact_cube_frames(self, asm, frames, expected):
        self.assertEqual(len(frames), len(expected))
        safe = kernel.legacy._safe
        for state, (q, x) in zip(frames, expected):
            self.assertEqual(state["components"]["BASE"]["pose"], pose())
            self.assertEqual(state["components"]["LINK"]["pose"], pose(x))
            self.assertEqual(state["joints"]["joint1"]["coordinates"]["distance"], q)
            self.assertEqual(state["contacts"], [["BASE", "LINK"]])
            gap = Fraction(state["components"]["LINK"]["pose"][0][3]) - 10
            self.assertGreaterEqual(gap, 0)
            self.assertEqual(gap, Fraction(x) - 10)
            solids = [safe.transform_native_solid(asm.bodies[cid], state["components"][cid]["pose"])
                      for cid in ("BASE", "LINK")]
            self.assertEqual(safe.native_intersection_volume(*solids), 0)

    def test_stock_fixture_reaches_exact_boundary_and_round_trips(self):
        asm = self.cube_slider()
        frames = asm.drive("joint1", "distance", 0, -12, steps=3)
        self.assert_exact_cube_frames(asm, frames, [(0, 15), (-4, 11), (-5, 10)])
        self.assertEqual(asm.components, frames[-1]["components"])
        self.assertEqual(asm.joints, frames[-1]["joints"])
        rebuilt = kernel.Assembly.from_definition(asm.definition(), asm.bodies)
        self.assertEqual(rebuilt.definition(), asm.definition())

    def test_one_ulp_inward_and_disjoint_crossing_both_clip(self):
        for end in (math.nextafter(-5.0, -math.inf), -30.0):
            with self.subTest(end=end):
                asm = self.cube_slider()
                frames = asm.drive("joint1", "distance", 0, end, steps=1)
                self.assert_exact_cube_frames(asm, frames, [(0, 15), (-5, 10)])
                self.assertEqual(asm.joints["joint1"]["coordinates"]["distance"], -5)

    def test_exact_endpoint_uses_same_boundary_and_animate_restores(self):
        asm = self.cube_slider(home=16)
        initial = asm.definition()
        frames = asm.animate("joint1", "distance", 0, -6, steps=1)
        self.assert_exact_cube_frames(asm, frames, [(0, 16), (-6, 10)])
        self.assertEqual(asm.definition(), initial)

    def test_equal_bounds_non_box_uses_generic_contact(self):
        safe = kernel.legacy._safe
        cut = safe.boolean_difference(safe.box(), safe.box((-1, -1, -1), 2, 2, 2))
        asm = self.cube_slider(link_body=cut)
        self.assertFalse(asm._matches_native_contact_cubes((asm.bodies["BASE"], cut), 10))
        with patch.object(kernel.Assembly, "_stop_at_contact", autospec=True,
                          side_effect=kernel.Assembly._stop_at_contact) as generic:
            asm.drive("joint1", "distance", 0, -8, steps=1)
        self.assertEqual(generic.call_count, 2)
        self.assertEqual(asm.contacts, [["BASE", "LINK"]])
        self.assertEqual(asm.contact_distances()["overlap_mm3"], 0)

    def test_optional_serialization_error_uses_generic_contact(self):
        from OCP.BinTools import BinTools
        from OCP.Standard import Standard_Failure

        for error in (RuntimeError, Standard_Failure):
            with self.subTest(error=error):
                asm = self.cube_slider()
                with patch.object(kernel.Assembly, "_drive_to_cube_contact", return_value=False):
                    expected = asm._candidate().drive("joint1", "distance", 0, -8, steps=2)
                with patch.object(BinTools, "Write_s", side_effect=error("serialization failed")) as write:
                    frames = asm.drive("joint1", "distance", 0, -8, steps=2)
                write.assert_called_once()
                self.assertEqual([row["joints"] for row in frames], [row["joints"] for row in expected])
                self.assertEqual(asm.components, expected[-1]["components"])

    def test_outward_sweep_preserves_existing_behavior_after_inward_positioning(self):
        offset = 2**-42
        asm = self.cube_slider(home=10 + offset)
        asm.snapshot()
        frames = asm.drive("joint1", "distance", -offset, 0, steps=1)
        self.assert_exact_cube_frames(asm, frames, [(-offset, 10), (0, 10 + offset)])

    def test_extra_active_pair_still_blocks_at_nearer_obstacle(self):
        asm = self.cube_slider()
        asm.add_component("STOP", kernel.legacy._safe.box((0, 0, 0), 1, 1, 1), pose(12), grounded=True)
        asm.add_contact_set([["LINK", "STOP"]])
        frames = asm.drive("joint1", "distance", 0, -8, steps=1)
        self.assertGreaterEqual(Fraction(frames[-1]["components"]["LINK"]["pose"][0][3]), 13)
        self.assertLess(frames[-1]["components"]["LINK"]["pose"][0][3], 15)
        self.assertEqual(asm.contacts, [["BASE", "LINK"], ["LINK", "STOP"]])
        self.assertEqual(asm.contact_distances()["overlap_mm3"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
