"""Transient, read-only selection of workbench entities."""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field

import numpy as np


KIND_LABELS = {
    "body": ("Bodies", "實體"),
    "body_edge": ("Body edges", "實體邊"),
    "body_face": ("Body faces", "實體面"),
    "body_vertex": ("Body vertices", "實體頂點"),
    "dimension": ("Dimensions", "尺寸"),
    "sketch_constraint": ("Sketch constraints", "草圖約束"),
    "sketch_point": ("Sketch points", "草圖點"),
    "sketch_curve": ("Sketch curves", "草圖曲線"),
    "sketch_profile": ("Sketch profiles", "草圖輪廓"),
    "work_geometry": ("Work geometry", "工作幾何"),
    "feature": ("Features", "特徵"),
    "component": ("Components", "元件"),
    "joint": ("Joints", "接頭"),
    "text": ("Text", "文字"),
    "joint_origin": ("Joint Origins", "接頭原點"),
    "mesh_body": ("Mesh bodies", "網格實體"),
    "mesh_face": ("Mesh faces", "網格面"),
    "mesh_face_group": ("Mesh Face Groups", "網格面群組"),
}
DIMENSION_KINDS = frozenset({
    "distance", "horizontal_distance", "vertical_distance", "radius", "diameter", "angle",
})


class SelectionRejected(ValueError):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


@dataclass
class FilterState:
    enabled_kinds: set[str] = field(default_factory=lambda: set(KIND_LABELS))
    select_through: bool = False

    def updated(self, data: dict) -> FilterState:
        if not isinstance(data, dict) or set(data) - {"enabled_kinds", "select_through"}:
            raise SelectionRejected("invalid_filter_state")
        kinds = data.get("enabled_kinds", sorted(self.enabled_kinds))
        through = data.get("select_through", self.select_through)
        if (not isinstance(kinds, list) or any(type(k) is not str or k not in KIND_LABELS for k in kinds)
                or type(through) is not bool):
            raise SelectionRejected("invalid_filter_state")
        return FilterState(set(kinds), through)

    def payload(self) -> dict:
        return {
            "enabled_kinds": sorted(self.enabled_kinds),
            "select_through": self.select_through,
            "kinds": [
                {"id": kind, "labels": {"en": labels[0], "zh-TW": labels[1]}}
                for kind, labels in KIND_LABELS.items()
            ],
        }


def _stable_id(prefix, value):
    digest = hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:20]
    return f"{prefix}:{digest}"


def body_vertices(mesh: dict) -> list[dict]:
    points = {}
    for edge in mesh.get("edge_frames", []):
        for endpoint in ("start", "end"):
            xyz = edge.get(endpoint)
            if xyz is not None:
                key = tuple(round(float(v), 9) + 0.0 for v in xyz)
                points[key] = list(key)
    return [{"id": _stable_id("vertex", xyz), "xyz": xyz} for _, xyz in sorted(points.items())]


def _xyz(sketch, uv):
    plane = sketch["plane"]
    origin = np.asarray(plane["origin"], dtype=float)
    x = np.asarray(plane["xdir"], dtype=float)
    y = np.cross(np.asarray(plane["normal"], dtype=float), x)
    return (origin + float(uv[0]) * x + float(uv[1]) * y).tolist()


def sketch_metadata(sketch: dict | None) -> dict:
    if not sketch:
        return {"profiles": [], "constraint_anchors": []}
    points = sketch.get("points", {})
    lines = sketch.get("lines", {})
    profiles = []

    def profile(boundary, polygon):
        if len(polygon) < 3:
            return
        area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(polygon, polygon[1:] + polygon[:1]))
        if abs(area) <= 1e-12:
            return
        profiles.append({"id": _stable_id("profile", sorted(boundary)),
                         "boundary_ids": sorted(boundary), "points3": [_xyz(sketch, p) for p in polygon]})

    adjacent = {}
    for lid, (a, b) in lines.items():
        adjacent.setdefault(a, []).append((lid, b))
        adjacent.setdefault(b, []).append((lid, a))
    for vertex, neighbors in adjacent.items():
        neighbors.sort(key=lambda entry: (
            float(np.arctan2(points[entry[1]][1] - points[vertex][1],
                             points[entry[1]][0] - points[vertex][0])), entry[0]))
    visited = set()
    for lid, (a, b) in sorted(lines.items()):
        for start in ((lid, a, b), (lid, b, a)):
            if start in visited:
                continue
            step, boundary, polygon = start, [], []
            while step not in visited:
                visited.add(step)
                edge, source, target = step
                boundary.append(edge)
                polygon.append(points[source])
                neighbors = adjacent[target]
                incoming = neighbors.index((edge, source))
                next_edge, following = neighbors[(incoming - 1) % len(neighbors)]
                step = (next_edge, target, following)
            area = sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(polygon, polygon[1:] + polygon[:1]))
            if step == start and area > 1e-12:
                profile(sorted(set(boundary)), polygon)
    for cid, circle in sorted(sketch.get("circles", {}).items()):
        center = np.asarray(points[circle["center"]])
        polygon = [(center + circle["r"] * np.array([np.cos(a), np.sin(a)])).tolist()
                   for a in np.linspace(0, 2 * np.pi, 64, endpoint=False)]
        profile([cid], polygon)
    for sid, spline in sorted(sketch.get("splines", {}).items()):
        if spline.get("closed"):
            profile([sid], spline.get("samples_uv", []))

    def entity_points(ident):
        if not isinstance(ident, str):
            return []
        if ident in points:
            return [points[ident]]
        if ident in lines:
            return [points[p] for p in lines[ident]]
        if ident in sketch.get("circles", {}):
            return [points[sketch["circles"][ident]["center"]]]
        spline = sketch.get("splines", {}).get(ident, {})
        return spline.get("samples_uv", [])

    anchors = []
    for constraint in sketch.get("constraints", []):
        locations = [p for key in ("a", "b", "c", "d", "entity", "line", "point", "circle")
                     for p in entity_points(constraint.get(key))]
        uv = np.mean(locations, axis=0).tolist() if locations else [0.0, 0.0]
        dimensional = constraint["kind"] in DIMENSION_KINDS
        anchor = {"id": constraint["id"], "kind": "dimension" if dimensional else "sketch_constraint",
                  "constraint_kind": constraint["kind"], "xyz": _xyz(sketch, uv)}
        if dimensional:
            anchor.update(value=constraint.get("value"), units="deg" if constraint["kind"] == "angle" else "mm")
        anchors.append(anchor)
    return {"profiles": sorted(profiles, key=lambda p: p["id"]), "constraint_anchors": anchors}


def _entity(kind, ident, **info):
    return {**copy.deepcopy(info), "kind": kind, "id": ident}


def _catalog(session):
    dag = session.dag
    result = {kind: {} for kind in KIND_LABELS}

    def add(kind, ident, **info):
        result[kind][ident] = _entity(kind, ident, **info)

    for bid, mesh in dag.body_meshes.items():
        add("body", bid)
        for kind, field_name in (("body_face", "face_frames"), ("body_edge", "edge_frames")):
            for frame in mesh.get(field_name, []):
                ident = f"{bid}:{kind}:{frame['id']}"
                add(kind, ident, owner=bid, local_id=frame["id"], frame=frame)
        for vertex in body_vertices(mesh):
            add("body_vertex", f"{bid}:{vertex['id']}", owner=bid, xyz=vertex["xyz"])
    sketch = session._sketch_payload()
    if sketch:
        owner = sketch.get("node_id")
        for pid, xyz in sketch.get("points3", {}).items():
            add("sketch_point", pid, owner=owner, xyz=xyz)
        for tid, text in sketch.get("texts", {}).items():
            add("text", tid, owner=owner, **copy.deepcopy(text))
        for collection in ("lines", "circles", "splines"):
            for cid in sketch.get(collection, {}):
                add("sketch_curve", cid, owner=owner, curve_kind=collection)
        metadata = sketch_metadata(sketch)
        for profile in metadata["profiles"]:
            add("sketch_profile", profile["id"], owner=owner,
                **{k: v for k, v in profile.items() if k != "id"})
        for anchor in metadata["constraint_anchors"]:
            add(anchor["kind"], anchor["id"], owner=owner,
                **{k: v for k, v in anchor.items() if k not in ("id", "kind")})
    for collection in ("planes", "axes", "points"):
        for name, geometry in getattr(dag.works, collection).items():
            add("work_geometry", f"{collection}:{name}", geometry_kind=collection, geometry=geometry)
    for nid in dag.order:
        add("feature", nid, operation=dag.nodes[nid].op)
    assembly = getattr(session, "assembly", None)
    if assembly:
        for pid in assembly.parts:
            add("component", pid)
        for ident, xyz in assembly.joint_origins.items():
            add("joint_origin", ident, xyz=list(xyz))
        for jid, joint in assembly.joints.items():
            add("joint", jid, joint_kind=joint.kind, parent=joint.parent, child=joint.child,
                xyz=list(joint.origin), axis=list(joint.axis))
    return result


def _resolve_mesh(bodies, kind, ident):
    if kind == "mesh_body":
        if ident in bodies:
            return {"kind": kind, "id": ident}
    elif kind == "mesh_face_group":
        owner, separator, local = ident.rpartition(":mesh_face_group:")
        body = bodies.get(owner)
        if separator and body and local in body.get("face_groups", {}):
            indices = list(body["face_groups"][local])
            return {"kind": kind, "id": ident, "owner": owner, "local_id": local,
                    "members": [f"t{i}" for i in indices], "triangle_indices": indices}
    else:
        owner, separator, local = ident.rpartition(":mesh_face:")
        body = bodies.get(owner)
        if (separator and body and local.startswith("t") and local[1:].isascii() and local[1:].isdigit()
                and len(local) <= len(str(len(body["triangles"]))) + 1):
            index = int(local[1:])
            if local == f"t{index}" and index < len(body["triangles"]):
                indices = body["triangles"][index]
                points = np.asarray([body["vertices"][i] for i in indices], dtype=float)
                normal = np.cross(points[1] - points[0], points[2] - points[0])
                length = float(np.linalg.norm(normal))
                if length:
                    normal /= length
                return {"kind": kind, "id": ident, "owner": owner, "local_id": local,
                        "vertex_ids": [f"v{i}" for i in indices], "vertices": points.tolist(),
                        "normal": normal.tolist()}
    raise SelectionRejected("entity_not_found")


def resolve(session, kind, ident, state: FilterState | None = None) -> dict:
    if type(kind) is not str or kind not in KIND_LABELS:
        raise SelectionRejected("unknown_kind")
    state = state or session.selection_filters
    if kind not in state.enabled_kinds:
        raise SelectionRejected("kind_disabled")
    if kind.startswith("mesh_") and not getattr(session.dag, "mesh_bodies", None):
        raise SelectionRejected("kind_unavailable")
    if type(ident) is not str or not ident:
        raise SelectionRejected("invalid_id")
    if kind.startswith("mesh_"):
        return _resolve_mesh(session.dag.mesh_bodies, kind, ident)
    entity = _catalog(session)[kind].get(ident)
    if entity is None:
        raise SelectionRejected("entity_not_found")
    return entity


def _vector(value):
    if not isinstance(value, list) or len(value) != 3 or any(type(v) not in (int, float) for v in value):
        raise SelectionRejected("invalid_ray")
    try:
        vector = np.asarray(value, dtype=float)
    except (OverflowError, ValueError, TypeError) as exc:
        raise SelectionRejected("invalid_ray") from exc
    if not np.isfinite(vector).all():
        raise SelectionRejected("invalid_ray")
    return vector


def _ray_hit(mesh, origin, direction):
    positions = np.asarray(mesh.get("positions", []), dtype=float).reshape(-1, 3)
    indices = np.asarray(mesh.get("indices", []), dtype=int).reshape(-1, 3)
    if not len(indices):
        return None
    triangles = positions[indices]
    e1, e2 = triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
    h = np.cross(direction, e2)
    determinant = np.einsum("ij,ij->i", e1, h)
    valid = np.abs(determinant) > 1e-12
    inverse = np.divide(1.0, determinant, out=np.zeros_like(determinant), where=valid)
    s = origin - triangles[:, 0]
    u = inverse * np.einsum("ij,ij->i", s, h)
    q = np.cross(s, e1)
    v = inverse * (q @ direction)
    distance = inverse * np.einsum("ij,ij->i", e2, q)
    valid &= (u >= -1e-10) & (v >= -1e-10) & (u + v <= 1 + 1e-10) & (distance >= 0)
    hits = np.flatnonzero(valid)
    if not len(hits):
        return None
    triangle = int(hits[np.argmin(distance[hits])])
    return float(distance[triangle]), triangle


def pick_ray(session, origin, direction, state: FilterState | None = None) -> list[dict]:
    state = state or session.selection_filters
    origin, direction = _vector(origin), _vector(direction)
    norm = float(np.linalg.norm(direction))
    if not np.isfinite(norm) or norm < 1e-12:
        raise SelectionRejected("invalid_ray")
    direction = direction / norm
    hits = []
    assembly = getattr(session, "assembly", None)
    meshes = ((pid, assembly.world_mesh(pid)) for pid in assembly.parts) if assembly else session.dag.body_meshes.items()
    for owner, mesh in meshes:
        hit = _ray_hit(mesh, origin, direction)
        if hit:
            distance, triangle = hit
            if assembly:
                kind, ident = "component", owner
            elif "body" in state.enabled_kinds:
                kind, ident = "body", owner
            else:
                kind = "body_face"
                ident = f"{owner}:body_face:{mesh['tri_face_ids'][triangle]}"
            hits.append({"kind": kind, "id": ident, "distance": distance,
                         "xyz": (origin + distance * direction).tolist()})
    for owner, mesh in getattr(session.dag, "mesh_bodies", {}).items():
        hit = _ray_hit({"positions": mesh["vertices"], "indices": mesh["triangles"]}, origin, direction)
        if hit:
            distance, triangle = hit
            group = next((gid for gid, members in sorted(mesh.get("face_groups", {}).items()) if triangle in members), None)
            if "mesh_body" in state.enabled_kinds:
                kind, ident = "mesh_body", owner
            elif "mesh_face_group" in state.enabled_kinds and group is not None:
                kind, ident = "mesh_face_group", f"{owner}:mesh_face_group:{group}"
            else:
                kind, ident = "mesh_face", f"{owner}:mesh_face:t{triangle}"
            hits.append({"kind": kind, "id": ident, "distance": distance,
                         "xyz": (origin + distance * direction).tolist()})
    hits.sort(key=lambda hit: (hit["distance"], hit["id"]))
    if not hits:
        raise SelectionRejected("no_hit")
    candidates = hits if state.select_through else hits[:1]
    filtered = []
    for hit in candidates:
        if hit["kind"] in state.enabled_kinds:
            filtered.append({**resolve(session, hit["kind"], hit["id"], state),
                             "distance": hit["distance"], "xyz": hit["xyz"]})
    if not filtered:
        raise SelectionRejected("occluder_filtered_out")
    return filtered
