from __future__ import annotations

import copy
import json
import math
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "scripts" / "phase1"))

import sketch
import sketch_profiles as profiles
import sketch_tools as tools
from viewer import HistoryDAG, Session


def bezier_differential(points, endpoint):
    p = np.array(points, dtype=np.longdouble)
    n = len(p)-1
    i = 0 if endpoint == "start" else -1
    d = n*np.diff(p, axis=0)[i]
    dd = n*(n-1)*np.diff(p, n=2, axis=0)[i]
    length = np.sqrt(np.dot(d, d))
    return p[i], d/length, np.linalg.det(np.array([d, dd], dtype=float))/float(length)**3


class ExactCurveEditingTests(unittest.TestCase):
    def assertPoint(self, actual, expected):
        np.testing.assert_allclose(actual, expected, rtol=1e-9, atol=1e-10)

    def assertIntersections(self, sk, first, second, expected):
        for a, b in ((first, second), (second, first)):
            with patch.object(tools, "sample_entity_uv", side_effect=AssertionError("sampled intersection")):
                points = sorted(tools._intersections(sk, a, b))
            self.assertEqual(len(points), len(expected), points)
            for actual, target in zip(points, sorted(expected)):
                self.assertPoint(actual, target)

    def test_line_ellipse_analytic_intersections(self):
        sk = sketch.empty_sketch()
        e = tools.ellipse(sk, (0, 0), (5, 0), (0, 3))
        line = tools.line(sk, (-6, 1), (6, 1))
        x = 5*math.sqrt(8/9)
        self.assertIntersections(sk, line, e, [(-x, 1), (x, 1)])

    def test_circle_conic_analytic_intersections(self):
        sk = sketch.empty_sketch()
        q = tools.conic(sk, (-2, 4), (2, 4), (0, -4), .5)
        c = tools.circle_center_diameter(sk, (0, 0), 2*math.sqrt(2))
        self.assertIntersections(sk, c, q, [(-1, 1), (1, 1)])

    def test_spline_line_three_known_roots(self):
        sk = sketch.empty_sketch()
        sid = tools.spline_control(sk, [(0, -1), (1, 2), (2, -2), (3, 1)])
        line = tools.line(sk, (-1, 0), (4, 0))
        roots = [(7-math.sqrt(21))/14, .5, (7+math.sqrt(21))/14]
        self.assertIntersections(sk, sid, line, [(3*t, 0) for t in roots])

    def test_tangency_empty_and_arc_domain(self):
        sk = sketch.empty_sketch()
        e = tools.ellipse(sk, (0, 0), (5, 0), (0, 3))
        tangent = tools.line(sk, (-6, 3), (6, 3))
        missing = tools.line(sk, (-6, 4), (6, 4))
        self.assertIntersections(sk, e, tangent, [(0, 3)])
        self.assertIntersections(sk, e, missing, [])
        sk = sketch.empty_sketch()
        e = tools.ellipse(sk, (0, 0), (5, 0), (0, 3))
        cutter = tools.line(sk, (-5, 0), (5, 0))
        piece = tools.trim(sk, e, (0, 3))[0]
        top = tools.line(sk, (-6, 1), (6, 1))
        self.assertIntersections(sk, piece, top, [])
        self.assertIntersections(sk, piece, cutter, [(-5, 0), (5, 0)])

    def test_extend_line_to_each_exact_curve(self):
        for kind in ("ellipse", "conic", "spline"):
            with self.subTest(kind=kind):
                sk = sketch.empty_sketch()
                line = tools.line(sk, (-6, 1), (-5.5, 1))
                if kind == "ellipse":
                    tools.ellipse(sk, (0, 0), (5, 0), (0, 3))
                    expected = (-5*math.sqrt(8/9), 1)
                elif kind == "conic":
                    tools.conic(sk, (-2, 4), (2, 4), (0, -4), .5)
                    expected = (-1, 1)
                else:
                    tools.spline_control(sk, [(0, 0), (1, 2), (2, 0)])
                    expected = (1, 1)
                with patch.object(tools, "sample_entity_uv", side_effect=AssertionError("sampled extension")):
                    tools.extend(sk, line)
                self.assertPoint(tools.line_points(sk, line)[1], expected)

    def test_trim_ellipse_preserves_exact_arc_and_extrusion(self):
        sk = sketch.empty_sketch()
        e = tools.ellipse(sk, (0, 0), (5, 0), (0, 3))
        tools.line(sk, (-5, 0), (5, 0))
        with patch.object(tools, "sample_entity_uv", side_effect=AssertionError("sampled trim")):
            piece = tools.trim(sk, e, (0, 4))[0]
        self.assertNotIn(e, sk["ellipses"])
        row = sk["ellipses"][piece]
        self.assertIn("start", row)
        self.assertPoint(sk["points"][row["start"]], (-5, 0))
        self.assertPoint(sk["points"][row["end"]], (5, 0))
        points = tools.sample_entity_uv(sk, piece)
        self.assertAlmostEqual(min(p[1] for p in points), -3, places=9)
        curve = profiles.curve_geometry(sk, piece)[0]
        self.assertIn("Ellipse", type(curve).__name__)
        dag = HistoryDAG()
        dag.add("sketch", sk)
        feature = dag.add("sketch_extrude", {"distance": 2}).id
        self.assertTrue(math.isclose(dag.bodies[feature].volume(), math.pi*15, rel_tol=1e-9))
        reopened = HistoryDAG()
        reopened.load_definitions(json.loads(json.dumps(dag.to_list())))
        self.assertAlmostEqual(reopened.bodies[feature].volume(), dag.bodies[feature].volume(), places=9)

    def test_trim_rational_conic_preserves_exact_subsegment_and_rho(self):
        sk = sketch.empty_sketch()
        q = tools.conic(sk, (-2, 0), (2, 0), (0, 4), .75)
        for x in (-4/7, 4/7):
            tools.line(sk, (x, -1), (x, 4))
        pieces = tools.trim(sk, q, (0, 3))
        self.assertEqual(len(pieces), 2)
        self.assertNotIn(q, sk["conics"])
        expected_rho = 3/(3+math.sqrt(7))
        for eid in pieces:
            row = sk["conics"][eid]
            self.assertAlmostEqual(row["rho"], expected_rho, places=10)
            for p in tools.sample_entity_uv(sk, eid, samples=12):
                # Eliminate the original rational parameter: this hyperbola has
                # (y-4.5)^2/2.25-x^2/.5 = 1.
                self.assertAlmostEqual((p[1]-4.5)**2/2.25-p[0]**2/.5, 1., places=9)
        first = sk["conics"][pieces[0]]
        self.assertPoint(sk["points"][first["start"]], (-2, 0))
        self.assertPoint(sk["points"][first["end"]], (-4/7, 18/7))

    def test_trim_spline_preserves_knots_and_shape(self):
        sk = sketch.empty_sketch()
        sid = tools.spline_control(sk, [(0, -1), (1, 2), (2, -2), (3, 1)])
        original = copy.deepcopy(sk)
        tools.line(sk, (-1, 0), (4, 0))
        pick = profiles.curve_point(sk, sid, .3)
        pieces = tools.trim(sk, sid, pick)
        first_root = (7-math.sqrt(21))/14
        self.assertEqual(len(pieces), 2)
        for eid, (a, b) in zip(pieces, ((0., first_root), (.5, 1.))):
            row = sk["splines"][eid]
            self.assertEqual(row["kind"], "control")
            self.assertEqual(row["degree"], 3)
            self.assertIn("knots", row)
            for i in range(17):
                self.assertPoint(profiles.curve_point(sk, eid, i/16),
                                 profiles.curve_point(original, sid, a+(b-a)*i/16))
            samples = sketch.sample_spline_uv(sk, eid)
            self.assertPoint(samples[0], profiles.curve_point(sk, eid, 0))
            self.assertPoint(samples[-1], profiles.curve_point(sk, eid, 1))

    def test_closed_fit_trim_across_parameter_seam_stays_exact(self):
        sk = sketch.default_spline_sketch()
        original = copy.deepcopy(sk)
        tools.line(sk, (0, 2), (6, 2))
        piece = tools.trim(sk, "s0", (3, 4))[0]
        self.assertFalse(sk["splines"][piece]["closed"])
        for i in range(21):
            self.assertPoint(profiles.curve_point(sk, piece, i/20),
                             profiles.curve_point(original, "s0", i/40))

    def test_split_does_not_snap_to_nearby_unrelated_point(self):
        sk = sketch.empty_sketch()
        q = tools.conic(sk, (-2, 4), (2, 4), (0, -4), .5)
        near = tools.sketch_point(sk, (-1+5e-9, 1))
        pieces = tools.break_curve(sk, q, (-1, 1))
        row = sk["conics"][pieces[0]]
        self.assertNotEqual(row["end"], near)
        self.assertAlmostEqual(sk["points"][row["end"]][0], -1, places=12)
        self.assertAlmostEqual(sk["points"][row["end"]][1], 1, places=12)

    def test_split_does_not_snap_to_nearby_spline_knot(self):
        sk = sketch.empty_sketch()
        sid = tools.spline_fit(sk, [(0, 0), (1, 3), (3, 4), (5, 0)])
        parameter = 1+2e-10
        at = profiles.curve_point(sk, sid, parameter/3)
        piece = tools.break_curve(sk, sid, at)[0]
        self.assertAlmostEqual(sk["splines"][piece]["knots"][-1], parameter, places=13)
        self.assertAlmostEqual(profiles.curve_point(sk, piece, 1)[0], at[0], places=12)
        self.assertAlmostEqual(profiles.curve_point(sk, piece, 1)[1], at[1], places=12)

    def test_malformed_exact_spline_metadata_is_rejected(self):
        sk = sketch.empty_sketch()
        sid = tools.spline_control(sk, [(0, 0), (1, 3), (3, 4), (5, 0)])
        for knots, mults, degree in (([], [], 3), ([0, 1], [4, 4], 1),
                                     ([0, math.nan], [4, 4], 3)):
            sk["splines"][sid].update(knots=knots, multiplicities=mults, degree=degree)
            with self.assertRaisesRegex(tools.SolverError, "invalid exact spline knots"):
                tools.validate_entities(sk)

    def test_break_ellipse_conic_and_spline_by_exact_projection(self):
        for kind in ("ellipse", "conic", "fit", "control", "bezier", "blend"):
            with self.subTest(kind=kind):
                sk = sketch.empty_sketch()
                if kind == "ellipse":
                    eid = tools.ellipse(sk, (0, 0), (5, 0), (0, 3))
                    collection = "ellipses"
                elif kind == "conic":
                    eid = tools.conic(sk, (-2, 0), (2, 0), (0, 4), .7)
                    collection = "conics"
                else:
                    points = [(0, 0), (1, 3), (3, 4), (5, 3), (6, 1), (7, 0)]
                    eid = tools.spline_fit(sk, points) if kind == "fit" else tools.spline_control(sk, points)
                    sk["splines"][eid]["kind"] = kind
                    collection = "splines"
                at = profiles.curve_point(sk, eid, .37)
                original = copy.deepcopy(sk)
                pieces = tools.break_curve(sk, eid, at)
                self.assertEqual(len(pieces), 2)
                self.assertNotIn(eid, sk[collection])
                for pid in pieces:
                    self.assertIn(pid, sk[collection])
                self.assertPoint(profiles.curve_point(sk, pieces[0], 1), at)
                self.assertPoint(profiles.curve_point(sk, pieces[1], 0), at)
                if kind != "conic":
                    for i in range(11):
                        self.assertPoint(profiles.curve_point(sk, pieces[0], i/10),
                                         profiles.curve_point(original, eid, .37*i/10))

    def test_multi_span_fit_segments_and_solver_differentials(self):
        sk = sketch.empty_sketch()
        sid = tools.spline_fit(sk, [(0, 0), (1, 3), (3, 2), (5, 4), (7, 0)])
        original = copy.deepcopy(sk)
        pieces = tools.break_curve(sk, sid, profiles.curve_point(sk, sid, .63))
        for eid, (a, b) in zip(pieces, ((0., .63), (.63, 1.))):
            for i in range(21):
                self.assertPoint(profiles.curve_point(sk, eid, i/20),
                                 profiles.curve_point(original, sid, a+(b-a)*i/20))
            system = sketch.to_system(sk)
            _, index = system._var_index()
            for endpoint in ("start", "end"):
                p, d, k = system._spline_kinematics(eid, endpoint, system._pack(), index)
                expected = profiles.differential(sk, eid, endpoint)
                self.assertPoint(p, expected[0])
                self.assertPoint(np.array(d)/np.linalg.norm(d), expected[1])
                self.assertTrue(math.isclose(k, expected[2], rel_tol=1e-9, abs_tol=1e-10))

    def test_trimmed_ellipse_mirror_retains_arc_orientation(self):
        sk = sketch.empty_sketch()
        e = tools.ellipse(sk, (0, 0), (5, 0), (0, 3))
        tools.line(sk, (-5, 0), (5, 0))
        arc = tools.trim(sk, e, (0, 3))[0]
        axis = tools.line(sk, (0, -5), (0, 5))
        copied = tools.mirror(sk, [arc], axis)[0]
        self.assertFalse(sk["ellipses"][copied]["ccw"])
        for t in (0, .25, .5, .75, 1):
            p = profiles.curve_point(sk, arc, t)
            self.assertPoint(profiles.curve_point(sk, copied, t), (-p[0], p[1]))

    def test_blend_ellipse_conic_and_elliptical_arcs_g2(self):
        for source in ("ellipse", "conic", "elliptical_arc"):
            for first_endpoint, second_endpoint in (("end", "start"), ("start", "end")):
                with self.subTest(source=source, first=first_endpoint):
                    sk = sketch.empty_sketch()
                    if source == "conic":
                        first = tools.conic(sk, (-2, 0), (2, 0), (0, 4), .7)
                    else:
                        first = tools.ellipse(sk, (0, 0), (4, 0), (0, 2))
                        if source == "elliptical_arc":
                            first = tools.break_curve(sk, first, (0, 2))[0]
                    second = tools.conic(sk, (10, 3), (13, 4), (12, 7), .6)
                    blend = tools.blend_curve(sk, first, second, first_endpoint, second_endpoint)
                    controls = [sk["points"][p] for p in sk["splines"][blend]["points"]]
                    for endpoint, source_id, source_endpoint, reverse in (
                            ("start", first, first_endpoint, first_endpoint == "start"),
                            ("end", second, second_endpoint, second_endpoint == "end")):
                        p, d, k = bezier_differential(controls, endpoint)
                        expected_p, expected_d, expected_k = profiles.differential(sk, source_id, source_endpoint)
                        sign = -1 if reverse else 1
                        self.assertPoint(p, expected_p)
                        self.assertPoint(d, np.array(expected_d)*sign)
                        self.assertTrue(math.isclose(k, expected_k*sign, rel_tol=1e-9, abs_tol=1e-12),
                                        (k, expected_k*sign))

    def test_conic_and_ellipse_endpoint_curvature_matches_analytic_values(self):
        sk = sketch.empty_sketch()
        e = tools.ellipse(sk, (0, 0), (5, 0), (0, 3))
        self.assertAlmostEqual(profiles.differential(sk, e, "start")[2], 5/9, places=12)
        q = tools.conic(sk, (-2, 4), (2, 4), (0, -4), .5)
        for endpoint, x in (("start", -2), ("end", 2)):
            p, d, k = profiles.differential(sk, q, endpoint)
            self.assertPoint(p, (x, 4))
            self.assertPoint(d, np.array((1, 2*x))/math.sqrt(1+4*x*x))
            self.assertTrue(math.isclose(k, 2/(1+4*x*x)**1.5, rel_tol=1e-12))

    def test_new_pieces_payload_save_reopen_undo_redo(self):
        sk = sketch.empty_sketch()
        e = tools.ellipse(sk, (0, 0), (5, 0), (0, 3))
        q = tools.conic(sk, (10, 0), (14, 0), (12, 4), .7)
        sid = tools.spline_fit(sk, [(20, 0), (21, 3), (23, 4), (25, 0)])
        for eid in (e, q, sid):
            tools.break_curve(sk, eid, profiles.curve_point(sk, eid, .37))
        session = Session()
        session.apply("sketch", sk)
        expected = session.payload()["sketch"]
        session.sketch_action("sketch_point", {"p": [30, 30]})
        session.undo()
        self.assertEqual(session.payload()["sketch"], expected)
        session.redo()
        reopened = Session()
        reopened.load_document(json.loads(json.dumps(session.save_document())))
        self.assertEqual(reopened.payload()["sketch"], session.payload()["sketch"])

    def test_invalid_and_empty_operations_are_transactional(self):
        for kind in ("ellipse", "conic", "spline"):
            sk = sketch.empty_sketch()
            if kind == "ellipse":
                eid = tools.ellipse(sk, (0, 0), (5, 0), (0, 3))
            elif kind == "conic":
                eid = tools.conic(sk, (-2, 0), (2, 0), (0, 4), .7)
            else:
                eid = tools.spline_control(sk, [(0, 0), (1, 2), (3, 0)])
            before = copy.deepcopy(sk)
            with self.assertRaises(tools.SolverError):
                tools.break_curve(sk, eid, (100, 100))
            self.assertEqual(sk, before)
            with self.assertRaises(tools.SolverError):
                tools.break_curve(sk, eid)
            self.assertEqual(sk, before)
        sk = sketch.empty_sketch()
        line = tools.line(sk, (0, 0), (1, 0))
        before = copy.deepcopy(sk)
        with self.assertRaises(tools.SolverError):
            tools.extend(sk, line)
        self.assertEqual(sk, before)

    def test_legacy_omitted_defaults_and_explicit_defaults_preserve_document_hashes(self):
        for include_defaults in (False, True):
            sk = sketch.rectangle(0, 0, 4, 3)
            optional = ("arcs", "ellipses", "conics", "texts", "construction", "centerlines", "tool_parameters")
            if not include_defaults:
                for key in optional:
                    sk.pop(key, None)
            session = Session()
            session.apply("sketch", sk)
            persisted = session.save_document()
            params = next(n["params"] for n in persisted["history"] if n["op"] == "sketch")
            self.assertEqual(all(k in params for k in optional), include_defaults)
            reopened = Session()
            reopened.load_document(json.loads(json.dumps(persisted)))
            self.assertEqual(reopened.save_document(), persisted)


if __name__ == "__main__":
    unittest.main()
