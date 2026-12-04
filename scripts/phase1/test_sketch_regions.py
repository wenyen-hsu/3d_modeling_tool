from __future__ import annotations

import copy
import hashlib
import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viewer
from viewer import HistoryReplayError, Session
from test_construction_pattern import native_hash

sketch = viewer._hist._sketch


def polygon(sk, points, prefix):
    ids = [sketch.add_point(sk, *point, f"{prefix}p{i}") for i, point in enumerate(points)]
    return [sketch.add_line(sk, ids[i], ids[(i+1) % len(ids)], f"{prefix}l{i}") for i in range(len(ids))]


def square(sk, x, y, side, prefix):
    return polygon(sk, [(x, y), (x+side, y), (x+side, y+side), (x, y+side)], prefix)


def session_for(sk):
    session = Session()
    session.apply("sketch", sk)
    return session


class SketchRegionTests(unittest.TestCase):
    def volume(self, session):
        return sum(body.volume() for body in session.dag.bodies.values())

    def regions(self, session):
        payload = session.payload()["sketch"]
        self.assertIsNone(payload["region_error"])
        return payload["regions"]

    def test_patterned_squares_are_three_exact_regions_and_bodies(self):
        sk = sketch.empty_sketch()
        entities = square(sk, 0, 0, 4, "a")
        sketch.entity_pattern(sk, "rect", {"entities": entities, "count_u": 3, "spacing_u": 6})
        for mode, count in (("separate", 3), ("fused", 1)):
            session = session_for(sk)
            regions = self.regions(session)
            self.assertEqual(len(regions), 3)
            for region in regions:
                self.assertAlmostEqual(region["area"], 16, places=7)
            session.apply("sketch_extrude", {"distance": 2, "result_mode": mode})
            self.assertEqual(len(session.dag.bodies), count)
            self.assertAlmostEqual(self.volume(session), 96, places=6)
        print("patterned 4x4 squares: regions=3, extrude 2 -> 3 bodies / 96 mm3; fused -> 1 body / 96 mm3")

    def test_nested_circle_is_exact_hole_with_optional_inner_region(self):
        sk = sketch.empty_sketch()
        square(sk, 0, 0, 10, "a")
        sketch.add_circle(sk, [5, 5], 2, "hole")
        session = session_for(sk)
        regions = self.regions(session)
        self.assertEqual(len(regions), 2)
        defaults = [row for row in regions if row["default_selected"]]
        self.assertEqual(len(defaults), 1)
        self.assertAlmostEqual(defaults[0]["area"], 100-4*math.pi, places=7)
        session.apply("sketch_extrude", {"distance": 1})
        self.assertAlmostEqual(self.volume(session), 100-4*math.pi, places=7)
        node = session.dag.order[-1]
        session.edit(node, {"region_ids": [row["id"] for row in regions], "result_mode": "fused"})
        self.assertAlmostEqual(self.volume(session), 100, places=7)
        print("square with r=2 hole: default area and unit extrusion volume = 100-4*pi")

    def test_overlapping_squares_split_into_three_selectable_fifty_area_regions(self):
        sk = sketch.empty_sketch()
        square(sk, 0, 0, 10, "a")
        square(sk, 5, 0, 10, "b")
        session = session_for(sk)
        regions = self.regions(session)
        self.assertEqual(len(regions), 3)
        self.assertTrue(all(abs(row["area"]-50) < 1e-7 for row in regions))
        for region in regions:
            session.apply("sketch_extrude", {"distance": 1, "region_ids": [region["id"]]})
            self.assertEqual(len(session.dag.bodies), 1)
            self.assertAlmostEqual(self.volume(session), 50, places=7)
        session.apply("sketch_extrude", {"distance": 1, "region_ids": [row["id"] for row in regions]})
        self.assertEqual(len(session.dag.bodies), 3)
        self.assertAlmostEqual(self.volume(session), 150, places=7)
        print("overlapping 10x10 squares at x=0/5: selectable areas=[50,50,50]")
        circles = sketch.empty_sketch()
        cid = sketch.add_circle(circles, [0, 0], 1)
        group = sketch.entity_pattern(circles, "rect", {"entities": [cid], "count_u": 2, "spacing_u": 1})["id"]
        session = session_for(circles)
        regions = self.regions(session)
        self.assertEqual(len(regions), 3)
        self.assertAlmostEqual(sum(row["area"] for row in regions), 4*math.pi/3+math.sqrt(3)/2, places=7)
        lens = min(regions, key=lambda row: abs(row["centroid_uv"][0]-0.5))["id"]
        session.apply("sketch_extrude", {"distance": 1, "region_ids": [lens]})
        session.sketch_action("update_pattern", {"id": group, "params": {"spacing_u": 1.2}})
        self.assertIn(lens, [row["id"] for row in self.regions(session)])
        self.assertAlmostEqual(self.volume(session), 2*math.acos(0.6)-0.96, places=7)

    def test_mirrored_triangle_and_analytic_arc_profiles(self):
        sk = sketch.empty_sketch()
        entities = polygon(sk, [(2, 1), (6, 1), (4, 4)], "triangle")
        sketch.entity_pattern(sk, "mirror", {"entities": entities, "axis_start": [0, 0], "axis_end": [0, 1]})
        session = session_for(sk)
        self.assertEqual(len(self.regions(session)), 2)
        session.apply("sketch_extrude", {"distance": 2})
        self.assertEqual(len(session.dag.bodies), 2)
        self.assertAlmostEqual(self.volume(session), 24, places=7)
        arc = sketch.empty_sketch()
        points = [sketch.add_point(arc, *uv) for uv in ((0, 0), (1, 1), (2, 0))]
        aid = sketch.add_arc(arc, points)
        chord = sketch.add_line(arc, points[-1], points[0])
        sketch.entity_pattern(arc, "mirror", {"entities": [aid, chord], "axis_start": [-1, 0], "axis_end": [-1, 1]})
        session = session_for(arc)
        regions = self.regions(session)
        self.assertEqual(len(regions), 2)
        self.assertTrue(all(abs(row["area"]-math.pi/2) < 1e-7 for row in regions))
        self.assertTrue(all(row["samples3"] for row in session.payload()["sketch"]["arcs"].values()))
        session.apply("sketch_extrude", {"distance": 2})
        self.assertAlmostEqual(self.volume(session), 2*math.pi, places=6)

    def test_closed_and_line_connected_splines_use_exact_cubic_geometry(self):
        sk = sketch.empty_sketch()
        sketch.add_spline(sk, [[0, 0], [2, 0], [2, 2], [0, 2]], closed=True)
        session = session_for(sk)
        self.assertAlmostEqual(self.regions(session)[0]["area"], 82/15, places=7)
        with patch.dict(sys.modules, {"OCP.BRepAdaptor": None}):
            self.assertEqual(session.dag.safe.sketch_arc_polylines({}, None), {})
        session.apply("sketch_extrude", {"distance": 3})
        self.assertAlmostEqual(self.volume(session), 82/5, places=6)
        sk = sketch.empty_sketch()
        ids = [sketch.add_point(sk, *uv) for uv in ((0, 0), (1, 0), (2, 0), (2, 2), (0, 2))]
        sketch.add_spline(sk, ids[:3], closed=False)
        for a, b in ((2, 3), (3, 4), (4, 0)):
            sketch.add_line(sk, ids[a], ids[b])
        session = session_for(sk)
        self.assertAlmostEqual(self.regions(session)[0]["area"], 4, places=7)

    def test_revolve_selected_regions_and_nested_hole(self):
        sk = sketch.empty_sketch()
        sk["plane_ref"] = "world-xz"
        square(sk, 2, 0, 1, "a")
        square(sk, 5, 0, 1, "b")
        session = session_for(sk)
        regions = self.regions(session)
        session.apply("sketch_revolve", {"region_ids": [row["id"] for row in regions]})
        self.assertEqual(len(session.dag.bodies), 2)
        self.assertAlmostEqual(self.volume(session), 16*math.pi, places=6)
        node = session.dag.order[-1]
        session.edit(node, {"region_ids": [regions[1]["id"]], "angle_deg": 180})
        self.assertAlmostEqual(self.volume(session), 11*math.pi/2, places=6)
        sk = sketch.empty_sketch()
        sk["plane_ref"] = "world-xz"
        square(sk, 10, 0, 10, "a")
        sketch.add_circle(sk, [15, 5], 2, "hole")
        session = session_for(sk)
        session.apply("sketch_revolve")
        self.assertAlmostEqual(self.volume(session), 3000*math.pi-120*math.pi**2, places=5)

    def test_selection_fingerprints_edit_reopen_undo_redo(self):
        sk = sketch.empty_sketch()
        square(sk, 0, 0, 4, "a")
        square(sk, 6, 0, 4, "b")
        session = session_for(sk)
        source = session.dag.order[-1]
        regions = self.regions(session)
        selected = regions[1]["id"]
        session.apply("sketch_extrude", {"distance": 2, "region_ids": [selected]})
        feature = session.dag.order[-1]
        points = copy.deepcopy(sk["points"])
        points["bp1"][0] = points["bp2"][0] = 11
        session.edit(source, {"points": points})
        self.assertEqual(self.regions(session)[1]["id"], selected)
        self.assertEqual(session.dag.nodes[feature].params["region_ids"], [selected])
        self.assertAlmostEqual(self.volume(session), 40, places=6)
        session.undo()
        self.assertAlmostEqual(self.volume(session), 32, places=6)
        session.redo()
        reopened = Session()
        reopened.load_document(session.save_document())
        self.assertEqual(reopened.dag.nodes[feature].params["region_ids"], [selected])
        self.assertAlmostEqual(self.volume(reopened), 40, places=6)

    def test_invalid_open_zero_area_and_stale_selection_preserve_native_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = Session(document_backup_path=root / "document.json")
            sk = sketch.empty_sketch()
            square(sk, 0, 0, 4, "a")
            session.apply("sketch", sk)
            source = session.dag.order[-1]
            session.apply("sketch_extrude", {"distance": 2})
            feature = session.dag.order[-1]
            session.select("face", 0)
            session.save_document_to_backup()
            before = session.save_document()
            selection = copy.deepcopy(session.dag.selection)
            digest = native_hash(session.dag.body, root / "saved.brep")
            backup = session.document_backup_path.read_bytes()
            for ids in ([], ["region-zero-area"], ["bad", "bad"]):
                with self.assertRaises(HistoryReplayError):
                    session.edit(feature, {"region_ids": ids})
            open_lines = copy.deepcopy(sk["lines"])
            open_lines.pop("al0")
            with self.assertRaises(HistoryReplayError):
                session.edit(source, {"lines": open_lines})
            for extra in (((1, 1), (2, 1)), ((4, 2), (6, 2))):
                candidate = copy.deepcopy(sk)
                sketch.add_line(candidate, *extra)
                with self.assertRaises(HistoryReplayError):
                    session.edit(source, candidate)
            flat = sketch.empty_sketch()
            polygon(flat, [(0, 0), (1, 0), (2, 0)], "flat")
            with self.assertRaises(HistoryReplayError):
                session.edit(source, flat)
            self.assertEqual(session.save_document(), before)
            self.assertEqual(session.dag.selection, selection)
            self.assertEqual(native_hash(session.dag.body, root / "current.brep"), digest)
            self.assertEqual(session.document_backup_path.read_bytes(), backup)
            self.assertEqual(hashlib.sha256((root / "saved.brep").read_bytes()).hexdigest(), digest)
            print(f"invalid sketch region/open contour: saved native SHA-256 unchanged {digest}")


if __name__ == "__main__":
    unittest.main()
