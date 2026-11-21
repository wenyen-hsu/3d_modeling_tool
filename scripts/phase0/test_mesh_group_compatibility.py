import copy
import unittest

import mesh_import as meshes
import mesh_operations as ops
from test_mesh_operations import cube


class MeshGroupCompatibilityTests(unittest.TestCase):
    def test_complete_named_groups_convert_both_ways_without_mutation(self):
        named = dict(cube(), face_groups={"upper": [3, 2, 1, 0], "lower": list(range(4, 12))})
        before = copy.deepcopy(named)
        partition = meshes.face_groups_to_partition(named)
        self.assertEqual(partition["face_groups"], [
            {"id": "upper", "triangles": ["t3", "t2", "t1", "t0"]},
            {"id": "lower", "triangles": [f"t{i}" for i in range(4, 12)]},
        ])
        self.assertEqual(meshes.face_groups_to_named(partition), named)
        self.assertEqual(meshes.face_groups_to_partition(meshes.face_groups_to_named(partition)), partition)
        partition["face_groups"][0]["triangles"].append("t11")
        self.assertEqual(named, before)

    def test_missing_and_empty_groups_keep_the_named_document_contract(self):
        plain = cube()
        self.assertEqual(meshes.face_groups_to_named(plain), plain)
        self.assertEqual(meshes.face_groups_to_partition(plain), plain)
        empty = dict(plain, face_groups={})
        self.assertEqual(meshes.face_groups_to_named(empty), empty)
        with self.assertRaises(meshes.MeshImportError):
            meshes.face_groups_to_partition(empty)
        with self.assertRaises(meshes.MeshImportError):
            meshes.face_groups_to_named(dict(plain, face_groups=[]))

    def test_sparse_and_overlapping_named_sets_are_not_silently_partitioned(self):
        for groups in ({"G": [0]}, {"all": list(range(12)), "overlap": [0]}, {}):
            with self.subTest(groups=groups):
                mesh = dict(cube(), face_groups=groups)
                before = copy.deepcopy(mesh)
                self.assertEqual(meshes.face_groups_to_named(mesh), mesh)
                with self.assertRaises(meshes.MeshImportError):
                    meshes.face_groups_to_partition(mesh)
                with self.assertRaises(ops.MeshOperationError):
                    ops.create_face_group(mesh, ["t0"], "new")
                with self.assertRaises(ops.MeshOperationError):
                    ops.delete_faces(mesh, ["t0"])
                scaled = ops.scale(mesh, 2)
                self.assertEqual(scaled["face_groups"], groups)
                self.assertEqual(mesh, before)

    def test_partition_group_identifier_limit_survives_named_persistence(self):
        partition = dict(cube(), face_groups=[{"id": "g" * 128, "triangles": [f"t{i}" for i in range(12)]}])
        named = meshes.face_groups_to_named(partition)
        self.assertEqual(meshes.validate_canonical_mesh(named), named)
        self.assertEqual(meshes.face_groups_to_partition(named), partition)


if __name__ == "__main__":
    unittest.main()
