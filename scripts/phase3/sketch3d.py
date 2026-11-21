#!/usr/bin/env python3
"""3D sketch entities and spatial curves evaluated with native OCCT (OCP).

Entities are stored in world millimetres on a ``sketch3d`` history node. Each
entity is validated and rebuilt as an OCCT edge (or vertex/text frame) on every
replay; include/intersection curves are derived from the target body.
"""

from __future__ import annotations

import math

ENTITY_KINDS = (
    "point", "line", "arc", "circle", "ellipse", "rectangle", "spline", "conic",
    "text", "include", "intersection",
)
TOL = 1e-9
FIT_TOL = 1e-6
MAX_ENTITIES = 200
MAX_TEXT = 200
SAMPLES = 48


class Sketch3DError(ValueError):
    pass


def _num(value, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Sketch3DError(f"{label} must be a finite number")
    value = float(value)
    if not math.isfinite(value):
        raise Sketch3DError(f"{label} must be a finite number")
    return value


def _vec(value, label: str) -> tuple[float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise Sketch3DError(f"{label} must be an [x, y, z] triple")
    return tuple(_num(v, f"{label}[{i}]") for i, v in enumerate(value))


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(a):
    return math.sqrt(_dot(a, a))


def _unit(a, label):
    n = _norm(a)
    if n <= TOL:
        raise Sketch3DError(f"{label} must be non-zero")
    return (a[0] / n, a[1] / n, a[2] / n)


def _pnt(p):
    from OCP.gp import gp_Pnt

    return gp_Pnt(*p)


def _dir(d):
    from OCP.gp import gp_Dir

    return gp_Dir(*d)


def _edge_data(edge) -> dict:
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GCPnts import GCPnts_AbscissaPoint

    curve = BRepAdaptor_Curve(edge)
    first, last = curve.FirstParameter(), curve.LastParameter()
    samples = []
    for i in range(SAMPLES + 1):
        p = curve.Value(first + (last - first) * i / SAMPLES)
        samples.append([p.X(), p.Y(), p.Z()])
    length = GCPnts_AbscissaPoint.Length_s(curve, first, last, 1e-10)
    return {"samples": samples, "length": float(length)}


def _make_edge(curve_or_gp, *args):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge

    maker = BRepBuilderAPI_MakeEdge(curve_or_gp, *args)
    if not maker.IsDone():
        raise Sketch3DError("OCCT could not build the curve edge")
    return maker.Edge()


def _curves(edges: list) -> dict:
    data = [_edge_data(e) for e in edges]
    return {"curves": [d["samples"] for d in data], "length": sum(d["length"] for d in data)}


def _body_shape(body):
    if body is None:
        raise Sketch3DError("this 3D sketch entity needs an active solid body")
    if getattr(body, "backend", None) != "occt":
        raise Sketch3DError("include/intersection need a retained native OCCT body")
    return body.raw


def _unique_edges(shape) -> list:
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedMapOfShape
    from OCP.TopoDS import TopoDS

    emap = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_EDGE, emap)
    return [TopoDS.Edge_s(emap.FindKey(i)) for i in range(1, emap.Extent() + 1)]


def _faces(shape) -> list:
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    out = []
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        out.append(TopoDS.Face_s(exp.Current()))
        exp.Next()
    return out


def _edge_endpoints(edge):
    from OCP.BRepAdaptor import BRepAdaptor_Curve

    c = BRepAdaptor_Curve(edge)
    a, b = c.Value(c.FirstParameter()), c.Value(c.LastParameter())
    return (a.X(), a.Y(), a.Z()), (b.X(), b.Y(), b.Z())


TEXT_FONTS = ("Noto Sans CJK TC", "DejaVu Sans")


def _text_shape(text, anchor, normal, xdir, height):
    from OCP.Font import Font_FA_Regular, Font_StrictLevel_Any
    from OCP.Graphic3d import Graphic3d_HTA_LEFT, Graphic3d_VTA_BOTTOM
    from OCP.NCollection import NCollection_Utf8String
    from OCP.StdPrs import StdPrs_BRepFont, StdPrs_BRepTextBuilder
    from OCP.TCollection import TCollection_AsciiString
    from OCP.gp import gp_Ax3

    for name in TEXT_FONTS:
        font = StdPrs_BRepFont()
        if font.FindAndInit(TCollection_AsciiString(name), Font_FA_Regular, height, Font_StrictLevel_Any):
            axes = gp_Ax3(_pnt(anchor), _dir(normal), _dir(xdir))
            shape = StdPrs_BRepTextBuilder().Perform(
                font, NCollection_Utf8String(text), axes, Graphic3d_HTA_LEFT, Graphic3d_VTA_BOTTOM
            )
            if not shape.IsNull():
                return shape, name
    raise Sketch3DError("no outline font is available for 3D sketch text")


def _bounds(shape):
    from OCP.BRepBndLib import BRepBndLib
    from OCP.Bnd import Bnd_Box

    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    lo = box.Get()
    return {"min": list(lo[:3]), "max": list(lo[3:])}


def evaluate(entity: dict, body=None, edge_lister=None) -> dict:
    """Validate one entity and return its normalized definition plus geometry."""
    if not isinstance(entity, dict):
        raise Sketch3DError("3D sketch entity must be an object")
    kind = entity.get("kind")
    if kind not in ENTITY_KINDS:
        raise Sketch3DError(f"unknown 3D sketch entity kind {kind!r}")
    from OCP.gp import gp_Ax2, gp_Circ, gp_Elips

    if kind == "point":
        p = _vec(entity.get("point"), "point")
        return {"definition": {"kind": kind, "point": list(p)},
                "points": [list(p)], "curves": [], "length": 0.0, "metrics": {"point": list(p)}}
    if kind == "line":
        a, b = _vec(entity.get("start"), "start"), _vec(entity.get("end"), "end")
        if _norm(_sub(b, a)) <= TOL:
            raise Sketch3DError("3D line endpoints must not coincide")
        geo = _curves([_make_edge(_pnt(a), _pnt(b))])
        return {"definition": {"kind": kind, "start": list(a), "end": list(b)},
                "points": [list(a), list(b)], **geo,
                "metrics": {"length": geo["length"], "dz": b[2] - a[2]}}
    if kind in ("arc", "circle"):
        c = _vec(entity.get("center"), "center")
        r = _num(entity.get("radius"), "radius")
        if r <= TOL:
            raise Sketch3DError("radius must be positive")
        n = _unit(_vec(entity.get("normal"), "normal"), "normal")
        if kind == "circle":
            ref = (1.0, 0.0, 0.0) if abs(n[0]) < 0.9 else (0.0, 1.0, 0.0)
            xdir = _unit(_cross(_cross(n, ref), n), "circle reference")
            circ = gp_Circ(gp_Ax2(_pnt(c), _dir(n), _dir(xdir)), r)
            geo = _curves([_make_edge(circ)])
            return {"definition": {"kind": kind, "center": list(c), "radius": r, "normal": list(n)},
                    "points": [list(c)], **geo,
                    "metrics": {"radius": r, "normal": list(n), "circumference": geo["length"]}}
        s, e = _vec(entity.get("start"), "start"), _vec(entity.get("end"), "end")
        for label, p in (("start", s), ("end", e)):
            v = _sub(p, c)
            if abs(_norm(v) - r) > FIT_TOL or abs(_dot(v, n)) > FIT_TOL:
                raise Sketch3DError(f"arc {label} point is not on the declared circle")
        vs, ve = _unit(_sub(s, c), "start"), _unit(_sub(e, c), "end")
        if _norm(_sub(vs, ve)) <= FIT_TOL:
            raise Sketch3DError("arc start and end must differ")
        sweep = math.atan2(_dot(_cross(vs, ve), n), _dot(vs, ve))
        if sweep <= 0:
            sweep += 2 * math.pi
        circ = gp_Circ(gp_Ax2(_pnt(c), _dir(n), _dir(vs)), r)
        geo = _curves([_make_edge(circ, 0.0, sweep)])
        return {"definition": {"kind": kind, "center": list(c), "radius": r, "normal": list(n),
                               "start": list(s), "end": list(e)},
                "points": [list(s), list(e), list(c)], **geo,
                "metrics": {"radius": r, "sweep_deg": math.degrees(sweep), "length": geo["length"]}}
    if kind == "ellipse":
        c = _vec(entity.get("center"), "center")
        major, minor = _vec(entity.get("major"), "major"), _vec(entity.get("minor"), "minor")
        a, b = _norm(major), _norm(minor)
        if a <= TOL or b <= TOL:
            raise Sketch3DError("ellipse axes must be non-zero")
        if _norm(_cross(major, minor)) <= TOL * a * b + TOL:
            raise Sketch3DError("ellipse axes must not be collinear")
        if abs(_dot(major, minor)) > FIT_TOL * a * b:
            raise Sketch3DError("ellipse axes must be orthogonal")
        if b > a + FIT_TOL:
            raise Sketch3DError("ellipse major axis must be at least the minor axis")
        n = _unit(_cross(major, minor), "ellipse normal")
        el = gp_Elips(gp_Ax2(_pnt(c), _dir(n), _dir(_unit(major, "major"))), a, b)
        geo = _curves([_make_edge(el)])
        return {"definition": {"kind": kind, "center": list(c), "major": list(major), "minor": list(minor)},
                "points": [list(c)], **geo,
                "metrics": {"semi_major": a, "semi_minor": b, "normal": list(n), "perimeter": geo["length"]}}
    if kind == "rectangle":
        o = _vec(entity.get("origin"), "origin")
        u, v = _vec(entity.get("u"), "u"), _vec(entity.get("v"), "v")
        lu, lv = _norm(u), _norm(v)
        if lu <= TOL or lv <= TOL:
            raise Sketch3DError("rectangle edges must be non-zero")
        if _norm(_cross(u, v)) <= TOL * lu * lv + TOL:
            raise Sketch3DError("rectangle edge directions must not be collinear")
        if abs(_dot(u, v)) > FIT_TOL * lu * lv:
            raise Sketch3DError("rectangle edge directions must be perpendicular")
        p1 = tuple(o[i] + u[i] for i in range(3))
        p2 = tuple(o[i] + u[i] + v[i] for i in range(3))
        p3 = tuple(o[i] + v[i] for i in range(3))
        corners = [o, p1, p2, p3]
        from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon

        poly = BRepBuilderAPI_MakePolygon(_pnt(o), _pnt(p1), _pnt(p2), _pnt(p3), True)
        if not poly.IsDone() or not poly.Wire().Closed():
            raise Sketch3DError("OCCT could not close the rectangle")
        edges = [_make_edge(_pnt(corners[i]), _pnt(corners[(i + 1) % 4])) for i in range(4)]
        geo = _curves(edges)
        return {"definition": {"kind": kind, "origin": list(o), "u": list(u), "v": list(v)},
                "points": [list(p) for p in corners], **geo,
                "metrics": {"edge_u": lu, "edge_v": lv, "dot_uv": _dot(u, v), "closed": True}}
    if kind == "spline":
        raw = entity.get("points")
        if not isinstance(raw, list) or len(raw) > 100:
            raise Sketch3DError("spline points must be a list of at most 100 points")
        pts = [_vec(p, f"points[{i}]") for i, p in enumerate(raw)]
        distinct = []
        for p in pts:
            if all(_norm(_sub(p, q)) > FIT_TOL for q in distinct):
                distinct.append(p)
        if len(distinct) < 2:
            raise Sketch3DError("spline needs at least two distinct fit points")
        if len(distinct) != len(pts) or any(
            _norm(_sub(pts[i + 1], pts[i])) <= FIT_TOL for i in range(len(pts) - 1)
        ):
            raise Sketch3DError("spline fit points must be distinct")
        from OCP.GeomAPI import GeomAPI_Interpolate
        from OCP.TColgp import TColgp_HArray1OfPnt

        arr = TColgp_HArray1OfPnt(1, len(pts))
        for i, p in enumerate(pts, 1):
            arr.SetValue(i, _pnt(p))
        interp = GeomAPI_Interpolate(arr, False, FIT_TOL)
        interp.Perform()
        if not interp.IsDone():
            raise Sketch3DError("OCCT spline interpolation failed")
        curve = interp.Curve()
        from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve

        deviation = max(GeomAPI_ProjectPointOnCurve(_pnt(p), curve).LowerDistance() for p in pts)
        geo = _curves([_make_edge(curve)])
        return {"definition": {"kind": kind, "points": [list(p) for p in pts]},
                "points": [list(p) for p in pts], **geo,
                "metrics": {"max_fit_deviation": deviation, "length": geo["length"]}}
    if kind == "conic":
        a, b = _vec(entity.get("start"), "start"), _vec(entity.get("end"), "end")
        s = _vec(entity.get("shoulder"), "shoulder")
        rho = _num(entity.get("rho"), "rho")
        if _norm(_sub(b, a)) <= TOL:
            raise Sketch3DError("conic endpoints must not coincide")
        if not (0.0 < rho < 1.0):
            raise Sketch3DError("conic rho must be between 0 and 1")
        n = _cross(_sub(s, a), _sub(b, a))
        if _norm(n) <= TOL * _norm(_sub(b, a)) ** 2:
            raise Sketch3DError("conic shoulder must not be collinear with the endpoints")
        n = _unit(n, "conic normal")
        from OCP.Geom import Geom_BezierCurve
        from OCP.TColgp import TColgp_Array1OfPnt
        from OCP.TColStd import TColStd_Array1OfReal

        poles = TColgp_Array1OfPnt(1, 3)
        weights = TColStd_Array1OfReal(1, 3)
        for i, (p, w) in enumerate(((a, 1.0), (s, rho / (1.0 - rho)), (b, 1.0)), 1):
            poles.SetValue(i, _pnt(p))
            weights.SetValue(i, w)
        curve = Geom_BezierCurve(poles, weights)
        geo = _curves([_make_edge(curve)])
        mid = curve.Value(0.5)
        m = (0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]), 0.5 * (a[2] + b[2]))
        measured_rho = _norm(_sub((mid.X(), mid.Y(), mid.Z()), m)) / _norm(_sub(s, m))
        plane_dev = max(abs(_dot(_sub(p, a), n)) for p in geo["curves"][0])
        return {"definition": {"kind": kind, "start": list(a), "end": list(b), "shoulder": list(s), "rho": rho},
                "points": [list(a), list(b), list(s)], **geo,
                "metrics": {"rho": measured_rho, "normal": list(n), "max_plane_deviation": plane_dev,
                            "length": geo["length"]}}
    if kind == "text":
        text = entity.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
            raise Sketch3DError(f"text must be 1-{MAX_TEXT} characters")
        anchor = _vec(entity.get("anchor"), "anchor")
        u, v = _vec(entity.get("u"), "u"), _vec(entity.get("v"), "v")
        height = _num(entity.get("height", 5.0), "height")
        if height <= TOL:
            raise Sketch3DError("text height must be positive")
        if _norm(_cross(u, v)) <= TOL:
            raise Sketch3DError("text plane must have non-zero area")
        uu = _unit(u, "u")
        n = _unit(_cross(u, v), "text normal")
        shape, font_name = _text_shape(text, anchor, n, uu, height)
        edges = _unique_edges(shape)
        if not edges:
            raise Sketch3DError("text produced no glyph outlines")
        geo = _curves(edges)
        bounds = _bounds(shape)
        offsets = [_dot(_sub(p, anchor), n) for c in geo["curves"] for p in c]
        return {"definition": {"kind": kind, "text": text, "anchor": list(anchor), "u": list(u),
                               "v": list(v), "height": height},
                "points": [list(anchor)], **geo,
                "metrics": {"text": text, "anchor": list(anchor), "normal": list(n), "height": height,
                            "font": font_name, "outline_edges": len(edges),
                            "max_plane_deviation": max(abs(o) for o in offsets),
                            "bbox": bounds}}
    if kind == "include":
        eid = entity.get("edge_id")
        if isinstance(eid, bool) or not isinstance(eid, int):
            raise Sketch3DError("include needs an integer body edge_id")
        if entity.get("element", "edge") != "edge":
            raise Sketch3DError("include accepts only a body edge selection")
        shape = _body_shape(body)
        edges = edge_lister(shape) if edge_lister else _unique_edges(shape)
        if eid < 0 or eid >= len(edges):
            raise Sketch3DError(f"edge {eid} is not an edge of the active body")
        edge = edges[eid]
        a, b = _edge_endpoints(edge)
        geo = _curves([edge])
        return {"definition": {"kind": kind, "edge_id": eid, "element": "edge"},
                "points": [list(a), list(b)], **geo, "reference": True,
                "metrics": {"start": list(a), "end": list(b), "length": geo["length"], "profile": False}}
    # intersection
    o = _vec(entity.get("plane_origin"), "plane_origin")
    n = _unit(_vec(entity.get("plane_normal"), "plane_normal"), "plane_normal")
    shape = _body_shape(body)
    face_id = entity.get("face_id")
    if face_id is not None:
        if isinstance(face_id, bool) or not isinstance(face_id, int):
            raise Sketch3DError("intersection face_id must be an integer")
        faces = _faces(shape)
        if face_id < 0 or face_id >= len(faces):
            raise Sketch3DError(f"face {face_id} is not a face of the active body")
        shape = faces[face_id]
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
    from OCP.gp import gp_Pln

    section = BRepAlgoAPI_Section(shape, gp_Pln(_pnt(o), _dir(n)), True)
    if not section.IsDone():
        raise Sketch3DError("OCCT section failed")
    edges = _unique_edges(section.Shape())
    if not edges:
        raise Sketch3DError("intersection produced no curves")
    data = [_edge_data(e) for e in edges]
    definition = {"kind": kind, "plane_origin": list(o), "plane_normal": list(n)}
    if face_id is not None:
        definition["face_id"] = face_id
    return {"definition": definition,
            "points": [], "curves": [d["samples"] for d in data],
            "length": sum(d["length"] for d in data), "reference": True,
            "metrics": {"count": len(edges), "lengths": [d["length"] for d in data],
                        "endpoints": [[d["samples"][0], d["samples"][-1]] for d in data]}}


def evaluate_sketch(params: dict, body=None, edge_lister=None) -> dict:
    """Validate a sketch3d node; returns normalized entities and per-entity geometry."""
    raw = params.get("entities")
    if not isinstance(raw, list) or len(raw) > MAX_ENTITIES:
        raise Sketch3DError(f"3D sketch entities must be a list of at most {MAX_ENTITIES}")
    seen = set()
    results = {}
    for index, entity in enumerate(raw):
        if not isinstance(entity, dict):
            raise Sketch3DError(f"3D sketch entity {index} must be an object")
        eid = entity.get("id")
        if not isinstance(eid, str) or not eid or len(eid) > 32 or eid in seen:
            raise Sketch3DError(f"3D sketch entity {index} needs a unique id")
        seen.add(eid)
        out = evaluate({k: v for k, v in entity.items() if k != "id"}, body, edge_lister)
        results[eid] = {"id": eid, "kind": entity["kind"], **out}
    return results


def next_entity_id(entities: list, kind: str) -> str:
    used = {e.get("id") for e in entities if isinstance(e, dict)}
    i = 1
    while f"{kind[:3]}{i}" in used:
        i += 1
    return f"{kind[:3]}{i}"
