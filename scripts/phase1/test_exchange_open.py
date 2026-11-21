from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import sys
import tempfile
import threading
import unittest
from collections import defaultdict
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

sys.path.insert(0, str(Path(__file__).resolve().parent))

import viewer
from test_step_import_export import _metrics, _read_step_solids


FIXTURES = Path(__file__).resolve().parent / "fixtures" / "legal-import"
FORMATS = {
    "iges-open.igs": "c5878ca6ecdb6764fd994b698d03802725f17d2d99e75f8335774ff44cf39e51",
    "obj-open.obj": "82777bc3b5e0d1a6c2a8134e7486bf0e48d1312f4d3dec80609c5d176a60392b",
    "stl-open.stl": "fa23de20cd400b43da77099a900074409159f55b409e415665a14a7f1223af49",
    "two-entities-dxf-open.dxf": "dc6415dfac245363dbcd4f382578850adb2bc689d16a5d80203d337b9c1daffc",
    "rhino-open.3dm": "d3f90f9b9a9f7635b9ee208b33f6e9f2db0a6ec28ca992f5cc6ce4c01b044f6c",
    "sat-open.sat": "eb294e79fa8238108c9e2d620403232cd79f97046c4e75f75d6f1466bcaa9708",
    "fbx-open.fbx": "db59d0acc55ee782b67efd2228aa052c5bd592c0c0a27b17da15b21c4432c18a",
}
RHINO_MESH_FIXTURE = (
    "rhino-mesh-reject.3dm",
    "9420d9bfe730da9e27914d899f33abcf2fbacbeea0ce0f80c7838a2eb347e270",
)


def truncated(filename, source):
    if filename.endswith(".obj"):
        return source[:source.rfind(b"\nf ")]
    return source[:-80]


class ExchangeOpenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        previous = viewer.SESSION
        cls.addClassCleanup(setattr, viewer, "SESSION", previous)
        viewer.SESSION = viewer.Session(Path(cls.temp.name) / "backup.json")
        cls.server = viewer.ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
        cls.addClassCleanup(cls.server.server_close)
        cls.worker = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.worker.start()
        cls.addClassCleanup(cls.worker.join)
        cls.addClassCleanup(cls.server.shutdown)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    def request(self, path, data=None, content_type="application/json"):
        request = Request(self.url + path, data=data, headers={"Content-Type": content_type})
        try:
            response = urlopen(request, timeout=15)
        except HTTPError as exc:
            response = exc
        with response:
            return response.code, response.read()

    def setUp(self):
        self.request("/api/session/reset", b"{}")

    def check_file(self, filename):
        source = (FIXTURES / filename).read_bytes()
        self.assertEqual(hashlib.sha256(source).hexdigest(), FORMATS[filename])
        path = "/api/exchange/open?" + urlencode({"filename": filename})
        code, data = self.request(path, source, "application/octet-stream")
        payload = json.loads(data)
        self.assertEqual(code, 200, payload.get("error"))
        self.assertEqual(payload["document"]["name"], filename)
        self.assertEqual(payload["document"]["units"], "mm")

        status, good = self.request("/api/document/save", b"{}")
        self.assertEqual(status, 200, good)
        snapshot = self.request("/api/session")
        saved_bytes = viewer.SESSION.document_backup_path.read_bytes()
        self.assertEqual(saved_bytes, good)
        code, data = self.request(path, truncated(filename, source), "application/octet-stream")
        self.assertEqual(code, 400)
        self.assertEqual(json.loads(data)["code"], "invalid_exchange")
        self.assertEqual(self.request("/api/session"), snapshot)
        self.assertEqual(viewer.SESSION.document_backup_path.read_bytes(), good)
        self.assertEqual(self.request("/api/document/import", good)[0], 200)
        self.assertEqual(self.request("/api/document/save", b"{}"), (200, good))
        print(f"ACCEPTANCE {filename}: valid + invalid, source={FORMATS[filename]} "
              f"saved={hashlib.sha256(good).hexdigest()}", flush=True)
        return payload

    def check_solid(self, filename):
        payload = self.check_file(filename)
        expected_exact = Path(filename).suffix in {".igs", ".sat", ".3dm"}
        self.assertIs(viewer.SESSION.dag.body.native_exact, expected_exact)
        code, raw = self.request("/api/session")
        self.assertEqual(code, 200)
        reopened = json.loads(raw)
        for state in (payload, reopened):
            body, = state["bodies"]
            self.assertEqual(body["id"], payload["active_body_id"])
            self.assertIs(body["native_exact"], expected_exact)
        self.assertEqual(payload["backend"], "occt")
        self.assertTrue(payload["manifold"])
        for key, bound in (("min", 0), ("max", 10)):
            for actual in payload["bbox"][key]:
                self.assertAlmostEqual(actual, bound, places=6)
        self.assertAlmostEqual(payload["volume"], 1000, places=6)

    def test_iges(self):
        self.check_solid("iges-open.igs")

    def test_imported_solid_keeps_parameter_hole_body_aspects_and_native_step_replay(self):
        self.check_file("iges-open.igs")
        session = viewer.SESSION
        body_id = session.dag.active_body_id
        self.assertTrue(session.dag.bodies[body_id].native_exact)
        self.assertIn(body_id, session.dag.configuration_aspects()["bodies"])
        session.parameters_action("replace", {"rows": [
            {"name": "HoleDepth", "type": "number", "unit": "mm", "expression": "5"},
        ]})
        session.apply("hole", {
            "origin": [5, 5, 10], "direction": [0, 0, -1],
            "diameter": 2, "depth": "HoleDepth",
        })
        history_ids = list(session.dag.order)
        self.assertTrue(session.dag.bodies[body_id].native_exact)
        oracle = BRepAlgoAPI_Cut(
            BRepPrimAPI_MakeBox(10, 10, 10).Shape(),
            BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(5, 5, 10), gp_Dir(0, 0, -1)), 1, 5).Shape(),
        ).Shape()
        solids = _read_step_solids(session.export_step("active"))
        self.assertEqual(len(solids), 1)
        actual, expected = _metrics(solids[0]), _metrics(oracle)
        self.assertTrue(actual["valid"])
        self.assertAlmostEqual(actual["volume"], expected["volume"], places=6)
        for key in ("bbox", "centroid"):
            for left, right in zip(actual[key], expected[key]):
                self.assertAlmostEqual(left, right, places=6)
        session.undo()
        self.assertEqual(session.dag.active_body_id, body_id)
        self.assertAlmostEqual(session.dag.bodies[body_id].volume(), 1000, places=6)
        session.redo()
        self.assertEqual(session.dag.order, history_ids)
        saved = session.save_document()
        reopened = viewer.Session(Path(self.temp.name) / "reopened.json")
        reopened.load_document(saved)
        self.assertEqual(reopened.dag.active_body_id, body_id)
        self.assertEqual(reopened.dag.order, history_ids)
        self.assertTrue(reopened.dag.bodies[body_id].native_exact)
        self.assertAlmostEqual(reopened.dag.bodies[body_id].volume(), expected["volume"], places=6)
        with self.assertRaises(viewer.DocumentError):
            session.open_exchange("empty.igs", b"")
        self.assertEqual(session.save_document(), saved)

    def test_obj(self):
        self.check_solid("obj-open.obj")

    def test_stl(self):
        self.check_solid("stl-open.stl")

    @unittest.skipUnless(importlib.util.find_spec("rhino3dm"), "optional rhino3dm reader")
    def test_rhino(self):
        self.check_solid("rhino-open.3dm")

    def test_rhino_mesh_fixture_http_rejection_preserves_document_history_backup_and_selection(self):
        import rhino3dm

        filename, expected_hash = RHINO_MESH_FIXTURE
        source = (FIXTURES / filename).read_bytes()
        self.assertEqual(hashlib.sha256(source).hexdigest(), expected_hash)
        model = rhino3dm.File3dm.FromByteArray(source)
        self.assertEqual(len(model.Objects), 1)
        mesh = model.Objects[0].Geometry
        self.assertIsInstance(mesh, rhino3dm.Mesh)
        self.assertTrue(mesh.IsValid and mesh.IsClosed)
        self.assertEqual(model.Settings.ModelUnitSystem, rhino3dm.UnitSystem.Millimeters)
        self.check_solid("iges-open.igs")
        code, raw = self.request("/api/session/select", json.dumps({"kind": "face", "id": 0}).encode())
        self.assertEqual(code, 200, raw)
        selected = json.loads(raw)["selection"]
        self.assertEqual(selected["kind"], "face")
        self.assertEqual(selected["id"], 0)
        before = self.request("/api/session")
        document = self.request("/api/document")
        history = list(viewer.SESSION.dag.order)
        backup = viewer.SESSION.document_backup_path.read_bytes()
        code, raw = self.request(
            "/api/exchange/open?" + urlencode({"filename": filename}), source, "application/octet-stream",
        )
        self.assertEqual(code, 400, raw)
        error = json.loads(raw)
        self.assertEqual(error["code"], "invalid_exchange")
        self.assertIn("closed manifold B-Rep", error["error"])
        self.assertEqual(self.request("/api/session"), before)
        self.assertEqual(self.request("/api/document"), document)
        self.assertEqual(viewer.SESSION.dag.order, history)
        self.assertEqual(viewer.SESSION.document_backup_path.read_bytes(), backup)
        self.assertEqual(viewer.SESSION.payload()["selection"], selected)

    @unittest.skipUnless(importlib.util.find_spec("ezdxf"), "optional ezdxf SAT reader")
    def test_sat(self):
        self.check_solid("sat-open.sat")

    @unittest.skipUnless(os.environ.get("CAD_WORKBENCH_ASSIMP"), "optional Assimp executable")
    def test_fbx(self):
        self.check_solid("fbx-open.fbx")

    def test_dxf(self):
        payload = self.check_file("two-entities-dxf-open.dxf")
        self.assertFalse(payload["bodies"])
        sketch = payload["sketch"]
        self.assertEqual(set(sketch["source_layers"].values()), {"SEGMENT", "BORE"})
        (line_id, points), = sketch["lines"].items()
        (circle_id, circle), = sketch["circles"].items()
        self.assertEqual(sketch["source_layers"][line_id], "SEGMENT")
        self.assertEqual(sketch["source_layers"][circle_id], "BORE")
        self.assertEqual([sketch["points"][key] for key in points], [[0, 0], [20, 0]])
        self.assertEqual(sketch["points"][circle["center"]], [5, 5])
        self.assertEqual(circle["r"], 2)

    @unittest.skipUnless(os.environ.get("CHECK_INDEPENDENT_READERS"), "opt in to fixture reader checks")
    def test_independent_readers(self):
        import ezdxf
        import trimesh

        for name in ("obj-open.obj", "stl-open.stl"):
            with self.subTest(name=name):
                mesh = trimesh.load_mesh(FIXTURES / name)
                mesh.merge_vertices()
                self.assertTrue(mesh.is_watertight and mesh.is_winding_consistent)
                neighbors = defaultdict(set)
                for left, right in mesh.face_adjacency:
                    neighbors[left].add(right)
                    neighbors[right].add(left)
                seen, pending = set(), [0]
                while pending:
                    face = pending.pop()
                    if face not in seen:
                        seen.add(face)
                        pending.extend(neighbors[face] - seen)
                self.assertEqual(len(seen), len(mesh.faces))
                self.assertEqual(mesh.euler_number, 2)
                self.assertEqual(mesh.bounds.tolist(), [[0.0] * 3, [10.0] * 3])
                self.assertAlmostEqual(mesh.volume, 1000)
                print(f"INDEPENDENT trimesh {trimesh.__version__}: {name}, "
                      f"{len(mesh.vertices)} welded vertices, {len(mesh.faces)} triangles")

        drawing = ezdxf.readfile(FIXTURES / "two-entities-dxf-open.dxf")
        self.assertEqual(drawing.units, 4)
        line, circle = drawing.modelspace()
        self.assertEqual((line.dxftype(), line.dxf.layer), ("LINE", "SEGMENT"))
        self.assertEqual(tuple(line.dxf.start), (0, 0, 0))
        self.assertEqual(tuple(line.dxf.end), (20, 0, 0))
        self.assertEqual((circle.dxftype(), circle.dxf.layer), ("CIRCLE", "BORE"))
        self.assertEqual(tuple(circle.dxf.center), (5, 5, 0))
        self.assertEqual(circle.dxf.radius, 2)
        print(f"INDEPENDENT ezdxf {ezdxf.__version__}: AC1015 LINE+CIRCLE, units=mm")

        # Fixture-specific, non-OCCT IGES 5.3 record inspection (not a full CAD reader).
        parameters = defaultdict(str)
        for line in (FIXTURES / "iges-open.igs").read_text(encoding="ascii").splitlines():
            if line[72:73] == "P":
                parameters[int(line[64:72])] += line[:64].rstrip()
        vertex_list, = [record for record in parameters.values() if record.startswith("502,")]
        count, *coordinates = map(float, vertex_list.rstrip(";").split(",")[1:])
        self.assertEqual(count, 8)
        self.assertEqual(set(zip(*[iter(coordinates)] * 3)), {
            (x, y, z) for x in (0, 10) for y in (0, 10) for z in (0, 10)
        })
        self.assertEqual(sum(record.startswith("186,") for record in parameters.values()), 1)
        self.assertEqual(sum(record.startswith("510,") for record in parameters.values()), 6)
        print("INDEPENDENT fixture-only IGES record inspection v1: 1 solid, 6 faces, 8 cube vertices")

        fbx = (FIXTURES / "fbx-open.fbx").read_text(encoding="ascii")
        points = [
            float(value) for value in re.search(r"\bVertices: \*24\s*\{\s*a: ([^\n]+)", fbx)[1].split(",")
        ]
        indices = [
            int(value) for value in re.search(r"\bPolygonVertexIndex: \*36\s*\{\s*a: ([^\n]+)", fbx)[1].split(",")
        ]
        self.assertEqual(len(points), 24)
        self.assertEqual(len(indices), 36)
        self.assertEqual(sum(i < 0 for i in indices), 12)
        self.assertEqual(set(zip(points[::3], points[1::3], points[2::3])), {
            (x, y, z) for x in (0, 10) for y in (0, 10) for z in (0, 10)
        })
        self.assertIn('P: "UnitScaleFactor", "double", "Number", "", 0.1', fbx)
        print("INDEPENDENT fixture-only FBX record inspection v1: 8 control points, 12 triangles, mm")


if __name__ == "__main__":
    unittest.main()
