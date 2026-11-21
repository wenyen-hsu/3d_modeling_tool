from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


class MeshImportWiringTests(unittest.TestCase):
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
