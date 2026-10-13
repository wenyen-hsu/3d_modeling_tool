#!/usr/bin/env python3
"""Phase 1 single-part viewport.

May only call scripts/phase0/safe.py. No raw usd-brep, no lying APIs,
no sketch solver, timeline, joints, or remove_fillet button.
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import sys
import webbrowser
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
SAFE_PATH = HERE.parent / "phase0" / "safe.py"
STATIC = HERE / "static"
ALLOWED_OPS = ("box", "extrude", "boolean", "fillet", "mirror", "shell")


def _load_safe():
    spec = importlib.util.spec_from_file_location("phase0_safe", SAFE_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {SAFE_PATH}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _forbid_raw_kernel() -> None:
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "usd_brep" or alias.name.startswith("usd_brep."):
                    raise RuntimeError("viewport must not import usd-brep")
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module == "usd_brep" or node.module.startswith("usd_brep."):
                raise RuntimeError("viewport must not import usd-brep")


def build_part(op: str):
    if op not in ALLOWED_OPS:
        raise ValueError(f"unknown op {op!r}; allowed: {', '.join(ALLOWED_OPS)}")
    safe = _load_safe()
    if op == "box":
        return safe.box((0.0, 0.0, 0.0), 10.0, 10.0, 10.0), safe
    if op == "extrude":
        return safe.extrude((2.0, 2.0), (1.0, 0.0, 1.0), 3.0), safe
    if op == "boolean":
        slab = safe.box((0.0, 0.0, 0.0), 20.0, 20.0, 10.0)
        hole = safe.cylinder((10.0, 10.0, 0.0), 2.0, 10.0)
        return safe.boolean_difference(slab, hole), safe
    if op == "fillet":
        return safe.fillet_own_edges(safe.box((0.0, 0.0, 0.0), 10.0, 10.0, 10.0), radius=1.0), safe
    if op == "mirror":
        return safe.mirror_union(safe.official_symmetric_part(), (0.0, 0.0, 0.0), (1.0, 0.0, 0.0)), safe
    return safe.shell(safe.box((0.0, 0.0, 0.0), 10.0, 10.0, 10.0), -1.0), safe


def part_payload(op: str) -> dict:
    body, safe = build_part(op)
    mesh = safe.tessellate(body)
    mesh["op"] = op
    return mesh


def check_demos() -> int:
    _forbid_raw_kernel()
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    if "remove_fillet" in html:
        print("FAIL  viewport exposes remove_fillet")
        return 1
    for op in ALLOWED_OPS:
        mesh = part_payload(op)
        ntri = len(mesh["indices"]) // 3
        nedge = len(mesh["edges"])
        if ntri < 1 or nedge < 1 or not mesh["manifold"]:
            print(f"FAIL  {op}: triangles={ntri} edges={nedge} manifold={mesh['manifold']}")
            return 1
        print(
            f"PASS  {op}: triangles={ntri} edges={nedge} "
            f"vol={mesh['volume']:.4f} faces={mesh['faces']}"
        )
    print("viewport demos tessellated via safe.py only")
    return 0


@lru_cache(maxsize=8)
def _cached_part(op: str) -> bytes:
    return json.dumps(part_payload(op)).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
            return
        if parsed.path == "/api/ops":
            self._send(
                200,
                json.dumps({"ops": list(ALLOWED_OPS)}).encode("utf-8"),
                "application/json",
            )
            return
        if parsed.path == "/api/part":
            op = parse_qs(parsed.query).get("op", ["box"])[0]
            try:
                self._send(200, _cached_part(op), "application/json")
            except Exception as exc:
                payload = json.dumps({"error": str(exc)}).encode("utf-8")
                self._send(400, payload, "application/json")
            return
        self._send(404, b"not found", "text/plain")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Tessellate every demo and exit")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-open", action="store_true")
    args = parser.parse_args(argv)
    if args.check:
        return check_demos()
    _forbid_raw_kernel()
    url = f"http://{args.host}:{args.port}/"
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Phase 1 viewport (safe.py only): {url}")
    if not args.no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
