from __future__ import annotations

import copy
import hashlib
import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from viewer import Session, HistoryReplayError
from OCP.BRepTools import BRepTools


def extrusion(session, origin, size=(6, 6), distance=5, operation="join"):
    session.apply("extrude", {"operation": operation, "origin": origin, "size_xy": list(size),
        "direction": [0, 0, 1 if operation == "join" else -1], "distance": distance})
    return session.dag.order[-1]


def bosses(missing=False):
    session = Session()
    session.apply("box", {"length": 40, "width": 40, "height": 5})
    for x, y in ((10, 10), (30, 10), (10, 30), (30, 30)):
        if missing and x == y == 30:
            continue
        extrusion(session, [x, y, 5])
    return session


def rectangular(seed, **overrides):
    return {"seed_feature_id": seed, "layout": "rectangular", "count_u": 2, "count_v": 2,
        "spacing_u": 20, "spacing_v": 20, "dir_u": [1, 0, 0], "dir_v": [0, 1, 0], **overrides}


def boss_edge_query(session):
    frame = next(frame for frame in session.dag.mesh["edge_frames"]
        if all(abs(frame[point][axis] - 7) < 1e-7 for point in ("start", "end") for axis in (0, 1))
        and abs(frame["start"][2] - frame["end"][2]) > 4)
    return {"kind": "edge", "near": frame["mid"], "edge_ref": frame["path_ref"]}


class GeneralFeaturePatternTests(unittest.TestCase):
    def test_circular_blind_pockets_and_roundtrip(self):
        for compute in ("adjust", "identical"):
            session = Session()
            session.apply("box", {"length": 40, "width": 40, "height": 10})
            body_id = session.dag.active_body_id
            seed = extrusion(session, [10, 10, 10], (5, 5), 2, "cut")
            session.apply("pattern_feature", {"seed_feature_id": seed, "layout": "circular", "compute": compute,
                "count": 4, "angle_deg": 360, "axis_origin": [20, 20, 0], "axis_dir": [0, 0, 1]})
            self.assertEqual(set(session.dag.bodies), {body_id})
            self.assertAlmostEqual(session.dag.body.volume(), 16000 - 4*50, places=6)
            session.undo()
            self.assertAlmostEqual(session.dag.body.volume(), 15950, places=6)
            session.redo()
            reopened = Session()
            reopened.load_document(session.save_document())
            self.assertAlmostEqual(reopened.dag.body.volume(), 15800, places=6)
            node = reopened.dag.order[-1]
            reopened.edit(node, {"count": 2})
            self.assertAlmostEqual(reopened.dag.body.volume(), 15900, places=6)
            print(f"circular 5x5x2 pockets ({compute}): removed=4*50 mm3")

    def test_rectangular_fillet_and_chamfer_deltas(self):
        for op, parameter in (("fillet", "radius"), ("chamfer", "distance")):
            for compute in ("adjust", "identical"):
                session = bosses()
                before = session.dag.body.volume()
                session.apply(op, {parameter: 1, "query": boss_edge_query(session)})
                single = before - session.dag.body.volume()
                seed = session.dag.order[-1]
                self.assertGreater(single, 0)
                session.apply("pattern_feature", rectangular(seed, compute=compute))
                self.assertAlmostEqual(before-session.dag.body.volume(), 4*single, places=5)
                self.assertEqual(len(session.dag.bodies), 1)
                print(f"rectangular {op} ({compute}): volume change=4*single")

    def test_press_pull_and_join_seed_replay(self):
        for compute in ("adjust", "identical"):
            for distance in (-2, 2):
                session = bosses()
                before = session.dag.body.volume()
                session.apply("press_pull", {"distance": distance, "query": {"kind": "face", "near": [10, 10, 10], "normal": [0, 0, 1]}})
                seed = session.dag.order[-1]
                single = session.dag.body.volume() - before
                session.apply("pattern_feature", rectangular(seed, compute=compute))
                self.assertAlmostEqual(session.dag.body.volume()-before, 4*single, places=5)
            session = Session()
            session.apply("box", {"length": 40, "width": 40, "height": 5})
            before = session.dag.body.volume()
            seed = extrusion(session, [10, 10, 5])
            session.apply("pattern_feature", rectangular(seed, compute=compute))
            self.assertAlmostEqual(session.dag.body.volume()-before, 4*6*6*5, places=6)

    def test_circular_fillet_resolves_closed_edges_without_parameter_phase(self):
        from OCP.BRepAdaptor import BRepAdaptor_Curve
        from OCP.GeomAbs import GeomAbs_Circle

        for compute in ("adjust", "identical"):
            session = Session()
            session.apply("box", {"length": 40, "width": 40, "height": 5})
            plate = session.dag.active_body_id
            for x, y in ((10, 10), (30, 10), (30, 30), (10, 30)):
                session.apply("cylinder", {"origin": [x, y, 5], "radius": 3, "height": 5, "new_body": True})
                tool = session.dag.active_body_id
                session.apply("combine", {"operation": "union", "target_body_id": plate, "tool_body_ids": [tool], "keep_tools": False})
            before = session.dag.body.volume()
            safe = session.dag.safe
            _, edges = safe._unique_edge_polylines(session.dag.body.raw, 0.2)
            edge = next(edge for edge in edges if BRepAdaptor_Curve(edge).GetType() == GeomAbs_Circle
                and all(abs(a-b) < 1e-7 for a, b in zip(BRepAdaptor_Curve(edge).Circle().Location().Coord(), (10, 10, 10))))
            session.apply("fillet", {"radius": 1, "query": {"kind": "edge", "near": [10, 10, 10], "edge_ref": safe.edge_path_reference(edge)}})
            single = before-session.dag.body.volume()
            seed = session.dag.order[-1]
            session.apply("pattern_feature", {"seed_feature_id": seed, "compute": compute, "layout": "circular",
                "count": 4, "angle_deg": 360, "axis_origin": [20, 20, 0], "axis_dir": [0, 0, 1]})
            self.assertGreater(single, 0)
            self.assertAlmostEqual(before-session.dag.body.volume(), 4*single, places=5)

    def test_blind_through_and_linked_path_holes(self):
        for extent, depth in (("blind", 2), ("through", 10)):
            for compute in ("adjust", "identical"):
                session = Session()
                session.apply("box", {"length": 40, "width": 40, "height": 10})
                session.apply("hole", {"origin": [5, 5, 10], "direction": [0, 0, -1], "diameter": 2, "depth": 2, "extent": extent})
                seed = session.dag.order[-1]
                session.apply("pattern_feature", {"seed_feature_id": seed, "layout": "linear", "count": 3,
                    "spacing": 10, "direction": [1, 0, 0], "compute": compute})
                self.assertAlmostEqual(session.dag.body.volume(), 16000-3*math.pi*depth, places=5)
        sloped = Session()
        sloped.apply("box", {"origin": [-5, -5, 0], "length": 50, "width": 10, "height": 20})
        sloped.apply("planar_cut", {"point": [0, 0, 10], "normal": [-0.1, 0, 1]})
        before = sloped.dag.body.volume()
        sloped.apply("hole", {"origin": [0, 0, 20], "direction": [0, 0, -1], "diameter": 2, "extent": "through"})
        self.assertAlmostEqual(before-sloped.dag.body.volume(), 10*math.pi, places=6)
        session = Session()
        session.apply("box", {"length": 40, "width": 40, "height": 10})
        session.apply("hole", {"origin": [5, 5, 10], "direction": [0, 0, -1], "diameter": 2, "depth": 2, "extent": "blind"})
        seed = session.dag.order[-1]
        import viewer
        sk = viewer._hist._sketch.empty_sketch()
        viewer._hist._sketch.add_line(sk, [0, 0], [20, 0], "path")
        session.apply("sketch", sk)
        sketch_id = session.dag.order[-1]
        session.apply("pattern_feature", {"seed_feature_id": seed, "layout": "path", "count": 3,
            "path_source": "sketch", "path_sketch_id": sketch_id, "path_curve_ref": "path"})
        self.assertAlmostEqual(session.dag.body.volume(), 16000-6*math.pi, places=5)

    def test_unresolved_edge_instance_is_transactional(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = bosses(missing=True)
            session.document_backup_path = root / "backup.json"
            session.apply("fillet", {"radius": 1, "query": boss_edge_query(session)})
            seed = session.dag.order[-1]
            session.apply("pattern_feature", rectangular(seed, count_v=1))
            pattern = session.dag.order[-1]
            session.select("face", 0)
            session.save_document_to_backup()
            document = copy.deepcopy(session.save_document())
            backup = session.document_backup_path.read_bytes()
            native = root / "before.brep"
            BRepTools.Write_s(session.dag.body.raw, str(native))
            checksum = hashlib.sha256(native.read_bytes()).hexdigest()
            for compute in ("adjust", "identical"):
                with self.assertRaisesRegex(HistoryReplayError, "instance 3.*fingerprint"):
                    session.edit(pattern, {"count_v": 2, "compute": compute})
                self.assertEqual(session.save_document(), document)
                self.assertEqual(session.document_backup_path.read_bytes(), backup)
                current = root / "after.brep"
                BRepTools.Write_s(session.dag.body.raw, str(current))
                self.assertEqual(hashlib.sha256(current.read_bytes()).hexdigest(), checksum)
            print(f"unresolved feature edge: native SHA-256 unchanged {checksum}")

    def test_empty_invalid_layouts_and_seed_contract(self):
        empty = Session()
        empty.dag.reset()
        with self.assertRaises(HistoryReplayError):
            empty.apply("pattern_feature", {"seed_feature_id": "missing"})
        session = Session()
        session.apply("box", {"length": 40, "width": 40, "height": 10})
        body_id = session.dag.active_body_id
        seed = extrusion(session, [10, 10, 10], (5, 5), 2, "cut")
        before = session.save_document()
        for invalid in (
            {"seed_feature_id": body_id}, {"seed_feature_id": "missing"}, {"compute": "optimized"}, {"compute": "unknown"},
            {"layout": "unknown"}, {"count": 0}, {"count": 1.5}, {"spacing": float("inf")},
            {"layout": "circular", "axis_dir": [0, 0, 0]},
            {"layout": "rectangular", "count_u": 11, "count_v": 10},
            {"layout": "path", "path_source": "edge", "path_body_id": body_id, "path_edge_ref": "stale"},
        ):
            with self.assertRaises(HistoryReplayError):
                session.apply("pattern_feature", {"seed_feature_id": seed, **invalid})
            self.assertEqual(session.save_document(), before)
        session.apply("pattern_feature", {"seed_feature_id": seed, "count": 1})
        self.assertAlmostEqual(session.dag.body.volume(), 15950, places=6)
        session.assembly = object()
        with self.assertRaisesRegex(HistoryReplayError, "assembly"):
            session.apply("pattern_feature", {"seed_feature_id": seed})
        session.assembly = None

    def test_sketch_extrusion_feature_and_curved_path(self):
        import viewer
        sketch = viewer._hist._sketch
        for compute in ("adjust", "identical"):
            session = Session()
            session.apply("box", {"origin": [-30, -30, 0], "length": 60, "width": 60, "height": 10})
            profile = sketch.empty_sketch()
            for index, (x, y) in enumerate(((18, -1), (22, -1), (22, 1), (18, 1))):
                sketch.add_point(profile, x, y, f"p{index}")
            for index in range(4):
                sketch.add_line(profile, f"p{index}", f"p{(index+1)%4}", f"l{index}")
            session.apply("sketch", profile)
            session.apply("sketch_extrude", {"distance": 2, "operation": "cut"})
            seed = session.dag.order[-1]
            circle = sketch.empty_sketch()
            sketch.add_circle(circle, [0, 0], 20, "path")
            session.apply("sketch", circle)
            path = session.dag.order[-1]
            session.apply("pattern_feature", {"seed_feature_id": seed, "compute": compute,
                "layout": "path", "path_source": "sketch", "path_sketch_id": path, "path_curve_ref": "path",
                "path_fraction": 0.25, "orientation": "path_direction", "count": 3})
            self.assertAlmostEqual(session.dag.body.volume(), 36000-3*16, places=5)
            reopened = Session()
            reopened.load_document(session.save_document())
            self.assertAlmostEqual(reopened.dag.body.volume(), session.dag.body.volume(), places=6)


if __name__ == "__main__":
    unittest.main()
