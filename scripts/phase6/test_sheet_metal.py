from __future__ import annotations

import copy
import io
import math
import sys
import unittest
from pathlib import Path

import numpy as np
from OCP.BRepTools import BRepTools
from OCP.TopAbs import TopAbs_SOLID

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sheet_metal as sm
from sheet_metal import kernel
from safe import Solid, boolean_union, box, native_intersection_volume


BA = 1.315 * math.pi


class SheetMetalTests(unittest.TestCase):
    def base(self, length=100, width=50):
        return sm.sm_base_flange(sm.default_rule(), [[0, 0], [length, 0], [length, width], [0, width]])

    def contour(self, width=100, last=30):
        return sm.sm_contour_flange(sm.default_rule(), [[0, 0], [20, 0], [20, last]], width)

    def unchanged(self, model, command, reason=None):
        original = copy.deepcopy(model)
        digest = sm.canonical_hash(model)
        if reason:
            with self.assertRaisesRegex(ValueError, reason):
                command()
        else:
            with self.assertRaises(ValueError):
                command()
        self.assertEqual(model, original)
        self.assertEqual(sm.canonical_hash(model), digest)

    def near(self, actual, expected, tolerance=1e-6):
        self.assertAlmostEqual(actual, expected, delta=tolerance)

    def has_length(self, solid, length):
        self.assertTrue(any(abs(value - length) < 1e-6 for value in kernel.measurements(solid)["edge_lengths"]), length)

    def no_overlap(self, model):
        result = kernel.build(model)
        pieces = list(result["pieces"].values())
        for i, piece in enumerate(pieces):
            for other in pieces[i + 1:]:
                self.assertLessEqual(native_intersection_volume(piece, other), 1e-6)
        self.near(sum(piece.volume() for piece in pieces), result["solid"].volume())
        self.assertTrue(result["solid"].is_manifold_solid())
        self.assertEqual(result["solid"].backend, "occt")
        return result

    def measured_bend(self, model, bend_id="b0", expected_radius=2, expected_angle=90):
        built = self.no_overlap(model)
        bend = next(b for b in model.bends if b["id"] == bend_id)
        a = kernel.measurements(built["pieces"][bend["parent"]])["planar_faces"]
        b = kernel.measurements(built["pieces"][bend["child"]])["planar_faces"]
        normal_a = max(a, key=lambda face: face["area"])["normal"]
        normal_b = max(b, key=lambda face: face["area"])["normal"]
        angle = math.degrees(math.acos(min(1, max(-1, abs(np.dot(normal_a, normal_b))))))
        self.near(angle, expected_angle, 0.01)
        measure = kernel.measurements(built["pieces"][f"{bend_id}:0"])
        self.near(min(measure["radii"]), expected_radius)
        self.near(max(measure["radii"]) - min(measure["radii"]), 1.5)
        arcs = measure["circular_edges"]
        inner = next(e for e in arcs if abs(e["radius"] - expected_radius) < 1e-7)
        outer = next(e for e in arcs if abs(e["radius"] - expected_radius - 1.5) < 1e-7)
        self.near(math.degrees(inner["angle"]), expected_angle, 0.01)
        neutral_arc = inner["length"] + bend["k_factor"] * (outer["length"] - inner["length"])
        self.near(neutral_arc, bend["allowance"])
        return built

    def test_rule_parameters_valid(self):
        rule = sm.default_rule()
        rules = sm.sm_rule(sm.RuleSet(), rule)
        self.assertEqual(rules.rules["Default"], rule)
        self.assertEqual(rules.rules["Default"]["units"], "mm")
        r, k, allowance = sm.bend_values(rule, 90)
        self.near(r + k * rule["thickness"], 2.63)
        self.near(allowance, BA)
        self.near(allowance, 4.131194)
        changed = copy.deepcopy(rule)
        changed["description"] = "edited"
        self.assertEqual(len(sm.sm_rule(rules, changed).rules), 1)
        self.assertEqual(rules.rules["Default"]["description"], "")

    def test_rule_parameters_invalid(self):
        rules = sm.sm_rule(sm.RuleSet(), sm.default_rule())
        for key, value in (("thickness", 0), ("k_factor", 1.2)):
            bad = sm.default_rule()
            bad[key] = value
            self.unchanged(rules, lambda: sm.sm_rule(rules, bad))

    def test_unfold_method_valid(self):
        model = self.contour()
        self.near(sm.flat_snapshot(model)["length"], 54.131194)
        self.near(model.bends[0]["allowance"], BA)
        self.assertEqual(model.rule["unfold"], {"method": "k_factor"})
        rule = sm.default_rule()
        rule["unfold"] = {"method": "bend_table", "table": "measured"}
        tables = {"measured": [{"thickness": 1.5, "bend_radius": 2, "angle": 90, "allowance": BA}]}
        table_model = sm.sm_contour_flange(rule, [[0, 0], [20, 0], [20, 30]], 100, tables=tables)
        self.near(sm.flat_snapshot(table_model)["length"], 54.131194)
        self.assertNotIn("k_factor", rule["unfold"])

    def test_unfold_method_invalid(self):
        model = self.contour()
        rule = sm.default_rule()
        rule["unfold"] = {"method": "bend_table", "table": "missing"}
        self.unchanged(model, lambda: sm.sm_contour_flange(rule, [[0, 0], [20, 0], [20, 30]], 100), "missing bend table")
        tables = {"missing": [{"thickness": 1.5, "bend_radius": 3, "angle": 90, "allowance": BA}]}
        self.unchanged(model, lambda: sm.sm_contour_flange(rule, [[0, 0], [20, 0], [20, 30]], 100, tables=tables), "missing bend table row")

    def test_bend_relief_valid(self):
        model = sm.sm_edge_flange(self.base(110), 0, 90, 20, offsets={"start": 5, "end": 5})
        self.near(math.dist(*model.bends[0]["line"]), 100)
        self.assertEqual(len(model.cuts), 2)
        built = self.measured_bend(model)
        base = built["pieces"]["f0"]
        self.has_length(base, 2)
        self.has_length(base, 3)
        self.near(base.volume(), (110 * 50 - 2 * 2 * 3) * 1.5)
        gap = kernel.distance(built["pieces"]["f0"], built["pieces"]["f1"])
        self.assertGreaterEqual(gap, 0)
        self.assertTrue(math.isfinite(gap))
        print(f"MEASURED bend relief finished-face gap={gap:.9f} mm", flush=True)

    def test_bend_relief_invalid(self):
        model = self.base()
        bad = copy.deepcopy(model)
        bad.rule["bend_relief"].update(width=0, depth=100)
        self.unchanged(bad, lambda: sm.sm_edge_flange(bad, 0, 90, 20, offsets={"start": 5, "end": 5}))
        bad.rule["bend_relief"].update(width=2, depth=50)
        self.unchanged(bad, lambda: sm.sm_edge_flange(bad, 0, 90, 20, offsets={"start": 5, "end": 5}))

    def corner(self):
        model = sm.sm_edge_flange(self.base(), 0, 90, 20)
        return sm.sm_edge_flange(model, 3, 90, 20)

    def test_two_bend_corner_relief_valid(self):
        model = sm.sm_corner_relief(self.corner(), ["b0", "b1"], shape="round", size=2)
        self.assertEqual(model.cuts[-1]["shape"], "round")
        built = self.no_overlap(model)
        flat = kernel.build(model, flat=True)
        base_radii = kernel.measurements(flat["pieces"]["f0"])["radii"]
        self.assertTrue(any(abs(r - 2) < 1e-7 for r in base_radii))
        gap = kernel.distance(built["pieces"]["f1"], built["pieces"]["f2"])
        self.assertTrue(math.isfinite(gap))
        self.assertGreaterEqual(gap, 0)
        print(f"MEASURED two-bend relief flange-pair gap={gap:.9f} mm", flush=True)

    def test_two_bend_corner_relief_invalid(self):
        model = self.corner()
        model.bends[1]["line"] = [[x, y + 5] for x, y in model.bends[1]["line"]]
        self.unchanged(model, lambda: sm.sm_corner_relief(model, ["b0", "b1"], size=2), "common corner")

    def three_corner(self, parallel=False):
        model = self.corner()
        return (sm.sm_edge_flange(model, 2, 90, 20) if parallel
                else sm.sm_edge_flange(model, 3, -90, 20, face="f1"))

    def test_flange_on_flange_outward_and_offsets(self):
        model = self.three_corner()
        self.assertEqual(model.bends[-1]["parent"], "f1")
        self.assertEqual(model.bends[-1]["angle"], -90)
        built = self.no_overlap(model)
        self.assertGreater(built["gaps"]["f2/f3"], 0)
        parent = sm.sm_edge_flange(self.base(), 0, 90, 20)
        child = sm.sm_edge_flange(parent, 3, -90, 20, face="f1", offsets={"start": 5, "end": 5})
        self.assertEqual(len(child.cuts), 2)
        self.no_overlap(child)
        for points in ([[0, 0], [100, 0], [100, 50], [0, 50]],
                       [[0, 50], [100, 50], [100, 0], [0, 0]]):
            base = sm.sm_base_flange(sm.default_rule(), points)
            edge = sm.sm_edge_flange(base, 0, 90, 20)
            b = edge.bends[0]
            p, u, v, _ = kernel.bend_basis(b)
            center = np.mean(edge.faces[1]["polygon"], axis=0)
            self.assertGreater((center - p[:2]) @ v[:2], 0)

    def test_flange_on_flange_rejections_are_pure(self):
        parent = self.corner()
        for face, edge, angle, message in (
                ("missing", 0, 90, "unknown flange face"),
                ("f1", 2, 90, "attached parent-bend edge"),
                ("f1", 3, 90, "self-intersecting")):
            self.unchanged(parent, lambda: sm.sm_edge_flange(parent, edge, angle, 20, face=face), message)
        model = self.three_corner()
        self.unchanged(model, lambda: sm.sm_edge_flange(model, 3, -90, 20, face="f1"), "already has a bend")
        short = sm.sm_edge_flange(self.base(), 0, 90, 1.5)
        self.unchanged(short, lambda: sm.sm_edge_flange(short, 1, 90, 20, face="f1"), "too short")
        wall = sm.sm_edge_flange(self.base(), 0, 90, 20)
        inset = sm.sm_edge_flange(wall, 3, -90, 20, face="f1", offsets={"start": 0, "end": 12})
        self.unchanged(inset, lambda: sm.sm_edge_flange(
            inset, 3, -90, 20, face="f1", offsets={"start": 12, "end": 0}), "already has a bend")

    def test_legacy_edge_flange_revision_unchanged(self):
        rule = sm.default_rule()
        rule.pop("corner_relief_3")
        base = sm.sm_base_flange(rule, [[0, 0], [100, 0], [100, 50], [0, 50]])
        model = sm.sm_edge_flange(base, 0, 90, 20)
        self.assertEqual(model.revision, "729574ca0cd1adce31cc2d4a4d08979a4d293f978bfafd7b4e7e9ae1e49d2f35")
        self.assertEqual(sm.sm_edge_flange(base, 0, 90, 20, face="f0").revision, model.revision)

    def test_three_bend_corner_modes_measured(self):
        model = self.three_corner()
        before = kernel.build(model, flat=True)["solid"].volume()
        self.assertEqual(sm.cross(np.subtract(*model.bends[1]["line"]), np.subtract(*model.bends[2]["line"])), 0)
        for mode in sm.CORNER_MODES:
            with self.subTest(mode=mode):
                result = sm.sm_corner_relief(model, ["b0", "b1", "b2"], shape=mode, size=2)
                built = self.no_overlap(result)
                flat = kernel.build(result, flat=True)
                area = (before - flat["solid"].volume()) / result.thickness
                self.near(result.corner_reliefs[-1]["cut_area"], area)
                self.assertEqual(area == 0, mode == "no_replacement")
                for pair in ("f1/f2", "f1/f3", "f2/f3"):
                    self.assertGreater(built["gaps"][pair], 0)
                print(f"MEASURED 3-bend {mode} cut area={area:.9f} mm2; clearances=" +
                      str({pair: built["gaps"][pair] for pair in ("f1/f2", "f1/f3", "f2/f3")}), flush=True)
                pattern = sm.sm_flat_pattern(result)
                self.assertGreater(next(iter(pattern.flat_patterns.values()))["snapshot"]["area"], 0)
        default = sm.sm_corner_relief(model, ["b0", "b1", "b2"])
        self.assertEqual(default.corner_reliefs[-1]["shape"], "intersection")

    def test_three_bend_validation_order_and_atomicity(self):
        model = self.three_corner(parallel=True)
        for mode in sm.CORNER_MODES:
            self.unchanged(model, lambda: sm.sm_corner_relief(model, ["b0", "b1", "b2"], shape=mode),
                           "degenerate 3-bend corner: bend b0 direction is collinear/parallel with bend b2")
        for bends in (["b0", "b0", "b2"], ["b0", "b1", "missing"]):
            self.unchanged(model, lambda: sm.sm_corner_relief(model, bends), "three distinct known bends")
        corner = self.corner()
        remote = sm.sm_edge_flange(corner, 1, -90, 20, face="f1")
        self.unchanged(remote, lambda: sm.sm_corner_relief(remote, ["b0", "b1", "b2"]), "bend lines do not meet at one corner")
        valid = self.three_corner()
        for mode in sm.CORNER_MODES:
            self.unchanged(valid, lambda: sm.sm_corner_relief(valid, ["b0", "b1", "b2"], shape=mode, size=0), "size")
        self.unchanged(valid, lambda: sm.sm_corner_relief(valid, ["b0", "b1", "b2"], shape="unknown"), "invalid 3-bend")

    def test_three_bend_rule_strict_defaults(self):
        for mode in sm.CORNER_MODES:
            rule = sm.default_rule()
            rule["corner_relief_3"] = {"shape": mode, "size": 3}
            self.assertEqual(sm.validate_rule(rule)["corner_relief_3"]["shape"], mode)
            for invalid in ({"shape": mode, "size": 0}, {"shape": mode, "size": 2, "extra": 1}):
                rule["corner_relief_3"] = invalid
                with self.assertRaises(ValueError):
                    sm.validate_rule(rule)
        rule["corner_relief_3"] = {"shape": "unknown", "size": 2}
        with self.assertRaisesRegex(ValueError, "3-bend"):
            sm.validate_rule(rule)

    def test_base_flange_valid(self):
        model = self.base()
        self.assertEqual(len(model.faces), 1)
        self.assertEqual(model.thickness, 1.5)
        measured = kernel.measurements(model.solid)
        self.near(measured["volume"], 7500)
        self.near(max(measured["face_areas"]), 5000)
        self.near(sm.flat_snapshot(model)["area"], 5000)
        self.has_length(model.solid, 1.5)
        self.assertEqual(measured["solid_count"], 1)

    def test_base_flange_invalid(self):
        model = self.base()
        self.unchanged(model, lambda: sm.sm_base_flange(model.rule, [[0, 0], [10, 10], [0, 10], [10, 0]]))
        bad = copy.deepcopy(model.rule)
        bad["thickness"] = 0
        self.unchanged(model, lambda: sm.sm_base_flange(bad, [[0, 0], [100, 0], [100, 50], [0, 50]]))

    def test_edge_flange_valid(self):
        base = self.base()
        model = sm.sm_edge_flange(base, 0, 90, 20)
        built = self.measured_bend(model)
        self.has_length(built["pieces"]["f1"], 20)
        self.has_length(built["pieces"]["f1"], 100)
        self.has_length(built["pieces"]["f1"], 1.5)
        self.near(sm.flat_snapshot(model)["length"] - 50, 20 + BA)
        self.near(sm.flat_snapshot(model)["width"], 100)
        self.assertEqual(len(base.bends), 0)

    def test_flat_dimensions_follow_first_bend_not_world_axes(self):
        for angle in (0, 30, 90, 180):
            radians = math.radians(angle)
            rotation = np.array([[math.cos(radians), -math.sin(radians)],
                                 [math.sin(radians), math.cos(radians)]])
            points = (np.array([[0, 0], [100, 0], [100, 50], [0, 50]]) @ rotation.T).tolist()
            base = sm.sm_base_flange(sm.default_rule(), points)
            for edge, length, width in ((0, 50 + 20 + BA, 100), (1, 100 + 20 + BA, 50)):
                with self.subTest(angle=angle, edge=edge):
                    model = sm.sm_edge_flange(base, edge, 90, 20)
                    snapshot = sm.flat_snapshot(model)
                    self.near(snapshot["length"], length)
                    self.near(snapshot["width"], width)
        snapshot = sm.flat_snapshot(self.base())
        self.near(snapshot["length"], 100)
        self.near(snapshot["width"], 50)

    def test_flat_dimensions_have_no_tolerance_gap(self):
        for leg, display in ((30, "54.131194"), (35, "59.131194")):
            model = sm.sm_contour_flange(sm.default_rule(), [[0, 0], [20, 0], [20, leg]], 100)
            snapshot = sm.flat_snapshot(model)
            self.assertLess(abs(snapshot["length"] - (20 + leg + BA)), 1e-6)
            self.assertLess(abs(snapshot["width"] - 100), 1e-6)
            self.assertEqual(f'{snapshot["length"]:.6f}', display)

    def test_edge_flange_invalid(self):
        for length in (1.4, 1.5):
            model = self.base(length)
            self.unchanged(model, lambda: sm.sm_edge_flange(model, 0, 90, 20), "too short")

    def test_contour_flange_valid(self):
        for width in (50, 100):
            model = self.contour(width)
            built = self.measured_bend(model)
            self.has_length(built["pieces"]["f0"], 20)
            self.has_length(built["pieces"]["f1"], 30)
            for name in ("f0", "f1"):
                self.has_length(built["pieces"][name], width)
                self.has_length(built["pieces"][name], 1.5)
            self.assertEqual(kernel.measurements(built["solid"])["solid_count"], 1)
            self.near(sm.flat_snapshot(model)["length"], 54.131194)
            self.near(sm.flat_snapshot(model)["width"], width)

    def test_contour_flange_invalid(self):
        model = self.contour()
        for path in ([[0, 0], [0, 0], [20, 30]], [[0, 0], [20, 20], [0, 20], [20, 0]]):
            self.unchanged(model, lambda: sm.sm_contour_flange(model.rule, path, 50))

    def test_override_rules_valid(self):
        base = sm.sm_edge_flange(self.base(), 0, 90, 20)
        model = sm.sm_edge_flange(base, 2, 90, 20, override={"bend_radius": 3})
        self.measured_bend(model, "b0", 2)
        self.measured_bend(model, "b1", 3)
        self.near(model.bends[1]["inner_radius"] + model.bends[1]["k_factor"] * model.thickness, 3.63)
        self.near(model.bends[1]["allowance"], 1.815 * math.pi)
        self.assertEqual(model.rule, base.rule)
        self.assertEqual(model.bends[0], base.bends[0])
        self.assertEqual(model.thickness, 1.5)

    def test_override_rules_invalid(self):
        model = sm.sm_edge_flange(self.base(), 0, 90, 20)
        for override in ({"bend_radius": -1}, {"k_factor": float("inf")}, {"thickness": 2}):
            self.unchanged(model, lambda: sm.sm_edge_flange(model, 2, 90, 20, override=override))

    def test_rip_valid(self):
        model = sm.sm_rip(self.base(), [0, 25], [100, 25])
        built = self.no_overlap(model)
        self.assertEqual(model.cuts[-1]["kind"], "rip")
        solids = [Solid("occt", shape) for shape in kernel.items(built["solid"].raw, TopAbs_SOLID)]
        self.assertEqual(len(solids), 2)
        self.near(kernel.distance(*solids), 0.5)
        for solid in solids:
            self.has_length(solid, 100)
            self.has_length(solid, 1.5)
        for y in (24.75, 25.25):
            slot_edges = [edge for solid in solids for edge in kernel.measurements(solid)["linear_edges"]
                          if all(abs(p[1] - y) < 1e-7 and abs(p[2]) < 1e-7 for p in edge["ends"])]
            self.assertTrue(slot_edges)
            self.near(slot_edges[0]["length"], 100)
        self.near(built["solid"].volume(), (5000 - 100 * 0.5) * 1.5)

    def test_rip_invalid(self):
        model = self.base()
        self.unchanged(model, lambda: sm.sm_rip(model, [200, 200], [300, 200]), "does not intersect")

    def test_unfold_valid(self):
        model = self.contour()
        flat = sm.sm_unfold(model, "b0")
        self.assertEqual(flat.bends[0]["state"], "unfolded")
        built = self.no_overlap(flat)
        lo, hi = built["solid"].bounding_box()
        self.near(hi[0] - lo[0], 54.131194)
        self.near(hi[2] - lo[2], 1.5)
        self.near(flat.bends[0]["allowance"], BA)
        self.has_length(built["pieces"]["f0"], 20)
        self.has_length(built["pieces"]["f1"], 30)
        multiple = sm.sm_contour_flange(model.rule, [[0, 0], [20, 0], [20, 30], [40, 30]], 50)
        one = sm.sm_unfold(multiple, "b0")
        self.assertEqual(one.bends[1], multiple.bends[1])
        self.assertEqual([b["state"] for b in one.bends], ["unfolded", "folded"])

    def test_unfold_invalid(self):
        model = self.contour()
        self.unchanged(model, lambda: sm.sm_unfold(model, "f0"), "not a bend")

    def test_refold_valid(self):
        model = sm.sm_unfold(self.contour(), "b0")
        refolded = sm.sm_refold(model, "b0")
        self.measured_bend(refolded)
        self.near(sm.flat_snapshot(refolded)["length"], 54.131194)
        self.assertEqual(refolded.bends[0]["state"], "folded")
        multiple = sm.sm_contour_flange(model.rule, [[0, 0], [20, 0], [20, 30], [40, 30]], 50)
        multiple = sm.sm_unfold(sm.sm_unfold(multiple, "b0"), "b1")
        one = sm.sm_refold(multiple, "b0")
        self.assertEqual(one.bends[1], multiple.bends[1])

    def test_refold_invalid(self):
        model = self.contour()
        self.unchanged(model, lambda: sm.sm_refold(model, "b0"), "already folded")

    def test_flat_pattern_create_valid(self):
        model = self.contour()
        created = sm.sm_flat_pattern(model)
        self.assertEqual(len(created.flat_patterns), 1)
        snapshot = created.flat_patterns["flat_sheet1"]["snapshot"]
        self.near(snapshot["length"], 54.131194)
        self.near(snapshot["width"], 100)
        self.assertEqual(snapshot["thickness"], 1.5)
        self.assertEqual(snapshot["bend_lines"][0]["direction"], "up")
        self.assertEqual(snapshot["bend_lines"][0]["line"], model.bends[0]["line"])
        self.assertEqual(snapshot["source_revision"], model.revision)
        self.assertEqual(len(snapshot["outline"]), 1)
        self.assertFalse(sm.flat_pattern_stale(created, "flat_sheet1"))
        self.assertEqual(created.faces, model.faces)

    def test_flat_pattern_create_invalid(self):
        self.unchanged(None, lambda: sm.sm_flat_pattern(None), "requires a sheet")
        model = sm.sm_flat_pattern(self.contour())
        self.unchanged(model, lambda: sm.sm_flat_pattern(model), "only one")

    def test_flat_pattern_update_valid(self):
        model = sm.sm_flat_pattern(self.contour())
        edited = self.contour(last=35)
        edited.flat_patterns = copy.deepcopy(model.flat_patterns)
        self.assertTrue(sm.flat_pattern_stale(edited, "flat_sheet1"))
        self.near(edited.flat_patterns["flat_sheet1"]["snapshot"]["length"], 54.131194)
        updated = sm.sm_update_flat_pattern(edited, "flat_sheet1")
        snapshot = updated.flat_patterns["flat_sheet1"]["snapshot"]
        self.near(snapshot["length"], 59.131194)
        self.near(updated.bends[0]["allowance"], BA)
        self.near(updated.bends[0]["k_factor"], 0.42)
        self.assertFalse(sm.flat_pattern_stale(updated, "flat_sheet1"))
        self.assertEqual(edited.flat_patterns, model.flat_patterns)

    def test_flat_pattern_update_invalid(self):
        model = sm.sm_flat_pattern(self.contour())
        model.flat_patterns["flat_sheet1"]["source_body_id"] = "deleted_sheet"
        self.unchanged(model, lambda: sm.sm_update_flat_pattern(model, "flat_sheet1"), "source sheet no longer exists")

    def test_flat_pattern_delete_valid(self):
        model = sm.sm_flat_pattern(self.contour())
        before = kernel.measurements(model.solid)
        source = model.revision
        deleted = sm.sm_delete_flat_pattern(model, "flat_sheet1")
        self.assertEqual(len(deleted.flat_patterns), len(model.flat_patterns) - 1)
        self.assertEqual(deleted.revision, source)
        self.assertEqual(kernel.measurements(deleted.solid), before)
        self.assertEqual(deleted.thickness, 1.5)
        self.measured_bend(deleted)

    def test_flat_pattern_delete_invalid(self):
        model = sm.sm_flat_pattern(self.contour())
        self.unchanged(model, lambda: sm.sm_delete_flat_pattern(model, model.id), "not a flat pattern")

    def solid_bytes(self, solid):
        buffer = io.BytesIO()
        BRepTools.Write_s(solid.raw, buffer)
        return buffer.getvalue()

    def test_convert_valid(self):
        solid = box((7, 11, 13), 100, 50, 1.5)
        original = self.solid_bytes(solid)
        model = sm.sm_convert(solid, sm.default_rule())
        self.near(model.thickness, 1.5)
        measured = kernel.measurements(model.solid)
        self.near(max(measured["face_areas"]), 5000)
        self.near(measured["volume"], 7500)
        self.assertTrue(np.allclose(model.solid.bounding_box(), solid.bounding_box(), atol=1e-6))
        self.near(native_intersection_volume(model.solid, solid), 7500)
        self.assertEqual(self.solid_bytes(solid), original)

    def test_convert_invalid(self):
        solid = boolean_union(box((0, 0, 0), 100, 50, 1.5), box((50, 0, 1.5), 50, 50, 1.5))
        before = self.solid_bytes(solid)
        with self.assertRaisesRegex(ValueError, "uniform thickness"):
            sm.sm_convert(solid, sm.default_rule())
        self.assertEqual(before, self.solid_bytes(solid))
        with self.assertRaisesRegex(ValueError, "differs from rule"):
            sm.sm_convert(box((0, 0, 0), 100, 50, 3), sm.default_rule())

    def test_fold_valid(self):
        model = self.base(50 + BA, 100)
        folded = sm.sm_fold(model, "f0", [[20 + BA / 2, 0], [20 + BA / 2, 100]], 90)
        self.measured_bend(folded)
        self.near(folded.bends[0]["allowance"], BA)
        self.near(sm.flat_snapshot(folded)["length"], sm.flat_snapshot(model)["length"])
        self.assertEqual(model.bends, [])

    def test_fold_invalid(self):
        model = self.base()
        for angle, radius in ((90, -1), (180, 2)):
            self.unchanged(model, lambda: sm.sm_fold(model, "f0", [[50, 0], [50, 50]], angle, bend_radius=radius))

    def test_strict_nested_fields_and_empty_inputs(self):
        model = self.base()
        rule = sm.default_rule()
        for target in (rule, rule["unfold"], rule["bend_relief"], rule["corner_relief_2"]):
            target["unknown"] = 1
            self.unchanged(model, lambda: sm.validate_rule(rule))
            del target["unknown"]
        rule["unfold"]["k_factor"] = 0.42
        self.unchanged(model, lambda: sm.validate_rule(rule))
        for profile in ([], [[0, 0]], [[0, 0], [1, 0]], [[0, 0], [1, 0], [1, 0], [0, 1]]):
            self.unchanged(model, lambda: sm.sm_base_flange(model.rule, profile))
        self.unchanged(model, lambda: sm.sm_edge_flange(model, 0, 90, 20, offsets={"start": 1, "end": 1, "extra": 0}))
        bad = copy.deepcopy(model)
        bad.faces[0]["unknown"] = True
        self.unchanged(bad, lambda: sm.validate_model(bad))

    def test_bend_crossing_cut_must_span_strip(self):
        model = self.contour()
        self.unchanged(model, lambda: sm.sm_rip(model, [21, 0], [21, 100], gap=0.5), "full bend strip")
        self.unchanged(model, lambda: sm.sm_rip(model, [10, 10], [35, 20], gap=0.5), "full bend strip")

    def test_relief_shapes_and_one_inset_end(self):
        for shape in ("round", "tear"):
            base = self.base()
            base.rule["bend_relief"]["shape"] = shape
            model = sm.sm_edge_flange(base, 0, 90, 20, offsets={"start": 5, "end": 0})
            self.assertEqual(len(model.cuts), 1)
            self.no_overlap(model)
            if shape == "round":
                self.assertTrue(any(abs(radius - 1) < 1e-7 for radius in kernel.measurements(
                    kernel.build(model)["pieces"]["f0"])["radii"]))

    def test_zero_inner_radius_and_rule_limits(self):
        for radius, k in ((0, 0.42), (2, 0), (2, 1)):
            rule = sm.default_rule()
            rule.update(bend_radius=radius, k_factor=k)
            model = sm.sm_contour_flange(rule, [[0, 0], [20, 0], [20, 30]], 50)
            built = self.no_overlap(model)
            self.assertTrue(any(abs(r - radius - 1.5) < 1e-7 for r in kernel.measurements(
                built["pieces"]["b0:0"])["radii"]))

    def test_convert_rigidly_placed_plate(self):
        c, s = math.cos(0.37), math.sin(0.37)
        frame = [[1, 0, 0, 8], [0, c, -s, 11], [0, s, c, 13], [0, 0, 0, 1]]
        solid = Solid("occt", kernel.transform(box((0, 0, 0), 100, 50, 1.5).raw, frame))
        model = sm.sm_convert(solid, sm.default_rule())
        self.near(native_intersection_volume(model.solid, solid), 7500)
        self.assertTrue(np.allclose(model.solid.bounding_box(), solid.bounding_box(), atol=1e-6))

    def test_rebuild_rejects_self_intersection(self):
        model = self.contour()
        bad = copy.deepcopy(model)
        bad.faces[1]["polygon"] = copy.deepcopy(bad.faces[0]["polygon"])
        self.unchanged(bad, lambda: sm.validate_model(bad), "self-intersecting")


if __name__ == "__main__":
    unittest.main()
