"""Native OCCT features and their public, JSON-compatible parameter schemas."""

from __future__ import annotations

import copy
import math


def field(kind, default, en, zh, **extra):
    return {"type": kind, "default": default, "label": {"en": en, "zh-TW": zh}, **extra}


ORIGIN = field("vector3", [0, 0, 0], "Origin (mm)", "原點（毫米）")
POSITIVE = {"exclusiveMinimum": 0}
SCHEMAS = {
    "box": {"label": {"en": "Box", "zh-TW": "方體"}, "params": {
        "origin": ORIGIN,
        "length": field("number", 10, "Length (mm)", "長度（毫米）", **POSITIVE),
        "width": field("number", 10, "Width (mm)", "寬度（毫米）", **POSITIVE),
        "height": field("number", 10, "Height (mm)", "高度（毫米）", **POSITIVE),
        "new_body": field("boolean", False, "Keep existing bodies", "保留既有本體"),
    }},
    "cylinder": {"label": {"en": "Cylinder", "zh-TW": "圓柱"}, "params": {
        "origin": ORIGIN,
        "radius": field("number", 5, "Radius (mm)", "半徑（毫米）", **POSITIVE),
        "height": field("number", 10, "Height (mm)", "高度（毫米）", **POSITIVE),
        "new_body": field("boolean", False, "Keep existing bodies", "保留既有本體"),
    }},
    "sphere": {"label": {"en": "Sphere", "zh-TW": "球體"}, "params": {
        "origin": ORIGIN,
        "radius": field("number", 5, "Radius (mm)", "半徑（毫米）", **POSITIVE),
        "new_body": field("boolean", False, "Keep existing bodies", "保留既有本體"),
    }},
    "torus": {"label": {"en": "Torus", "zh-TW": "圓環體"}, "params": {
        "origin": ORIGIN,
        "axis": field("vector3", [0, 0, 1], "Axis", "軸向"),
        "major_radius": field("number", 10, "Major radius (mm)", "主半徑（毫米）", **POSITIVE),
        "minor_radius": field("number", 2, "Minor radius (mm)", "次半徑（毫米）", **POSITIVE),
        "new_body": field("boolean", False, "Keep existing bodies", "保留既有本體"),
    }},
    "revolve": {"label": {"en": "Revolve", "zh-TW": "旋轉"}, "params": {
        "inner": field("number", 10, "Inner radius (mm)", "內半徑（毫米）", minimum=0),
        "outer": field("number", 20, "Outer radius (mm)", "外半徑（毫米）", **POSITIVE),
        "height": field("number", 10, "Height (mm)", "高度（毫米）", **POSITIVE),
        "angle_deg": field("number", 360, "Angle (degrees)", "角度（度）", **POSITIVE, maximum=360),
        "new_body": field("boolean", False, "Keep existing bodies", "保留既有本體"),
    }},
    "native_extrude": {"label": {"en": "Extrude", "zh-TW": "擠出"}, "params": {
        "profile": field("json", [[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]],
                         "Closed XY profile (mm)", "封閉 XY 輪廓（毫米）"),
        "distance": field("number", 10, "Distance / forward side (mm)", "距離／正向長度（毫米）", minimum=0),
        "direction_mode": field("string", "one", "Direction", "方向", enum=["one", "two", "symmetric_whole", "symmetric_half"]),
        "back_distance": field("number", 0, "Backward side (mm)", "反向長度（毫米）", minimum=0),
        "start_mode": field("string", "profile", "Start", "起點", enum=["profile", "offset", "object"]),
        "start_offset": field("number", 0, "Start offset (mm)", "起點偏移（毫米）"),
        "start_body_id": field("string", "", "Start body", "起點本體", reference="body"),
        "start_face_id": field("integer", 0, "Start face", "起點面", reference="face", minimum=0),
        "extent": field("string", "distance", "Extent", "範圍", enum=["distance", "object", "all"]),
        "target_body_id": field("string", "", "Extent body", "範圍本體", reference="body"),
        "target_face_id": field("integer", 0, "Extent face", "範圍面", reference="face", minimum=0),
        "thin": field("boolean", False, "Thin wall (inward)", "薄壁（向內）"),
        "thickness": field("number", 1, "Wall thickness (mm)", "壁厚（毫米）", **POSITIVE),
        "output_mode": field("string", "new_body", "Output", "輸出", enum=["new_body", "new_component"]),
        "new_body": field("boolean", True, "Keep existing bodies", "保留既有本體"),
    }},
    "combine": {"label": {"en": "Combine", "zh-TW": "組合"}, "params": {
        "operation": field("string", "union", "Operation", "運算", enum=["union", "difference", "intersection"]),
        "target_body_id": field("string", "", "Target body", "目標本體", reference="body"),
        "tool_body_ids": field("json", [], "Tool body IDs", "工具本體 ID", reference="bodies"),
        "keep_tools": field("boolean", False, "Keep tools", "保留工具"),
    }},
}


FACE = field("integer", 0, "Face", "面", reference="face", minimum=0)
PLANE_PARAMS = {
    "plane_origin": field("vector3", [5, 0, 0], "Plane origin", "平面原點"),
    "plane_normal": field("vector3", [1, 0, 0], "Plane normal", "平面法向"),
}
MODIFY_SCHEMAS = {
    "press_pull": ("Press/Pull", "按拉", {"distance": field("number", 2, "Distance", "距離"), "face_id": FACE}),
    "fillet": ("Fillet", "圓角", {"radius": field("number", 2, "Radius", "半徑", **POSITIVE), "edge_id": field("integer", 0, "Edge", "邊", reference="edge", minimum=0)}),
    "chamfer": ("Chamfer", "倒角", {"distance": field("number", 2, "Distance", "距離", **POSITIVE), "edge_id": field("integer", 0, "Edge", "邊", reference="edge", minimum=0)}),
    "shell": ("Shell", "抽殼", {"distance": field("number", -1, "Signed thickness", "帶符號壁厚"), "open_top": field("boolean", True, "Remove selected face", "移除選取面"), "face_id": FACE}),
    "draft": ("Fixed-plane Draft", "固定平面拔模", {"angle_deg": field("number", 5, "Angle", "角度"), "plane_origin": ORIGIN, "plane_normal": field("vector3", [0, 0, 1], "Pull direction", "拔模方向")}),
    "scale": ("Scale", "縮放", {"factor": field("number", 2, "Factor", "比例", **POSITIVE), "origin": ORIGIN}),
    "offset_face": ("Offset Face", "偏移面", {"face_id": FACE, "distance": field("number", 2, "Distance", "距離")}),
    "split_face": ("Split Face", "分割面", {"face_id": FACE, **PLANE_PARAMS}),
    "split_body": ("Split Body", "分割本體", PLANE_PARAMS),
    "align": ("Align", "對齊", {"source_origin": ORIGIN, "source_normal": field("vector3", [0, 0, 1], "Source direction", "來源方向"), "target_origin": field("vector3", [0, 0, 20], "Target origin", "目標原點"), "target_normal": field("vector3", [0, 0, 1], "Target direction", "目標方向")}),
    "move_copy": ("Move / Copy", "移動／複製", {"source_body_id": field("string", "", "Source body", "來源本體", reference="body"), "offset": field("vector3", [20, 0, 0], "Translation", "平移"), "copy": field("boolean", True, "Copy", "複製")}),
    "delete_feature": ("Delete Feature", "刪除特徵", {"feature_id": field("string", "", "Feature ID", "特徵 ID")}),
}
SCHEMAS.update({op: {"label": {"en": en, "zh-TW": zh}, "params": params}
                for op, (en, zh, params) in MODIFY_SCHEMAS.items()})


def schemas():
    return copy.deepcopy(SCHEMAS)


def number(value, name, *, minimum=None, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    value = float(value)
    if positive and value <= 0 or minimum is not None and value < minimum:
        raise ValueError(f"invalid {name}")
    return value


def vector(value, name, size=3):
    if not isinstance(value, (list, tuple)) or len(value) != size:
        raise ValueError(f"{name} needs {size} coordinates")
    return tuple(number(x, name) for x in value)


def validate_params(op, p):
    for name, spec in SCHEMAS[op]["params"].items():
        if name not in p:
            continue
        value = p[name]
        kind = spec["type"]
        if kind in ("number", "integer"):
            number(value, name, minimum=spec.get("minimum"), positive="exclusiveMinimum" in spec)
            if kind == "integer" and type(value) is not int:
                raise ValueError(f"{name} must be an integer")
            if "maximum" in spec and value > spec["maximum"]:
                raise ValueError(f"invalid {name}")
        elif kind == "boolean" and type(value) is not bool:
            raise ValueError(f"{name} must be boolean")
        elif kind == "vector3":
            vector(value, name)
        elif kind == "string" and not isinstance(value, str):
            raise ValueError(f"{name} must be a string")
        if "enum" in spec and value not in spec["enum"]:
            raise ValueError(f"invalid {name}")


def polygon_face(points):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.gp import gp_Pnt

    if len(points) < 3:
        raise ValueError("profile needs at least three vertices")
    poly = BRepBuilderAPI_MakePolygon()
    for pt in points:
        poly.Add(gp_Pnt(*pt))
    poly.Close()
    if not poly.IsDone():
        raise ValueError("invalid profile wire")
    face = BRepBuilderAPI_MakeFace(poly.Wire()).Face()
    if not BRepCheck_Analyzer(face).IsValid():
        raise ValueError("invalid profile face")
    return face


def prism(points, distance, direction):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Vec

    vec = gp_Vec(*vector(direction, "direction"))
    if vec.Magnitude() <= 1e-12:
        raise ValueError("zero extrusion direction")
    vec.Normalize()
    vec.Scale(number(distance, "distance", positive=True))
    return BRepPrimAPI_MakePrism(polygon_face(points), vec).Shape()


def native_body(bodies, ident):
    body = bodies.get(ident)
    if body is None or body.backend != "occt":
        raise ValueError("reference requires an existing native OCCT body")
    return body.raw


def plane_height(bodies, ident, face_id):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Plane
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    shape = native_body(bodies, ident)
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    index = 0
    while exp.More():
        if index == face_id:
            surface = BRepAdaptor_Surface(TopoDS.Face_s(exp.Current()))
            if surface.GetType() != GeomAbs_Plane or abs(surface.Plane().Axis().Direction().Z()) < 1 - 1e-9:
                raise ValueError("extrusion reference must be a plane parallel to XY")
            return surface.Plane().Location().Z()
        exp.Next()
        index += 1
    raise ValueError("stale face reference")


def extrude(p, bodies):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_Transform
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffset
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.GeomAbs import GeomAbs_Arc
    from OCP.BRepTools import BRepTools
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Trsf, gp_Vec

    profile = p["profile"]
    if not isinstance(profile, (list, tuple)) or len(profile) < 4:
        raise ValueError("closed profile required")
    pts = [vector(pt, "profile point", 2) for pt in profile]
    if pts[0] != pts[-1]:
        raise ValueError("open profile: close the contour explicitly")
    if sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:])) < 0:
        pts.reverse()
    face = polygon_face([(x, y, 0) for x, y in pts[:-1]])
    if p["thin"]:
        thickness = number(p["thickness"], "thickness", positive=True)
        outer = BRepTools.OuterWire_s(face)
        offset = BRepOffsetAPI_MakeOffset(outer, GeomAbs_Arc, False)
        offset.Perform(-thickness)
        if not offset.IsDone() or offset.Shape().IsNull():
            raise ValueError("thin profile offset failed")
        inner = TopoDS.Wire_s(offset.Shape())
        maker = BRepBuilderAPI_MakeFace(outer)
        maker.Add(TopoDS.Wire_s(inner.Reversed()))
        face = maker.Face()
    start = 0.0
    if p["start_mode"] == "offset":
        start = p["start_offset"]
    elif p["start_mode"] == "object":
        start = plane_height(bodies, p["start_body_id"], p["start_face_id"])
    distance, back = p["distance"], 0.0
    mode = p["direction_mode"]
    if mode == "two":
        back = p["back_distance"]
    elif mode == "symmetric_whole":
        distance = back = distance / 2
    elif mode == "symmetric_half":
        back = distance
    if p["extent"] != "distance":
        if mode != "one":
            raise ValueError("object/all extent requires one direction")
        if p["extent"] == "object":
            end = plane_height(bodies, p["target_body_id"], p["target_face_id"])
        else:
            target = bodies.get(p["target_body_id"])
            native_body(bodies, p["target_body_id"])
            end = target.bounding_box()[1][2]
        distance = end - start
    length = number(distance + back, "total extrusion length", positive=True)
    if distance < 0 or back < 0:
        raise ValueError("extrusion extents must be nonnegative")
    trsf = gp_Trsf()
    trsf.SetTranslation(gp_Vec(0, 0, start - back))
    shifted = BRepBuilderAPI_Transform(face, trsf, True).Shape()
    return BRepPrimAPI_MakePrism(shifted, gp_Vec(0, 0, length)).Shape()


def boolean(left, right, operation):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse

    builder = {"union": BRepAlgoAPI_Fuse, "difference": BRepAlgoAPI_Cut,
               "intersection": BRepAlgoAPI_Common}[operation](left, right)
    if not builder.IsDone():
        raise ValueError("native Boolean failed")
    return builder.Shape()


def validate_shape(shape):
    from OCP.BRep import BRep_Tool
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.TopAbs import TopAbs_SHELL, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer

    if shape.IsNull() or not BRepCheck_Analyzer(shape).IsValid():
        raise ValueError("invalid native B-Rep")
    if not TopExp_Explorer(shape, TopAbs_SOLID).More():
        raise ValueError("native feature has no solid")
    shells = TopExp_Explorer(shape, TopAbs_SHELL)
    while shells.More():
        if not BRep_Tool.IsClosed_s(shells.Current()):
            raise ValueError("native feature has an open shell")
        shells.Next()


def subshapes(shape, kind):
    from OCP.TopExp import TopExp_Explorer

    exp = TopExp_Explorer(shape, kind)
    result = []
    while exp.More():
        result.append(exp.Current())
        exp.Next()
    return result


def compound(shapes):
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound

    builder = BRep_Builder()
    result = TopoDS_Compound()
    builder.MakeCompound(result)
    for shape in shapes:
        builder.Add(result, shape)
    return result


def face_by_id(shape, ident):
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopoDS import TopoDS

    faces = subshapes(shape, TopAbs_FACE)
    if type(ident) is not int or not 0 <= ident < len(faces):
        raise ValueError("stale face reference")
    return TopoDS.Face_s(faces[ident])


def modify(op, p, shape, edges=()):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Section, BRepAlgoAPI_Splitter
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_Transform
    from OCP.BRepFeat import BRepFeat_SplitShape
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer, BRepFilletAPI_MakeFillet
    from OCP.BRepOffsetAPI import BRepOffsetAPI_DraftAngle, BRepOffsetAPI_MakeThickSolid
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.GeomAbs import GeomAbs_Plane
    from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED, TopAbs_SOLID
    from OCP.TopTools import TopTools_ListOfShape
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Ax3, gp_Dir, gp_Pln, gp_Pnt, gp_Trsf, gp_Vec

    validate_params(op, p)
    if op in ("fillet", "chamfer"):
        value = number(p["radius" if op == "fillet" else "distance"], "blend size", positive=True)
        builder = BRepFilletAPI_MakeFillet(shape) if op == "fillet" else BRepFilletAPI_MakeChamfer(shape)
        if not edges:
            raise ValueError("select an edge")
        for edge in edges:
            builder.Add(value, edge)
        builder.Build()
    elif op == "shell":
        distance = number(p["distance"], "thickness")
        if distance >= 0:
            raise ValueError("open shell requires inward thickness")
        faces = TopTools_ListOfShape()
        faces.Append(face_by_id(shape, p["face_id"]))
        builder = BRepOffsetAPI_MakeThickSolid()
        builder.MakeThickSolidByJoin(shape, faces, distance, 1e-7)
    elif op in ("press_pull", "offset_face"):
        face = face_by_id(shape, p["face_id"])
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() != GeomAbs_Plane:
            raise ValueError("selected face must be planar")
        direction = surface.Plane().Axis().Direction()
        sign = -1 if face.Orientation() == TopAbs_REVERSED else 1
        distance = number(p["distance"], "distance")
        if abs(distance) < 1e-6:
            raise ValueError("nonzero offset required")
        prism_shape = BRepPrimAPI_MakePrism(face, gp_Vec(direction).Multiplied(sign * distance)).Shape()
        result = boolean(shape, prism_shape, "union" if distance > 0 else "difference")
        unify = ShapeUpgrade_UnifySameDomain(result)
        unify.Build()
        return unify.Shape()
    elif op == "draft":
        angle = number(p["angle_deg"], "draft angle")
        if not 0 < abs(angle) < 90:
            raise ValueError("draft angle must be between zero and 90 degrees")
        direction = gp_Dir(*vector(p["plane_normal"], "plane normal"))
        plane = gp_Pln(gp_Pnt(*vector(p["plane_origin"], "plane origin")), direction)
        builder = BRepOffsetAPI_DraftAngle(shape)
        count = 0
        for raw in subshapes(shape, TopAbs_FACE):
            face = TopoDS.Face_s(raw)
            surface = BRepAdaptor_Surface(face)
            if surface.GetType() == GeomAbs_Plane and abs(surface.Plane().Axis().Direction().Dot(direction)) < 1e-8:
                builder.Add(face, direction, -math.radians(angle), plane)
                if not builder.AddDone():
                    raise ValueError("draft face failed")
                count += 1
        if not count:
            raise ValueError("no side faces for draft")
        builder.Build()
    elif op in ("scale", "align", "move_copy"):
        transform = gp_Trsf()
        if op == "scale":
            transform.SetScale(gp_Pnt(*vector(p["origin"], "origin")), number(p["factor"], "scale", positive=True))
        elif op == "move_copy":
            offset = vector(p["offset"], "offset")
            if p.get("copy", True) and math.sqrt(sum(x*x for x in offset)) < 1e-7:
                raise ValueError("copy must not coincide with source")
            transform.SetTranslation(gp_Vec(*offset))
        else:
            source = gp_Ax3(gp_Pnt(*vector(p["source_origin"], "source origin")), gp_Dir(*vector(p["source_normal"], "source normal")))
            target = gp_Ax3(gp_Pnt(*vector(p["target_origin"], "target origin")), gp_Dir(*vector(p["target_normal"], "target normal")))
            transform.SetDisplacement(source, target)
        return BRepBuilderAPI_Transform(shape, transform, True).Shape()
    elif op in ("split_face", "split_body"):
        plane = gp_Pln(gp_Pnt(*vector(p["plane_origin"], "plane origin")), gp_Dir(*vector(p["plane_normal"], "plane normal")))
        if op == "split_face":
            face = face_by_id(shape, p["face_id"])
            section = BRepAlgoAPI_Section(face, plane, False)
            section.ComputePCurveOn1(True)
            section.Build()
            edges = subshapes(section.Shape(), TopAbs_EDGE)
            if not edges:
                raise ValueError("split plane does not cross face")
            builder = BRepFeat_SplitShape(shape)
            for edge in edges:
                builder.Add(TopoDS.Edge_s(edge), face)
            builder.Build()
            if len(subshapes(builder.Shape(), TopAbs_FACE)) <= len(subshapes(shape, TopAbs_FACE)):
                raise ValueError("face was not split")
        else:
            args, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
            args.Append(shape)
            tools.Append(BRepBuilderAPI_MakeFace(plane).Face())
            builder = BRepAlgoAPI_Splitter()
            builder.SetArguments(args)
            builder.SetTools(tools)
            builder.Build()
            solids = subshapes(builder.Shape(), TopAbs_SOLID)
            if len(solids) < 2:
                raise ValueError("split plane does not cross body")
            return solids
    else:
        raise ValueError(f"unknown native modification {op!r}")
    if not builder.IsDone():
        raise ValueError(f"{op} failed")
    return builder.Shape()


def build(op, params, bodies=None):
    from OCP.BRepPrimAPI import (
        BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeRevol,
        BRepPrimAPI_MakeSphere, BRepPrimAPI_MakeTorus,
    )
    from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt

    validate_params(op, params)
    p = {name: copy.deepcopy(spec["default"]) for name, spec in SCHEMAS[op]["params"].items()}
    p.update(params)
    if op == "native_extrude":
        return extrude(p, bodies or {})
    origin = gp_Pnt(*vector(p.get("origin", [0, 0, 0]), "origin"))
    if op == "box":
        return BRepPrimAPI_MakeBox(origin, p["length"], p["width"], p["height"]).Shape()
    if op == "cylinder":
        return BRepPrimAPI_MakeCylinder(gp_Ax2(origin, gp_Dir(0, 0, 1)), p["radius"], p["height"]).Shape()
    if op == "sphere":
        return BRepPrimAPI_MakeSphere(origin, p["radius"]).Shape()
    if op == "torus":
        if p["minor_radius"] >= p["major_radius"]:
            raise ValueError("torus requires minor radius < major radius")
        return BRepPrimAPI_MakeTorus(gp_Ax2(origin, gp_Dir(*vector(p["axis"], "axis"))),
                                    p["major_radius"], p["minor_radius"]).Shape()
    if op == "revolve":
        inner, outer, height = p["inner"], p["outer"], p["height"]
        if inner < 0 or outer <= inner:
            raise ValueError("revolve profile must not cross its axis")
        face = polygon_face([(inner, 0, 0), (outer, 0, 0), (outer, 0, height), (inner, 0, height)])
        return BRepPrimAPI_MakeRevol(face, gp_Ax1(origin, gp_Dir(0, 0, 1)), math.radians(p["angle_deg"])).Shape()
    raise ValueError(f"unknown native feature {op!r}")
