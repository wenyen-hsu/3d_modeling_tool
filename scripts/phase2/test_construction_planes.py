import copy
import json
import math
import sys
import unittest
from pathlib import Path

from OCP.BRepAdaptor import BRepAdaptor_Surface, BRepAdaptor_Curve
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.GC import GC_MakeArcOfCircle
from OCP.TopoDS import TopoDS_Compound
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCone, BRepPrimAPI_MakeTorus
from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_BSplineCurve
from OCP.TopLoc import TopLoc_Location
from OCP.gp import gp_Pnt, gp_Trsf, gp_Vec

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.phase0 import safe
from scripts.phase1.viewer import HistoryDAG, HistoryReplayError, Session
from scripts.phase2.history import CONSTRUCTION_PLANE_OPS, query_from_selection, picked_query_from_selection, resolve_query, HistoryReplayError as QueryResolutionError


def assert_frame(test, frame):
    normal, xdir = frame["normal"], frame["xdir"]
    ydir = frame.get("ydir") or (
        normal[1] * xdir[2] - normal[2] * xdir[1],
        normal[2] * xdir[0] - normal[0] * xdir[2],
        normal[0] * xdir[1] - normal[1] * xdir[0],
    )
    vectors = [frame["origin"], normal, xdir, ydir]
    test.assertTrue(all(math.isfinite(value) for vector in vectors for value in vector))
    for vector in (normal, xdir, ydir):
        test.assertAlmostEqual(sum(value * value for value in vector), 1.0, places=7)
    test.assertAlmostEqual(sum(normal[i] * xdir[i] for i in range(3)), 0.0, places=7)
    test.assertAlmostEqual(sum(normal[i] * ydir[i] for i in range(3)), 0.0, places=7)
    test.assertAlmostEqual(sum(xdir[i] * ydir[i] for i in range(3)), 0.0, places=7)


class ConstructionPlaneAcceptance(unittest.TestCase):
    def test_curved_wire_stationing_projection_and_rejections(self):
        arc = BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(gp_Pnt(2, 0, 0), gp_Pnt(math.sqrt(2), math.sqrt(2), 0), gp_Pnt(0, 2, 0)).Value()).Edge()
        frame = safe.plane_on_wire([arc], fraction=.35)
        angle = .35*math.pi/2
        for actual, expected in zip(frame["origin"], [2*math.cos(angle), 2*math.sin(angle), 0]):
            self.assertAlmostEqual(actual, expected, places=6)
        for actual, expected in zip(frame["normal"], [-math.sin(angle), math.cos(angle), 0]):
            self.assertAlmostEqual(actual, expected, places=6)
        self.assertEqual(frame["xdir"], (0.0, 0.0, 1.0))
        assert_frame(self, frame)
        line = BRepBuilderAPI_MakeEdge(gp_Pnt(-2, 0, 0), gp_Pnt(2, 0, 0)).Edge()
        corner = safe.plane_on_wire([line.Reversed(), arc.Reversed()], extent_mode="distance", distance=4)
        self.assertAlmostEqual(corner["normal"][1], 1)
        self.assertAlmostEqual(corner["path_length"], 4+math.pi, places=6)
        self.assertAlmostEqual(safe.plane_on_wire([line, arc], extent_mode="to_object", target_point=[0, 0, 0])["station"], 2)
        target = safe.plane_on_wire([arc], extent_mode="to_object", target_point=[4, 4, 6])
        self.assertAlmostEqual(target["origin"][0], math.sqrt(2), places=6)
        transform = gp_Trsf()
        transform.SetTranslation(gp_Vec(3, 4, 5))
        located = safe.plane_on_wire([arc.Moved(TopLoc_Location(transform))], extent_mode="to_object", target_point=[7, 8, 11])
        self.assertLess(math.dist(located["origin"], [3+math.sqrt(2), 4+math.sqrt(2), 5]), 1e-6)
        self.assertAlmostEqual(safe.plane_on_wire([line, arc], extent_mode="to_object", target_point=[2, 0, 0])["normal"][1], 1)
        circle = safe.sketch_path_edges([{"kind": "circle", "center": [0, 0, 0], "normal": [0, 0, 1], "xdir": [1, 0, 0], "radius": 2}])
        for ratio in (0, 1):
            self.assertAlmostEqual(safe.plane_on_wire(circle, fraction=ratio)["origin"][0], 2)
        self.assertAlmostEqual(safe.plane_on_wire(circle, fraction=.25)["origin"][1], 2)
        for kwargs in ({"extent_mode": "distance", "distance": -1}, {"extent_mode": "distance", "distance": 100}, {"fraction": 1.1}):
            with self.assertRaises(safe.KernelAssertError):
                safe.plane_on_wire([arc], **kwargs)
        with self.assertRaisesRegex(safe.KernelAssertError, "tied"):
            safe.plane_on_wire(circle, extent_mode="to_object", target_point=[0, 0, 10])
        def lines(points):
            return safe.sketch_path_edges([{"kind": "line", "points": [a, b]} for a, b in zip(points, points[1:])])
        with self.assertRaisesRegex(safe.KernelAssertError, "tied"):
            safe.plane_on_wire(lines([[-1, 0, 0], [-1, 2, 0], [1, 2, 0], [1, 0, 0]]), extent_mode="to_object", target_point=[0, .5, 0])
        with self.assertRaisesRegex(safe.KernelAssertError, "disconnected"):
            safe.plane_on_wire([line, *lines([[9, 0, 0], [10, 0, 0]])])
        with self.assertRaisesRegex(safe.KernelAssertError, "branch"):
            safe.plane_on_wire([line, *lines([[2, 0, 0], [2, 2, 0]]), *lines([[2, 0, 0], [3, 0, 0]])])
        vertical = safe.plane_on_wire(lines([[0, 0, 0], [0, 0, 4]]))
        self.assertEqual(vertical["xdir"], (1.0, 0.0, 0.0))

    def test_bspline_loft_edge_path(self):
        sections = [[[x+dx, y, z] for x, y in ((0, 0), (8, 0), (8, 8), (0, 8))]
                    for dx, z in ((0, 0), (4, 5), (0, 10))]
        body = safe.loft(sections)
        edges = safe.model_path_edges(body, list(range(len(safe.tessellate(body)["edges"]))))
        edge = next(edge for edge in edges if BRepAdaptor_Curve(edge).GetType() == GeomAbs_BSplineCurve)
        first = safe.plane_on_wire([edge], fraction=.37)
        second = safe.plane_on_wire([edge], extent_mode="distance", distance=first["station"]+1e-4)
        tangent = safe._unit([b-a for a, b in zip(first["origin"], second["origin"])])
        self.assertGreater(sum(a*b for a, b in zip(tangent, first["normal"])), .999999)
        assert_frame(self, first)
        projected = safe.plane_on_wire([edge], extent_mode="to_object", target_point=first["origin"])
        self.assertLess(math.dist(projected["origin"], first["origin"]), 1e-5)

    def test_live_sketch_and_model_path_references(self):
        session = Session()
        session.apply("box")
        points = {"p0": [-2, 0], "p1": [0, 0], "p2": [4, 2], "p3": [8, 0]}
        session.apply("sketch", {"plane_ref": "world-xy", "points": points, "lines": {"l1": ["p0", "p1"]}, "circles": {},
                      "splines": {"s1": {"points": ["p1", "p2", "p3"], "samples": 20, "closed": False}}, "constraints": []})
        sketch_id = session.dag.order[-1]
        ref = {"sketch_id": sketch_id, "entity_ids": ["l1", "s1"]}
        session.apply("plane_along_path", {"path_mode": "sketch", "sketch_path": ref, "extent_mode": "fraction", "fraction": .37})
        plane_id = session.dag.order[-1]
        session.apply("sketch")
        session.apply("sketch_extrude")
        old = copy.deepcopy(session.dag.plane)
        points["p2"] = [4, 4]
        session.edit(sketch_id, {"points": points})
        self.assertNotEqual(old["origin"], session.dag.plane["origin"])
        self.assertIn(sketch_id, session.dag.nodes)
        reopened = Session()
        reopened.load_document(session.save_document())
        self.assertEqual(session.mesh["bbox"], reopened.mesh["bbox"])
        before = session.payload(), session._document_bytes()[1]
        with self.assertRaises(HistoryReplayError):
            session.edit(sketch_id, {"splines": {}})
        self.assertEqual((session.payload(), session._document_bytes()[1]), before)
        for bad in ({"sketch_id": "missing", "entity_ids": ["s1"]}, {"sketch_id": sketch_id, "entity_ids": ["absent"]}):
            with self.assertRaises(HistoryReplayError):
                session.edit(plane_id, {"sketch_path": bad})
            self.assertEqual((session.payload(), session._document_bytes()[1]), before)
        circle_session = Session()
        circle_session.apply("sketch", {"plane_ref": "world-xy", "points": {"p1": [0, 0]}, "lines": {},
                             "splines": {}, "circles": {"c1": {"center": "p1", "r": 2}}})
        circle_session.apply("plane_along_path", {"sketch_path": {"sketch_id": circle_session.dag.order[-1], "entity_ids": ["c1"]},
                                                  "extent_mode": "fraction", "fraction": .25})
        self.assertAlmostEqual(circle_session.dag.plane["origin"][1], 2)
        session = Session()
        first = session.apply("cylinder")["active_body_id"]
        mesh = session.mesh
        circle = next(f for f in mesh["edge_frames"] if not f["is_straight"])
        query = picked_query_from_selection({"kind": "edge", "id": circle["id"]}, mesh)
        refs = [{"body_id": first, "query": query}]
        second = session.apply("box", {"new_body": True})["active_body_id"]
        other = {"body_id": second, "query": picked_query_from_selection({"kind": "edge", "id": 0}, session.mesh)}
        session.apply("plane_along_path", {"path_edges": refs, "extent_mode": "fraction", "fraction": .2})
        plane_id = session.dag.order[-1]
        old = copy.deepcopy(session.dag.plane)
        session.edit(first, {"radius": 7})
        self.assertNotEqual(old["origin"], session.dag.plane["origin"])
        reopened.load_document(session.save_document())
        self.assertEqual(reopened.dag.nodes[plane_id].params["path_edges"], refs)
        before = session.payload(), session._document_bytes()[1]
        with self.assertRaisesRegex(HistoryReplayError, "same body"):
            session.edit(plane_id, {"path_edges": refs+[other]})
        self.assertEqual((session.payload(), session._document_bytes()[1]), before)
        for patch in ({"distance": -1, "extent_mode": "distance"}, {"fraction": 1.1}, {"path_edges": []}, {"path_edges": refs+refs}):
            with self.assertRaises(HistoryReplayError):
                session.edit(plane_id, patch)
            self.assertEqual((session.payload(), session._document_bytes()[1]), before)

    def test_topological_edge_and_vertex_export(self):
        arcs = [BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(gp_Pnt(1, 0, 0), gp_Pnt(0, y, 0), gp_Pnt(-1, 0, 0)).Value()).Edge()
                for y in (-1, 1)]
        compound, builder = TopoDS_Compound(), BRep_Builder()
        builder.MakeCompound(compound)
        line = BRepBuilderAPI_MakeEdge(gp_Pnt(4, 0, 0), gp_Pnt(5, 0, 0)).Edge()
        for edge in [*arcs, line, arcs[0].Reversed()]:
            builder.Add(compound, edge)
        polylines, edges = safe._unique_edge_polylines(compound, .05)
        self.assertEqual(len(edges), 3)
        self.assertNotEqual(polylines[0], polylines[2])
        self.assertTrue(edges[1].IsSame(line))
        self.assertTrue(edges[2].IsSame(arcs[1]))
        mesh = safe.tessellate(safe.box())
        self.assertEqual(len(mesh["edge_frames"]), 12)
        self.assertEqual(len(mesh["vertices"]), 8)
        self.assertEqual(mesh["edge_frames"], safe.tessellate(safe.box())["edge_frames"])
        for vertex in mesh["vertices"]:
            query = query_from_selection({"kind": "vertex", "id": vertex["id"]}, mesh)
            self.assertEqual(query, {"kind": "vertex", "near": vertex["position"]})
            self.assertEqual(resolve_query(mesh, query)["point"], vertex["position"])
        self.assertIsNone(query_from_selection({"kind": "vertex", "id": 100}, mesh))
        with self.assertRaises(QueryResolutionError):
            resolve_query({"vertices": []}, {"kind": "vertex", "near": [0, 0, 0]})
        query = picked_query_from_selection({"kind": "vertex", "id": 0}, mesh)
        reordered = copy.deepcopy(mesh)
        reordered["vertices"].reverse()
        for index, vertex in enumerate(reordered["vertices"]):
            vertex["id"] = index
        self.assertEqual(resolve_query(reordered, query)["point"], mesh["vertices"][0]["position"])
        reordered["vertices"][-1]["position"][0] += 1
        with self.assertRaisesRegex(QueryResolutionError, "missing or ambiguous"):
            resolve_query(reordered, query)

    def test_picked_references_replay_persist_and_reject_atomically(self):
        for method in ("plane_points", "plane_two_edges", "plane_angle", "plane_along_path"):
            with self.subTest(method=method):
                session = Session()
                body_id = session.apply("box")["active_body_id"]
                mesh = session.mesh

                def ref(kind, a, b=None):
                    frames = mesh["vertices" if kind == "vertex" else "edge_frames"]
                    frame = next(f for f in frames if (f["position"] == a if kind == "vertex" else
                                 {tuple(f["start"]), tuple(f["end"])} == {tuple(a), tuple(b)}))
                    return {"body_id": body_id, "query": picked_query_from_selection({"kind": kind, "id": frame["id"]}, mesh)}

                if method == "plane_points":
                    refs = {key: ref("vertex", point) for key, point in zip("abc", ([10, 0, 0], [10, 10, 0], [10, 0, 10]))}
                elif method == "plane_two_edges":
                    refs = {"edge_a": ref("edge", [10, 0, 10], [10, 10, 10]),
                            "edge_b": ref("edge", [0, 0, 10], [10, 0, 10])}
                else:
                    refs = {"axis" if method == "plane_angle" else "path": ref("edge", [10, 0, 0], [10, 10, 0])}
                session.apply(method, {"picked_refs": refs, "angle_deg": 41, "extent_mode": "fraction", "fraction": .63})
                plane_id, plane_ref = session.dag.order[-1], session.dag.plane["ref"]
                session.apply("sketch")
                source_id = session.dag.order[-1]
                session.apply("sketch_extrude", {"distance": 3.7})
                old_frame, old_mesh = copy.deepcopy(session.dag.plane), copy.deepcopy(session.mesh)
                session.edit(body_id, {"length": 17})
                self.assertNotEqual(old_frame, session.dag.plane)
                self.assertNotEqual(old_mesh["bbox"], session.mesh["bbox"])
                self.assertAlmostEqual(old_mesh["volume"], session.mesh["volume"], places=6)
                self.assertEqual(session.dag.nodes[plane_id].params["picked_refs"], refs)
                self.assertEqual(session.dag.nodes[session.dag.order[-1]].params["source_sketch_id"], source_id)
                self.assertEqual(session.dag.current_sketch()["plane"]["ref"], plane_ref)
                reopened = Session()
                reopened.load_document(session.save_document())
                self.assertEqual(reopened.mesh["bbox"], session.mesh["bbox"])
                slot = next(iter(refs))
                for patch in ({"body_id": "missing"}, {"query": {"kind": "face", "near": [0, 0, 0]}},
                              {"query": {**refs[slot]["query"], "count": 100}}, {"query": {**refs[slot]["query"], "index": -1}},
                              {"query": {**refs[slot]["query"], "relative": []}},
                              {"query": {**refs[slot]["query"], "relative": [[math.nan, 0, 0]]}}):
                    invalid = copy.deepcopy(refs)
                    invalid[slot].update(patch)
                    before = session.payload(), session._document_bytes()[1]
                    with self.assertRaises(HistoryReplayError):
                        session.edit(plane_id, {"picked_refs": invalid})
                    self.assertEqual((session.payload(), session._document_bytes()[1]), before)
        session = Session()
        body = session.apply("cylinder")["active_body_id"]
        curve = next(f for f in session.mesh["edge_frames"] if not f["is_straight"])
        before = session.payload(), session._document_bytes()[1]
        with self.assertRaisesRegex(HistoryReplayError, "straight edge"):
            session.apply("plane_angle", {"picked_refs": {"axis": {"body_id": body, "query":
                picked_query_from_selection({"kind": "edge", "id": curve["id"]}, session.mesh)}}})
        self.assertEqual((session.payload(), session._document_bytes()[1]), before)

    def test_cross_body_vertex_references_and_topology_change_guard(self):
        session = Session()
        first = session.apply("box")["active_body_id"]
        first_mesh = copy.deepcopy(session.mesh)
        second = session.apply("box", {"origin": [0, 20, 0], "new_body": True})["active_body_id"]
        refs = {}
        for slot, body_id, mesh, point in (("a", first, first_mesh, [10, 0, 0]),
                                           ("b", second, session.mesh, [10, 20, 0]),
                                           ("c", second, session.mesh, [10, 20, 10])):
            vertex = next(v for v in mesh["vertices"] if v["position"] == point)
            refs[slot] = {"body_id": body_id, "query": picked_query_from_selection({"kind": "vertex", "id": vertex["id"]}, mesh)}
        session.select("vertex", refs["b"]["query"]["index"], second)
        self.assertEqual(session.dag.selection["kind"], "vertex")
        before = session.payload(), session._document_bytes()[1]
        with self.assertRaises(ValueError):
            session.select("vertex", 100, second)
        self.assertEqual((session.payload(), session._document_bytes()[1]), before)
        session.apply("plane_points", {"picked_refs": refs})
        self.assertAlmostEqual(abs(session.dag.plane["normal"][0]), 1)
        session = Session()
        body_id = session.apply("box")["active_body_id"]
        session.apply("pattern_rect", {"count_u": 2, "count_v": 1, "spacing_u": 20})
        pattern_id = session.dag.order[-1]
        mesh = session.mesh
        refs = {}
        for slot, point in zip("abc", ([10, 0, 0], [10, 10, 0], [10, 0, 10])):
            vertex = next(v for v in mesh["vertices"] if v["position"] == point)
            refs[slot] = {"body_id": body_id, "query": picked_query_from_selection({"kind": "vertex", "id": vertex["id"]}, mesh)}
        session.apply("plane_points", {"picked_refs": refs})
        before = session.payload(), session._document_bytes()[1]
        with self.assertRaisesRegex(HistoryReplayError, "topology changed"):
            session.edit(pattern_id, {"count_u": 3})
        self.assertEqual((session.payload(), session._document_bytes()[1]), before)

    def test_general_face_normals_and_perpendicular_angles(self):
        cone = safe.revolve_contour([[0, 0], [4, 0], [0, 4]], plane=safe.plane_frame([0, 0, 0], [0, -1, 0], [1, 0, 0]),
                                    axis_origin=[0, 0, 0], axis_dir=[0, 0, 1])
        sections = [[[x+dx, y, z] for x, y in ((0, 0), (8, 0), (8, 8), (0, 8))]
                    for dx, z in ((0, 0), (4, 5), (0, 10))]
        fixtures = (
            (cone, [math.sqrt(2), math.sqrt(2), 2], [.5, .5, math.sqrt(.5)]),
            (safe.sphere(), [3, 0, 4], [.6, 0, .8]),
            (safe.loft(sections), [3, 4, 2.5], safe._unit([-1, 0, .8])),
            (safe.Solid("occt", BRepPrimAPI_MakeTorus(5, 2).Shape()), [7, 0, 0], [1, 0, 0]),
            (safe.box(), [0, 5, 5], [-1, 0, 0]),
        )
        for body, point, analytic_normal in fixtures:
            with self.subTest(point=point):
                matching = []
                for face_id in range(body.face_count()):
                    try:
                        evaluated = safe.evaluate_face_point(body, face_id, point)
                    except safe.KernelAssertError:
                        continue
                    matching.append((face_id, evaluated))
                self.assertEqual(len(matching), 1)
                face_id, evaluated = matching[0]
                tangent = safe.tangent_plane_on_face(body, face_id, point)
                assert_frame(self, tangent)
                self.assertAlmostEqual(sum(a*b for a, b in zip(tangent["normal"], analytic_normal)), 1, places=6)
                first = safe.perpendicular_plane_on_face(body, face_id, point, 17)
                second = safe.perpendicular_plane_on_face(body, face_id, point, 58)
                for plane in (first, second):
                    assert_frame(self, plane)
                    self.assertAlmostEqual(sum(a*b for a, b in zip(plane["normal"], evaluated["normal"])), 0, places=7)
                self.assertAlmostEqual(sum(a*b for a, b in zip(first["normal"], second["normal"])),
                                       math.cos(math.radians(41)), places=7)
                with self.assertRaises(safe.KernelAssertError):
                    safe.evaluate_face_point(body, face_id, [point[i]+.1*analytic_normal[i] for i in range(3)])

        apex_body = safe.Solid("occt", BRepPrimAPI_MakeCone(4, 0, 4).Shape())
        cone_face = next(i for i, f in enumerate(safe._occt_faces(apex_body.raw))
                         if BRepAdaptor_Surface(f).GetType() == GeomAbs_Cone)
        with self.assertRaises(safe.KernelAssertError):
            safe.evaluate_face_point(apex_body, cone_face, [0, 0, 4])
        for pole in ([0, 0, 5], [0, 0, -5]):
            with self.assertRaises(safe.KernelAssertError):
                safe.evaluate_face_point(safe.sphere(), 0, pole)
        for point in (None, [], [1, 2], [math.nan, 0, 0]):
            with self.assertRaises(safe.KernelAssertError):
                safe.evaluate_face_point(safe.sphere(), 0, point)
        for face_id in (-1, True, 10):
            with self.assertRaises(safe.KernelAssertError):
                safe.evaluate_face_point(safe.sphere(), face_id, [3, 0, 4])
        with self.assertRaises(safe.KernelAssertError):
            safe.evaluate_face_point(safe.box(), 0, [0, 100, 100])
        moved = gp_Trsf()
        moved.SetTranslation(gp_Vec(10, -3, 7))
        sphere = safe.sphere()
        located = safe.Solid("occt", sphere.raw.Moved(TopLoc_Location(moved)))
        located_frame = safe.tangent_plane_on_face(located, 0, [13, -3, 11])
        self.assertAlmostEqual(located_frame["normal"][0], .6, places=7)
        reversed_body = safe.Solid("occt", sphere.raw.Reversed())
        reversed_frame = safe.tangent_plane_on_face(reversed_body, 0, [3, 0, 4])
        self.assertAlmostEqual(reversed_frame["normal"][0], -.6, places=7)

    def test_curved_face_edit_recomputes_and_round_trips_atomically(self):
        for method in ("plane_tangent", "plane_perpendicular"):
            with self.subTest(method=method):
                session = Session()
                body_id = session.apply("sphere")["active_body_id"]
                session.select("face", 0, body_id, [3, 0, 4])
                self.assertAlmostEqual(session.dag.selection["point"][0], 3, places=6)
                params = {"point": [3, 0, 4]}
                if method == "plane_perpendicular":
                    params.update(reference_mode="face", angle_deg=17)
                session.apply(method, params)
                node_id, ref = session.dag.order[-1], session.dag.plane["ref"]
                session.apply("sketch")
                sketch_id = session.dag.order[-1]
                session.apply("sketch_extrude", {"distance": 3.7})
                feature_id = session.dag.order[-1]
                old_frame, old_mesh = copy.deepcopy(session.dag.plane), copy.deepcopy(session.mesh)
                session.edit(node_id, {"point": [0, 3, 4], **({"angle_deg": 58} if method == "plane_perpendicular" else {})})
                self.assertEqual(session.dag.nodes[node_id].params["body_id"], body_id)
                self.assertEqual(session.dag.nodes[feature_id].params["source_sketch_id"], sketch_id)
                self.assertEqual(session.dag.current_sketch()["plane"]["ref"], ref)
                self.assertNotEqual(old_frame, session.dag.plane)
                self.assertNotEqual(old_mesh["bbox"], session.mesh["bbox"])
                self.assertAlmostEqual(old_mesh["volume"], session.mesh["volume"], places=6)
                saved = session.save_document()
                reopened = Session()
                reopened.load_document(saved)
                self.assertEqual(reopened.dag.to_list(), json.loads(json.dumps(session.dag.to_list())))
                self.assertEqual(reopened.mesh["bbox"], session.mesh["bbox"])
                for point in ([0, 0, 5], [0, 0, 6]):
                    before = session.payload(), session._document_bytes()[1]
                    with self.assertRaises(HistoryReplayError):
                        session.edit(node_id, {"point": point})
                    self.assertEqual((session.payload(), session._document_bytes()[1]), before)
                other = session.apply("sphere", {"new_body": True})["active_body_id"]
                session.select("face", 0, other)
                self._assert_face_rebind_failure_is_atomic(session, node_id, {"point": [0, 3, 4]})

    def test_offset_angle_and_stable_identity(self):
        dag = HistoryDAG(safe)
        offset = dag.add("plane_offset", {
            "reference_mode": "plane", "plane_ref": "world-xy", "distance": 5.0,
        })
        frame = dag.plane
        self.assertAlmostEqual(frame["origin"][2], 5.0)
        self.assertEqual(frame["normal"], (0.0, 0.0, 1.0))
        assert_frame(self, frame)
        ref, name = frame["ref"], frame["name"]
        self.assertEqual(ref, f"plane:{offset.id}")
        dag.edit(offset.id, {"distance": 0.0})
        self.assertEqual(dag.plane["ref"], ref)
        self.assertEqual(dag.plane["name"], name)
        self.assertEqual(dag.plane["origin"], (0.0, 0.0, 0.0))
        negative = HistoryDAG(safe)
        negative.add("plane_offset", {
            "reference_mode": "plane", "plane_ref": "world-xy", "distance": -3.0,
        })
        self.assertEqual(negative.plane["origin"], (0.0, 0.0, -3.0))
        with self.assertRaises(safe.KernelAssertError):
            safe.plane_frame((math.nan, 0, 0), (0, 0, 1), (1, 0, 0))
        with self.assertRaises(safe.KernelAssertError):
            safe.plane_frame((0, 0, 0), (0, 0, 1), (0, 0, 1))
        self.assertEqual(safe._unit((1e308, 0, 0)), (1.0, 0.0, 0.0))
        with self.assertRaises(safe.KernelAssertError):
            safe._unit((1.7e308, 1.7e308, 1.7e308))

        angle_dag = HistoryDAG(safe)
        angled = angle_dag.add("plane_angle", {
            "plane_ref": "world-xy", "axis_mode": "named", "axis_ref": "world-x", "angle_deg": 30.0,
        })
        self.assertAlmostEqual(angled.params["angle_deg"], 30.0)
        self.assertAlmostEqual(angle_dag.plane["normal"][1], -0.5, places=7)
        self.assertAlmostEqual(angle_dag.plane["normal"][2], math.sqrt(3) / 2, places=7)
        assert_frame(self, angle_dag.plane)
        endpoint_angle = HistoryDAG(safe)
        endpoint_angle.add("plane_angle", {
            "plane_ref": "world-xy", "axis_mode": "endpoints",
            "axis_a": [0, 0, 0], "axis_b": [10, 0, 0], "angle_deg": 30.0,
        })
        self.assertAlmostEqual(endpoint_angle.plane["normal"][2], math.sqrt(3) / 2, places=7)

        rotated_source = safe.plane_frame((3, -4, 7), (0, 1, 0), (0, 0, 1))
        rotated = safe.plane_at_angle(
            rotated_source,
            {"origin": (3, -4, 7), "direction": (1, 0, 0)},
            30.0,
        )
        self.assertEqual(rotated["origin"], (3.0, -4.0, 7.0))
        assert_frame(self, rotated)
        with self.assertRaises(safe.KernelAssertError):
            safe.plane_at_angle(safe.work_plane("xy"), {"origin": (0, 0, 0), "direction": (0, 0, 1)}, 30)
        with self.assertRaises(HistoryReplayError):
            HistoryDAG(safe).add("plane_angle", {
                "plane_ref": "world-xy", "axis_mode": "endpoints",
                "axis_a": [0, 0, 0], "axis_b": [0, 0, 0], "angle_deg": 30,
            })

    def test_tangent_face_and_captured_body(self):
        session = Session()
        session.apply("cylinder", {"origin": [0, 0, 0], "radius": 5.0, "height": 10.0})
        cylinder_body_id = session.dag.active_body_id
        face_id = None
        for index in range(len(session.mesh["face_frames"])):
            try:
                session.dag.safe.tangent_plane_on_cylinder(session.dag.body, index, [5, 0, 5])
            except Exception:
                continue
            else:
                face_id = index
                break
        self.assertIsNotNone(face_id)
        session.select("face", face_id)
        result = session.apply("plane_tangent", {"point": [5, 0, 5]})
        self.assertTrue(result["ok"])
        tangent_node = session.dag.nodes[session.log[-1]["id"]]
        tangent_query = copy.deepcopy(tangent_node.query)
        self.assertEqual(tangent_node.params["body_id"], cylinder_body_id)
        self.assertAlmostEqual(session.dag.plane["origin"][0], 5.0, places=6)
        self.assertAlmostEqual(session.dag.plane["normal"][0], 1.0, places=6)
        assert_frame(self, session.dag.plane)

        prior = copy.deepcopy(session.log)
        with self.assertRaises(HistoryReplayError):
            session.apply("plane_tangent", {"point": [6, 0, 5]})
        self.assertEqual(session.log, prior)
        with self.assertRaises(session.dag.safe.KernelAssertError):
            session.dag.safe.tangent_plane_on_cylinder(session.dag.body, face_id, [5, 0, 15])
        non_cylinder = session.dag.safe.box((20, 0, 0), 2, 2, 2)
        with self.assertRaises(session.dag.safe.KernelAssertError):
            session.dag.safe.tangent_plane_on_cylinder(non_cylinder, 0, [20, 0, 0])

        session.apply("box", {"new_body": True})
        self.assertNotEqual(session.dag.active_body_id, cylinder_body_id)
        self.assertEqual(session.dag.nodes[tangent_node.id].params["body_id"], cylinder_body_id)
        self.assertEqual(session.dag.nodes[tangent_node.id].query, tangent_query)

    def test_world_plane_selection_and_legacy_named_references(self):
        dag = HistoryDAG(safe)
        for op in ("plane_xy", "plane_xz", "plane_yz", "plane_xy", "plane_xz", "plane_yz"):
            dag.add(op)
        world_planes = dag.works.as_dict()["planes"]
        self.assertEqual(set(world_planes), {"world-xy", "world-xz", "world-yz"})
        self.assertEqual(dag.works.resolve_plane("world-xy")["ref"], "world-xy")

        plane_node = dag.add("plane_points", {
            "name": "saved-three-point-plane",
            "a": [3, 4, 5], "b": [13, 4, 5], "c": [3, 14, 5],
        })
        custom_ref = dag.plane["ref"]
        dag.add("plane_offset", {
            "reference_mode": "plane", "plane_ref": "saved-three-point-plane", "distance": 2.0,
        })
        definitions = dag.to_list()
        for row in definitions:
            if row["op"] == "plane_offset":
                row["params"].pop("reference_mode", None)
        reopened = HistoryDAG(safe)
        reopened.load_definitions(definitions)
        self.assertEqual(reopened.plane["origin"], (3.0, 4.0, 7.0))
        self.assertEqual(reopened.works.resolve_plane("saved-three-point-plane")["ref"], custom_ref)
        self.assertEqual(reopened.nodes[plane_node.id].params["name"], "saved-three-point-plane")

        solid = safe.box((2, 3, 4), 10, 20, 30)
        first_face = safe.tessellate(solid)["face_frames"][0]
        legacy = safe.face_work_plane(solid, 0)
        self.assertEqual(legacy["origin"], tuple(first_face["centroid"]))
        self.assertNotIn("ydir", legacy)

    def test_face_reference_rebind_is_same_body_and_atomic(self):
        session = Session()
        session.apply("box")
        captured_body_id = session.dag.active_body_id
        faces = session.mesh["face_frames"]
        first = 0
        second = next(
            index for index, face in enumerate(faces)
            if abs(sum(face["normal"][axis] * faces[first]["normal"][axis] for axis in range(3))) < 0.5
        )
        session.select("face", first, captured_body_id)
        created = session.apply("plane_offset", {"reference_mode": "face", "distance": 1.0})
        self.assertTrue(created["ok"])
        node_id = session.log[-1]["id"]
        original_query = copy.deepcopy(session.dag.nodes[node_id].query)
        original_frame = copy.deepcopy(session.dag.plane)
        session.select("face", second, captured_body_id)
        edited = session.edit(node_id, {
            "reference_mode": "face", "plane_ref": None, "distance": 1.0,
        }, rebind_face=True)
        self.assertTrue(edited["ok"])
        self.assertNotEqual(session.dag.nodes[node_id].query, original_query)
        self.assertEqual(session.dag.nodes[node_id].params["body_id"], captured_body_id)
        self.assertNotEqual(session.dag.plane["origin"], original_frame["origin"])

        other = session.apply("box", {"new_body": True})["active_body_id"]
        session.select("face", 0, other)
        history_before = copy.deepcopy(session.dag.to_list())
        selection_before = copy.deepcopy(session.dag.selection)
        geometry_before = copy.deepcopy(session.dag.mesh["bbox"])
        document_before = session._document_bytes()[1]
        query_before = copy.deepcopy(session.dag.nodes[node_id].query)
        with self.assertRaises(HistoryReplayError):
            session.edit(node_id, {
                "reference_mode": "face", "plane_ref": None, "distance": 1.0,
            }, rebind_face=True)
        self.assertEqual(session.dag.to_list(), history_before)
        self.assertEqual(session.dag.selection, selection_before)
        self.assertEqual(session.dag.mesh["bbox"], geometry_before)
        self.assertEqual(session._document_bytes()[1], document_before)
        self.assertEqual(session.dag.nodes[node_id].params["body_id"], captured_body_id)
        self.assertEqual(session.dag.nodes[node_id].query, query_before)

    def _assert_face_rebind_failure_is_atomic(self, session, node_id, params):
        node = session.dag.nodes[node_id]
        definitions = copy.deepcopy(session.dag.to_list())
        selection = copy.deepcopy(session.dag.selection)
        active_body_id = session.dag.active_body_id
        mesh = copy.deepcopy(session.dag.mesh)
        body_meshes = copy.deepcopy(session.dag.body_meshes)
        work_features = copy.deepcopy(session.dag.works.as_dict())
        document_bytes = session._document_bytes()[1]
        node_params = copy.deepcopy(node.params)
        query = copy.deepcopy(node.query)
        with self.assertRaises(HistoryReplayError):
            session.edit(node_id, params, rebind_face=True)
        self.assertEqual(session.dag.to_list(), definitions)
        self.assertEqual(session.dag.selection, selection)
        self.assertEqual(session.dag.active_body_id, active_body_id)
        self.assertEqual(session.dag.mesh, mesh)
        self.assertEqual(session.dag.body_meshes, body_meshes)
        self.assertEqual(session.dag.works.as_dict(), work_features)
        self.assertEqual(session._document_bytes()[1], document_bytes)
        self.assertEqual(session.dag.nodes[node_id].params, node_params)
        self.assertEqual(session.dag.nodes[node_id].query, query)

    def test_planar_face_rebinds_keep_captured_body_and_reject_invalid_faces(self):
        for plane_op in ("plane_offset", "plane_perpendicular"):
            with self.subTest(plane_op=plane_op):
                session = Session()
                captured_body_id = session.apply("cylinder", {
                    "origin": [0, 0, 0], "radius": 5, "height": 10,
                })["active_body_id"]
                other_body_id = session.apply("cylinder", {
                    "origin": [0, 0, 0], "radius": 5, "height": 10, "new_body": True,
                })["active_body_id"]
                session.select_body(captured_body_id)
                planar_faces = []
                curved_face = None
                for index in range(len(session.mesh["face_frames"])):
                    try:
                        safe.planar_face_work_plane(session.dag.body, index)
                    except Exception:
                        if curved_face is None:
                            curved_face = index
                    else:
                        planar_faces.append(index)
                self.assertGreaterEqual(len(planar_faces), 2)
                self.assertIsNotNone(curved_face)
                if plane_op == "plane_offset":
                    params = {"reference_mode": "face", "distance": 1.0}
                else:
                    params = {
                        "reference_mode": "face", "plane_ref": None,
                        "direction_u": 1.0, "direction_v": 0.0, "u": 0.0, "v": 0.0,
                    }
                first_face, second_face = planar_faces[:2]
                session.select("face", first_face, captured_body_id)
                self.assertTrue(session.apply(plane_op, params)["ok"])
                node_id = session.dag.order[-1]
                original_query = copy.deepcopy(session.dag.nodes[node_id].query)
                original_frame = copy.deepcopy(session.dag.plane)

                session.select("face", second_face, captured_body_id)
                self.assertTrue(session.edit(node_id, params, rebind_face=True)["ok"])
                self.assertNotEqual(session.dag.nodes[node_id].query, original_query)
                self.assertEqual(session.dag.nodes[node_id].params["body_id"], captured_body_id)
                self.assertNotEqual(session.dag.plane["origin"], original_frame["origin"])

                session.select("face", first_face, captured_body_id)
                self._assert_face_rebind_failure_is_atomic(
                    session, node_id, {**params, "body_id": other_body_id}
                )
                session.select_body(other_body_id)
                session.select("face", first_face, other_body_id)
                self._assert_face_rebind_failure_is_atomic(session, node_id, params)
                session.select_body(captured_body_id)
                session.select("face", curved_face, captured_body_id)
                self._assert_face_rebind_failure_is_atomic(session, node_id, params)

    def test_tangent_rebind_changes_face_on_same_solid_and_rejects_invalid_targets(self):
        session = Session()

        def add_cylinder_union():
            target_id = session.apply("cylinder", {
                "origin": [0, 0, 0], "radius": 5, "height": 10, "new_body": True,
            })["active_body_id"]
            tool_id = session.apply("cylinder", {
                "origin": [6, 0, 0], "radius": 5, "height": 10, "new_body": True,
            })["active_body_id"]
            session.apply("combine", {
                "operation": "union", "target_body_id": target_id,
                "tool_body_ids": [tool_id], "keep_tools": False,
            })
            return target_id

        captured_body_id = add_cylinder_union()
        other_body_id = add_cylinder_union()

        def tangent_face(point):
            for index in range(len(session.mesh["face_frames"])):
                try:
                    safe.tangent_plane_on_cylinder(session.dag.body, index, point)
                except Exception:
                    continue
                return index
            return None

        first_point, second_point = [-5, 0, 5], [11, 0, 5]
        session.select_body(captured_body_id)
        first_face = tangent_face(first_point)
        second_face = tangent_face(second_point)
        self.assertIsNotNone(first_face)
        self.assertIsNotNone(second_face)
        self.assertNotEqual(first_face, second_face)
        session.select("face", first_face, captured_body_id)
        self.assertTrue(session.apply("plane_tangent", {"point": first_point})["ok"])
        node_id = session.dag.order[-1]
        original_query = copy.deepcopy(session.dag.nodes[node_id].query)
        original_frame = copy.deepcopy(session.dag.plane)

        self._assert_face_rebind_failure_is_atomic(
            session, node_id, {"point": first_point, "body_id": other_body_id}
        )
        session.select_body(other_body_id)
        other_face = tangent_face(first_point)
        self.assertIsNotNone(other_face)
        session.select("face", other_face, other_body_id)
        self._assert_face_rebind_failure_is_atomic(session, node_id, {"point": first_point})

        session.select_body(captured_body_id)
        second_face = tangent_face(second_point)
        session.select("face", second_face, captured_body_id)
        self.assertTrue(session.edit(node_id, {"point": second_point}, rebind_face=True)["ok"])
        self.assertNotEqual(session.dag.nodes[node_id].query, original_query)
        self.assertEqual(session.dag.nodes[node_id].params["body_id"], captured_body_id)
        self.assertNotEqual(session.dag.plane["origin"], original_frame["origin"])

        invalid_face = next(
            index for index, frame in enumerate(session.mesh["face_frames"])
            if abs(abs(frame["normal"][2]) - 1.0) < 1e-6
        )
        session.select("face", invalid_face, captured_body_id)
        self._assert_face_rebind_failure_is_atomic(session, node_id, {"point": second_point})

    def test_save_open_preserves_nonlatest_selected_solid_with_face_plane(self):
        session = Session()
        first_body_id = session.apply("box")["active_body_id"]
        session.select("face", 0, first_body_id)
        self.assertTrue(session.apply("plane_offset", {
            "reference_mode": "face", "distance": 2.0,
        })["ok"])
        plane_ref = session.dag.plane["ref"]
        second_body_id = session.apply("box", {
            "origin": [20, 0, 0], "new_body": True,
        })["active_body_id"]
        self.assertNotEqual(first_body_id, second_body_id)
        session.select_body(first_body_id)

        saved = session.save_document()
        self.assertEqual(saved["active_body_id"], first_body_id)
        reopened = Session()
        payload = reopened.load_document(saved)
        self.assertEqual(payload["active_body_id"], first_body_id)
        self.assertEqual(set(reopened.dag.bodies), {first_body_id, second_body_id})
        self.assertEqual(reopened.dag.mesh["bbox"], reopened.dag.body_meshes[first_body_id]["bbox"])
        self.assertEqual(reopened.dag.plane["ref"], plane_ref)
        self.assertEqual(reopened.dag.works.resolve_plane(plane_ref)["ref"], plane_ref)

    def test_rotated_plane_sketch_extrude_and_revolve_replay(self):
        session = Session()
        session.apply("plane_points", {
            "a": [3, 0, 0], "b": [3, 10, 0], "c": [3, 0, 10],
        })
        plane_node_id = session.log[-1]["id"]
        plane_ref = session.dag.plane["ref"]
        session.apply("sketch")
        sketch_id = session.log[-1]["id"]
        first = session.apply("sketch_extrude", {"distance": 4.0})
        self.assertTrue(first["ok"])
        first_bbox = copy.deepcopy(first["bbox"])
        self.assertEqual(session.dag.nodes[session.log[-1]["id"]].params["source_sketch_id"], sketch_id)
        rotated = session.edit(plane_node_id, {
            "a": [0, 4, 0], "b": [0, 4, 10], "c": [10, 4, 0],
        })
        self.assertEqual(session.dag.current_sketch()["plane"]["ref"], plane_ref)
        self.assertEqual(session.dag.current_sketch()["plane"]["normal"], (0.0, 1.0, 0.0))
        self.assertNotEqual(rotated["bbox"], first_bbox)
        self.assertGreater(rotated["bbox"]["max"][1], rotated["bbox"]["min"][1])
        saved = session.save_document()
        reopened = Session()
        reopened.load_document(saved)
        self.assertEqual(reopened.dag.current_sketch()["plane"]["ref"], plane_ref)
        self.assertEqual(reopened.dag.mesh["bbox"], rotated["bbox"])

        revolve = Session()
        revolve.apply("plane_points", {
            "a": [0, 0, 0], "b": [0, 10, 0], "c": [0, 0, 10],
        })
        revolve_plane_node = revolve.log[-1]["id"]
        revolve_plane_ref = revolve.dag.plane["ref"]
        revolve.apply("sketch")
        revolve_sketch_id = revolve.log[-1]["id"]
        rev = revolve.apply("sketch_revolve", {"axis_ref": "world-z"})
        self.assertTrue(rev["ok"])
        volume = revolve.dag.body.volume()
        self.assertEqual(rev["bbox"], {"min": [-8.0, -8.0, 0.0], "max": [8.0, 8.0, 4.0]})
        revolve_result = revolve.edit(revolve_plane_node, {
            "a": [0, 0, 0], "b": [10, 0, 0], "c": [0, 0, 10],
        })
        self.assertEqual(revolve.dag.current_sketch()["plane"]["ref"], revolve_plane_ref)
        self.assertEqual(revolve.dag.nodes[revolve.dag.order[-1]].params["source_sketch_id"], revolve_sketch_id)
        self.assertEqual(revolve_result["bbox"], rev["bbox"])
        self.assertAlmostEqual(revolve.dag.body.volume(), volume, delta=1e-6)
        reopened_revolve = Session()
        reopened_revolve.load_document(revolve.save_document())
        self.assertEqual(reopened_revolve.dag.current_sketch()["plane"]["ref"], revolve_plane_ref)

    def test_plane_translation_rebuilds_revolved_sketch(self):
        revolve = Session()
        revolve.apply("plane_points", {
            "a": [0, 0, 0], "b": [0, 10, 0], "c": [0, 0, 10],
        })
        revolve_plane_node = revolve.log[-1]["id"]
        revolve.apply("sketch")
        rev = revolve.apply("sketch_revolve", {"axis_ref": "world-z"})
        self.assertTrue(rev["ok"])
        volume = revolve.dag.body.volume()
        revolve_result = revolve.edit(revolve_plane_node, {
            "a": [0, 0, 2], "b": [10, 0, 2], "c": [0, 0, 12],
        })
        self.assertTrue(revolve_result["ok"])
        self.assertNotEqual(revolve_result["bbox"], rev["bbox"])
        self.assertEqual(revolve_result["bbox"], {"min": [-8.0, -8.0, 2.0], "max": [8.0, 8.0, 6.0]})
        self.assertAlmostEqual(revolve.dag.body.volume(), volume, delta=1e-6)
        reopened = Session()
        reopened.load_document(revolve.save_document())
        self.assertEqual(reopened.dag.mesh["bbox"], revolve_result["bbox"])

    def test_offset_selected_planar_face_is_body_bound(self):
        session = Session()
        session.apply("box")
        body_id = session.dag.active_body_id
        face_id = None
        base = None
        for index in range(len(session.mesh["face_frames"])):
            try:
                base = session.dag.safe.planar_face_work_plane(session.dag.body, index)
            except Exception:
                continue
            face_id = index
            break
        self.assertIsNotNone(face_id)
        session.select("face", face_id)
        result = session.apply("plane_offset", {"reference_mode": "face", "distance": 3.0})
        self.assertTrue(result["ok"])
        offset_node = session.dag.nodes[session.log[-1]["id"]]
        self.assertEqual(offset_node.params["body_id"], body_id)
        expected = tuple(base["origin"][i] + base["normal"][i] * 3 for i in range(3))
        for actual, wanted in zip(session.dag.plane["origin"], expected):
            self.assertAlmostEqual(actual, wanted, places=6)
        session.select("face", face_id)
        perpendicular = session.apply("plane_perpendicular", {
            "reference_mode": "face", "plane_ref": None, "direction_u": 1.0,
            "direction_v": 0.0, "u": 0.0, "v": 0.0,
        })
        self.assertTrue(perpendicular["ok"])
        perpendicular_node = session.dag.nodes[session.log[-1]["id"]]
        self.assertEqual(perpendicular_node.params["body_id"], body_id)
        plane_ref = session.dag.plane["ref"]
        session.apply("box", {"new_body": True})
        self.assertNotEqual(session.dag.active_body_id, body_id)
        self.assertEqual(session.dag.nodes[offset_node.id].params["body_id"], body_id)
        self.assertEqual(session.dag.nodes[perpendicular_node.id].params["body_id"], body_id)
        self.assertEqual(session.dag.plane["ref"], plane_ref)

        curved = Session()
        curved.apply("cylinder", {"radius": 5.0, "height": 10.0})
        side_id = None
        for index in range(len(curved.mesh["face_frames"])):
            try:
                curved.dag.safe.tangent_plane_on_cylinder(curved.dag.body, index, [5, 0, 5])
            except Exception:
                continue
            side_id = index
            break
        self.assertIsNotNone(side_id)
        curved.select("face", side_id)
        prior = copy.deepcopy(curved.log)
        with self.assertRaises(HistoryReplayError):
            curved.apply("plane_offset", {"reference_mode": "face", "distance": 1.0})
        self.assertEqual(curved.log, prior)
        with self.assertRaises(HistoryReplayError):
            curved.apply("plane_perpendicular", {"reference_mode": "face", "plane_ref": None})
        self.assertEqual(curved.log, prior)

    def test_sketch_features_retain_face_plane_body_dependencies(self):
        cases = (
            ("plane_tangent", "sketch_extrude"),
            ("plane_tangent", "sketch_revolve"),
            ("plane_offset", "sketch_extrude"),
            ("plane_perpendicular", "sketch_extrude"),
        )
        for plane_op, feature_op in cases:
            with self.subTest(plane_op=plane_op, feature_op=feature_op):
                session = Session()
                session.apply("box")
                earlier_body_id = session.dag.active_body_id
                session.apply("plane_angle", {
                    "plane_ref": "world-xy", "axis_mode": "endpoints",
                    "axis_a": [0, 0, 0], "axis_b": [10, 0, 0], "angle_deg": 30,
                })
                angle_ref = session.dag.plane["ref"]
                session.apply("cylinder", {
                    "origin": [20, -4, 3], "radius": 5, "height": 14, "new_body": True,
                })
                cylinder_id = session.dag.active_body_id
                face_id = None
                for index in range(len(session.mesh["face_frames"])):
                    try:
                        if plane_op == "plane_tangent":
                            safe.tangent_plane_on_cylinder(session.dag.body, index, [23, 0, 9])
                        else:
                            safe.planar_face_work_plane(session.dag.body, index)
                    except Exception:
                        continue
                    face_id = index
                    break
                self.assertIsNotNone(face_id)
                session.select("face", face_id, cylinder_id)
                if plane_op == "plane_tangent":
                    params = {"point": [23, 0, 9]}
                elif plane_op == "plane_offset":
                    params = {"reference_mode": "face", "distance": 1.0}
                else:
                    params = {
                        "reference_mode": "face", "plane_ref": None,
                        "direction_u": 1.0, "direction_v": 0.0, "u": 0.0, "v": 0.0,
                    }
                self.assertTrue(session.apply(plane_op, params)["ok"])
                face_plane_id = session.dag.order[-1]
                self.assertEqual(session.dag.nodes[face_plane_id].params["body_id"], cylinder_id)
                session.apply("plane_select", {"plane_ref": angle_ref})
                session.apply("sketch")
                sketch_id = session.dag.order[-1]
                feature_params = {"distance": 4.0} if feature_op == "sketch_extrude" else {"axis_ref": "world-x"}
                result = session.apply(feature_op, feature_params)

                feature_id = session.dag.order[-1]
                self.assertTrue(result["ok"])
                self.assertIn(earlier_body_id, session.dag.order)
                self.assertIn(cylinder_id, session.dag.order)
                self.assertEqual(session.dag.nodes[face_plane_id].params["body_id"], cylinder_id)
                self.assertEqual(session.dag.nodes[feature_id].params["source_sketch_id"], sketch_id)
                self.assertEqual(session.dag.active_body_id, feature_id)
                self.assertEqual(session.dag.current_sketch()["plane"]["ref"], angle_ref)

                reopened = Session()
                reopened.load_document(session.save_document())
                self.assertIn(cylinder_id, reopened.dag.order)
                self.assertEqual(reopened.dag.nodes[face_plane_id].params["body_id"], cylinder_id)
                self.assertEqual(reopened.dag.nodes[feature_id].params["source_sketch_id"], sketch_id)
                self.assertEqual(reopened.dag.current_sketch()["plane"]["ref"], angle_ref)

    def test_midplane_and_perpendicular(self):
        dag = HistoryDAG(safe)
        upper = dag.add("plane_offset", {
            "reference_mode": "plane", "plane_ref": "world-xy", "distance": 10.0,
        })
        mid = dag.add("plane_midplane", {
            "plane_a_ref": "world-xy", "plane_b_ref": f"plane:{upper.id}",
        })
        self.assertAlmostEqual(dag.plane["origin"][2], 5.0)
        self.assertEqual(dag.plane["normal"], (0.0, 0.0, 1.0))
        self.assertEqual(dag.plane["ref"], f"plane:{mid.id}")
        opposite = safe.plane_frame((0, 0, 10), (0, 0, -1), (1, 0, 0))
        midpoint = safe.midplane_between_planes(safe.work_plane("xy"), opposite)
        self.assertAlmostEqual(midpoint["origin"][2], 5.0)
        with self.assertRaises(safe.KernelAssertError):
            safe.midplane_between_planes(safe.work_plane("xy"), safe.work_plane("xz"))

        perpendicular = safe.perpendicular_plane(safe.work_plane("xy"), (1, 0), (0, 0))
        self.assertEqual(perpendicular["origin"], (0.0, 0.0, 0.0))
        self.assertAlmostEqual(abs(perpendicular["normal"][1]), 1.0)
        self.assertAlmostEqual(perpendicular["normal"][2], 0.0, places=7)
        translated = safe.plane_frame((3, 4, 5), (0, 1, 0), (0, 0, 1))
        placed = safe.perpendicular_plane(translated, (0, 1), (2, 6))
        self.assertEqual(placed["origin"], (9.0, 4.0, 7.0))
        assert_frame(self, placed)
        with self.assertRaises(safe.KernelAssertError):
            safe.perpendicular_plane(safe.work_plane("xy"), (0, 0), (0, 0))

    def test_two_edges_and_three_points(self):
        a = {"origin": (0, 0, 0), "direction": (1, 0, 0)}
        b = {"origin": (0, 0, 0), "direction": (0, 1, 0)}
        frame = safe.plane_through_two_lines(a, b)
        self.assertAlmostEqual(abs(frame["normal"][2]), 1.0)
        assert_frame(self, frame)
        with self.assertRaises(safe.KernelAssertError):
            safe.plane_through_two_lines(a, {"origin": (0, 0, 1), "direction": (0, 1, 0)})
        with self.assertRaises(safe.KernelAssertError):
            safe.plane_through_two_lines(a, {"origin": (0, 1, 0), "direction": (1, 0, 0)})

        dag = HistoryDAG(safe)
        axis_a = dag.add("axis_points", {"a": [0, 0, 0], "b": [10, 0, 0]})
        axis_b = dag.add("axis_points", {"a": [0, 0, 0], "b": [0, 10, 0]})
        two_edges = dag.add("plane_two_edges", {
            "edge_a_mode": "axis", "edge_a_ref": f"axis:{axis_a.id}",
            "edge_b_mode": "axis", "edge_b_ref": f"axis:{axis_b.id}",
        })
        self.assertEqual(dag.plane["ref"], f"plane:{two_edges.id}")

        points_dag = HistoryDAG(safe)
        point_nodes = [
            points_dag.add("point_xyz", {"origin": point, "name": name})
            for point, name in (([3, 4, 5], "a"), ([13, 4, 5], "b"), ([3, 14, 5], "c"))
        ]
        three = points_dag.add("plane_points", {
            "a_ref": "a", "b_ref": "b", "c_ref": "c",
        })
        self.assertEqual(points_dag.plane["origin"], (3.0, 4.0, 5.0))
        self.assertEqual(points_dag.plane["ref"], f"plane:{three.id}")
        self.assertEqual(len(point_nodes), 3)
        coordinate_dag = HistoryDAG(safe)
        coordinate_dag.add("plane_points", {
            "a": [3, 4, 5], "b": [13, 4, 5], "c": [3, 14, 5],
        })
        self.assertEqual(coordinate_dag.plane["origin"], (3.0, 4.0, 5.0))
        with self.assertRaises(safe.KernelAssertError):
            safe.plane_from_points((0, 0, 0), (1, 1, 1), (2, 2, 2))
        with self.assertRaises(HistoryReplayError):
            HistoryDAG(safe).add("plane_points", {
                "a": [0, 0, 0], "b": [1, 1, 1], "c": [2, 2, 2],
            })

    def test_along_path_stations(self):
        absolute = safe.plane_along_path((10, 20, 30), end=(20, 20, 30), distance=15)
        self.assertEqual(absolute["origin"], (25.0, 20.0, 30.0))
        tracker_station = safe.plane_along_path((0, 0, 0), end=(10, 0, 0), distance=5)
        self.assertEqual(tracker_station["origin"], (5.0, 0.0, 0.0))
        proportional = safe.plane_along_path(
            (10, 20, 30), end=(20, 20, 30), extent_mode="fraction", fraction=0.5,
        )
        self.assertEqual(proportional["origin"], (15.0, 20.0, 30.0))
        target = safe.plane_along_path(
            (10, 20, 30), end=(20, 20, 30), extent_mode="to_object", target_point=(17, 25, 30),
        )
        self.assertEqual(target["origin"], (17.0, 20.0, 30.0))
        assert_frame(self, target)

        dag = HistoryDAG(safe)
        axis = dag.add("axis_points", {"a": [3, 4, 5], "b": [13, 4, 5]})
        path = dag.add("plane_along_path", {
            "path_mode": "axis", "axis_ref": f"axis:{axis.id}",
            "extent_mode": "distance", "distance": 5.0,
        })
        self.assertEqual(dag.plane["origin"], (8.0, 4.0, 5.0))
        self.assertEqual(dag.plane["ref"], f"plane:{path.id}")
        with self.assertRaises(safe.KernelAssertError):
            safe.plane_along_path((0, 0, 0), end=(0, 0, 0), distance=1)
        with self.assertRaises(safe.KernelAssertError):
            safe.plane_along_path((0, 0, 0), direction=(1, 0, 0), extent_mode="fraction", fraction=0.5)
        with self.assertRaises(safe.KernelAssertError):
            safe.plane_along_path((0, 0, 0), end=(1, 0, 0), extent_mode="curve")
        with self.assertRaises(HistoryReplayError):
            HistoryDAG(safe).add("plane_along_path", {"path_mode": "curve"})

    def test_reference_failures_are_atomic(self):
        dag = HistoryDAG(safe)
        original = dag.add("plane_points", {"a": [3, 4, 5], "b": [13, 4, 5], "c": [3, 14, 5]})
        prior = copy.deepcopy(dag.to_list())
        active_plane = copy.deepcopy(dag.plane)
        for reference in (
            "plane:missing", f"plane:n{dag._next_id}", f"plane:n{dag._next_id + 1}",
        ):
            with self.assertRaises(HistoryReplayError):
                dag.add("plane_midplane", {
                    "plane_a_ref": f"plane:{original.id}", "plane_b_ref": reference,
                })
            self.assertEqual(dag.to_list(), prior)
            self.assertEqual(dag.plane, active_plane)

        self_ref = HistoryDAG(safe)
        with self.assertRaises(HistoryReplayError):
            self_ref.add("plane_select", {"plane_ref": "plane:n1"})
        self.assertEqual(self_ref.order, [])

    def test_edit_rollback_and_sketch_feature_round_trip(self):
        session = Session()
        first = session.apply("plane_points", {
            "a": [0, 0, 3], "b": [10, 0, 3], "c": [0, 10, 3],
        })
        plane_node_id = session.log[-1]["id"]
        plane_ref = session.dag.plane["ref"]
        session.apply("plane_select", {"plane_ref": plane_ref})
        session.apply("sketch")
        sketch_node_id = session.log[-1]["id"]
        sketch_plane = session.dag.current_sketch()["plane"]
        self.assertEqual(sketch_plane["ref"], plane_ref)
        feature = session.apply("sketch_extrude", {"distance": 4.0})
        feature_node = session.dag.nodes[session.log[-1]["id"]]
        self.assertEqual(feature_node.params["source_sketch_id"], sketch_node_id)
        original_bounds = copy.deepcopy(feature["bbox"])
        original_body_id = feature_node.params.get("body_id")

        changed = session.edit(plane_node_id, {
            "a": [20, 0, 10], "b": [30, 0, 10], "c": [20, 10, 10],
        })
        bounds = changed["bbox"]
        self.assertAlmostEqual(bounds["min"][0] - original_bounds["min"][0], 20.0, places=5)
        self.assertAlmostEqual(bounds["min"][2] - original_bounds["min"][2], 7.0, places=5)
        current = session.dag.current_sketch()
        self.assertEqual(current["plane"]["ref"], plane_ref)
        self.assertEqual(current["plane"]["origin"], (20.0, 0.0, 10.0))
        feature_node = session.dag.nodes[feature_node.id]
        self.assertEqual(feature_node.params["source_sketch_id"], sketch_node_id)
        if original_body_id is not None:
            self.assertEqual(feature_node.params.get("body_id"), original_body_id)
        self.assertEqual(feature_node.params["sketch"]["plane_ref"], plane_ref)

        history_before = copy.deepcopy(session.dag.to_list())
        payload_before = session.payload()
        selection_before = {"kind": "face", "id": 0}
        session.dag.selection = copy.deepcopy(selection_before)
        serialized_before = session._document_bytes()[1]
        with self.assertRaises(HistoryReplayError):
            session.edit(plane_node_id, {
                "a": [0, 0, 0], "b": [1, 1, 1], "c": [2, 2, 2],
            })
        self.assertEqual(session.dag.to_list(), history_before)
        self.assertEqual(session.dag.selection, selection_before)
        self.assertEqual(session.dag.active_body_id, payload_before["active_body_id"])
        self.assertEqual(session.dag.mesh["bbox"], payload_before["bbox"])
        self.assertEqual(session._document_bytes()[1], serialized_before)

        saved = session.save_document()
        reopened = Session()
        reopened.load_document(saved)
        self.assertEqual(reopened.dag.current_sketch()["plane"]["ref"], plane_ref)
        reopened_feature = reopened.dag.nodes[feature_node.id]
        self.assertEqual(reopened_feature.params["source_sketch_id"], sketch_node_id)
        if original_body_id is not None:
            self.assertEqual(reopened_feature.params.get("body_id"), original_body_id)
        self.assertEqual(reopened.dag.mesh["bbox"], session.dag.mesh["bbox"])
        self.assertTrue(any(row["op"] == "plane_select" for row in saved["history"]))
        self.assertEqual(first["ok"], True)

    def test_new_body_flag_round_trips(self):
        session = Session()
        session.apply("box", {"new_body": True})
        node_id = session.log[-1]["id"]
        self.assertIs(session.dag.nodes[node_id].params["new_body"], True)
        reopened = Session()
        reopened.load_document(session.save_document())
        self.assertIs(reopened.dag.nodes[node_id].params["new_body"], True)

    def test_scope_is_eight_distinct_commands(self):
        self.assertEqual(set(CONSTRUCTION_PLANE_OPS), {
            "plane_offset", "plane_angle", "plane_tangent", "plane_midplane",
            "plane_perpendicular", "plane_two_edges", "plane_points", "plane_along_path",
        })
        self.assertNotEqual("plane_perpendicular", "plane_along_path")


if __name__ == "__main__":
    unittest.main(verbosity=2)
