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
import weakref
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

_OWNER_STAGE_VIEW_ATTRIBUTE = "_owner_assembly_stage_view"
_OWNER_STAGE_KEEPALIVE_ATTRIBUTE = "_owner_assembly_stage_keepalive"
_OWNER_STAGE_OWNER_REFS_ATTRIBUTE = "_owner_assembly_owner_refs"
_STAGE_PRIM_RESULT_METHODS = (
    "GetPrimAtPath",
    "GetDefaultPrim",
    "GetPseudoRoot",
    "DefinePrim",
    "OverridePrim",
    "CreateClassPrim",
    "GetPrototypes",
    "Traverse",
    "TraverseAll",
)
_PRIM_NAVIGATION_METHODS = (
    "GetParent",
    "GetChild",
    "GetChildren",
    "GetAllChildren",
    "GetFilteredChildren",
    "GetNextSibling",
    "GetFilteredNextSibling",
    "GetPrototype",
    "GetPrimInPrototype",
    "GetInstances",
    "GetPrim",
)
_STAGE_WRAPPER_ATTRIBUTE = "_owner_assembly_stage_wrapper"
_STAGE_ROOT_LAYER_WRAPPER_ATTRIBUTE = "_owner_assembly_root_layer_wrapper"
_PRIM_WRAPPER_ATTRIBUTE = "_owner_assembly_prim_wrapper"
_PRIM_RANGE_WRAPPER_ATTRIBUTE = "_owner_assembly_prim_range_wrapper"
_PRIM_ITERATOR_WRAPPER_ATTRIBUTE = "_owner_assembly_prim_iterator_wrapper"


def _attach_owner_stage(value, stage):
    if isinstance(value, Usd.Prim):
        if value:
            value._owner_assembly_stage_keepalive = stage
    elif isinstance(value, Usd.PrimRange):
        value._owner_assembly_stage_keepalive = stage
    elif isinstance(value, (list, tuple)):
        for prim in value:
            _attach_owner_stage(prim, stage)
    return value


def _wrap_stage_prim_result(original):
    @wraps(original)
    def wrapped(stage, *args, **kwargs):
        result = original(stage, *args, **kwargs)
        if getattr(stage, _OWNER_STAGE_VIEW_ATTRIBUTE, False):
            return _attach_owner_stage(result, stage)
        return result

    setattr(wrapped, _STAGE_WRAPPER_ATTRIBUTE, True)
    return wrapped


def _wrap_stage_root_layer_result(original):
    @wraps(original)
    def wrapped(stage, *args, **kwargs):
        layer = original(stage, *args, **kwargs)
        if not getattr(stage, _OWNER_STAGE_VIEW_ATTRIBUTE, False):
            return layer
        # FindOrOpen owns the same native layer without leasing its Stage.
        owning_layer = _find_owner_root_layer(layer)
        if not isinstance(owning_layer, Sdf.Layer) or owning_layer != layer:
            raise JointError("owner USD view root layer could not be acquired as the same native layer")
        owner_refs = []
        seen_owners = set()
        for reference in getattr(stage, _OWNER_STAGE_OWNER_REFS_ATTRIBUTE, ()):
            owner = reference()
            if owner is None:
                continue
            owner_refs.append(reference)
            if id(owner) not in seen_owners:
                owner._register_owner_stage_layer(owning_layer)
                seen_owners.add(id(owner))
        setattr(stage, _OWNER_STAGE_OWNER_REFS_ATTRIBUTE, owner_refs)
        return owning_layer

    setattr(wrapped, _STAGE_ROOT_LAYER_WRAPPER_ATTRIBUTE, True)
    return wrapped


def _find_owner_root_layer(layer):
    return Sdf.Layer.FindOrOpen(layer.identifier)


def _wrap_prim_navigation_result(original):
    @wraps(original)
    def wrapped(prim, *args, **kwargs):
        result = original(prim, *args, **kwargs)
        stage = getattr(prim, _OWNER_STAGE_KEEPALIVE_ATTRIBUTE, None)
        if stage is not None:
            return _attach_owner_stage(result, stage)
        return result

    setattr(wrapped, _PRIM_WRAPPER_ATTRIBUTE, True)
    return wrapped


def _wrap_prim_iterator(iterator_type):
    original = iterator_type.__next__
    if getattr(original, _PRIM_ITERATOR_WRAPPER_ATTRIBUTE, False):
        return

    @wraps(original)
    def next_prim(iterator):
        prim = original(iterator)
        stage = getattr(iterator, _OWNER_STAGE_KEEPALIVE_ATTRIBUTE, None)
        if stage is not None:
            _attach_owner_stage(prim, stage)
        return prim

    setattr(next_prim, _PRIM_ITERATOR_WRAPPER_ATTRIBUTE, True)
    iterator_type.__next__ = next_prim


def _install_stage_prim_result_wrappers():
    original_root_layer = Usd.Stage.GetRootLayer
    if not getattr(original_root_layer, _STAGE_ROOT_LAYER_WRAPPER_ATTRIBUTE, False):
        Usd.Stage.GetRootLayer = _wrap_stage_root_layer_result(original_root_layer)

    for method_name in _STAGE_PRIM_RESULT_METHODS:
        original = getattr(Usd.Stage, method_name, None)
        if original is not None and not getattr(original, _STAGE_WRAPPER_ATTRIBUTE, False):
            setattr(Usd.Stage, method_name, _wrap_stage_prim_result(original))

    for method_name in _PRIM_NAVIGATION_METHODS:
        original = getattr(Usd.Prim, method_name, None)
        if original is not None and not getattr(original, _PRIM_WRAPPER_ATTRIBUTE, False):
            setattr(Usd.Prim, method_name, _wrap_prim_navigation_result(original))

    original_iter = Usd.PrimRange.__iter__
    if getattr(original_iter, _PRIM_RANGE_WRAPPER_ATTRIBUTE, False):
        return

    @wraps(original_iter)
    def iter_prims(prim_range):
        iterator = original_iter(prim_range)
        stage = getattr(prim_range, _OWNER_STAGE_KEEPALIVE_ATTRIBUTE, None)
        if stage is not None:
            _wrap_prim_iterator(type(iterator))
            iterator._owner_assembly_stage_keepalive = stage
        return iterator

    setattr(iter_prims, _PRIM_RANGE_WRAPPER_ATTRIBUTE, True)
    Usd.PrimRange.__iter__ = iter_prims


_install_stage_prim_result_wrappers()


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

    def _usd_projection_engine(self):
        engine = self._engine
        if hasattr(engine, "canonical_engine"):
            authority = engine._authority
            definition, bodies = authority.project_scope(engine._scope)
            record = authority._scopes[engine._scope]
            return type(engine.canonical_engine)._from_scoped_definition(
                definition, bodies, owner_fields=record["owner_fields"],
                optional_geometry=True, enforce_caps=False,
            )
        return engine._candidate()

    def _canonical_owner_usda(self) -> str:
        return self._usd_projection_engine().usda(owner_contract=True)

    def author_usd(self) -> Usd.Stage:
        return self.stage

    def usda(self) -> str:
        return self._canonical_owner_usda()

    def export_usd(self, path: str | Path) -> dict:
        engine = self._usd_projection_engine()
        return engine.export_usd(path, owner_contract=True)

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
    def lower(self, value): self._assembly.set_joint_limit(self.id, "lower", value)
    @property
    def upper(self):
        if self.kind in ("fixed", "spherical"):
            return self._raw().get("owner_limits", (None, None))[1]
        key = "distance" if self.kind == "prismatic" else "angle"
        return self._raw()["limits"].get(key, [None, None])[1]
    @upper.setter
    def upper(self, value): self._assembly.set_joint_limit(self.id, "upper", value)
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
        self._stage_view_ref = None
        self._stage_view_refs = []
        self._stage_layer_refs = []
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

    @motion_links.setter
    def motion_links(self, links):
        self.replace_motion_links(links)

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
        signature = self._owner_stage_signature()
        if self._stage_signature != signature:
            self._refresh_owner_stage_views(signature)
        stage = self._stage_view_ref() if self._stage_view_ref is not None else None
        if stage is None:
            stage = self._author_owner_stage_view()
        return stage

    @stage.setter
    def stage(self, value):
        if value is None:
            self._stage_view_ref = None
            self._stage_signature = self._owner_stage_signature()
            return
        engine = getattr(self._engine, "canonical_engine", self._engine)
        if value is engine.stage:
            layer = Sdf.Layer.CreateAnonymous("owner-assigned-stage.usda")
            if not layer.ImportFromString(self._canonical_owner_usda()):
                raise JointError("USD projection could not be opened")
            value = Usd.Stage.Open(layer)
        self._register_owner_stage_view(value)

    def _author_owner_stage_view(self):
        engine = self._usd_projection_engine()
        stage = engine.author_usd(owner_contract=True)
        return self._register_owner_stage_view(stage)

    def _register_owner_stage_view(self, stage):
        if not isinstance(stage, Usd.Stage):
            raise JointError("owner USD view must be a Usd.Stage")
        setattr(stage, _OWNER_STAGE_VIEW_ATTRIBUTE, True)
        reference = next(
            (existing for existing in self._stage_view_refs if existing() is stage),
            None,
        )
        if reference is None:
            reference = weakref.ref(stage)
            self._stage_view_refs.append(reference)
        owner_refs = [
            existing for existing in getattr(stage, _OWNER_STAGE_OWNER_REFS_ATTRIBUTE, ())
            if existing() is not None
        ]
        if not any(existing() is self for existing in owner_refs):
            owner_refs.append(weakref.ref(self))
        setattr(stage, _OWNER_STAGE_OWNER_REFS_ATTRIBUTE, owner_refs)
        self._stage_view_ref = reference
        self._stage_signature = self._owner_stage_signature()
        stage.GetRootLayer()
        return stage

    def _register_owner_stage_layer(self, layer):
        if not isinstance(layer, Sdf.Layer):
            raise JointError("owner USD view layer must be an Sdf.Layer")
        reference = next(
            (existing for existing in self._stage_layer_refs if existing() is layer),
            None,
        )
        if reference is None:
            self._stage_layer_refs.append(weakref.ref(layer))
        return layer

    def _live_owner_stage_views(self):
        live_refs = []
        live_stages = []
        seen = set()
        for reference in self._stage_view_refs:
            stage = reference()
            if stage is None:
                continue
            live_refs.append(reference)
            if id(stage) not in seen:
                live_stages.append(stage)
                seen.add(id(stage))
        self._stage_view_refs = live_refs
        return live_stages

    def _live_owner_stage_layers(self):
        live_refs = []
        live_layers = []
        seen = set()
        for reference in self._stage_layer_refs:
            layer = reference()
            if layer is None:
                continue
            live_refs.append(reference)
            if id(layer) not in seen:
                live_layers.append(layer)
                seen.add(id(layer))
        self._stage_layer_refs = live_refs
        return live_layers

    def _owner_stage_signature(self):
        return (
            hashlib.sha256(repr(self._engine.definition()).encode("utf-8")).hexdigest(),
            tuple((cid, id(body)) for cid, body in sorted(self._engine.bodies.items())),
        )

    def _refresh_owner_stage_views(self, signature=None):
        views = self._live_owner_stage_views()
        layers = self._live_owner_stage_layers()
        if views or layers:
            text = self._canonical_owner_usda()
            refreshed = set()
            for stage in views:
                layer = stage.GetRootLayer()
                if id(layer) in refreshed:
                    continue
                refreshed.add(id(layer))
                if layer.ExportToString() != text and not layer.ImportFromString(text):
                    raise JointError("owner USD view could not be refreshed")
            for layer in layers:
                if id(layer) in refreshed:
                    continue
                refreshed.add(id(layer))
                if layer.ExportToString() != text and not layer.ImportFromString(text):
                    raise JointError("owner USD view could not be refreshed")
        self._stage_signature = signature or self._owner_stage_signature()
        return views

    def _invalidate_usd(self):
        self._stage_view_ref = None
        self._stage_signature = None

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


    def _commit(self, candidate):
        self._replace_engine_candidate(candidate)
        self._neutral_joint_frames = None
        self._neutral_signature = None
        self._refresh_owner_stage_views()

    def _replace_engine_candidate(self, candidate):
        commit = getattr(self._engine, "commit_candidate", None)
        if commit is not None:
            commit(candidate)
        else:
            self._engine.__dict__.update(candidate.__dict__)

    def _copy_for_engine(self, engine):
        result = copy.copy(self)
        result._engine = engine
        result._stage_view_ref = None
        result._stage_view_refs = []
        result._stage_layer_refs = []
        result._stage_signature = None
        return result

    def _capture_mutation_state(self):
        engine = getattr(self._engine, "canonical_engine", self._engine)
        engine_stage = engine.stage
        adapter_capture = getattr(self._engine, "capture_state", None)
        stage_view_texts = []
        seen_layers = set()
        for reference in self._stage_view_refs:
            stage = reference()
            if stage is not None:
                layer = stage.GetRootLayer()
                stage_view_texts.append((reference, layer.ExportToString()))
                seen_layers.add(id(layer))
        layer_view_texts = []
        for layer in self._live_owner_stage_layers():
            if id(layer) not in seen_layers:
                layer_view_texts.append((weakref.ref(layer), layer.ExportToString()))
                seen_layers.add(id(layer))
        return {
            "engine_dict": None if adapter_capture else self._engine.__dict__.copy(),
            "adapter_state": adapter_capture() if adapter_capture else None,
            "engine_stage_text": engine_stage.GetRootLayer().ExportToString() if engine_stage else None,
            "stage_view_ref": self._stage_view_ref,
            "stage_view_refs": list(self._stage_view_refs),
            "stage_view_texts": stage_view_texts,
            "stage_layer_refs": list(self._stage_layer_refs),
            "layer_view_texts": layer_view_texts,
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
        self._stage_view_ref = state["stage_view_ref"]
        self._stage_view_refs = state["stage_view_refs"]
        self._stage_layer_refs = state["stage_layer_refs"]
        self._stage_signature = state["stage_signature"]
        restored_layers = set()
        for reference, text in state["stage_view_texts"]:
            stage = reference()
            if stage is not None:
                layer = stage.GetRootLayer()
                if id(layer) in restored_layers:
                    continue
                restored_layers.add(id(layer))
                if layer.ExportToString() != text and not layer.ImportFromString(text):
                    raise JointError("could not restore caller-owned owner USD view")
        for reference, text in state["layer_view_texts"]:
            layer = reference()
            if layer is not None and id(layer) not in restored_layers:
                restored_layers.add(id(layer))
                if layer.ExportToString() != text and not layer.ImportFromString(text):
                    raise JointError("could not restore caller-owned owner USD view")
        self._neutral_joint_frames = state["neutral_joint_frames"]
        self._neutral_signature = state["neutral_signature"]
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

    def fk(self):
        if getattr(self._engine, "commit_candidate", None) is not None:
            self._engine._candidate()._rebuild()
        else:
            self._engine._rebuild()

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
        old_lower, old_upper = self.joint_limits(jid)
        new_lower = old_lower if lower is None else _finite_number(lower, "joint lower limit")
        new_upper = old_upper if upper is None else _finite_number(upper, "joint upper limit")
        return self._set_joint_limits(jid, joint, new_lower, new_upper)

    @_transactional_mutation
    def set_joint_limit(self, jid, side, value):
        joint = self.joints.get(jid)
        if joint is None:
            raise JointError(f"unknown joint {jid!r}")
        if joint.kind == "fixed":
            raise JointError("rigid joint has no limits")
        if side not in ("lower", "upper"):
            raise JointError("joint limit side must be lower or upper")
        current_lower, current_upper = self.joint_limits(jid)
        bound = None if value is None else _finite_number(value, f"joint {side} limit")
        new_lower = bound if side == "lower" else current_lower
        new_upper = bound if side == "upper" else current_upper
        return self._set_joint_limits(jid, joint, new_lower, new_upper)

    def _set_joint_limits(self, jid, joint, new_lower, new_upper):
        if new_lower is not None and new_upper is not None and new_lower > new_upper:
            raise JointError(f"joint {jid} lower > upper")
        if joint.kind == "spherical":
            candidate = self._engine._candidate()
            raw = candidate.joints[jid]
            raw["coordinates"]["rz"] = 0.0
            if new_lower is None and new_upper is None:
                raw.pop("owner_limits", None)
            else:
                raw["owner_limits"] = [new_lower, new_upper]
            candidate._rebuild()
            self._commit(candidate)
            return self.snapshot()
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
        self._commit(candidate)
        return self.snapshot()

    def add_motion_link(self, driver, driven, ratio=1.0, *, offset=0.0):
        candidate = self._engine._candidate()
        self._add_owner_motion_link_candidate(candidate, driver, driven, ratio, offset)
        candidate._rebuild()
        self._commit(candidate)
        return next(dict(link) for link in self.motion_links if link["driven"] == driven)

    @_transactional_mutation
    def replace_motion_links(self, links):
        if not isinstance(links, (list, tuple)):
            raise JointError("motion links must be a list or tuple")
        candidate = self._engine._candidate()
        candidate.links.clear()
        for link in links:
            if type(link) is not dict or set(link) - {"driver", "driven", "ratio", "offset"}:
                raise JointError("motion link state is invalid")
            self._add_owner_motion_link_candidate(
                candidate,
                link.get("driver"),
                link.get("driven"),
                ratio=link.get("ratio", 1.0),
                offset=link.get("offset", 0.0),
            )
        candidate._rebuild()
        self._commit(candidate)
        return self.motion_links

    def _add_owner_motion_link_candidate(self, candidate, driver, driven, ratio, offset):
        if (not isinstance(driver, str) or not isinstance(driven, str)
                or driver not in candidate.joints or driven not in candidate.joints):
            raise JointError("motion link needs existing driver and driven joints")
        source, target = candidate.joints[driver], candidate.joints[driven]
        if (driver == driven or source["kind"] in ("fixed", "spherical")
                or target["kind"] in ("fixed", "spherical")):
            raise JointError("motion link needs distinct non-rigid scalar joints")
        ratio = _finite_number(ratio, "motion-link ratio")
        offset = _finite_number(offset, "motion-link offset")
        if any(link["target"] == driven for link in candidate.links.values()):
            raise JointError(f"joint {driven!r} already has a motion link")
        graph = {}
        for link in candidate.links.values():
            graph.setdefault(link["source"], []).append(link["target"])
        graph.setdefault(driver, []).append(driven)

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
        coordinate = lambda item: "distance" if item["kind"] == "prismatic" else "angle"
        candidate.links[lid] = {
            "source": driver, "target": driven, "ratio": ratio, "offset": offset,
            "source_coordinate": coordinate(source), "target_coordinate": coordinate(target),
            "owner_compatible_clamp": True,
        }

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
    _parent_of = _OwnerAssemblyProjection._parent_of
    _creates_cycle = _OwnerAssemblyProjection._creates_cycle
    _children = _OwnerAssemblyProjection._children
    _usd_projection_engine = _OwnerAssemblyProjection._usd_projection_engine
    _canonical_owner_usda = _OwnerAssemblyProjection._canonical_owner_usda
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
