#!/usr/bin/env python3
"""Frozen backend entry point for the macOS launcher."""

from __future__ import annotations

import argparse
import importlib.util
import json
import mimetypes
import os
import signal
import sys
import traceback
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse


def _roots() -> tuple[Path, Path, Path | None]:
    if getattr(sys, "frozen", False):
        root = Path(sys._MEIPASS)
        return root / "project", root / "vendor", root / "cmeel.prefix"
    package_dir = Path(__file__).resolve().parent
    return package_dir.parents[1], package_dir / "vendor", None


def _configure_frozen_environment(prefix: Path | None) -> None:
    if prefix is None or not prefix.is_dir():
        return
    library_dir = prefix / "lib"
    existing = os.environ.get("DYLD_LIBRARY_PATH", "")
    os.environ["DYLD_LIBRARY_PATH"] = os.pathsep.join(
        part for part in (str(library_dir), existing) if part
    )
    os.environ["CMEEL_PREFIX"] = str(prefix)


def _load_viewer(project_root: Path):
    viewer_path = project_root / "scripts" / "phase1" / "viewer.py"
    spec = importlib.util.spec_from_file_location("packaged_phase1_viewer", viewer_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load viewer from {viewer_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    module.STATIC = viewer_path.parent / "static"
    return module


def offline_import_map(html: str) -> str:
    replacements = {
        "https://cdn.jsdelivr.net/npm/three@0.170.0/build/three.module.js": (
            "/vendor/three/build/three.module.js"
        ),
        "https://cdn.jsdelivr.net/npm/three@0.170.0/examples/jsm/": (
            "/vendor/three/examples/jsm/"
        ),
    }
    for external, local in replacements.items():
        if external not in html:
            raise RuntimeError(f"expected Three.js 0.170.0 import-map entry: {external}")
        html = html.replace(external, local)
    return html


def resolve_vendor_file(vendor_root: Path, request_path: str) -> Path | None:
    prefix = "/vendor/"
    if not request_path.startswith(prefix):
        return None
    relative = Path(unquote(request_path[len(prefix) :]))
    if relative.is_absolute() or ".." in relative.parts:
        return None
    root = vendor_root.resolve()
    candidate = (root / relative).resolve()
    if not candidate.is_relative_to(root) or not candidate.is_file():
        return None
    return candidate


def _handler(viewer, vendor_root: Path):
    class OfflineHandler(viewer.Handler):
        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path in ("/", "/index.html"):
                html = (viewer.STATIC / "index.html").read_text(encoding="utf-8")
                body = offline_import_map(html).encode("utf-8")
                self._send(200, body, "text/html; charset=utf-8")
                return
            if path.startswith("/vendor/"):
                asset = resolve_vendor_file(vendor_root, path)
                if asset is None:
                    self._send(404, b"not found", "text/plain")
                    return
                content_type = mimetypes.guess_type(asset.name)[0] or "application/octet-stream"
                self._send(200, asset.read_bytes(), content_type)
                return
            super().do_GET()

    return OfflineHandler


def _write_ready_file(path: Path, port: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps({"host": "127.0.0.1", "port": port}), encoding="utf-8")
    temporary.replace(path)


def _serve(viewer, vendor_root: Path, ready_file: Path) -> int:
    viewer._forbid_raw_kernel()
    viewer.SESSION.reset()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(viewer, vendor_root))
    server.daemon_threads = True
    port = int(server.server_address[1])

    def stop_on_signal(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop_on_signal)
    try:
        _write_ready_file(ready_file, port)
        print(f"READY http://127.0.0.1:{port}/", flush=True)
        server.serve_forever()
    except KeyboardInterrupt:
        return 0
    except Exception:
        traceback.print_exc()
        return 1
    finally:
        server.server_close()
        ready_file.unlink(missing_ok=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Run the viewer session checks and exit")
    parser.add_argument("--ready-file", type=Path)
    args = parser.parse_args(argv)

    project_root, vendor_root, cmeel_prefix = _roots()
    _configure_frozen_environment(cmeel_prefix)
    viewer = _load_viewer(project_root)
    if args.check:
        return viewer.main(["--check"])
    if args.ready_file is None:
        parser.error("--ready-file is required unless --check is used")
    return _serve(viewer, vendor_root, args.ready_file)


if __name__ == "__main__":
    sys.exit(main())
