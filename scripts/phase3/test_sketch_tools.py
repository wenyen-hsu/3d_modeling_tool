from __future__ import annotations

import copy
import json
import math
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "scripts" / "phase1"))

import sketch
import sketch_tools as tools
from viewer import HistoryDAG


def area(points):
    return abs(sum(a[0]*b[1]-a[1]*b[0] for a, b in zip(points, points[1:]+points[:1])))/2


def bezier(points, t):
    points = [list(p) for p in points]
    while len(points) > 1:
        points = [[(1-t)*a[k]+t*b[k] for k in (0, 1)] for a, b in zip(points, points[1:])]
    return points[0]


def numerical_curvature(points, t, h=1e-4):
    before, at, after = [bezier(points, t+shift) for shift in (-h, 0, h)]
    d = [(after[k]-before[k])/(2*h) for k in (0, 1)]
    dd = [(after[k]-2*at[k]+before[k])/(h*h) for k in (0, 1)]
    return (d[0]*dd[1]-d[1]*dd[0])/math.hypot(*d)**3


class SketchToolsTests(unittest.TestCase):
    def assertPoint(self, actual, expected, places=6):
        for a, b in zip(actual, expected):
            self.assertAlmostEqual(a, b, places=places)

    def assertSolved(self, sk):
        self.assertTrue(sketch.solve(sk)["ok"])
        json.dumps(sk, allow_nan=False)

    def test_line_midpoint_and_point(self):
        sk = sketch.empty_sketch()
        pid = tools.sketch_point(sk, (2, 3))
        lid = tools.midpoint_line(sk, pid, (5, 7))
        self.assertPoint(tools.line_points(sk, lid)[0], (-1, -1))
        self.assertPoint(tools.line_points(sk, lid)[1], (5, 7))
        line = tools.line(sk, (0, 0), (3, 4))
        self.assertAlmostEqual(math.dist(*tools.line_points(sk, line)), 5.)
        self.assertEqual(sk["constraints"][0]["kind"], "midpoint")
        self.assertSolved(sk)

    def test_rectangles(self):
        cases = [(tools.rectangle_two_point, ((1, 2), (7, 6)), 24.),
                 (tools.rectangle_center, ((1, 2), (4, 4)), 24.),
                 (tools.rectangle_three_point, ((0, 0), (3, 4), (-1, 7)), 25.)]
        for function, args, expected_area in cases:
            with self.subTest(tool=function.__name__):
                sk = sketch.empty_sketch()
                ids = function(sk, *args)
                self.assertEqual(len(ids), 4)
                self.assertAlmostEqual(area(sketch.closed_loop_uv(sk)), expected_area)
                self.assertSolved(sk)

    def test_layered_lines_keep_metadata_through_corner_and_tangent_tools(self):
        sk = sketch.empty_sketch()
        ids = tools.rectangle_two_point(sk, (0, 0), (10, 10))
        for lid in ids:
            sk["lines"][lid] = {"points": sk["lines"][lid], "layer": "CUT", "source": {"element": lid}}
        tools.chamfer_equal(sk, ids[0], ids[1], 1)
        for lid in ids:
            self.assertEqual(sk["lines"][lid]["layer"], "CUT")
            self.assertEqual(sk["lines"][lid]["source"], {"element": lid})
        self.assertAlmostEqual(area(sketch.closed_loop_uv(sk)), 99.5)
        self.assertSolved(sk)

        sk = sketch.empty_sketch()
        first = sketch.add_line(sk, [0, 0], [4, 0], layer="CUT")
        second = sketch.add_line(sk, [0, 0], [0, 3], layer="CUT")
        circle = tools.circle_two_tangent(sk, first, second, 1, sides=(1, -1))
        self.assertPoint(sk["points"][sk["circles"][circle]["center"]], (1, 1))
        self.assertSolved(sk)

    def test_circles(self):
        cases = [(tools.circle_center_diameter, ((2, 3), 10), (2, 3), 5),
                 (tools.circle_two_point, ((-1, 2), (5, 10)), (2, 6), 5),
                 (tools.circle_three_point, ((6, 2), (1, 7), (-4, 2)), (1, 2), 5)]
        for function, args, center, radius in cases:
            with self.subTest(tool=function.__name__):
                sk = sketch.empty_sketch()
                cid = function(sk, *args)
                self.assertPoint(sk["points"][sk["circles"][cid]["center"]], center)
                self.assertAlmostEqual(sk["circles"][cid]["r"], radius)
                self.assertSolved(sk)

    def test_tangent_circles(self):
        sk = sketch.empty_sketch()
        a = tools.line(sk, (0, 0), (4, 0))
        b = tools.line(sk, (0, 0), (0, 3))
        cid = tools.circle_two_tangent(sk, a, b, 2, sides=(1, -1))
        self.assertPoint(sk["points"][sk["circles"][cid]["center"]], (2, 2))
        self.assertAlmostEqual(sk["circles"][cid]["r"], 2)
        c = tools.line(sk, (4, 0), (0, 3))
        incircle = tools.circle_three_tangent(sk, a, b, c)
        self.assertPoint(sk["points"][sk["circles"][incircle]["center"]], (1, 1))
        self.assertAlmostEqual(sk["circles"][incircle]["r"], 1)
        self.assertSolved(sk)

    def test_arcs_and_internal_equal_radius(self):
        sk = sketch.empty_sketch()
        arc = tools.arc_three_point(sk, (3, 0), (0, 3), (-3, 0))
        pts = tools.sample_entity_uv(sk, arc)
        self.assertPoint(pts[len(pts)//2], (0, 3))
        self.assertPoint(sk["points"][sk["arcs"][arc]["center"]], (0, 0))
        second = tools.arc_center_point(sk, (10, 0), (12, 0), (10, 10))
        self.assertPoint(tools.sample_entity_uv(sk, second)[-1], (10, 2))
        sketch.add_constraint(sk, "radius", a=arc, value=4.)
        self.assertSolved(sk)
        row = sk["arcs"][arc]
        c = sk["points"][row["center"]]
        self.assertAlmostEqual(math.dist(c, sk["points"][row["start"]]), 4, places=5)
        self.assertAlmostEqual(math.dist(c, sk["points"][row["end"]]), 4, places=5)
        sketch.drag(sk, row["end"], -5, 1)
        self.assertAlmostEqual(math.dist(sk["points"][row["center"]], sk["points"][row["start"]]),
                               math.dist(sk["points"][row["center"]], sk["points"][row["end"]]), places=5)

    def test_tangent_arc_from_line_and_arc(self):
        sk = sketch.empty_sketch()
        lid = tools.line(sk, (-3, 0), (0, 0))
        arc = tools.arc_tangent(sk, lid, (2, 2))
        c, radius = tools._circle_data(sk, arc)
        self.assertPoint(c, (0, 2))
        self.assertAlmostEqual(radius, 2)
        next_arc = tools.arc_tangent(sk, arc, (0, 4))
        c2, r2 = tools._circle_data(sk, next_arc)
        self.assertPoint(c2, (0, 2))
        self.assertAlmostEqual(r2, 2)
        self.assertSolved(sk)

    def test_polygons(self):
        sk = sketch.empty_sketch()
        ids = tools.polygon_inscribed(sk, (1, 2), 4, 3)
        vertices = [tools.line_points(sk, lid)[0] for lid in ids]
        for actual, expected in zip(vertices, [(4, 2), (1, 5), (-2, 2), (1, -1)]):
            self.assertPoint(actual, expected)
        tools.change_parameters(sk, ids[0], apothem=3)
        self.assertAlmostEqual(math.dist((1, 2), tools.line_points(sk, ids[0])[0]), 3*math.sqrt(2))
        other = sketch.empty_sketch()
        tools.polygon_circumscribed(other, (0, 0), 6, 2)
        self.assertAlmostEqual(area(sketch.closed_loop_uv(other)), 8*math.sqrt(3))
        edge = sketch.empty_sketch()
        ids = tools.polygon_edge(edge, (0, 0), (2, 0), 4)
        self.assertPoint(tools.line_points(edge, ids[2])[0], (2, 2))
        self.assertAlmostEqual(area(sketch.closed_loop_uv(edge)), 4)
        self.assertSolved(edge)

    def test_slots(self):
        cases = [(tools.slot_center_to_center, ((0, 0), (6, 0), 2)),
                 (tools.slot_overall, ((-1, 0), (7, 0), 2)),
                 (tools.slot_center_point, ((3, 0), (6, 0), 2))]
        for function, args in cases:
            with self.subTest(tool=function.__name__):
                sk = sketch.empty_sketch()
                ids = function(sk, *args)
                self.assertEqual(len(sk["arcs"]), 2)
                self.assertEqual(len(sk["lines"]), 2)
                self.assertAlmostEqual(area(sketch.closed_loop_uv(sk)), 12+math.pi, delta=.0001)
                tools.change_parameters(sk, ids[0], width=4)
                self.assertAlmostEqual(area(sketch.closed_loop_uv(sk)), 24+4*math.pi, delta=.0004)
                self.assertSolved(sk)

    def test_arc_slots(self):
        for function, args in [(tools.slot_arc_center, ((0, 0), (5, 0), (0, 5), 2)),
                               (tools.slot_arc_three_point, ((5, 0), (5/math.sqrt(2), 5/math.sqrt(2)), (0, 5), 2))]:
            with self.subTest(tool=function.__name__):
                sk = sketch.empty_sketch()
                function(sk, *args)
                self.assertEqual(len(sk["arcs"]), 4)
                self.assertAlmostEqual(area(sketch.closed_loop_uv(sk)), 6*math.pi, delta=.0003)
                self.assertSolved(sk)

    def test_ellipse_conics_and_splines(self):
        sk = sketch.empty_sketch()
        eid = tools.ellipse(sk, (1, 2), (5, 2), (1, 4))
        self.assertAlmostEqual(sk["ellipses"][eid]["minor_ratio"], .5)
        self.assertAlmostEqual(area(sketch.closed_loop_uv(sk)), 8*math.pi, delta=.003)
        tools.change_parameters(sk, eid, major_radius=5, minor_radius=3)
        self.assertPoint(tools.sample_entity_uv(sk, eid)[0], (6, 2))
        for rho, weight in ((.25, 1/3), (.5, 1.), (.75, 3.)):
            # Midpoint is w/(1+w) times the apex height, independent of sampling.
            cid = tools.conic(sk, (-2, 0), (2, 0), (0, 4), rho)
            pts = tools.sample_entity_uv(sk, cid)
            self.assertPoint(pts[128], (0, 4*weight/(1+weight)))
            self.assertEqual("ellipse" if weight < 1 else "parabola" if weight == 1 else "hyperbola",
                             "ellipse" if rho < .5 else "parabola" if rho == .5 else "hyperbola")
        tools.change_parameters(sk, cid, rho=.5)
        self.assertPoint(tools.sample_entity_uv(sk, cid)[128], (0, 2))
        fit = tools.spline_fit(sk, [(0, 0), (1, 2), (2, 0)])
        ctrl = tools.spline_control(sk, [(0, 0), (0, 2), (2, 2), (2, 0)])
        self.assertIn([1., 2.], tools.sample_entity_uv(sk, fit))
        self.assertPoint(tools.sample_entity_uv(sk, ctrl)[64], (1, 1.5))
        self.assertSolved(sk)

    def test_construction_and_centerline(self):
        sk = sketch.rectangle(0, 0, 4, 3, constrained=False)
        lid = tools.centerline(sk, (-10, -10), (10, 10))
        self.assertIn(lid, sk["construction"])
        self.assertIn(lid, sk["centerlines"])
        self.assertAlmostEqual(area(sketch.closed_loop_uv(sk)), 12.)
        tools.construction_toggle(sk, [lid])
        self.assertNotIn(lid, sk["centerlines"])
        tools.construction_toggle(sk, [lid])
        tools.construction_toggle(sk, list(sk["lines"]))
        tools.construction_toggle(sk, [lid])
        with self.assertRaises(tools.SolverError):
            sketch.closed_loop_uv(sk)

    def test_fillet_and_chamfers(self):
        sk = sketch.rectangle(0, 0, 10, 6, constrained=False)
        arc = tools.fillet(sk, "l0", "l1", 2)
        row = sk["arcs"][arc]
        self.assertPoint(sk["points"][row["start"]], (8, 0))
        self.assertPoint(sk["points"][row["end"]], (10, 2))
        self.assertPoint(sk["points"][row["center"]], (8, 2))
        self.assertAlmostEqual(area(sketch.closed_loop_uv(sk)), 56+math.pi, delta=.0001)
        for function, args, expected in [(tools.chamfer_equal, (2,), math.sqrt(8)),
                                          (tools.chamfer_two_distance, (2, 3), math.sqrt(13)),
                                          (tools.chamfer_distance_angle, (2, math.pi/6), 4/math.sqrt(3))]:
            other = sketch.rectangle(0, 0, 10, 6, constrained=False)
            lid = function(other, "l0", "l1", *args)
            self.assertAlmostEqual(math.dist(*tools.line_points(other, lid)), expected)
            self.assertSolved(other)

    def test_trim_line_circle_and_arc_and_constraint_cleanup(self):
        sk = sketch.empty_sketch()
        lid = tools.line(sk, (0, 0), (10, 0))
        sketch.add_constraint(sk, "horizontal", a=lid)
        tools.line(sk, (3, -2), (3, 2))
        tools.line(sk, (7, -2), (7, 2))
        ids = tools.trim(sk, lid, (5, 0))
        self.assertEqual(len(ids), 2)
        self.assertAlmostEqual(sum(math.dist(*tools.line_points(sk, eid)) for eid in ids), 6)
        self.assertFalse(any(c.get("a") == lid for c in sk["constraints"]))
        other = sketch.empty_sketch()
        cid = tools.circle_center_diameter(other, (0, 0), 4)
        tools.line(other, (0, -3), (0, 3))
        arcs = tools.trim(other, cid, (2, 0))
        self.assertEqual(len(arcs), 1)
        self.assertPoint(tools.sample_entity_uv(other, arcs[0])[128], (-2, 0))
        third = sketch.empty_sketch()
        arc = tools.arc_three_point(third, (2, 0), (0, 2), (-2, 0))
        tools.line(third, (0, -1), (0, 3))
        result = tools.trim(third, arc, (math.sqrt(2), math.sqrt(2)))
        self.assertEqual(len(result), 1)
        self.assertPoint(tools.sample_entity_uv(third, result[0])[0], (0, 2))
        self.assertSolved(third)

    def test_break_and_extend(self):
        sk = sketch.empty_sketch()
        lid = tools.line(sk, (0, 0), (10, 0))
        parts = tools.break_curve(sk, lid, (4, 0))
        self.assertEqual([round(math.dist(*tools.line_points(sk, eid)), 6) for eid in parts], [4, 6])
        arc = tools.arc_three_point(sk, (2, 2), (0, 4), (-2, 2))
        parts = tools.break_curve(sk, arc, (0, 4))
        self.assertEqual(len(parts), 2)
        other = sketch.empty_sketch()
        lid = tools.line(other, (0, 0), (1, 0))
        tools.circle_center_diameter(other, (5, 0), 2)
        tools.extend(other, lid)
        self.assertPoint(tools.line_points(other, lid)[1], (4, 0))
        self.assertSolved(other)
        polygon = sketch.rectangle(0, 0, 4, 3, constrained=False)
        tools.break_curve(polygon, "l0", (2, 0))
        self.assertAlmostEqual(area(sketch.closed_loop_uv(polygon)), 12)
        intersected = sketch.empty_sketch()
        lid = tools.line(intersected, (0, 0), (10, 0))
        tools.line(intersected, (3, -1), (3, 1))
        parts = tools.break_curve(intersected, lid)
        self.assertEqual([round(math.dist(*tools.line_points(intersected, eid)), 6) for eid in parts], [3, 7])

    def test_offset(self):
        sk = sketch.rectangle(0, 0, 10, 6, constrained=False)
        ids = tools.offset(sk, ["l0", "l1", "l2", "l3"], 1)
        for actual, expected in zip([tools.line_points(sk, lid)[0] for lid in ids], [(1, 1), (9, 1), (9, 5), (1, 5)]):
            self.assertPoint(actual, expected)
        open_line = tools.line(sk, (20, 0), (23, 4))
        new_line = tools.offset(sk, [open_line], 5)[0]
        self.assertPoint(tools.line_points(sk, new_line)[0], (16, 3))
        cid = tools.circle_center_diameter(sk, (30, 0), 8)
        new_circle = tools.offset(sk, cid, -1)[0]
        self.assertAlmostEqual(sk["circles"][new_circle]["r"], 3)
        arc = tools.arc_center_point(sk, (40, 0), (42, 0), (40, 1))
        new_arc = tools.offset(sk, arc, 2)[0]
        self.assertPoint(tools.sample_entity_uv(sk, new_arc)[-1], (40, 4))
        self.assertSolved(sk)

    def test_transform_scale_mirror_and_patterns(self):
        sk = sketch.empty_sketch()
        lid = tools.line(sk, (1, 0), (2, 0))
        copied = tools.move_copy(sk, [lid], (3, 4), math.pi/2, copy=True)[0]
        self.assertPoint(tools.line_points(sk, copied)[0], (3, 5))
        self.assertPoint(tools.line_points(sk, lid)[0], (1, 0))
        tools.move_copy(sk, [lid], (0, 2))
        tools.scale(sk, [lid], (0, 0), 2)
        self.assertPoint(tools.line_points(sk, lid)[0], (2, 4))
        axis = tools.centerline(sk, (0, -10), (0, 10))
        mirrored = tools.mirror(sk, [lid], axis)[0]
        self.assertPoint(tools.line_points(sk, mirrored)[0], (-2, 4))
        self.assertTrue(any(c["kind"] == "symmetry" for c in sk["constraints"]))
        copies = tools.pattern_rectangular(sk, [lid], 3, 2, 5, 10)
        self.assertEqual(len(copies), 5)
        self.assertPoint(tools.line_points(sk, copies[-1])[0], (12, 14))
        copies = tools.pattern_circular(sk, [lid], (0, 0), 4)
        self.assertEqual(len(copies), 3)
        self.assertPoint(tools.line_points(sk, copies[0])[0], (-4, 2))
        copies = tools.pattern_circular(sk, [lid], (0, 0), 3, math.pi)
        self.assertPoint(tools.line_points(sk, copies[-1])[0], (-2, -4))
        self.assertEqual(tools.pattern_circular(sk, [lid], (0, 0), 1), [])
        self.assertSolved(sk)

    def test_transform_preserves_selected_constraints(self):
        sk = sketch.rectangle(0, 0, 4, 3)
        sketch.add_constraint(sk, "fix", a="p0")
        ids = list(sk["lines"])
        tools.move_copy(sk, ids, (10, 20), rotation=math.pi/2)
        self.assertPoint(sk["points"]["p0"], (10, 20))
        self.assertPoint(sk["points"]["p1"], (10, 24))
        tools.scale(sk, ids, (10, 20), 2)
        self.assertPoint(sk["points"]["p1"], (10, 28))
        self.assertPoint(sk["points"]["p2"], (4, 28))
        copies = tools.move_copy(sk, ids, (20, 0), copy=True)
        self.assertPoint(tools.line_points(sk, copies[0])[0], (30, 20))
        self.assertAlmostEqual(math.dist(*tools.line_points(sk, copies[0])), 8)
        self.assertSolved(sk)

    def test_change_radius_parameters(self):
        sk = sketch.empty_sketch()
        cid = tools.circle_center_diameter(sk, (0, 0), 4)
        sketch.add_constraint(sk, "radius", a=cid, value=2)
        tools.change_parameters(sk, cid, radius=5)
        self.assertAlmostEqual(sk["circles"][cid]["r"], 5)
        arc = tools.arc_center_point(sk, (10, 0), (12, 0), (10, 2))
        tools.change_parameters(sk, arc, radius=3)
        self.assertAlmostEqual(tools._circle_data(sk, arc)[1], 3)
        self.assertSolved(sk)

    def test_g2_blend_numeric_curvature(self):
        sk = sketch.empty_sketch()
        first = tools.arc_center_point(sk, (0, 0), (2, 0), (0, 2))
        second = tools.arc_center_point(sk, (-6, 6), (-6, 3), (-3, 6))
        blend = tools.blend_curve(sk, first, second)
        ctrl = [sk["points"][p] for p in sk["splines"][blend]["points"]]
        self.assertEqual(len(ctrl), 6)
        self.assertPoint(ctrl[0], (0, 2))
        self.assertPoint(ctrl[-1], (-6, 3))
        self.assertAlmostEqual(numerical_curvature(ctrl, 0), .5, delta=1e-6)
        self.assertAlmostEqual(numerical_curvature(ctrl, 1), 1/3, delta=1e-6)
        self.assertGreater(ctrl[0][0]-ctrl[1][0], 0)
        self.assertGreater(ctrl[-1][0]-ctrl[-2][0], 0)
        self.assertEqual(len(tools.sample_entity_uv(sk, blend)), 129)
        # The solver must evaluate the same quintic rather than Catmull-Rom.
        system = sketch.to_system(sk)
        _, index = system._var_index()
        self.assertAlmostEqual(system._spline_kinematics(blend, "start", system._pack(), index)[2], .5)
        self.assertAlmostEqual(system._spline_kinematics(blend, "end", system._pack(), index)[2], 1/3)
        self.assertSolved(sk)

    def test_text_outlines_frame_path_and_parameters(self):
        sk = sketch.empty_sketch()
        text = tools.text_frame(sk, "CAD", [(2, 3), (8, 6)], 10)
        row = sk["texts"][text]
        self.assertTrue(row["outlines_uv"])
        for loop in row["outlines_uv"]:
            for x, y in loop:
                self.assertTrue(2-1e-7 <= x <= 8+1e-7)
                self.assertTrue(3-1e-7 <= y <= 6+1e-7)
        tools.change_parameters(sk, text, text="O", height=2)
        self.assertEqual(sk["texts"][text]["text"], "O")
        self.assertEqual(sk["texts"][text]["height"], 2)
        line = tools.line(sk, (0, 0), (50, 0))
        arc = tools.arc_center_point(sk, (0, 0), (20, 0), (0, 20))
        spline = tools.spline_fit(sk, [(0, 0), (20, 5), (40, 0)])
        for path in (line, arc, spline):
            tid = tools.text_on_path(sk, "CAD", path, 2)
            self.assertTrue(sk["texts"][tid]["outlines_uv"])
            self.assertEqual(sk["texts"][tid]["path"], path)
        payload = sketch.payload(sk)
        self.assertTrue(payload["texts"][text]["samples_uv"])
        self.assertSolved(sk)

    def test_text_missing_font_error_is_transactional(self):
        sk = sketch.empty_sketch()
        before = copy.deepcopy(sk)
        with patch.object(tools.shutil, "which", return_value=None):
            with self.assertRaisesRegex(tools.SolverError, "No font found"):
                tools.text_frame(sk, "A", [(0, 0), (2, 2)], 1)
        self.assertEqual(sk, before)

    def test_history_extrusion_slot_and_filleted_rectangle(self):
        profiles = []
        slot = sketch.empty_sketch()
        tools.slot_center_to_center(slot, (0, 0), (6, 0), 2)
        profiles.append((slot, (12+math.pi)*3))
        rounded = sketch.rectangle(0, 0, 10, 6, constrained=False)
        for first, second in (("l0", "l1"), ("l1", "l2"), ("l2", "l3"), ("l3", "l0")):
            tools.fillet(rounded, first, second, 1)
        profiles.append((rounded, (60-4+math.pi)*3))
        for profile, expected in profiles:
            with self.subTest(expected_volume=expected):
                dag = HistoryDAG()
                dag.add("sketch", profile)
                feature = dag.add("sketch_extrude", {"distance": 3, "new_body": True}).id
                self.assertAlmostEqual(dag.bodies[feature].volume(), expected, delta=.001)
                reopened = HistoryDAG()
                reopened.load_definitions(json.loads(json.dumps(dag.to_list())))
                self.assertAlmostEqual(reopened.bodies[feature].volume(), expected, delta=.001)

    def test_backward_compatibility_payload_and_id_uniqueness(self):
        sk = sketch.rectangle(0, 0, 4, 3, constrained=False)
        for key in ("arcs", "ellipses", "conics", "texts", "construction", "centerlines"):
            sk.pop(key)
        self.assertSolved(sk)
        self.assertAlmostEqual(area(sketch.closed_loop_uv(sk)), 12.)
        arc = tools.arc_center_point(sk, (10, 0), (11, 0), (10, 1))
        ellipse = tools.ellipse(sk, (20, 0), (22, 0), (20, 1))
        conic = tools.conic(sk, (30, 0), (32, 0), (31, 2), .5)
        payload = sketch.payload(sk)
        for collection, eid in (("arcs", arc), ("ellipses", ellipse), ("conics", conic)):
            self.assertTrue(payload[collection][eid]["samples_uv"])
            with self.assertRaises(sketch.SolverError):
                sketch.add_point(sk, 0, 0, pid=eid)

    def test_invalid_inputs_leave_sketch_unchanged(self):
        cases = [(tools.line, ((0, 0), (0, 0))),
                 (tools.sketch_point, ((float("nan"), 0),)),
                 (tools.midpoint_line, ((0, 0), (0, 0))),
                 (tools.rectangle_two_point, ((0, 0), (0, 2))),
                 (tools.rectangle_three_point, ((0, 0), (1, 0), (2, 0))),
                 (tools.rectangle_center, ((0, 0), (1, 0))),
                 (tools.circle_center_diameter, ((0, 0), -1)),
                 (tools.circle_two_point, ((1, 1), (1, 1))),
                 (tools.circle_three_point, ((0, 0), (1, 0), (2, 0))),
                 (tools.arc_three_point, ((0, 0), (1, 0), (2, 0))),
                 (tools.arc_center_point, ((0, 0), (0, 0), (1, 1))),
                 (tools.polygon_inscribed, ((0, 0), 2, 1)),
                 (tools.polygon_circumscribed, ((0, 0), 2, 1)),
                 (tools.polygon_edge, ((0, 0), (0, 0), 4)),
                 (tools.slot_center_to_center, ((0, 0), (0, 0), 2)),
                 (tools.slot_overall, ((0, 0), (1, 0), 2)),
                 (tools.slot_center_point, ((0, 0), (0, 0), 2)),
                 (tools.slot_arc_center, ((0, 0), (1, 0), (0, 1), 3)),
                 (tools.slot_arc_three_point, ((0, 0), (1, 0), (2, 0), 1)),
                 (tools.ellipse, ((0, 0), (2, 0), (0, 0))),
                 (tools.conic, ((0, 0), (2, 0), (1, 1), 1)),
                 (tools.spline_fit, ([],)), (tools.spline_control, ([],)),
                 (tools.text_frame, ("", [(0, 0), (1, 1)], 1)),
                 (tools.text_on_path, ("A", "missing", 1)),
                 (tools.centerline, ((0, 0), (0, 0))),
                 (tools.construction_toggle, (["missing"],)),
                 (tools.circle_two_tangent, ("missing", "other", 1)),
                 (tools.circle_three_tangent, ("a", "b", "c")),
                 (tools.arc_tangent, ("missing", (1, 1))),
                 (tools.trim, ("missing", (0, 0))), (tools.extend, ("missing",)),
                 (tools.break_curve, ("missing",)), (tools.fillet, ("a", "b", 1)),
                 (tools.chamfer_equal, ("a", "b", 1)),
                 (tools.chamfer_two_distance, ("a", "b", 1, 2)),
                 (tools.chamfer_distance_angle, ("a", "b", 1, math.pi/4)),
                 (tools.offset, ([], 1)), (tools.move_copy, (["missing"],)),
                 (tools.scale, (["missing"], (0, 0), 2)),
                 (tools.change_parameters, ("missing",)),
                 (tools.blend_curve, ("a", "b")), (tools.mirror, (["missing"], "axis")),
                 (tools.pattern_rectangular, ([], 0, 1, 2, 2)),
                 (tools.pattern_circular, ([], (0, 0), 0))]
        for function, args in cases:
            with self.subTest(tool=function.__name__):
                sk = sketch.empty_sketch()
                before = copy.deepcopy(sk)
                with self.assertRaises(tools.SolverError):
                    function(sk, *args)
                self.assertEqual(sk, before)


if __name__ == "__main__":
    unittest.main()
