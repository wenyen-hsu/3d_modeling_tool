"""DWG ledger acceptance with an independent LibreDWG reader."""

import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viewer


FIXTURES = Path(__file__).resolve().parent / "fixtures/legal-import"
FIXTURE_SHA256 = "9b02faead44bfa47fab0036f6fd52559b83f778c5a50dc3764f4105deb4aa93a"


def digest(source):
    return hashlib.sha256(source).hexdigest()


@unittest.skipUnless(
    os.environ.get("CAD_WORKBENCH_ODAFC") and os.environ.get("LIBREDWG_DWGREAD"),
    "DWG acceptance requires CAD_WORKBENCH_ODAFC and LIBREDWG_DWGREAD absolute executable paths",
)
class F7FormatExchangeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        previous = viewer.SESSION
        cls.addClassCleanup(setattr, viewer, "SESSION", previous)
        viewer.SESSION = viewer.Session(Path(cls.temp.name) / "backup.json")
        cls.server = viewer.ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
        cls.addClassCleanup(cls.server.server_close)
        worker = threading.Thread(target=cls.server.serve_forever, daemon=True)
        worker.start()
        cls.addClassCleanup(worker.join)
        cls.addClassCleanup(cls.server.shutdown)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    def request(self, path, data=None, content_type="application/json"):
        if isinstance(data, dict):
            data = json.dumps(data).encode()
        request = Request(self.url + path, data=data, headers={"Content-Type": content_type})
        try:
            response = urlopen(request, timeout=15)
        except HTTPError as exc:
            response = exc
        with response:
            return response.code, response.read()

    def setUp(self):
        self.assertEqual(self.request("/api/session/reset", {})[0], 200)

    def open_dwg(self, source):
        return self.request("/api/exchange/open?filename=autocad_dwg-open.dwg", source,
                            "application/octet-stream")

    def read_dwg(self, source):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "drawing.dwg"
            output = Path(directory) / "drawing.json"
            path.write_bytes(source)
            result = subprocess.run(
                [os.environ["LIBREDWG_DWGREAD"], "-O", "JSON", "-o", str(output), str(path)],
                capture_output=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            data = json.loads(output.read_bytes())
        self.assertEqual(data["HEADER"]["INSUNITS"], 4)
        objects = data["OBJECTS"]
        layers = {o["handle"][-1]: o["name"] for o in objects if o.get("object") == "LAYER"}
        entities = [o for o in objects if "entity" in o and o["entity"] not in {"BLOCK", "ENDBLK"}]
        self.assertEqual(len(entities), 2)
        self.assertTrue(all(o["entmode"] == 2 for o in entities))
        self.assertCountEqual([o["entity"] for o in entities], ["LINE", "CIRCLE"])
        line, = [o for o in entities if o["entity"] == "LINE"]
        circle, = [o for o in entities if o["entity"] == "CIRCLE"]
        self.assertEqual(line["start"], [0, 0, 0])
        self.assertEqual(line["end"], [20, 0, 0])
        self.assertEqual(math.dist(line["start"], line["end"]), 20)
        self.assertEqual(circle["center"], [5, 5, 0])
        self.assertEqual(circle["radius"], 2)
        return line, circle, [layers[o["layer"][-1]] for o in (line, circle)]

    def snapshot(self):
        return (self.request("/api/session"), self.request("/api/document"),
                list(viewer.SESSION.dag.order), viewer.SESSION.payload()["selection"],
                digest(viewer.SESSION.document_backup_path.read_bytes()))

    def save(self):
        status, source = self.request("/api/document/save", {})
        self.assertEqual(status, 200, source)
        self.assertEqual(source, viewer.SESSION.document_backup_path.read_bytes())

    def test_cmd_f7_format_open_autocad_dwg(self):
        source = (FIXTURES / "autocad_dwg-open.dwg").read_bytes()
        self.assertEqual(digest(source), FIXTURE_SHA256)
        line, circle, layers = self.read_dwg(source)
        self.assertEqual(layers, ["LINE", "CIRCLE"])
        status, raw = self.open_dwg(source)
        self.assertEqual(status, 200, raw)
        payload = json.loads(raw)
        self.assertEqual(payload["document"]["units"], "mm")
        sketch = payload["sketch"]
        (line_id, ends), = sketch["lines"].items()
        (circle_id, opened_circle), = sketch["circles"].items()
        self.assertEqual([sketch["points"][p] for p in ends], [line["start"][:2], line["end"][:2]])
        self.assertEqual(sketch["points"][opened_circle["center"]], circle["center"][:2])
        self.assertEqual(opened_circle["r"], circle["radius"])
        self.assertEqual([sketch["source_layers"][p] for p in (line_id, circle_id)], layers)
        self.assertEqual(self.request("/api/session/apply", {"op": "box"})[0], 200)
        status, raw = self.request("/api/session/select", {"kind": "face", "id": 0})
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw)["selection"], {"kind": "face", "id": 0})
        self.save()
        before = self.snapshot()
        corrupted = bytearray(source)
        start, end = len(source) // 4, 3 * len(source) // 4
        corrupted[start:end] = bytes(b ^ 0xff for b in corrupted[start:end])
        for invalid in (source[:len(source) // 2], bytes(corrupted), b""):
            with self.subTest(size=len(invalid)):
                status, raw = self.open_dwg(invalid)
                self.assertTrue(400 <= status < 500, raw)
                self.assertEqual(json.loads(raw)["code"], "invalid_exchange")
                self.assertEqual(self.snapshot(), before)

    def test_cmd_f7_format_export_autocad_dwg(self):
        source = (FIXTURES / "autocad_dwg-open.dwg").read_bytes()
        self.assertEqual(digest(source), FIXTURE_SHA256)
        status, raw = self.open_dwg(source)
        self.assertEqual(status, 200, raw)
        self.save()
        before = self.snapshot()
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "export.dwg"
            status, raw = self.request("/api/export", {"format": "dwg", "path": str(target)})
            self.assertEqual(status, 200, raw)
            self.assertEqual(json.loads(raw)["format"], "dwg")
            _, _, layers = self.read_dwg(target.read_bytes())
            self.assertEqual(layers, ["LINE", "CIRCLE"])
            self.assertEqual(self.snapshot(), before)
            original_hash = digest(target.read_bytes())
            listing = sorted(Path(directory).iterdir())
            Path(directory).chmod(0o555)
            try:
                status, raw = self.request("/api/export", {"format": "dwg", "path": str(target)})
                self.assertEqual(status, 400, raw)
                self.assertEqual(json.loads(raw)["code"], "export_failed")
                self.assertEqual(digest(target.read_bytes()), original_hash)
                self.assertEqual(sorted(Path(directory).iterdir()), listing)
                self.assertEqual(self.snapshot(), before)
            finally:
                Path(directory).chmod(0o755)


if __name__ == "__main__":
    unittest.main()
