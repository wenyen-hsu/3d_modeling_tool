"""Transactional, open-forest assembly kinematics (no dynamics).

The original ``joints.Assembly`` remains the legacy document adapter. This
kernel owns component-local joint frames and explicit world poses; a Session
adapter can call its public operations without participating in transactions.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import math
import re
from functools import wraps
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
    def add_component(self, cid, body, pose=None, grounded=False):
        identifier(cid)
        if cid in self.components or type(grounded) is not bool:
            raise JointError("duplicate component or invalid grounding flag")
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
        if (any(cid in (j["parent"], j["child"]) for j in self.joints.values())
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
                if part["grounded"]:
                    placements[cid], offsets[cid] = 0, matrix(part["pose"])
                    pending.remove(cid)
                    progress = True
                    continue
                if not j:
                    placement = se3(part["pose"])
                    jm, q = pin.JointModelFreeFlyer(), [0, 0, 0, 0, 0, 0, 1]
                    parent_id, offset = 0, np.eye(4)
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
                if not lo <= value <= hi:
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

    def _propagate_link(self, source):
        for link in self.links.values():
            if link["source"] == source:
                joint = self._joint(source, movable=True)
                target = self._joint(link["target"], movable=True)
                value = joint["coordinates"][link["source_coordinate"]] * link["ratio"] + link["offset"]
                target["coordinates"].update(self._validate_coordinates(target, {link["target_coordinate"]: value}))
                self._propagate_link(link["target"])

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
            "geometry": {cid: legacy._safe.tessellate(body) for cid, body in self.bodies.items()},
            "q": self.q.tolist(), "usd": self.stage.GetRootLayer().ExportToString(),
        }

    def _author_usd(self):
        stage = Usd.Stage.CreateInMemory()
        world = UsdGeom.Xform.Define(stage, "/World")
        world.GetPrim().SetCustomDataByKey("kinematicOnly", True)
        world.GetPrim().SetCustomDataByKey("relationships", json.dumps({
            key: getattr(self, key) for key in ("origins", "groups", "links", "constraints", "contacts")
        }, sort_keys=True, allow_nan=False))
        for cid, part in self.components.items():
            xf = UsdGeom.Xform.Define(stage, "/World/" + cid)
            UsdPhysics.RigidBodyAPI.Apply(xf.GetPrim())
            UsdPhysics.RigidBodyAPI(xf.GetPrim()).CreateKinematicEnabledAttr(True)
            transform = Gf.Matrix4d(*matrix(part["pose"]).T.flatten().tolist())
            xf.AddTransformOp().Set(transform)
            xf.GetPrim().SetCustomDataByKey("grounded", part["grounded"])
        UsdGeom.Xform.Define(stage, "/World/joints")
        types = {"fixed": UsdPhysics.FixedJoint, "revolute": UsdPhysics.RevoluteJoint,
                 "prismatic": UsdPhysics.PrismaticJoint, "spherical": UsdPhysics.SphericalJoint}
        for jid, joint in self.joints.items():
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
            for side, cid, oid in ((0, joint["parent"], joint["parent_origin"]),
                                    (1, joint["child"], joint["child_origin"])):
                local = self._origin(oid, cid)
                getattr(prim_joint, f"CreateLocalPos{side}Attr")().Set(Gf.Vec3f(*local[:3, 3]))
                getattr(prim_joint, f"CreateLocalRot{side}Attr")().Set(legacy._gf_quaternion(local[:3, :3]))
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
                    limit.CreateLowAttr(lo)
                    limit.CreateHighAttr(hi)
                prim.SetCustomDataByKey("units_" + coordinate, "deg" if angular else "mm")
        self.stage = stage
