from __future__ import annotations

import copy
import hashlib
import io
import itertools
import json
import math
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Section
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.Bnd import Bnd_Box
from OCP.GProp import GProp_GProps
from OCP.GeomAbs import GeomAbs_BSplineSurface, GeomAbs_Cylinder
from OCP.BRepTools import BRepTools
from OCP.TopAbs import TopAbs_FACE, TopAbs_VERTEX
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt, gp_Trsf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase1"))
import viewer
import test_f7_ledger_rows as ledger


def translation(x=0, y=0, z=0):
    result = np.eye(4)
    result[:3, 3] = [x, y, z]
    return result


def rotation(axis, degrees):
    result = np.eye(4)
    i, j = ((1, 2), (2, 0), (0, 1))[axis]
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    result[i, i] = result[j, j] = c
    result[i, j], result[j, i] = -s, s
    return result


class QuietHandler(viewer.Handler):
    def log_message(self, *args):
        pass


class F7Round2HTTPFixture(unittest.TestCase):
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
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.saved = Path(directory.name) / "last-saved.cadworkbench.json"
        self.session = viewer.Session(document_backup_path=self.saved)
        active = patch.object(viewer, "SESSION", self.session)
        active.start()
        self.addCleanup(active.stop)
        self.kin("fixture")
        self.request("/api/session/select", {"kind": "face", "id": 0})

    def request(self, path, body, status=200):
        message = Request(self.url + path, data=json.dumps(body).encode(),
                          headers={"Content-Type": "application/json"})
        try:
            with urlopen(message, timeout=30) as response:
                actual, raw = response.status, response.read()
        except HTTPError as error:
            actual, raw = error.code, error.read()
        result = json.loads(raw)
        self.assertEqual(actual, status, result)
        return result

    def kin(self, action, **arguments):
        return self.request("/api/assembly", {"action": "kin_" + action, **arguments})

    def reject(self, action, error, **arguments):
        self.request("/api/document/save", {})
        before_bytes = self.saved.read_bytes()
        before_sha = hashlib.sha256(before_bytes).hexdigest()
        signature = self.session.document_signature()
        assembly = self.session.kinematics
        model, data, stage = assembly.model, assembly.data, assembly.stage
        stage_text = stage.GetRootLayer().ExportToString()
        snapshot = assembly.snapshot()
        q = assembly.q.copy()
        definition = copy.deepcopy(self.session.kinematics.definition())
        dimensions = (self.session.kinematics.model.nq, self.session.kinematics.model.nv)
        points = {cid: self.geometry(cid)["points"] for cid in self.session.kinematics.components}
        result = self.request("/api/assembly", {"action": "kin_" + action, **arguments}, status=400)
        self.assertIs(result["ok"], False)
        self.assertEqual(result["error"], error)
        self.assertIs(self.session.kinematics, assembly)
        self.assertIs(assembly.model, model)
        self.assertIs(assembly.data, data)
        self.assertIs(assembly.stage, stage)
        self.assertEqual(stage.GetRootLayer().ExportToString(), stage_text)
        self.assertEqual(assembly.snapshot(), snapshot)
        np.testing.assert_array_equal(assembly.q, q)
        self.assertEqual(self.session.document_signature(), signature)
        self.assertEqual(self.saved.read_bytes(), before_bytes)
        self.assertEqual(hashlib.sha256(self.saved.read_bytes()).hexdigest(), before_sha)
        self.assertEqual(signature["backup_bytes_sha256"], before_sha)
        self.assertEqual(self.session.kinematics.definition(), definition)
        self.assertEqual((self.session.kinematics.model.nq, self.session.kinematics.model.nv), dimensions)
        for cid, original in points.items():
            np.testing.assert_array_equal(self.geometry(cid)["points"], original)

    def geometry(self, cid="LINK", pose=None):
        body = self.session.kinematics.bodies[cid].raw
        vertices = {}
        explorer = TopExp_Explorer(body, TopAbs_VERTEX)
        while explorer.More():
            vertex = TopoDS.Vertex_s(explorer.Current())
            key = tuple(round(value, 12) for value in BRep_Tool.Pnt_s(vertex).Coord())
            vertices[key] = vertex
            explorer.Next()
        keys = sorted(vertices)
        self.assertEqual(keys, list(itertools.product((0.0, 10.0), repeat=3)))
        if pose is None:
            pose = self.session.kinematics.components[cid]["pose"]
        transform = gp_Trsf()
        transform.SetValues(*np.asarray(pose)[:3].ravel())
        builder = BRepBuilderAPI_Transform(body, transform, True)
        shape = builder.Shape()
        points = np.array([BRep_Tool.Pnt_s(TopoDS.Vertex_s(builder.ModifiedShape(vertices[key]))).Coord()
                           for key in keys])
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape, props)
        self.assertAlmostEqual(props.Mass(), 1000, delta=1e-6)
        box = Bnd_Box()
        BRepBndLib.AddOptimal_s(shape, box, False, False)
        frame = np.eye(4)
        frame[:3, 3] = points[0]
        frame[:3, :3] = np.column_stack([(points[keys.index(axis)] - points[0]) / 10
                                         for axis in ((10, 0, 0), (0, 10, 0), (0, 0, 10))])
        return {"points": points, "centroid": np.array(props.CentreOfMass().Coord()),
                "bbox": np.array(box.Get()).reshape(2, 3), "frame": frame, "shape": shape}

    def assert_geometry(self, expected, cid="LINK", pose=None):
        measured = self.geometry(cid, pose)
        local = np.array(list(itertools.product((0.0, 10.0), repeat=3)))
        points = local @ expected[:3, :3].T + expected[:3, 3]
        np.testing.assert_allclose(measured["points"], points, atol=1e-6, rtol=0)
        np.testing.assert_allclose(measured["centroid"], points.mean(axis=0), atol=1e-6, rtol=0)
        np.testing.assert_allclose(measured["bbox"], [points.min(axis=0), points.max(axis=0)], atol=1e-6, rtol=0)
        return measured

    def joint(self, kind="revolute", parent_origin="base_origin", child_origin="link_origin"):
        self.kin("add_joint", jid="joint", kind=kind, parent="BASE", child="LINK",
                 parent_origin=parent_origin, child_origin=child_origin)


class F7Round2Rows(F7Round2HTTPFixture, ledger.F7ConfigurationLedgerRows):
    def geometry_dof(self, allowed, jid="joint", child="LINK", center=(0, 0, 0)):
        coordinates = dict(self.session.kinematics.joints[jid]["coordinates"])
        baseline = self.geometry(child)["points"]
        columns = []
        for key in coordinates:
            step = math.degrees(1e-4) if key in ("angle", "rx", "ry", "rz") else 1e-4
            samples = []
            for sign in (-1, 1):
                self.kin("set_coordinates", jid=jid, coordinates={**coordinates, key: coordinates[key] + sign * step})
                samples.append(self.geometry(child)["points"])
            scale = 1e-4
            columns.append(((samples[1] - samples[0]) / (2 * scale)).ravel())
        self.kin("set_coordinates", jid=jid, coordinates=coordinates)
        jacobian = np.column_stack(columns)
        self.assertEqual(np.linalg.matrix_rank(jacobian, tol=1e-6), len(allowed))
        for index, label in enumerate(("Tx", "Ty", "Tz", "Rx", "Ry", "Rz")):
            direction = np.eye(3)[index % 3]
            target = (np.tile(direction, (8, 1)) if index < 3 else
                      np.cross(direction, baseline - np.array(center))).ravel()
            target /= np.linalg.norm(target)
            error = np.linalg.norm(target - jacobian @ np.linalg.lstsq(jacobian, target, rcond=None)[0])
            if label in allowed:
                self.assertLessEqual(error, 1e-6, label)
            else:
                self.assertGreater(error, 1e-3, label)

    def fixed_perturbations(self, child="LINK"):
        original = self.geometry(child)
        columns = []
        for index in range(6):
            target = original["frame"].copy()
            if index < 3:
                target[index, 3] += 10
            else:
                target[:3, :3] = rotation(index - 3, 10)[:3, :3] @ target[:3, :3]
            self.reject("move_component", "only a free component can be positioned directly",
                        cid=child, pose=target.tolist())
            columns.append((self.geometry(child)["points"] - original["points"]).ravel())
        self.assertEqual(np.linalg.matrix_rank(np.column_stack(columns), tol=1e-6), 0)

    def grounded_conflict(self, kinds):
        self.kin("fixture")
        for cid in ("BASE", "LINK"):
            self.kin("ground", cid=cid)
        a, b = self.geometry("BASE")["points"][0], self.geometry("LINK")["points"][0]
        self.assertGreater(np.linalg.norm(a - b), 1e-6)
        for kind in kinds:
            self.reject("add_joint", "grounded joint origins conflict", jid="bad", kind=kind,
                        parent="BASE", child="LINK", parent_origin="base_origin", child_origin="link_origin")

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_joint_types_rigid(self):
        self.kin("add_origin", oid="at20", cid="BASE", point=[20, 5, 5])
        self.joint("rigid", parent_origin="at20")
        self.assert_geometry(translation(20, 5, 5))
        self.fixed_perturbations()
        self.grounded_conflict(("rigid",))

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_joint_types_revolute(self):
        self.joint()
        base, link = self.geometry("BASE"), self.assert_geometry(np.eye(4))
        np.testing.assert_allclose(base["points"][0], link["points"][0], atol=1e-6, rtol=0)
        np.testing.assert_allclose(base["frame"][:3, 2], link["frame"][:3, 2], atol=1e-6, rtol=0)
        self.geometry_dof({"Rz"})
        self.reject("add_origin", "zero-length axis", oid="bad", cid="BASE", z=[0, 0, 0])

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_joint_types_slider(self):
        for cid, oid in (("BASE", "px"), ("LINK", "cx")):
            self.kin("add_origin", cid=cid, oid=oid, z=[1, 0, 0])
        self.joint("slider", "px", "cx")
        self.geometry_dof({"Tx"})
        self.kin("set_coordinates", jid="joint", coordinates={"distance": 10})
        self.assert_geometry(translation(10))
        self.reject("add_origin", "zero-length axis", oid="bad", cid="LINK", z=[0, 0, 0])

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_joint_types_cylindrical(self):
        self.joint("cylindrical")
        self.geometry_dof({"Tz", "Rz"})
        for coordinates, expected in (({"slide": 10, "angle": 0}, translation(z=10)),
                                      ({"slide": 0, "angle": 10}, rotation(2, 10))):
            self.kin("set_coordinates", jid="joint", coordinates=coordinates)
            self.assert_geometry(expected)
        self.reject("add_origin", "document contains a non-finite number", oid="bad", cid="BASE", point=[math.inf, 0, 0])

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_joint_types_pin_slot(self):
        self.joint("pin-slot")
        self.geometry_dof({"Tx", "Rz"})
        for coordinates, expected in (({"slide": 10, "angle": 0}, translation(10)),
                                      ({"slide": 0, "angle": 10}, rotation(2, 10))):
            self.kin("set_coordinates", jid="joint", coordinates=coordinates)
            self.assert_geometry(expected)
        self.reject("add_origin", "zero-length axis", oid="bad", cid="LINK", z=[0, 0, 0])
        self.kin("add_origin", oid="deleted", cid="LINK")
        self.kin("delete_origin", oid="deleted")
        self.reject("add_joint", "unknown joint origin 'deleted'", jid="bad", kind="pin-slot",
                    parent="BASE", child="LINK", parent_origin="base_origin", child_origin="deleted")

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_joint_types_planar(self):
        self.kin("unground", cid="BASE")
        self.kin("move_component", cid="BASE", pose=translation(z=-10).tolist())
        self.kin("ground", cid="BASE")
        self.kin("add_origin", oid="plane", cid="BASE", point=[0, 0, 10])
        self.joint("planar", parent_origin="plane")
        self.geometry_dof({"Tx", "Ty", "Rz"})
        for coordinates, expected in (({"slide_x": 10, "slide_y": 0, "angle": 0}, translation(10)),
                                      ({"slide_x": 0, "slide_y": 10, "angle": 0}, translation(y=10)),
                                      ({"slide_x": 0, "slide_y": 0, "angle": 10}, rotation(2, 10))):
            self.kin("set_coordinates", jid="joint", coordinates=coordinates)
            link = self.assert_geometry(expected)
            base = self.assert_geometry(translation(z=-10), "BASE")
            np.testing.assert_allclose(link["points"][[0, 2, 4, 6], 2], 0, atol=1e-6, rtol=0)
            np.testing.assert_allclose(base["points"][[1, 3, 5, 7], 2], 0, atol=1e-6, rtol=0)
            distance = BRepExtrema_DistShapeShape(base["shape"], link["shape"])
            self.assertTrue(distance.IsDone())
            self.assertLessEqual(distance.Value(), 1e-6)
        self.reject("add_origin", "zero-length axis", oid="bad", cid="BASE", z=[0, 0, 0])

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_joint_types_ball(self):
        self.joint("ball")
        self.geometry_dof({"Rx", "Ry", "Rz"})
        for axis, key in enumerate(("rx", "ry", "rz")):
            self.kin("set_coordinates", jid="joint", coordinates={name: 10 if name == key else 0 for name in ("rx", "ry", "rz")})
            link = self.assert_geometry(rotation(axis, 10))
            self.assertLessEqual(np.linalg.norm(link["points"][0] - self.geometry("BASE")["points"][0]), 1e-6)
        self.grounded_conflict(("rigid", "ball"))

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_relationships_and_motion_as_built_joint(self):
        self.kin("add_component", cid="C1", grounded=True)
        self.kin("add_component", cid="C2", pose=translation(15).tolist())
        before = {cid: self.geometry(cid)["points"] for cid in ("C1", "C2")}
        self.kin("as_built", jid="joint", kind="revolute", parent="C1", child="C2", world_origin=np.eye(4).tolist())
        for cid, points in before.items():
            np.testing.assert_array_equal(self.geometry(cid)["points"], points)
        self.geometry_dof({"Rz"}, child="C2")
        self.kin("add_component", cid="DELETED")
        self.kin("delete_component", cid="DELETED")
        self.reject("as_built", "unknown component 'DELETED'", jid="bad", kind="revolute",
                    parent="C1", child="DELETED", world_origin=np.eye(4).tolist())

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_relationships_and_motion_constrain_components(self):
        frames = [np.eye(4) for _ in range(3)]
        frames[0][:3, :3] = [[0, 0, 1], [1, 0, 0], [0, 1, 0]]
        frames[1][:3, :3] = [[0, 1, 0], [0, 0, 1], [1, 0, 0]]
        relations = [{"kind": "plane", "parent_frame": frame.tolist(), "child_frame": frame.tolist(), "distance": gap}
                     for frame, gap in zip(frames, (15, 0, 0))]
        self.reject("constrain_components", "contradictory or unsolved component constraints", rid="bad", parent="BASE", child="LINK",
                    relations=[{**relations[0], "distance": 10}, {**relations[0], "distance": 20}])
        before = self.geometry()["points"]
        self.kin("constrain_components", rid="planes", parent="BASE", child="LINK", relations=relations)
        np.testing.assert_array_equal(self.geometry()["points"], before)

        def residual(pose):
            measured = self.geometry(pose=pose)["frame"]
            errors = []
            for index, gap in enumerate((15, 0, 0)):
                normal = np.eye(3)[index]
                errors.extend(measured[:3, :3] @ normal - normal)
                errors.append(float(normal @ measured[:3, 3]) - gap)
            return np.array(errors)

        baseline = self.geometry()["frame"]
        np.testing.assert_allclose(residual(baseline), 0, atol=1e-6, rtol=0)
        columns = []
        for axis in range(6):
            samples = []
            for sign in (-1, 1):
                perturb = translation(*[sign * 1e-4 if i == axis else 0 for i in range(3)]) if axis < 3 else rotation(axis - 3, sign * math.degrees(1e-4))
                samples.append(residual(baseline @ perturb))
            columns.append((samples[1] - samples[0]) / 2e-4)
            finite = translation(*[10 if i == axis else 0 for i in range(3)]) if axis < 3 else rotation(axis - 3, 10)
            self.assertGreater(np.linalg.norm(residual(baseline @ finite)), 1e-6)
        self.assertEqual(np.linalg.matrix_rank(np.column_stack(columns), tol=1e-6), 6)
        self.fixed_perturbations()

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_relationships_and_motion_joint_origin(self):
        self.kin("add_origin", oid="at20", cid="BASE", point=[20, 5, 5], z=[0, 0, 1])
        self.kin("add_origin", oid="link_at20", cid="LINK", point=[5, 5, 5], z=[0, 0, 1])
        np.testing.assert_allclose(self.geometry()["centroid"], [20, 5, 5], atol=1e-6, rtol=0)
        for oid in ("at20", "link_at20"):
            origin = self.session.kinematics.origins[oid]
            world = self.geometry(origin["component"])["frame"] @ np.array(origin["frame"])
            np.testing.assert_allclose(world[:3, 3], self.geometry()["centroid"], atol=1e-6, rtol=0)
            np.testing.assert_allclose(world[:3, 2], [0, 0, 1], atol=1e-6, rtol=0)
        self.reject("add_origin", "zero-length axis", oid="bad", cid="BASE", x=[0, 0, 1], z=[0, 0, 1])

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_relationships_and_motion_rigid_group(self):
        self.kin("unground", cid="BASE")
        before = {cid: self.geometry(cid)["frame"] for cid in ("BASE", "LINK")}
        self.kin("rigid_group", gid="group", members=["BASE", "LINK"])
        self.kin("move_group", gid="group", translation=[10, 0, 0])
        after = {cid: self.assert_geometry(translation(10) @ frame, cid)["frame"] for cid, frame in before.items()}
        np.testing.assert_allclose(np.linalg.inv(after["BASE"]) @ after["LINK"],
                                   np.linalg.inv(before["BASE"]) @ before["LINK"], atol=1e-6, rtol=0)
        self.fixed_perturbations()
        self.kin("add_component", cid="DELETED")
        self.kin("delete_component", cid="DELETED")
        self.reject("rigid_group", "unknown component 'DELETED'", gid="bad", members=["BASE", "DELETED"])
        self.reject("rigid_group", "a rigid group requires at least two distinct members", gid="bad", members=["BASE", "BASE"])

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_relationships_and_motion_drive_joints(self):
        self.joint()
        self.kin("edit_joint", jid="joint", limits={"angle": [0, 90]})
        frames = self.kin("drive", jid="joint", coordinate="angle", start=0, end=90, steps=2)["frames"]
        for sample, angle in zip(frames, (0, 45, 90)):
            measured = self.assert_geometry(rotation(2, angle), pose=sample["components"]["LINK"]["pose"])
            actual_angle = math.degrees(math.atan2(measured["frame"][1, 0], measured["frame"][0, 0]))
            self.assertAlmostEqual(actual_angle, angle, delta=0.01)
        self.assert_geometry(rotation(2, 90))
        self.reject("drive", "angle is outside its limits", jid="joint", coordinate="angle", start=0, end=120, steps=3)

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_relationships_and_motion_motion_link(self):
        self.joint()
        self.kin("add_component", cid="SECOND", pose=translation(40).tolist())
        self.kin("as_built", jid="second", kind="revolute", parent="BASE", child="SECOND", world_origin=translation(40).tolist())
        self.kin("add_motion_link", lid="link", source="joint", target="second", ratio=-2)
        for source, target in ((30, -60), (-15, 30)):
            self.kin("set_coordinates", jid="joint", coordinates={"angle": source})
            for cid, expected, angle in (("LINK", rotation(2, source), source), ("SECOND", translation(40) @ rotation(2, target), target)):
                frame = self.assert_geometry(expected, cid)["frame"]
                self.assertAlmostEqual(math.degrees(math.atan2(frame[1, 0], frame[0, 0])), angle, delta=0.01)
        for cid, jid in (("R1", "rigid1"), ("R2", "rigid2")):
            self.kin("add_component", cid=cid)
            self.kin("as_built", jid=jid, kind="rigid", parent="BASE", child=cid, world_origin=np.eye(4).tolist())
        self.reject("add_motion_link", "joint is rigid, locked, or suppressed", lid="bad", source="rigid1", target="rigid2", ratio=-2)

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_relationships_and_motion_joint_limits(self):
        self.joint()
        self.kin("edit_joint", jid="joint", limits={"angle": [-30, 60]})
        self.kin("add_component", cid="SLIDE", pose=translation(40).tolist())
        self.kin("as_built", jid="slider", kind="slider", parent="BASE", child="SLIDE", world_origin=translation(40).tolist())
        self.kin("edit_joint", jid="slider", limits={"distance": [0, 50]})
        for angle in (-30, 60):
            self.kin("set_coordinates", jid="joint", coordinates={"angle": angle})
            self.assert_geometry(rotation(2, angle))
        for distance in (0, 50):
            self.kin("set_coordinates", jid="slider", coordinates={"distance": distance})
            self.assert_geometry(translation(40, 0, distance), "SLIDE")
        for jid, key, values in (("joint", "angle", (-31, 61)), ("slider", "distance", (-1, 51))):
            for value in values:
                self.reject("set_coordinates", f"{key} is outside its limits", jid=jid, coordinates={key: value})
        for jid, key, bounds in (("joint", "angle", [60, -30]), ("slider", "distance", [50, 0])):
            self.reject("edit_joint", "invalid limits or current pose outside interval", jid=jid, limits={key: bounds})

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_assembly_relationships_and_motion_lock_suppress_edit_animate(self):
        self.joint()
        initial = self.geometry()["points"]
        self.kin("lock_joint", jid="joint")
        self.fixed_perturbations()
        self.kin("lock_joint", jid="joint", locked=False)
        self.kin("suppress_joint", jid="joint")
        baseline = self.geometry()["frame"]
        columns = []
        for index in range(6):
            delta = translation(*[10 if axis == index else 0 for axis in range(3)]) if index < 3 else rotation(index - 3, 10)
            self.kin("move_component", cid="LINK", pose=(baseline @ delta).tolist())
            measured = self.assert_geometry(baseline @ delta)
            columns.append((measured["points"] - initial).ravel())
            self.kin("move_component", cid="LINK", pose=baseline.tolist())
        self.assertEqual(np.linalg.matrix_rank(np.column_stack(columns), tol=1e-6), 6)
        edit_start = self.assert_geometry(baseline)["points"]
        self.kin("edit_joint", jid="joint", limits={"angle": [-30, 60]})
        np.testing.assert_array_equal(self.geometry()["points"], edit_start)
        self.reject("lock_joint", "suppression and locking are mutually exclusive", jid="joint")
        self.reject("drive", "joint is rigid, locked, or suppressed", jid="joint", coordinate="angle", start=0, end=45)
        operations = [{"action": "lock_joint", "jid": "joint"},
                      {"action": "drive", "jid": "joint", "coordinate": "angle", "start": 0, "end": 45, "steps": 1}]
        self.reject("transaction", "joint 'joint' is suppressed; cannot be locked or driven", operations=operations)
        self.kin("suppress_joint", jid="joint", suppressed=False)
        assembly = self.session.kinematics
        lock = viewer._kinematics.Assembly.lock_joint
        applied = []

        def observe_lock(candidate, **arguments):
            result = lock(candidate, **arguments)
            applied.append((candidate is not assembly, candidate.joints["joint"]["locked"]))
            return result

        with patch.object(viewer._kinematics.Assembly, "lock_joint", new=observe_lock):
            self.reject("transaction", "joint is rigid, locked, or suppressed", operations=operations)
        self.assertEqual(applied, [(True, True)])
        self.assertFalse(self.session.kinematics.joints["joint"]["locked"])
        for invalid in ([], None):
            self.reject("transaction", "transaction requires 1..100 operations", operations=invalid)
        self.reject("transaction", "unsupported transaction action 'fixture'", operations=[{"action": "fixture"}])
        self.reject("transaction", "transaction operations must be objects", operations=[None])
        animation_start = self.geometry()["points"]
        frames = self.kin("animate", jid="joint", coordinate="angle", start=0, end=45, steps=1, restore=True)["frames"]
        for sample, angle in zip(frames, (0, 45)):
            self.assert_geometry(rotation(2, angle), pose=sample["components"]["LINK"]["pose"])
        np.testing.assert_array_equal(self.geometry()["points"], animation_start)
        result = self.kin("transaction", operations=[
            {"action": "edit_joint", "jid": "joint", "limits": {"angle": [-45, 60]}},
            {"action": "drive", "jid": "joint", "coordinate": "angle", "start": 0, "end": 45, "steps": 1}])
        self.assertEqual(len(result["result"]), 2)
        self.assertEqual(self.session.kinematics.joints["joint"]["limits"]["angle"], [-45, 60])
        self.assert_geometry(rotation(2, 45))


    def open_fixture(self, fixture):
        self.request("/api/document/open", {"document": fixture.save_document()})

    def native_bytes(self):
        bodies = {"body:" + key: body for key, body in self.session.dag.bodies.items()}
        bodies.update({"component:" + key: body for key, body in self.session.component_bodies.items()})
        result = {}
        for key, body in bodies.items():
            stream = io.BytesIO()
            BRepTools.Write_s(self.session.dag.safe._as_occt(body).raw, stream)
            result[key] = stream.getvalue()
        return result

    def reject_request(self, path, body, error=None):
        self.request("/api/document/save", {})
        saved = self.saved.read_bytes()
        digest = hashlib.sha256(saved).hexdigest()
        before = self.session.document_signature()
        native = self.native_bytes()
        selected = copy.deepcopy(self.session.filtered_selection)
        filters = copy.deepcopy(self.session.selection_filter_payload())
        assembly = self.session.assembly.snapshot() if self.session.assembly else None
        result = self.request(path, body, status=400)
        self.assertIs(result["ok"], False)
        self.assertTrue(result["error"])
        if error is not None:
            self.assertEqual(result["error"], error)
        self.assertEqual(self.session.document_signature(), before)
        self.assertEqual(before["backup_bytes_sha256"], digest)
        self.assertEqual(self.saved.read_bytes(), saved)
        self.assertEqual(hashlib.sha256(self.saved.read_bytes()).hexdigest(), digest)
        self.assertEqual(self.native_bytes(), native)
        self.assertEqual(self.session.filtered_selection, selected)
        self.assertEqual(self.session.selection_filter_payload(), filters)
        self.assertEqual(self.session.assembly.snapshot() if self.session.assembly else None, assembly)
        return result

    def configuration_views(self):
        configurations = self.session.dag.configurations()
        result = {}
        for ident in configurations["ids"]:
            self.params("activate_configuration", id=ident)
            result[ident] = {}
            for body_id in self.session.dag.bodies:
                bounds, volume, cylinders = self.native(body_id)
                result[ident][body_id] = [*bounds, volume, *sorted(c.Radius() for c in cylinders)]
        self.params("activate_configuration", id=configurations["active_id"])
        return result

    def configuration_row(self, method):
        self.open_fixture(viewer.Session())
        original_reject = self.reject_request

        def reject(path, body):
            views = self.configuration_views()
            result = original_reject(path, body)
            action = body["action"]
            if action == "configure_aspects":
                expected = ("unknown material 'MAT99'" if "material_id" in body["value"]
                            else "unknown theme UnknownPhysical/STEEL")
                self.assertEqual(result["error"], expected)
            elif body["kind"] == "feature":
                self.assertRegex(result["error"], "fillet|command not done")
            else:
                self.assertRegex(result["error"], "expression|numeric")
            after = self.configuration_views()
            self.assertEqual(after.keys(), views.keys())
            for ident, bodies in views.items():
                self.assertEqual(after[ident].keys(), bodies.keys())
                for key, measurements in bodies.items():
                    np.testing.assert_allclose(after[ident][key], measurements, atol=1e-6, rtol=0)

        with patch.object(self, "reject_request", side_effect=reject):
            method(self)

    def test_cmd_hi_cmdp_hi_sheet_metal_parameters_timeline_configurations_configure_feature_parameters(self):
        self.configuration_row(ledger.F7ConfigurationLedgerRows.test_cmd_hi_cmdp_hi_sheet_metal_parameters_timeline_configurations_configure_feature_parameters)

    def test_cmd_hi_cmdp_hi_sheet_metal_parameters_timeline_configurations_configure_suppression_visibility_material_appearance_rules_properties(self):
        self.configuration_row(ledger.F7ConfigurationLedgerRows.test_cmd_hi_cmdp_hi_sheet_metal_parameters_timeline_configurations_configure_suppression_visibility_material_appearance_rules_properties)

    def test_cmd_hi_cmdp_hi_sheet_metal_parameters_timeline_configurations_configure_user_parameters(self):
        self.configuration_row(ledger.F7ConfigurationLedgerRows.test_cmd_hi_cmdp_hi_sheet_metal_parameters_timeline_configurations_configure_user_parameters)

    def test_cmd_hi_cmdp_hi_sheet_metal_parameters_timeline_configurations_theme_tables(self):
        self.configuration_row(ledger.F7ConfigurationLedgerRows.test_cmd_hi_cmdp_hi_sheet_metal_parameters_timeline_configurations_theme_tables)

    def link_fixture(self):
        source = viewer.Session()
        source.set_document_name("DOC-PART-A")
        body = source.apply("box")["active_body_id"]
        source.assembly_action("publish_link_source")
        target = viewer.Session()
        target.apply("box", {"length": 5})
        target.capture_component({"id": "ROOT"})
        target.capture_component({"id": "C1", "parent": "ROOT", "kind": "fixed", "origin": [5, 0, 0]})
        self.open_fixture(target)
        return {"id": "C2", "source": source.save_document(), "body_id": body, "origin": [20, 0, 0]}

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_components_and_hierarchy_external_component(self):
        data = self.link_fixture()
        root = self.saved.parent
        outside = tempfile.TemporaryDirectory(prefix=root.name + "-outside-", dir=root.parent)
        self.addCleanup(outside.cleanup)
        raw = json.dumps(data["source"]).encode()
        outside_path = Path(outside.name) / "outside.cadworkbench.json"
        outside_path.write_bytes(raw)
        escaped_link = root / "escaped.cadworkbench"
        escaped_link.symlink_to(outside_path)
        corrupt = root / "corrupt.cadworkbench"
        corrupt.write_bytes(b"CONFIDENTIAL_CORRUPT_SOURCE_CONTENT")
        bad_integrity = root / "bad-integrity.cadworkbench"
        changed = copy.deepcopy(data["source"])
        changed["name"] = "CONFIDENTIAL_INTEGRITY_CONTENT"
        bad_integrity.write_bytes(json.dumps(changed).encode())
        bad_history = root / "bad-history.cadworkbench"
        changed["history"][0]["op"] = "CONFIDENTIAL_HISTORY_CONTENT"
        changed["integrity"]["digest"] = viewer._document_content_digest(changed)
        bad_history.write_bytes(json.dumps(changed).encode())
        oversized = root / "oversized.cadworkbench"
        with oversized.open("wb") as source:
            source.truncate(viewer.MAX_DOCUMENT_BYTES + 1)
        directory = root / "directory.cadworkbench"
        directory.mkdir()
        invalid = [
            ("DOC-MISSING", None), ("missing.cadworkbench", None), ("", None), (None, None),
            (os.path.relpath(outside_path, root), outside_path), (str(outside_path), outside_path),
            (str(escaped_link), outside_path), (str(corrupt), corrupt),
            (str(bad_integrity), bad_integrity), (str(bad_history), bad_history),
            (str(oversized), None), (str(directory), None),
        ]
        for suffix in (".txt", ".json"):
            path = root / ("non-workbench" + suffix)
            path.write_bytes(raw)
            invalid.append((str(path), path))
        if hasattr(os, "mkfifo"):
            fifo = root / "pipe.cadworkbench"
            os.mkfifo(fifo)
            invalid.append((str(fifo), None))
        for reference, path in invalid:
            with self.subTest(source=reference):
                contents = path.read_bytes() if path else None
                result = self.reject_request("/api/assembly", {
                    "action": "external_component", **data, "source": reference},
                    f"external source {reference!r} could not be resolved")
                self.assertEqual(result["code"], "external_source_unresolved")
                if contents:
                    self.assertNotIn(contents.decode(), result["error"])
                    self.assertEqual(path.read_bytes(), contents)
                for marker in ("CONFIDENTIAL_CORRUPT_SOURCE_CONTENT", "CONFIDENTIAL_INTEGRITY_CONTENT",
                               "CONFIDENTIAL_HISTORY_CONTENT"):
                    self.assertNotIn(marker, result["error"])
                self.assertNotIn("C2", self.session.components)
        for index, filename in enumerate(("published-source.cadworkbench.json", "source.cadworkbench",
                                           "SOURCE.CADWORKBENCH.JSON")):
            path = root / filename
            path.write_bytes(raw)
            ident = "C2" if index == 0 else f"C_EXTENSION_{index}"
            reference = filename if index != 1 else str(path)
            self.request("/api/assembly", {"action": "external_component", **data,
                                           "id": ident, "source": reference})
            self.assertEqual(self.session.components[ident]["external"]["source_id"], data["source"]["link_source_id"])
            self.assertEqual(path.read_bytes(), raw)
            props = GProp_GProps()
            BRepGProp.VolumeProperties_s(self.session.component_bodies[ident].raw, props)
            self.assertAlmostEqual(props.Mass(), 1000, delta=1e-6)

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_components_and_hierarchy_insert_component(self):
        data = self.link_fixture()
        data.update(id="C_NEW", origin=[math.inf, 0, 0])
        self.reject_request("/api/assembly", {"action": "insert_component", **data},
                            "placement coordinate must be finite")
        self.assertNotIn("C_NEW", self.session.components)

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_components_and_hierarchy_insert_derive(self):
        data = self.link_fixture()
        data.update(id="Derived", parent="C1", body_id=None, origin=[30, 0, 0])
        self.reject_request("/api/assembly", {"action": "insert_derive", **data},
                            "select a source solid body to derive")
        self.assertNotIn("Derived", self.session.components)

    def selection_fixture(self):
        fixture = viewer.Session()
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
        self.open_fixture(fixture)

    def select_filtered(self, kind, identities):
        self.selection_fixture()
        self.request("/api/selection/filters", {"enabled_kinds": [kind], "select_through": False})
        before = self.session.document_signature()
        native = self.native_bytes()
        assembly = self.session.assembly.snapshot()
        for ident in identities:
            with patch.object(self.session.assembly, "fk", side_effect=AssertionError("selection recomputed FK")):
                result = self.request("/api/selection/pick", {"kind": kind, "id": ident})["selection"]
            self.assertEqual((result["kind"], result["id"]), (kind, ident))
            self.assertEqual(self.session.document_signature(), before)
            self.assertEqual(self.native_bytes(), native)
            self.assertEqual(self.session.assembly.snapshot(), assembly)
            if kind == "joint_origin":
                np.testing.assert_array_equal(result["xyz"], [10 if ident == "JO_A" else 20, 0, 0])
        bad = self.mesh_face if kind == "component" else "JO99" if kind == "joint_origin" else "C_BASE"
        result = self.reject_request("/api/selection/pick", {"kind": kind, "id": bad}, "entity_not_found")
        self.assertEqual(result["reason"], "entity_not_found")

    def test_cmd_cv_cmdp_cv_construction_and_selection_selection_filters_components(self):
        self.select_filtered("component", ["C_LINK"])

    def test_cmd_cv_cmdp_cv_construction_and_selection_selection_filters_joint_origins(self):
        self.select_filtered("joint_origin", ["JO_A", "JO_B"])

    def test_cmd_cv_cmdp_cv_construction_and_selection_selection_filters_joints(self):
        self.select_filtered("joint", ["J_REV"])

    def test_cmd_as_assemblies_inspection_exchange_contact_sets(self):
        self.assert_geometry(translation(15))
        self.kin("add_contact_set", pairs=[["BASE", "LINK"]])
        base = self.geometry("BASE")["shape"]
        for requested in (10, 5):
            result = self.kin("move_component", cid="LINK", pose=translation(requested).tolist())
            link = self.assert_geometry(translation(10))["shape"]
            gap = BRepExtrema_DistShapeShape(base, link)
            self.assertTrue(gap.IsDone())
            self.assertLessEqual(gap.Value(), 1e-6)
            intersection = BRepAlgoAPI_Common(base, link)
            self.assertTrue(intersection.IsDone())
            props = GProp_GProps()
            BRepGProp.VolumeProperties_s(intersection.Shape(), props)
            self.assertLessEqual(abs(props.Mass()), 1e-9)
            self.assertTrue({"forces", "stress", "fea", "analysis_results"}.isdisjoint(result))
        self.reject("add_contact_set", "unknown component 'C99'", pairs=[["BASE", "C99"]])

    def thread_sections(self, shape, angle):
        radial = np.array([math.cos(angle), math.sin(angle), 0])
        section = BRepAlgoAPI_Section(shape, gp_Pln(gp_Pnt(5, 5, 0), gp_Dir(-radial[1], radial[0], 0)))
        self.assertTrue(section.IsDone())
        points = []
        vertices = TopExp_Explorer(section.Shape(), TopAbs_VERTEX)
        while vertices.More():
            point = np.array(BRep_Tool.Pnt_s(TopoDS.Vertex_s(vertices.Current())).Coord())
            row = (point[2], np.dot(point - [5, 5, 0], radial))
            if row[1] > 1e-4 and not any(np.linalg.norm(np.array(row) - other) < 1e-6 for other in points):
                points.append(row)
            vertices.Next()
        points.sort()
        self.assertAlmostEqual(max(row[1] for row in points) * 2, 6, delta=2e-4)
        roots = [row[0] for index, row in enumerate(points[1:-1], 1)
                 if row[1] < min(points[index - 1][1], points[index + 1][1]) - 1e-4
                 and 1e-4 < row[0] < 8 - 1e-4]
        self.assertEqual(len(roots), 8)
        np.testing.assert_allclose(np.diff(roots), [1] * 7, atol=2e-4, rtol=0)
        return roots

    def cylinder_axes(self, shape):
        result = []
        faces = TopExp_Explorer(shape, TopAbs_FACE)
        spline_count = 0
        while faces.More():
            surface = BRepAdaptor_Surface(TopoDS.Face_s(faces.Current()))
            if surface.GetType() == GeomAbs_Cylinder:
                result.append(surface.Cylinder())
            spline_count += surface.GetType() == GeomAbs_BSplineSurface
            faces.Next()
        return result, spline_count

    def test_cmd_as_cmdp_as_assemblies_inspection_exchange_inspect_and_measure_fastener_stack_analysis(self):
        bolt = viewer.Session()
        bolt.apply("cylinder", {"radius": 3, "height": 8, "origin": [5, 5, 0]})
        self.open_fixture(bolt)
        surface = next(row for row in self.session.dag.mesh["face_surfaces"] if row["kind"] == "cylinder")
        self.request("/api/session/select", {"kind": "face", "id": surface["id"],
                                           "body_id": self.session.dag.active_body_id, "point": [8, 5, 4]})
        self.apply("thread", designation="M6x1", pitch=1, fit_class="6g", mode="modeled", full_length=True)
        self.request("/api/assembly", {"action": "capture_component", "id": "M6"})
        for ident, thickness, offset in (("P1", 2, 0), ("P2", 3, 2), ("W", 1, 5), ("OVER", 3, 1)):
            plate = viewer.Session()
            plate.apply("box", {"height": thickness})
            plate.apply("hole", {"origin": [5, 5, -1], "diameter": 6.5, "depth": thickness + 2})
            plate.assembly_action("publish_link_source")
            self.request("/api/assembly", {"action": "insert_component", "id": ident, "parent": "M6",
                                           "origin": [0, 0, offset], "source": plate.save_document(),
                                           "body_id": plate.dag.active_body_id})
        shape = self.session.component_bodies["M6"].raw
        bolt_bounds = Bnd_Box()
        BRepBndLib.AddOptimal_s(shape, bolt_bounds, False, False)
        bolt_length = bolt_bounds.Get()[5] - bolt_bounds.Get()[2]
        self.assertAlmostEqual(bolt_length, 8, delta=1e-6)
        cylinders, splines = self.cylinder_axes(shape)
        self.assertGreater(splines, 0)
        self.assertTrue(cylinders)
        for cylinder in cylinders:
            self.assertAlmostEqual(2 * cylinder.Radius(), 6, delta=1e-6)
        roots = [self.thread_sections(shape, angle) for angle in (0, math.pi / 2)]
        np.testing.assert_allclose(np.array(roots[1]) - roots[0], [0.25] * 8, atol=2e-4, rtol=0)
        axis = cylinders[0].Axis()
        direction = np.array(axis.Direction().Coord())
        location = np.array(axis.Location().Coord())
        stack_length = 0
        for ident, thickness in (("P1", 2), ("P2", 3), ("W", 1)):
            body = self.session.dag.safe.transform_native_solid(
                self.session.component_bodies[ident], self.session.assembly.parts[ident].xform)
            bounds = Bnd_Box()
            BRepBndLib.AddOptimal_s(body.raw, bounds, False, False)
            self.assertAlmostEqual(bounds.Get()[5] - bounds.Get()[2], thickness, delta=1e-6)
            stack_length += bounds.Get()[5] - bounds.Get()[2]
            bores, _ = self.cylinder_axes(body.raw)
            self.assertEqual(len(bores), 1)
            bore = bores[0]
            self.assertAlmostEqual(2 * bore.Radius(), 6.5, delta=1e-6)
            self.assertLessEqual(np.linalg.norm(np.cross(direction, bore.Axis().Direction().Coord())), 1e-6)
            self.assertLessEqual(np.linalg.norm(np.cross(direction,
                np.array(bore.Axis().Location().Coord()) - location)), 1e-6)
        self.assertAlmostEqual(stack_length, 6, delta=1e-6)
        self.assertAlmostEqual(bolt_length - stack_length, 2, delta=1e-6)
        data = {"action": "fastener_stack", "bolt": "M6", "diameter_mm": 6, "layers": ["W", "P2", "P1"]}
        report = self.request("/api/assembly", data)["fastener_stack"]
        self.assertEqual([row["id"] for row in report["layers"]], ["P1", "P2", "W"])
        np.testing.assert_allclose([row["thickness_mm"] for row in report["layers"]], [2, 3, 1], atol=1e-6, rtol=0)
        self.assertAlmostEqual(report["thickness_mm"], 6, delta=1e-6)
        self.assertAlmostEqual(report["exposed_mm"], 2, delta=1e-6)
        self.assertIs(report["coaxial"], True)
        for layers in (["P1", "W"], ["P1", "OVER", "W"]):
            self.reject_request("/api/assembly", {**data, "layers": layers},
                                "stack has missing or overlapping thickness layers")


class F7KinTransactionRegression(F7Round2HTTPFixture):
    def setUp(self):
        super().setUp()
        self.joint()

    def test_exactly_100_operations_accepted(self):
        operations = [
            {"action": "drive", "jid": "joint", "coordinate": "angle",
             "start": angle, "end": angle + 1, "steps": 1}
            for angle in range(100)
        ]
        result = self.kin("transaction", operations=operations)
        self.assertEqual(len(result["result"]), 100)
        for angle, frames in enumerate(result["result"]):
            self.assertEqual(len(frames), 2)
            for frame, expected in zip(frames, (angle, angle + 1)):
                self.assert_geometry(rotation(2, expected), pose=frame["components"]["LINK"]["pose"])
        self.assertEqual(self.session.kinematics.joints["joint"]["coordinates"]["angle"], 100)
        self.assert_geometry(rotation(2, 100))

    def test_101_operations_rejected(self):
        operation = {"action": "edit_joint", "jid": "joint", "limits": {"angle": [-30, 60]}}
        self.reject("transaction", "transaction requires 1..100 operations", operations=[operation] * 101)

    def test_empty_operations_rejected(self):
        self.reject("transaction", "transaction requires 1..100 operations", operations=[])

    def test_nested_transaction_rejected(self):
        for action in ("transaction", "kin_transaction"):
            with self.subTest(action=action):
                self.reject("transaction", f"unsupported transaction action {action!r}", operations=[
                    {"action": action, "operations": [
                        {"action": "lock_joint", "jid": "joint"}
                    ]}
                ])

    def test_disallowed_operation_rejected(self):
        self.reject("transaction", "unsupported transaction action 'add_component'", operations=[
            {"action": "add_component", "cid": "C99"}
        ])


if __name__ == "__main__":
    unittest.main()
