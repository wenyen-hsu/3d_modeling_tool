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
from http.client import HTTPConnection
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

root, port, log_path = sys.argv[1:]
base = f"http://127.0.0.1:{port}"
fixture = Path(root) / "scripts" / "phase1" / "fixtures" / "da002-box-100-v1.cadworkbench.json"


def request(path: str, body: bytes | None = None, method: str | None = None, content_type: str | None = None):
    headers = {"Content-Type": content_type} if content_type else {}
    req = Request(base + path, data=body, headers=headers, method=method)
    try:
        with urlopen(req, timeout=15) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


for attempt in range(100):
    try:
        status, page = request("/")
        if status == 200:
            break
    except URLError:
        if attempt == 99:
            raise RuntimeError(f"viewer failed to start:\n{Path(log_path).read_text(encoding='utf-8')}")
        time.sleep(0.05)
if b'id="recover-document"' not in page or b"/api/document/import" not in page:
    raise AssertionError("document recovery UI wiring is missing")
print("PASS GET / serves explicit document recovery UI")

status, empty_metadata = request("/api/document/backup")
metadata = json.loads(empty_metadata)
assert status == 200 and metadata == {
    "available": False, "name": None, "feature_count": 0,
    "checksum": None, "code": "backup_missing",
}
print("PASS GET /api/document/backup reports no implicit backup")

status, initial_raw = request("/api/document")
initial = json.loads(initial_raw)
assert status == 200 and initial["version"] == 3
assert initial["integrity"]["algorithm"] == "sha256"
assert not json.loads(request("/api/document/backup")[1])["available"]
print("PASS GET /api/document serializes v3 without writing a backup")

status, imported_raw = request(
    "/api/document/import", fixture.read_bytes(), "POST", "application/json"
)
imported = json.loads(imported_raw)
assert status == 200 and imported["document_status"]["state"] == "migrated"
assert imported["document_status"]["feature_count"] == 100
assert len(imported["history"]) == 100
assert abs(imported["volume"] - 24.0) < 1e-6
print("PASS POST /api/document/import migrates the 100-feature v1 fixture")

status, metadata_raw = request("/api/document/backup")
assert status == 200 and not json.loads(metadata_raw)["available"]
print("PASS importing a document does not overwrite the saved backup")

status, saved_raw = request("/api/document/save", b"", "POST", "application/json")
saved = json.loads(saved_raw)
assert status == 200 and saved["version"] == 3 and saved["integrity"]["digest"]
saved_metadata = json.loads(request("/api/document/backup")[1])
assert saved_metadata["available"] and saved_metadata["feature_count"] == 100
assert saved_metadata["checksum"] == saved["integrity"]["digest"]
print("PASS POST /api/document/save creates an explicit validated backup")

status, edited_raw = request(
    "/api/session/apply",
    json.dumps({"op": "translate", "args": {"offset": [1.0, 0.0, 0.0]}}).encode(),
    "POST",
    "application/json",
)
edited = json.loads(edited_raw)
assert status == 200 and len(edited["history"]) == 101
active_before_truncated_import = json.loads(request("/api/document")[1])
print("PASS modeling edit diverges from the last saved backup")

status, error_raw = request(
    "/api/document/import", fixture.read_bytes()[:-10], "POST", "application/json"
)
error = json.loads(error_raw)
assert status == 400 and error["code"] == "invalid_json"
active = json.loads(request("/api/session")[1])
assert len(active["history"]) == 101
assert json.loads(request("/api/document")[1]) == active_before_truncated_import
assert json.loads(request("/api/document/backup")[1]) == saved_metadata
print("PASS truncated raw import rejects without changing model or backup")

status, recovered_raw = request("/api/document/recover", b"", "POST", "application/json")
recovered = json.loads(recovered_raw)
assert status == 200 and recovered["document_status"]["state"] == "recovered"
assert len(recovered["history"]) == 100 and abs(recovered["volume"] - 24.0) < 1e-6
assert json.loads(request("/api/document/backup")[1]) == saved_metadata
print("PASS POST /api/document/recover restores the saved backup without replacing it")

status, reopened_raw = request("/api/document")
reopened = json.loads(reopened_raw)
status, opened_raw = request(
    "/api/document/open",
    json.dumps({"document": reopened}).encode(),
    "POST",
    "application/json",
)
opened = json.loads(opened_raw)
assert status == 200 and opened["document_status"]["state"] == "verified"
assert len(opened["history"]) == 100
print("PASS POST /api/document/open preserves the compatibility route")

for raw, expected in (
    (b'{"version":2,"version":2}', "duplicate_key"),
    (b'{"value":NaN}', "invalid_json"),
):
    active_before_invalid_import = json.loads(request("/api/document")[1])
    status, invalid_raw = request("/api/document/import", raw, "POST", "application/json")
    assert status == 400 and json.loads(invalid_raw)["code"] == expected
    assert json.loads(request("/api/document")[1]) == active_before_invalid_import
    assert len(json.loads(request("/api/session")[1])["history"]) == 100
    assert json.loads(request("/api/document/backup")[1]) == saved_metadata
print("PASS raw import rejects duplicate keys and non-standard numbers")

active_before_oversize = json.loads(request("/api/document")[1])
connection = HTTPConnection("127.0.0.1", int(port), timeout=15)
connection.putrequest("POST", "/api/document/import")
connection.putheader("Content-Length", str(16 * 1024 * 1024 + 1))
connection.putheader("Content-Type", "application/json")
connection.endheaders()
response = connection.getresponse()
status, too_large_raw = response.status, response.read()
connection.close()
assert status == 413 and json.loads(too_large_raw)["code"] == "document_too_large"
assert len(json.loads(request("/api/session")[1])["history"]) == 100
assert json.loads(request("/api/document")[1]) == active_before_oversize
assert json.loads(request("/api/document/backup")[1]) == saved_metadata
print("PASS raw import enforces the 16 MiB limit without replacing the active model")
PY
