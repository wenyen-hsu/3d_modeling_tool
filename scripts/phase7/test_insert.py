from __future__ import annotations

import copy
import hashlib
import io
import math
import sys
import tempfile
import unittest
from pathlib import Path

import ezdxf
import numpy as np
from PIL import Image
from exchange import export_design_dxf
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.Bnd import Bnd_Box
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase1"))
from viewer import Session, _document_content_digest
from test_step_import_export import _metrics, _read_step_solids


def _geometric_metrics(raw):
    metrics = _metrics(raw)
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(raw, box, False, False)
    return {**metrics, "bbox": box.Get()}


SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="10mm" height="10mm" viewBox="0 0 10 10"><rect id="outline" width="10" height="10"/><circle id="hole" cx="5" cy="5" r="2"/></svg>'


def image_bytes(format="PNG"):
    output = io.BytesIO()
    Image.new("RGB", (1000, 500), (80, 100, 120)).save(output, format=format)
    return output.getvalue()


def dxf_bytes(unit=4, polyline=False):
    document = ezdxf.new("R2010")
    document.header["$INSUNITS"] = unit
    model = document.modelspace()
    if polyline:
        model.add_lwpolyline([(0, 0), (20, 0), (20, 10)], close=True, dxfattribs={"layer": "CUT"})
    else:
        model.add_line((0, 0), (20, 0), dxfattribs={"layer": "CUT"})
    model.add_circle((10, 5), 2, dxfattribs={"layer": "HOLE"})
    output = io.StringIO()
    document.write(output)
    return output.getvalue().encode()


def loops(sketch):
    adjacency = {}
    for line in sketch["lines"].values():
        a, b = line["points"] if isinstance(line, dict) else line
        adjacency.setdefault(a, []).append(b)
        adjacency.setdefault(b, []).append(a)
    seen, closed = set(), 0
    for start in adjacency:
        if start in seen:
            continue
        pending, component = [start], set()
        while pending:
            point = pending.pop()
            if point in component:
                continue
            component.add(point)
            pending.extend(adjacency[point])
        seen.update(component)
        if all(len(adjacency[point]) == 2 for point in component):
            closed += 1
    return closed + len(sketch["circles"])


class InsertTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.session = Session(document_backup_path=self.root / "backup.json")
        self.session.apply("box", {"length": 10, "width": 10, "height": 10})
        self.session.save_document_to_backup()

    def geometry(self, session=None):
        session = session or self.session
        return {key: (body.volume(), body.bounding_box()) for key, body in session.dag.bodies.items()}

    def state(self):
        return {
            "document": self.session.save_document(),
            "digest": _document_content_digest(self.session.save_document()),
            "bodies": self.geometry(),
            "selection": copy.deepcopy(self.session.dag.selection),
            "works": copy.deepcopy(self.session.dag.works.as_dict()),
            "undo": copy.deepcopy(self.session.undo_stack),
            "redo": copy.deepcopy(self.session.redo_stack),
            "canvases": copy.deepcopy(self.session.payload()["canvases"]),
            "backup": hashlib.sha256(self.session.document_backup_path.read_bytes()).hexdigest(),
            "files": sorted(p.name for p in self.root.iterdir()),
        }

    def reject(self, operation, message=None):
        before = self.state()
        context = self.assertRaisesRegex(Exception, message) if message else self.assertRaises(Exception)
        with context:
            operation()
        self.assertEqual(self.state(), before)

    def roundtrip_undo(self, before):
        document = self.session.save_document()
        expected = _document_content_digest(document)
        reopened = Session(document_backup_path=self.root / "reopened.json")
        reopened.load_document(document)
        self.assertEqual(reopened.save_document(), document)
        self.assertEqual(reopened.payload()["canvases"], self.session.payload()["canvases"])
        self.assertEqual(_document_content_digest(reopened.save_document()), expected)
        self.assertEqual(self.geometry(reopened), self.geometry())
        self.session.undo()
        self.assertEqual(self.session.save_document()["history"], before["history"])
        self.assertEqual(self.session.payload()["canvases"], self.canvases_from(before))
        self.session.redo()
        self.assertEqual(self.session.save_document(), document)
        reopened.undo()
        self.assertEqual(reopened.save_document()["history"], before["history"])
        reopened.redo()
        self.assertEqual(reopened.save_document(), document)

    def canvases_from(self, document):
        session = Session(document_backup_path=self.root / "unused.json")
        session.load_document(document)
        return session.payload()["canvases"]

    def assert_fixed(self, sketch):
        curves = set(sketch["lines"]) | set(sketch["circles"])
        self.assertEqual({c["a"] for c in sketch["constraints"] if c["kind"] == "fix"}, curves)
        self.assertEqual(sketch["_solved"]["dof"], 0)

    def test_svg_fixture_roundtrip_undo(self):
        before, geometry = self.session.save_document(), self.geometry()
        result = self.session.insert_svg(SVG)
        self.assertTrue(result["ok"])
        sketch = self.session.dag.current_sketch()
        self.assertEqual(len(sketch["lines"]), 4)
        self.assertEqual(len(sketch["circles"]), 1)
        self.assertEqual(loops(sketch), 2)
        points = np.array(list(sketch["points"].values()))
        np.testing.assert_allclose(points.max(axis=0) - points.min(axis=0), [10, 10])
        circle = next(iter(sketch["circles"].values()))
        self.assertEqual(circle["r"], 2)
        self.assertEqual(sketch["points"][circle["center"]], [5, -5])
        for entity in [*sketch["lines"].values(), *sketch["circles"].values()]:
            self.assertEqual(entity["source"]["file_sha256"], hashlib.sha256(SVG).hexdigest())
            self.assertIn(entity["source"]["element"], ("outline", "hole"))
            self.assertIn(entity["source"]["tag"], ("rect", "circle"))
        self.assert_fixed(sketch)
        self.assertEqual(self.geometry(), geometry)
        self.roundtrip_undo(before)
        print("FIXTURE SVG curves=5 closed_loops=2 dimensions_mm=10x10 circle_radius_mm=2 fixed_DOF=0")

    def test_svg_units_paths_and_named_plane(self):
        for unit, length in (("mm", 10), ("cm", 1), ("in", 10 / 25.4), ("pt", 10 * 72 / 25.4), ("px", 10 * 96 / 25.4)):
            with self.subTest(unit=unit):
                raw = f'<svg width="{length}{unit}" height="{length}{unit}" viewBox="0 0 10 10"><path d="M0 0 h10 v10 H0 Z m2 2 l1 0 L3 3 z"/></svg>'.encode()
                self.session.insert_svg(raw, plane="world-xz")
                sketch = self.session.dag.current_sketch()
                self.assertEqual(loops(sketch), 2)
                self.assertEqual(sketch["plane"]["name"], "world-xz")
                xs = [xy[0] for xy in sketch["points"].values()]
                self.assertAlmostEqual(max(xs) - min(xs), 10)
        raw = b'<svg><polyline points="0,0 3,0 3,4"/><polygon points="10,0 13,0 13,4"/></svg>'
        self.reject(lambda: self.session.insert_svg(raw), "scale required")
        self.session.insert_svg(raw, scale_mm_per_unit=2)
        self.assertEqual(len(self.session.dag.current_sketch()["lines"]), 5)
        self.session.apply("plane_points", {
            "name": "drawing-plane", "a": [0, 0, 7], "b": [10, 0, 7], "c": [0, 10, 7],
        })
        self.session.insert_svg(SVG, plane="drawing-plane")
        self.assertEqual(self.session.dag.current_sketch()["plane"]["origin"][2], 7)

    def test_imported_profile_coexists_with_spatial_history_parameters_and_canvas(self):
        self.session.parameters_action("replace", {"rows": [
            {"name": "Height", "type": "number", "unit": "mm", "expression": "4"},
        ]})
        self.session.insert_svg(SVG)
        profile_id = self.session.dag.sketch_node_id()
        self.session.sketch3d_action("add", {"entity": {
            "kind": "line", "start": [20, 0, 0], "end": [20, 0, 10],
        }})
        spatial = self.session.payload()["sketch3d"]
        self.assertEqual(self.session.dag.sketch_node_id(), profile_id)
        body_id = self.session.apply("sketch_extrude", {
            "distance": "Height", "new_body": True,
        })["active_body_id"]
        self.assertEqual(self.session.dag.nodes[body_id].params["source_sketch_id"], profile_id)
        self.session.insert_canvas(image_bytes(), scale_mm_per_px=0.1)
        ids = list(self.session.dag.order)
        canvases = self.session.payload()["canvases"]
        for height in (4, 6):
            self.session.parameters_action("compute_all", {"rows": [
                {"name": "Height", "type": "number", "unit": "mm", "expression": str(height)},
            ]})
            oracle = BRepAlgoAPI_Cut(
                BRepPrimAPI_MakeBox(gp_Pnt(0, -10, 0), 10, 10, height).Shape(),
                BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(5, -5, 0), gp_Dir(0, 0, 1)), 2, height).Shape(),
            ).Shape()
            expected = _geometric_metrics(oracle)
            step = _read_step_solids(self.session.export_step("active"))
            self.assertEqual(len(step), 1)
            for raw in (self.session.dag.bodies[body_id].raw, step[0]):
                actual = _geometric_metrics(raw)
                self.assertTrue(actual["valid"])
                self.assertAlmostEqual(actual["volume"], expected["volume"], places=6)
                for key in ("bbox", "centroid"):
                    for left, right in zip(actual[key], expected[key]):
                        self.assertAlmostEqual(left, right, places=6)
            self.assertEqual(self.session.dag.order, ids)
            self.assertEqual(self.session.dag.active_body_id, body_id)
            self.assertEqual(self.session.dag.sketch_node_id(), profile_id)
            self.assertEqual(self.session.payload()["sketch3d"], spatial)
            self.assertEqual(self.session.payload()["canvases"], canvases)
        document = self.session.save_document()
        reopened = Session(document_backup_path=self.root / "coexisting.json")
        reopened.load_document(document)
        self.assertEqual(reopened.save_document(), document)
        self.assertEqual(reopened.dag.order, ids)
        self.assertEqual(reopened.dag.active_body_id, body_id)
        self.assertEqual(reopened.payload()["sketch3d"], spatial)
        self.assertEqual(reopened.payload()["canvases"], canvases)
        self.session.undo()
        self.assertEqual(self.session.payload()["canvases"], canvases)
        self.assertEqual(self.session.payload()["sketch3d"], spatial)
        self.session.redo()
        self.assertEqual(self.session.save_document(), document)

    def test_svg_rejections_are_atomic(self):
        cases = [
            b"<svg>", SVG.replace(b'width="10"', b'width="NaN"'),
            SVG.replace(b'cx="5"', b'cx="1e999"'),
            b'<svg width="10mm" height="10mm"><path d="M0 0 C1 1 2 2 3 3"/></svg>',
            b'<svg width="10mm" height="10mm"><path d="M0 0 L"/></svg>',
            b'<svg><rect width="10" height="10"/></svg>',
            b" " * (4 * 1024 * 1024 + 1),
        ]
        self.session.select("face", 0)
        for raw in cases:
            with self.subTest(prefix=raw[:70]):
                self.reject(lambda: self.session.insert_svg(raw))
        self.reject(lambda: self.session.insert_svg(SVG, plane="missing"))
        self.reject(lambda: self.session.insert_svg(SVG, scale_mm_per_unit=float("nan")))

    def test_dxf_fixture_roundtrip_undo(self):
        before, geometry = self.session.save_document(), self.geometry()
        raw = dxf_bytes()
        self.session.insert_dxf(raw)
        sketch = self.session.dag.current_sketch()
        line = next(iter(sketch["lines"].values()))
        a, b = [sketch["points"][p] for p in line["points"]]
        circle = next(iter(sketch["circles"].values()))
        self.assertEqual(line["layer"], "CUT")
        self.assertEqual(circle["layer"], "HOLE")
        self.assertAlmostEqual(math.dist(a, b), 20)
        self.assertAlmostEqual(2 * math.pi * circle["r"], 4 * math.pi)
        self.assertEqual(sketch["points"][circle["center"]], [10, 5])
        self.assertEqual(line["source"]["tag"], "LINE")
        self.assertEqual(circle["source"]["tag"], "CIRCLE")
        self.assert_fixed(sketch)
        self.assertEqual(self.geometry(), geometry)
        self.roundtrip_undo(before)
        print(f"FIXTURE DXF ezdxf={ezdxf.__version__} layers=CUT,HOLE line_mm=20 circumference_mm=4pi")

    def test_dxf_units_polyline_and_rejections(self):
        self.session.insert_dxf(dxf_bytes(unit=1))
        line = next(iter(self.session.dag.current_sketch()["lines"].values()))
        points = self.session.dag.current_sketch()["points"]
        self.assertAlmostEqual(math.dist(*(points[p] for p in line["points"])), 508)
        self.reject(lambda: self.session.insert_dxf(dxf_bytes(unit=0)), "scale required")
        self.session.insert_dxf(dxf_bytes(unit=0, polyline=True), scale_mm_per_unit=2)
        self.assertEqual(loops(self.session.dag.current_sketch()), 2)
        raw = dxf_bytes()
        for broken in (b"bad\nLINE\n0\nEOF\n", raw[:-20], raw.replace(b"20.0", b"NaN"), raw.replace(b"20.0", b"inf")):
            self.reject(lambda: self.session.insert_dxf(broken))
        self.reject(lambda: self.session.insert_dxf(b" " * (4 * 1024 * 1024 + 1)))

    def test_canvas_fixture_roundtrip_undo(self):
        before, geometry = self.session.save_document(), self.geometry()
        raw = image_bytes()
        result = self.session.insert_canvas(raw, name="Reference", scale_mm_per_px=0.1)
        canvas = result["canvases"][0]
        self.assertEqual(canvas["mime"], "image/png")
        self.assertEqual((canvas["width_px"], canvas["height_px"]), (1000, 500))
        self.assertEqual(canvas["image_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(canvas["origin"], [0, 0, 0])
        self.assertEqual(canvas["plane"]["origin"][2], 0)
        self.assertEqual(canvas["width_px"] * canvas["scale_mm_per_px"], 100)
        self.assertEqual(canvas["height_px"] * canvas["scale_mm_per_px"], 50)
        self.assertEqual(canvas["width_px"] / canvas["height_px"], 2)
        self.assertEqual(self.geometry(), geometry)
        params = self.session.dag.nodes[self.session.dag.order[-1]].params
        for key in ("name", "image_sha256", "mime", "width_px", "height_px", "origin", "attachment", "image_base64"):
            self.assertIn(key, params)
        self.roundtrip_undo(before)
        print("FIXTURE Canvas PNG=1000x500 scale_mm_per_px=0.1 size_mm=100x50 z=0 geometry_unchanged")

    def test_canvas_attachments_jpeg_and_rejections(self):
        raw = image_bytes()
        self.session.insert_canvas(image_bytes("JPEG"), attachment={"kind": "plane", "name": "world-yz"})
        self.assertEqual(self.session.payload()["canvases"][-1]["mime"], "image/jpeg")
        body_id = self.session.dag.active_body_id
        self.session.insert_canvas(raw, attachment={"kind": "face", "body_id": body_id, "face_id": 0})
        for invalid in (b"", b"not an image", raw[:33], raw[:-12], image_bytes("JPEG")[:-2], b"x" * (8 * 1024 * 1024 + 1)):
            self.reject(lambda: self.session.insert_canvas(invalid))
        self.reject(lambda: self.session.insert_canvas(raw, scale_mm_per_px=0))
        self.reject(lambda: self.session.insert_canvas(raw, origin=[0, 0, 2]))
        self.reject(lambda: self.session.insert_canvas(raw, attachment={"kind": "plane", "name": "missing"}))
        self.reject(lambda: self.session.insert_canvas(raw, attachment={"kind": "face", "body_id": "missing", "face_id": 0}))
        self.session.apply("cylinder", {"new_body": True, "radius": 5, "height": 10})
        body_id = self.session.dag.active_body_id
        self.reject(lambda: self.session.insert_canvas(raw, attachment={"kind": "face", "body_id": body_id, "face_id": 0}), "planar")

    def test_calibrate_fixture_roundtrip_undo_and_rejections(self):
        self.session.insert_canvas(image_bytes(), scale_mm_per_px=0.1)
        ident = self.session.payload()["canvases"][0]["id"]
        before, geometry = self.session.save_document(), self.geometry()
        result = self.session.calibrate_canvas(ident, [100, 100], [500, 100], 20)
        self.assertEqual(result["canvases"][0]["scale_mm_per_px"], 0.05)
        self.assertEqual(self.geometry(), geometry)
        self.roundtrip_undo(before)
        for a, b, distance in (([1, 1], [1, 1], 20), ([0, 0], [1, 1], 0),
                               ([0, 0], [1, 1], -1), ([0, 0], [1, 1], float("nan")),
                               ([0, 0], [1, 1], float("inf")), ([float("nan"), 0], [1, 1], 1)):
            self.reject(lambda: self.session.calibrate_canvas(ident, a, b, distance))
        self.reject(lambda: self.session.calibrate_canvas("missing", [0, 0], [1, 1], 1))
        print("FIXTURE Calibrate pixel_distance=400 known_distance_mm=20 scale_mm_per_px=0.05 geometry_unchanged")

    def test_multiple_imports_survive_replay_and_export(self):
        self.session.insert_svg(SVG)
        self.session.insert_dxf(dxf_bytes())
        self.session.insert_canvas(image_bytes())
        self.session.replay()
        imported = [self.session.dag.nodes[nid] for nid in self.session.dag.order
                    if self.session.dag.nodes[nid].op in ("insert_svg", "insert_dxf")]
        self.assertEqual(len(imported), 2)
        path = self.root / "imports.dxf"
        export_design_dxf(self.session, path)
        doc = ezdxf.readfile(path)
        self.assertEqual(len(doc.modelspace().query("LINE")), 5)
        self.assertEqual(len(doc.modelspace().query("CIRCLE")), 2)
        self.session.save_document_to_backup()
        backup = hashlib.sha256(self.session.document_backup_path.read_bytes()).hexdigest()
        self.reject(lambda: self.session.insert_svg(b"<svg>"))
        self.assertEqual(hashlib.sha256(self.session.document_backup_path.read_bytes()).hexdigest(), backup)


if __name__ == "__main__":
    unittest.main()
