"""Bounded, dependency-light import and validation for triangle mesh files."""

from __future__ import annotations

import json
import io
import math
import re
import struct
import zipfile
from pathlib import PurePosixPath
from xml.etree import ElementTree as ET


MAX_INPUT_BYTES = 8 * 1024 * 1024
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_ARCHIVE_FILES = 256
MAX_XML_BYTES = 16 * 1024 * 1024
MAX_XML_ELEMENTS = 400_000
MAX_XML_DEPTH = 64
MAX_COMPONENT_DEPTH = 128
MAX_VERTICES = 100_000
MAX_TRIANGLES = 100_000
MAX_POLYGON_VERTICES = 256
MAX_POLYGON_WORK = 2_000_000
MAX_CANONICAL_BYTES = 12 * 1024 * 1024
MAX_COORDINATE_MM = 1.0e9
MAX_SCALE = 1.0e6

UNIT_TO_MM = {
    "mm": 1.0,
    "cm": 10.0,
    "m": 1000.0,
    "in": 25.4,
    "ft": 304.8,
}
_THREEMF_UNIT_TO_MM = {
    "micron": 0.001,
    "millimeter": 1.0,
    "centimeter": 10.0,
    "inch": 25.4,
    "foot": 304.8,
    "meter": 1000.0,
}
_THREEMF_NS = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_CONTENT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"


class MeshImportError(ValueError):
    pass


def _number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise MeshImportError(f"{label} must be a finite number")
    try:
        result = float(value)
    except (OverflowError, ValueError):
        raise MeshImportError(f"{label} must be a finite number") from None
    if not math.isfinite(result):
        raise MeshImportError(f"{label} must be a finite number")
    return result


def _strict_int(value: object, label: str) -> int:
    if type(value) is int:
        return value
    if type(value) is str and re.fullmatch(r"[+-]?\d+", value):
        try:
            return int(value)
        except ValueError:
            pass
    raise MeshImportError(f"{label} must be an integer")


def _canonical_number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MeshImportError(f"{label} must be a JSON number")
    return _number(value, label)


def _source_name(filename: str) -> str:
    if type(filename) is not str:
        raise MeshImportError("filename must be a string")
    name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(char for char in name if char >= " " and char != "\x7f").strip()
    if not name or len(name.encode("utf-8")) > 255:
        raise MeshImportError("filename must contain 1–255 UTF-8 bytes")
    return name


def _bbox(vertices: list[list[float]]) -> dict:
    return {
        "min": [min(vertex[axis] for vertex in vertices) for axis in range(3)],
        "max": [max(vertex[axis] for vertex in vertices) for axis in range(3)],
    }


def _topology_warnings(vertices: list[list[float]], triangles: list[list[int]]) -> list[dict]:
    min_values = [min(point[axis] for point in vertices) for axis in range(3)]
    max_values = [max(point[axis] for point in vertices) for axis in range(3)]
    extent = max(max_values[i] - min_values[i] for i in range(3))
    area_tolerance = max(1e-24, extent**4 * 1e-24)
    edge_counts: dict[tuple[int, int], int] = {}
    degenerate = 0
    for a, b, c in triangles:
        pa, pb, pc = vertices[a], vertices[b], vertices[c]
        ab = [pb[i] - pa[i] for i in range(3)]
        ac = [pc[i] - pa[i] for i in range(3)]
        cross = (
            ab[1] * ac[2] - ab[2] * ac[1],
            ab[2] * ac[0] - ab[0] * ac[2],
            ab[0] * ac[1] - ab[1] * ac[0],
        )
        if sum(value * value for value in cross) <= area_tolerance:
            degenerate += 1
        for first, second in ((a, b), (b, c), (c, a)):
            edge = (first, second) if first < second else (second, first)
            edge_counts[edge] = edge_counts.get(edge, 0) + 1

    warnings = []
    boundary_edges = sum(count == 1 for count in edge_counts.values())
    nonmanifold_edges = sum(count > 2 for count in edge_counts.values())
    if boundary_edges:
        warnings.append({"code": "open_surface", "boundary_edges": boundary_edges})
    if nonmanifold_edges:
        warnings.append({"code": "nonmanifold_edges", "count": nonmanifold_edges})
    if degenerate:
        warnings.append({"code": "degenerate_triangles", "count": degenerate})
    if degenerate == len(triangles):
        raise MeshImportError("mesh has no non-degenerate triangles")
    return warnings


def _orientation_warnings(triangles: list[list[int]]) -> list[dict]:
    edges = {}
    for triangle in triangles:
        for a, b in zip(triangle, triangle[1:] + triangle[:1]):
            edges.setdefault(tuple(sorted((a, b))), []).append(a < b)
    count = sum(len(directions) == 2 and directions[0] == directions[1]
                for directions in edges.values())
    return [{"code": "inconsistent_orientation", "count": count}] if count else []


def _validate_face_groups(groups: object, triangle_count: int) -> list[dict]:
    if type(groups) is not list or not groups or len(groups) > triangle_count:
        raise MeshImportError("face_groups must be a nonempty ordered partition")
    ids, faces, result = set(), set(), []
    for group in groups:
        if type(group) is not dict or set(group) != {"id", "triangles"}:
            raise MeshImportError("face group must contain id and triangles")
        group_id = group["id"]
        if type(group_id) is not str or not group_id.strip() or len(group_id) > 128 or group_id in ids:
            raise MeshImportError("face group ids must be unique nonempty strings of at most 128 characters")
        ids.add(group_id)
        members = group["triangles"]
        if type(members) is not list or not members:
            raise MeshImportError("face groups cannot be empty")
        for face in members:
            if type(face) is not str or not re.fullmatch(r"t(?:0|[1-9]\d*)", face) or len(face) > 8:
                raise MeshImportError("face group triangle ids must be t<index>")
            if int(face[1:]) >= triangle_count or face in faces:
                raise MeshImportError("face_groups must be a disjoint partition of existing triangles")
            faces.add(face)
        result.append({"id": group_id, "triangles": list(members)})
    if len(faces) != triangle_count:
        raise MeshImportError("face_groups must cover every triangle exactly once")
    return result


def validate_canonical_mesh(params: object) -> dict:
    """Validate canonical indexed geometry on every history rebuild/load."""
    if type(params) is not dict:
        raise MeshImportError("mesh_insert params must be an object")
    required = {
        "vertices",
        "triangles",
        "source_name",
        "source_format",
        "selected_units",
        "source_units",
        "scale",
        "topology_warnings",
    }
    if not required.issubset(params) or set(params) - required - {"face_groups"}:
        raise MeshImportError("mesh_insert params have missing or unsupported fields")
    name = _source_name(params["source_name"])
    if name != params["source_name"]:
        raise MeshImportError("mesh_insert source name is not canonical")
    mesh_format = params["source_format"]
    if mesh_format not in ("stl", "obj", "3mf"):
        raise MeshImportError("mesh_insert source format is unsupported")
    units = params["selected_units"]
    if units not in (*UNIT_TO_MM, "file"):
        raise MeshImportError("mesh_insert units are unsupported")
    if units == "file" and mesh_format != "3mf":
        raise MeshImportError("file units are only valid for 3MF")
    source_units = params["source_units"]
    if mesh_format == "3mf":
        if source_units not in _THREEMF_UNIT_TO_MM:
            raise MeshImportError("mesh_insert 3MF source units are unsupported")
    elif source_units != units:
        raise MeshImportError("mesh_insert source units must match selected units")
    scale = _canonical_number(params["scale"], "scale")
    if not 0.0 < scale <= MAX_SCALE:
        raise MeshImportError(f"scale must be greater than zero and at most {MAX_SCALE:g}")

    raw_vertices = params["vertices"]
    raw_triangles = params["triangles"]
    if type(raw_vertices) is not list or not raw_vertices or len(raw_vertices) > MAX_VERTICES:
        raise MeshImportError(f"mesh vertices must contain 1–{MAX_VERTICES} points")
    if type(raw_triangles) is not list or not raw_triangles or len(raw_triangles) > MAX_TRIANGLES:
        raise MeshImportError(f"mesh triangles must contain 1–{MAX_TRIANGLES} faces")
    vertices = []
    for index, point in enumerate(raw_vertices):
        if type(point) is not list or len(point) != 3:
            raise MeshImportError(f"vertex {index} must contain exactly three coordinates")
        vertex = [_canonical_number(value, f"vertex {index}") for value in point]
        if any(abs(value) > MAX_COORDINATE_MM for value in vertex):
            raise MeshImportError(f"vertex {index} is outside the supported coordinate range")
        vertices.append(vertex)
    triangles = []
    for index, triangle in enumerate(raw_triangles):
        if type(triangle) is not list or len(triangle) != 3:
            raise MeshImportError(f"triangle {index} must contain exactly three indices")
        if any(type(value) is not int for value in triangle):
            raise MeshImportError(f"triangle {index} indices must be JSON integers")
        face = list(triangle)
        if any(value < 0 or value >= len(vertices) for value in face):
            raise MeshImportError(f"triangle {index} references an out-of-range vertex")
        triangles.append(face)
    groups = params.get("face_groups", {})
    if type(groups) is list:
        groups = _validate_face_groups(groups, len(triangles))
    elif type(groups) is not dict:
        raise MeshImportError("face_groups must be an object")
    if type(groups) is dict:
        for ident, members in groups.items():
            if (type(ident) is not str or not ident or len(ident) > 128
                    or type(members) is not list or not members
                    or any(type(index) is not int or index < 0 or index >= len(triangles) for index in members)
                    or len(set(members)) != len(members)):
                raise MeshImportError("face group must have an ID and distinct in-range triangle indices")
    warnings = _topology_warnings(vertices, triangles)
    extended_warnings = warnings + _orientation_warnings(triangles)
    if params["topology_warnings"] not in (warnings, extended_warnings):
        raise MeshImportError("mesh_insert topology warnings do not match its geometry")
    warnings = [dict(warning) for warning in params["topology_warnings"]]
    canonical = {
        "vertices": vertices,
        "triangles": triangles,
        "source_name": name,
        "source_format": mesh_format,
        "selected_units": units,
        "source_units": source_units,
        "scale": scale,
        "topology_warnings": warnings,
    }
    if "face_groups" in params:
        canonical["face_groups"] = (
            {ident: list(members) for ident, members in groups.items()}
            if type(groups) is dict else groups
        )
    encoded = json.dumps(canonical, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_CANONICAL_BYTES:
        raise MeshImportError("canonical mesh exceeds the 12 MiB document budget")
    return canonical


def face_groups_to_partition(mesh: dict) -> dict:
    canonical = validate_canonical_mesh(mesh)
    groups = canonical.get("face_groups")
    if type(groups) is dict:
        canonical["face_groups"] = _validate_face_groups(
            [{"id": ident, "triangles": [f"t{index}" for index in members]}
             for ident, members in groups.items()],
            len(canonical["triangles"]),
        )
    return canonical


def face_groups_to_named(mesh: dict) -> dict:
    canonical = validate_canonical_mesh(mesh)
    groups = canonical.get("face_groups")
    if type(groups) is list:
        canonical["face_groups"] = {
            group["id"]: [int(face[1:]) for face in group["triangles"]]
            for group in groups
        }
    return canonical


def _scaled_vertices(vertices, source_units: str, selected_units: str, scale: float) -> list[list[float]]:
    unit_factor = (
        _THREEMF_UNIT_TO_MM[source_units]
        if selected_units == "file"
        else UNIT_TO_MM[selected_units]
    )
    factor = unit_factor * scale
    output = []
    for index, point in enumerate(vertices):
        vertex = [_number(value, f"vertex {index}") * factor for value in point]
        if any(not math.isfinite(value) or abs(value) > MAX_COORDINATE_MM for value in vertex):
            raise MeshImportError(f"vertex {index} is outside the supported coordinate range")
        output.append(vertex)
    return output


def _finish(vertices, triangles, *, filename, mesh_format, selected_units, source_units, scale) -> dict:
    vertices = _scaled_vertices(vertices, source_units, selected_units, scale)
    params = {
        "vertices": vertices,
        "triangles": triangles,
        "source_name": _source_name(filename),
        "source_format": mesh_format,
        "selected_units": selected_units,
        "source_units": source_units,
        "scale": scale,
        "topology_warnings": _topology_warnings(vertices, triangles),
    }
    return validate_canonical_mesh(params)


def _stl_float(token: str, label: str) -> float:
    if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", token):
        raise MeshImportError(f"{label} is not a valid STL number")
    value = float(token)
    if not math.isfinite(value):
        raise MeshImportError(f"{label} must be finite")
    return value


def _parse_binary_stl(data: bytes):
    if len(data) < 84:
        return None
    triangle_count = struct.unpack_from("<I", data, 80)[0]
    expected = 84 + triangle_count * 50
    if expected != len(data):
        return None
    if triangle_count == 0 or triangle_count > MAX_TRIANGLES:
        raise MeshImportError(f"STL triangle count must be 1–{MAX_TRIANGLES}")
    vertices: list[list[float]] = []
    triangles: list[list[int]] = []
    vertex_ids: dict[tuple[float, float, float], int] = {}
    offset = 84
    for face_index in range(triangle_count):
        values = struct.unpack_from("<12f", data, offset)
        if any(not math.isfinite(value) for value in values):
            raise MeshImportError(f"STL triangle {face_index} has a non-finite value")
        triangle = []
        for point_offset in (3, 6, 9):
            point = tuple(float(value) for value in values[point_offset : point_offset + 3])
            vertex_id = vertex_ids.get(point)
            if vertex_id is None:
                if len(vertices) >= MAX_VERTICES:
                    raise MeshImportError(f"STL exceeds {MAX_VERTICES} vertices")
                vertex_id = len(vertices)
                vertex_ids[point] = vertex_id
                vertices.append(list(point))
            triangle.append(vertex_id)
        triangles.append(triangle)
        offset += 50
    return vertices, triangles


def _parse_ascii_stl(data: bytes):
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise MeshImportError("STL is neither valid binary nor ASCII STL") from None
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines or not re.match(r"^solid(?:\s|$)", lines[0], re.IGNORECASE):
        raise MeshImportError("ASCII STL must begin with solid")
    vertices: list[list[float]] = []
    triangles: list[list[int]] = []
    vertex_ids: dict[tuple[float, float, float], int] = {}
    index = 1
    ended = False
    while index < len(lines):
        line = lines[index]
        if re.match(r"^endsolid(?:\s|$)", line, re.IGNORECASE):
            if index != len(lines) - 1:
                raise MeshImportError("ASCII STL contains data after endsolid")
            ended = True
            break
        facet = re.fullmatch(r"facet\s+normal\s+(\S+)\s+(\S+)\s+(\S+)", line, re.IGNORECASE)
        if not facet or index + 6 >= len(lines):
            raise MeshImportError(f"malformed ASCII STL facet at line {index + 1}")
        for value in facet.groups():
            _stl_float(value, "facet normal")
        if not re.fullmatch(r"outer\s+loop", lines[index + 1], re.IGNORECASE):
            raise MeshImportError("ASCII STL facet is missing outer loop")
        triangle = []
        for vertex_line in lines[index + 2 : index + 5]:
            match = re.fullmatch(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", vertex_line, re.IGNORECASE)
            if not match:
                raise MeshImportError("ASCII STL facet must contain exactly three vertices")
            point = [_stl_float(value, "vertex coordinate") for value in match.groups()]
            point_key = tuple(point)
            vertex_id = vertex_ids.get(point_key)
            if vertex_id is None:
                vertex_id = len(vertices)
                vertex_ids[point_key] = vertex_id
                vertices.append(point)
                if len(vertices) > MAX_VERTICES:
                    raise MeshImportError(f"STL exceeds {MAX_VERTICES} vertices")
            triangle.append(vertex_id)
        if not re.fullmatch(r"endloop", lines[index + 5], re.IGNORECASE):
            raise MeshImportError("ASCII STL facet is missing endloop")
        if not re.fullmatch(r"endfacet", lines[index + 6], re.IGNORECASE):
            raise MeshImportError("ASCII STL facet is missing endfacet")
        triangles.append(triangle)
        if len(triangles) > MAX_TRIANGLES:
            raise MeshImportError(f"STL exceeds {MAX_TRIANGLES} triangles")
        index += 7
    if not ended or not triangles:
        raise MeshImportError("ASCII STL is empty or missing endsolid")
    return vertices, triangles


def _orient(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _segments_intersect(a, b, c, d, epsilon):
    ab_c, ab_d = _orient(a, b, c), _orient(a, b, d)
    cd_a, cd_b = _orient(c, d, a), _orient(c, d, b)
    return ab_c * ab_d < -epsilon and cd_a * cd_b < -epsilon


def _triangulate_polygon(points: list[list[float]], face_number: int) -> list[tuple[int, int, int]]:
    if len(points) == 3:
        return [(0, 1, 2)]
    if len(points) > MAX_VERTICES:
        raise MeshImportError(f"OBJ face {face_number} is too large")
    normal = [0.0, 0.0, 0.0]
    for index, point in enumerate(points):
        following = points[(index + 1) % len(points)]
        normal[0] += (point[1] - following[1]) * (point[2] + following[2])
        normal[1] += (point[2] - following[2]) * (point[0] + following[0])
        normal[2] += (point[0] - following[0]) * (point[1] + following[1])
    magnitude = math.sqrt(sum(value * value for value in normal))
    extent = max(
        max(point[axis] for point in points) - min(point[axis] for point in points)
        for axis in range(3)
    )
    if magnitude <= max(1e-20, extent * extent * 1e-12):
        raise MeshImportError(f"OBJ face {face_number} has zero area")
    unit_normal = [value / magnitude for value in normal]
    origin = points[0]
    planar_tolerance = max(1e-9, extent * 1e-7)
    if any(
        abs(sum((point[axis] - origin[axis]) * unit_normal[axis] for axis in range(3)))
        > planar_tolerance
        for point in points[1:]
    ):
        raise MeshImportError(f"OBJ face {face_number} is not planar")
    drop_axis = max(range(3), key=lambda axis: abs(unit_normal[axis]))
    projected = [tuple(point[axis] for axis in range(3) if axis != drop_axis) for point in points]
    epsilon = max(1e-18, extent * extent * 1e-14)
    for first in range(len(projected)):
        first_next = (first + 1) % len(projected)
        for second in range(first + 1, len(projected)):
            second_next = (second + 1) % len(projected)
            if first in (second, second_next) or first_next in (second, second_next):
                continue
            if _segments_intersect(
                projected[first], projected[first_next], projected[second], projected[second_next], epsilon
            ):
                raise MeshImportError(f"OBJ face {face_number} self-intersects")
    area = sum(
        projected[i][0] * projected[(i + 1) % len(projected)][1]
        - projected[(i + 1) % len(projected)][0] * projected[i][1]
        for i in range(len(projected))
    )
    if abs(area) <= epsilon:
        raise MeshImportError(f"OBJ face {face_number} has zero projected area")
    winding = 1.0 if area > 0 else -1.0
    remaining = list(range(len(projected)))
    output: list[tuple[int, int, int]] = []
    while len(remaining) > 3:
        ear_found = False
        for position, current in enumerate(remaining):
            previous = remaining[(position - 1) % len(remaining)]
            following = remaining[(position + 1) % len(remaining)]
            if winding * _orient(projected[previous], projected[current], projected[following]) <= epsilon:
                continue
            contains_vertex = False
            for candidate in remaining:
                if candidate in (previous, current, following):
                    continue
                signs = (
                    winding * _orient(projected[previous], projected[current], projected[candidate]),
                    winding * _orient(projected[current], projected[following], projected[candidate]),
                    winding * _orient(projected[following], projected[previous], projected[candidate]),
                )
                if all(sign >= -epsilon for sign in signs):
                    contains_vertex = True
                    break
            if contains_vertex:
                continue
            output.append((previous, current, following))
            del remaining[position]
            ear_found = True
            break
        if not ear_found:
            raise MeshImportError(f"OBJ face {face_number} cannot be safely triangulated")
    output.append((remaining[0], remaining[1], remaining[2]))
    return output


def _obj_index(token: str, count: int, label: str) -> int:
    index = _strict_int(token, label)
    if index == 0:
        raise MeshImportError(f"{label} cannot be zero")
    resolved = index - 1 if index > 0 else count + index
    if resolved < 0 or resolved >= count:
        raise MeshImportError(f"{label} is out of range")
    return resolved


def _parse_obj(data: bytes):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise MeshImportError("OBJ must be UTF-8 text") from None
    vertices: list[list[float]] = []
    texcoord_count = 0
    normal_count = 0
    triangles: list[list[int]] = []
    polygon_work = 0
    for line_number, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.partition("#")[0].strip()
        if not line:
            continue
        tokens = line.split()
        directive, values = tokens[0], tokens[1:]
        if directive == "v":
            if len(values) not in (3, 4):
                raise MeshImportError(f"OBJ vertex at line {line_number} must have 3 or 4 values")
            point = [_number(value, f"OBJ vertex at line {line_number}") for value in values]
            if len(point) == 4:
                if point[3] == 0:
                    raise MeshImportError(f"OBJ vertex at line {line_number} has zero weight")
                point = [value / point[3] for value in point[:3]]
            vertices.append(point)
            if len(vertices) > MAX_VERTICES:
                raise MeshImportError(f"OBJ exceeds {MAX_VERTICES} vertices")
        elif directive == "vt":
            if not 1 <= len(values) <= 3:
                raise MeshImportError(f"OBJ texture coordinate at line {line_number} is malformed")
            for value in values:
                _number(value, f"OBJ texture coordinate at line {line_number}")
            texcoord_count += 1
        elif directive == "vn":
            if len(values) != 3:
                raise MeshImportError(f"OBJ normal at line {line_number} is malformed")
            for value in values:
                _number(value, f"OBJ normal at line {line_number}")
            normal_count += 1
        elif directive == "f":
            if len(values) < 3:
                raise MeshImportError(f"OBJ face at line {line_number} has fewer than three vertices")
            face = []
            for token in values:
                parts = token.split("/")
                if len(parts) > 3 or not parts[0] or (len(parts) > 1 and not parts[1] and len(parts) != 3):
                    raise MeshImportError(f"OBJ face reference at line {line_number} is malformed")
                face.append(_obj_index(parts[0], len(vertices), f"OBJ face position at line {line_number}"))
                if len(parts) >= 2 and parts[1]:
                    _obj_index(parts[1], texcoord_count, f"OBJ face texture index at line {line_number}")
                if len(parts) == 3:
                    if not parts[2]:
                        raise MeshImportError(f"OBJ face normal at line {line_number} is missing")
                    _obj_index(parts[2], normal_count, f"OBJ face normal index at line {line_number}")
            if len(face) > MAX_POLYGON_VERTICES:
                raise MeshImportError(
                    f"OBJ face at line {line_number} exceeds {MAX_POLYGON_VERTICES} vertices"
                )
            if len(face) > 3:
                polygon_work += len(face) ** 3
                if polygon_work > MAX_POLYGON_WORK:
                    raise MeshImportError("OBJ polygon triangulation exceeds the work budget")
            local = _triangulate_polygon([vertices[index] for index in face], line_number)
            triangles.extend([[face[a], face[b], face[c]] for a, b, c in local])
            if len(triangles) > MAX_TRIANGLES:
                raise MeshImportError(f"OBJ exceeds {MAX_TRIANGLES} triangles")
        elif directive in ("o", "g", "s", "usemtl", "mtllib"):
            continue
        else:
            raise MeshImportError(f"unsupported OBJ statement {directive!r} at line {line_number}")
    if not vertices or not triangles:
        raise MeshImportError("OBJ contains no triangle mesh")
    return vertices, triangles


def _xml_root(data: bytes, label: str) -> ET.Element:
    if len(data) > MAX_XML_BYTES:
        raise MeshImportError(f"3MF {label} exceeds the XML size limit")
    if re.search(br"<!\s*(?:DOCTYPE|ENTITY)", data, re.IGNORECASE):
        raise MeshImportError(f"3MF {label} must not contain a DTD or entity declaration")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise MeshImportError(f"3MF {label} XML is malformed: {exc}") from None
    count = 0
    stack = [(root, 1)]
    while stack:
        element, depth = stack.pop()
        count += 1
        if count > MAX_XML_ELEMENTS:
            raise MeshImportError(f"3MF {label} exceeds the XML element limit")
        if depth > MAX_XML_DEPTH:
            raise MeshImportError(f"3MF {label} exceeds the XML nesting limit")
        stack.extend((child, depth + 1) for child in list(element))
    return root


def _tag(element: ET.Element, name: str, label: str, namespace: str = _THREEMF_NS) -> None:
    if element.tag != f"{{{namespace}}}{name}":
        raise MeshImportError(f"3MF {label} contains unsupported element {element.tag!r}")


def _only_attributes(element: ET.Element, allowed: set[str], label: str) -> None:
    unsupported = set(element.attrib) - allowed
    if unsupported:
        raise MeshImportError(f"3MF {label} uses unsupported attributes: {', '.join(sorted(unsupported))}")


def _threemf_integer(value: object, label: str, minimum: int = 1) -> int:
    number = _strict_int(value, label)
    if number < minimum or number > 0x7FFFFFFF:
        raise MeshImportError(f"{label} is outside the supported range")
    return number


def _parse_transform(value: str | None, label: str):
    if value is None or not value.strip():
        return ((1.0, 0.0, 0.0, 0.0), (0.0, 1.0, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0), (0.0, 0.0, 0.0, 1.0))
    tokens = value.split()
    if len(tokens) != 12:
        raise MeshImportError(f"{label} must contain 12 affine transform values")
    a = [_number(token, label) for token in tokens]
    return (
        (a[0], a[3], a[6], a[9]),
        (a[1], a[4], a[7], a[10]),
        (a[2], a[5], a[8], a[11]),
        (0.0, 0.0, 0.0, 1.0),
    )


def _multiply_transform(left, right):
    return tuple(
        tuple(sum(left[row][k] * right[k][column] for k in range(4)) for column in range(4))
        for row in range(4)
    )


def _transform_point(matrix, point):
    output = [
        sum(matrix[row][column] * point[column] for column in range(3)) + matrix[row][3]
        for row in range(3)
    ]
    if any(not math.isfinite(value) for value in output):
        raise MeshImportError("3MF transform produced a non-finite vertex")
    return output


def _parse_3mf(data: bytes, selected_units: str, scale: float):
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (OSError, zipfile.BadZipFile, ValueError):
        raise MeshImportError("3MF archive is malformed or truncated") from None
    with archive:
        infos = archive.infolist()
        if not infos or len(infos) > MAX_ARCHIVE_FILES:
            raise MeshImportError(f"3MF archive must contain 1–{MAX_ARCHIVE_FILES} files")
        seen = set()
        total_size = 0
        for info in infos:
            path = PurePosixPath(info.filename)
            if path.is_absolute() or ".." in path.parts or "\\" in info.filename or info.filename in seen:
                raise MeshImportError("3MF archive contains an invalid or duplicate path")
            seen.add(info.filename)
            if info.flag_bits & 0x1:
                raise MeshImportError("encrypted 3MF archive entries are unsupported")
            total_size += info.file_size
            if total_size > MAX_ARCHIVE_BYTES:
                raise MeshImportError("3MF decompressed archive exceeds the 32 MiB limit")
        model_path = "3D/3dmodel.model"
        if model_path not in seen or "[Content_Types].xml" not in seen or "_rels/.rels" not in seen:
            raise MeshImportError("3MF archive is missing required package parts")

        def read_part(path: str) -> bytes:
            info = archive.getinfo(path)
            if info.file_size > MAX_XML_BYTES:
                raise MeshImportError(f"3MF part {path} exceeds the XML size limit")
            try:
                part = archive.read(info)
            except (OSError, RuntimeError, zipfile.BadZipFile):
                raise MeshImportError(f"3MF part {path} is corrupt") from None
            if len(part) != info.file_size:
                raise MeshImportError(f"3MF part {path} is truncated")
            return part

        content_types = _xml_root(read_part("[Content_Types].xml"), "content types")
        _tag(content_types, "Types", "content types", _CONTENT_NS)
        model_content_types = [
            item for item in list(content_types)
            if item.tag == f"{{{_CONTENT_NS}}}Override"
            and item.get("PartName") == "/3D/3dmodel.model"
        ]
        if len(model_content_types) != 1 or model_content_types[0].get("ContentType") != (
            "application/vnd.ms-package.3dmanufacturing-3dmodel+xml"
        ):
            raise MeshImportError("3MF content types do not declare the required model part")
        rels = _xml_root(read_part("_rels/.rels"), "relationships")
        _tag(rels, "Relationships", "relationships", _REL_NS)
        model_relationships = []
        for rel in list(rels):
            if rel.tag != f"{{{_REL_NS}}}Relationship":
                raise MeshImportError("3MF relationships contain an unsupported element")
            if rel.get("TargetMode") == "External":
                raise MeshImportError("external 3MF resources are not resolved")
            if rel.get("Type", "").endswith("/3dmodel"):
                model_relationships.append(rel.get("Target"))
            elif rel.get("Type", "").endswith("/thumbnail"):
                continue
            else:
                raise MeshImportError("3MF relationship references an unsupported resource")
        if model_relationships not in (["/3D/3dmodel.model"], ["3D/3dmodel.model"]):
            raise MeshImportError("3MF must have exactly one root model relationship")

        model = _xml_root(read_part(model_path), "model")
        _tag(model, "model", "model")
        _only_attributes(
            model,
            {"unit", "version", "requiredextensions", "{http://www.w3.org/XML/1998/namespace}lang"},
            "model",
        )
        if model.get("requiredextensions", "").strip():
            raise MeshImportError("required 3MF extensions are unsupported")
        file_units = model.get("unit", "millimeter")
        if file_units not in _THREEMF_UNIT_TO_MM:
            raise MeshImportError(f"3MF unit {file_units!r} is unsupported")
        source_units = file_units

        resources = None
        build = None
        for child in list(model):
            if child.tag == f"{{{_THREEMF_NS}}}metadata":
                continue
            if child.tag == f"{{{_THREEMF_NS}}}resources" and resources is None:
                resources = child
            elif child.tag == f"{{{_THREEMF_NS}}}build" and build is None:
                build = child
            else:
                raise MeshImportError(f"3MF model contains unsupported element {child.tag!r}")
        if resources is None or build is None:
            raise MeshImportError("3MF model requires resources and build sections")

        objects = {}
        for obj in list(resources):
            _tag(obj, "object", "resources")
            _only_attributes(obj, {"id", "type", "name", "partnumber"}, "object")
            object_id = _threemf_integer(obj.get("id"), "3MF object id")
            if object_id in objects:
                raise MeshImportError(f"duplicate 3MF object id {object_id}")
            if obj.get("type", "model") != "model":
                raise MeshImportError("3MF non-model resources are unsupported")
            children = list(obj)
            if len(children) != 1:
                raise MeshImportError(f"3MF object {object_id} must contain one mesh or components")
            content = children[0]
            if content.tag == f"{{{_THREEMF_NS}}}mesh":
                _only_attributes(content, set(), "mesh")
                mesh_children = list(content)
                if len(mesh_children) != 2:
                    raise MeshImportError(f"3MF mesh object {object_id} is malformed")
                _tag(mesh_children[0], "vertices", "mesh")
                _tag(mesh_children[1], "triangles", "mesh")
                _only_attributes(mesh_children[0], set(), "vertices")
                _only_attributes(mesh_children[1], set(), "triangles")
                vertices = []
                for vertex in list(mesh_children[0]):
                    _tag(vertex, "vertex", "vertices")
                    _only_attributes(vertex, {"x", "y", "z"}, "vertex")
                    vertices.append([
                        _number(vertex.get(axis), f"3MF vertex {axis}")
                        for axis in ("x", "y", "z")
                    ])
                    if len(vertices) > MAX_VERTICES:
                        raise MeshImportError(f"3MF exceeds {MAX_VERTICES} vertices per object")
                triangles = []
                for triangle in list(mesh_children[1]):
                    _tag(triangle, "triangle", "triangles")
                    _only_attributes(triangle, {"v1", "v2", "v3"}, "triangle")
                    face = [_threemf_integer(triangle.get(key), f"3MF triangle {key}", minimum=0)
                            for key in ("v1", "v2", "v3")]
                    if any(index >= len(vertices) for index in face):
                        raise MeshImportError(f"3MF object {object_id} has an out-of-range triangle index")
                    triangles.append(face)
                    if len(triangles) > MAX_TRIANGLES:
                        raise MeshImportError(f"3MF exceeds {MAX_TRIANGLES} triangles per object")
                if not vertices or not triangles:
                    raise MeshImportError(f"3MF mesh object {object_id} is empty")
                objects[object_id] = ("mesh", vertices, triangles)
            elif content.tag == f"{{{_THREEMF_NS}}}components":
                _only_attributes(content, set(), "components")
                components = []
                for component in list(content):
                    _tag(component, "component", "components")
                    _only_attributes(component, {"objectid", "transform"}, "component")
                    child_id = _threemf_integer(component.get("objectid"), "3MF component object id")
                    transform = _parse_transform(component.get("transform"), "3MF component transform")
                    components.append((child_id, transform))
                if not components:
                    raise MeshImportError(f"3MF component object {object_id} is empty")
                objects[object_id] = ("components", components)
            else:
                raise MeshImportError(f"3MF object {object_id} uses unsupported geometry resources")
        if not objects:
            raise MeshImportError("3MF has no mesh resources")

        items = []
        for item in list(build):
            _tag(item, "item", "build")
            _only_attributes(item, {"objectid", "transform", "printable"}, "build item")
            if item.get("printable", "1") != "1":
                raise MeshImportError("non-printable 3MF build items are unsupported")
            object_id = _threemf_integer(item.get("objectid"), "3MF build object id")
            transform = _parse_transform(item.get("transform"), "3MF build transform")
            items.append((object_id, transform))
        if not items:
            raise MeshImportError("3MF build contains no mesh items")
        vertices: list[list[float]] = []
        triangles: list[list[int]] = []

        def expand(object_id, transform, stack):
            if object_id not in objects:
                raise MeshImportError(f"3MF references missing object {object_id}")
            if object_id in stack:
                raise MeshImportError("3MF component references contain a cycle")
            if len(stack) >= MAX_COMPONENT_DEPTH:
                raise MeshImportError("3MF component nesting exceeds the supported depth")
            obj = objects[object_id]
            if obj[0] == "components":
                for child_id, child_transform in obj[1]:
                    expand(child_id, _multiply_transform(transform, child_transform), stack | {object_id})
                return
            _, local_vertices, local_triangles = obj
            if len(vertices) + len(local_vertices) > MAX_VERTICES:
                raise MeshImportError(f"3MF build exceeds {MAX_VERTICES} vertices")
            if len(triangles) + len(local_triangles) > MAX_TRIANGLES:
                raise MeshImportError(f"3MF build exceeds {MAX_TRIANGLES} triangles")
            offset = len(vertices)
            vertices.extend(_transform_point(transform, point) for point in local_vertices)
            triangles.extend([[offset + index for index in face] for face in local_triangles])

        for object_id, transform in items:
            expand(object_id, transform, set())
    return vertices, triangles, source_units


def parse_mesh(data: bytes, filename: str, units: str, scale: object = 1.0) -> dict:
    """Parse one STL, OBJ, or core 3MF and return canonical coordinates in mm."""
    if type(data) is not bytes:
        raise MeshImportError("mesh upload must be bytes")
    if not data or len(data) > MAX_INPUT_BYTES:
        raise MeshImportError(f"mesh upload must contain 1–{MAX_INPUT_BYTES} bytes")
    name = _source_name(filename)
    suffix = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if suffix not in ("stl", "obj", "3mf"):
        raise MeshImportError("supported mesh formats are STL, OBJ, and 3MF")
    if units not in (*UNIT_TO_MM, "file") or (units == "file" and suffix != "3mf"):
        raise MeshImportError("select mm, cm, m, in, ft, or file units for a 3MF")
    selected_scale = _number(scale, "scale")
    if not 0.0 < selected_scale <= MAX_SCALE:
        raise MeshImportError(f"scale must be greater than zero and at most {MAX_SCALE:g}")
    if suffix == "stl":
        parsed = _parse_binary_stl(data)
        if parsed is None:
            parsed = _parse_ascii_stl(data)
        vertices, triangles = parsed
        source_units = units
    elif suffix == "obj":
        vertices, triangles = _parse_obj(data)
        source_units = units
    else:
        vertices, triangles, source_units = _parse_3mf(data, units, selected_scale)
    return _finish(
        vertices,
        triangles,
        filename=name,
        mesh_format=suffix,
        selected_units=units,
        source_units=source_units,
        scale=selected_scale,
    )
