from __future__ import annotations

import copy
import gc
import json
import sys
import tempfile
import unittest
import weakref
from pathlib import Path
from unittest.mock import patch

import numpy as np
from pxr import Sdf, Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "phase1"))

import viewer


JOINTS = viewer._joints
KINEMATICS = viewer._kinematics


def _usd_plain(value):
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return round(value, 9)
    if isinstance(value, dict):
        return {str(key): _usd_plain(item) for key, item in value.items()}
    if hasattr(value, "GetReal") and hasattr(value, "GetImaginary"):
        return [_usd_plain(value.GetReal()), _usd_plain(value.GetImaginary())]
    value_type = type(value).__name__
    if value_type.startswith("Matrix"):
        return [[_usd_plain(value[row][column]) for column in range(len(value))]
                for row in range(len(value))]
    if value_type.startswith("Vec"):
        return [_usd_plain(value[index]) for index in range(len(value))]
    if hasattr(value, "__iter__"):
        try:
            return [_usd_plain(item) for item in value]
        except TypeError:
            pass
    return str(value)


def _usd_contract(stage):
    prims = []
    for prim in stage.Traverse():
        attributes = {
            attribute.GetName(): _usd_plain(attribute.Get())
            for attribute in prim.GetAttributes()
            if attribute.HasAuthoredValueOpinion()
        }
        relationships = {
            relationship.GetName(): [str(target) for target in relationship.GetTargets()]
            for relationship in prim.GetRelationships()
            if relationship.HasAuthoredTargets()
        }
        row = {
            "path": str(prim.GetPath()),
            "type": prim.GetTypeName(),
            "schemas": sorted(prim.GetAppliedSchemas()),
            "custom_data": _usd_plain(prim.GetCustomData()),
            "attributes": attributes,
            "relationships": relationships,
        }
        if prim.IsA(UsdGeom.Xformable):
            row["local_to_world"] = _usd_plain(
                UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
            )
        prims.append(row)
    return {"stage_comment": stage.GetMetadata("comment"), "prims": prims}


class OwnerAssemblyFacadeTests(unittest.TestCase):
    def setUp(self):
        self.assembly = JOINTS.Assembly("owner facade proof")
        body = JOINTS._safe.box((0.0, 0.0, 0.0), 4.0, 3.0, 2.0)
        self.assembly.add_part("root", body=body)
        for ident in ("driver_part", "follower_part", "compound_part"):
            body = JOINTS._safe.box((0.0, 0.0, 0.0), 3.0, 2.0, 1.0)
            self.assembly.add_part(ident, body=body)
        self.assembly.add_joint(
            "driver", "revolute", "root", "driver_part", axis=(0.0, 3.0, 4.0), upper=50.0
        )
        self.assembly.add_joint(
            "follower", "revolute", "root", "follower_part", lower=-10.0, upper=45.0
        )
        self.assembly.add_joint(
            "compound", "cylindrical", "root", "compound_part", lower=-45.0, upper=45.0
        )

    def test_owner_and_typed_usd_match_immutable_d737_contracts_for_all_joint_kinds(self):
        fixture = json.loads((Path(__file__).with_name("usd_contracts_d737.json")).read_text())
        self.assertEqual(fixture["baseline_sha"], "d737a5f5029ca2a4a64876e6cbb25dbb4bc582ad")
        kinds = {
            "fixed": (JOINTS.demo_rigid, "weld"),
            "revolute": (JOINTS.demo_revolute, "hinge"),
            "prismatic": (JOINTS.demo_slider, "rail"),
            "cylindrical": (JOINTS.demo_cylindrical, "cyl"),
            "pin_slot": (JOINTS.demo_pin_slot, "pinslot"),
            "planar": (JOINTS.demo_planar, "plane"),
            "spherical": (JOINTS.demo_spherical, "ball"),
        }
        coordinates = {
            "revolute": (37.0, {}),
            "prismatic": (4.25, {}),
            "cylindrical": (37.0, {"slide": 2.5}),
            "pin_slot": (37.0, {"slide": 2.5}),
            "planar": (37.0, {"slide": 2.5, "slide_y": -1.5}),
            "spherical": (None, {"rx": 7.0, "ry": -11.0, "rz": 17.0}),
        }
        with tempfile.TemporaryDirectory() as directory:
            for kind, (builder, joint_id) in kinds.items():
                with self.subTest(kind=kind):
                    owner = builder()
                    if kind != "fixed":
                        owner.set_limits(joint_id, lower=-35.0, upper=53.0)
                    if kind in coordinates:
                        value, values = coordinates[kind]
                        owner.set_q(joint_id, value, **values)
                    owner_stage = owner.author_usd()
                    owner_expected = fixture["surfaces"][f"owner:{kind}"]
                    self.assertEqual(_usd_contract(owner_stage), owner_expected)
                    self.assertEqual(owner.usda(), owner_stage.GetRootLayer().ExportToString())

                    typed_definition = copy.deepcopy(owner.engine.definition())
                    for joint in typed_definition["joints"].values():
                        for key in ("owner_axis", "owner_drive", "owner_limits"):
                            joint.pop(key, None)
                    typed = KINEMATICS.Assembly.from_definition(
                        typed_definition, dict(owner.engine.bodies)
                    )
                    typed_stage = typed.author_usd()
                    typed_expected = fixture["surfaces"][f"typed:{kind}"]
                    self.assertEqual(_usd_contract(typed_stage), typed_expected)
                    self.assertEqual(typed.usda(), typed_stage.GetRootLayer().ExportToString())

                    owner_path = Path(directory) / f"owner-{kind}.usda"
                    typed_path = Path(directory) / f"typed-{kind}.usda"
                    owner.export_usd(owner_path)
                    typed.export_usd(typed_path)
                    self.assertEqual(_usd_contract(Usd.Stage.Open(str(owner_path))), owner_expected)
                    self.assertEqual(_usd_contract(Usd.Stage.Open(str(typed_path))), typed_expected)

    def test_owner_mutations_update_the_forest_engine_and_legacy_workflows(self):
        engine = self.assembly.engine
        self.assertIsInstance(engine, KINEMATICS.Assembly)
        self.assertIs(self.assembly.model, engine.model)
        self.assertIs(self.assembly.data, engine.data)
        self.assertEqual(self.assembly.q.tolist(), engine.q.tolist())
        self.assertEqual(engine.model.nq, 4)
        self.assertEqual(self.assembly.joints["driver"].axis, (0.0, 3.0, 4.0))
        self.assertEqual(engine.joints["driver"]["owner_axis"], (0.0, 3.0, 4.0))
        self.assertEqual(engine.joints["driver"]["limits"]["angle"], [None, 50.0])

        self.assembly.add_motion_link("driver", "follower", 2.0, offset=3.0)
        link = next(iter(engine.links.values()))
        self.assertTrue(link["owner_compatible_clamp"])
        self.assembly.set_q("driver", 30.0)
        self.assembly.set_q("compound", 25.0, slide=4.0)

        self.assertEqual(engine.joints["driver"]["coordinates"]["angle"], 30.0)
        self.assertEqual(engine.joints["follower"]["coordinates"]["angle"], 45.0)
        self.assertEqual(engine.joints["compound"]["coordinates"], {"angle": 25.0, "slide": 4.0})
        self.assertEqual(engine.links[next(iter(engine.links))]["target"], "follower")
        self.assertEqual(self.assembly.motion_links[0]["driven"], "follower")
        self.assertIn("rank", engine.measure_dof("root", "follower_part"))

        frames = self.assembly.drive_sequence([
            {"joint": "driver", "start": 10.0, "end": 20.0, "steps": 2}
        ])
        self.assertEqual(len(frames), 3)
        self.assertEqual(engine.joints["driver"]["coordinates"]["angle"], 20.0)
        self.assertEqual(engine.joints["follower"]["coordinates"]["angle"], 43.0)
        snapshot = self.assembly.snapshot()
        self.assertEqual(snapshot["q"], [float(value) for value in self.assembly.q])
        self.assertEqual(snapshot["joints"][0]["target"], 20.0)
        self.assertEqual(self.assembly.definition()["motion_links"][0]["driven"], "follower")

        stage = self.assembly.author_usd()
        self.assertTrue(stage.GetPrimAtPath("/World/joints/driver").IsValid())
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "owner-facade.usda"
            self.assembly.export_usd(output)
            self.assertTrue(output.is_file())
        self.assertIs(self.assembly.model, engine.model)

    def test_rejected_owner_operations_leave_canonical_state_unchanged(self):
        before = {
            "definition": copy.deepcopy(self.assembly.definition()),
            "components": copy.deepcopy(self.assembly.engine.components),
            "joints": copy.deepcopy(self.assembly.engine.joints),
            "origins": copy.deepcopy(self.assembly.engine.origins),
            "links": copy.deepcopy(self.assembly.engine.links),
            "q": self.assembly.q.copy(),
        }
        with self.assertRaises(JOINTS.JointError):
            self.assembly.set_q("driver", slide=1.0)
        with self.assertRaises(JOINTS.JointError):
            self.assembly.add_joint("cycle", "fixed", "driver_part", "root")

        self.assertEqual(self.assembly.definition(), before["definition"])
        self.assertEqual(self.assembly.engine.components, before["components"])
        self.assertEqual(self.assembly.engine.joints, before["joints"])
        self.assertEqual(self.assembly.engine.origins, before["origins"])
        self.assertEqual(self.assembly.engine.links, before["links"])
        self.assertEqual(self.assembly.q.tolist(), before["q"].tolist())

    def test_joint_bound_properties_clear_set_validate_and_roll_back(self):
        joint = self.assembly.joints["follower"]
        owner_stage = self.assembly.author_usd()

        self.assembly.set_limits("follower", lower=None)
        self.assertEqual((joint.lower, joint.upper), (-10.0, 45.0))
        self.assembly.set_limits("follower", upper=None)
        self.assertEqual((joint.lower, joint.upper), (-10.0, 45.0))

        joint.lower = None
        self.assertEqual((joint.lower, joint.upper), (None, 45.0))
        self.assertEqual(self.assembly.engine.joints["follower"]["limits"]["angle"], [None, 45.0])
        self.assertIs(self.assembly.stage, owner_stage)
        joint.lower = -20.0
        joint.upper = None
        self.assertEqual((joint.lower, joint.upper), (-20.0, None))
        joint.upper = 45.0
        self.assertEqual((joint.lower, joint.upper), (-20.0, 45.0))

        for side, value in (("lower", float("nan")), ("upper", float("inf")),
                            ("lower", 50.0), ("upper", -21.0)):
            before = (joint.lower, joint.upper)
            with self.subTest(side=side, value=value), self.assertRaises(JOINTS.JointError):
                setattr(joint, side, value)
            self.assertEqual((joint.lower, joint.upper), before)

        before_limits = (joint.lower, joint.upper)
        engine_stage = self.assembly.engine.stage
        engine_state = self.assembly.engine.__dict__.copy()
        engine_text = engine_stage.GetRootLayer().ExportToString()
        owner_text = owner_stage.GetRootLayer().ExportToString()
        original = self.assembly._replace_engine_candidate

        def fail_after_commit(candidate):
            original(candidate)
            raise JOINTS.JointError("late property limit commit failure")

        self.assembly._replace_engine_candidate = fail_after_commit
        try:
            with self.assertRaises(JOINTS.JointError):
                joint.lower = None
        finally:
            del self.assembly._replace_engine_candidate

        self.assertEqual((joint.lower, joint.upper), before_limits)
        self.assertIs(self.assembly.engine.stage, engine_stage)
        self.assertEqual(engine_stage.GetRootLayer().ExportToString(), engine_text)
        self.assertEqual(owner_stage.GetRootLayer().ExportToString(), owner_text)
        self.assertIs(self.assembly.stage, owner_stage)
        for key, value in engine_state.items():
            self.assertIs(self.assembly.engine.__dict__[key], value)

    def test_motion_link_property_assignment_replaces_and_rolls_back(self):
        self.assembly.add_motion_link("driver", "follower", 2.0, offset=3.0)
        assigned = copy.deepcopy(self.assembly.motion_links)
        owner_stage = self.assembly.stage

        self.assembly.motion_links = []
        self.assertEqual(self.assembly.motion_links, [])
        self.assertEqual(self.assembly.engine.links, {})
        self.assertIs(self.assembly.stage, owner_stage)

        self.assembly.motion_links = assigned
        self.assertEqual(self.assembly.motion_links, assigned)
        before_text = owner_stage.GetRootLayer().ExportToString()
        before_links = copy.deepcopy(self.assembly.engine.links)
        with self.assertRaises(JOINTS.JointError):
            self.assembly.motion_links = [{"driver": "driver", "driven": "driver"}]
        self.assertEqual(self.assembly.motion_links, assigned)
        self.assertEqual(self.assembly.engine.links, before_links)
        self.assertEqual(owner_stage.GetRootLayer().ExportToString(), before_text)

    def test_motion_link_replacement_preserves_typed_scope_and_rolls_back_late(self):
        self.assembly.add_motion_link("driver", "follower", 1.5, offset=2.0)
        body = JOINTS._safe.box((0.0, 0.0, 0.0), 1.0, 1.0, 1.0)
        typed_source = KINEMATICS.Assembly("typed link scope")
        typed_source.add_component("root", body, grounded=True)
        typed_source.add_component("driver_part", body)
        typed_source.add_component("target_part", body)
        typed_source.as_built(
            "typed_driver", "revolute", "root", "driver_part", KINEMATICS.frame((1, 0, 0))
        )
        typed_source.as_built(
            "typed_target", "revolute", "root", "target_part", KINEMATICS.frame((2, 0, 0))
        )
        typed_source.add_motion_link("typed_motion", "typed_driver", "typed_target", -2.0, offset=1.0)

        authority = KINEMATICS.ScopedAssemblyAuthority(KINEMATICS.Assembly("mixed links"))
        authority.import_owner_scope("owner", self.assembly)
        authority.import_scope("typed", typed_source.definition(), dict(typed_source.bodies))
        self.assembly.bind_scoped_authority(authority, "owner")
        typed = authority.adapter("typed")
        typed_links = copy.deepcopy(typed.definition()["links"])
        self.assertIn("typed_motion", typed_links)

        replacement = [{"driver": "driver", "driven": "compound", "ratio": 1.25, "offset": -1.0}]
        self.assembly.motion_links = replacement
        self.assertEqual(self.assembly.motion_links, replacement)
        self.assertEqual(typed.definition()["links"], typed_links)

        self.assembly.motion_links = []
        self.assertEqual(self.assembly.motion_links, [])
        self.assertEqual(typed.definition()["links"], typed_links)
        self.assembly.motion_links = replacement

        owner_stage = self.assembly.author_usd()
        owner_text = owner_stage.GetRootLayer().ExportToString()
        canonical_stage = authority.engine.stage
        canonical_text = canonical_stage.GetRootLayer().ExportToString()
        owner_links = copy.deepcopy(self.assembly.motion_links)
        typed_snapshot = typed.snapshot()
        original = self.assembly._replace_engine_candidate

        def fail_after_commit(candidate):
            original(candidate)
            raise JOINTS.JointError("late motion-link replacement failure")

        self.assembly._replace_engine_candidate = fail_after_commit
        try:
            with self.assertRaises(JOINTS.JointError):
                self.assembly.motion_links = []
        finally:
            del self.assembly._replace_engine_candidate

        self.assertEqual(self.assembly.motion_links, owner_links)
        self.assertEqual(typed.definition()["links"], typed_links)
        self.assertEqual(typed.snapshot(), typed_snapshot)
        self.assertIs(self.assembly.stage, owner_stage)
        self.assertEqual(owner_stage.GetRootLayer().ExportToString(), owner_text)
        self.assertIs(authority.engine.stage, canonical_stage)
        self.assertEqual(authority.engine.stage.GetRootLayer().ExportToString(), canonical_text)

    def test_owner_q_layout_preserves_fixed_slots_compound_indices_and_planar_y(self):
        assembly = JOINTS.Assembly("owner q layout")
        body = JOINTS._safe.box((0.0, 0.0, 0.0), 1.0, 1.0, 1.0)
        assembly.add_part("root", body=body)
        kinds = ("fixed", "revolute", "prismatic", "cylindrical", "pin_slot", "planar", "spherical")
        for index, kind in enumerate(kinds):
            part = f"part_{kind}"
            assembly.add_part(part, body=JOINTS._safe.box((0.0, 0.0, 0.0), 1.0, 1.0, 1.0))
            limits = {"lower": -5.0, "upper": 5.0} if kind == "fixed" else (
                {"lower": -20.0, "upper": 30.0} if kind == "spherical" else {}
            )
            assembly.add_joint(kind, kind, "root", part, **limits)

        expected = {"fixed": (0, None, None, 0), "revolute": (1, None, None, 1),
                    "prismatic": (2, None, None, 1), "cylindrical": (3, 4, None, 2),
                    "pin_slot": (5, 6, None, 2), "planar": (7, 7, 8, 4),
                    "spherical": (11, None, None, 4)}
        for kind, (q_index, slide_index, slide_y_index, nq) in expected.items():
            self.assertEqual(assembly.joints[kind].q_index, q_index)
            self.assertEqual(assembly.joints[kind].slide_index, slide_index)
            self.assertEqual(assembly.joints[kind].slide_y_index, slide_y_index)
            self.assertEqual(assembly.joints[kind].nq, nq)
        self.assertEqual(assembly.joint_limits("fixed"), (-5.0, 5.0))
        self.assertEqual(assembly.joint_limits("spherical"), (-20.0, 30.0))
        self.assertEqual(len(assembly.q), 15)
        self.assertEqual(assembly.q[0], 0.0)
        self.assertEqual(assembly.snapshot()["q"], assembly.q.tolist())
        assembly.set_q("revolute", 13.0)
        stage = assembly.author_usd()
        self.assertIsNot(stage, assembly.engine.stage)
        self.assertIs(assembly.stage, stage)
        self.assertEqual(_usd_contract(assembly.stage), _usd_contract(stage))
        self.assertTrue(stage.GetPrimAtPath("/World").HasAPI(JOINTS.UsdPhysics.ArticulationRootAPI))
        self.assertEqual(stage.GetPrimAtPath("/World/joints/revolute").GetTypeName(), "PhysicsRevoluteJoint")
        self.assertEqual(stage.GetPrimAtPath("/World/joints/cylindrical_rev").GetTypeName(), "PhysicsRevoluteJoint")
        self.assertEqual(stage.GetPrimAtPath("/World/joints/cylindrical_slide").GetTypeName(), "PhysicsPrismaticJoint")
        self.assertEqual(stage.GetPrimAtPath("/World/joints/pin_slot_rev").GetTypeName(), "PhysicsRevoluteJoint")
        self.assertEqual(stage.GetPrimAtPath("/World/joints/pin_slot_slide").GetTypeName(), "PhysicsPrismaticJoint")
        transform = stage.GetPrimAtPath("/World/part_revolute").GetAttribute("xformOp:transform").Get()
        expected_transform = np.asarray(assembly.engine.components["part_revolute"]["pose"], dtype=float)
        np.testing.assert_allclose(np.asarray(transform), expected_transform.T, atol=1e-9)
        with self.assertRaises(ValueError):
            assembly.q[0] = 2.0
        with tempfile.TemporaryDirectory() as directory:
            session = viewer.Session(document_backup_path=Path(directory) / "backup.json")
            session.assembly = assembly
            result = session.mcp_snapshot()["assembly"]
        self.assertEqual(result["configuration"], assembly.q.tolist())
        for row in result["joints"]:
            joint = assembly.joints[row["id"]]
            expected_q = assembly.q[joint.q_index:joint.q_index + joint.nq].tolist()
            self.assertEqual(row["configuration"], expected_q)

    def test_temporary_stage_prim_handle_tracks_drives_and_releases_view(self):
        prim = self.assembly.stage.GetPrimAtPath("/World/joints/driver")
        stage_ref = self.assembly._stage_view_ref
        self.assertIsInstance(prim, Usd.Prim)
        self.assertIsNotNone(stage_ref())
        self.assertFalse(hasattr(self.assembly, "_stage_projection"))
        self.assertTrue(
            all(isinstance(reference, weakref.ReferenceType)
                for reference in self.assembly._stage_view_refs)
        )

        self.assembly.set_q("driver", 28.0)
        self.assertAlmostEqual(
            float(JOINTS.UsdPhysics.DriveAPI(prim, "angular").GetTargetPositionAttr().Get()),
            28.0,
        )

        del prim
        gc.collect()
        self.assertIsNone(stage_ref())
        self.assertFalse(any(reference() is not None for reference in self.assembly._stage_view_refs))

    def test_caller_held_root_layer_refreshes_after_stage_release_and_collects(self):
        stage = self.assembly.stage
        stage_ref = weakref.ref(stage)
        layer = stage.GetRootLayer()
        layer_ref = weakref.ref(layer)
        self.assertIsInstance(layer, Sdf.Layer)
        self.assertIs(stage.GetRootLayer(), layer)
        self.assertFalse(hasattr(layer, "_owner_assembly_stage_keepalive"))
        self.assertTrue(all(
            isinstance(reference, weakref.ReferenceType)
            for reference in stage._owner_assembly_owner_refs
        ))
        self.assertTrue(all(
            isinstance(reference, weakref.ReferenceType)
            for reference in self.assembly._stage_layer_refs
        ))
        self.assertEqual(sum(reference() is layer for reference in self.assembly._stage_layer_refs), 1)
        original_text = layer.ExportToString()
        self.assertEqual(original_text, self.assembly.usda())

        del stage
        gc.collect()
        self.assertIsNone(stage_ref())

        self.assembly.set_q("driver", 28.0)
        driven_text = layer.ExportToString()
        self.assertNotEqual(driven_text, original_text)
        self.assertEqual(driven_text, self.assembly.usda())
        self.assertIsNone(stage_ref())

        original_refresh = self.assembly._refresh_owner_stage_views

        def fail_after_view_refresh(*args, **kwargs):
            original_refresh(*args, **kwargs)
            raise JOINTS.JointError("injected late layer rollback")

        with patch.object(self.assembly, "_refresh_owner_stage_views", side_effect=fail_after_view_refresh):
            with self.assertRaisesRegex(JOINTS.JointError, "late layer rollback"):
                self.assembly.set_q("driver", 35.0)
        self.assertEqual(layer.ExportToString(), driven_text)
        self.assertEqual(self.assembly.usda(), driven_text)
        self.assertIsNone(stage_ref())

        del layer
        gc.collect()
        self.assertIsNone(layer_ref())
        self.assertEqual(self.assembly._live_owner_stage_layers(), [])

    def test_shared_root_layer_handles_are_deduplicated(self):
        stage = self.assembly.stage
        layer = stage.GetRootLayer()
        second_stage = Usd.Stage.Open(layer)
        self.assertIsNotNone(second_stage)
        self.assembly.stage = second_stage
        second_layer = second_stage.GetRootLayer()
        self.assertIsInstance(second_layer, Sdf.Layer)
        self.assertIs(second_layer, layer)
        self.assertEqual(sum(
            reference() is layer for reference in self.assembly._stage_layer_refs
        ), 1)

        self.assembly.set_q("driver", 12.0)
        self.assertEqual(layer.ExportToString(), self.assembly.usda())

    def test_root_layer_resolution_rejects_missing_or_different_native_layer(self):
        stage = self.assembly.stage
        different_layer = Sdf.Layer.CreateAnonymous("different-owner-layer.usda")
        wrapper_globals = Usd.Stage.GetRootLayer.__globals__
        joint_error = wrapper_globals["JointError"]
        for resolution in (None, different_layer):
            with self.subTest(resolution=resolution):
                with patch.dict(
                    wrapper_globals,
                    {"_find_owner_root_layer": lambda _layer: resolution},
                ):
                    with self.assertRaisesRegex(joint_error, "same native layer"):
                        stage.GetRootLayer()

    def test_preassignment_external_prim_requires_caller_stage_across_mutation_and_rollback(self):
        external_stage = Usd.Stage.CreateInMemory()
        external_stage.DefinePrim("/World")
        external_stage.DefinePrim("/World/joints/driver")
        prim = external_stage.GetPrimAtPath("/World/joints/driver")
        stage_ref = weakref.ref(external_stage)
        self.assertIsInstance(prim, Usd.Prim)
        self.assertFalse(hasattr(prim, "_owner_assembly_stage_keepalive"))

        self.assembly.stage = external_stage
        self.assertIs(self.assembly.stage, external_stage)
        self.assertIs(self.assembly._stage_view_ref(), external_stage)
        self.assertFalse(hasattr(self.assembly, "_stage_projection"))

        self.assembly.set_q("driver", 28.0)
        self.assertIs(self.assembly.stage, external_stage)
        self.assertIs(stage_ref(), external_stage)
        self.assertTrue(prim)
        self.assertAlmostEqual(
            float(JOINTS.UsdPhysics.DriveAPI(prim, "angular").GetTargetPositionAttr().Get()),
            28.0,
        )
        before_rollback = external_stage.GetRootLayer().ExportToString()

        original_refresh = self.assembly._refresh_owner_stage_views

        def fail_after_view_refresh(*args, **kwargs):
            original_refresh(*args, **kwargs)
            raise JOINTS.JointError("injected external-view rollback failure")

        with patch.object(self.assembly, "_refresh_owner_stage_views", side_effect=fail_after_view_refresh):
            with self.assertRaisesRegex(JOINTS.JointError, "external-view rollback failure"):
                self.assembly.set_q("driver", 35.0)

        self.assertIs(self.assembly.stage, external_stage)
        self.assertIs(stage_ref(), external_stage)
        self.assertTrue(prim)
        self.assertEqual(external_stage.GetRootLayer().ExportToString(), before_rollback)
        self.assertAlmostEqual(
            float(JOINTS.UsdPhysics.DriveAPI(prim, "angular").GetTargetPositionAttr().Get()),
            28.0,
        )

        del external_stage
        gc.collect()
        self.assertIsNone(stage_ref())
        self.assertFalse(prim)

    def test_stage_prim_returning_methods_preserve_native_handles(self):
        pseudo_root = self.assembly.stage.GetPseudoRoot()
        stage_ref = self.assembly._stage_view_ref
        self.assertIsInstance(pseudo_root, Usd.Prim)
        self.assertIsNotNone(stage_ref())

        stage = self.assembly.stage
        stage.SetDefaultPrim(stage.GetPrimAtPath("/World"))
        del stage
        default_prim = self.assembly.stage.GetDefaultPrim()
        defined_prim = self.assembly.stage.DefinePrim("/World/caller_defined")
        overridden_prim = self.assembly.stage.OverridePrim("/World/caller_override")
        class_prim = self.assembly.stage.CreateClassPrim("/__class")
        traversed_prim = next(iter(self.assembly.stage.Traverse()))
        traversed_all_prim = next(iter(self.assembly.stage.TraverseAll()))
        prototypes = self.assembly.stage.GetPrototypes()

        prims = (
            pseudo_root,
            default_prim,
            defined_prim,
            overridden_prim,
            class_prim,
            traversed_prim,
            traversed_all_prim,
        )
        self.assertTrue(all(isinstance(prim, Usd.Prim) for prim in prims))
        self.assertTrue(
            all(prim._owner_assembly_stage_keepalive is stage_ref() for prim in prims)
        )
        self.assertIsInstance(prototypes, list)
        self.assertNotIn("/World/caller_defined", self.assembly.usda())
        self.assertNotIn("/World/caller_override", self.assembly.usda())

    def test_derived_navigation_prims_survive_drive_and_rejected_export_then_release(self):
        source = self.assembly.stage.GetPrimAtPath("/World/joints/driver")
        stage_ref = self.assembly._stage_view_ref
        source_path = source.GetPath()
        parent = source.GetParent()
        children = parent.GetChildren()
        all_children = parent.GetAllChildren()
        filtered_children = parent.GetFilteredChildren(Usd.TraverseInstanceProxies())
        derived = parent.GetChild("driver")
        sibling = source.GetNextSibling()
        filtered_sibling = source.GetFilteredNextSibling(Usd.TraverseInstanceProxies())
        source_copy = source.GetPrim()
        self.assertTrue(all(isinstance(prim, Usd.Prim) for prim in (parent, derived, sibling)))
        self.assertTrue(derived)
        self.assertTrue(sibling)
        self.assertTrue(filtered_sibling)
        self.assertEqual(str(derived.GetPath()), str(source_path))
        self.assertTrue(all(
            prim._owner_assembly_stage_keepalive is stage_ref()
            for prim in (parent, derived, sibling, filtered_sibling, source_copy, *children,
                         *all_children, *filtered_children)
            if prim
        ))
        del source, source_copy, parent, children, all_children, filtered_children
        gc.collect()
        self.assertIsNotNone(stage_ref())

        self.assembly.set_q("driver", 28.0)
        self.assertTrue(derived)
        self.assertAlmostEqual(
            float(JOINTS.UsdPhysics.DriveAPI(derived, "angular").GetTargetPositionAttr().Get()),
            28.0,
        )
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "rejected.usda"
            with patch.object(
                JOINTS, "_validate_exported_usd",
                side_effect=JOINTS.JointError("injected navigation-view export rejection"),
            ):
                with self.assertRaisesRegex(JOINTS.JointError, "navigation-view export rejection"):
                    self.assembly.export_usd(destination)
        self.assertTrue(derived)
        self.assertAlmostEqual(
            float(JOINTS.UsdPhysics.DriveAPI(derived, "angular").GetTargetPositionAttr().Get()),
            28.0,
        )

        del derived, sibling, filtered_sibling
        gc.collect()
        self.assertIsNone(stage_ref())

    def test_traversal_yield_alone_keeps_temporary_view_alive(self):
        iterator = iter(self.assembly.stage.Traverse())
        stage_ref = self.assembly._stage_view_ref
        yielded = next(iterator)
        self.assertIsInstance(yielded, Usd.Prim)
        self.assertIs(yielded._owner_assembly_stage_keepalive, stage_ref())
        del iterator
        gc.collect()
        self.assertIsNotNone(stage_ref())

        self.assembly.set_q("driver", 17.0)
        self.assertTrue(yielded)
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(
                JOINTS, "_validate_exported_usd",
                side_effect=JOINTS.JointError("injected traversal-view export rejection"),
            ):
                with self.assertRaisesRegex(JOINTS.JointError, "traversal-view export rejection"):
                    self.assembly.export_usd(Path(directory) / "rejected.usda")
        self.assertTrue(yielded)

        del yielded
        gc.collect()
        self.assertIsNone(stage_ref())

    def test_nonempty_prototype_navigation_keeps_view_alive_until_last_prim_release(self):
        stage = self.assembly.stage
        UsdGeom.Xform.Define(stage, "/World/LeaseAsset")
        UsdGeom.Xform.Define(stage, "/World/LeaseAsset/LeaseChild")
        instance = UsdGeom.Xform.Define(stage, "/World/LeaseInstance").GetPrim()
        instance.GetReferences().AddInternalReference("/World/LeaseAsset")
        instance.SetInstanceable(True)

        prototypes = stage.GetPrototypes()
        self.assertEqual(len(prototypes), 1)
        prototype = prototypes[0]
        instance_prim = stage.GetPrimAtPath("/World/LeaseInstance")
        instance_proxy = stage.GetPrimAtPath("/World/LeaseInstance/LeaseChild")
        prototype_from_instance = instance_prim.GetPrototype()
        prototype_child = instance_proxy.GetPrimInPrototype()
        instances = prototype_from_instance.GetInstances()
        prototype_child_from_parent = prototype_from_instance.GetChild("LeaseChild")
        stage_ref = self.assembly._stage_view_ref

        derived_prims = (
            prototype,
            instance_prim,
            instance_proxy,
            prototype_from_instance,
            prototype_child,
            prototype_child_from_parent,
            *instances,
        )
        self.assertTrue(all(isinstance(prim, Usd.Prim) and prim for prim in derived_prims))
        self.assertTrue(all(
            prim._owner_assembly_stage_keepalive is stage_ref()
            for prim in derived_prims
        ))
        self.assertEqual(len(instances), 1)

        del derived_prims
        del stage, instance, instance_prim, instance_proxy, prototype_from_instance
        del prototype_child, prototype_child_from_parent, instances, prototypes
        gc.collect()
        self.assertIsNotNone(stage_ref())
        self.assertTrue(prototype)
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(
                JOINTS, "_validate_exported_usd",
                side_effect=JOINTS.JointError("injected prototype-view export rejection"),
            ):
                with self.assertRaisesRegex(JOINTS.JointError, "prototype-view export rejection"):
                    self.assembly.export_usd(Path(directory) / "rejected.usda")
        self.assertTrue(prototype)

        del prototype
        gc.collect()
        self.assertIsNone(stage_ref())

    def test_unmarked_pxr_stage_wrappers_do_not_add_keepalives(self):
        stage = Usd.Stage.CreateInMemory()
        stage.DefinePrim("/World")
        stage.DefinePrim("/World/Child")
        root_layer = stage.GetRootLayer()
        prim = stage.GetPrimAtPath("/World/Child")
        parent = prim.GetParent()
        stage_ref = weakref.ref(stage)
        self.assertIsInstance(prim, Usd.Prim)
        self.assertIsInstance(parent, Usd.Prim)
        self.assertIsInstance(root_layer, Sdf.Layer)
        self.assertIs(stage.GetRootLayer(), root_layer)
        self.assertFalse(hasattr(stage, "_owner_assembly_stage_view"))
        self.assertFalse(hasattr(root_layer, "_owner_assembly_stage_keepalive"))
        self.assertFalse(hasattr(prim, "_owner_assembly_stage_keepalive"))
        self.assertFalse(hasattr(parent, "_owner_assembly_stage_keepalive"))

        del stage
        gc.collect()
        self.assertIsNone(stage_ref())
        self.assertFalse(prim)
        self.assertFalse(parent)

    def test_late_mutation_failures_restore_the_canonical_usd_stage(self):
        engine = self.assembly.engine
        engine_stage = engine.stage
        owner_stage = self.assembly.author_usd()
        self.assertIsNot(owner_stage, engine_stage)
        usd_text = engine_stage.GetRootLayer().ExportToString()
        engine_model, engine_data, engine_q = engine.model, engine.data, engine.q
        engine_state = engine.__dict__.copy()
        before = copy.deepcopy((engine.components, engine.joints, engine.origins, engine.links, engine.q))

        with self.assertRaises(JOINTS.JointError):
            self.assembly.drive_sequence([
                {"joint": "driver", "start": 0.0, "end": 20.0, "steps": 2},
                {"joint": "follower", "start": 0.0, "end": 10.0, "steps": 2, "axis": "unsupported"},
            ])
        self.assertIs(engine.stage, engine_stage)
        self.assertEqual(engine.stage.GetRootLayer().ExportToString(), usd_text)

        original = self.assembly._replace_engine_candidate
        def fail_after_commit(candidate):
            original(candidate)
            raise JOINTS.JointError("late canonical USD commit failure")
        self.assembly._replace_engine_candidate = fail_after_commit
        try:
            with self.assertRaises(JOINTS.JointError):
                self.assembly.set_q("driver", 15.0)
        finally:
            del self.assembly._replace_engine_candidate
        self.assertIs(engine.stage, engine_stage)
        self.assertIs(engine.model, engine_model)
        self.assertIs(engine.data, engine_data)
        self.assertIs(engine.q, engine_q)
        for key, value in engine_state.items():
            self.assertIs(engine.__dict__[key], value)
        self.assertEqual(engine.stage.GetRootLayer().ExportToString(), usd_text)
        self.assertEqual((engine.components, engine.joints, engine.origins, engine.links), before[:4])
        self.assertEqual(engine.q.tolist(), before[4].tolist())

    def test_direct_engine_changes_refresh_owner_stage_and_neutral_cache(self):
        owner_stage = self.assembly.author_usd()
        canonical_stage = self.assembly.engine.stage
        self.assertIsNot(owner_stage, canonical_stage)
        self.assembly._joint_world_frame("driver")
        neutral_cache = self.assembly._neutral_joint_frames
        old_text = canonical_stage.GetRootLayer().ExportToString()
        self.assembly.engine.set_coordinates("driver", angle=12.0)
        refreshed = self.assembly.stage
        self.assembly._joint_world_frame("driver")
        self.assertIs(refreshed, owner_stage)
        self.assertNotEqual(refreshed.GetRootLayer().ExportToString(), old_text)
        self.assertIsNot(self.assembly._neutral_joint_frames, neutral_cache)

    def test_spherical_set_limits_rolls_back_late_canonical_usd_failure(self):
        assembly = JOINTS.Assembly("limits rollback")
        body = JOINTS._safe.box((0.0, 0.0, 0.0), 2.0, 2.0, 2.0)
        assembly.add_part("root", body=body)
        assembly.add_part("ball", body=body)
        assembly.add_joint("ball_joint", "spherical", "root", "ball")
        engine_stage = assembly.engine.stage
        owner_stage = assembly.author_usd()
        self.assertIsNot(owner_stage, engine_stage)
        usd_text = engine_stage.GetRootLayer().ExportToString()
        engine_state = assembly.engine.__dict__.copy()
        original = assembly._replace_engine_candidate

        def fail_after_commit(candidate):
            original(candidate)
            raise JOINTS.JointError("late set_limits USD commit failure")

        assembly._replace_engine_candidate = fail_after_commit
        try:
            with self.assertRaises(JOINTS.JointError):
                assembly.set_limits("ball_joint", lower=-5.0, upper=5.0)
        finally:
            del assembly._replace_engine_candidate

        self.assertIs(assembly.engine.stage, engine_stage)
        self.assertEqual(assembly.engine.stage.GetRootLayer().ExportToString(), usd_text)
        for key, value in engine_state.items():
            self.assertIs(assembly.engine.__dict__[key], value)
        self.assertEqual((assembly.joints["ball_joint"].lower, assembly.joints["ball_joint"].upper), (None, None))

    def test_typed_export_rejection_restores_lazy_and_existing_stage_state(self):
        for lazy in (True, False):
            with self.subTest(lazy=lazy), tempfile.TemporaryDirectory() as directory:
                engine = KINEMATICS.Assembly("export rejection")
                if lazy:
                    engine.stage = None
                previous_stage = engine.stage
                previous_text = (
                    previous_stage.GetRootLayer().ExportToString()
                    if previous_stage is not None else None
                )
                destination = Path(directory) / "assembly.usda"
                destination.write_bytes(b"preserved")
                with patch.object(
                    KINEMATICS.legacy, "_validate_exported_usd",
                    side_effect=JOINTS.JointError("rejected export"),
                ):
                    with self.assertRaises(JOINTS.JointError):
                        engine.export_usd(destination)
                self.assertIs(engine.stage, previous_stage)
                if previous_stage is not None:
                    self.assertEqual(
                        engine.stage.GetRootLayer().ExportToString(), previous_text
                    )
                self.assertEqual(destination.read_bytes(), b"preserved")
                self.assertEqual(list(Path(directory).iterdir()), [destination])

    def test_mesh_only_part_does_not_create_native_placeholder(self):
        assembly = JOINTS.Assembly("mesh only")
        body = JOINTS._safe.box((0.0, 0.0, 0.0), 2.0, 2.0, 2.0)
        assembly.add_part("root", body=body)
        mesh = JOINTS._safe.tessellate(body)
        assembly.add_part("display", mesh=mesh)
        self.assertIsNone(assembly.engine.bodies["display"])
        self.assertEqual(assembly.parts["display"].mesh, mesh)
        with self.assertRaises(JOINTS.JointError):
            assembly.engine.add_contact_set([("root", "display")])
        default_part = JOINTS.Assembly("default part")
        default_part.add_part("box")
        self.assertIsNotNone(default_part.engine.bodies["box"])
        self.assertAlmostEqual(default_part.parts["box"].mesh["volume"], 200.0)

    def test_owner_q_order_matches_legacy_nested_traversal(self):
        assembly = JOINTS.Assembly("owner q traversal")
        body = JOINTS._safe.box((0.0, 0.0, 0.0), 1.0, 1.0, 1.0)
        for part in ("root", "a", "b", "a_leaf", "b_leaf"):
            assembly.add_part(part, body=body)
        for jid, parent, child in (("root_a", "root", "a"), ("root_b", "root", "b"),
                                   ("a_child", "a", "a_leaf"), ("b_child", "b", "b_leaf")):
            assembly.add_joint(jid, "revolute", parent, child)
        for jid, value in (("root_a", 10.0), ("root_b", 20.0), ("a_child", 40.0), ("b_child", 30.0)):
            assembly.set_q(jid, value)
        self.assertEqual([assembly.joints[jid].q_index for jid in
                          ("root_a", "root_b", "b_child", "a_child")], [0, 1, 2, 3])
        np.testing.assert_allclose(assembly.q, np.radians([10.0, 20.0, 30.0, 40.0]))


if __name__ == "__main__":
    unittest.main()
