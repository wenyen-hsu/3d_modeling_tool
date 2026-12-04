from __future__ import annotations

import copy
import hashlib
import json
import math
import os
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
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepGProp import BRepGProp
from OCP.Bnd import Bnd_Box
from OCP.GProp import GProp_GProps
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SOLID, TopAbs_VERTEX, TopAbs_WIRE
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt, gp_Vec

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
        self.close(self.session.dag.safe.measure_solid(body)["volume_mm3"], expected)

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
        if self.session.assembly is not None:
            self.session.pick_selection({"kind": "component", "id": self.session.assembly.root})
        else:
            self.session.select("edge" if self.session.dag.body.kind == "curve" else "face", 0, self.session.dag.active_body_id)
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
        document = json.loads(raw)
        with patch.dict(os.environ, {"CADWORKBENCH_REPLAY_CACHE": "0"}):
            payload = reopened.load_document(document)
        if document.get("replay_artifact"):
            self.assertEqual(payload["geometry_verification"]["status"], "unverified")
            reopened.wait_for_geometry_verification()
            payload = reopened.payload()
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
            self.assertEqual(reopened.dag.bodies[ident].kind, self.session.dag.bodies[ident].kind)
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
        with patch.object(self.session.dag.safe, "sweep_sketch_regions", side_effect=RuntimeError("injected kernel failure")):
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

    def test_sweep(self):
        self.create("native_sweep")
        self.volume(20 * math.pi ** 2)
        self.assertEqual(len(self.session.dag.bodies), 1)
        self.rejected(lambda: self.session.apply("native_sweep", {"radius": 11}))
        self.roundtrip()

    def test_owner_sweep_presets_replay_edit_and_reject_zero_length_path(self):
        presets = ("L", "U", "straight", "zigzag", "round_elbow")
        for index, preset in enumerate(presets):
            with self.subTest(preset=preset):
                self.session.dag.reset()
                result = self.session.apply("sweep", {"preset": preset})
                self.assertTrue(result["ok"], result.get("error"))
                node_id = self.session.dag.order[-1]
                self.assertEqual(self.session.dag.nodes[node_id].params["preset"], preset)
                self.assertTrue(self.session.dag.body.native_exact)
                self.assertTrue(self.session.dag.body.is_manifold_solid())
                edited_preset = presets[(index + 1) % len(presets)]
                self.session.edit(node_id, {"preset": edited_preset})
                expected = self.session.dag.safe.sweep(preset=edited_preset).volume()
                self.assertAlmostEqual(self.session.dag.body.volume(), expected, places=6)
                replay = viewer.HistoryDAG(self.session.dag.safe)
                replay.load_definitions(viewer._history_definitions(self.session.dag))
                self.assertAlmostEqual(replay.body.volume(), expected, places=6)

        self.session.dag.reset()
        rect = {"path": [[0, 0, 0], [0, 0, 8], [0, 0, 16]], "profile": "rect",
                "size_xy": [2, 1], "transition": "right"}
        result = self.session.apply("sweep", rect)
        self.assertTrue(result["ok"], result.get("error"))
        node_id = self.session.dag.order[-1]
        edited_rect = {**rect, "path": [[0, 0, 0], [0, 0, 10], [0, 0, 20]],
                       "size_xy": [3, 2], "transition": "transformed"}
        self.session.edit(node_id, edited_rect)
        self.assertTrue(self.session.dag.body.native_exact)
        self.assertEqual(self.session.dag.nodes[node_id].params["size_xy"], [3, 2])
        self.assertEqual(self.session.dag.nodes[node_id].params["transition"], "transformed")
        expected_rect = self.session.dag.safe.sweep((3, 2), edited_rect["path"], transition="transformed").volume()
        self.assertAlmostEqual(self.session.dag.body.volume(), expected_rect, places=6)
        self.session.dag.reset()
        params = {"path": [[0, 0, 0], [0, 0, 6], [6, 0, 6]],
                  "profile": "circle", "radius": 0.8, "transition": "round"}
        self.session.apply("sweep", params)
        node_id = self.session.dag.order[-1]
        edited_circle = {**params, "radius": 1.1, "path": [[0, 0, 0], [0, 0, 8], [8, 0, 8]],
                         "transition": "right"}
        self.session.edit(node_id, edited_circle)
        expected_circle = self.session.dag.safe.sweep(
            (2, 2), edited_circle["path"], profile="circle", radius=1.1, transition="right",
        ).volume()
        self.assertAlmostEqual(self.session.dag.body.volume(), expected_circle, places=6)
        for value in (0, -1, math.inf, math.nan):
            self.rejected(lambda value=value: self.session.apply("sweep", {"size_xy": [value, 2]}))
            self.rejected(lambda value=value: self.session.apply(
                "sweep", {"profile": "circle", "radius": value},
            ))
        self.rejected(lambda: self.session.apply("sweep", {"path": [[0, 0, 0], [0, 0, 0]]}))

    def test_loft(self):
        self.create("native_loft")
        self.volume(1750 * math.pi / 3)
        self.bbox([-10, -10, 0], [10, 10, 10])
        self.rejected(lambda: self.session.apply("native_loft", {"sections": [
            {"id": "a", "z": 0, "radius": 5}, {"id": "b", "z": 0, "radius": 10}]}))
        self.rejected(lambda: self.session.apply("native_loft", {"sections": []}))
        self.roundtrip()

    def separated_walls(self):
        first = self.create("box", length=2)
        second = self.create("box", origin=[12, 0, 0], length=2, new_body=True)
        self.create("combine", operation="union", target_body_id=first, tool_body_ids=[second], keep_tools=False)
        self.volume(400)

    def test_rib(self):
        self.separated_walls()
        self.rejected(lambda: self.session.apply("rib", {"center": [25, 5, 0]}))
        self.create("rib")
        self.volume(600)
        self.bbox([0, 0, 0], [14, 10, 10])
        self.assertEqual(len(self.session.dag.safe._brep_features().subshapes(self.session.dag.body.raw, TopAbs_SOLID)), 1)
        self.roundtrip()

    def test_web(self):
        self.separated_walls()
        self.rejected(lambda: self.session.apply("web", {"thickness": 0}))
        self.create("web")
        self.volume(800)
        self.roundtrip()

    def test_emboss(self):
        self.create("box", length=20, width=20, height=2)
        self.rejected(lambda: self.session.apply("emboss", {"center": [30, 30, 2]}))
        self.create("emboss")
        self.volume(800 + 25 * math.pi)
        self.bbox([0, 0, 0], [20, 20, 3])
        self.roundtrip()

    def coil_acceptance(self, op, **params):
        ident = self.create(op, **params)
        stored = self.session.dag.nodes[ident].params
        metrics = self.session.dag.safe.native_path_metrics(op, stored)
        self.close(metrics["height"], params.get("height", 20))
        self.close(metrics["pitch"], 5)
        self.close(metrics["revolutions"], params.get("height", 20) / 5)
        self.close(metrics["end"][2] - metrics["start"][2], metrics["height"])
        bounds = self.session.dag.body.bounding_box()
        self.assertGreater(bounds[1][2] - bounds[0][2], metrics["height"])
        caps = []
        exp = TopExp_Explorer(self.session.dag.body.raw, TopAbs_FACE)
        while exp.More():
            face = TopoDS.Face_s(exp.Current())
            if BRepAdaptor_Surface(face).GetType() == GeomAbs_Plane:
                props = GProp_GProps()
                BRepGProp.SurfaceProperties_s(face, props)
                caps.append(props.CentreOfMass().Z())
            exp.Next()
        self.assertEqual(len(caps), 2)
        self.close(max(caps) - min(caps), metrics["height"])
        self.rejected(lambda: self.session.apply(op, {"pitch": 0}))
        self.roundtrip()
        return ident, metrics

    def test_coil_revolution_height(self):
        ident, metrics = self.coil_acceptance("coil_revolution_height", revolutions=4, height=20)
        self.assertEqual(self.session.dag.nodes[ident].params["revolutions"], 4)
        self.assertEqual(self.session.dag.nodes[ident].params["height"], 20)
        self.close(metrics["pitch"], 5)
        self.coil_acceptance("coil_revolution_height", revolutions=3.8, height=19)

    def test_coil_revolution_pitch(self):
        ident, metrics = self.coil_acceptance("coil_revolution_pitch", revolutions=4, pitch=5)
        self.assertEqual(self.session.dag.nodes[ident].params["revolutions"], 4)
        self.assertEqual(self.session.dag.nodes[ident].params["pitch"], 5)
        self.close(metrics["height"], 20)
        self.coil_acceptance("coil_revolution_pitch", revolutions=3.8, pitch=5, height=19)

    def test_coil_height_pitch(self):
        ident, metrics = self.coil_acceptance("coil_height_pitch", height=20, pitch=5)
        self.assertEqual(self.session.dag.nodes[ident].params["height"], 20)
        self.assertEqual(self.session.dag.nodes[ident].params["pitch"], 5)
        self.close(metrics["revolutions"], 4)
        self.coil_acceptance("coil_height_pitch", height=19, pitch=5)

    def test_coil_spiral(self):
        self.create("coil_spiral")
        metrics = self.session.dag.safe.native_path_metrics("coil_spiral", {})
        self.close(math.hypot(*metrics["start"][:2]), 5)
        self.close(math.hypot(*metrics["end"][:2]), 11)
        self.close(metrics["revolutions"], 3)
        self.close(metrics["end"][2] - metrics["start"][2], 0)
        caps = []
        exp = TopExp_Explorer(self.session.dag.body.raw, TopAbs_FACE)
        while exp.More():
            face = TopoDS.Face_s(exp.Current())
            if BRepAdaptor_Surface(face).GetType() == GeomAbs_Plane:
                props = GProp_GProps()
                BRepGProp.SurfaceProperties_s(face, props)
                center = props.CentreOfMass()
                caps.append(math.hypot(center.X(), center.Y()))
            exp.Next()
        self.assertEqual(len(caps), 2)
        for radius, expected in zip(sorted(caps), [5, 11]):
            self.close(radius, expected)
        self.rejected(lambda: self.session.apply("coil_spiral", {"wire_radius": 0}))
        self.rejected(lambda: self.session.apply("coil_spiral", {"pitch": 0}))
        self.roundtrip()

    def test_pipe(self):
        self.create("pipe")
        self.volume(50 * math.pi)
        self.bbox([-3, -3, 0], [3, 3, 10])
        self.assertEqual(self.session.dag.body.face_count(), 4)
        self.rejected(lambda: self.session.apply("pipe", {"inner_radius": 3}))
        self.roundtrip()

    def test_boundary_fill(self):
        self.create("boundary_fill")
        self.volume(1000)
        self.bbox([0, 0, 0], [10, 10, 10])
        self.assertEqual(self.session.dag.body.face_count(), 6)
        planes = copy.deepcopy(viewer._hist.NATIVE_SCHEMAS["boundary_fill"]["params"]["planes"]["default"])
        self.rejected(lambda: self.session.apply("boundary_fill", {"planes": planes[:-1]}))
        self.rejected(lambda: self.session.apply("boundary_fill", {"planes": []}))
        self.roundtrip()

    def test_sweep_single_path_profile_vs_solid_body(self):
        self.create("native_sweep", path_mode="line", length=10)
        self.volume(40 * math.pi)
        self.roundtrip()
        source = self.create("box", length=2, width=2, height=2)
        self.rejected(lambda: self.session.apply("native_sweep", {"path_mode": "line", "source_mode": "solid", "source_body_id": "SHEET-STALE"}))
        face = TopoDS.Face_s(TopExp_Explorer(self.session.dag.body.raw, TopAbs_FACE).Current())
        with patch.object(self.session.dag.safe._brep_features(), "native_body", return_value=face):
            self.rejected(lambda: self.session.apply("native_sweep", {"path_mode": "line", "source_mode": "solid", "source_body_id": source}))
        self.create("native_sweep", path_mode="line", source_mode="solid", source_body_id=source, length=10)
        self.volume(48)
        self.bbox([0, 0, 0], [2, 2, 12])
        self.assertEqual(len(self.session.dag.bodies), 1)
        self.roundtrip()

    def test_sweep_guide_rail_guide_surface_profile_scaling(self):
        self.create("native_sweep", path_mode="line", length=20, guide_mode="rail")
        self.volume(560 * math.pi / 3)
        self.bbox([-4, -4, 0], [4, 4, 20])
        self.roundtrip()
        self.rejected(lambda: self.session.apply("native_sweep", {"path_mode": "line", "length": 20,
            "guide_mode": "rail", "rail": [[2, 3, 0], [4, 3, 20]]}))
        self.create("native_sweep", path_mode="line", length=20, guide_mode="surface")
        self.volume(80 * math.pi)
        self.bbox([-2, -2, 0], [2, 2, 20])
        self.roundtrip()

    def section_radius(self, z, radius):
        section = BRepAlgoAPI_Section(self.session.dag.body.raw, gp_Pln(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1)), False)
        section.Build()
        self.assertTrue(section.IsDone())
        box = Bnd_Box()
        BRepBndLib.AddOptimal_s(section.Shape(), box, False, False)
        xmin, ymin, zmin, xmax, ymax, zmax = box.Get()
        for actual in (-xmin, -ymin, xmax, ymax):
            self.close(actual, radius)
        self.close(zmin, z)
        self.close(zmax, z)

    def test_loft_g0_g1_g2_rails_centerline_closed(self):
        self.create("native_loft", sections=[{"id": "a", "z": 0, "radius": 5}, {"id": "b", "z": 10, "radius": 5 + 10/12}])
        self.section_radius(0, 5)
        exp = TopExp_Explorer(self.session.dag.body.raw, TopAbs_FACE)
        angles = []
        while exp.More():
            surface = BRepAdaptor_Surface(TopoDS.Face_s(exp.Current()))
            if surface.GetType() != GeomAbs_Plane:
                point, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
                surface.D1((surface.FirstUParameter() + surface.LastUParameter())/2, surface.FirstVParameter(), point, du, dv)
                tangent = max((du, dv), key=lambda vec: abs(vec.Z()))
                angles.append(math.acos(min(1, abs(tangent.Z())/tangent.Magnitude())))
            exp.Next()
        self.assertTrue(angles)
        for angle in angles:
            self.close(angle, math.atan(1/12))
        self.roundtrip()
        self.rejected(lambda: self.session.apply("native_loft", {"section_ids": ["s0", "SECTION-STALE"]}))
        for mode in ("g1", "g2"):
            def missing_support():
                with self.assertRaisesRegex(HistoryReplayError, "adjacent cylindrical support face"):
                    self.session.apply("native_loft", {"mode": mode})
                return {"ok": False}
            self.rejected(missing_support)
            source = self.create("cylinder", origin=[0, 0, -10], radius=5, height=10)
            exp = TopExp_Explorer(self.session.dag.body.raw, TopAbs_FACE)
            face_id = 0
            while exp.More():
                support = BRepAdaptor_Surface(TopoDS.Face_s(exp.Current()))
                if support.GetType() == GeomAbs_Cylinder:
                    break
                face_id += 1
                exp.Next()
            self.assertTrue(exp.More())
            delta = 100/72
            self.create("native_loft", mode=mode, support_body_id=source, support_face_id=face_id,
                sections=[{"id": "a", "z": 0, "radius": 5}, {"id": "b", "z": 10, "radius": 5+delta}])
            degree = 2 if mode == "g1" else 3
            self.volume(math.pi*10*(25 + 10*delta/(degree+1) + delta**2/(2*degree+1)))
            exp = TopExp_Explorer(self.session.dag.body.raw, TopAbs_FACE)
            measured = 0
            while exp.More():
                surface = BRepAdaptor_Surface(TopoDS.Face_s(exp.Current()))
                if surface.GetType() != GeomAbs_Plane:
                    for fraction in (.05, .23, .49, .72, .95):
                        point, du, dv, duu, dvv, duv = gp_Pnt(), gp_Vec(), gp_Vec(), gp_Vec(), gp_Vec(), gp_Vec()
                        surface.D2(surface.FirstUParameter() + fraction*(surface.LastUParameter()-surface.FirstUParameter()),
                                   surface.FirstVParameter(), point, du, dv, duu, dvv, duv)
                        other, su, sv, suu, svv, suv = gp_Pnt(), gp_Vec(), gp_Vec(), gp_Vec(), gp_Vec(), gp_Vec()
                        support.D2(math.atan2(point.Y(), point.X()), support.LastVParameter(), other, su, sv, suu, svv, suv)
                        self.assertLessEqual(point.Distance(other), 1e-6)
                        angle = math.acos(max(-1, min(1, dv.Dot(sv)/(dv.Magnitude()*sv.Magnitude()))))
                        self.assertLessEqual(angle, 1e-4)
                        curvature = dvv.Multiplied(1/dv.SquareMagnitude()).Subtracted(dv.Multiplied(dv.Dot(dvv)/dv.SquareMagnitude()**2))
                        support_curvature = svv.Multiplied(1/sv.SquareMagnitude()).Subtracted(sv.Multiplied(sv.Dot(svv)/sv.SquareMagnitude()**2))
                        difference = curvature.Subtracted(support_curvature).Magnitude()
                        if mode == "g1":
                            self.close(difference, 1/36)
                            self.assertGreater(difference, 1e-4)
                        else:
                            self.assertLessEqual(difference, 1e-5)
                        measured += 1
                exp.Next()
            self.assertEqual(measured, 5)
            self.roundtrip()
        source = self.create("box")
        def unsupported_support():
            with self.assertRaisesRegex(HistoryReplayError, "circular boundary contract"):
                self.session.apply("native_loft", {"mode": "g2", "support_body_id": source, "support_face_id": 0})
            return {"ok": False}
        self.rejected(unsupported_support)
        sections = [{"id": "a", "z": 0, "radius": 5}, {"id": "b", "z": 5, "radius": 7.5}, {"id": "c", "z": 10, "radius": 10}]
        rails = [[[5, 0, 0], [7.5, 0, 5], [10, 0, 10]], [[-5, 0, 0], [-7.5, 0, 5], [-10, 0, 10]]]
        for mode in ("rails", "centerline"):
            self.create("native_loft", mode=mode, sections=sections, rails=rails)
            self.volume(1750 * math.pi / 3)
            for z, radius in [(0, 5), (5, 7.5), (10, 10)]:
                self.section_radius(z, radius)
            self.roundtrip()
        bad_rails = copy.deepcopy(rails)
        bad_rails[1][1][1] = 1
        self.rejected(lambda: self.session.apply("native_loft", {"mode": "rails", "sections": sections, "rails": bad_rails}))
        cyclic = [{"id": str(i), "angle_deg": i * 120, "radius": 1} for i in range(3)]
        self.create("native_loft", mode="closed", sections=cyclic)
        self.volume(20 * math.pi ** 2)
        exp = TopExp_Explorer(self.session.dag.body.raw, TopAbs_FACE)
        while exp.More():
            self.assertNotEqual(BRepAdaptor_Surface(TopoDS.Face_s(exp.Current())).GetType(), GeomAbs_Plane)
            exp.Next()
        self.rejected(lambda: self.session.apply("native_loft", {"mode": "closed", "sections": cyclic[:2]}))
        self.roundtrip()
        self.create("native_loft", sections=[{"id": "a", "z": 0, "radius": 5}, {"id": "b", "z": 10, "radius": 5}])
        self.volume(250 * math.pi)
        self.roundtrip()

    def open_create(self, op, **params):
        response = self.session.apply(op, params)
        self.assertTrue(response["ok"], response.get("error"))
        body = self.session.dag.body
        self.assertEqual(body.backend, "occt")
        self.assertIn(body.kind, ("sheet", "curve"))
        self.assertFalse(body.is_manifold_solid())
        self.close(body.volume(), 0)
        self.assertEqual(body.copy().kind, body.kind)
        self.assertEqual(self.session.payload()["kind"], body.kind)
        self.assertFalse(self.session.payload()["physical"]["part"]["available"])
        with self.assertRaisesRegex(self.session.dag.safe.KernelAssertError, "requires a solid"):
            self.session.dag.safe.assert_solid(body, label="solid-only feature")
        return self.session.dag.active_body_id

    def sheet_metrics(self, area, boundary, loops, faces=1):
        body = self.session.dag.body
        self.assertEqual(body.kind, "sheet")
        self.assertEqual(body.face_count(), faces)
        metrics = self.session.payload()["geometry_measurement"]
        self.assertTrue(metrics["available"])
        self.close(metrics["area_mm2"], area)
        self.close(metrics["free_boundary_length_mm"], boundary)
        self.assertEqual(metrics["free_boundary_count"], loops)
        self.close(self.session.payload()["physical"]["part"]["area_mm2"], area)
        self.assertNotIn("volume_mm3", self.session.payload()["physical"]["part"])
        self.assertTrue(self.session.payload()["indices"])
        self.session.select("face", 0, self.session.dag.active_body_id)
        self.assertEqual(self.session.dag.selection["kind"], "face")

    def test_advanced_native_silhouette_sphere_torus_bspline(self):
        for kind,direction in (("sphere",[0,0,1]),("sphere",[1,0,0]),("torus",[0,0,1]),("bspline",[0,0,1])):
            if kind=="sphere":source=self.create("sphere",radius=5);expected=[500*math.pi,8000-500*math.pi]
            elif kind=="torus":source=self.create("torus",major_radius=5,minor_radius=2);expected=[180*math.pi,800*math.pi,8000-980*math.pi]
            else:
                support=self.create("cylinder",origin=[0,0,-5],radius=3,height=5)
                source=self.create("native_loft",mode="g2",support_body_id=support,support_face_id=0,sections=[{"id":"a","z":0,"radius":3},{"id":"b","z":5,"radius":5}])
                expected=[500*math.pi,8000-500*math.pi]
            host=self.create("box",origin=[-10,-10,-10],length=20,width=20,height=20,new_body=True)
            params={"source_body_id":source,"body_id":host,"view_direction":direction}
            self.rejected(lambda:self.session.apply("silhouette_split",{**params,"view_direction":[0,0,0]}))
            self.rejected(lambda:self.session.apply("silhouette_split",{**params,"source_body_id":"STALE"}))
            result=self.session.apply("silhouette_split",params);self.assertTrue(result["ok"])
            volumes=sorted(body.volume() for ident,body in self.session.dag.bodies.items() if ident!=source)
            self.assertEqual(len(volumes),len(expected))
            for actual,want in zip(volumes,sorted(expected)):self.close(actual,want)
            self.roundtrip()

    def test_advanced_nonplanar_parting_draft(self):
        self.create("box")
        points=[[0,0,3],[10,0,4],[10,10,7],[0,10,5],[0,0,3]]
        self.rejected(lambda:self.session.apply("draft_parting_line",{"parting_points":points[:-1]}))
        self.create("draft_parting_line",parting_points=points,angle_deg=5)
        measured=[]
        for raw in self.session.dag.safe._brep_features().subshapes(self.session.dag.body.raw,TopAbs_FACE):
            s=BRepAdaptor_Surface(TopoDS.Face_s(raw))
            if s.GetType()==GeomAbs_Plane:
                angle=math.degrees(math.asin(abs(s.Plane().Axis().Direction().Z())))
                if angle<45:measured.append(angle)
        self.assertEqual(len(measured),8)
        for angle in measured:self.close(angle,5)
        self.assertGreater(self.session.dag.body.volume(),1000)
        self.roundtrip()

    def test_advanced_loft_non_cylindrical_continuity(self):
        from OCP.BRepLProp import BRepLProp_SLProps

        for kind,mode in ((kind,mode) for kind in ("cone","sphere") for mode in ("g1","g2")):
            if kind == "cone":
                source = self.create("native_loft", sections=[{"id":"a","z":-10,"radius":3},{"id":"b","z":0,"radius":5}])
            else:
                source = self.create("sphere",radius=5)
                tool = self.create("box",origin=[-6,-6,-6],length=12,width=12,height=6,new_body=True)
                self.create("combine",operation="intersection",target_body_id=source,tool_body_ids=[tool],keep_tools=False)
            support = BRepAdaptor_Surface(TopoDS.Face_s(self.session.dag.safe._brep_features().subshapes(self.session.dag.body.raw,TopAbs_FACE)[0]))
            params = {"mode":mode,"support_body_id":source,"support_face_id":0,"sections":[{"id":"a","z":0,"radius":5},{"id":"b","z":10,"radius":8}]}
            self.rejected(lambda: self.session.apply("native_loft", {**params,"support_face_id":99}))
            self.create("native_loft",**params)
            side = next(TopoDS.Face_s(f) for f in self.session.dag.safe._brep_features().subshapes(self.session.dag.body.raw,TopAbs_FACE) if BRepAdaptor_Surface(TopoDS.Face_s(f)).GetType()!=GeomAbs_Plane)
            surface = BRepAdaptor_Surface(side)
            for fraction in (.03,.17,.41,.68,.91):
                u = surface.FirstUParameter()+fraction*(surface.LastUParameter()-surface.FirstUParameter())
                point = surface.Value(u,surface.FirstVParameter())
                su = math.atan2(point.Y(),point.X())
                if su < support.FirstUParameter():su += 2*math.pi
                a=BRepLProp_SLProps(surface,u,surface.FirstVParameter(),2,1e-9)
                b=BRepLProp_SLProps(support,su,support.LastVParameter(),2,1e-9)
                self.assertLess(point.Distance(support.Value(su,support.LastVParameter())),1e-6)
                self.assertLess(a.Normal().Angle(b.Normal()),1e-4)
                deviation=max(abs(x-y) for x,y in zip(sorted((a.MinCurvature(),a.MaxCurvature())),sorted((b.MinCurvature(),b.MaxCurvature()))))
                if mode=="g2":self.assertLess(deviation,1e-5)
                else:self.assertGreater(deviation,1e-4)
            self.roundtrip()

    def test_widen_loft_polygon_and_oblique_circles(self):
        self.create("box")
        sections = [{"id": "a", "points": [[0,0,0],[10,0,0],[10,10,0],[0,10,0],[0,0,0]]},
                    {"id": "b", "points": [[4,0,10],[14,0,10],[14,10,10],[4,10,10],[4,0,10]]}]
        self.rejected(lambda: self.session.apply("native_loft", {"sections": sections, "mode": "g1"}))
        self.rejected(lambda: self.session.apply("native_loft", {"sections": [sections[0], {"id": "b", "points": [[0,0,1],[1,0,1]]}]}))
        self.create("native_loft", sections=sections)
        self.volume(1000)
        self.bbox([0,0,0], [14,10,10])
        self.roundtrip()
        sections = [{"id": "a", "radius": 2, "center": [0,0,0], "normal": [1,0,0]},
                    {"id": "b", "radius": 2, "center": [10,0,0], "normal": [1,0,0]}]
        self.create("native_loft", sections=sections)
        self.volume(40*math.pi)
        self.bbox([0,-2,-2], [10,2,2])
        self.roundtrip()

    def test_widen_sweep_polyline_polygon_and_curved_guide(self):
        self.create("box")
        self.rejected(lambda: self.session.apply("native_sweep", {"path_mode": "polyline", "path_points": []}))
        self.create("native_sweep", path_mode="polyline", path_points=[[1,2,3],[4,6,3],[7,10,3]], radius=1)
        self.volume(10*math.pi)
        self.roundtrip()
        self.create("native_sweep", path_mode="line", length=10, profile_points=[[-1,-1,0],[1,-1,0],[1,1,0],[-1,1,0],[-1,-1,0]])
        self.volume(40)
        self.roundtrip()
        guide = self.create("cylinder", radius=10, height=10)
        params = {"guide_mode": "surface", "guide_body_id": guide, "guide_face_id": 0, "path_uv": [[0,5],[math.pi/2,5]], "radius": 1}
        self.rejected(lambda: self.session.apply("native_sweep", {**params, "guide_body_id": "STALE"}))
        self.rejected(lambda: self.session.apply("native_sweep", {**params, "path_uv": [[0,5],[0,20]]}))
        self.create("native_sweep", **params)
        self.volume(5*math.pi**2)
        self.roundtrip()

    def test_widen_surface_sweep_polyline(self):
        self.open_create("surface_sweep", path_points=[[0,0,0],[0,0,10]], profile_points=[[0,0,0],[3,0,0],[3,4,0]])
        self.close(self.session.payload()["geometry_measurement"]["area_mm2"], 70)
        self.rejected(lambda: self.session.apply("surface_sweep", {"path_points": [[0,0,0],[0,0,0]], "profile_points": [[0,0,0],[1,0,0]]}))
        self.roundtrip()

    def test_widen_replace_face_cylindrical_target(self):
        target = self.create("cylinder", radius=6, height=10)
        self.create("align", target_normal=[1,0,0], target_origin=[0,0,0])
        host = self.create("box", origin=[0,-2,0], length=10, width=4, height=5, new_body=True)
        params = {"body_id": host, "face_id": self.face_at(host,5), "replacement_body_id": target, "replacement_face_id": 0}
        self.rejected(lambda: self.session.apply("replace_face", {**params, "replacement_body_id": "STALE"}))
        self.rejected(lambda: self.session.apply("replace_face", {**params, "replacement_keep_point": [100,100,100]}))
        self.rejected(lambda: self.session.apply("replace_face", {**params, "replacement_face_id": 99}))
        self.create("replace_face", **params)
        self.volume(10*(2*math.sqrt(32)+36*math.asin(1/3)))
        self.bbox([0,-2,0],[10,2,6])
        self.assertTrue(any(BRepAdaptor_Surface(TopoDS.Face_s(face)).GetType() == GeomAbs_Cylinder
                            for face in self.session.dag.safe._brep_features().subshapes(self.session.dag.body.raw, TopAbs_FACE)))
        self.roundtrip()

    def test_widen_surface_loft_open_and_polygon(self):
        self.open_create("surface_loft", sections=[{"points": [[0,0,0],[10,0,0]]}, {"points": [[0,0,10],[10,0,10]]}])
        self.close(self.session.payload()["geometry_measurement"]["area_mm2"], 100)
        self.roundtrip()
        self.rejected(lambda: self.session.apply("surface_loft", {"sections": []}))
        sections = [{"points": [[0,0,0],[10,0,0],[10,10,0],[0,10,0],[0,0,0]]},
                    {"points": [[4,0,10],[14,0,10],[14,10,10],[4,10,10],[4,0,10]]}]
        self.open_create("surface_loft", sections=sections)
        self.close(self.session.payload()["geometry_measurement"]["area_mm2"], 200+20*math.sqrt(116))
        self.roundtrip()

    def test_widen_surface_patch_nonplanar_and_native_boundary(self):
        edges = [[[0,0,0],[10,0,0]], [[10,0,0],[10,10,5]], [[10,10,5],[0,10,0]], [[0,10,0],[0,0,0]]]
        self.open_create("surface_patch", edges=edges)
        metrics = self.session.payload()["geometry_measurement"]
        self.assertGreater(metrics["area_mm2"], 100)
        self.assertLess(metrics["area_mm2"], 125)
        self.sheet_metrics(metrics["area_mm2"], 20+2*math.sqrt(125), 1)
        self.rejected(lambda: self.session.apply("surface_patch", {"edges": []}))
        self.rejected(lambda: self.session.apply("surface_patch", {"edges": edges[:-1]}))
        self.roundtrip()
        host = self.create("box")
        curve = self.open_create("project_to_surface", target_body_id=host, face_id=self.face_at(host,10),
                                 direction=[0,0,-1], points=[[0,0,20],[10,0,20],[10,10,20],[0,10,20],[0,0,20]])
        self.rejected(lambda: self.session.apply("surface_patch", {"boundary_curve_ids": ["STALE"]}))
        self.open_create("surface_patch", boundary_curve_ids=[curve])
        self.sheet_metrics(100,40,1)
        self.roundtrip()

    def test_widen_revolve_native_curve_and_independent_ruled_edges(self):
        host = self.create("cylinder")
        curve = self.open_create("project_to_surface", target_body_id=host, face_id=0, direction=[0,1,0], points=[[0,-10,0],[0,-10,10]])
        self.rejected(lambda: self.session.apply("surface_revolve", {"source_curve_id": "STALE"}))
        self.open_create("surface_revolve", source_curve_id=curve)
        self.sheet_metrics(100*math.pi,20*math.pi,2)
        self.roundtrip()
        self.rejected(lambda: self.session.apply("ruled_surface", {"second_points": [[0,5,0],[5,5,0],[10,5,0]]}))
        self.open_create("ruled_surface", points=[[0,0,0],[10,0,0]], second_points=[[0,5,0],[10,5,5]])
        area = 50*sum(math.sqrt(1+((i+.5)/400)**2+((j+.5)/400)**2/4) for i in range(400) for j in range(400))/400**2
        self.sheet_metrics(area,15+math.sqrt(125)+math.sqrt(50),1)
        self.roundtrip()

    def test_surface_extrude(self):
        self.open_create("surface_extrude")
        self.sheet_metrics(100, 40, 1)
        self.rejected(lambda: self.session.apply("surface_extrude", {"vector": [0, 0, 0]}))
        self.rejected(lambda: self.session.apply("surface_extrude", {"points": []}))
        self.rejected(lambda: self.session.apply("shell", {"open_top": True, "face_id": 0}))
        self.roundtrip()

    def test_surface_revolve(self):
        self.open_create("surface_revolve")
        self.sheet_metrics(100*math.pi, 20*math.pi, 2)
        self.assertEqual(self.session.payload()["geometry_measurement"]["periodic_seams"], 1)
        self.rejected(lambda: self.session.apply("surface_revolve", {"angle_deg": 0}))
        self.roundtrip()

    def test_surface_sweep(self):
        self.open_create("surface_sweep")
        self.sheet_metrics(50*math.pi, 20+10*math.pi, 1)
        self.rejected(lambda: self.session.apply("surface_sweep", {"angle_deg": 0}))
        self.roundtrip()

    def test_surface_loft(self):
        self.open_create("surface_loft")
        self.sheet_metrics(75*math.sqrt(5)*math.pi, 30*math.pi, 2)
        self.rejected(lambda: self.session.apply("surface_loft", {"sections": [{"id": "a", "z": 0, "radius": 5}, {"id": "b", "z": 0, "radius": 5}]}))
        self.roundtrip()

    def test_surface_patch(self):
        self.open_create("surface_patch")
        self.sheet_metrics(100, 40, 1)
        edges = copy.deepcopy(viewer._hist.NATIVE_SCHEMAS["surface_patch"]["params"]["edges"]["default"])
        edges[-1][1][0] += 1
        self.rejected(lambda: self.session.apply("surface_patch", {"edges": edges}))
        self.rejected(lambda: self.session.apply("surface_patch", {"edges": []}))
        self.roundtrip()

    def test_ruled_surface(self):
        self.open_create("ruled_surface")
        self.sheet_metrics(50, 30, 1)
        lengths = []
        exp = TopExp_Explorer(self.session.dag.body.raw, TopAbs_EDGE)
        while exp.More():
            props = GProp_GProps()
            BRepGProp.LinearProperties_s(exp.Current(), props)
            lengths.append(props.Mass())
            exp.Next()
        for actual, expected in zip(sorted(lengths), [5, 5, 10, 10]):
            self.close(actual, expected)
        self.rejected(lambda: self.session.apply("ruled_surface", {"vector": [5, 0, 0]}))
        self.roundtrip()

    def test_remove_faces(self):
        ident = self.create("box")
        top = self.face_at(ident, 10)
        self.rejected(lambda: self.session.apply("remove_faces", {"face_ids": [top, 0], "require_solid": True}))
        self.open_create("remove_faces", face_ids=[top])
        self.sheet_metrics(500, 40, 1, faces=5)
        self.roundtrip()
        self.assertTrue(self.session.undo()["ok"])
        self.assertEqual(self.session.dag.body.kind, "solid")
        self.volume(1000)
        self.assertTrue(self.session.redo()["ok"])
        self.assertEqual(self.session.dag.body.kind, "sheet")

    def test_replace_face(self):
        ident = self.create("box")
        face = next(f["id"] for f in self.session.dag.body_meshes[ident]["face_frames"] if f["normal"][0] > .999)
        self.rejected(lambda: self.session.apply("replace_face", {"face_id": face, "replacement_origin": [0, 20, 0], "replacement_normal": [0, 1, 0]}))
        self.create("replace_face", face_id=face)
        self.volume(1200)
        self.bbox([0, 0, 0], [12, 10, 10])
        self.assertEqual(self.session.dag.body.face_count(), 6)
        self.roundtrip()

    def test_draft_parting_line(self):
        self.create("box")
        self.rejected(lambda: self.session.apply("draft_parting_line", {"plane_origin": [0, 0, 20]}))
        self.create("draft_parting_line")
        self.assertEqual(len(self.session.dag.safe._brep_features().subshapes(self.session.dag.body.raw, TopAbs_SOLID)), 1)
        width = 10+10*math.tan(math.radians(5))
        for z, expected in [(0, width), (5, 10), (10, width)]:
            section = BRepAlgoAPI_Section(self.session.dag.body.raw, gp_Pln(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1)), False)
            section.Build()
            self.assertTrue(section.IsDone())
            box = Bnd_Box()
            BRepBndLib.AddOptimal_s(section.Shape(), box, False, False)
            xmin, ymin, _, xmax, ymax, _ = box.Get()
            self.close(xmax-xmin, expected)
            self.close(ymax-ymin, expected)
        self.roundtrip()

    def test_silhouette_split(self):
        self.create("box")
        self.rejected(lambda: self.session.apply("silhouette_split", {"center": [30, 5, 30]}))
        response = self.session.apply("silhouette_split", {})
        self.assertTrue(response["ok"])
        ids = list(self.session.dag.bodies)
        self.assertEqual(len(ids), 2)
        self.assertTrue(all(":result:" in ident for ident in ids))
        volumes = sorted(self.session.dag.bodies[ident].volume() for ident in ids)
        for actual, expected in zip(volumes, sorted([160*math.pi, 1000-160*math.pi])):
            self.close(actual, expected)
        self.close(sum(volumes), 1000)
        cylinders = []
        for body in self.session.dag.bodies.values():
            self.assertTrue(body.is_manifold_solid())
            exp = TopExp_Explorer(body.raw, TopAbs_FACE)
            while exp.More():
                surface = BRepAdaptor_Surface(TopoDS.Face_s(exp.Current()))
                if surface.GetType() == GeomAbs_Cylinder:
                    cylinders.append(surface.Cylinder())
                exp.Next()
        self.assertTrue(cylinders)
        for cylinder in cylinders:
            self.close(cylinder.Radius(), 4)
            self.close(abs(cylinder.Axis().Direction().Y()), 1)
            self.close(cylinder.Location().X(), 5)
            self.close(cylinder.Location().Z(), 5)
        self.roundtrip()
        self.assertEqual(list(self.session.dag.bodies), ids)

    def test_project_to_surface(self):
        cylinder = self.create("cylinder")
        sketch = viewer._hist._sketch.empty_sketch({"name": "source-xz", "kind": "xz", "origin": [0, -10, 0], "normal": [0, -1, 0], "xdir": [1, 0, 0]})
        viewer._hist._sketch.add_line(sketch, [0, 0], [0, 10], lid="source_line")
        self.assertTrue(self.session.apply("sketch", sketch)["ok"])
        sketch_id = self.session.dag.order[-1]
        original = copy.deepcopy(self.session.dag.nodes[sketch_id].params)
        projected = self.open_create("project_to_surface", target_body_id=cylinder, face_id=0, sketch_id=sketch_id,
            sketch_line_id="source_line", points=[[20, -10, 0], [20, -10, 10]])
        self.assertEqual(self.session.dag.body.kind, "curve")
        self.assertEqual(self.session.dag.nodes[sketch_id].params, original)
        self.bbox([0, -5, 0], [0, -5, 10])
        self.close(self.session.payload()["geometry_measurement"]["length_mm"], 10)
        self.session.select("edge", 0, projected)
        self.rejected(lambda: self.session.apply("project_to_surface", {"target_body_id": cylinder, "face_id": 0, "direction": [0, 0, 1]}))
        self.rejected(lambda: self.session.apply("project_to_surface", {"target_body_id": cylinder, "sketch_id": sketch_id, "sketch_line_id": "deleted"}))
        self.roundtrip()
        self.open_create("surface_extrude", source_curve_id=projected, vector=[2, 0, 0])
        self.sheet_metrics(20, 24, 1)
        self.roundtrip()

    def test_typed_sheet_rejected_by_solid_references(self):
        solid = self.create("box")
        sheet = self.open_create("surface_patch")
        self.assertEqual({body["kind"] for body in self.session.payload()["bodies"]}, {"solid", "sheet"})
        self.session.select_body(solid)
        self.volume(1000)
        self.session.select_body(sheet)
        self.rejected(lambda: self.session.apply("combine", {"operation": "union", "target_body_id": solid, "tool_body_ids": [sheet], "keep_tools": True}))
        self.rejected(lambda: self.session.apply("native_sweep", {"source_mode": "solid", "path_mode": "line", "source_body_id": sheet, "new_body": True}))
        self.rejected(lambda: self.session.capture_component({"id": "sheet_component"}))
        with self.assertRaisesRegex(self.session.dag.safe.MeasurementUnavailable, "requires a native solid"):
            self.session.dag.safe.validate_native_solid(self.session.dag.body)
        with self.assertRaisesRegex(self.session.dag.safe.MeasurementUnavailable, "requires a native solid"):
            self.session.dag.safe.validate_native_solid(None)
        self.assertFalse(self.session.dag.safe.Solid("occt", self.session.dag.body.raw).is_manifold_solid())
        self.roundtrip()

    def test_typed_sheet_component_conversion_rejected_atomically(self):
        ident = self.create("native_extrude", output_mode="new_component")
        top = self.face_at(ident, 10)
        def unsupported():
            with self.assertRaisesRegex(ValueError, "requires solid bodies"):
                self.session.apply("remove_faces", {"face_ids": [top]})
            return {"ok": False}
        self.rejected(unsupported)
        self.volume(1000)
        self.assertEqual(len(self.session.components), 1)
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

    def inspect_readonly(self, op, **params):
        self.session.save_document_to_backup()
        before = self.signature()
        digest = hashlib.sha256(self.backup.read_bytes()).hexdigest()
        stacks = (len(self.session.undo_stack), len(self.session.redo_stack))
        result = self.session.analyze(op, params)
        self.assertTrue(result["read_only"])
        json.dumps(result, allow_nan=False)
        self.assertEqual(self.signature(), before)
        self.assertEqual(hashlib.sha256(self.backup.read_bytes()).hexdigest(), digest)
        self.assertEqual((len(self.session.undo_stack), len(self.session.redo_stack)), stacks)
        return result

    def test_measure(self):
        self.inspect_readonly("measure")
        self.create("box")
        result = self.inspect_readonly("measure")
        self.close(result["distance_mm"], 10)
        self.close(result["angle_deg"], 90)
        self.assertEqual(result["endpoints"], [[0,0,0], [10,0,0], [10,10,0]])
        self.rejected(lambda: self.session.analyze("measure", {"b": [0,0,0]}))
        self.rejected(lambda: self.session.analyze("measure", {"a": []}))
        self.rejected(lambda: self.session.analyze("unknown_analysis", {}))

    def test_center_of_mass(self):
        a = self.create("box")
        b = self.create("box", origin=[10,0,0], new_body=True)
        result = self.inspect_readonly("center_of_mass", body_ids=[a,b], densities=[2e-6,6e-6])
        for actual, expected in zip(result["masses_kg"], [.002,.006]):
            self.close(actual, expected)
        for actual, expected in zip(result["center_mm"], [12.5,5,5]):
            self.close(actual, expected)
        self.rejected(lambda: self.session.analyze("center_of_mass", {"body_ids": [a,b], "densities": [-1,6e-6]}))
        self.rejected(lambda: self.session.analyze("center_of_mass", {"body_ids": []}))

    def test_interference(self):
        a = self.create("box")
        b = self.create("box", origin=[5,0,0], new_body=True)
        result = self.inspect_readonly("interference", body_ids=[a,b])
        self.close(result["pairs"][0]["volume_mm3"], 500)
        self.assertEqual(result["pairs"][0]["bbox"], {"min": [5,0,0], "max": [10,10,10]})
        self.rejected(lambda: self.session.analyze("interference", {"body_ids": []}))
        c = self.create("box", origin=[30,0,0], new_body=True)
        result = self.inspect_readonly("interference", body_ids=[a,c])
        self.close(result["pairwise_volume_mm3"], 0)
        self.assertIsNone(result["pairs"][0]["bbox"])

    def test_section_analysis(self):
        self.create("box", length=20, width=20, height=20)
        result = self.inspect_readonly("section_analysis")
        self.close(result["area_mm2"], 400)
        self.close(result["perimeter_mm"], 80)
        self.assertEqual(len(result["loops"]), 1)
        self.assertTrue(result["loops"][0]["closed"])
        for line in result["loops"][0]["polylines"]:
            for point in line:
                self.close(point[0], 10)
        self.rejected(lambda: self.session.analyze("section_analysis", {"normal": [0,0,0]}))
        empty = self.inspect_readonly("section_analysis", origin=[30,0,0])
        self.assertEqual(empty["loops"], [])
        self.close(empty["area_mm2"], 0)

    def test_curvature_comb_map(self):
        from OCP.BRep import BRep_Tool
        from OCP.BRepAdaptor import BRepAdaptor_Curve
        from OCP.GeomAbs import GeomAbs_Circle
        from OCP.TopAbs import TopAbs_EDGE
        from OCP.TopoDS import TopoDS
        self.create("cylinder", radius=10, height=10)
        def edges():
            unique = []
            for edge in self.session.dag.safe._brep_features().subshapes(self.session.dag.body.raw, TopAbs_EDGE):
                if not any(edge.IsSame(old) for old in unique):
                    unique.append(edge)
            return unique
        edge_id = next(i for i,edge in enumerate(edges()) if BRepAdaptor_Curve(TopoDS.Edge_s(edge)).GetType() == GeomAbs_Circle)
        for reverse in (False, True):
            result = self.inspect_readonly("curvature_comb_map", edge_id=edge_id, reverse=reverse)
            for sample in result["samples"]:
                self.close(sample["curvature_per_mm"], .1)
                self.close(math.dist(*sample["polyline"]), 1)
        result = self.inspect_readonly("curvature_comb_map", mode="map", face_id=0)
        for scalar in result["scalar_maps"][0]["values"]:
            self.close(scalar, .1)
        self.create("sphere", radius=10)
        degenerate = next(i for i,edge in enumerate(edges()) if BRep_Tool.Degenerated_s(TopoDS.Edge_s(edge)))
        self.rejected(lambda: self.session.analyze("curvature_comb_map", {"edge_id": degenerate}))

    def test_draft_analysis(self):
        self.create("box")
        self.create("draft", angle_deg=5)
        result = self.inspect_readonly("draft_analysis")
        faces = result["scalar_maps"]
        self.assertEqual(len(faces), 6)
        angles = sorted(abs(face["angle_deg"]) for face in faces)
        for actual, expected in zip(angles, [5,5,5,5,90,90]):
            self.close(actual, expected)
        self.assertEqual(next(face for face in faces if face["angle_deg"] > 89)["classification"], "positive")
        self.assertEqual(next(face for face in faces if face["angle_deg"] < -89)["classification"], "negative")
        self.rejected(lambda: self.session.analyze("draft_analysis", {"direction": [0,0,0]}))

    def test_environment_map_isocurve_zebra(self):
        self.open_create("surface_revolve")
        for mode in ("environment", "isocurve", "zebra"):
            result = self.inspect_readonly("environment_map_isocurve_zebra", mode=mode)
            self.assertEqual(result["mode"], mode)
            scalars = result["scalar_maps"][0]
            self.assertEqual(len(scalars["vertex_indices"]), len(scalars["values"]))
            self.assertGreater(max(scalars["values"])-min(scalars["values"]), .1)
            self.assertTrue(all(0 <= channel <= 1 for color in scalars["rgb"] for channel in color))
            if mode == "isocurve":
                self.assertEqual(len(result["polylines"]), 16)
                for line in result["polylines"]:
                    for x,y,z in line:
                        self.close(math.hypot(x,y), 5)
        self.rejected(lambda: self.session.analyze("environment_map_isocurve_zebra", {"face_id": 99}))
        self.rejected(lambda: self.session.analyze("environment_map_isocurve_zebra", {"mode": "unknown"}))
        self.sheet_metrics(100*math.pi, 20*math.pi, 2)

    def test_advanced_ray_visibility_and_refined_uv_radius(self):
        sphere=self.create("sphere",radius=5)
        params={"body_id":sphere,"face_id":0,"mode":"visibility","tool_diameter":0,"uv_samples":4,"direction":[0,0,-1]}
        result=self.inspect_readonly("accessibility_minimum_radius",**params)
        self.assertEqual(result["sample_count"],16);self.assertEqual(result["blocked_count"],8);self.close(result["visible_fraction"],.5)
        self.create("box",origin=[-10,-10,6],length=20,width=20,height=2,new_body=True)
        blocked=self.inspect_readonly("accessibility_minimum_radius",**params)
        self.assertEqual(blocked["blocked_count"],16);self.assertFalse(blocked["certified"])
        self.rejected(lambda:self.session.analyze("accessibility_minimum_radius",{**params,"direction":[0,0,0]}))
        self.rejected(lambda:self.session.analyze("accessibility_minimum_radius",{**params,"tool_diameter":2}))
        self.rejected(lambda:self.session.analyze("accessibility_minimum_radius",{**params,"uv_samples":0}))
        radius=self.inspect_readonly("accessibility_minimum_radius",mode="minimum_radius",body_id=sphere,face_id=0)
        self.close(radius["minimum_radius_mm"],5);self.assertTrue(radius["certified"])
        support=self.create("cylinder",origin=[0,0,-5],radius=5,height=5)
        self.create("native_loft",mode="g2",support_body_id=support,support_face_id=0,sections=[{"id":"a","z":0,"radius":5},{"id":"b","z":5,"radius":8}])
        result=self.inspect_readonly("accessibility_minimum_radius",mode="minimum_radius",face_id=0)
        coefficient=3/5**3;critical=(45*coefficient**2)**(-.25)
        expected=(6/5)**1.5/(6*coefficient*critical)
        self.close(result["minimum_radius_mm"],expected);self.close(result["witness"]["point"][2],critical)
        self.assertFalse(result["certified"]);self.assertGreater(result["sample_count"],24**2)
        self.rejected(lambda:self.session.analyze("accessibility_minimum_radius",{"mode":"minimum_radius","refinement_steps":33}))
        self.roundtrip()

    def test_accessibility_minimum_radius(self):
        a = self.create("box", length=2)
        b = self.create("box", origin=[12,0,0], length=2, new_body=True)
        args = {"wall_body_ids": [a,b], "wall_face_ids": [1,0]}
        result = self.inspect_readonly("accessibility_minimum_radius", **args)
        self.assertFalse(result["accessible"])
        self.close(result["clearance_mm"], 10)
        self.close(math.dist(*result["clearance_points"]), 10)
        self.assertTrue(self.inspect_readonly("accessibility_minimum_radius", **args, tool_diameter=8)["accessible"])
        self.rejected(lambda: self.session.analyze("accessibility_minimum_radius", {**args, "direction": [0,0,0]}))
        self.rejected(lambda: self.session.analyze("accessibility_minimum_radius", {**args, "tool_diameter": -1}))
        self.rejected(lambda: self.session.analyze("accessibility_minimum_radius", {"mode": "minimum_radius", "face_id": 0}))
        cube = self.create("box")
        tool = self.create("cylinder", origin=[5,5,0], radius=3, height=10, new_body=True)
        self.create("combine", operation="difference", target_body_id=cube, tool_body_ids=[tool], keep_tools=False)
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        from OCP.GeomAbs import GeomAbs_Cylinder
        from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
        from OCP.TopoDS import TopoDS
        faces = self.session.dag.safe._brep_features().subshapes(self.session.dag.body.raw, TopAbs_FACE)
        face = next(i for i,face in enumerate(faces) if BRepAdaptor_Surface(TopoDS.Face_s(face)).GetType() == GeomAbs_Cylinder and face.Orientation() == TopAbs_REVERSED)
        result = self.inspect_readonly("accessibility_minimum_radius", mode="minimum_radius", face_id=face)
        self.close(result["minimum_radius_mm"], 3)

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
                "press_pull", "fillet", "chamfer", "shell", "draft", "scale", "offset_face", "split_face", "split_body", "align", "move_copy", "delete_feature",
                "native_sweep", "native_loft", "rib", "web", "emboss", "coil_revolution_height", "coil_revolution_pitch", "coil_height_pitch", "coil_spiral", "pipe", "boundary_fill",
                "surface_extrude", "surface_revolve", "surface_sweep", "surface_loft", "surface_patch", "ruled_surface", "project_to_surface", "remove_faces", "replace_face", "draft_parting_line", "silhouette_split"} | set(viewer._hist.NATIVE_SURFACE_OPS))
            for schema in payload["native_brep"].values():
                self.assertEqual(set(schema["label"]), {"en", "zh-TW"})
                for spec in schema["params"].values():
                    self.assertIn("default", spec)
                    self.assertEqual(set(spec["label"]), {"en", "zh-TW"})
            self.assertEqual(len(payload["analyses"]), 8 + len(viewer.SESSION.dag.safe._brep_features().surface_modify.ANALYSES))
            self.assertTrue(all(schema["read_only"] for schema in payload["analyses"].values()))
            for op in ("sphere", "torus", "native_extrude"):
                code, result = request("/api/session/apply", {"op": op, "args": {}})
                self.assertEqual(code, 200, result)
                ident = result["active_body_id"]
                code, result = request("/api/session/edit", {"id": ident, "params": {"radius": 6} if op == "sphere"
                                        else {"minor_radius": 3} if op == "torus" else {"distance": 12}})
                self.assertEqual(code, 200, result)
            self.rejected(lambda: request("/api/session/apply", {"op": "native_extrude", "args": {"profile": []}})[1])
            self.rejected(lambda: request("/api/session/edit", {"id": ident, "params": {"distance": 0}})[1])
            self.assertEqual(payload["native_brep"]["surface_extrude"]["result_kind"], "sheet")
            self.assertEqual(payload["native_brep"]["project_to_surface"]["result_kind"], "curve")
            code, result = request("/api/session/apply", {"op": "surface_extrude", "args": {"new_body": False}})
            self.assertEqual(code, 200, result)
            self.assertEqual(result["kind"], "sheet")
            ident = result["active_body_id"]
            code, result = request("/api/session/edit", {"id": ident, "params": {"vector": [0, 0, 20]}})
            self.assertEqual(code, 200, result)
            self.sheet_metrics(200, 60, 1)
            self.rejected(lambda: request("/api/session/edit", {"id": ident, "params": {"vector": [0, 0, 0]}})[1])
            before = self.signature()
            code, analysis = request("/api/session/analyze", {"op": "measure", "params": {}})
            self.assertEqual(code, 200)
            self.close(analysis["distance_mm"], 10)
            self.assertEqual(self.signature(), before)
            self.rejected(lambda: request("/api/session/analyze", {"op": "measure", "params": {"b": [0,0,0]}})[1])
            self.roundtrip()


if __name__ == "__main__":
    unittest.main(verbosity=2)
