from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend import _write_ready_file, offline_import_map, resolve_vendor_file


class BackendPackagingTests(unittest.TestCase):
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
        import json

        with tempfile.TemporaryDirectory() as temporary:
            ready_file = Path(temporary) / "ready.json"
            _write_ready_file(ready_file, 49152)
            self.assertEqual(json.loads(ready_file.read_text(encoding="utf-8")), {
                "host": "127.0.0.1",
                "port": 49152,
            })
            self.assertEqual(list(Path(temporary).iterdir()), [ready_file])


if __name__ == "__main__":
    unittest.main()
