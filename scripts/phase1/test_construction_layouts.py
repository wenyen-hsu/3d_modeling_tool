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
from viewer import HistoryReplayError, Session
from test_construction_pattern import generated, body_state, native_hash


def seed(session, kind, radius=10):
    if kind == "plane":
        session.apply("plane_yz")
        session.apply("plane_offset", {"distance": radius, "name": "seed-plane"})
    elif kind == "axis":
        session.apply("axis_points", {"a": [radius, 0, 0], "b": [radius+1, 0, 0], "name": "seed-axis"})
    else:
        session.apply("point_xyz", {"origin": [radius, 0, 0], "name": "seed-point"})
    return {"seed_kind": kind, "seed_ref": f"seed-{kind}"}


def circle_path(session):
    sketch = viewer._hist._sketch.empty_sketch()
    viewer._hist._sketch.add_circle(sketch, [0, 0], 20, "circle")
    sketch["plane_ref"] = "world-xy"
    session.apply("sketch", sketch)
    return {"layout": "path", "path_source": "sketch", "path_sketch_id": session.dag.order[-1],
            "path_curve_ref": "circle", "path_fraction": 0.25, "count": 3}


class ConstructionLayoutTests(unittest.TestCase):
    def vector(self, actual, expected):
        for a, b in zip(actual, expected):
            self.assertAlmostEqual(a, b, places=6)

    def test_circular_points_planes_and_axes_without_solids(self):
        for kind in ("point", "plane", "axis"):
            session = Session()
            session.dag.load_definitions([], None)
            args = seed(session, kind)
            before = session.dag.works.as_dict()
            session.apply("pattern_construction", {**args, "layout": "circular", "count": 4,
                "angle_deg": 360, "axis_origin": [0, 0, 0], "axis_dir": [0, 0, 1]})
            items = list(generated(session, session.dag.order[-1], kind).values())
            self.assertEqual(len(items), 3)
            for i, item in enumerate(items, 1):
                angle = math.pi*i/2
                self.vector(item["origin"], [10*math.cos(angle), 10*math.sin(angle), 0])
                if kind != "point":
                    self.vector(item["normal" if kind == "plane" else "direction"], [math.cos(angle), math.sin(angle), 0])
            self.assertEqual(session.dag.bodies, {})
            self.assertFalse(any(node.op == "sketch" for node in session.dag.nodes.values()))
            self.assertEqual(session.dag.works.as_dict()["current"], before["current"])
        print("construction circular: point/plane/axis at 0/90/180/270 degrees; no solid or sketch added")

    def test_signed_span_named_axis_and_count_one(self):
        session = Session()
        session.dag.load_definitions([], None)
        args = seed(session, "point")
        session.apply("pattern_construction", {**args, "layout": "circular", "axis_ref": "world-z", "count": 3, "angle_deg": -180})
        node = session.dag.order[-1]
        items = list(generated(session, node, "point").values())
        self.vector(items[0]["origin"], [0, -10, 0])
        self.vector(items[1]["origin"], [-10, 0, 0])
        session.edit(node, {"count": 1})
        self.assertEqual(generated(session, node, "point"), {})
        session.edit(node, {"layout": "path", "path_start": [0, 0, 0], "path_end": [20, 0, 0]})
        self.assertEqual(generated(session, node, "point"), {})

    def test_quarter_path_keep_follow_partial_reverse_and_sketch_invariants(self):
        for kind in ("point", "plane", "axis"):
            for orientation in ("identical", "path_direction"):
                session = Session()
                session.dag.load_definitions([], None)
                args = seed(session, kind, 20)
                path = circle_path(session)
                sketch_id = path["path_sketch_id"]
                sketch_before = copy.deepcopy(session.dag.nodes[sketch_id].params)
                session.apply("pattern_construction", {**args, **path, "orientation": orientation})
                node = session.dag.order[-1]
                for i, item in enumerate(generated(session, node, kind).values(), 1):
                    angle = i*math.pi/4
                    self.vector(item["origin"], [20*math.cos(angle), 20*math.sin(angle), 0])
                    if kind != "point":
                        self.vector(item["normal" if kind == "plane" else "direction"],
                            [1, 0, 0] if orientation == "identical" else [math.cos(angle), math.sin(angle), 0])
                session.edit(node, {"reverse": True, "path_fraction": 0.125})
                for i, item in enumerate(generated(session, node, kind).values(), 1):
                    angle = -i*math.pi/8
                    self.vector(item["origin"], [20*math.cos(angle), 20*math.sin(angle), 0])
                self.assertEqual(session.dag.nodes[sketch_id].params, sketch_before)
                self.assertEqual(session.dag.bodies, {})
                self.assertEqual(sum(node.op == "sketch" for node in session.dag.nodes.values()), 1)
        print("construction quarter arc: stations=(20,0),(14.142136,14.142136),(0,20); keep/follow and reverse/partial verified")

    def test_body_edge_and_straight_paths_preserve_bodies(self):
        from OCP.BRepAdaptor import BRepAdaptor_Curve
        from OCP.GeomAbs import GeomAbs_Circle

        session = Session()
        session.apply("cylinder", {"origin": [0, 0, -1], "radius": 20, "height": 1})
        body = session.dag.active_body_id
        args = seed(session, "point", 20)
        before = body_state(session)
        _, edges = session.dag.safe._unique_edge_polylines(session.dag.body.raw, 0.2)
        edge = next(edge for edge in edges if BRepAdaptor_Curve(edge).GetType() == GeomAbs_Circle
            and abs(BRepAdaptor_Curve(edge).Circle().Location().Z()) < 1e-7)
        session.apply("pattern_construction", {**args, "layout": "path", "path_source": "edge", "path_body_id": body,
            "path_edge_ref": session.dag.safe.edge_path_reference(edge), "count": 3, "path_fraction": 0.25})
        node = session.dag.order[-1]
        copies = generated(session, node, "point")
        for i, item in enumerate(copies.values(), 1):
            self.vector(item["origin"], [20*math.cos(i*math.pi/4), 20*math.sin(i*math.pi/4), 0])
        self.assertEqual(body_state(session), before)
        before_document = session.save_document()
        with self.assertRaises(HistoryReplayError):
            session.edit(body, {"radius": 21})
        self.assertEqual(session.save_document(), before_document)
        session.edit(node, {"path_source": "segment", "path_start": [0, 0, 0], "path_end": [24, 0, 0], "path_fraction": 1})
        self.assertEqual(set(generated(session, node, "point")), set(copies))
        self.assertEqual([round(item["origin"][0]) for item in generated(session, node, "point").values()], [32, 44])
        self.assertEqual(body_state(session), before)

    def test_layout_edit_reopen_undo_redo_and_downstream_reference(self):
        session = Session()
        session.dag.load_definitions([], None)
        args = seed(session, "plane", 20)
        path = circle_path(session)
        session.apply("pattern_construction", {**args, "layout": "circular", "count": 3, "angle_deg": 180, "axis_ref": "world-z"})
        node = session.dag.order[-1]
        ids = set(generated(session, node))
        session.edit(node, {**path, "orientation": "path_direction"})
        expected = copy.deepcopy(generated(session, node))
        self.assertEqual(set(expected), ids)
        session.undo()
        self.assertEqual(session.dag.nodes[node].params["layout"], "circular")
        session.redo()
        self.assertEqual(generated(session, node), expected)
        reopened = Session()
        reopened.load_document(session.save_document())
        self.assertEqual(generated(reopened, node), expected)
        reopened.apply("sketch", {"plane_ref": sorted(ids)[0]})
        used = reopened.dag.nodes[reopened.dag.order[-1]].params["plane"]
        self.vector(used["normal"], expected[sorted(ids)[0]]["normal"])

    def test_invalid_layouts_are_transactional_including_saved_native_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = Session(document_backup_path=root / "backup.json")
            args = seed(session, "point")
            session.apply("pattern_construction", {**args, "layout": "circular", "count": 4})
            node = session.dag.order[-1]
            session.select("face", 0)
            session.save_document_to_backup()
            document = copy.deepcopy(session.save_document())
            works = copy.deepcopy(session.dag.works.as_dict())
            selection = copy.deepcopy(session.dag.selection)
            saved = root / "saved.brep"
            checksum = native_hash(session.dag.body, saved)
            backup = session.document_backup_path.read_bytes()
            invalids = ({"axis_dir": [0, 0, 0]}, {"count": 1, "axis_dir": [0, 0, 0]}, {"angle_deg": float("inf")},
                {"angle_deg": float("nan")}, {"axis_ref": "missing"}, {"count": 0}, {"count": 1.5},
                {"layout": "path", "path_start": [0, 0, 0], "path_end": [0, 0, 0]},
                {"layout": "path", "path_source": "edge", "path_body_id": session.dag.active_body_id, "path_edge_ref": "stale"},
                {"layout": "path", "path_source": "sketch", "path_sketch_id": "missing", "path_curve_ref": "missing"})
            for invalid in invalids:
                for operation in (lambda: session.edit(node, invalid),
                    lambda: session.apply("pattern_construction", {**args, "layout": "circular", **invalid})):
                    with self.assertRaises(HistoryReplayError):
                        operation()
                    self.assertEqual(session.save_document(), document)
                    self.assertEqual(session.dag.works.as_dict(), works)
                    self.assertEqual(session.dag.selection, selection)
                    self.assertEqual(native_hash(session.dag.body, root / "current.brep"), checksum)
                    self.assertEqual(hashlib.sha256(saved.read_bytes()).hexdigest(), checksum)
                    self.assertEqual(session.document_backup_path.read_bytes(), backup)
            session.assembly = object()
            with self.assertRaisesRegex(HistoryReplayError, "assembly"):
                session.apply("pattern_construction", args)
            print(f"construction circular/path rejection: saved native SHA-256 unchanged {checksum}")


if __name__ == "__main__":
    unittest.main()
