"""Format ledger acceptance with independent mesh and drawing readers."""

import hashlib
import io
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
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

import ezdxf
import numpy as np
import ufbx
from cq_acis import FaceEntity, convert_model_occt, parse_sat_model
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from ezdxf.acis.api import load, mesh_from_body
from ezdxf.acis.sat import parse_header

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viewer


FIXTURES = Path(__file__).resolve().parent / "fixtures/legal-import"
FIXTURE_SHA256 = "9b02faead44bfa47fab0036f6fd52559b83f778c5a50dc3764f4105deb4aa93a"


def digest(source):
    return hashlib.sha256(source).hexdigest()


requires_oda = unittest.skipUnless(
    os.environ.get("CAD_WORKBENCH_ODAFC"),
    "Optional independent/opt-in ODA checks require CAD_WORKBENCH_ODAFC",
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

    def test_owner_step_import_accepts_multiple_solids_as_a_canonical_compound(self):
        safe = viewer.SESSION.dag.safe
        first = safe.box((0, 0, 0), 2, 2, 2)
        second = safe.box((5, 0, 0), 3, 3, 3)
        step = safe.export_step_bytes([first, second])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "two-solids.step"
            path.write_bytes(step)
            imported = safe.import_step(path)
        self.assertAlmostEqual(imported.volume(), first.volume() + second.volume(), places=8)

    def test_owner_export_fmt_default_path_and_nested_metadata(self):
        with patch.object(viewer._exchange, "export_step", return_value={"format": "step", "body_count": 1}) as export:
            status, raw = self.request("/api/export", {"fmt": "step", "roundtrip": False})
        self.assertEqual(status, 200, raw)
        result = json.loads(raw)
        self.assertEqual(result["export"]["format"], "step")
        self.assertEqual(result["export"]["body_count"], 1)
        self.assertEqual(result["path"], str(viewer.DEFAULT_STEP_PATH))
        self.assertEqual(export.call_args.args[2], "active")
        self.assertEqual(export.call_args.args[1], viewer.DEFAULT_STEP_PATH)

    def test_server_step_export_preserves_destination_when_roundtrip_validation_rejects(self):
        safe = viewer.SESSION.dag.safe
        status, raw = self.request("/api/session/apply", {"op": "box", "args": {
            "origin": [0, 0, 0], "length": 10, "width": 10, "height": 10,
        }})
        self.assertEqual(status, 200, raw)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            existing = root / "existing.step"
            existing.write_bytes(b"prior destination bytes")
            absent = root / "absent.step"
            response_boundaries = []
            original_json = viewer.Handler._json

            def capture_response_boundary(handler, status, payload):
                if status == 400 and payload.get("code") == "export_failed":
                    response_boundaries.append(sorted(path.name for path in root.iterdir()))
                return original_json(handler, status, payload)

            with patch.object(viewer.Handler, "_json", capture_response_boundary):
                with patch.object(safe, "import_step", side_effect=ValueError("controlled validator rejection")) as validator:
                    for target in (existing, absent):
                        with self.subTest(target=target.name):
                            status, raw = self.request("/api/export", {"format": "step", "path": str(target)})
                            self.assertEqual(status, 400, raw)
                            self.assertEqual(json.loads(raw)["code"], "export_failed")
                            self.assertIn("controlled validator rejection", json.loads(raw)["error"])
                            self.assertEqual(len(validator.call_args_list), 1 if target == existing else 2)
                            self.assertNotEqual(Path(validator.call_args.args[0]), target)
                            self.assertEqual(Path(validator.call_args.args[0]).parent, root)
                            self.assertEqual(existing.read_bytes(), b"prior destination bytes")
                            self.assertFalse(absent.exists())
                            self.assertEqual(sorted(path.name for path in root.iterdir()), ["existing.step"])
                self.assertEqual(response_boundaries, [["existing.step"]] * 2)

                response_boundaries.clear()
                mismatch = SimpleNamespace(volume=lambda: 0.0)
                with patch.object(safe, "import_step", return_value=mismatch) as validator:
                    for target in (existing, absent):
                        with self.subTest(mismatch_target=target.name):
                            status, raw = self.request("/api/export", {"format": "step", "path": str(target)})
                            self.assertEqual(status, 400, raw)
                            error = json.loads(raw)
                            self.assertEqual(error["code"], "export_failed")
                            self.assertIn("STEP round-trip validation failed", error["error"])
                            self.assertNotEqual(Path(validator.call_args.args[0]), target)
                            self.assertEqual(existing.read_bytes(), b"prior destination bytes")
                            self.assertFalse(absent.exists())
                            self.assertEqual(sorted(path.name for path in root.iterdir()), ["existing.step"])
                self.assertEqual(response_boundaries, [["existing.step"]] * 2)

            valid = root / "valid.step"
            status, raw = self.request("/api/export", {"format": "step", "path": str(valid)})
            self.assertEqual(status, 200, raw)
            result = json.loads(raw)
            self.assertTrue(valid.is_file())
            self.assertTrue(result["roundtrip_ok"], result)
            self.assertEqual(result["path"], str(valid))
            self.assertEqual(result["export"]["path"], str(valid))

            overwrite = root / "overwrite.step"
            overwrite.write_bytes(b"replace on valid round-trip")
            status, raw = self.request("/api/export", {"format": "step", "path": str(overwrite)})
            self.assertEqual(status, 200, raw)
            result = json.loads(raw)
            self.assertTrue(result["roundtrip_ok"], result)
            self.assertNotEqual(overwrite.read_bytes(), b"replace on valid round-trip")
            self.assertEqual(result["path"], str(overwrite))

    def test_safe_owner_export_adapters_preserve_destinations_on_write_and_validation_failure(self):
        safe = viewer.SESSION.dag.safe
        body = safe.box((0.0, 0.0, 0.0), 10.0, 10.0, 10.0)
        exchange = viewer._exchange
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            before_saved = viewer.SESSION.save_document_to_backup()
            before_document = viewer.SESSION.document_signature()
            for suffix, writer in (("step", safe.export_step), ("stl", safe.export_stl)):
                destination = root / f"existing.{suffix}"
                destination.write_bytes(b"existing destination")
                with self.subTest(format=suffix), patch.object(
                    exchange, "atomic_write_bytes", side_effect=OSError("injected write failure")
                ):
                    with self.assertRaises(OSError):
                        writer(body, destination)
                    self.assertEqual(destination.read_bytes(), b"existing destination")

            destination = root / "roundtrip.step"
            destination.write_bytes(b"existing destination")
            invalid_body = safe.box((0.0, 0.0, 0.0), 1.0, 1.0, 1.0)
            with patch.object(safe, "import_step", return_value=invalid_body):
                with self.assertRaises(safe.KernelAssertError):
                    safe.export_roundtrip(body, "step", destination)
            self.assertEqual(destination.read_bytes(), b"existing destination")
            self.assertEqual(viewer.SESSION.document_signature(), before_document)
            self.assertEqual(viewer.SESSION.save_document_to_backup(), before_saved)

    def open_dwg(self, source):
        return self.request("/api/exchange/open?filename=autocad_dwg-open.dwg", source,
                            "application/octet-stream")

    def read_dwg(self, source):
        with tempfile.TemporaryDirectory() as directory:
            incoming, outgoing = Path(directory) / "input", Path(directory) / "output"
            incoming.mkdir()
            outgoing.mkdir()
            path = incoming / "drawing.dwg"
            path.write_bytes(source)
            converter = Path(os.environ["CAD_WORKBENCH_ODAFC"])
            self.assertTrue(converter.is_absolute())
            result = subprocess.run(
                [str(converter), str(incoming), str(outgoing), "ACAD2018", "DXF", "0", "0", "*.dwg"],
                capture_output=True, timeout=10, env=dict(os.environ, LD_LIBRARY_PATH=str(converter.parent)),
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            document = ezdxf.readfile(outgoing / "drawing.dxf")
        self.assertEqual(document.header["$INSUNITS"], 4)
        entities = list(document.modelspace())
        self.assertEqual(len(entities), 2)
        self.assertCountEqual([o.dxftype() for o in entities], ["LINE", "CIRCLE"])
        line_entity, = [o for o in entities if o.dxftype() == "LINE"]
        circle_entity, = [o for o in entities if o.dxftype() == "CIRCLE"]
        line = {"start": list(line_entity.dxf.start), "end": list(line_entity.dxf.end)}
        circle = {"center": list(circle_entity.dxf.center), "radius": circle_entity.dxf.radius}
        self.assertEqual(line["start"], [0, 0, 0])
        self.assertEqual(line["end"], [20, 0, 0])
        self.assertEqual(math.dist(line["start"], line["end"]), 20)
        self.assertEqual(circle["center"], [5, 5, 0])
        self.assertEqual(circle["radius"], 2)
        layers = [o.dxf.layer for o in (line_entity, circle_entity)]
        self.assertEqual(layers, ["LINE", "CIRCLE"])
        return line, circle, layers

    def snapshot(self):
        return (self.request("/api/session"), self.request("/api/document"),
                list(viewer.SESSION.dag.order), viewer.SESSION.payload()["selection"],
                digest(viewer.SESSION.document_backup_path.read_bytes()))

    def save(self):
        status, source = self.request("/api/document/save", {})
        self.assertEqual(status, 200, source)
        self.assertEqual(source, viewer.SESSION.document_backup_path.read_bytes())

    def api(self, path, data):
        status, raw = self.request(path, data)
        payload = json.loads(raw)
        self.assertEqual(status, 200, payload.get("error"))
        return payload

    def catalog_reject(self, data, message):
        session = viewer.SESSION
        before = session.document_signature()
        self.assertTrue({"geometry", "topology", "parameters", "hierarchy", "selection"} <= before.keys())
        saved = digest(session.document_backup_path.read_bytes())
        components = set(session.components)
        status, raw = self.request("/api/assembly", data)
        self.assertEqual(status, 400, raw)
        self.assertIn(message, json.loads(raw)["error"])
        self.assertEqual(session.document_signature(), before)
        self.assertEqual(set(session.components), components)
        self.assertEqual(digest(session.document_backup_path.read_bytes()), saved)

    def assert_catalog_provenance(self):
        provenance = json.loads((FIXTURES / "PROVENANCE-F7.json").read_bytes())
        root = Path(viewer.__file__).resolve().parents[2]
        for registered in viewer._catalog.REGISTRY.values():
            path = registered["path"]
            recorded = provenance["catalogs"][str(path.relative_to(root))]
            self.assertEqual(digest(path.read_bytes()), registered["sha256"])
            self.assertEqual(registered["sha256"], recorded["sha256"])
            self.assertEqual(registered["version"], recorded["version"])

    def assert_catalog_roundtrip(self):
        document, _ = viewer.SESSION._document_bytes()
        restored = viewer.Session()
        restored.load_document(document)
        self.assertEqual(restored.components, viewer.SESSION.components)
        self.assertEqual(restored.assembly.definition(), viewer.SESSION.assembly.definition())
        for ident, body in viewer.SESSION.component_bodies.items():
            self.assertEqual(restored.component_bodies[ident].bounding_box(), body.bounding_box())

    def test_cmd_f7_insert_fastener_iso4017_m6x20(self):
        self.assert_catalog_provenance()
        catalog = json.loads(viewer._catalog.REGISTRY["iso4017-dimensions"]["path"].read_bytes())
        self.assertIn("not a supplier catalog", catalog["label"])
        dimensions = catalog["entries"]["ISO-4017-M6x20"]["dimensions"]
        self.assertEqual({key: row["value"] for key, row in dimensions.items()},
                         {"d": 6, "P": 1, "s": 10, "k": 4, "e_min": 11.05, "l": 20})
        for dimension in dimensions.values():
            self.assertIn(catalog["source_url"], dimension["citation"])
            self.assertIn("ISO 4017:2022 Table 1", dimension["citation"])
        self.api("/api/session/apply", {"op": "box", "args": {
            "origin": [0, 0, 0], "length": 30, "width": 30, "height": 25,
        }})
        self.api("/api/session/apply", {"op": "hole", "args": {
            "origin": [5, 5, 25], "direction": [0, 0, -1], "diameter": 6.4, "depth": 25,
        }})
        session = viewer.SESSION
        deleted_hole = session.dag.order[-1]
        session.dag.delete_feature(deleted_hole)
        self.assertNotIn(deleted_hole, session.dag.nodes)
        top = next(row for row in session.dag.mesh["face_surfaces"] if row.get("normal", [0, 0, 0])[2] == 1)
        self.api("/api/session/select", {"kind": "face", "id": top["id"], "point": [15, 10, 25]})
        self.api("/api/session/apply", {"op": "hole", "args": {
            "diameter": 6.4, "depth": 25,
        }})
        hole_id = session.dag.order[-1]
        self.assertEqual(session.dag.nodes[hole_id].query["kind"], "planar_face")
        self.api("/api/session/select", {"kind": None, "id": None})
        self.api("/api/session/apply", {"op": "hole", "args": {
            "origin": [0, 24, 12], "direction": [1, 0, 0], "diameter": 6.4, "depth": 30,
        }})
        side_hole = session.dag.order[-1]
        self.api("/api/session/select", {"kind": "face", "id": 0})
        self.api("/api/assembly", {"action": "capture_component", "id": "HOST"})
        host = session.component_bodies["HOST"]
        self.assertIsNotNone(session.dag.selection)
        data = {"action": "insert_catalog_component", "catalog_id": "iso4017-dimensions",
                "version": "2022.1", "source": "standard-dimension table",
                "entry_id": "ISO-4017-M6x20", "id": "SCREW", "host_component": "HOST", "hole_id": hole_id}
        self.api("/api/assembly", data)
        self.assertIs(session.component_bodies["HOST"], host)
        screw = session.component_bodies["SCREW"]
        self.assertTrue(screw.native_exact)
        cylinders, horizontal_planes, vertical_planes = [], [], []
        explorer = TopExp_Explorer(screw.raw, TopAbs_FACE)
        while explorer.More():
            surface = BRepAdaptor_Surface(TopoDS.Face_s(explorer.Current()))
            if surface.GetType() == GeomAbs_Cylinder:
                cylinders.append(surface)
            elif surface.GetType() == GeomAbs_Plane:
                plane = surface.Plane()
                if abs(plane.Axis().Direction().Z()) == 1:
                    horizontal_planes.append(plane.Location().Z())
                else:
                    vertical_planes.append(plane)
            explorer.Next()
        cylinder, = cylinders
        self.assertEqual(cylinder.Cylinder().Radius(), 3)
        self.assertEqual(list(cylinder.Cylinder().Axis().Direction().Coord()), [0, 0, -1])
        self.assertEqual(list(cylinder.Cylinder().Axis().Location().Coord()), [15, 10, 25])
        self.assertEqual(cylinder.LastVParameter() - cylinder.FirstVParameter(), 20)
        self.assertCountEqual(horizontal_planes, [5, 25, 29])
        low, high = screw.bounding_box()
        self.assertEqual((low[2], high[2], high[2] - low[2]), (5, 29, 24))
        self.assertEqual(len(vertical_planes), 6)
        for plane in vertical_planes:
            self.assertAlmostEqual(2 * plane.Distance(cylinder.Cylinder().Axis().Location()), 10, places=10)
        flats = [plane.Location().Y() for plane in vertical_planes if abs(plane.Axis().Direction().Y()) == 1]
        self.assertEqual(max(flats) - min(flats), 10)
        joint, = [row for row in session.assembly.definition()["joints"] if row["child"] == "SCREW"]
        self.assertEqual((joint["parent"], joint["kind"], joint["origin"]), ("HOST", "fixed", [0, 0, 0]))
        self.api("/api/assembly", {**data, "id": "SIDE_SCREW", "hole_id": side_hole})
        side = session.component_bodies["SIDE_SCREW"]
        low, high = side.bounding_box()
        self.assertEqual((low[0], high[0]), (-4, 20))
        self.assertEqual(session.components["SCREW"]["external"]["catalog"]["entry_id"], "ISO-4017-M6x20")
        self.assert_catalog_roundtrip()
        self.save()
        self.catalog_reject({**data, "id": "BAD", "hole_id": deleted_hole}, "host hole reference")
        self.catalog_reject({**data, "id": "BAD", "hole_id": ""}, "host hole id")
        self.catalog_reject({**data, "id": "BAD", "entry_id": "missing"}, "source unavailable")
        self.assertIs(session.component_bodies["HOST"], host)

    def test_cmd_f7_manufacturer_supplier_components_mock(self):
        self.assert_catalog_provenance()
        self.api("/api/session/apply", {"op": "box", "args": {"length": 10, "width": 10, "height": 10}})
        self.api("/api/session/select", {"kind": "face", "id": 0})
        self.api("/api/assembly", {"action": "capture_component", "id": "HOST"})
        data = {"action": "insert_catalog_component", "catalog_id": "local-mock-parts", "version": "1",
                "source": "local mock", "entry_id": "SUP-PLATE-001", "id": "MOCK", "origin": [40, 0, 0]}
        self.api("/api/assembly", data)
        session = viewer.SESSION
        mock = session.component_bodies["MOCK"]
        low, high = mock.bounding_box()
        self.assertEqual([high[i] - low[i] for i in range(3)], [30, 20, 3])
        self.assertTrue(mock.native_exact)
        component = session.components["MOCK"]
        self.assertIn("local mock", component["name"])
        link = component["external"]
        self.assertEqual(link["catalog"], {"catalog_id": "local-mock-parts", "version": "1", "source": "local mock",
                                         "entry_id": "SUP-PLATE-001", "catalog_sha256": viewer._catalog.REGISTRY["local-mock-parts"]["sha256"]})
        self.assertEqual(len(link["source_id"]), 32)
        self.assertFalse(link["linked"])
        joint, = session.assembly.definition()["joints"]
        self.assertEqual((joint["child"], joint["parent"], joint["origin"]), ("MOCK", "HOST", [40, 0, 0]))
        fixture = (FIXTURES / "mock-SUP-PLATE-001.igs").read_bytes()
        catalog_path = viewer._catalog.REGISTRY["local-mock-parts"]["path"]
        catalog = json.loads(catalog_path.read_bytes())
        self.assertEqual(digest(fixture), catalog["entries"]["SUP-PLATE-001"]["fixture_sha256"])
        self.assert_catalog_roundtrip()
        self.assertIsNotNone(session.dag.selection)
        self.save()
        for changed in ({"version": "wrong"}, {"source": "untraceable supplier"},
                        {"entry_id": "missing"}, {"catalog_id": ""}):
            self.catalog_reject({**data, "id": "BAD", **changed}, "source unavailable")
        self.catalog_reject({**data, "id": ""}, "component id")
        self.catalog_reject(data, "already exists")
        original_payload = viewer.Session.payload

        def fail_insert_payload(candidate):
            if "BAD" in candidate.components:
                raise ValueError("injected catalog payload failure")
            return original_payload(candidate)

        with patch.object(viewer.Session, "payload", fail_insert_payload):
            self.catalog_reject({**data, "id": "BAD"}, "injected catalog payload failure")
        with tempfile.TemporaryDirectory() as directory:
            corrupted = Path(directory) / "mock-supplier.json"
            registered = viewer._catalog.REGISTRY["local-mock-parts"]
            for raw in (b"{", catalog_path.read_bytes().replace(b'"version": "1"', b'"version": "2"')):
                corrupted.write_bytes(raw)
                with patch.dict(viewer._catalog.REGISTRY, {"local-mock-parts": {**registered, "path": corrupted}}):
                    self.catalog_reject({**data, "id": "BAD"}, "source unavailable")
            with patch.object(viewer._catalog, "FIXTURES", Path(directory)):
                self.catalog_reject({**data, "id": "BAD"}, "source unavailable")

    def test_cmd_f7_format_open_autocad_dwg(self):
        self.assertTrue(os.environ.get("CAD_WORKBENCH_LIBREDWG"), "CAD_WORKBENCH_LIBREDWG is required")
        with patch.dict(os.environ, {"CAD_WORKBENCH_DWG_CONVERTER": "libredwg"}):
            self.check_dwg_open()

    def check_dwg_open(self):
        source = (FIXTURES / "autocad_dwg-open.dwg").read_bytes()
        self.assertEqual(digest(source), FIXTURE_SHA256)
        line = {"start": [0, 0, 0], "end": [20, 0, 0]}
        circle = {"center": [5, 5, 0], "radius": 2}
        layers = ["LINE", "CIRCLE"]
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

    def test_cmd_f7_format_export_autocad_dwg(self):
        self.assertTrue(os.environ.get("CAD_WORKBENCH_LIBREDWG"), "CAD_WORKBENCH_LIBREDWG is required")
        with patch.dict(os.environ, {"CAD_WORKBENCH_DWG_CONVERTER": "libredwg"}):
            self.check_dwg_export()

    def check_dwg_export(self):
        source = (FIXTURES / "autocad_dwg-open.dwg").read_bytes()
        self.assertEqual(digest(source), FIXTURE_SHA256)
        status, raw = self.open_dwg(source)
        self.assertEqual(status, 200, raw)
        expected_sketch = json.loads(raw)["sketch"]
        self.save()
        before = self.snapshot()
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "export.dwg"
            status, raw = self.request("/api/export", {"format": "dwg", "path": str(target)})
            self.assertEqual(status, 200, raw)
            self.assertEqual(json.loads(raw)["format"], "dwg")
            self.assertRegex(target.read_bytes()[:6], rb"^AC10[0-9]{2}$")
            reread = viewer._exchange._dxf_document(viewer._exchange.convert_dwg(target.read_bytes(), "DXF"))
            self.assertEqual(viewer._exchange._drawing_signature(reread), (4, [
                ("CIRCLE", "CIRCLE", ((5, 5, 0), 2)),
                ("LINE", "LINE", ((0, 0, 0), (20, 0, 0))),
            ]))
            self.assertEqual(self.snapshot(), before)
            reopened = viewer.Session(Path(directory) / "reopen-backup.json").open_exchange(
                target.name, target.read_bytes()
            )
            self.assertEqual(reopened["document"]["units"], "mm")
            self.assertEqual(json.loads(json.dumps(reopened["sketch"])), expected_sketch)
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

    @requires_oda
    def test_cmd_f7_format_open_autocad_dwg_oda_independent(self):
        self.read_dwg((FIXTURES / "autocad_dwg-open.dwg").read_bytes())

    @requires_oda
    def test_cmd_f7_format_export_autocad_dwg_oda_independent(self):
        self.assertTrue(os.environ.get("CAD_WORKBENCH_LIBREDWG"), "CAD_WORKBENCH_LIBREDWG is required")
        with patch.dict(os.environ, {"CAD_WORKBENCH_DWG_CONVERTER": "libredwg"}):
            self.assertEqual(self.open_dwg((FIXTURES / "autocad_dwg-open.dwg").read_bytes())[0], 200)
            with tempfile.TemporaryDirectory() as directory:
                target = Path(directory) / "export.dwg"
                status, raw = self.request("/api/export", {"format": "dwg", "path": str(target)})
                self.assertEqual(status, 200, raw)
                self.read_dwg(target.read_bytes())

    @requires_oda
    def test_cmd_f7_format_dwg_oda_opt_in_backend(self):
        with patch.dict(os.environ, {"CAD_WORKBENCH_DWG_CONVERTER": "oda"}):
            self.check_dwg_open()
            self.check_dwg_export()

    def test_dwg_backend_configuration_rejects_without_state_changes(self):
        self.assertEqual(self.request("/api/session/apply", {"op": "box"})[0], 200)
        self.save()
        before = self.snapshot()
        source = (FIXTURES / "autocad_dwg-open.dwg").read_bytes()
        for backend, variable in (("libredwg", "CAD_WORKBENCH_LIBREDWG"), ("oda", "CAD_WORKBENCH_ODAFC")):
            for value in ("", "relative/path", "/nonexistent/converter"):
                with self.subTest(backend=backend, value=value), patch.dict(os.environ, {
                    "CAD_WORKBENCH_DWG_CONVERTER": backend, variable: value,
                }), tempfile.TemporaryDirectory() as directory:
                    status, raw = self.open_dwg(source)
                    self.assertEqual(status, 400, raw)
                    self.assertEqual(json.loads(raw)["code"], "invalid_exchange")
                    target = Path(directory) / "old.dwg"
                    target.write_bytes(b"old drawing")
                    status, raw = self.request("/api/export", {"format": "dwg", "path": str(target)})
                    self.assertEqual(status, 400, raw)
                    self.assertEqual(json.loads(raw)["code"], "export_failed")
                    self.assertEqual(target.read_bytes(), b"old drawing")
                    self.assertEqual(list(Path(directory).iterdir()), [target])
                    self.assertEqual(self.snapshot(), before)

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
            independent = ufbx.load_file(str(target))
            independent_mesh, = independent.meshes
            self.assertEqual(independent_mesh.num_triangles, 12)
            points = np.array(list(independent_mesh.vertices)) * independent.settings.unit_meters * 1000
            np.testing.assert_allclose(points.min(axis=0), bbox["min"], atol=1e-6)
            np.testing.assert_allclose(points.max(axis=0), bbox["max"], atol=1e-6)
            indices = list(independent_mesh.vertex_indices)
            volume = 0
            for face in independent_mesh.faces:
                self.assertEqual(face.num_indices, 3)
                a, b, c = points[indices[face.index_begin:face.index_begin + 3]]
                volume += np.dot(a, np.cross(b, c)) / 6
            self.assertAlmostEqual(volume, viewer.SESSION.dag.body.volume(), places=6)
            print(f"INDEPENDENT EXPORT ufbx: triangles=12 volume={volume} bbox={points.min(axis=0)}..{points.max(axis=0)}", flush=True)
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
            independent = parse_sat_model(source)
            self.assertEqual(sum(isinstance(item, FaceEntity) for item in independent.entities), 6)
            shape, = convert_model_occt(independent)
            self.assertTrue(BRepCheck_Analyzer(shape).IsValid())
            measured = GProp_GProps()
            BRepGProp.VolumeProperties_s(shape, measured)
            self.assertAlmostEqual(measured.Mass(), viewer.SESSION.dag.body.volume(), places=6)
            bounds = Bnd_Box()
            BRepBndLib.AddOptimal_s(shape, bounds, False, False)
            expected = sum(viewer.SESSION.dag.body.bounding_box(), ())
            for actual, wanted in zip(bounds.Get(), expected):
                self.assertAlmostEqual(actual, wanted, places=6)
            print(f"INDEPENDENT EXPORT cq-acis: faces=6 volume={measured.Mass()} bounds={bounds.Get()}", flush=True)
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


class DwgConversionValidationTests(unittest.TestCase):
    def drawing_json(self):
        return {"HEADER": {"INSUNITS": 4}, "OBJECTS": [
            {"object": "LAYER", "handle": [0, 1, 1], "name": "LINE"},
            {"entity": "LINE", "layer": [5, 1, 1, 1], "entmode": 2,
             "start": [0, 0, 0], "end": [20, 0, 0]},
        ]}

    def test_libredwg_json_exact_geometry_and_layer_handles(self):
        drawing = self.drawing_json()
        drawing["OBJECTS"].extend([
            {"object": "LAYER", "handle": [0, 1, 2], "name": "CIRCLE"},
            {"entity": "CIRCLE", "layer": [5, 1, 2, 2], "entmode": 2,
             "center": [5, 5, 0], "radius": 2},
            {"entity": "BLOCK"}, {"entity": "ENDBLK"},
        ])
        document = viewer._exchange._libredwg_json_document(json.dumps(drawing).encode())
        self.assertEqual(viewer._exchange._drawing_signature(document), (4, [
            ("CIRCLE", "CIRCLE", ((5, 5, 0), 2)),
            ("LINE", "LINE", ((0, 0, 0), (20, 0, 0))),
        ]))

    def test_libredwg_json_rejects_invalid_schema_geometry_units_and_unsupported_entities(self):
        for change in ("units", "missing_units", "empty", "unsupported", "layer", "handle", "duplicate_layer",
                       "nan", "coordinate", "z", "zero_line", "radius", "thickness", "extrusion", "paper"):
            drawing = self.drawing_json()
            entity = drawing["OBJECTS"][1]
            if change == "units": drawing["HEADER"]["INSUNITS"] = 1
            elif change == "missing_units": drawing["HEADER"].clear()
            elif change == "empty": drawing["OBJECTS"] = []
            elif change == "unsupported": entity["entity"] = "ARC"
            elif change == "layer": entity["layer"][-1] = 99
            elif change == "handle": entity["layer"] = [5, 1, 1]
            elif change == "duplicate_layer": drawing["OBJECTS"].append(dict(drawing["OBJECTS"][0]))
            elif change == "nan": entity["end"][0] = float("nan")
            elif change == "coordinate": entity["end"] = [20, 0]
            elif change == "z": entity["end"][2] = 1
            elif change == "zero_line": entity["end"] = entity["start"]
            elif change == "radius": entity.update(entity="CIRCLE", center=[0, 0, 0], radius=-1)
            elif change == "thickness": entity["thickness"] = 1
            elif change == "extrusion": entity["extrusion"] = [0, 1, 0]
            elif change == "paper": entity["entmode"] = 1
            with self.subTest(change=change), self.assertRaises(ValueError):
                viewer._exchange._libredwg_json_document(json.dumps(drawing).encode())
        for malformed in (b"not JSON", b"{}", b"null", b'{"HEADER":{},"HEADER":{},"OBJECTS":[]}'):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                viewer._exchange._libredwg_json_document(malformed)

    def test_libredwg_rejects_failed_missing_empty_and_unparseable_outputs(self):
        exchange = viewer._exchange
        failures = [subprocess.TimeoutExpired("dwgread", 10), subprocess.CalledProcessError(1, "dwgread")]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("dwgread", "dxf2dwg"):
                (root / name).touch(mode=0o755)
            with patch.dict(os.environ, {"CAD_WORKBENCH_LIBREDWG": directory, "CAD_WORKBENCH_DWG_CONVERTER": "libredwg"}):
                for failure in failures:
                    with self.subTest(failure=failure), patch.object(exchange.subprocess, "run", side_effect=failure):
                        with self.assertRaisesRegex(ValueError, "LibreDWG could not convert"):
                            exchange.convert_dwg(b"AC1032", "DXF")
                for output in (None, b"", b"not a DXF", b"x" * (16 * 1024 * 1024 + 1)):
                    def convert(args, **kwargs):
                        if output is not None:
                            Path(args[2]).write_bytes(output)
                        return subprocess.CompletedProcess(args, 0, b"", b"")
                    with self.subTest(size=None if output is None else len(output)), patch.object(exchange.subprocess, "run", side_effect=convert):
                        with self.assertRaises(ValueError):
                            exchange.convert_dwg(b"AC1032", "DXF")

    def test_libredwg_exact_export_validation_preserves_existing_target(self):
        exchange = viewer._exchange
        document = ezdxf.new("R2000")
        document.header["$INSUNITS"] = 4
        document.layers.new("LINE")
        document.modelspace().add_line((0, 0), (20, 0), dxfattribs={"layer": "LINE"})
        source = io.StringIO()
        document.write(source)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("dwgread", "dxf2dwg"):
                (root / name).touch(mode=0o755)
            target = root / "old.dwg"
            target.write_bytes(b"original")
            for change in ("magic", "units", "layer", "geometry", "count", "type"):
                changed = self.drawing_json()
                line = changed["OBJECTS"][1]
                if change == "units":
                    changed["HEADER"]["INSUNITS"] = 1
                elif change == "layer":
                    changed["OBJECTS"][0]["name"] = "0"
                elif change == "geometry":
                    line["end"] = [20.000000000000004, 0, 0]
                elif change == "count":
                    changed["OBJECTS"].pop()
                elif change == "type":
                    line["entity"] = "POINT"
                def convert(args, **kwargs):
                    if Path(args[0]).name == "dxf2dwg":
                        output = b"invalid" if change == "magic" else b"AC1015test"
                    else:
                        output = json.dumps(changed).encode()
                    Path(args[2]).write_bytes(output)
                    return subprocess.CompletedProcess(args, 0, b"", b"")
                def export(session, path):
                    Path(path).write_text(source.getvalue())
                with self.subTest(change=change), patch.dict(os.environ, {
                    "CAD_WORKBENCH_LIBREDWG": directory, "CAD_WORKBENCH_DWG_CONVERTER": "libredwg",
                }), patch.object(exchange.subprocess, "run", side_effect=convert), patch.object(exchange, "export_design_dxf", side_effect=export):
                    with self.assertRaises(ValueError):
                        exchange.export_design_dwg(None, target)
                    self.assertEqual(target.read_bytes(), b"original")


if __name__ == "__main__":
    unittest.main()
