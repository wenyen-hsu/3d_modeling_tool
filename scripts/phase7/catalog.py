"""Pinned local catalogs and exact, simplified standard-dimension geometry."""

import hashlib
import json
import math
from pathlib import Path

from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax2, gp_Dir, gp_Pln, gp_Pnt, gp_Vec


HERE = Path(__file__).resolve().parent
REGISTRY = {
    "iso4017-dimensions": {
        "path": HERE / "iso4017.json", "version": "2022.1", "source": "standard-dimension table",
        "sha256": "097d8c4cc6d971cb95e81a160fb5e8e01f7d4b720c72555b67c526a386ec60af",
    },
    "local-mock-parts": {
        "path": HERE / "mock-supplier.json", "version": "1", "source": "local mock",
        "sha256": "40cba1ab82842d4ab21dca27d11e1644fab282e365f69f6fb349037d7e4f1e59",
    },
}
FIXTURES = HERE.parent / "phase1" / "fixtures" / "legal-import"


def validate_reference(reference):
    if type(reference) is not dict or set(reference) != {
        "catalog_id", "version", "source", "entry_id", "catalog_sha256",
    } or any(type(value) is not str or not value for value in reference.values()):
        raise ValueError("source unavailable: invalid catalog reference")
    registered = REGISTRY.get(reference["catalog_id"])
    if registered is None or any(reference[key] != registered[registered_key] for key, registered_key in (
        ("version", "version"), ("source", "source"), ("catalog_sha256", "sha256"),
    )):
        raise ValueError("source unavailable: catalog source/version/hash mismatch")
    return dict(reference)


def load(catalog_id, version, source, entry_id):
    if type(catalog_id) is not str or type(entry_id) is not str:
        raise ValueError("source unavailable: select a registered catalog and entry")
    registered = REGISTRY.get(catalog_id)
    reference = validate_reference({
        "catalog_id": catalog_id, "version": version, "source": source, "entry_id": entry_id,
        "catalog_sha256": registered["sha256"] if registered else "",
    })
    try:
        with registered["path"].open("rb") as stream:
            raw = stream.read(65537)
        if len(raw) > 65536 or hashlib.sha256(raw).hexdigest() != registered["sha256"]:
            raise ValueError("catalog checksum mismatch")
        catalog = json.loads(raw)
        if any(catalog[key] != reference[key] for key in ("catalog_id", "version", "source")):
            raise ValueError("catalog identity mismatch")
        entry = catalog["entries"][entry_id]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError("source unavailable: registered catalog data or entry unavailable") from exc
    return reference, entry


def mock_bytes(entry):
    try:
        name = entry["fixture"]
        if Path(name).name != name:
            raise ValueError("invalid fixture name")
        raw = (FIXTURES / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry["fixture_sha256"]:
            raise ValueError("fixture checksum mismatch")
        return raw
    except (OSError, ValueError, KeyError) as exc:
        raise ValueError("source unavailable: local mock geometry unavailable") from exc


def _faces(body):
    explorer = TopExp_Explorer(body.raw, TopAbs_FACE)
    while explorer.More():
        yield TopoDS.Face_s(explorer.Current())
        explorer.Next()


def hole_frame(body, params, shank_diameter):
    if params.get("style", "simple") != "simple":
        raise ValueError("host hole must be a simple cylindrical hole")
    origin = gp_Pnt(*params.get("origin", [10, 10, 0]))
    direction = gp_Dir(*params.get("direction", [0, 0, 1]))
    diameter = float(params.get("diameter", 4))
    if diameter < shank_diameter:
        raise ValueError("host hole is smaller than the fastener shank")
    matches, planes = [], []
    tolerance = 1e-6
    for face in _faces(body):
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() == GeomAbs_Plane:
            planes.append(surface.Plane())
        if surface.GetType() != GeomAbs_Cylinder or face.Orientation() != TopAbs_REVERSED:
            continue
        cylinder = surface.Cylinder()
        axis = cylinder.Axis()
        if (abs(cylinder.Radius() * 2 - diameter) > tolerance
                or not direction.IsParallel(axis.Direction(), tolerance)):
            continue
        displacement = gp_Vec(axis.Location(), origin)
        if displacement.Crossed(gp_Vec(axis.Direction())).Magnitude() > tolerance:
            continue
        if abs(surface.LastUParameter() - surface.FirstUParameter() - math.tau) > tolerance:
            continue
        ends = [axis.Location().Translated(gp_Vec(axis.Direction()).Multiplied(value))
                for value in (surface.FirstVParameter(), surface.LastVParameter())]
        entry = min(ends, key=lambda point: gp_Vec(origin, point).Dot(gp_Vec(direction)))
        matches.append(entry)
    if len(matches) != 1:
        raise ValueError("host hole reference no longer resolves to one cylindrical hole with an entry face")
    for plane in planes:
        normal = gp_Vec(plane.Axis().Direction())
        if plane.Distance(matches[0]) < tolerance and plane.Axis().Direction().IsParallel(direction, tolerance):
            offset = gp_Vec(matches[0], plane.Location()).Dot(normal) / gp_Vec(direction).Dot(normal)
            entry = matches[0].Translated(gp_Vec(direction).Multiplied(offset))
            return list(entry.Coord()), list(direction.Coord())
    raise ValueError("host hole reference has no planar entry face")


def fastener_shape(entry, origin, direction):
    dimensions = {key: item["value"] for key, item in entry["dimensions"].items()}
    frame = gp_Ax2(gp_Pnt(*origin), gp_Dir(*direction))
    shaft = BRepPrimAPI_MakeCylinder(frame, dimensions["d"] / 2, dimensions["l"]).Shape()
    across_flats = dimensions["s"]
    radius = across_flats / math.sqrt(3)
    half_flat = across_flats / 2
    polygon = BRepBuilderAPI_MakePolygon()
    for x, y in ((radius, 0), (radius / 2, half_flat), (-radius / 2, half_flat),
                 (-radius, 0), (-radius / 2, -half_flat), (radius / 2, -half_flat)):
        point = frame.Location().Translated(
            gp_Vec(frame.XDirection()).Multiplied(x).Added(gp_Vec(frame.YDirection()).Multiplied(y))
        )
        polygon.Add(point)
    polygon.Close()
    head = BRepPrimAPI_MakePrism(
        BRepBuilderAPI_MakeFace(gp_Pln(frame.Location(), frame.Direction()), polygon.Wire(), True).Face(),
        gp_Vec(frame.Direction()).Multiplied(-dimensions["k"]),
    ).Shape()
    fused = BRepAlgoAPI_Fuse(shaft, head).Shape()
    solids = TopExp_Explorer(fused, TopAbs_SOLID)
    if not solids.More():
        raise ValueError("fastener construction produced no solid")
    solid = TopoDS.Solid_s(solids.Current())
    solids.Next()
    if solids.More():
        raise ValueError("fastener construction did not produce one solid")
    return solid
