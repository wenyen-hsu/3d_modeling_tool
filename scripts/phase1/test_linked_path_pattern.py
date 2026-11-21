from __future__ import annotations

import copy
import hashlib
import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viewer
from viewer import Session, HistoryReplayError
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire, BRepBuilderAPI_MakeFace
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
from OCP.BRepTools import BRepTools
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.GeomAPI import GeomAPI_PointsToBSpline
from OCP.GProp import GProp_GProps
from OCP.TColgp import TColgp_Array1OfPnt
from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Pnt, gp_Vec

_original = viewer._hist._load_safe


def setUpModule():
    safe = _original()
    safe._prefer_usd = lambda: False
    safe.usd_brep_available = lambda: False
    viewer._hist._load_safe = lambda: safe


def tearDownModule():
    viewer._hist._load_safe = _original


def center(body):
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(body.raw, props)
    return props.CentreOfMass().Coord()


def digest(body, path):
    BRepTools.Write_s(body.raw, str(path))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def circle_fixture(orientation="identical"):
    session = Session()
    session.apply("box", {"origin": [20, 0, 0], "length": 10, "width": 10, "height": 10})
    sketch = viewer._hist._sketch.empty_sketch()
    viewer._hist._sketch.add_point(sketch, 0, 0, "center")
    viewer._hist._sketch.add_circle(sketch, "center", 20, "circle")
    session.apply("sketch", sketch)
    sketch_id = session.dag.order[-1]
    session.apply("pattern_path", {"path_source": "sketch", "path_sketch_id": sketch_id,
        "path_curve_ref": "circle", "count": 3, "path_fraction": 0.25,
        "orientation": orientation, "result_mode": "separate"})
    return session, session.dag.order[-1]


class LinkedPathTests(unittest.TestCase):
    def assert_vector(self, actual, expected, places=6):
        for a, b in zip(actual, expected):
            self.assertAlmostEqual(a, b, places=places)

    def test_quarter_circle_positions_rotations_and_volume(self):
        for mode in ("identical", "path_direction"):
            session, node_id = circle_fixture(mode)
            self.assertEqual(len(session.dag.bodies), 3)
            self.assertAlmostEqual(sum(body.volume() for body in session.dag.bodies.values()), 3000)
            for i in (1, 2):
                angle = i * math.pi / 4
                point = (20 * math.cos(angle), 20 * math.sin(angle), 0)
                body = session.dag.bodies[viewer._hist._generated_body_id(node_id, i)]
                if mode == "identical":
                    expected = [point[0] + 5, point[1] + 5, 5]
                else:
                    expected = [point[0] + 5 * (math.cos(angle) - math.sin(angle)),
                                point[1] + 5 * (math.sin(angle) + math.cos(angle)), 5]
                self.assert_vector(center(body), expected)
                lo, hi = body.bounding_box(True)
                width = 10 if mode == "identical" else 10 * (abs(math.cos(angle)) + abs(math.sin(angle)))
                self.assert_vector([hi[k] - lo[k] for k in range(3)], [width, width, 10])
            print(f"quarter-circle {mode}: stations_deg=[0,45,90], total_volume=3000")

    def test_straight_body_edge_stations_and_stale_reference(self):
        session = Session()
        session.apply("box", {"length": 24, "width": 2, "height": 2})
        path_id = session.dag.active_body_id
        frame = next(frame for frame in session.dag.mesh["edge_frames"] if abs(frame["end"][0] - frame["start"][0]) > 23)
        session.apply("box", {"length": 10, "width": 10, "height": 10, "new_body": True})
        source_center = center(session.dag.body)
        session.apply("pattern_path", {"path_source": "edge", "path_body_id": path_id,
            "path_edge_ref": frame["path_ref"], "count": 3, "result_mode": "separate"})
        node_id = session.dag.order[-1]
        sign = 1 if frame["end"][0] > frame["start"][0] else -1
        for i in (1, 2):
            body = session.dag.bodies[viewer._hist._generated_body_id(node_id, i)]
            self.assertAlmostEqual(center(body)[0] - source_center[0], sign * 12 * i)
        before = session.save_document()
        with self.assertRaises(HistoryReplayError):
            session.edit(path_id, {"length": 25})
        self.assertEqual(session.save_document(), before)

    def test_native_arc_and_bspline_edges_arc_length_not_parameter_spacing(self):
        safe = viewer._hist._load_safe()
        arc = BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(gp_Pnt(), gp_Dir(0, 0, 1)), 20), 0, math.pi / 2).Edge()
        points = TColgp_Array1OfPnt(1, 4)
        for i, xyz in enumerate(((0, 0, 0), (1, 4, 0), (3, 8, 0), (25, 0, 0)), 1):
            points.SetValue(i, gp_Pnt(*xyz))
        spline = BRepBuilderAPI_MakeEdge(GeomAPI_PointsToBSpline(points).Curve()).Edge()
        for edge in (arc, spline):
            curve = BRepAdaptor_Curve(edge)
            start, end = curve.Value(curve.FirstParameter()), curve.Value(curve.LastParameter())
            wire = BRepBuilderAPI_MakeWire(edge, BRepBuilderAPI_MakeEdge(end, start).Edge()).Wire()
            path_body = safe.Solid("occt", BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(wire).Face(), gp_Vec(0, 0, 1)).Shape())
            safe.assert_solid(path_body, label="native path fixture")
            ref = safe.edge_path_reference(edge)
            path = safe.edge_path_wire(path_body, ref)
            seed = safe.box((start.X(), start.Y(), start.Z()), 1, 1, 1)
            copies = safe.pattern_path_copies(seed, count=3, curve=path)
            length = GCPnts_AbscissaPoint.Length_s(curve, curve.FirstParameter(), curve.LastParameter(), 1e-9)
            parameter = GCPnts_AbscissaPoint(1e-9, curve, length / 2, curve.FirstParameter()).Parameter()
            expected = curve.Value(parameter).Coord()
            self.assert_vector(center(copies[0]), [v + 0.5 for v in expected])
            if edge.IsSame(spline):
                uniform = curve.Value((curve.FirstParameter() + curve.LastParameter()) / 2)
                self.assertGreater(uniform.Distance(gp_Pnt(*expected)), 0.01)

    def test_edit_reverse_fraction_reopen_undo_redo_and_ids(self):
        session, node_id = circle_fixture()
        ids = list(session.dag.bodies)
        original = center(session.dag.bodies[ids[-1]])
        session.edit(node_id, {"reverse": True, "path_fraction": 0.5, "orientation": "path_direction"})
        changed = center(session.dag.bodies[ids[-1]])
        self.assertNotEqual(changed, original)
        self.assert_vector(changed, [-25, -5, 5])
        self.assert_vector(center(session.dag.bodies[ids[-2]]), [5, -25, 5])
        reopened = Session()
        reopened.load_document(session.save_document())
        self.assertEqual(list(reopened.dag.bodies), ids)
        self.assert_vector(center(reopened.dag.bodies[ids[-1]]), changed)
        reopened.undo()
        self.assert_vector(center(reopened.dag.bodies[ids[-1]]), original)
        reopened.redo()
        self.assert_vector(center(reopened.dag.bodies[ids[-1]]), changed)
        reopened.edit(node_id, {"count": 1})
        self.assertEqual(len(reopened.dag.bodies), 1)
        reopened.undo()
        self.assertEqual(list(reopened.dag.bodies), ids)

    def test_sketch_polyline_and_sampled_spline(self):
        for spline in (False, True):
            session = Session()
            sketch = viewer._hist._sketch.empty_sketch()
            if spline:
                ref = viewer._hist._sketch.add_spline(sketch, [(0, 0), (3, 8), (24, 0)])
            else:
                viewer._hist._sketch.add_line(sketch, (0, 0), (4, 0), "a")
                viewer._hist._sketch.add_line(sketch, (4, 0), (24, 0), "b")
                ref = "a,b"
            session.apply("sketch", sketch)
            sketch_id = session.dag.order[-1]
            session.apply("pattern_path", {"path_source": "sketch", "path_sketch_id": sketch_id,
                "path_curve_ref": ref, "count": 3, "result_mode": "separate"})
            self.assertEqual(len(session.dag.bodies), 3)
            if not spline:
                node_id = session.dag.order[-1]
                self.assert_vector(center(session.dag.bodies[viewer._hist._generated_body_id(node_id, 1)]), [17, 5, 5])

    def test_rejections_preserve_params_selection_native_and_last_saved_bytes(self):
        session, node_id = circle_fixture()
        session.select("face", 0, session.dag.active_body_id)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session.document_backup_path = root / "saved.json"
            session.save_document_to_backup()
            saved_hash = hashlib.sha256(session.document_backup_path.read_bytes()).hexdigest()
            before = copy.deepcopy(session.save_document())
            selection = copy.deepcopy(session.dag.selection)
            hashes = {key: digest(body, root / f"saved-{key}.brep") for key, body in session.dag.bodies.items()}
            for params in ({"path_curve_ref": "missing"}, {"path_sketch_id": "missing"}, {"count": 0},
                {"count": 1.5}, {"path_fraction": 0}, {"orientation": "bad"},
                {"path_source": "edge", "path_body_id": "missing", "path_edge_ref": "stale"},
                {"path_source": "edge", "path_body_id": session.dag.active_body_id, "path_edge_ref": "stale"},
                {"path_source": "edge", "path_body_id": session.dag.active_body_id, "path_edge_ref": ""},
                {"path_source": "segment", "path_start": [0, 0, 0], "path_end": [0, 0, 0]}):
                with self.assertRaises(HistoryReplayError):
                    session.edit(node_id, params)
                self.assertEqual(session.save_document(), before)
                self.assertEqual(session.dag.selection, selection)
                self.assertEqual(hashlib.sha256(session.document_backup_path.read_bytes()).hexdigest(), saved_hash)
                for key, body in session.dag.bodies.items():
                    self.assertEqual(digest(body, root / "current.brep"), hashes[key])
                    self.assertEqual(hashlib.sha256((root / f"saved-{key}.brep").read_bytes()).hexdigest(), hashes[key])
            print(f"linked-path rejection native SHA-256 unchanged: {hashes}")

    def test_legacy_segment_params_stay_unchanged_and_reverse_partial_segment(self):
        session = Session()
        session.apply("pattern_path", {"count": 3, "path_start": [0, 0, 0], "path_end": [24, 0, 0]})
        node_id = session.dag.order[-1]
        params = copy.deepcopy(session.dag.nodes[node_id].params)
        self.assertNotIn("path_source", params)
        self.assertNotIn("orientation", params)
        reopened = Session()
        reopened.load_document(session.save_document())
        self.assertEqual(reopened.dag.nodes[node_id].params, params)
        reopened.edit(node_id, {"reverse": True, "path_fraction": 0.5})
        source = center(reopened.dag.body)
        for i in (1, 2):
            position = center(reopened.dag.bodies[viewer._hist._generated_body_id(node_id, i)])
            self.assert_vector(position, [source[0] - 6 * i, source[1], source[2]])


if __name__ == "__main__":
    unittest.main()
