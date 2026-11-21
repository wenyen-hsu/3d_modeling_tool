from __future__ import annotations

import copy
import hashlib
import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import viewer
from viewer import HistoryReplayError, Session
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
from OCP.BRepTools import BRepTools
from OCP.GProp import GProp_GProps
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

_original_load_safe = viewer._hist._load_safe


def setUpModule():
    native = _original_load_safe()
    if not native.occt_available():
        raise RuntimeError("hole feature acceptance requires native OCCT")
    native._prefer_usd = lambda: False
    native.usd_brep_available = lambda: False
    viewer._hist._load_safe = lambda: native


def tearDownModule():
    viewer._hist._load_safe = _original_load_safe


def wedge(session):
    session.apply("box", {"origin": [-5, -5, 0], "length": 50, "width": 10, "height": 20})
    session.apply("planar_cut", {"point": [0, 0, 10], "normal": [0.1, 0, -1]})
    support = session.dag.body.copy()
    session.apply("hole", {
        "origin": [0, 0, 10], "direction": [0, 0, -1], "diameter": 2,
        "extent": "to_object", "target_point": [0, 0, 0], "target_normal": [0, 0, 1],
    })
    return support, session.dag.order[-1]


def pattern(seed, **extra):
    return {"seed_hole_id": seed, "count": 3, "spacing": 20,
            "direction": [1, 0, 0], "compute": "adjust", **extra}


def shape_volume(shape):
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    return props.Mass()


def measured_depths(support, result):
    removed = BRepAlgoAPI_Cut(support.copy().raw, result.copy().raw).Shape()
    depths = []
    for x in (0, 20, 40):
        probe = BRepPrimAPI_MakeCylinder(
            gp_Ax2(gp_Pnt(x, 0, -1), gp_Dir(0, 0, 1)), 1.5, 20
        ).Shape()
        material = BRepAlgoAPI_Common(removed, probe).Shape()
        depths.append(shape_volume(material) / math.pi)
    return depths


class HoleFeaturePatternTests(unittest.TestCase):
    def assert_depths(self, support, session, expected):
        self.assertEqual(session.dag.body.backend, "occt")
        actual = measured_depths(support, session.dag.body)
        for measured, depth in zip(actual, expected):
            self.assertAlmostEqual(measured, depth, places=5)
        return actual

    def test_exact_wedge_compute_depths_and_one_body(self):
        for compute, expected in (("adjust", [10, 12, 14]), ("identical", [10, 10, 10])):
            session = Session()
            support, seed = wedge(session)
            body_id = session.dag.active_body_id
            session.apply("pattern_feature", pattern(seed, compute=compute))
            self.assertEqual(set(session.dag.bodies), {body_id})
            actual = self.assert_depths(support, session, expected)
            print(f"FX-F2-PATTERNS {compute}: depths_mm={[round(value, 6) for value in actual]}")

    def test_edit_reopen_undo_redo_and_seed_only(self):
        session = Session()
        support, seed = wedge(session)
        seed_volume = session.dag.body.volume()
        session.apply("pattern_feature", pattern(seed))
        node_id = session.dag.order[-1]
        session.edit(node_id, {"compute": "identical"})
        self.assert_depths(support, session, [10, 10, 10])
        reopened = Session()
        reopened.load_document(session.save_document())
        self.assert_depths(support, reopened, [10, 10, 10])
        reopened.undo()
        self.assert_depths(support, reopened, [10, 12, 14])
        reopened.redo()
        self.assert_depths(support, reopened, [10, 10, 10])
        reopened.edit(node_id, {"count": 1, "direction": [0, 0, 0]})
        self.assertAlmostEqual(reopened.dag.body.volume(), seed_volume, places=6)
        reopened.undo()
        reopened.undo()
        reopened.undo()
        self.assertAlmostEqual(reopened.dag.body.volume(), seed_volume, places=6)
        reopened.redo()
        self.assert_depths(support, reopened, [10, 12, 14])
        reopened.edit(seed, {"diameter": 3})
        self.assertAlmostEqual(support.volume() - reopened.dag.body.volume(), math.pi * 2.25 * 36, places=5)

    def test_rejection_preserves_native_hash_backup_params_geometry_and_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = Session(document_backup_path=root / "saved.json")
            support, seed = wedge(session)
            session.apply("pattern_feature", pattern(seed))
            node_id = session.dag.order[-1]
            session.select("face", 0)
            session.save_document_to_backup()
            saved_native = root / "last-saved-native.brep"
            BRepTools.Write_s(session.dag.body.raw, str(saved_native))
            native_hash = hashlib.sha256(saved_native.read_bytes()).hexdigest()
            backup_hash = hashlib.sha256(session.document_backup_path.read_bytes()).hexdigest()
            document = copy.deepcopy(session.save_document())
            selection = copy.deepcopy(session.dag.selection)
            for compute in ("unknown", "optimized"):
                for command in (
                    lambda: session.edit(node_id, {"compute": compute}),
                    lambda: session.apply("pattern_feature", pattern(seed, compute=compute)),
                ):
                    with self.assertRaises(HistoryReplayError):
                        command()
                    self.assertEqual(session.save_document(), document)
                    self.assertEqual(session.dag.selection, selection)
                    self.assertEqual(session.dag.nodes[node_id].params["compute"], "adjust")
                    self.assert_depths(support, session, [10, 12, 14])
                    current_native = root / "current.brep"
                    BRepTools.Write_s(session.dag.body.raw, str(current_native))
                    self.assertEqual(hashlib.sha256(current_native.read_bytes()).hexdigest(), native_hash)
                    self.assertEqual(hashlib.sha256(saved_native.read_bytes()).hexdigest(), native_hash)
                    self.assertEqual(hashlib.sha256(session.document_backup_path.read_bytes()).hexdigest(), backup_hash)
            print(f"transactional native SHA-256 unchanged: {native_hash}")

    def test_bad_seed_inputs_targets_and_assembly_are_transactional(self):
        session = Session()
        _, seed = wedge(session)
        before = session.save_document()
        invalid = (
            {"seed_hole_id": ""}, {"seed_hole_id": "missing"}, {"seed_hole_id": seed, "count": True},
            {"count": 101}, {"spacing": float("inf")}, {"direction": [0, 0, 0]},
            {"direction": [True, 0, 0]}, {"count": 1.5},
        )
        for args in invalid:
            with self.assertRaises(HistoryReplayError):
                session.apply("pattern_feature", pattern(seed, **args))
            self.assertEqual(session.save_document(), before)
        with self.assertRaises(HistoryReplayError):
            session.edit(seed, {"target_point": [0, 0, 1]})
        self.assertEqual(session.save_document(), before)
        session.apply("box", {"origin": [60, 0, 0], "new_body": True})
        other = session.save_document()
        with self.assertRaises(HistoryReplayError):
            session.apply("pattern_feature", pattern(seed))
        self.assertEqual(session.save_document(), other)
        session.assembly = object()
        with self.assertRaisesRegex(HistoryReplayError, "assembly"):
            session.apply("pattern_feature", pattern(seed))
        session.assembly = None
        empty = Session()
        empty.dag.reset()
        with self.assertRaises(HistoryReplayError):
            empty.apply("pattern_feature", pattern(seed))
        distance_seed = Session()
        distance_seed.apply("hole", {"origin": [5, 5, 0], "depth": 10})
        with self.assertRaisesRegex(HistoryReplayError, "instance 1"):
            distance_seed.apply("pattern_feature", pattern(distance_seed.dag.order[-1]))

    def test_unrelated_body_is_preserved(self):
        session = Session()
        support, seed = wedge(session)
        target_id = session.dag.active_body_id
        session.apply("box", {"origin": [60, 0, 0], "new_body": True})
        unrelated_id = session.dag.active_body_id
        unrelated_volume = session.dag.body.volume()
        session.select_body(target_id)
        session.apply("pattern_feature", pattern(seed))
        self.assertEqual(set(session.dag.bodies), {target_id, unrelated_id})
        self.assertAlmostEqual(session.dag.bodies[unrelated_id].volume(), unrelated_volume, places=6)
        self.assert_depths(support, session, [10, 12, 14])


if __name__ == "__main__":
    unittest.main()
