import copy
from concurrent.futures import Future
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viewer


CUBE = b"""v 0 0 0
v 1 0 0
v 1 1 0
v 0 1 0
v 0 0 1
v 1 0 1
v 1 1 1
v 0 1 1
f 1 3 2
f 1 4 3
f 5 6 7
f 5 7 8
f 1 2 6
f 1 6 5
f 2 3 7
f 2 7 6
f 3 4 8
f 3 8 7
f 4 1 5
f 4 5 8
"""


class ModelingModeIntegrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        environment = patch.dict(os.environ, {
            "CADWORKBENCH_CACHE_DIR": str(self.root / "cache"), "CADWORKBENCH_REPLAY_CACHE": "1",
        })
        environment.start()
        self.addCleanup(environment.stop)
        self.cache = viewer._hist._replay_cache

    def session(self):
        return viewer.Session(document_backup_path=self.root / "backup.json")

    def measurements(self, session):
        payload = session.payload()
        return json.dumps({"physical": payload["physical"],
                           "bodies": {body["id"]: body["physical"] for body in payload["bodies"]}},
                          sort_keys=True, allow_nan=False).encode()

    def open_final(self, document, *, cache=True):
        target = self.session()
        with patch.dict(os.environ, {"CADWORKBENCH_REPLAY_CACHE": "1" if cache else "0"}):
            target.load_document(document)
            self.assertEqual(target.wait_for_geometry_verification()["status"], "verified")
            if cache and target.dag._local_replay_cache_key is None and self.cache.key_for(target.dag) is not None:
                target = self.session()
                target.load_document(document)
                self.assertEqual(target.wait_for_geometry_verification()["status"], "verified")
        return target

    def assert_rejected_unchanged(self, source, operation, message):
        backup = source.save_document_to_backup()
        document = source._document_bytes(include_replay=True)[1]
        geometry = source.dag._snapshot()
        with self.assertRaisesRegex((viewer.HistoryReplayError, ValueError), message):
            operation()
        self.assertEqual(source._document_bytes(include_replay=True)[1], document)
        self.assertEqual(source.document_backup_path.read_bytes(), backup)
        self.assertEqual(source.dag.to_list(), [geometry["nodes"][nid].as_dict() for nid in geometry["order"]])
        self.assertEqual(source.dag.bodies, geometry["bodies"])
        self.assertEqual(source.dag.mesh_bodies, geometry["mesh_bodies"])

    def test_pending_modes_and_direct_edit_are_http_423_and_atomic(self):
        source = self.session()
        source.change_modeling_mode("direct")
        document = source.save_document(include_replay=True)
        held, submitted = Future(), []

        def hold(*args):
            submitted.extend(args)
            return held

        target = self.session()
        backup = target.save_document_to_backup()
        with patch.object(viewer._geometry_verification, "submit", side_effect=hold):
            initial = target.load_document(document)
        self.assertEqual(initial["geometry_verification"]["status"], "unverified")
        server = ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.object(viewer, "SESSION", target):
                for path, data in (
                    ("/api/session/modeling-mode", {"action": "direct"}),
                    ("/api/session/modeling-mode", {"action": "parametric"}),
                    ("/api/session/modeling-mode", {"action": "create_base_feature", "body_id": target.dag.active_body_id}),
                    ("/api/session/apply", {"op": "translate", "args": {"offset": [1, 0, 0]}}),
                ):
                    with self.subTest(path=path, data=data), self.assertRaises(HTTPError) as failure:
                        urlopen(Request(f"http://127.0.0.1:{server.server_port}" + path,
                                        data=json.dumps(data).encode(),
                                        headers={"Content-Type": "application/json"}), timeout=10)
                    self.assertEqual(failure.exception.code, 423)
                    self.assertEqual(json.loads(failure.exception.read())["code"], "geometry_verifying")
                    self.assertEqual(target.payload(), initial)
                    self.assertEqual(target.document_backup_path.read_bytes(), backup)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
            held.set_result(viewer._geometry_verification.verify_history(*submitted))
            target.wait_for_geometry_verification()

    def test_switch_and_direct_edit_use_new_cache_bindings_and_identical_measurements(self):
        source = self.session()
        source.apply("box", {"length": 3, "width": 4, "height": 5})
        old = self.open_final(source.save_document())
        old_geometry_key = old.dag._local_replay_cache_key
        old_measurement_key = self.cache._measurement_key(old.dag)
        old_entry = self.cache._read_entry(old_measurement_key, ".measurements")
        old_measurements = self.measurements(old)
        source.change_modeling_mode("direct")
        direct = self.open_final(source.save_document())
        self.assertNotEqual(direct.dag._local_replay_cache_key, old_geometry_key)
        self.assertNotEqual(self.cache._measurement_key(direct.dag), old_measurement_key)
        source.apply("translate", {"offset": [7, 0, 0]})
        document = source.save_document()
        fresh = self.open_final(document, cache=False)
        warm = self.open_final(document)
        key = self.cache._measurement_key(warm.dag)
        self.assertNotEqual(warm.dag._local_replay_cache_key, direct.dag._local_replay_cache_key)
        self.assertNotEqual(key, self.cache._measurement_key(direct.dag))
        self.assertNotEqual(self.measurements(fresh), old_measurements)
        self.cache._store_entry(old_entry, key, ".measurements")
        cached = self.session()
        with patch.object(viewer._hist, "run_node", side_effect=AssertionError("local geometry must hit")):
            cached.load_document(document)
            self.assertEqual(cached.wait_for_geometry_verification()["status"], "verified")
        self.assertEqual(self.measurements(cached), self.measurements(fresh))
        self.assertEqual(self.measurements(self.open_final(document)), self.measurements(fresh))

    def test_direct_and_base_feature_portable_verification_and_cached_reopen(self):
        source = self.session()
        for mode in ("direct", "parametric"):
            with self.subTest(mode=mode):
                source.change_modeling_mode(mode)
                document = source.save_document(include_replay=True)
                self.assertIn("replay_artifact", document)
                expected = self.measurements(source)
                with patch.dict(os.environ, {"CADWORKBENCH_CACHE_DIR": str(self.root / mode)}):
                    target = self.session()
                    with patch.object(self.cache, "restore_measurements", side_effect=AssertionError("portable measurements are untrusted")):
                        target.load_document(document)
                        self.assertTrue(target.wait_for_geometry_verification()["status"] == "verified")
                    self.assertEqual(target.dag.modeling_mode, mode)
                    self.assertEqual(self.measurements(target), expected)
                    self.assertTrue(all(body.native_exact for body in target.dag.bodies.values()))
                    cached = self.open_final(document)
                    self.assertTrue(cached.dag._local_replay_cache_key)
                    self.assertEqual(self.measurements(cached), expected)
                    self.assertEqual(len(cached.payload()["history"]), 0 if mode == "direct" else 1)

    def test_mesh_derived_exactness_and_readonly_meshes_survive_snapshots_and_save_open(self):
        source = self.session()
        inserted = source.import_mesh(CUBE, "cube.obj", "mm")["imported_mesh_id"]
        result = source.mesh_operation("convert", {"target_mesh_id": inserted, "method": "prismatic"})
        converted = result["mesh_operation_result"]["solid_body_ids"][0]
        source.select_body(converted)
        self.assertFalse(source.dag.bodies[converted].native_exact)
        meshes = copy.deepcopy(source.dag.mesh_bodies)
        for mode in ("direct", "parametric"):
            with self.subTest(mode=mode):
                source.change_modeling_mode(mode)
                self.assertFalse(source.dag.bodies[converted].native_exact)
                checkpoint = source.dag.checkpoint
                self.assertFalse(next(body for body in checkpoint.params["bodies"] if body["id"] == converted)["native_exact"])
                self.assertTrue(any(body.native_exact for ident, body in source.dag.bodies.items() if ident != converted))
                reopened = self.open_final(source.save_document(include_replay=True), cache=False)
                self.assertFalse(reopened.dag.bodies[converted].native_exact)
                self.assertEqual(reopened.dag.mesh_bodies, meshes)
                self.assertEqual(self.measurements(reopened), self.measurements(source))
                if mode == "direct":
                    self.assert_rejected_unchanged(source,
                        lambda: source.mesh_operation("convert", {"target_mesh_id": inserted, "method": "prismatic"}),
                        "Parametric Modeling Mode")

    def test_mesh_only_document_rejects_atomically(self):
        source = self.session()
        source.dag = viewer.HistoryDAG()
        source.import_mesh(CUBE, "cube.obj", "mm")
        self.assert_rejected_unchanged(source, lambda: source.change_modeling_mode("direct"), "solid body")

    def test_form_body_rejects_atomically(self):
        source = self.session()
        source.apply("form_box")
        self.assert_rejected_unchanged(source, lambda: source.change_modeling_mode("direct"), "Form/T-spline")

    def test_sheet_metal_body_rejects_atomically(self):
        source = self.session()
        source.apply("sm_rule", {"rule": viewer._hist._sheet.sm.default_rule()})
        source.apply("sm_base_flange", {"rule": "Default", "profile": [[0, 0], [10, 0], [10, 10], [0, 10]]})
        self.assert_rejected_unchanged(source, lambda: source.change_modeling_mode("direct"), "sheet-metal")

    def test_surface_body_rejects_atomically(self):
        source = self.session()
        source.apply("surface_patch", {"edges": [[[0, 0, 0], [10, 0, 0]], [[10, 0, 0], [10, 10, 0]],
                                                   [[10, 10, 0], [0, 10, 0]], [[0, 10, 0], [0, 0, 0]]]})
        self.assert_rejected_unchanged(source, lambda: source.change_modeling_mode("direct"), "surface or curve")

    def test_malformed_snapshot_metadata_rejects_without_replacing_document(self):
        source = self.session()
        source.change_modeling_mode("direct")
        for field, value in (("native_exact", "yes"), ("operation", "unknown")):
            document = source.save_document()
            document["history"][0]["params"]["bodies"][0][field] = value
            self.assert_rejected_unchanged(source,
                lambda: source.load_document(viewer._encode_document_v2(document)[0]), "checkpoint")


if __name__ == "__main__":
    unittest.main()
