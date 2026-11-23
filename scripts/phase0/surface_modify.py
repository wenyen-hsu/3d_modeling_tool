"""Native OCCT surface (sheet) modification, patch continuity and surface diagnostics."""

from __future__ import annotations

import math

try:
    field  # injected by the brep_features loader
except NameError:  # pragma: no cover - direct import
    from brep_features import POSITIVE, field, number, open_properties, subshapes, vector

SOURCES = field("json", [], "Source bodies (blank = active)", "來源本體（留白為作用中）", reference="bodies")
EDGE_POINT = lambda default: field("vector3", default, "Point on edge", "邊上點")
EDGE_REF = field("json", None, "Native edge reference", "原生邊參照", reference="edge_ref")
FACE_ID = field("integer", None, "Source face ID", "來源面 ID", minimum=0, optional=True, reference="face")
BOUNDARY_EDGES = field("json", [], "Boundary edges (blank = extend one edge)", "邊界邊（留白為延伸單邊）", reference="patch_edges")
KEEP = lambda default: field("boolean", default, "Keep source bodies", "保留來源本體")

OPS = {
    "surface_thicken": ("Thicken", "加厚", "solid", {"source_body_ids": SOURCES, "thickness": field("number", 2, "Signed thickness", "帶符號厚度"), "keep_sources": KEEP(True)}),
    "surface_press_pull": ("Surface Press Pull", "曲面按拉", "sheet", {"source_body_ids": SOURCES, "distance": field("number", 2, "Distance along normal", "沿法向距離"), "keep_sources": KEEP(False)}),
    "surface_offset": ("Surface Offset", "曲面偏移", "sheet", {"source_body_ids": SOURCES, "distance": field("number", 2, "Offset distance", "偏移距離"), "keep_sources": KEEP(True)}),
    "surface_fillet": ("Surface Fillet", "曲面圓角", "sheet", {"source_body_ids": SOURCES, "edge_point": EDGE_POINT([0, 0, 5]), "radius": field("number", 2, "Radius", "半徑", **POSITIVE), "keep_sources": KEEP(False)}),
    "surface_chamfer": ("Surface Chamfer", "曲面倒角", "sheet", {"source_body_ids": SOURCES, "edge_point": EDGE_POINT([0, 0, 5]), "distance": field("number", 2, "Distance", "距離", **POSITIVE), "keep_sources": KEEP(False)}),
    "surface_trim": ("Surface Trim", "曲面修剪", "sheet", {"source_body_ids": SOURCES, "center": field("vector3", [5, 5, 0], "Trim circle center", "修剪圓心"), "radius": field("number", 3, "Trim circle radius", "修剪圓半徑", **POSITIVE), "keep": field("enum", "outside", "Keep region", "保留區域", enum=["outside", "inside"]), "keep_sources": KEEP(False)}),
    "surface_untrim": ("Surface Untrim", "曲面取消修剪", "sheet", {"source_body_ids": SOURCES, "edge_point": EDGE_POINT([8, 5, 0]), "edge_ref": EDGE_REF, "keep_sources": KEEP(False)}),
    "surface_extend": ("Surface Extend", "曲面延伸", "sheet", {"source_body_ids": SOURCES, "edge_point": EDGE_POINT([10, 5, 0]), "distance": field("number", 5, "Distance", "距離", **POSITIVE), "keep_sources": KEEP(False)}),
    "surface_stitch": ("Stitch", "縫合", "sheet", {"source_body_ids": SOURCES, "tolerance": field("number", 0.001, "Tolerance (mm)", "容差（mm）", **POSITIVE), "keep_sources": KEEP(False)}),
    "surface_unstitch": ("Unstitch", "拆縫", "sheet", {"source_body_ids": SOURCES, "mode": field("enum", "edge", "Selection", "選取", enum=["edge", "face"]), "edge_point": EDGE_POINT([10, 5, 0]), "face_ids": field("json", [], "Faces to detach", "要拆出的面", reference="faces"), "keep_sources": KEEP(False)}),
    "surface_merge": ("Surface Merge", "曲面合併", "sheet", {"source_body_ids": SOURCES, "keep_sources": KEEP(False)}),
    "surface_reverse_normal": ("Reverse Normal", "反轉法向", "sheet", {"source_body_ids": SOURCES, "keep_sources": KEEP(False)}),
    "surface_scale": ("Surface Scale", "曲面縮放", "sheet", {"source_body_ids": SOURCES, "factor": field("number", 2, "Factor", "比例", **POSITIVE), "origin": field("vector3", [0, 0, 0], "Origin", "原點"), "keep_sources": KEEP(False)}),
    "surface_split": ("Split Face / Body", "分割面／本體", "sheet", {"source_body_ids": SOURCES, "mode": field("enum", "face", "Mode", "模式", enum=["face", "body"]), "plane_origin": field("vector3", [5, 0, 0], "Plane origin", "平面原點"), "plane_normal": field("vector3", [1, 0, 0], "Plane normal", "平面法向"), "keep_sources": KEEP(False)}),
    "surface_quadratic_patch": ("Parametric Patch z=a·u²+b·u", "參數曲面片 z=a·u²+b·u", "sheet", {"u_range": field("json", [-10, 0], "u range (x, mm)", "u 範圍（x，mm）"), "v_range": field("json", [0, 10], "v range (y, mm)", "v 範圍（y，mm）"), "a": field("number", 0.01, "a (1/mm)", "a（1/mm）"), "b": field("number", 0, "b", "b"), "keep_sources": KEEP(True)}),
    "surface_continuity_patch": ("Patch with Continuity", "連續性修補", "sheet", {"source_body_ids": SOURCES, "boundary_edges": BOUNDARY_EDGES, "edge_point": EDGE_POINT([0, 5, 0]), "face_id": FACE_ID, "continuity": field("enum", "g2", "Continuity", "連續性", enum=["g0", "g1", "g2"]), "length": field("number", 10, "Patch width", "修補寬度", **POSITIVE), "angle_deg": field("number", 5.710593137499643, "G0 deflection angle", "G0 偏折角", minimum=-80, maximum=80), "curvature": field("number", 0.04, "G1 patch curvature (1/mm)", "G1 修補曲率（1/mm）"), "keep_sources": KEEP(True)}),
    "surface_patch_interior": ("Patch with Rails / Points", "內部導軌／點修補", "sheet", {"edges": field("json", [[0, 0, 0], [10, 0, 0], [10, 10, 0], [0, 10, 0]], "Closed boundary polygon", "閉合邊界多邊形"), "rails": field("json", [[[2.5, 0, 0], [2.5, 5, 1], [2.5, 10, 0]], [[7.5, 0, 0], [7.5, 5, 1], [7.5, 10, 0]]], "Interior rails", "內部導軌"), "points": field("json", [[5, 5, 1.2], [5, 2.5, 0.9]], "Interior points", "內部點"), "keep_sources": KEEP(True)}),
}
CREATE = ("surface_quadratic_patch", "surface_patch_interior")

ANALYSES = {
    "surface_continuity": ("Surface Continuity G0/G1/G2", "曲面連續性 G0/G1/G2", {
        "body_id": field("string", "", "Surface A", "曲面 A", reference="body"),
        "other_body_id": field("string", "", "Surface B", "曲面 B", reference="body"),
        "edge_point": EDGE_POINT([0, 5, 0]), "samples": field("integer", 11, "Samples", "取樣數", minimum=2, maximum=101)}),
    "surface_validate": ("Validate Surfaces", "驗證曲面", {
        "body_ids": field("json", [], "Model bodies (blank = active)", "模型本體（留白為作用中）", reference="bodies"),
        "face_id": field("integer", -1, "Gap target face index (-1 = all)", "間隙目標面索引（-1 = 全部）", minimum=-1),
        "gap_tolerance": field("number", 0.1, "Gap search distance (mm)", "間隙搜尋距離（mm）", **POSITIVE)}),
}
LIMITS = {"position_gap_mm": 1e-6, "tangent_angle_rad": 1e-4, "curvature_vector_difference_mm^-1": 1e-5}


def schemas():
    return {op: {"label": {"en": en, "zh-TW": zh}, "result_kind": kind, "surface_modify": True, "params": params}
            for op, (en, zh, kind, params) in OPS.items()}


def analysis_schemas():
    return {op: {"label": {"en": en, "zh-TW": zh}, "read_only": True, "params": params}
            for op, (en, zh, params) in ANALYSES.items()}


# ---------------------------------------------------------------- helpers
def _faces(shape):
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopoDS import TopoDS
    return [TopoDS.Face_s(f) for f in subshapes(shape, TopAbs_FACE)]


def _edges(shape):
    from OCP.TopTools import TopTools_IndexedMapOfShape
    from OCP.TopExp import TopExp
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopoDS import TopoDS
    m = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_EDGE, m)
    return [TopoDS.Edge_s(m.FindKey(i)) for i in range(1, m.Extent() + 1)]


def _edge_faces(shape):
    from OCP.TopExp import TopExp
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
    from OCP.TopoDS import TopoDS
    m = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, m)
    out = []
    for i in range(1, m.Extent() + 1):
        uniq = []
        for f in m.FindFromIndex(i):
            if not any(f.IsSame(u) for u in uniq):
                uniq.append(f)
        out.append((TopoDS.Edge_s(m.FindKey(i)), [TopoDS.Face_s(f) for f in uniq]))
    return out


def _dist(a, b):
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    d = BRepExtrema_DistShapeShape(a, b)
    if not d.IsDone():
        raise ValueError("native distance query failed")
    return d.Value()


def _vertex(p):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.gp import gp_Pnt
    return BRepBuilderAPI_MakeVertex(gp_Pnt(*p)).Vertex()


def _nearest_edge(candidates, point, what="edge", tol=1e-3):
    v = _vertex(vector(point, "edge point"))
    best = min(((_dist(v, e[0] if isinstance(e, tuple) else e), i) for i, e in enumerate(candidates)), default=None)
    if best is None or best[0] > tol:
        raise ValueError(f"no {what} within {tol} mm of the selected point")
    return candidates[best[1]]


def _edge_ends(edge):
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    c = BRepAdaptor_Curve(edge)
    a, b = c.Value(c.FirstParameter()), c.Value(c.LastParameter())
    return (a.X(), a.Y(), a.Z()), (b.X(), b.Y(), b.Z())


def _sub(a, b): return tuple(x - y for x, y in zip(a, b))
def _add(a, b): return tuple(x + y for x, y in zip(a, b))
def _mul(a, s): return tuple(x * s for x in a)
def _dot(a, b): return sum(x * y for x, y in zip(a, b))
def _cross(a, b): return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])
def _norm(a): return math.sqrt(_dot(a, a))


def _unit(a, what="vector"):
    n = _norm(a)
    if n <= 1e-12:
        raise ValueError(f"{what} must be nonzero")
    return _mul(a, 1 / n)


def _props(face, u=None, v=None):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepLProp import BRepLProp_SLProps
    from OCP.TopAbs import TopAbs_REVERSED
    s = BRepAdaptor_Surface(face)
    if u is None:
        u = (s.FirstUParameter() + s.LastUParameter()) / 2
        v = (s.FirstVParameter() + s.LastVParameter()) / 2
    pr = BRepLProp_SLProps(s, u, v, 2, 1e-9)
    if not pr.IsNormalDefined():
        raise ValueError("surface normal is undefined (degenerate surface)")
    n = pr.Normal()
    n = (n.X(), n.Y(), n.Z())
    if face.Orientation() == TopAbs_REVERSED:
        n = _mul(n, -1)
    return s, pr, n


def face_normal(face):
    return _props(face)[2]


def _plane(face):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Plane
    s = BRepAdaptor_Surface(face)
    if s.GetType() != GeomAbs_Plane:
        return None
    pl = s.Plane()
    o, n = pl.Location(), pl.Axis().Direction()
    return (o.X(), o.Y(), o.Z()), face_normal(face)


def _area(shape):
    return open_properties(shape)["area_mm2"]


def _single_sheet(shape, what):
    from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL, TopAbs_COMPOUND
    from OCP.TopoDS import TopoDS
    shells = subshapes(shape, TopAbs_SHELL)
    faces = subshapes(shape, TopAbs_FACE)
    if shape.ShapeType() in (TopAbs_FACE, TopAbs_SHELL):
        return shape
    if len(faces) == 1:
        return TopoDS.Face_s(faces[0])
    if len(shells) == 1 and len(subshapes(shells[0], TopAbs_FACE)) == len(faces):
        return TopoDS.Shell_s(shells[0])
    if faces:
        sewn, _ = _sew([shape], 1e-6)
        sh = subshapes(sewn, TopAbs_SHELL)
        if sewn.ShapeType() in (TopAbs_FACE, TopAbs_SHELL):
            return sewn
        if len(sh) == 1 and len(subshapes(sh[0], TopAbs_FACE)) == len(faces):
            return TopoDS.Shell_s(sh[0])
    raise ValueError(f"{what} did not produce one connected sheet")


def _sew(shapes, tol):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Sewing
    sew = BRepBuilderAPI_Sewing(tol)
    for s in shapes:
        sew.Add(s)
    sew.Perform()
    return sew.SewedShape(), sew.NbContigousEdges()


def _unify(shape):
    from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
    u = ShapeUpgrade_UnifySameDomain(shape, True, True, False)
    u.Build()
    return u.Shape()


def _transform(shape, trsf):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    return BRepBuilderAPI_Transform(shape, trsf, True).Shape()


def _min_radius(shape):
    radii = []
    for face in _faces(shape):
        s = _props(face)[0]
        for i in range(5):
            for j in range(5):
                u = s.FirstUParameter() + (s.LastUParameter() - s.FirstUParameter()) * i / 4
                v = s.FirstVParameter() + (s.LastVParameter() - s.FirstVParameter()) * j / 4
                from OCP.BRepLProp import BRepLProp_SLProps
                pr = BRepLProp_SLProps(s, u, v, 2, 1e-9)
                if pr.IsCurvatureDefined():
                    k = max(abs(pr.MaxCurvature()), abs(pr.MinCurvature()))
                    if k > 1e-12:
                        radii.append(1 / k)
    return min(radii) if radii else math.inf


def _offset(shape, d, what):
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffsetShape
    if abs(d) <= 1e-9:
        raise ValueError(f"{what} distance must be nonzero")
    if abs(d) >= _min_radius(shape) - 1e-9:
        raise ValueError(f"{what} {d} mm would self-intersect: minimum surface radius is {_min_radius(shape):.6g} mm")
    plane = [_plane(f) for f in _faces(shape)]
    if plane and all(plane) and len({tuple(round(c, 9) for c in p[1]) for p in plane}) == 1:
        from OCP.gp import gp_Trsf, gp_Vec
        t = gp_Trsf()
        t.SetTranslation(gp_Vec(*_mul(plane[0][1], d)))
        return _transform(shape, t)
    mk = BRepOffsetAPI_MakeOffsetShape()
    mk.PerformBySimple(shape, d)
    if not mk.IsDone():
        raise ValueError(f"{what} failed in OCCT")
    return mk.Shape()


def _thicken(shape, t):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.BRepOffset import BRepOffset_MakeOffset, BRepOffset_Skin
    from OCP.GeomAbs import GeomAbs_Intersection
    from OCP.gp import gp_Vec
    if abs(t) <= 1e-9:
        raise ValueError("thicken thickness must be nonzero")
    faces = _faces(shape)
    planes = [_plane(f) for f in faces]
    if len(faces) == 1 and planes[0]:
        return BRepPrimAPI_MakePrism(faces[0], gp_Vec(*_mul(planes[0][1], t))).Shape()
    if abs(t) >= _min_radius(shape) - 1e-9:
        raise ValueError(f"thicken {t} mm would self-intersect")
    mo = BRepOffset_MakeOffset()
    mo.Initialize(shape, t, 1e-6, BRepOffset_Skin, False, False, GeomAbs_Intersection, True)
    mo.MakeOffsetShape()
    if not mo.IsDone():
        raise ValueError("thicken failed in OCCT")
    return mo.Shape()


def _blend(op, shell, p):
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer, BRepFilletAPI_MakeFillet
    size = p["radius"] if op == "surface_fillet" else p["distance"]
    shared = [(e, fs) for e, fs in _edge_faces(shell) if len(fs) == 2]
    if not shared:
        raise ValueError("fillet/chamfer needs two surfaces sharing an edge (stitch them first)")
    edge, (f1, f2) = _nearest_edge(shared, p["edge_point"], "shared surface edge")
    a, b = _edge_ends(edge)
    axis = _unit(_sub(b, a), "shared edge")
    dirs, extents = [], []
    for face in (f1, f2):
        verts = [_edge_ends(e)[k] for e in _edges(face) for k in (0, 1)]
        perp = [_sub(_sub(q, a), _mul(axis, _dot(_sub(q, a), axis))) for q in verts]
        far = max(perp, key=_norm)
        extents.append(_norm(far))
        dirs.append(_unit(far, "face extent"))
    phi = math.acos(max(-1.0, min(1.0, _dot(*dirs))))
    if phi <= 1e-6 or phi >= math.pi - 1e-6:
        raise ValueError("fillet/chamfer surfaces are tangent or folded at the shared edge")
    setback = size / math.tan(phi / 2) if op == "surface_fillet" else size
    if setback >= min(extents) - 1e-9:
        raise ValueError(f"{op.split('_')[1]} size {size} mm needs {setback:.6g} mm setback but adjacent surface width is {min(extents):.6g} mm")
    mk = BRepFilletAPI_MakeFillet(shell) if op == "surface_fillet" else BRepFilletAPI_MakeChamfer(shell)
    mk.Add(size, edge)
    mk.Build()
    if not mk.IsDone():
        raise ValueError(f"OCCT {op} failed")
    return _single_sheet(mk.Shape(), op)


def _trim(face_shape, p):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    faces = _faces(face_shape)
    n = face_normal(faces[0])
    c = vector(p["center"], "trim center")
    big = 1e4
    tool = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*_sub(c, _mul(n, big / 2))), gp_Dir(*n)), p["radius"], big).Shape()
    before = _area(face_shape)
    op = BRepAlgoAPI_Cut(face_shape, tool) if p["keep"] == "outside" else BRepAlgoAPI_Common(face_shape, tool)
    if not op.IsDone():
        raise ValueError("OCCT trim failed")
    res = op.Shape()
    after = _area(res) if _faces(res) else 0.0
    if after <= 1e-9 or abs(after - before) <= 1e-9:
        raise ValueError("trim tool does not cut the surface; nothing to trim")
    return _single_sheet(res, "trim")


def _untrim(shape, point, edge=None):
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.BRepTools import BRepTools
    from OCP.ShapeFix import ShapeFix_Face
    from OCP.TopAbs import TopAbs_WIRE
    v = _vertex(vector(point, "edge point")) if edge is None else None
    for face in _faces(shape):
        outer = BRepTools.OuterWire_s(face)
        for wire in subshapes(face, TopAbs_WIRE):
            if wire.IsSame(outer):
                continue
            if (any(edge.IsSame(candidate) for candidate in _edges(wire)) if edge is not None
                    else _dist(v, wire) <= 1e-3):
                mk = BRepBuilderAPI_MakeFace(BRep_Tool.Surface_s(face), outer, True)
                fix = ShapeFix_Face(mk.Face())
                fix.Perform()
                new = fix.Face()
                if face.Orientation() != new.Orientation():
                    new = new.Reversed()
                others = [f for f in _faces(shape) if not f.IsSame(face)]
                return _single_sheet(_sew([new, *others], 1e-6)[0], "untrim") if others else new
    raise ValueError(f"selected {'edge' if edge is not None else 'point'} is not on an inner trim loop of the surface")


def _extend(shape, p):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Vec
    free = [(e, fs) for e, fs in _edge_faces(shape) if len(fs) == 1]
    edge, (face,) = _nearest_edge(free, p["edge_point"], "free surface edge")
    pl = _plane(face)
    if pl is None:
        raise ValueError("extend currently supports planar surface edges only")
    a, b = _edge_ends(edge)
    d = _unit(_cross(_sub(b, a), pl[1]), "edge direction")
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    g = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, g)
    c = g.CentreOfMass()
    if _dot(d, _sub(((a[0]+b[0])/2, (a[1]+b[1])/2, (a[2]+b[2])/2), (c.X(), c.Y(), c.Z()))) < 0:
        d = _mul(d, -1)
    strip = BRepPrimAPI_MakePrism(edge, gp_Vec(*_mul(d, p["distance"]))).Shape()
    fused = BRepAlgoAPI_Fuse(shape, strip)
    if not fused.IsDone():
        raise ValueError("OCCT extend failed")
    out = _unify(fused.Shape())
    if not _faces(out) or face_normal(_faces(out)[0]) != face_normal(face):
        out = _single_sheet(out, "extend")
        if _dot(face_normal(_faces(out)[0]), pl[1]) < 0:
            out = out.Reversed()
    return _single_sheet(out, "extend")


def _groups(shape, cut_edges):
    faces = _faces(shape)
    idx = lambda f: next(i for i, g in enumerate(faces) if g.IsSame(f))
    parent = list(range(len(faces)))
    def root(i):
        while parent[i] != i:
            i = parent[i]
        return i
    for e, fs in _edge_faces(shape):
        if len(fs) == 2 and not any(e.IsSame(c) for c in cut_edges):
            parent[root(idx(fs[0]))] = root(idx(fs[1]))
    out = {}
    for i, f in enumerate(faces):
        out.setdefault(root(i), []).append(f)
    return list(out.values())


def _unstitch(shape, p, meshes_face_ids=None):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    faces = _faces(shape)
    if p["mode"] == "edge":
        shared = [(e, fs) for e, fs in _edge_faces(shape) if len(fs) == 2]
        edge, _ = _nearest_edge(shared, p["edge_point"], "stitched seam")
        cut = [edge]
    else:
        ids = p["face_ids"]
        if not isinstance(ids, list) or not ids or any(type(i) is not int or not 0 <= i < len(faces) for i in ids):
            raise ValueError("unstitch face selection references a missing face")
        cut = [e for i in ids for e in _edges(faces[i])]
    groups = _groups(shape, cut)
    if len(groups) < 2:
        raise ValueError("unstitch selection does not separate any faces")
    out = []
    for g in groups:
        copies = [BRepBuilderAPI_Copy(f).Shape() for f in g]
        out.append(copies[0] if len(copies) == 1 else _single_sheet(_sew(copies, 1e-6)[0], "unstitch"))
    return out


def _split(shape, kind, p):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Splitter
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopTools import TopTools_ListOfShape
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt
    n = _unit(vector(p["plane_normal"], "plane normal"), "plane normal")
    tool = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(*vector(p["plane_origin"], "plane origin")), gp_Dir(*n)), -1e4, 1e4, -1e4, 1e4).Face()
    sp = BRepAlgoAPI_Splitter()
    args, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    args.Append(shape)
    tools.Append(tool)
    sp.SetArguments(args)
    sp.SetTools(tools)
    sp.Build()
    if not sp.IsDone():
        raise ValueError("OCCT split failed")
    res = sp.Shape()
    if kind == "solid":
        solids = subshapes(res, TopAbs_SOLID)
        if len(solids) < 2:
            raise ValueError("split plane does not intersect the body")
        if p["mode"] == "body":
            return [("solid", s) for s in solids]
        raise ValueError("face mode on a solid is Split Face on the solid workflow; use mode=body")
    if len(_faces(res)) <= len(_faces(shape)):
        raise ValueError("split plane does not intersect the surface")
    if p["mode"] == "face":
        return [("sheet", _single_sheet(_sew([res], 1e-6)[0], "split face"))]
    return [("sheet", s) for g in _groups(_sew([res], 1e-6)[0], _edges(res)) for s in g]


def _bezier_rows(rows):
    from OCP.Geom import Geom_BezierSurface
    from OCP.TColgp import TColgp_Array2OfPnt
    from OCP.gp import gp_Pnt
    arr = TColgp_Array2OfPnt(1, len(rows), 1, len(rows[0]))
    for i, row in enumerate(rows):
        for j, q in enumerate(row):
            arr.SetValue(i + 1, j + 1, gp_Pnt(*q))
    return Geom_BezierSurface(arr)


def _face_from_surface(surface):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    mk = BRepBuilderAPI_MakeFace(surface, 1e-7)
    if not mk.IsDone():
        raise ValueError("could not build native face")
    return mk.Face()


def quadratic_patch(p):
    u = p["u_range"]; v = p["v_range"]
    if not (isinstance(u, list) and isinstance(v, list) and len(u) == 2 and len(v) == 2):
        raise ValueError("u_range and v_range need two values")
    u0, u1 = (number(x, "u") for x in u)
    v0, v1 = (number(x, "v") for x in v)
    if u1 - u0 <= 1e-9 or v1 - v0 <= 1e-9:
        raise ValueError("parametric patch needs positive u and v ranges")
    a, b = number(p["a"], "a"), number(p["b"], "b")
    z = lambda x: a * x * x + b * x
    um = (u0 + u1) / 2
    zm = z(u0) + (2 * a * u0 + b) * (um - u0)   # quadratic Bezier middle pole
    rows = [[(x, y, zz) for y in (v0, v1)] for x, zz in ((u0, z(u0)), (um, zm), (u1, z(u1)))]
    return _face_from_surface(_bezier_rows(rows))


def _cross_frame(face, point, edge_tangent):
    """Point, outward cross-boundary unit tangent, surface normal and normal curvature on a face boundary."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
    from OCP.BRep import BRep_Tool
    from OCP.gp import gp_Pnt
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    proj = GeomAPI_ProjectPointOnSurf(gp_Pnt(*point), BRep_Tool.Surface_s(face))
    if proj.NbPoints() == 0:
        raise ValueError("seam point does not project to surface")
    uu, vv = proj.LowerDistanceParameters()
    s, pr, n = _props(face, uu, vv)
    q = pr.Value()
    t = _unit(_cross(edge_tangent, n), "cross-boundary direction")
    g = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, g)
    c = g.CentreOfMass()
    if _dot(t, _sub((c.X(), c.Y(), c.Z()), point)) > 0:
        t = _mul(t, -1)   # outward from this face
    su, sv = pr.D1U(), pr.D1V()
    su, sv = (su.X(), su.Y(), su.Z()), (sv.X(), sv.Y(), sv.Z())
    E, F, G = _dot(su, su), _dot(su, sv), _dot(sv, sv)
    det = E * G - F * F
    tu, tv = _dot(t, su), _dot(t, sv)
    al, be = (G * tu - F * tv) / det, (E * tv - F * tu) / det
    suu, svv, suv = pr.D2U(), pr.D2V(), pr.DUV()
    second = [_dot((w.X(), w.Y(), w.Z()), n) for w in (suu, suv, svv)]
    kn = (al * al * second[0] + 2 * al * be * second[1] + be * be * second[2]) / (al * al * E + 2 * al * be * F + be * be * G)
    return (q.X(), q.Y(), q.Z()), t, n, kn


def _seam(face, point):
    free = [(e, fs) for e, fs in _edge_faces(face) if len(fs) == 1]
    edge, _ = _nearest_edge(free, point, "boundary edge on the seam")
    return edge


def continuity_patch(shape, p):
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    faces = _faces(shape)
    face_id = p.get("face_id")
    if face_id is not None and not 0 <= face_id < len(faces):
        raise ValueError(f"continuity patch source face F{face_id + 1} is unavailable")
    if face_id is None and len(faces) != 1:
        raise ValueError("continuity patch needs one source surface face")
    face = faces[0 if face_id is None else face_id]
    edge = _seam(face, p["edge_point"])
    c = BRepAdaptor_Curve(edge)
    L, theta = p["length"], math.radians(p["angle_deg"])
    rows = []
    for k in range(11):
        w = c.FirstParameter() + (c.LastParameter() - c.FirstParameter()) * k / 10
        q, d1 = c.Value(w), c.DN(w, 1)
        q = (q.X(), q.Y(), q.Z())
        q, t, n, kn = _cross_frame(face, q, _unit((d1.X(), d1.Y(), d1.Z()), "edge tangent"))
        if p["continuity"] == "g0":
            if abs(theta) <= 1e-9:
                raise ValueError("G0-only patch needs a nonzero deflection angle")
            d = _add(_mul(t, math.cos(theta)), _mul(n, math.sin(theta)))
            row = [q, _add(q, _mul(d, L / 2)), _add(q, _mul(d, L))]
        else:
            k = kn if p["continuity"] == "g2" else number(p["curvature"], "curvature")
            if p["continuity"] == "g1" and abs(k - kn) <= 1e-9:
                raise ValueError("G1-only patch curvature equals source curvature; choose G2")
            row = [q, _add(q, _mul(t, L / 2)), _add(_add(q, _mul(t, L)), _mul(n, 0.5 * L * L * k))]
        rows.append(row)
    lin = all(_norm(_cross(_sub(r[0], rows[0][0]), _sub(rows[-1][0], rows[0][0]))) < 1e-9 for r in rows)
    if not lin:
        raise ValueError("continuity patch requires a straight seam edge")
    surf = _bezier_rows([[rows[0][j], rows[-1][j]] for j in range(3)])
    return _face_from_surface(surf)


def boundary_patch_sources(refs):
    if not isinstance(refs, list) or not 2 <= len(refs) <= 64:
        raise ValueError("patch needs 2 to 64 boundary edges")
    seen = set()
    for ref in refs:
        if (not isinstance(ref, dict) or set(ref) != {"body_id", "edge_ref", "continuity"}
                or not isinstance(ref["body_id"], str) or not ref["body_id"]
                or not isinstance(ref["edge_ref"], str) or not ref["edge_ref"]
                or ref["continuity"] not in ("g0", "g1")):
            raise ValueError("patch boundary edges need a body, native edge reference and G0 or G1 continuity")
        key = ref["body_id"], ref["edge_ref"]
        if key in seen:
            raise ValueError("patch boundary contains a duplicate edge")
        seen.add(key)
    bodies = list(dict.fromkeys(ref["body_id"] for ref in refs))
    if len(bodies) < 2:
        raise ValueError("patch boundary needs edges from at least two surface bodies")
    return bodies


def _normal_angle(a, b):
    # G1 compares tangent planes; opposite face orientations have the same plane.
    return math.atan2(_norm(_cross(a, b)), abs(_dot(a, b)))


def boundary_patch(shapes, refs, edge_reference):
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Curve2d
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeFilling
    from OCP.GeomAbs import GeomAbs_C0, GeomAbs_G1
    from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FORWARD, TopAbs_REVERSED
    from OCP.TopoDS import TopoDS

    gap, angle = (LIMITS[key] for key in ("position_gap_mm", "tangent_angle_rad"))
    gap_error = f"patch boundary position gap exceeds {gap:g} mm"
    angle_error = f"patch boundary tangent angle exceeds {angle:g} rad"
    edges_by_body = {}
    for ident, shape in shapes.items():
        indexed = edges_by_body[ident] = {}
        for edge, faces in _edge_faces(shape):
            if not BRep_Tool.Degenerated_s(edge):
                indexed.setdefault(edge_reference(edge), []).append((edge, faces))
    entries = []
    for ref in refs:
        matches = edges_by_body[ref["body_id"]].get(ref["edge_ref"], [])
        if len(matches) != 1:
            raise ValueError("patch boundary edge is missing, ambiguous, or stale")
        edge, faces = matches[0]
        if len(faces) != 1 or BRep_Tool.IsClosed_s(edge, faces[0]):
            raise ValueError("patch boundary edge must be a free surface edge")
        curve = BRepAdaptor_Curve(edge)
        entries.append((edge, faces[0], ref["continuity"] == "g1", curve,
                        (curve.FirstParameter(), curve.LastParameter())))

    def support_normal(entry, w):
        uv = BRepAdaptor_Curve2d(entry[0], entry[1]).Value(w)
        return _props(entry[1], uv.X(), uv.Y())[2]

    def endpoint(entry, end):
        return entry[3].Value(entry[4][end])

    ordered = [(entries.pop(0), 0)]
    while entries:
        edge, start = ordered[-1]
        end = endpoint(edge, 1 - start)
        matches = [(i, j) for i, candidate in enumerate(entries) for j in (0, 1)
                   if end.Distance(endpoint(candidate, j)) <= gap]
        if not matches:
            raise ValueError(gap_error)
        if len(matches) != 1:
            raise ValueError("patch boundary must be a single unbranched loop")
        i, j = matches[0]
        ordered.append((entries.pop(i), j))
    for (left, start), (right, next_start) in zip(ordered, ordered[1:] + ordered[:1]):
        end = 1 - start
        if endpoint(left, end).Distance(endpoint(right, next_start)) > gap:
            raise ValueError(gap_error)
        if left[2] and right[2] and _normal_angle(
                support_normal(left, left[4][end]), support_normal(right, right[4][next_start])) > angle:
            raise ValueError(angle_error)

    fill = BRepOffsetAPI_MakeFilling(3, 15, 2, False, 1e-5, gap, angle)
    for (edge, face, g1, _, _), start in ordered:
        directed = TopoDS.Edge_s(edge.Oriented(TopAbs_FORWARD if start == 0 else TopAbs_REVERSED))
        fill.Add(directed, face, GeomAbs_G1 if g1 else GeomAbs_C0)
    fill.Build()
    if not fill.IsDone():
        raise ValueError("OCCT boundary patch filling failed")
    if fill.G0Error() > gap:
        raise ValueError(gap_error)
    patch = _single_sheet(fill.Shape(), "boundary patch")
    face, = _faces(patch)
    if len(_edges(face)) != len(ordered):
        raise ValueError("OCCT patch did not retain the selected boundary loop")
    surface = BRep_Tool.Surface_s(face)
    for entry, _ in ordered:
        edge, _, g1, curve, (low, high) = entry
        generated = [e for e in fill.Generated(edge) if e.ShapeType() == TopAbs_EDGE]
        if len(generated) != 1:
            raise ValueError("OCCT patch did not retain the selected boundary edge")
        for i in range(15):
            w = low + (high - low) * i / 14
            point = curve.Value(w)
            proj = GeomAPI_ProjectPointOnSurf(point, surface)
            if (not proj.NbPoints() or proj.LowerDistance() > gap
                    or _dist(_vertex(point.Coord()), generated[0]) > gap):
                raise ValueError(gap_error)
            if g1:
                u, v = proj.LowerDistanceParameters()
                if _normal_angle(support_normal(entry, w), _props(face, u, v)[2]) > angle:
                    raise ValueError(angle_error)
    return patch


def interior_patch(p):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakePolygon
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeFilling
    from OCP.GeomAPI import GeomAPI_PointsToBSpline
    from OCP.GeomAbs import GeomAbs_C0
    from OCP.TColgp import TColgp_Array1OfPnt
    from OCP.gp import gp_Pnt
    pts = p["edges"]
    if not isinstance(pts, list) or len(pts) < 3:
        raise ValueError("patch boundary needs at least three points")
    poly = [vector(q, "boundary point") for q in pts]
    c = _mul(tuple(map(sum, zip(*poly))), 1 / len(poly))
    n = _unit(_cross(_sub(poly[1], poly[0]), _sub(poly[2], poly[0])), "boundary plane")
    ex = _unit(_sub(poly[0], c), "boundary")
    ey = _cross(n, ex)
    uv = [(_dot(_sub(q, c), ex), _dot(_sub(q, c), ey)) for q in poly]
    def inside(q):
        x, y = _dot(_sub(q, c), ex), _dot(_sub(q, c), ey)
        hit = False
        for (x1, y1), (x2, y2) in zip(uv, uv[1:] + uv[:1]):
            if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
                hit = not hit
        return hit
    fill = BRepOffsetAPI_MakeFilling(3, 15, 2)
    mp = BRepBuilderAPI_MakePolygon()
    for q in poly:
        mp.Add(gp_Pnt(*q))
    mp.Close()
    for e in _edges(mp.Wire()):
        fill.Add(e, GeomAbs_C0)
    rails = p["rails"] if isinstance(p["rails"], list) else None
    points = p["points"] if isinstance(p["points"], list) else None
    if rails is None or points is None:
        raise ValueError("rails and points must be lists")
    rail_edges = []
    for rail in rails:
        rp = [vector(q, "rail point") for q in rail] if isinstance(rail, list) else []
        if len(rp) < 2:
            raise ValueError("each rail needs at least two points")
        for q in rp:
            if not inside(q) and min(math.dist(q, b) for b in poly) > 1e-9 and _dist(_vertex(q), mp.Wire()) > 1e-6:
                raise ValueError(f"rail point {list(q)} lies outside the patch boundary")
        arr = TColgp_Array1OfPnt(1, len(rp))
        for i, q in enumerate(rp):
            arr.SetValue(i + 1, gp_Pnt(*q))
        e = BRepBuilderAPI_MakeEdge(GeomAPI_PointsToBSpline(arr).Curve()).Edge()
        rail_edges.append(e)
        fill.Add(e, GeomAbs_C0, False)
    for q in points:
        q = vector(q, "interior point")
        if not inside(q):
            raise ValueError(f"interior point {list(q)} lies outside the patch boundary")
        fill.Add(gp_Pnt(*q))
    fill.Build()
    if not fill.IsDone():
        raise ValueError("OCCT patch filling failed")
    face = _single_sheet(fill.Shape(), "patch")
    dev = max([_dist(_vertex(vector(q, "p")), face) for q in points] + [0.0])
    if dev > 1e-3:
        raise ValueError(f"patch misses interior constraint by {dev:.3g} mm")
    return face


# ---------------------------------------------------------------- dispatcher
def source_ids(p, active=None):
    ids = p.get("source_body_ids") or ([active] if active else [])
    if not isinstance(ids, list) or not ids or any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("surface operation needs distinct source body ids")
    return ids


def build(op, p, shapes, kinds, *, untrim_edge=None, edge_reference=None):
    """Return a list of (kind, shape). ``shapes``/``kinds`` are keyed by the resolved source body ids."""
    if op == "surface_quadratic_patch":
        return [("sheet", quadratic_patch(p))]
    if op == "surface_patch_interior":
        return [("sheet", interior_patch(p))]
    ids = list(shapes)
    allow_solid = op in ("surface_unstitch", "surface_split")
    for i in ids:
        if kinds[i] == "curve" or (kinds[i] == "solid" and not allow_solid):
            error = ValueError(f"{op} requires surface bodies; {i} is a {kinds[i]}")
            error.code = "native_feature_rejected"
            error.params = {"operation": op, "reason_code": "surface_body_required", "entity_id": i, "body_kind": kinds[i]}
            raise error
    if op == "surface_continuity_patch" and p["boundary_edges"] != []:
        return [("sheet", boundary_patch(shapes, p["boundary_edges"], edge_reference))]
    multi = op in ("surface_stitch", "surface_merge", "surface_fillet", "surface_chamfer")
    if not multi and len(ids) != 1:
        raise ValueError(f"{op} takes exactly one source body")
    if op == "surface_stitch" and len(ids) < 2:
        raise ValueError("stitch needs at least two surface bodies")
    src = shapes[ids[0]]
    if op == "surface_thicken":
        return [("solid", _thicken(src, p["thickness"]))]
    if op in ("surface_press_pull", "surface_offset"):
        return [("sheet", _offset(src, p["distance"], op.replace("surface_", "surface ")))]
    if op in ("surface_fillet", "surface_chamfer"):
        shell = _sew([shapes[i] for i in ids], 1e-6)[0] if len(ids) > 1 else src
        return [("sheet", _blend(op, shell, p))]
    if op == "surface_trim":
        return [("sheet", _trim(src, p))]
    if op == "surface_untrim":
        return [("sheet", _untrim(src, p["edge_point"], untrim_edge))]
    if op == "surface_extend":
        return [("sheet", _extend(src, p))]
    if op == "surface_stitch":
        tol = p["tolerance"]
        before = sum(open_properties(shapes[i])["free_edge_count"] for i in ids)
        sewn, joined = _sew([shapes[i] for i in ids], tol)
        if joined == 0:
            raise ValueError(f"stitch tolerance {tol} mm joined no edges; {len(ids)} surface bodies stay separate with {before} free edges")
        return [("sheet", _single_sheet(sewn, "stitch"))]
    if op == "surface_merge":
        sewn, _ = _sew([shapes[i] for i in ids], 1e-6)
        faces = _faces(sewn)
        planes = [_plane(f) for f in faces]
        if len(faces) < 2 or not all(planes):
            raise ValueError("merge needs at least two planar faces")
        o, n = planes[0]
        if any(abs(abs(_dot(q[1], n)) - 1) > 1e-9 or abs(_dot(_sub(q[0], o), n)) > 1e-7 for q in planes):
            raise ValueError("merge faces are not coplanar")
        merged = _unify(sewn)
        if len(_faces(merged)) != 1:
            raise ValueError("merge faces are not adjacent; no shared edge to remove")
        return [("sheet", _single_sheet(merged, "merge"))]
    if op == "surface_reverse_normal":
        for f in _faces(src):
            face_normal(f)
        return [("sheet", src.Reversed())]
    if op == "surface_scale":
        from OCP.gp import gp_Pnt, gp_Trsf
        t = gp_Trsf()
        t.SetScale(gp_Pnt(*vector(p["origin"], "origin")), p["factor"])
        return [("sheet", _transform(src, t))]
    if op == "surface_unstitch":
        return [("sheet", s) for s in _unstitch(src, p)]
    if op == "surface_split":
        return _split(src, kinds[ids[0]], p)
    if op == "surface_continuity_patch":
        return [("sheet", continuity_patch(src, p))]
    raise ValueError(f"unknown surface operation {op}")


# ---------------------------------------------------------------- analyses
def analysis(op, p, shapes, kinds):
    if op == "surface_continuity":
        a, b = (shapes[k] for k in ("a", "b"))
        fa, fb = _faces(a), _faces(b)
        ea = _seam(a, p["edge_point"])
        from OCP.BRepAdaptor import BRepAdaptor_Curve
        c = BRepAdaptor_Curve(ea)
        n = p["samples"]
        gaps, angles, dk, rows = [], [], [], []
        for k in range(n):
            w = c.FirstParameter() + (c.LastParameter() - c.FirstParameter()) * k / (n - 1)
            q, d1 = c.Value(w), c.DN(w, 1)
            q = (q.X(), q.Y(), q.Z())
            tan = _unit((d1.X(), d1.Y(), d1.Z()), "seam tangent")
            face_a = min(fa, key=lambda f: _dist(_vertex(q), f))
            face_b = min(fb, key=lambda f: _dist(_vertex(q), f))
            if _dist(_vertex(q), face_b) > 1e-3:
                raise ValueError("surface B does not meet the selected seam of surface A")
            pa, ta, na, ka = _cross_frame(face_a, q, tan)
            pb, tb, nb, kb = _cross_frame(face_b, q, tan)
            gap = _dist(_vertex(q), face_b)
            ang = math.acos(max(-1.0, min(1.0, -_dot(ta, tb))))
            Ka, Kb = _mul(na, ka), _mul(nb, kb)
            gaps.append(gap); angles.append(ang); dk.append(_norm(_sub(Ka, Kb)))
            rows.append({"point": list(q), "position_gap_mm": gap, "tangent_angle_rad": ang,
                         "curvature_vector_a": list(Ka), "curvature_vector_b": list(Kb)})
        g = {"position_gap_mm": max(gaps), "tangent_angle_rad": max(angles), "curvature_vector_difference_mm^-1": max(dk)}
        ok = {name: g[name] <= LIMITS[name] for name in g}
        achieved = "g2" if all(ok.values()) else "g1" if ok["position_gap_mm"] and ok["tangent_angle_rad"] else "g0" if ok["position_gap_mm"] else "none"
        failing = [name for name, good in ok.items() if not good]
        return {"ok": True, "op": op, "analysis": op, "read_only": True, "max": g, "limits": LIMITS, "pass": ok,
                "achieved": achieved, "failing": failing, "seam_samples": rows}
    if op == "surface_validate":
        from OCP.TopoDS import TopoDS_Compound
        from OCP.BRep import BRep_Builder
        from OCP.TopAbs import TopAbs_SOLID
        comp, bld = TopoDS_Compound(), BRep_Builder()
        bld.MakeCompound(comp)
        for s in shapes.values():
            bld.Add(comp, s)
        faces = _faces(comp)
        target = p["face_id"]
        if target >= len(faces):
            raise ValueError("validation target face is unavailable")
        free = [(edge, fs[0]) for edge, fs in _edge_faces(comp) if len(fs) == 1]

        def edge_label(edge, face):
            face_number = next(i for i, candidate in enumerate(faces, 1) if candidate.IsSame(face))
            edge_number = next(i for i, candidate in enumerate(_edges(face), 1) if candidate.IsSame(edge))
            return f"F{face_number}.E{edge_number}"

        gaps = []
        for i, (e, e_face) in enumerate(free):
            for f, f_face in free[i + 1:]:
                if target >= 0 and not (faces[target].IsSame(e_face) or faces[target].IsSame(f_face)):
                    continue
                d = _dist(e, f)
                ea, eb = _edge_ends(e), _edge_ends(f)
                la, lb = math.dist(*ea), math.dist(*eb)
                mid = lambda ends: _mul(_add(*ends), 0.5)
                if 1e-7 < d <= p["gap_tolerance"] and math.dist(mid(ea), mid(eb)) <= p["gap_tolerance"] and abs(la - lb) <= p["gap_tolerance"] and abs(_dot(_unit(_sub(*ea)), _unit(_sub(*eb)))) > 1 - 1e-6:
                    gaps.append({"distance_mm": d, "edge_a": [list(x) for x in ea], "edge_b": [list(x) for x in eb],
                                 "edge_a_ref": edge_label(e, e_face), "edge_b_ref": edge_label(f, f_face)})
        props = open_properties(comp)
        report = []
        for f in faces:
            try:
                nrm = list(face_normal(f))
            except ValueError:
                nrm = None
            from OCP.BRepTools import BRepTools
            from OCP.TopAbs import TopAbs_WIRE
            report.append({"area_mm2": _area(f), "normal": nrm, "loops": len(subshapes(f, TopAbs_WIRE))})
        return {"ok": True, "op": op, "analysis": op, "read_only": True, "auto_repair": False, "body_count": len(shapes),
                "face_count": len(faces), "free_edge_count": len(free), "free_boundary_length_mm": props["free_boundary_length_mm"],
                "closed_solid": not free and len(faces) > 0,
                "gap_count": len(gaps), "gaps": gaps, "faces": report, "area_mm2": props["area_mm2"]}
    raise ValueError("unknown surface analysis")
