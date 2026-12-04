#!/usr/bin/env python3
"""Frozen backend entry point for the macOS launcher."""

from __future__ import annotations

import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()

import argparse
import importlib.metadata
import importlib.util
import json
import mimetypes
import os
import platform
import signal
import struct
import sys
import tempfile
import traceback
import uuid
import zipfile
import zlib
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse
from xml.etree import ElementTree as ET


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
    os.environ["CAD_WORKBENCH_ASSIMP"] = str(prefix / "bin" / "assimp")
    os.environ["CAD_WORKBENCH_LIBREDWG"] = str(prefix.parent / "libredwg" / "bin")


def _usd_brep_present() -> bool:
    try:
        importlib.metadata.distribution("usd-brep")
        return True
    except importlib.metadata.PackageNotFoundError:
        return importlib.util.find_spec("usd_brep") is not None


def _project_modules(project_root: Path) -> list[str]:
    catalog = (Path(sys._MEIPASS) / "metadata" / "PROJECT_MODULES.json"
               if getattr(sys, "frozen", False) else Path(__file__).with_name("PROJECT_MODULES.json"))
    modules = json.loads(catalog.read_text(encoding="utf-8"))
    if not isinstance(modules, list) or not modules:
        raise RuntimeError("project module catalog must not be empty")
    missing = [name for name in modules if not (project_root / name).is_file()]
    if missing:
        raise RuntimeError(f"missing bundled project modules: {', '.join(missing)}")
    return modules


def _check_wheel_attribution(
    packages: list[dict], licenses: Path, notices: Path, *, metadata_path: Path | None = None,
) -> None:
    rows = {}
    for line in notices.read_text(encoding="utf-8").splitlines():
        if line.startswith("|"):
            fields = [field.strip() for field in line.strip().strip("|").split("|")]
            if len(fields) == 3:
                rows.setdefault(fields[0].casefold(), []).append(fields[1:])

    for package in packages:
        if "wheel_license_files" not in package:
            continue
        name, version = package["distribution"], package["version"]
        wheel_licenses = package["wheel_license_files"]
        if metadata_path is None:
            distributions = [importlib.metadata.distribution(name)]
        else:
            distributions = list(importlib.metadata.Distribution.discover(
                name=name, path=[str(metadata_path)],
            ))
        if len(distributions) != 1 or distributions[0].version != version:
            raise RuntimeError(f"wheel metadata version does not match attribution: {name} {version}")
        distribution, = distributions
        license_paths = set(package["license_files"])
        notice_rows = rows.get(name.casefold(), [])
        if (len(notice_rows) != 1 or notice_rows[0][0] != version
                or set(notice_rows[0][1].split("`")[1::2]) != license_paths):
            raise RuntimeError(f"stale or missing wheel notice: {name} {version}")
        declared = distribution.metadata.get_all("License-File", [])
        # Newer wheels place declared paths under .dist-info/licenses; older wheels use .dist-info.
        if (not wheel_licenses or set(wheel_licenses.values()) != license_paths
                or {path.removeprefix("licenses/") for path in wheel_licenses} != set(declared)):
            raise RuntimeError(f"wheel license declarations do not match attribution: {name} {version}")
        records = {"/".join(path.parts[1:]): path for path in distribution.files or ()
                   if len(path.parts) > 1 and path.parts[0].endswith(".dist-info")}
        for wheel_path, packaged_path in wheel_licenses.items():
            record = records.get(wheel_path)
            upstream = record.locate() if record is not None else None
            text = licenses / packaged_path
            if (not text.is_file() or not text.stat().st_size or upstream is None
                    or not upstream.is_file() or upstream.read_bytes() != text.read_bytes()):
                raise RuntimeError(f"missing or mismatched wheel license text: {name} {packaged_path}")


def _runtime_info(viewer) -> dict:
    safe = viewer.SESSION.dag.safe
    if _usd_brep_present() or safe.usd_brep_available() or not safe.occt_available():
        raise RuntimeError("the packaged runtime must use native OCCT without usd-brep present")
    frozen = getattr(sys, "frozen", False)
    manifest_path = (Path(sys._MEIPASS) / "metadata" / "THIRD_PARTY_MANIFEST.json"
                     if frozen else Path(__file__).with_name("THIRD_PARTY_MANIFEST.json"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    resources = Path(sys.executable).resolve().parent.parent if frozen else manifest_path.parent
    if frozen:
        packaged = json.loads((resources / "THIRD_PARTY_MANIFEST.json").read_text(encoding="utf-8"))
        template = dict(packaged)
        template.pop("build", None)
        if template != manifest:
            raise RuntimeError("packaged license manifest differs from the frozen template")
        manifest = packaged
    packages = manifest.get("python_packages")
    if not isinstance(packages, list) or not packages:
        raise RuntimeError("third-party manifest must list runtime packages")
    licenses = resources / ("ThirdPartyLicenses" if frozen else "licenses")
    for package in packages:
        name = package["distribution"]
        if importlib.metadata.version(name) != package["version"]:
            raise RuntimeError(f"runtime version does not match the manifest: {name}")
        if package.get("module"):
            importlib.import_module(package["module"])
        if package.get("redistribution_allowed") is not True or not package.get("license"):
            raise RuntimeError(f"runtime license is not cleared: {name}")
        if not package.get("license_files"):
            raise RuntimeError(f"runtime license files are missing: {name}")
        for relative in package["license_files"]:
            path = licenses / relative
            if not path.is_file() or path.stat().st_size == 0:
                raise RuntimeError(f"runtime license file is missing: {relative}")
    _check_wheel_attribution(
        packages, licenses, resources / "THIRD_PARTY_NOTICES.md",
        metadata_path=Path(sys._MEIPASS) if frozen else None,
    )
    numpy = importlib.import_module("numpy")
    blas = numpy.__config__.CONFIG["Build Dependencies"]["blas"]
    if "openblas" not in blas.get("name", "").lower():
        raise RuntimeError("the candidate requires the audited NumPy OpenBLAS wheel")
    return {
        "usd_brep_available": False, "occt_available": True,
        "ocp_version": importlib.metadata.version("cadquery-ocp-novtk"),
        "python_runtime": platform.python_version(),
        "platform": "macOS-arm64" if platform.system() == "Darwin" and platform.machine() == "arm64"
                    else f"{platform.system()}-{platform.machine()}",
        "numpy_blas": {key: blas.get(key) for key in ("name", "version", "openblas configuration")},
        "third_party": manifest,
        "project_modules": list(viewer._packaged_modules),
    }


def _build_info(runtime: dict, commit: str, clean: bool, minimum: str) -> dict:
    if runtime["platform"] != "macOS-arm64":
        raise RuntimeError("candidate build requires native macOS-arm64")
    info = json.loads(json.dumps(runtime))
    info.update(source_commit=commit, source_tree_clean=clean, minimum_macos=minimum)
    fields = ("source_commit", "source_tree_clean", "ocp_version", "usd_brep_available",
              "occt_available", "minimum_macos", "platform", "python_runtime")
    info["third_party"]["build"] = {key: info[key] for key in fields}
    return info


def _check_exchange(viewer, project_root: Path) -> dict:
    cli = Path(os.environ.get("CAD_WORKBENCH_ASSIMP", str(Path(sys.executable).with_name("assimp"))))
    if not cli.is_file() or not os.access(cli, os.X_OK):
        raise RuntimeError("required Assimp CLI is missing or not executable")
    previous = os.environ.get("CAD_WORKBENCH_ASSIMP")
    os.environ["CAD_WORKBENCH_ASSIMP"] = str(cli)
    try:
        with tempfile.TemporaryDirectory(prefix="modeling-exchange-check-") as temporary:
            directory = Path(temporary)
            fixtures = project_root / "scripts/phase1/fixtures/legal-import"
            results = {}
            for filename, exact in (("two-entities-dxf-open.dxf", None), ("iges-open.igs", True),
                                    ("obj-open.obj", False), ("stl-open.stl", False),
                                    ("rhino-open.3dm", True), ("sat-open.sat", True), ("fbx-open.fbx", False)):
                session = viewer.Session(directory / "backup.json")
                payload = session.open_exchange(filename, (fixtures / filename).read_bytes())
                if exact is None:
                    sketch = payload["sketch"]
                    if len(sketch["lines"]) != 1 or len(sketch["circles"]) != 1:
                        raise RuntimeError("DXF importer did not preserve its curves")
                else:
                    body, = payload["bodies"]
                    if body["native_exact"] is not exact or abs(payload["volume"] - 1000) > 1e-6:
                        raise RuntimeError(f"import geometry/provenance failed: {filename}")
                    reopened = viewer.Session(directory / "reopened.json")
                    reopened.load_document(session.save_document())
                    if reopened.dag.body.native_exact is not exact or abs(reopened.dag.body.volume() - 1000) > 1e-6:
                        raise RuntimeError(f"import JSON replay failed: {filename}")
                results[filename] = {"imported": True, "native_exact": exact}
            before = session.save_document()
            try:
                session.open_exchange("rhino-mesh-reject.3dm", (fixtures / "rhino-mesh-reject.3dm").read_bytes())
            except viewer.DocumentError:
                pass
            else:
                raise RuntimeError("Rhino mesh must not be accepted as an exact B-Rep")
            if session.save_document() != before:
                raise RuntimeError("Rhino mesh rejection changed the document")
            target = directory / "cube.3mf"
            viewer._exchange.export_body(session, target, "3mf")
            with zipfile.ZipFile(target) as archive:
                model = ET.fromstring(archive.read("3D/3dmodel.model"))
            if model.get("unit") != "millimeter" or len(model.findall(".//{*}triangle")) != 12:
                raise RuntimeError("3MF exporter check failed")
            def chunk(tag, content):
                return struct.pack(">I", len(content)) + tag + content + struct.pack(">I", zlib.crc32(tag + content) & 0xffffffff)
            png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 1, 8, 2, 0, 0, 0))
                   + chunk(b"IDAT", zlib.compress(b"\0\xff\0\0\0\xff\0")) + chunk(b"IEND", b""))
            inserted = session.insert_canvas(png)
            canvas, = inserted["canvases"]
            if (canvas["width_px"], canvas["height_px"]) != (2, 1) or abs(session.dag.body.volume() - 1000) > 1e-6:
                raise RuntimeError("PNG canvas insertion check failed")
            return {"importers": results, "rhino_mesh_rejected": True, "3mf_export": True, "png_canvas": True}
    finally:
        if previous is None:
            os.environ.pop("CAD_WORKBENCH_ASSIMP", None)
        else:
            os.environ["CAD_WORKBENCH_ASSIMP"] = previous


def _connection_file() -> Path:
    return (
        Path.home()
        / "Library"
        / "Application Support"
        / "3D Modeling Tool"
        / "connection.json"
    )


def _check_dwg(viewer, project_root: Path) -> dict:
    with tempfile.TemporaryDirectory(prefix="modeling-dwg-check-") as temporary:
        directory = Path(temporary)
        session = viewer.Session(directory / "backup.json")
        fixture = project_root / "scripts/phase1/fixtures/legal-import/autocad_dwg-open.dwg"
        payload = session.open_exchange(fixture.name, fixture.read_bytes())
        sketch = payload["sketch"]
        line_id, ends = next(iter(sketch["lines"].items()))
        circle_id, circle = next(iter(sketch["circles"].items()))
        if (len(sketch["lines"]) != 1 or len(sketch["circles"]) != 1
                or payload["document"]["units"] != "mm"
                or [sketch["points"][p] for p in ends] != [[0, 0], [20, 0]]
                or sketch["points"][circle["center"]] != [5, 5] or circle["r"] != 2
                or [sketch["source_layers"][p] for p in (line_id, circle_id)] != ["LINE", "CIRCLE"]):
            raise RuntimeError("DWG importer changed exact geometry, layers or units")
        target = directory / "export.dwg"
        viewer._exchange.export_design_dwg(session, target)
        document = viewer._exchange._dxf_document(viewer._exchange.convert_dwg(target.read_bytes(), "DXF"))
        expected = (4, [("CIRCLE", "CIRCLE", ((5, 5, 0), 2)),
                        ("LINE", "LINE", ((0, 0, 0), (20, 0, 0)))])
        if viewer._exchange._drawing_signature(document) != expected:
            raise RuntimeError("DWG export changed exact geometry, layers or units")
        return {"backend": "libredwg", "open": True, "export": True, "exact_roundtrip": True,
                "magic": target.read_bytes()[:6].decode("ascii")}


def _load_viewer(project_root: Path):
    viewer_path = project_root / "scripts" / "phase1" / "viewer.py"
    modules = _project_modules(project_root)
    directories = [project_root, *dict.fromkeys((project_root / name).parent for name in modules)]
    for directory in reversed(directories):
        if str(directory) not in sys.path:
            sys.path.insert(0, str(directory))
    spec = importlib.util.spec_from_file_location("packaged_phase1_viewer", viewer_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load viewer from {viewer_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    module.STATIC = viewer_path.parent / "static"
    module._packaged_modules = modules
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


def _render_root_html(viewer) -> str:
    html = (viewer.STATIC / "index.html").read_text(encoding="utf-8")
    inject_optional_modules = getattr(viewer, "_inject_optional_modules", None)
    if callable(inject_optional_modules):
        html = inject_optional_modules(html, viewer.STATIC)
    return offline_import_map(html)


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
                body = _render_root_html(viewer).encode("utf-8")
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


def _write_connection_file(path: Path, port: int) -> str:
    run_id = uuid.uuid4().hex
    payload = {
        "host": "127.0.0.1",
        "port": port,
        "pid": os.getpid(),
        "run_id": run_id,
    }
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as temporary:
            fd = -1
            json.dump(payload, temporary)
            temporary.write("\n")
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_name, path)
    finally:
        if fd >= 0:
            os.close(fd)
        Path(temporary_name).unlink(missing_ok=True)
    return run_id


def _remove_connection_file(path: Path, run_id: str) -> bool:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(payload, dict) or payload.get("run_id") != run_id:
        return False
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    return True


def _pid_is_live(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _read_connection_port(path: Path) -> int:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RuntimeError(
            "the app is not running; start 3D Modeling Tool before connecting"
        ) from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("the app connection state is unreadable or invalid") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("the app connection state must be a JSON object")
    if payload.get("host") != "127.0.0.1":
        raise RuntimeError("the app connection state host must be 127.0.0.1")
    port = payload.get("port")
    if type(port) is not int or not 1 <= port <= 65535:
        raise RuntimeError("the app connection state has an invalid port")
    pid = payload.get("pid")
    if type(pid) is not int or pid <= 0:
        raise RuntimeError("the app connection state has an invalid backend PID")
    if not isinstance(payload.get("run_id"), str) or not payload["run_id"]:
        raise RuntimeError("the app connection state has no run identity")
    if not _pid_is_live(pid):
        raise RuntimeError("the app backend is not running; restart the app and reconnect")
    return port


def _parse_port(value: str) -> int:
    try:
        port = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("port must be an integer") from exc
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be between 1 and 65535")
    return port


def _load_mcp_server(project_root: Path):
    server_path = project_root / "scripts" / "mcp" / "server.py"
    if not server_path.is_file():
        raise RuntimeError(f"MCP bridge is not included in this build: {server_path}")
    spec = importlib.util.spec_from_file_location("packaged_mcp_server", server_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load MCP bridge from {server_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        sys.modules.pop(spec.name, None)
        raise RuntimeError(f"cannot load MCP bridge from {server_path}: {exc}") from exc
    if not callable(getattr(module, "main", None)):
        sys.modules.pop(spec.name, None)
        raise RuntimeError(f"MCP bridge has no main(argv=None) entry point: {server_path}")
    return module


def _run_mcp(project_root: Path, port: int) -> int:
    project_path = str(project_root)
    added_project_path = project_path not in sys.path
    if added_project_path:
        sys.path.insert(0, project_path)
    module = None
    try:
        module = _load_mcp_server(project_root)
        result = module.main(["--port", str(port)])
    finally:
        if module is not None:
            sys.modules.pop(module.__name__, None)
        if added_project_path:
            sys.path.remove(project_path)
    return 0 if result is None else int(result)


def _mcp_main(project_root: Path, argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Run the packaged MCP stdio bridge")
    parser.add_argument("--port", type=_parse_port)
    args = parser.parse_args(argv)
    try:
        port = args.port if args.port is not None else _read_connection_port(_connection_file())
        return _run_mcp(project_root, port)
    except RuntimeError as exc:
        print(f"ModelingBackend --mcp: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"ModelingBackend --mcp failed: {exc}", file=sys.stderr)
        return 1


def _serve(viewer, vendor_root: Path, ready_file: Path) -> int:
    viewer._forbid_raw_kernel()
    viewer.SESSION.reset()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(viewer, vendor_root))
    server.daemon_threads = True
    port = int(server.server_address[1])
    connection_file = _connection_file()
    run_id = None

    def stop_on_signal(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop_on_signal)
    try:
        try:
            run_id = _write_connection_file(connection_file, port)
        except OSError as exc:
            print(f"WARNING: unable to write MCP connection state: {exc}", file=sys.stderr)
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
        if run_id is not None:
            _remove_connection_file(connection_file, run_id)
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "--mcp":
        project_root, _, cmeel_prefix = _roots()
        _configure_frozen_environment(cmeel_prefix)
        return _mcp_main(project_root, argv[1:])

    parser = argparse.ArgumentParser(description=__doc__)
    checks = parser.add_mutually_exclusive_group()
    checks.add_argument("--check", action="store_true", help="Run the viewer session checks and exit")
    checks.add_argument("--runtime-info", action="store_true", help="Validate and print native runtime and license metadata")
    checks.add_argument("--check-exchange", action="store_true", help="Check bundled importers, export and canvas, then exit")
    checks.add_argument("--check-dwg", action="store_true", help="Check bundled LibreDWG open/export with exact geometry")
    parser.add_argument("--report-file", type=Path, help="Write check JSON separately from native-reader diagnostics")
    parser.add_argument("--ready-file", type=Path)
    args = parser.parse_args(argv)
    if args.report_file and not (args.runtime_info or args.check_exchange or args.check_dwg):
        parser.error("--report-file requires --runtime-info, --check-exchange or --check-dwg")

    project_root, vendor_root, cmeel_prefix = _roots()
    _configure_frozen_environment(cmeel_prefix)
    viewer = _load_viewer(project_root)
    if args.runtime_info or args.check_exchange or args.check_dwg:
        info = _runtime_info(viewer)
        if args.check_exchange:
            info["exchange"] = _check_exchange(viewer, project_root)
        if args.check_dwg:
            info["dwg"] = _check_dwg(viewer, project_root)
        report = json.dumps(info, indent=2)
        if args.report_file:
            args.report_file.write_text(report + "\n", encoding="utf-8")
            print(f"CHECK_REPORT={args.report_file}")
        else:
            print(report)
        return 0
    if args.check:
        return viewer.main(["--check"])
    if args.ready_file is None:
        parser.error("--ready-file is required unless a check is requested")
    return _serve(viewer, vendor_root, args.ready_file)


if __name__ == "__main__":
    sys.exit(main())
