#!/usr/bin/env python3
"""Phase 1 single-part viewport with Phase 2 history and Phase 3 sketch.

May only call scripts/phase0/safe.py for solids. No raw usd-brep, no
lying APIs, no joints, no remove_fillet button.

Sketch is a replay node, so the history list is labeled 時間軸.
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
HISTORY_PATH = HERE.parent / "phase2" / "history.py"
SKETCH_PATH = HERE.parent / "phase3" / "sketch.py"
SOLVER_PATH = HERE.parent / "phase3" / "solver.py"
STATIC = HERE / "static"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_history():
    return _load_module("phase2_history", HISTORY_PATH)


_hist = _load_history()
CREATE_OPS = _hist.CREATE_OPS
MODIFY_OPS = _hist.MODIFY_OPS
PLANE_OPS = _hist.PLANE_OPS
ALL_OPS = _hist.ALL_OPS
HistoryDAG = _hist.HistoryDAG
HistoryReplayError = _hist.HistoryReplayError
query_from_selection = _hist.query_from_selection


def _forbid_raw_kernel(*paths: Path) -> None:
    if not paths:
        paths = (Path(__file__), HISTORY_PATH, SKETCH_PATH, SOLVER_PATH)
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "usd_brep" or alias.name.startswith("usd_brep."):
                        raise RuntimeError(f"{path.name} must not import usd-brep")
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module == "usd_brep" or node.module.startswith("usd_brep."):
                    raise RuntimeError(f"{path.name} must not import usd-brep")


class Session:
    def __init__(self):
        self.dag = HistoryDAG()

    @property
    def log(self) -> list[dict]:
        return self.dag.to_list()

    @property
    def mesh(self):
        return self.dag.mesh

    def apply(self, op: str, extra: dict | None = None) -> dict:
        extra = dict(extra or {})
        query = extra.get("query")
        if query is None and op in ("fillet", "planar_cut", "plane_offset"):
            query = query_from_selection(self.dag.selection, self.dag.mesh)
        if op == "contour":
            extra.setdefault("plane", dict(self.dag.plane))
        self.dag.add(op, extra, query)
        return self.payload()

    def edit(self, node_id: str, params: dict) -> dict:
        self.dag.edit(node_id, params)
        return self.payload()

    def select(self, kind: str | None, ident: int | None) -> dict:
        if kind in ("face", "edge") and ident is not None:
            self.dag.selection = {"kind": kind, "id": int(ident)}
        else:
            self.dag.selection = None
        return self.payload()

    def replay(self) -> dict:
        self.dag.rebuild()
        return self.payload()

    def reset(self) -> dict:
        self.dag.reset()
        return self.payload()

    def payload(self) -> dict:
        mesh = dict(self.dag.mesh or _hist.empty_mesh())
        mesh["op"] = self.dag.nodes[self.dag.order[-1]].op if self.dag.order else "empty"
        mesh["log"] = self.dag.to_list()
        mesh["history"] = self.dag.to_list()
        mesh["plane"] = dict(self.dag.plane)
        mesh["selection"] = self.dag.selection
        mesh["ok"] = True
        mesh["error"] = None
        mesh["sketch"] = self._sketch_payload()
        return mesh

    def _sketch_payload(self) -> dict | None:
        sk = self.dag.current_sketch()
        if not sk or not sk.get("points"):
            return None
        plane = sk.get("plane") or self.dag.plane
        pts3 = {}
        for pid, uv in sk["points"].items():
            pts3[pid] = list(self.dag.safe.plane_point_uv(plane, float(uv[0]), float(uv[1])))
        circles3 = []
        for circ in sk.get("circles", {}).values():
            c = pts3.get(circ["center"])
            if not c:
                continue
            circles3.append({"center": c, "r": float(circ["r"]), "id": circ.get("center")})
        return {
            "points": sk["points"],
            "points3": pts3,
            "lines": sk["lines"],
            "circles": sk.get("circles") or {},
            "circles3": circles3,
            "constraints": sk.get("constraints") or [],
            "status": (sk.get("_solved") or {}).get("status"),
            "dof": (sk.get("_solved") or {}).get("dof"),
            "can_drag": (sk.get("_solved") or {}).get("can_drag"),
            "diagnosis": (sk.get("_solved") or {}).get("diagnosis"),
            "plane": plane,
        }

    def sketch_action(self, action: str, data: dict) -> dict:
        skmod = _hist._sketch
        if action == "new":
            return self.apply("sketch", {"plane": dict(self.dag.plane)})
        nid = self.dag.sketch_node_id()
        if nid is None:
            self.apply("sketch", {"plane": dict(self.dag.plane)})
            nid = self.dag.sketch_node_id()
        sk = self.dag.current_sketch() or skmod.empty_sketch(self.dag.plane)
        if action == "line":
            skmod.add_line(sk, data.get("a") or [0, 0], data.get("b") or [4, 0])
        elif action == "circle":
            skmod.add_circle(sk, data.get("center") or [2, 2], float(data.get("radius") or 2.0))
        elif action == "constrain":
            kind = data.get("kind")
            extra = {k: data[k] for k in ("a", "b", "value", "id") if k in data and data[k] is not None}
            skmod.add_constraint(sk, kind, **extra)
            solved = skmod.solve(sk)
            self.dag.nodes[nid].params = sk
            self.dag.nodes[nid].params["_solved"] = {
                k: solved.get(k) for k in ("status", "dof", "can_drag", "ok", "diagnosis", "residual")
            }
            if solved["status"] == "overconstrained":
                payload = self.payload()
                payload["ok"] = False
                payload["error"] = solved.get("diagnosis") or "over-constrained"
                return payload
            if any(self.dag.nodes[i].op in ("sketch_extrude", "sketch_revolve") for i in self.dag.order):
                return self.edit(nid, sk)
            return self.payload()
        elif action == "drag":
            solved = skmod.drag(sk, str(data.get("id")), float(data.get("u")), float(data.get("v")))
            self.dag.nodes[nid].params = sk
            self.dag.nodes[nid].params["_solved"] = {
                k: solved.get(k) for k in ("status", "dof", "can_drag", "ok", "diagnosis", "residual")
            }
            if not solved.get("ok"):
                payload = self.payload()
                payload["ok"] = False
                payload["error"] = solved.get("diagnosis") or "cannot drag"
                return payload
            if any(self.dag.nodes[i].op in ("sketch_extrude", "sketch_revolve") for i in self.dag.order):
                return self.edit(nid, sk)
            return self.payload()
        else:
            raise ValueError(f"unknown sketch action {action!r}")
        solved = skmod.solve(sk)
        self.dag.nodes[nid].params = sk
        self.dag.nodes[nid].params["_solved"] = {
            k: solved.get(k) for k in ("status", "dof", "can_drag", "ok", "diagnosis", "residual")
        }
        return self.payload()

    def fail_payload(self, exc: BaseException) -> dict:
        payload = self.payload()
        payload["ok"] = False
        payload["error"] = str(exc)
        return payload


SESSION = Session()


def check_demos() -> int:
    _forbid_raw_kernel()
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    if "remove_fillet" in html:
        print("FAIL  viewport exposes remove_fillet")
        return 1
    if "時間軸" not in html:
        print("FAIL  sketch is a replay node; history list must be labeled 時間軸")
        return 1
    if 'id="history"' not in html:
        print("FAIL  viewport missing replayable history list")
        return 1
    if 'data-op="sketch"' not in html or 'data-op="sketch_extrude"' not in html:
        print("FAIL  viewport missing sketch tools")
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

    session = Session()
    session.apply("box")
    session.apply("translate", {"offset": [5.0, 0.0, 0.0]})
    moved = session.edit(session.log[1]["id"], {"offset": [10.0, 0.0, 0.0]})
    lo, hi = moved["bbox"]["min"][0], moved["bbox"]["max"][0]
    if abs(lo - 10.0) > 0.2 or abs(hi - 20.0) > 0.2:
        print(f"FAIL  history edit translate bbox x=[{lo}, {hi}]")
        return 1
    print("PASS  history edit translate 5→10")

    before = session.payload()
    try:
        session.edit(session.log[0]["id"], {"length": 0.0})
        print("FAIL  history edit box length=0 looked like success")
        return 1
    except HistoryReplayError:
        after = session.payload()
        if after["ok"] is not True:
            print("FAIL  last-good payload lost ok flag")
            return 1
        if abs(after["bbox"]["min"][0] - 10.0) > 0.2 or after["volume"] != before["volume"]:
            print("FAIL  failed replay mutated the last-good body")
            return 1
        if not session.dag.last_error:
            print("FAIL  failed replay did not record last_error")
            return 1
    print("PASS  failed history edit surfaces and keeps last-good body")

    session = Session()
    session.apply("box")
    mid = [10.0, 0.0, 5.0]
    session.apply("fillet", {"query": {"kind": "edge", "near": mid}, "radius": 1.0})
    edited = session.edit(session.log[1]["id"], {"radius": 0.5})
    if edited["faces"] <= 6 or not edited["manifold"]:
        print(f"FAIL  query fillet edit faces={edited['faces']}")
        return 1
    if session.log[1].get("query", {}).get("kind") != "edge":
        print("FAIL  fillet stored a pointer instead of a query")
        return 1
    print("PASS  query-based fillet edit (radius 1→0.5)")

    session = Session()
    sketched = session.apply("sketch")
    if not sketched.get("sketch") or sketched["sketch"].get("status") not in (
        "solved",
        "underconstrained",
    ):
        print(f"FAIL  sketch node {sketched.get('sketch')}")
        return 1
    extruded = session.apply("sketch_extrude", {"distance": 4.0})
    if abs(extruded["volume"] - 128.0) > 1.0 or not extruded["manifold"]:
        print(f"FAIL  sketch_extrude vol={extruded['volume']}")
        return 1
    print("PASS  sketch extrude via safe.py vol=128")
    revolved = session.apply("sketch_revolve")
    if revolved["volume"] < 10 or not revolved["manifold"]:
        print(f"FAIL  sketch_revolve vol={revolved['volume']}")
        return 1
    print(f"PASS  sketch revolve via safe.py vol={revolved['volume']:.3f}")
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
            if parsed.path == "/api/session/edit":
                self._json(
                    200,
                    SESSION.edit(str(data.get("id") or ""), data.get("params") or {}),
                )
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
            if parsed.path == "/api/sketch":
                result = SESSION.sketch_action(str(data.get("action") or ""), data)
                if result.get("ok") is False:
                    self._json(400, result)
                    return
                self._json(200, result)
                return
        except Exception as exc:
            self._json(400, SESSION.fail_payload(exc))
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
