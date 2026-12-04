import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from OCP.BRep import BRep_Builder
from OCP.TopoDS import TopoDS_Compound

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase1"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sheet_metal as sm
import viewer


class SheetMetalCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.session = viewer.Session(document_backup_path=Path(self.temporary.name) / "saved.json")
        self.session.dag.load_definitions([])

    def test_kernel_volume_uses_canonical_solid_integrator(self):
        solid = self.session.dag.safe.box((0, 0, 0), 2, 3, 4)
        self.assertEqual(sm.kernel.mass(solid.raw), solid.volume())
        with patch.object(sm.kernel.Solid, "volume", autospec=True, return_value=12.5) as volume:
            self.assertEqual(sm.kernel.mass(solid.raw), 12.5)
            volume.assert_called_once()
            self.assertTrue(volume.call_args.args[0].raw.IsSame(solid.raw))
        with patch.object(sm.kernel.Solid, "volume", side_effect=ValueError("volume failure")):
            with self.assertRaisesRegex(ValueError, "volume failure"):
                sm.kernel.mass(solid.raw)

    def test_empty_kernel_volume_uses_canonical_zero(self):
        shape = TopoDS_Compound()
        BRep_Builder().MakeCompound(shape)
        self.assertEqual(sm.kernel.mass(shape), 0)

    def test_sheet_form_and_native_metadata_survive_replay_and_open(self):
        self.session.apply("box", {"length": 2, "width": 3, "height": 4})
        original = self.session.dag.active_body_id
        self.session.apply("sm_rule", {"rule": sm.default_rule()})
        self.session.apply("sm_base_flange", {"rule": "Default", "profile": [[0, 0], [10, 0], [10, 5], [0, 5]]})
        sheet = self.session.dag.active_body_id
        self.session.apply("form_box", {})
        self.session.apply("form_to_brep", {"form_id": self.session.dag.active_form_id})
        form_body = self.session.dag.active_body_id
        self.assertEqual(self.session.dag.body_ops[sheet], "sm_base_flange")
        self.session.edit(sheet, {"profile": [[0, 0], [12, 0], [12, 5], [0, 5]]})
        expected = {body_id: body.volume() for body_id, body in self.session.dag.bodies.items()}
        self.assertEqual(set(expected), {original, sheet, form_body})
        self.assertTrue(self.session.dag.bodies[original].native_exact)
        self.assertFalse(self.session.dag.bodies[form_body].native_exact)
        reopened = viewer.Session(document_backup_path=Path(self.temporary.name) / "reopened.json")
        reopened.load_document(json.loads(self.session.save_document_to_backup()))
        self.assertEqual(reopened.payload()["sheet_metal"], self.session.payload()["sheet_metal"])
        self.assertEqual(reopened.dag.body_ops[sheet], "sm_base_flange")
        self.assertEqual({body_id: body.volume() for body_id, body in reopened.dag.bodies.items()}, expected)


if __name__ == "__main__":
    unittest.main()
