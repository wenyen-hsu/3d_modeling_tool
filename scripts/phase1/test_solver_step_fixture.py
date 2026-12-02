from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "phase1"))
sys.path.insert(0, str(ROOT / "scripts" / "phase0"))
sys.path.insert(0, str(ROOT / "scripts" / "phase2"))
sys.path.insert(0, str(ROOT / "scripts" / "phase3"))

import viewer
from viewer import Session


NATIVE_SHA256 = "22654a2016c86ca943877150cf36d25d2d36bb1e03bf71f41cc08b1eda7bde03"
STEP_SHA256 = "feb3b576fdbe864dcad575d93fa552ae413adba80afbd813c5851b807401bea7"
ORACLE_SHA256 = "7d76c3c07dfe9bf511bcb7fc0aa34d370584b60958d1cf8a50c7993c0bcd8117"


def _fixture_environment():
    native = os.environ.get("CADWORKBENCH_NATIVE_FIXTURE")
    original_step = os.environ.get("CADWORKBENCH_ORIGINAL_STEP")
    oracle = os.environ.get("CADWORKBENCH_STEP_ORACLE")
    oracle_python = os.environ.get("CADWORKBENCH_STEP_ORACLE_PYTHON")
    return tuple(Path(value) for value in (native, original_step, oracle, oracle_python) if value)


FIXTURE_READY = len(_fixture_environment()) == 4


@unittest.skipUnless(
    FIXTURE_READY,
    "set CADWORKBENCH_NATIVE_FIXTURE, CADWORKBENCH_ORIGINAL_STEP, "
    "CADWORKBENCH_STEP_ORACLE, and CADWORKBENCH_STEP_ORACLE_PYTHON",
)
class NativeFixturePrecisionTests(unittest.TestCase):
    def readback(self, python, oracle, step):
        return subprocess.run(
            [str(python), str(oracle), str(step), "--expected-size-mm", "10"],
            check=False,
            capture_output=True,
            text=True,
        )

    def test_original_load_legacy_compatibility_and_authoring_replay_step_readback(self):
        native, original_step, oracle, oracle_python = _fixture_environment()
        self.assertEqual(hashlib.sha256(native.read_bytes()).hexdigest(), NATIVE_SHA256)
        self.assertEqual(hashlib.sha256(original_step.read_bytes()).hexdigest(), STEP_SHA256)
        self.assertEqual(hashlib.sha256(oracle.read_bytes()).hexdigest(), ORACLE_SHA256)

        original = self.readback(oracle_python, oracle, original_step)
        self.assertEqual(original.returncode, 2, original.stdout + original.stderr)
        original_report = json.loads(original.stdout)
        self.assertEqual(original_report["status"], "not_established")
        self.assertEqual(original_report["error"]["code"], "unsupported_geometry")

        fixture_document = json.loads(native.read_text())
        self.assertEqual(
            [node["op"] for node in fixture_document["history"]],
            ["sketch", "sketch_extrude"],
        )
        with patch.dict(os.environ, {"CADWORKBENCH_REPLAY_CACHE": "0"}):
            loaded = Session()
            loaded.load_document(fixture_document)
            self.assertEqual(
                viewer._history_definitions(loaded.dag),
                fixture_document["history"],
            )
            sketch_id = loaded.dag.sketch_node_id()
            original_points = copy.deepcopy(loaded.dag.nodes[sketch_id].params["points"])
            self.assertEqual(original_points, fixture_document["history"][0]["params"]["points"])
            original_digest = viewer._document_content_digest(loaded.save_document())
            self.assertEqual(
                original_digest,
                viewer._document_content_digest(fixture_document),
            )
            stale = copy.deepcopy(fixture_document)
            stale["replay_artifact"]["key"] = "0" * 64
            stale_loaded = Session()
            stale_loaded.load_document(stale)
            self.assertEqual(viewer._history_definitions(stale_loaded.dag), fixture_document["history"])
            self.assertEqual(stale_loaded.dag.nodes[sketch_id].params["points"], original_points)
            self.assertEqual(
                viewer._document_content_digest(stale_loaded.save_document()),
                original_digest,
            )

            authored = Session()
            creation_params = copy.deepcopy(fixture_document["history"][0]["params"])
            creation_params.pop("body_id", None)
            creation_params.pop("plane_ref", None)
            creation_params.pop("_solved", None)
            authored.apply("sketch", creation_params)
            authored_sketch_id = authored.dag.sketch_node_id()
            self.assertLess(
                authored.dag.nodes[authored_sketch_id].params["_solved"]["residual"],
                1e-12,
            )

            perturbed_points = copy.deepcopy(original_points)
            perturbed_points["p1"][0] += 1e-4
            loaded.edit(sketch_id, {"points": perturbed_points})
            edited_params = loaded.dag.nodes[sketch_id].params
            self.assertLess(edited_params["_solved"]["residual"], 1e-12)
            extrusion_id = next(node_id for node_id in loaded.dag.order if loaded.dag.nodes[node_id].op == "sketch_extrude")
            self.assertEqual(loaded.dag.nodes[extrusion_id].params["sketch"]["points"], edited_params["points"])
            saved = loaded.save_document(include_replay=True)
            stale_authored = copy.deepcopy(saved)
            stale_authored["replay_artifact"]["key"] = "0" * 64
            reopened = Session()
            reopened.load_document(stale_authored)
            reopened.wait_for_geometry_verification()
            self.assertEqual(
                viewer._document_content_digest(reopened.save_document()),
                viewer._document_content_digest(saved),
            )
            self.assertEqual(reopened.dag.nodes[sketch_id].params["points"], edited_params["points"])
            self.assertIn(extrusion_id, reopened.dag.bodies)
            step = reopened.export_step("active")
            repeated = Session()
            repeated.load_document(reopened.save_document())
            repeated.wait_for_geometry_verification()
            repeated_step = repeated.export_step("active")
        with tempfile.TemporaryDirectory(prefix="cadworkbench-step-") as directory:
            candidate_step = Path(directory) / "candidate.step"
            candidate_step.write_bytes(step)
            candidate = self.readback(oracle_python, oracle, candidate_step)
        self.assertEqual(candidate.returncode, 0, candidate.stdout + candidate.stderr)
        candidate_report = json.loads(candidate.stdout)
        self.assertEqual(candidate_report["status"], "measured")
        self.assertTrue(candidate_report["measurements"]["canonical_match"])
        for dimension in candidate_report["measurements"]["dimensions_mm"]:
            self.assertAlmostEqual(dimension, 10.0, places=9)

        with tempfile.TemporaryDirectory(prefix="cadworkbench-step-repeat-") as directory:
            repeated_path = Path(directory) / "repeated.step"
            repeated_path.write_bytes(repeated_step)
            repeated_result = self.readback(oracle_python, oracle, repeated_path)
        self.assertEqual(repeated_result.returncode, 0, repeated_result.stdout + repeated_result.stderr)
        repeated_report = json.loads(repeated_result.stdout)
        self.assertTrue(repeated_report["measurements"]["canonical_match"])
        for dimension in repeated_report["measurements"]["dimensions_mm"]:
            self.assertAlmostEqual(dimension, 10.0, places=9)
