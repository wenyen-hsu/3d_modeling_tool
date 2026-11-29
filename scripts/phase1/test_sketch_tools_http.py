from __future__ import annotations

import copy
import json
import math
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))

import viewer


class SketchToolsHTTPTests(unittest.TestCase):
    def setUp(self):
        self.covered = set()

    def fresh(self, plane=None):
        session = viewer.Session()
        sk = viewer._hist._sketch.empty_sketch(plane or session.dag.plane)
        sk["points"]["seed"] = [0., 0.]
        session.apply("sketch", sk)
        return session

    def call(self, session, action, **arguments):
        payload = session.sketch_action(action, {"action": action, **arguments})
        self.assertTrue(payload["ok"], payload.get("error"))
        self.covered.add(action)
        return payload["sketch"]

    def point(self, actual, expected, places=6):
        self.assertEqual(len(actual), len(expected))
        for a, b in zip(actual, expected):
            self.assertAlmostEqual(a, b, places=places)

    def endpoints(self, sk, lid):
        return [sk["points"][pid] for pid in sk["lines"][lid]]

    def added_line(self, session, a, b):
        before = set(session.payload()["sketch"]["lines"])
        sk = self.call(session, "line", a=a, b=b)
        return next(lid for lid in sk["lines"] if lid not in before)

    def test_every_action_has_numeric_payload_checks(self):
        session = self.fresh()
        sk = self.call(session, "sketch_point", p=[2, 3])
        self.point(next(v for k, v in sk["points"].items() if k != "seed"), [2, 3])
        sk = self.call(session, "midpoint_line", center=[2, 3], end=[5, 7])
        self.point(self.endpoints(sk, next(iter(sk["lines"])))[0], [-1, -1])

        rectangles = [
            ("rectangle_two_point", {"a": [1, 2], "b": [7, 6]}, [1, 2], 6, 4),
            ("rectangle_center", {"center": [1, 2], "corner": [4, 4]}, [-2, 0], 6, 4),
            ("rectangle_three_point", {"a": [0, 0], "b": [3, 4], "third": [-1, 7]}, [0, 0], 5, 5),
        ]
        for action, args, first, width, height in rectangles:
            with self.subTest(action=action):
                session = self.fresh()
                sk = self.call(session, action, **args)
                lids = list(sk["lines"])
                self.assertEqual(len(lids), 4)
                self.point(self.endpoints(sk, lids[0])[0], first)
                self.assertAlmostEqual(math.dist(*self.endpoints(sk, lids[0])), width)
                self.assertAlmostEqual(math.dist(*self.endpoints(sk, lids[1])), height)

        circles = [
            ("circle", {"center": [2, 3], "radius": 5}, [2, 3], 5),
            ("circle_center_diameter", {"center": [2, 3], "diameter": 10}, [2, 3], 5),
            ("circle_two_point", {"a": [-1, 2], "b": [5, 10]}, [2, 6], 5),
            ("circle_three_point", {"a": [6, 2], "b": [1, 7], "c": [-4, 2]}, [1, 2], 5),
        ]
        for action, args, center, radius in circles:
            with self.subTest(action=action):
                session = self.fresh()
                sk = self.call(session, action, **args)
                row = next(iter(sk["circles"].values()))
                self.point(sk["points"][row["center"]], center)
                self.assertAlmostEqual(row["r"], radius)

        session = self.fresh()
        first = self.added_line(session, [0, 0], [4, 0])
        second = self.added_line(session, [0, 0], [0, 3])
        sk = self.call(session, "circle_two_tangent", first=first, second=second, radius=2, sides=[1, -1])
        row = next(iter(sk["circles"].values()))
        self.point(sk["points"][row["center"]], [2, 2])
        third = self.added_line(session, [4, 0], [0, 3])
        sk = self.call(session, "circle_three_tangent", first=first, second=second, third=third)
        row = list(sk["circles"].values())[-1]
        self.point(sk["points"][row["center"]], [1, 1])
        self.assertAlmostEqual(row["r"], 1)

        for action, args in [
            ("arc_three_point", {"start": [2, 0], "through": [math.sqrt(2), math.sqrt(2)], "end": [0, 2]}),
            ("arc_center_point", {"center": [0, 0], "start": [2, 0], "end_angle_point": [0, 10], "ccw": True}),
        ]:
            session = self.fresh()
            sk = self.call(session, action, **args)
            row = next(iter(sk["arcs"].values()))
            self.point(row["samples_uv"][128], [math.sqrt(2), math.sqrt(2)])
            self.point(row["samples3"][-1], [0, 2, 0])
        session = self.fresh()
        lid = self.added_line(session, [-3, 0], [0, 0])
        sk = self.call(session, "arc_tangent", source=lid, end=[2, 2])
        row = next(iter(sk["arcs"].values()))
        self.point(sk["points"][row["center"]], [0, 2])

        for action, args, first_vertex in [
            ("polygon_inscribed", {"center": [1, 2], "sides": 4, "radius": 3, "rotation": 90}, [1, 5]),
            ("polygon_circumscribed", {"center": [0, 0], "sides": 4, "apothem": 2, "rotation": 45}, [2, 2]),
            ("polygon_edge", {"a": [0, 0], "b": [2, 0], "sides": 4}, [0, 0]),
        ]:
            session = self.fresh()
            sk = self.call(session, action, **args)
            self.assertEqual(len(sk["lines"]), 4)
            self.point(self.endpoints(sk, next(iter(sk["lines"])))[0], first_vertex)

        for action, args in [
            ("slot_center_to_center", {"a": [0, 0], "b": [6, 0], "width": 2}),
            ("slot_overall", {"a": [-1, 0], "b": [7, 0], "width": 2}),
            ("slot_center_point", {"center": [3, 0], "end_center": [6, 0], "width": 2}),
        ]:
            session = self.fresh()
            sk = self.call(session, action, **args)
            self.assertEqual(len(sk["arcs"]), 2)
            samples = [p for row in sk["arcs"].values() for p in row["samples_uv"]]
            self.assertAlmostEqual(min(p[0] for p in samples), -1)
            self.assertAlmostEqual(max(p[0] for p in samples), 7)
            self.assertAlmostEqual(max(p[1] for p in samples), 1)
        for action, args in [
            ("slot_arc_center", {"center": [0, 0], "start": [5, 0], "end": [0, 5], "width": 2}),
            ("slot_arc_three_point", {"start": [5, 0], "through": [5/math.sqrt(2), 5/math.sqrt(2)], "end": [0, 5], "width": 2}),
        ]:
            session = self.fresh()
            sk = self.call(session, action, **args)
            self.assertEqual(len(sk["arcs"]), 4)
            self.point(next(iter(sk["arcs"].values()))["samples_uv"][0], [6, 0])

        session = self.fresh()
        sk = self.call(session, "ellipse", center=[1, 2], major=[5, 2], minor=[1, 4])
        row = next(iter(sk["ellipses"].values()))
        self.point(row["samples_uv"][64], [1, 4])
        self.point(row["samples3"][64], [1, 4, 0])
        sk = self.call(session, "conic", start=[-2, 0], end=[2, 0], apex=[0, 4], rho=.25)
        self.point(next(iter(sk["conics"].values()))["samples_uv"][128], [0, 1])
        for action, args, kind, expected in [
            ("spline_control", {"points": [[0, 0], [0, 2], [2, 2], [2, 0]]}, "control", [1, 1.5]),
            ("spline_fit", {"points": [[0, 0], [1, 2], [2, 0]], "closed": False}, "fit", [1, 2]),
            ("spline", {"points": [[0, 0], [1, 2], [2, 0]], "closed": False}, "fit", [1, 2]),
        ]:
            session = self.fresh()
            sk = self.call(session, action, **args)
            row = next(iter(sk["splines"].values()))
            self.assertEqual(row["kind"], kind)
            self.point(row["samples_uv"][len(row["samples_uv"])//2], expected)
            self.assertEqual(len(row["samples_uv"]), len(row["samples3"]))

        session = self.fresh()
        sk = self.call(session, "text_frame", text="CAD", frame=[[2, 3], [8, 6]], height=10)
        row = next(iter(sk["texts"].values()))
        samples = [p for loop in row["samples_uv"] for p in loop]
        self.assertTrue(samples)
        self.assertGreaterEqual(min(p[0] for p in samples), 2-1e-6)
        self.assertLessEqual(max(p[0] for p in samples), 8+1e-6)
        self.assertLessEqual(max(p[1] for p in samples), 6+1e-6)
        path = self.added_line(session, [0, 0], [50, 0])
        sk = self.call(session, "text_on_path", text="CAD", path=path, height=2)
        row = list(sk["texts"].values())[-1]
        self.assertTrue(row["samples3"])
        for uv, xyz in zip(row["samples_uv"][0], row["samples3"][0]):
            self.point(xyz, [*uv, 0])

        self.exercise_modifications()
        for mode in ("project", "intersect"):
            session = viewer.Session()
            session.apply("cylinder", {"radius": 3, "height": 10})
            bid = session.dag.active_body_id
            plane = session.dag.safe.offset_work_plane(session.dag.safe.work_plane("xy"), 5)
            session.apply("sketch", {"plane": plane, "points": {"seed": [20, 20]}, "lines": {}, "circles": {}, "constraints": []})
            sk = self.call(session, mode, sources=[{"kind": "body", "body_id": bid}])
            self.assertAlmostEqual(next(iter(sk["circles"].values()))["r"], 3)
        self.assertFalse(set(viewer.SKETCH_TOOL_ACTIONS)-self.covered)

    def test_owner_action_dialect_adapts_without_ambiguous_mutation(self):
        session = self.fresh()
        created = session.sketch_action("rectangle", {"x": 1, "y": 2, "w": 6, "h": 4, "constrained": False})
        self.assertEqual(created["compatibility_action"], "rectangle")
        self.assertEqual(len(created["sketch"]["lines"]), 4)
        before = session._document_bytes(include_replay=True)[1]
        with self.assertRaisesRegex(ValueError, "mixes"):
            session.sketch_action("rectangle", {"a": [0, 0], "b": [2, 2], "x": 1})
        self.assertEqual(session._document_bytes(include_replay=True)[1], before)

        variable = session.sketch_action("variable", {"name": "width", "expr": "2+3"})
        self.assertEqual(variable["compatibility_action"], "variable")
        self.assertIsInstance(variable["parameters"], list)
        self.assertEqual(variable["parameters_eval"], {})
        self.assertIsNone(variable["parameters_error"])
        self.assertEqual(variable["sketch"]["variables"], {"width": {"expr": "2+3"}})
        self.assertEqual(variable["sketch"]["variables_eval"], {"width": 5.0})

        session = self.fresh()
        target = self.added_line(session, [0, 0], [10, 0])
        cutter = self.added_line(session, [4, -2], [4, 2])
        trimmed = session.sketch_action("trim", {"target": target, "cutter": cutter, "keep": [0, 0]})
        spans = [math.dist(*self.endpoints(trimmed["sketch"], lid)) for lid in trimmed["sketch"]["lines"]]
        self.assertTrue(any(abs(span - 4) < 1e-6 for span in spans), spans)

        session = self.fresh()
        first = self.added_line(session, [0, 0], [4, 0])
        second = self.added_line(session, [4, 0], [4, 3])
        filleted = session.sketch_action("fillet", {"a": first, "b": second, "radius": 1})
        self.assertEqual(filleted["compatibility_action"], "fillet")
        self.assertTrue(filleted["sketch"]["arcs"])

    def test_owner_session_v1_history_replays_on_canonical_dag(self):
        dag = viewer.HistoryDAG()
        dag.add("box")
        dag.add("translate", {"offset": [5, 0, 0]})
        dag.selection = {"kind": "face", "id": 0}
        saved = dag.export_session()
        restored = viewer.HistoryDAG()
        restored.load_session(saved)
        self.assertEqual([node["id"] for node in restored.to_list()], [row["id"] for row in saved["history"]])
        self.assertEqual([node["parents"] for node in restored.to_list()], [row["parents"] for row in saved["history"]])
        self.assertEqual(restored.selection, saved["selection"])
        self.assertEqual(restored._next_id, saved["next_id"])
        self.assertAlmostEqual(restored.body.volume(), dag.body.volume(), places=6)

    def test_owner_session_open_edit_save_and_native_roundtrip(self):
        source = viewer.Session()
        source.apply("box")
        source.parameters_action("set", {"name": "width", "expr": "12"})
        legacy = source.export_session()
        target = viewer.Session()
        target.import_session(legacy)
        node_id = legacy["history"][0]["id"]
        target.edit(node_id, {"length": 14})
        saved = target.export_session()
        self.assertEqual(saved["history"][0]["id"], node_id)
        reopened = viewer.Session()
        reopened.open_session(data=saved)
        self.assertEqual(reopened.export_session()["history"], saved["history"])
        self.assertEqual(reopened.export_session()["parameters"], saved["parameters"])

        native = reopened.save_document()
        native_reopened = viewer.Session()
        native_reopened.load_document(native)
        self.assertEqual(native_reopened.export_session()["history"], saved["history"])
        self.assertEqual(native_reopened.export_session()["parameters"], saved["parameters"])

    def exercise_modifications(self):
        session = self.fresh()
        sk = self.call(session, "centerline", a=[-2, 0], b=[2, 0])
        lid = next(iter(sk["lines"]))
        self.assertEqual(sk["construction"], [lid])
        self.assertEqual(sk["centerlines"], [lid])
        self.assertAlmostEqual(math.dist(*self.endpoints(sk, lid)), 4)
        sk = self.call(session, "construction_toggle", ids=[lid])
        self.assertEqual(sk["construction"], [])
        self.assertEqual(sk["centerlines"], [])

        for action, args, length in [
            ("fillet", {"radius": 2}, None),
            ("chamfer_equal", {"distance": 2}, math.sqrt(8)),
            ("chamfer_two_distance", {"distance1": 2, "distance2": 3}, math.sqrt(13)),
            ("chamfer_distance_angle", {"distance": 2, "angle": 30}, 4/math.sqrt(3)),
        ]:
            session = self.fresh()
            sk = self.call(session, "rectangle_two_point", a=[0, 0], b=[10, 6])
            first, second = list(sk["lines"])[:2]
            before = set(sk["lines"])
            sk = self.call(session, action, first=first, second=second, **args)
            if action == "fillet":
                row = next(iter(sk["arcs"].values()))
                self.point(row["samples_uv"][0], [8, 0])
                self.point(row["samples_uv"][-1], [10, 2])
            else:
                lid = next(lid for lid in sk["lines"] if lid not in before)
                self.assertAlmostEqual(math.dist(*self.endpoints(sk, lid)), length)

        for action in ("trim", "break_curve", "extend"):
            session = self.fresh()
            lid = self.added_line(session, [0, 0], [10 if action != "extend" else 1, 0])
            self.added_line(session, [4, -2], [4, 2])
            kwargs = {"entity_id": lid}
            if action == "trim":
                kwargs["pick"] = [1, 0]
            elif action == "break_curve":
                kwargs["at"] = [4, 0]
            else:
                kwargs["endpoint"] = "end"
            sk = self.call(session, action, **kwargs)
            horizontal = [math.dist(*self.endpoints(sk, i)) for i in sk["lines"]
                          if abs(self.endpoints(sk, i)[0][1]-self.endpoints(sk, i)[1][1]) < 1e-6]
            self.assertEqual(sorted(round(v, 6) for v in horizontal),
                             [6.] if action == "trim" else [4., 6.] if action == "break_curve" else [4.])

        session = self.fresh()
        lid = self.added_line(session, [0, 0], [3, 4])
        sk = self.call(session, "offset", ids=[lid], distance=5)
        copied = next(i for i in sk["lines"] if i != lid)
        self.point(self.endpoints(sk, copied)[0], [-4, 3])
        sk = self.call(session, "move_copy", ids=[lid], translation=[3, 4], rotation=90, copy=True)
        copied = list(sk["lines"])[-1]
        self.point(self.endpoints(sk, copied)[1], [-1, 7])
        sk = self.call(session, "scale", ids=[lid], center=[0, 0], factor=2)
        self.point(self.endpoints(sk, lid)[1], [6, 8])
        axis = self.added_line(session, [0, -10], [0, 10])
        sk = self.call(session, "mirror", ids=[lid], axis=axis)
        copied = list(sk["lines"])[-1]
        self.point(self.endpoints(sk, copied)[1], [-6, 8])
        sk = self.call(session, "pattern_rectangular", ids=[lid], nx=2, ny=2, dx=10, dy=20)
        self.point(self.endpoints(sk, list(sk["lines"])[-1])[1], [16, 28])
        sk = self.call(session, "pattern_circular", ids=[lid], center=[0, 0], count=3, total_angle=180)
        self.point(self.endpoints(sk, list(sk["lines"])[-1])[1], [-6, -8])

        session = self.fresh()
        sk = self.call(session, "circle", center=[0, 0], radius=2)
        cid = next(iter(sk["circles"]))
        sk = self.call(session, "change_parameters", entity_id=cid, params={"radius": 5})
        self.assertAlmostEqual(sk["circles"][cid]["r"], 5)
        first = self.added_line(session, [0, 0], [2, 0])
        second = self.added_line(session, [4, 2], [6, 2])
        sk = self.call(session, "blend_curve", first=first, second=second, first_endpoint="end", second_endpoint="start")
        row = next(iter(sk["splines"].values()))
        self.assertEqual(row["kind"], "blend")
        self.point(row["samples_uv"][0], [2, 0])
        self.point(row["samples_uv"][-1], [4, 2])
        self.point(row["samples_uv"][64], [3, 1])

    def test_invalid_types_and_geometry_are_atomic(self):
        session = self.fresh()
        self.call(session, "ellipse", center=[0, 0], major=[2, 0], minor=[0, 1])
        session.undo()
        before = copy.deepcopy(session.save_document())
        invalid = [
            ("ellipse", {"center": [0, 0], "major": [0, 0], "minor": [0, 1]}),
            ("polygon_inscribed", {"center": [0, 0], "sides": True, "radius": 2}),
            ("polygon_inscribed", {"center": [0, 0], "sides": 3, "radius": "2"}),
            ("arc_center_point", {"center": [0, 0], "start": [2, 0], "end_angle_point": [0, 2], "ccw": "false"}),
            ("sketch_point", {"p": [float("nan"), 0]}),
            ("move_copy", {"ids": [], "rotation": 90}),
            ("sketch_point", {"p": [1, 2], "extra": 3}),
            ("sketch_point", {}),
            ("change_parameters", {"entity_id": "missing", "params": {"bogus": 2}}),
        ]
        for action, args in invalid:
            with self.subTest(action=action, args=args):
                result = session.sketch_action(action, args)
                self.assertFalse(result["ok"])
                self.assertTrue(result["error"])
                self.assertEqual(session.save_document(), before)
        empty = viewer.Session()
        before = copy.deepcopy(empty.save_document())
        result = empty.sketch_action("conic", {"start": [0, 0], "end": [2, 0], "apex": [1, 1], "rho": 1})
        self.assertFalse(result["ok"])
        self.assertEqual(empty.save_document(), before)

    def test_world_samples_and_document_undo_redo(self):
        plane = {"name": "offset", "kind": "xy", "origin": [10, 20, 30], "normal": [0, 0, 1], "xdir": [1, 0, 0]}
        session = self.fresh(plane)
        self.call(session, "arc_center_point", center=[0, 0], start=[2, 0], end_angle_point=[0, 2])
        self.call(session, "ellipse", center=[5, 0], major=[7, 0], minor=[5, 1])
        self.call(session, "conic", start=[0, 0], end=[2, 0], apex=[1, 2], rho=.5)
        self.call(session, "spline_control", points=[[0, 0], [1, 1], [2, 0]])
        self.call(session, "centerline", a=[-5, 0], b=[5, 0])
        self.call(session, "text_frame", text="CAD", frame=[[0, 0], [10, 4]], height=2)
        original = session.payload()["sketch"]
        for collection in ("arcs", "ellipses", "conics", "splines", "texts"):
            for row in original[collection].values():
                samples, world = row["samples_uv"], row["samples3"]
                if collection == "texts":
                    samples, world = samples[0], world[0]
                for uv, xyz in zip(samples, world):
                    self.point(xyz, [10+uv[0], 20+uv[1], 30])
        session.undo()
        self.assertEqual(session.payload()["sketch"]["texts"], {})
        session.redo()
        self.assertEqual(session.payload()["sketch"], original)
        document = json.loads(json.dumps(session.save_document()))
        reopened = viewer.Session()
        reopened.load_document(document)
        self.assertEqual(reopened.payload()["sketch"], original)
        reopened.undo()
        self.assertEqual(reopened.payload()["sketch"]["texts"], {})
        reopened.redo()
        self.assertEqual(reopened.payload()["sketch"], original)

    def test_downstream_extrude_replays_and_invalid_edit_rolls_back(self):
        session = self.fresh()
        sk = self.call(session, "slot_center_to_center", a=[0, 0], b=[6, 0], width=2)
        first = next(iter(sk["lines"]))
        session.apply("sketch_extrude", {"distance": 3, "new_body": True})
        self.assertAlmostEqual(session.dag.body.volume(), (12+math.pi)*3, delta=.001)
        self.call(session, "change_parameters", entity_id=first, params={"width": 4})
        self.assertAlmostEqual(session.dag.body.volume(), (24+4*math.pi)*3, delta=.002)
        before = copy.deepcopy(session.save_document())
        result = session.sketch_action("construction_toggle", {"ids": [first]})
        self.assertFalse(result["ok"])
        self.assertEqual(session.save_document(), before)

    def test_real_http_server_smoke(self):
        session = self.fresh()
        server = viewer.ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        def request(data):
            req = Request(f"http://127.0.0.1:{server.server_port}/api/sketch",
                          data=json.dumps(data).encode(), headers={"Content-Type": "application/json"})
            try:
                response = urlopen(req, timeout=20)
            except HTTPError as error:
                response = error
            with response:
                return response.code, json.loads(response.read())
        with patch.object(viewer, "SESSION", session):
            thread.start()
            try:
                status, payload = request({"action": "polygon_inscribed", "center": [0, 0], "sides": 4, "radius": 3, "rotation": 90})
                self.assertEqual(status, 200)
                lid = next(iter(payload["sketch"]["lines"]))
                self.point(self.endpoints(payload["sketch"], lid)[0], [0, 3])
                status, payload = request({"action": "conic", "start": [-2, 0], "end": [2, 0], "apex": [0, 4], "rho": .5})
                self.assertEqual(status, 200)
                self.point(next(iter(payload["sketch"]["conics"].values()))["samples3"][128], [0, 2, 0])
                before = session.save_document()
                status, payload = request({"action": "move_copy", "ids": [lid], "rotation": "90"})
                self.assertEqual(status, 400)
                self.assertFalse(payload["ok"])
                self.assertIn("rotation", payload["error"])
                self.assertEqual(session.save_document(), before)
                session.apply("cylinder", {"radius": 3, "height": 10})
                bid = session.dag.active_body_id
                for mode in ("project", "intersect"):
                    session.apply("sketch", {"plane": {"origin": [0, 0, 5], "normal": [0, 0, 1], "xdir": [1, 0, 0]},
                                             "points": {"seed": [20, 20]}, "lines": {}, "circles": {}, "constraints": []})
                    status, payload = request({"action": mode, "sources": [{"kind": "body", "body_id": bid}]})
                    self.assertEqual(status, 200, payload.get("error"))
                    self.assertAlmostEqual(next(iter(payload["sketch"]["circles"].values()))["r"], 3)
                    status, failure = request({"action": mode, "sources": []})
                    self.assertEqual(status, 400)
                    self.assertFalse(failure["ok"])
            finally:
                server.shutdown()
                thread.join(timeout=10)
                server.server_close()

    def test_edit_sketch_keeps_unrelated_sketch_solid_snapshot(self):
        session = viewer.Session()
        extrusion_ids = []
        for index, (a, b, distance) in enumerate((([0, 0], [4, 4], 2), ([10, 0], [14, 4], 3))):
            session.apply("sketch")
            session.sketch_action("rectangle_two_point", {"a": a, "b": b})
            params = {"distance": distance}
            if index:
                params["output_mode"] = "new_component"
            session.apply("sketch_extrude", params)
            extrusion_ids.append(session.dag.order[-1])

        self.assertEqual(len(session.dag.bodies), 2)
        second_snapshot = copy.deepcopy(session.dag.nodes[extrusion_ids[1]].params["sketch"])
        first_sketch_id = next(nid for nid, node in session.dag.nodes.items() if node.op == "sketch")
        session.dag.edit(first_sketch_id, {})
        self.assertEqual(session.dag.nodes[extrusion_ids[1]].params["sketch"], second_snapshot)


if __name__ == "__main__":
    unittest.main()
