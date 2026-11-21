from __future__ import annotations

import copy
import json
import math
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
from OCP.BRepGProp import BRepGProp
from OCP.Geom import Geom_BezierCurve
from OCP.GeomAbs import GeomAbs_BSplineCurve, GeomAbs_Cylinder, GeomAbs_Ellipse, GeomAbs_SurfaceOfExtrusion, GeomAbs_Torus
from OCP.GProp import GProp_GProps
from OCP.NCollection import NCollection_Utf8String
from OCP.StdPrs import StdPrs_BRepTextBuilder
from OCP.TColgp import TColgp_Array1OfPnt
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Pnt, gp_Vec
from scipy.integrate import quad

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "scripts" / "phase0"))
sys.path.insert(0, str(ROOT / "scripts" / "phase1"))

import safe
import sketch
import sketch_profiles as profiles
import sketch_tools as tools
from viewer import HistoryDAG, Session


def surfaces(body):
    explorer = TopExp_Explorer(body.raw, TopAbs_FACE)
    result = []
    while explorer.More():
        result.append(BRepAdaptor_Surface(TopoDS.Face_s(explorer.Current())))
        explorer.Next()
    return result


def surface_area(shape):
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, props, 1e-10)
    return props.Mass()


class ExactSketchProfileTests(unittest.TestCase):
    def assertVolume(self, body, expected):
        self.assertTrue(body.is_manifold_solid())
        self.assertTrue(math.isclose(body.volume(), expected, rel_tol=1e-6, abs_tol=1e-8),
                        (body.volume(), expected))

    def history(self, sk, operation="sketch_extrude", **params):
        dag = HistoryDAG()
        dag.add("sketch", sk)
        node = dag.add(operation, dict(result_mode="fused", **params, new_body=True))
        original = dag.bodies[node.id]
        reopened = HistoryDAG()
        reopened.load_definitions(json.loads(json.dumps(dag.to_list())))
        self.assertVolume(reopened.bodies[node.id], original.volume())
        return original

    def test_circle_has_exact_volume_and_cylindrical_face(self):
        sk = sketch.empty_sketch()
        tools.circle_center_diameter(sk, (2, 3), 6)
        body = self.history(sk, distance=7)
        self.assertVolume(body, math.pi*9*7)
        self.assertIn(GeomAbs_Cylinder, [s.GetType() for s in surfaces(body)])
        self.assertEqual(len(surfaces(body)), 3)

    def test_slot_and_filleted_rectangle(self):
        sk = sketch.empty_sketch()
        tools.slot_center_to_center(sk, (0, 0), (6, 0), 2)
        body = self.history(sk, distance=3)
        self.assertVolume(body, (12+math.pi)*3)
        self.assertEqual([s.GetType() for s in surfaces(body)].count(GeomAbs_Cylinder), 2)
        sk = sketch.rectangle(0, 0, 10, 6, constrained=False)
        for first, second in (("l0", "l1"), ("l1", "l2"), ("l2", "l3"), ("l3", "l0")):
            tools.fillet(sk, first, second, 1)
        body = self.history(sk, distance=3)
        self.assertVolume(body, (60-4+math.pi)*3)
        self.assertEqual([s.GetType() for s in surfaces(body)].count(GeomAbs_Cylinder), 4)

    def test_rotated_ellipse_has_exact_volume_and_elliptic_surface(self):
        sk = sketch.empty_sketch()
        tools.ellipse(sk, (3, 2), (6, 6), (1.4, 3.2))
        body = self.history(sk, distance=4)
        self.assertVolume(body, math.pi*5*2*4)
        curved = [s for s in surfaces(body) if s.GetType() == GeomAbs_SurfaceOfExtrusion]
        self.assertEqual(len(curved), 1)
        self.assertEqual(curved[0].BasisCurve().GetType(), GeomAbs_Ellipse)
        self.assertEqual(len(surfaces(body)), 3)

    def test_elliptical_arc_is_not_faceted(self):
        sk = sketch.empty_sketch()
        eid = tools.ellipse(sk, (0, 0), (4, 0), (0, 2))
        start = sketch.add_point(sk, 4, 0)
        end = sketch.add_point(sk, -4, 0)
        sk["ellipses"][eid].update(start=start, end=end, ccw=True)
        tools.line(sk, end, start)
        body = safe.extrude_sketch(sk, 3)
        self.assertVolume(body, math.pi*4*2/2*3)
        self.assertEqual(len(surfaces(body)), 4)

    def test_clockwise_and_counterclockwise_arcs_match_sampler(self):
        for ccw in (False, True):
            for end in ((0, 2), (0, -2)):
                sk = sketch.empty_sketch()
                eid = tools.arc_center_point(sk, (0, 0), (2, 0), end, ccw=ccw)
                curve = BRepAdaptor_Curve(profiles.entity_edge(sk, "arcs", sk["arcs"][eid], safe.work_plane()))
                for i, uv in enumerate(tools.sample_entity_uv(sk, eid, samples=12)):
                    t = curve.FirstParameter()+(curve.LastParameter()-curve.FirstParameter())*i/12
                    point = curve.Value(t)
                    self.assertAlmostEqual(point.X(), uv[0], places=10)
                    self.assertAlmostEqual(point.Y(), uv[1], places=10)

    def test_conic_weights_match_sampler_and_exact_closed_area(self):
        for rho in (.25, .5, .75):
            with self.subTest(rho=rho):
                sk = sketch.empty_sketch()
                eid = tools.conic(sk, (-2, 0), (2, 0), (0, 4), rho)
                tools.line(sk, (2, 0), (-2, 0))
                edge = profiles.entity_edge(sk, "conics", sk["conics"][eid], safe.work_plane())
                curve = BRepAdaptor_Curve(edge)
                self.assertEqual(curve.GetType(), GeomAbs_BSplineCurve)
                self.assertEqual(curve.BSpline().Degree(), 2)
                self.assertAlmostEqual(curve.BSpline().Weight(2), rho/(1-rho))
                for i, uv in enumerate(tools.sample_entity_uv(sk, eid, samples=20)):
                    point = curve.Value(i/20)
                    self.assertAlmostEqual(point.X(), uv[0], places=10)
                    self.assertAlmostEqual(point.Y(), uv[1], places=10)
                w = rho/(1-rho)

                def area_integrand(t):
                    denominator = (1-t)**2+2*w*t*(1-t)+t*t
                    derivative = -2*(1-t)+2*w*(1-2*t)+2*t
                    x = -2+4*t
                    y = 8*w*t*(1-t)
                    dx = (4*denominator-x*derivative)/denominator**2
                    dy = (8*w*(1-2*t)*denominator-y*derivative)/denominator**2
                    return .5*(x/denominator*dy-y/denominator*dx)

                expected_area = abs(quad(area_integrand, 0, 1, epsabs=1e-11)[0])
                self.assertVolume(self.history(sk, distance=3), expected_area*3)
                measured = safe.measure_solid(safe.extrude_sketch(sk, 3))
                self.assertTrue(measured["available"], measured)
                self.assertTrue(math.isclose(measured["volume_mm3"], expected_area*3, rel_tol=1e-6))
                self.assertAlmostEqual(measured["centroid_mm"][0], 0., places=5)
                self.assertAlmostEqual(measured["centroid_mm"][2], 1.5, places=5)
                if rho == .5:
                    self.assertAlmostEqual(expected_area, 16/3, places=10)

    def test_closed_fit_spline_matches_independent_occt_bezier_mass(self):
        points = [(0, 0), (5, 0), (6, 3), (2, 5), (-1, 2)]
        sk = sketch.empty_sketch()
        sid = tools.spline_fit(sk, points, closed=True)
        wire = BRepBuilderAPI_MakeWire()
        for i in range(len(points)):
            p0, p1, p2, p3 = [points[j % len(points)] for j in (i-1, i, i+1, i+2)]
            ctrl = [p1, tuple(p1[k]+(p2[k]-p0[k])/6 for k in (0, 1)),
                    tuple(p2[k]-(p3[k]-p1[k])/6 for k in (0, 1)), p2]
            poles = TColgp_Array1OfPnt(1, 4)
            for j, (x, y) in enumerate(ctrl, 1):
                poles.SetValue(j, gp_Pnt(x, y, 0))
            wire.Add(BRepBuilderAPI_MakeEdge(Geom_BezierCurve(poles)).Edge())
        reference = BRepBuilderAPI_MakeFace(wire.Wire(), True).Face()
        self.assertVolume(self.history(sk, distance=2), surface_area(reference)*2)
        edge = profiles.entity_edge(sk, "splines", sk["splines"][sid], safe.work_plane())
        curve = BRepAdaptor_Curve(edge)
        sampled = sketch.sample_spline_uv(sk, sid)
        per = 128//len(points)
        for i, uv in enumerate(sampled[:-1]):
            point = curve.Value(i/per)
            self.assertAlmostEqual(point.X(), uv[0], places=10)
            self.assertAlmostEqual(point.Y(), uv[1], places=10)

    def test_control_bezier_and_blend_profiles_match_their_evaluation(self):
        for kind in ("control", "bezier", "blend", "fit"):
            with self.subTest(kind=kind):
                sk = sketch.empty_sketch()
                points = [(-2, 0), (-2, 2), (-1, 3), (1, 3), (2, 2), (2, 0)]
                sid = tools.spline_control(sk, points)
                sk["splines"][sid]["kind"] = kind
                tools.line(sk, points[-1], points[0])
                body = self.history(sk, distance=2)
                samples = sketch.sample_spline_uv(sk, sid)
                curve = BRepAdaptor_Curve(profiles.entity_edge(sk, "splines", sk["splines"][sid], safe.work_plane()))
                last = curve.LastParameter()
                per = 128//(len(points)-1)
                for i, uv in enumerate(samples):
                    parameter = i/per if kind == "fit" else last*i/(len(samples)-1)
                    point = curve.Value(parameter)
                    self.assertAlmostEqual(point.X(), uv[0], places=9)
                    self.assertAlmostEqual(point.Y(), uv[1], places=9)
                x0, x1 = curve.FirstParameter(), curve.LastParameter()

                def integrand(t):
                    point, derivative = gp_Pnt(), gp_Vec()
                    curve.D1(t, point, derivative)
                    return .5*(point.X()*derivative.Y()-point.Y()*derivative.X())

                expected_area = abs(quad(integrand, x0, x1, epsabs=1e-9, points=list(range(1, int(x1))))[0])
                self.assertVolume(body, expected_area*2)

    def test_revolve_arc_profile_pappus_and_toroidal_face(self):
        sk = sketch.empty_sketch()
        tools.arc_center_point(sk, (5, 0), (7, 0), (3, 0))
        tools.line(sk, (3, 0), (7, 0))
        body = self.history(sk, "sketch_revolve")
        self.assertVolume(body, (math.pi*2**2/2)*(2*math.pi*5))
        self.assertIn(GeomAbs_Torus, [s.GetType() for s in surfaces(body)])

    def test_holes_disjoint_regions_and_construction(self):
        sk = sketch.empty_sketch()
        for diameter in (10, 6, 2):
            tools.circle_center_diameter(sk, (0, 0), diameter)
        tools.rectangle_two_point(sk, (10, 0), (12, 3))
        ignored = tools.circle_center_diameter(sk, (20, 0), 8)
        tools.construction_toggle(sk, [ignored])
        tools.centerline(sk, (-20, 0), (20, 0))
        self.assertVolume(self.history(sk, distance=2), (math.pi*(25-9+1)+6)*2)

    def test_work_planes_oblique_and_negative_extrusion(self):
        for plane in (safe.work_plane("yz"),
                      {"origin": (2, 3, 4), "normal": (0, .6, .8), "xdir": (1, 0, 0)}):
            sk = sketch.rectangle(0, 0, 4, 3, plane=plane)
            for distance, direction, expected in ((-2, None, 24), (5, (0, 0, 1), 48)):
                if plane["normal"][0] == 1 and direction:
                    direction = (.8, 0, .6)
                self.assertVolume(safe.extrude_sketch(sk, distance, direction=direction), expected)

    def test_text_uses_font_faces_with_holes_after_transform_and_reopen(self):
        sk = sketch.empty_sketch()
        tid = tools.text_frame(sk, "O", [(0, 0), (30, 20)], 4)
        font, _ = tools._font(sk["texts"][tid]["font"], 4)
        reference = StdPrs_BRepTextBuilder().Perform(font, NCollection_Utf8String("O"))
        expected_area = surface_area(reference)
        self.assertVolume(self.history(sk, distance=2), expected_area*2)
        tools.move_copy(sk, [tid], translation=(5, 7), rotation=.4)
        tools.scale(sk, [tid], center=(0, 0), factor=2)
        self.assertVolume(self.history(sk, distance=2), expected_area*8)
        sk = sketch.empty_sketch()
        path = tools.arc_center_point(sk, (0, 0), (30, 0), (0, 30))
        tools.text_on_path(sk, "OO", path, 4)
        self.assertVolume(self.history(sk, distance=2), expected_area*4)

    def test_document_replay_edit_undo_and_redo_preserve_exact_volume(self):
        session = Session()
        sk = sketch.empty_sketch()
        tools.circle_center_diameter(sk, (0, 0), 6)
        session.apply("sketch", sk)
        session.apply("sketch_extrude", {"distance": 2})
        cid = next(iter(sk["circles"]))
        result = session.sketch_action("change_parameters", {"entity_id": cid, "params": {"radius": 4}})
        self.assertTrue(result["ok"], result)
        self.assertVolume(session.dag.body, math.pi*16*2)
        reopened = Session()
        reopened.load_document(json.loads(json.dumps(session.save_document())))
        self.assertVolume(reopened.dag.body, math.pi*16*2)
        reopened.undo()
        self.assertVolume(reopened.dag.body, math.pi*9*2)
        reopened.redo()
        self.assertVolume(reopened.dag.body, math.pi*16*2)

    def test_legacy_rectangle_and_default_fit_kind(self):
        sk = sketch.rectangle(0, 0, 8, 4)
        for key in ("arcs", "ellipses", "conics", "texts", "construction", "centerlines"):
            sk.pop(key, None)
        self.assertVolume(self.history(sk, distance=3), 96)
        tools.circle_center_diameter(sk, (2, 2), 4)
        self.assertVolume(self.history(sk, distance=3), 96)
        sk = sketch.default_spline_sketch()
        for row in sk["splines"].values():
            row.pop("kind", None)
        self.assertTrue(self.history(sk, distance=3).volume() > 0)

    def test_legacy_saved_profile_replay_preserves_geometry_until_region_opt_in(self):
        sk = sketch.rectangle(0, 0, 8, 4)
        sketch.add_circle(sk, [2, -1], 2)
        dag = HistoryDAG()
        dag.add("sketch", sk)
        feature = dag.add("sketch_extrude", {"distance": 3, "result_mode": "fused"})
        expected_area = 32+8*math.pi/3+math.sqrt(3)
        self.assertVolume(dag.body, expected_area*3)
        definitions = json.loads(json.dumps(dag.to_list()))
        definitions[-1]["params"].pop("result_mode", None)
        definitions[-1]["params"].pop("region_ids", None)
        reopened = HistoryDAG()
        reopened.load_definitions(definitions, active_body_id=feature.id)
        self.assertEqual(set(reopened.bodies), {feature.id})
        self.assertVolume(reopened.body, 96)
        reopened.edit(feature.id, {"distance": 2})
        self.assertVolume(reopened.body, 64)
        self.assertNotIn("region_ids", reopened.nodes[feature.id].params)
        self.assertNotIn("result_mode", reopened.nodes[feature.id].params)
        reloaded = HistoryDAG()
        reloaded.load_definitions(json.loads(json.dumps(reopened.to_list())), active_body_id=feature.id)
        self.assertVolume(reloaded.body, 64)
        reloaded.edit(feature.id, {"result_mode": "fused"})
        self.assertVolume(reloaded.body, expected_area*2)

    def test_text_font_errors_do_not_replace_exact_faces_with_polylines(self):
        sk = sketch.empty_sketch()
        tid = tools.text_frame(sk, "O", [(0, 0), (10, 10)], 4)
        sk["texts"][tid]["font"] = "/no-such-sketch-font.ttf"
        with self.assertRaisesRegex(safe.KernelAssertError, "No font found"):
            safe.extrude_sketch(sk)
        sk = sketch.empty_sketch()
        tid = tools.text_frame(sk, "O", [(0, 0), (10, 10)], 4)
        sk["texts"][tid]["outlines_uv"][0][0][0] += 1
        with self.assertRaisesRegex(safe.KernelAssertError, "no longer match"):
            safe.extrude_sketch(sk)

    def test_non_ocp_backend_retains_sampled_dispatch(self):
        dag = HistoryDAG()
        dag.add("sketch", sketch.rectangle(0, 0, 4, 3))
        original = dag.safe.extrude_contour(sketch.closed_loop_uv(sketch.rectangle(0, 0, 4, 3)), 2)
        with patch.object(dag.safe, "occt_available", return_value=False), \
             patch.object(dag.safe, "extrude_contour", return_value=original) as sampled, \
             patch.object(dag.safe, "extrude_sketch", side_effect=AssertionError("exact path selected")):
            dag.add("sketch_extrude", {"distance": 2})
        self.assertEqual(len(sampled.call_args.args[0]), 4)
        self.assertVolume(dag.body, 24)

    def test_empty_open_intersecting_and_invalid_profiles_fail_atomically(self):
        for case in ("empty", "open", "intersecting", "zero_distance", "zero_direction"):
            with self.subTest(case=case):
                sk = sketch.empty_sketch()
                if case == "open":
                    tools.line(sk, (0, 0), (3, 0))
                elif case != "empty":
                    tools.circle_center_diameter(sk, (0, 0), 6)
                    if case == "intersecting":
                        tools.circle_center_diameter(sk, (3, 0), 6)
                before = copy.deepcopy(sk)
                kwargs = {"distance": 0} if case == "zero_distance" else {"direction": (0, 0, 0)} if case == "zero_direction" else {}
                with self.assertRaises((safe.KernelAssertError, ValueError)):
                    safe.extrude_sketch(sk, **kwargs)
                self.assertEqual(sk, before)
        session = Session()
        sk = sketch.empty_sketch()
        tools.circle_center_diameter(sk, (0, 0), 6)
        session.apply("sketch", sk)
        session.apply("sketch_extrude", {"distance": 2})
        before = copy.deepcopy(session.dag.to_list())
        result = session.sketch_action("construction_toggle", {"ids": list(sk["circles"])})
        self.assertFalse(result["ok"])
        self.assertEqual(session.dag.to_list(), before)
        self.assertVolume(session.dag.body, math.pi*9*2)


if __name__ == "__main__":
    unittest.main()
