"""Read the exact, straight-edged polyhedral subset of ASCII ACIS SAT."""

from itertools import islice


def _one(items, message):
    candidates = list(islice(items, 2))
    if len(candidates) != 1:
        raise ValueError(message)
    return candidates[0]


def _check_boundary(loop):
    first = current = loop.coedge
    seen = set()
    end = None
    while not current.is_none:
        if id(current) in seen or len(seen) >= 1024:
            break
        seen.add(id(current))
        edge = current.edge
        if edge.curve.type != "straight-curve":
            raise ValueError("SAT import requires straight face edges")
        start, next_vertex = edge.start_vertex, edge.end_vertex
        if current.sense:
            start, next_vertex = next_vertex, start
        if start.is_none or next_vertex.is_none or (end is not None and end is not start):
            break
        if current is first:
            origin = start
        end = next_vertex
        current = current.next_coedge
        if current is first and end is origin and len(seen) >= 3:
            return
    raise ValueError("SAT face boundary is not a closed straight polygon")


def polygons(source, *, max_faces):
    try:
        from ezdxf.acis.api import load, mesh_from_body
    except ImportError as exc:
        raise ValueError("SAT import requires the optional ezdxf ACIS reader") from exc

    lines = source.decode("ascii").splitlines()
    if len(lines) < 4 or lines[-1].strip() != "End-of-ACIS-data":
        raise ValueError("SAT is missing End-of-ACIS-data")
    if float(lines[2].split()[0]) != 1:
        raise ValueError("SAT import requires millimetre units")
    body, = load(lines)
    lump = _one(body.lumps(), "SAT import requires one lump")
    shell = _one(lump.shells(), "SAT import requires one shell")
    if not shell.subshell.is_none or not shell.wire.is_none:
        raise ValueError("SAT import requires one shell without wires or subshells")
    faces = list(islice(shell.faces(), max_faces + 1))
    if not 0 < len(faces) <= max_faces:
        raise ValueError("SAT face count is invalid or exceeds the import limit")
    for face in faces:
        if face.surface.type != "plane-surface":
            raise ValueError("SAT import requires planar faces")
        loop = _one(face.loops(), "SAT import requires one boundary per face")
        _check_boundary(loop)
    mesh, = mesh_from_body(body)
    if len(mesh.faces) != len(faces):
        raise ValueError("SAT import requires straight closed face boundaries")
    for face in mesh.faces:
        yield tuple(tuple(mesh.vertices[i]) for i in face)
