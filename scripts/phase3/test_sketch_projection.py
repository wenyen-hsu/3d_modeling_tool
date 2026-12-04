from __future__ import annotations

import copy
import json
import math
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase1"))
import viewer


class ProjectionTests(unittest.TestCase):
    def fresh(self, op="cylinder", args=None, plane=None):
        session = viewer.Session()
        session.apply(op, args or {"radius": 3, "height": 20})
        body_id = session.dag.active_body_id
        self.sketch(session, plane)
        return session, body_id

    def sketch(self, session, plane=None):
        sk = viewer._hist._sketch.empty_sketch(plane or session.dag.safe.offset_work_plane(session.dag.safe.work_plane("xy"), 5))
        sk["points"]["seed"] = [20, 20]
        result = session.apply("sketch", sk)
        self.assertTrue(result["ok"], result.get("error"))

    def call(self, session, mode, **args):
        if mode == "project" and (args.get("edge_ids") or any(s["kind"] == "edge" for s in args.get("sources", ()))):
            args.setdefault("topology_revision", session.dag.topology_revision)
        result = session.sketch_action(mode, {"action": mode, **args})
        self.assertTrue(result["ok"], result.get("error"))
        return result["sketch"]

    def circle_edge(self, session):
        return next(e["id"] for e in session.dag.mesh["edge_frames"] if e["npoints"] > 2)

    def test_parallel_circle_projection_exact_and_extrudable(self):
        session, bid = self.fresh()
        sk = self.call(session, "project", sources=[{"kind": "edge", "body_id": bid, "id": self.circle_edge(session)}])
        self.assertEqual(len(sk["circles"]), 1)
        self.assertAlmostEqual(next(iter(sk["circles"].values()))["r"], 3, places=12)
        self.assertFalse(sk["splines"])
        for p in sk["circles3"]:
            self.assertEqual(p["center"][2], 5)
        result = session.apply("sketch_extrude", {"distance": 2})
        self.assertTrue(result["ok"], result.get("error"))
        self.assertAlmostEqual(session.dag.body.volume(), 18*math.pi, places=8)

    def test_inclined_circle_projects_to_analytic_ellipse(self):
        plane = {"origin": [0, 0, 0], "normal": [0, .6, .8], "xdir": [1, 0, 0]}
        session, bid = self.fresh(plane=plane)
        sk = self.call(session, "project", sources=[{"kind": "edge", "body_id": bid, "id": self.circle_edge(session)}])
        self.assertEqual(len(sk["ellipses"]), 1)
        ellipse = next(iter(sk["ellipses"].values()))
        a = math.dist(sk["points"][ellipse["center"]], sk["points"][ellipse["major"]])
        self.assertAlmostEqual(a, 3, places=12)
        self.assertAlmostEqual(a*ellipse["minor_ratio"], 2.4, places=12)
        self.assertFalse(sk["splines"])

    def test_face_projection_closed_boundary(self):
        session, bid = self.fresh("box", {"length": 8, "width": 6, "height": 4})
        face = next(f["id"] for f in session.dag.mesh["face_frames"] if f["normal"][2] > .9)
        sk = self.call(session, "project", sources=[{"kind": "face", "body_id": bid, "id": face}])
        self.assertEqual(len(sk["lines"]), 4)
        self.assertEqual(sorted(round(math.dist(sk["points"][a], sk["points"][b]), 8) for a, b in sk["lines"].values()), [6, 6, 8, 8])
        self.assertTrue(session.apply("sketch_extrude", {"distance": 2})["ok"])
        self.assertAlmostEqual(session.dag.body.volume(), 96, places=8)

    def test_box_section_is_exact_rectangle(self):
        session, bid = self.fresh("box", {"length": 8, "width": 6, "height": 12})
        sk = self.call(session, "intersect", sources=[{"kind": "body", "body_id": bid}])
        self.assertEqual(len(sk["lines"]), 4)
        self.assertEqual(sorted(round(math.dist(sk["points"][a], sk["points"][b]), 8) for a, b in sk["lines"].values()), [6, 6, 8, 8])
        self.assertTrue(session.apply("sketch_extrude", {"distance": 3})["ok"])
        self.assertAlmostEqual(session.dag.body.volume(), 144, places=8)

    def test_cylinder_inclined_section_is_exact_ellipse(self):
        plane = {"origin": [0, 0, 10], "normal": [0, .6, .8], "xdir": [1, 0, 0]}
        session, bid = self.fresh(plane=plane)
        sk = self.call(session, "intersect", sources=[{"kind": "body", "body_id": bid}])
        self.assertEqual(len(sk["ellipses"]), 1)
        row = next(iter(sk["ellipses"].values()))
        a = math.dist(sk["points"][row["center"]], sk["points"][row["major"]])
        self.assertAlmostEqual(a, 3/.8, places=10)
        self.assertAlmostEqual(a*row["minor_ratio"], 3, places=10)
        self.assertTrue(session.apply("sketch_extrude", {"distance": 2})["ok"])
        self.assertAlmostEqual(session.dag.body.volume(), 2*math.pi*3*3/.8, places=8)

    def test_face_section(self):
        session, bid = self.fresh()
        face = next(f["id"] for f in session.dag.mesh["face_frames"] if abs(f["normal"][2]) < .1)
        sk = self.call(session, "intersect", sources=[{"kind": "face", "body_id": bid, "id": face}])
        self.assertEqual(len(sk["circles"]), 1)
        self.assertAlmostEqual(next(iter(sk["circles"].values()))["r"], 3, places=12)

    def test_associativity_unlink_undo_and_roundtrip(self):
        for mode in ("project", "intersect"):
            with self.subTest(mode=mode):
                session, bid = self.fresh()
                sk = self.call(session, mode, sources=[{"kind": "body", "body_id": bid}])
                cid = next(iter(sk["circles"]))
                projection = next(iter(sk["projected"]))
                self.assertTrue(session.edit(bid, {"radius": 4})["ok"])
                self.assertAlmostEqual(session.payload()["sketch"]["circles"][cid]["r"], 4, places=10)
                self.assertTrue(session.undo()["ok"])
                self.assertAlmostEqual(session.payload()["sketch"]["circles"][cid]["r"], 3, places=10)
                self.assertTrue(session.redo()["ok"])
                loaded = viewer.Session()
                self.assertTrue(loaded.load_document(session.save_document())["ok"])
                self.assertEqual(loaded.payload()["sketch"], json.loads(json.dumps(session.payload()["sketch"])))
                self.call(session, "project", unlink=[projection])
                self.assertTrue(session.edit(bid, {"radius": 5})["ok"])
                self.assertAlmostEqual(session.payload()["sketch"]["circles"][cid]["r"], 4, places=10)
                self.assertFalse(session.payload()["sketch"]["projected"][projection]["linked"])

    def test_associative_downstream_extrusion(self):
        for mode in ("project", "intersect"):
            session, bid = self.fresh()
            self.call(session, mode, sources=[{"kind": "edge", "id": self.circle_edge(session), "body_id": bid}] if mode == "project" else [{"kind": "body", "body_id": bid}])
            self.assertTrue(session.apply("sketch_extrude", {"distance": 2})["ok"])
            self.assertTrue(session.edit(bid, {"radius": 4})["ok"])
            self.assertAlmostEqual(session.dag.body.volume(), 32*math.pi, places=8)
            loaded = viewer.Session()
            self.assertTrue(loaded.load_document(session.save_document())["ok"])
            self.assertAlmostEqual(loaded.dag.body.volume(), 32*math.pi, places=8)

    def test_other_sketch_curve_and_rational_spline_projection(self):
        session = viewer.Session()
        self.sketch(session)
        sk = self.call(session, "conic", start=[-2, 0], end=[2, 0], apex=[0, 4], rho=.75)
        source = sk["node_id"]
        conic = next(iter(sk["conics"]))
        expected = np.array(sk["conics"][conic]["samples_uv"])
        self.sketch(session, session.dag.safe.offset_work_plane(session.dag.safe.work_plane("xy"), 8))
        sk = self.call(session, "project", sources=[{"kind": "sketch", "sketch_id": source, "id": conic}])
        row = next(iter(sk["splines"].values()))
        self.assertTrue(row["weights"])
        np.testing.assert_allclose(np.array(row["samples_uv"])[64], expected[128], atol=1e-10)
        self.assertTrue(session.edit(source, {"conics": {conic: {**session.dag.nodes[source].params["conics"][conic], "rho": .6}}})["ok"])
        row = next(iter(session.payload()["sketch"]["splines"].values()))
        np.testing.assert_allclose(row["samples_uv"][64], [0, 2.4], atol=1e-10)

    def test_vertices_and_construction_references(self):
        session, bid = self.fresh("box", {"length": 8, "width": 6, "height": 12})
        sk = self.call(session, "project", sources=[{"kind": "vertex", "body_id": bid, "id": 0}, {"kind": "axis", "id": "x"}, {"kind": "point", "id": "origin"}])
        self.assertTrue(sk["construction"])
        self.assertEqual(len(sk["lines"]), 1)
        self.assertEqual(len(next(iter(sk["projected"].values()))["entities"]), 3)
        for point in sk["points3"].values():
            self.assertAlmostEqual(point[2], 5, places=12)

    def test_inclined_arc_projection_preserves_endpoints_and_orientation(self):
        session = viewer.Session()
        self.sketch(session)
        source = self.call(session, "arc_center_point", center=[0, 0], start=[3, 0], end_angle_point=[0, 3])
        sid, aid = source["node_id"], next(iter(source["arcs"]))
        normal = np.array([.4, .5, math.sqrt(.59)])
        xdir = np.array([-.5, .4, 0])/math.hypot(.4, .5)
        ydir = np.cross(normal, xdir)
        plane = {"origin": [0, 0, 5], "normal": normal.tolist(), "xdir": xdir.tolist()}
        self.sketch(session, plane)
        sk = self.call(session, "project", sources=[{"kind": "sketch", "sketch_id": sid, "id": aid}])
        row = next(iter(sk["ellipses"].values()))
        for key, xyz in [("start", [3, 0, 0]), ("end", [0, 3, 0])]:
            np.testing.assert_allclose(sk["points"][row[key]], [np.dot(xyz, xdir), np.dot(xyz, ydir)], atol=1e-10)
        middle = np.array([3/math.sqrt(2), 3/math.sqrt(2), 0])
        expected = np.array([np.dot(middle, xdir), np.dot(middle, ydir)])
        self.assertLess(min(np.linalg.norm(expected-p) for p in row["samples_uv"]), .03)

    def test_initially_unlinked_projection_is_a_persistent_snapshot(self):
        session, bid = self.fresh()
        sk = self.call(session, "project", sources=[{"kind": "body", "body_id": bid}], linked=False)
        self.assertFalse(sk["constraints"])
        self.assertTrue(session.edit(bid, {"radius": 7})["ok"])
        self.assertAlmostEqual(next(iter(session.payload()["sketch"]["circles"].values()))["r"], 3, places=12)
        self.assertTrue(session.apply("sketch_extrude", {"distance": 2})["ok"])
        self.assertAlmostEqual(session.dag.body.volume(), 18*math.pi, places=8)

    def test_legacy_project_action_keeps_per_edge_metadata(self):
        session, bid = self.fresh()
        sk = self.call(session, "project", edge_ids=[0, 1], body_id=bid)
        rows = list(sk["projected"].values())
        self.assertEqual([row["edge_id"] for row in rows], [0, 1])
        self.assertTrue(all(row["source"] == "body-edge" and "lines" in row for row in rows))
        self.assertEqual(len(sk["circles"]), 1)
        self.assertAlmostEqual(next(iter(sk["circles"].values()))["r"], 3, places=12)

    def test_linked_curves_follow_an_edited_construction_plane(self):
        for mode in ("project", "intersect"):
            session = viewer.Session()
            session.apply("cylinder", {"radius": 3, "height": 20})
            bid = session.dag.active_body_id
            session.apply("plane_points", {"a": [0, 0, 10], "b": [1, 0, 10], "c": [0, 1, 10], "name": "projection-plane"})
            plane_id = session.dag.order[-1]
            session.apply("sketch", {"points": {"seed": [20, 20]}, "lines": {}, "circles": {}, "constraints": []})
            refs = [{"kind": "edge", "id": self.circle_edge(session), "body_id": bid}] if mode == "project" else [{"kind": "body", "body_id": bid}]
            self.call(session, mode, sources=refs)
            self.assertTrue(session.edit(plane_id, {"c": [0, 1, 11]})["ok"])
            sk = session.payload()["sketch"]
            self.assertAlmostEqual(abs(sk["plane"]["normal"][1]), 1/math.sqrt(2), places=12)
            row = next(iter(sk["ellipses"].values()))
            a = math.dist(sk["points"][row["center"]], sk["points"][row["major"]])
            expected_area = 9*math.pi*(1/math.sqrt(2) if mode == "project" else math.sqrt(2))
            self.assertAlmostEqual(math.pi*a*a*row["minor_ratio"], expected_area, places=10)
            self.assertTrue(session.apply("sketch_extrude", {"distance": 2})["ok"])
            self.assertAlmostEqual(session.dag.body.volume(), expected_area*2, places=8)

    def test_errors_are_transactional(self):
        session, bid = self.fresh()
        before = copy.deepcopy(session.dag.to_list())
        for mode, args in [("project", {"sources": []}), ("project", {"sources": [{"kind": "edge", "id": True}]}),
                           ("project", {"sources": [{"kind": "edge", "id": 9999}]}),
                           ("project", {"sources": [{"kind": "body", "body_id": "future"}]}),
                           ("intersect", {"sources": [{"kind": "edge", "id": 0}]}),
                           ("project", {"unlink": ["missing"]}), ("project", {"linked": "yes"}),
                           ("intersect", {"sources": [{"kind": "body", "body_id": bid, "extra": 1}]})]:
            result = session.sketch_action(mode, args)
            self.assertFalse(result["ok"], args)
            self.assertTrue(result["error"])
            self.assertEqual(session.dag.to_list(), before)
        self.sketch(session, session.dag.safe.offset_work_plane(session.dag.safe.work_plane("xy"), 99))
        before = session.dag.to_list()
        self.assertFalse(session.sketch_action("intersect", {})["ok"])
        self.assertEqual(session.dag.to_list(), before)


if __name__ == "__main__":
    unittest.main()
