"""F1 ledger batches F1-006..F1-016: exact row recipes, independent OCCT/analytic oracles from the saved
native bytes, and row-specific invalid cases that leave the document signature and saved bytes unchanged."""
from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "phase3"))

import sketch_profiles as sp
import test_f1_rows as f1
import test_selection_filters as tsf
import test_sketch3d as t3
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_EDGE, TopAbs_VERTEX
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.BRep import BRep_Tool
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt, gp_Vec
from viewer import Session, _parse_document_bytes

XY = {"name": "world-xy", "kind": "xy", "origin": [0.0, 0.0, 0.0], "normal": [0.0, 0.0, 1.0], "xdir": [1.0, 0.0, 0.0]}
EXACT = 1e-9
COLLECTIONS = ("lines", "circles", "arcs", "ellipses", "conics", "splines")


def occt_volume(shape) -> float:
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    return props.Mass()


def face_props(face):
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, props)
    c = props.CentreOfMass()
    return props.Mass(), (c.X(), c.Y(), c.Z())


def point_edge_distance(point, edge) -> float:
    vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(*(list(point) + [0.0] * (3 - len(point))))).Vertex()
    dist = BRepExtrema_DistShapeShape(vertex, edge)
    assert dist.IsDone()
    return dist.Value()


def edge_samples(edge, n=81):
    curve = BRepAdaptor_Curve(edge)
    lo, hi = curve.FirstParameter(), curve.LastParameter()
    return [(lambda p: (p.X(), p.Y(), p.Z()))(curve.Value(lo + (hi - lo) * i / (n - 1))) for i in range(n)]


def conic_discriminant(points) -> float:
    """B^2-4AC of the least-squares general conic through the samples (coordinates scaled to unit size)."""
    pts = np.asarray(points, dtype=float)[:, :2] / 20.0
    x, y = pts[:, 0], pts[:, 1]
    design = np.column_stack([x * x, x * y, y * y, x, y, np.ones_like(x)])
    coeff = np.linalg.svd(design)[2][-1]
    coeff = coeff / np.linalg.norm(coeff)
    a, b, c = coeff[:3]
    return float(b * b - 4 * a * c)


class SavedBytesHarness(f1.RowHarness):
    """Oracles read the product's saved native bytes back; rejections must keep those bytes and SHA-256."""

    plane = XY

    def setUp(self) -> None:
        super().setUp()
        self.start_sketch(self.plane)

    def start_sketch(self, plane):
        import sketch as skmod
        sk = skmod.empty_sketch(plane)
        sk["points"]["seed"] = [-50.0, -50.0]
        result = self.session.apply("sketch", sk)
        self.assertIs(result.get("ok", True), True, result.get("error"))

    def call(self, action: str, **arguments) -> dict:
        result = self.session.sketch_action(action, {"action": action, **arguments})
        self.assertIs(result["ok"], True, result.get("error"))
        return result["sketch"]

    def saved_document(self) -> tuple[bytes, dict]:
        raw = self.session.save_document_to_backup()
        self.assertEqual(self.backup.read_bytes(), raw)
        return raw, _parse_document_bytes(raw)

    def saved_sketch(self) -> dict:
        _, document = self.saved_document()
        return copy.deepcopy([h for h in document["history"] if h["op"] == "sketch"][-1]["params"])

    def edge(self, sk: dict, eid: str):
        collection = next(c for c in COLLECTIONS if eid in sk.get(c, {}))
        return sp.entity_edge(sk, collection, sk[collection][eid], sk.get("plane") or XY)

    def new_ids(self, before: dict, after: dict, collection: str) -> list:
        return [k for k in after.get(collection, {}) if k not in before.get(collection, {})]

    def reject(self, action: str, arguments: dict, expected: str) -> str:
        raw = self.session.save_document_to_backup()
        sha, before = hashlib.sha256(raw).hexdigest(), self.signature()
        try:
            result = self.session.sketch_action(action, {"action": action, **arguments})
        except AssertionError:
            raise
        except Exception as error:
            message = str(error)
        else:
            self.assertIs(result["ok"], False, f"invalid case accepted: {arguments}")
            message = result["error"]
        self.assertIn(expected, message)
        self.assertEqual(self.signature(), before)
        self.assertEqual(self.backup.read_bytes(), raw)
        self.assertEqual(hashlib.sha256(self.backup.read_bytes()).hexdigest(), sha)
        self.assertEqual(self.session.save_document_to_backup(), raw, "Save after the rejection changed bytes")
        return message

    def reject_call(self, call, expected: str) -> str:
        raw = self.session.save_document_to_backup()
        sha, before = hashlib.sha256(raw).hexdigest(), self.signature()
        try:
            result = call()
        except AssertionError:
            raise
        except Exception as error:
            message = str(error)
        else:
            self.assertIs(result.get("ok"), False, f"invalid case accepted: {result.get('error')}")
            message = str(result.get("error"))
        self.assertIn(expected, message)
        self.assertEqual(self.signature(), before)
        self.assertEqual(self.backup.read_bytes(), raw)
        self.assertEqual(hashlib.sha256(self.backup.read_bytes()).hexdigest(), sha)
        self.assertEqual(self.session.save_document_to_backup(), raw, "Save after the rejection changed bytes")
        return message

    def add_line(self, a, b) -> str:
        before = self.current()
        after = self.call("line", a=a, b=b)
        (lid,) = self.new_ids(before, after, "lines")
        return lid

    def assert_xy(self, actual, expected, tol=EXACT):
        self.assertLess(math.dist(actual[:2], expected[:2]), tol, (actual, expected))


# F1-008 Circle
class F1CircleRows(SavedBytesHarness):
    def circle(self, sk, cid):
        circ = BRepAdaptor_Curve(self.edge(sk, cid)).Circle()
        loc = circ.Location()
        return (loc.X(), loc.Y(), loc.Z()), circ.Radius()

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_CIRCLE_2_POINT_CIRCLE(self):
        before = self.current()
        self.call("circle_two_point", a=[-5, 0], b=[5, 0])
        sk = self.saved_sketch()
        (cid,) = self.new_ids(before, sk, "circles")
        center, radius = self.circle(sk, cid)
        self.assert_xy(center, (0, 0))
        self.assertAlmostEqual(radius, 5.0, places=12)
        for endpoint in ((-5, 0), (5, 0)):
            self.assertLess(point_edge_distance(endpoint, self.edge(sk, cid)), 1e-9)
        self.reject("circle_two_point", {"a": [5, 0], "b": [5, 0]}, "distance must be finite and positive")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_CIRCLE_2_TANGENT_CIRCLE(self):
        y0 = self.add_line([0, 0], [20, 0])
        y10 = self.add_line([20, 10], [0, 10])
        for lid in (y0, y10):
            self.call("constrain", kind="fix", a=lid)
        before = self.current()
        self.call("circle_two_tangent", first=y0, second=y10, radius=5, sides=[1, 1], near=[5, 5])
        sk = self.saved_sketch()
        (cid,) = self.new_ids(before, sk, "circles")
        center, radius = self.circle(sk, cid)
        self.assert_xy(center, (5, 5))
        self.assertAlmostEqual(radius, 5.0, places=12)
        for lid in (y0, y10):
            line = BRepAdaptor_Curve(self.edge(sk, lid)).Line()
            self.assertAlmostEqual(line.Distance(gp_Pnt(*center)), radius, places=12)
            self.assertLess(BRepExtrema_DistShapeShape(self.edge(sk, cid), self.edge(sk, lid)).Value(), 1e-9)
        y11 = self.add_line([20, 11], [0, 11])
        self.call("constrain", kind="fix", a=y11)
        self.reject("circle_two_tangent", {"first": y0, "second": y11, "radius": 5, "sides": [1, 1], "near": [5, 5]},
                    "radius does not fit between the parallel lines")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_CIRCLE_3_POINT_CIRCLE(self):
        before = self.current()
        self.call("circle_three_point", a=[5, 0], b=[0, 5], c=[-5, 0])
        sk = self.saved_sketch()
        (cid,) = self.new_ids(before, sk, "circles")
        center, radius = self.circle(sk, cid)
        self.assert_xy(center, (0, 0))
        self.assertAlmostEqual(radius, 5.0, places=12)
        for p in ((5, 0), (0, 5), (-5, 0)):
            self.assertLess(point_edge_distance(p, self.edge(sk, cid)), 1e-9)
        self.reject("circle_three_point", {"a": [0, 0], "b": [5, 0], "c": [10, 0]}, "three points are collinear")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_CIRCLE_3_TANGENT_CIRCLE(self):
        lines = [self.add_line([0, 20], [0, 0]), self.add_line([0, 0], [20, 0]), self.add_line([20, 0], [0, 20])]
        before = self.current()
        self.call("circle_three_tangent", first=lines[0], second=lines[1], third=lines[2])
        sk = self.saved_sketch()
        (cid,) = self.new_ids(before, sk, "circles")
        center, radius = self.circle(sk, cid)
        r = 20 / (2 + math.sqrt(2))
        self.assert_xy(center, (r, r))
        self.assertAlmostEqual(radius, r, places=12)
        for lid in lines:
            self.assertAlmostEqual(BRepAdaptor_Curve(self.edge(sk, lid)).Line().Distance(gp_Pnt(*center)), r, places=12)
            self.assertLess(BRepExtrema_DistShapeShape(self.edge(sk, cid), self.edge(sk, lid)).Value(), 1e-9)
        parallel = [self.add_line([x, 0], [x, 10]) for x in (0, 2, 4)]
        self.reject("circle_three_tangent", dict(zip(("first", "second", "third"), parallel)),
                    "parallel lines do not have a unique intersection")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_CIRCLE_CENTER_DIAMETER_CIRCLE(self):
        before = self.current()
        self.call("circle_center_diameter", center=[0, 0], diameter=10)
        sk = self.saved_sketch()
        (cid,) = self.new_ids(before, sk, "circles")
        center, radius = self.circle(sk, cid)
        self.assert_xy(center, (0, 0))
        self.assertAlmostEqual(radius, 5.0, places=12)
        self.assertAlmostEqual(GCPnts_AbscissaPoint.Length_s(BRepAdaptor_Curve(self.edge(sk, cid))), 10 * math.pi, places=9)
        self.reject("circle_center_diameter", {"center": [0, 0], "diameter": 0}, "distance must be finite and positive")


# F1-009 Arc
class F1ArcRows(SavedBytesHarness):
    def arc(self, sk, aid):
        curve = BRepAdaptor_Curve(self.edge(sk, aid))
        circ = curve.Circle()
        loc = circ.Location()
        return curve, (loc.X(), loc.Y()), circ.Radius()

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_ARC_3_POINT_ARC(self):
        before = self.current()
        self.call("arc_three_point", start=[0, 0], through=[5, 5], end=[10, 0])
        sk = self.saved_sketch()
        (aid,) = self.new_ids(before, sk, "arcs")
        curve, center, radius = self.arc(sk, aid)
        self.assert_xy(center, (5, 0))
        self.assertAlmostEqual(radius, 5.0, places=12)
        for p in ((0, 0), (5, 5), (10, 0)):
            self.assertLess(point_edge_distance(p, self.edge(sk, aid)), 1e-9)
        samples = edge_samples(self.edge(sk, aid))
        self.assertGreaterEqual(min(p[1] for p in samples), -1e-9, "arc must be the upper half circle")
        self.assertAlmostEqual(curve.LastParameter() - curve.FirstParameter(), math.pi, places=12)
        self.reject("arc_three_point", {"start": [0, 0], "through": [5, 0], "end": [10, 0]}, "three points are collinear")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_ARC_CENTER_POINT_ARC(self):
        before = self.current()
        self.call("arc_center_point", center=[0, 0], start=[5, 0], end_angle_point=[0, 5], ccw=True)
        sk = self.saved_sketch()
        (aid,) = self.new_ids(before, sk, "arcs")
        curve, center, radius = self.arc(sk, aid)
        self.assert_xy(center, (0, 0))
        self.assertAlmostEqual(radius, 5.0, places=12)
        self.assertAlmostEqual(math.degrees(curve.LastParameter() - curve.FirstParameter()), 90.0, places=9)
        first, last = curve.Value(curve.FirstParameter()), curve.Value(curve.LastParameter())
        self.assert_xy((first.X(), first.Y()), (5, 0))
        self.assert_xy((last.X(), last.Y()), (0, 5))
        arc = sk["arcs"][aid]
        self.assertEqual((sk["points"][arc["start"]], sk["points"][arc["end"]]), ([5.0, 0.0], [0.0, 5.0]))
        self.reject("arc_center_point", {"center": [0, 0], "start": [0, 0], "end_angle_point": [0, 5]},
                    "distance must be finite and positive")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_ARC_TANGENT_ARC(self):
        lid = self.add_line([-10, 0], [0, 0])
        before = self.current()
        self.call("arc_tangent", source=lid, end=[5, 5])
        sk = self.saved_sketch()
        (aid,) = self.new_ids(before, sk, "arcs")
        curve, center, radius = self.arc(sk, aid)
        self.assert_xy(center, (0, 5))
        self.assertAlmostEqual(radius, 5.0, places=12)
        p, d = gp_Pnt(), gp_Vec()
        curve.D1(curve.FirstParameter(), p, d)
        self.assert_xy((p.X(), p.Y()), (0, 0))
        self.assert_xy((d.X() / d.Magnitude(), d.Y() / d.Magnitude()), (1, 0))
        self.assertAlmostEqual(math.degrees(curve.LastParameter() - curve.FirstParameter()), 90.0, places=9)
        self.reject("arc_tangent", {"source": "L_MISSING", "end": [5, 5]}, "tangent source L_MISSING does not exist")
        self.reject("arc_tangent", {"source": lid, "end": [0, 0]}, "tangent arc is straight or degenerate")


# F1-010 Polygon
class F1PolygonRows(SavedBytesHarness):
    def polygon(self, before):
        sk = self.saved_sketch()
        lids = self.new_ids(before, sk, "lines")
        self.assertEqual(len(lids), 6)
        (face,) = sp.profile_faces(sk, XY)
        vertices = sorted({tuple(sk["points"][pid]) for lid in lids for pid in sk["lines"][lid]})
        self.assertEqual(len(vertices), 6)
        return sk, lids, face, vertices

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_POLYGON_CIRCUMSCRIBED_POLYGON(self):
        before = self.current()
        self.call("polygon_circumscribed", center=[0, 0], sides=6, apothem=10)
        sk, lids, face, vertices = self.polygon(before)
        for v in vertices:
            self.assertAlmostEqual(math.hypot(*v), 10 / math.cos(math.radians(30)), places=12)
        for lid in lids:
            self.assertAlmostEqual(BRepAdaptor_Curve(self.edge(sk, lid)).Line().Distance(gp_Pnt(0, 0, 0)), 10.0, places=12)
        area, centroid = face_props(face)
        self.assertAlmostEqual(area, 6 * 10 * (10 * math.tan(math.radians(30))), places=9)
        self.reject("polygon_circumscribed", {"center": [0, 0], "sides": 2, "apothem": 10}, "polygon needs at least three sides")
        self.reject("polygon_circumscribed", {"center": [0, 0], "sides": 6, "apothem": 0}, "distance must be finite and positive")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_POLYGON_EDGE_POLYGON(self):
        before = self.current()
        self.call("polygon_edge", a=[0, 0], b=[10, 0], sides=6)
        sk, lids, face, vertices = self.polygon(before)
        self.assertIn((0.0, 0.0), [tuple(round(c, 12) + 0.0 for c in v) for v in vertices])
        first = next(lid for lid in lids if {tuple(map(lambda c: round(c, 9) + 0.0, sk["points"][p]))
                                            for p in sk["lines"][lid]} == {(0.0, 0.0), (10.0, 0.0)})
        self.assertAlmostEqual(GCPnts_AbscissaPoint.Length_s(BRepAdaptor_Curve(self.edge(sk, first))), 10.0, places=12)
        area, centroid = face_props(face)
        self.assertAlmostEqual(area, 150 * math.sqrt(3), places=9)
        self.assert_xy(centroid, (5, 5 * math.sqrt(3)))
        self.reject("polygon_edge", {"a": [0, 0], "b": [0, 0], "sides": 6}, "degenerate direction")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_POLYGON_INSCRIBED_POLYGON(self):
        before = self.current()
        self.call("polygon_inscribed", center=[0, 0], sides=6, radius=10)
        sk, lids, face, vertices = self.polygon(before)
        self.assertLess(min(math.dist(v, (10, 0)) for v in vertices), EXACT)
        for v in vertices:
            self.assertAlmostEqual(math.hypot(*v), 10.0, places=12)
        for lid in lids:
            self.assertAlmostEqual(GCPnts_AbscissaPoint.Length_s(BRepAdaptor_Curve(self.edge(sk, lid))), 10.0, places=12)
        area, centroid = face_props(face)
        self.assertAlmostEqual(area, 150 * math.sqrt(3), places=9)
        self.assert_xy(centroid, (0, 0))
        self.reject("polygon_inscribed", {"center": [0, 0], "sides": 2, "radius": 10}, "polygon needs at least three sides")
        self.reject("polygon_inscribed", {"center": [0, 0], "sides": 6, "radius": 0}, "radius must be finite and positive")


# F1-012 Construction linetype, F1-013 Lines
class F1LineRows(SavedBytesHarness):
    def open_u(self):
        for a, b in (([0, 0], [0, 5]), ([0, 5], [10, 5]), ([10, 5], [10, 0])):
            self.add_line(a, b)

    def assert_no_profile(self, sk):
        with self.assertRaisesRegex(ValueError, "no non-construction closed profile|no closed"):
            sp.profile_faces(sk, XY)

    def endpoints(self, sk, lid):
        curve = BRepAdaptor_Curve(self.edge(sk, lid))
        a, b = curve.Value(curve.FirstParameter()), curve.Value(curve.LastParameter())
        return (a.X(), a.Y()), (b.X(), b.Y()), GCPnts_AbscissaPoint.Length_s(curve)

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_CONSTRUCTION_LINETYPE_IN_SKETCH_CENTERLINE(self):
        self.open_u()
        before = self.current()
        self.call("centerline", a=[0, 0], b=[10, 0])
        sk = self.saved_sketch()
        (lid,) = self.new_ids(before, sk, "lines")
        self.assertEqual([sk["points"][p] for p in sk["lines"][lid]], [[0.0, 0.0], [10.0, 0.0]])
        a, b, length = self.endpoints(sk, lid)
        self.assert_xy(a, (0, 0)); self.assert_xy(b, (10, 0))
        self.assertAlmostEqual(length, 10.0, places=12)
        self.assertIn(lid, sk["construction"]); self.assertIn(lid, sk["centerlines"])
        self.assert_no_profile(sk)
        self.reject("centerline", {"a": [3, 3], "b": [3, 3]}, "line endpoints coincide")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_CONSTRUCTION_LINETYPE_IN_SKETCH_NORMAL_CONSTRUCTION_TOGGLE(self):
        self.open_u()
        lid = self.add_line([0, 0], [10, 0])
        sk = self.saved_sketch()
        ends = [sk["points"][p] for p in sk["lines"][lid]]
        self.assertEqual(ends, [[0.0, 0.0], [10.0, 0.0]])
        (face,) = sp.profile_faces(sk, XY)
        self.assertAlmostEqual(face_props(face)[0], 50.0, places=9)
        self.call("construction_toggle", ids=[lid])
        sk = self.saved_sketch()
        self.assertIn(lid, sk["construction"])
        self.assertEqual([sk["points"][p] for p in sk["lines"][lid]], ends)
        self.assert_no_profile(sk)
        self.call("construction_toggle", ids=[lid])
        sk = self.saved_sketch()
        self.assertNotIn(lid, sk["construction"])
        self.assertEqual([sk["points"][p] for p in sk["lines"][lid]], ends)
        (face,) = sp.profile_faces(sk, XY)
        self.assertAlmostEqual(face_props(face)[0], 50.0, places=9)
        deleted = self.add_line([0, 20], [5, 20])
        self.session.undo()
        self.assertNotIn(deleted, self.current()["lines"])
        self.reject("construction_toggle", {"ids": [deleted]}, f"unknown entity {deleted}")

    def test_CMD_SK_LINE(self):
        before = self.current()
        self.call("line", a=[0, 0], b=[10, 0])
        sk = self.saved_sketch()
        (lid,) = self.new_ids(before, sk, "lines")
        self.assertEqual(len(sk["lines"]) - len(before["lines"]), 1)
        self.assertEqual([sk["points"][p] for p in sk["lines"][lid]], [[0.0, 0.0], [10.0, 0.0]])
        a, b, length = self.endpoints(sk, lid)
        self.assert_xy(a, (0, 0)); self.assert_xy(b, (10, 0))
        self.assertAlmostEqual(length, 10.0, places=12)
        self.reject("line", {"a": [3, 3], "b": [3, 3]}, "degenerate")

    def test_CMD_SK_MIDPOINT_LINE(self):
        before = self.current()
        self.call("midpoint_line", center=[5, 0], end=[10, 0])
        sk = self.saved_sketch()
        (lid,) = self.new_ids(before, sk, "lines")
        self.assertEqual([sk["points"][p] for p in sk["lines"][lid]], [[0.0, 0.0], [10.0, 0.0]])
        a, b, length = self.endpoints(sk, lid)
        self.assert_xy(a, (0, 0)); self.assert_xy(b, (10, 0))
        self.assertAlmostEqual(length, 10.0, places=12)
        curve = BRepAdaptor_Curve(self.edge(sk, lid))
        mid = curve.Value((curve.FirstParameter() + curve.LastParameter()) / 2)
        self.assert_xy((mid.X(), mid.Y()), (5, 0))
        self.assertTrue(any(c["kind"] == "midpoint" and c["b"] == lid and sk["points"][c["a"]] == [5.0, 0.0]
                            for c in sk["constraints"]))
        self.reject("midpoint_line", {"center": [5, 0], "end": [5, 0]}, "line endpoints coincide")


# F1-014 Conic Curve
class F1ConicRows(SavedBytesHarness):
    def run_conic(self, rho, kind):
        before = self.current()
        self.call("conic", start=[0, 0], end=[20, 0], apex=[10, 10], rho=rho)
        sk = self.saved_sketch()
        (qid,) = self.new_ids(before, sk, "conics")
        row = sk["conics"][qid]
        self.assertEqual(set(row), {"start", "end", "apex", "rho"}, "shoulder must not be stored as an input")
        self.assertEqual([sk["points"][row[k]] for k in ("start", "end", "apex")], [[0.0, 0.0], [20.0, 0.0], [10.0, 10.0]])
        self.assertAlmostEqual(row["rho"] / (1 - row["rho"]), rho / (1 - rho), places=12)
        edge = self.edge(sk, qid)
        curve = BRepAdaptor_Curve(edge)
        mid = curve.Value((curve.FirstParameter() + curve.LastParameter()) / 2)
        self.assert_xy((mid.X(), mid.Y()), (10, 10 * rho), 1e-9)
        first, last = curve.Value(curve.FirstParameter()), curve.Value(curve.LastParameter())
        self.assert_xy((first.X(), first.Y()), (0, 0)); self.assert_xy((last.X(), last.Y()), (20, 0))
        disc = conic_discriminant(edge_samples(edge, 101))
        if kind == "parabola":
            self.assertLess(abs(disc), 1e-8, disc)
        elif kind == "ellipse":
            self.assertLess(disc, -1e-3, disc)
        else:
            self.assertGreater(disc, 1e-3, disc)
        self.reject("conic", {"start": [0, 0], "end": [20, 0], "apex": [10, 10], "rho": rho, "shoulder": [10, 10 * rho]},
                    "unknown arguments for conic: shoulder")
        self.reject("conic", {"start": [0, 0], "end": [20, 0], "apex": [10, 10], "rho": 1}, "conic rho must be between zero and one")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_CONIC_CURVE_RHO_ABOVE_0_5(self):
        self.run_conic(0.6, "hyperbola")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_CONIC_CURVE_RHO_BELOW_0_5(self):
        self.run_conic(0.4, "ellipse")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_CONIC_CURVE_RHO_EQUAL_TO_0_5(self):
        self.run_conic(0.5, "parabola")


# F1-015 Project / Intersect
class F1ProjectionRows(SavedBytesHarness):
    def setUp(self) -> None:
        f1.RowHarness.setUp(self)
        self.session.apply("box", {"origin": [0, 0, 0], "length": 10, "width": 10, "height": 10})
        self.body_id = self.session.dag.active_body_id
        self.box_node = self.session.dag.to_list()[-1]["id"]

    def source_state(self):
        body = self.session.dag.bodies[self.body_id]
        return occt_volume(body.raw), [list(v) for v in body.bounding_box()]

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_PROJECT_INCLUDE_INTERSECT_PROJECT(self):
        self.start_sketch(XY)
        frames = self.session.payload()["edge_frames"]
        edge_id = next(f["id"] for f in frames if {tuple(f["start"]), tuple(f["end"])} == {(0, 0, 10), (10, 0, 10)})
        source = self.source_state()
        self.assertAlmostEqual(source[0], 1000.0, places=9)
        before = self.current()
        self.call("project", sources=[{"kind": "edge", "body_id": self.body_id, "id": edge_id}], linked=True,
                  topology_revision=self.session.payload()["topology_revision"])
        sk = self.saved_sketch()
        (lid,) = self.new_ids(before, sk, "lines")
        ends = sorted(tuple(sk["points"][p]) for p in sk["lines"][lid])
        self.assertEqual(ends, [(0.0, 0.0), (10.0, 0.0)])
        curve = BRepAdaptor_Curve(self.edge(sk, lid))
        self.assertAlmostEqual(GCPnts_AbscissaPoint.Length_s(curve), 10.0, places=12)
        for t in (curve.FirstParameter(), curve.LastParameter()):
            self.assertAlmostEqual(curve.Value(t).Z(), 0.0, places=12)
        self.assertEqual(self.source_state(), source)
        (link,) = sk["projected"].values()
        self.assertIs(link["linked"], True)
        self.assertEqual(link["sources"], [{"kind": "edge", "body_id": self.body_id, "id": edge_id}])
        self.assertNotIn("topology_revision", link)
        params = copy.deepcopy(self.session.dag.nodes[self.box_node].params)
        params["length"] = 20
        self.assertTrue(self.session.edit(self.box_node, params)["ok"])
        moved = self.current()
        self.assertEqual(sorted(tuple(moved["points"][p]) for lid2 in self.new_ids(before, moved, "lines")
                                for p in moved["lines"][lid2]), [(0.0, 0.0), (20.0, 0.0)])
        self.assertTrue(self.session.undo()["ok"])
        self.assertEqual(sorted(tuple(self.current()["points"][p]) for p in self.current()["lines"][lid]), ends)
        _, document = self.saved_document()
        reopened = Session()
        self.assertTrue(reopened.load_document(document)["ok"])
        self.assertEqual(reopened.payload()["sketch"]["projected"], self.current()["projected"])
        self.assertTrue(reopened.edit(self.box_node, params)["ok"])
        sk = reopened.payload()["sketch"]
        self.assertEqual(sorted(tuple(sk["points"][p]) for p in sk["lines"][lid]), [(0.0, 0.0), (20.0, 0.0)])

    def test_project_rejects_stale_pick_at_reused_ordinal(self):
        def endpoints(edge):
            return {tuple(round(c, 9) for c in edge[name]) for name in ("start", "end")}

        before = self.session.payload()
        removed = {(10, 0, 10), (10, 10, 10)}
        surviving = {(0, 10, 10), (10, 10, 10)}
        source = next(f for f in before["edge_frames"] if endpoints(f) == removed)
        old_survivor = next(f for f in before["edge_frames"] if endpoints(f) == surviving)
        self.assertNotEqual(source["id"], old_survivor["id"])
        pick = {"kind": "edge", "body_id": self.body_id, "id": source["id"]}
        token = before["topology_revision"]
        self.assertTrue(token)
        self.assertEqual(self.http_post("/api/session/select", {**pick, "topology_revision": token})["status"], 200)
        result = self.session.apply("chamfer", {
            "query": {"kind": "edge", "near": [10, 5, 10], "direction": [0, 1, 0]}, "distance": 1,
        })
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(result["active_body_id"], self.body_id)
        self.assertNotEqual(result["topology_revision"], token)
        self.assertFalse(any(endpoints(f) == removed for f in result["edge_frames"]))
        self.assertEqual(endpoints(next(f for f in result["edge_frames"] if f["id"] == pick["id"])), surviving)

        project = {"action": "project", "sources": [pick], "linked": True}
        stale = {**project, "topology_revision": token}
        self.assertIsNone(self.session.dag.sketch_node_id())
        failure = self.http_post("/api/sketch", stale)
        self.assertEqual(failure["status"], 400)
        self.assertIn("stale", failure["error"])
        self.assertIsNone(self.session.dag.sketch_node_id())

        self.start_sketch(XY)
        self.add_line([24, 24], [30, 30])
        self.add_line([35, 35], [38, 38])
        self.assertTrue(self.session.undo()["ok"])
        current_token = self.session.dag.topology_revision
        self.assertEqual(self.http_post("/api/session/select", {**pick, "topology_revision": current_token})["status"], 200)
        raw = self.session.save_document_to_backup()
        native = self.session.save_document()
        active = copy.deepcopy(self.session.payload())
        old_undo, old_redo = copy.deepcopy((self.session.undo_stack, self.session.redo_stack))

        for request, reason in (
            (stale, "stale"),
            ({"action": "project", "edge_ids": [pick["id"]], "body_id": self.body_id,
              "topology_revision": token}, "stale"),
            (project, "missing its topology revision"),
            ({**project, "topology_revision": current_token, "sources": [{**pick, "body_id": "n999"}]}, "active body"),
            ({**project, "topology_revision": current_token, "sources": [{"kind": "edge", "id": pick["id"]}]}, "active body"),
        ):
            with self.subTest(request=request):
                failure = self.http_post("/api/sketch", request)
                self.assertEqual(failure["status"], 400)
                self.assertIn(reason, failure["error"])
                self.assertEqual(self.session.payload(), active)
                self.assertEqual(self.session.save_document(), native)
                self.assertEqual((self.session.undo_stack, self.session.redo_stack), (old_undo, old_redo))
                self.assertEqual(self.backup.read_bytes(), raw)
        self.assertEqual(self.session.save_document_to_backup(), raw)

        fresh = self.http_post("/api/sketch", {**project, "topology_revision": current_token})
        self.assertEqual(fresh["status"], 200, fresh.get("error"))
        sketch = fresh["sketch"]
        (line,) = self.new_ids(active["sketch"], sketch, "lines")
        self.assertEqual(sorted(tuple(round(v, 9) for v in sketch["points"][p]) for p in sketch["lines"][line]),
                         [(0.0, 10.0), (10.0, 10.0)])

    def test_project_current_repick_binds_at_earlier_sketch(self):
        def endpoints(frame):
            return {tuple(round(c, 9) for c in frame[key]) for key in ("start", "end")}

        def pick_id(payload, points):
            (frame,) = [f for f in payload["edge_frames"] if endpoints(f) == points]
            return frame["id"]

        def assert_projected(sketch, line):
            curve = BRepAdaptor_Curve(self.edge(sketch, line))
            actual = {tuple(round(c, 9) for c in curve.Value(t).Coord())
                      for t in (curve.FirstParameter(), curve.LastParameter())}
            self.assertEqual(actual, {(0, 10, 0), (10, 10, 0)})
            self.assertAlmostEqual(GCPnts_AbscissaPoint.Length_s(curve), 10, places=9)

        self.assertTrue(self.session.apply("sketch", {})["ok"])
        sketch_id = self.session.dag.sketch_node_id()
        before = self.session.payload()
        removed = {(10, 0, 10), (10, 10, 10)}
        survivor = {(0, 10, 10), (10, 10, 10)}
        old_id = pick_id(before, removed)
        sketch_edge_id = pick_id(before, survivor)
        self.assertNotEqual(old_id, sketch_edge_id)
        source = {"kind": "edge", "id": old_id, "body_id": self.body_id}
        self.assertEqual(self.http_post("/api/session/select", {
            **source, "topology_revision": before["topology_revision"],
        })["status"], 200)

        changed = self.session.apply("chamfer", {
            "query": {"kind": "edge", "near": [10, 5, 10], "direction": [0, 1, 0]}, "distance": 1,
        })
        self.assertTrue(changed["ok"], changed.get("error"))
        self.assertEqual(self.session.dag.order[-2], sketch_id)
        self.assertEqual(pick_id(changed, survivor), old_id)
        step = self.backup.with_name("chamfer-source.step")
        step.write_bytes(self.session.export_step())
        reader = STEPControl_Reader()
        self.assertEqual(reader.ReadFile(str(step)), IFSelect_RetDone)
        self.assertEqual(reader.TransferRoots(), 1)
        shape = reader.OneShape()
        self.assertAlmostEqual(occt_volume(shape), 995, places=9)
        explorer = TopExp_Explorer(shape, TopAbs_EDGE)
        step_edges = []
        while explorer.More():
            a, b = edge_samples(TopoDS.Edge_s(explorer.Current()), 2)
            step_edges.append({tuple(round(c, 9) for c in p) for p in (a, b)})
            explorer.Next()
        self.assertIn(survivor, step_edges)
        self.assertNotIn(removed, step_edges)

        token = changed["topology_revision"]
        req = {"action": "project", "sources": [source], "linked": True, "topology_revision": token}
        self.assertEqual(self.http_post("/api/session/select", {**source, "topology_revision": token})["status"], 200)

        def assert_rejected(request, message):
            raw = self.session.save_document_to_backup()
            active, native = self.session.payload(), self.session.save_document()
            stacks = copy.deepcopy((self.session.undo_stack, self.session.redo_stack))
            rejected = self.http_post("/api/sketch", request)
            self.assertEqual(rejected["status"], 400)
            self.assertIn(message, rejected["error"])
            self.assertEqual(self.session.payload(), active)
            self.assertEqual(self.session.save_document(), native)
            self.assertEqual((self.session.undo_stack, self.session.redo_stack), stacks)
            self.assertEqual(self.backup.read_bytes(), raw)
            self.assertEqual(self.session.save_document_to_backup(), raw)

        assert_rejected({**req, "topology_revision": before["topology_revision"]}, "stale")
        fresh = self.http_post("/api/sketch", req)
        self.assertEqual(fresh["status"], 200, fresh.get("error"))
        sk = fresh["sketch"]
        (line,) = self.new_ids(before["sketch"], sk, "lines")
        assert_projected(sk, line)
        self.assertAlmostEqual(self.source_state()[0], 995, places=9)
        saved = self.saved_sketch()
        assert_projected(saved, line)
        (row,) = saved["projected"].values()
        self.assertEqual(row["sources"], [{**source, "id": sketch_edge_id}])
        self.assertEqual(row["edge_id"], sketch_edge_id)
        self.assertNotIn("topology_revision", row)

        _, document = self.saved_document()
        reopened = Session()
        self.assertTrue(reopened.load_document(document)["ok"])
        reopened.dag.rebuild()
        assert_projected(reopened.payload()["sketch"], line)

        current = self.session.payload()
        shortened = pick_id(current, {(0, 0, 10), (9, 0, 10)})
        assert_rejected({**req, "sources": [{**source, "id": shortened}],
                         "topology_revision": current["topology_revision"]}, "sketch history position")

        legacy_pick = self.http_post("/api/sketch", {
            "action": "project", "edge_ids": [old_id], "body_id": self.body_id,
            "topology_revision": current["topology_revision"],
        })
        self.assertEqual(legacy_pick["status"], 200, legacy_pick.get("error"))
        (second_line,) = self.new_ids(saved, legacy_pick["sketch"], "lines")
        assert_projected(legacy_pick["sketch"], second_line)

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_PROJECT_INCLUDE_INTERSECT_INTERSECT(self):
        plane = self.session.dag.safe.offset_work_plane(self.session.dag.safe.work_plane("xy"), 5)
        self.start_sketch(plane)
        source = self.source_state()
        before = self.current()
        self.call("intersect", sources=[{"kind": "body", "body_id": self.body_id}])
        sk = self.saved_sketch()
        lids = self.new_ids(before, sk, "lines")
        self.assertEqual(len(lids), 4)
        corners = {tuple(round(c, 12) + 0.0 for c in sk["points"][p]) for lid in lids for p in sk["lines"][lid]}
        self.assertEqual(corners, {(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)})
        (face,) = sp.profile_faces(sk, sk["plane"])
        area, centroid = face_props(face)
        self.assertAlmostEqual(area, 100.0, places=9)
        self.assertAlmostEqual(centroid[2], 5.0, places=12)
        self.assertEqual(self.source_state(), source)
        outside = self.session.dag.safe.offset_work_plane(self.session.dag.safe.work_plane("xy"), 15)
        self.start_sketch(outside)
        self.reject("intersect", {"sources": [{"kind": "body", "body_id": self.body_id}]},
                    "selection does not intersect the sketch plane")
        self.assertEqual(sum(len(self.current().get(c, {})) for c in COLLECTIONS), 0, "zero curves at z=15")


# Group-a rows: independent re-measurement of the saved native bytes reopened in a fresh session.
class F1Sketch3DSavedOracles(SavedBytesHarness):
    def setUp(self) -> None:
        f1.RowHarness.setUp(self)

    def add3d(self, entity):
        result = self.session.sketch3d_action("add", {"entity": entity})
        self.assertIs(result["ok"], True, result.get("error"))
        raw, _ = self.saved_document()
        reopened = Session(document_backup_path=Path(self.temporary.name) / "reopened.cadworkbench.json")
        reopened.load_document(_parse_document_bytes(raw))
        return reopened.payload()["sketch3d"]["entities"][-1]

    def reject3d(self, entity, expected):
        return self.reject_call(lambda: self.session.sketch3d_action("add", {"entity": entity}), expected)

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_3D_SKETCH_MODE_3D_SKETCH_ARC(self):
        self.assertEqual(t3.VALID["arc"]["center"], [0, 0, 0])
        e = self.add3d(t3.VALID["arc"])
        n = np.array([0, 1, 1]) / math.sqrt(2)
        samples = np.asarray(e["curves"][0])
        start, end = samples[0], samples[-1]
        self.assertLess(np.linalg.norm(start - (5, 0, 0)), EXACT)
        self.assertLess(np.linalg.norm(end - (0, 5 / math.sqrt(2), -5 / math.sqrt(2))), EXACT)
        self.assertLess(np.abs(np.linalg.norm(samples, axis=1) - 5).max(), 1e-9)
        self.assertLess(np.abs(samples @ n).max(), 1e-9)
        self.assertAlmostEqual(math.degrees(math.acos(float(start @ end) / 25)), 90.0, places=9)
        self.reject3d(t3.INVALID["arc"][0], "not on the declared circle")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_3D_SKETCH_MODE_3D_SKETCH_CONIC_CURVE(self):
        e = self.add3d(t3.VALID["conic"])
        samples = np.asarray(e["curves"][0])
        self.assertLess(np.linalg.norm(samples[0] - (0, 0, 0)), EXACT)
        self.assertLess(np.linalg.norm(samples[-1] - (20, 0, 0)), EXACT)
        self.assertLess(np.abs(samples[:, 2]).max(), 1e-12)
        self.assertLess(abs(conic_discriminant(samples)), 1e-6, "rho=.5 must fit a parabola")
        coeff, residual = np.polyfit(samples[:, 0], samples[:, 1], 2, full=True)[:2]
        self.assertLess(float(residual[0]), 1e-18)
        shoulder_mid = np.asarray(t3.VALID["conic"]["shoulder"]) - (10, 0, 0)
        self.assertAlmostEqual(float(np.polyval(coeff, 10.0)) / float(np.linalg.norm(shoulder_mid)), 0.5, places=9)
        self.reject3d(t3.INVALID["conic"][0], "coincide")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_3D_SKETCH_MODE_3D_SKETCH_POINT(self):
        e = self.add3d({"kind": "point", "point": [2, 3, 4]})
        self.assertEqual(e["definition"]["point"], [2.0, 3.0, 4.0])
        self.assertEqual(e["points"], [[2.0, 3.0, 4.0]])
        self.reject3d({"kind": "point", "point": [math.nan, 3, 4]}, "finite")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_3D_SKETCH_MODE_3D_SKETCH_RECTANGLE(self):
        e = self.add3d({"kind": "rectangle", "origin": [0, 0, 0], "u": [10, 0, 5], "v": [0, 10, 0]})
        corners = np.asarray(e["points"], dtype=float)
        u, v = corners[1] - corners[0], corners[3] - corners[0]
        self.assertAlmostEqual(float(np.linalg.norm(u)), math.sqrt(125), places=12)
        self.assertAlmostEqual(float(np.linalg.norm(v)), 10.0, places=12)
        self.assertEqual(float(u @ v), 0.0)
        self.assertLess(np.linalg.norm(corners[2] - corners[1] - v), EXACT)
        curves = e["curves"]
        for a, b in zip(curves, curves[1:] + curves[:1]):
            self.assertLess(math.dist(a[-1], b[0]), EXACT)
        self.reject3d({"kind": "rectangle", "origin": [0, 0, 0], "u": [10, 0, 5], "v": [20, 0, 10]}, "collinear")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_3D_SKETCH_MODE_3D_SKETCH_SPLINE(self):
        fit = [[0, 0, 0], [5, 0, 5], [10, 5, 10]]
        e = self.add3d({"kind": "spline", "points": fit})
        from OCP.GeomAPI import GeomAPI_Interpolate, GeomAPI_ProjectPointOnCurve
        from OCP.TColgp import TColgp_HArray1OfPnt
        self.assertEqual(e["definition"]["points"], [[float(c) for c in p] for p in fit])
        array = TColgp_HArray1OfPnt(1, 3)
        for i, p in enumerate(fit, 1):
            array.SetValue(i, gp_Pnt(*map(float, p)))
        interp = GeomAPI_Interpolate(array, False, 1e-9)
        interp.Perform()
        reference = interp.Curve()
        for p in fit:
            self.assertLess(GeomAPI_ProjectPointOnCurve(gp_Pnt(*map(float, p)), reference).LowerDistance(), 1e-6, p)
        samples = e["curves"][0]
        self.assertLess(max(GeomAPI_ProjectPointOnCurve(gp_Pnt(*q), reference).LowerDistance() for q in samples), 1e-6)
        self.assertLess(math.dist(samples[0], fit[0]), 1e-6); self.assertLess(math.dist(samples[-1], fit[-1]), 1e-6)
        raw, _ = self.saved_document()
        import viewer
        from unittest import mock
        from OCP.BRep import BRep_Tool as Tool
        built = []
        sk3 = viewer._hist._sketch3d
        original = sk3._make_edge

        def capture(*args):
            edge = original(*args)
            built.append(edge)
            return edge

        reopened = Session(document_backup_path=Path(self.temporary.name) / "spline-readback.cadworkbench.json")
        with mock.patch.object(sk3, "_make_edge", side_effect=capture):
            reopened.load_document(_parse_document_bytes(raw))
        self.assertEqual(reopened.payload()["sketch3d"]["entities"][-1]["definition"]["points"], e["definition"]["points"])
        self.assertTrue(built, "reopening the saved file must rebuild the spline edge")
        readback = Tool.Curve_s(built[-1], 0.0, 0.0)
        middle = GeomAPI_ProjectPointOnCurve(gp_Pnt(5.0, 0.0, 5.0), readback)
        self.assertGreater(middle.NbPoints(), 0)
        self.assertLessEqual(middle.LowerDistance(), 1e-6, "saved native curve must pass through fit point (5,0,5)")
        self.assertLess(max(GeomAPI_ProjectPointOnCurve(gp_Pnt(*q), readback).LowerDistance() for q in samples), 1e-6)
        for bad in t3.INVALID["spline"]:
            self.reject3d(bad, "two distinct")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_3D_SKETCH_MODE_3D_SKETCH_TEXT(self):
        e = self.add3d(t3.VALID["text"])
        self.assertEqual(e["definition"]["text"], "3D")
        plane = e["definition"]
        self.assertTrue(all(abs(p[0]) < 1e-9 for curve in e["curves"] for p in curve), "text must lie on x=0")
        normal = np.cross(plane["u"], plane["v"])
        self.assertEqual((normal / np.linalg.norm(normal)).tolist(), [1.0, 0.0, 0.0])
        self.assertEqual([float(c) for c in plane["anchor"]], [0.0, 0.0, 0.0])
        self.reject3d(t3.INVALID["text"][0], "zero area")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_PROJECT_INCLUDE_INTERSECT_INCLUDE_3D_GEOMETRY(self):
        self.session.apply("extrude", {"size_xy": [2, 2], "direction": [1, 0, 1], "distance": 10 * math.sqrt(2)})
        self.session.apply("translate", {"offset": [1, 1, 0]})
        frames = self.session.payload()["edge_frames"]
        edge_id = next(f["id"] for f in frames if math.dist(f["start"], (0, 0, 0)) < 1e-6
                       and math.dist(f["end"], (10, 0, 10)) < 1e-6)
        e = self.add3d({"kind": "include", "edge_id": edge_id})
        samples = np.asarray(e["curves"][0])
        self.assertLess(np.linalg.norm(samples[0] - (0, 0, 0)), 1e-9)
        self.assertLess(np.linalg.norm(samples[-1] - (10, 0, 10)), 1e-9)
        self.assertAlmostEqual(float(np.linalg.norm(np.diff(samples, axis=0), axis=1).sum()), 10 * math.sqrt(2), places=9)
        self.assertIs(e["reference"], True)
        self.assertIs(e["metrics"]["profile"], False)
        self.reject3d({"kind": "include", "edge_id": 0, "element": "face"}, "only a body edge")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_PROJECT_INCLUDE_INTERSECT_INTERSECTION_CURVE(self):
        self.session.apply("cylinder", {"origin": [0, 0, 0], "radius": 5, "height": 10})
        side = next(f["id"] for f in self.session.payload()["face_frames"] if 0 < f["centroid"][2] < 10)
        e = self.add3d({"kind": "intersection", "plane_origin": [3, 0, 0], "plane_normal": [1, 0, 0], "face_id": side})
        curves = sorted((np.asarray(c) for c in e["curves"]), key=lambda c: c[0][1])
        self.assertEqual(len(curves), 2)
        for c, y in zip(curves, (-4.0, 4.0)):
            self.assertLess(np.abs(c[:, 0] - 3).max(), 1e-9)
            self.assertLess(np.abs(c[:, 1] - y).max(), 1e-9)
            self.assertEqual(sorted([round(c[0][2], 9), round(c[-1][2], 9)]), [0.0, 10.0])
            self.assertAlmostEqual(float(np.linalg.norm(c[-1] - c[0])), 10.0, places=9)
        self.reject3d({"kind": "intersection", "plane_origin": [6, 0, 0], "plane_normal": [1, 0, 0], "face_id": side}, "no curves")


class F1SolidCanvasSavedOracles(SavedBytesHarness):
    def setUp(self) -> None:
        f1.RowHarness.setUp(self)

    def occt_bodies(self):
        return {bid: round(occt_volume(b.raw), 9) for bid, b in self.session.dag.bodies.items()}

    def saved_canvas(self):
        _, document = self.saved_document()
        node = [h for h in document["history"] if h["op"] in ("insert_canvas", "calibrate_canvas")]
        return document, node

    def test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_SOLID_MODIFY_COMBINE_JOIN_CUT_INTERSECT(self):
        expected = {"union": 1500.0, "difference": 500.0, "intersection": 500.0}
        for operation, volume in expected.items():
            for keep in (False, True):
                with self.subTest(operation=operation, keep_tools=keep):
                    f1.RowHarness.setUp(self)
                    self.session.apply("box", {"origin": [0, 0, 0], "length": 10, "width": 10, "height": 10})
                    a = self.session.dag.active_body_id
                    self.session.apply("box", {"origin": [5, 0, 0], "length": 10, "width": 10, "height": 10, "new_body": True})
                    b = self.session.dag.active_body_id
                    for params, error in (
                            ({"operation": operation, "tool_body_ids": [b], "keep_tools": keep},
                             "combine requires operation, target_body_id, tool_body_ids, and keep_tools"),
                            ({"operation": operation, "target_body_id": a, "tool_body_ids": [], "keep_tools": keep},
                             "combine requires one or more tool body ids"),
                            ({"operation": operation, "target_body_id": a, "keep_tools": keep},
                             "combine requires operation, target_body_id, tool_body_ids, and keep_tools")):
                        self.reject_call(lambda: self.session.apply("combine", params), error)
                    self.session.apply("combine", {"operation": operation, "target_body_id": a,
                                                   "tool_body_ids": [b], "keep_tools": keep})
                    raw, document = self.saved_document()
                    reopened = Session(document_backup_path=Path(self.temporary.name) / "reopened.json")
                    reopened.load_document(_parse_document_bytes(raw))
                    bodies = {bid: occt_volume(body.raw) for bid, body in reopened.dag.bodies.items()}
                    self.assertEqual(sorted(bodies), sorted([a, b] if keep else [a]))
                    self.assertAlmostEqual(bodies[a], volume, places=6)
                    if keep:
                        self.assertAlmostEqual(bodies[b], 1000.0, places=6)
                    node = document["history"][-1]
                    self.assertEqual((node["op"], node["params"]["operation"], node["params"]["keep_tools"]),
                                     ("combine", operation, keep))

    def test_CMD_CV_INSERT_CANVAS(self):
        from PIL import Image
        bodies = self.occt_bodies()
        self.session.insert_canvas(f1.image_png(), scale_mm_per_px=0.1)
        document, nodes = self.saved_canvas()
        params = nodes[-1]["params"]
        image = Image.open(io.BytesIO(base64.b64decode(params["image_base64"])))
        self.assertEqual(image.size, (1000, 500))
        self.assertEqual(image.size[0] / image.size[1], 2)
        self.assertEqual(params["attachment"], {"kind": "plane", "name": "world-xy"})
        canvas = self.session.payload()["canvases"][0]
        self.assertEqual(canvas["plane"]["origin"][2], 0)
        self.assertEqual([abs(v) for v in canvas["plane"]["normal"]], [0, 0, 1])
        self.assertAlmostEqual(image.size[0] * params["scale_mm_per_px"], 100.0, places=12)
        self.assertEqual(self.occt_bodies(), bodies)
        self.reject_call(lambda: self.session.insert_canvas(b"", scale_mm_per_px=0.1), "missing source")
        self.session.apply("cylinder", {"origin": [0, 0, 0], "radius": 5, "height": 10, "new_body": True})
        body = self.session.dag.active_body_id
        side = next(f["id"] for f in self.session.payload()["face_frames"] if 0 < f["centroid"][2] < 10)
        self.reject_call(lambda: self.session.insert_canvas(
            f1.image_png(), attachment={"kind": "face", "body_id": body, "face_id": side}), "planar")

    def test_CMD_CV_CALIBRATE_CANVAS(self):
        cid = self.session.insert_canvas(f1.image_png(), scale_mm_per_px=0.1)["canvases"][0]["id"]
        bodies = self.occt_bodies()
        self.session.calibrate_canvas(cid, [100, 100], [500, 100], 20)
        document, nodes = self.saved_canvas()
        calibration = nodes[-1]["params"]
        self.assertEqual((calibration["point_a"], calibration["point_b"], calibration["distance_mm"]),
                         ([100, 100], [500, 100], 20))
        scale = next(c for c in self.session.payload()["canvases"] if c["id"] == cid)["scale_mm_per_px"]
        self.assertAlmostEqual(scale, 20 / math.dist((100, 100), (500, 100)), places=15)
        self.assertAlmostEqual(scale, 0.05, places=15)
        self.assertEqual(self.occt_bodies(), bodies)
        self.reject_call(lambda: self.session.calibrate_canvas(cid, [100, 100], [100, 100], 20), "distinct")


# F1-016 Selection Filters: independent OCCT/saved-bytes measurement of the selected entity.
class F1SelectionSavedOracles(unittest.TestCase):
    setUp = tsf.SelectionFilterTests.setUp
    signature = tsf.SelectionFilterTests.signature
    backup_hash = tsf.SelectionFilterTests.backup_hash
    unchanged = tsf.SelectionFilterTests.unchanged
    enable = tsf.SelectionFilterTests.enable
    pick = tsf.SelectionFilterTests.pick
    reject = tsf.SelectionFilterTests.reject

    def saved(self):
        raw = self.session.document_backup_path.read_bytes()
        return _parse_document_bytes(raw)

    def saved_sketch(self):
        return [h for h in self.saved()["history"] if h["op"] == "sketch"][-1]["params"]

    def ray_hits(self, origin, direction):
        line = gp_Lin(gp_Pnt(*origin), gp_Dir(*direction))
        hits = []
        for bid, body in self.session.dag.bodies.items():
            inter = IntCurvesFace_ShapeIntersector()
            inter.Load(body.raw, 1e-7)
            inter.Perform(line, -1e9, 1e9)
            for i in range(1, inter.NbPnt() + 1):
                if inter.WParameter(i) > 0:
                    hits.append((round(inter.WParameter(i), 9), bid))
        return sorted(hits)

    def full_reject(self, kind, ident, reason):
        raw = self.session.document_backup_path.read_bytes()
        self.reject(kind, ident, reason)
        self.assertEqual(self.session.document_backup_path.read_bytes(), raw)

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_BODIES(self):
        self.assertEqual(self.ray_hits((5, 5, 20), (0, 0, -1))[0], (10.0, "BODY_A"))
        self.assertAlmostEqual(occt_volume(self.session.dag.bodies["BODY_A"].raw), 1000.0, places=9)
        self.enable("body")
        self.assertEqual(self.session.pick_selection({"ray": {"origin": [5, 5, 20], "direction": [0, 0, -1]}})["selection"]["id"], "BODY_A")
        self.unchanged()
        self.full_reject("body_face", self.face_top, "kind_disabled")

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_BODY_EDGES(self):
        self.enable("body_edge")
        selected = self.pick("body_edge", self.edge_e1)
        box = {(x, y, z) for x in (0, 10) for y in (0, 10) for z in (0, 10)}
        frame = self.session.dag.body_meshes["BODY_A"]["edge_frames"][0]
        self.assertTrue({tuple(frame["start"]), tuple(frame["end"])} <= box)
        self.assertAlmostEqual(math.dist(frame["start"], frame["end"]), 10.0, places=12)
        self.assertEqual(selected["kind"], "body_edge")
        self.full_reject("sketch_curve", "S1", "kind_disabled")

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_BODY_VERTICES(self):
        self.enable("body_vertex")
        xyz = self.pick("body_vertex", self.vertex_v1)["xyz"]
        explorer, vertices = TopExp_Explorer(self.session.dag.bodies["BODY_A"].raw, TopAbs_VERTEX), set()
        while explorer.More():
            p = BRep_Tool.Pnt_s(TopoDS.Vertex_s(explorer.Current()))
            vertices.add((round(p.X(), 9) + 0.0, round(p.Y(), 9) + 0.0, round(p.Z(), 9) + 0.0))
            explorer.Next()
        self.assertEqual(xyz, [0, 0, 0])
        self.assertIn((0.0, 0.0, 0.0), vertices)
        self.full_reject("body", "BODY_A", "kind_disabled")

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_DIMENSIONS(self):
        self.enable("dimension")
        self.assertEqual(self.pick("dimension", "DIM_D1")["value"], 10)
        sk = self.saved_sketch()
        dim = next(c for c in sk["constraints"] if c["id"] == "DIM_D1")
        self.assertEqual(math.dist(sk["points"][dim["a"]], sk["points"][dim["b"]]), 10.0)
        self.assertEqual(dim["value"], 10.0)
        self.full_reject("sketch_curve", "S1", "kind_disabled")

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_FEATURES(self):
        history = self.saved()["history"]
        volumes = {bid: occt_volume(b.raw) for bid, b in self.session.dag.bodies.items()}
        self.enable("feature")
        self.assertEqual(self.pick("feature", "FEATURE_EXTRUDE_1")["operation"], "extrude")
        self.assertEqual(self.saved()["history"], history)
        self.assertEqual({bid: occt_volume(b.raw) for bid, b in self.session.dag.bodies.items()}, volumes)
        self.full_reject("body_face", self.face_top, "kind_disabled")

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_SELECT_THROUGH(self):
        hits = self.ray_hits((45, 5, 30), (0, 0, -1))
        self.assertEqual([bid for _, bid in hits][:2], ["B_FRONT", "B_FRONT"])
        self.assertEqual(sorted({bid for _, bid in hits}), ["B_BACK", "B_FRONT"])
        self.assertEqual(self.ray_hits((100, 100, 30), (0, 0, -1)), [])
        self.enable("body", through=True)
        result = self.session.pick_selection({"ray": {"origin": [45, 5, 30], "direction": [0, 0, -2]}})
        self.assertEqual(result["selection"]["id"], "B_BACK")
        self.unchanged()
        raw = self.session.document_backup_path.read_bytes()
        with self.assertRaisesRegex(tsf.filters.SelectionRejected, "no_hit"):
            self.session.pick_selection({"ray": {"origin": [100, 100, 30], "direction": [0, 0, -1]}})
        self.unchanged()
        self.assertEqual(self.session.document_backup_path.read_bytes(), raw)

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_SKETCH_POINTS(self):
        self.enable("sketch_point")
        self.assertEqual(self.pick("sketch_point", "P1")["xyz"], [2, 3, 0])
        self.assertEqual(self.saved_sketch()["points"]["P1"], [2.0, 3.0])
        self.full_reject("sketch_constraint", "CONSTRAINT_COINCIDENT_1", "kind_disabled")

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_TEXT_SELECTION(self):
        self.enable("text")
        self.assertEqual(self.pick("text", "TEXT_T1")["payload"], "A1")
        self.assertEqual(self.saved_sketch()["texts"]["TEXT_T1"]["payload"], "A1")
        self.full_reject("text", "DIM_D1", "entity_not_found")

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_WORK_GEOMETRY(self):
        self.enable("work_geometry")
        selected = self.pick("work_geometry", "planes:W1")
        self.assertEqual(selected["kind"], "work_geometry")
        (w1,) = [h for h in self.saved()["history"] if h["op"] == "plane_offset"]
        self.assertEqual(w1["params"], {"name": "W1", "distance": 5})
        self.full_reject("body_face", self.face_top, "kind_disabled")


if __name__ == "__main__":
    unittest.main(verbosity=2)
