from __future__ import annotations

import copy
import hashlib
import json
import math
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viewer
from viewer import HistoryReplayError, Session


class NativeBrepAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.backup = Path(self.directory.name) / "last-saved.cadworkbench.json"
        self.session = Session(document_backup_path=self.backup)
        self.session.dag.load_definitions([])

    def create(self, op, **params):
        result = self.session.apply(op, params)
        self.assertTrue(result["ok"], result.get("error"))
        ident = self.session.dag.active_body_id
        self.assertEqual(self.session.dag.body.backend, "occt")
        self.assertTrue(self.session.dag.body.is_manifold_solid())
        return ident

    def close(self, actual, expected):
        self.assertAlmostEqual(actual, expected, delta=max(1e-6, abs(expected) * 1e-6))

    def volume(self, expected, ident=None):
        body = self.session.dag.bodies[ident or self.session.dag.active_body_id]
        self.close(body.volume(), expected)

    def bbox(self, lo, hi, ident=None):
        body = self.session.dag.bodies[ident or self.session.dag.active_body_id]
        for actual, expected in zip(sum(body.bounding_box(), ()), tuple(lo) + tuple(hi)):
            self.close(actual, expected)

    def signature(self, session=None):
        session = session or self.session
        return {
            "document": session.save_document(),
            "selection": copy.deepcopy(session.dag.selection),
            "active": session.dag.active_body_id,
            "components": session.payload()["body_components"],
            "geometry": {
                ident: (body.backend, body.volume(), body.bounding_box(), body.face_count(),
                        copy.deepcopy(session.dag.body_meshes[ident]))
                for ident, body in session.dag.bodies.items()
            },
        }

    def rejected(self, operation):
        self.session.select("face", 0, self.session.dag.active_body_id)
        self.session.save_document_to_backup()
        before = self.signature()
        digest = hashlib.sha256(self.backup.read_bytes()).hexdigest()
        try:
            result = operation()
        except (HistoryReplayError, ValueError, viewer._hist._sketch.SolverError):
            pass
        else:
            self.assertIsInstance(result, dict)
            self.assertFalse(result.get("ok", True), result)
        self.assertEqual(self.signature(), before)
        self.assertEqual(hashlib.sha256(self.backup.read_bytes()).hexdigest(), digest)

    def roundtrip(self):
        self.session.replay()
        raw = self.session.save_document_to_backup()
        expected = self.signature()
        reopened = Session(document_backup_path=Path(self.directory.name) / "reopened.json")
        reopened.load_document(json.loads(raw))
        reopened.replay()
        actual = self.signature(reopened)
        self.assertEqual(actual["components"], expected["components"])
        self.assertEqual(set(actual["geometry"]), set(expected["geometry"]))
        self.assertEqual(actual["document"]["history"], expected["document"]["history"])
        for ident, values in expected["geometry"].items():
            other = actual["geometry"][ident]
            self.assertEqual(other[0], "occt")
            self.close(other[1], values[1])
            self.assertEqual(other[3], values[3])
            for a, b in zip(sum(other[2], ()), sum(values[2], ())):
                self.close(a, b)

    def face_at(self, ident, z):
        frames = self.session.dag.body_meshes[ident]["face_frames"]
        matches = [f for f in frames if abs(f["centroid"][2] - z) < 1e-6 and abs(f["normal"][2]) > .999]
        self.assertTrue(matches)
        return matches[0]["id"]

    def test_box(self):
        ident = self.create("box", length=10, width=20, height=30)
        self.volume(6000)
        self.bbox([0, 0, 0], [10, 20, 30])
        self.assertEqual(self.session.dag.body.face_count(), 6)
        self.rejected(lambda: self.session.apply("box", {"length": 0}))
        self.rejected(lambda: self.session.edit(ident, {"height": 0}))
        self.roundtrip()

    def test_cylinder(self):
        self.create("cylinder", radius=5, height=10)
        self.volume(250 * math.pi)
        self.bbox([-5, -5, 0], [5, 5, 10])
        self.rejected(lambda: self.session.apply("cylinder", {"radius": 0}))
        self.roundtrip()

    def test_sphere(self):
        self.create("sphere", radius=5)
        self.volume(500 * math.pi / 3)
        face = TopoDS.Face_s(TopExp_Explorer(self.session.dag.body.raw, TopAbs_FACE).Current())
        surface = BRepAdaptor_Surface(face)
        for u, v in [(0, 0), (.5, .5), (2, -.5), (3, 1)]:
            point = surface.Value(u, v)
            self.close(math.sqrt(point.X() ** 2 + point.Y() ** 2 + point.Z() ** 2), 5)
        self.rejected(lambda: self.session.apply("sphere", {"radius": -1}))
        self.roundtrip()

    def test_torus(self):
        self.create("torus", major_radius=10, minor_radius=2)
        self.volume(80 * math.pi ** 2)
        face = TopoDS.Face_s(TopExp_Explorer(self.session.dag.body.raw, TopAbs_FACE).Current())
        surface = BRepAdaptor_Surface(face)
        for v, radius in [(0, 12), (math.pi, 8)]:
            point = surface.Value(.7, v)
            self.close(math.hypot(point.X(), point.Y()), radius)
        self.rejected(lambda: self.session.apply("torus", {"minor_radius": 10, "major_radius": 10}))
        self.roundtrip()

    def test_extrude_downstream_width_edit(self):
        self.create("native_extrude")
        self.volume(1000)
        self.bbox([0, 0, 0], [10, 10, 10])
        self.assertEqual(len(self.session.dag.bodies), 1)
        self.rejected(lambda: self.session.apply("native_extrude", {"profile": [[0, 0], [10, 0], [10, 10]]}))
        self.roundtrip()
        sketch = viewer._hist._sketch.rectangle(0, 0, 10, 10, plane=self.session.dag.safe.work_plane("xy"))
        sketch["parameters"] = {"width": "10"}
        for constraint in sketch["constraints"]:
            if constraint["id"] == "c_w":
                constraint["expression"] = "width"
        viewer._hist._sketch.add_constraint(sketch, "fix", a="p0", target=[0, 0])
        self.create("sketch", **sketch)
        self.create("sketch_extrude", distance=10)
        extrude_id = self.session.dag.active_body_id
        self.volume(1000)
        tool = self.create("box", origin=[0, 5, 0], length=30, width=5, height=10, new_body=True)
        self.create("combine", operation="difference", target_body_id=extrude_id, tool_body_ids=[tool], keep_tools=False)
        self.volume(500)
        result = self.session.sketch_action("set_parameter", {"name": "width", "expression": "20"})
        self.assertTrue(result["ok"], result.get("error"))
        self.assertIn(extrude_id, self.session.dag.order)
        self.volume(1000)
        saved = self.session.save_document()
        control = Session()
        definitions = saved["history"][:next(i for i, node in enumerate(saved["history"]) if node["id"] == extrude_id) + 1]
        control.dag.load_definitions(definitions)
        self.close(control.dag.body.volume(), 2000)
        for actual, expected in zip(sum(control.dag.body.bounding_box(), ()), (0, 0, 0, 20, 10, 10)):
            self.close(actual, expected)
        self.rejected(lambda: self.session.sketch_action("set_parameter", {"name": "width", "expression": "0"}))
        with patch.object(self.session.dag.safe, "extrude_contour", side_effect=RuntimeError("injected kernel failure")):
            self.rejected(lambda: self.session.sketch_action("set_parameter", {"name": "width", "expression": "21"}))
        self.roundtrip()

    def test_revolve(self):
        self.create("revolve", inner=10, outer=20, height=10)
        self.volume(3000 * math.pi)
        self.bbox([-20, -20, 0], [20, 20, 10])
        self.rejected(lambda: self.session.apply("revolve", {"inner": -10, "outer": 20}))
        self.roundtrip()

    def boolean_pair(self, operation):
        target = self.create("box")
        tool = self.create("box", origin=[5, 0, 0], new_body=True)
        self.create("combine", operation=operation, target_body_id=target, tool_body_ids=[tool], keep_tools=False)
        return target, tool

    def test_join(self):
        target, tool = self.boolean_pair("union")
        self.volume(1500)
        self.bbox([0, 0, 0], [15, 10, 10])
        self.assertEqual(len(self.session.dag.bodies), 1)
        self.rejected(lambda: self.session.apply("combine", {"operation": "union", "target_body_id": target,
                                                           "tool_body_ids": ["face-0"], "keep_tools": False}))
        self.roundtrip()

    def test_cut(self):
        self.boolean_pair("difference")
        self.volume(500)
        self.bbox([0, 0, 0], [5, 10, 10])
        self.rejected(lambda: self.session.apply("combine", {"operation": "difference", "keep_tools": False}))
        self.roundtrip()

    def test_intersect(self):
        target, tool = self.boolean_pair("intersection")
        self.volume(500)
        self.bbox([5, 0, 0], [10, 10, 10])
        far = self.create("box", origin=[20, 0, 0], new_body=True)
        self.rejected(lambda: self.session.apply("combine", {"operation": "intersection", "target_body_id": target,
                                                           "tool_body_ids": [far], "keep_tools": False}))
        self.roundtrip()

    def test_new_body_new_component(self):
        first = self.create("native_extrude", output_mode="new_body")
        self.volume(1000)
        self.assertEqual(self.session.payload()["body_components"][first], "root")
        component = self.create("native_extrude", output_mode="new_component")
        self.volume(1000)
        following = self.create("native_extrude", output_mode="new_body")
        self.volume(1000)
        self.assertEqual(self.session.payload()["body_components"], {first: "root", component: component, following: component})
        self.assertEqual(self.session.payload()["active_component_id"], component)
        self.assertEqual(len(self.session.dag.bodies), 3)
        self.rejected(lambda: self.session.apply("native_extrude", {"profile": [[0, 0], [10, 0], [10, 10]],
                                                                  "output_mode": "new_component"}))
        self.roundtrip()

    def test_extrude_start_profile_offset_object(self):
        for mode, offset in [("profile", 0), ("offset", 2)]:
            with self.subTest(mode=mode):
                self.create("native_extrude", start_mode=mode, start_offset=offset)
                self.volume(1000)
                self.bbox([0, 0, offset], [10, 10, offset + 10])
                self.roundtrip()
        source = self.create("box", height=3, new_body=True)
        face = self.face_at(source, 3)
        self.create("native_extrude", start_mode="object", start_body_id=source, start_face_id=face)
        self.volume(1000)
        self.bbox([0, 0, 3], [10, 10, 13])
        self.rejected(lambda: self.session.apply("native_extrude", {"start_mode": "object", "start_body_id": "BODY-STALE"}))
        self.roundtrip()

    def test_extrude_direction_one_two_symmetric_half_whole(self):
        for mode, distance, back, lo, hi, volume in [
            ("one", 10, 0, 0, 10, 1000), ("two", 6, 4, -4, 6, 1000),
            ("symmetric_whole", 10, 0, -5, 5, 1000), ("symmetric_half", 10, 0, -10, 10, 2000),
        ]:
            with self.subTest(mode=mode):
                self.create("native_extrude", direction_mode=mode, distance=distance, back_distance=back)
                self.volume(volume)
                self.bbox([0, 0, lo], [10, 10, hi])
                self.roundtrip()
        self.rejected(lambda: self.session.apply("native_extrude", {"direction_mode": "two", "distance": 0, "back_distance": 0}))

    def test_extrude_extent_distance_object_all_thin(self):
        self.create("native_extrude", distance=10)
        self.volume(1000)
        target = self.create("box", height=8, new_body=True)
        face = self.face_at(target, 8)
        self.create("native_extrude", extent="object", target_body_id=target, target_face_id=face)
        self.volume(800)
        self.bbox([0, 0, 0], [10, 10, 8])
        self.roundtrip()
        target = self.create("box", height=12, new_body=True)
        self.create("native_extrude", extent="all", target_body_id=target)
        self.volume(1200)
        self.bbox([0, 0, 0], [10, 10, 12])
        self.roundtrip()
        self.create("native_extrude", thin=True, thickness=1)
        self.volume(360)
        self.bbox([0, 0, 0], [10, 10, 10])
        self.assertEqual(self.session.dag.body.face_count(), 10)
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(self.session.dag.body.raw, props)
        self.close(props.Mass(), 792)
        self.rejected(lambda: self.session.apply("native_extrude", {"extent": "object"}))
        self.rejected(lambda: self.session.apply("native_extrude", {"thin": True, "thickness": 0}))
        self.roundtrip()

    def test_schema_http_apply_edit_replay_and_empty_error_cases(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_port}"

        def request(path, data=None):
            req = Request(base + path, data=None if data is None else json.dumps(data).encode(),
                          headers={"Content-Type": "application/json"})
            try:
                response = urlopen(req)
            except HTTPError as error:
                response = error
            with response:
                return response.status, json.load(response)

        with patch.object(viewer, "SESSION", self.session):
            code, payload = request("/api/ops")
            self.assertEqual(code, 200)
            self.assertEqual(set(payload["native_brep"]), {"box", "cylinder", "sphere", "torus", "revolve", "native_extrude", "combine"})
            for schema in payload["native_brep"].values():
                self.assertEqual(set(schema["label"]), {"en", "zh-TW"})
                for spec in schema["params"].values():
                    self.assertIn("default", spec)
                    self.assertEqual(set(spec["label"]), {"en", "zh-TW"})
            for op in ("sphere", "torus", "native_extrude"):
                code, result = request("/api/session/apply", {"op": op, "args": {}})
                self.assertEqual(code, 200, result)
                ident = result["active_body_id"]
                code, result = request("/api/session/edit", {"id": ident, "params": {"radius": 6} if op == "sphere"
                                        else {"minor_radius": 3} if op == "torus" else {"distance": 12}})
                self.assertEqual(code, 200, result)
            self.rejected(lambda: request("/api/session/apply", {"op": "native_extrude", "args": {"profile": []}})[1])
            self.rejected(lambda: request("/api/session/edit", {"id": ident, "params": {"distance": 0}})[1])
            self.roundtrip()


if __name__ == "__main__":
    unittest.main(verbosity=2)
