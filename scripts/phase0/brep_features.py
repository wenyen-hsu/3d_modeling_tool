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

PATH_SCHEMAS = {
    "native_sweep": ("Sweep", "掃掠", {
        "path_mode": field("string", "arc", "Path", "路徑", enum=["arc", "line", "polyline"]),
        "path_points": field("json", [[0, 0, 0], [0, 0, 10]], "3D polyline path", "三維折線路徑"),
        "profile_points": field("json", [], "Polygon profile (empty: circle)", "多邊形輪廓（空白：圓）"),
        "source_mode": field("string", "profile", "Source", "來源", enum=["profile", "solid"]),
        "source_body_id": field("string", "", "Source body", "來源本體", reference="body"),
        "radius": field("number", 2, "Profile radius", "輪廓半徑", **POSITIVE),
        "path_radius": field("number", 10, "Arc radius", "弧半徑", **POSITIVE),
        "angle_deg": field("number", 90, "Arc angle", "弧角度", **POSITIVE, maximum=360),
        "length": field("number", 10, "Line length", "直線長度", **POSITIVE),
        "guide_mode": field("string", "none", "Guide", "導引", enum=["none", "rail", "surface"]),
        "rail": field("json", [[2, 0, 0], [4, 0, 20]], "Guide rail endpoints", "導軌端點"),
        "guide_normal": field("vector3", [0, 1, 0], "Guide plane normal", "導引平面法向"),
        "guide_body_id": field("string", "", "Native guide surface body", "原生導引曲面本體", reference="body"),
        "guide_face_id": FACE,
        "path_uv": field("json", [[0, 0], [0, 10]], "UV path on guide face", "導引面上的 UV 路徑"),
        "end_radius": field("number", 4, "End radius", "終點半徑", **POSITIVE),
        "new_body": field("boolean", False, "Keep existing bodies", "保留既有本體"),
    }),
    "native_loft": ("Circular Loft", "圓形放樣", {
        "sections": field("json", [{"id": "s0", "z": 0, "radius": 5}, {"id": "s1", "z": 10, "radius": 10}], "Circular sections", "圓形截面"),
        "mode": field("string", "g0", "Loft mode", "放樣模式", enum=["g0", "g1", "g2", "rails", "centerline", "closed"]),
        "rails": field("json", [], "Rails", "導軌"),
        "centerline": field("json", [[0, 0, 0], [0, 0, 5], [0, 0, 10]], "Centerline", "中心線"),
        "section_ids": field("json", [], "Section references (empty: all)", "截面參照（空白：全部）"),
        "support_body_id": field("string", "", "G1/G2 adjacent revolution surface", "G1/G2 相鄰旋轉曲面", reference="body"),
        "support_face_id": FACE,
        "loop_radius": field("number", 10, "Closed centerline radius", "閉合中心線半徑", **POSITIVE),
        "new_body": field("boolean", False, "Keep existing bodies", "保留既有本體"),
    }),
    "pipe": ("Pipe", "管", {"outer_radius": field("number", 3, "Outer radius", "外半徑", **POSITIVE), "inner_radius": field("number", 2, "Inner radius", "內半徑", minimum=0), "length": field("number", 10, "Length", "長度", **POSITIVE)}),
    "boundary_fill": ("Boundary Fill", "邊界填充", {"planes": field("json", [
        [[0, 0, 0], [-1, 0, 0]], [[10, 0, 0], [1, 0, 0]],
        [[0, 0, 0], [0, -1, 0]], [[0, 10, 0], [0, 1, 0]],
        [[0, 0, 0], [0, 0, -1]], [[0, 0, 10], [0, 0, 1]],
    ], "Outward boundary planes [point, normal]", "朝外邊界平面［點、法向］")}),
}
COIL_PARAMS = {
    "radius": field("number", 5, "Center radius", "中心半徑", **POSITIVE),
    "wire_radius": field("number", 1, "Wire radius", "線材半徑", **POSITIVE),
    "revolutions": field("number", 4, "Revolutions", "圈數", **POSITIVE),
    "height": field("number", 20, "Path height", "路徑高度", **POSITIVE),
    "pitch": field("number", 5, "Pitch", "螺距", **POSITIVE),
}
for _name, _en, _zh in [("coil_revolution_height", "Coil: Revolution & Height", "線圈：圈數與高度"),
                         ("coil_revolution_pitch", "Coil: Revolution & Pitch", "線圈：圈數與螺距"),
                         ("coil_height_pitch", "Coil: Height & Pitch", "線圈：高度與螺距")]:
    PATH_SCHEMAS[_name] = (_en, _zh, copy.deepcopy(COIL_PARAMS))
PATH_SCHEMAS["coil_spiral"] = ("Planar Spiral", "平面螺線", {
    **copy.deepcopy(COIL_PARAMS), "wire_radius": field("number", .4, "Wire radius", "線材半徑", **POSITIVE),
    "revolutions": field("number", 3, "Revolutions", "圈數", **POSITIVE),
    "pitch": field("number", 2, "Radial pitch", "徑向螺距", **POSITIVE),
})
for _name, _thickness, _en, _zh in [("rib", 2, "Rib", "肋"), ("web", 4, "Web", "腹板")]:
    PATH_SCHEMAS[_name] = (_en, _zh, {
        "center": field("vector3", [7, 5, 0], "Centerline center", "中心線中心"),
        "direction": field("vector3", [1, 0, 0], "Direction (XY)", "方向（XY）"),
        "length": field("number", 10, "Span", "跨度", **POSITIVE),
        "height": field("number", 10, "Height", "高度", **POSITIVE),
        "thickness": field("number", _thickness, "Thickness", "厚度", **POSITIVE),
    })
PATH_SCHEMAS["emboss"] = ("Emboss", "壓印", {
    "center": field("vector3", [10, 10, 2], "Profile center", "輪廓中心"),
    "radius": field("number", 5, "Radius", "半徑", **POSITIVE),
    "height": field("number", 1, "Relief height", "凸起高度", **POSITIVE),
})
SCHEMAS.update({op: {"label": {"en": en, "zh-TW": zh}, "params": params}
                for op, (en, zh, params) in PATH_SCHEMAS.items()})
PATH_CHOICES = {
    "arc": ("Arc", "圓弧"), "line": ("Line", "直線"), "polyline": ("3D polyline", "三維折線"), "profile": ("Profile", "輪廓"),
    "solid": ("Solid body", "實體本體"), "none": ("None", "無"), "rail": ("Guide rail", "導軌"),
    "surface": ("Guide surface", "導引面"), "g0": ("G0 · positional", "G0・位置連續"),
    "g1": ("G1 · support tangent", "G1・與支撐面相切"),
    "g2": ("G2 · support curvature", "G2・與支撐面曲率連續"),
    "rails": ("Two rails", "雙導軌"), "centerline": ("Centerline", "中心線"),
    "closed": ("Periodic closed loft", "週期閉合放樣"),
}
for _op in PATH_SCHEMAS:
    for _spec in SCHEMAS[_op]["params"].values():
        if "enum" in _spec:
            _spec["enumLabels"] = {value: {"en": PATH_CHOICES[value][0], "zh-TW": PATH_CHOICES[value][1]}
                                   for value in _spec["enum"]}


CURVE_INPUT = {
    "points": field("json", [[0, 0, 0], [10, 0, 0]], "Source sketch curve points", "來源草圖曲線點"),
    "source_curve_id": field("string", "", "Retained curve reference", "保留曲線參照", reference="body"),
}
SHEET_SCHEMAS = {
    "surface_extrude": ("Surface Extrude", "曲面擠出", {**CURVE_INPUT, "vector": field("vector3", [0, 0, 10], "Extrusion vector", "擠出向量")}),
    "surface_revolve": ("Surface Revolve", "曲面旋轉", {
        "source_curve_id": CURVE_INPUT["source_curve_id"],
        "points": field("json", [[5, 0, 0], [5, 0, 10]], "Source generator", "來源母線"),
        "angle_deg": field("number", 360, "Angle", "角度", **POSITIVE, maximum=360),
        "axis_origin": ORIGIN, "axis_direction": field("vector3", [0, 0, 1], "Axis", "軸向")}),
    "surface_sweep": ("Surface Sweep", "曲面掃掠", {
        "path_points": field("json", [], "3D path (empty: arc)", "三維路徑（空白：圓弧）"),
        "profile_points": field("json", [], "Open profile (empty: generator)", "開放輪廓（空白：母線）"),
        "path_radius": field("number", 10, "Path radius", "路徑半徑", **POSITIVE),
        "angle_deg": field("number", 90, "Path angle", "路徑角度", **POSITIVE, maximum=360),
        "height": field("number", 10, "Generator length", "母線長度", **POSITIVE)}),
    "surface_loft": ("Surface Loft", "曲面放樣", {"sections": copy.deepcopy(SCHEMAS["native_loft"]["params"]["sections"])}),
    "surface_patch": ("Surface Patch", "曲面修補", {"boundary_curve_ids": field("json", [], "Ordered native boundary curves", "依序排列的原生邊界曲線"), "edges": field("json", [
        [[0, 0, 0], [10, 0, 0]], [[10, 0, 0], [10, 10, 0]],
        [[10, 10, 0], [0, 10, 0]], [[0, 10, 0], [0, 0, 0]]], "Closed ordered boundary edges", "依序閉合邊界邊")}),
    "ruled_surface": ("Ruled Surface", "直紋曲面", {**CURVE_INPUT, "second_points": field("json", [], "Second boundary (empty: translation)", "第二邊界（空白：平移）"), "vector": field("vector3", [0, 5, 0], "Ruling vector", "直紋向量")}),
}
for _op, (_en, _zh, _params) in SHEET_SCHEMAS.items():
    SCHEMAS[_op] = {"label": {"en": _en, "zh-TW": _zh}, "result_kind": "sheet", "params": {
        **copy.deepcopy(_params), "new_body": field("boolean", True, "Keep existing bodies", "保留既有本體")}}
SCHEMAS["project_to_surface"] = {"label": {"en": "Project To Surface", "zh-TW": "投影至曲面"}, "result_kind": "curve", "params": {
    "sketch_id": field("string", "", "Source sketch ID (optional)", "來源草圖 ID（選填）"),
    "sketch_line_id": field("string", "", "Source sketch line ID", "來源草圖直線 ID"),
    "points": field("json", [[0, -10, 0], [0, -10, 10]], "Source sketch curve points", "來源草圖曲線點"),
    "target_body_id": field("string", "", "Target body", "目標本體", reference="body"), "face_id": FACE,
    "direction": field("vector3", [0, 1, 0], "Projection direction", "投影方向"),
    "new_body": field("boolean", True, "Keep sources", "保留來源"),
}}
for _op, _en, _zh, _params in [
    ("remove_faces", "Remove Faces", "移除面", {"face_ids": field("json", [5], "Face IDs", "面 ID"), "require_solid": field("boolean", False, "Require healed solid", "要求癒合實體")}),
    ("replace_face", "Replace Face", "取代面", {"face_id": FACE, "replacement_origin": field("vector3", [12, 0, 0], "Replacement plane point", "替代平面點"), "replacement_normal": field("vector3", [1, 0, 0], "Replacement plane normal", "替代平面法向")}),
    ("draft_parting_line", "Parting-line Draft", "分模線拔模", {"plane_origin": field("vector3", [0, 0, 5], "Parting plane", "分模平面"), "plane_normal": field("vector3", [0, 0, 1], "Pull direction", "拔模方向"), "angle_deg": field("number", 5, "Angle", "角度", **POSITIVE, maximum=45)}),
    ("silhouette_split", "Silhouette Split", "輪廓分割", {"center": field("vector3", [5, 5, 5], "Cylinder axis point", "圓柱軸點"), "axis": field("vector3", [0, 1, 0], "Projection axis", "投影軸"), "radius": field("number", 4, "Silhouette radius", "輪廓半徑", **POSITIVE)}),
]:
    SCHEMAS[_op] = {"label": {"en": _en, "zh-TW": _zh}, "params": _params}
SCHEMAS["remove_faces"]["result_kind"] = "sheet"
SCHEMAS["replace_face"]["params"].update({
    "replacement_body_id": field("string", "", "Native replacement body (empty: plane)", "原生替代本體（空白：平面）", reference="body"),
    "replacement_face_id": FACE,
    "replacement_keep_point": field("json", [], "Interior witness (empty: mass center)", "內部保留點（空白：質心）"),
})
SCHEMAS["draft_parting_line"]["params"]["parting_points"] = field("json", [], "Closed 3D parting polyline (empty: plane)", "閉合三維分模折線（空白：平面）")
SCHEMAS["silhouette_split"]["params"].update({
    "source_body_id": field("string", "", "Native silhouette source (empty: cylinder)", "原生輪廓來源（空白：圓柱）", reference="body"),
    "view_direction": field("vector3", [0,0,1], "Orthographic view direction", "正交視線方向"),
})


def schemas():
    return copy.deepcopy(SCHEMAS)


ANALYSIS_TARGET = {"body_id": field("string", "", "Body (blank = active)", "本體（留白為作用中）", reference="body")}
ANALYSIS_FACE = {**ANALYSIS_TARGET, "face_id": FACE}
ANALYSIS_SCHEMAS = {}
for _op, _en, _zh, _params in [
    ("measure", "Measure", "量測", {"a": ORIGIN, "b": field("vector3", [10, 0, 0], "B", "B"), "c": field("vector3", [10, 10, 0], "C", "C")}),
    ("center_of_mass", "Center of Mass", "質心", {"body_ids": field("json", [], "Bodies", "本體", reference="bodies"), "densities": field("json", [2e-6, 6e-6], "Densities (kg/mm³)", "密度（kg/mm³）")}),
    ("interference", "Interference", "干涉", {"body_ids": field("json", [], "Bodies", "本體", reference="bodies")}),
    ("section_analysis", "Section Analysis", "剖面分析", {**ANALYSIS_TARGET, "origin": field("vector3", [10, 0, 0], "Plane point", "平面點"), "normal": field("vector3", [1, 0, 0], "Plane normal", "平面法向")}),
    ("curvature_comb_map", "Curvature Comb / Map", "曲率梳／圖", {**ANALYSIS_FACE, "mode": field("enum", "comb", "Mode", "模式", enum=["comb", "map"]), "edge_id": field("integer", 0, "Edge", "邊", minimum=0, reference="edge"), "reverse": field("boolean", False, "Reverse traversal", "反向走訪")}),
    ("draft_analysis", "Draft Analysis", "拔模分析", {**ANALYSIS_TARGET, "direction": field("vector3", [0, 0, 1], "Pull direction", "拔模方向")}),
    ("environment_map_isocurve_zebra", "Environment / Isocurve / Zebra", "環境／等參線／斑馬紋", {**ANALYSIS_FACE, "mode": field("enum", "environment", "Mode", "模式", enum=["environment", "isocurve", "zebra"]), "view_direction": field("vector3", [1, 1, 1], "View direction", "視線方向")}),
    ("accessibility_minimum_radius", "Accessibility / Minimum Radius", "可達性／最小半徑", {**ANALYSIS_FACE, "mode": field("enum", "accessibility", "Mode", "模式", enum=["accessibility", "minimum_radius"]), "wall_body_ids": field("json", [], "Opposed channel walls", "相對通道壁本體", reference="bodies"), "wall_face_ids": field("json", [1, 0], "Wall faces", "通道壁面"), "direction": field("vector3", [0, 0, 1], "Tool direction", "工具方向"), "tool_diameter": field("number", 12, "Tool diameter (mm)", "工具直徑（mm）", **POSITIVE)}),
]:
    ANALYSIS_SCHEMAS[_op] = {"label": {"en": _en, "zh-TW": _zh}, "read_only": True, "params": _params}


def analysis_schemas():
    return copy.deepcopy(ANALYSIS_SCHEMAS)


ANALYSIS_SCHEMAS["accessibility_minimum_radius"]["params"].update({
    "mode": field("enum", "accessibility", "Mode", "模式", enum=["accessibility", "visibility", "minimum_radius"], enum_labels={"accessibility":{"en":"Planar channel / finite diameter","zh-TW":"平面通道／有限直徑"},"visibility":{"en":"Point-tool ray visibility","zh-TW":"點工具射線可見性"},"minimum_radius":{"en":"Native UV minimum radius","zh-TW":"原生 UV 最小半徑"}}),
    "tool_diameter": field("number", 12, "Tool diameter (visibility requires 0)", "工具直徑（射線可見性須為 0）", minimum=0),
    "uv_samples": field("integer", 24, "UV grid per axis (3–64)", "每軸 UV 網格（3–64）", minimum=3, maximum=64),
    "refinement_steps": field("integer", 20, "Curvature refinement (0–32)", "曲率細化（0–32）", minimum=0, maximum=32),
})


def surface_uv_domain(face):
    from OCP.BRepTools import BRepTools
    bounds=BRepTools.UVBounds_s(face)
    if not all(math.isfinite(value) for value in bounds):raise ValueError("analysis requires finite trimmed UV bounds")
    return bounds


def native_visibility(shape, bodies, p):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepClass import BRepClass_FaceClassifier
    from OCP.BRepLProp import BRepLProp_SLProps
    from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
    from OCP.TopAbs import TopAbs_IN, TopAbs_ON, TopAbs_REVERSED
    from OCP.gp import gp_Dir, gp_Lin, gp_Pnt2d

    if p["tool_diameter"]!=0:raise ValueError("visibility is a point-tool ray analysis: set tool_diameter=0; finite cutter envelopes are not certified")
    if not 3<=p["uv_samples"]<=64:raise ValueError("UV samples must be between 3 and 64")
    vector_value=vector(p["direction"],"tool direction")
    if math.dist(vector_value,[0,0,0])<1e-12:raise ValueError("tool direction must be nonzero")
    direction=gp_Dir(*[-value for value in vector_value])
    face=face_by_id(shape,p["face_id"]);surface=BRepAdaptor_Surface(face);u0,u1,v0,v1=surface_uv_domain(face)
    ranges=[body.bounding_box() for body in bodies.values()]
    length=math.dist([min(pair[0][axis] for pair in ranges) for axis in range(3)],[max(pair[1][axis] for pair in ranges) for axis in range(3)])+1
    epsilon=max(1e-7,length*1e-8)
    intersector=IntCurvesFace_ShapeIntersector();intersector.Load(compound([body.raw for body in bodies.values()]),epsilon)
    samples=[];lines=[];count=p["uv_samples"]
    for i in range(count):
        for j in range(count):
            u=u0+(u1-u0)*(i+.5)/count;v=v0+(v1-v0)*(j+.5)/count
            if BRepClass_FaceClassifier(face,gp_Pnt2d(u,v),epsilon).State() not in (TopAbs_IN,TopAbs_ON):continue
            prop=BRepLProp_SLProps(surface,u,v,1,epsilon)
            if not prop.IsNormalDefined():continue
            normal=prop.Normal()
            facing=normal.Dot(direction)*(-1 if face.Orientation()==TopAbs_REVERSED else 1)>1e-8
            point=surface.Value(u,v)
            intersector.Perform(gp_Lin(point,direction),epsilon,length)
            if not intersector.IsDone():raise ValueError("native ray intersection failed")
            hit=min((intersector.WParameter(k) for k in range(1,intersector.NbPnt()+1)),default=None)
            blocked=not facing or hit is not None
            xyz=[point.X(),point.Y(),point.Z()]
            samples.append({"point":xyz,"uv":[u,v],"back_facing":not facing,"blocked":blocked,"first_hit_mm":hit})
            ray_length=hit if hit is not None else min(length,5)
            lines.append([xyz,[xyz[k]+direction.Coord(k+1)*ray_length for k in range(3)]])
    if not samples:raise ValueError("selected face has no regular interior UV samples")
    blocked=sum(sample["blocked"] for sample in samples)
    return {"mode":"visibility","body_id":p["body_id"],"face_id":p["face_id"],"tool_diameter_mm":0,"accessible":blocked==0,"visible_fraction":1-blocked/len(samples),"sample_count":len(samples),"blocked_count":blocked,"ray_samples":samples,"polylines":lines,"certified":False,"scope":"Native sampled point rays along -direction against every document body; no finite cutter envelope or between-sample guarantee."}


def native_minimum_radius(shape,p):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepClass import BRepClass_FaceClassifier
    from OCP.BRepLProp import BRepLProp_SLProps
    from OCP.GeomAbs import GeomAbs_Plane, GeomAbs_Sphere, GeomAbs_Cylinder
    from OCP.TopAbs import TopAbs_IN, TopAbs_ON
    from OCP.gp import gp_Pnt2d

    count=p["uv_samples"];steps=p["refinement_steps"]
    if not 3<=count<=64 or not 0<=steps<=32:raise ValueError("UV samples must be 3–64 and refinement steps 0–32")
    face=face_by_id(shape,p["face_id"]);surface=BRepAdaptor_Surface(face);u0,u1,v0,v1=surface_uv_domain(face)
    evaluated=0
    def sample(u,v):
        nonlocal evaluated
        if BRepClass_FaceClassifier(face,gp_Pnt2d(u,v),1e-8).State() not in (TopAbs_IN,TopAbs_ON):return None
        prop=BRepLProp_SLProps(surface,u,v,2,1e-9);evaluated+=1
        if not prop.IsCurvatureDefined():return None
        value=max(abs(prop.MaxCurvature()),abs(prop.MinCurvature()))
        if not math.isfinite(value) or value<=1e-12:return None
        return (value,u,v)
    grid=[item for i in range(count+1) for j in range(count+1) if (item:=sample(u0+(u1-u0)*i/count,v0+(v1-v0)*j/count)) is not None]
    if not grid:raise ValueError("minimum radius requires nonzero regular surface curvature")
    best=max(grid)
    for seed in sorted(grid,reverse=True)[:8]:
        candidate=seed;du=(u1-u0)/count;dv=(v1-v0)/count
        for _ in range(steps):
            neighbors=[item for a in (-1,0,1) for b in (-1,0,1) if (item:=sample(max(u0,min(u1,candidate[1]+a*du)),max(v0,min(v1,candidate[2]+b*dv)))) is not None]
            refined=max(neighbors,default=candidate)
            if refined[0]>candidate[0]:candidate=refined
            du/=2;dv/=2
        best=max(best,candidate)
    point=surface.Value(best[1],best[2]);prop=BRepLProp_SLProps(surface,best[1],best[2],2,1e-9);normal=prop.Normal()
    radius=1/best[0];xyz=[point.X(),point.Y(),point.Z()]
    certified=surface.GetType() in (GeomAbs_Plane,GeomAbs_Sphere,GeomAbs_Cylinder)
    return {"mode":"minimum_radius","body_id":p["body_id"],"face_id":p["face_id"],"minimum_radius_mm":radius,"maximum_abs_principal_curvature_per_mm":best[0],"witness":{"uv":[best[1],best[2]],"point":xyz},"sample_count":evaluated,"uv_samples_per_axis":count,"refinement_steps":steps,"method":"native BRepLProp D2 UV grid + multistart coordinate refinement","certified":certified,"certification_scope":"Constant analytic principal curvature on a trimmed sphere/cylinder." if certified else "Numerically refined estimate only: arbitrary spline extrema and singularities are not globally certified.","polylines":[[xyz,[xyz[k]+normal.Coord(k+1)*radius for k in range(3)]]]}


def analysis(op, params, bodies, meshes, mass_properties):
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Section
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepLProp import BRepLProp_CLProps, BRepLProp_SLProps
    from OCP.BRepTools import BRepTools
    from OCP.GProp import GProp_GProps
    from OCP.ShapeAnalysis import ShapeAnalysis_FreeBounds, ShapeAnalysis_Surface
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopTools import TopTools_HSequenceOfShape
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

    if op in surface_modify.ANALYSES:
        return surface_analysis(op, params, bodies)
    if op not in ANALYSIS_SCHEMAS or type(params) is not dict:
        raise ValueError("unknown analysis or invalid parameters")
    specs = ANALYSIS_SCHEMAS[op]["params"]
    if set(params) - set(specs):
        raise ValueError("unknown analysis parameter")
    p = {key: copy.deepcopy(spec["default"]) for key, spec in specs.items()}
    p.update(params)
    for key, spec in specs.items():
        value = p[key]
        if spec["type"] in ("number", "integer"):
            number(value, key, positive="exclusiveMinimum" in spec)
            if spec["type"] == "integer" and type(value) is not int:
                raise ValueError(f"{key} requires an integer")
        if "enum" in spec and value not in spec["enum"]:
            raise ValueError(f"invalid {key}")
        if spec["type"] == "boolean" and type(value) is not bool:
            raise ValueError(f"{key} requires a boolean")

    def xyz(point):
        return [point.X(), point.Y(), point.Z()]

    def unit(value, name):
        direction = vector(value, name)
        length = math.sqrt(sum(x*x for x in direction))
        if length < 1e-12:
            raise ValueError(f"{name} must be nonzero")
        return [x/length for x in direction]

    def body(ident):
        if type(ident) is not str or ident not in bodies:
            raise ValueError("analysis requires an existing native body")
        return bodies[ident]

    def ids(value, minimum):
        if type(value) is not list or any(type(x) is not str for x in value) or len(value) < minimum or len(set(value)) != len(value):
            raise ValueError("select distinct existing bodies")
        for ident in value:
            body(ident)
        return value

    def mass(shape, surface=False, centroid=False):
        if not surface:
            return mass_properties(shape, centroid=centroid)
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(shape, props, 1e-10)
        return props

    def normal_props(face, u, v):
        props = BRepLProp_SLProps(BRepAdaptor_Surface(face), u, v, 2, 1e-9)
        if not props.IsNormalDefined():
            raise ValueError("surface normal is undefined at a sampled point")
        normal = xyz(props.Normal())
        if face.Orientation() == TopAbs_REVERSED:
            normal = [-x for x in normal]
        return props, normal

    result = {"ok": True, "analysis": op, "read_only": True, "units": {"length": "mm", "area": "mm²", "volume": "mm³", "angle": "deg", "mass": "kg", "curvature": "1/mm"}}
    if op == "measure":
        a, b, c = [vector(p[key], key) for key in ("a", "b", "c")]
        ab, bc = unit([y-x for x,y in zip(a,b)], "AB direction"), unit([y-x for x,y in zip(b,c)], "BC direction")
        distance = BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(gp_Pnt(*a)).Vertex(), BRepBuilderAPI_MakeVertex(gp_Pnt(*b)).Vertex())
        if not distance.IsDone():
            raise ValueError("distance calculation failed")
        return {**result, "distance_mm": distance.Value(), "angle_deg": math.degrees(math.acos(max(-1, min(1, sum(x*y for x,y in zip(ab,bc)))))), "endpoints": [list(a),list(b),list(c)]}
    if op in ("center_of_mass", "interference"):
        selected = ids(p["body_ids"], 1 if op == "center_of_mass" else 2)
        shapes = [native_body(bodies, ident) for ident in selected]
        if op == "center_of_mass":
            densities = p["densities"]
            if type(densities) is not list or len(densities) != len(shapes):
                raise ValueError("one positive density per body is required")
            measures = [mass(shape, centroid=True) for shape in shapes]
            masses = [prop.Mass()*number(density, "density", positive=True) for prop,density in zip(measures,densities)]
            total = sum(masses)
            if not math.isfinite(total) or total <= 0:
                raise ValueError("mass must be positive and finite")
            centers = [xyz(prop.CentreOfMass()) for prop in measures]
            return {**result, "masses_kg": masses, "mass_kg": total, "center_mm": [sum(m*c[k] for m,c in zip(masses,centers))/total for k in range(3)]}
        pairs = []
        for i, first in enumerate(shapes):
            for j in range(i+1, len(shapes)):
                common = BRepAlgoAPI_Common(first, shapes[j])
                common.Build()
                if not common.IsDone():
                    raise ValueError("interference calculation failed")
                shape = common.Shape()
                volume = mass(shape).Mass()
                bbox = None
                if volume > 1e-9:
                    from OCP.BRepBndLib import BRepBndLib
                    from OCP.Bnd import Bnd_Box
                    bounds = Bnd_Box()
                    BRepBndLib.AddOptimal_s(shape, bounds, False, False)
                    values = bounds.Get()
                    bbox = {"min": list(values[:3]), "max": list(values[3:])}
                pairs.append({"bodies": [selected[i],selected[j]], "volume_mm3": volume, "bbox": bbox})
        return {**result, "pairs": pairs, "pairwise_volume_mm3": sum(pair["volume_mm3"] for pair in pairs)}
    if op == "accessibility_minimum_radius" and p["mode"] == "accessibility":
        direction = unit(p["direction"], "tool direction")
        diameter = number(p["tool_diameter"], "tool diameter", positive=True)
        selected = ids(p["wall_body_ids"], 2)
        if len(selected) != 2 or type(p["wall_face_ids"]) is not list or len(p["wall_face_ids"]) != 2:
            raise ValueError("accessibility requires two opposed planar wall faces")
        faces = [face_by_id(body(ident).raw, face) for ident,face in zip(selected,p["wall_face_ids"])]
        from OCP.GeomAbs import GeomAbs_Plane
        normals = []
        for face in faces:
            if BRepAdaptor_Surface(face).GetType() != GeomAbs_Plane:
                raise ValueError("accessibility currently requires planar parallel channel walls")
            u0,u1,v0,v1 = BRepTools.UVBounds_s(face)
            _, normal = normal_props(face, (u0+u1)/2, (v0+v1)/2)
            normals.append(normal)
            if abs(sum(a*b for a,b in zip(normal,direction))) > 1e-7:
                raise ValueError("channel walls must be parallel to the tool direction")
        if sum(a*b for a,b in zip(*normals)) > -1+1e-7:
            raise ValueError("select opposed channel walls")
        distance = BRepExtrema_DistShapeShape(*faces)
        if not distance.IsDone():
            raise ValueError("channel clearance calculation failed")
        gap = distance.Value()
        separation = [a-b for a,b in zip(xyz(distance.PointOnShape2(1)), xyz(distance.PointOnShape1(1)))]
        axial = sum(a*b for a,b in zip(separation,normals[0]))
        if math.sqrt(sum((a-axial*b)**2 for a,b in zip(separation,normals[0]))) > 1e-7:
            raise ValueError("channel wall patches must overlap laterally")
        return {**result, "mode": p["mode"], "clearance_mm": gap, "tool_diameter_mm": diameter, "accessible": gap >= diameter-1e-9, "clearance_points": [xyz(distance.PointOnShape1(1)), xyz(distance.PointOnShape2(1))]}
    target = body(p["body_id"])
    if op == "accessibility_minimum_radius":
        return {**result,**(native_visibility(target.raw,bodies,p) if p["mode"]=="visibility" else native_minimum_radius(target.raw,p))}
    if op == "section_analysis":
        normal = unit(p["normal"], "section normal")
        origin = vector(p["origin"], "section origin")
        plane = gp_Pln(gp_Pnt(*origin), gp_Dir(*normal))
        section = BRepAlgoAPI_Section(target.raw, plane)
        section.Build()
        if not section.IsDone():
            raise ValueError("section calculation failed")
        edges, wires = TopTools_HSequenceOfShape(), TopTools_HSequenceOfShape()
        for edge in subshapes(section.Shape(), TopAbs_EDGE):
            edges.Append(edge)
        ShapeAnalysis_FreeBounds.ConnectEdgesToWires_s(edges, 1e-7, False, wires)
        loops = []
        for i in range(1, wires.Length()+1):
            wire = wires.Value(i)
            curves = []
            for edge in subshapes(wire, TopAbs_EDGE):
                curve = BRepAdaptor_Curve(TopoDS.Edge_s(edge))
                curves.append([xyz(curve.Value(curve.FirstParameter()+(curve.LastParameter()-curve.FirstParameter())*j/32)) for j in range(33)])
            loops.append({"closed": wire.Closed(), "polylines": curves})
        lo, hi = target.bounding_box()
        span = 2*(math.dist(lo,hi)+math.dist(origin, [(a+b)/2 for a,b in zip(lo,hi)])+1)
        common = BRepAlgoAPI_Common(target.raw, BRepBuilderAPI_MakeFace(plane, -span, span, -span, span).Face())
        common.Build()
        if not common.IsDone():
            raise ValueError("section area calculation failed")
        perimeter = GProp_GProps()
        BRepGProp.LinearProperties_s(section.Shape(), perimeter)
        return {**result, "area_mm2": mass(common.Shape(), True).Mass(), "perimeter_mm": perimeter.Mass(), "loops": loops}
    if op == "curvature_comb_map" and p["mode"] == "comb":
        edges = []
        for edge in subshapes(target.raw, TopAbs_EDGE):
            if not any(edge.IsSame(old) for old in edges):
                edges.append(edge)
        ident = p["edge_id"]
        if not 0 <= ident < len(edges):
            raise ValueError("stale edge reference")
        curve = BRepAdaptor_Curve(TopoDS.Edge_s(edges[ident]))
        lo, hi = curve.FirstParameter(), curve.LastParameter()
        if hi-lo <= 1e-12 or BRep_Tool.Degenerated_s(TopoDS.Edge_s(edges[ident])):
            raise ValueError("degenerate curve")
        samples = []
        for i in range(33):
            t = lo+(hi-lo)*(32-i if p["reverse"] else i)/32
            prop = BRepLProp_CLProps(curve, t, 2, 1e-9)
            if not prop.IsTangentDefined():
                raise ValueError("degenerate curve has no tangent")
            curvature = prop.Curvature()
            point = xyz(curve.Value(t))
            normal = gp_Dir(1,0,0)
            if curvature > 1e-12:
                prop.Normal(normal)
            samples.append({"point": point, "curvature_per_mm": curvature, "polyline": [point, [x+10*curvature*n for x,n in zip(point,xyz(normal))]]})
        return {**result, "mode": "comb", "samples": samples}
    mesh = meshes[p["body_id"]]
    face_ids = range(len(subshapes(target.raw, TopAbs_FACE))) if op == "draft_analysis" else [p["face_id"]]
    direction = unit(p["direction"], "pull direction") if op == "draft_analysis" else None
    view = unit(p["view_direction"], "view direction") if op == "environment_map_isocurve_zebra" else None
    maps, polylines = [], []
    for ident in face_ids:
        face = face_by_id(target.raw, ident)
        surface = BRep_Tool.Surface_s(face)
        projection = ShapeAnalysis_Surface(surface)
        vertex_ids = sorted({index for t,face_id in enumerate(mesh["tri_face_ids"]) if face_id == ident for index in mesh["indices"][3*t:3*t+3]})
        values, rgb = [], []
        for index in vertex_ids:
            point = gp_Pnt(*mesh["positions"][3*index:3*index+3])
            uv = projection.ValueOfUV(point, 1e-7)
            prop, normal = normal_props(face, uv.X(), uv.Y())
            if op == "draft_analysis":
                values.append(math.degrees(math.asin(max(-1, min(1, sum(a*b for a,b in zip(normal,direction)))))))
            elif op == "environment_map_isocurve_zebra":
                dot = sum(a*b for a,b in zip(normal,view))
                reflected = [2*dot*n-v for n,v in zip(normal,view)]
                values.append(0.5+0.5*math.sin(12*math.atan2(reflected[0],reflected[1])))
                rgb.append([(x+1)/2 for x in reflected])
            else:
                if not prop.IsCurvatureDefined():
                    raise ValueError("surface curvature is undefined")
                curvature = max(abs(prop.MaxCurvature()), abs(prop.MinCurvature()))
                values.append(curvature)
        if not values:
            raise ValueError("analysis target has no surface samples")
        item = {"face_id": ident, "vertex_indices": vertex_ids, "values": values}
        if rgb:
            item["rgb"] = rgb
        if op == "draft_analysis":
            angle = sum(values)/len(values)
            item.update(angle_deg=angle, classification="positive" if angle > 1e-6 else "negative" if angle < -1e-6 else "neutral")
        maps.append(item)
        if op == "environment_map_isocurve_zebra" and p["mode"] == "isocurve":
            from OCP.BRepClass import BRepClass_FaceClassifier
            from OCP.TopAbs import TopAbs_IN, TopAbs_ON
            from OCP.gp import gp_Pnt2d
            u0,u1,v0,v1 = BRepTools.UVBounds_s(face)
            for axis in (0,1):
                for line in range(1,9):
                    segment = []
                    for sample in range(65):
                        u,v = (u0+(u1-u0)*line/9, v0+(v1-v0)*sample/64) if axis == 0 else (u0+(u1-u0)*sample/64, v0+(v1-v0)*line/9)
                        if BRepClass_FaceClassifier(face, gp_Pnt2d(u,v), 1e-7).State() in (TopAbs_IN,TopAbs_ON):
                            segment.append(xyz(BRepAdaptor_Surface(face).Value(u,v)))
                        else:
                            if len(segment) > 1:
                                polylines.append(segment)
                            segment = []
                    if len(segment) > 1:
                        polylines.append(segment)
    return {**result, "mode": p.get("mode", "draft"), "body_id": p["body_id"], "scalar_maps": maps, "polylines": polylines}


def open_properties(shape):
    from OCP.BRep import BRep_Tool
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.ShapeAnalysis import ShapeAnalysis_FreeBounds
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_WIRE
    from OCP.TopoDS import TopoDS

    area, length = GProp_GProps(), GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, area, 1e-10)
    BRepGProp.LinearProperties_s(shape, length)
    boundaries = ShapeAnalysis_FreeBounds(shape, False, False)
    closed, opened = boundaries.GetClosedWires(), boundaries.GetOpenWires()
    free_length = 0.0
    free_edges = 0
    for boundary in (closed, opened):
        props = GProp_GProps()
        BRepGProp.LinearProperties_s(boundary, props)
        free_length += props.Mass()
        free_edges += len(subshapes(boundary, TopAbs_EDGE))
    seams = []
    for raw in subshapes(shape, TopAbs_FACE):
        face = TopoDS.Face_s(raw)
        for edge in subshapes(face, TopAbs_EDGE):
            if BRep_Tool.IsClosed_s(TopoDS.Edge_s(edge), face) and not any(edge.IsSame(old) for old in seams):
                seams.append(edge)
    return {"area_mm2": area.Mass(), "length_mm": length.Mass(), "free_boundary_length_mm": free_length,
            "free_boundary_count": len(subshapes(closed, TopAbs_WIRE)) + len(subshapes(opened, TopAbs_WIRE)),
            "free_edge_count": free_edges, "periodic_seams": len(seams)}


def validate_open_result(shape, kind):
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID

    if shape.IsNull() or not BRepCheck_Analyzer(shape).IsValid() or subshapes(shape, TopAbs_SOLID):
        raise ValueError("invalid open native result")
    props = open_properties(shape)
    if kind == "sheet":
        if shape.ShapeType() not in (TopAbs_FACE, TopAbs_SHELL):
            raise ValueError("sheet requires one connected native face or open shell")
        if props["area_mm2"] <= 1e-9 or props["free_edge_count"] == 0:
            raise ValueError("sheet requires positive area and an open boundary")
    elif subshapes(shape, TopAbs_FACE) or props["length_mm"] <= 1e-9:
        raise ValueError("projected curve requires positive length and no faces")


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
        if value is None and spec.get("optional"):
            continue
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
    if body.kind != "solid":
        raise ValueError(f"solid reference required; received {body.kind}")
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


def circle_wire(radius, center=(0, 0, 0), normal=(0, 0, 1)):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire
    from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Pnt

    circle = gp_Circ(gp_Ax2(gp_Pnt(*center), gp_Dir(*normal)), number(radius, "radius", positive=True))
    return BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(circle).Edge()).Wire()


def line_wire(points):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon
    from OCP.gp import gp_Pnt

    if not isinstance(points, (list, tuple)) or len(points) < 2:
        raise ValueError("path needs at least two points")
    builder = BRepBuilderAPI_MakePolygon()
    for point in points:
        builder.Add(gp_Pnt(*vector(point, "path point")))
    if not builder.IsDone():
        raise ValueError("invalid path")
    return builder.Wire()


def pipe_shell(spine, profiles, *, auxiliary=None, support=None, scale=None):
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipeShell
    from OCP.Law import Law_Linear

    builder = BRepOffsetAPI_MakePipeShell(spine)
    builder.SetTolerance(1e-8, 1e-8, 1e-8)
    builder.SetMaxDegree(11)
    builder.SetMaxSegments(1000)
    if auxiliary is not None:
        builder.SetMode(auxiliary, True)
    elif support is not None:
        if not builder.SetMode(support):
            raise ValueError("guide surface does not support every spine edge")
    else:
        builder.SetMode(True)
    if scale is not None:
        law = Law_Linear()
        law.Set(0, 1, 1, scale)
        builder.SetLaw(profiles[0], law, False, True)
    else:
        for profile in profiles:
            builder.Add(profile, False, True)
    builder.Build()
    if not builder.IsDone() or not builder.MakeSolid():
        raise ValueError("pipe shell did not produce a closed solid")
    return builder.Shape()


def path_profile(spine, p):
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepTools import BRepTools_WireExplorer
    from OCP.gp import gp_Pnt, gp_Vec

    if p["profile_points"]:
        return section_wire({"points": p["profile_points"]})
    explorer = BRepTools_WireExplorer(spine)
    if not explorer.More():
        raise ValueError("empty spine")
    curve = BRepAdaptor_Curve(explorer.Current())
    point, tangent = gp_Pnt(), gp_Vec()
    curve.D1(curve.FirstParameter(), point, tangent)
    return circle_wire(p["radius"], (point.X(), point.Y(), point.Z()), (tangent.X(), tangent.Y(), tangent.Z()))


def surface_spine(p, bodies):
    from OCP.BRep import BRep_Tool
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepLib import BRepLib
    from OCP.Geom2d import Geom2d_Line
    from OCP.GProp import GProp_GProps
    from OCP.gp import gp_Dir2d, gp_Pnt2d

    source = bodies.get(p["guide_body_id"])
    if source is None or source.backend != "occt" or source.kind == "curve":
        raise ValueError("guide requires a retained native face")
    face = face_by_id(source.raw, p["guide_face_id"])
    surface = BRep_Tool.Surface_s(face)
    points = p["path_uv"]
    if not isinstance(points, list) or len(points) < 2:
        raise ValueError("guide path requires two or more UV points")
    points = [vector(point, "UV point", 2) for point in points]
    builder = BRepBuilderAPI_MakeWire()
    for a,b in zip(points, points[1:]):
        length = math.dist(a,b)
        if length < 1e-9:
            raise ValueError("zero length UV path segment")
        curve = Geom2d_Line(gp_Pnt2d(*a), gp_Dir2d(b[0]-a[0], b[1]-a[1]))
        builder.Add(BRepBuilderAPI_MakeEdge(curve, surface, 0, length).Edge())
    wire = builder.Wire()
    BRepLib.BuildCurves3d_s(wire)
    common = BRepAlgoAPI_Common(wire, face)
    original, retained = GProp_GProps(), GProp_GProps()
    BRepGProp.LinearProperties_s(wire, original)
    BRepGProp.LinearProperties_s(common.Shape(), retained)
    if not common.IsDone() or abs(original.Mass()-retained.Mass()) > max(1e-7, original.Mass()*1e-7):
        raise ValueError("guide path leaves the trimmed support face")
    return wire, face


def swept_feature(p, bodies):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
    from OCP.BRepLib import BRepLib
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.Geom import Geom_Plane
    from OCP.Geom2d import Geom2d_Line
    from OCP.GeomAbs import GeomAbs_Plane
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Ax2, gp_Ax3, gp_Circ, gp_Dir, gp_Dir2d, gp_Pnt, gp_Pnt2d, gp_Vec

    if p["source_mode"] == "solid":
        if p["path_mode"] != "line" or p["guide_mode"] != "none":
            raise ValueError("solid-source sweep supports straight translations without guides only")
        source = native_body(bodies, p["source_body_id"])
        validate_shape(source)
        result = source
        for raw in subshapes(source, TopAbs_FACE):
            face = TopoDS.Face_s(raw)
            surface = BRepAdaptor_Surface(face)
            if surface.GetType() != GeomAbs_Plane:
                raise ValueError("solid-source sweep currently requires planar source faces")
            outward_z = surface.Plane().Axis().Direction().Z() * (-1 if face.Orientation() == TopAbs_REVERSED else 1)
            if outward_z > 1e-9:
                result = boolean(result, BRepPrimAPI_MakePrism(face, gp_Vec(0, 0, p["length"])).Shape(), "union")
        return result
    if p["guide_mode"] == "surface" and p["guide_body_id"]:
        spine, support = surface_spine(p, bodies)
        return pipe_shell(spine, [path_profile(spine, p)], support=support)
    if p["path_mode"] == "polyline":
        if p["guide_mode"] != "none":
            raise ValueError("polyline paths use no guide or an explicit native guide surface")
        spine = line_wire(p["path_points"])
        return pipe_shell(spine, [path_profile(spine, p)])
    if p["profile_points"]:
        if p["path_mode"] != "line" or p["guide_mode"] != "none":
            raise ValueError("polygon profiles require a line/polyline or explicit native surface spine")
        spine = line_wire([[0,0,0], [0,0,p["length"]]])
        return pipe_shell(spine, [path_profile(spine, p)])
    if p["path_mode"] == "arc":
        if p["guide_mode"] != "none":
            raise ValueError("guided circular sweeps require a noncircular guide contract")
        if p["radius"] >= p["path_radius"]:
            raise ValueError("profile radius reaches the arc center: self-intersecting sweep")
        circle = gp_Circ(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), p["path_radius"])
        spine = BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(circle, 0, math.radians(p["angle_deg"])).Edge()).Wire()
        return pipe_shell(spine, [circle_wire(p["radius"], (p["path_radius"], 0, 0), (0, 1, 0))])
    length = p["length"]
    profile = circle_wire(p["radius"])
    if p["guide_mode"] == "surface":
        normal = vector(p["guide_normal"], "guide normal")
        if abs(normal[0]) > 1e-9 or abs(normal[2]) > 1e-9 or abs(normal[1]) < 1e-9:
            raise ValueError("guide surface must be the y=0 plane containing the spine")
        surface = Geom_Plane(gp_Ax3(gp_Pnt(0, 0, 0), gp_Dir(0, -1, 0), gp_Dir(1, 0, 0)))
        curve = Geom2d_Line(gp_Pnt2d(0, 0), gp_Dir2d(0, 1))
        spine = BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(curve, surface, 0, length).Edge()).Wire()
        BRepLib.BuildCurves3d_s(spine)
        support = BRepBuilderAPI_MakeFace(surface, 1e-8).Face()
        return pipe_shell(spine, [profile], support=support)
    spine = line_wire([[0, 0, 0], [0, 0, length]])
    if p["guide_mode"] == "rail":
        rail = p["rail"]
        expected = [(p["radius"], 0, 0), (p["end_radius"], 0, length)]
        if not isinstance(rail, list) or len(rail) != 2 or any(
                abs(a-b) > 1e-7 for point, target in zip(rail, expected)
                for a, b in zip(vector(point, "rail point"), target)):
            raise ValueError("guide rail must meet the start/end profile on the y=0 guide plane")
        return pipe_shell(spine, [profile], auxiliary=line_wire(rail), scale=p["end_radius"] / p["radius"])
    return pipe_shell(spine, [profile])


def section_wire(section, closed=True):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.BRepCheck import BRepCheck_Analyzer

    if not isinstance(section, dict):
        raise ValueError("section must be an object")
    if "points" in section:
        points = [vector(point, "section point") for point in section["points"]]
        if closed and (len(points) < 4 or math.dist(points[0], points[-1]) > 1e-8):
            raise ValueError("solid loft sections must be explicitly closed")
        wire = line_wire(points)
        if closed:
            face = BRepBuilderAPI_MakeFace(wire, True)
            if not face.IsDone() or not BRepCheck_Analyzer(face.Face()).IsValid():
                raise ValueError("solid section must be a valid planar closed wire")
        return wire
    center = section.get("center", [0, 0, section.get("z", 0)])
    normal = section.get("normal", [0, 0, 1])
    return circle_wire(number(section.get("radius"), "section radius", positive=True), vector(center, "section center"), vector(normal, "section normal"))


def general_sections(sections, solid):
    from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections

    if not isinstance(sections, list) or len(sections) < 2:
        raise ValueError("loft requires at least two sections")
    builder = BRepOffsetAPI_ThruSections(solid, True, 1e-8)
    builder.CheckCompatibility(True)
    for section in sections:
        builder.AddWire(section_wire(section, closed=solid))
    builder.Build()
    if not builder.IsDone():
        raise ValueError("general section loft failed")
    return builder.Shape()


def loft_feature(p, bodies):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire
    from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
    from OCP.GeomAbs import GeomAbs_C0
    from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Pnt

    sections = p["sections"]
    if not isinstance(sections, list) or len(sections) < 2 or any(not isinstance(s, dict) for s in sections):
        raise ValueError("loft needs at least two section definitions")
    ids = [s.get("id") for s in sections]
    if any(not isinstance(ident, str) or not ident for ident in ids) or len(set(ids)) != len(ids):
        raise ValueError("sections need unique IDs")
    refs = p["section_ids"]
    if refs:
        if not isinstance(refs, list) or len(set(refs)) != len(refs) or any(ident not in ids for ident in refs):
            raise ValueError("deleted or duplicate loft section reference")
        sections = [sections[ids.index(ident)] for ident in refs]
    if len(sections) < 2:
        raise ValueError("loft needs two or more sections")
    if any(any(key in section for key in ("points", "center", "normal")) for section in sections):
        if p["mode"] != "g0":
            raise ValueError("general sections currently support G0; adjacent-face G1/G2 and guided/closed modes require the circular contract")
        return general_sections(sections, True)
    radii = [number(s.get("radius"), "section radius", positive=True) for s in sections]
    mode = p["mode"]
    if mode == "closed":
        angles = [number(s.get("angle_deg"), "closed section angle", minimum=0) for s in sections]
        if len(sections) < 3 or angles[0] != 0 or angles[-1] >= 360 or any(a >= b for a, b in zip(angles, angles[1:])):
            raise ValueError("closed loft needs at least three cyclic sections with increasing angles in [0,360)")
        radius = p["loop_radius"]
        if max(radii) >= radius:
            raise ValueError("closed loft profiles intersect the centerline axis")
        spine = BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), radius)).Edge()).Wire()
        profiles = []
        for angle, section_radius in zip(angles, radii):
            theta = math.radians(angle)
            profiles.append(circle_wire(section_radius, (radius*math.cos(theta), radius*math.sin(theta), 0), (-math.sin(theta), math.cos(theta), 0)))
        return pipe_shell(spine, profiles)
    heights = [number(s.get("z"), "section height") for s in sections]
    if any(a >= b for a, b in zip(heights, heights[1:])):
        raise ValueError("loft sections must have strictly increasing heights")
    if mode in ("g1", "g2"):
        return constrained_circular_loft(p, bodies, heights, radii)
    profiles = [circle_wire(radius, (0, 0, height)) for radius, height in zip(radii, heights)]
    if mode in ("rails", "centerline"):
        centers = [(0, 0, z) for z in heights]
        auxiliary = None
        if mode == "centerline":
            if not isinstance(p["centerline"], list) or len(p["centerline"]) != len(centers) or any(
                    abs(a-b) > 1e-7 for point, target in zip(p["centerline"], centers)
                    for a,b in zip(vector(point, "centerline point"), target)):
                raise ValueError("centerline must pass through every circular section center")
            centers = p["centerline"]
        else:
            rails = p["rails"]
            if not isinstance(rails, list) or len(rails) != 2:
                raise ValueError("circular loft needs two opposite rails")
            for sign, rail in zip((1, -1), rails):
                if not isinstance(rail, list) or len(rail) != len(sections) or any(
                        abs(a-b) > 1e-7 for point, r, z in zip(rail, radii, heights)
                        for a,b in zip(vector(point, "rail point"), (sign*r, 0, z))):
                    raise ValueError("rails must meet all circular sections on opposite sides")
            auxiliary = line_wire(rails[0])
        return pipe_shell(line_wire(centers), profiles, auxiliary=auxiliary)
    builder = BRepOffsetAPI_ThruSections(True, True, 1e-8)
    builder.SetContinuity(GeomAbs_C0)
    for profile in profiles:
        builder.AddWire(profile)
    builder.Build()
    if not builder.IsDone():
        raise ValueError("loft failed")
    return builder.Shape()


def constrained_circular_loft(p, bodies, heights, radii):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
    from OCP.BRepLib import BRepLib
    from OCP.Geom import Geom_BSplineSurface, Geom_Circle, Geom_TrimmedCurve
    from OCP.GeomAbs import GeomAbs_Cylinder
    from OCP.GeomConvert import GeomConvert
    from OCP.GeomFill import GeomFill_Profiler
    from OCP.TColgp import TColgp_Array2OfPnt
    from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal, TColStd_Array2OfReal
    from OCP.TopAbs import TopAbs_SHELL
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Pnt, gp_Vec

    if len(heights) != 2 or not p["support_body_id"]:
        raise ValueError("G1/G2 loft requires two circular sections and an adjacent cylindrical support face")
    support = BRepAdaptor_Surface(face_by_id(native_body(bodies, p["support_body_id"]), p["support_face_id"]))
    from OCP.GeomAbs import GeomAbs_Plane
    if support.GetType() == GeomAbs_Plane:
        raise ValueError("planar face cannot satisfy the circular boundary contract")
    derivatives = []
    for index in range(33):
        u = support.FirstUParameter()+(support.LastUParameter()-support.FirstUParameter())*index/32
        point = gp_Pnt()
        du,dv,duu,dvv,duv = (gp_Vec() for _ in range(5))
        support.D2(u,support.LastVParameter(),point,du,dv,duu,dvv,duv)
        radius = math.hypot(point.X(),point.Y())
        if abs(radius-radii[0]) > 1e-7 or abs(point.Z()-heights[0]) > 1e-7 or abs(dv.Z()) < 1e-9 or radius < 1e-9:
            raise ValueError("support must end at the first coaxial circular section with nonzero axial tangent")
        radial = gp_Vec(point.X()/radius,point.Y()/radius,0)
        tangent = gp_Vec(-radial.Y(),radial.X(),0)
        if abs(dv.Dot(tangent)) > 1e-7 or abs(du.Z()) > 1e-7:
            raise ValueError("support requires a revolution-surface meridian parameterization")
        slope = dv.Dot(radial)/dv.Z()
        second = (dvv.Dot(radial)*dv.Z()-dv.Dot(radial)*dvv.Z())/dv.Z()**3
        derivatives.append((slope,second))
    slope,second = derivatives[0]
    if any(abs(a-slope)>1e-7 or abs(b-second)>1e-7 for a,b in derivatives):
        raise ValueError("support boundary derivatives must be rotationally invariant")
    profiler = GeomFill_Profiler()
    for radius, z in zip(radii, heights):
        circle = Geom_Circle(gp_Circ(gp_Ax2(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1)), radius))
        curve = GeomConvert.CurveToBSplineCurve_s(Geom_TrimmedCurve(circle, 0, 2*math.pi))
        profiler.AddCurve(curve)
    profiler.Perform(1e-9)
    first, last = profiler.Curve(1), profiler.Curve(2)
    degree = 2 if p["mode"] == "g1" else 3
    poles = TColgp_Array2OfPnt(1, profiler.NbPoles(), 1, degree+1)
    weights = TColStd_Array2OfReal(1, profiler.NbPoles(), 1, degree+1)
    for i in range(1, profiler.NbPoles()+1):
        for j in range(degree+1):
            pole = last.Pole(i) if j == degree else first.Pole(i)
            height = heights[1]-heights[0]
            radius = radii[1] if j == degree else radii[0]+j*height*slope/degree
            if degree == 3 and j == 2:
                radius += height*height*second/6
            if radius <= 0:
                raise ValueError("constrained loft produces a nonpositive control radius")
            factor = radius/(radii[1] if j == degree else radii[0])
            poles.SetValue(i, j+1, gp_Pnt(pole.X()*factor, pole.Y()*factor, heights[0] + height*j/degree))
            weights.SetValue(i, j+1, first.Weight(i))
    uknots = TColStd_Array1OfReal(1, first.NbKnots())
    umults = TColStd_Array1OfInteger(1, first.NbKnots())
    for i in range(1, first.NbKnots()+1):
        uknots.SetValue(i, first.Knot(i))
        umults.SetValue(i, first.Multiplicity(i))
    vknots, vmults = TColStd_Array1OfReal(1, 2), TColStd_Array1OfInteger(1, 2)
    for i, value in enumerate((0, 1), 1):
        vknots.SetValue(i, value)
        vmults.SetValue(i, degree+1)
    surface = Geom_BSplineSurface(poles, weights, uknots, vknots, umults, vmults, first.Degree(), degree)
    sewing = BRepBuilderAPI_Sewing(1e-7)
    sewing.Add(BRepBuilderAPI_MakeFace(surface, 1e-8).Face())
    for radius, z in zip(radii, heights):
        sewing.Add(BRepBuilderAPI_MakeFace(circle_wire(radius, (0, 0, z))).Face())
    sewing.Perform()
    shells = subshapes(sewing.SewedShape(), TopAbs_SHELL)
    if len(shells) != 1:
        raise ValueError("constrained loft did not sew into one shell")
    solid = BRepBuilderAPI_MakeSolid(TopoDS.Shell_s(shells[0])).Solid()
    if not BRepLib.OrientClosedSolid_s(solid):
        raise ValueError("constrained loft is not closed")
    return solid


def coil_path(op, p):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire
    from OCP.BRepLib import BRepLib
    from OCP.Geom import Geom_CylindricalSurface
    from OCP.Geom2d import Geom2d_Line
    from OCP.GeomAPI import GeomAPI_Interpolate
    from OCP.TColgp import TColgp_HArray1OfPnt
    from OCP.gp import gp_Ax3, gp_Dir, gp_Dir2d, gp_Pnt, gp_Pnt2d

    turns, height, pitch = (p[key] for key in ("revolutions", "height", "pitch"))
    if op == "coil_revolution_height":
        pitch = height / turns
    elif op == "coil_revolution_pitch":
        height = turns * pitch
    elif op == "coil_height_pitch":
        turns = height / pitch
    if turns > 32:
        raise ValueError("coil is limited to 32 turns per feature")
    if p["wire_radius"] >= p["radius"] or 2*p["wire_radius"] >= pitch:
        raise ValueError("coil wire overlaps adjacent turns or the axis")
    if op == "coil_spiral":
        count = max(32, math.ceil(turns * 128))
        points = TColgp_HArray1OfPnt(1, count + 1)
        for index in range(count + 1):
            fraction = index / count
            angle = 2*math.pi*turns*fraction
            radius = p["radius"] + pitch*turns*fraction
            points.SetValue(index+1, gp_Pnt(radius*math.cos(angle), radius*math.sin(angle), 0))
        interpolator = GeomAPI_Interpolate(points, False, 1e-8)
        interpolator.Perform()
        if not interpolator.IsDone():
            raise ValueError("spiral interpolation failed")
        curve = interpolator.Curve()
        edge = BRepBuilderAPI_MakeEdge(curve).Edge()
        height = 0
    else:
        surface = Geom_CylindricalSurface(gp_Ax3(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), p["radius"])
        curve = Geom2d_Line(gp_Pnt2d(0, 0), gp_Dir2d(2*math.pi, pitch))
        edge = BRepBuilderAPI_MakeEdge(curve, surface, 0, turns*math.hypot(2*math.pi, pitch)).Edge()
        BRepLib.BuildCurves3d_s(edge, 1e-8)
    return BRepBuilderAPI_MakeWire(edge).Wire(), {"revolutions": turns, "height": height, "pitch": pitch}


def coil_feature(op, p):
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Pnt, gp_Vec

    spine, _ = coil_path(op, p)
    curve = BRepAdaptor_Curve(TopoDS.Edge_s(subshapes(spine, TopAbs_EDGE)[0]))
    point, tangent = gp_Pnt(), gp_Vec()
    curve.D1(curve.FirstParameter(), point, tangent)
    return pipe_shell(spine, [circle_wire(p["wire_radius"], (point.X(), point.Y(), point.Z()), (tangent.X(), tangent.Y(), tangent.Z()))])


def boundary_cell(planes):
    import itertools

    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
    from OCP.BRepLib import BRepLib
    from OCP.TopAbs import TopAbs_SHELL
    from OCP.TopoDS import TopoDS

    def dot(a, b):
        return sum(x*y for x,y in zip(a,b))

    def cross(a, b):
        return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])

    if not isinstance(planes, list) or not 4 <= len(planes) <= 32:
        raise ValueError("boundary cell requires 4..32 outward planes")
    constraints = []
    for plane in planes:
        if not isinstance(plane, list) or len(plane) != 2:
            raise ValueError("boundary plane needs a point and outward normal")
        point, normal = vector(plane[0], "plane point"), vector(plane[1], "plane normal")
        length = math.sqrt(dot(normal, normal))
        if length < 1e-12:
            raise ValueError("zero boundary normal")
        normal = tuple(x/length for x in normal)
        constraints.append((normal, dot(point, normal)))
    vertices = []
    for (a, da), (b, db), (c, dc) in itertools.combinations(constraints, 3):
        determinant = dot(a, cross(b, c))
        if abs(determinant) < 1e-10:
            continue
        point = tuple((da*x+db*y+dc*z)/determinant for x,y,z in zip(cross(b,c), cross(c,a), cross(a,b)))
        if all(dot(n, point) <= d+1e-7 for n,d in constraints) and not any(math.dist(point, old) < 1e-7 for old in vertices):
            vertices.append(point)
    if len(vertices) < 4:
        raise ValueError("boundary planes do not enclose a finite cell")
    sewing = BRepBuilderAPI_Sewing(1e-7)
    for normal, distance in constraints:
        points = [point for point in vertices if abs(dot(normal, point)-distance) < 1e-7]
        if len(points) < 3:
            raise ValueError("missing or redundant boundary face")
        center = tuple(sum(p[i] for p in points)/len(points) for i in range(3))
        axis = (1,0,0) if abs(normal[0]) < .9 else (0,1,0)
        u = cross(normal, axis)
        v = cross(normal, u)
        points.sort(key=lambda p: math.atan2(dot(tuple(x-y for x,y in zip(p,center)),v), dot(tuple(x-y for x,y in zip(p,center)),u)))
        sewing.Add(polygon_face(points))
    sewing.Perform()
    shells = subshapes(sewing.SewedShape(), TopAbs_SHELL)
    if len(shells) != 1:
        raise ValueError("boundary faces do not form one shell")
    solid = BRepBuilderAPI_MakeSolid(TopoDS.Shell_s(shells[0])).Solid()
    if not BRepLib.OrientClosedSolid_s(solid):
        raise ValueError("boundary shell is not closed")
    validate_shape(solid)
    return solid


def replace_target_face(p, shape, bodies):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Splitter
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.Bnd import Bnd_Box
    from OCP.GeomAbs import GeomAbs_Plane
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_IN, TopAbs_REVERSED, TopAbs_SOLID
    from OCP.TopTools import TopTools_ListOfShape
    from OCP.gp import gp_Pnt, gp_Vec

    target = bodies.get(p["replacement_body_id"])
    if target is None or target.backend != "occt" or target.kind == "curve":
        raise ValueError("replacement requires a retained native face")
    replacement = face_by_id(target.raw, p["replacement_face_id"])
    source = face_by_id(shape, p["face_id"])
    surface = BRepAdaptor_Surface(source)
    if surface.GetType() != GeomAbs_Plane:
        raise ValueError("target-face replacement currently requires a planar source face")
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, props)
    witness = gp_Pnt(*vector(p["replacement_keep_point"], "interior witness")) if p["replacement_keep_point"] else props.CentreOfMass()
    if BRepClass3d_SolidClassifier(shape, witness, 1e-8).State() != TopAbs_IN:
        raise ValueError("replacement witness must be strictly inside the original solid")
    plane = surface.Plane()
    normal = gp_Vec(plane.Axis().Direction())
    if source.Orientation() == TopAbs_REVERSED:
        normal.Reverse()
    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(replacement, bounds, False, False)
    values = bounds.Get()
    reach = max(gp_Vec(plane.Location(), gp_Pnt(x,y,z)).Dot(normal)
                for x in (values[0],values[3]) for y in (values[1],values[4]) for z in (values[2],values[5]))
    reach = max(0,reach) + max(1,math.dist(values[:3],values[3:]))
    extended = boolean(shape, BRepPrimAPI_MakePrism(source, normal.Multiplied(reach)).Shape(), "union")
    args, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    args.Append(extended); tools.Append(replacement)
    splitter = BRepAlgoAPI_Splitter()
    splitter.SetArguments(args); splitter.SetTools(tools); splitter.Build()
    if not splitter.IsDone():
        raise ValueError("replacement face split failed")
    cells = subshapes(splitter.Shape(), TopAbs_SOLID)
    chosen = [cell for cell in cells if BRepClass3d_SolidClassifier(cell, witness, 1e-8).State() == TopAbs_IN]
    if len(cells) < 2 or len(chosen) != 1:
        raise ValueError("replacement face must separate a unique solid cell containing the witness")
    validate_shape(chosen[0])
    return chosen[0]


def modify(op, p, shape, edges=(), bodies=None):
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
    if op == "remove_faces":
        return open_remove_faces(p, shape)
    if op == "draft_parting_line":
        return parting_draft(p, shape)
    if op == "silhouette_split":
        return native_silhouette_parts(p,shape,bodies or {}) if p.get("source_body_id") else silhouette_parts(p, shape)
    if op == "replace_face":
        if p.get("replacement_body_id"):
            return replace_target_face(p, shape, bodies or {})
        face = face_by_id(shape, p["face_id"])
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() != GeomAbs_Plane:
            raise ValueError("replace face currently requires parallel planar replacement")
        plane = surface.Plane()
        normal = gp_Dir(*vector(p["replacement_normal"], "replacement normal"))
        if abs(normal.Dot(plane.Axis().Direction())) < 1-1e-8:
            raise ValueError("replacement plane cannot heal the adjacent faces in parallel-plane mode")
        point = gp_Pnt(*vector(p["replacement_origin"], "replacement origin"))
        distance = gp_Vec(plane.Location(), point).Dot(gp_Vec(plane.Axis().Direction()))
        distance *= -1 if face.Orientation() == TopAbs_REVERSED else 1
        return modify("offset_face", {"face_id": p["face_id"], "distance": distance}, shape)
    if op in ("rib", "web", "emboss"):
        return attached_feature(op, p, shape)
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


def attached_feature(op, p, host):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    if op == "emboss":
        feature = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*vector(p["center"], "center")), gp_Dir(0, 0, 1)), p["radius"], p["height"]).Shape()
    else:
        center = vector(p["center"], "center")
        direction = vector(p["direction"], "direction")
        length = math.hypot(direction[0], direction[1])
        if length < 1e-12 or abs(direction[2]) > 1e-9:
            raise ValueError("rib/web centerline must have a nonzero XY direction")
        dx, dy = direction[0]/length, direction[1]/length
        points = [(center[0] + dx*x-dy*y, center[1] + dy*x+dx*y, center[2])
                  for x,y in [(-p["length"]/2, -p["thickness"]/2), (p["length"]/2, -p["thickness"]/2),
                              (p["length"]/2, p["thickness"]/2), (-p["length"]/2, p["thickness"]/2)]]
        feature = prism(points, p["height"], (0, 0, 1))
    result = boolean(host, feature, "union")
    if len(subshapes(result, TopAbs_SOLID)) != 1:
        raise ValueError(f"{op} must connect the host into one solid; detached features are refused")
    return result


def path_metrics(op, params):
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopoDS import TopoDS

    p = {name: copy.deepcopy(spec["default"]) for name, spec in SCHEMAS[op]["params"].items()}
    p.update(params)
    validate_params(op, p)
    spine, derived = coil_path(op, p)
    edge = TopoDS.Edge_s(subshapes(spine, TopAbs_EDGE)[0])
    curve = BRepAdaptor_Curve(edge)
    a, b = curve.Value(curve.FirstParameter()), curve.Value(curve.LastParameter())
    props = GProp_GProps()
    BRepGProp.LinearProperties_s(spine, props)
    return {**derived, "start": [a.X(), a.Y(), a.Z()], "end": [b.X(), b.Y(), b.Z()], "length": props.Mass()}


def curve_source(p, bodies):
    ident = p.get("source_curve_id")
    if ident:
        source = bodies.get(ident)
        if source is None or source.kind != "curve" or source.backend != "occt":
            raise ValueError("source requires a retained native curve reference")
        return source.raw
    return line_wire(p["points"])


def filling_patch(p, bodies):
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeFilling
    from OCP.GeomAbs import GeomAbs_C0
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Pnt

    ids = p["boundary_curve_ids"]
    if not isinstance(ids, list):
        raise ValueError("boundary curve references must be a list")
    edges = []
    if ids:
        for ident in ids:
            source = bodies.get(ident)
            if source is None or source.backend != "occt" or source.kind != "curve":
                raise ValueError("patch requires retained native boundary curves")
            edges.extend(TopoDS.Edge_s(edge) for edge in subshapes(source.raw, TopAbs_EDGE))
    else:
        if not isinstance(p["edges"], list) or len(p["edges"]) < 3:
            raise ValueError("patch requires a closed boundary")
        for pair in p["edges"]:
            if not isinstance(pair, list) or len(pair) != 2:
                raise ValueError("each boundary edge requires two endpoints")
            a,b = [vector(point, "boundary point") for point in pair]
            if math.dist(a,b) < 1e-9:
                raise ValueError("zero length patch boundary")
            edges.append(BRepBuilderAPI_MakeEdge(gp_Pnt(*a), gp_Pnt(*b)).Edge())
    if not edges:
        raise ValueError("empty patch boundary")
    builder = BRepBuilderAPI_MakeWire()
    for edge,next_edge in zip(edges, edges[1:]+edges[:1]):
        end = BRep_Tool.Pnt_s(TopExp.LastVertex_s(edge, True))
        start = BRep_Tool.Pnt_s(TopExp.FirstVertex_s(next_edge, True))
        if end.Distance(start) > 1e-8:
            raise ValueError("patch boundary is not an ordered closed loop")
        builder.Add(edge)
    wire = builder.Wire()
    face = BRepBuilderAPI_MakeFace(wire, True)
    if face.IsDone():
        if not BRepCheck_Analyzer(face.Face()).IsValid():
            raise ValueError("patch boundary is self-intersecting or invalid")
        return face.Face()
    filling = BRepOffsetAPI_MakeFilling(Tol2d=1e-8, Tol3d=1e-8)
    for edge in subshapes(wire, TopAbs_EDGE):
        filling.Add(TopoDS.Edge_s(edge), GeomAbs_C0, True)
    filling.Build()
    if not filling.IsDone():
        raise ValueError("nonplanar boundary filling failed")
    return filling.Shape()


def surface_feature(op, p, bodies):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire, BRepBuilderAPI_Sewing, BRepBuilderAPI_Transform
    from OCP.BRepFill import BRepFill
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipeShell, BRepOffsetAPI_ThruSections
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism, BRepPrimAPI_MakeRevol
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Ax1, gp_Ax2, gp_Circ, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

    if op in ("surface_extrude", "ruled_surface"):
        source = curve_source(p, bodies)
        if op == "ruled_surface" and p["second_points"]:
            first = subshapes(source, TopAbs_EDGE)
            second = subshapes(line_wire(p["second_points"]), TopAbs_EDGE)
            if len(first) != len(second):
                raise ValueError("ruled boundaries require corresponding edge counts")
            faces = [BRepFill.Face_s(TopoDS.Edge_s(a), TopoDS.Edge_s(b)) for a,b in zip(first,second)]
            if len(faces) == 1:
                return faces[0]
            sewing = BRepBuilderAPI_Sewing(1e-7)
            for face in faces:
                sewing.Add(face)
            sewing.Perform()
            return sewing.SewedShape()
        vec = gp_Vec(*vector(p["vector"], "extrusion vector"))
        if vec.Magnitude() < 1e-9:
            raise ValueError("zero extrusion/ruling vector")
        if op == "surface_extrude":
            return BRepPrimAPI_MakePrism(source, vec).Shape()
        transform = gp_Trsf()
        transform.SetTranslation(vec)
        faces = []
        for raw in subshapes(source, TopAbs_EDGE):
            edge = TopoDS.Edge_s(raw)
            other = TopoDS.Edge_s(BRepBuilderAPI_Transform(edge, transform, True).Shape())
            faces.append(BRepFill.Face_s(edge, other))
        if len(faces) == 1:
            return faces[0]
        sewing = BRepBuilderAPI_Sewing(1e-7)
        for face in faces:
            sewing.Add(face)
        sewing.Perform()
        return sewing.SewedShape()
    if op == "surface_revolve":
        axis = gp_Ax1(gp_Pnt(*vector(p["axis_origin"], "axis origin")), gp_Dir(*vector(p["axis_direction"], "axis direction")))
        return BRepPrimAPI_MakeRevol(curve_source(p, bodies), axis, math.radians(p["angle_deg"])).Shape()
    if op == "surface_sweep":
        if p["path_points"]:
            if not p["profile_points"]:
                raise ValueError("explicit surface path requires an open profile")
            path = line_wire(p["path_points"])
            profile = line_wire(p["profile_points"])
            builder = BRepOffsetAPI_MakePipeShell(path)
            builder.SetMode(True)
            builder.Add(profile, False, True)
            builder.Build()
            if not builder.IsDone():
                raise ValueError("general open-profile surface sweep failed")
            return builder.Shape()
        if p["profile_points"]:
            raise ValueError("explicit open profile requires an explicit path")
        radius = p["path_radius"]
        path = BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(gp_Pnt(), gp_Dir(0, 0, 1)), radius), 0, math.radians(p["angle_deg"])).Edge()).Wire()
        builder = BRepOffsetAPI_MakePipeShell(path)
        builder.SetMode(True)
        builder.Add(line_wire([[radius, 0, 0], [radius, 0, p["height"]]]))
        builder.Build()
        if not builder.IsDone():
            raise ValueError("open-profile surface sweep failed")
        return builder.Shape()
    if op == "surface_loft":
        sections = p["sections"]
        if not isinstance(sections, list) or len(sections) < 2:
            raise ValueError("surface loft requires at least two sections")
        if any(any(key in section for key in ("points", "center", "normal")) for section in sections):
            return general_sections(sections, False)
        heights = [number(s.get("z"), "section height") for s in sections]
        if any(a >= b for a,b in zip(heights, heights[1:])):
            raise ValueError("surface loft sections must have increasing heights")
        builder = BRepOffsetAPI_ThruSections(False, True, 1e-8)
        for section, height in zip(sections, heights):
            builder.AddWire(circle_wire(number(section.get("radius"), "section radius", positive=True), (0, 0, height)))
        builder.Build()
        if not builder.IsDone():
            raise ValueError("surface loft failed")
        return builder.Shape()
    return filling_patch(p, bodies)


def project_curves(p, bodies):
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepProj import BRepProj_Projection
    from OCP.GProp import GProp_GProps
    from OCP.gp import gp_Dir

    target = bodies.get(p["target_body_id"])
    if target is None or target.backend != "occt" or target.kind == "curve":
        raise ValueError("projection target requires an existing native face")
    source = line_wire(p["points"])
    direction = gp_Dir(*vector(p["direction"], "projection direction"))
    builder = BRepProj_Projection(source, face_by_id(target.raw, p["face_id"]), direction)
    if not builder.IsDone():
        raise ValueError("projection has no intersection with the target face")
    props = GProp_GProps()
    BRepGProp.LinearProperties_s(source, props)
    origin = props.CentreOfMass()
    candidates = []
    while builder.More():
        wire = builder.Current()
        BRepGProp.LinearProperties_s(wire, props)
        center = props.CentreOfMass()
        distance = sum((a-b)*c for a,b,c in zip((center.X(),center.Y(),center.Z()), (origin.X(),origin.Y(),origin.Z()), (direction.X(),direction.Y(),direction.Z())))
        if distance >= -1e-8:
            candidates.append((distance, wire))
        builder.Next()
    if not candidates:
        raise ValueError("projection has no forward intersection with the target face")
    return min(candidates, key=lambda item: item[0])[1]


def open_remove_faces(p, shape):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Sewing
    from OCP.TopAbs import TopAbs_FACE

    faces = subshapes(shape, TopAbs_FACE)
    ids = p["face_ids"]
    if not isinstance(ids, list) or not ids or len(set(ids)) != len(ids) or any(type(i) is not int or not 0 <= i < len(faces) for i in ids):
        raise ValueError("select existing, distinct faces to remove")
    if p["require_solid"]:
        raise ValueError("cannot maintain a closed solid after removing faces without healing faces")
    sewing = BRepBuilderAPI_Sewing(1e-7)
    for i, face in enumerate(faces):
        if i not in ids:
            sewing.Add(face)
    sewing.Perform()
    return sewing.SewedShape()


def polyline_parting_draft(p, shape):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Splitter
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepOffsetAPI import BRepOffsetAPI_DraftAngle
    from OCP.GeomAbs import GeomAbs_Plane
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
    from OCP.TopTools import TopTools_ListOfShape
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt, gp_Vec

    points = [vector(point,"parting point") for point in p["parting_points"]]
    if len(points)<4 or math.dist(points[0],points[-1])>1e-8:
        raise ValueError("parting polyline must be explicitly closed")
    segments = [list(pair) for pair in zip(points,points[1:])]
    patch = filling_patch({"edges":segments,"boundary_curve_ids":[]}, {})
    args,tools=TopTools_ListOfShape(),TopTools_ListOfShape()
    args.Append(shape);tools.Append(patch)
    split=BRepAlgoAPI_Splitter();split.SetArguments(args);split.SetTools(tools);split.Build()
    halves=subshapes(split.Shape(),TopAbs_SOLID)
    if not split.IsDone() or len(halves)!=2:
        raise ValueError("parting loop must separate two solid cells")
    axis=gp_Vec(gp_Dir(*vector(p["plane_normal"],"pull direction")))
    drafted=[]
    for half in halves:
        builder=BRepOffsetAPI_DraftAngle(half)
        count=0
        for raw in subshapes(half, TopAbs_FACE):
            face=TopoDS.Face_s(raw);surface=BRepAdaptor_Surface(face)
            if surface.GetType()!=GeomAbs_Plane:continue
            plane=surface.Plane();normal=gp_Vec(plane.Axis().Direction())
            if abs(normal.Dot(axis))>1e-7:continue
            matching=[(a,b) for a,b in segments if plane.Distance(gp_Pnt(*a))<1e-7 and plane.Distance(gp_Pnt(*b))<1e-7]
            if len(matching)!=1:raise ValueError("each planar side requires one unambiguous parting segment")
            a,b=matching[0];edge=gp_Vec(gp_Pnt(*a),gp_Pnt(*b))
            neutral=edge.Crossed(normal)
            if abs(neutral.Dot(axis))<1e-9:raise ValueError("parting segment cannot be parallel to pull direction")
            props=GProp_GProps();BRepGProp.SurfaceProperties_s(face,props)
            sign=1 if gp_Vec(gp_Pnt(*a),props.CentreOfMass()).Dot(neutral)/neutral.Dot(axis)>0 else -1
            builder.Add(face,gp_Dir(axis.Multiplied(sign)),-math.radians(p["angle_deg"]),gp_Pln(gp_Pnt(*a),gp_Dir(neutral)))
            if not builder.AddDone():raise ValueError("OCCT rejected per-face nonplanar parting draft")
            count+=1
        if count!=len(segments):raise ValueError("nonplanar parting currently requires planar prismatic side faces")
        builder.Build()
        if not builder.IsDone():raise ValueError("OCCT failed to rebuild the parting-drafted cell")
        validate_shape(builder.Shape());drafted.append(builder.Shape())
    return boolean(drafted[0],drafted[1],"union")


def parting_draft(p, shape):
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain

    if p.get("parting_points"):
        return polyline_parting_draft(p,shape)
    halves = modify("split_body", p, shape)
    if len(halves) != 2:
        raise ValueError("parting line must intersect the drafted side faces")
    origin, normal = vector(p["plane_origin"], "parting origin"), vector(p["plane_normal"], "parting normal")
    drafted = []
    for half in halves:
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(half, props)
        center = props.CentreOfMass()
        sign = 1 if sum((a-b)*n for a,b,n in zip((center.X(),center.Y(),center.Z()), origin, normal)) > 0 else -1
        drafted.append(modify("draft", {**p, "plane_normal": [sign*x for x in normal]}, half))
    result = boolean(drafted[0], drafted[1], "union")
    unify = ShapeUpgrade_UnifySameDomain(result)
    unify.Build()
    return unify.Shape()


def native_silhouette_parts(p, shape, bodies):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_Transform
    from OCP.BRepLib import BRepLib
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.Bnd import Bnd_Box
    from OCP.GeomAbs import GeomAbs_Torus
    from OCP.HLRAlgo import HLRAlgo_Projector
    from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape
    from OCP.ShapeAnalysis import ShapeAnalysis_FreeBounds
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SOLID
    from OCP.TopTools import TopTools_HSequenceOfShape
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Ax2, gp_Ax3, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

    source=native_body(bodies,p["source_body_id"])
    direction=gp_Dir(*vector(p["view_direction"],"view direction"))
    frame=gp_Ax2(gp_Pnt(0,0,0),direction)
    algorithm=HLRBRep_Algo();algorithm.Add(source);algorithm.Projector(HLRAlgo_Projector(frame));algorithm.Update();algorithm.Hide()
    extractor=HLRBRep_HLRToShape(algorithm)
    edges=TopTools_HSequenceOfShape();wires=TopTools_HSequenceOfShape()
    for contour in (extractor.OutLineVCompound(),extractor.VCompound()):
        if not contour.IsNull():
            for edge in subshapes(contour,TopAbs_EDGE):edges.Append(edge)
    faces=subshapes(source,TopAbs_FACE)
    if len(faces)==1:
        surface=BRepAdaptor_Surface(TopoDS.Face_s(faces[0]))
        if surface.GetType()==GeomAbs_Torus and abs(surface.Torus().Axis().Direction().Dot(direction))>1-1e-9:
            torus=surface.Torus()
            local=gp_Trsf();local.SetTransformation(gp_Ax3(frame))
            center=torus.Location().Transformed(local)
            edges.Clear()
            for radius in (torus.MajorRadius()+torus.MinorRadius(),torus.MajorRadius()-torus.MinorRadius()):
                for edge in subshapes(circle_wire(radius,(center.X(),center.Y(),0)),TopAbs_EDGE):edges.Append(edge)
    if not edges.Length():raise ValueError("HLR produced no visible native silhouette edges")
    ShapeAnalysis_FreeBounds.ConnectEdgesToWires_s(edges,1e-7,False,wires)
    region=None
    for i in range(1,wires.Length()+1):
        wire=TopoDS.Wire_s(wires.Value(i))
        if not wire.Closed():raise ValueError("visible silhouette must form closed unambiguous wires")
        face=BRepBuilderAPI_MakeFace(wire,True)
        if not face.IsDone():raise ValueError("silhouette projection is not planar")
        if not BRepLib.BuildCurves3d_s(face.Face()):raise ValueError("silhouette pcurves could not be lifted to native 3D curves")
        if region is None:region=face.Face()
        else:
            left=BRepAlgoAPI_Cut(region,face.Face()).Shape()
            right=BRepAlgoAPI_Cut(face.Face(),region).Shape()
            region=BRepAlgoAPI_Fuse(left,right).Shape()
    if region is None:raise ValueError("empty silhouette region")
    bounds=Bnd_Box();BRepBndLib.AddOptimal_s(shape,bounds,False,False);values=bounds.Get()
    projected=[gp_Vec(x,y,z).Dot(gp_Vec(direction)) for x in (values[0],values[3]) for y in (values[1],values[4]) for z in (values[2],values[5])]
    start=min(projected)-1;length=max(projected)-start+1
    transform=gp_Trsf();transform.SetDisplacement(gp_Ax3(),gp_Ax3(frame))
    world=BRepBuilderAPI_Transform(region,transform,True).Shape()
    transform.SetTranslation(gp_Vec(direction).Multiplied(start))
    world=BRepBuilderAPI_Transform(world,transform,True).Shape()
    curtain=BRepPrimAPI_MakePrism(world,gp_Vec(direction).Multiplied(length)).Shape()
    inside=boolean(shape,curtain,"intersection");outside=boolean(shape,curtain,"difference")
    if not subshapes(inside,TopAbs_SOLID) or not subshapes(outside,TopAbs_SOLID):
        raise ValueError("silhouette must separate the target solid")
    return subshapes(inside,TopAbs_SOLID)+subshapes(outside,TopAbs_SOLID)


def silhouette_parts(p, shape):
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.Bnd import Bnd_Box
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, bounds, False, False)
    coords = bounds.Get()
    extent = math.dist(coords[:3], coords[3:]) + p["radius"]
    axis = vector(p["axis"], "cylinder axis")
    magnitude = math.sqrt(sum(x*x for x in axis))
    if magnitude < 1e-9:
        raise ValueError("silhouette axis must be nonzero")
    axis = [x/magnitude for x in axis]
    center = vector(p["center"], "axis center")
    source = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*(c-extent*n for c,n in zip(center, axis))), gp_Dir(*axis)), p["radius"], 2*extent).Shape()
    inside = boolean(shape, source, "intersection")
    outside = boolean(shape, source, "difference")
    return [inside, outside]


def build(op, params, bodies=None):
    from OCP.BRepPrimAPI import (
        BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeRevol,
        BRepPrimAPI_MakeSphere, BRepPrimAPI_MakeTorus,
    )
    from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt

    validate_params(op, params)
    p = {name: copy.deepcopy(spec["default"]) for name, spec in SCHEMAS[op]["params"].items()}
    p.update(params)
    if op in SHEET_SCHEMAS:
        return surface_feature(op, p, bodies or {})
    if op == "project_to_surface":
        return project_curves(p, bodies or {})
    if op == "native_sweep":
        return swept_feature(p, bodies or {})
    if op == "native_loft":
        return loft_feature(p, bodies or {})
    if op.startswith("coil_"):
        return coil_feature(op, p)
    if op == "boundary_fill":
        return boundary_cell(p["planes"])
    if op == "pipe":
        if p["inner_radius"] >= p["outer_radius"]:
            raise ValueError("pipe requires positive wall thickness")
        spine = line_wire([[0, 0, 0], [0, 0, p["length"]]])
        outer = pipe_shell(spine, [circle_wire(p["outer_radius"])])
        if p["inner_radius"] == 0:
            return outer
        inner = pipe_shell(spine, [circle_wire(p["inner_radius"])])
        return boolean(outer, inner, "difference")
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


def _load_surface_modify():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("native_surface_modify", Path(__file__).with_name("surface_modify.py"))
    module = importlib.util.module_from_spec(spec)
    module.__dict__.update(POSITIVE=POSITIVE, field=field, number=number, open_properties=open_properties,
                           subshapes=subshapes, vector=vector)
    spec.loader.exec_module(module)
    return module


surface_modify = _load_surface_modify()
SCHEMAS.update(surface_modify.schemas())
ANALYSIS_SCHEMAS.update(surface_modify.analysis_schemas())


def _surface_sources(ids, bodies, what):
    if not isinstance(ids, list) or not ids or any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != len(ids):
        raise ValueError(f"{what} needs distinct body ids")
    missing = [i for i in ids if i not in bodies]
    if missing:
        raise ValueError(f"{what} references missing body id {missing[0]!r}")
    return {i: bodies[i].raw for i in ids}, {i: bodies[i].kind for i in ids}


def surface_build(op, params, bodies, *, resolve_untrim_edge, edge_reference):
    """Run one surface modification; returns [(kind, shape)] with every result validated."""
    if op not in surface_modify.OPS or type(params) is not dict:
        raise ValueError("unknown surface operation")
    if set(params) - set(SCHEMAS[op]["params"]) - {"new_body"}:
        raise ValueError("unknown surface parameter")
    validate_params(op, params)
    p = {name: copy.deepcopy(spec["default"]) for name, spec in SCHEMAS[op]["params"].items()}
    p.update(params)
    for name, spec in SCHEMAS[op]["params"].items():
        if "enum" in spec and p[name] not in spec["enum"]:
            raise ValueError(f"invalid {name}")
    ids = p["source_body_ids"] if op not in surface_modify.CREATE else []
    if op == "surface_continuity_patch" and p["boundary_edges"] != []:
        ids = surface_modify.boundary_patch_sources(p["boundary_edges"])
        if p["source_body_ids"] != ids:
            raise ValueError("patch source bodies must match the selected boundary")
    shapes, kinds = ({}, {}) if op in surface_modify.CREATE else _surface_sources(ids, bodies, op)
    edge = None
    if op == "surface_untrim" and p["edge_ref"] is not None:
        ref = p["edge_ref"]
        if (not isinstance(ref, dict) or set(ref) != {"body_id", "edge_id"}
                or not isinstance(ref["body_id"], str) or type(ref["edge_id"]) is not int):
            raise ValueError("untrim needs a native edge reference with body_id and edge_id")
        if len(shapes) != 1 or ref["body_id"] not in shapes:
            raise ValueError("selected edge does not belong to the untrim source surface")
        edge = resolve_untrim_edge(shapes[ref["body_id"]], ref["edge_id"])
    results = surface_modify.build(op, p, shapes, kinds, untrim_edge=edge, edge_reference=edge_reference)
    if not results:
        raise ValueError(f"{op} produced no result")
    for kind, shape in results:
        if kind == "solid":
            validate_shape(shape)
        else:
            validate_open_result(shape, kind)
    return results


def surface_analysis(op, params, bodies):
    if type(params) is not dict:
        raise ValueError("analysis parameters must be an object")
    specs = ANALYSIS_SCHEMAS[op]["params"]
    if set(params) - set(specs):
        raise ValueError("unknown analysis parameter")
    p = {key: copy.deepcopy(spec["default"]) for key, spec in specs.items()}
    p.update(params)
    for key, spec in specs.items():
        if spec["type"] in ("number", "integer"):
            number(p[key], key, positive="exclusiveMinimum" in spec, minimum=spec.get("minimum"))
            if spec["type"] == "integer" and type(p[key]) is not int or "maximum" in spec and p[key] > spec["maximum"]:
                raise ValueError(f"invalid {key}")
    if op == "surface_continuity":
        shapes, kinds = _surface_sources([p["body_id"], p["other_body_id"]], bodies, op)
        if "curve" in kinds.values() or "solid" in kinds.values():
            raise ValueError("continuity compares two surface bodies")
        shapes = {"a": shapes[p["body_id"]], "b": shapes[p["other_body_id"]]}
    else:
        shapes, kinds = _surface_sources(p["body_ids"], bodies, op)
    return surface_modify.analysis(op, p, shapes, kinds)
