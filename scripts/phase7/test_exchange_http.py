from __future__ import annotations

import base64
import copy
import hashlib
import http.client
import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase1"))
import viewer
from test_insert import SVG, dxf_bytes, image_bytes


def encoded(raw):
    return base64.b64encode(raw).decode()


class ExchangeHTTPTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.session = viewer.Session(document_backup_path=self.root / "backup.json")
        self.session.apply("box", {"length": 10, "width": 10, "height": 10})
        self.session.save_document_to_backup()
        self.session.select("face", 0)
        self.session_patch = patch.object(viewer, "SESSION", self.session)
        self.session_patch.start()
        self.addCleanup(self.session_patch.stop)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()

    def request(self, route, data, raw=False):
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=10)
        try:
            connection.request("POST", route, body=data if raw else json.dumps(data), headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def state(self):
        return {
            "document": self.session.save_document(),
            "bodies": {key: (body.volume(), body.bounding_box()) for key, body in self.session.dag.bodies.items()},
            "selection": copy.deepcopy(self.session.dag.selection),
            "works": copy.deepcopy(self.session.dag.works.as_dict()),
            "canvases": copy.deepcopy(self.session.payload()["canvases"]),
            "undo": copy.deepcopy(self.session.undo_stack),
            "redo": copy.deepcopy(self.session.redo_stack),
            "backup": hashlib.sha256(self.session.document_backup_path.read_bytes()).hexdigest(),
        }

    def reject(self, route, data):
        before = self.state()
        status, response = self.request(route, data)
        self.assertEqual(status, 400, response)
        self.assertFalse(response["ok"])
        self.assertTrue(response["code"])
        self.assertTrue(response["error"])
        self.assertEqual(self.state(), before)
        return response

    def test_export_all_formats_and_failures(self):
        self.session.insert_svg(SVG)
        sketch = self.session.dag.sketch_node_id()
        before = self.state()
        for format in ("stl", "obj", "3mf", "iges", "usdz", "dxf", "sketch-dxf"):
            with self.subTest(format=format):
                path = self.root / ("export." + format)
                status, response = self.request("/api/export", {"format": format, "path": str(path), "sketch": sketch})
                self.assertEqual(status, 200, response)
                self.assertEqual(response["format"], format)
                self.assertEqual(response["path"], str(path))
                self.assertEqual(response["size"], path.stat().st_size)
                self.assertEqual(response["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
                self.assertIn("ocp_version", response["writer"])
                self.assertEqual(self.state(), before)
                readonly = self.root / "readonly"
                readonly.mkdir(exist_ok=True)
                target = readonly / "target"
                target.write_bytes(b"preserve me")
                readonly.chmod(0o555)
                try:
                    self.reject("/api/export", {"format": format, "path": str(target), "sketch": sketch})
                finally:
                    readonly.chmod(0o755)
                self.assertEqual(target.read_bytes(), b"preserve me")
                self.assertEqual(list(readonly.iterdir()), [target])
        for data in ({}, {"format": "stl", "path": ""}, {"format": "exe", "path": str(self.root / "bad")},
                     {"format": "sketch-dxf", "path": str(self.root / "bad"), "sketch": "missing"}):
            self.reject("/api/export", data)

    def test_vector_endpoints_valid_and_invalid(self):
        for kind, raw in (("svg", SVG), ("dxf", dxf_bytes())):
            with self.subTest(kind=kind):
                status, response = self.request("/api/insert/" + kind, {
                    "content": encoded(raw), "name": "Imported " + kind, "plane": "world-xz",
                })
                self.assertEqual(status, 200, response)
                self.assertTrue(response["ok"])
                self.assertEqual(response["sketch"]["plane"]["name"], "world-xz")
                self.assertEqual(response["history"][-1]["params"]["name"], "Imported " + kind)
                for data in ({}, {"content": "!", "name": "Bad"},
                             {"content": encoded(b"corrupt"), "name": "Bad"},
                             {"content": encoded(raw), "name": "Bad", "plane": "missing"}):
                    self.reject("/api/insert/" + kind, data)
        raw = b'<svg><line x1="0" y1="0" x2="4" y2="0"/></svg>'
        self.reject("/api/insert/svg", {"content": encoded(raw), "name": "Unitless"})
        status, _ = self.request("/api/insert/svg", {"content": encoded(raw), "name": "Scaled", "scale_mm_per_unit": 2})
        self.assertEqual(status, 200)

    def test_canvas_and_calibration_endpoints(self):
        raw = image_bytes()
        status, response = self.request("/api/insert/canvas", {
            "image": encoded(raw), "name": "Canvas", "scale": 0.1, "target": "world-xy",
        })
        self.assertEqual(status, 200, response)
        canvas = response["canvases"][0]
        self.assertEqual(canvas["width_px"], 1000)
        for data in ({}, {"image": "!", "name": "Bad"}, {"image": encoded(b"bad"), "name": "Bad"},
                     {"image": encoded(raw), "name": "Bad", "scale": -1},
                     {"image": encoded(raw), "name": "Bad", "target": {"kind": "plane", "name": "missing"}}):
            self.reject("/api/insert/canvas", data)
        status, response = self.request("/api/canvas/calibrate", {
            "canvas": canvas["id"], "p1": [100, 100], "p2": [500, 100], "distance_mm": 20,
        })
        self.assertEqual(status, 200, response)
        self.assertEqual(response["canvases"][0]["scale_mm_per_px"], 0.05)
        for data in ({}, {"canvas": canvas["id"], "p1": [1, 1], "p2": [1, 1], "distance_mm": 20},
                     {"canvas": canvas["id"], "p1": [1, 1], "p2": [2, 1], "distance_mm": 0}):
            self.reject("/api/canvas/calibrate", data)

    def test_request_validation_limits_and_loopback(self):
        for route in viewer.EXCHANGE_ROUTES:
            with self.subTest(route=route):
                self.reject(route, [])
                for raw in ('{', '{"name":"one","name":"two"}', ''):
                    before = self.state()
                    status, response = self.request(route, raw, raw=True)
                    self.assertEqual(status, 400, response)
                    self.assertFalse(response["ok"])
                    self.assertTrue(response["code"])
                    self.assertEqual(self.state(), before)
                before = self.state()
                connection = http.client.HTTPConnection(*self.server.server_address, timeout=10)
                try:
                    connection.putrequest("POST", route)
                    connection.putheader("Content-Length", str(13 * 1024 * 1024))
                    connection.endheaders()
                    response = connection.getresponse()
                    self.assertEqual(response.status, 400)
                    self.assertFalse(json.loads(response.read())["ok"])
                finally:
                    connection.close()
                self.assertEqual(self.state(), before)
        with patch.object(viewer, "_is_loopback_address", return_value=False):
            self.reject("/api/export", {"format": "obj", "path": str(self.root / "bad.obj")})
        with patch.object(self.session, "insert_svg", return_value={"ok": False, "error": "solver rejected input"}):
            self.reject("/api/insert/svg", {"name": "Rejected.svg", "content": encoded(SVG)})


if __name__ == "__main__":
    unittest.main()
