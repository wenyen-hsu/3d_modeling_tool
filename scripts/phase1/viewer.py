#!/usr/bin/env python3
"""CAD-chrome viewport plus Phase 5 open-chain joint drive.

Solids only via scripts/phase0/safe.py. Joints are UsdPhysics prims +
Pinocchio FK (not PhysX or FEA), with native geometric contact stopping. No raw usd-brep, no
lying unfillet API.

Chrome: document strip, grouped toolbar, left 時間軸, center 3D view,
thin status bar. Sketch is a replay node, so the history list is labeled
時間軸.
"""

from __future__ import annotations

import argparse
import ast
import base64
import copy
import csv
import hashlib
import importlib.util
import ipaddress
import io
import json
import math
import os
import re
import stat
import sys
import tempfile
import threading
import uuid
import time
import webbrowser
from functools import wraps
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import combinations
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, unquote, urlparse
from urllib.request import Request, urlopen

if __package__:
    from . import selection_filters as _selection
else:
    import selection_filters as _selection

HERE = Path(__file__).resolve().parent
HISTORY_PATH = HERE.parent / "phase2" / "history.py"
SKETCH_PATH = HERE.parent / "phase3" / "sketch.py"
SOLVER_PATH = HERE.parent / "phase3" / "solver.py"
JOINTS_PATH = HERE.parent / "phase5" / "joints.py"
KINEMATICS_PATH = HERE.parent / "phase5" / "kinematics.py"
STATIC = HERE / "static"
SESSIONS_DIR = HERE / "sessions"
EXPORTS_DIR = HERE / "exports"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_history():
    return _load_module("phase2_history", HISTORY_PATH)


_hist = _load_history()

# A trailing '?' marks an optional argument. HTTP angles are degrees.
SKETCH_TOOL_ACTIONS = {
    "project": {"sources": "projection_sources?", "edge_ids": "indices?", "linked": "bool?", "unlink": "ids?",
                "body_id": "id?", "topology_revision": "id?"},
    "intersect": {"sources": "projection_sources?", "linked": "bool?"},
    "midpoint_line": {"center": "point", "end": "point"},
    "sketch_point": {"p": "point"},
    "rectangle_two_point": {"a": "point", "b": "point"},
    "rectangle_three_point": {"a": "point", "b": "point", "third": "point"},
    "rectangle_center": {"center": "point", "corner": "point"},
    "circle_center_diameter": {"center": "point", "diameter": "number"},
    "circle_two_point": {"a": "point", "b": "point"},
    "circle_three_point": {"a": "point", "b": "point", "c": "point"},
    "circle_two_tangent": {"first": "id", "second": "id", "radius": "number", "sides": "sides?", "near": "point?"},
    "circle_three_tangent": {"first": "id", "second": "id", "third": "id"},
    "arc_three_point": {"start": "point", "through": "point", "end": "point"},
    "arc_center_point": {"center": "point", "start": "point", "end_angle_point": "point", "ccw": "bool?"},
    "arc_tangent": {"source": "id", "end": "point"},
    "polygon_inscribed": {"center": "point", "sides": "count", "radius": "number", "rotation": "degrees?"},
    "polygon_circumscribed": {"center": "point", "sides": "count", "apothem": "number", "rotation": "degrees?"},
    "polygon_edge": {"a": "point", "b": "point", "sides": "count"},
    "slot_center_to_center": {"a": "point", "b": "point", "width": "number"},
    "slot_overall": {"a": "point", "b": "point", "width": "number"},
    "slot_center_point": {"center": "point", "end_center": "point", "width": "number"},
    "slot_arc_three_point": {"start": "point", "through": "point", "end": "point", "width": "number"},
    "slot_arc_center": {"center": "point", "start": "point", "end": "point", "width": "number", "ccw": "bool?"},
    "ellipse": {"center": "point", "major": "point", "minor": "point"},
    "conic": {"start": "point", "end": "point", "apex": "point", "rho": "number"},
    "spline_control": {"points": "points"},
    "spline_fit": {"points": "points", "closed": "bool?"},
    "text_frame": {"text": "text", "frame": "frame", "height": "number", "font": "font?"},
    "text_on_path": {"text": "text", "path": "id", "height": "number", "font": "font?"},
    "construction_toggle": {"ids": "ids"},
    "centerline": {"a": "point", "b": "point"},
    "trim": {"entity_id": "id", "pick": "point", "cutter_id": "id?"},
    "extend": {"entity_id": "id", "endpoint": "endpoint?", "cutter_id": "id?"},
    "break_curve": {"entity_id": "id", "at": "point?"},
    "fillet": {"first": "id", "second": "id", "radius": "number"},
    "chamfer_equal": {"first": "id", "second": "id", "distance": "number"},
    "chamfer_two_distance": {"first": "id", "second": "id", "distance1": "number", "distance2": "number"},
    "chamfer_distance_angle": {"first": "id", "second": "id", "distance": "number", "angle": "degrees"},
    "offset": {"ids": "ids", "distance": "number"},
    "move_copy": {"ids": "ids", "translation": "uv?", "rotation": "degrees?", "center": "point?", "copy": "bool?"},
    "scale": {"ids": "ids", "center": "point", "factor": "number"},
    "change_parameters": {"entity_id": "id", "params": "params"},
    "blend_curve": {"first": "id", "second": "id", "first_endpoint": "endpoint?", "second_endpoint": "endpoint?"},
    "mirror": {"ids": "ids", "axis": "id"},
    "pattern_rectangular": {"ids": "ids", "nx": "count", "ny": "count", "dx": "number", "dy": "number"},
    "pattern_circular": {"ids": "ids", "center": "point", "count": "count", "total_angle": "degrees?"},
}


def _sketch_tool_value(name, value, kind):
    def invalid():
        raise ValueError(f"{name} must be {kind}")

    if kind == "projection_sources":
        return _hist._sketch._tools()._projection().sources(value, "project")
    if kind == "indices":
        if not isinstance(value, list) or any(type(v) is not int or v < 0 for v in value):
            invalid()
        return value
    if kind in ("number", "degrees", "count"):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            invalid()
        if not math.isfinite(value):
            invalid()
        if kind == "count" and (int(value) != value or value < 1):
            invalid()
        return math.radians(value) if kind == "degrees" else value
    if kind in ("id", "text", "font", "endpoint"):
        if kind == "font" and value is None:
            return None
        if not isinstance(value, str) or not value.strip():
            invalid()
        if kind == "endpoint" and value not in ("start", "end"):
            invalid()
        return value
    if kind == "bool":
        if not isinstance(value, bool):
            invalid()
        return value
    if kind == "point" and isinstance(value, str):
        return _sketch_tool_value(name, value, "id")
    if kind in ("point", "uv"):
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            invalid()
        return [_sketch_tool_value(name, v, "number") for v in value]
    if kind in ("points", "frame", "ids", "sides"):
        if not isinstance(value, (list, tuple)) or not value:
            invalid()
        if kind in ("frame", "sides") and len(value) != 2:
            invalid()
        if kind == "sides":
            if any(isinstance(v, bool) or v not in (-1, 1) for v in value):
                invalid()
            return list(value)
        return [_sketch_tool_value(name, v, "id" if kind == "ids" else "point") for v in value]
    if kind == "params":
        allowed = {"radius", "major_radius", "minor_radius", "rho", "width", "apothem", "text", "height"}
        if not isinstance(value, dict) or not value or set(value) - allowed:
            invalid()
        return {k: _sketch_tool_value(k, v, "text" if k == "text" else "number") for k, v in value.items()}
    invalid()


def _sketch_tool_arguments(action, data):
    if not isinstance(data, dict):
        raise ValueError("sketch tool arguments must be an object")
    schema = SKETCH_TOOL_ACTIONS[action]
    unknown = set(data) - set(schema) - {"action"}
    if unknown:
        raise ValueError(f"unknown arguments for {action}: {', '.join(sorted(unknown))}")
    arguments = {}
    for name, kind in schema.items():
        if name not in data:
            if not kind.endswith("?"):
                raise ValueError(f"{action} requires {name}")
            continue
        arguments[name] = _sketch_tool_value(name, data[name], kind.rstrip("?"))
    if "entity_id" in arguments:
        arguments["eid"] = arguments.pop("entity_id")
    if action == "change_parameters":
        arguments.update(arguments.pop("params"))
    return arguments


_replay_validation = _load_module("replay_validation", HERE / "replay_validation.py")
_geometry_verification = _load_module("geometry_verification", HERE / "geometry_verification.py")
CREATE_OPS = _hist.CREATE_OPS
MODIFY_OPS = _hist.MODIFY_OPS
PLANE_OPS = _hist.PLANE_OPS
WORK_OPS = _hist.WORK_OPS
ALL_OPS = _hist.ALL_OPS
HistoryDAG = _hist.HistoryDAG
HistoryReplayError = _hist.HistoryReplayError
query_from_selection = _hist.query_from_selection


def _press_pull_face_query(mesh, selection, explicit_query):
    if explicit_query is None:
        if not isinstance(selection, dict) or selection.get("kind") != "face":
            raise HistoryReplayError("press_pull requires a selected face or explicit face query")
        ident = selection.get("id")
        frames = (mesh or {}).get("face_frames") or []
        if (
            isinstance(ident, bool)
            or not isinstance(ident, int)
            or ident < 0
            or ident >= len(frames)
            or not isinstance(frames[ident], dict)
            or frames[ident].get("id") != ident
        ):
            raise HistoryReplayError("press_pull selected face is invalid")
        explicit_query = query_from_selection(selection, mesh)

    if not isinstance(explicit_query, dict) or explicit_query.get("kind") != "face":
        raise HistoryReplayError("press_pull requires a face query")

    def finite_vec3(value, label):
        if not isinstance(value, (list, tuple)) or len(value) != 3:
            raise HistoryReplayError(f"press_pull face query {label} must be a finite 3-vector")
        vector = []
        for item in value:
            if isinstance(item, bool) or not isinstance(item, (int, float)):
                raise HistoryReplayError(f"press_pull face query {label} must be a finite 3-vector")
            try:
                number = float(item)
            except (OverflowError, ValueError):
                raise HistoryReplayError(f"press_pull face query {label} must be a finite 3-vector") from None
            if not math.isfinite(number):
                raise HistoryReplayError(f"press_pull face query {label} must be a finite 3-vector")
            vector.append(number)
        return vector

    near = finite_vec3(explicit_query.get("near"), "near")
    normal = finite_vec3(explicit_query.get("normal"), "normal")
    if math.hypot(*normal) == 0.0:
        raise HistoryReplayError("press_pull face query normal must be non-zero")
    query = {"kind": "face", "near": near, "normal": normal}
    try:
        resolved = _hist.resolve_query(mesh, query)
    except Exception as exc:
        raise HistoryReplayError(f"press_pull face query is invalid: {exc}") from exc
    face_id = resolved.get("face_id") if isinstance(resolved, dict) else None
    frames = (mesh or {}).get("face_frames") or []
    if (
        isinstance(face_id, bool)
        or not isinstance(face_id, int)
        or face_id < 0
        or face_id >= len(frames)
    ):
        raise HistoryReplayError("press_pull face query does not resolve to a face")
    return query


def _forbid_raw_kernel(*paths: Path) -> None:
    if not paths:
        paths = (Path(__file__), HISTORY_PATH, SKETCH_PATH, SOLVER_PATH, JOINTS_PATH, KINEMATICS_PATH)
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "usd_brep" or alias.name.startswith("usd_brep."):
                        raise RuntimeError(f"{path.name} must not import usd-brep")
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module == "usd_brep" or node.module.startswith("usd_brep."):
                    raise RuntimeError(f"{path.name} must not import usd-brep")


_joints = _load_module("phase5_joints", JOINTS_PATH)
_kinematics = _load_module("phase5_kinematics", KINEMATICS_PATH)
JointError = _joints.JointError

DOCUMENT_FORMAT = "3d-modeling-tool-workbench"
LEGACY_DOCUMENT_VERSION = 1
DOCUMENT_VERSION = 3
MAX_DOCUMENT_BYTES = 16 * 1024 * 1024
MAX_STEP_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_UNDO_REDO_DEPTH = 50
MAX_UNDO_REDO_BYTES = 8 * 1024 * 1024
MAX_COMPONENTS = 100
MAX_ASSEMBLY_JOINTS = 200
DEFAULT_INTERFERENCE_SAMPLES = 21
MAX_INTERFERENCE_SAMPLES = 101
MAX_INTERFERENCE_OPERATIONS = 1000
INTERFERENCE_VOLUME_THRESHOLD_MM3 = 1e-6
MAX_MCP_SNAPSHOT_BYTES = 4 * 1024 * 1024
DEFAULT_MATERIAL = {"name": "Steel", "density_kg_m3": 7850.0}
WORKBENCH_MODULE_MARKER = "<!-- workbench-modules -->"
INITIAL_LOCALE_MARKER = "__WORKBENCH_INITIAL_LOCALE__"
OPTIONAL_WORKBENCH_MODULES = ("guide.js", "assistant.js")
SUPPORTED_LOCALES = frozenset(("en", "zh-TW"))
MAX_PREFERENCE_BYTES = 256
PARAMETER_CSV_FIELDS = ("name", "type", "unit", "expression")
MAX_PARAMETER_CSV_BYTES = 512 * 1024
STATIC_MIME_TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}


def _preferences_path(
    home: Path | None = None,
    platform: str | None = None,
    environment: dict | None = None,
) -> Path:
    home = home or Path.home()
    platform = platform or sys.platform
    environment = os.environ if environment is None else environment
    if platform == "darwin":
        root = home / "Library" / "Application Support"
    elif platform.startswith("win"):
        root = Path(environment.get("APPDATA") or (home / "AppData" / "Roaming"))
    else:
        xdg_config_home = environment.get("XDG_CONFIG_HOME")
        root = (
            Path(xdg_config_home)
            if xdg_config_home and Path(xdg_config_home).is_absolute()
            else home / ".config"
        )
    return root / "3D Modeling Tool" / "preferences.json"


PREFERENCES_PATH = _preferences_path()


def _packaged_user_data_dir() -> Path | None:
    if getattr(sys, "frozen", False) and sys.platform == "darwin":
        return PREFERENCES_PATH.parent
    return None


_packaged_data_dir = _packaged_user_data_dir()
DEFAULT_EXPORTS_DIR = _packaged_data_dir / "exports" if _packaged_data_dir else EXPORTS_DIR
DEFAULT_SESSION_PATH = _packaged_data_dir / "sessions" / "session.json" if _packaged_data_dir else SESSIONS_DIR / "session.json"
DEFAULT_STEP_PATH = DEFAULT_EXPORTS_DIR / "part.step"
DEFAULT_STL_PATH = DEFAULT_EXPORTS_DIR / "part.stl"
DEFAULT_USD_PATH = DEFAULT_EXPORTS_DIR / "assembly.usda"


class DocumentError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.status = 423 if code == "geometry_verifying" else 413 if code in {"document_too_large", "mesh_too_large"} else 400


class StepError(ValueError):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


def _document_backup_path(preferences_path: Path | None = None) -> Path:
    preferences_path = preferences_path or PREFERENCES_PATH
    return preferences_path.with_name("last-saved-document.cadworkbench.json")


_atomic_write_bytes = _load_module(
    "workbench_atomic", HERE.parent / "common" / "atomic.py"
).atomic_write_bytes


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise DocumentError("duplicate_key", "duplicate JSON object key")
        result[key] = value
    return result


def _reject_json_constant(value: str):
    raise DocumentError("invalid_json", f"non-standard JSON number {value} is not allowed")


def _parse_document_bytes(raw: bytes) -> dict:
    if len(raw) > MAX_DOCUMENT_BYTES:
        raise DocumentError("document_too_large", "document exceeds the 16 MiB size limit")
    try:
        document = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_json_object,
            parse_constant=_reject_json_constant,
        )
    except DocumentError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise DocumentError("invalid_json", "document JSON is invalid or truncated") from exc
    if type(document) is not dict:
        raise DocumentError("invalid_document", "document must be a JSON object")
    return document


def _canonical_json_value(value):
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise DocumentError("invalid_document", "document contains a non-finite number")
        return int(value) if value.is_integer() else value
    if isinstance(value, (list, tuple)):
        return [_canonical_json_value(item) for item in value]
    if isinstance(value, dict):
        if not all(type(key) is str for key in value):
            raise DocumentError("invalid_document", "document object keys must be strings")
        return {key: _canonical_json_value(item) for key, item in value.items()}
    raise DocumentError(
        "invalid_document", f"document contains unsupported JSON value {type(value).__name__}"
    )


def _document_content_digest(document: dict) -> str:
    content = {
        key: value
        for key, value in document.items()
        if key not in {"version", "integrity", "replay_artifact"}
    }
    if (
        "undo_redo" not in content
        and document.get("version", LEGACY_DOCUMENT_VERSION) == LEGACY_DOCUMENT_VERSION
    ):
        content["undo_redo"] = {"version": 1, "undo": [], "redo": []}
    canonical = _canonical_json_value(content)
    encoded = json.dumps(
        canonical,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _encode_document(document: dict) -> tuple[dict, bytes]:
    document = copy.deepcopy(document)
    undo_redo_size = len(
        json.dumps(document.get("undo_redo"), allow_nan=False, separators=(",", ":")).encode("utf-8")
    )
    if undo_redo_size > MAX_UNDO_REDO_BYTES:
        raise DocumentError("document_too_large", "undo_redo exceeds the 8 MiB size limit")
    document["version"] = DOCUMENT_VERSION
    document["integrity"] = {
        "algorithm": "sha256",
        "digest": _document_content_digest(document),
    }
    encoded = json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_DOCUMENT_BYTES:
        raise DocumentError("document_too_large", "document exceeds the 16 MiB size limit")
    return document, encoded


_encode_document_v2 = _encode_document


def _validate_document_envelope(document: dict) -> tuple[int, str]:
    if type(document) is not dict:
        raise DocumentError("invalid_document", "not a supported CAD workbench document")
    try:
        _finite_tree(document)
        encoded = json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except DocumentError:
        raise
    except (TypeError, ValueError, OverflowError) as exc:
        raise DocumentError("invalid_document", f"document is not valid JSON data: {exc}") from exc
    if len(encoded) > MAX_DOCUMENT_BYTES:
        raise DocumentError("document_too_large", "document exceeds the 16 MiB size limit")
    if document.get("format") != DOCUMENT_FORMAT:
        raise DocumentError("invalid_document", "not a supported CAD workbench document")
    version = document.get("version")
    if type(version) is not int:
        raise DocumentError("invalid_version", "document version must be an integer")
    if version not in (LEGACY_DOCUMENT_VERSION, 2, DOCUMENT_VERSION):
        raise DocumentError("unsupported_version", f"unsupported document version {version!r}")
    required = {"format", "version", "name", "units", "material", "history", "components", "assembly"}
    allowed = required.copy()
    allowed.add("replay_artifact")
    if version == LEGACY_DOCUMENT_VERSION:
        allowed.add("undo_redo")
    else:
        required |= {"undo_redo", "integrity"}
        allowed |= {"undo_redo", "integrity"}
        allowed.update(("active_body_id", "link_source_id"))
    if version == DOCUMENT_VERSION:
        allowed.update(("kinematics", "compatibility"))
    if not required.issubset(document) or set(document) - allowed:
        raise DocumentError("invalid_document", "document has missing or unsupported fields")
    if version == LEGACY_DOCUMENT_VERSION:
        return version, _document_content_digest(document)
    integrity = document.get("integrity")
    if (
        type(integrity) is not dict
        or set(integrity) != {"algorithm", "digest"}
        or integrity.get("algorithm") != "sha256"
        or not isinstance(integrity.get("digest"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", integrity["digest"])
    ):
        raise DocumentError("invalid_integrity", "document integrity block is invalid")
    digest = _document_content_digest(document)
    if integrity["digest"] != digest:
        raise DocumentError("integrity_mismatch", "document SHA-256 integrity check failed")
    return version, digest


def _read_locale_preference(path: Path | None = None) -> str | None:
    try:
        with (path or PREFERENCES_PATH).open("rb") as source:
            raw = source.read(MAX_PREFERENCE_BYTES + 1)
        if len(raw) > MAX_PREFERENCE_BYTES:
            return None
        preferences = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_json_object)
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    if type(preferences) is not dict or set(preferences) != {"locale"}:
        return None
    locale = preferences["locale"]
    return locale if type(locale) is str and locale in SUPPORTED_LOCALES else None


def _write_locale_preference(locale: object, path: Path | None = None) -> None:
    if type(locale) is not str or locale not in SUPPORTED_LOCALES:
        raise ValueError("locale must be en or zh-TW")
    target = path or PREFERENCES_PATH
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=target.parent
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as temporary:
            fd = -1
            json.dump({"locale": locale}, temporary, separators=(",", ":"))
            temporary.write("\n")
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_name, target)
    finally:
        if fd >= 0:
            os.close(fd)
        Path(temporary_name).unlink(missing_ok=True)


def _inject_initial_locale(html: str, locale: str | None) -> str:
    value = locale if locale in SUPPORTED_LOCALES else ""
    return html.replace(INITIAL_LOCALE_MARKER, value, 1)


def _resolved_static_file(relative_path: str, static_root: Path = STATIC) -> Path | None:
    relative_path = unquote(str(relative_path))
    if not relative_path or "\x00" in relative_path or "\\" in relative_path:
        return None
    requested = Path(relative_path)
    if requested.is_absolute():
        return None
    root = Path(static_root).resolve()
    try:
        resolved = (root / requested).resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, RuntimeError, ValueError):
        return None
    return resolved if resolved.is_file() else None


def _optional_module_tags(static_root: Path = STATIC) -> str:
    tags = []
    for filename in OPTIONAL_WORKBENCH_MODULES:
        asset = _resolved_static_file(filename, static_root)
        if asset is not None and asset.suffix.lower() == ".js":
            tags.append(f'<script defer src="/{filename}"></script>')
    return "\n".join(tags)


def _inject_optional_modules(html: str, static_root: Path = STATIC) -> str:
    html = _inject_initial_locale(html, _read_locale_preference())
    return html.replace(WORKBENCH_MODULE_MARKER, _optional_module_tags(static_root), 1)


def _static_content_type(path: Path) -> str | None:
    return STATIC_MIME_TYPES.get(path.suffix.lower())


def _session_locked(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self.lock:
            if getattr(self, "_geometry_verification", {}).get("status") == "unverified" and method.__name__ not in {"payload", "fail_payload", "backup_metadata", "geometry_verification_status"}:
                raise DocumentError("geometry_verifying", "Verifying geometry… This operation is blocked until verification finishes.")
            return method(self, *args, **kwargs)

    return wrapped


def _authority_transaction(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        if getattr(self, "_authority_transaction_depth", 0):
            return method(self, *args, **kwargs)
        if method.__name__ == "assembly_action":
            action = args[0] if args else kwargs.get("action")
            if action in {"check_static_interference", "fastener_stack", "check_interference"}:
                return method(self, *args, **kwargs)
        authority = self.assembly_authority
        authority_state = authority.capture_state()
        previous = self.__dict__.copy()
        transactional_fields = {}
        for name in (
            "components", "_legacy_component_histories", "_compatibility_component_state",
            "_legacy_assembly_state", "compatibility_extension", "kinematic_components",
            "material", "undo_stack", "redo_stack",
        ):
            if name in previous:
                transactional_fields[name] = copy.deepcopy(getattr(self, name))
        for name in ("component_bodies", "_measurement_cache"):
            if name in previous:
                transactional_fields[name] = dict(getattr(self, name))
        owner = self.assembly
        owner_engine = owner._engine if owner is not None else None
        owner_state = owner._capture_mutation_state() if owner is not None else None
        self._authority_transaction_depth = 1
        try:
            return method(self, *args, **kwargs)
        except Exception:
            authority.restore_state(authority_state)
            if owner is not None and owner_state is not None:
                owner._restore_mutation_state(owner_state)
                owner._engine = owner_engine
            self.__dict__.clear()
            self.__dict__.update(previous)
            for name, value in transactional_fields.items():
                setattr(self, name, value)
            raise
        finally:
            self._authority_transaction_depth = 0

    return wrapped


def _identifier(value, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", value):
        raise ValueError(f"{label} must be a 1–64 character identifier")
    return value


def _legacy_component_id(name: str) -> str:
    return "part_" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:24]


def _finite_number(value, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a number")
    try:
        result = float(value)
    except (OverflowError, ValueError) as exc:
        raise ValueError(f"{label} must be finite") from exc
    if not math.isfinite(result):
        raise ValueError(f"{label} must be finite")
    return result


def _is_loopback_address(value: str) -> bool:
    if not isinstance(value, str):
        return False
    try:
        address = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        return address.ipv4_mapped.is_loopback
    return address.is_loopback


def _finite_tree(value, depth: int = 0) -> None:
    if depth > 64:
        raise ValueError("document nesting exceeds 64 levels")
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return
    if isinstance(value, int):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("document contains a non-finite number")
        return
    if isinstance(value, list):
        for item in value:
            _finite_tree(item, depth + 1)
        return
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise ValueError("document object keys must be strings")
        for item in value.values():
            _finite_tree(item, depth + 1)
        return
    raise ValueError(f"document contains unsupported value {type(value).__name__}")


def _material(value: dict) -> dict:
    if not isinstance(value, dict):
        raise ValueError("material must be an object")
    name = value.get("name")
    density = value.get("density_kg_m3")
    if not isinstance(name, str) or not name.strip() or len(name) > 100:
        raise ValueError("material name must contain 1–100 characters")
    if isinstance(density, bool) or not isinstance(density, (int, float)):
        raise ValueError("material density must be a number in kg/m³")
    density = _finite_number(density, "material density")
    if not math.isfinite(density) or density <= 0 or density > 1_000_000:
        raise ValueError("material density must be finite and between 0 and 1,000,000 kg/m³")
    return {"name": name.strip(), "density_kg_m3": density}


def _history_definitions(dag: HistoryDAG) -> list[dict]:
    return [
        {key: copy.deepcopy(node[key]) for key in ("id", "op", "params", "query", "parents")}
        for node in dag.to_list()
    ]


def _dxf_sketch(source: bytes) -> dict:
    sketch = _hist._sketch.empty_sketch()
    lines = source.decode("utf-8-sig").splitlines()
    if len(lines) % 2:
        raise ValueError("DXF has a truncated group pair")
    groups = [(int(code), value.strip()) for code, value in zip(lines[::2], lines[1::2]) if int(code) != 999]
    if not groups or groups.pop() != (0, "EOF"):
        raise ValueError("DXF has no EOF marker")
    sections = {}
    cursor = 0
    while cursor < len(groups):
        if (
            cursor + 1 == len(groups)
            or groups[cursor] != (0, "SECTION")
            or groups[cursor + 1][0] != 2
        ):
            raise ValueError("DXF has invalid section framing")
        name = groups[cursor + 1][1]
        if name in sections:
            raise ValueError("DXF repeats a section")
        end = groups.index((0, "ENDSEC"), cursor + 2)
        sections[name] = groups[cursor + 2:end]
        cursor = end + 1
    header = sections.get("HEADER", [])
    if not any(a == (9, "$INSUNITS") and b == (70, "4") for a, b in zip(header, header[1:])):
        raise ValueError("DXF requires explicit millimetre insertion units")

    entities = sections.get("ENTITIES", [])
    layers = {}
    cursor = 0
    while cursor < len(entities):
        code, kind = entities[cursor]
        if code != 0 or kind not in {"LINE", "CIRCLE"}:
            raise ValueError("DXF supports only LINE and CIRCLE model-space entities")
        cursor += 1
        fields = {}
        while cursor < len(entities) and entities[cursor][0] != 0:
            tag, value = entities[cursor]
            fields[tag] = value
            cursor += 1
        if len(layers) >= 100 or not fields.get(8):
            raise ValueError("DXF requires layers and supports at most 100 entities")
        if (
            fields.get(67, "0") != "0"
            or any(float(fields.get(tag, 0)) != 0 for tag in (30, 31, 39, 210, 220))
            or float(fields.get(230, 1)) != 1
        ):
            raise ValueError("DXF requires flat XY model-space entities")
        required = (10, 20, 11, 21) if kind == "LINE" else (10, 20, 40)
        if any(tag not in fields for tag in required):
            raise ValueError(f"DXF {kind} is missing coordinates or radius")
        start = (float(fields[10]), float(fields[20]))
        if kind == "LINE":
            end = (float(fields[11]), float(fields[21]))
            if start == end:
                raise ValueError("DXF LINE has zero length")
            entity_id = _hist._sketch.add_line(sketch, start, end)
        else:
            entity_id = _hist._sketch.add_circle(sketch, start, float(fields[40]))
        layers[entity_id] = fields[8]
    if not layers:
        raise ValueError("DXF contains no supported model-space entities")
    return {**sketch, "source_layers": layers}


def _fresh_dag(definitions: list[dict], body_id: str | None = None, *, replay_artifact=None) -> HistoryDAG:
    dag = HistoryDAG()
    _replay_validation.load_definitions(dag, definitions, replay_artifact=replay_artifact)
    if body_id is not None:
        if type(body_id) is not str or body_id not in dag.bodies:
            raise HistoryReplayError(f"component references missing body id {body_id!r}")
        dag.select_body(body_id)
    return dag


def _validated_undo_redo(document: dict) -> tuple[list[list[dict]], list[list[dict]]]:
    if "undo_redo" not in document:
        return [], []
    block = document["undo_redo"]
    if not isinstance(block, dict) or set(block) != {"version", "undo", "redo"}:
        raise ValueError("undo_redo must contain only version, undo, and redo")
    if type(block["version"]) is not int or block["version"] != 1:
        raise ValueError("unsupported undo_redo version")
    try:
        encoded = json.dumps(block, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"undo_redo is not valid JSON data: {exc}") from exc
    if len(encoded) > MAX_UNDO_REDO_BYTES:
        raise ValueError("undo_redo exceeds the 8 MiB size limit")

    allowed_node_keys = {"id", "op", "params", "query", "parents"}
    stacks = []
    for name in ("undo", "redo"):
        raw_stack = block[name]
        if not isinstance(raw_stack, list) or len(raw_stack) > MAX_UNDO_REDO_DEPTH:
            raise ValueError(f"undo_redo {name} must contain at most {MAX_UNDO_REDO_DEPTH} snapshots")
        validated = []
        for index, definitions in enumerate(raw_stack):
            label = f"undo_redo {name} snapshot {index}"
            if not isinstance(definitions, list) or len(definitions) > 1000:
                raise ValueError(f"{label} must contain at most 1000 history nodes")
            if any(not isinstance(node, dict) or set(node) != allowed_node_keys for node in definitions):
                raise ValueError(f"{label} has an invalid history node shape")
            try:
                candidate = HistoryDAG()
                candidate.load_definitions(definitions, validate_only=True)
            except Exception as exc:
                raise ValueError(f"{label} is invalid: {exc}") from exc
            validated.append(_history_definitions(candidate))
        stacks.append(validated)
    return stacks[0], stacks[1]


def _link_source_id(value: object) -> str:
    if type(value) is not str or not re.fullmatch(r"[0-9a-f]{32}", value):
        raise ValueError("invalid linked source document ID")
    return value


def _external_reference(value: object) -> dict:
    if (
        type(value) is not dict
        or not {"kind", "source_id", "revision", "body_id", "linked"} <= set(value)
            <= {"kind", "source_id", "revision", "body_id", "linked", "catalog"}
        or value["kind"] not in ("external", "insert", "derive")
        or type(value["revision"]) is not str
        or not re.fullmatch(r"[0-9a-f]{64}", value["revision"])
        or type(value["body_id"]) is not str
        or not value["body_id"]
        or type(value["linked"]) is not bool
    ):
        raise ValueError("invalid external component reference")
    _link_source_id(value["source_id"])
    if "catalog" in value:
        _catalog.validate_reference(value["catalog"])
    return copy.deepcopy(value)


def _validate_document_shapes(document: dict) -> None:
    material_keys = {"name", "density_kg_m3"}
    history_keys = {"id", "op", "params", "query", "parents"}
    if (
        "active_body_id" in document
        and document["active_body_id"] is not None
        and type(document["active_body_id"]) is not str
    ):
        raise DocumentError("invalid_document", "active_body_id must be a string or null")
    if "compatibility" in document:
        extension = document["compatibility"]
        if document.get("version") != DOCUMENT_VERSION or type(extension) is not dict:
            raise DocumentError("invalid_document", "compatibility extension has an unsupported version or shape")
        if extension.get("version") == 1:
            if set(extension) != {"version", "session"} or type(extension.get("session")) is not dict:
                raise DocumentError("invalid_document", "compatibility extension has an unsupported version or shape")
            try:
                Session().import_session(extension["session"])
            except Exception as exc:
                raise DocumentError("invalid_document", f"compatibility session is invalid: {exc}") from exc
        elif extension.get("version") == 2:
            if set(extension) != {"version", "next_id", "selection", "active_component"}:
                raise DocumentError("invalid_document", "compatibility metadata has an unsupported shape")
            if type(extension["next_id"]) is not int or not 1 <= extension["next_id"] < 10**63:
                raise DocumentError("invalid_document", "compatibility next_id must be a positive integer")
            if extension["selection"] is not None and type(extension["selection"]) is not dict:
                raise DocumentError("invalid_document", "compatibility selection must be an object or null")
            active = extension["active_component"]
            if active is not None and (type(active) is not str or not active.strip() or len(active) > 100):
                raise DocumentError("invalid_document", "compatibility active_component is invalid")
        elif extension.get("version") == 3:
            if set(extension) != {"version", "next_id", "selection", "active_component", "components"}:
                raise DocumentError("invalid_document", "compatibility metadata has an unsupported shape")
            if type(extension["next_id"]) is not int or not 1 <= extension["next_id"] < 10**63:
                raise DocumentError("invalid_document", "compatibility next_id must be a positive integer")
            if extension["selection"] is not None and type(extension["selection"]) is not dict:
                raise DocumentError("invalid_document", "compatibility selection must be an object or null")
            active = extension["active_component"]
            if active is not None and (type(active) is not str or not active.strip() or len(active) > 100):
                raise DocumentError("invalid_document", "compatibility active_component is invalid")
            components = extension["components"]
            if type(components) is not dict or len(components) > MAX_COMPONENTS:
                raise DocumentError("invalid_document", "compatibility component metadata is invalid")
            for pid, state in components.items():
                if (type(pid) is not str or type(state) is not dict
                        or set(state) != {"next_id", "selection"}
                        or type(state["next_id"]) is not int or not 1 <= state["next_id"] < 10**63
                        or (state["selection"] is not None and type(state["selection"]) is not dict)):
                    raise DocumentError("invalid_document", "compatibility component metadata has an invalid shape")
        else:
            raise DocumentError("invalid_document", "compatibility extension has an unsupported version or shape")
    if type(document.get("material")) is not dict or set(document["material"]) != material_keys:
        raise DocumentError("invalid_document", "document material has an invalid shape")
    if type(document.get("history")) is not list or len(document["history"]) > 1000 or any(
        type(node) is not dict or set(node) != history_keys for node in document["history"]
    ):
        raise DocumentError("invalid_document", "document history has an invalid node shape")
    if type(document.get("components")) is not list or len(document["components"]) > MAX_COMPONENTS:
        raise DocumentError("invalid_document", "document components must be a list")
    for component in document["components"]:
        component_keys = {"id", "name", "material", "history"}
        if (
            type(component) is not dict
            or not component_keys <= set(component) <= component_keys | {"body_id", "external"}
        ):
            raise DocumentError("invalid_document", "component snapshot has an invalid shape")
        if "external" in component:
            external = _external_reference(component["external"])
            if document["version"] == LEGACY_DOCUMENT_VERSION or external["body_id"] != component.get("body_id"):
                raise ValueError("external reference must identify the captured source body")
        if "body_id" in component and type(component["body_id"]) is not str:
            raise DocumentError("invalid_document", "component body_id must be a string")
        if type(component["material"]) is not dict or set(component["material"]) != material_keys:
            raise DocumentError("invalid_document", "component material has an invalid shape")
        if type(component["history"]) is not list or len(component["history"]) > 1000 or any(
            type(node) is not dict or set(node) != history_keys for node in component["history"]
        ):
            raise DocumentError("invalid_document", "component history has an invalid node shape")
    assembly = document.get("assembly")
    if assembly is None:
        return
    assembly_keys = {"name", "root", "parts", "joints"}
    optional_assembly = {"joint_origins", "motion_links"}
    if type(assembly) is not dict or set(assembly) - (assembly_keys | optional_assembly) or not assembly_keys <= set(assembly):
        raise DocumentError("invalid_document", "assembly definition has an invalid shape")
    origins = assembly.get("joint_origins", [])
    if (type(origins) is not list or len(origins) > MAX_ASSEMBLY_JOINTS
            or any(type(row) is not dict or set(row) != {"id", "xyz"} for row in origins)):
        raise DocumentError("invalid_document", "assembly joint origins have an invalid shape")
    motion_links = assembly.get("motion_links", [])
    if (type(motion_links) is not list or len(motion_links) > MAX_ASSEMBLY_JOINTS
            or any(type(row) is not dict or set(row) != {"driver", "driven", "ratio", "offset"}
                   for row in motion_links)):
        raise DocumentError("invalid_document", "assembly motion links have an invalid shape")
    if type(assembly.get("parts")) is not list or len(assembly["parts"]) > MAX_COMPONENTS or any(
        type(part) is not dict or set(part) != {"id", "local_from_joint"}
        for part in assembly["parts"]
    ):
        raise DocumentError("invalid_document", "assembly parts have an invalid shape")
    joint_keys = {
        "id", "kind", "parent", "child", "origin", "axis", "lower", "upper",
        "target", "slide", "slide_y",
    }
    if (
        type(assembly.get("joints")) is not list
        or len(assembly["joints"]) > MAX_ASSEMBLY_JOINTS
        or any(
            type(joint) is not dict or set(joint) != joint_keys for joint in assembly["joints"]
        )
    ):
        raise DocumentError("invalid_document", "assembly joints have an invalid shape")


DEMO_BOXES = {
    "revolute": {"base": (10.0, 10.0, 2.0), "arm": (8.0, 2.0, 2.0)},
    "slider": {"base": (10.0, 10.0, 2.0), "slide": (3.0, 3.0, 3.0)},
    "rigid": {"base": (10.0, 10.0, 2.0), "cap": (4.0, 4.0, 2.0)},
    "cylindrical": {"base": (10.0, 10.0, 2.0), "arm": (8.0, 2.0, 2.0)},
    "spherical": {"base": (10.0, 10.0, 2.0), "arm": (8.0, 2.0, 2.0)},
    "pin_slot": {"base": (10.0, 10.0, 2.0), "arm": (8.0, 2.0, 2.0)},
    "planar": {"base": (10.0, 10.0, 2.0), "plate": (4.0, 3.0, 1.0)},
    "arm": {"base": (10.0, 10.0, 2.0), "upper": (8.0, 2.0, 2.0), "fore": (3.0, 2.0, 2.0)},
    "multi": {"base": (12.0, 8.0, 2.0), "arm_a": (6.0, 2.0, 2.0), "arm_b": (5.0, 2.0, 2.0)},
    "gears": {"base": (14.0, 6.0, 2.0), "gear_a": (4.0, 2.0, 2.0), "gear_b": (4.0, 2.0, 2.0)},
}


def _mesh_measurement_payload(body: dict) -> dict:
    measured = _hist._mesh_operations.measure_mesh(body)
    return {
        "volume": abs(measured["signed_volume"]) if measured["watertight"] and measured["consistently_oriented"] else None,
        "signed_volume": measured["signed_volume"],
        "area": measured["area"],
        "free_edges": measured["free_edge_count"],
        "watertight": measured["watertight"],
        "orientable": measured["orientable"],
        "components": len(measured["connected_components"]),
        "face_groups": copy.deepcopy(body.get("face_groups", {})),
        "measurements": measured,
    }


class Session:
    _OWNER_SCOPE = "owner"
    _KINEMATICS_SCOPE = "kinematics"

    def __init__(self, document_backup_path: Path | None = None):
        self.lock = threading.RLock()
        self.dag = HistoryDAG()
        self.undo_stack: list[list[dict]] = []
        self.redo_stack: list[list[dict]] = []
        self._modeling_command_depth = 0
        self.dag.reset()
        self.assembly_authority = _kinematics.ScopedAssemblyAuthority(
            _kinematics.Assembly("Session")
        )
        self.assembly = None
        self.kinematics = None
        self.kinematic_components: dict[str, dict] = {}
        self.document_name = "Untitled"
        self.material = dict(DEFAULT_MATERIAL)
        self.link_source_id = None
        self.document_backup_path = Path(document_backup_path or _document_backup_path())
        self._document_integrity_state = {
            "state": "new",
            "source_version": None,
            "checksum": None,
        }
        self._validated_document_digest: str | None = None
        self._persist_active_body_selection = False
        self.components: dict[str, dict] = {}
        self.component_bodies: dict[str, object] = {}
        self._legacy_component_histories: dict[str, dict] = {}
        self._compatibility_component_state: dict[str, dict] = {}
        self.active_component: str | None = "Part1"
        self._legacy_assembly_state: dict | None = None
        self.compatibility_extension: dict | None = None
        self._surface_measurement = None
        self._measurement_cache: dict[int, dict] = {}
        self.selection_filters = _selection.FilterState()
        self.filtered_selection = None
        self._geometry_verification = {"status": "verified", "revision": 0, "notice_key": None}
        self._verification_event = threading.Event()
        self._verification_event.set()

    @_session_locked
    def geometry_verification_status(self) -> dict:
        return dict(self._geometry_verification)

    def wait_for_geometry_verification(self, timeout=120) -> dict:
        if not self._verification_event.wait(timeout):
            raise TimeoutError("geometry verification did not finish")
        return self.geometry_verification_status()

    def _start_geometry_verification(self, previous, authority_state):
        revision = self._geometry_verification["revision"]
        started = time.monotonic()
        try:
            future = _geometry_verification.submit(_history_definitions(self.dag), _hist._replay_cache._state_for(self.dag), self.dag.active_body_id if self._persist_active_body_selection else None)
        except Exception as exc:
            self._finish_geometry_verification(
                revision, previous, authority_state, started, {"ok": False, "error": str(exc)}
            )
            return

        def complete():
            try:
                result = future.result()
            except Exception as exc:
                result = {"ok": False, "error": str(exc)}
            self._finish_geometry_verification(revision, previous, authority_state, started, result)

        threading.Thread(target=complete, daemon=True).start()

    def _finish_geometry_verification(self, revision, previous, authority_state, started, result):
        with self.lock:
            if self._geometry_verification.get("revision") != revision:
                return
            try:
                if not result.get("ok"):
                    raise ValueError(result.get("error") or "history replay failed")
                replay = HistoryDAG()
                replay.load_definitions(_history_definitions(self.dag), active_body_id=result["state"]["active_body_id"], validate_only=True)
                if not _hist._replay_cache._restore_state(replay, result["state"]):
                    raise ValueError("verified replay result could not be restored")
                matched = bool(result["matches"])
                self.dag = replay
                self.dag._restored_from_embed = False
                self._surface_measurement = None
                self._measurement_cache = {id(self.dag.bodies[bid]): value for bid, value in result["measurements"].items()}
                cache_dag = HistoryDAG()
                cache_dag.load_definitions(_history_definitions(self.dag), validate_only=True)
                _hist._replay_cache.store(self.dag, _hist._replay_cache.key_for(cache_dag))
                self._geometry_verification = {
                    "status": "verified", "revision": revision,
                    "notice_key": None if matched else "geometry_replaced",
                    "replaced": True, "mismatch": not matched, "source": "history_replay",
                    "elapsed_seconds": time.monotonic() - started,
                }
                _hist._replay_cache.store_measurements(self.dag, result["measurements"])
            except Exception as exc:
                previous["assembly_authority"].restore_state(authority_state)
                for name, value in previous.items():
                    setattr(self, name, value)
                self._geometry_verification = {
                    "status": "rejected", "revision": revision, "notice_key": "geometry_rejected",
                    "error": str(exc), "elapsed_seconds": time.monotonic() - started,
                }
            finally:
                self._verification_event.set()

    @property
    def log(self) -> list[dict]:
        return self.dag.timeline()

    @property
    def mesh(self):
        return self.dag.mesh

    @_session_locked
    def selection_filter_payload(self) -> dict:
        return {"ok": True, **self.selection_filters.payload(),
                "selection": copy.deepcopy(self.filtered_selection)}

    @_session_locked
    def set_selection_filters(self, data: dict) -> dict:
        self.selection_filters = self.selection_filters.updated(data)
        if self.filtered_selection and self.filtered_selection["kind"] not in self.selection_filters.enabled_kinds:
            self.filtered_selection = None
        return self.selection_filter_payload()

    @_session_locked
    def pick_selection(self, data: dict) -> dict:
        if not isinstance(data, dict):
            raise _selection.SelectionRejected("invalid_pick")
        if set(data) == {"ray"}:
            ray = data["ray"]
            if not isinstance(ray, dict) or set(ray) != {"origin", "direction"}:
                raise _selection.SelectionRejected("invalid_ray")
            hits = _selection.pick_ray(self, ray["origin"], ray["direction"])
            selected = hits[-1] if self.selection_filters.select_through else hits[0]
        elif set(data) == {"kind", "id"}:
            selected = _selection.resolve(self, data["kind"], data["id"])
            hits = [selected]
        else:
            raise _selection.SelectionRejected("invalid_pick")
        self.filtered_selection = copy.deepcopy(selected)
        return {"ok": True, "selection": selected, "hits": hits}

    def _mark_document_modified(self) -> None:
        self._document_integrity_state = {
            "state": "modified",
            "source_version": self._document_integrity_state.get("source_version"),
            "checksum": None,
        }
        try:
            document, _ = self._document_bytes()
            self._validated_document_digest = document["integrity"]["digest"]
        except Exception:
            self._validated_document_digest = None

    def _document_status_payload(self) -> dict:
        state = self._document_integrity_state
        return {
            "schema_version": DOCUMENT_VERSION,
            "source_version": state.get("source_version"),
            "state": self._geometry_verification["status"] if self._geometry_verification["status"] in {"unverified", "rejected"} else state.get("state", "new"),
            "geometry_verification": dict(self._geometry_verification),
            "checksum": state.get("checksum"),
            "name": self.document_name,
            "feature_count": 0 if self.dag.modeling_mode == "direct" else len(self.dag.order),
        }

    def _set_document_integrity_state(
        self, state: str, source_version: int | None, checksum: str | None
    ) -> None:
        self._document_integrity_state = {
            "state": state,
            "source_version": source_version,
            "checksum": checksum,
        }

    def _run_modeling_command(self, operation, *, record_history: bool = True, require_saveable: bool = False, discard_undo: bool = False):
        if self._modeling_command_depth:
            return operation()
        snapshot = {
            "dag": self.dag._snapshot(),
            "definitions": _history_definitions(self.dag),
            "undo": copy.deepcopy(self.undo_stack),
            "redo": copy.deepcopy(self.redo_stack),
            "surface_measurement": self._surface_measurement,
            "measurement_cache": dict(self._measurement_cache),
            "assembly": self.assembly,
            "assembly_authority_state": self.assembly_authority.capture_state(),
            "document_integrity_state": copy.deepcopy(self._document_integrity_state),
            "validated_document_digest": self._validated_document_digest,
            "persist_active_body_selection": self._persist_active_body_selection,
            "components": copy.deepcopy(self.components),
            "component_bodies": dict(self.component_bodies),
            "legacy_component_histories": copy.deepcopy(self._legacy_component_histories),
            "compatibility_component_state": copy.deepcopy(self._compatibility_component_state),
            "active_component": self.active_component,
            "legacy_assembly_state": copy.deepcopy(self._legacy_assembly_state),
            "compatibility_extension": copy.deepcopy(self.compatibility_extension),
        }
        self._modeling_command_depth = 1

        def restore_failure(error: str) -> None:
            failed_at = copy.deepcopy(self.dag.failed_at)
            last_error = self.dag.last_error
            prior_failed_at = snapshot["dag"].get("failed_at")
            prior_error = snapshot["dag"].get("last_error")
            self._restore_modeling_command(snapshot)
            if (
                failed_at
                and failed_at.get("id") in snapshot["dag"]["nodes"]
                and (failed_at != prior_failed_at or last_error != prior_error)
            ):
                self.dag.failed_at = failed_at
                self.dag.last_error = last_error or error

        try:
            result = operation()
            if isinstance(result, dict) and result.get("ok") is False:
                error = str(result.get("error") or "Modeling operation failed")
                sketch_diagnostics = copy.deepcopy(result.get("sketch_diagnostics"))
                restore_failure(error)
                failed = self.payload()
                failed["ok"] = False
                failed["error"] = error
                if sketch_diagnostics is not None:
                    failed["sketch_diagnostics"] = sketch_diagnostics
                return failed
            definitions = _history_definitions(self.dag)
            if record_history and definitions != snapshot["definitions"]:
                self._sync_native_components()
                if discard_undo:
                    self.undo_stack.clear()
                else:
                    self.undo_stack.append(copy.deepcopy(snapshot["definitions"]))
                self.redo_stack.clear()
                self._trim_undo_redo_stacks()
                if require_saveable:
                    if not self.undo_stack or self.undo_stack[-1] != snapshot["definitions"]:
                        raise DocumentError(
                            "mesh_undo_unavailable",
                            "mesh import exceeds the existing 8 MiB undo-history budget",
                        )
                    self._document_bytes()
                self._mark_document_modified()
                self._surface_measurement = None
                self._measurement_cache = {
                    key: measurement for key, measurement in self._measurement_cache.items()
                    if measurement is not snapshot["measurement_cache"].get(key)
                }
                payload = self.payload()
                if isinstance(result, dict) and "imported_mesh_id" in result:
                    payload["imported_mesh_id"] = result["imported_mesh_id"]
                if isinstance(result, dict) and "mesh_operation_result" in result:
                    payload["mesh_operation_result"] = result["mesh_operation_result"]
                return payload
            return result
        except Exception as exc:
            sketch_diagnostics = copy.deepcopy(getattr(exc, "sketch_diagnostics", None))
            restore_failure(str(exc))
            if sketch_diagnostics is not None:
                failed = self.payload()
                failed["ok"] = False
                failed["error"] = str(exc)
                failed["sketch_diagnostics"] = sketch_diagnostics
                return failed
            raise
        finally:
            self._modeling_command_depth = 0

    def _restore_modeling_command(self, snapshot: dict) -> None:
        self.dag._restore(snapshot["dag"])
        self.assembly_authority.restore_state(snapshot["assembly_authority_state"])
        self.undo_stack = snapshot["undo"]
        self.redo_stack = snapshot["redo"]
        self._surface_measurement = snapshot["surface_measurement"]
        self._measurement_cache = snapshot["measurement_cache"]
        self.assembly = snapshot["assembly"]
        self._document_integrity_state = snapshot["document_integrity_state"]
        self._validated_document_digest = snapshot["validated_document_digest"]
        self._persist_active_body_selection = snapshot["persist_active_body_selection"]
        self.components = snapshot["components"]
        self.component_bodies = snapshot["component_bodies"]
        self._legacy_component_histories = snapshot["legacy_component_histories"]
        self._compatibility_component_state = snapshot["compatibility_component_state"]
        self.active_component = snapshot["active_component"]
        self._legacy_assembly_state = snapshot["legacy_assembly_state"]
        self.compatibility_extension = snapshot["compatibility_extension"]

    def _trim_undo_redo_stacks(self) -> None:
        del self.undo_stack[:-MAX_UNDO_REDO_DEPTH]
        del self.redo_stack[:-MAX_UNDO_REDO_DEPTH]

        def serialized_size(snapshot: list[dict]) -> int:
            return len(json.dumps(snapshot, allow_nan=False, separators=(",", ":")).encode("utf-8"))

        undo_sizes = [serialized_size(snapshot) for snapshot in self.undo_stack]
        redo_sizes = [serialized_size(snapshot) for snapshot in self.redo_stack]
        empty_block = {"version": 1, "undo": [], "redo": []}
        total_size = len(
            json.dumps(empty_block, allow_nan=False, separators=(",", ":")).encode("utf-8")
        )
        total_size += sum(undo_sizes) + max(0, len(undo_sizes) - 1)
        total_size += sum(redo_sizes) + max(0, len(redo_sizes) - 1)

        while total_size > MAX_UNDO_REDO_BYTES and (undo_sizes or redo_sizes):
            candidates = [
                (len(sizes), sizes[0], name, sizes)
                for name, sizes in (("undo", undo_sizes), ("redo", redo_sizes))
                if sizes
            ]
            farthest = [candidate for candidate in candidates if candidate[0] > 1]
            _, removed_size, name, sizes = max(farthest or candidates, key=lambda item: (item[0], item[1]))
            stack = self.undo_stack if name == "undo" else self.redo_stack
            stack.pop(0)
            sizes.pop(0)
            total_size -= removed_size + (1 if sizes else 0)

    @_session_locked
    def apply(self, op: str, extra: dict | None = None) -> dict:
        base = self.dag.body.volume() if op == "texture_extrude" and self.dag.body else None
        result = self._run_modeling_command(lambda: self._apply(op, extra))
        if op == "texture_extrude" and base is not None and result.get("ok"):
            total = self.dag.body.volume()
            result["texture_extrude"] = {
                "base_volume_mm3": base, "added_volume_mm3": total - base, "total_volume_mm3": total,
            }
        return result

    def insert_svg(self, raw: bytes, *, scale_mm_per_unit=None, plane="world-xy", name=None) -> dict:
        return self.apply("insert_svg", {
            "source_base64": _hist._insert.encode_source(raw, _hist._insert.VECTOR_LIMIT),
            "scale_mm_per_unit": scale_mm_per_unit, "plane_ref": plane,
            **({"name": name} if name is not None else {}),
        })

    def insert_dxf(self, raw: bytes, *, scale_mm_per_unit=None, plane="world-xy", name=None) -> dict:
        return self.apply("insert_dxf", {
            "source_base64": _hist._insert.encode_source(raw, _hist._insert.VECTOR_LIMIT),
            "scale_mm_per_unit": scale_mm_per_unit, "plane_ref": plane,
            **({"name": name} if name is not None else {}),
        })

    def insert_canvas(self, raw: bytes, *, name="Canvas", scale_mm_per_px=1.0,
                      origin=None, attachment=None) -> dict:
        return self.apply("insert_canvas", {
            "image_base64": _hist._insert.encode_source(raw, _hist._insert.IMAGE_LIMIT),
            "name": name, "scale_mm_per_px": scale_mm_per_px, "origin": origin,
            "attachment": attachment if attachment is not None else {"kind": "plane", "name": "world-xy"},
        })

    def calibrate_canvas(self, canvas_id, point_a, point_b, distance_mm) -> dict:
        return self.apply("calibrate_canvas", {
            "canvas_id": canvas_id, "point_a": point_a, "point_b": point_b,
            "distance_mm": distance_mm,
        })

    @_session_locked
    def change_modeling_mode(self, action: str, body_id: str | None = None) -> dict:
        if self.assembly is not None:
            raise HistoryReplayError("modeling modes are unavailable while an assembly is displayed")
        if action not in ("direct", "parametric", "create_base_feature"):
            raise HistoryReplayError("unknown modeling mode action")
        if action != "create_base_feature":
            if body_id is not None:
                raise HistoryReplayError("body_id is only accepted when creating a Base Feature")
            if action == self.dag.modeling_mode:
                return self.payload()
        elif (
            self.dag.modeling_mode != "direct"
            or type(body_id) is not str
            or body_id != self.dag.active_body_id
            or body_id not in self.dag.bodies
        ):
            raise HistoryReplayError("creating a Base Feature requires a selected direct-model body")
        return self._run_modeling_command(
            lambda: self._change_modeling_mode(action), discard_undo=action == "direct"
        )

    def _change_modeling_mode(self, action: str) -> dict:
        self.dag.rebuild()
        if not self.dag.bodies:
            raise HistoryReplayError("modeling mode changes require at least one solid body")
        self.dag.freeze_geometry("direct_model" if action == "direct" else "base_feature")
        self._surface_measurement = None
        self._measurement_cache = {}
        return self.payload()

    def _apply(self, op: str, extra: dict | None = None) -> dict:
        if op in _hist.MESH_PROCESSING_OPS:
            raise HistoryReplayError("use mesh_operation for mesh-processing commands")
        if op in _hist._sheet.OPS:
            if self.assembly is not None:
                raise HistoryReplayError("sheet-metal operations are unavailable while an assembly is displayed")
            if extra is not None and type(extra) is not dict:
                raise HistoryReplayError("sheet-metal args must be an object")
        extra = dict(extra or {})
        if self.dag.checkpoint is not None and "body_id" in extra and extra["body_id"] != self.dag.active_body_id:
            raise HistoryReplayError("operation must reference the active body")
        native_assembly = any(node.params.get("output_mode") == "new_component" for node in self.dag.nodes.values())
        if op == "combine" and self.assembly is not None and not native_assembly:
            raise HistoryReplayError("combine is unavailable while an assembly is displayed")
        if op in ("mirror", "pattern_rect", "pattern_circ", "pattern_path", "pattern_feature", "pattern_construction") and self.assembly is not None:
            raise HistoryReplayError(f"{op} is unavailable while an assembly is displayed")
        if op == "texture_extrude" and self.assembly is not None:
            raise HistoryReplayError("texture extrude is unavailable while an assembly is displayed")
        query = extra.get("query")
        coordinate_hole = op == "hole" and ("origin" in extra or "sketch_id" in extra) and query is None
        if coordinate_hole and self.assembly is not None:
            raise HistoryReplayError("hole is unavailable while an assembly is displayed")
        if op in ("hole", "thread") and not coordinate_hole:
            if self.assembly is not None:
                raise HistoryReplayError(f"{op} is unavailable while an assembly is displayed")
            selection = self.dag.selection
            body_id = self.dag.active_body_id
            if (
                not selection
                or selection.get("kind") != "face"
                or selection.get("body_id") != body_id
                or selection.get("point") is None
                or body_id not in self.dag.bodies
            ):
                raise HistoryReplayError(f"{op} requires an actual face hit on the active body")
            if op == "hole":
                try:
                    query = self.dag.safe.planar_face_query(
                        self.dag.bodies[body_id], selection["id"], selection["point"]
                    )
                except self.dag.safe.KernelAssertError as exc:
                    raise HistoryReplayError(str(exc)) from exc
            else:
                try:
                    query = self.dag.safe.cylindrical_face_query(
                        self.dag.bodies[body_id], selection["id"], selection["point"]
                    )
                except self.dag.safe.KernelAssertError as exc:
                    raise HistoryReplayError(str(exc)) from exc
                repeat = extra.pop("repeat", False)
                if type(repeat) is not bool:
                    raise HistoryReplayError("repeat_thread must be a boolean")
                if repeat:
                    previous = next(
                        (
                            self.dag.nodes[node_id]
                            for node_id in reversed(self.dag.order)
                            if self.dag.nodes[node_id].op == "thread"
                        ),
                        None,
                    )
                    if previous is None:
                        raise HistoryReplayError("repeat thread requires a previous successful thread")
                    if (
                        previous.params.get("body_id") == body_id
                        and self.dag.safe.same_cylinder_source(previous.query or {}, query)
                    ):
                        raise HistoryReplayError("repeat thread requires a different source cylinder")
                    for key in (
                        "standard", "designation", "pitch", "fit_class", "mode", "hand",
                        "full_length", "length", "offset",
                    ):
                        if key not in extra and key in previous.params:
                            extra[key] = copy.deepcopy(previous.params[key])
            extra.pop("query", None)
        elif op == "press_pull":
            if self.assembly is not None and not native_assembly:
                raise HistoryReplayError("press_pull is unavailable while an assembly is displayed")
            distance = extra.get("distance")
            if isinstance(distance, bool) or not isinstance(distance, (int, float)):
                raise HistoryReplayError("press_pull requires an explicit finite distance in mm")
            try:
                distance = float(distance)
            except (OverflowError, ValueError):
                raise HistoryReplayError("press_pull requires an explicit finite distance in mm") from None
            if not math.isfinite(distance):
                raise HistoryReplayError("press_pull requires an explicit finite distance in mm")
            if abs(distance) < 1e-6:
                raise HistoryReplayError("press_pull distance must have magnitude at least 1e-6 mm")
            extra["distance"] = distance
            selection = self.dag.selection
            if "face_id" in extra:
                ident = extra["face_id"]
                if type(ident) is not int or not 0 <= ident < len(self.dag.mesh.get("face_frames", [])):
                    raise HistoryReplayError("stale face reference")
                selection = {"kind": "face", "id": ident}
            query = _press_pull_face_query(self.dag.mesh, selection, query)
            if self.dag.checkpoint is not None:
                resolved = _hist.resolve_query(self.dag.mesh, query)
                near, normal = query["near"], query["normal"]
                if (
                    math.dist(near, resolved["point"]) > 1e-6
                    or sum(a * b for a, b in zip(normal, resolved["normal"]))
                    / math.hypot(*normal) < 1 - 1e-6
                ):
                    raise HistoryReplayError("press_pull requires a current face query")
        elif query is None and op in (
            "fillet", "chamfer", "planar_cut", "plane_offset", "plane_tangent",
            "plane_perpendicular", "axis_edge",
        ):
            needs_face_query = op not in ("plane_offset", "plane_perpendicular")
            if op in ("plane_offset", "plane_perpendicular"):
                mode = extra.get("reference_mode")
                needs_face_query = mode == "face" or (mode is None and not extra.get("plane_ref"))
            if needs_face_query:
                query = query_from_selection(self.dag.selection, self.dag.mesh)
                if op == "plane_offset" and query is not None and not extra.get("reference_mode"):
                    extra["reference_mode"] = "face"
        if op == "axis_edge" and "index" not in extra and query is not None and query.get("kind") != "edge":
            raise HistoryReplayError("axis through edge requires an edge selection")
        if op in ("contour", "sketch"):
            frame = extra.get("plane")
            if frame is None:
                frame = extra["plane"] = dict(self.dag.plane)
            if not isinstance(frame, dict):
                raise HistoryReplayError("sketch plane must be an object")
            reference = frame.get("ref") or frame.get("name")
            registered = self.dag.works.planes.get(reference)
            if registered and all(isinstance(frame.get(key), (list, tuple))
                                  and tuple(frame[key]) == tuple(registered[key])
                                  for key in ("origin", "normal", "xdir")):
                extra.setdefault("plane_ref", reference)
        axis_name = (self.dag.axis or {}).get("ref") or (self.dag.axis or {}).get("name")
        if (
            op in ("sketch_extrude", "sketch_revolve", "extrude", "contour")
            and axis_name
            and axis_name not in ("world-z", "z")
        ):
            extra.setdefault("axis_ref", axis_name)
        self.dag.add(op, extra, query, refine_sketch=op in _hist.PLANAR_SKETCH_OPS)
        self._surface_measurement = None
        self._measurement_cache = {}
        return self.payload()

    @_session_locked
    def edit(self, node_id: str, params: dict, rebind_face: bool = False) -> dict:
        if type(rebind_face) is not bool:
            raise ValueError("rebind_face must be a boolean")
        node = self.dag.nodes.get(node_id)
        return self._run_modeling_command(
            lambda: self._edit(node_id, params, rebind_face),
            require_saveable=node is not None and node.op in _hist.MESH_OPS,
        )

    def _edit(self, node_id: str, params: dict, rebind_face: bool = False, *, project_picks=None) -> dict:
        node = self.dag.nodes.get(node_id)
        query = None
        if rebind_face:
            node = self.dag.nodes.get(node_id)
            if node is None:
                raise HistoryReplayError(f"unknown history node {node_id!r}")
            if node.op not in ("plane_offset", "plane_perpendicular", "plane_tangent"):
                raise HistoryReplayError("only construction-plane face references can be rebound")
            merged = {**node.params, **(params or {})}
            if node.op != "plane_tangent" and merged.get("reference_mode") != "face":
                raise HistoryReplayError("set the reference mode to face before rebinding")
            captured_body_id = node.params.get("body_id")
            if not captured_body_id or self.dag.active_body_id != captured_body_id:
                raise HistoryReplayError("rebind the face on the construction plane's captured body")
            query = query_from_selection(self.dag.selection, self.dag.mesh)
            if not query or query.get("kind") != "face":
                raise HistoryReplayError("select a face on the captured body before rebinding")
        self.dag.edit(
            node_id, params, query=query,
            refine_sketch=node is not None and node.op in _hist.PLANAR_SKETCH_OPS,
            project_picks=project_picks,
        )
        self._surface_measurement = None
        self._measurement_cache = {}
        return self.payload()

    @_session_locked
    def select(self, kind: str | None, ident: int | str | None, body_id: object = None, point=None, topology_revision=None) -> dict:
        if self.dag.checkpoint is not None and topology_revision is None and isinstance(point, str):
            topology_revision, point = point, None
        if kind == "mesh_body" and ident is not None:
            if body_id is not None:
                raise ValueError("mesh body selection does not accept a solid body_id")
            try:
                self.dag.select_mesh_body(ident)
            except HistoryReplayError as exc:
                raise ValueError(str(exc)) from exc
            return self.payload()
        if kind in ("face", "edge", "vertex") and ident is not None:
            if self.dag.checkpoint is not None and (
                topology_revision != self.dag.topology_revision or body_id is None
            ):
                raise ValueError("pick a current face or edge on the active body")
            if self.assembly is not None:
                raise ValueError("face, edge and vertex selections are unavailable while an assembly is displayed")
            if body_id is not None and (type(body_id) is not str or body_id != self.dag.active_body_id):
                raise ValueError("face, edge and vertex selections must reference the active body")
            if body_id is None and len(self.dag.bodies) > 1:
                raise ValueError("body_id is required for face or edge selection with multiple bodies")
            if type(ident) is not int:
                raise ValueError("face and edge selection ids must be integers")
            selected_id = ident
            body_id = self.dag.active_body_id
            body_mesh = self.dag.body_meshes.get(body_id, {})
            if kind == "face":
                surfaces = body_mesh.get("face_surfaces") or []
                if selected_id < 0 or selected_id >= len(surfaces):
                    raise ValueError("face selection is stale or unavailable")
                selected_point = None
                selection = {"kind": kind, "id": selected_id}
                if point is not None:
                    try:
                        if surfaces[selected_id].get("kind") in ("plane", "cylinder"):
                            hit = self.dag.safe.face_hit(self.dag.bodies[body_id], selected_id, point)
                        else:
                            evaluated = self.dag.safe.evaluate_face_point(
                                self.dag.bodies[body_id], selected_id, point, project_hit=True
                            )
                            hit = {"point": list(evaluated["point"]), "surface": surfaces[selected_id]}
                        selected_point = hit["point"]
                        selection["body_id"] = body_id
                        selection["surface"] = hit["surface"]
                        if hit["surface"].get("kind") == "cylinder":
                            cylindrical_query = self.dag.safe.cylindrical_face_query(
                                self.dag.bodies[body_id], selected_id, selected_point
                            )
                            selection["internal"] = cylindrical_query["internal"]
                    except self.dag.safe.KernelAssertError as exc:
                        raise ValueError(str(exc)) from exc
                if selected_point is not None:
                    selection["point"] = selected_point
                self.dag.selection = selection
            else:
                frames = body_mesh.get("vertices" if kind == "vertex" else "edge_frames") or []
                if selected_id < 0 or selected_id >= len(frames):
                    raise ValueError(f"{kind} selection is stale or unavailable")
                self.dag.selection = {"kind": kind, "id": selected_id}
        else:
            self.dag.selection = None
        return self.payload()

    @_session_locked
    def import_mesh(self, data: bytes, filename: str, units: str, scale: object = 1.0) -> dict:
        params = _hist._mesh_import.parse_mesh(data, filename, units, scale)

        def insert_mesh():
            node = self.dag.add("mesh_insert", params)
            self.dag.selection = {"kind": "mesh_body", "id": node.id}
            return {"imported_mesh_id": node.id}

        return self._run_modeling_command(insert_mesh, require_saveable=True)

    @_session_locked
    def mesh_operation(self, command: str, params: dict) -> dict:
        if type(command) is not str:
            raise HistoryReplayError("mesh command must be a string")
        op = command if command.startswith("mesh_") else f"mesh_{command}"
        params = _hist.validate_mesh_operation_params(op, params)

        def process_mesh():
            node = self.dag.add(op, params)
            outcome = copy.deepcopy(self.dag.mesh_operation_results[node.id])
            selected_id = (outcome["mesh_body_ids"] or [params["target_mesh_id"]])[0]
            self.dag.select_mesh_body(selected_id)
            if op == "mesh_convert":
                self._persist_active_body_selection = True
            return {"mesh_operation_result": {"node_id": node.id, **outcome}}

        previous_error = self.dag.last_error
        try:
            return self._run_modeling_command(process_mesh, require_saveable=True)
        except Exception:
            self.dag.last_error = previous_error
            raise

    @_session_locked
    def select_body(self, body_id: object) -> dict:
        if type(body_id) is not str:
            raise ValueError("body_id must be a string")
        previous_body_id = self.dag.active_body_id
        try:
            self.dag.select_body(body_id)
        except HistoryReplayError as exc:
            raise ValueError(str(exc)) from exc
        self._surface_measurement = None
        if self.dag.active_body_id != previous_body_id:
            self._persist_active_body_selection = True
            self._mark_document_modified()
        return self.payload()

    @_session_locked
    def replay(self) -> dict:
        return self._run_modeling_command(self._compute_all, record_history=False)

    def _compute_all(self, rows=None, model_edits=None) -> dict:
        candidate_assembly = (
            self._build_assembly(self.assembly.definition(), self.components, self.component_bodies)
            if self.assembly else None
        )
        if rows is None and model_edits is None:
            self.dag.rebuild()
        else:
            self.dag.update_parameters(rows, model_edits)
        self.assembly = candidate_assembly
        self._sync_native_components()
        self._surface_measurement = None
        self._measurement_cache = {}
        return self.payload()

    @_session_locked
    def parameters_action(self, action: str, data: dict) -> dict:
        if action in ("list", "set", "rename", "delete"):
            def owner_rows(*, definitions=False):
                fields = ("name", "type", "unit", "expression") if definitions else None
                return [
                    ({"name": name, **{key: copy.deepcopy(row[key]) for key in fields if key != "name"}}
                     if fields else {"name": name, **copy.deepcopy(row)})
                    for name, row in self.dag.document_parameters().items()
                ]

            def owner_payload():
                rows = []
                evaluated = {}
                error = None
                try:
                    definitions = self.dag.document_parameters()
                except Exception as exc:
                    definitions = {}
                    error = str(exc)
                for name, definition in sorted(definitions.items()):
                    expression = definition.get("expression")
                    value = None
                    expr = None
                    evaluated_value = None
                    if definition.get("type") == "number":
                        if isinstance(expression, str):
                            expr = expression
                        else:
                            value = float(expression)
                        if definition.get("value") is not None:
                            evaluated_value = float(definition["value"])
                            evaluated[name] = evaluated_value
                    else:
                        value = expression
                    rows.append({
                        "name": name,
                        "value": value,
                        "expr": expr,
                        "evaluated": evaluated_value,
                    })
                payload = self.payload()
                payload.update({
                    "parameters": rows,
                    "parameters_eval": evaluated,
                    "parameters_error": error,
                })
                return payload

            if action == "list":
                return owner_payload()
            elif action == "set":
                name = data.get("name")
                if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                    raise _hist.ParameterError("name", "parameter name must be an ASCII identifier")
                if ("value" in data) == ("expr" in data):
                    raise _hist.ParameterError("expression", "set requires exactly one of value or expr")
                expression = data.get("expr", data.get("value"))
                if isinstance(expression, bool) or not isinstance(expression, (str, int, float)):
                    raise _hist.ParameterError("expression", "parameter expression must be a number or string")
                rows = owner_rows(definitions=True)
                existing = next((row for row in rows if row["name"] == name), None)
                row = {"name": name, "type": "number", "unit": "", "expression": expression}
                if existing is None:
                    rows.append(row)
                else:
                    existing.update(row)
                self._run_modeling_command(lambda: self.dag.update_parameters(rows=rows))
                rows = owner_rows(definitions=True)
            elif action == "rename":
                old, new = data.get("old"), data.get("new")
                if not isinstance(old, str) or not isinstance(new, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", new):
                    raise _hist.ParameterError("name", "rename requires valid old and new names")
                rows = owner_rows(definitions=True)
                if not any(row["name"] == old for row in rows):
                    raise _hist.ParameterError("name", f"unknown parameter {old!r}")
                if any(row["name"] == new for row in rows):
                    raise _hist.ParameterError("duplicate", f"duplicate parameter {new!r}")
                rows = [{**row, "name": new if row["name"] == old else row["name"],
                         "expression": re.sub(rf"(?<![A-Za-z0-9_]){re.escape(old)}(?![A-Za-z0-9_])", new, row["expression"])
                         if isinstance(row.get("expression"), str) else row.get("expression")}
                        for row in rows]
                def rename_dependencies():
                    for node in self.dag.nodes.values():
                        def rename(value, key=""):
                            if isinstance(value, dict):
                                return {k: rename(v, k) for k, v in value.items()}
                            if isinstance(value, list):
                                return [rename(v, key) for v in value]
                            if isinstance(value, str) and (key in ("expr", "expression") or key in _hist.EDITABLE.get(node.op, ())):
                                return re.sub(rf"(?<![A-Za-z0-9_]){re.escape(old)}(?![A-Za-z0-9_])", new, value)
                            return value
                        node.params = rename(node.params)
                    self.dag.update_parameters(rows=rows)
                self._run_modeling_command(rename_dependencies)
                rows = owner_rows(definitions=True)
            else:
                name = data.get("name")
                rows = owner_rows(definitions=True)
                if not any(row["name"] == name for row in rows):
                    raise _hist.ParameterError("name", f"unknown parameter {name!r}")
                rows = [row for row in rows if row["name"] != name]
                self._run_modeling_command(lambda: self.dag.update_parameters(rows=rows))
                rows = owner_rows(definitions=True)
            return owner_payload()
        if action in ("configure_aspects", "put_configuration_asset", "put_theme_variant"):
            def configure_aspects():
                self.dag.configure_aspect_entry(action, data)
                self._surface_measurement = None
                self._measurement_cache = {}
                return self.payload()
            return self._run_modeling_command(configure_aspects)
        if action == "configure_column":
            def configure():
                self.dag.configure_column(data.get("kind"), data.get("target"), data.get("unit"), data.get("values"))
                return self.payload()
            return self._run_modeling_command(configure)
        if action == "add_configuration":
            def add():
                self.dag.add_configuration(data.get("id"), data.get("rows"))
                return self.payload()
            return self._run_modeling_command(add)
        if action == "activate_configuration" and "id" in data:
            def activate():
                self.dag.activate_configuration(data["id"])
                return self.payload()
            return self._run_modeling_command(activate)
        if action in ("replace", "compute_all"):
            rows = data.get("rows")
            model_edits = data.get("model_edits") if action == "compute_all" else None
            if (action == "replace" or "rows" in data) and not isinstance(rows, list):
                raise _hist.ParameterError("rows", "parameter rows must be a list")
            if action == "compute_all" and "model_edits" in data and not isinstance(model_edits, list):
                raise _hist.ParameterError("model_edits", "model parameter edits must be a list")
            if rows is None and not model_edits:
                return self.replay()
            return self._run_modeling_command(lambda: self._compute_all(rows, model_edits))
        if action == "model":
            def edit():
                edit_fields = ("node_id", "field", "unit", "expression")
                self.dag.update_parameters(model_edits=[{key: data.get(key) for key in edit_fields}])
                return self.payload()
            return self._run_modeling_command(edit)
        if action == "import":
            return self._run_modeling_command(lambda: self._import_parameters(data.get("csv")))
        raise ValueError(f"unknown parameter action {action!r}")

    @_session_locked
    def export_parameters(self) -> bytes:
        output = io.StringIO(newline="")
        writer = csv.DictWriter(output, PARAMETER_CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(self.dag.document_parameters().values())
        return output.getvalue().encode("utf-8")

    def _import_parameters(self, value) -> dict:
        if not isinstance(value, str) or len(value.encode("utf-8")) > MAX_PARAMETER_CSV_BYTES:
            raise _hist.ParameterError("csv", "parameter CSV must be UTF-8 and not exceed 512 KiB")
        try:
            reader = csv.DictReader(io.StringIO(value.removeprefix("\ufeff"), newline=""), strict=True)
            if reader.fieldnames != list(PARAMETER_CSV_FIELDS):
                raise _hist.ParameterError("csv", "parameter CSV header must be name,type,unit,expression")
            rows = list(reader)
        except csv.Error as exc:
            raise _hist.ParameterError("csv", str(exc)) from exc
        if len(rows) > 128:
            raise _hist.ParameterError("rows", "parameter CSV must contain at most 128 rows")
        current = {name: {field: row[field] for field in PARAMETER_CSV_FIELDS}
                   for name, row in self.dag.document_parameters().items()}
        seen = set()
        for row in rows:
            if None in row or None in row.values():
                raise _hist.ParameterError("csv", "invalid parameter CSV row")
            name = row["name"]
            if name in seen:
                raise _hist.ParameterError("duplicate", f"duplicate parameter {name!r}", name=name)
            seen.add(name)
            prior = current.get(name)
            if prior and (prior["type"], prior["unit"]) != (row["type"], row["unit"]):
                raise _hist.ParameterError("csv_conflict", f"incompatible type or unit for parameter {name!r}", name=name)
            current[name] = row
        return self._compute_all(list(current.values()))

    @_session_locked
    def reset(self) -> dict:
        self.dag.reset()
        self.filtered_selection = None
        self.undo_stack = []
        self.redo_stack = []
        self._persist_active_body_selection = False
        self.assembly = None
        self.kinematics = None
        self.assembly_authority.replace_from(
            _kinematics.ScopedAssemblyAuthority(_kinematics.Assembly("Session"))
        )
        self.kinematic_components = {}
        self.components = {}
        self.component_bodies = {}
        self._legacy_component_histories = {}
        self._compatibility_component_state = {}
        self.active_component = "Part1"
        self._legacy_assembly_state = None
        self.compatibility_extension = None
        self.material = dict(DEFAULT_MATERIAL)
        self.link_source_id = None
        self._surface_measurement = None
        self._measurement_cache = {}
        self._mark_document_modified()
        return self.payload()

    def _travel_history(self, source: list[list[dict]], destination: list[list[dict]]) -> dict:
        if not source:
            return self.payload()
        current = _history_definitions(self.dag)
        candidate = _fresh_dag(copy.deepcopy(source[-1]))
        if self.dag.active_body_id in candidate.bodies:
            candidate.select_body(self.dag.active_body_id)
        candidate.selection = None
        source.pop()
        destination.append(current)
        self._trim_undo_redo_stacks()
        self.dag = candidate
        self._sync_native_components()
        self._surface_measurement = None
        self._measurement_cache = {}
        self._mark_document_modified()
        return self.payload()

    @_session_locked
    def undo(self) -> dict:
        return self._travel_history(self.undo_stack, self.redo_stack)

    @_session_locked
    def redo(self) -> dict:
        return self._travel_history(self.redo_stack, self.undo_stack)

    @_session_locked
    @_authority_transaction
    def assembly_action(self, action: str, data: dict | None = None) -> dict:
        data = dict(data or {})
        if action.startswith("kin_"):
            return self._kinematics_action(action[4:], data)
        if action == "commit_component":
            return self.commit_component(data.get("name"))
        if action == "new_component":
            return self.new_component(data.get("name"))
        if action == "assemble_components":
            return self.assemble_components(data)
        if action in _joints.ALL_DEMOS:
            self.assembly = self._bind_owner_assembly(_joints.demo(action))
            self._set_demo_components(action)
            self._mark_document_modified()
            return self.payload()
        if action == "capture_component":
            return self.capture_component(data)
        if action == "insert_catalog_component":
            return self._insert_catalog_component(data)
        if action in ("publish_link_source", "external_component", "insert_component", "insert_derive",
                      "refresh_link", "break_link"):
            return self.external_component_action(action, data)
        if action == "clear":
            self.clear_assembly()
            return self.payload()
        if action == "set_component_material":
            pid = _identifier(data.get("id"), "component id")
            if pid not in self.components:
                raise ValueError(f"unknown component {pid!r}")
            components = copy.deepcopy(self.components)
            components[pid]["material"] = _material(data.get("material") or {})
            self.components = components
            self._mark_document_modified()
            return self.payload()
        if action == "motion_study":
            name = str(data.get("name") or "arm_reach")
            candidate = self.assembly if self.assembly is not None and self.assembly.name == "arm" else _joints.demo_arm()
            steps = data.get("steps") or _joints.motion_study(name)
            candidate.drive_sequence(steps)
            self.assembly = self._bind_owner_assembly(candidate)
            self._mark_document_modified()
            payload = self.payload()
            payload["motion_study"] = name
            return payload
        if self.assembly is None:
            raise JointError("capture at least one part before creating or driving joints")
        if action == "check_static_interference":
            return self._check_static_interference(data)
        if action == "fastener_stack":
            return self._fastener_stack(data)
        if action == "check_interference":
            return self._check_interference(data)
        if action == "drive":
            jid = data.get("joint")
            if not isinstance(jid, str) or not jid:
                raise JointError("select a joint to drive")
            joint = self.assembly.joints.get(jid)
            if joint is None:
                raise JointError(f"unknown joint {jid!r}")
            if joint.kind == "prismatic":
                start, end = data.get("start", 0.0), data.get("end", 5.0)
            elif joint.kind == "spherical":
                if "axis" in data:
                    start = data.get("start", 0.0)
                    end = data.get("end", 90.0)
                elif "start" not in data and "end" not in data:
                    start, end = [0.0, 0.0, 0.0], [30.0, 45.0, 60.0]
                else:
                    start, end = data.get("start", 0.0), data.get("end", 90.0)
            else:
                start, end = data.get("start", 0.0), data.get("end", 90.0)
            drive_options = {"axis": data["axis"]} if "axis" in data else {}
            if "slide" in data:
                drive_options["slide"] = data["slide"]
            if "slide_y" in data:
                drive_options["slide_y"] = data["slide_y"]
            if joint.kind != "spherical" and (
                (data.get("axis") in {"slide", "slide_x"} and "slide" in data)
                or (data.get("axis") == "slide_y" and "slide_y" in data)
            ):
                drive_options.pop("axis", None)
            steps = data.get("steps", 8)
            self.assembly.drive(jid, start, end, steps, **drive_options)
            self._mark_document_modified()
            return self.payload()
        if action == "drive_sequence":
            steps = data.get("steps")
            if not steps:
                raise JointError("drive_sequence needs steps")
            normalized_steps = copy.deepcopy(steps)
            for step in normalized_steps:
                if type(step) is not dict:
                    continue
                joint = self.assembly.joints.get(step.get("joint"))
                if joint is not None and joint.kind != "spherical" and (
                    (step.get("axis") in {"slide", "slide_x"} and "slide" in step)
                    or (step.get("axis") == "slide_y" and "slide_y" in step)
                ):
                    step.pop("axis", None)
            self.assembly.drive_sequence(normalized_steps)
            self._mark_document_modified()
            return self.payload()
        if action == "set_limits":
            jid = str(data.get("joint") or "")
            self.assembly.set_limits(jid, lower=data.get("lower"), upper=data.get("upper"))
            self._mark_document_modified()
            return self.payload()
        if action == "motion_link":
            self.assembly.add_motion_link(
                str(data.get("driver") or ""),
                str(data.get("driven") or ""),
                ratio=float(data.get("ratio", 1.0)),
                offset=float(data.get("offset", 0.0)),
            )
            self._mark_document_modified()
            return self.payload()
        if action == "set_q":
            allowed = {"action", "joint", "value", "slide", "slide_y", "rx", "ry", "rz", "rpy"}
            unsupported = set(data) - allowed
            if unsupported:
                raise JointError(
                    f"unsupported set_q argument(s): {', '.join(sorted(unsupported))}"
                )
            coordinate_names = {"value", "slide", "slide_y", "rx", "ry", "rz", "rpy"}
            if any(data[name] is None for name in coordinate_names if name in data):
                raise JointError("set_q coordinates must not be null")
            jid = data.get("joint") or ""
            kwargs: dict = {}
            for name in coordinate_names - {"value"}:
                if name in data:
                    kwargs[name] = data[name]
            value = data["value"] if "value" in data else None
            self.assembly.set_q(jid, value, **kwargs)
            self._mark_document_modified()
            return self.payload()
        if action == "drive_ball":
            jid = data.get("joint")
            if not jid:
                raise JointError("select a joint to drive")
            self.assembly.drive(
                str(jid),
                data.get("start") or [0.0, 0.0, 0.0],
                data.get("end") or [30.0, 45.0, 60.0],
                data.get("steps", 4),
            )
            self._mark_document_modified()
            return self.payload()
        raise JointError(f"unknown assembly action {action!r}")

    def _kinematic_definition(self) -> dict:
        return {
            "sources": copy.deepcopy(list(self.kinematic_components.values())),
            "assembly": self.kinematics.definition(),
        }

    def _kinematics_payload(self) -> dict | None:
        if self.kinematics is None:
            return None
        state = self.kinematics.snapshot()
        state["dof"] = self.kinematics.dof_summary()
        state["sources"] = [
            {key: copy.deepcopy(source[key]) for key in ("id", "name", "material")}
            for source in self.kinematic_components.values()
        ]
        return state

    def _build_kinematics(self, raw, authority=None):
        if raw is None:
            return None, {}
        if type(raw) is not dict or set(raw) != {"sources", "assembly"}:
            raise ValueError("invalid kinematics definition")
        _validate_document_shapes({
            "material": DEFAULT_MATERIAL, "history": [],
            "components": raw["sources"], "assembly": None,
        })
        components, bodies = {}, {}
        for source in raw["sources"]:
            cid = _kinematics.identifier(source["id"])
            if cid in components:
                raise ValueError("duplicate kinematic component source")
            name = source["name"]
            if type(name) is not str or not name.strip() or name != name.strip() or len(name) > 100:
                raise ValueError("component name must contain 1–100 characters")
            material = _material(source["material"])
            part = _fresh_dag(source["history"], source.get("body_id"))
            _kinematics.legacy._safe.validate_native_solid(part.body)
            components[cid] = {"id": cid, "name": name, "material": material,
                               "history": _history_definitions(part)}
            if "body_id" in source:
                components[cid]["body_id"] = source["body_id"]
            bodies[cid] = part.body
        assembly = _kinematics.Assembly.from_definition(raw["assembly"], bodies)
        authority = authority or self.assembly_authority
        exists = self._KINEMATICS_SCOPE in authority._scopes
        metadata = authority.scope_metadata(self._KINEMATICS_SCOPE) if exists else {}
        authority.import_scope(
            self._KINEMATICS_SCOPE, assembly.definition(), dict(assembly.bodies),
            metadata=metadata, replace=exists,
        )
        return authority.adapter(self._KINEMATICS_SCOPE), components

    def _kinematics_action(self, action: str, data: dict) -> dict:
        """The kin_ namespace coexists with legacy demos/capture/drive."""
        arguments = {key: value for key, value in data.items() if key != "action"}
        _finite_tree(arguments)
        methods = {
            "ground", "add_origin", "delete_origin", "delete_component", "add_joint",
            "as_built", "constrain_components", "rigid_group", "move_group", "move_component",
            "drive", "animate", "edit_joint", "lock_joint", "suppress_joint", "add_motion_link",
            "add_contact_set", "measure_dof", "contact_distances", "set_coordinates", "transaction",
        }
        if action not in methods | {"add_component", "unground", "fixture", "components_fixture", "create_internal_component"}:
            raise ValueError(f"unknown kinematics action {action!r}")
        proposed = copy.copy(self)
        proposed.kinematics = self.kinematics._candidate() if self.kinematics else _kinematics.Assembly()
        proposed.kinematic_components = copy.deepcopy(self.kinematic_components)
        proposed._measurement_cache = dict(self._measurement_cache)
        if action == "components_fixture":
            if arguments:
                raise ValueError("components fixture does not accept additional fields")
            definitions = _history_definitions(self.dag)
            if any(node["id"] == "BODY-A" for node in definitions):
                raise ValueError("BODY-A already exists; existing bodies were not replaced")
            source = _fresh_dag(definitions, self.dag.active_body_id)
            source.add("box", {"length": 10, "width": 10, "height": 10, "new_body": True})
            fixture_definitions = _history_definitions(source)
            fixture_definitions[-1]["id"] = "BODY-A"
            proposed.dag = _fresh_dag(fixture_definitions, "BODY-A")
            proposed._persist_active_body_selection = True
            proposed._surface_measurement = None
            proposed._measurement_cache = {}
            proposed.undo_stack = copy.deepcopy(self.undo_stack) + [definitions]
            proposed.redo_stack = []
            proposed._trim_undo_redo_stacks()
            result = {"fixture": "FX-F7-COMPONENTS", "body_id": "BODY-A", "volume_mm3": _kinematics.legacy._safe.validate_native_solid(proposed.dag.body)}
        elif action == "fixture":
            if arguments:
                raise ValueError("fixture does not accept additional fields")
            source = HistoryDAG()
            source.reset()
            proposed.kinematics = _kinematics.Assembly("FX-F7-JOINTS")
            proposed.kinematic_components = {}
            for cid, x, grounded in (("BASE", 0, True), ("LINK", 15, False)):
                proposed.kinematics.add_component(cid, source.body, _kinematics.frame((x, 0, 0)), grounded)
                proposed.kinematic_components[cid] = {
                    "id": cid, "name": cid, "material": dict(DEFAULT_MATERIAL),
                    "history": _history_definitions(source), "body_id": source.active_body_id,
                }
            proposed.kinematics.add_origin("base_origin", "BASE")
            proposed.kinematics.add_origin("link_origin", "LINK")
            result = {"fixture": "FX-F7-JOINTS"}
        elif action in {"add_component", "create_internal_component"}:
            allowed = {"cid", "name", "body_id", "material"}
            allowed |= {"parent", "local_transform"} if action == "create_internal_component" else {"pose", "grounded"}
            if set(arguments) - allowed:
                raise ValueError("unsupported component capture fields")
            cid = _kinematics.identifier(arguments.get("cid"))
            name = arguments.get("name", cid)
            if type(name) is not str or not name.strip() or len(name) > 100:
                raise ValueError("component name must contain 1–100 characters")
            material = _material(arguments.get("material", self.material))
            body_id = arguments.get("body_id", self.dag.active_body_id)
            if type(body_id) is not str or body_id not in self.dag.bodies:
                raise ValueError("capture requires an existing modeled body")
            source = _fresh_dag(_history_definitions(self.dag), body_id)
            if action == "create_internal_component":
                result = proposed.kinematics.create_internal_component(
                    cid, source.body, parent=arguments.get("parent", "ROOT"),
                    local_transform=arguments.get("local_transform"), name=name, source_body_id=body_id,
                )
            else:
                result = proposed.kinematics.add_component(
                    cid, source.body, arguments.get("pose"), arguments.get("grounded", False)
                )
            proposed.kinematic_components[cid] = {
                "id": cid, "name": name.strip(), "material": material,
                "history": _history_definitions(source), "body_id": body_id,
            }
        else:
            if action == "unground":
                if set(arguments) != {"cid"}:
                    raise ValueError("unground requires a component id")
                action, arguments = "ground", {**arguments, "grounded": False}
            if action == "set_coordinates":
                if set(arguments) != {"jid", "coordinates"} or type(arguments["coordinates"]) is not dict:
                    raise ValueError("set_coordinates requires jid and a coordinates object")
                result = proposed.kinematics.set_coordinates(arguments["jid"], **arguments["coordinates"])
            else:
                try:
                    result = getattr(proposed.kinematics, "apply_transaction" if action == "transaction" else action)(**arguments)
                except TypeError as exc:
                    raise ValueError(f"invalid {action} arguments: {exc}") from exc
            if action == "delete_component":
                del proposed.kinematic_components[arguments["cid"]]
        for key, cap in (("components", MAX_COMPONENTS), ("joints", MAX_ASSEMBLY_JOINTS),
                         ("origins", 600), ("groups", 100), ("links", 200),
                         ("constraints", 100), ("contacts", 1000)):
            if len(getattr(proposed.kinematics, key)) > cap:
                raise ValueError(f"too many assembly {key}")
        if action in {"measure_dof", "contact_distances"}:
            _finite_tree(result)
            return {**self.payload(), "result": result}
        document, _ = proposed._document_bytes()
        proposed._set_document_integrity_state(
            "modified", self._document_integrity_state.get("source_version"), None
        )
        proposed._validated_document_digest = document["integrity"]["digest"]
        payload = proposed.payload()
        payload["frames" if action in {"drive", "animate"} else "result"] = result
        scope = self._KINEMATICS_SCOPE
        if scope in self.assembly_authority._scopes:
            self.assembly_authority.adapter(scope).commit_candidate(proposed.kinematics)
        else:
            self.assembly_authority.import_scope(
                scope, proposed.kinematics.definition(), dict(proposed.kinematics.bodies),
                metadata={},
            )
        self.kinematics = self.assembly_authority.adapter(scope)
        self.kinematic_components = proposed.kinematic_components
        self._document_integrity_state = proposed._document_integrity_state
        self._validated_document_digest = proposed._validated_document_digest
        if action == "components_fixture":
            for key in ("dag", "_persist_active_body_selection", "_surface_measurement", "_measurement_cache", "undo_stack", "redo_stack"):
                setattr(self, key, getattr(proposed, key))
        return payload

    @_session_locked
    def document_signature(self) -> dict:
        def digest(value):
            encoded = json.dumps(_canonical_json_value(value), sort_keys=True, allow_nan=False,
                                 separators=(",", ":")).encode("utf-8")
            return hashlib.sha256(encoded).hexdigest()

        meshes = self.dag.body_meshes
        geometry = {"model": meshes,
                    "legacy": self.assembly.snapshot() if self.assembly else None,
                    "kinematics": self.kinematics.snapshot() if self.kinematics else None}
        topology = {bid: {key: mesh.get(key) for key in (
            "indices", "tri_face_ids", "face_frames", "edge_frames", "faces", "edges", "manifold"
        )} for bid, mesh in meshes.items()}
        document, _ = self._document_bytes()
        return {
            "geometry": digest(geometry), "topology": digest(topology),
            "parameters": digest(document["history"]),
            "hierarchy": digest({key: document.get(key) for key in ("components", "assembly", "kinematics")}),
            "selection": digest({"active_body_id": self.dag.active_body_id, "selection": self.dag.selection}),
            "document": document["integrity"]["digest"],
            "integrity_state": digest(self._document_integrity_state),
            "backup_bytes_sha256": hashlib.sha256(self._read_backup_bytes()).hexdigest()
                if self.document_backup_path.exists() else None,
        }

    def _fastener_stack(self, data: dict) -> dict:
        bolt = _identifier(data.get("bolt"), "fastener component ID")
        layers = data.get("layers")
        if type(layers) is not list or not 1 <= len(layers) <= 20:
            raise ValueError("select between 1 and 20 stack layer components")
        layers = [_identifier(value, "stack layer component ID") for value in layers]
        ids = [bolt, *layers]
        if len(ids) != len(set(ids)):
            raise ValueError("the fastener and layers must be distinct components")
        diameter = _finite_number(data.get("diameter_mm"), "nominal fastener diameter")
        if diameter <= 0:
            raise ValueError("nominal fastener diameter must be positive")
        safe = self.dag.safe
        bodies = {}
        for pid in ids:
            part = self.assembly.parts.get(pid)
            if part is None or pid not in self.component_bodies:
                raise ValueError(f"stack component {pid!r} does not exist")
            bodies[pid] = safe.transform_native_solid(self.component_bodies[pid], part.xform)
        report = safe.native_fastener_stack(bodies.pop(bolt), bodies, diameter)
        return {**self.payload(), "fastener_stack": {"bolt": bolt, **report}}

    def _check_static_interference(self, data: dict) -> dict:
        selected = "component_ids" in data
        try:
            self.assembly.validate()
        except Exception as exc:
            error = str(exc) or "assembly graph could not be validated"
            return {
                "ok": False,
                "status": "unavailable",
                "error": f"current-pose interference unavailable: {error}",
                "pairs": [],
            }

        parts = self.assembly.parts
        part_ids = list(parts)
        if selected:
            ids = data["component_ids"]
            if (not isinstance(ids, list) or not ids
                    or any(not isinstance(cid, str) or cid not in parts for cid in ids)
                    or len(set(ids)) != len(ids)):
                return {
                    "ok": False,
                    "status": "invalid_selection",
                    "error": "component_ids must be a nonempty list of distinct assembly component IDs",
                    "pairs": [],
                }
            selection = set(ids)
            part_ids = [pid for pid in part_ids if pid in selection]

        pair_count = len(part_ids) * (len(part_ids) - 1) // 2
        if pair_count > MAX_INTERFERENCE_OPERATIONS:
            return {
                "ok": False,
                "status": "too_complex",
                "method": "current_pose",
                "current_pose_only": True,
                "continuous_guarantee": False,
                "pair_count": pair_count,
                "error": (
                    f"current-pose interference requires {pair_count} pair checks; "
                    f"the limit is {MAX_INTERFERENCE_OPERATIONS}"
                ),
                "pairs": [],
            }
        if pair_count == 0:
            return {
                "ok": True,
                "method": "current_pose",
                "current_pose_only": True,
                "continuous_guarantee": False,
                "status": "no_pairs",
                "pair_count": 0,
                "overlapping_pair_count": 0,
                "threshold_mm3": INTERFERENCE_VOLUME_THRESHOLD_MM3,
                "pairs": [],
            }

        safe = self.dag.safe
        try:
            if not set(part_ids).issubset(self.component_bodies):
                raise safe.MeasurementUnavailable("native component geometry is missing")
            bodies = {part_id: self.component_bodies[part_id] for part_id in part_ids}
            for body in bodies.values():
                safe.validate_native_solid(body)

            world_bodies = {
                part_id: safe.transform_native_solid(
                    bodies[part_id], _joints.se3_to_list(parts[part_id].xform)
                )
                for part_id in part_ids
            }
            pairs = []
            for left_id, right_id in combinations(part_ids, 2):
                left, right = world_bodies[left_id], world_bodies[right_id]
                if selected:
                    measurement = safe.native_intersection_region(left, right)
                else:
                    measurement = {"volume_mm3": safe.native_intersection_volume(left, right)}
                if measurement["volume_mm3"] <= INTERFERENCE_VOLUME_THRESHOLD_MM3:
                    continue
                left_name = self.components.get(left_id, {}).get("name") or left_id
                right_name = self.components.get(right_id, {}).get("name") or right_id
                pairs.append(
                    {
                        "part_ids": [left_id, right_id],
                        "part_names": [left_name, right_name],
                        **measurement,
                    }
                )
        except Exception as exc:
            error = str(exc) or "native geometry could not be evaluated"
            return {
                "ok": False,
                "status": "unavailable",
                "error": f"current-pose interference unavailable: {error}",
                "pairs": [],
            }

        pairs.sort(key=lambda item: tuple(item["part_ids"]))
        return {
            "ok": True,
            "method": "current_pose",
            "current_pose_only": True,
            "continuous_guarantee": False,
            "status": "interference_at_current_pose" if pairs else "no_interference_at_current_pose",
            "pair_count": pair_count,
            "overlapping_pair_count": len(pairs),
            "threshold_mm3": INTERFERENCE_VOLUME_THRESHOLD_MM3,
            "pairs": pairs,
        }

    def _check_interference(self, data: dict) -> dict:
        joint_id = data.get("joint")
        if not isinstance(joint_id, str) or not joint_id:
            raise JointError("select a joint to check")
        joint = self.assembly.joints.get(joint_id)
        if joint is None:
            raise JointError(f"unknown joint {joint_id!r}")
        if joint.kind not in ("prismatic", "revolute"):
            raise JointError("sampled interference supports only prismatic and revolute joints")

        requested_samples = data.get("samples", DEFAULT_INTERFERENCE_SAMPLES)
        if type(requested_samples) is not int or not 2 <= requested_samples <= MAX_INTERFERENCE_SAMPLES:
            raise JointError(f"samples must be an integer from 2 to {MAX_INTERFERENCE_SAMPLES}")
        lower, upper = joint.lower, joint.upper
        if lower is None or upper is None:
            raise JointError("sampled interference requires authored lower and upper joint limits")
        if (
            isinstance(lower, bool)
            or isinstance(upper, bool)
            or not isinstance(lower, (int, float))
            or not isinstance(upper, (int, float))
            or not math.isfinite(float(lower))
            or not math.isfinite(float(upper))
        ):
            raise JointError("sampled interference requires finite lower and upper joint limits")
        lower, upper = float(lower), float(upper)
        if lower > upper:
            raise JointError("joint lower limit must not exceed its upper limit")
        if lower == upper:
            coordinates = [lower]
        else:
            coordinates = []
            for index in range(requested_samples):
                if index == 0:
                    coordinates.append(lower)
                elif index == requested_samples - 1:
                    coordinates.append(upper)
                else:
                    fraction = index / (requested_samples - 1)
                    coordinate = lower * (1.0 - fraction) + upper * fraction
                    coordinates.append(min(upper, max(lower, coordinate)))

        part_ids = list(self.assembly.parts)
        pair_count = len(part_ids) * (len(part_ids) - 1) // 2
        sample_count = len(coordinates)
        spacing = 0.0 if lower == upper else upper / (sample_count - 1) - lower / (sample_count - 1)
        if not math.isfinite(spacing):
            raise JointError("joint limit span is too large to sample")
        operation_count = sample_count * pair_count
        if operation_count > MAX_INTERFERENCE_OPERATIONS:
            return {
                "ok": False,
                "status": "too_complex",
                "error": (
                    f"sampled interference requires {operation_count} common-volume checks; "
                    f"the limit is {MAX_INTERFERENCE_OPERATIONS}"
                ),
            }

        unit = "mm" if joint.kind == "prismatic" else "deg"
        results: dict[tuple[str, str], dict] = {}
        overlapping_sample_pairs = 0
        safe = self.dag.safe
        try:
            if not set(part_ids).issubset(self.component_bodies):
                raise safe.MeasurementUnavailable("native component geometry is missing")
            bodies = {part_id: self.component_bodies[part_id] for part_id in part_ids}
            for body in bodies.values():
                safe.validate_native_solid(body)

            for coordinate in coordinates:
                poses = self.assembly.poses_at(joint_id, coordinate)
                world_bodies = {
                    part_id: safe.transform_native_solid(
                        bodies[part_id], _joints.se3_to_list(poses[part_id])
                    )
                    for part_id in part_ids
                }
                for left_id, right_id in combinations(part_ids, 2):
                    volume = safe.native_intersection_volume(
                        world_bodies[left_id], world_bodies[right_id]
                    )
                    if volume <= INTERFERENCE_VOLUME_THRESHOLD_MM3:
                        continue
                    overlapping_sample_pairs += 1
                    key = (left_id, right_id)
                    record = results.get(key)
                    if record is None:
                        left_name = self.components.get(left_id, {}).get("name") or left_id
                        right_name = self.components.get(right_id, {}).get("name") or right_id
                        results[key] = {
                            "part_ids": [left_id, right_id],
                            "part_names": [left_name, right_name],
                            "first_coordinate": coordinate,
                            "first_volume_mm3": volume,
                            "max_coordinate": coordinate,
                            "max_volume_mm3": volume,
                            "overlapping_sample_count": 1,
                        }
                    else:
                        record["overlapping_sample_count"] += 1
                        if volume > record["max_volume_mm3"]:
                            record["max_coordinate"] = coordinate
                            record["max_volume_mm3"] = volume
        except Exception as exc:
            error = str(exc) or "native geometry could not be evaluated"
            return {
                "ok": False,
                "status": "unavailable",
                "error": f"sampled interference unavailable: {error}",
            }

        pairs = sorted(results.values(), key=lambda item: tuple(item["part_ids"]))
        if not pair_count:
            status = "no_pairs"
        elif pairs:
            status = "interference_at_sampled_poses"
        else:
            status = "no_interference_at_sampled_poses"
        return {
            "ok": True,
            "method": "sampled_joint_travel",
            "status": status,
            "sampled_only": True,
            "continuous_guarantee": False,
            "joint": joint_id,
            "kind": joint.kind,
            "unit": unit,
            "range": [lower, upper],
            "sample_count": sample_count,
            "spacing": spacing,
            "threshold_mm3": INTERFERENCE_VOLUME_THRESHOLD_MM3,
            "pair_count": pair_count,
            "overlapping_sample_pairs": overlapping_sample_pairs,
            "pairs": pairs,
        }

    @_session_locked
    def set_document_name(self, name: str) -> dict:
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
            raise ValueError("document name must contain 1–120 characters")
        normalized = name.strip()
        if normalized != self.document_name:
            self.document_name = normalized
            self._mark_document_modified()
        return self.payload()

    @_session_locked
    def set_material(self, value: dict) -> dict:
        material = _material(value)
        if material != self.material:
            self.material = material
            self._mark_document_modified()
        self._surface_measurement = None
        return self.payload()

    def _demo_components(self, kind: str) -> tuple[dict, dict]:
        components: dict[str, dict] = {}
        bodies = {}
        for pid, dims in DEMO_BOXES[kind].items():
            history = [
                {
                    "id": "n1",
                    "op": "box",
                    "params": {
                        "origin": [0.0, 0.0, 0.0],
                        "length": dims[0],
                        "width": dims[1],
                        "height": dims[2],
                    },
                    "query": None,
                    "parents": [],
                }
            ]
            dag = _fresh_dag(history)
            components[pid] = {
                "id": pid,
                "name": pid.replace("_", " ").title(),
                "material": dict(DEFAULT_MATERIAL),
                "history": history,
            }
            bodies[pid] = dag.body
        return components, bodies

    def _set_demo_components(self, kind: str) -> None:
        self.components, self.component_bodies = self._demo_components(kind)
        self._compatibility_component_state = {}
        self._measurement_cache = {}

    def _pose_from_definition(self, value):
        if not isinstance(value, list) or len(value) != 4 or any(
            not isinstance(row, list) or len(row) != 4 for row in value
        ):
            raise ValueError("local_from_joint must be a 4x4 transform")
        matrix_values = [[_finite_number(item, "local_from_joint") for item in row] for row in value]
        matrix = _joints.np.asarray(matrix_values, dtype=float)
        rotation = matrix[:3, :3]
        if not _joints.np.allclose(matrix[3], [0.0, 0.0, 0.0, 1.0], atol=1e-8):
            raise ValueError("local_from_joint must be a rigid transform")
        if not _joints.np.allclose(rotation.T @ rotation, _joints.np.eye(3), atol=1e-6):
            raise ValueError("local_from_joint rotation must be orthonormal")
        if not math.isclose(float(_joints.np.linalg.det(rotation)), 1.0, abs_tol=1e-6):
            raise ValueError("local_from_joint rotation must be right-handed")
        return _joints.pin.SE3(rotation, matrix[:3, 3])

    def _bind_owner_assembly(self, assembly, authority=None):
        authority = self.assembly_authority if authority is None else authority
        engine = assembly.engine
        if (getattr(engine, "canonical_engine", None) is authority.engine
                and getattr(engine, "_scope", None) == self._OWNER_SCOPE):
            return assembly
        exists = self._OWNER_SCOPE in authority._scopes
        metadata = authority.scope_metadata(self._OWNER_SCOPE) if exists else {}
        authority.import_owner_scope(
            self._OWNER_SCOPE, assembly, metadata=metadata, replace=exists,
        )
        return assembly.bind_scoped_authority(authority, self._OWNER_SCOPE)

    def _build_assembly(self, definition: dict, components: dict, bodies: dict, authority=None):
        if not isinstance(definition, dict):
            raise ValueError("assembly must be an object")
        if set(definition) - {"joint_origins", "name", "root", "parts", "joints", "motion_links"}:
            raise ValueError("assembly contains unsupported fields")
        name = definition.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 100:
            raise ValueError("assembly name must contain 1–100 characters")
        parts = definition.get("parts")
        joints = definition.get("joints")
        if not isinstance(parts, list) or not parts or len(parts) > MAX_COMPONENTS:
            raise ValueError("assembly must contain 1–100 parts")
        if not isinstance(joints, list) or len(joints) > MAX_ASSEMBLY_JOINTS:
            raise ValueError("assembly joints must be a list of at most 200 joints")
        part_ids = []
        assembly = _joints.Assembly(name.strip())
        origins = definition.get("joint_origins", [])
        if not isinstance(origins, list) or len(origins) > MAX_ASSEMBLY_JOINTS:
            raise ValueError("joint origins must be a list of at most 200 origins")
        for row in origins:
            if not isinstance(row, dict) or set(row) != {"id", "xyz"}:
                raise ValueError("invalid joint origin")
            assembly.add_joint_origin(_identifier(row.get("id"), "joint origin id"), row["xyz"])
        for part in parts:
            if not isinstance(part, dict):
                raise ValueError("assembly part must be an object")
            pid = _identifier(part.get("id"), "component id")
            if pid in part_ids:
                raise ValueError(f"duplicate assembly component {pid!r}")
            if pid not in components or pid not in bodies:
                raise ValueError(f"assembly references missing component {pid!r}")
            local_from_joint = self._pose_from_definition(part.get("local_from_joint"))
            assembly.add_part(pid, body=bodies[pid], local_from_joint=local_from_joint)
            part_ids.append(pid)
        root = _identifier(definition.get("root"), "grounded root id")
        if root not in part_ids:
            raise ValueError("grounded root must be an assembly component")
        if not _joints.np.allclose(
            _joints.se3_to_list(assembly.parts[root].local_from_joint),
            _joints.np.eye(4),
            atol=1e-8,
        ):
            raise ValueError("grounded root transform must be identity")
        assembly.root = root
        joint_ids = set()
        for row in joints:
            if not isinstance(row, dict):
                raise ValueError("assembly joint must be an object")
            jid = _identifier(row.get("id"), "joint id")
            if jid in joint_ids:
                raise ValueError(f"duplicate joint id {jid!r}")
            joint_ids.add(jid)
            kind = row.get("kind")
            if kind not in _joints.JOINT_KINDS:
                raise ValueError(f"unsupported joint kind {kind!r}")
            assembly.add_joint(
                jid,
                kind,
                _identifier(row.get("parent"), "joint parent id"),
                _identifier(row.get("child"), "joint child id"),
                origin=row.get("origin", [0.0, 0.0, 0.0]),
                axis=row.get("axis", [0.0, 0.0, 1.0]),
                lower=row.get("lower"),
                upper=row.get("upper"),
            )
        if set(part_ids) != set(components):
            raise ValueError("all component snapshots must belong to the assembly")
        assembly.build()
        for row in joints:
            jid = row["id"]
            joint = assembly.joints[jid]
            target = row.get("target", [0.0, 0.0, 0.0] if joint.kind == "spherical" else 0.0)
            slide = _finite_number(row.get("slide", 0.0), f"joint {jid!r} slide target")
            slide_y = _finite_number(row.get("slide_y", 0.0), f"joint {jid!r} slide-y target")
            if joint.kind == "fixed":
                _finite_number(target, f"joint {jid!r} target")
                continue
            if joint.kind == "spherical":
                if not isinstance(target, list) or len(target) != 3:
                    raise ValueError(f"joint {jid!r} target must be an RPY triple")
                target = [_finite_number(value, f"joint {jid!r} target") for value in target]
                assembly.set_q(jid, rpy=target)
            else:
                target = _finite_number(target, f"joint {jid!r} target")
                if joint.lower is not None and target < joint.lower:
                    raise ValueError(f"joint {jid!r} target is below its lower limit")
                if joint.upper is not None and target > joint.upper:
                    raise ValueError(f"joint {jid!r} target is above its upper limit")
                if joint.kind in ("cylindrical", "pin_slot"):
                    assembly.set_q(jid, target, slide=slide)
                elif joint.kind == "planar":
                    assembly.set_q(jid, target, slide=slide, slide_y=slide_y)
                else:
                    assembly.set_q(jid, target)
        motion_links = definition.get("motion_links", [])
        if not isinstance(motion_links, list):
            raise ValueError("assembly motion_links must be a list")
        for link in motion_links:
            if type(link) is not dict or set(link) != {"driver", "driven", "ratio", "offset"}:
                raise ValueError("assembly motion link has an invalid shape")
            assembly.add_motion_link(link["driver"], link["driven"], ratio=link["ratio"], offset=link["offset"])
        return self._bind_owner_assembly(assembly, authority)

    def _body_component(self, body_id):
        return self.dag.body_component(body_id)

    def _sync_native_components(self):
        managed = {pid for pid, component in self.components.items()
                   if any(row["id"] == pid and row["op"] == "native_extrude"
                          and row["params"].get("output_mode") == "new_component"
                          for row in component["history"])}
        owners = {self._body_component(ident) for ident in self.dag.bodies} - {"root"}
        if not managed and not owners:
            return
        components = {pid: copy.deepcopy(value) for pid, value in self.components.items() if pid not in managed}
        bodies = {pid: body for pid, body in self.component_bodies.items() if pid not in managed}
        for pid in sorted(owners):
            owned = [ident for ident in self.dag.bodies if self._body_component(ident) == pid]
            if any(self.dag.bodies[ident].kind != "solid" for ident in owned):
                raise ValueError(f"component {pid} requires solid bodies; sheet/curve conversion is not an assembly solid")
            body_id = "owned_" + hashlib.sha256(pid.encode()).hexdigest()[:32]
            history = _history_definitions(self.dag)
            history.append({"id": body_id, "op": "native_compound", "params": {"body_ids": owned},
                            "query": None, "parents": [history[-1]["id"]]})
            previous = self.components.get(pid, {})
            components[pid] = {"id": pid, "name": previous.get("name", pid),
                               "material": copy.deepcopy(previous.get("material", self.material)),
                               "history": history, "body_id": body_id}
            bodies[pid] = self.dag.safe.native_compound(self.dag.bodies, owned)
        if len(components) > MAX_COMPONENTS:
            raise ValueError("too many components")
        if not components:
            self.assembly_authority.remove_scope(self._OWNER_SCOPE)
            self.components, self.component_bodies, self.assembly = {}, {}, None
            return
        identity = _joints.se3_to_list(_joints.pin.SE3.Identity())
        definition = self.assembly.definition() if self.assembly else {"name": "Assembly", "root": None, "parts": [], "joints": []}
        definition["parts"] = [row for row in definition["parts"] if row["id"] in components]
        existing = {row["id"] for row in definition["parts"]}
        definition["parts"].extend({"id": pid, "local_from_joint": identity} for pid in components if pid not in existing)
        if definition["root"] not in components:
            definition["root"] = next(iter(components))
        root = definition["root"]
        definition["joints"] = [row for row in definition["joints"]
                                if row["parent"] in components and row["child"] in components and row["child"] != root]
        children = {row["child"] for row in definition["joints"]}
        for pid in components:
            if pid != root and pid not in children:
                definition["joints"].append({"id": "native_" + hashlib.sha256(pid.encode()).hexdigest()[:24], "kind": "fixed", "parent": root, "child": pid,
                                             "origin": [0, 0, 0], "axis": [0, 0, 1], "lower": None, "upper": None,
                                             "target": 0, "slide": 0, "slide_y": 0})
        assembly = self._build_assembly(definition, components, bodies)
        self.components, self.component_bodies, self.assembly = components, bodies, assembly

    @_session_locked
    @_authority_transaction
    def capture_component(self, data: dict) -> dict:
        if len(self.components) >= MAX_COMPONENTS:
            raise ValueError(f"an assembly may contain at most {MAX_COMPONENTS} parts")
        pid = _identifier(data.get("id"), "component id")
        if pid in self.components:
            raise ValueError(f"component id {pid!r} already exists")
        name = data.get("name") or pid.replace("_", " ").title()
        if not isinstance(name, str) or not name.strip() or len(name) > 100:
            raise ValueError("component name must contain 1–100 characters")
        material = _material(data.get("material") or self.material)
        definitions = _history_definitions(self.dag)
        source = _fresh_dag(definitions)
        replay_default_body_id = source.active_body_id
        body_id = data.get("body_id", self.dag.active_body_id)
        if type(body_id) is not str:
            raise ValueError("body_id must be a string")
        if body_id not in source.bodies:
            raise ValueError(f"unknown body id {body_id!r}")
        source.select_body(body_id)
        source._next_id = max(source._next_id, self.dag._next_id)
        if body_id == self.dag.active_body_id:
            source.selection = copy.deepcopy(self.dag.selection)
        if source.body is None:
            raise ValueError("the current part has no solid to capture")
        if source.body.kind != "solid":
            raise ValueError("capture component requires a solid; sheets and curves are not assembly solids")
        proposed_components = copy.deepcopy(self.components)
        component = {
            "id": pid,
            "name": name.strip(),
            "material": material,
            "history": _history_definitions(source),
        }
        if len(source.bodies) > 1 or body_id != replay_default_body_id:
            component["body_id"] = body_id
        proposed_components[pid] = component
        proposed_bodies = dict(self.component_bodies)
        proposed_bodies[pid] = source.body
        identity = _joints.se3_to_list(_joints.pin.SE3.Identity())
        if self.assembly is None:
            definition = {
                "name": str(data.get("assembly_name") or "Assembly")[:100],
                "root": pid,
                "parts": [{"id": pid, "local_from_joint": identity}],
                "joints": [],
            }
        else:
            definition = self.assembly.definition()
            parent = _identifier(data.get("parent"), "joint parent id")
            if parent not in self.assembly.parts:
                raise ValueError("joint parent must be an existing assembly component")
            kind = data.get("kind")
            if kind not in _joints.JOINT_KINDS:
                raise ValueError("select a supported joint kind")
            jid = _identifier(data.get("joint_id") or f"joint_{pid}", "joint id")
            if any(joint["id"] == jid for joint in definition["joints"]):
                raise ValueError(f"joint id {jid!r} already exists")
            lower = data.get("lower")
            upper = data.get("upper")
            if lower in (None, ""):
                lower = None
            if upper in (None, ""):
                upper = None
            definition["parts"].append({"id": pid, "local_from_joint": identity})
            definition["joints"].append(
                {
                    "id": jid,
                    "kind": kind,
                    "parent": parent,
                    "child": pid,
                    "origin": data.get("origin", [0.0, 0.0, 0.0]),
                    "axis": data.get("axis", [0.0, 0.0, 1.0]),
                    "lower": lower,
                    "upper": upper,
                    "target": [0.0, 0.0, 0.0] if kind == "spherical" else 0.0,
                    "slide": 0.0,
                    "slide_y": 0.0,
                }
            )
        proposed_assembly = self._build_assembly(definition, proposed_components, proposed_bodies)
        self.components = proposed_components
        self.component_bodies = proposed_bodies
        self.assembly = proposed_assembly
        reconstructed = _fresh_dag(component["history"], component.get("body_id"))
        if source._next_id != reconstructed._next_id or source.selection is not None:
            self._compatibility_component_state[pid] = {
                "next_id": source._next_id,
                "selection": copy.deepcopy(source.selection),
            }
        else:
            self._compatibility_component_state.pop(pid, None)
        self.material = material
        self._measurement_cache = {}
        self._mark_document_modified()
        return self.payload()

    def _insert_catalog_component(self, data: dict) -> dict:
        reference, entry = _catalog.load(
            data.get("catalog_id"), data.get("version"), data.get("source"), data.get("entry_id")
        )
        if self.assembly is None:
            raise ValueError("capture a grounded assembly component first")
        source = Session(document_backup_path=self.document_backup_path)
        parent = data.get("parent")
        origin = data.get("origin", [0, 0, 0])
        if entry["kind"] == "fastener":
            parent = _identifier(data.get("host_component"), "host component id")
            host = self.components.get(parent)
            hole_id = _identifier(data.get("hole_id"), "host hole id")
            history = host["history"] if host else []
            index = next((i for i, node in enumerate(history)
                          if node["id"] == hole_id and node["op"] == "hole"), None)
            if index is None:
                raise ValueError("host hole reference does not exist or was deleted")
            node = history[index]
            prefix = _fresh_dag(history[:index])
            target = node["params"].get("body_id", prefix.active_body_id)
            captured = host.get("body_id", _fresh_dag(history).active_body_id)
            if target != captured or parent not in self.component_bodies:
                raise ValueError("host hole reference does not belong to the selected component body")
            params = copy.deepcopy(node["params"])
            if node.get("query"):
                resolved = self.dag.safe.resolve_surface_query(prefix.bodies[target], node["query"])
                params["origin"] = resolved["point"]
                params["direction"] = [-value for value in resolved["normal"]]
            point, axis = _catalog.hole_frame(
                self.component_bodies[parent], params, entry["dimensions"]["d"]["value"]
            )
            body = self.dag.safe.Solid(
                "occt", _catalog.fastener_shape(entry, point, axis), native_exact=True
            )
            self.dag.safe.validate_native_solid(body)
            source.apply("import_step", {
                "brep": self.dag.safe.serialize_native_brep(body), "units": "mm", "new_body": True,
            })
            origin = [0, 0, 0]
        elif entry["kind"] == "mock":
            source.apply("import_solid", {
                "format": "iges", "source": base64.b64encode(_catalog.mock_bytes(entry)).decode("ascii"),
            })
        else:
            raise ValueError("source unavailable: unsupported catalog entry")
        source.link_source_id = hashlib.sha256(
            json.dumps(reference, sort_keys=True).encode("utf-8")
        ).hexdigest()[:32]
        source.document_name = entry["label"][:120]
        document, _ = source._document_bytes()
        proposed = copy.copy(self)
        result = proposed.external_component_action("insert_component", {
            "id": data.get("id"), "parent": parent, "origin": origin,
            "name": entry["label"][:100], "source": document,
        }, catalog=reference)
        for key in ("components", "component_bodies", "assembly", "_measurement_cache",
                    "_document_integrity_state", "_validated_document_digest"):
            setattr(self, key, getattr(proposed, key))
        return result

    @_session_locked
    @_authority_transaction
    def external_component_action(self, action: str, data: dict, *, catalog: dict | None = None) -> dict:
        if action == "publish_link_source":
            if not self.dag.bodies:
                raise ValueError("create a solid body before publishing a link source")
            if self.link_source_id is None:
                self.link_source_id = uuid.uuid4().hex
                self._mark_document_modified()
            return self.payload()
        if self.assembly is None:
            raise ValueError("capture a grounded assembly component first")
        pid = _identifier(data.get("id"), "component id")
        existing = self.components.get(pid)
        reference = (existing or {}).get("external")
        proposed = copy.deepcopy(self.components)
        if action in ("refresh_link", "break_link") and not (reference and reference["linked"]):
            raise ValueError("select a component with an active external link")
        if action == "break_link":
            proposed[pid]["external"]["linked"] = False
            self.components = proposed
            self._mark_document_modified()
            return self.payload()

        definition = self.assembly.definition()
        if action != "refresh_link":
            if existing is not None:
                raise ValueError(f"component id {pid!r} already exists")
            if len(proposed) >= MAX_COMPONENTS:
                raise ValueError(f"an assembly may contain at most {MAX_COMPONENTS} parts")
            parent = data.get("parent") or definition["root"]
            if _identifier(parent, "parent component id") not in self.components:
                raise ValueError("parent component does not exist")
            origin = data.get("origin")
            if not isinstance(origin, list) or len(origin) != 3:
                raise ValueError("placement must be a finite XYZ translation")
            origin = [_finite_number(value, "placement coordinate") for value in origin]
            if any(abs(value) > 1e9 for value in origin):
                raise ValueError("placement coordinates must be within ±1e9 mm")
            if action == "insert_derive" and not data.get("body_id"):
                raise ValueError("select a source solid body to derive")
            requested = data.get("body_id")
            kind = {"external_component": "external", "insert_component": "insert",
                    "insert_derive": "derive"}[action]
        else:
            requested = reference["body_id"]
            kind = reference["kind"]

        doc = data.get("source")
        if doc is None or isinstance(doc, str):
            source_reference = doc
            try:
                if not doc:
                    raise ValueError("empty source reference")
                suffixes = (".cadworkbench", ".cadworkbench.json")
                root = Path(os.path.realpath(self.document_backup_path.parent))
                path = Path(doc).expanduser()
                if not path.name.lower().endswith(suffixes):
                    raise ValueError("unsupported source suffix")
                path = Path(os.path.realpath(path if path.is_absolute() else root / path))
                if (not path.is_relative_to(root) or not path.name.lower().endswith(suffixes)
                        or not path.is_file()):
                    raise ValueError("source is outside the document directory or is not a document file")
                with path.open("rb") as source:
                    metadata = os.fstat(source.fileno())
                    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > MAX_DOCUMENT_BYTES:
                        raise ValueError("source is not a bounded regular file")
                    raw = source.read(MAX_DOCUMENT_BYTES + 1)
                doc = _parse_document_bytes(raw)
                version, _ = _validate_document_envelope(doc)
                if version == LEGACY_DOCUMENT_VERSION:
                    raise ValueError("source has no integrity block")
                validator = Session(document_backup_path=self.document_backup_path)
                validator.load_document(doc)
            except Exception:
                raise DocumentError(
                    "external_source_unresolved", f"external source {source_reference!r} could not be resolved"
                ) from None
        version, revision = _validate_document_envelope(doc)
        _validate_document_shapes(doc)
        if version == LEGACY_DOCUMENT_VERSION or doc.get("units") != "mm" or "link_source_id" not in doc:
            raise ValueError("source must be a saved Workbench document with a published link ID")
        source_id = _link_source_id(doc["link_source_id"])
        if source_id == self.link_source_id:
            raise ValueError("a document cannot link to itself")
        if reference and reference["source_id"] != source_id:
            raise ValueError("the file does not match the linked source document ID")
        if requested is not None and (type(requested) is not str or not requested):
            raise ValueError("select a source solid body")
        dag = _fresh_dag(doc["history"])
        body_id = requested if requested is not None else doc.get("active_body_id", dag.active_body_id)
        if body_id not in dag.bodies:
            raise ValueError(f"source solid body {body_id!r} does not exist")
        body = dag.bodies[body_id]
        dag.safe.validate_native_solid(body)
        name = existing["name"] if existing else data.get("name") or pid
        if not isinstance(name, str) or not name.strip() or len(name) > 100:
            raise ValueError("component name must contain 1–100 characters")
        proposed[pid] = {
            "id": pid,
            "name": name.strip(),
            "material": _material(doc["material"]),
            "history": _history_definitions(dag),
            "body_id": body_id,
            "external": {"kind": kind, "source_id": source_id, "revision": revision,
                         "body_id": body_id, "linked": True},
        }
        if catalog is not None:
            proposed[pid]["external"]["catalog"] = _catalog.validate_reference(catalog)
            proposed[pid]["external"]["linked"] = False
        if existing is None:
            joint_id = _identifier(data.get("joint_id") or f"link_{pid}", "joint id")
            definition["parts"].append(
                {"id": pid, "local_from_joint": _joints.se3_to_list(_joints.pin.SE3.Identity())}
            )
            definition["joints"].append({
                "id": joint_id, "kind": "fixed", "parent": parent, "child": pid, "origin": origin,
                "axis": [0.0, 0.0, 1.0], "lower": None, "upper": None,
                "target": 0.0, "slide": 0.0, "slide_y": 0.0,
            })
        bodies = {**self.component_bodies, pid: body}
        candidate_authority = _kinematics.ScopedAssemblyAuthority(
            _kinematics.Assembly(self.assembly_authority.engine.name)
        )
        candidate_authority.replace_from(self.assembly_authority)
        assembly = self._build_assembly(definition, proposed, bodies, authority=candidate_authority)
        candidate = copy.copy(self)
        candidate.assembly_authority = candidate_authority
        candidate.assembly = assembly
        candidate.components = proposed
        candidate.component_bodies = bodies
        candidate.kinematics = (
            candidate_authority.adapter(self._KINEMATICS_SCOPE)
            if self._KINEMATICS_SCOPE in candidate_authority._scopes else None
        )
        candidate._measurement_cache = {}
        candidate._mark_document_modified()
        payload = candidate.payload()

        authority_state = self.assembly_authority.capture_state()
        previous = dict(self.__dict__)
        try:
            self.assembly_authority.replace_from(candidate_authority)
            assembly.bind_scoped_authority(self.assembly_authority, self._OWNER_SCOPE)
            self.components = proposed
            self.component_bodies = bodies
            self.assembly = assembly
            self.kinematics = (
                self.assembly_authority.adapter(self._KINEMATICS_SCOPE)
                if self._KINEMATICS_SCOPE in self.assembly_authority._scopes else None
            )
            self._measurement_cache = {}
            self._document_integrity_state = candidate._document_integrity_state
            self._validated_document_digest = candidate._validated_document_digest
        except Exception:
            self.assembly_authority.restore_state(authority_state)
            self.__dict__.clear()
            self.__dict__.update(previous)
            raise
        return payload

    @_session_locked
    @_authority_transaction
    def clear_assembly(self) -> dict:
        self.assembly = None
        self._legacy_assembly_state = None
        self.kinematics = None
        self.assembly_authority.replace_from(
            _kinematics.ScopedAssemblyAuthority(_kinematics.Assembly("Session"))
        )
        self.kinematic_components = {}
        self.components = {}
        self.component_bodies = {}
        self._compatibility_component_state = {}
        self._measurement_cache = {}
        self._mark_document_modified()
        return self.payload()

    @_session_locked
    @_authority_transaction
    def commit_component(self, name: str | None = None) -> dict:
        name = str(name or self.active_component or "Part1").strip()
        if not name or len(name) > 100:
            raise ValueError("component name must contain 1–100 characters")
        definitions = _history_definitions(self.dag)
        source = _fresh_dag(definitions, self.dag.active_body_id)
        source._next_id = max(source._next_id, self.dag._next_id)
        source.selection = copy.deepcopy(self.dag.selection)
        if source.body is None or source.body.kind != "solid":
            raise ValueError("commit_component needs a solid body")
        pid = _legacy_component_id(name)
        if pid in self.components:
            components = copy.deepcopy(self.components)
            previous = components[pid]
            components[pid] = {"id": pid, "name": name, "body_id": source.active_body_id,
                                "material": copy.deepcopy(previous.get("material", self.material)),
                                "history": _history_definitions(source)}
            bodies = dict(self.component_bodies)
            bodies[pid] = source.body
            definition = self.assembly.definition() if self.assembly else {
                "name": "Assembly", "root": pid, "parts": [], "joints": []}
            if not any(part.get("id") == pid for part in definition["parts"]):
                definition["parts"].append({"id": pid, "local_from_joint": _joints.se3_to_list(_joints.pin.SE3.Identity())})
            if definition.get("root") not in components:
                definition["root"] = pid
            assembly = self._build_assembly(definition, components, bodies)
            self.components, self.component_bodies, self.assembly = components, bodies, assembly
        else:
            component = {"id": pid, "name": name, "material": self.material}
            if self.assembly is not None:
                component.update({"parent": self.assembly.root, "kind": "fixed",
                                  "joint_id": "owner_" + hashlib.sha256(name.encode()).hexdigest()[:20]})
            self.capture_component(component)
        canonical = _fresh_dag(_history_definitions(source), source.active_body_id)
        if source._next_id != canonical._next_id or source.selection is not None:
            self._compatibility_component_state[pid] = {
                "next_id": source._next_id,
                "selection": copy.deepcopy(source.selection),
            }
        else:
            self._compatibility_component_state.pop(pid, None)
        self._legacy_component_histories[name] = {
            "name": name,
        }
        self.active_component = name
        self.compatibility_extension = {"version": 2}
        self._mark_document_modified()
        return self.payload()

    @_session_locked
    @_authority_transaction
    def new_component(self, name: str | None = None) -> dict:
        current_name = str(self.active_component or "Part1")
        next_name = str(name).strip() if name is not None else None
        if next_name is not None and (not next_name or len(next_name) > 100):
            raise ValueError("component name must contain 1–100 characters")
        if next_name is not None and next_name in self._legacy_component_histories and next_name != current_name:
            raise ValueError(f"component {next_name!r} already exists")
        if self.dag.body is not None and self.dag.order:
            self.commit_component(current_name)
        if next_name is None:
            next_name = f"Part{len(self._legacy_component_histories) + 1}"
        self.active_component = next_name
        self.dag = HistoryDAG()
        self.dag.reset()
        self.undo_stack, self.redo_stack = [], []
        self._surface_measurement = None
        self._measurement_cache = {}
        self.compatibility_extension = {"version": 2}
        self._mark_document_modified()
        return self.payload()

    @_session_locked
    @_authority_transaction
    def assemble_components(self, data: dict) -> dict:
        if type(data) is not dict or set(data) - {"action", "name", "root", "joints", "motion_links", "active_name"}:
            raise ValueError("assemble_components contains unsupported fields")
        components = copy.deepcopy(self.components)
        bodies = dict(self.component_bodies)
        histories = copy.deepcopy(self._legacy_component_histories)
        active = str(data.get("active_name") or self.active_component or "")
        if active and active not in histories and self.dag.body is not None:
            source = _fresh_dag(_history_definitions(self.dag), self.dag.active_body_id)
            if source.body is None or source.body.kind != "solid":
                raise ValueError("assemble_components needs a solid active body")
            pid = _legacy_component_id(active)
            components[pid] = {"id": pid, "name": active, "material": copy.deepcopy(self.material),
                               "history": _history_definitions(source)}
            bodies[pid] = source.body
            histories[active] = {"name": active}
        if len(components) < 2:
            raise ValueError("assemble needs at least two committed components")
        names_by_id = {component["name"]: pid for pid, component in components.items()}
        id_by_name = names_by_id
        names = list(names_by_id)
        raw_joints = data.get("joints")
        if not raw_joints:
            raw_joints = [{"id": f"j{i}", "kind": "revolute", "parent": names[i - 1], "child": child,
                           "origin": [10.0 * i, 5.0, 1.0], "axis": [0.0, 0.0, 1.0],
                           "lower": -90.0, "upper": 90.0}
                          for i, child in enumerate(names[1:], start=1)]
        joints = []
        for row in raw_joints:
            if type(row) is not dict:
                raise ValueError("assembly joint must be an object")
            row = copy.deepcopy(row)
            row["parent"] = id_by_name.get(row.get("parent"), row.get("parent"))
            row["child"] = id_by_name.get(row.get("child"), row.get("child"))
            joints.append(row)
        root_name = data.get("root") or names[0]
        root = id_by_name.get(root_name, root_name)
        specs = {pid: {"body": bodies[pid]} for pid in components}
        assembly = _joints.assembly_from_components(
            specs, joints, name=str(data.get("name") or "components"), root=root,
            motion_links=data.get("motion_links"),
        )
        assembly = self._bind_owner_assembly(assembly)
        self.components, self.component_bodies, self.assembly = components, bodies, assembly
        self._legacy_component_histories, self.active_component = histories, active or self.active_component
        self._legacy_assembly_state = None
        self.compatibility_extension = {"version": 2}
        self._mark_document_modified()
        return self.payload()

    @_session_locked
    def export_session(self) -> dict:
        if self.kinematics is not None or self.kinematic_components:
            raise DocumentError(
                "legacy_export_unsupported",
                "legacy session export cannot preserve native kinematics; use native document save",
            )
        try:
            data = self.dag.export_session()
        except HistoryReplayError as exc:
            raise DocumentError(
                "legacy_export_unsupported", f"{exc}; use native document save"
            ) from exc
        components = copy.deepcopy(self._legacy_component_histories)
        canonical_components = {}
        for pid, component in self.components.items():
            name = component.get("name", component["id"])
            if name in canonical_components:
                raise DocumentError("ambiguous_components", f"legacy export cannot map duplicate component name {name!r}")
            part = _fresh_dag(component["history"], component.get("body_id"))
            state = self._compatibility_component_state.get(pid)
            if state:
                part._next_id = max(part._next_id, state["next_id"])
                part.selection = copy.deepcopy(state["selection"])
            row = components.get(name, {"name": name})
            try:
                row["history"] = part.export_session()
            except HistoryReplayError as exc:
                raise DocumentError(
                    "legacy_export_unsupported", f"{exc}; use native document save"
                ) from exc
            row["volume"] = float(part.body.volume()) if part.body else 0.0
            canonical_components[name] = row
        components.update(canonical_components)
        data["components"] = components
        data["active_component"] = self.active_component
        data["assembly"] = copy.deepcopy(self._legacy_assembly_state)
        if self.assembly is not None:
            snap = self.assembly.snapshot()
            data["assembly"] = {
                "demo": snap.get("name"),
                "joints": [{key: copy.deepcopy(row.get(key)) for key in
                            ("id", "target", "slide", "slide_y", "lower", "upper")}
                           for row in snap.get("joints") or []],
                "motion_links": copy.deepcopy(self.assembly.motion_links),
            }
            if self.assembly.name not in _joints.ALL_DEMOS and self.components:
                data["assembly"].update({"definition_version": 1, "definition": self.assembly.definition()})
        return data

    @_session_locked
    def import_session(self, data: dict) -> dict:
        allowed = {"format", "version", "history", "parameters", "selection", "next_id",
                   "components", "active_component", "assembly"}
        if (type(data) is not dict or data.get("format") != "3d_modeling_tool.session"
                or type(data.get("version")) is not int or data["version"] != 1):
            raise DocumentError("invalid_session", "unsupported session format or version")
        if set(data) - allowed:
            raise DocumentError("unsupported_fields", "session contains unsupported fields")
        candidate = HistoryDAG()
        try:
            candidate.load_session({key: copy.deepcopy(data[key]) for key in
                                    ("format", "version", "history", "parameters", "selection", "next_id")
                                    if key in data})
        except Exception as exc:
            raise DocumentError("invalid_session", str(exc)) from exc
        raw_components = data.get("components", {})
        if type(raw_components) is not dict or len(raw_components) > MAX_COMPONENTS:
            raise DocumentError("invalid_session", "session components must be a bounded object")
        components = {}
        for name, row in raw_components.items():
            if type(row) is not dict or set(row) - {"name", "history", "volume"} or not {"name", "history"} <= set(row):
                raise DocumentError("invalid_session", f"component {name!r} has an invalid shape")
            if type(name) is not str or row["name"] != name or type(row["history"]) is not dict:
                raise DocumentError("invalid_session", f"component {name!r} has an invalid name or history")
            part = HistoryDAG()
            try:
                part.load_session(row["history"])
            except Exception as exc:
                raise DocumentError("invalid_session", f"component {name!r}: {exc}") from exc
            components[name] = {"name": name, "history": part.export_session(),
                                "volume": part.body.volume() if part.body else 0.0}
        active = data.get("active_component")
        if active is not None and (type(active) is not str or not active.strip() or len(active) > 100):
            raise DocumentError("invalid_session", "active_component must be a non-empty component name")
        core_components = {}
        core_bodies = {}
        component_state = {}
        for name, row in components.items():
            part = HistoryDAG()
            part.load_session(row["history"])
            if part.body is not None and part.body.kind == "solid":
                pid = _legacy_component_id(name)
                history = _history_definitions(part)
                core_components[pid] = {"id": pid, "name": name, "material": copy.deepcopy(self.material),
                                        "history": history, "body_id": part.active_body_id}
                core_bodies[pid] = part.body
                reconstructed = _fresh_dag(history, part.active_body_id)
                if part._next_id != reconstructed._next_id or part.selection is not None:
                    component_state[pid] = {
                        "next_id": part._next_id,
                        "selection": copy.deepcopy(part.selection),
                    }
        candidate_authority = _kinematics.ScopedAssemblyAuthority(
            _kinematics.Assembly("Session")
        )
        assembly_state = data.get("assembly")
        assembly = None
        use_core_components = False
        if assembly_state is not None:
            required = {"demo", "joints", "motion_links"}
            allowed_assembly = required | {"definition_version", "definition"}
            if (type(assembly_state) is not dict or not required <= set(assembly_state)
                    or set(assembly_state) - allowed_assembly or type(assembly_state["joints"]) is not list
                    or type(assembly_state["motion_links"]) is not list):
                raise DocumentError("invalid_session", "assembly state has an invalid shape")
            version = assembly_state.get("definition_version")
            if version is not None:
                if type(version) is not int or version != 1 or type(assembly_state.get("definition")) is not dict:
                    raise DocumentError("invalid_session", "assembly definition has an unsupported version or shape")
                try:
                    assembly = self._build_assembly(
                        assembly_state["definition"], core_components, core_bodies,
                        authority=candidate_authority,
                    )
                    definition_links = assembly_state["definition"].get("motion_links")
                    if definition_links is not None and definition_links != assembly_state["motion_links"]:
                        raise ValueError("motion links disagree with the assembly definition")
                    if definition_links is None:
                        for link in assembly_state["motion_links"]:
                            if type(link) is not dict or set(link) - {"driver", "driven", "ratio", "offset"}:
                                raise ValueError("motion link state is invalid")
                            assembly.add_motion_link(link.get("driver"), link.get("driven"),
                                                     ratio=link.get("ratio", 1.0), offset=link.get("offset", 0.0))
                except Exception as exc:
                    raise DocumentError("invalid_session", f"assembly definition is invalid: {exc}") from exc
                use_core_components = True
            else:
                demo = assembly_state["demo"]
                if type(demo) is not str or demo not in _joints.ALL_DEMOS:
                    raise DocumentError("invalid_session", "assembly references an unsupported demo or lacks a definition")
                assembly = _joints.demo(demo)
                assembly.motion_links = []
                for row in assembly_state["joints"]:
                    if type(row) is not dict or set(row) - {"id", "target", "slide", "slide_y", "lower", "upper"} or row.get("id") not in assembly.joints:
                        raise DocumentError("invalid_session", "assembly joint state is invalid")
                    jid = row["id"]
                    if row.get("lower") is not None or row.get("upper") is not None:
                        assembly.set_limits(jid, lower=row.get("lower"), upper=row.get("upper"))
                    supported = {
                        "planar": {"slide", "slide_y"},
                        "cylindrical": {"slide"},
                        "pin_slot": {"slide"},
                    }.get(assembly.joints[jid].kind, set())
                    extra = {}
                    for key in ("slide", "slide_y"):
                        value = row.get(key)
                        if value is None:
                            continue
                        if key in supported:
                            extra[key] = value
                        elif value != 0:
                            raise DocumentError("invalid_session", f"joint {jid!r} has unsupported {key} state")
                    target = row.get("target")
                    if target is not None:
                        if assembly.joints[jid].kind == "spherical" and isinstance(target, (list, tuple)):
                            assembly.set_q(jid, rpy=list(target), **extra)
                        else:
                            assembly.set_q(jid, target, **extra)
                    elif extra:
                        assembly.set_q(jid, None, **extra)
                for link in assembly_state["motion_links"]:
                    if type(link) is not dict or set(link) - {"driver", "driven", "ratio", "offset"}:
                        raise DocumentError("invalid_session", "motion link state is invalid")
                    assembly.add_motion_link(link.get("driver"), link.get("driven"),
                                             ratio=link.get("ratio", 1.0), offset=link.get("offset", 0.0))
                if not core_components:
                    core_components, core_bodies = self._demo_components(demo)
        if assembly is not None:
            assembly = self._bind_owner_assembly(assembly, candidate_authority)
        authority = self.assembly_authority
        authority_state = authority.capture_state()
        previous = dict(self.__dict__)
        try:
            authority.replace_from(candidate_authority)
            if assembly is not None:
                assembly.bind_scoped_authority(authority, self._OWNER_SCOPE)
            self.dag, self.assembly = candidate, assembly
            self.components = core_components
            self.component_bodies = core_bodies
            self._legacy_component_histories, self.active_component = components, active
            self._compatibility_component_state = component_state
            self._legacy_assembly_state = copy.deepcopy(assembly_state)
            self.kinematics, self.kinematic_components = None, {}
            self.undo_stack, self.redo_stack = [], []
            self._surface_measurement, self._measurement_cache = None, {}
            self.compatibility_extension = {"version": 3 if component_state else 2}
            self._mark_document_modified()
            return self.payload()
        except Exception:
            authority.restore_state(authority_state)
            self.__dict__.clear()
            self.__dict__.update(previous)
            raise

    @_session_locked
    def save_session(self, path: str | Path | None = None) -> dict:
        base = self.document_backup_path.parent / "sessions"
        dest = Path(path) if path else base / "session.json"
        if not dest.is_absolute():
            dest = base / dest
        encoded = json.dumps(self.export_session(), ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
        dest.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=f".{dest.name}.", delete=False) as target:
                temporary = Path(target.name)
                target.write(encoded)
                target.flush()
                os.fsync(target.fileno())
            os.replace(temporary, dest)
        except Exception:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
            raise
        result = self.payload()
        result.update({"session_path": str(dest), "session_saved": True})
        return result

    @_session_locked
    def open_session(self, path: str | Path | None = None, data: dict | None = None) -> dict:
        if data is None:
            base = self.document_backup_path.parent / "sessions"
            source = Path(path) if path else base / "session.json"
            if not source.is_absolute():
                source = base / source
            data = json.loads(source.read_text(encoding="utf-8"), object_pairs_hook=_unique_json_object)
        result = self.import_session(data)
        result["session_opened"] = True
        return result

    @_session_locked
    def _document_bytes(self, *, include_replay: bool = False) -> tuple[dict, bytes]:
        undo_redo = {
            "version": 1,
            "undo": copy.deepcopy(self.undo_stack),
            "redo": copy.deepcopy(self.redo_stack),
        }
        document = {
            "format": DOCUMENT_FORMAT,
            "name": self.document_name,
            "units": "mm",
            "material": copy.deepcopy(self.material),
            "history": _history_definitions(self.dag),
            "components": [copy.deepcopy(component) for component in self.components.values()],
            "assembly": self.assembly.definition() if self.assembly and (self.components or self.compatibility_extension is None) else None,
            "undo_redo": undo_redo,
        }
        if self.compatibility_extension is not None:
            component_state = {
                pid: copy.deepcopy(state)
                for pid, state in self._compatibility_component_state.items()
                if pid in self.components
            }
            document["compatibility"] = {
                "version": 3 if component_state else 2,
                "next_id": self.dag._next_id,
                "selection": copy.deepcopy(self.dag.selection),
                "active_component": self.active_component,
            }
            if component_state:
                document["compatibility"]["components"] = component_state
        if self._persist_active_body_selection:
            document["active_body_id"] = self.dag.active_body_id
        if self.kinematics is not None:
            document["kinematics"] = self._kinematic_definition()
        if self.link_source_id is not None:
            document["link_source_id"] = self.link_source_id
        if include_replay:
            artifact = _hist._replay_cache.embed(self.dag)
            if artifact is not None:
                document["replay_artifact"] = artifact
        try:
            return _encode_document(document)
        except DocumentError as exc:
            if exc.code != "document_too_large" or document.pop("replay_artifact", None) is None:
                raise
            return _encode_document(document)

    @_session_locked
    def save_document(self, *, include_replay: bool = False) -> dict:
        _, encoded = self._document_bytes(include_replay=include_replay)
        return json.loads(encoded.decode("utf-8"), object_pairs_hook=_unique_json_object)

    @_session_locked
    def save_document_to_backup(self) -> bytes:
        _, encoded = self._document_bytes(include_replay=True)
        document = _parse_document_bytes(encoded)
        _validate_document_envelope(document)
        _validate_document_shapes(document)
        digest = document["integrity"]["digest"]
        if digest != self._validated_document_digest:
            try:
                validator = Session(document_backup_path=self.document_backup_path)
                validation_document = dict(document)
                validation_document.pop("replay_artifact", None)
                validator.load_document(validation_document)
            except DocumentError:
                raise
            except Exception as exc:
                raise DocumentError(
                    "invalid_document", "active document cannot be replayed for backup"
                ) from exc
        try:
            _atomic_write_bytes(self.document_backup_path, encoded)
        except OSError as exc:
            raise DocumentError("backup_write_failed", "the last-saved backup could not be written") from exc
        self._validated_document_digest = digest
        self._set_document_integrity_state(
            "saved", DOCUMENT_VERSION, document["integrity"]["digest"]
        )
        return encoded

    def _read_backup_bytes(self) -> bytes:
        try:
            with self.document_backup_path.open("rb") as source:
                raw = source.read(MAX_DOCUMENT_BYTES + 1)
        except FileNotFoundError as exc:
            raise DocumentError("backup_missing", "no last-saved backup is available") from exc
        except OSError as exc:
            raise DocumentError("backup_corrupt", "the last-saved backup could not be read") from exc
        if len(raw) > MAX_DOCUMENT_BYTES:
            raise DocumentError("backup_corrupt", "the last-saved backup exceeds the document size limit")
        return raw

    @_session_locked
    def backup_metadata(self) -> dict:
        try:
            document = _parse_document_bytes(self._read_backup_bytes())
            _, digest = _validate_document_envelope(document)
            _validate_document_shapes(document)
        except DocumentError as exc:
            return {
                "available": False,
                "name": None,
                "feature_count": 0,
                "checksum": None,
                "code": "backup_missing" if exc.code == "backup_missing" else "backup_corrupt",
            }
        history = document["history"]
        return {
            "available": True,
            "name": document.get("name"),
            "feature_count": 0 if history and history[0]["op"] == "direct_model" else len(history),
            "checksum": digest,
        }

    @_session_locked
    def recover_document(self) -> dict:
        try:
            document = _parse_document_bytes(self._read_backup_bytes())
            return self.load_document(document, recovered=True)
        except DocumentError as exc:
            if exc.code == "backup_missing":
                raise
            raise DocumentError("backup_corrupt", "the last-saved backup is invalid and was not recovered") from exc
        except Exception as exc:
            raise DocumentError("backup_corrupt", "the last-saved backup is invalid and was not recovered") from exc

    @_session_locked
    def open_step(self, raw_step: bytes) -> dict:
        safe = self.dag.safe
        try:
            breps = safe.import_step_breps(raw_step)
            history = []
            for index, brep in enumerate(breps, start=1):
                node_id = f"n{index}"
                history.append(
                    {
                        "id": node_id,
                        "op": "import_step",
                        "params": {"brep": brep, "units": "mm", "new_body": True},
                        "query": None,
                        "parents": [] if index == 1 else [f"n{index - 1}"],
                    }
                )
            document, _ = _encode_document_v2(
                {
                    "format": DOCUMENT_FORMAT,
                    "name": "Imported STEP",
                    "units": "mm",
                    "material": dict(DEFAULT_MATERIAL),
                    "history": history,
                    "components": [],
                    "assembly": None,
                    "undo_redo": {"version": 1, "undo": [], "redo": []},
                }
            )
            self.load_document(document)
            self._mark_document_modified()
            return self.payload()
        except StepError:
            raise
        except safe.StepImportError as exc:
            message = str(exc)
            too_large = "limit" in message or "exceed" in message
            raise StepError(
                "step_too_large" if too_large else "invalid_step",
                message,
                413 if too_large else 400,
            ) from exc
        except DocumentError as exc:
            too_large = exc.code == "document_too_large"
            raise StepError(
                "step_too_large" if too_large else "invalid_step",
                str(exc),
                413 if too_large else 400,
            ) from exc
        except Exception as exc:
            raise StepError("invalid_step", f"STEP import failed: {exc}") from exc

    @_session_locked
    def export_step(self, scope: str = "active") -> bytes:
        if scope not in ("active", "all"):
            raise StepError("invalid_step_scope", "STEP export scope must be active or all")
        if scope == "active":
            active = self.dag.bodies.get(self.dag.active_body_id)
            bodies = [active] if active is not None else []
        else:
            bodies = list(self.dag.bodies.values())
        try:
            return self.dag.safe.export_step_bytes(bodies)
        except self.dag.safe.StepExportError as exc:
            raise StepError("step_export_failed", str(exc)) from exc

    @_session_locked
    def open_exchange(self, filename: str, source: bytes) -> dict:
        name = Path(filename).name.strip()
        suffix = Path(name).suffix.lower().lstrip(".")
        candidate = HistoryDAG()
        if not 1 <= len(name) <= 120 or not 0 < len(source) <= candidate.safe.MAX_EXCHANGE_BYTES:
            raise DocumentError("invalid_exchange", "invalid exchange filename or size")
        try:
            if suffix in {"dxf", "dwg"}:
                candidate.add("sketch", _dxf_sketch(
                    _exchange.convert_dwg(source, "DXF") if suffix == "dwg" else source
                ))
            elif suffix in candidate.safe.EXCHANGE_BODY_FORMATS:
                candidate.add("import_solid", {
                    "format": suffix, "source": base64.b64encode(source).decode("ascii"),
                })
            else:
                raise ValueError("unsupported exchange format")
        except Exception as exc:
            raise DocumentError("invalid_exchange", f"{suffix.upper()} import rejected: {exc}") from exc
        document, _ = _encode_document_v2({
            "format": DOCUMENT_FORMAT,
            "name": name,
            "units": "mm",
            "material": dict(DEFAULT_MATERIAL),
            "history": _history_definitions(candidate),
            "components": [],
            "assembly": None,
            "undo_redo": {"version": 1, "undo": [], "redo": []},
        })
        return self.load_document(document)

    @_session_locked
    def load_document(self, document: dict, recovered: bool = False) -> dict:
        version, source_digest = _validate_document_envelope(document)
        _validate_document_shapes(document)
        source_id = _link_source_id(document["link_source_id"]) if "link_source_id" in document else None
        if document.get("units") != "mm":
            raise DocumentError("invalid_document", "document units must be mm")
        name = document.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 120:
            raise ValueError("document name must contain 1–120 characters")
        material = _material(document.get("material"))
        history = document.get("history")
        undo_stack, redo_stack = _validated_undo_redo(document)
        candidate_dag = _fresh_dag(history, replay_artifact=document.get("replay_artifact"))
        has_active_body_id = "active_body_id" in document
        if has_active_body_id:
            active_body_id = document["active_body_id"]
            if active_body_id is None:
                if candidate_dag.bodies:
                    raise DocumentError(
                        "invalid_document", "active_body_id cannot be null when solid bodies exist"
                    )
            elif type(active_body_id) is not str or active_body_id not in candidate_dag.bodies:
                raise DocumentError(
                    "invalid_document", f"active_body_id references unknown body {active_body_id!r}"
                )
            else:
                candidate_dag.select_body(active_body_id)
        raw_components = document.get("components")
        if not isinstance(raw_components, list) or len(raw_components) > MAX_COMPONENTS:
            raise ValueError(f"components must be a list of at most {MAX_COMPONENTS} items")
        candidate_components = {}
        candidate_bodies = {}
        for raw in raw_components:
            if not isinstance(raw, dict):
                raise ValueError("component snapshot must be an object")
            pid = _identifier(raw.get("id"), "component id")
            if pid in candidate_components:
                raise ValueError(f"duplicate component id {pid!r}")
            part_name = raw.get("name")
            if not isinstance(part_name, str) or not part_name.strip() or len(part_name) > 100:
                raise ValueError(f"component {pid!r} name must contain 1–100 characters")
            component_material = _material(raw.get("material"))
            try:
                part_dag = _fresh_dag(raw.get("history"), raw.get("body_id"))
            except HistoryReplayError as exc:
                raise DocumentError("invalid_document", f"component {pid!r} is invalid: {exc}") from exc
            if part_dag.body is None:
                raise ValueError(f"component {pid!r} history does not produce a solid")
            component = {
                "id": pid,
                "name": part_name.strip(),
                "material": component_material,
                "history": _history_definitions(part_dag),
            }
            if "body_id" in raw:
                component["body_id"] = raw["body_id"]
            if "external" in raw:
                component["external"] = _external_reference(raw["external"])
                if component["external"]["linked"] and component["external"]["source_id"] == source_id:
                    raise ValueError("a document cannot link to itself")
            candidate_components[pid] = component
            candidate_bodies[pid] = part_dag.body
        candidate_authority = _kinematics.ScopedAssemblyAuthority(
            _kinematics.Assembly("Session")
        )
        raw_assembly = document.get("assembly")
        if raw_assembly is None:
            candidate_assembly = None
        else:
            candidate_assembly = self._build_assembly(
                raw_assembly, candidate_components, candidate_bodies,
                authority=candidate_authority,
            )
        candidate_kinematics, candidate_kinematic_components = self._build_kinematics(
            document.get("kinematics"), authority=candidate_authority
        )

        compatibility_metadata = None
        component_metadata = {}
        if "compatibility" in document:
            extension = document["compatibility"]
            if extension["version"] == 1:
                owner_session = extension["session"]
                compatibility_session = Session()
                compatibility_session.import_session(owner_session)
                owner_root = compatibility_session.dag.export_session()
                native_root = candidate_dag.export_session()
                owner_components = {
                    component["name"]: component["history"]
                    for component in compatibility_session.components.values()
                }
                native_components = {
                    component["name"]: component["history"]
                    for component in candidate_components.values()
                }
                owner_assembly = compatibility_session.assembly.definition() if compatibility_session.assembly else None
                native_assembly = candidate_assembly.definition() if candidate_assembly else None
                if (
                    owner_root["history"] != native_root["history"]
                    or owner_root["parameters"] != native_root["parameters"]
                    or owner_components != native_components
                    or owner_assembly != native_assembly
                ):
                    raise DocumentError(
                        "invalid_document",
                        "compatibility session disagrees with canonical history, components, or assembly",
                    )
                compatibility_metadata = {
                    "next_id": compatibility_session.dag._next_id,
                    "selection": copy.deepcopy(compatibility_session.dag.selection),
                    "active_component": compatibility_session.active_component,
                }
                component_metadata = copy.deepcopy(compatibility_session._compatibility_component_state)
            else:
                compatibility_metadata = extension
                if extension["version"] == 3:
                    component_metadata = copy.deepcopy(extension["components"])
            next_id = compatibility_metadata["next_id"]
            if next_id < candidate_dag._next_id:
                raise DocumentError("invalid_document", "compatibility next_id precedes a canonical history ID")
            active_component = compatibility_metadata["active_component"]
            selection = compatibility_metadata["selection"]
            if selection is not None:
                allowed_selection = {"kind", "id", "body_id", "point", "surface", "internal"}
                if type(selection) is not dict or set(selection) - allowed_selection:
                    raise DocumentError("invalid_document", "compatibility selection has an invalid shape")
                kind, ident = selection.get("kind"), selection.get("id")
                if type(kind) is not str:
                    raise DocumentError("invalid_document", "compatibility selection kind is invalid")
                if ("point" in selection and
                        (kind != "face" or type(selection["point"]) is not list or len(selection["point"]) != 3
                         or any(type(value) not in (int, float) or not math.isfinite(value)
                                for value in selection["point"]))):
                    raise DocumentError("invalid_document", "compatibility selection point is invalid")
                if "surface" in selection and (kind != "face" or type(selection["surface"]) is not dict):
                    raise DocumentError("invalid_document", "compatibility selection surface is invalid")
                if "internal" in selection and (kind != "face" or type(selection["internal"]) is not bool):
                    raise DocumentError("invalid_document", "compatibility selection internal flag is invalid")
                if "body_id" in selection and (kind != "face" or type(selection["body_id"]) is not str):
                    raise DocumentError("invalid_document", "compatibility selection body_id is invalid")
                if kind in {"face", "edge", "vertex"}:
                    body_id = selection.get("body_id", candidate_dag.active_body_id)
                    body_mesh = candidate_dag.body_meshes.get(body_id, {})
                    collection = {"face": "face_surfaces", "edge": "edge_frames", "vertex": "vertices"}[kind]
                    rows = body_mesh.get(collection) or []
                    if (type(ident) is not int or ident < 0 or ident >= len(rows)
                            or body_id != candidate_dag.active_body_id):
                        raise DocumentError("invalid_document", "compatibility selection references an unavailable entity")
                elif kind in {"body", "feature"}:
                    known = candidate_dag.bodies if kind == "body" else candidate_dag.nodes
                    if type(ident) is not str or ident not in known:
                        raise DocumentError("invalid_document", "compatibility selection references an unavailable ID")
                elif kind == "mesh_body":
                    if type(ident) is not str or ident not in candidate_dag.mesh_bodies:
                        raise DocumentError("invalid_document", "compatibility selection references an unavailable mesh body")
                else:
                    raise DocumentError("invalid_document", "compatibility selection kind is unsupported")
            candidate_dag._next_id = next_id
            candidate_dag.selection = copy.deepcopy(selection)
            for pid, state in component_metadata.items():
                if pid not in candidate_components:
                    raise DocumentError("invalid_document", "compatibility metadata references an unknown component")
                component = candidate_components[pid]
                part = _fresh_dag(component["history"], component.get("body_id"))
                if state["next_id"] < part._next_id:
                    raise DocumentError("invalid_document", "component compatibility next_id precedes a canonical history ID")
                owner_state = part.export_session()
                owner_state["next_id"] = state["next_id"]
                owner_state["selection"] = copy.deepcopy(state["selection"])
                try:
                    HistoryDAG().load_session(owner_state)
                except Exception as exc:
                    raise DocumentError("invalid_document", f"component compatibility state is invalid: {exc}") from exc

        normalized_document = {
            "format": DOCUMENT_FORMAT,
            "version": version,
            "name": name.strip(),
            "units": "mm",
            "material": material,
            "history": _history_definitions(candidate_dag),
            "components": [copy.deepcopy(component) for component in candidate_components.values()],
            "assembly": candidate_assembly.definition() if candidate_assembly else None,
            "undo_redo": {
                "version": 1,
                "undo": copy.deepcopy(undo_stack),
                "redo": copy.deepcopy(redo_stack),
            },
        }
        if has_active_body_id:
            normalized_document["active_body_id"] = document["active_body_id"]
        if "kinematics" in document:
            if candidate_kinematics is None:
                raise DocumentError("invalid_document", "kinematics must be an object")
            normalized_document["kinematics"] = {
                "sources": list(candidate_kinematic_components.values()),
                "assembly": candidate_kinematics.definition(),
            }
        if source_id is not None:
            normalized_document["link_source_id"] = source_id
        if "compatibility" in document:
            normalized_document["compatibility"] = copy.deepcopy(document["compatibility"])
        if _document_content_digest(normalized_document) != source_digest:
            raise DocumentError(
                "unsupported_fields",
                "document contains persisted fields that cannot be preserved by this version",
            )
        current_document, _ = _encode_document(normalized_document)

        previous = dict(self.__dict__)
        proposed = copy.copy(self)
        proposed.document_name = name.strip()
        proposed.link_source_id = source_id
        proposed.material = material
        proposed.dag = candidate_dag
        proposed._persist_active_body_selection = has_active_body_id
        proposed.undo_stack = undo_stack
        proposed.redo_stack = redo_stack
        proposed.components = candidate_components
        proposed.component_bodies = candidate_bodies
        proposed.assembly = candidate_assembly
        proposed.assembly_authority = candidate_authority
        proposed.compatibility_extension = (
            {"version": 3 if component_metadata else 2} if compatibility_metadata is not None else None
        )
        proposed._compatibility_component_state = component_metadata
        proposed._legacy_component_histories = {}
        proposed.active_component = compatibility_metadata["active_component"] if compatibility_metadata else None
        proposed._legacy_assembly_state = None
        proposed.kinematics = candidate_kinematics
        proposed.kinematic_components = candidate_kinematic_components
        proposed._surface_measurement = None
        proposed._measurement_cache = {}
        proposed._validated_document_digest = current_document["integrity"]["digest"]
        if recovered:
            state = "recovered"
        elif version < DOCUMENT_VERSION:
            state = "migrated"
        else:
            state = "verified"
        proposed._set_document_integrity_state(
            state, version, current_document["integrity"]["digest"]
        )
        unverified = bool(getattr(candidate_dag, "_restored_from_embed", False))
        proposed._geometry_verification = {
            "status": "unverified" if unverified else "verified",
            "revision": self._geometry_verification["revision"] + 1,
            "notice_key": "geometry_verifying" if unverified else "geometry_replayed" if document.get("replay_artifact") else None,
        }
        if not unverified:
            proposed._measurement_cache = {
                id(candidate_dag.bodies[bid]): value
                for bid, value in _hist._replay_cache.restore_measurements(candidate_dag).items()
            }
        payload = proposed.payload()
        if not unverified:
            _hist._replay_cache.store_measurements(candidate_dag, {
                bid: proposed._measurement_cache.get(id(body)) for bid, body in candidate_dag.bodies.items()
            })
        authority = self.assembly_authority
        authority_state = authority.capture_state()
        try:
            authority.replace_from(candidate_authority)
            if candidate_assembly is not None:
                candidate_assembly.bind_scoped_authority(authority, self._OWNER_SCOPE)
            proposed.assembly_authority = authority
            proposed.assembly = candidate_assembly
            proposed.kinematics = (
                authority.adapter(self._KINEMATICS_SCOPE)
                if candidate_kinematics is not None else None
            )
            self.__dict__.update(proposed.__dict__)
            self._verification_event.clear() if unverified else self._verification_event.set()
            if unverified:
                self._start_geometry_verification(previous, authority_state)
        except Exception:
            authority.restore_state(authority_state)
            self.__dict__.clear()
            self.__dict__.update(previous)
            raise
        return payload

    def _measure_part(self, body, material: dict) -> dict:
        return self._material_properties(self._measure_body(body), material)

    @staticmethod
    def _material_properties(measurement: dict, material: dict) -> dict:
        if not measurement.get("available"):
            return {"available": False, "exact": False, "accuracy": measurement.get("accuracy", "unavailable"),
                    "reason": measurement.get("reason", "measurement unavailable")}
        volume = float(measurement["volume_mm3"])
        density = float(material["density_kg_m3"]) / 1_000_000_000.0
        mass = volume * density
        if not math.isfinite(mass) or mass <= 0:
            return {"available": False, "reason": "computed mass is not finite and positive"}
        return {
            "available": True,
            "exact": measurement.get("exact", True), "accuracy": measurement.get("accuracy", "exact"),
            "volume_mm3": volume,
            "centroid_mm": list(measurement["centroid_mm"]),
            "inertia_mm5": copy.deepcopy(measurement.get("inertia_mm5")),
            "inertia_kg_mm2": [[value * density for value in row] for row in measurement["inertia_mm5"]] if measurement.get("inertia_mm5") else None,
            "mass_kg": mass,
            "material": copy.deepcopy(material),
            "backend": measurement.get("backend"),
        }

    def _measure_body(self, body) -> dict:
        key = id(body)
        if key not in self._measurement_cache:
            self._measurement_cache[key] = self.dag.safe.measure_solid(body)
        return self._measurement_cache[key]

    def _physical_payload(self) -> dict:
        material = self.dag.active_aspects().get("material", self.material)
        surface = self._measure_part(self.dag.body, material) if self.dag.body is not None else {
            "available": False, "exact": False, "accuracy": "unavailable", "reason": "no modeled solid"}
        if self.dag.body is not None and self.dag.body.kind != "solid":
            surface = self._measure_body(self.dag.body)
        model = self._material_properties(self.dag.safe.sum_mass_properties([
            self._measure_body(body) for body in self.dag.bodies.values() if body.kind == "solid"
        ]), material)
        model["method"] = "additive live-body volumes; no overlap subtraction"
        if self.assembly is None:
            assembly_result = {"available": False, "reason": "no assembly"}
        else:
            records = []
            weighted = [0.0, 0.0, 0.0]
            total_mass = 0.0
            total_volume = 0.0
            reason = None
            for pid, part in self.assembly.parts.items():
                component = self.components.get(pid)
                body = self.component_bodies.get(pid)
                if component is None or body is None:
                    record = {"id": pid, "available": False, "reason": "component source is unavailable"}
                else:
                    record = self._measure_part(body, component["material"])
                    record.update({"id": pid, "name": component["name"]})
                    if record["available"]:
                        matrix = _joints.se3_to_list(part.xform)
                        local = record["centroid_mm"]
                        world = [
                            sum(matrix[row][column] * local[column] for column in range(3))
                            + matrix[row][3]
                            for row in range(3)
                        ]
                        if not all(math.isfinite(value) for value in world):
                            record["available"] = False
                            record["reason"] = "transformed component centroid is not finite"
                            reason = record["reason"]
                        else:
                            record["centroid_world_mm"] = world
                            mass = record["mass_kg"]
                            total_mass += mass
                            total_volume += record["volume_mm3"]
                            for axis in range(3):
                                weighted[axis] += world[axis] * mass
                    else:
                        reason = record.get("reason")
                if not record.get("available") and reason is None:
                    reason = record.get("reason")
                records.append(record)
            finite_totals = (
                math.isfinite(total_mass)
                and math.isfinite(total_volume)
                and all(math.isfinite(value) for value in weighted)
            )
            if not finite_totals and reason is None:
                reason = "assembly mass properties are not finite"
            available = reason is None and total_mass > 0 and finite_totals
            assembly_result = {
                "available": available,
                "components": records,
                "units": {"mass": "kg", "length": "mm", "volume": "mm³"},
                "volume_mm3": total_volume if available else None,
                "mass_kg": total_mass if available else None,
                "centroid_mm": [value / total_mass for value in weighted] if available else None,
                "reason": reason if not available else None,
                "method": "additive component volumes; no overlap subtraction or dynamics",
            }
            if not available and reason is None:
                assembly_result["reason"] = "assembly mass is unavailable"
        return {"units": {"mass": "kg", "length": "mm", "volume": "mm³", "inertia": "kg·mm²", "geometric_inertia": "mm⁵"},
                "part": surface, "model": model, "assembly": assembly_result}

    @_session_locked
    def mcp_snapshot(self) -> dict:
        mesh = self.dag.mesh or _hist.empty_mesh()
        history = self.dag.timeline()
        for node in history:
            if node["op"] == "mesh_insert":
                params = node["params"]
                params["vertex_count"] = len(params.pop("vertices"))
                params["triangle_count"] = len(params.pop("triangles"))
        assembly_snapshot = None
        if self.assembly is not None:
            joints = []
            for jid in self.assembly.order:
                joint = self.assembly.joints[jid]
                q = []
                if joint.q_index is not None:
                    q = [
                        float(value)
                        for value in self.assembly.q[joint.q_index : joint.q_index + joint.nq]
                    ]
                joints.append(
                    {
                        "id": joint.id,
                        "kind": joint.kind,
                        "fusion": _joints.FUSION_NAME[joint.kind],
                        "parent": joint.parent,
                        "child": joint.child,
                        "origin": list(joint.origin),
                        "axis": list(joint.axis),
                        "lower": joint.lower,
                        "upper": joint.upper,
                        "target": copy.deepcopy(joint.target),
                        "slide": float(joint.slide_target),
                        "slide_y": float(joint.slide_y_target),
                        "configuration": q,
                    }
                )
            assembly_snapshot = {
                "name": self.assembly.name,
                "root": self.assembly.root,
                "grounded_root": self.assembly.root,
                "open_chain": True,
                "solver": self.assembly.backend,
                "configuration": [float(value) for value in self.assembly.q],
                "parts": [
                    {
                        "id": pid,
                        "pose_matrix": _joints.se3_to_list(part.xform),
                    }
                    for pid, part in self.assembly.parts.items()
                ],
                "joints": joints,
            }
        return {
            "document": {
                "name": self.document_name,
                "units": "mm",
                "material": copy.deepcopy(self.material),
                "components": [
                    {
                        "id": component["id"],
                        "name": component["name"],
                        "material": copy.deepcopy(component["material"]),
                    }
                    for component in self.components.values()
                ],
            },
            "model": {
                "has_solid": self.dag.body is not None,
                "modeling_mode": self.dag.modeling_mode,
                "backend": mesh.get("backend", "none"),
                "faces": mesh.get("faces", 0),
                "manifold": mesh.get("manifold", False),
                "bbox": copy.deepcopy(mesh.get("bbox")),
            },
            "history": history,
            "mesh_bodies": {
                body_id: {
                    "id": body_id,
                    "source_name": body["source_name"],
                    "source_format": body["source_format"],
                    "selected_units": body["selected_units"],
                    "source_units": body["source_units"],
                    "vertex_count": len(body["vertices"]),
                    "triangle_count": len(body["triangles"]),
                    "bbox": _hist._mesh_import._bbox(body["vertices"]),
                    "topology_warnings": copy.deepcopy(body["topology_warnings"]),
                    **_mesh_measurement_payload(body),
                }
                for body_id, body in self.dag.mesh_bodies.items()
            },
            "selection": copy.deepcopy(self.dag.selection),
            "work_features": {
                "plane": copy.deepcopy(self.dag.plane),
                "axis": copy.deepcopy(self.dag.axis),
                "point": copy.deepcopy(self.dag.point),
                "works": copy.deepcopy(self.dag.works.as_dict()),
            },
            "physical": self._physical_payload(),
            "assembly": assembly_snapshot,
        }

    @_session_locked
    def analyze(self, op, params):
        return self.dag.safe.native_analyze(op, params, self.dag.bodies, self.dag.body_meshes, self.dag.active_body_id)

    @_session_locked
    def form_action(self, data: dict) -> dict:
        return self._run_modeling_command(lambda: self._form_action(data))

    def _form_reference_params(self, op: str, params: dict) -> dict:
        params = copy.deepcopy(params)

        def sketch(source_id):
            node = self.dag.nodes.get(source_id) if isinstance(source_id, str) else None
            if node is None or node.op not in _hist.PLANAR_SKETCH_OPS or source_id not in self.dag.order:
                raise ValueError(f"{op} references missing sketch id {source_id!r}")
            result = _hist.resolve_sketch_inputs(node.params, self.dag.document_parameters())
            _hist._sketch.solve(result)
            plane = result.get("plane") or self.dag.plane
            if result.get("plane_ref"):
                plane = self.dag.works.resolve_plane(result["plane_ref"])
            return result, plane

        def world_point(source_id, point_id):
            source, plane = sketch(source_id)
            if point_id not in source.get("points", {}):
                raise ValueError(f"{op} references missing point id {source_id + ':' + point_id!r}")
            return list(self.dag.safe.plane_point_uv(plane, *source["points"][point_id]))

        def polyline(source_id):
            source, plane = sketch(source_id)
            lines = list(source.get("lines", {}).values())
            adjacency = {}
            for i, (a, b) in enumerate(lines):
                adjacency.setdefault(a, []).append((i, b))
                adjacency.setdefault(b, []).append((i, a))
            ends = [v for v, neighbours in adjacency.items() if len(neighbours) == 1]
            if not lines or len(ends) not in (0, 2) or any(len(n) > 2 for n in adjacency.values()):
                raise ValueError(f"{op}: source sketch requires one open or closed polyline")
            vertex = ends[0] if ends else lines[0][0]
            ordered, used = [vertex], set()
            while True:
                following = next(((i, v) for i, v in adjacency[vertex] if i not in used), None)
                if following is None:
                    break
                i, vertex = following
                used.add(i)
                ordered.append(vertex)
            if len(used) != len(lines):
                raise ValueError(f"{op}: source sketch requires one connected polyline")
            return [list(self.dag.safe.plane_point_uv(plane, *source["points"][v])) for v in ordered]

        references = {}
        if op in _hist.FORM_SKETCH_OPS:
            references = {"profile_id": "profile", "source_sketch_id": "profile"}
            if op == "form_sketch_loft":
                references["second_profile_id"] = "second_profile"
            if op == "form_sketch_sweep":
                references["path_id"] = "path"
        elif op == "form_pipe":
            references = {"path_id": "path"}
        resolved = set()
        for reference, field in references.items():
            if reference in params:
                if field in resolved or field in params:
                    raise ValueError(f"{op}: specify either {field} coordinates or one source id")
                params[field] = polyline(params.pop(reference))
                resolved.add(field)
        if op == "form_face" and "point_ids" in params:
            if "points" in params:
                raise ValueError("form_face: specify either points or point_ids")
            ids = params.pop("point_ids")
            if not isinstance(ids, list) or len(ids) not in (3, 4):
                raise ValueError("face: expected three or four points")
            points = []
            for point_id in ids:
                if not isinstance(point_id, str) or ":" not in point_id:
                    raise ValueError(f"{op} references missing point id {point_id!r}")
                source_id, local_id = point_id.rsplit(":", 1)
                points.append(world_point(source_id, local_id))
            params["points"] = points
        if op == "form_modify" and params.get("command") == "match" and params.get("associative") is False:
            form_id, body_id = params.get("form_id"), params.get("body_id")
            if form_id not in self.dag.forms:
                raise ValueError(f"form_modify references missing form id {form_id!r}")
            if body_id not in self.dag.bodies:
                raise ValueError(f"form_modify references missing body id {body_id!r}")
            ids = _hist._form._boundary_chain(self.dag.forms[form_id], params.get("vertex_ids"))
            params["target_points"] = self.dag.safe.edge_polyline(self.dag.bodies[body_id], params.get("edge_id"), len(ids))
        return params

    def _form_action(self, data: dict) -> dict:
        if not isinstance(data, dict):
            raise ValueError("form: request must be an object")
        action = data.get("action")
        if action == "select":
            if data.get("filter") != "tspline_body":
                raise ValueError("form select: filter must be tspline_body")
            form_id = data.get("form_id")
            if not isinstance(form_id, str) or form_id not in self.dag.forms:
                raise ValueError(f"form select: unknown form id {form_id!r}")
            self.dag.active_form_id = form_id
            return self.payload()
        if action != "apply":
            raise ValueError("form: action must be apply or select")
        op, params = data.get("op"), data.get("params", {})
        if not isinstance(op, str) or op not in _hist.FORM_OPS:
            raise ValueError(f"form: unknown operation {op!r}")
        if not isinstance(params, dict):
            raise ValueError("form: params must be an object")
        self.dag.add(op, self._form_reference_params(op, params))
        return self.payload()

    @_session_locked
    def payload(self) -> dict:
        mesh = dict(self.dag.mesh or _hist.empty_mesh())
        assembly_snapshot = self.assembly.snapshot() if self.assembly else None
        pending = self._geometry_verification["status"] == "unverified"
        mesh["bodies"] = [
            {
                "id": body_id,
                "op": self.dag.body_operation(body_id),
                "native_exact": bool(self.dag.bodies[body_id].native_exact),
                "kind": body_mesh.get("kind", "solid"),
                "mesh": copy.deepcopy(body_mesh),
                "physical": {"available": False, "reason_key": "geometry_verifying"} if pending
                    else self._measure_part(self.dag.bodies[body_id], self.material),
            }
            for body_id, body_mesh in self.dag.body_meshes.items()
        ]
        mesh_bodies = {}
        for body_id, body in self.dag.mesh_bodies.items():
            mesh_body = copy.deepcopy(body)
            mesh_body.update(
                {
                    "id": body_id,
                    "vertex_count": len(body["vertices"]),
                    "triangle_count": len(body["triangles"]),
                    "bbox": _hist._mesh_import._bbox(body["vertices"]),
                    **_mesh_measurement_payload(body),
                }
            )
            mesh_bodies[body_id] = mesh_body
        mesh["mesh_bodies"] = mesh_bodies
        mesh["active_body_id"] = self.dag.active_body_id
        for body in mesh["bodies"]:
            body["mesh"]["vertex_frames"] = [
                {**vertex, "id": f"{body['id']}:{vertex['id']}", "owner": body["id"]}
                for vertex in _selection.body_vertices(body["mesh"])
            ]
        mesh["vertex_frames"] = next(
            (body["mesh"]["vertex_frames"] for body in mesh["bodies"]
             if body["id"] == self.dag.active_body_id), []
        )
        mesh["selection_filters"] = self.selection_filters.payload()
        mesh["filtered_selection"] = copy.deepcopy(self.filtered_selection)
        scene_bbox = copy.deepcopy(self.dag.scene_bbox)
        if assembly_snapshot and assembly_snapshot.get("bbox"):
            assembly_bbox = assembly_snapshot["bbox"]
            if scene_bbox is None:
                scene_bbox = copy.deepcopy(assembly_bbox)
            else:
                scene_bbox = {
                    "min": [min(scene_bbox["min"][axis], assembly_bbox["min"][axis]) for axis in range(3)],
                    "max": [max(scene_bbox["max"][axis], assembly_bbox["max"][axis]) for axis in range(3)],
                }
        mesh["scene_bbox"] = scene_bbox
        mesh["body_components"] = {
            body_id: self._body_component(body_id)
            for body_id in self.dag.bodies
        }
        mesh["active_component_id"] = mesh["body_components"].get(self.dag.active_body_id, "root")
        mesh["forms"] = [
            {
                "id": fid,
                "name": self.dag.nodes[fid].params.get("name") or self.dag.nodes[fid].op,
                "cage": copy.deepcopy(cage),
                "elements": _hist._form.element_ids(cage),
                "surface_points": _hist._form.limit_positions(cage, 1),
                "mesh": copy.deepcopy(self.dag.form_meshes[fid]),
                "stats": _hist._form.stats(cage),
                "finished": cage["finished"],
            }
            for fid, cage in self.dag.forms.items()
        ]
        mesh["active_form_id"] = self.dag.active_form_id
        mesh["op"] = "solid_body" if self.dag.modeling_mode == "direct" else self.dag.nodes[self.dag.order[-1]].op if self.dag.order else "empty"
        history_payload = self.dag.timeline()
        for node in history_payload:
            if node["op"] == "mesh_insert":
                params = node["params"]
                params["vertex_count"] = len(params.pop("vertices"))
                params["triangle_count"] = len(params.pop("triangles"))
        mesh["log"] = history_payload
        mesh["history"] = history_payload
        parameters = self.dag.document_parameters()
        mesh["parameters"] = {
            "user": list(parameters.values()),
            "model": self.dag.model_parameters(parameters),
        }
        mesh["configurations"] = self.dag.configurations()
        mesh["configuration_columns"] = self.dag.configuration_columns()
        for row in mesh["history"]:
            if row["op"] in ("sketch_extrude", "sketch_revolve"):
                source = self.dag.nodes.get(row["params"].get("source_sketch_id"))
                sk = _hist.resolve_sketch_inputs(source.params if source else row["params"].get("sketch") or {}, parameters)
                _hist._sketch.solve(sk)
                row["profile_summary"] = self.dag.safe.sketch_region_summary(sk)
        mesh["configuration_aspects"] = copy.deepcopy(self.dag.configuration_aspects())
        mesh["modeling_mode"] = self.dag.modeling_mode
        mesh["topology_revision"] = self.dag.topology_revision
        mesh["plane"] = dict(self.dag.plane)
        mesh["axis"] = dict(self.dag.axis)
        mesh["point"] = dict(self.dag.point)
        mesh["works"] = self.dag.works.as_dict()
        mesh["selection"] = self.dag.selection
        mesh["undo_redo"] = {
            "can_undo": bool(self.undo_stack),
            "can_redo": bool(self.redo_stack),
        }
        mesh["sheet_metal"] = copy.deepcopy(self.dag.sheet_metal_payload)
        mesh["ok"] = True
        mesh["error"] = None
        mesh["last_error"] = self.dag.last_error
        mesh["failed_at"] = copy.deepcopy(self.dag.failed_at) if self.dag.failed_at else None
        mesh["sketch"] = self._sketch_payload()
        if mesh["sketch"]:
            mesh["sketch"].update(_selection.sketch_metadata(mesh["sketch"]))
        mesh["sketch3d"] = self._sketch3d_payload()
        mesh["canvases"] = copy.deepcopy(list(self.dag.canvases.values()))
        mesh["assembly"] = assembly_snapshot
        mesh["kinematics"] = self._kinematics_payload()
        if pending:
            mesh["volume"] = None
            for body in mesh["bodies"]:
                body["mesh"]["volume"] = None
            mesh["physical"] = {scope: {"available": False, "reason_key": "geometry_verifying"} for scope in ("part", "model", "assembly")}
        else:
            mesh["physical"] = self._physical_payload()
        mesh["geometry_verification"] = dict(self._geometry_verification)
        mesh["document"] = {
            "name": self.document_name,
            "units": "mm",
            "material": copy.deepcopy(self.material),
            "link_source_id": self.link_source_id,
            "components": [
                {key: copy.deepcopy(component[key]) for key in ("id", "name", "material", "external")
                 if key in component}
                for component in self.components.values()
            ],
        }
        mesh["document_status"] = self._document_status_payload()
        return mesh

    def _sketch_payload(self) -> dict | None:
        sk = self.dag.current_sketch()
        if not sk or not (sk.get("points") or sk.get("texts")):
            return None
        plane = {key: list(value) if isinstance(value, tuple) else copy.deepcopy(value)
                 for key, value in (sk.get("plane") or self.dag.plane).items()}
        pts3 = {}
        for pid, uv in sk["points"].items():
            pts3[pid] = list(self.dag.safe.plane_point_uv(plane, float(uv[0]), float(uv[1])))
        construction = {str(x) for x in (sk.get("construction") or [])}
        circles3 = []
        for cid, circ in (sk.get("circles") or {}).items():
            c = pts3.get(circ["center"])
            if not c:
                continue
            circles3.append({"center": c, "r": float(circ["r"]), "id": cid})
        skmod = _hist._sketch
        def world_samples(samples):
            return [list(self.dag.safe.plane_point_uv(plane, float(uv[0]), float(uv[1]))) for uv in samples]

        curves = {}
        for collection in ("arcs", "ellipses", "conics", "texts"):
            curves[collection] = {}
            for eid, row in (sk.get(collection) or {}).items():
                samples = skmod.sample_entity_uv(sk, eid)
                samples3 = [world_samples(loop) for loop in samples] if collection == "texts" else world_samples(samples)
                curves[collection][eid] = {**row, "samples_uv": samples, "samples3": samples3}
                if collection == "arcs":
                    center = sk["points"][row["center"]]
                    curves[collection][eid]["circle"] = [*center, math.dist(center, sk["points"][row["start"]])]
                if collection == "texts":
                    anchor = row.get("anchor")
                    if anchor is None:
                        anchor = (sk["points"][row["frame"][0]] if row["mode"] == "frame"
                                  else skmod.sample_entity_uv(sk, row["path"])[0])
                    curves[collection][eid].update(
                        payload=row.get("payload", row.get("text")),
                        xyz=list(self.dag.safe.plane_point_uv(plane, *anchor)),
                    )
        splines = {}
        for sid, sp in (sk.get("splines") or {}).items():
            samples_uv = skmod.sample_spline_uv(sk, sid)
            samples3 = [
                list(self.dag.safe.plane_point_uv(plane, float(uv[0]), float(uv[1])))
                for uv in samples_uv
            ]
            splines[sid] = {**sp, "kind": sp.get("kind", "fit"), "samples_uv": samples_uv, "samples3": samples3}
        solved = sk.get("_solved") or {}
        labels = _hist.resolve_sketch_text(sk, self.dag.document_parameters())
        return {
            **curves,
            "construction": list(sk.get("construction") or []),
            "centerlines": list(sk.get("centerlines") or []),
            "tool_parameters": copy.deepcopy(sk.get("tool_parameters") or {}),
            "node_id": self.dag.sketch_node_id(),
            "points": sk["points"],
            "points3": pts3,
            "lines": {key: _hist._sketch.line_points(line) for key, line in sk["lines"].items()},
            "patterns": copy.deepcopy(sk.get("patterns") or {}),
            "construction_lines": copy.deepcopy(sk.get("construction_lines") or []),
            "circles": sk.get("circles") or {},
            "circles3": circles3,
            **({"source_layers": sk["source_layers"]} if "source_layers" in sk else {}),
            "splines": splines,
            **self.dag.safe.sketch_region_summary(sk),
            "projected": sk.get("projected") or {},
            "variables": sk.get("variables") or {},
            "variables_eval": sk.get("_variables_eval") or {},
            "constraints": sk.get("constraints") or [],
            "parameters": sk.get("parameters") or {},
            "text_labels": sk.get("text_labels") or [],
            "text_labels3": [
                {"text": label["text"], "position": list(self.dag.safe.plane_point_uv(plane, *label["position"]))}
                for label in labels
            ],
            "status": solved.get("status"),
            "dof": solved.get("dof"),
            "rank": solved.get("rank"),
            "can_drag": solved.get("can_drag"),
            "ok": solved.get("ok"),
            "diagnosis": solved.get("diagnosis"),
            "residual": solved.get("residual"),
            "constraint_residuals": solved.get("constraint_residuals") or {},
            "constraint_row_residuals": solved.get("constraint_row_residuals") or {},
            "conflict_constraint_ids": solved.get("conflict_constraint_ids") or [],
            "redundant_constraint_ids": solved.get("redundant_constraint_ids") or [],
            "failure_type": solved.get("failure_type"),
            "plane": plane,
        }

    def _sketch3d_node_id(self) -> str | None:
        for nid in reversed(self.dag.order):
            if self.dag.nodes[nid].op == "sketch3d":
                return nid
        return None

    def _sketch3d_payload(self) -> dict | None:
        nid = self._sketch3d_node_id()
        if nid is None:
            return None
        results = getattr(self.dag.works, "sketch3d", {}).get(nid, {})
        entities = []
        for entity in self.dag.nodes[nid].params.get("entities", []):
            out = results.get(entity.get("id"), {})
            entities.append({
                "id": entity.get("id"),
                "kind": entity.get("kind"),
                "definition": copy.deepcopy(out.get("definition")),
                "points": copy.deepcopy(out.get("points", [])),
                "curves": copy.deepcopy(out.get("curves", [])),
                "length": out.get("length", 0.0),
                "reference": bool(out.get("reference")),
                "metrics": copy.deepcopy(out.get("metrics", {})),
            })
        return {"node_id": nid, "body_id": self.dag.nodes[nid].params.get("body_id"), "entities": entities}

    @_session_locked
    def sketch3d_action(self, action: str, data: dict) -> dict:
        return self._run_modeling_command(lambda: self._sketch3d_action(action, data))

    def _sketch3d_action(self, action: str, data: dict) -> dict:
        sk3 = _hist._sketch3d
        if self.assembly is not None:
            raise HistoryReplayError("3D sketch is unavailable while an assembly is displayed")
        if action == "new":
            return self._apply("sketch3d", {"entities": []})
        nid = self._sketch3d_node_id()
        entities = copy.deepcopy(self.dag.nodes[nid].params.get("entities", [])) if nid else []
        if action == "add":
            entity = data.get("entity")
            if not isinstance(entity, dict):
                raise HistoryReplayError("3D sketch add needs an entity object")
            entity = {k: v for k, v in entity.items() if k != "id"}
            body_id = self.dag.nodes[nid].params.get("body_id") if nid else self.dag.active_body_id
            body = self.dag.bodies.get(body_id) if body_id else None
            try:
                out = sk3.evaluate(
                    entity, body, edge_lister=lambda raw: self.dag.safe._unique_edge_polylines(raw, 0.2)[1]
                )
            except sk3.Sketch3DError as exc:
                raise HistoryReplayError(f"3D sketch {entity.get('kind')}: {exc}") from exc
            row = {"id": sk3.next_entity_id(entities, str(entity.get("kind"))), **out["definition"]}
            entities.append(row)
            if nid is None:
                return self._apply("sketch3d", {"entities": entities})
            self.dag.edit(nid, {"entities": entities})
            return self.payload()
        if action == "delete":
            entity_id = data.get("entity_id")
            if nid is None or not any(e.get("id") == entity_id for e in entities):
                raise HistoryReplayError(f"unknown 3D sketch entity {entity_id!r}")
            self.dag.edit(nid, {"entities": [e for e in entities if e.get("id") != entity_id]})
            return self.payload()
        raise HistoryReplayError(f"unknown 3D sketch action {action!r}")

    @_session_locked
    def sketch_action(self, action: str, data: dict) -> dict:
        owner_fields = {
            "trim": {"target", "cutter", "keep"},
            "extend": {"target", "to"},
            "offset": {"distance"},
            "fillet": {"a", "b"},
            "mirror": {"entities"},
        }
        owner_payload = action in {"rectangle", "polygon", "variable", "construction"} or (
            action in owner_fields
            and bool(set(data) & owner_fields[action])
            and not (action == "offset" and "ids" in data)
            and not (action == "fillet" and ({"first", "second"} & set(data)))
            and not (action == "mirror" and "ids" in data)
        )
        if owner_payload:
            if not isinstance(data, dict):
                raise ValueError("sketch action arguments must be an object")
            args = {key: value for key, value in data.items() if key != "action"}
            original_action = action
            construction = False
            if action == "rectangle":
                allowed = {"x", "y", "w", "h", "constrained", "construction"}
                if {"a", "b"} & args.keys() or set(args) - allowed:
                    raise ValueError("rectangle payload mixes or contains unsupported fields")
                x, y = _finite_number(args.get("x", 0), "x"), _finite_number(args.get("y", 0), "y")
                width, height = _finite_number(args.get("w", 8), "w"), _finite_number(args.get("h", 4), "h")
                constrained = args.get("constrained", True)
                construction = args.get("construction", False)
                if type(constrained) is not bool or type(construction) is not bool:
                    raise ValueError("rectangle constrained and construction must be booleans")
                if constrained:
                    action, args = "rectangle_two_point", {"a": [x, y], "b": [x + width, y + height]}
                else:
                    action, args = "line", {"_rectangle_lines": [[x, y], [x + width, y], [x + width, y + height], [x, y + height]]}
            elif action == "polygon":
                allowed = {"center", "radius", "sides", "constrained", "construction"}
                if {"a", "b", "ids"} & args.keys() or set(args) - allowed:
                    raise ValueError("polygon payload mixes or contains unsupported fields")
                constrained = args.get("constrained", True)
                construction = args.get("construction", False)
                if type(constrained) is not bool or type(construction) is not bool:
                    raise ValueError("polygon constrained and construction must be booleans")
                action, args = "polygon_inscribed", {
                    "center": args.get("center", [0, 0]), "radius": args.get("radius", 4),
                    "sides": args.get("sides", 6),
                }
            elif action == "variable":
                if set(args) - {"name", "value", "expr"} or ("value" in args) == ("expr" in args):
                    raise ValueError("variable requires name and exactly one of value or expr")
                result = self._run_modeling_command(lambda: self._sketch_action("variable", args))
                owner_parameters = self.parameters_action("list", {})
                for key in ("parameters", "parameters_eval", "parameters_error"):
                    result[key] = owner_parameters[key]
                result["compatibility_action"] = original_action
                return result
            elif action == "construction":
                if set(args) - {"id", "on"} or "id" not in args or type(args.get("on", True)) is not bool:
                    raise ValueError("construction requires id and an optional boolean on")
                sketch = self.dag.current_sketch() or {}
                current = args["id"] in sketch.get("construction", [])
                if current == args.get("on", True):
                    result = self.payload()
                    result["compatibility_action"] = original_action
                    return result
                action, args = "construction_toggle", {"ids": [args["id"]]}
            elif action == "trim":
                if {"entity_id", "pick", "cutter_id"} & args.keys() or set(args) - {"target", "cutter", "keep"}:
                    raise ValueError("trim payload mixes or contains unsupported fields")
                target, cutter = args.get("target"), args.get("cutter")
                sketch = self.dag.current_sketch() or {}
                if target not in sketch.get("lines", {}) or not isinstance(cutter, str) or cutter not in {**sketch.get("lines", {}), **sketch.get("arcs", {}), **sketch.get("circles", {}), **sketch.get("ellipses", {}), **sketch.get("splines", {}), **sketch.get("conics", {})}:
                    raise ValueError("trim target and cutter must identify sketch entities")
                points = sketch["points"]
                a, b = (points[pid] for pid in sketch["lines"][target])
                keep = args.get("keep")
                if keep is None:
                    pick = [a[i] * 0.25 + b[i] * 0.75 for i in range(2)]
                elif isinstance(keep, (list, tuple)) and len(keep) == 2:
                    keep_point = [_finite_number(v, "keep") for v in keep]
                    pick = a if math.dist(a, keep_point) >= math.dist(b, keep_point) else b
                else:
                    raise ValueError("trim keep must be a 2D point or null")
                action, args = "trim", {"entity_id": target, "cutter_id": cutter, "pick": pick}
            elif action == "extend":
                if {"entity_id", "endpoint", "cutter_id"} & args.keys() or set(args) - {"target", "to"}:
                    raise ValueError("extend payload mixes or contains unsupported fields")
                action, args = "extend", {"entity_id": args.get("target"), "cutter_id": args.get("to"), "endpoint": "end"}
            elif action == "offset":
                if {"ids"} & args.keys() or set(args) - {"distance"}:
                    raise ValueError("offset payload mixes or contains unsupported fields")
                sketch = self.dag.current_sketch() or {}
                ids = [eid for eid in sketch.get("lines", {}) if eid not in sketch.get("construction", [])]
                distance = _finite_number(args.get("distance"), "distance")
                action, args = "offset", {"ids": ids, "distance": -distance}
            elif action == "fillet":
                if set(args) - {"a", "b", "first", "second", "radius"} or (
                    {"a", "b"} & args.keys() and {"first", "second"} & args.keys()
                ):
                    raise ValueError("fillet payload mixes or contains unsupported fields")
                if "a" in args or "b" in args:
                    action, args = "fillet", {"first": args.get("a"), "second": args.get("b"), "radius": args.get("radius")}
            else:
                if "ids" in args or set(args) - {"axis", "entities"}:
                    raise ValueError("mirror payload mixes or contains unsupported fields")
                action, args = "mirror", {"axis": args.get("axis"), "ids": args.get("entities")}

            def compatibility_action():
                before = self.dag.current_sketch() or {}
                before_ids = {eid for name in ("lines", "circles", "arcs", "ellipses", "conics", "splines") for eid in before.get(name, {})}
                if "_rectangle_lines" in args:
                    pts = args.pop("_rectangle_lines")
                    result = self.payload()
                    for first, second in zip(pts, pts[1:] + pts[:1]):
                        result = self.sketch_action("line", {"a": first, "b": second})
                elif original_action == "offset":
                    source_ids = list(args.get("ids") or [])
                    result = self.sketch_action(action, args)
                    if result.get("ok") is not False and source_ids:
                        result = self.sketch_action("delete_entities", {"ids": source_ids})
                else:
                    result = self.sketch_action(action, args)
                if construction:
                    after = self.dag.current_sketch() or {}
                    created = [eid for name in ("lines", "circles", "arcs", "ellipses", "conics", "splines") for eid in after.get(name, {}) if eid not in before_ids]
                    if created:
                        result = self.sketch_action("construction_toggle", {"ids": created})
                result["compatibility_action"] = original_action
                return result

            try:
                result = self._run_modeling_command(compatibility_action)
                result["compatibility_action"] = original_action
                return result
            except Exception as exc:
                raise
        try:
            return self._run_modeling_command(lambda: self._sketch_action(action, data))
        except Exception as exc:
            if (action not in SKETCH_TOOL_ACTIONS or action in ("pattern_rect", "pattern_circ", "update_pattern")
                    or (action == "mirror" and "params" in data)):
                raise
            return self.fail_payload(exc)

    def _sketch_action(self, action: str, data: dict) -> dict:
        if self.dag.modeling_mode == "direct":
            raise HistoryReplayError("sketch editing requires Parametric Modeling Mode")
        skmod = _hist._sketch
        legacy_sketch_pattern = action in ("pattern_rect", "pattern_circ", "update_pattern") or (action == "mirror" and "params" in data)
        if legacy_sketch_pattern or action in ("arc", "update_arc"):
            if self.assembly is not None or self.dag.sketch_node_id() is None:
                raise ValueError("sketch patterns and arcs require an active sketch outside assembly display")
        tool_arguments = _sketch_tool_arguments(action, data) if action in SKETCH_TOOL_ACTIONS and not legacy_sketch_pattern else None
        project_view_bodies = None
        if action == "project":
            if "unlink" in tool_arguments and set(tool_arguments) != {"unlink"}:
                raise ValueError("unlink cannot be combined with source arguments")
            revision = tool_arguments.pop("topology_revision", None)
            picked_body = tool_arguments.pop("body_id", None)
            refs = tool_arguments.get("sources")
            if refs is not None and "edge_ids" in tool_arguments:
                raise ValueError("use sources or edge_ids, not both")
            if picked_body is not None and "edge_ids" not in tool_arguments:
                raise ValueError("specify body_id in each explicit Project source")
            picked_bodies = [ref.get("body_id") for ref in refs or () if ref["kind"] == "edge"]
            if tool_arguments.get("edge_ids"):
                picked_bodies.append(picked_body)
                if picked_body is not None:
                    tool_arguments["body_id"] = picked_body
            if tool_arguments.get("linked", True) and picked_bodies:
                if revision is None or revision != self.dag.topology_revision:
                    raise ValueError("Project edge pick is stale or missing its topology revision; pick the edge again")
                if self.dag.active_body_id is None or any(bid != self.dag.active_body_id for bid in picked_bodies):
                    raise ValueError("Project edge pick must reference the active body; pick the edge again")
                project_view_bodies = dict(self.dag.bodies)
        if action == "new":
            args = {"plane": dict(self.dag.plane)}
            if self.dag.plane.get("name"):
                args["plane_ref"] = self.dag.plane["name"]
            return self.apply("sketch", args)
        nid = self.dag.sketch_node_id()
        if action == "update_arc" and data.get("node_id"):
            nid = str(data["node_id"])
            if nid not in self.dag.nodes or self.dag.nodes[nid].op != "sketch":
                raise ValueError("arc editor requires an existing sketch node")
        if nid is None:
            args = {"plane": dict(self.dag.plane)}
            if self.dag.plane.get("name"):
                args["plane_ref"] = self.dag.plane["name"]
            self.apply("sketch", args)
            nid = self.dag.sketch_node_id()
        sk = _hist.resolve_sketch_inputs(self.dag.nodes[nid].params, self.dag.document_parameters())
        solved_keys = (
            "status", "dof", "can_drag", "ok", "diagnosis", "residual", "rank",
            "constraint_residuals", "constraint_row_residuals", "conflict_constraint_ids",
            "redundant_constraint_ids", "conflict_analysis", "failure_type",
        )

        def failed(solved, message):
            payload = self.payload()
            payload["ok"] = False
            payload["error"] = message or "Sketch operation failed"
            payload["sketch_diagnostics"] = {key: copy.deepcopy(solved.get(key)) for key in solved_keys}
            return payload

        def commit(solved):
            if not solved.get("ok"):
                return failed(solved, solved.get("diagnosis"))
            updated = copy.deepcopy(sk)
            updated.pop("_document_parameters", None)
            updated["_solved"] = {
                key: copy.deepcopy(solved.get(key)) for key in solved_keys
            }
            sketch_index = self.dag.order.index(nid)
            downstream_feature = False
            for downstream_id in self.dag.order[sketch_index + 1:]:
                op = self.dag.nodes[downstream_id].op
                if op in _hist.PLANAR_SKETCH_OPS:
                    break
                if op in ("sketch_extrude", "sketch_revolve"):
                    downstream_feature = True
                    break
            if downstream_feature:
                return self.edit(nid, updated)
            self.dag.nodes[nid].params = updated
            return self.payload()

        if legacy_sketch_pattern:
            pattern_id = data.get("id") if action == "update_pattern" else None
            if action == "update_pattern":
                group = sk.get("patterns", {}).get(pattern_id)
                if group is None:
                    raise ValueError("sketch pattern does not exist")
                kind = group["kind"]
            else:
                kind = {"mirror": "mirror", "pattern_rect": "rect", "pattern_circ": "circ"}[action]
            result = skmod.entity_pattern(sk, kind, data.get("params") or {}, pattern_id)
            return commit(result["solved"])
        if action in ("update_constraint", "delete_constraint"):
            if any(row.get("id") == data.get("id") and row.get("pattern_id") for row in sk.get("constraints", [])):
                raise ValueError("edit the owning sketch pattern instead of its generated relation")
        if action == "unfix" and any(row.get("pattern_id") and row.get("kind") == "fix"
                and (row.get("a") == data.get("id") or data.get("id") in row.get("snapshot", {}).get("points", {}))
                for row in sk.get("constraints", [])):
            raise ValueError("edit the owning sketch pattern instead of its fixed axis")
        if tool_arguments is not None and action not in ("project", "intersect"):
            tool = getattr(skmod._tools(), action)
            tool(sk, **tool_arguments)
        elif action == "line":
            skmod.add_line(sk, data.get("a") or [0, 0], data.get("b") or [4, 0], layer=data.get("layer", "0"))
        elif action == "circle":
            skmod.add_circle(sk, data.get("center") or [2, 2], float(data.get("radius") or 2.0), layer=data.get("layer", "0"))
        elif action == "spline":
            pts = data.get("points") or [[0, 2], [3, 0], [6, 2], [3, 4]]
            skmod.add_spline(sk, pts, closed=bool(data.get("closed", True)))
        elif action == "variable":
            name = data.get("name")
            if set(data) - {"name", "value", "expr"} or not isinstance(name, str):
                raise ValueError("variable requires a name and exactly one of value or expr")
            if ("value" in data) == ("expr" in data):
                raise ValueError("variable requires a name and exactly one of value or expr")
            skmod.set_variable(
                sk, name,
                value=data.get("value") if "value" in data else None,
                expr=data.get("expr") if "expr" in data else None,
            )
        elif action in ("arc", "update_arc"):
            skmod.add_arc(sk, data.get("points") or [], data.get("id"), data.get("mode", "three_point"), update=action == "update_arc")
        elif action == "constrain":
            kind = data.get("kind")
            allowed = (
                "a", "b", "line", "value", "expression", "id", "mode", "line_side",
                "endpoint", "other_endpoint", "target", "driven",
            )
            extra = {key: data[key] for key in allowed if key in data and data[key] is not None}
            skmod.add_constraint(sk, kind, **extra)
            return commit(skmod.solve(sk, refine_accepted=True))
        elif action == "fix_origin":
            skmod.add_constraint(sk, "fix", a=data.get("id"), target=[0.0, 0.0])
            return commit(skmod.solve(sk, refine_accepted=True))
        elif action == "unfix":
            skmod.remove_constraints(sk, entity=str(data.get("id")), kind="fix")
            return commit(skmod.solve(sk, refine_accepted=True))
        elif action == "update_constraint":
            cid = str(data.get("id") or "")
            updates = {key: data[key] for key in (
                "kind", "a", "b", "line", "value", "expression", "mode", "line_side",
                "endpoint", "other_endpoint", "driven"
            ) if key in data}
            skmod.update_constraint(sk, cid, updates)
            return commit(skmod.solve(sk, refine_accepted=True))
        elif action == "delete_constraint":
            skmod.remove_constraints(sk, cid=str(data.get("id") or ""))
            return commit(skmod.solve(sk, refine_accepted=True))
        elif action == "delete_entities":
            skmod._tools().delete_entities(sk, data.get("ids"))
            return commit(skmod.solve(sk, refine_accepted=True))
        elif action in ("set_parameter", "update_parameter"):
            skmod.set_parameter(sk, str(data.get("name") or ""), data.get("expression"))
            return commit(skmod.solve(sk, refine_accepted=True))
        elif action == "delete_parameter":
            skmod.remove_parameter(sk, str(data.get("name") or ""))
            return commit(skmod.solve(sk, refine_accepted=True))
        elif action == "set_text_labels":
            sk["text_labels"] = data.get("labels")
            _hist.resolve_sketch_text(sk, self.dag.document_parameters())
        elif action in ("project", "intersect"):
            projection = skmod._tools()._projection()
            new_projections = []
            if "unlink" in tool_arguments:
                projection.unlink(sk, tool_arguments["unlink"])
            else:
                refs = tool_arguments.get("sources")
                body_id = tool_arguments.get("body_id", sk.get("body_id"))
                if refs is None and action == "project":
                    ids = tool_arguments.get("edge_ids")
                    if ids is None:
                        if self.dag.body is None:
                            raise ValueError("project edges needs a solid body")
                        ids = list(range(min(4, len(self.dag.mesh.get("edges", [])))))
                    refs = [{"kind": "edge", "id": eid} for eid in ids]
                if refs is None:
                    refs = [{"kind": "body"}]
                if refs:
                    groups = [[ref] for ref in refs] if action == "project" and "sources" not in tool_arguments else [refs]
                    for group in groups:
                        ident = projection.request(sk, action, group, skmod, tool_arguments.get("linked", True), body_id)
                        new_projections.append(ident)
            if project_view_bodies is not None:
                return self._edit(nid, sk, project_picks=(project_view_bodies, new_projections))
            return self.edit(nid, sk)
        elif action == "drag":
            solved = skmod.drag(
                sk, str(data.get("id")), float(data.get("u")), float(data.get("v")),
                refine_accepted=True,
            )
            return commit(solved)
        else:
            raise ValueError(f"unknown sketch action {action!r}")
        solved = skmod.solve(sk, refine_accepted=True)
        return commit(solved)

    @_session_locked
    def fail_payload(self, exc: BaseException, *, parameter_request: bool = False) -> dict:
        payload = self.payload()
        payload["ok"] = False
        payload["error"] = str(exc)
        if parameter_request:
            cause = exc
            while cause is not None and not isinstance(cause, (_hist.ParameterError, _hist.ConfigurationError)):
                cause = cause.__cause__
            payload["parameter_error"] = (
                cause.diagnostic if cause is not None else {"code": "replay", "params": {"detail": str(exc)}}
            )
        payload.update(self.dag.safe.modeling_error_details(exc, None))
        return payload


SESSION = Session()
_exchange = _load_module("phase7_exchange", HERE.parent / "phase7" / "exchange.py")
_catalog = _load_module("phase7_catalog", HERE.parent / "phase7" / "catalog.py")

EXCHANGE_ROUTES = {
    "/api/export", "/api/insert/svg", "/api/insert/dxf",
    "/api/insert/canvas", "/api/canvas/calibrate",
}


def check_static_routes() -> int:
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    marker = html.find(WORKBENCH_MODULE_MARKER)
    locale_marker = html.find(INITIAL_LOCALE_MARKER)
    locale_script = html.find('<script src="/static/ui-i18n.js"></script>')
    press_pull_script = html.find('<script src="/static/press-pull.js"></script>')
    entrypoint = html.find('<script type="module">')
    if not (0 <= locale_marker < locale_script < press_pull_script < marker < entrypoint):
        print("FAIL  localization script/module marker order")
        return 1

    asset = _resolved_static_file("ui-i18n.js")
    if asset is None or _static_content_type(asset) != STATIC_MIME_TYPES[".js"]:
        print("FAIL  static JavaScript asset or MIME type")
        return 1
    def request(path: str) -> dict:
        response = {}
        handler = Handler.__new__(Handler)
        handler.path = path
        handler.wfile = io.BytesIO()
        handler.send_response = lambda code: response.update(status=code)
        handler.send_header = lambda key, value: response.setdefault("headers", {}).update({key: value})
        handler.end_headers = lambda: None
        handler.do_GET()
        response["body"] = handler.wfile.getvalue()
        return response

    static_response = request("/static/ui-i18n.js")
    if (
        static_response.get("status") != 200
        or static_response.get("headers", {}).get("Content-Type") != STATIC_MIME_TYPES[".js"]
        or static_response.get("body") != asset.read_bytes()
    ):
        print("FAIL  /static/ JavaScript response")
        return 1
    press_pull_asset = _resolved_static_file("press-pull.js")
    press_pull_response = request("/static/press-pull.js")
    if (
        press_pull_asset is None
        or _static_content_type(press_pull_asset) != STATIC_MIME_TYPES[".js"]
        or press_pull_response.get("status") != 200
        or press_pull_response.get("headers", {}).get("Content-Type") != STATIC_MIME_TYPES[".js"]
        or press_pull_response.get("body") != press_pull_asset.read_bytes()
    ):
        print("FAIL  /static/press-pull.js response")
        return 1
    print("PASS  /static/press-pull.js standalone HTTP route and MIME type")
    traversal_response = request("/static/%2e%2e/viewer.py")
    if traversal_response.get("status") != 404:
        print("FAIL  /static/ traversal response")
        return 1
    root_response = request("/")
    root_html = root_response.get("body", b"").decode("utf-8")
    initial_locale = re.search(r'data-workbench-locale="([^"]*)"', root_html)
    if (
        root_response.get("status") != 200
        or WORKBENCH_MODULE_MARKER in root_html
        or INITIAL_LOCALE_MARKER in root_html
        or initial_locale is None
        or initial_locale.group(1) not in ("", *SUPPORTED_LOCALES)
        or _optional_module_tags() not in root_html
    ):
        print("FAIL  index optional module substitution")
        return 1
    for filename in OPTIONAL_WORKBENCH_MODULES:
        response = request(f"/{filename}")
        module_asset = _resolved_static_file(filename)
        expected_status = 200 if module_asset is not None else 404
        if (
            response.get("status") != expected_status
            or (
                module_asset is not None
                and (
                    response.get("headers", {}).get("Content-Type") != STATIC_MIME_TYPES[".js"]
                    or response.get("body") != module_asset.read_bytes()
                )
            )
        ):
            print(f"FAIL  /{filename} alias response")
            return 1

    for traversal in (
        "../viewer.py",
        "%2e%2e/viewer.py",
        "%2e%2e/%2e%2e/etc/passwd",
        "/etc/passwd",
        "..%5cviewer.py",
    ):
        if _resolved_static_file(traversal) is not None:
            print(f"FAIL  static traversal accepted: {traversal}")
            return 1

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        template = f"<html>{WORKBENCH_MODULE_MARKER}</html>"
        if _inject_optional_modules(template, root) != "<html></html>":
            print("FAIL  missing optional modules emitted script tags")
            return 1
        (root / "guide.js").write_text("void 0;", encoding="utf-8")
        guide_only = _inject_optional_modules(template, root)
        if guide_only != '<html><script defer src="/guide.js"></script></html>':
            print("FAIL  guide alias was not conditionally injected")
            return 1
        (root / "assistant.js").write_text("void 0;", encoding="utf-8")
        integrated = _inject_optional_modules(template, root)
        expected = (
            '<html><script defer src="/guide.js"></script>\n'
            '<script defer src="/assistant.js"></script></html>'
        )
        if integrated != expected:
            print("FAIL  optional module aliases were not injected after WorkbenchUI")
            return 1
        if any(_static_content_type(root / f"asset{suffix}") != mime for suffix, mime in (
            (".js", STATIC_MIME_TYPES[".js"]),
            (".css", STATIC_MIME_TYPES[".css"]),
            (".json", STATIC_MIME_TYPES[".json"]),
        )):
            print("FAIL  static JS/CSS/JSON MIME mapping")
            return 1
        if any(_resolved_static_file(name, root) is None for name in OPTIONAL_WORKBENCH_MODULES):
            print("FAIL  optional root module aliases do not resolve to static files")
            return 1

    print("PASS  confined static assets, traversal rejection, MIME types, optional module aliases")
    return 0


def check_locale_preferences() -> int:
    global PREFERENCES_PATH
    previous_path = PREFERENCES_PATH
    first_server = None
    first_thread = None
    second_server = None
    second_thread = None

    class QuietHandler(Handler):
        def log_message(self, fmt: str, *args) -> None:
            pass

    def start(server):
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return thread

    def stop(server, thread) -> None:
        if server is not None:
            if thread is not None:
                server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=5)

    def request(port: int, path: str, payload: dict | bytes | None = None) -> tuple[int, bytes]:
        body = (
            payload
            if isinstance(payload, bytes)
            else json.dumps(payload).encode("utf-8") if payload is not None else None
        )
        headers = {"Content-Type": "application/json"} if body is not None else {}
        message = Request(
            f"http://127.0.0.1:{port}{path}",
            data=body,
            headers=headers,
            method="POST" if body is not None else "GET",
        )
        try:
            with urlopen(message, timeout=5) as response:
                return response.status, response.read()
        except HTTPError as exc:
            return exc.code, exc.read()

    try:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            PREFERENCES_PATH = root / "preferences.json"
            mac_preferences = _preferences_path(Path("/Users/workbench"), "darwin", {})
            if mac_preferences != Path(
                "/Users/workbench/Library/Application Support/3D Modeling Tool/preferences.json"
            ):
                print("FAIL  macOS preferences path does not match the app support convention")
                return 1
            before_document = SESSION.save_document()

            first_server = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
            first_port = first_server.server_address[1]
            first_thread = start(first_server)
            status, body = request(first_port, "/api/preferences", {"locale": "zh-TW"})
            if status != 200 or json.loads(body) != {"locale": "zh-TW"}:
                print("FAIL  locale preference endpoint did not persist a supported locale")
                return 1
            if json.loads(PREFERENCES_PATH.read_text(encoding="utf-8")) != {"locale": "zh-TW"}:
                print("FAIL  locale preference file contains unexpected fields")
                return 1

            second_server = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
            second_port = second_server.server_address[1]
            if first_port == second_port:
                print("FAIL  locale restart test did not use distinct ports")
                return 1
            stop(first_server, first_thread)
            first_server = first_thread = None
            second_thread = start(second_server)

            status, html_bytes = request(second_port, "/")
            html = html_bytes.decode("utf-8")
            locale = re.search(r'data-workbench-locale="([^"]*)"', html)
            script_position = html.find('<script src="/static/ui-i18n.js"></script>')
            if (
                status != 200
                or locale is None
                or locale.group(1) != "zh-TW"
                or html.index('<html') > script_position
                or INITIAL_LOCALE_MARKER in html
            ):
                print("FAIL  locale preference did not survive restart on a distinct port")
                return 1

            status, body = request(second_port, "/api/preferences", {"locale": "en"})
            if (
                status != 200
                or json.loads(body) != {"locale": "en"}
                or _read_locale_preference() != "en"
            ):
                print("FAIL  English locale preference was not accepted")
                return 1

            for payload in (
                {"locale": "fr"},
                {"locale": "en", "api_key": "fixture-only"},
                b"{malformed",
                b'{"locale":"en","locale":"zh-TW"}',
                b"x" * (MAX_PREFERENCE_BYTES + 1),
            ):
                status, body = request(second_port, "/api/preferences", payload)
                error = json.loads(body)
                if status != 400 or _read_locale_preference() != "en" or set(error) != {"ok", "error"}:
                    print("FAIL  invalid locale preference changed persisted settings")
                    return 1

            for raw in (
                b"{malformed",
                b'{"locale":"fr"}',
                b'{"locale":"en","api_key":"fixture-only"}',
                b'{"locale":"en","locale":"zh-TW"}',
                b"[]",
                b"x" * (MAX_PREFERENCE_BYTES + 1),
            ):
                PREFERENCES_PATH.write_bytes(raw)
                if _read_locale_preference() is not None:
                    print("FAIL  malformed locale preference was accepted")
                    return 1
            status, html_bytes = request(second_port, "/")
            html = html_bytes.decode("utf-8")
            locale = re.search(r'data-workbench-locale="([^"]*)"', html)
            if status != 200 or locale is None or locale.group(1) != "":
                print("FAIL  malformed preference did not fall back to browser defaults")
                return 1

            blocked_parent = root / "not-a-directory"
            blocked_parent.write_text("blocked", encoding="utf-8")
            PREFERENCES_PATH = blocked_parent / "preferences.json"
            status, body = request(second_port, "/api/preferences", {"locale": "en"})
            error = json.loads(body)
            if (
                status != 500
                or error.get("error") != "locale preference could not be saved"
                or set(error) != {"ok", "error"}
            ):
                print("FAIL  locale preference filesystem failure was not handled")
                return 1
            status, html_bytes = request(second_port, "/")
            html = html_bytes.decode("utf-8")
            locale = re.search(r'data-workbench-locale="([^"]*)"', html)
            if status != 200 or locale is None or locale.group(1) != "":
                print("FAIL  inaccessible preference did not fall back to browser defaults")
                return 1
            if SESSION.save_document() != before_document:
                print("FAIL  locale preference changed the model document")
                return 1

        print("PASS  locale preference survives distinct-port restart; malformed and filesystem failures fall back safely")
        return 0
    except Exception as exc:
        print(f"FAIL  locale preference regression: {exc}")
        return 1
    finally:
        stop(first_server, first_thread)
        stop(second_server, second_thread)
        PREFERENCES_PATH = previous_path


def check_interference() -> int:
    safe = Session().dag.safe
    if not safe.occt_available():
        print("SKIP  interference kernel checks require native OCP")
        return 0

    def native_box_for(kernel_safe, *args, **kwargs):
        prefer_usd = kernel_safe._prefer_usd
        kernel_safe._prefer_usd = lambda: False
        try:
            return kernel_safe.box(*args, **kwargs)
        finally:
            kernel_safe._prefer_usd = prefer_usd

    def native_box(*args, **kwargs):
        return native_box_for(safe, *args, **kwargs)

    def close(actual, expected, label, tolerance=1e-7):
        if not math.isclose(float(actual), float(expected), rel_tol=0.0, abs_tol=tolerance):
            raise AssertionError(f"{label}: expected {expected}, got {actual}")

    def make_session(obstacle_x=1.4, kind="prismatic"):
        session = Session()
        session_safe = session.dag.safe
        bodies = {
            "base": native_box_for(session_safe, (20, 20, 20), 1, 1, 1),
            "slider": native_box_for(session_safe, (0, 0, 0), 1, 1, 1),
            "obstacle": native_box_for(session_safe, (0, 0, 0), 0.2, 1, 1),
        }
        session.component_bodies = bodies
        session.components = {
            part_id: {
                "id": part_id,
                "name": name,
                "material": dict(DEFAULT_MATERIAL),
                "history": [],
            }
            for part_id, name in (
                ("base", "Ground"),
                ("slider", "Slider body"),
                ("obstacle", "Travel stop"),
            )
        }
        assembly = _joints.Assembly("interference-check")
        for part_id, body in bodies.items():
            assembly.add_part(part_id, body=body)
        assembly.add_joint(
            "travel",
            kind,
            "base",
            "slider",
            origin=(0, 0, 0),
            axis=(1, 0, 0) if kind == "prismatic" else (0, 0, 1),
            lower=0.0,
            upper=2.0 if kind == "prismatic" else 90.0,
        )
        assembly.add_joint(
            "stop_mount",
            "fixed",
            "base",
            "obstacle",
            origin=(obstacle_x, 0, 0),
        )
        assembly.build()
        session.assembly = assembly
        return session

    def live_state(session):
        assembly = session.assembly
        return {
            "document": copy.deepcopy(session.save_document()),
            "snapshot": copy.deepcopy(session.payload()),
            "mcp_snapshot": copy.deepcopy(session.mcp_snapshot()),
            "q": assembly.q.copy(),
            "targets": {
                jid: (copy.deepcopy(joint.target), joint.slide_target, joint.slide_y_target)
                for jid, joint in assembly.joints.items()
            },
            "poses": {pid: _joints.se3_to_list(part.xform) for pid, part in assembly.parts.items()},
            "data_id": id(assembly.data),
            "data_poses": [_joints.se3_to_list(pose) for pose in assembly.data.oMi],
            "usd": assembly.stage.GetRootLayer().ExportToString(),
        }

    def assert_unchanged(session, before, label):
        after = live_state(session)
        if (
            before["document"] != after["document"]
            or before["snapshot"] != after["snapshot"]
            or before["mcp_snapshot"] != after["mcp_snapshot"]
            or not _joints.np.array_equal(before["q"], after["q"])
            or before["targets"] != after["targets"]
            or before["poses"] != after["poses"]
            or before["data_id"] != after["data_id"]
            or before["data_poses"] != after["data_poses"]
            or before["usd"] != after["usd"]
        ):
            raise AssertionError(f"{label} mutated document, snapshot, q, targets, poses, data, or USD")

    def make_static_pair_session(second_origin=10.0):
        session = Session()
        session_safe = session.dag.safe
        bodies = {
            "ground": native_box_for(session_safe, (0, 0, 0), 20, 10, 10),
        }
        if second_origin is not None:
            bodies["part"] = native_box_for(session_safe, (0, 0, 0), 20, 10, 10)
        session.component_bodies = bodies
        names = {"ground": "Ground box", "part": "Second box"}
        session.components = {
            part_id: {
                "id": part_id,
                "name": names[part_id],
                "material": dict(DEFAULT_MATERIAL),
                "history": [],
            }
            for part_id in bodies
        }
        assembly = _joints.Assembly("static-interference-check")
        for part_id, body in bodies.items():
            assembly.add_part(part_id, body=body)
        if second_origin is not None:
            assembly.add_joint(
                "mount", "fixed", "ground", "part", origin=(second_origin, 0, 0)
            )
        assembly.build()
        session.assembly = assembly
        return session

    def make_public_static_session(second_origin):
        session = Session()
        box_params = {
            "origin": [0.0, 0.0, 0.0],
            "length": 20.0,
            "width": 10.0,
            "height": 10.0,
        }
        session.apply("box", box_params)
        session.capture_component({"id": "ground", "name": "Ground box"})
        session.apply("box", box_params)
        session.capture_component(
            {
                "id": "part",
                "name": "Second box",
                "parent": "ground",
                "joint_id": "mount",
                "kind": "fixed",
                "origin": [second_origin, 0.0, 0.0],
            }
        )
        return session

    try:
        left = native_box((0, 0, 0), 2, 2, 2)
        overlap = native_box((1, 0, 0), 2, 2, 2)
        disjoint = native_box((3, 0, 0), 1, 2, 2)
        face_touch = native_box((2, 0, 0), 1, 2, 2)
        edge_touch = native_box((2, 2, 0), 1, 1, 2)
        close(safe.native_intersection_volume(left, overlap), 4.0, "axis-aligned overlap volume")
        close(safe.native_intersection_volume(left, disjoint), 0.0, "disjoint volume")
        close(safe.native_intersection_volume(left, face_touch), 0.0, "face-contact volume")
        close(safe.native_intersection_volume(left, edge_touch), 0.0, "edge-contact volume")
        try:
            safe.validate_native_solid(safe.Solid("occt", None))
        except safe.MeasurementUnavailable:
            pass
        else:
            raise AssertionError("invalid native B-Rep was accepted")

        large = native_box((0, 0, 0), 4, 4, 2)
        rotated_local = native_box((0, 0, 0), 2, 1, 1)
        rotated = safe.transform_native_solid(
            rotated_local,
            [[0, -1, 0, 2], [1, 0, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
        )
        close(safe.native_intersection_volume(large, rotated), 2.0, "rotated world-pose volume")
        try:
            safe.transform_native_solid(
                rotated_local,
                [[-1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
            )
        except safe.MeasurementUnavailable:
            pass
        else:
            raise AssertionError("reflected world pose was accepted")

        pose_assembly = _joints.Assembly("pose-sampling-check")
        pose_assembly.add_part("root", body=left)
        pose_assembly.add_part(
            "child",
            body=rotated_local,
            local_from_joint=_joints.pin.SE3(_joints.np.eye(3), _joints.np.array([2.0, 0.0, 0.0])),
        )
        pose_assembly.add_part("compound", body=overlap)
        pose_assembly.add_joint(
            "hinge", "revolute", "root", "child", origin=(1, 0, 0), axis=(0, 0, 1), lower=0, upper=90
        )
        pose_assembly.add_joint(
            "compound_slot", "pin_slot", "root", "compound", origin=(5, 0, 0), axis=(0, 0, 1)
        )
        pose_assembly.build()
        pose_assembly.set_q("compound_slot", 35.0, slide=2.0)
        live_data = pose_assembly.data
        q_before = pose_assembly.q.copy()
        targets_before = {
            jid: (copy.deepcopy(joint.target), joint.slide_target, joint.slide_y_target)
            for jid, joint in pose_assembly.joints.items()
        }
        xforms_before = {
            pid: _joints.se3_to_list(part.xform) for pid, part in pose_assembly.parts.items()
        }
        data_before = [_joints.se3_to_list(pose) for pose in live_data.oMi]
        pose_zero = pose_assembly.poses_at("hinge", 0.0)
        pose_ninety = pose_assembly.poses_at("hinge", 90.0)
        close(pose_zero["child"].translation[0], 3.0, "child-frame zero-angle X")
        close(pose_zero["child"].translation[1], 0.0, "child-frame zero-angle Y")
        close(pose_ninety["child"].translation[0], 1.0, "child-frame 90-degree X")
        close(pose_ninety["child"].translation[1], 2.0, "child-frame 90-degree Y")
        if (
            pose_assembly.data is not live_data
            or not _joints.np.array_equal(pose_assembly.q, q_before)
            or targets_before != {
                jid: (copy.deepcopy(joint.target), joint.slide_target, joint.slide_y_target)
                for jid, joint in pose_assembly.joints.items()
            }
            or xforms_before != {pid: _joints.se3_to_list(part.xform) for pid, part in pose_assembly.parts.items()}
            or data_before != [_joints.se3_to_list(pose) for pose in pose_assembly.data.oMi]
            or not _joints.np.allclose(pose_zero["compound"].homogeneous, pose_assembly.parts["compound"].xform.homogeneous)
        ):
            raise AssertionError("read-only pose evaluation mutated live FK state or missed compound frames")
        print("PASS  native OCCT overlap, disjoint, contact, rigid rotation, and read-only child/compound poses")

        demo = Session()
        demo.assembly_action("slider")
        demo_result = demo.assembly_action("check_interference", {"joint": "rail", "samples": 3})
        if (
            demo_result.get("ok") is not True
            or demo_result.get("method") != "sampled_joint_travel"
            or demo_result.get("sample_count") != 3
        ):
            raise AssertionError(f"demo assembly native B-Reps were not accepted: {demo_result!r}")

        slider = make_session()
        before = live_state(slider)
        endpoints_only = slider.assembly_action(
            "check_interference", {"joint": "travel", "samples": 2}
        )
        if (
            endpoints_only.get("status") != "no_interference_at_sampled_poses"
            or endpoints_only.get("sample_count") != 2
            or endpoints_only.get("spacing") != 2.0
            or endpoints_only.get("pairs") != []
        ):
            raise AssertionError(f"two endpoint samples should miss the intermediate stop: {endpoints_only!r}")
        result = slider.assembly_action("check_interference", {"joint": "travel", "samples": 3})
        if (
            result.get("status") != "interference_at_sampled_poses"
            or result.get("joint") != "travel"
            or result.get("kind") != "prismatic"
            or result.get("unit") != "mm"
            or result.get("range") != [0.0, 2.0]
            or result.get("sample_count") != 3
            or result.get("spacing") != 1.0
            or result.get("threshold_mm3") != INTERFERENCE_VOLUME_THRESHOLD_MM3
            or result.get("pair_count") != 3
            or result.get("overlapping_sample_pairs") != 1
            or len(result.get("pairs", [])) != 1
            or result.get("method") != "sampled_joint_travel"
            or result.get("sampled_only") is not True
        ):
            raise AssertionError(f"unexpected intermediate slider result: {result!r}")
        pair = result["pairs"][0]
        if pair["part_ids"] != ["slider", "obstacle"] or pair["part_names"] != ["Slider body", "Travel stop"]:
            raise AssertionError(f"unexpected overlapping pair: {pair!r}")
        close(pair["first_coordinate"], 1.0, "first slider overlap coordinate")
        close(pair["first_volume_mm3"], 0.2, "first slider overlap volume")
        close(pair["max_coordinate"], 1.0, "maximum slider overlap coordinate")
        close(pair["max_volume_mm3"], 0.2, "maximum slider overlap volume")
        if pair["overlapping_sample_count"] != 1 or result.get("continuous_guarantee") is not False:
            raise AssertionError("sampled result omitted overlap count or continuous limitation")
        assert_unchanged(slider, before, "2/3-pose analysis")

        default = make_session(obstacle_x=4.0).assembly_action(
            "check_interference", {"joint": "travel"}
        )
        if default.get("sample_count") != DEFAULT_INTERFERENCE_SAMPLES or default.get("spacing") != 0.1:
            raise AssertionError(f"default sample count or spacing was wrong: {default!r}")
        fractional = make_session(obstacle_x=4.0)
        fractional.assembly.joints["travel"].lower = 0.1
        fractional.assembly.joints["travel"].upper = 0.3
        fractional_result = fractional.assembly_action(
            "check_interference", {"joint": "travel", "samples": 3}
        )
        if fractional_result.get("range") != [0.1, 0.3] or fractional_result.get("sample_count") != 3:
            raise AssertionError(f"authored sample endpoints were not preserved exactly: {fractional_result!r}")

        equal = make_session()
        equal.assembly.joints["travel"].lower = equal.assembly.joints["travel"].upper = 1.0
        equal_result = equal.assembly_action("check_interference", {"joint": "travel", "samples": 2})
        if equal_result.get("sample_count") != 1 or equal_result.get("spacing") != 0.0:
            raise AssertionError(f"equal limits did not produce one unique pose: {equal_result!r}")
        close(equal_result["pairs"][0]["first_coordinate"], 1.0, "equal-limit sample coordinate")

        revolute = make_session(kind="revolute")
        revolute_result = revolute.assembly_action(
            "check_interference", {"joint": "travel", "samples": 3}
        )
        if (
            revolute_result.get("kind") != "revolute"
            or revolute_result.get("unit") != "deg"
            or revolute_result.get("range") != [0.0, 90.0]
            or revolute_result.get("spacing") != 45.0
            or revolute_result.get("sample_count") != 3
        ):
            raise AssertionError(f"revolute sampling units/range were wrong: {revolute_result!r}")

        invalid = make_session()
        for value in (True, 2.0, "2", float("nan"), float("inf"), 1, 102):
            try:
                invalid.assembly_action("check_interference", {"joint": "travel", "samples": value})
            except JointError:
                pass
            else:
                raise AssertionError(f"invalid sample count {value!r} was accepted")
        for joint, expected in (("missing", "unknown"), ("stop_mount", "supports only")):
            try:
                invalid.assembly_action("check_interference", {"joint": joint, "samples": 3})
            except JointError as exc:
                if expected not in str(exc):
                    raise AssertionError(f"unexpected joint error for {joint}: {exc}") from exc
            else:
                raise AssertionError(f"invalid joint {joint!r} was accepted")
        joint = invalid.assembly.joints["travel"]
        original_limits = (joint.lower, joint.upper)
        joint.lower = None
        try:
            invalid.assembly_action("check_interference", {"joint": "travel", "samples": 3})
        except JointError:
            pass
        else:
            raise AssertionError("missing lower joint limit was accepted")
        joint.lower = original_limits[0]
        joint.upper = None
        try:
            invalid.assembly_action("check_interference", {"joint": "travel", "samples": 3})
        except JointError:
            pass
        else:
            raise AssertionError("missing upper joint limit was accepted")
        joint.upper = original_limits[1]
        joint.lower = original_limits[1]
        try:
            joint.upper = original_limits[0]
        except JointError:
            pass
        else:
            raise AssertionError("reversed joint limits were accepted")
        joint.lower = original_limits[0]
        for side, value in (("lower", float("nan")), ("upper", float("inf"))):
            try:
                setattr(joint, side, value)
            except JointError:
                pass
            else:
                raise AssertionError("non-finite joint limits were accepted")
        joint.lower = -1.7e308
        joint.upper = 1.7e308
        try:
            invalid.assembly_action("check_interference", {"joint": "travel", "samples": 2})
        except JointError:
            pass
        else:
            raise AssertionError("unrepresentable sample spacing was accepted")
        joint.lower, joint.upper = original_limits

        budget = make_session()
        for index in range(47):
            part_id = f"unused_{index}"
            budget.assembly.add_part(part_id, body=None, mesh={})
            budget.component_bodies[part_id] = None
        budget_safe = budget.dag.safe
        original_validate = budget_safe.validate_native_solid
        kernel_called = False

        def forbidden_validation(_body):
            nonlocal kernel_called
            kernel_called = True
            raise AssertionError("kernel work occurred before budget rejection")

        budget_safe.validate_native_solid = forbidden_validation
        try:
            budget_result = budget.assembly_action("check_interference", {"joint": "travel", "samples": 3})
        finally:
            budget_safe.validate_native_solid = original_validate
        if budget_result.get("status") != "too_complex" or kernel_called:
            raise AssertionError(f"operation budget was not enforced before kernel work: {budget_result!r}")

        non_native = make_session()
        non_native.component_bodies["slider"] = non_native.dag.safe.Solid("usd-brep", None)
        unavailable = non_native.assembly_action("check_interference", {"joint": "travel", "samples": 3})
        if unavailable.get("ok") is not False or unavailable.get("status") != "unavailable":
            raise AssertionError(f"non-native geometry was reported as clear: {unavailable!r}")

        failure = make_session()
        before_failure = live_state(failure)
        failure_safe = failure.dag.safe
        original_common = failure_safe.native_intersection_volume
        common_calls = 0

        def fail_common(left, right):
            nonlocal common_calls
            common_calls += 1
            if common_calls == 7:
                raise RuntimeError("injected common failure after a sampled overlap")
            return original_common(left, right)

        failure_safe.native_intersection_volume = fail_common
        try:
            failed = failure.assembly_action("check_interference", {"joint": "travel", "samples": 3})
        finally:
            failure_safe.native_intersection_volume = original_common
        if failed.get("ok") is not False or failed.get("status") != "unavailable" or "pairs" in failed:
            raise AssertionError(f"failed boolean was reported as clear: {failed!r}")
        if common_calls != 7:
            raise AssertionError(f"injected failure did not follow partial overlap work: {common_calls} calls")
        assert_unchanged(failure, before_failure, "failed analysis")

        static_overlap = make_static_pair_session(10.0)
        static_before = live_state(static_overlap)
        static_result = static_overlap.assembly_action(
            "check_static_interference", {"joint": "ignored", "samples": "ignored"}
        )
        if (
            static_result.get("ok") is not True
            or static_result.get("method") != "current_pose"
            or static_result.get("current_pose_only") is not True
            or static_result.get("continuous_guarantee") is not False
            or static_result.get("status") != "interference_at_current_pose"
            or static_result.get("pair_count") != 1
            or static_result.get("overlapping_pair_count") != 1
            or static_result.get("threshold_mm3") != INTERFERENCE_VOLUME_THRESHOLD_MM3
            or len(static_result.get("pairs", [])) != 1
        ):
            raise AssertionError(f"unexpected static overlap result: {static_result!r}")
        static_pair = static_result["pairs"][0]
        if static_pair["part_ids"] != ["ground", "part"] or static_pair["part_names"] != ["Ground box", "Second box"]:
            raise AssertionError(f"unexpected static overlap pair: {static_pair!r}")
        close(static_pair["volume_mm3"], 1000.0, "static overlap volume", tolerance=1.0)
        assert_unchanged(static_overlap, static_before, "static overlap analysis")

        static_gap = make_static_pair_session(20.1)
        gap_before = live_state(static_gap)
        gap_result = static_gap.assembly_action("check_static_interference")
        if (
            gap_result.get("status") != "no_interference_at_current_pose"
            or gap_result.get("pair_count") != 1
            or gap_result.get("overlapping_pair_count") != 0
            or gap_result.get("pairs") != []
        ):
            raise AssertionError(f"0.1 mm static gap was reported as overlap: {gap_result!r}")
        assert_unchanged(static_gap, gap_before, "static gap analysis")

        static_contact = make_static_pair_session(20.0).assembly_action(
            "check_static_interference"
        )
        if (
            static_contact.get("status") != "no_interference_at_current_pose"
            or static_contact.get("pair_count") != 1
            or static_contact.get("overlapping_pair_count") != 0
            or static_contact.get("pairs") != []
        ):
            raise AssertionError(f"static face contact was reported as overlap: {static_contact!r}")

        singleton = make_static_pair_session(None)
        singleton_result = singleton.assembly_action("check_static_interference")
        if (
            singleton_result.get("status") != "no_pairs"
            or singleton_result.get("pair_count") != 0
            or singleton_result.get("overlapping_pair_count") != 0
            or singleton_result.get("pairs") != []
        ):
            raise AssertionError(f"singleton static result was not no_pairs: {singleton_result!r}")

        missing_limits = Session()
        missing_safe = missing_limits.dag.safe
        missing_bodies = {
            "ground": native_box_for(missing_safe, (50, 50, 50), 1, 1, 1),
            "slider": native_box_for(missing_safe, (0, 0, 0), 1, 1, 1),
            "stop": native_box_for(missing_safe, (0, 0, 0), 0.2, 1, 1),
        }
        missing_limits.component_bodies = missing_bodies
        missing_limits.components = {
            part_id: {
                "id": part_id,
                "name": name,
                "material": dict(DEFAULT_MATERIAL),
                "history": [],
            }
            for part_id, name in (
                ("ground", "Ground"), ("slider", "Slider"), ("stop", "Stop")
            )
        }
        missing_assembly = _joints.Assembly("static-missing-limits")
        for part_id, body in missing_bodies.items():
            missing_assembly.add_part(part_id, body=body)
        missing_assembly.add_joint(
            "travel", "prismatic", "ground", "slider", origin=(0, 0, 0), axis=(1, 0, 0)
        )
        missing_assembly.add_joint(
            "stop_mount", "fixed", "ground", "stop", origin=(1.4, 0, 0)
        )
        missing_assembly.build()
        missing_assembly.set_q("travel", 1.0)
        missing_limits.assembly = missing_assembly
        missing_before = live_state(missing_limits)
        missing_result = missing_limits.assembly_action("check_static_interference")
        if (
            missing_result.get("status") != "interference_at_current_pose"
            or missing_result.get("pair_count") != 3
            or missing_result.get("overlapping_pair_count") != 1
            or missing_result.get("pairs", [{}])[0].get("part_ids") != ["slider", "stop"]
        ):
            raise AssertionError(f"static current pose required authored limits or missed q: {missing_result!r}")
        close(missing_result["pairs"][0]["volume_mm3"], 0.2, "nonzero prismatic current-pose volume")
        assert_unchanged(missing_limits, missing_before, "static nonzero prismatic analysis")

        compound = Session()
        compound_safe = compound.dag.safe
        compound_bodies = {
            "ground": native_box_for(compound_safe, (50, 50, 50), 1, 1, 1),
            "slider": native_box_for(compound_safe, (0, 0, 0), 2, 1, 1),
            "stop": native_box_for(compound_safe, (0, 0, 0), 1, 1, 1),
        }
        compound.component_bodies = compound_bodies
        compound.components = {
            part_id: {
                "id": part_id,
                "name": name,
                "material": dict(DEFAULT_MATERIAL),
                "history": [],
            }
            for part_id, name in (
                ("ground", "Ground"), ("slider", "Pin-slot slider"), ("stop", "Stop")
            )
        }
        compound_assembly = _joints.Assembly("static-compound-current-pose")
        for part_id, body in compound_bodies.items():
            compound_assembly.add_part(part_id, body=body)
        compound_assembly.add_joint(
            "compound",
            "pin_slot",
            "ground",
            "slider",
            origin=(0, 0, 0),
            axis=(0, 0, 1),
            lower=0,
            upper=90,
        )
        compound_assembly.add_joint(
            "stop_mount", "fixed", "ground", "stop", origin=(-0.5, 2.5, 0)
        )
        compound_assembly.build()
        compound_assembly.set_q("compound", 90, slide=2)
        compound.assembly = compound_assembly
        compound_before = live_state(compound)
        compound_result = compound.assembly_action("check_static_interference")
        if (
            compound_result.get("status") != "interference_at_current_pose"
            or compound_result.get("pair_count") != 3
            or compound_result.get("overlapping_pair_count") != 1
            or compound_result.get("pairs", [{}])[0].get("part_ids") != ["slider", "stop"]
        ):
            raise AssertionError(f"static compound current pose failed: {compound_result!r}")
        close(compound_result["pairs"][0]["volume_mm3"], 0.5, "compound current-pose volume")
        assert_unchanged(compound, compound_before, "static compound analysis")

        missing_geometry = make_static_pair_session(10.0)
        missing_geometry.component_bodies.pop("part")
        missing_geometry_result = missing_geometry.assembly_action("check_static_interference")
        if (
            missing_geometry_result.get("ok") is not False
            or missing_geometry_result.get("status") != "unavailable"
            or missing_geometry_result.get("pairs") != []
        ):
            raise AssertionError(f"missing static geometry was not unavailable: {missing_geometry_result!r}")

        non_native_static = make_static_pair_session(10.0)
        non_native_static.component_bodies["part"] = non_native_static.dag.safe.Solid("usd-brep", None)
        non_native_result = non_native_static.assembly_action("check_static_interference")
        if (
            non_native_result.get("ok") is not False
            or non_native_result.get("status") != "unavailable"
            or non_native_result.get("pairs") != []
        ):
            raise AssertionError(f"non-native static geometry was not unavailable: {non_native_result!r}")

        invalid_graph = make_static_pair_session(10.0)
        invalid_graph.assembly.add_part(
            "orphan", body=native_box_for(invalid_graph.dag.safe, (0, 0, 0), 1, 1, 1)
        )
        graph_result = invalid_graph.assembly_action("check_static_interference")
        if (
            graph_result.get("ok") is not False
            or graph_result.get("status") != "unavailable"
            or graph_result.get("pairs") != []
        ):
            raise AssertionError(f"disconnected static component was not unavailable: {graph_result!r}")

        static_failure = Session()
        static_failure_safe = static_failure.dag.safe
        failure_bodies = {
            "ground": native_box_for(static_failure_safe, (0, 0, 0), 20, 10, 10),
            "overlap": native_box_for(static_failure_safe, (0, 0, 0), 20, 10, 10),
            "far": native_box_for(static_failure_safe, (0, 0, 0), 20, 10, 10),
        }
        static_failure.component_bodies = failure_bodies
        static_failure.components = {
            part_id: {
                "id": part_id,
                "name": part_id,
                "material": dict(DEFAULT_MATERIAL),
                "history": [],
            }
            for part_id in failure_bodies
        }
        failure_assembly = _joints.Assembly("static-injected-failure")
        for part_id, body in failure_bodies.items():
            failure_assembly.add_part(part_id, body=body)
        failure_assembly.add_joint("overlap_mount", "fixed", "ground", "overlap", origin=(10, 0, 0))
        failure_assembly.add_joint("far_mount", "fixed", "ground", "far", origin=(100, 0, 0))
        failure_assembly.build()
        static_failure.assembly = failure_assembly
        static_failure_before = live_state(static_failure)
        original_static_common = static_failure_safe.native_intersection_volume
        static_common_calls = 0

        def fail_static_common(left, right):
            nonlocal static_common_calls
            static_common_calls += 1
            if static_common_calls == 2:
                raise RuntimeError("injected static common failure after an overlap")
            return original_static_common(left, right)

        static_failure_safe.native_intersection_volume = fail_static_common
        try:
            static_failed = static_failure.assembly_action("check_static_interference")
        finally:
            static_failure_safe.native_intersection_volume = original_static_common
        if (
            static_failed.get("ok") is not False
            or static_failed.get("status") != "unavailable"
            or static_failed.get("pairs") != []
            or static_common_calls != 2
        ):
            raise AssertionError(f"static boolean failure returned partial results: {static_failed!r}")
        assert_unchanged(static_failure, static_failure_before, "failed static analysis")

        public_overlap = make_public_static_session(10.0)
        overlap_document = public_overlap.save_document()
        if not all(component.get("history") for component in overlap_document["components"]):
            raise AssertionError("public overlap fixture has an empty component history")
        reopened_overlap = Session()
        reopened_overlap.load_document(overlap_document)
        reopened_overlap_before = live_state(reopened_overlap)
        reopened_overlap_result = reopened_overlap.assembly_action("check_static_interference")
        if (
            reopened_overlap_result.get("status") != "interference_at_current_pose"
            or reopened_overlap_result.get("pair_count") != 1
            or reopened_overlap_result.get("overlapping_pair_count") != 1
        ):
            raise AssertionError(f"reopened public overlap fixture changed result: {reopened_overlap_result!r}")
        close(reopened_overlap_result["pairs"][0]["volume_mm3"], 1000.0, "reopened overlap volume", tolerance=1.0)
        assert_unchanged(reopened_overlap, reopened_overlap_before, "reopened overlap analysis")

        public_gap = make_public_static_session(20.1)
        gap_document = public_gap.save_document()
        reopened_gap = Session()
        reopened_gap.load_document(gap_document)
        reopened_gap_before = live_state(reopened_gap)
        reopened_gap_result = reopened_gap.assembly_action("check_static_interference")
        if (
            reopened_gap_result.get("status") != "no_interference_at_current_pose"
            or reopened_gap_result.get("pair_count") != 1
            or reopened_gap_result.get("overlapping_pair_count") != 0
            or reopened_gap_result.get("pairs") != []
        ):
            raise AssertionError(f"reopened public gap fixture changed result: {reopened_gap_result!r}")
        assert_unchanged(reopened_gap, reopened_gap_before, "reopened gap analysis")

        budget_static = Session()
        budget_safe = budget_static.dag.safe
        budget_body = native_box_for(budget_safe, (0, 0, 0), 1, 1, 1)
        budget_assembly = _joints.Assembly("static-pair-budget")
        budget_ids = [f"part_{index}" for index in range(46)]
        budget_static.components = {}
        budget_static.component_bodies = {}
        for part_id in budget_ids:
            budget_assembly.add_part(part_id, body=budget_body)
            budget_static.components[part_id] = {
                "id": part_id,
                "name": part_id,
                "material": dict(DEFAULT_MATERIAL),
                "history": [],
            }
            budget_static.component_bodies[part_id] = budget_body
        for index in range(1, len(budget_ids)):
            budget_assembly.add_joint(
                f"fixed_{index}", "fixed", budget_ids[index - 1], budget_ids[index]
            )
        budget_assembly.build()
        budget_static.assembly = budget_assembly
        static_native_called = False
        original_static_validate = budget_safe.validate_native_solid

        def forbid_static_native(body):
            nonlocal static_native_called
            static_native_called = True
            raise AssertionError("native work occurred before static budget rejection")

        budget_safe.validate_native_solid = forbid_static_native
        try:
            static_budget_result = budget_static.assembly_action("check_static_interference")
        finally:
            budget_safe.validate_native_solid = original_static_validate
        if (
            static_budget_result.get("status") != "too_complex"
            or static_budget_result.get("pair_count") != 1035
            or static_budget_result.get("pairs") != []
            or static_native_called
        ):
            raise AssertionError(f"static pair budget was not enforced before native work: {static_budget_result!r}")
        print("PASS  static current-pose overlap, gap/contact, all joint poses, budget, native errors, and read-only/reopen state")
        print("PASS  sampled slider/revolute results, strict limits/counts, budget, native-only errors, and state restoration")
        return 0
    except Exception as exc:
        print(f"FAIL  interference regression: {exc}")
        return 1


def check_demos() -> int:
    _forbid_raw_kernel()
    if check_static_routes():
        return 1
    if check_locale_preferences():
        return 1
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    if "remove_fillet" in html:
        print("FAIL  viewport exposes remove_fillet")
        return 1
    if "時間軸" not in html:
        print("FAIL  sketch is a replay node; history list must be labeled 時間軸")
        return 1
    if 'id="history"' not in html:
        print("FAIL  viewport missing replayable history list")
        return 1
    if "replay-one" not in html or "collectParams" not in html:
        print("FAIL  viewport missing timeline parameter edit controls")
        return 1
    for sid in ("session-save", "session-open", "asm-arm", "asm-motion"):
        if f'id="{sid}"' not in html:
            print(f"FAIL  viewport missing polish control {sid}")
            return 1
    for sid in ("asm-multi", "asm-gears", "asm-new-part"):
        if f'id="{sid}"' not in html:
            print(f"FAIL  viewport missing assembly deepen control {sid}")
            return 1
    for sid in ("export-step", "export-stl", "export-usd"):
        if f'id="{sid}"' not in html:
            print(f"FAIL  viewport missing export control {sid}")
            return 1
    for sid in ("user-parameter-rows", "parameter-add", "sketch-constraint-summary"):
        if f'id="{sid}"' not in html:
            print(f"FAIL  viewport missing parameter/DOF control {sid}")
            return 1
    if 'data-op="sketch"' not in html or 'data-op="sketch_extrude"' not in html:
        print("FAIL  viewport missing sketch tools")
        return 1
    if 'id="sk-spline"' not in html or 'id="sk-project"' not in html:
        print("FAIL  viewport missing sketch spline/project tools")
        return 1
    for needed in (
        "press_pull", "axis_x", "point_origin", "loft", "hole",
        "mirror", "pattern_rect", "pattern_circ", "pattern_path",
    ):
        if f'data-op="{needed}"' not in html:
            print(f"FAIL  viewport missing work feature {needed}")
            return 1
    if 'id="construction-plane-open-panel"' not in html:
        print("FAIL  viewport missing construction-plane panel")
        return 1
    for needed in ("plane_xy", "plane_xz", "plane_yz"):
        if f'data-op="{needed}"' not in html:
            print(f"FAIL  viewport missing world-plane selection {needed}")
            return 1
    for needed in (
        "plane_offset", "plane_angle", "plane_tangent", "plane_midplane",
        "plane_perpendicular", "plane_two_edges", "plane_points", "plane_along_path",
    ):
        if f'["{needed}", "workbench.' not in html:
            print(f"FAIL  viewport missing construction-plane method {needed}")
            return 1
    if 'id="construction-plane-next-select"' not in html or 'id="construction-plane-select-next"' not in html:
        print("FAIL  viewport missing persistent next-sketch plane selector")
        return 1
    session = Session()
    session.reset()
    mesh = session.mesh
    if mesh is None or len(mesh["face_frames"]) != 6 or len(mesh["edge_frames"]) != 12:
        print(
            f"FAIL  pick ids box faces={len((mesh or {}).get('face_frames', []))} "
            f"edges={len((mesh or {}).get('edge_frames', []))}"
        )
        return 1
    print("PASS  pick ids: 6 faces, 12 edges")

    for op in (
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
        "fillet",
        "chamfer",
        "shell",
        "planar_cut",
        "translate",
        "hole",
        "mirror",
        "pattern_rect",
        "pattern_circ",
        "pattern_path",
    ):
        session = Session()
        if op in MODIFY_OPS:
            session.apply("box")
        extra = {}
        if op == "pattern_circ":
            # Axis through the origin puts copies in non-overlapping quadrants.
            extra = {"count": 4, "angle_deg": 360.0, "axis_origin": [0.0, 0.0, 0.0]}
        if op == "pattern_rect":
            extra = {"count_u": 2, "count_v": 2, "spacing_u": 12.0, "spacing_v": 12.0}
        if op == "hole":
            extra = {"origin": [5.0, 5.0, 0.0], "diameter": 4.0, "depth": 10.0}
        mesh = session.apply(op, extra)
        ntri = len(mesh["indices"]) // 3
        if ntri < 1 or not mesh["manifold"]:
            print(f"FAIL  {op}: triangles={ntri} manifold={mesh['manifold']}")
            return 1
        if op == "chamfer" and abs(mesh["volume"] - 980.0) > 0.5:
            print(f"FAIL  chamfer volume {mesh['volume']} expected ~980")
            return 1
        print(
            f"PASS  {op}: triangles={ntri} edges={len(mesh['edges'])} "
            f"vol={mesh['volume']:.4f} faces={mesh['faces']}"
        )

    session = Session()
    session.apply("box")
    session.apply("fillet")
    recognized = session.apply("unfillet_recognized")
    if recognized["faces"] != 6 or abs(recognized["volume"] - 1000.0) > 0.2:
        print(f"FAIL  unfillet_recognized {recognized['faces']} {recognized['volume']}")
        return 1
    print("PASS  unfillet_recognized: 6 faces, 1000")

    session = Session()
    session.apply("box")
    session.apply("fillet")
    replayed = session.apply("unfillet_replay")
    if replayed["faces"] != 6 or abs(replayed["volume"] - 1000.0) > 0.2:
        print(f"FAIL  unfillet_replay {replayed['faces']} {replayed['volume']}")
        return 1
    print("PASS  unfillet_replay: 6 faces, 1000")

    session = Session()
    session.apply("box")
    session.apply("plane_offset", {"distance": 2.0})
    replayed = session.replay()
    if abs(replayed["plane"]["origin"][2] - 2.0) > 0.2:
        print(f"FAIL  plane offset replay {replayed['plane']}")
        return 1
    print("PASS  command log replay (offset plane z=2)")

    session = Session()
    session.apply("box")
    session.apply("translate", {"offset": [5.0, 0.0, 0.0]})
    moved = session.edit(session.log[1]["id"], {"offset": [10.0, 0.0, 0.0]})
    lo, hi = moved["bbox"]["min"][0], moved["bbox"]["max"][0]
    if abs(lo - 10.0) > 0.2 or abs(hi - 20.0) > 0.2:
        print(f"FAIL  history edit translate bbox x=[{lo}, {hi}]")
        return 1
    print("PASS  history edit translate 5→10")

    before = session.payload()
    try:
        session.edit(session.log[0]["id"], {"length": 0.0})
        print("FAIL  history edit box length=0 looked like success")
        return 1
    except HistoryReplayError:
        after = session.payload()
        if after["ok"] is not True:
            print("FAIL  last-good payload lost ok flag")
            return 1
        if abs(after["bbox"]["min"][0] - 10.0) > 0.2 or after["volume"] != before["volume"]:
            print("FAIL  failed replay mutated the last-good body")
            return 1
        if not session.dag.last_error:
            print("FAIL  failed replay did not record last_error")
            return 1
    print("PASS  failed history edit surfaces and keeps last-good body")

    session = Session()
    session.apply("box")
    mid = [10.0, 0.0, 5.0]
    session.apply("fillet", {"query": {"kind": "edge", "near": mid}, "radius": 1.0})
    edited = session.edit(session.log[1]["id"], {"radius": 0.5})
    if edited["faces"] <= 6 or not edited["manifold"]:
        print(f"FAIL  query fillet edit faces={edited['faces']}")
        return 1
    if session.log[1].get("query", {}).get("kind") != "edge":
        print("FAIL  fillet stored a pointer instead of a query")
        return 1
    print("PASS  query-based fillet edit (radius 1→0.5)")

    # Option B: edit committed params; stable semantic picks; failure stop
    session = Session()
    session.apply("box")
    session.apply("fillet", {"query": {"kind": "edge", "near": [10.0, 0.0, 5.0], "direction": [0.0, 0.0, 1.0]}, "radius": 1.0})
    session.apply(
        "press_pull",
        {
            "distance": 2.0,
            "query": {
                "kind": "face",
                "near": [10.0, 5.0, 5.0],
                "normal": [1.0, 0.0, 0.0],
                "role": "+x",
            },
        },
    )
    before_faces = session.payload()["faces"]
    grown = session.edit(session.log[0]["id"], {"length": 14.0})
    if grown["faces"] < before_faces or not grown["manifold"]:
        print(f"FAIL  upstream box edit lost fillet/press_pull faces={grown['faces']}")
        return 1
    if grown["volume"] < 1500:
        print(f"FAIL  upstream box edit volume {grown['volume']} too small")
        return 1
    # Fillet query should still be an edge query (semantic, not a pointer).
    fq = session.log[1].get("query") or {}
    if fq.get("kind") != "edge" or "near" not in fq:
        print(f"FAIL  fillet query not semantic after upstream edit {fq}")
        return 1
    pq = session.log[2].get("query") or {}
    if pq.get("role") != "+x" and (pq.get("normal") or [0])[0] <= 0:
        print(f"FAIL  press_pull face query lost +x role {pq}")
        return 1
    print("PASS  stable face/edge picks across upstream box edit")

    session = Session()
    session.apply("box")
    session.apply("chamfer", {"query": {"kind": "edge", "near": [10.0, 0.0, 5.0], "direction": [0.0, 0.0, 1.0]}, "distance": 1.0})
    ch = session.edit(session.log[0]["id"], {"length": 12.0})
    if ch["faces"] <= 6 or not ch["manifold"]:
        print(f"FAIL  chamfer not stable after box edit faces={ch['faces']}")
        return 1
    print("PASS  chamfer edge pick stable after timeline edit")

    session = Session()
    session.apply("box")
    session.apply("translate", {"offset": [5.0, 0.0, 0.0]})
    session.apply("fillet", {"query": {"kind": "edge", "near": [15.0, 0.0, 5.0], "direction": [0.0, 0.0, 1.0]}, "radius": 1.0})
    before = session.payload()
    try:
        session.edit(session.log[0]["id"], {"length": 0.0})
        print("FAIL  mid-chain failure looked like success")
        return 1
    except HistoryReplayError:
        after = session.payload()
        if abs(after["volume"] - before["volume"]) > 0.1:
            print("FAIL  failure did not keep last-good body")
            return 1
        if not session.dag.last_error:
            print("FAIL  failure missing last_error")
            return 1
        if not session.dag.failed_at or session.dag.failed_at.get("op") != "box":
            print(f"FAIL  failure did not stop at box step {session.dag.failed_at}")
            return 1
        # Params restored (last-good graph): box length still 10.
        box_len = (session.log[0].get("params") or {}).get("length")
        if abs(float(box_len) - 10.0) > 1e-6:
            print(f"FAIL  failed edit mutated committed params length={box_len}")
            return 1
    print("PASS  replay failure stops at step, keeps last-good body")

    session = Session()
    sketched = session.apply("sketch")
    if not sketched.get("sketch") or sketched["sketch"].get("status") not in (
        "solved",
        "underconstrained",
    ):
        print(f"FAIL  sketch node {sketched.get('sketch')}")
        return 1
    extruded = session.apply("sketch_extrude", {"distance": 4.0})
    if abs(extruded["volume"] - 128.0) > 1.0 or not extruded["manifold"]:
        print(f"FAIL  sketch_extrude vol={extruded['volume']}")
        return 1
    print("PASS  sketch extrude via safe.py vol=128")
    revolved = session.apply("sketch_revolve")
    if revolved["volume"] < 10 or not revolved["manifold"]:
        print(f"FAIL  sketch_revolve vol={revolved['volume']}")
        return 1
    print(f"PASS  sketch revolve via safe.py vol={revolved['volume']:.3f}")

    session = Session()
    def press_pull_state(target):
        return (
            target.save_document(),
            copy.deepcopy(target.dag.selection),
            tuple(target.dag.order),
            target.dag.body.volume() if target.dag.body is not None else None,
        )

    def press_pull_rejected(target, params, label):
        before = press_pull_state(target)
        try:
            target.apply("press_pull", params)
        except HistoryReplayError:
            pass
        else:
            print(f"FAIL  press_pull accepted {label}")
            return False
        if press_pull_state(target) != before:
            print(f"FAIL  press_pull {label} mutated session state")
            return False
        return True

    guard = Session()
    guard_mesh = guard.mesh
    plus_x = next(frame for frame in guard_mesh["face_frames"] if frame["normal"][0] > 0.99)
    valid_query = {
        "kind": "face",
        "near": list(plus_x["centroid"]),
        "normal": list(plus_x["normal"]),
    }
    invalid_inputs = [
        ({}, "missing distance and face"),
        ({"distance": 3.0}, "missing face"),
        ({"distance": 3.0, "query": {"kind": "edge", "near": [10, 5, 5], "normal": [1, 0, 0]}}, "edge query"),
        ({"distance": 3.0, "query": {"kind": "face", "near": [10, 5], "normal": [1, 0, 0]}}, "short face query"),
        ({"distance": 3.0, "query": {"kind": "face", "near": [math.nan, 5, 5], "normal": [1, 0, 0]}}, "non-finite face query"),
        ({"distance": 3.0, "query": {"kind": "face", "near": [10, 5, 5], "normal": [0, 0, 0]}}, "zero face normal"),
        ({"distance": math.nan, "query": valid_query}, "NaN distance"),
        ({"distance": math.inf, "query": valid_query}, "infinite distance"),
        ({"distance": True, "query": valid_query}, "boolean distance"),
        ({"distance": 0.0, "query": valid_query}, "zero distance"),
        ({"distance": 5e-7, "query": valid_query}, "sub-kernel distance"),
    ]
    for params, label in invalid_inputs:
        if not press_pull_rejected(guard, params, label):
            return 1
    guard.select("face", plus_x["id"])
    if not press_pull_rejected(guard, {}, "missing distance with selected face"):
        return 1
    guard.select("edge", 0)
    if not press_pull_rejected(guard, {"distance": 3.0}, "edge selection"):
        return 1
    before_invalid_selection = copy.deepcopy(guard.dag.selection)
    try:
        guard.select("face", len(guard_mesh["face_frames"]))
    except ValueError:
        pass
    else:
        print("FAIL  out-of-range face selection was accepted")
        return 1
    if guard.dag.selection != before_invalid_selection:
        print("FAIL  rejected out-of-range face selection mutated selection")
        return 1

    assembly_guard = Session()
    assembly_guard.assembly_action("slider")
    if not press_pull_rejected(assembly_guard, {"distance": 3.0, "query": valid_query}, "assembly display"):
        return 1

    selected_positive = Session()
    selected_positive.select("face", next(
        frame["id"] for frame in selected_positive.mesh["face_frames"] if frame["normal"][0] > 0.99
    ))
    positive = selected_positive.apply("press_pull", {"distance": 3.0})
    if abs(positive["volume"] - 1300.0) > 1.0:
        print(f"FAIL  selected-face press_pull +3 volume={positive['volume']}")
        return 1
    selected_negative = Session()
    selected_negative.select("face", next(
        frame["id"] for frame in selected_negative.mesh["face_frames"] if frame["normal"][0] > 0.99
    ))
    negative = selected_negative.apply("press_pull", {"distance": -2.0})
    if abs(negative["volume"] - 800.0) > 1.0:
        print(f"FAIL  selected-face press_pull -2 volume={negative['volume']}")
        return 1

    acceptance = Session()
    acceptance.apply("box", {"length": 4.0, "width": 3.0, "height": 2.0})
    if abs(acceptance.payload()["volume"] - 24.0) > 1e-8:
        print(f"FAIL  acceptance box 4x3x2 volume={acceptance.payload()['volume']}")
        return 1
    box_id = acceptance.log[-1]["id"]
    resized = acceptance.edit(box_id, {"length": 5.0})
    if abs(resized["volume"] - 30.0) > 1e-8:
        print(f"FAIL  acceptance box edit volume={resized['volume']}")
        return 1
    positive_x = next(frame for frame in acceptance.mesh["face_frames"] if frame["normal"][0] > 0.99)
    positions = acceptance.mesh["positions"]
    indices = acceptance.mesh["indices"]
    triangle_faces = acceptance.mesh["tri_face_ids"]
    face_area = 0.0
    for triangle, face_id in enumerate(triangle_faces):
        if face_id != positive_x["id"]:
            continue
        vertex_ids = indices[triangle * 3 : triangle * 3 + 3]
        points = [positions[index * 3 : index * 3 + 3] for index in vertex_ids]
        left = [points[1][axis] - points[0][axis] for axis in range(3)]
        right = [points[2][axis] - points[0][axis] for axis in range(3)]
        cross = (
            left[1] * right[2] - left[2] * right[1],
            left[2] * right[0] - left[0] * right[2],
            left[0] * right[1] - left[1] * right[0],
        )
        face_area += math.sqrt(sum(component * component for component in cross)) / 2.0
    if abs(face_area - 6.0) > 1e-8:
        print(f"FAIL  acceptance +X face area={face_area}")
        return 1
    history_before_press = len(acceptance.log)
    acceptance.select("face", positive_x["id"])
    accepted = acceptance.apply("press_pull", {"distance": 5.0 / 3.0})
    if (
        abs(accepted["volume"] - 40.0) > 1e-8
        or abs(accepted["volume"] - 42.0) < 1e-8
        or len(acceptance.log) != history_before_press + 1
    ):
        print(
            f"FAIL  acceptance press_pull volume={accepted['volume']} "
            f"history={len(acceptance.log) - history_before_press}"
        )
        return 1
    edited_acceptance = acceptance.edit(acceptance.log[-1]["id"], {"distance": 2.5})
    if abs(edited_acceptance["volume"] - 45.0) > 1e-8:
        print(f"FAIL  acceptance press_pull edit volume={edited_acceptance['volume']}")
        return 1
    saved_acceptance = acceptance.save_document()
    reopened_acceptance = Session()
    reopened = reopened_acceptance.load_document(saved_acceptance)
    if abs(reopened["volume"] - 45.0) > 1e-8 or reopened_acceptance.log != acceptance.log:
        print(f"FAIL  press_pull save/reopen volume={reopened['volume']}")
        return 1

    rollback = Session()
    rollback_doc = rollback.save_document()
    rollback_before = press_pull_state(rollback)
    original_press_pull = rollback.dag.safe.press_pull

    def fail_press_pull(*args, **kwargs):
        raise RuntimeError("injected press_pull failure")

    rollback.dag.safe.press_pull = fail_press_pull
    try:
        rollback.select("face", next(
            frame["id"] for frame in rollback.mesh["face_frames"] if frame["normal"][0] > 0.99
        ))
        rollback_before = press_pull_state(rollback)
        try:
            rollback.apply("press_pull", {"distance": 3.0})
            print("FAIL  injected press_pull failure looked successful")
            return 1
        except HistoryReplayError:
            pass
    finally:
        rollback.dag.safe.press_pull = original_press_pull
    if (
        rollback.save_document() != rollback_doc
        or rollback.dag.selection != rollback_before[1]
        or tuple(rollback.dag.order) != rollback_before[2]
        or abs(rollback.dag.body.volume() - rollback_before[3]) > 1e-8
    ):
        print("FAIL  failed press_pull did not roll back last-good body")
        return 1
    reopened_rollback = Session()
    reopened_rollback.load_document(rollback_doc)
    if abs(reopened_rollback.payload()["volume"] - 1000.0) > 1e-8:
        print("FAIL  failed press_pull rollback document did not reopen")
        return 1
    print("PASS  press_pull explicit input, signed selection, 4x3x2 acceptance, rollback, and reopen")

    session = Session()
    session.apply("box")
    pulled = session.apply(
        "press_pull",
        {"distance": 3.0, "query": {"kind": "face", "near": [10.0, 5.0, 5.0], "normal": [1.0, 0.0, 0.0]}},
    )
    if abs(pulled["volume"] - 1300.0) > 1.0 or not pulled["manifold"]:
        print(f"FAIL  press_pull vol={pulled['volume']}")
        return 1
    edited = session.edit(session.log[-1]["id"], {"distance": 5.0})
    if abs(edited["volume"] - 1500.0) > 1.0:
        print(f"FAIL  press_pull edit vol={edited['volume']}")
        return 1
    before = session.payload()
    try:
        session.edit(session.log[-1]["id"], {"distance": 0.0})
        print("FAIL  press_pull distance=0 looked like success")
        return 1
    except HistoryReplayError:
        after = session.payload()
        if abs(after["volume"] - before["volume"]) > 0.1:
            print("FAIL  failed press_pull mutated last-good body")
            return 1
    print("PASS  press_pull grow 3→5 and failed edit keeps last-good body")

    session = Session()
    session.apply("plane_mid")
    session.apply("axis_points")
    session.apply("point_xyz")
    sketched = session.apply("sketch")
    works = sketched.get("works") or {}
    if "midplane" not in (works.get("planes") or {}) or "axis-pts" not in (works.get("axes") or {}):
        print(f"FAIL  work features missing {works}")
        return 1
    if sketched["plane"].get("name") != "midplane":
        print(f"FAIL  sketch did not reference midplane {sketched['plane']}")
        return 1
    print("PASS  sketch references named midplane; axes/points persist")

    for needed in (
        "revolute",
        "slider",
        "rigid",
        "cylindrical",
        "spherical",
        "pin_slot",
        "planar",
    ):
        if f'data-asm="{needed}"' not in html:
            print(f"FAIL  viewport missing joint demo {needed}")
            return 1
    if 'data-op="chamfer"' not in html:
        print("FAIL  viewport missing chamfer")
        return 1
    session = Session()
    revolute = session.assembly_action("revolute")
    usda = (revolute.get("assembly") or {}).get("usda") or ""
    if "PhysicsRevoluteJoint" not in usda or "PhysicsDriveAPI:angular" not in usda:
        print("FAIL  revolute demo did not author UsdPhysics prims")
        return 1
    arm0 = next(p for p in revolute["assembly"]["parts"] if p["id"] == "arm")
    driven = session.assembly_action("drive", {"joint": "hinge", "start": 0, "end": 90, "steps": 2})
    arm1 = next(p for p in driven["assembly"]["parts"] if p["id"] == "arm")
    if abs(arm1["bbox"]["min"][1] - 5.0) > 0.3 or arm1["bbox"]["max"][1] < 12.0:
        print(f"FAIL  revolute drive bbox {arm1['bbox']}")
        return 1
    if abs(arm0["bbox"]["max"][0] - arm1["bbox"]["max"][0]) < 2.0:
        print("FAIL  revolute drive did not swing the arm")
        return 1
    print("PASS  revolute Drive 0→90 via Pinocchio FK")

    slider = session.assembly_action("slider")
    session.assembly_action("drive", {"joint": "rail", "start": 0, "end": 5, "steps": 2})
    block = next(p for p in session.payload()["assembly"]["parts"] if p["id"] == "slide")
    if abs(block["bbox"]["min"][0] - 14.0) > 0.3:
        print(f"FAIL  slider drive bbox {block['bbox']}")
        return 1
    print("PASS  slider Drive 0→5 via Pinocchio FK")

    rigid = session.assembly_action("rigid")
    if "PhysicsFixedJoint" not in (rigid["assembly"]["usda"] or ""):
        print("FAIL  rigid demo missing PhysicsFixedJoint")
        return 1
    print("PASS  rigid / Fusion Rigid authored as PhysicsFixedJoint")

    cyl = session.assembly_action("cylindrical")
    session.assembly.set_q("cyl", 90.0, slide=2.0)
    arm = next(p for p in session.payload()["assembly"]["parts"] if p["id"] == "arm")
    if arm["bbox"]["min"][2] < 1.5 or arm["bbox"]["max"][1] < 12.0:
        print(f"FAIL  cylindrical drive bbox {arm['bbox']}")
        return 1
    print("PASS  cylindrical (coaxial revolute+prismatic) drives")

    ball = session.assembly_action("spherical")
    usda = ball["assembly"]["usda"] or ""
    if "PhysicsSphericalJoint" not in usda:
        print("FAIL  spherical demo missing PhysicsSphericalJoint")
        return 1
    if "PhysicsDriveAPI:rotX" not in usda or "PhysicsDriveAPI:rotZ" not in usda:
        print("FAIL  spherical demo missing 3-DOF DriveAPI targets")
        return 1
    session.assembly.set_q("ball", rpy=(40.0, 0.0, 0.0))
    bx = next(p for p in session.payload()["assembly"]["parts"] if p["id"] == "arm")["bbox"]
    session.assembly.set_q("ball", rpy=(0.0, 40.0, 0.0))
    by = next(p for p in session.payload()["assembly"]["parts"] if p["id"] == "arm")["bbox"]
    session.assembly.set_q("ball", rpy=(0.0, 0.0, 40.0))
    bz = next(p for p in session.payload()["assembly"]["parts"] if p["id"] == "arm")["bbox"]
    poses = {tuple(bx["min"] + bx["max"]), tuple(by["min"] + by["max"]), tuple(bz["min"] + bz["max"])}
    if len(poses) != 3:
        print(f"FAIL  ball 3-DOF poses not distinct {bx} {by} {bz}")
        return 1
    driven = session.assembly_action(
        "drive_ball", {"joint": "ball", "start": [0, 0, 0], "end": [20, 30, 40], "steps": 2}
    )
    tgt = next(j for j in driven["assembly"]["joints"] if j["id"] == "ball")["target"]
    if not isinstance(tgt, list) or abs(tgt[2] - 40.0) > 0.5:
        print(f"FAIL  ball drive_ball target {tgt}")
        return 1
    print("PASS  ball / spherical 3-DOF Drive (rx/ry/rz) via Pinocchio FK")

    pin = session.assembly_action("pin_slot")
    usda = (pin.get("assembly") or {}).get("usda") or ""
    if "PhysicsRevoluteJoint" not in usda or "PhysicsPrismaticJoint" not in usda:
        print("FAIL  pin_slot demo missing revolute+prismatic authoring")
        return 1
    session.assembly.set_q("pinslot", 90.0, slide=3.0)
    arm = next(p for p in session.payload()["assembly"]["parts"] if p["id"] == "arm")
    if arm["bbox"]["max"][1] < 12.0:
        print(f"FAIL  pin_slot rotate bbox {arm['bbox']}")
        return 1
    print("PASS  pin_slot (rotate Z + slide X) drives")

    planar = session.assembly_action("planar")
    usda = (planar.get("assembly") or {}).get("usda") or ""
    if "PhysicsJoint" not in usda:
        print("FAIL  planar demo missing PhysicsJoint D6 authoring")
        return 1
    session.assembly.set_q("plane", 45.0, slide=2.0, slide_y=1.0)
    planar_state = session.payload()["assembly"]
    plate = next(p for p in planar_state["parts"] if p["id"] == "plate")
    planar_joint = next(j for j in planar_state["joints"] if j["id"] == "plane")
    root2 = math.sqrt(0.5)
    xform = plate["xform"]
    if (
        abs(xform[0][0] - root2) > 1e-6
        or abs(xform[1][0] - root2) > 1e-6
        or abs(xform[0][3] - 12.0) > 1e-6
        or abs(xform[1][3] - 6.0) > 1e-6
        or abs(plate["bbox"]["min"][0] - (12.0 - 3.0 * root2)) > 0.1
        or abs(plate["bbox"]["max"][0] - (12.0 + 4.0 * root2)) > 0.1
        or planar_joint["dof"] != 3
    ):
        print(f"FAIL  planar slide bbox {plate['bbox']}")
        return 1
    print("PASS  planar XY translation + normalized Z rotation with 3 DOF")

    session = Session()
    session.apply("box")
    session.apply("sketch")
    session.sketch_action("spline", {"points": [[0, 2], [3, 0], [6, 2], [3, 4]], "closed": True})
    session.sketch_action("project", {"edge_ids": [0, 1], "body_id": session.dag.active_body_id,
                                       "topology_revision": session.dag.topology_revision})
    sk = session.payload().get("sketch") or {}
    if not sk.get("splines") or not sk.get("projected"):
        print(f"FAIL  sketch spline/project missing {sk.keys()}")
        return 1
    print("PASS  sketch spline + projected edges")
    if check_sketch_tools():
        return 1
    if check_workbench():
        return 1
    if check_interference():
        return 1
    if check_forms():
        return 1
    print("viewport session ops tessellated via safe.py only")
    return 0


def check_sketch_tools() -> int:
    session = Session()
    result = session.sketch_action("arc_center_point", {
        "center": [10, 0], "start": [12, 0], "end_angle_point": [10, 2],
    })
    if result.get("ok") is False:
        print(f"FAIL  sketch tools arc: {result.get('error')}")
        return 1
    arc_id = next(iter(result["sketch"]["arcs"]))
    result = session.sketch_action("move_copy", {"ids": [arc_id], "rotation": 90, "copy": True})
    arcs = (result.get("sketch") or {}).get("arcs") or {}
    copied = next((row for eid, row in arcs.items() if eid != arc_id), {})
    sample = (copied.get("samples3") or [[]])[0]
    if result.get("ok") is False or len(sample) != 3 or any(abs(a-b) > 1e-6 for a, b in zip(sample, [0, 12, 0])):
        print("FAIL  sketch tools dispatch, degree conversion, or world-space samples")
        return 1
    before = session.save_document()
    invalid = session.sketch_action("conic", {"start": [0, 0], "end": [2, 0], "apex": [1, 1], "rho": 1})
    if invalid.get("ok") is not False or session.save_document() != before:
        print("FAIL  sketch tools invalid-input transaction")
        return 1
    print("PASS  sketch tools dispatch, degree angles, world samples, and transactional rejection")
    return 0


def check_forms() -> int:
    session = Session()
    initial_body_ids = set(session.dag.bodies)
    session.form_action({"action": "apply", "op": "form_box", "params": {}})
    fid = session.dag.active_form_id
    session.form_action({"action": "apply", "op": "form_modify", "params": {
        "form_id": fid, "command": "edit_form", "vertex_ids": [0], "translate": [-.1, 0, 0],
    }})
    before = session.save_document()
    try:
        session.form_action({"action": "apply", "op": "form_modify", "params": {
            "form_id": fid, "command": "edit_form", "vertex_ids": [999],
        }})
    except HistoryReplayError as exc:
        if "vertex selection: index out of range" not in str(exc):
            raise
    else:
        raise AssertionError("invalid form edit succeeded")
    if session.save_document() != before:
        raise AssertionError("failed form command changed the document or undo state")
    session.form_action({"action": "apply", "op": "form_to_brep", "params": {"form_id": fid}})
    if (session.dag.forms or len(session.dag.bodies) != len(initial_body_ids) + 1
            or not initial_body_ids.issubset(session.dag.bodies)
            or session.dag.body.backend != "occt"):
        raise AssertionError("form conversion did not create a native solid")
    session.undo()
    if fid not in session.dag.forms:
        raise AssertionError("undo did not restore form")
    session.redo()
    document = session.save_document()
    reopened = Session()
    reopened.load_document(document)
    if reopened.save_document()["integrity"]["digest"] != document["integrity"]["digest"]:
        raise AssertionError("form document roundtrip changed digest")
    print("PASS  form box/edit/convert, undo/redo, document roundtrip, and failed-command atomicity")
    return 0


def check_workbench() -> int:
    def rejected(label, operation) -> bool:
        try:
            operation()
        except (ValueError, HistoryReplayError, JointError):
            return True
        except Exception as exc:
            print(f"FAIL  {label} raised unexpected {type(exc).__name__}: {exc}")
            return False
        print(f"FAIL  {label} was accepted")
        return False

    session = Session()
    session.apply("plane_xy")
    session.sketch_action("line", {"a": [0, 0], "b": [4, 0]})
    box_id = session.log[0]["id"]
    session.set_document_name("Workbench roundtrip")
    session.set_material({"name": "Aluminum", "density_kg_m3": 2700.0})
    session.capture_component(
        {"id": "root", "name": "Root block", "material": {"name": "Aluminum", "density_kg_m3": 2700.0}}
    )
    session.edit(box_id, {"length": 2.0, "width": 2.0, "height": 2.0})
    session.capture_component(
        {
            "id": "arm",
            "name": "Link",
            "parent": "root",
            "joint_id": "hinge",
            "kind": "revolute",
            "origin": [4.0, 0.0, 0.0],
            "axis": [0.0, 0.0, 1.0],
            "lower": -90.0,
            "upper": 90.0,
            "material": {"name": "Steel", "density_kg_m3": 7850.0},
        }
    )
    session.assembly_action(
        "drive", {"joint": "hinge", "start": 0.0, "end": 35.0, "steps": 2}
    )
    session.capture_component(
        {
            "id": "cap",
            "name": "Cap",
            "parent": "arm",
            "joint_id": "cap_mount",
            "kind": "fixed",
            "origin": [4.0, 0.0, 0.0],
            "axis": [0.0, 0.0, 1.0],
            "material": {"name": "Steel", "density_kg_m3": 7850.0},
        }
    )
    document = session.save_document()
    restored = Session()
    restored.load_document(copy.deepcopy(document))
    restored_document = restored.save_document()
    restored_joint = next(j for j in restored_document["assembly"]["joints"] if j["id"] == "hinge")
    if (
        restored_document["name"] != document["name"]
        or restored_document["history"] != document["history"]
        or restored_document["components"][0]["material"] != document["components"][0]["material"]
        or abs(restored_joint["target"] - 35.0) > 1e-8
        or restored.dag.current_sketch() is None
        or restored.dag.nodes[restored.dag.sketch_node_id()].params.get("plane_ref") != "world-xy"
    ):
        print("FAIL  document roundtrip lost sketch reference, material, or joint target")
        return 1
    print("PASS  versioned document roundtrip preserves sketch, assembly, material, and joint target")

    empty_document = copy.deepcopy(document)
    empty_document["history"] = []
    empty_document["version"] = LEGACY_DOCUMENT_VERSION
    empty_document.pop("integrity", None)
    empty_session = Session()
    empty_session.load_document(empty_document)
    if empty_session.dag.order or empty_session.assembly is None or empty_session.payload()["assembly"] is None:
        print("FAIL  empty modeling history silently reset the imported assembly")
        return 1
    print("PASS  empty document history retains its imported assembly")

    before_invalid_import = restored.save_document()
    bad_history = copy.deepcopy(document)
    bad_history["history"][0]["op"] = "unknown_operation"
    bad_history["integrity"]["digest"] = _document_content_digest(bad_history)
    if not rejected("invalid document history", lambda: restored.load_document(bad_history)):
        return 1
    if restored.save_document() != before_invalid_import:
        print("FAIL  invalid document import changed live state")
        return 1
    bad_transform = copy.deepcopy(document)
    bad_transform["assembly"]["parts"][1]["local_from_joint"][0][3] = "NaN"
    bad_transform["integrity"]["digest"] = _document_content_digest(bad_transform)
    if not rejected("numeric-string document transform", lambda: restored.load_document(bad_transform)):
        return 1
    if restored.save_document() != before_invalid_import:
        print("FAIL  invalid transform import changed live state")
        return 1
    bad_graph = copy.deepcopy(document)
    bad_graph["assembly"]["joints"][0]["parent"] = "cap"
    if not rejected("cyclic assembly import", lambda: restored.load_document(bad_graph)):
        return 1
    bad_parent = copy.deepcopy(document)
    duplicate = copy.deepcopy(bad_parent["assembly"]["joints"][0])
    duplicate["id"] = "duplicate_parent"
    bad_parent["assembly"]["joints"].append(duplicate)
    if not rejected("duplicate assembly parent import", lambda: restored.load_document(bad_parent)):
        return 1
    before_invalid_input = restored.save_document()
    if not rejected(
        "zero joint axis",
        lambda: restored.capture_component(
            {"id": "bad_axis", "parent": "root", "kind": "revolute", "axis": [0.0, 0.0, 0.0]}
        ),
    ):
        return 1
    if not rejected(
        "reversed joint limits",
        lambda: restored.capture_component(
            {
                "id": "bad_limits",
                "parent": "root",
                "kind": "revolute",
                "lower": 10.0,
                "upper": -10.0,
            }
        ),
    ):
        return 1
    if not rejected(
        "non-numeric drive input",
        lambda: restored.assembly_action(
            "drive", {"joint": "hinge", "start": "NaN", "end": 10.0, "steps": 2}
        ),
    ):
        return 1
    if not rejected(
        "excessive drive steps",
        lambda: restored.assembly_action(
            "drive", {"joint": "hinge", "start": 0.0, "end": 10.0, "steps": 1000000}
        ),
    ):
        return 1
    if not rejected(
        "negative drive steps",
        lambda: restored.assembly_action(
            "drive", {"joint": "hinge", "start": 0.0, "end": 10.0, "steps": -1}
        ),
    ):
        return 1
    if not rejected(
        "numeric-string joint axis",
        lambda: restored.capture_component(
            {
                "id": "bad_axis_value",
                "parent": "root",
                "kind": "revolute",
                "axis": [0.0, "NaN", 1.0],
            }
        ),
    ):
        return 1
    if not rejected(
        "numeric-string joint transform",
        lambda: restored.capture_component(
            {
                "id": "bad_origin",
                "parent": "root",
                "kind": "revolute",
                "origin": ["NaN", 0.0, 0.0],
            }
        ),
    ):
        return 1
    if not rejected(
        "numeric-string set_q input",
        lambda: restored.assembly_action(
            "set_q", {"joint": "hinge", "value": "NaN"}
        ),
    ):
        return 1
    if not rejected(
        "non-finite spherical RPY input",
        lambda: restored.assembly_action(
            "drive_ball", {"joint": "hinge", "start": [0.0, float("nan"), 0.0]}
        ),
    ):
        return 1
    if restored.save_document() != before_invalid_input:
        print("FAIL  invalid assembly input changed live state")
        return 1
    spherical = Session()
    spherical.assembly_action("spherical")
    spherical_before = spherical.save_document()
    if not rejected(
        "numeric-string spherical RPY",
        lambda: spherical.assembly_action(
            "set_q", {"joint": "ball", "rpy": [0.0, "NaN", 0.0]}
        ),
    ):
        return 1
    if spherical.save_document() != spherical_before:
        print("FAIL  invalid RPY changed spherical assembly state")
        return 1
    print("PASS  graph/import validation and invalid-input state preservation")

    safe = restored.dag.safe
    cube = safe.box((0.0, 0.0, 0.0), 10.0, 10.0, 10.0)
    cube_properties = safe.measure_solid(cube)
    if cube.backend == "occt":
        if (
            not cube_properties.get("available")
            or abs(cube_properties["volume_mm3"] - 1000.0) > 1e-6
            or any(abs(cube_properties["centroid_mm"][i] - 5.0) > 1e-6 for i in range(3))
        ):
            print(f"FAIL  OCCT cube mass properties {cube_properties}")
            return 1
        print("PASS  OCCT cube volume and centroid")
    elif cube_properties.get("available"):
        print(f"FAIL  non-OCCT cube unexpectedly reported exact mass properties {cube_properties}")
        return 1
    else:
        print("PASS  non-OCCT cube reports mass properties unavailable")
    cube_session = Session()
    cube_session.set_material({"name": "Test material", "density_kg_m3": 1000.0})
    cube_mass = cube_session.payload()["physical"]["part"]
    if cube_session.dag.body.backend == "occt":
        if not cube_mass.get("available") or abs(cube_mass["mass_kg"] - 0.001) > 1e-9:
            print(f"FAIL  known cube mass {cube_mass}")
            return 1
        print("PASS  known cube mass from density and B-Rep volume")
    elif cube_mass.get("available"):
        print(f"FAIL  non-OCCT cube mass unexpectedly available {cube_mass}")
        return 1

    left = safe.box((0.0, 0.0, 0.0), 2.0, 2.0, 2.0)
    right = safe.box((2.0, 0.0, 0.0), 1.0, 1.0, 1.0)
    asymmetric = safe.boolean_union(left, right)
    asym_properties = safe.measure_solid(asymmetric)
    if asymmetric.backend == "occt":
        center = asym_properties.get("centroid_mm") or []
        if (
            not asym_properties.get("available")
            or abs(asym_properties["volume_mm3"] - 9.0) > 1e-6
            or len(center) != 3
            or abs(center[0] - 10.5 / 9.0) > 1e-6
            or abs(center[1] - 8.5 / 9.0) > 1e-6
            or abs(center[2] - 8.5 / 9.0) > 1e-6
            or all(abs(center[i] - [1.5, 1.0, 1.0][i]) <= 1e-6 for i in range(3))
        ):
            print(f"FAIL  asymmetric solid centroid is not its geometric centroid: {asym_properties}")
            return 1
        print("PASS  asymmetric OCCT centroid differs from bounding-box center")
    elif asym_properties.get("available"):
        print(f"FAIL  approximate USD geometry reported mass properties {asym_properties}")
        return 1
    else:
        print("PASS  unsupported asymmetric USD geometry reports mass properties unavailable")

    physical = Session()
    physical.edit(physical.log[0]["id"], {"length": 2.0, "width": 2.0, "height": 2.0})
    physical.capture_component(
        {"id": "base", "material": {"name": "Light", "density_kg_m3": 1000.0}}
    )
    physical.edit(physical.log[0]["id"], {"length": 1.0, "width": 1.0, "height": 1.0})
    physical.capture_component(
        {
            "id": "arm",
            "parent": "base",
            "joint_id": "turn",
            "kind": "revolute",
            "origin": [4.0, 0.0, 0.0],
            "axis": [0.0, 0.0, 1.0],
            "material": {"name": "Dense", "density_kg_m3": 2000.0},
        }
    )
    physical_bodies = {
        "base": physical.component_bodies["base"],
        "arm": physical.component_bodies["arm"],
        "modeled": physical.dag.body,
    }
    physical_expected = {
        "base": (8.0, [1.0, 1.0, 1.0]),
        "arm": (1.0, [0.5, 0.5, 0.5]),
        "modeled": (1.0, [0.5, 0.5, 0.5]),
    }
    physical_fallbacks = {
        "base": {"available": True, "volume_mm3": 8.0, "centroid_mm": [1.0, 1.0, 1.0], "backend": "test"},
        "arm": {"available": True, "volume_mm3": 1.0, "centroid_mm": [0.5, 0.5, 0.5], "backend": "test"},
        "modeled": {"available": True, "volume_mm3": 1.0, "centroid_mm": [0.5, 0.5, 0.5], "backend": "test"},
    }
    physical_measurements = {}
    physical_fallback_keys = []
    for key, body in physical_bodies.items():
        measured = safe.measure_solid(body)
        if body.backend == "occt" and measured.get("available") and measured.get("backend") == "occt":
            volume, centroid = physical_expected[key]
            if (
                abs(measured["volume_mm3"] - volume) > 1e-6
                or any(abs(measured["centroid_mm"][i] - centroid[i]) > 1e-6 for i in range(3))
            ):
                print(f"FAIL  native OCCT {key} component measurement {measured}")
                return 1
            physical_measurements[key] = measured
        else:
            physical_measurements[key] = physical_fallbacks[key]
            physical_fallback_keys.append(key)
    physical_measurement_label = (
        f"isolated math fallback for {', '.join(physical_fallback_keys)}"
        if physical_fallback_keys
        else "native OCCT"
    )
    physical._measurement_cache = {
        id(body): physical_measurements[key]
        for key, body in physical_bodies.items()
    }
    physical._surface_measurement = None
    initial = physical.payload()["physical"]["assembly"]
    if (
        not initial["available"]
        or abs(initial["mass_kg"] - 1e-5) > 1e-12
        or any(abs(initial["centroid_mm"][i] - [1.7, 0.9, 0.9][i]) > 1e-8 for i in range(3))
    ):
        print(f"FAIL  unequal-density assembly mass/COM {initial}")
        return 1
    physical.assembly_action(
        "drive", {"joint": "turn", "start": 0.0, "end": 90.0, "steps": 2}
    )
    rotated = physical.payload()["physical"]["assembly"]
    if (
        not rotated["available"]
        or abs(rotated["mass_kg"] - 1e-5) > 1e-12
        or any(abs(rotated["centroid_mm"][i] - [1.5, 0.9, 0.9][i]) > 1e-8 for i in range(3))
    ):
        print(f"FAIL  driven assembly COM transform {rotated}")
        return 1
    print(
        "PASS  unequal-density two-part mass/COM and joint-driven centroid transform "
        f"({physical_measurement_label})"
    )

    planar = Session()
    planar.assembly_action("planar")
    planar_bodies = {
        "base": planar.component_bodies["base"],
        "plate": planar.component_bodies["plate"],
        "modeled": planar.dag.body,
    }
    planar_expected = {
        "base": (200.0, [5.0, 5.0, 1.0]),
        "plate": (12.0, [2.0, 1.5, 0.5]),
        "modeled": (1000.0, [5.0, 5.0, 5.0]),
    }
    planar_fallbacks = {
        "base": {"available": True, "volume_mm3": 200.0, "centroid_mm": [5.0, 5.0, 1.0], "backend": "test"},
        "plate": {"available": True, "volume_mm3": 12.0, "centroid_mm": [2.0, 1.5, 0.5], "backend": "test"},
        "modeled": {"available": True, "volume_mm3": 1000.0, "centroid_mm": [5.0, 5.0, 5.0], "backend": "test"},
    }
    planar_measurements = {}
    planar_fallback_keys = []
    for key, body in planar_bodies.items():
        measured = safe.measure_solid(body)
        if body.backend == "occt" and measured.get("available") and measured.get("backend") == "occt":
            volume, centroid = planar_expected[key]
            if (
                abs(measured["volume_mm3"] - volume) > 1e-6
                or any(abs(measured["centroid_mm"][i] - centroid[i]) > 1e-6 for i in range(3))
            ):
                print(f"FAIL  native OCCT planar {key} measurement {measured}")
                return 1
            planar_measurements[key] = measured
        else:
            planar_measurements[key] = planar_fallbacks[key]
            planar_fallback_keys.append(key)
    planar_measurement_label = (
        f"isolated math fallback for {', '.join(planar_fallback_keys)}"
        if planar_fallback_keys
        else "native OCCT"
    )
    planar._measurement_cache = {
        id(body): planar_measurements[key]
        for key, body in planar_bodies.items()
    }
    planar._surface_measurement = None
    planar.assembly.set_q("plane", 0.0, slide=2.0, slide_y=1.0)
    planar_before = planar.payload()["physical"]["assembly"]["centroid_mm"]
    planar.assembly_action(
        "drive", {"joint": "plane", "start": 0.0, "end": 45.0, "steps": 2}
    )
    planar_state = planar.payload()
    plate_centroid = next(
        row for row in planar_state["physical"]["assembly"]["components"] if row["id"] == "plate"
    )["centroid_world_mm"]
    planar_after = planar_state["physical"]["assembly"]["centroid_mm"]
    expected_plate = [12.0 + 0.5 * math.sqrt(0.5), 6.0 + 3.5 * math.sqrt(0.5), 2.5]
    if (
        any(abs(plate_centroid[i] - expected_plate[i]) > 1e-8 for i in range(3))
        or all(abs(planar_after[i] - planar_before[i]) <= 1e-8 for i in range(3))
    ):
        print(f"FAIL  planar nonzero rotation did not transform COM: {planar_before} -> {planar_after}")
        return 1
    print(
        "PASS  planar joint rotation transforms part centroid and assembly COM "
        f"({planar_measurement_label})"
    )

    chain = _joints.Assembly("rest-frame-chain")
    chain.add_part("root", safe.box((0, 0, 0), 1, 1, 1))
    middle_rotation = _joints.pin.rpy.rpyToMatrix(0.0, 0.0, math.pi / 6.0)
    chain.add_part(
        "middle",
        safe.box((0, 0, 0), 1, 1, 1),
        local_from_joint=_joints.pin.SE3(middle_rotation, _joints.np.array([1.0, 2.0, 0.0])),
    )
    chain.add_part(
        "tip",
        safe.box((0, 0, 0), 1, 1, 1),
        local_from_joint=_joints.pin.SE3.Identity(),
    )
    chain.add_joint("root_hinge", "revolute", "root", "middle", origin=[0, 0, 0])
    chain.add_joint("tip_hinge", "revolute", "middle", "tip", origin=[1, 2, 0])
    chain.build()
    chain.set_q("root_hinge", 90.0)
    middle_pose = chain.parts["middle"].xform
    tip_pose = chain.parts["tip"].xform
    if (
        any(abs(middle_pose.translation[i] - [-2.0, 1.0, 0.0][i]) > 1e-6 for i in range(3))
        or any(
            abs(middle_pose.rotation[i, 0] - [-0.5, math.sqrt(3.0) / 2.0, 0.0][i]) > 1e-6
            for i in range(3)
        )
        or any(abs(tip_pose.translation[i] - [-2.0, 1.0, 0.0][i]) > 1e-6 for i in range(3))
    ):
        print(f"FAIL  nested joint-frame chain poses middle={middle_pose} tip={tip_pose}")
        return 1
    cache = _joints.UsdGeom.XformCache()
    usd_pose = cache.GetLocalToWorldTransform(chain.stage.GetPrimAtPath("/World/middle"))
    usd_origin = usd_pose.Transform(_joints.Gf.Vec3d(0.0, 0.0, 0.0))
    usd_x = usd_pose.TransformDir(_joints.Gf.Vec3d(1.0, 0.0, 0.0))
    if (
        any(abs(usd_origin[i] - middle_pose.translation[i]) > 1e-6 for i in range(3))
        or any(abs(usd_x[i] - middle_pose.rotation[i, 0]) > 1e-6 for i in range(3))
    ):
        print(f"FAIL  exported USD transform differs from viewport pose: {usd_pose}")
        return 1
    print("PASS  three-part nested joint frames and USD transforms match FK with rotated parent")

    history_before_clear = restored.log
    restored.clear_assembly()
    if restored.log != history_before_clear or restored.assembly is not None:
        print("FAIL  clear assembly changed modeling history")
        return 1
    print("PASS  clearing assembly preserves current modeling history")
    return 0


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload: dict) -> None:
        self._send(code, json.dumps(payload).encode("utf-8"), "application/json")

    def _read_body(self, length: int) -> bytes:
        if getattr(self, "_request_body", None) is None:
            self._request_body = self.rfile.read(length)
        return self._request_body

    def _exchange_body_limit(self, route: str) -> int:
        if not _is_loopback_address(self.server.server_address[0]) or not _is_loopback_address(self.client_address[0]):
            raise ValueError("exchange requires a loopback-bound viewer and local requester")
        if route in {"/api/export", "/api/canvas/calibrate"}:
            return 64 * 1024
        return 12 * 1024 * 1024 if route == "/api/insert/canvas" else 6 * 1024 * 1024

    def _drain_request_body(self, route: str) -> None:
        self._request_body = None
        readers = {
            "/api/step/import": (MAX_STEP_UPLOAD_BYTES, self._read_raw_step),
            "/api/document/import": (MAX_DOCUMENT_BYTES, self._read_raw_document),
            "/api/exchange/open": (SESSION.dag.safe.MAX_EXCHANGE_BYTES, self._read_raw_exchange),
            "/api/mesh/import": (_hist._mesh_import.MAX_INPUT_BYTES, self._read_raw_mesh),
        }
        limit, reader = readers.get(route, (MAX_DOCUMENT_BYTES, None))
        if route in EXCHANGE_ROUTES:
            limit = self._exchange_body_limit(route)
        elif route == "/api/preferences":
            limit = MAX_PREFERENCE_BYTES
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            if reader is not None:
                reader()
            raise
        if length > limit or (reader is not None and length <= 0):
            if reader is not None:
                reader()
            if route in EXCHANGE_ROUTES:
                raise ValueError(f"request must contain JSON and be at most {limit} bytes")
            raise ValueError("locale preference request exceeds the size limit" if route == "/api/preferences"
                             else "request exceeds the 16 MiB size limit")
        if route in EXCHANGE_ROUTES and length <= 0:
            raise ValueError(f"request must contain JSON and be at most {limit} bytes")
        self._read_body(max(0, length))

    def _read_json(
        self,
        max_bytes: int = MAX_DOCUMENT_BYTES,
        reject_duplicate_keys: bool = False,
    ) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > max_bytes:
            message = (
                "request exceeds the 16 MiB size limit"
                if max_bytes == MAX_DOCUMENT_BYTES
                else "locale preference request exceeds the size limit"
            )
            raise ValueError(message)
        raw = self._read_body(length)
        options = {"object_pairs_hook": _unique_json_object} if reject_duplicate_keys else {}
        return json.loads(raw.decode("utf-8") or "{}", **options)

    def _read_raw_document(self) -> bytes:
        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise DocumentError("invalid_request", "document import requires application/json")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError as exc:
            raise DocumentError("invalid_request", "document import has an invalid content length") from exc
        if length <= 0:
            raise DocumentError("invalid_json", "document JSON is empty")
        if length > MAX_DOCUMENT_BYTES:
            raise DocumentError("document_too_large", "document exceeds the 16 MiB size limit")
        raw = self._read_body(length)
        if len(raw) != length:
            raise DocumentError("invalid_json", "document JSON is invalid or truncated")
        return raw

    def _read_raw_step(self) -> bytes:
        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if content_type not in ("application/step", "model/step"):
            raise StepError("invalid_step_request", "STEP import requires application/step")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError as exc:
            raise StepError("invalid_step_request", "STEP import has an invalid content length") from exc
        if length <= 0:
            raise StepError("invalid_step", "STEP upload is empty")
        if length > MAX_STEP_UPLOAD_BYTES:
            raise StepError("step_too_large", "STEP upload exceeds the 8 MiB limit", 413)
        raw = self._read_body(length)
        if len(raw) != length:
            raise StepError("invalid_step", "STEP upload is invalid or truncated")
        return raw

    def _read_raw_exchange(self) -> bytes:
        if self.headers.get("Content-Type") != "application/octet-stream":
            raise DocumentError("invalid_request", "exchange import requires application/octet-stream")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError as exc:
            raise DocumentError("invalid_request", "invalid exchange content length") from exc
        if not 0 < length <= SESSION.dag.safe.MAX_EXCHANGE_BYTES:
            raise DocumentError("invalid_exchange", "exchange file must be between 1 byte and 2 MiB")
        raw = self._read_body(length)
        if len(raw) != length:
            raise DocumentError("invalid_exchange", "exchange upload is truncated")
        return raw

    def _read_raw_mesh(self) -> bytes:
        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if content_type != "application/octet-stream":
            raise DocumentError("invalid_mesh", "mesh import requires application/octet-stream")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError as exc:
            raise DocumentError("invalid_mesh", "mesh import has an invalid content length") from exc
        max_bytes = _hist._mesh_import.MAX_INPUT_BYTES
        if length <= 0:
            raise DocumentError("invalid_mesh", "mesh upload is empty")
        if length > max_bytes:
            raise DocumentError("mesh_too_large", "mesh upload exceeds the 8 MiB size limit")
        raw = self._read_body(length)
        if len(raw) != length:
            raise DocumentError("invalid_mesh", "mesh upload is truncated")
        return raw

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/thread-standards":
            self._json(200, SESSION.dag.safe.THREAD_CATALOG)
            return
        if parsed.path == "/api/selection/filters":
            self._json(200, SESSION.selection_filter_payload())
            return
        if parsed.path in ("/", "/index.html"):
            template = (STATIC / "index.html").read_text(encoding="utf-8")
            body = _inject_optional_modules(template).encode("utf-8")
            self._send(200, body, "text/html; charset=utf-8")
            return
        aliases = {"/guide.js": "guide.js", "/assistant.js": "assistant.js"}
        if parsed.path in aliases:
            asset = _resolved_static_file(aliases[parsed.path])
            if asset is None:
                self._send(404, b"not found", "text/plain; charset=utf-8")
                return
            self._send(200, asset.read_bytes(), STATIC_MIME_TYPES[".js"])
            return
        if parsed.path.startswith("/static/"):
            asset = _resolved_static_file(parsed.path[len("/static/"):])
            content_type = _static_content_type(asset) if asset is not None else None
            if asset is None or content_type is None:
                self._send(404, b"not found", "text/plain; charset=utf-8")
                return
            self._send(200, asset.read_bytes(), content_type)
            return
        if parsed.path == "/api/ops":
            self._json(
                200,
                {
                    "create": list(CREATE_OPS),
                    "modify": list(MODIFY_OPS),
                    "planes": list(PLANE_OPS),
                    "works": list(WORK_OPS),
                    "joints": list(_joints.FUSION_AUTHORED),
                    "native_brep": _hist.NATIVE_SCHEMAS,
                    "analyses": SESSION.dag.safe.native_analysis_schemas(),
                    "sheet_metal": list(_hist._sheet.OPS),
                },
            )
            return
        if parsed.path == "/api/session":
            self._json(200, SESSION.payload())
            return
        if parsed.path == "/api/step/export":
            try:
                query = parse_qs(parsed.query, keep_blank_values=True)
                if set(query) - {"scope"} or len(query.get("scope", [])) > 1:
                    raise StepError("invalid_step_scope", "STEP export accepts one scope parameter")
                scope = query.get("scope", ["active"])[0]
                data = SESSION.export_step(scope)
                filename = re.sub(r"[^A-Za-z0-9._-]+", "_", SESSION.document_name).strip("._")[:80]
                filename = filename or "model"
                self.send_response(200)
                self.send_header("Content-Type", "application/step")
                self.send_header("Content-Disposition", f'attachment; filename="{filename}.step"')
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
            except Exception as exc:
                code = exc.code if isinstance(exc, (StepError, DocumentError)) else "step_export_failed"
                status = exc.status if isinstance(exc, (StepError, DocumentError)) else 400
                self._json(status, {"ok": False, "code": code, "error": str(exc)})
            return
        if parsed.path == "/api/parameters":
            try:
                self._send(200, SESSION.export_parameters(), "text/csv; charset=utf-8")
            except DocumentError as exc:
                self._json(exc.status, {"ok": False, "code": exc.code, "error": str(exc)})
            return
        if parsed.path == "/api/document/verification":
            self._json(200, SESSION.geometry_verification_status())
            return
        if self.path == "/api/mcp/snapshot":
            server_address = self.server.server_address[0]
            if not _is_loopback_address(server_address) or not _is_loopback_address(
                self.client_address[0]
            ):
                self._json(
                    403,
                    {
                        "ok": False,
                        "error": "MCP snapshots require a loopback-bound viewer and local requester",
                    },
                )
                return
            try:
                body = json.dumps(
                    SESSION.mcp_snapshot(),
                    allow_nan=False,
                    separators=(",", ":"),
                ).encode("utf-8")
            except Exception as exc:
                self._json(exc.status if isinstance(exc, DocumentError) else 500, {"ok": False, "error": str(exc) if isinstance(exc, DocumentError) else "MCP snapshot unavailable", "code": exc.code if isinstance(exc, DocumentError) else "snapshot_unavailable"})
                return
            if len(body) > MAX_MCP_SNAPSHOT_BYTES:
                self._json(413, {"ok": False, "error": "MCP snapshot exceeds the 4 MiB limit"})
                return
            self._send(200, body, "application/json")
            return
        if parsed.path == "/api/document":
            try:
                self._json(200, SESSION.save_document(include_replay=True))
            except Exception as exc:
                payload = {"ok": False, "error": str(exc)}
                if isinstance(exc, DocumentError):
                    payload["code"] = exc.code
                self._json(exc.status if isinstance(exc, DocumentError) else 400, payload)
            return
        if parsed.path == "/api/document/backup":
            self._json(200, SESSION.backup_metadata())
            return
        self._send(404, b"not found", "text/plain")

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        parameter_request = parsed.path == "/api/parameters"
        data = {}
        try:
            self._drain_request_body(parsed.path)
            if parsed.path in EXCHANGE_ROUTES:
                self._exchange_request(parsed.path)
                return
            if parsed.path == "/api/step/import":
                self._json(200, SESSION.open_step(self._read_raw_step()))
                return
            if parsed.path in ("/api/selection/filters", "/api/selection/pick"):
                data = self._read_json(reject_duplicate_keys=True)
                result = (SESSION.set_selection_filters(data) if parsed.path.endswith("filters")
                          else SESSION.pick_selection(data))
                self._json(200, result)
                return
            if parsed.path == "/api/document/save":
                body = SESSION.save_document_to_backup()
                self._send(200, body, "application/json; charset=utf-8")
                return
            if parsed.path == "/api/document/import":
                document = _parse_document_bytes(self._read_raw_document())
                self._json(200, SESSION.load_document(document))
                return
            if parsed.path == "/api/exchange/open":
                names = parse_qs(parsed.query).get("filename", [])
                if len(names) != 1:
                    raise DocumentError("invalid_request", "exchange import requires one filename")
                self._json(200, SESSION.open_exchange(names[0], self._read_raw_exchange()))
                return
            if parsed.path == "/api/document/recover":
                self._json(200, SESSION.recover_document())
                return
            if parsed.path == "/api/mesh/import":
                try:
                    query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                except ValueError as exc:
                    raise DocumentError("invalid_mesh", "mesh import query is malformed") from exc
                if set(query) - {"filename", "units", "scale"} or any(len(values) != 1 for values in query.values()):
                    raise DocumentError("invalid_mesh", "mesh import requires one filename, units, and optional scale")
                if "filename" not in query or "units" not in query:
                    raise DocumentError("invalid_mesh", "mesh import requires filename and units")
                filename = query["filename"][0]
                units = query["units"][0]
                scale = query.get("scale", ["1"])[0]
                self._json(200, SESSION.import_mesh(self._read_raw_mesh(), filename, units, scale))
                return
            if parsed.path == "/api/preferences":
                try:
                    data = self._read_json(MAX_PREFERENCE_BYTES, reject_duplicate_keys=True)
                    if type(data) is not dict or set(data) != {"locale"}:
                        raise ValueError("preference payload must contain only locale")
                    locale = data["locale"]
                    if type(locale) is not str or locale not in SUPPORTED_LOCALES:
                        raise ValueError("locale must be en or zh-TW")
                except ValueError as exc:
                    self._json(400, {"ok": False, "error": str(exc)})
                    return
                try:
                    _write_locale_preference(locale)
                except OSError:
                    self._json(500, {"ok": False, "error": "locale preference could not be saved"})
                    return
                self._json(200, {"locale": locale})
                return
            data = self._read_json(reject_duplicate_keys=parsed.path in ("/api/document/open", "/api/mesh/operation"))
            if parsed.path == "/api/mesh/operation":
                if type(data) is not dict or set(data) != {"command", "params"}:
                    raise HistoryReplayError("mesh operation requires command and params")
                self._json(200, SESSION.mesh_operation(data["command"], data["params"]))
                return
            if parsed.path == "/api/session/analyze":
                try:
                    self._json(200, SESSION.analyze(data.get("op", ""), data.get("params", {})))
                except Exception as exc:
                    self._json(400, {"ok": False, "error": str(exc)})
                return
            if parsed.path == "/api/session/save":
                self._json(200, SESSION.save_session(data.get("path")))
                return
            if parsed.path == "/api/session/open":
                self._json(200, SESSION.open_session(data.get("path"), data.get("session")))
                return
            if parsed.path == "/api/form":
                self._json(200, SESSION.form_action(data))
                return
            if parsed.path == "/api/session/apply":
                self._json(200, SESSION.apply(data.get("op", ""), data.get("args") or {}))
                return
            if parsed.path == "/api/session/edit":
                self._json(
                    200,
                    SESSION.edit(
                        str(data.get("id") or ""),
                        data.get("params") or {},
                        data.get("rebind_face", False),
                    ),
                )
                return
            if parsed.path == "/api/session/select":
                self._json(
                    200,
                    SESSION.select(
                        data.get("kind"), data.get("id"), data.get("body_id"), data.get("point"), data.get("topology_revision")
                    ),
                )
                return
            if parsed.path == "/api/session/modeling-mode":
                if type(data) is not dict or set(data) - {"action", "body_id"}:
                    raise ValueError("invalid modeling mode request")
                self._json(200, SESSION.change_modeling_mode(data.get("action"), data.get("body_id")))
                return
            if parsed.path == "/api/session/active-body":
                self._json(200, SESSION.select_body(data.get("body_id")))
                return
            if parsed.path == "/api/session/replay":
                self._json(200, SESSION.replay())
                return
            if parsed.path == "/api/parameters":
                self._json(200, SESSION.parameters_action(data.get("action", ""), data))
                return
            if parsed.path == "/api/session/undo":
                self._json(200, SESSION.undo())
                return
            if parsed.path == "/api/session/redo":
                self._json(200, SESSION.redo())
                return
            if parsed.path == "/api/session/reset":
                self._json(200, SESSION.reset())
                return
            if parsed.path == "/api/document/name":
                self._json(200, SESSION.set_document_name(data.get("name", "")))
                return
            if parsed.path == "/api/document/material":
                self._json(200, SESSION.set_material(data.get("material") or {}))
                return
            if parsed.path == "/api/document/open":
                self._json(200, SESSION.load_document(data.get("document")))
                return
            if parsed.path == "/api/sketch3d":
                result = SESSION.sketch3d_action(str(data.get("action") or ""), data)
                self._json(400 if result.get("ok") is False else 200, result)
                return
            if parsed.path == "/api/sketch":
                parameter_request = data.get("action") == "set_text_labels"
                result = SESSION.sketch_action(str(data.get("action") or ""), data)
                if result.get("ok") is False:
                    self._json(400, result)
                    return
                self._json(200, result)
                return
            if parsed.path == "/api/assembly":
                result = SESSION.assembly_action(str(data.get("action") or ""), data)
                if result.get("ok") is False:
                    self._json(400, result)
                    return
                self._json(200, result)
                return
        except Exception as exc:
            if parsed.path in EXCHANGE_ROUTES:
                self._exchange_error(parsed.path, exc)
                return
            if parsed.path == "/api/preferences" and isinstance(exc, ValueError):
                self._json(400, {"ok": False, "error": str(exc)})
                return
            if parsed.path.startswith("/api/selection/"):
                reason = exc.reason if isinstance(exc, _selection.SelectionRejected) else "invalid_request"
                self._json(400, {"ok": False, "reason": reason, "error": str(exc)})
                return
            payload = SESSION.fail_payload(exc, parameter_request=parameter_request)
            data = data if isinstance(data, dict) else {}
            operation = None
            if parsed.path == "/api/session/apply":
                operation = data.get("op")
            elif parsed.path == "/api/session/edit":
                node = SESSION.dag.nodes.get(str(data.get("id") or ""))
                operation = node.op if node else None
            elif parsed.path == "/api/sketch":
                if data.get("action") in ("mirror", "pattern_rect", "pattern_circ", "update_pattern"):
                    operation = "sketch_pattern"
                elif data.get("action") in ("arc", "update_arc"):
                    operation = "sketch_arc"
            details = SESSION.dag.safe.modeling_error_details(exc, operation)
            if details:
                payload.update(details)
                if parsed.path == "/api/session/edit":
                    payload["params"]["edit_node_id"] = str(data.get("id") or "")
                elif parsed.path == "/api/sketch" and data.get("action") == "update_arc":
                    payload["params"]["edit_node_id"] = str(data.get("node_id") or SESSION.dag.sketch_node_id() or "")
                    payload["params"]["editor"] = "sketch_arc"
            if parsed.path == "/api/mesh/operation":
                payload["code"] = "invalid_mesh_operation"
                self._json(400, payload)
                return
            if isinstance(exc, DocumentError):
                payload["code"] = exc.code
            elif isinstance(exc, StepError):
                payload["code"] = exc.code
            elif parsed.path in {
                "/api/document/import",
                "/api/document/open",
                "/api/document/recover",
                "/api/document/save",
            }:
                payload["code"] = "invalid_document"
            elif parsed.path == "/api/mesh/import":
                payload["code"] = "invalid_mesh"
            status = exc.status if isinstance(exc, (DocumentError, StepError)) else 400
            self._json(status, payload)
            return
        self._send(404, b"not found", "text/plain")

    def _exchange_request(self, route: str) -> None:
        step_temporary = None
        try:
            limit = self._exchange_body_limit(route)
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > limit:
                raise ValueError(f"request must contain JSON and be at most {limit} bytes")
            data = self._read_json(limit, reject_duplicate_keys=True)
            if not isinstance(data, dict):
                raise ValueError("request must be a JSON object")
            if route == "/api/export":
                format = data.get("format", data.get("fmt"))
                if "format" in data and "fmt" in data and data["format"] != data["fmt"]:
                    raise ValueError("format and fmt must agree when both are provided")
                if not isinstance(format, str) or not format.strip():
                    raise ValueError("export format is required")
                format = format.lower().strip()
                path = data.get("path")
                if path is None:
                    path = {"step": DEFAULT_STEP_PATH, "stp": DEFAULT_STEP_PATH,
                            "stl": DEFAULT_STL_PATH, "usd": DEFAULT_USD_PATH,
                            "usda": DEFAULT_USD_PATH, "usdc": DEFAULT_USD_PATH}.get(
                                format, DEFAULT_EXPORTS_DIR / f"part.{format}")
                elif not isinstance(path, str) or not path.strip() or len(path) > 4096:
                    raise ValueError("destination file path must be a non-empty string")
                path = Path(path).expanduser()
                if not path.is_absolute():
                    relative_export_root = DEFAULT_EXPORTS_DIR if _packaged_data_dir else EXPORTS_DIR
                    path = relative_export_root / path
                path = path.absolute()
                if format in ("usd", "usda", "usdc") and path.suffix.lower() not in (".usd", ".usda", ".usdc"):
                    path = path.with_suffix(".usda")
                roundtrip = data.get("roundtrip", True)
                if type(roundtrip) is not bool:
                    raise ValueError("roundtrip must be a boolean")
                scope = data.get("scope", "active")
                if format in ("step", "stp"):
                    export_path = path
                    if roundtrip:
                        if path.exists() and not os.access(path, os.W_OK):
                            raise PermissionError(f"destination file is not writable: {path}")
                        step_temporary = path.with_name(
                            f".{path.stem}.{uuid.uuid4().hex}{path.suffix or '.step'}"
                        )
                        export_path = step_temporary
                    result = _exchange.export_step(SESSION, export_path, scope)
                elif format == "stl":
                    result = _exchange.export_body(SESSION, path, "stl")
                elif format in ("usd", "usda", "usdc"):
                    assembly = SESSION.assembly or _joints.demo_revolute()
                    suffix = path.suffix or ".usda"
                    temporary = path.with_name(f".{path.stem}.{uuid.uuid4().hex}{suffix}")
                    try:
                        result = assembly.export_usd(temporary)
                        result["size"] = temporary.stat().st_size
                        digest = hashlib.sha256()
                        with temporary.open("rb") as exported:
                            for chunk in iter(lambda: exported.read(1024 * 1024), b""):
                                digest.update(chunk)
                        result["sha256"] = digest.hexdigest()
                        if roundtrip:
                            from pxr import Usd
                            stage = Usd.Stage.Open(str(temporary))
                            if stage is None:
                                raise ValueError(f"USD stage failed to reopen: {temporary}")
                            result["reopened"] = True
                            result["prim_count"] = sum(1 for _ in stage.Traverse())
                        os.replace(temporary, path)
                        result["path"] = str(path)
                    finally:
                        temporary.unlink(missing_ok=True)
                elif format == "dxf":
                    result = _exchange.export_design_dxf(SESSION, path)
                elif format == "dwg":
                    result = _exchange.export_design_dwg(SESSION, path)
                elif format == "sketch-dxf":
                    sketch = data.get("sketch")
                    if not isinstance(sketch, str) or not sketch:
                        raise ValueError("sketch id is required for sketch-dxf")
                    result = _exchange.export_sketch_dxf(SESSION, path, sketch)
                    result["format"] = "sketch-dxf"
                elif format in {"stl", "obj", "3mf", "iges", "usdz", "fbx", "sat"}:
                    result = _exchange.export_body(SESSION, path, format)
                else:
                    raise ValueError("unsupported export format")
                result["path"] = str(path)
                result["roundtrip"] = roundtrip
                if roundtrip and format in ("step", "stp", "stl"):
                    source_bodies = list(SESSION.dag.bodies.values()) if format in ("step", "stp") and scope == "all" else [SESSION.dag.body]
                    source_volume = sum(float(body.volume()) for body in source_bodies)
                    reader = SESSION.dag.safe.import_stl if format == "stl" else SESSION.dag.safe.import_step
                    imported = reader(step_temporary if step_temporary is not None else path)
                    imported_volume = float(imported.volume())
                    delta = abs(imported_volume - source_volume)
                    tolerance = max(0.5, 0.01 * abs(source_volume)) if format == "stl" else max(1e-3, 0.001 * abs(source_volume))
                    roundtrip_ok = delta <= tolerance
                    result.update({"volume_src": source_volume, "volume_back": imported_volume,
                                   "volume_delta": delta, "roundtrip_ok": roundtrip_ok})
                    if format in ("step", "stp") and not roundtrip_ok:
                        raise ValueError(
                            f"STEP round-trip validation failed: volume delta {delta:g} exceeds tolerance {tolerance:g}"
                        )
                if step_temporary is not None:
                    os.replace(step_temporary, path)
                    result["path"] = str(path)
                result_payload = copy.deepcopy(result)
                result.update({"export": result_payload})
            elif route in {"/api/insert/svg", "/api/insert/dxf", "/api/insert/canvas"}:
                name = data.get("name")
                if not isinstance(name, str) or not name.strip() or len(name) > 120:
                    raise ValueError("insert name must contain 1–120 characters")
                if route == "/api/insert/canvas":
                    raw = _hist._insert.decode_source(data.get("image"), _hist._insert.IMAGE_LIMIT)
                    target = data.get("target", {"kind": "plane", "name": "world-xy"})
                    if isinstance(target, str):
                        target = {"kind": "plane", "name": target}
                    result = SESSION.insert_canvas(raw, name=name, scale_mm_per_px=data.get("scale", 1), attachment=target)
                else:
                    raw = _hist._insert.decode_source(data.get("content"), _hist._insert.VECTOR_LIMIT)
                    operation = SESSION.insert_svg if route.endswith("/svg") else SESSION.insert_dxf
                    result = operation(raw, name=name, scale_mm_per_unit=data.get("scale_mm_per_unit"), plane=data.get("plane", "world-xy"))
            else:
                result = SESSION.calibrate_canvas(data.get("canvas"), data.get("p1"), data.get("p2"), data.get("distance_mm"))
            if result.get("ok") is False:
                raise ValueError(result.get("error") or "exchange operation failed")
            self._json(200, result)
        except Exception as exc:
            if step_temporary is not None:
                step_temporary.unlink(missing_ok=True)
                step_temporary = None
            self._exchange_error(route, exc)
        finally:
            if step_temporary is not None:
                step_temporary.unlink(missing_ok=True)

    def _exchange_error(self, route: str, exc: Exception) -> None:
        code = "export_failed" if route == "/api/export" else "calibration_failed" if route == "/api/canvas/calibrate" else "insert_failed"
        self._json(400, {"ok": False, "code": code, "error": str(exc) or code})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Run every session op and exit")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-open", action="store_true")
    args = parser.parse_args(argv)
    if args.check:
        return check_demos()
    _forbid_raw_kernel()
    SESSION.reset()
    url = f"http://{args.host}:{args.port}/"
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"CAD viewport (safe.py only): {url}")
    if not args.no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
