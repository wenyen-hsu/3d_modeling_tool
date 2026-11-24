#!/usr/bin/env python3
"""CAD-chrome viewport plus Phase 5 open-chain joint drive.

Solids only via scripts/phase0/safe.py. Joints are UsdPhysics prims +
Pinocchio FK (not PhysX, not contact, not FEA). No raw usd-brep, no
lying unfillet API.

Chrome: document strip, grouped toolbar, left 時間軸, center 3D view,
thin status bar. Sketch is a replay node, so the history list is labeled
時間軸.
"""

from __future__ import annotations

import argparse
import ast
import copy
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
JOINTS_PATH = HERE.parent / "phase5" / "joints.py"
STATIC = HERE / "static"
SESSIONS_DIR = HERE / "sessions"
DEFAULT_SESSION_PATH = SESSIONS_DIR / "session.json"
EXPORTS_DIR = HERE / "exports"
DEFAULT_STEP_PATH = EXPORTS_DIR / "part.step"
DEFAULT_STL_PATH = EXPORTS_DIR / "part.stl"
DEFAULT_USD_PATH = EXPORTS_DIR / "assembly.usda"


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
WORK_OPS = _hist.WORK_OPS
ALL_OPS = _hist.ALL_OPS
HistoryDAG = _hist.HistoryDAG
HistoryReplayError = _hist.HistoryReplayError
query_from_selection = _hist.query_from_selection


def _forbid_raw_kernel(*paths: Path) -> None:
    if not paths:
        paths = (Path(__file__), HISTORY_PATH, SKETCH_PATH, SOLVER_PATH, JOINTS_PATH)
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


_joints = _load_module("phase5_joints", JOINTS_PATH)
JointError = _joints.JointError


class Session:
    def __init__(self):
        self.dag = HistoryDAG()
        self.assembly = None
        # Named components: each holds its own timeline export + tessellated mesh.
        self.components: dict[str, dict] = {}
        self.active_component = "Part1"

    @property
    def log(self) -> list[dict]:
        return self.dag.to_list()

    @property
    def mesh(self):
        return self.dag.mesh

    def apply(self, op: str, extra: dict | None = None) -> dict:
        extra = dict(extra or {})
        query = extra.get("query")
        if query is None and op in (
            "fillet",
            "chamfer",
            "planar_cut",
            "plane_offset",
            "press_pull",
            "axis_edge",
        ):
            query = query_from_selection(self.dag.selection, self.dag.mesh)
        if op in ("contour", "sketch"):
            extra.setdefault("plane", dict(self.dag.plane))
            if self.dag.plane.get("name"):
                extra.setdefault("plane_ref", self.dag.plane["name"])
        axis_name = (self.dag.axis or {}).get("name")
        if (
            op in ("sketch_extrude", "sketch_revolve", "extrude", "contour")
            and axis_name
            and axis_name not in ("world-z", "z")
        ):
            extra.setdefault("axis_ref", axis_name)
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
        self.assembly = None
        self.components = {}
        self.active_component = "Part1"
        return self.payload()

    def _component_mesh(self) -> dict | None:
        if self.dag.mesh is None and self.dag.body is None:
            return None
        if self.dag.mesh is not None:
            return copy.deepcopy(self.dag.mesh)
        return self.dag.safe.tessellate(self.dag.body)

    def commit_component(self, name: str | None = None) -> dict:
        """Freeze the active timeline body as a named component (own history)."""
        name = str(name or self.active_component).strip() or "Part1"
        mesh = self._component_mesh()
        if mesh is None:
            raise ValueError("commit_component needs a solid body")
        self.components[name] = {
            "name": name,
            "mesh": mesh,
            "history": self.dag.export_session(),
            "volume": float(mesh.get("volume") or 0.0),
        }
        self.active_component = name
        return self.payload()

    def new_component(self, name: str | None = None) -> dict:
        """Commit the current part (if any) and start a fresh component timeline."""
        if self.dag.body is not None and self.dag.order:
            self.commit_component(self.active_component)
        n = len(self.components) + 1
        name = str(name or f"Part{n}").strip() or f"Part{n}"
        if name in self.components:
            raise ValueError(f"component {name!r} already exists")
        self.active_component = name
        self.dag.reset()
        return self.payload()

    def assemble_components(self, data: dict) -> dict:
        """Join committed components with joints (open-chain)."""
        comps = dict(self.components)
        # Include the active unsaved body as a component when named.
        active = str(data.get("active_name") or self.active_component)
        if active and active not in comps and self.dag.body is not None:
            self.commit_component(active)
            comps = dict(self.components)
        if len(comps) < 2:
            raise ValueError("assemble needs at least two committed components")
        joints = data.get("joints")
        if not joints:
            # Default: root = first, revolute each subsequent onto previous.
            names = list(comps.keys())
            joints = []
            for i, child in enumerate(names[1:], start=1):
                joints.append(
                    {
                        "id": f"j{i}",
                        "kind": "revolute",
                        "parent": names[i - 1],
                        "child": child,
                        "origin": [10.0 * i, 5.0, 1.0],
                        "axis": [0.0, 0.0, 1.0],
                        "lower": -90.0,
                        "upper": 90.0,
                    }
                )
        self.assembly = _joints.assembly_from_components(
            comps,
            joints,
            name=str(data.get("name") or "components"),
            root=data.get("root"),
            motion_links=data.get("motion_links"),
        )
        return self.payload()

    def export_session(self) -> dict:
        """Save-able session: timeline + optional assembly demo name / targets."""
        data = self.dag.export_session()
        data["components"] = {
            name: {
                "name": name,
                "history": copy.deepcopy(row.get("history")),
                "volume": row.get("volume"),
            }
            for name, row in self.components.items()
        }
        data["active_component"] = self.active_component
        if self.assembly is not None:
            snap = self.assembly.snapshot()
            data["assembly"] = {
                "demo": snap.get("name"),
                "joints": [
                    {
                        "id": j["id"],
                        "target": j.get("target"),
                        "slide": j.get("slide"),
                        "slide_y": j.get("slide_y"),
                        "lower": j.get("lower"),
                        "upper": j.get("upper"),
                    }
                    for j in snap.get("joints") or []
                ],
                "motion_links": list(snap.get("motion_links") or []),
            }
        else:
            data["assembly"] = None
        return data

    def import_session(self, data: dict) -> dict:
        if not isinstance(data, dict):
            raise ValueError("session payload must be an object")
        self.dag.load_session(data)
        self.components = {}
        for name, row in (data.get("components") or {}).items():
            if not isinstance(row, dict):
                continue
            hist = row.get("history")
            if not hist:
                continue
            dag = HistoryDAG()
            dag.load_session(hist)
            mesh = dag.mesh or (dag.safe.tessellate(dag.body) if dag.body is not None else None)
            if mesh is None:
                continue
            self.components[str(name)] = {
                "name": str(name),
                "mesh": copy.deepcopy(mesh),
                "history": copy.deepcopy(hist),
                "volume": float(mesh.get("volume") or 0.0),
            }
        self.active_component = str(data.get("active_component") or self.active_component)
        asm = data.get("assembly")
        self.assembly = None
        if isinstance(asm, dict) and asm.get("demo"):
            demo = str(asm["demo"])
            if demo in _joints.DEMOS:
                self.assembly = _joints.demo(demo)
                for row in asm.get("joints") or []:
                    jid = str(row.get("id") or "")
                    if not jid or jid not in self.assembly.joints:
                        continue
                    if row.get("lower") is not None or row.get("upper") is not None:
                        self.assembly.set_limits(
                            jid,
                            lower=row.get("lower"),
                            upper=row.get("upper"),
                        )
                    joint = self.assembly.joints[jid]
                    kwargs: dict = {}
                    if row.get("slide") is not None:
                        kwargs["slide"] = float(row["slide"])
                    if row.get("slide_y") is not None:
                        kwargs["slide_y"] = float(row["slide_y"])
                    target = row.get("target")
                    if joint.kind == "spherical" and isinstance(target, (list, tuple)):
                        self.assembly.set_q(jid, rpy=list(target), **kwargs)
                    elif target is not None:
                        self.assembly.set_q(jid, float(target), **kwargs)
                    elif kwargs:
                        self.assembly.set_q(jid, None, **kwargs)
                for link in asm.get("motion_links") or []:
                    if isinstance(link, dict) and link.get("driver") and link.get("driven"):
                        try:
                            self.assembly.add_motion_link(
                                str(link["driver"]),
                                str(link["driven"]),
                                ratio=float(link.get("ratio", 1.0)),
                                offset=float(link.get("offset", 0.0)),
                            )
                        except JointError:
                            pass
        return self.payload()

    def save_session(self, path: str | Path | None = None) -> dict:
        SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
        dest = Path(path) if path else DEFAULT_SESSION_PATH
        if not dest.is_absolute():
            dest = SESSIONS_DIR / dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        payload = self.export_session()
        dest.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        out = self.payload()
        out["session_path"] = str(dest)
        out["session_saved"] = True
        return out

    def open_session(self, path: str | Path | None = None, data: dict | None = None) -> dict:
        if data is None:
            src = Path(path) if path else DEFAULT_SESSION_PATH
            if not src.is_absolute():
                src = SESSIONS_DIR / src
            if not src.is_file():
                raise ValueError(f"session file not found: {src}")
            data = json.loads(src.read_text(encoding="utf-8"))
        out = self.import_session(data)
        out["session_opened"] = True
        return out

    def export_action(self, fmt: str, path: str | Path | None = None, *, roundtrip: bool = True) -> dict:
        """Export current solid (STEP/STL via safe/OCCT) or assembly (USD with UsdPhysics)."""
        fmt = str(fmt or "").lower().strip()
        EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
        if fmt in ("step", "stp", "stl"):
            body = self.dag.body
            if body is None:
                raise ValueError("export needs a solid body")
            kind = "stl" if fmt == "stl" else "step"
            dest = Path(path) if path else (DEFAULT_STL_PATH if kind == "stl" else DEFAULT_STEP_PATH)
            if not dest.is_absolute():
                dest = EXPORTS_DIR / dest
            if roundtrip:
                meta = self.dag.safe.export_roundtrip(body, kind, dest)
            elif kind == "step":
                meta = self.dag.safe.export_step(body, dest)
            else:
                meta = self.dag.safe.export_stl(body, dest)
            out = self.payload()
            out["export"] = meta
            return out
        if fmt in ("usd", "usda", "usdc"):
            if self.assembly is None:
                self.assembly = _joints.demo_revolute()
            dest = Path(path) if path else DEFAULT_USD_PATH
            if not dest.is_absolute():
                dest = EXPORTS_DIR / dest
            if dest.suffix.lower() not in (".usd", ".usda", ".usdc"):
                dest = dest.with_suffix(".usda")
            meta = self.assembly.export_usd(dest)
            # Re-open to prove the stage is loadable (usdview path).
            from pxr import Usd

            stage = Usd.Stage.Open(str(dest))
            if stage is None:
                raise ValueError(f"USD stage failed to reopen: {dest}")
            meta["reopened"] = True
            meta["prim_count"] = sum(1 for _ in stage.Traverse())
            out = self.payload()
            out["export"] = meta
            return out
        raise ValueError(f"unsupported export format {fmt!r}")

    def assembly_action(self, action: str, data: dict | None = None) -> dict:
        data = dict(data or {})
        if action == "commit_component":
            return self.commit_component(data.get("name"))
        if action == "new_component":
            return self.new_component(data.get("name"))
        if action == "assemble_components":
            return self.assemble_components(data)
        if action in _joints.DEMOS:
            self.assembly = _joints.demo(action)
            return self.payload()
        if action == "motion_study":
            name = str(data.get("name") or "arm_reach")
            if self.assembly is None or self.assembly.name != "arm":
                self.assembly = _joints.demo_arm()
            steps = data.get("steps") or _joints.motion_study(name)
            self.assembly.drive_sequence(steps)
            payload = self.payload()
            payload["motion_study"] = name
            return payload
        if self.assembly is None:
            self.assembly = _joints.demo_revolute()
        if action == "drive":
            jid = data.get("joint") or next(
                (j.id for j in self.assembly.joints.values() if j.kind != "fixed"),
                None,
            )
            if jid is None:
                raise JointError("no driveable joint")
            joint = self.assembly.joints[jid]
            if joint.kind == "prismatic":
                start, end = float(data.get("start", 0.0)), float(data.get("end", 5.0))
            else:
                start, end = float(data.get("start", 0.0)), float(data.get("end", 90.0))
            self.assembly.drive(jid, start, end, int(data.get("steps") or 8))
            return self.payload()
        if action == "drive_sequence":
            steps = data.get("steps")
            if not steps:
                raise JointError("drive_sequence needs steps")
            self.assembly.drive_sequence(steps)
            return self.payload()
        if action == "set_limits":
            jid = str(data.get("joint") or "")
            self.assembly.set_limits(jid, lower=data.get("lower"), upper=data.get("upper"))
            return self.payload()
        if action == "motion_link":
            self.assembly.add_motion_link(
                str(data.get("driver") or ""),
                str(data.get("driven") or ""),
                ratio=float(data.get("ratio", 1.0)),
                offset=float(data.get("offset", 0.0)),
            )
            return self.payload()
        if action == "set_q":
            slide = data.get("slide")
            slide_y = data.get("slide_y")
            jid = str(data.get("joint") or "hinge")
            kwargs: dict = {}
            if slide is not None:
                kwargs["slide"] = float(slide)
            if slide_y is not None:
                kwargs["slide_y"] = float(slide_y)
            if data.get("rpy") is not None:
                kwargs["rpy"] = data["rpy"]
            if data.get("rx") is not None:
                kwargs["rx"] = float(data["rx"])
            if data.get("ry") is not None:
                kwargs["ry"] = float(data["ry"])
            if data.get("rz") is not None:
                kwargs["rz"] = float(data["rz"])
            value = data.get("value")
            self.assembly.set_q(
                jid,
                None if value is None and kwargs else float(value or 0.0),
                **kwargs,
            )
            return self.payload()
        if action == "drive_ball":
            jid = data.get("joint") or "ball"
            self.assembly.drive(
                jid,
                data.get("start") or [0.0, 0.0, 0.0],
                data.get("end") or [30.0, 45.0, 60.0],
                int(data.get("steps") or 4),
            )
            return self.payload()
        raise JointError(f"unknown assembly action {action!r}")

    def payload(self) -> dict:
        mesh = dict(self.dag.mesh or _hist.empty_mesh())
        mesh["op"] = self.dag.nodes[self.dag.order[-1]].op if self.dag.order else "empty"
        mesh["log"] = self.dag.to_list()
        mesh["history"] = self.dag.to_list()
        mesh["plane"] = dict(self.dag.plane)
        mesh["axis"] = dict(self.dag.axis)
        mesh["point"] = dict(self.dag.point)
        mesh["works"] = self.dag.works.as_dict()
        mesh["selection"] = self.dag.selection
        mesh["ok"] = True
        mesh["error"] = None
        mesh["last_error"] = self.dag.last_error
        mesh["failed_at"] = copy.deepcopy(self.dag.failed_at) if self.dag.failed_at else None
        mesh["sketch"] = self._sketch_payload()
        mesh["assembly"] = self.assembly.snapshot() if self.assembly else None
        mesh["components"] = [
            {"name": n, "volume": float(c.get("volume") or 0.0)}
            for n, c in self.components.items()
        ]
        mesh["active_component"] = self.active_component
        mesh.update(self.dag.parameters_payload())
        return mesh

    def _sketch_payload(self) -> dict | None:
        sk = self.dag.current_sketch()
        if not sk or not sk.get("points"):
            return None
        plane = sk.get("plane") or self.dag.plane
        pts3 = {}
        for pid, uv in sk["points"].items():
            pts3[pid] = list(self.dag.safe.plane_point_uv(plane, float(uv[0]), float(uv[1])))
        construction = {str(x) for x in (sk.get("construction") or [])}
        circles3 = []
        for cid, circ in (sk.get("circles") or {}).items():
            c = pts3.get(circ["center"])
            if not c:
                continue
            circles3.append(
                {
                    "center": c,
                    "r": float(circ["r"]),
                    "id": cid,
                    "construction": cid in construction,
                }
            )
        skmod = _hist._sketch
        splines = {}
        for sid, sp in (sk.get("splines") or {}).items():
            samples_uv = skmod.sample_spline_uv(sk, sid)
            samples3 = [
                list(self.dag.safe.plane_point_uv(plane, float(uv[0]), float(uv[1])))
                for uv in samples_uv
            ]
            splines[sid] = {**sp, "samples_uv": samples_uv, "samples3": samples3}
        arcs = {}
        arcs3 = []
        for aid, arc in (sk.get("arcs") or {}).items():
            samples_uv = skmod.sample_arc_uv(sk, aid)
            samples3 = [
                list(self.dag.safe.plane_point_uv(plane, float(uv[0]), float(uv[1])))
                for uv in samples_uv
            ]
            row = {
                **arc,
                "samples_uv": samples_uv,
                "samples3": samples3,
                "construction": aid in construction,
            }
            arcs[aid] = row
            arcs3.append({"id": aid, "samples3": samples3, "construction": aid in construction})
        lines_meta = {
            lid: {"ends": ends, "construction": lid in construction}
            for lid, ends in (sk.get("lines") or {}).items()
        }
        return {
            "points": sk["points"],
            "points3": pts3,
            "lines": sk["lines"],
            "lines_meta": lines_meta,
            "circles": sk.get("circles") or {},
            "circles3": circles3,
            "arcs": arcs,
            "arcs3": arcs3,
            "splines": splines,
            "projected": sk.get("projected") or {},
            "construction": list(sk.get("construction") or []),
            "variables": sk.get("variables") or {},
            "variables_eval": sk.get("_variables_eval") or {},
            "constraints": sk.get("constraints") or [],
            "status": (sk.get("_solved") or {}).get("status"),
            "dof": (sk.get("_solved") or {}).get("dof"),
            "can_drag": (sk.get("_solved") or {}).get("can_drag"),
            "diagnosis": (sk.get("_solved") or {}).get("diagnosis"),
            "conflicts": list((sk.get("_solved") or {}).get("conflicts") or []),
            "plane": plane,
        }

    def parameter_action(self, action: str, data: dict) -> dict:
        if action == "list":
            return self.payload()
        if action == "set":
            name = str(data.get("name") or "")
            if data.get("expr") is not None:
                self.dag.set_parameter(name, expr=str(data.get("expr")))
            else:
                self.dag.set_parameter(name, value=float(data.get("value")))
            return self.payload()
        if action == "rename":
            self.dag.rename_parameter(str(data.get("old") or ""), str(data.get("new") or ""))
            return self.payload()
        if action == "delete":
            self.dag.delete_parameter(str(data.get("name") or ""))
            return self.payload()
        raise ValueError(f"unknown parameter action {action!r}")

    def sketch_action(self, action: str, data: dict) -> dict:
        skmod = _hist._sketch
        if action == "new":
            args = {"plane": dict(self.dag.plane)}
            if self.dag.plane.get("name"):
                args["plane_ref"] = self.dag.plane["name"]
            return self.apply("sketch", args)
        nid = self.dag.sketch_node_id()
        if nid is None:
            args = {"plane": dict(self.dag.plane)}
            if self.dag.plane.get("name"):
                args["plane_ref"] = self.dag.plane["name"]
            self.apply("sketch", args)
            nid = self.dag.sketch_node_id()
        sk = self.dag.current_sketch() or skmod.empty_sketch(self.dag.plane)
        construction = bool(data.get("construction"))
        replay_after = False
        if action == "line":
            skmod.add_line(
                sk,
                data.get("a") or [0, 0],
                data.get("b") or [4, 0],
                construction=construction,
            )
        elif action == "circle":
            skmod.add_circle(
                sk,
                data.get("center") or [2, 2],
                float(data.get("radius") or 2.0),
                construction=construction,
            )
        elif action == "arc":
            skmod.add_arc(
                sk,
                data.get("center") or [0, 0],
                data.get("start") or [2, 0],
                data.get("end") or [0, 2],
                radius=data.get("radius"),
                ccw=bool(data.get("ccw", True)),
                construction=construction,
            )
        elif action == "rectangle":
            skmod.add_rectangle(
                sk,
                float(data.get("x", 0.0)),
                float(data.get("y", 0.0)),
                float(data.get("w", 8.0)),
                float(data.get("h", 4.0)),
                constrained=bool(data.get("constrained", True)),
                construction=construction,
            )
        elif action == "polygon":
            skmod.add_polygon(
                sk,
                data.get("center") or [0, 0],
                float(data.get("radius") or 4.0),
                int(data.get("sides") or 6),
                constrained=bool(data.get("constrained", True)),
                construction=construction,
            )
        elif action == "spline":
            pts = data.get("points") or [[0, 2], [3, 0], [6, 2], [3, 4]]
            skmod.add_spline(sk, pts, closed=bool(data.get("closed", True)))
        elif action == "project":
            if self.dag.body is None:
                raise ValueError("project edges needs a solid body")
            edge_ids = data.get("edge_ids")
            skmod.project_edges(
                sk,
                self.dag.body,
                edge_ids=edge_ids,
                plane=sk.get("plane") or self.dag.plane,
                safe=self.dag.safe,
            )
        elif action == "construction":
            eid = data.get("id")
            if not eid:
                raise ValueError("construction needs an entity id")
            skmod.mark_construction(sk, str(eid), on=bool(data.get("on", True)))
            replay_after = True
        elif action == "variable":
            name = str(data.get("name") or "")
            if not name:
                raise ValueError("variable needs a name")
            if data.get("expr") is not None:
                skmod.set_variable(sk, name, expr=str(data.get("expr")))
            else:
                skmod.set_variable(sk, name, value=float(data.get("value")))
            replay_after = True
        elif action == "trim":
            skmod.trim_to(
                sk,
                str(data.get("target") or ""),
                str(data.get("cutter") or ""),
                keep=data.get("keep"),
            )
            replay_after = True
        elif action == "extend":
            skmod.extend_to(sk, str(data.get("target") or ""), str(data.get("to") or ""))
            replay_after = True
        elif action == "offset":
            skmod.offset_loop(sk, float(data.get("distance") or 1.0))
            replay_after = True
        elif action == "fillet":
            skmod.fillet_corner(
                sk,
                str(data.get("a") or ""),
                str(data.get("b") or ""),
                float(data.get("radius") or 1.0),
            )
            replay_after = True
        elif action == "mirror":
            entities = data.get("entities")
            if entities is not None:
                entities = [str(x) for x in entities]
            skmod.mirror_entities(sk, str(data.get("axis") or ""), entities)
            replay_after = True
        elif action == "constrain":
            kind = data.get("kind")
            extra = {
                k: data[k]
                for k in ("a", "b", "value", "var", "id")
                if k in data and data[k] is not None
            }
            skmod.add_constraint(sk, kind, **extra)
            solved = skmod.solve(sk)
            self.dag.nodes[nid].params = sk
            self.dag.nodes[nid].params["_solved"] = {
                k: solved.get(k)
                for k in ("status", "dof", "can_drag", "ok", "diagnosis", "conflicts", "residual")
            }
            if solved["status"] == "overconstrained":
                payload = self.payload()
                payload["ok"] = False
                conflicts = solved.get("conflicts") or []
                payload["error"] = solved.get("diagnosis") or (
                    "over-constrained: " + ", ".join(conflicts) if conflicts else "over-constrained"
                )
                payload["conflicts"] = conflicts
                return payload
            if any(self.dag.nodes[i].op in ("sketch_extrude", "sketch_revolve") for i in self.dag.order):
                return self.edit(nid, sk)
            return self.payload()
        elif action == "drag":
            solved = skmod.drag(sk, str(data.get("id")), float(data.get("u")), float(data.get("v")))
            self.dag.nodes[nid].params = sk
            self.dag.nodes[nid].params["_solved"] = {
                k: solved.get(k)
                for k in ("status", "dof", "can_drag", "ok", "diagnosis", "conflicts", "residual")
            }
            if not solved.get("ok"):
                payload = self.payload()
                payload["ok"] = False
                payload["error"] = solved.get("diagnosis") or "cannot drag"
                payload["conflicts"] = list(solved.get("conflicts") or [])
                return payload
            if any(self.dag.nodes[i].op in ("sketch_extrude", "sketch_revolve") for i in self.dag.order):
                return self.edit(nid, sk)
            return self.payload()
        else:
            raise ValueError(f"unknown sketch action {action!r}")
        solved = skmod.solve(sk)
        self.dag.nodes[nid].params = sk
        self.dag.nodes[nid].params["_solved"] = {
            k: solved.get(k)
            for k in ("status", "dof", "can_drag", "ok", "diagnosis", "conflicts", "residual")
        }
        if replay_after and any(
            self.dag.nodes[i].op in ("sketch_extrude", "sketch_revolve") for i in self.dag.order
        ):
            return self.edit(nid, sk)
        return self.payload()

    def fail_payload(self, exc: BaseException) -> dict:
        payload = self.payload()
        payload["ok"] = False
        payload["error"] = str(exc)
        payload["last_error"] = self.dag.last_error or str(exc)
        payload["failed_at"] = copy.deepcopy(self.dag.failed_at) if self.dag.failed_at else None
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
    if "replay-one" not in html or "collectParams" not in html:
        print("FAIL  viewport missing timeline parameter edit controls")
        return 1
    for sid in ("session-save", "session-open", "asm-arm", "asm-motion"):
        if f'id="{sid}"' not in html:
            print(f"FAIL  viewport missing polish control {sid}")
            return 1
    for sid in ("asm-multi", "asm-gears", "asm-new-part"):
        if f'id="{sid}"' not in html:
            print(f"FAIL  viewport missing assembly deepen control {sid}")
            return 1
    for sid in ("export-step", "export-stl", "export-usd"):
        if f'id="{sid}"' not in html:
            print(f"FAIL  viewport missing export control {sid}")
            return 1
    for sid in ("param-list", "param-add", "sketch-status"):
        if f'id="{sid}"' not in html:
            print(f"FAIL  viewport missing parameter/DOF control {sid}")
            return 1
    if 'data-op="sketch"' not in html or 'data-op="sketch_extrude"' not in html:
        print("FAIL  viewport missing sketch tools")
        return 1
    if 'id="sk-spline"' not in html or 'id="sk-project"' not in html:
        print("FAIL  viewport missing sketch spline/project tools")
        return 1
    for sk_id in ("sk-arc", "sk-rect", "sk-polygon", "sk-construction", "sk-variable"):
        if f'id="{sk_id}"' not in html:
            print(f"FAIL  viewport missing sketch deepen tool {sk_id}")
            return 1
    for sk_id in ("sk-trim", "sk-extend", "sk-offset", "sk-fillet", "sk-mirror"):
        if f'id="{sk_id}"' not in html:
            print(f"FAIL  viewport missing sketch edit tool {sk_id}")
            return 1
    for kind in ("concentric", "equal"):
        if f'data-constrain="{kind}"' not in html:
            print(f"FAIL  viewport missing constraint {kind}")
            return 1
    for needed in ("press_pull", "axis_x", "point_origin", "plane_points", "plane_mid", "loft", "hole", "pattern_rect", "pattern_circ"):
        if f'data-op="{needed}"' not in html:
            print(f"FAIL  viewport missing work feature {needed}")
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

    for op in CREATE_OPS + (
        "fillet",
        "chamfer",
        "shell",
        "planar_cut",
        "translate",
        "hole",
        "pattern_rect",
        "pattern_circ",
    ):
        session = Session()
        if op in MODIFY_OPS:
            session.apply("box")
        extra = {}
        if op == "pattern_circ":
            # Axis through the origin puts copies in non-overlapping quadrants.
            extra = {"count": 4, "angle_deg": 360.0, "axis_origin": [0.0, 0.0, 0.0]}
        if op == "pattern_rect":
            extra = {"count_u": 2, "count_v": 2, "spacing_u": 12.0, "spacing_v": 12.0}
        if op == "hole":
            extra = {"origin": [5.0, 5.0, 0.0], "diameter": 4.0, "depth": 10.0}
        mesh = session.apply(op, extra)
        ntri = len(mesh["indices"]) // 3
        if ntri < 1 or not mesh["manifold"]:
            print(f"FAIL  {op}: triangles={ntri} manifold={mesh['manifold']}")
            return 1
        if op == "chamfer" and abs(mesh["volume"] - 980.0) > 0.5:
            print(f"FAIL  chamfer volume {mesh['volume']} expected ~980")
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

    # Option B: edit committed params; stable semantic picks; failure stop
    session = Session()
    session.apply("box")
    session.apply("fillet", {"query": {"kind": "edge", "near": [10.0, 0.0, 5.0], "direction": [0.0, 0.0, 1.0]}, "radius": 1.0})
    session.apply(
        "press_pull",
        {
            "distance": 2.0,
            "query": {
                "kind": "face",
                "near": [10.0, 5.0, 5.0],
                "normal": [1.0, 0.0, 0.0],
                "role": "+x",
            },
        },
    )
    before_faces = session.payload()["faces"]
    grown = session.edit(session.log[0]["id"], {"length": 14.0})
    if grown["faces"] < before_faces or not grown["manifold"]:
        print(f"FAIL  upstream box edit lost fillet/press_pull faces={grown['faces']}")
        return 1
    if grown["volume"] < 1500:
        print(f"FAIL  upstream box edit volume {grown['volume']} too small")
        return 1
    # Fillet query should still be an edge query (semantic, not a pointer).
    fq = session.log[1].get("query") or {}
    if fq.get("kind") != "edge" or "near" not in fq:
        print(f"FAIL  fillet query not semantic after upstream edit {fq}")
        return 1
    pq = session.log[2].get("query") or {}
    if pq.get("role") != "+x" and (pq.get("normal") or [0])[0] <= 0:
        print(f"FAIL  press_pull face query lost +x role {pq}")
        return 1
    print("PASS  stable face/edge picks across upstream box edit")

    session = Session()
    session.apply("box")
    session.apply("chamfer", {"query": {"kind": "edge", "near": [10.0, 0.0, 5.0], "direction": [0.0, 0.0, 1.0]}, "distance": 1.0})
    ch = session.edit(session.log[0]["id"], {"length": 12.0})
    if ch["faces"] <= 6 or not ch["manifold"]:
        print(f"FAIL  chamfer not stable after box edit faces={ch['faces']}")
        return 1
    print("PASS  chamfer edge pick stable after timeline edit")

    session = Session()
    session.apply("box")
    session.apply("translate", {"offset": [5.0, 0.0, 0.0]})
    session.apply("fillet", {"query": {"kind": "edge", "near": [15.0, 0.0, 5.0], "direction": [0.0, 0.0, 1.0]}, "radius": 1.0})
    before = session.payload()
    try:
        session.edit(session.log[0]["id"], {"length": 0.0})
        print("FAIL  mid-chain failure looked like success")
        return 1
    except HistoryReplayError:
        after = session.payload()
        if abs(after["volume"] - before["volume"]) > 0.1:
            print("FAIL  failure did not keep last-good body")
            return 1
        if not session.dag.last_error:
            print("FAIL  failure missing last_error")
            return 1
        if not session.dag.failed_at or session.dag.failed_at.get("op") != "box":
            print(f"FAIL  failure did not stop at box step {session.dag.failed_at}")
            return 1
        # Params restored (last-good graph): box length still 10.
        box_len = (session.log[0].get("params") or {}).get("length")
        if abs(float(box_len) - 10.0) > 1e-6:
            print(f"FAIL  failed edit mutated committed params length={box_len}")
            return 1
    print("PASS  replay failure stops at step, keeps last-good body")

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

    session = Session()
    session.apply("box")
    pulled = session.apply(
        "press_pull",
        {"distance": 3.0, "query": {"kind": "face", "near": [10.0, 5.0, 5.0], "normal": [1.0, 0.0, 0.0]}},
    )
    if abs(pulled["volume"] - 1300.0) > 1.0 or not pulled["manifold"]:
        print(f"FAIL  press_pull vol={pulled['volume']}")
        return 1
    edited = session.edit(session.log[-1]["id"], {"distance": 5.0})
    if abs(edited["volume"] - 1500.0) > 1.0:
        print(f"FAIL  press_pull edit vol={edited['volume']}")
        return 1
    before = session.payload()
    try:
        session.edit(session.log[-1]["id"], {"distance": 0.0})
        print("FAIL  press_pull distance=0 looked like success")
        return 1
    except HistoryReplayError:
        after = session.payload()
        if abs(after["volume"] - before["volume"]) > 0.1:
            print("FAIL  failed press_pull mutated last-good body")
            return 1
    print("PASS  press_pull grow 3→5 and failed edit keeps last-good body")

    session = Session()
    session.apply("plane_mid")
    session.apply("axis_points")
    session.apply("point_xyz")
    sketched = session.apply("sketch")
    works = sketched.get("works") or {}
    if "midplane" not in (works.get("planes") or {}) or "axis-pts" not in (works.get("axes") or {}):
        print(f"FAIL  work features missing {works}")
        return 1
    if sketched["plane"].get("name") != "midplane":
        print(f"FAIL  sketch did not reference midplane {sketched['plane']}")
        return 1
    print("PASS  sketch references named midplane; axes/points persist")

    for needed in (
        "revolute",
        "slider",
        "rigid",
        "cylindrical",
        "spherical",
        "pin_slot",
        "planar",
    ):
        if f'data-asm="{needed}"' not in html:
            print(f"FAIL  viewport missing joint demo {needed}")
            return 1
    if 'data-op="chamfer"' not in html:
        print("FAIL  viewport missing chamfer")
        return 1
    session = Session()
    revolute = session.assembly_action("revolute")
    usda = (revolute.get("assembly") or {}).get("usda") or ""
    if "PhysicsRevoluteJoint" not in usda or "PhysicsDriveAPI:angular" not in usda:
        print("FAIL  revolute demo did not author UsdPhysics prims")
        return 1
    arm0 = next(p for p in revolute["assembly"]["parts"] if p["id"] == "arm")
    driven = session.assembly_action("drive", {"joint": "hinge", "start": 0, "end": 90, "steps": 2})
    arm1 = next(p for p in driven["assembly"]["parts"] if p["id"] == "arm")
    if abs(arm1["bbox"]["min"][1] - 5.0) > 0.3 or arm1["bbox"]["max"][1] < 12.0:
        print(f"FAIL  revolute drive bbox {arm1['bbox']}")
        return 1
    if abs(arm0["bbox"]["max"][0] - arm1["bbox"]["max"][0]) < 2.0:
        print("FAIL  revolute drive did not swing the arm")
        return 1
    print("PASS  revolute Drive 0→90 via Pinocchio FK")

    slider = session.assembly_action("slider")
    session.assembly_action("drive", {"joint": "rail", "start": 0, "end": 5, "steps": 2})
    block = next(p for p in session.payload()["assembly"]["parts"] if p["id"] == "slide")
    if abs(block["bbox"]["min"][0] - 14.0) > 0.3:
        print(f"FAIL  slider drive bbox {block['bbox']}")
        return 1
    print("PASS  slider Drive 0→5 via Pinocchio FK")

    rigid = session.assembly_action("rigid")
    if "PhysicsFixedJoint" not in (rigid["assembly"]["usda"] or ""):
        print("FAIL  rigid demo missing PhysicsFixedJoint")
        return 1
    print("PASS  rigid / Fusion Rigid authored as PhysicsFixedJoint")

    cyl = session.assembly_action("cylindrical")
    session.assembly.set_q("cyl", 90.0, slide=2.0)
    arm = next(p for p in session.payload()["assembly"]["parts"] if p["id"] == "arm")
    if arm["bbox"]["min"][2] < 1.5 or arm["bbox"]["max"][1] < 12.0:
        print(f"FAIL  cylindrical drive bbox {arm['bbox']}")
        return 1
    print("PASS  cylindrical (coaxial revolute+prismatic) drives")

    ball = session.assembly_action("spherical")
    usda = ball["assembly"]["usda"] or ""
    if "PhysicsSphericalJoint" not in usda:
        print("FAIL  spherical demo missing PhysicsSphericalJoint")
        return 1
    if "PhysicsDriveAPI:rotX" not in usda or "PhysicsDriveAPI:rotZ" not in usda:
        print("FAIL  spherical demo missing 3-DOF DriveAPI targets")
        return 1
    session.assembly.set_q("ball", rpy=(40.0, 0.0, 0.0))
    bx = next(p for p in session.payload()["assembly"]["parts"] if p["id"] == "arm")["bbox"]
    session.assembly.set_q("ball", rpy=(0.0, 40.0, 0.0))
    by = next(p for p in session.payload()["assembly"]["parts"] if p["id"] == "arm")["bbox"]
    session.assembly.set_q("ball", rpy=(0.0, 0.0, 40.0))
    bz = next(p for p in session.payload()["assembly"]["parts"] if p["id"] == "arm")["bbox"]
    poses = {tuple(bx["min"] + bx["max"]), tuple(by["min"] + by["max"]), tuple(bz["min"] + bz["max"])}
    if len(poses) != 3:
        print(f"FAIL  ball 3-DOF poses not distinct {bx} {by} {bz}")
        return 1
    driven = session.assembly_action(
        "drive_ball", {"joint": "ball", "start": [0, 0, 0], "end": [20, 30, 40], "steps": 2}
    )
    tgt = next(j for j in driven["assembly"]["joints"] if j["id"] == "ball")["target"]
    if not isinstance(tgt, list) or abs(tgt[2] - 40.0) > 0.5:
        print(f"FAIL  ball drive_ball target {tgt}")
        return 1
    print("PASS  ball / spherical 3-DOF Drive (rx/ry/rz) via Pinocchio FK")

    pin = session.assembly_action("pin_slot")
    usda = (pin.get("assembly") or {}).get("usda") or ""
    if "PhysicsRevoluteJoint" not in usda or "PhysicsPrismaticJoint" not in usda:
        print("FAIL  pin_slot demo missing revolute+prismatic authoring")
        return 1
    session.assembly.set_q("pinslot", 90.0, slide=3.0)
    arm = next(p for p in session.payload()["assembly"]["parts"] if p["id"] == "arm")
    if arm["bbox"]["max"][1] < 12.0:
        print(f"FAIL  pin_slot rotate bbox {arm['bbox']}")
        return 1
    print("PASS  pin_slot (rotate Z + slide X) drives")

    planar = session.assembly_action("planar")
    usda = (planar.get("assembly") or {}).get("usda") or ""
    if "PhysicsJoint" not in usda:
        print("FAIL  planar demo missing PhysicsJoint D6 authoring")
        return 1
    session.assembly.set_q("plane", 45.0, slide=2.0, slide_y=1.0)
    plate = next(p for p in session.payload()["assembly"]["parts"] if p["id"] == "plate")
    if abs(plate["bbox"]["min"][0] - 12.0) > 0.5:
        print(f"FAIL  planar slide bbox {plate['bbox']}")
        return 1
    print("PASS  planar (XY slide + Z rotate) drives")

    session = Session()
    session.apply("box")
    session.apply("sketch")
    session.sketch_action("spline", {"points": [[0, 2], [3, 0], [6, 2], [3, 4]], "closed": True})
    session.sketch_action("project", {"edge_ids": [0, 1]})
    sk = session.payload().get("sketch") or {}
    if not sk.get("splines") or not sk.get("projected"):
        print(f"FAIL  sketch spline/project missing {sk.keys()}")
        return 1
    print("PASS  sketch spline + projected edges")

    # Design-modeling v2: arc / rect / polygon / construction / equation vars
    session = Session()
    session.reset()
    skmod = _hist._sketch
    slot = skmod.default_arc_slot_sketch(session.dag.plane)
    session.apply("sketch", slot)
    extruded = session.apply("sketch_extrude", {"distance": 3.0})
    vol_arc = float(extruded.get("volume") or 0)
    if vol_arc < 20:
        print(f"FAIL  arc contour extrude vol={vol_arc}")
        return 1
    print(f"PASS  sketch arc contour extrude vol={vol_arc:.3f}")

    session = Session()
    session.reset()
    session.sketch_action("new", {})
    # Wipe default geometry by replacing node params with empty then polygon.
    nid = session.dag.sketch_node_id()
    empty = skmod.empty_sketch(session.dag.plane)
    session.dag.nodes[nid].params = empty
    session.sketch_action("polygon", {"center": [0, 0], "radius": 5.0, "sides": 6})
    session.sketch_action("rectangle", {"x": 10, "y": 0, "w": 4, "h": 3})
    skp = session.payload().get("sketch") or {}
    if len(skp.get("lines") or {}) < 10:
        print(f"FAIL  rect/polygon lines missing {skp.get('lines')}")
        return 1
    poly_ext = session.apply("sketch_extrude", {"distance": 2.0})
    if float(poly_ext.get("volume") or 0) < 5:
        print(f"FAIL  polygon/rect extrude vol={poly_ext.get('volume')}")
        return 1
    print(f"PASS  sketch polygon+rect extrude vol={poly_ext['volume']:.3f}")

    session = Session()
    session.reset()
    session.sketch_action("new", {})
    nid = session.dag.sketch_node_id()
    session.dag.nodes[nid].params = skmod.empty_sketch(session.dag.plane)
    session.sketch_action("rectangle", {"x": 0, "y": 0, "w": 8, "h": 4})
    session.sketch_action("line", {"a": [-2, -2], "b": [10, 6], "construction": True})
    session.sketch_action("circle", {"center": [4, 2], "radius": 6, "construction": True})
    skc = session.payload().get("sketch") or {}
    if len(skc.get("construction") or []) < 2:
        print(f"FAIL  construction ids missing {skc.get('construction')}")
        return 1
    c_ext = session.apply("sketch_extrude", {"distance": 4.0})
    if abs(float(c_ext.get("volume") or 0) - 128.0) > 2.0:
        print(f"FAIL  construction excluded contour vol={c_ext.get('volume')} expect ~128")
        return 1
    print("PASS  construction geometry excluded from solid contour")

    session = Session()
    session.reset()
    session.sketch_action("new", {})
    nid = session.dag.sketch_node_id()
    rect = skmod.rectangle(0, 0, 8, 4, constrained=True, plane=session.dag.plane)
    for con in rect["constraints"]:
        if con.get("id") == "c_w":
            con["var"] = "d1"
            # keep numeric seed until d1 is defined
        if con.get("id") == "c_h":
            con["var"] = "d2"
    session.dag.nodes[nid].params = rect
    session.sketch_action("variable", {"name": "d1", "value": 10.0})
    session.sketch_action("variable", {"name": "d2", "expr": "d1/2"})
    v1 = session.apply("sketch_extrude", {"distance": 4.0})
    if abs(float(v1.get("volume") or 0) - 200.0) > 2.0:
        print(f"FAIL  equation vars extrude vol={v1.get('volume')} expect 200")
        return 1
    session.sketch_action("variable", {"name": "d1", "value": 12.0})
    # Dependent sketch_extrude should replay via edit
    v2 = session.payload()
    vol2 = float(v2.get("volume") or 0)
    if abs(vol2 - 288.0) > 2.0:
        print(f"FAIL  equation var replay vol={vol2} expect 288")
        return 1
    print("PASS  equation variables update contour + dependent replay")

    # Option C: sweep variants, session save/open, multi-joint drive sequence
    session = Session()
    for preset, lo, hi in (("L", 70, 90), ("U", 40, 70), ("straight", 30, 45), ("zigzag", 60, 85), ("round_elbow", 40, 90)):
        session = Session()
        mesh = session.apply("sweep", {"preset": preset})
        vol = float(mesh.get("volume") or 0)
        if not (lo < vol < hi) or not mesh.get("manifold"):
            print(f"FAIL  sweep preset {preset} vol={vol}")
            return 1
    print("PASS  sweep path variants (L/U/straight/zigzag/round_elbow)")

    session = Session()
    session.apply("box")
    session.apply("translate", {"offset": [5.0, 0.0, 0.0]})
    saved = session.save_session("check-session.json")
    if not saved.get("session_saved") or not Path(saved["session_path"]).is_file():
        print(f"FAIL  session save {saved.get('session_path')}")
        return 1
    vol_saved = float(saved.get("volume") or 0)
    session2 = Session()
    session2.reset()
    opened = session2.open_session("check-session.json")
    if abs(float(opened.get("volume") or 0) - vol_saved) > 0.1:
        print(f"FAIL  session open vol={opened.get('volume')} expect {vol_saved}")
        return 1
    if len(opened.get("history") or []) < 2:
        print(f"FAIL  session open history {opened.get('history')}")
        return 1
    print("PASS  viewer session save/open")

    session = Session()
    seq = session.assembly_action("motion_study", {"name": "arm_reach"})
    asm = seq.get("assembly") or {}
    if asm.get("name") != "arm" or len(asm.get("joints") or []) < 2:
        print(f"FAIL  arm motion study assembly {asm}")
        return 1
    fore = next((p for p in asm.get("parts") or [] if p.get("id") == "fore"), None)
    if not fore or fore["bbox"]["min"][0] < 10:
        print(f"FAIL  arm_reach did not extend fore {fore}")
        return 1
    print("PASS  multi-joint drive sequence (arm_reach)")

    # Option D: document parameters, feature expressions, sketch DOF / conflicts
    session = Session()
    session.reset()
    session.parameter_action("set", {"name": "d1", "value": 12.0})
    session.parameter_action("set", {"name": "d2", "expr": "d1/2"})
    session.apply("box", {"length": "d1", "width": "d2", "height": 10.0})
    vol = float(session.payload().get("volume") or 0)
    if abs(vol - 720.0) > 1.0:
        print(f"FAIL  param box vol={vol} expect 720")
        return 1
    session.parameter_action("set", {"name": "d1", "value": 14.0})
    vol2 = float(session.payload().get("volume") or 0)
    if abs(vol2 - 980.0) > 1.0:
        print(f"FAIL  param replay vol={vol2} expect 980")
        return 1
    session.parameter_action("rename", {"old": "d1", "new": "len"})
    names = {r["name"] for r in session.payload().get("parameters") or []}
    if "len" not in names or "d1" in names:
        print(f"FAIL  rename params {names}")
        return 1
    session.apply("fillet", {"radius": "d2*0.2"})
    if float(session.payload().get("volume") or 0) >= vol2:
        print("FAIL  fillet expr did not shrink volume")
        return 1
    session2 = Session()
    session2.reset()
    session2.apply("box")
    session2.apply("pattern_rect", {"count_u": "2+1", "count_v": 1, "spacing_u": 12.0, "spacing_v": 12.0})
    if abs(float(session2.payload().get("volume") or 0) - 3000.0) > 1.0:
        print(f"FAIL  pattern count expr vol={session2.payload().get('volume')}")
        return 1
    print("PASS  document parameters + feature expressions")

    skmod = _hist._sketch
    bad = skmod.rectangle(0, 0, 8, 4, constrained=True)
    skmod.add_constraint(bad, "distance", a="p0", b="p1", value=3.0, id="c_bad")
    over = skmod.solve(bad)
    if over.get("status") != "overconstrained":
        print(f"FAIL  overconstrained status {over}")
        return 1
    conflicts = over.get("conflicts") or []
    if not conflicts or not over.get("diagnosis"):
        print(f"FAIL  overconstrained missing conflicts {over}")
        return 1
    if "c_bad" not in conflicts and "c_bad" not in str(over.get("diagnosis")):
        print(f"FAIL  conflict names missing c_bad in {conflicts} / {over.get('diagnosis')}")
        return 1
    free = skmod.rectangle(0, 0, 8, 4, constrained=False)
    free_out = skmod.solve(free)
    if free_out.get("dof", 0) <= 0:
        print(f"FAIL  underconstrained dof={free_out.get('dof')}")
        return 1
    print("PASS  sketch DOF + over-constrained conflict names")

    # Option G: trim/extend/offset/fillet/concentric/equal/mirror
    skmod = _hist._sketch
    session = Session()
    session.reset()
    session.sketch_action("new", {})
    nid = session.dag.sketch_node_id()
    sk = skmod.empty_sketch(session.dag.plane)
    skmod.add_line(sk, (0, 0), (4, 0), "l0")
    skmod.add_line(sk, (6, -2), (6, 2), "l1")
    session.dag.nodes[nid].params = sk
    session.sketch_action("extend", {"target": "l0", "to": "l1"})
    sk = session.dag.current_sketch()
    a, b = sk["lines"]["l0"]
    xs = [sk["points"][a][0], sk["points"][b][0]]
    if max(xs) < 5.5:
        print(f"FAIL  extend did not reach cutter xs={xs}")
        return 1
    session = Session()
    session.reset()
    session.sketch_action("new", {})
    nid = session.dag.sketch_node_id()
    sk = skmod.empty_sketch(session.dag.plane)
    skmod.add_line(sk, (0, 0), (10, 0), "l0")
    skmod.add_line(sk, (4, -2), (4, 2), "l1")
    session.dag.nodes[nid].params = sk
    session.sketch_action("trim", {"target": "l0", "cutter": "l1", "keep": [1, 0]})
    sk = session.dag.current_sketch()
    a, b = sk["lines"]["l0"]
    span = abs(sk["points"][a][0] - sk["points"][b][0])
    if span > 4.2:
        print(f"FAIL  trim span={span}")
        return 1
    session = Session()
    session.reset()
    session.sketch_action("new", {})
    nid = session.dag.sketch_node_id()
    session.dag.nodes[nid].params = skmod.rectangle(0, 0, 10, 8, constrained=True, plane=session.dag.plane)
    session.sketch_action("offset", {"distance": 2.0})
    extruded = session.apply("sketch_extrude", {"distance": 2.0})
    if abs(float(extruded.get("volume") or 0) - 336.0) > 2.0:
        print(f"FAIL  offset extrude vol={extruded.get('volume')} expect 336")
        return 1
    session = Session()
    session.reset()
    session.sketch_action("new", {})
    nid = session.dag.sketch_node_id()
    session.dag.nodes[nid].params = skmod.rectangle(0, 0, 10, 8, constrained=False, plane=session.dag.plane)
    session.sketch_action("fillet", {"a": "l0", "b": "l1", "radius": 1.5})
    fillet_ext = session.apply("sketch_extrude", {"distance": 2.0})
    if float(fillet_ext.get("volume") or 0) < 10 or float(fillet_ext.get("volume") or 0) > 160.5:
        print(f"FAIL  fillet extrude vol={fillet_ext.get('volume')}")
        return 1
    session = Session()
    session.reset()
    session.sketch_action("new", {})
    nid = session.dag.sketch_node_id()
    sk = skmod.empty_sketch(session.dag.plane)
    skmod.add_circle(sk, (0, 0), 3.0, "k0")
    skmod.add_circle(sk, (2, 1), 1.5, "k1")
    session.dag.nodes[nid].params = sk
    session.sketch_action("constrain", {"kind": "concentric", "a": "k0", "b": "k1"})
    session.sketch_action("constrain", {"kind": "equal", "a": "k0", "b": "k1"})
    session.sketch_action("constrain", {"kind": "radius", "a": "k0", "value": 4.0})
    sk = session.dag.current_sketch()
    r0 = float(sk["circles"]["k0"]["r"])
    r1 = float(sk["circles"]["k1"]["r"])
    c0 = sk["points"][sk["circles"]["k0"]["center"]]
    c1 = sk["points"][sk["circles"]["k1"]["center"]]
    if abs(r0 - 4.0) > 0.05 or abs(r1 - 4.0) > 0.05:
        print(f"FAIL  equal radii {r0} {r1}")
        return 1
    if abs(c0[0] - c1[0]) > 0.05 or abs(c0[1] - c1[1]) > 0.05:
        print(f"FAIL  concentric centers {c0} {c1}")
        return 1
    session = Session()
    session.reset()
    session.sketch_action("new", {})
    nid = session.dag.sketch_node_id()
    sk = skmod.empty_sketch(session.dag.plane)
    p0 = skmod.add_point(sk, 0, 0, "p0")
    p1 = skmod.add_point(sk, 5, 0, "p1")
    p2 = skmod.add_point(sk, 5, 4, "p2")
    p3 = skmod.add_point(sk, 0, 4, "p3")
    skmod.add_line(sk, p0, p1, "lbot")
    skmod.add_line(sk, p1, p2, "lright")
    skmod.add_line(sk, p2, p3, "ltop")
    skmod.add_line(sk, (0, -1), (0, 5), "axis", construction=True)
    session.dag.nodes[nid].params = sk
    session.sketch_action("mirror", {"axis": "axis", "entities": ["lbot", "lright", "ltop"]})
    mirrored = session.apply("sketch_extrude", {"distance": 2.0})
    if abs(float(mirrored.get("volume") or 0) - 80.0) > 1.0:
        print(f"FAIL  mirror extrude vol={mirrored.get('volume')} expect 80")
        return 1
    print("PASS  sketch edit trim/extend/offset/fillet/concentric/equal/mirror")

    # Option E: multi-component, joint limits stop Drive, motion link
    session = Session()
    multi = session.assembly_action("multi")
    asm = multi.get("assembly") or {}
    if asm.get("name") != "multi" or len(asm.get("parts") or []) < 3:
        print(f"FAIL  multi assembly {asm}")
        return 1
    lim = session.assembly_action("set_limits", {"joint": "hinge_a", "lower": -10.0, "upper": 35.0})
    driven = session.assembly_action(
        "drive", {"joint": "hinge_a", "start": 0.0, "end": 90.0, "steps": 9}
    )
    stopped = (driven.get("assembly") or {}).get("drive_stopped") or {}
    tgt = next(j for j in (driven.get("assembly") or {}).get("joints") or [] if j["id"] == "hinge_a")
    if not stopped or abs(float(tgt.get("target") or 0) - 35.0) > 0.2:
        print(f"FAIL  drive limit stop {stopped} target={tgt}")
        return 1
    print("PASS  multi-component + Drive stops at joint limit")

    session = Session()
    gears = session.assembly_action("gears")
    asm = gears.get("assembly") or {}
    if not asm.get("motion_links"):
        print(f"FAIL  gears missing motion_links {asm}")
        return 1
    linked = session.assembly_action("set_q", {"joint": "shaft_a", "value": 30.0})
    ja = next(j for j in linked["assembly"]["joints"] if j["id"] == "shaft_a")
    jb = next(j for j in linked["assembly"]["joints"] if j["id"] == "shaft_b")
    if abs(float(ja["target"]) - 30.0) > 0.1 or abs(float(jb["target"]) - (-60.0)) > 0.1:
        print(f"FAIL  motion link a={ja['target']} b={jb['target']}")
        return 1
    print("PASS  motion link gears (ratio −2)")

    session = Session()
    session.apply("box", {"length": 8.0, "width": 6.0, "height": 2.0})
    session.assembly_action("new_component", {"name": "Part2"})
    if "Part1" not in {c["name"] for c in session.payload().get("components") or []}:
        print(f"FAIL  new_component did not commit Part1 {session.payload().get('components')}")
        return 1
    session.apply("box", {"length": 5.0, "width": 2.0, "height": 2.0})
    assembled = session.assembly_action(
        "assemble_components",
        {
            "active_name": "Part2",
            "joints": [
                {
                    "id": "hinge",
                    "kind": "revolute",
                    "parent": "Part1",
                    "child": "Part2",
                    "origin": [8.0, 3.0, 1.0],
                    "axis": [0.0, 0.0, 1.0],
                    "lower": -45.0,
                    "upper": 45.0,
                }
            ],
        },
    )
    asm = assembled.get("assembly") or {}
    if len(asm.get("parts") or []) < 2 or len(asm.get("joints") or []) < 1:
        print(f"FAIL  assemble_components {asm}")
        return 1
    print("PASS  multi-component commit + assemble_components")

    # Option F: STEP/STL OCCT round-trip + USD stage with UsdPhysics
    session = Session()
    session.apply("box")
    step = session.export_action("step", "check-box.step")
    ex = step.get("export") or {}
    if not ex.get("roundtrip_ok") or abs(float(ex.get("volume_delta", 1))) > 0.1:
        print(f"FAIL  STEP export round-trip {ex}")
        return 1
    stl = session.export_action("stl", "check-box.stl")
    ex = stl.get("export") or {}
    if not ex.get("roundtrip_ok") or abs(float(ex.get("volume_delta", 1))) > 0.1:
        print(f"FAIL  STL export round-trip {ex}")
        return 1
    session.assembly_action("revolute")
    usd = session.export_action("usd", "check-revolute.usda")
    ex = usd.get("export") or {}
    if not ex.get("has_physics_joint") or not ex.get("reopened"):
        print(f"FAIL  USD export {ex}")
        return 1
    text = Path(ex["path"]).read_text(encoding="utf-8")
    if "PhysicsRevoluteJoint" not in text:
        print("FAIL  USD file missing PhysicsRevoluteJoint")
        return 1
    print("PASS  STEP/STL OCCT round-trip + USD UsdPhysics export")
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
                    "works": list(WORK_OPS),
                    "joints": list(_joints.FUSION_AUTHORED),
                    "demos": list(_joints.DEMOS),
                    "motion_studies": list(_joints.MOTION_STUDIES),
                    "sweep_presets": ["L", "U", "straight", "zigzag", "round_elbow"],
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
            if parsed.path == "/api/session/save":
                self._json(200, SESSION.save_session(data.get("path")))
                return
            if parsed.path == "/api/session/open":
                self._json(
                    200,
                    SESSION.open_session(data.get("path"), data.get("session")),
                )
                return
            if parsed.path == "/api/export":
                self._json(
                    200,
                    SESSION.export_action(
                        str(data.get("format") or data.get("fmt") or ""),
                        data.get("path"),
                        roundtrip=bool(data.get("roundtrip", True)),
                    ),
                )
                return
            if parsed.path == "/api/parameters":
                result = SESSION.parameter_action(str(data.get("action") or "list"), data)
                if result.get("ok") is False:
                    self._json(400, result)
                    return
                self._json(200, result)
                return
            if parsed.path == "/api/sketch":
                result = SESSION.sketch_action(str(data.get("action") or ""), data)
                if result.get("ok") is False:
                    self._json(400, result)
                    return
                self._json(200, result)
                return
            if parsed.path == "/api/assembly":
                result = SESSION.assembly_action(str(data.get("action") or ""), data)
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
    print(f"CAD viewport (safe.py only): {url}")
    if not args.no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
