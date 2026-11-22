import copy
import json
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import Future
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viewer


class ReplayCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        environment = patch.dict(os.environ, {
            "CADWORKBENCH_CACHE_DIR": self.directory.name,
            "CADWORKBENCH_REPLAY_CACHE": "1",
        })
        environment.start()
        self.addCleanup(environment.stop)

    def session(self):
        session = viewer.Session(document_backup_path=Path(self.directory.name) / "saved.json")
        session.dag.load_definitions([])
        return session

    def test_authenticated_cache_preserves_exactness_body_operations_and_work_state(self):
        source = self.session()
        source.apply("box", {"length": 3, "width": 4, "height": 5})
        document = source.save_document()
        self.session().load_document(document)
        cached = self.session()
        with patch.object(viewer._hist, "run_node", side_effect=AssertionError("cache miss")):
            cached.load_document(document)
        self.assertTrue(cached.dag.body.native_exact)
        self.assertEqual(cached.dag.body_ops, source.dag.body_ops)
        self.assertEqual(cached.dag.body.kind, "solid")
        self.assertEqual(json.loads(json.dumps(cached.dag.works.as_dict())), json.loads(json.dumps(source.dag.works.as_dict())))
        self.assertEqual(cached.payload()["body_components"], source.payload()["body_components"])
        self.assertEqual(cached.payload()["physical"], source.payload()["physical"])
        self.assertEqual(cached.save_document(), document)

    def test_empty_and_extended_histories_use_authoritative_replay(self):
        empty = self.session()
        self.assertIsNone(viewer._hist._replay_cache.embed(empty.dag))
        restored = self.session()
        restored.load_document(empty.save_document())
        self.assertFalse(restored.dag.bodies)
        for operation in ("surface_patch", "form_box", "sm_rule"):
            with self.subTest(operation=operation):
                source = self.session()
                source.apply("box", {})
                args = {"rule": viewer._hist._sheet.sm.default_rule()} if operation == "sm_rule" else {}
                source.apply(operation, args)
                if operation == "sm_rule":
                    source.apply("sm_base_flange", {"rule": "Default", "profile": [[0, 0], [10, 0], [10, 5], [0, 5]]})
                document = source.save_document(include_replay=True)
                self.assertNotIn("replay_artifact", document)
                restored = self.session()
                restored.load_document(document)
                self.assertEqual(restored.save_document(), source.save_document())
                self.assertEqual(restored.dag.body_ops, source.dag.body_ops)
                self.assertEqual(restored.dag.active_form_id, source.dag.active_form_id)
                self.assertEqual(restored.payload()["sheet_metal"], source.payload()["sheet_metal"])
                self.assertEqual(restored.dag.body.kind, source.dag.body.kind)
                self.assertIs(restored.dag.body.native_exact, source.dag.body.native_exact)

    def pending(self, target):
        source = self.session()
        source.apply("box", {})
        document = source.save_document(include_replay=True)
        future = Future()
        with patch.dict(os.environ, {"CADWORKBENCH_REPLAY_CACHE": "0"}), patch.object(viewer._geometry_verification, "submit", return_value=future), patch.object(viewer.Session, "_measure_part", side_effect=AssertionError("unverified body measured")):
            initial = target.load_document(document)
        self.assertEqual(initial["geometry_verification"]["status"], "unverified")
        self.assertIsNone(initial["volume"])
        for scope in ("part", "model", "assembly"):
            self.assertFalse(initial["physical"][scope]["available"])
        for body in initial["bodies"]:
            self.assertFalse(body["physical"]["available"])
        return source, future

    def test_replay_install_preserves_native_metadata_and_unavailable_model_measurements(self):
        target = self.session()
        source, future = self.pending(target)
        result = viewer._geometry_verification.verify_history(
            viewer._history_definitions(target.dag), viewer._hist._replay_cache._state_for(target.dag), None,
        )
        future.set_result(result)
        self.assertEqual(target.wait_for_geometry_verification()["status"], "verified")
        self.assertTrue(target.dag.body.native_exact)
        self.assertEqual(target.dag.body_ops, source.dag.body_ops)
        self.assertEqual(target.payload()["physical"], source.payload()["physical"])

    def test_failed_verification_restores_link_identity_selection_and_backup(self):
        target = self.session()
        target.apply("cylinder", {"radius": 2, "height": 5})
        target.link_source_id = "a" * 32
        baseline = target.save_document()
        backup = target.save_document_to_backup()
        dag = target.dag
        selection = copy.deepcopy(target.selection_filter_payload())
        _, future = self.pending(target)
        future.set_result({"ok": False, "error": "replay failed"})
        self.assertEqual(target.wait_for_geometry_verification()["status"], "rejected")
        self.assertIs(target.dag, dag)
        self.assertEqual(target.link_source_id, "a" * 32)
        self.assertEqual(target.save_document(), baseline)
        self.assertEqual(target.document_backup_path.read_bytes(), backup)
        self.assertEqual(target.selection_filter_payload(), selection)

    def test_pending_step_and_parameter_exports_report_locked_without_mutation(self):
        target = self.session()
        _, future = self.pending(target)
        initial = target.payload()
        server = ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.object(viewer, "SESSION", target):
                for route in ("/api/step/export", "/api/parameters"):
                    with self.subTest(route=route), self.assertRaises(HTTPError) as failure:
                        urlopen(f"http://127.0.0.1:{server.server_port}{route}", timeout=10)
                    self.assertEqual(failure.exception.code, 423)
                    self.assertEqual(json.loads(failure.exception.read())["code"], "geometry_verifying")
                    self.assertEqual(target.payload(), initial)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
            future.set_result({"ok": False, "error": "cancelled"})
            target.wait_for_geometry_verification()


if __name__ == "__main__":
    unittest.main()
