"""User-facing script solids. Native OCCT geometry is retained when available.

Broken usd-brep paths (scale-mirror union, public oblique linear_sweep,
cross-brep fillet, remove_fillet) are not called. Mirror uses OCCT
gp_Trsf.SetMirror, not reflecting scale. Fillet delete uses OCCT
defeaturing of recognized blend faces — never usd-brep remove_fillet.
replay_unfillet stays for history-free undo.

Viewport (scripts/phase1/viewer.py) may only call this module.
No sketch solver, feature tree, or joints.
"""

from __future__ import annotations

import base64
import binascii
import io
import json
import copy
import hashlib
import importlib.util
import functools
import math
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Sequence

PINNED_KERNEL = "1.0.0"
VOLUME_ACCURACY = 1e-6
ORTHOGONAL_DOT_MIN = 0.999
MAX_STEP_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_STEP_SOLIDS = 100
MAX_EMBEDDED_BREP_BYTES = 5 * 1024 * 1024
_STEP_WRITER_LOCK = threading.Lock()
THREAD_STANDARD = "ISO metric coarse v1"
THREAD_CATALOG = json.loads(Path(__file__).with_name("thread-standards.json").read_text(encoding="utf-8"))
THREAD_SPECIFICATIONS = {
    entry["designation"]: {
        **entry,
        "standard": series["id"],
        "internal_fit": series["internal_fit"],
        "external_fit": series["external_fit"],
    }
    for series in THREAD_CATALOG["series"]
    for entry in series["sizes"]
}
MAX_THREAD_TURNS = 100
MAX_THREAD_LENGTH = 500.0
EXCHANGE_SOLID_FORMATS = frozenset({"igs", "iges", "ige", "stl", "obj", "3dm", "sat", "fbx"})
EXCHANGE_BODY_FORMATS = EXCHANGE_SOLID_FORMATS | {"brep"}
MAX_EXCHANGE_BYTES = 2 * 1024 * 1024
MAX_EXCHANGE_TRIANGLES = 4096
_MAX_FROZEN_BREP_BYTES = 2 * 1024 * 1024
_FROZEN_BREP_HEADER = "\nCASCADE Topology V3, (c) Open Cascade\n"


class RefusedProductApi(RuntimeError):
    """Kernel path that must not be sold as a product API."""


class KernelAssertError(RuntimeError):
    """Destructive call returned a body that failed geometry asserts."""


class MeasurementUnavailable(RuntimeError):
    """Exact mass properties could not be established for a solid."""


class StepImportError(ValueError):
    """STEP input could not be represented as supported closed solids."""


class StepExportError(ValueError):
    """Requested bodies cannot be written as STEP solids."""


def encode_native_solid(body: Solid) -> bytes:
    from OCP.BinTools import BinTools

    if body.backend != "occt":
        raise KernelAssertError("native cache requires an OCCT body")
    stream = io.BytesIO()
    BinTools.Write_s(body.raw, stream)
    return stream.getvalue()


def decode_native_solid(data: bytes) -> Solid:
    from OCP.BinTools import BinTools
    from OCP.TopoDS import TopoDS_Shape

    if not isinstance(data, bytes) or not data or len(data) > 16 * 1024 * 1024:
        raise KernelAssertError("native replay data exceeds size limit")
    shape = TopoDS_Shape()
    BinTools.Read_s(shape, io.BytesIO(data))
    body = Solid("occt", shape)
    if shape.IsNull() or not body.is_manifold_solid():
        raise KernelAssertError("invalid cached native body")
    return body


def validate_replay_mesh(body: Solid, mesh: dict) -> None:
    actual = tessellate(body)

    def matches(left, right):
        if isinstance(right, dict):
            return isinstance(left, dict) and set(left) == set(right) and all(matches(left[key], value) for key, value in right.items())
        if isinstance(right, list):
            return isinstance(left, list) and len(left) == len(right) and all(matches(a, b) for a, b in zip(left, right))
        if type(right) is float:
            return type(left) in (float, int) and math.isfinite(left) and math.isclose(left, right, rel_tol=1e-9, abs_tol=1e-7)
        return type(left) is type(right) and left == right

    if not isinstance(mesh, dict):
        raise KernelAssertError("embedded mesh must be an object")
    for key, value in actual.items():
        if key not in mesh or not matches(mesh[key], value):
            raise KernelAssertError(f"embedded mesh does not match native body: {key}")


def thread_specification(designation: str, standard: str = THREAD_STANDARD) -> dict:
    if designation not in THREAD_SPECIFICATIONS or THREAD_SPECIFICATIONS[designation]["standard"] != standard:
        raise KernelAssertError("thread: unsupported series or designation")
    spec = dict(THREAD_SPECIFICATIONS[designation])
    spec.update({"standard": standard, "designation": designation})
    return spec


def modeling_error_details(exc, operation):
    codes = {"pattern_feature": "feature_pattern_rejected", "pattern_construction": "construction_pattern_rejected",
             "sketch_extrude": "sketch_region_rejected", "sketch_revolve": "sketch_region_rejected",
             "sketch_profile": "sketch_region_rejected", "sketch_pattern": "sketch_pattern_rejected",
             "pattern_path": "path_pattern_rejected", "sketch_arc": "sketch_arc_rejected"}
    cause, seen = exc, set()
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        if getattr(cause, "code", None) in {*codes.values(), "native_feature_rejected"}:
            return {"code": cause.code, "params": dict(cause.params)}
        if cause.__cause__ is None:
            break
        cause = cause.__cause__
    if isinstance(operation, str) and operation in brep_feature_schemas():
        codes.setdefault(operation, "native_feature_rejected")
    if not isinstance(operation, str) or operation not in codes:
        return {}
    if operation == "sketch_arc":
        return {"code": codes[operation], "params": {"operation": operation, "reason_code": "invalid_arc"}}
    text = str(cause).lower()
    if operation == "surface_reverse_normal" and "surface normal is undefined (degenerate surface)" in text:
        return {
            "code": codes[operation],
            "params": {
                "operation": operation,
                "reason_code": "surface_normal_undefined",
            },
        }
    if operation == "surface_untrim" and "selected edge does not belong to the untrim source surface" in text:
        return {
            "code": codes[operation],
            "params": {
                "operation": operation,
                "reason_code": "surface_untrim_edge_mismatch",
            },
        }
    if operation == "surface_continuity_patch":
        unavailable_face = re.search(r"continuity patch source face (f\d+) is unavailable", text)
        if unavailable_face:
            return {
                "code": codes[operation],
                "params": {
                    "operation": operation,
                    "reason_code": "surface_face_unavailable",
                    "entity_id": unavailable_face.group(1).upper(),
                },
            }
        for phrase, reason in (
            (r"patch boundary position gap exceeds ([0-9.e+-]+) mm", "surface_boundary_gap"),
            (r"patch boundary tangent angle exceeds ([0-9.e+-]+) rad", "surface_boundary_angle"),
        ):
            boundary_error = re.search(phrase, text)
            if boundary_error:
                return {
                    "code": codes[operation],
                    "params": {
                        "operation": operation,
                        "reason_code": reason,
                        "limit": boundary_error.group(1),
                    },
                }
    reason = "invalid_geometry"
    for phrase, value in (("edge fingerprint", "edge_fingerprint_stale"), ("open contour", "open_profile"),
            ("no closed profile", "no_closed_regions"), ("region", "invalid_region_selection"),
            ("compute", "invalid_compute"), ("count", "invalid_count"), ("finite", "invalid_number"),
            ("collinear", "invalid_arc"), ("bank", "invalid_banking"),
            ("axis", "invalid_direction"), ("direction", "invalid_direction"),
            ("path", "stale_path"), ("reference", "invalid_reference"), ("seed", "invalid_reference")):
        if phrase in text:
            reason = value
            break
    return {"code": codes[operation], "params": {"operation": operation, "reason_code": reason}}


@lru_cache(maxsize=1)
def _brep_features():
    path = Path(__file__).with_name("brep_features.py")
    spec = importlib.util.spec_from_file_location("native_brep_features", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def brep_feature_schemas() -> dict:
    return _brep_features().schemas()


def native_feature(op: str, params: dict, bodies: dict | None = None) -> "Solid":
    _require_occt()
    kind = _brep_features().SCHEMAS.get(op, {}).get("result_kind", "solid")
    cls = {"solid": Solid, "sheet": Sheet, "curve": Curve}[kind]
    source_ids = [params.get(key) for key in (
        "source_body_id", "start_body_id", "target_body_id", "support_body_id", "source_curve_id",
    )]
    exact = all(bodies[ident].native_exact for ident in source_ids if bodies and ident in bodies)
    out = cls("occt", _brep_features().build(op, params, bodies), native_exact=exact)
    if kind != "solid":
        _brep_features().validate_open_result(out.raw, kind)
        return out
    _brep_features().validate_shape(out.raw)
    assert_solid(out, label=op)
    return out


def native_path_metrics(op: str, params: dict) -> dict:
    _require_occt()
    return _brep_features().path_metrics(op, params)


def native_analysis_schemas():
    return _brep_features().analysis_schemas()


def native_analyze(op, params, bodies, meshes, active_body_id):
    _require_occt()
    if type(params) is not dict:
        raise ValueError("analysis parameters must be an object")
    params = copy.deepcopy(params)
    schema = native_analysis_schemas().get(op)
    if schema is None:
        raise ValueError("unknown analysis")
    if "body_id" in schema["params"] and not params.get("body_id"):
        params["body_id"] = active_body_id
    if op == "surface_validate" and not params.get("body_ids"):
        params["body_ids"] = [active_body_id] if active_body_id else []
    sources = {ident: body.copy() for ident, body in bodies.items() if body.backend == "occt"}
    return _brep_features().analysis(op, params, sources, meshes, _mass_properties)


def surface_boundary_sources(refs):
    return _brep_features().surface_modify.boundary_patch_sources(refs)


def native_surface_op(op, params, bodies):
    """Native OCCT sheet modification: returns typed Solid/Sheet results for the history DAG."""
    _require_occt()
    sources = {ident: body.copy() for ident, body in bodies.items() if body.backend == "occt"}
    def untrim_edge(shape, edge_id):
        _, edges = _unique_edge_polylines(shape, TESSELLATION_DEFLECTION)
        if not 0 <= edge_id < len(edges):
            raise ValueError("untrim source edge is unavailable")
        return edges[edge_id]

    results = _brep_features().surface_build(op, copy.deepcopy(params), sources, resolve_untrim_edge=untrim_edge,
                                            edge_reference=edge_path_reference)
    exact = all(sources[ident].native_exact for ident in params.get("source_body_ids", []))
    out = []
    for kind, shape in results:
        body = {"solid": Solid, "sheet": Sheet}[kind]("occt", shape, native_exact=exact)
        if kind == "solid":
            assert_solid(body, label=op)
        out.append(body)
    return out


def native_compound(bodies, ids):
    if not ids or any(ident not in bodies or bodies[ident].backend != "occt" or bodies[ident].kind != "solid" for ident in ids):
        raise KernelAssertError("component requires existing native solids; sheets and curves are not assembly solids")
    shape = _brep_features().compound([bodies[ident].copy().raw for ident in ids])
    _brep_features().validate_shape(shape)
    out = Solid("occt", shape, native_exact=all(bodies[ident].native_exact for ident in ids))
    assert_solid(out, label="native component")
    return out


def native_modify(op: str, params: dict, body: "Solid", resolved=None, bodies=None):
    _require_occt()
    assert_solid(body, label=op)
    if body.backend != "occt":
        raise KernelAssertError("native modification requires retained OCCT geometry")
    source = body.copy()
    edges = []
    if op in ("fillet", "chamfer"):
        ids = (resolved or {}).get("edge_ids")
        if "edge_id" in params:
            ids = [params["edge_id"]]
        if ids is not None:
            _, own = _unique_edge_polylines(source.raw, 0.2)
            if any(type(i) is not int or not 0 <= i < len(own) for i in ids):
                raise KernelAssertError("stale edge reference")
            edges = [own[i] for i in ids]
        else:
            edges = _occt_vertical_edges(source.raw)
    sources = {ident: item.copy() for ident, item in (bodies or {}).items() if item.backend == "occt"}
    raw = _brep_features().modify(op, params, source.raw, edges, sources)
    references = [sources.get(params.get(name))
                  for name, spec in _brep_features().SCHEMAS[op]["params"].items()
                  if spec.get("reference") == "body"]
    exact = body.native_exact and all(item.native_exact for item in references if item is not None)
    results = raw if isinstance(raw, list) else [raw]
    solids = []
    for shape in results:
        if op == "remove_faces":
            _brep_features().validate_open_result(shape, "sheet")
            solids.append(Sheet("occt", shape))
            continue
        _brep_features().validate_shape(shape)
        solid = Solid("occt", shape, native_exact=exact)
        assert_solid(solid, label=op)
        solids.append(solid)
    if op in ("split_body", "silhouette_split"):
        solids.sort(key=lambda solid: sum(solid.bounding_box(), ()))
        return solids
    return solids[0]


def usd_brep_available() -> bool:
    try:
        import usd_brep as sm
    except ImportError:
        return False
    version = getattr(sm, "__version__", None)
    return version is None or version == PINNED_KERNEL


def occt_available() -> bool:
    try:
        import OCP.BRepPrimAPI  # noqa: F401
    except ImportError:
        return False
    return True


def require_kernel():
    if not usd_brep_available():
        raise RuntimeError("usd-brep==1.0.0 is not loaded")
    import usd_brep as sm

    return sm


class _MassProperties:
    def __init__(self, volume, moments):
        self._volume = volume
        self._moments = moments

    def Mass(self):
        return self._volume

    def CentreOfMass(self):
        return self._moments.CentreOfMass()

    def MatrixOfInertia(self):
        return self._moments.MatrixOfInertia()


def _moments_agree(first, second, accuracy):
    a, b = first.CentreOfMass(), second.CentreOfMass()
    values = [(a.X(), b.X()), (a.Y(), b.Y()), (a.Z(), b.Z())]
    a, b = first.MatrixOfInertia(), second.MatrixOfInertia()
    values.extend((a.Value(i, j), b.Value(i, j)) for i in range(1, 4) for j in range(1, 4))
    return all(math.isfinite(a) and math.isfinite(b)
               and math.isclose(a, b, rel_tol=accuracy, abs_tol=accuracy) for a, b in values)


def _gk_face_properties(face, origin, accuracy):
    from OCP.BRepGProp import BRepGProp_Domain, BRepGProp_Face, BRepGProp_VinertGK

    props = BRepGProp_VinertGK()
    props.SetLocation(origin)
    surface = BRepGProp_Face(True)
    surface.Load(face)
    if face.NbChildren() == 0:
        error = props.Perform(surface, accuracy, False, False)
    else:
        domain = BRepGProp_Domain()
        domain.Init(face)
        error = props.Perform(surface, domain, accuracy, False, False)
    return props, error


def _gk_scalar_properties(shape, relative_accuracy):
    from OCP.BRep import BRep_Tool
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_FACE, TopAbs_FORWARD, TopAbs_REVERSED, TopAbs_VERTEX
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    from OCP.TopLoc import TopLoc_Location
    from OCP.gp import gp_Pnt, gp_XYZ

    vertices = TopExp_Explorer(shape, TopAbs_VERTEX)
    xyz, count = gp_XYZ(0, 0, 0), 0
    while vertices.More():
        xyz.Add(BRep_Tool.Pnt_s(TopoDS.Vertex_s(vertices.Current())).XYZ())
        count += 1
        vertices.Next()
    if count:
        xyz = xyz.Divided(count)
    else:
        faces = TopExp_Explorer(shape, TopAbs_FACE)
        while faces.More():
            location = TopLoc_Location()
            triangles = BRep_Tool.Triangulation_s(TopoDS.Face_s(faces.Current()), location)
            if triangles is not None and triangles.NbNodes():
                xyz = triangles.Node(1).Transformed(location.Transformation()).XYZ()
                break
            faces.Next()
    origin = gp_Pnt(xyz)
    location = gp_Pnt(0, 0, 0).Transformed(shape.Location().Transformation())
    def integrate(face, accuracy):
        props, error = _gk_face_properties(face, origin, accuracy)
        if error < 0 or not math.isfinite(error) or not math.isfinite(props.Mass()):
            raise MeasurementUnavailable("OCCT could not integrate exact solid mass properties")
        return face, props, error, accuracy
    states = []
    faces = TopExp_Explorer(shape, TopAbs_FACE)
    while faces.More():
        face = TopoDS.Face_s(faces.Current())
        if face.Orientation() in (TopAbs_FORWARD, TopAbs_REVERSED) and BRep_Tool.Surface_s(face) is not None:
            states.append(integrate(face, relative_accuracy))
        faces.Next()
    while True:
        props = GProp_GProps(location)
        for _, part, _, _ in states:
            props.Add(part)
        error = sum(state[2] for state in states)
        if not math.isfinite(error) or not math.isfinite(props.Mass()):
            raise MeasurementUnavailable("OCCT could not integrate exact solid mass properties")
        if props.Mass() > math.ulp(1.):
            error /= props.Mass()
        if error <= relative_accuracy:
            return props
        candidates = [index for index, state in enumerate(states) if state[2] > 0 and state[3] > 1e-12]
        if not candidates:
            raise MeasurementUnavailable("OCCT could not integrate exact solid mass properties")
        index = max(candidates, key=lambda index: states[index][2])
        face, _, _, accuracy = states[index]
        states[index] = integrate(face, max(1e-12, accuracy / 10))


def _gk_mass_properties(shape, relative_accuracy, centroid=False):
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    if not centroid:
        return _gk_scalar_properties(shape, relative_accuracy)
    accuracy = min(1e-10, relative_accuracy) if centroid else relative_accuracy
    while True:
        props = GProp_GProps()
        error = BRepGProp.VolumePropertiesGK_s(shape, props, accuracy, False, True, centroid, centroid)
        if error < 0 or not math.isfinite(error):
            raise MeasurementUnavailable("OCCT could not integrate exact solid mass properties")
        if error <= relative_accuracy:
            return props
        if accuracy <= 1e-12:
            raise MeasurementUnavailable("OCCT could not integrate exact solid mass properties")
        accuracy = max(1e-12, accuracy * .01)


def _gauss_moments(shape, volume, relative_accuracy):
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    accuracies = min(1e-10, relative_accuracy), min(1e-12, relative_accuracy)
    if accuracies[0] == accuracies[1]:
        return None
    previous = None
    try:
        for accuracy in accuracies:
            moments = GProp_GProps()
            error = BRepGProp.VolumeProperties_s(shape, moments, accuracy)
            if not (0 <= error <= relative_accuracy
                    and math.isclose(moments.Mass(), volume, rel_tol=relative_accuracy)):
                return None
            if previous is not None and not (
                    math.isclose(previous.Mass(), moments.Mass(), rel_tol=relative_accuracy)
                    and _moments_agree(previous, moments, relative_accuracy)):
                return None
            previous = moments
        return previous
    except Exception:
        return None


def _mass_properties(shape, relative_accuracy=VOLUME_ACCURACY, centroid=False):
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert
    from OCP.BRepGProp import BRepGProp
    from OCP.GeomAbs import GeomAbs_BezierCurve, GeomAbs_BSplineCurve
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    props = GProp_GProps()
    edges = TopExp_Explorer(shape, TopAbs_EDGE)
    while edges.More():
        kind = BRepAdaptor_Curve(TopoDS.Edge_s(edges.Current())).GetType()
        if kind in (GeomAbs_BezierCurve, GeomAbs_BSplineCurve):
            props = _gk_mass_properties(shape, relative_accuracy)
            if centroid:
                volume = props.Mass()
                moments = _gauss_moments(shape, volume, relative_accuracy)
                if moments is None:
                    try:
                        integration_shape = BRepBuilderAPI_NurbsConvert(shape, True).Shape()
                        if not integration_shape.IsNull():
                            moments = _gauss_moments(integration_shape, volume, relative_accuracy)
                    except Exception:
                        pass
                if moments is None:
                    moments = _gk_mass_properties(shape, relative_accuracy, centroid=True)
                return _MassProperties(volume, moments)
            return props
        edges.Next()
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Plane

    BRepGProp.VolumeProperties_s(shape, props)
    if centroid and any(BRepAdaptor_Surface(face).GetType() != GeomAbs_Plane for face in _occt_faces(shape)):
        moments = GProp_GProps()
        error = BRepGProp.VolumeProperties_s(shape, moments, 1e-10)
        if not math.isfinite(error) or error > VOLUME_ACCURACY:
            raise MeasurementUnavailable("native mass integration did not reach the required accuracy")
        return _MassProperties(props.Mass(), moments)
    return props


class Solid:
    """Backend-neutral solid with manifold/volume asserts."""

    kind = "solid"

    def __init__(self, backend: str, raw: Any, *, native_exact: bool = False):
        self.backend = backend
        self.raw = raw
        self.native_exact = native_exact

    def copy(self) -> "Solid":
        if self.backend == "usd-brep":
            return Solid("usd-brep", self.raw.copy())
        from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

        return type(self)(
            "occt",
            BRepBuilderAPI_Copy(self.raw).Shape(),
            native_exact=self.native_exact,
        )

    def is_manifold_solid(self) -> bool:
        if self.backend == "usd-brep":
            return bool(self.raw.is_manifold_solid())
        from OCP.BRepCheck import BRepCheck_Analyzer
        from OCP.TopAbs import TopAbs_SOLID
        from OCP.TopExp import TopExp_Explorer

        return bool(TopExp_Explorer(self.raw, TopAbs_SOLID).More() and BRepCheck_Analyzer(self.raw).IsValid())

    def volume(self, relative_accuracy: float = VOLUME_ACCURACY) -> float:
        if self.backend == "usd-brep":
            import usd_brep as sm

            return float(sm.compute_volume(self.raw, relative_accuracy))
        return float(_mass_properties(self.raw, relative_accuracy).Mass())

    def bounding_box(self, tight: bool = True):
        if self.backend == "usd-brep":
            return self.raw.bounding_box(tight)
        from OCP.BRepBndLib import BRepBndLib
        from OCP.Bnd import Bnd_Box

        box = Bnd_Box()
        if tight:
            BRepBndLib.AddOptimal_s(self.raw, box, False, False)
        else:
            BRepBndLib.Add_s(self.raw, box)
        xmin, ymin, zmin, xmax, ymax, zmax = box.Get()
        return (xmin, ymin, zmin), (xmax, ymax, zmax)

    def face_count(self) -> int:
        if self.backend == "usd-brep":
            return int(self.raw.face_count())
        from OCP.TopAbs import TopAbs_FACE
        from OCP.TopExp import TopExp_Explorer

        exp = TopExp_Explorer(self.raw, TopAbs_FACE)
        n = 0
        while exp.More():
            n += 1
            exp.Next()
        return n

    def to_usd_brep(self) -> "Solid":
        if self.backend == "usd-brep" or self.native_exact:
            return self
        if not usd_brep_available():
            return self
        from OCP.BRepTools import BRepTools

        sm = require_kernel()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "part.brep"
            BRepTools.Write_s(self.raw, str(path))
            # usd-brep OCCT bridge is file-level; try public readers.
            for reader in (
                lambda p: sm.Brep.read_from_file(str(p)),
                lambda p: getattr(sm, "read_brep", None) and sm.read_brep(str(p)),
            ):
                try:
                    raw = reader(path)
                    if raw:
                        return Solid("usd-brep", raw)
                except Exception:
                    continue
        return self


class Sheet(Solid):
    kind = "sheet"

    def volume(self, relative_accuracy=VOLUME_ACCURACY):
        return 0.0

    def is_manifold_solid(self):
        return False


class Curve(Sheet):
    kind = "curve"


def _validated_rigid_matrix(matrix) -> list[list[float]]:
    if hasattr(matrix, "homogeneous"):
        matrix = matrix.homogeneous
    try:
        rows = [list(row) for row in matrix]
    except (TypeError, ValueError) as exc:
        raise MeasurementUnavailable("world pose must be a finite rigid 4x4 matrix") from exc
    if len(rows) != 4 or any(len(row) != 4 for row in rows):
        raise MeasurementUnavailable("world pose must be a finite rigid 4x4 matrix")
    try:
        values = [[float(value) for value in row] for row in rows]
    except (TypeError, ValueError, OverflowError) as exc:
        raise MeasurementUnavailable("world pose must be a finite rigid 4x4 matrix") from exc
    if not all(math.isfinite(value) for row in values for value in row):
        raise MeasurementUnavailable("world pose must be a finite rigid 4x4 matrix")
    tolerance = 1e-8
    if any(abs(values[3][index] - expected) > tolerance for index, expected in enumerate((0, 0, 0, 1))):
        raise MeasurementUnavailable("world pose must be a finite rigid 4x4 matrix")
    rotation = [row[:3] for row in values[:3]]
    for left in range(3):
        for right in range(3):
            dot = sum(rotation[row][left] * rotation[row][right] for row in range(3))
            if abs(dot - (1.0 if left == right else 0.0)) > tolerance:
                raise MeasurementUnavailable("world pose rotation must be orthonormal")
    r = rotation
    determinant = (
        r[0][0] * (r[1][1] * r[2][2] - r[1][2] * r[2][1])
        - r[0][1] * (r[1][0] * r[2][2] - r[1][2] * r[2][0])
        + r[0][2] * (r[1][0] * r[2][1] - r[1][1] * r[2][0])
    )
    if abs(determinant - 1.0) > tolerance:
        raise MeasurementUnavailable("world pose rotation must be right-handed")
    return values


def validate_native_solid(body: Solid) -> float:
    """Validate and measure a retained native OCCT solid without conversion."""
    if getattr(body, "kind", None) != "solid":
        raise MeasurementUnavailable(f"operation requires a native solid; received {getattr(body, 'kind', 'untyped')}")
    if getattr(body, "backend", None) != "occt":
        raise MeasurementUnavailable("sampled interference requires native OCCT B-Reps")
    if not occt_available():
        raise MeasurementUnavailable("OCCT is required for sampled interference")
    try:
        native_body = Solid("occt", body.raw)
        if not native_body.is_manifold_solid():
            raise MeasurementUnavailable("native OCCT B-Rep is not a valid solid")
        volume = float(native_body.volume())
    except MeasurementUnavailable:
        raise
    except Exception as exc:
        raise MeasurementUnavailable("native OCCT B-Rep validation failed") from exc
    if not math.isfinite(volume) or volume <= 0.0:
        raise MeasurementUnavailable("native OCCT B-Rep has no positive finite volume")
    return volume


def _validate_step_solid(shape) -> float:
    from OCP.BRep import BRep_Tool
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.Bnd import Bnd_Box
    from OCP.TopAbs import TopAbs_SHELL, TopAbs_ShapeEnum
    from OCP.TopExp import TopExp_Explorer

    if shape.IsNull() or shape.ShapeType() != TopAbs_ShapeEnum.TopAbs_SOLID:
        raise StepImportError("STEP body is not a native solid")
    analyzer = BRepCheck_Analyzer(shape, True)
    if not analyzer.IsValid():
        raise StepImportError("STEP body is not a valid closed solid")
    shells = TopExp_Explorer(shape, TopAbs_SHELL)
    shell_count = 0
    while shells.More():
        shell_count += 1
        if not BRep_Tool.IsClosed_s(shells.Current()):
            raise StepImportError("STEP body contains an open shell")
        shells.Next()
    if not shell_count:
        raise StepImportError("STEP body has no closed shell")

    bounds = Bnd_Box()
    BRepBndLib.Add_s(shape, bounds)
    if bounds.IsVoid() or bounds.IsOpen():
        raise StepImportError("STEP body has non-finite bounds")
    if not all(math.isfinite(float(value)) for value in bounds.Get()):
        raise StepImportError("STEP body has non-finite bounds")
    volume = float(_mass_properties(shape).Mass())
    if not math.isfinite(volume) or volume <= 0.0:
        raise StepImportError("STEP body must have finite positive volume")
    return volume


def _step_solid_parts(shape) -> list:
    from OCP.TopAbs import TopAbs_ShapeEnum
    from OCP.TopoDS import TopoDS, TopoDS_Iterator

    solids = []

    def visit(part) -> None:
        shape_type = part.ShapeType()
        if shape_type == TopAbs_ShapeEnum.TopAbs_SOLID:
            solids.append(TopoDS.Solid_s(part))
            return
        if shape_type not in (
            TopAbs_ShapeEnum.TopAbs_COMPOUND,
            TopAbs_ShapeEnum.TopAbs_COMPSOLID,
        ):
            raise StepImportError(
                "STEP contains unsupported loose geometry; only closed solids are supported"
            )
        iterator = TopoDS_Iterator(part, True, True)
        if not iterator.More():
            raise StepImportError("STEP contains an empty shape")
        while iterator.More():
            visit(iterator.Value())
            iterator.Next()

    visit(shape)
    if not solids:
        raise StepImportError("STEP contains no solid bodies")
    if len(solids) > MAX_STEP_SOLIDS:
        raise StepImportError(f"STEP exceeds the {MAX_STEP_SOLIDS}-solid limit")
    return solids


def _flatten_step_solid(solid):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.TopLoc import TopLoc_Location

    location = solid.Location()
    return BRepBuilderAPI_Transform(
        solid.Located(TopLoc_Location()), location.Transformation(), True
    ).Shape()


def serialize_native_brep(body: Solid) -> str:
    """Serialize one validated native OCCT solid as a self-contained BRep."""
    if not isinstance(body, Solid) or body.backend != "occt":
        raise StepImportError("only native OCCT solids can be embedded in history")
    _validate_step_solid(body.raw)
    from OCP.BRepTools import BRepTools
    from OCP.TopTools import TopTools_FormatVersion

    stream = io.BytesIO()
    BRepTools.Write_s(
        body.raw,
        stream,
        False,
        False,
        TopTools_FormatVersion.TopTools_FormatVersion_VERSION_1,
    )
    payload = stream.getvalue()
    if not payload or len(payload) > MAX_EMBEDDED_BREP_BYTES:
        raise StepImportError("serialized BRep exceeds the 5 MiB per-body limit")
    return base64.b64encode(payload).decode("ascii")


def deserialize_native_brep(payload: str, units: str = "mm") -> Solid:
    """Decode and revalidate a history-embedded native OCCT BRep."""
    if units != "mm":
        raise StepImportError("embedded BRep units must be mm")
    if type(payload) is not str or not payload:
        raise StepImportError("embedded BRep payload must be a nonempty base64 string")
    if len(payload) > ((MAX_EMBEDDED_BREP_BYTES + 2) // 3) * 4:
        raise StepImportError("embedded BRep exceeds the 5 MiB per-body limit")
    try:
        encoded = payload.encode("ascii")
        raw = base64.b64decode(encoded, validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError) as exc:
        raise StepImportError("embedded BRep is not valid base64") from exc
    if not raw or len(raw) > MAX_EMBEDDED_BREP_BYTES:
        raise StepImportError("embedded BRep exceeds the 5 MiB per-body limit")
    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools
    from OCP.TopoDS import TopoDS_Shape

    shape = TopoDS_Shape()
    try:
        stream = io.BytesIO(raw)
        BRepTools.Read_s(shape, stream, BRep_Builder())
        _validate_step_solid(shape)
    except StepImportError:
        raise
    except Exception as exc:
        raise StepImportError("embedded BRep could not be decoded") from exc
    return Solid("occt", shape, native_exact=True)


def import_step_breps(data: bytes) -> list[str]:
    """Read STEP bytes into separate, flattened, mm-native BRep payloads."""
    if type(data) is not bytes or not data:
        raise StepImportError("STEP upload must be nonempty bytes")
    if len(data) > MAX_STEP_UPLOAD_BYTES:
        raise StepImportError("STEP upload exceeds the 8 MiB limit")
    if not occt_available():
        raise StepImportError("OCCT is required for STEP import")
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader

    try:
        reader = STEPControl_Reader()
        if reader.ReadStream("upload.step", io.BytesIO(data)) != IFSelect_RetDone:
            raise StepImportError("STEP parse failed")
        root_count = reader.NbRootsForTransfer()
        if root_count <= 0:
            raise StepImportError("STEP contains no transferable roots")
        reader.SetSystemLengthUnit(1.0)
        transferred = reader.TransferRoots()
        if transferred != root_count:
            raise StepImportError("STEP transfer failed for one or more roots")
        root = reader.OneShape()
        if root.IsNull():
            raise StepImportError("STEP transfer produced no shape")
        solids = _step_solid_parts(root)
        payloads = []
        total_bytes = 0
        for solid in solids:
            world_shape = _flatten_step_solid(solid)
            wrapped = Solid("occt", world_shape)
            encoded = serialize_native_brep(wrapped)
            total_bytes += len(base64.b64decode(encoded))
            if total_bytes > MAX_EMBEDDED_BREP_BYTES:
                raise StepImportError("STEP embedded BReps exceed the 5 MiB total limit")
            payloads.append(encoded)
        return payloads
    except StepImportError:
        raise
    except Exception as exc:
        raise StepImportError(f"STEP import failed: {exc}") from exc


def export_step_bytes(bodies: Sequence[Solid]) -> bytes:
    """Write native OCCT solids as an mm STEP file without tessellation."""
    if not isinstance(bodies, (list, tuple)) or not bodies:
        raise StepExportError("STEP export requires at least one model body")
    if not occt_available():
        raise StepExportError("OCCT is required for STEP export")
    solids = []
    for index, body in enumerate(bodies, start=1):
        if not isinstance(body, Solid) or body.backend != "occt":
            raise StepExportError(
                f"body {index} is not a native OCCT shape; tessellated export is unsupported"
            )
        try:
            parts = _step_solid_parts(body.raw)
        except StepImportError as exc:
            raise StepExportError(f"body {index} is not exportable: {exc}") from exc
        for part in parts:
            try:
                flattened = _flatten_step_solid(part)
                _validate_step_solid(flattened)
            except StepImportError as exc:
                raise StepExportError(f"body {index} is not exportable: {exc}") from exc
            except Exception as exc:
                raise StepExportError(f"body {index} could not be flattened: {exc}") from exc
            solids.append(flattened)
            if len(solids) > MAX_STEP_SOLIDS:
                raise StepExportError(f"STEP export exceeds the {MAX_STEP_SOLIDS}-solid limit")

    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Interface import Interface_Static
    from OCP.STEPControl import (
        STEPControl_AsIs,
        STEPControl_Controller,
        STEPControl_Writer,
    )

    with _STEP_WRITER_LOCK:
        try:
            STEPControl_Controller.Init_s()
            previous_unit = Interface_Static.CVal_s("write.step.unit")
            if not Interface_Static.SetCVal_s("write.step.unit", "MM"):
                raise StepExportError("OCCT could not select millimetre STEP units")
            try:
                writer = STEPControl_Writer()
                for solid in solids:
                    if writer.Transfer(solid, STEPControl_AsIs) != IFSelect_RetDone:
                        raise StepExportError("OCCT could not transfer a native solid to STEP")
                stream = io.BytesIO()
                if writer.WriteStream(stream) != IFSelect_RetDone:
                    raise StepExportError("OCCT could not write the STEP stream")
                output = stream.getvalue()
                if not output:
                    raise StepExportError("OCCT wrote an empty STEP stream")
                return output
            finally:
                if previous_unit:
                    Interface_Static.SetCVal_s("write.step.unit", previous_unit)
        except StepExportError:
            raise
        except Exception as exc:
            raise StepExportError(f"STEP export failed: {exc}") from exc


def freeze_solid(body: Solid) -> str:
    """Capture a retained native solid without its tessellation or feature recipe."""
    if body.backend != "occt":
        raise KernelAssertError("modeling modes require retained native OCCT geometry")
    validate_native_solid(body)
    from OCP.BRepTools import BRepTools
    from OCP.TopTools import TopTools_FormatVersion

    stream = BytesIO()
    BRepTools.Write_s(
        body.raw, stream, False, False, TopTools_FormatVersion.TopTools_FormatVersion_VERSION_3
    )
    if stream.tell() > _MAX_FROZEN_BREP_BYTES:
        raise KernelAssertError("solid snapshot exceeds 2 MiB")
    return stream.getvalue().decode("ascii")


def thaw_solid(snapshot: str, *, native_exact: bool = True) -> Solid:
    if (
        type(snapshot) is not str
        or len(snapshot) > _MAX_FROZEN_BREP_BYTES
        or not snapshot.startswith(_FROZEN_BREP_HEADER)
        or not snapshot.isascii()
        or "\x00" in snapshot
    ):
        raise KernelAssertError("invalid native solid snapshot")
    _require_occt()
    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS_Shape

    raw = TopoDS_Shape()
    BRepTools.Read_s(raw, BytesIO(snapshot.encode("ascii")), BRep_Builder())
    if raw.IsNull() or not TopExp_Explorer(raw, TopAbs_SOLID).More():
        raise KernelAssertError("native snapshot does not contain a solid")
    body = Solid("occt", raw, native_exact=native_exact)
    validate_native_solid(body)
    if not all(math.isfinite(n) for corner in body.bounding_box(True) for n in corner):
        raise KernelAssertError("native snapshot does not have finite bounds")
    return body
def transform_native_solid(body: Solid, world_pose) -> Solid:
    """Transform a copy of a native OCCT solid by a validated rigid pose."""
    validate_native_solid(body)
    matrix = _validated_rigid_matrix(world_pose)
    try:
        from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
        from OCP.gp import gp_Trsf

        transform = gp_Trsf()
        transform.SetValues(
            matrix[0][0], matrix[0][1], matrix[0][2], matrix[0][3],
            matrix[1][0], matrix[1][1], matrix[1][2], matrix[1][3],
            matrix[2][0], matrix[2][1], matrix[2][2], matrix[2][3],
        )
        raw = BRepBuilderAPI_Transform(body.raw, transform, True).Shape()
        result = Solid("occt", raw)
        validate_native_solid(result)
        return result
    except MeasurementUnavailable:
        raise
    except Exception as exc:
        raise MeasurementUnavailable("native OCCT pose transform failed") from exc


def native_intersection_volume(left: Solid, right: Solid) -> float:
    """Return the native OCCT common volume; empty and lower-dimensional results are zero."""
    return _native_common(left, right)[1]


def native_intersection_region(left: Solid, right: Solid) -> dict:
    """Measure the volume and tight bounds of the native common solid(s)."""
    shape, volume = _native_common(left, right)
    bounds = None
    if volume > 0.0:
        try:
            bounds = Solid("occt", shape).bounding_box()
        except Exception as exc:
            raise MeasurementUnavailable("native common bounds are unavailable") from exc
        if not all(math.isfinite(value) for corner in bounds for value in corner):
            raise MeasurementUnavailable("native common bounds are not finite")
    return {"volume_mm3": volume, "common_bounds_mm": (
        {"min": list(bounds[0]), "max": list(bounds[1])} if bounds is not None else None
    )}


def _native_common(left: Solid, right: Solid):
    validate_native_solid(left)
    validate_native_solid(right)
    try:
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
        from OCP.BRepCheck import BRepCheck_Analyzer
        from OCP.TopAbs import TopAbs_SOLID
        from OCP.TopExp import TopExp_Explorer

        common = BRepAlgoAPI_Common(left.raw, right.raw)
        common.Build()
        if not common.IsDone():
            raise MeasurementUnavailable("OCCT common operation did not complete")
        shape = common.Shape()
        if shape.IsNull():
            return None, 0.0
        if not BRepCheck_Analyzer(shape).IsValid():
            raise MeasurementUnavailable("OCCT common operation returned an invalid shape")
        if not TopExp_Explorer(shape, TopAbs_SOLID).More():
            return None, 0.0
        volume = float(_mass_properties(shape).Mass())
    except MeasurementUnavailable:
        raise
    except Exception as exc:
        raise MeasurementUnavailable("native OCCT common operation failed") from exc
    if not math.isfinite(volume):
        raise MeasurementUnavailable("OCCT common volume is not finite")
    return shape, abs(volume)


def native_fastener_stack(bolt: Solid, layers: dict[str, Solid], diameter: float) -> dict:
    """Measure contiguous through-bores along a native cylindrical shank."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.GeomAbs import GeomAbs_Cylinder
    from OCP.TopAbs import TopAbs_OUT, TopAbs_REVERSED

    tol = 1e-5

    def cylinders(body, inward):
        for face in _occt_faces(body.raw):
            surface = BRepAdaptor_Surface(face)
            if (
                (face.Orientation() == TopAbs_REVERSED) == inward
                and surface.GetType() == GeomAbs_Cylinder
                and abs(surface.LastUParameter() - surface.FirstUParameter() - math.tau) < tol
            ):
                cylinder = surface.Cylinder()
                yield (cylinder.Axis(), cylinder.Radius(),
                       surface.FirstVParameter(), surface.LastVParameter())

    shafts = [row for row in cylinders(bolt, False) if abs(row[1] * 2 - diameter) < tol]
    if not shafts:
        raise ValueError("fastener must have one full cylindrical shank of the nominal diameter")
    axis, radius, start, end = shafts[0]
    direction = axis.Direction()
    location = axis.Location()

    def project(point):
        return sum((a - b) * c for a, b, c in zip(point.Coord(), location.Coord(), direction.Coord()))

    spans = []
    for shaft, _, lo, hi in shafts:
        if (not direction.IsParallel(shaft.Direction(), tol)
                or location.Distance(shaft.Location().Translated(
                    _axis_offset(direction, -project(shaft.Location()))
                )) > tol):
            raise ValueError("fastener must have one full cylindrical shank of the nominal diameter")
        spans.append(sorted(project(shaft.Location().Translated(
            _axis_offset(shaft.Direction(), value))) for value in (lo, hi)))
    spans.sort()
    start, end = spans[0]
    for lo, hi in spans[1:]:
        if lo > end + tol:
            raise ValueError("fastener must have one full cylindrical shank of the nominal diameter")
        end = max(end, hi)

    intervals = []
    for ident, body in layers.items():
        classifier = BRepClass3d_SolidClassifier(body.raw)
        matches = []
        for hole, hole_radius, lo, hi in cylinders(body, True):
            if (
                hole_radius + tol < radius
                or not direction.IsParallel(hole.Direction(), tol)
                or location.Distance(hole.Location().Translated(
                    _axis_offset(direction, -project(hole.Location()))
                )) > tol
            ):
                continue
            endpoints = [
                hole.Location().Translated(_axis_offset(hole.Direction(), distance))
                for distance in (lo - tol, hi + tol)
            ]
            for point in endpoints:
                classifier.Perform(point, tol / 10)
                if classifier.State() != TopAbs_OUT:
                    break
            else:
                matches.append(sorted(project(point) for point in [
                    hole.Location().Translated(_axis_offset(hole.Direction(), distance))
                    for distance in (lo, hi)
                ]))
        if len(matches) != 1:
            raise ValueError(f"{ident}: expected one coaxial through-bore that fits the shank")
        intervals.append((*matches[0], ident))
    intervals.sort()
    if abs(intervals[0][0] - start) <= tol:
        exposed = end - intervals[-1][1]
    elif abs(intervals[-1][1] - end) <= tol:
        exposed = intervals[0][0] - start
    else:
        raise ValueError("stack must start at one end of the fastener shank")
    if any(abs(left[1] - right[0]) > tol for left, right in zip(intervals, intervals[1:])):
        raise ValueError("stack has missing or overlapping thickness layers")
    if exposed < -tol:
        raise ValueError("fastener shank does not span the stack")
    if abs(intervals[-1][1] - end) <= tol and abs(intervals[0][0] - start) > tol:
        intervals.reverse()
    return {
        "layers": [{"id": ident, "thickness_mm": hi - lo} for lo, hi, ident in intervals],
        "thickness_mm": sum(hi - lo for lo, hi, _ in intervals),
        "exposed_mm": max(0.0, exposed),
        "shank_length_mm": end - start,
        "nominal_diameter_mm": diameter,
        "coaxial": True,
    }


def _axis_offset(direction, distance):
    from OCP.gp import gp_Vec

    return gp_Vec(*(value * distance for value in direction.Coord()))


def texture_extrude(body: Solid, heights: list) -> Solid:
    """Build a watertight, +Z raster relief on a native rectangular base."""
    from OCP.BRepLib import BRepLib
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepBuilderAPI import (
        BRepBuilderAPI_MakeFace,
        BRepBuilderAPI_MakePolygon,
        BRepBuilderAPI_MakeSolid,
        BRepBuilderAPI_Sewing,
    )
    from OCP.Bnd import Bnd_Box
    from OCP.gp import gp_Pnt
    from OCP.TopAbs import TopAbs_SHELL
    from OCP.TopoDS import TopoDS

    if type(heights) is not list or not 2 <= len(heights) <= 16:
        raise ValueError("height raster must contain 2–16 rows")
    if type(heights[0]) is not list or not 2 <= len(heights[0]) <= 16:
        raise ValueError("height raster must contain 2–16 columns")
    ny, nx = len(heights), len(heights[0])
    if any(type(row) is not list or len(row) != nx for row in heights) or any(
        type(h) not in (int, float) or not 0.001 <= h <= 10000
        for row in heights for h in row
    ):
        raise ValueError("height raster must be rectangular with finite heights in [0.001, 10000] mm")
    base_volume = validate_native_solid(body)
    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(body.raw, bounds, False, False)
    x0, y0, bottom, x1, y1, top = bounds.Get()
    dx, dy = x1 - x0, y1 - y0
    if body.face_count() != 6 or not math.isclose(
        dx * dy * (top - bottom), base_volume, rel_tol=1e-9, abs_tol=1e-8
    ):
        raise ValueError("texture extrude requires an axis-aligned, native rectangular solid base")
    points = [[
        (x0 + dx * i / (nx - 1), y0 + dy * j / (ny - 1), top + h)
        for i, h in enumerate(row)
    ] for j, row in enumerate(heights)]
    sewing = BRepBuilderAPI_Sewing(1e-7)

    def face(vertices):
        polygon = BRepBuilderAPI_MakePolygon()
        for vertex in vertices:
            polygon.Add(gp_Pnt(*vertex))
        polygon.Close()
        sewing.Add(BRepBuilderAPI_MakeFace(polygon.Wire()).Face())

    total_cell_height = 0.0
    for j in range(ny - 1):
        for i in range(nx - 1):
            a, b, c, d = points[j][i], points[j][i + 1], points[j + 1][i + 1], points[j + 1][i]
            center = tuple((p + q + r + s) / 4 for p, q, r, s in zip(a, b, c, d))
            total_cell_height += center[2] - top
            for left, right in ((a, b), (b, c), (c, d), (d, a)):
                face((left, right, center))
    boundary = (points[0][:-1] + [row[-1] for row in points[:-1]]
                + points[-1][:0:-1] + [row[0] for row in points[:0:-1]])
    lower = [(x, y, bottom) for x, y, _ in boundary]
    for i in range(len(boundary)):
        j = (i + 1) % len(boundary)
        face((lower[i], lower[j], boundary[j], boundary[i]))
    face(list(reversed(lower)))
    sewing.Perform()
    shell = sewing.SewedShape()
    if shell.ShapeType() != TopAbs_SHELL or sewing.NbFreeEdges() != 0:
        raise KernelAssertError("texture extrude did not produce a closed shell")
    native = BRepBuilderAPI_MakeSolid(TopoDS.Shell_s(shell)).Solid()
    if not BRepLib.OrientClosedSolid_s(native):
        raise KernelAssertError("texture extrude could not orient the closed shell")
    result = Solid("occt", native)
    expected = base_volume + total_cell_height * dx * dy / ((nx - 1) * (ny - 1))
    if not math.isclose(validate_native_solid(result), expected, rel_tol=1e-8, abs_tol=1e-8):
        raise KernelAssertError("texture extrude volume does not match the height raster")
    return result


def _unit(v: Sequence[float]) -> tuple[float, float, float]:
    x, y, z = (float(v[0]), float(v[1]), float(v[2]))
    if not all(math.isfinite(value) for value in (x, y, z)):
        raise KernelAssertError("direction must be finite")
    n = math.hypot(x, y, z)
    if not math.isfinite(n):
        raise KernelAssertError("direction magnitude must be finite")
    if n < 1e-12:
        raise KernelAssertError("zero-length direction")
    result = (x / n, y / n, z / n)
    if not all(math.isfinite(value) for value in result):
        raise KernelAssertError("normalized direction must be finite")
    return result


def _finite_number(value, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise KernelAssertError(f"{label} must be a finite number")
    try:
        result = float(value)
    except OverflowError:
        raise KernelAssertError(f"{label} must be a finite number") from None
    if not math.isfinite(result):
        raise KernelAssertError(f"{label} must be a finite number")
    return result


def _strict_vector(
    value, label: str, *, nonzero: bool = False
) -> tuple[float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise KernelAssertError(f"{label} must have three numeric components")
    result = tuple(_finite_number(component, label) for component in value)
    if nonzero and math.hypot(*result) <= 1e-12:
        raise KernelAssertError(f"{label} must be non-zero")
    return result


def _strict_unit(value, label: str) -> tuple[float, float, float]:
    vector = _strict_vector(value, label, nonzero=True)
    scale = max(abs(component) for component in vector)
    scaled = tuple(component / scale for component in vector)
    length = math.hypot(*scaled)
    return tuple(component / length for component in scaled)


def _pattern_count(value, label: str) -> int:
    number = _finite_number(value, label)
    if not number.is_integer():
        raise KernelAssertError(f"{label} must be a positive integer")
    count = int(number)
    if count < 1 or count > 100:
        raise KernelAssertError(f"{label} must be between 1 and 100")
    return count


def reflect_point(
    p: Sequence[float], point: Sequence[float], normal: Sequence[float]
) -> tuple[float, float, float]:
    nx, ny, nz = _unit(normal)
    dx = float(p[0]) - float(point[0])
    dy = float(p[1]) - float(point[1])
    dz = float(p[2]) - float(point[2])
    d = dx * nx + dy * ny + dz * nz
    return (float(p[0]) - 2 * d * nx, float(p[1]) - 2 * d * ny, float(p[2]) - 2 * d * nz)


def bbox_symmetric(
    lo: Sequence[float],
    hi: Sequence[float],
    point: Sequence[float],
    normal: Sequence[float],
    *,
    tol: float = 0.2,
) -> bool:
    """True if reflecting every bbox corner still lands inside the bbox."""
    corners = (
        (x, y, z)
        for x in (lo[0], hi[0])
        for y in (lo[1], hi[1])
        for z in (lo[2], hi[2])
    )
    for corner in corners:
        rx, ry, rz = reflect_point(corner, point, normal)
        if (
            rx < lo[0] - tol
            or rx > hi[0] + tol
            or ry < lo[1] - tol
            or ry > hi[1] + tol
            or rz < lo[2] - tol
            or rz > hi[2] + tol
        ):
            return False
    return True




def _as_occt(body: Solid) -> Solid:
    if body.backend == "occt":
        return body.copy()
    _require_occt()
    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools
    from OCP.TopoDS import TopoDS_Shape

    sm = require_kernel() if usd_brep_available() else None
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "part.brep"
        writers = []
        raw = body.raw
        for name in ("write_to_file", "write", "save"):
            fn = getattr(raw, name, None)
            if callable(fn):
                writers.append(fn)
        if sm is not None:
            for name in ("write_brep", "write_to_file"):
                fn = getattr(sm, name, None)
                if callable(fn):
                    writers.append(lambda p, _fn=fn: _fn(raw, str(p)))
        for writer in writers:
            try:
                writer(str(path))
            except TypeError:
                try:
                    writer(path)
                except Exception:
                    continue
            except Exception:
                continue
            if not path.exists() or path.stat().st_size == 0:
                continue
            header = path.read_bytes()[:256].lstrip()
            if not (header.startswith(b"DBRep_DrawableShape") or header.startswith(b"CASCADE Topology")):
                continue
            shape = TopoDS_Shape()
            if BRepTools.Read_s(shape, str(path), BRep_Builder()):
                return Solid("occt", shape)
    raise MeasurementUnavailable("exact native OCCT geometry is unavailable; USD surface reconstruction is approximate")

def _occt_faces(shape):
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    out = []
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        out.append(TopoDS.Face_s(exp.Current()))
        exp.Next()
    return out


def assert_solid(body: Solid, *, label: str, min_volume: float = 1e-9) -> float:
    if body.kind != "solid":
        raise KernelAssertError(f"{label} requires a solid; received {body.kind}")
    manifold = body.is_manifold_solid()
    volume = body.volume(VOLUME_ACCURACY)
    if not manifold or volume <= min_volume:
        raise KernelAssertError(
            f"{label}: manifold={manifold} volume={volume:.6f} "
            "(API success is not a pass)"
        )
    return volume


def _solid_from_polygons(polygons, *, native_exact=False) -> Solid:
    from OCP.BRepBuilderAPI import (
        BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon,
        BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing,
    )
    from OCP.BRepLib import BRepLib
    from OCP.TopAbs import TopAbs_SHELL
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Pnt

    sewing = BRepBuilderAPI_Sewing()
    count = 0
    for points in polygons:
        count += 1
        if count > MAX_EXCHANGE_TRIANGLES:
            raise ValueError("polygon import exceeds the 4096 face limit")
        if (
            not 3 <= len(points) <= 1024 or len(set(points)) != len(points)
            or not all(math.isfinite(v) for point in points for v in point)
        ):
            raise ValueError("invalid face vertex list")
        polygon = BRepBuilderAPI_MakePolygon()
        for point in points:
            polygon.Add(gp_Pnt(*point))
        polygon.Close()
        if not polygon.IsDone():
            raise ValueError("imported polygon is degenerate")
        face = BRepBuilderAPI_MakeFace(polygon.Wire())
        if not face.IsDone():
            raise ValueError("imported polygon is not a planar face")
        sewing.Add(face.Face())
    if not count:
        raise ValueError("file contains no polygon faces")
    sewing.Perform()
    shell = sewing.SewedShape()
    if (
        shell.IsNull() or shell.ShapeType() != TopAbs_SHELL
        or sewing.NbFreeEdges() or sewing.NbMultipleEdges()
        or sewing.NbDeletedFaces()
    ):
        raise ValueError("mesh must contain one closed manifold shell")
    solid = BRepBuilderAPI_MakeSolid(TopoDS.Shell_s(shell)).Solid()
    if not BRepLib.OrientClosedSolid_s(solid):
        raise ValueError("mesh shell cannot be oriented")
    return Solid("occt", solid, native_exact=native_exact)


@lru_cache(maxsize=2)
def _solid_format_reader(module_name):
    path = Path(__file__).with_name(f"{module_name}.py")
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _assimp_environment(reader: str) -> dict[str, str]:
    environment = os.environ.copy()
    if sys.platform != "darwin":
        return environment
    executable = Path(reader).resolve()
    library_dirs = [executable.parent.parent / "lib"]
    if executable.parent == Path(sys.prefix).resolve() / "bin":
        spec = importlib.util.find_spec("cmeel")
        if spec and spec.origin:
            library_dirs.insert(0, Path(spec.origin).parent.parent / "cmeel.prefix" / "lib")
    libraries = [str(path) for path in library_dirs if path.is_dir()]
    if libraries:
        for key in ("DYLD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH"):
            environment[key] = os.pathsep.join(
                part for part in (*libraries, environment.get(key, "")) if part
            )
    return environment


def _fbx_triangles(path: Path, source: bytes):
    reader = os.environ.get("CAD_WORKBENCH_ASSIMP")
    if not reader or not Path(reader).is_absolute():
        raise ValueError("FBX import requires an absolute CAD_WORKBENCH_ASSIMP executable path")
    text = source.decode("ascii")
    version = re.search(r"(?m)^\s*FBXVersion:\s*(\d+)\s*$", text)
    units = re.findall(r'(?m)^\s*P:\s*"UnitScaleFactor"[^\n]*,\s*([0-9.eE+-]+)\s*$', text)
    if (
        version is None or not 7000 <= int(version[1]) < 8000 or len(units) != 1
        or not text.rstrip().endswith("}") or text.count("{") != text.count("}")
    ):
        raise ValueError("FBX import requires a complete ASCII 7.x scene with a declared unit scale")
    scale = float(units[0]) * 10
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("FBX unit scale must be positive and finite")
    output = path.with_suffix(".json")
    try:
        subprocess.run(
            [reader, "export", str(path), str(output), "-fassjson", "-tri"],
            cwd=path.parent, check=True, timeout=10, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env=_assimp_environment(reader),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Assimp could not read the FBX scene") from exc
    if output.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("FBX scene exceeds the conversion size limit")
    data = json.loads(output.read_bytes())
    root = data["rootnode"]
    node, = root["children"]
    identity = [1 if i % 5 == 0 else 0 for i in range(16)]
    if (
        any(item["transformation"] != identity for item in (root, node))
        or root.get("meshes") or node.get("children") or node["meshes"] != [0]
    ):
        raise ValueError("FBX import requires one untransformed mesh scene node")
    mesh, = data["meshes"]
    vertices = [
        (x * scale, y * scale, z * scale)
        for x, y, z in zip(*[iter(mesh["vertices"])] * 3, strict=True)
    ]
    for face in mesh["faces"]:
        if len(face) != 3 or min(face) < 0 or max(face) >= len(vertices):
            raise ValueError("FBX import requires indexed triangles")
        yield tuple(vertices[index] for index in face)


def _obj_triangles(source: bytes):
    vertices = []
    for line in source.decode("utf-8-sig").splitlines():
        fields = line.split("#", 1)[0].split()
        if not fields:
            continue
        kind, *values = fields
        if kind == "v" and len(values) == 3:
            vertices.append(tuple(float(v) for v in values))
        elif kind == "f" and len(values) == 3:
            triangle = []
            for ref in values:
                index = int(ref.split("/", 1)[0])
                if not index or index > len(vertices) or index < -len(vertices):
                    raise ValueError("OBJ face references a missing vertex")
                triangle.append(vertices[index - 1 if index > 0 else index])
            yield tuple(triangle)
        elif kind not in {"vn", "vt", "o", "g", "s", "mtllib", "usemtl"}:
            raise ValueError(f"unsupported OBJ record: {kind}")


def _stl_triangles(path: str, source: bytes):
    from OCP.RWStl import RWStl

    binary_count = struct.unpack_from("<I", source, 80)[0] if len(source) >= 84 else -1
    if len(source) == 84 + 50 * binary_count:
        if binary_count > MAX_EXCHANGE_TRIANGLES:
            raise ValueError("triangle import exceeds the 4096 triangle limit")
    elif not (
        source.lstrip().startswith(b"solid ")
        and source.rstrip().splitlines()[-1].lstrip().startswith(b"endsolid")
    ):
        raise ValueError("STL is truncated or has invalid framing")
    mesh = RWStl.ReadFile_s(path)
    if mesh is None or not mesh.NbTriangles():
        raise ValueError("OCCT could not read STL triangles")
    for i in range(1, mesh.NbTriangles() + 1):
        yield tuple(
            (p.X(), p.Y(), p.Z())
            for j in mesh.Triangle(i).Get()
            for p in [mesh.Node(j)]
        )


def _iges_solid(path: str, source: bytes) -> Solid:
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.IGESControl import IGESControl_Reader
    from OCP.TopAbs import TopAbs_SOLID

    lines = source.splitlines()
    if not lines or len(lines[-1]) != 80 or lines[-1][72:73] != b"T":
        raise ValueError("IGES is missing its termination record")
    cursor = 0
    for i, section in enumerate(b"SGDP"):
        count_field = lines[-1][i * 8:(i + 1) * 8]
        if count_field[0] != section:
            raise ValueError("IGES has an invalid section count")
        count = int(count_field[1:])
        if not 0 < count <= len(lines) - cursor - 1:
            raise ValueError("IGES is missing section records")
        for sequence, line in enumerate(lines[cursor:cursor + count], 1):
            if len(line) != 80 or line[72] != section or int(line[73:]) != sequence:
                raise ValueError("IGES has invalid record framing")
        cursor += count
    if cursor != len(lines) - 1:
        raise ValueError("IGES termination does not match its record count")
    reader = IGESControl_Reader()
    if reader.ReadFile(path) != IFSelect_RetDone or reader.TransferRoots() != 1:
        raise ValueError("OCCT could not transfer one IGES root")
    shape = reader.OneShape()
    if shape.IsNull() or shape.ShapeType() != TopAbs_SOLID:
        raise ValueError("IGES must contain one solid B-Rep")
    return Solid("occt", shape, native_exact=True)


def import_exchange_body(suffix: str, source: bytes) -> Solid:
    if suffix != "brep":
        return import_exchange_solid(suffix, source)
    _require_occt()
    if not 0 < len(source) <= MAX_EXCHANGE_BYTES:
        raise ValueError("unsupported exchange format or input size")
    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools
    from OCP.TopoDS import TopoDS_Shape

    shape = TopoDS_Shape()
    BRepTools.Read_s(shape, io.BytesIO(source), BRep_Builder())
    _brep_features().validate_open_result(shape, "sheet")
    return Sheet("occt", shape, native_exact=True)


def import_exchange_solid(suffix: str, source: bytes) -> Solid:
    _require_occt()
    if suffix not in EXCHANGE_SOLID_FORMATS or not 0 < len(source) <= MAX_EXCHANGE_BYTES:
        raise ValueError("unsupported solid format or input size")
    if suffix == "obj":
        solid = _solid_from_polygons(_obj_triangles(source))
    elif suffix == "3dm":
        shape, exact = _solid_format_reader("rhino_import").read(
            source, sew_triangles=lambda faces: _solid_from_polygons(faces).raw,
            max_faces=MAX_EXCHANGE_TRIANGLES,
        )
        solid = Solid("occt", shape, native_exact=exact)
    elif suffix == "sat":
        faces = _solid_format_reader("sat_import").polygons(source, max_faces=MAX_EXCHANGE_TRIANGLES)
        solid = _solid_from_polygons(faces, native_exact=True)
    else:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / f"source.{suffix}"
            path.write_bytes(source)
            if suffix == "stl":
                solid = _solid_from_polygons(_stl_triangles(str(path), source))
            elif suffix == "fbx":
                solid = _solid_from_polygons(_fbx_triangles(path, source))
            else:
                solid = _iges_solid(str(path), source)
    if not math.isfinite(assert_solid(solid, label=f"{suffix.upper()} import")):
        raise ValueError("imported solid must have a finite volume")
    return solid


def measure_solid(body: Solid) -> dict:
    """Return OCCT-backed volume and geometric centroid in mm units.

    A tessellated bounding box or reconstructed USD surface is never used as a
    mass-property substitute. Measurements are available only for geometry
    produced and retained as native OCCT B-Reps.
    """
    if body.kind != "solid":
        return {"available": False, "kind": body.kind, "reason": "solid mass properties require a solid",
                **_brep_features().open_properties(body.raw)}
    if body.backend != "occt":
        return {
            "available": False,
            "exact": False, "accuracy": "approximate",
            "reason": "exact mass properties are unavailable for non-OCCT geometry",
        }
    if not occt_available():
        return {
            "available": False,
            "exact": False, "accuracy": "unavailable",
            "reason": "OCCT is required for trustworthy B-Rep mass properties",
        }
    try:
        occt_body = _as_occt(body)
        if not occt_body.is_manifold_solid():
            raise MeasurementUnavailable("B-Rep is not a valid manifold solid")
        props = _mass_properties(occt_body.raw, centroid=True)
        volume = float(props.Mass())
        center = props.CentreOfMass()
        centroid = [float(center.X()), float(center.Y()), float(center.Z())]
        matrix = props.MatrixOfInertia()
        inertia = [[float(matrix.Value(i + 1, j + 1)) for j in range(3)] for i in range(3)]
        if not math.isfinite(volume) or volume <= 0.0:
            raise MeasurementUnavailable("B-Rep has no positive finite volume")
        if not all(math.isfinite(value) for value in centroid):
            raise MeasurementUnavailable("B-Rep centroid is not finite")
        if not all(math.isfinite(value) for row in inertia for value in row):
            raise MeasurementUnavailable("B-Rep inertia is not finite")
        return {
            "available": True,
            "exact": True, "accuracy": "exact",
            "volume_mm3": volume,
            "centroid_mm": centroid,
            "inertia_mm5": inertia,
            "backend": "occt",
        }
    except MeasurementUnavailable as exc:
        return {"available": False, "exact": False, "accuracy": "unavailable", "reason": str(exc)}
    except Exception as exc:
        return {"available": False, "exact": False, "accuracy": "unavailable", "reason": f"B-Rep measurement unavailable: {exc}"}


def sum_mass_properties(measurements: Sequence[dict]) -> dict:
    """Add disjoint/live-body properties, with centroidal parallel-axis inertia."""
    if not measurements:
        return {"available": False, "exact": False, "accuracy": "unavailable", "reason": "no modeled solids"}
    if any(not row.get("available") or not row.get("exact") or not row.get("inertia_mm5") for row in measurements):
        accuracy = "approximate" if any(row.get("accuracy") == "approximate" for row in measurements) else "unavailable"
        return {"available": False, "exact": False, "accuracy": accuracy, "reason": "exact properties are unavailable for one or more live bodies"}
    volume = sum(row["volume_mm3"] for row in measurements)
    if not math.isfinite(volume) or volume <= 0:
        return {"available": False, "exact": False, "accuracy": "unavailable", "reason": "combined volume is not finite and positive"}
    centroid = [sum(row["volume_mm3"] * row["centroid_mm"][i] for row in measurements) / volume for i in range(3)]
    inertia = [[0.0] * 3 for _ in range(3)]
    for row in measurements:
        offset = [row["centroid_mm"][i] - centroid[i] for i in range(3)]
        squared = sum(v * v for v in offset)
        for i in range(3):
            for j in range(3):
                inertia[i][j] += row["inertia_mm5"][i][j] + row["volume_mm3"] * ((squared if i == j else 0) - offset[i] * offset[j])
    if not all(math.isfinite(value) for value in [volume, *centroid, *(v for row in inertia for v in row)]):
        return {"available": False, "exact": False, "accuracy": "unavailable", "reason": "combined mass properties are not finite"}
    return {"available": True, "exact": True, "accuracy": "exact", "backend": "occt", "volume_mm3": volume,
            "centroid_mm": centroid, "inertia_mm5": inertia, "method": "additive live-body volumes; no overlap subtraction"}


def is_oblique_direction(
    direction: Sequence[float], profile_normal: Sequence[float]
) -> bool:
    dx, dy, dz = direction
    nx, ny, nz = profile_normal
    dlen = math.sqrt(dx * dx + dy * dy + dz * dz)
    nlen = math.sqrt(nx * nx + ny * ny + nz * nz)
    if dlen == 0 or nlen == 0:
        return True
    dot = abs((dx * nx + dy * ny + dz * nz) / (dlen * nlen))
    return dot < ORTHOGONAL_DOT_MIN


def refuse_cross_brep_fillet() -> None:
    raise RefusedProductApi(
        "cross-brep fillet_edges is not a product API; "
        "every edge must belong to the target body"
    )


def refuse_remove_fillet() -> None:
    raise RefusedProductApi("remove_fillet is not a product API")


def refuse_mirror_union() -> None:
    raise RefusedProductApi(
        "mirror-union (boolean after a reflecting scale) is not a product API"
    )


def _prefer_usd() -> bool:
    return not occt_available() and usd_brep_available()


def _require_occt():
    if not occt_available():
        raise RuntimeError("OCP/OCCT is required when usd-brep cannot do this op")


def official_symmetric_part() -> Solid:
    """Issue #1 official box+cylinder (volume 2559.77, x=[-8, 30]).

    Prefer OCCT when available so SetMirror round-trips exactly. usd-brep
    dumps are SMLib-native and only approximate under face rebuild.
    """
    if occt_available():
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
        from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

        box = BRepPrimAPI_MakeBox(gp_Pnt(0, -5, 0), 30, 10, 6).Shape()
        cyl = BRepPrimAPI_MakeCylinder(
            gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 8, 6
        ).Shape()
        out = Solid("occt", BRepAlgoAPI_Fuse(box, cyl).Shape(), native_exact=True)
        assert_solid(out, label="official_symmetric_part")
        return out
    if _prefer_usd():
        sm = require_kernel()
        part = sm.boolean_union(
            sm.create_box((0, -5, 0), 30, 10, 6).copy(),
            sm.create_cylinder((0, 0, 0), 8, 6).copy(),
        )
        out = Solid("usd-brep", part)
        assert_solid(out, label="official_symmetric_part")
        return out
    raise RuntimeError("no geometry kernel for official_symmetric_part")


def box(origin=(0.0, 0.0, 0.0), length=10.0, width=10.0, height=10.0) -> Solid:
    if _prefer_usd():
        sm = require_kernel()
        out = Solid("usd-brep", sm.create_box(tuple(origin), length, width, height))
        assert_solid(out, label="box")
        return out
    _require_occt()
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt

    out = Solid(
        "occt",
        BRepPrimAPI_MakeBox(gp_Pnt(*origin), length, width, height).Shape(),
        native_exact=True,
    )
    assert_solid(out, label="box")
    return out


def _occt_rotate_z180(shape):
    from math import pi

    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

    tr = gp_Trsf()
    tr.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), pi)
    return BRepBuilderAPI_Transform(shape, tr, True).Shape()


def symmetric_union(body: Solid | None = None) -> Solid:
    """Union with a 180° rotate. Never boolean_union(a, scale-mirror(a))."""
    if body is None:
        body = official_symmetric_part()
    if body.backend == "usd-brep":
        sm = require_kernel()
        a = body.raw.copy()
        rotated = sm.rotate(a.copy(), (0, 0, 0), (0, 0, 1), 180.0)
        assert_solid(Solid("usd-brep", rotated), label="symmetric_union.rotate")
        out = Solid("usd-brep", sm.boolean_union(a.copy(), rotated.copy()))
        assert_solid(out, label="symmetric_union")
        return out
    _require_occt()
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse

    a = body.copy().raw
    rotated = _occt_rotate_z180(a)
    fused = BRepAlgoAPI_Fuse(a, rotated).Shape()
    out = Solid("occt", fused, native_exact=body.native_exact)
    assert_solid(out, label="symmetric_union")
    return out


def extrude(
    size_xy: tuple[float, float] = (2.0, 2.0),
    direction: Sequence[float] = (0.0, 0.0, 1.0),
    distance: float = 3.0,
    *,
    profile_normal: Sequence[float] = (0.0, 0.0, 1.0),
    curves=None,
) -> Solid:
    """Orthogonal: usd-brep linear_sweep. Oblique: non_manifold sweep or OCCT prism."""
    direction = tuple(direction)
    oblique = is_oblique_direction(direction, profile_normal)
    if _prefer_usd() and not oblique:
        sm = require_kernel()
        profile = curves if curves is not None else sm.create_rectangle((0, 0, 0), *size_xy)
        out = Solid("usd-brep", sm.linear_sweep(profile, direction, distance))
        assert_solid(out, label="extrude.ortho")
        return out
    if _prefer_usd() and oblique:
        sm = require_kernel()
        profile = curves if curves is not None else sm.create_rectangle((0, 0, 0), *size_xy)
        faces = sm.create_planar_faces(profile)
        raw = sm.non_manifold_linear_sweep(
            faces, direction, distance, faces=faces.faces()
        )
        out = Solid("usd-brep", raw)
        try:
            assert_solid(out, label="extrude.oblique")
            return out
        except KernelAssertError:
            pass  # fall through to OCCT
    _require_occt()
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Pnt, gp_Vec

    lx, ly = size_xy
    hx, hy = lx / 2.0, ly / 2.0
    poly = BRepBuilderAPI_MakePolygon()
    for pt in ((-hx, -hy, 0), (hx, -hy, 0), (hx, hy, 0), (-hx, hy, 0)):
        poly.Add(gp_Pnt(*pt))
    poly.Close()
    face = BRepBuilderAPI_MakeFace(poly.Wire()).Face()
    vec = gp_Vec(*direction)
    if vec.Magnitude() == 0:
        raise KernelAssertError("extrude: zero direction")
    vec.Normalize()
    vec.Scale(distance)
    out = Solid("occt", BRepPrimAPI_MakePrism(face, vec).Shape(), native_exact=True)
    assert_solid(out, label="extrude")
    return out


def _occt_vertical_edges(shape):
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_VERTEX
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    edges = []
    exp = TopExp_Explorer(shape, TopAbs_EDGE)
    while exp.More():
        edge = TopoDS.Edge_s(exp.Current())
        verts = TopExp_Explorer(edge, TopAbs_VERTEX)
        pts = []
        while verts.More():
            pnt = BRep_Tool.Pnt_s(TopoDS.Vertex_s(verts.Current()))
            pts.append((pnt.X(), pnt.Y(), pnt.Z()))
            verts.Next()
        if len(pts) >= 2 and abs(pts[0][2] - pts[1][2]) > 1:
            edges.append(edge)
        exp.Next()
    return edges


def fillet_own_edges(body: Solid | None = None, *, radius: float = 1.0) -> Solid:
    """Fillet vertical edges of the target body only. Never foreign edges.

    Prefer OCCT when available so blend faces stay ``GeomAbs_Cylinder`` and
    ``remove_recognized_fillets`` can defeaturing them. usd-brep fillet is
    kept as fallback when OCP is missing.
    """
    if body is None:
        body = box((0, 0, 0), 10, 10, 10)
    if occt_available():
        from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
        from OCP.gp import gp_Pnt

        # Axis-aligned 6-face boxes: native MakeBox (sewn rebuild splits badly for fillets).
        if body.backend != "occt" and body.face_count() == 6:
            lo, hi = body.bounding_box(True)
            src = Solid(
                "occt",
                BRepPrimAPI_MakeBox(
                    gp_Pnt(lo[0], lo[1], lo[2]),
                    hi[0] - lo[0],
                    hi[1] - lo[1],
                    hi[2] - lo[2],
                ).Shape(),
            )
        else:
            src = body if body.backend == "occt" else _as_occt(body)
        mk = BRepFilletAPI_MakeFillet(src.raw)
        for edge in _occt_vertical_edges(src.raw):
            mk.Add(radius, edge)
        out = Solid("occt", mk.Shape(), native_exact=src.native_exact)
        assert_solid(out, label="fillet_own_edges")
        return out
    if body.backend == "usd-brep":
        sm = require_kernel()

        def vertical(b):
            return [
                e
                for e in b.edges()
                if abs(e.start_vertex().point()[2] - e.end_vertex().point()[2]) > 1
            ]

        edges = vertical(body.raw)
        for edge in edges:
            if edge.brep() is not body.raw and edge.brep() != body.raw:
                refuse_cross_brep_fillet()
        out = Solid("usd-brep", sm.fillet_edges(body.raw, edges, radius=radius))
        assert_solid(out, label="fillet_own_edges")
        return out
    raise RuntimeError("no geometry kernel for fillet_own_edges")


def replay_unfillet(pre_fillet_copy: Solid | None) -> Solid:
    """Do not call remove_fillet. Return the pre-fillet copy."""
    if pre_fillet_copy is None:
        refuse_remove_fillet()
    out = pre_fillet_copy.copy()
    assert_solid(out, label="replay_unfillet")
    return out


def cylinder(
    origin=(0.0, 0.0, 0.0), radius=2.0, height=10.0
) -> Solid:
    if _prefer_usd():
        sm = require_kernel()
        out = Solid("usd-brep", sm.create_cylinder(tuple(origin), radius, height))
        assert_solid(out, label="cylinder")
        return out
    _require_occt()
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    out = Solid(
        "occt",
        BRepPrimAPI_MakeCylinder(
            gp_Ax2(gp_Pnt(*origin), gp_Dir(0, 0, 1)), radius, height
        ).Shape(),
        native_exact=True,
    )
    assert_solid(out, label="cylinder")
    return out


def sphere(radius=5.0, center=(0.0, 0.0, 0.0)) -> Solid:
    if _prefer_usd():
        sm = require_kernel()
        create = getattr(sm, "create_sphere")
        try:
            raw = create(tuple(center), radius)
        except TypeError:
            raw = create(radius)
        out = Solid("usd-brep", raw)
        assert_solid(out, label="sphere")
        return out
    _require_occt()
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeSphere
    from OCP.gp import gp_Pnt

    out = Solid("occt", BRepPrimAPI_MakeSphere(gp_Pnt(*center), radius).Shape(), native_exact=True)
    assert_solid(out, label="sphere")
    return out


def torus(center=(0.0, 0.0, 0.0), major_radius=5.0, minor_radius=1.0) -> Solid:
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeTorus
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    out = Solid("occt", BRepPrimAPI_MakeTorus(gp_Ax2(gp_Pnt(*center), gp_Dir(0, 0, 1)), major_radius, minor_radius).Shape(), native_exact=True)
    assert_solid(out, label="torus")
    return out


def _occt_primitive_or_convert(body: Solid) -> Solid:
    return _as_occt(body)



def _occt_boolean(left: Solid, right: Solid, kind: str) -> Solid:
    assert_solid(left, label=kind)
    assert_solid(right, label=kind)
    if left.backend == "occt" and right.backend == "occt":
        out = Solid("occt", _brep_features().boolean(left.copy().raw, right.copy().raw, kind),
                    native_exact=left.native_exact and right.native_exact)
        _brep_features().validate_shape(out.raw)
        assert_solid(out, label=f"boolean_{kind}")
        return out
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse

    a = _occt_primitive_or_convert(left).raw
    b = _occt_primitive_or_convert(right).raw
    if kind == "union":
        raw = BRepAlgoAPI_Fuse(a, b).Shape()
    elif kind == "difference":
        raw = BRepAlgoAPI_Cut(a, b).Shape()
    elif kind == "intersection":
        raw = BRepAlgoAPI_Common(a, b).Shape()
    else:
        raise ValueError(kind)
    preserve_native = left.native_exact and right.native_exact
    out = Solid("occt", raw, native_exact=preserve_native)
    assert_solid(out, label=f"boolean_{kind}")
    return out


def boolean_union(left: Solid, right: Solid) -> Solid:
    # Prefer OCCT when available so fillet/unfillet see real B-Rep topology.
    if occt_available():
        return _occt_boolean(left, right, "union")
    if left.backend == "usd-brep" and right.backend == "usd-brep":
        sm = require_kernel()
        out = Solid("usd-brep", sm.boolean_union(left.copy().raw, right.copy().raw))
        assert_solid(out, label="boolean_union")
        return out
    return _occt_boolean(left, right, "union")


def boolean_difference(left: Solid, right: Solid) -> Solid:
    if occt_available():
        return _occt_boolean(left, right, "difference")
    if left.backend == "usd-brep" and right.backend == "usd-brep":
        sm = require_kernel()
        out = Solid(
            "usd-brep", sm.boolean_difference(left.copy().raw, right.copy().raw)
        )
        assert_solid(out, label="boolean_difference")
        return out
    return _occt_boolean(left, right, "difference")


def boolean_intersection(left: Solid, right: Solid) -> Solid:
    if occt_available():
        return _occt_boolean(left, right, "intersection")
    if left.backend == "usd-brep" and right.backend == "usd-brep":
        sm = require_kernel()
        out = Solid(
            "usd-brep", sm.boolean_intersection(left.copy().raw, right.copy().raw)
        )
        assert_solid(out, label="boolean_intersection")
        return out
    return _occt_boolean(left, right, "intersection")


def revolve(
    *,
    inner=0.0,
    outer=2.0,
    height=10.0,
    angle_deg=360.0,
) -> Solid:
    """Revolve an XZ rectangle about +Z (usd-brep rotational_sweep)."""
    if _prefer_usd():
        sm = require_kernel()
        # rectangle in XY then... official API takes curves + axis.
        # A 2×height rectangle on +X swept 360° about Z is a cylinder / ring.
        w = outer - inner
        cx = (inner + outer) / 2.0
        curves = sm.create_rectangle((cx, 0.0, height / 2.0), w, height)
        try:
            raw = sm.rotational_sweep(curves, (0, 0, 0), (0, 0, 1), angle_deg)
            out = Solid("usd-brep", raw)
            assert_solid(out, label="revolve")
            return out
        except (KernelAssertError, Exception):
            pass
    _require_occt()
    from math import radians

    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt

    poly = BRepBuilderAPI_MakePolygon()
    for pt in (
        (inner, 0.0, 0.0),
        (outer, 0.0, 0.0),
        (outer, 0.0, height),
        (inner, 0.0, height),
    ):
        poly.Add(gp_Pnt(*pt))
    poly.Close()
    face = BRepBuilderAPI_MakeFace(poly.Wire()).Face()
    raw = BRepPrimAPI_MakeRevol(
        face, gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), radians(angle_deg)
    ).Shape()
    out = Solid("occt", raw, native_exact=True)
    assert_solid(out, label="revolve")
    return out


def shell(body: Solid, distance: float) -> Solid:
    """+distance = outward hollow; −distance = inward hollow."""
    if occt_available():
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
        from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffsetShape
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
        from OCP.gp import gp_Pnt

        src = _occt_primitive_or_convert(body)
        if distance < 0:
            mk = BRepOffsetAPI_MakeOffsetShape()
            mk.PerformByJoin(src.raw, distance, 1e-4)
            inner = mk.Shape()
            raw = BRepAlgoAPI_Cut(src.raw, inner).Shape()
            out = Solid("occt", raw, native_exact=src.native_exact)
            assert_solid(out, label="shell.inward")
            return out
        (lo, hi) = src.bounding_box(True)
        sx, sy, sz = hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]
        if abs(src.volume() - sx * sy * sz) < 1.0:
            t = distance
            outer = BRepPrimAPI_MakeBox(
                gp_Pnt(lo[0] - t, lo[1] - t, lo[2] - t),
                sx + 2 * t,
                sy + 2 * t,
                sz + 2 * t,
            ).Shape()
            raw = BRepAlgoAPI_Cut(outer, src.raw).Shape()
            out = Solid("occt", raw, native_exact=src.native_exact)
            assert_solid(out, label="shell.outward")
            return out
        mk = BRepOffsetAPI_MakeOffsetShape()
        mk.PerformByJoin(src.raw, distance, 1e-4)
        raw = BRepAlgoAPI_Cut(mk.Shape(), src.raw).Shape()
        out = Solid("occt", raw, native_exact=src.native_exact)
        assert_solid(out, label="shell.outward")
        return out
    if body.backend == "usd-brep":
        sm = require_kernel()
        out = Solid("usd-brep", sm.shell_brep(body.copy().raw, distance))
        assert_solid(out, label="shell")
        return out
    raise RuntimeError("no geometry kernel for shell")


def planar_cut(
    body: Solid,
    point: Sequence[float] = (5.0, 0.0, 0.0),
    normal: Sequence[float] = (1.0, 0.0, 0.0),
):
    """Keep the half-space the normal points into."""
    if body.backend == "usd-brep":
        sm = require_kernel()
        try:
            raw = sm.cut(body.copy().raw, tuple(point), tuple(normal))
            out = Solid("usd-brep", raw)
            assert_solid(out, label="planar_cut")
            return out
        except (KernelAssertError, Exception):
            # usd-brep cut often returns volume 0 / non-manifold — fall through.
            pass
    _require_occt()
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Splitter
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopTools import TopTools_ListOfShape
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

    src = _as_occt(body)
    plane = gp_Pln(gp_Pnt(*point), gp_Dir(*normal))
    face = BRepBuilderAPI_MakeFace(plane).Face()
    args, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    args.Append(src.copy().raw)
    tools.Append(face)
    splitter = BRepAlgoAPI_Splitter()
    splitter.SetArguments(args)
    splitter.SetTools(tools)
    splitter.Build()
    nx, ny, nz = normal
    px, py, pz = point
    best = None
    best_score = None
    exp = TopExp_Explorer(splitter.Shape(), TopAbs_SOLID)
    while exp.More():
        sol = TopoDS.Solid_s(exp.Current())
        props = _mass_properties(sol, centroid=True)
        cx, cy, cz = props.CentreOfMass().X(), props.CentreOfMass().Y(), props.CentreOfMass().Z()
        score = (cx - px) * nx + (cy - py) * ny + (cz - pz) * nz
        if best_score is None or score > best_score:
            best, best_score = sol, score
        exp.Next()
    if best is None:
        raise KernelAssertError("planar_cut: no solid piece")
    out = Solid("occt", best, native_exact=src.native_exact)
    assert_solid(out, label="planar_cut")
    return out


def translate(body: Solid, offset: Sequence[float] = (5.0, 0.0, 0.0)) -> Solid:
    if body.backend == "usd-brep":
        sm = require_kernel()
        raw = sm.translate(body.copy().raw, tuple(offset))
        out = Solid("usd-brep", raw)
        assert_solid(out, label="translate")
        return out
    _require_occt()
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Trsf, gp_Vec

    tr = gp_Trsf()
    tr.SetTranslation(gp_Vec(*offset))
    raw = BRepBuilderAPI_Transform(body.copy().raw, tr, True).Shape()
    out = Solid("occt", raw, native_exact=body.native_exact)
    assert_solid(out, label="translate")
    return out


def _best_occt_face(body: Solid, point: Sequence[float], normal: Sequence[float] | None):
    """Match a geometric query to an OCCT face (same skip rules as tessellate)."""
    src = _as_occt(body)
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    BRepMesh_IncrementalMesh(src.raw, 0.2, False, 0.5, True)
    near = _vec3(point)
    nrm = _unit(normal) if normal is not None else None
    exp = TopExp_Explorer(src.raw, TopAbs_FACE)
    best = None
    best_score = None
    while exp.More():
        face = TopoDS.Face_s(exp.Current())
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        if tri is None:
            exp.Next()
            continue
        trsf = loc.Transformation()
        nodes = []
        for i in range(1, tri.NbNodes() + 1):
            pnt = tri.Node(i)
            if not loc.IsIdentity():
                pnt.Transform(trsf)
            nodes.append((float(pnt.X()), float(pnt.Y()), float(pnt.Z())))
        centroid = (
            sum(p[0] for p in nodes) / len(nodes),
            sum(p[1] for p in nodes) / len(nodes),
            sum(p[2] for p in nodes) / len(nodes),
        )
        n1, n2, n3 = tri.Triangle(1).Get()
        if face.Orientation() == TopAbs_REVERSED:
            n1, n2, n3 = n1, n3, n2
        a, b, c = nodes[n1 - 1], nodes[n2 - 1], nodes[n3 - 1]
        face_n = _unit(_cross((b[0] - a[0], b[1] - a[1], b[2] - a[2]), (c[0] - a[0], c[1] - a[1], c[2] - a[2])))
        dist = math.sqrt(
            (centroid[0] - near[0]) ** 2
            + (centroid[1] - near[1]) ** 2
            + (centroid[2] - near[2]) ** 2
        )
        score = dist if nrm is None else dist + (1.0 - abs(_dot3(nrm, face_n))) * 2.0
        if best_score is None or score < best_score:
            best, best_score = (face, face_n), score
        exp.Next()
    if best is None:
        raise KernelAssertError("press_pull: no face matched the query")
    return best


def press_pull(
    body: Solid,
    point: Sequence[float] = (10.0, 5.0, 5.0),
    normal: Sequence[float] = (1.0, 0.0, 0.0),
    distance: float = 2.0,
) -> Solid:
    """Offset a planar face along its normal. History stores a query + distance.

    Positive distance grows the solid (fuse a prism). Negative cuts inward.
    Zero is refused so a failed edit cannot look like success.
    """
    if abs(float(distance)) < 1e-6:
        raise KernelAssertError("press_pull: distance must be non-zero")
    face, face_n = _best_occt_face(body, point, normal)
    outward = _unit(normal) if _dot3(normal, face_n) >= 0 else tuple(-c for c in _unit(normal))
    _require_occt()
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
    from OCP.gp import gp_Vec

    grow = float(distance) > 0
    step = outward if grow else (-outward[0], -outward[1], -outward[2])
    vec = gp_Vec(*step)
    vec.Normalize()
    vec.Scale(abs(float(distance)))
    prism = BRepPrimAPI_MakePrism(face, vec).Shape()
    src = _as_occt(body).copy()
    if grow:
        raw = BRepAlgoAPI_Fuse(src.raw, prism).Shape()
        label = "press_pull.grow"
    else:
        raw = BRepAlgoAPI_Cut(src.raw, prism).Shape()
        label = "press_pull.cut"
    unif = ShapeUpgrade_UnifySameDomain(raw)
    unif.Build()
    out = Solid("occt", unif.Shape(), native_exact=src.native_exact)
    assert_solid(out, label=label)
    return out


def _occt_mirror_shape(shape, point: Sequence[float], normal: Sequence[float]):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf

    nx, ny, nz = _unit(normal)
    tr = gp_Trsf()
    tr.SetMirror(gp_Ax2(gp_Pnt(*point), gp_Dir(nx, ny, nz)))
    return BRepBuilderAPI_Transform(shape, tr, True).Shape()


def mirror(
    body: Solid,
    point: Sequence[float] = (0.0, 0.0, 0.0),
    normal: Sequence[float] = (1.0, 0.0, 0.0),
) -> Solid:
    """Reflect a solid across an arbitrary plane. Never usd-brep scale-mirror."""
    point = _strict_vector(point, "mirror point")
    normal = _strict_unit(normal, "mirror normal")
    src = _as_occt(body)
    raw = _occt_mirror_shape(src.raw, point, normal)
    out = Solid("occt", raw, native_exact=src.native_exact)
    vol = assert_solid(out, label="mirror")
    if abs(vol - src.volume()) > 0.5:
        raise KernelAssertError(f"mirror: volume {vol} != source {src.volume()}")
    return out


def mirror_union(
    body: Solid | None = None,
    point: Sequence[float] = (0.0, 0.0, 0.0),
    normal: Sequence[float] = (1.0, 0.0, 0.0),
) -> Solid:
    """True Mirror: union the body with its reflection across the plane."""
    point = _strict_vector(point, "mirror point")
    normal = _strict_unit(normal, "mirror normal")
    if body is None:
        body = official_symmetric_part()
    src = _as_occt(body)
    mirrored = _occt_mirror_shape(src.copy().raw, point, normal)
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse

    fuse = BRepAlgoAPI_Fuse(src.copy().raw, mirrored)
    if not fuse.IsDone():
        raise KernelAssertError("mirror_union: native OCCT fuse failed")
    out = Solid("occt", fuse.Shape(), native_exact=src.native_exact)
    assert_solid(out, label="mirror_union")
    # An oblique reflection need not preserve its axis-aligned bounding box.
    if sum(abs(component) > 1e-12 for component in normal) == 1:
        lo, hi = out.bounding_box(True)
        if not bbox_symmetric(lo, hi, point, normal):
            raise KernelAssertError(
                f"mirror_union: bbox {lo}..{hi} is not symmetric across {point} {normal}"
            )
    return out


_BLEND_U_SPAN_MAX = math.pi * 2.0 - 1e-3


def _recognized_blend_faces(shape) -> list:
    """Constant-radius cylindrical / toroidal / spherical blend faces.

    Full cylinders (U-span ≈ 2π: holes, primitive cylinders) are excluded.
    Chamfers, variable-radius, and intended partial-cylinder features are
    not claimed — those still need replay_unfillet.
    """
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Sphere, GeomAbs_Torus

    found = []
    for face in _occt_faces(shape):
        surf = BRepAdaptor_Surface(face)
        kind = surf.GetType()
        if kind == GeomAbs_Cylinder:
            span = surf.LastUParameter() - surf.FirstUParameter()
            if span < _BLEND_U_SPAN_MAX:
                found.append(face)
        elif kind in (GeomAbs_Torus, GeomAbs_Sphere):
            found.append(face)
    return found


def remove_recognized_fillets(body: Solid) -> Solid:
    """Delete recognized constant-radius blends. Never call usd-brep remove_fillet.

    Identification is only for cylindrical blends with U-span < 2π plus
    spherical / toroidal corner blends. If none are found, or defeaturing
    does not change the body, this raises instead of returning a lie.
    replay_unfillet remains the guaranteed path when a pre-fillet copy exists.
    """
    src = _occt_primitive_or_convert(body)
    faces = _recognized_blend_faces(src.raw)
    if not faces:
        raise KernelAssertError(
            "remove_recognized_fillets: no constant-radius blend faces; "
            "use replay_unfillet with a pre-fillet copy"
        )
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Defeaturing

    mk = BRepAlgoAPI_Defeaturing()
    mk.SetShape(src.raw)
    for face in faces:
        mk.AddFaceToRemove(face)
    mk.Build()
    if not mk.IsDone():
        raise KernelAssertError(
            "remove_recognized_fillets: defeaturing failed; use replay_unfillet"
        )
    out = Solid("occt", mk.Shape(), native_exact=src.native_exact)
    vol = assert_solid(out, label="remove_recognized_fillets")
    if out.face_count() >= src.face_count() and abs(vol - src.volume()) < 1e-3:
        raise KernelAssertError(
            "remove_recognized_fillets: body unchanged (would be a lying remove)"
        )
    return out


def _cross(a: Sequence[float], b: Sequence[float]) -> tuple[float, float, float]:
    return (
        float(a[1]) * float(b[2]) - float(a[2]) * float(b[1]),
        float(a[2]) * float(b[0]) - float(a[0]) * float(b[2]),
        float(a[0]) * float(b[1]) - float(a[1]) * float(b[0]),
    )


def _arbitrary_xdir(normal: Sequence[float]) -> tuple[float, float, float]:
    nx, ny, nz = _unit(normal)
    if abs(nz) < 0.9:
        return _unit((-ny, nx, 0.0))
    return _unit((nz, 0.0, -nx))


def _vec3(value: Sequence[float]) -> tuple[float, float, float]:
    return (float(value[0]), float(value[1]), float(value[2]))


def _dot3(a: Sequence[float], b: Sequence[float]) -> float:
    return float(a[0]) * float(b[0]) + float(a[1]) * float(b[1]) + float(a[2]) * float(b[2])


def _finite_vec3(value: Sequence[float], label: str = "point") -> tuple[float, float, float]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != 3:
        raise KernelAssertError(f"{label} must be a finite 3-vector")
    if any(isinstance(component, bool) for component in value):
        raise KernelAssertError(f"{label} must be a finite 3-vector")
    try:
        result = tuple(float(component) for component in value)
    except (TypeError, ValueError, OverflowError):
        raise KernelAssertError(f"{label} must be a finite 3-vector") from None
    if not all(math.isfinite(component) for component in result):
        raise KernelAssertError(f"{label} must be a finite 3-vector")
    return result


def plane_frame(
    origin: Sequence[float],
    normal: Sequence[float],
    xdir: Sequence[float],
    name: str = "plane",
    kind: str = "construction",
) -> dict:
    """Return a finite right-handed orthonormal plane frame."""
    origin3 = _finite_vec3(origin, "plane origin")
    normal3 = _unit(_finite_vec3(normal, "plane normal"))
    xraw = _finite_vec3(xdir, "plane x direction")
    projection = _dot3(normal3, xraw)
    xorth = tuple(xraw[i] - normal3[i] * projection for i in range(3))
    x3 = _unit(xorth)
    y3 = _unit(_cross(normal3, x3))
    return {
        "name": str(name),
        "kind": str(kind),
        "origin": origin3,
        "normal": normal3,
        "xdir": x3,
        "ydir": y3,
    }


def _validated_plane(plane: dict) -> dict:
    if not isinstance(plane, dict):
        raise KernelAssertError("work plane must be a frame")
    normal = _finite_vec3(plane.get("normal"), "plane normal")
    xdir = plane.get("xdir") or _arbitrary_xdir(normal)
    return plane_frame(
        plane.get("origin"), normal, xdir,
        name=plane.get("name", "plane"), kind=plane.get("kind", "construction"),
    )


def _distance3(a: Sequence[float], b: Sequence[float]) -> float:
    return math.sqrt(sum((float(a[i]) - float(b[i])) ** 2 for i in range(3)))


def work_plane(kind: str = "xy") -> dict:
    """World work plane. No sketch solver — just origin + normal + xdir."""
    table = {
        "xy": ((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0)),
        "xz": ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0)),
        "yz": ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
    }
    if kind not in table:
        raise KernelAssertError(f"unknown world plane {kind!r}")
    origin, normal, xdir = table[kind]
    return {"name": f"world-{kind}", "kind": kind, "origin": origin, "normal": normal, "xdir": xdir}


def work_axis(kind: str = "x") -> dict:
    """World work axis."""
    table = {
        "x": ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0)),
        "y": ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
        "z": ((0.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    }
    if kind not in table:
        raise KernelAssertError(f"unknown world axis {kind!r}")
    origin, direction = table[kind]
    return {"name": f"world-{kind}", "kind": kind, "origin": origin, "direction": direction}


def work_point(xyz: Sequence[float] = (0.0, 0.0, 0.0), name: str = "origin") -> dict:
    """Named construction point."""
    return {"name": name, "kind": "xyz", "origin": _vec3(xyz)}


def pattern_construction_copies(seed: dict, *, count: int, spacing: float = 5, direction=None,
                                layout="linear", axis_origin=(0, 0, 0), axis_dir=(0, 0, 1),
                                angle_deg=360, curve=None, path_start=(0, 0, 0), path_end=(24, 0, 0),
                                orientation="identical", reverse=False, path_fraction=1, banking="minimal", up_vector=(0, 0, 1), bank_deg=0) -> list[dict]:
    """Transform construction definitions only; count includes the unchanged seed."""
    count = _pattern_count(count, "construction pattern count")
    origin = _strict_vector(seed["origin"], "construction seed origin")
    for key in ("normal", "direction", "xdir"):
        if key in seed:
            _strict_vector(seed[key], f"construction seed {key}", nonzero=True)
    if layout == "circular":
        transforms = _circular_transforms(count=count, angle_deg=angle_deg,
            axis_origin=axis_origin, axis_dir=_strict_unit(axis_dir, "construction rotation axis"))
    elif layout == "path":
        transforms = _path_transforms(count=count, curve=curve, path_start=path_start, path_end=path_end,
            orientation=orientation, reverse=reverse, path_fraction=path_fraction, banking=banking, up_vector=up_vector, bank_deg=bank_deg)
    elif layout != "linear":
        raise KernelAssertError("construction layout must be linear, circular, or path")
    else:
        spacing = _finite_number(spacing, "construction pattern spacing")
        if direction is None:
            direction = seed.get("normal", seed.get("direction", [1, 0, 0]))
        unit = _strict_unit(direction, "construction pattern direction")
        copies = []
        for instance in range(1, count):
            item = copy.deepcopy(seed)
            item["origin"] = _strict_vector(tuple(origin[i] + instance * spacing * unit[i] for i in range(3)),
                                            "construction pattern station")
            copies.append(item)
        return copies
    copies = []
    for transform in transforms:
        item = copy.deepcopy(seed)
        item["origin"] = _strict_vector(_feature_point(origin, transform), "construction pattern station")
        for key in ("normal", "direction", "xdir"):
            if key in seed:
                item[key] = _strict_vector(_feature_point(seed[key], transform, True), f"construction {key}", nonzero=True)
        copies.append(item)
    return copies


def plane_from_points(
    a: Sequence[float],
    b: Sequence[float],
    c: Sequence[float],
    name: str = "plane-3pt",
) -> dict:
    a3 = _finite_vec3(a, "point A")
    b3 = _finite_vec3(b, "point B")
    c3 = _finite_vec3(c, "point C")
    xdir = _unit((b3[0] - a3[0], b3[1] - a3[1], b3[2] - a3[2]))
    ac = (c3[0] - a3[0], c3[1] - a3[1], c3[2] - a3[2])
    normal = _unit(_cross(xdir, ac))
    return plane_frame(a3, normal, xdir, name=name, kind="points")


def plane_from_axis_point(axis: dict, point: Sequence[float], name: str = "plane-axis") -> dict:
    """Plane that contains the axis and the point."""
    origin = _vec3(axis["origin"])
    direction = _unit(axis["direction"])
    pt = _vec3(point)
    offset = (pt[0] - origin[0], pt[1] - origin[1], pt[2] - origin[2])
    crossed = _cross(direction, offset)
    if math.sqrt(_dot3(crossed, crossed)) < 1e-9:
        normal = _arbitrary_xdir(direction)
    else:
        normal = _unit(crossed)
    frame = plane_frame(origin, normal, direction, name=name, kind="axis-point")
    frame.pop("ydir")
    return frame


def midplane(a: Sequence[float], b: Sequence[float], name: str = "midplane") -> dict:
    a3, b3 = _vec3(a), _vec3(b)
    origin = ((a3[0] + b3[0]) / 2.0, (a3[1] + b3[1]) / 2.0, (a3[2] + b3[2]) / 2.0)
    normal = _unit((b3[0] - a3[0], b3[1] - a3[1], b3[2] - a3[2]))
    frame = plane_frame(origin, normal, _arbitrary_xdir(normal), name=name, kind="mid")
    frame.pop("ydir")
    return frame


def plane_at_angle(plane: dict, axis: dict, angle_deg: float, name: str = "plane-angle") -> dict:
    source = _validated_plane(plane)
    axis_origin = _finite_vec3(axis.get("origin"), "axis origin")
    axis_direction = _unit(_finite_vec3(axis.get("direction"), "axis direction"))
    angle = math.radians(_finite_number(angle_deg, "angle"))
    if abs(_dot3(source["normal"], axis_direction)) > 1e-7:
        raise KernelAssertError("angle axis must lie in the reference plane")
    delta = tuple(axis_origin[i] - source["origin"][i] for i in range(3))
    if abs(_dot3(source["normal"], delta)) > 1e-7 * max(1.0, math.sqrt(_dot3(delta, delta))):
        raise KernelAssertError("angle axis must lie in the reference plane")

    def rotate(vector):
        v = _finite_vec3(vector, "plane vector")
        cosine, sine = math.cos(angle), math.sin(angle)
        cross = _cross(axis_direction, v)
        along = _dot3(axis_direction, v) * (1.0 - cosine)
        return tuple(
            v[i] * cosine + cross[i] * sine + axis_direction[i] * along
            for i in range(3)
        )

    offset = tuple(source["origin"][i] - axis_origin[i] for i in range(3))
    rotated_origin = rotate(offset)
    origin = tuple(axis_origin[i] + rotated_origin[i] for i in range(3))
    return plane_frame(origin, rotate(source["normal"]), rotate(source["xdir"]), name, "angle")


def evaluate_face_point(body: Solid, face_id: int, point: Sequence[float], *, project_hit: bool = False) -> dict:
    from OCP.BRep import BRep_Tool
    from OCP.BRepClass import BRepClass_FaceClassifier
    from OCP.BRepTools import BRepTools
    from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
    from OCP.GeomLProp import GeomLProp_SLProps
    from OCP.ShapeAnalysis import ShapeAnalysis_Surface
    from OCP.TopAbs import TopAbs_IN, TopAbs_ON, TopAbs_REVERSED
    from OCP.gp import gp_Pnt, gp_Pnt2d, gp_Vec

    if isinstance(face_id, bool) or not isinstance(face_id, int) or face_id < 0:
        raise KernelAssertError("face point requires a valid selected face")
    native = _as_occt(body)
    faces = _occt_faces(native.raw)
    if face_id >= len(faces):
        raise KernelAssertError("selected face is unavailable")
    face = faces[face_id]
    point3 = _finite_vec3(point, "face point")
    surface = BRep_Tool.Surface_s(face)
    tolerance = 1e-6
    uv = ShapeAnalysis_Surface(surface).ValueOfUV(gp_Pnt(*point3), tolerance)
    projected = surface.Value(uv.X(), uv.Y())
    if not project_hit and projected.Distance(gp_Pnt(*point3)) > tolerance:
        raise KernelAssertError("point is off the selected face")
    umin, umax, vmin, vmax = BRepTools.UVBounds_s(face)

    def periodic_candidates(value, periodic, period, low, high):
        if not periodic:
            return [value]
        shift = round(((low + high) / 2 - value) / period)
        return [value + (shift + step) * period for step in (0, -1, 1)]

    us = periodic_candidates(uv.X(), surface.IsUPeriodic(), surface.UPeriod() if surface.IsUPeriodic() else 1, umin, umax)
    vs = periodic_candidates(uv.Y(), surface.IsVPeriodic(), surface.VPeriod() if surface.IsVPeriodic() else 1, vmin, vmax)
    valid = [(u, v) for u in us for v in vs
             if BRepClass_FaceClassifier(face, gp_Pnt2d(u, v), tolerance).State() in (TopAbs_IN, TopAbs_ON)]
    if not valid:
        raise KernelAssertError("point projects outside the trimmed face")
    uv.SetCoord(*valid[0])
    props = GeomLProp_SLProps(surface, uv.X(), uv.Y(), 1, 1e-9)
    p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
    surface.D1(uv.X(), uv.Y(), p, du, dv)
    if not props.IsNormalDefined() or min(du.Magnitude(), dv.Magnitude()) < 1e-9:
        raise KernelAssertError("face normal or surface-U tangent is undefined at a pole, apex, or degenerate point")
    normal = props.Normal()
    projection = GeomAPI_ProjectPointOnSurf(gp_Pnt(*point3), surface)
    for index in range(1, projection.NbPoints() + 1):
        if projection.Point(index).Distance(projected) > tolerance:
            continue
        u, v = projection.Parameters(index)
        if BRepClass_FaceClassifier(face, gp_Pnt2d(u, v), tolerance).State() not in (TopAbs_IN, TopAbs_ON):
            continue
        other = GeomLProp_SLProps(surface, u, v, 1, 1e-9)
        if not other.IsNormalDefined() or other.Normal().Dot(normal) < 1 - 1e-7:
            raise KernelAssertError("ambiguous face normal at a surface seam")
    if face.Orientation() == TopAbs_REVERSED:
        normal.Reverse()
    return {"point": (p.X(), p.Y(), p.Z()),
            "normal": _unit((normal.X(), normal.Y(), normal.Z())),
            "tangent_u": _unit((du.X(), du.Y(), du.Z()))}


def tangent_plane_on_face(body: Solid, face_id: int, point: Sequence[float], name: str = "plane-tangent") -> dict:
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cylinder

    evaluated = evaluate_face_point(body, face_id, point)
    face = _occt_faces(_as_occt(body).raw)[face_id]
    if BRepAdaptor_Surface(face).GetType() == GeomAbs_Cylinder:
        legacy = tangent_plane_on_cylinder(body, face_id, point, name)
        if _dot3(legacy["normal"], evaluated["normal"]) < 0:
            return plane_frame(point, evaluated["normal"], legacy["xdir"], name, "tangent")
        return legacy
    return plane_frame(evaluated["point"], evaluated["normal"], evaluated["tangent_u"], name, "tangent")


def perpendicular_plane_on_face(body: Solid, face_id: int, point: Sequence[float], angle_deg: float = 0.0,
                                name: str = "plane-perpendicular") -> dict:
    evaluated = evaluate_face_point(body, face_id, point)
    n, u = evaluated["normal"], evaluated["tangent_u"]
    v = _cross(n, u)
    angle = math.radians(_finite_number(angle_deg, "tangent direction angle"))
    tangent = tuple(math.cos(angle) * u[i] + math.sin(angle) * v[i] for i in range(3))
    return plane_frame(evaluated["point"], _cross(n, tangent), tangent, name, "perpendicular")


def tangent_plane_on_cylinder(
    body: Solid, face_id: int, point: Sequence[float], name: str = "plane-tangent"
) -> dict:
    if isinstance(face_id, bool) or not isinstance(face_id, int) or face_id < 0:
        raise KernelAssertError("tangent plane requires a selected cylindrical face")
    try:
        native = _as_occt(body)
        faces = _occt_faces(native.raw)
    except Exception as exc:
        raise KernelAssertError("tangent plane requires an actual OCCT face") from exc
    if face_id >= len(faces):
        raise KernelAssertError("tangent plane selected face is unavailable")

    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.GeomAbs import GeomAbs_Cylinder
    from OCP.gp import gp_Pnt

    face = faces[face_id]
    surface = BRepAdaptor_Surface(face)
    if surface.GetType() != GeomAbs_Cylinder:
        raise KernelAssertError("tangent plane supports cylindrical faces only")
    cylinder = surface.Cylinder()
    axis = cylinder.Axis()
    axis_origin = (axis.Location().X(), axis.Location().Y(), axis.Location().Z())
    axis_direction = (axis.Direction().X(), axis.Direction().Y(), axis.Direction().Z())
    point3 = _finite_vec3(point, "tangent point")
    displacement = tuple(point3[i] - axis_origin[i] for i in range(3))
    axial = _dot3(displacement, axis_direction)
    radial = tuple(displacement[i] - axis_direction[i] * axial for i in range(3))
    radial_length = math.sqrt(_dot3(radial, radial))
    radius = float(cylinder.Radius())
    tolerance = max(1e-6, radius * 1e-6)
    if abs(radial_length - radius) > tolerance:
        raise KernelAssertError("tangent point is not on the selected cylinder")
    try:
        vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(*point3)).Vertex()
        distance = BRepExtrema_DistShapeShape(vertex, face)
        distance.Perform()
    except Exception as exc:
        raise KernelAssertError("could not validate tangent point on selected face") from exc
    if not distance.IsDone() or float(distance.Value()) > tolerance:
        raise KernelAssertError("tangent point lies outside the selected cylindrical face")
    return plane_frame(point3, radial, axis_direction, name, "tangent")


def midplane_between_planes(a: dict, b: dict, name: str = "plane-midplane") -> dict:
    first, second = _validated_plane(a), _validated_plane(b)
    dot = _dot3(first["normal"], second["normal"])
    if abs(abs(dot) - 1.0) > 1e-7:
        raise KernelAssertError("midplane references must be parallel")
    separation = tuple(second["origin"][i] - first["origin"][i] for i in range(3))
    distance = _dot3(separation, first["normal"])
    origin = tuple(first["origin"][i] + first["normal"][i] * distance * 0.5 for i in range(3))
    return plane_frame(origin, first["normal"], first["xdir"], name, "midplane")


def perpendicular_plane(
    plane: dict,
    direction_uv: Sequence[float],
    location_uv: Sequence[float],
    name: str = "plane-perpendicular",
) -> dict:
    source = _validated_plane(plane)
    direction_uv = _finite_vec3((direction_uv[0], direction_uv[1], 0.0), "in-plane direction")[:2]
    location_uv = _finite_vec3((location_uv[0], location_uv[1], 0.0), "in-plane placement")[:2]
    xdir = source["xdir"]
    ydir = _unit(_cross(source["normal"], xdir))
    line = tuple(xdir[i] * direction_uv[0] + ydir[i] * direction_uv[1] for i in range(3))
    line = _unit(line)
    normal = _unit(_cross(source["normal"], line))
    origin = plane_point_uv(source, location_uv[0], location_uv[1])
    return plane_frame(origin, normal, line, name, "perpendicular")


def plane_through_two_lines(line_a: dict, line_b: dict, name: str = "plane-two-edges") -> dict:
    origin_a = _finite_vec3(line_a.get("origin"), "first line origin")
    origin_b = _finite_vec3(line_b.get("origin"), "second line origin")
    direction_a = _unit(_finite_vec3(line_a.get("direction"), "first line direction"))
    direction_b = _unit(_finite_vec3(line_b.get("direction"), "second line direction"))
    crossed = _cross(direction_a, direction_b)
    magnitude = math.sqrt(_dot3(crossed, crossed))
    if magnitude < 1e-8:
        raise KernelAssertError("two-edge plane requires nonparallel lines")
    normal = tuple(value / magnitude for value in crossed)
    between = tuple(origin_b[i] - origin_a[i] for i in range(3))
    tolerance = 1e-7 * max(1.0, math.sqrt(_dot3(between, between)))
    if abs(_dot3(between, normal)) > tolerance:
        raise KernelAssertError("two-edge references are skew")
    return plane_frame(origin_a, normal, direction_a, name, "two-edges")


def plane_along_path(
    start: Sequence[float],
    *,
    direction: Sequence[float] | None = None,
    end: Sequence[float] | None = None,
    extent_mode: str = "distance",
    distance: float = 0.0,
    fraction: float = 0.0,
    target_point: Sequence[float] | None = None,
    name: str = "plane-along-path",
) -> dict:
    origin = _finite_vec3(start, "path origin")
    bounded = end is not None
    if bounded:
        endpoint = _finite_vec3(end, "path endpoint")
        vector = tuple(endpoint[i] - origin[i] for i in range(3))
        length = math.sqrt(_dot3(vector, vector))
        if length < 1e-12:
            raise KernelAssertError("path segment must have nonzero length")
        tangent = tuple(value / length for value in vector)
    else:
        if direction is None:
            raise KernelAssertError("path requires a line direction")
        tangent = _unit(_finite_vec3(direction, "path direction"))
        endpoint = None
        length = None

    if extent_mode == "distance":
        station = _finite_number(distance, "path distance")
    elif extent_mode == "fraction":
        if not bounded:
            raise KernelAssertError("proportional station requires a bounded line segment")
        ratio = _finite_number(fraction, "path proportion")
        if ratio < 0.0 or ratio > 1.0:
            raise KernelAssertError("path proportion must be between 0 and 1")
        station = ratio * length
    elif extent_mode == "to_object":
        if target_point is None:
            raise KernelAssertError("To Object requires a target point")
        target = _finite_vec3(target_point, "target point")
        station = _dot3(tuple(target[i] - origin[i] for i in range(3)), tangent)
    else:
        raise KernelAssertError("unsupported path extent mode")

    point = tuple(origin[i] + tangent[i] * station for i in range(3))
    return plane_frame(point, tangent, _arbitrary_xdir(tangent), name, "along-path")


def model_path_edges(body: Solid, edge_ids: Sequence[int]) -> list:
    _, edges = _unique_edge_polylines(_as_occt(body).raw, .2)
    if not edge_ids or any(type(i) is not int or not 0 <= i < len(edges) for i in edge_ids):
        raise KernelAssertError("path edge is unavailable")
    return [edges[i] for i in edge_ids]


def sketch_path_edges(entities: Sequence[dict]) -> list:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
    from OCP.GeomAPI import GeomAPI_Interpolate
    from OCP.TColgp import TColgp_HArray1OfPnt
    from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Pnt

    edges = []
    for entity in entities:
        kind = entity["kind"]
        if kind == "circle":
            radius = _finite_number(entity["radius"], "path circle radius")
            if radius <= 0:
                raise KernelAssertError("path circle radius must be positive")
            axis = gp_Ax2(gp_Pnt(*entity["center"]), gp_Dir(*entity["normal"]), gp_Dir(*entity["xdir"]))
            edge = BRepBuilderAPI_MakeEdge(gp_Circ(axis, radius)).Edge()
        elif kind in ("line", "spline"):
            points = [_finite_vec3(p, "path point") for p in entity["points"]]
            if kind == "line":
                if len(points) != 2 or math.dist(*points) <= 1e-7:
                    raise KernelAssertError("path line must have distinct endpoints")
                edge = BRepBuilderAPI_MakeEdge(gp_Pnt(*points[0]), gp_Pnt(*points[1])).Edge()
            else:
                closed = bool(entity.get("closed"))
                if closed and math.dist(points[0], points[-1]) <= 1e-7:
                    points.pop()
                if len(points) < 2 or any(math.dist(a, b) <= 1e-9 for a, b in zip(points, points[1:])):
                    raise KernelAssertError("path spline needs distinct samples")
                array = TColgp_HArray1OfPnt(1, len(points))
                for i, point in enumerate(points, 1):
                    array.SetValue(i, gp_Pnt(*point))
                interpolation = GeomAPI_Interpolate(array, closed, 1e-7)
                interpolation.Perform()
                if not interpolation.IsDone():
                    raise KernelAssertError("path spline interpolation failed")
                edge = BRepBuilderAPI_MakeEdge(interpolation.Curve()).Edge()
        else:
            raise KernelAssertError("unsupported sketch path entity")
        edges.append(edge)
    return edges


def plane_on_wire(edges: Sequence, *, extent_mode="fraction", distance=0.0, fraction=.5, target_point=None,
                  name="plane-along-path") -> dict:
    from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_CompCurve
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeWire
    from OCP.GCPnts import GCPnts_AbscissaPoint
    from OCP.GeomAPI import GeomAPI_ProjectPointOnCurve
    from OCP.GeomAbs import GeomAbs_Circle
    from OCP.TopAbs import TopAbs_FORWARD, TopAbs_REVERSED
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Pnt, gp_Vec

    tolerance = 1e-7
    edges = [TopoDS.Edge_s(edge) for edge in edges]
    if not edges or any(a.IsSame(b) for i, a in enumerate(edges) for b in edges[i+1:]):
        raise KernelAssertError("path requires distinct ordered edges")
    curves = [BRepAdaptor_Curve(edge) for edge in edges]
    ends = [[tuple(curve.Value(u).Coord()) for u in (curve.FirstParameter(), curve.LastParameter())] for curve in curves]
    clusters = []
    for point in [p for pair in ends for p in pair]:
        cluster = next((c for c in clusters if math.dist(c[0], point) <= tolerance), None)
        if cluster is None:
            clusters.append([point, 1])
        else:
            cluster[1] += 1
    if any(c[1] > 2 for c in clusters):
        raise KernelAssertError("path chain has a branch or repeated junction")
    orientations = None
    for first_reverse in (False, True):
        candidate = [first_reverse]
        tail = ends[0][0 if first_reverse else 1]
        for pair in ends[1:]:
            if math.dist(tail, pair[0]) <= tolerance:
                candidate.append(False)
                tail = pair[1]
            elif math.dist(tail, pair[1]) <= tolerance:
                candidate.append(True)
                tail = pair[0]
            else:
                break
        if len(candidate) == len(edges):
            orientations = candidate
            break
    if orientations is None:
        raise KernelAssertError("path chain is disconnected or out of order")
    wire = BRepBuilderAPI_MakeWire()
    for edge, reverse in zip(edges, orientations):
        wire.Add(TopoDS.Edge_s(edge.Oriented(TopAbs_REVERSED if reverse else TopAbs_FORWARD)))
    if not wire.IsDone():
        raise KernelAssertError("path wire could not be connected")
    lengths = [GCPnts_AbscissaPoint.Length_s(c, tolerance) for c in curves]
    total = sum(lengths)
    if total <= tolerance or any(length <= tolerance for length in lengths):
        raise KernelAssertError("path length must be positive")
    composite = BRepAdaptor_CompCurve(wire.Wire())
    if abs(GCPnts_AbscissaPoint.Length_s(composite, tolerance)-total) > tolerance * max(1, total):
        raise KernelAssertError("path wire length is inconsistent")
    closed = math.dist(ends[0][1 if orientations[0] else 0], ends[-1][0 if orientations[-1] else 1]) <= tolerance
    if extent_mode == "fraction":
        ratio = _finite_number(fraction, "path fraction")
        if not 0 <= ratio <= 1:
            raise KernelAssertError("path fraction must be between 0 and 1")
        station = ratio * total
    elif extent_mode == "distance":
        station = _finite_number(distance, "path distance")
    elif extent_mode == "to_object":
        target = gp_Pnt(*_finite_vec3(target_point, "path target"))
        candidates = []
        ambiguous_distances = []
        prefix = 0.0
        for curve, length, reverse in zip(curves, lengths, orientations):
            lo, hi = curve.FirstParameter(), curve.LastParameter()
            if curve.GetType() == GeomAbs_Circle:
                axis = curve.Circle().Axis()
                vector = gp_Vec(axis.Location(), target)
                along = vector.Dot(gp_Vec(axis.Direction()))
                if vector.SquareMagnitude() - along*along <= tolerance*tolerance:
                    ambiguous_distances.append(target.Distance(curve.Value(lo)))
            geometry = curve.Curve().Curve().Transformed(curve.Trsf())
            projection = GeomAPI_ProjectPointOnCurve(target, geometry, lo, hi)
            parameters = [lo, hi] + [projection.Parameter(i) for i in range(1, projection.NbPoints()+1)]
            for u in parameters:
                abscissa = GCPnts_AbscissaPoint.Length_s(curve, lo, u, tolerance)
                s = prefix + (length-abscissa if reverse else abscissa)
                if closed and abs(s-total) <= tolerance:
                    s = 0.0
                candidates.append((target.Distance(curve.Value(u)), s))
            prefix += length
        nearest = min(d for d, _ in candidates)
        if any(abs(d-nearest) <= tolerance for d in ambiguous_distances):
            raise KernelAssertError("path target has tied nearest projections")
        stations = []
        for d, s in candidates:
            if abs(d-nearest) <= tolerance and not any(abs(s-other) <= tolerance for other in stations):
                stations.append(s)
        if len(stations) != 1:
            raise KernelAssertError("path target has tied nearest projections")
        station = stations[0]
    else:
        raise KernelAssertError("unsupported path extent mode")
    if not 0 <= station <= total:
        raise KernelAssertError("path distance must be within [0, length]")
    remaining = station
    if closed and station == total:
        remaining = 0.0
    index = 0
    while index < len(curves)-1 and remaining >= lengths[index]-1e-9:
        remaining -= lengths[index]
        index += 1
    curve, length, reverse = curves[index], lengths[index], orientations[index]
    abscissa = length-remaining if reverse else remaining
    lo, hi = curve.FirstParameter(), curve.LastParameter()
    if abs(abscissa) <= 1e-9:
        u = lo
    elif abs(abscissa-length) <= 1e-9:
        u = hi
    else:
        solver = GCPnts_AbscissaPoint(curve, abscissa, lo)
        if not solver.IsDone():
            raise KernelAssertError("path station could not be evaluated")
        u = solver.Parameter()
    point, derivative = gp_Pnt(), gp_Vec()
    curve.D1(u, point, derivative)
    tangent = _unit(tuple((-1 if reverse else 1)*v for v in derivative.Coord()))
    reference = (1, 0, 0) if abs(tangent[2]) > .999 else (0, 0, 1)
    xdir = _unit(tuple(reference[i]-_dot3(reference, tangent)*tangent[i] for i in range(3)))
    result = plane_frame(point.Coord(), tangent, xdir, name, "along-path")
    result.update(path_length=total, station=station)
    return result


def axis_from_points(a: Sequence[float], b: Sequence[float], name: str = "axis-pts") -> dict:
    a3, b3 = _vec3(a), _vec3(b)
    return {
        "name": name,
        "kind": "points",
        "origin": a3,
        "direction": _unit((b3[0] - a3[0], b3[1] - a3[1], b3[2] - a3[2])),
    }


def axis_from_planes(plane_a: dict, plane_b: dict, name: str = "axis-pln") -> dict:
    n1 = _unit(plane_a["normal"])
    n2 = _unit(plane_b["normal"])
    direction = _cross(n1, n2)
    if math.sqrt(_dot3(direction, direction)) < 1e-9:
        raise KernelAssertError("axis_from_planes: planes are parallel")
    d1 = _dot3(n1, plane_a["origin"])
    d2 = _dot3(n2, plane_b["origin"])
    c1 = _cross(n2, direction)
    c2 = _cross(direction, n1)
    denom = _dot3(direction, direction)
    origin = (
        (d1 * c1[0] + d2 * c2[0]) / denom,
        (d1 * c1[1] + d2 * c2[1]) / denom,
        (d1 * c1[2] + d2 * c2[2]) / denom,
    )
    return {"name": name, "kind": "planes", "origin": origin, "direction": _unit(direction)}


def axis_from_edge(body: Solid, edge_id: int, name: str = "axis-edge") -> dict:
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_Line

    curve = BRepAdaptor_Curve(_construction_topology(body, "edge", edge_id))
    if curve.GetType() != GeomAbs_Line:
        raise KernelAssertError("axis_from_edge: expected a linear edge")
    start = tuple(curve.Value(curve.FirstParameter()).Coord())
    end = tuple(curve.Value(curve.LastParameter()).Coord())
    return dict(axis_from_points(start, end, name), kind="edge", start=start, end=end)


def _construction_topology(body: Solid, kind: str, index: int):
    from OCP import TopAbs
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    src = _as_occt(body)
    if kind == "edge":
        items = _unique_edge_polylines(src.raw, 0.1)[1]
    else:
        items = []
        exp = TopExp_Explorer(src.raw, getattr(TopAbs, "TopAbs_" + kind.upper()))
        while exp.More():
            item = getattr(TopoDS, kind.capitalize() + "_s")(exp.Current())
            if not any(item.IsSame(other) for other in items):
                items.append(item)
            exp.Next()
    if isinstance(index, bool) or not isinstance(index, int) or index < 0 or index >= len(items):
        raise KernelAssertError(f"{kind} {index!r} does not exist")
    return items[index]


def axis_perpendicular_face(body: Solid, face_id: int, name: str = "axis-normal") -> dict:
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.GeomAbs import GeomAbs_Plane
    from OCP.TopAbs import TopAbs_REVERSED

    face = _construction_topology(body, "face", face_id)
    surface = BRepAdaptor_Surface(face)
    if surface.GetType() != GeomAbs_Plane:
        raise KernelAssertError("expected a planar face")
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, props)
    direction = surface.Plane().Axis().Direction()
    if face.Orientation() == TopAbs_REVERSED:
        direction.Reverse()
    return dict(name=name, kind="normal", origin=tuple(props.CentreOfMass().Coord()), direction=tuple(direction.Coord()))


def axis_analytic(body: Solid, face_id: int, name: str = "axis-analytic") -> dict:
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP import GeomAbs

    surface = BRepAdaptor_Surface(_construction_topology(body, "face", face_id))
    for kind in ("Cylinder", "Cone", "Torus"):
        if surface.GetType() == getattr(GeomAbs, "GeomAbs_" + kind):
            axis = getattr(surface, kind)().Axis()
            return dict(name=name, kind="analytic", origin=tuple(axis.Location().Coord()), direction=tuple(axis.Direction().Coord()))
    raise KernelAssertError("expected cylinder, cone or torus")


def point_at_vertex(body: Solid, vertex_id: int, name: str = "vertex") -> dict:
    from OCP.BRep import BRep_Tool

    return work_point(BRep_Tool.Pnt_s(_construction_topology(body, "vertex", vertex_id)).Coord(), name)


def point_two_edges(body: Solid, edge_a: int, edge_b: int, name: str = "edge-intersection") -> dict:
    a, b = axis_from_edge(body, edge_a), axis_from_edge(body, edge_b)
    normal = _cross(a["direction"], b["direction"])
    if _dot3(normal, normal) < 1e-18:
        raise KernelAssertError("edges have no unique intersection")
    plane = dict(origin=b["origin"], normal=_cross(b["direction"], normal))
    point = point_axis_plane(a, plane, name)
    delta = tuple(point["origin"][i] - b["origin"][i] for i in range(3))
    residual = _cross(delta, b["direction"])
    if _dot3(residual, residual) > 1e-12:
        raise KernelAssertError("edges are skew")
    return point


def point_three_planes(a: dict, b: dict, c: dict, name: str = "three-planes") -> dict:
    point = point_axis_plane(axis_from_planes(a, b), c, name)
    for plane in (a, b, c):
        delta = tuple(point["origin"][i] - plane["origin"][i] for i in range(3))
        if abs(_dot3(delta, _unit(plane["normal"]))) > 1e-6:
            raise KernelAssertError("plane intersection residual exceeds tolerance")
    return point


def point_analytic_center(body: Solid, topology: str, index: int, name: str = "center") -> dict:
    from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
    from OCP import GeomAbs

    item = _construction_topology(body, topology, index)
    if topology == "edge":
        curve = BRepAdaptor_Curve(item)
        if curve.GetType() == GeomAbs.GeomAbs_Circle:
            return work_point(curve.Circle().Location().Coord(), name)
    elif topology == "face":
        surface = BRepAdaptor_Surface(item)
        for kind in ("Sphere", "Torus"):
            if surface.GetType() == getattr(GeomAbs, "GeomAbs_" + kind):
                return work_point(getattr(surface, kind)().Location().Coord(), name)
    raise KernelAssertError("selected topology has no supported unique center")


def point_edge_plane(body: Solid, edge_id: int, plane: dict, name: str = "edge-plane") -> dict:
    return point_axis_plane(axis_from_edge(body, edge_id), plane, name)


def point_along_path(body: Solid, edge_id: int, distance: float, name: str = "path-point") -> dict:
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GCPnts import GCPnts_AbscissaPoint

    curve = BRepAdaptor_Curve(_construction_topology(body, "edge", edge_id))
    first, last = curve.FirstParameter(), curve.LastParameter()
    length = GCPnts_AbscissaPoint.Length_s(curve, first, last)
    distance = float(distance)
    if not math.isfinite(distance) or length <= 1e-9 or not 0 <= distance <= length:
        raise KernelAssertError("distance is outside path")
    if distance == 0:
        parameter = first
    elif distance == length:
        parameter = last
    else:
        solver = GCPnts_AbscissaPoint(curve, distance, first)
        if not solver.IsDone():
            raise KernelAssertError("path distance solution failed")
        parameter = solver.Parameter()
    return dict(work_point(curve.Value(parameter).Coord(), name), parameter=distance / length)


def user_coordinate_system(origin=(0, 0, 0), x=(1, 0, 0), y=(0, 1, 0), name="ucs") -> dict:
    xdir = _unit(x)
    zdir = _unit(_cross(xdir, y))
    ydir = _unit(_cross(zdir, xdir))
    return dict(name=name, kind="ucs", origin=_vec3(origin), xdir=xdir, ydir=ydir, zdir=zdir)


def ucs_to_world(ucs: dict, point: Sequence[float]) -> tuple:
    return tuple(ucs["origin"][i] + sum(ucs[key][i] * point[j] for j, key in enumerate(("xdir", "ydir", "zdir"))) for i in range(3))


def point_midpoint(a: Sequence[float], b: Sequence[float], name: str = "midpoint") -> dict:
    a3, b3 = _vec3(a), _vec3(b)
    return {
        "name": name,
        "kind": "mid",
        "origin": ((a3[0] + b3[0]) / 2.0, (a3[1] + b3[1]) / 2.0, (a3[2] + b3[2]) / 2.0),
    }


def point_axis_plane(axis: dict, plane: dict, name: str = "intersect") -> dict:
    n = _unit(plane["normal"])
    direction = _unit(axis["direction"])
    denom = _dot3(n, direction)
    if abs(denom) < 1e-9:
        raise KernelAssertError("point_axis_plane: axis is parallel to plane")
    o_a = _vec3(axis["origin"])
    o_p = _vec3(plane["origin"])
    t = _dot3(n, (o_p[0] - o_a[0], o_p[1] - o_a[1], o_p[2] - o_a[2])) / denom
    return {
        "name": name,
        "kind": "intersect",
        "origin": (
            o_a[0] + direction[0] * t,
            o_a[1] + direction[1] * t,
            o_a[2] + direction[2] * t,
        ),
    }


def offset_work_plane(plane: dict, distance: float) -> dict:
    plane = _validated_plane(plane)
    distance = _finite_number(distance, "plane offset")
    n = plane["normal"]
    o = plane["origin"]
    return {
        "name": f"{plane.get('name', 'plane')}-off{distance:g}",
        "kind": "offset",
        "origin": (o[0] + n[0] * distance, o[1] + n[1] * distance, o[2] + n[2] * distance),
        "normal": n,
        "xdir": plane["xdir"],
    }


def plane_point_uv(plane: dict, u: float, v: float) -> tuple[float, float, float]:
    o = plane["origin"]
    n = _unit(plane["normal"])
    x = _unit(plane.get("xdir") or _arbitrary_xdir(n))
    y = _unit(_cross(n, x))
    return (o[0] + x[0] * u + y[0] * v, o[1] + x[1] * u + y[1] * v, o[2] + x[2] * u + y[2] * v)


def _unique_edge_polylines(shape, deflection: float):
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GCPnts import GCPnts_QuasiUniformDeflection
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedMapOfShape

    edges = []
    raw_edges = []
    extra_edges = []
    legacy_slots = set()
    seen = TopTools_IndexedMapOfShape()
    exp = TopExp_Explorer(shape, TopAbs_EDGE)
    while exp.More():
        edge = TopoDS.Edge_s(exp.Current())
        if seen.Contains(edge):
            exp.Next()
            continue
        seen.Add(edge)
        try:
            curve = BRepAdaptor_Curve(edge)
            if curve.LastParameter() - curve.FirstParameter() <= 0:
                exp.Next()
                continue
            disc = GCPnts_QuasiUniformDeflection(curve, float(deflection))
        except Exception:
            exp.Next()
            continue
        pts: list[float] = []
        for i in range(1, disc.NbPoints() + 1):
            pnt = disc.Value(i)
            pts.extend((float(pnt.X()), float(pnt.Y()), float(pnt.Z())))
        if len(pts) >= 6:
            key = tuple(sorted((tuple(round(v, 6) for v in pts[:3]), tuple(round(v, 6) for v in pts[-3:]))))
            if key in legacy_slots:
                extra_edges.append((pts, edge))
            else:
                legacy_slots.add(key)
                edges.append(pts)
                raw_edges.append(edge)
        exp.Next()
    # Keep legacy display IDs; append formerly collapsed topological edges.
    for pts, edge in extra_edges:
        edges.append(pts)
        raw_edges.append(edge)
    return edges, raw_edges


def model_vertices(body: Solid) -> list[dict]:
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_VERTEX
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopTools import TopTools_IndexedMapOfShape
    from OCP.TopoDS import TopoDS

    seen = TopTools_IndexedMapOfShape()
    exp = TopExp_Explorer(_as_occt(body).raw, TopAbs_VERTEX)
    vertices = []
    while exp.More():
        vertex = TopoDS.Vertex_s(exp.Current())
        if not seen.Contains(vertex):
            seen.Add(vertex)
            p = BRep_Tool.Pnt_s(vertex)
            vertices.append({"id": len(vertices), "position": [p.X(), p.Y(), p.Z()]})
        exp.Next()
    return vertices


def straight_edge_endpoints(body: Solid, edge_id: int) -> tuple:
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_Line

    _, edges = _unique_edge_polylines(_as_occt(body).raw, .2)
    if type(edge_id) is not int or not 0 <= edge_id < len(edges):
        raise KernelAssertError("selected edge is unavailable")
    curve = BRepAdaptor_Curve(edges[edge_id])
    if curve.GetType() != GeomAbs_Line:
        raise KernelAssertError("construction reference requires a straight edge; curved edges are not supported here")
    a, b = curve.Value(curve.FirstParameter()), curve.Value(curve.LastParameter())
    return (a.X(), a.Y(), a.Z()), (b.X(), b.Y(), b.Z())


def fillet_by_ids(body: Solid, edge_ids: Sequence[int], *, radius: float = 1.0) -> Solid:
    """Fillet selected own-body edges. Empty ids → vertical own-edge fillet."""
    ids = [int(i) for i in edge_ids]
    if not ids:
        return fillet_own_edges(body, radius=radius)
    src = _as_occt(body)
    _polylines, raw_edges = _unique_edge_polylines(src.raw, 0.2)
    chosen = []
    for i in ids:
        if i < 0 or i >= len(raw_edges):
            raise KernelAssertError(f"fillet_by_ids: edge {i} out of range")
        chosen.append(raw_edges[i])
    _require_occt()
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet

    mk = BRepFilletAPI_MakeFillet(src.raw)
    for edge in chosen:
        mk.Add(radius, edge)
    out = Solid("occt", mk.Shape(), native_exact=src.native_exact)
    assert_solid(out, label="fillet_by_ids")
    return out


def chamfer_own_edges(body: Solid | None = None, *, distance: float = 1.0) -> Solid:
    """Equal-distance chamfer on vertical own-body edges. Never foreign edges.

    Fusion ``chamferFeatures`` equal-distance maps here. usd-brep path uses
    ``fillet_edges(..., xsect_type=0)`` on own edges (setback), which matches
    OCCT ``BRepFilletAPI_MakeChamfer`` distance on 90° box edges (vol 980).
    """
    if body is None:
        body = box((0, 0, 0), 10, 10, 10)
    distance = float(distance)
    if distance <= 0:
        raise KernelAssertError("chamfer distance must be positive")
    if body.backend == "usd-brep":
        sm = require_kernel()

        def vertical(b):
            return [
                e
                for e in b.edges()
                if abs(e.start_vertex().point()[2] - e.end_vertex().point()[2]) > 1
            ]

        edges = vertical(body.raw)
        for edge in edges:
            if edge.brep() is not body.raw and edge.brep() != body.raw:
                refuse_cross_brep_fillet()
        # xsect_type=0 = linear; at 90° equals equal-distance setback.
        out = Solid(
            "usd-brep",
            sm.fillet_edges(body.raw, edges, radius=distance, xsect_type=0),
        )
        assert_solid(out, label="chamfer_own_edges")
        return out
    _require_occt()
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer

    mk = BRepFilletAPI_MakeChamfer(body.raw)
    for edge in _occt_vertical_edges(body.raw):
        mk.Add(distance, edge)
    out = Solid("occt", mk.Shape(), native_exact=body.native_exact)
    assert_solid(out, label="chamfer_own_edges")
    return out


def chamfer_by_ids(body: Solid, edge_ids: Sequence[int], *, distance: float = 1.0) -> Solid:
    """Chamfer selected own-body edges. Empty ids → vertical own-edge chamfer."""
    ids = [int(i) for i in edge_ids]
    distance = float(distance)
    if distance <= 0:
        raise KernelAssertError("chamfer distance must be positive")
    if not ids:
        return chamfer_own_edges(body, distance=distance)
    src = _as_occt(body)
    _polylines, raw_edges = _unique_edge_polylines(src.raw, 0.2)
    chosen = []
    for i in ids:
        if i < 0 or i >= len(raw_edges):
            raise KernelAssertError(f"chamfer_by_ids: edge {i} out of range")
        chosen.append(raw_edges[i])
    _require_occt()
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer

    mk = BRepFilletAPI_MakeChamfer(src.raw)
    for edge in chosen:
        mk.Add(distance, edge)
    out = Solid("occt", mk.Shape(), native_exact=src.native_exact)
    assert_solid(out, label="chamfer_by_ids")
    return out


def _sketch_profile_edges(sk):
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    module = _sketch_profiles_module()
    plane = work_plane("xy")
    excluded = set(sk.get("construction_lines", [])) | set(sk.get("construction", [])) | set(sk.get("centerlines", []))
    excluded.update(row["path"] for row in sk.get("texts", {}).values()
                    if row.get("mode") == "path" and not sk.get("splines", {}).get(row["path"], {}).get("closed"))
    edges = [(ident, module.entity_edge(sk, collection, row, plane))
             for collection in ("lines", "circles", "arcs", "splines", "ellipses", "conics")
             for ident, row in sk.get(collection, {}).items() if ident not in excluded]
    for ident, row in sk.get("texts", {}).items():
        if ident in excluded or "outlines_uv" not in row:
            continue
        iterator = TopExp_Explorer(module.text_shape(row), TopAbs_EDGE)
        while iterator.More():
            edges.append((ident, TopoDS.Edge_s(iterator.Current())))
            iterator.Next()
    if not edges:
        raise KernelAssertError("sketch has no closed profile regions")
    if len(edges) > 2000:
        raise KernelAssertError("profile exceeds 2000 native curve segments")
    return edges


def sketch_arc_polylines(sk, plane):
    if not sk.get("arcs"):
        return {}
    from OCP.BRepAdaptor import BRepAdaptor_Curve

    result = {}
    for ident, edge in _sketch_profile_edges({"points": sk["points"], "arcs": sk["arcs"]}):
        curve = BRepAdaptor_Curve(edge)
        result[ident] = [plane_point_uv(plane, *curve.Value(curve.FirstParameter() +
            (curve.LastParameter()-curve.FirstParameter())*i/32).Coord()[:2]) for i in range(33)]
    return result


def sketch_regions(sk):
    """Return atomic native planar faces with source-boundary fingerprints."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Splitter
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepTools import BRepTools
    from OCP.Bnd import Bnd_Box
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_WIRE, TopAbs_INTERNAL
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopTools import TopTools_ListOfShape
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Pln, gp_Pnt, gp_Dir

    def shapes(shape, kind):
        iterator = TopExp_Explorer(shape, kind)
        result = []
        while iterator.More():
            result.append(iterator.Current())
            iterator.Next()
        return result

    sources = _sketch_profile_edges(sk)
    box = Bnd_Box()
    tools = TopTools_ListOfShape()
    for _, edge in sources:
        tools.Append(edge)
        BRepBndLib.Add_s(edge, box)
    xmin, ymin, _, xmax, ymax, _ = box.Get()
    margin = max(xmax-xmin, ymax-ymin, 1)
    frame = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)),
        xmin-margin, xmax+margin, ymin-margin, ymax+margin).Face()
    arguments = TopTools_ListOfShape()
    arguments.Append(frame)
    splitter = BRepAlgoAPI_Splitter()
    splitter.SetArguments(arguments)
    splitter.SetTools(tools)
    splitter.SetNonDestructive(True)
    splitter.Build()
    if not splitter.IsDone():
        raise KernelAssertError("native planar region decomposition failed")
    pieces = []
    for ident, edge in sources:
        replacements = list(splitter.Modified(edge)) or [edge]
        for replacement in replacements:
            pieces.extend((ident, part) for part in shapes(replacement, TopAbs_EDGE))
    identities = []

    def token(edge):
        for i, known in enumerate(identities):
            if edge.IsSame(known):
                return i
        identities.append(edge)
        return len(identities)-1

    records, covered = [], set()
    for raw in shapes(splitter.Shape(), TopAbs_FACE):
        face = TopoDS.Face_s(raw)
        bounds = Bnd_Box()
        BRepBndLib.Add_s(face, bounds)
        x0, y0, _, x1, y1, _ = bounds.Get()
        if x0 < xmin-margin/2 or y0 < ymin-margin/2 or x1 > xmax+margin/2 or y1 > ymax+margin/2:
            continue
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props, 1e-10)
        if props.Mass() <= 1e-9:
            continue
        boundaries, provenance, sides, valid_edges = [], set(), set(), []
        outer = BRepTools.OuterWire_s(face)
        for wire in shapes(face, TopAbs_WIRE):
            if not BRep_Tool.IsClosed_s(wire):
                continue
            edge_list = [edge for edge in shapes(wire, TopAbs_EDGE) if edge.Orientation() != TopAbs_INTERNAL]
            signature = frozenset(token(edge) for edge in edge_list)
            boundaries.append((wire.IsSame(outer), signature))
            valid_edges.extend(edge_list)
        for i, (ident, part) in enumerate(pieces):
            for edge in valid_edges:
                if part.IsSame(edge):
                    covered.add(i)
                    provenance.add(ident)
                    sides.add((ident, part.Orientation() == edge.Orientation()))
        if not provenance:
            raise KernelAssertError("profile region has no source boundary")
        center = props.CentreOfMass().Coord()[:2]
        fingerprint = tuple(sorted(_feature_edge_reference(TopoDS.Edge_s(edge)) for edge in valid_edges))
        records.append({"_face": face, "_boundaries": boundaries, "_sources": tuple(sorted(provenance)), "_sides": tuple(sorted(sides)),
                        "fingerprint": hashlib.sha256(repr(fingerprint).encode()).hexdigest(),
                        "area": props.Mass(), "centroid_uv": list(center)})
    if not records or len(covered) != len(pieces):
        raise KernelAssertError("sketch has an open contour or zero-area profile")
    source_order = list(dict.fromkeys(ident for ident, _ in sources))
    records.sort(key=lambda row: (min(source_order.index(ident) for ident in row["_sources"]),
                                  row["centroid_uv"][0], row["centroid_uv"][1], -row["area"]))
    for record in records:
        outer = next(signature for is_outer, signature in record["_boundaries"] if is_outer)
        parent = next((row for row in records if row is not record and any(not is_outer and signature == outer
                       for is_outer, signature in row["_boundaries"])), None)
        record["_parent"] = parent
    for record in records:
        depth, parent = 0, record["_parent"]
        while parent is not None:
            depth += 1
            if depth > len(records):
                raise KernelAssertError("cyclic profile nesting")
            parent = parent["_parent"]
        record["default_selected"] = depth % 2 == 0
        key = record["_sources"]
        if sum(row["_sources"] == key for row in records) > 1:
            key = (*key, record["_sides"])
            if sum(row["_sources"] == record["_sources"] and row["_sides"] == record["_sides"] for row in records) > 1:
                key = (*key, record["fingerprint"])
        record["id"] = "region-" + hashlib.sha256(repr(key).encode()).hexdigest()[:24]
        record["body_key"] = record["_sources"][0] if len(record["_sources"]) == 1 and record["_sources"][0] in sk.get("circles", {}) else record["id"]
    return records


def sketch_region_summary(sk):
    try:
        return {"regions": [{key: row[key] for key in ("id", "area", "centroid_uv", "fingerprint", "default_selected")}
                            for row in sketch_regions(sk)], "region_error": None}
    except Exception as exc:
        details = modeling_error_details(exc, "sketch_profile")
        return {"regions": [], "region_error": str(exc), "region_error_code": details["code"], "region_error_params": details["params"]}


def sweep_sketch_regions(regions, *, region_ids=None, plane=None, distance=4, direction=None,
                         revolve=False, angle_deg=360, axis_origin=None, axis_dir=None):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism, BRepPrimAPI_MakeRevol
    from OCP.gp import gp_Ax1, gp_Ax3, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

    if region_ids is None:
        chosen = [row for row in regions if row["default_selected"]]
    else:
        if (not isinstance(region_ids, list) or not region_ids or any(not isinstance(ident, str) for ident in region_ids)
                or len(set(region_ids)) != len(region_ids)):
            raise KernelAssertError("select one or more distinct nonzero-area region IDs")
        chosen = [row for row in regions if row["id"] in region_ids]
        if len(chosen) != len(region_ids):
            raise KernelAssertError("selected profile region is missing, stale, or zero-area")
    plane = plane or work_plane("xy")
    tr = gp_Trsf()
    tr.SetDisplacement(gp_Ax3(), gp_Ax3(gp_Pnt(*plane["origin"]), gp_Dir(*plane["normal"]), gp_Dir(*plane["xdir"])))
    if revolve:
        span = _finite_number(angle_deg, "profile revolve angle")
        if not 0 < abs(span) <= 360:
            raise KernelAssertError("profile revolve span must be nonzero within +/-360")
        axis = gp_Ax1(gp_Pnt(*(axis_origin if axis_origin is not None else plane["origin"])),
                      gp_Dir(*_strict_unit(axis_dir if axis_dir is not None else _cross(plane["xdir"], plane["normal"]), "revolve axis")))
    else:
        depth = _finite_number(distance, "profile distance")
        vector = _strict_unit(direction if direction is not None else plane["normal"], "profile direction")
        if abs(depth) <= 1e-9 or abs(_dot3(vector, plane["normal"])) <= 1e-9:
            raise KernelAssertError("profile extrusion must have nonzero distance out of the plane")
    results = []
    for row in chosen:
        face = BRepBuilderAPI_Transform(row["_face"], tr, True).Shape()
        raw = (BRepPrimAPI_MakeRevol(face, axis, math.radians(span)).Shape() if revolve
               else BRepPrimAPI_MakePrism(face, gp_Vec(*(depth*v for v in vector))).Shape())
        solid = Solid("occt", raw, native_exact=True)
        validate_native_solid(solid)
        results.append(solid)
    return results, [row["body_key"] for row in chosen]


def extrude_circle_profiles(profiles, *, distance=4.0, plane=None, direction=None) -> list[Solid]:
    """Extrude disjoint circular sketch regions as separate exact native bodies."""
    plane = plane or work_plane("xy")
    distance = _finite_number(distance, "profile distance")
    if abs(distance) <= 1e-9:
        raise KernelAssertError("profile distance must be nonzero")
    direction = _strict_unit(direction if direction is not None else plane["normal"], "profile direction")
    normal = _strict_unit(plane["normal"], "profile normal")
    if abs(_dot3(direction, normal)) <= 1e-9:
        raise KernelAssertError("profile extrusion must leave the sketch plane")
    if not profiles:
        raise KernelAssertError("no circular profiles")
    for i, (center, radius) in enumerate(profiles):
        if _finite_number(radius, "profile radius") <= 0:
            raise KernelAssertError("profile radius must be positive")
        for other, other_radius in profiles[:i]:
            if math.dist(center, other) <= radius + other_radius + 1e-9:
                raise KernelAssertError("multiple circular profiles must be disjoint")
    _require_occt()
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire, BRepBuilderAPI_MakeFace
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Pnt, gp_Vec

    results = []
    for center, radius in profiles:
        point = plane_point_uv(plane, *center)
        edge = BRepBuilderAPI_MakeEdge(gp_Circ(gp_Ax2(gp_Pnt(*point), gp_Dir(*normal)), radius)).Edge()
        face = BRepBuilderAPI_MakeFace(BRepBuilderAPI_MakeWire(edge).Wire()).Face()
        result = Solid("occt", BRepPrimAPI_MakePrism(face, gp_Vec(*(distance * v for v in direction))).Shape(), native_exact=True)
        assert_solid(result, label="circular sketch profile")
        results.append(result)
    return results


@functools.lru_cache(maxsize=1)
def _sketch_profiles_module():
    path = Path(__file__).resolve().parent.parent / "phase3" / "sketch_profiles.py"
    spec = importlib.util.spec_from_file_location("sketch_profiles", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sketch_profile_faces(sketch: dict, plane: dict):
    plane = dict(plane, xdir=plane.get("xdir") or _arbitrary_xdir(plane["normal"]))
    try:
        return _sketch_profiles_module().profile_faces(sketch, plane)
    except (ValueError, RuntimeError) as exc:
        raise KernelAssertError(f"exact sketch profile: {exc}") from exc


def _profile_solid(faces, operation, label):
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound

    shapes = [operation(face) for face in faces]
    if len(shapes) == 1:
        raw = shapes[0]
    else:
        builder = BRep_Builder()
        raw = TopoDS_Compound()
        builder.MakeCompound(raw)
        for shape in shapes:
            builder.Add(raw, shape)
    out = Solid("occt", raw, native_exact=True).to_usd_brep()
    assert_solid(out, label=label)
    return out


def extrude_sketch(sketch: dict, distance: float = 4.0, plane: dict | None = None,
                   direction: Sequence[float] | None = None) -> Solid:
    """Extrude exact closed sketch regions, preserving curves and inner wires."""
    _require_occt()
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Vec

    plane = plane or sketch.get("plane") or work_plane("xy")
    vector = gp_Vec(*(direction if direction is not None else plane["normal"]))
    if vector.Magnitude() == 0 or not math.isfinite(distance) or distance == 0:
        raise KernelAssertError("extrude_sketch: invalid distance or direction")
    vector.Normalize()
    vector.Scale(float(distance))
    return _profile_solid(_sketch_profile_faces(sketch, plane),
                          lambda face: BRepPrimAPI_MakePrism(face, vector).Shape(), "extrude_sketch")


def revolve_sketch(sketch: dict, plane: dict | None = None, angle_deg: float = 360.,
                   axis_origin: Sequence[float] | None = None,
                   axis_dir: Sequence[float] | None = None) -> Solid:
    """Revolve exact closed sketch regions about a world-space axis."""
    _require_occt()
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt

    plane = plane or sketch.get("plane") or work_plane("xz")
    origin = tuple(axis_origin if axis_origin is not None else plane["origin"])
    direction = tuple(axis_dir if axis_dir is not None else
                      _unit(_cross(plane.get("xdir") or _arbitrary_xdir(plane["normal"]), plane["normal"])))
    axis = gp_Ax1(gp_Pnt(*origin), gp_Dir(*direction))
    return _profile_solid(_sketch_profile_faces(sketch, plane),
                          lambda face: BRepPrimAPI_MakeRevol(face, axis, math.radians(angle_deg)).Shape(),
                          "revolve_sketch")
def extrude_contour(
    points_uv: Sequence[Sequence[float]] | dict | None = None,
    distance: float = 4.0,
    plane: dict | None = None,
    direction: Sequence[float] | None = None,
) -> Solid:
    """Extrude a polygon or exact sketch regions on a work plane. No 2D solver."""
    if isinstance(points_uv, dict):
        return extrude_sketch(points_uv, distance, plane, direction)
    plane = plane or work_plane("xy")
    if points_uv is None:
        points_uv = ((0, 0), (8, 0), (8, 3), (3, 3), (3, 8), (0, 8))
    if len(points_uv) < 3:
        raise KernelAssertError("extrude_contour: need a closed contour")
    pts3 = [plane_point_uv(plane, float(p[0]), float(p[1])) for p in points_uv]
    direction = tuple(direction) if direction is not None else tuple(_unit(plane["normal"]))
    _require_occt()
    out = Solid("occt", _brep_features().prism(pts3, distance, direction), native_exact=True)
    _brep_features().validate_shape(out.raw)
    assert_solid(out, label="extrude_contour")
    return out


def revolve_contour(
    points_uv: Sequence[Sequence[float]] | dict | None = None,
    plane: dict | None = None,
    angle_deg: float = 360.0,
    axis_origin: Sequence[float] | None = None,
    axis_dir: Sequence[float] | None = None,
) -> Solid:
    """Revolve a closed sketch contour about an axis. Curves come from Phase 3."""
    if isinstance(points_uv, dict):
        return revolve_sketch(points_uv, plane, angle_deg, axis_origin, axis_dir)
    plane = plane or work_plane("xz")
    if points_uv is None:
        points_uv = ((0.0, 0.0), (2.0, 0.0), (2.0, 10.0), (0.0, 10.0))
    if len(points_uv) < 3:
        raise KernelAssertError("revolve_contour: need a closed contour")
    pts3 = [plane_point_uv(plane, float(p[0]), float(p[1])) for p in points_uv]
    origin = tuple(axis_origin or plane["origin"])
    direction = tuple(axis_dir or _unit(_cross(plane.get("xdir") or _arbitrary_xdir(plane["normal"]), plane["normal"])))
    _require_occt()
    from math import radians

    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt

    poly = BRepBuilderAPI_MakePolygon()
    for pt in pts3:
        poly.Add(gp_Pnt(*pt))
    poly.Close()
    face = BRepBuilderAPI_MakeFace(poly.Wire()).Face()
    raw = BRepPrimAPI_MakeRevol(
        face, gp_Ax1(gp_Pnt(*origin), gp_Dir(*direction)), radians(float(angle_deg))
    ).Shape()
    out = Solid("occt", raw, native_exact=True)
    assert_solid(out, label="revolve_contour")
    return out


SWEEP_PRESETS: dict[str, dict] = {
    "L": {
        "size_xy": (2.0, 2.0),
        "path": ((0.0, 0.0, 0.0), (0.0, 0.0, 10.0), (10.0, 0.0, 10.0)),
        "profile": "rect",
    },
    "U": {
        "size_xy": (1.5, 1.5),
        "path": ((0.0, 0.0, 0.0), (0.0, 0.0, 8.0), (8.0, 0.0, 8.0), (8.0, 0.0, 0.0)),
        "profile": "rect",
    },
    "straight": {
        "size_xy": (3.0, 1.0),
        "path": ((0.0, 0.0, 0.0), (0.0, 0.0, 12.0)),
        "profile": "rect",
    },
    "zigzag": {
        "size_xy": (2.0, 2.0),
        "path": ((0.0, 0.0, 0.0), (5.0, 0.0, 0.0), (5.0, 0.0, 8.0), (10.0, 0.0, 8.0)),
        "profile": "rect",
    },
    "round_elbow": {
        "size_xy": (2.0, 2.0),
        "path": ((0.0, 0.0, 0.0), (0.0, 0.0, 10.0), (10.0, 0.0, 10.0)),
        "profile": "circle",
        "radius": 1.0,
    },
}


def sweep(
    size_xy: tuple[float, float] = (2.0, 2.0),
    path: Sequence[Sequence[float]] | None = None,
    *,
    profile: str = "rect",
    radius: float | None = None,
    preset: str | None = None,
    transition: str = "right",
) -> Solid:
    """Sweep a profile along a polyline path (OCCT MakePipeShell).

    ``profile`` is ``rect`` (uses ``size_xy``) or ``circle`` (uses ``radius``).
    Named ``preset`` values: L, U, straight, zigzag, round_elbow.
    """
    if preset is not None:
        if preset not in SWEEP_PRESETS:
            raise KernelAssertError(f"sweep: unknown preset {preset!r}")
        cfg = SWEEP_PRESETS[preset]
        size_xy = tuple(cfg.get("size_xy") or size_xy)  # type: ignore[assignment]
        path = cfg.get("path") or path
        profile = str(cfg.get("profile") or profile)
        if cfg.get("radius") is not None:
            radius = float(cfg["radius"])
    if path is None:
        path = ((0.0, 0.0, 0.0), (0.0, 0.0, 10.0), (10.0, 0.0, 10.0))
    if not isinstance(path, Sequence) or len(path) < 2:
        raise KernelAssertError("sweep: path needs two or more points")
    points = []
    for index, point in enumerate(path):
        if not isinstance(point, Sequence) or len(point) != 3:
            raise KernelAssertError("sweep: path points must be finite 3-vectors")
        coords = tuple(float(value) for value in point)
        if not all(math.isfinite(value) for value in coords):
            raise KernelAssertError("sweep: path points must be finite 3-vectors")
        if points and math.dist(points[-1], coords) <= 1e-12:
            raise KernelAssertError(f"sweep: path segment {index - 1} has zero length")
        points.append(coords)
    path = points
    profile = str(profile or "rect").lower()
    if profile not in ("rect", "circle"):
        raise KernelAssertError(f"sweep: unknown profile {profile!r}")
    if not isinstance(size_xy, Sequence) or isinstance(size_xy, (str, bytes)) or len(size_xy) != 2:
        raise KernelAssertError("sweep: profile sizes must be finite positive values")
    try:
        size_xy = tuple(float(value) for value in size_xy)
    except (TypeError, ValueError, OverflowError) as exc:
        raise KernelAssertError("sweep: profile sizes must be finite positive values") from exc
    if any(not math.isfinite(value) or value <= 0 for value in size_xy):
        raise KernelAssertError("sweep: profile sizes must be finite positive values")
    if radius is not None:
        try:
            radius = float(radius)
        except (TypeError, ValueError, OverflowError) as exc:
            raise KernelAssertError("sweep: circle radius must be finite and positive") from exc
        if not math.isfinite(radius) or radius <= 0:
            raise KernelAssertError("sweep: circle radius must be finite and positive")
    _require_occt()
    from OCP.BRepBuilderAPI import (
        BRepBuilderAPI_MakeEdge,
        BRepBuilderAPI_MakePolygon,
        BRepBuilderAPI_MakeWire,
        BRepBuilderAPI_TransitionMode,
    )
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipeShell
    from OCP.gp import gp_Ax2, gp_Circ, gp_Dir, gp_Pnt

    poly = BRepBuilderAPI_MakePolygon()
    for pt in path:
        poly.Add(gp_Pnt(float(pt[0]), float(pt[1]), float(pt[2])))
    spine = poly.Wire()
    p0, p1 = path[0], path[1]
    direction = _unit((p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]))
    ax = gp_Ax2(gp_Pnt(float(p0[0]), float(p0[1]), float(p0[2])), gp_Dir(*direction))
    if profile == "circle":
        r = float(radius if radius is not None else min(size_xy) / 2.0)
        if r <= 0:
            raise KernelAssertError("sweep: circle radius must be positive")
        edge = BRepBuilderAPI_MakeEdge(gp_Circ(ax, r)).Edge()
        prof_wire = BRepBuilderAPI_MakeWire(edge).Wire()
    else:
        xdir, ydir, loc = ax.XDirection(), ax.YDirection(), ax.Location()
        hx, hy = float(size_xy[0]) / 2.0, float(size_xy[1]) / 2.0
        prof = BRepBuilderAPI_MakePolygon()
        for sx, sy in ((-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)):
            prof.Add(
                gp_Pnt(
                    loc.X() + xdir.X() * sx + ydir.X() * sy,
                    loc.Y() + xdir.Y() * sx + ydir.Y() * sy,
                    loc.Z() + xdir.Z() * sx + ydir.Z() * sy,
                )
            )
        prof.Close()
        prof_wire = prof.Wire()
    mode = {
        "right": BRepBuilderAPI_TransitionMode.BRepBuilderAPI_RightCorner,
        "round": BRepBuilderAPI_TransitionMode.BRepBuilderAPI_RoundCorner,
        "transformed": BRepBuilderAPI_TransitionMode.BRepBuilderAPI_Transformed,
    }.get(str(transition).lower())
    if mode is None:
        raise KernelAssertError(f"sweep: unknown transition {transition!r}")
    mk = BRepOffsetAPI_MakePipeShell(spine)
    mk.SetTransitionMode(mode)
    mk.Add(prof_wire)
    mk.Build()
    if not mk.IsDone():
        raise KernelAssertError("sweep: pipe shell failed")
    mk.MakeSolid()
    out = Solid("occt", mk.Shape(), native_exact=True)
    assert_solid(out, label="sweep")
    return out


def _closed_wire_from_points(pts3: Sequence[Sequence[float]]):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon
    from OCP.gp import gp_Pnt

    if len(pts3) < 3:
        raise KernelAssertError("closed wire needs ≥3 points")
    poly = BRepBuilderAPI_MakePolygon()
    for pt in pts3:
        poly.Add(gp_Pnt(float(pt[0]), float(pt[1]), float(pt[2])))
    poly.Close()
    if not poly.IsDone():
        raise KernelAssertError("closed wire failed")
    return poly.Wire()


def loft(
    sections: Sequence[Sequence[Sequence[float]]] | None = None,
    *,
    solid: bool = True,
    ruled: bool = False,
) -> Solid:
    """Loft closed section polylines into a solid (OCCT ThruSections).

    Each section is a ring of 3D points. Defaults: square at z=0 lofted to a
    smaller square at z=10.
    """
    if sections is None:
        sections = (
            ((0.0, 0.0, 0.0), (8.0, 0.0, 0.0), (8.0, 8.0, 0.0), (0.0, 8.0, 0.0)),
            ((2.0, 2.0, 10.0), (6.0, 2.0, 10.0), (6.0, 6.0, 10.0), (2.0, 6.0, 10.0)),
        )
    if len(sections) < 2:
        raise KernelAssertError("loft: need at least two sections")
    _require_occt()
    from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections

    thru = BRepOffsetAPI_ThruSections(bool(solid), bool(ruled), 1.0e-6)
    for sec in sections:
        thru.AddWire(_closed_wire_from_points(sec))
    thru.Build()
    if not thru.IsDone():
        raise KernelAssertError("loft: ThruSections failed")
    out = Solid("occt", thru.Shape(), native_exact=True)
    assert_solid(out, label="loft")
    return out


def loft_contours(
    contours_uv: Sequence[Sequence[Sequence[float]]] | None = None,
    planes: Sequence[dict] | None = None,
    *,
    solid: bool = True,
    ruled: bool = False,
) -> Solid:
    """Loft closed UV contours, each living on its own work plane."""
    if contours_uv is None:
        planes = planes or (work_plane("xy"), offset_work_plane(work_plane("xy"), 10.0))
        contours_uv = (
            ((0.0, 0.0), (8.0, 0.0), (8.0, 8.0), (0.0, 8.0)),
            ((2.0, 2.0), (6.0, 2.0), (6.0, 6.0), (2.0, 6.0)),
        )
    if planes is None or len(planes) != len(contours_uv):
        raise KernelAssertError("loft_contours: planes must match contours")
    sections = []
    for contour, plane in zip(contours_uv, planes):
        sections.append([plane_point_uv(plane, float(p[0]), float(p[1])) for p in contour])
    return loft(sections, solid=solid, ruled=ruled)


def _oriented_cylinder(
    origin: Sequence[float],
    direction: Sequence[float],
    radius: float,
    height: float,
) -> Solid:
    _require_occt()
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    ax = gp_Ax2(gp_Pnt(*_vec3(origin)), gp_Dir(*_unit(direction)))
    return Solid("occt", BRepPrimAPI_MakeCylinder(ax, float(radius), float(height)).Shape(), native_exact=True)


def _finite_positive(value, label: str) -> float:
    if isinstance(value, bool):
        raise KernelAssertError(f"{label} must be a finite positive number")
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        raise KernelAssertError(f"{label} must be a finite positive number") from None
    if not math.isfinite(value) or value <= 0.0:
        raise KernelAssertError(f"{label} must be a finite positive number")
    return value


def _assert_thread_tool(tool: Solid) -> None:
    from OCP.BRepCheck import BRepCheck_NoError, BRepCheck_Shell
    from OCP.TopAbs import TopAbs_SHELL, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    native = tool if tool.backend == "occt" else _occt_primitive_or_convert(tool)
    if native.raw.IsNull() or not native.is_manifold_solid():
        raise KernelAssertError("thread tool is not a valid positive-volume solid")
    volume = native.volume()
    if not math.isfinite(volume) or volume <= 1e-10:
        raise KernelAssertError("thread tool is not a valid positive-volume solid")
    solids = TopExp_Explorer(native.raw, TopAbs_SOLID)
    if not solids.More():
        raise KernelAssertError("thread tool has no solid")
    shells = TopExp_Explorer(native.raw, TopAbs_SHELL)
    while shells.More():
        if BRepCheck_Shell(TopoDS.Shell_s(shells.Current())).Closed() != BRepCheck_NoError:
            raise KernelAssertError("thread tool has an open shell")
        shells.Next()


def _thread_tool(
    axis_origin,
    axis_direction,
    radial_direction,
    surface_radius: float,
    pitch: float,
    length: float,
    radial_height: float,
    hand: str,
    *,
    inward: bool = False,
    body: Solid | None = None,
) -> Solid:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakePolygon, BRepBuilderAPI_MakeWire
    from OCP.BRepLib import BRepLib
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakePipeShell
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.Geom import Geom_CylindricalSurface
    from OCP.Geom2d import Geom2d_Line
    from OCP.gp import gp_Ax2, gp_Ax3, gp_Dir, gp_Dir2d, gp_Pnt, gp_Pnt2d

    axis = _unit(axis_direction)
    radial = [float(radial_direction[i]) - _dot3(radial_direction, axis) * axis[i] for i in range(3)]
    radial = _unit(radial)
    if hand not in ("right", "left"):
        raise KernelAssertError("thread hand must be right or left")
    start = [float(axis_origin[i]) - axis[i] * pitch / 2.0 for i in range(3)]
    xdir = gp_Dir(*radial)
    zdir = gp_Dir(*axis)
    surface = Geom_CylindricalSurface(gp_Ax3(gp_Pnt(*start), zdir, xdir), surface_radius)
    angular_direction = 1.0 if hand == "right" else -1.0
    curve2d = Geom2d_Line(
        gp_Pnt2d(0.0, 0.0), gp_Dir2d(angular_direction, pitch / (2.0 * math.pi))
    )
    direction2d = curve2d.Direction()
    axial_per_parameter = abs(float(direction2d.Y()))
    if axial_per_parameter <= 1e-12:
        raise KernelAssertError("thread helix has an invalid pitch")
    spine_length = length + pitch
    spine_builder = BRepBuilderAPI_MakeWire()
    for turn in range(int(math.ceil(spine_length / pitch))):
        first = turn * pitch / axial_per_parameter
        last = min((turn + 1) * pitch, spine_length) / axial_per_parameter
        spine_builder.Add(BRepBuilderAPI_MakeEdge(curve2d, surface, first, last).Edge())
    spine = spine_builder.Wire()
    if not BRepLib.BuildCurves3d_s(spine):
        raise KernelAssertError("thread helix could not be constructed")

    overlap = min(0.05, pitch * 0.1)
    base_radius = surface_radius + overlap if inward else surface_radius - overlap
    tip_radius = surface_radius - radial_height if inward else surface_radius + radial_height
    if base_radius <= 0.0 or tip_radius <= 0.0 or radial_height <= 0.0:
        raise KernelAssertError("thread profile has impossible dimensions")
    half_width = (radial_height + overlap) / math.sqrt(3.0)
    p1 = [start[i] + radial[i] * base_radius - axis[i] * half_width for i in range(3)]
    p2 = [start[i] + radial[i] * tip_radius for i in range(3)]
    p3 = [start[i] + radial[i] * base_radius + axis[i] * half_width for i in range(3)]
    section = BRepBuilderAPI_MakePolygon()
    section.Add(gp_Pnt(*p1))
    section.Add(gp_Pnt(*p2))
    section.Add(gp_Pnt(*p3))
    section.Close()
    pipe = BRepOffsetAPI_MakePipeShell(spine)
    pipe.SetMode(gp_Dir(*axis))
    pipe.SetTolerance(1e-7, 1e-7, 1e-7)
    pipe.Add(section.Wire())
    pipe.Build()
    if not pipe.IsDone():
        raise KernelAssertError("thread helical sweep failed")
    pipe.MakeSolid()
    if not pipe.IsDone() or pipe.Shape().IsNull():
        raise KernelAssertError("thread helical sweep did not produce a solid")
    tool = Solid("occt", pipe.Shape(), native_exact=True)
    _assert_thread_tool(tool)
    window_radius = max(base_radius, tip_radius) + pitch
    extensions = [0.0, 0.0]
    if body is not None:
        native_body = _occt_primitive_or_convert(body)
        clearance_tolerance = max(1e-10, math.pi * window_radius ** 2 * pitch * 1e-12)
        for index, axial in enumerate((-pitch, length)):
            probe_origin = [axis_origin[i] + axis[i] * axial for i in range(3)]
            probe = Solid(
                "occt",
                BRepPrimAPI_MakeCylinder(
                    gp_Ax2(gp_Pnt(*probe_origin), zdir, xdir), window_radius, pitch
                ).Shape(),
            )
            try:
                if native_intersection_volume(native_body, probe) <= clearance_tolerance:
                    extensions[index] = pitch
            except MeasurementUnavailable as exc:
                raise KernelAssertError("thread-end material clearance is unavailable") from exc
    if all(extensions):
        return tool
    window_origin = [axis_origin[i] - axis[i] * extensions[0] for i in range(3)]
    window = Solid(
        "occt",
        BRepPrimAPI_MakeCylinder(
            gp_Ax2(gp_Pnt(*window_origin), zdir, xdir), window_radius, length + sum(extensions)
        ).Shape(),
    )
    tool = boolean_intersection(tool, window)
    _assert_thread_tool(tool)
    return tool


def hole(
    body: Solid,
    origin: Sequence[float] = (10.0, 10.0, 0.0),
    direction: Sequence[float] = (0.0, 0.0, 1.0),
    *,
    diameter: float = 4.0,
    depth: float = 10.0,
    style: str = "simple",
    depth_mode: str = "blind",
    counterbore_diameter: float | None = None,
    counterbore_depth: float | None = None,
    countersink_diameter: float | None = None,
    countersink_angle: float = 90.0,
    thread_standard: str = THREAD_STANDARD,
    thread_designation: str | None = None,
    thread_pitch: float | None = None,
    thread_fit_class: str = "6H",
    thread_mode: str = "cosmetic",
    thread_hand: str = "right",
    thread_length: float | None = None,
    drill_tip_angle: float | None = None,
    thread_radial: Sequence[float] | None = None,
    start_clearance: float = 0.01,
    end_clearance: float = 0.0,
    _tool_only: bool = False,
    _capture_tool: dict | None = None,
) -> Solid:
    """Cut a simple, counterbore, countersink, or tapped native hole."""
    diameter = _finite_positive(diameter, "hole diameter")
    depth = _finite_positive(depth, "hole depth")
    start_clearance = _finite_number(start_clearance, "hole start clearance")
    end_clearance = _finite_number(end_clearance, "hole end clearance")
    if min(start_clearance, end_clearance) < 0:
        raise KernelAssertError("hole clearances must be nonnegative")
    if style not in ("simple", "counterbore", "countersink", "tapped"):
        raise KernelAssertError("hole style is unsupported")
    if depth_mode not in ("blind", "through_all"):
        raise KernelAssertError("hole depth mode is unsupported")
    if style == "tapped" and thread_designation is None:
        raise KernelAssertError("tapped hole requires an ISO metric designation")
    origin = _finite_vec3(origin, "hole origin")
    direction_u = _unit(_finite_vec3(direction, "hole direction"))
    through = depth
    if depth_mode == "through_all":
        lo, hi = body.bounding_box(True)
        through = math.sqrt(sum((float(hi[i]) - float(lo[i])) ** 2 for i in range(3))) + 2.0
    start = tuple(origin[i] - start_clearance * direction_u[i] for i in range(3))
    cutter = _oriented_cylinder(start, direction_u, diameter / 2.0, through + start_clearance + end_clearance)
    combine = boolean_union if _tool_only else boolean_difference
    parts = [cutter]
    def combine_part(left, right):
        parts.append(right)
        return combine(left, right)
    out = cutter if _tool_only else boolean_difference(body, cutter)

    if drill_tip_angle is not None:
        angle = _finite_positive(drill_tip_angle, "drill tip angle")
        if angle >= 180 or depth_mode != "blind":
            raise KernelAssertError("drill tip requires a blind hole and an angle below 180 degrees")
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeCone
        from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

        tip_origin = tuple(origin[i] + through * direction_u[i] for i in range(3))
        tip_depth = diameter / 2 / math.tan(math.radians(angle / 2))
        tip = BRepPrimAPI_MakeCone(
            gp_Ax2(gp_Pnt(*tip_origin), gp_Dir(*direction_u)), diameter / 2, 0, tip_depth
        ).Shape()
        out = combine_part(out, Solid("occt", tip, native_exact=True))

    if style == "counterbore":
        cb_diameter = _finite_positive(counterbore_diameter, "counterbore diameter")
        cb_depth = _finite_positive(counterbore_depth, "counterbore depth")
        if cb_diameter <= diameter or cb_depth >= through:
            raise KernelAssertError("counterbore dimensions are incompatible with the hole")
        cbore = _oriented_cylinder(start, direction_u, cb_diameter / 2.0, cb_depth + start_clearance)
        out = combine_part(out, cbore)

    if style == "countersink":
        sink_diameter = _finite_positive(countersink_diameter, "countersink diameter")
        if sink_diameter <= diameter:
            raise KernelAssertError("countersink diameter must exceed hole diameter")
        angle = _finite_positive(countersink_angle, "countersink angle")
        if angle >= 179.0:
            raise KernelAssertError("countersink angle must be below 179 degrees")
        sink_depth = (sink_diameter - diameter) / (2.0 * math.tan(math.radians(angle) / 2.0))
        if sink_depth >= through:
            raise KernelAssertError("countersink is deeper than the hole")
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeCone
        from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

        cone = BRepPrimAPI_MakeCone(
            gp_Ax2(gp_Pnt(*start), gp_Dir(*direction_u)),
            sink_diameter / 2.0 + start_clearance * math.tan(math.radians(angle) / 2.0),
            diameter / 2.0,
            sink_depth + start_clearance,
        ).Shape()
        out = combine_part(out, Solid("occt", cone, native_exact=True))

    if style == "tapped":
        spec = thread_specification(thread_designation, thread_standard)
        if thread_fit_class != spec["internal_fit"] or thread_mode not in ("cosmetic", "modeled"):
            raise KernelAssertError(f"tapped holes require {spec['internal_fit']} cosmetic or modeled threads")
        if thread_hand not in ("right", "left"):
            raise KernelAssertError("thread hand must be right or left")
        if thread_pitch is not None and abs(_finite_positive(thread_pitch, "thread pitch") - spec["pitch"]) > 1e-9:
            raise KernelAssertError("tapped hole pitch must match the selected designation")
        if abs(diameter - spec["tap_drill"]) > 0.02:
            raise KernelAssertError("tapped hole diameter must match the selected tap-drill size")
        length = through if thread_length is None else _finite_positive(thread_length, "thread length")
        if length > through + 1e-6:
            raise KernelAssertError("tapped thread length exceeds the hole depth")
        turns = length / spec["pitch"]
        if length < spec["pitch"] or turns > MAX_THREAD_TURNS or length > MAX_THREAD_LENGTH:
            raise KernelAssertError("tapped thread length exceeds supported complexity")
        if thread_mode == "modeled":
            radial = _unit(thread_radial or _arbitrary_xdir(direction_u))
            tool = _thread_tool(
                origin,
                direction_u,
                radial,
                diameter / 2.0,
                spec["pitch"],
                length,
                (spec["major_diameter"] - diameter) / 2.0,
                thread_hand,
                body=out,
            )
            out = combine_part(out, tool)

    assert_solid(out, label="hole")
    if _tool_only:
        return out
    if _capture_tool is not None:
        tool = parts[0]
        for part in parts[1:]:
            tool = boolean_union(tool, part)
        _capture_tool["feature_tool"] = tool
        _capture_tool["feature_entry"] = origin
    if abs(body.volume() - out.volume()) <= 1e-8:
        raise KernelAssertError("hole did not change the body")
    return out


def _validated_thread_request(
    body: Solid,
    query: dict,
    *,
    standard: str,
    designation: str,
    pitch: float | None,
    fit_class: str,
    mode: str,
    hand: str,
    full_length: bool,
    length: float,
    offset: float,
) -> tuple[dict, dict, float, float]:
    if mode not in ("cosmetic", "modeled"):
        raise KernelAssertError("thread mode must be cosmetic or modeled")
    if type(full_length) is not bool:
        raise KernelAssertError("thread full_length must be a boolean")
    if hand not in ("right", "left"):
        raise KernelAssertError("thread hand must be right or left")
    resolved = resolve_surface_query(body, query)
    surface = resolved["surface"]
    spec = thread_specification(designation, standard)
    if pitch is not None and abs(_finite_positive(pitch, "thread pitch") - spec["pitch"]) > 1e-9:
        raise KernelAssertError("thread pitch must match the selected designation")
    internal = resolved["internal"]
    supported_class = spec["internal_fit"] if internal else spec["external_fit"]
    if fit_class != supported_class:
        raise KernelAssertError(f"thread fit class must be {supported_class} for this surface")
    target_diameter = spec["tap_drill"] if internal else spec["major_diameter"]
    actual_diameter = 2.0 * surface["radius"]
    if abs(actual_diameter - target_diameter) > max(0.02, target_diameter * 0.004):
        expected_surface = "tap-drill bore" if internal else "nominal major-diameter external cylinder"
        raise KernelAssertError(
            f"thread requires a {target_diameter:g} mm {expected_surface} for {designation}"
        )
    if isinstance(offset, bool) or isinstance(length, bool):
        raise KernelAssertError("thread length and offset must be finite numbers")
    try:
        offset = float(offset)
        length = float(length)
    except (TypeError, ValueError, OverflowError):
        raise KernelAssertError("thread length and offset must be finite") from None
    if not math.isfinite(offset) or offset < 0.0:
        raise KernelAssertError("thread offset must be finite and nonnegative")
    available = surface["extent"] - offset
    if available <= 0.0:
        raise KernelAssertError("thread offset leaves no cylindrical face length")
    effective_length = available if full_length else length
    if not math.isfinite(effective_length) or effective_length <= 0.0 or effective_length > available + 1e-6:
        raise KernelAssertError("thread length is outside the selected cylinder")
    turns = effective_length / spec["pitch"]
    if effective_length < spec["pitch"] or turns > MAX_THREAD_TURNS or effective_length > MAX_THREAD_LENGTH:
        raise KernelAssertError("thread length exceeds supported complexity")
    radial_height = (
        (spec["major_diameter"] - actual_diameter) / 2.0
        if internal else (actual_diameter - spec["external_root"]) / 2.0
    )
    if radial_height <= 0.0:
        raise KernelAssertError("thread specification has impossible radial depth")
    return resolved, spec, effective_length, offset


def thread(
    body: Solid,
    query: dict,
    *,
    standard: str = THREAD_STANDARD,
    designation: str = "M6x1",
    pitch: float | None = None,
    fit_class: str = "6H",
    mode: str = "cosmetic",
    hand: str = "right",
    full_length: bool = True,
    length: float = 10.0,
    offset: float = 0.0,
) -> Solid:
    resolved, spec, effective_length, offset = _validated_thread_request(
        body,
        query,
        standard=standard,
        designation=designation,
        pitch=pitch,
        fit_class=fit_class,
        mode=mode,
        hand=hand,
        full_length=full_length,
        length=length,
        offset=offset,
    )
    if mode == "cosmetic":
        return body.copy()
    surface = resolved["surface"]
    actual_diameter = 2.0 * surface["radius"]
    radial_height = (
        (spec["major_diameter"] - actual_diameter) / 2.0
        if resolved["internal"] else (actual_diameter - spec["external_root"]) / 2.0
    )
    axis = surface["axis_direction"]
    start = [
        surface["axis_origin"][i]
        + axis[i] * (surface["v_min"] + offset)
        for i in range(3)
    ]
    tool = _thread_tool(
        start,
        axis,
        resolved["radial"],
        surface["radius"],
        spec["pitch"],
        effective_length,
        radial_height,
        hand,
        inward=not resolved["internal"],
        body=body,
    )
    before = body.volume()
    out = boolean_difference(body, tool)
    assert_solid(out, label="thread")
    if before - out.volume() <= max(1e-8, before * 1e-10):
        raise KernelAssertError("modeled thread did not change the body")
    return out


def thread_overlay(body: Solid, query: dict, **params) -> dict:
    resolved, spec, length, offset = _validated_thread_request(
        body,
        query,
        standard=params.get("standard", THREAD_STANDARD),
        designation=params.get("designation", "M6x1"),
        pitch=params.get("pitch"),
        fit_class=params.get("fit_class", "6H"),
        mode=params.get("mode", "cosmetic"),
        hand=params.get("hand", "right"),
        full_length=params.get("full_length", True),
        length=params.get("length", 10.0),
        offset=params.get("offset", 0.0),
    )
    surface = resolved["surface"]
    axis = surface["axis_direction"]
    radial = resolved["radial"]
    perpendicular = _unit(_cross(axis, radial))
    visual_radius = surface["radius"] + (0.025 if not resolved["internal"] else -0.025)
    turns = length / spec["pitch"]
    count = min(2401, max(25, int(math.ceil(turns * 24.0)) + 1))
    sign = 1.0 if params.get("hand", "right") == "right" else -1.0
    points = []
    for i in range(count):
        fraction = i / (count - 1)
        axial = surface["v_min"] + offset + length * fraction
        angle = sign * 2.0 * math.pi * length * fraction / spec["pitch"]
        rvec = [radial[k] * math.cos(angle) + perpendicular[k] * math.sin(angle) for k in range(3)]
        points.extend(
            surface["axis_origin"][k] + axis[k] * axial + rvec[k] * visual_radius
            for k in range(3)
        )
    return {"points": points, "designation": spec["designation"], "mode": params.get("mode", "cosmetic")}


def hole_thread_overlay(
    origin,
    direction,
    diameter: float,
    *,
    standard: str = THREAD_STANDARD,
    designation: str = "M6x1",
    pitch: float | None = None,
    fit_class: str = "6H",
    hand: str = "right",
    length: float = 10.0,
    radial_direction=None,
) -> dict:
    spec = thread_specification(designation, standard)
    if fit_class != spec["internal_fit"]:
        raise KernelAssertError(f"tapped hole threads require fit class {spec['internal_fit']}")
    if pitch is not None and abs(_finite_positive(pitch, "thread pitch") - spec["pitch"]) > 1e-9:
        raise KernelAssertError("tapped hole pitch must match the selected designation")
    if hand not in ("right", "left"):
        raise KernelAssertError("thread hand must be right or left")
    diameter = _finite_positive(diameter, "tapped hole diameter")
    if abs(diameter - spec["tap_drill"]) > 0.02:
        raise KernelAssertError("tapped hole diameter must match the selected tap-drill size")
    length = _finite_positive(length, "thread length")
    turns = length / spec["pitch"]
    if length < spec["pitch"] or turns > MAX_THREAD_TURNS or length > MAX_THREAD_LENGTH:
        raise KernelAssertError("thread length exceeds supported complexity")
    origin = _finite_vec3(origin, "thread origin")
    axis = _unit(_finite_vec3(direction, "thread direction"))
    radial = _arbitrary_xdir(axis) if radial_direction is None else _finite_vec3(radial_direction, "thread radial direction")
    radial = _unit([radial[i] - _dot3(radial, axis) * axis[i] for i in range(3)])
    perpendicular = _unit(_cross(axis, radial))
    radius = diameter / 2.0 - 0.025
    count = min(2401, max(25, int(math.ceil(turns * 24.0)) + 1))
    sign = 1.0 if hand == "right" else -1.0
    points = []
    for i in range(count):
        fraction = i / (count - 1)
        angle = sign * 2.0 * math.pi * turns * fraction
        rvec = [radial[k] * math.cos(angle) + perpendicular[k] * math.sin(angle) for k in range(3)]
        points.extend(
            origin[k] + axis[k] * length * fraction + rvec[k] * radius
            for k in range(3)
        )
    return {"points": points, "designation": spec["designation"], "mode": "cosmetic"}


def hole_to_object_parameters(body, origin, direction, target_point, target_normal, target_face_point=None):
    """Resolve an entry surface and a planar terminating face along the hole axis."""
    if body.backend != "occt":
        raise KernelAssertError("To Object holes require retained native OCCT geometry")
    origin = _strict_vector(origin, "hole origin")
    direction = _strict_unit(direction, "hole direction")
    point = _strict_vector(target_point, "hole target point")
    normal = _strict_unit(target_normal, "hole target normal")
    denominator = sum(a * b for a, b in zip(direction, normal))
    if abs(denominator) < 1e-12:
        raise KernelAssertError("hole axis is parallel to the target plane; To termination face is unreachable")
    target = sum((point[i] - origin[i]) * normal[i] for i in range(3)) / denominator
    if target <= 1e-7:
        raise KernelAssertError("To hole termination face is behind the origin or unreachable along the drilling direction")
    from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Plane
    from OCP.gp import gp_Dir, gp_Lin, gp_Pnt

    intersections = IntCurvesFace_ShapeIntersector()
    intersections.Load(body.raw, 1e-7)
    intersections.Perform(gp_Lin(gp_Pnt(*origin), gp_Dir(*direction)), -1e100, 1e100)
    if not intersections.IsDone() or intersections.NbPnt() < 2:
        raise KernelAssertError("hole axis must intersect entry and target faces; To termination face is unreachable")
    stations = [intersections.WParameter(i) for i in range(1, intersections.NbPnt() + 1)]
    entry = min(stations)
    try:
        picked_face = _feature_face(body, target_face_point, normal) if target_face_point is not None else None
    except KernelAssertError as exc:
        raise KernelAssertError("To termination face is missing, ambiguous, or unreachable") from exc
    planar_target = False
    for i, station in enumerate(stations, 1):
        if abs(station - target) >= 1e-6:
            continue
        if picked_face is not None and not intersections.Face(i).IsSame(picked_face):
            continue
        surface = BRepAdaptor_Surface(intersections.Face(i))
        if surface.GetType() == GeomAbs_Plane:
            plane = surface.Plane()
            alignment = abs(plane.Axis().Direction().Dot(gp_Dir(*normal)))
            planar_target = alignment > 1 - 1e-9 and plane.Distance(gp_Pnt(*point)) < 1e-6
            if planar_target:
                break
    if target <= entry + 1e-7 or not planar_target:
        raise KernelAssertError("hole target plane must coincide with a terminating body face; To termination face is unreachable or coincides with the entry face")
    return tuple(origin[i] + entry * direction[i] for i in range(3)), direction, target - entry


def hole_to_object(body, origin, direction, *, diameter, target_point, target_normal):
    tool, _ = hole_feature_tool(body, {"origin": origin, "direction": direction, "diameter": diameter,
                                     "extent": "to_object", "target_point": target_point, "target_normal": target_normal})
    return apply_feature_tool(body, tool, "cut")


def pattern_hole_feature(body, reference, seed, *, count, spacing, direction, compute):
    """Replay a planar To Object hole at linear stations on one native body."""
    if compute not in ("identical", "adjust"):
        raise KernelAssertError("hole feature compute must be identical or adjust; optimized is unsupported")
    if body.backend != "occt":
        raise KernelAssertError("hole feature patterns require retained native OCCT geometry")
    count = _pattern_count(count, "hole feature count")
    spacing = _finite_number(spacing, "hole feature spacing")
    vector = _strict_vector(direction, "hole feature direction", nonzero=count > 1)
    if seed.get("extent", "distance") != "to_object":
        raise KernelAssertError("hole feature pattern requires a To Object seed hole")
    origin = _strict_vector(seed.get("origin"), "seed hole origin")
    axis = seed.get("direction")
    point = seed.get("target_point", [0, 0, 0])
    normal = seed.get("target_normal", [0, 0, 1])
    _, _, seed_depth = hole_to_object_parameters(reference, origin, axis, point, normal)
    diameter = _finite_number(seed.get("diameter"), "seed hole diameter")
    unit = _strict_unit(vector, "hole feature direction") if count > 1 else vector
    lo, hi = reference.bounding_box()
    result = body
    for instance in range(1, count):
        station = _strict_vector(tuple(origin[i] + instance * spacing * unit[i] for i in range(3)),
                                 "hole feature station")
        entry, axis_u, depth = hole_to_object_parameters(reference, station, axis, point, normal)
        result = hole(result, entry, axis_u, diameter=diameter,
                      depth=depth if compute == "adjust" else seed_depth,
                      start_clearance=math.dist(lo, hi) + 1, end_clearance=0)
    return result


def _transform_solid(body: Solid, trsf) -> Solid:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform

    src = _as_occt(body)
    return Solid("occt", BRepBuilderAPI_Transform(src.raw, trsf, True).Shape(), native_exact=src.native_exact)


def _fuse_occt(left: Solid, right: Solid, label: str) -> Solid:
    _require_occt()
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse

    fuse = BRepAlgoAPI_Fuse(_as_occt(left).raw, _as_occt(right).raw)
    if not fuse.IsDone():
        raise KernelAssertError(f"{label}: native OCCT fuse failed")
    out = Solid("occt", fuse.Shape(), native_exact=left.native_exact and right.native_exact)
    assert_solid(out, label=label)
    return out


def _pattern_copies(body, transforms):
    copies = []
    for transform in transforms:
        moved = _transform_solid(body, transform)
        assert_solid(moved, label="pattern copy")
        copies.append(moved)
    return copies


def feature_layout_transforms(params, curve=None):
    layout = params.get("layout", "linear")
    if layout == "linear":
        return _rectangular_transforms(count_u=params.get("count", 3), count_v=1,
            spacing_u=params.get("spacing", 20), spacing_v=0, dir_u=params.get("direction", [1, 0, 0]))
    if layout == "rectangular":
        return _rectangular_transforms(**{key: params[key] for key in
            ("count_u", "count_v", "spacing_u", "spacing_v", "dir_u", "dir_v") if key in params})
    if layout == "circular":
        return _circular_transforms(**{key: params[key] for key in
            ("count", "angle_deg", "axis_origin", "axis_dir") if key in params})
    if layout == "path":
        return _path_transforms(curve=curve, **{key: params[key] for key in
            ("count", "path_start", "path_end", "orientation", "reverse", "path_fraction", "banking", "up_vector", "bank_deg") if key in params})
    raise KernelAssertError("feature layout must be linear, rectangular, circular, or path")


def _feature_line_stations(body, origin, axis):
    from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
    from OCP.gp import gp_Dir, gp_Lin, gp_Pnt

    intersections = IntCurvesFace_ShapeIntersector()
    intersections.Load(body.raw, 1e-7)
    intersections.Perform(gp_Lin(gp_Pnt(*origin), gp_Dir(*axis)), -1e100, 1e100)
    if not intersections.IsDone() or intersections.NbPnt() < 2:
        raise KernelAssertError("hole axis must intersect the target body")
    stations = [intersections.WParameter(i) for i in range(1, intersections.NbPnt() + 1)]
    entry, exit = min(stations), max(stations)
    if exit - entry <= 1e-7:
        raise KernelAssertError("hole axis has no positive material extent")
    return tuple(origin[i] + entry * axis[i] for i in range(3)), exit - entry


def hole_feature_tool(body, params):
    origin = _strict_vector(params.get("origin", [10, 10, 0]), "hole origin")
    axis = _strict_unit(params.get("direction", [0, 0, 1]), "hole direction")
    extent = params.get("extent", "distance")
    clearance, end = 0.01, 0.0
    if extent in ("distance", "blind"):
        entry = origin
        depth = _finite_number(params.get("depth", 10), "hole depth")
    elif extent == "through":
        entry, depth = _feature_line_stations(body, origin, axis)
        clearance = math.dist(*body.bounding_box()) + 1
        end = clearance
    elif extent == "to_object":
        entry, axis, depth = hole_to_object_parameters(body, origin, axis,
            params.get("target_point", [0, 0, 0]), params.get("target_normal", [0, 0, 1]), params.get("target_face_point"))
        clearance = math.dist(*body.bounding_box()) + 1
    else:
        raise KernelAssertError("hole extent must be distance, blind, through, or to_object; curved targets are unsupported")
    diameter = _finite_number(params.get("diameter", 4), "hole diameter")
    if diameter <= 0 or depth <= 0:
        raise KernelAssertError("hole diameter and depth must be positive")
    options = {key: params[key] for key in (
        "style", "depth_mode", "counterbore_diameter", "counterbore_depth", "countersink_diameter",
        "countersink_angle", "thread_standard", "thread_designation", "thread_pitch", "thread_fit_class",
        "thread_mode", "thread_hand", "thread_length", "thread_radial", "drill_tip_angle",
    ) if key in params}
    sloped = extent == "to_object" and abs(_dot3(axis, _strict_unit(params.get("target_normal", [0, 0, 1]), "hole target normal"))) < 1 - 1e-9
    tool = hole(body, entry, axis, diameter=diameter, depth=depth + (clearance if sloped else 0), start_clearance=clearance,
                end_clearance=end, _tool_only=True, **options)
    if sloped:
        normal = _strict_unit(params.get("target_normal", [0, 0, 1]), "hole target normal")
        keep = normal if _dot3(axis, normal) < 0 else [-v for v in normal]
        tool = planar_cut(tool, params.get("target_point", [0, 0, 0]), keep)
    return tool, entry


def apply_feature_tool(body, tool, operation):
    if operation not in ("cut", "join"):
        raise KernelAssertError("feature operation must be cut or join")
    result = boolean_difference(body, tool) if operation == "cut" else boolean_union(body, tool)
    change = result.volume() - body.volume()
    if (operation == "cut" and change >= -1e-8) or (operation == "join" and change <= 1e-8):
        raise KernelAssertError("feature tool has no material effect at this instance")
    if operation == "join":
        from OCP.TopAbs import TopAbs_SOLID
        from OCP.TopExp import TopExp_Explorer

        counts = []
        for item in (body, result):
            explorer = TopExp_Explorer(item.raw, TopAbs_SOLID)
            count = 0
            while explorer.More():
                count += 1
                explorer.Next()
            counts.append(count)
        if counts[1] > counts[0]:
            raise KernelAssertError("join feature is disconnected from its target body")
    return result


def _feature_edge_reference(edge):
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GCPnts import GCPnts_AbscissaPoint
    from OCP.GeomAbs import GeomAbs_Circle

    curve = BRepAdaptor_Curve(edge)
    first, last = curve.FirstParameter(), curve.LastParameter()
    if curve.GetType() == GeomAbs_Circle and abs(last - first - 2 * math.pi) < 1e-7:
        circle = curve.Circle()
        center = tuple(round(v, 7) or 0.0 for v in circle.Location().Coord())
        axis = tuple(round(v, 7) or 0.0 for v in circle.Axis().Direction().Coord())
        signature = ("circle", center, round(circle.Radius(), 7), min(axis, tuple(-v if v else 0.0 for v in axis)))
        return hashlib.sha256(repr(signature).encode()).hexdigest()
    samples = tuple(tuple(round(v, 7) or 0.0 for v in curve.Value(first + (last-first)*i/8).Coord()) for i in range(9))
    signature = (str(curve.GetType()), round(GCPnts_AbscissaPoint.Length_s(curve, first, last), 7), min(samples, samples[::-1]))
    return hashlib.sha256(repr(signature).encode()).hexdigest()


def capture_feature_seed(before, after, op, params, resolved):
    validate_native_solid(before)
    validate_native_solid(after)
    seed = {"op": op, "params": copy.deepcopy(params)}
    if op == "hole":
        seed["reference"] = before
        if resolved.get("hole_seeds"):
            children = [capture_feature_seed(before, after, "hole", child["params"], child)
                        for child in resolved["hole_seeds"]]
            if len(children) == 1:
                return children[0]
            seed["hole_instances"] = children
            seed["tool"] = native_compound({str(i): child["tool"] for i, child in enumerate(children)},
                                           [str(i) for i in range(len(children))])
            seed["entry"] = children[0]["entry"]
            return seed
        if "feature_tool" in resolved:
            seed["tool"], seed["entry"] = resolved["feature_tool"], resolved["feature_entry"]
        else:
            seed["tool"], seed["entry"] = hole_feature_tool(before, params)
    elif op in ("extrude", "sketch_extrude") and params.get("operation") in ("cut", "join"):
        seed["tool"] = resolved["feature_tool"]
    elif op == "press_pull":
        from OCP.BRepGProp import BRepGProp
        from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
        from OCP.GProp import GProp_GProps
        from OCP.gp import gp_Vec

        face, normal = _best_occt_face(before, params.get("point"), params.get("normal"))
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props)
        seed["point"] = props.CentreOfMass().Coord()
        seed["normal"] = normal
        distance = _finite_number(params.get("distance", 2), "press-pull distance")
        seed["operation"] = "join" if distance > 0 else "cut"
        seed["tool"] = Solid("occt", BRepPrimAPI_MakePrism(face, gp_Vec(*(v * distance for v in normal))).Shape(), native_exact=before.native_exact)
    elif op in ("fillet", "chamfer"):
        _, edges = _unique_edge_polylines(before.raw, 0.2)
        ids = resolved.get("edge_ids") or []
        seed["edges"] = [edges[i] for i in ids] if ids else _occt_vertical_edges(before.raw)
        if not seed["edges"]:
            raise KernelAssertError("seed feature has no addressable edges")
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut

        seed["deltas"] = []
        for left, right, operation in ((before, after, "cut"), (after, before, "join")):
            difference = BRepAlgoAPI_Cut(left.raw, right.raw)
            if not difference.IsDone():
                raise KernelAssertError("seed feature tool extraction failed")
            props = _mass_properties(difference.Shape())
            if props.Mass() > 1e-8:
                seed["deltas"].append((operation, Solid("occt", difference.Shape(), native_exact=before.native_exact and after.native_exact)))
        if not seed["deltas"]:
            raise KernelAssertError("seed feature has no material change")
    else:
        raise KernelAssertError("seed must be a hole, cut/join extrusion, press-pull, fillet, or chamfer")
    return seed


def _feature_point(point, transform, direction=False):
    from OCP.gp import gp_Pnt, gp_Vec

    vector = gp_Vec(*point) if direction else gp_Pnt(*point)
    return vector.Transformed(transform).Coord()


def _feature_face(body, point, normal):
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepClass import BRepClass_FaceClassifier
    from OCP.GeomAbs import GeomAbs_Plane
    from OCP.TopAbs import TopAbs_IN, TopAbs_ON
    from OCP.gp import gp_Dir, gp_Pnt

    matches = []
    for face in _occt_faces(body.raw):
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() != GeomAbs_Plane:
            continue
        plane = surface.Plane()
        if plane.Distance(gp_Pnt(*point)) > 1e-6 or abs(plane.Axis().Direction().Dot(gp_Dir(*normal))) < 1 - 1e-8:
            continue
        if BRepClass_FaceClassifier(face, gp_Pnt(*point), 1e-6).State() in (TopAbs_IN, TopAbs_ON):
            matches.append(face)
    if len(matches) != 1:
        raise KernelAssertError("press-pull face reference is missing or ambiguous")
    return matches[0]


def pattern_feature(body, seed, params, curve=None):
    compute = params.get("compute", "adjust")
    if compute not in ("adjust", "identical", "optimized"):
        raise KernelAssertError("feature compute must be adjust, identical, or optimized")
    validate_native_solid(body)
    transforms = feature_layout_transforms(params, curve)
    op, original = seed["op"], seed["params"]
    if compute == "optimized":
        from OCP.BRepExtrema import BRepExtrema_DistShapeShape

        fixed = ("distance", "blind", "fixed_distance", "symmetric", "symmetric_distance", "profile", "offset")
        if any(original.get(key, "distance") not in fixed
               for key in ("extent", "depth_mode", "termination", "end_condition", "start_mode")):
            error = KernelAssertError("Optimized compute is unsupported for instance-dependent terminations: requires a fixed-distance termination; instance terminations may differ — use Adjust")
            error.code = "feature_pattern_rejected"
            error.params = {"operation": "pattern_feature", "reason_code": "optimized_termination"}
            raise error
        if not transforms:
            return body.copy()
        tools = seed.get("deltas") if op in ("fillet", "chamfer") else [
            ("cut" if op == "hole" else seed.get("operation", original.get("operation")), seed["tool"])]
        result = body.copy()
        for operation in ("cut", "join"):
            copies = {}
            for action, tool in tools:
                if action != operation:
                    continue
                for transform in transforms:
                    instance_tool = _transform_solid(tool, transform)
                    distance = BRepExtrema_DistShapeShape(body.raw, instance_tool.raw)
                    if not distance.IsDone() or distance.Value() > 1e-7:
                        raise KernelAssertError("feature tool has no material effect at this instance")
                    copies[str(len(copies))] = instance_tool
            if copies:
                result = apply_feature_tool(result, native_compound(copies, list(copies)), operation)
        return result
    result = body.copy()
    for instance, transform in enumerate(transforms, 1):
        try:
            if op == "hole":
                for hole_seed in seed.get("hole_instances", [seed]):
                    p = copy.deepcopy(hole_seed["params"])
                    p["origin"] = _feature_point(p["origin"], transform)
                    p["direction"] = _feature_point(p["direction"], transform, True)
                    if p.get("thread_radial") is not None:
                        p["thread_radial"] = _feature_point(p["thread_radial"], transform, True)
                    if compute == "adjust":
                        if p.get("extent") == "to_object" and p.get("target_face_point") is not None:
                            hole_to_object_parameters(hole_seed["reference"], p["origin"], p["direction"],
                                                      p.get("target_point", [0, 0, 0]), p.get("target_normal", [0, 0, 1]), p.pop("target_face_point"))
                        tool, _ = hole_feature_tool(result, p)
                    else:
                        tool = _transform_solid(hole_seed["tool"], transform)
                        if p.get("extent", "distance") in ("to_object", "through"):
                            entry, _ = _feature_line_stations(result, p["origin"], p["direction"])
                            anchor = _feature_point(hole_seed["entry"], transform)
                            tool = translate(tool, [entry[i] - anchor[i] for i in range(3)])
                    result = apply_feature_tool(result, tool, "cut")
            elif op in ("fillet", "chamfer"):
                from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
                from OCP.TopoDS import TopoDS

                expected = [_feature_edge_reference(TopoDS.Edge_s(BRepBuilderAPI_Transform(edge, transform, True).Shape())) for edge in seed["edges"]]
                _, edges = _unique_edge_polylines(result.raw, 0.2)
                references = [_feature_edge_reference(edge) for edge in edges]
                ids = []
                for reference in expected:
                    matches = [i for i, value in enumerate(references) if value == reference]
                    if len(matches) != 1:
                        raise KernelAssertError("edge fingerprint is missing, ambiguous, or stale")
                    ids.append(matches[0])
                if compute == "adjust":
                    result = fillet_by_ids(result, ids, radius=original.get("radius", 1)) if op == "fillet" else chamfer_by_ids(result, ids, distance=original.get("distance", 1))
                else:
                    for operation, tool in seed["deltas"]:
                        result = apply_feature_tool(result, _transform_solid(tool, transform), operation)
            elif op == "press_pull" and compute == "adjust":
                from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
                from OCP.gp import gp_Vec

                point = _feature_point(seed["point"], transform)
                normal = _feature_point(seed["normal"], transform, True)
                face = _feature_face(result, point, normal)
                tool = Solid("occt", BRepPrimAPI_MakePrism(face, gp_Vec(*(v * original["distance"] for v in normal))).Shape(), native_exact=result.native_exact)
                result = apply_feature_tool(result, tool, seed["operation"])
            else:
                result = apply_feature_tool(result, _transform_solid(seed["tool"], transform), seed.get("operation", original.get("operation")))
        except Exception as exc:
            error = KernelAssertError(f"feature pattern instance {instance} ({op}): {exc}")
            details = modeling_error_details(exc, "pattern_feature")
            error.code = details["code"]
            error.params = {**details["params"], "instance": instance, "feature_type": op}
            raise error from exc
    return result


def _rectangular_transforms(
    *,
    count_u: int = 3,
    count_v: int = 2,
    spacing_u: float = 12.0,
    spacing_v: float = 12.0,
    dir_u: Sequence[float] = (1.0, 0.0, 0.0),
    dir_v: Sequence[float] = (0.0, 1.0, 0.0),
) -> list:
    """Return native transforms, excluding the seed instance."""
    count_u = _pattern_count(count_u, "pattern_rectangular count_u")
    count_v = _pattern_count(count_v, "pattern_rectangular count_v")
    if count_u * count_v > 100:
        raise KernelAssertError("pattern_rectangular: total copies must not exceed 100")
    spacing_u = _finite_number(spacing_u, "pattern_rectangular spacing_u")
    spacing_v = _finite_number(spacing_v, "pattern_rectangular spacing_v")
    raw_u = _strict_vector(dir_u, "pattern_rectangular dir_u", nonzero=count_u > 1)
    raw_v = _strict_vector(dir_v, "pattern_rectangular dir_v", nonzero=count_v > 1)
    uu = _strict_unit(raw_u, "pattern_rectangular dir_u") if count_u > 1 else raw_u
    vv = _strict_unit(raw_v, "pattern_rectangular dir_v") if count_v > 1 else raw_v
    if count_u * count_v == 1:
        return []

    _require_occt()
    from OCP.gp import gp_Trsf, gp_Vec

    copies = []
    for i in range(count_u):
        for j in range(count_v):
            if i == 0 and j == 0:
                continue
            dx = i * spacing_u
            dy = j * spacing_v
            offset = (
                uu[0] * dx + vv[0] * dy,
                uu[1] * dx + vv[1] * dy,
                uu[2] * dx + vv[2] * dy,
            )
            offset = _strict_vector(offset, "pattern_rectangular offset")
            tr = gp_Trsf()
            tr.SetTranslation(gp_Vec(*offset))
            copies.append(tr)
    return copies


def pattern_rectangular_copies(
    body: Solid,
    *,
    count_u: int = 3,
    count_v: int = 2,
    spacing_u: float = 12.0,
    spacing_v: float = 12.0,
    dir_u: Sequence[float] = (1.0, 0.0, 0.0),
    dir_v: Sequence[float] = (0.0, 1.0, 0.0),
) -> list[Solid]:
    return _pattern_copies(body, _rectangular_transforms(count_u=count_u, count_v=count_v, spacing_u=spacing_u, spacing_v=spacing_v, dir_u=dir_u, dir_v=dir_v))


def pattern_rectangular(
    body: Solid,
    *,
    count_u: int = 3,
    count_v: int = 2,
    spacing_u: float = 12.0,
    spacing_v: float = 12.0,
    dir_u: Sequence[float] = (1.0, 0.0, 0.0),
    dir_v: Sequence[float] = (0.0, 1.0, 0.0),
) -> Solid:
    """Rectangular whole-solid pattern: fuse translated copies of ``body``."""
    copies = pattern_rectangular_copies(
        body,
        count_u=count_u,
        count_v=count_v,
        spacing_u=spacing_u,
        spacing_v=spacing_v,
        dir_u=dir_u,
        dir_v=dir_v,
    )
    if not copies:
        return body.copy()
    acc = _as_occt(body).copy()
    for moved in copies:
        acc = _fuse_occt(acc, moved, "pattern_rectangular")
    assert_solid(acc, label="pattern_rectangular")
    return acc


def _circular_transforms(
    *,
    count: int = 4,
    angle_deg: float = 360.0,
    axis_origin: Sequence[float] = (0.0, 0.0, 0.0),
    axis_dir: Sequence[float] = (0.0, 0.0, 1.0),
) -> list:
    """Return native transforms, excluding the seed instance."""
    count = _pattern_count(count, "pattern_circular count")
    span = _finite_number(angle_deg, "pattern_circular angle_deg")
    if span == 0 or abs(span) > 360:
        raise KernelAssertError("pattern_circular: angle must be non-zero and within -360..360")
    origin = _strict_vector(axis_origin, "pattern_circular axis_origin")
    raw_axis = _strict_vector(axis_dir, "pattern_circular axis_dir", nonzero=count > 1)
    if count == 1:
        return []

    _require_occt()
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

    axis = gp_Ax1(gp_Pnt(*origin), gp_Dir(*_strict_unit(raw_axis, "pattern_circular axis_dir")))
    step = span / count if abs(span) == 360 else span / (count - 1)
    copies = []
    for i in range(1, count):
        tr = gp_Trsf()
        tr.SetRotation(axis, math.radians(step * i))
        copies.append(tr)
    return copies


def pattern_circular_copies(
    body: Solid,
    *,
    count: int = 4,
    angle_deg: float = 360.0,
    axis_origin: Sequence[float] = (0.0, 0.0, 0.0),
    axis_dir: Sequence[float] = (0.0, 0.0, 1.0),
) -> list[Solid]:
    return _pattern_copies(body, _circular_transforms(count=count, angle_deg=angle_deg, axis_origin=axis_origin, axis_dir=axis_dir))


def pattern_circular(
    body: Solid,
    *,
    count: int = 4,
    angle_deg: float = 360.0,
    axis_origin: Sequence[float] = (0.0, 0.0, 0.0),
    axis_dir: Sequence[float] = (0.0, 0.0, 1.0),
) -> Solid:
    """Circular whole-solid pattern about an axis. ``count`` includes the seed."""
    copies = pattern_circular_copies(
        body,
        count=count,
        angle_deg=angle_deg,
        axis_origin=axis_origin,
        axis_dir=axis_dir,
    )
    if not copies:
        return body.copy()
    acc = _as_occt(body).copy()
    for moved in copies:
        acc = _fuse_occt(acc, moved, "pattern_circular")
    assert_solid(acc, label="pattern_circular")
    return acc


def planar_face_work_plane(body: Solid, face_id: int, distance: float = 0.0) -> dict:
    if isinstance(face_id, bool) or not isinstance(face_id, int) or face_id < 0:
        raise KernelAssertError("planar face reference is invalid")
    native = _as_occt(body)
    faces = _occt_faces(native.raw)
    if face_id >= len(faces):
        raise KernelAssertError(f"planar face {face_id} is unavailable")
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Plane
    from OCP.TopAbs import TopAbs_REVERSED

    surface = BRepAdaptor_Surface(faces[face_id])
    if surface.GetType() != GeomAbs_Plane:
        raise KernelAssertError("construction-plane reference requires a planar face")
    plane = surface.Plane()
    location = plane.Location()
    normal = plane.Axis().Direction()
    xdir = plane.XAxis().Direction()
    normal_vector = (normal.X(), normal.Y(), normal.Z())
    if faces[face_id].Orientation() == TopAbs_REVERSED:
        normal_vector = tuple(-value for value in normal_vector)
    base = plane_frame(
        (location.X(), location.Y(), location.Z()),
        normal_vector,
        (xdir.X(), xdir.Y(), xdir.Z()),
        name=f"face-{face_id}",
        kind="face",
    )
    if distance == 0:
        return base
    return offset_work_plane(base, distance)


def edge_path_reference(edge) -> str:
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GCPnts import GCPnts_AbscissaPoint

    curve = BRepAdaptor_Curve(edge)
    first, last = curve.FirstParameter(), curve.LastParameter()
    length = GCPnts_AbscissaPoint.Length_s(curve, first, last)
    if not math.isfinite(length) or length <= 1e-9:
        return ""
    samples = tuple(tuple(round(v, 8) for v in curve.Value(first + (last - first) * i / 8).Coord()) for i in range(9))
    signature = (str(curve.GetType()), round(length, 8), samples)
    return hashlib.sha256(repr(signature).encode()).hexdigest()


def edge_path_wire(body: Solid, reference: str):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeWire
    from OCP.TopAbs import TopAbs_FORWARD
    from OCP.TopoDS import TopoDS

    if body.backend != "occt":
        raise KernelAssertError("linked edge paths require a retained native OCCT body")
    if not isinstance(reference, str) or not reference:
        raise KernelAssertError("path requires an existing edge reference")
    _, edges = _unique_edge_polylines(_as_occt(body).raw, 0.2)
    matches = [edge for edge in edges if edge_path_reference(edge) == reference]
    if len(matches) != 1:
        raise KernelAssertError("path edge reference is missing, ambiguous, or stale")
    return BRepBuilderAPI_MakeWire(TopoDS.Edge_s(matches[0].Oriented(TopAbs_FORWARD))).Wire()


def sketch_path_wire(sketch: dict, reference: str, polyline=None):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeWire, BRepBuilderAPI_Transform
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Ax2, gp_Ax3, gp_Circ, gp_Dir, gp_Pnt, gp_Trsf

    plane = sketch["plane"]
    def point(ref):
        uv = sketch["points"][ref]
        return gp_Pnt(*plane_point_uv(plane, uv[0], uv[1]))

    wire = BRepBuilderAPI_MakeWire()
    if polyline is not None:
        for a, b in zip(polyline, polyline[1:]):
            edge = BRepBuilderAPI_MakeEdge(gp_Pnt(*plane_point_uv(plane, *a)), gp_Pnt(*plane_point_uv(plane, *b)))
            if not edge.IsDone():
                raise KernelAssertError("sketch path contains a zero-length segment")
            wire.Add(edge.Edge())
    elif reference in sketch.get("circles", {}):
        circle = sketch["circles"][reference]
        axis = gp_Ax2(point(circle["center"]), gp_Dir(*plane["normal"]), gp_Dir(*plane["xdir"]))
        wire.Add(BRepBuilderAPI_MakeEdge(gp_Circ(axis, circle["r"])).Edge())
    elif reference in sketch.get("arcs", {}):
        arc = sketch["arcs"][reference]
        edge = _sketch_profile_edges({"points": sketch["points"], "arcs": {reference: arc}})[0][1]
        transform = gp_Trsf()
        transform.SetDisplacement(gp_Ax3(), gp_Ax3(gp_Pnt(*plane["origin"]), gp_Dir(*plane["normal"]), gp_Dir(*plane["xdir"])))
        edge = TopoDS.Edge_s(BRepBuilderAPI_Transform(edge, transform, True).Shape())
        wire.Add(edge)
    else:
        lines = reference.split(",")
        for ref in lines:
            line = sketch.get("lines", {}).get(ref.strip())
            if line is None:
                raise KernelAssertError("sketch path requires an existing arc, circle, spline, or ordered line IDs")
            edge = BRepBuilderAPI_MakeEdge(point(line[0]), point(line[1]))
            if not edge.IsDone():
                raise KernelAssertError("sketch path contains a zero-length curve")
            wire.Add(edge.Edge())
            if not wire.IsDone():
                raise KernelAssertError("sketch path lines must form a connected ordered polyline")
    if not wire.IsDone():
        raise KernelAssertError("sketch path is empty")
    return wire.Wire()


def _path_transforms(
    *, count=3, path_start=(0, 0, 0), path_end=(24, 0, 0), curve=None,
    orientation="identical", reverse=False, path_fraction=1.0,
    banking="minimal", up_vector=(0, 0, 1), bank_deg=0,
):
    """Native stations with seed-relative frames and optional terminal twist."""
    from OCP.gp import gp_Ax1, gp_Ax3, gp_Dir, gp_Pnt, gp_Quaternion, gp_Trsf, gp_Vec

    count = _pattern_count(count, "pattern_path count")
    if orientation not in ("identical", "path_direction") or type(reverse) is not bool:
        raise KernelAssertError("invalid path orientation or reverse flag")
    if banking not in ("minimal", "frenet", "fixed_up"):
        raise KernelAssertError("unknown path banking mode")
    bank = _finite_number(bank_deg, "path bank angle")
    if orientation != "path_direction" and (banking != "minimal" or bank != 0):
        raise KernelAssertError("path banking requires follow orientation")
    up = _strict_unit(up_vector, "banking up vector") if banking == "fixed_up" else None
    fraction = _finite_number(path_fraction, "path fraction")
    if not 0 < fraction <= 1:
        raise KernelAssertError("path fraction must be greater than zero and at most one")
    if curve is None:
        start = _strict_vector(path_start, "pattern_path path_start")
        end = _strict_vector(path_end, "pattern_path path_end")
        delta = [end[i]-start[i] for i in range(3)]
        if math.hypot(*delta) <= 1e-9:
            raise KernelAssertError("pattern_path: path endpoints must be distinct")

        def sample(progress):
            sign = -1 if reverse else 1
            return gp_Pnt(*(start[j]+sign*delta[j]*progress*fraction for j in range(3))), gp_Vec(*(sign*v for v in delta)), gp_Vec()
    else:
        from OCP.BRepAdaptor import BRepAdaptor_CompCurve
        from OCP.GCPnts import GCPnts_AbscissaPoint

        adaptor = BRepAdaptor_CompCurve(curve, True)
        first, last = adaptor.FirstParameter(), adaptor.LastParameter()
        length = GCPnts_AbscissaPoint.Length_s(adaptor, first, last, 1e-9)
        if not math.isfinite(length) or length <= 1e-9:
            raise KernelAssertError("path curve must have nonzero finite length")
        start_u = last if reverse else first

        def sample(progress):
            parameter = start_u
            if progress:
                station = GCPnts_AbscissaPoint(1e-9, adaptor, (-1 if reverse else 1)*length*fraction*progress, start_u)
                if not station.IsDone():
                    raise KernelAssertError("path arc-length station failed")
                parameter = station.Parameter()
            point, tangent, acceleration = gp_Pnt(), gp_Vec(), gp_Vec()
            adaptor.D1(parameter, point, tangent)
            try:
                adaptor.D2(parameter, gp_Pnt(), gp_Vec(), acceleration)
            except Exception:
                pass
            if reverse:
                tangent.Reverse()
            return point, tangent, acceleration

    start_point, start_tangent, start_acceleration = sample(0)
    start_tangent = gp_Vec(*_strict_unit(start_tangent.Coord(), "path start tangent"))
    turn_axis = start_tangent.Crossed(start_acceleration)
    if turn_axis.Magnitude() <= 1e-12:
        turn_axis = gp_Vec(*_arbitrary_xdir(start_tangent.Coord()))

    def minimal(tangent):
        rotation = gp_Trsf()
        if start_tangent.Dot(tangent) < -1+1e-12:
            rotation.SetRotation(gp_Ax1(gp_Pnt(), gp_Dir(turn_axis)), math.pi)
        else:
            rotation.SetRotation(gp_Quaternion(start_tangent, tangent))
        return rotation

    def normal(tangent, acceleration, fallback):
        candidate = gp_Vec(*up) if banking == "fixed_up" else acceleration
        candidate = candidate.Subtracted(tangent.Multiplied(candidate.Dot(tangent)))
        if candidate.Magnitude() <= 1e-10:
            if banking == "fixed_up":
                raise KernelAssertError("banking up vector is parallel to path tangent")
            return fallback
        return candidate.Normalized()

    initial_normal = normal(start_tangent, start_acceleration, gp_Vec(*_arbitrary_xdir(start_tangent.Coord()))) if banking != "minimal" else None
    copies = []
    for i in range(1, count):
        progress = i/(count-1)
        point, tangent, acceleration = sample(progress)
        tangent = gp_Vec(*_strict_unit(tangent.Coord(), "path station tangent"))
        tr = gp_Trsf()
        if orientation == "path_direction":
            tr = minimal(tangent)
            if banking != "minimal":
                fallback = initial_normal.Transformed(tr)
                n = normal(tangent, acceleration, fallback)
                tr.SetDisplacement(gp_Ax3(gp_Pnt(), gp_Dir(start_tangent.Crossed(initial_normal)), gp_Dir(start_tangent)),
                                   gp_Ax3(gp_Pnt(), gp_Dir(tangent.Crossed(n)), gp_Dir(tangent)))
            if bank:
                twist = gp_Trsf()
                twist.SetRotation(gp_Ax1(gp_Pnt(), gp_Dir(tangent)), math.radians(bank)*progress)
                tr = twist.Multiplied(tr)
        tr.SetTranslationPart(gp_Vec(start_point.Transformed(tr), point))
        copies.append(tr)
    return copies


def pattern_path_copies(
    body: Solid,
    *,
    count: int = 3,
    path_start: Sequence[float] = (0.0, 0.0, 0.0),
    path_end: Sequence[float] = (24.0, 0.0, 0.0),
    curve=None,
    orientation: str = "identical",
    reverse: bool = False,
    path_fraction: float = 1.0,
    banking="minimal", up_vector=(0, 0, 1), bank_deg=0,
) -> list[Solid]:
    if curve is not None and body.backend != "occt":
        raise KernelAssertError("linked paths require a retained native OCCT seed body")
    return _pattern_copies(body, _path_transforms(count=count, path_start=path_start, path_end=path_end, curve=curve, orientation=orientation, reverse=reverse, path_fraction=path_fraction, banking=banking, up_vector=up_vector, bank_deg=bank_deg))


def pattern_path(
    body: Solid,
    *,
    count: int = 3,
    path_start: Sequence[float] = (0.0, 0.0, 0.0),
    path_end: Sequence[float] = (24.0, 0.0, 0.0),
    **options,
) -> Solid:
    """Fuse copies along a segment or a linked native path."""
    copies = pattern_path_copies(
        body, count=count, path_start=path_start, path_end=path_end, **options
    )
    if not copies:
        return body.copy()
    acc = _as_occt(body).copy()
    for moved in copies:
        acc = _fuse_occt(acc, moved, "pattern_path")
    assert_solid(acc, label="pattern_path")
    return acc


def face_work_plane(body: Solid, face_id: int, distance: float = 0.0) -> dict:
    frames = tessellate(body)["face_frames"]
    if face_id < 0 or face_id >= len(frames):
        raise KernelAssertError(f"face_work_plane: face {face_id} out of range")
    frame = frames[face_id]
    base = {
        "name": f"face-{face_id}",
        "kind": "face",
        "origin": tuple(frame["centroid"]),
        "normal": tuple(frame["normal"]),
        "xdir": _arbitrary_xdir(frame["normal"]),
    }
    return offset_work_plane(base, distance) if distance else base


def _body_reference_center(body: Solid) -> list[float]:
    lo, hi = body.bounding_box(True)
    return [(float(lo[i]) + float(hi[i])) / 2.0 for i in range(3)]


def _surface_descriptor(face, face_id: int, reference_center) -> dict:
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_REVERSED, TopAbs_WIRE
    from OCP.TopExp import TopExp_Explorer

    adaptor = BRepAdaptor_Surface(face, True)
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, props)
    area = abs(float(props.Mass()))
    edge_lengths = []
    edge_exp = TopExp_Explorer(face, TopAbs_EDGE)
    while edge_exp.More():
        edge_props = GProp_GProps()
        BRepGProp.LinearProperties_s(edge_exp.Current(), edge_props)
        length = abs(float(edge_props.Mass()))
        if math.isfinite(length):
            edge_lengths.append(round(length, 7))
        edge_exp.Next()
    edge_lengths.sort()
    wire_count = 0
    wire_exp = TopExp_Explorer(face, TopAbs_WIRE)
    while wire_exp.More():
        wire_count += 1
        wire_exp.Next()
    orientation = -1 if face.Orientation() == TopAbs_REVERSED else 1
    descriptor = {
        "id": int(face_id),
        "area": area,
        "edge_lengths": edge_lengths,
        "wire_count": wire_count,
        "orientation": orientation,
    }
    if adaptor.GetType() == GeomAbs_Plane:
        plane = adaptor.Plane()
        origin = plane.Location()
        xdir = plane.XAxis().Direction()
        axis_dir = plane.Axis().Direction()
        normal = [orientation * float(axis_dir.X()), orientation * float(axis_dir.Y()), orientation * float(axis_dir.Z())]
        x_axis = [float(xdir.X()), float(xdir.Y()), float(xdir.Z())]
        y_axis = list(_unit(_cross(normal, x_axis)))
        origin_values = [float(origin.X()), float(origin.Y()), float(origin.Z())]
        anchor = [origin_values[i] - normal[i] * _dot3(origin_values, normal) for i in range(3)]
        relative_origin = [origin_values[i] - reference_center[i] for i in range(3)]
        local_anchor = [relative_origin[i] - normal[i] * _dot3(relative_origin, normal) for i in range(3)]
        descriptor.update(
            {
                "kind": "plane",
                "origin": origin_values,
                "normal": normal,
                "x_axis": x_axis,
                "y_axis": y_axis,
                "anchor": anchor,
                "local_anchor": local_anchor,
            }
        )
    elif adaptor.GetType() == GeomAbs_Cylinder:
        cylinder = adaptor.Cylinder()
        axis = cylinder.Axis()
        origin = axis.Location()
        direction = axis.Direction()
        xdir = cylinder.Position().XDirection()
        ydir = cylinder.Position().YDirection()
        v0 = float(adaptor.FirstVParameter())
        v1 = float(adaptor.LastVParameter())
        v_min, v_max = sorted((v0, v1))
        axis_origin = [float(origin.X()), float(origin.Y()), float(origin.Z())]
        axis_direction = [float(direction.X()), float(direction.Y()), float(direction.Z())]
        descriptor.update(
            {
                "kind": "cylinder",
                "axis_origin": axis_origin,
                "axis_direction": axis_direction,
                "radial_x": [float(xdir.X()), float(xdir.Y()), float(xdir.Z())],
                "radial_y": [float(ydir.X()), float(ydir.Y()), float(ydir.Z())],
                "radius": float(cylinder.Radius()),
                "v_min": v_min,
                "v_max": v_max,
                "extent": abs(v_max - v_min),
                "local_midpoint": [
                    axis_origin[i] + axis_direction[i] * (v_min + v_max) / 2.0 - reference_center[i]
                    for i in range(3)
                ],
            }
        )
    else:
        descriptor["kind"] = "other"
    return descriptor


TESSELLATION_DEFLECTION = 0.2


def _native_view_faces(body: Solid) -> tuple[Solid, list]:
    src = _occt_primitive_or_convert(body)
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    BRepMesh_IncrementalMesh(src.raw, TESSELLATION_DEFLECTION, False, 0.5, True)
    faces = []
    exp = TopExp_Explorer(src.raw, TopAbs_FACE)
    while exp.More():
        face = TopoDS.Face_s(exp.Current())
        if BRep_Tool.Triangulation_s(face, TopLoc_Location()) is not None:
            faces.append(face)
        exp.Next()
    return src, faces


def _face_entry(body: Solid, face_id: int):
    if type(face_id) is not int or face_id < 0:
        raise KernelAssertError("face selection id is invalid")
    src, faces = _native_view_faces(body)
    if face_id >= len(faces):
        raise KernelAssertError("face selection is stale or unavailable")
    face = faces[face_id]
    return src, face, _surface_descriptor(face, face_id, _body_reference_center(src))


def _assert_point_on_face(face, point, tolerance: float = 1e-4) -> None:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.gp import gp_Pnt

    vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(*point)).Vertex()
    distance = BRepExtrema_DistShapeShape(vertex, face)
    distance.Perform()
    if not distance.IsDone() or float(distance.Value()) > tolerance:
        raise KernelAssertError("picked point is not on the selected face")


def face_hit(body: Solid, face_id: int, point, expected_kind: str | None = None) -> dict:
    point = _finite_vec3(point, "picked point")
    _src, face, surface = _face_entry(body, face_id)
    if expected_kind is not None and surface["kind"] != expected_kind:
        raise KernelAssertError(f"selection requires a {expected_kind} face")
    point = _project_face_hit(face, surface, point)
    return {"face_id": face_id, "point": list(point), "surface": surface}


def _point_on_face_mesh(face, point) -> bool:
    from OCP.BRep import BRep_Tool
    from OCP.TopLoc import TopLoc_Location

    location = TopLoc_Location()
    mesh = BRep_Tool.Triangulation_s(face, location)
    if mesh is None:
        return False
    transform = location.Transformation()
    for index in range(1, mesh.NbTriangles() + 1):
        vertices = []
        for node_id in mesh.Triangle(index).Get():
            node = mesh.Node(node_id).Transformed(transform)
            vertices.append((node.X(), node.Y(), node.Z()))
        a, b, c = vertices
        ab = [b[i] - a[i] for i in range(3)]
        ac = [c[i] - a[i] for i in range(3)]
        ap = [point[i] - a[i] for i in range(3)]
        normal = _cross(ab, ac)
        normal_squared = _dot3(normal, normal)
        if normal_squared <= 1e-24:
            continue
        if abs(_dot3(ap, normal)) > 1e-4 * math.sqrt(normal_squared):
            continue
        d00, d01, d11 = _dot3(ab, ab), _dot3(ab, ac), _dot3(ac, ac)
        d20, d21 = _dot3(ap, ab), _dot3(ap, ac)
        denominator = d00 * d11 - d01 * d01
        if denominator <= 1e-24:
            continue
        u = (d11 * d20 - d01 * d21) / denominator
        v = (d00 * d21 - d01 * d20) / denominator
        if u >= -1e-7 and v >= -1e-7 and u + v <= 1.0 + 1e-7:
            return True
    return False


def _project_face_hit(face, surface: dict, point) -> list:
    kind = surface["kind"]
    if kind == "plane":
        delta = [point[i] - surface["origin"][i] for i in range(3)]
        distance = _dot3(delta, surface["normal"])
        projected = [point[i] - distance * surface["normal"][i] for i in range(3)]
        tolerance = 1e-4
    elif kind == "cylinder":
        delta = [point[i] - surface["axis_origin"][i] for i in range(3)]
        axial = _dot3(delta, surface["axis_direction"])
        radial = [delta[i] - axial * surface["axis_direction"][i] for i in range(3)]
        radial = _unit(radial)
        projected = [
            surface["axis_origin"][i] + axial * surface["axis_direction"][i]
            + surface["radius"] * radial[i] for i in range(3)
        ]
        tolerance = min(TESSELLATION_DEFLECTION, surface["radius"] * 0.1) + 1e-4
    else:
        _assert_point_on_face(face, point)
        return list(point)
    distance = _distance3(point, projected)
    if distance > tolerance or (distance > 1e-4 and not _point_on_face_mesh(face, point)):
        raise KernelAssertError("picked point is not on the selected face")
    _assert_point_on_face(face, projected)
    return projected


def planar_face_query(body: Solid, face_id: int, point) -> dict:
    hit = face_hit(body, face_id, point, "plane")
    surface = hit["surface"]
    delta = [hit["point"][i] - surface["origin"][i] for i in range(3)]
    return {
        "kind": "planar_face",
        "surface": surface,
        "local_point": [_dot3(delta, surface["x_axis"]), _dot3(delta, surface["y_axis"])],
    }


def _cylinder_internal(src: Solid, surface: dict) -> bool:
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.TopAbs import TopAbs_IN, TopAbs_OUT
    from OCP.gp import gp_Pnt

    axis_origin = surface["axis_origin"]
    axis_direction = surface["axis_direction"]
    middle = (surface["v_min"] + surface["v_max"]) / 2.0
    point = [axis_origin[i] + axis_direction[i] * middle for i in range(3)]
    classifier = BRepClass3d_SolidClassifier(src.raw, gp_Pnt(*point), 1e-6)
    state = classifier.State()
    if state == TopAbs_IN:
        return False
    if state == TopAbs_OUT:
        return True
    raise KernelAssertError("cylindrical face interior/exterior is ambiguous")


def cylindrical_face_query(body: Solid, face_id: int, point) -> dict:
    src, face, surface = _face_entry(body, face_id)
    if surface["kind"] != "cylinder":
        raise KernelAssertError("thread requires a cylindrical face")
    point = _project_face_hit(face, surface, _finite_vec3(point, "picked point"))
    delta = [point[i] - surface["axis_origin"][i] for i in range(3)]
    axial = _dot3(delta, surface["axis_direction"])
    radial = [delta[i] - axial * surface["axis_direction"][i] for i in range(3)]
    radial = list(_unit(radial))
    return {
        "kind": "cylindrical_face",
        "surface": surface,
        "radial": radial,
        "axial_offset": axial - surface["v_min"],
        "internal": _cylinder_internal(src, surface),
    }


def _surface_identity_matches(current: dict, reference: dict) -> bool:
    if current.get("kind") != reference.get("kind") or current.get("orientation") != reference.get("orientation"):
        return False
    if current.get("wire_count") != reference.get("wire_count"):
        return False
    if len(current.get("edge_lengths", [])) != len(reference.get("edge_lengths", [])):
        return False
    if any(abs(a - b) > 1e-5 for a, b in zip(current["edge_lengths"], reference["edge_lengths"])):
        return False
    if current["kind"] == "plane":
        if _dot3(current["normal"], reference["normal"]) < 0.999999:
            return False
        if _distance3(current["local_anchor"], reference["local_anchor"]) > 1e-5:
            return False
        return abs(current["area"] - reference["area"]) <= max(1e-5, reference["area"] * 1e-7)
    if current["kind"] == "cylinder":
        if abs(current["radius"] - reference["radius"]) > 1e-6:
            return False
        if _dot3(current["axis_direction"], reference["axis_direction"]) < 0.999999:
            return False
        return (
            abs(current["extent"] - reference["extent"]) <= 1e-5
            and _distance3(current["local_midpoint"], reference["local_midpoint"]) <= 1e-5
        )
    return False


def resolve_surface_query(body: Solid, query: dict, *, placement_offset=(0.0, 0.0)) -> dict:
    if type(query) is not dict or query.get("kind") not in ("planar_face", "cylindrical_face"):
        raise KernelAssertError("surface reference is missing or invalid")
    src, faces = _native_view_faces(body)
    expected = "plane" if query["kind"] == "planar_face" else "cylinder"
    reference = query.get("surface")
    if type(reference) is not dict or reference.get("kind") != expected:
        raise KernelAssertError("surface reference is incompatible")
    matches = []
    cylinder_matches = []
    reference_center = _body_reference_center(src)
    for face_id, face in enumerate(faces):
        current = _surface_descriptor(face, face_id, reference_center)
        if _surface_identity_matches(current, reference):
            matches.append((face, current))
        elif (
            expected == "cylinder"
            and current.get("kind") == "cylinder"
            and current["orientation"] == reference.get("orientation")
            and abs(current["radius"] - reference["radius"]) <= 1e-6
            and _dot3(current["axis_direction"], reference["axis_direction"]) >= 0.999999
            and same_cylinder_source({"surface": current, "internal": query.get("internal")}, query)
        ):
            cylinder_matches.append((face, current))
    rebound = not matches and bool(cylinder_matches)
    if rebound:
        matches = cylinder_matches
    if len(matches) != 1:
        detail = "unavailable" if not matches else "ambiguous"
        raise KernelAssertError(f"surface reference is {detail}")
    face, surface = matches[0]
    if query["kind"] == "planar_face":
        local = query.get("local_point")
        if not isinstance(local, (list, tuple)) or len(local) != 2:
            raise KernelAssertError("planar face reference has no local hit point")
        offsets = placement_offset
        if not isinstance(offsets, (list, tuple)) or len(offsets) != 2:
            raise KernelAssertError("hole placement offset must contain two values")
        try:
            uv = [float(local[i]) + float(offsets[i]) for i in range(2)]
        except (TypeError, ValueError, OverflowError):
            raise KernelAssertError("hole placement offset must be finite") from None
        if not all(math.isfinite(value) for value in uv):
            raise KernelAssertError("hole placement offset must be finite")
        point = [surface["origin"][i] + uv[0] * surface["x_axis"][i] + uv[1] * surface["y_axis"][i] for i in range(3)]
        _assert_point_on_face(face, point)
        return {"face_id": surface["id"], "point": point, "normal": surface["normal"], "surface": surface}
    radial = _finite_vec3(query.get("radial"), "cylinder radial reference")
    axis = surface["axis_direction"]
    axial = float(query.get("axial_offset"))
    extent = reference["extent"] if rebound else surface["extent"]
    if not math.isfinite(extent) or extent <= 0 or not math.isfinite(axial) or axial < -1e-5 or axial > extent + 1e-5:
        raise KernelAssertError("cylindrical face local hit is outside its current bounds")
    radial = [radial[i] - _dot3(radial, axis) * axis[i] for i in range(3)]
    radial = list(_unit(radial))
    axial = max(0.0, min(extent, axial))
    if rebound:
        axial *= surface["extent"] / extent
    point = [surface["axis_origin"][i] + axis[i] * (surface["v_min"] + axial) + radial[i] * surface["radius"] for i in range(3)]
    _assert_point_on_face(face, point)
    internal = _cylinder_internal(src, surface)
    if type(query.get("internal")) is not bool or query["internal"] != internal:
        raise KernelAssertError("cylindrical face interior/exterior reference is stale")
    return {"face_id": surface["id"], "point": point, "surface": surface, "radial": radial, "internal": internal}


def same_cylinder_source(left: dict, right: dict) -> bool:
    left_surface = left.get("surface") if type(left) is dict else None
    right_surface = right.get("surface") if type(right) is dict else None
    if (
        type(left_surface) is not dict
        or type(right_surface) is not dict
        or left_surface.get("kind") != "cylinder"
        or right_surface.get("kind") != "cylinder"
        or left.get("internal") != right.get("internal")
    ):
        return False
    if abs(left_surface["radius"] - right_surface["radius"]) > 1e-5:
        return False
    axis = left_surface["axis_direction"]
    alignment = _dot3(axis, right_surface["axis_direction"])
    if abs(alignment) < 0.999999:
        return False
    delta = [right_surface["axis_origin"][i] - left_surface["axis_origin"][i] for i in range(3)]
    axial = _dot3(delta, axis)
    radial_delta = [delta[i] - axial * axis[i] for i in range(3)]
    if _distance3(radial_delta, (0.0, 0.0, 0.0)) > 1e-5:
        return False
    right_min, right_max = sorted(
        axial + alignment * right_surface[key] for key in ("v_min", "v_max")
    )
    return min(left_surface["v_max"], right_max) - max(left_surface["v_min"], right_min) > 1e-5


def tspline_patches_to_solid(grids, *, closed: bool, tolerance=1e-6) -> Solid:
    """Interpolate one uniformly parameterized spline patch per cage face."""
    if not closed:
        raise KernelAssertError("tspline conversion: open form cannot become a solid")
    if not isinstance(tolerance, (int, float)) or not math.isfinite(tolerance) or tolerance <= 0:
        raise KernelAssertError("tspline conversion: tolerance must be positive")
    if not grids:
        raise KernelAssertError("tspline conversion: grids required")
    from OCP.Approx import Approx_IsoParametric
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_Sewing
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.GeomAPI import GeomAPI_PointsToBSplineSurface
    from OCP.ShapeFix import ShapeFix_Solid
    from OCP.TColgp import TColgp_Array2OfPnt
    from OCP.TopAbs import TopAbs_SHELL
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    from OCP.gp import gp_Pnt

    sewing = BRepBuilderAPI_Sewing(float(tolerance))
    try:
        for grid in grids:
            n = len(grid)
            if n < 4 or any(len(row) != n for row in grid):
                raise KernelAssertError("tspline conversion: square grids of size >=4 required")
            points = TColgp_Array2OfPnt(1, n, 1, n)
            for i, row in enumerate(grid, 1):
                for j, p in enumerate(row, 1):
                    if len(p) != 3 or not all(math.isfinite(x) for x in p):
                        raise KernelAssertError("tspline conversion: finite 3D points required")
                    points.SetValue(i, j, gp_Pnt(*p))
            fit = GeomAPI_PointsToBSplineSurface()
            fit.Interpolate(points, Approx_IsoParametric, False)
            if not fit.IsDone():
                raise KernelAssertError("tspline conversion: surface interpolation failed")
            face = BRepBuilderAPI_MakeFace(fit.Surface(), float(tolerance))
            if not face.IsDone():
                raise KernelAssertError("tspline conversion: face construction failed")
            sewing.Add(face.Face())
        sewing.Perform()
        explorer = TopExp_Explorer(sewing.SewedShape(), TopAbs_SHELL)
        if not explorer.More():
            raise KernelAssertError("tspline conversion: patches did not sew to a shell")
        shell = TopoDS.Shell_s(explorer.Current())
        explorer.Next()
        if explorer.More() or sewing.NbFreeEdges():
            raise KernelAssertError("tspline conversion: patches do not form one closed shell")
        solid = ShapeFix_Solid().SolidFromShell(shell)
        result = Solid("occt", solid)
        if not BRepCheck_Analyzer(solid).IsValid() or result.volume() <= 1e-12:
            raise KernelAssertError("tspline conversion: invalid or nonpositive solid")
        return result
    except KernelAssertError:
        raise
    except Exception as exc:
        raise KernelAssertError(f"tspline conversion: {exc}") from exc


def face_uv_grid(body: Solid, face_id: int, nu: int, nv: int) -> list | dict:
    """Sample faces; curved trims use a boundary-conforming 0.02 mm mesh."""
    if any(type(n) is not int or not 2 <= n <= 128 for n in (nu, nv)):
        raise KernelAssertError("face_uv_grid: sample counts must be integers 2..128")
    if body.backend != "occt":
        raise KernelAssertError("face_uv_grid: native OCCT body required")
    from OCP.BRep import BRep_Tool
    from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
    from OCP.BRepTools import BRepTools, BRepTools_WireExplorer
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.GeomAbs import GeomAbs_Line, GeomAbs_Plane, GeomAbs_BezierCurve, GeomAbs_BSplineCurve
    from OCP.TopAbs import TopAbs_FACE, TopAbs_WIRE, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    faces = []
    exp = TopExp_Explorer(body.raw, TopAbs_FACE)
    while exp.More():
        faces.append(TopoDS.Face_s(exp.Current()))
        exp.Next()
    if type(face_id) is not int or not 0 <= face_id < len(faces):
        raise KernelAssertError("face_uv_grid: face index out of range")
    face = faces[face_id]
    wire_count = 0
    explorer = TopExp_Explorer(face, TopAbs_WIRE)
    while explorer.More():
        wire_count += 1
        explorer.Next()
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
    surface = BRep_Tool.Surface_s(face)
    if not all(math.isfinite(x) for x in (u0, u1, v0, v1)):
        raise KernelAssertError("face_uv_grid: unbounded face")
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, props)
    if props.Mass() <= 1e-12:
        raise KernelAssertError("face_uv_grid: zero-area face")
    if BRepAdaptor_Surface(face).GetType() == GeomAbs_Plane and wire_count == 1:
        wire = BRepTools.OuterWire_s(face)
        explorer = BRepTools_WireExplorer(wire, face)
        polygon = []
        while explorer.More():
            if BRepAdaptor_Curve(explorer.Current()).GetType() != GeomAbs_Line:
                break
            polygon.append(list(BRep_Tool.Pnt_s(explorer.CurrentVertex()).Coord()))
            explorer.Next()
        else:
            corners = [list(surface.Value(u, v).Coord()) for u, v in
                       ((u0, v0), (u1, v0), (u1, v1), (u0, v1))]
            rectangular = len(polygon) == 4 and all(
                any(math.dist(p, q) < 1e-9 for q in corners) for p in polygon)
            if len(polygon) >= 3 and not rectangular:
                area = [sum(a[(k+1)%3]*b[(k+2)%3]-a[(k+2)%3]*b[(k+1)%3]
                            for a, b in zip(polygon, polygon[1:]+polygon[:1])) for k in range(3)]
                if math.sqrt(sum(x*x for x in area)) <= 1e-12:
                    raise KernelAssertError("face_uv_grid: zero-area face")
                return {"vertices": polygon, "faces": [list(range(len(polygon)))]}
    from OCP.BRepAdaptor import BRepAdaptor_Curve2d
    explorer = BRepTools_WireExplorer(BRepTools.OuterWire_s(face), face)
    rectangular = wire_count == 1
    while explorer.More():
        curve = BRepAdaptor_Curve2d(explorer.Current(), face)
        kind = curve.GetType()
        if kind == GeomAbs_Line:
            samples = [curve.Value(curve.FirstParameter()), curve.Value(curve.LastParameter())]
        elif kind in (GeomAbs_BezierCurve, GeomAbs_BSplineCurve):
            spline = curve.Bezier() if kind == GeomAbs_BezierCurve else curve.BSpline()
            samples = [spline.Pole(i) for i in range(1, spline.NbPoles()+1)]
        else:
            rectangular = False
            break
        rectangular = rectangular and any(all(abs((p.X(), p.Y())[axis]-value) < 1e-9 for p in samples)
                                          for axis, value in ((0, u0), (0, u1), (1, v0), (1, v1)))
        explorer.Next()
    if rectangular:
        return [[list(surface.Value(u0+(u1-u0)*i/(nu-1), v0+(v1-v0)*j/(nv-1)).Coord()) for j in range(nv)] for i in range(nu)]

    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopLoc import TopLoc_Location
    mesher = BRepMesh_IncrementalMesh(face, .02, False, .15, False)
    mesher.Perform()
    location = TopLoc_Location()
    mesh = BRep_Tool.Triangulation_s(face, location)
    if mesh is None or not mesh.NbTriangles():
        raise KernelAssertError("face_uv_grid: zero-area face")
    vertices = [list(mesh.Node(i).Transformed(location.Transformation()).Coord()) for i in range(1, mesh.NbNodes()+1)]
    triangles = [[v-1 for v in mesh.Triangle(i).Get()] for i in range(1, mesh.NbTriangles()+1)]
    unique, remap, welded = {}, {}, []
    for i, point in enumerate(vertices):
        key = tuple(round(x, 10) for x in point)
        if key not in unique:
            unique[key] = len(welded)
            welded.append(point)
        remap[i] = unique[key]
    vertices = welded
    triangles = [[remap[v] for v in tri] for tri in triangles]
    if face.Orientation() == TopAbs_REVERSED:
        triangles = [list(reversed(tri)) for tri in triangles]
    return {"vertices": vertices, "faces": triangles}


def closest_points_on_body(body: Solid, points) -> list:
    """Project to the boundary, including when the source is inside the solid."""
    if body.backend != "occt":
        raise KernelAssertError("closest_points_on_body: native OCCT body required")
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.gp import gp_Pnt

    faces = []
    exp = TopExp_Explorer(body.raw, TopAbs_FACE)
    while exp.More():
        faces.append(exp.Current())
        exp.Next()
    result = []
    for p in points:
        if len(p) != 3 or not all(isinstance(x, (int, float)) and math.isfinite(x) for x in p):
            raise KernelAssertError("closest_points_on_body: finite 3D points required")
        vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(*p)).Vertex()
        candidates = []
        for face in faces:
            distance = BRepExtrema_DistShapeShape(vertex, face)
            distance.Perform()
            if distance.IsDone() and distance.NbSolution():
                candidates.append((distance.Value(), list(distance.PointOnShape2(1).Coord())))
        if not candidates:
            raise KernelAssertError("closest_points_on_body: projection failed")
        result.append(min(candidates, key=lambda x: x[0])[1])
    return result


def edge_polyline(body: Solid, edge_id: int, count: int) -> list:
    """Sample by arc length using exactly the same edge ordering as tessellate."""
    if body.backend != "occt":
        raise KernelAssertError("edge_polyline: native OCCT body required")
    if type(count) is not int or not 2 <= count <= 4000:
        raise KernelAssertError("edge_polyline: count must be an integer 2..4000")
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GCPnts import GCPnts_AbscissaPoint

    _, edges = _unique_edge_polylines(body.raw, .2)
    if type(edge_id) is not int or not 0 <= edge_id < len(edges):
        raise KernelAssertError("edge_polyline: edge index out of range")
    curve = BRepAdaptor_Curve(edges[edge_id])
    a, b = curve.FirstParameter(), curve.LastParameter()
    length = GCPnts_AbscissaPoint.Length_s(curve, a, b)
    result = []
    for i in range(count):
        if i in (0, count-1):
            t = a if i == 0 else b
        else:
            sample = GCPnts_AbscissaPoint(curve, length*i/(count-1), a)
            if not sample.IsDone():
                raise KernelAssertError("edge_polyline: arc length sampling failed")
            t = sample.Parameter()
        result.append(list(curve.Value(t).Coord()))
    return result


def tessellate(body: Solid, *, deflection: float = TESSELLATION_DEFLECTION) -> dict:
    """Shaded-face triangles plus B-Rep edge polylines for the viewport.

    Display only. Does not call refused product APIs.
    """
    if body.backend == "occt":
        src = body
    else:
        try:
            src = _occt_primitive_or_convert(body)
        except Exception:
            # Complex usd solids (shells): keep OCCT path for boxes/cyls only;
            # fall through with face rebuild relaxed only for display via retry.
            src = _as_occt(body)
    from OCP.BRep import BRep_Tool
    from OCP.BRepBndLib import BRepBndLib
    from OCP.Bnd import Bnd_Box
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_Line
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedMapOfShape

    BRepMesh_IncrementalMesh(src.raw, float(deflection), False, 0.5, True)
    positions: list[float] = []
    indices: list[int] = []
    tri_face_ids: list[int] = []
    face_frames: list[dict] = []
    face_surfaces: list[dict] = []
    reference_center = None
    mesh_edges = TopTools_IndexedMapOfShape()
    edge_polylines: dict[int, list[float]] = {}
    exp = TopExp_Explorer(src.raw, TopAbs_FACE)
    face_id = 0
    while exp.More():
        face = TopoDS.Face_s(exp.Current())
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        if tri is None:
            exp.Next()
            continue
        trsf = loc.Transformation()
        face_edges = TopExp_Explorer(face, TopAbs_EDGE)
        while face_edges.More():
            edge = TopoDS.Edge_s(face_edges.Current())
            edge_key = mesh_edges.Add(edge)
            if edge_key not in edge_polylines:
                polygon = BRep_Tool.PolygonOnTriangulation_s(edge, tri, loc)
                if polygon is not None and polygon.NbNodes() >= 2:
                    points = []
                    for i in range(1, polygon.NbNodes() + 1):
                        point = tri.Node(polygon.Node(i))
                        if not loc.IsIdentity():
                            point = point.Transformed(trsf)
                        points.extend((float(point.X()), float(point.Y()), float(point.Z())))
                    edge_polylines[edge_key] = points
            face_edges.Next()
        base = len(positions) // 3
        reversed_face = face.Orientation() == TopAbs_REVERSED
        for i in range(1, tri.NbNodes() + 1):
            pnt = tri.Node(i)
            if not loc.IsIdentity():
                pnt.Transform(trsf)
            positions.extend((float(pnt.X()), float(pnt.Y()), float(pnt.Z())))
        first_tri = len(indices) // 3
        for i in range(1, tri.NbTriangles() + 1):
            n1, n2, n3 = tri.Triangle(i).Get()
            if reversed_face:
                n1, n2, n3 = n1, n3, n2
            indices.extend((base + n1 - 1, base + n2 - 1, base + n3 - 1))
            tri_face_ids.append(face_id)
        normal = None
        for triangle_index in range(1, tri.NbTriangles() + 1):
            n1, n2, n3 = tri.Triangle(triangle_index).Get()
            if reversed_face:
                n1, n2, n3 = n1, n3, n2
            i0, i1, i2 = (base + n1 - 1, base + n2 - 1, base + n3 - 1)
            ax = [positions[i1 * 3 + k] - positions[i0 * 3 + k] for k in range(3)]
            bx = [positions[i2 * 3 + k] - positions[i0 * 3 + k] for k in range(3)]
            try:
                normal = _unit(_cross(ax, bx))
            except KernelAssertError:
                continue
            break
        if normal is None:
            raise KernelAssertError("face triangulation has no non-degenerate triangle")
        n_nodes = tri.NbNodes()
        cx = sum(positions[(base + i) * 3] for i in range(n_nodes)) / n_nodes
        cy = sum(positions[(base + i) * 3 + 1] for i in range(n_nodes)) / n_nodes
        cz = sum(positions[(base + i) * 3 + 2] for i in range(n_nodes)) / n_nodes
        face_frames.append(
            {"id": face_id, "centroid": [cx, cy, cz], "normal": list(normal)}
        )
        if reference_center is None:
            reference_center = _body_reference_center(src)
        face_surfaces.append(_surface_descriptor(face, face_id, reference_center))
        face_id += 1
        exp.Next()

    polylines, _raw = _unique_edge_polylines(src.raw, deflection)
    for index, edge in enumerate(_raw):
        points = edge_polylines.get(mesh_edges.FindIndex(edge))
        if points is not None:
            start = polylines[index][:3]
            if sum((a - b) ** 2 for a, b in zip(points[-3:], start)) < sum(
                (a - b) ** 2 for a, b in zip(points[:3], start)
            ):
                points = [value for i in range(len(points) - 3, -1, -3) for value in points[i:i + 3]]
            polylines[index] = points
    edge_frames = []
    for i, pts in enumerate(polylines):
        mid_i = (len(pts) // 3 // 2) * 3
        start = (pts[0], pts[1], pts[2])
        end = (pts[-3], pts[-2], pts[-1])
        try:
            direction = list(_unit((end[0] - start[0], end[1] - start[1], end[2] - start[2])))
        except KernelAssertError:
            direction = [0.0, 0.0, 1.0]
        curve = BRepAdaptor_Curve(_raw[i])
        edge_frames.append(
            {
                "id": i,
                "mid": [pts[mid_i], pts[mid_i + 1], pts[mid_i + 2]],
                "start": list(start),
                "end": list(end),
                "direction": direction,
                "npoints": len(pts) // 3,
                "path_ref": edge_path_reference(_raw[i]) if body.backend == "occt" else "",
                "is_straight": curve.GetType() == GeomAbs_Line,
                "reference_points": [list(curve.Value(curve.FirstParameter() + ratio *
                    (curve.LastParameter()-curve.FirstParameter())).Coord())
                    for ratio in (0, .25, .5, .75, 1)],
            }
        )

    lo, hi = body.bounding_box(True)
    reference_bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(src.raw, reference_bounds, False, False)
    exact_bounds = reference_bounds.Get()
    return {
        "positions": positions,
        "indices": indices,
        "edges": polylines,
        "tri_face_ids": tri_face_ids,
        "face_frames": face_frames,
        "face_surfaces": face_surfaces,
        "edge_frames": edge_frames,
        "vertices": model_vertices(src),
        "reference_bbox": {"min": list(exact_bounds[:3]), "max": list(exact_bounds[3:])},
        "volume": body.volume(),
        "volume_accuracy": "exact" if body.backend == "occt" else "approximate",
        "faces": body.face_count(),
        "manifold": body.is_manifold_solid(),
        "backend": body.backend,
        "kind": body.kind,
        "geometry_measurement": {"available": True, "kind": body.kind, **_brep_features().open_properties(body.raw)} if body.kind != "solid" else None,
        "bbox": {"min": [float(lo[0]), float(lo[1]), float(lo[2])],
                 "max": [float(hi[0]), float(hi[1]), float(hi[2])]},
    }


def _phase7_exchange():
    name = "phase7_exchange"
    module = sys.modules.get(name)
    if module is not None:
        return module
    path = Path(__file__).resolve().parent.parent / "phase7" / "exchange.py"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise KernelAssertError(f"cannot load canonical exchange module: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(name, None)
        raise
    return module


def export_step(body: Solid, path: str | Path) -> dict:
    """Compatibility adapter to the canonical native STEP exchange writer."""
    dest = Path(path)
    volume = float(body.volume())
    session = SimpleNamespace(export_step=lambda scope: export_step_bytes([body]))
    result = _phase7_exchange().export_step(session, dest, "active")
    return {"path": str(dest), "format": "step", "volume": volume, "bytes": result["size"]}


def import_step(path: str | Path) -> Solid:
    """Compatibility adapter to the canonical native STEP exchange reader."""
    src = Path(path)
    if not src.is_file():
        raise KernelAssertError(f"STEP file not found: {src}")
    payloads = import_step_breps(src.read_bytes())
    if not payloads:
        raise KernelAssertError("STEP import produced no native solids")
    bodies = {str(index): deserialize_native_brep(payload) for index, payload in enumerate(payloads)}
    out = bodies["0"] if len(bodies) == 1 else native_compound(bodies, list(bodies))
    assert_solid(out, label="import_step")
    return out


def export_stl(body: Solid, path: str | Path, *, deflection: float = 0.1) -> dict:
    """Compatibility adapter to the canonical atomic mesh exchange writer."""
    dest = Path(path)
    deflection = float(deflection)
    if not math.isfinite(deflection) or deflection <= 0:
        raise KernelAssertError("STL deflection must be positive and finite")
    volume = float(body.volume())
    session = SimpleNamespace(
        lock=threading.RLock(),
        dag=SimpleNamespace(body=body, safe=SimpleNamespace(tessellate=tessellate)),
    )
    result = _phase7_exchange().export_body(session, dest, "stl", deflection=deflection)
    return {
        "path": str(dest),
        "format": "stl",
        "volume": volume,
        "bytes": result["size"],
        "deflection": deflection,
    }


def import_stl(path: str | Path) -> Solid:
    """Compatibility adapter to the canonical STL solid importer."""
    src = Path(path)
    if not src.is_file():
        raise KernelAssertError(f"STL file not found: {src}")
    return import_exchange_solid("stl", src.read_bytes())


def export_roundtrip(
    body: Solid,
    fmt: str,
    path: str | Path | None = None,
    *,
    deflection: float = 0.1,
    tol: float | None = None,
) -> dict:
    """Export STEP or STL, read back, assert volume matches within tol.

    Default tol: STEP exact (1e-3 absolute or 0.1%); STL looser (1% of volume,
    floor 0.5) because meshing approximates curved faces.
    """
    fmt = str(fmt or "").lower().strip()
    if fmt not in ("step", "stp", "stl"):
        raise KernelAssertError(f"unsupported export format {fmt!r}")
    kind = "stl" if fmt == "stl" else "step"
    if path is None:
        suffix = ".stl" if kind == "stl" else ".step"
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / f"part{suffix}"
            return export_roundtrip(body, kind, dest, deflection=deflection, tol=tol)
    dest = Path(path)
    src_vol = float(body.volume())
    with tempfile.TemporaryDirectory() as temporary_directory:
        temporary = Path(temporary_directory) / f"part.{kind}"
        if kind == "step":
            meta = export_step(body, temporary)
            back = import_step(temporary)
            default_tol = max(1e-3, 0.001 * abs(src_vol))
        else:
            meta = export_stl(body, temporary, deflection=deflection)
            back = import_stl(temporary)
            default_tol = max(0.5, 0.01 * abs(src_vol))
        back_vol = float(back.volume())
        limit = float(tol) if tol is not None else default_tol
        if not math.isfinite(limit) or limit < 0:
            raise KernelAssertError("round-trip tolerance must be nonnegative and finite")
        if abs(back_vol - src_vol) > limit:
            raise KernelAssertError(
                f"{kind} round-trip volume {back_vol:.6f} != source {src_vol:.6f} (tol={limit})"
            )
        content = temporary.read_bytes()
    _phase7_exchange().atomic_write_bytes(dest, content)
    meta["path"] = str(dest)
    meta["bytes"] = len(content)
    return {
        **meta,
        "volume_src": src_vol,
        "volume_back": back_vol,
        "volume_delta": abs(back_vol - src_vol),
        "roundtrip_ok": True,
    }
