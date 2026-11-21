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

from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRep import BRep_Tool
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX, TopAbs_WIRE
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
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
        self.assertEqual(actual["document"]["components"], expected["document"]["components"])
        self.assertEqual(actual["document"]["assembly"], expected["document"]["assembly"])
        self.assertEqual(set(reopened.components), set(self.session.components))
        for ident in self.session.component_bodies:
            self.close(reopened.component_bodies[ident].volume(), self.session.component_bodies[ident].volume())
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
        self.assertIn(component, self.session.components)
        self.assertIn(component, self.session.assembly.parts)
        self.close(self.session.component_bodies[component].volume(), 2000)
        self.assertEqual(len(self.session.dag.bodies), 3)
        self.rejected(lambda: self.session.apply("native_extrude", {"profile": [[0, 0], [10, 0], [10, 10]],
                                                                  "output_mode": "new_component"}))
        self.roundtrip()

    def test_press_pull(self):
        source = self.create("box")
        face = self.face_at(source, 10)
        self.rejected(lambda: self.session.apply("press_pull", {"face_id": face, "distance": -10}))
        self.create("press_pull", face_id=face, distance=2)
        self.volume(1200)
        self.bbox([0, 0, 0], [10, 10, 12])
        self.roundtrip()

    def test_component_graph_undo_reopen(self):
        component = self.create("native_extrude", output_mode="new_component")
        self.assertIn(component, self.session.components)
        self.close(self.session.component_bodies[component].volume(), 1000)
        body = self.create("native_extrude", output_mode="new_body")
        self.assertEqual(self.session.payload()["body_components"][body], component)
        self.close(self.session.component_bodies[component].volume(), 2000)
        self.session.undo()
        self.close(self.session.component_bodies[component].volume(), 1000)
        self.session.redo()
        self.close(self.session.component_bodies[component].volume(), 2000)
        second = self.create("native_extrude", output_mode="new_component")
        self.assertEqual(set(self.session.components), {component, second})
        self.assertEqual(set(self.session.assembly.parts), {component, second})
        self.close(self.session.component_bodies[second].volume(), 1000)
        self.roundtrip()
        with patch.object(self.session, "_sync_native_components", side_effect=ValueError("injected component failure")):
            self.rejected(lambda: self.session.apply("native_extrude", {"output_mode": "new_component"}))

    def test_component_split_body_ownership(self):
        component = self.create("native_extrude", output_mode="new_component")
        self.create("split_body")
        for owner in self.session.payload()["body_components"].values():
            self.assertEqual(owner, component)
        following = self.create("native_extrude", output_mode="new_body")
        self.assertEqual(self.session.payload()["body_components"][following], component)
        self.close(self.session.component_bodies[component].volume(), 2000)
        self.roundtrip()

    def blend_edge(self):
        for edge in self.session.mesh["edge_frames"]:
            if abs(edge["direction"][2]) > .999:
                return edge["id"]
        self.fail("missing vertical edge")

    def test_fillet(self):
        self.create("box")
        edge = self.blend_edge()
        self.rejected(lambda: self.session.apply("fillet", {"edge_id": edge, "radius": 11}))
        self.create("fillet", edge_id=edge, radius=2)
        self.volume(960 + 10 * math.pi)
        exp = TopExp_Explorer(self.session.dag.body.raw, TopAbs_FACE)
        radii = []
        while exp.More():
            surface = BRepAdaptor_Surface(TopoDS.Face_s(exp.Current()))
            if surface.GetType() == GeomAbs_Cylinder:
                radii.append(surface.Cylinder().Radius())
            exp.Next()
        self.assertEqual(len(radii), 1)
        self.close(radii[0], 2)
        self.roundtrip()

    def test_chamfer(self):
        self.create("box")
        edge = self.blend_edge()
        self.rejected(lambda: self.session.apply("chamfer", {"edge_id": edge, "distance": 11}))
        self.create("chamfer", edge_id=edge, distance=2)
        self.volume(980)
        areas = []
        exp = TopExp_Explorer(self.session.dag.body.raw, TopAbs_FACE)
        while exp.More():
            props = GProp_GProps()
            BRepGProp.SurfaceProperties_s(exp.Current(), props)
            areas.append(props.Mass())
            exp.Next()
        self.assertTrue(any(abs(area / 10 - 2 * math.sqrt(2)) < 1e-6 for area in areas))
        self.roundtrip()

    def test_shell_open_top(self):
        source = self.create("box")
        face = self.face_at(source, 10)
        self.rejected(lambda: self.session.apply("shell", {"open_top": True, "face_id": face, "distance": -5}))
        self.create("shell", open_top=True, face_id=face, distance=-1)
        self.volume(424)
        self.assertTrue(self.session.dag.body.is_manifold_solid())
        ancestors = TopTools_IndexedDataMapOfShapeListOfShape()
        TopExp.MapShapesAndAncestors_s(self.session.dag.body.raw, TopAbs_EDGE, TopAbs_FACE, ancestors)
        self.assertTrue(all(ancestors.FindFromIndex(i).Extent() == 2 for i in range(1, ancestors.Extent() + 1)))
        exp = TopExp_Explorer(self.session.dag.body.raw, TopAbs_FACE)
        loops = []
        while exp.More():
            current = TopoDS.Face_s(exp.Current())
            surface = BRepAdaptor_Surface(current)
            if abs(surface.Value(0, 0).Z() - 10) < 1e-6 and abs(surface.Plane().Axis().Direction().Z()) > .99:
                wires = TopExp_Explorer(current, TopAbs_WIRE)
                while wires.More():
                    props = GProp_GProps()
                    BRepGProp.LinearProperties_s(wires.Current(), props)
                    loops.append(props.Mass())
                    wires.Next()
            exp.Next()
        self.assertEqual(len(loops), 2)
        for actual, expected in zip(sorted(loops), [32, 40]):
            self.close(actual, expected)
        self.roundtrip()

    def test_draft_fixed_plane(self):
        self.create("box")
        self.rejected(lambda: self.session.apply("draft", {"angle_deg": 90}))
        self.create("draft", angle_deg=5)
        width = 10 + 20 * math.tan(math.radians(5))
        expansion = (width - 10) / 2
        self.bbox([-expansion, -expansion, 0], [10 + expansion, 10 + expansion, 10])
        self.volume(10 / 3 * (100 + 10 * width + width ** 2))
        exp = TopExp_Explorer(self.session.dag.body.raw, TopAbs_VERTEX)
        base = []
        while exp.More():
            point = BRep_Tool.Pnt_s(TopoDS.Vertex_s(exp.Current()))
            if abs(point.Z()) < 1e-6:
                base.append((point.X(), point.Y()))
            exp.Next()
        for axis in (0, 1):
            self.close(min(p[axis] for p in base), 0)
            self.close(max(p[axis] for p in base), 10)
        self.roundtrip()

    def test_scale(self):
        self.create("box")
        self.rejected(lambda: self.session.apply("scale", {"factor": 0}))
        self.create("scale", factor=2)
        self.volume(8000)
        self.bbox([0, 0, 0], [20, 20, 20])
        self.roundtrip()

    def test_offset_face(self):
        source = self.create("box")
        face = self.face_at(source, 10)
        self.rejected(lambda: self.session.apply("offset_face", {"face_id": face, "distance": -10}))
        self.create("offset_face", face_id=face, distance=2)
        self.volume(1200)
        self.bbox([0, 0, 0], [10, 10, 12])
        self.roundtrip()

    def test_split_face(self):
        source = self.create("box")
        face = self.face_at(source, 10)
        self.rejected(lambda: self.session.apply("split_face", {"face_id": face, "plane_origin": [15, 0, 0]}))
        self.create("split_face", face_id=face)
        self.volume(1000)
        self.assertEqual(self.session.dag.body.face_count(), 7)
        self.assertEqual(len(self.session.dag.bodies), 1)
        exp = TopExp_Explorer(self.session.dag.body.raw, TopAbs_EDGE)
        lengths = []
        while exp.More():
            edge = TopoDS.Edge_s(exp.Current())
            curve = BRepAdaptor_Curve(edge)
            a, b = curve.Value(curve.FirstParameter()), curve.Value(curve.LastParameter())
            if all(abs(p.X() - 5) < 1e-6 and abs(p.Z() - 10) < 1e-6 for p in (a, b)):
                props = GProp_GProps()
                BRepGProp.LinearProperties_s(edge, props)
                lengths.append(props.Mass())
            exp.Next()
        self.assertTrue(lengths)
        for length in lengths:
            self.close(length, 10)
        self.roundtrip()

    def test_split_body(self):
        self.create("box")
        self.rejected(lambda: self.session.apply("split_body", {"plane_origin": [15, 0, 0]}))
        self.create("split_body")
        ids = list(self.session.dag.bodies)
        self.assertEqual(len(ids), 2)
        for ident in ids:
            self.volume(500, ident)
        self.bbox([0, 0, 0], [5, 10, 10], ids[0])
        self.bbox([5, 0, 0], [10, 10, 10], ids[1])
        self.roundtrip()
        self.assertEqual(list(self.session.dag.bodies), ids)
        self.session.select_body(ids[1])
        self.create("scale", factor=2)
        self.volume(4000, ids[1])
        self.volume(500, ids[0])
        self.roundtrip()

    def test_align(self):
        self.create("box")
        self.rejected(lambda: self.session.apply("align", {"target_normal": [0, 0, 0]}))
        self.create("align")
        self.volume(1000)
        self.bbox([0, 0, 20], [10, 10, 30])
        self.assertEqual(self.session.dag.body.face_count(), 6)
        self.roundtrip()

    def test_move_copy(self):
        source = self.create("box")
        self.rejected(lambda: self.session.apply("move_copy", {"source_body_id": "BODY-STALE"}))
        self.rejected(lambda: self.session.apply("move_copy", {"offset": [0, 0, 0]}))
        duplicate = self.create("move_copy", source_body_id=source)
        self.assertNotEqual(source, duplicate)
        self.assertEqual(len(self.session.dag.bodies), 2)
        self.volume(1000, source)
        self.volume(1000, duplicate)
        self.bbox([0, 0, 0], [10, 10, 10], source)
        self.bbox([20, 0, 0], [30, 10, 10], duplicate)
        self.roundtrip()
        self.rejected(lambda: self.session.edit(duplicate, {"source_body_id": "BODY-STALE"}))

    def test_move_copy_source_edit(self):
        source = self.create("box")
        other = self.create("box", origin=[40, 0, 0], new_body=True)
        self.create("move_copy", source_body_id=source, offset=[0, 0, 5], copy=False)
        move = self.session.dag.order[-1]
        self.session.edit(move, {"source_body_id": other})
        self.bbox([0, 0, 0], [10, 10, 10], source)
        self.bbox([40, 0, 5], [50, 10, 15], other)
        self.roundtrip()

    def test_delete_feature(self):
        source = self.create("box")
        self.create("hole", origin=[5, 5, 0], direction=[0, 0, 1], diameter=4, depth=10)
        hole = self.session.dag.order[-1]
        self.volume(1000 - 40 * math.pi)
        self.rejected(lambda: self.session.apply("delete_feature", {"feature_id": source}))
        self.create("delete_feature", feature_id=hole)
        self.assertNotIn(hole, self.session.dag.order)
        self.assertIn(source, self.session.dag.order)
        self.volume(1000)
        self.session.undo()
        self.assertIn(hole, self.session.dag.order)
        self.volume(1000 - 40 * math.pi)
        self.session.redo()
        self.volume(1000)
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
            self.assertEqual(set(payload["native_brep"]), {"box", "cylinder", "sphere", "torus", "revolve", "native_extrude", "combine",
                "press_pull", "fillet", "chamfer", "shell", "draft", "scale", "offset_face", "split_face", "split_body", "align", "move_copy", "delete_feature"})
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
