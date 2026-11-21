from __future__ import annotations

import base64
import copy
import gzip
import hashlib
import json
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
import test_thread_open_cache as cache_tests
from test_hole_thread import section_groove_roots


class PortableRestoreTests(unittest.TestCase):
    setUp = cache_tests.ReplayCacheTests.setUp
    modeled_document = cache_tests.ReplayCacheTests.modeled_document

    @classmethod
    def setUpClass(cls):
        cls.files = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.files.cleanup)
        cls.legacy_bytes = (ROOT / "scripts/phase1/fixtures/thread-open-ten-feature.cadworkbench.json").read_bytes()
        cls.legacy = json.loads(cls.legacy_bytes)
        with patch.dict(os.environ, {"CADWORKBENCH_REPLAY_CACHE": "0"}):
            cls.source = viewer.Session(document_backup_path=Path(cls.files.name) / "saved.json")
            cls.source.load_document(cls.legacy)
            cls.saved_bytes = cls.source.save_document_to_backup()
        cls.saved = json.loads(cls.saved_bytes)
        assert "replay_artifact" in cls.saved

    def test_embedded_equals_replay_including_section(self):
        source, _ = self.modeled_document()
        document = source.save_document(include_replay=True)
        restored = viewer.Session()
        with patch.dict(os.environ, {"CADWORKBENCH_REPLAY_CACHE": "0"}), patch.object(viewer._hist, "run_node", side_effect=AssertionError("embedded Open replayed")):
            restored.load_document(document)
            self.assertEqual(restored.wait_for_geometry_verification()["status"], "verified")
        self.assertEqual(source.save_document(), restored.save_document())
        self.assertEqual(source.dag.mesh, restored.dag.mesh)
        self.assertEqual(source.dag.body.face_count(), restored.dag.body.face_count())
        self.assertAlmostEqual(source.dag.body.volume(), restored.dag.body.volume(), places=9)
        for angle in (0, 1.5707963267948966):
            self.assertEqual(section_groove_roots(source.dag.body, angle, False, 1, 7), section_groove_roots(restored.dag.body, angle, False, 1, 7))
        with patch.object(viewer._hist, "run_node", wraps=viewer._hist.run_node) as run:
            restored.edit(restored.dag.order[0], {"height": 12})
            self.assertTrue(any(call.args[1].op == "thread" for call in run.call_args_list))

    def test_tamper_version_limits_and_correspondence_fall_back(self):
        source, _ = self.modeled_document()
        original = source.save_document(include_replay=True)
        cache = viewer._hist._replay_cache
        for damage in ("digest", "key", "version", "native", "mesh", "oversize", "bomb", "json"):
            document = copy.deepcopy(original)
            artifact = document["replay_artifact"]
            state = json.loads(gzip.decompress(base64.b64decode(artifact["data"])))
            if damage == "digest":
                artifact["sha256"] = "0" * 64
            elif damage == "key":
                artifact["key"] = "0" * 64
            elif damage == "version":
                artifact["version"] = 2
            elif damage in ("native", "mesh"):
                bid = next(iter(state["bodies"]))
                if damage == "native":
                    state["bodies"][bid] = base64.b64encode(b"invalid native body").decode()
                else:
                    state["body_meshes"][bid]["positions"][0] += 1
                artifact["data"] = base64.b64encode(gzip.compress(json.dumps(state).encode())).decode()
            elif damage == "oversize":
                artifact["data"] = "A" * (cache.MAX_EMBED_BYTES + 1)
            elif damage == "bomb":
                artifact["data"] = base64.b64encode(gzip.compress(b" " * (cache.MAX_EMBED_DECODED_BYTES + 1))).decode()
            else:
                artifact["data"] = base64.b64encode(gzip.compress(b"not json")).decode()
            if damage != "digest":
                artifact["sha256"] = hashlib.sha256(artifact["data"].encode()).hexdigest()
            with self.subTest(damage=damage), patch.dict(os.environ, {"CADWORKBENCH_REPLAY_CACHE": "0"}):
                restored = viewer.Session()
                with patch.object(viewer._hist, "run_node", wraps=viewer._hist.run_node) as run:
                    restored.load_document(document)
                    self.assertTrue(any(call.args[1].op == "thread" for call in run.call_args_list))
                self.assertAlmostEqual(source.dag.body.volume(), restored.dag.body.volume(), places=9)

    def test_empty_document_and_failed_lazy_travel_are_transactional(self):
        source, document = self.modeled_document()
        invalid = copy.deepcopy(document["undo_redo"]["undo"][-1])
        invalid[0]["params"]["radius"] = -5
        document["undo_redo"] = {"version": 1, "undo": [invalid], "redo": [invalid]}
        document = viewer._encode_document_v2(document)[0]
        restored = viewer.Session()
        restored.load_document(document)
        baseline = restored.save_document()
        for action in (restored.undo, restored.redo):
            with self.assertRaises(viewer.HistoryReplayError):
                action()
            self.assertEqual(baseline, restored.save_document())
        empty = source.save_document()
        empty["history"] = []
        empty["undo_redo"] = {"version": 1, "undo": [], "redo": []}
        empty.pop("active_body_id", None)
        restored.load_document(viewer._encode_document_v2(empty)[0])
        self.assertNotIn("replay_artifact", restored.save_document(include_replay=True))

    def test_transient_active_body_does_not_pollute_replay_cache(self):
        source = viewer.Session()
        source.apply("cylinder", {"radius": 3, "height": 4})
        first = source.dag.active_body_id
        source.apply("cylinder", {"radius": 3, "height": 4, "origin": [20, 0, 0], "new_body": True})
        canonical = source.dag.active_body_id
        logical = source.save_document()
        self.assertNotIn("active_body_id", logical)
        source.dag.select_body(first)
        embedded = source.save_document(include_replay=True)
        restored = viewer.Session()
        restored.load_document(embedded)
        self.assertEqual(restored.wait_for_geometry_verification()["status"], "verified")
        self.assertEqual(restored.dag.active_body_id, canonical)
        explicit = copy.deepcopy(embedded)
        explicit["active_body_id"] = first
        restored.load_document(viewer._encode_document_v2(explicit)[0])
        self.assertEqual(restored.wait_for_geometry_verification()["status"], "verified")
        self.assertEqual(restored.dag.active_body_id, first)
        with patch.object(viewer._hist, "run_node", side_effect=AssertionError("cache miss")):
            restored.load_document(logical)
        self.assertEqual(restored.dag.active_body_id, canonical)

    def assert_geometry(self, actual, expected):
        self.assertEqual(viewer._history_definitions(actual), viewer._history_definitions(expected))
        self.assertEqual(set(actual.bodies), set(expected.bodies))
        for bid, body in actual.bodies.items():
            self.assertEqual(body.face_count(), expected.bodies[bid].face_count())
            self.assertAlmostEqual(body.volume(), expected.bodies[bid].volume(), places=6)
            self.assertEqual(actual.body_meshes[bid]["thread_callouts"], expected.body_meshes[bid]["thread_callouts"])

    def test_lazy_undo_redo_equals_eager_across_all_24_snapshots(self):
        snapshots = self.legacy["undo_redo"]["undo"]
        self.assertEqual(len(snapshots), 24)
        with patch.dict(os.environ, {"CADWORKBENCH_REPLAY_CACHE": "0"}):
            eager = [viewer._fresh_dag(definitions) for definitions in snapshots] + [self.source.dag]
            restored = viewer.Session()
            with patch.object(viewer._hist, "run_node", side_effect=AssertionError("Open eagerly replayed")):
                restored.load_document(self.saved)
                self.assertEqual(restored.wait_for_geometry_verification()["status"], "verified")
            for expected in reversed(eager[:-1]):
                restored.undo()
                self.assert_geometry(restored.dag, expected)
            for expected in eager[1:]:
                restored.redo()
                self.assert_geometry(restored.dag, expected)
            self.assertEqual(restored.save_document(), self.source.save_document())
        print("LAZY UNDO/REDO: all 24 snapshots match eager replay in both directions", flush=True)

    def test_cold_http_open_without_cache_under_five_seconds(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with patch.dict(os.environ, {"CADWORKBENCH_REPLAY_CACHE": "0"}), patch.object(viewer, "SESSION", viewer.Session()), patch.object(viewer._hist, "run_node", side_effect=AssertionError("cold embedded Open replayed")):
                request = Request(f"http://127.0.0.1:{server.server_port}/api/document/import", data=self.saved_bytes, headers={"Content-Type": "application/json"})
                start = time.perf_counter()
                with urlopen(request, timeout=20) as response:
                    result = json.loads(response.read())
                elapsed = time.perf_counter() - start
                self.assertTrue(result["ok"])
                self.assertLess(elapsed, 5)
                self.assertEqual(viewer.SESSION.wait_for_geometry_verification()["status"], "verified")
                self.assert_geometry(viewer.SESSION.dag, self.source.dag)
                self.assertFalse(list(Path(self.directory.name).iterdir()))
                print(f"COLD EMBEDDED TEN-FEATURE HTTP OPEN {elapsed:.6f}s (<5s); legacy={len(self.legacy_bytes)} bytes saved={len(self.saved_bytes)} bytes", flush=True)
        finally:
            server.shutdown()
            server.server_close()
            worker.join()

    def test_ui_save_after_edit_and_undo_cold_open_under_four_seconds(self):
        source = viewer.Session(document_backup_path=Path(self.directory.name) / "ui-save.json")
        source.load_document(self.saved)
        self.assertEqual(source.wait_for_geometry_verification()["status"], "verified")
        node = source.dag.order[-1]
        source.edit(node, {"length": 5})
        source.undo()
        source.redo()
        self.assertGreaterEqual(len(source.undo_stack), 24)
        server = ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with patch.object(viewer, "SESSION", source):
                with urlopen(Request(f"http://127.0.0.1:{server.server_port}/api/document/save", data=b"{}"), timeout=30) as response:
                    saved = response.read()
            self.assertIn("replay_artifact", json.loads(saved))
            with patch.dict(os.environ, {"CADWORKBENCH_REPLAY_CACHE": "0"}), patch.object(viewer, "SESSION", viewer.Session()), patch.object(viewer._hist, "run_node", side_effect=AssertionError("UI-saved Open replayed")):
                start = time.perf_counter()
                with urlopen(Request(f"http://127.0.0.1:{server.server_port}/api/document/import", data=saved, headers={"Content-Type": "application/json"}), timeout=20) as response:
                    result = json.loads(response.read())
                elapsed = time.perf_counter() - start
                self.assertTrue(result["ok"])
                self.assertLess(elapsed, 4)
                self.assertEqual(viewer.SESSION.wait_for_geometry_verification()["status"], "verified")
                self.assert_geometry(viewer.SESSION.dag, source.dag)
                print(f"UI SAVE AFTER EDIT/UNDO/REDO COLD HTTP OPEN {elapsed:.6f}s (<4s)", flush=True)
        finally:
            server.shutdown()
            server.server_close()
            worker.join()

    def test_parallel_mesh_failure_falls_back_before_cache_store(self):
        document = copy.deepcopy(self.saved)
        artifact = document["replay_artifact"]
        state = json.loads(gzip.decompress(base64.b64decode(artifact["data"])))
        next(iter(state["body_meshes"].values()))["positions"][0] += 1
        artifact["data"] = base64.b64encode(gzip.compress(json.dumps(state).encode())).decode()
        artifact["sha256"] = hashlib.sha256(artifact["data"].encode()).hexdigest()
        source = viewer.Session()
        with patch.object(viewer._hist, "run_node", wraps=viewer._hist.run_node) as run:
            source.load_document(document)
        self.assertGreater(run.call_count, 0)
        self.assert_geometry(source.dag, self.source.dag)
        with patch.object(viewer._hist, "run_node", side_effect=AssertionError("cache miss after fallback")):
            source.load_document(self.legacy)
        self.assert_geometry(source.dag, self.source.dag)


if __name__ == "__main__":
    unittest.main()
