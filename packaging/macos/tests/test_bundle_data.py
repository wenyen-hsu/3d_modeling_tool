from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]
ROOT = PACKAGE.parents[1]
sys.path.insert(0, str(PACKAGE))

import bundle_data


class BundleDataTests(unittest.TestCase):
    def setUp(self):
        self.datas = bundle_data.project_script_datas(ROOT)
        self.bundled = {
            (Path(dest) / Path(src).name).relative_to("project").as_posix(): Path(src) for src, dest in self.datas
        }

    def test_f1_test_hook_harness_is_not_packaged(self):
        for harness in bundle_data.TEST_HARNESS_FILES:
            self.assertTrue((ROOT / harness).is_file(), harness)
            self.assertNotIn(harness, self.bundled)
        self.assertFalse([rel for rel in self.bundled if "smoke_f1_ui_server" in rel or "__pycache__" in rel])
        for rel, src in self.bundled.items():
            if src.suffix in (".py", ".mjs", ".js", ".html", ".json"):
                self.assertNotIn(bundle_data.TEST_HOOKS_FLAG, src.read_text(errors="ignore"), rel)

    def test_project_modules_and_viewer_still_packaged(self):
        self.assertIn("scripts/phase1/viewer.py", self.bundled)
        self.assertIn("scripts/phase1/static/index.html", self.bundled)
        modules = json.loads((PACKAGE / "PROJECT_MODULES.json").read_text())
        for path in json.dumps(modules).split('"'):
            if path.startswith("scripts/") and (ROOT / path).is_file():
                self.assertIn(path, self.bundled)

    def test_spec_and_bundle_validation_use_the_exclusion(self):
        spec = (PACKAGE / "ModelingBackend.spec").read_text()
        self.assertIn("*project_script_datas(REPO_ROOT)", spec)
        self.assertNotIn('(str(REPO_ROOT / "scripts"), "project/scripts")', spec)
        validate = (PACKAGE / "validate_bundle.sh").read_text()
        self.assertIn("bundle_data.TEST_HARNESS_FILES", validate)
        self.assertIn("Test-only harness is bundled", validate)


if __name__ == "__main__":
    unittest.main()
