from __future__ import annotations

import io
import base64
import math
import sys
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mesh_import import MeshImportError, _bbox, parse_mesh, validate_canonical_mesh


ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "scripts" / "phase1" / "fixtures"


def binary_stl() -> bytes:
    return base64.b64decode((FIXTURES / "mesh-binary.stl.b64").read_bytes())


def threemf(model: str) -> bytes:
    content_types = b'''<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
  <Override PartName="/3D/3dmodel.model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
</Types>'''
    relationships = b'''<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>'''
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", relationships)
        archive.writestr("3D/3dmodel.model", model.encode("utf-8"))
    return output.getvalue()


TRANSFORMED_3MF = '''<?xml version="1.0" encoding="UTF-8"?>
<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" unit="centimeter" version="1.0">
  <resources>
    <object id="1" type="model"><mesh><vertices>
      <vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/><vertex x="0" y="1" z="0"/>
    </vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object>
    <object id="2" type="model"><components>
      <component objectid="1" transform="1 0 0 0 1 0 0 0 1 1 0 0"/>
    </components></object>
  </resources>
  <build><item objectid="2" transform="0 1 0 -1 0 0 0 0 1 0 2 0"/></build>
</model>'''


class MeshImportTests(unittest.TestCase):
    def test_optional_face_groups_are_preserved_without_geometry_changes(self):
        mesh = parse_mesh((FIXTURES / "mesh-open-ascii.stl").read_bytes(), "part.stl", "mm")
        self.assertNotIn("face_groups", mesh)
        mesh["face_groups"] = {"G": [0]}
        validated = validate_canonical_mesh(mesh)
        self.assertEqual(validated, mesh)
        validated["face_groups"]["G"].append(0)
        self.assertEqual(mesh["face_groups"], {"G": [0]})
        mesh["face_groups"] = {}
        self.assertEqual(validate_canonical_mesh(mesh)["face_groups"], {})

    def test_face_groups_reject_invalid_ids_and_triangle_references(self):
        mesh = parse_mesh((FIXTURES / "mesh-open-ascii.stl").read_bytes(), "part.stl", "mm")
        for groups in ([], {"": [0]}, {1: [0]}, {"G": []}, {"G": [1]}, {"G": [-1]},
                       {"G": [True]}, {"G": [0.0]}, {"G": [0, 0]}, {"G": "t0"}):
            with self.subTest(groups=groups), self.assertRaises(MeshImportError):
                validate_canonical_mesh({**mesh, "face_groups": groups})

    def test_ascii_stl_open_surface_is_retained_with_topology_warning(self):
        mesh = parse_mesh((FIXTURES / "mesh-open-ascii.stl").read_bytes(), "part.stl", "mm")
        self.assertEqual(mesh["source_format"], "stl")
        self.assertEqual(mesh["selected_units"], "mm")
        self.assertEqual(mesh["vertices"], [[0.0, 0.0, 0.0], [2.0, 0.0, 0.0], [0.0, 2.0, 0.0]])
        self.assertEqual(mesh["triangles"], [[0, 1, 2]])
        self.assertIn({"code": "open_surface", "boundary_edges": 3}, mesh["topology_warnings"])

    def test_ascii_stl_shared_facet_vertices_are_welded_for_topology(self):
        tetrahedron = b"""solid tetrahedron
facet normal 0 0 -1
outer loop
vertex 0 0 0
vertex 0 1 0
vertex 1 0 0
endloop
endfacet
facet normal 0 -1 0
outer loop
vertex 0 0 0
vertex 1 0 0
vertex 0 0 1
endloop
endfacet
facet normal -1 0 0
outer loop
vertex 0 0 0
vertex 0 0 1
vertex 0 1 0
endloop
endfacet
facet normal 1 1 1
outer loop
vertex 1 0 0
vertex 0 1 0
vertex 0 0 1
endloop
endfacet
endsolid tetrahedron
"""
        mesh = parse_mesh(tetrahedron, "tetrahedron.stl", "mm")
        self.assertEqual(len(mesh["vertices"]), 4)
        self.assertEqual(mesh["topology_warnings"], [])

    def test_binary_stl_uses_explicit_units_and_scale(self):
        mesh = parse_mesh(binary_stl(), "binary.stl", "cm", 2)
        self.assertEqual(mesh["vertices"], [[0, 0, 0], [40, 0, 0], [0, 40, 0]])
        self.assertEqual(mesh["selected_units"], "cm")
        self.assertEqual(mesh["scale"], 2.0)
        self.assertEqual(_bbox(mesh["vertices"]), {"min": [0, 0, 0], "max": [40, 40, 0]})

    def test_obj_negative_slash_indices_concave_face_uses_safe_triangulation(self):
        mesh = parse_mesh(
            (FIXTURES / "mesh-concave-negative.obj").read_bytes(), "concave.obj", "mm"
        )
        self.assertEqual(len(mesh["triangles"]), 3)
        polygon_area = 6.0
        triangle_area = 0.0
        for a, b, c in mesh["triangles"]:
            pa, pb, pc = (mesh["vertices"][index] for index in (a, b, c))
            triangle_area += abs(
                (pb[0] - pa[0]) * (pc[1] - pa[1])
                - (pb[1] - pa[1]) * (pc[0] - pa[0])
            ) / 2
        self.assertTrue(math.isclose(triangle_area, polygon_area, abs_tol=1e-12))
        self.assertEqual(mesh["triangles"], [[1, 2, 3], [0, 1, 3], [0, 3, 4]])

    def test_nonmanifold_obj_is_retained_with_warning(self):
        mesh = parse_mesh((FIXTURES / "mesh-nonmanifold.obj").read_bytes(), "junction.obj", "mm")
        self.assertIn({"code": "nonmanifold_edges", "count": 1}, mesh["topology_warnings"])

    def test_obj_bad_position_or_slash_reference_is_rejected(self):
        for content in (
            b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 4\n",
            b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1/2 2/2 3/2\n",
            b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1//1 2//1 3//1\n",
        ):
            with self.subTest(content=content):
                with self.assertRaises(MeshImportError):
                    parse_mesh(content, "bad.obj", "mm")

    def test_3mf_file_units_and_nested_build_transform_are_composed(self):
        source = base64.b64decode((FIXTURES / "mesh-transformed.3mf.b64").read_bytes())
        mesh = parse_mesh(source, "instance.3mf", "file", 2)
        self.assertEqual(mesh["selected_units"], "file")
        self.assertEqual(mesh["source_units"], "centimeter")
        self.assertEqual(mesh["vertices"], [[0, 60, 0], [0, 80, 0], [-20, 60, 0]])
        self.assertEqual(_bbox(mesh["vertices"]), {"min": [-20, 60, 0], "max": [0, 80, 0]})
        self.assertIn("open_surface", {warning["code"] for warning in mesh["topology_warnings"]})

    def test_3mf_invalid_triangle_reference_and_required_extension_are_rejected(self):
        invalid_index = TRANSFORMED_3MF.replace('v3="2"', 'v3="9"')
        required_extension = TRANSFORMED_3MF.replace(
            'version="1.0"', 'version="1.0" requiredextensions="unknown"'
        )
        unsupported_triangle_property = TRANSFORMED_3MF.replace(
            'v3="2"', 'v3="2" pid="1"'
        )
        for content in (invalid_index, required_extension, unsupported_triangle_property):
            with self.subTest(content=content):
                with self.assertRaises(MeshImportError):
                    parse_mesh(threemf(content), "bad.3mf", "file")

    def test_malformed_zip_xml_truncation_and_empty_meshes_are_rejected(self):
        cases = (
            (b"PK\x03\x04not a zip", "bad.3mf", "file"),
            (threemf("<model"), "bad.3mf", "file"),
            (binary_stl()[:-1], "bad.stl", "mm"),
            (b"solid empty\nendsolid empty\n", "empty.stl", "mm"),
            (b"# empty OBJ\n", "empty.obj", "mm"),
        )
        for content, filename, units in cases:
            with self.subTest(filename=filename, content=content[:12]):
                with self.assertRaises(MeshImportError):
                    parse_mesh(content, filename, units)

    def test_canonical_replay_validation_rejects_noncanonical_indices_and_warnings(self):
        mesh = parse_mesh((FIXTURES / "mesh-open-ascii.stl").read_bytes(), "part.stl", "mm")
        invalid_index = {**mesh, "triangles": [[0, 1, 999]]}
        invalid_warning = {**mesh, "topology_warnings": []}
        for candidate in (invalid_index, invalid_warning, {**mesh, "scale": "1"}):
            with self.subTest(candidate=candidate):
                with self.assertRaises(MeshImportError):
                    validate_canonical_mesh(candidate)

    def test_out_of_range_scale_and_units_are_rejected(self):
        source = (FIXTURES / "mesh-open-ascii.stl").read_bytes()
        for units, scale in (("file", 1), ("mm", 0), ("mm", 1e100), ("mm", float("nan"))):
            with self.subTest(units=units, scale=scale):
                with self.assertRaises(MeshImportError):
                    parse_mesh(source, "part.stl", units, scale)

    def test_upload_byte_limit_is_enforced(self):
        with self.assertRaises(MeshImportError):
            parse_mesh(b"x" * (8 * 1024 * 1024 + 1), "large.obj", "mm")


if __name__ == "__main__":
    unittest.main()
