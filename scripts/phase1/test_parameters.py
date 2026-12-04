from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

import viewer
from test_step_import_export import _metrics, _read_step_solids


def parameter(name, expression, unit="mm", kind="number"):
    return {"name": name, "type": kind, "unit": unit, "expression": expression}


class ParameterAcceptanceTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.backup = Path(scratch.name) / "last-save.json"
        self.session = viewer.Session(document_backup_path=self.backup)

    def set_rows(self, *rows, action="replace"):
        return self.session.parameters_action(action, {"rows": list(rows)})

    def rectangle(self, width, height, width_expression=None, height_expression=None):
        skmod = viewer._hist._sketch
        sketch = skmod.rectangle(0, 0, width, height, constrained=False, plane=self.session.dag.plane)
        for edge, kind in (("l0", "horizontal"), ("l1", "vertical"), ("l2", "horizontal"), ("l3", "vertical")):
            skmod.add_constraint(sketch, kind, a=edge)
        skmod.add_constraint(sketch, "distance", a="l0", value=width, id="width")
        skmod.add_constraint(sketch, "distance", a="l1", value=height, id="height")
        skmod.add_constraint(sketch, "fix", a="p0", target=[0, 0])
        expressions = {"width": width_expression, "height": height_expression}
        for constraint in sketch["constraints"]:
            expression = expressions.get(constraint["id"])
            if expression is not None:
                constraint["expression"] = expression
        return self.session.apply("sketch", sketch)["sketch"]["node_id"]

    def volume(self, body_id):
        return float(self.session.dag.bodies[body_id].volume())

    def area(self, payload):
        points = payload["sketch"]["points"]
        loop = [points[f"p{i}"] for i in range(4)]
        return abs(sum(x * other_y - y * other_x for (x, y), (other_x, other_y)
                       in zip(loop, loop[1:] + loop[:1]))) / 2

    def assert_rejected_without_change(self, operation, message):
        before = self.session.save_document_to_backup()
        baseline_hash = hashlib.sha256(before).hexdigest()
        prior = self.session.payload()
        with self.assertRaisesRegex((ValueError, RuntimeError), message):
            operation()
        after = self.session.payload()
        for key in ("bodies", "history", "parameters", "sketch", "assembly", "undo_redo", "document_status",
                    "works", "vertices", "configurations", "configuration_columns", "configuration_aspects", "physical", "selection", "active_body_id", "document",
                    "face_frames", "edge_frames"):
            self.assertEqual(after[key], prior[key], key)
        persisted = self.backup.read_bytes()
        self.assertEqual(persisted, before)
        self.assertEqual(hashlib.sha256(persisted).hexdigest(), baseline_hash)
        self.assertEqual(self.session._document_bytes(include_replay=True)[1], before)

    def test_fx_param_timeline_model_parameters(self):
        self.rectangle(10, 10)
        extrusion = self.session.apply("sketch_extrude", {"distance": 10})["active_body_id"]
        self.assertAlmostEqual(self.volume(extrusion), 1000, places=6)
        prior_ids = self.session.dag.order[:]
        edit = {"node_id": extrusion, "field": "distance", "expression": "12"}
        updated = self.session.parameters_action("model", {**edit, "unit": "mm"})
        self.assertEqual(self.session.dag.order, prior_ids)
        depth = next(row for row in updated["parameters"]["model"] if row["node_id"] == extrusion)
        self.assertEqual((depth["field"], depth["unit"], depth["value"]), ("distance", "mm", 12))
        self.assertAlmostEqual(self.volume(extrusion), 1200, places=6)
        self.assert_rejected_without_change(
            lambda: self.session.parameters_action("model", {**edit, "unit": "s"}), "incompatible unit"
        )

    def test_model_dimensions_exclude_work_reference_fields(self):
        for field in ("", "name", "plane_ref", "axis_ref", "a_ref", "origin_ref", "reference_mode",
                      "path_mode", "extent_mode", "topology", "index", "other_index", "origin", "offset"):
            with self.subTest(field=field):
                self.assertIsNone(viewer._hist.model_parameter_unit(field))
        for field, unit in (("distance", "mm"), ("width", "mm"), ("angle_deg", "deg"), ("count", "")):
            with self.subTest(field=field):
                self.assertEqual(viewer._hist.model_parameter_unit(field), unit)

    def test_fx_param_timeline_user_parameters(self):
        self.set_rows(parameter("width", "20"), parameter("height", "width / 2"))
        self.rectangle(20, 10, "width", "height")
        self.assertAlmostEqual(self.area(self.session.payload()), 200, places=6)
        updated = self.set_rows(parameter("width", "24"), parameter("height", "width / 2"))
        self.assertEqual([row["value"] for row in updated["parameters"]["user"]], [24, 12])
        self.assertAlmostEqual(self.area(updated), 288, delta=1e-4)
        self.assert_rejected_without_change(
            lambda: self.set_rows(parameter("width", "height"), parameter("height", "width")), "cycle"
        )

    def test_owner_raw_expression_updates_cached_dependency_without_rebuilding_unrelated_primitive(self):
        self.session.parameters_action("set", {"name": "length", "expr": "10"})
        dependent = self.session.apply("box", {"length": "length", "width": 4, "height": 3})["active_body_id"]
        unrelated = self.session.apply("box", {
            "origin": [30, 0, 0], "length": 5, "width": 3, "height": 2, "new_body": True,
        })["active_body_id"]
        dag = self.session.dag
        baseline_counts = dict(dag.node_evaluations)
        edits = 0

        def assert_cached_replay(expression, expected_length):
            nonlocal edits
            self.session.parameters_action("set", {"name": "length", "expr": expression})
            edits += 1
            self.assertAlmostEqual(dag.bodies[dependent].volume(), expected_length * 4 * 3, places=6)
            self.assertAlmostEqual(dag.bodies[unrelated].volume(), 5 * 3 * 2, places=6)
            self.assertEqual(dag.node_evaluations.get(dependent), baseline_counts[dependent] + edits)
            self.assertEqual(dag.node_evaluations.get(unrelated), baseline_counts[unrelated])
            rebuilt = viewer.HistoryDAG(dag.safe)
            rebuilt.load_definitions(viewer._history_definitions(dag), active_body_id=dag.active_body_id)
            self.assertAlmostEqual(rebuilt.bodies[dependent].volume(), dag.bodies[dependent].volume(), places=6)
            self.assertAlmostEqual(rebuilt.bodies[unrelated].volume(), dag.bodies[unrelated].volume(), places=6)

        assert_cached_replay("8 + 4", 12)
        assert_cached_replay("7 * 2", 14)
        self.assertEqual(dag.document_parameters()["length"]["expression"], "7 * 2")

    def test_fx_param_timeline_text_parameters(self):
        self.set_rows(parameter("PART_CODE", "P-01", "", "text"), parameter("SERIAL", "0007", "", "text"))
        self.rectangle(10, 10)
        updated = self.session.sketch_action("set_text_labels", {
            "labels": [{"template": "${PART_CODE} / ${SERIAL}", "position": [1, 2]}]
        })
        self.assertEqual(updated["sketch"]["text_labels3"], [
            {"text": "P-01 / 0007", "position": [1, 2, 0]}
        ])
        reopened = viewer.Session().load_document(json.loads(self.session.save_document_to_backup()))
        self.assertEqual(reopened["sketch"]["text_labels3"], updated["sketch"]["text_labels3"])
        self.assert_rejected_without_change(
            lambda: self.session.sketch_action("set_text_labels", {
                "labels": [{"template": "${MISSING}", "position": [1, 2]}]
            }), "undefined text parameter"
        )

    def test_fx_param_timeline_import_export(self):
        rows = [parameter("width", "20"), parameter("height", "10"), parameter("PART_CODE", "P-01", "", "text")]
        original = self.set_rows(*rows)["parameters"]["user"]
        csv = self.session.export_parameters()
        self.assertTrue(csv.startswith(b"name,type,unit,expression\r\n"))
        target = viewer.Session()
        imported = target.parameters_action("import", {"csv": csv.decode("utf-8")})
        self.assertEqual(imported["parameters"]["user"], original)
        self.assertEqual(target.export_parameters(), csv)
        for bad in (
            csv.decode() + "width,number,deg,20\r\n",
            "name,type,unit,expression\r\nwidth,number,deg,20\r\n",
        ):
            self.assert_rejected_without_change(
                lambda: self.session.parameters_action("import", {"csv": bad}),
                "duplicate parameter|incompatible type or unit"
            )

    def test_fx_param_timeline_compute_all(self):
        self.set_rows(parameter("width", "20"), parameter("height", "width / 2"))
        sketch = self.rectangle(20, 10, "width", "height")
        extrusion = self.session.apply("sketch_extrude", {"distance": 10})["active_body_id"]
        self.assertAlmostEqual(self.volume(extrusion), 2000, delta=1e-4)
        updated = self.set_rows(parameter("width", "24"), parameter("height", "width / 2"), action="compute_all")
        self.assertEqual(updated["parameters"]["user"][1]["value"], 12)
        self.assertAlmostEqual(self.area(updated), 288, delta=1e-4)
        self.assertTrue(updated["sketch"]["ok"])
        p1, p2 = (updated["sketch"]["points"][p] for p in ("p1", "p2"))
        self.assertAlmostEqual(math.dist(p1, p2), 12, delta=1e-6)
        body = self.session.dag.bodies[extrusion]
        self.assertTrue(body.is_manifold_solid())
        self.assertAlmostEqual(body.volume() / 10, 288, delta=1e-4)
        self.assertIsNone(self.session.dag.last_error)
        self.assertEqual(self.session.dag.nodes[extrusion].params["source_sketch_id"], sketch)
        replay = self.session.parameters_action("compute_all", {})
        self.assertAlmostEqual(self.area(replay), 288, delta=1e-4)
        self.assertTrue(replay["sketch"]["ok"])
        self.assertEqual(replay["parameters"], updated["parameters"])
        self.assertEqual(replay["bodies"], updated["bodies"])
        self.assertIsNone(self.session.dag.last_error)
        self.assert_rejected_without_change(
            lambda: self.set_rows(parameter("width", "not_a_number"), parameter("height", "width / 2"),
                                  action="compute_all"), "undefined sketch parameter"
        )

    def test_fx_sketch_dependency_persistent_extrude_and_combine_cut(self):
        self.set_rows(parameter("w", "10"))
        target = self.session.apply("box", {"length": 30, "width": 10, "height": 10})["active_body_id"]
        sketch = self.rectangle(10, 10, "w")
        extrusion = self.session.apply("sketch_extrude", {"distance": 10, "new_body": True})["active_body_id"]
        combine_args = {"operation": "difference", "target_body_id": target,
                        "tool_body_ids": [extrusion], "keep_tools": True}
        cut = self.session.apply("combine", combine_args)["history"][-1]["id"]
        self.assertAlmostEqual(self.volume(extrusion), 1000, places=6)
        self.assertAlmostEqual(self.volume(target), 2000, places=6)
        reopened = json.loads(self.session.save_document_to_backup())
        self.session.load_document(reopened)
        ids = self.session.dag.order[:]
        updated = self.set_rows(parameter("w", "20"), action="compute_all")
        self.assertEqual(self.session.dag.order, ids)
        self.assertEqual(updated["sketch"]["node_id"], sketch)
        self.assertEqual(self.session.dag.nodes[extrusion].params["source_sketch_id"], sketch)
        self.assertEqual(self.session.dag.nodes[cut].params, combine_args)
        self.assertAlmostEqual(self.area(updated), 200, delta=1e-4)
        self.assertAlmostEqual(self.volume(extrusion), 2000, delta=1e-4)
        self.assertAlmostEqual(self.volume(target), 1000, delta=1e-4)
        bbox = self.session.dag.body_meshes[extrusion]["bbox"]
        self.assertAlmostEqual(bbox["min"][0], 0, delta=1e-5)
        self.assertAlmostEqual(bbox["max"][0], 20, delta=1e-5)
        self.assertAlmostEqual(self.session.undo()["parameters"]["user"][0]["value"], 10)
        self.assertAlmostEqual(self.volume(extrusion), 1000, places=6)
        self.assertAlmostEqual(self.session.redo()["parameters"]["user"][0]["value"], 20)
        self.assertAlmostEqual(self.volume(target), 1000, delta=1e-4)
        self.assert_rejected_without_change(
            lambda: self.set_rows(parameter("w", "0"), action="compute_all"), "positive"
        )

    def test_compute_all_applies_user_and_model_drafts_atomically(self):
        self.set_rows(parameter("width", "20"))
        self.rectangle(20, 10, "width")
        extrusion = self.session.apply("sketch_extrude", {"distance": 10})["active_body_id"]
        depth = {"node_id": extrusion, "field": "distance", "unit": "mm"}
        with patch.object(self.session.dag.safe, "sweep_sketch_regions", side_effect=RuntimeError("extrusion failed")):
            self.assert_rejected_without_change(
                lambda: self.session.parameters_action("compute_all", {
                    "rows": [parameter("width", "24")],
                    "model_edits": [{**depth, "expression": "12"}],
                }), "extrusion failed"
            )
        updated = self.session.parameters_action("compute_all", {
            "rows": [parameter("width", "24"), parameter("depth", "12")],
            "model_edits": [{**depth, "expression": "depth"}],
        })
        self.assertEqual(updated["active_body_id"], extrusion)
        self.assertEqual(updated["parameters"]["user"][0]["value"], 24)
        self.assertEqual(updated["parameters"]["model"][-1]["value"], 12)
        self.assertAlmostEqual(self.volume(extrusion), 2880, delta=1e-4)
        reverted = self.session.undo()
        self.assertEqual(reverted["parameters"]["user"][0]["value"], 20)
        self.assertEqual(reverted["parameters"]["model"][-1]["value"], 10)
        self.assertAlmostEqual(self.volume(extrusion), 2000, delta=1e-4)

    def test_fx_f7_config_add_configurations(self):
        def rows(width, hole_diameter):
            return [parameter("width", str(width)), parameter("hole_diameter", str(hole_diameter))]

        def add(configuration_id, width, hole_diameter):
            return self.session.parameters_action("add_configuration", {
                "id": configuration_id, "rows": rows(width, hole_diameter),
            })

        def activate(configuration_id):
            return self.session.parameters_action("activate_configuration", {"id": configuration_id})

        self.set_rows(*rows(25, 5))
        self.session.apply("box", {"length": 20, "width": "width", "height": 10})
        payload = self.session.apply("hole", {
            "origin": [10, 10, 0], "diameter": "hole_diameter", "depth": 10,
        })
        body_id = payload["active_body_id"]
        feature_ids = self.session.dag.order.copy()
        defaults = payload["parameters"]
        for configuration_id, width, diameter in (("SMALL", 20, 4), ("LARGE", 30, 6)):
            result = add(configuration_id, width, diameter)
            self.assertIsNone(result["configurations"]["active_id"])
            self.assertEqual(result["parameters"], defaults)
            self.assertEqual(result["bodies"], payload["bodies"])
        self.assertEqual(result["configurations"]["ids"], ["SMALL", "LARGE"])
        for configuration_id, width, diameter in (("SMALL", 20, 4), ("LARGE", 30, 6)):
            result = activate(configuration_id)
            self.assertEqual(result["configurations"]["active_id"], configuration_id)
            self.assertEqual([(row["value"], row["unit"]) for row in result["parameters"]["user"]],
                             [(width, "mm"), (diameter, "mm")])
            self.assertEqual(self.session.dag.order, feature_ids)
            self.assertEqual(result["active_body_id"], body_id)
            self.assertAlmostEqual(self.volume(body_id),
                                   200 * width - 10 * math.pi * (diameter / 2) ** 2, places=6)
        self.assertEqual(self.session.undo()["configurations"]["active_id"], "SMALL")
        self.assertEqual(self.session.redo()["configurations"]["active_id"], "LARGE")

        self.session.select("face", 0, body_id)
        before = self.session.payload()
        self.assertIsNotNone(before["selection"])
        self.assert_rejected_without_change(lambda: add("SMALL", 40, 8), "duplicate configuration ID")
        self.assert_rejected_without_change(lambda: activate("UNKNOWN"), "unknown configuration ID")
        after = self.session.payload()
        for key in ("configurations", "selection", "active_body_id", "document", "face_frames", "edge_frames"):
            self.assertEqual(after[key], before[key], key)

        reopened = viewer.Session(document_backup_path=self.backup).load_document(
            json.loads(self.backup.read_bytes())
        )
        for key in ("configurations", "parameters", "history", "bodies"):
            self.assertEqual(reopened[key], before[key], key)
        result = activate(None)
        self.assertEqual(result["parameters"], defaults)
        self.assertEqual(result["bodies"], payload["bodies"])

    def test_empty_configuration_roundtrip(self):
        before = self.session.payload()
        self.session.parameters_action("add_configuration", {"id": "EMPTY", "rows": []})
        active = self.session.parameters_action("activate_configuration", {"id": "EMPTY"})
        self.assertEqual(active["parameters"], before["parameters"])
        self.assertEqual(active["bodies"], before["bodies"])
        reopened = viewer.Session(document_backup_path=self.backup).load_document(
            json.loads(self.session.save_document_to_backup())
        )
        self.assertEqual(reopened["configurations"], {"active_id": "EMPTY", "ids": ["EMPTY"]})
        self.assertEqual(reopened["parameters"], active["parameters"])
        defaults = self.session.parameters_action("activate_configuration", {"id": None})
        self.assertIsNone(defaults["configurations"]["active_id"])
        self.assertEqual(defaults["parameters"], before["parameters"])

    def configuration_column(self, kind, target, unit, **values):
        return self.session.parameters_action("configure_column", {
            "kind": kind, "target": target, "unit": unit, "values": values,
        })

    def add_configuration_pair(self, rows):
        self.set_rows(*rows)
        for configuration_id in ("SMALL", "LARGE"):
            self.session.parameters_action("add_configuration", {"id": configuration_id, "rows": list(rows)})

    def activate_configuration(self, configuration_id):
        return self.session.parameters_action("activate_configuration", {"id": configuration_id})

    def native_cylinders(self):
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        from OCP.GeomAbs import GeomAbs_Cylinder
        from OCP.TopAbs import TopAbs_FACE
        from OCP.TopExp import TopExp_Explorer
        from OCP.TopoDS import TopoDS

        shape = self.session.dag.safe._as_occt(self.session.dag.body).raw
        explorer = TopExp_Explorer(shape, TopAbs_FACE)
        cylinders = []
        while explorer.More():
            surface = BRepAdaptor_Surface(TopoDS.Face_s(explorer.Current()))
            if surface.GetType() == GeomAbs_Cylinder:
                cylinders.append(surface.Cylinder())
            explorer.Next()
        return shape, cylinders

    def native_extents(self, shape):
        from OCP.Bnd import Bnd_Box
        from OCP.BRepBndLib import BRepBndLib

        bounds = Bnd_Box()
        BRepBndLib.AddOptimal_s(shape, bounds, False, False)
        xyz = bounds.Get()
        return [xyz[axis + 3] - xyz[axis] for axis in range(3)]

    def test_fx_f7_configure_user_parameter_columns(self):
        if not self.session.dag.safe.occt_available():
            self.skipTest("BRep pattern fixture needs OCCT")
        self.set_rows(parameter("width", "25"), parameter("hole_count", "1", ""))
        self.session.apply("box", {"length": 20, "width": "width", "height": 10})
        self.session.apply("hole", {"origin": [10, 10, 0], "diameter": 4, "depth": 10})
        baseline = self.session.apply("pattern_rect", {
            "count_u": "hole_count", "count_v": 1, "spacing_u": 20,
        })
        self.add_configuration_pair([parameter("width", "25"), parameter("hole_count", "1", "")])
        result = self.configuration_column("user", "width", "mm", SMALL="20", LARGE="30")
        self.assertEqual(result["bodies"], baseline["bodies"])
        result = self.configuration_column("user", "hole_count", "", SMALL="1+1", LARGE="4")
        self.assertEqual(result["bodies"], baseline["bodies"])
        for configuration_id, width, count in (("SMALL", 20, 2), ("LARGE", 30, 4)):
            result = self.activate_configuration(configuration_id)
            self.assertEqual({row["name"]: row["value"] for row in result["parameters"]["user"]},
                             {"width": width, "hole_count": count})
            shape, cylinders = self.native_cylinders()
            centers = sorted((round(c.Axis().Location().X(), 6), round(c.Axis().Location().Y(), 6))
                             for c in cylinders)
            self.assertEqual(centers, [(10 + 20 * index, 10) for index in range(count)])
            self.assertAlmostEqual(self.native_extents(shape)[1], width, places=5)
        self.session.select("face", 0, baseline["active_body_id"])
        self.assert_rejected_without_change(
            lambda: self.configuration_column("user", "width", "mm", SMALL='"text"', LARGE="31"),
            "expression|numeric",
        )
        self.assert_rejected_without_change(
            lambda: self.configuration_column("user", "width", "deg", SMALL="21"), "column",
        )
        self.assertEqual(self.activate_configuration(None)["bodies"], baseline["bodies"])

    def test_fx_f7_configure_feature_parameter_columns(self):
        if not self.session.dag.safe.occt_available():
            self.skipTest("BRep feature fixture needs OCCT")
        from OCP.BRepGProp import BRepGProp
        from OCP.GProp import GProp_GProps

        extrude = self.session.apply("extrude", {
            "size_xy": [20, 16], "direction": [0, 0, 1], "distance": 12,
        })
        baseline = self.session.apply("fillet", {"radius": 0.5})
        extrusion_id = extrude["active_body_id"]
        fillet_id = baseline["history"][-1]["id"]
        self.add_configuration_pair([])
        distance = {"node_id": extrusion_id, "field": "distance"}
        radius = {"node_id": fillet_id, "field": "radius"}
        self.configuration_column("feature", distance, "mm", SMALL="10", LARGE="15")
        result = self.configuration_column("feature", radius, "mm", SMALL="1", LARGE="2")
        self.assertEqual(result["bodies"], baseline["bodies"])
        for configuration_id, height, fillet_radius in (("SMALL", 10, 1), ("LARGE", 15, 2)):
            result = self.activate_configuration(configuration_id)
            self.assertEqual([row["value"] for row in result["parameters"]["model"]], [height, fillet_radius])
            self.assertEqual(result["active_body_id"], extrusion_id)
            shape, cylinders = self.native_cylinders()
            self.assertAlmostEqual(self.native_extents(shape)[2], height, places=5)
            self.assertEqual(sorted(round(c.Radius(), 6) for c in cylinders), [fillet_radius] * 4)
            properties = GProp_GProps()
            BRepGProp.VolumeProperties_s(shape, properties)
            expected = (20 * 16 - (4 - math.pi) * fillet_radius ** 2) * height
            self.assertAlmostEqual(properties.Mass(), expected, places=5)
            self.assertAlmostEqual(result["volume"], properties.Mass(), places=5)
        self.session.select("face", 0, extrusion_id)
        self.assert_rejected_without_change(
            lambda: self.configuration_column("feature", radius, "mm", SMALL="20", LARGE="3"),
            "fillet|command not done",
        )
        restored = viewer.Session(document_backup_path=self.backup).load_document(
            json.loads(self.backup.read_bytes())
        )
        for key in ("configuration_columns", "configurations", "parameters", "bodies"):
            self.assertEqual(restored[key], result[key], key)
        changed = self.configuration_column("feature", radius, "mm", LARGE=None)
        self.assertEqual(changed["parameters"]["model"][-1]["value"], 0.5)
        self.assertEqual(self.session.undo()["parameters"]["model"][-1]["value"], 2)
        self.assertEqual(self.session.redo()["parameters"]["model"][-1]["value"], 0.5)
        self.assertEqual(self.activate_configuration(None)["bodies"], baseline["bodies"])
        self.session.apply("box")
        self.assertTrue(all(not col["values"] for col in self.session.payload()["configuration_columns"]["feature"]))
        self.session.save_document_to_backup()

    def aspect_entry(self, action, ident, value, **fields):
        return self.session.parameters_action(action, {"id": ident, "value": value, **fields})

    def test_rule_theme_geometry_exports_exact_sketch_plate_against_independent_oracle(self):
        self.add_configuration_pair([parameter("W", "20")])
        self.rectangle(20, 16, width_expression="W")
        plate = self.session.apply("sketch_extrude", {"distance": 12})["active_body_id"]
        holed = self.session.apply("hole", {
            "origin": [10, 8, 12], "direction": [0, 0, -1], "diameter": 4, "depth": 6,
        })
        hole = holed["history"][-1]["id"]
        aux = self.session.apply("box", {
            "origin": [30, 0, 0], "length": 2, "width": 2, "height": 2, "new_body": True,
        })["active_body_id"]
        self.session.select_body(plate)
        self.aspect_entry("put_configuration_asset", "AL", {"name": "Aluminum", "density_kg_m3": 2700}, kind="material")
        self.aspect_entry("put_configuration_asset", "BLUE", {"color": "#2255AA"}, kind="appearance")
        self.aspect_entry("put_configuration_asset", "SOLID", {
            "process": "configuration", "suppressed": [hole], "hidden": [aux],
            "material_id": "AL", "appearance_id": "BLUE",
        }, kind="rule")
        self.aspect_entry("put_theme_variant", "Finish", {"rule_id": "SOLID"}, variant="AL")
        self.aspect_entry("configure_aspects", "LARGE", {"themes": {"Finish": "AL"}})
        ids = self.session.dag.order[:]
        box = BRepPrimAPI_MakeBox(gp_Pnt(), 20, 16, 12).Shape()
        cylinder = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(10, 8, 12), gp_Dir(0, 0, -1)), 2, 6).Shape()
        for configuration_id, oracle, volume in (
            ("SMALL", BRepAlgoAPI_Cut(box, cylinder).Shape(), 3840 - 24 * math.pi),
            ("LARGE", box, 3840),
        ):
            payload = self.activate_configuration(configuration_id)
            self.assertEqual(self.session.dag.order, ids)
            self.assertEqual(payload["active_body_id"], plate)
            self.assertEqual(set(self.session.dag.bodies), {plate, aux})
            self.assertTrue(self.session.dag.bodies[plate].native_exact)
            self.assertAlmostEqual(self.volume(plate), volume, places=6)
            exported = self.session.export_step("active")
            if artifact_dir := os.environ.get("CAD_GATE_ARTIFACT_DIR"):
                destination = Path(artifact_dir)
                destination.mkdir(parents=True, exist_ok=True)
                (destination / f"rule-theme-{configuration_id.lower()}.step").write_bytes(exported)
            solids = _read_step_solids(exported)
            self.assertEqual(len(solids), 1)
            actual, expected = _metrics(solids[0]), _metrics(oracle)
            self.assertTrue(actual["valid"])
            self.assertAlmostEqual(actual["volume"], expected["volume"], places=6)
            for left, right in zip(actual["bbox"], expected["bbox"]):
                self.assertAlmostEqual(left, right, places=6)
            for left, right in zip(actual["centroid"], expected["centroid"]):
                self.assertAlmostEqual(left, right, places=6)
            self.session.undo()
            redone = self.session.redo()
            self.assertEqual(redone["configurations"]["active_id"], configuration_id)
            self.assertEqual(redone["active_body_id"], plate)
            self.assertEqual(self.session.dag.order, ids)
        aspects = redone["configuration_aspects"]["active"]
        self.assertEqual(aspects["suppressed"], [hole])
        self.assertEqual(aspects["hidden"], [aux])
        self.assertEqual(aspects["appearance"]["color"], "#2255AA")
        self.assertAlmostEqual(redone["physical"]["part"]["mass_kg"], 3840 * 2700 / 1e9)
        self.assertAlmostEqual(redone["physical"]["model"]["mass_kg"], (3840 + 8) * 2700 / 1e9)
        reopened = viewer.Session()
        opened = reopened.load_document(json.loads(json.dumps(self.session.save_document())))
        self.assertEqual(opened["configuration_aspects"], redone["configuration_aspects"])
        self.assertEqual(opened["active_body_id"], plate)
        self.assertEqual(reopened.dag.order, ids)
        self.assertAlmostEqual(reopened.dag.body.volume(), 3840, places=6)
        self.assert_rejected_without_change(lambda: self.session.open_step(b"not a STEP file"), "STEP")
        imported = reopened.open_step(self.session.export_step("active"))
        self.assertEqual(imported["configurations"], {"active_id": None, "ids": []})
        self.assertEqual(imported["configuration_aspects"]["assets"], {})
        self.assertEqual(imported["configuration_aspects"]["theme_tables"], {})
        self.assertAlmostEqual(reopened.dag.body.volume(), 3840, places=6)
        print("rule/theme STEP oracle: exact parameterized sketch plate; drilled=3840-24*pi, suppressed hole=3840; centroid and configured density match")

    def test_configuration_aspects_native_geometry_and_mass(self):
        if not self.session.dag.safe.occt_available():
            self.skipTest("configuration fixture needs OCCT")
        body = self.session.apply("extrude", {
            "size_xy": [20, 16], "direction": [0, 0, 1], "distance": 12,
        })["active_body_id"]
        rounded = self.session.apply("fillet", {"radius": 1})
        fillet = rounded["history"][-1]["id"]
        aux = self.session.apply("box", {
            "length": 4, "width": 3, "height": 2, "origin": [100, 0, 0], "new_body": True,
        })["active_body_id"]
        self.add_configuration_pair([])
        self.aspect_entry("put_configuration_asset", "MAT-AL", {
            "name": "Aluminum", "density_kg_m3": 2700,
        }, kind="material")
        self.aspect_entry("put_configuration_asset", "AP-BLUE", {"color": "#2255AA"}, kind="appearance")
        rule = {"process": "sheet_metal", "thickness_mm": 2, "bend_radius_mm": 3, "k_factor": 0.4}
        self.aspect_entry("put_configuration_asset", "SM2", rule, kind="rule")
        row = {"suppressed": [fillet], "hidden": [aux], "material_id": "MAT-AL",
               "appearance_id": "AP-BLUE", "rule_id": "SM2", "properties": {"SKU": "A100"}}
        staged = self.aspect_entry("configure_aspects", "SMALL", row)
        self.assertEqual(staged["configuration_aspects"]["active"]["hidden"], [])
        small = self.activate_configuration("SMALL")
        active = small["configuration_aspects"]["active"]
        self.assertEqual(active["suppressed"], [fillet])
        self.assertEqual(active["hidden"], [aux])
        self.assertEqual(active["appearance"], {"color": "#2255AA"})
        self.assertEqual(active["rule"], rule)
        self.assertEqual(active["properties"], {"SKU": "A100"})
        self.assertLess(small["scene_bbox"]["max"][0], 25)
        self.assertAlmostEqual(self.volume(aux), 24)
        self.assertAlmostEqual(self.volume(body), 20 * 16 * 12)
        selected = self.session.select_body(body)
        self.assertAlmostEqual(selected["physical"]["part"]["mass_kg"], 3840 * 2700 / 1e9)
        data = self.session.save_document_to_backup()
        with self.assertRaisesRegex(ValueError, "unknown material 'MAT99'"):
            self.aspect_entry("configure_aspects", "SMALL", {**row, "material_id": "MAT99"})
        self.assertEqual(hashlib.sha256(self.session.save_document_to_backup()).digest(), hashlib.sha256(data).digest())
        large = self.activate_configuration("LARGE")
        self.assertEqual(large["configuration_aspects"]["active"]["suppressed"], [])
        self.assertGreater(large["scene_bbox"]["max"][0], 100)
        self.assertAlmostEqual(self.volume(body), rounded["volume"])
        self.assertEqual(self.session.undo()["configuration_aspects"]["active"], active)
        reopened = viewer.Session(document_backup_path=self.backup).load_document(json.loads(data))
        self.assertEqual(reopened["configuration_aspects"]["active"], active)
        self.assertEqual(reopened["physical"]["part"], selected["physical"]["part"])

    def test_theme_variants_are_reusable_and_transactional(self):
        self.add_configuration_pair([])
        self.aspect_entry("put_configuration_asset", "MAT-AL", {
            "name": "Aluminum", "density_kg_m3": 2700,
        }, kind="material")
        self.aspect_entry("put_configuration_asset", "MAT-ST", {
            "name": "Steel", "density_kg_m3": 7850,
        }, kind="material")
        for variant, material in (("AL", "MAT-AL"), ("ST", "MAT-ST")):
            self.aspect_entry("put_theme_variant", "Physical", {
                "material_id": material, "properties": {"SKU": variant, "Code": 42},
            }, variant=variant)
        self.aspect_entry("configure_aspects", "SMALL", {"themes": {"Physical": "AL"}})
        self.aspect_entry("configure_aspects", "LARGE", {
            "themes": {"Physical": "ST"}, "properties": {"SKU": "LARGE"},
        })
        small = self.activate_configuration("SMALL")["configuration_aspects"]
        self.assertEqual(small["active"]["material"]["density_kg_m3"], 2700)
        large = self.activate_configuration("LARGE")["configuration_aspects"]
        self.assertEqual(large["active"]["material"]["density_kg_m3"], 7850)
        self.assertEqual(large["active"]["properties"], {"SKU": "LARGE", "Code": 42})
        before = self.session.save_document_to_backup()
        with self.assertRaisesRegex(ValueError, "unknown theme UnknownPhysical/ST"):
            self.aspect_entry("configure_aspects", "LARGE", {"themes": {"UnknownPhysical": "ST"}})
        with self.assertRaisesRegex(ValueError, "unknown material 'MAT99'"):
            self.aspect_entry("put_theme_variant", "Physical", {"material_id": "MAT99"}, variant="ST")
        self.assertEqual(self.session.save_document_to_backup(), before)
        updated = self.aspect_entry("put_theme_variant", "Physical", {"material_id": "MAT-AL"}, variant="ST")
        self.assertEqual(updated["configuration_aspects"]["active"]["material"]["density_kg_m3"], 2700)
        self.assertEqual(self.session.undo()["configuration_aspects"], large)
        self.assertEqual(self.session.redo()["configuration_aspects"], updated["configuration_aspects"])
        reopened = viewer.Session(document_backup_path=self.backup).load_document(json.loads(before))
        self.assertEqual(reopened["configuration_aspects"], large)

    def test_rule_and_theme_drive_native_model_without_direct_overrides(self):
        if not self.session.dag.safe.occt_available():
            self.skipTest("configuration fixture needs OCCT")
        body = self.session.apply("extrude", {
            "size_xy": [20, 16], "direction": [0, 0, 1], "distance": 12,
        })["active_body_id"]
        rounded = self.session.apply("fillet", {"radius": 1})
        fillet = rounded["history"][-1]["id"]
        tool_body = self.session.apply("box", {
            "length": 4, "width": 3, "height": 2, "origin": [100, 0, 0], "new_body": True,
        })["active_body_id"]
        self.add_configuration_pair([])
        self.session.select_body(body)
        for ident, color, density in (("AL", "#2255AA", 2700), ("ST", "#CC6622", 7850)):
            self.aspect_entry("put_configuration_asset", f"MAT-{ident}", {
                "name": ident, "density_kg_m3": density,
            }, kind="material")
            self.aspect_entry("put_configuration_asset", f"AP-{ident}", {"color": color}, kind="appearance")
        sharp = {"suppressed": [fillet], "hidden": [tool_body], "material_id": "MAT-AL",
                 "appearance_id": "AP-AL", "properties": {"SKU": "Sharp"}}
        finished = {"material_id": "MAT-ST", "appearance_id": "AP-ST"}

        def assert_sharp(mesh):
            active = mesh["configuration_aspects"]["active"]
            self.assertEqual(active["suppressed"], [fillet])
            self.assertEqual(active["hidden"], [tool_body])
            self.assertEqual(active["appearance"]["color"], "#2255AA")
            self.assertEqual(active["properties"]["SKU"], "Sharp")
            self.assertAlmostEqual(self.volume(body), 3840)
            self.assertAlmostEqual(self.volume(tool_body), 24)
            self.assertLess(mesh["scene_bbox"]["max"][0], 25)
            self.assertAlmostEqual(mesh["physical"]["part"]["mass_kg"], 3840 * 2700 / 1e9)

        def assert_finished(mesh):
            self.assertEqual(mesh["configuration_aspects"]["active"]["suppressed"], [])
            self.assertEqual(mesh["configuration_aspects"]["active"]["hidden"], [])
            self.assertEqual(mesh["configuration_aspects"]["active"]["appearance"]["color"], "#CC6622")
            self.assertGreater(mesh["scene_bbox"]["max"][0], 100)
            self.assertAlmostEqual(self.volume(body), rounded["volume"])
            self.assertAlmostEqual(mesh["physical"]["part"]["mass_kg"], rounded["volume"] * 7850 / 1e9)

        for ident, values in (("SHARP", sharp), ("FINISHED", finished)):
            self.aspect_entry("put_configuration_asset", ident, {"process": "configuration", **values}, kind="rule")
        self.aspect_entry("configure_aspects", "SMALL", {"rule_id": "SHARP"})
        self.aspect_entry("configure_aspects", "LARGE", {"rule_id": "FINISHED"})
        assert_sharp(self.activate_configuration("SMALL"))
        assert_finished(self.activate_configuration("LARGE"))
        saved = self.session.save_document_to_backup()
        with self.assertRaisesRegex(ValueError, "unknown material 'MAT99'"):
            self.aspect_entry("put_configuration_asset", "SHARP", {
                "process": "configuration", "material_id": "MAT99",
            }, kind="rule")
        self.assertEqual(self.session.save_document_to_backup(), saved)

        for variant, values in (("SHARP", sharp), ("FINISHED", finished)):
            self.aspect_entry("put_theme_variant", "Physical", values, variant=variant)
        self.aspect_entry("configure_aspects", "SMALL", {"themes": {"Physical": "SHARP"}})
        self.aspect_entry("configure_aspects", "LARGE", {"themes": {"Physical": "FINISHED"}})
        assert_finished(self.activate_configuration("LARGE"))
        assert_sharp(self.activate_configuration("SMALL"))
        saved = self.session.save_document_to_backup()
        with self.assertRaisesRegex(ValueError, "unknown theme UnknownPhysical/SHARP"):
            self.aspect_entry("configure_aspects", "SMALL", {"themes": {"UnknownPhysical": "SHARP"}})
        self.assertEqual(self.session.save_document_to_backup(), saved)
        assert_finished(self.aspect_entry("put_theme_variant", "Physical", finished, variant="SHARP"))
        assert_sharp(self.session.undo())
        self.session.load_document(json.loads(saved))
        assert_sharp(self.session.payload())
        assert_finished(self.activate_configuration("LARGE"))

    def test_rule_and_theme_reject_newly_broken_dependent_replay(self):
        if not self.session.dag.safe.occt_available():
            self.skipTest("configuration fixture needs OCCT")
        target = self.session.apply("box", {"length": 20, "width": 20, "height": 20})["active_body_id"]
        tool = self.session.apply("box", {"length": 5, "width": 5, "height": 5, "new_body": True})["active_body_id"]
        self.session.apply("combine", {
            "operation": "difference", "target_body_id": target, "tool_body_ids": [tool], "keep_tools": True,
        })
        self.add_configuration_pair([])
        for action, ident, value, extra, row in (
            ("put_configuration_asset", "CUT", {"process": "configuration"}, {"kind": "rule"}, {"rule_id": "CUT"}),
            ("put_theme_variant", "Physical", {}, {"variant": "CUT"}, {"themes": {"Physical": "CUT"}}),
        ):
            self.aspect_entry(action, ident, value, **extra)
            self.aspect_entry("configure_aspects", "SMALL", row)
            saved = self.session.save_document_to_backup()
            with self.assertRaisesRegex(RuntimeError, "combine references missing body ids"):
                self.aspect_entry(action, ident, {**value, "suppressed": [tool]}, **extra)
            self.assertEqual(self.session.save_document_to_backup(), saved)

    def test_owner_parameter_dialect_renames_dependencies_transactionally(self):
        self.session.parameters_action("set", {"name": "width", "expr": "20"})
        result = self.session.apply("box", {"length": "width", "width": 10, "height": 10})
        body_id = result["active_body_id"]
        before_volume = self.volume(body_id)
        node_id = self.session.dag.order[-1]
        self.session.parameters_action("rename", {"old": "width", "new": "span"})
        self.assertEqual(self.session.dag.nodes[node_id].params["length"], "span")
        self.assertAlmostEqual(self.volume(body_id), before_volume, places=6)
        self.assert_rejected_without_change(
            lambda: self.session.parameters_action("delete", {"name": "span"}),
            "undefined|missing|unknown",
        )
        self.assert_rejected_without_change(
            lambda: self.session.parameters_action("set", {"name": "span", "value": 10, "expr": "11"}),
            "exactly one",
        )

    def test_owner_parameter_dialect_uses_owner_row_types(self):
        expression = self.session.parameters_action("set", {"name": "owner_span", "expr": "2 + 3"})
        self.assertIsInstance(expression["parameters"], list)
        self.assertEqual(expression["parameters_eval"], {"owner_span": 5.0})
        self.assertIsNone(expression["parameters_error"])
        expr_row = next(row for row in expression["parameters"] if row["name"] == "owner_span")
        self.assertEqual(set(expr_row), {"name", "value", "expr", "evaluated"})
        self.assertIsNone(expr_row["value"])
        self.assertEqual(expr_row["expr"], "2 + 3")
        self.assertIs(type(expr_row["evaluated"]), float)
        self.assertEqual(expr_row["evaluated"], 5.0)

        numeric = self.session.parameters_action("set", {"name": "owner_height", "value": 7})
        value_row = next(row for row in numeric["parameters"] if row["name"] == "owner_height")
        self.assertIs(type(value_row["value"]), float)
        self.assertEqual(value_row["value"], 7.0)
        self.assertIsNone(value_row["expr"])
        self.assertIs(type(value_row["evaluated"]), float)
        self.assertEqual(numeric["parameters_eval"]["owner_height"], 7.0)

    def test_http_parameters_routes(self):
        with patch.object(viewer, "SESSION", self.session):
            with ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler) as server:
                worker = threading.Thread(target=server.serve_forever, daemon=True)
                worker.start()
                try:
                    url = f"http://127.0.0.1:{server.server_port}/api/parameters"
                    def post(data):
                        return urlopen(Request(url, json.dumps(data).encode(),
                                               {"Content-Type": "application/json"}), timeout=5)
                    with post({"action": "replace", "rows": [parameter("width", "20")]}) as response:
                        self.assertEqual(json.load(response)["parameters"]["user"][0]["value"], 20)
                    with urlopen(url, timeout=5) as response:
                        self.assertEqual(response.headers.get_content_type(), "text/csv")
                        self.assertIn(b"width,number,mm,20", response.read())
                    with self.assertRaises(HTTPError) as failure:
                        post({"action": "compute_all", "rows": [parameter("width", "missing")]})
                    with failure.exception as response:
                        self.assertEqual(response.status, 400)
                        result = json.load(response)
                        self.assertEqual(result["parameters"]["user"][0]["value"], 20)
                        self.assertEqual(result["parameter_error"], {"code": "missing", "params": {"name": "missing"}})
                    with self.assertRaises(HTTPError) as failure:
                        post({"action": "replace", "rows": [parameter("width", "20"), parameter("width", "24")]})
                    with failure.exception as response:
                        self.assertEqual(response.status, 400)
                        self.assertEqual(json.load(response)["parameter_error"], {
                            "code": "duplicate", "params": {"name": "width"},
                        })
                    configuration = {"action": "add_configuration", "id": "SMALL", "rows": [parameter("width", "21")]}
                    with post(configuration) as response:
                        self.assertEqual(json.load(response)["configurations"], {"active_id": None, "ids": ["SMALL"]})
                    with post({"action": "activate_configuration", "id": "SMALL"}) as response:
                        self.assertEqual(json.load(response)["parameters"]["user"][0]["value"], 21)
                    with self.assertRaises(HTTPError) as failure:
                        post(configuration)
                    with failure.exception as response:
                        self.assertEqual(response.status, 400)
                        result = json.load(response)
                        self.assertEqual(result["parameter_error"], {
                            "code": "configuration_duplicate", "params": {"id": "SMALL"},
                        })
                        self.assertEqual(result["configurations"], {"active_id": "SMALL", "ids": ["SMALL"]})
                    with post({"action": "configure_column", "kind": "user", "target": "width",
                               "unit": "mm", "values": {"SMALL": "22"}}) as response:
                        result = json.load(response)
                        self.assertEqual(result["parameters"]["user"][0]["value"], 22)
                        self.assertEqual(result["configuration_columns"]["user"][0]["values"], {"SMALL": "22"})
                finally:
                    server.shutdown()
                    worker.join()


if __name__ == "__main__":
    unittest.main()
