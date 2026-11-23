"""Real headless Chrome Open tests (Playwright/CDP, no external CDN)."""

import hashlib
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

from test_open_formats import CASES, FIXTURES, source_bytes

import viewer


class OpenFormatsBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import expect, sync_playwright

        cls.expect = staticmethod(expect)
        directory = cls.enterClassContext(tempfile.TemporaryDirectory())
        previous = viewer.SESSION
        cls.addClassCleanup(setattr, viewer, "SESSION", previous)
        cls.backup = Path(directory) / "backup.json"
        viewer.SESSION = viewer.Session(cls.backup)
        server = viewer.ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
        cls.addClassCleanup(server.server_close)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        cls.addClassCleanup(worker.join)
        cls.addClassCleanup(server.shutdown)
        cls.url = f"http://127.0.0.1:{server.server_port}"

        playwright = cls.enterClassContext(sync_playwright())
        chrome = shutil.which(os.environ.get("CHROME_PATH", "google-chrome"))
        if not chrome:
            raise RuntimeError("headless Chrome is required; set CHROME_PATH")
        cls.browser = playwright.chromium.launch(
            executable_path=chrome, headless=True, args=["--enable-unsafe-swiftshader"],
        )
        cls.addClassCleanup(cls.browser.close)
        print(f"HEADLESS Chrome {cls.browser.version}", flush=True)

    def setUp(self):
        self.page = self.browser.new_page(viewport={"width": 1500, "height": 960})
        self.addCleanup(self.page.close)
        vendor = Path(__file__).resolve().parents[2] / "packaging/macos/vendor/three"
        self.page.route("https://cdn.jsdelivr.net/npm/three@0.170.0/**", lambda route: route.fulfill(
            path=vendor / route.request.url.split("three@0.170.0/", 1)[1],
            content_type="application/javascript",
        ))
        self.page.goto(self.url)
        self.expect(self.page.locator("canvas")).to_be_visible()

    def choose(self, files):
        file_input = self.page.locator("#open-document")
        with self.page.expect_response(lambda response: "/api/exchange/open?" in response.url) as opened:
            with self.page.expect_file_chooser() as chooser:
                file_input.locator("..").click()
            chooser.value.set_files(files)
        return opened.value

    def check_open(self, name):
        source = source_bytes(name)
        opened = self.choose(FIXTURES / name)
        self.assertEqual(opened.status, 200)
        status = self.page.locator("#status-text")
        title = self.page.locator("#document-name")
        self.expect(status).to_contain_text(name)
        self.expect(title).to_have_value(name)
        request = self.page.request
        current = request.get(self.url + "/api/session")
        self.assertEqual(current.status, 200)
        payload = current.json()
        exact, bounds, volume, _, _ = CASES[name]
        self.assertEqual(payload["document"]["units"], "mm")
        body, = payload["bodies"]
        self.assertIs(body["native_exact"], exact)
        self.assertTrue(payload["manifold"])
        self.assertAlmostEqual(payload["volume"], volume, places=6)
        for key, expected in zip(("min", "max"), bounds):
            for actual, coordinate in zip(payload["bbox"][key], expected, strict=True):
                self.assertAlmostEqual(actual, coordinate, places=6)
        save = request.post(self.url + "/api/document/save", data={})
        self.assertEqual(save.status, 200, save.text())
        before = request.get(self.url + "/api/session").body()
        document = request.get(self.url + "/api/document").body()
        self.assertEqual(self.backup.read_bytes(), save.body())

        invalid = source[:-80]
        rejected = self.choose({"name": name, "mimeType": "application/octet-stream", "buffer": invalid})
        self.assertEqual(rejected.status, 400)
        self.expect(status).to_be_visible()
        self.expect(status).to_contain_text("import rejected")
        self.expect(title).to_have_value(name)
        self.assertEqual(request.get(self.url + "/api/session").body(), before)
        self.assertEqual(request.get(self.url + "/api/document").body(), document)
        self.assertEqual(self.backup.read_bytes(), save.body())
        print(f"CHROME OPEN {name}: 200/400 source={hashlib.sha256(source).hexdigest()} "
              f"invalid={hashlib.sha256(invalid).hexdigest()} "
              f"saved={hashlib.sha256(save.body()).hexdigest()}", flush=True)

    def test_open_rhino_in_chrome(self):
        for name in (name for name in CASES if name.endswith(".3dm")):
            with self.subTest(name=name):
                self.check_open(name)

    def test_open_sat_in_chrome(self):
        self.check_open("sat-open.sat")

    def test_open_fbx_in_chrome(self):
        self.check_open("fbx-open.fbx")


if __name__ == "__main__":
    unittest.main()
