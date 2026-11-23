from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest

from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_FACE

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "phase1"))
from viewer import HistoryReplayError, Session, _hist


class ConstructionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "saved.json"
        self.session = Session(document_backup_path=self.path)
        self.safe = self.session.dag.safe

    def tearDown(self):
        self.directory.cleanup()

    def vector(self, actual, expected):
        self.assertEqual(len(actual), len(expected))
        for a, b in zip(actual, expected):
            self.assertAlmostEqual(a, b, places=6)

    def box(self, origin=(0, 0, 0), dimensions=(10, 10, 10)):
        self.session.apply("box", dict(origin=list(origin), **dict(zip(("length", "width", "height"), dimensions))))
        return self.session.dag.body

    def edge(self, body, a, b):
        frames = self.safe.tessellate(body)["edge_frames"]
        for index in range(len(frames)):
            try:
                axis = self.safe.axis_from_edge(body, index)
            except self.safe.KernelAssertError:
                continue
            ends = {tuple(round(v, 6) for v in axis[key]) for key in ("start", "end")}
            if ends == {tuple(a), tuple(b)}:
                return index
        self.fail(f"missing real edge {a}-{b}")

    def face(self, body, center):
        for index in range(body.face_count()):
            try:
                axis = self.safe.axis_perpendicular_face(body, index)
            except self.safe.KernelAssertError:
                continue
            if all(abs(a - b) < 1e-6 for a, b in zip(axis["origin"], center)):
                return index
        self.fail(f"missing planar face {center}")

    def plane(self, origin, normal):
        return dict(origin=origin, normal=normal)

    def reject(self, action, message=None):
        def geometry():
            return {
                key: (body.volume(), body.bounding_box(), body.face_count(),
                      copy.deepcopy(self.session.dag.body_meshes[key]))
                for key, body in self.session.dag.bodies.items()
            }

        saved = self.session.save_document_to_backup()
        before = self.session.save_document()
        parameters = copy.deepcopy(self.session.payload()["parameters"])
        shapes = geometry()
        features = copy.deepcopy(self.session.dag.works.as_dict())
        selection = (self.session.dag.active_body_id, copy.deepcopy(self.session.dag.selection))
        errors = (HistoryReplayError, ValueError, self.safe.KernelAssertError)
        rejection = self.assertRaisesRegex(errors, message) if message else self.assertRaises(errors)
        with rejection:
            action()
        self.assertEqual(self.session.save_document(), before)
        self.assertEqual(self.session.payload()["parameters"], parameters)
        self.assertEqual(geometry(), shapes)
        self.assertEqual(self.session.dag.works.as_dict(), features)
        self.assertEqual((self.session.dag.active_body_id, self.session.dag.selection), selection)
        self.assertEqual(self.path.read_bytes(), saved)
        self.assertEqual(self.session._document_bytes(include_replay=True)[1], saved)
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(), hashlib.sha256(saved).hexdigest())

    def apply(self, op, **params):
        result = self.session.apply(op, dict(params, name="test-feature"))
        self.assertTrue(result["ok"], result.get("error"))
        node = self.session.dag.order[-1]
        before = self.session.dag.works.as_dict()
        reopened = Session(document_backup_path=self.path)
        reopened.load_document(self.session.save_document())
        self.assertEqual(reopened.dag.works.as_dict(), before)
        self.session.edit(node, {"name": "edited-feature"})
        self.assertEqual(self.session.dag.nodes[node].params["name"], "edited-feature")
        self.session.undo()
        self.assertEqual(self.session.dag.works.as_dict(), before)
        self.session.redo()
        self.session.edit(node, {"name": "test-feature"})
        self.session.dag.rebuild()
        self.assertEqual(self.session.dag.works.as_dict(), before)
        return self.session.dag.works

    def contains(self, plane, *points):
        for point in points:
            residual = sum((x - o) * n for x, o, n in zip(point, plane["origin"], plane["normal"]))
            self.assertAlmostEqual(residual, 0, places=6)

    def test_offset_plane(self):
        self.session.apply("plane_offset", {"plane_ref": "world-xy", "distance": 0})
        source = self.session.dag.order[-1]
        stale = self.session.dag.plane["ref"]
        self.session.apply("delete_feature", {"feature_id": source})
        self.assertNotIn(stale, self.session.dag.works.planes)
        plane = self.apply("plane_offset", plane_ref="world-xy", distance=5).plane
        self.vector(plane["origin"], (0, 0, 5))
        self.vector(plane["normal"], (0, 0, 1))
        self.reject(lambda: self.session.apply("plane_offset", {"plane_ref": stale, "distance": 5}), f"unknown work plane '{stale}'")

    def test_plane_at_angle(self):
        params = dict(plane_ref="world-xy", axis_mode="endpoints", axis_a=[0, 0, 0],
                      axis_b=[10, 0, 0], angle_deg=30)
        plane = self.apply("plane_angle", **params).plane
        self.contains(plane, (0, 0, 0), (10, 0, 0))
        self.assertAlmostEqual(math.degrees(math.acos(plane["normal"][2])), 30)
        self.reject(lambda: self.session.apply("plane_angle", dict(params, axis_b=[0, 0, 0])), "zero-length direction")

    def test_tangent_plane(self):
        self.session.apply("cylinder", {"radius": 5, "height": 10})
        face = next(i for i, f in enumerate(self.session.dag.mesh["face_surfaces"]) if f["kind"] == "cylinder")
        self.session.select("face", face)
        plane = self.apply("plane_tangent", point=[5, 0, 5]).plane
        self.vector(plane["origin"], (5, 0, 5))
        self.vector(plane["normal"], (1, 0, 0))
        self.assertAlmostEqual(math.hypot(*plane["origin"][:2]), 5)
        self.vector(plane["normal"], tuple(v / 5 for v in plane["origin"][:2]) + (0,))
        self.session.select("face", face)
        self.reject(lambda: self.session.apply("plane_tangent", {"point": [6, 0, 5]}), "point is off the selected face")

    def test_midplane(self):
        self.session.apply("plane_offset", {"plane_ref": "world-xy", "distance": 10})
        upper = self.session.dag.plane["ref"]
        plane = self.apply("plane_midplane", plane_a_ref="world-xy", plane_b_ref=upper).plane
        self.contains(plane, (0, 0, 5), (10, 0, 5), (0, 10, 5))
        self.assertAlmostEqual(plane["origin"][2], 5)
        self.assertAlmostEqual(10 - plane["origin"][2], 5)
        self.reject(lambda: self.session.apply("plane_midplane", {"plane_a_ref": "world-xy", "plane_b_ref": "world-yz"}), "midplane references must be parallel")

    def test_perpendicular_plane(self):
        params = dict(reference_mode="plane", plane_ref="world-xy", direction_u=1, direction_v=0, u=0, v=0)
        plane = self.apply("plane_perpendicular", **params).plane
        self.contains(plane, (0, 0, 0), (10, 0, 0), (0, 0, 5))
        self.assertAlmostEqual(plane["normal"][2], 0)
        self.reject(lambda: self.session.apply("plane_perpendicular", dict(params, direction_u=0)), "zero-length direction")

    def test_plane_through_two_edges(self):
        self.box()
        body = self.session.dag.active_body_id
        x = ((0, 0, 0), (10, 0, 0))
        y = ((0, 0, 0), (0, 10, 0))

        def pick(ends):
            index = self.edge(self.session.dag.body, *ends)
            query = _hist.picked_query_from_selection({"kind": "edge", "id": index}, self.session.dag.mesh)
            return {"body_id": body, "query": query}

        plane = self.apply("plane_two_edges", picked_refs={"edge_a": pick(x), "edge_b": pick(y)}).plane
        self.contains(plane, *x, *y)
        skew = ((0, 0, 10), (0, 10, 10))
        self.reject(lambda: self.session.apply("plane_two_edges", {
            "picked_refs": {"edge_a": pick(x), "edge_b": pick(skew)},
        }), "two-edge references are skew")

    def test_plane_through_three_points(self):
        params = dict(a=[0, 0, 0], b=[10, 0, 0], c=[0, 10, 0])
        plane = self.apply("plane_points", **params).plane
        self.contains(plane, *params.values())
        self.reject(lambda: self.session.apply("plane_points", dict(params, c=[5, 0, 0])), "zero-length direction")

    def test_plane_along_path(self):
        params = dict(path_mode="segment", start=[0, 0, 0], end=[10, 0, 0], extent_mode="distance", distance=5)
        plane = self.apply("plane_along_path", **params).plane
        self.vector(plane["origin"], (5, 0, 0))
        self.vector(plane["normal"], (1, 0, 0))
        self.reject(lambda: self.session.apply("plane_along_path", dict(params, end=[0, 0, 0])), "path segment must have nonzero length")

    def test_axis_through_cylinder_cone_torus(self):
        self.session.apply("cylinder", dict(origin=[0, 0, 0], radius=2, height=10))
        axis = self.apply("axis_analytic", index=0).axis
        self.vector(axis["origin"][:2], (0, 0))
        self.vector(axis["direction"], (0, 0, 1))
        for z in (0, 10):
            self.vector(tuple(o + (z - axis["origin"][2]) * d / axis["direction"][2]
                              for o, d in zip(axis["origin"], axis["direction"])), (0, 0, z))
        self.reject(lambda: self.safe.axis_analytic(self.safe.sphere(), 0))
        self.vector(self.safe.axis_analytic(self.safe.torus(), 0)["direction"], (0, 0, 1))
        self.session.apply("sphere", {"new_body": True, "radius": 5})
        self.reject(lambda: self.session.apply("axis_analytic", {"index": 0}), "expected cylinder, cone or torus")

    def test_axis_perpendicular_to_face(self):
        body = self.box()
        centers = []
        for face in self.safe._brep_features().subshapes(body.raw, TopAbs_FACE):
            props = GProp_GProps()
            BRepGProp.SurfaceProperties_s(face, props)
            centers.append(props.CentreOfMass().Coord())
        top = max(centers, key=lambda center: center[2])
        self.vector(top, (5, 5, 10))
        axis = self.apply("axis_normal", index=self.face(body, top)).axis
        self.vector(axis["origin"], (5, 5, 10))
        self.vector(axis["origin"], top)
        self.vector(axis["direction"], (0, 0, 1))
        self.reject(lambda: self.safe.axis_perpendicular_face(self.safe.cylinder(), 0))
        self.session.apply("cylinder", {"new_body": True})
        curved = next(i for i, f in enumerate(self.session.dag.mesh["face_surfaces"]) if f["kind"] == "cylinder")
        self.reject(lambda: self.session.apply("axis_normal", {"index": curved}), "expected a planar face")

    def test_axis_through_two_planes(self):
        axis = self.apply("axis_planes", a_ref="yz", b_ref="xz").axis
        self.vector(axis["origin"], (0, 0, 0))
        self.vector(axis["direction"], (0, 0, 1))
        self.reject(lambda: self.apply("axis_planes", a_ref="xy", b_ref="xy"), "axis_from_planes: planes are parallel")
        self.reject(lambda: self.apply("axis_planes", a_ref="xy", b_ref=self.plane((0, 0, 10), (0, 0, 1))),
                    "axis_from_planes: planes are parallel")
        a = self.plane((2, 0, 0), (1, 0, 0))
        b = self.plane((0, 3, 0), (1, 1, 0))
        axis = self.safe.axis_from_planes(a, b)
        self.assertAlmostEqual(axis["origin"][0], 2)
        self.assertAlmostEqual(sum(axis["origin"][:2]), 3)

    def test_axis_through_two_points(self):
        axis = self.apply("axis_points", a=[0, 0, 0], b=[0, 0, 10]).axis
        self.vector(axis["origin"], (0, 0, 0))
        self.vector(axis["direction"], (0, 0, 1))
        self.vector(self.safe._cross(
            tuple(a - b for a, b in zip((0, 0, 10), axis["origin"])), axis["direction"]), (0, 0, 0))
        self.reject(lambda: self.apply("axis_points", a=[0, 0, 0], b=[0, 0, 0]), "zero-length direction")

    def test_axis_through_edge(self):
        body = self.box((0, 0, 5))
        index = self.edge(body, (10, 0, 5), (10, 10, 5))
        axis = self.apply("axis_edge", index=index).axis
        self.vector(axis["start"], (10, 0, 5))
        self.vector(axis["end"], (10, 10, 5))
        self.vector(axis["direction"], (0, 1, 0))
        self.reject(lambda: self.apply("axis_edge", index={"kind": "vertex", "id": 0}))
        self.session.select("vertex", 0)
        self.reject(lambda: self.session.apply("axis_edge"), "axis through edge requires an edge selection")

    def test_selected_edge_axis_and_explicit_edit_keep_stable_reference(self):
        body = self.box((0, 0, 5))
        selected = self.edge(body, (10, 0, 5), (10, 10, 5))
        self.session.select("edge", selected)
        self.session.apply("axis_edge", {"name": "selected-axis"})
        node_id = self.session.dag.order[-1]
        ids = list(self.session.dag.order)

        def assert_axis(ends):
            axis = self.session.dag.works.resolve_axis("selected-axis")
            self.assertEqual(axis["ref"], f"axis:{node_id}")
            self.assertEqual({axis["start"], axis["end"]}, set(ends))
            self.assertEqual(self.session.dag.order, ids)

        assert_axis(((10, 0, 5), (10, 10, 5)))
        explicit = self.edge(body, (0, 0, 5), (10, 0, 5))
        self.session.edit(node_id, {"index": explicit})
        assert_axis(((0, 0, 5), (10, 0, 5)))
        self.session.undo()
        assert_axis(((10, 0, 5), (10, 10, 5)))
        self.session.redo()
        assert_axis(((0, 0, 5), (10, 0, 5)))

    def test_point_at_vertex(self):
        body = self.box()
        for index in range(8):
            if self.safe.point_at_vertex(body, index)["origin"] == (10, 0, 0):
                break
        point = self.apply("point_vertex", index=index).point
        self.vector(point["origin"], (10, 0, 0))
        self.reject(lambda: self.apply("point_vertex", index=9999))
        self.session.apply("box", {"new_body": True, "length": 10, "width": 10, "height": 10})
        deleted = self.session.dag.active_body_id
        ident = next(v["id"] for v in self.session.dag.mesh["vertices"] if list(v["position"]) == [10, 0, 0])
        self.session.select("vertex", ident, deleted)
        self.session.apply("delete_feature", {"feature_id": deleted})
        self.assertNotIn(deleted, self.session.dag.bodies)
        self.reject(lambda: self.session.select("vertex", ident, deleted), "selections must reference the active body")
        self.session.reset()
        seed = self.session.dag.active_body_id
        self.session.select("vertex", ident, seed)
        self.session.apply("delete_feature", {"feature_id": seed})
        self.assertFalse(self.session.dag.bodies)
        self.reject(lambda: self.apply("point_vertex", index=ident), "point_vertex needs a part")

    def test_point_through_two_edges(self):
        body = self.box()
        x = self.edge(body, (0, 0, 0), (10, 0, 0))
        y = self.edge(body, (0, 0, 0), (0, 10, 0))
        skew = self.edge(body, (0, 0, 10), (0, 10, 10))
        point = self.apply("point_edges", index=x, other_index=y).point
        self.vector(point["origin"], (0, 0, 0))
        self.reject(lambda: self.apply("point_edges", index=x, other_index=skew), "edges are skew")

    def test_point_through_three_planes(self):
        a, b, c = (self.plane((2, 0, 0), (1, 0, 0)), self.plane((0, 3, 0), (0, 1, 0)), self.plane((0, 0, 4), (0, 0, 1)))
        point = self.apply("point_planes", a_ref=a, b_ref=b, c_ref=c).point
        self.vector(point["origin"], (2, 3, 4))
        for plane in (a, b, c):
            self.assertLessEqual(abs(self.safe._dot3(tuple(point["origin"][i] - plane["origin"][i] for i in range(3)), plane["normal"])), 1e-6)
        self.reject(lambda: self.apply("point_planes", a_ref=a, b_ref=a, c_ref=c), "axis_from_planes: planes are parallel")
        parallel = self.plane((3, 0, 0), (1, 0, 0))
        self.reject(lambda: self.apply("point_planes", a_ref=a, b_ref=parallel, c_ref=c),
                    "axis_from_planes: planes are parallel")

    def test_point_at_center_of_circle_sphere_torus(self):
        self.session.apply("cylinder", dict(origin=[2, 3, 0], radius=2, height=10))
        body = self.session.dag.body
        for index in range(len(self.safe.tessellate(body)["edge_frames"])):
            try:
                center = self.safe.point_analytic_center(body, "edge", index)["origin"]
            except self.safe.KernelAssertError:
                continue
            if abs(center[2]) < 1e-6:
                break
        self.vector(self.apply("point_center", topology="edge", index=index).point["origin"], (2, 3, 0))
        self.vector(self.safe.point_analytic_center(self.safe.sphere(), "face", 0)["origin"], (0, 0, 0))
        self.vector(self.safe.point_analytic_center(self.safe.torus(center=(5, 0, 0)), "face", 0)["origin"], (5, 0, 0))
        self.reject(lambda: self.safe.point_analytic_center(self.safe.box(), "face", 0))
        for op, params, center in (
            ("sphere", {"origin": [0, 0, 0]}, (0, 0, 0)),
            ("torus", {"origin": [5, 0, 0]}, (5, 0, 0)),
        ):
            self.session.apply(op, dict(params, new_body=True))
            point = self.apply("point_center", topology="face", index=0).point
            self.vector(point["origin"], center)
        self.session.apply("box", {"new_body": True, "length": 10, "width": 10, "height": 10})
        self.reject(lambda: self.session.apply("point_center", {"topology": "face", "index": 0}), "selected topology has no supported unique center")

    def test_point_at_edge_and_plane(self):
        body = self.box((5, 5, 0))
        edge = self.edge(body, (5, 5, 0), (5, 5, 10))
        plane = self.plane((0, 0, 3), (0, 0, 1))
        point = self.apply("point_edge_plane", index=edge, plane_ref=plane).point["origin"]
        self.vector(point, (5, 5, 3))
        self.contains(plane, point)
        self.assertAlmostEqual(math.dist((5, 5, 0), point) + math.dist(point, (5, 5, 10)), 10, places=6)
        other = self.safe.box((0, 0, 2))
        parallel = self.edge(other, (0, 0, 2), (10, 0, 2))
        self.reject(lambda: self.safe.point_edge_plane(other, parallel, self.safe.work_plane("xy")))
        self.vector(self.safe.point_edge_plane(body, edge, self.plane((0, 0, 20), (0, 0, 1)))["origin"], (5, 5, 20))
        self.session.apply("box", {"origin": [0, 0, 2], "length": 10, "width": 10, "height": 10, "new_body": True})
        parallel = self.edge(self.session.dag.body, (0, 0, 2), (10, 0, 2))
        self.reject(lambda: self.session.apply("point_edge_plane", {"index": parallel, "plane_ref": "world-xy"}), "point_axis_plane: axis is parallel to plane")

    def test_point_along_path(self):
        body = self.box()
        edge = self.edge(body, (0, 0, 0), (10, 0, 0))
        point = self.apply("point_path", index=edge, distance=4).point
        self.vector(point["origin"], (4, 0, 0))
        self.assertAlmostEqual(point["parameter"], .4)
        self.reject(lambda: self.apply("point_path", index=edge, distance=11), "distance is outside path")
        self.vector(self.safe.point_along_path(body, edge, 0)["origin"], (0, 0, 0))

    def test_user_coordinate_system(self):
        ucs = self.apply("ucs", origin=[1, 2, 3], x=[1, 0, 0], y=[0, 1, 0]).systems["test-feature"]
        self.vector(self.safe.ucs_to_world(ucs, (2, 3, 4)), (3, 5, 7))
        axes = [ucs[key] for key in ("xdir", "ydir", "zdir")]
        self.vector(tuple(o + sum(i * v for i, v in zip((2, 3, 4), coords))
                          for o, coords in zip(ucs["origin"], zip(*axes))), (3, 5, 7))
        for i in range(3):
            for j in range(3):
                self.assertAlmostEqual(self.safe._dot3(axes[i], axes[j]), int(i == j))
        self.assertAlmostEqual(self.safe._dot3(axes[0], self.safe._cross(axes[1], axes[2])), 1)
        self.reject(lambda: self.apply("ucs", x=[1, 0, 0], y=[2, 0, 0]), "zero-length direction")

    def test_empty_document_and_missing_topology(self):
        document = self.session.save_document()
        document.update(version=1, history=[])
        document.pop("integrity")
        self.session.load_document(document)
        for op in ("axis_normal", "axis_analytic", "axis_edge", "point_vertex", "point_edges", "point_center", "point_edge_plane", "point_path"):
            with self.subTest(op=op):
                self.reject(lambda: self.apply(op, index=0))
        self.apply("ucs", origin=[1, 2, 3])
        self.vector(self.session.dag.point["origin"], (1, 2, 3))

    def test_replay_edit_save_open_undo_and_downstream(self):
        body = self.box()
        edge = self.edge(body, (0, 0, 0), (10, 0, 0))
        self.apply("point_path", index=edge, distance=4)
        node = self.session.dag.order[-1]
        self.session.edit(node, {"distance": 6})
        self.vector(self.session.dag.point["origin"], (6, 0, 0))
        self.reject(lambda: self.session.edit(node, {"distance": 11}))
        self.session.undo()
        self.vector(self.session.dag.point["origin"], (4, 0, 0))
        self.session.redo()
        self.vector(self.session.dag.point["origin"], (6, 0, 0))
        self.apply("axis_points", a_ref="test-feature", b=[6, 0, 10])
        self.session.apply("plane_axis_point", dict(axis_ref="test-feature", point=[7, 0, 0]))
        self.apply("ucs", origin=[1, 2, 3])
        before = self.session.dag.works.as_dict()
        saved = self.session.save_document_to_backup()
        reopened = Session(document_backup_path=self.path)
        reopened.load_document(json.loads(saved))
        self.assertEqual(reopened.dag.works.as_dict(), before)
        reopened.dag.rebuild()
        self.assertEqual(reopened.dag.works.as_dict(), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
