#!/usr/bin/env python3
"""Phase 5 joint-driven motion.

UsdPhysics prims are the file truth. Pinocchio open-chain FK writes
component Xforms. Solids still come from scripts/phase0/safe.py.

Drive sweeps a generalized coordinate (Fusion Drive Joint), not a
PhysX spring. Closed loops are refused (open-chain only). No contact,
collision response, or FEA.
"""

from __future__ import annotations

import copy
import importlib.util
import math
import os
import tempfile
from functools import wraps
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import pinocchio as pin
from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics

SAFE_PATH = Path(__file__).resolve().parent.parent / "phase0" / "safe.py"

FUSION_DRIVEN = ("rigid", "revolute", "slider", "cylindrical", "pin_slot", "planar", "ball")
FUSION_AUTHORED = FUSION_DRIVEN
# Internal Pinocchio / UsdPhysics kinds (Fusion names map in snapshot).
JOINT_KINDS = (
    "fixed",
    "revolute",
    "prismatic",
    "spherical",
    "cylindrical",
    "pin_slot",
    "planar",
)
DEG = math.pi / 180.0
MAX_DRIVE_STEPS = 100
FUSION_NAME = {
    "fixed": "Rigid",
    "revolute": "Revolute",
    "prismatic": "Slider",
    "cylindrical": "Cylindrical",
    "spherical": "Ball",
    "pin_slot": "Pin-Slot",
    "planar": "Planar",
}


class JointError(RuntimeError):
    """Assembly graph or drive failed. Not a kernel assert."""


def _transactional_mutation(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        if self._mutation_depth:
            return method(self, *args, **kwargs)
        state = self._capture_mutation_state()
        self._mutation_depth += 1
        try:
            return method(self, *args, **kwargs)
        except Exception:
            self._restore_mutation_state(state)
            raise
        finally:
            self._mutation_depth -= 1
    return wrapped


def _finite_number(value, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise JointError(f"{label} must be a number")
    try:
        result = float(value)
    except (OverflowError, ValueError) as exc:
        raise JointError(f"{label} must be finite") from exc
    if not math.isfinite(result):
        raise JointError(f"{label} must be finite")
    return result


def _finite_vector(value, length: int, label: str) -> list[float]:
    if not isinstance(value, (list, tuple, np.ndarray)) or len(value) != length:
        raise JointError(f"{label} must contain {length} numbers")
    return [_finite_number(item, label) for item in value]


def _load_safe():
    spec = importlib.util.spec_from_file_location("phase0_safe", SAFE_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {SAFE_PATH}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_safe = _load_safe()


def _unit(v) -> np.ndarray:
    a = np.array(v, dtype=float)
    n = np.linalg.norm(a)
    if n < 1e-12:
        raise JointError("zero-length axis")
    return a / n


def _validate_exported_usd(path: Path) -> Usd.Stage:
    stage = Usd.Stage.Open(str(path))
    if stage is None:
        raise JointError(f"USD stage failed validation: {path}")
    return stage


def _arbitrary_x(z: np.ndarray) -> np.ndarray:
    if abs(z[2]) < 0.9:
        return _unit((-z[1], z[0], 0.0))
    return _unit((z[2], 0.0, -z[0]))


def axis_frame(origin, axis) -> pin.SE3:
    z = _unit(axis)
    x = _arbitrary_x(z)
    y = np.cross(z, x)
    rot = np.column_stack((x, y, z))
    return pin.SE3(rot, np.array(origin, dtype=float))


def _gf_quaternion(rotation: np.ndarray) -> Gf.Quatf:
    coefficients = pin.Quaternion(np.asarray(rotation, dtype=float)).coeffs()
    return Gf.Quatf(
        float(coefficients[3]),
        Gf.Vec3f(float(coefficients[0]), float(coefficients[1]), float(coefficients[2])),
    )


def se3_to_list(m: pin.SE3) -> list[list[float]]:
    t = np.eye(4)
    t[:3, :3] = m.rotation
    t[:3, 3] = m.translation
    return t.tolist()


def transform_points(positions: list[float], matrix: np.ndarray) -> list[float]:
    out: list[float] = []
    for i in range(0, len(positions), 3):
        p = matrix @ np.array([positions[i], positions[i + 1], positions[i + 2], 1.0])
        out.extend((float(p[0]), float(p[1]), float(p[2])))
    return out


def _mesh_bbox(positions: list[float]) -> dict:
    if len(positions) < 3:
        return {"min": [0.0, 0.0, 0.0], "max": [1.0, 1.0, 1.0]}
    xs, ys, zs = positions[0::3], positions[1::3], positions[2::3]
    return {
        "min": [min(xs), min(ys), min(zs)],
        "max": [max(xs), max(ys), max(zs)],
    }


class Part:
    def __init__(self, pid: str, mesh: dict, local_from_joint: pin.SE3 | None = None):
        self.id = pid
        self.mesh = mesh
        self.local_from_joint = local_from_joint or pin.SE3.Identity()
        self.xform = pin.SE3.Identity()


class Joint:
    def __init__(
        self,
        jid: str,
        kind: str,
        parent: str,
        child: str,
        origin=(0.0, 0.0, 0.0),
        axis=(0.0, 0.0, 1.0),
        lower: float | None = None,
        upper: float | None = None,
        drive: str | None = None,
    ):
        if kind not in JOINT_KINDS:
            raise JointError(f"unknown joint kind {kind!r}")
        origin = _finite_vector(origin, 3, "joint origin")
        axis = _finite_vector(axis, 3, "joint axis")
        axis_norm = float(np.linalg.norm(np.asarray(axis, dtype=float)))
        if not math.isfinite(axis_norm) or axis_norm < 1e-12:
            raise JointError("joint axis must be non-zero")
        lower = None if lower is None else _finite_number(lower, "joint lower limit")
        upper = None if upper is None else _finite_number(upper, "joint upper limit")
        if lower is not None and upper is not None and lower > upper:
            raise JointError("joint lower limit must not exceed upper limit")
        self.id = jid
        self.kind = kind
        self.parent = parent
        self.child = child
        self.origin = tuple(origin)
        self.axis = tuple(axis)
        self.lower = lower
        self.upper = upper
        if drive:
            self.drive = drive
        elif kind == "spherical":
            self.drive = "angular3"
        elif kind in ("revolute", "cylindrical", "pin_slot", "planar"):
            self.drive = "angular"
        else:
            self.drive = "linear"
        # Ball stores three RPY drive angles (deg); others store one scalar.
        self.target: float | list[float] = [0.0, 0.0, 0.0] if kind == "spherical" else 0.0
        self.slide_target = 0.0
        self.slide_y_target = 0.0
        self.q_index: int | None = None
        self.slide_index: int | None = None
        self.slide_y_index: int | None = None
        self.nq = 0


class Assembly:
    """Open-chain assembly. UsdPhysics author + Pinocchio FK."""

    def __init__(self, name: str = "assembly"):
        self.name = name
        self.parts: dict[str, Part] = {}
        self.joints: dict[str, Joint] = {}
        self.joint_origins: dict[str, list[float]] = {}
        self.order: list[str] = []
        self.root: str | None = None
        self.model: pin.Model | None = None
        self.data: pin.Data | None = None
        self.q = np.zeros(0)
        self.stage: Usd.Stage | None = None
        self.backend = "pinocchio"
        # Motion links: driven_q ≈ driver_q * ratio (+ optional offset). Open-chain only.
        self.motion_links: list[dict[str, Any]] = []
        self.last_drive_stopped: dict | None = None
        self._mutation_depth = 0

    def _capture_mutation_state(self) -> dict:
        return {
            "model": self.model,
            "data": self.data,
            "q": self.q.copy(),
            "joint_state": {
                jid: (
                    copy_joint_target(joint.target), joint.slide_target, joint.slide_y_target,
                    joint.q_index, joint.slide_index, joint.slide_y_index, joint.nq,
                )
                for jid, joint in self.joints.items()
            },
            "poses": {pid: part.xform for pid, part in self.parts.items()},
            "last_drive_stopped": copy.deepcopy(self.last_drive_stopped),
            "stage": self.stage,
            "stage_text": self.stage.GetRootLayer().ExportToString() if self.stage is not None else None,
        }

    def _restore_mutation_state(self, state: dict) -> None:
        self.model = state["model"]
        self.data = state["data"]
        self.q = state["q"].copy()
        for jid, values in state["joint_state"].items():
            joint = self.joints[jid]
            (joint.target, joint.slide_target, joint.slide_y_target,
             joint.q_index, joint.slide_index, joint.slide_y_index, joint.nq) = values
        self.last_drive_stopped = copy.deepcopy(state["last_drive_stopped"])
        self.stage = state["stage"]
        try:
            if self.model is not None and self.data is not None:
                self.fk()
        finally:
            self.stage = state["stage"]
            for pid, transform in state["poses"].items():
                self.parts[pid].xform = transform
            if self.stage is not None and not self.stage.GetRootLayer().ImportFromString(state["stage_text"]):
                raise JointError("could not restore authored USD after failed joint mutation")

    def add_part(self, pid: str, body=None, mesh: dict | None = None, local_from_joint=None) -> Part:
        if pid in self.parts:
            raise JointError(f"duplicate part {pid}")
        if mesh is None:
            if body is None:
                body = _safe.box((0.0, 0.0, 0.0), 10.0, 10.0, 2.0)
            mesh = _safe.tessellate(body)
        part = Part(pid, mesh, local_from_joint)
        self.parts[pid] = part
        if self.root is None:
            self.root = pid
        return part

    def add_joint_origin(self, ident: str, xyz) -> None:
        if not isinstance(ident, str) or not ident or len(ident) > 100:
            raise JointError("joint origin ID must contain 1–100 characters")
        if ident in self.joint_origins:
            raise JointError(f"duplicate joint origin {ident}")
        self.joint_origins[ident] = _finite_vector(xyz, 3, "joint origin")

    def add_joint(self, jid: str, kind: str, parent: str, child: str, **kwargs) -> Joint:
        if jid in self.joints:
            raise JointError(f"duplicate joint {jid}")
        if parent not in self.parts or child not in self.parts:
            raise JointError(f"joint {jid} references a missing part")
        if parent == child:
            raise JointError("joint cannot connect a part to itself")
        if self._creates_cycle(parent, child):
            raise JointError("open-chain only: joint would close a loop")
        joint = Joint(jid, kind, parent, child, **kwargs)
        self.joints[jid] = joint
        self.order.append(jid)
        return joint

    def validate(self) -> None:
        if not self.parts:
            raise JointError("assembly has no parts")
        if self.root not in self.parts:
            raise JointError("assembly root is missing")
        parents: dict[str, str] = {}
        for joint in self.joints.values():
            if joint.parent not in self.parts or joint.child not in self.parts:
                raise JointError(f"joint {joint.id} references a missing part")
            if joint.child == self.root:
                raise JointError("grounded root cannot have a parent joint")
            if joint.child in parents:
                raise JointError(f"part {joint.child!r} has more than one parent joint")
            parents[joint.child] = joint.parent
        for pid in self.parts:
            seen: set[str] = set()
            current = pid
            while current != self.root:
                if current in seen:
                    raise JointError("assembly joint graph contains a cycle")
                seen.add(current)
                current = parents.get(current)
                if current is None:
                    raise JointError(f"part {pid!r} is disconnected from the grounded root")

    def _parent_of(self, pid: str) -> str | None:
        for joint in self.joints.values():
            if joint.child == pid:
                return joint.parent
        return None

    def _creates_cycle(self, parent: str, child: str) -> bool:
        if self._parent_of(child) is not None:
            return True
        walk = parent
        seen: set[str] = set()
        while walk is not None:
            if walk == child or walk in seen:
                return True
            seen.add(walk)
            walk = self._parent_of(walk)
        return False

    def _children(self, pid: str) -> list[Joint]:
        return [self.joints[jid] for jid in self.order if self.joints[jid].parent == pid]

    def build(self) -> None:
        self.validate()
        self.model = pin.Model()
        self.model.name = self.name
        self.q = np.zeros(0)
        frame_of = {self.root: 0}
        rest_joint_world = {self.root: pin.SE3.Identity()}
        stack = [self.root]
        while stack:
            pid = stack.pop()
            parent_frame = frame_of[pid]
            for joint in self._children(pid):
                world_joint = axis_frame(joint.origin, joint.axis)
                placement = rest_joint_world[pid].inverse() * world_joint
                jname = joint.id
                if joint.kind == "fixed":
                    jid = self.model.addJoint(parent_frame, pin.JointModelRZ(), placement, jname)
                    joint.q_index = int(self.model.joints[jid].idx_q)
                    joint.nq = 0
                elif joint.kind == "revolute":
                    jid = self.model.addJoint(parent_frame, pin.JointModelRZ(), placement, jname)
                    joint.q_index = int(self.model.joints[jid].idx_q)
                    joint.nq = 1
                elif joint.kind == "prismatic":
                    jid = self.model.addJoint(parent_frame, pin.JointModelPZ(), placement, jname)
                    joint.q_index = int(self.model.joints[jid].idx_q)
                    joint.nq = 1
                elif joint.kind == "cylindrical":
                    jid = self.model.addJoint(parent_frame, pin.JointModelRZ(), placement, jname + "_rev")
                    joint.q_index = int(self.model.joints[jid].idx_q)
                    sid = self.model.addJoint(jid, pin.JointModelPZ(), pin.SE3.Identity(), jname + "_slide")
                    joint.slide_index = int(self.model.joints[sid].idx_q)
                    joint.nq = 2
                    jid = sid
                elif joint.kind == "pin_slot":
                    # Fusion Pin-Slot: rotate about one axis, slide about a
                    # different (perpendicular) axis — not coaxial Cylindrical.
                    # Frame Z = rotate; composed PX = slide in frame X.
                    jid = self.model.addJoint(
                        parent_frame, pin.JointModelRZ(), placement, jname + "_rev"
                    )
                    joint.q_index = int(self.model.joints[jid].idx_q)
                    sid = self.model.addJoint(
                        jid, pin.JointModelPX(), pin.SE3.Identity(), jname + "_slide"
                    )
                    joint.slide_index = int(self.model.joints[sid].idx_q)
                    joint.nq = 2
                    jid = sid
                elif joint.kind == "planar":
                    # Fusion Planar: 2 translations in plane + 1 rotation about
                    # plane normal. Pinocchio stores q as [x, y, cos(theta), sin(theta)].
                    jid = self.model.addJoint(
                        parent_frame, pin.JointModelPlanar(), placement, jname
                    )
                    joint.q_index = int(self.model.joints[jid].idx_q)
                    joint.slide_index = joint.q_index  # x
                    joint.slide_y_index = joint.q_index + 1  # y
                    joint.nq = int(self.model.joints[jid].nq)
                elif joint.kind == "spherical":
                    jid = self.model.addJoint(parent_frame, pin.JointModelSpherical(), placement, jname)
                    joint.q_index = int(self.model.joints[jid].idx_q)
                    joint.nq = 4
                else:
                    raise JointError(f"unsupported kind {joint.kind}")
                self.model.appendBodyToJoint(jid, pin.Inertia.Identity(), pin.SE3.Identity())
                frame_of[joint.child] = jid
                rest_joint_world[joint.child] = world_joint
                stack.append(joint.child)
        self.data = self.model.createData()
        self.q = pin.neutral(self.model)
        for joint in self.joints.values():
            if joint.kind == "fixed" and joint.q_index is not None:
                self.q[joint.q_index] = 0.0
        self.fk()
        self.author_usd()

    def definition(self) -> dict:
        definition = {
            **({"joint_origins": [{"id": ident, "xyz": list(xyz)} for ident, xyz in self.joint_origins.items()]}
               if self.joint_origins else {}),
            "name": self.name,
            "root": self.root,
            "parts": [
                {
                    "id": pid,
                    "local_from_joint": se3_to_list(part.local_from_joint),
                }
                for pid, part in self.parts.items()
            ],
            "joints": [
                {
                    "id": joint.id,
                    "kind": joint.kind,
                    "parent": joint.parent,
                    "child": joint.child,
                    "origin": list(joint.origin),
                    "axis": list(joint.axis),
                    "lower": joint.lower,
                    "upper": joint.upper,
                    "target": copy_joint_target(joint.target),
                    "slide": float(joint.slide_target),
                    "slide_y": float(joint.slide_y_target),
                }
                for joint in (self.joints[jid] for jid in self.order)
            ],
        }
        if self.motion_links:
            definition["motion_links"] = copy.deepcopy(self.motion_links)
        return definition

    def fk(self) -> None:
        if self.model is None or self.data is None:
            self.build()
            return
        pin.forwardKinematics(self.model, self.data, self.q)
        if self.root:
            self.parts[self.root].xform = pin.SE3.Identity()
        for joint in self.joints.values():
            if joint.kind in ("cylindrical", "pin_slot"):
                jid = self.model.getJointId(joint.id + "_slide")
            else:
                jid = self.model.getJointId(joint.id)
            world_joint = self.data.oMi[jid]
            self.parts[joint.child].xform = world_joint * self.parts[joint.child].local_from_joint
        self._write_xforms()

    def set_limits(self, jid: str, lower: float | None = None, upper: float | None = None) -> dict:
        joint = self.joints.get(jid)
        if joint is None:
            raise JointError(f"unknown joint {jid!r}")
        if joint.kind == "fixed":
            raise JointError("rigid joint has no limits")
        new_lower = joint.lower if lower is None else _finite_number(lower, "joint lower limit")
        new_upper = joint.upper if upper is None else _finite_number(upper, "joint upper limit")
        if new_lower is not None and new_upper is not None and new_lower > new_upper:
            raise JointError(f"joint {jid} lower > upper")
        old = joint.lower, joint.upper
        joint.lower, joint.upper = new_lower, new_upper
        try:
            value = joint.target if not isinstance(joint.target, list) else 0.0
            return self.set_q(jid, float(value), apply_links=False)
        except Exception:
            joint.lower, joint.upper = old
            raise

    def joint_limits(self, jid: str) -> tuple[float | None, float | None]:
        joint = self.joints.get(jid)
        if joint is None:
            raise JointError(f"unknown joint {jid!r}")
        return joint.lower, joint.upper

    def clamp_drive_value(self, jid: str, value: float) -> tuple[float, bool]:
        joint = self.joints.get(jid)
        if joint is None:
            raise JointError(f"unknown joint {jid!r}")
        v = _finite_number(value, "drive coordinate")
        original = v
        if joint.lower is not None:
            v = max(v, float(joint.lower))
        if joint.upper is not None:
            v = min(v, float(joint.upper))
        return v, v != original

    def add_motion_link(self, driver: str, driven: str, ratio: float = 1.0, *, offset: float = 0.0) -> dict:
        if driver not in self.joints or driven not in self.joints:
            raise JointError("motion link needs existing driver and driven joints")
        if driver == driven or self.joints[driver].kind in ("fixed", "spherical") or self.joints[driven].kind in ("fixed", "spherical"):
            raise JointError("motion link needs distinct non-rigid scalar joints")
        ratio = _finite_number(ratio, "motion-link ratio")
        offset = _finite_number(offset, "motion-link offset")
        if any(link["driven"] == driven for link in self.motion_links):
            raise JointError(f"joint {driven!r} already has a motion link")
        links = [*self.motion_links, {"driver": driver, "driven": driven, "ratio": ratio, "offset": offset}]
        graph = {}
        for link in links:
            graph.setdefault(link["driver"], []).append(link["driven"])
        def reaches(start, target, seen=None):
            seen = set() if seen is None else seen
            if start == target:
                return True
            if start in seen:
                return False
            seen.add(start)
            return any(reaches(child, target, seen) for child in graph.get(start, ()))
        if reaches(driven, driver):
            raise JointError("motion link would cycle")
        self.motion_links = links
        return dict(links[-1])

    def _apply_motion_links(self, source_jid: str, visiting: set[str] | None = None) -> None:
        visiting = set() if visiting is None else visiting
        if source_jid in visiting:
            return
        visiting.add(source_jid)
        source = self.joints[source_jid]
        if isinstance(source.target, list):
            return
        for link in self.motion_links:
            if link["driver"] != source_jid or link["driven"] in visiting:
                continue
            value = float(source.target) * float(link["ratio"]) + float(link["offset"])
            self.set_q(link["driven"], value, apply_links=False)
            self._apply_motion_links(link["driven"], visiting)

    def poses_at(self, jid: str, value: float) -> dict[str, pin.SE3]:
        """Evaluate part poses for one bounded scalar joint value without mutation."""
        if not isinstance(jid, str) or not jid:
            raise JointError(f"unknown joint {jid!r}")
        joint = self.joints.get(jid)
        if joint is None:
            raise JointError(f"unknown joint {jid!r}")
        if joint.kind not in ("prismatic", "revolute"):
            raise JointError("pose sampling supports only prismatic and revolute joints")
        coordinate = _finite_number(value, "sampled joint value")
        if joint.lower is None or joint.upper is None:
            raise JointError("sampled joint requires finite lower and upper limits")
        if coordinate < joint.lower or coordinate > joint.upper:
            raise JointError("sampled joint value is outside its authored limits")
        if self.model is None or self.q.size != self.model.nq or joint.q_index is None:
            raise JointError("assembly must be built before pose sampling")

        q = self.q.copy()
        q[joint.q_index] = coordinate * DEG if joint.kind == "revolute" else coordinate
        data = self.model.createData()
        pin.forwardKinematics(self.model, data, q)
        poses = {self.root: pin.SE3.Identity()} if self.root is not None else {}
        for part_joint in self.joints.values():
            model_joint_id = (
                self.model.getJointId(part_joint.id + "_slide")
                if part_joint.kind in ("cylindrical", "pin_slot")
                else self.model.getJointId(part_joint.id)
            )
            poses[part_joint.child] = data.oMi[model_joint_id] * self.parts[part_joint.child].local_from_joint
        if set(poses) != set(self.parts):
            raise JointError("sampled forward kinematics did not resolve every part pose")
        return poses

    @_transactional_mutation
    def set_q(
        self,
        jid: str,
        value: float | None = None,
        *,
        slide: float | None = None,
        slide_y: float | None = None,
        rx: float | None = None,
        ry: float | None = None,
        rz: float | None = None,
        rpy: Sequence[float] | None = None,
        apply_links: bool = True,
    ) -> dict:
        if not isinstance(jid, str) or not jid:
            raise JointError(f"unknown joint {jid!r}")
        joint = self.joints.get(jid)
        if joint is None:
            raise JointError(f"unknown joint {jid!r}")
        supplied = {
            name: raw
            for name, raw in (
                ("value", value),
                ("slide", slide),
                ("slide_y", slide_y),
                ("rx", rx),
                ("ry", ry),
                ("rz", rz),
                ("rpy", rpy),
            )
            if raw is not None
        }
        if joint.kind == "fixed":
            raise JointError("rigid joint has no drive DOF")
        supported = {
            "revolute": {"value"},
            "prismatic": {"value"},
            "cylindrical": {"value", "slide"},
            "pin_slot": {"value", "slide"},
            "planar": {"value", "slide", "slide_y"},
            "spherical": {"value", "rx", "ry", "rz", "rpy"},
        }[joint.kind]
        unsupported = set(supplied) - supported
        if unsupported:
            raise JointError(
                f"{joint.kind} joint does not support coordinate(s): {', '.join(sorted(unsupported))}"
            )
        if not supplied:
            raise JointError(f"{joint.kind} set_q requires at least one coordinate")
        if joint.kind == "spherical":
            if "rpy" in supplied and len(supplied) != 1:
                raise JointError("Ball set_q accepts either an RPY triple or individual coordinates")
            if "value" in supplied and len(supplied) != 1:
                raise JointError("Ball value is the legacy RZ coordinate and cannot be combined")
        elif joint.kind in ("revolute", "prismatic") and "value" not in supplied:
            raise JointError(f"{joint.kind} set_q needs value")

        value = None if value is None else _finite_number(value, "joint target")
        slide = None if slide is None else _finite_number(slide, "joint slide target")
        slide_y = None if slide_y is None else _finite_number(slide_y, "joint slide-y target")
        rx = None if rx is None else _finite_number(rx, "joint rx target")
        ry = None if ry is None else _finite_number(ry, "joint ry target")
        rz = None if rz is None else _finite_number(rz, "joint rz target")
        rpy = None if rpy is None else _finite_vector(rpy, 3, "joint RPY target")
        if self.model is None:
            self.build()
        if joint.kind in ("revolute", "cylindrical", "pin_slot"):
            if value is not None:
                lo = -math.pi if joint.lower is None else float(joint.lower) * DEG
                hi = math.pi if joint.upper is None else float(joint.upper) * DEG
                rad = max(lo, min(hi, float(value) * DEG))
                self.q[joint.q_index] = rad
                joint.target = rad / DEG
            if (
                joint.kind in ("cylindrical", "pin_slot")
                and slide is not None
                and joint.slide_index is not None
            ):
                self.q[joint.slide_index] = float(slide)
                joint.slide_target = float(slide)
        elif joint.kind == "planar":
            if value is not None:
                lo = -math.pi if joint.lower is None else float(joint.lower) * DEG
                hi = math.pi if joint.upper is None else float(joint.upper) * DEG
                rad = max(lo, min(hi, float(value) * DEG))
                self.q[joint.q_index + 2] = math.cos(rad)
                self.q[joint.q_index + 3] = math.sin(rad)
                joint.target = rad / DEG
            if slide is not None and joint.slide_index is not None:
                self.q[joint.slide_index] = float(slide)
                joint.slide_target = float(slide)
            if slide_y is not None and joint.slide_y_index is not None:
                self.q[joint.slide_y_index] = float(slide_y)
                joint.slide_y_target = float(slide_y)
        elif joint.kind == "prismatic":
            lo = -1e6 if joint.lower is None else float(joint.lower)
            hi = 1e6 if joint.upper is None else float(joint.upper)
            qv = max(lo, min(hi, float(value)))
            self.q[joint.q_index] = qv
            joint.target = qv
        elif joint.kind == "spherical":
            # Full 3-DOF: RPY (deg) about the joint local frame → Pinocchio quaternion.
            if rpy is not None:
                angles = rpy
            else:
                cur = list(joint.target) if isinstance(joint.target, list) else [0.0, 0.0, 0.0]
                if value is not None:
                    cur[2] = value
                if rx is not None:
                    cur[0] = rx
                if ry is not None:
                    cur[1] = ry
                if rz is not None:
                    cur[2] = rz
                angles = cur
            rad = np.array(angles, dtype=float) * DEG
            rot = pin.rpy.rpyToMatrix(rad)
            quat = pin.Quaternion(rot)
            self.q[joint.q_index : joint.q_index + 4] = quat.coeffs()
            joint.target = [float(angles[0]), float(angles[1]), float(angles[2])]
        self._write_drive_target(joint)
        if apply_links:
            self._apply_motion_links(jid)
        self.fk()
        return self.snapshot()

    @_transactional_mutation
    def drive(
        self,
        jid: str,
        start: float | Sequence[float] = 0.0,
        end: float | Sequence[float] = 90.0,
        steps: int = 12,
        *,
        axis: str | None = None,
        slide: float | None = None,
        slide_y: float | None = None,
    ) -> list[dict]:
        """Sweep one coordinate, or all three Ball RPY coordinates."""
        if isinstance(steps, bool) or not isinstance(steps, int) or not 1 <= steps <= MAX_DRIVE_STEPS:
            raise JointError(f"drive steps must be an integer from 1 to {MAX_DRIVE_STEPS}")
        if not isinstance(jid, str) or not jid:
            raise JointError(f"unknown joint {jid!r}")
        joint = self.joints.get(jid)
        if joint is None:
            raise JointError(f"unknown joint {jid!r}")
        if joint.kind == "fixed":
            raise JointError("rigid joint has no drive DOF")
        if slide is not None and joint.kind not in ("cylindrical", "pin_slot", "planar"):
            raise JointError(f"{joint.kind} drive does not support a slide coordinate")
        if slide_y is not None and joint.kind != "planar":
            raise JointError(f"{joint.kind} drive does not support a slide-y coordinate")
        slide = None if slide is None else _finite_number(slide, "joint slide target")
        slide_y = None if slide_y is None else _finite_number(slide_y, "joint slide-y target")
        vector_start = isinstance(start, (list, tuple, np.ndarray))
        vector_end = isinstance(end, (list, tuple, np.ndarray))
        if vector_start != vector_end:
            raise JointError("drive start and end must both be scalars or both be triples")
        if vector_start:
            start = _finite_vector(start, 3, "drive start")
            end = _finite_vector(end, 3, "drive end")
            if joint.kind != "spherical":
                raise JointError("only Ball joints accept RPY drive triples")
        else:
            start = _finite_number(start, "drive start")
            end = _finite_number(end, "drive end")
        if vector_start:
            if axis is not None:
                raise JointError("Ball RPY-vector drive cannot also select an axis")
            coordinate = None
        else:
            if axis is not None and not isinstance(axis, str):
                raise JointError("drive coordinate must be a string")
            aliases = {"x": "rx", "y": "ry", "z": "rz"}
            coordinate = aliases.get(axis.lower(), axis.lower()) if axis is not None else None
            supported = {
                "revolute": {"angle"},
                "prismatic": {"distance"},
                "cylindrical": {"angle", "slide"},
                "pin_slot": {"angle", "slide"},
                "planar": {"angle", "slide", "slide_x", "slide_y"},
                "spherical": {"rx", "ry", "rz"},
            }[joint.kind]
            if coordinate is None:
                coordinate = "distance" if joint.kind == "prismatic" else (
                    "rz" if joint.kind == "spherical" else "angle"
                )
            if coordinate not in supported:
                raise JointError(
                    f"{joint.kind} drive does not support coordinate {coordinate!r}"
                )
            if joint.kind != "spherical" and coordinate in ("rx", "ry", "rz"):
                raise JointError(f"{joint.kind} drive does not support Ball coordinates")
        if self.model is None:
            self.build()
        frames = []
        self.last_drive_stopped = None
        if joint.kind == "spherical":
            if vector_start:
                s = start
                e = end
                for i in range(steps + 1):
                    t = i / steps
                    rpy = [s[k] + (e[k] - s[k]) * t for k in range(3)]
                    frames.append(self.set_q(jid, rpy=rpy))
                return frames
        parameter = {
            "angle": "value",
            "distance": "value",
            "slide": "slide",
            "slide_x": "slide",
            "slide_y": "slide_y",
            "rx": "rx",
            "ry": "ry",
            "rz": "rz",
        }.get(coordinate)
        if parameter is None:
            raise JointError("unsupported drive coordinate")
        if parameter == "slide" and slide is not None:
            raise JointError("drive cannot vary and fix the slide coordinate at once")
        if parameter == "slide_y" and slide_y is not None:
            raise JointError("drive cannot vary and fix the slide-y coordinate at once")
        for i in range(steps + 1):
            t = i / steps
            coordinate_value = start + (end - start) * t
            clamped, hit = self.clamp_drive_value(jid, coordinate_value)
            coordinates = {parameter: clamped}
            if slide is not None and parameter != "slide":
                coordinates["slide"] = slide
            if slide_y is not None and parameter != "slide_y":
                coordinates["slide_y"] = slide_y
            frames.append(self.set_q(jid, **coordinates))
            if hit and abs(clamped - float(end)) > 1e-9:
                self.last_drive_stopped = {"joint": jid, "at": clamped, "requested_end": float(end), "lower": joint.lower, "upper": joint.upper, "step": i}
                frames[-1]["stopped_at_limit"] = True
                frames[-1]["drive_stopped"] = dict(self.last_drive_stopped)
                break
        return frames

    @_transactional_mutation
    def drive_sequence(self, steps: Sequence[dict], *, collect: bool = True) -> list[dict]:
        if not isinstance(steps, (list, tuple)) or not steps:
            raise JointError("drive_sequence needs at least one step")
        normalized = []
        for index, step in enumerate(steps):
            if not isinstance(step, dict):
                raise JointError(f"drive_sequence step {index} must be an object")
            jid = step.get("joint")
            if not isinstance(jid, str) or jid not in self.joints:
                raise JointError(f"drive_sequence unknown joint {jid!r}")
            n = step.get("steps", 4)
            if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= MAX_DRIVE_STEPS:
                raise JointError(f"drive_sequence step {index} has invalid steps")
            start, end = step.get("start", 0.0), step.get("end", 90.0)
            if self.joints[jid].kind == "prismatic":
                start = _finite_number(start, "drive start")
                end = _finite_number(end, "drive end")
            else:
                start = _finite_number(start, "drive start")
                end = _finite_number(end, "drive end")
            normalized.append((jid, start, end, n, step.get("axis"), step.get("slide"), step.get("slide_y")))
        frames = []
        for jid, start, end, n, axis, slide, slide_y in normalized:
            chunk = self.drive(jid, start, end, n, axis=axis, slide=slide, slide_y=slide_y)
            frames.extend(chunk if collect else chunk[-1:])
        return frames

    def author_usd(self) -> Usd.Stage:
        stage = Usd.Stage.CreateInMemory()
        stage.SetMetadata(
            "comment",
            "UsdPhysics joint metadata for kinematic authoring; compound prims are not solver-equivalent constraints. Pin-Slot uses RZ then PX, with slide along rotated local X.",
        )
        world = UsdGeom.Xform.Define(stage, "/World")
        UsdPhysics.ArticulationRootAPI.Apply(world.GetPrim())
        rest_part_frames = self._rest_part_frames()
        for pid, part in self.parts.items():
            xf = UsdGeom.Xform.Define(stage, f"/World/{pid}")
            UsdPhysics.RigidBodyAPI.Apply(xf.GetPrim())
            self._set_prim_xform(xf, part.xform)
        UsdGeom.Xform.Define(stage, "/World/joints")
        for joint in self.joints.values():
            path = f"/World/joints/{joint.id}"
            if joint.kind == "fixed":
                prim_j = UsdPhysics.FixedJoint.Define(stage, path)
            elif joint.kind == "revolute":
                prim_j = UsdPhysics.RevoluteJoint.Define(stage, path)
                prim_j.CreateAxisAttr().Set(UsdGeom.Tokens.z)
                if joint.lower is not None:
                    prim_j.CreateLowerLimitAttr(float(joint.lower))
                if joint.upper is not None:
                    prim_j.CreateUpperLimitAttr(float(joint.upper))
                drive = UsdPhysics.DriveAPI.Apply(prim_j.GetPrim(), "angular")
                drive.CreateTargetPositionAttr(float(joint.target))
            elif joint.kind == "prismatic":
                prim_j = UsdPhysics.PrismaticJoint.Define(stage, path)
                prim_j.CreateAxisAttr().Set(UsdGeom.Tokens.z)
                if joint.lower is not None:
                    prim_j.CreateLowerLimitAttr(float(joint.lower))
                if joint.upper is not None:
                    prim_j.CreateUpperLimitAttr(float(joint.upper))
                drive = UsdPhysics.DriveAPI.Apply(prim_j.GetPrim(), "linear")
                drive.CreateTargetPositionAttr(float(joint.target))
            elif joint.kind == "cylindrical":
                # File truth: coaxial revolute + prismatic, not a PhysX D6.
                rev = UsdPhysics.RevoluteJoint.Define(stage, path + "_rev")
                rev.CreateAxisAttr().Set(UsdGeom.Tokens.z)
                self._mark_kinematic_compound(rev, joint)
                if joint.lower is not None:
                    rev.CreateLowerLimitAttr(float(joint.lower))
                if joint.upper is not None:
                    rev.CreateUpperLimitAttr(float(joint.upper))
                rev.CreateBody0Rel().SetTargets([Sdf.Path(f"/World/{joint.parent}")])
                rev.CreateBody1Rel().SetTargets([Sdf.Path(f"/World/{joint.child}")])
                self._set_joint_locals(rev, joint, rest_part_frames)
                UsdPhysics.DriveAPI.Apply(rev.GetPrim(), "angular").CreateTargetPositionAttr(float(joint.target))
                sl = UsdPhysics.PrismaticJoint.Define(stage, path + "_slide")
                sl.CreateAxisAttr().Set(UsdGeom.Tokens.z)
                self._mark_kinematic_compound(sl, joint)
                sl.CreateBody0Rel().SetTargets([Sdf.Path(f"/World/{joint.parent}")])
                sl.CreateBody1Rel().SetTargets([Sdf.Path(f"/World/{joint.child}")])
                self._set_joint_locals(sl, joint, rest_part_frames)
                UsdPhysics.DriveAPI.Apply(sl.GetPrim(), "linear").CreateTargetPositionAttr(
                    float(joint.slide_target)
                )
                continue
            elif joint.kind == "pin_slot":
                # Rotate Z + slide X (perpendicular). Not coaxial Cylindrical.
                rev = UsdPhysics.RevoluteJoint.Define(stage, path + "_rev")
                rev.CreateAxisAttr().Set(UsdGeom.Tokens.z)
                self._mark_kinematic_compound(rev, joint)
                if joint.lower is not None:
                    rev.CreateLowerLimitAttr(float(joint.lower))
                if joint.upper is not None:
                    rev.CreateUpperLimitAttr(float(joint.upper))
                rev.CreateBody0Rel().SetTargets([Sdf.Path(f"/World/{joint.parent}")])
                rev.CreateBody1Rel().SetTargets([Sdf.Path(f"/World/{joint.child}")])
                self._set_joint_locals(rev, joint, rest_part_frames)
                UsdPhysics.DriveAPI.Apply(rev.GetPrim(), "angular").CreateTargetPositionAttr(
                    float(joint.target)
                )
                sl = UsdPhysics.PrismaticJoint.Define(stage, path + "_slide")
                sl.CreateAxisAttr().Set(UsdGeom.Tokens.x)
                self._mark_kinematic_compound(sl, joint)
                sl.CreateBody0Rel().SetTargets([Sdf.Path(f"/World/{joint.parent}")])
                sl.CreateBody1Rel().SetTargets([Sdf.Path(f"/World/{joint.child}")])
                self._set_joint_locals(sl, joint, rest_part_frames)
                UsdPhysics.DriveAPI.Apply(sl.GetPrim(), "linear").CreateTargetPositionAttr(
                    float(joint.slide_target)
                )
                continue
            elif joint.kind == "planar":
                # No PhysicsPlanarJoint — author a D6 PhysicsJoint; FK is Planar.
                prim_j = UsdPhysics.Joint.Define(stage, path)
                self._mark_kinematic_compound(prim_j, joint)
                prim_j.CreateBody0Rel().SetTargets([Sdf.Path(f"/World/{joint.parent}")])
                prim_j.CreateBody1Rel().SetTargets([Sdf.Path(f"/World/{joint.child}")])
                prim_j.CreateCollisionEnabledAttr(False)
                self._set_joint_locals(prim_j, joint, rest_part_frames)
                for name, target in (
                    ("rotZ", float(joint.target)),
                    ("transX", float(joint.slide_target)),
                    ("transY", float(joint.slide_y_target)),
                ):
                    UsdPhysics.DriveAPI.Apply(prim_j.GetPrim(), name).CreateTargetPositionAttr(target)
                if joint.lower is not None or joint.upper is not None:
                    limit = UsdPhysics.LimitAPI.Apply(prim_j.GetPrim(), "rotZ")
                    if joint.lower is not None:
                        limit.CreateLowAttr(float(joint.lower))
                    if joint.upper is not None:
                        limit.CreateHighAttr(float(joint.upper))
                UsdPhysics.DriveAPI.Apply(prim_j.GetPrim(), "angular").CreateTargetPositionAttr(
                    float(joint.target)
                )
                UsdPhysics.DriveAPI.Apply(prim_j.GetPrim(), "linear").CreateTargetPositionAttr(
                    float(joint.slide_target)
                )
                continue
            else:
                prim_j = UsdPhysics.SphericalJoint.Define(stage, path)
                prim_j.CreateAxisAttr().Set(UsdGeom.Tokens.z)
                targets = (
                    joint.target if isinstance(joint.target, list) else [0.0, 0.0, float(joint.target)]
                )
                for name, val in zip(("rotX", "rotY", "rotZ"), targets):
                    UsdPhysics.DriveAPI.Apply(prim_j.GetPrim(), name).CreateTargetPositionAttr(
                        float(val)
                    )
            prim_j.CreateBody0Rel().SetTargets([Sdf.Path(f"/World/{joint.parent}")])
            prim_j.CreateBody1Rel().SetTargets([Sdf.Path(f"/World/{joint.child}")])
            prim_j.CreateCollisionEnabledAttr(False)
            self._set_joint_locals(prim_j, joint, rest_part_frames)
        self.stage = stage
        return stage

    def _rest_part_frames(self) -> dict[str, pin.SE3]:
        if self.root is None:
            raise JointError("assembly has no grounded root")
        frames = {self.root: pin.SE3.Identity()}
        for joint in self.joints.values():
            frames[joint.child] = axis_frame(joint.origin, joint.axis) * self.parts[
                joint.child
            ].local_from_joint
        return frames

    def _set_joint_locals(
        self, prim_j, joint: Joint, rest_part_frames: dict[str, pin.SE3]
    ) -> None:
        world_joint = axis_frame(joint.origin, joint.axis)
        parent_local = rest_part_frames[joint.parent].inverse() * world_joint
        child_local = rest_part_frames[joint.child].inverse() * world_joint
        prim_j.CreateLocalPos0Attr().Set(Gf.Vec3f(*map(float, parent_local.translation)))
        prim_j.CreateLocalPos1Attr().Set(Gf.Vec3f(*map(float, child_local.translation)))
        prim_j.CreateLocalRot0Attr().Set(_gf_quaternion(parent_local.rotation))
        prim_j.CreateLocalRot1Attr().Set(_gf_quaternion(child_local.rotation))

    def _mark_kinematic_compound(self, prim_j, joint: Joint) -> None:
        prim = prim_j.GetPrim()
        prim.SetCustomDataByKey("kinematicOnly", True)
        prim.SetCustomDataByKey("kinematicKind", joint.kind)
        if joint.kind == "pin_slot":
            prim.SetCustomDataByKey(
                "coordinateConvention", "RZ then PX; slide follows rotated local X"
            )

    def _set_prim_xform(self, xf: UsdGeom.Xform, pose: pin.SE3) -> None:
        xf.ClearXformOpOrder()
        mat = Gf.Matrix4d()
        t = np.eye(4)
        t[:3, :3] = pose.rotation.T
        t[3, :3] = pose.translation
        mat.SetRow(0, Gf.Vec4d(*t[0]))
        mat.SetRow(1, Gf.Vec4d(*t[1]))
        mat.SetRow(2, Gf.Vec4d(*t[2]))
        mat.SetRow(3, Gf.Vec4d(*t[3]))
        xf.AddTransformOp().Set(mat)

    def _write_xforms(self) -> None:
        if self.stage is None:
            return
        for pid, part in self.parts.items():
            prim = self.stage.GetPrimAtPath(f"/World/{pid}")
            if prim:
                self._set_prim_xform(UsdGeom.Xform(prim), part.xform)

    def _write_drive_target(self, joint: Joint) -> None:
        if self.stage is None:
            return
        path = f"/World/joints/{joint.id}"
        if joint.kind in ("cylindrical", "pin_slot"):
            path = path + "_rev"
        prim = self.stage.GetPrimAtPath(path)
        if joint.kind == "spherical":
            if not prim:
                return
            targets = (
                joint.target if isinstance(joint.target, list) else [0.0, 0.0, float(joint.target)]
            )
            for name, val in zip(("rotX", "rotY", "rotZ"), targets):
                if not prim.HasAPI(UsdPhysics.DriveAPI, name):
                    UsdPhysics.DriveAPI.Apply(prim, name)
                UsdPhysics.DriveAPI(prim, name).CreateTargetPositionAttr(float(val))
            return
        if joint.kind == "cylindrical":
            if prim and prim.HasAPI(UsdPhysics.DriveAPI, "angular"):
                UsdPhysics.DriveAPI(prim, "angular").CreateTargetPositionAttr(float(joint.target))
            slide_prim = self.stage.GetPrimAtPath(f"/World/joints/{joint.id}_slide")
            if slide_prim and slide_prim.HasAPI(UsdPhysics.DriveAPI, "linear"):
                UsdPhysics.DriveAPI(slide_prim, "linear").CreateTargetPositionAttr(
                    float(joint.slide_target)
                )
            return
        if joint.kind == "planar":
            if not prim:
                return
            for name, target in (
                ("rotZ", joint.target),
                ("transX", joint.slide_target),
                ("transY", joint.slide_y_target),
                ("angular", joint.target),
                ("linear", joint.slide_target),
            ):
                if prim.HasAPI(UsdPhysics.DriveAPI, name):
                    UsdPhysics.DriveAPI(prim, name).CreateTargetPositionAttr(float(target))
            return
        if not prim:
            return
        name = (
            "angular"
            if joint.kind in ("revolute", "pin_slot")
            else "linear"
        )
        if prim.HasAPI(UsdPhysics.DriveAPI, name):
            UsdPhysics.DriveAPI(prim, name).CreateTargetPositionAttr(float(joint.target))
        if joint.kind == "pin_slot":
            slide_prim = self.stage.GetPrimAtPath(f"/World/joints/{joint.id}_slide")
            if slide_prim and slide_prim.HasAPI(UsdPhysics.DriveAPI, "linear"):
                UsdPhysics.DriveAPI(slide_prim, "linear").CreateTargetPositionAttr(
                    float(joint.slide_target)
                )

    def usda(self) -> str:
        if self.stage is None:
            self.author_usd()
        return self.stage.GetRootLayer().ExportToString()

    def export_usd(self, path: str | Path) -> dict:
        """Write the UsdPhysics joint stage to a .usda / .usd file (usdview-openable)."""
        dest = Path(path)
        previous_stage = self.stage
        previous_text = previous_stage.GetRootLayer().ExportToString() if previous_stage is not None else None
        temporary = None
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            if self.stage is None:
                self.author_usd()
            descriptor, name = tempfile.mkstemp(
                prefix=f".{dest.name}.", suffix=dest.suffix, dir=dest.parent
            )
            os.close(descriptor)
            temporary = Path(name)
            if not self.stage.GetRootLayer().Export(str(temporary)):
                raise JointError(f"USD Export failed: {dest}")
            if not temporary.is_file() or temporary.stat().st_size <= 0:
                raise JointError(f"USD file missing/empty: {dest}")
            _validate_exported_usd(temporary)
            text = temporary.read_text(encoding="utf-8", errors="ignore")
            size = temporary.stat().st_size
            os.replace(temporary, dest)
            temporary = None
        except Exception:
            self.stage = previous_stage
            if previous_stage is not None and previous_text is not None:
                previous_stage.GetRootLayer().ImportFromString(previous_text)
            raise
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return {
            "path": str(dest),
            "format": "usd",
            "bytes": size,
            "has_physics_joint": any(
                token in text
                for token in (
                    "PhysicsRevoluteJoint",
                    "PhysicsPrismaticJoint",
                    "PhysicsFixedJoint",
                    "PhysicsSphericalJoint",
                    "PhysicsJoint",
                )
            ),
        }

    def world_mesh(self, pid: str) -> dict:
        part = self.parts[pid]
        t = np.array(se3_to_list(part.xform))
        positions = transform_points(part.mesh["positions"], t)
        edges = [transform_points(poly, t) for poly in part.mesh.get("edges") or []]
        bbox = _mesh_bbox(positions)
        return {
            "id": pid,
            "positions": positions,
            "indices": list(part.mesh.get("indices") or []),
            "edges": edges,
            "xform": se3_to_list(part.xform),
            "volume": part.mesh.get("volume", 0.0),
            "faces": part.mesh.get("faces", 0),
            "manifold": part.mesh.get("manifold", False),
            "backend": part.mesh.get("backend", "occt"),
            "bbox": bbox,
        }

    def snapshot(self) -> dict:
        parts = [self.world_mesh(pid) for pid in self.parts]
        xs = [p["bbox"]["min"][0] for p in parts] + [p["bbox"]["max"][0] for p in parts]
        ys = [p["bbox"]["min"][1] for p in parts] + [p["bbox"]["max"][1] for p in parts]
        zs = [p["bbox"]["min"][2] for p in parts] + [p["bbox"]["max"][2] for p in parts]
        joints = []
        for jid in self.order:
            joint = self.joints[jid]
            joints.append(
                {
                    "id": jid,
                    "kind": joint.kind,
                    "fusion": FUSION_NAME[joint.kind],
                    "parent": joint.parent,
                    "child": joint.child,
                    "origin": list(joint.origin),
                    "axis": list(joint.axis),
                    "lower": joint.lower,
                    "upper": joint.upper,
                    "target": (
                        list(joint.target)
                        if isinstance(joint.target, list)
                        else float(joint.target)
                    ),
                    "slide": joint.slide_target,
                    "slide_y": joint.slide_y_target,
                    "dof": {
                        "fixed": 0,
                        "revolute": 1,
                        "prismatic": 1,
                        "cylindrical": 2,
                        "pin_slot": 2,
                        "planar": 3,
                        "spherical": 3,
                    }[joint.kind],
                    "drives": joint.kind
                    in (
                        "revolute",
                        "prismatic",
                        "cylindrical",
                        "spherical",
                        "pin_slot",
                        "planar",
                    ),
                }
            )
        out = {
            "name": self.name,
            "root": self.root,
            "grounded": self.root,
            "parts": parts,
            "joints": joints,
            "joint_origins": [{"id": ident, "xyz": list(xyz)} for ident, xyz in self.joint_origins.items()],
            "q": [float(v) for v in self.q],
            "solver": "pinocchio",
            "open_chain": True,
            "bbox": {
                "min": [min(xs), min(ys), min(zs)],
                "max": [max(xs), max(ys), max(zs)],
            },
            "usda": self.usda(),
        }
        if self.last_drive_stopped:
            out["drive_stopped"] = dict(self.last_drive_stopped)
            out["stopped_at_limit"] = True
        return out


def copy_joint_target(target):
    return list(target) if isinstance(target, list) else float(target)


def _hinge_local() -> pin.SE3:
    # Arm box (8x2x2 at origin) hinged at local (0, 1, 1).
    return pin.SE3(np.eye(3), np.array([0.0, -1.0, -1.0]))


def demo_revolute() -> Assembly:
    asm = Assembly("revolute")
    asm.add_part("base", _safe.box((0.0, 0.0, 0.0), 10.0, 10.0, 2.0))
    asm.add_part("arm", _safe.box((0.0, 0.0, 0.0), 8.0, 2.0, 2.0), local_from_joint=_hinge_local())
    asm.add_joint(
        "hinge",
        "revolute",
        "base",
        "arm",
        origin=(10.0, 5.0, 1.0),
        axis=(0.0, 0.0, 1.0),
        lower=-180.0,
        upper=180.0,
    )
    asm.build()
    return asm


def demo_slider() -> Assembly:
    asm = Assembly("slider")
    asm.add_part("base", _safe.box((0.0, 0.0, 0.0), 10.0, 10.0, 2.0))
    asm.add_part("slide", _safe.box((0.0, 0.0, 0.0), 3.0, 3.0, 3.0), local_from_joint=_hinge_local())
    asm.add_joint(
        "rail",
        "prismatic",
        "base",
        "slide",
        origin=(10.0, 5.0, 1.0),
        axis=(1.0, 0.0, 0.0),
        lower=0.0,
        upper=8.0,
    )
    asm.build()
    return asm


def demo_rigid() -> Assembly:
    asm = Assembly("rigid")
    asm.add_part("base", _safe.box((0.0, 0.0, 0.0), 10.0, 10.0, 2.0))
    asm.add_part("cap", _safe.box((0.0, 0.0, 0.0), 4.0, 4.0, 2.0), local_from_joint=pin.SE3.Identity())
    asm.add_joint("weld", "fixed", "base", "cap", origin=(12.0, 3.0, 0.0), axis=(0.0, 0.0, 1.0))
    asm.build()
    return asm


def demo_cylindrical() -> Assembly:
    asm = Assembly("cylindrical")
    asm.add_part("base", _safe.box((0.0, 0.0, 0.0), 10.0, 10.0, 2.0))
    asm.add_part("arm", _safe.box((0.0, 0.0, 0.0), 8.0, 2.0, 2.0), local_from_joint=_hinge_local())
    asm.add_joint(
        "cyl",
        "cylindrical",
        "base",
        "arm",
        origin=(10.0, 5.0, 1.0),
        axis=(0.0, 0.0, 1.0),
        lower=-180.0,
        upper=180.0,
    )
    asm.build()
    return asm


def demo_spherical() -> Assembly:
    asm = Assembly("spherical")
    asm.add_part("base", _safe.box((0.0, 0.0, 0.0), 10.0, 10.0, 2.0))
    asm.add_part("arm", _safe.box((0.0, 0.0, 0.0), 8.0, 2.0, 2.0), local_from_joint=_hinge_local())
    asm.add_joint("ball", "spherical", "base", "arm", origin=(10.0, 5.0, 1.0), axis=(0.0, 0.0, 1.0))
    asm.build()
    return asm


def demo_pin_slot() -> Assembly:
    """Pin-Slot: rotate about Z, slide about X (perpendicular)."""
    asm = Assembly("pin_slot")
    asm.add_part("base", _safe.box((0.0, 0.0, 0.0), 10.0, 10.0, 2.0))
    asm.add_part(
        "arm",
        _safe.box((0.0, 0.0, 0.0), 8.0, 2.0, 2.0),
        local_from_joint=_hinge_local(),
    )
    asm.add_joint(
        "pinslot",
        "pin_slot",
        "base",
        "arm",
        origin=(10.0, 5.0, 1.0),
        axis=(0.0, 0.0, 1.0),
        lower=-180.0,
        upper=180.0,
    )
    asm.build()
    return asm


def demo_planar() -> Assembly:
    """Planar: slide in XY + rotate about Z (plane normal)."""
    asm = Assembly("planar")
    asm.add_part("base", _safe.box((0.0, 0.0, 0.0), 10.0, 10.0, 2.0))
    asm.add_part(
        "plate",
        _safe.box((0.0, 0.0, 0.0), 4.0, 3.0, 1.0),
        local_from_joint=pin.SE3.Identity(),
    )
    asm.add_joint(
        "plane",
        "planar",
        "base",
        "plate",
        origin=(10.0, 5.0, 2.0),
        axis=(0.0, 0.0, 1.0),
        lower=-180.0,
        upper=180.0,
    )
    asm.build()
    return asm


def demo_arm() -> Assembly:
    """Two-joint open chain: base → revolute shoulder → prismatic reach."""
    asm = Assembly("arm")
    asm.add_part("base", _safe.box((0.0, 0.0, 0.0), 10.0, 10.0, 2.0))
    asm.add_part(
        "upper",
        _safe.box((0.0, 0.0, 0.0), 8.0, 2.0, 2.0),
        local_from_joint=_hinge_local(),
    )
    asm.add_part(
        "fore",
        _safe.box((0.0, 0.0, 0.0), 3.0, 2.0, 2.0),
        local_from_joint=pin.SE3(np.eye(3), np.array([-1.5, -1.0, -1.0])),
    )
    asm.add_joint(
        "shoulder",
        "revolute",
        "base",
        "upper",
        origin=(10.0, 5.0, 1.0),
        axis=(0.0, 0.0, 1.0),
        lower=-180.0,
        upper=180.0,
    )
    asm.add_joint(
        "reach",
        "prismatic",
        "upper",
        "fore",
        origin=(8.0, 1.0, 1.0),
        axis=(1.0, 0.0, 0.0),
        lower=0.0,
        upper=6.0,
    )
    asm.build()
    return asm


def demo_multi() -> Assembly:
    """Three named components: base + two arms (open chain)."""
    asm = Assembly("multi")
    asm.add_part("base", _safe.box((0.0, 0.0, 0.0), 12.0, 8.0, 2.0))
    asm.add_part(
        "arm_a",
        _safe.box((0.0, 0.0, 0.0), 6.0, 2.0, 2.0),
        local_from_joint=_hinge_local(),
    )
    asm.add_part(
        "arm_b",
        _safe.box((0.0, 0.0, 0.0), 5.0, 2.0, 2.0),
        local_from_joint=_hinge_local(),
    )
    asm.add_joint(
        "hinge_a",
        "revolute",
        "base",
        "arm_a",
        origin=(12.0, 2.0, 1.0),
        axis=(0.0, 0.0, 1.0),
        lower=-45.0,
        upper=60.0,
    )
    asm.add_joint(
        "hinge_b",
        "revolute",
        "arm_a",
        "arm_b",
        origin=(6.0, 1.0, 1.0),
        axis=(0.0, 0.0, 1.0),
        lower=-90.0,
        upper=90.0,
    )
    asm.build()
    return asm


def demo_gears() -> Assembly:
    """Two revolute joints with a motion link (gear ratio −2) and limits."""
    asm = Assembly("gears")
    asm.add_part("base", _safe.box((0.0, 0.0, 0.0), 14.0, 6.0, 2.0))
    asm.add_part(
        "gear_a",
        _safe.box((0.0, 0.0, 0.0), 4.0, 2.0, 2.0),
        local_from_joint=_hinge_local(),
    )
    asm.add_part(
        "gear_b",
        _safe.box((0.0, 0.0, 0.0), 4.0, 2.0, 2.0),
        local_from_joint=_hinge_local(),
    )
    asm.add_joint(
        "shaft_a",
        "revolute",
        "base",
        "gear_a",
        origin=(4.0, 3.0, 1.0),
        axis=(0.0, 0.0, 1.0),
        lower=-90.0,
        upper=90.0,
    )
    asm.add_joint(
        "shaft_b",
        "revolute",
        "base",
        "gear_b",
        origin=(10.0, 3.0, 1.0),
        axis=(0.0, 0.0, 1.0),
        lower=-180.0,
        upper=180.0,
    )
    asm.build()
    asm.add_motion_link("shaft_a", "shaft_b", ratio=-2.0)
    return asm


def assembly_from_components(
    components: dict[str, dict],
    joints: Sequence[dict],
    *,
    name: str = "components",
    root: str | None = None,
    motion_links: Sequence[dict] | None = None,
) -> Assembly:
    """Build an open-chain assembly from named component meshes + joint specs.

    Each component value needs ``mesh`` (tessellation dict) or ``body`` (safe solid).
    Joint rows: ``{id, kind, parent, child, origin?, axis?, lower?, upper?}``.
    """
    if not components:
        raise JointError("assembly_from_components needs components")
    asm = Assembly(name)
    order = list(components.keys())
    if root is None:
        root = order[0]
    if root not in components:
        raise JointError(f"unknown root component {root!r}")
    # Add root first, then the rest.
    for pid in [root] + [p for p in order if p != root]:
        spec = components[pid]
        if not isinstance(spec, dict):
            raise JointError(f"component {pid!r} must be an object")
        mesh = spec.get("mesh")
        body = spec.get("body")
        local = spec.get("local_from_joint")
        asm.add_part(pid, body=body, mesh=mesh, local_from_joint=local)
    for row in joints:
        if not isinstance(row, dict) or "id" not in row or "kind" not in row:
            raise JointError("joint row needs id and kind")
        asm.add_joint(
            str(row["id"]),
            str(row["kind"]),
            str(row["parent"]),
            str(row["child"]),
            origin=row.get("origin") or (0.0, 0.0, 0.0),
            axis=row.get("axis") or (0.0, 0.0, 1.0),
            lower=row.get("lower"),
            upper=row.get("upper"),
        )
    asm.build()
    for link in motion_links or ():
        asm.add_motion_link(
            str(link["driver"]),
            str(link["driven"]),
            ratio=float(link.get("ratio", 1.0)),
            offset=float(link.get("offset", 0.0)),
        )
    return asm


DEMOS = {
    "revolute": demo_revolute,
    "slider": demo_slider,
    "rigid": demo_rigid,
    "cylindrical": demo_cylindrical,
    "spherical": demo_spherical,
    "pin_slot": demo_pin_slot,
    "planar": demo_planar,
    "arm": demo_arm,
    "multi": demo_multi,
    "gears": demo_gears,
}
ALL_DEMOS = DEMOS
OWNER_DEMOS = {name: ALL_DEMOS[name] for name in ("arm", "multi", "gears")}
DEMOS = {name: factory for name, factory in ALL_DEMOS.items() if name not in OWNER_DEMOS}

# Named ordered Drive lists for the arm (and reusable patterns).
MOTION_STUDIES: dict[str, list[dict]] = {
    "arm_reach": [
        {"joint": "shoulder", "start": 0.0, "end": 70.0, "steps": 4},
        {"joint": "reach", "start": 0.0, "end": 4.0, "steps": 4},
    ],
    "arm_retract": [
        {"joint": "reach", "start": 4.0, "end": 0.0, "steps": 3},
        {"joint": "shoulder", "start": 70.0, "end": 0.0, "steps": 3},
    ],
}


def demo(kind: str) -> Assembly:
    if kind not in ALL_DEMOS:
        raise JointError(f"unknown assembly demo {kind!r}")
    return ALL_DEMOS[kind]()


def motion_study(name: str) -> list[dict]:
    if name not in MOTION_STUDIES:
        raise JointError(f"unknown motion study {name!r}")
    return [dict(step) for step in MOTION_STUDIES[name]]
