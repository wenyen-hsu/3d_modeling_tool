from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import backend
import bundle_data


PACKAGE = Path(__file__).resolve().parents[1]
ROOT = PACKAGE.parents[1]
PROBE = """
import importlib
import json
import sys
from pathlib import Path

package, root = map(Path, sys.argv[1:3])
modules = json.loads(sys.argv[3])
assert not any(str(root) in value for value in sys.path), sys.path
sys.path.insert(0, str(package))
import backend
viewer = backend._load_viewer(root)
assert Path(viewer.__file__).resolve() == root / 'scripts/phase1/viewer.py'
for name in ('viewer', 'history'):
    importlib.import_module(name)
imported = []
for relative in modules:
    module = importlib.import_module(relative[:-3].replace('/', '.'))
    assert Path(module.__file__).resolve() == root / relative, (relative, module.__file__)
    imported.append(relative)
print('PROJECT_IMPORTS=' + json.dumps(imported))
"""


def bootstrap_probe(package: Path, root: Path, modules: list[str]):
    with tempfile.TemporaryDirectory(prefix="packaged-import-probe-") as temporary:
        return subprocess.run([sys.executable, "-I", "-c", PROBE, str(package), str(root), json.dumps(modules)],
                              cwd=temporary, env={**os.environ, "HOME": temporary},
                              capture_output=True, text=True, timeout=90)


class ProjectModuleBootstrapTests(unittest.TestCase):
    def test_isolated_loader_then_viewer_history_and_all_integrated_modules(self):
        modules = json.loads((PACKAGE / "PROJECT_MODULES.json").read_text())
        result = bootstrap_probe(PACKAGE, ROOT, modules)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        line = next(value for value in result.stdout.splitlines() if value.startswith("PROJECT_IMPORTS="))
        self.assertEqual(json.loads(line.split("=", 1)[1]), modules)
        print(f"PROJECT_MODULE_IMPORTS count={len(modules)} isolated=true")

    def test_catalog_covers_all_production_phase_common_and_mcp_modules(self):
        ignored = {"harness.py", "exchange-open-browser.py"}
        expected = {str(path.relative_to(ROOT)) for pattern in ("phase*/*.py", "common/*.py", "mcp/*.py")
                    for path in (ROOT / "scripts").glob(pattern)
                    if not path.name.startswith(("test_", "smoke_", "benchmark_")) and path.name not in ignored}
        modules = backend._project_modules(ROOT)
        self.assertEqual(len(modules), len(set(modules)))
        self.assertEqual(set(modules), expected)
        project_modules = json.loads((PACKAGE / "PROJECT_MODULES.json").read_text())
        self.assertEqual(project_modules, modules)
        spec = (PACKAGE / "ModelingBackend.spec").read_text()
        bundled = {(Path(dest) / Path(src).name).relative_to("project").as_posix()
                   for src, dest in bundle_data.project_script_datas(ROOT)}
        for module in project_modules:
            self.assertIn(module, bundled)
        for harness in bundle_data.TEST_HARNESS_FILES:
            self.assertNotIn(harness, bundled)
        self.assertIn('(str(PACKAGE_DIR / "PROJECT_MODULES.json"), "metadata")', spec)

    def test_verifier_reports_every_missing_module_before_bootstrap(self):
        modules = json.loads((PACKAGE / "PROJECT_MODULES.json").read_text())
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(RuntimeError, "missing bundled project modules") as caught:
                backend._load_viewer(Path(temporary))
            for module in modules:
                self.assertIn(module, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
