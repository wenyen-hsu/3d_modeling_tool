import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viewer


class NativeBrepCompatibilityTests(unittest.TestCase):
    def test_tessellation_shares_one_reference_center_across_faces(self):
        safe = viewer.SESSION.dag.safe
        body = safe.box(length=10, width=10, height=10)
        with patch.object(safe, "_body_reference_center", wraps=safe._body_reference_center) as center:
            mesh = safe.tessellate(body)
        self.assertEqual(center.call_count, 1)
        self.assertEqual(len(mesh["face_surfaces"]), 6)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.session = viewer.Session(document_backup_path=Path(self.temporary.name) / "saved.json")
        self.session.dag.load_definitions([])

    def test_empty_model_and_typed_copy(self):
        self.assertEqual(self.session.payload()["body_components"], {})
        self.assertFalse(self.session.payload()["physical"]["model"]["available"])
        self.session.apply("surface_patch", {})
        sheet = self.session.dag.body
        self.assertEqual(sheet.copy().kind, "sheet")
        self.assertFalse(self.session.payload()["physical"]["part"]["available"])

    def test_native_provenance_roundtrip_and_mixed_compound(self):
        self.session.apply("native_extrude", {"output_mode": "new_component"})
        body = self.session.dag.body
        self.assertTrue(body.native_exact)
        self.assertTrue(body.copy().native_exact)
        self.assertTrue(self.session.component_bodies[self.session.dag.active_body_id].native_exact)
        reopened = viewer.Session(document_backup_path=Path(self.temporary.name) / "reopened.json")
        reopened.load_document(json.loads(self.session.save_document_to_backup()))
        self.assertTrue(reopened.dag.body.native_exact)
        safe = self.session.dag.safe
        faceted = safe.Solid("occt", body.copy().raw)
        self.assertFalse(safe.native_compound({"exact": body, "faceted": faceted}, ["exact", "faceted"]).native_exact)
        self.assertFalse(safe.native_modify("scale", {"factor": 2, "origin": [0, 0, 0]}, faceted).native_exact)

    def test_hole_and_thread_rejections_remain_atomic_in_native_assembly(self):
        self.session.apply("native_extrude", {"output_mode": "new_component"})
        self.session.save_document_to_backup()
        before = self.session._document_bytes()[1]
        backup = self.session.document_backup_path.read_bytes()
        selection = json.dumps(self.session.selection_filter_payload(), sort_keys=True)
        for op, params in (("hole", {"origin": [5, 5, 0]}), ("thread", {})):
            with self.subTest(op=op), self.assertRaisesRegex(viewer.HistoryReplayError, "unavailable while an assembly is displayed"):
                self.session.apply(op, params)
            self.assertEqual(self.session._document_bytes()[1], before)
            self.assertEqual(self.session.document_backup_path.read_bytes(), backup)
            self.assertEqual(json.dumps(self.session.selection_filter_payload(), sort_keys=True), selection)

    def test_boolean_fast_path_preserves_exact_and_mesh_provenance(self):
        safe = self.session.dag.safe
        source = (Path(__file__).parent / "fixtures/legal-import/obj-open.obj").read_bytes()
        mesh = safe.import_exchange_solid("obj", source)
        exact = safe.native_feature("box", {"length": 10, "width": 10, "height": 10})
        analytic_tool = safe.box((5, 0, 0), 10, 10, 10)
        mesh_tool = safe.translate(mesh, (5, 0, 0))
        self.assertFalse(mesh.native_exact)
        self.assertTrue(analytic_tool.native_exact)
        self.assertFalse(mesh_tool.native_exact)
        for operation in ("union", "difference", "intersection"):
            for left, right, expected in ((exact, safe.translate(exact, (5, 0, 0)), True),
                                          (exact, analytic_tool, True), (mesh, analytic_tool, False),
                                          (exact, mesh_tool, False), (mesh_tool, exact, False),
                                          (mesh, mesh_tool, False)):
                with self.subTest(operation=operation, exact=expected, tool=right is mesh_tool):
                    result = safe._occt_boolean(left, right, operation)
                    self.assertIs(result.native_exact, expected)
                    self.assertIs(result.copy().native_exact, expected)
                    self.assertTrue(result.is_manifold_solid())

    def test_silhouette_preserves_referenced_mesh_provenance(self):
        safe = self.session.dag.safe
        source = (Path(__file__).parent / "fixtures/legal-import/obj-open.obj").read_bytes()
        mesh = safe.import_exchange_solid("obj", source)
        exact = safe.native_feature("box", {"length": 10, "width": 10, "height": 10})
        host = safe.native_feature("box", {"origin": [-10, -10, -10], "length": 40, "width": 40, "height": 40})
        self.assertFalse(mesh.native_exact)
        for reference, expected in ((mesh, False), (exact, True)):
            with self.subTest(exact=expected):
                parts = safe.native_modify("silhouette_split", {
                    "source_body_id": "source", "view_direction": [0, 0, 1],
                }, host, bodies={"source": reference, "unrelated_mesh": mesh})
                self.assertEqual(len(parts), 2)
                self.assertAlmostEqual(sum(part.volume() for part in parts), 64000)
                self.assertTrue(host.native_exact)
                for part in parts:
                    self.assertIs(part.native_exact, expected)
                    self.assertIs(part.copy().native_exact, expected)

    def test_surface_operand_provenance_survives_save_reopen(self):
        source = (Path(__file__).parent / "fixtures/legal-import/obj-open.obj").read_bytes()
        for exact in (True, False):
            with self.subTest(exact=exact):
                session = viewer.Session(document_backup_path=Path(self.temporary.name) / f"surface-{exact}.json")
                session.dag.load_definitions([])
                if exact:
                    session.apply("box", {})
                else:
                    session.open_exchange("mesh.obj", source)
                self.assertIs(session.dag.body.native_exact, exact)
                session.apply("surface_unstitch", {"mode": "face", "face_ids": [0], "keep_sources": False})
                self.assertTrue(all(body.native_exact is exact for body in session.dag.bodies.values()))
                session.apply("surface_thicken", {"thickness": 2})
                self.assertEqual(session.dag.body.kind, "solid")
                self.assertIs(session.dag.body.native_exact, exact)
                reopened = viewer.Session(document_backup_path=Path(self.temporary.name) / f"surface-reopened-{exact}.json")
                reopened.load_document(json.loads(session.save_document_to_backup()))
                self.assertEqual(reopened.dag.body.kind, "solid")
                self.assertTrue(all(body.native_exact is exact for body in reopened.dag.bodies.values()))
                self.assertAlmostEqual(reopened.dag.body.volume(), session.dag.body.volume())

    def test_parametric_surface_exactness_ignores_unrelated_mesh(self):
        self.session.apply("surface_quadratic_patch", {})
        self.assertTrue(self.session.dag.body.native_exact)
        safe = self.session.dag.safe
        source = (Path(__file__).parent / "fixtures/legal-import/obj-open.obj").read_bytes()
        mesh = safe.import_exchange_solid("obj", source)
        result = safe.native_surface_op("surface_scale", {"source_body_ids": ["exact"], "factor": 2}, {
            "exact": self.session.dag.body, "unrelated_mesh": mesh,
        })
        self.assertTrue(result[0].native_exact)
        self.session.apply("surface_scale", {"factor": 2})
        reopened = viewer.Session(document_backup_path=Path(self.temporary.name) / "patch-reopened.json")
        reopened.load_document(json.loads(self.session.save_document_to_backup()))
        self.assertEqual(reopened.dag.body.kind, "sheet")
        self.assertTrue(all(body.native_exact for body in reopened.dag.bodies.values()))

    def test_form_conversion_preserves_body_metadata_and_mesh_provenance(self):
        for op in ("form_box", "form_from_quad_mesh"):
            with self.subTest(op=op):
                self.session.dag.load_definitions([])
                self.session.apply("box", {})
                original = self.session.dag.active_body_id
                cage = viewer._hist._form.form_box()
                params = {key: cage[key] for key in ("vertices", "faces")} if op == "form_from_quad_mesh" else {}
                self.session.form_action({"action": "apply", "op": op, "params": params})
                self.session.form_action({"action": "apply", "op": "form_to_brep", "params": {"form_id": self.session.dag.active_form_id}})
                converted = self.session.dag.active_body_id
                self.assertTrue(self.session.dag.bodies[original].native_exact)
                self.assertFalse(self.session.dag.bodies[converted].native_exact)
                self.assertEqual(self.session.dag.body_ops[converted], "form_to_brep")
                reopened = viewer.Session(document_backup_path=Path(self.temporary.name) / f"{op}-reopened.json")
                reopened.load_document(json.loads(self.session.save_document_to_backup()))
                self.assertTrue(reopened.dag.bodies[original].native_exact)
                self.assertFalse(reopened.dag.bodies[converted].native_exact)
                self.assertAlmostEqual(reopened.dag.bodies[converted].volume(), self.session.dag.body.volume())

    def test_legacy_native_history_fields_have_typed_defaults(self):
        for op, field, value in (("box", "length", 17), ("cylinder", "radius", 7), ("revolve", "outer", 7)):
            with self.subTest(op=op):
                self.session.dag.load_definitions([])
                self.session.apply(op, {})
                node = self.session.payload()["history"][-1]
                self.assertIs(node["params"]["new_body"], False)
                self.assertLessEqual(set(node["editable"]), set(node["params"]))
                params = {key: node["params"][key] for key in node["editable"]}
                params[field] = value
                self.assertTrue(self.session.edit(node["id"], params)["ok"])
                self.assertEqual(self.session.dag.nodes[node["id"]].params[field], value)
                before = self.session._document_bytes()[1]
                with self.assertRaises((ValueError, viewer.HistoryReplayError)):
                    self.session.edit(node["id"], {"new_body": "undefined"})
                self.assertEqual(self.session._document_bytes()[1], before)

    def test_legacy_chamfer_and_explicit_native_edge_remain_distinct(self):
        for params, expected in (({}, 980), ({"edge_id": 0, "distance": 1}, 995)):
            with self.subTest(params=params):
                self.session.dag.load_definitions([])
                self.session.apply("box", {})
                result = self.session.apply("chamfer", params)
                self.assertAlmostEqual(result["volume"], expected)
                node = result["history"][-1]
                self.assertEqual("edge_id" in node["editable"], "edge_id" in params)
                reopened = viewer.Session(document_backup_path=Path(self.temporary.name) / "reopened.json")
                reopened.load_document(json.loads(self.session.save_document_to_backup()))
                self.assertAlmostEqual(reopened.dag.body.volume(), expected)


if __name__ == "__main__":
    unittest.main()
