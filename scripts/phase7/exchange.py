"""Read-only native-body and sketch exchange writers (all distances in mm)."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import math
import os
import re
import struct
import subprocess
import tempfile
import zipfile
from importlib.metadata import version
from pathlib import Path
from xml.etree import ElementTree as ET

import ezdxf
from OCP.IGESControl import IGESControl_Writer
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepTools import BRepTools_WireExplorer
from OCP.GeomAbs import GeomAbs_Line, GeomAbs_Plane
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED, TopAbs_SHELL, TopAbs_SOLID, TopAbs_WIRE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS


def _atomic_writer():
    spec = importlib.util.spec_from_file_location(
        "exchange_atomic", Path(__file__).resolve().parents[1] / "common" / "atomic.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.atomic_write_bytes


atomic_write_bytes = _atomic_writer()


def _convert_oda(source: bytes, output_format: str) -> bytes:
    converter = os.environ.get("CAD_WORKBENCH_ODAFC")
    if not converter or not Path(converter).is_absolute():
        raise ValueError("DWG exchange requires an absolute CAD_WORKBENCH_ODAFC executable path")
    if output_format not in {"DWG", "DXF"}:
        raise ValueError("unsupported ODA output format")
    input_format = "DXF" if output_format == "DWG" else "DWG"
    with tempfile.TemporaryDirectory(prefix="cad-dwg-") as directory:
        root = Path(directory)
        incoming, outgoing = root / "input", root / "output"
        incoming.mkdir()
        outgoing.mkdir()
        (incoming / f"drawing.{input_format.lower()}").write_bytes(source)
        environment = dict(os.environ)
        environment["LD_LIBRARY_PATH"] = str(Path(converter).parent) + (
            os.pathsep + environment["LD_LIBRARY_PATH"] if environment.get("LD_LIBRARY_PATH") else ""
        )
        environment.setdefault("QT_QPA_PLATFORM", "xcb")
        try:
            subprocess.run(
                [converter, str(incoming), str(outgoing), "ACAD2018", output_format,
                 "0", "0", f"*.{input_format}"],
                cwd=root, env=environment, check=True, timeout=10,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            result = outgoing / f"drawing.{output_format.lower()}"
            if not 0 < result.stat().st_size <= 16 * 1024 * 1024:
                raise ValueError("ODA conversion exceeds the exchange size limit")
            return result.read_bytes()
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("ODA File Converter could not convert the drawing") from exc


def _dxf_document(source):
    try:
        return ezdxf.read(io.StringIO(source.decode("utf-8"), newline=None))
    except Exception as exc:
        raise ValueError("DWG conversion did not produce a readable DXF") from exc


def _drawing_signature(document):
    entities = []
    for entity in document.modelspace():
        if entity.dxftype() == "LINE":
            geometry = (tuple(entity.dxf.start), tuple(entity.dxf.end))
        elif entity.dxftype() == "CIRCLE":
            geometry = (tuple(entity.dxf.center), entity.dxf.radius)
        else:
            raise ValueError("DWG validation requires LINE and CIRCLE entities")
        entities.append((entity.dxftype(), entity.dxf.layer, geometry))
    return document.header.get("$INSUNITS", 0), sorted(entities)


def _libredwg_json_document(source):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result and key not in {"_subclass", "type"}:
                raise ValueError("LibreDWG JSON repeats a key")
            result[key] = value
        return result

    def number(value):
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("LibreDWG JSON requires finite geometry")
        return value

    def point(value):
        if not isinstance(value, list) or len(value) != 3:
            raise ValueError("LibreDWG JSON requires 3D coordinates")
        return tuple(number(coordinate) for coordinate in value)

    def handle(value, reference=False):
        if (not isinstance(value, list) or len(value) != (4 if reference else 3)
                or any(type(part) is not int or part < 0 for part in value)
                or value[-1] == 0):
            raise ValueError("LibreDWG JSON has an invalid layer handle")
        return value[-1]

    try:
        drawing = json.loads(source, object_pairs_hook=pairs, parse_constant=number)
        units = drawing["HEADER"]["INSUNITS"]
        objects = drawing["OBJECTS"]
        if type(units) is not int or units != 4 or not isinstance(objects, list):
            raise ValueError("LibreDWG JSON requires explicit millimetre insertion units and objects")
        layers = {}
        for item in objects:
            if item.get("object") == "LAYER":
                key, name = handle(item["handle"]), item["name"]
                if key in layers or not isinstance(name, str) or not name:
                    raise ValueError("LibreDWG JSON has invalid layers")
                layers[key] = name
        document = ezdxf.new("R2000")
        document.header["$INSUNITS"] = units
        for item in objects:
            kind = item.get("entity")
            if kind is None or kind in {"BLOCK", "ENDBLK"}:
                continue
            if kind not in {"LINE", "CIRCLE"}:
                raise ValueError("DWG supports only LINE and CIRCLE model-space entities")
            if (item.get("entmode") != 2 or number(item.get("thickness", 0)) != 0
                    or point(item.get("extrusion", [0, 0, 1])) != (0, 0, 1)):
                raise ValueError("DWG requires flat XY model-space entities")
            layer = layers[handle(item["layer"], reference=True)]
            if layer not in document.layers:
                document.layers.new(layer)
            if kind == "LINE":
                start, end = point(item["start"]), point(item["end"])
                if start[2] != 0 or end[2] != 0 or start == end:
                    raise ValueError("DWG requires nonzero flat XY lines")
                document.modelspace().add_line(start, end, dxfattribs={"layer": layer})
            else:
                center, radius = point(item["center"]), number(item["radius"])
                if center[2] != 0 or radius <= 0:
                    raise ValueError("DWG requires flat XY circles with positive radii")
                document.modelspace().add_circle(center, radius, dxfattribs={"layer": layer})
        if not len(document.modelspace()) or len(document.modelspace()) > 100:
            raise ValueError("DWG requires between 1 and 100 supported entities")
        return document
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError) as exc:
        raise ValueError(f"LibreDWG produced invalid drawing JSON: {exc}") from exc


def _convert_libredwg(source, output_format):
    directory = os.environ.get("CAD_WORKBENCH_LIBREDWG", "")
    if not directory or not Path(directory).is_absolute():
        raise ValueError("DWG exchange requires an absolute CAD_WORKBENCH_LIBREDWG directory")
    binaries = Path(directory)
    for name in ("dwgread", "dxf2dwg"):
        if not (binaries / name).is_file() or not os.access(binaries / name, os.X_OK):
            raise ValueError(f"CAD_WORKBENCH_LIBREDWG is missing executable {name}")
    with tempfile.TemporaryDirectory(prefix="cad-libredwg-") as directory:
        root = Path(directory)

        def convert(content, extension, tool, output_extension):
            incoming, outgoing = root / ("in." + extension), root / ("out." + output_extension)
            incoming.write_bytes(content)
            try:
                command = [str(binaries / tool), "-o", str(outgoing)]
                if tool == "dwgread":
                    command.extend(["-O", "JSON"])
                completed = subprocess.run(
                    [*command, str(incoming)],
                    cwd=root, check=True, timeout=10, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
                if tool == "dwgread" and b"ERROR" in completed.stderr:
                    raise ValueError("LibreDWG could not read the drawing without errors")
                if not 0 < outgoing.stat().st_size <= 16 * 1024 * 1024:
                    raise ValueError("LibreDWG conversion exceeds the exchange size limit")
                return outgoing.read_bytes()
            except (OSError, subprocess.SubprocessError) as exc:
                raise ValueError("LibreDWG could not convert the drawing") from exc

        if output_format == "DXF":
            document = _libredwg_json_document(convert(source, "dwg", "dwgread", "json"))
            stream = io.StringIO()
            document.write(stream)
            return stream.getvalue().encode("utf-8")
        original = _dxf_document(source)
        result = convert(source, "dxf", "dxf2dwg", "dwg")
        if not re.fullmatch(rb"AC10[0-9]{2}", result[:6]):
            raise ValueError("LibreDWG did not produce a DWG header")
        reread = _libredwg_json_document(convert(result, "dwg", "dwgread", "json"))
        if _drawing_signature(original) != _drawing_signature(reread):
            raise ValueError("LibreDWG round-trip changed drawing units, entities, layers or exact geometry")
        return result


def convert_dwg(source: bytes, output_format: str) -> bytes:
    if output_format not in {"DWG", "DXF"}:
        raise ValueError("unsupported DWG output format")
    backend = os.environ.get("CAD_WORKBENCH_DWG_CONVERTER", "libredwg")
    if backend == "oda":
        result = _convert_oda(source, output_format)
        if output_format == "DXF":
            _dxf_document(result)
        return result
    if backend != "libredwg":
        raise ValueError("CAD_WORKBENCH_DWG_CONVERTER must be libredwg or oda")
    return _convert_libredwg(source, output_format)


def export_design_dwg(session, path):
    with tempfile.TemporaryDirectory(prefix="cad-dwg-export-") as directory:
        dxf = Path(directory) / "drawing.dxf"
        export_design_dxf(session, dxf)
        original = _dxf_document(dxf.read_bytes())
        document = ezdxf.new("R2000")
        document.header["$INSUNITS"] = original.header.get("$INSUNITS", 0)
        for entity in original.modelspace():
            if entity.dxf.layer not in document.layers:
                document.layers.new(entity.dxf.layer)
            document.modelspace().add_entity(entity.copy())
        stream = io.StringIO()
        document.write(stream)
        content = convert_dwg(stream.getvalue().encode("utf-8"), "DWG")
    return _write(path, content, "dwg", unit="mm")


def _write(path, content, format, **details):
    path = Path(path)
    atomic_write_bytes(path, content)
    return {
        "format": format, "path": str(path), "size": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
        "writer": {"module": __name__, "ocp_version": version("cadquery-ocp-novtk"), **details},
    }


def _mesh(session, *, deflection=None):
    body = session.dag.body
    if body is None or body.backend != "occt":
        raise ValueError("export requires an active native OCCT body")
    if deflection is None:
        mesh = session.dag.safe.tessellate(body.copy())
    else:
        mesh = session.dag.safe.tessellate(body.copy(), deflection=deflection)
    raw = mesh["positions"]
    points, lookup, remap = [], {}, []
    for offset in range(0, len(raw), 3):
        point = tuple(raw[offset:offset + 3])
        if not all(math.isfinite(x) for x in point):
            raise ValueError("non-finite mesh vertex")
        if point not in lookup:
            lookup[point] = len(points)
            points.append(point)
        remap.append(lookup[point])
    triangles = [tuple(remap[i] for i in mesh["indices"][j:j + 3])
                 for j in range(0, len(mesh["indices"]), 3)]
    if not triangles:
        raise ValueError("body has no triangles")
    return points, triangles


def _zip(entries, aligned=False):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, content in entries:
            info = zipfile.ZipInfo(name)
            if aligned:
                padding = (-(output.tell() + 30 + len(name.encode("utf-8")) + 4)) % 64
                info.extra = struct.pack("<HH", 0x1986, padding) + bytes(padding)
            archive.writestr(info, content)
    return output.getvalue()


def export_step(session, path, scope="active"):
    path = Path(path)
    if path.exists() and not os.access(path, os.W_OK):
        raise PermissionError(f"destination file is not writable: {path}")
    return _write(path, session.export_step(scope), "step", unit="mm", scope=scope)


def _sat_body(body):
    if body is None or body.backend != "occt" or not body.native_exact:
        raise ValueError("SAT export requires an active native exact OCCT solid")
    shape = body.copy().raw

    def topology(owner, kind):
        explorer = TopExp_Explorer(owner, kind)
        items = []
        while explorer.More():
            items.append(explorer.Current())
            explorer.Next()
        return items

    if len(topology(shape, TopAbs_SOLID)) != 1 or len(topology(shape, TopAbs_SHELL)) != 1:
        raise ValueError("SAT export requires one solid with one shell")
    polygons = []
    for raw_face in topology(shape, TopAbs_FACE):
        face = TopoDS.Face_s(raw_face)
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() != GeomAbs_Plane:
            raise ValueError("SAT export supports only planar faces with straight edges")
        wires = topology(face, TopAbs_WIRE)
        if len(wires) != 1:
            raise ValueError("SAT export requires one boundary loop per face")
        explorer = BRepTools_WireExplorer(TopoDS.Wire_s(wires[0]), face)
        points = []
        while explorer.More():
            if BRepAdaptor_Curve(explorer.Current()).GetType() != GeomAbs_Line:
                raise ValueError("SAT export supports only planar faces with straight edges")
            point = BRep_Tool.Pnt_s(explorer.CurrentVertex())
            points.append((point.X(), point.Y(), point.Z()))
            explorer.Next()
        if len(points) < 3 or any(not math.isfinite(v) for p in points for v in p):
            raise ValueError("SAT export requires finite closed polygon boundaries")
        direction = surface.Plane().Axis().Direction()
        sign = -1 if face.Orientation() == TopAbs_REVERSED else 1
        normal = tuple(sign * v for v in (direction.X(), direction.Y(), direction.Z()))
        area = [sum(a[(i + 1) % 3]*b[(i + 2) % 3] - a[(i + 2) % 3]*b[(i + 1) % 3]
                    for a, b in zip(points, points[1:] + points[:1])) for i in range(3)]
        if sum(a*b for a, b in zip(area, normal)) < 0:
            points.reverse()
        polygons.append((points, normal))
    if not polygons:
        raise ValueError("SAT export requires planar faces")

    records = ["body $-1 -1 $-1 $1 $-1 $-1 #", "lump $-1 -1 $-1 $-1 $2 $0 #", ""]

    def reserve():
        records.append("")
        return len(records) - 1

    def vector(values):
        return " ".join(map(str, values))

    vertices, edges, faces, coedges = {}, {}, [], []
    for points, normal in polygons:
        face_id, loop_id, surface_id = reserve(), reserve(), reserve()
        faces.append((face_id, loop_id, surface_id))
        ids = []
        for point in points:
            if point not in vertices:
                vertex_id, point_id = reserve(), reserve()
                vertices[point] = (vertex_id, point_id)
                records[point_id] = f"point $-1 -1 $-1 {vector(point)} #"
            ids.append(vertices[point][0])
        loop_coedges = [reserve() for _ in ids]
        records[loop_id] = f"loop $-1 -1 $-1 $-1 ${loop_coedges[0]} ${face_id} #"
        for index, (a, b) in enumerate(zip(ids, ids[1:] + ids[:1])):
            key = tuple(sorted((a, b)))
            start, end = points[index], points[(index + 1) % len(points)]
            if key not in edges:
                edge_id, curve_id = reserve(), reserve()
                length = math.dist(start, end)
                if not length:
                    raise ValueError("SAT export rejects zero-length edges")
                direction = tuple((v-u) / length for u, v in zip(start, end))
                records[curve_id] = f"straight-curve $-1 -1 $-1 {vector(start)} {vector(direction)} I I #"
                edges[key] = (edge_id, curve_id, a, b, length, [])
            edge_id, _, first, _, _, uses = edges[key]
            coedge_id = loop_coedges[index]
            sense = "forward" if a == first else "reversed"
            uses.append(coedge_id)
            coedges.append((coedge_id, loop_coedges[(index + 1) % len(ids)],
                            loop_coedges[index - 1], key, sense, loop_id))
        length = math.dist(points[0], points[1])
        u_dir = tuple((b-a) / length for a, b in zip(points[0], points[1]))
        records[surface_id] = (f"plane-surface $-1 -1 $-1 {vector(points[0])} "
                               f"{vector(normal)} {vector(u_dir)} forward_v I I I I #")
    records[2] = f"shell $-1 -1 $-1 $-1 $-1 ${faces[0][0]} $-1 $1 #"
    for index, (face_id, loop_id, surface_id) in enumerate(faces):
        next_face = faces[index + 1][0] if index + 1 < len(faces) else -1
        records[face_id] = f"face $-1 -1 $-1 ${next_face} ${loop_id} $2 $-1 ${surface_id} forward single #"
    for edge_id, curve_id, a, b, length, uses in edges.values():
        if len(uses) != 2:
            raise ValueError("SAT export requires closed manifold polygon boundaries")
        records[edge_id] = f"edge $-1 -1 $-1 ${a} 0 ${b} {length} ${uses[0]} ${curve_id} forward @7 unknown #"
        for vertex_id in (a, b):
            if not records[vertex_id]:
                point_id = next(p for v, p in vertices.values() if v == vertex_id)
                records[vertex_id] = f"vertex $-1 -1 $-1 ${edge_id} ${point_id} #"
    for coedge_id, next_id, prev_id, key, sense, loop_id in coedges:
        edge_id, _, _, _, _, uses = edges[key]
        partner = uses[1] if uses[0] == coedge_id else uses[0]
        records[coedge_id] = f"coedge $-1 -1 $-1 ${next_id} ${prev_id} ${partner} ${edge_id} {sense} ${loop_id} $-1 #"
    header = ["700 0 1 0", "@13 CAD Workbench @11 ACIS 7.0 NT @24 Thu Jan  1 00:00:00 1970", "1 1e-6 1e-10"]
    return ("\n".join([*header, *records, "End-of-ACIS-data"]) + "\n").encode("ascii")


def export_body(session, path, format, *, deflection=None):
    """Export only the active body, without changing live BRep triangulation."""
    format = format.lower()
    if format not in {"stl", "obj", "3mf", "iges", "usdz", "fbx", "sat"}:
        raise ValueError("unsupported body export format")
    with session.lock:
        if format == "sat":
            return _write(path, _sat_body(session.dag.body), format, unit="mm", sat_version=700)
        if format == "iges":
            body = session.dag.body
            if body is None or body.backend != "occt":
                raise ValueError("export requires an active native OCCT body")
            writer = IGESControl_Writer("MM", 1)
            if not writer.AddShape(body.copy().raw):
                raise ValueError("IGES shape transfer failed")
            writer.ComputeModel()
            with tempfile.TemporaryDirectory() as directory:
                temporary = Path(directory) / "body.igs"
                if not writer.Write(str(temporary)):
                    raise OSError("IGES writer failed")
                content = temporary.read_bytes()
            return _write(path, content, format, unit="MM", write_mode=1)
        points, triangles = _mesh(session, deflection=deflection)
        if format == "fbx":
            vertices = ",".join(str(value) for point in points for value in point)
            indices = ",".join(str(value) for a, b, c in triangles for value in (a, b, -c - 1))
            content = (
                '; FBX 7.4.0 project file\n'
                'FBXHeaderExtension: {\n    FBXHeaderVersion: 1003\n    FBXVersion: 7400\n}\n'
                'GlobalSettings: {\n    Version: 1000\n    Properties70: {\n'
                '        P: "UnitScaleFactor", "double", "Number", "", 0.1\n'
                '    }\n}\n'
                'Objects: {\n    Geometry: 1, "Geometry::Body", "Mesh" {\n'
                f'        Vertices: *{len(points) * 3} {{\n            a: {vertices}\n        }}\n'
                f'        PolygonVertexIndex: *{len(triangles) * 3} {{\n            a: {indices}\n        }}\n'
                '        GeometryVersion: 124\n    }\n'
                '    Model: 2, "Model::Body", "Mesh" {\n        Version: 232\n'
                '        Properties70: {\n'
                '            P: "Lcl Translation", "Lcl Translation", "", "A", 0, 0, 0\n'
                '            P: "Lcl Rotation", "Lcl Rotation", "", "A", 0, 0, 0\n'
                '            P: "Lcl Scaling", "Lcl Scaling", "", "A", 1, 1, 1\n'
                '        }\n    }\n}\n'
                'Connections: {\n    C: "OO", 2, 0\n    C: "OO", 1, 2\n}\n'
            ).encode("ascii")
        elif format == "stl":
            content = bytearray(b"CAD Workbench".ljust(80, b"\0") + struct.pack("<I", len(triangles)))
            for triangle in triangles:
                a, b, c = [points[i] for i in triangle]
                u, v = [b[i] - a[i] for i in range(3)], [c[i] - a[i] for i in range(3)]
                normal = [u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]]
                length = math.sqrt(sum(x*x for x in normal))
                normal = [x / length for x in normal] if length else [0, 0, 0]
                content.extend(struct.pack("<12fH", *normal, *a, *b, *c, 0))
            content = bytes(content)
        elif format == "obj":
            rows = ["v " + " ".join(map(str, p)) for p in points]
            rows += ["f " + " ".join(str(i + 1) for i in t) for t in triangles]
            content = ("\n".join(rows) + "\n").encode()
        elif format == "3mf":
            ns = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
            model = ET.Element("model", xmlns=ns, unit="millimeter")
            resources = ET.SubElement(model, "resources")
            obj = ET.SubElement(resources, "object", id="1", type="model")
            mesh = ET.SubElement(obj, "mesh")
            vertices = ET.SubElement(mesh, "vertices")
            for p in points:
                ET.SubElement(vertices, "vertex", **dict(zip(("x", "y", "z"), map(str, p))))
            faces = ET.SubElement(mesh, "triangles")
            for t in triangles:
                ET.SubElement(faces, "triangle", **dict(zip(("v1", "v2", "v3"), map(str, t))))
            ET.SubElement(ET.SubElement(model, "build"), "item", objectid="1")
            content = _zip([
                ("[Content_Types].xml", b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>'),
                ("_rels/.rels", b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>'),
                ("3D/3dmodel.model", ET.tostring(model, encoding="utf-8", xml_declaration=True)),
            ])
        else:
            lo = tuple(min(p[i] for p in points) for i in range(3))
            hi = tuple(max(p[i] for p in points) for i in range(3))
            layer = (
                '#usda 1.0\n(\n    defaultPrim = "Body"\n    metersPerUnit = 0.001\n    upAxis = "Z"\n)\n'
                'def Mesh "Body" {\n'
                f'    point3f[] points = {points!r}\n'
                f'    int[] faceVertexCounts = {[3] * len(triangles)!r}\n'
                f'    int[] faceVertexIndices = {[i for t in triangles for i in t]!r}\n'
                f'    float3[] extent = {[lo, hi]!r}\n'
                '    uniform token subdivisionScheme = "none"\n}\n'
            )
            content = _zip([("body.usda", layer.encode())], aligned=True)
        return _write(path, content, format, vertices=len(points), triangles=len(triangles), unit="mm")


def _export_dxf(session, path, sketch_id=None):
    with session.lock:
        sketches = [(nid, session.dag.nodes[nid].params) for nid in session.dag.order
                    if session.dag.nodes[nid].op in ("sketch", "insert_svg", "insert_dxf")]
        if sketch_id is not None:
            sketches = [(nid, sk) for nid, sk in sketches if nid == sketch_id]
            if not sketches:
                raise ValueError("unknown sketch id")
        rows = ["0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1009",
                "9", "$INSUNITS", "70", "4", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
        def pair(code, value):
            rows.extend((str(code), str(value)))
        for _, sk in sketches:
            for entity_id, line in sk.get("lines", {}).items():
                ends = line["points"] if isinstance(line, dict) else line
                layer = sk.get("source_layers", {}).get(
                    entity_id, line.get("layer", "0") if isinstance(line, dict) else "0"
                )
                a, b = [sk["points"][pid] for pid in ends]
                pair(0, "LINE")
                pair(8, layer)
                for code, value in zip((10, 20, 30, 11, 21, 31), (*a, 0, *b, 0)):
                    pair(code, value)
            for entity_id, circle in sk.get("circles", {}).items():
                pair(0, "CIRCLE")
                pair(8, sk.get("source_layers", {}).get(entity_id, circle.get("layer", "0")))
                center = sk["points"][circle["center"]]
                for code, value in zip((10, 20, 30, 40), (*center, 0, circle["r"])):
                    pair(code, value)
        rows += ["0", "ENDSEC", "0", "EOF"]
        return _write(path, ("\n".join(rows) + "\n").encode("utf-8"), "dxf", unit="mm", sketches=len(sketches))


def export_design_dxf(session, path):
    return _export_dxf(session, path)


def export_sketch_dxf(session, path, sketch_id):
    return _export_dxf(session, path, sketch_id)
