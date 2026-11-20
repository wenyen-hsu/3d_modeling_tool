from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PACKAGING_DIR = Path(__file__).resolve().parents[1]
if str(PACKAGING_DIR) not in sys.path:
    sys.path.insert(0, str(PACKAGING_DIR))

import backend
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def parse_tool_arguments(raw: str) -> dict:
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("tool arguments must be valid JSON") from exc
    if not isinstance(value, dict):
        raise ValueError("tool arguments must be a JSON object")
    return value


def select_read_only_tool(tools: list, name: str):
    tool = next((item for item in tools if item.name == name), None)
    if tool is None:
        available = ", ".join(item.name for item in tools) or "none"
        raise ValueError(f"read-only tool {name!r} was not listed; available tools: {available}")
    annotations = tool.annotations
    if getattr(annotations, "readOnlyHint", False) is not True:
        raise ValueError(f"tool {name!r} does not advertise readOnlyHint=true")
    return tool


def wait_for_app_ready(timeout: float = 30.0) -> int:
    connection_file = backend._connection_file()
    deadline = time.monotonic() + timeout
    last_error = "the app HTTP listener has not responded"
    while time.monotonic() < deadline:
        try:
            port = backend._read_connection_port(connection_file)
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1) as response:
                if response.status == 200:
                    print(f"PASS app backend ready on 127.0.0.1:{port}", file=sys.stderr)
                    return port
                last_error = f"app HTTP listener returned status {response.status}"
        except (OSError, RuntimeError, urllib.error.URLError) as exc:
            last_error = str(exc)
        time.sleep(0.25)
    raise RuntimeError(f"app backend did not become ready within {timeout:g}s: {last_error}")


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


async def smoke_mcp(executable: Path, tool_name: str, arguments: dict) -> None:
    wait_for_app_ready()
    server = StdioServerParameters(command=str(executable), args=["--mcp"])
    async with stdio_client(server, errlog=sys.stderr) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await asyncio.wait_for(session.initialize(), timeout=30)
            print("PASS MCP initialize", file=sys.stderr)
            tools = await list_all_tools(session)
            print(f"PASS tools/list: {len(tools)} tools", file=sys.stderr)
            select_read_only_tool(tools, tool_name)
            result = await asyncio.wait_for(
                session.call_tool(tool_name, arguments=arguments), timeout=30
            )
            if result.isError:
                raise RuntimeError(f"read-only query tool {tool_name!r} returned an MCP error")
            print(f"PASS read-only tools/call: {tool_name}", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("backend", type=Path)
    parser.add_argument("read_only_tool")
    parser.add_argument("arguments_json", nargs="?", default="{}")
    args = parser.parse_args()
    executable = args.backend.expanduser().resolve()
    if not executable.is_file() or not executable.stat().st_mode & 0o111:
        print(f"MCP backend executable is missing or not executable: {executable}", file=sys.stderr)
        return 2
    try:
        arguments = parse_tool_arguments(args.arguments_json)
        asyncio.run(smoke_mcp(executable, args.read_only_tool, arguments))
    except Exception as exc:
        print(f"FAIL MCP protocol smoke: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
