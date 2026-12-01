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

"$PYTHON" - "$ROOT" "$PORT" "$SERVER_LOG" <<'PY'
import json
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

root, port, log_path = sys.argv[1:]
base = f"http://127.0.0.1:{port}"
fixture = Path(root) / "scripts/phase1/fixtures/mesh-open-ascii.stl"


def request(path, body=None, method=None, content_type="application/json"):
    headers = {"Content-Type": content_type} if content_type else {}
    req = Request(base + path, data=body, headers=headers, method=method)
    try:
        with urlopen(req, timeout=15) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


for attempt in range(100):
    try:
        status, _ = request("/")
        if status == 200:
            break
    except URLError:
        if attempt == 99:
            raise RuntimeError(f"viewer failed to start:\n{Path(log_path).read_text(encoding='utf-8')}")
        time.sleep(0.05)

query = urlencode({"filename": fixture.name, "units": "mm", "scale": "1"})
status, imported_raw = request(
    f"/api/mesh/import?{query}", fixture.read_bytes(), "POST", "application/octet-stream"
)
imported = json.loads(imported_raw)
assert status == 200 and len(imported["mesh_bodies"]) == 1
mesh_id = imported["imported_mesh_id"]
assert imported["history"][-1]["op"] == "mesh_insert"
assert imported["selection"] == {"kind": "mesh_body", "id": mesh_id}
assert imported["mesh_bodies"][mesh_id]["topology_warnings"][0]["code"] == "open_surface"
assert all(imported["scene_bbox"]["min"][axis] <= imported["mesh_bodies"][mesh_id]["bbox"]["min"][axis] for axis in range(3))
assert all(imported["scene_bbox"]["max"][axis] >= imported["mesh_bodies"][mesh_id]["bbox"]["max"][axis] for axis in range(3))
print("PASS POST /api/mesh/import inserts a separate open mesh body")

status, saved_raw = request("/api/document/save", b"", "POST")
saved = json.loads(saved_raw)
assert status == 200 and saved["version"] == 3 and saved["integrity"]["digest"]
before_doc = json.loads(request("/api/document")[1])
before_session = json.loads(request("/api/session")[1])
backup_before = json.loads(request("/api/document/backup")[1])

bad_query = urlencode({"filename": "bad.obj", "units": "mm", "scale": "1"})
status, error_raw = request(
    f"/api/mesh/import?{bad_query}", b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 4\n",
    "POST", "application/octet-stream",
)
error = json.loads(error_raw)
assert status == 400 and error["code"] == "invalid_mesh"
obj_fixture = fixture.parent / "legal-import" / "obj-open.obj"
bad_units = urlencode({"filename": obj_fixture.name, "units": "file", "scale": "1"})
status, error_raw = request(f"/api/mesh/import?{bad_units}", obj_fixture.read_bytes(), "POST", "application/octet-stream")
error = json.loads(error_raw)
assert status == 400 and error["code"] == "invalid_mesh"
assert error["error"] == "select mm, cm, m, in, ft, or file units for a 3MF"
after_doc = json.loads(request("/api/document")[1])
after_session = json.loads(request("/api/session")[1])
assert before_doc == after_doc
for key in ("history", "mesh_bodies", "bodies", "selection", "undo_redo", "scene_bbox", "document", "assembly", "physical"):
    assert before_session[key] == after_session[key], key
backup_metadata = json.loads(request("/api/document/backup")[1])
assert backup_metadata == backup_before and backup_metadata["available"]
print("PASS invalid HTTP mesh import preserves document, model state, and saved bytes")

status, undone_raw = request("/api/session/undo", b"{}", "POST")
undone = json.loads(undone_raw)
assert status == 200 and not undone["mesh_bodies"]
status, redone_raw = request("/api/session/redo", b"{}", "POST")
redone = json.loads(redone_raw)
assert status == 200 and redone["mesh_bodies"][mesh_id]["source_name"] == fixture.name
print("PASS HTTP undo/redo restores embedded mesh geometry")
PY
