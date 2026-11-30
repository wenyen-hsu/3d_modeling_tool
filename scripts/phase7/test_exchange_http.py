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
from types import ModuleType, SimpleNamespace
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

    def test_sweep_presets_replay_save_open_and_reject_undefined_radius(self):
        self.session.dag.reset()
        for preset in ("L", "straight", "U", "zigzag", "round_elbow"):
            with self.subTest(preset=preset):
                status, created = self.request("/api/session/apply", {"op": "sweep", "args": {"preset": preset}})
                self.assertEqual(status, 200, created)
                node = created["history"][-1]
                self.assertEqual(node["params"]["preset"], preset)
                self.assertNotIn("radius", node["params"])
                status, replayed = self.request("/api/session/edit", {"id": node["id"], "params": node["params"]})
                self.assertEqual(status, 200, replayed)
                self.assertFalse(replayed.get("failed_at"), replayed)
                status, saved = self.request("/api/session/save", {})
                self.assertEqual(status, 200, saved)
                saved_session = json.loads(Path(saved["session_path"]).read_text(encoding="utf-8"))
                status, opened = self.request("/api/session/open", {"session": saved_session})
                self.assertEqual(status, 200, opened)
                reopened = next(item for item in opened["history"] if item["id"] == node["id"])
                self.assertEqual(reopened["params"], node["params"])
                self.assertNotIn("radius", reopened["params"])

        node_id = self.session.dag.order[-1]
        node = self.session.dag.nodes[node_id]
        invalid = dict(node.params)
        invalid["radius"] = "undefined"
        status, rejected = self.request("/api/session/edit", {"id": node_id, "params": invalid})
        self.assertEqual(status, 400, rejected)
        self.assertIn("undefined sketch parameter 'undefined'", rejected["error"])

    def test_sweep_explicit_null_radius_survives_replay_and_both_saved_formats(self):
        self.session.dag.reset()
        status, created = self.request("/api/session/apply", {"op": "sweep", "args": {"preset": "L", "radius": None}})
        self.assertEqual(status, 200, created)
        node = created["history"][-1]
        self.assertIn("radius", node["params"])
        self.assertIsNone(node["params"]["radius"])
        status, replayed = self.request("/api/session/edit", {"id": node["id"], "params": node["params"]})
        self.assertEqual(status, 200, replayed)
        self.assertFalse(replayed.get("failed_at"), replayed)

        status, saved = self.request("/api/session/save", {})
        self.assertEqual(status, 200, saved)
        saved_session = json.loads(Path(saved["session_path"]).read_text(encoding="utf-8"))
        status, opened = self.request("/api/session/open", {"session": saved_session})
        self.assertEqual(status, 200, opened)
        session_node = next(item for item in opened["history"] if item["id"] == node["id"])
        self.assertIsNone(session_node["params"]["radius"])

        status, document = self.request("/api/document/save", {})
        self.assertEqual(status, 200, document)
        document_node = next(item for item in document["history"] if item["id"] == node["id"])
        self.assertIsNone(document_node["params"]["radius"])
        status, reopened = self.request("/api/document/open", {"document": document})
        self.assertEqual(status, 200, reopened)
        document_open_node = next(item for item in reopened["history"] if item["id"] == node["id"])
        self.assertIsNone(document_open_node["params"]["radius"])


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

    def test_usd_export_includes_actual_size_and_sha256(self):
        path = self.root / "assembly.usda"
        path.write_bytes(b"replace this destination")
        status, response = self.request("/api/export", {
            "format": "usd", "path": str(path), "roundtrip": True,
        })
        self.assertEqual(status, 200, response)
        exported = path.read_bytes()
        digest = hashlib.sha256(exported).hexdigest()
        self.assertTrue(response["reopened"])
        self.assertGreater(response["prim_count"], 0)
        self.assertEqual(response["path"], str(path))
        self.assertEqual(response["bytes"], len(exported))
        self.assertEqual(response["size"], len(exported))
        self.assertEqual(response["sha256"], digest)
        self.assertEqual(response["export"]["size"], len(exported))
        self.assertEqual(response["export"]["sha256"], digest)

    def test_usd_metadata_failure_preserves_existing_destination(self):
        path = self.root / "assembly.usda"
        original = b"preserve this destination"
        path.write_bytes(original)

        hash_observations = []
        real_sha256 = hashlib.sha256

        def fail_hash(*args, **kwargs):
            temporary_files = sorted(self.root.glob(".assembly.*.usda"))
            if args or kwargs or not temporary_files:
                return real_sha256(*args, **kwargs)
            hash_observations.append([(item, item.read_bytes()) for item in temporary_files])
            raise OSError("metadata hash failed")

        with patch("viewer.hashlib.sha256", side_effect=fail_hash):
            status, response = self.request("/api/export", {
                "format": "usd", "path": str(path), "roundtrip": False,
            })
        self.assertEqual(status, 400, response)
        self.assertEqual(len(hash_observations), 1, response)
        self.assertEqual(len(hash_observations[0]), 1)
        self.assertGreater(len(hash_observations[0][0][1]), 0)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(list(self.root.glob(".assembly.*.usda")), [])

    def test_usd_roundtrip_failure_preserves_existing_destination(self):
        path = self.root / "assembly.usda"
        original = b"preserve this destination"
        path.write_bytes(original)

        class InvalidRoundtripAssembly:
            def export_usd(self, destination):
                destination.write_bytes(b"#usda 1.0\n")
                return {"path": str(destination), "format": "usd", "bytes": destination.stat().st_size}

        fake_pxr = ModuleType("pxr")
        fake_pxr.Usd = SimpleNamespace(Stage=SimpleNamespace(Open=lambda _path: None))
        with patch.object(self.session, "assembly", InvalidRoundtripAssembly()), patch.dict(sys.modules, {"pxr": fake_pxr}):
            status, response = self.request("/api/export", {
                "format": "usd", "path": str(path), "roundtrip": True,
            })
        self.assertEqual(status, 400, response)
        self.assertIn("USD stage failed to reopen", response["error"])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(list(self.root.glob(".assembly.*.usda")), [])

    def test_default_export_routes_and_explicit_relative_path(self):
        default_root = self.root / "Application Support" / "3D Modeling Tool" / "exports"
        explicit_root = self.root / "bundle-exports"

        def export_step(_session, path, _scope):
            return {"format": "step", "path": str(path)}

        def export_body(_session, path, format, **_kwargs):
            return {"format": format, "path": str(path)}

        class ExportAssembly:
            def export_usd(self, destination):
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(b"#usda 1.0\n")
                return {"format": "usd", "bytes": destination.stat().st_size}

        with patch.object(viewer, "DEFAULT_EXPORTS_DIR", default_root), \
             patch.object(viewer, "DEFAULT_STEP_PATH", default_root / "part.step"), \
             patch.object(viewer, "DEFAULT_STL_PATH", default_root / "part.stl"), \
             patch.object(viewer, "DEFAULT_USD_PATH", default_root / "assembly.usda"), \
             patch.object(viewer, "EXPORTS_DIR", explicit_root), \
             patch.object(viewer._exchange, "export_step", side_effect=export_step), \
             patch.object(viewer._exchange, "export_body", side_effect=export_body), \
             patch.object(viewer._joints, "demo_revolute", return_value=ExportAssembly()):
            for format, destination in (
                ("step", default_root / "part.step"),
                ("stl", default_root / "part.stl"),
                ("usd", default_root / "assembly.usda"),
                ("obj", default_root / "part.obj"),
            ):
                with self.subTest(format=format):
                    status, response = self.request("/api/export", {"format": format, "roundtrip": False})
                    self.assertEqual(status, 200, response)
                    self.assertEqual(response["path"], str(destination))

            status, response = self.request("/api/export", {
                "format": "step", "path": "explicit.step", "roundtrip": False,
            })
            self.assertEqual(status, 200, response)
            self.assertEqual(response["path"], str(explicit_root / "explicit.step"))

    def test_owner_session_default_save_open_routes_use_document_user_data(self):
        self.session.document_backup_path = self.root / "Application Support" / "3D Modeling Tool" / "last-saved-document.cadworkbench.json"
        destination = self.session.document_backup_path.parent / "sessions" / "session.json"
        status, saved = self.request("/api/session/save", {})
        self.assertEqual(status, 200, saved)
        self.assertEqual(saved["session_path"], str(destination))
        self.assertTrue(destination.is_file())
        status, opened = self.request("/api/session/open", {})
        self.assertEqual(status, 200, opened)
        self.assertTrue(opened["session_opened"])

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
