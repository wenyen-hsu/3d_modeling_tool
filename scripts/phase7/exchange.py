"""Read-only native-body and sketch exchange writers (all distances in mm)."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import math
import os
import struct
import subprocess
import tempfile
import zipfile
from importlib.metadata import version
from pathlib import Path
from xml.etree import ElementTree as ET

from OCP.IGESControl import IGESControl_Writer


def _atomic_writer():
    spec = importlib.util.spec_from_file_location(
        "exchange_atomic", Path(__file__).resolve().parents[1] / "common" / "atomic.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.atomic_write_bytes


atomic_write_bytes = _atomic_writer()


def convert_dwg(source: bytes, output_format: str) -> bytes:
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


def export_design_dwg(session, path):
    with tempfile.TemporaryDirectory(prefix="cad-dwg-export-") as directory:
        dxf = Path(directory) / "drawing.dxf"
        export_design_dxf(session, dxf)
        content = convert_dwg(dxf.read_bytes(), "DWG")
    return _write(path, content, "dwg", unit="mm")


def _write(path, content, format, **details):
    path = Path(path)
    atomic_write_bytes(path, content)
    return {
        "format": format, "path": str(path), "size": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
        "writer": {"module": __name__, "ocp_version": version("cadquery-ocp-novtk"), **details},
    }


def _mesh(session):
    body = session.dag.body
    if body is None or body.backend != "occt":
        raise ValueError("export requires an active native OCCT body")
    mesh = session.dag.safe.tessellate(body.copy())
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


def export_body(session, path, format):
    """Export only the active body, without changing live BRep triangulation."""
    format = format.lower()
    if format not in {"stl", "obj", "3mf", "iges", "usdz", "fbx"}:
        raise ValueError("unsupported body export format")
    with session.lock:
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
        points, triangles = _mesh(session)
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
