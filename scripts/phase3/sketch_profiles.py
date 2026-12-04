"""Exact OCCT profile topology for JSON sketches."""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire, BRepBuilderAPI_Transform
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
from OCP.GC import GC_MakeArcOfCircle, GC_MakeArcOfEllipse, GC_MakeSegment
from OCP.Geom import Geom_BSplineCurve
from OCP.Geom2d import Geom2d_TrimmedCurve
from OCP.Geom2dAPI import Geom2dAPI_InterCurveCurve, Geom2dAPI_ProjectPointOnCurve
from OCP.GeomAPI import GeomAPI
from OCP.NCollection import NCollection_Utf8String
from OCP.StdPrs import StdPrs_BRepFont, StdPrs_BRepTextBuilder
from OCP.TColgp import TColgp_Array1OfPnt
from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal
from OCP.TopAbs import TopAbs_FACE, TopAbs_IN, TopAbs_REVERSED, TopAbs_WIRE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Compound
from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Elips, gp_Pln, gp_Pnt, gp_Pnt2d, gp_Trsf, gp_Vec, gp_Vec2d

TOLERANCE = 1e-7


def _array(kind, values):
    result = kind(1, len(values))
    for i, value in enumerate(values, 1):
        result.SetValue(i, value)
    return result


def bspline(poles, degree, knots, multiplicities, weights=None):
    args = (_array(TColgp_Array1OfPnt, poles),)
    if weights is not None:
        args += (_array(TColStd_Array1OfReal, weights),)
    args += (_array(TColStd_Array1OfReal, knots),
             _array(TColStd_Array1OfInteger, multiplicities), degree, False)
    return Geom_BSplineCurve(*args)


def spline_curve(points, kind="fit", closed=False, parameters=None):
    if parameters and "knots" in parameters:
        return bspline(points, parameters["degree"], parameters["knots"], parameters["multiplicities"], parameters.get("weights"))
    count = len(points)
    if kind in ("bezier", "blend"):
        return bspline(points, count-1, [0., 1.], [count, count])
    if kind == "control":
        degree = min(3, count-1)
        knots = [0.] + [i/(count-degree) for i in range(1, count-degree)] + [1.]
        return bspline(points, degree, knots, [degree+1]+[1]*(len(knots)-2)+[degree+1])
    if count == 2:
        return bspline(points, 1, [0., 1.], [2, 2])

    def at(i):
        return points[i % count] if closed else points[max(0, min(count-1, i))]

    poles = [points[0]]
    segments = count if closed else count-1
    for i in range(segments):
        p0, p1, p2, p3 = [at(j) for j in (i-1, i, i+1, i+2)]
        poles.extend((p1.Translated(gp_Vec(p0, p2).Multiplied(1/6)),
                      p2.Translated(gp_Vec(p1, p3).Multiplied(-1/6)), p2))
    return bspline(poles, 3, list(range(segments+1)), [4]+[3]*(segments-1)+[4])


def _frame(plane):
    origin = gp_Pnt(*plane["origin"])
    normal = gp_Dir(*plane["normal"])
    xdir = gp_Dir(*plane["xdir"])
    ydir = normal.Crossed(xdir)

    def point(uv):
        return origin.Translated(gp_Vec(xdir).Multiplied(uv[0]) + gp_Vec(ydir).Multiplied(uv[1]))

    return point, normal, gp_Pln(origin, normal)


def entity_edge(sketch, collection, row, plane):
    point, normal, _ = _frame(plane)

    def p(pid):
        return point(sketch["points"][pid])

    if collection == "lines":
        row = row["points"] if isinstance(row, dict) else row
        curve = GC_MakeSegment(p(row[0]), p(row[1])).Value()
    elif collection == "circles":
        return BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(p(row["center"]), normal), row["r"])).Edge()
    elif collection == "arcs":
        if "center" not in row and "points" in row:
            return BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(*(p(pid) for pid in row["points"])).Value()).Edge()
        center, start, end = [p(row[k]) for k in ("center", "start", "end")]
        axis = gp_Ax2(center, normal if row["ccw"] else normal.Reversed(), gp_Dir(gp_Vec(center, start)))
        circle = gp_Circ(axis, center.Distance(start))
        curve = GC_MakeArcOfCircle(circle, start, end, True).Value()
    elif collection == "ellipses":
        center, major = p(row["center"]), p(row["major"])
        radius = center.Distance(major)
        axis_normal = normal if row.get("ccw", True) else normal.Reversed()
        ellipse = gp_Elips(gp_Ax2(center, axis_normal, gp_Dir(gp_Vec(center, major))),
                           radius, radius*row["minor_ratio"])
        if "start" not in row:
            return BRepBuilderAPI_MakeEdge(ellipse).Edge()
        curve = GC_MakeArcOfEllipse(ellipse, p(row["start"]), p(row["end"]), True).Value()
    elif collection == "conics":
        weight = row["rho"]/(1-row["rho"])
        curve = bspline([p(row[k]) for k in ("start", "apex", "end")], 2,
                        [0., 1.], [3, 3], [1., weight, 1.])
    else:
        curve = spline_curve([p(pid) for pid in row["points"]], row.get("kind", "fit"), row.get("closed", False), row)
    return BRepBuilderAPI_MakeEdge(curve).Edge()


def curve_geometry(sketch, eid):
    collection = next((key for key in ("lines", "circles", "arcs", "ellipses", "conics", "splines")
                       if eid in sketch.get(key, {})), None)
    if collection is None:
        raise ValueError(f"unsupported curve {eid}")
    plane = {"origin": (0., 0., 0.), "normal": (0., 0., 1.), "xdir": (1., 0., 0.)}
    edge = entity_edge(sketch, collection, sketch[collection][eid], plane)
    adaptor = BRepAdaptor_Curve(edge)
    return BRep_Tool.Curve_s(edge, 0., 0.), adaptor.FirstParameter(), adaptor.LastParameter()


def _curve2d(sketch, eid, extend=False):
    curve, lower, upper = curve_geometry(sketch, eid)
    curve = GeomAPI.To2d_s(curve, gp_Pln(gp_Pnt(0., 0., 0.), gp_Dir(0., 0., 1.)))
    return curve if extend else Geom2d_TrimmedCurve(curve, lower, upper)


def intersections(sketch, first, second, extend_first=False):
    a, b = _curve2d(sketch, first, extend_first), _curve2d(sketch, second)
    inter = Geom2dAPI_InterCurveCurve(a, b, 1e-12)
    if inter.NbSegments():
        raise ValueError("overlapping curves do not have isolated intersections")
    result = []
    for i in range(1, inter.NbPoints()+1):
        p = inter.Point(i)
        value = [p.X(), p.Y()]
        if not any(math.dist(value, other) < 1e-11 for other in result):
            result.append(value)
    return result


def parameter(sketch, eid, point):
    curve = _curve2d(sketch, eid)
    projection = Geom2dAPI_ProjectPointOnCurve(gp_Pnt2d(*point), curve)
    if not projection.NbPoints():
        raise ValueError("cannot project pick onto curve")
    lower, upper = curve.FirstParameter(), curve.LastParameter()
    t = projection.LowerDistanceParameter()
    for _ in range(12):
        p, d, dd = gp_Pnt2d(), gp_Vec2d(), gp_Vec2d()
        curve.D2(t, p, d, dd)
        delta = gp_Vec2d(gp_Pnt2d(*point), p)
        derivative = d.Dot(d)+delta.Dot(dd)
        if abs(derivative) < 1e-20:
            break
        next_t = max(lower, min(upper, t-delta.Dot(d)/derivative))
        if abs(next_t-t) < 1e-14:
            t = next_t
            break
        t = next_t
    return (t-lower)/(upper-lower)


def curve_point(sketch, eid, parameter):
    curve, lower, upper = curve_geometry(sketch, eid)
    if curve.IsClosed() and not curve.IsPeriodic():
        parameter %= 1.
    p = curve.Value(lower+(upper-lower)*parameter)
    return [p.X(), p.Y()]


def differential(sketch, eid, endpoint):
    curve, lower, upper = curve_geometry(sketch, eid)
    p, d, dd = gp_Pnt(), gp_Vec(), gp_Vec()
    curve.D2(lower if endpoint == "start" else upper, p, d, dd)
    speed = math.hypot(d.X(), d.Y())
    if speed < 1e-12:
        raise ValueError("curve endpoint tangent is degenerate")
    return [p.X(), p.Y()], [d.X()/speed, d.Y()/speed], (d.X()*dd.Y()-d.Y()*dd.X())/speed**3


def segment(sketch, eid, lower, upper):
    curve, first, last = curve_geometry(sketch, eid)
    curve = curve.Copy()
    if (lower < 0 or upper > 1) and curve.IsClosed() and not curve.IsPeriodic():
        curve.SetPeriodic()
    curve.Segment(first+(last-first)*lower, first+(last-first)*upper, 1e-14)
    points = [[curve.Pole(i).X(), curve.Pole(i).Y()] for i in range(1, curve.NbPoles()+1)]
    if eid in sketch.get("conics", {}):
        weight = curve.Weight(2)/math.sqrt(curve.Weight(1)*curve.Weight(3))
        return {"points": points, "rho": weight/(1+weight)}
    return {"points": points, "degree": curve.Degree(),
            "knots": [curve.Knot(i) for i in range(1, curve.NbKnots()+1)],
            "multiplicities": [curve.Multiplicity(i) for i in range(1, curve.NbKnots()+1)],
            **({"weights": [curve.Weight(i) for i in range(1, curve.NbPoles()+1)]} if curve.IsRational() else {})}


def _wires(edges):
    pending = []
    wires = []
    for edge in edges:
        curve = BRepAdaptor_Curve(edge)
        pending.append((edge, curve.Value(curve.FirstParameter()), curve.Value(curve.LastParameter())))
    while pending:
        edge, first, last = pending.pop(0)
        chain = [edge]
        while first.Distance(last) > TOLERANCE:
            matches = [(i, False) for i, (_, a, b) in enumerate(pending) if last.Distance(a) < TOLERANCE]
            matches += [(i, True) for i, (_, a, b) in enumerate(pending) if last.Distance(b) < TOLERANCE]
            if not matches:
                # Reverse the unfinished chain once to include both halves of an open component.
                matches = [(i, False) for i, (_, a, b) in enumerate(pending) if first.Distance(b) < TOLERANCE]
                matches += [(i, True) for i, (_, a, b) in enumerate(pending) if first.Distance(a) < TOLERANCE]
                if not matches:
                    break
                chain = [TopoDS.Edge_s(e.Reversed()) for e in reversed(chain)]
                first, last = last, first
            if len(matches) != 1:
                raise ValueError("sketch profile is branched")
            i, reverse = matches[0]
            edge, a, b = pending.pop(i)
            chain.append(TopoDS.Edge_s(edge.Reversed()) if reverse else edge)
            last = a if reverse else b
        if first.Distance(last) > TOLERANCE:
            continue
        maker = BRepBuilderAPI_MakeWire()
        for edge in chain:
            maker.Add(edge)
        if not maker.IsDone():
            raise ValueError("cannot connect exact profile edges")
        wires.append(maker.Wire())
    return wires


def profile_faces(sketch, plane):
    excluded = set(sketch.get("construction", [])) | set(sketch.get("centerlines", []))
    edges = [entity_edge(sketch, collection, row, plane)
             for collection in ("lines", "arcs", "circles", "ellipses", "conics", "splines")
             for eid, row in sketch.get(collection, {}).items() if eid not in excluded]
    wires = _wires(edges)
    _, _, support = _frame(plane)
    faces = [BRepBuilderAPI_MakeFace(support, wire, True).Face() for wire in wires]
    containers = [[] for _ in wires]
    for i, wire in enumerate(wires):
        vertex = BRepTools_WireExplorer(wire).CurrentVertex()
        point = BRep_Tool.Pnt_s(vertex)
        for j, face in enumerate(faces):
            if i == j:
                continue
            distance = BRepExtrema_DistShapeShape(wire, wires[j])
            if not distance.IsDone() or distance.Value() < TOLERANCE:
                legacy = not any(sketch.get(key) for key in
                                 ("arcs", "ellipses", "conics", "texts", "construction", "centerlines"))
                if legacy and sketch.get("lines") and sketch.get("circles"):
                    return profile_faces(dict(sketch, circles={}), plane)
                raise ValueError("profile boundaries intersect or touch")
            if BRepClass_FaceClassifier(face, point, TOLERANCE).State() == TopAbs_IN:
                containers[i].append(j)
    result = []
    for i, face in enumerate(faces):
        depth = len(containers[i])
        if depth % 2:
            continue
        maker = BRepBuilderAPI_MakeFace(face)
        for j, inside in enumerate(containers):
            if i in inside and len(inside) == depth+1:
                hole = BRepTools.OuterWire_s(faces[j])
                maker.Add(TopoDS.Wire_s(hole.Reversed()))
        face = maker.Face()
        if not BRepCheck_Analyzer(face).IsValid():
            raise ValueError("invalid exact profile face")
        result.append(face)
    for eid, row in sketch.get("texts", {}).items():
        if eid in excluded or "outlines_uv" not in row:
            continue
        shape = text_shape(row)
        point, normal, _ = _frame(plane)
        origin, x, y = point((0, 0)), point((1, 0)), point((0, 1))
        u, v = gp_Vec(origin, x), gp_Vec(origin, y)
        trsf = gp_Trsf()
        trsf.SetValues(u.X(), v.X(), normal.X(), origin.X(),
                       u.Y(), v.Y(), normal.Y(), origin.Y(),
                       u.Z(), v.Z(), normal.Z(), origin.Z())
        shape = BRepBuilderAPI_Transform(shape, trsf, True).Shape()
        explorer = TopExp_Explorer(shape, TopAbs_FACE)
        while explorer.More():
            result.append(TopoDS.Face_s(explorer.Current()))
            explorer.Next()
    if not result:
        raise ValueError("sketch has no non-construction closed profile")
    return result


def text_shape(row):
    font_path = row.get("font")
    if not font_path or not Path(font_path).is_file():
        raise ValueError("No font found for exact text profile; restore the sketch's font file")
    font = StdPrs_BRepFont(NCollection_Utf8String(font_path), row["height"])
    parts = [row["text"]] if row["mode"] == "frame" else list(row["text"])
    builder = BRep_Builder()
    result = TopoDS_Compound()
    builder.MakeCompound(result)
    offset = 0
    for text in parts:
        shape = StdPrs_BRepTextBuilder().Perform(font, NCollection_Utf8String(text))
        source = _text_outlines(shape)
        if not source:
            continue
        target = row["outlines_uv"][offset:offset+len(source)]
        offset += len(source)
        a = np.array([p+[1.] for loop in source for p in loop])
        b = np.array([p for loop in target for p in loop])
        if len(a) != len(b):
            raise ValueError("text font outlines no longer match the saved sketch")
        matrix, _, rank, _ = np.linalg.lstsq(a, b, rcond=None)
        if rank < 3 or np.max(np.abs(a @ matrix-b)) > TOLERANCE:
            raise ValueError("text font outlines no longer match the saved sketch")
        scale = math.sqrt(abs(np.linalg.det(matrix[:2])))
        trsf = gp_Trsf()
        trsf.SetValues(matrix[0, 0], matrix[1, 0], 0., matrix[2, 0],
                       matrix[0, 1], matrix[1, 1], 0., matrix[2, 1],
                       0., 0., scale, 0.)
        builder.Add(result, BRepBuilderAPI_Transform(shape, trsf, True).Shape())
    if offset != len(row["outlines_uv"]):
        raise ValueError("text font outlines no longer match the saved sketch")
    return result


def _text_outlines(shape):
    explorer = TopExp_Explorer(shape, TopAbs_WIRE)
    loops = []
    while explorer.More():
        edges = BRepTools_WireExplorer(TopoDS.Wire_s(explorer.Current()))
        loop = []
        while edges.More():
            edge = edges.Current()
            curve = BRepAdaptor_Curve(edge)
            lower, upper = curve.FirstParameter(), curve.LastParameter()
            points = [curve.Value(lower+(upper-lower)*i/16) for i in range(17)]
            if edge.Orientation() == TopAbs_REVERSED:
                points.reverse()
            loop.extend([[p.X(), p.Y()] for p in points][:-1])
            edges.Next()
        if loop:
            loops.append(loop+[list(loop[0])])
        explorer.Next()
    return loops
