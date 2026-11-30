#!/usr/bin/env python3
"""Phase 5 owner joint API backed by the forest kinematics engine.

The owner facade preserves legacy joint, drive, snapshot, and USD
interfaces while kinematics.Assembly owns mutable joint and FK state.
Solids still come from scripts/phase0/safe.py.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import math
import os
import sys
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


class _OwnerAssemblyProjection:
    """Owner compatibility and USD projection methods over the forest facade."""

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

class _PartProjection:
    def __init__(self, assembly, ident):
        self._assembly = assembly
        self.id = ident

    @property
    def mesh(self):
        if self.id in self._assembly._mesh_overrides:
            return self._assembly._mesh_overrides[self.id]
        return _safe.tessellate(self._assembly._engine.bodies[self.id])

    @property
    def local_from_joint(self):
        joint = next((row for row in self._assembly._engine.joints.values()
                      if row["child"] == self.id), None)
        if joint is None:
            return self._assembly._pending_local_frames.get(
                self.id, self._assembly._root_local_frames.get(self.id, pin.SE3.Identity())
            )
        frame = self._assembly._engine.origins[joint["child_origin"]]["frame"]
        return self._assembly._pose_from_matrix(np.linalg.inv(np.asarray(frame, dtype=float)))

    @property
    def xform(self):
        value = np.asarray(self._assembly._engine.components[self.id]["pose"], dtype=float)
        return pin.SE3(value[:3, :3], value[:3, 3])


class _JointProjection:
    def __init__(self, assembly, ident):
        self._assembly = assembly
        self.id = ident

    def _raw(self):
        return self._assembly._engine.joints[self.id]

    @property
    def kind(self): return self._raw()["kind"]
    @property
    def parent(self): return self._raw()["parent"]
    @property
    def child(self): return self._raw()["child"]
    @property
    def origin(self): return tuple(self._assembly._joint_world_frame(self.id).translation.tolist())
    @property
    def axis(self): return tuple(self._raw()["owner_axis"])
    @property
    def lower(self):
        if self.kind in ("fixed", "spherical"):
            return self._raw().get("owner_limits", (None, None))[0]
        key = "distance" if self.kind == "prismatic" else "angle"
        return self._raw()["limits"].get(key, [None, None])[0]
    @lower.setter
    def lower(self, value): self._assembly.set_limits(self.id, lower=value)
    @property
    def upper(self):
        if self.kind in ("fixed", "spherical"):
            return self._raw().get("owner_limits", (None, None))[1]
        key = "distance" if self.kind == "prismatic" else "angle"
        return self._raw()["limits"].get(key, [None, None])[1]
    @upper.setter
    def upper(self, value): self._assembly.set_limits(self.id, upper=value)
    @property
    def target(self):
        coords = self._raw()["coordinates"]
        if self.kind == "spherical":
            return [coords[key] for key in ("rx", "ry", "rz")]
        return float(coords.get("distance" if self.kind == "prismatic" else "angle", 0.0))
    @target.setter
    def target(self, value):
        if self.kind == "spherical":
            self._assembly.set_q(self.id, rpy=value)
        else:
            self._assembly.set_q(self.id, value)
    @property
    def slide_target(self):
        coords = self._raw()["coordinates"]
        return float(coords.get("slide_x", coords.get("slide", 0.0)))
    @slide_target.setter
    def slide_target(self, value): self._assembly.set_q(self.id, slide=value)
    @property
    def slide_y_target(self):
        return float(self._raw()["coordinates"].get("slide_y", 0.0))
    @slide_y_target.setter
    def slide_y_target(self, value): self._assembly.set_q(self.id, slide_y=value)
    @property
    def q_index(self):
        return self._assembly._owner_joint_indices().get(self.id)
    @property
    def slide_index(self):
        if self.q_index is None:
            return None
        if self.kind in ("cylindrical", "pin_slot"):
            return self.q_index + 1
        if self.kind == "planar":
            return self.q_index
        return None
    @property
    def slide_y_index(self):
        return self.q_index + 1 if self.kind == "planar" else None
    @property
    def nq(self):
        return {"fixed": 0, "revolute": 1, "prismatic": 1, "cylindrical": 2,
                "pin_slot": 2, "planar": 4, "spherical": 4}[self.kind]
    @property
    def drive(self):
        return self._raw().get("owner_drive", "angular3" if self.kind == "spherical"
                               else "linear" if self.kind == "prismatic" else "angular")


class Assembly:
    """Owner facade for legacy workflows.

    ``model`` and ``data`` expose the canonical forest engine. ``q`` is a
    read-only owner-layout projection; mutate coordinates through ``set_q``.
    """

    def __init__(self, name: str = "assembly"):
        if __package__:
            from . import kinematics as kinematics_module
        else:
            kinematics_module = sys.modules.get("phase5_kinematics")
            if kinematics_module is None:
                path = Path(__file__).with_name("kinematics.py")
                spec = importlib.util.spec_from_file_location("phase5_kinematics", path)
                kinematics_module = importlib.util.module_from_spec(spec)
                sys.modules[spec.name] = kinematics_module
                spec.loader.exec_module(kinematics_module)
        owner_module = sys.modules.get(__name__)
        if owner_module is not None:
            kinematics_module.legacy = owner_module
            kinematics_module.JointError = JointError
        self._engine = kinematics_module.Assembly(name)
        self._mesh_overrides = {}
        self._root_local_frames = {}
        self._pending_local_frames = {}
        self._joint_origin_markers = {}
        self._neutral_joint_frames = None
        self._neutral_signature = None
        self._stage_projection = None
        self._stage_signature = None
        self.backend = "pinocchio"
        self.last_drive_stopped = None
        self._mutation_depth = 0

    @staticmethod
    def _pose_from_matrix(value):
        value = np.asarray(value, dtype=float)
        return pin.SE3(value[:3, :3], value[:3, 3])

    @property
    def engine(self):
        return self._engine

    def bind_scoped_authority(self, authority, scope):
        if scope not in authority._scopes:
            authority.import_owner_scope(scope, self)
        self._engine = authority.adapter(scope)
        self._invalidate_usd()
        self._neutral_joint_frames = None
        self._neutral_signature = None
        return self

    @property
    def name(self):
        return self._engine.name

    @name.setter
    def name(self, value):
        self._engine.name = value

    @property
    def parts(self):
        return {ident: _PartProjection(self, ident) for ident in self._engine.components}

    @property
    def joints(self):
        return {ident: _JointProjection(self, ident) for ident in self._engine.joints}

    @property
    def order(self):
        return list(self._engine.joints)

    @property
    def root(self):
        roots = [ident for ident, row in self._engine.components.items() if row["grounded"]]
        return roots[0] if roots else None

    @root.setter
    def root(self, ident):
        if ident is not None and ident not in self._engine.components:
            raise JointError("assembly root is missing")
        candidate = self._engine._candidate()
        for cid, component in candidate.components.items():
            component["grounded"] = cid == ident
        candidate._rebuild()
        self._replace_engine_candidate(candidate)
        self._stage_projection = None
        self._neutral_joint_frames = None

    @property
    def joint_origins(self):
        return copy.deepcopy(self._joint_origin_markers)

    @property
    def motion_links(self):
        return [
            {"driver": row["source"], "driven": row["target"],
             "ratio": row["ratio"], "offset": row["offset"]}
            for row in self._engine.links.values()
        ]

    @property
    def model(self): return self._engine.model
    @property
    def data(self): return self._engine.data
    def _owner_joint_order(self):
        if self.root is None:
            return []
        ordered, stack = [], [self.root]
        while stack:
            parent = stack.pop()
            for jid, joint in self._engine.joints.items():
                if joint["parent"] == parent:
                    ordered.append(jid)
                    stack.append(joint["child"])
        return ordered

    def _owner_joint_indices(self):
        widths = {"fixed": 1, "revolute": 1, "prismatic": 1, "cylindrical": 2,
                  "pin_slot": 2, "planar": 4, "spherical": 4}
        indices, index = {}, 0
        for jid in self._owner_joint_order():
            indices[jid] = index
            index += widths[self._engine.joints[jid]["kind"]]
        return indices

    @property
    def q(self):
        values = []
        for jid in self._owner_joint_order():
            joint = self._engine.joints[jid]
            coordinates, kind = joint["coordinates"], joint["kind"]
            if kind == "fixed":
                values.append(0.0)
            elif kind == "revolute":
                values.append(coordinates["angle"] * DEG)
            elif kind == "prismatic":
                values.append(coordinates["distance"])
            elif kind in ("cylindrical", "pin_slot"):
                values.extend((coordinates["angle"] * DEG, coordinates["slide"]))
            elif kind == "planar":
                angle = coordinates["angle"] * DEG
                values.extend((coordinates["slide_x"], coordinates["slide_y"], math.cos(angle), math.sin(angle)))
            else:
                rotation = pin.rpy.rpyToMatrix(np.asarray([coordinates[key] for key in ("rx", "ry", "rz")]) * DEG)
                values.extend(pin.Quaternion(rotation).coeffs().tolist())
        result = np.asarray(values, dtype=float)
        result.setflags(write=False)
        return result
    @property
    def stage(self):
        signature = self._engine_signature()
        if self._stage_projection is not None and self._stage_signature != signature:
            self._stage_projection = None
        if self._stage_projection is None and self._engine.components:
            return self.author_usd()
        return self._stage_projection
    @stage.setter
    def stage(self, value):
        self._stage_projection = value
        self._stage_signature = self._engine_signature() if value is not None else None

    def _engine_signature(self):
        engine = getattr(self._engine, "canonical_engine", self._engine)
        return (id(engine.components), id(engine.joints), id(engine.origins),
                id(engine.model), id(engine.data), id(engine.q), id(engine.stage))

    def _joint_world_frame(self, jid):
        signature = self._engine_signature()
        if self._neutral_joint_frames is None or self._neutral_signature != signature:
            candidate = self._engine._candidate()
            for joint in candidate.joints.values():
                for key in joint["coordinates"]:
                    joint["coordinates"][key] = 0.0
            candidate._rebuild()
            self._neutral_joint_frames = {}
            for ident, joint in candidate.joints.items():
                parent_pose = np.asarray(candidate.components[joint["parent"]]["pose"], dtype=float)
                parent_frame = np.asarray(candidate.origins[joint["parent_origin"]]["frame"], dtype=float)
                self._neutral_joint_frames[ident] = self._pose_from_matrix(parent_pose @ parent_frame)
            self._neutral_signature = signature
        return self._neutral_joint_frames[jid]

    def _neutral_parent_pose(self, pid):
        candidate = self._engine._candidate()
        for joint in candidate.joints.values():
            for key in joint["coordinates"]:
                joint["coordinates"][key] = 0.0
        candidate._rebuild()
        return np.asarray(candidate.components[pid]["pose"], dtype=float)

    def _invalidate_usd(self):
        self._stage_projection = None
        self._stage_signature = None

    def _commit(self, candidate, preserve_stage=False):
        stage = self._stage_projection
        self._replace_engine_candidate(candidate)
        if preserve_stage and stage is not None:
            self._stage_projection = stage
            self._stage_signature = self._engine_signature()
            self._write_xforms()
            for joint in self.joints.values():
                self._write_drive_target(joint)
        else:
            self._invalidate_usd()

    def _replace_engine_candidate(self, candidate):
        commit = getattr(self._engine, "commit_candidate", None)
        if commit is not None:
            commit(candidate)
        else:
            self._engine.__dict__.update(candidate.__dict__)

    def _copy_for_engine(self, engine):
        result = copy.copy(self)
        result._engine = engine
        result._stage_projection = None
        result._stage_signature = None
        return result

    def _capture_mutation_state(self):
        engine = getattr(self._engine, "canonical_engine", self._engine)
        engine_stage = engine.stage
        owner_stage = self._stage_projection
        adapter_capture = getattr(self._engine, "capture_state", None)
        return {
            "engine_dict": None if adapter_capture else self._engine.__dict__.copy(),
            "adapter_state": adapter_capture() if adapter_capture else None,
            "engine_stage_text": engine_stage.GetRootLayer().ExportToString() if engine_stage else None,
            "stage": owner_stage,
            "stage_text": owner_stage.GetRootLayer().ExportToString() if owner_stage else None,
            "stage_signature": self._stage_signature,
            "neutral_joint_frames": copy.deepcopy(self._neutral_joint_frames),
            "neutral_signature": self._neutral_signature,
            "last_drive_stopped": copy.deepcopy(self.last_drive_stopped),
        }

    def _restore_mutation_state(self, state):
        adapter_restore = getattr(self._engine, "restore_state", None)
        if adapter_restore:
            adapter_restore(state["adapter_state"])
        else:
            self._engine.__dict__.clear()
            self._engine.__dict__.update(state["engine_dict"])
        engine = getattr(self._engine, "canonical_engine", self._engine)
        if engine.stage is not None and state["engine_stage_text"] is not None:
            if not engine.stage.GetRootLayer().ImportFromString(state["engine_stage_text"]):
                raise JointError("could not restore forest USD after failed owner mutation")
        self._stage_projection = state["stage"]
        self._stage_signature = state["stage_signature"]
        self._neutral_joint_frames = state["neutral_joint_frames"]
        self._neutral_signature = state["neutral_signature"]
        if self._stage_projection is not None and state["stage_text"] is not None:
            if not self._stage_projection.GetRootLayer().ImportFromString(state["stage_text"]):
                raise JointError("could not restore owner USD after failed owner mutation")
        self.last_drive_stopped = copy.deepcopy(state["last_drive_stopped"])

    def add_part(self, pid: str, body=None, mesh: dict | None = None, local_from_joint=None):
        if pid in self._engine.components:
            raise JointError(f"duplicate part {pid}")
        if mesh is None:
            if body is None:
                body = _safe.box((0.0, 0.0, 0.0), 10.0, 10.0, 2.0)
            mesh = _safe.tessellate(body)
        local = local_from_joint or pin.SE3.Identity()
        self._engine.add_component(pid, body, grounded=self.root is None, geometry_optional=body is None)
        self._mesh_overrides[pid] = mesh
        self._pending_local_frames[pid] = local
        if self.root == pid:
            self._root_local_frames[pid] = local
        self._invalidate_usd()
        return self.parts[pid]

    def add_joint_origin(self, ident: str, xyz) -> None:
        if not isinstance(ident, str) or not ident or len(ident) > 100:
            raise JointError("joint origin ID must contain 1–100 characters")
        if ident in self._joint_origin_markers:
            raise JointError(f"duplicate joint origin {ident}")
        self._joint_origin_markers[ident] = _finite_vector(xyz, 3, "joint origin")

    def add_joint(self, jid: str, kind: str, parent: str, child: str, **kwargs):
        if jid in self._engine.joints:
            raise JointError(f"duplicate joint {jid}")
        if parent not in self._engine.components or child not in self._engine.components:
            raise JointError(f"joint {jid} references a missing part")
        if parent == child:
            raise JointError("joint cannot connect a part to itself")
        if self._creates_cycle(parent, child):
            raise JointError("open-chain only: joint would close a loop")
        joint = Joint(jid, kind, parent, child, **kwargs)
        candidate = self._engine._candidate()
        parent_pose = self._neutral_parent_pose(parent)
        world_joint = axis_frame(joint.origin, joint.axis)
        parent_frame = np.linalg.inv(parent_pose) @ np.asarray(se3_to_list(world_joint))
        child_local = self._pending_local_frames.get(child, pin.SE3.Identity())
        child_frame = np.asarray(se3_to_list(child_local.inverse()))
        parent_origin = self._generated_origin_id(jid, "p", candidate.origins)
        child_origin = self._generated_origin_id(jid, "c", candidate.origins)
        self._add_origin_frame(candidate, parent_origin, parent, parent_frame)
        self._add_origin_frame(candidate, child_origin, child, child_frame)
        candidate.add_joint(jid, kind, parent, child, parent_origin, child_origin)
        candidate.joints[jid]["owner_axis"] = tuple(joint.axis)
        candidate.joints[jid]["owner_drive"] = joint.drive
        coordinate = "distance" if kind == "prismatic" else "angle"
        if kind in ("fixed", "spherical") and (joint.lower is not None or joint.upper is not None):
            candidate.joints[jid]["owner_limits"] = [joint.lower, joint.upper]
        elif kind != "fixed" and (joint.lower is not None or joint.upper is not None):
            candidate.joints[jid]["limits"][coordinate] = [joint.lower, joint.upper]
        candidate._rebuild()
        self._commit(candidate)
        self._pending_local_frames.pop(child, None)
        self._neutral_joint_frames = None
        return self.joints[jid]

    @staticmethod
    def _generated_origin_id(jid, side, origins):
        token = hashlib.sha256(f"{jid}\0{side}".encode()).hexdigest()[:20]
        base = f"__owner_joint_{side}_{token}"
        result, suffix = base, 0
        while result in origins:
            suffix += 1
            result = f"{base}_{suffix}"
        return result

    @staticmethod
    def _add_origin_frame(engine, ident, cid, value):
        value = np.asarray(value, dtype=float)
        engine.add_origin(
            ident, cid, point=value[:3, 3], z=value[:3, 2], x=value[:3, 0]
        )

    def validate(self):
        if not self._engine.components:
            raise JointError("assembly has no parts")
        if self.root not in self._engine.components:
            raise JointError("assembly root is missing")
        parents = {}
        for jid, raw in self._engine.joints.items():
            if raw["parent"] not in self._engine.components or raw["child"] not in self._engine.components:
                raise JointError(f"joint {jid} references a missing part")
            child = raw["child"]
            if child == self.root:
                raise JointError("grounded root cannot have a parent joint")
            if child in parents:
                raise JointError(f"part {child!r} has more than one parent joint")
            parents[child] = raw["parent"]
        for pid in self._engine.components:
            seen, current = set(), pid
            while current != self.root:
                if current in seen:
                    raise JointError("assembly joint graph contains a cycle")
                seen.add(current)
                current = parents.get(current)
                if current is None:
                    raise JointError(f"part {pid!r} is disconnected from the grounded root")

    def build(self):
        self.validate()
        self._engine._rebuild()
        self._invalidate_usd()

    def fk(self):
        if getattr(self._engine, "commit_candidate", None) is not None:
            self._engine._candidate()._rebuild()
        else:
            self._engine._rebuild()
            self._invalidate_usd()

    def _limit(self, jid):
        joint = self._engine.joints[jid]
        coordinate = "distance" if joint["kind"] == "prismatic" else "angle"
        return tuple(joint["limits"].get(coordinate, (None, None)))

    @_transactional_mutation
    def set_limits(self, jid, lower=None, upper=None):
        joint = self.joints.get(jid)
        if joint is None:
            raise JointError(f"unknown joint {jid!r}")
        if joint.kind == "fixed":
            raise JointError("rigid joint has no limits")
        if joint.kind == "spherical":
            old_lower, old_upper = joint.lower, joint.upper
            new_lower = old_lower if lower is None else _finite_number(lower, "joint lower limit")
            new_upper = old_upper if upper is None else _finite_number(upper, "joint upper limit")
            if new_lower is not None and new_upper is not None and new_lower > new_upper:
                raise JointError(f"joint {jid} lower > upper")
            candidate = self._engine._candidate()
            raw = candidate.joints[jid]
            raw["coordinates"]["rz"] = 0.0
            if new_lower is None and new_upper is None:
                raw.pop("owner_limits", None)
            else:
                raw["owner_limits"] = [new_lower, new_upper]
            candidate._rebuild()
            self._commit(candidate, preserve_stage=True)
            return self.snapshot()
        old_lower, old_upper = self._limit(jid)
        new_lower = old_lower if lower is None else _finite_number(lower, "joint lower limit")
        new_upper = old_upper if upper is None else _finite_number(upper, "joint upper limit")
        if new_lower is not None and new_upper is not None and new_lower > new_upper:
            raise JointError(f"joint {jid} lower > upper")
        candidate = self._engine._candidate()
        raw = candidate.joints[jid]
        coordinate = "distance" if raw["kind"] == "prismatic" else "angle"
        if new_lower is None and new_upper is None:
            raw["limits"].pop(coordinate, None)
        else:
            raw["limits"][coordinate] = [new_lower, new_upper]
        current = raw["coordinates"][coordinate]
        if new_lower is not None:
            current = max(current, new_lower)
        if new_upper is not None:
            current = min(current, new_upper)
        raw["coordinates"][coordinate] = current
        candidate._rebuild()
        self._commit(candidate)
        return self.snapshot()

    def joint_limits(self, jid):
        joint = self.joints.get(jid)
        if joint is None:
            raise JointError(f"unknown joint {jid!r}")
        if joint.kind in ("fixed", "spherical"):
            return joint.lower, joint.upper
        return self._limit(jid)

    def clamp_drive_value(self, jid, value):
        joint = self.joints.get(jid)
        if joint is None:
            raise JointError(f"unknown joint {jid!r}")
        value = _finite_number(value, "drive coordinate")
        lower, upper = joint.lower, joint.upper
        result = max(value, lower) if lower is not None else value
        result = min(result, upper) if upper is not None else result
        return result, result != value

    def _apply_coordinates(self, candidate, jid, coordinates, apply_links=True):
        raw = candidate.joints[jid]
        values = candidate._validate_coordinates(raw, coordinates)
        raw["coordinates"].update(values)
        if apply_links:
            self._propagate_owner_links(candidate, jid)
        candidate._rebuild()

    def _propagate_owner_links(self, candidate, source, visiting=None):
        candidate._propagate_link(source, visiting=visiting)

    @_transactional_mutation
    def set_q(self, jid, value=None, *, slide=None, slide_y=None, rx=None, ry=None,
              rz=None, rpy=None, apply_links=True):
        joint = self.joints.get(jid)
        if joint is None:
            raise JointError(f"unknown joint {jid!r}")
        kind = joint.kind
        supplied = {name: item for name, item in (
            ("value", value), ("slide", slide), ("slide_y", slide_y), ("rx", rx),
            ("ry", ry), ("rz", rz), ("rpy", rpy),
        ) if item is not None}
        if kind == "fixed":
            raise JointError("rigid joint has no drive DOF")
        supported = {
            "revolute": {"value"}, "prismatic": {"value"},
            "cylindrical": {"value", "slide"}, "pin_slot": {"value", "slide"},
            "planar": {"value", "slide", "slide_y"},
            "spherical": {"value", "rx", "ry", "rz", "rpy"},
        }[kind]
        unsupported = set(supplied) - supported
        if unsupported:
            raise JointError(f"{kind} joint does not support coordinate(s): {', '.join(sorted(unsupported))}")
        if not supplied:
            raise JointError(f"{kind} set_q requires at least one coordinate")
        if kind == "spherical" and "rpy" in supplied and len(supplied) != 1:
            raise JointError("Ball set_q accepts either an RPY triple or individual coordinates")
        if kind == "spherical" and "value" in supplied and len(supplied) != 1:
            raise JointError("Ball value is the legacy RZ coordinate and cannot be combined")
        if kind in ("revolute", "prismatic") and "value" not in supplied:
            raise JointError(f"{kind} set_q needs value")
        coordinates = {}
        if value is not None:
            value = _finite_number(value, "joint target")
            if kind in ("revolute", "cylindrical", "pin_slot", "planar"):
                lower, upper = self._limit(jid)
                value = max(-180.0 if lower is None else lower, value)
                value = min(180.0 if upper is None else upper, value)
                coordinates["angle"] = value
            elif kind == "prismatic":
                lower, upper = self._limit(jid)
                value = max(-1e6 if lower is None else lower, value)
                value = min(1e6 if upper is None else upper, value)
                coordinates["distance"] = value
            else:
                coordinates["rz"] = value
        if slide is not None:
            coordinates["slide_x" if kind == "planar" else "slide"] = _finite_number(slide, "joint slide target")
        if slide_y is not None:
            coordinates["slide_y"] = _finite_number(slide_y, "joint slide-y target")
        if rpy is not None:
            coordinates.update(dict(zip(("rx", "ry", "rz"), _finite_vector(rpy, 3, "joint RPY target"))))
        else:
            for key, raw in (("rx", rx), ("ry", ry), ("rz", rz)):
                if raw is not None:
                    coordinates[key] = _finite_number(raw, f"joint {key} target")
        candidate = self._engine._candidate()
        self._apply_coordinates(candidate, jid, coordinates, apply_links)
        self._commit(candidate, preserve_stage=True)
        return self.snapshot()

    def add_motion_link(self, driver, driven, ratio=1.0, *, offset=0.0):
        if driver not in self._engine.joints or driven not in self._engine.joints:
            raise JointError("motion link needs existing driver and driven joints")
        source, target = self.joints[driver], self.joints[driven]
        if driver == driven or source.kind in ("fixed", "spherical") or target.kind in ("fixed", "spherical"):
            raise JointError("motion link needs distinct non-rigid scalar joints")
        ratio = _finite_number(ratio, "motion-link ratio")
        offset = _finite_number(offset, "motion-link offset")
        links = self.motion_links
        if any(link["driven"] == driven for link in links):
            raise JointError(f"joint {driven!r} already has a motion link")
        graph = {}
        for link in [*links, {"driver": driver, "driven": driven}]:
            graph.setdefault(link["driver"], []).append(link["driven"])
        def reaches(start, goal, seen=None):
            seen = set() if seen is None else seen
            if start == goal:
                return True
            if start in seen:
                return False
            seen.add(start)
            return any(reaches(child, goal, seen) for child in graph.get(start, ()))
        if reaches(driven, driver):
            raise JointError("motion link would cycle")
        token = hashlib.sha256(f"{driver}\0{driven}".encode()).hexdigest()[:20]
        lid = f"owner_link_{token}"
        coordinate = lambda item: "distance" if item.kind == "prismatic" else "angle"
        candidate = self._engine._candidate()
        candidate.links[lid] = {
            "source": driver, "target": driven, "ratio": ratio, "offset": offset,
            "source_coordinate": coordinate(source), "target_coordinate": coordinate(target),
            "owner_compatible_clamp": True,
        }
        candidate._rebuild()
        self._commit(candidate)
        return dict(self.motion_links[-1])

    def _apply_motion_links(self, source_jid, visiting=None):
        if source_jid in self._engine.joints:
            candidate = self._engine._candidate()
            self._propagate_owner_links(candidate, source_jid, visiting)
            candidate._rebuild()
            self._commit(candidate)

    def poses_at(self, jid, value):
        if jid not in self._engine.joints:
            raise JointError(f"unknown joint {jid!r}")
        candidate = self._engine._candidate()
        view = self._copy_for_engine(candidate)
        view.set_q(jid, value)
        return {pid: part.xform for pid, part in view.parts.items()}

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
    _rest_part_frames = _OwnerAssemblyProjection._rest_part_frames
    _set_joint_locals = _OwnerAssemblyProjection._set_joint_locals
    _mark_kinematic_compound = _OwnerAssemblyProjection._mark_kinematic_compound
    _set_prim_xform = _OwnerAssemblyProjection._set_prim_xform
    _write_xforms = _OwnerAssemblyProjection._write_xforms
    _write_drive_target = _OwnerAssemblyProjection._write_drive_target
    _parent_of = _OwnerAssemblyProjection._parent_of
    _creates_cycle = _OwnerAssemblyProjection._creates_cycle
    _children = _OwnerAssemblyProjection._children
    author_usd = _OwnerAssemblyProjection.author_usd
    usda = _OwnerAssemblyProjection.usda
    export_usd = _OwnerAssemblyProjection.export_usd
    world_mesh = _OwnerAssemblyProjection.world_mesh
    definition = _OwnerAssemblyProjection.definition
    snapshot = _OwnerAssemblyProjection.snapshot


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
