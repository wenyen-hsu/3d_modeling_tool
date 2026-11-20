#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PYTHON="${PYTHON:-python3}"
PORT="${PORT:-$($PYTHON -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()')}"
SERVER_LOG="$(mktemp)"

"$PYTHON" "$ROOT/scripts/phase1/viewer.py" --host 127.0.0.1 --port "$PORT" --no-open >"$SERVER_LOG" 2>&1 &
SERVER_PID=$!
cleanup() {
  kill "$SERVER_PID" 2>/dev/null || true
  wait "$SERVER_PID" 2>/dev/null || true
  rm -f "$SERVER_LOG"
}
trap cleanup EXIT

"$PYTHON" - "$PORT" "$SERVER_LOG" <<'PY'
import json
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

port, log_path = sys.argv[1:]
base = f"http://127.0.0.1:{port}"


def get(path: str) -> bytes:
    with urlopen(base + path, timeout=2) as response:
        return response.read()


for attempt in range(100):
    try:
        page = get("/")
        break
    except URLError:
        if attempt == 99:
            raise RuntimeError(f"viewer failed to start:\n{Path(log_path).read_text(encoding='utf-8')}")
        time.sleep(0.05)

if b'<script src="/static/history-shortcuts.js"></script>' not in page:
    raise AssertionError("root page does not load the history shortcut helper")
print("PASS GET / references the undo/redo helper")

helper = get("/static/history-shortcuts.js")
if b"WorkbenchHistory" not in helper:
    raise AssertionError("static history helper route returned unexpected content")
print("PASS GET /static/history-shortcuts.js")


def post(path: str, body: dict) -> dict:
    request = Request(
        base + path,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=5) as response:
        return json.loads(response.read())


def assert_state(payload: dict, node_count: int, can_undo: bool, can_redo: bool) -> None:
    assert len(payload["history"]) == node_count, payload["history"]
    assert payload["undo_redo"] == {"can_undo": can_undo, "can_redo": can_redo}


applied = post("/api/session/apply", {"op": "translate", "args": {"offset": [1, 0, 0]}})
assert_state(applied, 2, True, False)
print("PASS POST /api/session/apply")

undone = post("/api/session/undo", {})
assert_state(undone, 1, False, True)
print("PASS POST /api/session/undo")

redone = post("/api/session/redo", {})
assert_state(redone, 2, True, False)
print("PASS POST /api/session/redo")
PY
