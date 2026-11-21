#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PYTHON="${PYTHON:-python3}"
PORT="${PORT:-$("$PYTHON" -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()')}"
TEST_HOME="$(mktemp -d)"
SERVER_LOG="$TEST_HOME/server.log"

HOME="$TEST_HOME" XDG_CONFIG_HOME="$TEST_HOME/config" "$PYTHON" "$ROOT/scripts/phase1/viewer.py" \
  --host 127.0.0.1 --port "$PORT" --no-open >"$SERVER_LOG" 2>&1 &
SERVER_PID=$!
cleanup() {
  kill "$SERVER_PID" 2>/dev/null || true
  wait "$SERVER_PID" 2>/dev/null || true
  rm -rf "$TEST_HOME"
}
trap cleanup EXIT

"$PYTHON" - "$PORT" "$TEST_HOME" <<'PY'
import copy
import hashlib
import json
import math
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

port, home = sys.argv[1:]
base = f"http://127.0.0.1:{port}"
backup = Path(home) / "config" / "3D Modeling Tool" / "last-saved-document.cadworkbench.json"


def request(path, value=None):
    body = None if value is None else json.dumps(value).encode()
    req = Request(base + path, data=body, headers={"Content-Type": "application/json"} if body is not None else {})
    try:
        with urlopen(req, timeout=120) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


def post(path, value):
    status, raw = request(path, value)
    payload = json.loads(raw)
    assert status == 200 and payload.get("ok", True), (status, payload)
    return payload


def apply(op, **args):
    return post("/api/session/apply", {"op": op, "args": args})


def pattern(payload):
    return payload["sheet_metal"]["flat_patterns"][0]


def rejected(op, **args):
    before = request("/api/document")[1]
    checksum = hashlib.sha256(backup.read_bytes()).hexdigest()
    status, raw = request("/api/session/apply", {"op": op, "args": args})
    assert status == 400 and json.loads(raw)["ok"] is False, (status, raw)
    assert request("/api/document")[1] == before
    assert hashlib.sha256(backup.read_bytes()).hexdigest() == checksum


for attempt in range(200):
    try:
        if request("/api/session")[0] == 200:
            break
    except URLError:
        if attempt == 199:
            raise RuntimeError((Path(home) / "server.log").read_text())
        time.sleep(0.05)
else:
    raise AssertionError("viewer did not start")

ops = json.loads(request("/api/ops")[1])
assert "sm_rule" in ops["sheet_metal"] and "sm_flat_pattern" in ops["sheet_metal"]
rule = {
    "name": "Fixture", "description": "HTTP fixture", "units": "mm", "material": "Steel",
    "thickness": 1.5, "bend_radius": 2, "k_factor": 0.42, "min_gap": 0.5,
    "unfold": {"method": "k_factor"},
    "bend_relief": {"shape": "straight", "width": 2, "depth": 3, "remnant": 0},
    "corner_relief_2": {"shape": "round", "size": 2},
}
apply("sm_rule", rule=rule)
created = apply("sm_contour_flange", rule="Fixture", path=[[0, 0], [20, 0], [20, 30]], width=100)
body = created["active_body_id"]
sheet = created["sheet_metal"]["sheets"][0]
assert abs(sheet["bends"][0]["BA"] - 1.315 * math.pi) < 1e-9
assert sheet["thickness"] == 1.5 and sheet["measurements"]["solid_count"] == 1
assert len(created["bodies"]) == 2
print("PASS HTTP registers rules and creates a native sheet body through session/apply")

created = apply("sm_flat_pattern", body_id=body)
flat = pattern(created)["id"]
old_mesh = copy.deepcopy(pattern(created)["mesh"])
assert abs(pattern(created)["length"] - 54.131194) < 1e-6
assert pattern(created)["width"] > 99.999999 and not pattern(created)["stale"]
assert old_mesh["positions"]
document = json.loads(request("/api/document")[1])
node = next(node for node in document["history"] if node["id"] == flat)
assert node["params"]["snapshot"]["source_revision"] and node["params"]["flat_source"]
post("/api/document/save", {})
assert backup.exists()
print("PASS HTTP creates and explicitly saves a server-computed frozen flat snapshot and mesh")

invalid_rule = copy.deepcopy(rule)
invalid_rule["thickness"] = 0
rejected("sm_rule", rule=invalid_rule)
rejected("sm_refold", body_id=body, bend_id="b0")
rejected("sm_edge_flange", body_id=body, edge=0, angle=90, height=20, override={"thickness": 2})
rejected("sm_flat_pattern", body_id=body, snapshot={})
print("PASS HTTP rejects invalid rule, refold, override and forged snapshot without changing document bytes or backup SHA-256")

edited = post("/api/session/edit", {"id": body, "params": {"path": [[0, 0], [20, 0], [20, 35]]}})
assert pattern(edited)["stale"] and abs(pattern(edited)["length"] - 54.131194) < 1e-6
assert pattern(edited)["mesh"] == old_mesh
assert not pattern(post("/api/session/undo", {}))["stale"]
assert pattern(post("/api/session/redo", {}))["stale"]
updated = apply("sm_update_flat_pattern", flat_id=flat)
assert not pattern(updated)["stale"] and abs(pattern(updated)["length"] - 59.131194) < 1e-6
print("PASS HTTP edit keeps the old flat stale; undo/redo and explicit update produce 59.131194 mm")

saved = json.loads(request("/api/document")[1])
opened = post("/api/document/open", {"document": saved})
assert opened["sheet_metal"] == updated["sheet_metal"]
assert json.loads(request("/api/document")[1]) == saved
print("PASS HTTP save/open roundtrip preserves sheet metadata, frozen snapshot and flat mesh")

apply("translate", offset=[1, 0, 0])
post("/api/document/save", {})
rejected("sm_update_flat_pattern", flat_id=flat)
rejected("sm_delete_flat_pattern", flat_id=body)
deleted = apply("sm_delete_flat_pattern", flat_id=flat)
assert not deleted["sheet_metal"]["flat_patterns"]
assert body in [item["id"] for item in deleted["bodies"]]
print("PASS HTTP rejects untraceable update and wrong-type deletion atomically; flat deletion retains the formed body")
PY
