from __future__ import annotations

import copy
import hashlib
from http.server import ThreadingHTTPServer
import math
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import urlopen

from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase1"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sheet_metal as sm
import viewer
from viewer import HistoryReplayError, Session, _document_content_digest, _hist


BA = 1.315 * math.pi


class SheetMetalSessionTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.backup = Path(self.home.name) / "saved.json"
        self.session = Session(document_backup_path=self.backup)
        self.session.apply("sm_rule", {"rule": sm.default_rule()})

    def apply(self, op, **params):
        return self.session.apply(op, params)

    def base(self, length=100, width=50):
        self.apply("sm_base_flange", rule="Default", profile=[[0, 0], [length, 0], [length, width], [0, width]])
        return self.session.dag.active_body_id

    def contour(self, last=30):
        self.apply("sm_contour_flange", rule="Default", path=[[0, 0], [20, 0], [20, last]], width=100)
        return self.session.dag.active_body_id

    def corner(self, inset=False):
        body = self.base()
        self.apply("sm_edge_flange", body_id=body, edge=0, angle=90, height=20)
        args = {"offsets": {"start": 0, "end": 5}} if inset else {}
        self.apply("sm_edge_flange", body_id=body, edge=3, angle=90, height=20, **args)
        return body

    def flat(self, body):
        self.apply("sm_flat_pattern", body_id=body)
        return self.session.dag.order[-1]

    def sheet(self, body):
        return next(item for item in self.session.payload()["sheet_metal"]["sheets"] if item["id"] == body)

    def pattern(self, flat):
        return next(item for item in self.session.payload()["sheet_metal"]["flat_patterns"] if item["id"] == flat)

    def near(self, actual, expected):
        self.assertAlmostEqual(actual, expected, delta=1e-6)

    def rejected(self, op, params, message=None):
        self.session.save_document_to_backup()
        document = self.session._document_bytes()[1]
        backup_hash = hashlib.sha256(self.backup.read_bytes()).hexdigest()
        state = {
            "sheet": copy.deepcopy(self.session.payload()["sheet_metal"]),
            "active": self.session.dag.active_body_id,
            "selection": copy.deepcopy(self.session.dag.selection),
            "bodies": {key: (body.volume(), body.bounding_box()) for key, body in self.session.dag.bodies.items()},
        }
        with self.assertRaises(HistoryReplayError) as caught:
            self.session.apply(op, params)
        if message:
            self.assertIn(message, str(caught.exception))
        self.assertEqual(self.session._document_bytes()[1], document)
        self.assertEqual(hashlib.sha256(self.backup.read_bytes()).hexdigest(), backup_hash)
        self.assertEqual(self.session.payload()["sheet_metal"], state["sheet"])
        self.assertEqual(self.session.dag.active_body_id, state["active"])
        self.assertEqual(self.session.dag.selection, state["selection"])
        self.assertEqual({key: (body.volume(), body.bounding_box()) for key, body in self.session.dag.bodies.items()}, state["bodies"])

    def test_rule_parameters_valid(self):
        rule = copy.deepcopy(sm.default_rule())
        rule["description"] = "replacement"
        payload = self.apply("sm_rule", rule=rule, id="Default")
        self.assertEqual(payload["sheet_metal"]["rules"]["Default"], rule)
        self.assertEqual(len(payload["sheet_metal"]["rules"]), 1)
        body = self.contour()
        bend = self.sheet(body)["bends"][0]
        self.near(bend["R"] + bend["K"] * 1.5, 2.63)
        self.near(bend["BA"], 4.131194)

    def test_rule_parameters_invalid(self):
        for key, value in (("thickness", 0), ("k_factor", 1.2)):
            bad = sm.default_rule()
            bad[key] = value
            self.rejected("sm_rule", {"rule": bad})

    def test_unfold_method_valid(self):
        rule = sm.default_rule()
        rule["unfold"] = {"method": "bend_table", "table": "fixture"}
        self.apply("sm_rule", rule=rule, tables={"fixture": [
            {"thickness": 1.5, "bend_radius": 2, "angle": 90, "allowance": BA}]})
        body = self.contour()
        pattern = self.pattern(self.flat(body))
        self.near(pattern["length"], 54.131194)
        self.near(self.sheet(body)["bends"][0]["BA"], BA)
        self.assertNotIn("k_factor", rule["unfold"])

    def test_unfold_method_invalid(self):
        rule = sm.default_rule()
        rule["unfold"] = {"method": "bend_table", "table": "missing"}
        self.rejected("sm_rule", {"rule": rule}, "missing bend table")
        self.apply("sm_rule", rule=rule, tables={"missing": []})
        self.rejected("sm_contour_flange", {"rule": "Default", "path": [[0, 0], [20, 0], [20, 30]], "width": 100}, "missing bend table row")

    def test_bend_relief_valid(self):
        body = self.base(110)
        self.apply("sm_edge_flange", body_id=body, edge=0, angle=90, height=20, offsets={"start": 5, "end": 5})
        model = self.session.dag.sheet_metal["sheets"][body]
        self.assertEqual(len(model.cuts), 2)
        self.near(self.sheet(body)["measurements"]["gaps"]["f0/f1"], math.sqrt(8))
        base = sm.kernel.build(model)["pieces"]["f0"]
        lengths = sm.kernel.measurements(base)["edge_lengths"]
        for expected in (2, 3):
            self.assertTrue(any(abs(value - expected) < 1e-6 for value in lengths))

    def test_bend_relief_invalid(self):
        body = self.base()
        rule = sm.default_rule()
        rule["bend_relief"].update(width=0, depth=100)
        self.rejected("sm_rule", {"rule": rule})
        rule["bend_relief"].update(width=2, depth=50)
        self.apply("sm_rule", rule=rule)
        # Existing sheets retain their creation-time rule snapshot.
        body = self.base()
        self.rejected("sm_edge_flange", {"body_id": body, "edge": 0, "angle": 90, "height": 20, "offsets": {"start": 5, "end": 5}}, "relief depth")

    def test_two_bend_corner_relief_valid(self):
        body = self.corner()
        self.apply("sm_corner_relief", body_id=body, bends=["b0", "b1"], shape="round", size=2)
        sheet = self.sheet(body)
        self.assertEqual(len(sheet["bends"]), 2)
        self.assertGreaterEqual(sheet["measurements"]["gaps"]["f1/f2"], 0)
        self.assertEqual(self.session.dag.sheet_metal["sheets"][body].cuts[-1]["shape"], "round")

    def test_two_bend_corner_relief_invalid(self):
        body = self.corner(inset=True)
        self.rejected("sm_corner_relief", {"body_id": body, "bends": ["b0", "b1"], "shape": "round", "size": 2}, "common corner")

    def three_corner(self, parallel=False):
        body = self.corner()
        if parallel:
            self.apply("sm_edge_flange", body_id=body, edge=2, angle=90, height=20)
        else:
            self.apply("sm_edge_flange", body_id=body, face="f1", edge=3, angle=-90, height=20)
        return body

    def test_flange_on_flange_valid_and_invalid(self):
        body = self.corner()
        self.assertEqual(self.sheet(body)["face_ids"], ["f0", "f1", "f2"])
        for face, edge, angle, message in (
                ("missing", 0, 90, "unknown flange face"),
                ("f1", 2, 90, "attached parent-bend edge"),
                ("f1", 3, 90, "self-intersecting")):
            self.rejected("sm_edge_flange", dict(body_id=body, face=face, edge=edge, angle=angle, height=20), message)
        self.apply("sm_edge_flange", body_id=body, face="f1", edge=3, angle=-90, height=20)
        self.assertEqual(self.sheet(body)["bends"][-1]["parent"], "f1")
        self.assertEqual(self.sheet(body)["face_ids"], ["f0", "f1", "f2", "f3"])
        self.rejected("sm_edge_flange", dict(body_id=body, face="f1", edge=3, angle=-90, height=20), "already has a bend")

    def test_three_bend_modes_roundtrip_undo_and_flat(self):
        body = self.three_corner()
        for mode in sm.CORNER_MODES:
            with self.subTest(mode=mode):
                before = copy.deepcopy(self.session.payload()["sheet_metal"])
                self.apply("sm_corner_relief", body_id=body, bends=["b0", "b1", "b2"], shape=mode, size=2)
                sheet = self.sheet(body)
                metrics = sheet["measurements"]
                self.assertTrue(metrics["folded_valid"] and metrics["flat_valid"])
                self.assertEqual(metrics["relief_cut_area"] == 0, mode == "no_replacement")
                self.assertEqual(len(metrics["corner_clearances"]), 3)
                self.assertTrue(all(gap > 0 for gap in metrics["corner_clearances"].values()))
                self.session.undo()
                self.assertEqual(self.session.payload()["sheet_metal"], before)
                self.session.redo()
                self.assertEqual(self.sheet(body), sheet)
                flat = self.flat(body)
                expected = copy.deepcopy(self.session.payload()["sheet_metal"])
                self.session.save_document_to_backup()
                document = self.session.save_document()
                self.session.load_document(document)
                self.assertEqual(self.session.payload()["sheet_metal"], expected)
                self.assertGreater(self.pattern(flat)["area"], 0)
                self.session.undo()
                self.session.undo()
                self.assertEqual(self.session.payload()["sheet_metal"], before)

    def test_three_bend_step_exports_have_independent_readback_volume(self):
        body_id = self.three_corner()
        server = ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.object(viewer, "SESSION", self.session):
                for mode in sm.CORNER_MODES:
                    with self.subTest(mode=mode):
                        self.apply("sm_corner_relief", body_id=body_id, bends=["b0", "b1", "b2"], shape=mode, size=2)
                        body = self.session.dag.body
                        for scope in ("active", "all"):
                            expected = body.volume() if scope == "active" else sum(solid.volume() for solid in self.session.dag.bodies.values())
                            with urlopen(f"http://127.0.0.1:{server.server_port}/api/step/export?scope={scope}", timeout=30) as response:
                                self.assertEqual(response.status, 200)
                                self.assertEqual(response.headers["Content-Type"], "application/step")
                                path = Path(self.home.name) / f"{mode}-{scope}.step"
                                path.write_bytes(response.read())
                            reader = STEPControl_Reader()
                            self.assertEqual(reader.ReadFile(str(path)), IFSelect_RetDone)
                            self.assertGreater(reader.TransferRoots(), 0)
                            shape = reader.OneShape()
                            self.assertTrue(BRepCheck_Analyzer(shape).IsValid())
                            properties = GProp_GProps()
                            BRepGProp.VolumeProperties_s(shape, properties)
                            self.near(properties.Mass(), expected)
                            print(f"SHEET_METAL_STEP_READBACK mode={mode} scope={scope} expected={expected:.9f} actual={properties.Mass():.9f}", flush=True)
                        self.assertIsInstance(body, self.session.dag.safe.Solid)
                        self.assertEqual(body.native_exact, self.session.dag.sheet_metal["sheets"][body_id].solid.native_exact)
                        self.session.undo()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_three_bend_invalid_modes_are_atomic(self):
        body = self.three_corner(parallel=True)
        for mode in sm.CORNER_MODES:
            self.rejected("sm_corner_relief", dict(body_id=body, bends=["b0", "b1", "b2"], shape=mode, size=2),
                          "degenerate 3-bend corner: bend b0 direction is collinear/parallel with bend b2")
        self.rejected("sm_corner_relief", dict(body_id=body, bends=["b0", "b0", "missing"]),
                      "three distinct known bends")

    def test_legacy_sheet_document_keeps_revision_and_omitted_face(self):
        rule = sm.default_rule()
        rule.pop("corner_relief_3")
        self.apply("sm_rule", rule=rule)
        body = self.base()
        self.apply("sm_edge_flange", body_id=body, edge=0, angle=90, height=20)
        revision = self.sheet(body)["revision"]
        document = self.session.save_document()
        self.session.load_document(document)
        self.assertEqual(self.sheet(body)["revision"], revision)
        self.assertNotIn("corner_relief_3", self.session.dag.sheet_metal["sheets"][body].rule)
        self.assertNotIn("face", self.session.payload()["history"][-1]["params"])

    def test_base_flange_valid(self):
        before = len(self.session.dag.bodies)
        body = self.base()
        self.assertEqual(len(self.session.dag.bodies), before + 1)
        sheet = self.sheet(body)
        self.near(sheet["measurements"]["volume"], 7500)
        self.near(max(sheet["measurements"]["face_areas"]), 5000)
        self.near(sheet["thickness"], 1.5)
        self.assertTrue(self.session.dag.body_meshes[body]["positions"])

    def test_base_flange_invalid(self):
        self.rejected("sm_base_flange", {"rule": "Default", "profile": [[0, 0], [10, 10], [0, 10], [10, 0]]})

    def test_edge_flange_valid(self):
        body = self.base()
        self.apply("sm_edge_flange", body_id=body, edge=0, angle=90, height=20, height_datum="tangent")
        self.near(self.sheet(body)["bends"][0]["BA"], BA)
        flat = self.pattern(self.flat(body))
        self.near(flat["length"], 50 + 20 + BA)
        self.near(flat["width"], 100)

    def test_edge_flange_invalid(self):
        body = self.base(1.5)
        self.rejected("sm_edge_flange", {"body_id": body, "edge": 0, "angle": 90, "height": 20}, "too short")

    def test_contour_flange_valid(self):
        body = self.contour()
        flat = self.pattern(self.flat(body))
        self.near(flat["length"], 54.131194)
        self.near(flat["width"], 100)
        self.assertEqual(self.sheet(body)["faces"], 2)

    def test_contour_flange_invalid(self):
        for path in ([[0, 0], [0, 0], [20, 30]], [[0, 0], [20, 20], [0, 20], [20, 0]]):
            self.rejected("sm_contour_flange", {"rule": "Default", "path": path, "width": 50})

    def test_override_rules_valid(self):
        body = self.base()
        self.apply("sm_edge_flange", body_id=body, edge=0, angle=90, height=20)
        self.apply("sm_edge_flange", body_id=body, edge=2, angle=90, height=20, override={"bend_radius": 3})
        bends = self.sheet(body)["bends"]
        self.near(bends[0]["R"], 2)
        self.near(bends[1]["R"] + bends[1]["K"] * 1.5, 3.63)
        self.near(bends[1]["BA"], 1.815 * math.pi)
        self.near(self.sheet(body)["thickness"], 1.5)

    def test_override_rules_invalid(self):
        body = self.base()
        for override in ({"bend_radius": -1}, {"k_factor": float("inf")}, {"thickness": 2}):
            self.rejected("sm_edge_flange", {"body_id": body, "edge": 0, "angle": 90, "height": 20, "override": override})

    def test_rip_valid(self):
        body = self.base()
        self.apply("sm_rip", body_id=body, start=[0, 25], end=[100, 25])
        measured = self.sheet(body)["measurements"]
        self.assertEqual(measured["solid_count"], 2)
        self.near(measured["volume"], (5000 - 50) * 1.5)
        self.assertEqual(self.session.dag.sheet_metal["sheets"][body].cuts[-1]["kind"], "rip")

    def test_rip_invalid(self):
        body = self.base()
        self.rejected("sm_rip", {"body_id": body, "start": [200, 200], "end": [300, 200]}, "does not intersect")

    def test_unfold_valid(self):
        body = self.contour()
        self.apply("sm_unfold", body_id=body, bend_id="b0")
        self.assertEqual(self.sheet(body)["bends"][0]["state"], "unfolded")
        lo, hi = self.session.dag.bodies[body].bounding_box()
        self.near(hi[0] - lo[0], 54.131194)

    def test_unfold_invalid(self):
        body = self.contour()
        self.rejected("sm_unfold", {"body_id": body, "bend_id": "f0"}, "not a bend")

    def test_refold_valid(self):
        body = self.contour()
        before = self.sheet(body)["measurements"]
        self.apply("sm_unfold", body_id=body, bend_id="b0")
        self.apply("sm_refold", body_id=body, bend_id="b0")
        self.assertEqual(self.sheet(body)["measurements"], before)
        self.near(self.sheet(body)["bends"][0]["R"], 2)
        self.near(self.pattern(self.flat(body))["length"], 54.131194)

    def test_refold_invalid(self):
        body = self.contour()
        self.rejected("sm_refold", {"body_id": body, "bend_id": "b0"}, "already folded")

    def test_flat_pattern_create_valid(self):
        body = self.contour()
        bodies = set(self.session.dag.bodies)
        flat = self.pattern(self.flat(body))
        self.assertFalse(flat["stale"])
        self.near(flat["length"], 54.131194)
        self.near(flat["width"], 100)
        self.assertEqual(flat["source_body_id"], body)
        self.assertTrue(flat["mesh"]["positions"])
        self.assertEqual(set(self.session.dag.bodies), bodies)
        self.assertEqual(flat["snapshot"]["bend_lines"][0]["direction"], "up")

    def test_flat_pattern_create_invalid(self):
        self.rejected("sm_flat_pattern", {"body_id": self.session.dag.active_body_id}, "requires a sheet")
        body = self.contour()
        self.flat(body)
        self.rejected("sm_flat_pattern", {"body_id": body}, "only one")

    def test_flat_pattern_update_valid(self):
        body = self.contour()
        flat = self.flat(body)
        node = copy.deepcopy(self.session.dag.nodes[flat].params)
        self.session.edit(body, {"path": [[0, 0], [20, 0], [20, 35]]})
        self.assertEqual(self.session.dag.nodes[flat].params, node)
        self.assertTrue(self.pattern(flat)["stale"])
        self.near(self.pattern(flat)["length"], 54.131194)
        self.apply("sm_update_flat_pattern", flat_id=flat)
        self.assertFalse(self.pattern(flat)["stale"])
        self.near(self.pattern(flat)["length"], 59.131194)
        self.near(self.sheet(body)["bends"][0]["BA"], BA)

    def test_flat_pattern_update_invalid(self):
        body = self.contour()
        flat = self.flat(body)
        self.apply("translate", offset=[1, 0, 0])
        self.assertTrue(self.pattern(flat)["stale"])
        self.rejected("sm_update_flat_pattern", {"flat_id": flat}, "requires a sheet")

    def test_flat_pattern_delete_valid(self):
        body = self.contour()
        flat = self.flat(body)
        before = self.sheet(body)
        self.apply("sm_delete_flat_pattern", flat_id=flat)
        self.assertEqual(self.session.payload()["sheet_metal"]["flat_patterns"], [])
        self.assertEqual(self.sheet(body), before)

    def test_flat_pattern_delete_invalid(self):
        body = self.contour()
        self.flat(body)
        before = copy.deepcopy(self.session.payload()["history"])
        self.rejected("sm_delete_flat_pattern", {"flat_id": body}, "not a flat")
        self.assertEqual(self.session.payload()["history"], before)

    def test_flat_pattern_delete_other_body_invalid(self):
        body = self.contour()
        self.flat(body)
        self.apply("box", length=10, width=10, height=10, new_body=True)
        other = self.session.dag.active_body_id
        before = copy.deepcopy(self.session.payload()["history"])
        self.rejected("sm_delete_flat_pattern", {"flat_id": other}, "not a flat")
        self.assertEqual(self.session.payload()["history"], before)

    def test_flat_dimensions_display_without_tolerance_gap(self):
        for leg, display in ((30, "54.131194"), (35, "59.131194")):
            body = self.contour(leg)
            pattern = self.pattern(self.flat(body))
            self.assertLess(abs(pattern["length"] - (20 + leg + BA)), 1e-6)
            self.assertLess(abs(pattern["width"] - 100), 1e-6)
            self.assertEqual(f'{pattern["length"]:.6f}', display)

    def test_convert_valid(self):
        self.apply("box", length=100, width=50, height=1.5, origin=[7, 11, 13], new_body=True)
        body = self.session.dag.active_body_id
        before = self.session.dag.body.bounding_box()
        self.apply("sm_convert", body_id=body, rule="Default")
        for actual, expected in zip(self.session.dag.body.bounding_box(), before):
            for coordinate, original in zip(actual, expected):
                self.near(coordinate, original)
        self.near(self.sheet(body)["thickness"], 1.5)
        self.near(self.sheet(body)["measurements"]["volume"], 7500)

    def test_convert_invalid(self):
        self.apply("box", length=100, width=50, height=1.5, origin=[0, 0, 0], new_body=True)
        target = self.session.dag.active_body_id
        self.apply("box", length=50, width=50, height=1.5, origin=[50, 0, 1.5], new_body=True)
        tool = self.session.dag.active_body_id
        self.apply("combine", operation="union", target_body_id=target, tool_body_ids=[tool], keep_tools=False)
        self.rejected("sm_convert", {"body_id": target, "rule": "Default"}, "uniform thickness")

    def test_fold_valid(self):
        body = self.base(50 + BA, 100)
        self.apply("sm_fold", body_id=body, face="f0", line=[[20 + BA / 2, 0], [20 + BA / 2, 100]], angle=90)
        self.near(self.sheet(body)["bends"][0]["BA"], BA)
        self.near(self.pattern(self.flat(body))["length"], 54.131194)

    def test_fold_invalid(self):
        body = self.base()
        for angle, radius in ((90, -1), (180, 2)):
            self.rejected("sm_fold", {"body_id": body, "face": "f0", "line": [[50, 0], [50, 50]], "angle": angle, "bend_radius": radius})

    def test_roundtrip_undo_redo_and_frozen_mesh(self):
        body = self.contour()
        flat = self.flat(body)
        original = self.pattern(flat)
        self.session.edit(body, {"path": [[0, 0], [20, 0], [20, 35]]})
        self.assertEqual(self.pattern(flat)["mesh"], original["mesh"])
        self.assertTrue(self.pattern(flat)["stale"])
        self.session.undo()
        self.assertFalse(self.pattern(flat)["stale"])
        self.session.redo()
        self.assertTrue(self.pattern(flat)["stale"])
        self.apply("sm_update_flat_pattern", flat_id=flat)
        document = self.session.save_document()
        reopened = Session(document_backup_path=Path(self.home.name) / "other.json")
        reopened.load_document(copy.deepcopy(document))
        self.assertEqual(reopened.save_document(), document)
        self.assertEqual(reopened.payload()["sheet_metal"], self.session.payload()["sheet_metal"])
        reopened.undo()
        self.assertTrue(reopened.payload()["sheet_metal"]["flat_patterns"][0]["stale"])
        reopened.redo()
        self.assertEqual(reopened.payload()["sheet_metal"], self.session.payload()["sheet_metal"])

    def test_edge_edit_stale_and_strict_rejected_edits(self):
        body = self.base()
        self.apply("sm_edge_flange", body_id=body, edge=0, angle=90, height=20)
        edge = self.session.dag.order[-1]
        flat = self.flat(body)
        self.session.edit(edge, {"height": 25})
        self.assertTrue(self.pattern(flat)["stale"])
        self.near(self.pattern(flat)["length"], 50 + 20 + BA)
        self.near(self.pattern(flat)["width"], 100)
        self.session.save_document_to_backup()
        before = self.session._document_bytes()[1]
        saved = self.backup.read_bytes()
        for node, args in ((edge, {"override": {"thickness": 2}}), (edge, {"unknown": 1}), (flat, {"snapshot": {}})):
            with self.assertRaises(HistoryReplayError):
                self.session.edit(node, args)
            self.assertEqual(self.session._document_bytes()[1], before)
            self.assertEqual(self.backup.read_bytes(), saved)

    def test_unknown_fields_import_and_forged_snapshot_rejected(self):
        body = self.contour()
        self.rejected("sm_flat_pattern", {"body_id": body, "snapshot": {}, "flat_source": {}}, "expected fields")
        self.rejected("sm_edge_flange", {"body_id": body, "edge": 0, "angle": 90, "height": 20, "query": {}}, "do not accept selection queries")
        flat = self.flat(body)
        self.session.save_document_to_backup()
        before = self.session._document_bytes()[1]
        backup = self.backup.read_bytes()
        for mutate in (
            lambda doc: doc["history"][-1]["params"].update(unknown=1),
            lambda doc: doc["history"][-1]["params"]["snapshot"].update(unknown=1),
            lambda doc: doc["history"][-1]["params"]["snapshot"].update(length=999),
            lambda doc: doc["history"][-1]["params"]["flat_source"]["rule"].update(unknown=1),
        ):
            document = self.session.save_document()
            mutate(document)
            document["integrity"]["digest"] = _document_content_digest(document)
            with self.assertRaises((HistoryReplayError, ValueError)):
                self.session.load_document(document)
            self.assertEqual(self.session._document_bytes()[1], before)
            self.assertEqual(self.backup.read_bytes(), backup)
        self.assertEqual(self.pattern(flat)["source_body_id"], body)

    def test_empty_non_object_and_unknown_command_parameters_are_atomic(self):
        for op in _hist._sheet.OPS:
            for params in ({}, [], {"unknown": 1}):
                with self.subTest(op=op, params=params):
                    self.rejected(op, params)

    def test_combine_accepts_sheet_body_and_invalidates_sheet_metadata(self):
        body = self.base()
        flat = self.flat(body)
        self.apply("box", length=100, width=50, height=1.5, origin=[0, 0, 1.5], new_body=True)
        tool = self.session.dag.active_body_id
        self.apply("combine", operation="union", target_body_id=body, tool_body_ids=[tool], keep_tools=False)
        self.assertIn(body, self.session.dag.bodies)
        self.assertNotIn(tool, self.session.dag.bodies)
        self.assertNotIn(body, self.session.dag.sheet_metal["sheets"])
        self.near(self.session.dag.bodies[body].volume(), 15000)
        self.assertTrue(self.pattern(flat)["stale"])
        self.rejected("sm_update_flat_pattern", {"flat_id": flat}, "requires a sheet")

    def test_late_kernel_failure_restores_document_and_redo(self):
        body = self.base()
        self.apply("sm_edge_flange", body_id=body, edge=0, angle=90, height=20)
        self.session.undo()
        self.session.save_document_to_backup()
        before = self.session._document_bytes()[1]
        backup = self.backup.read_bytes()
        with patch.object(_hist._sheet, "payload", side_effect=ValueError("injected sheet payload failure")):
            with self.assertRaises(HistoryReplayError):
                self.apply("sm_edge_flange", body_id=body, edge=0, angle=90, height=20)
        self.assertEqual(self.session._document_bytes()[1], before)
        self.assertEqual(self.backup.read_bytes(), backup)
        self.assertTrue(self.session.redo_stack)


if __name__ == "__main__":
    unittest.main()
