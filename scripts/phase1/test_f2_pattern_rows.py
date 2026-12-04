from __future__ import annotations

import hashlib
import json
import math
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.Bnd import Bnd_Box
from OCP.GProp import GProp_GProps
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.TopAbs import TopAbs_FACE, TopAbs_EDGE
from OCP.TopoDS import TopoDS

sys.path.insert(0, str(Path(__file__).resolve().parent))

import viewer
from viewer import HistoryReplayError, Session
from test_f2_thread_rows import brep_sha

safe = viewer._hist._load_safe()
_original_load_safe = viewer._hist._load_safe
_original_prefer_usd = safe._prefer_usd
_original_usd_available = safe.usd_brep_available


def setUpModule():
    if not safe.occt_available():
        raise RuntimeError("pattern rows require native OCCT")
    safe._prefer_usd = lambda: False
    safe.usd_brep_available = lambda: False
    viewer._hist._load_safe = lambda: safe


def tearDownModule():
    viewer._hist._load_safe = _original_load_safe
    safe._prefer_usd = _original_prefer_usd
    safe.usd_brep_available = _original_usd_available


def fx_f2_patterns(session, recipe):
    if recipe == "wedge":
        session.apply("box", {"origin": [-5, -5, 0], "length": 50, "width": 10, "height": 20})
        session.apply("planar_cut", {"point": [0, 0, 10], "normal": [.1, 0, -1]})
        support = session.dag.body.copy()
        session.apply("hole", {"origin": [0, 0, 10], "direction": [0, 0, -1],
            "diameter": 2, "extent": "to_object", "target_point": [0, 0, 0], "target_normal": [0, 0, 1]})
        return support, session.dag.order[-1]
    origin = {"rectangular": [0, 0, 0], "circular": [10, -5, 0], "mirror": [2, 0, 0]}[recipe]
    session.apply("box", {"origin": origin, "length": 10, "width": 10, "height": 10})
    return session.dag.body.copy(), session.dag.active_body_id


def mass(shape):
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    return props.Mass()


def shape_signature(body):
    faces = []
    for raw in safe._brep_features().subshapes(body.raw, TopAbs_FACE):
        face = TopoDS.Face_s(raw)
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props, 1e-12)
        bounds = Bnd_Box()
        BRepBndLib.AddOptimal_s(face, bounds, False, False)
        boundary = sorted(safe._feature_edge_reference(TopoDS.Edge_s(edge))
                          for edge in safe._brep_features().subshapes(face, TopAbs_EDGE))
        faces.append((str(BRepAdaptor_Surface(face).GetType()),
                      round(props.Mass(), 7), tuple(round(v, 7) for v in props.CentreOfMass().Coord()),
                      tuple(round(v, 7) for v in bounds.Get()), tuple(boundary)))
    edges = sorted(safe._feature_edge_reference(TopoDS.Edge_s(edge))
                   for edge in safe._brep_features().subshapes(body.raw, TopAbs_EDGE))
    return {"faces": sorted(faces), "edges": edges}


class PatternRowTests(unittest.TestCase):
    def test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_PATTERN_AND_MIRROR_PATTERN_COMPUTE_OPTIMIZED_IDENTICAL_ADJUST_profile_signature(self):
        reference = Session()
        support, _ = fx_f2_patterns(reference, "wedge")
        session = self.session
        session.dag.load_definitions([])
        session.apply("sketch", {
            "plane": safe.plane_frame((0, -5, 0), (0, 1, 0), (1, 0, 0)),
            "points": {"p0": [-5, 0], "p1": [45, 0], "p2": [45, -14.5], "p3": [-5, -9.5]},
            "lines": {"l0": ["p0", "p1"], "l1": ["p1", "p2"], "l2": ["p2", "p3"], "l3": ["p3", "p0"]},
            "constraints": [],
        })
        session.apply("sketch_extrude", {"distance": 10})
        self.assertEqual(shape_signature(session.dag.body), shape_signature(support))
        session.apply("hole", {"origin": [0, 0, 10], "direction": [0, 0, -1], "diameter": 2,
                               "extent": "to_object", "target_point": [0, 0, 0], "target_normal": [0, 0, 1]})
        self.assertEqual(shape_signature(session.dag.body), shape_signature(reference.dag.body))
        for body in (session.dag.body, reference.dag.body):
            cylindrical = [face for face in shape_signature(body)["faces"] if "Cylinder" in face[0]]
            self.assertEqual(len(cylindrical), 1)
            self.assertAlmostEqual(cylindrical[0][1], 20 * math.pi, places=7)

    def test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_PATTERN_AND_MIRROR_PATTERN_COMPUTE_OPTIMIZED_IDENTICAL_ADJUST_sketch_point_to_seed(self):
        legacy = Session()
        support, _ = fx_f2_patterns(legacy, "wedge")
        session = self.session
        session.apply("box", {"origin": [-5, -5, 0], "length": 50, "width": 10, "height": 20})
        session.apply("planar_cut", {"point": [0, 0, 10], "normal": [.1, 0, -1]})
        session.apply("plane_offset", {"reference_mode": "plane", "plane_ref": "world-xy", "distance": 25})
        session.apply("sketch", {"plane": dict(session.dag.plane), "points": {"p1": [0, 0]}, "lines": {}, "circles": {}, "constraints": []})
        sketch = session.dag.order[-1]
        session.apply("hole", {"sketch_id": sketch, "sketch_entity_ids": ["p1"], "diameter": 2, "extent": "to_object",
                               "target_point": [3, 2, 0], "target_normal": [0, 0, -1], "target_face_point": [3, 2, 0]})
        seed = session.dag.order[-1]
        self.assertEqual(shape_signature(session.dag.body), shape_signature(legacy.dag.body))
        session.apply("pattern_feature", {"seed_feature_id": seed, "count": 3, "spacing": 20, "direction": [1, 0, 0], "compute": "adjust"})
        pattern = session.dag.order[-1]
        self.assert_depths(support, (10, 12, 14))
        session.edit(pattern, {"compute": "identical"})
        self.assert_depths(support, (10, 10, 10))
        session.save_document_to_backup()
        reopened = Session()
        reopened.load_document(json.loads(session.document_backup_path.read_bytes()))
        reopened.replay()
        self.assertEqual(shape_signature(reopened.dag.body), shape_signature(session.dag.body))
        self.assertRegex(self.assert_rejected_unchanged(session, lambda: session.edit(pattern, {"compute": "optimized"})), "fixed-distance termination.*use Adjust")

    def test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_PATTERN_AND_MIRROR_PATTERN_COMPUTE_OPTIMIZED_IDENTICAL_ADJUST_boolean_count(self):
        before = safe.box((0, 0, 0), 80, 10, 10)
        params = {"origin": [5, 5, 10], "direction": [0, 0, -1], "diameter": 2, "depth": 3}
        after = safe.hole(before, **params)
        seed = safe.capture_feature_seed(before, after, "hole", params, {})
        layout = {"layout": "linear", "count": 3, "spacing": 20, "direction": [1, 0, 0], "compute": "optimized"}
        with patch.object(safe, "boolean_difference", wraps=safe.boolean_difference) as cut, patch.object(safe, "boolean_union", wraps=safe.boolean_union) as join:
            result = safe.pattern_feature(after, seed, layout)
        self.assertEqual((cut.call_count, join.call_count), (1, 0))
        self.assertAlmostEqual(before.volume() - result.volume(), 9 * math.pi, places=8)

        base = safe.boolean_union(safe.box((0, 0, 0), 10, 10, 10), safe.box((10, 0, 0), 10, 5, 10))
        rounded = safe.fillet_own_edges(base, radius=.5)
        mixed = safe.capture_feature_seed(base, rounded, "fillet", {"radius": .5}, {})
        self.assertEqual({action for action, tool in mixed["deltas"]}, {"cut", "join"})
        body = safe.boolean_union(rounded, safe.box((0, -2, 0), 80, 2, 10))
        for x in (30, 60):
            body = safe.boolean_union(body, safe.translate(base, (x, 0, 0)))
        with patch.object(safe, "boolean_difference", wraps=safe.boolean_difference) as cut, patch.object(safe, "boolean_union", wraps=safe.boolean_union) as join:
            result = safe.pattern_feature(body, mixed, {**layout, "spacing": 30})
        self.assertEqual((cut.call_count, join.call_count), (1, 1))
        self.assertTrue(BRepCheck_Analyzer(result.raw).IsValid())

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.session = Session(document_backup_path=Path(self.directory.name) / "saved.json")

    def assert_rejected_unchanged(self, session, command):
        session.save_document_to_backup()
        before = session.document_signature()
        digest = lambda data: hashlib.sha256(data).hexdigest()
        saved_sha = digest(session.document_backup_path.read_bytes())
        saved_bytes = session.document_backup_path.read_bytes()
        doc_sha = digest(session._document_bytes()[1])
        geometry = {ident: (brep_sha(body), body.volume()) for ident, body in session.dag.bodies.items()}
        with self.assertRaises((HistoryReplayError, ValueError, safe.KernelAssertError)) as caught:
            command()
        self.assertEqual(session.document_signature(), before)
        self.assertEqual(digest(session.document_backup_path.read_bytes()), saved_sha)
        self.assertEqual(digest(session._document_bytes()[1]), doc_sha)
        self.assertEqual({ident: (brep_sha(body), body.volume()) for ident, body in session.dag.bodies.items()}, geometry)
        session.save_document_to_backup()
        self.assertEqual(session.document_backup_path.read_bytes(), saved_bytes)
        self.assertEqual(digest(session.document_backup_path.read_bytes()), saved_sha)
        self.assertEqual(session.document_signature(), before)
        return str(caught.exception)

    def vector(self, actual, expected):
        self.assertEqual(len(actual), len(expected))
        for value, target in zip(actual, expected):
            self.assertAlmostEqual(value, target, places=6)

    def bodies(self, count, volume):
        self.assertEqual(len(self.session.dag.bodies), count)
        self.assertAlmostEqual(sum(body.volume() for body in self.session.dag.bodies.values()), volume, places=6)
        for body in self.session.dag.bodies.values():
            self.assertEqual(body.backend, "occt")
            self.assertTrue(BRepCheck_Analyzer(body.raw).IsValid())

    def report(self, invariant, error):
        print(f"ROW {self._testMethodDoc} invariant: {invariant} ; invalid rejected: {error}")

    def test_cmd_so_cmdp_so_solid_create_modify_pattern_pattern_and_mirror_rectangular_pattern(self):
        """CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-PATTERN-AND-MIRROR-RECTANGULAR-PATTERN"""
        source, ident = fx_f2_patterns(self.session, "rectangular")
        args = {"count_u": 3, "count_v": 1, "spacing_u": 20, "spacing_v": 0,
                "dir_u": [1, 0, 0], "dir_v": [0, 1, 0], "result_mode": "separate"}
        error = self.assert_rejected_unchanged(self.session, lambda: self.session.apply(
            "pattern_rect", {**args, "count_u": 1.5}))
        self.assertIn("pattern_rectangular count_u must be a positive integer", error)
        self.bodies(1, 1000)
        self.session.apply("pattern_rect", args)
        self.bodies(3, 3000)
        boxes = sorted(body.bounding_box(True) for body in self.session.dag.bodies.values())
        for (low, high), x in zip(boxes, (0, 20, 40)):
            self.vector(low, (x, 0, 0))
            self.vector(high, (x + 10, 10, 10))
            self.vector([b - a for a, b in zip(low, high)], (10, 10, 10))
        self.assertEqual(brep_sha(self.session.dag.bodies[ident]), brep_sha(source))
        self.report("translations x=0/20/40; 3 separate 10mm cubes; volume3000; source retained", error)

    def test_cmd_so_cmdp_so_solid_create_modify_pattern_pattern_and_mirror_circular_pattern(self):
        """CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-PATTERN-AND-MIRROR-CIRCULAR-PATTERN"""
        source, ident = fx_f2_patterns(self.session, "circular")
        args = {"count": 4, "angle_deg": 360, "axis_origin": [0, 0, 0],
                "axis_dir": [0, 0, 1], "result_mode": "separate"}
        error = self.assert_rejected_unchanged(self.session, lambda: self.session.apply(
            "pattern_circ", {**args, "axis_dir": [0, 0, 0]}))
        self.bodies(1, 1000)
        self.session.apply("pattern_circ", args)
        self.bodies(4, 4000)
        measured = []
        for body in self.session.dag.bodies.values():
            props = GProp_GProps()
            BRepGProp.VolumeProperties_s(body.raw, props)
            center = props.CentreOfMass().Coord()
            angle = math.degrees(math.atan2(center[1], center[0])) % 360
            if abs(angle - 360) < 1e-6:
                angle = 0
            measured.append((angle, center, body.bounding_box(True)))
        expected = [(15, 0, 5), (0, 15, 5), (-15, 0, 5), (0, -15, 5)]
        for (angle, center, (low, high)), degrees, target in zip(sorted(measured), (0, 90, 180, 270), expected):
            self.assertAlmostEqual(angle, degrees, places=6)
            self.vector(center, target)
            self.vector(low, [v - 5 for v in target])
            self.vector(high, [v + 5 for v in target])
        self.assertEqual(brep_sha(self.session.dag.bodies[ident]), brep_sha(source))
        self.report("4 bodies/volume4000; centers (15,0,5)/(0,15,5)/(-15,0,5)/(0,-15,5), angles0/90/180/270; zero direction rejected", error)

    def test_cmd_so_cmdp_so_solid_create_modify_pattern_pattern_and_mirror_mirror(self):
        """CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-PATTERN-AND-MIRROR-MIRROR"""
        source, ident = fx_f2_patterns(self.session, "mirror")
        args = {"point": [0, 0, 0], "normal": [1, 0, 0], "result_mode": "separate", "keep_original": True}
        error = self.assert_rejected_unchanged(self.session, lambda: self.session.apply(
            "mirror", {**args, "normal": [0, 0, 0]}))
        self.assertIn("mirror normal must be non-zero", error)
        self.bodies(1, 1000)
        self.session.apply("mirror", args)
        self.bodies(2, 2000)
        reflected, = [body for body_id, body in self.session.dag.bodies.items() if body_id != ident]
        low, high = reflected.bounding_box(True)
        self.vector(low, (-12, 0, 0))
        self.vector(high, (-2, 10, 10))
        source_low, source_high = self.session.dag.bodies[ident].bounding_box(True)
        self.vector(source_low, (2, 0, 0))
        self.vector(source_high, (12, 10, 10))
        self.assertGreater(source_low[0], high[0])
        self.assertAlmostEqual(source_low[0], -high[0], places=6)
        self.assertAlmostEqual(source_high[0], -low[0], places=6)
        self.assertAlmostEqual((source_low[0] + source_high[0]) / 2, -(low[0] + high[0]) / 2, places=6)
        self.assertEqual(brep_sha(self.session.dag.bodies[ident]), brep_sha(source))
        self.report("mirror x=-12..-2, same y/z; two disjoint bodies/volume2000; equal near/far/center plane distances; source unchanged", error)

    def assert_depths(self, support, expected):
        body = self.session.dag.body
        self.assertEqual(body.backend, "occt")
        self.assertEqual(len(self.session.dag.bodies), 1)
        self.assertTrue(BRepCheck_Analyzer(body.raw).IsValid())
        cut = BRepAlgoAPI_Cut(support.copy().raw, body.copy().raw)
        self.assertTrue(cut.IsDone())
        depths = []
        for x in (0, 20, 40):
            probe = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, 0, -1), gp_Dir(0, 0, 1)), 1.5, 20).Shape()
            common = BRepAlgoAPI_Common(cut.Shape(), probe)
            self.assertTrue(common.IsDone())
            depths.append(mass(common.Shape()) / math.pi)
        for actual, target in zip(depths, expected):
            self.assertAlmostEqual(actual, target, places=6)
        self.assertAlmostEqual(support.volume() - body.volume(), sum(expected) * math.pi, places=6)

    def test_cmd_so_cmdp_so_solid_create_modify_pattern_pattern_and_mirror_pattern_compute_optimized_identical_adjust(self):
        """CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-PATTERN-AND-MIRROR-PATTERN-COMPUTE-OPTIMIZED-IDENTICAL-ADJUST"""
        support, seed = fx_f2_patterns(self.session, "wedge")
        self.assertAlmostEqual(support.volume(), 6000, places=6)
        seed_node = self.session.dag.nodes[seed]
        self.assertEqual(seed_node.params["extent"], "to_object")
        self.vector(seed_node.params["origin"], (0, 0, 10))
        self.session.apply("pattern_feature", {"seed_hole_id": seed, "count": 3, "spacing": 20,
            "direction": [1, 0, 0], "compute": "adjust"})
        node_id = self.session.dag.order[-1]
        self.assert_depths(support, (10, 12, 14))
        error = self.assert_rejected_unchanged(self.session, lambda: self.session.edit(node_id, {"compute": "unknown"}))
        self.assertIn("feature compute must be adjust, identical, or optimized", error)
        self.assertEqual(self.session.dag.nodes[node_id].params["compute"], "adjust")
        self.assert_depths(support, (10, 12, 14))
        optimized = self.assert_rejected_unchanged(self.session, lambda: self.session.edit(node_id, {"compute": "optimized"}))
        self.assertRegex(optimized.lower(), r"optimized.*unsupported")
        self.assertRegex(optimized, r"fixed-distance termination.*use Adjust")
        self.assertEqual(self.session.dag.nodes[node_id].params["compute"], "adjust")
        self.assert_depths(support, (10, 12, 14))
        self.session.edit(node_id, {"compute": "identical"})
        self.assertEqual(self.session.dag.nodes[node_id].params["compute"], "identical")
        self.assert_depths(support, (10, 10, 10))
        error_identical = self.assert_rejected_unchanged(self.session, lambda: self.session.edit(node_id, {"compute": "unknown"}))
        self.assertIn("feature compute must be adjust, identical, or optimized", error_identical)
        self.assertEqual(self.session.dag.nodes[node_id].params["compute"], "identical")
        self.assert_depths(support, (10, 10, 10))
        self.report(f"adjust depths10/12/14; identical10/10/10; prior mode/geometry retained; {optimized}", f"{error} / {error_identical}")

    def test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_PATTERN_AND_MIRROR_PATTERN_COMPUTE_OPTIMIZED_IDENTICAL_ADJUST_fixed_tool(self):
        """CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-PATTERN-AND-MIRROR-PATTERN-COMPUTE-OPTIMIZED-IDENTICAL-ADJUST: fixed tool batching and persistence"""
        for feature in ("hole", "extrude"):
            with self.subTest(feature=feature):
                session = Session(document_backup_path=Path(self.directory.name) / f"{feature}.json")
                session.apply("box", {"origin": [-5, -5, 0], "length": 50, "width": 10, "height": 10})
                if feature == "hole":
                    session.apply("hole", {"origin": [0, 0, 10], "direction": [0, 0, -1], "diameter": 2, "depth": 6})
                    expected = 5000 - 18 * math.pi
                else:
                    session.apply("extrude", {"origin": [-1, -1, 0], "direction": [0, 0, 1], "size_xy": [2, 2], "distance": 4, "operation": "cut"})
                    expected = 5000 - 3 * 16
                seed = session.dag.order[-1]
                session.apply("pattern_feature", {"seed_feature_id": seed, "count": 3, "spacing": 20,
                    "direction": [1, 0, 0], "compute": "identical"})
                node = session.dag.order[-1]
                signature = shape_signature(session.dag.body)
                volume = session.dag.body.volume()
                with patch.object(safe, "hole", wraps=safe.hole) as evaluate, patch.object(safe, "capture_feature_seed", wraps=safe.capture_feature_seed) as capture:
                    session.edit(node, {"compute": "optimized"})
                    self.assertEqual(capture.call_count, 1)
                    self.assertEqual(evaluate.call_count, 1 if feature == "hole" else 0)
                self.assertEqual(shape_signature(session.dag.body), signature)
                self.assertAlmostEqual(session.dag.body.volume(), volume, places=9)
                self.assertAlmostEqual(volume, expected, places=9)
                if feature == "extrude":
                    self.assertEqual(round(volume, 9), expected)
                    self.assertEqual(round(session.dag.body.volume(), 9), expected)
                self.assertTrue(BRepCheck_Analyzer(session.dag.body.raw).IsValid())
                session.save_document_to_backup()
                reopened = Session(document_backup_path=Path(self.directory.name) / f"{feature}-open.json")
                reopened.load_document(json.loads(session.document_backup_path.read_bytes()))
                reopened.replay()
                self.assertEqual(reopened.dag.nodes[node].params["compute"], "optimized")
                self.assertEqual(shape_signature(reopened.dag.body), signature)
                self.assertAlmostEqual(reopened.dag.body.volume(), expected, places=9)
                session.edit(node, {"count": 1})
                self.assertAlmostEqual(session.dag.body.volume(), 5000 - (6 * math.pi if feature == "hole" else 16), places=9)
                self.assertRegex(self.assert_rejected_unchanged(session, lambda: session.edit(node, {"count": 3, "spacing": 0})), "no material effect")
                self.assertRegex(self.assert_rejected_unchanged(session, lambda: session.edit(node, {"count": 3, "spacing": 100})), "no material effect")


if __name__ == "__main__":
    unittest.main()
