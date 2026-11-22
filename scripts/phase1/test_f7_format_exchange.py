"""Format ledger acceptance with independent mesh and drawing readers."""

import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import ezdxf
from ezdxf.acis.api import load, mesh_from_body
from ezdxf.acis.sat import parse_header

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viewer


FIXTURES = Path(__file__).resolve().parent / "fixtures/legal-import"
FIXTURE_SHA256 = "9b02faead44bfa47fab0036f6fd52559b83f778c5a50dc3764f4105deb4aa93a"


def digest(source):
    return hashlib.sha256(source).hexdigest()


requires_dwg = unittest.skipUnless(
    os.environ.get("CAD_WORKBENCH_ODAFC") and os.environ.get("LIBREDWG_DWGREAD"),
    "DWG acceptance requires CAD_WORKBENCH_ODAFC and LIBREDWG_DWGREAD absolute executable paths",
)


class F7FormatExchangeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        previous = viewer.SESSION
        cls.addClassCleanup(setattr, viewer, "SESSION", previous)
        viewer.SESSION = viewer.Session(Path(cls.temp.name) / "backup.json")
        cls.server = viewer.ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
        cls.addClassCleanup(cls.server.server_close)
        worker = threading.Thread(target=cls.server.serve_forever, daemon=True)
        worker.start()
        cls.addClassCleanup(worker.join)
        cls.addClassCleanup(cls.server.shutdown)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    def request(self, path, data=None, content_type="application/json"):
        if isinstance(data, dict):
            data = json.dumps(data).encode()
        request = Request(self.url + path, data=data, headers={"Content-Type": content_type})
        try:
            response = urlopen(request, timeout=15)
        except HTTPError as exc:
            response = exc
        with response:
            return response.code, response.read()

    def setUp(self):
        self.assertEqual(self.request("/api/session/reset", {})[0], 200)

    def open_dwg(self, source):
        return self.request("/api/exchange/open?filename=autocad_dwg-open.dwg", source,
                            "application/octet-stream")

    def read_dwg(self, source):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "drawing.dwg"
            output = Path(directory) / "drawing.json"
            path.write_bytes(source)
            result = subprocess.run(
                [os.environ["LIBREDWG_DWGREAD"], "-O", "JSON", "-o", str(output), str(path)],
                capture_output=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            data = json.loads(output.read_bytes())
        self.assertEqual(data["HEADER"]["INSUNITS"], 4)
        objects = data["OBJECTS"]
        layers = {o["handle"][-1]: o["name"] for o in objects if o.get("object") == "LAYER"}
        entities = [o for o in objects if "entity" in o and o["entity"] not in {"BLOCK", "ENDBLK"}]
        self.assertEqual(len(entities), 2)
        self.assertTrue(all(o["entmode"] == 2 for o in entities))
        self.assertCountEqual([o["entity"] for o in entities], ["LINE", "CIRCLE"])
        line, = [o for o in entities if o["entity"] == "LINE"]
        circle, = [o for o in entities if o["entity"] == "CIRCLE"]
        self.assertEqual(line["start"], [0, 0, 0])
        self.assertEqual(line["end"], [20, 0, 0])
        self.assertEqual(math.dist(line["start"], line["end"]), 20)
        self.assertEqual(circle["center"], [5, 5, 0])
        self.assertEqual(circle["radius"], 2)
        return line, circle, [layers[o["layer"][-1]] for o in (line, circle)]

    def snapshot(self):
        return (self.request("/api/session"), self.request("/api/document"),
                list(viewer.SESSION.dag.order), viewer.SESSION.payload()["selection"],
                digest(viewer.SESSION.document_backup_path.read_bytes()))

    def save(self):
        status, source = self.request("/api/document/save", {})
        self.assertEqual(status, 200, source)
        self.assertEqual(source, viewer.SESSION.document_backup_path.read_bytes())

    @requires_dwg
    def test_cmd_f7_format_open_autocad_dwg(self):
        source = (FIXTURES / "autocad_dwg-open.dwg").read_bytes()
        self.assertEqual(digest(source), FIXTURE_SHA256)
        line, circle, layers = self.read_dwg(source)
        self.assertEqual(layers, ["LINE", "CIRCLE"])
        status, raw = self.open_dwg(source)
        self.assertEqual(status, 200, raw)
        payload = json.loads(raw)
        self.assertEqual(payload["document"]["units"], "mm")
        sketch = payload["sketch"]
        (line_id, ends), = sketch["lines"].items()
        (circle_id, opened_circle), = sketch["circles"].items()
        self.assertEqual([sketch["points"][p] for p in ends], [line["start"][:2], line["end"][:2]])
        self.assertEqual(sketch["points"][opened_circle["center"]], circle["center"][:2])
        self.assertEqual(opened_circle["r"], circle["radius"])
        self.assertEqual([sketch["source_layers"][p] for p in (line_id, circle_id)], layers)
        self.assertEqual(self.request("/api/session/apply", {"op": "box"})[0], 200)
        status, raw = self.request("/api/session/select", {"kind": "face", "id": 0})
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw)["selection"], {"kind": "face", "id": 0})
        self.save()
        before = self.snapshot()
        corrupted = bytearray(source)
        start, end = len(source) // 4, 3 * len(source) // 4
        corrupted[start:end] = bytes(b ^ 0xff for b in corrupted[start:end])
        for invalid in (source[:len(source) // 2], bytes(corrupted), b""):
            with self.subTest(size=len(invalid)):
                status, raw = self.open_dwg(invalid)
                self.assertTrue(400 <= status < 500, raw)
                self.assertEqual(json.loads(raw)["code"], "invalid_exchange")
                self.assertEqual(self.snapshot(), before)

    @requires_dwg
    def test_cmd_f7_format_export_autocad_dwg(self):
        source = (FIXTURES / "autocad_dwg-open.dwg").read_bytes()
        self.assertEqual(digest(source), FIXTURE_SHA256)
        status, raw = self.open_dwg(source)
        self.assertEqual(status, 200, raw)
        self.save()
        before = self.snapshot()
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "export.dwg"
            status, raw = self.request("/api/export", {"format": "dwg", "path": str(target)})
            self.assertEqual(status, 200, raw)
            self.assertEqual(json.loads(raw)["format"], "dwg")
            _, _, layers = self.read_dwg(target.read_bytes())
            self.assertEqual(layers, ["LINE", "CIRCLE"])
            self.assertEqual(self.snapshot(), before)
            original_hash = digest(target.read_bytes())
            listing = sorted(Path(directory).iterdir())
            Path(directory).chmod(0o555)
            try:
                status, raw = self.request("/api/export", {"format": "dwg", "path": str(target)})
                self.assertEqual(status, 400, raw)
                self.assertEqual(json.loads(raw)["code"], "export_failed")
                self.assertEqual(digest(target.read_bytes()), original_hash)
                self.assertEqual(sorted(Path(directory).iterdir()), listing)
                self.assertEqual(self.snapshot(), before)
            finally:
                Path(directory).chmod(0o755)

    @unittest.skipUnless(os.environ.get("CAD_WORKBENCH_ASSIMP"),
                         "FBX acceptance requires CAD_WORKBENCH_ASSIMP executable path")
    def test_cmd_f7_format_export_fbx(self):
        empty = viewer.SESSION.save_document()
        empty["history"] = []
        empty["undo_redo"] = {"version": 1, "undo": [], "redo": []}
        empty["integrity"]["digest"] = viewer._document_content_digest(empty)
        self.assertEqual(self.request("/api/document/import", empty)[0], 200)
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "empty.fbx"
            status, raw = self.request("/api/export", {"format": "fbx", "path": str(target)})
            self.assertEqual(status, 400, raw)
            self.assertEqual(json.loads(raw)["code"], "export_failed")
            self.assertEqual(list(Path(directory).iterdir()), [])
        status, raw = self.request("/api/session/apply", {"op": "box", "args": {
            "origin": [0, 0, 0], "length": 10, "width": 10, "height": 10,
        }})
        self.assertEqual(status, 200, raw)
        bbox = json.loads(raw)["bbox"]
        self.assertEqual(bbox["min"], [0, 0, 0])
        self.assertEqual(bbox["max"], [10, 10, 10])
        self.save()
        before = self.snapshot()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "cube.fbx"
            output = root / "cube.json"
            status, raw = self.request("/api/export", {"format": "fbx", "path": str(target)})
            self.assertEqual(status, 200, raw)
            self.assertEqual(json.loads(raw)["format"], "fbx")
            source = target.read_bytes()
            self.assertRegex(source.decode("ascii"), r"FBXVersion:\s*7400\b")
            units = re.findall(r'P:\s*"UnitScaleFactor"[^\n]*,\s*([0-9.eE+-]+)', source.decode("ascii"))
            self.assertEqual(units, ["0.1"])
            scale_mm = float(units[0]) * 10
            reader = os.environ["CAD_WORKBENCH_ASSIMP"]
            result = subprocess.run(
                [reader, "export", str(target), str(output), "-fassjson"],
                capture_output=True, timeout=10,
                env=viewer.SESSION.dag.safe._assimp_environment(reader),
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            scene = json.loads(output.read_bytes())
            identity = [1 if i % 5 == 0 else 0 for i in range(16)]
            root_node = scene["rootnode"]
            self.assertEqual(root_node["transformation"], identity)
            self.assertFalse(root_node.get("meshes"))
            self.assertEqual(len(root_node["children"]), 1)
            node, = root_node["children"]
            self.assertEqual(node["transformation"], identity)
            self.assertFalse(node.get("children"))
            self.assertEqual(node["meshes"], [0])
            self.assertEqual(len(scene["meshes"]), 1)
            mesh, = scene["meshes"]
            vertices = [tuple(v * scale_mm for v in mesh["vertices"][i:i + 3])
                        for i in range(0, len(mesh["vertices"]), 3)]
            faces = mesh["faces"]
            counts = f"raw Assimp vertices={len(vertices)}, faces={len(faces)}"
            unique = set(vertices)
            self.assertEqual(len(unique), 8, counts)
            self.assertEqual(unique, {(x, y, z) for x in (0, 10) for y in (0, 10) for z in (0, 10)}, counts)
            self.assertEqual(len(faces), 12, counts)
            determinants = []
            for face in faces:
                self.assertEqual(len(face), 3, counts)
                self.assertTrue(all(0 <= i < len(vertices) for i in face), counts)
                a, b, c = [vertices[i] for i in face]
                u, v = [[p[i] - a[i] for i in range(3)] for p in (b, c)]
                normal = (u[1]*v[2] - u[2]*v[1], u[2]*v[0] - u[0]*v[2], u[0]*v[1] - u[1]*v[0])
                self.assertGreater(sum(normal[i] * (a[i] - 5) for i in range(3)), 0, counts)
                determinants.append(a[0]*(b[1]*c[2] - b[2]*c[1])
                                    + a[1]*(b[2]*c[0] - b[0]*c[2])
                                    + a[2]*(b[0]*c[1] - b[1]*c[0]))
            self.assertEqual(math.fsum(determinants) / 6, 1000, counts)
            self.assertEqual(self.snapshot(), before)
            old_hash = digest(source)
            listing = sorted(root.iterdir())
            root.chmod(0o555)
            try:
                status, raw = self.request("/api/export", {"format": "fbx", "path": str(target)})
                self.assertEqual(status, 400, raw)
                self.assertEqual(json.loads(raw)["code"], "export_failed")
                self.assertEqual(digest(target.read_bytes()), old_hash)
                self.assertEqual(sorted(root.iterdir()), listing)
                self.assertEqual(self.snapshot(), before)
            finally:
                root.chmod(0o755)
            status, raw = self.request("/api/exchange/open?filename=cube.fbx", source,
                                       "application/octet-stream")
            self.assertEqual(status, 200, raw)
            reopened = json.loads(raw)
            self.assertEqual(reopened["document"]["units"], "mm")
            self.assertEqual(reopened["bbox"]["min"], [0, 0, 0])
            self.assertEqual(reopened["bbox"]["max"], [10, 10, 10])

    def test_cmd_f7_format_export_sat(self):
        print(f"READER ezdxf={ezdxf.__version__}", flush=True)
        empty = viewer.SESSION.save_document()
        empty["history"] = []
        empty["undo_redo"] = {"version": 1, "undo": [], "redo": []}
        empty["integrity"]["digest"] = viewer._document_content_digest(empty)
        self.assertEqual(self.request("/api/document/import", empty)[0], 200)
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "empty.sat"
            status, raw = self.request("/api/export", {"format": "sat", "path": str(target)})
            self.assertEqual(status, 400, raw)
            self.assertEqual(json.loads(raw)["code"], "export_failed")
            self.assertEqual(list(Path(directory).iterdir()), [])
        status, raw = self.request("/api/session/apply", {"op": "box", "args": {
            "origin": [0, 0, 0], "length": 10, "width": 10, "height": 10,
        }})
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw)["bbox"]["min"], [0, 0, 0])
        self.assertEqual(json.loads(raw)["bbox"]["max"], [10, 10, 10])
        self.save()
        before = self.snapshot()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "cube.sat"
            status, raw = self.request("/api/export", {"format": "sat", "path": str(target)})
            self.assertEqual(status, 200, raw)
            self.assertEqual(json.loads(raw)["format"], "sat")
            source = target.read_bytes()
            lines = source.decode("ascii").splitlines()
            header, _ = parse_header(lines)
            self.assertEqual(header.version, 700)
            self.assertEqual(header.units_in_mm, 1)
            bodies = load(lines)
            self.assertEqual(len(bodies), 1)
            body, = bodies
            self.assertEqual(len(body.lumps()), 1)
            lump, = body.lumps()
            self.assertEqual(len(lump.shells()), 1)
            shell, = lump.shells()
            self.assertTrue(shell.subshell.is_none and shell.wire.is_none)
            faces = list(shell.faces())
            self.assertEqual(len(faces), 6)
            edges, vertices = {}, {}
            for face in faces:
                self.assertEqual(face.surface.type, "plane-surface")
                self.assertEqual(len(face.loops()), 1)
                loop, = face.loops()
                self.assertEqual(len(loop.coedges()), 4)
                for coedge in loop.coedges():
                    edge = coedge.edge
                    self.assertEqual(edge.curve.type, "straight-curve")
                    self.assertIs(coedge.partner_coedge.partner_coedge, coedge)
                    edges[id(edge)] = edge
                    for vertex in (edge.start_vertex, edge.end_vertex):
                        vertices[id(vertex)] = tuple(vertex.point.location)
            self.assertEqual(len(edges), 12)
            self.assertEqual(len(vertices), 8)
            corners = {(x, y, z) for x in (0, 10) for y in (0, 10) for z in (0, 10)}
            self.assertEqual(set(vertices.values()), corners)
            meshes = list(mesh_from_body(body))
            self.assertEqual(len(meshes), 1)
            mesh, = meshes
            self.assertEqual(len(mesh.faces), 6)
            self.assertEqual(set(map(tuple, mesh.vertices)), corners)
            self.assertEqual([min(v[i] for v in mesh.vertices) for i in range(3)], [0, 0, 0])
            self.assertEqual([max(v[i] for v in mesh.vertices) for i in range(3)], [10, 10, 10])
            determinants = []
            for face in mesh.faces:
                self.assertEqual(len(face), 4)
                a = mesh.vertices[face[0]]
                for index in range(1, len(face) - 1):
                    b, c = [mesh.vertices[face[i]] for i in (index, index + 1)]
                    determinants.append(a.dot(b.cross(c)))
            self.assertEqual(math.fsum(determinants) / 6, 1000)
            self.assertEqual(self.snapshot(), before)
            old_hash = digest(source)
            listing = sorted(root.iterdir())
            root.chmod(0o555)
            try:
                status, raw = self.request("/api/export", {"format": "sat", "path": str(target)})
                self.assertEqual(status, 400, raw)
                self.assertEqual(json.loads(raw)["code"], "export_failed")
                self.assertEqual(digest(target.read_bytes()), old_hash)
                self.assertEqual(sorted(root.iterdir()), listing)
                self.assertEqual(self.snapshot(), before)
            finally:
                root.chmod(0o755)
            status, raw = self.request("/api/exchange/open?filename=cube.sat", source,
                                       "application/octet-stream")
            self.assertEqual(status, 200, raw)
            reopened = json.loads(raw)
            self.assertEqual(reopened["document"]["units"], "mm")
            self.assertEqual(reopened["bbox"]["min"], [0, 0, 0])
            self.assertEqual(reopened["bbox"]["max"], [10, 10, 10])
            self.assertTrue(reopened["bodies"][0]["native_exact"])
            self.assertAlmostEqual(reopened["volume"], 1000, places=6)
            self.assertEqual(self.request("/api/session/apply", {"op": "cylinder"})[0], 200)
            self.save()
            before = self.snapshot()
            rejected = root / "cylinder.sat"
            status, raw = self.request("/api/export", {"format": "sat", "path": str(rejected)})
            self.assertEqual(status, 400, raw)
            self.assertEqual(json.loads(raw)["code"], "export_failed")
            self.assertIn("planar faces with straight edges", json.loads(raw)["error"])
            self.assertFalse(rejected.exists())
            self.assertEqual(sorted(root.iterdir()), listing)
            self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
