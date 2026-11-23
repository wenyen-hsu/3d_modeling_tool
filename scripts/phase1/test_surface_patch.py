"""Native OCCT acceptance for the 曲面片體／Patch rows (one valid + one invalid case each)."""

import hashlib
import json
import math
import re
import sys
import unittest
from pathlib import Path

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Curve2d, BRepAdaptor_Surface
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED, TopAbs_WIRE
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
from OCP.gp import gp_Pnt, gp_Vec

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "phase2"), str(HERE.parent / "phase0")]

import test_native_brep as base  # noqa: E402

ROWS = {
    "CMD-SO-SOLID-CREATE-MODIFY-PATTERN-THICKEN": "test_thicken",
    "CMD-SU-CMDP-SU-SURFACE-FORM-MESH-PATCH-CONTINUITY-CONNECTED-G0": "test_continuity_g0",
    "CMD-SU-CMDP-SU-SURFACE-FORM-MESH-PATCH-CONTINUITY-TANGENT-G1": "test_continuity_g1",
    "CMD-SU-CMDP-SU-SURFACE-FORM-MESH-PATCH-CONTINUITY-CURVATURE-G2": "test_continuity_g2",
    "CMD-SU-CMDP-SU-SURFACE-FORM-MESH-PATCH-CONTINUITY-INTERIOR-RAILS-POINTS": "test_interior_rails_points",
    "CMD-SU-CMDP-SU-SURFACE-FORM-MESH-PATCH-CONTINUITY-ZEBRA-CURVATURE-MAP-ISOCURVE": "test_zebra_curvature_map_isocurve",
    "CMD-SU-CMDP-SU-SURFACE-FORM-MESH-STITCH-UNSTITCH-STITCH-TOLERANCE": "test_stitch_tolerance",
    "CMD-SU-CMDP-SU-SURFACE-FORM-MESH-STITCH-UNSTITCH-UNSTITCH-SOLID-OR-SURFACE": "test_unstitch_solid_or_surface",
    "CMD-SU-CMDP-SU-SURFACE-FORM-MESH-SURFACE-MODIFY-EXTEND": "test_extend",
    "CMD-SU-CMDP-SU-SURFACE-FORM-MESH-SURFACE-MODIFY-FILLET-CHAMFER": "test_fillet_chamfer",
    "CMD-SU-CMDP-SU-SURFACE-FORM-MESH-SURFACE-MODIFY-MERGE": "test_merge",
    "CMD-SU-CMDP-SU-SURFACE-FORM-MESH-SURFACE-MODIFY-PRESS-PULL": "test_press_pull",
    "CMD-SU-CMDP-SU-SURFACE-FORM-MESH-SURFACE-MODIFY-REVERSE-NORMAL": "test_reverse_normal",
    "CMD-SU-CMDP-SU-SURFACE-FORM-MESH-SURFACE-MODIFY-SCALE": "test_scale",
    "CMD-SU-CMDP-SU-SURFACE-FORM-MESH-SURFACE-MODIFY-SPLIT-FACE-BODY": "test_split_face_body",
    "CMD-SU-CMDP-SU-SURFACE-FORM-MESH-SURFACE-MODIFY-STITCH": "test_stitch",
    "CMD-SU-CMDP-SU-SURFACE-FORM-MESH-SURFACE-MODIFY-TRIM": "test_trim",
    "CMD-SU-CMDP-SU-SURFACE-FORM-MESH-SURFACE-MODIFY-UNSTITCH": "test_unstitch",
    "CMD-SU-CMDP-SU-SURFACE-FORM-MESH-SURFACE-MODIFY-UNTRIM": "test_untrim",
    "CMD-SU-SURFACE-FORM-MESH-VALIDATE-IMPORTED-MODEL": "test_validate_model",
    "CMD-SU-SURFACE-OFFSET": "test_surface_offset",
}

VALIDATION_FIXTURES = ("validate-open-shell.brep", "validate-gapped-shell.brep")


def square(x0, y0, x1, y1, z=0):
    return [[[x0, y0, z], [x1, y0, z]], [[x1, y0, z], [x1, y1, z]], [[x1, y1, z], [x0, y1, z]], [[x0, y1, z], [x0, y0, z]]]

# The crossed rulings have parallel U/V derivatives at the parametric midpoint.
DEGENERATE_RULED = {"points": [[0, 0, 0], [10, 0, 0]], "second_points": [[10, 10, 0], [0, 10, 0]]}
INTERIOR_PATCH = {
    "edges": [[0, 0, 0], [10, 0, 0], [10, 10, 0], [0, 10, 0]],
    "rails": [[[x, 0, 0], [x, 5, 1], [x, 10, 0]] for x in (2.5, 7.5)],
    "points": [[5, 5, 2], [5, 2.5, 1]],
}


def joined_patch_fixture(*, gap=0, tilted=False):
    """One selected free edge per native support, around a 10 mm square."""
    east = 10 + gap
    return [
        ("surface_patch", {"edges": square(0, -4, 10, 0)}, (0, 0, 0), (10, 0, 0)),
        ("surface_patch", {"edges": square(east, 0, east + 4, 10)}, (east, 0, 0), (east, 10, 0)),
        ("surface_patch", {"edges": square(0, 10, 10, 14)}, (10, 10, 0), (0, 10, 0)),
        ("surface_quadratic_patch", {"u_range": [-10, 0], "v_range": [0, 10],
                                     "a": 0 if tilted else 0.01, "b": -0.1 if tilted else 0},
         (0, 10, 0), (0, 0, 0)),
    ]


def boundary_frame(mesh, start, end):
    ends = {start, end}
    return next(f for f in mesh["edge_frames"]
                if {tuple(round(v, 8) for v in f[k]) for k in ("start", "end")} == ends)


class SurfacePatchRowTests(unittest.TestCase):
    setUp = base.NativeBrepAcceptanceTests.setUp
    close = base.NativeBrepAcceptanceTests.close
    signature = base.NativeBrepAcceptanceTests.signature
    roundtrip = base.NativeBrepAcceptanceTests.roundtrip

    def op(self, op, **params):
        result = self.session.apply(op, params)
        self.assertTrue(result["ok"], result.get("error"))
        return self.session.dag.active_body_id

    def sheet(self, x0=0, y0=0, x1=10, y1=10, z=0):
        return self.op("surface_patch", edges=square(x0, y0, x1, y1, z))

    def props(self, ident=None):
        body = self.session.dag.bodies[ident or self.session.dag.active_body_id]
        return self.session.dag.safe._brep_features().open_properties(body.raw)

    def report(self, *ids):
        return self.session.analyze("surface_validate", {"body_ids": list(ids) or [self.session.dag.active_body_id]})

    def kinds(self):
        return {ident: body.kind for ident, body in self.session.dag.bodies.items()}

    def bbox(self, lo, hi, ident=None):
        body = self.session.dag.bodies[ident or self.session.dag.active_body_id]
        for a, b in zip(sum(body.bounding_box(), ()), tuple(lo) + tuple(hi)):
            self.close(a, b)

    def read_only(self, analysis, params):
        self.session.save_document_to_backup()
        before = self.signature()
        saved = self.backup.read_bytes()
        out = self.session.analyze(analysis, params)
        self.assertTrue(out["ok"])
        self.assertEqual(self.signature(), before)
        self.assertEqual(self.backup.read_bytes(), saved)
        self.assertEqual(hashlib.sha256(self.backup.read_bytes()).digest(), hashlib.sha256(saved).digest())
        return out

    def rejected(self, operation, message=None):
        saved = None

        def checked():
            nonlocal saved
            saved = self.backup.read_bytes()
            try:
                result = operation()
            except (base.HistoryReplayError, ValueError) as exc:
                if message is not None:
                    self.assertRegex(str(exc), message)
                raise
            if message is not None:
                self.assertRegex(result.get("error", ""), message)
            return result

        base.NativeBrepAcceptanceTests.rejected(self, checked)
        self.assertEqual(self.backup.read_bytes(), saved)
        self.assertEqual(self.session._document_bytes(include_replay=True)[1], saved)

    def native_shape(self, ident, kind="sheet"):
        body = self.session.dag.bodies[ident]
        self.assertEqual((body.backend, body.kind), ("occt", kind))
        self.assertTrue(body.native_exact)
        if kind == "sheet":
            self.assertEqual(body.volume(), 0)
        return body.raw

    def native_faces(self, ident):
        return self.session.dag.safe._brep_features().surface_modify._faces(self.native_shape(ident))

    def test_thicken(self):
        source = self.sheet()
        solid = self.op("surface_thicken", thickness=2)
        body = self.session.dag.bodies[solid]
        self.assertEqual(body.kind, "solid")
        self.close(body.volume(), 200)
        self.bbox([0, 0, 0], [10, 10, 2])
        self.native_shape(solid, "solid")
        self.assertTrue(body.is_manifold_solid())
        faces = [f for f in self.session.dag.body_meshes[solid]["face_frames"] if abs(f["normal"][2]) > .999]
        self.assertEqual(len(faces), 2)
        self.close(abs(faces[0]["centroid"][2] - faces[1]["centroid"][2]), 2)
        sm = self.session.dag.safe._brep_features().surface_modify
        caps = [face for face in sm._faces(body.raw) if abs(sm.face_normal(face)[2]) > .999]
        self.assertEqual(len(caps), 2)
        self.close(sm._dist(*caps), 2)
        self.assertEqual(self.report(solid)["free_edge_count"], 0)
        self.assertIn(source, self.session.dag.bodies)
        self.assertEqual(self.session.dag.nodes[solid].params["source_body_ids"], [source])
        self.session.select_body(source)
        self.rejected(lambda: self.session.apply("surface_thicken", {"thickness": 0}), "thicken thickness must be nonzero")
        self.roundtrip()

    def test_press_pull(self):
        self.sheet()
        ident = self.op("surface_press_pull", distance=2)
        self.bbox([0, 0, 2], [10, 10, 2], ident)
        self.close(self.props()["area_mm2"], 100)
        self.assertEqual(self.session.dag.bodies[ident].volume(), 0)
        self.assertEqual(len(self.session.dag.bodies), 1)
        self.rejected(lambda: self.session.apply("surface_press_pull", {"distance": 0}))
        self.native_shape(ident)
        self.close(self.props(ident)["free_boundary_length_mm"], 40)
        self.rejected(lambda: self.session.apply("surface_press_pull", {"distance": None}), "distance must be finite")
        self.rejected(lambda: self.session.apply("surface_press_pull", {"distance": float("inf")}), "distance must be finite")
        self.roundtrip()

    def test_fillet_chamfer(self):
        for op, size, blend in (("surface_fillet", "radius", 10 * math.pi), ("surface_chamfer", "distance", 20 * math.sqrt(2))):
            self.setUp()
            a = self.op("surface_patch", edges=[[[0, 0, 0], [0, 10, 0]], [[0, 10, 0], [0, 10, 10]], [[0, 10, 10], [0, 0, 10]], [[0, 0, 10], [0, 0, 0]]])
            b = self.op("surface_patch", edges=[[[0, 0, 0], [10, 0, 0]], [[10, 0, 0], [10, 0, 10]], [[10, 0, 10], [0, 0, 10]], [[0, 0, 10], [0, 0, 0]]])
            self.rejected(
                lambda: self.session.apply(op, {"source_body_ids": [a, b], "edge_point": [0, 0, 5], size: 11}),
                f"{op.removeprefix('surface_')} size 11 mm needs 11 mm setback but adjacent surface width is 10 mm",
            )
            ident = self.op(op, source_body_ids=[a, b], edge_point=[0, 0, 5], **{size: 2})
            faces = self.report(ident)["faces"]
            self.assertEqual(len(faces), 3)
            self.close(sorted(f["area_mm2"] for f in faces)[0] if op == "surface_fillet" else min(faces, key=lambda f: abs(f["area_mm2"] - blend))["area_mm2"], blend)
            self.close(self.props(ident)["area_mm2"], 160 + blend)
            self.assertEqual(self.session.dag.bodies[ident].kind, "sheet")
            surfaces = [BRepAdaptor_Surface(f) for f in self.native_faces(ident)]
            cylinders = [s for s in surfaces if s.GetType() == GeomAbs_Cylinder]
            self.assertEqual(len(cylinders), int(op == "surface_fillet"))
            self.assertEqual(self.session.dag.bodies[ident].volume(), 0)
            if cylinders:
                c = cylinders[0]
                self.close(c.Cylinder().Radius(), 2)
                self.close(c.LastUParameter() - c.FirstUParameter(), math.pi / 2)
            self.roundtrip()

    def test_trim(self):
        self.sheet()
        self.rejected(lambda: self.session.apply("surface_trim", {"center": [50, 50, 0], "radius": 3}),
                      "trim tool does not cut the surface; nothing to trim")
        ident = self.op("surface_trim", center=[5, 5, 0], radius=3)
        self.close(self.props(ident)["area_mm2"], 100 - 9 * math.pi)
        self.assertEqual(self.report(ident)["faces"][0]["loops"], 2)
        self.close(self.props(ident)["free_boundary_length_mm"], 40 + 6 * math.pi)
        raw = self.native_shape(ident)
        wires = self.session.dag.safe._brep_features().subshapes(raw, TopAbs_WIRE)
        lengths = []
        for wire in wires:
            g = GProp_GProps()
            BRepGProp.LinearProperties_s(wire, g)
            lengths.append(g.Mass())
        for actual, expected in zip(sorted(lengths), [6 * math.pi, 40]):
            self.close(actual, expected)
        self.roundtrip()

    def test_untrim(self):
        self.sheet()
        trimmed = self.op("surface_trim", center=[5, 5, 0], radius=3)
        self.rejected(lambda: self.session.apply("surface_untrim", {"edge_point": [10, 5, 0]}))
        self.rejected(lambda: self.session.apply("surface_untrim", {"edge_point": [12, 5, 0]}),
                      "selected point is not on an inner trim loop of the surface")
        self.sheet(12, 0, 22, 10)
        foreign = self.op("surface_trim", center=[17, 5, 0], radius=3)
        foreign_frame = next(f for f in self.session.dag.body_meshes[foreign]["edge_frames"] if not f["is_straight"])
        self.rejected(lambda: self.session.apply("surface_untrim", {
            "source_body_ids": [trimmed],
            "edge_ref": {"body_id": foreign, "edge_id": foreign_frame["id"]},
        }), r"^selected edge does not belong to the untrim source surface$")
        circle = next(f for f in self.session.dag.body_meshes[trimmed]["edge_frames"] if not f["is_straight"])
        ident = self.op("surface_untrim", source_body_ids=[trimmed], edge_ref={"body_id": trimmed, "edge_id": circle["id"]})
        self.close(self.props(ident)["area_mm2"], 100)
        self.assertEqual(self.report(ident)["faces"][0]["loops"], 1)
        self.assertEqual(len(self.native_faces(ident)), 1)
        self.bbox([0, 0, 0], [10, 10, 0], ident)
        self.roundtrip()

    def test_extend(self):
        self.sheet()
        self.rejected(lambda: self.session.apply("surface_extend", {"edge_point": [5, 5, 0], "distance": 5}))
        self.rejected(lambda: self.session.apply("surface_extend", {"edge_point": [10, 5, 0], "distance": 0}), "invalid distance")
        ident = self.op("surface_extend", edge_point=[10, 5, 0], distance=5)
        self.bbox([0, 0, 0], [15, 10, 0], ident)
        self.close(self.props(ident)["area_mm2"], 150)
        self.assertEqual(self.report(ident)["face_count"], 1)
        self.native_shape(ident)
        self.close(self.props(ident)["area_mm2"] - 100, 5 * 10)
        self.roundtrip()

    def test_stitch(self):
        a, b = self.sheet(), self.sheet(10, 0, 20, 10)
        c = self.sheet(10, 20, 20, 30, z=1)
        self.rejected(lambda: self.session.apply("surface_stitch", {"source_body_ids": [a, c], "tolerance": 0.001}))
        shifted = self.sheet(10, 0, 20, 10, z=1)
        self.rejected(lambda: self.session.apply("surface_stitch", {"source_body_ids": [a, shifted], "tolerance": 0.001}),
                      "joined no edges; 2 surface bodies stay separate with 8 free edges")
        ident = self.op("surface_stitch", source_body_ids=[a, b], tolerance=0.001)
        props = self.props(ident)
        self.close(props["area_mm2"], 200)
        self.close(props["free_boundary_length_mm"], 60)
        self.assertEqual(self.session.dag.bodies[ident].volume(), 0)
        self.assertNotIn(a, self.session.dag.bodies)
        edges = self.session.dag.safe._brep_features().surface_modify._edge_faces(self.native_shape(ident))
        self.assertEqual(sum(len(faces) == 2 for _, faces in edges), 1)
        self.roundtrip()

    def test_stitch_tolerance(self):
        a, b = self.sheet(), self.sheet(10.0005, 0, 20, 10)
        self.assertEqual(self.report(a, b)["free_edge_count"], 8)
        self.assertEqual(len(self.session.dag.bodies), 2)
        for ident in (a, b):
            self.native_shape(ident)
        with self.assertRaisesRegex(Exception, "tolerance 0.0001 mm joined no edges; 2 surface bodies stay separate with 8 free edges"):
            self.session.apply("surface_stitch", {"source_body_ids": [a, b], "tolerance": 0.0001})
        self.rejected(lambda: self.session.apply("surface_stitch", {"source_body_ids": [a, b], "tolerance": 0.0001}))
        self.assertEqual(set(self.kinds()), {a, b})
        self.assertEqual(self.report(a, b)["free_edge_count"], 8)
        for tolerance, error in ((-0.001, "invalid tolerance"), (float("inf"), "tolerance must be finite")):
            self.rejected(lambda: self.session.apply("surface_stitch", {"source_body_ids": [a, b], "tolerance": tolerance}), error)
        ident = self.op("surface_stitch", source_body_ids=[a, b], tolerance=0.001)
        self.assertEqual(len(self.session.dag.bodies), 1)
        self.assertEqual(self.report(ident)["free_edge_count"], 6)
        self.native_shape(ident)
        self.close(self.session.dag.nodes[ident].params["tolerance"], 0.001)
        self.roundtrip()

    def test_unstitch(self):
        self.assert_unstitch_seam()

    def assert_unstitch_seam(self):
        a, b = self.sheet(), self.sheet(10, 0, 20, 10)
        joined = self.op("surface_stitch", source_body_ids=[a, b], tolerance=0.001)
        self.close(self.props(joined)["free_boundary_length_mm"], 60)
        self.assertEqual(self.report(joined)["face_count"], 2)
        self.assertEqual(len(self.session.dag.bodies), 1)
        self.rejected(lambda: self.session.apply("surface_unstitch", {"edge_point": [0, 5, 0]}),
                      "no stitched seam within 0.001 mm of the selected point")
        self.rejected(lambda: self.session.apply("surface_unstitch", {"edge_point": [25, 5, 0]}),
                      "no stitched seam within 0.001 mm of the selected point")
        self.op("surface_unstitch", edge_point=[10, 5, 0])
        self.assertEqual(sorted(self.kinds()), [f"{joined[:-1]}{int(joined[1:]) + 1}:result:0".replace("n", "n", 1), f"n{int(joined[1:]) + 1}:result:1"])
        total = sum(self.props(i)["free_boundary_length_mm"] for i in self.session.dag.bodies)
        self.close(total, 80)
        report = self.report(*self.kinds())
        self.assertEqual((report["body_count"], report["face_count"]), (2, 2))
        self.close(report["area_mm2"], 200)
        self.roundtrip()

    def test_unstitch_solid_or_surface(self):
        box = self.op("box", length=10, width=10, height=10)
        top = base.NativeBrepAcceptanceTests.face_at(self, box, 10)
        self.rejected(lambda: self.session.apply("surface_unstitch", {"mode": "face", "face_ids": [99]}),
                      "unstitch face selection references a missing face")
        self.op("surface_unstitch", mode="face", face_ids=[top])
        areas = sorted(self.props(i)["area_mm2"] for i in self.session.dag.bodies)
        for a, b in zip(areas, [100, 500]):
            self.close(a, b)
        self.assertEqual(set(self.kinds().values()), {"sheet"})
        self.close(sum(self.props(i)["free_boundary_length_mm"] for i in self.session.dag.bodies), 80)
        self.assertEqual(sorted(len(self.native_faces(i)) for i in self.kinds()), [1, 5])
        top_sheet = next(i for i in self.kinds() if len(self.native_faces(i)) == 1)
        self.bbox([0, 0, 10], [10, 10, 10], top_sheet)
        self.roundtrip()
        self.setUp()
        self.assert_unstitch_seam()

    def test_merge(self):
        a, b = self.sheet(), self.sheet(10, 0, 20, 10)
        c = self.sheet(0, 20, 10, 30, z=1)
        self.rejected(lambda: self.session.apply("surface_merge", {"source_body_ids": [a, c]}))
        shifted = self.sheet(10, 0, 20, 10, z=1)
        self.rejected(lambda: self.session.apply("surface_merge", {"source_body_ids": [a, shifted]}), "merge faces are not coplanar")
        self.assertEqual(self.report(a, b)["face_count"], 2)
        ident = self.op("surface_merge", source_body_ids=[a, b])
        self.assertEqual(self.report(ident)["face_count"], 1)
        self.close(self.props(ident)["area_mm2"], 200)
        self.close(self.props(ident)["free_boundary_length_mm"], 60)
        self.native_shape(ident)
        self.roundtrip()

    def test_reverse_normal(self):
        source = self.sheet()
        sm = self.session.dag.safe._brep_features().surface_modify

        def boundary(body_id):
            return {frozenset(sm._edge_ends(edge)) for edge in sm._edges(self.native_shape(body_id))}

        def normal(body_id):
            face, = self.native_faces(body_id)
            surface = BRepAdaptor_Surface(face)
            u = (surface.FirstUParameter() + surface.LastUParameter()) / 2
            v = (surface.FirstVParameter() + surface.LastVParameter()) / 2
            tangent = surface.DN(u, v, 1, 0).Crossed(surface.DN(u, v, 0, 1)).Normalized()
            return tangent.Reversed().Coord() if face.Orientation() == TopAbs_REVERSED else tangent.Coord()

        before = boundary(source)
        self.assertEqual(self.report()["faces"][0]["normal"], [0, 0, 1])
        self.assertEqual(normal(source), (0, 0, 1))
        ident = self.op("surface_reverse_normal")
        self.assertEqual([round(x, 12) + 0 for x in self.report(ident)["faces"][0]["normal"]], [0, 0, -1])
        self.assertEqual(normal(ident), (0, 0, -1))
        self.close(self.props(ident)["area_mm2"], 100)
        self.bbox([0, 0, 0], [10, 10, 0], ident)
        self.close(self.props(ident)["free_boundary_length_mm"], 40)
        self.assertEqual(boundary(ident), before)
        self.native_shape(ident)
        self.op("cylinder", new_body=True)
        self.op("project_to_surface", target_body_id=self.session.dag.active_body_id, face_id=0)
        self.assertEqual(self.session.dag.body.kind, "curve")
        self.rejected(lambda: self.session.apply("surface_reverse_normal", {}))
        self.roundtrip()

    def test_reverse_normal_rejects_selected_solid(self):
        self.sheet()
        solid = self.op("box", length=10, width=10, height=10, new_body=True)
        self.assertTrue(self.session.dag.body.is_manifold_solid())
        self.session.select("face", 0, solid)
        self.assertEqual(self.session.dag.selection, {"kind": "face", "id": 0})
        self.session.save_document_to_backup()
        before = self.signature()
        saved = self.backup.read_bytes()
        with self.assertRaisesRegex(base.HistoryReplayError,
                                    f"surface_reverse_normal requires surface bodies; {solid} is a solid"):
            self.session.apply("surface_reverse_normal", {"source_body_ids": [solid]})
        self.assertEqual(self.signature(), before)
        self.assertEqual(self.backup.read_bytes(), saved)

    def test_reverse_normal_rejects_undefined_sheet_normal(self):
        good = self.sheet(20, 0, 30, 10)
        bad = self.op("ruled_surface", **DEGENERATE_RULED)
        face, = self.native_faces(bad)
        surface = BRepAdaptor_Surface(face)
        u = (surface.FirstUParameter() + surface.LastUParameter()) / 2
        v = (surface.FirstVParameter() + surface.LastVParameter()) / 2
        p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
        surface.D1(u, v, p, du, dv)
        self.close(du.Crossed(dv).Magnitude(), 0)
        good_normal = self.report(good)["faces"][0]["normal"]
        self.rejected(lambda: self.session.apply("surface_reverse_normal", {"source_body_ids": [bad]}),
                      re.escape("surface normal is undefined (degenerate surface)"))
        self.assertEqual(self.report(good)["faces"][0]["normal"], good_normal)

    def test_native_rejection_codes_preserve_surface_host_identity(self):
        solid = self.op("box")
        with self.assertRaises(base.HistoryReplayError) as caught:
            self.session.apply("surface_reverse_normal", {"source_body_ids": [solid]})
        details = self.session.dag.safe.modeling_error_details(caught.exception, "surface_reverse_normal")
        self.assertRegex(details["params"].pop("node_id"), r"^n\d+$")
        self.assertEqual(details, {"code": "native_feature_rejected", "params": {
            "operation": "surface_reverse_normal", "reason_code": "surface_body_required",
            "entity_id": solid, "body_kind": "solid"}})
        for operation in ("surface_scale", "native_extrude", "fillet"):
            fallback = self.session.dag.safe.modeling_error_details(ValueError("invalid geometry"), operation)
            self.assertEqual(fallback["code"], "native_feature_rejected")
            self.assertEqual(fallback["params"]["reason_code"], "invalid_geometry")
        self.assertEqual(self.session.dag.safe.modeling_error_details(ValueError(""), None), {})

    def test_scale(self):
        self.sheet()
        self.rejected(lambda: self.session.apply("surface_scale", {"factor": 0}), "invalid factor")
        ident = self.op("surface_scale", factor=2, origin=[0, 0, 0])
        self.bbox([0, 0, 0], [20, 20, 0], ident)
        self.close(self.props(ident)["area_mm2"], 400)
        self.native_shape(ident)
        self.roundtrip()

    def test_split_face_body(self):
        source = self.sheet()
        self.rejected(lambda: self.session.apply("surface_split", {"plane_origin": [15, 0, 0]}))
        self.rejected(lambda: self.session.apply("surface_split", {
            "source_body_ids": [source], "mode": "face", "plane_origin": [15, 0, 0], "plane_normal": [1, 0, 0],
        }), "split plane does not intersect the surface")
        ident = self.op("surface_split", mode="face", plane_origin=[5, 0, 0], plane_normal=[1, 0, 0])
        self.assertEqual(self.report(ident)["face_count"], 2)
        self.close(self.props(ident)["area_mm2"], 100)
        self.assertEqual(len(self.session.dag.bodies), 1)
        self.native_shape(ident)
        box = self.op("box", length=10, width=10, height=10, new_body=True)
        self.rejected(lambda: self.session.apply("surface_split", {
            "source_body_ids": [box], "mode": "body", "plane_origin": [15, 0, 0], "plane_normal": [1, 0, 0],
        }), "split plane does not intersect the body")
        self.op("surface_split", source_body_ids=[box], mode="body", plane_origin=[5, 0, 0], plane_normal=[1, 0, 0])
        solids = [b for b in self.session.dag.bodies.values() if b.kind == "solid"]
        self.assertEqual(len(solids), 2)
        for body in solids:
            self.close(body.volume(), 500)
            self.assertTrue(body.is_manifold_solid())
        self.roundtrip()

    def continuity_pair(self, mode, **extra):
        a = self.op("surface_quadratic_patch", u_range=[-10, 0], v_range=[0, 10], a=0.01, b=0)
        b = self.op("surface_continuity_patch", source_body_ids=[a], edge_point=[0, 5, 0], continuity=mode, **extra)
        return a, b, self.read_only("surface_continuity", {"body_id": a, "other_body_id": b, "edge_point": [0, 5, 0]})

    def assert_seam_derivatives(self, a, b, angle, curvature_b, curvature_a=0.02):
        sa, sb = [BRepAdaptor_Surface(self.native_faces(ident)[0]) for ident in (a, b)]
        for i in range(11):
            frames = []
            for surface, u in ((sa, sa.LastUParameter()), (sb, sb.FirstUParameter())):
                # V follows the straight seam, in either direction. U is the transverse profile.
                lo, hi = surface.FirstVParameter(), surface.LastVParameter()
                if surface.Value(u, lo).Y() > surface.Value(u, hi).Y():
                    lo, hi = hi, lo
                v = lo + (hi - lo) * i / 10
                p = surface.Value(u, v)
                d1, d2 = surface.DN(u, v, 1, 0), surface.DN(u, v, 2, 0)
                tangent = d1.Normalized()
                curvature = (d2 - tangent.Multiplied(d2.Dot(tangent))).Divided(d1.SquareMagnitude())
                frames.append((p, tangent, curvature))
            (pa, ta, ka), (pb, tb, kb) = frames
            self.close(pa.Distance(pb), 0)
            self.close(pa.X(), 0)
            self.close(pa.Y(), i)
            self.close(ta.Angle(tb), angle)
            for actual, expected in zip(ka.Coord() + kb.Coord(), (0, 0, curvature_a, 0, 0, curvature_b)):
                self.close(actual, expected)

    def assert_deleted_continuity_target_rejected(self, mode):
        self.op("surface_quadratic_patch", u_range=[-10, 0], v_range=[0, 10], a=0.01, b=0)
        deleted = self.session.dag.active_body_id
        self.session.apply("delete_feature", {"feature_id": deleted})
        self.assertNotIn(deleted, self.session.dag.bodies)
        self.rejected(lambda: self.session.apply("surface_continuity_patch", {
            "source_body_ids": [deleted], "edge_point": [0, 5, 0], "continuity": mode,
        }), f"surface_continuity_patch references missing body id '{deleted}'")
        box = self.op("box", length=10, width=10, height=10, new_body=True)
        frames = self.session.dag.body_meshes[box]["face_frames"]
        y10 = next(f["id"] for f in frames if f["centroid"][1] == 10)
        shell = self.op("remove_faces", face_ids=[y10])
        previous = self.session.dag.body_meshes[shell]["face_frames"]
        face = previous[-1]
        original = next(f["id"] for f in frames if f["centroid"] == face["centroid"])
        self.assertTrue(self.session.edit(self.session.dag.order[-1], {"face_ids": [y10, original]})["ok"])
        current = self.session.dag.body_meshes[shell]["face_frames"]
        self.assertEqual(len(current), len(previous) - 1)
        self.assertNotIn(face["centroid"], [f["centroid"] for f in current])
        self.rejected(lambda: self.session.apply("surface_continuity_patch", {
            "source_body_ids": [shell], "face_id": face["id"], "continuity": mode,
        }), rf"^continuity patch source face F{face['id'] + 1} is unavailable$")

    def test_continuity_g0(self):
        a, b, out = self.continuity_pair("g0")
        self.assertLessEqual(out["max"]["position_gap_mm"], 1e-6)
        self.close(out["max"]["tangent_angle_rad"], math.atan(0.1))
        self.assertEqual(out["achieved"], "g0")
        self.assert_seam_derivatives(a, b, math.atan(0.1), 0)
        self.rejected(lambda: self.session.apply("surface_continuity_patch", {"source_body_ids": [a], "continuity": "g0", "angle_deg": 0}))
        self.rejected(lambda: self.session.analyze("surface_continuity", {"body_id": a, "other_body_id": "n99"}))
        self.assert_deleted_continuity_target_rejected("g0")
        plane = self.op("surface_quadratic_patch", u_range=[-10, 0], v_range=[0, 10], a=0, b=0)
        angle = math.atan(0.1)
        join = self.op("surface_continuity_patch", source_body_ids=[plane], edge_point=[0, 5, 0],
                       continuity="g0", angle_deg=math.degrees(angle), length=10 / math.cos(angle))
        self.assert_seam_derivatives(plane, join, angle, 0, curvature_a=0)
        self.bbox([0, 0, 0], [10, 10, 1], join)
        gapped = self.op("surface_quadratic_patch", a=0, u_range=[0.0005, 10])
        failed = self.read_only("surface_continuity", {"body_id": plane, "other_body_id": gapped})
        self.close(failed["max"]["position_gap_mm"], 0.0005)
        self.assertGreater(failed["max"]["position_gap_mm"], failed["limits"]["position_gap_mm"])
        self.assertEqual(failed["achieved"], "none")
        self.assertIn("position_gap_mm", failed["failing"])
        self.roundtrip()

    def test_continuity_g1(self):
        a, b, out = self.continuity_pair("g1", curvature=0.04)
        self.assertLessEqual(out["max"]["tangent_angle_rad"], 1e-4)
        self.close(out["max"]["curvature_vector_difference_mm^-1"], 0.02)
        self.assertEqual(out["seam_samples"][5]["curvature_vector_b"][2], 0.04 if abs(out["seam_samples"][5]["curvature_vector_b"][2] - 0.04) < 1e-9 else None)
        self.assertEqual(out["achieved"], "g1")
        self.assert_seam_derivatives(a, b, 0, 0.04)
        self.rejected(lambda: self.session.apply("surface_continuity_patch", {"source_body_ids": [a], "continuity": "g1", "curvature": 0.02}))
        self.assert_deleted_continuity_target_rejected("g1")
        deflected = self.op("surface_continuity_patch", source_body_ids=[a], continuity="g0")
        failed = self.read_only("surface_continuity", {"body_id": a, "other_body_id": deflected})
        self.assert_seam_derivatives(a, deflected, math.atan(0.1), 0)
        self.assertGreater(failed["max"]["tangent_angle_rad"], failed["limits"]["tangent_angle_rad"])
        self.assertEqual(failed["achieved"], "g0")
        self.assertIn("tangent_angle_rad", failed["failing"])
        self.roundtrip()

    def joined_patch_refs(self, grades, **fixture):
        refs, supports = [], []
        for (op, params, start, end), grade in zip(joined_patch_fixture(**fixture), grades, strict=True):
            ident = self.op(op, **params)
            frame = boundary_frame(self.session.dag.body_meshes[ident], start, end)
            self.assertTrue(frame["path_ref"])
            refs.append({"body_id": ident, "edge_ref": frame["path_ref"], "continuity": grade})
            supports.append((ident, start, end))
        return refs, supports

    def assert_joined_patch_boundary(self, ident, supports, expected_angles):
        face, = self.native_faces(ident)
        self.assertEqual(self.props(ident)["free_edge_count"], len(supports))
        self.close(self.props(ident)["area_mm2"], 100)

        def samples(face, start, end):
            from OCP.TopAbs import TopAbs_EDGE
            from OCP.TopExp import TopExp_Explorer
            from OCP.TopoDS import TopoDS

            surface = BRepAdaptor_Surface(face)
            explorer = TopExp_Explorer(face, TopAbs_EDGE)
            while explorer.More():
                edge = TopoDS.Edge_s(explorer.Current())
                curve = BRepAdaptor_Curve(edge)
                lo, hi = curve.FirstParameter(), curve.LastParameter()
                a, b = curve.Value(lo), curve.Value(hi)
                if a.Distance(gp_Pnt(*end)) < 1e-6 and b.Distance(gp_Pnt(*start)) < 1e-6:
                    lo, hi = hi, lo
                    a, b = b, a
                if a.Distance(gp_Pnt(*start)) < 1e-6 and b.Distance(gp_Pnt(*end)) < 1e-6:
                    pcurve = BRepAdaptor_Curve2d(edge, face)
                    for i in range(21):
                        w = lo + (hi - lo) * i / 20
                        uv = pcurve.Value(w)
                        u, v = uv.Coord()
                        normal = surface.DN(u, v, 1, 0).Crossed(surface.DN(u, v, 0, 1))
                        yield surface.Value(u, v), normal
                    return
                explorer.Next()
            self.fail(f"no native boundary from {start} to {end}")

        for (source, start, end), expected in zip(supports, expected_angles, strict=True):
            with self.subTest(source=source, start=start, end=end):
                measured_gaps, measured_angles = [], []
                support, = self.native_faces(source)
                for (a, na), (b, nb) in zip(samples(support, start, end), samples(face, start, end), strict=True):
                    measured_gaps.append(a.Distance(b))
                    angle = na.Angle(nb)
                    measured_angles.append(min(angle, math.pi - angle))
                self.assertLessEqual(max(measured_gaps), 1e-6)
                if not expected:
                    self.assertLessEqual(max(measured_angles), 1e-4)
                for angle in measured_angles:
                    self.close(angle, expected)

    def test_joined_boundary_patch_g0_rejects_excessive_gap(self):
        grades = ("g1", "g0", "g1", "g0")
        refs, supports = self.joined_patch_refs(grades, tilted=True)
        # Selection order is not the wire order.
        joined = self.op("surface_continuity_patch", boundary_edges=[refs[i] for i in (0, 2, 3, 1)])
        self.assert_joined_patch_boundary(joined, supports, (0, 0, 0, math.atan(0.1)))
        gapped, gapped_supports = self.joined_patch_refs(grades, gap=0.0005, tilted=True)
        self.close(gp_Pnt(*gapped_supports[0][2]).Distance(gp_Pnt(*gapped_supports[1][1])), 0.0005)
        self.rejected(lambda: self.session.apply("surface_continuity_patch", {"boundary_edges": gapped}),
                      r"^patch boundary position gap exceeds 1e-06 mm$")
        self.roundtrip()

    def test_joined_boundary_patch_g1_rejects_excessive_angle(self):
        grades = ("g1",) * 4
        refs, supports = self.joined_patch_refs(grades)
        # Substitute only the inclined support into the same closed boundary.
        op, params, start, end = joined_patch_fixture(tilted=True)[-1]
        west_id = self.op(op, **params)
        frame = boundary_frame(self.session.dag.body_meshes[west_id], start, end)
        incompatible = [*refs[:-1], {"body_id": west_id, "edge_ref": frame["path_ref"], "continuity": "g1"}]
        joined = self.op("surface_continuity_patch", boundary_edges=refs)
        self.assert_joined_patch_boundary(joined, supports, (0,) * 4)
        self.assertEqual(self.session.dag.nodes[joined].params["source_body_ids"], [ref["body_id"] for ref in refs])
        west, = self.native_faces(west_id)
        surface = BRepAdaptor_Surface(west)
        normal = surface.DN(0, 5, 1, 0).Crossed(surface.DN(0, 5, 0, 1))
        self.close(normal.Angle(gp_Vec(0, 0, 1)), math.atan(0.1))
        self.rejected(lambda: self.session.apply("surface_continuity_patch", {"boundary_edges": incompatible}),
                      r"^patch boundary tangent angle exceeds 0.0001 rad$")
        self.rejected(lambda: self.session.edit(joined, {"boundary_edges": incompatible}),
                      r"^patch boundary tangent angle exceeds 0.0001 rad$")
        self.roundtrip()

    def test_continuity_g2(self):
        a, b, out = self.continuity_pair("g2")
        self.assertLessEqual(out["max"]["curvature_vector_difference_mm^-1"], 1e-5)
        self.close(out["seam_samples"][0]["curvature_vector_a"][2], 0.02)
        self.assertEqual(out["achieved"], "g2")
        self.assert_seam_derivatives(a, b, 0, 0.02)
        g1 = self.op("surface_continuity_patch", source_body_ids=[a], continuity="g1", curvature=0.04)
        failed = self.read_only("surface_continuity", {"body_id": a, "other_body_id": g1})
        self.assertEqual((failed["pass"]["curvature_vector_difference_mm^-1"], failed["failing"]), (False, ["curvature_vector_difference_mm^-1"]))
        self.rejected(lambda: self.session.analyze("surface_continuity", {"body_id": a, "other_body_id": "deleted"}))
        self.assert_deleted_continuity_target_rejected("g2")
        opposite = self.op("surface_quadratic_patch", a=-0.01, u_range=[0, 10])
        self.assert_seam_derivatives(a, opposite, 0, -0.02)
        failed = self.read_only("surface_continuity", {"body_id": a, "other_body_id": opposite})
        self.close(failed["max"]["curvature_vector_difference_mm^-1"], 0.04)
        self.assertEqual(failed["achieved"], "g1")
        self.assertEqual(failed["failing"], ["curvature_vector_difference_mm^-1"])
        self.roundtrip()

    def test_interior_rails_points(self):
        points = [[5, 5, 1.2], [5, 2.5, 0.9]]
        self.sheet(20, 0, 30, 10)
        self.rejected(lambda: self.session.apply("surface_patch_interior", {"points": [[15, 5, 2]]}))
        ident = self.op("surface_patch_interior", points=points)
        body = self.session.dag.bodies[ident]
        sm = self.session.dag.safe._brep_features().surface_modify
        for q in points + [[2.5, 5, 1], [7.5, 5, 1]]:
            self.assertLess(sm._dist(sm._vertex(q), body.raw), 1e-3)
        self.assertEqual(self.report(ident)["free_edge_count"], 4)
        self.roundtrip()

        from OCP.GeomAPI import GeomAPI_PointsToBSpline
        from OCP.TColgp import TColgp_Array1OfPnt
        self.setUp()
        params = INTERIOR_PATCH
        edges, rails, points = (params[key] for key in ("edges", "rails", "points"))
        patch = self.op("surface_patch_interior", **params)
        face, = self.native_faces(patch)
        self.assertEqual(self.kinds(), {patch: "sheet"})
        for point in points:
            self.assertLess(sm._dist(sm._vertex(point), face), 1e-3)
        for rail in rails:
            poles = TColgp_Array1OfPnt(1, len(rail))
            for i, point in enumerate(rail, 1):
                poles.SetValue(i, gp_Pnt(*point))
            curve = GeomAPI_PointsToBSpline(poles).Curve()
            lo, hi = curve.FirstParameter(), curve.LastParameter()
            for i in range(21):
                point = curve.Value(lo + (hi - lo) * i / 20)
                self.assertLess(sm._dist(sm._vertex(point.Coord()), face), 1e-3)
        self.assertEqual(self.report(patch)["free_edge_count"], 4)
        for a, b in zip(edges, edges[1:] + edges[:1]):
            for i in range(11):
                point = [(x * (10 - i) + y * i) / 10 for x, y in zip(a, b)]
                self.close(min(sm._dist(sm._vertex(point), e) for e in sm._edges(face)), 0)
        self.rejected(lambda: self.session.apply("surface_patch_interior", dict(params, points=[[15, 5, 2], points[1]])),
                      re.escape("interior point [15.0, 5.0, 2.0] lies outside the patch boundary"))
        self.roundtrip()

    def test_zebra_curvature_map_isocurve(self):
        a, b, _ = self.continuity_pair("g2")
        zebra_seams = []
        view = gp_Vec(1, 2, 3)
        for analysis, mode in (("environment_map_isocurve_zebra", "zebra"), ("environment_map_isocurve_zebra", "isocurve"), ("curvature_comb_map", "map")):
            for ident in (a, b):
                params = {"body_id": ident, "face_id": 0, "mode": mode}
                if mode == "zebra":
                    params["view_direction"] = view.Coord()
                out = self.read_only(analysis, params)
                self.assertEqual(out.get("mode"), mode)
                mesh = self.session.dag.body_meshes[ident]
                samples, = out["scalar_maps"]
                seam = [i for i, j in enumerate(samples["vertex_indices"]) if abs(mesh["positions"][3*j]) <= 1e-6]
                self.assertTrue(seam)
                if mode == "map":
                    for i in seam:
                        self.close(samples["values"][i], 0.02)
                elif mode == "zebra":
                    face = self.native_faces(ident)[0]
                    surface = BRepAdaptor_Surface(face)
                    projection_surface = BRep_Tool.Surface_s(face)
                    for i in seam:
                        vertex = samples["vertex_indices"][i]
                        point = gp_Pnt(*mesh["positions"][3 * vertex:3 * vertex + 3])
                        projection = GeomAPI_ProjectPointOnSurf(point, projection_surface)
                        self.assertGreater(projection.NbPoints(), 0)
                        u, v = projection.LowerDistanceParameters()
                        normal = surface.DN(u, v, 1, 0).Crossed(surface.DN(u, v, 0, 1)).Normalized()
                        reflected = view.Normalized().Mirrored(normal)
                        self.close(samples["values"][i], (1 + math.sin(12 * math.atan2(reflected.X(), reflected.Y()))) / 2)
                        for actual, component in zip(samples["rgb"][i], reflected.Coord()):
                            self.close(2 * actual - 1, component)
                    zebra_seams.append([(samples["values"][i], *samples["rgb"][i]) for i in seam])
                else:
                    surface = BRepAdaptor_Surface(self.native_faces(ident)[0])
                    u0, u1, v0, v1 = surface.FirstUParameter(), surface.LastUParameter(), surface.FirstVParameter(), surface.LastVParameter()
                    self.assertEqual(len(out["polylines"]), 16)
                    for idx, line in enumerate(out["polylines"]):
                        self.assertEqual(len(line), 65)
                        for j, point in enumerate(line):
                            u, v = ((idx + 1) / 9, j / 64) if idx < 8 else (j / 64, (idx - 7) / 9)
                            self.close(math.dist(point, surface.Value(u0 + u * (u1 - u0), v0 + v * (v1 - v0)).Coord()), 0)
                self.native_shape(ident)
        for stripe in zebra_seams[0] + zebra_seams[1]:
            for actual, expected in zip(stripe, zebra_seams[0][0]):
                self.close(actual, expected)
        seam = self.read_only("surface_continuity", {"body_id": a, "other_body_id": b})
        self.close(seam["seam_samples"][0]["curvature_vector_b"][2], 0.02)
        self.rejected(lambda: self.session.analyze("environment_map_isocurve_zebra", {"body_id": a, "face_id": 99, "mode": "zebra"}),
                      "stale face reference")
        for analysis, mode in (("environment_map_isocurve_zebra", "isocurve"), ("curvature_comb_map", "map")):
            self.rejected(lambda: self.session.analyze(analysis, {"body_id": a, "face_id": 99, "mode": mode}), "stale face reference")
        self.roundtrip()

    def test_validate_model(self):
        def open_fixture(filename):
            fixture = HERE / "fixtures" / filename
            source = fixture.read_bytes()
            out = self.session.open_exchange(filename, source)
            self.assertEqual([n["op"] for n in out["history"]], ["import_solid"])
            ident = out["active_body_id"]
            self.assertEqual(self.session.dag.bodies[ident].kind, "sheet")
            return ident, fixture, source

        shell, fixture, source = open_fixture(VALIDATION_FIXTURES[0])
        faces = self.native_faces(shell)
        self.assertEqual(len(faces), 5)
        for face in faces:
            props = GProp_GProps()
            BRepGProp.SurfaceProperties_s(face, props)
            self.assertLess(props.CentreOfMass().Y(), 10 - 1e-6)
        incident_faces = TopTools_IndexedDataMapOfShapeListOfShape()
        TopExp.MapShapesAndAncestors_s(self.session.dag.bodies[shell].raw, TopAbs_EDGE, TopAbs_FACE, incident_faces)
        self.assertEqual(sum(incident_faces.FindFromIndex(i).Extent() == 1
                             for i in range(1, incident_faces.Extent() + 1)), 4)
        out = self.read_only("surface_validate", {"body_ids": [shell]})
        self.assertEqual((out["face_count"], out["free_edge_count"], out["closed_solid"], out["auto_repair"]), (5, 4, False, False))
        self.rejected(lambda: self.session.analyze("surface_validate", {"body_ids": [shell], "face_id": 98}),
                      r"^validation target face is unavailable$")
        self.assertEqual(fixture.read_bytes(), source)
        self.roundtrip()
        a, b = self.sheet(20, 0, 30, 10), self.sheet(30.02, 0, 40, 10)
        gap = self.read_only("surface_validate", {"body_ids": [a, b]})
        self.assertEqual(gap["gap_count"], 1)
        self.close(gap["gaps"][0]["distance_mm"], 0.02)
        self.rejected(lambda: self.session.analyze("surface_validate", {"body_ids": ["missing"]}))

        flawed, fixture, source = open_fixture(VALIDATION_FIXTURES[1])
        out = self.read_only("surface_validate", {"body_ids": [flawed]})
        self.assertEqual((out["face_count"], out["gap_count"], out["auto_repair"]), (6, 1, False))
        witness, = out["gaps"]
        self.assertEqual({witness["edge_a_ref"], witness["edge_b_ref"]}, {"F2.E2", "F4.E2"})
        faces = self.native_faces(flawed)
        subshapes = self.session.dag.safe._brep_features().subshapes
        edge_a, edge_b = (subshapes(faces[i], TopAbs_EDGE)[1] for i in (1, 3))
        measured = BRepExtrema_DistShapeShape(edge_a, edge_b)
        self.assertTrue(measured.IsDone())
        self.close(measured.Value(), 0.02)
        self.close(witness["distance_mm"], 0.02)
        for point in witness["edge_a"]:
            self.close(min(math.dist(point, other) for other in witness["edge_b"]), 0.02)
        self.assertEqual(self.read_only("surface_validate", {"body_ids": [flawed], "face_id": 3})["gaps"], out["gaps"])
        self.assertEqual(self.read_only("surface_validate", {"body_ids": [flawed], "face_id": 0})["gaps"], [])
        self.rejected(lambda: self.session.analyze("surface_validate", {"body_ids": [flawed], "face_id": 98}),
                      r"^validation target face is unavailable$")
        self.assertEqual(fixture.read_bytes(), source)
        self.roundtrip()

    def test_surface_offset(self):
        source = self.sheet()
        self.rejected(lambda: self.session.apply("surface_offset", {"distance": 0}))
        self.rejected(lambda: self.session.apply("surface_offset", {"distance": float("inf")}), "distance must be finite")
        ident = self.op("surface_offset", distance=2)
        self.bbox([0, 0, 2], [10, 10, 2], ident)
        self.close(self.props(ident)["area_mm2"], 100)
        self.close(self.props(ident)["free_boundary_length_mm"], 40)
        self.native_shape(ident)
        self.assertIn(source, self.session.dag.bodies)
        self.op("surface_revolve")
        self.rejected(lambda: self.session.apply("surface_offset", {"distance": -5}), "would self-intersect")
        self.roundtrip()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--rows"]:
        print(json.dumps(ROWS, indent=1))
    else:
        unittest.main()
