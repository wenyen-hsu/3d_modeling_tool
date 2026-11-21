from __future__ import annotations

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class MeshImportWiringTests(unittest.TestCase):
    def test_mesh_dynamic_messages_resolve_before_join_and_use_translated_status(self) -> None:
        html = (ROOT / "scripts/phase1/static/index.html").read_text(encoding="utf-8")
        warnings = html.split("function meshWarnings(body) {", 1)[1].split("function renderMeshBodies", 1)[0]
        self.assertNotIn("localized(", warnings)
        for key in ("open_warning", "nonmanifold_warning", "degenerate_warning", "no_warnings"):
            self.assertIn(f'workbenchUI.t("workbench.mesh_{key}"', warnings)
        upload = html.split("async function insertMeshFile(file) {", 1)[1].split('document.getElementById("insert-mesh")', 1)[0]
        self.assertNotIn("status.textContent", upload)
        for key in ("uploading", "imported", "import_failed"):
            self.assertIn(f'setMeshImportStatus("workbench.mesh_{key}"', upload)

    def test_mesh_status_descriptor_is_rendered_again_on_language_change(self) -> None:
        html = (ROOT / "scripts/phase1/static/index.html").read_text(encoding="utf-8")
        self.assertIn("let meshImportStatus = null;", html)
        self.assertIn("meshImportStatus = localized(key, params);", html)
        self.assertIn('addEventListener("workbench:languagechange", renderMeshImportStatus)', html)
        render = html.split("function renderMeshImportStatus() {", 1)[1].split("function setMeshImportStatus", 1)[0]
        self.assertIn("if (!meshImportStatus) return;", render)
        self.assertIn("setText(status, meshImportStatus.$message, meshImportStatus.params);", render)
        self.assertIn('status.classList.toggle("error", meshImportStatus.$message === "workbench.mesh_import_failed")', render)

    def test_mesh_rows_refresh_on_language_change_and_history_has_translated_label(self) -> None:
        html = (ROOT / "scripts/phase1/static/index.html").read_text(encoding="utf-8")
        locale = (ROOT / "scripts/phase1/static/ui-i18n.js").read_text(encoding="utf-8")
        listeners = re.findall(
            r'addEventListener\("workbench:languagechange", \(\) => \{(.*?)\n    \}\);',
            html,
            re.DOTALL,
        )
        self.assertTrue(any("renderMeshBodies(current)" in listener for listener in listeners))
        self.assertIn('mesh_insert: "workbench.insert_mesh"', html)
        self.assertIn('insert_mesh: "Insert Mesh"', locale)
        self.assertIn('insert_mesh: "插入網格"', locale)

    def test_shared_insert_mesh_control_posts_and_renders_separate_bodies(self) -> None:
        html = (ROOT / "scripts/phase1/static/index.html").read_text(encoding="utf-8")
        self.assertIn('id="insert-mesh"', html)
        self.assertIn('id="mesh-file-input" type="file" accept=".stl,.obj,.3mf', html)
        self.assertIn('id="mesh-units"', html)
        self.assertIn('id="mesh-scale"', html)
        self.assertIn('fetch(`/api/mesh/import?${query}`', html)
        self.assertIn('kind: "mesh_body"', html)
        self.assertIn('side: THREE.DoubleSide', html)
        self.assertIn('function renderMeshBodies(mesh)', html)
        self.assertIn('mesh.scene_bbox ||', html)

    def test_mesh_control_has_both_tracker_ids_and_both_locales(self) -> None:
        html = (ROOT / "scripts/phase1/static/index.html").read_text(encoding="utf-8")
        locale = (ROOT / "scripts/phase1/static/ui-i18n.js").read_text(encoding="utf-8")
        for command_id in (
            "CMD-SU-SURFACE-FORM-MESH-MESH-INSERT",
            "CMD-AS-CMDP-AS-ASSEMBLIES-INSPECTION-EXCHANGE-INSERT-TOOLS-SUPPLIER-CONTENT-INSERT-MESH",
        ):
            self.assertIn(command_id, html)
        self.assertEqual(locale.count('mesh_bodies_title:'), 2)
        self.assertEqual(locale.count('insert_mesh:'), 2)


if __name__ == "__main__":
    unittest.main()
