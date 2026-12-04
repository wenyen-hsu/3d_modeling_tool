from __future__ import annotations

import hashlib
import http.client
import importlib.util
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import backend
import check_macos_minimum as minimum
import check_libredwg_bundle as libredwg_bundle


PACKAGE = Path(__file__).resolve().parents[1]
ROOT = PACKAGE.parents[1]


class PackageExchangeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.viewer = backend._load_viewer(ROOT)

    def test_runtime_metadata_has_exact_versions_licenses_and_native_backend(self):
        info = backend._runtime_info(self.viewer)
        self.assertIs(info["usd_brep_available"], False)
        self.assertIs(info["occt_available"], True)
        self.assertEqual(info["ocp_version"], "7.9.3.1.1")
        self.assertIn("openblas", info["numpy_blas"]["name"].lower())
        manifest = json.loads((PACKAGE / "THIRD_PARTY_MANIFEST.json").read_text())
        self.assertEqual(info["third_party"], manifest)
        direct = {
            "cadquery-ocp-novtk": "7.9.3.1.1", "numpy": "2.5.5", "ezdxf": "1.4.3",
            "rhino3dm": "8.35.0", "trimesh": "4.10.1", "cmeel-assimp": "6.0.5",
            "cmeel": "0.62.0", "cmeel-zlib": "1.3.2", "fonttools": "4.68.0",
            "pyparsing": "3.3.3", "typing_extensions": "4.16.0",
        }
        constrained = {
            "altgraph": "0.17.5", "macholib": "1.16.4", "packaging": "26.4",
            "setuptools": "84.2.1", "httpx": "0.29.0", "uvicorn": "0.55.0",
        }
        self.assertCountEqual(
            [(row["distribution"], row["version"]) for row in manifest["python_packages"]],
            (direct | constrained).items(),
        )
        requirements = (PACKAGE / "requirements-macos.txt").read_text().splitlines()
        constraints = (PACKAGE / "constraints-macos.txt").read_text().splitlines()
        self.assertIn("-c constraints-macos.txt", requirements)
        for name, version in direct.items():
            if name != "numpy":
                self.assertIn(f"{name}=={version}", requirements)
        for name, version in constrained.items():
            self.assertIn(f"{name}=={version}", constraints)
        numpy_wheels = [line for line in requirements if line.startswith("numpy @ ")]
        self.assertEqual(len(numpy_wheels), 1)
        self.assertTrue(numpy_wheels[0].endswith(
            "/numpy-2.5.5-cp312-cp312-macosx_11_0_arm64.whl"
            "#sha256=b96e9ee49ccbdb5676359f852a4497f7a9c5df6c377d8877f5330d6fd3ff42e4"
        ))
        for notice in ("OpenBLAS", "GPL-3.0-or-later WITH GCC-exception-3.1", "GCC RUNTIME LIBRARY EXCEPTION", "Version 3.1, 31 March 2009"):
            self.assertIn(notice, (PACKAGE / "licenses/NumPy/LICENSE.txt").read_text())

    def test_packaged_path_initialization_and_owner_sessions_use_application_support(self):
        self.assertEqual(self.viewer.DEFAULT_EXPORTS_DIR, self.viewer.EXPORTS_DIR)
        self.assertEqual(self.viewer.DEFAULT_SESSION_PATH, self.viewer.SESSIONS_DIR / "session.json")
        with tempfile.TemporaryDirectory() as home_dir:
            home = Path(home_dir).resolve()
            viewer_path = (ROOT / "scripts" / "phase1" / "viewer.py").resolve()
            module_name = "packaged_path_probe_viewer"
            previous_module = sys.modules.get(module_name)
            had_previous_module = module_name in sys.modules
            viewer_parent = str(viewer_path.parent)
            sys.path.insert(0, viewer_parent)
            try:
                with mock.patch.object(sys, "platform", "darwin"), \
                     mock.patch.object(sys, "frozen", True, create=True), \
                     mock.patch.object(Path, "home", return_value=home):
                    spec = importlib.util.spec_from_file_location(module_name, viewer_path)
                    packaged_viewer = importlib.util.module_from_spec(spec)
                    sys.modules[module_name] = packaged_viewer
                    spec.loader.exec_module(packaged_viewer)

                app_support = (home / "Library" / "Application Support" / "3D Modeling Tool").resolve()
                self.assertEqual(packaged_viewer.PREFERENCES_PATH.resolve(), (app_support / "preferences.json").resolve())
                self.assertEqual(packaged_viewer.DEFAULT_EXPORTS_DIR.resolve(), (app_support / "exports").resolve())
                self.assertEqual(packaged_viewer.DEFAULT_STEP_PATH.resolve(), (app_support / "exports/part.step").resolve())
                self.assertEqual(packaged_viewer.DEFAULT_STL_PATH.resolve(), (app_support / "exports/part.stl").resolve())
                self.assertEqual(packaged_viewer.DEFAULT_USD_PATH.resolve(), (app_support / "exports/assembly.usda").resolve())
                self.assertEqual(packaged_viewer.DEFAULT_SESSION_PATH.resolve(), (app_support / "sessions/session.json").resolve())

                session = packaged_viewer.Session()
                self.assertEqual(session.document_backup_path.resolve(), (app_support / "last-saved-document.cadworkbench.json").resolve())
                packaged_viewer.SESSION = session
                server = ThreadingHTTPServer(("127.0.0.1", 0), packaged_viewer.Handler)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()

                def post(route, payload):
                    connection = http.client.HTTPConnection(*server.server_address, timeout=10)
                    try:
                        connection.request("POST", route, body=json.dumps(payload), headers={"Content-Type": "application/json"})
                        response = connection.getresponse()
                        return response.status, json.loads(response.read())
                    finally:
                        connection.close()

                try:
                    status, saved = post("/api/session/save", {})
                    self.assertEqual(status, 200, saved)
                    session_path = (app_support / "sessions/session.json").resolve()
                    self.assertEqual(Path(saved["session_path"]).resolve(), session_path)
                    self.assertTrue(session_path.is_file())
                    status, opened = post("/api/session/open", {})
                    self.assertEqual(status, 200, opened)
                    self.assertTrue(opened["session_opened"])

                    def write_file(path, format):
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(format.encode("ascii"))
                        return {"format": format}

                    class ExportAssembly:
                        def export_usd(self, destination):
                            destination.parent.mkdir(parents=True, exist_ok=True)
                            destination.write_bytes(b"#usda 1.0\n")
                            return {"format": "usd", "bytes": destination.stat().st_size}

                    with mock.patch.object(packaged_viewer._exchange, "export_step",
                                           side_effect=lambda _session, path, _scope: write_file(path, "step")), \
                         mock.patch.object(packaged_viewer._exchange, "export_body",
                                           side_effect=lambda _session, path, format, **_kwargs: write_file(path, format)), \
                         mock.patch.object(packaged_viewer._exchange, "export_design_dxf",
                                           side_effect=lambda _session, path: write_file(path, "dxf")), \
                         mock.patch.object(packaged_viewer._exchange, "export_design_dwg",
                                           side_effect=lambda _session, path: write_file(path, "dwg")), \
                         mock.patch.object(packaged_viewer._exchange, "export_sketch_dxf",
                                           side_effect=lambda _session, path, _sketch: write_file(path, "sketch-dxf")), \
                         mock.patch.object(packaged_viewer._joints, "demo_revolute", return_value=ExportAssembly()):
                        for format, name, extra in (
                            ("step", "part.step", {}), ("stl", "part.stl", {}),
                            ("usd", "assembly.usda", {}), ("obj", "part.obj", {}),
                            ("dxf", "part.dxf", {}), ("dwg", "part.dwg", {}),
                            ("sketch-dxf", "part.sketch-dxf", {"sketch": "sketch-1"}),
                        ):
                            with self.subTest(format=format):
                                status, result = post("/api/export", {"format": format, "roundtrip": False, **extra})
                                destination = (app_support / "exports" / name).resolve()
                                self.assertEqual(status, 200, result)
                                self.assertEqual(Path(result["path"]).resolve(), destination)
                                self.assertTrue(destination.is_file())

                        relative_stl = f"relative-{home.name}.stl"
                        relative_usd = f"relative-{home.name}.usda"
                        absolute_stl = (home / f"absolute-{home.name}.stl").resolve()
                        absolute_usd = (home / f"absolute-{home.name}.usda").resolve()
                        for format, requested_path, destination in (
                            ("stl", relative_stl, (app_support / "exports" / relative_stl).resolve()),
                            ("usd", relative_usd, (app_support / "exports" / relative_usd).resolve()),
                            ("stl", str(absolute_stl), absolute_stl),
                            ("usd", str(absolute_usd), absolute_usd),
                        ):
                            with self.subTest(format=format, path=requested_path):
                                status, result = post("/api/export", {
                                    "format": format, "path": requested_path, "roundtrip": False,
                                })
                                self.assertEqual(status, 200, result)
                                self.assertEqual(Path(result["path"]).resolve(), destination)
                                self.assertTrue(destination.is_file())
                        self.assertFalse((packaged_viewer.EXPORTS_DIR / relative_stl).exists())
                        self.assertFalse((packaged_viewer.EXPORTS_DIR / relative_usd).exists())
                finally:
                    server.shutdown()
                    thread.join()
                    server.server_close()
            finally:
                if sys.path and sys.path[0] == viewer_parent:
                    del sys.path[0]
                elif viewer_parent in sys.path:
                    sys.path.remove(viewer_parent)
                if had_previous_module:
                    sys.modules[module_name] = previous_module
                else:
                    sys.modules.pop(module_name, None)

    def test_real_importers_json_provenance_3mf_png_and_mesh_rejection(self):
        result = backend._check_exchange(self.viewer, ROOT)
        self.assertEqual(len(result["importers"]), 7)
        for filename, exact in (("iges-open.igs", True), ("sat-open.sat", True), ("rhino-open.3dm", True),
                                ("obj-open.obj", False), ("stl-open.stl", False), ("fbx-open.fbx", False)):
            self.assertIs(result["importers"][filename]["native_exact"], exact)
        self.assertTrue(result["rhino_mesh_rejected"])
        self.assertTrue(result["3mf_export"])
        self.assertTrue(result["png_canvas"])

    def test_build_info_and_packaged_manifest_share_source_backend_and_floor(self):
        runtime = backend._runtime_info(self.viewer)
        original = json.loads(json.dumps(runtime))
        runtime["platform"] = "macOS-arm64"
        info = backend._build_info(runtime, "a" * 40, True, "14.0")
        for key in ("source_commit", "source_tree_clean", "ocp_version", "usd_brep_available",
                    "occt_available", "minimum_macos", "platform", "python_runtime"):
            self.assertEqual(info["third_party"]["build"][key], info[key])
        self.assertEqual(info["source_commit"], "a" * 40)
        self.assertEqual(info["minimum_macos"], "14.0")
        self.assertNotIn("build", runtime["third_party"])
        original["platform"] = "not-macOS-arm64"
        with self.assertRaisesRegex(RuntimeError, "native macOS-arm64"):
            backend._build_info(original, "a" * 40, True, "14.0")

    def test_missing_assimp_is_an_error_not_an_optional_skip(self):
        for path in ("/nonexistent/assimp", str(PACKAGE)):
            with self.subTest(path=path), mock.patch.dict(os.environ, {"CAD_WORKBENCH_ASSIMP": path}):
                with self.assertRaisesRegex(RuntimeError, "Assimp CLI"):
                    backend._check_exchange(self.viewer, ROOT)

    def test_check_exchange_report_file_without_test_only_image_or_mesh_readers(self):
        program = """
import importlib.abc
import runpy
import sys

class BlockTestReaders(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in ('PIL', 'networkx', 'lxml'):
            raise ModuleNotFoundError(fullname, name=fullname)

sys.meta_path.insert(0, BlockTestReaders())
sys.argv = [sys.argv[1], '--check-exchange', '--report-file', sys.argv[2]]
runpy.run_path(sys.argv[0], run_name='__main__')
"""
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "report.json"
            completed = subprocess.run([sys.executable, "-c", program, str(PACKAGE / "backend.py"), str(target)],
                                       cwd=ROOT, capture_output=True, text=True, timeout=90)
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            report = json.loads(target.read_text())
        self.assertEqual(len(report["exchange"]["importers"]), 7)
        self.assertTrue(report["exchange"]["3mf_export"])
        self.assertTrue(report["exchange"]["png_canvas"])

    def test_usd_brep_presence_is_rejected_even_if_safe_uses_occt(self):
        with mock.patch.object(backend, "_usd_brep_present", return_value=True):
            with self.assertRaisesRegex(RuntimeError, "without usd-brep"):
                backend._runtime_info(self.viewer)

    def test_runtime_version_mismatch_is_rejected(self):
        with mock.patch.object(backend.importlib.metadata, "version", return_value="not-pinned"):
            with self.assertRaisesRegex(RuntimeError, "runtime version"):
                backend._runtime_info(self.viewer)

    def test_reader_module_is_required_even_when_metadata_is_present(self):
        original = backend.importlib.import_module
        def load(name, *args, **kwargs):
            if name == "ezdxf":
                raise ModuleNotFoundError("ezdxf")
            return original(name, *args, **kwargs)
        with mock.patch.object(backend.importlib, "import_module", load):
            with self.assertRaisesRegex(ModuleNotFoundError, "ezdxf"):
                backend._runtime_info(self.viewer)

    def test_empty_manifest_is_rejected(self):
        with mock.patch.object(Path, "read_text", return_value='{"python_packages": []}'):
            with self.assertRaisesRegex(RuntimeError, "must list runtime packages"):
                backend._runtime_info(self.viewer)

    def test_uncleared_or_missing_license_is_rejected(self):
        manifest = json.loads((PACKAGE / "THIRD_PARTY_MANIFEST.json").read_text())
        original = Path.read_text
        for change, error in (({"redistribution_allowed": False}, "not cleared"),
                              ({"license_files": []}, "license files are missing"),
                              ({"license_files": ["missing-license.txt"]}, "license file is missing")):
            value = json.loads(json.dumps(manifest))
            value["python_packages"][0].update(change)
            def read(path, *args, **kwargs):
                return json.dumps(value) if path.name == "THIRD_PARTY_MANIFEST.json" else original(path, *args, **kwargs)
            with self.subTest(change=change), mock.patch.object(Path, "read_text", read):
                with self.assertRaisesRegex(RuntimeError, error):
                    backend._runtime_info(self.viewer)

    def test_frozen_environment_forces_bundled_assimp_instead_of_host(self):
        with mock.patch.dict(os.environ, {"CAD_WORKBENCH_ASSIMP": "/host/assimp", "CAD_WORKBENCH_LIBREDWG": "/host/bin"}):
            backend._configure_frozen_environment(PACKAGE)
            self.assertEqual(os.environ["CAD_WORKBENCH_ASSIMP"], str(PACKAGE / "bin/assimp"))
            self.assertEqual(os.environ["CAD_WORKBENCH_LIBREDWG"], str(PACKAGE.parent / "libredwg/bin"))

    def test_libredwg_real_open_export_smoke(self):
        with mock.patch.dict(os.environ, {"CAD_WORKBENCH_DWG_CONVERTER": "libredwg"}):
            self.assertEqual(backend._check_dwg(self.viewer, ROOT), {
                "backend": "libredwg", "open": True, "export": True, "exact_roundtrip": True, "magic": "AC1015",
            })

    def test_libredwg_manifest_build_and_source_distribution(self):
        manifest = json.loads((PACKAGE / "THIRD_PARTY_MANIFEST.json").read_text())
        entry = next(row for row in manifest["native_components"] if row["name"] == "LibreDWG")
        self.assertEqual(entry["version"], "0.14")
        self.assertEqual(entry["license"], "GPL-3.0-or-later")
        self.assertTrue(entry["redistribution_allowed"])
        self.assertIn("subprocess", entry["integration"])
        self.assertEqual(entry["source"], "https://ftp.gnu.org/gnu/libredwg/libredwg-0.14.tar.xz")
        self.assertEqual(entry["source_sha256"], "62ebb73b984f865960f20ed26619ea5f8789d5e3fd088fa40a2598384da81275")
        script = (PACKAGE / "build-libredwg.sh").read_text()
        for flag in ("--disable-bindings", "--disable-docs", "--disable-shared", "-arch arm64", 'MACOSX_DEPLOYMENT_TARGET="14.0"', entry["source_sha256"]):
            self.assertIn(flag, script)
        self.assertIn("build-libredwg.sh", (PACKAGE / "build.sh").read_text())
        self.assertIn("third_party_source", (PACKAGE / "build.sh").read_text())
        self.assertIn('"libredwg/bin"', (PACKAGE / "ModelingBackend.spec").read_text())
        for filename in ("ModelingBackend.spec", "build-libredwg.sh", "validate_bundle.sh", "tests/check_libredwg_bundle.py"):
            self.assertIn("dwgread", (PACKAGE / filename).read_text())
        self.assertIn("--check-dwg", (PACKAGE / "validate_bundle.sh").read_text())
        self.assertIn("GNU GENERAL PUBLIC LICENSE", (PACKAGE / "licenses/LibreDWG/COPYING").read_text())
        self.assertIn("LibreDWG", (PACKAGE / "THIRD_PARTY_NOTICES.md").read_text())

    def test_libredwg_corresponding_source_validation(self):
        manifest = json.loads((PACKAGE / "THIRD_PARTY_MANIFEST.json").read_text())
        entry = next(row for row in manifest["native_components"] if row["name"] == "LibreDWG")
        with tempfile.TemporaryDirectory() as directory:
            resources = Path(directory)
            archive, script = [resources / path for path in entry["corresponding_source"]]
            archive.parent.mkdir()
            copying = (PACKAGE / "licenses/LibreDWG/COPYING").read_bytes()
            with tarfile.open(archive, "w:xz") as tar:
                member = tarfile.TarInfo("libredwg-0.14/COPYING")
                member.size = len(copying)
                tar.addfile(member, io.BytesIO(copying))
            entry["source_sha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()
            (resources / "THIRD_PARTY_MANIFEST.json").write_text(json.dumps(manifest))
            license_path = resources / "ThirdPartyLicenses/LibreDWG/COPYING"
            license_path.parent.mkdir(parents=True)
            license_path.write_bytes(copying)
            script.write_text("build commands")
            libredwg_bundle.check_source(resources)
            script.write_text("")
            with self.assertRaisesRegex(RuntimeError, "build script is missing"):
                libredwg_bundle.check_source(resources)
            script.write_text("build commands")
            license_path.write_bytes(b"wrong license")
            with self.assertRaisesRegex(RuntimeError, "COPYING differs"):
                libredwg_bundle.check_source(resources)
            archive.write_bytes(b"corrupt source")
            with self.assertRaisesRegex(RuntimeError, "checksum mismatch"):
                libredwg_bundle.check_source(resources)

    def test_rhino_wheel_lock_matches_manifest_and_macos_floor(self):
        manifest = json.loads((PACKAGE / "THIRD_PARTY_MANIFEST.json").read_text())
        rhino = next(row for row in manifest["python_packages"] if row["distribution"] == "rhino3dm")
        self.assertIn("-c constraints-macos.txt", (PACKAGE / "requirements-macos.txt").read_text())
        lock = (PACKAGE / "constraints-macos.txt").read_text()
        self.assertIn(f'rhino3dm-{rhino["version"]}-cp312-cp312-macosx_14_0_universal2.whl', lock)
        self.assertIn("#sha256=" + rhino["wheel_sha256"], lock)

    def test_assimp_child_environment_handles_venv_and_bundle_without_parent_changes(self):
        safe = self.viewer.SESSION.dag.safe
        with tempfile.TemporaryDirectory(prefix="assimp libraries ") as directory:
            for layout in ("venv/cmeel.prefix", "app/Backend/_internal/cmeel.prefix"):
                prefix = Path(directory) / layout
                (prefix / "lib").mkdir(parents=True)
                reader = str(prefix / "bin/assimp")
                for inherited in ({}, {"DYLD_LIBRARY_PATH": "/existing/lib", "DYLD_FALLBACK_LIBRARY_PATH": "/fallback"}):
                    with self.subTest(layout=layout, inherited=inherited), mock.patch.dict(os.environ, inherited, clear=True), mock.patch.object(safe.sys, "platform", "darwin"):
                        environment = safe._assimp_environment(reader)
                        for key in ("DYLD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH"):
                            self.assertEqual(Path(environment[key].split(os.pathsep)[0]).resolve(), (prefix / "lib").resolve())
                            if key in inherited:
                                self.assertEqual(environment[key].split(os.pathsep)[1:], [inherited[key]])
                        self.assertEqual(dict(os.environ), inherited)
                for platform, executable in (("linux", reader), ("darwin", str(prefix / "missing/bin/assimp"))):
                    with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(safe.sys, "platform", platform):
                        self.assertEqual(safe._assimp_environment(executable), {})

    def test_fbx_import_passes_discovered_library_paths_to_child(self):
        safe = self.viewer.SESSION.dag.safe
        fixture = ROOT / "scripts/phase1/fixtures/legal-import/fbx-open.fbx"
        with tempfile.TemporaryDirectory() as directory:
            prefix = Path(directory)
            (prefix / "lib").mkdir()
            reader = str(prefix / "bin/assimp")
            with mock.patch.dict(os.environ, {"CAD_WORKBENCH_ASSIMP": reader}, clear=True), mock.patch.object(safe.sys, "platform", "darwin"), mock.patch.object(safe.subprocess, "run", side_effect=subprocess.CalledProcessError(250, reader)) as run:
                with self.assertRaisesRegex(ValueError, "Assimp could not read"):
                    list(safe._fbx_triangles(fixture, fixture.read_bytes()))
            environment = run.call_args.kwargs["env"]
            self.assertEqual(Path(environment["DYLD_LIBRARY_PATH"]).resolve(), (prefix / "lib").resolve())
            self.assertEqual(Path(environment["DYLD_FALLBACK_LIBRARY_PATH"]).resolve(), (prefix / "lib").resolve())

    def test_assimp_venv_wrapper_discovers_cmeel_libraries(self):
        safe = self.viewer.SESSION.dag.safe
        with tempfile.TemporaryDirectory() as directory:
            prefix = Path(directory)
            site = prefix / "lib/python3.12/site-packages"
            libraries = site / "cmeel.prefix/lib"
            libraries.mkdir(parents=True)
            spec = mock.Mock(origin=str(site / "cmeel/__init__.py"))
            reader = str(prefix / "bin/assimp")
            with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(safe.sys, "platform", "darwin"), mock.patch.object(safe.sys, "prefix", str(prefix)), mock.patch.object(safe.importlib.util, "find_spec", return_value=spec):
                environment = safe._assimp_environment(reader)
                for key in ("DYLD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH"):
                    self.assertEqual(Path(environment[key].split(os.pathsep)[0]).resolve(), libraries.resolve())
                self.assertEqual(dict(os.environ), {})
            for missing in (None, mock.Mock(origin=None)):
                with mock.patch.object(safe.sys, "platform", "darwin"), mock.patch.object(safe.sys, "prefix", str(prefix)), mock.patch.object(safe.importlib.util, "find_spec", return_value=missing):
                    environment = safe._assimp_environment(reader)
                    expected = dict(os.environ)
                    for key in ("DYLD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH"):
                        expected[key] = str(prefix / "lib") + (os.pathsep + expected[key] if expected.get(key) else "")
                        environment[key] = [os.path.realpath(path) for path in environment[key].split(os.pathsep)]
                        expected[key] = [os.path.realpath(path) for path in expected[key].split(os.pathsep)]
                    self.assertEqual(environment, expected)


class MacMinimumTests(unittest.TestCase):
    def test_app_floor_may_exceed_all_wheel_and_native_minimums(self):
        minimum.validate_minimums("14.0", (11, 0), [((13, 7, 0), "13.7", Path("rhino.so"))])
        minimum.validate_minimums("14.0", (14, 0), [((14, 0, 0), "14.0.0", Path("backend"))])
        self.assertEqual(minimum.version_tuple("14.0"), minimum.version_tuple("14.0.0"))

    def test_every_native_binary_must_fit_the_declared_floor(self):
        with self.assertRaisesRegex(RuntimeError, "reader.dylib"):
            minimum.validate_minimums("14.0", (11, 0), [((11, 1, 0), "11.1", Path("ocp.so")),
                                                      ((14, 1, 0), "14.1", Path("reader.dylib"))])

    def test_empty_native_scan_and_newer_wheel_are_errors(self):
        with self.assertRaisesRegex(RuntimeError, "no Mach-O"):
            minimum.validate_minimums("14.0", (11, 0), [])
        with self.assertRaisesRegex(RuntimeError, "wheel deployment"):
            minimum.validate_minimums("14.0", (15, 0), [((11, 1, 0), "11.1", Path("ocp.so"))])

    def test_otool_reads_current_and_legacy_macos_minimums(self):
        for command, version in (("cmd LC_BUILD_VERSION\n platform 1\n minos 13.7", "13.7"),
                                 ("cmd LC_VERSION_MIN_MACOSX\n version 11.0", "11.0")):
            completed = subprocess.CompletedProcess([], 0, command)
            with self.subTest(command=command), mock.patch.object(minimum.subprocess, "run", return_value=completed):
                self.assertEqual(minimum.macho_minimum(Path("native")), [version])


if __name__ == "__main__":
    unittest.main()
