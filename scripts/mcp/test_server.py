from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

sys.path.insert(0, str(Path(__file__).resolve().parent))
import server as mcp_server

ROOT = Path(__file__).resolve().parents[2]
VIEWER = ROOT / "scripts" / "phase1" / "viewer.py"
MCP_SERVER = ROOT / "scripts" / "mcp" / "server.py"


def _free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def _http_json(port: int, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    import http.client

    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        encoded = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"} if encoded is not None else {}
        connection.request(method, path, body=encoded, headers=headers)
        response = connection.getresponse()
        raw = response.read(8 * 1024 * 1024)
        if not raw:
            return response.status, {}
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            payload = {"raw": raw.decode("utf-8", errors="replace")}
        return response.status, payload
    finally:
        connection.close()


def _start_viewer(host: str) -> tuple[subprocess.Popen, int]:
    port = _free_port(host)
    process = subprocess.Popen(
        [sys.executable, str(VIEWER), "--host", host, "--port", str(port), "--no-open"],
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"viewer exited during startup with status {process.returncode}")
        try:
            status, _ = _http_json(port, "GET", "/api/mcp/snapshot")
            if status in (200, 403):
                return process, port
        except (OSError, ValueError):
            time.sleep(0.1)
    process.terminate()
    process.wait(timeout=5)
    raise RuntimeError("viewer did not become ready")


def _stop_process(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _result_data(result) -> dict:
    if result.isError:
        raise AssertionError(result.content[0].text if result.content else "MCP tool failed")
    return json.loads(result.content[0].text)


@asynccontextmanager
async def _mcp_session(port: int):
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(MCP_SERVER), "--port", str(port)],
    )
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            yield session


class _BackendServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler):
        super().__init__(address, handler)
        self.mode = "valid"
        self.requests: list[tuple[str, str]] = []


class _BackendHandler(BaseHTTPRequestHandler):
    def log_message(self, _format: str, *_args) -> None:
        return

    def do_GET(self) -> None:
        self.server.requests.append((self.command, self.path))
        if self.server.mode == "redirect":
            self.send_response(302)
            self.send_header("Location", "https://example.invalid/redirect-target")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.server.mode == "oversized":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(mcp_server.MAX_BACKEND_BYTES + 1))
            self.end_headers()
            return
        if self.server.mode == "malformed":
            body = b"{not-json"
        else:
            body = json.dumps(
                {
                    "document": {},
                    "model": {},
                    "history": [],
                    "work_features": {},
                    "physical": {},
                    "assembly": None,
                }
            ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class BackendSafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.backend = _BackendServer(("127.0.0.1", 0), _BackendHandler)
        cls.port = int(cls.backend.server_address[1])
        cls.thread = threading.Thread(target=cls.backend.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.backend.shutdown()
        cls.backend.server_close()
        cls.thread.join(timeout=5)

    def setUp(self) -> None:
        self.backend.requests.clear()

    def test_malformed_and_oversized_backend_responses_are_rejected(self) -> None:
        for mode, message in (
            ("malformed", "invalid JSON"),
            ("oversized", "exceeds the 4 MiB response limit"),
        ):
            with self.subTest(mode=mode):
                self.backend.mode = mode
                with self.assertRaisesRegex(mcp_server.SnapshotError, message):
                    mcp_server._fetch_snapshot(self.port)

    def test_fixed_loopback_get_ignores_proxy_environment_and_never_follows_redirects(self) -> None:
        self.backend.mode = "redirect"
        with mock.patch.dict(
            os.environ,
            {
                "HTTP_PROXY": "http://192.0.2.1:9",
                "HTTPS_PROXY": "http://192.0.2.1:9",
                "http_proxy": "http://192.0.2.1:9",
                "https_proxy": "http://192.0.2.1:9",
            },
        ):
            with self.assertRaisesRegex(mcp_server.SnapshotError, "HTTP 302"):
                mcp_server._fetch_snapshot(self.port)
        self.assertEqual(self.backend.requests, [("GET", "/api/mcp/snapshot")])

    def test_output_limit_and_cli_reject_remote_configuration(self) -> None:
        result = mcp_server._tool_result({"data": "x" * mcp_server.MAX_TOOL_OUTPUT_BYTES})
        self.assertTrue(result.isError)
        self.assertIn("1 MiB", result.content[0].text)
        for options in (
            ["--url", "http://example.invalid"],
            ["--host", "0.0.0.0"],
        ):
            with self.subTest(options=options):
                cli = subprocess.run(
                    [sys.executable, str(MCP_SERVER), *options],
                    cwd=ROOT,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=10,
                    check=False,
                )
                self.assertNotEqual(cli.returncode, 0)
                self.assertEqual(cli.stdout, b"")
                self.assertIn(b"unrecognized arguments", cli.stderr)


class ViewerMCPTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.viewer, cls.port = _start_viewer("127.0.0.1")

    @classmethod
    def tearDownClass(cls) -> None:
        _stop_process(cls.viewer)

    def setUp(self) -> None:
        status, _ = _http_json(self.port, "POST", "/api/session/reset", {})
        self.assertEqual(status, 200)
        for op, args in (
            ("box", {"origin": [0, 0, 0], "length": 10, "width": 10, "height": 10}),
            ("translate", {"offset": [1, 0, 0]}),
        ):
            status, _ = _http_json(self.port, "POST", "/api/session/apply", {"op": op, "args": args})
            self.assertEqual(status, 200)
        status, _ = _http_json(
            self.port,
            "POST",
            "/api/assembly",
            {"action": "capture_component", "id": "base", "name": "Base"},
        )
        self.assertEqual(status, 200)
        for op, args in (
            ("box", {"origin": [12, 0, 0], "length": 4, "width": 4, "height": 4}),
            ("translate", {"offset": [1, 0, 0]}),
        ):
            status, _ = _http_json(self.port, "POST", "/api/session/apply", {"op": op, "args": args})
            self.assertEqual(status, 200)
        status, _ = _http_json(
            self.port,
            "POST",
            "/api/assembly",
            {
                "action": "capture_component",
                "id": "arm",
                "name": "Arm",
                "parent": "base",
                "kind": "revolute",
                "joint_id": "hinge",
            },
        )
        self.assertEqual(status, 200)

    async def test_real_protocol_queries_are_annotated_paginated_and_read_only(self) -> None:
        status, mcp_snapshot = _http_json(self.port, "GET", "/api/mcp/snapshot")
        self.assertEqual(status, 200)
        for key in ("positions", "indices", "edges", "face_frames", "edge_frames", "log", "sketch"):
            self.assertNotIn(key, mcp_snapshot)
        self.assertNotIn("volume_mm3", mcp_snapshot["model"])
        self.assertNotIn("usda", mcp_snapshot["assembly"])
        self.assertTrue(all("mesh" not in part for part in mcp_snapshot["assembly"]["parts"]))
        self.assertTrue(
            all("history" not in component for component in mcp_snapshot["document"]["components"])
        )
        status, snapshot = _http_json(self.port, "GET", "/api/session")
        self.assertEqual(status, 200)
        _, document_before = _http_json(self.port, "GET", "/api/document")
        before = {
            "history": snapshot["history"],
            "document": snapshot["document"],
            "geometry": {
                key: snapshot.get(key)
                for key in ("positions", "indices", "edges", "face_frames", "edge_frames", "bbox", "volume")
            },
        }

        async with _mcp_session(self.port) as session:
            listed = await session.list_tools()
            self.assertEqual(
                {tool.name for tool in listed.tools},
                {"get_model_summary", "get_history_page", "get_mass_properties", "get_assembly_state"},
            )
            for tool in listed.tools:
                self.assertTrue(tool.annotations.readOnlyHint)
                self.assertFalse(tool.annotations.destructiveHint)
                self.assertTrue(tool.annotations.idempotentHint)
                self.assertFalse(tool.annotations.openWorldHint)
                self.assertFalse(tool.inputSchema.get("additionalProperties", True))

            summary = _result_data(await session.call_tool("get_model_summary"))
            self.assertTrue(summary["model"]["has_solid"])
            self.assertEqual(summary["document"]["units"], "mm")
            self.assertIn("untrusted CAD model data", summary["notice"])
            self.assertNotIn("positions", summary)
            self.assertNotIn("history", summary)

            first = _result_data(await session.call_tool("get_history_page", {"offset": 0, "limit": 1}))
            second = _result_data(await session.call_tool("get_history_page", {"offset": 1, "limit": 1}))
            self.assertGreaterEqual(first["total"], 2)
            self.assertTrue(first["has_more"])
            self.assertEqual(second["offset"], 1)
            self.assertNotEqual(first["history"][0]["id"], second["history"][0]["id"])

            physical = _result_data(await session.call_tool("get_mass_properties"))["physical"]
            self.assertIn("part", physical)
            if not physical["part"]["available"]:
                self.assertTrue(physical["part"].get("reason"))
                self.assertNotIn("centroid_mm", physical["part"])

            assembly = _result_data(await session.call_tool("get_assembly_state"))["assembly"]
            self.assertEqual(len(assembly["parts"]), 2)
            self.assertEqual(len(assembly["joints"]), 1)
            self.assertIn("pose_matrix", assembly["parts"][0])
            self.assertIn("configuration", assembly["joints"][0])

            failures = [
                await session.call_tool("get_history_page", {"offset": -1}),
                await session.call_tool("get_history_page", {"offset": True}),
                await session.call_tool("get_history_page", {"limit": 101}),
                await session.call_tool("get_history_page", {"extra": 1}),
                await session.call_tool("get_model_summary", {"path": "/etc/passwd"}),
                await session.call_tool("not_a_tool", {}),
            ]
            self.assertTrue(all(result.isError for result in failures))

        _, after_session = _http_json(self.port, "GET", "/api/session")
        _, document_after = _http_json(self.port, "GET", "/api/document")
        self.assertEqual(document_before, document_after)
        self.assertEqual(before["history"], after_session["history"])
        self.assertEqual(before["document"], after_session["document"])
        self.assertEqual(
            before["geometry"],
            {
                key: after_session.get(key)
                for key in ("positions", "indices", "edges", "face_frames", "edge_frames", "bbox", "volume")
            },
        )

    async def test_empty_model_and_unavailable_measurements_are_valid(self) -> None:
        empty_document = {
            "format": "3d-modeling-tool-workbench",
            "version": 1,
            "name": "Empty",
            "units": "mm",
            "material": {"name": "Steel", "density_kg_m3": 7850},
            "history": [],
            "components": [],
            "assembly": None,
        }
        status, _ = _http_json(
            self.port,
            "POST",
            "/api/document/open",
            {"document": empty_document},
        )
        self.assertEqual(status, 200)
        async with _mcp_session(self.port) as session:
            summary = _result_data(await session.call_tool("get_model_summary"))
            self.assertFalse(summary["model"]["has_solid"])
            self.assertEqual(summary["history_count"], 0)
            physical = _result_data(await session.call_tool("get_mass_properties"))["physical"]
            self.assertFalse(physical["part"]["available"])
            self.assertEqual(physical["part"]["reason"], "no modeled solid")
            history = _result_data(await session.call_tool("get_history_page"))
            self.assertEqual(history["history"], [])
            assembly = _result_data(await session.call_tool("get_assembly_state"))
            self.assertIsNone(assembly["assembly"])

    async def test_missing_viewer_is_a_safe_tool_error(self) -> None:
        port = _free_port()
        async with _mcp_session(port) as session:
            result = await session.call_tool("get_model_summary")
            self.assertTrue(result.isError)
            self.assertIn("CAD viewer unavailable", result.content[0].text)

    async def test_snapshot_refuses_non_loopback_listener_and_methods(self) -> None:
        wildcard_viewer, port = _start_viewer("0.0.0.0")
        try:
            status, error = _http_json(port, "GET", "/api/mcp/snapshot")
            self.assertEqual(status, 403)
            self.assertIn("loopback-bound viewer", error["error"])
            status, _ = _http_json(port, "POST", "/api/mcp/snapshot", {})
            self.assertEqual(status, 404)
        finally:
            _stop_process(wildcard_viewer)

        phase1 = str(ROOT / "scripts" / "phase1")
        if phase1 not in sys.path:
            sys.path.insert(0, phase1)
        import viewer

        self.assertTrue(viewer._is_loopback_address("127.0.0.1"))
        self.assertTrue(viewer._is_loopback_address("::1"))
        self.assertFalse(viewer._is_loopback_address("0.0.0.0"))
        self.assertFalse(viewer._is_loopback_address("192.0.2.1"))
        handler = object.__new__(viewer.Handler)
        handler.path = "/api/mcp/snapshot"
        handler.server = SimpleNamespace(server_address=("127.0.0.1", self.port))
        handler.client_address = ("192.0.2.1", 12345)
        with mock.patch.object(viewer.Handler, "_json") as send_json:
            viewer.Handler.do_GET(handler)
        send_json.assert_called_once()
        self.assertEqual(send_json.call_args.args[0], 403)


if __name__ == "__main__":
    unittest.main()
