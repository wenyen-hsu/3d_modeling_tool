from __future__ import annotations

import json
import math
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "phase1"))

import viewer
from viewer import HistoryReplayError, Session

_original_load_safe = viewer._hist._load_safe


def setUpModule():
    native_safe = _original_load_safe()
    if not native_safe.occt_available():
        raise RuntimeError("solid pattern acceptance requires native OCCT")
    native_safe._prefer_usd = lambda: False
    viewer._hist._load_safe = lambda: native_safe


def tearDownModule():
    viewer._hist._load_safe = _original_load_safe


def bounds(body):
    lo, hi = body.bounding_box()
    return tuple(float(value) for value in lo), tuple(float(value) for value in hi)


def assert_bounds_close(test, actual, expected):
    for actual_vector, expected_vector in zip(actual, expected):
        for actual_value, expected_value in zip(actual_vector, expected_vector):
            test.assertAlmostEqual(actual_value, expected_value, places=6)


def volume(session: Session) -> float:
    return sum(float(body.volume()) for body in session.dag.bodies.values())


def copies(session: Session, source_id: str) -> set[str]:
    return set(session.dag.bodies) - {source_id}


def body_origins(session: Session) -> list[tuple[float, float, float]]:
    return sorted(
        tuple(round((lo + hi) / 2, 6) for lo, hi in zip(*bounds(body)))
        for body in session.dag.bodies.values()
    )


def rotate_about_origin(point, axis, angle_deg):
    length = math.sqrt(sum(value * value for value in axis))
    unit = tuple(value / length for value in axis)
    radians = math.radians(angle_deg)
    cosine, sine = math.cos(radians), math.sin(radians)
    dot = sum(unit[i] * point[i] for i in range(3))
    cross = (
        unit[1] * point[2] - unit[2] * point[1],
        unit[2] * point[0] - unit[0] * point[2],
        unit[0] * point[1] - unit[1] * point[0],
    )
    return tuple(
        point[i] * cosine + cross[i] * sine + unit[i] * dot * (1 - cosine)
        for i in range(3)
    )


class SolidPatternMirrorTests(unittest.TestCase):
    def test_shared_numeric_validation_for_work_planes_and_patterns(self):
        session = Session()
        safe = session.dag.safe
        for invalid in (None, True, "2", float("nan"), float("inf"), 10 ** 400):
            with self.subTest(value=invalid):
                with self.assertRaises(safe.KernelAssertError):
                    safe.offset_work_plane(safe.work_plane(), invalid)
                with self.assertRaises(safe.KernelAssertError):
                    safe.pattern_rectangular_copies(session.dag.body, count_u=2, count_v=1, spacing_u=invalid)
        self.assertEqual(safe.offset_work_plane(safe.work_plane(), -2.)["origin"][2], -2.)
        with self.assertRaises(safe.KernelAssertError):
            safe.pattern_rectangular_copies(session.dag.body, count_u="3")
        with self.assertRaises(safe.KernelAssertError):
            safe.pattern_construction_copies(safe.work_plane(), count="3", spacing=5)

    def test_rectangular_fixture_and_non_axis_negative_spacing(self):
        session = Session()
        source_id = session.dag.active_body_id
        session.apply("pattern_rect", {
            "count_u": 3,
            "count_v": 1,
            "spacing_u": 20,
            "spacing_v": 15,
            "dir_u": [1, 0, 0],
            "dir_v": [0, 1, 0],
            "result_mode": "separate",
        })
        self.assertEqual(len(session.dag.bodies), 3)
        self.assertAlmostEqual(volume(session), 3000.0, places=6)
        origins = [bounds(session.dag.bodies[body_id])[0][0] for body_id in sorted(session.dag.bodies, key=lambda i: bounds(session.dag.bodies[i])[0][0])]
        for actual, expected in zip(origins, [0.0, 20.0, 40.0]):
            self.assertAlmostEqual(actual, expected, places=6)
        self.assertEqual(session.dag.active_body_id, source_id)
        self.assertTrue(all(body.backend == "occt" for body_id, body in session.dag.bodies.items() if body_id != source_id))

        diagonal = Session()
        diagonal.apply("pattern_rect", {
            "count_u": 2,
            "count_v": 1,
            "spacing_u": -20,
            "spacing_v": 0,
            "dir_u": [1e308, 1e308, 0],
            "dir_v": [0, 0, 0],
            "result_mode": "separate",
        })
        shifted = sorted(bounds(body)[0] for body_id, body in diagonal.dag.bodies.items() if body_id != diagonal.dag.order[0])
        self.assertEqual(len(shifted), 1)
        self.assertAlmostEqual(shifted[0][0], -20 / math.sqrt(2), places=6)
        self.assertAlmostEqual(shifted[0][1], -20 / math.sqrt(2), places=6)

    def test_seed_only_patterns_and_legacy_missing_mode(self):
        cases = (
            ("pattern_rect", {
                "count_u": 1, "count_v": 1, "spacing_u": 20, "spacing_v": 20,
                "dir_u": [0, 0, 0], "dir_v": [0, 0, 0], "result_mode": "separate",
            }),
            ("pattern_circ", {
                "count": 1, "angle_deg": 360, "axis_origin": [0, 0, 0],
                "axis_dir": [0, 0, 0], "result_mode": "separate",
            }),
            ("pattern_path", {
                "count": 1, "path_start": [0, 0, 0], "path_end": [24, 0, 0],
                "result_mode": "separate",
            }),
        )
        for op, args in cases:
            session = Session()
            source_id = session.dag.active_body_id
            session.apply(op, args)
            self.assertEqual(set(session.dag.bodies), {source_id})
            self.assertAlmostEqual(volume(session), 1000.0, places=6)

        legacy = Session()
        legacy.apply("pattern_rect", {
            "count_u": 3, "count_v": 1, "spacing_u": 20, "spacing_v": 20,
        })
        definitions = legacy.dag.to_list()
        definitions[-1]["params"].pop("result_mode")
        legacy.dag.load_definitions(definitions)
        self.assertEqual(len(legacy.dag.bodies), 1)
        self.assertAlmostEqual(volume(legacy), 3000.0, places=6)

    def test_circular_full_signed_and_partial_spans(self):
        for span in (360, -360):
            session = Session()
            source_id = session.dag.active_body_id
            session.edit(source_id, {"origin": [10, -5, 0]})
            session.apply("pattern_circ", {
                "count": 4,
                "angle_deg": span,
                "axis_origin": [0, 0, 0],
                "axis_dir": [0, 0, 1],
                "result_mode": "separate",
            })
            self.assertEqual(len(session.dag.bodies), 4)
            self.assertAlmostEqual(volume(session), 4000.0, places=6)
            self.assertEqual(set(body_origins(session)), {
                (15.0, 0.0, 5.0), (0.0, 15.0, 5.0), (-15.0, 0.0, 5.0), (0.0, -15.0, 5.0),
            })
            self.assertEqual(len(copies(session, source_id)), 3)

        partial = Session()
        source_id = partial.dag.active_body_id
        partial.edit(source_id, {"origin": [10, -5, 0]})
        partial.apply("pattern_circ", {
            "count": 3,
            "angle_deg": 180,
            "axis_origin": [0, 0, 0],
            "axis_dir": [0, 0, 1],
            "result_mode": "separate",
        })
        self.assertEqual(len(partial.dag.bodies), 3)
        self.assertAlmostEqual(volume(partial), 3000.0, places=6)
        self.assertEqual(set(body_origins(partial)), {(15.0, 0.0, 5.0), (0.0, 15.0, 5.0), (-15.0, 0.0, 5.0)})

        negative_partial = Session()
        negative_source = negative_partial.dag.active_body_id
        negative_partial.edit(negative_source, {"origin": [10, -5, 0]})
        negative_partial.apply("pattern_circ", {
            "count": 3,
            "angle_deg": -180,
            "axis_origin": [0, 0, 0],
            "axis_dir": [0, 0, 1],
            "result_mode": "separate",
        })
        self.assertEqual(set(body_origins(negative_partial)), {(15.0, 0.0, 5.0), (0.0, -15.0, 5.0), (-15.0, 0.0, 5.0)})

        non_axis = Session()
        non_axis.edit(non_axis.dag.active_body_id, {"origin": [10, 0, 0]})
        non_axis.apply("pattern_circ", {
            "count": 3,
            "angle_deg": 120,
            "axis_origin": [0, 0, 0],
            "axis_dir": [1, 1, 1],
            "result_mode": "separate",
        })
        center = (15.0, 5.0, 5.0)
        expected_centers = {
            tuple(round(value, 6) for value in center),
            tuple(round(value, 6) for value in rotate_about_origin(center, (1, 1, 1), 60)),
            tuple(round(value, 6) for value in rotate_about_origin(center, (1, 1, 1), 120)),
        }
        self.assertEqual(set(body_origins(non_axis)), expected_centers)
        self.assertAlmostEqual(volume(non_axis), 3000.0, places=6)

    def test_straight_path_keeps_source_and_uses_offsets_from_path_start(self):
        session = Session()
        source_id = session.dag.active_body_id
        session.apply("pattern_path", {
            "count": 3,
            "path_start": [0, 0, 0],
            "path_end": [24, 0, 0],
            "result_mode": "separate",
        })
        self.assertEqual(len(session.dag.bodies), 3)
        self.assertAlmostEqual(volume(session), 3000.0, places=6)
        boxes = sorted(bounds(body) for body in session.dag.bodies.values())
        for box, expected in zip(boxes, [0.0, 12.0, 24.0]):
            self.assertAlmostEqual(box[0][0], expected, places=6)
        for lo, hi in boxes:
            for i in range(3):
                self.assertAlmostEqual(hi[i] - lo[i], 10.0, places=6)
        self.assertEqual(session.dag.active_body_id, source_id)

        offset = Session()
        source_id = offset.dag.active_body_id
        offset.edit(source_id, {"origin": [5, 0, 0]})
        offset.apply("pattern_path", {
            "count": 3,
            "path_start": [10, 0, 0],
            "path_end": [34, 0, 0],
            "result_mode": "separate",
        })
        offset_origins = sorted(bounds(body)[0][0] for body in offset.dag.bodies.values())
        for actual, expected in zip(offset_origins, [5.0, 17.0, 29.0]):
            self.assertAlmostEqual(actual, expected, places=6)

    def test_mirror_active_body_modes_and_arbitrary_plane(self):
        session = Session()
        source_id = session.dag.active_body_id
        session.edit(source_id, {"origin": [2, 0, 0]})
        session.apply("box", {"origin": [50, 0, 0], "new_body": True})
        unrelated_id = session.dag.active_body_id
        unrelated_before = bounds(session.dag.bodies[unrelated_id])
        session.select_body(source_id)
        session.apply("mirror", {
            "point": [0, 0, 0],
            "normal": [1, 0, 0],
            "result_mode": "separate",
            "keep_original": True,
        })
        self.assertEqual(len(session.dag.bodies), 3)
        self.assertAlmostEqual(volume(session), 3000.0, places=6)
        assert_bounds_close(self, bounds(session.dag.bodies[source_id]), ((2.0, 0.0, 0.0), (12.0, 10.0, 10.0)))
        reflected_id = next(iter(copies(session, source_id) - {unrelated_id}))
        assert_bounds_close(self, bounds(session.dag.bodies[reflected_id]), ((-12.0, 0.0, 0.0), (-2.0, 10.0, 10.0)))
        self.assertEqual(bounds(session.dag.bodies[unrelated_id]), unrelated_before)
        self.assertEqual(session.dag.active_body_id, source_id)
        self.assertEqual(session.dag.bodies[reflected_id].backend, "occt")

        oblique = Session()
        oblique_source = oblique.dag.active_body_id
        oblique.edit(oblique_source, {"origin": [2, 0, 0]})
        oblique.apply("mirror", {
            "point": [0, 0, 0],
            "normal": [1, 1, 0],
            "result_mode": "separate",
            "keep_original": True,
        })
        reflected = next(iter(copies(oblique, oblique_source)))
        reflected_bounds = bounds(oblique.dag.bodies[reflected])
        self.assertAlmostEqual(reflected_bounds[0][0], -10.0, places=6)
        self.assertAlmostEqual(reflected_bounds[0][1], -12.0, places=6)
        self.assertAlmostEqual(reflected_bounds[1][0], 0.0, places=6)
        self.assertAlmostEqual(reflected_bounds[1][1], -2.0, places=6)
        self.assertAlmostEqual(oblique.dag.bodies[reflected].volume(), 1000.0, places=6)

        reflected_only = Session()
        reflected_only.edit(reflected_only.dag.active_body_id, {"origin": [2, 0, 0]})
        reflected_only.apply("mirror", {
            "point": [0, 0, 0], "normal": [1, 0, 0],
            "result_mode": "separate", "keep_original": True,
        })
        mirror_node_id = reflected_only.dag.order[-1]
        self.assertEqual(len(reflected_only.dag.bodies), 2)
        self.assertAlmostEqual(volume(reflected_only), 2000.0, places=6)
        reflected_only.edit(mirror_node_id, {"keep_original": False})
        self.assertEqual(len(reflected_only.dag.bodies), 1)
        assert_bounds_close(self, bounds(next(iter(reflected_only.dag.bodies.values()))), ((-12.0, 0.0, 0.0), (-2.0, 10.0, 10.0)))

        fused = Session()
        fused.edit(fused.dag.active_body_id, {"origin": [2, 0, 0]})
        fused.apply("mirror", {
            "point": [0, 0, 0], "normal": [1, 2, 3],
            "result_mode": "fused", "keep_original": True,
        })
        self.assertEqual(len(fused.dag.bodies), 1)
        self.assertAlmostEqual(volume(fused), 2000.0, places=6)

    def test_deterministic_copy_ids_survive_edit_undo_redo_and_reopen(self):
        session = Session()
        source_id = session.dag.active_body_id
        session.apply("pattern_path", {
            "count": 3, "path_start": [0, 0, 0], "path_end": [24, 0, 0],
            "result_mode": "separate",
        })
        pattern_node_id = session.dag.order[-1]
        initial_ids = copies(session, source_id)
        moved_id = sorted(initial_ids)[0]
        initial_bounds = bounds(session.dag.bodies[moved_id])
        session.select_body(moved_id)
        session.apply("translate", {"offset": [0, 5, 0]})
        moved_bounds = bounds(session.dag.bodies[moved_id])
        self.assertAlmostEqual(moved_bounds[0][1], initial_bounds[0][1] + 5.0, places=6)
        session.edit(pattern_node_id, {"count": 4})
        edited_ids = copies(session, source_id)
        self.assertEqual(len(edited_ids), 3)
        self.assertTrue(initial_ids.issubset(edited_ids))
        selected_id = session.dag.active_body_id
        document = session.save_document()
        reopened = Session()
        reopened.load_document(document)
        self.assertEqual(set(reopened.dag.bodies), set(session.dag.bodies))
        self.assertEqual(reopened.dag.active_body_id, selected_id)

        undo = Session()
        source_id = undo.dag.active_body_id
        undo.apply("pattern_rect", {
            "count_u": 3, "count_v": 1, "spacing_u": 20, "spacing_v": 1,
            "dir_u": [1, 0, 0], "dir_v": [0, 1, 0], "result_mode": "separate",
        })
        ids_before_undo = copies(undo, source_id)
        undo.undo()
        self.assertEqual(set(undo.dag.bodies), {source_id})
        undo.redo()
        self.assertEqual(copies(undo, source_id), ids_before_undo)

    def test_rejections_are_transactional_and_assembly_blocks_operations(self):
        session = Session()
        cases = (
            ("pattern_rect", {"count_u": True}),
            ("pattern_rect", {"count_u": 2.5}),
            ("pattern_rect", {"count_u": "unknown_count"}),
            ("pattern_rect", {"count_u": 11, "count_v": 10}),
            ("pattern_rect", {"spacing_u": float("inf")}),
            ("pattern_rect", {"count_u": 2, "dir_u": [0, 0, 0]}),
            ("pattern_circ", {"angle_deg": 0}),
            ("pattern_circ", {"angle_deg": 361}),
            ("pattern_circ", {"axis_dir": [0, 0, 0]}),
            ("pattern_path", {"path_end": [0, 0, 0]}),
            ("pattern_path", {"path_start": [float("nan"), 0, 0]}),
            ("pattern_path", {"path_start": [-1e308, 0, 0], "path_end": [1e308, 0, 0]}),
            ("mirror", {"normal": [0, 0, 0]}),
            ("mirror", {"point": [float("inf"), 0, 0]}),
            ("mirror", {"result_mode": "fused", "keep_original": False}),
        )
        for op, overrides in cases:
            args = {
                "pattern_rect": {
                    "count_u": 3, "count_v": 1, "spacing_u": 20, "spacing_v": 10,
                    "dir_u": [1, 0, 0], "dir_v": [0, 1, 0], "result_mode": "separate",
                },
                "pattern_circ": {
                    "count": 4, "angle_deg": 360, "axis_origin": [0, 0, 0],
                    "axis_dir": [0, 0, 1], "result_mode": "separate",
                },
                "pattern_path": {
                    "count": 3, "path_start": [0, 0, 0], "path_end": [24, 0, 0],
                    "result_mode": "separate",
                },
                "mirror": {
                    "point": [0, 0, 0], "normal": [1, 0, 0],
                    "result_mode": "separate", "keep_original": True,
                },
            }[op]
            args = {**args, **overrides}
            before = session.save_document()
            stacks = (len(session.undo_stack), len(session.redo_stack))
            with self.subTest(op=op, overrides=overrides), self.assertRaises(HistoryReplayError):
                session.apply(op, args)
            self.assertEqual(session.save_document(), before)
            self.assertEqual((len(session.undo_stack), len(session.redo_stack)), stacks)

        empty = Session()
        empty.dag.load_definitions([], None)
        with self.assertRaises(HistoryReplayError):
            empty.apply("mirror", {"result_mode": "separate"})

        assembled = Session()
        assembled.assembly_action("revolute")
        for op in ("mirror", "pattern_rect", "pattern_circ", "pattern_path"):
            with self.subTest(assembly_op=op), self.assertRaisesRegex(HistoryReplayError, "assembly"):
                assembled.apply(op)


class SolidPatternHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original_session = viewer.SESSION
        viewer.SESSION = Session()

        class QuietHandler(viewer.Handler):
            def log_message(self, *args):
                pass

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)
        viewer.SESSION = cls.original_session

    def post(self, path: str, payload: dict) -> dict:
        request = Request(
            self.base_url + path,
            data=json.dumps(payload, allow_nan=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_apply_and_edit_pattern_path_over_http(self):
        response = self.post("/api/session/apply", {
            "op": "pattern_path",
            "args": {
                "count": 3, "path_start": [0, 0, 0], "path_end": [24, 0, 0],
                "result_mode": "separate",
            },
        })
        self.assertTrue(response["ok"], response.get("error"))
        self.assertEqual(len(response["bodies"]), 3)
        node_id = response["history"][-1]["id"]
        edited = self.post("/api/session/edit", {"id": node_id, "params": {"count": 4}})
        self.assertTrue(edited["ok"], edited.get("error"))
        self.assertEqual(len(edited["bodies"]), 4)
        self.assertTrue(all(body["op"] == "pattern_path" for body in edited["bodies"] if body["id"].startswith("copy-")))

    def test_controls_module_uses_a_served_static_url(self):
        with urlopen(self.base_url + "/", timeout=5) as response:
            html = response.read().decode("utf-8")
        self.assertIn('from "/static/solid-pattern-controls.js"', html)
        with urlopen(self.base_url + "/static/solid-pattern-controls.js", timeout=5) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Content-Type"], viewer.STATIC_MIME_TYPES[".js"])
            script = response.read().decode("utf-8")
        self.assertIn("export function createSolidPatternController", script)


if __name__ == "__main__":
    unittest.main()
