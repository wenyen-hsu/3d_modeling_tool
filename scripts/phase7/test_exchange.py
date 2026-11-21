from __future__ import annotations

import copy
import hashlib
import io
import re
import struct
import sys
import tempfile
import unittest
import zipfile
from collections import Counter
from importlib.metadata import version
from pathlib import Path

import ezdxf
import numpy as np
import trimesh
from pxr import Usd, UsdGeom

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase1"))
from viewer import Session, _document_content_digest

from exchange import export_body, export_design_dxf, export_sketch_dxf


def iges_tokens(text):
    tokens, offset = [], 0
    while offset < len(text):
        while offset < len(text) and text[offset].isspace():
            offset += 1
        match = re.match(r"(\d+)H", text[offset:])
        if match:
            start = offset + len(match[0])
            end = start + int(match[1])
            if end > len(text):
                raise ValueError("truncated Hollerith string")
            tokens.append(text[start:end])
            offset = end
        else:
            end = offset
            while end < len(text) and text[end] not in ",;":
                end += 1
            tokens.append(text[offset:end].strip())
            offset = end
        if offset >= len(text):
            raise ValueError("missing IGES delimiter")
        delimiter = text[offset]
        offset += 1
        if delimiter == ";":
            return tokens
        if delimiter != ",":
            raise ValueError("invalid IGES delimiter")
    raise ValueError("unterminated IGES data")


def read_iges(raw):
    """Independent fixed-record/section and BRep vertex reader; no OCCT."""
    lines = raw.decode("ascii").splitlines()
    if not lines or any(len(line) != 80 for line in lines) or lines[-1][72] != "T":
        raise ValueError("invalid IGES records")
    sections = {kind: [line for line in lines if line[72] == kind] for kind in "SGDPT"}
    if any(not rows for rows in sections.values()):
        raise ValueError("missing IGES section")
    global_data = iges_tokens("".join(line[:72] for line in sections["G"]))
    if int(global_data[13]) != 2:
        raise ValueError("not millimeters")
    directory = sections["D"]
    if len(directory) % 2:
        raise ValueError("truncated directory")
    parameters = {int(line[73:]): line[:64] for line in sections["P"]}
    counts, points = Counter(), []
    for offset in range(0, len(directory), 2):
        first, second = directory[offset:offset + 2]
        kind = int(first[:8])
        pointer, count = int(first[8:16]), int(second[24:32])
        try:
            values = iges_tokens("".join(parameters[i] for i in range(pointer, pointer + count)))
        except KeyError as exc:
            raise ValueError("missing parameter record") from exc
        if int(values[0]) != kind:
            raise ValueError("directory/parameter type mismatch")
        counts[kind] += 1
        number = lambda x: float(x.replace("D", "E"))
        if kind == 502:
            n = int(values[1])
            if len(values) < 2 + n * 3:
                raise ValueError("truncated vertex list")
            points.extend([[number(v) for v in values[i:i + 3]] for i in range(2, 2 + n * 3, 3)])
        elif kind == 110:
            points.extend([[number(v) for v in values[i:i + 3]] for i in (1, 4)])
        elif kind == 116:
            points.append([number(v) for v in values[1:4]])
    if not points:
        raise ValueError("no point/vertex/line geometry")
    return {"unit": "mm", "counts": dict(counts), "bounds": np.array([np.min(points, axis=0), np.max(points, axis=0)])}


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.session = Session(document_backup_path=self.root / "backup.json")
        self.session.apply("box", {"origin": [0, 0, 0], "length": 10, "width": 10, "height": 10})

    def sketches(self, split=False):
        if split:
            self.session.apply("box", {"new_body": True, "length": 1, "width": 1, "height": 1})
        sk = {"plane": copy.deepcopy(self.session.dag.plane), "points": {"a": [0, 0], "b": [20, 0]},
              "lines": {}, "circles": {}, "constraints": [], "parameters": {}, "_next": 1}
        self.session.apply("sketch", sk)
        self.session.sketch_action("line", {"a": [0, 0], "b": [20, 0], "layer": "LINE"})
        first = self.session.dag.sketch_node_id()
        if split:
            self.session.apply("sketch", sk)
        self.session.sketch_action("circle", {"center": [5, 5], "radius": 2, "layer": "CIRCLE"})
        return first

    def test_mesh_formats(self):
        print(f"READER trimesh={trimesh.__version__}")
        for format in ("stl", "obj", "3mf"):
            with self.subTest(format=format):
                path = self.root / ("cube." + format)
                metadata = export_body(self.session, path, format)
                raw = trimesh.load(path, force="mesh", process=False)
                print(f"FIXTURE {format} raw_vertices={len(raw.vertices)} raw_triangles={len(raw.faces)} writer={metadata['writer']}")
                raw.merge_vertices()
                self.assertEqual(len(raw.split()), 1)
                self.assertTrue(raw.is_watertight)
                self.assertTrue(raw.is_winding_consistent)
                self.assertEqual(raw.euler_number, 2)
                np.testing.assert_allclose(raw.bounds, [[0, 0, 0], [10, 10, 10]], atol=1e-6)
                self.assertAlmostEqual(raw.volume, 1000, delta=1e-6)
                self.assertEqual(metadata["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
                with self.assertRaises(Exception):
                    if format == "stl":
                        trimesh.exchange.stl.load_stl_binary(io.BytesIO(path.read_bytes()[:100]))
                    else:
                        corrupt = b"v x y z\nf 1 2 3\n" if format == "obj" else b"corrupt"
                        trimesh.load(io.BytesIO(corrupt), file_type=format, force="mesh")

    def test_iges(self):
        path = self.root / "cube.igs"
        metadata = export_body(self.session, path, "iges")
        data = read_iges(path.read_bytes())
        print(f"FIXTURE IGES {data['unit']} counts={data['counts']} writer={metadata['writer']}")
        np.testing.assert_allclose(data["bounds"], [[0, 0, 0], [10, 10, 10]], atol=1e-6)
        self.assertEqual(metadata["writer"]["write_mode"], 1)
        with self.assertRaises(ValueError):
            read_iges(path.read_bytes()[:200])

    def test_usdz(self):
        print(f"READER usd-core={version('usd-core')}")
        path = self.root / "cube.usdz"
        export_body(self.session, path, "usdz")
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(len(archive.infolist()), 1)
            for member in archive.infolist():
                self.assertEqual(member.compress_type, zipfile.ZIP_STORED)
                header = path.read_bytes()[member.header_offset:member.header_offset + 30]
                name_length, extra_length = struct.unpack_from("<HH", header, 26)
                self.assertEqual((member.header_offset + 30 + name_length + extra_length) % 64, 0)
        stage = Usd.Stage.Open(str(path))
        self.assertEqual(UsdGeom.GetStageMetersPerUnit(stage), 0.001)
        self.assertEqual(UsdGeom.GetStageUpAxis(stage), "Z")
        meshes = [UsdGeom.Mesh(prim) for prim in stage.Traverse() if prim.IsA(UsdGeom.Mesh)]
        self.assertEqual(len(meshes), 1)
        mesh = meshes[0]
        points = np.array(mesh.GetPointsAttr().Get())
        counts = list(mesh.GetFaceVertexCountsAttr().Get())
        self.assertEqual(points.shape, (8, 3))
        self.assertEqual(counts, [3] * 12)
        faces = np.array(mesh.GetFaceVertexIndicesAttr().Get()).reshape((-1, 3))
        self.assertAlmostEqual(trimesh.Trimesh(points, faces, process=False).volume, 1000, delta=1e-6)
        np.testing.assert_array_equal(np.array(UsdGeom.Xformable(mesh).ComputeLocalToWorldTransform(Usd.TimeCode.Default())), np.eye(4))
        np.testing.assert_allclose(mesh.GetExtentAttr().Get(), [[0, 0, 0], [10, 10, 10]])
        broken = self.root / "broken.usdz"
        broken.write_bytes(path.read_bytes()[:100])
        with self.assertRaises(Exception):
            Usd.Stage.Open(str(broken))

    def assert_dxf(self, path):
        doc = ezdxf.readfile(path)
        self.assertEqual(doc.header["$INSUNITS"], 4)
        lines = list(doc.modelspace().query("LINE"))
        circles = list(doc.modelspace().query("CIRCLE"))
        self.assertEqual(len(lines), 1)
        self.assertEqual(len(circles), 1)
        line, circle = lines[0], circles[0]
        self.assertAlmostEqual((line.dxf.end - line.dxf.start).magnitude, 20)
        self.assertEqual(tuple(circle.dxf.center), (5, 5, 0))
        self.assertEqual(circle.dxf.radius, 2)
        self.assertEqual((line.dxf.layer, circle.dxf.layer), ("LINE", "CIRCLE"))
        print(f"FIXTURE DXF layers={line.dxf.layer},{circle.dxf.layer}")
        with self.assertRaises(Exception):
            ezdxf.read(io.StringIO("0\nSECTION\n2\nENTITIES\n0\nLINE\n10\nnot-a-number\n"))

    def test_design_dxf(self):
        print(f"READER ezdxf={ezdxf.__version__}")
        self.sketches(split=True)
        path = self.root / "design.dxf"
        export_design_dxf(self.session, path)
        self.assert_dxf(path)

    def test_sketch_dxf_and_layers(self):
        nid = self.sketches()
        path = self.root / "sketch.dxf"
        export_sketch_dxf(self.session, path, nid)
        self.assert_dxf(path)
        document = self.session.save_document()
        reopened = Session(document_backup_path=self.root / "other.json")
        reopened.load_document(document)
        self.assertEqual(reopened.save_document(), document)
        self.session.undo()
        self.assertFalse(self.session.dag.current_sketch()["circles"])
        self.session.redo()
        self.assertEqual(self.session.save_document(), document)
        for layer in ("", "bad\nlayer", "bad/layer", None, 3):
            before = self.session.save_document()
            with self.assertRaises(Exception):
                self.session.sketch_action("line", {"a": [0, 0], "b": [2, 2], "layer": layer})
            self.assertEqual(before, self.session.save_document())
        invalid = copy.deepcopy(document)
        node = next(n for n in invalid["history"] if n["op"] == "sketch")
        circle = next(iter(node["params"]["circles"].values()))
        circle["layer"] = "bad\nlayer"
        invalid["integrity"]["digest"] = _document_content_digest(invalid)
        with self.assertRaises(Exception):
            reopened.load_document(invalid)

    def test_read_only_destination_preserves_everything(self):
        nid = self.sketches()
        self.session.save_document_to_backup()
        before = self.session.save_document()
        digest = _document_content_digest(before)
        backup = hashlib.sha256(self.session.document_backup_path.read_bytes()).hexdigest()
        directory = self.root / "readonly"
        directory.mkdir()
        for format in ("stl", "obj", "3mf", "iges", "usdz", "design-dxf", "sketch-dxf"):
            with self.subTest(format=format):
                target = directory / "existing"
                target.write_bytes(b"previous target")
                target_hash = hashlib.sha256(target.read_bytes()).hexdigest()
                directory.chmod(0o555)
                try:
                    with self.assertRaises(OSError):
                        if format == "design-dxf":
                            export_design_dxf(self.session, target)
                        elif format == "sketch-dxf":
                            export_sketch_dxf(self.session, target, nid)
                        else:
                            export_body(self.session, target, format)
                finally:
                    directory.chmod(0o755)
                self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), target_hash)
                self.assertEqual(list(directory.iterdir()), [target])
                self.assertEqual(_document_content_digest(self.session.save_document()), digest)
                self.assertEqual(hashlib.sha256(self.session.document_backup_path.read_bytes()).hexdigest(), backup)

    def test_empty_and_invalid_exports(self):
        empty = Session(document_backup_path=self.root / "empty.json")
        document = empty.save_document()
        document["history"] = []
        document["undo_redo"] = {"version": 1, "undo": [], "redo": []}
        document["integrity"]["digest"] = _document_content_digest(document)
        empty.load_document(document)
        for format in ("stl", "obj", "3mf", "iges", "usdz"):
            with self.subTest(format=format), self.assertRaises(ValueError):
                export_body(empty, self.root / format, format)
        with self.assertRaises(ValueError):
            export_body(self.session, self.root / "bad", "unknown")
        with self.assertRaises(ValueError):
            export_sketch_dxf(empty, self.root / "bad.dxf", "missing")
        export_design_dxf(empty, self.root / "empty.dxf")
        self.assertEqual(len(ezdxf.readfile(self.root / "empty.dxf").modelspace()), 0)
        self.assertFalse((self.root / "bad.dxf").exists())

    def test_successful_exports_are_read_only(self):
        nid = self.sketches()
        self.session.save_document_to_backup()
        before = self.session.save_document()
        snapshot = copy.deepcopy(self.session.mcp_snapshot())
        backup = self.session.document_backup_path.read_bytes()
        for format in ("stl", "obj", "3mf", "iges", "usdz"):
            export_body(self.session, self.root / format, format)
        export_design_dxf(self.session, self.root / "design.dxf")
        export_sketch_dxf(self.session, self.root / "sketch.dxf", nid)
        self.assertEqual(self.session.save_document(), before)
        self.assertEqual(self.session.mcp_snapshot(), snapshot)
        self.assertEqual(self.session.document_backup_path.read_bytes(), backup)


if __name__ == "__main__":
    unittest.main()
