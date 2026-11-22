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
