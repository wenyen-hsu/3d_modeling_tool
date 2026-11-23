from __future__ import annotations

import copy
import hashlib
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

from OCP.BRep import BRep_Builder
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.BRepTools import BRepTools
from OCP.Bnd import Bnd_Box
from OCP.GProp import GProp_GProps
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Shape

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase1"))

import viewer
import sheet_metal as sm
import test_f2_thread_rows as thread_rows

BA = math.pi / 2 * (2 + .42 * 1.5)


class Round2SheetRowTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.session = viewer.Session(document_backup_path=Path(self.directory.name) / "saved.json")
        self.session.apply("sm_rule", {"rule": sm.default_rule()})

    def read_shape(self, solid, name):
        path = Path(self.directory.name) / (name + ".brep")
        BRepTools.Write_s(solid.raw, str(path))
        shape = TopoDS_Shape()
        self.assertTrue(BRepTools.Read_s(shape, str(path), BRep_Builder()))
        self.assertTrue(BRepCheck_Analyzer(shape).IsValid())
        return shape

    def check_flat(self, params, length, width):
        model = viewer._hist._sheet.frozen_model(params)
        shape = self.read_shape(sm.kernel.build(model, flat=True)["solid"], "flat")
        bounds = Bnd_Box()
        BRepBndLib.AddOptimal_s(shape, bounds, False, False)
        values = bounds.Get()
        sizes = sorted(values[i+3] - values[i] for i in range(3))
        for value, expected in zip(sizes, sorted((1.5, length, width))):
            self.assertAlmostEqual(value, expected, delta=1e-6)
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape, props)
        self.assertAlmostEqual(props.Mass(), length * width * 1.5, delta=1e-5)

    def test_CMD_HI_CMDP_HI_SHEET_METAL_PARAMETERS_TIMELINE_FLAT_PATTERN_UPDATE_FLAT_PATTERN_missing_version(self):
        self.session.apply("sm_contour_flange", {"rule": "Default", "path": [[0, 0], [20, 0], [20, 30]], "width": 100})
        body = self.session.dag.active_body_id
        self.session.apply("sm_flat_pattern", {"body_id": body})
        flat = self.session.dag.order[-1]
        self.session.edit(body, {"path": [[0, 0], [20, 0], [20, 35]]})
        self.check_flat(self.session.dag.nodes[flat].params, 50 + BA, 100)
        self.session.apply("sm_update_flat_pattern", {"flat_id": flat})
        update = self.session.dag.order[-1]
        self.session.save_document_to_backup()
        reopened = viewer.Session()
        reopened.load_document(json.loads(self.session.document_backup_path.read_bytes()))
        self.check_flat(reopened.dag.nodes[update].params, 55 + BA, 100)
        source = reopened.dag.sheet_metal["sheets"][body]
        malformed = sm.sm_flat_pattern(source)
        flat_id = next(iter(malformed.flat_patterns))
        malformed.flat_patterns[flat_id]["snapshot"] = copy.deepcopy(reopened.dag.nodes[flat].params["snapshot"])
        self.assertTrue(sm.flat_pattern_stale(malformed, flat_id))
        del malformed.flat_patterns[flat_id]["snapshot"]["source_revision"]
        original = copy.deepcopy(malformed)
        before_formed = thread_rows.brep_sha(malformed.solid)
        before_flat = thread_rows.brep_sha(sm.kernel.build(malformed, flat=True)["solid"])
        with self.assertRaisesRegex(ValueError, "flat pattern source model version is missing or invalid"):
            sm.sm_update_flat_pattern(malformed, flat_id)
        self.assertEqual(malformed, original)
        self.assertEqual(thread_rows.brep_sha(malformed.solid), before_formed)
        self.assertEqual(thread_rows.brep_sha(sm.kernel.build(malformed, flat=True)["solid"]), before_flat)
        with self.assertRaises(ValueError):
            sm.validate_model(malformed)
        with self.assertRaisesRegex(ValueError, "flat pattern source model version is missing or invalid"):
            viewer._hist._sheet.prepare("sm_update_flat_pattern", {"flat_id": flat_id},
                {"flat_patterns": {flat_id: malformed.flat_patterns[flat_id]}, "sheets": {body: malformed}})

    def test_CMD_HI_CMDP_HI_SHEET_METAL_PARAMETERS_TIMELINE_FLANGE_EDGE_FLANGE_short_edge(self):
        self.session.apply("sm_base_flange", {"rule": "Default", "profile": [[0, 0], [1, 0], [1, 50], [0, 50]]})
        body = self.session.dag.active_body_id
        self.assertLess(1, 1.5)
        error = thread_rows.ThreadRowTests.assert_rejected_unchanged(self, self.session,
            lambda: self.session.apply("sm_edge_flange", {"body_id": body, "edge": 0, "angle": 90, "height": 20}))
        self.assertIn("too short", error)
        self.session.apply("sm_base_flange", {"rule": "Default", "profile": [[0, 0], [100, 0], [100, 50], [0, 50]]})
        body = self.session.dag.active_body_id
        self.session.apply("sm_edge_flange", {"body_id": body, "edge": 0, "angle": 90, "height": 20, "height_datum": "tangent"})
        self.session.apply("sm_flat_pattern", {"body_id": body})
        flat = self.session.dag.order[-1]
        self.session.save_document_to_backup()
        reopened = viewer.Session()
        reopened.load_document(json.loads(self.session.document_backup_path.read_bytes()))
        shape = self.read_shape(reopened.dag.bodies[body], "flange")
        radii = set()
        explorer = TopExp_Explorer(shape, TopAbs_FACE)
        while explorer.More():
            surface = BRepAdaptor_Surface(TopoDS.Face_s(explorer.Current()))
            if surface.GetType() == GeomAbs_Cylinder:
                radii.add(round(surface.Cylinder().Radius(), 7))
            explorer.Next()
        self.assertEqual(radii, {2, 3.5})
        self.check_flat(reopened.dag.nodes[flat].params, 70 + BA, 100)

    def test_CMD_HI_CMDP_HI_SHEET_METAL_PARAMETERS_TIMELINE_FLAT_PATTERN_UPDATE_FLAT_PATTERN_session_versionless_atomic(self):
        self.session.apply("sm_contour_flange", {"rule": "Default", "path": [[0, 0], [20, 0], [20, 30]], "width": 100})
        body = self.session.dag.active_body_id
        self.session.apply("sm_flat_pattern", {"body_id": body})
        flat = self.session.dag.order[-1]
        self.session.edit(body, {"path": [[0, 0], [20, 0], [20, 35]]})
        self.assertTrue(next(p for p in self.session.payload()["sheet_metal"]["flat_patterns"] if p["id"] == flat)["stale"])
        saved_path = Path(self.directory.name) / "native-document.json"
        saved = viewer._encode_document(self.session.save_document())[1]
        viewer._atomic_write_bytes(saved_path, saved)
        self.session.save_document_to_backup()
        backup = self.session.document_backup_path.read_bytes()
        saved_sha = hashlib.sha256(saved).hexdigest()
        backup_sha = hashlib.sha256(backup).hexdigest()

        del self.session.dag.sheet_metal["flat_patterns"][flat]["snapshot"]["source_revision"]
        self.assertNotIn("source_revision", self.session.dag.sheet_metal["flat_patterns"][flat]["snapshot"])
        signature = self.session.document_signature()
        sheet_state = copy.deepcopy(self.session.dag.sheet_metal)
        sheet_payload = copy.deepcopy(self.session.dag.sheet_metal_payload)
        undo, redo = copy.deepcopy((self.session.undo_stack, self.session.redo_stack))
        filtered_selection = copy.deepcopy(self.session.filtered_selection)

        def native_readback():
            frozen = viewer._hist._sheet.frozen_model(self.session.dag.nodes[flat].params)
            solids = {"formed": self.session.dag.bodies[body], "flat": sm.kernel.build(frozen, flat=True)["solid"]}
            measured = {}
            for name, solid in solids.items():
                shape = self.read_shape(solid, "versionless-" + name)
                props = GProp_GProps()
                BRepGProp.VolumeProperties_s(shape, props)
                read_solid = self.session.dag.safe.Solid("occt", shape, native_exact=True)
                measured[name] = (thread_rows.brep_sha(read_solid), props.Mass())
            return measured

        native_before = native_readback()
        self.check_flat(self.session.dag.nodes[flat].params, 50 + BA, 100)
        with self.assertRaisesRegex(viewer.HistoryReplayError, "^flat pattern source model version is missing or invalid$"):
            self.session.apply("sm_update_flat_pattern", {"flat_id": flat})
        self.assertEqual(self.session.document_signature(), signature)
        self.assertEqual(self.session.dag.sheet_metal, sheet_state)
        self.assertEqual(self.session.dag.sheet_metal_payload, sheet_payload)
        self.assertEqual((self.session.undo_stack, self.session.redo_stack), (undo, redo))
        self.assertEqual(self.session.filtered_selection, filtered_selection)
        self.assertEqual(native_readback(), native_before)
        self.check_flat(self.session.dag.nodes[flat].params, 50 + BA, 100)
        self.assertEqual(viewer._encode_document(self.session.save_document())[1], saved)
        self.assertEqual(saved_path.read_bytes(), saved)
        self.assertEqual(hashlib.sha256(saved_path.read_bytes()).hexdigest(), saved_sha)
        self.assertEqual(self.session.document_backup_path.read_bytes(), backup)
        self.assertEqual(hashlib.sha256(self.session.document_backup_path.read_bytes()).hexdigest(), backup_sha)
        self.session.save_document_to_backup()
        self.assertEqual(self.session.document_backup_path.read_bytes(), backup)
        self.assertEqual(hashlib.sha256(self.session.document_backup_path.read_bytes()).hexdigest(), backup_sha)
        self.assertEqual(self.session.document_signature(), signature)


if __name__ == "__main__":
    unittest.main()
