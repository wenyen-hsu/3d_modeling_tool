from __future__ import annotations

import asyncio
import http.client
import json
import math
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def request(port: int, method: str, path: str, payload: dict | None = None) -> tuple[int, bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {} if body is None else {"Content-Type": "application/json"}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.read(8 * 1024 * 1024)
    finally:
        connection.close()


def request_json(port: int, method: str, path: str, payload: dict | None = None) -> dict:
    status, body = request(port, method, path, payload)
    if status != 200:
        raise RuntimeError(f"{method} {path} returned HTTP {status}")
    value = json.loads(body.decode("utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError(f"{method} {path} returned a non-object JSON value")
    return value


def wait_for_ready(process: subprocess.Popen, ready_file: Path) -> tuple[str, int]:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if ready_file.is_file():
            value = json.loads(ready_file.read_text(encoding="utf-8"))
            host, port = value.get("host"), value.get("port")
            if host != "127.0.0.1" or type(port) is not int or not 1 <= port <= 65535:
                raise RuntimeError(f"invalid backend readiness data: {value!r}")
            status, _ = request(port, "GET", "/")
            if status == 200:
                return host, port
        if process.poll() is not None:
            output, errors = process.communicate(timeout=5)
            raise RuntimeError(
                f"backend exited before readiness with code {process.returncode}: {output}{errors}"
            )
        time.sleep(0.1)
    raise RuntimeError("backend readiness file or HTTP listener did not become ready within 60 seconds")


def create_benign_assembly(port: int) -> None:
    request_json(port, "POST", "/api/session/reset", {})
    for op, args in (
        ("box", {"origin": [0, 0, 0], "length": 10, "width": 10, "height": 10}),
        ("translate", {"offset": [1, 0, 0]}),
    ):
        request_json(port, "POST", "/api/session/apply", {"op": op, "args": args})
    request_json(
        port,
        "POST",
        "/api/assembly",
        {"action": "capture_component", "id": "base", "name": "Base"},
    )
    for op, args in (
        ("box", {"origin": [12, 0, 0], "length": 4, "width": 4, "height": 4}),
        ("translate", {"offset": [1, 0, 0]}),
    ):
        request_json(port, "POST", "/api/session/apply", {"op": op, "args": args})
    request_json(
        port,
        "POST",
        "/api/assembly",
        {
            "action": "capture_component",
            "id": "arm",
            "name": "Arm",
            "parent": "base",
            "kind": "revolute",
            "joint_id": "hinge",
        },
    )
    request_json(
        port,
        "POST",
        "/api/assembly",
        {"action": "drive", "joint": "hinge", "start": 0, "end": 90, "steps": 2},
    )


def read_result(result, name: str) -> dict:
    if result.isError:
        detail = result.content[0].text if result.content else "no tool detail"
        raise RuntimeError(f"{name} returned an MCP error: {detail}")
    if len(result.content) != 1 or not isinstance(result.content[0].text, str):
        raise RuntimeError(f"{name} returned an unexpected MCP result shape")
    value = json.loads(result.content[0].text)
    if not isinstance(value, dict):
        raise RuntimeError(f"{name} returned a non-object JSON value")
    return value


async def list_all_tools(session: ClientSession) -> list:
    tools = []
    cursor = None
    while True:
        page = await asyncio.wait_for(session.list_tools(cursor), timeout=30)
        tools.extend(page.tools)
        if not page.nextCursor:
            return tools
        if page.nextCursor == cursor:
            raise RuntimeError("tools/list returned a repeated pagination cursor")
        cursor = page.nextCursor


def assert_close(actual: float, expected: float, label: str) -> None:
    if not isinstance(actual, (int, float)) or isinstance(actual, bool) or not math.isclose(
        float(actual), expected, rel_tol=1e-7, abs_tol=1e-10
    ):
        raise RuntimeError(f"{label} mismatch: expected {expected!r}, got {actual!r}")


def verify_results(summary: dict, physical: dict, assembly_result: dict, snapshot: dict) -> None:
    expected_names = ["Base", "Arm"]
    components = summary.get("document", {}).get("components")
    if [component.get("name") for component in components or []] != expected_names:
        raise RuntimeError(f"SDK model summary has unexpected component names: {components!r}")
    if components != snapshot["document"]["components"]:
        raise RuntimeError("SDK model summary differs from the live document snapshot")

    measured = physical.get("assembly") or {}
    if not measured.get("available"):
        raise RuntimeError(f"SDK assembly mass properties are unavailable: {measured.get('reason')}")
    records = {component.get("id"): component for component in measured.get("components", [])}
    expected = {"base": (1000.0, 0.00785), "arm": (64.0, 0.0005024)}
    if set(records) != set(expected):
        raise RuntimeError(f"SDK mass result has unexpected components: {sorted(records)}")
    for component_id, (volume, mass) in expected.items():
        record = records[component_id]
        if record.get("name") != component_id.title():
            raise RuntimeError(f"SDK mass result has unexpected name for {component_id}: {record!r}")
        assert_close(record.get("volume_mm3"), volume, f"{component_id} volume")
        assert_close(record.get("mass_kg"), mass, f"{component_id} mass")
        centroid = record.get("centroid_world_mm")
        if not isinstance(centroid, list) or len(centroid) != 3 or not all(
            isinstance(value, (int, float)) and math.isfinite(value) for value in centroid
        ):
            raise RuntimeError(f"SDK mass result has invalid {component_id} center of mass: {centroid!r}")

    total_mass = sum(record["mass_kg"] for record in records.values())
    assert_close(measured.get("mass_kg"), total_mass, "assembly mass")
    centroid = measured.get("centroid_mm")
    weighted_centroid = [
        sum(record["centroid_world_mm"][axis] * record["mass_kg"] for record in records.values())
        / total_mass
        for axis in range(3)
    ]
    if not isinstance(centroid, list) or len(centroid) != 3:
        raise RuntimeError(f"SDK assembly center of mass is missing: {centroid!r}")
    for axis, value in enumerate(weighted_centroid):
        assert_close(centroid[axis], value, f"assembly center of mass axis {axis}")
    if physical != snapshot["physical"]:
        raise RuntimeError("SDK mass result differs from the live physical snapshot")

    assembly = assembly_result.get("assembly")
    if not isinstance(assembly, dict) or assembly != snapshot.get("assembly"):
        raise RuntimeError("SDK assembly result differs from the live assembly snapshot")
    if {part.get("id") for part in assembly.get("parts", [])} != {"base", "arm"}:
        raise RuntimeError("SDK assembly result has unexpected parts")
    joints = assembly.get("joints", [])
    if len(joints) != 1 or joints[0].get("id") != "hinge" or joints[0].get("kind") != "revolute":
        raise RuntimeError(f"SDK assembly result has unexpected joints: {joints!r}")
    configuration = joints[0].get("configuration")
    if not isinstance(configuration, list) or len(configuration) != 1:
        raise RuntimeError(f"SDK hinge configuration is invalid: {configuration!r}")
    assert_close(configuration[0], math.pi / 2, "hinge configuration in radians")


async def query_assembly(executable: Path, snapshot: dict, environment: dict[str, str]) -> None:
    server = StdioServerParameters(command=str(executable), args=["--mcp"], env=environment)
    async with stdio_client(server, errlog=sys.stderr) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await asyncio.wait_for(session.initialize(), timeout=30)
            print("PASS frozen MCP initialize (stdout parsed as protocol)")
            tools = await list_all_tools(session)
            listed = {tool.name: tool for tool in tools}
            required = {"get_model_summary", "get_mass_properties", "get_assembly_state"}
            if not required.issubset(listed):
                raise RuntimeError(f"tools/list omitted required queries: {sorted(required - listed.keys())}")
            for name in required:
                if getattr(listed[name].annotations, "readOnlyHint", False) is not True:
                    raise RuntimeError(f"{name} does not advertise readOnlyHint=true")
            print(f"PASS frozen tools/list: {len(tools)} read-only tools")
            summary = read_result(
                await asyncio.wait_for(session.call_tool("get_model_summary", {}), timeout=30),
                "get_model_summary",
            )
            physical_result = read_result(
                await asyncio.wait_for(session.call_tool("get_mass_properties", {}), timeout=30),
                "get_mass_properties",
            )
            assembly_result = read_result(
                await asyncio.wait_for(session.call_tool("get_assembly_state", {}), timeout=30),
                "get_assembly_state",
            )
            verify_results(summary, physical_result["physical"], assembly_result, snapshot)
            print("PASS frozen SDK queries: Base/Arm names, exact mass, weighted COM, 90-degree hinge")


def main() -> int:
    if len(sys.argv) != 2:
        print(f"Usage: {sys.argv[0]} /path/to/ModelingBackend", file=sys.stderr)
        return 2
    executable = Path(sys.argv[1]).expanduser().resolve()
    if not executable.is_file() or not executable.stat().st_mode & 0o111:
        print(f"MCP backend executable is missing or not executable: {executable}", file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory(prefix="modeling-mcp-smoke-") as temporary:
        root = Path(temporary)
        home = root / "home"
        work = root / "work"
        home.mkdir()
        work.mkdir()
        ready_file = work / "ready.json"
        connection_file = home / "Library" / "Application Support" / "3D Modeling Tool" / "connection.json"
        environment = {"HOME": str(home), "PATH": "/usr/bin:/bin", "TMPDIR": "/tmp"}
        process = subprocess.Popen(
            [str(executable), "--ready-file", str(ready_file)],
            cwd=work,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            host, port = wait_for_ready(process, ready_file)
            print(f"PASS headless backend ready on {host}:{port}")
            create_benign_assembly(port)
            snapshot = request_json(port, "GET", "/api/mcp/snapshot")
            asyncio.run(query_assembly(executable, snapshot, environment))
            if request_json(port, "GET", "/api/mcp/snapshot") != snapshot:
                raise RuntimeError("read-only MCP queries changed the live assembly")
            print("PASS MCP queries leave the live assembly unchanged")
            process.send_signal(signal.SIGTERM)
            status = process.wait(timeout=20)
            output, errors = process.communicate(timeout=5)
            if status != 0:
                raise RuntimeError(f"backend exited with status {status}: {output}{errors}")
            if ready_file.exists() or connection_file.exists():
                raise RuntimeError("backend did not clean its readiness/connection state")
            print("PASS headless backend shutdown clears connection state")
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGTERM)
                try:
                    process.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            if process.stdout is not None and process.poll() is not None:
                process.communicate(timeout=5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
