"""Native OCCT acceptance for the 曲面片體／Patch rows (one valid + one invalid case each)."""

import json
import math
import sys
import unittest
from pathlib import Path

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


def square(x0, y0, x1, y1, z=0):
    return [[[x0, y0, z], [x1, y0, z]], [[x1, y0, z], [x1, y1, z]], [[x1, y1, z], [x0, y1, z]], [[x0, y1, z], [x0, y0, z]]]


class SurfacePatchRowTests(unittest.TestCase):
    setUp = base.NativeBrepAcceptanceTests.setUp
    close = base.NativeBrepAcceptanceTests.close
    signature = base.NativeBrepAcceptanceTests.signature
    rejected = base.NativeBrepAcceptanceTests.rejected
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
        out = self.session.analyze(analysis, params)
        self.assertTrue(out["ok"])
        self.assertEqual(self.signature(), before)
        return out

    def test_thicken(self):
        source = self.sheet()
        solid = self.op("surface_thicken", thickness=2)
        body = self.session.dag.bodies[solid]
        self.assertEqual(body.kind, "solid")
        self.close(body.volume(), 200)
        self.bbox([0, 0, 0], [10, 10, 2])
        self.assertEqual(self.report(solid)["free_edge_count"], 0)
        self.assertIn(source, self.session.dag.bodies)
        self.session.select_body(source)
        self.rejected(lambda: self.session.apply("surface_thicken", {"thickness": 0}))
        self.roundtrip()

    def test_press_pull(self):
        self.sheet()
        ident = self.op("surface_press_pull", distance=2)
        self.bbox([0, 0, 2], [10, 10, 2], ident)
        self.close(self.props()["area_mm2"], 100)
        self.assertEqual(self.session.dag.bodies[ident].volume(), 0)
        self.assertEqual(len(self.session.dag.bodies), 1)
        self.rejected(lambda: self.session.apply("surface_press_pull", {"distance": 0}))
        self.roundtrip()

    def test_fillet_chamfer(self):
        for op, size, blend in (("surface_fillet", "radius", 10 * math.pi), ("surface_chamfer", "distance", 20 * math.sqrt(2))):
            self.setUp()
            a = self.op("surface_patch", edges=[[[0, 0, 0], [0, 10, 0]], [[0, 10, 0], [0, 10, 10]], [[0, 10, 10], [0, 0, 10]], [[0, 0, 10], [0, 0, 0]]])
            b = self.op("surface_patch", edges=[[[0, 0, 0], [10, 0, 0]], [[10, 0, 0], [10, 0, 10]], [[10, 0, 10], [0, 0, 10]], [[0, 0, 10], [0, 0, 0]]])
            self.rejected(lambda: self.session.apply(op, {"source_body_ids": [a, b], "edge_point": [0, 0, 5], size: 11}))
            ident = self.op(op, source_body_ids=[a, b], edge_point=[0, 0, 5], **{size: 2})
            faces = self.report(ident)["faces"]
            self.assertEqual(len(faces), 3)
            self.close(sorted(f["area_mm2"] for f in faces)[0] if op == "surface_fillet" else min(faces, key=lambda f: abs(f["area_mm2"] - blend))["area_mm2"], blend)
            self.close(self.props(ident)["area_mm2"], 160 + blend)
            self.assertEqual(self.session.dag.bodies[ident].kind, "sheet")
            self.roundtrip()

    def test_trim(self):
        self.sheet()
        self.rejected(lambda: self.session.apply("surface_trim", {"center": [50, 50, 0], "radius": 3}))
        ident = self.op("surface_trim", center=[5, 5, 0], radius=3)
        self.close(self.props(ident)["area_mm2"], 100 - 9 * math.pi)
        self.assertEqual(self.report(ident)["faces"][0]["loops"], 2)
        self.close(self.props(ident)["free_boundary_length_mm"], 40 + 6 * math.pi)
        self.roundtrip()

    def test_untrim(self):
        self.sheet()
        self.op("surface_trim", center=[5, 5, 0], radius=3)
        self.rejected(lambda: self.session.apply("surface_untrim", {"edge_point": [10, 5, 0]}))
        ident = self.op("surface_untrim", edge_point=[8, 5, 0])
        self.close(self.props(ident)["area_mm2"], 100)
        self.assertEqual(self.report(ident)["faces"][0]["loops"], 1)
        self.roundtrip()

    def test_extend(self):
        self.sheet()
        self.rejected(lambda: self.session.apply("surface_extend", {"edge_point": [5, 5, 0], "distance": 5}))
        ident = self.op("surface_extend", edge_point=[10, 5, 0], distance=5)
        self.bbox([0, 0, 0], [15, 10, 0], ident)
        self.close(self.props(ident)["area_mm2"], 150)
        self.assertEqual(self.report(ident)["face_count"], 1)
        self.roundtrip()

    def test_stitch(self):
        a, b = self.sheet(), self.sheet(10, 0, 20, 10)
        c = self.sheet(10, 20, 20, 30, z=1)
        self.rejected(lambda: self.session.apply("surface_stitch", {"source_body_ids": [a, c], "tolerance": 0.001}))
        ident = self.op("surface_stitch", source_body_ids=[a, b], tolerance=0.001)
        props = self.props(ident)
        self.close(props["area_mm2"], 200)
        self.close(props["free_boundary_length_mm"], 60)
        self.assertEqual(self.session.dag.bodies[ident].volume(), 0)
        self.assertNotIn(a, self.session.dag.bodies)
        self.roundtrip()

    def test_stitch_tolerance(self):
        a, b = self.sheet(), self.sheet(10.0005, 0, 20, 10)
        self.assertEqual(self.report(a, b)["free_edge_count"], 8)
        with self.assertRaisesRegex(Exception, "tolerance 0.0001 mm joined no edges; 2 surface bodies stay separate with 8 free edges"):
            self.session.apply("surface_stitch", {"source_body_ids": [a, b], "tolerance": 0.0001})
        self.rejected(lambda: self.session.apply("surface_stitch", {"source_body_ids": [a, b], "tolerance": 0.0001}))
        ident = self.op("surface_stitch", source_body_ids=[a, b], tolerance=0.001)
        self.assertEqual(len(self.session.dag.bodies), 1)
        self.assertEqual(self.report(ident)["free_edge_count"], 6)
        self.roundtrip()

    def test_unstitch(self):
        a, b = self.sheet(), self.sheet(10, 0, 20, 10)
        joined = self.op("surface_stitch", source_body_ids=[a, b], tolerance=0.001)
        self.close(self.props(joined)["free_boundary_length_mm"], 60)
        self.rejected(lambda: self.session.apply("surface_unstitch", {"edge_point": [0, 5, 0]}))
        self.op("surface_unstitch", edge_point=[10, 5, 0])
        self.assertEqual(sorted(self.kinds()), [f"{joined[:-1]}{int(joined[1:]) + 1}:result:0".replace("n", "n", 1), f"n{int(joined[1:]) + 1}:result:1"])
        total = sum(self.props(i)["free_boundary_length_mm"] for i in self.session.dag.bodies)
        self.close(total, 80)
        self.roundtrip()

    def test_unstitch_solid_or_surface(self):
        box = self.op("box", length=10, width=10, height=10)
        top = base.NativeBrepAcceptanceTests.face_at(self, box, 10)
        self.rejected(lambda: self.session.apply("surface_unstitch", {"mode": "face", "face_ids": [99]}))
        self.op("surface_unstitch", mode="face", face_ids=[top])
        areas = sorted(self.props(i)["area_mm2"] for i in self.session.dag.bodies)
        for a, b in zip(areas, [100, 500]):
            self.close(a, b)
        self.assertEqual(set(self.kinds().values()), {"sheet"})
        self.close(sum(self.props(i)["free_boundary_length_mm"] for i in self.session.dag.bodies), 80)
        self.roundtrip()

    def test_merge(self):
        a, b = self.sheet(), self.sheet(10, 0, 20, 10)
        c = self.sheet(0, 20, 10, 30, z=1)
        self.rejected(lambda: self.session.apply("surface_merge", {"source_body_ids": [a, c]}))
        ident = self.op("surface_merge", source_body_ids=[a, b])
        self.assertEqual(self.report(ident)["face_count"], 1)
        self.close(self.props(ident)["area_mm2"], 200)
        self.close(self.props(ident)["free_boundary_length_mm"], 60)
        self.roundtrip()

    def test_reverse_normal(self):
        self.sheet()
        self.assertEqual(self.report()["faces"][0]["normal"], [0, 0, 1])
        ident = self.op("surface_reverse_normal")
        self.assertEqual([round(x, 12) + 0 for x in self.report(ident)["faces"][0]["normal"]], [0, 0, -1])
        self.close(self.props(ident)["area_mm2"], 100)
        self.op("cylinder", new_body=True)
        self.op("project_to_surface", target_body_id=self.session.dag.active_body_id, face_id=0)
        self.assertEqual(self.session.dag.body.kind, "curve")
        self.rejected(lambda: self.session.apply("surface_reverse_normal", {}))
        self.roundtrip()

    def test_scale(self):
        self.sheet()
        self.rejected(lambda: self.session.apply("surface_scale", {"factor": 0}))
        ident = self.op("surface_scale", factor=2, origin=[0, 0, 0])
        self.bbox([0, 0, 0], [20, 20, 0], ident)
        self.close(self.props(ident)["area_mm2"], 400)
        self.roundtrip()

    def test_split_face_body(self):
        self.sheet()
        self.rejected(lambda: self.session.apply("surface_split", {"plane_origin": [15, 0, 0]}))
        ident = self.op("surface_split", mode="face", plane_origin=[5, 0, 0], plane_normal=[1, 0, 0])
        self.assertEqual(self.report(ident)["face_count"], 2)
        self.close(self.props(ident)["area_mm2"], 100)
        box = self.op("box", length=10, width=10, height=10, new_body=True)
        self.op("surface_split", source_body_ids=[box], mode="body", plane_origin=[5, 0, 0], plane_normal=[1, 0, 0])
        solids = [b for b in self.session.dag.bodies.values() if b.kind == "solid"]
        self.assertEqual(len(solids), 2)
        for body in solids:
            self.close(body.volume(), 500)
        self.roundtrip()

    def continuity_pair(self, mode, **extra):
        a = self.op("surface_quadratic_patch", u_range=[-10, 0], v_range=[0, 10], a=0.01, b=0)
        b = self.op("surface_continuity_patch", source_body_ids=[a], edge_point=[0, 5, 0], continuity=mode, **extra)
        return a, b, self.read_only("surface_continuity", {"body_id": a, "other_body_id": b, "edge_point": [0, 5, 0]})

    def test_continuity_g0(self):
        a, b, out = self.continuity_pair("g0")
        self.assertLessEqual(out["max"]["position_gap_mm"], 1e-6)
        self.close(out["max"]["tangent_angle_rad"], math.atan(0.1))
        self.assertEqual(out["achieved"], "g0")
        self.rejected(lambda: self.session.apply("surface_continuity_patch", {"source_body_ids": [a], "continuity": "g0", "angle_deg": 0}))
        self.rejected(lambda: self.session.analyze("surface_continuity", {"body_id": a, "other_body_id": "n99"}))
        self.roundtrip()

    def test_continuity_g1(self):
        a, b, out = self.continuity_pair("g1", curvature=0.04)
        self.assertLessEqual(out["max"]["tangent_angle_rad"], 1e-4)
        self.close(out["max"]["curvature_vector_difference_mm^-1"], 0.02)
        self.assertEqual(out["seam_samples"][5]["curvature_vector_b"][2], 0.04 if abs(out["seam_samples"][5]["curvature_vector_b"][2] - 0.04) < 1e-9 else None)
        self.assertEqual(out["achieved"], "g1")
        self.rejected(lambda: self.session.apply("surface_continuity_patch", {"source_body_ids": [a], "continuity": "g1", "curvature": 0.02}))
        self.roundtrip()

    def test_continuity_g2(self):
        a, b, out = self.continuity_pair("g2")
        self.assertLessEqual(out["max"]["curvature_vector_difference_mm^-1"], 1e-5)
        self.close(out["seam_samples"][0]["curvature_vector_a"][2], 0.02)
        self.assertEqual(out["achieved"], "g2")
        g1 = self.op("surface_continuity_patch", source_body_ids=[a], continuity="g1", curvature=0.04)
        failed = self.read_only("surface_continuity", {"body_id": a, "other_body_id": g1})
        self.assertEqual((failed["pass"]["curvature_vector_difference_mm^-1"], failed["failing"]), (False, ["curvature_vector_difference_mm^-1"]))
        self.rejected(lambda: self.session.analyze("surface_continuity", {"body_id": a, "other_body_id": "deleted"}))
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

    def test_zebra_curvature_map_isocurve(self):
        a, b, _ = self.continuity_pair("g2")
        for analysis, mode in (("environment_map_isocurve_zebra", "zebra"), ("environment_map_isocurve_zebra", "isocurve"), ("curvature_comb_map", "map")):
            for ident in (a, b):
                out = self.read_only(analysis, {"body_id": ident, "face_id": 0, "mode": mode})
                self.assertEqual(out.get("mode"), mode)
        seam = self.read_only("surface_continuity", {"body_id": a, "other_body_id": b})
        self.close(seam["seam_samples"][0]["curvature_vector_b"][2], 0.02)
        self.rejected(lambda: self.session.analyze("environment_map_isocurve_zebra", {"body_id": a, "face_id": 99, "mode": "zebra"}))
        self.roundtrip()

    def test_validate_model(self):
        box = self.op("box", length=10, width=10, height=10)
        frames = self.session.dag.body_meshes[box]["face_frames"]
        y10 = next(f["id"] for f in frames if abs(f["centroid"][1] - 10) < 1e-6 and f["normal"][1] > .999)
        shell = self.op("remove_faces", face_ids=[y10])
        out = self.read_only("surface_validate", {"body_ids": [shell]})
        self.assertEqual((out["face_count"], out["free_edge_count"], out["closed_solid"], out["auto_repair"]), (5, 4, False, False))
        a, b = self.sheet(20, 0, 30, 10), self.sheet(30.02, 0, 40, 10)
        gap = self.read_only("surface_validate", {"body_ids": [a, b]})
        self.assertEqual(gap["gap_count"], 1)
        self.close(gap["gaps"][0]["distance_mm"], 0.02)
        self.rejected(lambda: self.session.analyze("surface_validate", {"body_ids": ["missing"]}))
        self.roundtrip()

    def test_surface_offset(self):
        source = self.sheet()
        self.rejected(lambda: self.session.apply("surface_offset", {"distance": 0}))
        ident = self.op("surface_offset", distance=2)
        self.bbox([0, 0, 2], [10, 10, 2], ident)
        self.close(self.props(ident)["area_mm2"], 100)
        self.assertIn(source, self.session.dag.bodies)
        self.op("surface_revolve")
        self.rejected(lambda: self.session.apply("surface_offset", {"distance": -5}))
        self.roundtrip()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--rows"]:
        print(json.dumps(ROWS, indent=1))
    else:
        unittest.main()
