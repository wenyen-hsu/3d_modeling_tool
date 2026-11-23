from __future__ import annotations

import copy
import base64
import errno
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np
import ezdxf
import trimesh
from pxr import Usd, UsdGeom
from xml.etree import ElementTree as ET
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepGProp import BRepGProp
from OCP.Bnd import Bnd_Box
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase1"))
import viewer
from test_open_formats import (
    APPLICATION_FIXTURES, AUTODESK_FBX, RHINO_NATIVE, RHINO_NATIVE_BOUNDS,
    source_bytes as open_format_source,
)

kernel = viewer._kinematics


def pose(x=0, y=0, z=0):
    result = np.eye(4)
    result[:3, 3] = [x, y, z]
    return result.tolist()


def rotation(axis, degrees):
    vector = np.zeros(3)
    vector[axis] = math.radians(degrees)
    return kernel.pin.rpy.rpyToMatrix(vector)


class QuietHandler(viewer.Handler):
    def log_message(self, *args):
        pass


class F7HTTPTests(unittest.TestCase):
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
        active = patch.object(viewer, "SESSION", self.session)
        active.start()
        self.addCleanup(active.stop)

    def request(self, path, body=None, status=200):
        message = Request(self.url + path, data=body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else None,
                          headers={"Content-Type": "application/step" if path == "/api/step/import" else
                                   "application/octet-stream" if isinstance(body, bytes) else "application/json"})
        try:
            with urlopen(message, timeout=30) as response:
                actual, raw = response.status, response.read()
        except HTTPError as exc:
            actual, raw = exc.code, exc.read()
        try:
            result = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            result = raw
        self.assertEqual(actual, status, result.get("error") if isinstance(result, dict) else raw[:200])
        return result

    def kin(self, action, **arguments):
        return self.request("/api/assembly", {"action": "kin_" + action, **arguments})

    def reject_request(self, path, body):
        saved = self.request("/api/document/save", {})
        saved_bytes = self.backup.read_bytes()
        digest = hashlib.sha256(saved_bytes).hexdigest()
        before = self.session.document_signature()
        response = self.request(path, body, status=400)
        self.assertFalse(response["ok"])
        self.assertTrue(response["error"])
        self.assertEqual(self.session.document_signature(), before)
        self.assertEqual(before["backup_bytes_sha256"], digest)
        self.assertEqual(hashlib.sha256(self.backup.read_bytes()).hexdigest(), digest)
        self.assertEqual(self.backup.read_bytes(), saved_bytes)
        self.assertEqual(self.request("/api/document"), saved)
        return response

    def reject(self, action, **arguments):
        self.reject_request("/api/assembly", {"action": "kin_" + action, **arguments})

    def matrix(self, cid="LINK"):
        return np.array(self.session.kinematics.components[cid]["pose"])

    def joint(self, kind="revolute", **arguments):
        return self.kin("add_joint", **dict(jid="joint", kind=kind, parent="BASE", child="LINK",
                                          parent_origin="base_origin", child_origin="link_origin", **arguments))

    def assert_dof(self, rank, allowed, parent="BASE", child="LINK"):
        before = self.session.document_signature()
        result = self.kin("measure_dof", parent=parent, child=child, translation=10, angle=10)["result"]
        self.assertEqual(result["rank"], rank)
        self.assertEqual({key for key, value in result["allowed"].items() if value}, set(allowed))
        self.assertEqual(np.linalg.matrix_rank(np.array(result["jacobian"]).reshape(6, -1), tol=1e-6)
                         if result["jacobian"] and len(result["jacobian"][0]) else 0, rank)
        for key, error in result["errors"].items():
            if key in allowed:
                self.assertLess(error, 1e-6)
            else:
                self.assertGreaterEqual(error, 1e-6)
        self.assertEqual(self.session.document_signature(), before)

    def assert_coordinates(self, coordinates, translation=(0, 0, 0), axis=2, angle=0):
        self.kin("set_coordinates", jid="joint", coordinates=coordinates)
        expected = np.array(pose(*translation))
        expected[:3, :3] = rotation(axis, angle)
        np.testing.assert_allclose(self.matrix(), expected, atol=1e-9, rtol=0)

class F7LedgerRows(F7HTTPTests):
    def setUp(self):
        super().setUp()
        self.kin("fixture")
        self.request("/api/session/select", {"kind": "face", "id": 0})

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_joint_types_rigid(self):
        self.kin("add_origin", oid="at20", cid="BASE", point=[20, 5, 5])
        self.kin("add_joint", jid="joint", kind="rigid", parent="BASE", child="LINK",
                 parent_origin="at20", child_origin="link_origin")
        np.testing.assert_allclose(self.matrix(), pose(20, 5, 5), atol=1e-9, rtol=0)
        self.assert_dof(0, [])
        self.kin("fixture")
        self.kin("ground", cid="LINK")
        self.reject("add_joint", jid="bad", kind="rigid", parent="BASE", child="LINK",
                    parent_origin="base_origin", child_origin="link_origin")

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_joint_types_revolute(self):
        self.joint()
        origins = self.session.kinematics.origins
        a = self.matrix("BASE") @ np.array(origins["base_origin"]["frame"])
        b = self.matrix() @ np.array(origins["link_origin"]["frame"])
        np.testing.assert_allclose(a, b, atol=1e-9, rtol=0)
        self.assert_dof(1, ["Rz"])
        self.assert_coordinates({"angle": 10}, angle=10)
        self.reject("add_origin", oid="bad", cid="BASE", z=[0, 0, 0])

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_joint_types_slider(self):
        for oid, cid in (("px", "BASE"), ("cx", "LINK")):
            self.kin("add_origin", oid=oid, cid=cid, z=[1, 0, 0])
        self.kin("add_joint", jid="joint", kind="slider", parent="BASE", child="LINK",
                 parent_origin="px", child_origin="cx")
        self.assert_coordinates({"distance": 10}, translation=(10, 0, 0))
        self.assert_dof(1, ["Tx"])
        self.reject("add_origin", oid="bad", cid="LINK", z=[0, 0, 0])

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_joint_types_cylindrical(self):
        self.joint("cylindrical")
        self.assert_dof(2, ["Tz", "Rz"])
        self.assert_coordinates({"slide": 10, "angle": 0}, translation=(0, 0, 10))
        self.assert_coordinates({"slide": 0, "angle": 10}, angle=10)
        self.reject("add_origin", oid="bad", cid="BASE", point=[math.inf, 0, 0])

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_joint_types_pin_slot(self):
        self.joint("pin-slot")
        self.assert_dof(2, ["Tx", "Rz"])
        self.assert_coordinates({"slide": 10, "angle": 0}, translation=(10, 0, 0))
        self.assert_coordinates({"slide": 0, "angle": 10}, angle=10)
        self.kin("add_origin", oid="deleted", cid="LINK")
        self.kin("delete_origin", oid="deleted")
        self.reject("add_joint", jid="bad", kind="pin-slot", parent="BASE", child="LINK",
                    parent_origin="base_origin", child_origin="deleted")

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_joint_types_planar(self):
        self.joint("planar")
        self.assert_dof(3, ["Tx", "Ty", "Rz"])
        for coordinates, translation, angle in (({"slide_x": 10, "slide_y": 0, "angle": 0}, (10, 0, 0), 0),
                                                 ({"slide_x": 0, "slide_y": 10, "angle": 0}, (0, 10, 0), 0),
                                                 ({"slide_x": 0, "slide_y": 0, "angle": 10}, (0, 0, 0), 10)):
            self.assert_coordinates(coordinates, translation, angle=angle)
        self.reject("add_origin", oid="bad", cid="BASE", z=[0, 0, 0])

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_joint_types_ball(self):
        self.joint("ball")
        self.assert_dof(3, ["Rx", "Ry", "Rz"])
        for axis, name in enumerate(("rx", "ry", "rz")):
            self.assert_coordinates({key: 10 if key == name else 0 for key in ("rx", "ry", "rz")}, axis=axis, angle=10)
            np.testing.assert_allclose(self.matrix()[:3, 3], [0, 0, 0], atol=1e-6, rtol=0)
        self.kin("fixture")
        self.kin("ground", cid="LINK")
        self.reject("add_joint", jid="bad", kind="ball", parent="BASE", child="LINK",
                    parent_origin="base_origin", child_origin="link_origin")

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_relationships_and_motion_constrain_components(self):
        relations = [{"kind": "plane", "parent_frame": kernel.frame(z=axis),
                      "child_frame": kernel.frame(z=axis), "distance": gap}
                     for axis, gap in (((1, 0, 0), 15), ((0, 1, 0), 0), ((0, 0, 1), 0))]
        before = copy.deepcopy(self.session.kinematics.components)
        self.assertEqual(self.kin("constrain_components", rid="planes", parent="BASE", child="LINK",
                                  relations=relations)["result"], 6)
        self.assertEqual(self.session.kinematics.components, before)
        self.assert_dof(0, [])
        bad = [dict(relations[0], distance=10), dict(relations[0], distance=20)]
        self.reject("constrain_components", rid="bad", parent="BASE", child="LINK", relations=bad)

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_relationships_and_motion_as_built_joint(self):
        self.kin("add_component", cid="C1", grounded=True)
        self.kin("add_component", cid="C2", pose=pose(15))
        before = {cid: self.matrix(cid).copy() for cid in ("C1", "C2")}
        count = len(self.session.kinematics.joints)
        self.kin("as_built", jid="joint", kind="revolute", parent="C1", child="C2", world_origin=pose())
        for cid, matrix in before.items():
            np.testing.assert_array_equal(self.matrix(cid), matrix)
        self.assertEqual(len(self.session.kinematics.joints), count + 1)
        self.assert_dof(1, ["Rz"], "C1", "C2")
        self.kin("add_component", cid="DELETED")
        self.kin("delete_component", cid="DELETED")
        self.reject("as_built", jid="bad", kind="revolute", parent="C1", child="DELETED", world_origin=pose())

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_relationships_and_motion_joint_origin(self):
        self.kin("add_origin", oid="at20", cid="BASE", point=[20, 5, 5], z=[0, 0, 1])
        local = np.array(self.session.kinematics.origins["at20"]["frame"])
        np.testing.assert_allclose(local[:3, 3], [20, 5, 5], atol=1e-12, rtol=0)
        np.testing.assert_allclose(local[:3, :3].T @ local[:3, :3], np.eye(3), atol=1e-12, rtol=0)
        self.assertAlmostEqual(np.linalg.det(local[:3, :3]), 1)
        world = self.matrix("BASE") @ local
        np.testing.assert_allclose(world[:3, 3], [20, 5, 5], atol=1e-12, rtol=0)
        self.kin("add_origin", oid="link_at20", cid="LINK", point=[5, 5, 5], z=[0, 0, 1])
        link_local = np.array(self.session.kinematics.origins["link_at20"]["frame"])
        np.testing.assert_allclose(self.matrix() @ link_local, world, atol=1e-12, rtol=0)
        self.reject("add_origin", oid="bad", cid="BASE", x=[0, 0, 1], z=[0, 0, 1])

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_relationships_and_motion_rigid_group(self):
        self.kin("unground", cid="BASE")
        relative = np.linalg.inv(self.matrix("BASE")) @ self.matrix()
        before = {cid: self.matrix(cid).copy() for cid in ("BASE", "LINK")}
        result = self.kin("rigid_group", gid="group", members=["BASE", "LINK"])
        self.assertEqual(result["kinematics"]["groups"]["group"]["member_count"], 2)
        self.kin("move_group", gid="group", translation=[10, 0, 0])
        for cid, matrix in before.items():
            np.testing.assert_allclose(self.matrix(cid), np.array(pose(10)) @ matrix, atol=1e-9, rtol=0)
        np.testing.assert_allclose(np.linalg.inv(self.matrix("BASE")) @ self.matrix(), relative, atol=1e-9, rtol=0)
        self.assert_dof(0, [])
        self.assertTrue(all(joint["kind"] == "fixed" and not joint["coordinates"]
                            for joint in self.session.kinematics.joints.values()))
        self.kin("add_component", cid="DELETED")
        self.kin("delete_component", cid="DELETED")
        self.reject("rigid_group", gid="bad", members=["BASE", "DELETED"])

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_relationships_and_motion_drive_joints(self):
        self.joint()
        self.kin("edit_joint", jid="joint", limits={"angle": [0, 90]})
        frames = self.kin("drive", jid="joint", coordinate="angle", start=0, end=90, steps=2)["frames"]
        self.assertEqual(len(frames), 3)
        for sample, angle in zip(frames, (0, 45, 90)):
            matrix = np.array(sample["components"]["LINK"]["pose"])
            self.assertAlmostEqual(math.degrees(math.atan2(matrix[1, 0], matrix[0, 0])), angle, delta=0.01)
            np.testing.assert_allclose(matrix @ [10, 0, 0, 1], [10 * math.cos(math.radians(angle)),
                                       10 * math.sin(math.radians(angle)), 0, 1], atol=1e-9, rtol=0)
            self.assertEqual(sample["joints"]["joint"]["kind"], "revolute")
        np.testing.assert_allclose(self.matrix()[:3, :3], rotation(2, 90), atol=1e-9, rtol=0)
        self.reject("drive", jid="joint", coordinate="angle", start=0, end=120, steps=3)

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_relationships_and_motion_motion_link(self):
        self.joint()
        self.kin("add_component", cid="SECOND", pose=pose(40))
        self.kin("as_built", jid="second", kind="revolute", parent="BASE", child="SECOND", world_origin=pose(40))
        self.kin("add_motion_link", lid="link", source="joint", target="second", ratio=-2)
        for source, target in ((30, -60), (-15, 30)):
            self.kin("set_coordinates", jid="joint", coordinates={"angle": source})
            self.assertAlmostEqual(self.session.kinematics.joints["second"]["coordinates"]["angle"], target)
            np.testing.assert_allclose(self.matrix()[:3, :3], rotation(2, source), atol=1e-9, rtol=0)
            np.testing.assert_allclose(self.matrix("SECOND")[:3, :3], rotation(2, target), atol=1e-9, rtol=0)
        for cid, jid in (("R1", "rigid1"), ("R2", "rigid2")):
            self.kin("add_component", cid=cid)
            self.kin("as_built", jid=jid, kind="rigid", parent="BASE", child=cid, world_origin=pose())
        self.reject("add_motion_link", lid="bad", source="rigid1", target="rigid2", ratio=-2)

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_relationships_and_motion_joint_limits(self):
        self.joint()
        self.kin("edit_joint", jid="joint", limits={"angle": [-30, 60]})
        self.kin("add_component", cid="SLIDE", pose=pose(40))
        self.kin("as_built", jid="slider", kind="slider", parent="BASE", child="SLIDE", world_origin=pose(40))
        self.kin("edit_joint", jid="slider", limits={"distance": [0, 50]})
        for angle in (-30, 60):
            self.assert_coordinates({"angle": angle}, angle=angle)
        for distance in (0, 50):
            self.kin("set_coordinates", jid="slider", coordinates={"distance": distance})
            np.testing.assert_allclose(self.matrix("SLIDE"), pose(40, 0, distance), atol=1e-9, rtol=0)
        for jid, key, values in (("joint", "angle", (-31, 61)), ("slider", "distance", (-1, 51))):
            for value in values:
                self.reject("set_coordinates", jid=jid, coordinates={key: value})
        self.reject("edit_joint", jid="joint", limits={"angle": [60, -30]})
        self.assertEqual(self.session.kinematics.joints["joint"]["limits"], {"angle": [-30, 60]})
        self.assertEqual(self.session.kinematics.joints["slider"]["limits"], {"distance": [0, 50]})

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_relationships_and_motion_lock_suppress_edit_animate(self):
        self.joint()
        initial = self.matrix().copy()
        self.kin("lock_joint", jid="joint")
        self.assert_dof(0, [])
        self.reject("drive", jid="joint", coordinate="angle", start=0, end=45)
        np.testing.assert_array_equal(self.matrix(), initial)
        self.kin("lock_joint", jid="joint", locked=False)
        self.kin("suppress_joint", jid="joint")
        self.assert_dof(6, ["Tx", "Ty", "Tz", "Rx", "Ry", "Rz"])
        np.testing.assert_array_equal(self.matrix(), initial)
        before = self.session.kinematics.definition()
        self.kin("edit_joint", jid="joint", limits={"angle": [-30, 60]})
        expected = copy.deepcopy(before)
        expected["joints"]["joint"]["limits"] = {"angle": [-30, 60]}
        self.assertEqual(self.session.kinematics.definition(), expected)
        np.testing.assert_array_equal(self.matrix(), initial)
        self.reject("lock_joint", jid="joint")
        self.reject("drive", jid="joint", coordinate="angle", start=0, end=45)
        self.kin("suppress_joint", jid="joint", suppressed=False)
        before = self.session.kinematics.snapshot()
        frames = self.kin("animate", jid="joint", coordinate="angle", start=0, end=45, steps=1, restore=True)["frames"]
        self.assertEqual(len(frames), 2)
        for sample, angle in zip(frames, (0, 45)):
            np.testing.assert_allclose(np.array(sample["components"]["LINK"]["pose"])[:3, :3],
                                       rotation(2, angle), atol=1e-9, rtol=0)
        self.assertEqual(self.session.kinematics.snapshot(), before)

    def test_cmd_as_assemblies_inspection_exchange_contact_sets(self):
        np.testing.assert_array_equal(self.matrix(), pose(15))
        self.kin("add_contact_set", pairs=[["BASE", "LINK"]])
        self.kin("move_component", cid="LINK", pose=pose(10))
        np.testing.assert_allclose(self.matrix(), pose(10), atol=1e-6, rtol=0)
        self.kin("move_component", cid="LINK", pose=pose(5))
        np.testing.assert_allclose(self.matrix(), pose(10), atol=1e-6, rtol=0)
        distances = self.kin("contact_distances")["result"]
        self.assertLessEqual(abs(distances["gap_mm"]), 1e-6)
        self.assertLessEqual(distances["overlap_mm3"], 1e-9)
        self.reject("add_contact_set", pairs=[["BASE", "C99"]])


class F7SelectionLedgerRows(F7HTTPTests):
    def setUp(self):
        super().setUp()
        fixture = viewer.Session(document_backup_path=self.backup)
        fixture.dag = viewer._fresh_dag([{"id": "BODY-A", "op": "box", "params": {
            "length": 10, "width": 10, "height": 10, "new_body": True}, "query": None, "parents": []}])
        fixture.document_name = "FX-F7-SELECTION"
        fixture.capture_component({"id": "C_BASE", "body_id": "BODY-A"})
        fixture.capture_component({"id": "C_LINK", "body_id": "BODY-A", "parent": "C_BASE",
                                   "joint_id": "J_REV", "kind": "revolute", "origin": [10, 0, 0],
                                   "axis": [0, 0, 1], "lower": -90, "upper": 90})
        fixture.assembly.add_joint_origin("JO_A", [10, 0, 0])
        fixture.assembly.add_joint_origin("JO_B", [20, 0, 0])
        mesh = fixture.import_mesh(b"v 40 0 0\nv 42 0 0\nv 40 2 0\nf 1 2 3\n", "face.obj", "mm")
        self.mesh_face = mesh["imported_mesh_id"] + ":mesh_face:t0"
        self.request("/api/document/open", {"document": fixture.save_document()})

    def enable(self, kind):
        self.request("/api/selection/filters", {"enabled_kinds": [kind], "select_through": False})

    def pick(self, kind, ident):
        before = self.session.document_signature()
        geometry = copy.deepcopy(self.session.dag.body_meshes)
        assembly = self.session.assembly.snapshot()
        with patch.object(self.session.assembly, "fk", side_effect=AssertionError("selection recomputed FK")):
            result = self.request("/api/selection/pick", {"kind": kind, "id": ident})["selection"]
        self.assertEqual((result["kind"], result["id"]), (kind, ident))
        self.assertEqual(self.session.document_signature(), before)
        self.assertEqual(self.session.dag.body_meshes, geometry)
        self.assertEqual(self.session.assembly.snapshot(), assembly)
        return result

    def reject_pick(self, kind, ident):
        before = copy.deepcopy(self.session.filtered_selection)
        self.reject_request("/api/selection/pick", {"kind": kind, "id": ident})
        self.assertEqual(self.session.filtered_selection, before)

    def test_cmd_cv_cmdp_cv_construction_and_selection_selection_filters_components(self):
        self.enable("component")
        result = self.pick("component", "C_LINK")
        self.assertNotEqual(result["id"], "BODY-A")
        self.reject_pick("component", self.mesh_face)

    def test_cmd_cv_cmdp_cv_construction_and_selection_selection_filters_joint_origins(self):
        self.enable("joint_origin")
        for ident, point in (("JO_A", [10, 0, 0]), ("JO_B", [20, 0, 0])):
            np.testing.assert_allclose(self.pick("joint_origin", ident)["xyz"], point, atol=1e-12, rtol=0)
        self.reject_pick("joint_origin", "JO99")

    def test_cmd_cv_cmdp_cv_construction_and_selection_selection_filters_joints(self):
        self.enable("joint")
        self.pick("joint", "J_REV")
        self.reject_pick("joint", "C_BASE")


def parameter(name, expression, unit="mm"):
    return {"name": name, "type": "number", "unit": unit, "expression": expression}


class F7ConfigurationLedgerRows(F7HTTPTests):
    def params(self, action, **arguments):
        return self.request("/api/parameters", {"action": action, **arguments})

    def apply(self, op, **arguments):
        return self.request("/api/session/apply", {"op": op, "args": arguments})

    def pair(self, rows):
        self.params("replace", rows=rows)
        for ident in ("SMALL", "LARGE"):
            self.params("add_configuration", id=ident, rows=rows)

    def column(self, kind, target, unit="mm", **values):
        return self.params("configure_column", kind=kind, target=target, unit=unit, values=values)

    def aspect(self, action, ident, value, **fields):
        return self.params(action, id=ident, value=value, **fields)

    def native(self, body_id=None):
        body = self.session.dag.bodies[body_id] if body_id else self.session.dag.body
        shape = self.session.dag.safe._as_occt(body).raw
        bounds = Bnd_Box()
        BRepBndLib.AddOptimal_s(shape, bounds, False, False)
        properties = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape, properties)
        cylinders = []
        faces = TopExp_Explorer(shape, TopAbs_FACE)
        while faces.More():
            surface = BRepAdaptor_Surface(TopoDS.Face_s(faces.Current()))
            if surface.GetType() == GeomAbs_Cylinder:
                cylinders.append(surface.Cylinder())
            faces.Next()
        return bounds.Get(), properties.Mass(), cylinders

    def test_cmd_hi_cmdp_hi_sheet_metal_parameters_timeline_configurations_configure_user_parameters(self):
        rows = [parameter("width", "20"), parameter("hole_count", "2", "")]
        self.params("replace", rows=rows)
        self.apply("box", length=20, width="width", height=10)
        self.apply("hole", origin=[10, 10, 0], diameter=4, depth=10)
        self.apply("pattern_rect", count_u="hole_count", count_v=1, spacing_u=20)
        self.pair(rows)
        self.column("user", "width", SMALL="20", LARGE="30")
        self.column("user", "hole_count", "", SMALL="2", LARGE="4")
        for ident, width, count in (("SMALL", 20, 2), ("LARGE", 30, 4)):
            result = self.params("activate_configuration", id=ident)
            self.assertEqual({r["name"]: r["value"] for r in result["parameters"]["user"]},
                             {"width": width, "hole_count": count})
            bounds, _, cylinders = self.native()
            self.assertAlmostEqual(bounds[4] - bounds[1], width, places=5)
            centers = sorted((c.Axis().Location().X(), c.Axis().Location().Y()) for c in cylinders)
            np.testing.assert_allclose(centers, [(10 + 20 * i, 10) for i in range(count)], atol=1e-6, rtol=0)
            np.testing.assert_allclose(np.diff(np.array(centers)[:, 0]), [20] * (count - 1), atol=1e-6, rtol=0)
        self.reject_request("/api/parameters", {"action": "configure_column", "kind": "user", "target": "width",
                                               "unit": "mm", "values": {"SMALL": '"text"'}})

    def test_cmd_hi_cmdp_hi_sheet_metal_parameters_timeline_configurations_configure_feature_parameters(self):
        extrusion = self.apply("extrude", size_xy=[20, 16], direction=[0, 0, 1], distance=12)["active_body_id"]
        fillet = self.apply("fillet", radius=0.5)["history"][-1]["id"]
        self.pair([])
        self.column("feature", {"node_id": extrusion, "field": "distance"}, SMALL="10", LARGE="15")
        target = {"node_id": fillet, "field": "radius"}
        self.column("feature", target, SMALL="1", LARGE="2")
        for ident, height, radius in (("SMALL", 10, 1), ("LARGE", 15, 2)):
            result = self.params("activate_configuration", id=ident)
            bounds, volume, cylinders = self.native()
            self.assertAlmostEqual(bounds[5] - bounds[2], height, places=5)
            np.testing.assert_allclose(sorted(c.Radius() for c in cylinders), [radius] * 4, atol=1e-6, rtol=0)
            self.assertAlmostEqual(volume, (20 * 16 - (4 - math.pi) * radius ** 2) * height, places=5)
            self.assertAlmostEqual(result["volume"], volume, places=5)
        self.reject_request("/api/parameters", {"action": "configure_column", "kind": "feature", "target": target,
                                               "unit": "mm", "values": {"LARGE": "20"}})

    def test_cmd_hi_cmdp_hi_sheet_metal_parameters_timeline_configurations_configure_suppression_visibility_material_appearance_rules_properties(self):
        body = self.apply("box", length=20, width=20, height=2)["active_body_id"]
        base_volume = self.native(body)[1]
        rib = self.apply("rib", center=[10, 10, 2], direction=[1, 0, 0], length=10, height=10, thickness=2)["history"][-1]["id"]
        rib_volume = self.native(body)[1]
        self.assertGreater(rib_volume, base_volume)
        cover = self.apply("box", length=4, width=3, height=2, origin=[100, 0, 0], new_body=True)["active_body_id"]
        self.pair([])
        for material, density in (("MAT-AL", 2700), ("MAT-STEEL", 7850)):
            self.aspect("put_configuration_asset", material, {"name": material, "density_kg_m3": density}, kind="material")
        for appearance, color in (("AP-BLUE", "#2255AA"), ("AP-RED", "#CC2222")):
            self.aspect("put_configuration_asset", appearance, {"color": color}, kind="appearance")
        for rule in ("RULE-A", "RULE-B"):
            self.aspect("put_configuration_asset", rule, {"process": "configuration", "properties": {"rule": rule}}, kind="rule")
        for ident, suppressed, hidden, material, appearance, rule in (
                ("SMALL", [], [], "MAT-AL", "AP-BLUE", "RULE-A"),
                ("LARGE", [rib], [cover], "MAT-STEEL", "AP-RED", "RULE-B")):
            self.aspect("configure_aspects", ident, {"suppressed": suppressed, "hidden": hidden,
                        "material_id": material, "appearance_id": appearance, "rule_id": rule})
        for ident, suppressed, hidden, material, appearance, rule, volume in (
                ("SMALL", [], [], "MAT-AL", "AP-BLUE", "RULE-A", rib_volume),
                ("LARGE", [rib], [cover], "MAT-STEEL", "AP-RED", "RULE-B", base_volume)):
            result = self.params("activate_configuration", id=ident)
            active = result["configuration_aspects"]["active"]
            for key, value in (("suppressed", suppressed), ("hidden", hidden), ("material_id", material),
                               ("appearance_id", appearance), ("rule_id", rule)):
                self.assertEqual(active[key], value)
            self.assertEqual(active["properties"]["rule"], rule)
            self.assertAlmostEqual(self.native(body)[1], volume, places=5)
            self.assertAlmostEqual(self.native(cover)[1], 24, places=5)
            self.assertEqual(result["scene_bbox"]["max"][0] > 100, ident == "SMALL")
        self.reject_request("/api/parameters", {"action": "configure_aspects", "id": "LARGE",
                                               "value": {"material_id": "MAT99"}})

    def test_cmd_hi_cmdp_hi_sheet_metal_parameters_timeline_configurations_theme_tables(self):
        self.apply("box", length=10, width=10, height=10)
        bounds, volume, _ = self.native()
        self.assertAlmostEqual(volume, 1000, places=6)
        self.pair([])
        for ident, variant, density in (("SMALL", "AL", 2700), ("LARGE", "STEEL", 7850)):
            self.aspect("put_configuration_asset", "MAT-" + variant,
                        {"name": variant, "density_kg_m3": density}, kind="material")
            self.aspect("put_theme_variant", "Physical", {"material_id": "MAT-" + variant}, variant=variant)
            self.aspect("configure_aspects", ident, {"themes": {"Physical": variant}})
        for ident, mass, density in (("SMALL", 0.0027, 2700), ("LARGE", 0.00785, 7850)):
            result = self.params("activate_configuration", id=ident)
            np.testing.assert_allclose(self.native()[0], bounds, atol=1e-9, rtol=0)
            self.assertAlmostEqual(result["physical"]["part"]["mass_kg"], mass, places=10)
            self.assertEqual(result["configuration_aspects"]["active"]["material"]["density_kg_m3"], density)
        self.reject_request("/api/parameters", {"action": "configure_aspects", "id": "LARGE",
                                               "value": {"themes": {"UnknownPhysical": "STEEL"}}})


FIXTURES = Path(__file__).resolve().parents[1] / "phase1" / "fixtures" / "legal-import"
LEGAL_HASHES = {
    "f7-061/two-entities-dxf-open.dxf": "88251e9e067ce25594ab87553ad5445ba49b9954a4c8efc96fee6dcc7662a4db",
    "f7-062/cube-step-open.step": "c7005a7aa27f009feb27279f3da56c3b55be0d186728e6b3ded32f3f19fa7f33",
    "f7-062/stl-open.stl": "d79b86ba444ce2f629880973df2108eec87c2bc5d71b95d3a6fb3b0142793aa0",
    "iges-open.igs": "c5878ca6ecdb6764fd994b698d03802725f17d2d99e75f8335774ff44cf39e51",
    "obj-open.obj": "82777bc3b5e0d1a6c2a8134e7486bf0e48d1312f4d3dec80609c5d176a60392b",
    "stl-open.stl": "fa23de20cd400b43da77099a900074409159f55b409e415665a14a7f1223af49",
    "two-entities-dxf-open.dxf": "dc6415dfac245363dbcd4f382578850adb2bc689d16a5d80203d337b9c1daffc",
}


def read_iges_vertices(raw):
    lines = raw.decode("ascii").splitlines()
    if not lines or any(len(line) != 80 for line in lines) or lines[-1][72] != "T":
        raise ValueError("invalid IGES records")
    global_data = "".join(line[:72] for line in lines if line[72] == "G")
    if "2HMM" not in global_data:
        raise ValueError("IGES fixture must use millimeters")
    records = {}
    for line in lines:
        if line[72] == "P":
            pointer = int(line[64:72])
            records[pointer] = records.get(pointer, "") + line[:64].rstrip()
    points = []
    for record in records.values():
        values = record.rstrip(";").split(",")
        if values[0] == "502":
            count = int(values[1])
            coordinates = [float(v.replace("D", "E")) for v in values[2:]]
            if len(coordinates) != count * 3:
                raise ValueError("invalid IGES vertex list")
            points.extend(np.array(coordinates).reshape(-1, 3))
    if not points:
        raise ValueError("missing IGES vertex list")
    return np.array(points), sum(record.startswith("186,") for record in records.values())


def read_step_vertices(raw):
    text = raw.decode("ascii")
    if not text.startswith("ISO-10303-21;") or not text.rstrip().endswith("END-ISO-10303-21;"):
        raise ValueError("invalid Part21 envelope")
    if "SI_UNIT(.MILLI.,.METRE.)" not in text:
        raise ValueError("STEP fixture must use millimeters")
    entities = dict(re.findall(r"#(\d+)\s*=\s*(.*?);", text, re.S))
    points = []
    for value in entities.values():
        match = re.fullmatch(r"VERTEX_POINT\s*\([^,]*,\s*#(\d+)\s*\)", value.strip())
        if match:
            point = entities[match[1]]
            xyz = re.search(r"CARTESIAN_POINT\s*\([^,]*,\s*\(([^()]*)\)\s*\)", point)
            if not xyz:
                raise ValueError("missing STEP vertex coordinates")
            points.append([float(v) for v in xyz[1].split(",")])
    return np.array(points), sum("MANIFOLD_SOLID_BREP(" in value for value in entities.values())


class F7ExchangeLedgerRows(F7HTTPTests):
    def setUp(self):
        super().setUp()
        self.root = Path(self.temporary.name)
        self.request("/api/session/apply", {"op": "box", "args": {"length": 10, "width": 10, "height": 10}})

    def fixture(self, filename):
        raw = (FIXTURES / filename).read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), LEGAL_HASHES[filename])
        return raw

    def authored_source(self, filename):
        raw = self.fixture(filename)
        manifest = json.loads((FIXTURES / "f7-062/provenance.json").read_bytes())["files"][Path(filename).name]
        self.assertEqual(manifest["sha256"], LEGAL_HASHES[filename])
        self.assertEqual(manifest["license"], "CC0-1.0")
        self.assertEqual(manifest["units"], "mm")
        self.assertEqual(manifest["geometry"], {"kind": "cube", "origin_mm": [0, 0, 0], "size_mm": [10, 10, 10]})
        self.assertTrue(manifest["writer"]["name"])
        self.assertTrue(manifest["native_version"])
        print("OPEN SOURCE " + json.dumps({"filename": Path(filename).name, **manifest}, sort_keys=True), flush=True)
        return raw, manifest

    def cube_points(self, points, count):
        self.assertEqual(count, 1)
        self.assertTrue(np.isfinite(points).all())
        self.assertEqual(set(map(tuple, points)), {(x, y, z) for x in (0, 10) for y in (0, 10) for z in (0, 10)})

    def cube_mesh(self, mesh):
        self.assertIsInstance(mesh, trimesh.Trimesh)
        print(f"INDEPENDENT trimesh={trimesh.__version__} raw_vertices={len(mesh.vertices)} raw_triangles={len(mesh.faces)}")
        mesh.merge_vertices()
        self.assertEqual(len(mesh.split()), 1)
        self.assertTrue(mesh.is_watertight)
        self.assertTrue(mesh.is_winding_consistent)
        self.assertEqual(mesh.euler_number, 2)
        np.testing.assert_allclose(mesh.bounds, [[0, 0, 0], [10, 10, 10]], atol=1e-6, rtol=0)
        self.assertAlmostEqual(mesh.volume, 1000, delta=1e-6)

    def reader_evidence(self, name, release, raw, **details):
        self.assertIsInstance(name, str)
        self.assertTrue(name)
        self.assertIsInstance(release, str)
        self.assertTrue(release)
        self.assertNotEqual(name, viewer._exchange.__name__)
        print("READER " + json.dumps({"name": name, "version": release,
              "sha256": hashlib.sha256(raw).hexdigest(), **details}, sort_keys=True), flush=True)

    def solid_exchange(self, raw, format):
        reader = read_step_vertices if format == "step" else read_iges_vertices
        points, count = reader(raw)
        self.cube_points(points, count)
        self.assertEqual(points.shape, (8, 3))
        text = raw.decode("ascii")
        if format == "step":
            schema = re.search(r"FILE_SCHEMA\s*\(\s*\(\s*'([^']+)'", text)[1]
            self.assertTrue(schema.startswith("AUTOMOTIVE_DESIGN"), schema)
            self.assertRegex(text, re.compile(r"FILE_DESCRIPTION\s*\(.*?'2;1'\s*\)", re.S))
            format_version = {"envelope": "ISO-10303-21", "implementation_level": "2;1", "schema": schema}
        else:
            global_data = "".join(line[:72] for line in text.splitlines() if line[72] == "G")
            self.assertEqual(global_data.split(",")[22].strip(), "11")
            format_version = "IGES 5.3 (global version flag 11)"
        self.reader_evidence(reader.__name__, "ledger-ascii-1", raw, units="mm", solids=count,
                             vertices=len(points), distinct_corners=len(set(map(tuple, points))),
                             format_version=format_version)

    def check_open(self, filename, raw, expected_exact=None, bounds=((0, 0, 0), (10, 10, 10)), volume=1000):
        route = "/api/exchange/open?" + urlencode({"filename": filename})
        payload = self.request(route, raw)
        self.assertEqual(payload["document"]["units"], "mm")
        self.assertEqual(len(payload["bodies"]), 1)
        if expected_exact is not None:
            self.assertIs(payload["bodies"][0]["native_exact"], expected_exact)
            self.assertEqual(payload["backend"], "occt")
            self.assertTrue(payload["manifold"])
        np.testing.assert_allclose([payload["bbox"]["min"], payload["bbox"]["max"]],
                                   bounds, atol=1e-6, rtol=0)
        self.assertAlmostEqual(payload["volume"], volume, delta=1e-6)
        bad = raw[:raw.rfind(b"\nf ")] if filename.endswith(".obj") else raw[:-80]
        rejected = self.reject_request(route, bad)
        self.assertEqual(rejected["code"], "invalid_exchange")
        suffix = Path(filename).suffix[1:]
        prefix = suffix.upper() + " import rejected: "
        self.assertTrue(rejected["error"].startswith(prefix), rejected)
        reasons = {"igs": "IGES is missing its termination record",
                   "obj": "mesh must contain one closed manifold shell",
                   "3dm": "Rhino archive is missing its end-of-file record or is truncated",
                   "sat": "SAT is missing End-of-ACIS-data",
                   "stl": "STL is truncated or has invalid framing",
                   "fbx": "FBX import requires a complete ASCII 7.x scene with a declared unit scale"}
        if suffix in reasons:
            self.assertEqual(rejected["error"], prefix + reasons[suffix])
        return rejected

    def export(self, format, filename, sketch=None):
        target = self.root / filename
        arguments = {"format": format, "path": str(target)}
        if sketch:
            arguments["sketch"] = sketch
        self.request("/api/document/save", {})
        before = self.session.document_signature()
        metadata = self.request("/api/export", arguments)
        self.assertEqual(self.session.document_signature(), before)
        raw = target.read_bytes()
        self.assertEqual(metadata["path"], str(target))
        self.assertEqual(metadata["size"], len(raw))
        self.assertEqual(metadata["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(metadata["writer"]["module"], viewer._exchange.__name__)
        self.assertEqual(metadata["writer"]["ocp_version"], version("cadquery-ocp-novtk"))
        self.assertEqual(metadata["writer"]["unit"], "MM" if format == "iges" else "mm")
        self.assertEqual(self.request("/api/document")["units"], "mm")
        print(f"EXPORT {filename} sha256={hashlib.sha256(raw).hexdigest()} metadata={metadata}")
        if format == "step":
            parent = self.root / "file.txt"
            parent.write_bytes(b"regular-file parent must remain unchanged")
            entries = set(self.root.iterdir())
            rejected = self.reject_request("/api/export", {**arguments, "path": str(parent / filename)})
            self.assertEqual(rejected["code"], "export_failed")
            self.assertRegex(rejected["error"], "File exists|Not a directory")
            self.assertTrue(parent.is_file())
            self.assertEqual(parent.read_bytes(), b"regular-file parent must remain unchanged")
            self.assertFalse((parent / filename).exists())
            self.assertEqual(set(self.root.iterdir()), entries)
            print("UNWRITABLE STEP regular-file parent: HTTP 400; parent/document/backup unchanged", flush=True)
        self.reject_unwritable_export(arguments)
        return target, raw

    def reject_unwritable_export(self, arguments):
        directory = self.root / "readonly"
        directory.mkdir()
        existing = directory / Path(arguments["path"]).name
        mounted = False
        immutable = []

        def cleanup():
            nonlocal mounted
            if mounted:
                subprocess.run(["umount", str(directory)], check=True, capture_output=True)
                mounted = False
            for path in reversed(immutable):
                subprocess.run(["chattr", "-i", str(path)], check=True, capture_output=True)
            directory.chmod(0o755)
            if existing.exists():
                existing.chmod(0o644)

        self.addCleanup(cleanup)
        if os.geteuid() == 0 and shutil.which("mount") and shutil.which("umount"):
            result = subprocess.run(["mount", "-t", "tmpfs", "-o", "size=1m", "tmpfs", str(directory)],
                                    capture_output=True, text=True)
            mounted = result.returncode == 0
        existing.write_bytes(b"pre-existing target bytes")
        old = existing.read_bytes()
        digest = hashlib.sha256(old).hexdigest()
        mechanism = "chmod directory=0555 file=0444"
        if os.geteuid() == 0:
            if mounted:
                result = subprocess.run(["mount", "-o", "remount,ro", str(directory)], capture_output=True, text=True)
                if result.returncode == 0:
                    mechanism = "read-only tmpfs"
                else:
                    subprocess.run(["umount", str(directory)], check=True, capture_output=True)
                    mounted = False
                    existing.write_bytes(old)
            if not mounted:
                if not shutil.which("chattr"):
                    self.fail("could not make target unwritable")
                for path in (existing, directory):
                    result = subprocess.run(["chattr", "+i", str(path)], capture_output=True, text=True)
                    if result.returncode:
                        self.fail("could not make target unwritable")
                    immutable.append(path)
                mechanism = "immutable target and directory"
        else:
            existing.chmod(0o444)
            directory.chmod(0o555)
        sibling = directory / ".write-probe"
        for path, mode in ((existing, "ab"), (sibling, "xb")):
            try:
                with path.open(mode):
                    pass
            except OSError as error:
                self.assertIn(error.errno, (errno.EACCES, errno.EPERM, errno.EROFS))
            else:
                if path == sibling:
                    sibling.unlink()
                self.fail("could not make target unwritable")
        rejected = self.reject_request("/api/export", {**arguments, "path": str(existing)})
        self.assertEqual(rejected["code"], "export_failed")
        if arguments["format"] == "step" and not os.access(existing, os.W_OK):
            self.assertEqual(rejected["error"], f"destination file is not writable: {existing}")
        else:
            self.assertRegex(rejected["error"], "Permission denied|Operation not permitted|Read-only file system")
        self.assertEqual(existing.read_bytes(), old)
        self.assertEqual(hashlib.sha256(existing.read_bytes()).hexdigest(), digest)
        self.assertEqual(list(directory.iterdir()), [existing])
        if arguments["format"] == "step":
            rejected = self.reject_request("/api/export", {**arguments, "path": str(directory / "new.step")})
            self.assertEqual(rejected["code"], "export_failed")
            self.assertRegex(rejected["error"], "Permission denied|Operation not permitted|Read-only file system")
            self.assertEqual(existing.read_bytes(), old)
            self.assertEqual(list(directory.iterdir()), [existing])
        print(f"UNWRITABLE {arguments['format']} euid={os.geteuid()} via {mechanism}: "
              "append/create probes denied; HTTP 400; target/document/backup unchanged; no stray files", flush=True)

    def dxf(self, raw, layers, center=(5, 5, 0)):
        doc = ezdxf.read(io.StringIO(raw.decode()))
        self.assertEqual(doc.units, 4)
        self.assertEqual(len(doc.modelspace()), 2)
        line, = doc.modelspace().query("LINE")
        circle, = doc.modelspace().query("CIRCLE")
        self.assertEqual((line.dxf.layer, circle.dxf.layer), layers)
        np.testing.assert_allclose(line.dxf.start, [0, 0, 0], atol=1e-9, rtol=0)
        np.testing.assert_allclose(line.dxf.end, [20, 0, 0], atol=1e-9, rtol=0)
        np.testing.assert_allclose(circle.dxf.center, center, atol=1e-9, rtol=0)
        self.assertAlmostEqual(circle.dxf.radius, 2)
        return doc

    def sketch(self):
        sketch = {"plane": copy.deepcopy(self.session.dag.plane), "points": {"a": [0, 0], "b": [20, 0]}, "lines": {},
                  "circles": {}, "constraints": [], "parameters": {}, "_next": 1}
        self.request("/api/session/apply", {"op": "sketch", "args": sketch})
        self.request("/api/sketch", {"action": "line", "a": [0, 0], "b": [20, 0], "layer": "LINE"})
        result = self.request("/api/sketch", {"action": "circle", "center": [5, 5], "radius": 2, "layer": "CIRCLE"})
        return result["sketch"]["node_id"]

    def test_cmd_f7_format_open_rhino(self):
        raw = open_format_source(RHINO_NATIVE)
        self.assertTrue(raw.startswith(b"3D Geometry File Format       80"))
        manifest = json.loads((APPLICATION_FIXTURES / 'provenance.json').read_bytes())['files'][RHINO_NATIVE]
        self.assertEqual(manifest['sha256'], hashlib.sha256(raw).hexdigest())
        self.assertIn(manifest['application_build'].encode(), raw)
        np.testing.assert_allclose(manifest['bounds_mm'], RHINO_NATIVE_BOUNDS, atol=1e-6, rtol=0)
        print('OPEN SOURCE ' + json.dumps({'filename':RHINO_NATIVE, 'sha256':hashlib.sha256(raw).hexdigest(),
                                         **manifest}, sort_keys=True), flush=True)
        volume = math.prod(hi - lo for lo, hi in zip(*RHINO_NATIVE_BOUNDS, strict=True))
        self.check_open(RHINO_NATIVE, raw, expected_exact=True, bounds=RHINO_NATIVE_BOUNDS, volume=volume)

    def test_cmd_f7_format_open_sat(self):
        raw = open_format_source("sat-open.sat")
        self.assertEqual(raw.splitlines()[0].split()[0], b"700")
        self.assertIn(b"ezdxf", raw.splitlines()[1])
        print(f"OPEN SOURCE sat-open.sat author=ezdxf 1.4.3 ACIS Builder (MIT); SAT 7.00; "
              f"mm; CC0-1.0; sha256={hashlib.sha256(raw).hexdigest()}; NOT commercial ACIS CAD-authored", flush=True)
        self.check_open("sat-open.sat", raw, expected_exact=True)

    def test_cmd_f7_format_open_fbx(self):
        raw = open_format_source(AUTODESK_FBX)
        self.assertTrue(raw.startswith(b"; FBX 7.5.0 project file"))
        manifest = json.loads((APPLICATION_FIXTURES / 'provenance.json').read_bytes())['files'][AUTODESK_FBX]
        self.assertEqual(manifest['sha256'], hashlib.sha256(raw).hexdigest())
        self.assertEqual(manifest['license'], 'MIT OR Unlicense')
        self.assertIn(('Creator: "' + manifest['creator'] + '"').encode(), raw)
        for field, value in [('ApplicationVendor','Autodesk'), ('ApplicationName','Maya'), ('ApplicationVersion','201900')]:
            self.assertRegex(raw.decode(), 'Original\\|' + field + r'",[^\n]*"' + value + '"')
        print('FBX SOURCE ' + json.dumps(manifest, sort_keys=True), flush=True)
        rejected = self.check_open(AUTODESK_FBX, raw, expected_exact=False,
                                   bounds=manifest['geometry']['bounds_mm'])
        self.assertEqual(rejected["code"], "invalid_exchange")
        self.assertTrue(rejected["error"].startswith("FBX import rejected:"), rejected)

    def test_cmd_f7_format_open_iges(self):
        raw, manifest = self.authored_source("iges-open.igs")
        self.assertIn(b"Open CASCADE IGES processor 7.9", raw)
        self.assertEqual(manifest["writer"]["name"], "OCCT IGESControl_Writer")
        self.solid_exchange(raw, "iges")
        self.check_open("iges-open.igs", raw)

    def test_cmd_f7_format_export_iges(self):
        _, raw = self.export("iges", "iges-export.igs")
        self.solid_exchange(raw, "iges")

    def test_cmd_f7_format_open_step(self):
        raw, manifest = self.authored_source("f7-062/cube-step-open.step")
        self.assertEqual(manifest["writer"]["name"], "standalone OCCT STEPControl_Writer")
        self.assertEqual(manifest["writer"]["kernel_version"], "7.9.3.1")
        self.assertEqual(manifest["writer"]["binding_version"], "7.9.3.1.1")
        self.assertEqual(manifest["native_version"]["schema"],
                         re.search(rb"FILE_SCHEMA\s*\(\s*\(\s*'([^']+)'", raw)[1].decode())
        self.solid_exchange(raw, "step")
        result = self.request("/api/step/import", raw)
        self.assertEqual(result["document"]["units"], "mm")
        self.assertEqual(len(result["bodies"]), 1)
        np.testing.assert_allclose([result["bbox"]["min"], result["bbox"]["max"]], [[0, 0, 0], [10, 10, 10]], atol=1e-6, rtol=0)
        self.assertAlmostEqual(result["volume"], 1000, places=6)
        rejected = self.reject_request("/api/step/import", raw[:100])
        self.assertEqual(rejected["code"], "invalid_step")
        self.assertEqual(rejected["error"], "STEP parse failed")

    def test_cmd_f7_format_export_step(self):
        target, raw = self.export("step", "cube-step-export.step")
        self.solid_exchange(raw, "step")
        self.cube_points(*read_step_vertices(self.request("/api/step/export?scope=active")))
        arguments = {"format": "step", "path": str(target)}
        for scope in ("active", "all"):
            with self.subTest(scope=scope):
                self.request("/api/document/save", {})
                signature = self.session.document_signature()
                backup = self.session.document_backup_path.read_bytes()
                metadata = self.request("/api/export", {**arguments, "scope": scope})
                exported = target.read_bytes()
                self.cube_points(*read_step_vertices(exported))
                self.assertEqual(metadata["format"], "step")
                self.assertEqual(metadata["path"], str(target))
                self.assertEqual(metadata["size"], len(exported))
                self.assertEqual(metadata["sha256"], hashlib.sha256(exported).hexdigest())
                self.assertEqual(self.session.document_signature(), signature)
                self.assertEqual(self.session.document_backup_path.read_bytes(), backup)
        self.request("/api/session/apply", {"op": "box", "args": {
            "length": 10, "width": 10, "height": 10, "origin": [20, 0, 0], "new_body": True,
        }})
        for scope, count, lower in (("active", 1, [20, 0, 0]), ("all", 2, [0, 0, 0])):
            with self.subTest(multibody_scope=scope):
                self.request("/api/export", {**arguments, "scope": scope})
                points, solids = read_step_vertices(target.read_bytes())
                self.assertEqual(solids, count)
                np.testing.assert_allclose([points.min(axis=0), points.max(axis=0)],
                                           [lower, [30, 10, 10]], atol=1e-6, rtol=0)
        preserved = target.read_bytes()
        files = set(self.root.iterdir())
        for scope in ("unknown", None, []):
            with self.subTest(invalid_scope=scope):
                self.reject_request("/api/export", {**arguments, "scope": scope})
        self.assertEqual(target.read_bytes(), preserved)
        self.assertEqual(set(self.root.iterdir()), files)
        session, backup = self.session, self.backup
        self.backup = self.root / "empty-backup.json"
        self.session = viewer.Session(document_backup_path=self.backup)
        self.session.dag = viewer.HistoryDAG()
        try:
            with patch.object(viewer, "SESSION", self.session):
                self.reject_request("/api/export", arguments)
        finally:
            self.session, self.backup = session, backup
        self.assertEqual(target.read_bytes(), preserved)

    def test_cmd_f7_format_open_obj(self):
        raw, manifest = self.authored_source("obj-open.obj")
        self.assertTrue(raw.startswith(b"# Original fixture: coordinates in mm\n"))
        self.assertEqual(manifest["writer"]["name"], "project original Python OBJ author")
        self.cube_mesh(trimesh.load(io.BytesIO(raw), file_type="obj", force="mesh", process=False))
        self.reader_evidence("trimesh", trimesh.__version__, raw, units=manifest["units_policy"],
                             scale_mm_per_unit=1, format_version=manifest["native_version"])
        self.check_open("obj-open.obj", raw)

    def test_cmd_f7_format_open_stl(self):
        raw, manifest = self.authored_source("f7-062/stl-open.stl")
        self.assertEqual(manifest["writer"]["name"], "ezdxf.addons.meshex.stl_dumps")
        self.assertEqual(manifest["writer"]["version"], "1.4.3")
        self.assertTrue(raw.startswith(b"solid STL generated by ezdxf 1.4.3\n"))
        self.cube_mesh(trimesh.load(io.BytesIO(raw), file_type="stl", force="mesh", process=False))
        self.reader_evidence("trimesh", trimesh.__version__, raw, units=manifest["units_policy"],
                             scale_mm_per_unit=1, format_version=manifest["native_version"])
        self.check_open("stl-open.stl", raw)

    def test_cmd_f7_format_export_obj(self):
        path, raw = self.export("obj", "obj-export.obj")
        self.cube_mesh(trimesh.load(path, force="mesh", process=False))
        self.reader_evidence("trimesh", trimesh.__version__, raw, units="unitless; mm export contract",
                             format_version="OBJ: no encoded revision")

    def test_cmd_f7_format_export_stl(self):
        path, raw = self.export("stl", "stl-export.stl")
        self.cube_mesh(trimesh.load(path, force="mesh", process=False))
        self.assertGreaterEqual(len(raw), 84)
        triangles = int(np.frombuffer(raw[80:84], dtype="<u4")[0])
        self.assertGreater(triangles, 0)
        self.assertEqual(len(raw), 84 + 50 * triangles)
        self.reader_evidence("trimesh", trimesh.__version__, raw, units="unitless; mm export contract",
                             format_version="binary STL; no encoded revision")

    def test_cmd_f7_format_export_3mf(self):
        path, raw = self.export("3mf", "3mf-export.3mf")
        self.cube_mesh(trimesh.load(path, force="mesh", process=False))
        with zipfile.ZipFile(path) as archive:
            model = ET.fromstring(archive.read("3D/3dmodel.model"))
            self.assertEqual(model.attrib["unit"], "millimeter")
            ns = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
            self.assertEqual(model.tag, ns + "model")
            objects = model.findall(ns + "resources/" + ns + "object")
            items = model.findall(ns + "build/" + ns + "item")
            self.assertEqual(len(objects), 1)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].attrib["objectid"], objects[0].attrib["id"])
            self.assertNotIn("transform", items[0].attrib)
        self.reader_evidence("trimesh", trimesh.__version__, raw, units="millimeter", objects=1,
                             build_items=1, format_version="3MF Core namespace 2015/02")

    def test_cmd_f7_format_export_usd_usdz(self):
        path, raw = self.export("usdz", "usd_usdz-export.usdz")
        stage = Usd.Stage.Open(str(path))
        self.assertEqual(UsdGeom.GetStageMetersPerUnit(stage), 0.001)
        meshes = [UsdGeom.Mesh(p) for p in stage.Traverse() if p.IsA(UsdGeom.Mesh)]
        self.assertEqual(len(meshes), 1)
        self.assertEqual(len(list(stage.TraverseAll())), 1)
        mesh, = meshes
        self.assertEqual(stage.GetDefaultPrim(), mesh.GetPrim())
        self.assertEqual(list(mesh.GetFaceVertexCountsAttr().Get()), [3] * 12)
        self.assertEqual(mesh.GetOrientationAttr().Get(), UsdGeom.Tokens.rightHanded)
        points = np.array(mesh.GetPointsAttr().Get())
        faces = np.array(mesh.GetFaceVertexIndicesAttr().Get()).reshape(-1, 3)
        self.assertEqual(points.shape, (8, 3))
        self.cube_points(points, 1)
        self.assertEqual(faces.shape, (12, 3))
        np.testing.assert_array_equal(np.array(UsdGeom.Xformable(mesh).ComputeLocalToWorldTransform(Usd.TimeCode.Default())), np.eye(4))
        self.cube_mesh(trimesh.Trimesh(points, faces, process=False))
        center = points.mean(axis=0)
        for a, b, c in points[faces]:
            self.assertGreater(np.dot(np.cross(b - a, c - a), (a + b + c) / 3 - center), 0)
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            self.assertEqual(archive.namelist(), ["body.usda"])
            self.assertTrue(archive.read("body.usda").startswith(b"#usda 1.0\n"))
        self.reader_evidence("OpenUSD", ".".join(map(str, Usd.GetVersion())), raw, units="mm",
                             scene_nodes=1, vertices=8, faceVertexCounts=[3] * 12, format_version="USDA 1.0 in USDZ")

    def test_cmd_f7_format_open_dxf(self):
        filename = "f7-061/two-entities-dxf-open.dxf"
        raw = self.fixture(filename)
        provenance = json.loads((FIXTURES / "f7-061/provenance.json").read_bytes())
        self.assertEqual(provenance["filename"], Path(filename).name)
        self.assertEqual(provenance["sha256"], LEGAL_HASHES[filename])
        self.assertEqual(provenance["license"], "CC0-1.0")
        self.assertEqual(provenance["author_tool"]["name"], "ezdxf")
        self.assertEqual(provenance["author_tool"]["version"], "1.4.3")
        self.assertEqual(provenance["author_tool"]["license"], "MIT")
        self.assertEqual(provenance["units"], "mm")
        doc = self.dxf(raw, ("LINE", "CIRCLE"))
        self.assertEqual(doc.dxfversion, "AC1015")
        self.assertEqual(provenance["native_version"], doc.dxfversion)
        self.reader_evidence("ezdxf", ezdxf.__version__, raw, units="mm", entities=2, format_version=doc.dxfversion,
                             provenance=provenance)
        route = "/api/exchange/open?filename=two-entities-dxf-open.dxf"
        result = self.request(route, raw)
        self.assertFalse(result["bodies"])
        sketch = result["sketch"]
        self.assertEqual(set(sketch["source_layers"].values()), {"LINE", "CIRCLE"})
        self.assertEqual(len(sketch["lines"]), 1)
        self.assertEqual(len(sketch["circles"]), 1)
        self.assertEqual(self.request("/api/document")["units"], "mm")
        line, = sketch["lines"].values()
        np.testing.assert_allclose([sketch["points"][p] for p in line], [[0, 0], [20, 0]], atol=1e-9, rtol=0)
        circle, = sketch["circles"].values()
        np.testing.assert_allclose(sketch["points"][circle["center"]], [5, 5], atol=1e-9, rtol=0)
        self.assertEqual(circle["r"], 2)
        rejected = self.reject_request(route, b"corrupt DXF")
        self.assertEqual(rejected["code"], "invalid_exchange")
        self.assertEqual(rejected["error"], "DXF import rejected: DXF has a truncated group pair")

    def test_cmd_f7_format_export_dxf(self):
        self.sketch()
        _, raw = self.export("dxf", "two-entities-dxf-export.dxf")
        doc = self.dxf(raw, ("LINE", "CIRCLE"))
        self.assertEqual(doc.dxfversion, "AC1009")
        self.reader_evidence("ezdxf", ezdxf.__version__, raw, units="mm", entities=2, format_version=doc.dxfversion)

    def test_cmd_f7_format_export_sketch_dxf(self):
        sketch = self.sketch()
        _, raw = self.export("sketch-dxf", "two-entities-sketch-dxf-export.dxf", sketch)
        doc = self.dxf(raw, ("LINE", "CIRCLE"))
        self.assertEqual(doc.dxfversion, "AC1009")
        self.reader_evidence("ezdxf", ezdxf.__version__, raw, units="mm", entities=2, layers=["LINE", "CIRCLE"],
                             format_version=doc.dxfversion)

    def saved_insert(self, operation):
        self.request("/api/document/save", {})
        raw = self.backup.read_bytes()
        document = json.loads(raw)
        self.assertEqual(document["units"], "mm")
        node = next(node for node in reversed(document["history"]) if node["op"] == operation)
        return document, node, hashlib.sha256(raw).hexdigest()

    def inserted_dxf(self, filename):
        target = self.root / filename
        F7HTTPTests.request(self, "/api/export", {"format": "dxf", "path": str(target)})
        return target.read_bytes()

    def reject_insert(self, path, body, code, message):
        response = self.reject_request(path, body)
        self.assertEqual(response["code"], code)
        self.assertEqual(response["error"], message)

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_insert_tools_supplier_content_insert_svg(self):
        raw = b'<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><rect id="outline" width="10" height="10"/><circle id="hole" cx="5" cy="5" r="2"/></svg>'
        source = ET.fromstring(raw)
        rect, circle_source = list(source)
        self.assertEqual((float(rect.attrib["width"]), float(rect.attrib["height"]), float(circle_source.attrib["r"])), (10, 10, 2))
        result = self.request("/api/insert/svg", {"name": "fixture.svg", "content": base64.b64encode(raw).decode()})
        document, node, _ = self.saved_insert("insert_svg")
        self.assertEqual(base64.b64decode(node["params"]["source_base64"]), raw)
        reopened = viewer.Session(self.root / "svg-reopened.json")
        reopened.load_document(document)
        sketch = reopened.dag.current_sketch()
        self.assertEqual(len(sketch["lines"]), 4)
        self.assertEqual(len(sketch["circles"]), 1)
        endpoints = []
        for line in sketch["lines"].values():
            endpoints.extend(line["points"] if isinstance(line, dict) else line)
            self.assertEqual(line["source"]["file_sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual((line["source"]["element"], line["source"]["tag"]), ("outline", "rect"))
        self.assertEqual(len(set(endpoints)), 4)
        self.assertTrue(all(endpoints.count(p) == 2 for p in set(endpoints)))
        points = np.array(list(sketch["points"].values()))
        np.testing.assert_allclose(points.max(axis=0) - points.min(axis=0), [10, 10], atol=1e-9, rtol=0)
        circle, = sketch["circles"].values()
        self.assertEqual(circle["source"], {"file_sha256": hashlib.sha256(raw).hexdigest(),
                                           "element": "hole", "tag": "circle"})
        self.assertEqual(circle["r"], 2)
        np.testing.assert_allclose(sketch["points"][circle["center"]], [5, -5], atol=1e-9, rtol=0)
        exported = ezdxf.read(io.StringIO(self.inserted_dxf("insert-svg.dxf").decode()))
        self.assertEqual(exported.units, 4)
        lines = list(exported.modelspace().query("LINE"))
        self.assertEqual(len(exported.modelspace()), 5)
        self.assertEqual(len(lines), 4)
        corners = {(0, 0, 0), (10, 0, 0), (10, -10, 0), (0, -10, 0)}
        np.testing.assert_allclose(sorted(tuple(line.dxf.start) for line in lines), sorted(corners), atol=1e-9, rtol=0)
        np.testing.assert_allclose(sorted(tuple(line.dxf.end) for line in lines), sorted(corners), atol=1e-9, rtol=0)
        for line in lines:
            np.testing.assert_allclose((line.dxf.end - line.dxf.start).magnitude, 10, atol=1e-9, rtol=0)
        exported_circle, = exported.modelspace().query("CIRCLE")
        np.testing.assert_allclose(exported_circle.dxf.center, [5, -5, 0], atol=1e-9, rtol=0)
        self.assertEqual(exported_circle.dxf.radius, 2)
        self.reject_insert("/api/insert/svg", {"name": "broken.svg", "content": base64.b64encode(b"<svg>").decode()},
                           "insert_failed", "no element found: line 1, column 5")

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_insert_tools_supplier_content_insert_dxf(self):
        doc = ezdxf.new("R2010")
        doc.units = 4
        doc.modelspace().add_line((0, 0), (20, 0), dxfattribs={"layer": "CUT"})
        doc.modelspace().add_circle((10, 5), 2, dxfattribs={"layer": "HOLE"})
        stream = io.StringIO()
        doc.write(stream)
        raw = stream.getvalue().encode()
        self.dxf(raw, ("CUT", "HOLE"), (10, 5, 0))
        self.request("/api/insert/dxf", {"name": "fixture.dxf", "content": base64.b64encode(raw).decode()})
        sketch = self.session.dag.current_sketch()
        line, = sketch["lines"].values()
        circle, = sketch["circles"].values()
        a, b = [np.array(sketch["points"][p]) for p in line["points"]]
        self.assertAlmostEqual(np.linalg.norm(b - a), 20)
        self.assertAlmostEqual(2 * math.pi * circle["r"], 4 * math.pi)
        self.assertEqual((line["layer"], circle["layer"]), ("CUT", "HOLE"))
        _, node, _ = self.saved_insert("insert_dxf")
        self.assertEqual(base64.b64decode(node["params"]["source_base64"]), raw)
        self.dxf(self.inserted_dxf("insert-dxf.dxf"), ("CUT", "HOLE"), (10, 5, 0))
        self.reject_insert("/api/insert/dxf", {"name": "broken.dxf", "content": base64.b64encode(b"corrupt").decode()},
                           "insert_failed", "corrupt DXF group codes")

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_insert_tools_supplier_content_insert_mesh(self):
        original = trimesh.Trimesh([[0, 0, 0], [10, 0, 0], [0, 10, 0]], [[0, 1, 2]], process=False)
        manifest = {"author": "original local open-triangle mock", "reader": "trimesh",
                    "reader_version": trimesh.__version__, "fixtures": []}
        for format in ("obj", "stl", "3mf"):
            with self.subTest(format=format):
                raw = original.export(file_type=format)
                if isinstance(raw, str):
                    raw = raw.encode()
                if format == "3mf":
                    package = io.BytesIO()
                    with zipfile.ZipFile(package, "w") as archive:
                        archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/3D/3dmodel.model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
                        archive.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel" Target="/3D/3dmodel.model"/></Relationships>')
                        archive.writestr("3D/3dmodel.model", '<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" unit="millimeter"><resources><object id="1" type="model"><mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/><vertex x="0" y="10" z="0"/></vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object></resources><build><item objectid="1"/></build></model>')
                    raw = package.getvalue()
                independent = trimesh.load(io.BytesIO(raw), file_type=format, force="mesh", process=False)
                self.assertFalse(independent.is_watertight)
                units = "file" if format == "3mf" else "mm"
                route = "/api/mesh/import?" + urlencode({"filename": "open." + format, "units": units, "scale": 1})
                before = copy.deepcopy(self.session.assembly)
                result = self.request(route, raw)
                self.assertEqual(self.session.assembly, before)
                mesh = result["mesh_bodies"][result["imported_mesh_id"]]
                self.assertIn("open_surface", {warning["code"] for warning in mesh["topology_warnings"]})
                self.assertEqual(mesh["selected_units"], units)
                vertices = np.array(mesh["vertices"])
                np.testing.assert_allclose([vertices.min(axis=0), vertices.max(axis=0)], independent.bounds, atol=1e-6, rtol=0)
                _, saved, digest = self.saved_insert("mesh_insert")
                self.assertEqual(saved["id"], result["imported_mesh_id"])
                params = saved["params"]
                self.assertEqual(params["selected_units"], units)
                self.assertEqual(params["scale"], 1)
                persisted = trimesh.Trimesh(params["vertices"], params["triangles"], process=False)
                np.testing.assert_allclose(persisted.bounds, independent.bounds, atol=1e-6, rtol=0)
                np.testing.assert_allclose(persisted.area, independent.area, atol=1e-6, rtol=0)
                self.assertFalse(persisted.is_watertight)
                self.assertEqual(len(persisted.faces), len(independent.faces))
                manifest["fixtures"].append({
                    "filename": "open." + format, "sha256": hashlib.sha256(raw).hexdigest(),
                    "selected_units": units, "source_units": params["source_units"], "scale": params["scale"],
                    "topology_warnings": params["topology_warnings"], "saved_native_sha256": digest,
                    "bounds_mm": persisted.bounds.tolist(), "area_mm2": persisted.area,
                })
                bad = b"v 0 0 0\nf 1 2 99\n" if format == "obj" else raw[:20]
                message = {"obj": "OBJ face position at line 2 is out of range",
                           "stl": "ASCII STL must begin with solid",
                           "3mf": "3MF archive is malformed or truncated"}[format]
                self.reject_insert(route, bad, "invalid_mesh", message)
        target = self.root / "insert-mesh-fixtures.json"
        target.write_text(json.dumps(manifest, sort_keys=True, indent=2))
        self.assertEqual(json.loads(target.read_bytes()), manifest)
        print("MESH FIXTURE MANIFEST " + json.dumps(manifest, sort_keys=True), flush=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
