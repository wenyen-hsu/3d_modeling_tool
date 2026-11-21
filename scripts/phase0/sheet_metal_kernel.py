"""Native OCCT construction and measurement for the sheet-metal flat tree."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace,
                               BRepBuilderAPI_MakePolygon, BRepBuilderAPI_MakeWire,
                               BRepBuilderAPI_Transform)
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
from OCP.Bnd import Bnd_Box
from OCP.GC import GC_MakeArcOfCircle
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Cylinder, GeomAbs_Line, GeomAbs_Plane
from OCP.GProp import GProp_GProps
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED, TopAbs_SOLID, TopAbs_WIRE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

sys.path.insert(0, str(Path(__file__).resolve().parent))
from safe import Solid


def items(shape, kind):
    explorer = TopExp_Explorer(shape, kind)
    while explorer.More():
        yield explorer.Current()
        explorer.Next()


def mass(shape, surface=False):
    props = GProp_GProps()
    if surface:
        BRepGProp.SurfaceProperties_s(shape, props)
    else:
        BRepGProp.VolumeProperties_s(shape, props)
    return props.Mass()


def polygon_prism(points, thickness, z=0):
    wire = BRepBuilderAPI_MakePolygon()
    for x, y in points:
        wire.Add(gp_Pnt(x, y, z))
    wire.Close()
    face = BRepBuilderAPI_MakeFace(wire.Wire()).Face()
    return BRepPrimAPI_MakePrism(face, gp_Vec(0, 0, thickness)).Shape()


def transform(shape, matrix):
    trsf = gp_Trsf()
    trsf.SetValues(*[float(v) for v in np.asarray(matrix)[:3, :4].flat])
    return BRepBuilderAPI_Transform(shape, trsf, True).Shape()


def boolean(operation, left, right):
    algo = operation(left, right)
    algo.Build()
    if not algo.IsDone():
        raise ValueError("sheet-metal boolean failed")
    result = algo.Shape()
    if not BRepCheck_Analyzer(result).IsValid():
        raise ValueError("sheet-metal boolean produced invalid topology")
    return result


def cut_shape(cut, thickness):
    if cut.get("shape") == "round":
        x, y = cut["center"]
        return BRepPrimAPI_MakeCylinder(
            gp_Ax2(gp_Pnt(x, y, -1), gp_Dir(0, 0, 1)), cut["radius"], thickness + 2
        ).Shape()
    shape = polygon_prism(cut["polygon"], thickness + 2, -1)
    if "round_end" in cut:
        x, y = cut["round_end"]["center"]
        end = BRepPrimAPI_MakeCylinder(
            gp_Ax2(gp_Pnt(x, y, -1), gp_Dir(0, 0, 1)),
            cut["round_end"]["radius"], thickness + 2).Shape()
        shape = boolean(BRepAlgoAPI_Fuse, shape, end)
    return shape


def bend_basis(bend):
    p = np.array([*bend["line"][0], 0.0])
    end = np.array([*bend["line"][1], 0.0])
    u = (end - p) / np.linalg.norm(end - p)
    v = np.array([u[1], -u[0], 0.0])
    return p, u, v, float(np.linalg.norm(end - p))


def child_transform(bend, thickness, flat=False):
    p, u, v, _ = bend_basis(bend)
    if flat or bend["state"] == "unfolded":
        return np.eye(4)
    angle = math.radians(bend["angle"])
    c, s = math.cos(angle), math.sin(angle)
    z = np.array([0.0, 0.0, 1.0])
    rotation = np.outer(u, u) + np.outer(v * c + z * s, v) + np.outer(z * c - v * s, z)
    radius = bend["inner_radius"] + (thickness if angle > 0 else 0)
    end = p + v * (radius * abs(s)) + z * (radius * (1 - c) * (1 if angle > 0 else -1))
    result = np.eye(4)
    result[:3, :3] = rotation
    result[:3, 3] = end - rotation @ (p + v * bend["allowance"])
    return result


def sector(bend, thickness, start, end):
    p, u, v, _ = bend_basis(bend)
    angle = abs(math.radians(bend["angle"]))
    radius = bend["inner_radius"]
    center = radius + thickness

    def point(r, a):
        q = p + u * start + v * (r * math.sin(a))
        z = center - r * math.cos(a)
        if bend["angle"] < 0:
            z = thickness - z
        return gp_Pnt(float(q[0]), float(q[1]), z)

    outer = radius + thickness
    edges = [BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(
        point(outer, 0), point(outer, angle / 2), point(outer, angle)).Value()).Edge(),
        BRepBuilderAPI_MakeEdge(point(outer, angle), point(radius, angle)).Edge()]
    if radius > 0:
        edges.append(BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(
            point(radius, angle), point(radius, angle / 2), point(radius, 0)).Value()).Edge())
    edges.append(BRepBuilderAPI_MakeEdge(point(radius, 0), point(outer, 0)).Edge())
    wire = BRepBuilderAPI_MakeWire()
    for edge in edges:
        wire.Add(edge)
    face = BRepBuilderAPI_MakeFace(wire.Wire()).Face()
    return BRepPrimAPI_MakePrism(face, gp_Vec(*[float(x) for x in u * (end - start)])).Shape()


def bend_intervals(bend, cuts):
    p, u, v, length = bend_basis(bend)
    intervals = [(0.0, length)]
    for cut in cuts:
        if cut.get("shape") == "round":
            center = np.array([*cut["center"], 0.0]) - p
            along, across = center @ u, center @ v
            radius = cut["radius"]
            if across + radius <= 0 or across - radius >= bend["allowance"]:
                continue
            low, high = along - radius, along + radius
        else:
            points = [np.array([*q, 0.0]) - p for q in cut["polygon"]]
            along = [q @ u for q in points]
            across = [q @ v for q in points]
            if max(across) <= 1e-8 or min(across) >= bend["allowance"] - 1e-8:
                continue
            if min(across) > 1e-8 or max(across) < bend["allowance"] - 1e-8:
                raise ValueError("cuts crossing a bend must span the full bend strip")
            low, high = min(along), max(along)
            a, b = max(0, low), min(length, high)
            if b > a:
                corners = [(p + u * a)[:2], (p + u * b)[:2],
                           (p + u * b + v * bend["allowance"])[:2],
                           (p + u * a + v * bend["allowance"])[:2]]
                strip = polygon_prism(corners, 1)
                covered = boolean(BRepAlgoAPI_Common, strip, polygon_prism(cut["polygon"], 1))
                if abs(mass(strip) - mass(covered)) > 1e-7:
                    raise ValueError("cuts crossing a bend must span the full bend strip at every removed interval")
        remaining = []
        for a, b in intervals:
            if high <= a or low >= b:
                remaining.append((a, b))
            else:
                if low > a:
                    remaining.append((a, low))
                if high < b:
                    remaining.append((high, b))
        intervals = remaining
    return intervals


def face_frames(model, flat=False, folded=False):
    frames = {model.faces[0]["id"]: np.asarray(model.frame, dtype=float)}
    for bend in model.bends:
        if bend["parent"] not in frames or bend["child"] in frames:
            raise ValueError("bend graph must be an ordered rooted tree")
        definition = dict(bend, state="folded") if folded else bend
        frames[bend["child"]] = frames[bend["parent"]] @ child_transform(definition, model.thickness, flat)
    return frames


def build(model, flat=False):
    """Return retained native solids, independently measurable pieces and clearances."""
    t = model.thickness
    frames = face_frames(model, flat)
    tools = [cut_shape(cut, t) for cut in model.cuts]
    pieces = {}
    for face in model.faces:
        shape = polygon_prism(face["polygon"], t)
        for tool in tools:
            shape = boolean(BRepAlgoAPI_Cut, shape, tool)
        if mass(shape) <= 1e-9:
            raise ValueError("cut removes an entire sheet face")
        pieces[face["id"]] = transform(shape, frames[face["id"]])
    for bend in model.bends:
        p, u, v, _ = bend_basis(bend)
        for i, (a, b) in enumerate(bend_intervals(bend, model.cuts)):
            if flat or bend["state"] == "unfolded":
                points = [(p + u * a)[:2], (p + u * b)[:2],
                          (p + u * b + v * bend["allowance"])[:2],
                          (p + u * a + v * bend["allowance"])[:2]]
                shape = polygon_prism(points, t)
            else:
                shape = sector(bend, t, a, b)
            pieces[f'{bend["id"]}:{i}'] = transform(shape, frames[bend["parent"]])
    gaps = {}
    names = list(pieces)
    for i, name in enumerate(names):
        for other in names[i + 1:]:
            common = boolean(BRepAlgoAPI_Common, pieces[name], pieces[other])
            if mass(common) > 1e-6:
                raise ValueError(f"self-intersecting sheet pieces: {name}, {other}")
            distance = BRepExtrema_DistShapeShape(pieces[name], pieces[other])
            distance.Perform()
            if not distance.IsDone():
                raise ValueError("cannot measure sheet clearance")
            gaps[f"{name}/{other}"] = distance.Value()
    result = pieces[names[0]]
    for name in names[1:]:
        result = boolean(BRepAlgoAPI_Fuse, result, pieces[name])
    if not BRepCheck_Analyzer(result).IsValid() or mass(result) <= 0:
        raise ValueError("invalid sheet solid")
    return {"solid": Solid("occt", result), "pieces": {k: Solid("occt", v) for k, v in pieces.items()},
            "gaps": gaps}


def measurements(solid):
    """Measurements are from B-Rep surfaces/curves, not sheet parameters."""
    normals, radii, areas, lengths, planar_faces, circular_edges, linear_edges = [], [], [], [], [], [], []
    for raw in items(solid.raw, TopAbs_FACE):
        face = TopoDS.Face_s(raw)
        surface = BRepAdaptor_Surface(face)
        areas.append(mass(face, True))
        if surface.GetType() == GeomAbs_Plane:
            normal = surface.Plane().Axis().Direction()
            sign = -1 if face.Orientation() == TopAbs_REVERSED else 1
            normals.append([sign * normal.X(), sign * normal.Y(), sign * normal.Z()])
            planar_faces.append({"area": areas[-1], "normal": normals[-1]})
        elif surface.GetType() == GeomAbs_Cylinder:
            radii.append(surface.Cylinder().Radius())
    for raw in items(solid.raw, TopAbs_EDGE):
        props = GProp_GProps()
        BRepGProp.LinearProperties_s(raw, props)
        lengths.append(props.Mass())
        curve = BRepAdaptor_Curve(TopoDS.Edge_s(raw))
        if curve.GetType() == GeomAbs_Circle:
            radius = curve.Circle().Radius()
            circular_edges.append({"radius": radius, "length": props.Mass(), "angle": props.Mass() / radius})
        elif curve.GetType() == GeomAbs_Line:
            ends = [curve.Value(value) for value in (curve.FirstParameter(), curve.LastParameter())]
            linear_edges.append({"ends": [[p.X(), p.Y(), p.Z()] for p in ends], "length": props.Mass()})
    return {"volume": solid.volume(), "bbox": solid.bounding_box(), "normals": normals,
            "radii": radii, "face_areas": areas, "planar_faces": planar_faces, "edge_lengths": lengths,
            "solid_count": len(list(items(solid.raw, TopAbs_SOLID))),
            "circular_edges": circular_edges, "linear_edges": linear_edges}


def distance(left, right):
    measurement = BRepExtrema_DistShapeShape(left.raw, right.raw)
    measurement.Perform()
    if not measurement.IsDone():
        raise ValueError("cannot measure sheet clearance")
    return measurement.Value()


def plate_definition(solid, expected_thickness):
    if solid.backend != "occt" or not BRepCheck_Analyzer(solid.raw).IsValid():
        raise ValueError("conversion requires a valid native OCCT plate")
    faces = []
    for raw in items(solid.raw, TopAbs_FACE):
        face = TopoDS.Face_s(raw)
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() != GeomAbs_Plane:
            raise ValueError("conversion requires a prismatic planar plate")
        faces.append((mass(face, True), face, surface.Plane()))
    faces.sort(key=lambda item: item[0], reverse=True)
    area, face, plane = faces[0]
    normal = np.array([plane.Axis().Direction().X(), plane.Axis().Direction().Y(), plane.Axis().Direction().Z()])
    if face.Orientation() != TopAbs_REVERSED:
        normal = -normal
    origin = np.array([plane.Location().X(), plane.Location().Y(), plane.Location().Z()])
    x = np.array([plane.XAxis().Direction().X(), plane.XAxis().Direction().Y(), plane.XAxis().Direction().Z()])
    y = np.cross(normal, x)
    opposite = []
    for other_area, other, other_plane in faces[1:]:
        n = other_plane.Axis().Direction()
        dot = abs(normal @ np.array([n.X(), n.Y(), n.Z()]))
        if dot > 1 - 1e-9:
            distance = abs(plane.Distance(other_plane.Location()))
            if math.isclose(area, other_area, rel_tol=1e-9) and distance > 1e-8:
                opposite.append(distance)
        elif dot > 1e-9:
            raise ValueError("plate side faces must be perpendicular")
    if len(opposite) != 1 or not math.isclose(solid.volume(), area * opposite[0], rel_tol=1e-9):
        raise ValueError("conversion requires uniform thickness")
    thickness = opposite[0]
    if abs(thickness - expected_thickness) > 1e-6:
        raise ValueError("detected thickness differs from rule thickness")
    if len(list(items(face, TopAbs_WIRE))) != 1:
        raise ValueError("conversion requires a single simple plate boundary")
    wire = BRepTools.OuterWire_s(face)
    explorer = BRepTools_WireExplorer(wire, face)
    polygon = []
    while explorer.More():
        edge = BRepAdaptor_Curve(explorer.Current())
        if edge.GetType() != GeomAbs_Line:
            raise ValueError("conversion requires straight polygon edges")
        p = BRep_Tool.Pnt_s(explorer.CurrentVertex())
        delta = np.array([p.X(), p.Y(), p.Z()]) - origin
        polygon.append([float(delta @ x), float(delta @ y)])
        explorer.Next()
    frame = np.eye(4)
    frame[:3, :3] = np.column_stack((x, y, normal))
    frame[:3, 3] = origin
    return polygon, frame.tolist(), thickness, area


def flat_dimensions(solid, bend_line=None):
    matrix = np.eye(4)
    if bend_line is not None:
        along = np.asarray(bend_line[1], dtype=float) - bend_line[0]
        along /= np.linalg.norm(along)
        matrix[:2, :2] = [[along[1], -along[0]], along]
    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(transform(solid.raw, matrix), bounds, False, False)
    bounds.SetGap(0)
    xmin, ymin, _, xmax, ymax, _ = bounds.Get()
    return xmax - xmin, ymax - ymin


def flat_outline(solid, thickness):
    loops = []
    unified = ShapeUpgrade_UnifySameDomain(solid.raw, True, True, False)
    unified.Build()
    for raw in items(unified.Shape(), TopAbs_FACE):
        face = TopoDS.Face_s(raw)
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() != GeomAbs_Plane:
            continue
        normal = surface.Plane().Axis().Direction()
        if abs(normal.Z()) < 1 - 1e-9 or abs(surface.Plane().Location().Z() - thickness) > 1e-7:
            continue
        for raw_wire in items(face, TopAbs_WIRE):
            explorer = BRepTools_WireExplorer(TopoDS.Wire_s(raw_wire), face)
            edges = []
            while explorer.More():
                curve = BRepAdaptor_Curve(explorer.Current())
                a, b = curve.FirstParameter(), curve.LastParameter()
                values = [curve.Value(v) for v in (a, (a + b) / 2, b)]
                edges.append({"kind": "line" if curve.GetType() == GeomAbs_Line else "arc",
                              "points": [[p.X(), p.Y()] for p in values],
                              "reversed": explorer.Current().Orientation() == TopAbs_REVERSED})
                explorer.Next()
            loops.append(edges)
    return loops
