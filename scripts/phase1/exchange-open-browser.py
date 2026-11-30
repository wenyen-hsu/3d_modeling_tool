"""Capture Chrome Open evidence against the exact committed checkout."""

import argparse
import hashlib
import json
import shutil
import subprocess
import threading
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

import viewer
from test_exchange_open import FIXTURES, FORMATS, RHINO_MESH_FIXTURE, truncated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--chrome", default="google-chrome")
    args = parser.parse_args()
    executable = shutil.which(args.chrome)
    if not executable:
        parser.error(f"Chrome executable not found: {args.chrome}")
    root = Path(__file__).resolve().parents[2]
    def git(*command):
        return subprocess.check_output(["git", "-C", root, *command], text=True).strip()

    sha = git("rev-parse", "HEAD")
    if git("status", "--porcelain"):
        parser.error("evidence requires a clean checkout")
    output = args.output.resolve()
    if output.is_relative_to(root):
        parser.error("write captured evidence outside the source checkout")
    output.mkdir(parents=True, exist_ok=True)
    viewer.SESSION = viewer.Session(output / "backup.json")
    server = viewer.ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    base = f"http://127.0.0.1:{server.server_port}"
    vendor = root / "packaging/macos/vendor/three"
    evidence = {"commit": sha, "rows": {}}
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=executable, args=["--enable-unsafe-swiftshader"],
            )
            evidence["chrome"] = browser.version
            page = browser.new_page(viewport={"width": 1500, "height": 960})
            page.route("https://cdn.jsdelivr.net/npm/three@0.170.0/**", lambda route: route.fulfill(
                path=vendor / route.request.url.split("three@0.170.0/", 1)[1],
                content_type="application/javascript",
            ))
            page.goto(base)
            expect(page.locator("canvas")).to_be_visible()
            file_input = page.locator("#open-document")
            status = page.locator("#status-text")
            for filename, expected_hash in FORMATS.items():
                fixture = FIXTURES / filename
                raw = fixture.read_bytes()
                assert hashlib.sha256(raw).hexdigest() == expected_hash
                label = {
                    ".igs": "IGES", ".obj": "OBJ", ".stl": "STL", ".dxf": "DXF",
                    ".3dm": "RHINO", ".sat": "SAT", ".fbx": "FBX",
                }[fixture.suffix]
                with page.expect_response(lambda response: "/api/exchange/open?" in response.url) as opened:
                    file_input.set_input_files(fixture)
                assert opened.value.ok, opened.value.text()
                expect(status).to_contain_text(filename)
                expect(page.locator("#document-name")).to_have_value(filename)
                save = page.request.post(base + "/api/document/save", data={})
                assert save.ok, save.text()
                before = page.request.get(base + "/api/session").body()
                valid = output / f"{label.lower()}-valid.png"
                invalid = output / f"{label.lower()}-invalid.png"
                page.screenshot(path=valid, animations="disabled")
                valid_status = status.inner_text()
                with page.expect_response(lambda response: "/api/exchange/open?" in response.url) as rejected:
                    file_input.set_input_files({
                        "name": filename, "mimeType": "application/octet-stream",
                        "buffer": truncated(filename, raw),
                    })
                assert rejected.value.status == 400, rejected.value.text()
                expect(status).to_contain_text("import rejected")
                expect(page.locator("#document-name")).to_have_value(filename)
                assert page.request.get(base + "/api/session").body() == before
                assert (output / "backup.json").read_bytes() == save.body()
                page.screenshot(path=invalid, animations="disabled")
                evidence["rows"][f"CMD-F7-FORMAT-OPEN-{label}"] = {
                    "filename": filename,
                    "source_sha256": expected_hash,
                    "invalid_sha256": hashlib.sha256(truncated(filename, raw)).hexdigest(),
                    "saved_native_sha256_before_and_after_invalid": hashlib.sha256(save.body()).hexdigest(),
                    "valid": {"screenshot": valid.name, "status": valid_status, "http": opened.value.status},
                    "invalid": {"screenshot": invalid.name, "status": status.inner_text(), "http": rejected.value.status},
                }
                print(f"{sha} Chrome {browser.version}: {label} {opened.value.status}/{rejected.value.status}; "
                      f"{valid.name}, {invalid.name}", flush=True)
            filename, expected_hash = RHINO_MESH_FIXTURE
            fixture = FIXTURES / filename
            assert hashlib.sha256(fixture.read_bytes()).hexdigest() == expected_hash
            with page.expect_response(lambda response: "/api/exchange/open?" in response.url) as opened:
                file_input.set_input_files(FIXTURES / "rhino-open.3dm")
            assert opened.value.ok, opened.value.text()
            expect(status).to_contain_text("rhino-open.3dm")
            save = page.request.post(base + "/api/document/save", data={})
            assert save.ok, save.text()
            before = page.request.get(base + "/api/session").body()
            document = page.request.get(base + "/api/document").body()
            with page.expect_response(lambda response: "/api/exchange/open?" in response.url) as rejected:
                with page.expect_file_chooser() as chooser:
                    file_input.locator("..").click()
                chooser.value.set_files(fixture)
            assert rejected.value.status == 400, rejected.value.text()
            expect(status).to_be_visible()
            expect(status).to_contain_text("import rejected")
            expect(status).to_contain_text("closed manifold B-Rep")
            expect(page.locator("#document-name")).to_have_value("rhino-open.3dm")
            assert page.request.get(base + "/api/session").body() == before
            assert page.request.get(base + "/api/document").body() == document
            assert (output / "backup.json").read_bytes() == save.body()
            screenshot = output / "rhino-mesh-invalid.png"
            page.screenshot(path=screenshot, animations="disabled")
            evidence["rows"]["RHINO-MESH-REJECTION"] = {
                "filename": filename, "source_sha256": expected_hash,
                "input": "Open file chooser", "http": rejected.value.status,
                "status": status.inner_text(), "screenshot": screenshot.name,
                "document_sha256_before_and_after": hashlib.sha256(document).hexdigest(),
                "session_sha256_before_and_after": hashlib.sha256(before).hexdigest(),
                "backup_sha256_before_and_after": hashlib.sha256(save.body()).hexdigest(),
            }
            print(f"{sha} Chrome {browser.version}: RHINO-MESH rejection {rejected.value.status}; "
                  f"visible rejection, unchanged document/session/backup; {screenshot.name}", flush=True)
            browser.close()
        (output / "chrome-evidence.json").write_text(json.dumps(evidence, indent=2) + "\n")
        if len(evidence["rows"]) != len(FORMATS) + 1:
            raise AssertionError(f"Expected {len(FORMATS) + 1} browser cases, captured {len(evidence['rows'])}")
        print(f"BROWSER_CASES passed={len(evidence['rows'])} failed=0 unsupported=0", flush=True)
    finally:
        server.shutdown()
        worker.join()
        server.server_close()


if __name__ == "__main__":
    main()
