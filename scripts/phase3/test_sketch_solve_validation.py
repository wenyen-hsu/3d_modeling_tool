import copy
import unittest

import sketch


class SketchSolveValidationTests(unittest.TestCase):
    def test_empty_and_valid_sketches_still_solve(self):
        empty = sketch.empty_sketch()
        self.assertTrue(sketch.solve(empty)["ok"])
        valid = sketch.empty_sketch()
        sketch.add_line(valid, (0, 0), (10, 0), "line")
        self.assertTrue(sketch.solve(valid)["ok"])

    def test_degenerate_solve_reports_failure_without_relaxing_strict_validation(self):
        profile = sketch.empty_sketch()
        sketch.add_line(profile, (0, 0), (0, 0), "zero")
        before = copy.deepcopy(profile)
        with self.assertRaisesRegex(sketch.SolverError, "line 'zero' is degenerate"):
            sketch.to_system(profile)
        result = sketch.solve(profile)
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "degenerate")
        self.assertIsNone(result["residual"])
        self.assertEqual(result["diagnosis"], "line 'zero' is degenerate")
        self.assertEqual(profile, before)

    def test_missing_line_reference_is_still_rejected(self):
        profile = sketch.empty_sketch()
        sketch.add_point(profile, 0, 0, "point")
        profile["lines"]["invalid"] = ["point", "missing"]
        with self.assertRaises(sketch.SolverError):
            sketch.solve(profile)

    def test_owner_sketch_schema_codec_preserves_arcs_construction_and_variables(self):
        owner = sketch.empty_sketch()
        sketch.add_point(owner, 0, 0, "center")
        sketch.add_point(owner, 2, 0, "start")
        sketch.add_point(owner, 0, 2, "end")
        arc_id = sketch.add_arc(
            owner, "center", "start", "end", radius=2, ccw=True, aid="owner_arc", construction=True
        )
        owner["variables"] = {"width": {"value": 8.0}, "half": {"expr": "width / 2"}}
        owner["constraints"] = [{"id": "radius_dim", "kind": "radius", "a": arc_id, "var": "half"}]
        source = copy.deepcopy(owner)

        canonical = sketch.decode_legacy_sketch(owner)
        self.assertEqual(canonical["parameters"], {"width": 8.0, "half": "width / 2"})
        self.assertEqual(canonical["constraints"][0]["expression"], "half")
        self.assertNotIn("variables", canonical)
        self.assertEqual(canonical["arcs"][arc_id]["r"], 2.0)
        self.assertEqual(canonical["construction"], [arc_id])
        sketch.to_system(owner)

        restored = sketch.encode_legacy_sketch(canonical, source)
        self.assertEqual(restored["variables"], source["variables"])
        self.assertEqual(restored["constraints"], source["constraints"])
        self.assertEqual(restored["arcs"], source["arcs"])
        self.assertEqual(restored["construction"], source["construction"])
        result = sketch.solve(owner)
        self.assertTrue(result["ok"], result)
        self.assertAlmostEqual(owner["arcs"][arc_id]["r"], 4.0, places=5)


if __name__ == "__main__":
    unittest.main()
