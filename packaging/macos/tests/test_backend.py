from __future__ import annotations

import io
import json
import os
import runpy
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import backend
from backend import _render_root_html, _write_ready_file, offline_import_map, resolve_vendor_file


class BackendPackagingTests(unittest.TestCase):
    def test_frozen_child_dispatch_precedes_argparse_and_server_imports(self) -> None:
        arguments = [
            ["--multiprocessing-fork", "tracker_fd=13", "pipe_handle=21"],
            ["-B", "-S", "-I", "-c", "from multiprocessing.resource_tracker import main;main(12)"],
        ]
        original_import = __import__

        def guarded_import(name, *args, **kwargs):
            self.assertNotIn(name, ("argparse", "http.server", "platform", "zipfile"))
            return original_import(name, *args, **kwargs)

        for argv in arguments:
            with self.subTest(argv=argv):
                with mock.patch.object(sys, "argv", [backend.__file__, *argv]), \
                     mock.patch.object(backend.multiprocessing, "freeze_support", side_effect=SystemExit(0)) as support, \
                     mock.patch("builtins.__import__", side_effect=guarded_import):
                    with self.assertRaises(SystemExit) as exited:
                        runpy.run_path(backend.__file__, run_name="__main__")
                self.assertEqual(exited.exception.code, 0)
                support.assert_called_once_with()

    def test_normal_entrypoint_continues_to_help_after_freeze_support(self) -> None:
        with mock.patch.object(sys, "argv", [backend.__file__, "--help"]), \
             mock.patch.object(backend.multiprocessing, "freeze_support") as support, \
             redirect_stdout(io.StringIO()) as output:
            with self.assertRaises(SystemExit) as exited:
                runpy.run_path(backend.__file__, run_name="__main__")
        self.assertEqual(exited.exception.code, 0)
        support.assert_called_once_with()
        self.assertIn("--ready-file", output.getvalue())

    def test_import_map_uses_only_bundled_three_assets(self) -> None:
        html = (
            '"three": "https://cdn.jsdelivr.net/npm/three@0.170.0/build/three.module.js", '
            '"three/addons/": "https://cdn.jsdelivr.net/npm/three@0.170.0/examples/jsm/"'
        )
        rewritten = offline_import_map(html)
        self.assertIn('"three": "/vendor/three/build/three.module.js"', rewritten)
        self.assertIn('"three/addons/": "/vendor/three/examples/jsm/"', rewritten)
        self.assertNotIn("cdn.jsdelivr.net", rewritten)

    def test_import_map_rejects_unexpected_upstream_version(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "expected Three.js 0.170.0"):
            offline_import_map("no import map")

    def test_root_uses_viewer_optional_module_injection_before_offline_rewrite(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            static = Path(temporary)
            template = (
                '<script type="importmap">{"imports":{"three": "https://cdn.jsdelivr.net/npm/three@0.170.0/build/three.module.js",'
                '"three/addons/": "https://cdn.jsdelivr.net/npm/three@0.170.0/examples/jsm/"}}</script>'
                '<div id="help-panel-host"></div><div id="assistant-panel-host"></div>'
                '<!-- workbench-modules -->'
            )
            (static / "index.html").write_text(template, encoding="utf-8")
            for filename in ("guide.js", "assistant.js"):
                (static / filename).write_text("void 0;", encoding="utf-8")

            def inject(html: str, static_root: Path) -> str:
                self.assertEqual(static_root, static)
                self.assertIn("cdn.jsdelivr.net", html)
                self.assertTrue((static_root / "guide.js").is_file())
                self.assertTrue((static_root / "assistant.js").is_file())
                return html.replace(
                    "<!-- workbench-modules -->",
                    '<script defer src="/guide.js"></script>'
                    '<script defer src="/assistant.js"></script>',
                )

            viewer = SimpleNamespace(STATIC=static, _inject_optional_modules=inject)
            rendered = _render_root_html(viewer)

            self.assertIn('<script defer src="/guide.js"></script>', rendered)
            self.assertIn('<script defer src="/assistant.js"></script>', rendered)
            self.assertIn('id="help-panel-host"', rendered)
            self.assertIn('id="assistant-panel-host"', rendered)
            self.assertIn('"three": "/vendor/three/build/three.module.js"', rendered)
            self.assertIn('"three/addons/": "/vendor/three/examples/jsm/"', rendered)
            self.assertNotIn("cdn.jsdelivr.net", rendered)
            self.assertNotIn("workbench-modules", rendered)

    def test_root_falls_back_when_baseline_viewer_has_no_injection_helper(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            static = Path(temporary)
            template = (
                '"three": "https://cdn.jsdelivr.net/npm/three@0.170.0/build/three.module.js", '
                '"three/addons/": "https://cdn.jsdelivr.net/npm/three@0.170.0/examples/jsm/"'
            )
            (static / "index.html").write_text(template, encoding="utf-8")

            rendered = _render_root_html(SimpleNamespace(STATIC=static))

            self.assertIn('"three": "/vendor/three/build/three.module.js"', rendered)
            self.assertIn('"three/addons/": "/vendor/three/examples/jsm/"', rendered)
            self.assertNotIn("cdn.jsdelivr.net", rendered)

    def test_vendor_path_resolves_existing_file_and_rejects_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            vendor = Path(temporary)
            asset = vendor / "three" / "build" / "three.module.js"
            asset.parent.mkdir(parents=True)
            asset.write_text("three", encoding="utf-8")
            self.assertEqual(
                resolve_vendor_file(vendor, "/vendor/three/build/three.module.js"),
                asset.resolve(),
            )
            self.assertIsNone(resolve_vendor_file(vendor, "/vendor/../outside.js"))
            self.assertIsNone(resolve_vendor_file(vendor, "/vendor/missing.js"))

    def test_readiness_file_is_atomic_loopback_handshake(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            ready_file = Path(temporary) / "ready.json"
            _write_ready_file(ready_file, 49152)
            self.assertEqual(json.loads(ready_file.read_text(encoding="utf-8")), {
                "host": "127.0.0.1",
                "port": 49152,
            })
            self.assertEqual(list(Path(temporary).iterdir()), [ready_file])

    def test_connection_file_is_private_and_has_a_unique_run_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            connection_file = Path(temporary) / "connection.json"
            run_id = backend._write_connection_file(connection_file, 49152)
            payload = json.loads(connection_file.read_text(encoding="utf-8"))

            self.assertEqual(payload["host"], "127.0.0.1")
            self.assertEqual(payload["port"], 49152)
            self.assertEqual(payload["pid"], os.getpid())
            self.assertEqual(payload["run_id"], run_id)
            self.assertEqual(stat.S_IMODE(connection_file.stat().st_mode), 0o600)
            self.assertEqual(list(Path(temporary).iterdir()), [connection_file])

    def test_connection_cleanup_only_removes_its_own_run(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            connection_file = Path(temporary) / "connection.json"
            old_run = backend._write_connection_file(connection_file, 49152)
            current_run = backend._write_connection_file(connection_file, 49153)

            self.assertNotEqual(old_run, current_run)
            self.assertFalse(backend._remove_connection_file(connection_file, old_run))
            self.assertTrue(connection_file.exists())
            self.assertTrue(backend._remove_connection_file(connection_file, current_run))
            self.assertFalse(connection_file.exists())

    def test_missing_connection_state_requires_the_app_to_be_started(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            connection_file = Path(temporary) / "connection.json"
            with self.assertRaisesRegex(RuntimeError, "app is not running"):
                backend._read_connection_port(connection_file)

    def test_malformed_connection_state_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            connection_file = Path(temporary) / "connection.json"
            connection_file.write_text("{", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "unreadable or invalid"):
                backend._read_connection_port(connection_file)

    def test_connection_state_rejects_invalid_fields(self) -> None:
        invalid_states = (
            ({"host": "localhost"}, "host must be 127.0.0.1"),
            ({"port": True}, "invalid port"),
            ({"port": 65536}, "invalid port"),
            ({"pid": 0}, "invalid backend PID"),
            ({"run_id": ""}, "no run identity"),
        )
        with tempfile.TemporaryDirectory() as temporary:
            connection_file = Path(temporary) / "connection.json"
            for changes, message in invalid_states:
                with self.subTest(changes=changes):
                    payload = {
                        "host": "127.0.0.1",
                        "port": 49152,
                        "pid": os.getpid(),
                        "run_id": "test-run",
                    }
                    payload.update(changes)
                    connection_file.write_text(json.dumps(payload), encoding="utf-8")
                    with self.assertRaisesRegex(RuntimeError, message):
                        backend._read_connection_port(connection_file)

    def test_stale_connection_state_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            connection_file = Path(temporary) / "connection.json"
            connection_file.write_text(
                json.dumps({
                    "host": "127.0.0.1",
                    "port": 49152,
                    "pid": 12345,
                    "run_id": "stale-run",
                }),
                encoding="utf-8",
            )
            with mock.patch.object(backend, "_pid_is_live", return_value=False):
                with self.assertRaisesRegex(RuntimeError, "backend is not running"):
                    backend._read_connection_port(connection_file)

    def test_mcp_without_app_reports_error_without_starting_viewer(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            project_root = Path(temporary)
            connection_file = project_root / "connection.json"
            stderr = io.StringIO()
            stdout = io.StringIO()
            with (
                mock.patch.object(
                    backend,
                    "_roots",
                    return_value=(project_root, project_root / "vendor", None),
                ),
                mock.patch.object(backend, "_connection_file", return_value=connection_file),
                mock.patch.object(
                    backend,
                    "_load_viewer",
                    side_effect=AssertionError("MCP mode must not import the viewer"),
                ),
                redirect_stderr(stderr),
                redirect_stdout(stdout),
            ):
                result = backend.main(["--mcp"])

            self.assertNotEqual(result, 0)
            self.assertIn("start 3D Modeling Tool before connecting", stderr.getvalue())
            self.assertEqual(stdout.getvalue(), "")

    def test_mcp_explicit_port_bypasses_discovery_and_viewer_import(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            project_root = Path(temporary)
            bridge_dir = project_root / "scripts" / "mcp"
            bridge_dir.mkdir(parents=True)
            result_file = bridge_dir / "args.txt"
            (bridge_dir / "server.py").write_text(
                "from pathlib import Path\n"
                "def main(argv=None):\n"
                "    Path(__file__).with_name('args.txt').write_text(repr(argv))\n"
                "    return 0\n",
                encoding="utf-8",
            )
            stdout = io.StringIO()
            with (
                mock.patch.object(
                    backend,
                    "_roots",
                    return_value=(project_root, project_root / "vendor", None),
                ),
                mock.patch.object(
                    backend,
                    "_connection_file",
                    side_effect=AssertionError("explicit --port must bypass discovery"),
                ),
                mock.patch.object(
                    backend,
                    "_load_viewer",
                    side_effect=AssertionError("MCP mode must not import the viewer"),
                ),
                redirect_stdout(stdout),
            ):
                result = backend.main(["--mcp", "--port", "54321"])

            self.assertEqual(result, 0)
            self.assertEqual(result_file.read_text(encoding="utf-8"), "['--port', '54321']")
            self.assertEqual(stdout.getvalue(), "")

    def test_mcp_uses_live_connection_port_without_importing_viewer(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            project_root = Path(temporary)
            bridge_dir = project_root / "scripts" / "mcp"
            bridge_dir.mkdir(parents=True)
            result_file = bridge_dir / "args.txt"
            (bridge_dir / "server.py").write_text(
                "from pathlib import Path\n"
                "def main(argv=None):\n"
                "    Path(__file__).with_name('args.txt').write_text(repr(argv))\n"
                "    return 0\n",
                encoding="utf-8",
            )
            connection_file = project_root / "connection.json"
            backend._write_connection_file(connection_file, 54322)
            stdout = io.StringIO()
            with (
                mock.patch.object(
                    backend,
                    "_roots",
                    return_value=(project_root, project_root / "vendor", None),
                ),
                mock.patch.object(backend, "_connection_file", return_value=connection_file),
                mock.patch.object(
                    backend,
                    "_load_viewer",
                    side_effect=AssertionError("MCP mode must not import the viewer"),
                ),
                redirect_stdout(stdout),
            ):
                result = backend.main(["--mcp"])

            self.assertEqual(result, 0)
            self.assertEqual(result_file.read_text(encoding="utf-8"), "['--port', '54322']")
            self.assertEqual(stdout.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
