#!/usr/bin/env python3
"""Phase 5 joint-driven motion.

UsdPhysics prims are the file truth. Pinocchio open-chain FK writes
component Xforms. Solids still come from scripts/phase0/safe.py.

Drive sweeps a generalized coordinate (Fusion Drive Joint), not a
PhysX spring. Closed loops are refused (open-chain only). No contact,
collision response, or FEA.
"""

from __future__ import annotations

import importlib.util
import math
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
        self.id = jid
        self.kind = kind
        self.parent = parent
        self.child = child
        self.origin = tuple(float(c) for c in origin)
        self.axis = tuple(float(c) for c in axis)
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
        if not self.parts:
            raise JointError("assembly has no parts")
        self.model = pin.Model()
        self.model.name = self.name
        self.q = np.zeros(0)
        frame_of = {self.root: 0}
        stack = [self.root]
        while stack:
            pid = stack.pop()
            parent_frame = frame_of[pid]
            for joint in self._children(pid):
                placement = axis_frame(joint.origin, joint.axis)
                if pid != self.root:
                    parent_world = self.parts[pid].xform
                    placement = parent_world.inverse() * placement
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
                    # plane normal. Pinocchio JointModelPlanar (x, y, theta).
                    jid = self.model.addJoint(
                        parent_frame, pin.JointModelPlanar(), placement, jname
                    )
                    joint.q_index = int(self.model.joints[jid].idx_q)
                    joint.slide_index = joint.q_index  # x
                    joint.slide_y_index = joint.q_index + 1  # y
                    # theta at q_index + 2; primary drive uses that via set_q
                    joint.nq = 3
                elif joint.kind == "spherical":
                    jid = self.model.addJoint(parent_frame, pin.JointModelSpherical(), placement, jname)
                    joint.q_index = int(self.model.joints[jid].idx_q)
                    joint.nq = 4
                else:
                    raise JointError(f"unsupported kind {joint.kind}")
                self.model.appendBodyToJoint(jid, pin.Inertia.Identity(), pin.SE3.Identity())
                frame_of[joint.child] = jid
                stack.append(joint.child)
        self.data = self.model.createData()
        self.q = pin.neutral(self.model)
        for joint in self.joints.values():
            if joint.kind == "fixed" and joint.q_index is not None:
                self.q[joint.q_index] = 0.0
        self.author_usd()
        self.fk()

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
        """Set Revolute (deg) / Slider (length) limits. Pass only the bounds to change."""
        if jid not in self.joints:
            raise JointError(f"unknown joint {jid!r}")
        joint = self.joints[jid]
        if joint.kind == "fixed":
            raise JointError("rigid joint has no limits")
        if lower is not None:
            joint.lower = float(lower)
        if upper is not None:
            joint.upper = float(upper)
        if (
            joint.lower is not None
            and joint.upper is not None
            and float(joint.lower) > float(joint.upper)
        ):
            raise JointError(f"joint {jid} lower > upper")
        if self.model is None or joint.kind == "spherical":
            return self.snapshot() if self.model is not None else {
                "id": jid,
                "lower": joint.lower,
                "upper": joint.upper,
            }
        cur = joint.target if not isinstance(joint.target, list) else 0.0
        return self.set_q(jid, float(cur), apply_links=False)

    def joint_limits(self, jid: str) -> tuple[float | None, float | None]:
        joint = self.joints[jid]
        return joint.lower, joint.upper

    def clamp_drive_value(self, jid: str, value: float) -> tuple[float, bool]:
        """Return (clamped_value, hit_limit). Units: deg for angular, length for prismatic."""
        joint = self.joints[jid]
        lo, hi = joint.lower, joint.upper
        if lo is None and hi is None:
            return float(value), False
        v = float(value)
        hit = False
        if lo is not None and v < float(lo):
            v = float(lo)
            hit = True
        if hi is not None and v > float(hi):
            v = float(hi)
            hit = True
        return v, hit

    def add_motion_link(
        self,
        driver: str,
        driven: str,
        ratio: float = 1.0,
        *,
        offset: float = 0.0,
    ) -> dict:
        """Link two open-chain joints: driven ≈ driver * ratio + offset.

        Still no contact / closed loops — both joints must already be in the tree.
        """
        if driver not in self.joints or driven not in self.joints:
            raise JointError("motion link needs existing driver and driven joints")
        if driver == driven:
            raise JointError("motion link cannot link a joint to itself")
        if self.joints[driver].kind == "fixed" or self.joints[driven].kind == "fixed":
            raise JointError("motion link cannot use a rigid joint")
        if self.joints[driver].kind == "spherical" or self.joints[driven].kind == "spherical":
            raise JointError("motion link does not support ball joints yet")
        # Refuse a second driver for the same driven, or cycles driver↔driven.
        for link in self.motion_links:
            if link["driven"] == driven:
                raise JointError(f"joint {driven!r} already has a motion link")
            if link["driver"] == driven and link["driven"] == driver:
                raise JointError("motion link would cycle")
        self.motion_links.append(
            {
                "driver": driver,
                "driven": driven,
                "ratio": float(ratio),
                "offset": float(offset),
            }
        )
        return {"driver": driver, "driven": driven, "ratio": float(ratio), "offset": float(offset)}

    def _apply_motion_links(self, source_jid: str, visiting: set[str] | None = None) -> None:
        visiting = visiting or set()
        if source_jid in visiting:
            return
        visiting.add(source_jid)
        src = self.joints[source_jid]
        if isinstance(src.target, list):
            return
        driver_val = float(src.target)
        for link in self.motion_links:
            if link["driver"] != source_jid:
                continue
            driven_id = link["driven"]
            if driven_id in visiting:
                continue
            target = driver_val * float(link["ratio"]) + float(link["offset"])
            self.set_q(driven_id, target, apply_links=False)
            self._apply_motion_links(driven_id, visiting)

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
        if self.model is None:
            self.build()
        joint = self.joints[jid]
        if joint.kind == "fixed":
            raise JointError("rigid joint has no drive DOF")
        if joint.kind in ("revolute", "cylindrical", "pin_slot"):
            if value is None:
                raise JointError("revolute/cylindrical/pin_slot set_q needs value")
            clamped, _ = self.clamp_drive_value(jid, float(value))
            rad = clamped * DEG
            self.q[joint.q_index] = rad
            joint.target = clamped
            if (
                joint.kind in ("cylindrical", "pin_slot")
                and slide is not None
                and joint.slide_index is not None
            ):
                self.q[joint.slide_index] = float(slide)
                joint.slide_target = float(slide)
        elif joint.kind == "planar":
            if value is None:
                raise JointError("planar set_q needs value")
            # value = rotation about plane normal (deg); slide/slide_y = plane translations.
            clamped, _ = self.clamp_drive_value(jid, float(value))
            rad = clamped * DEG
            # JointModelPlanar q = [x, y, theta]
            if slide is not None and joint.slide_index is not None:
                self.q[joint.slide_index] = float(slide)
                joint.slide_target = float(slide)
            if slide_y is not None and joint.slide_y_index is not None:
                self.q[joint.slide_y_index] = float(slide_y)
                joint.slide_y_target = float(slide_y)
            self.q[joint.q_index + 2] = rad
            joint.target = clamped
        elif joint.kind == "prismatic":
            if value is None:
                raise JointError("prismatic set_q needs value")
            qv, _ = self.clamp_drive_value(jid, float(value))
            self.q[joint.q_index] = qv
            joint.target = qv
        elif joint.kind == "spherical":
            # Full 3-DOF: RPY (deg) about the joint local frame → Pinocchio quaternion.
            # Legacy: bare ``value`` alone is treated as rz (same axis as old one-axis drive).
            if rpy is not None:
                angles = [float(rpy[0]), float(rpy[1]), float(rpy[2])]
            else:
                cur = list(joint.target) if isinstance(joint.target, list) else [0.0, 0.0, 0.0]
                if rx is not None:
                    cur[0] = float(rx)
                if ry is not None:
                    cur[1] = float(ry)
                if rz is not None:
                    cur[2] = float(rz)
                elif value is not None and rx is None and ry is None:
                    cur[2] = float(value)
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
        """Sweep a generalized coordinate. Ball accepts RPY triples or one axis.

        When a Revolute/Slider (etc.) hits its lower/upper limit before ``end``,
        Drive stops at the limit (does not keep sweeping past it).
        """
        if steps < 1:
            raise JointError("drive needs at least one step")
        joint = self.joints[jid]
        frames = []
        self.last_drive_stopped = None
        if joint.kind == "spherical":
            if isinstance(start, (list, tuple)) and isinstance(end, (list, tuple)):
                s = [float(start[0]), float(start[1]), float(start[2])]
                e = [float(end[0]), float(end[1]), float(end[2])]
                for i in range(steps + 1):
                    t = i / steps
                    rpy = [s[k] + (e[k] - s[k]) * t for k in range(3)]
                    frames.append(self.set_q(jid, rpy=rpy))
                return frames
            which = (axis or "rz").lower()
            idx = {"rx": 0, "ry": 1, "rz": 2, "x": 0, "y": 1, "z": 2}.get(which)
            if idx is None:
                raise JointError(f"ball drive axis must be rx/ry/rz, got {axis!r}")
            for i in range(steps + 1):
                t = i / steps
                angle = float(start) + (float(end) - float(start)) * t
                cur = [0.0, 0.0, 0.0]
                cur[idx] = angle
                frames.append(self.set_q(jid, rpy=cur))
            return frames
        for i in range(steps + 1):
            t = i / steps
            value = float(start) + (float(end) - float(start)) * t
            clamped, hit = self.clamp_drive_value(jid, value)
            kwargs: dict[str, Any] = {}
            if slide is not None:
                kwargs["slide"] = float(slide)
            if slide_y is not None:
                kwargs["slide_y"] = float(slide_y)
            frames.append(self.set_q(jid, clamped, **kwargs))
            if hit and abs(clamped - float(end)) > 1e-9:
                self.last_drive_stopped = {
                    "joint": jid,
                    "at": clamped,
                    "requested_end": float(end),
                    "lower": joint.lower,
                    "upper": joint.upper,
                    "step": i,
                }
                snap = frames[-1]
                snap["stopped_at_limit"] = True
                snap["drive_stopped"] = dict(self.last_drive_stopped)
                break
        return frames

    def drive_sequence(self, steps: Sequence[dict], *, collect: bool = True) -> list[dict]:
        """Run an ordered multi-joint Drive list (open-chain motion study).

        Each step: ``{joint, start, end, steps?, axis?, slide?, slide_y?}``.
        Joints are driven one after another; still no contact / closed loops.
        """
        if not steps:
            raise JointError("drive_sequence needs at least one step")
        frames: list[dict] = []
        for i, step in enumerate(steps):
            if not isinstance(step, dict):
                raise JointError(f"drive_sequence step {i} must be an object")
            jid = str(step.get("joint") or "")
            if not jid:
                raise JointError(f"drive_sequence step {i} missing joint")
            n = int(step.get("steps") or 4)
            joint = self.joints.get(jid)
            if joint is None:
                raise JointError(f"drive_sequence unknown joint {jid!r}")
            if joint.kind == "prismatic":
                start = float(step.get("start", 0.0))
                end = float(step.get("end", 5.0))
            elif joint.kind == "spherical" and isinstance(step.get("start"), (list, tuple)):
                start = step.get("start") or [0.0, 0.0, 0.0]
                end = step.get("end") or [30.0, 45.0, 60.0]
            else:
                start = float(step.get("start", 0.0))
                end = float(step.get("end", 90.0))
            chunk = self.drive(
                jid,
                start,
                end,
                n,
                axis=step.get("axis"),
                slide=step.get("slide"),
                slide_y=step.get("slide_y"),
            )
            if collect:
                frames.extend(chunk)
            else:
                frames.append(chunk[-1] if chunk else self.snapshot())
        return frames

    def author_usd(self) -> Usd.Stage:
        stage = Usd.Stage.CreateInMemory()
        stage.SetMetadata("comment", "UsdPhysics joints; Pinocchio FK. Not PhysX.")
        world = UsdGeom.Xform.Define(stage, "/World")
        UsdPhysics.ArticulationRootAPI.Apply(world.GetPrim())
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
                rev.CreateBody0Rel().SetTargets([Sdf.Path(f"/World/{joint.parent}")])
                rev.CreateBody1Rel().SetTargets([Sdf.Path(f"/World/{joint.child}")])
                self._set_joint_locals(rev, joint)
                UsdPhysics.DriveAPI.Apply(rev.GetPrim(), "angular").CreateTargetPositionAttr(float(joint.target))
                sl = UsdPhysics.PrismaticJoint.Define(stage, path + "_slide")
                sl.CreateAxisAttr().Set(UsdGeom.Tokens.z)
                sl.CreateBody0Rel().SetTargets([Sdf.Path(f"/World/{joint.parent}")])
                sl.CreateBody1Rel().SetTargets([Sdf.Path(f"/World/{joint.child}")])
                self._set_joint_locals(sl, joint)
                UsdPhysics.DriveAPI.Apply(sl.GetPrim(), "linear").CreateTargetPositionAttr(0.0)
                continue
            elif joint.kind == "pin_slot":
                # Rotate Z + slide X (perpendicular). Not coaxial Cylindrical.
                rev = UsdPhysics.RevoluteJoint.Define(stage, path + "_rev")
                rev.CreateAxisAttr().Set(UsdGeom.Tokens.z)
                rev.CreateBody0Rel().SetTargets([Sdf.Path(f"/World/{joint.parent}")])
                rev.CreateBody1Rel().SetTargets([Sdf.Path(f"/World/{joint.child}")])
                self._set_joint_locals(rev, joint)
                UsdPhysics.DriveAPI.Apply(rev.GetPrim(), "angular").CreateTargetPositionAttr(
                    float(joint.target)
                )
                sl = UsdPhysics.PrismaticJoint.Define(stage, path + "_slide")
                sl.CreateAxisAttr().Set(UsdGeom.Tokens.x)
                sl.CreateBody0Rel().SetTargets([Sdf.Path(f"/World/{joint.parent}")])
                sl.CreateBody1Rel().SetTargets([Sdf.Path(f"/World/{joint.child}")])
                self._set_joint_locals(sl, joint)
                UsdPhysics.DriveAPI.Apply(sl.GetPrim(), "linear").CreateTargetPositionAttr(
                    float(joint.slide_target)
                )
                continue
            elif joint.kind == "planar":
                # No PhysicsPlanarJoint — author a D6 PhysicsJoint; FK is Planar.
                prim_j = UsdPhysics.Joint.Define(stage, path)
                prim_j.CreateBody0Rel().SetTargets([Sdf.Path(f"/World/{joint.parent}")])
                prim_j.CreateBody1Rel().SetTargets([Sdf.Path(f"/World/{joint.child}")])
                prim_j.CreateCollisionEnabledAttr(False)
                self._set_joint_locals(prim_j, joint)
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
            self._set_joint_locals(prim_j, joint)
        self.stage = stage
        return stage

    def _set_joint_locals(self, prim_j, joint: Joint) -> None:
        prim_j.CreateLocalPos0Attr().Set(Gf.Vec3f(*joint.origin))
        child_origin = self.parts[joint.child].local_from_joint.inverse().translation
        prim_j.CreateLocalPos1Attr().Set(Gf.Vec3f(float(child_origin[0]), float(child_origin[1]), float(child_origin[2])))

    def _set_prim_xform(self, xf: UsdGeom.Xform, pose: pin.SE3) -> None:
        xf.ClearXformOpOrder()
        mat = Gf.Matrix4d()
        t = np.eye(4)
        t[:3, :3] = pose.rotation
        t[:3, 3] = pose.translation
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
        if not prim:
            return
        if joint.kind == "spherical":
            targets = (
                joint.target if isinstance(joint.target, list) else [0.0, 0.0, float(joint.target)]
            )
            for name, val in zip(("rotX", "rotY", "rotZ"), targets):
                if not prim.HasAPI(UsdPhysics.DriveAPI, name):
                    UsdPhysics.DriveAPI.Apply(prim, name)
                UsdPhysics.DriveAPI(prim, name).CreateTargetPositionAttr(float(val))
            return
        name = (
            "angular"
            if joint.kind in ("revolute", "cylindrical", "pin_slot", "planar")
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
        if joint.kind == "planar" and prim.HasAPI(UsdPhysics.DriveAPI, "linear"):
            UsdPhysics.DriveAPI(prim, "linear").CreateTargetPositionAttr(float(joint.slide_target))

    def usda(self) -> str:
        if self.stage is None:
            self.author_usd()
        return self.stage.GetRootLayer().ExportToString()

    def export_usd(self, path: str | Path) -> dict:
        """Write the UsdPhysics joint stage to a .usda / .usd file (usdview-openable)."""
        dest = Path(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if self.stage is None:
            self.author_usd()
        if not self.stage.GetRootLayer().Export(str(dest)):
            raise JointError(f"USD Export failed: {dest}")
        if not dest.is_file() or dest.stat().st_size <= 0:
            raise JointError(f"USD file missing/empty: {dest}")
        text = dest.read_text(encoding="utf-8", errors="ignore")
        return {
            "path": str(dest),
            "format": "usd",
            "bytes": dest.stat().st_size,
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
                    "target": (
                        list(joint.target)
                        if isinstance(joint.target, list)
                        else float(joint.target)
                    ),
                    "slide": joint.slide_target,
                    "slide_y": joint.slide_y_target,
                    "lower": joint.lower,
                    "upper": joint.upper,
                    "dof": (
                        3
                        if joint.kind == "spherical"
                        else (0 if joint.kind == "fixed" else joint.nq)
                    ),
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
            "parts": parts,
            "joints": joints,
            "motion_links": [dict(link) for link in self.motion_links],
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
    if kind not in DEMOS:
        raise JointError(f"unknown assembly demo {kind!r}")
    return DEMOS[kind]()


def motion_study(name: str) -> list[dict]:
    if name not in MOTION_STUDIES:
        raise JointError(f"unknown motion study {name!r}")
    return [dict(step) for step in MOTION_STUDIES[name]]
