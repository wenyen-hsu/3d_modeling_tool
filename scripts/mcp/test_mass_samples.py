from __future__ import annotations

import asyncio
from http.server import ThreadingHTTPServer
import importlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


ROOT = Path(__file__).resolve().parents[2]
BASELINE = Path(__file__).with_name("fixtures") / "sample-assembly-mass-ab39ec0.json"


async def capture(repo: Path, output: Path):
    sys.path.insert(0, str(repo / "scripts/phase1"))
    viewer = importlib.import_module("viewer")

    cases = [(f"demo:{name}", name, None) for name in sorted(viewer._joints.DEMOS)]
    for name in subprocess.check_output(["git", "ls-files", "*.json"], cwd=repo, text=True).splitlines():
        try:
            value = json.loads((repo / name).read_text())
        except (ValueError, UnicodeError):
            continue
        if (isinstance(value, dict) and value.get("format") == "3d-modeling-tool-workbench"
                and isinstance(value.get("assembly"), dict)):
            cases.append((f"document:{name}", None, value))
    backend = ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
    worker = threading.Thread(target=backend.serve_forever, daemon=True)
    worker.start()
    samples, texts = {}, {}
    try:
        params = StdioServerParameters(command=sys.executable, args=[str(repo / "scripts/mcp/server.py"),
                                                                   "--port", str(backend.server_port)])
        async with stdio_client(params) as streams:
            async with ClientSession(*streams) as client:
                await client.initialize()
                for name, demo, document in cases:
                    viewer.SESSION = viewer.Session(document_backup_path=output.parent / "mcp-sample-backup.json")
                    if demo is not None:
                        viewer.SESSION.assembly_action(demo)
                    else:
                        viewer.SESSION.load_document(document)
                    result = await client.call_tool("get_mass_properties", {})
                    if result.isError or len(result.content) != 1:
                        raise RuntimeError(f"MCP mass unavailable for {name}: {result}")
                    text = result.content[0].text
                    samples[name], texts[name] = json.loads(text), text
                    print(f"MCP_SAMPLE_CAPTURE {name}", flush=True)
    finally:
        backend.shutdown()
        backend.server_close()
        worker.join()
    record = {"sha": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip(),
              "samples": samples, "texts": texts}
    output.write_text(json.dumps(record, indent=2, allow_nan=False))


class SampleAssemblyMassTests(unittest.TestCase):
    def test_all_sample_assembly_mcp_mass_and_cog_match_baseline(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(os.environ.get("CAD_GATE_ARTIFACT_DIR", temporary)) / "mcp-sample-mass"
            directory.mkdir(parents=True, exist_ok=True)
            output = directory / "after.json"
            result = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--capture", str(ROOT), str(output)],
                                    capture_output=True, text=True)
            (directory / "capture.log").write_text(result.stdout + result.stderr)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            baseline, actual = json.loads(BASELINE.read_text()), json.loads(output.read_text())
            shutil.copyfile(BASELINE, directory / "before-ab39ec0.json")
            self.assertEqual(set(actual["samples"]), set(baseline["samples"]))
            deltas, outside_tolerance = [], []
            def compare(value, expected, path):
                if isinstance(expected, bool) or expected is None or isinstance(expected, str):
                    self.assertEqual(value, expected, path)
                elif isinstance(expected, (int, float)):
                    self.assertTrue(math.isfinite(value), path)
                    delta = abs(value - expected)
                    if delta:
                        deltas.append({"path": path, "before": expected, "after": value, "absolute_delta": delta})
                    if delta > 1e-6 * max(1, abs(expected)):
                        outside_tolerance.append(path)
                elif isinstance(expected, dict):
                    self.assertEqual(set(value), set(expected), path)
                    for key in expected:
                        compare(value[key], expected[key], f"{path}.{key}")
                else:
                    self.assertEqual(len(value), len(expected), path)
                    for i, item in enumerate(expected):
                        compare(value[i], item, f"{path}[{i}]")
            compare(actual["samples"], baseline["samples"], "samples")
            identical = sum(actual["texts"][name] == baseline["texts"][name] for name in baseline["texts"])
            comparison = {"baseline_sha": baseline["sha"], "tested_sha": actual["sha"],
                          "sample_count": len(actual["samples"]), "byte_identical": identical,
                          "tolerance_identical": len(actual["samples"]) if not outside_tolerance else None,
                          "max_mass_delta_kg": max((row["absolute_delta"] for row in deltas if "mass_kg" in row["path"]), default=0.),
                          "max_cog_delta_mm": max((row["absolute_delta"] for row in deltas if ".centroid_" in row["path"]), default=0.),
                          "numeric_differences": deltas, "outside_tolerance": outside_tolerance,
                          "passed": not outside_tolerance}
            (directory / "comparison.json").write_text(json.dumps(comparison, indent=2))
            print("MCP_SAMPLE_MASS " + json.dumps(comparison), flush=True)
            self.assertEqual(outside_tolerance, [])


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--capture":
        asyncio.run(capture(Path(sys.argv[2]), Path(sys.argv[3])))
    else:
        unittest.main()
