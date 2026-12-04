from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE_DIR))

from backend import _check_wheel_attribution


class WheelAttributionTests(unittest.TestCase):
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.frozen = root / "_internal"
        self.dist = self.frozen / "example-1.0.dist-info"
        (self.dist / "licenses").mkdir(parents=True)
        self.licenses = root / "ThirdPartyLicenses"
        self.licenses.mkdir()
        self.notices = root / "THIRD_PARTY_NOTICES.md"
        self.notice_row = "| Example | 1.0 | `Example-MIT` and `Example-BSD` |\n"
        self.notices.write_text(self.notice_row, encoding="utf-8")
        self.package = {
            "distribution": "example",
            "version": "1.0",
            "license_files": ["Example-MIT", "Example-BSD"],
            "wheel_license_files": {
                "licenses/LICENSE.MIT": "Example-MIT",
                "licenses/LICENSE.BSD": "Example-BSD",
            },
        }
        self.metadata = self.dist / "METADATA"
        self.metadata.write_text(
            "Metadata-Version: 2.4\nName: example\nVersion: 1.0\n"
            "License-File: LICENSE.MIT\nLicense-File: LICENSE.BSD\n",
            encoding="utf-8",
        )
        records = [f"{self.dist.name}/METADATA,,", f"{self.dist.name}/RECORD,,"]
        for file, target in self.package["wheel_license_files"].items():
            text = f"License: {file}\r\n".encode()
            (self.dist / file).write_bytes(text)
            (self.licenses / target).write_bytes(text)
            records.append(f"{self.dist.name}/{file},,")
        (self.dist / "RECORD").write_text("\n".join(records), encoding="utf-8")

    def check(self) -> None:
        _check_wheel_attribution([self.package], self.licenses, self.notices, metadata_path=self.frozen)

    def test_accepts_distinct_names_with_identical_text_bytes(self) -> None:
        self.check()

    def test_rejects_missing_duplicate_and_stale_notice_rows(self) -> None:
        for rows in ("", self.notice_row * 2, self.notice_row.replace("1.0", "0.9"),
                     self.notice_row.replace(" and `Example-BSD`", "")):
            with self.subTest(rows=rows):
                self.notices.write_text(rows, encoding="utf-8")
                with self.assertRaisesRegex(RuntimeError, "stale or missing wheel notice: example"):
                    self.check()

    def test_rejects_different_frozen_version(self) -> None:
        content = self.metadata.read_text(encoding="utf-8")
        self.metadata.write_text(content.replace("Version: 1.0", "Version: 1.1"), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "wheel metadata version"):
            self.check()

    def test_rejects_missing_frozen_metadata(self) -> None:
        self.dist.rename(self.dist.with_suffix(".not-copied"))
        with self.assertRaisesRegex(RuntimeError, "wheel metadata version"):
            self.check()

    def test_rejects_missing_and_changed_packaged_license(self) -> None:
        text = self.licenses / "Example-MIT"
        text.unlink()
        with self.assertRaisesRegex(RuntimeError, "missing or mismatched wheel license text"):
            self.check()
        text.write_bytes(b"License: licenses/LICENSE.MIT\n")
        with self.assertRaisesRegex(RuntimeError, "missing or mismatched wheel license text"):
            self.check()

    def test_rejects_omitting_one_of_the_upstream_texts(self) -> None:
        self.package["license_files"].remove("Example-BSD")
        del self.package["wheel_license_files"]["licenses/LICENSE.BSD"]
        self.notices.write_text(self.notice_row.replace(" and `Example-BSD`", ""), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "wheel license declarations"):
            self.check()

    def test_rejects_omitting_wheel_side_license_copy(self) -> None:
        (self.dist / "licenses/LICENSE.MIT").unlink()
        with self.assertRaisesRegex(RuntimeError, "missing or mismatched wheel license text"):
            self.check()

    def test_audited_distributions_are_all_guarded_and_pinned(self) -> None:
        manifest = json.loads((PACKAGE_DIR / "THIRD_PARTY_MANIFEST.json").read_text(encoding="utf-8"))
        guarded = {p["distribution"]: p["version"] for p in manifest["python_packages"]
                   if "wheel_license_files" in p}
        self.assertLessEqual({"altgraph", "macholib", "packaging", "setuptools", "httpx", "uvicorn"}, guarded.keys())
        constraints = set((PACKAGE_DIR / "constraints-macos.txt").read_text(encoding="utf-8").splitlines())
        self.assertLessEqual({f"{name}=={version}" for name, version in guarded.items()}, constraints)


if __name__ == "__main__":
    unittest.main()
