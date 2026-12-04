import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import Future
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viewer


ROOT = Path(__file__).resolve().parents[2]


class MeasurementCacheTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.cache = viewer._hist._replay_cache
        environment = patch.dict(os.environ, {
            "CADWORKBENCH_CACHE_DIR": self.directory.name, "CADWORKBENCH_REPLAY_CACHE": "1",
        })
        environment.start()
        self.addCleanup(environment.stop)

    def session(self):
        return viewer.Session(document_backup_path=Path(self.directory.name) / "backup.json")

    def physical_bytes(self, session):
        payload = session.payload()
        return json.dumps({"physical": payload["physical"],
                           "bodies": {body["id"]: body["physical"] for body in payload["bodies"]}},
                          sort_keys=True, allow_nan=False).encode()

    def load_counting_measurements(self, document):
        misses = []
        original = viewer.Session._measure_body
        def measure(session, body):
            if id(body) not in session._measurement_cache:
                misses.append(body)
            return original(session, body)
        target = self.session()
        with patch.object(viewer.Session, "_measure_body", measure):
            target.load_document(document)
        return target, misses

    def box_document(self):
        source = self.session()
        source.apply("box", {"length": 3, "width": 4, "height": 5})
        return source.save_document()

    def test_four_body_cached_measurements_are_byte_identical_to_uncached(self):
        document = json.loads((ROOT / "scripts/phase1/fixtures/thread-open-ten-feature.cadworkbench.json").read_bytes())
        fresh = self.session()
        with patch.dict(os.environ, {"CADWORKBENCH_REPLAY_CACHE": "0"}):
            fresh.load_document(document)
        self.session().load_document(document)
        cached, misses = self.load_counting_measurements(document)
        self.assertEqual(len(cached.dag.bodies), 4)
        self.assertTrue(cached.dag._local_replay_cache_key)
        self.assertEqual(misses, [])
        self.assertEqual(self.physical_bytes(cached), self.physical_bytes(fresh))

    def test_invalid_measurement_entries_recompute_identically(self):
        document = self.box_document()
        warm = self.session()
        warm.load_document(document)
        expected = self.physical_bytes(warm)
        key = self.cache._measurement_key(warm.dag)
        path = Path(self.directory.name) / (key + ".measurements")
        original = path.read_bytes()
        entry = self.cache._read_entry(key, ".measurements")
        bid = next(iter(warm.dag.bodies))
        changes = [
            ("schema", lambda value: value["binding"].update(version=2)),
            ("engine", lambda value: value["binding"].update(engine="other-engine")),
            ("occt", lambda value: value["binding"].update(occt="other-occt")),
            ("precision", lambda value: value["binding"]["precision"].update(relative_accuracy=1.0)),
            ("geometry", lambda value: value["binding"]["bodies"][bid].update(sha256="0" * 64)),
            ("provenance", lambda value: value["binding"]["bodies"][bid].update(native_exact=False)),
            ("matrix", lambda value: value["measurements"][bid].update(inertia_mm5=[])),
        ]
        for name, change in changes:
            with self.subTest(name=name):
                value = copy.deepcopy(entry)
                change(value)
                self.cache._store_entry(value, key, ".measurements")
                target, misses = self.load_counting_measurements(document)
                self.assertEqual(len(misses), 1)
                self.assertEqual(self.physical_bytes(target), expected)
        for name, data in [("tampered", bytes([original[0] ^ 1]) + original[1:]),
                           ("corrupt", b"corrupt")]:
            with self.subTest(name=name):
                path.write_bytes(data)
                target, misses = self.load_counting_measurements(document)
                self.assertEqual(len(misses), 1)
                self.assertEqual(self.physical_bytes(target), expected)
        path.unlink()
        target, misses = self.load_counting_measurements(document)
        self.assertEqual(len(misses), 1)
        self.assertEqual(self.physical_bytes(target), expected)

    def test_embedded_unverified_open_never_reads_measurements(self):
        source = self.session()
        source.load_document(self.box_document())
        document = source.save_document(include_replay=True)
        future = Future()
        target = self.session()
        with patch.object(self.cache, "restore", return_value=False), \
             patch.object(self.cache, "restore_measurements", side_effect=AssertionError("embedded measurement read")), \
             patch.object(self.cache, "store_measurements", side_effect=AssertionError("unverified measurement write")), \
             patch.object(viewer._geometry_verification, "submit", return_value=future):
            payload = target.load_document(document)
            self.assertEqual(payload["geometry_verification"]["status"], "unverified")
            self.assertFalse(payload["physical"]["part"]["available"])
            self.assertEqual(target._measurement_cache, {})
        future.set_result({"ok": False, "error": "test rollback"})
        target.wait_for_geometry_verification()

    def test_edit_recomputes_measurements(self):
        document = self.box_document()
        self.session().load_document(document)
        target, misses = self.load_counting_measurements(document)
        self.assertEqual(misses, [])
        original = viewer.Session._measure_body
        edited_misses = []
        def measure(session, body):
            if id(body) not in session._measurement_cache:
                edited_misses.append(body)
            return original(session, body)
        with patch.object(viewer.Session, "_measure_body", measure):
            target.edit(target.dag.order[0], {"length": 7})
        self.assertTrue(edited_misses)
        fresh = self.session()
        with patch.dict(os.environ, {"CADWORKBENCH_REPLAY_CACHE": "0"}):
            fresh.load_document(target.save_document())
        self.assertEqual(self.physical_bytes(target), self.physical_bytes(fresh))

    def test_empty_and_unwritable_measurement_cache_remain_correct(self):
        empty = self.session()
        empty.load_document(empty.save_document())
        self.assertEqual(self.cache.restore_measurements(empty.dag), {})
        document = self.box_document()
        expected = self.session()
        expected.load_document(document)
        blocker = Path(self.directory.name) / "blocked"
        blocker.write_text("not a directory")
        with patch.dict(os.environ, {"CADWORKBENCH_CACHE_DIR": str(blocker)}):
            target, misses = self.load_counting_measurements(document)
        self.assertTrue(misses)
        self.assertEqual(self.physical_bytes(target), self.physical_bytes(expected))

    def test_eight_sample_assembly_mcp_mass_and_cog_are_byte_identical(self):
        directory = Path(os.environ.get("CAD_GATE_ARTIFACT_DIR", self.directory.name)) / "mcp-measurement-cache"
        directory.mkdir(parents=True, exist_ok=True)
        records = []
        for name, enabled in [("uncached", "0"), ("warm", "1"), ("cached", "1")]:
            output = directory / (name + ".json")
            result = subprocess.run([sys.executable, str(ROOT / "scripts/mcp/test_mass_samples.py"),
                                     "--capture", str(ROOT), str(output)], capture_output=True, text=True,
                                    env=dict(os.environ, CADWORKBENCH_REPLAY_CACHE=enabled))
            (directory / (name + ".log")).write_text(result.stdout + result.stderr)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            record = json.loads(output.read_text())
            record["source_commit"] = record["sha"]
            output.write_text(json.dumps(record, indent=2) + "\n")
            records.append(record)
        self.assertEqual(len(records[0]["texts"]), 8)
        self.assertEqual(records[0]["texts"], records[2]["texts"])
        print("MCP_MEASUREMENT_CACHE sample_count=8 byte_identical=8", flush=True)


if __name__ == "__main__":
    unittest.main()
