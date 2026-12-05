from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import selection_filters as filters
import viewer
from selection_fixture import build_fixture, selection_fixture


class SelectionFilterTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.session = selection_fixture(Path(self.temporary.name) / "last-saved.json")
        self.session.save_document_to_backup()
        self.before = self.signature()
        self.saved_hash = self.backup_hash()
        mesh = self.session.dag.body_meshes["BODY_A"]
        top = next(frame for frame in mesh["face_frames"] if frame["normal"][2] > 0.99)
        self.face_top = f"BODY_A:body_face:{top['id']}"
        self.edge_e1 = f"BODY_A:body_edge:{mesh['edge_frames'][0]['id']}"
        vertex = next(v for v in filters.body_vertices(mesh) if v["xyz"] == [0, 0, 0])
        self.vertex_v1 = f"BODY_A:{vertex['id']}"
        self.profile_p1 = self.session.payload()["sketch"]["profiles"][0]["id"]

    def test_exact_text_outlines_keep_readonly_text_selection(self):
        result = self.session.sketch_action("text_frame", {
            "text": "A1", "frame": [[28, 6], [40, 12]], "height": 2,
        })
        ident = next(tid for tid in result["sketch"]["texts"] if tid != "TEXT_T1")
        text = result["sketch"]["texts"][ident]
        self.assertTrue(text["samples3"])
        self.assertEqual(text["payload"], "A1")
        self.session.save_document_to_backup()
        self.before, self.saved_hash = self.signature(), self.backup_hash()
        self.enable("text")
        picked = self.pick("text", ident)
        self.assertEqual(picked["xyz"], [28, 6, 0])
        self.reject("text", "missing", "entity_not_found")

    def signature(self):
        assembly = self.session.assembly
        return {
            "document": viewer._document_content_digest(self.session.save_document()),
            "meshes": copy.deepcopy(self.session.dag.body_meshes),
            "mesh_bodies": copy.deepcopy(getattr(self.session.dag, "mesh_bodies", {})),
            "mesh_normals": {mid: np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0]).tolist()
                             for mid, body in getattr(self.session.dag, "mesh_bodies", {}).items()
                             for points in [np.asarray(body["vertices"])[body["triangles"]]]},
            "works": self.session.dag.works.as_dict(),
            "legacy_selection": copy.deepcopy(self.session.dag.selection),
            "assembly": assembly.snapshot() if assembly else None,
        }

    def backup_hash(self):
        return hashlib.sha256(self.session.document_backup_path.read_bytes()).hexdigest()

    def unchanged(self):
        self.assertEqual(self.signature(), self.before)
        self.assertEqual(self.backup_hash(), self.saved_hash)

    def enable(self, kind, through=False):
        self.session.set_selection_filters({"enabled_kinds": [kind], "select_through": through})
        self.unchanged()

    def pick(self, kind, ident):
        result = self.session.pick_selection({"kind": kind, "id": ident})["selection"]
        self.assertEqual((result["kind"], result["id"]), (kind, ident))
        self.unchanged()
        return result

    def reject(self, kind, ident, reason=None):
        previous = copy.deepcopy(self.session.filtered_selection)
        with self.assertRaises(filters.SelectionRejected) as rejection:
            self.session.pick_selection({"kind": kind, "id": ident})
        if reason:
            self.assertEqual(rejection.exception.reason, reason)
        self.assertEqual(self.session.filtered_selection, previous)
        self.unchanged()

    def test_body(self):
        self.enable("body")
        self.pick("body", "BODY_A")
        hit = self.session.pick_selection({"ray": {"origin": [5, 5, 20], "direction": [0, 0, -1]}})
        self.assertEqual(hit["selection"]["kind"], "body")
        self.assertEqual(hit["selection"]["id"], "BODY_A")
        self.unchanged()
        self.reject("body_face", self.face_top)

    def test_body_edge(self):
        self.enable("body_edge")
        self.assertEqual(self.pick("body_edge", self.edge_e1)["owner"], "BODY_A")
        self.reject("sketch_curve", "S1")

    def test_body_face(self):
        self.enable("body_face")
        self.assertEqual(self.pick("body_face", self.face_top)["owner"], "BODY_A")
        result = self.session.pick_selection({"ray": {"origin": [5, 5, 20], "direction": [0, 0, -1]}})
        self.assertEqual(result["selection"]["id"], self.face_top)
        self.unchanged()
        self.reject("work_geometry", "planes:W1")

    def test_body_vertex(self):
        self.enable("body_vertex")
        self.assertEqual(self.pick("body_vertex", self.vertex_v1)["xyz"], [0, 0, 0])
        payload = self.session.payload()
        body = next(b for b in payload["bodies"] if b["id"] == "BODY_A")
        self.assertEqual(len(body["mesh"]["vertex_frames"]), 8)
        self.assertIn(self.vertex_v1, {v["id"] for v in body["mesh"]["vertex_frames"]})
        self.reject("body", "BODY_A")

    def test_dimension(self):
        self.enable("dimension")
        selected = self.pick("dimension", "DIM_D1")
        self.assertEqual((selected["value"], selected["units"]), (10, "mm"))
        self.reject("sketch_curve", "S1")

    def test_sketch_constraint(self):
        self.enable("sketch_constraint")
        selected = self.pick("sketch_constraint", "CONSTRAINT_COINCIDENT_1")
        self.assertEqual(selected["xyz"], [2, 3, 0])
        self.reject("sketch_point", "P1")
        self.reject("sketch_constraint", "DIM_D1")

    def test_sketch_point(self):
        self.enable("sketch_point")
        self.assertEqual(self.pick("sketch_point", "P1")["xyz"], [2, 3, 0])
        self.reject("sketch_constraint", "CONSTRAINT_COINCIDENT_1")

    def test_sketch_curve(self):
        self.enable("sketch_curve")
        self.pick("sketch_curve", "S1")
        self.reject("body", "BODY_A")
        self.reject("sketch_curve", "DIM_D1")

    def test_sketch_profile(self):
        self.enable("sketch_profile")
        selected = self.pick("sketch_profile", self.profile_p1)
        self.assertEqual(selected["boundary_ids"], ["AB", "BC", "CD", "DA"])
        self.assertEqual(len(selected["points3"]), 4)
        self.reject("sketch_profile", "S1")

    def test_work_geometry(self):
        self.enable("work_geometry")
        selected = self.pick("work_geometry", "planes:W1")
        self.assertEqual(selected["geometry"]["name"], "W1")
        self.pick("work_geometry", "axes:x")
        self.pick("work_geometry", "points:origin")
        self.reject("body_face", self.face_top)

    def test_feature(self):
        self.enable("feature")
        self.assertEqual(self.pick("feature", "FEATURE_EXTRUDE_1")["operation"], "extrude")
        self.reject("body_face", self.face_top)

    def assembly_fixture(self):
        self.session = build_fixture("FX-F7-SELECTION", self.session.document_backup_path)
        self.session.save_document_to_backup()
        self.before, self.saved_hash = self.signature(), self.backup_hash()

    def test_text(self):
        self.enable("text")
        result = self.pick("text", "TEXT_T1")
        self.assertEqual(result["payload"], "A1")
        self.assertEqual(result["anchor"], [28, 6])
        self.assertEqual(result["xyz"], [28, 6, 0])
        self.assertEqual(result["height"], 2)
        self.reject("text", "DIM_D1", "entity_not_found")
        self.reject("dimension", "DIM_D1", "kind_disabled")
        self.reject("text", "missing", "entity_not_found")

    def test_joint_origins(self):
        self.assembly_fixture()
        self.enable("joint_origin")
        with patch.object(self.session.assembly, "fk", side_effect=AssertionError("recomputed")):
            for ident, xyz in (("JO_A", [10, 0, 0]), ("JO_B", [20, 0, 0])):
                self.assertEqual(self.pick("joint_origin", ident)["xyz"], xyz)
        self.reject("joint_origin", "JO99", "entity_not_found")
        self.reject("joint_origin", "J_REV", "entity_not_found")
        self.reject("joint_origin", "C_LINK", "entity_not_found")
        self.reject("joint_origin", "BODY_A", "entity_not_found")
        self.reject("joint", "J_REV", "kind_disabled")

    def test_text_and_joint_origin_persistence(self):
        self.assembly_fixture()
        document = self.session.save_document()
        reopened = viewer.Session(document_backup_path=Path(self.temporary.name) / "reopened.json")
        reopened.load_document(copy.deepcopy(document))
        self.assertEqual(reopened.save_document()["assembly"], document["assembly"])
        reopened.set_selection_filters({"enabled_kinds": ["text", "joint_origin"]})
        self.assertEqual(reopened.pick_selection({"kind": "text", "id": "TEXT_T1"})["selection"]["payload"], "A1")
        self.assertEqual(reopened.pick_selection({"kind": "joint_origin", "id": "JO_B"})["selection"]["xyz"], [20, 0, 0])
        self.unchanged()

    def test_empty_and_invalid_annotations(self):
        self.enable("joint_origin")
        self.reject("joint_origin", "JO_A", "entity_not_found")
        sketch = viewer._hist._sketch
        empty = sketch.empty_sketch(self.session.dag.plane)
        self.assertEqual(sketch.payload(empty)["texts"], {})
        sketch.add_text(empty, "T", "hello", [1, 2], 1)
        with self.assertRaises(sketch.SolverError):
            sketch.add_text(empty, "T", "duplicate", [1, 2], 1)
        for field, value in (("payload", ""), ("anchor", [0]), ("height", -1)):
            invalid = copy.deepcopy(empty)
            invalid["texts"]["T"][field] = value
            with self.assertRaises(sketch.SolverError):
                sketch.solve(invalid)
        self.assembly_fixture()
        with self.assertRaises(viewer._joints.JointError):
            self.session.assembly.add_joint_origin("JO_A", [0, 0, 0])
        with self.assertRaises(viewer._joints.JointError):
            self.session.assembly.add_joint_origin("bad", [float("nan"), 0, 0])
        self.unchanged()

    def test_text_only_sketch_is_not_replaced_by_default_geometry(self):
        sketch = viewer._hist._sketch.empty_sketch(self.session.dag.plane)
        viewer._hist._sketch.add_text(sketch, "T", "hello", [1, 2], 1)
        session = viewer.Session(document_backup_path=Path(self.temporary.name) / "text-only.json")
        session.dag = viewer._fresh_dag([
            {"id": "TEXT_SKETCH", "op": "sketch", "params": sketch, "query": None, "parents": []}
        ])
        payload = session.payload()["sketch"]
        self.assertEqual(payload["points"], {})
        self.assertEqual(payload["texts"]["T"]["payload"], "hello")
        session.set_selection_filters({"enabled_kinds": ["text"]})
        self.assertEqual(session.pick_selection({"kind": "text", "id": "T"})["selection"]["payload"], "hello")
        self.unchanged()

    def test_component(self):
        self.assembly_fixture()
        self.enable("component")
        with patch.object(self.session.assembly, "fk", side_effect=AssertionError("recomputed")):
            self.pick("component", "C_LINK")
        self.reject("component", self.face_top)
        self.reject("component", "missing:mesh_face:0")

    def test_reset_clears_selection_but_preserves_filters(self):
        self.assembly_fixture()
        self.enable("component", through=True)
        selected = self.pick("component", "C_LINK")
        filters_before = self.session.selection_filter_payload()
        self.assertEqual(filters_before["selection"], selected)

        reset = self.session.reset()

        self.assertIsNone(self.session.assembly)
        self.assertIsNone(reset["filtered_selection"])
        self.assertEqual(self.session.selection_filter_payload(), {**filters_before, "selection": None})
        self.assertEqual(self.backup_hash(), self.saved_hash)

    def test_assembly_ray_respects_occlusion_kind(self):
        self.assembly_fixture()
        ray = {"ray": {"origin": [5, 5, 30], "direction": [0, 0, -1]}}
        self.enable("component")
        result = self.session.pick_selection(ray)
        self.assertEqual(result["selection"]["kind"], "component")
        self.unchanged()
        self.enable("body")
        with self.assertRaisesRegex(filters.SelectionRejected, "occluder_filtered_out"):
            self.session.pick_selection(ray)
        self.unchanged()

    def test_joint(self):
        self.assembly_fixture()
        self.enable("joint")
        with patch.object(self.session.assembly, "fk", side_effect=AssertionError("recomputed")):
            self.assertEqual(self.pick("joint", "J_REV")["joint_kind"], "revolute")
        self.reject("joint", "C_BASE")

    def test_select_through(self):
        ray = {"ray": {"origin": [45, 5, 30], "direction": [0, 0, -2]}}
        self.enable("body")
        self.assertEqual(self.session.pick_selection(ray)["selection"]["id"], "B_FRONT")
        self.unchanged()
        self.enable("body", through=True)
        result = self.session.pick_selection(ray)
        self.assertEqual(result["selection"]["id"], "B_BACK")
        self.assertEqual([h["id"] for h in result["hits"]], ["B_FRONT", "B_BACK"])
        self.assertLess(result["hits"][0]["distance"], result["hits"][1]["distance"])
        self.unchanged()
        with self.assertRaisesRegex(filters.SelectionRejected, "no_hit"):
            self.session.pick_selection({"ray": {"origin": [100, 100, 30], "direction": [0, 0, -1]}})
        self.unchanged()

    def test_mesh_kinds_unavailable(self):
        for kind in ("mesh_body", "mesh_face", "mesh_face_group"):
            self.enable(kind)
            with self.assertRaisesRegex(filters.SelectionRejected, "kind_unavailable"):
                self.session.pick_selection({"kind": kind, "id": "missing"})
            self.unchanged()

    def mesh_fixture(self):
        self.session = build_fixture("FX-F5-CLOSED-MESH", self.session.document_backup_path)
        self.session.save_document_to_backup()
        self.before, self.saved_hash = self.signature(), self.backup_hash()
        return {body["source_name"]: mid for mid, body in self.session.dag.mesh_bodies.items()}

    def test_mesh_bodies_closed_and_open(self):
        ids = self.mesh_fixture()
        self.enable("mesh_body")
        for source, count in (("closed_cube.obj", 12), ("open_patch.stl", 2)):
            mid = ids[source]
            self.assertEqual(len(self.session.dag.mesh_bodies[mid]["triangles"]), count)
            self.assertEqual(self.pick("mesh_body", mid), {"kind": "mesh_body", "id": mid})
        self.assertEqual(self.session.dag.mesh_bodies[ids["closed_cube.obj"]]["topology_warnings"], [])
        self.assertEqual(self.session.dag.mesh_bodies[ids["open_patch.stl"]]["topology_warnings"][0]["code"], "open_surface")
        self.reject("mesh_body", "BODY_A")

    def test_mesh_triangle_vertices_normal_and_invalid_group(self):
        ids = self.mesh_fixture()
        self.enable("mesh_face")
        face = self.pick("mesh_face", f"{ids['closed_cube.obj']}:mesh_face:t0")
        self.assertEqual(face["local_id"], "t0")
        self.assertEqual(face["vertex_ids"], ["v4", "v5", "v6"])
        self.assertEqual(face["normal"], [0, 0, 1])
        self.reject("mesh_face", f"{ids['closed_cube.obj']}:mesh_face:G_TOP", "entity_not_found")
        self.reject("mesh_face", "G_TOP", "entity_not_found")
        self.reject("mesh_face", f"{ids['closed_cube.obj']}:mesh_face:t12")
        self.reject("mesh_face", f"{ids['closed_cube.obj']}:mesh_face:t00")

    def test_mesh_face_groups_select_whole_group_without_changing_geometry(self):
        ids = self.mesh_fixture()
        mid = ids["closed_cube.obj"]
        ident = f"{mid}:mesh_face_group:G_TOP"
        self.enable("mesh_face_group")
        group = self.pick("mesh_face_group", ident)
        self.assertEqual(group["local_id"], "G_TOP")
        self.assertEqual(group["owner"], mid)
        self.assertEqual(group["members"], ["t0", "t1"])
        self.assertEqual(group["triangle_indices"], [0, 1])
        for xy in ([41.5, 0.5], [40.5, 1.5]):
            result = self.session.pick_selection({"ray": {"origin": [*xy, 30], "direction": [0, 0, -1]}})
            self.assertEqual(result["selection"]["id"], ident)
            self.assertEqual(result["selection"]["kind"], "mesh_face_group")
            self.assertEqual(result["selection"]["members"], ["t0", "t1"])
            self.unchanged()
        self.reject("mesh_face_group", f"{mid}:mesh_face_group:G99", "entity_not_found")
        self.reject("mesh_face_group", "G99", "entity_not_found")
        self.reject("mesh_face_group", f"{mid}:mesh_face_group:t0", "entity_not_found")
        self.reject("mesh_face_group", f"{ids['open_patch.stl']}:mesh_face_group:G_TOP", "entity_not_found")
        with self.assertRaisesRegex(filters.SelectionRejected, "occluder_filtered_out"):
            self.session.pick_selection({"ray": {"origin": [61, 1, 30], "direction": [0, 0, -1]}})
        self.unchanged()

    def test_face_groups_persist_and_reject_invalid_history(self):
        ids = self.mesh_fixture()
        mid = ids["closed_cube.obj"]
        reopened = viewer.Session(document_backup_path=Path(self.temporary.name) / "mesh-reopened.json")
        reopened.load_document(copy.deepcopy(self.session.save_document()))
        self.assertEqual(reopened.dag.mesh_bodies[mid]["face_groups"], {"G_TOP": [0, 1]})
        self.assertEqual(reopened.dag.mesh_bodies[mid], self.session.dag.mesh_bodies[mid])
        self.unchanged()
        for indices in ([12], [-1], [0, 0]):
            with self.subTest(indices=indices), self.assertRaises(viewer.HistoryReplayError):
                self.session.dag.edit(mid, {"face_groups": {"G_TOP": indices}})
            self.unchanged()

    def test_mesh_rays_occlude_solids_and_select_through(self):
        ids = self.mesh_fixture()
        ray = {"ray": {"origin": [41.5, 0.5, 30], "direction": [0, 0, -1]}}
        self.enable("mesh_body")
        self.assertEqual(self.session.pick_selection(ray)["selection"]["id"], ids["closed_cube.obj"])
        self.unchanged()
        patch_ray = {"ray": {"origin": [61.5, 0.5, 30], "direction": [0, 0, -1]}}
        self.assertEqual(self.session.pick_selection(patch_ray)["selection"]["id"], ids["open_patch.stl"])
        self.unchanged()
        self.enable("body")
        with self.assertRaisesRegex(filters.SelectionRejected, "occluder_filtered_out"):
            self.session.pick_selection(ray)
        self.unchanged()
        self.enable("body", through=True)
        self.assertEqual(self.session.pick_selection(ray)["selection"]["id"], "B_BACK")
        self.unchanged()
        self.enable("mesh_face")
        self.assertEqual(self.session.pick_selection(ray)["selection"]["id"], f"{ids['closed_cube.obj']}:mesh_face:t0")
        self.unchanged()
        with self.assertRaisesRegex(filters.SelectionRejected, "no_hit"):
            self.session.pick_selection({"ray": {"origin": [100, 100, 30], "direction": [0, 0, -1]}})
        self.unchanged()

    def test_invalid_requests_and_empty_filters(self):
        original = self.session.selection_filter_payload()
        for data in ({"enabled_kinds": ["unknown"]}, {"enabled_kinds": "body"},
                     {"select_through": 1}, {"enabled_kinds": [{}]}, {"unexpected": True}, []):
            with self.subTest(data=data), self.assertRaises(filters.SelectionRejected):
                self.session.set_selection_filters(data)
            self.assertEqual(self.session.selection_filter_payload(), original)
            self.unchanged()
        for data in ({"kind": "unknown", "id": "BODY_A"}, {"kind": "body", "id": []},
                     {"kind": "body", "id": "missing"}, {}, [],
                     {"ray": {"origin": [0, 0, 0], "direction": [0, 0, 0]}},
                     {"ray": {"origin": [True, 0, 0], "direction": [0, 0, 1]}},
                     {"ray": {"origin": [float("nan"), 0, 0], "direction": [0, 0, 1]}}):
            with self.subTest(data=data), self.assertRaises(filters.SelectionRejected):
                self.session.pick_selection(data)
            self.unchanged()
        self.session.set_selection_filters({"enabled_kinds": []})
        with self.assertRaisesRegex(filters.SelectionRejected, "occluder_filtered_out"):
            self.session.pick_selection({"ray": {"origin": [45, 5, 30], "direction": [0, 0, -1]}})
        self.unchanged()

    def test_metadata_stability_and_legacy_selection(self):
        original = self.session.payload()
        repeated = self.session.payload()
        self.assertEqual(original["sketch"]["profiles"], repeated["sketch"]["profiles"])
        self.assertEqual(original["bodies"], repeated["bodies"])
        anchors = original["sketch"]["constraint_anchors"]
        self.assertEqual({a["kind"] for a in anchors}, {"dimension", "sketch_constraint"})
        self.unchanged()
        active = self.session.dag.active_body_id
        self.session.select("face", 0, active)
        self.assertEqual(self.session.dag.selection, {"kind": "face", "id": 0})
        self.assertIsNone(self.session.filtered_selection)

    def test_profiles_disjoint_closed_curves_and_empty(self):
        sketch = copy.deepcopy(self.session._sketch_payload())
        sketch["circles"] = {"CIRCLE": {"center": "P1", "r": 2}}
        sketch["splines"] = {"SPLINE": {"closed": True, "samples_uv": [[30, 0], [34, 0], [30, 4]]}}
        profiles = filters.sketch_metadata(sketch)["profiles"]
        self.assertEqual(len(profiles), 3)
        self.assertEqual(filters.sketch_metadata(None), {"profiles": [], "constraint_anchors": []})
        self.assertEqual(profiles, filters.sketch_metadata(copy.deepcopy(sketch))["profiles"])
        sketch["lines"]["AC"] = ["A", "C"]
        self.assertEqual(len(filters.sketch_metadata(sketch)["profiles"]), 4)
        self.unchanged()

    def test_http_endpoints(self):
        with patch.object(viewer, "SESSION", self.session):
            server = ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(server.server_close)
            self.addCleanup(thread.join)
            self.addCleanup(server.shutdown)
            base = f"http://127.0.0.1:{server.server_port}"

            def request(path, data=None):
                req = Request(base + path, data=json.dumps(data).encode() if data is not None else None,
                              headers={"Content-Type": "application/json"})
                try:
                    response = urlopen(req, timeout=10)
                except HTTPError as error:
                    response = error
                with response:
                    return response.status, json.load(response)

            status, body = request("/api/selection/filters")
            self.assertEqual(status, 200)
            self.assertEqual(set(body["enabled_kinds"]), set(filters.KIND_LABELS))
            self.assertFalse(body["select_through"])
            self.assertTrue(all(set(k["labels"]) == {"en", "zh-TW"} for k in body["kinds"]))
            self.unchanged()
            status, _ = request("/api/selection/filters", {"enabled_kinds": ["body"]})
            self.assertEqual(status, 200)
            status, body = request("/api/selection/pick", {"kind": "body", "id": "BODY_A"})
            self.assertEqual((status, body["selection"]["id"]), (200, "BODY_A"))
            self.unchanged()
            status, body = request("/api/selection/pick", {"kind": "body_face", "id": self.face_top})
            self.assertEqual((status, body["reason"]), (400, "kind_disabled"))
            self.unchanged()
            status, body = request("/api/selection/pick", {"ray": {"origin": [5, 5, 20], "direction": [0, 0, -1]}})
            self.assertEqual((status, body["selection"]["id"]), (200, "BODY_A"))
            self.unchanged()
            status, body = request("/api/selection/filters", {"select_through": "yes"})
            self.assertEqual((status, body["reason"]), (400, "invalid_filter_state"))
            self.unchanged()


if __name__ == "__main__":
    unittest.main(verbosity=2)
