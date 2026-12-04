from __future__ import annotations

import copy
import hashlib
import json
import math
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viewer


kernel = viewer._kinematics


def pose(x=0, y=0, z=0):
    value = np.eye(4)
    value[:3, 3] = [x, y, z]
    return value.tolist()


class QuietHandler(viewer.Handler):
    def log_message(self, *args):
        pass


class F7AssemblySessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = viewer.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.backup = Path(self.temporary.name) / "last-saved.cadworkbench.json"
        self.session = viewer.Session(document_backup_path=self.backup)
        self.global_session = patch.object(viewer, "SESSION", self.session)
        self.global_session.start()
        self.addCleanup(self.global_session.stop)
        self.kin("add_component", cid="BASE", grounded=True)
        self.kin("add_component", cid="LINK", pose=pose(15))
        self.kin("add_origin", oid="base_origin", cid="BASE")
        self.kin("add_origin", oid="link_origin", cid="LINK")
        self.request("/api/session/select", {"kind": "face", "id": 0})

    def request(self, path, body=None, status=200):
        message = Request(self.url + path, data=json.dumps(body).encode() if body is not None else None,
                          headers={"Content-Type": "application/json"})
        try:
            with urlopen(message, timeout=30) as response:
                actual, raw = response.status, response.read()
        except HTTPError as exc:
            actual, raw = exc.code, exc.read()
        result = json.loads(raw)
        self.assertEqual(actual, status, result.get("error"))
        return result

    def kin(self, action, **arguments):
        return self.request("/api/assembly", {"action": "kin_" + action, **arguments})

    def reject(self, action, **arguments):
        self.reject_request("/api/assembly", {"action": "kin_" + action, **arguments})

    def reject_request(self, path, body):
        self.request("/api/document/save", {})
        saved_sha = hashlib.sha256(self.backup.read_bytes()).hexdigest()
        before = self.session.document_signature()
        dag, assembly = self.session.dag, self.session.kinematics
        model, stage = assembly.model, assembly.stage
        response = self.request(path, body, status=400)
        self.assertFalse(response["ok"])
        self.assertTrue(response["error"])
        self.assertEqual(self.session.document_signature(), before)
        self.assertEqual(before["backup_bytes_sha256"], saved_sha)
        self.assertEqual(hashlib.sha256(self.backup.read_bytes()).hexdigest(), saved_sha)
        self.assertIs(self.session.dag, dag)
        self.assertIs(self.session.kinematics, assembly)
        self.assertIs(assembly.model, model)
        self.assertIs(assembly.stage, stage)

    def test_owner_component_timelines_are_isolated_and_persisted(self):
        fresh = viewer.Session(document_backup_path=Path(self.temporary.name) / "components.json")
        fresh.new_component("Part2")
        first_history = copy.deepcopy(fresh._legacy_component_histories["Part1"])
        first_component_export = copy.deepcopy(fresh.export_session()["components"]["Part1"])
        translated = fresh.apply("translate", {"offset": [10, 0, 0]})
        self.assertTrue(translated["ok"], translated.get("error"))
        fresh.commit_component("Part2")
        self.assertEqual(fresh._legacy_component_histories["Part1"], first_history)
        fresh.new_component("Part3")
        translated = fresh.apply("translate", {"offset": [20, 0, 0]})
        self.assertTrue(translated["ok"], translated.get("error"))
        fresh.commit_component("Part3")
        fresh.assemble_components({})
        first_id = viewer._legacy_component_id("Part1")
        second_id = viewer._legacy_component_id("Part2")
        self.assertAlmostEqual(fresh.component_bodies[second_id].bounding_box()[0][0]
                               - fresh.component_bodies[first_id].bounding_box()[0][0], 10.0)
        fresh.assembly.set_limits("j1", lower=-25, upper=75)
        fresh.assembly.set_q("j1", 30)
        fresh.assembly.add_motion_link("j1", "j2", ratio=0.5, offset=2)
        expected = fresh.assembly.snapshot()
        expected_definition = fresh.assembly.definition()
        reopened = viewer.Session(document_backup_path=Path(self.temporary.name) / "components-reopen.json")
        reopened.load_document(fresh.save_document())
        self.assertEqual(reopened.export_session()["active_component"], "Part3")
        self.assertEqual(reopened.export_session()["components"]["Part1"], first_component_export)
        np.testing.assert_allclose(reopened.assembly.snapshot()["q"], expected["q"], atol=1e-9, rtol=0)
        self.assertEqual(reopened.assembly.snapshot()["joints"], expected["joints"])
        self.assertEqual(reopened.assembly.definition(), expected_definition)

    def test_owner_drive_preserves_legacy_same_coordinate_fixed_precedence(self):
        self.request("/api/assembly", {"action": "planar"})
        planar = next(joint for joint in self.session.assembly.joints.values() if joint.kind == "planar")
        self.request("/api/assembly", {
            "action": "drive", "joint": planar.id, "axis": "slide",
            "start": 5, "end": 15, "steps": 1, "slide": 3,
        })
        state = next(row for row in self.session.assembly.snapshot()["joints"] if row["id"] == planar.id)
        self.assertAlmostEqual(state["target"], 15)
        self.assertAlmostEqual(state["slide"], 3)

    def joint(self, kind="revolute", jid="joint", child="LINK", child_origin="link_origin", parent_origin="base_origin"):
        return self.kin("add_joint", jid=jid, kind=kind, parent="BASE", child=child,
                        parent_origin=parent_origin, child_origin=child_origin)

    def assert_dof(self, rank, directions, parent="BASE", child="LINK"):
        before = self.session.document_signature()
        measured = self.kin("measure_dof", parent=parent, child=child)["result"]
        self.assertEqual(measured["rank"], rank, measured)
        self.assertEqual({key for key, allowed in measured["allowed"].items() if allowed}, set(directions), measured)
        self.assertEqual(self.session.document_signature(), before)

    def planes(self, distance=15):
        return [{"kind": "plane", "parent_frame": kernel.frame(z=axis),
                 "child_frame": kernel.frame(z=axis), "distance": gap}
                for axis, gap in (((1, 0, 0), distance), ((0, 1, 0), 0), ((0, 0, 1), 0))]

    def test_rigid_valid_and_invalid_grounded_conflict(self):
        self.kin("ground", cid="LINK")
        self.reject("add_joint", jid="bad", kind="rigid", parent="BASE", child="LINK",
                    parent_origin="base_origin", child_origin="link_origin")
        self.kin("unground", cid="LINK")
        self.kin("add_origin", oid="at20", cid="BASE", point=[20, 5, 5])
        self.joint("rigid", parent_origin="at20")
        np.testing.assert_allclose(self.session.kinematics.components["LINK"]["pose"], pose(20, 5, 5), atol=1e-10)
        self.assert_dof(0, [])

    def test_internal_component_valid_fixture_hierarchy_and_v3_roundtrip(self):
        definitions = copy.deepcopy(self.session.dag.to_list())
        bodies = set(self.session.dag.bodies)
        original_assembly = self.session.kinematics.snapshot()
        fixture = self.kin("components_fixture")
        self.assertEqual(fixture["result"]["fixture"], "FX-F7-COMPONENTS")
        self.assertEqual(set(self.session.dag.bodies), bodies | {"BODY-A"})
        self.assertEqual(self.session.dag.to_list()[:-1], definitions)
        self.assertEqual(self.session.kinematics.snapshot(), original_assembly)
        self.assertAlmostEqual(kernel.legacy._safe.validate_native_solid(self.session.dag.bodies["BODY-A"]), 1000, places=9)
        c1 = self.kin("create_internal_component", cid="C1", body_id="BODY-A", parent="ROOT", local_transform=pose(10))["kinematics"]["components"]["C1"]
        self.assertEqual(c1["path"], "ROOT/C1")
        self.assertEqual(c1["kind"], "internal")
        self.assertEqual(c1["source_body_id"], "BODY-A")
        self.assertIsNone(c1["external_link"])
        self.assertAlmostEqual(c1["volume_mm3"], 1000, places=9)
        np.testing.assert_allclose(c1["local_transform"], pose(10), atol=1e-12)
        np.testing.assert_allclose(c1["root_transform"], pose(10), atol=1e-12)
        self.kin("create_internal_component", cid="C2", body_id="BODY-A", parent="C1", local_transform=pose(0, 20))
        before = self.session.kinematics.snapshot()
        saved = self.request("/api/document/save", {})
        self.assertEqual(saved["version"], 3)
        backup = self.backup.read_bytes()
        opened = self.request("/api/document/open", {"document": saved})
        self.assertEqual(opened["kinematics"]["components"], before["components"])
        self.assertIn("BODY-A", self.session.dag.bodies)
        self.assertEqual(self.backup.read_bytes(), backup)
        np.testing.assert_allclose(opened["kinematics"]["components"]["C2"]["root_transform"], pose(10, 20), atol=1e-9)

    def test_internal_component_invalid_http_inputs_preserve_signature_and_saved_bytes(self):
        self.kin("components_fixture")
        self.kin("create_internal_component", cid="C1", body_id="BODY-A")
        for arguments in ({"parent": "P99"}, {"name": "C1"}, {"body_id": ""},
                          {"body_id": "C99"}, {"local_transform": pose(float("inf"))}):
            with self.subTest(arguments=arguments):
                self.reject("create_internal_component", **{"cid": "C2", "body_id": "BODY-A", **arguments})
        self.reject("components_fixture")
        self.reject("components_fixture", unexpected=True)
        saved = self.request("/api/document/save", {})
        for key, value in (("parent", "P99"), ("path", "ROOT/WRONG"), ("external_link", "external.json")):
            malformed = copy.deepcopy(saved)
            malformed["kinematics"]["assembly"]["components"]["C1"][key] = value
            malformed["integrity"]["digest"] = viewer._document_content_digest(malformed)
            with self.subTest(key=key):
                self.reject_request("/api/document/open", {"document": malformed})

    def test_internal_component_fixture_payload_failure_is_atomic(self):
        original = viewer.Session.payload

        def fail_candidate(session):
            if session is not self.session and "BODY-A" in session.dag.bodies:
                raise ValueError("injected internal fixture payload failure")
            return original(session)

        with patch.object(viewer.Session, "payload", fail_candidate):
            self.reject("components_fixture")

    def test_revolute_valid_and_invalid_zero_axis(self):
        self.joint()
        self.kin("set_coordinates", jid="joint", coordinates={"angle": 10})
        rotation = np.array(self.session.kinematics.components["LINK"]["pose"])[:3, :3]
        self.assertAlmostEqual(math.degrees(math.atan2(rotation[1, 0], rotation[0, 0])), 10)
        self.kin("set_coordinates", jid="joint", coordinates={"angle": 0})
        self.assert_dof(1, ["Rz"])
        self.reject("add_origin", oid="bad", cid="BASE", z=[0, 0, 0])

    def test_slider_valid_and_invalid_zero_direction(self):
        self.kin("add_origin", oid="px", cid="BASE", z=[1, 0, 0])
        self.kin("add_origin", oid="cx", cid="LINK", z=[1, 0, 0])
        self.joint("slider", parent_origin="px", child_origin="cx")
        self.kin("set_coordinates", jid="joint", coordinates={"distance": 10})
        self.assertAlmostEqual(self.session.kinematics.components["LINK"]["pose"][0][3], 10)
        self.assert_dof(1, ["Tx"])
        self.reject("add_origin", oid="bad", cid="LINK", z=[0, 0, 0])

    def test_cylindrical_valid_and_invalid_nonfinite_origin(self):
        self.joint("cylindrical")
        self.assert_dof(2, ["Tz", "Rz"])
        self.kin("set_coordinates", jid="joint", coordinates={"angle": 10, "slide": 10})
        self.assertAlmostEqual(self.session.kinematics.components["LINK"]["pose"][2][3], 10)
        self.reject("add_origin", oid="bad", cid="BASE", point=[math.nan, 0, 0])

    def test_pin_slot_valid_and_invalid_deleted_origin(self):
        self.joint("pin-slot")
        self.assert_dof(2, ["Tx", "Rz"])
        self.kin("set_coordinates", jid="joint", coordinates={"angle": 90, "slide": 10})
        np.testing.assert_allclose(np.array(self.session.kinematics.components["LINK"]["pose"])[:3, 3], [0, 10, 0], atol=1e-9)
        self.kin("add_origin", oid="deleted", cid="LINK")
        self.kin("delete_origin", oid="deleted")
        self.reject("add_joint", jid="bad", kind="pin-slot", parent="BASE", child="LINK",
                    parent_origin="base_origin", child_origin="deleted")

    def test_planar_valid_and_invalid_zero_normal(self):
        self.joint("planar")
        self.assert_dof(3, ["Tx", "Ty", "Rz"])
        self.kin("set_coordinates", jid="joint", coordinates={"slide_x": 10, "slide_y": 10, "angle": 10})
        np.testing.assert_allclose(np.array(self.session.kinematics.components["LINK"]["pose"])[:3, 3], [10, 10, 0])
        self.reject("add_origin", oid="bad", cid="BASE", z=[0, 0, 0])

    def test_ball_valid_and_invalid_grounded_centers(self):
        self.kin("ground", cid="LINK")
        self.reject("add_joint", jid="bad", kind="ball", parent="BASE", child="LINK",
                    parent_origin="base_origin", child_origin="link_origin")
        self.kin("unground", cid="LINK")
        self.joint("ball")
        self.assert_dof(3, ["Rx", "Ry", "Rz"])
        for axis in ("rx", "ry", "rz"):
            self.kin("set_coordinates", jid="joint", coordinates={key: 10 if key == axis else 0 for key in ("rx", "ry", "rz")})
            np.testing.assert_allclose(np.array(self.session.kinematics.components["LINK"]["pose"])[:3, 3], [0, 0, 0], atol=1e-6)

    def test_constrain_components_valid_and_invalid_contradiction(self):
        bad = self.planes(10)
        bad.append(dict(bad[0], distance=20))
        self.reject("constrain_components", rid="bad", parent="BASE", child="LINK", relations=bad)
        before = copy.deepcopy(self.session.kinematics.components)
        result = self.kin("constrain_components", rid="relations", parent="BASE", child="LINK", relations=self.planes())
        self.assertEqual(result["result"], 6)
        self.assertEqual(self.session.kinematics.components, before)
        self.assert_dof(0, [])

    def test_as_built_joint_valid_and_invalid_deleted_references(self):
        before = copy.deepcopy(self.session.kinematics.components)
        self.kin("as_built", jid="joint", kind="revolute", parent="BASE", child="LINK", world_origin=kernel.frame((20, 5, 5)))
        self.assertEqual(self.session.kinematics.components, before)
        self.assertEqual(len(self.session.kinematics.joints), 1)
        self.assert_dof(1, ["Rz"])
        self.kin("add_component", cid="DELETED")
        self.kin("delete_component", cid="DELETED")
        self.reject("as_built", jid="bad", kind="revolute", parent="BASE", child="DELETED", world_origin=pose())
        self.kin("add_origin", oid="deleted", cid="BASE")
        self.kin("delete_origin", oid="deleted")
        self.reject("as_built", jid="bad", kind="revolute", parent="BASE", child="LINK", world_origin="deleted")

    def test_joint_origin_valid_and_invalid_parallel_axes(self):
        self.kin("add_origin", oid="at20", cid="LINK", point=[20, 5, 5], z=[0, 0, 2], x=[2, 1, 0])
        local = np.array(self.session.kinematics.origins["at20"]["frame"])
        np.testing.assert_allclose(local[:3, :3].T @ local[:3, :3], np.eye(3), atol=1e-12)
        self.assertAlmostEqual(np.linalg.det(local[:3, :3]), 1)
        world = np.array(self.session.kinematics.components["LINK"]["pose"]) @ local
        np.testing.assert_allclose(world[:3, 3], [35, 5, 5])
        self.reject("add_origin", oid="bad", cid="BASE", x=[0, 0, 2])

    def test_rigid_group_valid_merge_move_and_invalid_deleted_member(self):
        self.kin("unground", cid="BASE")
        result = self.kin("rigid_group", gid="group", members=["BASE", "LINK"])
        self.assertEqual(result["result"], 2)
        self.assertEqual(result["kinematics"]["groups"]["group"]["member_count"], 2)
        self.assert_dof(0, [])
        self.kin("move_group", gid="group", translation=[10, 0, 0])
        self.assertAlmostEqual(self.session.kinematics.components["BASE"]["pose"][0][3], 10)
        self.assertAlmostEqual(self.session.kinematics.components["LINK"]["pose"][0][3], 25)
        self.kin("add_component", cid="THIRD", pose=pose(40))
        self.assertEqual(self.kin("rigid_group", gid="merged", members=["LINK", "THIRD"])["result"], 3)
        self.assertNotIn("group", self.session.kinematics.groups)
        self.kin("add_component", cid="DELETED")
        self.kin("delete_component", cid="DELETED")
        self.reject("rigid_group", gid="bad", members=["BASE", "DELETED"])

    def test_drive_joints_valid_and_invalid_outside_limits(self):
        self.joint()
        self.kin("edit_joint", jid="joint", limits={"angle": [0, 90]})
        result = self.kin("drive", jid="joint", coordinate="angle", start=0, end=90, steps=2)
        self.assertEqual(len(result["frames"]), 3)
        for frame, angle in zip(result["frames"], (0, 45, 90)):
            rotation = np.array(frame["components"]["LINK"]["pose"])[:3, :3]
            self.assertAlmostEqual(math.degrees(math.atan2(rotation[1, 0], rotation[0, 0])), angle, delta=0.01)
            self.assertEqual(frame["joints"]["joint"]["kind"], "revolute")
        self.assertEqual(self.session.kinematics.joints["joint"]["coordinates"]["angle"], 90)
        self.reject("drive", jid="joint", coordinate="angle", start=0, end=120, steps=3)

    def test_motion_link_valid_and_invalid_rigid_joints(self):
        self.joint(jid="first")
        self.kin("add_component", cid="THIRD", pose=pose(40))
        self.kin("as_built", jid="second", kind="revolute", parent="BASE", child="THIRD", world_origin=pose(40))
        self.kin("add_motion_link", lid="link", source="first", target="second", ratio=-2)
        for source, target in ((30, -60), (-15, 30)):
            self.kin("set_coordinates", jid="first", coordinates={"angle": source})
            self.assertAlmostEqual(self.session.kinematics.joints["second"]["coordinates"]["angle"], target)
        frames = self.kin("drive", jid="first", coordinate="angle", start=-15, end=30, steps=2)["frames"]
        for frame in frames:
            self.assertEqual(frame["joints"]["second"]["coordinates"]["angle"], -2 * frame["joints"]["first"]["coordinates"]["angle"])
        for cid, jid in (("R1", "rigid1"), ("R2", "rigid2")):
            self.kin("add_component", cid=cid)
            self.kin("as_built", jid=jid, kind="rigid", parent="BASE", child=cid, world_origin=pose())
        self.reject("add_motion_link", lid="bad", source="rigid1", target="rigid2", ratio=-2)

    def test_joint_limits_valid_endpoints_and_invalid_reversed_interval(self):
        self.joint()
        self.kin("edit_joint", jid="joint", limits={"angle": [-30, 60]})
        self.kin("add_component", cid="SLIDE", pose=pose(40))
        self.kin("as_built", jid="slider", kind="slider", parent="BASE", child="SLIDE", world_origin=pose(40))
        self.kin("edit_joint", jid="slider", limits={"distance": [0, 50]})
        for jid, key, endpoints in (("joint", "angle", (-30, 60)), ("slider", "distance", (0, 50))):
            for value in endpoints:
                self.kin("set_coordinates", jid=jid, coordinates={key: value})
                self.assertAlmostEqual(self.session.kinematics.joints[jid]["coordinates"][key], value)
            self.reject("set_coordinates", jid=jid, coordinates={key: endpoints[-1] + 1})
        self.reject("edit_joint", jid="joint", limits={"angle": [60, -30]})
        self.assertEqual(self.session.kinematics.joints["joint"]["limits"], {"angle": [-30, 60]})
        self.assertEqual(self.session.kinematics.joints["slider"]["limits"], {"distance": [0, 50]})

    def test_lock_suppress_edit_animate_valid_and_invalid_mutual_exclusion(self):
        self.joint()
        self.kin("lock_joint", jid="joint")
        self.assert_dof(0, [])
        self.reject("drive", jid="joint", coordinate="angle", start=0, end=45)
        self.kin("lock_joint", jid="joint", locked=False)
        self.kin("suppress_joint", jid="joint")
        self.assert_dof(6, ["Tx", "Ty", "Tz", "Rx", "Ry", "Rz"])
        before = self.session.kinematics.definition()
        self.kin("edit_joint", jid="joint", limits={"angle": [-30, 60]})
        expected = copy.deepcopy(before)
        expected["joints"]["joint"]["limits"] = {"angle": [-30, 60]}
        self.assertEqual(self.session.kinematics.definition(), expected)
        self.reject("lock_joint", jid="joint")
        self.reject("drive", jid="joint", coordinate="angle", start=0, end=45)
        self.kin("suppress_joint", jid="joint", suppressed=False)
        before = self.session.kinematics.snapshot()
        frames = self.kin("animate", jid="joint", coordinate="angle", start=0, end=45, steps=1, restore=True)["frames"]
        self.assertEqual([frame["joints"]["joint"]["coordinates"]["angle"] for frame in frames], [0, 45])
        self.assertEqual(self.session.kinematics.snapshot(), before)

    def test_contact_sets_valid_move_drive_and_invalid_unknown_component(self):
        self.kin("add_contact_set", pairs=[["BASE", "LINK"]])
        self.kin("move_component", cid="LINK", pose=pose(-30))
        self.assertAlmostEqual(self.session.kinematics.components["LINK"]["pose"][0][3], 10, delta=1e-6)
        distances = self.kin("contact_distances")["result"]
        self.assertLessEqual(distances["gap_mm"], 1e-6)
        self.assertLessEqual(distances["overlap_mm3"], 1e-9)
        self.reject("add_contact_set", pairs=[["BASE", "C99"]])
        self.request("/api/assembly", {"action": "clear"})
        self.kin("add_component", cid="BASE", grounded=True)
        self.kin("add_component", cid="LINK", pose=pose(15))
        self.kin("as_built", jid="slide", kind="slider", parent="BASE", child="LINK",
                 world_origin=kernel.frame((15, 0, 0), z=(-1, 0, 0)))
        self.kin("add_contact_set", pairs=[["BASE", "LINK"]])
        frames = self.kin("drive", jid="slide", coordinate="distance", start=0, end=40, steps=2)["frames"]
        self.assertAlmostEqual(frames[-1]["components"]["LINK"]["pose"][0][3], 10, delta=1e-6)
        self.assertLessEqual(self.kin("contact_distances")["result"]["overlap_mm3"], 1e-9)
        self.assertNotIn("forces", frames[-1])

    def all_features(self):
        self.kin("as_built", jid="first", kind="revolute", parent="BASE", child="LINK", world_origin=pose(20, 5, 5))
        self.kin("edit_joint", jid="first", limits={"angle": [-60, 60]})
        self.kin("add_component", cid="THIRD", pose=pose(40))
        self.kin("as_built", jid="second", kind="revolute", parent="BASE", child="THIRD", world_origin=pose(40))
        self.kin("add_motion_link", lid="link", source="first", target="second", ratio=-2, offset=5)
        self.kin("set_coordinates", jid="first", coordinates={"angle": 15})
        for cid, jid in (("LOCKED", "locked"), ("SUPPRESSED", "suppressed")):
            self.kin("add_component", cid=cid, pose=pose(60 if cid == "LOCKED" else 80))
            self.kin("as_built", jid=jid, kind="revolute", parent="BASE", child=cid, world_origin=pose())
            self.kin("set_coordinates", jid=jid, coordinates={"angle": 20})
        self.kin("lock_joint", jid="locked")
        self.kin("suppress_joint", jid="suppressed")
        self.kin("move_component", cid="SUPPRESSED", pose=pose(80, 2, 1))
        for cid, x in (("G1", 100), ("G2", 120), ("PLANE", 140), ("CONSTRAINED", 160)):
            self.kin("add_component", cid=cid, pose=pose(x))
        self.kin("rigid_group", gid="group", members=["G1", "G2"])
        self.kin("move_group", gid="group", translation=[0, 10, 0])
        self.kin("constrain_components", rid="partial", parent="BASE", child="PLANE", relations=[{
            "kind": "plane", "parent_frame": pose(), "child_frame": pose(), "distance": 0}])
        self.kin("constrain_components", rid="full", parent="BASE", child="CONSTRAINED", relations=self.planes(160))
        self.kin("add_contact_set", pairs=[["BASE", "G1"], ["G1", "G2"]])

    def test_v3_roundtrip_all_features_world_matrices_and_saved_bytes(self):
        self.all_features()
        before = self.session.kinematics.snapshot()
        saved = self.request("/api/document/save", {})
        self.assertEqual(saved["version"], 3)
        self.assertIn("kinematics", saved)
        saved_bytes = self.backup.read_bytes()
        self.assertEqual(json.loads(saved_bytes), saved)
        self.request("/api/assembly", {"action": "clear"})
        reopened = self.request("/api/document/open", {"document": saved})
        self.assertEqual(reopened["kinematics"]["joints"], before["joints"])
        self.assertEqual(reopened["kinematics"]["groups"], before["groups"])
        self.assertEqual(reopened["kinematics"]["links"], before["links"])
        self.assertEqual(reopened["kinematics"]["contacts"], before["contacts"])
        self.assertEqual(reopened["kinematics"]["constraints"], before["constraints"])
        for cid, part in before["components"].items():
            np.testing.assert_allclose(reopened["kinematics"]["components"][cid]["pose"], part["pose"], atol=1e-9, rtol=0)
        self.assertEqual(self.request("/api/document"), saved)
        self.assertEqual(self.backup.read_bytes(), saved_bytes)
        self.request("/api/document/import", saved)
        self.assertEqual(self.request("/api/document"), saved)
        self.request("/api/document/recover", {})
        self.assertEqual(self.request("/api/document"), saved)
        self.assertEqual(self.backup.read_bytes(), saved_bytes)

    def test_v1_v2_migrate_and_reject_new_state_in_old_versions(self):
        self.request("/api/assembly", {"action": "clear"})
        plain = self.request("/api/document")
        for version in (1, 2):
            old = dict(plain, version=version)
            if version == 1:
                old.pop("integrity")
            payload = self.request("/api/document/open", {"document": old})
            self.assertEqual(payload["document_status"]["source_version"], version)
            self.assertEqual(payload["document_status"]["state"], "migrated")
            self.assertIsNone(payload["kinematics"])
            migrated = self.request("/api/document")
            self.assertEqual(migrated["version"], 3)
            self.assertEqual(migrated["integrity"]["digest"], plain["integrity"]["digest"])
        self.kin("add_component", cid="BASE", grounded=True)
        invalid = self.request("/api/document")
        invalid["version"] = 2
        self.reject_request("/api/document/open", {"document": invalid})

    def test_native_multibody_capture_is_retained_across_model_edits(self):
        self.session.apply("box", {"length": 4, "width": 3, "height": 2, "new_body": True})
        second_body = self.session.dag.active_body_id
        first_body = next(bid for bid in self.session.dag.bodies if bid != second_body)
        self.kin("add_component", cid="FIRST", body_id=first_body)
        self.kin("add_component", cid="SECOND", body_id=second_body)
        snapshots = self.session.kinematics.snapshot()["geometry"]
        self.assertAlmostEqual(snapshots["FIRST"]["volume"], 1000)
        self.assertAlmostEqual(snapshots["SECOND"]["volume"], 24)
        self.assertTrue(all(body.backend == "occt" for body in self.session.kinematics.bodies.values()))
        self.session.edit(second_body, {"length": 6})
        self.assertEqual(self.session.kinematics.snapshot()["geometry"], snapshots)
        saved = self.request("/api/document/save", {})
        self.request("/api/document/open", {"document": saved})
        self.assertEqual(self.session.kinematics.snapshot()["geometry"], snapshots)

    def test_invalid_imports_rebuild_candidates_and_cover_integrity(self):
        self.all_features()
        document = self.request("/api/document")
        tampered = copy.deepcopy(document)
        tampered["kinematics"]["assembly"]["joints"]["first"]["limits"]["angle"] = [-30, 90]
        self.reject_request("/api/document/import", tampered)
        mutations = (
            lambda state: state["joints"]["first"].update(parent_origin="DELETED"),
            lambda state: state["components"]["LINK"].update(pose=pose(999)),
            lambda state: state["joints"]["first"].update(limits={"angle": [60, -60]}),
            lambda state: state["joints"]["first"].update(locked=True, suppressed=True),
            lambda state: state["groups"]["group"].update(members=["G1", "DELETED"]),
            lambda state: state["links"]["link"].update(target="DELETED"),
            lambda state: state["links"]["link"].update(ratio=123),
            lambda state: state["constraints"]["full"].update(rank=3),
            lambda state: state["constraints"]["partial"]["relations"][0].update(distance=99),
            lambda state: state["constraints"].update(duplicate=copy.deepcopy(state["constraints"]["partial"])),
            lambda state: state["contacts"].append(["BASE", "C99"]),
            lambda state: state["origins"]["base_origin"]["frame"][0].__setitem__(0, 0),
            lambda state: state.update(unknown=True),
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                invalid = copy.deepcopy(document)
                mutation(invalid["kinematics"]["assembly"])
                invalid["integrity"]["digest"] = viewer._document_content_digest(invalid)
                self.reject_request("/api/document/open", {"document": invalid})
        missing_source = copy.deepcopy(document)
        missing_source["kinematics"]["sources"].pop()
        missing_source["integrity"]["digest"] = viewer._document_content_digest(missing_source)
        self.reject_request("/api/document/import", missing_source)

    def test_empty_kinematics_v3_roundtrip_and_invalid_capture_is_atomic(self):
        self.kin("delete_component", cid="LINK")
        self.kin("delete_component", cid="BASE")
        self.assertEqual(self.request("/api/session")["kinematics"]["components"], {})
        saved = self.request("/api/document/save", {})
        self.request("/api/document/open", {"document": saved})
        self.assertEqual(self.request("/api/document"), saved)
        self.assertEqual(self.request("/api/session")["kinematics"]["dof"]["total"], 0)
        self.reject("add_component", cid="BAD", body_id="missing")

    def test_all_seven_joint_types_roundtrip_at_nonzero_coordinates(self):
        for kind, coordinates in (
            ("rigid", {}), ("revolute", {"angle": 25}), ("slider", {"distance": 7}),
            ("cylindrical", {"angle": 25, "slide": 7}),
            ("pin-slot", {"angle": 25, "slide": 7}),
            ("planar", {"slide_x": 2, "slide_y": 3, "angle": 25}),
            ("ball", {"rx": 10, "ry": 20, "rz": 30}),
        ):
            with self.subTest(kind=kind):
                self.request("/api/assembly", {"action": "clear"})
                self.kin("add_component", cid="BASE", grounded=True)
                self.kin("add_component", cid="LINK", pose=pose(15, 2, 1))
                self.kin("as_built", jid="joint", kind=kind, parent="BASE", child="LINK",
                         world_origin=kernel.frame((20, 5, 5), z=(0, 3, 4)))
                if coordinates:
                    self.kin("set_coordinates", jid="joint", coordinates=coordinates)
                before = self.session.kinematics.components["LINK"]["pose"]
                saved = self.request("/api/document/save", {})
                self.request("/api/document/open", {"document": saved})
                self.assertEqual(self.request("/api/document"), saved)
                np.testing.assert_allclose(self.session.kinematics.components["LINK"]["pose"], before, atol=1e-9, rtol=0)

    def test_candidate_native_usd_and_payload_errors_leave_document_unchanged(self):
        self.joint()
        original = kernel.Assembly._author_usd

        def fail_after_update(assembly):
            joint = assembly.joints.get("joint")
            if joint is not None and joint["coordinates"]["angle"] == 10:
                raise RuntimeError("injected USD author failure")
            return original(assembly)

        with patch.object(kernel.Assembly, "_author_usd", fail_after_update):
            self.reject("set_coordinates", jid="joint", coordinates={"angle": 10})
        original_snapshot = kernel.Assembly.snapshot

        def fail_snapshot(assembly):
            joint = assembly.joints.get("joint")
            if joint is not None and joint["coordinates"]["angle"] == 10:
                raise RuntimeError("injected payload failure")
            return original_snapshot(assembly)

        with patch.object(kernel.Assembly, "snapshot", fail_snapshot):
            self.reject("set_coordinates", jid="joint", coordinates={"angle": 10})
            invalid = self.request("/api/document")
            invalid["kinematics"]["assembly"]["joints"]["joint"]["coordinates"]["angle"] = 10
            rotation = kernel.pin.rpy.rpyToMatrix(np.array([0, 0, math.radians(10)]))
            invalid["kinematics"]["assembly"]["components"]["LINK"]["pose"] = kernel.pin.SE3(rotation, np.zeros(3)).homogeneous.tolist()
            invalid["integrity"]["digest"] = viewer._document_content_digest(invalid)
            self.reject_request("/api/document/open", {"document": invalid})
        self.request("/api/assembly", {"action": "clear"})
        self.kin("add_component", cid="BASE", grounded=True)
        self.kin("add_component", cid="LINK", pose=pose(15))
        self.kin("add_contact_set", pairs=[["BASE", "LINK"]])
        self.request("/api/document/save", {})
        saved_sha = hashlib.sha256(self.backup.read_bytes()).hexdigest()
        before = self.session.document_signature()
        dag, assembly = self.session.dag, self.session.kinematics
        model, stage = assembly.model, assembly.stage
        original_transform = kernel.legacy._safe.transform_native_solid

        def fail_at_target(body, transform):
            if np.allclose(np.asarray(transform)[:3, 3], [10, 0, 0]):
                raise RuntimeError("injected native failure")
            return original_transform(body, transform)

        with patch.object(kernel.legacy._safe, "transform_native_solid", fail_at_target):
            response = self.request("/api/assembly", {
                "action": "kin_move_component", "cid": "LINK", "pose": pose(10),
            }, status=400)
        self.assertFalse(response["ok"])
        self.assertEqual(self.session.document_signature(), before)
        self.assertEqual(before["backup_bytes_sha256"], saved_sha)
        self.assertEqual(hashlib.sha256(self.backup.read_bytes()).hexdigest(), saved_sha)
        self.assertIs(self.session.dag, dag)
        self.assertIs(self.session.kinematics, assembly)
        self.assertIs(assembly.model, model)
        self.assertIs(assembly.stage, stage)

    def test_empty_unknown_inputs_and_free_flyer_grounding(self):
        self.assertEqual(self.request("/api/session")["kinematics"]["dof"]["total"], 6)
        self.assert_dof(6, ["Tx", "Ty", "Tz", "Rx", "Ry", "Rz"])
        self.kin("ground", cid="LINK")
        self.assertEqual(self.request("/api/session")["kinematics"]["dof"]["total"], 0)
        self.assert_dof(0, [])
        self.kin("unground", cid="LINK")
        self.kin("move_component", cid="LINK", pose=pose(20, 5, 5))
        for action, arguments in (
            ("unknown", {}), ("add_component", {"cid": "BASE"}),
            ("add_component", {"cid": "BAD", "body_id": "missing"}),
            ("add_origin", {"oid": "bad", "cid": "C99"}),
            ("add_contact_set", {"pairs": []}), ("set_coordinates", {"jid": "missing", "coordinates": {}}),
            ("rigid_group", {"gid": "bad", "members": []}),
            ("measure_dof", {"parent": "BASE", "child": "BASE"}),
            ("measure_dof", {"parent": "BASE", "child": "LINK", "angle": 0}),
            ("ground", {"cid": "LINK", "grounded": "yes"}),
        ):
            with self.subTest(action=action, arguments=arguments):
                self.reject(action, **arguments)

    def selected_interference_fixture(self):
        for cid, name, x in (("A", "Stock A", 0), ("B", "Stock B", 5), ("C", "Unselected", -5)):
            self.request("/api/session/apply", {"op": "box", "args": {
                "origin": [0, 0, 0], "length": 10, "width": 10, "height": 10,
            }})
            placement = ({"parent": "A", "kind": "fixed", "origin": [x, 0, 0]}
                         if cid != "A" else {"assembly_name": "FX-F7-INSPECTION"})
            self.request("/api/assembly", {"action": "capture_component", "id": cid,
                                           "name": name, **placement})
        self.request("/api/document/save", {})

    def interference_readback(self):
        safe = self.session.dag.safe
        return (
            self.session.document_signature(),
            self.session.assembly.snapshot(),
            {cid: safe.freeze_solid(body) for cid, body in self.session.component_bodies.items()},
            self.backup.read_bytes(),
        )

    def test_selected_component_interference_reports_canonical_world_region(self):
        self.selected_interference_fixture()
        before = self.interference_readback()
        parts = self.session.assembly.parts
        for cid, x in (("A", 0), ("B", 5)):
            body = self.session.component_bodies[cid]
            self.assertEqual(body.bounding_box(), ((0, 0, 0), (10, 10, 10)))
            np.testing.assert_array_equal(parts[cid].xform.homogeneous, pose(x))

        action = {"action": "check_static_interference"}
        result = self.request("/api/assembly", {**action, "component_ids": ["B", "A"]})
        self.assertEqual(result["status"], "interference_at_current_pose")
        self.assertEqual(result["pair_count"], 1)
        self.assertEqual(result["overlapping_pair_count"], 1)
        pair, = result["pairs"]
        self.assertEqual(pair["part_ids"], ["A", "B"])
        self.assertEqual(pair["part_names"], ["Stock A", "Stock B"])
        # Closed-form intersection of the two placed 10 mm stock intervals.
        self.assertAlmostEqual(pair["volume_mm3"], (10 - 5) * 10 * 10, places=7)
        np.testing.assert_allclose(pair["common_bounds_mm"]["min"], [5, 0, 0], rtol=0, atol=1e-9)
        np.testing.assert_allclose(pair["common_bounds_mm"]["max"], [10, 10, 10], rtol=0, atol=1e-9)

        singleton = self.request("/api/assembly", {**action, "component_ids": ["A"]})
        self.assertEqual((singleton["status"], singleton["pair_count"]), ("no_pairs", 0))
        self.assertEqual(singleton["pairs"], [])
        default = self.request("/api/assembly", action)
        self.assertEqual(default["pair_count"], 3)
        self.assertEqual([item["part_ids"] for item in default["pairs"]], [["A", "B"], ["A", "C"]])
        self.assertTrue(all(set(item) == {"part_ids", "part_names", "volume_mm3"}
                            for item in default["pairs"]))
        self.assertEqual(self.interference_readback(), before)

    def test_explicit_empty_and_invalid_component_selection_preserve_native_state(self):
        self.selected_interference_fixture()
        before = self.interference_readback()
        self.assertEqual(before[0]["backup_bytes_sha256"], hashlib.sha256(before[3]).hexdigest())
        for ids in ([], None, "A", [False], ["A", "A"], ["A", "missing"]):
            with self.subTest(ids=ids), patch.object(
                self.session.dag.safe, "transform_native_solid",
                side_effect=AssertionError("invalid selection reached native overlap evaluation"),
            ) as transform:
                result = self.request("/api/assembly", {"action": "check_static_interference",
                                                       "component_ids": ids}, status=400)
                self.assertFalse(result["ok"])
                self.assertEqual(result["status"], "invalid_selection")
                self.assertEqual(result["pairs"], [])
                transform.assert_not_called()
                self.assertEqual(self.interference_readback(), before)

    def test_legacy_demo_capture_drive_interference_and_coexistence(self):
        before = self.session.kinematics.definition()
        self.request("/api/assembly", {"action": "revolute"})
        joint = self.session.assembly.order[0]
        self.request("/api/assembly", {"action": "drive", "joint": joint, "start": 0, "end": 30, "steps": 2})
        self.assertEqual(self.session.kinematics.definition(), before)
        self.assertTrue(self.request("/api/assembly", {"action": "check_static_interference"})["ok"])
        self.assertTrue(self.request("/api/assembly", {"action": "check_interference", "joint": joint})["ok"])
        saved = self.request("/api/document/save", {})
        self.request("/api/document/open", {"document": saved})
        self.assertEqual(self.request("/api/document"), saved)
        self.assertEqual(self.session.kinematics.definition(), before)
        self.request("/api/assembly", {"action": "clear"})
        self.request("/api/assembly", {"action": "capture_component", "id": "root", "name": "Root"})
        self.request("/api/assembly", {"action": "capture_component", "id": "child", "name": "Child",
                                      "parent": "root", "joint_id": "hinge", "kind": "revolute"})
        self.request("/api/assembly", {"action": "drive", "joint": "hinge", "start": 0, "end": 15, "steps": 2})
        self.assertAlmostEqual(self.session.assembly.joints["hinge"].target, 15)
        self.assertIsNone(self.session.kinematics)

    def test_owner_and_typed_actions_share_one_scoped_authority(self):
        self.kin("as_built", jid="joint", kind="revolute", parent="BASE", child="LINK",
                 world_origin=viewer._kinematics.frame((7, 0, 0)))
        self.session.capture_component({"id": "BASE", "name": "Owner base"})
        self.session.capture_component({"id": "LINK", "name": "Owner link", "parent": "BASE",
                                        "joint_id": "joint", "kind": "revolute", "upper": 60})
        authority = self.session.assembly_authority
        owner_alias = authority._scopes["owner"]["aliases"]["joints"]["joint"]
        typed_alias = authority._scopes["kinematics"]["aliases"]["joints"]["joint"]
        self.assertNotEqual(owner_alias, typed_alias)
        self.assertIs(self.session.assembly.engine.canonical_engine, authority.engine)
        self.assertIs(self.session.kinematics.canonical_engine, authority.engine)

        self.session.assembly_action("set_q", {"joint": "joint", "value": 20})
        self.kin("set_coordinates", jid="joint", coordinates={"angle": 35})
        self.assertEqual(authority.engine.joints[owner_alias]["coordinates"]["angle"], 20)
        self.assertEqual(authority.engine.joints[typed_alias]["coordinates"]["angle"], 35)
        self.assertEqual(self.session.assembly.joints["joint"].target, 20)
        authority.engine.set_coordinates(typed_alias, angle=45)
        self.assertEqual(self.session.kinematics.snapshot()["joints"]["joint"]["coordinates"]["angle"], 45)
        authority.engine.set_coordinates(owner_alias, angle=30)
        self.assertEqual(self.session.assembly.joints["joint"].target, 30)

        typed_before = self.session.kinematics.snapshot()
        owner_before = self.session.assembly.snapshot()
        owner_stage_text = self.session.assembly.stage.GetRootLayer().ExportToString()
        canonical = authority.engine
        model, data, stage = canonical.model, canonical.data, canonical.stage
        canonical_usd = stage.GetRootLayer().ExportToString()
        with self.assertRaises(viewer.JointError):
            self.session.assembly_action("set_q", {"joint": "missing", "value": 61})
        self.assertEqual(self.session.assembly.snapshot(), owner_before)
        self.assertEqual(self.session.kinematics.snapshot(), typed_before)
        self.assertIs(canonical.model, model)
        self.assertIs(canonical.data, data)
        self.assertIs(canonical.stage, stage)
        self.assertEqual(canonical.stage.GetRootLayer().ExportToString(), canonical_usd)
        self.assertEqual(self.session.assembly.stage.GetRootLayer().ExportToString(), owner_stage_text)

    def test_dual_namespace_lifecycle_roundtrip_preserves_authority_and_metadata(self):
        self.kin("as_built", jid="joint", kind="planar", parent="BASE", child="LINK",
                 world_origin=kernel.frame((7, 0, 0)))
        self.kin("set_coordinates", jid="joint", coordinates={
            "angle": 15, "slide_x": 4, "slide_y": 2,
        })
        self.kin("add_component", cid="FREE", pose=pose(45))
        self.session.capture_component({"id": "BASE", "name": "Owner base"})
        self.session.capture_component({"id": "LINK", "name": "Owner link", "parent": "BASE",
                                        "joint_id": "joint", "kind": "planar"})
        self.session.assembly_action("set_q", {
            "joint": "joint", "value": 15, "slide": 4, "slide_y": 2,
        })
        authority = self.session.assembly_authority
        engine = authority.engine
        owner_definition = self.session.assembly.definition()
        typed_definition = self.session.kinematics.definition()
        typed_metadata = copy.deepcopy(self.session.kinematic_components)
        dof = self.session.kinematics.dof_summary()
        self.assertEqual(dof["joints"]["joint"], 3)
        self.assertEqual(dof["total"], 9)
        self.assertIn("FREE", typed_definition["components"])

        saved = self.request("/api/document/save", {})
        self.request("/api/document/open", {"document": saved})
        self.assertIs(self.session.assembly_authority, authority)
        self.assertIs(authority.engine, engine)
        self.assertEqual(self.session.assembly.definition(), owner_definition)
        self.assertEqual(self.session.kinematics.definition(), typed_definition)
        self.assertEqual(self.session.kinematic_components, typed_metadata)

        moved = self.session.apply("translate", {"offset": [1, 0, 0]})
        self.assertTrue(moved["ok"], moved.get("error"))
        self.session.undo()
        self.assertEqual(self.session.assembly.definition(), owner_definition)
        self.assertEqual(self.session.kinematics.definition(), typed_definition)
        self.session.redo()
        self.assertEqual(self.session.assembly.definition(), owner_definition)
        self.assertEqual(self.session.kinematics.definition(), typed_definition)

        self.kin("set_coordinates", jid="joint", coordinates={"angle": 25})
        self.session.recover_document()
        self.assertIs(self.session.assembly_authority, authority)
        self.assertIs(authority.engine, engine)
        self.assertEqual(self.session.assembly.definition(), owner_definition)
        self.assertEqual(self.session.kinematics.definition(), typed_definition)
        self.assertEqual(self.session.kinematic_components, typed_metadata)

        absent = copy.deepcopy(saved)
        absent.pop("kinematics")
        absent, _ = viewer._encode_document(absent)
        self.session.load_document(absent)
        self.assertIsNone(self.session.kinematics)
        self.assertNotIn("kinematics", authority._scopes)
        self.assertIs(authority.engine, engine)
        null_value = copy.deepcopy(saved)
        null_value["kinematics"] = None
        null_value, _ = viewer._encode_document(null_value)
        with self.assertRaises(viewer.DocumentError):
            self.session.load_document(null_value)
        self.assertIsNone(self.session.kinematics)
        self.assertIs(authority.engine, engine)
        self.session.recover_document()
        self.assertEqual(self.session.kinematics.definition(), typed_definition)
        self.assertIs(authority.engine, engine)

    def test_async_geometry_rejection_restores_dual_namespace_authority_and_backup(self):
        self.kin("as_built", jid="joint", kind="planar", parent="BASE", child="LINK",
                 world_origin=kernel.frame((7, 0, 0)))
        self.kin("set_coordinates", jid="joint", coordinates={
            "angle": 15, "slide_x": 4, "slide_y": 2,
        })
        self.kin("add_component", cid="FREE", pose=pose(45))
        self.session.capture_component({"id": "BASE", "name": "Owner base"})
        self.session.capture_component({"id": "LINK", "name": "Owner link", "parent": "BASE",
                                        "joint_id": "joint", "kind": "planar"})
        self.session.assembly_action("set_q", {
            "joint": "joint", "value": 15, "slide": 4, "slide_y": 2,
        })
        baseline_document = self.session.save_document()
        self.session.save_document_to_backup()
        baseline_backup = self.backup.read_bytes()

        self.kin("set_coordinates", jid="joint", coordinates={
            "angle": 35, "slide_x": 7, "slide_y": 5,
        })
        self.kin("move_component", cid="FREE", pose=pose(90))
        self.session.assembly_action("set_q", {
            "joint": "joint", "value": 40, "slide": 8, "slide_y": 6,
        })
        candidate_document = self.session.save_document()
        self.session.load_document(baseline_document)

        authority = self.session.assembly_authority
        engine = authority.engine
        owner_view, typed_view = self.session.assembly, self.session.kinematics
        dag = self.session.dag
        model, data, stage = engine.model, engine.data, engine.stage
        owner_definition = owner_view.definition()
        typed_definition = typed_view.definition()
        owner_snapshot = owner_view.snapshot()
        typed_snapshot = typed_view.snapshot()
        usd = stage.GetRootLayer().ExportToString()

        class DeferredVerification:
            def __init__(self):
                self.started = threading.Event()
                self.release = threading.Event()

            def result(self):
                self.started.set()
                if not self.release.wait(5):
                    return {"ok": False, "error": "verification test timed out"}
                return {"ok": False, "error": "controlled asynchronous rejection"}

        future = DeferredVerification()
        original_fresh_dag = viewer._fresh_dag
        fresh_dag_calls = 0

        def mark_embedded(definitions, body_id=None, *, replay_artifact=None):
            nonlocal fresh_dag_calls
            candidate = original_fresh_dag(definitions, body_id, replay_artifact=replay_artifact)
            fresh_dag_calls += 1
            if fresh_dag_calls == 1:
                candidate._restored_from_embed = True
            return candidate

        try:
            with patch.object(viewer, "_fresh_dag", side_effect=mark_embedded), patch.object(
                viewer._geometry_verification, "submit", return_value=future
            ):
                self.session.load_document(candidate_document)
                self.assertTrue(future.started.wait(5), "asynchronous verifier did not start")
                self.assertEqual(self.session.geometry_verification_status()["status"], "unverified")
        finally:
            future.release.set()

        status = self.session.wait_for_geometry_verification(timeout=5)
        self.assertEqual(status["status"], "rejected")
        self.assertIn("controlled asynchronous rejection", status["error"])
        self.assertIs(self.session.assembly_authority, authority)
        self.assertIs(authority.engine, engine)
        self.assertIs(self.session.assembly, owner_view)
        self.assertIs(self.session.kinematics, typed_view)
        self.assertIs(self.session.dag, dag)
        self.assertEqual(owner_view.definition(), owner_definition)
        self.assertEqual(typed_view.definition(), typed_definition)
        self.assertEqual(owner_view.snapshot(), owner_snapshot)
        self.assertEqual(typed_view.snapshot(), typed_snapshot)
        self.assertIs(engine.model, model)
        self.assertIs(engine.data, data)
        self.assertIs(engine.stage, stage)
        self.assertEqual(stage.GetRootLayer().ExportToString(), usd)
        self.assertEqual(self.backup.read_bytes(), baseline_backup)

    def test_owner_scope_removal_and_late_modeling_failure_preserve_typed_scope(self):
        self.kin("as_built", jid="joint", kind="revolute", parent="BASE", child="LINK",
                 world_origin=kernel.frame((7, 0, 0)))
        self.session.capture_component({"id": "BASE", "name": "Owner base"})
        self.session.capture_component({"id": "LINK", "name": "Owner link", "parent": "BASE",
                                        "joint_id": "joint", "kind": "revolute"})
        authority = self.session.assembly_authority
        engine = authority.engine
        typed_definition = self.session.kinematics.definition()
        typed_snapshot = self.session.kinematics.snapshot()
        owner_snapshot = self.session.assembly.snapshot()
        model, data, stage = engine.model, engine.data, engine.stage
        usd = stage.GetRootLayer().ExportToString()
        with patch.object(self.session.dag, "rebuild", side_effect=RuntimeError("late rebuild failure")):
            with self.assertRaisesRegex(RuntimeError, "late rebuild failure"):
                self.session.replay()
        self.assertIs(self.session.assembly_authority, authority)
        self.assertIs(authority.engine, engine)
        self.assertEqual(self.session.assembly.snapshot(), owner_snapshot)
        self.assertEqual(self.session.kinematics.snapshot(), typed_snapshot)
        self.assertIs(engine.model, model)
        self.assertIs(engine.data, data)
        self.assertIs(engine.stage, stage)
        self.assertEqual(stage.GetRootLayer().ExportToString(), usd)

        self.session.components = {"managed": {"history": [{
            "id": "managed", "op": "native_extrude", "params": {"output_mode": "new_component"},
        }]}}
        self.session.component_bodies = {"managed": self.session.dag.body}
        self.session._sync_native_components()
        self.assertIsNone(self.session.assembly)
        self.assertNotIn("owner", authority._scopes)
        self.assertIn("kinematics", authority._scopes)
        self.assertEqual(self.session.kinematics.definition(), typed_definition)
        self.session.clear_assembly()
        self.assertIs(self.session.assembly_authority, authority)
        self.assertIs(authority.engine, engine)
        self.assertEqual(authority._scopes, {})

    def test_late_owner_payload_failures_restore_both_scopes_and_backup(self):
        self.kin("as_built", jid="joint", kind="revolute", parent="BASE", child="LINK",
                 world_origin=kernel.frame((7, 0, 0)))
        self.session.capture_component({"id": "BASE", "name": "Owner base"})
        self.session.capture_component({"id": "LINK", "name": "Owner link", "parent": "BASE",
                                        "joint_id": "joint", "kind": "revolute"})
        self.session.assembly_action("set_q", {"joint": "joint", "value": 15})
        self.session.save_document_to_backup()

        authority = self.session.assembly_authority
        engine = authority.engine
        owner_view, typed_view = self.session.assembly, self.session.kinematics
        owner_definition = owner_view.definition()
        typed_definition = typed_view.definition()
        owner_snapshot = owner_view.snapshot()
        typed_snapshot = typed_view.snapshot()
        model, data, stage = engine.model, engine.data, engine.stage
        usd = stage.GetRootLayer().ExportToString()
        backup = self.backup.read_bytes()

        def assert_preserved():
            self.assertIs(self.session.assembly_authority, authority)
            self.assertIs(authority.engine, engine)
            self.assertIs(self.session.assembly, owner_view)
            self.assertIs(self.session.kinematics, typed_view)
            self.assertEqual(owner_view.definition(), owner_definition)
            self.assertEqual(typed_view.definition(), typed_definition)
            self.assertEqual(owner_view.snapshot(), owner_snapshot)
            self.assertEqual(typed_view.snapshot(), typed_snapshot)
            self.assertIs(engine.model, model)
            self.assertIs(engine.data, data)
            self.assertIs(engine.stage, stage)
            self.assertEqual(stage.GetRootLayer().ExportToString(), usd)
            self.assertEqual(self.backup.read_bytes(), backup)

        late_failures = (
            lambda: self.session.capture_component({
                "id": "EXTRA", "name": "Extra", "parent": "BASE",
                "joint_id": "extra_joint", "kind": "fixed",
            }),
            lambda: self.session.assembly_action("revolute", {}),
            lambda: self.session.assembly_action("clear", {}),
            lambda: self.session.assembly_action("set_q", {"joint": "joint", "value": 25}),
        )
        for operation in late_failures:
            with self.subTest(operation=operation), patch.object(
                self.session, "payload", side_effect=RuntimeError("late payload rejection")
            ):
                with self.assertRaisesRegex(RuntimeError, "late payload rejection"):
                    operation()
            assert_preserved()

    def test_f7_fixture_replaces_only_kinematics_and_is_transactional(self):
        self.request("/api/assembly", {"action": "revolute"})
        legacy = self.session.assembly.definition()
        modeled = copy.deepcopy(self.session.dag.to_list())
        selection = copy.deepcopy(self.session.dag.selection)
        self.kin("move_component", cid="LINK", pose=pose(99))
        self.request("/api/document/save", {})
        saved_bytes = self.backup.read_bytes()
        fixture = self.kin("fixture")["kinematics"]
        self.assertEqual(fixture["name"], "FX-F7-JOINTS")
        self.assertEqual(fixture["components"]["BASE"], {"pose": pose(), "grounded": True})
        self.assertEqual(fixture["components"]["LINK"], {"pose": pose(15), "grounded": False})
        vertices = np.array(fixture["geometry"]["BASE"]["positions"]).reshape(-1, 3)
        np.testing.assert_allclose(vertices.min(axis=0), [0, 0, 0], atol=1e-9)
        np.testing.assert_allclose(vertices.max(axis=0), [10, 10, 10], atol=1e-9)
        self.assertAlmostEqual(fixture["geometry"]["BASE"]["volume"], 1000, places=6)
        self.assertEqual(set(fixture["origins"]), {"base_origin", "link_origin"})
        self.assertEqual(self.session.assembly.definition(), legacy)
        self.assertEqual(self.session.dag.to_list(), modeled)
        self.assertEqual(self.session.dag.selection, selection)
        self.assertEqual(self.backup.read_bytes(), saved_bytes)
        self.reject("fixture", unexpected=True)
        original = kernel.Assembly.add_origin

        def fail_child(assembly, oid, *args, **kwargs):
            if oid == "link_origin":
                raise RuntimeError("injected fixture origin failure")
            return original(assembly, oid, *args, **kwargs)

        with patch.object(kernel.Assembly, "add_origin", fail_child):
            self.reject("fixture")
        saved = self.request("/api/document/save", {})
        self.request("/api/document/open", {"document": saved})
        self.assertEqual(self.request("/api/document"), saved)


    def test_owner_planar_drive_preserves_slide_coordinates_and_axis(self):
        from pxr import Usd, UsdPhysics

        joints = viewer._joints
        assembly = joints.demo_planar()
        assembly.drive("plane", 0.0, 45.0, steps=1, slide=2.0, slide_y=1.0)
        joint = assembly.joints["plane"]
        self.assertEqual((joint.target, joint.slide_target, joint.slide_y_target), (45.0, 2.0, 1.0))
        root2 = math.sqrt(0.5)
        pose = assembly.parts["plate"].xform
        np.testing.assert_allclose(pose.translation, [12.0, 6.0, 2.0], atol=1e-7)
        np.testing.assert_allclose(pose.rotation[:2, :2], [[root2, -root2], [root2, root2]], atol=1e-7)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "planar.usda"
            result = assembly.export_usd(path)
            stage = Usd.Stage.Open(str(path))
            prim = stage.GetPrimAtPath("/World/joints/plane")
            self.assertEqual(result["bytes"], len(path.read_bytes()))
            for name, target in (("rotZ", 45.0), ("transX", 2.0), ("transY", 1.0)):
                self.assertAlmostEqual(UsdPhysics.DriveAPI(prim, name).GetTargetPositionAttr().Get(), target)

        axis_assembly = joints.demo_planar()
        axis_assembly.drive("plane", 0.0, 2.0, steps=1, axis="slide", slide_y=1.0)
        axis_joint = axis_assembly.joints["plane"]
        self.assertEqual((axis_joint.target, axis_joint.slide_target, axis_joint.slide_y_target), (0.0, 2.0, 1.0))

    def test_owner_linked_joint_failures_restore_usd_and_all_coordinates(self):
        joints = viewer._joints
        assembly = joints.Assembly("linked-rollback")
        body = joints._safe.box((0.0, 0.0, 0.0), 2.0, 2.0, 2.0)
        for pid in ("root", "middle", "tip", "end"):
            assembly.add_part(pid, body=body)
        for jid, parent, child in (("j1", "root", "middle"), ("j2", "middle", "tip"), ("j3", "tip", "end")):
            assembly.add_joint(jid, "revolute", parent, child)
        assembly.build()
        assembly.add_motion_link("j1", "j2", 1.0)
        assembly.add_motion_link("j2", "j3", 2.0)
        assembly.set_q("j1", 10.0)
        assembly.last_drive_stopped = {"joint": "j1", "at": 10.0}

        def state():
            return (
                assembly.q.copy(),
                {jid: (copy.deepcopy(j.target), j.slide_target, j.slide_y_target) for jid, j in assembly.joints.items()},
                {pid: joints.se3_to_list(part.xform) for pid, part in assembly.parts.items()},
                copy.deepcopy(assembly.last_drive_stopped),
                assembly.usda(),
            )

        def assert_state(before):
            np.testing.assert_array_equal(assembly.q, before[0])
            self.assertEqual({jid: (j.target, j.slide_target, j.slide_y_target) for jid, j in assembly.joints.items()}, before[1])
            self.assertEqual({pid: joints.se3_to_list(part.xform) for pid, part in assembly.parts.items()}, before[2])
            self.assertEqual(assembly.last_drive_stopped, before[3])
            self.assertEqual(assembly.usda(), before[4])

        original_replace = assembly._replace_engine_candidate

        def fail_tip(candidate):
            original_replace(candidate)
            if candidate.joints["j3"]["coordinates"]["angle"] > 0:
                raise joints.JointError("injected linked drive failure")

        for operation in (lambda: assembly.set_q("j1", 20.0), lambda: assembly.drive("j1", 0.0, 30.0, steps=1)):
            before = state()
            with patch.object(assembly, "_replace_engine_candidate", side_effect=fail_tip):
                with self.assertRaises(joints.JointError):
                    operation()
            assert_state(before)

        before = state()
        with self.assertRaises(joints.JointError):
            assembly.drive_sequence([
                {"joint": "j1", "start": 0.0, "end": 20.0, "steps": 1},
                {"joint": "j2", "start": 0.0, "end": 10.0, "steps": 1, "axis": "slide"},
            ])
        assert_state(before)

    def test_owner_usd_export_failures_preserve_destination_and_assembly(self):
        joints = viewer._joints
        assembly = joints.demo_revolute()
        before_definition, before_snapshot = assembly.definition(), assembly.snapshot()
        before_stage = assembly.stage
        before_engine_stage = assembly.engine.stage
        before_engine_usd = before_engine_stage.GetRootLayer().ExportToString()
        before_stage_usd = before_stage.GetRootLayer().ExportToString()
        before_usd = assembly.usda()
        before_prim = next(
            prim for prim in before_stage.Traverse()
            if prim.GetTypeName() == "PhysicsRevoluteJoint"
        )
        before_prim_drive = float(joints.UsdPhysics.DriveAPI(
            before_prim, "angular"
        ).GetTargetPositionAttr().Get())

        def assert_held_prim():
            self.assertTrue(before_prim)
            self.assertAlmostEqual(
                float(joints.UsdPhysics.DriveAPI(
                    before_prim, "angular"
                ).GetTargetPositionAttr().Get()),
                before_prim_drive,
            )

        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "existing.usda"
            original = b"existing USD destination"
            destination.write_bytes(original)
            with patch.object(joints, "_validate_exported_usd", side_effect=joints.JointError("injected validation failure")):
                with self.assertRaises(joints.JointError):
                    assembly.export_usd(destination)
            self.assertEqual(destination.read_bytes(), original)
            self.assertEqual(assembly.definition(), before_definition)
            self.assertEqual(assembly.snapshot(), before_snapshot)
            self.assertIs(assembly.engine.stage, before_engine_stage)
            self.assertEqual(
                assembly.engine.stage.GetRootLayer().ExportToString(), before_engine_usd
            )
            self.assertIs(assembly.stage, before_stage)
            self.assertEqual(
                assembly.stage.GetRootLayer().ExportToString(), before_stage_usd
            )
            self.assertEqual(assembly.usda(), before_usd)
            assert_held_prim()
            with patch.object(joints.os, "replace", side_effect=OSError("injected write failure")):
                with self.assertRaises(OSError):
                    assembly.export_usd(destination)
            self.assertEqual(destination.read_bytes(), original)
            self.assertEqual(assembly.definition(), before_definition)
            self.assertEqual(assembly.snapshot(), before_snapshot)
            self.assertIs(assembly.engine.stage, before_engine_stage)
            self.assertEqual(
                assembly.engine.stage.GetRootLayer().ExportToString(), before_engine_usd
            )
            self.assertIs(assembly.stage, before_stage)
            self.assertEqual(
                assembly.stage.GetRootLayer().ExportToString(), before_stage_usd
            )
            self.assertEqual(assembly.usda(), before_usd)
            assert_held_prim()


if __name__ == "__main__":
    unittest.main(verbosity=2)
