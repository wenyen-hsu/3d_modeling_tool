"""Transactional, open-forest assembly kinematics (no dynamics).

The original ``joints.Assembly`` remains the legacy document adapter. This
kernel owns component-local joint frames and explicit world poses; a Session
adapter can call its public operations without participating in transactions.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
import os
import re
import tempfile
from fractions import Fraction
from functools import wraps
from io import BytesIO
from pathlib import Path

import numpy as np
import pinocchio as pin
from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics

if __package__:
    from . import joints as legacy
else:
    spec = importlib.util.spec_from_file_location("kinematics_joints", Path(__file__).with_name("joints.py"))
    legacy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(legacy)

JointError = legacy.JointError


def number(value, label="value"):
    return legacy._finite_number(value, label)


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", value):
        raise JointError("expected a 1–64 character identifier")
    return value


def matrix(value):
    try:
        a = np.asarray(value, dtype=float)
    except (TypeError, ValueError) as exc:
        raise JointError("expected a finite rigid transform") from exc
    if (a.shape != (4, 4) or not np.isfinite(a).all()
            or not np.allclose(a[3], [0, 0, 0, 1], atol=1e-10, rtol=0)
            or not np.allclose(a[:3, :3].T @ a[:3, :3], np.eye(3), atol=1e-10, rtol=0)
            or not math.isclose(float(np.linalg.det(a[:3, :3])), 1, abs_tol=1e-10)):
        raise JointError("expected a finite right-handed rigid transform")
    return a.copy()


def se3(value):
    a = matrix(value)
    return pin.SE3(a[:3, :3], a[:3, 3])


def frame(point=(0, 0, 0), z=(0, 0, 1), x=None):
    """Build a right-handed frame; supplied X is orthogonalized against Z."""
    p = legacy._finite_vector(point, 3, "origin point")
    z = legacy._unit(legacy._finite_vector(z, 3, "origin Z"))
    if x is None:
        x = legacy._arbitrary_x(z)
    else:
        x = np.asarray(legacy._finite_vector(x, 3, "origin X"))
        x = legacy._unit(x - np.dot(x, z) * z)
    result = np.eye(4)
    result[:3, :3] = np.column_stack((x, np.cross(z, x), z))
    result[:3, 3] = p
    return matrix(result).tolist()


def transaction(operation):
    @wraps(operation)
    def apply(self, *args, **kwargs):
        candidate = self._candidate()
        result = operation(candidate, *args, **kwargs)
        candidate._rebuild()
        self.__dict__.update(candidate.__dict__)
        return result
    return apply


class Assembly:
    """Components form a forest, with grounded or free-flyer roots.

    All public mutations build on an isolated candidate, including USD and FK.
    Bodies are retained immutable native solids, transformed only as copies.
    ``snapshot`` is JSON-compatible and includes all modeled kernel state.
    """

    def __init__(self, name="Assembly"):
        self.name = name
        self.components = {}
        self.origins = {}
        self.joints = {}
        self.groups = {}
        self.links = {}
        self.constraints = {}
        self.contacts = []
        self.bodies = {}
        self.model = pin.Model()
        self.data = self.model.createData()
        self.q = pin.neutral(self.model)
        self.stage = Usd.Stage.CreateInMemory()
        self._rebuild()

    def _candidate(self):
        result = copy.copy(self)
        for key in ("components", "origins", "joints", "groups", "links", "constraints", "contacts"):
            setattr(result, key, copy.deepcopy(getattr(self, key)))
        result.bodies = dict(self.bodies)
        result._rebuild()
        return result

    def _component(self, cid):
        if not isinstance(cid, str) or cid not in self.components:
            raise JointError(f"unknown component {cid!r}")
        return self.components[cid]

    def _joint(self, jid, movable=False):
        if not isinstance(jid, str) or jid not in self.joints:
            raise JointError(f"unknown joint {jid!r}")
        joint = self.joints[jid]
        if movable and (joint["locked"] or joint["suppressed"] or not joint["coordinates"]):
            raise JointError("joint is rigid, locked, or suppressed")
        return joint

    def _origin(self, oid, cid):
        self._component(cid)
        if not isinstance(oid, str) or oid not in self.origins:
            raise JointError(f"unknown joint origin {oid!r}")
        origin = self.origins[oid]
        if origin["component"] != cid:
            raise JointError("joint origin belongs to a different component")
        return matrix(origin["frame"])

    @transaction
    def add_component(self, cid, body, pose=None, grounded=False, *, geometry_optional=False):
        identifier(cid)
        if cid in self.components or type(grounded) is not bool:
            raise JointError("duplicate component or invalid grounding flag")
        if any(p.get("path") == "ROOT/" + cid for p in self.components.values()):
            raise JointError("duplicate component path")
        if body is None and not geometry_optional:
            raise JointError("component requires native geometry")
        if body is not None:
            legacy._safe.validate_native_solid(body)
        pose = matrix(np.eye(4) if pose is None else pose)
        self.components[cid] = {"pose": pose.tolist(), "grounded": grounded}
        self.bodies[cid] = body
        return cid

    @transaction
    def ground(self, cid, grounded=True):
        if type(grounded) is not bool:
            raise JointError("grounded must be boolean")
        part = self._component(cid)
        if self._incoming(cid):
            raise JointError("detach the parent relationship before changing grounding")
        part["grounded"] = grounded

    def _component_path(self, cid, visited=()):
        if cid == "ROOT":
            return "ROOT"
        if cid in visited:
            raise JointError("cyclic component hierarchy")
        part = self._component(cid)
        return self._component_path(part.get("parent", "ROOT"), (*visited, cid)) + "/" + part.get("name", cid)

    @transaction
    def create_internal_component(self, cid, body, parent="ROOT", local_transform=None,
                                  name=None, source_body_id=None):
        identifier(cid)
        name = cid if name is None else name
        if cid == "ROOT" or cid in self.components:
            raise JointError("duplicate or reserved component id")
        if not isinstance(name, str) or not name.strip() or name != name.strip() or "/" in name or len(name) > 100:
            raise JointError("component name must contain 1–100 characters without slashes")
        if not isinstance(source_body_id, str) or not source_body_id.strip() or len(source_body_id) > 64:
            raise JointError("internal component requires a source body id")
        if body is None:
            raise JointError("internal component requires a nonempty native source body")
        if parent != "ROOT":
            self._component(parent)
        if any(p.get("parent", "ROOT") == parent and p.get("name", key) == name for key, p in self.components.items()):
            raise JointError("duplicate component path")
        volume = legacy._safe.validate_native_solid(body)
        local = matrix(np.eye(4) if local_transform is None else local_transform)
        root = (np.eye(4) if parent == "ROOT" else matrix(self.components[parent]["pose"])) @ local
        self.components[cid] = {
            "pose": root.tolist(), "grounded": False, "kind": "internal", "external_link": None,
            "name": name, "parent": parent, "local_transform": local.tolist(),
            "root_transform": root.tolist(), "path": self._component_path(parent) + "/" + name,
            "source_body_id": source_body_id, "volume_mm3": volume,
        }
        self.bodies[cid] = body
        return cid

    @transaction
    def add_origin(self, oid, cid, point=(0, 0, 0), z=(0, 0, 1), x=None):
        identifier(oid)
        self._component(cid)
        if oid in self.origins:
            raise JointError("duplicate origin")
        self.origins[oid] = {"component": cid, "frame": frame(point, z, x)}
        return oid

    @transaction
    def delete_origin(self, oid):
        if oid not in self.origins:
            raise JointError("unknown origin")
        if any(oid in (j["parent_origin"], j["child_origin"]) for j in self.joints.values()):
            raise JointError("origin is used by a joint")
        del self.origins[oid]

    @transaction
    def delete_component(self, cid):
        self._component(cid)
        if (any(p.get("parent") == cid for p in self.components.values())
                or any(cid in (j["parent"], j["child"]) for j in self.joints.values())
                or any(cid in pair for pair in self.contacts)
                or any(cid in (r["parent"], r["child"]) for r in self.constraints.values())):
            raise JointError("component is used by an assembly relationship")
        self.origins = {oid: origin for oid, origin in self.origins.items() if origin["component"] != cid}
        del self.components[cid]
        del self.bodies[cid]

    def _incoming(self, cid):
        for jid, j in self.joints.items():
            if j["child"] == cid and not j["suppressed"]:
                return jid
        return None

    def _add_joint(self, jid, kind, parent, child, parent_origin, child_origin):
        identifier(jid)
        if jid in self.joints or parent == child:
            raise JointError("duplicate joint or self relationship")
        aliases = {"rigid": "fixed", "slider": "prismatic", "ball": "spherical", "pin-slot": "pin_slot"}
        kind = aliases.get(kind, kind)
        if kind not in legacy.JOINT_KINDS:
            raise JointError("unknown joint type")
        a, b = self._origin(parent_origin, parent), self._origin(child_origin, child)
        if self._incoming(child):
            raise JointError("child already has a parent")
        if any(r["child"] == child for r in self.constraints.values()):
            raise JointError("child already has component constraints")
        walk = parent
        while walk is not None:
            if walk == child:
                raise JointError("closed loops are unsupported")
            incoming = self._incoming(walk)
            walk = self.joints[incoming]["parent"] if incoming else None
        if self.components[child]["grounded"]:
            world_a = matrix(self.components[parent]["pose"]) @ a
            world_b = matrix(self.components[child]["pose"]) @ b
            error = world_a[:3, 3] - world_b[:3, 3]
            if np.linalg.norm(error) > 1e-8 or (kind != "spherical" and not np.allclose(world_a, world_b, atol=1e-8)):
                raise JointError("grounded joint origins conflict")
            if not self.components[parent]["grounded"]:
                raise JointError("grounded child requires a grounded parent")
        names = {
            "fixed": (), "revolute": ("angle",), "prismatic": ("distance",),
            "cylindrical": ("angle", "slide"), "pin_slot": ("angle", "slide"),
            "planar": ("slide_x", "slide_y", "angle"), "spherical": ("rx", "ry", "rz"),
        }[kind]
        self.joints[jid] = {
            "kind": kind, "parent": parent, "child": child,
            "parent_origin": parent_origin, "child_origin": child_origin,
            "coordinates": dict.fromkeys(names, 0.0), "limits": {},
            "locked": False, "suppressed": False,
        }
        return jid

    @transaction
    def add_joint(self, jid, kind, parent, child, parent_origin, child_origin):
        return self._add_joint(jid, kind, parent, child, parent_origin, child_origin)

    @transaction
    def as_built(self, jid, kind, parent, child, world_origin):
        self._component(parent)
        self._component(child)
        if isinstance(world_origin, str):
            if world_origin not in self.origins:
                raise JointError("unknown as-built origin")
            origin = self.origins[world_origin]
            world = matrix(self.components[origin["component"]]["pose"]) @ matrix(origin["frame"])
        else:
            world = matrix(world_origin)
        ids = [identifier(jid + suffix) for suffix in ("_parent", "_child")]
        for oid, cid in zip(ids, (parent, child)):
            if oid in self.origins:
                raise JointError("duplicate generated origin")
            self.origins[oid] = {"component": cid, "frame": (np.linalg.inv(matrix(self.components[cid]["pose"])) @ world).tolist()}
        return self._add_joint(jid, kind, parent, child, *ids)

    def _motion_model(self, joint):
        kind = joint["kind"]
        if joint["locked"]:
            return pin.JointModelRZ(), [0.0], self._motion(joint)
        c = joint["coordinates"]
        rad = math.pi / 180
        if kind == "fixed":
            return pin.JointModelRZ(), [0.0], np.eye(4)
        if kind == "revolute":
            return pin.JointModelRZ(), [c["angle"] * rad], np.eye(4)
        if kind == "prismatic":
            return pin.JointModelPZ(), [c["distance"]], np.eye(4)
        if kind in ("cylindrical", "pin_slot"):
            composite = pin.JointModelComposite()
            composite.addJoint(pin.JointModelRZ())
            composite.addJoint(pin.JointModelPZ() if kind == "cylindrical" else pin.JointModelPX())
            return composite, [c["angle"] * rad, c["slide"]], np.eye(4)
        if kind == "planar":
            angle = c["angle"] * rad
            return pin.JointModelPlanar(), [c["slide_x"], c["slide_y"], math.cos(angle), math.sin(angle)], np.eye(4)
        rotation = pin.rpy.rpyToMatrix(np.array([c[k] for k in ("rx", "ry", "rz")]) * rad)
        return pin.JointModelSpherical(), pin.Quaternion(rotation).coeffs(), np.eye(4)

    def _motion(self, joint):
        unlocked = dict(joint, locked=False)
        model, values, _ = self._motion_model(unlocked)
        m = pin.Model()
        jid = m.addJoint(0, model, pin.SE3.Identity(), "motion")
        data = m.createData()
        pin.forwardKinematics(m, data, np.asarray(values))
        return data.oMi[jid].homogeneous.copy()

    def _rebuild(self):
        self._build_model()
        for relation in self.constraints.values():
            if relation["rank"] < 6:
                parent, child = relation["parent"], relation["child"]
                relative = np.linalg.inv(matrix(self.components[parent]["pose"])) @ matrix(self.components[child]["pose"])
                pose, _ = self._solve_relations(relative, relation["relations"])
                self.components[child]["pose"] = (matrix(self.components[parent]["pose"]) @ pose).tolist()
                self._build_model()
        for cid, part in self.components.items():
            if part.get("kind") == "internal":
                parent = part["parent"]
                parent_pose = np.eye(4) if parent == "ROOT" else matrix(self.components[parent]["pose"])
                part["local_transform"] = (np.linalg.inv(parent_pose) @ matrix(part["pose"])).tolist()
                part["root_transform"] = copy.deepcopy(part["pose"])
                part["path"] = self._component_path(cid)
        self._author_usd()

    def _build_model(self):
        model = pin.Model()
        model.name = self.name
        placements, offsets, pending = {}, {}, set(self.components)
        values = []
        while pending:
            progress = False
            for cid in list(self.components):
                if cid not in pending:
                    continue
                part = self.components[cid]
                incoming = self._incoming(cid)
                j = self.joints[incoming] if incoming else None
                if j and j["parent"] not in placements:
                    continue
                container = part.get("parent", "ROOT")
                if container != "ROOT" and container not in placements:
                    continue
                if part["grounded"]:
                    placements[cid], offsets[cid] = 0, matrix(part["pose"])
                    pending.remove(cid)
                    progress = True
                    continue
                if not j:
                    placement = se3(part["pose"])
                    jm, q = pin.JointModelFreeFlyer(), [0, 0, 0, 0, 0, 0, 1]
                    parent_id, offset = 0, np.eye(4)
                    if container != "ROOT":
                        local = matrix(part["local_transform"])
                        if not np.allclose(part["pose"], part["root_transform"], atol=1e-13, rtol=0):
                            local = np.linalg.inv(matrix(self.components[container]["pose"])) @ matrix(part["pose"])
                        placement = se3(offsets[container] @ local)
                        parent_id = placements[container]
                else:
                    a = self._origin(j["parent_origin"], j["parent"])
                    b = self._origin(j["child_origin"], cid)
                    if j["kind"] == "fixed" or j["locked"]:
                        hold = self._motion(j) if j["locked"] else np.eye(4)
                        placements[cid] = placements[j["parent"]]
                        offsets[cid] = offsets[j["parent"]] @ a @ hold @ np.linalg.inv(b)
                        pending.remove(cid)
                        progress = True
                        continue
                    jm, q, hold = self._motion_model(j)
                    parent_id = placements[j["parent"]]
                    placement = se3(offsets[j["parent"]] @ a @ hold)
                    offset = np.linalg.inv(b)
                mid = model.addJoint(parent_id, jm, placement, "component_" + cid)
                placements[cid], offsets[cid] = mid, offset
                values.extend(q)
                pending.remove(cid)
                progress = True
            if not progress:
                raise JointError("cyclic or unresolved assembly graph")
        data, q = model.createData(), np.asarray(values, dtype=float)
        pin.forwardKinematics(model, data, q)
        for cid, mid in placements.items():
            pose = data.oMi[mid].homogeneous @ offsets[cid]
            old = matrix(self.components[cid]["pose"])
            self.components[cid]["pose"] = (old if np.allclose(old, pose, atol=1e-13, rtol=0) else pose).tolist()
        self.model, self.data, self.q = model, data, q

    @transaction
    def rigid_group(self, gid, members):
        identifier(gid)
        if not isinstance(members, (list, tuple)) or len(set(members)) != len(members) or len(members) < 2:
            raise JointError("a rigid group requires at least two distinct members")
        for cid in members:
            self._component(cid)
        merged = list(members)
        removed = []
        changed = True
        while changed:
            changed = False
            for old_id, group in self.groups.items():
                if old_id not in removed and set(merged).intersection(group["members"]):
                    merged.extend(cid for cid in group["members"] if cid not in merged)
                    removed.append(old_id)
                    changed = True
        if gid in self.groups and gid not in removed:
            raise JointError("duplicate rigid group")
        for old_id in removed:
            old = self.groups.pop(old_id)
            for jid in old["joints"]:
                joint = self.joints.pop(jid)
                for oid in (joint["parent_origin"], joint["child_origin"]):
                    del self.origins[oid]
        leader = next((cid for cid in merged if self.components[cid]["grounded"]), merged[0])
        if any(self._incoming(cid) for cid in merged):
            raise JointError("detach existing joints before grouping components")
        generated = []
        for index, cid in enumerate(merged):
            if cid == leader:
                continue
            jid = identifier(f"{gid}_{index}")
            a, b = jid + "_p", jid + "_c"
            if a in self.origins or b in self.origins:
                raise JointError("duplicate group origin")
            self.origins[a] = {"component": leader, "frame": (
                np.linalg.inv(matrix(self.components[leader]["pose"])) @ matrix(self.components[cid]["pose"])
            ).tolist()}
            self.origins[b] = {"component": cid, "frame": np.eye(4).tolist()}
            self._add_joint(jid, "fixed", leader, cid, a, b)
            generated.append(jid)
        self.groups[gid] = {"members": merged, "leader": leader, "joints": generated,
                            "member_count": len(merged)}
        return len(merged)

    @transaction
    def move_group(self, gid, translation):
        if gid not in self.groups:
            raise JointError("unknown rigid group")
        shift = np.asarray(legacy._finite_vector(translation, 3, "group translation"))
        start = self._candidate()
        group = self.groups[gid]
        if self._incoming(group["leader"]):
            raise JointError("drive the group's parent joint instead of moving it directly")
        def move(candidate, t):
            for cid in group["members"]:
                pose = matrix(start.components[cid]["pose"])
                pose[:3, 3] += shift * t
                candidate.components[cid]["pose"] = pose.tolist()
            candidate._rebuild()
        move(self, 1.0)
        self._stop_at_contact(start, move, float(np.linalg.norm(shift)))

    @transaction
    def move_component(self, cid, pose):
        part = self._component(cid)
        if part["grounded"] or self._incoming(cid):
            raise JointError("only a free component can be positioned directly")
        target = se3(pose)
        start = self._candidate()
        initial = se3(part["pose"])
        delta = pin.log6(initial.inverse() * target).vector
        def move(candidate, t):
            candidate.components[cid]["pose"] = (initial * pin.exp6(delta * t)).homogeneous.tolist()
            candidate._rebuild()
        move(self, 1.0)
        self._stop_at_contact(start, move)

    def _relation_frame(self, value, cid):
        if isinstance(value, str):
            return self._origin(value, cid).tolist()
        return matrix(value).tolist()

    @staticmethod
    def _relation_residual(pose, relations):
        errors = []
        for relation in relations:
            a, b = matrix(relation["parent_frame"]), pose @ matrix(relation["child_frame"])
            normal = a[:3, 2]
            errors.extend(b[:3, 2] - normal)
            if relation["kind"] == "plane":
                errors.append(float(normal @ (b[:3, 3] - a[:3, 3])) - relation["distance"])
        return np.asarray(errors)

    @staticmethod
    def _jacobian(function, pose, eps=1e-6):
        return np.column_stack([
            (function((se3(pose) * pin.exp6(np.eye(6)[i] * eps)).homogeneous)
             - function((se3(pose) * pin.exp6(-np.eye(6)[i] * eps)).homogeneous)) / (2 * eps)
            for i in range(6)
        ])

    def _solve_relations(self, pose, relations):
        residual = lambda value: self._relation_residual(value, relations)
        for _ in range(80):
            error = residual(pose)
            jac = self._jacobian(residual, pose)
            if np.max(np.abs(error)) <= 1e-12:
                return pose, int(np.linalg.matrix_rank(jac, tol=1e-7))
            delta = np.linalg.lstsq(jac, -error, rcond=1e-9)[0]
            improved = False
            for fraction in (1.0, 0.5, 0.25, 0.125):
                trial = (se3(pose) * pin.exp6(delta * fraction)).homogeneous
                if np.linalg.norm(residual(trial)) < np.linalg.norm(error):
                    pose, improved = trial, True
                    break
            if not improved:
                break
        raise JointError("contradictory or unsolved component constraints")

    @transaction
    def constrain_components(self, rid, parent, child, relations):
        identifier(rid)
        self._component(parent)
        part = self._component(child)
        if (rid in self.constraints or parent == child or self._incoming(child)
                or any(r["child"] == child for r in self.constraints.values())):
            raise JointError("duplicate or incompatible component constraints")
        if not isinstance(relations, (list, tuple)) or not 1 <= len(relations) <= 32:
            raise JointError("expected 1..32 plane/axis relations")
        normalized = []
        for row in relations:
            if not isinstance(row, dict) or set(row) - {"kind", "parent_frame", "child_frame", "distance"}:
                raise JointError("invalid relation fields")
            if row.get("kind") not in ("plane", "axis"):
                raise JointError("expected a plane or axis relation")
            if row["kind"] == "axis" and "distance" in row:
                raise JointError("axis alignment does not accept distance")
            normalized.append({"kind": row["kind"],
                               "parent_frame": self._relation_frame(row.get("parent_frame"), parent),
                               "child_frame": self._relation_frame(row.get("child_frame"), child),
                               "distance": number(row.get("distance", 0.0))})
        relative = np.linalg.inv(matrix(self.components[parent]["pose"])) @ matrix(part["pose"])
        solved, rank = self._solve_relations(relative, normalized)
        if part["grounded"] and not np.allclose(solved, relative, atol=1e-8):
            raise JointError("grounded component conflicts with relations")
        part["pose"] = (matrix(self.components[parent]["pose"]) @ solved).tolist()
        if rank == 6:
            jid = identifier(rid + "_rigid")
            a, b = jid + "_p", jid + "_c"
            if a in self.origins or b in self.origins:
                raise JointError("duplicate constraint origin")
            self.origins[a] = {"component": parent, "frame": solved.tolist()}
            self.origins[b] = {"component": child, "frame": np.eye(4).tolist()}
            self._add_joint(jid, "fixed", parent, child, a, b)
        self.constraints[rid] = {"parent": parent, "child": child, "relations": normalized, "rank": rank}
        return rank

    @transaction
    def add_contact_set(self, pairs):
        if not isinstance(pairs, (list, tuple)) or not pairs:
            raise JointError("contact set requires component pairs")
        for pair in pairs:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2 or pair[0] == pair[1]:
                raise JointError("invalid contact pair")
            for cid in pair:
                self._component(cid)
                if self.bodies.get(cid) is None:
                    raise JointError("native geometry is required for contact operations")
                legacy._safe.validate_native_solid(self.bodies[cid])
            normalized = sorted(pair)
            if normalized not in self.contacts:
                self.contacts.append(normalized)
        if self._contact_geometry()[1] > 1e-9:
            raise JointError("contact set starts in penetration")

    def _contact_geometry(self):
        from OCP.BRepExtrema import BRepExtrema_DistShapeShape

        gaps, overlap = [], 0.0
        for left, right in self.contacts:
            if self.bodies.get(left) is None or self.bodies.get(right) is None:
                raise JointError("native geometry is required for contact operations")
            bodies = [legacy._safe.transform_native_solid(self.bodies[cid], self.components[cid]["pose"])
                      for cid in (left, right)]
            distance = BRepExtrema_DistShapeShape(bodies[0].raw, bodies[1].raw)
            distance.Perform()
            if not distance.IsDone():
                raise JointError("native contact distance failed")
            gaps.append(float(distance.Value()))
            overlap = max(overlap, legacy._safe.native_intersection_volume(*bodies))
        return min(gaps, default=math.inf), overlap

    def contact_distances(self):
        gap, overlap = self._contact_geometry()
        return {"gap_mm": gap, "overlap_mm3": overlap}

    def _travel_bound(self, start):
        radius = 1.0
        for cid, body in self.bodies.items():
            if body is None:
                continue
            mesh = legacy._safe.tessellate(body)
            vertices = np.array(mesh["positions"]).reshape(-1, 3)
            radius += float(np.max(np.linalg.norm(vertices, axis=1)))
            radius += float(np.linalg.norm(matrix(start.components[cid]["pose"])[:3, 3]))
        for origin in self.origins.values():
            radius += float(np.linalg.norm(matrix(origin["frame"])[:3, 3]))
        translation, rotation = 0.0, 0.0
        for cid in self.components:
            delta = pin.log6(se3(start.components[cid]["pose"]).inverse() * se3(self.components[cid]["pose"])).vector
            translation += float(np.linalg.norm(delta[:3]))
            rotation += float(np.linalg.norm(delta[3:]))
        for jid, joint in self.joints.items():
            for key, value in joint["coordinates"].items():
                delta = abs(value - start.joints[jid]["coordinates"][key])
                if key in ("angle", "rx", "ry", "rz"):
                    rotation += math.radians(delta)
                else:
                    translation += delta
        return 2 * (translation + rotation * (radius + translation))

    def _stop_at_contact(self, start, interpolate, bound=None):
        if not self.contacts:
            return
        speed = self._travel_bound(start) if bound is None else bound
        if speed <= 1e-12:
            return
        t = 0.0
        last = start
        for _ in range(1000):
            gap, overlap = last._contact_geometry()
            if overlap > 1e-9:
                raise JointError("contact trajectory starts in penetration")
            if gap <= 1e-7:
                self.__dict__.update(last.__dict__)
                return
            if t >= 1.0:
                return
            t = min(1.0, t + 0.9 * gap / speed)
            last = start._candidate()
            interpolate(last, t)
        raise JointError("contact trajectory did not converge")

    def measure_dof(self, parent, child, translation=10.0, angle=10.0):
        """Numerically fit six finite relative twists using actual FK parameters.

        Neither a joint kind's advertised DOF nor a solver badge is consulted.
        Returned rank is that of measured relative-pose derivatives. Each twist
        is fitted at the requested finite displacement, about the joint origin
        and along the parent component's axes (not the child body's centroid).
        """
        self._component(parent)
        self._component(child)
        if parent == child:
            raise JointError("DOF measurement requires different components")
        translation, angle = number(translation), number(angle)
        if translation <= 0 or angle <= 0:
            raise JointError("perturbation magnitudes must be positive")
        parameters = []
        for cid, part in self.components.items():
            if not part["grounded"] and not self._incoming(cid):
                parameters.extend(("pose", cid, i) for i in range(6))
        for jid, joint in self.joints.items():
            if not joint["locked"] and not joint["suppressed"] and not self.components[joint["child"]]["grounded"]:
                parameters.extend(("joint", jid, key) for key in joint["coordinates"])
        incoming = self._incoming(child)
        joint = self.joints[incoming] if incoming else None
        a, b = np.eye(4), np.eye(4)
        if joint and joint["parent"] == parent:
            a = self._origin(joint["parent_origin"], parent)
            b = self._origin(joint["child_origin"], child)
        def relative_pose(candidate):
            return se3(matrix(candidate.components[parent]["pose"]) @ a).inverse() * se3(
                matrix(candidate.components[child]["pose"]) @ b)
        base = relative_pose(self)
        def evaluate(values):
            candidate = self._candidate()
            pose_twists = {}
            for (kind, ident, key), value in zip(parameters, values):
                if kind == "pose":
                    pose_twists.setdefault(ident, np.zeros(6))[key] = value
                else:
                    factor = 180 / math.pi if key in ("angle", "rx", "ry", "rz") else 1.0
                    candidate.joints[ident]["coordinates"][key] += value * factor
            for cid, twist in pose_twists.items():
                candidate.components[cid]["pose"] = (se3(self.components[cid]["pose"]) * pin.exp6(twist)).homogeneous.tolist()
            for source in {link["source"] for link in candidate.links.values()}:
                candidate._propagate_link(source)
            candidate._rebuild()
            relative = relative_pose(candidate)
            return pin.log6(base.inverse() * relative).vector
        n = len(parameters)
        zero = np.zeros(n)
        eps = 1e-5
        jac = np.column_stack([(evaluate(np.eye(n)[i] * eps) - evaluate(zero)) / eps for i in range(n)]) if n else np.zeros((6, 0))
        rank = int(np.linalg.matrix_rank(jac, tol=1e-6)) if n else 0
        allowed, errors = {}, {}
        for i, label in enumerate(("Tx", "Ty", "Tz", "Rx", "Ry", "Rz")):
            target = np.eye(6)[i] * (translation if i < 3 else math.radians(angle))
            target[:3] = a[:3, :3].T @ target[:3]
            target[3:] = a[:3, :3].T @ target[3:]
            values = zero.copy()
            for _ in range(30):
                actual = evaluate(values)
                error = target - actual
                if np.linalg.norm(error) < 1e-7 or not n:
                    break
                tangent = np.column_stack([(evaluate(values + np.eye(n)[k] * eps) - actual) / eps for k in range(n)])
                delta = np.linalg.lstsq(tangent, error, rcond=1e-7)[0]
                if np.linalg.norm(delta) < 1e-9:
                    break
                values += delta
            errors[label] = float(np.linalg.norm(target - evaluate(values)))
            allowed[label] = errors[label] < 1e-6
        return {"rank": rank, "allowed": allowed, "errors": errors, "jacobian": jac.tolist()}

    def _validate_coordinates(self, joint, updates):
        if not updates or set(updates) - set(joint["coordinates"]):
            raise JointError("unknown or empty joint coordinates")
        result = {key: number(value, key) for key, value in updates.items()}
        for key, value in result.items():
            if key in joint["limits"]:
                lo, hi = joint["limits"][key]
                if (lo is not None and value < lo) or (hi is not None and value > hi):
                    raise JointError(f"{key} is outside its limits")
        return result

    def _set(self, jid, coordinates):
        joint = self._joint(jid, movable=True)
        if self.components[joint["child"]]["grounded"]:
            raise JointError("grounded component cannot move")
        if any(link["target"] == jid for link in self.links.values()):
            raise JointError("drive the source of the motion link")
        joint["coordinates"].update(self._validate_coordinates(joint, coordinates))
        self._propagate_link(jid)
        self._rebuild()

    def _propagate_link(self, source, visiting=None):
        visiting = set() if visiting is None else visiting
        if source in visiting:
            return
        visiting.add(source)
        for link in self.links.values():
            if link["source"] == source:
                joint = self._joint(source, movable=True)
                target = self._joint(link["target"], movable=True)
                value = joint["coordinates"][link["source_coordinate"]] * link["ratio"] + link["offset"]
                if link.get("owner_compatible_clamp"):
                    coordinate = link["target_coordinate"]
                    lower, upper = target["limits"].get(coordinate, (None, None))
                    default = 1e6 if coordinate == "distance" else 180.0
                    value = max(-default if lower is None else lower, value)
                    value = min(default if upper is None else upper, value)
                target["coordinates"].update(self._validate_coordinates(target, {link["target_coordinate"]: value}))
                self._propagate_link(link["target"], visiting=visiting)

    @transaction
    def set_coordinates(self, jid, **coordinates):
        start = self._candidate()
        self._set(jid, coordinates)
        self._stop_at_contact(start, lambda candidate, t: candidate._set(jid, {
            key: start.joints[jid]["coordinates"][key] + (value - start.joints[jid]["coordinates"][key]) * t
            for key, value in coordinates.items()
        }))

    @transaction
    def edit_joint(self, jid, *, limits):
        joint = self._joint(jid)
        if not isinstance(limits, dict) or not limits:
            raise JointError("limits must be a nonempty coordinate map")
        updated = copy.deepcopy(joint["limits"])
        for key, bounds in limits.items():
            if key not in joint["coordinates"] or not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
                raise JointError("invalid limit coordinate or interval")
            lo, hi = [number(v, "limit") for v in bounds]
            if lo > hi or not lo <= joint["coordinates"][key] <= hi:
                raise JointError("invalid limits or current pose outside interval")
            updated[key] = [lo, hi]
        joint["limits"] = updated

    @transaction
    def apply_transaction(self, operations):
        """Apply joint edits and motion as one atomic operation."""
        if not isinstance(operations, list) or not 1 <= len(operations) <= 100:
            raise JointError("transaction requires 1..100 operations")
        results = []
        for operation in operations:
            if not isinstance(operation, dict):
                raise JointError("transaction operations must be objects")
            action = operation.get("action")
            if not isinstance(action, str) or action not in {
                "lock_joint", "suppress_joint", "edit_joint", "drive", "animate"
            }:
                raise JointError(f"unsupported transaction action {action!r}")
            if action in {"lock_joint", "drive", "animate"} and self._joint(operation.get("jid"))["suppressed"]:
                raise JointError(f"joint {operation.get('jid')!r} is suppressed; cannot be locked or driven")
            arguments = {key: value for key, value in operation.items() if key != "action"}
            results.append(getattr(self, action)(**arguments))
        return results

    @transaction
    def lock_joint(self, jid, locked=True):
        joint = self._joint(jid)
        if type(locked) is not bool or joint["suppressed"]:
            raise JointError("suppression and locking are mutually exclusive")
        if any(jid in (link["source"], link["target"]) for link in self.links.values()):
            raise JointError("unlink the motion relationship before locking")
        joint["locked"] = locked

    @transaction
    def suppress_joint(self, jid, suppressed=True):
        joint = self._joint(jid)
        if type(suppressed) is not bool or (suppressed and joint["locked"]):
            raise JointError("suppression and locking are mutually exclusive")
        if any(jid in (link["source"], link["target"]) for link in self.links.values()):
            raise JointError("unlink the motion relationship before suppression")
        if any(jid in group["joints"] for group in self.groups.values()) or any(
                jid == rid + "_rigid" for rid in self.constraints):
            raise JointError("cannot suppress a group or component-constraint relationship")
        joint["suppressed"] = suppressed

    @transaction
    def add_motion_link(self, lid, source, target, ratio, offset=0.0,
                        source_coordinate="angle", target_coordinate="angle"):
        identifier(lid)
        a, b = self._joint(source, True), self._joint(target, True)
        if lid in self.links or source == target:
            raise JointError("duplicate or self motion link")
        if source_coordinate not in a["coordinates"] or target_coordinate not in b["coordinates"]:
            raise JointError("motion link requires movable coordinates")
        if any(link["target"] == target for link in self.links.values()):
            raise JointError("motion-link target already has a source")
        reachable, pending = set(), [target]
        while pending:
            current = pending.pop()
            if current == source:
                raise JointError("motion links cannot form a cycle")
            if current not in reachable:
                reachable.add(current)
                pending.extend(link["target"] for link in self.links.values() if link["source"] == current)
        self.links[lid] = {"source": source, "target": target, "ratio": number(ratio),
                           "offset": number(offset), "source_coordinate": source_coordinate,
                           "target_coordinate": target_coordinate}
        self._propagate_link(source)

    @staticmethod
    def _matches_native_contact_cubes(bodies, size):
        if any(body is None or body.backend != "occt" for body in bodies):
            return False
        try:
            from OCP.BinTools import BinTools, BinTools_FormatVersion
            from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
            from OCP.gp import gp_Pnt
            from OCP.Standard import Standard_Failure
        except ImportError:
            return False

        def binary_brep(shape):
            stream = BytesIO()
            BinTools.Write_s(shape, stream, False, False, BinTools_FormatVersion.BinTools_FormatVersion_VERSION_4)
            return stream.getvalue()

        # Match the full native shape of the known primitive, not a bounding box or tessellation.
        try:
            expected = binary_brep(BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), size, size, size).Shape())
            return bool(expected) and all(binary_brep(body.raw) == expected for body in bodies)
        except (AttributeError, TypeError, RuntimeError, Standard_Failure):
            return False

    def _drive_to_cube_contact(self, jid, coordinate, requested):
        joint = self.joints[jid]
        if (coordinate != "distance" or joint["kind"] != "prismatic" or joint["limits"]
                or self.groups or self.links or self.constraints or len(self.components) != 2
                or len(self.joints) != 1 or len(self.contacts) != 1):
            return False
        parent, child = joint["parent"], joint["child"]
        base, slider = self.components[parent], self.components[child]
        current = joint["coordinates"]["distance"]
        if (requested >= current or set(self.contacts[0]) != {parent, child}
                or not base["grounded"] or slider["grounded"]
                or any(part.get("parent", "ROOT") != "ROOT" or part.get("kind") for part in (base, slider))
                or base["pose"] != frame()):
            return False

        parent_origin = self.origins[joint["parent_origin"]]["frame"]
        child_origin = self.origins[joint["child_origin"]]["frame"]
        axial_frame = frame(z=(1, 0, 0), x=(0, 1, 0))
        offset = child_origin[0][3]
        if parent_origin != axial_frame or child_origin != frame((offset, 0, 0), z=(1, 0, 0), x=(0, 1, 0)):
            return False

        size = 10.0
        boundary = Fraction(size) + Fraction(offset)
        target = float(boundary)
        x = slider["pose"][0][3]
        # Here X = q - offset. The inward segment to the first face has X >= size throughout.
        if (Fraction(requested) > boundary or Fraction(current) < boundary or Fraction(target) != boundary
                or Fraction(x) != Fraction(current) - Fraction(offset)
                or slider["pose"] != frame((x, 0, 0))):
            return False
        if not self._matches_native_contact_cubes((self.bodies[parent], self.bodies[child]), size):
            return False

        stopped = self._candidate()
        stopped._set(jid, {"distance": target})
        if (stopped.components[parent]["pose"] != frame()
                or stopped.components[child]["pose"] != frame((size, 0, 0))):
            return False
        self.__dict__.update(stopped.__dict__)
        return True

    @transaction
    def drive(self, jid, coordinate, start, end, steps=2, restore=False):
        if type(steps) is not int or not 1 <= steps <= 100 or type(restore) is not bool:
            raise JointError("steps must be 1..100 and restore must be boolean")
        joint = self._joint(jid, True)
        start, end = number(start), number(end)
        self._validate_coordinates(joint, {coordinate: start})
        self._validate_coordinates(joint, {coordinate: end})
        initial = self._candidate()
        frames = []
        for value in np.linspace(start, end, steps + 1):
            if end <= start and self._drive_to_cube_contact(jid, coordinate, float(value)):
                frames.append(self.snapshot())
                break
            before = self._candidate()
            self._set(jid, {coordinate: float(value)})
            self._stop_at_contact(before, lambda candidate, t: candidate._set(jid, {
                coordinate: before.joints[jid]["coordinates"][coordinate]
                + (float(value) - before.joints[jid]["coordinates"][coordinate]) * t
            }))
            frames.append(self.snapshot())
            if abs(self.joints[jid]["coordinates"][coordinate] - value) > 1e-8:
                break
        if restore:
            self.__dict__.update(initial.__dict__)
        return frames

    def animate(self, jid, coordinate, start, end, steps=2, restore=True):
        return self.drive(jid, coordinate, start, end, steps, restore)

    def snapshot(self):
        return {
            "name": self.name,
            **{key: copy.deepcopy(getattr(self, key)) for key in (
                "components", "origins", "joints", "groups", "links", "constraints", "contacts")},
            "geometry": {
                cid: None if body is None else legacy._safe.tessellate(body)
                for cid, body in self.bodies.items()
            },
            "q": self.q.tolist(), "usd": self.stage.GetRootLayer().ExportToString(),
        }

    def definition(self):
        return {"name": self.name, **{
            key: copy.deepcopy(getattr(self, key)) for key in (
                "components", "origins", "joints", "groups", "links", "constraints", "contacts")
        }}

    def dof_summary(self):
        ranks = {}
        for jid, joint in self.joints.items():
            if joint["suppressed"]:
                ranks[jid] = 6
            elif joint["locked"] or self.components[joint["child"]]["grounded"]:
                ranks[jid] = 0
            else:
                base = se3(self._motion(joint))
                columns = []
                for key in joint["coordinates"]:
                    trial = copy.deepcopy(joint)
                    trial["coordinates"][key] += 1e-4
                    columns.append(pin.log6(base.inverse() * se3(self._motion(trial))).vector / 1e-4)
                ranks[jid] = int(np.linalg.matrix_rank(np.column_stack(columns), tol=1e-7)) if columns else 0
        return {"joints": ranks, "total": int(self.model.nv) - len(self.links) - sum(
            relation["rank"] for relation in self.constraints.values()
            if relation["rank"] < 6 and not self.components[relation["child"]]["grounded"]
        )}

    @classmethod
    def from_definition(cls, definition, bodies):
        """Validate persisted declarative state and rebuild FK on a new kernel."""
        return cls._from_scoped_definition(definition, bodies)

    @classmethod
    def _from_scoped_definition(cls, definition, bodies, *, owner_fields=False,
                                optional_geometry=False, enforce_caps=True):
        def shape(value, keys, label, optional=()):
            required = set(keys.split())
            if (type(value) is not dict or not required <= set(value)
                    or set(value) - required - set(optional)):
                raise JointError(f"invalid {label} fields")

        shape(definition, "name components origins joints groups links constraints contacts", "assembly")
        name = definition["name"]
        if not isinstance(name, str) or not name.strip() or len(name) > 100:
            raise JointError("invalid assembly name")
        caps = {"components": 100, "origins": 600, "joints": 200,
                "groups": 100, "links": 200, "constraints": 100}
        for key, cap in caps.items():
            if (type(definition[key]) is not dict
                    or (enforce_caps and len(definition[key]) > cap)):
                raise JointError(f"invalid {key} collection")
            for ident in definition[key]:
                if key == "origins":
                    if not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,65}", ident):
                        raise JointError("invalid joint origin identifier")
                else:
                    identifier(ident)
        if set(definition["components"]) != set(bodies):
            raise JointError("component sources do not match the assembly")
        candidate = cls(name)
        for cid, part in definition["components"].items():
            keys = "pose grounded"
            if part.get("kind") == "internal":
                keys += " kind external_link name parent local_transform root_transform path source_body_id volume_mm3"
            shape(part, keys, "component")
            if type(part["grounded"]) is not bool:
                raise JointError("invalid grounding flag")
            if bodies[cid] is None:
                if not optional_geometry:
                    raise JointError("component requires native geometry")
            else:
                legacy._safe.validate_native_solid(bodies[cid])
            candidate.components[cid] = copy.deepcopy(part)
            candidate.components[cid]["pose"] = matrix(part["pose"]).tolist()
        candidate.bodies = dict(bodies)
        paths = set()
        for cid, part in candidate.components.items():
            path = candidate._component_path(cid)
            if path in paths:
                raise JointError("duplicate component path")
            paths.add(path)
            if part.get("kind") != "internal":
                continue
            name, source = part["name"], part["source_body_id"]
            if (cid == "ROOT" or not isinstance(name, str) or not name.strip() or name != name.strip()
                    or "/" in name or len(name) > 100 or part["external_link"] is not None
                    or not isinstance(source, str) or not source.strip() or len(source) > 64):
                raise JointError("invalid internal component")
            parent_pose = np.eye(4) if part["parent"] == "ROOT" else matrix(candidate._component(part["parent"])["pose"])
            volume = legacy._safe.validate_native_solid(bodies[cid])
            if (path != part["path"] or not math.isclose(number(part["volume_mm3"]), volume, abs_tol=1e-9, rel_tol=1e-12)
                    or not np.allclose(matrix(part["root_transform"]), part["pose"], atol=1e-9, rtol=0)
                    or not np.allclose(parent_pose @ matrix(part["local_transform"]), part["pose"], atol=1e-9, rtol=0)):
                raise JointError("inconsistent internal component transform, path or volume")
        for oid, origin in definition["origins"].items():
            shape(origin, "component frame", "origin")
            candidate._component(origin["component"])
            candidate.origins[oid] = {"component": origin["component"], "frame": matrix(origin["frame"]).tolist()}
        coordinate_sets = {
            "fixed": (), "revolute": ("angle",), "prismatic": ("distance",),
            "cylindrical": ("angle", "slide"), "pin_slot": ("angle", "slide"),
            "planar": ("slide_x", "slide_y", "angle"), "spherical": ("rx", "ry", "rz"),
        }
        owner_clamped_coordinates = {}
        if owner_fields:
            for link in definition["links"].values():
                if type(link) is dict and link.get("owner_compatible_clamp") is True:
                    owner_clamped_coordinates.setdefault(link.get("target"), set()).add(
                        link.get("target_coordinate")
                    )
        for jid, joint in definition["joints"].items():
            shape(joint, "kind parent child parent_origin child_origin coordinates limits locked suppressed",
                  "joint", {"owner_axis", "owner_drive", "owner_limits"} if owner_fields else ())
            if not isinstance(joint["kind"], str) or joint["kind"] not in coordinate_sets:
                raise JointError("invalid joint type")
            if owner_fields:
                if "owner_axis" in joint:
                    axis = joint["owner_axis"]
                    if type(axis) not in (tuple, list) or len(axis) != 3:
                        raise JointError("invalid owner joint axis")
                    axis_values = [number(value, "owner joint axis") for value in axis]
                    if sum(value * value for value in axis_values) <= 1e-20:
                        raise JointError("invalid owner joint axis")
                if "owner_drive" in joint:
                    expected_drive = {"fixed": "linear", "prismatic": "linear",
                                      "spherical": "angular3"}.get(
                        joint["kind"], "angular"
                    )
                    if joint["owner_drive"] != expected_drive:
                        raise JointError("invalid owner joint drive")
                if "owner_limits" in joint:
                    owner_limits = joint["owner_limits"]
                    if (joint["kind"] not in ("fixed", "spherical")
                            or type(owner_limits) not in (list, tuple) or len(owner_limits) != 2):
                        raise JointError("invalid owner joint limits")
                    lower, upper = [None if value is None else number(value, "owner limit")
                                    for value in owner_limits]
                    if lower is not None and upper is not None and lower > upper:
                        raise JointError("reversed owner joint limits")
            if joint["parent"] == joint["child"]:
                raise JointError("self joint")
            candidate._origin(joint["parent_origin"], joint["parent"])
            candidate._origin(joint["child_origin"], joint["child"])
            if type(joint["locked"]) is not bool or type(joint["suppressed"]) is not bool or (joint["locked"] and joint["suppressed"]):
                raise JointError("invalid joint flags")
            shape(joint["coordinates"], " ".join(coordinate_sets[joint["kind"]]), "coordinates")
            if type(joint["limits"]) is not dict or set(joint["limits"]) - set(joint["coordinates"]):
                raise JointError("invalid coordinate limits")
            for key, bounds in joint["limits"].items():
                if type(bounds) not in ((list, tuple) if owner_fields else (list,)) or len(bounds) != 2:
                    raise JointError("invalid interval")
                lo, hi = [None if owner_fields and value is None else number(value, "limit")
                          for value in bounds]
                if lo is not None and hi is not None and lo > hi:
                    raise JointError("reversed limits")
            for value in joint["coordinates"].values():
                number(value, "coordinate")
            if joint["coordinates"]:
                validation_joint = joint
                clamped = owner_clamped_coordinates.get(jid, set())
                if clamped:
                    validation_joint = copy.deepcopy(joint)
                    for coordinate in clamped:
                        validation_joint["limits"].pop(coordinate, None)
                candidate._validate_coordinates(validation_joint, joint["coordinates"])
            candidate.joints[jid] = copy.deepcopy(joint)
        active_children = [j["child"] for j in candidate.joints.values() if not j["suppressed"]]
        if len(active_children) != len(set(active_children)):
            raise JointError("multiple active parent joints")
        for rid, relation in definition["constraints"].items():
            shape(relation, "parent child relations rank", "component constraint")
            candidate._component(relation["parent"])
            candidate._component(relation["child"])
            if any(other["child"] == relation["child"] for other in candidate.constraints.values()):
                raise JointError("child already has component constraints")
            if relation["parent"] == relation["child"] or type(relation["relations"]) is not list or not 1 <= len(relation["relations"]) <= 32:
                raise JointError("invalid component relations")
            rows = relation["relations"]
            for row in rows:
                shape(row, "kind parent_frame child_frame distance", "plane/axis relation")
                if row["kind"] not in ("plane", "axis"):
                    raise JointError("invalid relation kind")
                matrix(row["parent_frame"])
                matrix(row["child_frame"])
                number(row["distance"])
                if row["kind"] == "axis" and row["distance"] != 0:
                    raise JointError("axis relation cannot have distance")
            relative = np.linalg.inv(matrix(candidate.components[relation["parent"]]["pose"])) @ matrix(candidate.components[relation["child"]]["pose"])
            if np.max(np.abs(candidate._relation_residual(relative, rows))) > 1e-9:
                raise JointError("stored pose violates component constraints")
            _, rank = candidate._solve_relations(relative, rows)
            if type(relation["rank"]) is not int or relation["rank"] != rank:
                raise JointError("incorrect stored constraint rank")
            if rank == 6:
                rigid = candidate.joints.get(rid + "_rigid")
                if not rigid or rigid["kind"] != "fixed" or rigid["suppressed"] or (rigid["parent"], rigid["child"]) != (relation["parent"], relation["child"]):
                    raise JointError("fully constrained relation requires its rigid joint")
            elif candidate._incoming(relation["child"]):
                raise JointError("partial constraints require a free child")
            candidate.constraints[rid] = copy.deepcopy(relation)
        grouped = set()
        for gid, group in definition["groups"].items():
            shape(group, "members leader joints member_count", "rigid group")
            members = group["members"]
            if (type(members) is not list or len(members) < 2 or any(type(cid) is not str for cid in members)
                    or len(set(members)) != len(members) or grouped.intersection(members)
                    or type(group["member_count"]) is not int or group["member_count"] != len(members)
                    or group["leader"] not in members or type(group["joints"]) is not list):
                raise JointError("invalid rigid group members")
            for cid in members:
                candidate._component(cid)
            children = []
            for jid in group["joints"]:
                joint = candidate._joint(jid)
                if joint["kind"] != "fixed" or joint["suppressed"] or joint["parent"] != group["leader"]:
                    raise JointError("invalid rigid group joint")
                children.append(joint["child"])
            if sorted(children) != sorted(set(members) - {group["leader"]}):
                raise JointError("rigid group hierarchy does not match members")
            grouped.update(members)
            candidate.groups[gid] = copy.deepcopy(group)
        remaining = copy.deepcopy(definition["links"])
        while remaining:
            progressed = False
            for lid, link in list(remaining.items()):
                shape(link, "source target ratio offset source_coordinate target_coordinate", "motion link",
                      {"owner_compatible_clamp"} if owner_fields else ())
                if ("owner_compatible_clamp" in link
                        and type(link["owner_compatible_clamp"]) is not bool):
                    raise JointError("invalid owner motion-link clamp flag")
                a, b = candidate._joint(link["source"], True), candidate._joint(link["target"], True)
                for key, j in (("source_coordinate", a), ("target_coordinate", b)):
                    if not isinstance(link[key], str) or link[key] not in j["coordinates"]:
                        raise JointError("invalid linked coordinate")
                ratio, offset = number(link["ratio"]), number(link["offset"])
                expected = a["coordinates"][link["source_coordinate"]] * ratio + offset
                if (abs(b["coordinates"][link["target_coordinate"]] - expected) > 1e-9
                        and not link.get("owner_compatible_clamp")):
                    raise JointError("stored motion link targets conflict")
                if any(other["target"] == link["source"] for other in remaining.values()):
                    continue
                if any(other["target"] == link["target"] for other in candidate.links.values()):
                    raise JointError("multiple motion link sources")
                candidate.links[lid] = copy.deepcopy(link)
                del remaining[lid]
                progressed = True
            if not progressed:
                raise JointError("cyclic motion links")
        pairs = definition["contacts"]
        if type(pairs) is not list or (enforce_caps and len(pairs) > 1000):
            raise JointError("invalid contact pairs")
        for pair in pairs:
            if type(pair) is not list or len(pair) != 2 or pair[0] == pair[1]:
                raise JointError("invalid contact pair")
            for cid in pair:
                candidate._component(cid)
            if pair != sorted(pair) or pair in candidate.contacts:
                raise JointError("contact pairs must be canonical and unique")
            candidate.contacts.append(list(pair))
        before = copy.deepcopy(candidate.components)
        candidate._rebuild()
        for cid, part in before.items():
            if not np.allclose(part["pose"], candidate.components[cid]["pose"], atol=1e-9, rtol=0):
                raise JointError("stored world pose is inconsistent with assembly FK")
            candidate.components[cid]["pose"] = part["pose"]
        for joint in candidate.joints.values():
            if candidate.components[joint["child"]]["grounded"] and not joint["suppressed"]:
                if not candidate.components[joint["parent"]]["grounded"] or any(joint["coordinates"].values()):
                    raise JointError("grounded child conflicts with joint")
                a = matrix(candidate.components[joint["parent"]]["pose"]) @ candidate._origin(joint["parent_origin"], joint["parent"])
                b = matrix(candidate.components[joint["child"]]["pose"]) @ candidate._origin(joint["child_origin"], joint["child"])
                if not np.allclose(a[:3, 3], b[:3, 3], atol=1e-8, rtol=0) or (joint["kind"] != "spherical" and not np.allclose(a, b, atol=1e-8, rtol=0)):
                    raise JointError("grounded origins conflict")
        if candidate.contacts and candidate._contact_geometry()[1] > 1e-9:
            raise JointError("stored contact set is penetrating")
        candidate._author_usd()
        return candidate

    def _author_usd(self, *, owner_contract=False):
        stage = Usd.Stage.CreateInMemory()
        world = UsdGeom.Xform.Define(stage, "/World")
        if owner_contract:
            stage.SetMetadata(
                "comment",
                "UsdPhysics joint metadata for kinematic authoring; compound prims are not solver-equivalent constraints. Pin-Slot uses RZ then PX, with slide along rotated local X.",
            )
            UsdPhysics.ArticulationRootAPI.Apply(world.GetPrim())
        else:
            world.GetPrim().SetCustomDataByKey("kinematicOnly", True)
            world.GetPrim().SetCustomDataByKey("relationships", json.dumps({
                key: getattr(self, key) for key in ("origins", "groups", "links", "constraints", "contacts")
            }, sort_keys=True, allow_nan=False))
        for cid, part in self.components.items():
            xf = UsdGeom.Xform.Define(stage, "/World/" + cid)
            UsdPhysics.RigidBodyAPI.Apply(xf.GetPrim())
            if not owner_contract:
                UsdPhysics.RigidBodyAPI(xf.GetPrim()).CreateKinematicEnabledAttr(True)
            transform = Gf.Matrix4d(*matrix(part["pose"]).T.flatten().tolist())
            xf.AddTransformOp().Set(transform)
            if not owner_contract:
                xf.GetPrim().SetCustomDataByKey("grounded", part["grounded"])
                if part.get("kind") == "internal":
                    xf.GetPrim().SetCustomDataByKey("internalComponent", json.dumps({
                        key: part[key] for key in ("kind", "external_link", "parent", "path", "local_transform", "source_body_id", "volume_mm3")
                    }, sort_keys=True, allow_nan=False))
        UsdGeom.Xform.Define(stage, "/World/joints")

        def set_joint_locals(prim_joint, joint):
            for side, cid, oid in ((0, joint["parent"], joint["parent_origin"]),
                                    (1, joint["child"], joint["child_origin"])):
                local = self._origin(oid, cid)
                getattr(prim_joint, f"CreateLocalPos{side}Attr")().Set(Gf.Vec3f(*local[:3, 3]))
                getattr(prim_joint, f"CreateLocalRot{side}Attr")().Set(
                    legacy._gf_quaternion(local[:3, :3])
                )

        for jid, joint in self.joints.items():
            if owner_contract:
                path = f"/World/joints/{jid}"
                kind = joint["kind"]
                if kind in ("cylindrical", "pin_slot"):
                    for suffix, schema, coordinate, drive_name in (
                        ("rev", UsdPhysics.RevoluteJoint, "angle", "angular"),
                        ("slide", UsdPhysics.PrismaticJoint, "slide", "linear"),
                    ):
                        prim_joint = schema.Define(stage, path + "_" + suffix)
                        axis = "z" if suffix == "rev" or kind == "cylindrical" else "x"
                        prim_joint.CreateAxisAttr().Set(getattr(UsdGeom.Tokens, axis))
                        prim = prim_joint.GetPrim()
                        prim.SetCustomDataByKey("kinematicOnly", True)
                        prim.SetCustomDataByKey("kinematicKind", kind)
                        if kind == "pin_slot":
                            prim.SetCustomDataByKey(
                                "coordinateConvention", "RZ then PX; slide follows rotated local X"
                            )
                        prim_joint.CreateBody0Rel().SetTargets([Sdf.Path("/World/" + joint["parent"])])
                        prim_joint.CreateBody1Rel().SetTargets([Sdf.Path("/World/" + joint["child"])])
                        set_joint_locals(prim_joint, joint)
                        target = float(joint["coordinates"].get(coordinate, 0.0))
                        UsdPhysics.DriveAPI.Apply(prim, drive_name).CreateTargetPositionAttr(target)
                        if suffix == "rev":
                            lower, upper = joint["limits"].get("angle", (None, None))
                            if lower is not None:
                                prim_joint.CreateLowerLimitAttr(float(lower))
                            if upper is not None:
                                prim_joint.CreateUpperLimitAttr(float(upper))
                    continue

                if kind == "fixed":
                    prim_joint = UsdPhysics.FixedJoint.Define(stage, path)
                elif kind == "revolute":
                    prim_joint = UsdPhysics.RevoluteJoint.Define(stage, path)
                    prim_joint.CreateAxisAttr().Set(UsdGeom.Tokens.z)
                    lower, upper = joint["limits"].get("angle", (None, None))
                    if lower is not None:
                        prim_joint.CreateLowerLimitAttr(float(lower))
                    if upper is not None:
                        prim_joint.CreateUpperLimitAttr(float(upper))
                    UsdPhysics.DriveAPI.Apply(prim_joint.GetPrim(), "angular").CreateTargetPositionAttr(
                        float(joint["coordinates"]["angle"])
                    )
                elif kind == "prismatic":
                    prim_joint = UsdPhysics.PrismaticJoint.Define(stage, path)
                    prim_joint.CreateAxisAttr().Set(UsdGeom.Tokens.z)
                    lower, upper = joint["limits"].get("distance", (None, None))
                    if lower is not None:
                        prim_joint.CreateLowerLimitAttr(float(lower))
                    if upper is not None:
                        prim_joint.CreateUpperLimitAttr(float(upper))
                    UsdPhysics.DriveAPI.Apply(prim_joint.GetPrim(), "linear").CreateTargetPositionAttr(
                        float(joint["coordinates"]["distance"])
                    )
                elif kind == "planar":
                    prim_joint = UsdPhysics.Joint.Define(stage, path)
                    prim = prim_joint.GetPrim()
                    prim.SetCustomDataByKey("kinematicOnly", True)
                    prim.SetCustomDataByKey("kinematicKind", kind)
                    prim_joint.CreateBody0Rel().SetTargets([Sdf.Path("/World/" + joint["parent"])])
                    prim_joint.CreateBody1Rel().SetTargets([Sdf.Path("/World/" + joint["child"])])
                    prim_joint.CreateCollisionEnabledAttr(False)
                    set_joint_locals(prim_joint, joint)
                    for name, coordinate in (("rotZ", "angle"), ("transX", "slide_x"),
                                              ("transY", "slide_y")):
                        UsdPhysics.DriveAPI.Apply(prim, name).CreateTargetPositionAttr(
                            float(joint["coordinates"][coordinate])
                        )
                    lower, upper = joint["limits"].get("angle", (None, None))
                    if lower is not None or upper is not None:
                        limit = UsdPhysics.LimitAPI.Apply(prim, "rotZ")
                        if lower is not None:
                            limit.CreateLowAttr(float(lower))
                        if upper is not None:
                            limit.CreateHighAttr(float(upper))
                    UsdPhysics.DriveAPI.Apply(prim, "angular").CreateTargetPositionAttr(
                        float(joint["coordinates"]["angle"])
                    )
                    UsdPhysics.DriveAPI.Apply(prim, "linear").CreateTargetPositionAttr(
                        float(joint["coordinates"]["slide_x"])
                    )
                    continue
                else:
                    prim_joint = UsdPhysics.SphericalJoint.Define(stage, path)
                    prim_joint.CreateAxisAttr().Set(UsdGeom.Tokens.z)
                    for name, coordinate in (("rotX", "rx"), ("rotY", "ry"), ("rotZ", "rz")):
                        UsdPhysics.DriveAPI.Apply(prim_joint.GetPrim(), name).CreateTargetPositionAttr(
                            float(joint["coordinates"][coordinate])
                        )
                prim_joint.CreateBody0Rel().SetTargets([Sdf.Path("/World/" + joint["parent"])])
                prim_joint.CreateBody1Rel().SetTargets([Sdf.Path("/World/" + joint["child"])])
                prim_joint.CreateCollisionEnabledAttr(False)
                set_joint_locals(prim_joint, joint)
                continue

            types = {"fixed": UsdPhysics.FixedJoint, "revolute": UsdPhysics.RevoluteJoint,
                     "prismatic": UsdPhysics.PrismaticJoint, "spherical": UsdPhysics.SphericalJoint}
            schema = types.get(joint["kind"], UsdPhysics.Joint)
            prim_joint = schema.Define(stage, "/World/joints/" + jid)
            prim = prim_joint.GetPrim()
            prim.SetCustomDataByKey("kinematicOnly", True)
            prim.SetCustomDataByKey("kinematicKind", joint["kind"])
            if joint["kind"] == "pin_slot":
                prim.SetCustomDataByKey("coordinateConvention", "RZ then PX; slide follows rotated local X")
            prim.SetCustomDataByKey("locked", joint["locked"])
            prim_joint.CreateJointEnabledAttr(not joint["suppressed"])
            prim_joint.CreateBody0Rel().SetTargets([Sdf.Path("/World/" + joint["parent"])])
            prim_joint.CreateBody1Rel().SetTargets([Sdf.Path("/World/" + joint["child"])])
            set_joint_locals(prim_joint, joint)
            if joint["kind"] in ("revolute", "prismatic"):
                prim_joint.CreateAxisAttr("Z")
            for coordinate, value in joint["coordinates"].items():
                angular = coordinate in ("angle", "rx", "ry", "rz")
                name = {"angle": "angular", "distance": "linear", "rx": "rotX", "ry": "rotY",
                        "rz": "rotZ", "slide_x": "transX", "slide_y": "transY",
                        "slide": "transX" if joint["kind"] == "pin_slot" else "transZ"}[coordinate]
                UsdPhysics.DriveAPI.Apply(prim, name).CreateTargetPositionAttr(value)
                if coordinate in joint["limits"]:
                    lo, hi = joint["limits"][coordinate]
                    limit_name = "rotZ" if coordinate == "angle" else "transZ" if coordinate == "distance" else name
                    limit = UsdPhysics.LimitAPI.Apply(prim, limit_name)
                    if lo is not None:
                        limit.CreateLowAttr(lo)
                    if hi is not None:
                        limit.CreateHighAttr(hi)
                prim.SetCustomDataByKey("units_" + coordinate, "deg" if angular else "mm")
        self.stage = stage

    def author_usd(self, *, owner_contract=False):
        if owner_contract:
            self._author_usd(owner_contract=True)
            return self.stage
        if self.stage is None:
            self._author_usd()
        return self.stage

    def usda(self, *, owner_contract=False) -> str:
        return self.author_usd(owner_contract=owner_contract).GetRootLayer().ExportToString()

    def export_usd(self, path: str | Path, *, owner_contract=False) -> dict:
        dest = Path(path)
        previous_stage = self.stage
        previous_text = previous_stage.GetRootLayer().ExportToString() if previous_stage is not None else None
        temporary = None
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            stage = self.author_usd(owner_contract=owner_contract)
            descriptor, name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=dest.suffix, dir=dest.parent)
            os.close(descriptor)
            temporary = Path(name)
            if not stage.GetRootLayer().Export(str(temporary)):
                raise JointError(f"USD Export failed: {dest}")
            if not temporary.is_file() or temporary.stat().st_size <= 0:
                raise JointError(f"USD file missing/empty: {dest}")
            legacy._validate_exported_usd(temporary)
            text = temporary.read_text(encoding="utf-8", errors="ignore")
            size = temporary.stat().st_size
            os.replace(temporary, dest)
            temporary = None
        except Exception:
            self.stage = previous_stage
            if previous_stage is not None and previous_text is not None:
                if previous_stage.GetRootLayer().ExportToString() != previous_text:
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


class ScopedAssemblyAuthority:
    """One forest engine with source-scoped IDs and legacy projections."""

    _KINDS = ("components", "origins", "joints", "groups", "links", "constraints")

    def __init__(self, engine=None):
        self.engine = engine if engine is not None else Assembly()
        if not isinstance(self.engine, Assembly):
            raise TypeError("authority requires a kinematics Assembly")
        self._scopes = {}

    @staticmethod
    def _empty_aliases():
        return {kind: {} for kind in ScopedAssemblyAuthority._KINDS}

    @staticmethod
    def _component_paths(components):
        def path(cid, visited=()):
            if cid == "ROOT":
                return "ROOT"
            if cid in visited:
                raise JointError("cyclic component hierarchy")
            part = components[cid]
            if part.get("kind") != "internal":
                return "ROOT/" + cid
            return path(part["parent"], (*visited, cid)) + "/" + part["name"]

        for cid, part in components.items():
            if part.get("kind") == "internal":
                part["path"] = path(cid)

    @classmethod
    def _map_definition(cls, definition, aliases):
        mapped = copy.deepcopy(definition)
        components = {}
        internal_names = {}
        for old, part in mapped["components"].items():
            part = copy.deepcopy(part)
            if part.get("kind") == "internal" and part["parent"] != "ROOT":
                part["parent"] = aliases["components"][part["parent"]]
            if part.get("kind") == "internal":
                internal_names[old] = part["name"]
                part["name"] = "scoped_" + aliases["components"][old]
            components[aliases["components"][old]] = part
        cls._component_paths(components)

        origins = {}
        for old, row in mapped["origins"].items():
            row = copy.deepcopy(row)
            row["component"] = aliases["components"][row["component"]]
            origins[aliases["origins"][old]] = row

        joints = {}
        for old, row in mapped["joints"].items():
            row = copy.deepcopy(row)
            row["parent"] = aliases["components"][row["parent"]]
            row["child"] = aliases["components"][row["child"]]
            row["parent_origin"] = aliases["origins"][row["parent_origin"]]
            row["child_origin"] = aliases["origins"][row["child_origin"]]
            joints[aliases["joints"][old]] = row

        groups = {}
        for old, row in mapped["groups"].items():
            row = copy.deepcopy(row)
            row["members"] = [aliases["components"][cid] for cid in row["members"]]
            row["leader"] = aliases["components"][row["leader"]]
            row["joints"] = [aliases["joints"][jid] for jid in row["joints"]]
            groups[aliases["groups"][old]] = row

        links = {}
        for old, row in mapped["links"].items():
            row = copy.deepcopy(row)
            row["source"] = aliases["joints"][row["source"]]
            row["target"] = aliases["joints"][row["target"]]
            links[aliases["links"][old]] = row

        constraints = {}
        for old, row in mapped["constraints"].items():
            row = copy.deepcopy(row)
            row["parent"] = aliases["components"][row["parent"]]
            row["child"] = aliases["components"][row["child"]]
            constraints[aliases["constraints"][old]] = row

        mapped.update(components=components, origins=origins, joints=joints,
                      groups=groups, links=links, constraints=constraints,
                      contacts=[sorted(aliases["components"][cid] for cid in pair)
                                for pair in mapped["contacts"]])
        return mapped, internal_names

    @classmethod
    def _unmap_definition(cls, definition, aliases, name, orders, internal_names, only=None):
        if only is not None and only not in (*cls._KINDS, "contacts"):
            raise ValueError(f"invalid scoped projection field {only!r}")
        reverse_kinds = {
            None: cls._KINDS,
            "components": ("components",),
            "origins": ("components",),
            "joints": ("components", "origins"),
            "groups": ("components", "joints"),
            "links": ("joints",),
            "constraints": ("components",),
            "contacts": ("components",),
        }[only]
        reverse = {kind: {internal: old for old, internal in aliases[kind].items()}
                   for kind in reverse_kinds}
        projected = {"name": name}
        if only in (None, "components"):
            components = {}
            for old in orders["components"]:
                internal = aliases["components"][old]
                row = copy.deepcopy(definition["components"][internal])
                if row.get("kind") == "internal" and row["parent"] != "ROOT":
                    row["parent"] = reverse["components"][row["parent"]]
                if row.get("kind") == "internal":
                    row["name"] = internal_names[old]
                components[old] = row
            cls._component_paths(components)
            projected["components"] = components

        if only in (None, "origins"):
            origins = {}
            for old in orders["origins"]:
                internal = aliases["origins"][old]
                row = copy.deepcopy(definition["origins"][internal])
                row["component"] = reverse["components"][row["component"]]
                origins[old] = row
            projected["origins"] = origins

        if only in (None, "joints"):
            joints = {}
            for old in orders["joints"]:
                internal = aliases["joints"][old]
                row = copy.deepcopy(definition["joints"][internal])
                row["parent"] = reverse["components"][row["parent"]]
                row["child"] = reverse["components"][row["child"]]
                row["parent_origin"] = reverse["origins"][row["parent_origin"]]
                row["child_origin"] = reverse["origins"][row["child_origin"]]
                joints[old] = row
            projected["joints"] = joints

        if only in (None, "groups"):
            groups = {}
            for old in orders["groups"]:
                internal = aliases["groups"][old]
                row = copy.deepcopy(definition["groups"][internal])
                row["members"] = [reverse["components"][cid] for cid in row["members"]]
                row["leader"] = reverse["components"][row["leader"]]
                row["joints"] = [reverse["joints"][jid] for jid in row["joints"]]
                groups[old] = row
            projected["groups"] = groups

        if only in (None, "links"):
            links = {}
            for old in orders["links"]:
                internal = aliases["links"][old]
                row = copy.deepcopy(definition["links"][internal])
                row["source"] = reverse["joints"][row["source"]]
                row["target"] = reverse["joints"][row["target"]]
                links[old] = row
            projected["links"] = links

        if only in (None, "constraints"):
            constraints = {}
            for old in orders["constraints"]:
                internal = aliases["constraints"][old]
                row = copy.deepcopy(definition["constraints"][internal])
                row["parent"] = reverse["components"][row["parent"]]
                row["child"] = reverse["components"][row["child"]]
                constraints[old] = row
            projected["constraints"] = constraints

        if only in (None, "contacts"):
            selected = set(aliases["components"].values())
            actual_contacts = {tuple(pair) for pair in definition["contacts"] if set(pair) <= selected}
            contacts = [copy.deepcopy(pair) for pair in orders["contacts"]
                        if tuple(sorted(aliases["components"][cid] for cid in pair)) in actual_contacts]
            projected["contacts"] = contacts

        if only is not None:
            return projected[only]
        return projected

    def _allocate_aliases(self, scope, definition, excluded):
        token = hashlib.sha256(scope.encode("utf-8")).hexdigest()[:12]
        occupied = {ident for kind in self._KINDS
                    for ident in getattr(self.engine, kind)} - set(excluded)
        aliases = self._empty_aliases()
        counters = {kind: 0 for kind in self._KINDS}
        prefixes = {"components": "c", "origins": "o", "joints": "j",
                    "groups": "g", "links": "l", "constraints": "r"}

        def allocate(kind, old, forced=None):
            if forced is not None:
                internal = identifier(forced)
                if internal in occupied:
                    raise JointError("internal source-scoped identifier collision")
            else:
                base = f"scope_{token}_{prefixes[kind]}_{counters[kind]}"
                internal, suffix = base, 0
                while internal in occupied:
                    suffix += 1
                    internal = f"{base}_{suffix}"
                identifier(internal)
            aliases[kind][old] = internal
            occupied.add(internal)
            counters[kind] += 1

        for old in sorted(definition["constraints"]):
            allocate("constraints", old)
        for old, relation in definition["constraints"].items():
            if relation["rank"] == 6:
                joint_id = old + "_rigid"
                origin_ids = (joint_id + "_p", joint_id + "_c")
                scoped_joint = aliases["constraints"][old] + "_rigid"
                allocate("joints", joint_id, scoped_joint)
                for origin_id, side in zip(origin_ids, ("_p", "_c")):
                    allocate("origins", origin_id, scoped_joint + side)

        for kind in self._KINDS:
            if kind == "constraints":
                continue
            for old in sorted(definition[kind]):
                if old not in aliases[kind]:
                    allocate(kind, old)
        return aliases

    def import_scope(self, scope, definition, bodies, *, metadata=None, replace=False):
        return self._import_scope(scope, definition, bodies, metadata=metadata, replace=replace,
                                  owner_fields=False)

    def import_owner_scope(self, scope, owner, *, metadata=None, replace=False):
        owner_engine = getattr(owner, "engine", None)
        if not hasattr(owner, "_mesh_overrides"):
            raise TypeError("owner scope requires a joints.Assembly facade")
        if isinstance(owner_engine, ScopedAssemblyAdapter):
            source = owner_engine._candidate()
            if metadata is None:
                metadata = owner_engine._authority.scope_metadata(owner_engine._scope)
        elif isinstance(owner_engine, Assembly):
            source = owner_engine
        else:
            raise TypeError("owner scope requires a joints.Assembly facade")
        return self._import_scope(scope, source.definition(), source.bodies,
                                  metadata=metadata, replace=replace, owner_fields=True)

    def _import_scope(self, scope, definition, bodies, *, metadata, replace, owner_fields):
        identifier(scope)
        if scope in self._scopes and not replace:
            raise ValueError(f"scope {scope!r} already exists")
        if type(replace) is not bool:
            raise ValueError("replace must be a boolean")
        if metadata is not None and type(metadata) is not dict:
            raise ValueError("scope metadata must be an object")

        source = Assembly._from_scoped_definition(
            definition, bodies, owner_fields=owner_fields,
            optional_geometry=owner_fields, enforce_caps=True,
        )
        original = source.definition()
        orders = {kind: list(definition[kind]) for kind in self._KINDS}
        orders["contacts"] = copy.deepcopy(definition["contacts"])
        old_record = self._scopes.get(scope)
        excluded = set()
        base = self.engine.definition()
        merged_bodies = dict(self.engine.bodies)
        if old_record is not None:
            old_aliases = old_record["aliases"]
            for kind in self._KINDS:
                for internal in old_aliases[kind].values():
                    base[kind].pop(internal, None)
                    excluded.add(internal)
            old_components = set(old_aliases["components"].values())
            base["contacts"] = [pair for pair in base["contacts"]
                                if not old_components.intersection(pair)]
            for internal in old_components:
                merged_bodies.pop(internal, None)

        aliases = self._allocate_aliases(scope, original, excluded)
        mapped, internal_names = self._map_definition(original, aliases)
        for kind in self._KINDS:
            overlap = set(base[kind]).intersection(mapped[kind])
            if overlap:
                raise JointError(f"internal {kind} identifier collision")
            base[kind].update(mapped[kind])
        base["contacts"].extend(mapped["contacts"])
        merged_bodies.update({aliases["components"][cid]: body for cid, body in source.bodies.items()})

        candidate_definition = copy.deepcopy(base)
        candidate_definition["name"] = self.engine.name
        candidate_owner_fields = owner_fields or any(
            existing != scope and record["owner_fields"]
            for existing, record in self._scopes.items()
        )
        candidate = Assembly._from_scoped_definition(
            candidate_definition, merged_bodies,
            owner_fields=candidate_owner_fields,
            optional_geometry=any(body is None for body in merged_bodies.values()),
            enforce_caps=False,
        )
        record = {
            "aliases": aliases,
            "name": original["name"],
            "metadata": copy.deepcopy(metadata or {}),
            "orders": orders,
            "internal_names": internal_names,
            "owner_fields": owner_fields,
        }
        self.engine.__dict__.update(candidate.__dict__)
        self._scopes[scope] = record
        return copy.deepcopy(aliases)

    def project_scope(self, scope):
        if scope not in self._scopes:
            raise KeyError(scope)
        record = self._scopes[scope]
        definition = self._unmap_definition(
            self.engine.definition(), record["aliases"], record["name"],
            record["orders"], record["internal_names"],
        )
        bodies = {old: self.engine.bodies[record["aliases"]["components"][old]]
                  for old in record["orders"]["components"]}
        return definition, bodies

    def project_scope_field(self, scope, field):
        if scope not in self._scopes:
            raise KeyError(scope)
        record = self._scopes[scope]
        if field == "bodies":
            return {old: self.engine.bodies[record["aliases"]["components"][old]]
                    for old in record["orders"]["components"]}
        if field not in (*self._KINDS, "contacts"):
            raise ValueError(f"invalid scoped projection field {field!r}")
        return self._unmap_definition(
            {field: getattr(self.engine, field)}, record["aliases"], record["name"],
            record["orders"], record["internal_names"], only=field,
        )

    def project_snapshot(self, scope):
        definition, bodies = self.project_scope(scope)
        record = self._scopes[scope]
        return Assembly._from_scoped_definition(
            definition, bodies, owner_fields=record["owner_fields"],
            optional_geometry=True, enforce_caps=False,
        ).snapshot()

    def project_result(self, scope, result, kind=None):
        if scope not in self._scopes:
            raise KeyError(scope)
        aliases = self._scopes[scope]["aliases"]
        reverse = {category: {internal: old for old, internal in aliases[category].items()}
                   for category in self._KINDS}
        if kind is not None:
            if kind not in self._KINDS:
                raise ValueError("unknown result identifier kind")
            def map_known(value):
                if isinstance(value, str):
                    return reverse[kind].get(value, value)
                if isinstance(value, list):
                    return [map_known(item) for item in value]
                if isinstance(value, dict):
                    return {reverse[kind].get(key, key): map_known(item)
                            for key, item in value.items()}
                return copy.deepcopy(value)
            if (isinstance(result, dict)
                    and set(result).intersection(getattr(self.engine, kind))):
                if kind == "components":
                    record = self._scopes[scope]
                    return self._unmap_result(
                        {"components": result}, reverse, record["orders"],
                        record["internal_names"], record["name"],
                    )["components"]
                result = {
                    old: map_known(result[internal])
                    for old in self._scopes[scope]["orders"][kind]
                    for internal in (aliases[kind][old],)
                    if internal in result
                }
                return result
            return map_known(result)
        record = self._scopes[scope]
        return self._unmap_result(result, reverse, record["orders"],
                                  record["internal_names"], record["name"],
                                  snapshot_projector=lambda snapshot: self._project_captured_snapshot(
                                      scope, snapshot, reverse, record
                                  ))

    def _project_captured_snapshot(self, scope, snapshot, reverse, record):
        projected = self._unmap_result(
            snapshot, reverse, record["orders"], record["internal_names"], record["name"]
        )
        definition = {key: projected[key] for key in (
            "name", "components", "origins", "joints", "groups", "links",
            "constraints", "contacts",
        )}
        aliases = record["aliases"]
        bodies = {old: self.engine.bodies[aliases["components"][old]]
                  for old in record["orders"]["components"]}
        isolated = Assembly._from_scoped_definition(
            definition, bodies, owner_fields=record["owner_fields"],
            optional_geometry=True, enforce_caps=False,
        ).snapshot()
        isolated.update({key: value for key, value in projected.items() if key not in isolated})
        return isolated

    @staticmethod
    def _unmap_result(value, reverse, orders, internal_names, scope_name,
                      snapshot_projector=None):
        if isinstance(value, list):
            return [ScopedAssemblyAuthority._unmap_result(
                item, reverse, orders, internal_names, scope_name, snapshot_projector
            ) for item in value]
        if not isinstance(value, dict):
            return copy.deepcopy(value)
        if (snapshot_projector is not None
                and {"components", "geometry", "q", "usd"} <= set(value)):
            return snapshot_projector(value)
        projected = {}
        collection_kinds = {"components": "components", "geometry": "components",
                            "origins": "origins", "joints": "joints", "groups": "groups",
                            "links": "links", "constraints": "constraints"}
        for key, item in value.items():
            if key in collection_kinds and isinstance(item, dict):
                kind = collection_kinds[key]
                table = reverse[kind]
                source_to_internal = {old: internal for internal, old in table.items()}
                rows = {}
                for old in orders[kind]:
                    internal = source_to_internal[old]
                    if internal not in item:
                        continue
                    row = ScopedAssemblyAuthority._unmap_result(
                        item[internal], reverse, orders, internal_names, scope_name,
                        snapshot_projector,
                    )
                    if (kind == "components" and isinstance(row, dict)
                            and row.get("kind") == "internal"):
                        row["name"] = internal_names[old]
                    rows[old] = row
                projected[key] = rows
            elif key in {"component", "parent", "child", "leader"} and isinstance(item, str):
                projected[key] = reverse["components"].get(item, item)
            elif key in {"parent_origin", "child_origin"} and isinstance(item, str):
                projected[key] = reverse["origins"].get(item, item)
            elif key in {"source", "target"} and isinstance(item, str):
                projected[key] = reverse["joints"].get(item, item)
            elif key == "members" and isinstance(item, list):
                projected[key] = [reverse["components"].get(ident, ident) for ident in item]
            elif key == "joints" and isinstance(item, list):
                projected[key] = [reverse["joints"].get(ident, ident) for ident in item]
            elif key == "contacts" and isinstance(item, list):
                available = {
                    tuple(sorted(reverse["components"][ident] for ident in pair))
                    for pair in item if all(ident in reverse["components"] for ident in pair)
                }
                projected[key] = [copy.deepcopy(pair) for pair in orders["contacts"]
                                  if tuple(sorted(pair)) in available]
            else:
                projected[key] = ScopedAssemblyAuthority._unmap_result(
                    item, reverse, orders, internal_names, scope_name,
                    snapshot_projector,
                )
        if isinstance(projected.get("components"), dict):
            ScopedAssemblyAuthority._component_paths(projected["components"])
        if {"components", "geometry", "q", "usd"} <= set(value):
            projected["name"] = scope_name
        return projected

    def scope_metadata(self, scope):
        if scope not in self._scopes:
            raise KeyError(scope)
        return copy.deepcopy(self._scopes[scope]["metadata"])

    def capture_state(self):
        stage = self.engine.stage
        return {
            "engine_dict": self.engine.__dict__.copy(),
            "engine_stage": stage,
            "engine_stage_text": stage.GetRootLayer().ExportToString() if stage else None,
            "scopes": self._scopes.copy(),
        }

    def restore_state(self, state):
        self.engine.__dict__.clear()
        self.engine.__dict__.update(state["engine_dict"])
        self._scopes.clear()
        self._scopes.update(state["scopes"])
        stage = state["engine_stage"]
        if stage is not None and state["engine_stage_text"] is not None:
            if not stage.GetRootLayer().ImportFromString(state["engine_stage_text"]):
                raise JointError("could not restore canonical USD after failed scoped mutation")

    def replace_from(self, staged):
        if not isinstance(staged, ScopedAssemblyAuthority):
            raise TypeError("staged state must be a ScopedAssemblyAuthority")
        if staged is self:
            return
        state = self.capture_state()
        try:
            self.engine.__dict__.clear()
            self.engine.__dict__.update(staged.engine.__dict__)
            self._scopes.clear()
            self._scopes.update(copy.deepcopy(staged._scopes))
        except Exception:
            self.restore_state(state)
            raise

    def remove_scope(self, scope):
        if scope not in self._scopes:
            return False
        staged = ScopedAssemblyAuthority(Assembly(self.engine.name))
        for existing, record in self._scopes.items():
            if existing == scope:
                continue
            definition, bodies = self.project_scope(existing)
            staged._import_scope(
                existing, definition, bodies, metadata=record["metadata"],
                replace=False, owner_fields=record["owner_fields"],
            )
        self.replace_from(staged)
        return True

    def adapter(self, scope):
        return ScopedAssemblyAdapter(self, scope)


class ScopedAssemblyAdapter:
    """Live scope view that stages mutations before committing to its authority."""

    _MUTATING_HELPERS = {"_rebuild"}

    def __init__(self, authority, scope):
        if not isinstance(authority, ScopedAssemblyAuthority):
            raise TypeError("scoped adapter requires a ScopedAssemblyAuthority")
        if scope not in authority._scopes:
            raise KeyError(scope)
        object.__setattr__(self, "_authority", authority)
        object.__setattr__(self, "_scope", scope)

    @property
    def canonical_engine(self):
        return self._authority.engine

    @property
    def model(self):
        return self._authority.engine.model

    @property
    def data(self):
        return self._authority.engine.data

    @property
    def components(self):
        return self._authority.project_scope_field(self._scope, "components")

    @property
    def origins(self):
        return self._authority.project_scope_field(self._scope, "origins")

    @property
    def joints(self):
        return self._authority.project_scope_field(self._scope, "joints")

    @property
    def groups(self):
        return self._authority.project_scope_field(self._scope, "groups")

    @property
    def links(self):
        return self._authority.project_scope_field(self._scope, "links")

    @property
    def constraints(self):
        return self._authority.project_scope_field(self._scope, "constraints")

    @property
    def bodies(self):
        return self._authority.project_scope_field(self._scope, "bodies")

    @property
    def contacts(self):
        return self._authority.project_scope_field(self._scope, "contacts")

    @property
    def stage(self):
        return self._authority.engine.stage

    @stage.setter
    def stage(self, value):
        self._authority.engine.stage = value

    def _candidate(self):
        definition, bodies = self._authority.project_scope(self._scope)
        record = self._authority._scopes[self._scope]
        return Assembly._from_scoped_definition(
            definition, bodies, owner_fields=record["owner_fields"],
            optional_geometry=True, enforce_caps=False,
        )

    def commit_candidate(self, candidate):
        record = self._authority._scopes[self._scope]
        self._authority._import_scope(
            self._scope, candidate.definition(), candidate.bodies,
            metadata=record["metadata"], replace=True,
            owner_fields=record["owner_fields"],
        )

    def capture_state(self):
        return self._authority.capture_state()

    def restore_state(self, state):
        self._authority.restore_state(state)

    def _should_commit(self, name, method, args, kwargs):
        if name in {"drive", "animate"}:
            restore = kwargs.get("restore", name == "animate")
            if len(args) > 5:
                restore = args[5]
            return not restore
        if name in self._MUTATING_HELPERS:
            return True
        operation = getattr(method, "__func__", method)
        return hasattr(operation, "__wrapped__")

    def __getattr__(self, name):
        if name == "_candidate":
            return self._candidate
        if name == "_commit":
            return self.commit_candidate
        if name == "definition":
            return lambda: self._authority.project_scope(self._scope)[0]
        if name == "snapshot":
            return lambda: self._authority.project_snapshot(self._scope)
        candidate = self._candidate()
        value = getattr(candidate, name)
        if not callable(value):
            return value

        def invoke(*args, **kwargs):
            proposed = self._candidate()
            method = getattr(proposed, name)
            result = method(*args, **kwargs)
            if self._should_commit(name, method, args, kwargs):
                self.commit_candidate(proposed)
            return result

        return invoke

    def __setattr__(self, name, value):
        if name in {"_authority", "_scope"}:
            object.__setattr__(self, name, value)
            return
        if name == "stage":
            self._authority.engine.stage = value
            return
        proposed = self._candidate()
        setattr(proposed, name, value)
        self.commit_candidate(proposed)
