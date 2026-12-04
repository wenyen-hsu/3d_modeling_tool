from __future__ import annotations

import copy
import importlib.metadata
import json
import os
import platform
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import viewer
from viewer import (
    DocumentError,
    Session,
    _document_content_digest,
    _history_definitions,
    _parse_document_bytes,
    _validate_document_envelope,
)


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "da002-box-100-v1.cadworkbench.json"
SMALL_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "hi005-box.cadworkbench.json"


def _fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _small_fixture() -> dict:
    return json.loads(SMALL_FIXTURE.read_text(encoding="utf-8"))


class DocumentRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.backup_path = Path(self.temporary.name) / "app-data" / "last-saved-document.cadworkbench.json"
        self.session = Session(document_backup_path=self.backup_path)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    @staticmethod
    def _owner_box_session(length: float) -> dict:
        dag = viewer.HistoryDAG()
        dag.add("box", {"origin": [0, 0, 0], "length": length, "width": 2, "height": 3})
        return dag.export_session()

    def test_owner_session_native_roundtrip_preserves_metadata_and_unassembled_components(self) -> None:
        for kind in ("face", "edge"):
            with self.subTest(selection=kind):
                source = Session()
                source.dag.add("box", {"origin": [0, 0, 0], "length": 10, "width": 8, "height": 6})
                owner = source.export_session()
                owner["parameters"] = {"owner_span": {"expr": "2 + 3"}}
                owner["history"][0]["parents"] = ["document_parameters"]
                owner["next_id"] = 41
                owner["selection"] = {"kind": kind, "id": 0}
                owner["components"] = {
                    name: {"name": name, "history": self._owner_box_session(length)}
                    for name, length in (("Part A", 4), ("Part B", 7))
                }
                owner["active_component"] = "Part B"

                imported = Session()
                imported.import_session(owner)
                native = imported.save_document()
                self.assertEqual(native["compatibility"]["version"], 2)
                self.assertNotIn("session", native["compatibility"])
                reopened = Session()
                reopened.load_document(native)

                self.assertEqual(reopened.dag._next_id, 41)
                self.assertEqual(reopened.dag.selection, owner["selection"])
                self.assertEqual(reopened.active_component, "Part B")
                self.assertEqual(reopened.export_session()["parameters"], owner["parameters"])
                exported = reopened.export_session()["components"]
                self.assertEqual(set(exported), {"Part A", "Part B"})
                self.assertEqual(exported["Part A"]["history"]["history"], owner["components"]["Part A"]["history"]["history"])
                self.assertEqual(exported["Part B"]["history"]["history"], owner["components"]["Part B"]["history"]["history"])
                invalid_native = copy.deepcopy(native)
                invalid_native["compatibility"]["next_id"] = 10**63
                invalid_native["integrity"]["digest"] = _document_content_digest(invalid_native)
                untouched = Session()
                before_document = untouched.save_document()
                before_bytes = untouched.save_document_to_backup()
                with self.assertRaises(DocumentError):
                    untouched.load_document(invalid_native)
                self.assertEqual(untouched.save_document(), before_document)
                self.assertEqual(untouched.save_document_to_backup(), before_bytes)

    @staticmethod
    def _assembly_poses(assembly) -> dict:
        return {pid: assembly.world_mesh(pid)["xform"] for pid in assembly.parts}

    def test_owner_arm_multi_gears_roundtrip_canonical_assembly_and_drive(self) -> None:
        for kind in ("arm", "multi", "gears"):
            with self.subTest(demo=kind):
                source = Session(document_backup_path=Path(self.temporary.name) / f"{kind}-source.json")
                source.assembly_action(kind)
                driver, driven = source.assembly.order[:2]
                if kind == "arm":
                    source.assembly.add_motion_link(driver, driven, ratio=0.1)
                elif kind == "multi":
                    source.assembly.set_limits(driver, lower=-45, upper=75)
                    source.assembly.add_motion_link(driver, driven, ratio=-0.5, offset=3)
                source.assembly.set_q(driver, 20)
                link = next(row for row in source.assembly.motion_links if row["driver"] == driver)
                ratio, offset = link["ratio"], link["offset"]

                expected_definition = source.assembly.definition()
                expected_joints = source.assembly.snapshot()["joints"]
                expected_poses = self._assembly_poses(source.assembly)
                expected_components = {
                    component["name"]: copy.deepcopy(component["history"])
                    for pid, component in source.components.items()
                }
                expected_volumes = {
                    source.components[pid]["name"]: round(source.component_bodies[pid].volume(), 6)
                    for pid in source.component_bodies
                }

                def assert_roundtrip(reopened: Session, label: str) -> None:
                    self.assertIsNotNone(reopened.assembly, label)
                    reopened_by_name = {
                        component["name"]: component for component in reopened.components.values()
                    }
                    self.assertEqual(set(reopened_by_name), set(expected_components), label)
                    self.assertEqual(
                        {name.lower().replace(" ", "_") for name in reopened_by_name},
                        set(reopened.assembly.parts),
                        label,
                    )
                    self.assertEqual(
                        {name: component["history"] for name, component in reopened_by_name.items()},
                        expected_components,
                        label,
                    )
                    self.assertEqual(
                        {component["name"]: round(reopened.component_bodies[pid].volume(), 6)
                         for pid, component in reopened.components.items()},
                        expected_volumes,
                        label,
                    )
                    self.assertEqual(reopened.assembly.definition(), expected_definition, label)
                    self.assertEqual(reopened.assembly.motion_links, source.assembly.motion_links, label)
                    self.assertEqual(reopened.assembly.snapshot()["joints"], expected_joints, label)
                    self.assertEqual(self._assembly_poses(reopened.assembly), expected_poses, label)

                def assert_post_open_drive(reopened: Session) -> None:
                    before = self._assembly_poses(reopened.assembly)
                    result = reopened.assembly_action(
                        "drive", {"joint": driver, "start": 20, "end": 20.5, "steps": 2}
                    )
                    self.assertTrue(result["ok"])
                    after = self._assembly_poses(reopened.assembly)
                    child = reopened.assembly.joints[driver].child
                    self.assertNotEqual(before[child], after[child])
                    targets = {
                        row["id"]: row["target"]
                        for row in reopened.assembly.snapshot()["joints"]
                    }
                    self.assertAlmostEqual(float(targets[driver]), 20.5)
                    self.assertAlmostEqual(float(targets[driven]), ratio * 20.5 + offset)

                owner_bytes = json.dumps(source.export_session(), sort_keys=True).encode("utf-8")
                owner_reopened = Session(
                    document_backup_path=Path(self.temporary.name) / f"{kind}-owner-open.json"
                )
                owner_reopened.import_session(json.loads(owner_bytes))
                assert_roundtrip(owner_reopened, f"{kind} owner session")
                assert_post_open_drive(owner_reopened)

                if kind == "multi":
                    componentless_owner = json.loads(owner_bytes)
                    componentless_owner["components"] = {}
                    componentless_imported = Session(
                        document_backup_path=Path(self.temporary.name) / "multi-componentless-owner.json"
                    )
                    componentless_imported.import_session(componentless_owner)
                    assert_roundtrip(componentless_imported, "multi componentless owner session")
                    componentless_native = componentless_imported.save_document()
                    self.assertTrue(componentless_native["components"])
                    self.assertIsNotNone(componentless_native["assembly"])
                    componentless_reopened = Session(
                        document_backup_path=Path(self.temporary.name) / "multi-componentless-native.json"
                    )
                    componentless_reopened.load_document(componentless_native)
                    assert_roundtrip(componentless_reopened, "multi componentless native document")

                native_bytes = source.save_document_to_backup()
                native_document = json.loads(native_bytes)
                native_reopened = Session(
                    document_backup_path=Path(self.temporary.name) / f"{kind}-native-open.json"
                )
                native_reopened.load_document(native_document)
                assert_roundtrip(native_reopened, f"{kind} native document")
                assert_post_open_drive(native_reopened)

    def test_rejected_edit_keeps_saved_bytes_and_clears_failure_markers(self) -> None:
        self.session.apply("box", {"origin": [0, 0, 0], "length": 10, "width": 8, "height": 6})
        box_id = self.session.dag.order[-1]
        saved_before_failure = self.session.save_document_to_backup()

        with self.assertRaises(Exception):
            self.session.edit(box_id, {"length": -1})
        failed = self.session.payload()
        self.assertEqual(failed["failed_at"], {"id": box_id, "op": "box"})
        self.assertTrue(failed["last_error"])
        self.assertEqual(self.session.save_document_to_backup(), saved_before_failure)

        self.session.edit(box_id, {"length": 12})
        recovered = self.session.payload()
        self.assertIsNone(recovered["failed_at"])
        self.assertIsNone(recovered["last_error"])
        saved_after_success = self.session.save_document_to_backup()

        with self.assertRaises(Exception):
            self.session.edit(box_id, {"length": -2})
        failed_again = self.session.payload()
        self.assertEqual(failed_again["failed_at"], {"id": box_id, "op": "box"})
        self.assertTrue(failed_again["last_error"])
        self.assertEqual(self.session.save_document_to_backup(), saved_after_success)

        reopened = Session(document_backup_path=Path(self.temporary.name) / "recovered-edit.json")
        reopened.load_document(json.loads(saved_after_success))
        recovered_after_open = reopened.payload()
        self.assertIsNone(recovered_after_open["failed_at"])
        self.assertIsNone(recovered_after_open["last_error"])

    def test_component_selection_next_id_and_canonical_edits_survive_owner_export(self) -> None:
        owner = Session().export_session()
        part_history = self._owner_box_session(4)
        part_history["next_id"] = 47
        part_history["selection"] = {"kind": "edge", "id": 0}
        owner["components"] = {"Part A": {"name": "Part A", "history": part_history}}
        owner["active_component"] = "Part A"
        session = Session()
        session.import_session(owner)
        pid = viewer._legacy_component_id("Part A")

        edited = viewer._fresh_dag(session.components[pid]["history"], session.components[pid].get("body_id"))
        edited.add("translate", {"offset": [3, 0, 0]})
        session.components[pid]["history"] = _history_definitions(edited)
        session.component_bodies[pid] = edited.body
        exported = session.export_session()["components"]["Part A"]["history"]
        self.assertEqual(exported["history"][-1]["op"], "translate")
        self.assertEqual(exported["next_id"], 47)
        self.assertEqual(exported["selection"], part_history["selection"])

        native = session.save_document()
        self.assertEqual(native["compatibility"]["version"], 3)
        self.assertEqual(native["compatibility"]["components"][pid]["next_id"], 47)
        reopened = Session()
        reopened.load_document(native)
        roundtrip = reopened.export_session()["components"]["Part A"]["history"]
        self.assertEqual(roundtrip["history"][-1]["op"], "translate")
        self.assertEqual(roundtrip["next_id"], 47)
        self.assertEqual(roundtrip["selection"], part_history["selection"])

        invalid = copy.deepcopy(native)
        invalid["compatibility"]["components"][pid]["next_id"] = 2
        invalid["integrity"]["digest"] = _document_content_digest(invalid)
        saved = reopened.save_document_to_backup()
        saved_bytes = reopened.document_backup_path.read_bytes()
        before = reopened.document_signature()
        with self.assertRaises(DocumentError):
            reopened.load_document(invalid)
        self.assertEqual(reopened.document_signature(), before)
        self.assertEqual(reopened.save_document_to_backup(), saved)
        self.assertEqual(reopened.document_backup_path.read_bytes(), saved_bytes)

        unknown = copy.deepcopy(native)
        unknown["compatibility"]["components"][pid]["unexpected"] = None
        unknown["integrity"]["digest"] = _document_content_digest(unknown)
        with self.assertRaises(DocumentError):
            reopened.load_document(unknown)
        self.assertEqual(reopened.document_signature(), before)
        self.assertEqual(reopened.document_backup_path.read_bytes(), saved_bytes)

        committed = Session()
        committed.dag.add("box", {"origin": [0, 0, 0], "length": 4, "width": 3, "height": 2})
        committed.dag._next_id = 52
        committed.dag.selection = {"kind": "edge", "id": 0}
        committed.commit_component("Committed")
        committed_native = committed.save_document()
        committed_id = viewer._legacy_component_id("Committed")
        self.assertEqual(committed_native["compatibility"]["components"][committed_id]["next_id"], 52)
        committed_reopen = Session()
        committed_reopen.load_document(committed_native)
        committed_history = committed_reopen.export_session()["components"]["Committed"]["history"]
        self.assertEqual(committed_history["next_id"], 52)
        self.assertEqual(committed_history["selection"], {"kind": "edge", "id": 0})

    def test_duplicate_component_labels_roundtrip_natively_but_reject_owner_export(self) -> None:
        session = Session()
        result = session.apply("box", {"length": 4, "width": 3, "height": 2})
        self.assertTrue(result["ok"], result.get("error"))
        session.capture_component({"id": "A", "name": "Duplicate"})
        session.capture_component({"id": "B", "name": "Duplicate", "parent": "A", "kind": "fixed"})
        native = session.save_document()

        reopened = Session()
        reopened.load_document(native)
        self.assertEqual([row["name"] for row in native["components"]], ["Duplicate", "Duplicate"])
        with self.assertRaises(DocumentError):
            reopened.export_session()

    def test_rehashed_legacy_compatibility_mismatch_is_atomic(self) -> None:
        source = Session()
        source.dag.add("box", {"origin": [0, 0, 0], "length": 5, "width": 4, "height": 3})
        source.compatibility_extension = {"version": 2}
        tampered = source.save_document()
        owner = source.export_session()
        matching = copy.deepcopy(tampered)
        matching["compatibility"] = {"version": 1, "session": copy.deepcopy(owner)}
        matching["integrity"]["digest"] = _document_content_digest(matching)
        migrated = Session()
        migrated.load_document(matching)
        self.assertAlmostEqual(migrated.dag.body.volume(), source.dag.body.volume())
        owner["history"][0]["params"]["length"] = 6
        tampered["compatibility"] = {"version": 1, "session": owner}
        tampered["integrity"]["digest"] = _document_content_digest(tampered)

        target = Session()
        target.dag.add("box", {"origin": [0, 0, 0], "length": 2, "width": 2, "height": 2})
        before_document = target.save_document()
        before_bytes = target.save_document_to_backup()
        with self.assertRaisesRegex(DocumentError, "disagrees with canonical"):
            target.load_document(tampered)
        self.assertEqual(target.save_document(), before_document)
        self.assertEqual(target.save_document_to_backup(), before_bytes)

    def test_malformed_owner_sessions_reject_without_changing_document_or_bytes(self) -> None:
        source = Session()
        source.dag.add("box", {"origin": [0, 0, 0], "length": 3, "width": 3, "height": 3})
        valid = source.export_session()
        malformed = copy.deepcopy(valid)
        malformed["version"] = 2
        unknown = copy.deepcopy(valid)
        unknown["unexpected"] = True
        duplicate = copy.deepcopy(valid)
        duplicate["history"].append(copy.deepcopy(duplicate["history"][0]))
        bool_version = copy.deepcopy(valid)
        bool_version["version"] = True
        stale_selection = copy.deepcopy(valid)
        stale_selection["selection"] = {"kind": "face", "id": 999999}
        unknown_selection = copy.deepcopy(valid)
        unknown_selection["selection"] = {"kind": "face", "id": 0, "owner": "unknown"}

        for invalid in (malformed, unknown, duplicate, bool_version, stale_selection, unknown_selection):
            with self.subTest(invalid=invalid.get("version"), keys=set(invalid)):
                target = Session()
                target.dag.add("box", {"origin": [0, 0, 0], "length": 2, "width": 2, "height": 2})
                before_document = target.save_document()
                before_bytes = target.save_document_to_backup()
                with self.assertRaises(DocumentError):
                    target.import_session(invalid)
                self.assertEqual(target.save_document(), before_document)
                self.assertEqual(target.save_document_to_backup(), before_bytes)

        valid_selection = copy.deepcopy(valid)
        valid_selection["selection"] = {"kind": "face", "id": 0}
        selected = viewer.HistoryDAG()
        root_session = {key: valid_selection[key] for key in
                        ("format", "version", "history", "parameters", "selection", "next_id")}
        selected.load_session(root_session)
        self.assertEqual(selected.selection, valid_selection["selection"])

    def test_legacy_export_rejects_native_only_state_without_touching_destination(self) -> None:
        scenarios = {
            "text type": [{"name": "label", "type": "text", "unit": "", "expression": "plate"}],
            "unit": [{"name": "length", "type": "number", "unit": "mm", "expression": 4}],
        }
        for label, rows in scenarios.items():
            with self.subTest(state=label):
                session = Session(document_backup_path=self.backup_path)
                session.dag.add("box")
                session.dag.update_parameters(rows=rows)
                if label == "text type":
                    session.commit_component("Core text")
                existing = Path(self.temporary.name) / label.replace(" ", "-") / "session.json"
                existing.parent.mkdir(parents=True)
                existing.write_bytes(b"preserve-this")
                with self.assertRaisesRegex(DocumentError, "native document save") as failure:
                    session.save_session(existing)
                self.assertEqual(failure.exception.code, "legacy_export_unsupported")
                self.assertEqual(existing.read_bytes(), b"preserve-this")
                missing_parent = Path(self.temporary.name) / f"not-created-{label.replace(' ', '-')}" / "nested"
                with self.assertRaisesRegex(DocumentError, "native document save"):
                    session.save_session(missing_parent / "session.json")
                self.assertFalse(missing_parent.exists())

                native = session.save_document()
                reopened = Session()
                reopened.load_document(native)
                self.assertEqual(reopened.dag.document_parameters(), session.dag.document_parameters())

        configured = Session(document_backup_path=self.backup_path)
        configured.dag.add("box")
        configured.dag.update_parameters(rows=[{
            "name": "length", "type": "number", "unit": "mm", "expression": 4,
        }])
        configured.dag.add_configuration("SMALL", [{
            "name": "length", "type": "number", "unit": "mm", "expression": 3,
        }])
        with self.assertRaisesRegex(DocumentError, "configurations.*native document save"):
            configured.export_session()
        native_configured = configured.save_document()
        configured_reopened = Session()
        configured_reopened.load_document(native_configured)
        self.assertEqual(configured_reopened.dag._parameter_table(), configured.dag._parameter_table())

        kinematic = Session(document_backup_path=self.backup_path)
        kinematic.assembly_action("kin_add_component", {"cid": "BASE", "grounded": True})
        self.assertIsNotNone(kinematic.kinematics)
        destination = Path(self.temporary.name) / "kinematic-session.json"
        destination.write_bytes(b"preserve-kinematics")
        with self.assertRaisesRegex(DocumentError, "kinematics.*native document save"):
            kinematic.save_session(destination)
        self.assertEqual(destination.read_bytes(), b"preserve-kinematics")
        native_kinematic = kinematic.save_document()
        kinematic_reopened = Session()
        kinematic_reopened.load_document(native_kinematic)
        self.assertEqual(kinematic_reopened.kinematics.definition(), kinematic.kinematics.definition())

    def test_legacy_hundred_feature_migration_preserves_checksum_and_reopens(self) -> None:
        legacy = _fixture()
        self.assertEqual(legacy["version"], 1)
        self.assertNotIn("undo_redo", legacy)
        self.assertEqual(len(legacy["history"]), 100)
        source_digest = _document_content_digest(legacy)

        payload = self.session.load_document(legacy)
        self.assertEqual(payload["document_status"]["state"], "migrated")
        self.assertEqual(payload["document_status"]["source_version"], 1)
        self.assertEqual(payload["document_status"]["feature_count"], 100)
        self.assertEqual(payload["document_status"]["checksum"], source_digest)
        self.assertEqual(len(self.session.dag.order), 100)
        volume = self.session.dag.body.volume()
        self.assertAlmostEqual(volume, 24.0, places=6)
        bbox = self.session.dag.mesh["bbox"]
        for actual, expected in zip(bbox["min"], [0.99, 0.0, 0.0]):
            self.assertAlmostEqual(actual, expected, places=6)
        for actual, expected in zip(bbox["max"], [4.99, 3.0, 2.0]):
            self.assertAlmostEqual(actual, expected, places=6)
        print(
            f"ACCEPTANCE migration 100/100 checksum={source_digest} "
            f"volume_mm3={volume!r} bbox={bbox}",
            flush=True,
        )

        migrated = self.session.save_document()
        self.assertEqual(migrated["version"], 3)
        self.assertEqual(migrated["integrity"]["algorithm"], "sha256")
        self.assertEqual(migrated["integrity"]["digest"], source_digest)
        self.assertEqual(migrated["history"], legacy["history"])
        self.assertEqual(migrated["undo_redo"], {"version": 1, "undo": [], "redo": []})

        with tempfile.TemporaryDirectory() as temporary:
            truncated_path = Path(temporary) / "truncated.json"
            truncated_path.write_bytes(FIXTURE.read_bytes()[:-10])
            with self.assertRaises(DocumentError) as caught:
                _parse_document_bytes(truncated_path.read_bytes())
            self.assertEqual(caught.exception.code, "invalid_json")
            rewritten_path = Path(temporary) / "rewritten-v3.json"
            rewritten_path.write_text(
                json.dumps(migrated, ensure_ascii=False, allow_nan=False, separators=(",", ":")),
                encoding="utf-8",
            )
            rewritten = _parse_document_bytes(rewritten_path.read_bytes())

        reopened = Session(document_backup_path=self.backup_path)
        reopened_payload = reopened.load_document(rewritten)
        self.assertEqual(reopened_payload["document_status"]["state"], "verified")
        self.assertEqual(reopened_payload["document_status"]["checksum"], source_digest)
        self.assertEqual(reopened.save_document(), migrated)
        self.assertEqual(_history_definitions(reopened.dag), legacy["history"])
        reopened_volume = reopened.dag.body.volume()
        self.assertAlmostEqual(reopened_volume, 24.0, places=6)
        self.assertEqual(reopened.dag.mesh["bbox"], bbox)
        print(
            f"ACCEPTANCE v3 rewrite/reopen 100/100 checksum={source_digest} "
            f"volume_mm3={reopened_volume!r} bbox={reopened.dag.mesh['bbox']}",
            flush=True,
        )

    def test_digest_normalizes_integral_numbers_and_keeps_boolean_distinct(self) -> None:
        integer_document = {"name": "numeric", "value": 1, "negative_zero": 0, "flag": True}
        float_document = {"name": "numeric", "value": 1.0, "negative_zero": -0.0, "flag": True}
        self.assertEqual(
            _document_content_digest(integer_document),
            _document_content_digest(float_document),
        )
        self.assertEqual(
            _document_content_digest({"values": [1, 2]}),
            _document_content_digest({"values": (1, 2)}),
        )
        self.assertNotEqual(
            _document_content_digest({"flag": True}),
            _document_content_digest({"flag": 1}),
        )
        self.assertNotEqual(
            _document_content_digest({"value": 2**53}),
            _document_content_digest({"value": 2**53 + 1}),
        )

    def test_checksum_tamper_rejects_before_geometry_replay_and_keeps_live_state(self) -> None:
        self.session.load_document(_small_fixture())
        baseline = self.session.save_document()
        tampered = copy.deepcopy(baseline)
        tampered["history"][0]["params"]["length"] = 6.0
        with patch.object(viewer, "_fresh_dag") as replay:
            with self.assertRaises(DocumentError) as caught:
                self.session.load_document(tampered)
        self.assertEqual(caught.exception.code, "integrity_mismatch")
        replay.assert_not_called()
        self.assertEqual(self.session.save_document(), baseline)

    def test_document_envelope_rejects_bool_future_version_and_unknown_fields(self) -> None:
        baseline = self.session.save_document()
        invalid_cases = []
        boolean_version = copy.deepcopy(baseline)
        boolean_version["version"] = True
        invalid_cases.append((boolean_version, "invalid_version"))
        future_version = copy.deepcopy(baseline)
        future_version["version"] = viewer.DOCUMENT_VERSION + 1
        invalid_cases.append((future_version, "unsupported_version"))
        missing_v2_history = copy.deepcopy(baseline)
        missing_v2_history.pop("undo_redo")
        missing_v2_history["integrity"]["digest"] = _document_content_digest(missing_v2_history)
        invalid_cases.append((missing_v2_history, "invalid_document"))
        unknown_field = copy.deepcopy(baseline)
        unknown_field["unmodeled"] = {"must_not_be_dropped": True}
        invalid_cases.append((unknown_field, "invalid_document"))

        for document, code in invalid_cases:
            with self.subTest(code=code):
                with self.assertRaises(DocumentError) as caught:
                    self.session.load_document(document)
                self.assertEqual(caught.exception.code, code)

        for raw, code in (
            (b'{"format":"x","format":"y"}', "duplicate_key"),
            (b'{"format":"x","value":NaN}', "invalid_json"),
            (b'{"format":"x",', "invalid_json"),
        ):
            with self.subTest(raw=raw):
                with self.assertRaises(DocumentError) as caught:
                    _parse_document_bytes(raw)
                self.assertEqual(caught.exception.code, code)

    def test_legacy_migration_preserves_assembly_material_history_and_undo_redo(self) -> None:
        source = Session(document_backup_path=self.backup_path)
        source.load_document(_small_fixture())
        source.set_document_name("Assembly source")
        source.set_material({"name": "Aluminum", "density_kg_m3": 2700.0})
        source.capture_component({"id": "base"})
        source.capture_component({
            "id": "arm",
            "parent": "base",
            "joint_id": "hinge",
            "kind": "revolute",
            "origin": [4.0, 0.0, 0.0],
            "axis": [0.0, 0.0, 1.0],
        })
        source.assembly_action("set_q", {"joint": "hinge", "value": 12.0})
        source.edit("n1", {"length": 5.0})
        source.edit("n1", {"length": 6.0})
        source.undo()
        version_two = source.save_document()
        legacy = copy.deepcopy(version_two)
        legacy["version"] = 1
        legacy.pop("integrity")
        expected_digest = _document_content_digest(legacy)

        migrated = Session(document_backup_path=self.backup_path)
        result = migrated.load_document(legacy)
        actual = migrated.save_document()
        self.assertEqual(result["document_status"]["state"], "migrated")
        self.assertEqual(actual["integrity"]["digest"], expected_digest)
        self.assertEqual(actual["units"], legacy["units"])
        self.assertEqual(actual["material"], legacy["material"])
        self.assertEqual(actual["history"], legacy["history"])
        self.assertEqual(actual["components"], legacy["components"])
        self.assertEqual(actual["assembly"], legacy["assembly"])
        self.assertEqual(actual["undo_redo"], legacy["undo_redo"])
        self.assertTrue(actual["undo_redo"]["undo"])
        self.assertTrue(actual["undo_redo"]["redo"])

    def test_explicit_save_metadata_and_restart_recovery(self) -> None:
        legacy = _fixture()
        migrated = self.session.load_document(legacy)
        expected_checksum = migrated["document_status"]["checksum"]
        self.assertEqual(migrated["document_status"]["state"], "migrated")
        self.assertEqual(migrated["document_status"]["feature_count"], 100)
        self.assertFalse(self.backup_path.exists())
        self.session.save_document()
        self.assertFalse(self.backup_path.exists())

        saved = self.session.save_document_to_backup()
        saved_document = json.loads(saved)
        self.assertEqual(saved_document["integrity"]["digest"], expected_checksum)
        self.assertEqual(self.backup_path.read_bytes(), saved)
        self.assertEqual(os.stat(self.backup_path).st_mode & 0o777, 0o600)
        metadata = self.session.backup_metadata()
        self.assertEqual(
            metadata,
            {
                "available": True,
                "name": "DA-002 100-feature box",
                "feature_count": 100,
                "checksum": expected_checksum,
            },
        )

        self.session.set_document_name("Unsaved edit")
        restarted = Session(document_backup_path=self.backup_path)
        recovered = restarted.recover_document()
        self.assertEqual(recovered["document_status"]["state"], "recovered")
        self.assertEqual(recovered["document_status"]["name"], "DA-002 100-feature box")
        self.assertEqual(recovered["document_status"]["feature_count"], 100)
        self.assertEqual(recovered["document_status"]["checksum"], expected_checksum)
        self.assertEqual(len(restarted.dag.order), 100)
        self.assertEqual(restarted.document_name, "DA-002 100-feature box")
        recovered_volume = restarted.dag.body.volume()
        recovered_bbox = restarted.dag.mesh["bbox"]
        self.assertAlmostEqual(recovered_volume, 24.0, places=6)
        for actual, expected in zip(recovered_bbox["min"], [0.99, 0.0, 0.0]):
            self.assertAlmostEqual(actual, expected, places=6)
        for actual, expected in zip(recovered_bbox["max"], [4.99, 3.0, 2.0]):
            self.assertAlmostEqual(actual, expected, places=6)
        self.assertEqual(self.backup_path.read_bytes(), saved)
        print(
            f"ACCEPTANCE restart recovery 100/100 checksum={expected_checksum} "
            f"volume_mm3={recovered_volume!r} bbox={recovered_bbox}",
            flush=True,
        )

    def test_recovery_restores_saved_active_body_selection(self) -> None:
        target_id = self.session.apply(
            "box",
            {"origin": [0.0, 0.0, 0.0], "length": 10.0, "width": 8.0, "height": 6.0},
        )["active_body_id"]
        tool_id = self.session.apply(
            "box",
            {
                "origin": [6.0, 1.0, 1.0],
                "length": 6.0,
                "width": 6.0,
                "height": 4.0,
                "new_body": True,
            },
        )["active_body_id"]
        self.session.apply(
            "combine",
            {
                "operation": "intersection",
                "target_body_id": target_id,
                "tool_body_ids": [tool_id],
                "keep_tools": True,
            },
        )
        self.session.select_body(tool_id)
        saved = json.loads(self.session.save_document_to_backup())
        self.assertEqual(saved["active_body_id"], tool_id)
        self.session.select_body(target_id)

        restarted = Session(document_backup_path=self.backup_path)
        payload = restarted.recover_document()
        self.assertEqual(payload["document_status"]["state"], "recovered")
        self.assertEqual(payload["active_body_id"], tool_id)
        self.assertAlmostEqual(payload["physical"]["part"]["volume_mm3"], 144.0, places=6)
        self.assertEqual(payload["physical"]["part"]["centroid_mm"], [9.0, 4.0, 3.0])

    def test_tuple_history_parameters_save_and_recover_as_json_arrays(self) -> None:
        self.session.apply("box")
        self.session.apply("translate", {"offset": (2.0, 0.0, 0.0)})
        last_node = self.session.dag.nodes[self.session.dag.order[-1]]
        self.assertIsInstance(last_node.params["offset"], tuple)

        internal_document, expected_bytes = self.session._document_bytes(include_replay=True)
        with self.assertRaisesRegex(DocumentError, "tuple"):
            _validate_document_envelope(internal_document)

        saved_bytes = self.session.save_document_to_backup()
        self.assertEqual(saved_bytes, expected_bytes)
        self.assertEqual(self.backup_path.read_bytes(), expected_bytes)
        saved_document = _parse_document_bytes(saved_bytes)
        self.assertEqual(saved_document["history"][-1]["params"]["offset"], [2.0, 0.0, 0.0])

        restarted = Session(document_backup_path=self.backup_path)
        with patch.dict(os.environ, {"CADWORKBENCH_REPLAY_CACHE": "0"}):
            payload = restarted.recover_document()
        self.assertEqual(payload["geometry_verification"]["status"], "unverified")
        restarted.wait_for_geometry_verification()
        payload = restarted.payload()
        self.assertEqual(payload["document_status"]["state"], "recovered")
        self.assertEqual(_history_definitions(restarted.dag), saved_document["history"])
        self.assertAlmostEqual(restarted.dag.body.volume(), self.session.dag.body.volume(), places=6)
        self.assertEqual(self.backup_path.read_bytes(), expected_bytes)

    def test_corrupt_or_missing_backup_rejects_without_live_state_change(self) -> None:
        self.session.load_document(_small_fixture())
        baseline = self.session.save_document()
        missing = self.session.backup_metadata()
        self.assertFalse(missing["available"])
        self.assertEqual(missing["code"], "backup_missing")
        with self.assertRaises(DocumentError) as caught:
            self.session.recover_document()
        self.assertEqual(caught.exception.code, "backup_missing")
        self.assertEqual(self.session.save_document(), baseline)

        self.backup_path.parent.mkdir(parents=True)
        self.backup_path.write_bytes(b'{"format":')
        corrupt = self.session.backup_metadata()
        self.assertFalse(corrupt["available"])
        self.assertEqual(corrupt["code"], "backup_corrupt")
        with self.assertRaises(DocumentError) as caught:
            self.session.recover_document()
        self.assertEqual(caught.exception.code, "backup_corrupt")
        self.assertEqual(self.session.save_document(), baseline)

        tampered = self.session.save_document()
        tampered["history"][0]["params"]["length"] = 6.0
        self.backup_path.write_text(json.dumps(tampered), encoding="utf-8")
        self.assertEqual(self.session.backup_metadata()["code"], "backup_corrupt")
        with self.assertRaises(DocumentError) as caught:
            self.session.recover_document()
        self.assertEqual(caught.exception.code, "backup_corrupt")
        self.assertEqual(self.session.save_document(), baseline)

    def test_failed_atomic_write_preserves_previous_backup_and_model(self) -> None:
        self.session.load_document(_small_fixture())
        old_backup = b"previous last-good backup"
        self.backup_path.parent.mkdir(parents=True)
        self.backup_path.write_bytes(old_backup)
        before = self.session.save_document()
        before_status = self.session.payload()["document_status"]

        with patch.object(viewer.os, "replace", side_effect=OSError("simulated disk failure")):
            with self.assertRaises(DocumentError) as caught:
                self.session.save_document_to_backup()
        self.assertEqual(caught.exception.code, "backup_write_failed")
        self.assertEqual(self.backup_path.read_bytes(), old_backup)
        self.assertEqual(self.session.save_document(), before)
        self.assertEqual(self.session.payload()["document_status"], before_status)

        with patch.object(
            viewer,
            "_validate_document_shapes",
            side_effect=DocumentError("invalid_document", "simulated validation failure"),
        ):
            with self.assertRaises(DocumentError) as caught:
                self.session.save_document_to_backup()
        self.assertEqual(caught.exception.code, "invalid_document")
        self.assertEqual(self.backup_path.read_bytes(), old_backup)
        self.assertEqual(self.session.save_document(), before)
        self.assertEqual(self.session.payload()["document_status"], before_status)

    def test_save_reuses_replay_validation_and_rejects_damaged_active_history(self) -> None:
        self.session.load_document(_small_fixture())
        with patch.object(viewer, "_fresh_dag", side_effect=AssertionError("unexpected replay")) as replay:
            self.session.save_document_to_backup()
        replay.assert_not_called()
        last_good_backup = self.backup_path.read_bytes()

        first_node = self.session.dag.order[0]
        self.session.dag.nodes[first_node].op = "unavailable_operation"
        damaged_document = self.session.save_document()
        status_before = self.session.payload()["document_status"]
        with patch.object(viewer, "_atomic_write_bytes") as atomic_write:
            with self.assertRaises(DocumentError) as caught:
                self.session.save_document_to_backup()
        self.assertEqual(caught.exception.code, "invalid_document")
        atomic_write.assert_not_called()
        self.assertEqual(self.backup_path.read_bytes(), last_good_backup)
        self.assertEqual(self.session.save_document(), damaged_document)
        self.assertEqual(self.session.payload()["document_status"], status_before)


def _print_acceptance_environment() -> None:
    try:
        source_sha = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        dirty = bool(
            subprocess.check_output(
                ["git", "status", "--porcelain", "--untracked-files=all"],
                cwd=ROOT,
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
        )
    except (OSError, subprocess.CalledProcessError):
        source_sha = "unavailable"
        dirty = None
    probe = Session()
    probe.apply("box")
    backend = probe.dag.body.backend
    print(f"Source commit SHA: {source_sha}")
    print(f"Source working tree: {'dirty' if dirty else 'clean' if dirty is not None else 'unavailable'}")
    print("Acceptance scope: source/native tests only; installed macOS app/UI not exercised")
    if sys.platform == "darwin":
        try:
            macos_build = subprocess.check_output(
                ["sw_vers", "-buildVersion"], text=True, stderr=subprocess.DEVNULL
            ).strip()
        except (OSError, subprocess.CalledProcessError):
            macos_build = "unavailable"
        print(f"macOS {platform.mac_ver()[0]} build {macos_build}; arch={platform.machine()}")
    print(f"Geometry backend: {backend}")
    for distribution in ("cadquery-ocp-novtk", "cadquery-ocp", "usd-brep", "usd-core", "pin"):
        try:
            installed = importlib.metadata.version(distribution)
        except importlib.metadata.PackageNotFoundError:
            continue
        print(f"{distribution}={installed}")


if __name__ == "__main__":
    _print_acceptance_environment()
    unittest.main(verbosity=2)
