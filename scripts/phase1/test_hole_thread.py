from __future__ import annotations

import copy
import json
import math
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from OCP.BRep import BRep_Tool
from OCP.BRepAlgoAPI import BRepAlgoAPI_Section
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_FACE, TopAbs_VERTEX
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Shape
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "scripts" / "phase1"))

from phase0 import safe
from viewer import HistoryReplayError, Session


BOX_FIXTURE = ROOT / "scripts" / "phase1" / "fixtures" / "hi005-box.cadworkbench.json"


def selected_surface(body, kind):
    mesh = safe.tessellate(body)
    for surface in mesh.get("face_surfaces", []):
        if surface.get("kind") != kind:
            continue
        face_id = surface["id"]
        if kind == "plane":
            center = mesh["face_frames"][face_id]["centroid"]
            directions = [surface["x_axis"], surface["y_axis"]]
            points = [center]
            for direction in directions:
                for amount in (0.2, -0.2):
                    points.append([center[i] + amount * direction[i] for i in range(3)])
        else:
            axial = surface["v_min"] + surface["extent"] / 2.0
            points = [[
                surface["axis_origin"][i]
                + surface["axis_direction"][i] * axial
                + surface["radial_x"][i] * surface["radius"]
                for i in range(3)
            ]]
        for point in points:
            try:
                hit = safe.face_hit(body, face_id, point, kind)
            except safe.KernelAssertError:
                continue
            return face_id, hit["point"], hit["surface"]
    raise AssertionError(f"no selectable {kind} face")


def internal_m6_body():
    blank = safe.box((0, 0, 0), 20, 20, 12)
    bore = safe.cylinder((10, 10, -1), 2.5, 14)
    return safe.boolean_difference(blank, bore)


def triangle_hit(mesh, face_id):
    triangle = mesh["tri_face_ids"].index(face_id)
    nodes = mesh["indices"][triangle * 3:triangle * 3 + 3]
    return [sum(mesh["positions"][node * 3 + axis] for node in nodes) / 3 for axis in range(3)]


def internal_unf_thread_session(full_length=True):
    session = Session()
    session.apply("box", {"length": 20, "width": 20, "height": 12})
    top = next(surface for surface in session.dag.mesh["face_surfaces"] if surface["kind"] == "plane" and surface["normal"][2] > 0.9)
    session.select("face", top["id"], session.dag.active_body_id, [10, 10, 12])
    session.apply("hole", {"diameter": 5.4102, "depth": 4, "depth_mode": "blind"})
    hole_id = session.dag.order[-1]
    surface = next(surface for surface in session.dag.mesh["face_surfaces"] if surface["kind"] == "cylinder")
    point = [surface["axis_origin"][i] + surface["axis_direction"][i] * (surface["v_min"] + surface["extent"] * 0.9)
             + surface["radial_x"][i] * surface["radius"] for i in range(3)]
    session.select("face", surface["id"], session.dag.active_body_id, point)
    session.apply("thread", {"standard": "Unified UNF v1", "designation": "1/4-28 UNF", "fit_class": "2B",
                             "mode": "modeled", "full_length": full_length, "length": 2, "offset": 0 if full_length else 0.5})
    return session, hole_id


def axial_section_vertices(body, angle, radial_limit=math.inf):
    radial = (math.cos(angle), math.sin(angle))
    section = BRepAlgoAPI_Section(
        body.raw, gp_Pln(gp_Pnt(0, 0, 0), gp_Dir(-radial[1], radial[0], 0))
    )
    if not section.IsDone():
        raise AssertionError("native axial section failed")
    vertices = []
    explorer = TopExp_Explorer(section.Shape(), TopAbs_VERTEX)
    while explorer.More():
        point = BRep_Tool.Pnt_s(TopoDS.Vertex_s(explorer.Current()))
        radius = point.X() * radial[0] + point.Y() * radial[1]
        value = (point.Z(), radius)
        if 1e-4 < radius <= radial_limit and not any(
            abs(value[0] - other[0]) < 1e-6 and abs(value[1] - other[1]) < 1e-6
            for other in vertices
        ):
            vertices.append(value)
        explorer.Next()
    return sorted(vertices)


def section_groove_roots(body, angle, internal, start, end):
    vertices = axial_section_vertices(body, angle, 5.001)
    roots = []
    for index in range(1, len(vertices) - 1):
        z, radius = vertices[index]
        before, after = vertices[index - 1][1], vertices[index + 1][1]
        extremum = radius > max(before, after) + 1e-4 if internal else radius < min(before, after) - 1e-4
        if start + 1e-4 < z < end - 1e-4 and extremum:
            roots.append((z, radius))
    return roots


class HoleThreadGeometryTests(unittest.TestCase):
    def test_shared_finite_vector_validation_for_work_planes_holes_and_face_picks(self):
        body = safe.box((0, 0, 0), 2, 2, 2)
        for invalid in (None, [], [0, 0], "123", [True, 0, 0], [float("nan"), 0, 0], [0, float("inf"), 0]):
            for operation in (
                lambda: safe.plane_frame(invalid, (0, 0, 1), (1, 0, 0)),
                lambda: safe.hole(body, invalid, (0, 0, 1), diameter=1, depth=1),
                lambda: safe.face_hit(body, 0, invalid),
                lambda: safe.hole_thread_overlay(invalid, (0, 0, 1), 2.5, designation="M3x0.5", length=1),
            ):
                with self.subTest(value=invalid, operation=operation), self.assertRaises(safe.KernelAssertError):
                    operation()

    def test_viewer_unc_lh_wire_edges_follow_shaded_mesh(self):
        session = Session()
        session.apply("cylinder", {"origin": [0, 0, 0], "radius": 3.175, "height": 10, "new_body": True})
        body_id = session.dag.active_body_id
        surface = next(f for f in session.dag.body_meshes[body_id]["face_surfaces"] if f["kind"] == "cylinder")
        session.select("face", surface["id"], body_id, [3.175, 0, 5])
        session.apply("thread", {
            "standard": "Unified UNC v1", "designation": "1/4-20 UNC", "pitch": 1.27,
            "fit_class": "2A", "hand": "left", "mode": "modeled", "length": 6, "offset": 2,
            "full_length": False,
        })
        body = session.dag.bodies[body_id]
        mesh = next(entry["mesh"] for entry in session.payload()["bodies"] if entry["id"] == body_id)
        points = [tuple(round(x, 8) for x in mesh["positions"][i:i + 3]) for i in range(0, len(mesh["positions"]), 3)]
        triangle_edges = set()
        for i in range(0, len(mesh["indices"]), 3):
            a, b, c = (points[index] for index in mesh["indices"][i:i + 3])
            triangle_edges.update((frozenset((a, b)), frozenset((b, c)), frozenset((c, a))))
        canonical, raw_edges = safe._unique_edge_polylines(body.raw, safe.TESSELLATION_DEFLECTION)
        self.assertEqual(len(mesh["edges"]), len(raw_edges))
        for index, polyline in enumerate(mesh["edges"]):
            with self.subTest(edge=index):
                self.assertGreaterEqual(len(polyline), 6)
                self.assertLess(math.dist(polyline[:3], canonical[index][:3]), 1e-4)
                self.assertLess(math.dist(polyline[-3:], canonical[index][-3:]), 1e-4)
                nodes = [tuple(round(x, 8) for x in polyline[i:i + 3]) for i in range(0, len(polyline), 3)]
                for a, b in zip(nodes, nodes[1:]):
                    self.assertIn(frozenset((a, b)), triangle_edges)
        native_face = 0
        explorer = TopExp_Explorer(body.raw, TopAbs_FACE)
        while explorer.More():
            face = TopoDS.Face_s(explorer.Current())
            properties = GProp_GProps()
            BRepGProp.SurfaceProperties_s(face, properties, 1e-10)
            area = 0.0
            for i, face_id in enumerate(mesh["tri_face_ids"]):
                if face_id != native_face:
                    continue
                a, b, c = (points[index] for index in mesh["indices"][3 * i:3 * i + 3])
                ab = [b[k] - a[k] for k in range(3)]
                ac = [c[k] - a[k] for k in range(3)]
                cross = (ab[1] * ac[2] - ab[2] * ac[1], ab[2] * ac[0] - ab[0] * ac[2], ab[0] * ac[1] - ab[1] * ac[0])
                area += math.sqrt(sum(x * x for x in cross)) / 2
            self.assertGreater(area / properties.Mass(), 0.95)
            self.assertLess(area / properties.Mass(), 1.05)
            native_face += 1
            explorer.Next()
        self.assertEqual(native_face, len(mesh["face_surfaces"]))
        self.assertTrue(body.is_manifold_solid())

    def test_viewer_edges_fall_back_when_triangulation_polygon_is_missing(self):
        body = safe.box((0, 0, 0), 2, 3, 4)
        canonical, _ = safe._unique_edge_polylines(body.raw, safe.TESSELLATION_DEFLECTION)
        with patch.object(BRep_Tool, "PolygonOnTriangulation_s", return_value=None):
            mesh = safe.tessellate(body)
        self.assertEqual(mesh["edges"], canonical)
        self.assertEqual(len(mesh["edge_frames"]), len(canonical))

    def test_viewer_edge_triangulation_error_is_not_silenced(self):
        body = safe.box((0, 0, 0), 2, 3, 4)
        with patch.object(BRep_Tool, "PolygonOnTriangulation_s", side_effect=RuntimeError("mesh polygon failure")):
            with self.assertRaisesRegex(RuntimeError, "mesh polygon failure"):
                safe.tessellate(body)

    def test_m10_modeled_thread_axial_section_metrology(self):
        spec = safe.thread_specification("M10x1.5")
        for internal, length, offset, hand in (
            (False, 6, 0, "right"),
            (False, 10, 0, "right"),
            (False, 6, 1, "left"),
            (True, 6, 1, "right"),
            (True, 6, 1, "left"),
            (True, 10, 0, "right"),
            (True, 9, 1, "left"),
            (False, 1.5, 2, "right"),
        ):
            with self.subTest(internal=internal, length=length, offset=offset, hand=hand):
                blank = safe.cylinder((0, 0, 0), 8 if internal else 5, 10)
                if internal:
                    blank = safe.boolean_difference(
                        blank, safe.cylinder((0, 0, -1), spec["tap_drill"] / 2, 12)
                    )
                surface = next(
                    face for face in safe.tessellate(blank)["face_surfaces"]
                    if face["kind"] == "cylinder"
                    and abs(face["radius"] - (spec["tap_drill"] / 2 if internal else 5)) < 1e-6
                )
                query = safe.cylindrical_face_query(
                    blank, surface["id"], [surface["radius"], 0, 5]
                )
                result = safe.thread(
                    blank, query, designation="M10x1.5", pitch=1.5,
                    fit_class="6H" if internal else "6g", mode="modeled", hand=hand,
                    full_length=length == 10, length=length, offset=offset,
                )
                self.assertTrue(result.is_manifold_solid())
                self.assertLess(result.volume(), blank.volume())
                removed = safe.boolean_difference(blank, result)
                section_points = []
                all_roots = []
                for angle in (0, math.pi / 2):
                    roots = section_groove_roots(result, angle, internal, offset, offset + length)
                    phase = offset + 0.75 + (1 if hand == "right" else -1) * 1.5 * angle / (2 * math.pi)
                    expected = [
                        phase + turn * 1.5 for turn in range(-2, 10)
                        if offset + 1e-4 < phase + turn * 1.5 < offset + length - 1e-4
                    ]
                    self.assertEqual(len(roots), len(expected))
                    for (z, radius), target in zip(roots, expected):
                        self.assertAlmostEqual(z, target, delta=2e-4)
                        self.assertAlmostEqual(2 * radius, 10 if internal else spec["external_root"], delta=2e-4)
                    for first, second in zip(roots, roots[1:]):
                        self.assertAlmostEqual(second[0] - first[0], 1.5, delta=2e-4)
                    all_roots.append(roots)
                    section_points.extend(axial_section_vertices(removed, angle))
                if all_roots[0] and all_roots[1]:
                    shift = (1 if hand == "right" else -1) * 0.375
                    for z, _radius in all_roots[0]:
                        if offset + 1e-4 < z + shift < offset + length - 1e-4:
                            self.assertLess(min(abs(other[0] - z - shift) for other in all_roots[1]), 2e-4)
                self.assertTrue(section_points)
                self.assertAlmostEqual(min(z for z, _radius in section_points), offset, delta=2e-5)
                self.assertAlmostEqual(max(z for z, _radius in section_points), offset + length, delta=2e-5)
                window = safe.cylinder((0, 0, offset), 9, length)
                self.assertAlmostEqual(safe.native_intersection_volume(removed, window), removed.volume(), delta=1e-5)
                spacings = [second[0] - first[0] for roots in all_roots for first, second in zip(roots, roots[1:])]
                diameters = [2 * radius for roots in all_roots for _z, radius in roots]
                print("METROLOGY " + json.dumps({
                    "designation": "M10x1.5", "internal": internal, "hand": hand,
                    "length": length, "offset": offset,
                    "root_counts": [len(roots) for roots in all_roots],
                    "pitch_range": [min(spacings), max(spacings)] if spacings else None,
                    "root_diameter_range": [min(diameters), max(diameters)],
                    "cut_span": [min(z for z, _radius in section_points), max(z for z, _radius in section_points)],
                    "quarter_turn_shift": all_roots[1][0][0] - all_roots[0][0][0],
                }), flush=True)

    def test_internal_m6_full_length_has_complete_native_section_grooves(self):
        blank = safe.boolean_difference(
            safe.box((-10, -10, 0), 20, 20, 12), safe.cylinder((0, 0, -1), 2.5, 14)
        )
        face_id, point, _ = selected_surface(blank, "cylinder")
        query = safe.cylindrical_face_query(blank, face_id, point)
        for hand, shift in (("right", 0.25), ("left", -0.25)):
            with self.subTest(hand=hand):
                result = safe.thread(
                    blank, query, designation="M6x1", pitch=1, fit_class="6H",
                    mode="modeled", hand=hand, full_length=True, offset=1,
                )
                self.assertTrue(result.is_manifold_solid())
                self.assertGreater(blank.volume() - result.volume(), 20)
                all_roots = []
                for angle in (0, math.pi / 2):
                    roots = section_groove_roots(result, angle, True, 1, 12)
                    self.assertEqual(len(roots), 11)
                    for turn, (z, radius) in enumerate(roots):
                        expected = 1.5 + turn + (shift if angle else 0)
                        self.assertAlmostEqual(z, expected, delta=2e-4)
                        self.assertAlmostEqual(2 * radius, 6, delta=2e-4)
                    all_roots.append(roots)
                removed = safe.boolean_difference(blank, result)
                vertices = [point for angle in (0, math.pi / 2) for point in axial_section_vertices(removed, angle)]
                self.assertAlmostEqual(min(z for z, _radius in vertices), 1, delta=2e-5)
                self.assertAlmostEqual(max(z for z, _radius in vertices), 12, delta=2e-5)
                spacings = [second[0] - first[0] for roots in all_roots for first, second in zip(roots, roots[1:])]
                diameters = [2 * radius for roots in all_roots for _z, radius in roots]
                print("METROLOGY " + json.dumps({
                    "designation": "M6x1", "internal": True, "hand": hand,
                    "length": 11, "offset": 1, "root_counts": [len(roots) for roots in all_roots],
                    "pitch_range": [min(spacings), max(spacings)],
                    "root_diameter_range": [min(diameters), max(diameters)],
                    "cut_span": [min(z for z, _radius in vertices), max(z for z, _radius in vertices)],
                    "quarter_turn_shift": all_roots[1][0][0] - all_roots[0][0][0],
                    "removed_volume": blank.volume() - result.volume(),
                }), flush=True)

    def test_thread_body_boundary_extension_does_not_cut_a_shoulder(self):
        blank = safe.boolean_union(
            safe.cylinder((0, 0, 0), 5, 6), safe.cylinder((0, 0, 6), 7, 4)
        )
        surface = next(
            face for face in safe.tessellate(blank)["face_surfaces"]
            if face["kind"] == "cylinder" and abs(face["radius"] - 5) < 1e-6
        )
        query = safe.cylindrical_face_query(blank, surface["id"], [5, 0, 3])
        result = safe.thread(
            blank, query, designation="M10x1.5", pitch=1.5, fit_class="6g",
            mode="modeled", full_length=True,
        )
        self.assertTrue(result.is_manifold_solid())
        self.assertLess(result.volume(), blank.volume())
        shoulder = safe.cylinder((0, 0, 6), 7, 4)
        removed = safe.boolean_difference(blank, result)
        self.assertAlmostEqual(safe.native_intersection_volume(removed, shoulder), 0, delta=1e-8)
        window = safe.cylinder((0, 0, 0), 8, 6)
        self.assertAlmostEqual(safe.native_intersection_volume(removed, window), removed.volume(), delta=1e-5)

    def test_thread_tool_rejects_empty_and_negative_volume_shapes(self):
        valid = safe.cylinder((0, 0, 0), 2, 3)
        safe._assert_thread_tool(valid)
        for invalid in (TopoDS_Shape(), valid.raw.Reversed()):
            with self.assertRaises(safe.KernelAssertError):
                safe._assert_thread_tool(safe.Solid("occt", invalid))

    def test_standard_catalog_spot_checks_and_basic_profiles(self):
        cases = (
            ("M6x1", "ISO metric coarse v1", 6, 1, 5),
            ("M8x1", "ISO metric fine v1", 8, 1, 7),
            ("M20x2.5", "ISO metric coarse v1", 20, 2.5, 17.5),
            ("M20x1.5", "ISO metric fine v1", 20, 1.5, 18.5),
            ("1/4-20 UNC", "Unified UNC v1", 6.35, 25.4 / 20, 5.1054),
            ("1/4-28 UNF", "Unified UNF v1", 6.35, 25.4 / 28, 5.4102),
            ("#10-24 UNC", "Unified UNC v1", 4.826, 25.4 / 24, 3.7973),
            ("#10-32 UNF", "Unified UNF v1", 4.826, 25.4 / 32, 4.0386),
            ("1/2-13 UNC", "Unified UNC v1", 12.7, 25.4 / 13, 10.715625),
        )
        for designation, standard, major, pitch, drill in cases:
            spec = safe.thread_specification(designation, standard)
            self.assertAlmostEqual(spec["major_diameter"], major)
            self.assertAlmostEqual(spec["pitch"], pitch)
            self.assertAlmostEqual(spec["tap_drill"], drill)
        for spec in safe.THREAD_SPECIFICATIONS.values():
            major, pitch = spec["major_diameter"], spec["pitch"]
            self.assertAlmostEqual(spec["minor_diameter"], major - 5 * math.sqrt(3) / 8 * pitch, delta=5.1e-5)
            self.assertAlmostEqual(spec["external_root"], major - 17 * math.sqrt(3) / 24 * pitch, delta=5.1e-5)
            self.assertGreater(spec["tap_drill"], spec["minor_diameter"])
            self.assertLess(spec["tap_drill"], major)
        for key in ("M1.6x0.35", "M64x6", "M10x1.25", "M10x1", "M12x1.5", "M12x1.25", "1-8 UNC", "1-12 UNF", "#0-80 UNF"):
            self.assertIn(key, safe.THREAD_SPECIFICATIONS)
        for designation, standard in (("M8x1", safe.THREAD_STANDARD), ("#0-80 UNC", "Unified UNC v1"), ("M6x1", "unknown")):
            with self.assertRaises(safe.KernelAssertError):
                safe.thread_specification(designation, standard)

    def test_unified_and_metric_fine_geometry_and_compatibility(self):
        for designation, standard, internal in (
            ("1/4-20 UNC", "Unified UNC v1", False),
            ("1/4-28 UNF", "Unified UNF v1", True),
            ("M8x1", "ISO metric fine v1", False),
        ):
            spec = safe.thread_specification(designation, standard)
            diameter = spec["tap_drill"] if internal else spec["major_diameter"]
            cylinder = safe.cylinder((10, 10, -1 if internal else 0), diameter / 2, 14 if internal else 12)
            body = safe.boolean_difference(safe.box((0, 0, 0), 20, 20, 12), cylinder) if internal else cylinder
            face_id, point, _ = selected_surface(body, "cylinder")
            query = safe.cylindrical_face_query(body, face_id, point)
            kwargs = dict(standard=standard, designation=designation, pitch=spec["pitch"], fit_class=spec["internal_fit"] if internal else spec["external_fit"], full_length=False, length=5, offset=1)
            cosmetic = safe.thread(body, query, mode="cosmetic", **kwargs)
            self.assertAlmostEqual(cosmetic.volume(), body.volume(), places=8)
            self.assertEqual(cosmetic.face_count(), body.face_count())
            self.assertTrue(safe.thread_overlay(body, query, mode="cosmetic", **kwargs)["points"])
            modeled = safe.thread(body, query, mode="modeled", **kwargs)
            self.assertTrue(modeled.is_manifold_solid())
            self.assertLess(modeled.volume(), body.volume())
            for invalid in ({"pitch": spec["pitch"] * 2}, {"fit_class": "6H" if standard.startswith("Unified") else "2A"}):
                with self.assertRaises(safe.KernelAssertError):
                    safe.thread(body, query, **{**kwargs, **invalid})
        root_rod = safe.cylinder((0, 0, 0), safe.thread_specification("1/4-20 UNC", "Unified UNC v1")["external_root"] / 2, 12)
        face_id, point, _ = selected_surface(root_rod, "cylinder")
        with self.assertRaisesRegex(safe.KernelAssertError, "major-diameter"):
            safe.thread(root_rod, safe.cylindrical_face_query(root_rod, face_id, point), standard="Unified UNC v1", designation="1/4-20 UNC", fit_class="2A")

    def test_source_cylinder_identity_ignores_trimming_but_not_axis_radius_or_span(self):
        body = safe.cylinder((0, 0, 0), 3, 10)
        face_id, point, _ = selected_surface(body, "cylinder")
        source = safe.cylindrical_face_query(body, face_id, point)
        residual = copy.deepcopy(source)
        residual["surface"].update({"id": 99, "area": 1, "wire_count": 7, "edge_lengths": [], "v_min": 2, "v_max": 4})
        self.assertTrue(safe.same_cylinder_source(source, residual))
        reversed_axis = copy.deepcopy(residual)
        reversed_axis["surface"].update({"axis_origin": [0, 0, 10], "axis_direction": [0, 0, -1]})
        self.assertTrue(safe.same_cylinder_source(source, reversed_axis))
        for changes in (
            {"radius": 2.9},
            {"axis_origin": [20, 0, 0]},
            {"axis_direction": [1, 0, 0]},
            {"axis_origin": [0, 0, 20]},
        ):
            different = copy.deepcopy(residual)
            different["surface"].update(changes)
            self.assertFalse(safe.same_cylinder_source(source, different))
        self.assertFalse(safe.same_cylinder_source({}, source))

    def test_cylindrical_triangle_hits_project_to_trimmed_analytic_faces(self):
        for body, internal in ((internal_m6_body(), True), (safe.cylinder((0, 0, 0), 3, 12), False)):
            mesh = safe.tessellate(body)
            surface = next(surface for surface in mesh["face_surfaces"] if surface["kind"] == "cylinder")
            point = triangle_hit(mesh, surface["id"])
            hit = safe.face_hit(body, surface["id"], point)
            displacement = math.dist(hit["point"], point)
            self.assertGreater(displacement, 1e-4)
            self.assertLess(displacement, safe.TESSELLATION_DEFLECTION)
            query = safe.cylindrical_face_query(body, surface["id"], point)
            self.assertEqual(query["internal"], internal)
            replay = safe.resolve_surface_query(body, query)
            for actual, expected in zip(replay["point"], hit["point"]):
                self.assertAlmostEqual(actual, expected, places=8)
            cosmetic = safe.thread(body, query, fit_class="6H" if internal else "6g")
            self.assertAlmostEqual(cosmetic.volume(), body.volume(), places=8)
            radial = query["radial"]
            for distance in (0.01, 1.0):
                off_face = [point[i] + distance * radial[i] for i in range(3)]
                with self.assertRaises(safe.KernelAssertError):
                    safe.face_hit(body, surface["id"], off_face)
            outside = [point[i] + 24 * surface["axis_direction"][i] for i in range(3)]
            with self.assertRaises(safe.KernelAssertError):
                safe.cylindrical_face_query(body, surface["id"], outside)

    def test_projection_rejects_nearby_other_face_and_preserves_planar_placement(self):
        tube = safe.boolean_difference(safe.cylinder((0, 0, 0), 3, 12), safe.cylinder((0, 0, -1), 2.9, 14))
        mesh = safe.tessellate(tube)
        outer = next(surface for surface in mesh["face_surfaces"] if surface["kind"] == "cylinder" and abs(surface["radius"] - 3) < 1e-6)
        other_face_point = [
            outer["axis_origin"][i] + outer["axis_direction"][i] * (outer["v_min"] + 6)
            + outer["radial_x"][i] * 2.9 for i in range(3)
        ]
        with self.assertRaises(safe.KernelAssertError):
            safe.face_hit(tube, outer["id"], other_face_point)
        box = safe.box((0, 0, 0), 20, 20, 12)
        face_id, point, surface = selected_surface(box, "plane")
        near_plane = [point[i] + surface["normal"][i] * 5e-5 for i in range(3)]
        hit = safe.face_hit(box, face_id, near_plane)
        for actual, expected in zip(hit["point"], point):
            self.assertAlmostEqual(actual, expected, places=8)
        query = safe.planar_face_query(box, face_id, near_plane)
        self.assertEqual(safe.resolve_surface_query(box, query)["point"], hit["point"])
        with self.assertRaises(safe.KernelAssertError):
            safe.face_hit(box, face_id, [point[i] + 50 * surface["x_axis"][i] for i in range(3)])

    def test_off_center_picks_on_all_planar_orientations(self):
        body = safe.box((0, 0, 0), 20, 30, 40)
        mesh = safe.tessellate(body)
        count = 0
        for surface in mesh["face_surfaces"]:
            if surface["kind"] != "plane":
                continue
            face_id = surface["id"]
            center = mesh["face_frames"][face_id]["centroid"]
            point = [center[i] + surface["x_axis"][i] + 2 * surface["y_axis"][i] for i in range(3)]
            query = safe.planar_face_query(body, face_id, point)
            resolved = safe.resolve_surface_query(body, query)
            drilled = safe.hole(
                body, resolved["point"], [-value for value in resolved["normal"]], diameter=2, depth=3,
            )
            self.assertAlmostEqual(body.volume() - drilled.volume(), math.pi * 3, places=5)
            count += 1
        self.assertEqual(count, 6)

    def test_blind_through_counterbore_and_countersink_analytic_volumes(self):
        slab = safe.box((0, 0, 0), 20, 20, 10)
        origin = (10, 10, 10)
        direction = (0, 0, -1)
        blind = safe.hole(slab, origin, direction, diameter=4, depth=6)
        self.assertAlmostEqual(slab.volume() - blind.volume(), math.pi * 2**2 * 6, places=5)
        through = safe.hole(slab, origin, direction, diameter=4, depth=1, depth_mode="through_all")
        self.assertAlmostEqual(slab.volume() - through.volume(), math.pi * 2**2 * 10, places=5)
        counterbore = safe.hole(
            slab, origin, direction, diameter=4, depth=6, style="counterbore",
            counterbore_diameter=8, counterbore_depth=2,
        )
        self.assertAlmostEqual(slab.volume() - counterbore.volume(), math.pi * 48, places=5)
        countersink = safe.hole(
            slab, origin, direction, diameter=4, depth=6, style="countersink",
            countersink_diameter=8, countersink_angle=90,
        )
        self.assertAlmostEqual(slab.volume() - countersink.volume(), math.pi * 104 / 3, places=5)
        angled_sink = safe.hole(
            slab, origin, direction, diameter=4, depth=6, style="countersink",
            countersink_diameter=8, countersink_angle=60,
        )
        sink_depth = 2 / math.tan(math.radians(30))
        self.assertAlmostEqual(slab.volume() - angled_sink.volume(), math.pi * (24 + 16 * sink_depth / 3), places=5)

    def test_cosmetic_and_modeled_internal_external_threads(self):
        internal = internal_m6_body()
        face_id, point, _surface = selected_surface(internal, "cylinder")
        internal_query = safe.cylindrical_face_query(internal, face_id, point)
        self.assertTrue(internal_query["internal"])
        cosmetic = safe.thread(
            internal, internal_query, designation="M6x1", pitch=1, fit_class="6H",
            mode="cosmetic", hand="right", full_length=False, length=4, offset=1,
        )
        self.assertAlmostEqual(cosmetic.volume(), internal.volume(), places=8)
        overlay = safe.thread_overlay(
            internal, internal_query, designation="M6x1", pitch=1, fit_class="6H",
            mode="cosmetic", hand="right", full_length=False, length=4, offset=1,
        )
        self.assertGreater(len(overlay["points"]), 100)
        for hand in ("right", "left"):
            for full_length in (False, True):
                modeled = safe.thread(
                    internal, internal_query, designation="M6x1", pitch=1, fit_class="6H",
                    mode="modeled", hand=hand, full_length=full_length, length=3, offset=1,
                )
                self.assertLess(modeled.volume(), internal.volume())
                self.assertTrue(modeled.is_manifold_solid())

        external = safe.cylinder((0, 0, 0), 3, 12)
        face_id, point, _surface = selected_surface(external, "cylinder")
        external_query = safe.cylindrical_face_query(external, face_id, point)
        self.assertFalse(external_query["internal"])
        cosmetic_external = safe.thread(external, external_query, fit_class="6g", mode="cosmetic")
        self.assertEqual(cosmetic_external.volume(), external.volume())
        self.assertEqual(cosmetic_external.face_count(), external.face_count())
        cosmetic_mesh = safe.tessellate(cosmetic_external)
        original_mesh = safe.tessellate(external)
        self.assertEqual(cosmetic_mesh["positions"], original_mesh["positions"])
        self.assertEqual(cosmetic_mesh["indices"], original_mesh["indices"])
        for hand in ("right", "left"):
            for full_length in (False, True):
                modeled = safe.thread(
                    external, external_query, designation="M6x1", pitch=1, fit_class="6g",
                    mode="modeled", hand=hand, full_length=full_length, length=3, offset=1,
                )
                self.assertLess(modeled.volume(), external.volume())
                self.assertTrue(modeled.is_manifold_solid())
                self.assertGreater(modeled.face_count(), external.face_count())
                retained = safe.boolean_intersection(modeled, external)
                self.assertAlmostEqual(retained.volume(), modeled.volume(), places=5)

    def test_rejects_invalid_thread_size_pitch_and_depth(self):
        external = safe.cylinder((0, 0, 0), 3, 12)
        face_id, point, _surface = selected_surface(external, "cylinder")
        query = safe.cylindrical_face_query(external, face_id, point)
        for kwargs in (
            {"designation": "M6x1", "pitch": 0.5, "fit_class": "6g", "length": 3},
            {"designation": "M6x1", "pitch": 1, "fit_class": "6H", "length": 3},
            {"designation": "M6x1", "pitch": 1, "fit_class": "6g", "length": 20},
            {"designation": "M8x1.25", "pitch": 1.25, "fit_class": "6g", "length": 3},
            {"designation": "M6x1", "pitch": 1, "fit_class": "6g", "length": float("nan")},
        ):
            with self.assertRaises(safe.KernelAssertError):
                safe.thread(external, query, mode="modeled", full_length=False, **kwargs)

    def test_external_major_diameter_tolerance_and_root_rejection(self):
        for diameter in (5.99, 6.0, 6.01):
            body = safe.cylinder((0, 0, 0), diameter / 2, 12)
            face_id, point, _ = selected_surface(body, "cylinder")
            query = safe.cylindrical_face_query(body, face_id, point)
            self.assertAlmostEqual(safe.thread(body, query, fit_class="6g").volume(), body.volume())
        for diameter in (4.7731, 5.0, 6.2):
            body = safe.cylinder((0, 0, 0), diameter / 2, 12)
            face_id, point, _ = selected_surface(body, "cylinder")
            query = safe.cylindrical_face_query(body, face_id, point)
            for mode in ("cosmetic", "modeled"):
                with self.assertRaisesRegex(safe.KernelAssertError, "nominal major-diameter external cylinder"):
                    safe.thread(body, query, fit_class="6g", mode=mode)


class HoleThreadHistoryTests(unittest.TestCase):
    def setUp(self):
        self.session = Session()
        self.session.load_document(json.loads(BOX_FIXTURE.read_text(encoding="utf-8")))

    def test_internal_full_thread_rebinds_after_blind_hole_depth_edit(self):
        session, hole_id = internal_unf_thread_session()
        thread_id = session.dag.order[-1]
        reference = copy.deepcopy(session.dag.nodes[thread_id].query)
        original_volume = session.dag.body.volume()
        session.edit(hole_id, {"depth": 5})
        self.assertEqual(session.dag.mesh["thread_callouts"][-1]["length"], 5)
        self.assertLess(session.dag.body.volume(), original_volume)
        self.assertTrue(session.dag.body.is_manifold_solid())
        self.assertEqual(session.dag.nodes[thread_id].query, reference)
        edited_volume = session.dag.body.volume()
        session.replay()
        self.assertAlmostEqual(session.dag.body.volume(), edited_volume, places=6)
        session.undo()
        self.assertEqual(session.dag.nodes[hole_id].params["depth"], 4)
        self.assertEqual(session.dag.mesh["thread_callouts"][-1]["length"], 4)
        session.redo()
        self.assertEqual(session.dag.mesh["thread_callouts"][-1]["length"], 5)
        saved = session.save_document()
        reopened = Session()
        reopened.load_document(copy.deepcopy(saved))
        self.assertEqual(reopened.save_document(), saved)
        self.assertAlmostEqual(reopened.dag.body.volume(), edited_volume, places=6)
        self.assertEqual(reopened.dag.mesh["thread_callouts"][-1]["length"], 5)

    def test_internal_partial_thread_keeps_window_and_rejects_shortened_bore(self):
        session, hole_id = internal_unf_thread_session(False)
        thread_id = session.dag.order[-1]
        reference = copy.deepcopy(session.dag.nodes[thread_id].query)
        for depth in (5, 3):
            with self.subTest(depth=depth):
                session.edit(hole_id, {"depth": depth})
                session.replay()
                callout = session.dag.mesh["thread_callouts"][-1]
                self.assertEqual((callout["length"], callout["offset"], callout["full_length"]), (2, 0.5, False))
                self.assertTrue(session.dag.body.is_manifold_solid())
                self.assertEqual(session.dag.nodes[thread_id].query, reference)
        saved = copy.deepcopy(session.save_document())
        mesh = copy.deepcopy(session.dag.mesh)
        undo_depth = len(session.undo_stack)
        with self.assertRaisesRegex(HistoryReplayError, "thread length is outside the selected cylinder"):
            session.edit(hole_id, {"depth": 2.4})
        self.assertEqual(session.save_document(), saved)
        self.assertEqual(session.dag.mesh, mesh)
        self.assertEqual(len(session.undo_stack), undo_depth)

    def test_external_full_thread_rebinds_after_height_edit_but_not_radius(self):
        session = Session()
        session.apply("cylinder", {"radius": 3.175, "height": 4})
        cylinder_id = session.dag.order[-1]
        face_id, point, _ = selected_surface(session.dag.body, "cylinder")
        session.select("face", face_id, session.dag.active_body_id, point)
        session.apply("thread", {"standard": "Unified UNC v1", "designation": "1/4-20 UNC", "fit_class": "2A",
                                 "mode": "modeled", "full_length": True})
        thread_id = session.dag.order[-1]
        reference = copy.deepcopy(session.dag.nodes[thread_id].query)
        session.edit(cylinder_id, {"height": 5})
        session.replay()
        self.assertEqual(session.dag.mesh["thread_callouts"][-1]["length"], 5)
        self.assertTrue(session.dag.body.is_manifold_solid())
        self.assertEqual(session.dag.nodes[thread_id].params["body_id"], cylinder_id)
        self.assertEqual(session.dag.nodes[thread_id].query, reference)
        saved = copy.deepcopy(session.save_document())
        with self.assertRaisesRegex(HistoryReplayError, "surface reference is unavailable"):
            session.edit(cylinder_id, {"radius": 3.18})
        self.assertEqual(session.save_document(), saved)

    def test_internal_thread_rejects_changed_bore_radius_even_if_standard_compatible(self):
        session, hole_id = internal_unf_thread_session()
        saved = copy.deepcopy(session.save_document())
        with self.assertRaisesRegex(HistoryReplayError, "surface reference is unavailable"):
            session.edit(hole_id, {"diameter": 5.42})
        self.assertEqual(session.save_document(), saved)

    def test_cylinder_extent_rebinding_rejects_ambiguous_missing_and_shifted_axes(self):
        blank = safe.box((0, 0, 0), 20, 20, 12)
        original = safe.boolean_difference(blank, safe.cylinder((10, 10, -1), 2.7051, 14))
        face_id, point, _ = selected_surface(original, "cylinder")
        reference = safe.cylindrical_face_query(original, face_id, point)
        split = safe.boolean_difference(blank, safe.cylinder((10, 10, -1), 2.7051, 5))
        split = safe.boolean_difference(split, safe.cylinder((10, 10, 8), 2.7051, 5))
        with self.assertRaisesRegex(safe.KernelAssertError, "surface reference is ambiguous"):
            safe.resolve_surface_query(split, reference)
        with self.assertRaisesRegex(safe.KernelAssertError, "surface reference is unavailable"):
            safe.resolve_surface_query(blank, reference)
        shifted = safe.boolean_difference(blank, safe.cylinder((11, 10, 0), 2.7051, 5))
        with self.assertRaisesRegex(safe.KernelAssertError, "surface reference is unavailable"):
            safe.resolve_surface_query(shifted, reference)

    def test_series_timeline_repeat_roundtrip_and_legacy_metric_key(self):
        session = Session()
        session.apply("cylinder", {"radius": 3.175, "height": 12})
        face_id, point, _ = selected_surface(session.dag.body, "cylinder")
        session.select("face", face_id, session.dag.active_body_id, point)
        session.apply("thread", {"standard": "Unified UNC v1", "designation": "1/4-20 UNC", "fit_class": "2A"})
        node_id = session.dag.order[-1]
        session.edit(node_id, {"standard": "Unified UNF v1", "designation": "1/4-28 UNF", "pitch": 25.4 / 28})
        self.assertEqual(session.dag.mesh["thread_callouts"][-1]["standard"], "Unified UNF v1")
        for _ in range(2):
            saved = session.save_document()
            session = Session()
            session.load_document(saved)
            self.assertEqual(session.dag.nodes[node_id].params["designation"], "1/4-28 UNF")
        session.apply("cylinder", {"origin": [20, 0, 0], "radius": 3.175, "height": 12, "new_body": True})
        face_id, point, _ = selected_surface(session.dag.body, "cylinder")
        session.select("face", face_id, session.dag.active_body_id, point)
        session.apply("thread", {"repeat": True})
        self.assertEqual(session.dag.mesh["thread_callouts"][-1]["designation"], "1/4-28 UNF")
        legacy = Session()
        legacy.apply("cylinder", {"radius": 3, "height": 12})
        face_id, point, _ = selected_surface(legacy.dag.body, "cylinder")
        legacy.select("face", face_id, legacy.dag.active_body_id, point)
        legacy.apply("thread", {"standard": "ISO metric coarse v1", "designation": "M6x1", "fit_class": "6g"})
        legacy_saved = legacy.save_document()
        reopened = Session()
        reopened.load_document(legacy_saved)
        self.assertEqual(reopened.dag.mesh["thread_callouts"][-1]["designation"], "M6x1")
        self.assertEqual(reopened.save_document(), legacy_saved)

    def test_unified_tapped_hole_callout_and_typed_series_fields(self):
        session = Session()
        session.apply("box", {"length": 20, "width": 20, "height": 12})
        top = next(surface for surface in session.dag.mesh["face_surfaces"] if surface["kind"] == "plane" and surface["normal"][2] > 0.9)
        session.select("face", top["id"], session.dag.active_body_id, [10, 10, 12])
        session.apply("hole", {"style": "tapped", "diameter": 5.4102, "depth": 8, "thread_length": 6, "thread_standard": "Unified UNF v1", "thread_designation": "1/4-28 UNF", "thread_pitch": 25.4 / 28, "thread_fit_class": "2B"})
        callout = session.dag.mesh["thread_callouts"][-1]
        self.assertEqual((callout["standard"], callout["designation"], callout["fit_class"]), ("Unified UNF v1", "1/4-28 UNF", "2B"))
        fields = session.dag.to_list()[-1]["editable_fields"]
        self.assertEqual(len(fields["thread_standard"]["options"]), 4)
        self.assertIn("M20x1.5", fields["thread_designation"]["options"])
        reopened = Session()
        reopened.load_document(session.save_document())
        self.assertAlmostEqual(reopened.dag.body.volume(), session.dag.body.volume(), places=8)

    def test_thread_apply_from_internal_and_external_mesh_chord_selection(self):
        for internal in (True, False):
            session = Session()
            if internal:
                session.apply("box", {"length": 20, "width": 20, "height": 12})
                mesh = session.dag.mesh
                top = next(surface for surface in mesh["face_surfaces"] if surface["kind"] == "plane" and surface["normal"][2] > 0.9)
                session.select("face", top["id"], session.dag.active_body_id, [10, 10, 12])
                session.apply("hole", {"diameter": 5, "depth": 12, "depth_mode": "through_all"})
            else:
                session.apply("cylinder", {"radius": 3, "height": 12})
            mesh = session.dag.mesh
            surface = next(surface for surface in mesh["face_surfaces"] if surface["kind"] == "cylinder")
            chord_point = triangle_hit(mesh, surface["id"])
            session.select("face", surface["id"], session.dag.active_body_id, chord_point)
            selected = session.dag.selection
            self.assertEqual(selected["internal"], internal)
            self.assertGreater(math.dist(selected["point"], chord_point), 1e-4)
            before = session.dag.body.volume()
            session.apply("thread", {"fit_class": "6H" if internal else "6g", "mode": "cosmetic"})
            self.assertAlmostEqual(session.dag.body.volume(), before, places=8)
            node = session.dag.nodes[session.dag.order[-1]]
            resolved = safe.resolve_surface_query(session.dag.body, node.query)
            for actual, expected in zip(resolved["point"], selected["point"]):
                self.assertAlmostEqual(actual, expected, places=8)

    def test_picked_hole_edit_translation_replay_undo_redo_and_roundtrip(self):
        session = self.session
        session.apply("translate", {"offset": [3, 0, 0]})
        body_id = session.dag.active_body_id
        body = session.dag.bodies[body_id]
        face_id, point, _surface = selected_surface(body, "plane")
        session.select("face", face_id, body_id, point)
        session.apply("hole", {"diameter": 1, "depth": 0.5})
        hole_node_id = session.dag.order[-1]
        hole_node = session.dag.nodes[hole_node_id]
        self.assertEqual(hole_node.query["kind"], "planar_face")
        self.assertNotEqual(hole_node.query["local_point"], [0.0, 0.0])
        first_volume = session.dag.body.volume()
        session.edit("n2", {"offset": [5, 0, 0]})
        self.assertLess(session.dag.body.volume(), 24.0)
        self.assertAlmostEqual(session.dag.body.volume(), first_volume, places=8)
        moved_source = Session()
        moved_source.load_document(json.loads(BOX_FIXTURE.read_text(encoding="utf-8")))
        moved_source.apply("translate", {"offset": [5, 0, 0]})
        rebound = safe.resolve_surface_query(moved_source.dag.body, hole_node.query)
        for axis in range(3):
            self.assertAlmostEqual(rebound["point"][axis], point[axis] + (2.0 if axis == 0 else 0.0), places=6)
        edited_volume = session.dag.body.volume()
        session.edit(hole_node_id, {"depth": 0.75})
        deeper_volume = session.dag.body.volume()
        self.assertLess(deeper_volume, edited_volume)
        session.undo()
        self.assertAlmostEqual(session.dag.body.volume(), edited_volume, places=6)
        session.redo()
        self.assertAlmostEqual(session.dag.body.volume(), deeper_volume, places=6)
        saved = session.save_document()
        reopened = Session()
        reopened.load_document(copy.deepcopy(saved))
        self.assertEqual(reopened.save_document(), saved)
        self.assertAlmostEqual(reopened.dag.body.volume(), deeper_volume, places=6)

    def test_failed_hole_restores_model_history_and_selection(self):
        session = self.session
        before = session.dag._snapshot()
        before_document = session.save_document()
        before_volume = session.dag.body.volume()
        with self.assertRaises(HistoryReplayError):
            session.apply("hole", {"diameter": 1, "depth": 1})
        self.assertEqual(session.dag.order, before["order"])
        self.assertEqual(session.dag.selection, before["selection"])
        self.assertEqual(session.dag.body.volume(), before_volume)
        self.assertEqual(session.save_document(), before_document)

    def test_invalid_pick_guards_and_legacy_no_query_hole(self):
        session = self.session
        face_id, point, _surface = selected_surface(session.dag.body, "plane")
        body_id = session.dag.active_body_id
        session.select("face", face_id, body_id, point)
        selected = copy.deepcopy(session.dag.selection)
        for ident, target, hit in (
            (9999, body_id, point),
            (face_id, "missing-body", point),
            (face_id, body_id, [float("nan"), 0, 0]),
            (face_id, body_id, [1000, 1000, 1000]),
        ):
            with self.assertRaises((HistoryReplayError, ValueError)):
                session.select("face", ident, target, hit)
            self.assertEqual(session.dag.selection, selected)
        payload = json.loads(BOX_FIXTURE.read_text(encoding="utf-8"))
        payload["history"].append({
            "id": "n2", "op": "hole", "parents": ["n1"], "query": None,
            "params": {"origin": [1, 1, 0], "direction": [0, 0, 1], "diameter": 1, "depth": 1},
        })
        session.load_document(payload)
        self.assertAlmostEqual(session.dag.body.volume(), 24 - math.pi / 4, places=6)
        self.assertIsNone(session.dag.nodes["n2"].query)
        reopened = Session()
        reopened.load_document(session.save_document())
        self.assertAlmostEqual(reopened.dag.body.volume(), session.dag.body.volume(), places=6)

    def test_four_m6_blind_tapped_holes_have_12mm_callouts(self):
        session = Session()
        session.apply("box", {"length": 40, "width": 40, "height": 20})
        before = session.dag.body.volume()
        for x, y in ((10, 10), (30, 10), (10, 30), (30, 30)):
            body = session.dag.body
            point = [x, y, 20]
            face_id = next(
                surface["id"] for surface in safe.tessellate(body)["face_surfaces"]
                if surface["kind"] == "plane" and surface["normal"][2] > 0.999
            )
            session.select("face", face_id, session.dag.active_body_id, point)
            session.apply("hole", {
                "style": "tapped", "diameter": 5, "depth": 12, "depth_mode": "blind",
                "thread_designation": "M6x1", "thread_pitch": 1, "thread_fit_class": "6H",
                "thread_mode": "cosmetic", "thread_hand": "right", "thread_length": 12,
            })
        self.assertAlmostEqual(before - session.dag.body.volume(), 4 * math.pi * 2.5**2 * 12, places=5)
        self.assertEqual(len(session.dag.mesh["thread_callouts"]), 4)
        self.assertEqual(len(session.dag.mesh["thread_overlays"]), 4)
        for callout in session.dag.mesh["thread_callouts"]:
            self.assertEqual((callout["designation"], callout["pitch"], callout["length"]), ("M6x1", 1, 12))

    def test_thread_callout_cosmetic_overlay_repeat_and_typed_edit(self):
        session = Session()
        session.apply("cylinder", {"radius": 3, "height": 12})
        cylinder_node_id = session.dag.order[-1]
        first_body_id = session.dag.active_body_id
        first_body = session.dag.bodies[first_body_id]
        face_id, point, _surface = selected_surface(first_body, "cylinder")
        session.select("face", face_id, first_body_id, point)
        session.apply("thread", {
            "designation": "M6x1", "pitch": 1, "fit_class": "6g", "mode": "cosmetic",
            "hand": "left", "full_length": False, "length": 3, "offset": 1,
        })
        thread_node_id = session.dag.order[-1]
        self.assertAlmostEqual(session.dag.body.volume(), first_body.volume(), places=8)
        self.assertEqual(session.dag.mesh["thread_callouts"][-1]["hand"], "left")
        self.assertEqual(session.dag.mesh["thread_callouts"][-1]["surface_diameter"], 6)
        self.assertEqual(session.dag.mesh["thread_callouts"][-1]["major_diameter"], 6)
        self.assertEqual(session.dag.mesh["thread_callouts"][-1]["material_operation"], "none")
        self.assertGreater(len(session.dag.mesh["thread_overlays"][-1]["points"]), 100)
        session.edit(thread_node_id, {"length": 4})
        self.assertEqual(session.dag.mesh["thread_callouts"][-1]["length"], 4)
        session.undo()
        self.assertEqual(session.dag.mesh["thread_callouts"][-1]["length"], 3)
        session.redo()
        self.assertEqual(session.dag.mesh["thread_callouts"][-1]["length"], 4)
        with self.assertRaises(HistoryReplayError):
            session.edit(cylinder_node_id, {"radius": 2.38655})
        self.assertEqual(session.dag.nodes[cylinder_node_id].params["radius"], 3)
        session.select("face", face_id, first_body_id, point)
        before_repeat = session.save_document()
        with self.assertRaises(HistoryReplayError):
            session.apply("thread", {"repeat": True})
        self.assertEqual(session.save_document(), before_repeat)
        session.apply("cylinder", {"origin": [20, 0, 0], "radius": 3, "height": 12, "new_body": True})
        second_body_id = session.dag.active_body_id
        second_body = session.dag.bodies[second_body_id]
        face_id, point, _surface = selected_surface(second_body, "cylinder")
        session.select("face", face_id, second_body_id, point)
        session.apply("thread", {"repeat": True})
        self.assertEqual(session.dag.nodes[session.dag.order[-1]].params["hand"], "left")
        self.assertEqual(session.dag.nodes[session.dag.order[-1]].params["length"], 4)
        self.assertIn(first_body_id, session.dag.bodies)
        self.assertIn(second_body_id, session.dag.bodies)
        self.assertAlmostEqual(session.dag.bodies[first_body_id].volume(), first_body.volume(), places=8)
        saved = session.save_document()
        reopened = Session()
        reopened.load_document(copy.deepcopy(saved))
        self.assertEqual(reopened.save_document(), saved)
        self.assertEqual(reopened.dag.mesh["thread_callouts"][-1]["designation"], "M6x1")

    def test_repeat_thread_distinguishes_two_cylinders_in_one_body(self):
        session = Session()
        session.apply("box", {"length": 40, "width": 20, "height": 12})
        for x in (10, 30):
            surface = next(
                face for face in safe.tessellate(session.dag.body)["face_surfaces"]
                if face["kind"] == "plane" and face["normal"][2] > 0.999
            )
            session.select("face", surface["id"], session.dag.active_body_id, [x, 10, 12])
            session.apply("hole", {"diameter": 5, "depth": 12, "depth_mode": "through_all"})
        cylinders = [face for face in safe.tessellate(session.dag.body)["face_surfaces"] if face["kind"] == "cylinder"]
        self.assertEqual(len(cylinders), 2)
        for index, surface in enumerate(cylinders):
            axial = surface["v_min"] + surface["extent"] / 2
            point = [
                surface["axis_origin"][i] + surface["axis_direction"][i] * axial
                + surface["radial_x"][i] * surface["radius"] for i in range(3)
            ]
            session.select("face", surface["id"], session.dag.active_body_id, point)
            session.apply("thread", {"repeat": True} if index else {"designation": "M6x1", "fit_class": "6H"})
        self.assertEqual(len(session.dag.mesh["thread_overlays"]), 2)
        self.assertEqual(len(session.dag.mesh["thread_callouts"]), 2)
        self.assertEqual([callout["length"] for callout in session.dag.mesh["thread_callouts"]], [12, 12])

    def test_modeled_external_repeat_cuts_compatible_major_diameter_rods(self):
        session = Session()
        volumes = {}
        for index, x in enumerate((0, 20)):
            session.apply("cylinder", {"origin": [x, 0, 0], "radius": 3, "height": 8, "new_body": True})
            body_id = session.dag.active_body_id
            before = session.dag.body.volume()
            face_id, point, _ = selected_surface(session.dag.body, "cylinder")
            session.select("face", face_id, body_id, point)
            session.apply("thread", {"repeat": True} if index else {
                "mode": "modeled", "fit_class": "6g", "full_length": False,
                "length": 3, "offset": 1, "hand": "left",
            })
            self.assertLess(session.dag.body.volume(), before)
            callout = session.dag.mesh["thread_callouts"][-1]
            self.assertEqual((callout["surface_type"], callout["surface_diameter"], callout["major_diameter"]), ("external", 6, 6))
            self.assertEqual(callout["material_operation"], "cut")
            for previous_id, volume in volumes.items():
                self.assertAlmostEqual(session.dag.bodies[previous_id].volume(), volume, places=6)
            volumes[body_id] = session.dag.body.volume()

    def test_modeled_repeat_rejects_all_residual_source_faces_with_changed_settings(self):
        session = Session()
        session.apply("cylinder", {"radius": 3, "height": 10})
        body_id = session.dag.active_body_id
        face_id, point, _ = selected_surface(session.dag.body, "cylinder")
        session.select("face", face_id, body_id, point)
        session.apply("thread", {
            "designation": "M6x1", "pitch": 1, "fit_class": "6g", "mode": "modeled",
            "hand": "left", "full_length": False, "length": 6, "offset": 2,
        })
        previous = session.dag.nodes[session.dag.order[-1]]
        mesh = session.dag.mesh
        residuals = [surface for surface in mesh["face_surfaces"] if surface["kind"] == "cylinder" and abs(surface["radius"] - 3) < 1e-6]
        self.assertTrue(residuals)
        volume = session.dag.body.volume()
        for residual in residuals:
            self.assertLess(residual["area"], previous.query["surface"]["area"])
            session.select("face", residual["id"], body_id, triangle_hit(mesh, residual["id"]))
            before = session.save_document()
            selection = copy.deepcopy(session.dag.selection)
            undo_depth = len(session.undo_stack)
            for settings in ({}, {"length": 1, "offset": 0}):
                with self.assertRaisesRegex(HistoryReplayError, "different source cylinder"):
                    session.apply("thread", {"repeat": True, **settings})
                self.assertEqual(session.save_document(), before)
                self.assertEqual(session.dag.selection, selection)
                self.assertEqual(len(session.undo_stack), undo_depth)
                self.assertAlmostEqual(session.dag.body.volume(), volume, places=8)
        session.apply("cylinder", {"origin": [20, 0, 0], "radius": 3, "height": 10, "new_body": True})
        face_id, point, _ = selected_surface(session.dag.body, "cylinder")
        session.select("face", face_id, session.dag.active_body_id, point)
        blank_volume = session.dag.body.volume()
        session.apply("thread", {"repeat": True})
        self.assertLess(session.dag.body.volume(), blank_volume)
        self.assertAlmostEqual(session.dag.bodies[body_id].volume(), volume, places=8)
        repeated = session.dag.nodes[session.dag.order[-1]].params
        self.assertEqual((repeated["hand"], repeated["length"], repeated["offset"]), ("left", 6, 2))


if __name__ == "__main__":
    unittest.main()
