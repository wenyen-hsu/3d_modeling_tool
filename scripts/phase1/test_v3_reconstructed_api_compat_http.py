"""Reconstructed v3 compatibility fixtures; these are not original-request replays."""

import json
import math
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viewer


class ReconstructedOwnerAPICompatibilityTests(unittest.TestCase):
    """Named owner-report cases reconstructed as explicit HTTP requests."""

    @classmethod
    def setUpClass(cls):
        cls.server = viewer.ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.session = viewer.Session(document_backup_path=Path(self.tmp.name) / "native.json")
        self.session_patch = patch.object(viewer, "SESSION", self.session)
        self.session_patch.start()
        self.addCleanup(self.session_patch.stop)

    def post(self, route, payload, content_type="application/json"):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        request = Request(self.base + route, body,
                          {"Content-Type": content_type}, method="POST")
        try:
            response = urlopen(request, timeout=60)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read()
            if response.headers.get_content_type() == "application/json":
                return response.status, json.loads(raw)
            return response.status, raw

    def json_post(self, route, payload):
        status, result = self.post(route, payload)
        self.assertEqual(status, 200, result)
        return result

    def apply(self, op, args=None):
        return self.json_post("/api/session/apply", {"op": op, "args": args or {}})

    def parameter(self, name, expr):
        return self.json_post("/api/parameters", {"action": "set", "name": name, "expr": expr})

    def create_sketch(self):
        sketch = viewer._hist._sketch.empty_sketch(self.session.dag.plane)
        self.apply("sketch", sketch)

    def sketch_action(self, action, **payload):
        return self.json_post("/api/sketch", {"action": action, **payload})

    def line(self, a, b):
        result = self.sketch_action("line", a=a, b=b)
        return next(reversed(result["sketch"]["lines"]))

    def test_D1_parameterized_box_d1_12_d2_half(self):
        """D/1: params box d1=12 d2=d1/2."""
        self.parameter("d1", "12")
        self.parameter("d2", "d1/2")
        result = self.apply("box", {"length": "d1", "width": "d2", "height": 10})
        self.assertAlmostEqual(result["volume"], 720, delta=1e-6)

    def test_D1_change_d1_to_14_updates_volume(self):
        """D/1: changing d1 to 14 updates the dependent box."""
        self.parameter("d1", "12")
        self.parameter("d2", "d1/2")
        self.apply("box", {"length": "d1", "width": "d2", "height": 10})
        self.parameter("d1", "14")
        self.assertAlmostEqual(self.session.dag.body.volume(), 980, delta=1e-6)

    def test_D2_fillet_parameter_radius_d2_times_point2(self):
        """D/2: fillet radius is d2*0.2."""
        self.parameter("d1", "14")
        self.parameter("d2", "d1/2")
        self.apply("box", {"length": "d1", "width": "d2", "height": 10})
        result = self.apply("fillet", {"radius": "d2*0.2"})
        self.assertLess(result["volume"], 980)
        self.assertGreater(result["volume"], 900)

    def test_D2_pattern_count_two_plus_one(self):
        """D/2: rectangular pattern count is the expression 2+1."""
        self.apply("box", {"length": 10, "width": 10, "height": 10})
        result = self.apply("pattern_rect", {
            "count_u": "2+1", "count_v": 1, "spacing_u": 20, "spacing_v": 12,
        })
        self.assertAlmostEqual(result["volume"], 3000, delta=1e-5)

    def test_D3_overconstraint_reports_conflicting_constraint(self):
        """D/3: an over-constraint reports the owner conflict ID."""
        self.sketch_action("rectangle", x=0, y=0, w=8, h=4)
        first_line = next(iter(self.session.dag.current_sketch()["lines"].values()))
        status, result = self.post("/api/sketch", {
            "action": "constrain", "kind": "distance", "a": first_line[0], "b": first_line[1],
            "value": 3, "id": "c_bad",
        })
        self.assertEqual(status, 400)
        self.assertFalse(result["ok"])
        self.assertTrue(result["error"].startswith("Unsatisfied constraints:"))
        self.assertIn("c_bad", result["error"])

    def test_G1_extend_line_to_cutter(self):
        """G/1: extend the target line to the cutter."""
        self.create_sketch()
        target = self.line([0, 0], [1, 0])
        cutter = self.line([4, -2], [4, 2])
        result = self.sketch_action("extend", target=target, to=cutter)
        endpoints = [result["sketch"]["points"][p] for p in result["sketch"]["lines"][target]]
        self.assertAlmostEqual(max(p[0] for p in endpoints), 4, delta=1e-5)

    def test_G1_trim_line_at_cutter(self):
        """G/1: trim the line against the cutter."""
        self.create_sketch()
        target = self.line([0, 0], [10, 0])
        cutter = self.line([4, -2], [4, 2])
        result = self.sketch_action("trim", target=target, cutter=cutter, keep=[0, 0])
        spans = [math.dist(*(result["sketch"]["points"][p] for p in line))
                 for line in result["sketch"]["lines"].values()]
        self.assertIn(4.0, [round(span, 6) for span in spans])

    def test_G2_offset_two_extrudes_to_volume_336(self):
        """G/2: offset a 10x8 profile by 2 and extrude to 336 mm3."""
        sketch = viewer._hist._sketch.rectangle(
            0, 0, 10, 8, constrained=True, plane=self.session.dag.plane,
        )
        source_ids = set(sketch["lines"])
        self.apply("sketch", sketch)
        self.sketch_action("offset", distance=2)
        self.assertFalse(source_ids & set(self.session.dag.current_sketch()["lines"]))
        result = self.apply("sketch_extrude", {"distance": 2})
        self.assertAlmostEqual(result["volume"], 336, delta=1e-3)

    def test_G3_sketch_fillet_then_extrude(self):
        """G/3: sketch fillet is extruded and yields the reported volume range."""
        self.sketch_action("rectangle", x=0, y=0, w=10, h=8, constrained=False)
        lines = list(self.session.dag.current_sketch()["lines"])
        self.sketch_action("fillet", a=lines[0], b=lines[1], radius=1.5)
        result = self.apply("sketch_extrude", {"distance": 2})
        self.assertGreater(result["volume"], 10)
        self.assertLess(result["volume"], 160.5)

    def test_G4_concentric_equal_radius_constraints(self):
        """G/4: concentric, equal and radius constraints solve together."""
        sketch = viewer._hist._sketch.empty_sketch(self.session.dag.plane)
        viewer._hist._sketch.add_circle(sketch, [0, 0], 3, "c0")
        viewer._hist._sketch.add_circle(sketch, [2, 0], 4, "c1")
        viewer._hist._sketch.add_constraint(sketch, "concentric", a="c0", b="c1")
        viewer._hist._sketch.add_constraint(sketch, "equal", a="c0", b="c1")
        viewer._hist._sketch.add_constraint(sketch, "radius", a="c0", value=4)
        result = self.apply("sketch", sketch)["sketch"]
        circles = result["circles"]
        rows = list(circles.values())
        centers = [result["points"][row["center"]] for row in rows]
        self.assertAlmostEqual(math.dist(*centers), 0, delta=1e-5)
        self.assertAlmostEqual(rows[0]["r"], 4, delta=1e-5)
        self.assertAlmostEqual(rows[1]["r"], 4, delta=1e-5)

    def test_G5_mirror_profile_then_extrude(self):
        """G/5: mirror a half-profile across a construction axis and extrude."""
        sketch = viewer._hist._sketch.empty_sketch(self.session.dag.plane)
        points = [
            viewer._hist._sketch.add_point(sketch, 0, 0, "p0"),
            viewer._hist._sketch.add_point(sketch, 5, 0, "p1"),
            viewer._hist._sketch.add_point(sketch, 5, 4, "p2"),
            viewer._hist._sketch.add_point(sketch, 0, 4, "p3"),
        ]
        lines = [
            viewer._hist._sketch.add_line(sketch, points[0], points[1], "lbot"),
            viewer._hist._sketch.add_line(sketch, points[1], points[2], "lright"),
            viewer._hist._sketch.add_line(sketch, points[2], points[3], "ltop"),
        ]
        viewer._hist._sketch.add_line(sketch, [0, -1], [0, 5], "axis", construction=True)
        self.apply("sketch", sketch)
        self.sketch_action("mirror", entities=lines, axis="axis")
        result = self.apply("sketch_extrude", {"distance": 2})
        self.assertAlmostEqual(result["volume"], 80, delta=1e-3)

    def test_E1_multi_demo_loads_three_parts(self):
        """E/1: load the multi-component demo."""
        result = self.json_post("/api/assembly", {"action": "multi"})
        self.assertGreaterEqual(len(result["assembly"]["parts"]), 3)

    def test_E1_drive_stops_at_sixty_degree_limit(self):
        """E/1: drive past 60 degrees stops at the upper limit."""
        self.json_post("/api/assembly", {"action": "multi"})
        self.json_post("/api/assembly", {"action": "set_limits", "joint": "hinge_a", "lower": -10, "upper": 60})
        result = self.json_post("/api/assembly", {"action": "drive", "joint": "hinge_a", "start": 0, "end": 100, "steps": 7})
        self.assertAlmostEqual(result["assembly"]["drive_stopped"]["at"], 60, delta=1e-5)
        joint = next(row for row in result["assembly"]["joints"] if row["id"] == "hinge_a")
        self.assertAlmostEqual(joint["target"], 60, delta=1e-5)

    def test_E2_gears_link_ratio_minus_two(self):
        """E/2: gear motion link drives shaft_b at -2 times shaft_a."""
        self.json_post("/api/assembly", {"action": "gears"})
        result = self.json_post("/api/assembly", {"action": "set_q", "joint": "shaft_a", "value": 30})
        targets = {row["id"]: row["target"] for row in result["assembly"]["joints"]}
        self.assertAlmostEqual(targets["shaft_a"], 30, delta=1e-5)
        self.assertAlmostEqual(targets["shaft_b"], -60, delta=1e-5)

    def test_E3_new_part_commits_part1(self):
        """E/3: commit the current solid as Part1."""
        self.apply("box", {"length": 4, "width": 4, "height": 6})
        result = self.json_post("/api/assembly", {"action": "commit_component", "name": "Part1"})
        self.assertIn("Part1", [row["name"] for row in result["document"]["components"]])
        self.assertAlmostEqual(result["volume"], 96, delta=1e-6)

    def test_E3_assemble_components_creates_joint(self):
        """E/3: two committed parts assemble with a fixed joint."""
        self.apply("box", {"length": 2, "width": 3, "height": 4})
        self.json_post("/api/assembly", {"action": "new_component", "name": "Part2"})
        self.apply("box", {"length": 3, "width": 4, "height": 5})
        result = self.json_post("/api/assembly", {"action": "assemble_components"})
        self.assertGreaterEqual(len(result["assembly"]["parts"]), 2)
        self.assertGreaterEqual(len(result["assembly"]["joints"]), 1)

    def test_E3_drive_within_limits_reaches_forty(self):
        """E/3: drive within +/-45 degrees reaches 40 without stopping."""
        self.json_post("/api/assembly", {"action": "multi"})
        self.json_post("/api/assembly", {"action": "set_limits", "joint": "hinge_a", "lower": -45, "upper": 45})
        result = self.json_post("/api/assembly", {"action": "drive", "joint": "hinge_a", "start": 0, "end": 40, "steps": 8})
        self.assertIsNone(result["assembly"].get("drive_stopped"))
        joint = next(row for row in result["assembly"]["joints"] if row["id"] == "hinge_a")
        self.assertAlmostEqual(joint["target"], 40, delta=1e-5)

    def _export(self, fmt, suffix):
        self.apply("box", {"length": 10, "width": 10, "height": 10})
        path = Path(self.tmp.name) / f"box.{suffix}"
        result = self.json_post("/api/export", {"format": fmt, "path": str(path), "roundtrip": True})
        self.assertTrue(path.exists())
        self.assertGreater(path.stat().st_size, 0)
        return path, result

    def test_F1_step_export_roundtrip(self):
        """F/1: STEP export independently roundtrips the 1000 mm3 box."""
        _, result = self._export("step", "step")
        self.assertTrue(result["roundtrip_ok"])
        self.assertAlmostEqual(result["volume_back"], 1000, delta=1e-5)

    def test_F1_step_reimport_volume(self):
        """F/1: import the exported STEP through the upload route."""
        path, _ = self._export("step", "step")
        status, result = self.post("/api/step/import", path.read_bytes(), "application/step")
        self.assertEqual(status, 200, result)
        self.assertAlmostEqual(result["volume"], 1000, delta=1e-5)

    def test_F2_stl_export_roundtrip(self):
        """F/2: STL export independently roundtrips the 1000 mm3 box."""
        _, result = self._export("stl", "stl")
        self.assertTrue(result["roundtrip_ok"])
        self.assertAlmostEqual(result["volume_back"], 1000, delta=1e-4)

    def test_F2_stl_reimport_volume(self):
        """F/2: import the exported STL through the exchange route."""
        path, _ = self._export("stl", "stl")
        status, result = self.post("/api/exchange/open?filename=box.stl", path.read_bytes(), "application/octet-stream")
        self.assertEqual(status, 200, result)
        self.assertAlmostEqual(result["volume"], 1000, delta=1e-3)

    def _usd_stage(self):
        self.json_post("/api/assembly", {"action": "revolute"})
        path = Path(self.tmp.name) / "hinge.usda"
        result = self.json_post("/api/export", {"format": "usd", "path": str(path), "roundtrip": True})
        self.assertTrue(result["reopened"])
        from pxr import Usd
        stage = Usd.Stage.Open(str(path))
        self.assertIsNotNone(stage)
        return stage

    def test_F3_usd_export_contains_physics_revolute_joint(self):
        """F/3: authored USD contains a PhysicsRevoluteJoint prim."""
        stage = self._usd_stage()
        self.assertTrue(any(prim.GetTypeName() == "PhysicsRevoluteJoint" for prim in stage.Traverse()))

    def test_F3_usd_open_returns_stage_with_joint_type(self):
        """F/3: pxr.Stage.Open returns a stage with the expected joint type."""
        stage = self._usd_stage()
        prims = list(stage.Traverse())
        self.assertGreaterEqual(len(prims), 5)
        self.assertTrue(any(prim.GetTypeName() == "PhysicsRevoluteJoint" for prim in prims))

    def test_saved_owner_and_core_documents_roundtrip_over_http(self):
        """Both compatibility and native documents reopen through their HTTP routes."""
        original = self.apply("box", {"length": 2, "width": 3, "height": 4})
        owner_path = Path(self.tmp.name) / "owner-session.json"
        self.json_post("/api/session/save", {"path": str(owner_path)})
        self.apply("box", {"length": 7, "width": 7, "height": 7, "new_body": True})
        self.json_post("/api/session/open", {"path": str(owner_path)})
        self.assertAlmostEqual(self.session.dag.body.volume(), 24, delta=1e-6)

        status, native_bytes = self.post("/api/document/save", {})
        self.assertEqual(status, 200)
        self.apply("box", {"length": 8, "width": 8, "height": 8, "new_body": True})
        status, reopened = self.post("/api/document/import", native_bytes, "application/json")
        self.assertEqual(status, 200, reopened)
        self.assertAlmostEqual(self.session.dag.body.volume(), 24, delta=1e-6)
        self.assertAlmostEqual(original["volume"], 24, delta=1e-6)


if __name__ == "__main__":
    unittest.main()
