#!/usr/bin/env python3
"""Phase 2 application-layer history.

Each node is an op + params + a geometric selection query (not a pointer
and not a USD index). Parameter edits replay the DAG, reusing unchanged
standalone primitive results from the local cache and reevaluating dependent
nodes through ``scripts/phase0/safe.py``. Failed replay restores the last good
graph and raises; it must not look like success.

Sketch is a replay node, so the viewer list may be labeled 時間軸.
"""

from __future__ import annotations

import ast
import base64
import binascii
import copy
import hashlib
import importlib.util
import json
import keyword
import math
import re
import sys
import uuid
from pathlib import Path
from typing import Any

SAFE_PATH = Path(__file__).resolve().parent.parent / "phase0" / "safe.py"
SKETCH_PATH = Path(__file__).resolve().parent.parent / "phase3" / "sketch.py"
CONFIGURATIONS_PATH = Path(__file__).with_name("configurations.py")
THREAD_CATALOG = json.loads(SAFE_PATH.with_name("thread-standards.json").read_text(encoding="utf-8"))
THREAD_STANDARDS = [series["id"] for series in THREAD_CATALOG["series"]]
THREAD_DESIGNATIONS = [entry["designation"] for series in THREAD_CATALOG["series"] for entry in series["sizes"]]
CONFIGURATION_COLUMNS_PATH = Path(__file__).with_name("configuration_columns.py")
SKETCH3D_PATH = Path(__file__).resolve().parent.parent / "phase3" / "sketch3d.py"
MESH_IMPORT_PATH = Path(__file__).resolve().parent.parent / "phase0" / "mesh_import.py"


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    import sys

    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_sketch = _load_module("phase3_sketch", SKETCH_PATH)
_configurations = _load_module("phase2_configurations", CONFIGURATIONS_PATH)
_columns = _load_module("phase2_configuration_columns", CONFIGURATION_COLUMNS_PATH)
ParameterError = _sketch.ParameterError
ConfigurationError = _configurations.ConfigurationError


def _load_sketch3d():
    import sys

    spec = importlib.util.spec_from_file_location("phase3_sketch3d", SKETCH3D_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {SKETCH3D_PATH}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["phase3_sketch3d"] = mod
    spec.loader.exec_module(mod)
    return mod


_sketch3d = _load_sketch3d()


def _load_insert():
    path = Path(__file__).resolve().parent.parent / "phase7" / "insert.py"
    spec = importlib.util.spec_from_file_location("phase7_insert", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_insert = _load_insert()


def _load_mesh_import():
    spec = importlib.util.spec_from_file_location("phase0_mesh_import", MESH_IMPORT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {MESH_IMPORT_PATH}")
    import sys

    mod = importlib.util.module_from_spec(spec)
    sys.modules["phase0_mesh_import"] = mod
    spec.loader.exec_module(mod)
    return mod


_mesh_import = _load_mesh_import()


def _load_mesh_operations():
    path = MESH_IMPORT_PATH.with_name("mesh_operations.py")
    spec = importlib.util.spec_from_file_location("phase0_mesh_operations", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    sys.path.insert(0, str(path.parent))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.pop(0)
    return mod


_mesh_operations = _load_mesh_operations()

MESH_OPERATION_SPECS = {
    "mesh_combine": ("combine", ("tool_mesh_ids",), ("operation",)),
    "mesh_convert": ("convert_mesh", (), ("method",)),
    "mesh_delete_faces": ("delete_faces", ("triangle_ids",), ()),
    "mesh_direct_edit": ("direct_edit", ("vertex_id", "position"), ()),
    "mesh_erase_fill": ("erase_and_fill", ("boundary_loop",), ()),
    "mesh_align": ("align_three_point", ("source_points", "target_points"), ()),
    "mesh_move_copy": ("move_copy", ("offset",), ("copy",)),
    "mesh_plane_cut": ("plane_cut", ("point", "normal"), ("keep", "cap")),
    "mesh_reduce": ("reduce", ("target_triangle_count",), ("target_vertex_count",)),
    "mesh_remesh": ("remesh", ("max_edge_length",), ()),
    "mesh_reverse_normals": ("reverse_normals", (), ("triangle_ids",)),
    "mesh_scale": ("scale", ("factor",), ("center",)),
    "mesh_separate": ("separate", (), ()),
    "mesh_shell": ("shell", ("thickness",), ("open_group", "triangle_ids")),
    "mesh_smooth": ("smooth", (), ("rate", "iterations", "fixed_vertices", "moved_vertices")),
    "mesh_generate_face_groups": ("generate_face_groups", (), ("angle_tolerance_degrees", "merge_inconsistent_normals")),
    "mesh_repair": ("repair", (), ("tolerance", "merge_vertices", "remove_degenerate", "fill_holes")),
    "mesh_create_face_group": ("create_face_group", ("triangle_ids", "group_id"), ()),
    "mesh_combine_face_groups": ("combine_face_groups", ("group_ids", "group_id"), ()),
}
MESH_PROCESSING_OPS = tuple(MESH_OPERATION_SPECS)

_form_spec = importlib.util.spec_from_file_location(
    "phase4_tspline", Path(__file__).resolve().parent.parent / "phase4" / "tspline.py"
)
_form = importlib.util.module_from_spec(_form_spec)
_form_spec.loader.exec_module(_form)

FORM_SKETCH_OPS = tuple("form_sketch_" + name for name in ("extrude", "revolve", "loft", "sweep"))
FORM_OPS = tuple("form_" + name for name in (
    "box", "cylinder", "sphere", "torus", "plane", "quadball", "pipe", "face",
    "modify", "to_brep", "from_brep_face", "from_quad_mesh", "finish", "edit",
)) + FORM_SKETCH_OPS


def _load_sheet_metal():
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "phase6"))
    return importlib.import_module("history_adapter")


_sheet = _load_sheet_metal()


def _load_replay_cache():
    spec = importlib.util.spec_from_file_location("phase2_replay_cache", Path(__file__).with_name("replay_cache.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_replay_cache = _load_replay_cache()

SNAPSHOT_OPS = ("direct_model", "base_feature")
CREATE_OPS = (
    "box",
    "cylinder",
    "sphere",
    "extrude",
    "revolve",
    "sweep",
    "loft",
    "contour",
    "boolean",
    "sketch_extrude",
    "sketch_revolve",
    "import_step",
)
INSERT_SKETCH_OPS = ("insert_svg", "insert_dxf")
CANVAS_OPS = ("insert_canvas", "calibrate_canvas")
PLANAR_SKETCH_OPS = ("sketch",) + INSERT_SKETCH_OPS
SKETCH_OPS = PLANAR_SKETCH_OPS + ("sketch3d",)
MODIFY_OPS = (
    "fillet",
    "chamfer",
    "shell",
    "planar_cut",
    "translate",
    "press_pull",
    "texture_extrude",
    "hole",
    "thread",
    "mirror",
    "pattern_rect",
    "pattern_circ",
    "pattern_path",
    "pattern_feature",
    "unfillet_recognized",
    "unfillet_replay",
)
PLANE_OPS = ("plane_xy", "plane_xz", "plane_yz", "plane_offset")
CONSTRUCTION_PLANE_OPS = (
    "plane_offset",
    "plane_angle",
    "plane_tangent",
    "plane_midplane",
    "plane_perpendicular",
    "plane_two_edges",
    "plane_points",
    "plane_along_path",
)
WORK_OPS = PLANE_OPS + (
    "plane_angle",
    "plane_tangent",
    "plane_midplane",
    "plane_perpendicular",
    "plane_two_edges",
    "plane_points",
    "plane_along_path",
    "plane_axis_point",
    "plane_mid",
    "plane_select",
    "axis_x",
    "axis_y",
    "axis_z",
    "axis_points",
    "axis_planes",
    "axis_edge",
    "point_origin",
    "point_xyz",
    "point_mid",
    "point_intersect",
    "axis_normal", "axis_analytic", "point_vertex", "point_edges",
    "point_planes", "point_center", "point_edge_plane", "point_path", "ucs",
    "pattern_construction",
)
ALL_OPS = CREATE_OPS + MODIFY_OPS + WORK_OPS + SKETCH_OPS + FORM_OPS
MESH_OPS = ("mesh_insert",) + MESH_PROCESSING_OPS
ALL_OPS += ("combine", "import_solid") + CANVAS_OPS + MESH_OPS
PARAMETER_NODE = "document_parameters"
BODY_CREATE_OPS = CREATE_OPS + ("import_solid",)
ALL_OPS += _sheet.OPS
DIRECT_OPS = {
    "box", "cylinder", "revolve", "fillet", "chamfer", "shell", "draft",
    "mirror", "translate", "union", "difference", "intersection", "combine",
    "press_pull", "planar_cut", "hole", "thread",
}

BODY_TARGET_OPS = MODIFY_OPS + (
    "plane_offset", "plane_tangent", "plane_perpendicular", "axis_edge", "sketch",
    "sketch3d", "axis_normal", "axis_analytic", "point_vertex", "point_edges", "point_center",
    "point_edge_plane", "point_path",
) + INSERT_SKETCH_OPS
PATTERN_MIRROR_OPS = ("mirror", "pattern_rect", "pattern_circ", "pattern_path")


def _generated_body_id(node_id: str, instance: int) -> str:
    digest = hashlib.sha256(node_id.encode("utf-8")).hexdigest()[:16]
    return f"copy-{digest}-{instance}"


def _generated_construction_id(node_id: str, instance: int) -> str:
    digest = hashlib.sha256(node_id.encode("utf-8")).hexdigest()[:16]
    return f"construction-{digest}-{instance}"

EDITABLE: dict[str, tuple[str, ...]] = {
    "box": ("length", "width", "height"),
    "cylinder": ("radius", "height"),
    "sphere": ("radius",),
    "loft": ("sections",),
    "extrude": ("distance",),
    "revolve": ("inner", "outer", "height"),
    "contour": ("distance",),
    "fillet": ("radius",),
    "chamfer": ("distance",),
    "shell": ("distance",),
    "translate": ("offset",),
    "plane_offset": ("reference_mode", "plane_ref", "distance"),
    "plane_angle": ("plane_ref", "axis_mode", "axis_ref", "axis_a", "axis_b", "angle_deg"),
    "plane_tangent": ("point",),
    "plane_midplane": ("plane_a_ref", "plane_b_ref"),
    "plane_perpendicular": ("reference_mode", "plane_ref", "direction_u", "direction_v", "u", "v", "point", "angle_deg"),
    "plane_two_edges": (
        "edge_a_mode", "edge_a_ref", "edge_a_start", "edge_a_end",
        "edge_b_mode", "edge_b_ref", "edge_b_start", "edge_b_end",
    ),
    "plane_points": ("a", "b", "c"),
    "plane_along_path": (
        "path_mode", "axis_ref", "start", "end", "extent_mode",
        "distance", "fraction", "target_point",
    ),
    "sketch_extrude": ("distance", "region_ids", "result_mode"),
    "sketch_revolve": ("angle_deg", "region_ids", "result_mode"),
    "press_pull": ("distance",),
    "hole": (
        "diameter",
        "depth",
        "origin", "direction", "extent", "target_point", "target_normal",
        "placement_offset",
        "sketch_id", "sketch_entity_ids", "drill_tip_angle",
        "style",
        "depth_mode",
        "counterbore_diameter",
        "counterbore_depth",
        "countersink_diameter",
        "countersink_angle",
        "thread_standard",
        "thread_designation",
        "thread_pitch",
        "thread_fit_class",
        "thread_mode",
        "thread_hand",
        "thread_length",
    ),
    "thread": (
        "standard",
        "designation",
        "pitch",
        "fit_class",
        "mode",
        "hand",
        "full_length",
        "length",
        "offset",
    ),
    "pattern_feature": ("seed_feature_id", "seed_hole_id", "layout", "count", "spacing", "direction", "compute",
                        "count_u", "count_v", "spacing_u", "spacing_v", "dir_u", "dir_v", "angle_deg", "axis_origin", "axis_dir",
                        "path_source", "path_start", "path_end", "path_body_id", "path_edge_ref", "path_sketch_id", "path_curve_ref", "orientation", "reverse", "path_fraction", "banking", "up_vector", "bank_deg"),
    "pattern_construction": ("seed_kind", "seed_ref", "count", "spacing", "direction", "layout", "axis_ref",
                             "axis_origin", "axis_dir", "angle_deg", "path_source", "path_start", "path_end",
                             "path_body_id", "path_edge_ref", "path_sketch_id", "path_curve_ref", "orientation", "reverse", "path_fraction", "banking", "up_vector", "bank_deg"),
    "mirror": ("point", "normal", "result_mode", "keep_original"),
    "pattern_rect": (
        "count_u", "count_v", "spacing_u", "spacing_v", "dir_u", "dir_v", "result_mode"
    ),
    "pattern_circ": ("count", "angle_deg", "axis_origin", "axis_dir", "result_mode"),
    "pattern_path": ("count", "path_start", "path_end", "result_mode", "path_source", "path_body_id",
                     "path_edge_ref", "path_sketch_id", "path_curve_ref", "orientation", "reverse", "path_fraction", "banking", "up_vector", "bank_deg"),
    "point_xyz": ("origin",),
    "sweep": ("radius",),
}
EDITABLE.update({op: tuple(sorted(required | optional)) for op, (required, optional) in _sheet.SCHEMAS.items()})


def model_parameter_unit(field: str) -> str | None:
    if field.startswith("count"):
        return ""
    if field == "angle_deg":
        return "deg"
    if field in ("length", "width", "height", "radius", "inner", "outer", "distance",
                 "diameter", "depth", "spacing_u", "spacing_v"):
        return "mm"
    return None


def _check_expression_units(expression, units, unit):
    if not isinstance(expression, str) or len(expression) > 256:
        return
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except SyntaxError:
        return
    for ref in (node.id for node in ast.walk(tree) if isinstance(node, ast.Name)):
        if ref not in units:
            continue
        if units[ref] not in ("", unit):
            raise ParameterError("units", f"parameter {ref!r} has incompatible units; expected {unit or 'unitless'}",
                                 name=ref, unit=unit)


def parameter_rows(rows: list) -> dict[str, dict]:
    if not isinstance(rows, list) or len(rows) > 128:
        raise ParameterError("rows", "parameter table must be a list of at most 128 rows")
    definitions = {}
    numeric = {}
    units = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"name", "type", "unit", "expression"}:
            raise ParameterError("rows", "parameter rows require name, type, unit, and expression")
        name, kind, unit, expression = (row[key] for key in ("name", "type", "unit", "expression"))
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name) or keyword.iskeyword(name):
            raise ParameterError("name", "parameter name must be an ASCII identifier")
        if name in definitions:
            raise ParameterError("duplicate", f"duplicate parameter {name!r}", name=name)
        definitions[name] = dict(row)
        if kind == "text":
            if unit != "" or not isinstance(expression, str) or len(expression) > 1024:
                raise ParameterError("text", "text parameters require a string and no unit")
            definitions[name]["value"] = expression
        elif kind == "number":
            if unit not in ("mm", "deg", "") or type(expression) not in (int, float, str):
                raise ParameterError("numeric", "numeric parameters require a numeric expression in mm, deg, or unitless")
            if isinstance(expression, str) and len(expression) > 256:
                raise ParameterError("expression_length", "parameter expressions must contain at most 256 characters")
            numeric[name] = expression.strip() if isinstance(expression, str) else expression
            units[name] = unit
        else:
            raise ParameterError("type", f"invalid parameter type {kind!r}", kind=str(kind))
    context = {"memo": {}, "nodes": 0}
    for name, expression in numeric.items():
        _check_expression_units(expression, units, units[name])
        definitions[name]["value"] = _sketch.evaluate_expression(
            {"parameters": numeric}, name, _context=context
        )
    return definitions


def resolve_sketch_inputs(sketch: dict, parameters: dict) -> dict:
    sk = copy.deepcopy(sketch)
    sk.pop("_document_parameters", None)
    numeric = {name: row for name, row in parameters.items() if row["type"] == "number"}
    if numeric:
        sk["_document_parameters"] = numeric
    return sk


def resolve_sketch_text(sketch: dict, parameters: dict) -> list[dict]:
    labels = sketch.get("text_labels", [])
    if not isinstance(labels, list) or len(labels) > 100:
        raise ParameterError("labels", "sketch text must be a list of at most 100 labels")

    def substitute(match):
        name = match[1]
        row = parameters.get(name)
        if not row or row["type"] != "text":
            raise ParameterError("text_missing", f"undefined text parameter {name!r}", name=name)
        return row["value"]

    result = []
    for label in labels:
        if not isinstance(label, dict) or set(label) != {"template", "position"}:
            raise ParameterError("labels", "sketch text requires a template and position")
        template, position = label["template"], label["position"]
        if not isinstance(template, str) or len(template) > 1024:
            raise ParameterError("label_length", "sketch text template must contain at most 1024 characters")
        if not isinstance(position, list) or len(position) != 2:
            raise ParameterError("labels", "sketch text position must contain two coordinates")
        text = re.sub(r"\$\{([^{}]*)\}", substitute, template)
        if len(text) > 8192:
            raise ParameterError("resolved_length", "resolved sketch text exceeds 8192 characters")
        result.append({
            "text": text,
            "position": [_sketch.evaluate_expression({}, coord) for coord in position],
        })
    return result

EDITABLE_FIELDS: dict[str, dict[str, dict[str, Any]]] = {
    "hole": {
        "diameter": {"type": "number", "default": 4.0},
        "depth": {"type": "number", "default": 10.0},
        "placement_offset": {"type": "vector2", "default": [0.0, 0.0]},
        "style": {"type": "select", "default": "simple", "options": ["simple", "counterbore", "countersink", "tapped"]},
        "depth_mode": {"type": "select", "default": "blind", "options": ["blind", "through_all"]},
        "counterbore_diameter": {"type": "number", "default": 8.0},
        "counterbore_depth": {"type": "number", "default": 2.0},
        "countersink_diameter": {"type": "number", "default": 8.0},
        "countersink_angle": {"type": "number", "default": 90.0},
        "thread_standard": {"type": "select", "default": "ISO metric coarse v1", "options": THREAD_STANDARDS},
        "thread_designation": {"type": "select", "default": "M6x1", "options": THREAD_DESIGNATIONS},
        "thread_pitch": {"type": "number", "default": 1.0},
        "thread_fit_class": {"type": "select", "default": "6H", "options": ["6H", "6g", "2B", "2A"]},
        "thread_mode": {"type": "select", "default": "cosmetic", "options": ["cosmetic", "modeled"]},
        "thread_hand": {"type": "select", "default": "right", "options": ["right", "left"]},
        "thread_length": {"type": "number", "default": 10.0},
    },
    "thread": {
        "standard": {"type": "select", "default": "ISO metric coarse v1", "options": THREAD_STANDARDS},
        "designation": {"type": "select", "default": "M6x1", "options": THREAD_DESIGNATIONS},
        "pitch": {"type": "number", "default": 1.0},
        "fit_class": {"type": "select", "default": "6H", "options": ["6H", "6g", "2B", "2A"]},
        "mode": {"type": "select", "default": "cosmetic", "options": ["cosmetic", "modeled"]},
        "hand": {"type": "select", "default": "right", "options": ["right", "left"]},
        "full_length": {"type": "boolean", "default": True},
        "length": {"type": "number", "default": 10.0},
        "offset": {"type": "number", "default": 0.0},
    },
}

# Feature fields that may be a number or an expression referencing document parameters.
EXPR_FIELDS: dict[str, tuple[str, ...]] = {
    "box": ("length", "width", "height"),
    "extrude": ("distance",),
    "revolve": ("outer", "height", "inner"),
    "contour": ("distance",),
    "fillet": ("radius",),
    "chamfer": ("distance",),
    "shell": ("distance",),
    "plane_offset": ("distance",),
    "sketch_extrude": ("distance",),
    "press_pull": ("distance",),
    "hole": ("diameter", "depth"),
    "pattern_rect": ("count_u", "count_v", "spacing_u", "spacing_v"),
    "pattern_circ": ("count", "angle_deg"),
    "sweep": ("radius",),
}
INT_EXPR_FIELDS = frozenset({"count_u", "count_v", "count"})


def _resolve_field(params: dict, key: str, default, env: dict[str, float], *, as_int: bool = False):
    raw = params.get(key, default)
    try:
        value = _sketch.evaluate_expression({"parameters": env}, raw) if isinstance(raw, str) else raw
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            raise ValueError("expression must resolve to a finite number")
        if as_int and not float(value).is_integer():
            raise ValueError("expression must resolve to an integer")
        return int(value) if as_int else float(value)
    except Exception as exc:
        raise HistoryReplayError(f"bad param {key}={raw!r}: {exc}") from exc


def _num(params: dict, key: str, default, env: dict[str, float]) -> float:
    return float(_resolve_field(params, key, default, env, as_int=False))


def _int(params: dict, key: str, default, env: dict[str, float]) -> int:
    return int(_resolve_field(params, key, default, env, as_int=True))

DEFAULT_PARAMS: dict[str, dict[str, Any]] = {
    "box": {"origin": [0.0, 0.0, 0.0], "length": 10.0, "width": 10.0, "height": 10.0},
    "cylinder": {"origin": [0.0, 0.0, 0.0], "radius": 5.0, "height": 10.0},
    "sphere": {"center": [0.0, 0.0, 0.0], "radius": 5.0},
    "extrude": {
        "size_xy": [2.0, 2.0],
        "direction": [1.0, 0.0, 1.0],
        "distance": 3.0,
    },
    "revolve": {"inner": 0.0, "outer": 2.0, "height": 10.0},
    "sweep": {
        "size_xy": [2.0, 2.0],
        "path": [[0.0, 0.0, 0.0], [0.0, 0.0, 10.0], [10.0, 0.0, 10.0]],
        "profile": "rect",
        "preset": None,
    },
    "loft": {},
    "contour": {"distance": 4.0},
    "boolean": {},
    "combine": {},
    "mirror": {
        "point": [0.0, 0.0, 0.0],
        "normal": [1.0, 0.0, 0.0],
        "result_mode": "fused",
        "keep_original": True,
    },
    "fillet": {"radius": 1.0},
    "chamfer": {"distance": 1.0},
    "shell": {"distance": -1.0},
    "planar_cut": {"point": [5.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0]},
    "translate": {"offset": [5.0, 0.0, 0.0]},
    "hole": {
        "origin": [10.0, 10.0, 0.0],
        "direction": [0.0, 0.0, 1.0],
        "diameter": 4.0,
        "depth": 10.0,
        "placement_offset": [0.0, 0.0],
        "style": "simple",
        "depth_mode": "blind",
        "extent": "distance",
        "target_point": [0.0, 0.0, 0.0],
        "target_normal": [0.0, 0.0, 1.0],
    },
    "thread": {
        "standard": "ISO metric coarse v1",
        "designation": "M6x1",
        "pitch": 1.0,
        "fit_class": "6H",
        "mode": "cosmetic",
        "hand": "right",
        "full_length": True,
        "length": 10.0,
        "offset": 0.0,
    },
    "pattern_feature": {"seed_hole_id": "", "count": 3, "spacing": 20.0,
                        "direction": [1.0, 0.0, 0.0], "compute": "adjust", "layout": "linear",
                        "count_u": 3, "count_v": 1, "spacing_u": 20.0, "spacing_v": 20.0,
                        "dir_u": [1, 0, 0], "dir_v": [0, 1, 0], "angle_deg": 360.0,
                        "axis_origin": [0, 0, 0], "axis_dir": [0, 0, 1], "path_source": "segment",
                        "path_start": [0, 0, 0], "path_end": [24, 0, 0], "orientation": "identical",
                        "reverse": False, "path_fraction": 1.0},
    "pattern_construction": {"seed_kind": "plane", "seed_ref": "world-xy", "count": 3,
                             "spacing": 5.0, "direction": None, "layout": "linear", "axis_ref": "",
                             "axis_origin": [0, 0, 0], "axis_dir": [0, 0, 1], "angle_deg": 360,
                             "path_source": "segment", "path_start": [0, 0, 0], "path_end": [24, 0, 0],
                             "orientation": "identical", "reverse": False, "path_fraction": 1},
    "pattern_rect": {
        "count_u": 3,
        "count_v": 2,
        "spacing_u": 12.0,
        "spacing_v": 12.0,
        "dir_u": [1.0, 0.0, 0.0],
        "dir_v": [0.0, 1.0, 0.0],
        "result_mode": "fused",
    },
    "pattern_circ": {
        "count": 4,
        "angle_deg": 360.0,
        "axis_origin": [0.0, 0.0, 0.0],
        "axis_dir": [0.0, 0.0, 1.0],
        "result_mode": "fused",
    },
    "pattern_path": {
        "count": 3,
        "path_start": [0.0, 0.0, 0.0],
        "path_end": [24.0, 0.0, 0.0],
        "result_mode": "separate",
    },
    "unfillet_recognized": {},
    "unfillet_replay": {},
    "press_pull": {"distance": 2.0, "point": [10.0, 5.0, 5.0], "normal": [1.0, 0.0, 0.0]},
    "plane_xy": {},
    "plane_xz": {},
    "plane_yz": {},
    "plane_offset": {"reference_mode": "current", "distance": 2.0},
    "plane_points": {
        "a": [0.0, 0.0, 0.0],
        "b": [10.0, 0.0, 0.0],
        "c": [0.0, 10.0, 0.0],
    },
    "plane_angle": {"plane_ref": "world-xy", "axis_mode": "named", "axis_ref": "world-x", "angle_deg": 30.0},
    "plane_tangent": {"point": [5.0, 0.0, 5.0]},
    "plane_midplane": {"plane_a_ref": "world-xy", "plane_b_ref": "world-xy"},
    "plane_perpendicular": {
        "reference_mode": "plane", "plane_ref": "world-xy",
        "direction_u": 1.0, "direction_v": 0.0, "u": 0.0, "v": 0.0,
    },
    "plane_two_edges": {
        "edge_a_mode": "points", "edge_a_start": [0.0, 0.0, 0.0], "edge_a_end": [10.0, 0.0, 0.0],
        "edge_b_mode": "points", "edge_b_start": [0.0, 0.0, 0.0], "edge_b_end": [0.0, 10.0, 0.0],
    },
    "plane_along_path": {
        "path_mode": "segment", "start": [0.0, 0.0, 0.0], "end": [10.0, 0.0, 0.0],
        "extent_mode": "distance", "distance": 5.0, "fraction": 0.5, "target_point": [5.0, 0.0, 0.0],
    },
    "plane_select": {"plane_ref": "world-xy"},
    "plane_axis_point": {"axis_ref": "z", "point": [1.0, 0.0, 0.0], "name": "plane-axis"},
    "plane_mid": {"a": [0.0, 0.0, 0.0], "b": [10.0, 0.0, 0.0], "name": "midplane"},
    "axis_x": {},
    "axis_y": {},
    "axis_z": {},
    "axis_points": {"a": [0.0, 0.0, 0.0], "b": [0.0, 0.0, 10.0], "name": "axis-pts"},
    "axis_planes": {"a_ref": "world-xy", "b_ref": "world-xz", "name": "axis-pln"},
    "axis_edge": {"name": "axis-edge"},
    "point_origin": {},
    "point_xyz": {"origin": [5.0, 5.0, 5.0], "name": "pt"},
    "point_mid": {"a": [0.0, 0.0, 0.0], "b": [10.0, 0.0, 0.0], "name": "midpoint"},
    "point_intersect": {"axis_ref": "z", "plane_ref": "world-xy", "name": "intersect"},
    "sketch": {},
    "sketch_extrude": {"distance": 4.0, "region_ids": None, "result_mode": "separate"},
    "sketch_revolve": {"angle_deg": 360.0, "region_ids": None, "result_mode": "separate"},
    "sketch3d": {"entities": []},
}


CONSTRUCTION_PARAMS = {
    "axis_normal": {"index": 0}, "axis_analytic": {"index": 0},
    "point_vertex": {"index": 0}, "point_edges": {"index": 0, "other_index": 1},
    "point_planes": {"a_ref": "yz", "b_ref": "xz", "c_ref": "xy"},
    "point_center": {"topology": "face", "index": 0},
    "point_edge_plane": {"index": 0, "plane_ref": "xy"},
    "point_path": {"index": 0, "distance": 4.0},
    "ucs": {"origin": [1, 2, 3], "x": [1, 0, 0], "y": [0, 1, 0]},
}
for _op, _params in CONSTRUCTION_PARAMS.items():
    DEFAULT_PARAMS[_op] = dict(_params, name=_op)
for _op in tuple(CONSTRUCTION_PARAMS) + ("axis_points", "axis_planes", "axis_edge"):
    EDITABLE[_op] = tuple(DEFAULT_PARAMS[_op])


def validate_combine_params(params: dict) -> dict:
    required = {"operation", "target_body_id", "tool_body_ids", "keep_tools"}
    if type(params) is not dict or set(params) != required:
        raise HistoryReplayError("combine requires operation, target_body_id, tool_body_ids, and keep_tools")
    operation = params["operation"]
    if type(operation) is not str or operation not in ("union", "difference", "intersection"):
        raise HistoryReplayError("combine operation must be union, difference, or intersection")
    target = params["target_body_id"]
    if type(target) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", target):
        raise HistoryReplayError("combine target_body_id must be a valid body id")
    tools = params["tool_body_ids"]
    if type(tools) is not list or not tools:
        raise HistoryReplayError("combine requires one or more tool body ids")
    if any(type(tool) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tool) for tool in tools):
        raise HistoryReplayError("combine tool body ids must be valid body ids")
    if target in tools or len(set(tools)) != len(tools):
        raise HistoryReplayError("combine target and tool body ids must be distinct")
    if type(params["keep_tools"]) is not bool:
        raise HistoryReplayError("combine keep_tools must be a boolean")
    return copy.deepcopy(params)


def combine_bodies(safe, bodies: dict[str, Any], params: dict):
    params = validate_combine_params(params)
    target_id = params["target_body_id"]
    tool_ids = params["tool_body_ids"]
    missing = [body_id for body_id in [target_id, *tool_ids] if body_id not in bodies]
    if missing:
        raise HistoryReplayError(f"combine references missing body ids: {', '.join(missing)}")
    tool_union = bodies[tool_ids[0]].copy()
    for tool_id in tool_ids[1:]:
        tool_union = safe.boolean_union(tool_union.copy(), bodies[tool_id].copy())
    operation = {
        "union": safe.boolean_union,
        "difference": safe.boolean_difference,
        "intersection": safe.boolean_intersection,
    }[params["operation"]]
    result = operation(bodies[target_id].copy(), tool_union.copy())
    safe.assert_solid(result, label=f"combine_{params['operation']}")
    return result


class HistoryReplayError(RuntimeError):
    """Replay from the root failed; the last good graph was restored."""


class ProjectEdgeBindingError(HistoryReplayError):
    """A current Project pick has no unambiguous edge before its sketch."""


def validate_mesh_operation_params(op: str, params: dict) -> dict:
    if op not in MESH_OPERATION_SPECS:
        raise HistoryReplayError(f"unknown mesh operation: {op!r}")
    _, required, optional = MESH_OPERATION_SPECS[op]
    required = {"target_mesh_id", *required}
    if type(params) is not dict or not required <= params.keys() or params.keys() - required - set(optional):
        raise HistoryReplayError(f"{op} requires {sorted(required)}; optional inputs: {sorted(optional)}")
    target = params["target_mesh_id"]
    if type(target) is not str or not target:
        raise HistoryReplayError("target_mesh_id must be a nonempty mesh-body id")
    if op == "mesh_combine":
        tools = params["tool_mesh_ids"]
        if (type(tools) is not list or not tools or any(type(t) is not str or not t for t in tools)
                or len(set(tools)) != len(tools) or target in tools):
            raise HistoryReplayError("tool_mesh_ids must be distinct mesh-body ids other than the target")
    try:
        encoded = json.dumps(params, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise HistoryReplayError(f"invalid {op} inputs: {exc}") from exc
    if len(encoded.encode("utf-8")) > 1024 * 1024:
        raise HistoryReplayError("mesh operation inputs exceed 1 MiB")
    return copy.deepcopy(params)


def replay_mesh_operation(op: str, node_id: str, params: dict, mesh_bodies: dict, bodies: dict) -> dict:
    params = validate_mesh_operation_params(op, params)
    target_id = params.pop("target_mesh_id")

    def resolve(body_id):
        if body_id not in mesh_bodies:
            raise HistoryReplayError(f"mesh body {body_id!r} is missing or deleted")
        return _mesh_import.validate_canonical_mesh(mesh_bodies[body_id])

    try:
        target = resolve(target_id)
        function = getattr(_mesh_operations, MESH_OPERATION_SPECS[op][0])
        tool_ids = params.pop("tool_mesh_ids", [])
        result = (function(target, [resolve(t) for t in tool_ids], **params)
                  if op == "mesh_combine" else function(target, **params))
        outcome = {"mesh_body_ids": [], "solid_body_ids": []}
        if op == "mesh_convert":
            if node_id in bodies:
                raise HistoryReplayError(f"duplicate solid body id {node_id!r}")
            bodies[node_id] = result
            outcome["solid_body_ids"] = [node_id]
            return outcome
        if op == "mesh_combine":
            outcome.update({key: result[key] for key in ("no_change", "empty_intersection")})
            results = [result["mesh"]]
        elif isinstance(result, list):
            results = result[1:] if op == "mesh_move_copy" else result
        else:
            results = [result]
        results = [_mesh_import.face_groups_to_named(mesh) for mesh in results]
        creates = (op == "mesh_separate" or op == "mesh_move_copy" and params.get("copy", False)
                   or op == "mesh_plane_cut" and params.get("keep", "both") == "both")
        ids = [f"{node_id}-mesh-{index + 1}" for index in range(len(results))] if creates else [target_id]
        if op == "mesh_separate":
            outcome["source_components"] = {
                ident: {"source_mesh_id": target_id, "component_index": index, "triangle_ids": triangles}
                for index, (ident, triangles) in enumerate(zip(ids, _mesh_operations.connected_components(target)))
            }
        if creates and any(body_id in mesh_bodies or body_id in bodies for body_id in ids):
            raise HistoryReplayError("generated mesh-body id already exists")
        if creates and op != "mesh_move_copy":
            del mesh_bodies[target_id]
        for tool_id in tool_ids:
            del mesh_bodies[tool_id]
        mesh_bodies.update(zip(ids, results))
        outcome["mesh_body_ids"] = ids
        return outcome
    except HistoryReplayError:
        raise
    except Exception as exc:
        raise HistoryReplayError(f"{op}: {exc}") from exc


def _exc_text(exc: BaseException, what: str) -> str:
    text = str(exc).strip()
    if text:
        return text
    return f"{type(exc).__name__}: {what}"


def _load_safe():
    spec = importlib.util.spec_from_file_location("phase0_safe", SAFE_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {SAFE_PATH}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


NATIVE_SCHEMAS = _load_safe().brep_feature_schemas()
NATIVE_CREATE_OPS = ("sphere", "torus", "native_extrude", "native_compound", "native_sweep", "native_loft",
                     "coil_revolution_height", "coil_revolution_pitch", "coil_height_pitch", "coil_spiral", "pipe", "boundary_fill")
NATIVE_MODIFY_OPS = ("draft", "scale", "offset_face", "split_face", "split_body", "align", "move_copy", "rib", "web", "emboss")
NATIVE_OPEN_CREATE_OPS = ("surface_extrude", "surface_revolve", "surface_sweep", "surface_loft", "surface_patch", "ruled_surface", "project_to_surface")
NATIVE_CREATE_OPS += NATIVE_OPEN_CREATE_OPS
MEMO_OPS = ("box", "cylinder", "sphere", "torus")
NATIVE_MODIFY_OPS += ("remove_faces", "replace_face", "draft_parting_line", "silhouette_split")
CREATE_OPS += NATIVE_CREATE_OPS
BODY_CREATE_OPS += NATIVE_CREATE_OPS
MODIFY_OPS += NATIVE_MODIFY_OPS
BODY_TARGET_OPS += NATIVE_MODIFY_OPS
NATIVE_SURFACE_OPS = tuple(op for op, schema in NATIVE_SCHEMAS.items() if schema.get("surface_modify"))
NATIVE_SURFACE_CREATE_OPS = ("surface_quadratic_patch", "surface_patch_interior")
ALL_OPS += NATIVE_CREATE_OPS + NATIVE_MODIFY_OPS + NATIVE_SURFACE_OPS + ("delete_feature",)
for _op, _schema in NATIVE_SCHEMAS.items():
    EDITABLE[_op] = tuple(_schema["params"])
    DEFAULT_PARAMS.setdefault(_op, {
        name: copy.deepcopy(spec["default"]) for name, spec in _schema["params"].items()
    })
    if _op in ("box", "cylinder", "revolve"):
        DEFAULT_PARAMS[_op].setdefault("new_body", False)


def _vec(value) -> tuple[float, float, float]:
    if value is None:
        return (0.0, 0.0, 0.0)
    return (float(value[0]), float(value[1]), float(value[2]))


def _dist(a, b) -> float:
    ax, ay, az = _vec(a)
    bx, by, bz = _vec(b)
    return ((ax - bx) ** 2 + (ay - by) ** 2 + (az - bz) ** 2) ** 0.5


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _unit(v):
    x, y, z = _vec(v)
    length = (x * x + y * y + z * z) ** 0.5
    if length == 0:
        return (0.0, 0.0, 1.0)
    return (x / length, y / length, z / length)


def empty_mesh() -> dict:
    return {
        "positions": [],
        "indices": [],
        "edges": [],
        "tri_face_ids": [],
        "face_frames": [],
        "face_surfaces": [],
        "edge_frames": [],
        "thread_overlays": [],
        "thread_callouts": [],
        "vertices": [],
        "volume": 0.0,
        "faces": 0,
        "manifold": False,
        "backend": "none",
        "bbox": {"min": [0, 0, 0], "max": [1, 1, 1]},
    }


def _face_role(normal) -> str | None:
    """Dominant axis role for a planar face (+x/-x/+y/-y/+z/-z), or None."""
    n = _unit(normal)
    axes = (
        ("+x", (1.0, 0.0, 0.0)),
        ("-x", (-1.0, 0.0, 0.0)),
        ("+y", (0.0, 1.0, 0.0)),
        ("-y", (0.0, -1.0, 0.0)),
        ("+z", (0.0, 0.0, 1.0)),
        ("-z", (0.0, 0.0, -1.0)),
    )
    name, axis = max(axes, key=lambda item: _dot(n, item[1]))
    if _dot(n, axis) >= 0.9:
        return name
    return None


def query_from_selection(selection: dict | None, mesh: dict | None) -> dict | None:
    """Turn a current pick into a geometric query. Never store a kernel pointer.

    Face queries keep near + normal + optional axis ``role``. Edge queries keep
    mid + direction so replay can re-find the same semantic entity after
    upstream parameter edits move the geometry.
    """
    if not selection or not mesh:
        return None
    kind = selection.get("kind")
    ident = selection.get("id")
    if ident is None:
        return None
    ident = int(ident)
    if kind == "vertex":
        vertices = mesh.get("vertices") or []
        if 0 <= ident < len(vertices):
            return {"kind": "vertex", "near": list(vertices[ident]["position"])}
    if kind == "edge":
        frames = mesh.get("edge_frames") or []
        if 0 <= ident < len(frames):
            query = {"kind": "edge", "near": list(frames[ident]["mid"])}
            if frames[ident].get("path_ref"):
                query["edge_ref"] = frames[ident]["path_ref"]
            return query
    if kind == "face":
        frames = mesh.get("face_frames") or []
        if 0 <= ident < len(frames):
            fr = frames[ident]
            q = {
                "kind": "face",
                "near": list(fr["centroid"]),
                "normal": list(fr["normal"]),
            }
            role = _face_role(fr["normal"])
            if role:
                q["role"] = role
            return q
    return None


def _relative_reference(mesh: dict, kind: str, frame: dict, samples=True, exact=True) -> list:
    bounds = mesh.get("reference_bbox", mesh["bbox"]) if exact else mesh["bbox"]
    low, high = bounds["min"], bounds["max"]
    points = [frame["position"]] if kind == "vertex" else (frame.get("reference_points") if samples else None) or [frame["start"], frame["end"]]
    return [[(point[i]-low[i])/(high[i]-low[i]) if high[i] != low[i] else 0.0 for i in range(3)] for point in points]


def picked_query_from_selection(selection: dict, mesh: dict) -> dict:
    query = query_from_selection(selection, mesh)
    kind = selection.get("kind")
    if kind not in ("edge", "vertex") or query is None:
        raise HistoryReplayError("picked reference requires an available edge or vertex")
    frames = mesh["vertices" if kind == "vertex" else "edge_frames"]
    index = int(selection["id"])
    return {**query, "index": index, "count": len(frames), "bounds": "exact", "relative": _relative_reference(mesh, kind, frames[index])}


def resolve_query(
    mesh: dict,
    query: dict | None,
    *,
    safe=None,
    body=None,
    placement_offset=(0.0, 0.0),
) -> dict:
    """Match a stored near-point / normal query against the current tessellation."""
    if not query:
        return {}
    kind = query.get("kind")
    if kind in ("planar_face", "cylindrical_face"):
        if safe is None or body is None:
            raise HistoryReplayError("surface query requires its native target body")
        try:
            return safe.resolve_surface_query(
                body, query, placement_offset=placement_offset
            )
        except safe.KernelAssertError as exc:
            raise HistoryReplayError(str(exc)) from exc
    near = _vec(query.get("near"))
    normal = query.get("normal")
    nrm = _unit(normal) if normal is not None else None
    if "index" in query:
        frames = mesh.get("vertices" if kind == "vertex" else "edge_frames") or []
        index = query["index"]
        if type(index) is not int or type(query.get("count")) is not int or query["count"] != len(frames) or not 0 <= index < len(frames):
            raise HistoryReplayError("picked reference topology changed or is unavailable; pick the reference again")
        relative = query.get("relative")
        if kind not in ("vertex", "edge") or not isinstance(relative, list) or len(relative) not in ((1,) if kind == "vertex" else (2, 5)):
            raise HistoryReplayError("picked reference requires a normalized geometric query")
        if any(not isinstance(point, (list, tuple)) or len(point) != 3 or
               any(type(value) not in (int, float) or not math.isfinite(value) for value in point) for point in relative):
            raise HistoryReplayError("picked reference coordinates must be finite")
        matches = []
        for frame in frames:
            points = _relative_reference(mesh, kind, frame, samples=len(relative) == 5, exact=query.get("bounds") == "exact")
            if min(max(_dist(a, b) for a, b in zip(points, target)) for target in (relative, relative[::-1])) <= 1e-7:
                matches.append(frame)
        if len(matches) != 1:
            raise HistoryReplayError("picked reference geometry is missing or ambiguous; pick the reference again")
        index = int(matches[0]["id"])
        if kind == "vertex":
            return {"point": list(frames[index]["position"]), "resolved": {"kind": kind, "id": index}}
        if kind == "edge":
            return {"edge_ids": [index], "resolved": {"kind": kind, "id": index}}
        raise HistoryReplayError("picked reference must be an edge or vertex")
    if kind == "vertex":
        vertices = mesh.get("vertices") or []
        if not vertices:
            raise HistoryReplayError("selection query: no vertices to match")
        best = min(vertices, key=lambda vertex: _dist(near, vertex["position"]))
        return {"point": list(best["position"]), "resolved": {"kind": kind, "id": best["id"]}}
    if kind == "edge":
        frames = mesh.get("edge_frames") or []
        if not frames:
            raise HistoryReplayError("selection query: no edges to match")
        if "edge_ref" in query:
            matches = [fr for fr in frames if fr.get("path_ref") == query["edge_ref"]]
            if len(matches) != 1:
                raise HistoryReplayError("selection query: edge fingerprint is missing, ambiguous, or stale")
            best = matches[0]
        else:
            best = min(frames, key=lambda fr: _dist(near, fr["mid"]))
        return {
            "edge_ids": [int(best["id"])],
            "resolved": {"kind": "edge", "id": int(best["id"]), "frame": best},
        }
    if kind == "face":
        frames = mesh.get("face_frames") or []
        if not frames:
            raise HistoryReplayError("selection query: no faces to match")
        role = query.get("role")

        def face_score(fr):
            d = _dist(near, fr["centroid"])
            nscore = 0.0
            if nrm is not None:
                nscore = (1.0 - abs(_dot(nrm, _unit(fr["normal"])))) * 4.0
            role_pen = 0.0
            if role:
                fr_role = _face_role(fr["normal"])
                if fr_role != role:
                    role_pen = 40.0
            return d + nscore + role_pen

        best = min(frames, key=face_score)
        return {
            "face_id": int(best["id"]),
            "point": list(best["centroid"]),
            "normal": list(best["normal"]),
            "resolved": {"kind": "face", "id": int(best["id"]), "frame": best},
        }
    raise HistoryReplayError(f"unknown query kind {kind!r}")


def refresh_query(query: dict | None, resolved: dict) -> dict | None:
    """Update stored near/normal from the matched frame so later edits stay stable."""
    if not query or not resolved.get("resolved"):
        return query
    frame = (resolved.get("resolved") or {}).get("frame")
    if not frame:
        return query
    updated = dict(query)
    kind = updated.get("kind")
    if kind == "edge":
        updated["near"] = list(frame["mid"])
        if frame.get("direction") is not None:
            updated["direction"] = list(_unit(frame["direction"]))
        if frame.get("start") is not None:
            updated["start"] = list(frame["start"])
        if frame.get("end") is not None:
            updated["end"] = list(frame["end"])
    elif kind == "face":
        updated["near"] = list(frame["centroid"])
        updated["normal"] = list(frame["normal"])
        role = _face_role(frame["normal"])
        if role:
            updated["role"] = role
    return updated


class WorkBook:
    """Named planes / axes / points. World defaults always exist so sketches
    and features can reference them without a prior node."""

    def __init__(self, safe):
        self.safe = safe
        self.planes: dict[str, dict] = {}
        self.axes: dict[str, dict] = {}
        self.points: dict[str, dict] = {}
        self.systems: dict[str, dict] = {}
        self.plane = safe.work_plane("xy")
        self.axis = safe.work_axis("z")
        self.point = safe.work_point((0.0, 0.0, 0.0), name="origin")
        self.sketch3d: dict[str, dict] = {}
        self._seed()

    def _seed(self) -> None:
        for kind in ("xy", "xz", "yz"):
            plane = self.safe.work_plane(kind)
            plane["id"] = plane["ref"] = plane["name"]
            self.planes[plane["name"]] = plane
            self.planes[kind] = plane
        for kind in ("x", "y", "z"):
            axis = self.safe.work_axis(kind)
            axis["id"] = axis["ref"] = axis["name"]
            self.axes[axis["name"]] = axis
            self.axes[kind] = axis
        origin = self.safe.work_point((0.0, 0.0, 0.0), name="origin")
        self.points["origin"] = origin
        self.plane = self.planes["world-xy"]
        self.axis = self.axes["world-z"]

    def put_plane(self, plane: dict) -> dict:
        ref = plane.get("ref") or plane.get("id")
        if not ref:
            ref = f"plane:{plane.get('name', 'custom')}"
            plane["id"] = plane["ref"] = ref
        name = str(plane.get("name") or ref)
        existing = self.planes.get(name)
        if existing is not None and existing.get("ref") != ref:
            name = f"{name}-{str(ref).split(':')[-1]}"
            plane["name"] = name
        self.planes[str(ref)] = plane
        self.planes[name] = plane
        self.plane = plane
        return plane

    def put_axis(self, axis: dict) -> dict:
        ref = axis.get("ref") or axis.get("id")
        if not ref:
            ref = f"axis:{axis.get('name', 'custom')}"
            axis["id"] = axis["ref"] = ref
        name = str(axis.get("name") or ref)
        existing = self.axes.get(name)
        if existing is not None and existing.get("ref") != ref:
            name = f"{name}-{str(ref).split(':')[-1]}"
            axis["name"] = name
        self.axes[str(ref)] = axis
        self.axes[name] = axis
        self.axis = axis
        return axis

    def put_point(self, point: dict) -> dict:
        self.points[point["name"]] = point
        self.point = point
        return point

    def resolve_plane(self, ref) -> dict:
        if isinstance(ref, dict) and "origin" in ref and "normal" in ref:
            return ref
        if isinstance(ref, str) and ref in self.planes:
            return self.planes[ref]
        raise HistoryReplayError(f"unknown work plane {ref!r}")

    def resolve_axis(self, ref) -> dict:
        if isinstance(ref, dict) and "direction" in ref:
            return ref
        if isinstance(ref, str) and ref in self.axes:
            return self.axes[ref]
        raise HistoryReplayError(f"unknown work axis {ref!r}")

    def select_plane(self, ref) -> dict:
        if not isinstance(ref, str):
            raise HistoryReplayError("plane selection requires a named plane reference")
        self.plane = self.resolve_plane(ref)
        return self.plane

    def resolve_point(self, ref) -> dict:
        if isinstance(ref, dict) and "origin" in ref:
            return ref
        if isinstance(ref, (list, tuple)):
            return self.safe.work_point(ref, name="anon")
        if ref in self.points:
            return self.points[ref]
        raise HistoryReplayError(f"unknown work point {ref!r}")

    def as_dict(self) -> dict:
        def unique_named(items):
            output = {}
            seen = set()
            for item in items.values():
                identity = item.get("ref") or id(item)
                if identity in seen:
                    continue
                seen.add(identity)
                name = str(item.get("name") or identity)
                key = name if name not in output else str(identity)
                output[key] = copy.deepcopy(item)
            return output

        return {
            "planes": unique_named(self.planes),
            "axes": unique_named(self.axes),
            "points": copy.deepcopy(self.points),
            "systems": copy.deepcopy(self.systems),
            "current": {
                "plane": copy.deepcopy(self.plane),
                "axis": copy.deepcopy(self.axis),
                "point": copy.deepcopy(self.point),
            },
        }


def _xyz(works: WorkBook, value, fallback=(0.0, 0.0, 0.0)):
    if value is None:
        return _vec(fallback)
    if isinstance(value, str):
        return _vec(works.resolve_point(value)["origin"])
    return _vec(value)


def default_params(op: str, extra: dict | None = None) -> dict:
    if op in FORM_OPS:
        return copy.deepcopy(extra or {})
    params = copy.deepcopy(DEFAULT_PARAMS.get(op, {}))
    extra = dict(extra or {})
    extra.pop("query", None)
    extra.pop("edge_ids", None)
    if "face_id" not in NATIVE_SCHEMAS.get(op, {}).get("params", {}):
        extra.pop("face_id", None)
    if op == "sketch" and "points" not in extra:
        plane = extra.get("plane")
        params = _sketch.default_extrude_sketch(plane)
        params.update(extra)
        return params
    if op == "sketch_extrude" and "sketch" not in extra:
        params["sketch"] = _sketch.default_extrude_sketch(extra.get("plane"))
    if op == "sketch_revolve" and "sketch" not in extra:
        params["sketch"] = _sketch.default_revolve_sketch(extra.get("plane"))
    params.update(extra)
    if op == "thread" and "pitch" not in extra:
        for series in THREAD_CATALOG["series"]:
            if series["id"] == params["standard"]:
                size = next((size for size in series["sizes"] if size["designation"] == params["designation"]), None)
                if size is not None:
                    params["pitch"] = size["pitch"]
    return params


def _named_reference(value, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise HistoryReplayError(f"{label} must reference a named work feature")
    return value


def _identified_plane(plane: dict, node: "HistoryNode", name: str | None = None) -> dict:
    result = copy.deepcopy(plane)
    result["name"] = str(name or result.get("name") or f"plane-{node.id}")
    result["id"] = result["ref"] = f"plane:{node.id}"
    return result


def _identified_axis(axis: dict, node: "HistoryNode") -> dict:
    result = copy.deepcopy(axis)
    result["id"] = result["ref"] = f"axis:{node.id}"
    return result


def _line_from_params(safe, works: WorkBook, params: dict, prefix: str) -> dict:
    mode = params.get(f"{prefix}_mode", "points")
    if mode == "axis":
        return works.resolve_axis(_named_reference(params.get(f"{prefix}_ref"), f"{prefix} axis"))
    if mode != "points":
        raise HistoryReplayError(f"{prefix} must use named axis or endpoint coordinates")
    try:
        return safe.axis_from_points(
            params.get(f"{prefix}_start"),
            params.get(f"{prefix}_end"),
            name=f"{prefix}-{params.get('name', 'line')}",
        )
    except Exception as exc:
        raise HistoryReplayError(f"{prefix} endpoints are invalid: {exc}") from exc


def feature_extrusion(op, params):
    return op in ("extrude", "sketch_extrude") and params.get("operation") in ("cut", "join")


def resolve_path_wire(safe, params, bodies, sketches):
    source = params.get("path_source", "segment")
    if source == "edge":
        body = bodies.get(params.get("path_body_id"))
        if body is None:
            raise HistoryReplayError("path references a missing body")
        return safe.edge_path_wire(body, params.get("path_edge_ref"))
    if source == "sketch":
        sketch = sketches.get(params.get("path_sketch_id"))
        ref = params.get("path_curve_ref")
        if sketch is None or not isinstance(ref, str) or not ref:
            raise HistoryReplayError("path references a missing earlier sketch curve")
        polyline = _sketch.sample_spline_uv(sketch, ref) if ref in sketch.get("splines", {}) else None
        return safe.sketch_path_wire(sketch, ref, polyline)
    if source != "segment":
        raise HistoryReplayError("path_source must be segment, edge, or sketch")
    return None


def _legacy_sketch_feature(safe, op, params, sk, used, works, resolved):
    exact = safe.occt_available()
    profile = sk if exact else _sketch.closed_loop_uv(sk)
    axis = works.resolve_axis(params["axis_ref"]) if params.get("axis_ref") else None
    if op == "sketch_extrude":
        direction = axis["direction"] if axis else None
        profile_lines = set(sk["lines"]) - set(sk.get("construction_lines", []))
        if (sk["circles"] and sk.get("patterns") and not profile_lines
                and not any(sk.get(key) for key in ("splines", "arcs", "ellipses", "conics"))
                and not any("outlines_uv" in row for row in sk.get("texts", {}).values())):
            profiles = [(sk["points"][circle["center"]], circle["r"]) for circle in sk["circles"].values()]
            resolved["profile_ids"] = list(sk["circles"])
            result = safe.extrude_circle_profiles(profiles, distance=params.get("distance", 4.), plane=used, direction=direction)
        else:
            result = safe.extrude_contour(profile, float(params.get("distance", 4.)), used, direction=direction)
    else:
        if axis is None and (used is None or used.get("kind") == "xy"):
            used = safe.work_plane("xz")
            sk["plane"] = used
        kwargs = {"axis_origin": axis["origin"] if axis else None, "axis_dir": axis["direction"] if axis else None}
        result = (safe.revolve_sketch(sk, used, angle_deg=params.get("angle_deg", 360.), **kwargs)
                  if exact else safe.revolve_contour(profile, used, **kwargs))
    if exact:
        for item in result if isinstance(result, list) else [result]:
            if item.backend == "occt":
                item.native_exact = True
    return result, None


def run_node(
    safe, node: "HistoryNode", resolved: dict, body, pre_fillet, works: WorkBook,
    bodies=None, env=None, *, refine_sketch=False,
):
    """Execute one node through safe.py only. Work features update ``works``."""
    env = env or {}
    op = node.op
    p = dict(node.params)
    for slot, value in resolved.get("picked_refs", {}).items():
        if slot in ("a", "b", "c"):
            p[slot], p[f"{slot}_ref"] = value, None
        elif slot == "axis":
            p.update(axis_mode="endpoints", axis_a=value[0], axis_b=value[1])
        elif slot == "path":
            p.update(path_mode="segment", start=value[0], end=value[1])
        else:
            p.update({f"{slot}_mode": "points", f"{slot}_start": value[0], f"{slot}_end": value[1]})
    if body is not None and node.op in MODIFY_OPS:
        safe.assert_solid(body, label=node.op)
    plane = works.plane
    if op == "import_step":
        if type(p) is not dict or set(p) != {"brep", "units", "new_body"}:
            raise HistoryReplayError("import_step requires only brep, units, and new_body")
        if p["units"] != "mm" or p["new_body"] is not True:
            raise HistoryReplayError("import_step requires mm units and a separate new body")
        try:
            return safe.deserialize_native_brep(p["brep"], p["units"]), None
        except Exception as exc:
            raise HistoryReplayError(f"import_step BRep is invalid: {exc}") from exc
    if op == "pattern_construction":
        kind = p.get("seed_kind", "plane")
        if kind not in ("plane", "axis", "point"):
            raise HistoryReplayError("construction seed_kind must be plane, axis, or point")
        ref = p.get("seed_ref", "world-xy")
        if not isinstance(ref, str) or not ref:
            raise HistoryReplayError("construction pattern requires an existing named seed")
        resolver, collection = {
            "plane": (works.resolve_plane, works.planes),
            "axis": (works.resolve_axis, works.axes),
            "point": (works.resolve_point, works.points),
        }[kind]
        seed = resolver(ref)
        axis = works.resolve_axis(p["axis_ref"]) if p.get("layout") == "circular" and p.get("axis_ref") else None
        copies = safe.pattern_construction_copies(
            seed, count=p.get("count", 3), spacing=p.get("spacing", 5),
            direction=p.get("direction"), layout=p.get("layout", "linear"),
            axis_origin=axis["origin"] if axis else p.get("axis_origin", [0, 0, 0]),
            axis_dir=axis["direction"] if axis else p.get("axis_dir", [0, 0, 1]),
            angle_deg=p.get("angle_deg", 360), curve=resolved.get("path_wire"),
            **{key: p[key] for key in ("path_start", "path_end", "orientation", "reverse", "path_fraction", "banking", "up_vector", "bank_deg") if key in p},
        )
        for instance, item in enumerate(copies, 1):
            name = _generated_construction_id(node.id, instance)
            if name in collection:
                raise HistoryReplayError(f"construction id {name!r} is already in use")
            item.update(name=name, id=name, ref=name, pattern_node_id=node.id, seed_ref=seed["name"], instance=instance)
            collection[name] = item
        return body, pre_fillet
    if op == "import_solid":
        suffix, encoded = p.get("format"), p.get("source")
        if (
            type(suffix) is not str or type(encoded) is not str
            or len(encoded) > 4 * ((safe.MAX_EXCHANGE_BYTES + 2) // 3)
        ):
            raise HistoryReplayError("invalid exchange source")
        return safe.import_exchange_body(suffix, base64.b64decode(encoded, validate=True)), None
    if op == "native_compound":
        return safe.native_compound(bodies, p["body_ids"]), None
    if (op in NATIVE_MODIFY_OPS
            or op in ("fillet", "chamfer") and "edge_id" in p
            or op == "shell" and p.get("open_top")
            or op == "press_pull" and "face_id" in p):
        return safe.native_modify(op, p, body, resolved, bodies), body.copy() if op == "fillet" else pre_fillet
    if op in NATIVE_CREATE_OPS or op in ("box", "cylinder", "revolve"):
        if op == "project_to_surface" and "project_points" in resolved:
            p = {**p, "points": resolved["project_points"]}
        return safe.native_feature(op, p, bodies), None
    if op == "box":
        origin = _vec(p.get("origin") or (0.0, 0.0, 0.0))
        return safe.box(
            origin,
            _num(p, "length", 10.0, env),
            _num(p, "width", 10.0, env),
            _num(p, "height", 10.0, env),
        ), None
    if op == "cylinder":
        return (
            safe.cylinder(
                _vec(p.get("origin") or (0.0, 0.0, 0.0)),
                float(p.get("radius", 5.0)),
                float(p.get("height", 10.0)),
            ),
            None,
        )
    if op == "sphere":
        return safe.sphere(radius=float(p.get("radius", 5.0)), center=_vec(p.get("center") or (0, 0, 0))), None
    if op == "extrude":
        operation = p.get("operation", "new_body")
        if operation not in ("new_body", "cut", "join"):
            raise HistoryReplayError("extrude operation must be new_body, cut, or join")
        size = tuple(p.get("size_xy") or (2.0, 2.0))
        if p.get("axis_ref"):
            direction = _vec(works.resolve_axis(p["axis_ref"])["direction"])
        else:
            direction = _vec(p.get("direction") or (1.0, 0.0, 1.0))
        tool = safe.extrude(size, direction, float(p.get("distance", 3.0)))
        if "origin" in p:
            tool = safe.translate(tool, safe._strict_vector(p["origin"], "extrude origin"))
        resolved["feature_tool"] = tool
        return (safe.apply_feature_tool(body, tool, operation) if operation != "new_body" else tool), None
    if op == "revolve":
        return (
            safe.revolve(
                inner=_num(p, "inner", 0.0, env),
                outer=_num(p, "outer", 2.0, env),
                height=_num(p, "height", 10.0, env),
            ),
            None,
        )
    if op == "sweep":
        size = p.get("size_xy") or (2.0, 2.0)
        path = p.get("path")
        radius = p.get("radius")
        if radius is not None and not isinstance(radius, (int, float)):
            radius = _num(p, "radius", 1.0, env)
        elif radius is not None:
            radius = float(radius)
        return (
            safe.sweep(
                (float(size[0]), float(size[1])),
                path,
                profile=str(p.get("profile") or "rect"),
                radius=radius,
                preset=p.get("preset"),
                transition=str(p.get("transition") or "right"),
            ),
            None,
        )
    if op == "loft":
        return safe.loft(p.get("sections")), None
    if op == "contour":
        used = p.get("plane") or (works.resolve_plane(p["plane_ref"]) if p.get("plane_ref") else plane)
        direction = None
        if p.get("axis_ref"):
            direction = works.resolve_axis(p["axis_ref"])["direction"]
        return (
            safe.extrude_contour(
                distance=_num(p, "distance", 4.0, env),
                plane=used,
                direction=direction,
            ),
            None,
        )
    if op == "boolean":
        slab = safe.box((0.0, 0.0, 0.0), 20.0, 20.0, 10.0)
        hole = safe.cylinder((10.0, 10.0, 0.0), 2.0, 10.0)
        return safe.boolean_difference(slab, hole), None
    if op == "mirror":
        result_mode = p.get("result_mode", "fused")
        if result_mode not in ("separate", "fused"):
            raise HistoryReplayError("mirror result_mode must be 'separate' or 'fused'")
        keep_original = p.get("keep_original", True)
        if type(keep_original) is not bool:
            raise HistoryReplayError("mirror keep_original must be a boolean")
        if result_mode == "fused" and not keep_original:
            raise HistoryReplayError("fused mirror requires keep_original=true")
        if body is None:
            if "body_id" not in p:
                return (
                    safe.mirror_union(
                        safe.official_symmetric_part(),
                        (0.0, 0.0, 0.0),
                        (1.0, 0.0, 0.0),
                    ),
                    None,
                )
            raise HistoryReplayError("mirror needs a part")
        if p.get("plane_ref"):
            pl = works.resolve_plane(p["plane_ref"])
            point, normal = pl["origin"], pl["normal"]
        else:
            point = p.get("point", (0.0, 0.0, 0.0))
            normal = p.get("normal", (1.0, 0.0, 0.0))
        if result_mode == "fused":
            result = safe.mirror_union(body, point, normal)
            previous = safe.mirror_union(pre_fillet, point, normal) if pre_fillet is not None else None
            return result, previous
        reflected = safe.mirror(body, point, normal)
        if keep_original:
            return [reflected], pre_fillet
        previous = safe.mirror(pre_fillet, point, normal) if pre_fillet is not None else None
        return reflected, previous
    if op == "texture_extrude":
        if set(p) - {"body_id", "heights"}:
            raise HistoryReplayError("texture extrude accepts only a height raster")
        return safe.texture_extrude(body, p.get("heights")), None
    if op == "fillet":
        if body is None:
            raise HistoryReplayError("fillet needs a part")
        kept = body.copy()
        radius = _num(p, "radius", 1.0, env)
        ids = resolved.get("edge_ids") or []
        if ids:
            return safe.fillet_by_ids(body, ids, radius=radius), kept
        return safe.fillet_own_edges(body, radius=radius), kept
    if op == "chamfer":
        if body is None:
            raise HistoryReplayError("chamfer needs a part")
        distance = _num(p, "distance", 1.0, env)
        ids = resolved.get("edge_ids") or []
        if ids:
            return safe.chamfer_by_ids(body, ids, distance=distance), pre_fillet
        return safe.chamfer_own_edges(body, distance=distance), pre_fillet
    if op == "shell":
        if body is None:
            raise HistoryReplayError("shell needs a part")
        return safe.shell(body, _num(p, "distance", -1.0, env)), pre_fillet
    if op == "planar_cut":
        if body is None:
            raise HistoryReplayError("planar_cut needs a part")
        if p.get("plane_ref"):
            pl = works.resolve_plane(p["plane_ref"])
            point, normal = tuple(pl["origin"]), tuple(pl["normal"])
        else:
            point = tuple(resolved.get("point") or p.get("point") or (5.0, 0.0, 0.0))
            normal = tuple(resolved.get("normal") or p.get("normal") or (1.0, 0.0, 0.0))
        return safe.planar_cut(body, point, normal), pre_fillet
    if op == "translate":
        if body is None:
            raise HistoryReplayError("translate needs a part")
        offset = _vec(p.get("offset") or (5.0, 0.0, 0.0))
        return safe.translate(body, offset), pre_fillet
    if op == "press_pull":
        if body is None:
            raise HistoryReplayError("press_pull needs a part")
        point = tuple(resolved.get("point") or p.get("point") or (10.0, 5.0, 5.0))
        normal = tuple(resolved.get("normal") or p.get("normal") or (1.0, 0.0, 0.0))
        return safe.press_pull(body, point, normal, _num(p, "distance", 2.0, env)), pre_fillet
    if op == "hole":
        if body is None:
            raise HistoryReplayError("hole needs a part")
        if p.get("sketch_id") is not None:
            if p.get("style", "simple") == "tapped":
                raise HistoryReplayError("sketch circle placement does not support tapped hole callouts")
            sketch = resolved.get("projection_context", {}).get("sketches", {}).get(p["sketch_id"])
            ids = p.get("sketch_entity_ids")
            if (sketch is None or not isinstance(ids, list) or not ids
                    or any(not isinstance(ident, str) or ident not in sketch["circles"] and ident not in sketch["points"] for ident in ids)
                    or len(set(ids)) != len(ids)):
                raise HistoryReplayError("hole placement requires selected sketch circles or points")
            resolved["hole_seeds"] = []
            placement_reference = body
            for ident in ids:
                circle = sketch["circles"].get(ident)
                params = {key: value for key, value in p.items() if key not in ("sketch_id", "sketch_entity_ids")}
                params["origin"] = safe.plane_point_uv(sketch["plane"], *sketch["points"][circle["center"] if circle else ident])
                params["direction"] = [-value for value in sketch["plane"]["normal"]]
                child_params = dict(params)
                if params.get("extent") == "to_object" and params.get("target_face_point") is not None:
                    safe.hole_to_object_parameters(placement_reference, params["origin"], params["direction"],
                                                   params["target_point"], params["target_normal"], child_params.pop("target_face_point"))
                child = HistoryNode(node.id, "hole", child_params)
                child_resolved = {}
                body, pre_fillet = run_node(safe, child, child_resolved, body, pre_fillet, works, bodies=bodies, env=env)
                resolved["hole_seeds"].append({"params": params, **child_resolved})
            return body, pre_fillet
        origin = p.get("origin", [10.0, 10.0, 0.0])
        direction = p.get("direction", [0.0, 0.0, 1.0])
        if resolved.get("point"):
            origin = _vec(resolved["point"])
        if resolved.get("normal"):
            normal = _vec(resolved["normal"])
            direction = tuple(-value for value in normal) if node.query and node.query.get("kind") == "planar_face" else normal
        extent = p.get("extent", "distance")
        if extent in ("blind", "through"):
            tool, entry = safe.hole_feature_tool(body, {**p, "origin": origin, "direction": direction})
            resolved["feature_tool"], resolved["feature_entry"] = tool, entry
            return safe.apply_feature_tool(body, tool, "cut"), pre_fillet
        if extent == "to_object":
            if p.get("style", "simple") != "simple" or p.get("depth_mode", "blind") != "blind":
                raise HistoryReplayError("To Object currently supports simple holes only")
            tool, entry = safe.hole_feature_tool(body, {**p, "origin": origin, "direction": direction})
            resolved["feature_tool"], resolved["feature_entry"] = tool, entry
            return safe.apply_feature_tool(body, tool, "cut"), pre_fillet
        if extent != "distance":
            raise HistoryReplayError("hole extent must be distance or to_object")
        return (
            safe.hole(
                body,
                origin,
                direction,
                diameter=p.get("diameter", 4.0),
                depth=p.get("depth", 10.0),
                style=p.get("style", "simple"),
                depth_mode=p.get("depth_mode", "blind"),
                counterbore_diameter=p.get("counterbore_diameter"),
                counterbore_depth=p.get("counterbore_depth"),
                countersink_diameter=p.get("countersink_diameter"),
                countersink_angle=p.get("countersink_angle", 90.0),
                thread_standard=p.get("thread_standard", safe.THREAD_STANDARD),
                thread_designation=p.get("thread_designation") if p.get("style") == "tapped" else None,
                thread_pitch=p.get("thread_pitch") if p.get("style") == "tapped" else None,
                thread_fit_class=p.get("thread_fit_class", "6H"),
                thread_mode=p.get("thread_mode", "cosmetic"),
                thread_hand=p.get("thread_hand", "right"),
                thread_length=p.get("thread_length"),
                drill_tip_angle=p.get("drill_tip_angle"),
                thread_radial=resolved.get("surface", {}).get("x_axis"),
                _capture_tool=resolved,
            ),
            pre_fillet,
        )
    if op == "thread":
        if body is None or not node.query:
            raise HistoryReplayError("thread requires a selected cylindrical face")
        return (
            safe.thread(
                body,
                node.query,
                standard=p.get("standard", safe.THREAD_STANDARD),
                designation=p.get("designation", "M6x1"),
                pitch=p.get("pitch"),
                fit_class=p.get("fit_class", "6H"),
                mode=p.get("mode", "cosmetic"),
                hand=p.get("hand", "right"),
                full_length=p.get("full_length", True),
                length=p.get("length", 10.0),
                offset=p.get("offset", 0.0),
            ),
            pre_fillet,
        )
    if op == "pattern_rect":
        if body is None:
            raise HistoryReplayError("pattern_rect needs a part")
        result_mode = p.get("result_mode", "fused")
        if result_mode not in ("separate", "fused"):
            raise HistoryReplayError("pattern result_mode must be 'separate' or 'fused'")
        options = {
            "count_u": p.get("count_u", 3),
            "count_v": p.get("count_v", 2),
            "spacing_u": p.get("spacing_u", 12.0),
            "spacing_v": p.get("spacing_v", 12.0),
            "dir_u": p.get("dir_u", (1.0, 0.0, 0.0)),
            "dir_v": p.get("dir_v", (0.0, 1.0, 0.0)),
        }
        if result_mode == "separate":
            return safe.pattern_rectangular_copies(body, **options), pre_fillet
        return (
            safe.pattern_rectangular(body, **options),
            pre_fillet,
        )
    if op == "pattern_circ":
        if body is None:
            raise HistoryReplayError("pattern_circ needs a part")
        result_mode = p.get("result_mode", "fused")
        if result_mode not in ("separate", "fused"):
            raise HistoryReplayError("pattern result_mode must be 'separate' or 'fused'")
        options = {
            "count": p.get("count", 4),
            "angle_deg": p.get("angle_deg", 360.0),
            "axis_origin": p.get("axis_origin", (0.0, 0.0, 0.0)),
            "axis_dir": p.get("axis_dir", (0.0, 0.0, 1.0)),
        }
        if result_mode == "separate":
            return safe.pattern_circular_copies(body, **options), pre_fillet
        return safe.pattern_circular(body, **options), pre_fillet
    if op == "pattern_path":
        if body is None:
            raise HistoryReplayError("pattern_path needs a part")
        result_mode = p.get("result_mode", "separate")
        if result_mode not in ("separate", "fused"):
            raise HistoryReplayError("pattern result_mode must be 'separate' or 'fused'")
        options = {
            "count": p.get("count", 3),
            "path_start": p.get("path_start", (0.0, 0.0, 0.0)),
            "path_end": p.get("path_end", (24.0, 0.0, 0.0)),
            "curve": resolved.get("path_wire"),
            "orientation": p.get("orientation", "identical"),
            "reverse": p.get("reverse", False),
            "path_fraction": p.get("path_fraction", 1.0),
            "banking": p.get("banking", "minimal"), "up_vector": p.get("up_vector", [0, 0, 1]), "bank_deg": p.get("bank_deg", 0),
        }
        if result_mode == "separate":
            return safe.pattern_path_copies(body, **options), pre_fillet
        return safe.pattern_path(body, **options), pre_fillet
    if op == "unfillet_recognized":
        if body is None:
            raise HistoryReplayError("unfillet needs a part")
        return safe.remove_recognized_fillets(body), None
    if op == "unfillet_replay":
        return safe.replay_unfillet(pre_fillet), None
    if op == "plane_xy":
        works.select_plane("world-xy")
        return body, pre_fillet
    if op == "plane_xz":
        works.select_plane("world-xz")
        return body, pre_fillet
    if op == "plane_yz":
        works.select_plane("world-yz")
        return body, pre_fillet
    if op == "plane_offset":
        distance = p.get("distance", 2.0)
        face_id = resolved.get("face_id")
        reference_mode = p.get("reference_mode")
        if reference_mode == "face" or (reference_mode is None and face_id is not None):
            if face_id is None or not isinstance(node.query, dict) or node.query.get("kind") != "face":
                raise HistoryReplayError("offset plane requires a selected planar face")
            if body is None:
                raise HistoryReplayError("face offset plane needs a part")
            nxt = safe.planar_face_work_plane(body, int(face_id), distance)
        elif reference_mode == "plane" or (reference_mode is None and p.get("plane_ref")):
            if not p.get("plane_ref"):
                raise HistoryReplayError("offset plane requires a named reference plane")
            nxt = safe.offset_work_plane(works.resolve_plane(_named_reference(p["plane_ref"], "offset plane")), distance)
        elif reference_mode in (None, "current"):
            nxt = safe.offset_work_plane(plane, distance)
        else:
            raise HistoryReplayError("offset plane reference mode must be plane, face, or current")
        works.put_plane(_identified_plane(nxt, node, p.get("name") or f"plane-offset-{node.id}"))
        return body, pre_fillet
    if op == "plane_points":
        result = safe.plane_from_points(
            _xyz(works, p.get("a_ref") or p.get("a")),
            _xyz(works, p.get("b_ref") or p.get("b"), (10.0, 0.0, 0.0)),
            _xyz(works, p.get("c_ref") or p.get("c"), (0.0, 10.0, 0.0)),
            name=p.get("name") or f"plane-three-points-{node.id}",
        )
        works.put_plane(_identified_plane(result, node, result["name"]))
        return body, pre_fillet
    if op == "plane_angle":
        reference = works.resolve_plane(_named_reference(p.get("plane_ref"), "angle reference plane"))
        axis_mode = p.get("axis_mode", "named")
        if axis_mode == "named":
            axis = works.resolve_axis(_named_reference(p.get("axis_ref"), "angle axis"))
        elif axis_mode == "endpoints":
            axis = safe.axis_from_points(p.get("axis_a"), p.get("axis_b"), name=f"angle-axis-{node.id}")
        else:
            raise HistoryReplayError("angle axis must use a named axis or two endpoints")
        result = safe.plane_at_angle(reference, axis, p.get("angle_deg", 30.0), name=f"plane-angle-{node.id}")
        works.put_plane(_identified_plane(result, node, result["name"]))
        return body, pre_fillet
    if op == "plane_tangent":
        if body is None or not isinstance(node.query, dict) or node.query.get("kind") != "face":
            raise HistoryReplayError("tangent plane requires a selected face")
        face_id = resolved.get("face_id")
        if face_id is None:
            raise HistoryReplayError("tangent plane face query does not resolve")
        result = safe.tangent_plane_on_face(body, int(face_id), p.get("point"), name=f"plane-tangent-{node.id}")
        works.put_plane(_identified_plane(result, node, result["name"]))
        return body, pre_fillet
    if op == "plane_midplane":
        first = works.resolve_plane(_named_reference(p.get("plane_a_ref"), "first midplane reference"))
        second = works.resolve_plane(_named_reference(p.get("plane_b_ref"), "second midplane reference"))
        result = safe.midplane_between_planes(first, second, name=f"plane-midplane-{node.id}")
        works.put_plane(_identified_plane(result, node, result["name"]))
        return body, pre_fillet
    if op == "plane_perpendicular":
        face_id = resolved.get("face_id")
        reference_mode = p.get("reference_mode", "plane")
        if reference_mode == "face":
            if body is None or face_id is None or not isinstance(node.query, dict) or node.query.get("kind") != "face":
                raise HistoryReplayError("perpendicular plane requires a selected face")
            if p.get("point") is not None:
                result = safe.perpendicular_plane_on_face(body, int(face_id), p["point"], p.get("angle_deg", 0.0),
                                                          name=f"plane-perpendicular-{node.id}")
                works.put_plane(_identified_plane(result, node, result["name"]))
                return body, pre_fillet
            reference = safe.planar_face_work_plane(body, int(face_id))
        elif p.get("plane_ref"):
            reference = works.resolve_plane(_named_reference(p["plane_ref"], "perpendicular reference plane"))
        else:
            raise HistoryReplayError("perpendicular plane requires a named plane or planar face")
        result = safe.perpendicular_plane(
            reference,
            (p.get("direction_u", 1.0), p.get("direction_v", 0.0)),
            (p.get("u", 0.0), p.get("v", 0.0)),
            name=f"plane-perpendicular-{node.id}",
        )
        works.put_plane(_identified_plane(result, node, result["name"]))
        return body, pre_fillet
    if op == "plane_two_edges":
        first = _line_from_params(safe, works, p, "edge_a")
        second = _line_from_params(safe, works, p, "edge_b")
        result = safe.plane_through_two_lines(first, second, name=f"plane-two-edges-{node.id}")
        works.put_plane(_identified_plane(result, node, result["name"]))
        return body, pre_fillet
    if op == "plane_along_path":
        if resolved.get("path_edges") is not None:
            result = safe.plane_on_wire(resolved["path_edges"], extent_mode=p.get("extent_mode", "distance"),
                distance=p.get("distance", 5), fraction=p.get("fraction", .5), target_point=p.get("target_point"),
                name=f"plane-along-path-{node.id}")
            works.put_plane(_identified_plane(result, node, result["name"]))
            return body, pre_fillet
        path_mode = p.get("path_mode", "segment")
        if path_mode == "axis":
            axis = works.resolve_axis(_named_reference(p.get("axis_ref"), "path axis"))
            start, direction, end = axis["origin"], axis["direction"], None
        elif path_mode == "segment":
            start, direction, end = p.get("start"), None, p.get("end")
        else:
            raise HistoryReplayError("along path supports a line segment or named axis only")
        result = safe.plane_along_path(
            start,
            direction=direction,
            end=end,
            extent_mode=p.get("extent_mode", "distance"),
            distance=p.get("distance", 5.0),
            fraction=p.get("fraction", 0.5),
            target_point=p.get("target_point"),
            name=f"plane-along-path-{node.id}",
        )
        works.put_plane(_identified_plane(result, node, result["name"]))
        return body, pre_fillet
    if op == "plane_select":
        works.select_plane(p.get("plane_ref"))
        return body, pre_fillet
    if op == "plane_axis_point":
        axis = works.resolve_axis(p.get("axis_ref") or "z")
        works.put_plane(
            safe.plane_from_axis_point(
                axis,
                _xyz(works, p.get("point_ref") or p.get("point"), (1.0, 0.0, 0.0)),
                name=p.get("name") or "plane-axis",
            )
        )
        return body, pre_fillet
    if op == "plane_mid":
        works.put_plane(
            safe.midplane(
                _xyz(works, p.get("a_ref") or p.get("a")),
                _xyz(works, p.get("b_ref") or p.get("b"), (10.0, 0.0, 0.0)),
                name=p.get("name") or "midplane",
            )
        )
        return body, pre_fillet
    if op == "axis_x":
        works.put_axis(safe.work_axis("x"))
        return body, pre_fillet
    if op == "axis_y":
        works.put_axis(safe.work_axis("y"))
        return body, pre_fillet
    if op == "axis_z":
        works.put_axis(safe.work_axis("z"))
        return body, pre_fillet
    if op == "axis_points":
        works.put_axis(
            _identified_axis(
                safe.axis_from_points(
                    _xyz(works, p.get("a_ref") or p.get("a")),
                    _xyz(works, p.get("b_ref") or p.get("b"), (0.0, 0.0, 10.0)),
                    name=p.get("name") or "axis-pts",
                ),
                node,
            )
        )
        return body, pre_fillet
    if op == "axis_planes":
        works.put_axis(
            _identified_axis(
                safe.axis_from_planes(
                    works.resolve_plane(p.get("a_ref") or "world-xy"),
                    works.resolve_plane(p.get("b_ref") or "world-xz"),
                    name=p.get("name") or "axis-pln",
                ),
                node,
            )
        )
        return body, pre_fillet
    if op in ("axis_normal", "axis_analytic", "point_vertex", "point_edges", "point_center", "point_edge_plane", "point_path"):
        if body is None:
            raise HistoryReplayError(f"{op} needs a part")
        name = p.get("name") or op
        index = p.get("index", 0)
        if op == "axis_normal":
            works.put_axis(safe.axis_perpendicular_face(body, index, name))
        elif op == "axis_analytic":
            works.put_axis(safe.axis_analytic(body, index, name))
        elif op == "point_vertex":
            works.put_point(safe.point_at_vertex(body, index, name))
        elif op == "point_edges":
            works.put_point(safe.point_two_edges(body, index, p.get("other_index", 1), name))
        elif op == "point_center":
            works.put_point(safe.point_analytic_center(body, p.get("topology", "face"), index, name))
        elif op == "point_edge_plane":
            works.put_point(safe.point_edge_plane(body, index, works.resolve_plane(p.get("plane_ref", "xy")), name))
        else:
            works.put_point(safe.point_along_path(body, index, p.get("distance", 4), name))
        return body, pre_fillet
    if op == "point_planes":
        works.put_point(safe.point_three_planes(*(works.resolve_plane(p.get(key, default)) for key, default in (("a_ref", "yz"), ("b_ref", "xz"), ("c_ref", "xy"))), name=p.get("name", op)))
        return body, pre_fillet
    if op == "ucs":
        system = safe.user_coordinate_system(_xyz(works, p.get("origin_ref") or p.get("origin")), p.get("x", (1, 0, 0)), p.get("y", (0, 1, 0)), p.get("name", "ucs"))
        works.systems[system["name"]] = system
        works.put_point(safe.work_point(system["origin"], system["name"]))
        for key in ("x", "y", "z"):
            works.put_axis(dict(name=system["name"] + "-" + key, kind="ucs", origin=system["origin"], direction=system[key + "dir"]))
        return body, pre_fillet
    if op == "axis_edge":
        if body is None:
            raise HistoryReplayError("axis_edge needs a part")
        edge_id = p.get("index", (resolved.get("edge_ids") or [0])[0])
        works.put_axis(_identified_axis(
            safe.axis_from_edge(body, int(edge_id), name=p.get("name") or "axis-edge"), node
        ))
        return body, pre_fillet
    if op == "point_origin":
        works.put_point(safe.work_point((0.0, 0.0, 0.0), name="origin"))
        return body, pre_fillet
    if op == "point_xyz":
        works.put_point(
            safe.work_point(_vec(p.get("origin") or (5.0, 5.0, 5.0)), name=p.get("name") or "pt")
        )
        return body, pre_fillet
    if op == "point_mid":
        works.put_point(
            safe.point_midpoint(
                _xyz(works, p.get("a_ref") or p.get("a")),
                _xyz(works, p.get("b_ref") or p.get("b"), (10.0, 0.0, 0.0)),
                name=p.get("name") or "midpoint",
            )
        )
        return body, pre_fillet
    if op == "point_intersect":
        works.put_point(
            safe.point_axis_plane(
                works.resolve_axis(p.get("axis_ref") or "z"),
                works.resolve_plane(p.get("plane_ref") or "world-xy"),
                name=p.get("name") or "intersect",
            )
        )
        return body, pre_fillet
    if op == "sketch3d":
        try:
            works.sketch3d[node.id] = _sketch3d.evaluate_sketch(
                p, body, edge_lister=lambda raw: safe._unique_edge_polylines(raw, 0.2)[1]
            )
        except _sketch3d.Sketch3DError as exc:
            raise HistoryReplayError(f"3D sketch {node.id}: {exc}") from exc
        return body, pre_fillet
    if op in PLANAR_SKETCH_OPS:
        if op in INSERT_SKETCH_OPS:
            reference = p.get("plane_ref", "world-xy")
            if not isinstance(reference, str):
                raise ValueError("insert sketch must name a work plane")
            imported = _insert.imported_sketch(p, op, works.resolve_plane(reference), _sketch)
            p.update(imported)
        if p.get("plane_ref"):
            plane = works.resolve_plane(_named_reference(p["plane_ref"], "sketch plane"))
        sk = _sketch_doc(p, plane)
        if p.get("plane_ref"):
            sk["plane"] = copy.deepcopy(plane)
        if any("mode" in row for row in sk.get("projected", {}).values()):
            if p.get("plane_ref"):
                node.params["plane"] = copy.deepcopy(plane)
            _sketch._tools()._projection().refresh(sk, resolved["projection_context"], _sketch)
        solved = _sketch.solve(sk, refine_accepted=refine_sketch)
        if not solved.get("ok"):
            raise HistoryReplayError(solved.get("diagnosis") or "sketch solve failed")
        keys = (*_sketch.ENTITY_COLLECTIONS, "construction", "centerlines", "tool_parameters", "constraints", "parameters")
        optional = {"arcs", "ellipses", "conics", "texts", "construction", "centerlines", "tool_parameters"}
        node.params.update({k: copy.deepcopy(sk[k]) for k in keys
                            if k in sk and (k not in optional or k in p or sk[k])})
        node.params["_solved"] = {
            k: copy.deepcopy(solved.get(k)) for k in (
                "status", "dof", "can_drag", "ok", "diagnosis", "residual", "rank",
                "constraint_residuals", "constraint_row_residuals", "conflict_constraint_ids",
                "redundant_constraint_ids", "conflict_analysis", "failure_type",
            )
        }
        used = sk.get("plane") or plane
        if p.get("plane_ref"):
            node.params["plane"] = json.loads(json.dumps(used))
        works.plane = used
        return body, pre_fillet
    if op in ("sketch_extrude", "sketch_revolve"):
        source = resolved.get("projection_context", {}).get("sketches", {}).get(p.get("source_sketch_id"))
        snapshot = source or p.get("sketch") or p
        linked_plane_ref = None
        if p.get("source_sketch_id") and isinstance(snapshot, dict):
            linked_plane_ref = snapshot.get("plane_ref")
        if linked_plane_ref:
            plane = works.resolve_plane(_named_reference(linked_plane_ref, "source sketch plane"))
        elif p.get("plane_ref"):
            plane = works.resolve_plane(_named_reference(p["plane_ref"], "feature plane"))
        sk = _sketch_doc(snapshot, plane)
        if isinstance(p.get("sketch"), dict) and p["sketch"].get("_document_parameters"):
            sk["_document_parameters"] = copy.deepcopy(p["sketch"]["_document_parameters"])
        if source and any("mode" in row for row in source.get("projected", {}).values()):
            node.params["sketch"] = copy.deepcopy(sk)
        sk.setdefault("splines", {})
        sk.setdefault("projected", {})
        if linked_plane_ref or p.get("plane_ref"):
            sk["plane"] = copy.deepcopy(plane)
        solved = _sketch.solve(sk)
        if not solved.get("ok"):
            raise HistoryReplayError(solved.get("diagnosis") or "sketch solve failed")
        used = sk.get("plane") or plane
        if ("region_ids" not in p and "result_mode" not in p) or not safe.occt_available():
            if p.get("region_ids") is not None and not safe.occt_available():
                raise HistoryReplayError("region selection requires native OCCT")
            return _legacy_sketch_feature(safe, op, p, sk, used, works, resolved)
        axis_origin = axis_dir = None
        if p.get("axis_ref"):
            axis = works.resolve_axis(p["axis_ref"])
            axis_origin, axis_dir = axis["origin"], axis["direction"]
        elif op == "sketch_revolve" and (used is None or used.get("kind") == "xy"):
            used = safe.work_plane("xz")
            sk["plane"] = used
        regions = safe.sketch_regions(sk)
        tools, resolved["profile_ids"] = safe.sweep_sketch_regions(regions, region_ids=p.get("region_ids"), plane=used,
            distance=p.get("distance", 4), direction=axis_dir, revolve=op == "sketch_revolve",
            angle_deg=p.get("angle_deg", 360), axis_origin=axis_origin, axis_dir=axis_dir)
        operation = p.get("operation", "new_body")
        if operation not in ("new_body", "cut", "join"):
            raise HistoryReplayError("sketch feature operation must be new_body, cut, or join")
        if op == "sketch_revolve" and operation != "new_body":
            raise HistoryReplayError("revolve uses new bodies; use result_mode=fused to group selected regions")
        mode = p.get("result_mode", "separate")
        if mode not in ("separate", "fused"):
            raise HistoryReplayError("sketch result_mode must be separate or fused")
        if operation == "new_body" and mode == "separate":
            return tools, None
        tool = tools[0]
        for item in tools[1:]:
            tool = safe.boolean_union(tool, item)
        resolved["feature_tool"] = tool
        return (safe.apply_feature_tool(body, tool, operation) if operation != "new_body" else tool), None
    raise HistoryReplayError(f"unknown op {op!r}")


def _sketch_doc(raw, plane) -> dict:
    if isinstance(raw, dict) and (raw.get("points") or raw.get("texts")):
        sk = copy.deepcopy(raw)
        for collection in ("points", "lines", "circles"):
            sk.setdefault(collection, {})
        sk.setdefault("plane", copy.deepcopy(plane))
        sk.setdefault("splines", {})
        sk.setdefault("projected", {})
        sk.setdefault("constraints", [])
        sk.setdefault("parameters", {})
        return sk
    return _sketch.default_extrude_sketch(plane)


class HistoryNode:
    def __init__(
        self,
        id: str,
        op: str,
        params: dict,
        query: dict | None = None,
        parents: list[str] | None = None,
    ):
        self.id = id
        self.op = op
        self.params = params
        self.query = query
        self.parents = list(parents or [])

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "op": self.op,
            "params": copy.deepcopy(self.params),
            "query": copy.deepcopy(self.query),
            "parents": list(self.parents),
            "editable": [name for name in EDITABLE.get(self.op, ())
                         if self.op not in NATIVE_SCHEMAS or name in self.params],
            "editable_fields": copy.deepcopy(EDITABLE_FIELDS.get(self.op, {})),
        }


class HistoryDAG:
    """Single-part command DAG with replay-derived solid bodies."""

    def __init__(self, safe=None):
        self.safe = safe or _load_safe()
        self.nodes: dict[str, HistoryNode] = {}
        self.order: list[str] = []
        self._next_id = 1
        self.body = None
        self.bodies: dict[str, Any] = {}
        self.body_ops: dict[str, str] = {}
        self.body_meshes: dict[str, dict] = {}
        self.mesh_bodies: dict[str, dict] = {}
        self.mesh_operation_results: dict[str, dict] = {}
        self.forms: dict[str, dict] = {}
        self.form_meshes: dict[str, dict] = {}
        self.active_form_id: str | None = None
        self.active_body_id: str | None = None
        self.scene_bbox: dict | None = None
        self.works = WorkBook(self.safe)
        self.plane = self.works.plane
        self.axis = self.works.axis
        self.point = self.works.point
        self.mesh: dict | None = None
        self.selection: dict | None = None
        self.topology_revision: str | None = None
        self.last_error: str | None = None
        self.failed_at: dict | None = None
        self._pre_fillet = None
        self._pre_fillets: dict[str, Any] = {}
        self.incremental_rebuild = True
        self._node_memo: dict[str, tuple] = {}
        self.node_evaluations: dict[str, int] = {}
        self.recomputed: list[str] = []
        self.canvases: dict[str, dict] = {}
        self.sheet_metal = _sheet.empty_state()
        self.sheet_metal_payload = {"rules": {}, "tables": {}, "sheets": [], "flat_patterns": []}

    def _new_id(self) -> str:
        nid = f"n{self._next_id}"
        self._next_id += 1
        return nid

    def _retain(self, pred) -> None:
        kept = [nid for nid in self.order if pred(self.nodes[nid])]
        referenced = set()
        dependent_indexes = []
        for nid in kept:
            node = self.nodes[nid]
            if node.params.get("path_edges") or node.params.get("sketch_path"):
                dependent_indexes.append(self.order.index(nid))
            if node.params.get("picked_refs"):
                dependent_indexes.append(self.order.index(nid))
                referenced.update(ref.get("body_id") for ref in node.params["picked_refs"].values() if isinstance(ref, dict) and isinstance(ref.get("body_id"), str))
            for projection in node.params.get("projected", {}).values():
                if projection.get("linked"):
                    for source in projection.get("sources", []):
                        for key in ("body_id", "sketch_id"):
                            if isinstance(source.get(key), str):
                                referenced.add(source[key])
            if node.op == "combine" and isinstance(node.params, dict):
                target = node.params.get("target_body_id")
                tools = node.params.get("tool_body_ids")
                if isinstance(target, str):
                    referenced.add(target)
                if isinstance(tools, list):
                    referenced.update(tool for tool in tools if isinstance(tool, str))
            body_id = node.params.get("body_id") if isinstance(node.params, dict) else None
            if node.query is not None and isinstance(body_id, str):
                referenced.add(body_id)
                dependent_indexes.append(self.order.index(nid))
        indexes = [self.order.index(body_id) for body_id in referenced if body_id in self.order]
        indexes.extend(dependent_indexes)
        if indexes:
            protected = set(self.order[: max(indexes) + 1])
            kept_ids = set(kept) | protected
            kept = [nid for nid in self.order if nid in kept_ids]
        self.nodes = {nid: self.nodes[nid] for nid in kept}
        self.order = kept
        for index, nid in enumerate(kept):
            self.nodes[nid].parents = [] if index == 0 else [kept[index - 1]]
        table = self._configuration_table()
        columns = table.get("feature_columns", [])
        if columns:
            retained = [column for column in columns if column["node_id"] in self.nodes]
            if len(retained) != len(columns):
                self._set_configuration_table(self._with_feature_columns(table, retained))
        table = self._configuration_table()
        retained = _configurations.retain_aspect_targets(table, self.nodes.keys())
        if retained != table:
            self._set_configuration_table(retained)
        self.selection = None

    def to_list(self) -> list[dict]:
        return [self.nodes[nid].as_dict() for nid in self.order]

    @property
    def checkpoint(self) -> HistoryNode | None:
        root = self.nodes[self.order[0]] if self.order else None
        return root if root is not None and root.op in SNAPSHOT_OPS else None

    @property
    def modeling_mode(self) -> str:
        root = self.checkpoint
        return "direct" if root is not None and root.op == "direct_model" else "parametric"

    def timeline(self) -> list[dict]:
        if self.modeling_mode == "direct":
            return []
        return [
            {**node.as_dict(), "params": {}} if node.op == "base_feature" else node.as_dict()
            for node in (self.nodes[nid] for nid in self.order)
        ]

    def body_operation(self, body_id: str) -> str:
        node = self.nodes.get(body_id.split(":result:")[0])
        return node.op if node is not None else self.body_ops.get(body_id, "solid_body")

    def freeze_geometry(self, op: str, *, retain_checkpoint_id: bool = False) -> None:
        if self.forms:
            raise HistoryReplayError("modeling modes do not support Form/T-spline bodies")
        if self.sheet_metal["sheets"]:
            raise HistoryReplayError("modeling modes do not support sheet-metal bodies")
        if any(body.backend != "occt" or body.kind != "solid" for body in self.bodies.values()):
            raise HistoryReplayError("modeling modes require native OCCT solids, not surface or curve bodies")
        node_id = self.order[0] if retain_checkpoint_id else self._new_id()
        params = {
            "bodies": [
                {"id": body_id, "brep": self.safe.freeze_solid(body),
                 "native_exact": body.native_exact, "operation": self.body_operation(body_id)}
                for body_id, body in self.bodies.items()
            ],
            "active_body_id": self.active_body_id,
            "next_id": self._next_id,
        }
        if self.mesh_bodies:
            params["mesh_bodies"] = copy.deepcopy(self.mesh_bodies)
        self.load_definitions([
            {"id": node_id, "op": op, "params": params, "query": None, "parents": []}
        ])

    @staticmethod
    def _validate_checkpoint(index, node_id, op, params, query, count):
        if index != 0 or query is not None or (op == "direct_model" and count != 1):
            raise HistoryReplayError("invalid modeling checkpoint placement")
        if set(params) - {"bodies", "active_body_id", "next_id", "mesh_bodies"} or not {"bodies", "active_body_id", "next_id"} <= set(params):
            raise HistoryReplayError("invalid modeling checkpoint fields")
        bodies = params["bodies"]
        if type(bodies) is not list or not bodies or len(bodies) > 1000:
            raise HistoryReplayError("invalid checkpoint body list")
        ids = set()
        size = 0
        for body in bodies:
            if type(body) is not dict or set(body) - {"id", "brep", "native_exact", "operation"} or not {"id", "brep"} <= set(body):
                raise HistoryReplayError("invalid checkpoint body")
            if "native_exact" in body and type(body["native_exact"]) is not bool:
                raise HistoryReplayError("invalid checkpoint native exactness")
            if "operation" in body and (type(body["operation"]) is not str or body["operation"] not in ALL_OPS + ("solid_body",)):
                raise HistoryReplayError("invalid checkpoint body operation")
            body_id = body["id"]
            if (type(body_id) is not str or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_:-]{0,127}", body_id)
                    or body_id == node_id or body_id in ids or type(body["brep"]) is not str):
                raise HistoryReplayError("invalid checkpoint body identity or solid")
            ids.add(body_id)
            size += len(body["brep"])
        meshes = params.get("mesh_bodies", {})
        if type(meshes) is not dict or len(meshes) > 1000:
            raise HistoryReplayError("invalid checkpoint mesh bodies")
        for body_id, mesh in meshes.items():
            if (type(body_id) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", body_id)
                    or body_id in ids or body_id == node_id):
                raise HistoryReplayError("invalid checkpoint mesh identity")
            _mesh_import.validate_canonical_mesh(mesh)
        if size > 4 * 1024 * 1024:
            raise HistoryReplayError("modeling checkpoint exceeds 4 MiB")
        active_id, next_id = params["active_body_id"], params["next_id"]
        if type(active_id) is not str or active_id not in ids:
            raise HistoryReplayError("checkpoint references a missing active body")
        highest = max(
            (int(nid[1:]) for nid in ids | set(meshes) | {node_id} if re.fullmatch(r"n[0-9]+", nid)),
            default=0,
        )
        if type(next_id) is not int or not highest < next_id < 10**63:
            raise HistoryReplayError("invalid checkpoint node counter")
        return ids | set(meshes)

    @staticmethod
    def _validate_source_sketch_reference(
        node_id: str, op: str, params: dict, latest_sketch_id: str | None
    ) -> None:
        if "source_sketch_id" not in params:
            return
        source_sketch_id = params["source_sketch_id"]
        if (
            op not in ("sketch_extrude", "sketch_revolve")
            or not isinstance(source_sketch_id, str)
            or source_sketch_id != latest_sketch_id
            or not isinstance(params.get("sketch"), dict)
        ):
            raise HistoryReplayError(
                f"history node {node_id!r} has an invalid source sketch reference"
            )

    def _validate_source_sketch_references(self) -> None:
        latest_sketch_id = None
        for node_id in self.order:
            node = self.nodes[node_id]
            self._validate_source_sketch_reference(
                node_id, node.op, node.params, latest_sketch_id
            )
            if node.op in PLANAR_SKETCH_OPS:
                latest_sketch_id = node_id

    def load_definitions(self, definitions: list[dict], active_body_id: str | None = None, *, use_cache: bool = False, validate_only: bool = False, replay_artifact=None) -> dict:
        if not isinstance(definitions, list):
            raise HistoryReplayError("history must be a list")
        if len(definitions) > 1000:
            raise HistoryReplayError("history exceeds 1000 nodes")
        nodes: dict[str, HistoryNode] = {}
        order: list[str] = []
        latest_sketch_id = None
        embedded_brep_bytes = 0
        embedded_brep_count = 0
        checkpoint_body_ids = set()
        for index, row in enumerate(definitions):
            if not isinstance(row, dict):
                raise HistoryReplayError(f"history node {index} must be an object")
            nid, op = row.get("id"), row.get("op")
            if not isinstance(nid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", nid):
                raise HistoryReplayError(f"history node {index} has an invalid id")
            if nid in nodes or nid in checkpoint_body_ids:
                raise HistoryReplayError(f"duplicate history node id {nid!r}")
            if op == PARAMETER_NODE or nid == PARAMETER_NODE:
                if index != 0 or op != PARAMETER_NODE or nid != PARAMETER_NODE:
                    raise HistoryReplayError("document parameters must be the first history node")
            elif op not in ALL_OPS + SNAPSHOT_OPS:
                raise HistoryReplayError(f"history node {nid!r} has unknown op {op!r}")
            params, query, parents = row.get("params"), row.get("query"), row.get("parents")
            if not isinstance(params, dict):
                raise HistoryReplayError(f"history node {nid!r} params must be an object")
            if op == "import_step":
                embedded_brep_count += 1
                if embedded_brep_count > self.safe.MAX_STEP_SOLIDS:
                    raise HistoryReplayError(
                        f"import_step history exceeds the {self.safe.MAX_STEP_SOLIDS}-solid limit"
                    )
                if set(params) != {"brep", "units", "new_body"}:
                    raise HistoryReplayError(
                        "import_step requires only brep, units, and new_body"
                    )
                if type(params.get("brep")) is not str:
                    raise HistoryReplayError("import_step BRep payload must be a base64 string")
                if params.get("units") != "mm" or params.get("new_body") is not True:
                    raise HistoryReplayError(
                        "import_step requires mm units and a separate new body"
                    )
                try:
                    raw_brep = base64.b64decode(params["brep"].encode("ascii"), validate=True)
                except (UnicodeEncodeError, binascii.Error, ValueError) as exc:
                    raise HistoryReplayError(
                        "import_step BRep payload must be valid base64"
                    ) from exc
                if not raw_brep or len(raw_brep) > self.safe.MAX_EMBEDDED_BREP_BYTES:
                    raise HistoryReplayError(
                        "import_step BRep exceeds the 5 MiB per-body limit"
                    )
                embedded_brep_bytes += len(raw_brep)
                if embedded_brep_bytes > self.safe.MAX_EMBEDDED_BREP_BYTES:
                    raise HistoryReplayError(
                        "import_step embedded BReps exceed the 5 MiB total limit"
                    )
            if op == PARAMETER_NODE and "configurations" in params:
                _configurations.validate(params["configurations"], parameter_rows)
                if "rows" in params:
                    parameter_rows(params["rows"])
            self._validate_source_sketch_reference(nid, op, params, latest_sketch_id)
            if op in SNAPSHOT_OPS:
                checkpoint_body_ids = self._validate_checkpoint(
                    index, nid, op, params, query, len(definitions)
                )
            if query is not None and not isinstance(query, dict):
                raise HistoryReplayError(f"history node {nid!r} query must be an object or null")
            expected = [] if index == 0 else [order[-1]]
            if parents != expected:
                raise HistoryReplayError(
                    f"history node {nid!r} parents must be {expected!r}"
                )
            nodes[nid] = HistoryNode(
                nid,
                op,
                copy.deepcopy(params),
                copy.deepcopy(query),
                list(parents),
            )
            order.append(nid)
            if op in PLANAR_SKETCH_OPS:
                latest_sketch_id = nid
        self.nodes = nodes
        self.order = order
        self._validate_configuration_columns()
        self._validate_configuration_aspects()
        numeric_ids = [int(match.group(1)) for nid in order if (match := re.fullmatch(r"n(\d+)", nid))]
        self._next_id = max(numeric_ids, default=0) + 1
        if self.checkpoint is not None:
            self._next_id = max(self._next_id, self.checkpoint.params["next_id"])
        self.selection = None
        self.active_body_id = active_body_id
        self.last_error = None
        self._restored_from_embed = False
        self._local_replay_cache_key = None
        self._local_replay_geometry = {}
        if validate_only:
            return empty_mesh()
        key = _replay_cache.key_for(self) if use_cache else None
        if _replay_cache.restore(self, key):
            return self.mesh
        if _replay_cache.restore_embed(self, replay_artifact):
            self._restored_from_embed = True
            return self.mesh
        mesh = self.rebuild()
        _replay_cache.store(self, key)
        return mesh

    def _snapshot(self) -> dict:
        return {
            "nodes": copy.deepcopy(self.nodes),
            "order": list(self.order),
            "next_id": self._next_id,
            "body": self.body,
            "bodies": dict(self.bodies),
            "body_ops": dict(self.body_ops),
            "body_meshes": copy.deepcopy(self.body_meshes),
            "mesh_bodies": copy.deepcopy(self.mesh_bodies),
            "mesh_operation_results": copy.deepcopy(self.mesh_operation_results),
            "forms": copy.deepcopy(self.forms),
            "form_meshes": copy.deepcopy(self.form_meshes),
            "active_form_id": self.active_form_id,
            "active_body_id": self.active_body_id,
            "replay_active_body_id": getattr(self, "_replay_active_body_id", self.active_body_id),
            "scene_bbox": copy.deepcopy(self.scene_bbox),
            "plane": copy.deepcopy(self.plane),
            "axis": copy.deepcopy(self.axis),
            "point": copy.deepcopy(self.point),
            "mesh": copy.deepcopy(self.mesh),
            "selection": copy.deepcopy(self.selection),
            "topology_revision": self.topology_revision,
            "pre_fillet": self._pre_fillet,
            "pre_fillets": dict(self._pre_fillets),
            "sheet_metal": copy.deepcopy(self.sheet_metal),
            "sheet_metal_payload": copy.deepcopy(self.sheet_metal_payload),
            "works": copy.deepcopy({
                "planes": self.works.planes,
                "axes": self.works.axes,
                "points": self.works.points,
                "systems": self.works.systems,
                "sketch3d": self.works.sketch3d,
                "plane": self.works.plane,
                "axis": self.works.axis,
                "point": self.works.point,
            }),
            "last_error": self.last_error,
            "failed_at": copy.deepcopy(self.failed_at),
            "canvases": copy.deepcopy(self.canvases),
            "node_memo": dict(self._node_memo),
            "node_evaluations": dict(self.node_evaluations),
            "recomputed": list(getattr(self, "recomputed", [])),
        }

    def _restore(self, snap: dict) -> None:
        self._node_memo = dict(snap.get("node_memo", self._node_memo))
        self.node_evaluations = dict(snap.get("node_evaluations", self.node_evaluations))
        self.recomputed = list(snap.get("recomputed", getattr(self, "recomputed", [])))
        self.nodes = snap["nodes"]
        self.order = snap["order"]
        self._next_id = snap["next_id"]
        self.body = snap["body"]
        self.bodies = snap["bodies"]
        self.body_ops = snap["body_ops"]
        self.body_meshes = snap["body_meshes"]
        self.mesh_bodies = snap.get("mesh_bodies", {})
        self.mesh_operation_results = snap.get("mesh_operation_results", {})
        self.forms = snap["forms"]
        self.form_meshes = snap["form_meshes"]
        self.active_form_id = snap["active_form_id"]
        self.active_body_id = snap["active_body_id"]
        self._replay_active_body_id = snap.get("replay_active_body_id", self.active_body_id)
        self.scene_bbox = snap["scene_bbox"]
        self.plane = snap["plane"]
        self.axis = snap.get("axis") or self.safe.work_axis("z")
        self.point = snap.get("point") or self.safe.work_point((0.0, 0.0, 0.0), name="origin")
        self.mesh = snap["mesh"]
        self.selection = snap["selection"]
        self.topology_revision = snap["topology_revision"]
        self._pre_fillet = snap["pre_fillet"]
        self._pre_fillets = snap["pre_fillets"]
        self.sheet_metal = snap["sheet_metal"]
        self.sheet_metal_payload = snap["sheet_metal_payload"]
        work_snap = snap["works"]
        self.works.planes = work_snap["planes"]
        self.works.axes = work_snap["axes"]
        self.works.points = work_snap["points"]
        self.works.systems = work_snap["systems"]
        self.works.sketch3d = work_snap["sketch3d"]
        self.works.plane = work_snap["plane"]
        self.works.axis = work_snap["axis"]
        self.works.point = work_snap["point"]
        self.plane = self.works.plane
        self.axis = self.works.axis
        self.point = self.works.point
        self.last_error = snap["last_error"]
        self.failed_at = copy.deepcopy(snap.get("failed_at"))
        self.canvases = snap["canvases"]

    def _run_form(self, node, forms, bodies):
        p = copy.deepcopy(node.params)
        op = node.op
        p.pop("name", None)

        def body(body_id):
            if not isinstance(body_id, str) or body_id not in bodies:
                raise HistoryReplayError(f"{op} references missing body id {body_id!r}")
            return bodies[body_id]

        def form(form_id):
            if not isinstance(form_id, str) or form_id not in forms:
                raise HistoryReplayError(f"{op} references missing form id {form_id!r}")
            return forms[form_id]

        if op in ("form_modify", "form_to_brep", "form_finish", "form_edit"):
            form_id = p.pop("form_id", None)
            cage = form(form_id)
            if op == "form_to_brep":
                bodies[node.id] = _form.form_to_brep(cage, converter=self.safe.tspline_patches_to_solid, **p)
                del forms[form_id]
                return node.id, None
            if op == "form_modify":
                other_id = p.pop("form_id_b", None)
                other = form(other_id) if other_id is not None else None
                command = p.get("command")
                if other_id == form_id:
                    raise HistoryReplayError("form_modify: second form must be different")
                if other is not None and command not in ("bridge", "merge_edge"):
                    raise HistoryReplayError("form_modify: second form is only valid for bridge or merge_edge")
                if command in ("match", "pull"):
                    body(p.get("body_id"))
                forms[form_id] = _form.form_modify(
                    cage, other=other,
                    edge_sampler=lambda bid, eid, count: self.safe.edge_polyline(body(bid), eid, count),
                    projector=lambda bid, points: self.safe.closest_points_on_body(body(bid), points),
                    **p,
                )
                if other_id is not None:
                    del forms[other_id]
            else:
                forms[form_id] = getattr(_form, op)(cage, **p)
            return None, form_id
        if op == "form_from_brep_face":
            target = body(p.pop("body_id", None))
            cage = _form.form_from_brep_face(target, sampler=self.safe.face_uv_grid, **p)
        else:
            cage = getattr(_form, op)(**p)
        forms[node.id] = cage
        return None, node.id

    def _node_memo_key(self, node, resolved: dict, target_body) -> str | None:
        """Input fingerprint of a standalone primitive node, whose result depends only on its own resolved
        parameters (not on upstream bodies or work features). Other nodes always re-execute."""
        new_body = node.params.get("new_body") is True
        if node.op not in MEMO_OPS or (new_body and node.op != "box") or (
            target_body is not None and not new_body
        ):
            return None
        inputs = {k: v for k, v in resolved.items() if k != "projection_context"}
        try:
            return json.dumps([id(self.safe), node.op, node.params, node.query, inputs], sort_keys=True, allow_nan=False)
        except (TypeError, ValueError):
            return None

    def rebuild(self, *, refine_sketch_ids=None, sync_sketch_ids=None, project_picks=None) -> dict:
        memo, evaluations = dict(self._node_memo), dict(self.node_evaluations)
        recomputed = list(getattr(self, "recomputed", []))
        try:
            result = self._rebuild_nodes(
                refine_sketch_ids=refine_sketch_ids,
                sync_sketch_ids=sync_sketch_ids,
                project_picks=project_picks,
            )
        except Exception:
            self._node_memo, self.node_evaluations, self.recomputed = memo, evaluations, recomputed
            raise
        self._node_memo = {nid: entry for nid, entry in self._node_memo.items() if nid in self.nodes}
        return result

    def _rebuild_nodes(self, *, refine_sketch_ids=None, sync_sketch_ids=None, project_picks=None) -> dict:
        refine_sketch_ids = set(refine_sketch_ids or ())
        sync_sketch_ids = set(sync_sketch_ids or ())
        self._validate_source_sketch_references()
        self.recomputed = []
        parameters = self.document_parameters()
        env = {name: row["value"] for name, row in parameters.items() if row.get("type") == "number"}
        overrides = self._feature_overrides()
        aspects = self.active_aspects()
        suppressed = set(aspects["suppressed"])
        if project_picks is not None and project_picks[0] in suppressed:
            raise ProjectEdgeBindingError("Project requires an unsuppressed sketch")
        requested_active = self.active_body_id
        bodies: dict[str, Any] = {}
        body_ops: dict[str, str] = {}
        forms = {}
        replay_form = None
        pre_fillets: dict[str, Any] = {}
        thread_overlays: dict[str, list[dict]] = {}
        thread_callouts: dict[str, list[dict]] = {}
        feature_seeds: dict[str, tuple] = {}
        path_sketches: dict[str, dict] = {}
        mesh_bodies: dict[str, dict] = {}
        mesh_operation_results: dict[str, dict] = {}
        converted_body_ids: set[str] = set()
        replay_active: str | None = None
        works = WorkBook(self.safe)
        sketches = path_sketches
        canvases = {}
        sheet_state = _sheet.empty_state()
        for nid in self.order:
            node = self.nodes[nid]
            if node.op == PARAMETER_NODE or nid in suppressed:
                continue
            original_sketch = copy.deepcopy(node.params) if nid in sync_sketch_ids else None
            resolved: dict = {}
            try:
                replay_node = copy.copy(node)
                replay_node.params = dict(node.params)
                for field in EDITABLE.get(node.op, ()):
                    expression = overrides.get((nid, field), node.params.get(field))
                    if (nid, field) in overrides or (
                        isinstance(expression, str) and model_parameter_unit(field) is not None
                    ):
                        replay_node.params[field] = self._model_value(field, expression, parameters)
                if node.op in PLANAR_SKETCH_OPS:
                    replay_node.params = resolve_sketch_inputs(node.params, parameters)
                    if project_picks is not None and nid == project_picks[0]:
                        _, viewport_bodies, projection_ids = project_picks
                        try:
                            _sketch._tools()._projection().bind_edge_picks(
                                replay_node.params, projection_ids, self.safe, viewport_bodies, bodies,
                            )
                        except ValueError as exc:
                            raise ProjectEdgeBindingError(str(exc)) from exc
                    resolve_sketch_text(replay_node.params, parameters)
                elif node.op in ("sketch_extrude", "sketch_revolve"):
                    if isinstance(node.params.get("sketch"), dict):
                        replay_node.params["sketch"] = resolve_sketch_inputs(node.params["sketch"], parameters)
                        resolve_sketch_text(replay_node.params["sketch"], parameters)
                if node.op == "pattern_feature":
                    target_id = replay_node.params.get("body_id", replay_active)
                    seed_id = replay_node.params.get("seed_feature_id") or replay_node.params.get("seed_hole_id")
                    if replay_node.params.get("seed_feature_id") and replay_node.params.get("seed_hole_id") and replay_node.params["seed_feature_id"] != replay_node.params["seed_hole_id"]:
                        raise HistoryReplayError("feature pattern seed references disagree")
                    seed = feature_seeds.get(seed_id) if isinstance(seed_id, str) else None
                    if seed is None or seed[0] != target_id or target_id not in bodies:
                        raise HistoryReplayError("feature pattern requires an earlier supported feature on the active body")
                    captured = self.safe.capture_feature_seed(seed[1], seed[2], seed[3], seed[4], seed[5])
                    curve = resolve_path_wire(self.safe, replay_node.params, bodies, path_sketches) if replay_node.params.get("layout") == "path" else None
                    bodies[target_id] = self.safe.pattern_feature(bodies[target_id], captured, replay_node.params, curve)
                    pre_fillets[target_id] = None
                    replay_active = target_id
                    continue
                if node.op == "insert_canvas":
                    inserted = _insert.canvas(node.params, works, bodies, self.safe)
                    node.params.update(copy.deepcopy(inserted))
                    canvases[nid] = {"id": nid, **inserted}
                    continue
                if node.op == "calibrate_canvas":
                    scale = _insert.calibration(node.params, canvases)
                    canvases[node.params["canvas_id"]]["scale_mm_per_px"] = scale
                    continue
                if node.op == "mesh_insert":
                    if node.query is not None:
                        raise HistoryReplayError("mesh_insert does not accept a geometric selection query")
                    mesh_bodies[nid] = _mesh_import.face_groups_to_named(node.params)
                    node.params = copy.deepcopy(mesh_bodies[nid])
                    continue
                if node.op in MESH_PROCESSING_OPS:
                    if node.query is not None:
                        raise HistoryReplayError(f"{node.op} does not accept a geometric selection query")
                    outcome = replay_mesh_operation(node.op, nid, node.params, mesh_bodies, bodies)
                    mesh_operation_results[nid] = outcome
                    if outcome["solid_body_ids"]:
                        replay_active = outcome["solid_body_ids"][0]
                        converted_body_ids.add(replay_active)
                        pre_fillets[replay_active] = None
                    continue
                if node.op in FORM_OPS:
                    created_body, replay_form = self._run_form(replay_node, forms, bodies)
                    if created_body is not None:
                        replay_active = created_body
                        body_ops[created_body] = node.op
                        pre_fillets[created_body] = None
                    continue
                if node.op in _sheet.OPS:
                    if node.query is not None:
                        raise HistoryReplayError("sheet-metal operations do not accept selection queries")
                    sheet_state["sheets"] = {key: value for key, value in sheet_state["sheets"].items() if key in bodies}
                    changed_body = _sheet.replay(node.op, replay_node.params, nid, sheet_state, bodies, self.safe)
                    if changed_body is not None:
                        pre_fillets[changed_body] = None
                        replay_active = changed_body
                        body_ops[changed_body] = node.op
                    continue
                if node.op in SNAPSHOT_OPS:
                    bodies = {
                        row["id"]: self.safe.thaw_solid(row["brep"], native_exact=row.get("native_exact", True))
                        for row in node.params["bodies"]
                    }
                    body_ops = {row["id"]: row.get("operation", "solid_body") for row in node.params["bodies"]}
                    pre_fillets = {ident: None for ident in bodies}
                    mesh_bodies = copy.deepcopy(node.params.get("mesh_bodies", {}))
                    replay_active = node.params["active_body_id"]
                    continue
                if node.op == "combine":
                    params = validate_combine_params(node.params)
                    result = combine_bodies(self.safe, bodies, params)
                    target_id = params["target_body_id"]
                    bodies[target_id] = result
                    sheet_state["sheets"].pop(target_id, None)
                    pre_fillets[target_id] = None
                    if not params["keep_tools"]:
                        for tool_id in params["tool_body_ids"]:
                            del bodies[tool_id]
                            body_ops.pop(tool_id, None)
                            sheet_state["sheets"].pop(tool_id, None)
                            pre_fillets.pop(tool_id, None)
                    replay_active = target_id
                    continue
                if node.op in NATIVE_SURFACE_OPS:
                    ids = node.params.get("source_body_ids") or []
                    missing = [ident for ident in ids if ident not in bodies]
                    if missing:
                        raise HistoryReplayError(f"{node.op} references missing body id {missing[0]!r}")
                    results = self.safe.native_surface_op(node.op, node.params, {ident: bodies[ident] for ident in ids})
                    if not node.params.get("keep_sources", DEFAULT_PARAMS[node.op].get("keep_sources", False)):
                        for ident in ids:
                            del bodies[ident]
                            pre_fillets.pop(ident, None)
                    idents = [nid] if len(results) == 1 else [f"{nid}:result:{k}" for k in range(len(results))]
                    for ident, result in zip(idents, results):
                        bodies[ident] = result
                        pre_fillets[ident] = None
                    replay_active = idents[0]
                    continue

                target_id = node.params.get("body_id", replay_active)
                if node.op == "move_copy":
                    target_id = node.params.get("source_body_id", target_id)
                target_body = bodies.get(target_id) if target_id is not None else None
                legacy_sample_mirror = (
                    node.op == "mirror"
                    and "body_id" not in node.params
                    and replay_active is None
                )
                if (node.op in MODIFY_OPS or feature_extrusion(node.op, node.params)) and target_body is None and not legacy_sample_mirror:
                    raise HistoryReplayError(
                        f"{node.op} references missing body id {target_id!r}"
                    )
                if node.query and target_body is not None:
                    resolved = resolve_query(
                        self.safe.tessellate(target_body), node.query, safe=self.safe, body=target_body,
                        placement_offset=node.params.get("placement_offset", (0.0, 0.0)),
                    )
                if node.op == "pattern_path" or (node.op == "pattern_construction" and node.params.get("layout") == "path"):
                    resolved["path_wire"] = resolve_path_wire(self.safe, replay_node.params, bodies, sketches)
                refs = node.params.get("picked_refs", {})
                slots = {"plane_angle": {"axis": "edge"}, "plane_two_edges": {"edge_a": "edge", "edge_b": "edge"},
                         "plane_points": dict.fromkeys(("a", "b", "c"), "vertex"), "plane_along_path": {"path": "edge"}}
                if not isinstance(refs, dict) or any(slot not in slots.get(node.op, {}) for slot in refs):
                    raise HistoryReplayError("invalid construction reference slots")
                picked = {}
                for slot, ref in refs.items():
                    if not isinstance(ref, dict) or not isinstance(ref.get("body_id"), str) or ref["body_id"] not in bodies:
                        raise HistoryReplayError("picked reference body is unavailable")
                    query = ref.get("query")
                    if not isinstance(query, dict) or query.get("kind") != slots[node.op][slot]:
                        raise HistoryReplayError("picked reference has the wrong selection kind")
                    if "index" not in query:
                        raise HistoryReplayError("picked reference requires a captured geometric query")
                    source = bodies[ref["body_id"]]
                    match = resolve_query(self.safe.tessellate(source), query)
                    if node.op == "plane_along_path":
                        resolved["path_edges"] = self.safe.model_path_edges(source, match["edge_ids"])
                    else:
                        picked[slot] = match["point"] if query["kind"] == "vertex" else self.safe.straight_edge_endpoints(source, match["edge_ids"][0])
                resolved["picked_refs"] = picked
                if node.params.get("path_edges") is not None or node.params.get("sketch_path") is not None or (node.op == "plane_along_path" and node.params.get("path_mode") in ("edges", "sketch")):
                    if node.op != "plane_along_path" or "path_edges" in resolved or (node.params.get("path_edges") is not None and node.params.get("sketch_path") is not None):
                        raise HistoryReplayError("conflicting path sources")
                    if node.params.get("path_edges") is not None or node.params.get("path_mode") == "edges":
                        refs = node.params.get("path_edges")
                        if not isinstance(refs, list) or not refs:
                            raise HistoryReplayError("path requires ordered edge references")
                        ids, source_id = [], None
                        for ref in refs:
                            if not isinstance(ref, dict) or not isinstance(ref.get("body_id"), str) or ref["body_id"] not in bodies:
                                raise HistoryReplayError("path source body is unavailable")
                            if source_id is not None and source_id != ref["body_id"]:
                                raise HistoryReplayError("path edges must belong to the same body")
                            source_id = ref["body_id"]
                            query = ref.get("query")
                            if not isinstance(query, dict) or query.get("kind") != "edge" or "index" not in query:
                                raise HistoryReplayError("path requires captured edge queries")
                            ids.extend(resolve_query(self.safe.tessellate(bodies[source_id]), query)["edge_ids"])
                        resolved["path_edges"] = self.safe.model_path_edges(bodies[source_id], ids)
                    else:
                        ref = node.params.get("sketch_path")
                        if not isinstance(ref, dict) or not isinstance(ref.get("sketch_id"), str) or ref["sketch_id"] not in sketches:
                            raise HistoryReplayError("path source sketch is unavailable")
                        sk = sketches[ref["sketch_id"]]
                        ids = ref.get("entity_ids")
                        if not isinstance(ids, list) or not ids or any(not isinstance(i, str) for i in ids) or len(set(ids)) != len(ids):
                            raise HistoryReplayError("sketch path needs distinct ordered entity IDs")
                        frame = sk["plane"]
                        def world(uv):
                            ydir = frame.get("ydir") or self.safe._cross(frame["normal"], frame["xdir"])
                            return [frame["origin"][i] + uv[0]*frame["xdir"][i] + uv[1]*ydir[i] for i in range(3)]
                        entities = []
                        for ident in ids:
                            if ident in sk["lines"]:
                                entities.append({"kind": "line", "points": [world(sk["points"][p]) for p in _sketch.line_points(sk["lines"][ident])]})
                            elif ident in sk["splines"]:
                                entities.append({"kind": "spline", "points": [world(uv) for uv in _sketch.sample_spline_uv(sk, ident)],
                                                 "closed": sk["splines"][ident].get("closed", False)})
                            elif ident in sk["circles"]:
                                circle = sk["circles"][ident]
                                entities.append({"kind": "circle", "center": world(sk["points"][circle["center"]]),
                                                 "normal": frame["normal"], "xdir": frame["xdir"], "radius": circle["r"]})
                            else:
                                raise HistoryReplayError("sketch path entity is unavailable or unsupported")
                        resolved["path_edges"] = self.safe.sketch_path_edges(entities)
                resolved["projection_context"] = {"safe": self.safe, "bodies": bodies, "sketches": sketches, "works": works}
                if node.op == "project_to_surface" and node.params.get("sketch_id"):
                    source_id = node.params["sketch_id"]
                    source = self.nodes.get(source_id)
                    if source is None or source.op != "sketch" or self.order.index(source_id) >= self.order.index(nid):
                        raise HistoryReplayError("projection references a missing or later source sketch")
                    sk = source.params
                    endpoints = sk.get("lines", {}).get(node.params.get("sketch_line_id"))
                    if endpoints is None:
                        raise HistoryReplayError("projection references a missing sketch line")
                    used = sk.get("plane") or works.plane
                    resolved["project_points"] = [self.safe.plane_point_uv(used, *sk["points"][pid]) for pid in endpoints]
                memo_key = (
                    None if nid in refine_sketch_ids
                    else self._node_memo_key(replay_node, resolved, target_body)
                )
                memo = self._node_memo.get(nid)
                if self.incremental_rebuild and memo_key is not None and memo is not None and memo[0] == memo_key:
                    # Reuse the node's cached exact result, decoded fresh so no display mesh carries over.
                    result, pre_fillet = self.safe.decode_native_solid(memo[1]), None
                    result.native_exact = memo[2]
                else:
                    result, pre_fillet = run_node(
                        self.safe,
                        replay_node,
                        resolved,
                        target_body,
                        pre_fillets.get(target_id) if target_id is not None else None,
                        works,
                        bodies=bodies,
                        env=env,
                        refine_sketch=nid in refine_sketch_ids,
                    )
                    self.recomputed.append(nid)
                    self.node_evaluations[nid] = self.node_evaluations.get(nid, 0) + 1
                    if memo_key is None or pre_fillet is not None or getattr(result, "backend", None) != "occt":
                        self._node_memo.pop(nid, None)
                    else:
                        self._node_memo[nid] = (memo_key, self.safe.encode_native_solid(result), result.native_exact)
                if node.op in PLANAR_SKETCH_OPS:
                    replay_node.params.pop("_document_parameters", None)
                    node.params = replay_node.params
                    if nid in sync_sketch_ids:
                        self._sync_downstream_sketches(nid, original_sketch, node.params)
                elif node.op in ("sketch_extrude", "sketch_revolve"):
                    source = sketches.get(node.params.get("source_sketch_id"))
                    if source and any("mode" in row for row in source.get("projected", {}).values()):
                        node.params["sketch"] = copy.deepcopy(source)
                params = replay_node.params
                if node.op == "translate" and target_id in thread_overlays:
                    offset = params.get("offset", (5.0, 0.0, 0.0))
                    for overlay in thread_overlays[target_id]:
                        overlay["points"] = [value + float(offset[i % 3]) for i, value in enumerate(overlay["points"])]
                if node.op == "thread" and target_id is not None:
                    if params.get("mode", "cosmetic") == "cosmetic":
                        thread_overlays.setdefault(target_id, []).append(
                            self.safe.thread_overlay(
                                target_body,
                                node.query,
                                **{
                                    key: params[key]
                                    for key in (
                                        "standard", "designation", "pitch", "fit_class", "mode",
                                        "hand", "full_length", "length", "offset",
                                    )
                                    if key in params
                                },
                            )
                        )
                    thread_callouts.setdefault(target_id, []).append(
                        {
                            "standard": params.get("standard", self.safe.THREAD_STANDARD),
                            "designation": params.get("designation", "M6x1"),
                            "pitch": params.get("pitch") or self.safe.thread_specification(
                                params.get("designation", "M6x1"),
                                params.get("standard", self.safe.THREAD_STANDARD),
                            )["pitch"],
                            "fit_class": params.get("fit_class", "6H"),
                            "hand": params.get("hand", "right"),
                            "mode": params.get("mode", "cosmetic"),
                            "full_length": params.get("full_length", True),
                            "length": (
                                resolved["surface"]["extent"] - float(params.get("offset", 0.0))
                                if params.get("full_length", True)
                                else params.get("length", 10.0)
                            ),
                            "offset": params.get("offset", 0.0),
                            "surface_type": "internal" if resolved["internal"] else "external",
                            "surface_diameter": 2.0 * resolved["surface"]["radius"],
                            "major_diameter": self.safe.thread_specification(
                                params.get("designation", "M6x1"),
                                params.get("standard", self.safe.THREAD_STANDARD),
                            )["major_diameter"],
                            "material_operation": "cut" if params.get("mode") == "modeled" else "none",
                        }
                    )
                elif node.op == "hole" and params.get("style") == "tapped" and target_id is not None:
                    origin = resolved.get("point") or params.get("origin", (10.0, 10.0, 0.0))
                    normal = resolved.get("normal")
                    direction = (
                        tuple(-value for value in normal)
                        if normal and node.query and node.query.get("kind") == "planar_face"
                        else normal or params.get("direction", (0.0, 0.0, 1.0))
                    )
                    thread_length = (
                        params.get("depth", 10.0)
                        if params.get("thread_length") is None
                        else params["thread_length"]
                    )
                    thread_spec = self.safe.thread_specification(
                        params.get("thread_designation", "M6x1"),
                        params.get("thread_standard", self.safe.THREAD_STANDARD),
                    )
                    if params.get("thread_mode", "cosmetic") == "cosmetic":
                        thread_overlays.setdefault(target_id, []).append(
                            self.safe.hole_thread_overlay(
                                origin,
                                direction,
                                params.get("diameter", 4.0),
                                standard=params.get("thread_standard", self.safe.THREAD_STANDARD),
                                designation=params.get("thread_designation", "M6x1"),
                                pitch=params.get("thread_pitch"),
                                fit_class=params.get("thread_fit_class", "6H"),
                                hand=params.get("thread_hand", "right"),
                                length=thread_length,
                                radial_direction=resolved.get("surface", {}).get("x_axis"),
                            )
                        )
                    thread_callouts.setdefault(target_id, []).append(
                        {
                            "standard": params.get("thread_standard", self.safe.THREAD_STANDARD),
                            "designation": params.get("thread_designation", "M6x1"),
                            "pitch": params.get("thread_pitch") or thread_spec["pitch"],
                            "fit_class": params.get("thread_fit_class", "6H"),
                            "hand": params.get("thread_hand", "right"),
                            "mode": params.get("thread_mode", "cosmetic"),
                            "full_length": False,
                            "length": thread_length,
                            "offset": 0.0,
                            "hole_depth": params.get("depth", 10.0),
                            "surface_type": "internal",
                            "surface_diameter": params.get("diameter", 4.0),
                            "major_diameter": thread_spec["major_diameter"],
                            "material_operation": "cut" if params.get("thread_mode") == "modeled" else "none",
                        }
                    )
                if node.op in PLANAR_SKETCH_OPS:
                    path_sketches[nid] = copy.deepcopy(replay_node.params)
                    path_sketches[nid]["plane"] = copy.deepcopy(works.plane)
                if node.op in ("hole", "press_pull", "fillet", "chamfer") or feature_extrusion(node.op, node.params):
                    seed_params = copy.deepcopy(replay_node.params)
                    if node.op == "hole" and resolved.get("surface", {}).get("x_axis"):
                        seed_params["thread_radial"] = list(resolved["surface"]["x_axis"])
                    if resolved.get("point"):
                        seed_params["origin" if node.op == "hole" else "point"] = list(resolved["point"])
                    if resolved.get("normal"):
                        seed_params["direction" if node.op == "hole" else "normal"] = [
                            -v if node.op == "hole" and node.query and node.query.get("kind") == "planar_face" else v
                            for v in resolved["normal"]]
                    feature_seeds[nid] = (target_id, target_body, result, node.op, seed_params, dict(resolved))
                if legacy_sample_mirror:
                    bodies[nid] = result
                    body_ops[nid] = node.op
                    pre_fillets[nid] = pre_fillet
                    replay_active = nid
                    continue
                if node.op in PATTERN_MIRROR_OPS and isinstance(result, list):
                    source_id = node.params.get("body_id", replay_active)
                    if source_id not in bodies:
                        raise HistoryReplayError(
                            f"{node.op} references missing body id {source_id!r}"
                        )
                    copied_pre = []
                    source_pre = pre_fillets.get(source_id)
                    if source_pre is not None:
                        pre_result, _ = run_node(
                            self.safe, replay_node, resolved, source_pre, None, works, env=env
                        )
                        if isinstance(pre_result, list):
                            copied_pre = pre_result
                    for instance, copied_body in enumerate(result, 1):
                        copied_id = _generated_body_id(nid, instance)
                        if copied_id in bodies:
                            raise HistoryReplayError(
                                f"generated body id {copied_id!r} is already in use"
                            )
                        bodies[copied_id] = copied_body
                        body_ops[copied_id] = node.op
                        pre_fillets[copied_id] = (
                            copied_pre[instance - 1]
                            if instance <= len(copied_pre)
                            else None
                        )
                    replay_active = source_id
                    continue
                if node.op in BODY_CREATE_OPS and not feature_extrusion(node.op, node.params):
                    if node.params.get("new_body") is not True:
                        bodies = {bid: body for bid, body in bodies.items() if bid in converted_body_ids}
                        body_ops = {bid: op for bid, op in body_ops.items() if bid in converted_body_ids}
                        pre_fillets = {bid: body for bid, body in pre_fillets.items() if bid in converted_body_ids}
                    results = result if isinstance(result, list) else [result]
                    profile_ids = resolved.get("profile_ids", [])
                    for instance, created in enumerate(results):
                        created_id = nid if instance == 0 else _generated_body_id(f"{nid}:{profile_ids[instance]}", 1)
                        bodies[created_id] = created
                        body_ops[created_id] = node.op
                        pre_fillets[created_id] = pre_fillet
                    replay_active = nid
                elif node.op in ("split_body", "silhouette_split"):
                    del bodies[target_id]
                    pre_fillets.pop(target_id, None)
                    for index, solid in enumerate(result):
                        ident = f"{nid}:result:{index}"
                        bodies[ident] = solid
                        pre_fillets[ident] = None
                    replay_active = f"{nid}:result:0"
                elif node.op == "move_copy" and node.params.get("copy", True):
                    bodies[nid] = result
                    pre_fillets[nid] = None
                    replay_active = nid
                elif node.op in MODIFY_OPS or feature_extrusion(node.op, node.params):
                    body_id = target_id
                    if body_id not in bodies:
                        raise HistoryReplayError(
                            f"{node.op} references missing body id {body_id!r}"
                        )
                    bodies[body_id] = result
                    sheet_state["sheets"].pop(body_id, None)
                    pre_fillets[body_id] = pre_fillet
                    replay_active = body_id
                elif target_id in bodies:
                    bodies[target_id] = result
            except Exception as exc:
                details = self.safe.modeling_error_details(exc, node.op)
                if isinstance(exc, HistoryReplayError) and not details:
                    raise
                error = HistoryReplayError(_exc_text(exc, f"replay failed at {node.op} ({nid})"))
                if details:
                    error.code = details["code"]
                    error.params = {**details["params"], "node_id": nid}
                raise error from exc
        sheet_state["sheets"] = {key: value for key, value in sheet_state["sheets"].items() if key in bodies}
        sheet_payload = _sheet.payload(sheet_state)
        active_body_id = requested_active if requested_active in bodies else replay_active
        body_meshes = {
            body_id: self.safe.tessellate(body)
            for body_id, body in bodies.items()
        }
        for body_id, body_mesh in body_meshes.items():
            body_mesh["thread_overlays"] = thread_overlays.get(body_id, [])
            body_mesh["thread_callouts"] = thread_callouts.get(body_id, [])
        mesh = body_meshes.get(active_body_id, empty_mesh())
        hidden = set(aspects["hidden"])
        boxes = [body_mesh["bbox"] for ident, body_mesh in body_meshes.items()
                 if ident not in hidden and body_mesh.get("bbox")]
        boxes.extend(_mesh_import._bbox(value["vertices"]) for ident, value in mesh_bodies.items() if ident not in hidden)
        scene_bbox = None
        if boxes:
            scene_bbox = {
                "min": [min(box["min"][axis] for box in boxes) for axis in range(3)],
                "max": [max(box["max"][axis] for box in boxes) for axis in range(3)],
            }
        self.bodies = bodies
        self.body_ops = body_ops
        self.forms = forms
        self.form_meshes = {fid: _form.display_mesh(cage) for fid, cage in forms.items()}
        self.active_form_id = self.active_form_id if self.active_form_id in forms else (replay_form if replay_form in forms else next(reversed(forms), None))
        self._pre_fillets = pre_fillets
        self._replay_active_body_id = replay_active
        self.active_body_id = active_body_id
        self.body = bodies.get(active_body_id)
        self.works = works
        self.plane = works.plane
        self.axis = works.axis
        self.point = works.point
        self._pre_fillet = pre_fillets.get(active_body_id)
        self.body_meshes = body_meshes
        self.mesh_bodies = mesh_bodies
        self.mesh_operation_results = mesh_operation_results
        if self.selection and self.selection.get("kind") == "mesh_body" and self.selection.get("id") not in mesh_bodies:
            self.selection = None
        self.mesh = mesh
        self.scene_bbox = scene_bbox
        self.canvases = canvases
        self.sheet_metal = sheet_state
        self.sheet_metal_payload = sheet_payload
        if self.checkpoint is not None:
            self.selection = None
        self.topology_revision = uuid.uuid4().hex
        self.last_error = None
        self.failed_at = None
        return self.mesh or empty_mesh()

    def add(
        self, op: str, params: dict | None = None, query: dict | None = None, *,
        refine_sketch=False,
    ) -> HistoryNode:
        if type(refine_sketch) is not bool:
            raise HistoryReplayError("refine_sketch must be a boolean")
        if refine_sketch and op not in PLANAR_SKETCH_OPS:
            raise HistoryReplayError("only a planar sketch can be refined during authoring")
        if op not in ALL_OPS:
            raise HistoryReplayError(f"unknown op {op!r}")
        if op == "thread" and (type(query) is not dict or query.get("kind") != "cylindrical_face"):
            raise HistoryReplayError("thread requires a selected cylindrical face")
        if op in _sheet.OPS:
            if query is not None:
                raise HistoryReplayError("sheet-metal operations do not accept selection queries")
            try:
                params = _sheet.prepare(op, {} if params is None else params, self.sheet_metal)
            except Exception as exc:
                raise HistoryReplayError(str(exc)) from exc
        direct = self.modeling_mode == "direct"
        if direct and op not in DIRECT_OPS:
            raise HistoryReplayError(f"{op} requires Parametric Modeling Mode")
        params = dict(params or {})
        if op == "plane_offset" and "reference_mode" not in params:
            if params.get("plane_ref"):
                params["reference_mode"] = "plane"
            elif isinstance(query, dict) and query.get("kind") == "face":
                params["reference_mode"] = "face"
        elif (
            op == "plane_perpendicular"
            and "reference_mode" not in params
            and isinstance(query, dict)
            and query.get("kind") == "face"
        ):
            params["reference_mode"] = "face"
            params["plane_ref"] = None
        modifying_extrusion = feature_extrusion(op, params)
        if modifying_extrusion and params.get("new_body"):
            raise HistoryReplayError("cut/join extrusions cannot create an independent body")
        if op == "mesh_insert":
            if query is not None:
                raise HistoryReplayError("mesh_insert does not accept a geometric selection query")
            try:
                params = _mesh_import.face_groups_to_named(params)
            except Exception as exc:
                raise HistoryReplayError(f"invalid mesh_insert params: {exc}") from exc
        elif op in MESH_PROCESSING_OPS:
            if query is not None:
                raise HistoryReplayError(f"{op} does not accept a geometric selection query")
            params = validate_mesh_operation_params(op, params)
        if op == "delete_feature":
            return self.delete_feature(params.get("feature_id"))
        if op == "native_extrude":
            params.setdefault("new_body", True)
            params["component_id"] = self.body_component(self.active_body_id)
        if op in FORM_SKETCH_OPS and "profile" not in params:
            sketch = self.current_sketch()
            if sketch is None:
                raise HistoryReplayError(f"{op}: requires a closed sketch profile")
            sketch = copy.deepcopy(sketch)
            try:
                if sketch.get("lines"):
                    degree = {}
                    for a, b in sketch["lines"].values():
                        degree[a], degree[b] = degree.get(a, 0)+1, degree.get(b, 0)+1
                    if any(n != 2 for n in degree.values()):
                        raise ValueError("sketch is not closed")
                points = _sketch.closed_loop_uv(sketch)
                used_plane = sketch.get("plane") or self.plane
                profile = [list(self.safe.plane_point_uv(used_plane, *uv)) for uv in points]
                if profile[-1] != profile[0]:
                    profile.append(profile[0][:])
                params["profile"] = profile
            except Exception as exc:
                raise HistoryReplayError(f"{op}: requires a closed sketch profile: {exc}") from exc
        if "new_body" in params and type(params["new_body"]) is not bool:
            raise HistoryReplayError("new_body must be a boolean")
        if "source_sketch_id" in params and op not in ("sketch_extrude", "sketch_revolve"):
            raise HistoryReplayError("source_sketch_id is only valid for sketch features")
        if params.get("new_body") and op not in CREATE_OPS + _sheet.CREATE_OPS:
            raise HistoryReplayError("new_body is only valid for a body creation operation")
        if op == "combine":
            params = validate_combine_params(params)
        elif op == "surface_continuity_patch" and params.get("boundary_edges", []) != []:
            params["source_body_ids"] = self.safe.surface_boundary_sources(params["boundary_edges"])
            params["boundary_edges"] = copy.deepcopy(params["boundary_edges"])
        elif op in NATIVE_SURFACE_OPS and op not in NATIVE_SURFACE_CREATE_OPS:
            if not params.get("source_body_ids"):
                if self.active_body_id is None:
                    raise HistoryReplayError(f"{op} requires a selected surface body")
                params["source_body_ids"] = [self.active_body_id]
        elif op in MODIFY_OPS or modifying_extrusion:
            if self.active_body_id is None:
                raise HistoryReplayError(f"{op} requires an active body")
            params["body_id"] = self.active_body_id
            if op == "move_copy":
                source = params.get("source_body_id") or self.active_body_id
                if source not in self.bodies:
                    raise HistoryReplayError("copy source body is missing")
                params["source_body_id"] = source
                params["body_id"] = source
        elif op in BODY_TARGET_OPS:
            if self.active_body_id is not None:
                params["body_id"] = self.active_body_id
        snap = self._snapshot()
        if op in NATIVE_OPEN_CREATE_OPS:
            params = {"new_body": True, **params}
        new_body = params.get("new_body") is True
        multibody_mode = any(
            node.op in ("combine", "mesh_convert") + FORM_OPS or node.params.get("new_body") is True or feature_extrusion(node.op, node.params)
            or (node.op == "pattern_construction" and node.params.get("layout") == "path" and node.params.get("path_source") == "sketch")
            for node in self.nodes.values()
        )
        if op in BODY_CREATE_OPS and op not in ("sketch_extrude", "sketch_revolve") and not new_body and not modifying_extrusion:
            if not ((op == "native_sweep" and (params.get("source_mode") == "solid" or params.get("guide_body_id")))
                    or (op == "native_loft" and params.get("mode") in ("g1", "g2"))
                    or (op in NATIVE_OPEN_CREATE_OPS and (params.get("source_curve_id") or params.get("target_body_id") or params.get("boundary_curve_ids")))):
                self._retain(lambda n: n.op in WORK_OPS + SNAPSHOT_OPS + INSERT_SKETCH_OPS + CANVAS_OPS + MESH_OPS or n.op == PARAMETER_NODE)
        elif op in ("sketch_extrude", "sketch_revolve"):
            last_sketch = None
            for nid in reversed(self.order):
                if self.nodes[nid].op in PLANAR_SKETCH_OPS:
                    last_sketch = nid
                    break
            if "source_sketch_id" in params and params["source_sketch_id"] != last_sketch:
                raise HistoryReplayError("source_sketch_id must reference the latest earlier sketch")
            if not new_body and not modifying_extrusion:
                self._retain(lambda n: n.op in WORK_OPS + SNAPSHOT_OPS + INSERT_SKETCH_OPS + CANVAS_OPS + MESH_OPS or n.id == last_sketch or n.op == PARAMETER_NODE)
            if last_sketch and "sketch" not in params:
                params = dict(params or {})
                params["sketch"] = copy.deepcopy(self.nodes[last_sketch].params)
                params["source_sketch_id"] = last_sketch
        node = HistoryNode(
            id=self._new_id(),
            op=op,
            params=copy.deepcopy(params) if op in MESH_OPS else default_params(op, params),
            query=copy.deepcopy(query),
            parents=[self.order[-1]] if self.order else [],
        )
        self.nodes[node.id] = node
        self.order.append(node.id)
        if op in FORM_OPS:
            self.active_form_id = params.get("form_id", node.id)
            if op == "form_to_brep":
                self.active_body_id = node.id
        if op in BODY_CREATE_OPS + _sheet.CREATE_OPS and not modifying_extrusion:
            self.active_body_id = node.id
        elif op in NATIVE_SURFACE_OPS:
            self.active_body_id = None
        elif op == "move_copy" and node.params.get("copy", True):
            self.active_body_id = node.id
        elif op == "combine":
            self.active_body_id = node.params["target_body_id"]
        elif op in _sheet.BODY_OPS and node.params.get("body_id"):
            self.active_body_id = node.params["body_id"]
        elif op in BODY_TARGET_OPS + MODIFY_OPS and node.params.get("body_id"):
            self.active_body_id = node.params["body_id"]
        try:
            sketch_ids = {node.id} if node.op in PLANAR_SKETCH_OPS else set()
            self.rebuild(
                refine_sketch_ids=sketch_ids if refine_sketch else None,
                sync_sketch_ids=sketch_ids if refine_sketch else None,
            )
            if direct:
                self.freeze_geometry("direct_model", retain_checkpoint_id=True)
        except Exception as exc:
            failed_at = copy.deepcopy(self.failed_at)
            err = _exc_text(exc, f"apply {op} failed")
            self._restore(snap)
            if failed_at and failed_at.get("id") in snap["nodes"] and (
                failed_at != snap.get("failed_at") or err != snap.get("last_error")
            ):
                self.last_error = err
                self.failed_at = failed_at
            raise HistoryReplayError(err) from exc
        return node

    @staticmethod
    def _sketch_snapshot_matches(snapshot: dict, source: dict) -> bool:
        if not isinstance(snapshot, dict) or not isinstance(source, dict):
            return False
        snapshot = {key: value for key, value in snapshot.items() if key != "_solved"}
        source = {key: value for key, value in source.items() if key != "_solved"}
        return snapshot == source

    def _sync_downstream_sketches(self, node_id: str, original: dict, updated: dict) -> None:
        start = self.order.index(node_id) + 1
        for downstream_id in self.order[start:]:
            downstream = self.nodes[downstream_id]
            if downstream.op in PLANAR_SKETCH_OPS:
                break
            if downstream.op not in ("sketch_extrude", "sketch_revolve"):
                continue
            source_sketch_id = downstream.params.get("source_sketch_id")
            if source_sketch_id == node_id:
                linked = True
            elif "source_sketch_id" not in downstream.params:
                linked = self._sketch_snapshot_matches(
                    downstream.params.get("sketch"), original
                )
                if linked:
                    downstream.params["source_sketch_id"] = node_id
            else:
                linked = False
            if linked:
                downstream.params["sketch"] = copy.deepcopy(updated)

    def body_component(self, body_id):
        node = self.nodes.get((body_id or "").split(":result:")[0])
        if node is None:
            return "root"
        if node.params.get("output_mode") == "new_component":
            return node.id
        if node.params.get("component_id"):
            return node.params["component_id"]
        source = node.params.get("body_id")
        return self.body_component(source) if source and source != body_id else "root"

    def delete_feature(self, node_id):
        if node_id not in self.nodes:
            raise HistoryReplayError("unknown feature to delete")
        index = self.order.index(node_id)
        dependent_keys = ("body_id", "source_body_id", "source_sketch_id", "target_body_id", "start_body_id", "component_id", "support_body_id", "source_curve_id", "sketch_id", "guide_body_id", "replacement_body_id")
        for ident in self.order[index + 1:]:
            node = self.nodes[ident]
            refs = [node.params.get(key) for key in dependent_keys]
            refs.extend(node.params.get("tool_body_ids", []))
            refs.extend(node.params.get("boundary_curve_ids", []))
            refs.extend(node.params.get("source_body_ids", []) or [])
            if node_id in refs or any(isinstance(ref, str) and ref.startswith(f"{node_id}:result:") for ref in refs):
                raise HistoryReplayError(f"feature {node_id} has dependent {ident}")
            if node_id in node.parents:
                raise HistoryReplayError(f"feature {node_id} has dependent {ident}")
        snap = self._snapshot()
        try:
            self.order.remove(node_id)
            del self.nodes[node_id]
            self.node_evaluations.pop(node_id, None)
            self._node_memo.pop(node_id, None)
            for index, ident in enumerate(self.order):
                self.nodes[ident].parents = [self.order[index - 1]] if index else []
            self.rebuild()
        except Exception:
            self._restore(snap)
            raise
        return None

    def reorder_feature(self, node_id, index: int):
        if node_id not in self.nodes or node_id == PARAMETER_NODE:
            raise HistoryReplayError("unknown feature to reorder")
        order = [ident for ident in self.order if ident != node_id]
        floor = 1 if order and order[0] == PARAMETER_NODE else 0
        if type(index) is not int or not floor <= index <= len(order):
            raise HistoryReplayError("feature reorder index is out of range")
        order.insert(index, node_id)
        snap = self._snapshot()
        try:
            self.order = order
            for position, ident in enumerate(self.order):
                self.nodes[ident].parents = [self.order[position - 1]] if position else []
            self.rebuild()
        except Exception:
            self._restore(snap)
            raise
        return None

    def edit(self, node_id: str, params: dict, query: dict | None = None, *, refine_sketch=False, project_picks=None) -> dict:
        if type(refine_sketch) is not bool:
            raise HistoryReplayError("refine_sketch must be a boolean")
        if node_id not in self.nodes or node_id == PARAMETER_NODE:
            raise HistoryReplayError(f"unknown history node {node_id!r}")
        if self.nodes[node_id].op in SNAPSHOT_OPS:
            raise HistoryReplayError("frozen geometry has no editable feature parameters")
        node = self.nodes[node_id]
        if refine_sketch and node.op not in PLANAR_SKETCH_OPS:
            raise HistoryReplayError("only a planar sketch can be refined during authoring")
        if node.op in ("plane_offset", "plane_perpendicular", "plane_tangent") and (
            node.query is not None or query is not None
        ):
            captured_body_id = node.params.get("body_id")
            if query is not None and not isinstance(captured_body_id, str):
                raise HistoryReplayError("construction-plane face rebind requires a captured body")
            if "body_id" in params and params["body_id"] != captured_body_id:
                raise HistoryReplayError("construction-plane face binding cannot change its captured body")
        if self.nodes[node_id].op in _sheet.OPS:
            if type(params) is not dict or set(params) - set(EDITABLE[self.nodes[node_id].op]):
                raise HistoryReplayError("unsupported sheet-metal edit fields")
        snap = self._snapshot()
        original = copy.deepcopy(self.nodes[node_id].params)
        merged = copy.deepcopy(self.nodes[node_id].params)
        merged.update(params)
        if (
            self.nodes[node_id].op == "mirror"
            and any(key in params for key in ("point", "normal"))
            and "plane_ref" not in params
        ):
            merged.pop("plane_ref", None)
        self.nodes[node_id].params = merged
        try:
            if node.op == "surface_continuity_patch" and merged.get("boundary_edges", []) != []:
                merged["source_body_ids"] = self.safe.surface_boundary_sources(merged["boundary_edges"])
            if query is not None:
                self.nodes[node_id].query = copy.deepcopy(query)
            if self.nodes[node_id].op in PLANAR_SKETCH_OPS:
                self._sync_downstream_sketches(node_id, original, merged)
            self.rebuild(
                refine_sketch_ids={node_id} if refine_sketch else None,
                sync_sketch_ids={node_id} if refine_sketch else None,
                project_picks=(node_id, *project_picks) if project_picks is not None else None,
            )
        except Exception as exc:
            failed_at = self.failed_at
            err = _exc_text(exc, f"edit {node_id} failed")
            self._restore(snap)
            if isinstance(exc, ProjectEdgeBindingError):
                raise
            self.last_error = err
            self.failed_at = failed_at or {"id": node_id, "op": node.op}
            raise HistoryReplayError(self.last_error) from exc
        return self.mesh or empty_mesh()

    def _parameter_table(self) -> dict:
        node = self.nodes.get(PARAMETER_NODE)
        if node is None:
            return {"rows": []}
        if set(node.params) not in ({"rows"}, {"rows", "configurations"}) or node.query is not None:
            raise HistoryReplayError("invalid document parameter table")
        return node.params

    def document_parameters(self) -> dict:
        table = self._parameter_table()
        configurations = table.get("configurations")
        if configurations and configurations["active_id"] is not None:
            return parameter_rows(configurations["rows"][configurations["active_id"]])
        return parameter_rows(table["rows"])

    def _affected_sketch_ids(self, before_parameters: dict, after_parameters: dict) -> set[str]:
        """Select document-parameter-dependent dimensions; sketch edits refine at authoring boundaries."""
        affected = set()
        for node_id in self.order:
            node = self.nodes[node_id]
            if node.op not in PLANAR_SKETCH_OPS:
                continue

            def dimensions(parameters):
                resolved = resolve_sketch_inputs(node.params, parameters)
                return tuple(
                    (row.get("id"), _sketch._resolved_dimension(resolved, row))
                    for row in resolved.get("constraints", [])
                    if row.get("kind") in _sketch.DIMENSION_KINDS
                    and not row.get("driven")
                    and (isinstance(row.get("expression"), str) or isinstance(row.get("value"), str))
                )

            if dimensions(before_parameters) != dimensions(after_parameters):
                affected.add(node_id)
        return affected

    def configurations(self) -> dict:
        table = self._configuration_table()
        return {"active_id": table["active_id"], "ids": list(table["rows"])}

    def _configuration_table(self) -> dict:
        return self._parameter_table().get("configurations", {"active_id": None, "rows": {}})

    def _set_configuration_table(self, table: dict) -> None:
        self._set_parameter_table({**self._parameter_table(), "configurations": table})

    def active_aspects(self) -> dict:
        table = self._configuration_table()
        return _configurations.resolve_aspects(table, table["active_id"])

    def _aspect_targets(self):
        features = [ident for ident, node in self.nodes.items()
                    if node.op in MODIFY_OPS or node.op in BODY_CREATE_OPS and node.params.get("new_body") is True]
        bodies = [ident for ident, node in self.nodes.items() if node.op in BODY_CREATE_OPS]
        return features, bodies

    def _validate_configuration_aspects(self):
        features, bodies = self._aspect_targets()
        _configurations.validate_aspects(self._configuration_table(), set(features), set(bodies))

    def configuration_aspects(self):
        table = self._configuration_table()
        features, bodies = self._aspect_targets()
        return {
            "active": self.active_aspects(),
            "aspects": table.get("aspects", {}),
            "assets": table.get("assets", {}),
            "theme_tables": table.get("theme_tables", {}),
            "features": features,
            "bodies": bodies,
        }

    def configure_aspect_entry(self, action, data):
        original = self._configuration_table()
        candidate = _configurations.set_aspect_entry(original, action, data)
        active = candidate["active_id"]
        snapshot = self._snapshot()
        try:
            self._set_configuration_table(candidate)
            self._validate_configuration_aspects()
            changed = []
            for ident in candidate["rows"]:
                before = _configurations.resolve_aspects(original, ident)
                after = _configurations.resolve_aspects(candidate, ident)
                if any(set(before[key]) != set(after[key]) for key in _configurations.STATE_FIELDS):
                    changed.append(ident)
            for ident in changed:
                if ident != active:
                    staging = self._snapshot()
                    try:
                        self._set_configuration_table(_configurations.activate(candidate, ident))
                        self.rebuild()
                    finally:
                        self._restore(staging)
            if active in changed:
                self.rebuild()
                self.selection = None
        except Exception:
            self._restore(snapshot)
            raise

    @staticmethod
    def _with_feature_columns(table, columns):
        table = {key: value for key, value in table.items() if key != "feature_columns"}
        if columns:
            table["feature_columns"] = columns
        return table

    @staticmethod
    def _column_error():
        return ConfigurationError("column", "invalid configuration parameter column or values")

    def _feature_parameter(self, node_id, field):
        if isinstance(node_id, str) and isinstance(field, str):
            node = self.nodes.get(node_id)
            if (
                node and field in EDITABLE.get(node.op, ()) and model_parameter_unit(field) is not None
                and type(node.params.get(field)) in (str, int, float)
            ):
                return node
        raise self._column_error()

    def _validate_configuration_columns(self):
        table = self._configuration_table()
        columns = table.get("feature_columns", [])
        if not isinstance(columns, list):
            raise self._column_error()
        seen = set()
        parameters = {}
        for column in columns:
            if not isinstance(column, dict) or set(column) != {"node_id", "field", "values"}:
                raise self._column_error()
            key = (column["node_id"], column["field"])
            self._feature_parameter(*key)
            if key in seen:
                raise self._column_error()
            seen.add(key)
            _columns.validate_values(column["values"], table["rows"].keys(), self._column_error)
            for configuration_id, expression in column["values"].items():
                if configuration_id not in parameters:
                    parameters[configuration_id] = parameter_rows(table["rows"][configuration_id])
                self._model_value(key[1], expression, parameters[configuration_id])

    def configuration_columns(self) -> dict:
        table = self._configuration_table()
        if not table["rows"]:
            return {"user": [], "feature": []}
        values = _columns.feature_values(table.get("feature_columns", []))
        return {
            "user": _columns.user_columns(table["rows"]),
            "feature": [
                {"node_id": nid, "field": field, "op": node.op, "unit": model_parameter_unit(field),
                 "default_expression": node.params[field], "values": dict(values.get((nid, field), {}))}
                for nid in self.order for node in (self.nodes[nid],)
                for field in EDITABLE.get(node.op, ()) if model_parameter_unit(field) is not None
                and type(node.params.get(field)) in (str, int, float)
            ],
        }

    def _feature_overrides(self) -> dict:
        table = self._configuration_table()
        active = table["active_id"]
        return {
            key: values[active] for key, values in _columns.feature_values(table.get("feature_columns", [])).items()
            if active in values
        }

    def configure_column(self, kind, target, unit, values):
        table = self._configuration_table()
        original_rows = table["rows"]
        before_parameters = self.document_parameters()
        if kind == "user":
            column = next((col for col in _columns.user_columns(original_rows) if col["name"] == target), None)
            if column is None or unit != column["unit"]:
                raise self._column_error()
            _columns.validate_values(values, original_rows.keys(), self._column_error)
            candidate = {**table, "rows": _columns.set_user_column(original_rows, target, values)}
        elif kind == "feature":
            if not isinstance(target, dict) or set(target) != {"node_id", "field"}:
                raise self._column_error()
            key = (target["node_id"], target["field"])
            self._feature_parameter(*key)
            if unit != model_parameter_unit(key[1]):
                raise self._column_error()
            _columns.validate_values(values, original_rows.keys(), self._column_error, inherit=True)
            candidate = self._with_feature_columns(
                table, _columns.set_feature_column(table.get("feature_columns", []), key, values)
            )
        else:
            raise self._column_error()

        for configuration_id in values:
            if configuration_id == table["active_id"]:
                continue
            snapshot = self._snapshot()
            try:
                self._set_configuration_table(_configurations.activate(candidate, configuration_id))
                self.rebuild()
            finally:
                self._restore(snapshot)
        snapshot = self._snapshot()
        try:
            self._set_configuration_table(candidate)
            if table["active_id"] in values:
                affected = self._affected_sketch_ids(before_parameters, self.document_parameters())
                self.rebuild(refine_sketch_ids=affected, sync_sketch_ids=affected)
                self.selection = None
        except Exception:
            self._restore(snapshot)
            raise

    def _set_parameter_table(self, table: dict) -> None:
        if table["rows"] or "configurations" in table:
            if PARAMETER_NODE not in self.nodes:
                if len(self.order) >= 1000:
                    raise HistoryReplayError("history exceeds 1000 nodes")
                if self.order:
                    self.nodes[self.order[0]].parents = [PARAMETER_NODE]
                self.order.insert(0, PARAMETER_NODE)
            self.nodes[PARAMETER_NODE] = HistoryNode(
                PARAMETER_NODE, PARAMETER_NODE, copy.deepcopy(table)
            )
        elif PARAMETER_NODE in self.nodes:
            del self.nodes[PARAMETER_NODE]
            self.order.pop(0)
            if self.order:
                self.nodes[self.order[0]].parents = []

    def add_configuration(self, configuration_id, rows) -> None:
        table = self._parameter_table()
        configurations = _configurations.add(
            table.get("configurations", {"active_id": None, "rows": {}}), configuration_id, rows
        )
        snapshot = self._snapshot()
        try:
            self._set_parameter_table({
                **table, "configurations": _configurations.activate(configurations, configuration_id)
            })
            self.rebuild()
        finally:
            self._restore(snapshot)
        self._set_parameter_table({**table, "configurations": configurations})

    def activate_configuration(self, configuration_id) -> None:
        table = self._parameter_table()
        configurations = table.get("configurations", {"active_id": None, "rows": {}})
        if configurations["active_id"] == configuration_id:
            return
        before_parameters = self.document_parameters()
        candidate = _configurations.activate(configurations, configuration_id)
        snapshot = self._snapshot()
        try:
            self._set_parameter_table({**table, "configurations": candidate})
            affected = self._affected_sketch_ids(before_parameters, self.document_parameters())
            self.rebuild(refine_sketch_ids=affected, sync_sketch_ids=affected)
            self.selection = None
        except Exception:
            self._restore(snapshot)
            raise

    def update_parameters(self, rows: list | None = None, model_edits: list | None = None) -> None:
        snap = self._snapshot()
        try:
            before_parameters = self.document_parameters()
            if rows is not None:
                if self.configurations()["active_id"] is not None:
                    raise ConfigurationError("read_only", "switch to Default to edit the document parameter table")
                self._set_parameter_table({**self._parameter_table(), "rows": rows})
            parameters = self.document_parameters()
            if model_edits is not None:
                self._stage_model_parameters(model_edits, parameters)
            affected = self._affected_sketch_ids(before_parameters, self.document_parameters())
            self.rebuild(refine_sketch_ids=affected, sync_sketch_ids=affected)
        except Exception:
            self._restore(snap)
            raise

    def set_parameter(
        self,
        name: str,
        value: float | None = None,
        expr: str | None = None,
        *,
        rebuild: bool = True,
    ):
        name = str(name).strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name) or keyword.iskeyword(name):
            raise HistoryReplayError(f"bad parameter name {name!r}")
        if expr is not None and value is not None:
            raise HistoryReplayError("parameter takes value or expr, not both")
        if expr is None and value is None:
            raise HistoryReplayError("parameter needs value or expr")
        table = self._parameter_table()
        rows = copy.deepcopy(table["rows"])
        unit = next((row.get("unit", "") for row in rows if row.get("name") == name), "")
        expression = str(expr).strip() if expr is not None else float(value)
        replacement = {"name": name, "type": "number", "unit": unit, "expression": expression}
        for index, row in enumerate(rows):
            if row.get("name") == name:
                rows[index] = replacement
                break
        else:
            rows.append(replacement)
        if rebuild:
            self.update_parameters(rows=rows)
        else:
            snapshot = self._snapshot()
            try:
                self._set_parameter_table({**table, "rows": rows})
                self.document_parameters()
            except Exception:
                self._restore(snapshot)
                raise
        return self.mesh or empty_mesh()

    @staticmethod
    def _model_value(field: str, expression, parameters: dict):
        unit = model_parameter_unit(field)
        if isinstance(expression, str) and len(expression) > 256:
            raise ParameterError("expression_length", "parameter expressions must contain at most 256 characters")
        numeric = {name: row for name, row in parameters.items() if row["type"] == "number"}
        _check_expression_units(expression, {name: row["unit"] for name, row in numeric.items()}, unit)
        expression = expression.strip() if isinstance(expression, str) else expression
        value = _sketch.evaluate_expression(
            {"parameters": {name: row["value"] for name, row in numeric.items()}}, expression
        )
        if unit == "":
            if not value.is_integer():
                raise ParameterError("model_integer", f"model parameter {field!r} must be an integer", field=field)
            return int(value)
        return value

    def model_parameters(self, parameters: dict) -> list[dict]:
        overrides = self._feature_overrides()
        return [
            {"node_id": nid, "op": node.op, "field": field, "unit": model_parameter_unit(field),
             "expression": expression, "value": self._model_value(field, expression, parameters)
             if isinstance(expression, str) else expression,
             **({"configuration_override": True} if (nid, field) in overrides else {})}
            for nid in self.order
            for node in (self.nodes[nid],)
            for field in EDITABLE.get(node.op, ())
            if model_parameter_unit(field) is not None
            for expression in (overrides.get((nid, field), node.params.get(field)),)
            if type(expression) in (int, float, str)
        ]

    def _stage_model_parameters(self, edits: list, parameters: dict) -> None:
        seen = set()
        overrides = self._feature_overrides()
        for edit in edits:
            if not isinstance(edit, dict) or set(edit) != {"node_id", "field", "unit", "expression"}:
                raise ParameterError("model_edits", "invalid model parameter edit")
            node_id, field = edit["node_id"], edit["field"]
            if not isinstance(node_id, str) or not isinstance(field, str) or (node_id, field) in seen:
                raise ParameterError("model_edits", "invalid or duplicate model parameter edit")
            seen.add((node_id, field))
            if (node_id, field) in overrides:
                raise ConfigurationError("feature_override", "edit the configured feature in the parameter columns table")
            node = self.nodes.get(node_id)
            unit = model_parameter_unit(field)
            if not node or field not in EDITABLE.get(node.op, ()) or unit is None:
                raise ParameterError("model", "unknown model parameter", field=field)
            if edit["unit"] != unit:
                raise ParameterError("units", f"incompatible unit for model parameter {field!r}",
                                     name=field, unit=unit)
            expression = edit["expression"]
            self._model_value(field, expression, parameters)
            node.params[field] = expression

    def reset(self) -> dict:
        self.nodes = {}
        self.order = []
        self.selection = None
        self.bodies = {}
        self.body_ops = {}
        self.body_meshes = {}
        self.mesh_bodies = {}
        self.mesh_operation_results = {}
        self.active_body_id = None
        self.scene_bbox = None
        self._pre_fillets = {}
        self.body = None
        self.mesh = empty_mesh()
        self._pre_fillet = None
        self.last_error = None
        self._node_memo = {}
        self.node_evaluations = {}
        self.recomputed = []
        self.add("box")
        return self.mesh or empty_mesh()

    def select_body(self, body_id: str) -> dict:
        if body_id not in self.bodies:
            raise HistoryReplayError(f"unknown body id {body_id!r}")
        self.active_body_id = body_id
        self.body = self.bodies[body_id]
        self.mesh = self.body_meshes[body_id]
        self._pre_fillet = self._pre_fillets.get(body_id)
        self.selection = None
        return self.mesh

    def select_mesh_body(self, body_id: str) -> dict:
        if type(body_id) is not str or body_id not in self.mesh_bodies:
            raise HistoryReplayError(f"unknown mesh body id {body_id!r}")
        self.selection = {"kind": "mesh_body", "id": body_id}
        return self.mesh_bodies[body_id]

    def export_session(self) -> dict:
        parameters = {}
        table = self._parameter_table()
        if "configurations" in table:
            raise HistoryReplayError(
                "legacy session export cannot preserve parameter configurations; use native document save"
            )
        for name, row in self.document_parameters().items():
            if row["type"] != "number":
                raise HistoryReplayError(
                    f"legacy session export cannot preserve parameter {name!r} type; use native document save"
                )
            if row["unit"] != "":
                raise HistoryReplayError(
                    f"legacy session export cannot preserve parameter {name!r} unit; use native document save"
                )
            expression = row["expression"]
            parameters[name] = {"expr": expression} if isinstance(expression, str) else {"value": expression}
        return {
            "format": "3d_modeling_tool.session",
            "version": 1,
            "history": [
                {key: copy.deepcopy(getattr(self.nodes[nid], key)) for key in ("id", "op", "params", "query", "parents")}
                for nid in self.order if nid != PARAMETER_NODE
            ],
            "parameters": parameters,
            "selection": copy.deepcopy(self.selection),
            "next_id": self._next_id,
        }

    def load_session(self, data: dict) -> dict:
        if (type(data) is not dict or data.get("format") != "3d_modeling_tool.session"
                or type(data.get("version")) is not int or data["version"] != 1):
            raise HistoryReplayError("unsupported session format or version")
        allowed = {"format", "version", "history", "parameters", "selection", "next_id"}
        if set(data) - allowed or not isinstance(data.get("history"), list):
            raise HistoryReplayError("session contains unsupported fields or an invalid history")
        parameters = data.get("parameters", {})
        if not isinstance(parameters, dict):
            raise HistoryReplayError("session parameters must be an object")
        rows = []
        for name, spec in parameters.items():
            if isinstance(spec, dict) and set(spec) == {"expr"}:
                expression = spec["expr"]
            elif isinstance(spec, dict) and set(spec) == {"value"}:
                expression = spec["value"]
            elif type(spec) in (int, float, str):
                expression = spec
            else:
                raise HistoryReplayError(f"invalid session parameter {name!r}")
            rows.append({"name": name, "type": "number", "unit": "", "expression": expression})
        definitions = copy.deepcopy(data["history"])
        next_id = data.get("next_id")
        if next_id is not None and (type(next_id) is not int or next_id < 1 or next_id >= 10**63):
            raise HistoryReplayError("session next_id must be a positive integer")
        if rows:
            definitions.insert(0, {"id": PARAMETER_NODE, "op": PARAMETER_NODE, "params": {"rows": rows}, "query": None, "parents": []})
        candidate = HistoryDAG(self.safe)
        candidate.load_definitions(definitions)
        if next_id is not None:
            candidate._next_id = max(candidate._next_id, next_id)
        selection = data.get("selection")
        candidate.selection = candidate._validate_session_selection(selection)
        self.__dict__.update(candidate.__dict__)
        return self.mesh or empty_mesh()

    def _validate_session_selection(self, selection):
        if selection is None:
            return None
        allowed = {"kind", "id", "body_id", "point", "surface", "internal"}
        if type(selection) is not dict or set(selection) - allowed:
            raise HistoryReplayError("session selection has an invalid shape")
        kind, ident = selection.get("kind"), selection.get("id")
        if type(kind) is not str:
            raise HistoryReplayError("session selection kind is invalid")
        if "point" in selection and (
            kind != "face" or type(selection["point"]) is not list or len(selection["point"]) != 3
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in selection["point"])
        ):
            raise HistoryReplayError("session selection point is invalid")
        if "surface" in selection and (kind != "face" or type(selection["surface"]) is not dict):
            raise HistoryReplayError("session selection surface is invalid")
        if "internal" in selection and (kind != "face" or type(selection["internal"]) is not bool):
            raise HistoryReplayError("session selection internal flag is invalid")
        if "body_id" in selection and (kind != "face" or type(selection["body_id"]) is not str):
            raise HistoryReplayError("session selection body_id is invalid")
        if kind in {"face", "edge", "vertex"}:
            body_id = selection.get("body_id", self.active_body_id)
            body_mesh = self.body_meshes.get(body_id, {})
            collection = {"face": "face_surfaces", "edge": "edge_frames", "vertex": "vertices"}[kind]
            rows = body_mesh.get(collection) or []
            if type(ident) is not int or ident < 0 or ident >= len(rows) or body_id != self.active_body_id:
                raise HistoryReplayError("session selection references an unavailable entity")
        elif kind in {"body", "feature"}:
            known = self.bodies if kind == "body" else self.nodes
            if type(ident) is not str or ident not in known:
                raise HistoryReplayError("session selection references an unavailable ID")
        elif kind == "mesh_body":
            if type(ident) is not str or ident not in self.mesh_bodies:
                raise HistoryReplayError("session selection references an unavailable mesh body")
        else:
            raise HistoryReplayError("session selection kind is unsupported")
        return copy.deepcopy(selection)

    def current_sketch(self) -> dict | None:
        snapshot = None
        for nid in reversed(self.order):
            node = self.nodes[nid]
            if node.op in PLANAR_SKETCH_OPS:
                snapshot = copy.deepcopy(node.params)
                break
            if (
                snapshot is None
                and node.op in ("sketch_extrude", "sketch_revolve")
                and isinstance(node.params.get("sketch"), dict)
            ):
                snapshot = copy.deepcopy(node.params["sketch"])
        if snapshot and snapshot.get("plane_ref"):
            snapshot["plane"] = copy.deepcopy(self.works.resolve_plane(snapshot["plane_ref"]))
        return snapshot

    def sketch_node_id(self) -> str | None:
        for nid in reversed(self.order):
            if self.nodes[nid].op in PLANAR_SKETCH_OPS:
                return nid
        return None
