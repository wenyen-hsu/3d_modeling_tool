from __future__ import annotations

import copy
import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane, GeomAbs_Torus
from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID, TopAbs_VERTEX
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedMapOfShape
from OCP.TopoDS import TopoDS

sys.path.insert(0, str(Path(__file__).resolve().parent))

import viewer
import test_f2_thread_rows as thread_rows
from test_f2_hole_rows import circular_edges
from test_f2_pattern_rows import shape_signature

safe = viewer._hist._load_safe()


def mass(shape):
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    return props.Mass()


def subshapes(shape, kind):
    mapped = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, kind, mapped)
    return [mapped.FindKey(i) for i in range(1, mapped.Extent() + 1)]


class Round2SolidRowTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.session = viewer.Session(document_backup_path=Path(self.directory.name) / "saved.json")
        self.session.dag.load_definitions([])
        self.assertTrue(safe.occt_available())
        self.assertFalse(safe.usd_brep_available())

    def add(self, op, **params):
        self.session.apply(op, params)
        return self.session.dag.nodes[self.session.dag.order[-1]]

    def rejected(self, operation, message):
        error = thread_rows.ThreadRowTests.assert_rejected_unchanged(self, self.session, operation)
        self.assertIn(message, error)

    def solid(self, volume):
        body = self.session.dag.body
        self.assertEqual(body.backend, "occt")
        self.assertTrue(BRepCheck_Analyzer(body.raw).IsValid())
        self.assertEqual(len(subshapes(body.raw, TopAbs_SOLID)), 1)
        self.assertAlmostEqual(mass(body.raw), volume, delta=1e-6)
        return body

    def vector(self, actual, expected):
        self.assertEqual(len(actual), len(expected))
        for value, target in zip(actual, expected):
            self.assertAlmostEqual(value, target, delta=1e-7)

    def test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_SOLID_MODIFY_ALIGN_orientation(self):
        self.add("box", length=10, width=10, height=10)
        before = self.session.dag.body.copy()
        self.rejected(lambda: self.add("align", target_normal=[0, 0, 0]),
                      "gp_Dir() - input vector has zero norm")
        self.add("align", source_origin=[0, 0, 0], target_origin=[0, 0, 20],
                 source_normal=[0, 0, 1], target_normal=[0, 0, 1])
        after = self.solid(1000)
        self.assertEqual(len(subshapes(after.raw, TopAbs_FACE)), 6)
        vertices = [subshapes(body.raw, TopAbs_VERTEX) for body in (before, after)]
        self.assertEqual(len(vertices[0]), len(vertices[1]))
        for left, right in zip(*vertices):
            a, b = (BRep_Tool.Pnt_s(TopoDS.Vertex_s(vertex)).Coord() for vertex in (left, right))
            self.vector([y - x for x, y in zip(a, b)], [0, 0, 20])
        faces = [subshapes(body.raw, TopAbs_FACE) for body in (before, after)]
        for left, right in zip(*faces):
            a, b = (BRepAdaptor_Surface(TopoDS.Face_s(face)).Plane() for face in (left, right))
            for first, second in ((a.Axis(), b.Axis()), (a.XAxis(), b.XAxis()), (a.YAxis(), b.YAxis())):
                self.vector(first.Direction().Coord(), second.Direction().Coord())
            self.assertEqual(left.Orientation(), right.Orientation())
        self.vector(after.bounding_box(True)[0], [0, 0, 20])
        self.vector(after.bounding_box(True)[1], [10, 10, 30])

    def test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_PIPE_AND_BOUNDARY_FILL_PIPE_annuli(self):
        self.add("pipe", outer_radius=3, inner_radius=2, length=10)
        body = self.solid(50 * math.pi)
        cylinders, caps = [], []
        for raw in subshapes(body.raw, TopAbs_FACE):
            face = TopoDS.Face_s(raw)
            surface = BRepAdaptor_Surface(face)
            if surface.GetType() == GeomAbs_Cylinder:
                cylinder = surface.Cylinder()
                cylinders.append(cylinder.Radius())
                self.vector(cylinder.Axis().Direction().Coord(), [0, 0, 1])
                self.vector(cylinder.Location().Coord()[:2], [0, 0])
            else:
                self.assertEqual(surface.GetType(), GeomAbs_Plane)
                z = round(surface.Plane().Location().Z(), 6)
                caps.append(z)
                self.assertEqual(circular_edges(face), {(0, 0, z, 2), (0, 0, z, 3)})
                props = GProp_GProps()
                BRepGProp.SurfaceProperties_s(face, props)
                self.assertAlmostEqual(props.Mass(), 5 * math.pi, delta=1e-7)
        self.assertEqual(sorted(cylinders), [2, 3])
        self.assertEqual(sorted(caps), [0, 10])
        self.rejected(lambda: self.add("pipe", inner_radius=3), "pipe requires positive wall thickness")

    def attached(self, op, increment, invalid, message):
        first = self.add("box", length=2, width=10, height=10).id
        second = self.add("box", origin=[12, 0, 0], length=2, width=10, height=10, new_body=True).id
        self.add("combine", operation="union", target_body_id=first, tool_body_ids=[second], keep_tools=False)
        host = self.session.dag.body.copy()
        self.assertAlmostEqual(mass(host.raw), 400, delta=1e-6)
        self.rejected(lambda: self.add(op, **invalid), message)
        features = self.session.dag.safe._brep_features()
        native_prism = features.prism
        captured = []

        def capture(*args, **kwargs):
            tool = native_prism(*args, **kwargs)
            captured.append(tool)
            return tool

        with patch.object(features, "prism", side_effect=capture):
            self.add(op)
        result = self.solid(400 + increment)
        self.assertEqual(len(captured), 1)
        tool = captured[0]
        self.assertTrue(BRepCheck_Analyzer(tool).IsValid())
        self.assertAlmostEqual(mass(tool), increment, delta=1e-6)
        common = BRepAlgoAPI_Common(host.raw, tool)
        self.assertTrue(common.IsDone())
        self.assertAlmostEqual(mass(common.Shape()), 0, delta=1e-7)
        delta = BRepAlgoAPI_Cut(result.raw, host.raw)
        self.assertTrue(delta.IsDone())
        self.assertAlmostEqual(mass(delta.Shape()), increment, delta=1e-6)

    def test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_SOLIDS_FROM_SKETCHES_RIB_overlap(self):
        self.attached("rib", 200, {"center": [25, 5, 0]},
                      "rib must connect the host into one solid; detached features are refused")

    def test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_SOLIDS_FROM_SKETCHES_WEB_overlap(self):
        self.attached("web", 400, {"thickness": 0}, "invalid thickness")

    def test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_SOLIDS_FROM_SKETCHES_SWEEP_path_length(self):
        self.add("native_sweep", radius=2, path_radius=10, angle_deg=90)
        body = self.solid(20 * math.pi**2)
        caps, lateral = [], []
        for raw in subshapes(body.raw, TopAbs_FACE):
            surface = BRepAdaptor_Surface(TopoDS.Face_s(raw))
            if surface.GetType() == GeomAbs_Plane:
                caps.append(surface.Plane())
            else:
                self.assertEqual(surface.GetType(), GeomAbs_Torus)
                lateral.append(surface)
        self.assertEqual(len(lateral), 1)
        surface = lateral[0]
        self.assertEqual(surface.Torus().MajorRadius(), 10)
        self.assertEqual(surface.Torus().MinorRadius(), 2)
        length = surface.Torus().MajorRadius() * abs(surface.LastUParameter() - surface.FirstUParameter())
        self.assertAlmostEqual(length, 5 * math.pi, delta=1e-7)
        self.assertEqual(len(caps), 2)
        for plane in caps:
            origin, normal = plane.Location().Coord(), plane.Axis().Direction().Coord()
            self.assertAlmostEqual(math.hypot(*origin[:2]), 10, delta=1e-7)
            tangent = [-origin[1] / 10, origin[0] / 10, 0]
            self.assertAlmostEqual(abs(sum(a*b for a, b in zip(tangent, normal))), 1, delta=1e-7)
        self.rejected(lambda: self.add("native_sweep", radius=11),
                      "profile radius reaches the arc center: self-intersecting sweep")

    def test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_COIL_HEIGHT_AND_PITCH_envelope(self):
        for height, turns in ((20, 4), (19, 3.8)):
            with self.subTest(height=height):
                node = self.add("coil_height_pitch", height=height, pitch=5)
                body = self.session.dag.body.copy()
                metrics = safe.native_path_metrics(node.op, node.params)
                self.assertEqual(metrics["revolutions"], turns)
                self.assertEqual(node.params["height"], height)
                self.assertEqual(node.params["pitch"], 5)
                caps = []
                for raw in subshapes(body.raw, TopAbs_FACE):
                    if BRepAdaptor_Surface(TopoDS.Face_s(raw)).GetType() == GeomAbs_Plane:
                        props = GProp_GProps()
                        BRepGProp.SurfaceProperties_s(TopoDS.Face_s(raw), props)
                        caps.append(props.CentreOfMass().Z())
                self.assertEqual(len(caps), 2)
                self.assertAlmostEqual(max(caps) - min(caps), height, delta=1e-7)
                self.rejected(lambda: self.add("coil_height_pitch", pitch=0), "invalid pitch")
                height_document = self.session.save_document()
                other = self.add("coil_revolution_height", revolutions=turns, height=height)
                self.assertNotEqual(node.op, other.op)
                self.assertEqual(other.params["revolutions"], turns)
                self.assertEqual(other.params["height"], height)
                self.assertEqual(shape_signature(body), shape_signature(self.session.dag.body))
                for a, b in zip(body.bounding_box(True), self.session.dag.body.bounding_box(True)):
                    self.vector(a, b)
                saved = self.session.save_document()
                self.assertEqual(height_document["history"][-1]["op"], "coil_height_pitch")
                self.assertEqual(saved["history"][-1]["op"], "coil_revolution_height")
                reopened = viewer.Session()
                reopened.load_document(height_document)
                self.assertEqual(shape_signature(reopened.dag.body), shape_signature(body))

    def test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_PATTERN_AND_MIRROR_CONSTRUCTION_GEOMETRY_PATTERN_nonfinite_spacing(self):
        self.add("box", length=10, width=10, height=10)
        self.add("plane_xy")
        sketch = self.add("sketch", points={"a": [0, 0], "b": [1, 0]},
                          lines={"line": ["a", "b"]}, construction=["line"], constraints=[])
        self.assertEqual(sketch.params["construction"], ["line"])
        self.add("pattern_construction", seed_kind="plane", seed_ref="world-xy", count=3, spacing=5)
        node_id = self.session.dag.order[-1]
        works = copy.deepcopy(self.session.dag.works.as_dict())
        sketches = {node.id: copy.deepcopy(node.params) for node in self.session.dag.nodes.values() if node.op == "sketch"}
        for spacing in (float("nan"), float("inf"), float("-inf")):
            for operation in (lambda: self.session.edit(node_id, {"spacing": spacing}),
                              lambda: self.add("pattern_construction", seed_kind="plane", seed_ref="world-xy", count=3, spacing=spacing)):
                self.rejected(operation, "construction pattern spacing must be a finite number")
                self.assertEqual(self.session.dag.works.as_dict(), works)
                self.assertEqual({node.id: node.params for node in self.session.dag.nodes.values() if node.op == "sketch"}, sketches)

    def test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_PATTERN_AND_MIRROR_PATTERN_ON_PATH_stations(self):
        self.add("box", origin=[0, 0, 0], length=10, width=10, height=10)
        source = self.session.dag.body.copy()
        self.rejected(lambda: self.add("pattern_path", count=3, path_start=[0, 0, 0], path_end=[0, 0, 0]),
                      "pattern_path: path endpoints must be distinct")
        self.add("pattern_path", count=3, path_start=[0, 0, 0], path_end=[24, 0, 0], result_mode="separate")
        bodies = self.session.dag.bodies
        self.assertEqual(len(bodies), 3)
        self.assertAlmostEqual(sum(mass(body.raw) for body in bodies.values()), 3000, delta=1e-6)
        boxes = sorted(body.bounding_box(True) for body in bodies.values())
        for (lo, hi), x in zip(boxes, (0, 12, 24)):
            self.vector(lo, [x, 0, 0])
            self.vector(hi, [x+10, 10, 10])
        for (_, left), (right, _) in zip(boxes, boxes[1:]):
            self.assertAlmostEqual(right[0] - left[0], 2, delta=1e-7)
        for body in bodies.values():
            self.assertTrue(BRepCheck_Analyzer(body.raw).IsValid())
            self.assertEqual(len(subshapes(body.raw, TopAbs_SOLID)), 1)
            self.assertAlmostEqual(mass(body.raw), mass(source.raw), delta=1e-6)


if __name__ == "__main__":
    unittest.main()
