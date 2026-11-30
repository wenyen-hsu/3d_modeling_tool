from __future__ import annotations

import copy
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "phase1"))

import viewer


JOINTS = viewer._joints
V1_FIXTURE = ROOT / "scripts" / "phase1" / "fixtures" / "as002-seven-joints-v1.cadworkbench.json"
EXPECTED_FIXTURE = ROOT / "scripts" / "phase1" / "fixtures" / "as002-seven-joints-expected.json"
POSITION_TOLERANCE_MM = 0.01
ANGLE_TOLERANCE_DEG = 0.1


def transform(rotation=None, translation=(0.0, 0.0, 0.0)) -> np.ndarray:
    result = np.eye(4)
    if rotation is not None:
        result[:3, :3] = np.asarray(rotation, dtype=float)
    result[:3, 3] = np.asarray(translation, dtype=float)
    return result


def translate_x(value: float) -> np.ndarray:
    return transform(translation=(value, 0.0, 0.0))


def translate_y(value: float) -> np.ndarray:
    return transform(translation=(0.0, value, 0.0))


def translate_z(value: float) -> np.ndarray:
    return transform(translation=(0.0, 0.0, value))


def rotate_x(degrees: float) -> np.ndarray:
    angle = math.radians(degrees)
    c, s = math.cos(angle), math.sin(angle)
    return transform(((1.0, 0.0, 0.0), (0.0, c, -s), (0.0, s, c)))


def rotate_y(degrees: float) -> np.ndarray:
    angle = math.radians(degrees)
    c, s = math.cos(angle), math.sin(angle)
    return transform(((c, 0.0, s), (0.0, 1.0, 0.0), (-s, 0.0, c)))


def rotate_z(degrees: float) -> np.ndarray:
    angle = math.radians(degrees)
    c, s = math.cos(angle), math.sin(angle)
    return transform(((c, -s, 0.0), (s, c, 0.0), (0.0, 0.0, 1.0)))


# Explicit expected frames; these do not use joints.axis_frame or Pinocchio.
PLUS_Z_FRAME = np.eye(4)
PLUS_Z_ORIGIN = transform(translation=(2.0, -3.0, 5.0))
AXIS_034_BASIS = np.array(
    ((-1.0, 0.0, 0.0), (0.0, -0.8, 0.6), (0.0, 0.6, 0.8)), dtype=float
)
AXIS_034_FRAME = transform(AXIS_034_BASIS, (11.0, -4.0, 7.0))


def actual_matrix(pose) -> np.ndarray:
    result = np.eye(4)
    result[:3, :3] = np.asarray(pose.rotation, dtype=float)
    result[:3, 3] = np.asarray(pose.translation, dtype=float)
    return result


def pose_errors(expected: np.ndarray, actual: np.ndarray) -> tuple[float, float]:
    position = float(np.linalg.norm(expected[:3, 3] - actual[:3, 3]))
    relative = expected[:3, :3].T @ actual[:3, :3]
    cosine = max(-1.0, min(1.0, (float(np.trace(relative)) - 1.0) / 2.0))
    angle = math.degrees(math.acos(cosine))
    return position, angle


def make_body(length: float, width: float, height: float):
    shape = JOINTS._safe.box((0.0, 0.0, 0.0), length, width, height)
    return shape, JOINTS._safe.tessellate(shape)


class JointKinematicsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.assembly = JOINTS.Assembly("AS-002 independent oracle")
        root, _ = make_body(4.0, 3.0, 2.0)
        self.assembly.add_part("root", body=root)
        self.kinds = (
            "fixed",
            "revolute",
            "prismatic",
            "cylindrical",
            "pin_slot",
            "planar",
            "spherical",
        )
        dims = ((3.0, 5.0, 7.0), (4.0, 6.0, 3.0), (5.0, 2.0, 8.0),
                (7.0, 3.0, 4.0), (6.0, 4.0, 9.0), (8.0, 5.0, 2.0), (3.0, 7.0, 5.0))
        for kind, size in zip(self.kinds, dims):
            body, _ = make_body(*size)
            self.assembly.add_part(kind, body=body)
            axis = (0.0, 0.0, 1.0) if kind in ("fixed", "revolute") else (0.0, 3.0, 4.0)
            origin = (2.0, -3.0, 5.0) if kind in ("fixed", "revolute") else (11.0, -4.0, 7.0)
            lower, upper = (-1.0, 1.0) if kind == "fixed" else (-40.0, 40.0)
            if kind == "prismatic":
                lower, upper = -2.0, 2.0
            self.assembly.add_joint(
                kind, kind, "root", kind, origin=origin, axis=axis, lower=lower, upper=upper
            )
        self.assembly.build()

    def test_seven_joint_types_match_independent_matrix_oracles(self) -> None:
        self.assertTrue(np.array_equal(AXIS_034_BASIS[:, 2], (0.0, 0.6, 0.8)))
        self.assertTrue(np.array_equal(PLUS_Z_FRAME[:3, :3], np.eye(3)))
        zero_frames = {"fixed": PLUS_Z_ORIGIN, "revolute": PLUS_Z_ORIGIN}
        zero_frames.update({kind: AXIS_034_FRAME for kind in self.kinds if kind not in zero_frames})
        for kind, expected_pose in zero_frames.items():
            position_error, angle_error = pose_errors(expected_pose, actual_matrix(self.assembly.parts[kind].xform))
            self.assertLessEqual(position_error, POSITION_TOLERANCE_MM, f"zero {kind}")
            self.assertLessEqual(angle_error, ANGLE_TOLERANCE_DEG, f"zero {kind}")
        self.assembly.set_q("revolute", 15.0)
        self.assembly.set_q("prismatic", 1.25)
        self.assembly.set_q("cylindrical", 20.0, slide=2.5)
        self.assembly.set_q("pin_slot", 30.0, slide=2.5)
        self.assembly.set_q("planar", 25.0, slide=2.0, slide_y=-1.0)
        self.assembly.set_q("spherical", rpy=(10.0, 20.0, 30.0))

        expected = {
            "fixed": transform(translation=(2.0, -3.0, 5.0)),
            "revolute": PLUS_Z_ORIGIN @ rotate_z(15.0),
            "prismatic": AXIS_034_FRAME @ translate_z(1.25),
            "cylindrical": AXIS_034_FRAME @ rotate_z(20.0) @ translate_z(2.5),
            "pin_slot": AXIS_034_FRAME @ rotate_z(30.0) @ translate_x(2.5),
            "planar": AXIS_034_FRAME @ translate_x(2.0) @ translate_y(-1.0) @ rotate_z(25.0),
            "spherical": AXIS_034_FRAME @ rotate_z(30.0) @ rotate_y(20.0) @ rotate_x(10.0),
        }
        dofs = {joint["id"]: joint["dof"] for joint in self.assembly.snapshot()["joints"]}
        self.assertEqual(dofs, {
            "fixed": 0, "revolute": 1, "prismatic": 1, "cylindrical": 2,
            "pin_slot": 2, "planar": 3, "spherical": 3,
        })
        maximum_position = 0.0
        maximum_angle = 0.0
        for kind, expected_pose in expected.items():
            position_error, angle_error = pose_errors(expected_pose, actual_matrix(self.assembly.parts[kind].xform))
            maximum_position = max(maximum_position, position_error)
            maximum_angle = max(maximum_angle, angle_error)
            self.assertLessEqual(position_error, POSITION_TOLERANCE_MM, kind)
            self.assertLessEqual(angle_error, ANGLE_TOLERANCE_DEG, kind)
            if kind != "fixed":
                base = PLUS_Z_ORIGIN if kind in ("fixed", "revolute") else AXIS_034_FRAME
                self.assertGreater(position_error + angle_error + np.linalg.norm(expected_pose - base), 0.0)
        print(
            f"AS-002 independent oracle max position error={maximum_position:.9g} mm; "
            f"max angle error={maximum_angle:.9g} deg",
            flush=True,
        )

    def test_compound_coordinates_limits_and_invalid_inputs(self) -> None:
        self.assembly.set_q("cylindrical", 20.0, slide=2.0)
        self.assembly.set_q("cylindrical", slide=4.0)
        self.assertEqual(self.assembly.joints["cylindrical"].target, 20.0)
        self.assertEqual(self.assembly.joints["cylindrical"].slide_target, 4.0)
        self.assembly.drive("cylindrical", 20.0, 25.0, 1)
        self.assertEqual(self.assembly.joints["cylindrical"].target, 25.0)
        self.assertEqual(self.assembly.joints["cylindrical"].slide_target, 4.0)
        self.assembly.drive("prismatic", 0.0, 1.0, 1)
        self.assertEqual(self.assembly.joints["prismatic"].target, 1.0)
        self.assembly.drive("pin_slot", 1.0, 5.0, 1, axis="slide")
        self.assertEqual(self.assembly.joints["pin_slot"].target, 0.0)
        self.assertEqual(self.assembly.joints["pin_slot"].slide_target, 5.0)
        self.assembly.set_q("planar", 15.0, slide=2.0, slide_y=3.0)
        self.assembly.set_q("planar", slide_y=7.0)
        plane = self.assembly.joints["planar"]
        self.assertAlmostEqual(plane.target, 15.0)
        self.assertEqual((plane.slide_target, plane.slide_y_target), (2.0, 7.0))
        self.assembly.drive("planar", 7.0, 9.0, 1, axis="slide_y")
        self.assembly.drive("planar", 2.0, 4.0, 1, axis="slide")
        self.assertAlmostEqual(plane.target, 15.0)
        self.assertEqual((plane.slide_target, plane.slide_y_target), (4.0, 9.0))
        self.assembly.set_q("spherical", rpy=(10.0, 20.0, 30.0))
        self.assembly.drive("spherical", 11.0, 25.0, 1, axis="rx")
        self.assertEqual(self.assembly.joints["spherical"].target, [25.0, 20.0, 30.0])
        self.assembly.drive("spherical", 5.0, 35.0, 1)
        self.assertEqual(self.assembly.joints["spherical"].target, [25.0, 20.0, 35.0])
        self.assembly.drive("spherical", [0.0, 0.0, 0.0], [10.0, 20.0, 30.0], 1)
        self.assertEqual(self.assembly.joints["spherical"].target, [10.0, 20.0, 30.0])

    def test_each_physical_coordinate_moves_independently_and_preserves_others(self) -> None:
        cases = {
            "revolute": ({"value": 11.0}, [({"value": 17.0}, {"angle": 17.0})]),
            "prismatic": ({"value": 0.5}, [({"value": 1.25}, {"distance": 1.25})]),
            "cylindrical": ({"value": 11.0, "slide": 1.5}, [({"value": 17.0}, {"angle": 17.0, "slide": 1.5}), ({"slide": 2.5}, {"angle": 11.0, "slide": 2.5})]),
            "pin_slot": ({"value": 11.0, "slide": 1.5}, [({"value": 17.0}, {"angle": 17.0, "slide": 1.5}), ({"slide": 2.5}, {"angle": 11.0, "slide": 2.5})]),
            "planar": ({"value": 11.0, "slide": 1.5, "slide_y": -2.0}, [({"value": 17.0}, {"angle": 17.0, "slide_x": 1.5, "slide_y": -2.0}), ({"slide": 2.5}, {"angle": 11.0, "slide_x": 2.5, "slide_y": -2.0}), ({"slide_y": -3.0}, {"angle": 11.0, "slide_x": 1.5, "slide_y": -3.0})]),
            "spherical": ({"rx": 11.0, "ry": 21.0, "rz": 31.0}, [({"rx": 17.0}, {"rx": 17.0, "ry": 21.0, "rz": 31.0}), ({"ry": 27.0}, {"rx": 11.0, "ry": 27.0, "rz": 31.0}), ({"rz": 37.0}, {"rx": 11.0, "ry": 21.0, "rz": 37.0})]),
        }
        for jid, (base_args, moves) in cases.items():
            for move_args, coordinates in moves:
                self.assembly.set_q(jid, **base_args)
                before = self.assembly.joints[jid]
                before_target = copy.deepcopy(before.target)
                before_slide, before_slide_y = before.slide_target, before.slide_y_target
                self.assembly.set_q(jid, **move_args)
                joint = self.assembly.joints[jid]
                if jid == "spherical":
                    self.assertEqual(joint.target, [coordinates["rx"], coordinates["ry"], coordinates["rz"]])
                else:
                    self.assertAlmostEqual(float(joint.target), coordinates.get("angle", coordinates.get("distance", float(before_target))))
                if "slide" not in move_args:
                    self.assertEqual(joint.slide_target, before_slide)
                if "slide_y" not in move_args:
                    self.assertEqual(joint.slide_y_target, before_slide_y)
                if jid == "cylindrical":
                    expected_pose = AXIS_034_FRAME @ rotate_z(coordinates["angle"]) @ translate_z(coordinates["slide"])
                elif jid == "pin_slot":
                    expected_pose = AXIS_034_FRAME @ rotate_z(coordinates["angle"]) @ translate_x(coordinates["slide"])
                elif jid == "planar":
                    expected_pose = AXIS_034_FRAME @ translate_x(coordinates["slide_x"]) @ translate_y(coordinates["slide_y"]) @ rotate_z(coordinates["angle"])
                elif jid == "spherical":
                    expected_pose = AXIS_034_FRAME @ rotate_z(coordinates["rz"]) @ rotate_y(coordinates["ry"]) @ rotate_x(coordinates["rx"])
                elif jid == "revolute":
                    expected_pose = PLUS_Z_ORIGIN @ rotate_z(coordinates["angle"])
                else:
                    expected_pose = AXIS_034_FRAME @ translate_z(coordinates["distance"])
                position_error, angle_error = pose_errors(expected_pose, actual_matrix(self.assembly.parts[jid].xform))
                self.assertLessEqual(position_error, POSITION_TOLERANCE_MM, jid)
                self.assertLessEqual(angle_error, ANGLE_TOLERANCE_DEG, jid)

        for jid, upper in (("revolute", 40.0), ("cylindrical", 40.0), ("pin_slot", 40.0), ("planar", 40.0)):
            self.assembly.set_q(jid, upper + 10.0)
            self.assertEqual(self.assembly.joints[jid].target, upper)
        self.assembly.set_q("prismatic", 9.0)
        self.assertEqual(self.assembly.joints["prismatic"].target, 2.0)
        self.assembly.set_q("spherical", rpy=(70.0, 0.0, 0.0))
        self.assertEqual(self.assembly.joints["spherical"].target[0], 70.0)
        self.assembly.set_q("cylindrical", slide=100.0)
        self.assertEqual(self.assembly.joints["cylindrical"].slide_target, 100.0)

        fixed_before = actual_matrix(self.assembly.parts["fixed"].xform)
        q_before = self.assembly.q.copy()
        targets_before = {jid: copy.deepcopy(joint.target) for jid, joint in self.assembly.joints.items()}
        poses_before = {pid: actual_matrix(part.xform) for pid, part in self.assembly.parts.items()}
        for call in (
            lambda: self.assembly.set_q("fixed", 0.0),
            lambda: self.assembly.drive("fixed", 0.0, 1.0),
            lambda: self.assembly.set_q("missing", 0.0),
            lambda: self.assembly.drive("missing", 0.0, 1.0),
            lambda: self.assembly.set_q("revolute", 5.0, slide=1.0),
            lambda: self.assembly.set_q("cylindrical", slide=1.0, slide_y=2.0),
            lambda: self.assembly.drive("cylindrical", 0.0, 1.0, axis="slide_y"),
            lambda: self.assembly.drive("planar", math.nan, 1.0, axis="slide_x"),
            lambda: self.assembly.set_q("revolute", math.nan),
            lambda: self.assembly.set_q("planar", slide=math.inf),
        ):
            with self.assertRaises(JOINTS.JointError):
                call()
            np.testing.assert_array_equal(self.assembly.q, q_before)
            self.assertEqual(
                {jid: joint.target for jid, joint in self.assembly.joints.items()},
                targets_before,
            )
            for pid, part in self.assembly.parts.items():
                np.testing.assert_array_equal(actual_matrix(part.xform), poses_before[pid])
            np.testing.assert_allclose(actual_matrix(self.assembly.parts["fixed"].xform), fixed_before)

    def test_cylindrical_and_planar_usd_drive_targets_follow_fk_targets(self) -> None:
        stage = self.assembly.stage
        cyl_slide = stage.GetPrimAtPath("/World/joints/cylindrical_slide")
        self.assertAlmostEqual(float(usd_drive_target(cyl_slide, "linear")), 0.0, places=6)
        planar = stage.GetPrimAtPath("/World/joints/planar")
        self.assertAlmostEqual(float(usd_drive_target(planar, "transY")), 0.0, places=6)

        self.assembly.set_q("cylindrical", 21.0, slide=3.75)
        self.assembly.set_q("planar", 12.0, slide=4.5, slide_y=-2.25)
        stage = self.assembly.stage
        cyl_slide = stage.GetPrimAtPath("/World/joints/cylindrical_slide")
        planar = stage.GetPrimAtPath("/World/joints/planar")
        self.assertAlmostEqual(
            float(usd_drive_target(cyl_slide, "linear")), 3.75, places=6
        )
        self.assertAlmostEqual(float(usd_drive_target(planar, "rotZ")), 12.0, places=6)
        self.assertAlmostEqual(float(usd_drive_target(planar, "transX")), 4.5, places=6)
        self.assertAlmostEqual(float(usd_drive_target(planar, "transY")), -2.25, places=6)
        self.assertAlmostEqual(float(usd_drive_target(planar, "angular")), 12.0, places=6)
        self.assertAlmostEqual(float(usd_drive_target(planar, "linear")), 4.5, places=6)
        limit = JOINTS.UsdPhysics.LimitAPI(planar, "rotZ")
        self.assertAlmostEqual(float(limit.GetLowAttr().Get()), -40.0, places=6)
        self.assertAlmostEqual(float(limit.GetHighAttr().Get()), 40.0, places=6)
        self.assertIs(planar.GetCustomDataByKey("kinematicOnly"), True)
        self.assertIn("not solver-equivalent", stage.GetMetadata("comment"))
        pin_slot = stage.GetPrimAtPath("/World/joints/pin_slot_rev")
        self.assertEqual(
            pin_slot.GetCustomDataByKey("coordinateConvention"),
            "RZ then PX; slide follows rotated local X",
        )

    def test_usd_local_frames_match_off_axis_nested_fk_frames(self) -> None:
        assembly = JOINTS.Assembly("nested USD joint frames")
        root_body, _ = make_body(4.0, 3.0, 2.0)
        middle_body, _ = make_body(5.0, 2.0, 7.0)
        leaf_body, _ = make_body(3.0, 8.0, 4.0)
        local_middle_rotation = rotate_z(11.0)[:3, :3]
        local_leaf_rotation = rotate_x(-7.0)[:3, :3]
        local_middle = JOINTS.pin.SE3(local_middle_rotation, np.array((2.0, -1.0, 3.0)))
        local_leaf = JOINTS.pin.SE3(local_leaf_rotation, np.array((-2.0, 4.0, 1.0)))
        assembly.add_part("root", body=root_body)
        assembly.add_part("middle", body=middle_body, local_from_joint=local_middle)
        assembly.add_part("leaf", body=leaf_body, local_from_joint=local_leaf)
        f0 = transform(AXIS_034_BASIS, (4.0, 1.0, 7.0))
        f1 = transform(translation=(13.0, -6.0, 5.0))
        assembly.add_joint("parent_turn", "revolute", "root", "middle", origin=(4.0, 1.0, 7.0), axis=(0.0, 3.0, 4.0))
        assembly.add_joint("child_turn", "revolute", "middle", "leaf", origin=(13.0, -6.0, 5.0), axis=(0.0, 0.0, 1.0))
        assembly.build()
        initial_stage = assembly.stage
        initial_frame_prim = initial_stage.GetPrimAtPath("/World/joints/child_turn")
        zero_local0 = usd_local_matrix(initial_frame_prim, 0)
        zero_local1 = usd_local_matrix(initial_frame_prim, 1)
        local_middle_matrix = transform(local_middle_rotation, (2.0, -1.0, 3.0))
        local_leaf_matrix = transform(local_leaf_rotation, (-2.0, 4.0, 1.0))
        assembly.set_q("parent_turn", 23.0)
        assembly.set_q("child_turn", 17.0)
        expected_middle = f0 @ rotate_z(23.0) @ local_middle_matrix
        expected_leaf = f0 @ rotate_z(23.0) @ np.linalg.inv(f0) @ f1 @ rotate_z(17.0) @ local_leaf_matrix
        for pid, expected_pose in (("middle", expected_middle), ("leaf", expected_leaf)):
            position_error, angle_error = pose_errors(expected_pose, actual_matrix(assembly.parts[pid].xform))
            self.assertLessEqual(position_error, POSITION_TOLERANCE_MM)
            self.assertLessEqual(angle_error, ANGLE_TOLERANCE_DEG)

        q_before_authoring = assembly.q.copy()
        targets_before_authoring = {
            jid: copy.deepcopy(joint.target) for jid, joint in assembly.joints.items()
        }
        poses_before_authoring = {
            pid: actual_matrix(part.xform) for pid, part in assembly.parts.items()
        }
        stage = assembly.author_usd()
        np.testing.assert_array_equal(assembly.q, q_before_authoring)
        self.assertEqual(
            {jid: joint.target for jid, joint in assembly.joints.items()},
            targets_before_authoring,
        )
        for pid, part in assembly.parts.items():
            np.testing.assert_array_equal(actual_matrix(part.xform), poses_before_authoring[pid])

        frame_prim = stage.GetPrimAtPath("/World/joints/child_turn")
        parent_rest = f0 @ local_middle_matrix
        child_rest = f1 @ local_leaf_matrix
        expected_joint_frame = f1
        local0 = usd_local_matrix(frame_prim, 0)
        local1 = usd_local_matrix(frame_prim, 1)
        np.testing.assert_allclose(local0, zero_local0, atol=1e-6)
        np.testing.assert_allclose(local1, zero_local1, atol=1e-6)
        frame0 = parent_rest @ local0
        frame1 = child_rest @ local1
        np.testing.assert_allclose(frame0, expected_joint_frame, atol=1e-6)
        np.testing.assert_allclose(frame1, expected_joint_frame, atol=1e-6)
        self.assertGreater(np.linalg.norm(local0[:3, 3]), 0.1)
        self.assertAlmostEqual(float(usd_drive_target(frame_prim, "angular")), 17.0, places=6)
        parent_frame_prim = stage.GetPrimAtPath("/World/joints/parent_turn")
        self.assertAlmostEqual(float(usd_drive_target(parent_frame_prim, "angular")), 23.0, places=6)


def usd_drive_target(prim, name: str):
    drive = JOINTS.UsdPhysics.DriveAPI(prim, name)
    return drive.GetTargetPositionAttr().Get()


def usd_quaternion_matrix(quaternion) -> np.ndarray:
    w = float(quaternion.GetReal())
    vector = quaternion.GetImaginary()
    x, y, z = float(vector[0]), float(vector[1]), float(vector[2])
    return np.array(
        ((1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)),
         (2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)),
         (2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y))),
        dtype=float,
    )


def usd_local_matrix(prim, end: int) -> np.ndarray:
    position = prim.GetAttribute(f"physics:localPos{end}").Get()
    rotation = prim.GetAttribute(f"physics:localRot{end}").Get()
    return transform(usd_quaternion_matrix(rotation), (float(position[0]), float(position[1]), float(position[2])))


class JointDocumentAndAPITests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.backup_path = Path(self.temporary.name) / "last-saved-document.json"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_checked_in_v1_fixture_matches_static_independent_pose_matrices(self) -> None:
        legacy = json.loads(V1_FIXTURE.read_text(encoding="utf-8"))
        expected = json.loads(EXPECTED_FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(legacy["version"], 1)
        session = viewer.Session(document_backup_path=self.backup_path)
        payload = session.load_document(legacy)
        self.assertEqual(payload["document_status"]["source_version"], 1)
        self.assertEqual(len(session.assembly.joints), 7)
        self.assertEqual({joint.kind for joint in session.assembly.joints.values()}, {
            "fixed", "revolute", "prismatic", "cylindrical", "pin_slot", "planar", "spherical",
        })
        api_names = {
            "angle_deg": "value", "distance_mm": "value", "slide_mm": "slide",
            "slide_x_mm": "slide", "slide_y_mm": "slide_y",
            "rx_deg": "rx", "ry_deg": "ry", "rz_deg": "rz",
        }
        max_position_error = 0.0
        max_angle_error = 0.0
        for jid, entry in expected["joints"].items():
            for case in entry["cases"].values():
                args = {api_names[key]: value for key, value in case["coordinates"].items()}
                if args:
                    session.assembly_action("set_q", {"joint": jid, **args})
                expected_matrix = np.asarray(case["matrix"], dtype=float)
                actual = actual_matrix(session.assembly.parts[session.assembly.joints[jid].child].xform)
                position_error, angle_error = pose_errors(expected_matrix, actual)
                max_position_error = max(max_position_error, position_error)
                max_angle_error = max(max_angle_error, angle_error)
                self.assertLessEqual(position_error, expected["tolerance"]["position_mm"], jid)
                self.assertLessEqual(angle_error, expected["tolerance"]["orientation_deg"], jid)
        self.assertLessEqual(max_position_error, 0.01)
        self.assertLessEqual(max_angle_error, 0.1)

    def test_v1_api_save_v2_reopen_preserves_all_joint_targets_and_backup(self) -> None:
        legacy = json.loads(V1_FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(legacy["version"], 1)
        seed = viewer.Session(document_backup_path=self.backup_path)
        seed.load_document(legacy)
        original_backup = seed.save_document_to_backup()
        self.assertEqual(self.backup_path.read_bytes(), original_backup)

        session = viewer.Session(document_backup_path=self.backup_path)
        loaded = session.load_document(legacy)
        self.assertEqual(loaded["document_status"]["source_version"], 1)
        self.assertEqual(self.backup_path.read_bytes(), original_backup)
        poses = {
            "revolute": {"value": 90.0},
            "slider": {"value": 1.0},
            "cylindrical": {"value": 90.0, "slide": 3.0},
            "pin_slot": {"value": 90.0, "slide": 4.0},
            "planar": {"value": 90.0, "slide": 2.0, "slide_y": -1.0},
            "ball": {"rx": 90.0, "ry": 90.0, "rz": 90.0},
        }
        for jid, coordinates in poses.items():
            session.assembly_action("set_q", {"joint": jid, **coordinates})

        session._surface_measurement = {"cached": "surface"}
        session._measurement_cache = {123: {"cached": "component"}}
        before_invalid = self._state(session)
        invalid_requests = (
            lambda: session.assembly_action("set_q", {"joint": "missing", "value": 1.0}),
            lambda: session.assembly_action("set_q", {"joint": "cylindrical", "slide": 1.0, "slide_y": 2.0}),
            lambda: session.assembly_action("set_q", {"joint": "revolute", "value": math.nan}),
            lambda: session.assembly_action("set_q", {"joint": "planar", "unknown_coordinate": 1.0}),
            lambda: session.assembly_action("drive", {"joint": "cylindrical", "axis": "slide_y", "start": 0.0, "end": 1.0}),
        )
        for request in invalid_requests:
            with self.assertRaises(JOINTS.JointError):
                request()
            self.assertEqual(self._state(session), before_invalid)

        saved = session.save_document()
        self.assertEqual(saved["version"], 3)
        self.assertEqual(saved["integrity"]["algorithm"], "sha256")
        self.assertEqual(self.backup_path.read_bytes(), original_backup)
        exported = session.save_document_to_backup()
        self.assertEqual(json.loads(exported)["version"], 3)
        v2_backup = self.backup_path.read_bytes()
        reopened = viewer.Session(document_backup_path=self.backup_path)
        reopened_payload = reopened.load_document(saved)
        self.assertEqual(reopened_payload["document_status"]["state"], "verified")
        self.assertEqual(self.backup_path.read_bytes(), v2_backup)
        for jid, expected in poses.items():
            joint = reopened.assembly.joints[jid]
            if "value" in expected:
                self.assertAlmostEqual(float(joint.target), expected["value"])
            if "rx" in expected:
                np.testing.assert_allclose(joint.target, [expected["rx"], expected["ry"], expected["rz"]])
            if "slide" in expected:
                self.assertAlmostEqual(joint.slide_target, expected["slide"])
            if "slide_y" in expected:
                self.assertAlmostEqual(joint.slide_y_target, expected["slide_y"])
            old_pose = actual_matrix(session.assembly.parts[joint.child].xform)
            new_pose = actual_matrix(reopened.assembly.parts[joint.child].xform)
            np.testing.assert_allclose(new_pose, old_pose, atol=1e-8)

    @staticmethod
    def _state(session: viewer.Session) -> dict:
        return {
            "definition": session.assembly.definition(),
            "poses": {pid: actual_matrix(part.xform).tolist() for pid, part in session.assembly.parts.items()},
            "document_status": copy.deepcopy(session._document_status_payload()),
            "history": viewer._history_definitions(session.dag),
            "integrity": copy.deepcopy(session._document_integrity_state),
            "digest": session._validated_document_digest,
            "surface": copy.deepcopy(session._surface_measurement),
            "measurements": copy.deepcopy(session._measurement_cache),
            "undo": copy.deepcopy(session.undo_stack),
            "redo": copy.deepcopy(session.redo_stack),
        }


if __name__ == "__main__":
    unittest.main(verbosity=2)
