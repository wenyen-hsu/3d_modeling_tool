#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PYTHON="${PYTHON:-python3}"
PORT="${PORT:-$("$PYTHON" -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()')}"
TEST_HOME="$(mktemp -d)"
SERVER_LOG="$TEST_HOME/server.log"

XDG_CONFIG_HOME="$TEST_HOME/config" "$PYTHON" "$ROOT/scripts/phase1/viewer.py" \
  --host 127.0.0.1 --port "$PORT" --no-open >"$SERVER_LOG" 2>&1 &
SERVER_PID=$!
cleanup() {
  kill "$SERVER_PID" 2>/dev/null || true
  wait "$SERVER_PID" 2>/dev/null || true
  rm -rf "$TEST_HOME"
}
trap cleanup EXIT

"$PYTHON" - "$PORT" "$SERVER_LOG" <<'PY'
import json
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

port, log_path = sys.argv[1:]
base = f"http://127.0.0.1:{port}"


def request(path, value=None):
    body = None if value is None else json.dumps(value).encode("utf-8")
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = Request(base + path, data=body, headers=headers)
    try:
        with urlopen(req, timeout=15) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw.startswith(b"{") else raw
    except HTTPError as error:
        raw = error.read()
        return error.code, json.loads(raw) if raw.startswith(b"{") else raw


for attempt in range(100):
    try:
        status, page = request("/")
        if status == 200:
            break
    except URLError:
        if attempt == 99:
            from pathlib import Path
            raise RuntimeError(f"viewer failed to start:\n{Path(log_path).read_text(encoding='utf-8')}")
        time.sleep(0.05)
assert b'id="body-panel"' in page and b'id="combine-apply"' in page
assert b'data-op="boolean"' not in page
print("PASS GET / exposes body and real Combine controls")

status, target = request("/api/session/apply", {
    "op": "box",
    "args": {"origin": [0, 0, 0], "length": 10, "width": 10, "height": 10},
})
assert status == 200 and len(target["bodies"]) == 1
target_id = target["active_body_id"]

status, tool = request("/api/session/apply", {
    "op": "box",
    "args": {"origin": [5, 0, 0], "length": 10, "width": 10, "height": 10, "new_body": True},
})
assert status == 200 and len(tool["bodies"]) == 2
tool_id = tool["active_body_id"]

status, selected = request("/api/session/active-body", {"body_id": target_id})
assert status == 200 and selected["active_body_id"] == target_id
assert selected["history"] == tool["history"]
print("PASS POST /api/session/active-body selects without adding history")

status, invalid = request("/api/session/apply", {
    "op": "combine",
    "args": {
        "operation": "union",
        "target_body_id": target_id,
        "tool_body_ids": [tool_id],
        "keep_tools": "false",
    },
})
assert status == 400 and invalid["ok"] is False

status, stale = request("/api/session/apply", {
    "op": "combine",
    "args": {
        "operation": "union",
        "target_body_id": "missing",
        "tool_body_ids": [tool_id],
        "keep_tools": False,
    },
})
assert status == 400 and stale["ok"] is False
print("PASS POST /api/session/apply rejects invalid types and stale body ids")

status, combined = request("/api/session/apply", {
    "op": "combine",
    "args": {
        "operation": "union",
        "target_body_id": target_id,
        "tool_body_ids": [tool_id],
        "keep_tools": False,
    },
})
assert status == 200 and combined["active_body_id"] == target_id
assert abs(combined["volume"] - 1500.0) < 1e-6
assert [body["id"] for body in combined["bodies"]] == [target_id]
assert combined["history"][-1]["params"] == {
    "operation": "union",
    "target_body_id": target_id,
    "tool_body_ids": [tool_id],
    "keep_tools": False,
}
print("PASS POST /api/session/apply records a target-preserving Combine")

status, retained_tool = request("/api/session/apply", {
    "op": "box",
    "args": {"origin": [30, 0, 0], "length": 2, "width": 2, "height": 2, "new_body": True},
})
assert status == 200 and len(retained_tool["bodies"]) == 2
retained_tool_id = retained_tool["active_body_id"]

status, kept = request("/api/session/apply", {
    "op": "combine",
    "args": {
        "operation": "difference",
        "target_body_id": target_id,
        "tool_body_ids": [retained_tool_id],
        "keep_tools": True,
    },
})
assert status == 200 and len(kept["bodies"]) == 2
status, selected_tool = request("/api/session/active-body", {"body_id": retained_tool_id})
assert status == 200 and selected_tool["active_body_id"] == retained_tool_id
status, saved_document = request("/api/document/save", {})
assert status == 200 and saved_document["active_body_id"] == retained_tool_id

status, switched_target = request("/api/session/active-body", {"body_id": target_id})
assert status == 200 and switched_target["active_body_id"] == target_id
status, reopened = request("/api/document/import", saved_document)
assert status == 200 and reopened["active_body_id"] == retained_tool_id
assert {body["id"] for body in reopened["bodies"]} == {target_id, retained_tool_id}
print("PASS save/open restores explicitly selected retained tool body")
PY
