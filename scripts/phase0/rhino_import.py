"""Convert the supported openNURBS solid and mesh representations to OCCT."""

import math
import struct

from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeSolid,
    BRepBuilderAPI_MakeWire, BRepBuilderAPI_Sewing, BRepBuilderAPI_Transform,
)
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepLib import BRepLib
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
from OCP.GC import GC_MakeArcOfCircle
from OCP.Precision import Precision
from OCP.ShapeFix import ShapeFix_Face
from OCP.TopAbs import TopAbs_SHELL, TopAbs_SOLID
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec


def _xyz(point):
    coords = point.X, point.Y, point.Z
    if not all(math.isfinite(v) for v in coords):
        raise ValueError("Rhino geometry has non-finite coordinates")
    return coords


def _point(point):
    return gp_Pnt(*_xyz(point))


def _edge(maker):
    if not maker.IsDone():
        raise ValueError("Rhino edge could not be constructed")
    return maker.Edge()


def _edges(curve, rhino):
    if isinstance(curve, rhino.PolyCurve):
        for segment in curve.Explode():
            yield from _edges(segment, rhino)
        return
    if curve.IsLinear():
        yield _edge(BRepBuilderAPI_MakeEdge(_point(curve.PointAtStart), _point(curve.PointAtEnd)))
        return
    polyline = curve.TryGetPolyline()
    if polyline is not None:
        points = [_point(p) for p in polyline]
        for p, q in zip(points, points[1:]):
            yield _edge(BRepBuilderAPI_MakeEdge(p, q))
        return
    circle = curve.TryGetCircle() if curve.IsClosed else None
    if circle is not None:
        start = _point(curve.PointAtStart)
        center = _point(circle.Center)
        radial = gp_Dir(gp_Vec(center, start))
        normal = gp_Dir(gp_Vec(radial).Crossed(gp_Vec(*_xyz(curve.TangentAtStart))))
        yield _edge(BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(center, normal, radial), circle.Radius)))
        return
    if curve.IsArc() and not curve.IsClosed:
        mid = curve.PointAt((curve.Domain.T0 + curve.Domain.T1) / 2)
        arc = GC_MakeArcOfCircle(_point(curve.PointAtStart), _point(mid), _point(curve.PointAtEnd))
        if arc.IsDone():
            yield _edge(BRepBuilderAPI_MakeEdge(arc.Value()))
            return
    raise ValueError("Rhino profile requires straight or circular edges")


def _wire(edges):
    wire = BRepBuilderAPI_MakeWire()
    for index, edge in enumerate(edges):
        if index >= 1024:
            raise ValueError("Rhino wire exceeds the 1024 edge limit")
        wire.Add(edge)
        if not wire.IsDone():
            raise ValueError("Rhino wire has disconnected edges")
    if not wire.IsDone() or not BRep_Tool.IsClosed_s(wire.Wire()):
        raise ValueError("Rhino wire is not closed")
    return wire.Wire()


def _planar_face(outer, holes):
    face = BRepBuilderAPI_MakeFace(outer, True)
    if not face.IsDone():
        raise ValueError("Rhino profile is not planar")
    for hole in holes:
        face.Add(hole)
    fix = ShapeFix_Face(face.Face())
    fix.FixOrientation()
    return fix.Face()


def _extrusion(extrusion, rhino):
    if (
        not extrusion.IsSolid or extrusion.IsMiteredAtStart or extrusion.IsMiteredAtEnd
        or not 1 <= extrusion.ProfileCount <= 128
    ):
        raise ValueError("Rhino extrusion must be capped and non-mitered")
    profiles = [
        _wire(_edges(extrusion.Profile3d(i, 0), rhino)) for i in range(extrusion.ProfileCount)
    ]
    path = gp_Vec(_point(extrusion.PathStart), _point(extrusion.PathEnd))
    return BRepPrimAPI_MakePrism(_planar_face(profiles[0], profiles[1:]), path, True).Shape()


def _planar_brep(brep, rhino):
    def edges(loop):
        for trim in loop.Trims:
            if not 0 <= trim.EdgeIndex < len(brep.Edges):
                raise ValueError("Rhino planar trim has no 3D edge")
            segments = list(_edges(brep.Edges[trim.EdgeIndex], rhino))
            if trim.IsReversed:
                segments = [_reversed_edge(edge) for edge in reversed(segments)]
            yield from segments

    sewing = BRepBuilderAPI_Sewing()
    for face in brep.Faces:
        holes = []
        outer = None
        for loop in face.Loops:
            wire = _wire(edges(loop))
            if loop.LoopType == rhino.BrepLoopType.Outer and outer is None:
                outer = wire
            elif loop.LoopType == rhino.BrepLoopType.Inner:
                holes.append(wire)
            else:
                raise ValueError("Rhino planar face has unsupported trim loops")
        if outer is None:
            raise ValueError("Rhino planar face has no outer boundary")
        sewing.Add(_planar_face(outer, holes))
    sewing.Perform()
    shell = sewing.SewedShape()
    if (shell.IsNull() or shell.ShapeType() != TopAbs_SHELL
            or sewing.NbFreeEdges() or sewing.NbMultipleEdges() or sewing.NbDeletedFaces()):
        raise ValueError("Rhino faces do not sew to one closed manifold shell")
    return BRepBuilderAPI_MakeSolid(TopoDS.Shell_s(shell)).Solid()


def _reversed_edge(edge):
    return TopoDS.Edge_s(edge.Reversed())


def _cylinder_brep(brep):
    faces = list(brep.Faces)
    caps = [f for f in faces if f.IsPlanar()]
    walls = [f for f in faces if not f.IsPlanar()]
    if len(caps) != 2 or len(walls) != 1 or len(brep.Edges) != 3 or not walls[0].IsCylinder():
        raise ValueError("Rhino curved B-Rep must be a simple capped cylinder")
    circles, edge_ids = [], set()
    for cap in caps:
        if len(cap.Loops) != 1 or cap.OuterLoop.TrimCount != 1:
            raise ValueError("Rhino cylinder cap requires one circular edge")
        trim = cap.OuterLoop.Trims[0]
        if not 0 <= trim.EdgeIndex < len(brep.Edges):
            raise ValueError("Rhino cylinder cap has no edge")
        edge = brep.Edges[trim.EdgeIndex]
        circle = edge.TryGetCircle()
        if not edge.IsClosed or circle is None:
            raise ValueError("Rhino cylinder cap is not circular")
        circles.append(circle)
        edge_ids.add(trim.EdgeIndex)
    wall = walls[0]
    trim_ids = [trim.EdgeIndex for trim in wall.OuterLoop.Trims]
    if (
        len(edge_ids) != 2 or len(wall.Loops) != 1 or len(trim_ids) != 4
        or any(trim_ids.count(i) != (1 if i in edge_ids else 2) for i in range(3))
    ):
        raise ValueError("Rhino cylinder wall has extra trims")
    first, second = circles
    origin = _point(first.Center)
    axis = gp_Vec(origin, _point(second.Center))
    angular = Precision.Angular_s()
    linear = Precision.Confusion_s()
    if (
        axis.Magnitude() <= linear or abs(first.Radius - second.Radius) > linear
        or any(not gp_Dir(axis).IsParallel(gp_Dir(*_xyz(cap.Normal)), angular) for cap in circles)
    ):
        raise ValueError("Rhino cylinder caps are not coaxial")
    return BRepPrimAPI_MakeCylinder(gp_Ax2(origin, gp_Dir(axis)), first.Radius, axis.Magnitude()).Shape()


def _mesh_triangles(mesh, max_faces):
    if not (mesh.IsValid and mesh.IsClosed) or mesh.Faces.QuadCount:
        raise ValueError("Rhino import requires a closed manifold B-Rep or a closed triangle mesh (no quads)")
    if not 0 < len(mesh.Faces) <= max_faces:
        raise ValueError("Rhino triangle mesh exceeds the face limit or is empty")
    for a, b, c, _ in mesh.Faces:
        yield tuple(_xyz(mesh.Vertices[i]) for i in (a, b, c))


def _model(source, rhino):
    if source[:24] != b"3D Geometry File Format ":
        raise ValueError("Rhino file has an invalid 3DM header")
    version = int(source[24:32])
    # openNURBS TCODE_ENDOFFILE contains the total archive size.
    eof = struct.Struct("<IQQ" if version >= 50 else "<III")
    if len(source) < 32 + eof.size or eof.unpack_from(source, len(source) - eof.size) != (
        0x7FFF, (eof.size - 4) // 2, len(source),
    ):
        raise ValueError("Rhino archive is missing its end-of-file record or is truncated")
    model = rhino.File3dm.FromByteArray(source)
    if model is None or len(model.Objects) != 1:
        raise ValueError("Rhino import requires one model object")
    return model


def read(source, *, sew_triangles, max_faces):
    try:
        import rhino3dm as rhino
    except ImportError as exc:
        raise ValueError("Rhino import requires the optional rhino3dm reader") from exc

    model = _model(source, rhino)
    units = model.Settings.ModelUnitSystem
    if units.name in {"None", "CustomUnits", "Unset"}:
        raise ValueError("Rhino import requires a known physical unit")
    scale = rhino.UnitSystem.UnitScale(units, rhino.UnitSystem.Millimeters)
    geometry = model.Objects[0].Geometry
    exact = not isinstance(geometry, rhino.Mesh)
    if not exact:
        shape = sew_triangles(_mesh_triangles(geometry, max_faces))
    elif isinstance(geometry, rhino.Extrusion) and geometry.IsValid:
        shape = _extrusion(geometry, rhino)
    elif (isinstance(geometry, rhino.Brep) and geometry.IsValid and geometry.IsSolid
            and geometry.IsManifold and 0 < len(geometry.Faces) <= max_faces):
        if all(face.IsPlanar() for face in geometry.Faces):
            shape = _planar_brep(geometry, rhino)
        else:
            shape = _cylinder_brep(geometry)
    else:
        raise ValueError("Rhino import requires a closed manifold B-Rep, capped extrusion or closed triangle mesh")
    if scale != 1:
        transform = gp_Trsf()
        transform.SetScale(gp_Pnt(), scale)
        shape = BRepBuilderAPI_Transform(shape, transform, True).Shape()
    if shape.IsNull() or shape.ShapeType() != TopAbs_SOLID:
        raise ValueError("Rhino geometry did not produce one OCCT solid")
    shape = TopoDS.Solid_s(shape)
    if not BRepLib.OrientClosedSolid_s(shape) or not BRepCheck_Analyzer(shape).IsValid():
        raise ValueError("Rhino geometry did not produce a valid closed manifold OCCT solid")
    return shape, exact
