from __future__ import annotations

import hashlib
import json
import math
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import viewer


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
        for key in ("bodies", "history", "parameters", "configurations", "sketch", "works", "assembly",
                    "undo_redo", "document_status", "active_body_id", "selection"):
            self.assertEqual(after[key], prior[key], key)
        self.assertEqual(hashlib.sha256(self.backup.read_bytes()).hexdigest(), baseline_hash)
        self.assertEqual(self.session._document_bytes()[1], before)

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
        self.rectangle(20, 10, "width", "height")
        updated = self.set_rows(parameter("width", "24"), parameter("height", "width / 2"), action="compute_all")
        self.assertEqual(updated["parameters"]["user"][1]["value"], 12)
        self.assertAlmostEqual(self.area(updated), 288, delta=1e-4)
        self.assertTrue(updated["sketch"]["ok"])
        replay = self.session.parameters_action("compute_all", {})
        self.assertAlmostEqual(self.area(replay), 288, delta=1e-4)
        self.assertTrue(replay["sketch"]["ok"])
        self.assertEqual(replay["parameters"], updated["parameters"])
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
        with patch.object(self.session.dag.safe, "extrude_contour", side_effect=RuntimeError("extrusion failed")):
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
                finally:
                    server.shutdown()
                    worker.join()


if __name__ == "__main__":
    unittest.main()
