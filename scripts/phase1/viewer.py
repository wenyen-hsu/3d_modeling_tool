#!/usr/bin/env python3
"""Phase 1 single-part viewport.

May only call scripts/phase0/safe.py. No raw usd-brep, no lying APIs,
no sketch solver, feature tree, joints, or remove_fillet button.

Session is a replayable command log (a macro). Do not call it a timeline.
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
SAFE_PATH = HERE.parent / "phase0" / "safe.py"
STATIC = HERE / "static"

CREATE_OPS = (
    "box",
    "extrude",
    "revolve",
    "sweep",
    "contour",
    "boolean",
    "mirror",
)
MODIFY_OPS = (
    "fillet",
    "shell",
    "planar_cut",
    "translate",
    "unfillet_recognized",
    "unfillet_replay",
)
PLANE_OPS = ("plane_xy", "plane_xz", "plane_yz", "plane_offset")
ALL_OPS = CREATE_OPS + MODIFY_OPS + PLANE_OPS


def _load_safe():
    spec = importlib.util.spec_from_file_location("phase0_safe", SAFE_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {SAFE_PATH}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _forbid_raw_kernel() -> None:
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "usd_brep" or alias.name.startswith("usd_brep."):
                    raise RuntimeError("viewport must not import usd-brep")
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module == "usd_brep" or node.module.startswith("usd_brep."):
                raise RuntimeError("viewport must not import usd-brep")


def _run_command(safe, cmd: dict, body, pre_fillet, plane):
    op = cmd["op"]
    if op == "box":
        return safe.box((0.0, 0.0, 0.0), 10.0, 10.0, 10.0), None, plane
    if op == "extrude":
        return safe.extrude((2.0, 2.0), (1.0, 0.0, 1.0), 3.0), None, plane
    if op == "revolve":
        return safe.revolve(inner=0.0, outer=2.0, height=10.0), None, plane
    if op == "sweep":
        return safe.sweep(), None, plane
    if op == "contour":
        used = cmd.get("plane") or plane
        return safe.extrude_contour(plane=used), None, plane
    if op == "boolean":
        slab = safe.box((0.0, 0.0, 0.0), 20.0, 20.0, 10.0)
        hole = safe.cylinder((10.0, 10.0, 0.0), 2.0, 10.0)
        return safe.boolean_difference(slab, hole), None, plane
    if op == "mirror":
        return (
            safe.mirror_union(
                safe.official_symmetric_part(), (0.0, 0.0, 0.0), (1.0, 0.0, 0.0)
            ),
            None,
            plane,
        )
    if op == "fillet":
        if body is None:
            raise RuntimeError("fillet needs a part")
        kept = body.copy()
        ids = cmd.get("edge_ids") or []
        if ids:
            return safe.fillet_by_ids(body, ids, radius=1.0), kept, plane
        return safe.fillet_own_edges(body, radius=1.0), kept, plane
    if op == "shell":
        if body is None:
            raise RuntimeError("shell needs a part")
        return safe.shell(body, -1.0), pre_fillet, plane
    if op == "planar_cut":
        if body is None:
            raise RuntimeError("planar_cut needs a part")
        point = tuple(cmd.get("point") or (5.0, 0.0, 0.0))
        normal = tuple(cmd.get("normal") or (1.0, 0.0, 0.0))
        return safe.planar_cut(body, point, normal), pre_fillet, plane
    if op == "translate":
        if body is None:
            raise RuntimeError("translate needs a part")
        offset = tuple(cmd.get("offset") or (5.0, 0.0, 0.0))
        return safe.translate(body, offset), pre_fillet, plane
    if op == "unfillet_recognized":
        if body is None:
            raise RuntimeError("unfillet needs a part")
        return safe.remove_recognized_fillets(body), None, plane
    if op == "unfillet_replay":
        return safe.replay_unfillet(pre_fillet), None, plane
    if op == "plane_xy":
        return body, pre_fillet, safe.work_plane("xy")
    if op == "plane_xz":
        return body, pre_fillet, safe.work_plane("xz")
    if op == "plane_yz":
        return body, pre_fillet, safe.work_plane("yz")
    if op == "plane_offset":
        if body is None:
            raise RuntimeError("offset plane needs a part")
        face_id = cmd.get("face_id")
        distance = float(cmd.get("distance") or 2.0)
        if face_id is None:
            nxt = safe.offset_work_plane(plane, distance)
        else:
            nxt = safe.face_work_plane(body, int(face_id), distance)
        return body, pre_fillet, nxt
    raise ValueError(f"unknown op {op!r}")


class Session:
    def __init__(self):
        self.safe = _load_safe()
        self.log: list[dict] = []
        self.selection: dict | None = None
        self.body = None
        self.plane = self.safe.work_plane("xy")
        self.mesh: dict | None = None

    def rebuild(self) -> dict:
        body = None
        pre_fillet = None
        plane = self.safe.work_plane("xy")
        for cmd in self.log:
            body, pre_fillet, plane = _run_command(
                self.safe, cmd, body, pre_fillet, plane
            )
        self.body = body
        self.plane = plane
        if body is None:
            self.mesh = {
                "positions": [],
                "indices": [],
                "edges": [],
                "tri_face_ids": [],
                "face_frames": [],
                "edge_frames": [],
                "volume": 0.0,
                "faces": 0,
                "manifold": False,
                "backend": "none",
                "bbox": {"min": [0, 0, 0], "max": [1, 1, 1]},
            }
        else:
            self.mesh = self.safe.tessellate(body)
        return self.payload()

    def apply(self, op: str, extra: dict | None = None) -> dict:
        if op not in ALL_OPS:
            raise ValueError(f"unknown op {op!r}")
        cmd = {"op": op}
        if extra:
            cmd.update(extra)
        if op in CREATE_OPS:
            self.log = []
            self.selection = None
        if op == "fillet" and self.selection and self.selection.get("kind") == "edge":
            cmd.setdefault("edge_ids", [int(self.selection["id"])])
        if op == "planar_cut" and self.selection and self.selection.get("kind") == "face":
            frame = (self.mesh or {}).get("face_frames", [])
            fid = int(self.selection["id"])
            if 0 <= fid < len(frame):
                cmd.setdefault("point", frame[fid]["centroid"])
                cmd.setdefault("normal", frame[fid]["normal"])
        if op == "plane_offset" and self.selection and self.selection.get("kind") == "face":
            cmd.setdefault("face_id", int(self.selection["id"]))
        if op == "contour":
            cmd.setdefault("plane", dict(self.plane))
        self.log.append(cmd)
        try:
            return self.rebuild()
        except Exception:
            self.log.pop()
            raise

    def select(self, kind: str | None, ident: int | None) -> dict:
        if kind in ("face", "edge") and ident is not None:
            self.selection = {"kind": kind, "id": int(ident)}
        else:
            self.selection = None
        return self.payload()

    def replay(self) -> dict:
        return self.rebuild()

    def reset(self) -> dict:
        self.log = []
        self.selection = None
        return self.apply("box")

    def payload(self) -> dict:
        mesh = dict(self.mesh or {})
        mesh["op"] = self.log[-1]["op"] if self.log else "empty"
        mesh["log"] = list(self.log)
        mesh["plane"] = dict(self.plane)
        mesh["selection"] = self.selection
        return mesh


SESSION = Session()


def check_demos() -> int:
    _forbid_raw_kernel()
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    if "remove_fillet" in html:
        print("FAIL  viewport exposes remove_fillet")
        return 1
    if "時間軸" in html:
        print("FAIL  viewport labels the macro as a timeline")
        return 1
    session = Session()
    session.reset()
    mesh = session.mesh
    if mesh is None or len(mesh["face_frames"]) != 6 or len(mesh["edge_frames"]) != 12:
        print(
            f"FAIL  pick ids box faces={len((mesh or {}).get('face_frames', []))} "
            f"edges={len((mesh or {}).get('edge_frames', []))}"
        )
        return 1
    print("PASS  pick ids: 6 faces, 12 edges")

    for op in CREATE_OPS + ("fillet", "shell", "planar_cut", "translate"):
        session = Session()
        if op in MODIFY_OPS:
            session.apply("box")
        mesh = session.apply(op)
        ntri = len(mesh["indices"]) // 3
        if ntri < 1 or not mesh["manifold"]:
            print(f"FAIL  {op}: triangles={ntri} manifold={mesh['manifold']}")
            return 1
        print(
            f"PASS  {op}: triangles={ntri} edges={len(mesh['edges'])} "
            f"vol={mesh['volume']:.4f} faces={mesh['faces']}"
        )

    session = Session()
    session.apply("box")
    session.apply("fillet")
    recognized = session.apply("unfillet_recognized")
    if recognized["faces"] != 6 or abs(recognized["volume"] - 1000.0) > 0.2:
        print(f"FAIL  unfillet_recognized {recognized['faces']} {recognized['volume']}")
        return 1
    print("PASS  unfillet_recognized: 6 faces, 1000")

    session = Session()
    session.apply("box")
    session.apply("fillet")
    replayed = session.apply("unfillet_replay")
    if replayed["faces"] != 6 or abs(replayed["volume"] - 1000.0) > 0.2:
        print(f"FAIL  unfillet_replay {replayed['faces']} {replayed['volume']}")
        return 1
    print("PASS  unfillet_replay: 6 faces, 1000")

    session = Session()
    session.apply("box")
    session.apply("plane_offset", {"distance": 2.0})
    replayed = session.replay()
    if abs(replayed["plane"]["origin"][2] - 2.0) > 0.2:
        print(f"FAIL  plane offset replay {replayed['plane']}")
        return 1
    print("PASS  command log replay (offset plane z=2)")
    print("viewport session ops tessellated via safe.py only")
    return 0


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload: dict) -> None:
        self._send(code, json.dumps(payload).encode("utf-8"), "application/json")

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8") or "{}")

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
            return
        if parsed.path == "/api/ops":
            self._json(
                200,
                {
                    "create": list(CREATE_OPS),
                    "modify": list(MODIFY_OPS),
                    "planes": list(PLANE_OPS),
                },
            )
            return
        if parsed.path == "/api/session":
            if not SESSION.log:
                SESSION.reset()
            self._json(200, SESSION.payload())
            return
        self._send(404, b"not found", "text/plain")

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        try:
            data = self._read_json()
            if parsed.path == "/api/session/apply":
                self._json(200, SESSION.apply(data.get("op", ""), data.get("args") or {}))
                return
            if parsed.path == "/api/session/select":
                self._json(200, SESSION.select(data.get("kind"), data.get("id")))
                return
            if parsed.path == "/api/session/replay":
                self._json(200, SESSION.replay())
                return
            if parsed.path == "/api/session/reset":
                self._json(200, SESSION.reset())
                return
        except Exception as exc:
            self._json(400, {"error": str(exc)})
            return
        self._send(404, b"not found", "text/plain")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Run every session op and exit")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-open", action="store_true")
    args = parser.parse_args(argv)
    if args.check:
        return check_demos()
    _forbid_raw_kernel()
    SESSION.reset()
    url = f"http://{args.host}:{args.port}/"
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Phase 1 viewport (safe.py only): {url}")
    if not args.no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
