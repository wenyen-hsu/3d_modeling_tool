"""F5 row fixtures use local triangle IDs, not B-Rep face IDs.

FX-F5-MESH-DEFECTS aliases: t0/t1 -> t0/t1, b0/b1 -> t2/t3,
l0/l1 -> t10/t11. Top and left seed triangles share no edge.
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
import math
import sys
import tempfile
import unittest
import zipfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import viewer
from viewer import HistoryReplayError, Session
from selection_fixture import build_fixture
from test_f2_thread_rows import brep_sha

safe = viewer._hist._load_safe()
ops = viewer._hist._mesh_operations
_original_load_safe = viewer._hist._load_safe
_original_prefer_usd = safe._prefer_usd
_original_usd_available = safe.usd_brep_available


def setUpModule():
    if not safe.occt_available():
        raise RuntimeError("mesh rows require native OCCT")
    safe._prefer_usd = lambda: False
    safe.usd_brep_available = lambda: False
    viewer._hist._load_safe = lambda: safe


def tearDownModule():
    viewer._hist._load_safe = _original_load_safe
    safe._prefer_usd = _original_prefer_usd
    safe.usd_brep_available = _original_usd_available


def mesh_file(vertices, triangles, extension):
    if extension == "obj":
        lines = ["v " + " ".join(map(str, point)) for point in vertices]
        lines += ["f " + " ".join(str(i + 1) for i in face) for face in triangles]
        return "\n".join(lines).encode()
    if extension == "stl":
        facets = ["facet normal 0 0 0\nouter loop\n" + "\n".join(
            "vertex " + " ".join(map(str, vertices[i])) for i in face) + "\nendloop\nendfacet"
            for face in triangles]
        return ("solid mock\n" + "\n".join(facets) + "\nendsolid mock\n").encode()
    if extension != "3mf":
        raise ValueError("unsupported mock format")
    points = "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in vertices)
    faces = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in triangles)
    model = ('<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" unit="centimeter">'
             '<resources><object id="1" type="model"><mesh><vertices>' + points + '</vertices><triangles>'
             + faces + '</triangles></mesh></object></resources><build><item objectid="1"/></build></model>')
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
            '<Override PartName="/3D/3dmodel.model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
        archive.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
            '</Relationships>')
        archive.writestr("3D/3dmodel.model", model)
    return output.getvalue()


def fx_f5_mesh_defects(backup):
    session = Session(document_backup_path=backup)
    vertices = [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0),
                (0, 0, 10), (10, 0, 10), (10, 10, 10), (0, 10, 10)]
    triangles = [(4, 5, 6), (4, 6, 7), (0, 2, 1), (0, 3, 2),
                 (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
                 (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    mid = session.import_mesh(mesh_file(vertices, triangles, "obj"), "defects-cube.obj", "mm")["imported_mesh_id"]
    groups = dict(zip(("G_TOP", "G_BOTTOM", "G_FRONT", "G_RIGHT", "G_BACK", "G_LEFT"),
                      ([0, 1], [2, 3], [4, 5], [6, 7], [8, 9], [10, 11])))
    session.edit(mid, {"face_groups": groups})
    aliases = {"t0": "t0", "t1": "t1", "b0": "t2", "b1": "t3", "l0": "t10", "l1": "t11"}
    return session, mid, aliases


def normal(vertices, triangle):
    a, b, c = [vertices[index] for index in triangle]
    u, v = [[point[i] - a[i] for i in range(3)] for point in (b, c)]
    return [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]


def saved_meshes(session):
    session.save_document_to_backup()
    reopened = Session()
    reopened.load_document(json.loads(session.document_backup_path.read_bytes()))
    return reopened


def readback_metrics(mesh):
    vertices, triangles = mesh["vertices"], mesh["triangles"]
    edges, directions = Counter(), Counter()
    area, volume = 0.0, 0.0
    for triangle in triangles:
        a, b, c = [vertices[index] for index in triangle]
        cross = normal(vertices, triangle)
        area += math.hypot(*cross) / 2
        volume += sum(a[i] * (b[(i+1) % 3] * c[(i+2) % 3] - b[(i+2) % 3] * c[(i+1) % 3]) for i in range(3)) / 6
        for start, end in zip(triangle, (*triangle[1:], triangle[0])):
            edge = tuple(sorted((tuple(vertices[start]), tuple(vertices[end]))))
            edges[edge] += 1
            directions[edge] += 1 if tuple(vertices[start]) < tuple(vertices[end]) else -1
    closed = bool(edges) and all(count == 2 for count in edges.values())
    return {"vertices": len(vertices), "triangles": len(triangles), "area": area,
            "watertight": closed, "oriented": all(value == 0 for value in directions.values()),
            "volume": abs(volume) if closed else None}


class MeshRowTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.backup = Path(self.directory.name) / "saved.json"

    def closed_fixture(self):
        self.session = build_fixture("FX-F5-CLOSED-MESH", self.backup)
        for body in self.session.dag.bodies.values():
            self.assertEqual(body.backend, "occt")
        return {mesh["source_name"]: mid for mid, mesh in self.session.dag.mesh_bodies.items()}

    def enable(self, kind):
        self.session.set_selection_filters({"enabled_kinds": [kind], "select_through": False})
        self.assertEqual(set(self.session.selection_filters.enabled_kinds), {kind})

    def pick(self, kind, ident):
        return self.session.pick_selection({"kind": kind, "id": ident})["selection"]

    def geometry(self):
        session = self.session
        return copy.deepcopy({"meshes": session.dag.mesh_bodies, "solids": session.dag.body_meshes,
            "forms": session.dag.forms, "history": viewer._history_definitions(session.dag),
            "normals": {mid: [normal(mesh["vertices"], face) for face in mesh["triangles"]]
                        for mid, mesh in session.dag.mesh_bodies.items()}})

    def assert_rejected_unchanged(self, session, command):
        session.save_document_to_backup()
        before = session.document_signature()
        geometry = self.geometry()
        selection = copy.deepcopy(session.filtered_selection)
        digest = lambda data: hashlib.sha256(data).hexdigest()
        saved_sha = digest(session.document_backup_path.read_bytes())
        saved_bytes = session.document_backup_path.read_bytes()
        doc_sha = digest(session._document_bytes()[1])
        solids = {ident: brep_sha(body) for ident, body in session.dag.bodies.items()}
        with self.assertRaises((HistoryReplayError, ValueError, viewer._selection.SelectionRejected)) as caught:
            command()
        self.assertEqual(session.document_signature(), before)
        self.assertEqual(self.geometry(), geometry)
        self.assertEqual(session.filtered_selection, selection)
        self.assertEqual(digest(session.document_backup_path.read_bytes()), saved_sha)
        self.assertEqual(digest(session._document_bytes()[1]), doc_sha)
        self.assertEqual({ident: brep_sha(body) for ident, body in session.dag.bodies.items()}, solids)
        session.save_document_to_backup()
        self.assertEqual(session.document_backup_path.read_bytes(), saved_bytes)
        self.assertEqual(digest(session.document_backup_path.read_bytes()), saved_sha)
        self.assertEqual(session.document_signature(), before)
        return str(caught.exception)

    def assert_readback(self, mid, count, area, closed, volume=None):
        restored = saved_meshes(self.session).dag.mesh_bodies[mid]
        measured = readback_metrics(restored)
        self.assertEqual(measured["triangles"], count)
        self.assertAlmostEqual(measured["area"], area, delta=1e-6)
        self.assertEqual(measured["watertight"], closed)
        if closed:
            self.assertTrue(measured["oriented"])
            self.assertAlmostEqual(measured["volume"], volume, delta=1e-6)
        return restored

    def report(self, invariant, error):
        print(f"ROW {self._testMethodDoc} invariant: {invariant} ; invalid rejected: {error}")

    def test_cmd_cv_cmdp_cv_construction_and_selection_selection_filters_mesh_bodies(self):
        """CMD-CV-CMDP-CV-CONSTRUCTION-AND-SELECTION-SELECTION-FILTERS-MESH-BODIES"""
        ids = self.closed_fixture()
        self.session.form_action({"action": "apply", "op": "form_box", "params": {}})
        form_id = self.session.dag.active_form_id
        self.assertIn(form_id, self.session.dag.forms)
        self.enable("mesh_body")
        before = self.geometry()
        signature = self.session.document_signature()
        for source, count, xy in (("closed_cube.obj", 12, (41.5, .5)), ("open_patch.stl", 2, (61.5, .5))):
            mid = ids[source]
            self.assertEqual(len(self.session.dag.mesh_bodies[mid]["triangles"]), count)
            self.assertEqual(self.pick("mesh_body", mid), {"kind": "mesh_body", "id": mid})
            result = self.session.pick_selection({"ray": {"origin": [*xy, 30], "direction": [0, 0, -1]}})
            self.assertEqual(result["selection"]["kind"], "mesh_body")
            self.assertEqual(result["selection"]["id"], mid)
            self.assertTrue(all(hit["kind"] == "mesh_body" and hit["id"] in ids.values() for hit in result["hits"]))
            self.assertEqual(self.geometry(), before)
            self.assertEqual(self.session.document_signature(), signature)
        error = self.assert_rejected_unchanged(self.session, lambda: self.pick("mesh_body", form_id))
        self.assertEqual(error, "entity_not_found")
        self.assert_readback(ids["closed_cube.obj"], 12, 24, True, 8)
        self.assert_readback(ids["open_patch.stl"], 2, 4, False)
        self.report("only mesh_body IDs via explicit picks/rays, 12/2 triangles; geometry/normals unchanged; actual form_box ID rejected", error)

    def test_cmd_cv_cmdp_cv_construction_and_selection_selection_filters_mesh_face_groups(self):
        """CMD-CV-CMDP-CV-CONSTRUCTION-AND-SELECTION-SELECTION-FILTERS-MESH-FACE-GROUPS"""
        mid = self.closed_fixture()["closed_cube.obj"]
        self.enable("mesh_face_group")
        before = self.geometry()
        ident = f"{mid}:mesh_face_group:G_TOP"
        for request in ({"kind": "mesh_face_group", "id": ident},
                        {"ray": {"origin": [41.5, .5, 30], "direction": [0, 0, -1]}},
                        {"ray": {"origin": [40.5, 1.5, 30], "direction": [0, 0, -1]}}):
            result = self.session.pick_selection(request)
            group = result["selection"]
            self.assertEqual(group["kind"], "mesh_face_group")
            self.assertEqual(group["id"], ident)
            self.assertEqual(group["owner"], mid)
            self.assertEqual(group["local_id"], "G_TOP")
            self.assertEqual(group["members"], ["t0", "t1"])
            self.assertEqual(group["triangle_indices"], [0, 1])
            self.assertEqual({hit["id"] for hit in result["hits"]}, {ident})
            self.assertEqual(self.geometry(), before)
        error = self.assert_rejected_unchanged(self.session, lambda: self.pick("mesh_face_group", f"{mid}:mesh_face_group:G99"))
        self.assertEqual(error, "entity_not_found")
        self.assertEqual(self.assert_readback(mid, 12, 24, True, 8)["face_groups"]["G_TOP"], [0, 1])
        self.report("unique G_TOP, exactly t0/t1, both triangle ray hits return group not face/body; no merge", error)

    def test_cmd_cv_cmdp_cv_construction_and_selection_selection_filters_mesh_faces(self):
        """CMD-CV-CMDP-CV-CONSTRUCTION-AND-SELECTION-SELECTION-FILTERS-MESH-FACES"""
        mid = self.closed_fixture()["closed_cube.obj"]
        self.enable("mesh_face")
        before = self.geometry()
        face = self.pick("mesh_face", f"{mid}:mesh_face:t0")
        self.assertEqual((face["kind"], face["local_id"], face["owner"]), ("mesh_face", "t0", mid))
        self.assertEqual(face["vertex_ids"], ["v4", "v5", "v6"])
        mesh = self.session.dag.mesh_bodies[mid]
        winding = normal(mesh["vertices"], mesh["triangles"][0])
        magnitude = math.sqrt(sum(value**2 for value in winding))
        for actual, expected in zip(face["normal"], winding):
            self.assertAlmostEqual(actual, expected / magnitude, places=6)
        self.assertEqual(self.geometry(), before)
        error = self.assert_rejected_unchanged(self.session, lambda: self.pick("mesh_face", f"{mid}:mesh_face_group:G_TOP"))
        self.report("one t0 face, vertices v4/v5/v6; winding-consistent normal; geometry/history/normals unchanged", error)

    def test_cmd_su_surface_form_mesh_mesh_insert(self):
        """CMD-SU-SURFACE-FORM-MESH-MESH-INSERT"""
        self.closed_fixture()
        components = copy.deepcopy(self.session.components)
        solids = {ident: brep_sha(body) for ident, body in self.session.dag.bodies.items()}
        variants = {"open": ([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [(0, 1, 2), (0, 2, 3)], "open_surface"),
            "nonmanifold": ([(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1)],
                            [(0, 1, 2), (1, 0, 3), (0, 1, 4)], "nonmanifold_edges")}
        for extension in ("stl", "obj", "3mf"):
            for name, (vertices, triangles, warning) in variants.items():
                path = Path(self.directory.name) / f"{name}.{extension}"
                path.write_bytes(mesh_file(vertices, triangles, extension))
                existing = copy.deepcopy(self.session.dag.mesh_bodies)
                result = self.session.import_mesh(path.read_bytes(), path.name, "cm", 2)
                mid = result["imported_mesh_id"]
                mesh = self.session.dag.mesh_bodies[mid]
                self.assertEqual(set(self.session.dag.mesh_bodies), set(existing) | {mid})
                for ident, body in existing.items():
                    self.assertEqual(self.session.dag.mesh_bodies[ident], body)
                self.assertEqual(mesh["selected_units"], "cm")
                self.assertEqual(mesh["scale"], 2)
                self.assertEqual(mesh["source_format"], extension)
                self.assertEqual(mesh["vertices"], [[20 * value for value in point] for point in vertices])
                self.assertEqual(mesh["triangles"], [list(face) for face in triangles])
                self.assertIn(warning, {item["code"] for item in mesh["topology_warnings"]})
                self.assertEqual(self.session.components, components)
                self.assertIsNone(self.session.assembly)
                self.assertEqual({ident: brep_sha(body) for ident, body in self.session.dag.bodies.items()}, solids)
                self.assert_readback(mid, len(triangles), 400 if name == "open" else 600, False)
        errors = []
        for extension in ("stl", "obj", "3mf"):
            errors.append(self.assert_rejected_unchanged(self.session, lambda: self.session.import_mesh(
                b"corrupt syntax", f"bad.{extension}", "cm", 2)))
            self.assertEqual(errors[-1], {"stl": "ASCII STL must begin with solid", "obj": "unsupported OBJ statement 'corrupt' at line 1",
                                          "3mf": "3MF archive is malformed or truncated"}[extension])
        for extension in ("obj", "3mf"):
            invalid = mesh_file([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 99)], extension)
            errors.append(self.assert_rejected_unchanged(self.session, lambda: self.session.import_mesh(
                invalid, f"out-of-range.{extension}", "cm", 2)))
            self.assertEqual(errors[-1], {"obj": "OBJ face position at line 4 is out of range",
                                          "3mf": "3MF object 1 has an out-of-range triangle index"}[extension])
        self.report("six local open/nonmanifold STL/OBJ/3MF imports; cm×2=20mm scaling; open_surface/nonmanifold_edges; no components or native edits", " / ".join(errors))

    def test_cmd_su_cmdp_su_surface_form_mesh_mesh_preparation_combine_face_groups(self):
        """CMD-SU-CMDP-SU-SURFACE-FORM-MESH-MESH-PREPARATION-COMBINE-FACE-GROUPS"""
        self.session, mid, aliases = fx_f5_mesh_defects(self.backup)
        before = copy.deepcopy(self.session.dag.mesh_bodies[mid])
        self.assertEqual(len(before["face_groups"]), 6)
        args = {"target_mesh_id": mid, "group_ids": ["G_TOP", "G_BOTTOM"], "group_id": "G_JOINED"}
        error = self.assert_rejected_unchanged(self.session, lambda: self.session.mesh_operation(
            "combine_face_groups", {**args, "group_ids": ["G_TOP", "G99"]}))
        self.assertEqual(self.session.dag.mesh_bodies[mid]["face_groups"], before["face_groups"])
        self.session.mesh_operation("combine_face_groups", args)
        mesh = self.session.dag.mesh_bodies[mid]
        self.assertEqual(len(mesh["face_groups"]), 5)
        members = {int(aliases[key][1:]) for key in ("t0", "t1", "b0", "b1")}
        self.assertEqual(set(mesh["face_groups"]["G_JOINED"]), members)
        self.assertNotIn("G_TOP", mesh["face_groups"])
        self.assertNotIn("G_BOTTOM", mesh["face_groups"])
        for group in ("G_LEFT", "G_RIGHT", "G_FRONT", "G_BACK"):
            self.assertEqual(mesh["face_groups"][group], before["face_groups"][group])
        self.assertEqual(mesh["vertices"], before["vertices"])
        self.assertEqual(mesh["triangles"], before["triangles"])
        self.assertEqual(len(mesh["triangles"]), 12)
        measured = ops.measure_mesh(mesh)
        self.assertTrue(measured["watertight"])
        self.assertTrue(measured["orientable"])
        self.assertEqual(measured["boundary_edge_count"], 0)
        self.report("groups6→5; joined exactly t0/t1/b0/b1; 12 triangles, closed/orientable; geometry unchanged", error)

    def test_cmd_su_cmdp_su_surface_form_mesh_mesh_preparation_create_face_group(self):
        """CMD-SU-CMDP-SU-SURFACE-FORM-MESH-MESH-PREPARATION-CREATE-FACE-GROUP"""
        self.session, mid, aliases = fx_f5_mesh_defects(self.backup)
        before = copy.deepcopy(self.session.dag.mesh_bodies[mid])
        args = {"target_mesh_id": mid, "triangle_ids": [aliases["t0"], aliases["l0"]], "group_id": "G_USER"}
        error = self.assert_rejected_unchanged(self.session, lambda: self.session.mesh_operation(
            "create_face_group", {**args, "triangle_ids": ["t99"]}))
        self.assertIn("unknown t id t99", error)
        self.assertEqual(self.session.dag.mesh_bodies[mid]["face_groups"], before["face_groups"])
        first, second = [before["triangles"][int(aliases[key][1:])] for key in ("t0", "l0")]
        self.assertLess(len(set(first) & set(second)), 2)
        self.session.mesh_operation("create_face_group", args)
        mesh = self.session.dag.mesh_bodies[mid]
        self.assertEqual(mesh["face_groups"]["G_USER"], [0, 10])
        self.assertEqual(mesh["face_groups"]["G_TOP"], [1])
        self.assertEqual(mesh["face_groups"]["G_LEFT"], [11])
        for group in ("G_BOTTOM", "G_RIGHT", "G_FRONT", "G_BACK"):
            self.assertEqual(mesh["face_groups"][group], before["face_groups"][group])
        all_members = [face for members in mesh["face_groups"].values() for face in members]
        self.assertEqual(sorted(all_members), list(range(12)))
        self.assertEqual(len(all_members), len(set(all_members)))
        self.assertEqual(mesh["vertices"], before["vertices"])
        self.assertEqual(mesh["triangles"], before["triangles"])
        self.report("G_USER exactly t0/l0 (product t0/t10), no shared edge; removed from old groups; complete disjoint partition; geometry unchanged", error)
        self.assertEqual(self.assert_readback(mid, 12, 600, True, 1000)["face_groups"], mesh["face_groups"])


if __name__ == "__main__":
    unittest.main()
