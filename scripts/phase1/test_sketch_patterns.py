from __future__ import annotations

import copy
import hashlib
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viewer
from OCP.BRepGProp import BRepGProp
from OCP.BRepTools import BRepTools
from OCP.GProp import GProp_GProps

sketch = viewer._hist._sketch
original_safe = viewer._hist._load_safe


def setUpModule():
    safe = original_safe()
    safe._prefer_usd = lambda: False
    safe.usd_brep_available = lambda: False
    viewer._hist._load_safe = lambda: safe


def tearDownModule():
    viewer._hist._load_safe = original_safe


def fixture(kind="circle", center=(0, 0)):
    session = viewer.Session()
    sk = sketch.empty_sketch()
    if kind == "line":
        sketch.add_line(sk, [2, 1], [6, 1], "seed")
    else:
        sketch.add_circle(sk, center, 1, "seed")
    session.apply("sketch", sk)
    return session


def native_hash(body, path):
    BRepTools.Write_s(body.raw, str(path))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def body_center(body):
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(body.raw, properties)
    return properties.CentreOfMass().Coord()


class SketchPatternTests(unittest.TestCase):
    def assert_uv(self, actual, expected):
        for a, b in zip(actual, expected):
            self.assertAlmostEqual(a, b, places=5)

    def apply_pattern(self, session, action, params):
        result = session.sketch_action(action, {"params": params})
        self.assertTrue(result["ok"], result.get("error"))
        return next(reversed(result["sketch"]["patterns"]))

    def centers(self, session):
        sk = session.dag.current_sketch()
        for circle in sk["circles"].values():
            self.assertAlmostEqual(circle["r"], 1, places=6)
        return [sk["points"][circle["center"]] for circle in sk["circles"].values()]

    def test_mirror_fixture_and_solver_drag(self):
        session = fixture("line")
        source = copy.deepcopy(session.dag.current_sketch())
        group = self.apply_pattern(session, "mirror", {"entities": ["seed"], "axis_start": [0, 0], "axis_end": [0, 1]})
        sk = session.dag.current_sketch()
        p, q = sk["lines"][f"{group}-1-seed"]
        self.assert_uv(sk["points"][p], [-2, 1])
        self.assert_uv(sk["points"][q], [-6, 1])
        self.assertEqual(sk["lines"]["seed"], source["lines"]["seed"])
        self.assertEqual(sum(row["kind"] == "symmetry" for row in sk["constraints"]), 2)
        source_point = sk["lines"]["seed"][0]
        result = session.sketch_action("drag", {"id": source_point, "u": 3, "v": 2})
        self.assertTrue(result["ok"], result.get("error"))
        self.assert_uv(session.dag.current_sketch()["points"][p], [-3, 2])
        # An existing line is also a valid axis, rather than creating an auxiliary axis.
        other = fixture("line")
        other.sketch_action("line", {"a": [0, -2], "b": [0, 2]})
        axis = next(reversed(other.dag.current_sketch()["lines"]))
        self.apply_pattern(other, "mirror", {"entities": ["seed"], "axis_ref": axis})
        print("FX-SKETCH-GEOMETRY mirror: endpoints=[(-2,1),(-6,1)]; solver drag -> (-3,2)")

    def test_rectangular_fixture_two_directions_suppression_and_source_drag(self):
        session = fixture()
        group = self.apply_pattern(session, "pattern_rect", {"entities": ["seed"], "count_u": 3, "spacing_u": 5})
        for actual, expected in zip(self.centers(session), [(0, 0), (5, 0), (10, 0)]):
            self.assert_uv(actual, expected)
        center = session.dag.current_sketch()["circles"]["seed"]["center"]
        self.assertTrue(session.sketch_action("drag", {"id": center, "u": 1, "v": 2})["ok"])
        for actual, expected in zip(self.centers(session), [(1, 2), (6, 2), (11, 2)]):
            self.assert_uv(actual, expected)
        result = session.sketch_action("update_pattern", {"id": group, "params": {"count_v": 2, "spacing_v": -4, "dir_v": [0, 2], "suppressed": [1, 5]}})
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(len(self.centers(session)), 4)
        for actual, expected in zip(self.centers(session), [(1, 2), (11, 2), (1, -2), (6, -2)]):
            self.assert_uv(actual, expected)
        self.assertNotIn(f"{group}-1-seed", session.dag.current_sketch()["circles"])
        self.assertTrue(session.sketch_action("constrain", {"kind": "radius", "a": "seed", "value": 2})["ok"])
        for circle in session.dag.current_sketch()["circles"].values():
            self.assertAlmostEqual(circle["r"], 2, places=5)
        print("FX-SKETCH-GEOMETRY rect: centers=[(0,0),(5,0),(10,0)], radii=[1,1,1]")

    def test_circular_fixture_signed_partial_and_association(self):
        session = fixture(center=(10, 0))
        group = self.apply_pattern(session, "pattern_circ", {"entities": ["seed"], "count": 4, "center": [0, 0], "angle_deg": 360})
        for actual, expected in zip(self.centers(session), [(10, 0), (0, 10), (-10, 0), (0, -10)]):
            self.assert_uv(actual, expected)
        center = session.dag.current_sketch()["circles"]["seed"]["center"]
        self.assertTrue(session.sketch_action("drag", {"id": center, "u": 12, "v": 0})["ok"])
        for actual, expected in zip(self.centers(session), [(12, 0), (0, 12), (-12, 0), (0, -12)]):
            self.assert_uv(actual, expected)
        self.assertTrue(session.sketch_action("update_pattern", {"id": group, "params": {"count": 3, "angle_deg": -90}})["ok"])
        for actual, degrees in zip(self.centers(session), [0, -45, -90]):
            self.assert_uv(actual, [12 * math.cos(math.radians(degrees)), 12 * math.sin(math.radians(degrees))])
        print("FX-SKETCH-GEOMETRY circ: centers=[(10,0),(0,10),(-10,0),(0,-10)], radii=[1,1,1,1]")

    def test_profiles_edit_reopen_undo_redo_and_generated_targeting(self):
        session = fixture()
        group = self.apply_pattern(session, "pattern_rect", {"entities": ["seed"], "count_u": 3, "spacing_u": 5})
        session.apply("sketch_extrude", {"distance": 4})
        ids = list(session.dag.bodies)
        self.assertEqual(len(ids), 3)
        self.assertAlmostEqual(sum(body.volume() for body in session.dag.bodies.values()), 12 * math.pi, places=5)
        self.assertTrue(session.sketch_action("update_pattern", {"id": group, "params": {"spacing_u": 7}})["ok"])
        self.assertEqual(list(session.dag.bodies), ids)
        self.assertAlmostEqual(body_center(session.dag.bodies[ids[-1]])[0], 14, places=5)
        reopened = viewer.Session()
        with tempfile.TemporaryDirectory() as directory:
            session.document_backup_path = Path(directory) / "roundtrip.json"
            reopened.load_document(json.loads(session.save_document_to_backup()))
        self.assertEqual(list(reopened.dag.bodies), ids)
        reopened.undo()
        self.assertAlmostEqual(body_center(reopened.dag.bodies[ids[-1]])[0], 10, places=5)
        reopened.redo()
        self.assertAlmostEqual(body_center(reopened.dag.bodies[ids[-1]])[0], 14, places=5)
        self.assertTrue(reopened.sketch_action("update_pattern", {"id": group, "params": {"suppressed": [1]}})["ok"])
        self.assertEqual(list(reopened.dag.bodies), [ids[0], ids[2]])
        reopened.undo()
        reopened.select_body(ids[-1])
        reopened.apply("translate", {"offset": [0, 0, 3]})
        self.assertAlmostEqual(body_center(reopened.dag.bodies[ids[-1]])[2], 5, places=5)
        self.assertAlmostEqual(body_center(reopened.dag.bodies[ids[0]])[2], 2, places=5)
        print("patterned circular profiles: 3 separate native bodies, volume=12*pi; edit/reopen/undo/redo stable IDs")

    def test_mirror_and_circular_persistence_and_empty_selection(self):
        for action, session, params in [
            ("mirror", fixture("line"), {"entities": ["seed"], "axis_start": [0, 0], "axis_end": [0, 1]}),
            ("pattern_circ", fixture(center=(10, 0)), {"entities": ["seed"], "count": 4}),
        ]:
            self.apply_pattern(session, action, params)
            expected = session.dag.current_sketch()
            reopened = viewer.Session()
            reopened.load_document(session.save_document())
            self.assertEqual(reopened.dag.current_sketch(), expected)
            reopened.undo()
            self.assertFalse(reopened.dag.current_sketch().get("patterns"))
            reopened.redo()
            self.assertEqual(reopened.dag.current_sketch(), expected)
            before = reopened.save_document()
            with self.assertRaises(sketch.SolverError):
                reopened.sketch_action(action, {"params": {"entities": []}})
            self.assertEqual(reopened.save_document(), before)

    def test_rejections_preserve_document_native_bytes_selection_and_saved_backup(self):
        session = fixture()
        group = self.apply_pattern(session, "pattern_rect", {"entities": ["seed"], "count_u": 3, "spacing_u": 5})
        session.apply("sketch_extrude", {"distance": 4})
        session.select("face", 0, session.dag.active_body_id)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session.document_backup_path = root / "saved.json"
            session.save_document_to_backup()
            saved_hash = hashlib.sha256(session.document_backup_path.read_bytes()).hexdigest()
            before = copy.deepcopy(session.save_document())
            selection = copy.deepcopy(session.dag.selection)
            hashes = {key: native_hash(body, root / f"saved-{key}.brep") for key, body in session.dag.bodies.items()}
            invalid = [("mirror", {"params": {"entities": ["seed"], "axis_start": [0, 0], "axis_end": [0, 0]}}),
                       ("pattern_rect", {"params": {"entities": ["seed"], "count_u": 0}}),
                       ("pattern_rect", {"params": {"entities": ["seed"], "count_u": 1.5}}),
                       ("pattern_circ", {"params": {"entities": ["seed"], "center": [0, 0]}}),
                       ("update_pattern", {"id": group, "params": {"spacing_u": float("nan")}}),
                       ("update_pattern", {"id": group, "params": {"spacing_u": float("inf")}}),
                       ("update_pattern", {"id": group, "params": {"dir_u": [0, 0]}}),
                       ("update_pattern", {"id": group, "params": {"suppressed": [0]}}),
                       ("update_pattern", {"id": group, "params": {"entities": []}})]
            for action, params in invalid:
                with self.assertRaises((sketch.SolverError, viewer.HistoryReplayError)):
                    session.sketch_action(action, params)
                self.assertEqual(session.save_document(), before)
                self.assertEqual(session.dag.selection, selection)
                self.assertEqual(hashlib.sha256(session.document_backup_path.read_bytes()).hexdigest(), saved_hash)
                for key, body in session.dag.bodies.items():
                    self.assertEqual(native_hash(body, root / "current.brep"), hashes[key])
                    self.assertEqual(hashlib.sha256((root / f"saved-{key}.brep").read_bytes()).hexdigest(), hashes[key])
            print(f"sketch pattern transactional native SHA-256 unchanged: {hashes}")

    def test_internal_transform_validation_and_no_active_sketch(self):
        session = viewer.Session()
        before = session.save_document()
        with self.assertRaises(ValueError):
            session.sketch_action("mirror", {"params": {"entities": ["missing"]}})
        self.assertEqual(session.save_document(), before)
        with self.assertRaises(session.dag.safe.KernelAssertError):
            session.dag.safe.extrude_circle_profiles([])
        system = sketch.ConstraintSystem()
        system.add_point("a", 0, 0)
        system.add_point("b", 1, 0)
        with self.assertRaises(sketch.SolverError):
            system.add_constraint("pattern_transform", a="a", b="b", matrix=[[1, 0], [0, 1]], offset=[float("inf"), 0])


if __name__ == "__main__":
    unittest.main()
