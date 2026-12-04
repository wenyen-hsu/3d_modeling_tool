"""Pure mesh edits in mm; triangle/vertex ids are local to each returned mesh.

Face-group ids survive edits where possible. New triangles inherit their source
group; a hole patch gets a new group. Components are returned in first-face order.
Signed volume is an algebraic measurement, not a claim of solid volume. Inspect
watertight/consistent orientation before using it as such.
"""

from __future__ import annotations

import math
import re
from collections import deque

import mesh_import as _mesh
import safe as _safe


class MeshOperationError(ValueError):
    pass


def _checked(mesh):
    try:
        return _mesh.validate_canonical_mesh(mesh)
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        raise MeshOperationError(f"invalid canonical mesh: {exc}") from None


def _partitioned(mesh):
    try:
        return _mesh.face_groups_to_partition(mesh)
    except _mesh.MeshImportError as exc:
        raise MeshOperationError(str(exc)) from None


def _number(value, label):
    if type(value) not in (int, float):
        raise MeshOperationError(f"{label} must be a finite number")
    try:
        result = float(value)
    except OverflowError:
        raise MeshOperationError(f"{label} must be a finite number") from None
    if not math.isfinite(result):
        raise MeshOperationError(f"{label} must be a finite number")
    return result


def _point(value, label):
    if type(value) not in (list, tuple) or len(value) != 3:
        raise MeshOperationError(f"{label} must contain three coordinates")
    point = [_number(x, label) for x in value]
    if any(abs(x) > _mesh.MAX_COORDINATE_MM for x in point):
        raise MeshOperationError(f"{label} is outside the supported coordinate range")
    return point


def _id(value, prefix, count):
    if (type(value) is not str or len(value) > 8
            or not re.fullmatch(prefix + r"(?:0|[1-9]\d*)", value)):
        raise MeshOperationError(f"expected {prefix}<index> id")
    index = int(value[1:])
    if index >= count:
        raise MeshOperationError(f"unknown {prefix} id {value}")
    return index


def _ids(values, prefix, count):
    if type(values) not in (list, tuple) or not values:
        raise MeshOperationError("selection must be a nonempty list of ids")
    indices = [_id(value, prefix, count) for value in values]
    if len(set(indices)) != len(indices):
        raise MeshOperationError("selection contains duplicate ids")
    return indices


def _sub(a, b):
    return [a[i] - b[i] for i in range(3)]


def _dot(a, b):
    return math.fsum(x * y for x, y in zip(a, b))


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _norm(a):
    return math.sqrt(_dot(a, a))


def _normal(vertices, face):
    a, b, c = (vertices[i] for i in face)
    return _cross(_sub(b, a), _sub(c, a))


def _unit(vector):
    length = _norm(vector)
    if length <= 1e-14:
        raise MeshOperationError("zero-area face or collinear alignment points")
    return [x / length for x in vector]


def _edges(triangles):
    result = {}
    for index, face in enumerate(triangles):
        for a, b in zip(face, face[1:] + face[:1]):
            result.setdefault(tuple(sorted((a, b))), []).append((index, a, b))
    return result


def _components(triangles):
    incident = {}
    for index, face in enumerate(triangles):
        for vertex in face:
            incident.setdefault(vertex, []).append(index)
    seen, expanded, result = set(), set(), []
    for start in range(len(triangles)):
        if start in seen:
            continue
        seen.add(start)
        queue, component = [start], []
        while queue:
            face = queue.pop()
            component.append(face)
            for vertex in triangles[face]:
                if vertex in expanded:
                    continue
                expanded.add(vertex)
                for neighbor in incident[vertex]:
                    if neighbor not in seen:
                        seen.add(neighbor)
                        queue.append(neighbor)
        result.append(sorted(component))
    return result


def _loops(edges):
    adjacency = {}
    for a, b in edges:
        adjacency.setdefault(a, []).append(b)
        adjacency.setdefault(b, []).append(a)
    if any(len(neighbors) != 2 for neighbors in adjacency.values()):
        raise MeshOperationError("boundary is branched or not a simple closed loop")
    remaining, loops = set(adjacency), []
    while remaining:
        start = min(remaining)
        loop, previous, current = [], None, start
        while True:
            if current not in remaining:
                raise MeshOperationError("boundary is not a simple closed loop")
            remaining.remove(current)
            loop.append(current)
            following = min(v for v in adjacency[current] if v != previous)
            previous, current = current, following
            if current == start:
                break
        loops.append(loop)
    return loops


def _orientable(triangles, edges):
    links = {}
    for face in triangles:
        for i, vertex in enumerate(face):
            a, b = face[(i + 1) % 3], face[(i + 2) % 3]
            link = links.setdefault(vertex, {})
            link.setdefault(a, []).append(b)
            link.setdefault(b, []).append(a)
    for link in links.values():
        if any(len(neighbors) > 2 for neighbors in link.values()):
            return False
        reached, queue = set(), [next(iter(link))]
        while queue:
            vertex = queue.pop()
            if vertex not in reached:
                reached.add(vertex)
                queue.extend(link[vertex])
        if len(reached) != len(link):
            return False
    adjacency = [[] for _ in triangles]
    for incidences in edges.values():
        if len(incidences) > 2:
            return False
        if len(incidences) == 2:
            (i, a, b), (j, c, d) = incidences
            flip = (a == c and b == d)
            adjacency[i].append((j, flip))
            adjacency[j].append((i, flip))
    parity = {}
    for start in range(len(triangles)):
        if start in parity:
            continue
        parity[start] = False
        queue = [start]
        while queue:
            i = queue.pop()
            for j, flip in adjacency[i]:
                expected = parity[i] ^ flip
                if j in parity:
                    if parity[j] != expected:
                        return False
                else:
                    parity[j] = expected
                    queue.append(j)
    return True


def measure_mesh(mesh: dict) -> dict:
    """Measure indexed topology (components share vertices, loops use v ids).

    Non-simple boundaries have boundary_loops=None rather than invented loops.
    Orientable means winding *can* be consistent, not that it currently is.
    """
    mesh = _checked(mesh)
    vertices, triangles = mesh["vertices"], mesh["triangles"]
    edges = _edges(triangles)
    boundary = [edge for edge, uses in edges.items() if len(uses) == 1]
    try:
        loops = [[f"v{i}" for i in loop] for loop in _loops(boundary)]
    except MeshOperationError:
        loops = None
    warnings = _mesh._topology_warnings(vertices, triangles)
    orientable = _orientable(triangles, edges)
    return {
        "signed_volume": math.fsum(_dot(vertices[a], _cross(vertices[b], vertices[c])) / 6
                                   for a, b, c in triangles),
        "area": math.fsum(_norm(_normal(vertices, face)) / 2 for face in triangles),
        "boundary_edge_count": len(boundary),
        "free_edge_count": len(boundary),
        "boundary_loops": loops,
        "connected_components": [[f"t{i}" for i in part] for part in _components(triangles)],
        "watertight": all(len(uses) == 2 for uses in edges.values()) and not warnings and orientable,
        "orientable": orientable,
        "consistently_oriented": not _mesh._orientation_warnings(triangles),
        "max_edge_length": max(_norm(_sub(vertices[a], vertices[b])) for a, b in edges),
        "bbox": _mesh._bbox(vertices),
    }


def signed_volume(mesh: dict) -> float:
    return measure_mesh(mesh)["signed_volume"]


def area(mesh: dict) -> float:
    return measure_mesh(mesh)["area"]


def boundary_edge_count(mesh: dict) -> int:
    return measure_mesh(mesh)["boundary_edge_count"]


def free_edge_count(mesh: dict) -> int:
    return boundary_edge_count(mesh)


def boundary_loops(mesh: dict) -> list[list[str]]:
    loops = measure_mesh(mesh)["boundary_loops"]
    if loops is None:
        raise MeshOperationError("boundary is branched or not a simple closed loop")
    return loops


def connected_components(mesh: dict) -> list[list[str]]:
    return measure_mesh(mesh)["connected_components"]


def is_watertight(mesh: dict) -> bool:
    return measure_mesh(mesh)["watertight"]


def is_orientable(mesh: dict) -> bool:
    return measure_mesh(mesh)["orientable"]


def max_edge_length(mesh: dict) -> float:
    return measure_mesh(mesh)["max_edge_length"]


def _group_labels(mesh):
    mesh = _partitioned(mesh)
    labels = [None] * len(mesh["triangles"])
    for group in mesh.get("face_groups", []):
        for face in group["triangles"]:
            labels[int(face[1:])] = group["id"]
    return labels


def _fresh_group_id(existing, stem="fg"):
    index = 0
    while f"{stem}{index}" in existing:
        index += 1
    return f"{stem}{index}"


def _result(mesh, vertices, triangles, parents=None, compact=False):
    output = dict(mesh)
    if compact:
        used = sorted({i for face in triangles for i in face})
        mapping = {old: new for new, old in enumerate(used)}
        vertices = [vertices[i] for i in used]
        triangles = [[mapping[i] for i in face] for face in triangles]
    output["vertices"], output["triangles"] = vertices, triangles
    if not vertices or not triangles:
        raise MeshOperationError("operation would leave an empty mesh")
    if len(vertices) > _mesh.MAX_VERTICES or len(triangles) > _mesh.MAX_TRIANGLES:
        raise MeshOperationError("operation exceeds canonical geometry limits")
    for point in vertices:
        _point(point, "result vertex")
    if parents is not None and "face_groups" in mesh:
        grouped = _partitioned(mesh)
        labels = _group_labels(mesh)
        ids = [group["id"] for group in grouped["face_groups"]]
        patch = _fresh_group_id(set(ids), "patch")
        groups = {group_id: [] for group_id in ids}
        groups[patch] = []
        for index, parent in enumerate(parents):
            groups[labels[parent] if parent is not None else patch].append(f"t{index}")
        output["face_groups"] = [{"id": key, "triangles": value} for key, value in groups.items() if value]
    try:
        output["topology_warnings"] = (_mesh._topology_warnings(vertices, triangles)
                                       + _mesh._orientation_warnings(triangles))
    except _mesh.MeshImportError as exc:
        raise MeshOperationError(str(exc)) from None
    return _checked(output)


def _triangulate(vertices, loop):
    if len(loop) > _mesh.MAX_POLYGON_VERTICES:
        raise MeshOperationError("polygon exceeds the 256 vertex triangulation budget")
    points = [vertices[i] for i in loop]
    if len(set(map(tuple, points))) != len(points):
        raise MeshOperationError("polygon has coincident vertices")
    try:
        triangles = [[loop[i] for i in face] for face in _mesh._triangulate_polygon(points, 0)]
    except _mesh.MeshImportError as exc:
        raise MeshOperationError(f"cannot fill polygon: {exc}") from None
    if any(_norm(_normal(vertices, face)) <= 1e-14 for face in triangles):
        raise MeshOperationError("polygon triangulation creates zero-area faces")
    return triangles


def delete_faces(mesh: dict, triangle_ids: list[str]) -> dict:
    mesh = _checked(mesh)
    removed = set(_ids(triangle_ids, "t", len(mesh["triangles"])))
    kept = [i for i in range(len(mesh["triangles"])) if i not in removed]
    return _result(mesh, mesh["vertices"], [mesh["triangles"][i] for i in kept], kept)


def direct_edit(mesh: dict, vertex_id: str, position: list[float]) -> dict:
    mesh = _checked(mesh)
    index = _id(vertex_id, "v", len(mesh["vertices"]))
    vertices = mesh["vertices"]
    vertices[index] = _point(position, "position")
    result = _result(mesh, vertices, mesh["triangles"])
    if any(w["code"] == "degenerate_triangles" for w in result["topology_warnings"]):
        raise MeshOperationError("direct edit creates zero-area faces")
    if len({tuple(v) for v in vertices}) != len(vertices):
        raise MeshOperationError("direct edit creates coincident vertices")
    return result


def erase_and_fill(mesh: dict, boundary_loop: list[str]) -> dict:
    mesh = _checked(mesh)
    loop = _ids(boundary_loop, "v", len(mesh["vertices"]))
    if len(loop) < 3:
        raise MeshOperationError("a boundary loop needs at least three vertices")
    edges = _edges(mesh["triangles"])
    patch = _triangulate(mesh["vertices"], loop)
    loop_edges = list(zip(loop, loop[1:] + loop[:1]))
    if any(len(edges.get(tuple(sorted(edge)), [])) != 1 for edge in loop_edges):
        raise MeshOperationError("chosen vertices must follow one existing boundary loop")
    orientations = [edges[tuple(sorted((a, b)))][0][1:] == (a, b) for a, b in loop_edges]
    if len(set(orientations)) != 1:
        raise MeshOperationError("boundary has inconsistent winding; orient it before filling")
    if orientations[0]:
        patch = [[a, c, b] for a, b, c in patch]
    triangles = mesh["triangles"] + patch
    return _result(mesh, mesh["vertices"], triangles, list(range(len(mesh["triangles"]))) + [None] * len(patch))


def _frame(points):
    if type(points) not in (list, tuple) or len(points) != 3:
        raise MeshOperationError("alignment requires three points on each side")
    origin, second, third = [_point(p, "alignment point") for p in points]
    x = _unit(_sub(second, origin))
    z = _unit(_cross(x, _sub(third, origin)))
    return origin, [x, _cross(z, x), z]


def align_three_point(mesh: dict, source_points: list, target_points: list) -> dict:
    """Rigidly map congruent point triples; reject a requested stretch."""
    mesh = _checked(mesh)
    source, source_axes = _frame(source_points)
    target, target_axes = _frame(target_points)
    for i, j in ((0, 1), (0, 2), (1, 2)):
        left = _norm(_sub(source_points[i], source_points[j]))
        right = _norm(_sub(target_points[i], target_points[j]))
        if not math.isclose(left, right, rel_tol=1e-9, abs_tol=1e-9):
            raise MeshOperationError("three-point alignment requires congruent triples for a rigid transform")
    vertices = []
    for point in mesh["vertices"]:
        coordinates = [_dot(_sub(point, source), axis) for axis in source_axes]
        vertices.append([target[i] + math.fsum(coordinates[j] * target_axes[j][i] for j in range(3))
                         for i in range(3)])
    return _result(mesh, vertices, mesh["triangles"])


def move_copy(mesh: dict, offset: list[float], copy: bool = False) -> dict | list[dict]:
    mesh = _checked(mesh)
    offset = _point(offset, "offset")
    if type(copy) is not bool:
        raise MeshOperationError("copy must be a boolean")
    vertices = [[point[i] + offset[i] for i in range(3)] for point in mesh["vertices"]]
    moved = _result(mesh, vertices, mesh["triangles"])
    return [mesh, moved] if copy else moved


def scale(mesh: dict, factor: float, center: list[float] = (0, 0, 0)) -> dict:
    mesh = _checked(mesh)
    factor = _number(factor, "scale factor")
    if factor <= 0:
        raise MeshOperationError("scale factor must be greater than zero")
    center = _point(center, "scale center")
    vertices = [[center[i] + (point[i] - center[i]) * factor for i in range(3)] for point in mesh["vertices"]]
    return _result(mesh, vertices, mesh["triangles"])


def reverse_normals(mesh: dict, triangle_ids: list[str] | None = None) -> dict:
    mesh = _checked(mesh)
    selected = (range(len(mesh["triangles"])) if triangle_ids is None
                else _ids(triangle_ids, "t", len(mesh["triangles"])))
    for index in selected:
        a, b, c = mesh["triangles"][index]
        mesh["triangles"][index] = [a, c, b]
    return _result(mesh, mesh["vertices"], mesh["triangles"])


def separate(mesh: dict) -> list[dict]:
    mesh = _checked(mesh)
    parts = _components(mesh["triangles"])
    if len(parts) < 2:
        raise MeshOperationError("separate requires at least two disconnected components")
    return [_result(mesh, mesh["vertices"], [mesh["triangles"][i] for i in part], part, compact=True)
            for part in parts]


def remesh(mesh: dict, max_edge_length: float) -> dict:
    """Conforming midpoint subdivision; never relocates the original surface."""
    mesh = _checked(mesh)
    limit = _number(max_edge_length, "maximum edge length")
    if limit <= 0:
        raise MeshOperationError("maximum edge length must be greater than zero")
    vertices, triangles = mesh["vertices"], mesh["triangles"]
    parents = list(range(len(triangles)))
    while True:
        edges = _edges(triangles)
        longest = max(_norm(_sub(vertices[a], vertices[b])) for a, b in edges)
        if longest <= limit:
            return _result(mesh, vertices, triangles, parents)
        if len(triangles) * 4 > _mesh.MAX_TRIANGLES or len(vertices) + len(edges) > _mesh.MAX_VERTICES:
            raise MeshOperationError("requested edge length exceeds subdivision geometry budget")
        midpoints = {}
        for a, b in sorted(edges):
            midpoints[a, b] = len(vertices)
            vertices.append([(vertices[a][i] + vertices[b][i]) / 2 for i in range(3)])
        refined, refined_parents = [], []
        for face, parent in zip(triangles, parents):
            a, b, c = face
            ab, bc, ca = [midpoints[tuple(sorted(edge))] for edge in ((a, b), (b, c), (c, a))]
            refined.extend(([a, ab, ca], [ab, b, bc], [ca, bc, c], [ab, bc, ca]))
            refined_parents.extend([parent] * 4)
        triangles, parents = refined, refined_parents


def generate_face_groups(mesh: dict, angle_tolerance_degrees: float = 1.0,
                         merge_inconsistent_normals: bool = False) -> dict:
    """Group edge-connected normals against each group's seed, not transitively.

    merge_inconsistent_normals uses the unsigned angle. It needs a positive
    tolerance so that zero does not request merging opposed normal directions.
    """
    mesh = _checked(mesh)
    angle = _number(angle_tolerance_degrees, "angle tolerance")
    if not 0 <= angle <= 180:
        raise MeshOperationError("angle tolerance must be between 0 and 180 degrees")
    if type(merge_inconsistent_normals) is not bool:
        raise MeshOperationError("merge_inconsistent_normals must be a boolean")
    if merge_inconsistent_normals and angle == 0:
        raise MeshOperationError("merging inconsistent normals requires a positive angle tolerance")
    normals = [_unit(_normal(mesh["vertices"], face)) for face in mesh["triangles"]]
    neighbors = [set() for _ in normals]
    for uses in _edges(mesh["triangles"]).values():
        if len(uses) == 2:
            a, b = uses[0][0], uses[1][0]
            neighbors[a].add(b)
            neighbors[b].add(a)
    cosine = math.cos(math.radians(angle))
    seen, groups = set(), []
    for start in range(len(normals)):
        if start in seen:
            continue
        queue, faces = deque([start]), []
        seen.add(start)
        while queue:
            index = queue.popleft()
            faces.append(index)
            for neighbor in sorted(neighbors[index]):
                dot = _dot(normals[start], normals[neighbor])
                if merge_inconsistent_normals:
                    dot = abs(dot)
                if neighbor not in seen and dot >= cosine - 1e-12:
                    seen.add(neighbor)
                    queue.append(neighbor)
        groups.append({"id": f"fg{len(groups)}", "triangles": [f"t{i}" for i in sorted(faces)]})
    mesh["face_groups"] = groups
    return _checked(mesh)


def create_face_group(mesh: dict, triangle_ids: list[str], group_id: str) -> dict:
    """Move selected triangles to a new group, keeping a complete partition."""
    mesh = _partitioned(_checked(mesh))
    selected = set(_ids(triangle_ids, "t", len(mesh["triangles"])))
    groups = mesh.get("face_groups", [])
    if type(group_id) is not str or not group_id.strip() or len(group_id) > 128:
        raise MeshOperationError("group id must be a nonempty string of at most 128 characters")
    if any(group["id"] == group_id for group in groups):
        raise MeshOperationError("face group id already exists")
    if not groups:
        groups = [{"id": _fresh_group_id({group_id}), "triangles": [f"t{i}" for i in range(len(mesh["triangles"]))]}]
    output = []
    for group in groups:
        kept = [face for face in group["triangles"] if int(face[1:]) not in selected]
        if kept:
            output.append({"id": group["id"], "triangles": kept})
    output.append({"id": group_id, "triangles": [f"t{i}" for i in sorted(selected)]})
    mesh["face_groups"] = output
    return _checked(mesh)


def combine_face_groups(mesh: dict, group_ids: list[str], group_id: str) -> dict:
    """Replace two or more groups at their first position, retaining all faces."""
    mesh = _partitioned(_checked(mesh))
    groups = mesh.get("face_groups", [])
    existing = {group["id"] for group in groups}
    if (type(group_ids) not in (list, tuple) or len(group_ids) < 2
            or any(type(key) is not str for key in group_ids)
            or len(set(group_ids)) != len(group_ids) or not set(group_ids) <= existing):
        raise MeshOperationError("choose at least two distinct existing face groups")
    if type(group_id) is not str or not group_id.strip() or len(group_id) > 128:
        raise MeshOperationError("group id must be a nonempty string of at most 128 characters")
    selected = set(group_ids)
    if group_id in existing - selected:
        raise MeshOperationError("face group id already exists")
    members = sorted(int(face[1:]) for group in groups if group["id"] in selected for face in group["triangles"])
    output, inserted = [], False
    for group in groups:
        if group["id"] not in selected:
            output.append(group)
        elif not inserted:
            output.append({"id": group_id, "triangles": [f"t{i}" for i in members]})
            inserted = True
    mesh["face_groups"] = output
    return _checked(mesh)


def reduce(mesh: dict, target_triangle_count: int, *, target_vertex_count: int | None = None) -> dict:
    """Remove coplanar vertex stars without moving boundary corners or groups.

    Only simple manifold planar stars with one group can be retriangulated.
    An exact target that cannot be reached this way is refused, never approximated.
    """
    mesh = _checked(mesh)
    if (type(target_triangle_count) is not int or target_triangle_count < 1
            or target_triangle_count > len(mesh["triangles"])):
        raise MeshOperationError("target triangle count must be a positive integer no larger than the source")
    if target_vertex_count is not None and (type(target_vertex_count) is not int or target_vertex_count < 3):
        raise MeshOperationError("target vertex count must be at least three")
    vertices, triangles = mesh["vertices"], mesh["triangles"]
    parents = list(range(len(triangles)))
    labels = _group_labels(mesh)
    work = 0
    while len(triangles) > target_triangle_count:
        incident = {}
        for i, face in enumerate(triangles):
            for vertex in face:
                incident.setdefault(vertex, []).append(i)
        changed = False
        for vertex, faces in sorted(incident.items()):
            work += len(faces)
            if work > _mesh.MAX_POLYGON_WORK:
                raise MeshOperationError("coplanar reduction exceeds its work budget")
            if len(faces) < 2 or len({labels[parents[i]] for i in faces}) != 1:
                continue
            normals = [_normal(vertices, triangles[i]) for i in faces]
            try:
                normal = _unit(normals[0])
                if any(_dot(normal, _unit(n)) < 1 - 1e-10 for n in normals[1:]):
                    continue
                opposite = []
                for i in faces:
                    face = triangles[i]
                    pos = face.index(vertex)
                    opposite.append((face[(pos + 1) % 3], face[(pos + 2) % 3]))
                adjacency = {}
                for a, b in opposite:
                    adjacency.setdefault(a, []).append(b)
                    adjacency.setdefault(b, []).append(a)
                ends = sorted(v for v, neighbors in adjacency.items() if len(neighbors) == 1)
                if any(len(neighbors) > 2 for neighbors in adjacency.values()) or len(ends) not in (0, 2):
                    continue
                if ends:
                    a, b = (_sub(vertices[v], vertices[vertex]) for v in ends)
                    if _norm(_cross(a, b)) > 1e-10 * max(1, _norm(a) * _norm(b)) or _dot(a, b) >= 0:
                        continue
                start = ends[0] if ends else min(adjacency)
                loop, previous, current = [], None, start
                while current not in loop:
                    loop.append(current)
                    following = sorted(v for v in adjacency[current] if v != previous)
                    if not following:
                        break
                    previous, current = current, following[0]
                if len(loop) != len(adjacency) or len(loop) < 3:
                    continue
                patch = _triangulate(vertices, loop)
                if _dot(_normal(vertices, patch[0]), normal) < 0:
                    patch = [[a, c, b] for a, b, c in patch]
                old_area = math.fsum(_norm(n) for n in normals)
                new_area = math.fsum(_norm(_normal(vertices, face)) for face in patch)
                if not math.isclose(old_area, new_area, rel_tol=1e-10, abs_tol=1e-10):
                    continue
                count = len(triangles) - len(faces) + len(patch)
                if not target_triangle_count <= count < len(triangles):
                    continue
            except MeshOperationError:
                continue
            removed = set(faces)
            kept = [i for i in range(len(triangles)) if i not in removed]
            triangles = [triangles[i] for i in kept] + patch
            parents = [parents[i] for i in kept] + [parents[faces[0]]] * len(patch)
            changed = True
            break
        if not changed:
            raise MeshOperationError("target is infeasible with coplanar, boundary-corner-preserving reduction")
    result = _result(mesh, vertices, triangles, parents, compact=True)
    if target_vertex_count is not None and len(result["vertices"]) != target_vertex_count:
        raise MeshOperationError("target vertex count is infeasible with the requested triangle count")
    return result


def _require_closed(mesh):
    measured = measure_mesh(mesh)
    if not measured["watertight"] or not measured["consistently_oriented"]:
        raise MeshOperationError("operation requires a closed, watertight mesh with consistent winding")
    if abs(measured["signed_volume"]) <= 1e-12:
        raise MeshOperationError("closed mesh must enclose a nonzero volume")
    return measured


def _reject_degenerate(mesh):
    if any(w["code"] == "degenerate_triangles" for w in mesh["topology_warnings"]):
        raise MeshOperationError("operation creates zero-area triangles")
    return mesh


def _reject_nested_loops(mesh, loops):
    vertices = mesh["vertices"]
    for i, ids in enumerate(loops):
        points = [vertices[int(key[1:])] for key in ids]
        normal = [0.0, 0.0, 0.0]
        for a, b in zip(points, points[1:] + points[:1]):
            cross = _cross(_sub(a, points[0]), _sub(b, points[0]))
            normal = [normal[k] + cross[k] for k in range(3)]
        normal = _unit(normal)
        drop = max(range(3), key=lambda k: abs(normal[k]))
        axes = [k for k in range(3) if k != drop]
        polygon = [[p[k] for k in axes] for p in points]
        for j, other in enumerate(loops):
            if i == j:
                continue
            other_points = [vertices[int(key[1:])] for key in other]
            if any(abs(_dot(_sub(p, points[0]), normal)) > 1e-7 for p in other_points):
                continue
            x, y = [other_points[0][k] for k in axes]
            inside = False
            for (ax, ay), (bx, by) in zip(polygon, polygon[1:] + polygon[:1]):
                if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                    inside = not inside
            if inside:
                raise MeshOperationError("capping nested boundary loops (holes) is unsupported")


def _fill_boundaries(mesh):
    loops = boundary_loops(mesh)
    _reject_nested_loops(mesh, loops)
    for loop in loops:
        mesh = erase_and_fill(mesh, loop)
    return mesh


def plane_cut(mesh: dict, point: list[float], normal: list[float],
              keep: str = "both", cap: bool = True) -> dict | list[dict]:
    """Clip a closed mesh; both returns [positive, negative]. Caps reject holes."""
    mesh = _checked(mesh)
    _require_closed(mesh)
    point, normal = _point(point, "plane point"), _unit(_point(normal, "plane normal"))
    if keep not in ("both", "positive", "negative") or type(cap) is not bool:
        raise MeshOperationError("keep must be both, positive or negative; cap must be boolean")
    vertices = mesh["vertices"]
    distances = [_dot(_sub(vertex, point), normal) for vertex in vertices]
    extent = max(max(p[k] for p in vertices) - min(p[k] for p in vertices) for k in range(3))
    epsilon = max(1e-10, extent * 1e-10)
    distances = [0.0 if abs(d) <= epsilon else d for d in distances]
    if keep == "both" and not (min(distances) < 0 < max(distances)):
        raise MeshOperationError("plane misses the mesh interior; cannot produce both halves")
    intersections = {}

    def intersection(a, b):
        if distances[a] == 0:
            return a
        if distances[b] == 0:
            return b
        key = tuple(sorted((a, b)))
        if key not in intersections:
            ratio = distances[a] / (distances[a] - distances[b])
            intersections[key] = len(vertices)
            vertices.append([vertices[a][k] + ratio * (vertices[b][k] - vertices[a][k]) for k in range(3)])
        return intersections[key]

    results = []
    for sign in ([1, -1] if keep == "both" else [1 if keep == "positive" else -1]):
        triangles, parents = [], []
        for index, face in enumerate(mesh["triangles"]):
            clipped = []
            for a, b in zip(face, face[1:] + face[:1]):
                if sign * distances[a] >= 0:
                    clipped.append(a)
                if distances[a] * distances[b] < 0:
                    clipped.append(intersection(a, b))
            polygon = list(dict.fromkeys(clipped))
            for i in range(1, len(polygon) - 1):
                triangle = [polygon[0], polygon[i], polygon[i + 1]]
                if _norm(_normal(vertices, triangle)) > epsilon * epsilon:
                    triangles.append(triangle)
                    parents.append(index)
        if not triangles:
            raise MeshOperationError("requested side of plane has no mesh")
        result = _result(mesh, vertices, triangles, parents, compact=True)
        if cap:
            result = _fill_boundaries(result)
            _require_closed(result)
        results.append(_reject_degenerate(result))
    return results if keep == "both" else results[0]


def _offset_displacement(normals, thickness):
    displacement, basis = [0.0, 0.0, 0.0], []
    for normal in normals:
        residual = list(normal)
        for axis in basis:
            dot = _dot(residual, axis)
            residual = [residual[k] - dot * axis[k] for k in range(3)]
        length = _norm(residual)
        error = -thickness - _dot(normal, displacement)
        if length > 1e-9:
            displacement = [displacement[k] + error * residual[k] / (length * length) for k in range(3)]
            basis.append([x / length for x in residual])
        elif abs(error) > max(1e-8, thickness * 1e-7):
            average = _unit([math.fsum(n[k] for n in normals) for k in range(3)])
            return [-thickness * x for x in average]
    return displacement


def shell(mesh: dict, thickness: float, open_group: str | None = None,
          triangle_ids: list[str] | None = None) -> dict:
    """Inward planar offsets, reversed inner walls, and rims on chosen openings.

    No opening makes an enclosed hollow body. At rank-deficient corners the
    minimum displacement satisfying the planes is used; incompatible planes
    use an averaged-normal fallback. Native validation checks self-interference.
    """
    mesh = _checked(mesh)
    measured = _require_closed(mesh)
    thickness = _number(thickness, "shell thickness")
    if thickness <= 0:
        raise MeshOperationError("shell thickness must be greater than zero")
    if len(measured["connected_components"]) != 1:
        raise MeshOperationError("shell requires one connected closed component")
    if measured["signed_volume"] < 0:
        mesh = reverse_normals(mesh)
    if open_group is not None and triangle_ids is not None:
        raise MeshOperationError("choose an open group or triangles, not both")
    if open_group is not None:
        mesh = _partitioned(mesh)
        groups = [g for g in mesh.get("face_groups", []) if g["id"] == open_group]
        if not groups:
            raise MeshOperationError("unknown opening face group")
        triangle_ids = groups[0]["triangles"]
    removed = set() if triangle_ids is None else set(_ids(triangle_ids, "t", len(mesh["triangles"])))
    kept = [i for i in range(len(mesh["triangles"])) if i not in removed]
    if not kept:
        raise MeshOperationError("shell opening cannot remove every face")
    vertices, faces = mesh["vertices"], mesh["triangles"]
    normals = [_unit(_normal(vertices, face)) for face in faces]
    unique_normals = sorted(set(tuple(round(x, 12) for x in n) for n in normals))
    if len(unique_normals) * len(vertices) > _mesh.MAX_POLYGON_WORK:
        raise MeshOperationError("shell exceeds the offset-plane work budget")
    minimum_width = min(max(_dot(p, n) for p in vertices) - min(_dot(p, n) for p in vertices)
                        for n in unique_normals)
    if thickness >= minimum_width:
        raise MeshOperationError("thickness must be less than the minimum opposing dimension")
    incident = [[] for _ in vertices]
    for i in kept:
        for vertex in faces[i]:
            if not any(_dot(normals[i], n) > 1 - 1e-10 for n in incident[vertex]):
                incident[vertex].append(normals[i])
    inner = []
    for vertex, vertex_normals in zip(vertices, incident):
        if vertex_normals:
            displacement = _offset_displacement(vertex_normals, thickness)
            inner.append([vertex[k] + displacement[k] for k in range(3)])
        else:
            inner.append(list(vertex))
    for i in kept:
        if _dot(_normal(inner, faces[i]), normals[i]) <= 1e-12:
            raise MeshOperationError("shell offset collapses or inverts a face")
    count = len(vertices)
    triangles = [list(faces[i]) for i in kept]
    parents = list(kept)
    triangles.extend([[a + count, c + count, b + count] for a, b, c in (faces[i] for i in kept)])
    parents.extend(kept)
    for uses in _edges([faces[i] for i in kept]).values():
        if len(uses) == 1:
            _, a, b = uses[0]
            triangles.extend([[b, a, a + count], [b, a + count, b + count]])
            parents.extend([None, None])
    result = _reject_degenerate(_result(mesh, vertices + inner, triangles, parents, compact=True))
    result_measure = _require_closed(result)
    volume = result_measure["signed_volume"]
    if not 0 < volume < abs(measured["signed_volume"]):
        raise MeshOperationError("shell offset self-intersects or has no positive cavity")
    _native_from_mesh(result)
    return result


def _neighbors(mesh):
    neighbors = [set() for _ in mesh["vertices"]]
    for a, b in _edges(mesh["triangles"]):
        neighbors[a].add(b)
        neighbors[b].add(a)
    return neighbors


def _fixed(mesh, fixed_vertices):
    if fixed_vertices is None:
        return {v for edge, uses in _edges(mesh["triangles"]).items() if len(uses) == 1 for v in edge}
    if fixed_vertices == [] or fixed_vertices == ():
        return set()
    return set(_ids(fixed_vertices, "v", len(mesh["vertices"])))


def roughness(mesh: dict, fixed_vertices: list[str] | None = None) -> float:
    """RMS distance from each nonfixed vertex to its one-ring average, in mm."""
    mesh = _checked(mesh)
    fixed, neighbors = _fixed(mesh, fixed_vertices), _neighbors(mesh)
    squared = []
    for i, adjacent in enumerate(neighbors):
        if i in fixed or not adjacent:
            continue
        average = [math.fsum(mesh["vertices"][j][k] for j in sorted(adjacent)) / len(adjacent) for k in range(3)]
        delta = _sub(mesh["vertices"][i], average)
        squared.append(_dot(delta, delta))
    return math.sqrt(math.fsum(squared) / len(squared)) if squared else 0.0


def smooth(mesh: dict, rate: float = 0.5, iterations: int = 1,
           fixed_vertices: list[str] | None = None, moved_vertices: dict | None = None) -> dict:
    """Simultaneous Laplacian steps. Prescribed moved positions are held after moving."""
    mesh = _checked(mesh)
    rate = _number(rate, "smoothing rate")
    if not 0 < rate <= 1:
        raise MeshOperationError("smoothing rate must be greater than zero and at most one")
    if (type(iterations) is not int or not 1 <= iterations <= 1000
            or iterations * len(mesh["triangles"]) > _mesh.MAX_POLYGON_WORK):
        raise MeshOperationError("iterations must be 1–1000 and fit the smoothing work budget")
    fixed, neighbors = _fixed(mesh, fixed_vertices), _neighbors(mesh)
    if moved_vertices is None:
        moved_vertices = {}
    if type(moved_vertices) is not dict:
        raise MeshOperationError("moved_vertices must map vertex ids to positions")
    vertices = mesh["vertices"]
    for key, position in moved_vertices.items():
        index = _id(key, "v", len(vertices))
        if index in fixed:
            raise MeshOperationError(f"vertex {key} cannot be both fixed and moved")
        vertices[index] = _point(position, "moved position")
        fixed.add(index)
    for _ in range(iterations):
        updated = [list(vertex) for vertex in vertices]
        for i, adjacent in enumerate(neighbors):
            if i in fixed or not adjacent:
                continue
            for k in range(3):
                average = math.fsum(vertices[j][k] for j in sorted(adjacent)) / len(adjacent)
                updated[i][k] += rate * (average - vertices[i][k])
        vertices = updated
    return _reject_degenerate(_result(mesh, vertices, mesh["triangles"]))


def _weld_vertices(vertices, tolerance):
    welded, remap, buckets = [], [], {}
    exact = {}
    for point in vertices:
        key = tuple(point)
        if key in exact:
            remap.append(exact[key])
            continue
        if tolerance == 0:
            index = len(welded)
            welded.append(list(point))
        else:
            def cell_coordinate(x):
                value = x / tolerance
                if math.isfinite(value):
                    return math.floor(value)
                xn, xd = x.as_integer_ratio()
                tn, td = tolerance.as_integer_ratio()
                return (xn * td) // (xd * tn)

            cell = tuple(cell_coordinate(float(x)) for x in point)
            candidates = []
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        candidates.extend(buckets.get((cell[0] + dx, cell[1] + dy, cell[2] + dz), []))
            candidates = [i for i in candidates if math.dist(point, welded[i]) <= tolerance]
            if candidates:
                index = min(candidates)
            else:
                index = len(welded)
                welded.append(list(point))
                buckets.setdefault(cell, []).append(index)
        exact[key] = index
        remap.append(index)
    return welded, remap


def repair(mesh: dict, tolerance: float = 0.0, *, merge_vertices: bool = True,
           remove_degenerate: bool = True, fill_holes: bool = True) -> dict:
    mesh = _checked(mesh)
    tolerance = _number(tolerance, "repair tolerance")
    if tolerance < 0:
        raise MeshOperationError("repair tolerance must be nonnegative")
    if any(type(option) is not bool for option in (merge_vertices, remove_degenerate, fill_holes)):
        raise MeshOperationError("repair options must be boolean")
    vertices, triangles = mesh["vertices"], mesh["triangles"]
    parents = list(range(len(triangles)))
    if merge_vertices:
        vertices, remap = _weld_vertices(vertices, tolerance)
        triangles = [[remap[i] for i in face] for face in triangles]
    if remove_degenerate:
        extent = max(max(p[k] for p in vertices) - min(p[k] for p in vertices) for k in range(3))
        threshold = max(1e-24, extent**4 * 1e-24)
        kept = [i for i, face in enumerate(triangles) if _dot(_normal(vertices, face), _normal(vertices, face)) > threshold]
        triangles, parents = [triangles[i] for i in kept], [parents[i] for i in kept]
    result = _result(mesh, vertices, triangles, parents, compact=remove_degenerate)
    if fill_holes:
        result = _fill_boundaries(result)
    measure_mesh(result)
    return result


def _native_from_mesh(mesh):
    """Sew existing planar triangles; never reconstruct from a bounding box."""
    mesh = _checked(mesh)
    measured = _require_closed(mesh)
    if len(mesh["triangles"]) > 5000:
        raise MeshOperationError("native sewing exceeds the 5000-triangle work budget")
    if measured["signed_volume"] < 0:
        mesh = reverse_normals(mesh)
    try:
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Check
        from OCP.BRep import BRep_Builder, BRep_Tool
        from OCP.BRepClass3d import BRepClass3d_SolidClassifier
        from OCP.BRepBuilderAPI import (
            BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon,
            BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing,
        )
        from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
        from OCP.TopAbs import TopAbs_IN, TopAbs_SHELL, TopAbs_VERTEX
        from OCP.TopExp import TopExp_Explorer
        from OCP.TopoDS import TopoDS, TopoDS_Compound
        from OCP.gp import gp_Pnt

        sewing = BRepBuilderAPI_Sewing(1e-7)
        for triangle in mesh["triangles"]:
            wire = BRepBuilderAPI_MakePolygon()
            for i in triangle:
                wire.Add(gp_Pnt(*mesh["vertices"][i]))
            wire.Close()
            if not wire.IsDone():
                raise MeshOperationError("OCCT could not build a triangle wire")
            face = BRepBuilderAPI_MakeFace(wire.Wire(), True)
            if not face.IsDone():
                raise MeshOperationError("OCCT could not build a planar triangle")
            sewing.Add(face.Face())
        sewing.Perform()
        if sewing.NbFreeEdges() or sewing.NbMultipleEdges():
            raise MeshOperationError("OCCT sewing left free or nonmanifold edges")
        explorer = TopExp_Explorer(sewing.SewedShape(), TopAbs_SHELL)
        outers, inners = [], []
        while explorer.More():
            shell_shape = TopoDS.Shell_s(explorer.Current())
            single = BRepBuilderAPI_MakeSolid(shell_shape).Solid()
            volume = _safe.Solid("occt", single).volume()
            if volume > 1e-12:
                outers.append([volume, single, shell_shape, []])
            elif volume < -1e-12:
                inners.append(shell_shape)
            else:
                raise MeshOperationError("sewn shell encloses no volume")
            explorer.Next()
        if not outers:
            raise MeshOperationError("OCCT sewing did not produce a solid shell")
        for inner in inners:
            vertex = TopExp_Explorer(inner, TopAbs_VERTEX)
            sample = BRep_Tool.Pnt_s(TopoDS.Vertex_s(vertex.Current()))
            containers = [outer for outer in outers
                          if BRepClass3d_SolidClassifier(outer[1], sample, 1e-7).State() == TopAbs_IN]
            if not containers:
                raise MeshOperationError("inward shell is not inside an outward material shell")
            min(containers, key=lambda outer: outer[0])[3].append(inner)
        solids = []
        for _, _, outer, cavities in outers:
            maker = BRepBuilderAPI_MakeSolid(outer)
            for cavity in cavities:
                maker.Add(cavity)
            solids.append(maker.Solid())
        raw = solids[0]
        if len(solids) > 1:
            raw = TopoDS_Compound()
            builder = BRep_Builder()
            builder.MakeCompound(raw)
            for native in solids:
                builder.Add(raw, native)
        unify = ShapeUpgrade_UnifySameDomain(raw, True, True, False)
        unify.Build()
        solid = _safe.Solid("occt", unify.Shape())
        _safe.validate_native_solid(solid)
        if not BRepAlgoAPI_Check(solid.raw, False, True).IsValid():
            raise MeshOperationError("native result is self-intersecting or invalid for booleans")
        if not math.isclose(solid.volume(), abs(measured["signed_volume"]), rel_tol=1e-7, abs_tol=1e-7):
            raise MeshOperationError("native volume does not match the oriented source mesh")
        return solid
    except MeshOperationError:
        raise
    except Exception as exc:
        raise MeshOperationError(f"OCCT mesh conversion failed: {exc}") from None


def convert_mesh(mesh: dict, method: str = "prismatic") -> _safe.Solid:
    """Return a native safe.Solid with coplanar triangular faces unified."""
    if method != "prismatic":
        raise MeshOperationError("only prismatic mesh conversion is supported")
    return _native_from_mesh(mesh)


def _canonical_from_native(source, solid):
    try:
        _safe.validate_native_solid(solid)
        display = _safe.tessellate(solid)
        positions = display["positions"]
        vertices = [positions[i:i + 3] for i in range(0, len(positions), 3)]
        vertices, remap = _weld_vertices(vertices, 1e-7)
        indices = display["indices"]
        triangles = [[remap[i] for i in indices[j:j + 3]] for j in range(0, len(indices), 3)]
        template = {key: value for key, value in source.items() if key != "face_groups"}
        result = _reject_degenerate(_result(template, vertices, triangles))
        groups = {}
        for i, face in enumerate(display["tri_face_ids"]):
            groups.setdefault(f"fg{face}", []).append(f"t{i}")
        result["face_groups"] = [{"id": key, "triangles": value} for key, value in groups.items()]
        result = _checked(result)
        _require_closed(result)
        if not math.isclose(signed_volume(result), solid.volume(), rel_tol=1e-7, abs_tol=1e-7):
            raise MeshOperationError("boolean tessellation volume does not match native solid")
        return result
    except MeshOperationError:
        raise
    except Exception as exc:
        raise MeshOperationError(f"OCCT tessellation failed: {exc}") from None


def combine(target: dict, tools: list[dict], operation: str = "join") -> dict:
    """Return {mesh, no_change, empty_intersection} without changing any source.

    Empty boolean results cannot be represented by a canonical mesh and are
    refused. A cut with no volumetric overlap returns the exact source data.
    """
    target = _checked(target)
    if operation not in ("join", "cut", "intersect"):
        raise MeshOperationError("boolean operation must be join, cut or intersect")
    if type(tools) not in (list, tuple) or not tools or len(tools) > 32:
        raise MeshOperationError("choose 1–32 canonical tool meshes")
    tools = [_checked(tool) for tool in tools]
    # Validate every tool before invoking any boolean.
    native = _native_from_mesh(target)
    native_tools = [_native_from_mesh(tool) for tool in tools]
    try:
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse

        changed, empty_intersection = False, True
        for tool in native_tools:
            common = BRepAlgoAPI_Common(native.raw, tool.raw)
            common.Build()
            if not common.IsDone():
                raise MeshOperationError("OCCT intersection failed")
            properties = _safe._mass_properties(common.Shape())
            overlap = properties.Mass() > 1e-12
            empty_intersection = empty_intersection and not overlap
            if operation == "cut" and not overlap:
                continue
            if operation == "intersect":
                if not overlap:
                    raise MeshOperationError("boolean intersection is empty; no canonical mesh remains")
                shape = common.Shape()
            else:
                algorithm = (BRepAlgoAPI_Cut if operation == "cut" else BRepAlgoAPI_Fuse)(native.raw, tool.raw)
                algorithm.Build()
                if not algorithm.IsDone():
                    raise MeshOperationError(f"OCCT {operation} failed")
                shape = algorithm.Shape()
            candidate = _safe.Solid("occt", shape)
            if candidate.volume() <= 1e-12:
                raise MeshOperationError("boolean result is empty; no canonical mesh remains")
            _safe.validate_native_solid(candidate)
            native, changed = candidate, True
        return {
            "mesh": _canonical_from_native(target, native) if changed else target,
            "no_change": not changed,
            "empty_intersection": empty_intersection,
        }
    except MeshOperationError:
        raise
    except Exception as exc:
        raise MeshOperationError(f"OCCT mesh boolean failed: {exc}") from None
