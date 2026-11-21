from __future__ import annotations

import base64
import copy
import io
import json
import math
import re
import sys
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))

import viewer
from viewer import Session, StepError


CUMULATIVE_FIXTURE = (
    Path(__file__).resolve().parent
    / "fixtures"
    / "cumulative-modeling-v1.cadworkbench.json"
)


def _write_independent_step(shapes, unit="MM") -> bytes:
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Interface import Interface_Static
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Controller, STEPControl_Writer

    STEPControl_Controller.Init_s()
    previous_units = {
        name: Interface_Static.CVal_s(name)
        for name in ("xstep.cascade.unit", "write.step.unit")
    }
    try:
        for name, value in (("xstep.cascade.unit", "MM"), ("write.step.unit", unit)):
            if not Interface_Static.SetCVal_s(name, value):
                raise AssertionError(f"OCCT does not support {name}={value!r}")
        writer = STEPControl_Writer()
        for shape in shapes:
            if writer.Transfer(shape, STEPControl_AsIs) != IFSelect_RetDone:
                raise AssertionError("independent OCCT fixture transfer failed")
        stream = io.BytesIO()
        if writer.WriteStream(stream) != IFSelect_RetDone:
            raise AssertionError("independent OCCT fixture write failed")
        return stream.getvalue()
    finally:
        for name, value in previous_units.items():
            Interface_Static.SetCVal_s(name, value)


def _read_step_solids(data: bytes):
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer

    reader = STEPControl_Reader()
    if reader.ReadStream("independent.step", io.BytesIO(data)) != IFSelect_RetDone:
        raise AssertionError("direct OCCT Reader could not parse STEP bytes")
    reader.SetSystemLengthUnit(1.0)
    roots = reader.NbRootsForTransfer()
    transferred = reader.TransferRoots()
    if roots <= 0 or transferred != roots:
        raise AssertionError("direct OCCT Reader could not transfer every STEP root")
    result = []
    explorer = TopExp_Explorer(reader.OneShape(), TopAbs_SOLID)
    while explorer.More():
        result.append(explorer.Current())
        explorer.Next()
    return result


def _metrics(shape):
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.Bnd import Bnd_Box
    from OCP.GProp import GProp_GProps

    bounds = Bnd_Box()
    BRepBndLib.Add_s(shape, bounds)
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, properties)
    center = properties.CentreOfMass()
    return {
        "bbox": bounds.Get(),
        "volume": float(properties.Mass()),
        "centroid": (float(center.X()), float(center.Y()), float(center.Z())),
        "valid": BRepCheck_Analyzer(shape, True).IsValid(),
    }


def _native_bbox(shape):
    from OCP.BRepBndLib import BRepBndLib
    from OCP.Bnd import Bnd_Box

    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, bounds, False, False)
    return bounds.Get()


def _box(length, width, height, origin=(0.0, 0.0, 0.0)):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt

    return BRepPrimAPI_MakeBox(gp_Pnt(*origin), length, width, height).Shape()


def _translated(shape, offset):
    from OCP.TopLoc import TopLoc_Location
    from OCP.gp import gp_Trsf, gp_Vec

    transform = gp_Trsf()
    transform.SetTranslation(gp_Vec(*offset))
    return shape.Moved(TopLoc_Location(transform))


def _open_face():
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

    plane = gp_Pln(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0))
    return BRepBuilderAPI_MakeFace(plane, -5.0, 5.0, -5.0, 5.0).Face()


def _mechanical_cut():
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    block = _box(20.0, 20.0, 10.0)
    cutter = BRepPrimAPI_MakeCylinder(
        gp_Ax2(gp_Pnt(10.0, 10.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 3.0, 10.0
    ).Shape()
    return BRepAlgoAPI_Cut(block, cutter).Shape()


def _shape_volume(shape) -> float:
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, properties)
    return float(properties.Mass())


def _symmetric_difference_volume(left, right) -> float:
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut

    return _shape_volume(BRepAlgoAPI_Cut(left, right).Shape()) + _shape_volume(
        BRepAlgoAPI_Cut(right, left).Shape()
    )


def _cumulative_expected_solids():
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut

    plate = BRepAlgoAPI_Cut(
        _box(12.0, 4.0, 2.0),
        _box(2.0, 2.0, 2.0, origin=(1.0, 1.0, 0.0)),
    ).Shape()
    root = _box(2.0, 2.0, 2.0, origin=(20.0, 0.0, 0.0))
    return [
        {
            "shape": plate,
            "volume": 88.0,
            "bbox": (0.0, 0.0, 0.0, 12.0, 4.0, 2.0),
            "centroid": (70.0 / 11.0, 2.0, 1.0),
        },
        {
            "shape": root,
            "volume": 8.0,
            "bbox": (20.0, 0.0, 0.0, 22.0, 2.0, 2.0),
            "centroid": (21.0, 1.0, 1.0),
        },
    ]


@unittest.skipUnless(viewer._hist._load_safe().occt_available(), "OCP is required")
class StepImportExportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        backup = Path(self.temporary.name) / "last-saved-document.cadworkbench.json"
        self.session = Session(document_backup_path=backup)
        self.safe = self.session.dag.safe

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _inch_cube_fixture(self, edge_mm: float, edge_inches: float) -> bytes:
        source = _write_independent_step([_box(edge_mm, edge_mm, edge_mm)], "INCH")
        self.assertIn(b"CONVERSION_BASED_UNIT('INCH'", source)
        points = re.findall(rb"CARTESIAN_POINT\s*\([^,]*,\s*\(([^)]*)\)\)", source)
        coordinates = [
            tuple(float(value) for value in point.split(b","))
            for point in points
            if len(point.split(b",")) == 3
        ]
        self.assertTrue(coordinates)
        for axis in range(3):
            self.assertAlmostEqual(min(point[axis] for point in coordinates), 0.0)
            self.assertAlmostEqual(
                max(point[axis] for point in coordinates), edge_inches, delta=1e-12
            )
        if edge_inches == 1.0:
            self.assertEqual(
                set(coordinates),
                {(x, y, z) for x in (0., 1.) for y in (0., 1.) for z in (0., 1.)},
            )
        return source

    def test_fixture_writer_restores_global_units_on_success_and_failure(self) -> None:
        from OCP.Interface import Interface_Static
        from OCP.STEPControl import STEPControl_Controller

        STEPControl_Controller.Init_s()
        names = ("xstep.cascade.unit", "write.step.unit")
        previous = {name: Interface_Static.CVal_s(name) for name in names}
        try:
            for name, value in zip(names, ("INCH", "CM")):
                self.assertTrue(Interface_Static.SetCVal_s(name, value))
            self._inch_cube_fixture(25.4, 1.0)
            self.assertEqual([Interface_Static.CVal_s(name) for name in names], ["INCH", "CM"])
            with patch("OCP.STEPControl.STEPControl_Writer", side_effect=RuntimeError("fixture failure")):
                with self.assertRaisesRegex(RuntimeError, "fixture failure"):
                    _write_independent_step([_box(1.0, 1.0, 1.0)], "INCH")
            self.assertEqual([Interface_Static.CVal_s(name) for name in names], ["INCH", "CM"])
        finally:
            for name, value in previous.items():
                Interface_Static.SetCVal_s(name, value)

    def test_mm_cube_expressed_in_inches_does_not_double_scale(self) -> None:
        source = self._inch_cube_fixture(1.0, 1.0 / 25.4)
        body = self.safe.deserialize_native_brep(
            self.safe.import_step_breps(source)[0], "mm"
        )
        self.assertAlmostEqual(body.volume(), 1.0, delta=1e-5)
        lo, hi = body.bounding_box()
        for actual, expected in zip((*lo, *hi), (0., 0., 0., 1., 1., 1.)):
            self.assertAlmostEqual(actual, expected, delta=1e-5)

    def test_tangent_side_edit_replays_extrusion_and_step_geometry(self) -> None:
        sketch = viewer._hist._sketch
        profile = sketch.rectangle(0.0, 0.0, 10.0, 8.0, constrained=False)
        for line, kind in (("l0", "horizontal"), ("l1", "vertical"),
                           ("l2", "horizontal"), ("l3", "vertical")):
            sketch.add_constraint(profile, kind, a=line)
        sketch.add_constraint(profile, "fix", a="p0")
        sketch.add_constraint(profile, "distance", a="l0", value=10.0)
        sketch.add_circle(profile, (5.0, 7.0), 3.0, "large")
        sketch.add_circle(profile, (5.0, 5.0), 1.0, "small")
        profile["construction"] = ["large", "small"]
        for circle in ("large", "small"):
            sketch.add_constraint(profile, "fix", a=circle)
        sketch.add_constraint(profile, "tangent", a="large", b="small", mode="internal", id="c33")
        sketch.add_constraint(profile, "tangent", a="l2", b="small", line_side="right", id="side")
        self.session.apply("sketch", profile)
        source_id = self.session.dag.sketch_node_id()
        self.session.apply("sketch_extrude", {"distance": 2.0, "new_body": True})
        body_id = self.session.dag.active_body_id

        for side, height in (("right", 4.0), ("left", 6.0)):
            with self.subTest(side=side):
                if side == "left":
                    result = self.session.sketch_action(
                        "update_constraint", {"id": "side", "line_side": side}
                    )
                    self.assertTrue(result["ok"], result.get("error"))
                    saved = self.session.save_document()
                    self.session.load_document(saved)
                self.assertEqual(self.session.dag.active_body_id, body_id)
                feature = self.session.dag.nodes[body_id]
                self.assertEqual(feature.params["source_sketch_id"], source_id)
                source = self.session.dag.nodes[source_id].params
                tangent = next(row for row in source["constraints"] if row["id"] == "side")
                self.assertEqual(tangent["line_side"], -1.0 if side == "right" else 1.0)
                self.assertAlmostEqual(source["points"]["p2"][1], height, delta=1e-5)
                exported = self.session.export_step()
                self.assertIn(b"SI_UNIT(.MILLI.,.METRE.)", exported)
                shapes = _read_step_solids(exported)
                self.assertEqual(len(shapes), 1)
                metrics = _metrics(shapes[0])
                self.assertTrue(metrics["valid"])
                self.assertAlmostEqual(metrics["volume"], 20.0 * height, delta=1e-5)
                for actual, expected in zip(metrics["bbox"], (0., 0., 0., 10., height, 2.)):
                    self.assertAlmostEqual(actual, expected, delta=1e-5)
                for actual, expected in zip(metrics["centroid"], (5., height / 2.0, 1.)):
                    self.assertAlmostEqual(actual, expected, delta=1e-5)
                self.assertLess(
                    _symmetric_difference_volume(shapes[0], _box(10.0, height, 2.0)),
                    1e-5,
                )

    def test_independent_box_cylinder_and_cut_import_as_valid_native_solids(self) -> None:
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder

        cylinder = BRepPrimAPI_MakeCylinder(3.0, 8.0).Shape()
        fixtures = (
            (_box(10.0, 20.0, 30.0), 6000.0, (0.0, 0.0, 0.0, 10.0, 20.0, 30.0)),
            (cylinder, 72.0 * math.pi, (-3.0, -3.0, 0.0, 3.0, 3.0, 8.0)),
            (_mechanical_cut(), 4000.0 - 90.0 * math.pi, (0.0, 0.0, 0.0, 20.0, 20.0, 10.0)),
        )
        for shape, expected_volume, expected_bbox in fixtures:
            with self.subTest(shape=shape.ShapeType()):
                source = _write_independent_step([shape])
                encoded = self.safe.import_step_breps(source)
                self.assertEqual(len(encoded), 1)
                body = self.safe.deserialize_native_brep(encoded[0], "mm")
                self.assertEqual(body.backend, "occt")
                self.assertTrue(body.native_exact)
                self.assertTrue(body.is_manifold_solid())
                self.assertAlmostEqual(body.volume(), expected_volume, delta=1e-4)
                lo, hi = body.bounding_box()
                actual_bbox = (*lo, *hi)
                for actual, expected in zip(actual_bbox, expected_bbox):
                    self.assertAlmostEqual(actual, expected, delta=1e-5)

    def test_translated_multi_solids_and_true_inch_units_normalize_to_mm(self) -> None:
        first = _box(10.0, 20.0, 30.0)
        second = _translated(first, (100.0, -20.0, 5.0))
        self.assertFalse(second.Location().IsIdentity())
        source = _write_independent_step([first, second])
        encoded = self.safe.import_step_breps(source)
        self.assertEqual(len(encoded), 2)
        solids = [self.safe.deserialize_native_brep(item, "mm") for item in encoded]
        self.assertTrue(all(body.raw.Location().IsIdentity() for body in solids))
        boxes = [body.bounding_box() for body in solids]
        expected = [
            ((0.0, 0.0, 0.0), (10.0, 20.0, 30.0)),
            ((100.0, -20.0, 5.0), (110.0, 0.0, 35.0)),
        ]
        for actual, wanted in zip(boxes, expected):
            for actual_point, wanted_point in zip(actual, wanted):
                for actual_value, wanted_value in zip(actual_point, wanted_point):
                    self.assertAlmostEqual(actual_value, wanted_value, delta=1e-5)

        inch_source = self._inch_cube_fixture(25.4, 1.0)
        self.assertIn(b"CONVERSION_BASED_UNIT('INCH'", inch_source)
        inch_brep = self.safe.deserialize_native_brep(
            self.safe.import_step_breps(inch_source)[0], "mm"
        )
        self.assertAlmostEqual(inch_brep.volume(), 25.4**3, delta=1e-3)
        lo, hi = inch_brep.bounding_box()
        for actual, expected_value in zip((*lo, *hi), (0.0, 0.0, 0.0, 25.4, 25.4, 25.4)):
            self.assertAlmostEqual(actual, expected_value, delta=1e-5)

    def test_modeling_capture_save_reopen_and_undo_keep_native_shapes_and_ids(self) -> None:
        raw_step = _write_independent_step(
            [_box(10.0, 10.0, 10.0), _box(10.0, 10.0, 10.0, origin=(5.0, 0.0, 0.0))]
        )
        self.session.open_step(raw_step)
        del raw_step
        creator_ids = list(self.session.dag.bodies)
        self.assertEqual(creator_ids, ["n1", "n2"])
        self.assertEqual([self.session.dag.nodes[nid].op for nid in creator_ids], ["import_step"] * 2)

        with patch.object(self.safe, "usd_brep_available", return_value=True), patch.object(
            self.safe, "require_kernel", side_effect=AssertionError("native STEP body was converted")
        ):
            self.session.apply("translate", {"offset": [2.0, 0.0, 0.0]})
            moved = self.session.dag.bodies["n2"]
            self.assertEqual(moved.backend, "occt")
            self.assertTrue(moved.native_exact)
            self.assertAlmostEqual(moved.bounding_box()[0][0], 7.0, delta=1e-5)
            self.session.undo()
            self.assertAlmostEqual(self.session.dag.bodies["n2"].bounding_box()[0][0], 5.0, delta=1e-5)
            self.session.redo()
            self.assertAlmostEqual(self.session.dag.bodies["n2"].bounding_box()[0][0], 7.0, delta=1e-5)
            self.session.apply(
                "combine",
                {
                    "operation": "union",
                    "target_body_id": "n1",
                    "tool_body_ids": ["n2"],
                    "keep_tools": True,
                },
            )
        combined = self.session.dag.bodies["n1"]
        self.assertEqual(combined.backend, "occt")
        self.assertTrue(combined.native_exact)
        self.assertAlmostEqual(combined.volume(), 1700.0, delta=1e-4)
        self.session.capture_component({"id": "captured", "body_id": "n1"})
        document = self.session.save_document()
        self.assertEqual([row["id"] for row in document["history"][:2]], creator_ids)
        self.assertTrue(all(row["op"] == "import_step" for row in document["history"][:2]))
        self.assertEqual(document["components"][0]["body_id"], "n1")
        self.assertTrue(all("brep" in row["params"] for row in document["history"][:2]))
        self.assertFalse(any("path" in row["params"] for row in document["history"][:2]))

        reopened = Session(document_backup_path=Path(self.temporary.name) / "other-backup.json")
        reopened.load_document(json.loads(json.dumps(document)))
        self.assertEqual(list(reopened.dag.bodies), ["n1", "n2"])
        self.assertEqual(reopened.components["captured"]["body_id"], "n1")
        self.assertEqual(reopened.dag.bodies["n1"].backend, "occt")
        self.assertTrue(reopened.dag.bodies["n1"].native_exact)

    def test_export_after_imported_union_handles_connected_and_disjoint_solids(self) -> None:
        from OCP.TopAbs import TopAbs_ShapeEnum

        cases = (
            (
                5.0,
                (TopAbs_ShapeEnum.TopAbs_SOLID, TopAbs_ShapeEnum.TopAbs_COMPOUND, TopAbs_ShapeEnum.TopAbs_COMPSOLID),
                1,
                1500.0,
                (0.0, 0.0, 0.0, 15.0, 10.0, 10.0),
                7.5,
            ),
            (
                20.0,
                (TopAbs_ShapeEnum.TopAbs_COMPOUND, TopAbs_ShapeEnum.TopAbs_COMPSOLID),
                2,
                2000.0,
                (0.0, 0.0, 0.0, 30.0, 10.0, 10.0),
                15.0,
            ),
        )
        for offset, expected_types, expected_count, expected_volume, expected_bbox, expected_x in cases:
            with self.subTest(offset=offset):
                session = Session(
                    document_backup_path=Path(self.temporary.name) / f"union-{offset}-backup.json"
                )
                session.open_step(
                    _write_independent_step(
                        [
                            _box(10.0, 10.0, 10.0),
                            _box(10.0, 10.0, 10.0, origin=(offset, 0.0, 0.0)),
                        ]
                    )
                )
                session.apply(
                    "combine",
                    {
                        "operation": "union",
                        "target_body_id": "n1",
                        "tool_body_ids": ["n2"],
                        "keep_tools": False,
                    },
                )
                combined = session.dag.bodies["n1"]
                self.assertIn(combined.raw.ShapeType(), expected_types)

                exported = session.export_step("active")
                self.assertIn(b"SI_UNIT(.MILLI.,.METRE.)", exported)
                shapes = _read_step_solids(exported)
                self.assertEqual(len(shapes), expected_count)
                metrics = [_metrics(shape) for shape in shapes]
                self.assertTrue(all(metric["valid"] for metric in metrics))
                self.assertAlmostEqual(
                    sum(metric["volume"] for metric in metrics), expected_volume, delta=1e-4
                )
                actual_bbox = (
                    min(metric["bbox"][0] for metric in metrics),
                    min(metric["bbox"][1] for metric in metrics),
                    min(metric["bbox"][2] for metric in metrics),
                    max(metric["bbox"][3] for metric in metrics),
                    max(metric["bbox"][4] for metric in metrics),
                    max(metric["bbox"][5] for metric in metrics),
                )
                for actual, expected in zip(actual_bbox, expected_bbox):
                    self.assertAlmostEqual(actual, expected, delta=1e-5)
                weighted_x = sum(metric["volume"] * metric["centroid"][0] for metric in metrics)
                self.assertAlmostEqual(weighted_x / expected_volume, expected_x, delta=1e-5)

    def test_app_export_preserves_count_bbox_volume_centroid_validity_and_mm(self) -> None:
        self.session.open_step(
            _write_independent_step(
                [_box(10.0, 10.0, 10.0), _box(10.0, 10.0, 10.0, origin=(20.0, 0.0, 0.0))]
            )
        )
        self.session.capture_component({"id": "assembly_only"})
        self.assertIsNotNone(self.session.assembly)
        self.session.select_body("n1")
        active_step = self.session.export_step("active")
        active_solids = _read_step_solids(active_step)
        self.assertEqual(len(active_solids), 1)
        self.assertIn(b"SI_UNIT(.MILLI.,.METRE.)", active_step)
        active_metrics = _metrics(active_solids[0])
        self.assertTrue(active_metrics["valid"])
        self.assertAlmostEqual(active_metrics["volume"], 1000.0, delta=1e-4)
        for actual, expected in zip(active_metrics["bbox"], (0.0, 0.0, 0.0, 10.0, 10.0, 10.0)):
            self.assertAlmostEqual(actual, expected, delta=1e-5)
        for actual, expected in zip(active_metrics["centroid"], (5.0, 5.0, 5.0)):
            self.assertAlmostEqual(actual, expected, delta=1e-5)

        all_step = self.session.export_step("all")
        all_solids = _read_step_solids(all_step)
        self.assertEqual(len(all_solids), 2)
        self.assertIn(b"SI_UNIT(.MILLI.,.METRE.)", all_step)
        metrics = sorted((_metrics(shape) for shape in all_solids), key=lambda item: item["bbox"][0])
        for actual, origin_x in zip(metrics, (0.0, 20.0)):
            self.assertTrue(actual["valid"])
            self.assertAlmostEqual(actual["volume"], 1000.0, delta=1e-4)
            expected_bbox = (origin_x, 0.0, 0.0, origin_x + 10.0, 10.0, 10.0)
            for value, expected in zip(actual["bbox"], expected_bbox):
                self.assertAlmostEqual(value, expected, delta=1e-5)
            for value, expected in zip(actual["centroid"], (origin_x + 5.0, 5.0, 5.0)):
                self.assertAlmostEqual(value, expected, delta=1e-5)

    def test_app_export_roundtrips_cylinder_cut_and_inch_import_in_mm(self) -> None:
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder

        cases = (
            (
                BRepPrimAPI_MakeCylinder(3.0, 8.0).Shape(),
                72.0 * math.pi,
                (-3.0, -3.0, 0.0, 3.0, 3.0, 8.0),
                (0.0, 0.0, 4.0),
            ),
            (
                _mechanical_cut(),
                4000.0 - 90.0 * math.pi,
                (0.0, 0.0, 0.0, 20.0, 20.0, 10.0),
                (10.0, 10.0, 5.0),
            ),
        )
        for shape, expected_volume, expected_bbox, expected_centroid in cases:
            with self.subTest(shape=shape.ShapeType()):
                self.session.open_step(_write_independent_step([shape]))
                exported = self.session.export_step("active")
                self.assertIn(b"SI_UNIT(.MILLI.,.METRE.)", exported)
                solids = _read_step_solids(exported)
                self.assertEqual(len(solids), 1)
                metrics = _metrics(solids[0])
                self.assertTrue(metrics["valid"])
                self.assertAlmostEqual(metrics["volume"], expected_volume, delta=1e-4)
                for actual, expected in zip(metrics["bbox"], expected_bbox):
                    self.assertAlmostEqual(actual, expected, delta=1e-5)
                for actual, expected in zip(metrics["centroid"], expected_centroid):
                    self.assertAlmostEqual(actual, expected, delta=1e-5)

        inch_source = self._inch_cube_fixture(25.4, 1.0)
        self.session.open_step(inch_source)
        exported_inches = self.session.export_step("active")
        self.assertIn(b"SI_UNIT(.MILLI.,.METRE.)", exported_inches)
        inch_shapes = _read_step_solids(exported_inches)
        self.assertEqual(len(inch_shapes), 1)
        inch_metrics = _metrics(inch_shapes[0])
        self.assertTrue(inch_metrics["valid"])
        self.assertAlmostEqual(inch_metrics["volume"], 25.4**3, delta=1e-3)
        for actual, expected in zip(inch_metrics["bbox"], (0.0, 0.0, 0.0, 25.4, 25.4, 25.4)):
            self.assertAlmostEqual(actual, expected, delta=1e-5)

    def test_open_step_marks_imported_document_modified(self) -> None:
        opened = self.session.open_step(_write_independent_step([_box(2.0, 3.0, 4.0)]))
        self.assertEqual(opened["document_status"]["state"], "modified")
        self.assertIsNone(opened["document_status"]["checksum"])

    def test_failed_parse_replay_surface_and_oversize_are_atomic_with_backup(self) -> None:
        self.session.apply(
            "box",
            {"origin": [0.0, 0.0, 0.0], "length": 10.0, "width": 10.0, "height": 10.0},
        )
        self.session.apply("translate", {"offset": [2.0, 0.0, 0.0]})
        self.session.undo()
        self.session.assembly_action("revolute")
        self.session.save_document_to_backup()
        before = self.session.save_document()
        backup_before = self.session.document_backup_path.read_bytes()
        surface_step = _write_independent_step([_box(1.0, 1.0, 1.0), _open_face()])
        bad_inputs = (
            (b"not a STEP file", "malformed"),
            (surface_step, "open surface"),
            (b"x" * (8 * 1024 * 1024 + 1), "oversize"),
        )
        self.assertTrue(before["components"])
        self.assertIsNotNone(before["assembly"])
        self.assertTrue(before["undo_redo"]["undo"])
        self.assertTrue(before["undo_redo"]["redo"])
        for data, label in bad_inputs:
            with self.subTest(input=label), self.assertRaises(StepError):
                self.session.open_step(data)
            self.assertEqual(self.session.save_document(), before)
            self.assertEqual(self.session.document_backup_path.read_bytes(), backup_before)

        count_limited_step = _write_independent_step(
            [_box(1.0, 1.0, 1.0), _box(1.0, 1.0, 1.0, origin=(2.0, 0.0, 0.0))]
        )
        with patch.object(self.safe, "MAX_STEP_SOLIDS", 1):
            with self.assertRaises(self.safe.StepImportError):
                self.safe.import_step_breps(count_limited_step)
        self.assertEqual(self.session.save_document(), before)
        self.assertEqual(self.session.document_backup_path.read_bytes(), backup_before)

        valid_step = _write_independent_step([_box(2.0, 2.0, 2.0)])
        with patch.object(viewer, "_fresh_dag", side_effect=RuntimeError("candidate replay failed")):
            with self.assertRaises(StepError):
                self.session.open_step(valid_step)
        self.assertEqual(self.session.save_document(), before)
        self.assertEqual(self.session.document_backup_path.read_bytes(), backup_before)

    def test_invalid_embedded_import_history_is_rejected_atomically(self) -> None:
        self.session.apply(
            "box",
            {"origin": [0.0, 0.0, 0.0], "length": 3.0, "width": 4.0, "height": 5.0},
        )
        self.session.save_document_to_backup()
        before = self.session.save_document()
        backup_before = self.session.document_backup_path.read_bytes()

        def node(node_id, payload, units="mm", parents=None):
            return {
                "id": node_id,
                "op": "import_step",
                "params": {"brep": payload, "units": units, "new_body": True},
                "query": None,
                "parents": parents or [],
            }

        def document(history):
            encoded, _ = viewer._encode_document_v2(
                {
                    "format": viewer.DOCUMENT_FORMAT,
                    "name": "Invalid embedded STEP",
                    "units": "mm",
                    "material": dict(viewer.DEFAULT_MATERIAL),
                    "history": history,
                    "components": [],
                    "assembly": None,
                    "undo_redo": {"version": 1, "undo": [], "redo": []},
                }
            )
            return encoded

        oversized = self.safe.MAX_EMBEDDED_BREP_BYTES + 1
        aggregate_part = self.safe.MAX_EMBEDDED_BREP_BYTES // 2 + 1
        cases = (
            ("wrong units", [node("n1", "dGVzdA==", units="inch")]),
            ("invalid base64", [node("n1", "%%%not-base64%%")]),
            ("invalid BRep", [node("n1", base64.b64encode(b"not a BRep").decode("ascii"))]),
            (
                "per-body size",
                [node("n1", base64.b64encode(b"x" * oversized).decode("ascii"))],
            ),
            (
                "total embedded size",
                [
                    node("n1", base64.b64encode(b"x" * aggregate_part).decode("ascii")),
                    node(
                        "n2",
                        base64.b64encode(b"x" * aggregate_part).decode("ascii"),
                        parents=["n1"],
                    ),
                ],
            ),
            (
                "body count",
                [
                    node(f"n{index}", "dGVzdA==", parents=[] if index == 1 else [f"n{index - 1}"])
                    for index in range(1, self.safe.MAX_STEP_SOLIDS + 2)
                ],
            ),
        )
        for label, history in cases:
            with self.subTest(history=label), self.assertRaises(viewer._hist.HistoryReplayError):
                self.session.load_document(document(history))
            self.assertEqual(self.session.save_document(), before)
            self.assertEqual(self.session.document_backup_path.read_bytes(), backup_before)

    def test_export_empty_and_non_native_shapes_fail_without_tessellation(self) -> None:
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox

        with self.assertRaises(self.safe.StepExportError):
            self.safe.export_step_bytes([])
        with self.assertRaisesRegex(self.safe.StepExportError, "not a native OCCT shape"):
            self.safe.export_step_bytes([self.safe.Solid("usd-brep", object())])
        native = self.safe.Solid("occt", BRepPrimAPI_MakeBox(1.0, 1.0, 1.0).Shape())
        exported = self.safe.export_step_bytes([native])
        self.assertIn(b"SI_UNIT(.MILLI.,.METRE.)", exported)


@unittest.skipUnless(viewer._hist._load_safe().occt_available(), "OCP is required")
class StepHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.session = Session(
            document_backup_path=Path(self.temporary.name) / "last-saved-document.cadworkbench.json"
        )
        self.session_patch = patch.object(viewer, "SESSION", self.session)
        self.session_patch.start()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.session_patch.stop()
        self.temporary.cleanup()

    def test_body_ignoring_routes_drain_before_dispatch(self):
        drain_body = viewer.Handler._drain_request_body
        for route, method in (("/api/document/recover", "recover_document"),
                              ("/api/document/save", "save_document_to_backup")):
            for body in (b"", b"{}", b"ignored non-JSON request body"):
                consumed = threading.Event()
                def drain(handler, path):
                    drain_body(handler, path)
                    self.assertEqual(handler._request_body, body)
                    consumed.set()
                def dispatch():
                    self.assertTrue(consumed.is_set())
                    return b'{"ok":true}' if method == "save_document_to_backup" else {"ok": True}
                with self.subTest(route=route, body=body), \
                        patch.object(viewer.Handler, "_drain_request_body", autospec=True, side_effect=drain), \
                        patch.object(viewer.Handler, "_read_json", side_effect=AssertionError("route must ignore the body")), \
                        patch.object(self.session, method, side_effect=dispatch) as action:
                    self.assertEqual(json.loads(self._post_http(route, body)), {"ok": True})
                    action.assert_called_once_with()
            for length in ("not-a-length", str(viewer.MAX_DOCUMENT_BYTES + 1)):
                with self.subTest(route=route, length=length), patch.object(self.session, method) as action:
                    connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=15)
                    try:
                        connection.request("POST", route, headers={"Content-Length": length})
                        response = connection.getresponse()
                        self.assertEqual(response.status, 400)
                        self.assertEqual(json.loads(response.read())["code"], "invalid_document")
                    finally:
                        connection.close()
                    action.assert_not_called()

    def test_predispatch_preferences_errors_preserve_error_envelope(self):
        for length in ("not-a-length", str(viewer.MAX_PREFERENCE_BYTES + 1), "0"):
            with self.subTest(length=length), \
                    patch.object(self.session, "fail_payload", side_effect=AssertionError("preferences must not use session errors")), \
                    patch.object(viewer, "_write_locale_preference") as persist:
                connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=15)
                try:
                    connection.request("POST", "/api/preferences", headers={"Content-Length": length})
                    response = connection.getresponse()
                    self.assertEqual(response.status, 400)
                    payload = json.loads(response.read())
                    self.assertEqual(set(payload), {"ok", "error"})
                    self.assertFalse(payload["ok"])
                finally:
                    connection.close()
                persist.assert_not_called()

    def _post_http(
        self,
        path: str,
        body: bytes = b"{}",
        content_type: str = "application/json",
    ) -> bytes:
        request = Request(
            f"{self.base_url}{path}",
            data=body,
            headers={"Content-Type": content_type},
            method="POST",
        )
        with urlopen(request, timeout=15) as response:
            self.assertEqual(response.status, 200)
            return response.read()

    def _assert_cumulative_volumes(self, expected: dict[str, float]) -> None:
        self.assertEqual(set(self.session.dag.bodies), set(expected))
        for body_id, volume in expected.items():
            self.assertAlmostEqual(self.session.dag.bodies[body_id].volume(), volume, delta=1e-5)

    def _load_and_combine_cumulative_fixture(self) -> None:
        document = json.loads(CUMULATIVE_FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(document["version"], 1)
        self.session.load_document(document)
        self._assert_cumulative_volumes({"n1": 8.0, "n3": 80.0, "n4": 8.0})

        edited = self.session.sketch_action(
            "set_parameter", {"name": "width", "expression": "12"}
        )
        self.assertTrue(edited["ok"], edited.get("error"))
        self.assertEqual(self.session.dag.nodes["n3"].params["source_sketch_id"], "n2")
        self._assert_cumulative_volumes({"n1": 8.0, "n3": 96.0, "n4": 8.0})

        self.session.select_body("n3")
        combined = self.session.apply(
            "combine",
            {
                "operation": "difference",
                "target_body_id": "n3",
                "tool_body_ids": ["n4"],
                "keep_tools": False,
            },
        )
        self.assertTrue(combined["ok"], combined.get("error"))
        self._assert_cumulative_volumes({"n1": 8.0, "n3": 88.0})

        self.session.undo()
        self._assert_cumulative_volumes({"n1": 8.0, "n3": 96.0, "n4": 8.0})
        self.session.redo()
        self._assert_cumulative_volumes({"n1": 8.0, "n3": 88.0})
        self.assertEqual(self.session.dag.nodes["n3"].params["source_sketch_id"], "n2")

    def _capture_driven_cumulative_assembly(self) -> None:
        self.session.capture_component(
            {"id": "unrelated_root", "name": "Unrelated root", "body_id": "n1"}
        )
        self.session.capture_component(
            {
                "id": "combined_child",
                "name": "Combined child",
                "body_id": "n3",
                "parent": "unrelated_root",
                "joint_id": "root_slider",
                "kind": "prismatic",
                "origin": [0.0, 0.0, 0.0],
                "axis": [0.0, 0.0, 1.0],
                "lower": -5.0,
                "upper": 5.0,
            }
        )
        self.session.assembly_action(
            "drive",
            {
                "joint": "root_slider",
                "axis": "distance",
                "start": 0.0,
                "end": 3.0,
                "steps": 2,
            },
        )
        snapshot = self.session.mcp_snapshot()
        self.assertEqual(snapshot["assembly"]["joints"][0]["configuration"], [3.0])
        parts = {part["id"]: part["pose_matrix"] for part in snapshot["assembly"]["parts"]}
        for actual, expected in zip(
            (parts["combined_child"][index][3] for index in range(3)),
            (0.0, 0.0, 3.0),
        ):
            self.assertAlmostEqual(actual, expected, delta=1e-6)
        self.assertEqual(
            {part["id"] for part in snapshot["assembly"]["parts"]},
            {"unrelated_root", "combined_child"},
        )

    def _save_document_file(self, filename: str) -> bytes:
        downloaded = self._post_http("/api/document/save")
        path = Path(self.temporary.name) / filename
        path.write_bytes(downloaded)
        actual_file_bytes = path.read_bytes()
        self.assertEqual(actual_file_bytes, downloaded)
        self.assertEqual(self.session.document_backup_path.read_bytes(), downloaded)
        return actual_file_bytes

    def _export_step(self, scope: str | None = None) -> bytes:
        suffix = f"?scope={scope}" if scope else ""
        with urlopen(f"{self.base_url}/api/step/export{suffix}", timeout=15) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get_content_type(), "application/step")
            return response.read()

    def _assert_step_matches(self, exported: bytes, expected_solids: list[dict]) -> None:
        actual_solids = _read_step_solids(exported)
        self.assertEqual(len(actual_solids), len(expected_solids))
        expected_sorted = sorted(expected_solids, key=lambda row: row["bbox"][0])
        actual_sorted = sorted(actual_solids, key=lambda shape: _metrics(shape)["bbox"][0])
        self.assertIn(b"SI_UNIT(.MILLI.,.METRE.)", exported)
        for actual_shape, expected in zip(actual_sorted, expected_sorted):
            metrics = _metrics(actual_shape)
            self.assertTrue(metrics["valid"])
            self.assertAlmostEqual(metrics["volume"], expected["volume"], delta=1e-5)
            for actual, wanted in zip(metrics["bbox"], expected["bbox"]):
                self.assertAlmostEqual(actual, wanted, delta=1e-5)
            for actual, wanted in zip(metrics["centroid"], expected["centroid"]):
                self.assertAlmostEqual(actual, wanted, delta=1e-5)
            self.assertLess(
                _symmetric_difference_volume(actual_shape, expected["shape"]), 1e-5
            )

    def test_configured_selected_face_hole_and_cosmetic_thread_step_contract(self) -> None:
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
        from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

        def rows(diameter, depth):
            return [{"name": name, "type": "number", "unit": "mm", "expression": str(value)}
                    for name, value in (("bore", diameter), ("drill_depth", depth))]

        self.session.apply("box", {
            "origin": [20., 0., 0.], "length": 2., "width": 2., "height": 2.,
        })
        root_id = self.session.dag.active_body_id
        self.session.parameters_action("replace", {"rows": rows(2., 1.)})
        self.session.apply("plane_offset", {
            "reference_mode": "plane", "plane_ref": "world-xy", "distance": 5.,
        })
        plane_ref = self.session.dag.plane["ref"]
        profile = viewer._hist._sketch.rectangle(0., 0., 12., 4., plane=dict(self.session.dag.plane))
        profile["plane_ref"] = plane_ref
        self.session.apply("sketch", profile)
        sketch_id = self.session.dag.sketch_node_id()
        self.session.apply("sketch_extrude", {"distance": 2., "new_body": True})
        plate_id = self.session.dag.active_body_id
        self.session.apply("box", {
            "origin": [1., 1., 5.], "length": 2., "width": 2., "height": 2., "new_body": True,
        })
        tool_id = self.session.dag.active_body_id
        self.session.apply("combine", {
            "operation": "difference", "target_body_id": plate_id,
            "tool_body_ids": [tool_id], "keep_tools": False,
        })
        self.session.select_body(plate_id)
        top = next(surface for surface in self.session.dag.mesh["face_surfaces"]
                   if surface["kind"] == "plane" and surface["normal"][2] > .99)
        self.session.select("face", top["id"], plate_id, [8., 2., 7.])
        self.session.apply("hole", {"diameter": "bore", "depth": "drill_depth"})
        hole_id = self.session.dag.order[-1]
        self.assertEqual(self.session.dag.nodes[hole_id].query["kind"], "planar_face")
        feature_ids = self.session.dag.order.copy()

        def assert_geometry(diameter, depth):
            removed = math.pi * (diameter / 2.) ** 2 * depth
            volume = 88. - removed
            self._assert_cumulative_volumes({root_id: 8., plate_id: volume})
            self.assertEqual(self.session.dag.order, feature_ids)
            self.assertEqual(self.session.dag.nodes[plate_id].params["source_sketch_id"], sketch_id)
            self.assertEqual(self.session.dag.nodes[sketch_id].params["plane_ref"], plane_ref)
            plate = BRepAlgoAPI_Cut(_box(12., 4., 2., origin=(0., 0., 5.)),
                                      _box(2., 2., 2., origin=(1., 1., 5.))).Shape()
            cylinder = BRepPrimAPI_MakeCylinder(
                gp_Ax2(gp_Pnt(8., 2., 7.), gp_Dir(0., 0., -1.)), diameter / 2., depth,
            ).Shape()
            expected = [
                {"shape": BRepAlgoAPI_Cut(plate, cylinder).Shape(), "volume": volume,
                 "bbox": (0., 0., 5., 12., 4., 7.),
                 "centroid": ((560. - removed * 8.) / volume, 2.,
                              (528. - removed * (7. - depth / 2.)) / volume)},
                {"shape": _box(2., 2., 2., origin=(20., 0., 0.)), "volume": 8.,
                 "bbox": (20., 0., 0., 22., 2., 2.), "centroid": (21., 1., 1.)},
            ]
            exported = self._export_step("all")
            self._assert_step_matches(exported, expected)
            return exported

        assert_geometry(2., 1.)
        self.session.select_body(root_id)
        for name in ("SMALL", "LARGE"):
            self.session.parameters_action("add_configuration", {"id": name, "rows": rows(2., 1.)})
        for target, values in (("bore", {"SMALL": "1.6", "LARGE": "2.5"}),
                               ("drill_depth", {"SMALL": ".75", "LARGE": "1.5"})):
            self.session.parameters_action("configure_column", {
                "kind": "user", "target": target, "unit": "mm", "values": values,
            })
        self.session.parameters_action("configure_column", {
            "kind": "feature", "target": {"node_id": hole_id, "field": "depth"}, "unit": "mm",
            "values": {"SMALL": ".5", "LARGE": "drill_depth"},
        })
        self.session.parameters_action("activate_configuration", {"id": "SMALL"})
        assert_geometry(1.6, .5)
        self.session.parameters_action("activate_configuration", {"id": "LARGE"})
        assert_geometry(2.5, 1.5)
        self.session.undo()
        self.assertEqual(self.session.dag.configurations()["active_id"], "SMALL")
        assert_geometry(1.6, .5)
        self.session.redo()
        self.assertEqual(self.session.dag.active_body_id, root_id)
        assert_geometry(2.5, 1.5)
        before = self.session.save_document()
        with self.assertRaises((ValueError, RuntimeError)):
            self.session.parameters_action("add_configuration", {"id": "INVALID", "rows": rows(0., 1.)})
        self.assertEqual(self.session.save_document(), before)
        with self.assertRaises((ValueError, RuntimeError)):
            self.session.parameters_action("configure_column", {
                "kind": "feature", "target": {"node_id": hole_id, "field": "depth"}, "unit": "mm",
                "values": {"SMALL": 0},
            })
        self.assertEqual(self.session.save_document(), before)

        self.session.select_body(plate_id)
        cylinder = next(surface for surface in self.session.dag.mesh["face_surfaces"]
                        if surface["kind"] == "cylinder")
        point = [cylinder["axis_origin"][i]
                 + cylinder["axis_direction"][i] * (cylinder["v_min"] + cylinder["extent"] / 2.)
                 + cylinder["radial_x"][i] * cylinder["radius"] for i in range(3)]
        self.session.select("face", cylinder["id"], plate_id, point)
        self.session.apply("thread", {
            "designation": "M3x0.5", "mode": "cosmetic", "fit_class": "6H",
            "full_length": False, "length": "drill_depth",
        })
        thread_id = self.session.dag.order[-1]
        feature_ids.append(thread_id)
        self.assertEqual(self.session.dag.body_meshes[plate_id]["thread_callouts"][-1]["length"], 1.5)
        self.assertTrue(self.session.dag.body_meshes[plate_id]["thread_overlays"])
        self.session.undo()
        self.assertEqual(self.session.dag.order, feature_ids[:-1])
        self.assertFalse(self.session.dag.body_meshes[plate_id]["thread_callouts"])
        self.session.redo()
        self.session.select_body(root_id)
        exported = assert_geometry(2.5, 1.5)
        self.assertNotIn(b"M3x0.5", exported)
        self.assertNotIn(b"thread_callouts", exported)
        saved_file = self._save_document_file("configured-hole-thread.json")
        self.session.select_body(plate_id)
        self._post_http("/api/document/import", saved_file)
        self.assertEqual(self.session.dag.active_body_id, root_id)
        self.assertEqual(self.session.dag.configurations(), {"active_id": "LARGE", "ids": ["SMALL", "LARGE"]})
        self.assertEqual(self.session.save_document(), json.loads(saved_file))
        assert_geometry(2.5, 1.5)
        before = self.session.payload()
        with self.assertRaises(HTTPError):
            self._post_http("/api/step/import", b"invalid STEP", content_type="application/step")
        after = self.session.payload()
        for key in ("bodies", "history", "works", "parameters", "configurations", "configuration_columns", "active_body_id", "undo_redo"):
            self.assertEqual(after[key], before[key], key)
        self.assertEqual(self.session.document_backup_path.read_bytes(), saved_file)
        self._post_http("/api/step/import", exported, content_type="application/step")
        self.assertTrue(all(node.op == "import_step" for node in self.session.dag.nodes.values()))
        self.assertEqual(len(self.session.dag.bodies), 2)
        self.assertEqual(self.session.dag.configurations(), {"active_id": None, "ids": []})
        self.assertEqual(self.session.payload()["configuration_columns"], {"user": [], "feature": []})
        for mesh in self.session.dag.body_meshes.values():
            self.assertFalse(mesh["thread_callouts"])
            self.assertFalse(mesh["thread_overlays"])
        self.assertEqual(self.session.document_backup_path.read_bytes(), saved_file)

    def test_configured_exact_annulus_plane_and_step_contract(self) -> None:
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
        from OCP.GeomAbs import GeomAbs_Cylinder
        from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

        self.session.apply("box", {"origin": [100., 0., 0.], "length": 2., "width": 2., "height": 2.})
        root_id = self.session.dag.active_body_id
        rows = [{"name": "depth", "type": "number", "unit": "mm", "expression": "2"}]
        self.session.parameters_action("replace", {"rows": rows})
        self.session.apply("plane_offset", {"reference_mode": "plane", "plane_ref": "world-xy", "distance": 5.})
        plane = copy.deepcopy(self.session.dag.plane)
        profile = viewer._hist._sketch.empty_sketch(plane)
        profile["plane_ref"] = plane["ref"]
        viewer._hist._sketch.add_circle(profile, [0., 0.], 3., "outer")
        viewer._hist._sketch.add_circle(profile, [0., 0.], 1., "inner")
        self.session.apply("sketch", profile)
        self.session.apply("sketch_extrude", {"distance": "depth", "new_body": True})
        annulus_id = self.session.dag.active_body_id
        order = self.session.dag.order.copy()
        for ident in ("SMALL", "LARGE"):
            self.session.parameters_action("add_configuration", {"id": ident, "rows": rows})
        self.session.parameters_action("configure_column", {
            "kind": "feature", "target": {"node_id": annulus_id, "field": "distance"}, "unit": "mm",
            "values": {"SMALL": "depth", "LARGE": "depth*2"},
        })
        self.session.select_body(root_id)

        def assert_geometry(height):
            self.assertEqual(self.session.dag.order, order)
            self.assertEqual(self.session.dag.active_body_id, root_id)
            body = self.session.dag.bodies[annulus_id]
            self.assertEqual(body.backend, "occt")
            self.assertEqual(sum(BRepAdaptor_Surface(face).GetType() == GeomAbs_Cylinder
                                 for face in self.session.dag.safe._occt_faces(body.raw)), 2)
            self._assert_cumulative_volumes({root_id: 8., annulus_id: 8. * math.pi * height})
            axis = gp_Ax2(gp_Pnt(0., 0., 5.), gp_Dir(0., 0., 1.))
            oracle = BRepAlgoAPI_Cut(BRepPrimAPI_MakeCylinder(axis, 3., height).Shape(),
                                    BRepPrimAPI_MakeCylinder(axis, 1., height).Shape()).Shape()
            exported = self._export_step("all")
            self._assert_step_matches(exported, [
                {"shape": _box(2., 2., 2., origin=(100., 0., 0.)), "volume": 8.,
                 "bbox": (100., 0., 0., 102., 2., 2.), "centroid": (101., 1., 1.)},
                {"shape": oracle, "volume": 8. * math.pi * height,
                 "bbox": (-3., -3., 5., 3., 3., 5. + height), "centroid": (0., 0., 5. + height / 2.)},
            ])
            return exported

        self.session.parameters_action("activate_configuration", {"id": "SMALL"})
        assert_geometry(2.)
        self.session.parameters_action("activate_configuration", {"id": "LARGE"})
        assert_geometry(4.)
        self.session.undo()
        assert_geometry(2.)
        self.session.redo()
        assert_geometry(4.)
        saved = self._save_document_file("configured-exact-annulus.json")
        self._post_http("/api/document/import", saved)
        exported = assert_geometry(4.)
        self._post_http("/api/step/import", exported, content_type="application/step")
        self.assertTrue(all(node.op == "import_step" for node in self.session.dag.nodes.values()))
        self.assertEqual(len(self.session.dag.bodies), 2)
        self.assertEqual(self.session.dag.configurations(), {"active_id": None, "ids": []})

    def test_configured_general_counterbore_pattern_preserves_native_step(self) -> None:
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
        from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

        def rows(diameter, count):
            return [{"name": "bore", "type": "number", "unit": "mm", "expression": str(diameter)},
                    {"name": "copies", "type": "number", "unit": "", "expression": str(count)}]

        for compute in ("adjust", "identical"):
            with self.subTest(compute=compute):
                self.session.open_step(_write_independent_step([_box(40., 20., 10.)]))
                body_id = self.session.dag.active_body_id
                self.session.parameters_action("replace", {"rows": rows(2, 3)})
                self.session.apply("hole", {"origin": [5., 5., 10.], "direction": [0., 0., -1.],
                    "diameter": "bore", "depth": 3., "style": "counterbore",
                    "counterbore_diameter": 8., "counterbore_depth": 1.})
                seed = self.session.dag.order[-1]
                self.session.apply("pattern_feature", {"seed_feature_id": seed, "layout": "linear",
                    "count": "copies", "spacing": 8., "direction": [1., 0., 0.], "compute": compute})
                order = self.session.dag.order.copy()
                for name, diameter, count in (("SMALL", 2, 3), ("LARGE", 4, 4)):
                    self.session.parameters_action("add_configuration", {"id": name, "rows": rows(diameter, count)})

                def assert_geometry(diameter, count):
                    shape = _box(40., 20., 10.)
                    for index in range(count):
                        axis = gp_Ax2(gp_Pnt(5.+8.*index, 5., 10.), gp_Dir(0., 0., -1.))
                        for radius, depth in ((diameter/2., 3.), (4., 1.)):
                            shape = BRepAlgoAPI_Cut(shape, BRepPrimAPI_MakeCylinder(axis, radius, depth).Shape()).Shape()
                    expected = _metrics(shape)
                    expected["shape"] = shape
                    expected["volume"] = 8000.-count*math.pi*(16.+diameter**2/2.)
                    self.assertEqual(self.session.dag.order, order)
                    self.assertEqual(self.session.dag.active_body_id, body_id)
                    self.assertTrue(self.session.dag.bodies[body_id].native_exact)
                    self.assertAlmostEqual(self.session.dag.bodies[body_id].volume(), expected["volume"], delta=1e-6)
                    exported = self._export_step("all")
                    self._assert_step_matches(exported, [expected])
                    return exported

                self.session.parameters_action("activate_configuration", {"id": "SMALL"})
                assert_geometry(2, 3)
                self.session.parameters_action("activate_configuration", {"id": "LARGE"})
                assert_geometry(4, 4)
                self.session.undo()
                assert_geometry(2, 3)
                self.session.redo()
                assert_geometry(4, 4)
                saved = self._save_document_file(f"general-pattern-{compute}.json")
                self._post_http("/api/document/import", saved)
                exported = assert_geometry(4, 4)
                before = copy.deepcopy(self.session.save_document())
                with self.assertRaises(StepError):
                    self.session.open_step(b"not a STEP document")
                self.assertEqual(self.session.save_document(), before)
                self.session.open_step(exported)
                self.assertEqual(self.session.dag.configurations(), {"active_id": None, "ids": []})
                self.assertTrue(all(node.op == "import_step" for node in self.session.dag.nodes.values()))

    def test_exact_ellipse_region_selection_replay_and_step_oracle(self) -> None:
        from OCP.BRepBuilderAPI import BRepBuilderAPI_GTransform
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
        from OCP.gp import gp_Ax2, gp_Dir, gp_GTrsf, gp_Mat, gp_Pnt

        self.session.apply("plane_offset", {"reference_mode": "plane", "plane_ref": "world-xy", "distance": 5.})
        plane = self.session.dag.plane
        skmod = viewer._hist._sketch
        profile = skmod.empty_sketch(plane)
        profile["plane_ref"] = plane["ref"]
        skmod._tools().ellipse(profile, [0., 0.], [4., 0.], [0., 2.])
        skmod.add_circle(profile, [10., 0.], 1.)
        self.session.apply("sketch", profile)
        region = next(row for row in self.session.payload()["sketch"]["regions"]
                      if abs(row["area"]-8.*math.pi) < 1e-6)
        self.session.apply("sketch_extrude", {"distance": 3., "region_ids": [region["id"]], "new_body": True})
        body_id = self.session.dag.active_body_id
        self.assertTrue(self.session.dag.bodies[body_id].native_exact)
        self.session.select_body(body_id)
        transform = gp_GTrsf()
        transform.SetVectorialPart(gp_Mat(2., 0., 0., 0., 1., 0., 0., 0., 1.))
        shape = BRepBuilderAPI_GTransform(BRepPrimAPI_MakeCylinder(
            gp_Ax2(gp_Pnt(0., 0., 5.), gp_Dir(0., 0., 1.)), 2., 3.).Shape(), transform, True).Shape()
        expected = {"shape": shape, "volume": 24.*math.pi, "bbox": (-4., -2., 5., 4., 2., 8.),
                    "centroid": (0., 0., 6.5)}
        self._assert_step_matches(self._export_step("active"), [expected])
        before = copy.deepcopy(self.session.save_document())
        with self.assertRaises(viewer.HistoryReplayError):
            self.session.edit(body_id, {"region_ids": []})
        self.assertEqual(self.session.save_document(), before)
        with self.assertRaises(viewer.HistoryReplayError):
            self.session.edit(body_id, {"region_ids": ["missing-region"]})
        self.assertEqual(self.session.save_document(), before)
        self.assertEqual(self.session.dag.nodes[body_id].params["region_ids"], [region["id"]])
        saved = self._save_document_file("exact-selected-ellipse.json")
        self._post_http("/api/document/import", saved)
        self._assert_step_matches(self._export_step("active"), [expected])

    def test_native_hole_plate_patterns_mirror_and_step_contract(self) -> None:
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
        from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
        from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

        self._post_http("/api/step/import", _write_independent_step([
            _box(12., 4., 2.), _box(2., 2., 2., origin=(100., 0., 0.)),
        ]), content_type="application/step")
        plate_id, root_id = sorted(self.session.dag.bodies,
                                   key=lambda key: self.session.dag.bodies[key].bounding_box()[0][0])
        self.session.select_body(plate_id)
        original_mesh = self.session.payload()
        self.assertEqual([edge["id"] for edge in original_mesh["edge_frames"]], list(range(12)))
        self.assertEqual({tuple(vertex["position"]) for vertex in original_mesh["vertices"]},
                         {(x, y, z) for x in (0., 12.) for y in (0., 4.) for z in (0., 2.)})
        self.session.select("vertex", 0, plate_id)
        vertex_selection = copy.deepcopy(self.session.dag.selection)
        with self.assertRaises(ValueError):
            self.session.select("vertex", 8, plate_id)
        self.assertEqual(self.session.dag.selection, vertex_selection)
        top = next(surface for surface in self.session.dag.mesh["face_surfaces"]
                   if surface["kind"] == "plane" and surface["normal"][2] > .99)
        self.session.select("face", top["id"], plate_id, [8., 2., 2.])
        self.session.apply("hole", {"diameter": 2., "depth": 1.5})
        source = self.session.dag.bodies[plate_id]
        self.assertTrue(source.native_exact)
        removed = 1.5 * math.pi
        volume = 96. - removed
        centroid = ((576. - removed * 8.) / volume, 2., (96. - removed * 1.25) / volume)
        cylinder = BRepPrimAPI_MakeCylinder(
            gp_Ax2(gp_Pnt(8., 2., 2.), gp_Dir(0., 0., -1.)), 1., 1.5,
        ).Shape()
        oracle = BRepAlgoAPI_Cut(_box(12., 4., 2.), cylinder).Shape()
        fused = self.session.dag.safe.pattern_rectangular(
            source, count_u=2, count_v=1, spacing_u=20., spacing_v=0.,
        )
        self.assertTrue(fused.native_exact)
        self.assertAlmostEqual(fused.volume(), 2. * volume, delta=1e-5)
        self.session.apply("pattern_rect", {
            "count_u": "3", "count_v": 1, "spacing_u": 20., "spacing_v": 0.,
            "result_mode": "separate",
        })
        pattern_id = self.session.dag.order[-1]
        pattern_body_ids = set(self.session.dag.bodies)
        copied_id = min(pattern_body_ids - {plate_id, root_id},
                        key=lambda key: self.session.dag.bodies[key].bounding_box()[0][0])
        self.session.select_body(copied_id)
        self.session.apply("mirror", {
            "point": [0., 0., 0.], "normal": [1., 0., 0.],
            "result_mode": "separate", "keep_original": True,
        })
        ids, order = set(self.session.dag.bodies), self.session.dag.order.copy()
        self.assertEqual(len(ids), 5)
        self.session.undo()
        self.assertEqual(set(self.session.dag.bodies), pattern_body_ids)
        self.session.redo()
        self.assertEqual(set(self.session.dag.bodies), ids)
        self.session.select_body(root_id)

        def assert_geometry(spacing):
            expected = [{"shape": _box(2., 2., 2., origin=(100., 0., 0.)), "volume": 8.,
                         "bbox": (100., 0., 0., 102., 2., 2.), "centroid": (101., 1., 1.)}]
            for offset, reflected in ((0., False), (spacing, False), (2. * spacing, False), (spacing, True)):
                transform = gp_Trsf()
                transform.SetTranslation(gp_Vec(offset, 0., 0.))
                shape = BRepBuilderAPI_Transform(oracle, transform, True).Shape()
                x = centroid[0] + offset
                lo, hi = offset, offset + 12.
                if reflected:
                    transform.SetMirror(gp_Ax2(gp_Pnt(), gp_Dir(1., 0., 0.)))
                    shape = BRepBuilderAPI_Transform(shape, transform, True).Shape()
                    x, lo, hi = -x, -hi, -lo
                expected.append({"shape": shape, "volume": volume,
                                 "bbox": (lo, 0., 0., hi, 4., 2.), "centroid": (x, *centroid[1:])})
            self.assertEqual(set(self.session.dag.bodies), ids)
            self.assertEqual(self.session.dag.order, order)
            self.assertEqual(self.session.dag.active_body_id, root_id)
            for key, body in self.session.dag.bodies.items():
                self.assertTrue(body.native_exact, key)
                self.assertAlmostEqual(body.volume(), 8. if key == root_id else volume, delta=1e-5)
                mesh = self.session.dag.body_meshes[key]
                self.assertEqual(len(mesh["vertices"]), 8 if key == root_id else 10)
                self.assertEqual([edge["id"] for edge in mesh["edge_frames"]],
                                 list(range(12 if key == root_id else 15)))
                before_pick = self.session.save_document()
                legacy_selection = copy.deepcopy(self.session.dag.selection)
                vertex = viewer._selection.body_vertices(mesh)[0]
                for kind, ident in (("body", key), ("body_face", f"{key}:body_face:0"),
                                    ("body_edge", f"{key}:body_edge:0"),
                                    ("body_vertex", f"{key}:{vertex['id']}")):
                    picked = self.session.pick_selection({"kind": kind, "id": ident})["selection"]
                    self.assertEqual((picked["kind"], picked["id"]), (kind, ident))
                with self.assertRaises(viewer._selection.SelectionRejected):
                    self.session.pick_selection({"kind": "body_edge", "id": f"{key}:body_edge:9999"})
                self.assertEqual(self.session.save_document(), before_pick)
                self.assertEqual(self.session.dag.selection, legacy_selection)
                self.assertEqual(self.session.dag.active_body_id, root_id)
            exported = self._export_step("all")
            self._assert_step_matches(exported, expected)
            return exported

        assert_geometry(20.)
        self.session.edit(pattern_id, {"spacing_u": 30.})
        assert_geometry(30.)
        self.session.undo()
        assert_geometry(20.)
        self.session.redo()
        exported = assert_geometry(30.)
        saved_file = self._save_document_file("native-pattern-mirror.json")
        self.session.select_body(plate_id)
        self._post_http("/api/document/import", saved_file)
        self.assertEqual(self.session.save_document(), json.loads(saved_file))
        assert_geometry(30.)
        before = self.session.payload()
        with self.assertRaises((ValueError, RuntimeError)):
            self.session.edit(pattern_id, {"count_u": 0})
        with self.assertRaises(HTTPError):
            self._post_http("/api/step/import", b"invalid STEP", content_type="application/step")
        after = self.session.payload()
        for key in ("bodies", "history", "active_body_id", "undo_redo", "works", "configurations"):
            self.assertEqual(after[key], before[key], key)
        self.assertEqual(self.session.document_backup_path.read_bytes(), saved_file)
        self._post_http("/api/step/import", exported, content_type="application/step")
        self.assertEqual(len(self.session.dag.bodies), 5)
        self.assertTrue(all(node.op == "import_step" for node in self.session.dag.nodes.values()))
        self.assertFalse(any(key.startswith("copy-") for key in self.session.dag.bodies))
        self.assertEqual(self.session.document_backup_path.read_bytes(), saved_file)

    def test_cumulative_model_selection_step_export_and_embedded_replay(self) -> None:
        self._load_and_combine_cumulative_fixture()
        self._capture_driven_cumulative_assembly()
        expected = _cumulative_expected_solids()
        root = next(row for row in expected if row["bbox"][0] == 20.0)
        plate = next(row for row in expected if row["bbox"][0] == 0.0)

        self.session.select_body("n1")
        root_selected_file = self._save_document_file("cumulative-root-selected.json")
        self.assertEqual(json.loads(root_selected_file)["active_body_id"], "n1")
        first_backup = self.session.document_backup_path.read_bytes()
        self.session.select_body("n3")
        self.assertEqual(self.session.dag.active_body_id, "n3")

        reopened_root = json.loads(
            self._post_http("/api/document/import", root_selected_file)
        )
        self.assertEqual(reopened_root["active_body_id"], "n1")
        self.assertEqual(self.session.dag.active_body_id, "n1")
        self._assert_step_matches(self._export_step(), [root])
        self._assert_step_matches(self._export_step("active"), [root])
        all_model_export = self._export_step("all")
        self._assert_step_matches(all_model_export, expected)
        self.assertEqual(self.session.document_backup_path.read_bytes(), first_backup)

        self.session.select_body("n3")
        plate_selected_file = self._save_document_file("cumulative-plate-selected.json")
        self.assertEqual(json.loads(plate_selected_file)["active_body_id"], "n3")
        second_backup = self.session.document_backup_path.read_bytes()
        self.session.select_body("n1")
        reopened_plate = json.loads(
            self._post_http("/api/document/import", plate_selected_file)
        )
        self.assertEqual(reopened_plate["active_body_id"], "n3")
        self.assertEqual(self.session.dag.active_body_id, "n3")
        self._assert_step_matches(self._export_step(), [plate])
        self._assert_step_matches(self._export_step("active"), [plate])
        all_model_export = self._export_step("all")
        self._assert_step_matches(all_model_export, expected)
        self.assertEqual(self.session.document_backup_path.read_bytes(), second_backup)

        imported = json.loads(
            self._post_http("/api/step/import", all_model_export, "application/step")
        )
        self.assertEqual(set(self.session.dag.bodies), {"n1", "n2"})
        self.assertEqual(imported["active_body_id"], "n2")
        self.assertEqual(self.session.components, {})
        self.assertIsNone(self.session.assembly)
        self.assertEqual(self.session.undo_stack, [])
        self.assertEqual(self.session.redo_stack, [])
        self.assertEqual(self.session.document_backup_path.read_bytes(), second_backup)
        self._assert_cumulative_volumes({"n1": 8.0, "n2": 88.0})
        self.assertTrue(
            all(self.session.dag.nodes[body_id].op == "import_step" for body_id in ("n1", "n2"))
        )
        self.assertTrue(
            all(self.session.dag.bodies[body_id].backend == "occt" for body_id in ("n1", "n2"))
        )
        self.assertTrue(
            all(self.session.dag.bodies[body_id].native_exact for body_id in ("n1", "n2"))
        )
        self.assertTrue(
            all("brep" in self.session.dag.nodes[body_id].params for body_id in ("n1", "n2"))
        )
        self._assert_step_matches(self._export_step("all"), expected)

        self.session.select_body("n1")
        step_replay_file = self._save_document_file("imported-step-model.json")
        self.session.select_body("n2")
        reopened_step = json.loads(
            self._post_http("/api/document/import", step_replay_file)
        )
        self.assertEqual(reopened_step["active_body_id"], "n1")
        self.assertEqual(set(self.session.dag.bodies), {"n1", "n2"})
        self.assertEqual(self.session.dag.active_body_id, "n1")
        self._assert_step_matches(self._export_step(), [root])
        self._assert_step_matches(self._export_step("all"), expected)
        self.assertEqual(
            self.session.document_backup_path.read_bytes(), step_replay_file
        )

    def test_failed_step_import_is_atomic_and_recovery_restores_cumulative_model(self) -> None:
        self._load_and_combine_cumulative_fixture()
        self._capture_driven_cumulative_assembly()
        self.session.select_body("n1")
        saved_full_model = self._save_document_file("cumulative-full-model.json")
        saved_document = json.loads(saved_full_model)
        backup_before = self.session.document_backup_path.read_bytes()
        self.assertEqual(saved_document["active_body_id"], "n1")
        self.assertTrue(saved_document["components"])
        self.assertTrue(saved_document["assembly"])
        self.assertTrue(saved_document["undo_redo"]["undo"])

        invalid_request = Request(
            f"{self.base_url}/api/step/import",
            data=b"not a STEP file",
            headers={"Content-Type": "application/step"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as failure:
            urlopen(invalid_request, timeout=15)
        error_payload = json.loads(failure.exception.read())
        self.assertEqual(failure.exception.code, 400)
        self.assertEqual(self.session.save_document(), saved_document)
        self.assertEqual(self.session.document_backup_path.read_bytes(), backup_before)
        self.assertEqual(error_payload["code"], "invalid_step")

        replacement_step = _write_independent_step([_box(3.0, 4.0, 5.0)])
        self._post_http("/api/step/import", replacement_step, "application/step")
        self.assertEqual(set(self.session.dag.bodies), {"n1"})
        self.assertEqual(self.session.components, {})
        self.assertIsNone(self.session.assembly)
        self.assertEqual(self.session.undo_stack, [])
        self.assertEqual(self.session.redo_stack, [])
        self.assertEqual(self.session.document_backup_path.read_bytes(), backup_before)

        recovered = json.loads(self._post_http("/api/document/recover"))
        self.assertEqual(recovered["active_body_id"], "n1")
        self.assertEqual(self.session.save_document(), saved_document)
        self.assertEqual(set(self.session.dag.bodies), {"n1", "n3"})
        self._assert_cumulative_volumes({"n1": 8.0, "n3": 88.0})
        self.assertEqual(self.session.document_backup_path.read_bytes(), backup_before)
        self.assertEqual(self.session.mcp_snapshot()["assembly"]["joints"][0]["configuration"], [3.0])
        self._assert_step_matches(self._export_step("all"), _cumulative_expected_solids())
        self.assertEqual(self.session.document_backup_path.read_bytes(), backup_before)

    def test_plane_replay_selection_and_step_replacement_contract(self) -> None:
        self._assert_work_reference_step_contract()

    def test_axis_point_ucs_replay_and_step_replacement_contract(self) -> None:
        self._assert_work_reference_step_contract(include_axes=True)

    def test_parameters_drive_work_references_and_step_replacement_contract(self) -> None:
        self._assert_work_reference_step_contract(include_axes=True, include_parameters=True)

    def test_configurations_drive_work_references_and_step_replacement_contract(self) -> None:
        self._assert_work_reference_step_contract(
            include_axes=True, include_parameters=True, include_configurations=True,
        )

    def _assert_work_reference_step_contract(
        self, include_axes=False, include_parameters=False, include_configurations=False,
    ) -> None:
        from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut

        def parameter_rows(width, lift):
            return [{"name": name, "type": "number", "unit": "mm", "expression": str(value)}
                    for name, value in (("width", width), ("lift", lift))]

        def expected_solids(width, z):
            volume = 8. * width - 8.
            return [
                {"shape": _box(2., 2., 2., origin=(20., 0., 0.)), "volume": 8.,
                 "bbox": (20., 0., 0., 22., 2., 2.), "centroid": (21., 1., 1.)},
                {"shape": BRepAlgoAPI_Cut(
                    _box(width, 4., 2., origin=(0., 0., z)),
                    _box(2., 2., 2., origin=(1., 1., z)),
                 ).Shape(), "volume": volume, "bbox": (0., 0., z, width, 4., z + 2.),
                 "centroid": ((8. * width * width / 2. - 16.) / volume, 2., z + 1.)},
            ]

        self.session.apply("box", {
            "origin": [20., 0., 0.], "length": 2., "width": 2., "height": 2.,
        })
        root_id = self.session.dag.active_body_id
        if include_parameters:
            self.session.parameters_action("replace", {"rows": parameter_rows(10, 3)})
        self.session.apply("plane_offset", {
            "reference_mode": "plane", "plane_ref": "world-xy",
            "distance": "lift" if include_parameters else 3.,
        })
        plane_id = self.session.dag.order[-1]
        plane_ref = self.session.dag.plane["ref"]
        if include_axes:
            self.session.apply("axis_planes", {
                "a_ref": plane_ref, "b_ref": "world-yz", "name": "guide",
            })
            axis_id = self.session.dag.order[-1]
            self.session.apply("point_intersect", {
                "axis_ref": "guide", "plane_ref": "world-xz", "name": "station",
            })
            self.session.apply("ucs", {
                "origin_ref": "station", "x": [0., 1., 0.], "y": [-1., 0., 0.],
                "name": "fixture-ucs",
            })
            self.session.apply("plane_angle", {
                "plane_ref": plane_ref, "axis_ref": "fixture-ucs-x", "angle_deg": 0.,
            })
            plane_ref = self.session.dag.plane["ref"]
        profile = viewer._hist._sketch.rectangle(
            0., 0., 10., 4., plane=dict(self.session.dag.plane)
        )
        if include_parameters:
            viewer._hist._sketch.add_constraint(profile, "fix", a="p0", target=[0., 0.])
            next(row for row in profile["constraints"] if row["id"] == "c_w")["expression"] = "width"
        profile["plane_ref"] = plane_ref
        self.session.apply("sketch", profile)
        sketch_id = self.session.dag.sketch_node_id()
        self.session.apply("sketch_extrude", {"distance": 2., "new_body": True})
        plate_id = self.session.dag.active_body_id
        self.session.apply("box", {
            "origin": [1., 1., 3. if include_parameters else 4.],
            "length": 2., "width": 2., "height": 4. if include_parameters else 2.,
            "new_body": True,
        })
        tool_id = self.session.dag.active_body_id
        original_ids = list(self.session.dag.order)

        def assert_model(z, cut=False, width=10.):
            volumes = {root_id: 8., plate_id: 8. * width - (8. if cut else 0.)}
            if not cut:
                volumes[tool_id] = 16. if include_parameters else 8.
            self._assert_cumulative_volumes(volumes)
            self.assertAlmostEqual(self.session.dag.works.resolve_plane(plane_ref)["origin"][2], z)
            lo, hi = self.session.dag.bodies[plate_id].bounding_box()
            self.assertAlmostEqual(lo[0], 0., delta=1e-5)
            self.assertAlmostEqual(hi[0], width, delta=1e-5)
            self.assertAlmostEqual(lo[2], z, delta=1e-5)
            self.assertAlmostEqual(hi[2], z + 2., delta=1e-5)
            self.assertEqual(self.session.dag.nodes[plate_id].params["source_sketch_id"], sketch_id)
            if include_axes:
                works = self.session.dag.works
                self.assertEqual(works.resolve_axis("guide")["ref"], f"axis:{axis_id}")
                self.assertEqual(works.resolve_axis(f"axis:{axis_id}")["origin"], (0., 0., z))
                self.assertEqual(works.resolve_point("station")["origin"], (0., 0., z))
                self.assertEqual(works.systems["fixture-ucs"]["origin"], (0., 0., z))
                self.assertEqual(works.resolve_axis("fixture-ucs-x")["direction"], (0., 1., 0.))
                self.assertEqual(
                    self.session.dag.safe.ucs_to_world(works.systems["fixture-ucs"], (2., 3., 4.)),
                    (-3., 2., z + 4.),
                )

        assert_model(3.)
        if include_parameters:
            self.session.parameters_action("replace", {"rows": parameter_rows(10, "width / 2 - 1")})
        else:
            self.session.edit(plane_id, {"distance": 4.})
        assert_model(4.)
        self.session.select_body(plate_id)
        self.session.apply("combine", {
            "operation": "difference", "target_body_id": plate_id,
            "tool_body_ids": [tool_id], "keep_tools": False,
        })
        cut_ids = list(self.session.dag.order)
        assert_model(4., cut=True)
        self.session.undo()
        self.assertEqual(self.session.dag.order, original_ids)
        assert_model(4.)
        self.session.undo()
        self.assertEqual(self.session.dag.order, original_ids)
        assert_model(3.)
        self.session.redo()
        assert_model(4.)
        self.session.redo()
        self.assertEqual(self.session.dag.order, cut_ids)
        assert_model(4., cut=True)

        width, z = 10., 4.
        if include_parameters:
            self.session.select_body(root_id)
            prior_width, prior_z = 10., 4.
            if include_configurations:
                for name, size in (("SMALL", 8), ("LARGE", 12)):
                    self.session.parameters_action("add_configuration", {
                        "id": name, "rows": parameter_rows(size, "width / 2 - 1"),
                    })
                    self.assertIsNone(self.session.dag.configurations()["active_id"])
                    self.assertEqual(self.session.dag.active_body_id, root_id)
                    self.assertEqual(self.session.dag.order, cut_ids)
                    assert_model(4., cut=True)
                self.session.parameters_action("activate_configuration", {"id": "SMALL"})
                assert_model(3., cut=True, width=8.)
                self._assert_step_matches(self._export_step("all"), expected_solids(8., 3.))
                prior_width, prior_z = 8., 3.
                self.session.parameters_action("activate_configuration", {"id": "LARGE"})
            else:
                self.session.parameters_action("compute_all", {"rows": parameter_rows(12, "width / 2 - 1")})
            self.assertEqual(self.session.dag.active_body_id, root_id)
            self.assertEqual(self.session.dag.order, cut_ids)
            assert_model(5., cut=True, width=12.)
            self.session.undo()
            self.assertEqual(self.session.dag.active_body_id, root_id)
            self.assertEqual(self.session.dag.order, cut_ids)
            assert_model(prior_z, cut=True, width=prior_width)
            self.session.redo()
            self.assertEqual(self.session.dag.active_body_id, root_id)
            self.assertEqual(self.session.dag.order, cut_ids)
            assert_model(5., cut=True, width=12.)
            if include_configurations:
                self.assertEqual(self.session.dag.configurations()["active_id"], "LARGE")
                self.session.parameters_action("activate_configuration", {"id": None})
                assert_model(4., cut=True)
                self.assertEqual(self.session.dag.order, cut_ids)
                self.session.parameters_action("activate_configuration", {"id": "LARGE"})
                assert_model(5., cut=True, width=12.)
            width, z = 12., 5.

        expected = expected_solids(width, z)
        self.session.select_body(root_id)
        saved_file = self._save_document_file("plane-model-root-selected.json")
        saved_document = json.loads(saved_file)
        self.session.select_body(plate_id)
        reopened = json.loads(self._post_http("/api/document/import", saved_file))
        self.assertEqual(reopened["active_body_id"], root_id)
        self.assertEqual(self.session.dag.nodes[sketch_id].params["plane_ref"], plane_ref)
        assert_model(z, cut=True, width=width)
        self.assertEqual(self.session.save_document(), saved_document)
        works_before = copy.deepcopy(self.session.dag.works.as_dict())
        parameters_before = copy.deepcopy(self.session.payload()["parameters"])
        configurations_before = copy.deepcopy(self.session.dag.configurations())
        if include_configurations:
            self.assertEqual(configurations_before, {"active_id": "LARGE", "ids": ["SMALL", "LARGE"]})
        if include_parameters:
            before = self.session.payload()
            next_id = self.session.dag._next_id
            with self.assertRaisesRegex((ValueError, RuntimeError), "positive"):
                if include_configurations:
                    self.session.parameters_action("add_configuration", {
                        "id": "BROKEN", "rows": parameter_rows(0, "width / 2 - 1"),
                    })
                else:
                    self.session.parameters_action("compute_all", {"rows": parameter_rows(0, "width / 2 - 1")})
            after = self.session.payload()
            for key in ("bodies", "history", "parameters", "configurations", "sketch", "works", "assembly",
                        "undo_redo", "document_status", "active_body_id"):
                self.assertEqual(after[key], before[key], key)
            self.assertEqual(self.session.dag._next_id, next_id)
            self.assertEqual(self.session.save_document(), saved_document)
            self.assertEqual(self.session.document_backup_path.read_bytes(), saved_file)
            assert_model(z, cut=True, width=width)
        self._assert_step_matches(self._export_step(), expected[:1])
        exported = self._export_step("all")
        self._assert_step_matches(exported, expected)
        self.assertEqual(self.session.dag.works.as_dict(), works_before)
        self.assertEqual(self.session.payload()["parameters"], parameters_before)
        self.assertEqual(self.session.dag.configurations(), configurations_before)
        self.assertEqual(self.session.document_backup_path.read_bytes(), saved_file)

        with self.assertRaises(HTTPError) as failure:
            self._post_http("/api/step/import", b"not STEP", "application/step")
        self.assertEqual(failure.exception.code, 400)
        failure.exception.read()
        self.assertEqual(self.session.save_document(), saved_document)
        self.assertEqual(self.session.dag.works.as_dict(), works_before)
        self.assertEqual(self.session.payload()["parameters"], parameters_before)
        self.assertEqual(self.session.dag.configurations(), configurations_before)
        self.assertEqual(self.session.document_backup_path.read_bytes(), saved_file)

        self._post_http("/api/step/import", exported, "application/step")
        self.assertEqual(len(self.session.dag.order), 2)
        self.assertTrue(all(node.op == "import_step" for node in self.session.dag.nodes.values()))
        self.assertEqual(self.session.payload()["parameters"], {"user": [], "model": []})
        self.assertEqual(self.session.dag.configurations(), {"active_id": None, "ids": []})
        self.assertNotIn(plane_ref, self.session.dag.works.planes)
        self.assertEqual(
            {frame["ref"] for frame in self.session.dag.works.planes.values()},
            {"world-xy", "world-xz", "world-yz"},
        )
        self.assertEqual(self.session.dag.plane["ref"], "world-xy")
        self.assertEqual(self.session.dag.works.systems, {})
        self.assertEqual(set(self.session.dag.works.points), {"origin"})
        self.assertEqual(
            {axis["ref"] for axis in self.session.dag.works.axes.values()},
            {"world-x", "world-y", "world-z"},
        )
        self.assertTrue(all("plane_ref" not in node.params for node in self.session.dag.nodes.values()))
        self.assertEqual(self.session.undo_stack, [])
        self.assertEqual(self.session.redo_stack, [])
        self._assert_step_matches(self._export_step("all"), expected)
        self.assertEqual(self.session.document_backup_path.read_bytes(), saved_file)
        self._post_http("/api/document/recover")
        self.assertEqual(self.session.save_document(), saved_document)
        self.assertEqual(self.session.dag.works.as_dict(), works_before)
        self.assertEqual(self.session.payload()["parameters"], parameters_before)
        self.assertEqual(self.session.dag.configurations(), configurations_before)

    def _save_step_bodies_with_cylinder_selected(self):
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder

        raw_step = _write_independent_step(
            [
                BRepPrimAPI_MakeCylinder(3.0, 8.0).Shape(),
                _box(10.0, 10.0, 10.0, origin=(20.0, 0.0, 0.0)),
            ]
        )
        imported = json.loads(
            self._post_http("/api/step/import", raw_step, "application/step")
        )
        cylinder_id, box_id = "n1", "n2"
        self.assertEqual(list(self.session.dag.bodies), [cylinder_id, box_id])
        self.assertEqual(imported["active_body_id"], box_id)
        self.assertAlmostEqual(
            self.session.dag.bodies[cylinder_id].volume(), 72.0 * math.pi, delta=1e-5
        )
        self.assertAlmostEqual(
            self.session.dag.bodies[box_id].volume(), 1000.0, delta=1e-5
        )

        selected = json.loads(
            self._post_http(
                "/api/session/active-body",
                json.dumps({"body_id": cylinder_id}).encode("utf-8"),
            )
        )
        self.assertEqual(selected["active_body_id"], cylinder_id)
        saved_bytes = self._post_http("/api/document/save")
        saved_document_path = Path(self.temporary.name) / "selected-cylinder.cadworkbench.json"
        saved_document_path.write_bytes(saved_bytes)
        saved_file_bytes = saved_document_path.read_bytes()
        self.assertEqual(saved_file_bytes, saved_bytes)
        backup_bytes = self.session.document_backup_path.read_bytes()
        self.assertEqual(backup_bytes, saved_bytes)
        return cylinder_id, box_id, saved_file_bytes, backup_bytes

    def _assert_active_cylinder_and_step_export(self, payload: dict, cylinder_id: str) -> None:
        expected_bbox = (-3.0, -3.0, 0.0, 3.0, 3.0, 8.0)
        expected_volume = 72.0 * math.pi
        self.assertEqual(payload["active_body_id"], cylinder_id)
        self.assertEqual(self.session.dag.active_body_id, cylinder_id)

        body = self.session.dag.bodies[cylinder_id]
        self.assertAlmostEqual(body.volume(), expected_volume, delta=1e-5)
        for actual, expected in zip(_native_bbox(body.raw), expected_bbox):
            self.assertAlmostEqual(actual, expected, delta=1e-5)
        part = payload["physical"]["part"]
        self.assertTrue(part["available"])
        self.assertAlmostEqual(part["volume_mm3"], expected_volume, delta=1e-5)
        for actual, expected in zip(part["centroid_mm"], (0.0, 0.0, 4.0)):
            self.assertAlmostEqual(actual, expected, delta=1e-5)

        with urlopen(f"{self.base_url}/api/step/export?scope=active", timeout=15) as response:
            exported = response.read()
            self.assertEqual(response.status, 200)
        solids = _read_step_solids(exported)
        self.assertEqual(len(solids), 1)
        metrics = _metrics(solids[0])
        self.assertTrue(metrics["valid"])
        self.assertAlmostEqual(metrics["volume"], expected_volume, delta=1e-5)
        for actual, expected in zip(metrics["bbox"], expected_bbox):
            self.assertAlmostEqual(actual, expected, delta=1e-5)
        for actual, expected in zip(metrics["centroid"], (0.0, 0.0, 4.0)):
            self.assertAlmostEqual(actual, expected, delta=1e-5)

    def test_selected_step_cylinder_survives_json_file_open_and_active_export(self) -> None:
        cylinder_id, box_id, saved_bytes, backup_bytes = self._save_step_bodies_with_cylinder_selected()
        selected_box = json.loads(
            self._post_http(
                "/api/session/active-body",
                json.dumps({"body_id": box_id}).encode("utf-8"),
            )
        )
        self.assertEqual(selected_box["active_body_id"], box_id)

        reopened = json.loads(self._post_http("/api/document/import", saved_bytes))
        self._assert_active_cylinder_and_step_export(reopened, cylinder_id)
        self.assertEqual(self.session.document_backup_path.read_bytes(), backup_bytes)

    def test_recovery_restores_selected_step_cylinder_and_active_export_after_replacement(self) -> None:
        cylinder_id, box_id, _, backup_bytes = self._save_step_bodies_with_cylinder_selected()
        selected_box = json.loads(
            self._post_http(
                "/api/session/active-body",
                json.dumps({"body_id": box_id}).encode("utf-8"),
            )
        )
        self.assertEqual(selected_box["active_body_id"], box_id)

        replacement = Session(
            document_backup_path=Path(self.temporary.name) / "replacement-backup.json"
        )
        replacement.apply(
            "box",
            {"origin": [40.0, 0.0, 0.0], "length": 2.0, "width": 3.0, "height": 4.0},
        )
        replacement_bytes = json.dumps(replacement.save_document()).encode("utf-8")
        replaced = json.loads(self._post_http("/api/document/import", replacement_bytes))
        self.assertEqual(len(self.session.dag.bodies), 1)
        replacement_id = next(iter(self.session.dag.bodies))
        self.assertAlmostEqual(
            self.session.dag.bodies[replacement_id].volume(), 24.0, delta=1e-5
        )
        self.assertEqual(replaced["active_body_id"], replacement_id)
        self.assertEqual(self.session.document_backup_path.read_bytes(), backup_bytes)

        recovered = json.loads(self._post_http("/api/document/recover"))
        self._assert_active_cylinder_and_step_export(recovered, cylinder_id)
        self.assertEqual(self.session.document_backup_path.read_bytes(), backup_bytes)

    def test_raw_import_and_scoped_export_mime_length_and_solid_counts(self) -> None:
        raw_step = _write_independent_step(
            [_box(10.0, 10.0, 10.0), _box(10.0, 10.0, 10.0, origin=(20.0, 0.0, 0.0))]
        )
        request = Request(
            f"{self.base_url}/api/step/import",
            data=raw_step,
            headers={"Content-Type": "application/step"},
            method="POST",
        )
        with urlopen(request, timeout=15) as response:
            imported = json.loads(response.read())
            self.assertEqual(response.status, 200)
        self.assertEqual(imported["document_status"]["feature_count"], 2)
        self.assertEqual(list(self.session.dag.bodies), ["n1", "n2"])

        for suffix, count in (("", 1), ("?scope=active", 1), ("?scope=all", 2)):
            with urlopen(f"{self.base_url}/api/step/export{suffix}", timeout=15) as response:
                exported = response.read()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers.get_content_type(), "application/step")
                self.assertEqual(int(response.headers["Content-Length"]), len(exported))
                self.assertIn("attachment; filename=", response.headers["Content-Disposition"])
            self.assertEqual(len(_read_step_solids(exported)), count)

        try:
            urlopen(f"{self.base_url}/api/step/export?scope=assembly", timeout=15)
        except HTTPError as response:
            failure = json.loads(response.read())
            self.assertEqual(response.code, 400)
            self.assertEqual(failure["code"], "invalid_step_scope")
        else:
            self.fail("unsupported STEP export scope was accepted")

    def test_invalid_import_mime_empty_and_oversize_requests_leave_state_intact(self) -> None:
        self.session.apply(
            "box",
            {"origin": [0.0, 0.0, 0.0], "length": 2.0, "width": 2.0, "height": 2.0},
        )
        self.session.save_document_to_backup()
        before = self.session.save_document()
        backup_before = self.session.document_backup_path.read_bytes()
        cases = (
            ("invalid MIME", b"not a step", "text/plain", 400, "invalid_step_request", None),
            ("empty", b"", "application/step", 400, "invalid_step", None),
            (
                "oversize",
                None,
                "application/step",
                413,
                "step_too_large",
                viewer.MAX_STEP_UPLOAD_BYTES + 1,
            ),
        )
        for label, body, content_type, status, code, declared_length in cases:
            with self.subTest(request=label):
                if body is None:
                    connection = HTTPConnection(
                        "127.0.0.1", self.server.server_port, timeout=30
                    )
                    connection.putrequest("POST", "/api/step/import")
                    connection.putheader("Content-Type", content_type)
                    connection.putheader("Content-Length", str(declared_length))
                    connection.endheaders()
                    response = connection.getresponse()
                    response_body = response.read()
                    response_status = response.status
                    connection.close()
                else:
                    request = Request(
                        f"{self.base_url}/api/step/import",
                        data=body,
                        headers={"Content-Type": content_type},
                        method="POST",
                    )
                    with self.assertRaises(HTTPError) as error:
                        urlopen(request, timeout=30)
                    response_body = error.exception.read()
                    response_status = error.exception.code
                payload = json.loads(response_body)
                self.assertEqual(response_status, status)
                self.assertEqual(payload["code"], code)
                self.assertEqual(self.session.save_document(), before)
                self.assertEqual(self.session.document_backup_path.read_bytes(), backup_before)


if __name__ == "__main__":
    unittest.main()
