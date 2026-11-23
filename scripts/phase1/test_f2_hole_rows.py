from __future__ import annotations

import hashlib
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.Bnd import Bnd_Box
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Cone, GeomAbs_Cylinder, GeomAbs_Plane
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS

sys.path.insert(0, str(Path(__file__).resolve().parent))

import viewer
from viewer import HistoryReplayError, Session
from test_f2_thread_rows import brep_sha

_original_load_safe = viewer._hist._load_safe
safe = _original_load_safe()
_original_prefer_usd = safe._prefer_usd
_original_usd_available = safe.usd_brep_available


def setUpModule():
    if not safe.occt_available():
        raise RuntimeError("hole rows require native OCCT")
    safe._prefer_usd = lambda: False
    safe.usd_brep_available = lambda: False
    viewer._hist._load_safe = lambda: safe


def tearDownModule():
    viewer._hist._load_safe = _original_load_safe
    safe._prefer_usd = _original_prefer_usd
    safe.usd_brep_available = _original_usd_available


def fx_f2_holes(session):
    session.apply("box", {"origin": [0, 0, 0], "length": 20, "width": 20, "height": 10})
    return session.dag.body.copy()


def shapes(shape, kind):
    explorer = TopExp_Explorer(shape, kind)
    while explorer.More():
        yield explorer.Current()
        explorer.Next()


def circular_edges(shape):
    circles = set()
    for edge in shapes(shape, TopAbs_EDGE):
        curve = BRepAdaptor_Curve(TopoDS.Edge_s(edge))
        if curve.GetType() == GeomAbs_Circle:
            circle = curve.Circle()
            circles.add(tuple(round(v, 6) for v in (*circle.Location().Coord(), circle.Radius())))
    return circles


def surfaces(body, kind):
    return [(face, surface) for raw in shapes(body.raw, TopAbs_FACE)
            for face in [TopoDS.Face_s(raw)]
            for surface in [BRepAdaptor_Surface(face)] if surface.GetType() == kind]


class HoleRowTests(unittest.TestCase):
    def test_CMD_SO_HOLE_PLACEMENT_FROM_SKETCH_To_multiple_points_and_cut_target_anchor(self):
        session = self.session
        session.apply("plane_offset", {"reference_mode": "plane", "plane_ref": "world-xy", "distance": 25})
        session.apply("sketch", {"plane": dict(session.dag.plane), "points": {"a": [5, 5], "b": [15, 5]}, "lines": {}, "circles": {}, "constraints": []})
        params = {"sketch_id": session.dag.order[-1], "sketch_entity_ids": ["a", "b"], "diameter": 2, "extent": "to_object",
                  "target_point": [5, 5, 0], "target_normal": [0, 0, -1], "target_face_point": [5, 5, 0]}
        self.assertRegex(self.assert_rejected_unchanged(session, lambda: session.apply("hole", {**params, "sketch_entity_ids": []})), "selected sketch")
        session.apply("hole", params)
        self.assertAlmostEqual(self.support.volume() - session.dag.body.volume(), 20 * math.pi, places=6)
        session.apply("pattern_feature", {"seed_feature_id": session.dag.order[-1], "count": 2, "spacing": 10, "direction": [0, 1, 0], "compute": "adjust"})
        self.assertAlmostEqual(self.support.volume() - session.dag.body.volume(), 40 * math.pi, places=6)
        self.assertTrue(BRepCheck_Analyzer(session.dag.body.raw).IsValid())

    def test_CMD_SO_HOLE_PLACEMENT_FROM_SKETCH_To_sloped_exit_and_unreachable_targets(self):
        session = Session(document_backup_path=Path(self.directory.name) / "to.json")
        session.apply("box", {"origin": [-5, -5, 0], "length": 50, "width": 10, "height": 20})
        session.apply("planar_cut", {"point": [0, 0, 10], "normal": [-.1, 0, 1]})
        support = session.dag.body.copy()
        session.apply("plane_offset", {"reference_mode": "plane", "plane_ref": "world-xy", "distance": 25})
        plane = dict(session.dag.plane)
        session.apply("sketch", {"plane": plane, "points": {"p1": [0, 0], "miss": [80, 0]}, "lines": {}, "circles": {}, "constraints": []})
        sketch_id = session.dag.order[-1]
        params = {"sketch_id": sketch_id, "sketch_entity_ids": ["p1"], "diameter": 2,
                  "extent": "to_object", "target_point": [3, 2, 10.3], "target_normal": [-.1, 0, 1], "target_face_point": [3, 2, 10.3]}
        session.apply("hole", params)
        before_mass, after_mass = GProp_GProps(), GProp_GProps()
        BRepGProp.VolumePropertiesGK_s(support.raw, before_mass, 1e-12)
        BRepGProp.VolumePropertiesGK_s(session.dag.body.raw, after_mass, 1e-12)
        self.assertAlmostEqual(before_mass.Mass() - after_mass.Mass(), 10 * math.pi, places=6)
        entry, axis, depth = safe.hole_to_object_parameters(support, [0, 0, 25], [0, 0, -1], params["target_point"], params["target_normal"])
        self.assertEqual(entry, (0, 0, 20))
        self.assertEqual(axis, (0, 0, -1))
        self.assertEqual(depth, 10)
        cylindrical_faces = surfaces(session.dag.body, GeomAbs_Cylinder)
        self.assertEqual(len(cylindrical_faces), 1)
        face, surface = cylindrical_faces[0]
        self.assertEqual(surface.Cylinder().Axis().Direction().Coord(), (0, 0, -1))
        bounds = Bnd_Box()
        BRepBndLib.AddOptimal_s(face, bounds, False, False)
        self.assertAlmostEqual(bounds.Get()[2], 9.9, places=7)
        self.assertAlmostEqual(bounds.Get()[5], 20, places=7)
        self.assertTrue(BRepCheck_Analyzer(session.dag.body.raw).IsValid())
        self.assertEqual(session.dag.nodes[sketch_id].params["plane_ref"], plane["ref"])
        session.save_document_to_backup()
        reopened = Session(document_backup_path=Path(self.directory.name) / "to-open.json")
        reopened.load_document(json.loads(session.document_backup_path.read_bytes()))
        reopened.replay()
        self.assertAlmostEqual(reopened.dag.body.volume(), session.dag.body.volume(), places=8)
        self.assertEqual(reopened.dag.nodes[session.dag.order[-1]].params["target_face_point"], params["target_face_point"])
        self.assertRegex(self.assert_rejected_unchanged(session, lambda: session.apply("hole", {**params, "sketch_entity_ids": ["miss"]})), "unreachable")
        session.apply("plane_offset", {"reference_mode": "plane", "plane_ref": "world-xy", "distance": -5})
        session.apply("sketch", {"plane": dict(session.dag.plane), "points": {"p1": [0, 0]}, "lines": {}, "circles": {}, "constraints": []})
        below = session.dag.order[-1]
        self.assertRegex(self.assert_rejected_unchanged(session, lambda: session.apply("hole", {**params, "sketch_id": below})), "behind.*unreachable")

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.session = Session(document_backup_path=Path(self.directory.name) / "saved.json")
        self.support = fx_f2_holes(self.session)
        self.assertAlmostEqual(self.support.volume(), 4000, places=6)

    def pick(self, point=(10, 10, 10)):
        session = self.session
        top = next(surface for surface in session.dag.mesh["face_surfaces"]
                   if surface["kind"] == "plane" and surface["normal"][2] > .999)
        session.select("face", top["id"], session.dag.active_body_id, list(point))

    def assert_rejected_unchanged(self, session, command):
        session.save_document_to_backup()
        before = session.document_signature()
        digest = lambda data: hashlib.sha256(data).hexdigest()
        saved_sha = digest(session.document_backup_path.read_bytes())
        saved_bytes = session.document_backup_path.read_bytes()
        bodies = {ident: brep_sha(body) for ident, body in session.dag.bodies.items()}
        doc_sha = digest(session._document_bytes()[1])
        volume = session.dag.body.volume()
        with self.assertRaises((HistoryReplayError, ValueError, safe.KernelAssertError)) as caught:
            command()
        self.assertEqual(session.document_signature(), before)
        self.assertEqual(digest(session.document_backup_path.read_bytes()), saved_sha)
        self.assertEqual(digest(session._document_bytes()[1]), doc_sha)
        self.assertAlmostEqual(session.dag.body.volume(), volume, places=6)
        self.assertEqual({ident: brep_sha(body) for ident, body in session.dag.bodies.items()}, bodies)
        session.save_document_to_backup()
        self.assertEqual(session.document_backup_path.read_bytes(), saved_bytes)
        self.assertEqual(digest(session.document_backup_path.read_bytes()), saved_sha)
        self.assertEqual(session.document_signature(), before)
        return str(caught.exception)

    def removed(self, expected):
        body = self.session.dag.body
        self.assertEqual(body.backend, "occt")
        self.assertAlmostEqual(self.support.volume() - body.volume(), expected, places=6)
        self.assertTrue(BRepCheck_Analyzer(body.raw).IsValid())
        self.assertEqual(len(list(shapes(body.raw, TopAbs_SOLID))), 1)

    def cylinders(self, centers, radius=2):
        actual = []
        for _, surface in surfaces(self.session.dag.body, GeomAbs_Cylinder):
            cylinder = surface.Cylinder()
            self.assertAlmostEqual(cylinder.Radius(), radius, places=6)
            self.assertAlmostEqual(cylinder.Axis().Direction().Z(), -1, places=6)
            actual.append(tuple(round(v, 6) for v in cylinder.Location().Coord()[:2]))
        self.assertCountEqual(actual, centers)

    def report(self, invariant, error):
        print(f"ROW {self._testMethodDoc} invariant: {invariant} ; invalid rejected: {error}")

    def test_cmd_so_hole_placement_at_point(self):
        """CMD-SO-HOLE-PLACEMENT-AT-POINT"""
        self.pick((5, 5, 10))
        error = self.assert_rejected_unchanged(self.session, lambda: self.pick((25, 5, 10)))
        self.assertIn("picked point is not on the selected face", error)
        self.assertAlmostEqual(self.session.dag.body.volume(), 4000, places=6)
        self.session.apply("hole", {"diameter": 4, "depth": 10})
        self.removed(40 * math.pi)
        self.cylinders([(5, 5)])
        self.assertEqual(circular_edges(self.session.dag.body.raw), {(5, 5, 10, 2), (5, 5, 0, 2)})
        node = self.session.dag.nodes[self.session.dag.order[-1]]
        self.assertEqual(node.query["kind"], "planar_face")
        self.assertNotIn("sketch_id", node.params)
        resolved = safe.resolve_surface_query(self.support, node.query)
        for actual, expected in zip(resolved["point"], (5, 5, 10)):
            self.assertAlmostEqual(actual, expected, places=6)
        self.report("axis (5,5), -z, exit z=0, removed 40pi; face-point query, no sketch", error)

    def test_cmd_so_hole_placement_from_sketch(self):
        """CMD-SO-HOLE-PLACEMENT-FROM-SKETCH"""
        plane = safe.plane_frame((0, 0, 10), (0, 0, 1), (1, 0, 0))
        self.session.apply("sketch", {"plane": plane,
            "points": {"a": [15, 5], "b": [5, 15], "c": [1, 1], "d": [2, 1]},
            "circles": {"c1": {"center": "a", "r": 2}, "c2": {"center": "b", "r": 2}},
            "lines": {"line": ["c", "d"]}, "constraints": []})
        sketch_id = self.session.dag.order[-1]
        args = {"sketch_id": sketch_id, "sketch_entity_ids": ["c1", "c2"], "diameter": 4, "depth": 10}
        error = self.assert_rejected_unchanged(self.session, lambda: self.session.apply(
            "hole", {**args, "sketch_entity_ids": ["line"]}))
        self.assertIn("hole placement requires selected sketch circles or points", error)
        self.assert_rejected_unchanged(self.session, lambda: self.session.apply(
            "hole", {**args, "sketch_entity_ids": []}))
        self.assert_rejected_unchanged(self.session, lambda: self.session.apply(
            "hole", {**args, "sketch_entity_ids": ["c1", "line"]}))
        self.assert_rejected_unchanged(self.session, lambda: self.session.apply(
            "hole", {**args, "style": "tapped"}))
        self.assertAlmostEqual(self.session.dag.body.volume(), 4000, places=6)
        self.session.apply("hole", args)
        self.removed(80 * math.pi)
        sketch = self.session.dag.nodes[sketch_id].params
        centers = [tuple(sketch["points"][sketch["circles"][ident]["center"]]) for ident in ("c1", "c2")]
        self.cylinders(centers)
        self.assertEqual(circular_edges(self.session.dag.body.raw),
                         {(x, y, z, 2) for x, y in centers for z in (0, 10)})
        self.assertGreater(math.dist(*centers), 4)
        reopened = Session()
        reopened.load_document(self.session.save_document())
        self.assertAlmostEqual(reopened.dag.body.volume(), 4000 - 80 * math.pi, places=6)
        self.report("two disjoint -z holes at sketch circle centers, removed 80pi; roundtrip", error)

    def test_cmd_so_simple_hole(self):
        """CMD-SO-SIMPLE-HOLE"""
        self.pick()
        error = self.assert_rejected_unchanged(self.session, lambda: self.session.apply("hole", {"diameter": 4, "depth": 0}))
        self.assertIn("hole depth must be a finite positive number", error)
        self.assertAlmostEqual(self.session.dag.body.volume(), 4000, places=6)
        self.session.apply("hole", {"diameter": 4, "depth": 10})
        self.removed(40 * math.pi)
        self.cylinders([(10, 10)])
        self.assertEqual(circular_edges(self.session.dag.body.raw), {(10, 10, 10, 2), (10, 10, 0, 2)})
        self.report("removed 40pi; one entrance/exit circle; one valid solid", error)

    def test_cmd_so_counterbore_hole(self):
        """CMD-SO-COUNTERBORE-HOLE"""
        self.pick()
        args = {"style": "counterbore", "diameter": 4, "depth": 10,
                "counterbore_diameter": 8, "counterbore_depth": 2}
        error = self.assert_rejected_unchanged(self.session, lambda: self.session.apply("hole", {**args, "counterbore_depth": -1}))
        self.session.apply("hole", args)
        self.removed(64 * math.pi)
        body = self.session.dag.body
        self.assertEqual(circular_edges(body.raw), {(10, 10, 10, 4), (10, 10, 8, 4), (10, 10, 8, 2), (10, 10, 0, 2)})
        shoulders = [(face, surface) for face, surface in surfaces(body, GeomAbs_Plane)
                     if abs(surface.Plane().Location().Z() - 8) < 1e-6]
        self.assertEqual(len(shoulders), 1)
        face, _ = shoulders[0]
        self.assertEqual(circular_edges(face), {(10, 10, 8, 4), (10, 10, 8, 2)})
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props)
        self.assertAlmostEqual(props.Mass(), 12 * math.pi, places=6)
        self.assertEqual(surfaces(body, GeomAbs_Cone), [])
        self.report("removed 64pi; planar annular shoulder area 12pi at z=8; diameter4 exit", error)

    def test_cmd_so_countersink_hole(self):
        """CMD-SO-COUNTERSINK-HOLE"""
        self.pick()
        args = {"style": "countersink", "diameter": 4, "depth": 10,
                "countersink_diameter": 8, "countersink_angle": 90}
        error = self.assert_rejected_unchanged(self.session, lambda: self.session.apply("hole", {**args, "countersink_diameter": 3}))
        self.assertIn("countersink diameter must exceed hole diameter", error)
        self.session.apply("hole", args)
        self.removed(152 * math.pi / 3)
        body = self.session.dag.body
        cones = surfaces(body, GeomAbs_Cone)
        self.assertEqual(len(cones), 1)
        face, surface = cones[0]
        self.assertAlmostEqual(abs(surface.Cone().SemiAngle()), math.pi / 4, places=6)
        self.assertEqual(circular_edges(face), {(10, 10, 10, 4), (10, 10, 8, 2)})
        self.assertEqual(circular_edges(body.raw), {(10, 10, 10, 4), (10, 10, 8, 2), (10, 10, 0, 2)})
        self.assertEqual(len(surfaces(body, GeomAbs_Plane)), 6)
        self.report("removed 152pi/3; 90deg cone radius4→2 over 2mm; no planar shoulder", error)

    def test_cmd_so_hole_tap_thread_drill_point_variants(self):
        """CMD-SO-HOLE-TAP-THREAD-DRILL-POINT-VARIANTS"""
        self.pick()
        args = {"style": "tapped", "diameter": 8.5, "depth": 8, "thread_length": 8,
                "thread_designation": "M10x1.5", "thread_pitch": 1.5, "drill_tip_angle": 118}
        error = self.assert_rejected_unchanged(self.session, lambda: self.session.apply("hole", {**args, "diameter": 10.5}))
        self.assertIn("tapped hole diameter must match the selected tap-drill size", error)
        for angle in (0, 180):
            self.assert_rejected_unchanged(self.session, lambda: self.session.apply(
                "hole", {**args, "drill_tip_angle": angle}))
        self.session.apply("hole", args)
        body = self.session.dag.body
        self.assertEqual(body.backend, "occt")
        self.assertTrue(BRepCheck_Analyzer(body.raw).IsValid())
        node = self.session.dag.nodes[self.session.dag.order[-1]]
        for key, expected in args.items():
            self.assertEqual(node.params[key], expected)
        point = safe.resolve_surface_query(self.support, node.query)["point"]
        for actual, expected in zip(point, (10, 10, 10)):
            self.assertAlmostEqual(actual, expected, places=6)
        self.cylinders([(10, 10)], radius=4.25)
        callout = self.session.dag.mesh["thread_callouts"][-1]
        self.assertEqual((callout["designation"], callout["length"]), ("M10x1.5", 8))
        cones = surfaces(body, GeomAbs_Cone)
        self.assertEqual(len(cones), 1)
        face, surface = cones[0]
        depth = 4.25 / math.tan(math.radians(59))
        self.assertAlmostEqual(abs(surface.Cone().SemiAngle()), math.radians(59), places=6)
        self.assertAlmostEqual(surface.Cone().Apex().Z(), 2 - depth, places=6)
        circles = circular_edges(face)
        self.assertIn((10, 10, 2, 4.25), circles)
        exit_radius = 4.25 - 2 * math.tan(math.radians(59))
        self.assertIn((10, 10, 0, round(exit_radius, 6)), circles)
        self.assertLess(surface.Cone().Apex().Z(), 0)
        removed = math.pi * 4.25**2 * 8 + math.pi * 2 / 3 * (4.25**2 + 4.25 * exit_radius + exit_radius**2)
        self.removed(removed)
        reopened = Session()
        reopened.load_document(self.session.save_document())
        self.assertEqual(reopened.dag.nodes[node.id].params["drill_tip_angle"], 118)
        self.assertAlmostEqual(reopened.dag.body.volume(), body.volume(), places=6)
        self.report("center/spec/drill diameter/tip angle separate; cone theoretical depth=4.25/tan59; actual cone clipped at plate bottom", error)


if __name__ == "__main__":
    unittest.main()
