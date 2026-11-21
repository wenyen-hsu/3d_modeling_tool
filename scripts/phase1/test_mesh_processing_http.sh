#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PYTHON="${PYTHON:-python3}"

"$PYTHON" - "$ROOT" <<'PY'
import hashlib
import json
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

root = Path(sys.argv[1])
sys.path.insert(0, str(root / "scripts/phase0"))
sys.path.insert(0, str(root / "scripts/phase1"))
import viewer
from test_mesh_operations import cube


with tempfile.TemporaryDirectory() as directory:
    viewer.SESSION = viewer.Session(document_backup_path=Path(directory) / "backup.json")
    server = ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"

    def request(path, body=None, content_type="application/json"):
        if isinstance(body, dict):
            body = json.dumps(body).encode()
        req = Request(base + path, data=body, headers={"Content-Type": content_type})
        try:
            with urlopen(req, timeout=30) as response:
                return response.status, json.loads(response.read())
        except HTTPError as error:
            return error.code, json.loads(error.read())

    def operation(command, **params):
        status, payload = request("/api/mesh/operation", {"command": command, "params": params})
        assert status == 200, payload
        return payload

    try:
        fixture = cube()
        obj = "\n".join("v " + " ".join(map(str, p)) for p in fixture["vertices"])
        obj += "\n" + "\n".join("f " + " ".join(str(i + 1) for i in t) for t in fixture["triangles"])
        query = urlencode({"filename": "cube.obj", "units": "mm"})
        status, imported = request("/api/mesh/import?" + query, obj.encode(), "application/octet-stream")
        assert status == 200, imported
        mesh_id = imported["imported_mesh_id"]
        initial_solids = {row["id"] for row in imported["bodies"]}
        scaled = operation("scale", target_mesh_id=mesh_id, factor=0.5)
        assert scaled["mesh_bodies"][mesh_id]["volume"] == 125
        grouped = operation("generate_face_groups", target_mesh_id=mesh_id)
        assert len(grouped["mesh_bodies"][mesh_id]["face_groups"]) == 6
        copied = operation("move_copy", target_mesh_id=mesh_id, offset=[20, 0, 0], copy=True)
        copy_id = copied["mesh_operation_result"]["mesh_body_ids"][0]
        assert copied["mesh_bodies"][copy_id]["bbox"]["min"] == [20, 0, 0]
        converted = operation("convert", target_mesh_id=mesh_id, method="prismatic")
        solid_id = converted["mesh_operation_result"]["solid_body_ids"][0]
        assert {row["id"] for row in converted["bodies"]} == initial_solids | {solid_id}
        assert converted["mesh_bodies"][mesh_id]["volume"] == 125
        print("PASS HTTP mesh scale, face groups, copy and native conversion coexist with Box")

        request("/api/document/save", b"")
        before_session = request("/api/session")[1]
        before_document = request("/api/document")[1]
        backup = viewer.SESSION.document_backup_path.read_bytes()
        sha = hashlib.sha256(backup).hexdigest()
        invalid_bodies = [
            {"command": "delete_faces", "params": {"target_mesh_id": mesh_id, "triangle_ids": ["t99"]}},
            {"command": "combine", "params": {"target_mesh_id": mesh_id, "tool_mesh_ids": ["M-STALE"]}},
            {"command": "scale", "params": {"target_mesh_id": mesh_id, "factor": 0}},
            {"command": "scale", "params": {}},
            {"command": "scale", "params": None},
            {"command": "unknown", "params": {"target_mesh_id": mesh_id}},
            {}, [], b"{not json", b'{"command":"scale","command":"repair","params":{}}',
        ]
        for body in invalid_bodies:
            if body == []:
                body = b"[]"
            status, error = request("/api/mesh/operation", body)
            assert status == 400 and error["code"] == "invalid_mesh_operation", error
            assert request("/api/session")[1] == before_session
            assert request("/api/document")[1] == before_document
            assert viewer.SESSION.document_backup_path.read_bytes() == backup
            assert hashlib.sha256(viewer.SESSION.document_backup_path.read_bytes()).hexdigest() == sha
        print("PASS HTTP invalid mesh operations preserve full session, document and saved SHA-256")

        status, undone = request("/api/session/undo", {})
        assert status == 200 and solid_id not in {row["id"] for row in undone["bodies"]}
        status, redone = request("/api/session/redo", {})
        assert status == 200 and solid_id in {row["id"] for row in redone["bodies"]}
        assert redone["mesh_bodies"] == converted["mesh_bodies"]
        print("PASS HTTP undo/redo regenerates stable mesh and native solid ids")
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
PY
