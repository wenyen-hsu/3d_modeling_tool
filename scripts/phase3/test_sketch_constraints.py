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
import solver
from viewer import HistoryDAG, HistoryReplayError, Session


TOL = 1e-6


def distance(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def parameterized_rectangle(width, height=4.0, *, x=0.0, y=0.0, name="width", plane=None):
    profile = sketch.rectangle(x, y, width, height, constrained=False, plane=plane)
    sketch.set_parameter(profile, name, str(width))
    for line_id, kind in (("l0", "horizontal"), ("l1", "vertical"),
                          ("l2", "horizontal"), ("l3", "vertical")):
        sketch.add_constraint(profile, kind, a=line_id)
    sketch.add_constraint(profile, "distance", a="l0", expression=name, id=f"dim_{name}")
    sketch.add_constraint(profile, "distance", a="l1", value=height, id="dim_height")
    sketch.add_constraint(profile, "fix", a="p0", target=[x, y], id="origin")
    return profile


def line_direction(sk, lid):
    a, b = sk["lines"][lid]
    p, q = sk["points"][a], sk["points"][b]
    return (q[0] - p[0], q[1] - p[1])


def endpoint_differential(sk, sid, endpoint):
    ids = sk["splines"][sid]["points"]
    points = [sk["points"][pid] for pid in ids]
    if endpoint == "start":
        p0, p1, p2, p3 = points[0], points[0], points[1], points[2]
        tangent = (0.5 * (p2[0] - p0[0]), 0.5 * (p2[1] - p0[1]))
        second = (
            2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0],
            2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1],
        )
        position = p1
    else:
        p0, p1, p2, p3 = points[-3], points[-2], points[-1], points[-1]
        tangent = (0.5 * (p3[0] - p1[0]), 0.5 * (p3[1] - p1[1]))
        second = (
            -p0[0] + 4 * p1[0] - 5 * p2[0] + 2 * p3[0],
            -p0[1] + 4 * p1[1] - 5 * p2[1] + 2 * p3[1],
        )
        position = p2
    speed = math.hypot(*tangent)
    curvature = (tangent[0] * second[1] - tangent[1] * second[0]) / speed**3
    return position, tangent, curvature


# Independent endpoint-derivative oracle adapted from the supplied Bezier oracle.
def catmull_rom_endpoint_bezier(sk, sid, endpoint):
    control_ids = sk["splines"][sid]["points"]
    controls = [sk["points"][pid] for pid in control_ids]
    if endpoint == "start":
        q0, q1, q2, q3 = controls[0], controls[0], controls[1], controls[2]
    elif endpoint == "end":
        q0, q1, q2, q3 = controls[-3], controls[-2], controls[-1], controls[-1]
    else:
        raise ValueError("endpoint must be 'start' or 'end'")
    return (
        tuple(q1),
        tuple(q1[i] + (q2[i] - q0[i]) / 6 for i in range(2)),
        tuple(q2[i] - (q3[i] - q1[i]) / 6 for i in range(2)),
        tuple(q2),
    )


def bezier_endpoint_data(points, endpoint):
    p0, p1, p2, p3 = points
    if endpoint == "start":
        position = p0
        first = tuple(3 * (p1[i] - p0[i]) for i in range(2))
        second = tuple(6 * (p0[i] - 2 * p1[i] + p2[i]) for i in range(2))
    elif endpoint == "end":
        position = p3
        first = tuple(3 * (p3[i] - p2[i]) for i in range(2))
        second = tuple(6 * (p3[i] - 2 * p2[i] + p1[i]) for i in range(2))
    else:
        raise ValueError("endpoint must be 'start' or 'end'")
    speed = math.hypot(*first)
    if speed <= 1e-12:
        raise ValueError("degenerate Bezier endpoint")
    tangent = tuple(value / speed for value in first)
    normal_second = tuple(second[i] - tangent[i] * sum(tangent[j] * second[j] for j in range(2)) for i in range(2))
    curvature_vector = tuple(value / speed**2 for value in normal_second)
    signed_curvature = (first[0] * second[1] - first[1] * second[0]) / speed**3
    return position, first, signed_curvature, curvature_vector


def compare_bezier_join(first_controls, first_endpoint, second_controls, second_endpoint):
    first = bezier_endpoint_data(first_controls, first_endpoint)
    second = bezier_endpoint_data(second_controls, second_endpoint)
    first_unit = tuple(value / math.hypot(*first[1]) for value in first[1])
    second_unit = tuple(value / math.hypot(*second[1]) for value in second[1])
    angle = math.atan2(
        abs(first_unit[0] * second_unit[1] - first_unit[1] * second_unit[0]),
        first_unit[0] * second_unit[0] + first_unit[1] * second_unit[1],
    )
    return {
        "endpoint_distance_mm": distance(first[0], second[0]),
        "direction_angle_rad": angle,
        "signed_curvature_a_per_mm": first[2],
        "signed_curvature_b_per_mm": second[2],
        "curvature_vector_a_per_mm": first[3],
        "curvature_vector_b_per_mm": second[3],
        "curvature_vector_difference_per_mm": math.hypot(
            first[3][0] - second[3][0], first[3][1] - second[3][1]
        ),
    }


def compare_catmull_join(sk, first, first_endpoint, second, second_endpoint):
    return compare_bezier_join(
        catmull_rom_endpoint_bezier(sk, first, first_endpoint), first_endpoint,
        catmull_rom_endpoint_bezier(sk, second, second_endpoint), second_endpoint,
    )


class SketchConstraintTests(unittest.TestCase):
    def solve(self, sk):
        result = sketch.solve(sk)
        self.assertTrue(result["ok"], result)
        self.assertLessEqual(result["residual"], TOL, result)
        return result

    def assert_g2_join(self, sk, first, first_endpoint, second, second_endpoint):
        p1, tangent1, curvature1 = endpoint_differential(sk, first, first_endpoint)
        p2, tangent2, curvature2 = endpoint_differential(sk, second, second_endpoint)
        speed1, speed2 = math.hypot(*tangent1), math.hypot(*tangent2)
        self.assertLessEqual(distance(p1, p2), TOL)
        self.assertLessEqual(
            abs(tangent1[0] * tangent2[1] - tangent1[1] * tangent2[0]) / (speed1 * speed2), TOL
        )
        self.assertGreaterEqual(
            (tangent1[0] * tangent2[0] + tangent1[1] * tangent2[1]) / (speed1 * speed2), 1 - TOL
        )
        self.assertLessEqual(abs(curvature1 - curvature2), TOL)

    def test_existing_constraint_families_and_shared_endpoints(self):
        sk = sketch.empty_sketch()
        sketch.add_point(sk, 0, 0, "a")
        sketch.add_point(sk, 2, 3, "b")
        sketch.add_constraint(sk, "coincident", a="a", b="b")
        self.solve(sk)
        self.assertLessEqual(distance(sk["points"]["a"], sk["points"]["b"]), TOL)

        rect = sketch.rectangle(0, 0, 8, 4, constrained=True)
        self.solve(rect)
        for lid in ("l0", "l2"):
            self.assertLessEqual(abs(line_direction(rect, lid)[1]), TOL)
        for lid in ("l1", "l3"):
            self.assertLessEqual(abs(line_direction(rect, lid)[0]), TOL)
        self.assertAlmostEqual(distance(rect["points"]["p0"], rect["points"]["p1"]), 8.0, delta=TOL)

        parallel = sketch.empty_sketch()
        sketch.add_line(parallel, (0, 0), (5, 1), "l0")
        sketch.add_line(parallel, (0, 3), (4, 2), "l1")
        sketch.add_constraint(parallel, "parallel", a="l0", b="l1")
        self.solve(parallel)
        u, v = line_direction(parallel, "l0"), line_direction(parallel, "l1")
        self.assertLessEqual(abs(u[0] * v[1] - u[1] * v[0]), TOL)

        tangent = sketch.empty_sketch()
        sketch.add_line(tangent, (0, 0), (5, 0), "l")
        sketch.add_circle(tangent, (2, 3), 2, "c")
        sketch.add_constraint(tangent, "tangent", a="l", b="c")
        self.solve(tangent)
        center = tangent["points"][tangent["circles"]["c"]["center"]]
        a, b = [tangent["points"][pid] for pid in tangent["lines"]["l"]]
        cross = abs((b[0] - a[0]) * (center[1] - a[1]) - (b[1] - a[1]) * (center[0] - a[0]))
        self.assertAlmostEqual(cross / distance(a, b), tangent["circles"]["c"]["r"], delta=TOL)

    def test_added_geometric_families(self):
        sk = sketch.empty_sketch()
        sketch.add_line(sk, (0, 0), (4, 1), "horizontal_line")
        sketch.add_constraint(sk, "horizontal", a="horizontal_line")
        sketch.add_point(sk, -2, 1, "p")
        sketch.add_point(sk, 3, 2, "q")
        sketch.add_line(sk, (0, -5), (0, 5), "axis")
        sketch.add_constraint(sk, "vertical", a="axis")
        sketch.add_constraint(sk, "fix", a=sk["lines"]["axis"][0], target=[0, -5])
        sketch.add_constraint(sk, "symmetry", a="p", b="q", line="axis")
        sketch.add_line(sk, (0, 8), (4, 8), "perp")
        sketch.add_constraint(sk, "perpendicular", a="horizontal_line", b="perp")
        sketch.add_line(sk, (0, 10), (3, 11), "equal_line")
        sketch.add_constraint(sk, "equal", a="horizontal_line", b="equal_line")
        sketch.add_point(sk, 0, 14, "mid")
        sketch.add_line(sk, (0, 14), (4, 14), "midline")
        sketch.add_constraint(sk, "midpoint", a="mid", b="midline")
        sketch.add_line(sk, (0, 18), (4, 18), "collinear")
        sketch.add_constraint(sk, "collinear", a="horizontal_line", b="collinear")
        sketch.add_circle(sk, (10, 0), 2, "c0")
        sketch.add_circle(sk, (15, 1), 3, "c1")
        sketch.add_constraint(sk, "equal", a="c0", b="c1")
        sketch.add_constraint(sk, "concentric", a="c0", b="c1")
        self.solve(sk)

        p, q = sk["points"]["p"], sk["points"]["q"]
        mid = ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)
        ax = sk["points"][sk["lines"]["axis"][0]][0]
        self.assertAlmostEqual(mid[0], ax, delta=TOL)
        self.assertAlmostEqual(p[1], q[1], delta=TOL)
        u, v = line_direction(sk, "horizontal_line"), line_direction(sk, "perp")
        self.assertLessEqual(abs(u[0] * v[0] + u[1] * v[1]), TOL)
        self.assertAlmostEqual(distance(*[sk["points"][pid] for pid in sk["lines"]["horizontal_line"]]),
                               distance(*[sk["points"][pid] for pid in sk["lines"]["equal_line"]]), delta=TOL)
        for pid, ends in sk["lines"].items():
            if pid == "midline":
                a, b = [sk["points"][v] for v in ends]
                self.assertAlmostEqual(sk["points"]["mid"][0], (a[0] + b[0]) / 2, delta=TOL)
                self.assertAlmostEqual(sk["points"]["mid"][1], (a[1] + b[1]) / 2, delta=TOL)
        self.assertAlmostEqual(sk["circles"]["c0"]["r"], sk["circles"]["c1"]["r"], delta=TOL)
        c0 = sk["points"][sk["circles"]["c0"]["center"]]
        c1 = sk["points"][sk["circles"]["c1"]["center"]]
        self.assertLessEqual(distance(c0, c1), TOL)
        self.assertAlmostEqual(line_direction(sk, "horizontal_line")[1], 0.0, delta=TOL)

        points = sketch.empty_sketch()
        sketch.add_point(points, 0, 0, "a")
        sketch.add_point(points, 2, 3, "b")
        sketch.add_constraint(points, "horizontal", a="a", b="b")
        sketch.add_point(points, 6, 4, "c")
        sketch.add_point(points, 7, 9, "d")
        sketch.add_constraint(points, "vertical", a="c", b="d")
        self.solve(points)
        self.assertAlmostEqual(points["points"]["a"][1], points["points"]["b"][1], delta=TOL)
        self.assertAlmostEqual(points["points"]["c"][0], points["points"]["d"][0], delta=TOL)

    def test_point_line_circle_coincidence_and_circle_tangency_modes(self):
        sk = sketch.empty_sketch()
        sketch.add_line(sk, (0, 0), (4, 1), "line")
        sketch.add_point(sk, 2, 4, "on_line")
        sketch.add_constraint(sk, "coincident", a="on_line", b="line")
        sketch.add_circle(sk, (8, 0), 2, "circle")
        sketch.add_point(sk, 9, 1, "on_circle")
        sketch.add_constraint(sk, "coincident", a="on_circle", b="circle")
        sketch.add_circle(sk, (14, 0), 3, "outer")
        sketch.add_constraint(sk, "tangent", a="circle", b="outer", mode="external")
        self.solve(sk)
        p = sk["points"]["on_line"]
        a, b = [sk["points"][pid] for pid in sk["lines"]["line"]]
        self.assertLessEqual(abs((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])) / distance(a, b), TOL)
        center = sk["points"][sk["circles"]["circle"]["center"]]
        self.assertAlmostEqual(distance(sk["points"]["on_circle"], center), sk["circles"]["circle"]["r"], delta=TOL)
        c2 = sk["points"][sk["circles"]["outer"]["center"]]
        self.assertAlmostEqual(distance(center, c2), sk["circles"]["circle"]["r"] + sk["circles"]["outer"]["r"], delta=TOL)

        internal = sketch.empty_sketch()
        sketch.add_circle(internal, (0, 0), 5, "large")
        sketch.add_circle(internal, (2, 0), 2, "small")
        sketch.add_constraint(internal, "tangent", a="large", b="small", mode="internal")
        self.solve(internal)
        center0 = internal["points"][internal["circles"]["large"]["center"]]
        center1 = internal["points"][internal["circles"]["small"]["center"]]
        self.assertAlmostEqual(distance(center0, center1), abs(internal["circles"]["large"]["r"] - internal["circles"]["small"]["r"]), delta=TOL)

        legacy_inner = sketch.empty_sketch()
        sketch.add_circle(legacy_inner, (0, 0), 5, "large")
        sketch.add_circle(legacy_inner, (2, 0), 2, "small")
        legacy_inner["constraints"].append({"id": "legacy", "kind": "tangent", "a": "large", "b": "small", "inner": True})
        self.solve(legacy_inner)
        legacy_centers = [legacy_inner["points"][legacy_inner["circles"][cid]["center"]] for cid in ("large", "small")]
        expected_internal_distance = abs(legacy_inner["circles"]["large"]["r"] - legacy_inner["circles"]["small"]["r"])
        self.assertAlmostEqual(distance(*legacy_centers), expected_internal_distance, delta=TOL)

        below = sketch.empty_sketch()
        sketch.add_line(below, (0, 0), (5, 0), "line")
        sketch.add_circle(below, (2, -3), 2, "circle")
        row = sketch.add_constraint(below, "tangent", a="line", b="circle", mode="external")
        self.assertEqual(row["line_side"], -1.0)
        self.solve(below)
        legacy = copy.deepcopy(below)
        legacy["constraints"][0].pop("line_side")
        self.solve(legacy)
        center = legacy["points"][legacy["circles"]["circle"]["center"]]
        a, b = [legacy["points"][pid] for pid in legacy["lines"]["line"]]
        signed_distance = ((b[0] - a[0]) * (center[1] - a[1]) - (b[1] - a[1]) * (center[0] - a[0])) / distance(a, b)
        self.assertLess(center[1], 0)
        self.assertAlmostEqual(signed_distance, -legacy["circles"]["circle"]["r"], delta=TOL)

    def test_explicit_line_side_tangent_after_internal_circle_tangency(self):
        base = sketch.empty_sketch()
        sketch.add_circle(base, (-3.5637, 3.2040), 3.8133, "k1")
        sketch.add_circle(base, (-2.5420, 0.2247), 0.6637, "k2")
        sketch.add_line(base, (1.8191, 3.4647), (-4.8737, -5.6598), "l1")
        sketch.add_constraint(base, "tangent", a="k1", b="k2", mode="internal", id="c33")
        self.solve(base)
        for side, sign in (("left", 1.0), ("right", -1.0)):
            sk = copy.deepcopy(base)
            row = sketch.add_constraint(sk, "tangent", a="l1", b="k2", line_side=side, id="side")
            self.assertEqual(row["line_side"], sign)
            self.solve(sk)
            self.assertEqual([con["id"] for con in sk["constraints"]], ["c33", "side"])
            large, small = sk["circles"]["k1"], sk["circles"]["k2"]
            c1, c2 = sk["points"][large["center"]], sk["points"][small["center"]]
            self.assertAlmostEqual(distance(c1, c2), abs(large["r"] - small["r"]), delta=TOL)
            a, b = [sk["points"][pid] for pid in sk["lines"]["l1"]]
            signed = ((b[0] - a[0]) * (c2[1] - a[1]) - (b[1] - a[1]) * (c2[0] - a[0])) / distance(a, b)
            self.assertAlmostEqual(signed, sign * small["r"], delta=TOL)
            self.assertGreater(small["r"], 0.1)

    def test_dimensions_angle_wrap_and_redundancy(self):
        sk = sketch.empty_sketch()
        sketch.add_line(sk, (0, 0), (4, 1), "horizontal")
        sketch.add_constraint(sk, "horizontal", a="horizontal")
        sketch.add_line(sk, (7, 0), (8, 5), "vertical")
        sketch.add_constraint(sk, "vertical", a="vertical")
        horizontal_ends = sk["lines"]["horizontal"]
        sketch.add_constraint(sk, "horizontal_distance", a=horizontal_ends[0], b=horizontal_ends[1], value=6)
        sketch.add_constraint(sk, "vertical_distance", a=horizontal_ends[0], b=horizontal_ends[1], value=0)
        # The separate line constraints retain their own points; constrain a directed 90-degree angle.
        sketch.add_constraint(sk, "angle", a="horizontal", b="vertical", value=90)
        sketch.add_circle(sk, (12, 0), 2, "circle")
        sketch.add_constraint(sk, "diameter", a="circle", value=8)
        result = self.solve(sk)
        self.assertEqual(result["status"], "underconstrained")
        u, v = line_direction(sk, "horizontal"), line_direction(sk, "vertical")
        measured = math.degrees(math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1]))
        self.assertAlmostEqual((measured + 180) % 360 - 180, 90, delta=TOL)
        self.assertAlmostEqual(sk["circles"]["circle"]["r"], 4, delta=TOL)
        self.assertAlmostEqual(
            sk["points"][horizontal_ends[1]][0] - sk["points"][horizontal_ends[0]][0], 6, delta=TOL
        )

        point_pair = sketch.empty_sketch()
        sketch.add_point(point_pair, 0, 0, "first")
        sketch.add_point(point_pair, 3, 4, "second")
        sketch.add_constraint(point_pair, "distance", a="first", b="second", value=10)
        self.solve(point_pair)
        self.assertAlmostEqual(distance(point_pair["points"]["first"], point_pair["points"]["second"]), 10, delta=TOL)

        wrapped = sketch.empty_sketch()
        sketch.add_line(wrapped, (0, 0), (math.cos(math.radians(179)), math.sin(math.radians(179))), "a")
        sketch.add_line(wrapped, (5, 0), (5 + math.cos(math.radians(-179)), math.sin(math.radians(-179))), "b")
        sketch.add_constraint(wrapped, "angle", a="a", b="b", value=362)
        self.solve(wrapped)
        self.assertAlmostEqual(wrapped["constraints"][0]["value"], 2, delta=TOL)
        wa, wb = line_direction(wrapped, "a"), line_direction(wrapped, "b")
        wrapped_angle = math.degrees(math.atan2(wa[0] * wb[1] - wa[1] * wb[0], wa[0] * wb[0] + wa[1] * wb[1]))
        self.assertAlmostEqual(wrapped_angle, 2, delta=TOL)

        near_wrap = sketch.empty_sketch()
        sketch.add_line(near_wrap, (0, 0), (math.cos(math.radians(179.999999)), math.sin(math.radians(179.999999))), "a")
        sketch.add_line(near_wrap, (4, 0), (5, 0), "b")
        sketch.add_constraint(near_wrap, "angle", a="a", b="b", value=-1e-6)
        system = sketch.to_system(near_wrap)
        vector = system._pack()
        residuals, owners = system._residuals(vector, include_pins=False)
        jacobian = system._jacobian(vector, residuals, owners, include_pins=False)
        row_index = owners.index(system.constraints[0]["id"])
        self.assertTrue(all(math.isfinite(value) for value in jacobian[row_index]))
        self.assertLess(max(abs(value) for value in jacobian[row_index]), 1000)

        redundant = sketch.empty_sketch()
        sketch.add_line(redundant, (0, 0), (2, 0), "line")
        sketch.add_constraint(redundant, "distance", a="line", value=5, id="d0")
        sketch.add_constraint(redundant, "distance", a="line", value=5, id="d1")
        result = self.solve(redundant)
        self.assertIn("d1", result["redundant_constraint_ids"])
        self.assertEqual(result["conflict_constraint_ids"], [])

    def test_refinement_preserves_acceptance_and_diagnostics(self):
        near_inconsistent = solver.ConstraintSystem()
        near_inconsistent.add_point("p0", 0, 0)
        near_inconsistent.add_point("p1", 10, 0)
        near_inconsistent.add_line("line", "p0", "p1")
        near_inconsistent.add_constraint(
            id="fixed_start", kind="fix", a="p0",
            snapshot={"points": {"p0": [0, 0]}, "radii": {}},
        )
        near_inconsistent.add_constraint(
            id="fixed_end", kind="fix", a="p1",
            snapshot={"points": {"p1": [10, 0]}, "radii": {}},
        )
        near_inconsistent.add_constraint(
            id="near_length", kind="distance", a="line", value=10.0000002,
        )
        initial_residuals, _ = near_inconsistent._residuals(
            near_inconsistent._pack(), include_pins=False,
        )
        initial_max = max(abs(value) for value in initial_residuals)
        guarded = copy.deepcopy(near_inconsistent)
        accepted_points = copy.deepcopy(guarded.points)
        result = near_inconsistent.solve(refine_accepted=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["status"], "solved")
        self.assertEqual(result["dof"], 0)
        self.assertEqual(result["rank"], 4)
        self.assertLessEqual(result["residual"], solver.SOLVE_TOL)
        self.assertLessEqual(result["residual"], initial_max)

        original_jacobian = guarded._jacobian
        refinement_calls = 0

        def fail_first_refinement(*args, **kwargs):
            nonlocal refinement_calls
            refinement_calls += 1
            if refinement_calls == 2:
                raise solver.SolverError("degenerate trial")
            return original_jacobian(*args, **kwargs)

        with patch.object(guarded, "_jacobian", side_effect=fail_first_refinement):
            guarded_result = guarded.solve(refine_accepted=True)
        self.assertTrue(guarded_result["ok"], guarded_result)
        self.assertEqual(guarded_result["status"], "solved")
        self.assertLessEqual(guarded_result["residual"], solver.SOLVE_TOL)
        self.assertEqual(guarded.points, accepted_points)

    def test_native_rectangle_fixture_geometry_is_refined_below_acceptance_tolerance(self):
        system = solver.ConstraintSystem()
        for point_id, coordinates in (
            ("p0", (-7.327762355208807e-08, -2.1983212336747736e-07)),
            ("p1", (9.999999887917417, -2.697974393502372e-07)),
            ("p2", (9.999999864602652, 9.999999580826161)),
            ("p3", (-8.993359688577209e-08, 9.999999650770187)),
        ):
            system.add_point(point_id, *coordinates)
        for line_id, first, second in (
            ("l0", "p0", "p1"), ("l1", "p1", "p2"),
            ("l2", "p2", "p3"), ("l3", "p3", "p0"),
        ):
            system.add_line(line_id, first, second)
        for constraint_id, kind, line_id in (
            ("c_h0", "horizontal", "l0"), ("c_v1", "vertical", "l1"),
            ("c_h2", "horizontal", "l2"), ("c_v3", "vertical", "l3"),
        ):
            system.add_constraint(id=constraint_id, kind=kind, a=line_id)
        system.add_constraint(id="c_w", kind="distance", a="p0", b="p1", value=10.0)
        system.add_constraint(id="c_h", kind="distance", a="p0", b="p3", value=10.0)
        system.add_constraint(
            id="c1", kind="fix", a="p0",
            snapshot={"points": {"p0": [0.0, 0.0]}, "radii": {}},
        )

        initial_residuals, _ = system._residuals(system._pack(), include_pins=False)
        self.assertAlmostEqual(max(abs(value) for value in initial_residuals), 2.1983212336747736e-07)
        legacy_result = system.solve()
        self.assertLessEqual(legacy_result["residual"], solver.SOLVE_TOL)
        self.assertGreater(legacy_result["residual"], solver.REFINE_TOL)
        result = system.solve(refine_accepted=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual((result["status"], result["dof"], result["rank"]), ("solved", 0, 8))
        self.assertLess(result["residual"], solver.REFINE_TOL)

        free = solver.ConstraintSystem()
        free.add_point("p", 2, 3)
        free_result = free.solve(refine_accepted=True)
        self.assertEqual((free_result["status"], free_result["dof"]), ("underconstrained", 2))

        fixed = solver.ConstraintSystem()
        fixed.add_point("p", 2, 3)
        fixed.add_constraint(
            id="fixed", kind="fix", a="p",
            snapshot={"points": {"p": [2, 3]}, "radii": {}},
        )
        fixed_result = fixed.solve(refine_accepted=True)
        self.assertEqual((fixed_result["status"], fixed_result["dof"]), ("solved", 0))
        self.assertEqual(fixed_result["rank"], 2)

    def test_refinement_rejects_trial_that_degenerates_unrelated_line(self):
        system = solver.ConstraintSystem()
        system.add_point("origin", 0, 0)
        system.add_point("end", 10, 0)
        system.add_point("anchor", 10.0000005, 0)
        system.add_line("dimensioned", "origin", "end")
        system.add_line("unrelated", "end", "anchor")
        system.add_constraint(id="horizontal", kind="horizontal", a="dimensioned")
        system.add_constraint(
            id="origin_fixed", kind="fix", a="origin",
            snapshot={"points": {"origin": [0, 0]}, "radii": {}},
        )
        system.add_constraint(
            id="anchor_fixed", kind="fix", a="anchor",
            snapshot={"points": {"anchor": [10.0000005, 0]}, "radii": {}},
        )
        system.add_constraint(id="length", kind="distance", a="dimensioned", value=10.0000005)

        accepted = system.solve()
        self.assertTrue(accepted["ok"], accepted)
        self.assertEqual(accepted["status"], "solved")
        self.assertLessEqual(accepted["residual"], solver.SOLVE_TOL)
        accepted_points = copy.deepcopy(system.points)
        guard_length = math.dist(
            system.points["end"], system.points["anchor"],
        )
        self.assertGreater(guard_length, solver.GEOMETRY_TOL)

        refined = system.solve(refine_accepted=True)
        self.assertTrue(refined["ok"], refined)
        self.assertEqual(refined["status"], "solved")
        self.assertLessEqual(refined["residual"], solver.SOLVE_TOL)
        system.validate()
        self.assertGreater(
            math.dist(system.points["end"], system.points["anchor"]),
            solver.GEOMETRY_TOL,
        )
        self.assertLessEqual(refined["residual"], accepted["residual"])

    def test_same_value_explicit_edit_refines_after_warm_rebuild(self):
        profile = sketch.rectangle(0, 0, 10, 10, constrained=False)
        profile["points"] = {
            "p0": [-7.327762355208807e-08, -2.1983212336747736e-07],
            "p1": [9.999999887917417, -2.697974393502372e-07],
            "p2": [9.999999864602652, 9.999999580826161],
            "p3": [-8.993359688577209e-08, 9.999999650770187],
        }
        for line_id, kind in (("l0", "horizontal"), ("l1", "vertical"),
                              ("l2", "horizontal"), ("l3", "vertical")):
            sketch.add_constraint(profile, kind, a=line_id)
        sketch.add_constraint(profile, "distance", a="p0", b="p1", value=10.0, id="width")
        sketch.add_constraint(profile, "distance", a="p0", b="p3", value=10.0, id="height")
        sketch.add_constraint(profile, "fix", a="p0", target=[0.0, 0.0], id="origin")

        dag = HistoryDAG()
        node = dag.add("sketch", profile)
        dag.rebuild()
        residual = dag.nodes[node.id].params["_solved"]["residual"]
        self.assertGreater(residual, solver.REFINE_TOL)
        self.assertLessEqual(residual, solver.SOLVE_TOL)
        evaluations = dag.node_evaluations[node.id]
        same_points = copy.deepcopy(dag.nodes[node.id].params["points"])

        dag.edit(node.id, {"points": same_points}, refine_sketch=True)

        self.assertGreater(dag.node_evaluations[node.id], evaluations)
        self.assertLess(dag.nodes[node.id].params["_solved"]["residual"], solver.REFINE_TOL)

    def test_low_level_sketch_add_and_edit_keep_legacy_sync_scope(self):
        dag = HistoryDAG()
        profile = sketch.rectangle(0, 0, 10, 10, constrained=False)
        with patch.object(dag, "rebuild", wraps=dag.rebuild) as rebuild:
            node = dag.add("sketch", profile)
        self.assertIsNone(rebuild.call_args.kwargs["sync_sketch_ids"])

        sync = dag._sync_downstream_sketches
        with patch.object(dag, "_sync_downstream_sketches", wraps=sync) as sync_call:
            dag.edit(node.id, {"points": copy.deepcopy(dag.nodes[node.id].params["points"])})
        self.assertEqual(sync_call.call_count, 1)

    def test_session_sketch_action_refines_only_its_authoring_commit(self):
        profile = sketch.rectangle(0, 0, 10, 10, constrained=False)
        profile["points"] = {
            "p0": [-7.327762355208807e-08, -2.1983212336747736e-07],
            "p1": [9.999999887917417, -2.697974393502372e-07],
            "p2": [9.999999864602652, 9.999999580826161],
            "p3": [-8.993359688577209e-08, 9.999999650770187],
        }
        for line_id, kind in (("l0", "horizontal"), ("l1", "vertical"),
                              ("l2", "horizontal"), ("l3", "vertical")):
            sketch.add_constraint(profile, kind, a=line_id)
        sketch.add_constraint(profile, "distance", a="p0", b="p1", value=10.0, id="width")
        sketch.add_constraint(profile, "distance", a="p0", b="p3", value=10.0, id="height")
        sketch.add_constraint(profile, "fix", a="p0", target=[0.0, 0.0], id="origin")

        session = Session()
        node = session.dag.add("sketch", profile)
        legacy_residual = session.dag.nodes[node.id].params["_solved"]["residual"]
        self.assertGreater(legacy_residual, solver.REFINE_TOL)
        self.assertLessEqual(legacy_residual, solver.SOLVE_TOL)

        result = session.sketch_action("constrain", {"kind": "horizontal", "a": "l0"})
        self.assertTrue(result["ok"], result.get("error"))
        self.assertLess(
            session.dag.nodes[node.id].params["_solved"]["residual"],
            solver.REFINE_TOL,
        )

    def test_document_parameter_and_configuration_refine_only_affected_sketches(self):
        dag = HistoryDAG()
        dag.set_parameter("doc_width", 10.0000002, rebuild=False)
        profile = sketch.rectangle(0, 0, 10, 10, constrained=False)
        profile["_document_parameters"] = dag.document_parameters()
        for line_id, kind in (("l0", "horizontal"), ("l1", "vertical"),
                              ("l2", "horizontal"), ("l3", "vertical")):
            sketch.add_constraint(profile, kind, a=line_id)
        sketch.add_constraint(profile, "distance", a="l0", expression="doc_width", id="doc_width")
        sketch.add_constraint(profile, "distance", a="l1", value=10.0, id="height")
        sketch.add_constraint(profile, "fix", a="p0", target=[0.0, 0.0], id="origin")
        profile.pop("_document_parameters", None)

        affected_node = dag.add("sketch", profile)
        other_node = dag.add("sketch", parameterized_rectangle(10.0))
        legacy_residual = dag.nodes[affected_node.id].params["_solved"]["residual"]
        self.assertGreater(legacy_residual, solver.REFINE_TOL)
        self.assertLessEqual(legacy_residual, solver.SOLVE_TOL)
        before_other_points = copy.deepcopy(dag.nodes[other_node.id].params["points"])
        before = dag.document_parameters()
        after = copy.deepcopy(before)
        after["doc_width"]["value"] = 10.0000004
        self.assertEqual(dag._affected_sketch_ids(before, after), {affected_node.id})

        dag.rebuild()
        self.assertGreater(
            dag.nodes[affected_node.id].params["_solved"]["residual"],
            solver.REFINE_TOL,
        )
        dag.set_parameter("doc_width", 10.0000004)
        self.assertLess(
            dag.nodes[affected_node.id].params["_solved"]["residual"],
            solver.REFINE_TOL,
        )
        self.assertEqual(dag.nodes[other_node.id].params["points"], before_other_points)

        dag.add_configuration("WIDE", [{
            "name": "doc_width", "type": "number", "unit": "mm", "expression": 10.0000006,
        }])
        dag.activate_configuration("WIDE")
        self.assertLess(
            dag.nodes[affected_node.id].params["_solved"]["residual"],
            solver.REFINE_TOL,
        )
        dag.configure_column("user", "doc_width", "mm", {"WIDE": "10.0000008"})
        self.assertLess(
            dag.nodes[affected_node.id].params["_solved"]["residual"],
            solver.REFINE_TOL,
        )

    def test_refinement_is_idempotent_across_scale_and_translation(self):
        for width, height, x, y in (
            (0.001, 0.002, -1000.0, 500.0),
            (10.0, 10.0, 0.0, 0.0),
            (100000.0, 250000.0, 300000.0, -400000.0),
        ):
            with self.subTest(width=width, height=height, x=x, y=y):
                profile = sketch.rectangle(x, y, width, height, constrained=False)
                for line_id, kind in (("l0", "horizontal"), ("l1", "vertical"),
                                      ("l2", "horizontal"), ("l3", "vertical")):
                    sketch.add_constraint(profile, kind, a=line_id)
                sketch.add_constraint(profile, "distance", a="l0", value=width, id="width")
                sketch.add_constraint(profile, "distance", a="l1", value=height, id="height")
                sketch.add_constraint(
                    profile, "fix", a="p0", target=[x, y], id="origin",
                )
                for index, (pid, point) in enumerate(profile["points"].items()):
                    point[0] += width * (0.03 + index * 0.01)
                    point[1] -= height * (0.02 + index * 0.015)
                perturbed_system = sketch.to_system(profile)
                perturbed_residuals, _ = perturbed_system._residuals(
                    perturbed_system._pack(), include_pins=False,
                )
                self.assertGreater(
                    max(abs(value) for value in perturbed_residuals),
                    solver.SOLVE_TOL,
                )
                first = sketch.solve(profile, refine_accepted=True)
                self.assertTrue(first["ok"], first)
                self.assertLessEqual(first["residual"], solver.SOLVE_TOL)
                points = copy.deepcopy(profile["points"])
                second = sketch.solve(profile, refine_accepted=True)
                self.assertTrue(second["ok"], second)
                self.assertEqual(second["status"], first["status"])
                self.assertEqual(second["dof"], first["dof"])
                self.assertEqual(profile["points"], points)
                self.assertLessEqual(second["residual"], solver.SOLVE_TOL)

    def test_original_descent_budget_remains_eighty_iterations(self):
        system = solver.ConstraintSystem()
        system.add_point("p", 0, 0)
        step_calls = 0

        def residuals(x, *, include_pins):
            return [1.0 - 0.001 * x[0]], ["synthetic"]

        def lm_step(jacobian, residuals, lam):
            nonlocal step_calls
            step_calls += 1
            return [0.01, 0.0]

        with patch.object(system, "_residuals", side_effect=residuals):
            with patch.object(system, "_jacobian", return_value=[[1.0, 0.0]]):
                with patch.object(solver, "_lm_step", side_effect=lm_step):
                    result = system._descend([0.0, 0.0], include_pins=False)
        self.assertEqual(step_calls, solver.MAX_ITER)
        self.assertAlmostEqual(result[0], 0.8, places=12)

    def test_fix_snapshots_and_exact_dof_progression_and_drag(self):
        sk = sketch.empty_sketch()
        sketch.add_line(sk, (0, 0), (3, 4), "line")
        start_point, end_point = sk["lines"]["line"]
        self.assertEqual(self.solve(sk)["dof"], 4)
        sketch.add_constraint(sk, "horizontal", a="line")
        self.assertEqual(self.solve(sk)["dof"], 3)
        sketch.add_constraint(sk, "distance", a="line", value=10)
        self.assertEqual(self.solve(sk)["dof"], 2)
        before_drag = list(sk["points"][end_point])
        drag_result = sketch.drag(sk, end_point, before_drag[0] + 10, before_drag[1])
        self.assertTrue(drag_result["ok"], drag_result)
        self.assertEqual(drag_result["dof"], 2)
        self.assertAlmostEqual(distance(before_drag, sk["points"][end_point]), 10, delta=TOL)
        self.assertAlmostEqual(distance(*[sk["points"][pid] for pid in sk["lines"]["line"]]), 10, delta=TOL)

        sketch.add_constraint(sk, "fix", a=start_point, target=[0, 0], id="origin")
        result = self.solve(sk)
        self.assertEqual(result["dof"], 0)
        snapshot = copy.deepcopy(next(c["snapshot"] for c in sk["constraints"] if c["id"] == "origin"))
        before = copy.deepcopy(sk["points"])
        failed = sketch.drag(sk, end_point, 25, 0)
        self.assertFalse(failed["ok"])
        self.assertEqual(sk["points"], before)
        self.assertEqual(next(c["snapshot"] for c in sk["constraints"] if c["id"] == "origin"), snapshot)
        sketch.remove_constraints(sk, cid="origin")
        self.assertFalse(any(c["kind"] == "fix" for c in sk["constraints"]))

    def test_fix_captures_line_circle_and_spline_values(self):
        line_sk = sketch.empty_sketch()
        sketch.add_line(line_sk, (0, 0), (3, 4), "line")
        line_points = line_sk["lines"]["line"]
        sketch.add_constraint(line_sk, "fix", a="line", id="fixed_line")
        line_snapshot = copy.deepcopy(line_sk["constraints"][0]["snapshot"])
        line_sk["points"][line_points[0]] = [6, 7]
        self.solve(line_sk)
        for coordinate, expected in zip(line_sk["points"][line_points[0]], line_snapshot["points"][line_points[0]]):
            self.assertAlmostEqual(coordinate, expected, delta=TOL)
        sketch.remove_constraints(line_sk, cid="fixed_line")

        circle_sk = sketch.empty_sketch()
        sketch.add_circle(circle_sk, (1, 2), 3, "circle")
        sketch.add_constraint(circle_sk, "fix", a="circle", id="fixed_circle")
        circle_snapshot = copy.deepcopy(circle_sk["constraints"][0]["snapshot"])
        center_id = circle_sk["circles"]["circle"]["center"]
        circle_sk["points"][center_id] = [8, 9]
        circle_sk["circles"]["circle"]["r"] = 5
        self.solve(circle_sk)
        for coordinate, expected in zip(circle_sk["points"][center_id], circle_snapshot["points"][center_id]):
            self.assertAlmostEqual(coordinate, expected, delta=TOL)
        self.assertAlmostEqual(circle_sk["circles"]["circle"]["r"], circle_snapshot["radii"]["circle"], delta=TOL)

        spline_sk = sketch.empty_sketch()
        sketch.add_spline(spline_sk, [(0, 0), (1, 0), (2, 1), (3, 1)], closed=False, sid="spline")
        sketch.add_constraint(spline_sk, "fix", a="spline", id="fixed_spline")
        spline_snapshot = copy.deepcopy(spline_sk["constraints"][0]["snapshot"])
        spline_point = spline_sk["splines"]["spline"]["points"][0]
        spline_sk["points"][spline_point] = [4, 5]
        self.solve(spline_sk)
        for pid, point in spline_sk["points"].items():
            for coordinate, expected in zip(point, spline_snapshot["points"][pid]):
                self.assertAlmostEqual(coordinate, expected, delta=TOL)
        sketch.remove_constraints(spline_sk, entity="spline", kind="fix")
        self.assertFalse(spline_sk["constraints"])

    def test_curvature_g2_line_circle_and_open_spline_endpoints(self):
        line_sk = sketch.empty_sketch()
        sketch.add_spline(line_sk, [(0, 0), (1, 0), (2, 1), (3, 1)], closed=False, sid="s")
        sketch.add_line(line_sk, (0, 0), (5, 0), "l")
        sketch.add_constraint(line_sk, "curvature", a="s", b="l", endpoint="start", other_endpoint="start")
        self.solve(line_sk)
        position, tangent, curvature = endpoint_differential(line_sk, "s", "start")
        a, b = [line_sk["points"][pid] for pid in line_sk["lines"]["l"]]
        self.assertLessEqual(distance(position, a), TOL)
        direction = line_direction(line_sk, "l")
        self.assertLessEqual(abs(tangent[0] * direction[1] - tangent[1] * direction[0]), TOL)
        self.assertLessEqual(abs(curvature), TOL)

        circle_sk = sketch.empty_sketch()
        sketch.add_spline(circle_sk, [(0, 0), (1, 0), (2, -1), (3, -1)], closed=False, sid="s")
        sketch.add_circle(circle_sk, (0, 1), 1, "c")
        sketch.add_constraint(circle_sk, "curvature", a="s", b="c", endpoint="start")
        self.solve(circle_sk)
        position, tangent, curvature = endpoint_differential(circle_sk, "s", "start")
        center = circle_sk["points"][circle_sk["circles"]["c"]["center"]]
        self.assertAlmostEqual(distance(position, center), circle_sk["circles"]["c"]["r"], delta=TOL)
        self.assertAlmostEqual(curvature, 1 / circle_sk["circles"]["c"]["r"], delta=TOL)
        radial = (position[0] - center[0], position[1] - center[1])
        self.assertLessEqual(abs(tangent[0] * radial[0] + tangent[1] * radial[1]), TOL)

        clockwise = sketch.empty_sketch()
        sketch.add_spline(clockwise, [(0, 0), (1, 0), (2, 1), (3, 1)], closed=False, sid="s")
        sketch.add_circle(clockwise, (0, -1), 1, "c")
        sketch.add_constraint(clockwise, "curvature", a="s", b="c", endpoint="start")
        self.solve(clockwise)
        _position, _tangent, signed_curvature = endpoint_differential(clockwise, "s", "start")
        self.assertAlmostEqual(signed_curvature, -1 / clockwise["circles"]["c"]["r"], delta=TOL)

        join_cases = (
            (
                "start", "end",
                [(0, 0), (1, 0), (2, -0.25), (3, -0.4)],
                [(-2, 0.5), (-1, 0), (-1, 0), (0, 0)],
            ),
            (
                "end", "start",
                [(-2, 0.5), (-1, 0), (-1, 0), (0, 0)],
                [(0, 0), (1, 0), (2, 1), (3, -0.25)],
            ),
        )
        for source_endpoint, target_endpoint, source_points, target_points in join_cases:
            with self.subTest(source_endpoint=source_endpoint, target_endpoint=target_endpoint):
                pair = sketch.empty_sketch()
                sketch.add_spline(pair, source_points, closed=False, sid="source")
                sketch.add_spline(pair, target_points, closed=False, sid="target")
                initial_source = endpoint_differential(pair, "source", source_endpoint)
                initial_target = endpoint_differential(pair, "target", target_endpoint)
                self.assertLessEqual(distance(initial_source[0], initial_target[0]), TOL)
                initial_speeds = math.hypot(*initial_source[1]) * math.hypot(*initial_target[1])
                self.assertLessEqual(
                    abs(initial_source[1][0] * initial_target[1][1] - initial_source[1][1] * initial_target[1][0])
                    / initial_speeds,
                    TOL,
                )
                self.assertGreater(abs(initial_source[2] - initial_target[2]), 0.5)
                row = sketch.add_constraint(
                    pair, "curvature", a="source", b="target", endpoint=source_endpoint,
                    other_endpoint=target_endpoint, id="g2_join",
                )
                result = self.solve(pair)
                self.assertEqual(result["dof"], 12)
                self.assert_g2_join(pair, "source", source_endpoint, "target", target_endpoint)

                free_controls = pair["splines"]["source"]["points"]
                control = free_controls[-1] if source_endpoint == "start" else free_controls[0]
                old = pair["points"][control]
                dragged = sketch.drag(pair, control, old[0] + 0.1, old[1] + 0.04)
                self.assertTrue(dragged["ok"], dragged)
                self.assertEqual(dragged["dof"], 12)
                self.assertEqual(pair["constraints"][0], row)
                self.assert_g2_join(pair, "source", source_endpoint, "target", target_endpoint)

        non_aligned = sketch.empty_sketch()
        sketch.add_spline(non_aligned, join_cases[0][2], closed=False, sid="source")
        sketch.add_spline(non_aligned, [(-2, 0.5), (-1, 0.5), (-1, 0.5), (0, 0)], closed=False, sid="target")
        before_source = endpoint_differential(non_aligned, "source", "start")
        before_target = endpoint_differential(non_aligned, "target", "end")
        self.assertGreater(
            abs(before_source[1][0] * before_target[1][1] - before_source[1][1] * before_target[1][0]),
            1e-3,
        )
        self.assertGreater(abs(before_source[2] - before_target[2]), 0.5)
        sketch.add_constraint(
            non_aligned, "curvature", a="source", b="target", endpoint="start",
            other_endpoint="end", id="non_aligned_g2",
        )
        non_aligned_result = self.solve(non_aligned)
        self.assertEqual(non_aligned_result["dof"], 12)
        self.assert_g2_join(non_aligned, "source", "start", "target", "end")

        unsupported = sketch.empty_sketch()
        sketch.add_spline(unsupported, [(0, 0), (1, 0), (2, 1), (3, 1)], closed=False, sid="s")
        sketch.add_point(unsupported, 4, 4, "point")
        before_unsupported = copy.deepcopy(unsupported)
        with self.assertRaises(sketch.SolverError):
            sketch.add_constraint(unsupported, "curvature", a="s", b="point", endpoint="start")
        self.assertEqual(unsupported, before_unsupported)
        closed = sketch.empty_sketch()
        sketch.add_spline(closed, [(0, 0), (1, 0), (1, 1)], closed=True, sid="closed")
        sketch.add_line(closed, (0, 0), (2, 0), "line")
        with self.assertRaises(sketch.SolverError):
            sketch.add_constraint(closed, "curvature", a="closed", b="line", endpoint="start", other_endpoint="start")

    def test_catmull_rom_bezier_oracle_g2_and_reversed_chain_after_drag(self):
        source_points = [(0, 0), (1, 0), (2, -0.25), (3, -0.4)]
        target_points = [(-2, 0.5), (-1, 0), (-1, 0), (0, 0)]
        sk = sketch.empty_sketch()
        sketch.add_spline(sk, source_points, closed=False, sid="source")
        sketch.add_spline(sk, target_points, closed=False, sid="target")

        initial = compare_catmull_join(sk, "source", "start", "target", "end")
        self.assertLessEqual(initial["endpoint_distance_mm"], 1e-6)
        self.assertLessEqual(initial["direction_angle_rad"], 1e-4)
        self.assertGreater(initial["curvature_vector_difference_per_mm"], 1e-5)

        sketch.add_constraint(
            sk, "curvature", a="source", b="target", endpoint="start",
            other_endpoint="end", id="g2_oracle",
        )
        result = self.solve(sk)
        self.assertEqual(result["dof"], 12)

        def assert_oracle_g2(label):
            metrics = compare_catmull_join(sk, "source", "start", "target", "end")
            self.assertLessEqual(metrics["endpoint_distance_mm"], 1e-6, (label, metrics))
            self.assertLessEqual(metrics["direction_angle_rad"], 1e-4, (label, metrics))
            self.assertLessEqual(metrics["curvature_vector_difference_per_mm"], 1e-5, (label, metrics))
            source_bezier = catmull_rom_endpoint_bezier(sk, "source", "start")
            target_bezier = catmull_rom_endpoint_bezier(sk, "target", "end")
            reversed_metrics = compare_bezier_join(
                tuple(reversed(target_bezier)), "start",
                tuple(reversed(source_bezier)), "end",
            )
            self.assertLessEqual(reversed_metrics["endpoint_distance_mm"], 1e-6, (label, reversed_metrics))
            self.assertLessEqual(reversed_metrics["direction_angle_rad"], 1e-4, (label, reversed_metrics))
            self.assertLessEqual(
                reversed_metrics["curvature_vector_difference_per_mm"], 1e-5,
                (label, reversed_metrics),
            )
            return metrics, reversed_metrics

        assert_oracle_g2("solved")
        free_control = sk["splines"]["source"]["points"][-1]
        old = sk["points"][free_control]
        dragged = sketch.drag(sk, free_control, old[0] + 0.1, old[1] + 0.04)
        self.assertTrue(dragged["ok"], dragged)
        self.assertEqual(dragged["dof"], 12)
        assert_oracle_g2("after drag")

    def test_expression_parameters_dimensions_and_safe_rejection(self):
        sk = sketch.empty_sketch()
        sketch.add_line(sk, (0, 0), (4, 0), "line")
        sketch.set_parameter(sk, "width", "12")
        sketch.add_constraint(sk, "distance", a="line", expression="width / 2")
        self.solve(sk)
        self.assertAlmostEqual(distance(*[sk["points"][pid] for pid in sk["lines"]["line"]]), 6, delta=TOL)
        sketch.set_parameter(sk, "width", "20")
        self.assertAlmostEqual(distance(*[sk["points"][pid] for pid in sk["lines"]["line"]]), 10, delta=TOL)
        before = copy.deepcopy(sk)
        for name, expression in (("bad-name", "1"), ("while", "1"), ("x", "__import__('os')"), ("x", "width.foo"), ("x", "missing"), ("x", "1 / 0")):
            with self.assertRaises(sketch.SolverError):
                sketch.set_parameter(sk, name, expression)
            self.assertEqual(sk["parameters"], before["parameters"])
        sketch.set_parameter(sk, "a", "2")
        sketch.set_parameter(sk, "b", "a + 1")
        parameters = copy.deepcopy(sk["parameters"])
        with self.assertRaises(sketch.SolverError):
            sketch.set_parameter(sk, "a", "b + 1")
        self.assertEqual(sk["parameters"], parameters)
        with self.assertRaises(sketch.SolverError):
            sketch.add_constraint(sk, "distance", a="line", expression="undefined_name")
        with self.assertRaises(sketch.SolverError):
            sketch.remove_parameter(sk, "width")
        self.assertIn("width", sk["parameters"])

        unused_dependencies = sketch.empty_sketch()
        sketch.set_parameter(unused_dependencies, "a", "2")
        sketch.set_parameter(unused_dependencies, "b", "a + 1")
        before_delete = copy.deepcopy(unused_dependencies)
        with self.assertRaises(sketch.SolverError):
            sketch.remove_parameter(unused_dependencies, "a")
        self.assertEqual(unused_dependencies, before_delete)

        branching = sketch.empty_sketch()
        sketch.set_parameter(branching, "v0", "1")
        for level in range(1, 16):
            sketch.set_parameter(branching, f"v{level}", f"v{level - 1} + v{level - 1}")
        self.assertAlmostEqual(sketch.evaluate_expression(branching, "v15 + v15"), 65536)

        sketch.set_parameter(sk, "unused", "width * 2")
        sketch.remove_parameter(sk, "unused")
        self.assertNotIn("unused", sk["parameters"])

    def test_degenerate_nonfinite_and_invalid_references(self):
        sk = sketch.empty_sketch()
        with self.assertRaises(sketch.SolverError):
            sketch.add_point(sk, math.inf, 0)
        with self.assertRaises(sketch.SolverError):
            sketch.add_circle(sk, (0, 0), math.nan)
        sketch.add_point(sk, 0, 0, "p")
        sketch.add_point(sk, 0, 0, "q")
        sketch.add_line(sk, "p", "q", "zero")
        result = sketch.solve(sk)
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "degenerate")
        self.assertIsNone(result["residual"])
        with self.assertRaises(sketch.SolverError):
            sketch.add_constraint(sk, "parallel", a="missing", b="zero")
        with self.assertRaises(sketch.SolverError):
            sketch.add_constraint(sk, "distance", a="p", b="q", value=-1)
        with self.assertRaises(sketch.SolverError):
            sketch.add_constraint(sk, "distance", a="p", b="q", value=math.nan)
        with self.assertRaises(sketch.SolverError):
            sketch.add_constraint(sk, "fix", a="zero", target=[0, 0])
        ambiguous = sketch.empty_sketch()
        sketch.add_point(ambiguous, 0, 0, "l1")
        with self.assertRaises(sketch.SolverError):
            sketch.add_line(ambiguous, (1, 0), (2, 0), "l1")
        self.assertEqual(set(ambiguous["points"]), {"l1"})

        reopened_ids = sketch.empty_sketch()
        sketch.add_line(reopened_ids, (0, 0), (2, 0), "line")
        sketch.add_constraint(reopened_ids, "horizontal", a="line", id="c1")
        reopened_ids = json.loads(json.dumps(reopened_ids))
        reopened_ids.pop("_next", None)
        generated = sketch.add_constraint(reopened_ids, "vertical", a="line")
        self.assertNotEqual(generated["id"], "c1")
        self.assertEqual(len({c["id"] for c in reopened_ids["constraints"]}), 2)

        kind_change = sketch.empty_sketch()
        sketch.add_line(kind_change, (0, 0), (2, 0), "line")
        sketch.add_constraint(kind_change, "distance", a="line", value=2, id="dimension")
        before_kind_change = copy.deepcopy(kind_change)
        with self.assertRaises(sketch.SolverError):
            sketch.update_constraint(kind_change, "dimension", {"kind": "horizontal"})
        self.assertEqual(kind_change, before_kind_change)

    def test_conflicting_dimensions_and_40_by_20_rectangle(self):
        rect = sketch.rectangle(0, 0, 40, 20, constrained=False)
        for lid, value in (("l0", 40), ("l1", 20), ("l2", 40), ("l3", 20)):
            sketch.add_constraint(rect, "distance", a=lid, value=value, id=f"dim_{lid}")
        for lid, kind in (("l0", "horizontal"), ("l2", "horizontal"), ("l1", "vertical"), ("l3", "vertical")):
            sketch.add_constraint(rect, kind, a=lid, id=f"{kind}_{lid}")
        sketch.add_constraint(rect, "angle", a="l0", b="l1", value=90, id="right_angle")
        sketch.add_constraint(rect, "fix", a="p0", target=[0, 0], id="origin")
        result = self.solve(rect)
        self.assertEqual(result["status"], "solved")
        self.assertEqual(result["dof"], 0)
        for lid, expected in (("l0", 40), ("l1", 20), ("l2", 40), ("l3", 20)):
            self.assertAlmostEqual(distance(*[rect["points"][pid] for pid in rect["lines"][lid]]), expected, delta=TOL)
        u, v = line_direction(rect, "l0"), line_direction(rect, "l1")
        self.assertAlmostEqual(math.degrees(math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1])), 90, delta=TOL)
        self.assertIn("right_angle", result["redundant_constraint_ids"])

        conflict = sketch.empty_sketch()
        sketch.add_line(conflict, (0, 0), (4, 0), "line")
        sketch.add_constraint(conflict, "distance", a="line", value=4, id="existing")
        sketch.add_constraint(conflict, "distance", a="line", value=3, id="new")
        result = sketch.solve(conflict)
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "overconstrained")
        self.assertEqual(set(result["conflict_constraint_ids"]), {"existing", "new"})
        self.assertIsNotNone(result["conflict_analysis"])

    def test_session_rollback_save_reload_undo_redo_and_parameters(self):
        session = Session()
        session.sketch_action("line", {"a": [0, 0], "b": [4, 0]})
        node_id = session.dag.sketch_node_id()
        sk = session.dag.nodes[node_id].params
        line_id, ends = list(sk["lines"].items())[-1]
        session.sketch_action("constrain", {"kind": "distance", "a": line_id, "value": 4, "id": "length"})
        before = {
            "params": copy.deepcopy(session.dag.nodes[node_id].params),
            "history": copy.deepcopy(session.dag.to_list()),
            "undo": copy.deepcopy(session.undo_stack),
            "redo": copy.deepcopy(session.redo_stack),
        }
        rejected = session.sketch_action("constrain", {"kind": "distance", "a": line_id, "value": 3, "id": "conflict"})
        self.assertFalse(rejected["ok"])
        self.assertEqual(set(rejected["sketch_diagnostics"]["conflict_constraint_ids"]), {"length", "conflict"})
        self.assertEqual(session.dag.nodes[node_id].params, before["params"])
        self.assertEqual(session.dag.to_list(), before["history"])
        self.assertEqual(session.undo_stack, before["undo"])
        self.assertEqual(session.redo_stack, before["redo"])

        session.sketch_action("set_parameter", {"name": "width", "expression": "20"})
        session.sketch_action("update_constraint", {"id": "length", "expression": "width / 2"})
        session.sketch_action("fix_origin", {"id": ends[0]})
        accepted = session.dag.current_sketch()
        fix = next(con for con in accepted["constraints"] if con["kind"] == "fix")
        captured = copy.deepcopy(fix["snapshot"])
        document = session.save_document()
        reopened = Session()
        reopened.load_document(json.loads(json.dumps(document)))
        reopened_sketch = reopened.dag.current_sketch()
        self.assertEqual(reopened_sketch["parameters"], {"width": "20"})
        self.assertEqual(next(con["snapshot"] for con in reopened_sketch["constraints"] if con["kind"] == "fix"), captured)
        dimension = next(con for con in reopened_sketch["constraints"] if con["id"] == "length")
        self.assertEqual(dimension["expression"], "width / 2")
        self.assertAlmostEqual(distance(*[reopened_sketch["points"][pid] for pid in reopened_sketch["lines"][line_id]]), 10, delta=TOL)

        geometry_before_edit = copy.deepcopy(reopened_sketch["points"])
        reopened.sketch_action("update_parameter", {"name": "width", "expression": "24"})
        self.assertAlmostEqual(distance(*[reopened.dag.current_sketch()["points"][pid] for pid in reopened.dag.current_sketch()["lines"][line_id]]), 12, delta=TOL)
        self.assertTrue(reopened.undo_stack)
        reopened.undo()
        self.assertEqual(reopened.dag.current_sketch()["points"], geometry_before_edit)
        reopened.redo()
        self.assertAlmostEqual(distance(*[reopened.dag.current_sketch()["points"][pid] for pid in reopened.dag.current_sketch()["lines"][line_id]]), 12, delta=TOL)

    def test_failed_parameter_update_preserves_geometry_history_and_diagnostics(self):
        session = Session()
        session.sketch_action("line", {"a": [0, 0], "b": [4, 0]})
        node_id = session.dag.sketch_node_id()
        line_id = list(session.dag.nodes[node_id].params["lines"])[-1]
        session.sketch_action("set_parameter", {"name": "width", "expression": "20"})
        session.sketch_action("constrain", {
            "kind": "distance", "a": line_id, "expression": "width / 2", "id": "expression_length"
        })
        session.sketch_action("constrain", {"kind": "distance", "a": line_id, "value": 10, "id": "fixed_length"})
        before = {
            "params": copy.deepcopy(session.dag.nodes[node_id].params),
            "history": copy.deepcopy(session.dag.to_list()),
            "undo": copy.deepcopy(session.undo_stack),
            "redo": copy.deepcopy(session.redo_stack),
        }
        rejected = session.sketch_action("update_parameter", {"name": "width", "expression": "22"})
        self.assertFalse(rejected["ok"])
        self.assertEqual(set(rejected["sketch_diagnostics"]["conflict_constraint_ids"]), {
            "expression_length", "fixed_length"
        })
        self.assertEqual(session.dag.nodes[node_id].params, before["params"])
        self.assertEqual(session.dag.to_list(), before["history"])
        self.assertEqual(session.undo_stack, before["undo"])
        self.assertEqual(session.redo_stack, before["redo"])
        self.assertAlmostEqual(distance(*[
            rejected["sketch"]["points"][pid] for pid in rejected["sketch"]["lines"][line_id]
        ]), 10, delta=TOL)


class SketchFeatureReplayTests(unittest.TestCase):
    def test_sketch_actions_replay_extrusion_and_revolution_from_source_node(self):
        cases = (
            ("sketch_extrude", parameterized_rectangle(10), "width", "12"),
            (
                "sketch_revolve",
                parameterized_rectangle(
                    2,
                    10,
                    x=1,
                    name="outer",
                    plane=sketch.default_revolve_sketch()["plane"],
                ),
                "outer",
                "3",
            ),
        )
        for operation, profile, parameter, value in cases:
            with self.subTest(operation=operation):
                session = Session()
                session.apply("sketch", profile)
                source_id = session.dag.sketch_node_id()
                session.apply(operation, {"distance": 2.0, "new_body": True})
                feature_id = session.dag.order[-1]
                feature = session.dag.nodes[feature_id]
                self.assertEqual(feature.params["source_sketch_id"], source_id)
                before = session.dag.bodies[feature_id].volume()

                feature.params["sketch"]["parameters"][parameter] = "stale"
                self.assertEqual(session.dag.current_sketch()["parameters"][parameter], str(
                    10 if operation == "sketch_extrude" else 2
                ))
                result = session.sketch_action(
                    "set_parameter", {"name": parameter, "expression": value}
                )

                self.assertTrue(result["ok"], result.get("error"))
                self.assertEqual(session.dag.current_sketch()["parameters"][parameter], value)
                self.assertEqual(
                    session.dag.nodes[feature_id].params["sketch"]["parameters"][parameter],
                    value,
                )
                self.assertEqual(session.dag.nodes[feature_id].params["source_sketch_id"], source_id)
                self.assertNotEqual(session.dag.bodies[feature_id].volume(), before)

    def test_sync_stops_at_next_sketch_and_preserves_unmatched_inline_snapshot(self):
        dag = HistoryDAG()
        first_source = dag.add("sketch", parameterized_rectangle(10)).id
        first_extrusion = dag.add(
            "sketch_extrude", {"distance": 2.0, "new_body": True}
        ).id
        dag.nodes[first_extrusion].params.pop("source_sketch_id")

        second_source = dag.add(
            "sketch", parameterized_rectangle(4, name="width_b")
        ).id
        second_extrusion = dag.add(
            "sketch_extrude", {"distance": 2.0, "new_body": True}
        ).id
        inline_profile = parameterized_rectangle(6, name="inline_width")
        explicit_extrusion = dag.add(
            "sketch_extrude",
            {"distance": 2.0, "new_body": True, "sketch": inline_profile},
        ).id
        self.assertNotIn("source_sketch_id", dag.nodes[explicit_extrusion].params)

        updated_first = copy.deepcopy(dag.nodes[first_source].params)
        sketch.set_parameter(updated_first, "width", "12")
        dag.edit(first_source, updated_first)
        self.assertEqual(
            dag.nodes[first_extrusion].params["sketch"]["parameters"]["width"], "12"
        )
        self.assertEqual(dag.nodes[first_extrusion].params["source_sketch_id"], first_source)
        self.assertEqual(
            dag.nodes[second_extrusion].params["sketch"]["parameters"]["width_b"], "4"
        )
        self.assertEqual(
            dag.nodes[explicit_extrusion].params["sketch"]["parameters"]["inline_width"], "6"
        )

        updated_second = copy.deepcopy(dag.nodes[second_source].params)
        sketch.set_parameter(updated_second, "width_b", "5")
        dag.edit(second_source, updated_second)
        self.assertEqual(
            dag.nodes[second_extrusion].params["sketch"]["parameters"]["width_b"], "5"
        )
        self.assertEqual(
            dag.nodes[explicit_extrusion].params["sketch"]["parameters"]["inline_width"], "6"
        )
        self.assertAlmostEqual(dag.bodies[first_extrusion].volume(), 96.0, places=6)
        self.assertAlmostEqual(dag.bodies[second_extrusion].volume(), 40.0, places=6)
        self.assertAlmostEqual(dag.bodies[explicit_extrusion].volume(), 48.0, places=6)

    def test_source_sketch_reference_must_be_earlier_and_in_current_sketch_segment(self):
        dag = HistoryDAG()
        dag.add("sketch", parameterized_rectangle(10))
        dag.add("sketch_extrude", {"distance": 2.0, "new_body": True})
        definitions = dag.to_list()

        dangling = copy.deepcopy(definitions)
        dangling[1]["params"]["source_sketch_id"] = "missing"
        with self.assertRaises(HistoryReplayError):
            HistoryDAG().load_definitions(dangling)

        future = copy.deepcopy(definitions)
        future[1]["params"]["source_sketch_id"] = "n99"
        future.append({
            "id": "n99",
            "op": "sketch",
            "params": parameterized_rectangle(3),
            "query": None,
            "parents": ["n2"],
        })
        with self.assertRaises(HistoryReplayError):
            HistoryDAG().load_definitions(future)

        crossed = copy.deepcopy(definitions)
        crossed.insert(1, {
            "id": "next_sketch",
            "op": "sketch",
            "params": parameterized_rectangle(3),
            "query": None,
            "parents": ["n1"],
        })
        crossed[2]["parents"] = ["next_sketch"]
        crossed[2]["params"]["source_sketch_id"] = "n1"
        with self.assertRaises(HistoryReplayError):
            HistoryDAG().load_definitions(crossed)

    def test_source_metadata_add_edit_and_rebuild_validate_before_geometry(self):
        empty = HistoryDAG()
        before_add = copy.deepcopy(empty.to_list())
        with patch.object(
            empty.safe, "sweep_sketch_regions", side_effect=AssertionError("geometry ran")
        ):
            with self.assertRaisesRegex(HistoryReplayError, "invalid source sketch reference"):
                empty.add("sketch_extrude", {"source_sketch_id": None})
        self.assertEqual(empty.to_list(), before_add)
        self.assertEqual(empty.order, [])
        self.assertEqual(empty.bodies, {})

        dag = HistoryDAG()
        source_id = dag.add("sketch", parameterized_rectangle(10)).id
        feature_id = dag.add(
            "sketch_extrude", {"distance": 2.0, "new_body": True}
        ).id
        before_edit = copy.deepcopy(dag.to_list())
        before_volume = dag.bodies[feature_id].volume()
        with patch.object(
            dag.safe, "sweep_sketch_regions", side_effect=AssertionError("geometry ran")
        ):
            with self.assertRaisesRegex(HistoryReplayError, "invalid source sketch reference"):
                dag.edit(feature_id, {"source_sketch_id": "missing"})
        self.assertEqual(dag.to_list(), before_edit)
        self.assertAlmostEqual(dag.bodies[feature_id].volume(), before_volume, places=6)

        dag.nodes[feature_id].params["source_sketch_id"] = "missing"
        with self.assertRaisesRegex(HistoryReplayError, "invalid source sketch reference"):
            dag.rebuild()
        self.assertAlmostEqual(dag.bodies[feature_id].volume(), before_volume, places=6)
        dag.nodes[feature_id].params["source_sketch_id"] = source_id

    def test_valid_source_metadata_survives_history_save_and_reopen(self):
        dag = HistoryDAG()
        source_id = dag.add("sketch", parameterized_rectangle(10)).id
        feature_id = dag.add(
            "sketch_extrude", {"distance": 2.0, "new_body": True}
        ).id
        definitions = copy.deepcopy(dag.to_list())

        reopened = HistoryDAG()
        reopened.load_definitions(definitions)
        self.assertEqual(reopened.nodes[feature_id].params["source_sketch_id"], source_id)
        self.assertAlmostEqual(reopened.bodies[feature_id].volume(), 80.0, places=6)

    def test_current_sketch_uses_snapshot_only_when_no_source_node_exists(self):
        dag = HistoryDAG()
        inline_profile = parameterized_rectangle(6, name="inline_width")
        dag.add(
            "sketch_extrude",
            {"distance": 2.0, "new_body": True, "sketch": inline_profile},
        )
        self.assertIsNone(dag.sketch_node_id())
        self.assertEqual(
            dag.current_sketch()["parameters"]["inline_width"], "6"
        )

    def test_invalid_downstream_geometry_rolls_back_document_and_history_stacks(self):
        session = Session()
        session.apply("sketch", parameterized_rectangle(10))
        source_id = session.dag.sketch_node_id()
        session.apply("sketch_extrude", {"distance": 2.0, "new_body": True})
        session.sketch_action("set_parameter", {"name": "width", "expression": "11"})
        session.undo()
        before_document = session.save_document()
        before_undo = copy.deepcopy(session.undo_stack)
        before_redo = copy.deepcopy(session.redo_stack)
        before_volume = session.dag.bodies[session.dag.active_body_id].volume()

        with patch.object(
            session.dag.safe,
            "sweep_sketch_regions",
            side_effect=ValueError("invalid downstream geometry"),
        ):
            with self.assertRaisesRegex(HistoryReplayError, "invalid downstream geometry"):
                session.sketch_action(
                    "set_parameter", {"name": "width", "expression": "12"}
                )

        self.assertEqual(session.save_document(), before_document)
        self.assertEqual(session.undo_stack, before_undo)
        self.assertEqual(session.redo_stack, before_redo)
        self.assertEqual(session.dag.nodes[source_id].params["parameters"]["width"], "10")
        self.assertAlmostEqual(
            session.dag.bodies[session.dag.active_body_id].volume(), before_volume, places=6
        )


if __name__ == "__main__":
    unittest.main()
