from __future__ import annotations

import copy
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "scripts/phase1")]

import viewer
from test_hole_thread import section_groove_roots, selected_surface


class ReplayCacheTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.environment = patch.dict(os.environ, {"CADWORKBENCH_CACHE_DIR": self.directory.name, "CADWORKBENCH_REPLAY_CACHE": "1"})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def modeled_document(self):
        session = viewer.Session()
        session.apply("cylinder", {"radius": 5, "height": 10})
        face_id, point, _ = selected_surface(session.dag.body, "cylinder")
        session.select("face", face_id, session.dag.active_body_id, point)
        session.apply("thread", {"designation": "M10x1.5", "fit_class": "6g", "mode": "modeled", "full_length": False, "length": 6, "offset": 1})
        return session, session.save_document()

    def test_cache_equals_recompute_including_native_section(self):
        original, document = self.modeled_document()
        viewer.Session().load_document(copy.deepcopy(document))
        cached = viewer.Session()
        with patch.object(viewer._hist, "run_node", side_effect=AssertionError("cache miss")):
            cached.load_document(copy.deepcopy(document))
        self.assertEqual(cached.save_document(), document)
        self.assertEqual(cached.dag.body.face_count(), original.dag.body.face_count())
        self.assertAlmostEqual(cached.dag.body.volume(), original.dag.body.volume(), places=9)
        self.assertEqual(cached.dag.mesh, json.loads(json.dumps(original.dag.mesh)))
        for angle in (0, math.pi / 2):
            expected = section_groove_roots(original.dag.body, angle, False, 1, 7)
            actual = section_groove_roots(cached.dag.body, angle, False, 1, 7)
            self.assertEqual(len(actual), len(expected))
            self.assertGreaterEqual(len(actual), 3)
            for (z, radius), (expected_z, expected_radius) in zip(actual, expected):
                self.assertAlmostEqual(z, expected_z, places=9)
                self.assertAlmostEqual(radius, expected_radius, places=9)
                self.assertAlmostEqual(radius * 2, 8.1597, delta=2e-4)
            for left, right in zip(actual, actual[1:]):
                self.assertAlmostEqual(right[0] - left[0], 1.5, delta=2e-5)

    def test_upstream_edit_recomputes_and_invalidates_saved_history(self):
        session, document = self.modeled_document()
        viewer.Session().load_document(document)
        before = session.dag.body.volume()
        cylinder_id = session.dag.order[0]
        with patch.object(viewer._hist, "run_node", wraps=viewer._hist.run_node) as run:
            session.edit(cylinder_id, {"height": 12})
            self.assertTrue(any(call.args[1].op == "thread" for call in run.call_args_list))
        self.assertAlmostEqual(session.dag.body.volume() - before, math.pi * 25 * 2, delta=2e-4)
        changed = session.save_document()
        reopened = viewer.Session()
        with patch.object(viewer._hist, "run_node", wraps=viewer._hist.run_node) as run:
            reopened.load_document(changed)
            self.assertTrue(any(call.args[1].op == "thread" for call in run.call_args_list))
        self.assertAlmostEqual(reopened.dag.body.volume(), session.dag.body.volume(), places=9)
        with self.assertRaisesRegex(viewer.HistoryReplayError, "thread length is outside"):
            reopened.edit(cylinder_id, {"height": 5})
        self.assertEqual(reopened.save_document(), changed)

    def test_corruption_tampering_and_wrong_key_fall_back(self):
        original, document = self.modeled_document()
        viewer.Session().load_document(document)
        viewer.Session().load_document(viewer.Session().save_document())
        for damage in ("bitflip", "truncated", "swapped"):
            with self.subTest(damage=damage):
                paths = list(Path(self.directory.name).glob("*.cache"))
                self.assertGreaterEqual(len(paths), 2)
                replacements = [path.read_bytes() for path in paths]
                for index, path in enumerate(paths):
                    data = replacements[index]
                    if damage == "bitflip":
                        data = data[:-1] + bytes([data[-1] ^ 1])
                    elif damage == "truncated":
                        data = b"corrupt"
                    else:
                        data = replacements[(index + 1) % len(replacements)]
                    path.write_bytes(data)
                restored = viewer.Session()
                with patch.object(viewer._hist, "run_node", wraps=viewer._hist.run_node) as run:
                    restored.load_document(document)
                    self.assertTrue(any(call.args[1].op == "thread" for call in run.call_args_list))
                self.assertAlmostEqual(restored.dag.body.volume(), original.dag.body.volume(), places=9)
                self.assertEqual(restored.save_document(), document)

    def test_empty_legacy_and_unwritable_cache_remain_correct(self):
        empty = viewer.Session().save_document()
        empty["history"] = []
        empty["undo_redo"] = {"version": 1, "undo": [], "redo": []}
        empty.pop("active_body_id", None)
        empty = viewer._encode_document_v2(empty)[0]
        target = viewer.Session()
        target.load_document(empty)
        self.assertFalse(target.dag.bodies)
        original, document = self.modeled_document()
        blocker = Path(self.directory.name) / "not-a-directory"
        blocker.write_text("blocked")
        with patch.dict(os.environ, {"CADWORKBENCH_CACHE_DIR": str(blocker)}):
            restored = viewer.Session()
            restored.load_document(document)
        self.assertAlmostEqual(restored.dag.body.volume(), original.dag.body.volume(), places=9)
        self.assertEqual(restored.save_document(), document)
        legacy = copy.deepcopy(document)
        legacy["version"] = 1
        legacy.pop("integrity")
        restored.load_document(legacy)
        self.assertAlmostEqual(restored.dag.body.volume(), original.dag.body.volume(), places=9)
        cache = viewer._hist._replay_cache
        with patch.object(cache.os, "replace", side_effect=PermissionError("read-only cache")), patch.object(Path, "unlink", side_effect=PermissionError("read-only cache")):
            cache.store(original.dag, cache.key_for(original.dag))

    def test_cached_ten_feature_http_open_under_five_seconds(self):
        data = (ROOT / "scripts/phase1/fixtures/thread-open-ten-feature.cadworkbench.json").read_bytes()
        document = json.loads(data)
        self.assertEqual(len(document["history"]), 10)
        warm = viewer.Session()
        warm.load_document(document)
        server = ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with patch.object(viewer, "SESSION", viewer.Session()), patch.object(viewer._hist, "run_node", side_effect=AssertionError("cached Open recomputed")):
                request = Request(f"http://127.0.0.1:{server.server_port}/api/document/import", data=data, headers={"Content-Type": "application/json"})
                start = time.perf_counter()
                with urlopen(request, timeout=20) as response:
                    result = json.loads(response.read())
                elapsed = time.perf_counter() - start
                self.assertTrue(result["ok"])
                self.assertLess(elapsed, 5.0)
                self.assertEqual(viewer.SESSION.save_document(), warm.save_document())
                for bid, body in warm.dag.bodies.items():
                    self.assertEqual(viewer.SESSION.dag.bodies[bid].face_count(), body.face_count())
                    self.assertAlmostEqual(viewer.SESSION.dag.bodies[bid].volume(), body.volume(), places=9)
                print(f"CACHED TEN-FEATURE HTTP OPEN {elapsed:.6f}s (<5s)", flush=True)
        finally:
            server.shutdown()
            server.server_close()
            worker.join()


if __name__ == "__main__":
    unittest.main()
