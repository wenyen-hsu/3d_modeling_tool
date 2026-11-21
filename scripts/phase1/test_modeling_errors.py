from __future__ import annotations

import copy
import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viewer
from test_general_feature_pattern import bosses, boss_edge_query, rectangular
from test_construction_pattern import native_hash


class ModelingErrorTests(unittest.TestCase):
    def setUp(self):
        self.previous = viewer.SESSION
        viewer.SESSION = viewer.Session()

        class QuietHandler(viewer.Handler):
            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        viewer.SESSION = self.previous

    def post(self, path, data):
        request = Request(f"http://127.0.0.1:{self.server.server_port}{path}", data=json.dumps(data).encode(),
                          headers={"Content-Type": "application/json"})
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def test_feature_instance_metadata_survives_wrapping_and_transactional_edit(self):
        session = viewer.SESSION = bosses(missing=True)
        session.apply("fillet", {"radius": 1, "query": boss_edge_query(session)})
        seed = session.dag.order[-1]
        before_apply = session.save_document()
        status, payload = self.post("/api/session/apply", {"op": "pattern_feature", "args": rectangular(seed)})
        self.assertEqual(status, 400)
        self.assertEqual(payload["code"], "feature_pattern_rejected")
        self.assertEqual(payload["params"]["instance"], 3)
        self.assertEqual(payload["params"]["feature_type"], "fillet")
        self.assertEqual(session.save_document(), before_apply)
        session.apply("pattern_feature", rectangular(seed, count_v=1))
        node = session.dag.order[-1]
        session.select("face", 0)
        document = copy.deepcopy(session.save_document())
        selection = copy.deepcopy(session.dag.selection)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session.document_backup_path = root / "backup.json"
            session.save_document_to_backup()
            backup = session.document_backup_path.read_bytes()
            before = native_hash(session.dag.body, root / "saved.brep")
            status, payload = self.post("/api/session/edit", {"id": node, "params": {"count_v": 2}})
            self.assertEqual(status, 400)
            self.assertRegex(payload["error"], r"feature pattern instance 3 \(fillet\): edge fingerprint")
            self.assertEqual(payload["code"], "feature_pattern_rejected")
            self.assertEqual(payload["params"], {"operation": "pattern_feature", "reason_code": "edge_fingerprint_stale",
                "instance": 3, "feature_type": "fillet", "node_id": node, "edit_node_id": node})
            self.assertEqual(session.save_document(), document)
            self.assertEqual(session.dag.selection, selection)
            self.assertEqual(session.document_backup_path.read_bytes(), backup)
            self.assertEqual(native_hash(session.dag.body, root / "after.brep"), before)

    def test_construction_and_region_apply_edit_errors_have_codes_and_keep_english(self):
        session = viewer.SESSION
        for args, reason in (({"count": 0}, "invalid_count"), ({"direction": [0, 0, 0]}, "invalid_direction"),
                             ({"spacing": float("inf")}, "invalid_number")):
            status, payload = self.post("/api/session/apply", {"op": "pattern_construction", "args": args})
            self.assertEqual(status, 400)
            self.assertEqual(payload["code"], "construction_pattern_rejected")
            self.assertEqual(payload["params"]["reason_code"], reason)
            self.assertTrue(payload["error"])
        status, payload = self.post("/api/session/apply", {"op": "pattern_construction"})
        self.assertEqual(status, 200)
        self.assertNotIn("code", payload)
        node = session.dag.order[-1]
        status, payload = self.post("/api/session/edit", {"id": node, "params": {"count": 1.5}})
        self.assertEqual(payload["params"]["edit_node_id"], node)
        self.assertEqual(payload["params"]["reason_code"], "invalid_count")
        session.apply("sketch")
        status, payload = self.post("/api/session/apply", {"op": "sketch_extrude", "args": {"region_ids": []}})
        self.assertEqual(status, 400)
        self.assertEqual(payload["code"], "sketch_region_rejected")
        self.assertEqual(payload["params"]["reason_code"], "invalid_region_selection")
        session.apply("sketch_extrude")
        node = session.dag.order[-1]
        status, payload = self.post("/api/session/edit", {"id": node, "params": {"region_ids": ["missing"]}})
        self.assertEqual(status, 400)
        self.assertEqual(payload["params"]["edit_node_id"], node)
        self.assertEqual(payload["params"]["reason_code"], "invalid_region_selection")
        sk = viewer._hist._sketch.empty_sketch()
        viewer._hist._sketch.add_line(sk, [0, 0], [1, 0])
        session.apply("sketch", sk)
        summary = session.payload()["sketch"]
        self.assertEqual(summary["region_error_code"], "sketch_region_rejected")
        self.assertEqual(summary["region_error_params"]["reason_code"], "open_profile")
        status, payload = self.post("/api/session/apply", {"op": "sketch_extrude"})
        self.assertEqual(payload["params"]["reason_code"], "open_profile")

    def test_arc_and_banking_structured_rejections(self):
        session = viewer.SESSION
        session.apply('box')
        session.apply('sketch', viewer._hist._sketch.empty_sketch())
        status, payload = self.post('/api/sketch', {'action': 'arc', 'mode': 'center_start_end', 'points': [[0, 0], [5, 0], [0, 5]], 'id': 'arc'})
        self.assertEqual(status, 200)
        self.assertEqual(payload['sketch']['arcs']['arc']['circle'], [0, 0, 5])
        before = session.save_document()
        status, payload = self.post('/api/sketch', {'action': 'update_arc', 'id': 'arc', 'points': [[0, 0], [1, 1], [2, 2]], 'node_id': session.dag.sketch_node_id()})
        self.assertEqual(status, 400)
        self.assertEqual(payload['params']['editor'], 'sketch_arc')
        self.assertEqual(payload['params']['edit_node_id'], session.dag.sketch_node_id())
        for points in ([], [[0, 0], [1, 1], [2, 2]]):
            status, payload = self.post('/api/sketch', {'action': 'arc', 'points': points})
            self.assertEqual(status, 400)
            self.assertEqual(payload['code'], 'sketch_arc_rejected')
            self.assertEqual(payload['params']['reason_code'], 'invalid_arc')
            self.assertTrue(payload['error'])
            self.assertEqual(session.save_document(), before)
        for op, args in (('pattern_path', {}), ('pattern_construction', {'layout': 'path'})):
            status, payload = self.post('/api/session/apply', {'op': op, 'args': {**args, 'orientation': 'path_direction', 'banking': 'fixed_up', 'up_vector': [1, 0, 0]}})
            self.assertEqual(status, 400)
            self.assertEqual(payload['params']['reason_code'], 'invalid_banking')
            self.assertEqual(session.save_document(), before)
        session.apply('pattern_path', {'orientation': 'path_direction'})
        node = session.dag.order[-1]
        status, payload = self.post('/api/session/edit', {'id': node, 'params': {'bank_deg': float('inf')}})
        self.assertEqual(status, 400)
        self.assertEqual(payload['code'], 'path_pattern_rejected')
        self.assertEqual(payload['params']['reason_code'], 'invalid_number')
        self.assertEqual(payload['params']['edit_node_id'], node)

    def test_unknown_and_malformed_requests_keep_legacy_error_fallback(self):
        for data in ({"op": "not_an_operation"}, {"op": []}, []):
            status, payload = self.post("/api/session/apply", data)
            self.assertEqual(status, 400)
            self.assertFalse(payload["ok"])
            self.assertTrue(payload["error"])
            self.assertNotIn("code", payload)
        viewer.SESSION.apply("sketch")
        status, payload = self.post("/api/sketch", {"action": "pattern_rect", "params": {"entities": [], "count_u": 0}})
        self.assertEqual(status, 400)
        self.assertEqual(payload["code"], "sketch_pattern_rejected")


if __name__ == "__main__":
    unittest.main()
