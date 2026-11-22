from __future__ import annotations

import base64
from concurrent.futures import Future
import copy
import gzip
import hashlib
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "scripts/phase1")]
import viewer


class GeometryVerificationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.environment = patch.dict(os.environ, {"CADWORKBENCH_CACHE_DIR": self.directory.name, "CADWORKBENCH_REPLAY_CACHE": "1"})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def cylinder(self, radius=3):
        source = viewer.Session(document_backup_path=Path(self.directory.name) / "backup.json")
        source.apply("cylinder", {"radius": radius, "height": 8})
        return source, source.save_document(include_replay=True)

    def forge(self, source, donor):
        document = copy.deepcopy(source)
        document["replay_artifact"]["data"] = donor["replay_artifact"]["data"]
        data = document["replay_artifact"]["data"]
        document["replay_artifact"]["sha256"] = hashlib.sha256(data.encode()).hexdigest()
        return viewer._encode_document_v2(document)[0]

    def assert_final(self, target, expected):
        self.assertEqual(target.wait_for_geometry_verification()["status"], "verified")
        actual = target.payload()
        self.assertAlmostEqual(target.dag.body.volume(), expected.dag.body.volume(), places=9)
        self.assertEqual(target.dag.body.face_count(), expected.dag.body.face_count())
        self.assertEqual(actual["physical"], expected.payload()["physical"])
        self.assertEqual(actual["bodies"], expected.payload()["bodies"])
        self.assertEqual(json.loads(json.dumps(target.dag.works.as_dict())), json.loads(json.dumps(expected.dag.works.as_dict())))

    def test_forged_native_body_and_recomputed_hashes_replace_geometry_and_mass(self):
        expected, document = self.cylinder()
        _, donor = self.cylinder(5)
        document = self.forge(document, donor)
        target = viewer.Session()
        initial = target.load_document(document)
        self.assertEqual(initial["geometry_verification"]["status"], "unverified")
        self.assertIsNone(initial["volume"])
        self.assertFalse(initial["physical"]["part"]["available"])
        self.assert_final(target, expected)
        self.assertTrue(target.geometry_verification_status()["replaced"])
        replay = viewer.HistoryDAG()
        replay.load_definitions(viewer._history_definitions(expected.dag), use_cache=False)
        self.assertEqual(target.dag.body_meshes, replay.body_meshes)
        self.assertAlmostEqual(target.dag.body.volume(), replay.body.volume(), places=9)
        self.assertEqual(target.geometry_verification_status()["notice_key"], "geometry_replaced")

    def test_spawn_worker_replays_matching_mismatched_and_invalid_history(self):
        source, _ = self.cylinder()
        definitions = viewer._history_definitions(source.dag)
        state = viewer._hist._replay_cache._state_for(source.dag)
        verification = viewer._geometry_verification
        with patch.object(verification, "_pool", None):
            try:
                result = verification.submit(definitions, state, source.dag.active_body_id).result(timeout=60)
                self.assertEqual(verification._pool._mp_context.get_start_method(), "spawn")
                self.assertTrue(result["ok"])
                self.assertTrue(result["matches"])
                mismatch = copy.deepcopy(state)
                mismatch["body_meshes"] = {}
                result = verification.submit(definitions, mismatch, source.dag.active_body_id).result(timeout=60)
                self.assertTrue(result["ok"])
                self.assertFalse(result["matches"])
                invalid = copy.deepcopy(definitions)
                invalid[0]["params"]["radius"] = -3
                result = verification.submit(invalid, state, source.dag.active_body_id).result(timeout=60)
                self.assertFalse(result["ok"])
                self.assertTrue(result["error"])
            finally:
                if verification._pool is not None:
                    verification._pool.shutdown(wait=True)

    def test_different_history_embed_with_valid_hashes_replays_safely(self):
        expected, document = self.cylinder()
        _, donor = self.cylinder(5)
        document["replay_artifact"] = donor["replay_artifact"]
        target = viewer.Session()
        target.load_document(document)
        self.assert_final(target, expected)
        self.assertEqual(target.geometry_verification_status()["notice_key"], "geometry_replayed")

    def test_direct_base_feature_save_opens_through_spawn_replay(self):
        source = viewer.Session()
        source.apply("box", {"length": 4, "width": 4, "height": 4, "origin": [12, 0, 0]})
        source.change_modeling_mode("direct")
        source.change_modeling_mode("create_base_feature", source.dag.active_body_id)
        self.assertEqual([node["op"] for node in source.payload()["history"]], ["base_feature"])
        document = source.save_document(include_replay=True)
        verification = viewer._geometry_verification
        with patch.object(verification, "_pool", None), patch.dict(os.environ, {"CADWORKBENCH_REPLAY_CACHE": "0"}):
            try:
                target = viewer.Session()
                self.assertEqual(target.load_document(document)["geometry_verification"]["status"], "unverified")
                self.assert_final(target, source)
                self.assertEqual(verification._pool._mp_context.get_start_method(), "spawn")
                self.assertAlmostEqual(target.dag.body.volume(), 64, places=9)
                self.assertEqual(target.dag.modeling_mode, "parametric")
                self.assertTrue(target.geometry_verification_status()["replaced"])
                self.assertEqual(target.set_document_name("Base Feature reopened")["document"]["name"], "Base Feature reopened")
            finally:
                if verification._pool is not None:
                    verification._pool.shutdown(wait=True)

    def test_failed_history_replay_rejects_atomically_and_restores_previous_document(self):
        _, document = self.cylinder()
        document["history"][0]["params"]["radius"] = -3
        graph = viewer.HistoryDAG()
        graph.load_definitions(document["history"], validate_only=True)
        document["replay_artifact"]["key"] = viewer._hist._replay_cache.key_for(graph, portable=True)
        document = viewer._encode_document_v2(document)[0]
        target = viewer.Session()
        baseline, physical = target.save_document(), target.payload()["physical"]
        target.load_document(document)
        status = target.wait_for_geometry_verification()
        self.assertEqual(status["status"], "rejected")
        self.assertEqual(status["notice_key"], "geometry_rejected")
        self.assertEqual(target.save_document(), baseline)
        self.assertEqual(target.payload()["physical"], physical)
        self.assertFalse(list(Path(self.directory.name).glob("*.cache")))

    def test_pending_operations_are_transactional_noops_and_save_export_succeed_after(self):
        expected, document = self.cylinder()
        _, donor = self.cylinder(5)
        document = self.forge(document, donor)
        target = viewer.Session(document_backup_path=Path(self.directory.name) / "last.json")
        backup = target.save_document_to_backup()
        existing_cache = {path.name: path.read_bytes() for path in Path(self.directory.name).glob("*.cache")}
        held = Future()
        submitted = []
        def hold(*args):
            submitted.extend(args)
            return held
        with patch.object(viewer._geometry_verification, "submit", side_effect=hold):
            target.load_document(document)
        initial = target.payload()
        node = target.dag.order[-1]
        operations = [
            lambda: target.apply("cylinder", {"radius": 4, "height": 9}),
            lambda: target.edit(node, {"height": 9}), target.undo, target.redo, target.replay,
            target.reset, lambda: target.select_body(node), lambda: target.set_document_name("changed"),
            lambda: target.set_material({"name": "custom", "density_kg_m3": 123}),
            target.save_document, target.save_document_to_backup, target.mcp_snapshot,
            lambda: target.load_document(document), target.recover_document,
            lambda: target.sketch_action({}), lambda: target.assembly_action({}), target.clear_assembly,
        ]
        for operation in operations:
            with self.subTest(operation=operation), self.assertRaises(viewer.DocumentError) as failure:
                operation()
            self.assertEqual(failure.exception.code, "geometry_verifying")
            self.assertEqual(failure.exception.status, 423)
            self.assertEqual(target.payload(), initial)
            self.assertEqual(target.document_backup_path.read_bytes(), backup)
        self.assertEqual({path.name: path.read_bytes() for path in Path(self.directory.name).glob("*.cache")}, existing_cache)
        server = ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.object(viewer, "SESSION", target):
                for path, data in (("/api/document/save", b"{}"), ("/api/mcp/snapshot", None), ("/api/session/undo", b"{}")):
                    with self.assertRaises(HTTPError) as failure:
                        urlopen(Request(f"http://127.0.0.1:{server.server_port}" + path, data=data), timeout=10)
                    self.assertEqual(failure.exception.code, 423)
                    self.assertEqual(json.loads(failure.exception.read())["code"], "geometry_verifying")
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
        held.set_result(viewer._geometry_verification.verify_history(*submitted))
        self.assert_final(target, expected)
        saved = json.loads(target.save_document_to_backup())
        state = json.loads(gzip.decompress(base64.b64decode(saved["replay_artifact"]["data"])))
        self.assertAlmostEqual(next(iter(state["body_meshes"].values()))["volume"], expected.dag.body.volume(), places=9)
        self.assertTrue(target.mcp_snapshot())
        target.edit(node, {"height": 9})
        target.undo()
        target.redo()
        target.apply("cylinder", {"radius": 2, "height": 5})

    def test_forged_embed_never_populates_cache_before_verification(self):
        expected, document = self.cylinder()
        _, donor = self.cylinder(5)
        target = viewer.Session()
        held = Future()
        with patch.object(viewer._geometry_verification, "submit", return_value=held):
            target.load_document(self.forge(document, donor))
        self.assertFalse(list(Path(self.directory.name).glob("*.cache")))
        held.set_result(viewer._geometry_verification.verify_history(viewer._history_definitions(target.dag), viewer._hist._replay_cache._state_for(target.dag), None))
        self.assert_final(target, expected)
        logical = expected.save_document()
        with patch.object(viewer._hist, "run_node", side_effect=AssertionError("verified cache not used")):
            target.load_document(logical)
        self.assert_final(target, expected)

    def test_mesh_comparison_notice_tolerance_and_exact_topology(self):
        close = viewer._geometry_verification._close
        self.assertTrue(close({}, {}))
        self.assertTrue(close({"positions": [1.0], "indices": [0], "faces": 1, "volume": 10.0}, {"positions": [1.0 + 1e-10], "indices": [0], "faces": 1, "volume": 10.0}))
        self.assertFalse(close({"positions": [1.0]}, {"positions": [1.0 + 1e-8]}))
        self.assertFalse(close({"indices": [1]}, {"indices": [0]}))
        self.assertFalse(close({"faces": 2}, {"faces": 1}))
        self.assertFalse(close({"volume": 10.0}, {"volume": 11.0}))
        self.assertFalse(close({"positions": [float("nan")]}, {"positions": [1.0]}))
        self.assertFalse(close(None, {}))

    def test_honest_ten_feature_three_http_opens_install_replay_without_notice(self):
        source = viewer.Session()
        legacy = json.loads((ROOT / "scripts/phase1/fixtures/thread-open-ten-feature.cadworkbench.json").read_bytes())
        with patch.dict(os.environ, {"CADWORKBENCH_REPLAY_CACHE": "0"}):
            source.load_document(legacy)
            saved = json.dumps(source.save_document(include_replay=True)).encode()
        server = ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        target = viewer.Session()
        try:
            with patch.object(viewer, "SESSION", target), patch.dict(os.environ, {"CADWORKBENCH_REPLAY_CACHE": "0"}):
                for run in range(1, 4):
                    start = time.perf_counter()
                    with urlopen(Request(f"http://127.0.0.1:{server.server_port}/api/document/import", data=saved, headers={"Content-Type": "application/json"}), timeout=20) as response:
                        initial = json.loads(response.read())
                    opened = time.perf_counter() - start
                    original = target.dag
                    original_bodies = dict(original.bodies)
                    self.assertEqual(initial["geometry_verification"]["status"], "unverified")
                    self.assertLess(opened, 4)
                    status = target.wait_for_geometry_verification()
                    verified = time.perf_counter() - start
                    self.assertEqual(status["status"], "verified")
                    self.assertIsNot(target.dag, original)
                    for bid, body in original_bodies.items():
                        self.assertIsNot(target.dag.bodies[bid], body)
                    self.assertTrue(status["replaced"])
                    self.assertFalse(status["mismatch"])
                    self.assertIsNone(status["notice_key"])
                    self.assertEqual(status["source"], "history_replay")
                    self.assert_final(target, source)
                    with urlopen(f"http://127.0.0.1:{server.server_port}/api/document/verification") as response:
                        self.assertEqual(json.loads(response.read())["status"], "verified")
                    print(f"HONEST EMBED RUN {run}: HTTP OPEN {opened:.6f}s (<4s); VERIFIED {verified:.6f}s; BACKGROUND {status['elapsed_seconds']:.6f}s; REPLAY NATIVES INSTALLED; NO NOTICE", flush=True)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()
