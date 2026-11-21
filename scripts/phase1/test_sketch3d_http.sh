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

import hashlib
import math
from pathlib import Path


def request(path, value=None):
    body = None if value is None else json.dumps(value).encode("utf-8")
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = Request(base + path, data=body, headers=headers)
    try:
        with urlopen(req, timeout=30) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw.startswith(b"{") else raw
    except HTTPError as error:
        raw = error.read()
        return error.code, json.loads(raw) if raw.startswith(b"{") else raw


for attempt in range(200):
    try:
        status, page = request("/")
        if status == 200:
            break
    except URLError:
        if attempt == 199:
            raise RuntimeError(f"viewer failed to start:\n{Path(log_path).read_text(encoding='utf-8')}")
        time.sleep(0.05)
assert b'id="sketch3d-panel"' in page and b'id="sk3d-add"' in page and b'id="sk3d-element"' in page and b'id="sk3d-face-id"' in page
print("PASS GET / exposes the 3D sketch panel")

Q = 5 / math.sqrt(2)
CASES = [
    ("point", {"kind": "point", "point": [2, 3, 4]}, {"kind": "point", "point": ["nan", 3, 4]}, "finite"),
    ("line", {"kind": "line", "start": [0, 0, 0], "end": [10, 0, 5]}, {"kind": "line", "start": [1, 1, 1], "end": [1, 1, 1]}, "coincide"),
    ("arc", {"kind": "arc", "center": [0, 0, 0], "radius": 5, "start": [5, 0, 0], "end": [0, Q, -Q], "normal": [0, 1, 1]},
     {"kind": "arc", "center": [0, 0, 0], "radius": 5, "start": [5, 0, 0], "end": [0, 6, 0], "normal": [0, 1, 1]}, "declared circle"),
    ("circle", {"kind": "circle", "center": [0, 0, 0], "radius": 5, "normal": [1, 0, 0]},
     {"kind": "circle", "center": [0, 0, 0], "radius": 0, "normal": [1, 0, 0]}, "radius"),
    ("ellipse", {"kind": "ellipse", "center": [0, 0, 0], "major": [0, 10, 0], "minor": [0, 0, 5]},
     {"kind": "ellipse", "center": [0, 0, 0], "major": [0, 10, 0], "minor": [0, 5, 0]}, "collinear"),
    ("rectangle", {"kind": "rectangle", "origin": [0, 0, 0], "u": [10, 0, 5], "v": [0, 10, 0]},
     {"kind": "rectangle", "origin": [0, 0, 0], "u": [10, 0, 5], "v": [20, 0, 10]}, "collinear"),
    ("spline", {"kind": "spline", "points": [[0, 0, 0], [5, 0, 5], [10, 5, 10]]},
     {"kind": "spline", "points": [[1, 1, 1], [1, 1, 1]]}, "two distinct"),
    ("conic", {"kind": "conic", "start": [0, 0, 0], "end": [20, 0, 0], "shoulder": [10, 5, 0], "rho": 0.5},
     {"kind": "conic", "start": [0, 0, 0], "end": [0, 0, 0], "shoulder": [10, 5, 0], "rho": 0.5}, "coincide"),
    ("text", {"kind": "text", "text": "3D", "anchor": [0, 0, 0], "u": [0, 1, 0], "v": [0, 0, 1], "height": 5},
     {"kind": "text", "text": "3D", "anchor": [0, 0, 0], "u": [0, 1, 0], "v": [0, 2, 0], "height": 5}, "zero area"),
]




def unchanged_reject(entity, needle):
    status, before = request("/api/session")
    assert status == 200
    status, failed = request("/api/sketch3d", {"action": "add", "entity": entity})
    assert status == 400 and failed["ok"] is False and needle in failed["error"], (status, failed)
    status, after = request("/api/session")
    assert after["history"] == before["history"], "history changed after rejected entity"
    assert after["sketch3d"] == before["sketch3d"], "3D sketch changed after rejected entity"
    assert after["undo_redo"] == before["undo_redo"]
    assert after.get("document") == before.get("document")


for name, valid, invalid, needle in CASES:
    status, result = request("/api/sketch3d", {"action": "add", "entity": valid})
    assert status == 200 and result["ok"] is True, (name, result)
    entity = result["sketch3d"]["entities"][-1]
    assert entity["kind"] == name
    unchanged_reject(invalid, needle)
    print(f"PASS {name}: {json.dumps(entity['metrics'], ensure_ascii=False)[:160]}; invalid rejected unchanged ({needle})")

status, _ = request("/api/session/apply", {"op": "extrude", "args": {"size_xy": [2, 2], "direction": [1, 0, 1], "distance": 10 * math.sqrt(2)}})
assert status == 200
status, state = request("/api/session/apply", {"op": "translate", "args": {"offset": [1, 1, 0]}})
edge_id = next(f["id"] for f in state["edge_frames"] if math.dist(f["start"], (0, 0, 0)) < 1e-6 and math.dist(f["end"], (10, 0, 10)) < 1e-6)
status, result = request("/api/sketch3d", {"action": "add", "entity": {"kind": "include", "edge_id": edge_id}})
entity = result["sketch3d"]["entities"][-1]
assert status == 200 and entity["reference"] and abs(entity["length"] - 10 * math.sqrt(2)) < 1e-9
unchanged_reject({"kind": "include", "edge_id": edge_id, "element": "face"}, "only a body edge")
print(f"PASS include: edge {edge_id} length {entity['length']:.9f}; face selection rejected unchanged")

status, state = request("/api/session/apply", {"op": "cylinder", "args": {"origin": [0, 0, 0], "radius": 5, "height": 10}})
side = next(f["id"] for f in state["face_frames"] if 0 < f["centroid"][2] < 10)
status, result = request("/api/sketch3d", {"action": "add", "entity": {"kind": "intersection", "plane_origin": [3, 0, 0], "plane_normal": [1, 0, 0], "face_id": side}})
entity = result["sketch3d"]["entities"][-1]
assert status == 200 and entity["metrics"]["count"] == 2 and all(abs(v - 10) < 1e-9 for v in entity["metrics"]["lengths"])
unchanged_reject({"kind": "intersection", "plane_origin": [6, 0, 0], "plane_normal": [1, 0, 0], "face_id": side}, "no curves")
print(f"PASS intersection: {entity['metrics']['endpoints']}; x=6 rejected unchanged")
PY
