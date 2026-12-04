"""Exact work-plane references and their replayable source descriptions."""

from __future__ import annotations

import copy
import math

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.Geom import Geom_Plane, Geom_TrimmedCurve
from OCP.GeomAbs import GeomAbs_Line, GeomAbs_Circle, GeomAbs_Ellipse
from OCP.GeomConvert import GeomConvert
from OCP.GeomProjLib import GeomProjLib
from OCP.IntTools import IntTools_EdgeEdge
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt


def sources(value, mode):
    if not isinstance(value, list) or not value:
        raise ValueError("sources must be a nonempty array")
    result = []
    for source in value:
        if not isinstance(source, dict) or set(source)-{"kind", "id", "body_id", "sketch_id"}:
            raise ValueError("invalid projection source fields")
        kind = source.get("kind")
        if kind not in ("body", "face", "edge", "vertex", "sketch", "axis", "point"):
            raise ValueError("invalid projection source kind")
        if mode == "intersect" and kind not in ("body", "face"):
            raise ValueError("intersect sources must be bodies or faces")
        for key in ("body_id", "sketch_id"):
            if key in source and (not isinstance(source[key], str) or not source[key].strip()):
                raise ValueError(f"{key} must be an ID")
        ident = source.get("id")
        if kind in ("edge", "face", "vertex"):
            if type(ident) is not int or ident < 0:
                raise ValueError(f"{kind} id must be a nonnegative integer")
        elif kind in ("sketch", "axis", "point"):
            if not isinstance(ident, str) or not ident.strip():
                raise ValueError(f"{kind} id must be an ID")
        if kind == "sketch" and not source.get("sketch_id"):
            raise ValueError("sketch sources require sketch_id")
        result.append(copy.deepcopy(source))
    return result


def request(sk, mode, refs, sketch_module, linked=True, body_id=None):
    refs = sources(refs, mode)
    for ref in refs:
        if ref["kind"] in ("body", "face", "edge", "vertex") and "body_id" not in ref:
            if body_id is None:
                raise ValueError("projection requires a source body")
            ref["body_id"] = body_id
    ident = sketch_module._nid(sk, "proj")
    sk.setdefault("projected", {})[ident] = {
        "mode": mode, "sources": refs, "linked": bool(linked), "generated": {}, "entities": [],
    }
    if mode == "project" and len(refs) == 1 and refs[0]["kind"] == "edge":
        sk["projected"][ident].update(edge_id=refs[0]["id"], source="body-edge")
    return ident


def unlink(sk, ids):
    if not isinstance(ids, list) or not ids:
        raise ValueError("unlink requires projection IDs")
    for ident in ids:
        row = sk.get("projected", {}).get(ident)
        if not row or "mode" not in row:
            raise ValueError(f"unknown projection {ident}")
        row["linked"] = False
        sk["constraints"] = [c for c in sk["constraints"] if c.get("id") != ident+":link"]


def _subshapes(shape, kind, cast):
    exp = TopExp_Explorer(shape, kind)
    result = []
    while exp.More():
        value = cast(exp.Current())
        if not any(value.IsSame(other) for other in result):
            result.append(value)
        exp.Next()
    return result


def _selected(values, index, kind):
    if not 0 <= index < len(values):
        raise ValueError(f"source {kind} {index} no longer exists")
    return values[index]


def _body_edges(safe, body):
    return safe._unique_edge_polylines(safe._as_occt(body).raw, safe.TESSELLATION_DEFLECTION)[1]


def _same_trimmed_edge(picked, candidate, picked_curve, picked_length):
    curve = BRepAdaptor_Curve(candidate)
    if curve.GetType() != picked_curve.GetType():
        return False
    first, last = curve.FirstParameter(), curve.LastParameter()
    if not math.isclose(GCPnts_AbscissaPoint.Length_s(curve), picked_length, rel_tol=0, abs_tol=1e-7):
        return False
    overlap = IntTools_EdgeEdge(picked, candidate)
    overlap.Perform()
    if not overlap.IsDone():
        return False

    def covers(start, end, bounds):
        eps = min(1e-7, (end - start) * 1e-8)
        return bounds[0] <= start + eps and bounds[1] >= end - eps

    parts = overlap.CommonParts()
    for i in range(1, parts.Size() + 1):
        part = parts.Value(i)
        if part.Type() == TopAbs_EDGE and covers(
            picked_curve.FirstParameter(), picked_curve.LastParameter(), part.Range1(),
        ) and any(covers(first, last, (r.First(), r.Last())) for r in part.Ranges2()):
            return True
    return False


def bind_edge_picks(sk, projection_ids, safe, viewport_bodies, sketch_bodies):
    """Bind only new picks to sketch-history ordinals; no pick data is persisted."""
    edge_tables = {}
    for ident in projection_ids:
        row = sk["projected"][ident]
        for ref in row["sources"]:
            if ref["kind"] != "edge":
                continue
            body_id = ref["body_id"]
            if body_id not in sketch_bodies:
                raise ValueError("Project source body does not exist at this sketch history position; create a later sketch")
            if body_id not in edge_tables:
                edge_tables[body_id] = (_body_edges(safe, viewport_bodies[body_id]),
                                        _body_edges(safe, sketch_bodies[body_id]))
            viewport_edges, sketch_edges = edge_tables[body_id]
            picked = _selected(viewport_edges, ref["id"], "edge")
            matches = [i for i, edge in enumerate(sketch_edges) if picked.IsSame(edge)]
            if not matches:
                curve = BRepAdaptor_Curve(picked)
                length = GCPnts_AbscissaPoint.Length_s(curve)
                matches = [i for i, edge in enumerate(sketch_edges) if _same_trimmed_edge(picked, edge, curve, length)]
            if len(matches) != 1:
                raise ValueError("Project edge has no unique match at this sketch history position; create a later sketch")
            ref["id"] = matches[0]
        if "edge_id" in row:
            row["edge_id"] = row["sources"][0]["id"]


def _geometry(ref, context, plane, mode, sketch_module):
    safe, works = context["safe"], context["works"]
    kind = ref["kind"]
    if kind in ("axis", "point"):
        if kind == "point":
            return [], [works.resolve_point(ref["id"])["origin"]], True
        axis = works.resolve_axis(ref["id"])
        a = [axis["origin"][i]-10*axis["direction"][i] for i in range(3)]
        b = [axis["origin"][i]+10*axis["direction"][i] for i in range(3)]
        return [BRepBuilderAPI_MakeEdge(gp_Pnt(*a), gp_Pnt(*b)).Edge()], [], True
    if kind == "sketch":
        source = context["sketches"].get(ref["sketch_id"])
        if source is None:
            raise ValueError("sketch source must be an earlier sketch")
        eid = ref["id"]
        if eid in source["points"]:
            return [], [safe.plane_point_uv(source["plane"], *source["points"][eid])], False
        collection = next((key for key in ("lines", "circles", "arcs", "ellipses", "conics", "splines")
                           if eid in source.get(key, {})), None)
        if collection is None:
            raise ValueError("source sketch curve no longer exists")
        profiles = sketch_module._tools()._profiles()
        return [profiles.entity_edge(source, collection, source[collection][eid], source["plane"])], [], False
    body = context["bodies"].get(ref["body_id"])
    if body is None:
        raise ValueError(f"source body {ref['body_id']} is not available before this sketch")
    if kind == "edge":
        return [_selected(_body_edges(safe, body), ref["id"], kind)], [], False
    shape = safe._as_occt(body).raw
    if kind == "vertex":
        vertex = _selected(_subshapes(shape, TopAbs_VERTEX, TopoDS.Vertex_s), ref["id"], kind)
        p = BRep_Tool.Pnt_s(vertex)
        return [], [[p.X(), p.Y(), p.Z()]], False
    if kind == "face":
        shape = _selected(_subshapes(shape, TopAbs_FACE, TopoDS.Face_s), ref["id"], kind)
    if mode == "intersect":
        section = BRepAlgoAPI_Section(shape, plane, False)
        section.Approximation(False)
        section.Build()
        if not section.IsDone():
            raise ValueError("sketch section failed")
        return _subshapes(section.Shape(), TopAbs_EDGE, TopoDS.Edge_s), [], False
    return _subshapes(shape, TopAbs_EDGE, TopoDS.Edge_s), [], False


def _descriptor(edge, plane, sketch_module):
    uv = lambda p: sketch_module._world_to_uv(plane, (p.X(), p.Y(), p.Z()))
    curve = BRepAdaptor_Curve(edge)
    first, last = curve.FirstParameter(), curve.LastParameter()
    kind = curve.GetType()
    if kind == GeomAbs_Line:
        a, b = uv(curve.Value(first)), uv(curve.Value(last))
        return {"type": "points", "value": a} if math.dist(a, b) < 1e-10 else {"type": "lines", "value": [a, b]}
    if kind in (GeomAbs_Circle, GeomAbs_Ellipse):
        analytic = curve.Circle() if kind == GeomAbs_Circle else curve.Ellipse()
        center = analytic.Location()
        direction = analytic.XAxis().Direction()
        radius = analytic.Radius() if kind == GeomAbs_Circle else analytic.MajorRadius()
        ccw = sum(analytic.Axis().Direction().Coord(i+1)*plane["normal"][i] for i in range(3)) > 0
        result = {"type": "circles" if kind == GeomAbs_Circle else "ellipses", "center": uv(center)}
        if kind == GeomAbs_Circle:
            result["r"] = radius
        else:
            result["major"] = uv(gp_Pnt(*[center.Coord(i+1)+radius*direction.Coord(i+1) for i in range(3)]))
            result["minor_ratio"] = analytic.MinorRadius()/radius
        if abs(last-first) < 2*math.pi-1e-9:
            if kind == GeomAbs_Circle:
                result["type"] = "arcs"
            result.update(start=uv(curve.Value(first)), end=uv(curve.Value(last)), ccw=ccw)
        return result
    raw = BRep_Tool.Curve_s(edge, 0., 0.)
    spline = GeomConvert.CurveToBSplineCurve_s(Geom_TrimmedCurve(raw, first, last))
    result = {"type": "splines", "points": [uv(spline.Pole(i)) for i in range(1, spline.NbPoles()+1)],
              "kind": "control", "closed": spline.IsClosed(), "degree": spline.Degree(), "samples": 128,
              "knots": [spline.Knot(i) for i in range(1, spline.NbKnots()+1)],
              "multiplicities": [spline.Multiplicity(i) for i in range(1, spline.NbKnots()+1)]}
    if spline.IsRational():
        result["weights"] = [spline.Weight(i) for i in range(1, spline.NbPoles()+1)]
    return result


def refresh(sk, context, sketch_module):
    plane = sk["plane"]
    support = gp_Pln(gp_Pnt(*plane["origin"]), gp_Dir(*plane["normal"]))
    for ident, row in sk.get("projected", {}).items():
        if "mode" not in row or not row.get("linked") and row.get("generated"):
            continue
        descriptors = []
        for ref in sources(row["sources"], row["mode"]):
            edges, points, construction = _geometry(ref, context, support, row["mode"], sketch_module)
            for xyz in points:
                descriptors.append({"type": "points", "value": sketch_module._world_to_uv(plane, xyz), "construction": construction})
            for edge in edges:
                if row["mode"] == "project":
                    adaptor = BRepAdaptor_Curve(edge)
                    if adaptor.GetType() == GeomAbs_Line:
                        ends = [sketch_module._world_to_uv(plane, adaptor.Value(t).Coord()) for t in (adaptor.FirstParameter(), adaptor.LastParameter())]
                        if math.dist(*ends) < 1e-10:
                            desc = {"type": "points", "value": ends[0], "construction": construction}
                            if not any(_same_descriptor(desc, other) for other in descriptors):
                                descriptors.append(desc)
                            continue
                    raw = BRep_Tool.Curve_s(edge, 0., 0.)
                    if adaptor.GetType() in (GeomAbs_Circle, GeomAbs_Ellipse):
                        analytic = adaptor.Circle() if adaptor.GetType() == GeomAbs_Circle else adaptor.Ellipse()
                        orientation = sum(analytic.Axis().Direction().Coord(i+1)*plane["normal"][i] for i in range(3))
                        if abs(orientation) > 1e-12:
                            projected = GeomProjLib.ProjectOnPlane_s(raw, Geom_Plane(support), support.Axis().Direction(), False)
                            desc = _descriptor(BRepBuilderAPI_MakeEdge(projected).Edge(), plane, sketch_module)
                            if adaptor.LastParameter()-adaptor.FirstParameter() < 2*math.pi-1e-9:
                                if desc["type"] == "circles":
                                    desc["type"] = "arcs"
                                desc.update(start=sketch_module._world_to_uv(plane, adaptor.Value(adaptor.FirstParameter()).Coord()),
                                            end=sketch_module._world_to_uv(plane, adaptor.Value(adaptor.LastParameter()).Coord()),
                                            ccw=orientation > 0)
                            desc["construction"] = construction
                            if not any(_same_descriptor(desc, other) for other in descriptors):
                                descriptors.append(desc)
                            continue
                    projected = GeomProjLib.ProjectOnPlane_s(raw, Geom_Plane(support), support.Axis().Direction(), True)
                    if projected is None:
                        raise ValueError("curve has no plane projection")
                    edge = BRepBuilderAPI_MakeEdge(projected, adaptor.FirstParameter(), adaptor.LastParameter()).Edge()
                desc = _descriptor(edge, plane, sketch_module)
                desc["construction"] = construction
                if not any(_same_descriptor(desc, other) for other in descriptors):
                    descriptors.append(desc)
        if not descriptors:
            raise ValueError("selection does not intersect the sketch plane" if row["mode"] == "intersect" else "selection has no projectable geometry")
        _install(sk, ident, row, descriptors, sketch_module)


def _same_descriptor(first, second):
    if first.keys() != second.keys():
        return False
    def equal(a, b):
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return abs(a-b) < 1e-10
        if isinstance(a, list) and isinstance(b, list):
            return len(a) == len(b) and all(equal(x, y) for x, y in zip(a, b))
        return a == b
    return all(equal(first[k], second[k]) for k in first)


def _install(sk, ident, row, descriptors, sketch_module):
    previous = row.get("generated", {})
    old_ids = {eid for ids in previous.values() for eid in ids}
    for collection, ids in previous.items():
        for eid in ids:
            sk[collection].pop(eid, None)
    sk["constraints"] = [c for c in sk.get("constraints", []) if c.get("id") != ident+":link"]
    sk["construction"] = [eid for eid in sk.get("construction", []) if eid not in old_ids]
    generated, point_cache = {}, []
    def put(collection, value, prefix):
        items = generated.setdefault(collection, [])
        old = previous.get(collection, [])
        eid = old[len(items)] if len(items) < len(old) else sketch_module._nid(sk, prefix)
        sk.setdefault(collection, {})[eid] = value
        items.append(eid)
        return eid
    def point(value):
        match = next((pid for pid, uv in point_cache if math.dist(value, uv) < 1e-11), None)
        if match:
            return match
        pid = put("points", list(value), "p")
        point_cache.append((pid, list(value)))
        return pid
    entities = []
    for desc in descriptors:
        desc = copy.deepcopy(desc)
        kind, construction = desc.pop("type"), desc.pop("construction")
        if kind == "points":
            eid = point(desc["value"])
        elif kind == "lines":
            eid = put(kind, [point(p) for p in desc["value"]], "l")
        else:
            for key in ("center", "major", "start", "end"):
                if key in desc:
                    desc[key] = point(desc[key])
            if "points" in desc:
                desc["points"] = [point(p) for p in desc["points"]]
            eid = put(kind, desc, {"circles": "c", "arcs": "a", "ellipses": "e", "splines": "s"}[kind])
        entities.append(eid)
        if construction:
            sk["construction"].append(eid)
    row.update(generated=generated, entities=entities, lines=generated.get("lines", []))
    if row.get("linked"):
        sk["constraints"].append({"id": ident+":link", "kind": "fix", "a": generated["points"][0],
                                  "snapshot": {"points": {pid: copy.deepcopy(sk["points"][pid]) for pid in generated["points"]},
                                               "radii": {cid: sk["circles"][cid]["r"] for cid in generated.get("circles", [])}}})
