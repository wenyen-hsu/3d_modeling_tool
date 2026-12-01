from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import unittest
import weakref
from pathlib import Path
from unittest.mock import patch

import numpy as np

import kinematics as kernel
sys.modules["phase5_kinematics"] = kernel
import joints as owner_api


def pose(x=0.0, y=0.0, z=0.0):
    result = np.eye(4)
    result[:3, 3] = [x, y, z]
    return result.tolist()


def source_assembly(name, offset):
    assembly = kernel.Assembly(name)
    body = kernel.legacy._safe.box((0, 0, 0), 10, 10, 10)
    assembly.add_component("BASE", body, pose(offset), grounded=True)
    assembly.add_component("LINK", body, pose(offset + 30))
    assembly.as_built("joint", "revolute", "BASE", "LINK", kernel.frame((offset + 15, 5, 5)))
    assembly.add_component("SECOND", body, pose(offset + 60))
    assembly.as_built("second", "revolute", "BASE", "SECOND", kernel.frame((offset + 45, 5, 5)))
    assembly.add_motion_link("motion", "joint", "second", -2)
    assembly.set_coordinates("joint", angle=10)
    assembly.add_contact_set([("BASE", "LINK")])

    assembly.add_component("GROUP_BASE", body, pose(offset + 200))
    assembly.add_component("GROUP_LINK", body, pose(offset + 215))
    assembly.rigid_group("group", ["GROUP_BASE", "GROUP_LINK"])

    assembly.add_component("CONSTRAINT_BASE", body, pose(offset + 300), grounded=True)
    assembly.add_component("CONSTRAINT_LINK", body, pose(offset + 310))
    rows = [{"kind": "plane", "parent_frame": kernel.frame(z=axis),
             "child_frame": kernel.frame(z=axis), "distance": distance}
            for axis, distance in (((1, 0, 0), 10), ((0, 1, 0), 0), ((0, 0, 1), 0))]
    assembly.constrain_components("relation", "CONSTRAINT_BASE", "CONSTRAINT_LINK", rows)

    assembly.add_component("PLANAR_BASE", body, pose(offset + 400), grounded=True)
    assembly.add_component("PLANAR_LINK", body, pose(offset + 430))
    assembly.as_built("planar_joint", "planar", "PLANAR_BASE", "PLANAR_LINK",
                      kernel.frame((offset + 415, 5, 5)))
    assembly.set_coordinates("planar_joint", slide_x=2, slide_y=3, angle=20)
    return assembly


class ScopedAssemblyAuthorityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.first = source_assembly("owner document", 0)
        cls.second = source_assembly("forest document", 500)
        cls.first_definition = cls.first.definition()
        cls.second_definition = cls.second.definition()
        cls.first_bodies = dict(cls.first.bodies)
        cls.second_bodies = dict(cls.second.bodies)

    def setUp(self):
        self.authority = kernel.ScopedAssemblyAuthority(kernel.Assembly("canonical"))
        self.first_definition = copy.deepcopy(self.first_definition)
        self.second_definition = copy.deepcopy(self.second_definition)
        self.first_bodies = dict(self.first_bodies)
        self.second_bodies = dict(self.second_bodies)

    def test_scope_adapter_reads_do_not_rebuild_and_are_detached(self):
        owner_aliases = self.authority.import_scope("owner", self.first_definition, self.first_bodies)
        forest_aliases = self.authority.import_scope("forest", self.second_definition, self.second_bodies)
        self.assertNotEqual(owner_aliases["components"]["BASE"], forest_aliases["components"]["BASE"])
        self.assertNotEqual(owner_aliases["joints"]["joint"], forest_aliases["joints"]["joint"])

        adapters = {
            "owner": self.authority.adapter("owner"),
            "forest": self.authority.adapter("forest"),
        }
        expected = {scope: self.authority.project_scope(scope) for scope in adapters}
        fields = (
            "components", "origins", "joints", "groups", "links",
            "constraints", "bodies", "contacts",
        )
        with patch.object(self.authority, "project_scope", side_effect=AssertionError("full scope projection")):
            with patch.object(type(adapters["owner"]), "_candidate", side_effect=AssertionError("candidate rebuild")):
                views = {
                    scope: {name: getattr(adapter, name) for name in fields}
                    for scope, adapter in adapters.items()
                }
        for scope in adapters:
            definition, bodies = expected[scope]
            for name in fields:
                self.assertEqual(views[scope][name], bodies if name == "bodies" else definition[name])
            views[scope]["components"]["BASE"]["grounded"] = not definition["components"]["BASE"]["grounded"]
            self.assertEqual(
                self.authority.project_scope(scope)[0]["components"]["BASE"]["grounded"],
                definition["components"]["BASE"]["grounded"],
            )

    def test_overlapping_scopes_roundtrip_all_graph_references_and_metadata(self):
        first_metadata = {"sources": [{"id": "BASE", "material": "steel"}], "tag": "owner"}
        second_metadata = {"sources": [{"id": "BASE", "material": "aluminum"}], "tag": "forest"}
        canonical_engine = self.authority.engine
        first_aliases = self.authority.import_scope(
            "owner", self.first_definition, self.first_bodies, metadata=first_metadata
        )
        self.assertIs(self.authority.engine, canonical_engine)
        second_aliases = self.authority.import_scope(
            "forest", self.second_definition, self.second_bodies, metadata=second_metadata
        )
        self.assertIs(self.authority.engine, canonical_engine)
        for kind in kernel.ScopedAssemblyAuthority._KINDS:
            self.assertEqual(set(first_aliases[kind]), set(self.first_definition[kind]))
            self.assertEqual(set(second_aliases[kind]), set(self.second_definition[kind]))
            self.assertTrue(set(first_aliases[kind].values()).isdisjoint(second_aliases[kind].values()))

        first_definition, first_bodies = self.authority.project_scope("owner")
        second_definition, second_bodies = self.authority.project_scope("forest")
        self.assertEqual(first_definition, self.first_definition)
        self.assertEqual(second_definition, self.second_definition)
        for kind in kernel.ScopedAssemblyAuthority._KINDS:
            self.assertEqual(list(first_definition[kind]), list(self.first_definition[kind]))
            self.assertEqual(list(second_definition[kind]), list(self.second_definition[kind]))
        self.assertEqual(first_definition["contacts"], self.first_definition["contacts"])
        self.assertEqual(self.authority.scope_metadata("owner"), first_metadata)
        self.assertEqual(self.authority.scope_metadata("forest"), second_metadata)
        for cid, body in self.first_bodies.items():
            self.assertIs(first_bodies[cid], body)
            self.assertIs(self.authority.engine.bodies[first_aliases["components"][cid]], body)
        for cid, body in self.second_bodies.items():
            self.assertIs(second_bodies[cid], body)
            self.assertIs(self.authority.engine.bodies[second_aliases["components"][cid]], body)

        self.assertEqual(first_definition["joints"]["planar_joint"]["coordinates"],
                         {"slide_x": 2.0, "slide_y": 3.0, "angle": 20.0})
        self.assertIn("group", first_definition["groups"])
        self.assertIn("relation", first_definition["constraints"])
        self.assertIn(["BASE", "LINK"], first_definition["contacts"])
        self.assertIn("motion", first_definition["links"])
        self.assertEqual(first_definition["components"]["GROUP_BASE"]["grounded"], False)
        self.assertEqual(second_definition["components"]["PLANAR_LINK"]["pose"],
                         self.second_definition["components"]["PLANAR_LINK"]["pose"])

        projected_snapshot = self.authority.project_snapshot("owner")
        self.assertEqual(projected_snapshot["components"], first_definition["components"])
        self.assertEqual(projected_snapshot["joints"], first_definition["joints"])
        self.assertEqual(projected_snapshot["geometry"], self.first.snapshot()["geometry"])
        result = self.authority.project_result("owner", {
            "components": self.authority.engine.components,
            "origins": self.authority.engine.origins,
            "joints": self.authority.engine.joints,
            "groups": self.authority.engine.groups,
            "links": self.authority.engine.links,
            "constraints": self.authority.engine.constraints,
            "contacts": self.authority.engine.contacts,
        })
        self.assertEqual(result["components"], first_definition["components"])
        self.assertEqual(result["origins"], first_definition["origins"])
        self.assertEqual(result["joints"], first_definition["joints"])
        self.assertEqual(result["groups"], first_definition["groups"])
        self.assertEqual(result["links"], first_definition["links"])
        self.assertEqual(result["constraints"], first_definition["constraints"])
        self.assertEqual(result["contacts"], first_definition["contacts"])
        self.assertEqual(self.authority.project_result(
            "owner", self.authority.engine.components, kind="components"),
            first_definition["components"])
        forest_only_component = second_aliases["components"]["BASE"]
        self.assertEqual(self.authority.project_result(
            "owner", {forest_only_component: {"pose": pose(500)}}, kind="components"), {})

        history_source = kernel.Assembly("history source")
        body = kernel.legacy._safe.box((0, 0, 0), 4, 4, 4)
        history_source.add_component("root", body, grounded=True)
        history_source.add_component("arm", body, pose(20))
        history_source.as_built("joint", "revolute", "root", "arm", kernel.frame((10, 0, 0)))
        forest_source = kernel.Assembly("history forest")
        forest_source.add_component("root", body, grounded=True)
        forest_source.add_component("arm", body, pose(20))
        forest_source.as_built("joint", "revolute", "root", "arm", kernel.frame((10, 0, 0)))
        history_authority = kernel.ScopedAssemblyAuthority(kernel.Assembly("history canonical"))
        history_aliases = history_authority.import_scope(
            "owner", history_source.definition(), history_source.bodies
        )
        history_authority.import_scope("forest", forest_source.definition(), forest_source.bodies)
        joint_id = history_aliases["joints"]["joint"]
        history_source.set_coordinates("joint", angle=5)
        history_authority.engine.set_coordinates(joint_id, angle=5)
        first_capture = history_authority.engine.snapshot()
        isolated_first = history_source.snapshot()
        history_source.set_coordinates("joint", angle=15)
        history_authority.engine.set_coordinates(joint_id, angle=15)
        second_capture = history_authority.engine.snapshot()
        isolated_second = history_source.snapshot()
        history_source.set_coordinates("joint", angle=25)
        history_authority.engine.set_coordinates(joint_id, angle=25)
        first_result = history_authority.project_result("owner", first_capture)
        second_result = history_authority.project_result("owner", second_capture)
        self.assertEqual(first_result["name"], history_source.name)
        self.assertEqual(first_result["q"], isolated_first["q"])
        self.assertEqual(first_result["usd"], isolated_first["usd"])
        self.assertEqual(second_result["q"], isolated_second["q"])
        self.assertEqual(second_result["usd"], isolated_second["usd"])
        self.assertGreater(len(first_capture["q"]), len(first_result["q"]))
        self.assertEqual(first_result["components"]["arm"]["pose"],
                         first_capture["components"][history_aliases["components"]["arm"]]["pose"])
        self.assertEqual(second_result["components"]["arm"]["pose"],
                         second_capture["components"][history_aliases["components"]["arm"]]["pose"])
        self.assertNotEqual(first_result["components"]["arm"]["pose"],
                            second_result["components"]["arm"]["pose"])
        frames = history_authority.project_result("owner", {"frames": [first_capture, second_capture]})
        self.assertEqual(frames["frames"][0]["q"], isolated_first["q"])
        self.assertEqual(frames["frames"][1]["usd"], isolated_second["usd"])

    def test_real_owner_facade_import_preserves_owner_fields_limits_links_and_mesh_only_body(self):
        owner = owner_api.Assembly("owner-compatible source")
        body = owner_api._safe.box((0, 0, 0), 4, 3, 2)
        owner.add_part("root", body=body)
        owner.add_part("driver_part", body=body)
        owner.add_part("target_part", body=body)
        owner.add_part("ball_part", body=body)
        owner.add_part("fixed_part", body=body)
        owner.add_part("mesh_only", mesh={"positions": [], "indices": []})
        owner.add_joint("driver", "revolute", "root", "driver_part",
                        axis=(0, 3, 4), upper=50)
        owner.add_joint("target", "revolute", "root", "target_part", upper=10)
        owner.add_joint("ball", "spherical", "root", "ball_part", lower=-30)
        owner.add_joint("fixed", "fixed", "root", "fixed_part", lower=-5)
        owner.add_joint("mesh_rigid", "fixed", "root", "mesh_only")
        owner.set_q("driver", 20)
        owner.add_motion_link("driver", "target", 2)

        definition = owner.engine.definition()
        bodies = dict(owner.engine.bodies)
        self.assertEqual(definition["joints"]["driver"]["limits"]["angle"], [None, 50.0])
        self.assertEqual(definition["joints"]["fixed"]["owner_limits"], [-5.0, None])
        self.assertEqual(definition["joints"]["ball"]["owner_limits"], [-30.0, None])
        self.assertTrue(next(iter(definition["links"].values()))["owner_compatible_clamp"])
        self.assertNotEqual(definition["joints"]["target"]["coordinates"]["angle"],
                            definition["joints"]["driver"]["coordinates"]["angle"] * 2)
        self.assertIsNone(bodies["mesh_only"])

        for field, value in (("owner_axis", (0.0, 0.0, 1.0)),
                             ("arbitrary_extension", "not allowed")):
            strict_document = copy.deepcopy(self.first_definition)
            strict_document["joints"]["joint"][field] = value
            with self.assertRaises(kernel.JointError):
                kernel.Assembly.from_definition(strict_document, self.first_bodies)

        authority = kernel.ScopedAssemblyAuthority(kernel.Assembly("owner canonical"))
        aliases = authority.import_owner_scope("owner", owner, metadata={"source": "owner-api"})
        source_snapshot = owner.engine.snapshot()
        projected_snapshot = authority.project_result("owner", authority.engine.snapshot())
        self.assertEqual(projected_snapshot["q"], source_snapshot["q"])
        self.assertEqual(projected_snapshot["usd"], source_snapshot["usd"])
        self.assertIsNone(projected_snapshot["geometry"]["mesh_only"])
        projected, projected_bodies = authority.project_scope("owner")
        self.assertEqual(projected, definition)
        self.assertEqual(authority.scope_metadata("owner"), {"source": "owner-api"})
        for cid, source_body in bodies.items():
            self.assertIs(projected_bodies[cid], source_body)
            self.assertIs(authority.engine.bodies[aliases["components"][cid]], source_body)
        self.assertEqual(projected["joints"]["driver"]["owner_axis"], (0.0, 3.0, 4.0))
        self.assertEqual(projected["joints"]["driver"]["owner_drive"], "angular")
        self.assertEqual(projected["joints"]["target"]["coordinates"]["angle"], 0.0)

        projected_engine = kernel.Assembly._from_scoped_definition(
            projected, projected_bodies, owner_fields=True,
            optional_geometry=True, enforce_caps=True,
        )
        projected_owner = owner_api.Assembly("temporary projection")
        projected_owner._engine = projected_engine
        self.assertEqual(projected_owner.order, owner.order)
        self.assertEqual(projected_owner.q.tolist(), owner.q.tolist())
        self.assertEqual(
            [(jid, joint.q_index, joint.slide_index, joint.slide_y_index, joint.nq)
             for jid, joint in projected_owner.joints.items()],
            [(jid, joint.q_index, joint.slide_index, joint.slide_y_index, joint.nq)
             for jid, joint in owner.joints.items()],
        )

    def test_live_adapter_and_bound_owner_share_canonical_engine_and_rollback(self):
        body = kernel.legacy._safe.box((0, 0, 0), 4, 3, 2)
        owner = owner_api.Assembly("owner")
        owner.add_part("root", body=body)
        owner.add_part("link", body=body)
        owner.add_part("other", body=body)
        owner.add_joint("joint", "revolute", "root", "link", upper=50)
        owner.add_joint("second", "revolute", "root", "other", upper=45)
        owner.set_q("joint", 10)

        forest = kernel.Assembly("forest")
        forest.add_component("root", body, grounded=True)
        forest.add_component("link", body, pose(20))
        forest.add_component("other", body, pose(40))
        forest.as_built("joint", "revolute", "root", "link", kernel.frame((10, 0, 0)))
        forest.as_built("second", "revolute", "root", "other", kernel.frame((30, 0, 0)))
        forest.set_coordinates("joint", angle=5)
        isolated_forest = kernel.Assembly.from_definition(forest.definition(), dict(forest.bodies))

        authority = kernel.ScopedAssemblyAuthority(kernel.Assembly("canonical"))
        owner_aliases = authority.import_owner_scope("owner", owner)
        forest_aliases = authority.import_scope("forest", forest.definition(), dict(forest.bodies))
        canonical = authority.engine
        owner_q = owner.q.tolist()
        owner.bind_scoped_authority(authority, "owner")
        owner_adapter = owner.engine
        typed = authority.adapter("forest")
        self.assertIs(owner_adapter.canonical_engine, canonical)
        self.assertIs(typed.canonical_engine, canonical)
        self.assertEqual(owner.q.tolist(), owner_q)
        self.assertEqual(typed.q.tolist(), forest.q.tolist())
        self.assertLess(len(typed.q), len(canonical.q))
        self.assertEqual(typed.usda(), isolated_forest.usda())

        canonical_model, canonical_data, canonical_stage = canonical.model, canonical.data, canonical.stage
        canonical_usd = canonical_stage.GetRootLayer().ExportToString()
        owner_stage = owner.author_usd()
        self.assertFalse(hasattr(owner, "_stage_projection"))
        self.assertIs(owner._stage_view_ref(), owner_stage)
        self.assertTrue(all(isinstance(reference, weakref.ReferenceType) for reference in owner._stage_view_refs))
        self.assertIsNot(owner_stage, canonical_stage)
        owner_usd = owner_stage.GetRootLayer().ExportToString()
        owner_snapshot = owner.snapshot()
        self.assertEqual(
            typed.drive("joint", "angle", 5, 25, steps=2, restore=True),
            isolated_forest.drive("joint", "angle", 5, 25, steps=2, restore=True),
        )
        self.assertEqual(typed.dof_summary(), isolated_forest.dof_summary())
        self.assertEqual(typed.measure_dof("root", "link"),
                         isolated_forest.measure_dof("root", "link"))
        self.assertEqual(typed._component("link"), isolated_forest._component("link"))
        owner.validate()
        owner.poses_at("joint", 20)
        owner.fk()
        self.assertEqual(owner.snapshot(), owner_snapshot)
        self.assertIs(canonical.model, canonical_model)
        self.assertIs(canonical.data, canonical_data)
        self.assertIs(canonical.stage, canonical_stage)
        self.assertEqual(canonical.stage.GetRootLayer().ExportToString(), canonical_usd)
        self.assertIs(owner.stage, owner_stage)
        self.assertEqual(owner.stage.GetRootLayer().ExportToString(), owner_usd)

        owner_result = owner.set_q("joint", 25)
        self.assertEqual(owner_result["q"], owner.q.tolist())
        self.assertEqual(canonical.joints[owner_aliases["joints"]["joint"]]["coordinates"]["angle"], 25)
        self.assertEqual(typed.snapshot()["joints"]["joint"]["coordinates"]["angle"], 5)
        self.assertEqual(owner_adapter.joints["joint"]["coordinates"]["angle"], 25)
        self.assertEqual(typed.joints["joint"]["coordinates"]["angle"], 5)

        self.assertIsNone(typed.set_coordinates("joint", angle=40))
        typed_result = typed.snapshot()
        self.assertEqual(set(typed_result["joints"]), {"joint", "second"})
        self.assertEqual(len(typed_result["q"]), len(forest.q))
        self.assertEqual(canonical.joints[forest_aliases["joints"]["joint"]]["coordinates"]["angle"], 40)
        self.assertEqual(owner.joints["joint"].target, 25)
        self.assertEqual(typed.joints["joint"]["coordinates"]["angle"], 40)
        self.assertEqual(owner_adapter.joints["joint"]["coordinates"]["angle"], 25)

        canonical.set_coordinates(forest_aliases["joints"]["joint"], angle=55)
        self.assertEqual(typed.snapshot()["joints"]["joint"]["coordinates"]["angle"], 55)
        self.assertEqual(typed.joints["joint"]["coordinates"]["angle"], 55)
        self.assertEqual(typed.components, authority.project_scope("forest")[0]["components"])
        canonical.set_coordinates(owner_aliases["joints"]["joint"], angle=32)
        self.assertEqual(owner.joints["joint"].target, 32)
        self.assertEqual(owner_adapter.joints["joint"]["coordinates"]["angle"], 32)
        self.assertEqual(owner_adapter.components, authority.project_scope("owner")[0]["components"])

        owner_stage = owner.author_usd()
        canonical_stage = canonical.stage
        owner_stage_text = owner_stage.GetRootLayer().ExportToString()
        canonical_stage_text = canonical_stage.GetRootLayer().ExportToString()
        owner_before = owner.snapshot()
        forest_before = typed.snapshot()
        owner_components_before = owner_adapter.components
        owner_joints_before = owner_adapter.joints
        forest_components_before = typed.components
        forest_joints_before = typed.joints
        with self.assertRaises(owner_api.JointError):
            owner.drive_sequence([
                {"joint": "joint", "start": 0, "end": 20, "steps": 1},
                {"joint": "second", "start": 0, "end": 20, "steps": 1, "axis": "unsupported"},
            ])
        self.assertEqual(owner.snapshot(), owner_before)
        self.assertEqual(typed.snapshot(), forest_before)
        self.assertEqual(owner_adapter.components, owner_components_before)
        self.assertEqual(owner_adapter.joints, owner_joints_before)
        self.assertEqual(typed.components, forest_components_before)
        self.assertEqual(typed.joints, forest_joints_before)
        self.assertIs(owner.stage, owner_stage)
        self.assertEqual(owner.stage.GetRootLayer().ExportToString(), owner_stage_text)
        self.assertEqual(canonical.stage.GetRootLayer().ExportToString(), canonical_stage_text)

    def test_bound_owner_stage_assignment_is_local_and_tracks_owner_scope(self):
        body = kernel.legacy._safe.box((0, 0, 0), 4, 3, 2)
        owner = owner_api.Assembly("owner stage setter")
        owner.add_part("root", body=body)
        owner.add_part("link", body=body)
        owner.add_joint("joint", "revolute", "root", "link")
        authority = kernel.ScopedAssemblyAuthority(kernel.Assembly("canonical"))
        authority.import_owner_scope("owner", owner)
        owner.bind_scoped_authority(authority, "owner")

        assigned_stage = owner.author_usd()
        canonical_stage = authority.engine.stage
        canonical_text = canonical_stage.GetRootLayer().ExportToString()
        before_definition = owner.definition()
        canonical_owner_text = owner.usda()
        owner.stage = assigned_stage
        assigned_prim = assigned_stage.GetPrimAtPath("/World/joints/joint")
        assigned_stage.SetMetadata("comment", "assigned through owner adapter")
        self.assertIs(owner.stage, assigned_stage)
        self.assertEqual(owner.usda(), canonical_owner_text)
        self.assertNotIn("assigned through owner adapter", owner.usda())
        self.assertEqual(owner.definition(), before_definition)
        self.assertIs(authority.engine.stage, canonical_stage)
        self.assertEqual(authority.engine.stage.GetRootLayer().ExportToString(), canonical_text)

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "assigned.usda"
            owner.export_usd(output)
            self.assertEqual(output.read_text(), canonical_owner_text)

        owner.set_q("joint", 15)
        self.assertIs(owner.stage, assigned_stage)
        self.assertIsNot(authority.engine.stage, assigned_stage)
        canonical_stage = authority.engine.stage
        self.assertAlmostEqual(float(owner_api.UsdPhysics.DriveAPI(
            assigned_prim, "angular"
        ).GetTargetPositionAttr().Get()), 15.0)
        self.assertNotIn("assigned through owner adapter", owner.usda())
        self.assertNotIn("ArticulationRootAPI", canonical_stage.GetRootLayer().ExportToString())

        source = kernel.Assembly("typed scope")
        source.add_component("root", body, grounded=True)
        source.add_component("link", body)
        source.as_built("joint", "revolute", "root", "link", kernel.frame((2, 0, 0)))
        authority.import_scope("forest", source.definition(), source.bodies)
        typed = authority.adapter("forest")
        typed.set_coordinates("joint", angle=22)
        self.assertIs(owner.stage, assigned_stage)
        self.assertAlmostEqual(owner.joints["joint"].target, 15.0)
        self.assertNotIn("ArticulationRootAPI", authority.engine.stage.GetRootLayer().ExportToString())

        owner_text = owner.usda()
        owner_state = owner.snapshot()
        typed_state = typed.snapshot()
        engine_stage = authority.engine.stage
        engine_text = authority.engine.stage.GetRootLayer().ExportToString()
        original = owner._replace_engine_candidate

        def fail_after_commit(candidate):
            original(candidate)
            raise owner_api.JointError("late assigned-stage rollback")

        owner._replace_engine_candidate = fail_after_commit
        try:
            with self.assertRaisesRegex(owner_api.JointError, "late assigned-stage rollback"):
                owner.set_q("joint", 30)
        finally:
            del owner._replace_engine_candidate
        self.assertEqual(owner.snapshot(), owner_state)
        self.assertEqual(typed.snapshot(), typed_state)
        self.assertIs(owner.stage, assigned_stage)
        self.assertEqual(owner.usda(), owner_text)
        self.assertIs(authority.engine.stage, engine_stage)
        self.assertEqual(authority.engine.stage.GetRootLayer().ExportToString(), engine_text)
        self.assertAlmostEqual(float(owner_api.UsdPhysics.DriveAPI(
            assigned_prim, "angular"
        ).GetTargetPositionAttr().Get()), 15.0)

        owner.stage = None
        lazy_stage = owner.stage
        self.assertIsNotNone(lazy_stage)
        self.assertIsNot(lazy_stage, assigned_stage)
        self.assertIsNot(lazy_stage, authority.engine.stage)
        self.assertEqual(owner.usda(), lazy_stage.GetRootLayer().ExportToString())

    def test_bound_owner_can_be_imported_and_rebound_for_staging(self):
        body = kernel.legacy._safe.box((0, 0, 0), 4, 3, 2)
        owner = owner_api.Assembly("owner")
        owner.add_part("root", body=body)
        owner.add_part("link", body=body)
        owner.add_joint("joint", "revolute", "root", "link")
        owner.set_q("joint", 15)
        owner_definition = owner.engine.definition()
        owner_bodies = dict(owner.engine.bodies)

        source = kernel.Assembly("typed source")
        source.add_component("root", body, grounded=True)
        source.add_component("link", body, pose(20))
        source.as_built("joint", "revolute", "root", "link", kernel.frame((10, 0, 0)))
        original = kernel.ScopedAssemblyAuthority(kernel.Assembly("original"))
        original.import_owner_scope("owner", owner, metadata={"source": "owner"})
        original.import_scope("typed", source.definition(), dict(source.bodies))
        owner.bind_scoped_authority(original, "owner")

        staging = kernel.ScopedAssemblyAuthority(kernel.Assembly("staging"))
        owner.bind_scoped_authority(staging, "owner")
        self.assertEqual(set(staging._scopes), {"owner"})
        self.assertEqual(staging.project_scope("owner"), (owner_definition, owner_bodies))
        self.assertEqual(staging.scope_metadata("owner"), {"source": "owner"})
        self.assertIs(owner.engine.canonical_engine, staging.engine)
        self.assertIn("typed", original._scopes)

    def test_internal_paths_are_scope_unique_and_project_original_names(self):
        body = kernel.legacy._safe.box((0, 0, 0), 2, 2, 2)
        first = kernel.Assembly("first internal")
        second = kernel.Assembly("second internal")
        first.create_internal_component("inside", body, name="shared", source_body_id="body")
        second.create_internal_component("inside", body, name="shared", source_body_id="body")
        authority = kernel.ScopedAssemblyAuthority(kernel.Assembly("canonical"))
        first_aliases = authority.import_scope("first", first.definition(), first.bodies)
        second_aliases = authority.import_scope("second", second.definition(), second.bodies)

        first_internal = first_aliases["components"]["inside"]
        second_internal = second_aliases["components"]["inside"]
        self.assertNotEqual(authority.engine.components[first_internal]["path"],
                            authority.engine.components[second_internal]["path"])
        self.assertEqual(authority.project_scope("first")[0], first.definition())
        self.assertEqual(authority.project_scope("second")[0], second.definition())
        explicit_components = authority.project_result(
            "first", authority.engine.components, kind="components"
        )
        self.assertEqual(explicit_components, first.definition()["components"])
        self.assertEqual(explicit_components["inside"]["name"], "shared")
        self.assertEqual(explicit_components["inside"]["path"], "ROOT/shared")

    def test_union_validation_does_not_apply_single_document_collection_caps(self):
        body = kernel.legacy._safe.box((0, 0, 0), 1, 1, 1)
        scopes = []
        for name in ("left", "right"):
            assembly = kernel.Assembly(name)
            assembly.add_component("root", body, grounded=True)
            for index in range(1, 60):
                assembly.add_component(f"part_{index}", body, pose(index * 20))
                assembly.as_built(f"fixed_{index}", "fixed", "root", f"part_{index}",
                                  kernel.frame((index * 20, 0, 0)))
            scopes.append(assembly)

        authority = kernel.ScopedAssemblyAuthority(kernel.Assembly("large canonical"))
        authority.import_scope("left", scopes[0].definition(), scopes[0].bodies)
        authority.import_scope("right", scopes[1].definition(), scopes[1].bodies)
        self.assertEqual(len(authority.engine.components), 120)
        self.assertEqual(len(authority.project_scope("left")[0]["components"]), 60)
        self.assertEqual(len(authority.project_scope("right")[0]["components"]), 60)

    def test_invalid_replacement_preserves_engine_and_scope_state(self):
        aliases = self.authority.import_scope(
            "owner", self.first_definition, self.first_bodies,
            metadata={"revision": 1},
        )
        self.authority.import_scope("forest", self.second_definition, self.second_bodies)
        engine = self.authority.engine
        snapshot = engine.snapshot()
        digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True, allow_nan=False).encode()).hexdigest()
        model, data, stage = engine.model, engine.data, engine.stage
        body_references = dict(engine.bodies)
        scope_records = copy.deepcopy(self.authority._scopes)
        projected = self.authority.project_scope("owner")

        invalid = copy.deepcopy(self.first_definition)
        invalid["joints"]["joint"]["parent_origin"] = "missing_origin"
        with self.assertRaises(kernel.JointError):
            self.authority.import_scope("owner", invalid, self.first_bodies,
                                        metadata={"revision": 2}, replace=True)

        self.assertIs(self.authority.engine, engine)
        self.assertIs(engine.model, model)
        self.assertIs(engine.data, data)
        self.assertIs(engine.stage, stage)
        self.assertEqual(hashlib.sha256(json.dumps(engine.snapshot(), sort_keys=True, allow_nan=False).encode()).hexdigest(), digest)
        self.assertEqual(self.authority.project_scope("owner"), projected)
        self.assertEqual(self.authority.scope_metadata("owner"), {"revision": 1})
        self.assertEqual(self.authority._scopes, scope_records)
        for cid, body in body_references.items():
            self.assertIs(engine.bodies[cid], body)
        self.assertEqual(self.authority._scopes["owner"]["aliases"], aliases)

    def test_replace_from_self_is_a_noop(self):
        self.authority.import_scope("owner", self.first_definition, self.first_bodies,
                                    metadata={"tag": "owner"})
        self.authority.import_scope("forest", self.second_definition, self.second_bodies,
                                    metadata={"tag": "forest"})
        engine = self.authority.engine
        model, data, stage = engine.model, engine.data, engine.stage
        definitions = {scope: self.authority.project_scope(scope)
                       for scope in ("owner", "forest")}
        snapshot = engine.snapshot()
        usd = stage.GetRootLayer().ExportToString()
        scopes = copy.deepcopy(self.authority._scopes)

        self.authority.replace_from(self.authority)

        self.assertIs(self.authority.engine, engine)
        self.assertIs(engine.model, model)
        self.assertIs(engine.data, data)
        self.assertIs(engine.stage, stage)
        self.assertEqual(engine.snapshot(), snapshot)
        self.assertEqual(stage.GetRootLayer().ExportToString(), usd)
        self.assertEqual(self.authority._scopes, scopes)
        for scope in ("owner", "forest"):
            self.assertEqual(self.authority.project_scope(scope), definitions[scope])

    def test_rejected_combined_candidate_does_not_commit_replacement(self):
        self.authority.import_scope("owner", self.first_definition, self.first_bodies,
                                    metadata={"revision": 1})
        self.authority.import_scope("forest", self.second_definition, self.second_bodies)
        engine = self.authority.engine
        snapshot = engine.snapshot()
        model, data, stage = engine.model, engine.data, engine.stage
        body_references = dict(engine.bodies)
        scope_records = copy.deepcopy(self.authority._scopes)
        projected = self.authority.project_scope("owner")
        source_candidate = kernel.Assembly._from_scoped_definition(
            self.first_definition, self.first_bodies
        )

        with patch.object(kernel.Assembly, "_from_scoped_definition",
                          side_effect=[source_candidate, kernel.JointError("late combined validation rejection")]):
            with self.assertRaisesRegex(kernel.JointError, "late combined validation"):
                self.authority.import_scope("owner", self.first_definition, self.first_bodies,
                                            metadata={"revision": 2}, replace=True)

        self.assertIs(self.authority.engine, engine)
        self.assertIs(engine.model, model)
        self.assertIs(engine.data, data)
        self.assertIs(engine.stage, stage)
        self.assertEqual(engine.snapshot(), snapshot)
        self.assertEqual(self.authority.project_scope("owner"), projected)
        self.assertEqual(self.authority.scope_metadata("owner"), {"revision": 1})
        self.assertEqual(self.authority._scopes, scope_records)
        for cid, body in body_references.items():
            self.assertIs(engine.bodies[cid], body)


if __name__ == "__main__":
    unittest.main()
