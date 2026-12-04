from __future__ import annotations

import importlib
import io
import json
import math
import os
import subprocess
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from OCP.BRepGProp import BRepGProp
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepTools import BRepTools
from OCP.GeomAbs import GeomAbs_BSplineCurve
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopoDS import TopoDS, TopoDS_Shape

BRepBuilderAPI = importlib.import_module("OCP.BRepBuilderAPI")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viewer
from viewer import Session
import test_hole_thread as hole_thread


def combine(parts):
    volume = sum(v for v, _, _ in parts)
    center = [sum(v * c[i] for v, c, _ in parts) / volume for i in range(3)]
    matrix = [[0.0] * 3 for _ in range(3)]
    for v, c, inertia in parts:
        d = [c[i] - center[i] for i in range(3)]
        for i in range(3):
            for j in range(3):
                matrix[i][j] += inertia[i][j] + v * ((sum(x*x for x in d) if i == j else 0) - d[i] * d[j])
    return volume, center, matrix


def cube(center):
    return 1000, center, [[1000 * 100 / 6 if i == j else 0 for j in range(3)] for i in range(3)]


def wedge_expected(mode):
    def integral(n):
        return (45 ** (n + 1) - (-5) ** (n + 1)) / (n + 1)

    def xh(n, m):
        return sum(math.comb(m, k) * 10 ** (m-k) * 0.1 ** k * integral(n+k) for k in range(m+1))

    volume = 10 * xh(0, 1)
    mx, mz = 10 * xh(1, 1), 5 * xh(0, 2)
    qx, qy, qz, qxz = 10 * xh(2, 1), volume * 25 / 3, 10 / 3 * xh(0, 3), 5 * xh(1, 2)
    for x in (0, 20, 40):
        h = 10 + 0.1 * x
        bottom = 0 if mode == "adjust" else h - 10
        depth = h - bottom
        volume -= math.pi * depth
        mx -= math.pi * (x * depth + 0.1 / 4)
        mz -= math.pi / 2 * (h*h - bottom*bottom + 0.01 / 4)
        qx -= math.pi * (x*x*depth + (depth + 2*x*0.1) / 4)
        qy -= math.pi * depth / 4
        qz -= math.pi * ((h**3 - bottom**3) / 3 + h*0.01 / 4)
        qxz -= math.pi / 2 * (x*(h*h-bottom*bottom) + (x*0.01+2*h*0.1) / 4)
    cx, cz = mx/volume, mz/volume
    return volume, [cx, 0, cz], [
        [qy+qz-volume*cz*cz, 0, -qxz+volume*cx*cz],
        [0, qx+qz-volume*(cx*cx+cz*cz), 0],
        [-qxz+volume*cx*cz, 0, qx+qy-volume*cx*cx],
    ]


class DefaultMassPropertiesTests(unittest.TestCase):
    def close(self, actual, expected):
        self.assertAlmostEqual(actual, expected, delta=1e-6 * max(1, abs(expected)))

    def precision_artifact(self, name, record):
        if artifact_dir := os.environ.get("CAD_GATE_ARTIFACT_DIR"):
            root = Path(__file__).resolve().parents[2]
            record["head"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
            record["source_commit"] = record["head"]
            record["dirty"] = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=root, text=True).strip())
            checkout = json.loads((Path(artifact_dir).parent / "checkout.json").read_text())
            self.assertEqual(record["head"], checkout["HEAD"])
            self.assertFalse(record["dirty"])
            directory = Path(artifact_dir) / "mass-full-gk"
            directory.mkdir(parents=True, exist_ok=True)
            (directory / f"{name}.json").write_text(json.dumps(record, indent=2))

    @contextmanager
    def capture_gk(self, safe):
        scalar, face, whole = safe._gk_scalar_properties, safe._gk_face_properties, BRepGProp.VolumePropertiesGK_s
        trace, faces, groups = [], [], []
        current = None
        def integrate_scalar(*args):
            nonlocal current
            current = len(groups)
            groups.append(current)
            try:
                return scalar(*args)
            finally:
                current = None
        def integrate_face(*args):
            props, error = face(*args)
            ident = next((index for index, (group, candidate) in enumerate(faces)
                          if group == current and candidate.IsEqual(args[0])), len(faces))
            if ident == len(faces):
                faces.append((current, args[0]))
            trace.append({"scope": "face", "integration": current, "face": ident,
                          "accuracy": args[2], "error": error, "error_kind": "absolute",
                          "centroid": False, "volume": props.Mass()})
            return props, error
        def integrate_whole(*args):
            error = whole(*args)
            trace.append({"scope": "whole", "accuracy": args[2], "centroid": args[5],
                          "error": error, "error_kind": "relative", "volume": args[1].Mass()})
            return error
        with patch.object(safe, "_gk_scalar_properties", side_effect=integrate_scalar), \
                patch.object(safe, "_gk_face_properties", side_effect=integrate_face), \
                patch.object(BRepGProp, "VolumePropertiesGK_s", side_effect=integrate_whole):
            yield trace

    def scalar_error_estimates(self, trace):
        groups = {}
        for row in trace:
            if row["scope"] != "face":
                continue
            initial, final = groups.setdefault(row["integration"], ({}, {}))
            initial.setdefault(row["face"], row)
            final[row["face"]] = row
        def error(rows):
            volume = sum(row["volume"] for row in rows.values())
            estimate = sum(row["error"] for row in rows.values())
            return estimate / volume if volume > math.ulp(1.) else estimate
        return [{"integration": group, "initial_relative_error": error(initial),
                 "final_relative_error": error(final), "face_count": len(initial),
                 "refined_faces": [face for face in initial if final[face]["accuracy"] < initial[face]["accuracy"]]}
                for group, (initial, final) in groups.items()]

    def threaded_fixture(self, internal=False):
        safe = hole_thread.safe
        spec = safe.thread_specification("M10x1.5")
        blank = safe.cylinder((0, 0, 0), 8 if internal else 5, 10)
        if internal:
            blank = safe.boolean_difference(blank, safe.cylinder((0, 0, -1), spec["tap_drill"] / 2, 12))
        surface = next(face for face in safe.tessellate(blank)["face_surfaces"]
                       if face["kind"] == "cylinder"
                       and abs(face["radius"] - (spec["tap_drill"] / 2 if internal else 5)) < 1e-6)
        query = safe.cylindrical_face_query(blank, surface["id"], [surface["radius"], 0, 5])
        threaded = safe.thread(blank, query, designation="M10x1.5", pitch=1.5,
                               fit_class="6H" if internal else "6g", mode="modeled", hand="left",
                               full_length=False, length=6, offset=1)
        return safe, blank, threaded

    def test_command_reuses_fresh_measurement_and_invalidates_changed_body(self):
        session = Session()
        session.dag.load_definitions([])
        safe = session.dag.safe
        with patch.object(safe, "measure_solid", wraps=safe.measure_solid) as measured:
            session.payload()
            self.assertEqual(measured.call_count, 0)
            first = session.apply("box", {"length": 2, "width": 3, "height": 4})
            self.assertEqual(measured.call_count, 1)
            self.close(first["physical"]["model"]["volume_mm3"], 24)
            session.payload()
            self.assertEqual(measured.call_count, 1)
            edited = session.edit(first["history"][-1]["id"], {"length": 4})
            self.assertEqual(measured.call_count, 2)
            self.close(edited["physical"]["model"]["volume_mm3"], 48)
            self.close(edited["physical"]["model"]["centroid_mm"][0], 2)

    def test_command_measurement_cache_follows_upstream_plane_edit(self):
        session = Session()
        session.dag.load_definitions([])
        plane = session.apply("plane_points", {"a": [1, 2, 3], "b": [11, 2, 3], "c": [1, 12, 4]})
        plane_id = plane["history"][-1]["id"]
        session.apply("sketch", {"plane_ref": plane["plane"]["ref"]})
        safe = session.dag.safe
        with patch.object(safe, "measure_solid", wraps=safe.measure_solid) as measured:
            first = session.apply("sketch_extrude", {"distance": 4, "result_mode": "separate"})
            self.assertEqual(measured.call_count, 1)
            edited = session.edit(plane_id, {"a": [1, 2, 8], "b": [11, 2, 8], "c": [1, 12, 9]})
            self.assertEqual(measured.call_count, 2)
            before, after = first["physical"]["model"], edited["physical"]["model"]
            self.close(after["volume_mm3"], before["volume_mm3"])
            for index, delta in enumerate((0, 0, 5)):
                self.close(after["centroid_mm"][index], before["centroid_mm"][index] + delta)

    def test_removed_window_has_real_mass_properties_after_adaptive_refinement(self):
        safe, blank, threaded = self.threaded_fixture()
        removed = safe.boolean_difference(blank, threaded)
        body = safe.boolean_intersection(removed, safe.cylinder((0, 0, 1), 9, 6))
        with self.capture_gk(safe) as trace:
            measured = safe.measure_solid(body)
        self.assertTrue(measured["available"], measured)
        self.assertTrue(math.isfinite(measured["volume_mm3"]))
        self.assertGreater(measured["volume_mm3"], 0)
        self.assertEqual(measured["volume_mm3"], body.volume())
        errors = self.scalar_error_estimates(trace)
        self.assertTrue(any(row["initial_relative_error"] > safe.VOLUME_ACCURACY for row in errors))
        self.assertTrue(all(row["final_relative_error"] <= safe.VOLUME_ACCURACY for row in errors))
        self.assertTrue(any(row["refined_faces"] for row in errors))
        self.precision_artifact("removed-window-measured", {"measurement": measured, "gk_integrations": trace,
                                                         "gk_error_estimates": errors, "scalar_refinement_taken": True})

    def properties(self, session, expected):
        payload = session.payload()
        measured = payload["physical"]["model"]
        self.assertTrue(measured["available"], measured.get("reason"))
        self.assertTrue(measured["exact"])
        self.assertEqual(measured["accuracy"], "exact")
        self.close(measured["volume_mm3"], expected[0])
        for i in range(3):
            self.close(measured["centroid_mm"][i], expected[1][i])
            for j in range(3):
                self.close(measured["inertia_mm5"][i][j], expected[2][i][j])
                self.close(measured["inertia_kg_mm2"][i][j], expected[2][i][j] * session.material["density_kg_m3"] / 1e9)
        for body in payload["bodies"]:
            self.assertEqual(body["mesh"]["backend"], "occt")
            self.assertEqual(body["mesh"]["volume_accuracy"], "exact")
            self.assertTrue(body["physical"]["exact"])
            self.assertIsNotNone(body["physical"]["inertia_kg_mm2"])
        return measured

    def test_default_rect_circ_segment_and_mirror(self):
        cases = [
            ("pattern_rect", {}, {"count_u": 3, "count_v": 1, "spacing_u": 20}, [(5,5,5), (25,5,5), (45,5,5)]),
            ("pattern_circ", {"origin": [10,-5,0]}, {"count": 4}, [(15,0,5), (0,15,5), (-15,0,5), (0,-15,5)]),
            ("pattern_path", {}, {"count": 3, "path_start": [0,0,0], "path_end": [24,0,0]}, [(5,5,5), (17,5,5), (29,5,5)]),
            ("mirror", {"origin": [2,0,0]}, {"point": [0,0,0], "normal": [1,0,0]}, [(7,5,5), (-7,5,5)]),
        ]
        for op, seed, params, centers in cases:
            with self.subTest(op=op):
                session = Session()
                session.apply("box", seed)
                session.apply(op, {**params, "result_mode": "separate"})
                self.assertEqual(len(session.dag.bodies), len(centers))
                result = self.properties(session, combine([cube(c) for c in centers]))
                for body, center in zip(session.payload()["bodies"], centers):
                    for actual, expected in zip(body["physical"]["centroid_mm"], center):
                        self.close(actual, expected)
                reopened = Session()
                reopened.load_document(json.loads(json.dumps(session.save_document())))
                self.properties(reopened, combine([cube(c) for c in centers]))
                print(f"mass acceptance {op}: volume={result['volume_mm3']:.6f}, centroid={[round(v,6) for v in result['centroid_mm']]}, inertia=exact")

    def test_default_curved_paths_both_orientations(self):
        for orientation in ("identical", "path_direction"):
            session = Session()
            session.apply("box", {"origin": [20,0,0]})
            sk = viewer._hist._sketch.empty_sketch()
            viewer._hist._sketch.add_circle(sk, [0,0], 20, "path")
            session.apply("sketch", sk)
            source = session.dag.order[-1]
            session.apply("pattern_path", {"count": 3, "path_source": "sketch", "path_sketch_id": source,
                "path_curve_ref": "path", "path_fraction": 0.25, "orientation": orientation, "result_mode": "separate"})
            centers = []
            for angle in (0, math.pi/4, math.pi/2):
                c, s = math.cos(angle), math.sin(angle)
                centers.append([20*c+5,20*s+5,5] if orientation == "identical" else [25*c-5*s,25*s+5*c,5])
            self.properties(session, combine([cube(c) for c in centers]))

    def test_default_hole_adjust_and_identical_moments(self):
        for mode in ("adjust", "identical"):
            session = Session()
            session.apply("box", {"origin": [-5,-5,0], "length": 50, "width": 10, "height": 20})
            session.apply("planar_cut", {"point": [0,0,10], "normal": [0.1,0,-1]})
            session.apply("hole", {"origin": [0,0,10], "direction": [0,0,-1], "diameter": 2,
                "extent": "to_object", "target_point": [0,0,0], "target_normal": [0,0,1]})
            seed = session.dag.order[-1]
            session.apply("pattern_feature", {"seed_hole_id": seed, "count": 3, "spacing": 20, "direction": [1,0,0], "compute": mode})
            result = self.properties(session, wedge_expected(mode))
            print(f"mass acceptance hole {mode}: volume={result['volume_mm3']:.6f}, centroid/inertia=analytic wedge integrals")

    def test_default_sketch_circles_and_reflected_inertia(self):
        session = Session()
        sk = viewer._hist._sketch.empty_sketch()
        viewer._hist._sketch.add_circle(sk, [0,0], 1, "seed")
        session.apply("sketch", sk)
        session.sketch_action("pattern_rect", {"params": {"entities": ["seed"], "count_u": 3, "spacing_u": 5}})
        session.apply("sketch_extrude", {"distance": 4})
        matrix = [[19*math.pi/3,0,0],[0,19*math.pi/3,0],[0,0,2*math.pi]]
        self.properties(session, combine([(4*math.pi,[x,0,2],matrix) for x in (0,5,10)]))
        print("mass acceptance sketch circles: volume=12*pi, centroid=[5,0,2], inertia=analytic cylinders")
        safe = session.dag.safe
        body = safe.boolean_union(safe.box((1,2,0),2,3,4), safe.box((3,2,0),1,1,1))
        before = safe.measure_solid(body)
        after = safe.measure_solid(safe.mirror(body))
        self.assertGreater(abs(before["inertia_mm5"][0][1]), 0.01)
        for i in range(3):
            for j in range(3):
                self.close(after["inertia_mm5"][i][j], before["inertia_mm5"][i][j] * (-1 if (i == 0) != (j == 0) else 1))

    def test_approximate_flags_empty_and_foreign_topology_warning(self):
        session = Session()
        safe = session.dag.safe
        approximate = safe.measure_solid(safe.Solid("usd-brep", object()))
        self.assertFalse(approximate["available"])
        self.assertEqual(approximate["accuracy"], "approximate")
        with patch.object(session, "_measure_body", return_value=approximate):
            physical = session._physical_payload()
            self.assertEqual(physical["part"]["accuracy"], "approximate")
            self.assertEqual(physical["model"]["accuracy"], "approximate")
            self.assertNotIn("inertia_mm5", physical["part"])
        self.assertFalse(safe.sum_mass_properties([])["available"])
        self.assertFalse(safe.sum_mass_properties([approximate])["exact"])

    def curved_sweep(self):
        safe = viewer._hist._load_safe()
        guide = safe.native_feature("cylinder", {"radius": 10, "height": 10})
        body = safe.native_feature("native_sweep", {
            "guide_mode": "surface", "guide_body_id": "guide", "guide_face_id": 0,
            "path_uv": [[0, 5], [math.pi / 2, 5]], "radius": 1,
        }, {"guide": guide})
        return safe, body

    def test_curved_sweep_volume_centroid_and_inertia(self):
        safe, body = self.curved_sweep()
        with patch.object(safe, "_gk_face_properties", wraps=safe._gk_face_properties) as integrate, \
                patch.object(BRepGProp, "VolumePropertiesGK_s", wraps=BRepGProp.VolumePropertiesGK_s) as whole, \
                patch.object(BRepBuilderAPI, "BRepBuilderAPI_NurbsConvert", wraps=BRepBuilderAPI.BRepBuilderAPI_NurbsConvert) as convert:
            measured = safe.measure_solid(body)
        convert.assert_not_called()
        self.assertTrue(measured["available"], measured.get("reason"))
        self.assertTrue(integrate.called)
        self.assertTrue(all(not call.args[5] for call in whole.call_args_list))
        mass = 5 * math.pi ** 2
        center = 2 / math.pi * (10 + 1 / 40)
        expected = [
            [mass * (50 + 5 / 8 - center ** 2), mass * (center ** 2 - 100.75 / math.pi), 0],
            [mass * (center ** 2 - 100.75 / math.pi), mass * (50 + 5 / 8 - center ** 2), 0],
            [0, 0, mass * (100.75 - 2 * center ** 2)],
        ]
        self.close(measured["volume_mm3"], mass)
        self.assertEqual(measured["volume_mm3"], body.volume())
        for i in range(3):
            self.close(measured["centroid_mm"][i], [center, center, 5][i])
            for j in range(3):
                self.close(measured["inertia_mm5"][i][j], expected[i][j])

    def test_curved_moments_fall_back_on_inaccurate_or_failed_quadrature(self):
        safe, body = self.curved_sweep()
        gauss, gk = BRepGProp.VolumeProperties_s, BRepGProp.VolumePropertiesGK_s
        volume = body.volume()
        def fallback(shape, props, accuracy, closed, spans, centroid, inertia=False):
            if centroid:
                self.assertTrue(inertia)
                return gauss(shape, props, 1e-10)
            return gk(shape, props, accuracy, closed, spans, centroid)
        for failure in (float("nan"), float("inf"), 1.0, 0.0, RuntimeError("injected quadrature failure")):
            with self.subTest(failure=failure), \
                    patch.object(BRepGProp, "VolumeProperties_s", side_effect=failure if isinstance(failure, Exception) else None,
                                 return_value=failure), \
                    patch.object(BRepGProp, "VolumePropertiesGK_s", side_effect=fallback) as integrate:
                props = safe._mass_properties(body.raw, centroid=True)
                self.close(props.Mass(), 5 * math.pi ** 2)
                self.assertEqual(props.Mass(), volume)
                self.assertTrue(integrate.call_args.args[5])

    def test_gauss_volume_pair_must_agree_even_when_each_matches_gk(self):
        safe, body = self.curved_sweep()
        volume = body.volume()
        gauss = BRepGProp.VolumeProperties_s
        compared = []
        def disagree(shape, props, accuracy):
            reference = GProp_GProps()
            gauss(shape, reference, accuracy)
            target = volume * (1 + (-.75e-6 if len(compared) % 2 == 0 else .75e-6))
            props.Add(reference, target / reference.Mass())
            compared.append(props.Mass())
            return 0.0
        def fallback(shape, props, accuracy, closed, spans, centroid, inertia):
            self.assertTrue(centroid and inertia)
            return gauss(shape, props, 1e-10)
        with patch.object(BRepGProp, "VolumeProperties_s", side_effect=disagree), \
                patch.object(safe, "_moments_agree", return_value=True), \
                patch.object(BRepGProp, "VolumePropertiesGK_s", side_effect=fallback) as integrate:
            props = safe._mass_properties(body.raw, centroid=True)
        self.assertEqual(len(compared), 4)
        self.assertTrue(all(math.isclose(candidate, volume, rel_tol=safe.VOLUME_ACCURACY) for candidate in compared))
        for pair in (compared[:2], compared[2:]):
            self.assertFalse(math.isclose(*pair, rel_tol=safe.VOLUME_ACCURACY))
        integrate.assert_called_once()
        self.assertEqual(props.Mass(), volume)

    def plane_extrude_fixture(self):
        session = Session()
        session.dag.load_definitions([])
        plane = session.apply("plane_points", {"a": [1, 2, 3], "b": [11, 2, 3], "c": [1, 12, 4]})
        session.apply("sketch", {"plane_ref": plane["plane"]["ref"]})
        sketch = session.sketch_action("spline", {"points": [[1, 2], [3, 1], [5, 2], [3, 3]], "closed": True})
        session.apply("sketch_extrude", {"distance": 4, "result_mode": "separate",
                                         "region_ids": [region["id"] for region in sketch["sketch"]["regions"]]})
        safe = session.dag.safe
        body = min(session.dag.bodies.values(), key=lambda candidate: candidate.volume())
        return safe, body, plane["plane"]

    def test_plane_extrude_retries_inconsistent_gauss_on_integration_copy(self):
        safe, body, frame = self.plane_extrude_fixture()
        before = io.BytesIO()
        BRepTools.Write_s(body.raw, before)
        def values(props):
            center, inertia = props.CentreOfMass(), props.MatrixOfInertia()
            return {"volume": props.Mass(), "centroid": [center.X(), center.Y(), center.Z()],
                    "inertia": [[inertia.Value(i, j) for j in range(1, 4)] for i in range(1, 4)]}
        evaluations, records = [], []
        for accuracy in (1e-10, 1e-12):
            props = GProp_GProps()
            error = BRepGProp.VolumeProperties_s(body.raw, props, accuracy)
            evaluations.append(props)
            records.append({"accuracy": accuracy, "reported_error": error, "properties": values(props),
                            "representation": "original"})
            self.assertGreaterEqual(error, 0)
            self.assertLess(error, safe.VOLUME_ACCURACY)
        gauss, retried = BRepGProp.VolumeProperties_s, []
        def integrate(shape, props, accuracy):
            error = gauss(shape, props, accuracy)
            retried.append({"representation": "original" if shape.IsSame(body.raw) else "integration-copy",
                            "accuracy": accuracy, "reported_error": error, "properties": values(props)})
            return error
        with self.capture_gk(safe) as trace, \
                patch.object(BRepGProp, "VolumeProperties_s", side_effect=integrate), \
                patch.object(BRepBuilderAPI, "BRepBuilderAPI_NurbsConvert", wraps=BRepBuilderAPI.BRepBuilderAPI_NurbsConvert) as convert:
            returned = safe._mass_properties(body.raw, centroid=True)
        convert.assert_called_once()
        self.assertTrue(convert.call_args.args[0].IsSame(body.raw))
        self.assertTrue(convert.call_args.args[1])
        after = io.BytesIO()
        BRepTools.Write_s(body.raw, after)
        self.assertEqual(before.getvalue(), after.getvalue())
        fallback = any(row["scope"] == "whole" and row["centroid"] for row in trace)
        actual = values(returned)
        with self.capture_gk(safe) as reference_trace:
            reference = safe._gk_mass_properties(body.raw, safe.VOLUME_ACCURACY, centroid=True)
        expected = values(reference)
        compared = records + [record for record in retried if record["representation"] == "integration-copy"]
        deltas = [{"representation": record["representation"], "accuracy": record["accuracy"],
                   "volume": abs(record["properties"]["volume"] - expected["volume"]),
                   "centroid": [abs(a-b) for a, b in zip(record["properties"]["centroid"], expected["centroid"])],
                   "inertia": [[abs(record["properties"]["inertia"][i][j] - expected["inertia"][i][j])
                                for j in range(3)] for i in range(3)]} for record in compared]
        self.precision_artifact("plane-three-points-gauss-inconsistency", {
            "gauss_evaluations": records, "gauss_retry_evaluations": retried, "gk_integrations": trace,
            "gk_error_estimates": self.scalar_error_estimates(trace),
            "scalar_refinement_taken": any(row["scope"] == "face" and row["accuracy"] < safe.VOLUME_ACCURACY for row in trace),
            "gauss_vs_full_gk_absolute_deltas": deltas, "full_gk_fallback_called": fallback,
            "returned": actual, "full_gk_reference": expected, "comparison_tolerance": safe.VOLUME_ACCURACY,
            "full_gk_reference_integrations": reference_trace, "canonical_scalar": returned.Mass(),
            "original_brep_unchanged": before.getvalue() == after.getvalue(),
        })
        self.assertFalse(fallback)
        self.assertEqual([row["accuracy"] for row in retried if row["representation"] == "integration-copy"], [1e-10, 1e-12])
        for i in range(3):
            self.close(actual["centroid"][i], expected["centroid"][i])
            for j in range(3):
                self.close(actual["inertia"][i][j], expected["inertia"][i][j])
        self.assertFalse(math.isclose(evaluations[0].Mass(), evaluations[1].Mass(), rel_tol=safe.VOLUME_ACCURACY))
        self.assertTrue(all(not math.isclose(candidate.Mass(), returned.Mass(), rel_tol=safe.VOLUME_ACCURACY)
                            for candidate in evaluations))
        self.assertEqual(returned.Mass(), body.volume())
        self.close(returned.Mass(), 4 * 82 / 15)
        for i, coordinate in enumerate(actual["centroid"]):
            self.close(coordinate, frame["origin"][i] + 3*frame["xdir"][i] + 2*frame["ydir"][i] + 2*frame["normal"][i])

    def test_plane_extrude_falls_back_to_original_gk_when_nurbs_copy_fails(self):
        safe, body, _ = self.plane_extrude_fixture()
        volume = body.volume()
        for failure in (RuntimeError("injected conversion failure"), None):
            with self.subTest(failure=failure), \
                    patch.object(BRepBuilderAPI, "BRepBuilderAPI_NurbsConvert", side_effect=failure,
                                 return_value=SimpleNamespace(Shape=lambda: TopoDS_Shape())), \
                    patch.object(safe, "_gk_mass_properties", wraps=safe._gk_mass_properties) as integrate:
                props = safe._mass_properties(body.raw, centroid=True)
            self.assertEqual(props.Mass(), volume)
            self.assertTrue(integrate.call_args.kwargs["centroid"])
            self.assertTrue(integrate.call_args.args[0].IsSame(body.raw))

    def test_moment_disagreement_uses_full_gk_and_preserves_scalar_volume(self):
        safe, body = self.curved_sweep()
        gauss, gk = BRepGProp.VolumeProperties_s, BRepGProp.VolumePropertiesGK_s
        volume = body.volume()
        center = 2 / math.pi * (10 + 1 / 40)
        c, s = math.cos(.1), math.sin(.1)
        rotated = safe.transform_native_solid(body, [
            [1, 0, 0, 0], [0, c, -s, center * (1 - c) + 5 * s],
            [0, s, c, 5 * (1 - c) - center * s], [0, 0, 0, 1],
        ])
        for mismatch, incorrect in (("centroid", safe.translate(body, (1, 0, 0))), ("inertia", rotated)):
            calls = 0
            compared = []
            def disagree(shape, props, accuracy):
                nonlocal calls
                calls += 1
                error = gauss(incorrect.raw if calls % 2 == 1 else shape, props, accuracy)
                center, inertia = props.CentreOfMass(), props.MatrixOfInertia()
                compared.append({"volume": props.Mass(), "centroid": [center.X(), center.Y(), center.Z()],
                                 "inertia": [[inertia.Value(i, j) for j in range(1, 4)] for i in range(1, 4)]})
                return error
            def fallback(shape, props, accuracy, closed, spans, centroid, inertia=False):
                if centroid:
                    self.assertTrue(inertia)
                    return gauss(shape, props, 1e-10)
                return gk(shape, props, accuracy, closed, spans, centroid)
            with self.subTest(mismatch=mismatch), \
                    patch.object(BRepGProp, "VolumeProperties_s", side_effect=disagree), \
                    patch.object(BRepGProp, "VolumePropertiesGK_s", side_effect=fallback) as integrate:
                props = safe._mass_properties(body.raw, centroid=True)
                self.assertEqual(props.Mass(), volume)
                self.assertEqual(calls, 4)
                self.assertTrue(integrate.call_args.args[5])
                self.close(props.CentreOfMass().X(), 2 / math.pi * (10 + 1 / 40))
                self.close(compared[0]["volume"], compared[1]["volume"])
                if mismatch == "centroid":
                    self.assertGreater(abs(compared[0]["centroid"][0] - compared[1]["centroid"][0]), .5)
                else:
                    for i in range(3):
                        self.close(compared[0]["centroid"][i], compared[1]["centroid"][i])
                    self.assertGreater(abs(compared[0]["inertia"][1][2] - compared[1]["inertia"][1][2]), 1)
                self.precision_artifact(f"fallback-{mismatch}", {
                    "compared": compared, "full_gk_fallback_called": True,
                    "canonical_scalar": volume, "returned_scalar": props.Mass(),
                })

    def test_curved_mass_moments_match_full_gk_for_threads_and_asymmetric_spline(self):
        fixtures = []
        for internal in (False, True):
            safe, blank, threaded = self.threaded_fixture(internal)
            fixtures.append(("internal-thread" if internal else "external-thread", safe, threaded))
            if not internal:
                removed = safe.boolean_difference(blank, threaded)
                window = safe.cylinder((0, 0, 1), 9, 6)
                fixtures.append(("bspline-removed-window", safe, safe.boolean_intersection(removed, window)))
        sweep_safe, sweep = self.curved_sweep()
        c, s = math.cos(.47), math.sin(.47)
        asymmetric = sweep_safe.transform_native_solid(sweep, [
            [1, 0, 0, 13], [0, c, -s, -7], [0, s, c, 4], [0, 0, 0, 1],
        ])
        fixtures.append(("asymmetric-spline-sweep", sweep_safe, asymmetric))
        def values(props):
            center, inertia = props.CentreOfMass(), props.MatrixOfInertia()
            return {"volume": props.Mass(), "centroid": [center.X(), center.Y(), center.Z()],
                    "inertia": [[inertia.Value(i, j) for j in range(1, 4)] for i in range(1, 4)]}
        for name, safe, body in fixtures:
            with self.subTest(fixture=name):
                edges = safe._brep_features().subshapes(body.raw, TopAbs_EDGE)
                bsplines = sum(BRepAdaptor_Curve(TopoDS.Edge_s(edge)).GetType() == GeomAbs_BSplineCurve for edge in edges)
                self.assertGreater(bsplines, 0)
                gauss, gauss_trace = BRepGProp.VolumeProperties_s, []
                def integrate_gauss(*args):
                    error = gauss(*args)
                    gauss_trace.append({"accuracy": args[2], "error": error, "properties": values(args[1]),
                                        "representation": "original" if args[0].IsSame(body.raw) else "integration-copy"})
                    return error
                with self.capture_gk(safe) as gk_trace, \
                        patch.object(BRepGProp, "VolumeProperties_s", side_effect=integrate_gauss):
                    fast = safe._mass_properties(body.raw, centroid=True)
                fallback_used = any(row["centroid"] for row in gk_trace)
                reference = GProp_GProps()
                error = BRepGProp.VolumePropertiesGK_s(body.raw, reference, 1e-10, False, True, True, True)
                actual, expected = values(fast), values(reference)
                candidate = gauss_trace[-1]["properties"]
                deltas = {"volume": abs(candidate["volume"] - expected["volume"]),
                          "centroid": [abs(a - b) for a, b in zip(candidate["centroid"], expected["centroid"])],
                          "inertia": [[abs(candidate["inertia"][i][j] - expected["inertia"][i][j])
                                       for j in range(3)] for i in range(3)]}
                record = {"fixture": name, "bspline_edges": bsplines, "full_gk_error": error,
                          "full_gk_accuracy": 1e-10, "comparison_tolerance": safe.VOLUME_ACCURACY,
                          "gk_integrations": gk_trace, "gauss_integrations": gauss_trace,
                          "gk_error_estimates": self.scalar_error_estimates(gk_trace),
                          "scalar_refinement_taken": any(row["accuracy"] < safe.VOLUME_ACCURACY
                                                         and not row["centroid"] for row in gk_trace),
                          "gauss_vs_full_gk_absolute_deltas": deltas,
                          "fallback_used": fallback_used, "fast": actual, "full_gk": expected}
                self.precision_artifact(name, record)
                print("FULL_GK_MASS " + json.dumps(record), flush=True)
                self.assertGreaterEqual(error, 0)
                self.assertLessEqual(error, safe.VOLUME_ACCURACY)
                self.assertEqual(fast.Mass(), body.volume())
                self.close(actual["volume"], expected["volume"])
                for i in range(3):
                    self.close(actual["centroid"][i], expected["centroid"][i])
                    for j in range(3):
                        self.close(actual["inertia"][i][j], expected["inertia"][i][j])
                if name == "asymmetric-spline-sweep":
                    self.assertFalse(fallback_used)
                    self.assertTrue(all(abs(actual["inertia"][i][j]) > 1e-4 for i in range(3) for j in range(i)))

    def test_curved_moments_reject_failed_reference_volume(self):
        safe, body = self.curved_sweep()
        for failure in (-1.0, float("nan"), float("inf")):
            with self.subTest(failure=failure), patch.object(safe, "_gk_face_properties", return_value=(GProp_GProps(), failure)):
                with self.assertRaises(safe.MeasurementUnavailable):
                    safe._mass_properties(body.raw, centroid=True)

    def test_gk_refines_only_faces_exceeding_the_error_budget(self):
        safe, body = self.curved_sweep()
        integrate_face = safe._gk_face_properties
        volume = body.volume()
        for mode in ("accurate", "refine", "unresolved"):
            first, calls = [], []
            def integrate(*args):
                props, _ = integrate_face(*args)
                if not first:
                    first.append(args[0])
                calls.append((args[0], args[2]))
                inaccurate = args[0].IsEqual(first[0]) and mode != "accurate"
                error = 2 * volume * safe.VOLUME_ACCURACY if inaccurate and (mode == "unresolved" or args[2] == safe.VOLUME_ACCURACY) else 0.
                return props, error
            with self.subTest(mode=mode), patch.object(safe, "_gk_face_properties", side_effect=integrate):
                if mode == "unresolved":
                    with self.assertRaises(safe.MeasurementUnavailable):
                        safe._mass_properties(body.raw)
                else:
                    self.close(safe._mass_properties(body.raw).Mass(), 5 * math.pi ** 2)
                self.assertEqual(calls[0][1], safe.VOLUME_ACCURACY)
                refined = [(face, accuracy) for face, accuracy in calls if accuracy < safe.VOLUME_ACCURACY]
                self.assertTrue(all(face.IsEqual(first[0]) for face, _ in refined))
                if mode == "accurate":
                    self.assertEqual(refined, [])
                else:
                    self.assertEqual(refined[0][1], safe.VOLUME_ACCURACY / 10)
                if mode == "unresolved":
                    self.assertEqual(refined[-1][1], 1e-12)
        self.assertEqual(safe._gk_mass_properties(safe._brep_features().compound([]), safe.VOLUME_ACCURACY).Mass(), 0.)

    def test_native_mass_and_interference_analysis_share_the_integrator(self):
        safe, body = self.curved_sweep()
        volume = body.volume()
        with patch.object(safe, "_mass_properties", wraps=safe._mass_properties) as integrate:
            result = safe.native_analyze("center_of_mass", {"body_ids": ["curve"], "densities": [1.]},
                                         {"curve": body}, {}, "curve")
            self.assertEqual(result["mass_kg"], volume)
            self.assertTrue(integrate.call_args.kwargs["centroid"])
            self.close(result["center_mm"][0], 2 / math.pi * (10 + 1 / 40))
        distant = safe.translate(body, (100, 0, 0))
        with patch.object(safe, "_mass_properties", wraps=safe._mass_properties) as integrate:
            result = safe.native_analyze("interference", {"body_ids": ["curve", "distant"]},
                                         {"curve": body, "distant": distant}, {}, "curve")
            self.assertEqual(result["pairwise_volume_mm3"], 0.)
            self.assertFalse(integrate.call_args.kwargs["centroid"])
        with patch.object(safe, "_mass_properties", side_effect=safe.MeasurementUnavailable("injected integration failure")):
            with self.assertRaises(safe.MeasurementUnavailable):
                safe.native_analyze("center_of_mass", {"body_ids": ["curve"], "densities": [1.]},
                                    {"curve": body}, {}, "curve")

    @unittest.skipUnless(viewer._hist._load_safe().usd_brep_available(), "optional usd-brep foreign topology probe")
    def test_foreign_topology_rejected_without_warning(self):
        code = """
import sys
sys.path.insert(0, 'scripts/phase0')
import safe
import usd_brep as sm
body = safe.Solid('usd-brep', sm.create_box((0,0,0),1,1,1))
try:
    safe._as_occt(body)
except safe.MeasurementUnavailable:
    print('foreign SMLib topology rejected without reconstruction')
else:
    raise AssertionError('foreign topology was accepted as native')
"""
        result = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("foreign SMLib topology rejected", result.stdout)
        self.assertNotIn("File was not written", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
