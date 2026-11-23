"""Named worklist checks for the open-format source import path."""

import hashlib
import importlib.util
import json
import math
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from collections import Counter
from importlib.metadata import version
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX
from OCP.TopExp import TopExp
from OCP.TopoDS import TopoDS
from OCP.TopTools import TopTools_IndexedMapOfShape

import viewer


FIXTURES = Path(__file__).resolve().parent / "fixtures" / "open-formats"
APPLICATION_FIXTURES = Path(__file__).resolve().parent / "fixtures/legal-import/f7-applications"
AUTODESK_FBX = "maya-cube.fbx"
HASHES = {name: digest for digest, name in
          (line.split() for line in (FIXTURES / "SHA256SUMS").read_text().splitlines())}
HASHES[AUTODESK_FBX] = "00a26466be678131f143a1fa29804eab09a7520f40787c7dc51f5b4bb9e6b98c"
BOX = ((0, 0, 0), (10, 10, 10))
RHINO_NATIVE = "rhino-native-extrusion.3dm"
RHINO_NATIVE_BOUNDS = (
    (-3.246634926293533, 7.788436453029977, 0),
    (27.571272238194595, 26.367123577779594, 9.48573685526484),
)

# Filename -> (exact, bounds in mm, volume in mm³, (vertices, edges, faces), cylindrical faces)
CASES = {
    "rhino-open.3dm": (True, BOX, 1000, (8, 12, 6), 0),
    "rhino-cylinder.3dm": (True, ((1, -5, 5), (7, 1, 13)), math.pi * 9 * 8, (2, 3, 3), 1),
    "rhino-extrusion.3dm": (
        True, ((-6.35, -6.35, 0), (6.35, 6.35, 12.7)),
        math.pi * (6.35**2 - 3.175**2) * 12.7, (4, 6, 4), 2,
    ),
    "rhino-mesh.3dm": (False, BOX, 1000, (8, 18, 12), 0),
    RHINO_NATIVE: (
        True, RHINO_NATIVE_BOUNDS,
        math.prod(hi - lo for lo, hi in zip(*RHINO_NATIVE_BOUNDS, strict=True)), (8, 12, 6), 0,
    ),
    "sat-open.sat": (True, BOX, 1000, (8, 12, 6), 0),
    "fbx-open.fbx": (False, BOX, 1000, (8, 18, 12), 0),
    AUTODESK_FBX: (False, ((-5, -5, -5), (5, 5, 5)), 1000, (8, 18, 12), 0),
}


def source_bytes(name):
    source = ((APPLICATION_FIXTURES if name == AUTODESK_FBX else FIXTURES) / name).read_bytes()
    if hashlib.sha256(source).hexdigest() != HASHES[name]:
        raise AssertionError(f"fixture hash mismatch: {name}")
    return source


class OpenFormatsTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        previous = viewer.SESSION
        self.addCleanup(setattr, viewer, "SESSION", previous)
        self.session = viewer.SESSION = viewer.Session(Path(directory) / "backup.json")
        server = viewer.ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
        self.addCleanup(server.server_close)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"

    def request(self, route, data=None, content_type="application/json"):
        request = Request(self.url + route, data, {"Content-Type": content_type})
        try:
            response = urlopen(request, timeout=15)
        except HTTPError as exc:
            response = exc
        with response:
            return response.code, response.read()

    def assert_geometry(self, payload, name):
        exact, bounds, volume, topology, cylinders = CASES[name]
        self.assertEqual(payload["document"]["name"], name)
        self.assertEqual(payload["document"]["units"], "mm")
        self.assertEqual(payload["backend"], "occt")
        self.assertTrue(payload["manifold"])
        body, = payload["bodies"]
        self.assertIs(body["native_exact"], exact)
        for key, expected in zip(("min", "max"), bounds):
            for actual, coordinate in zip(payload["bbox"][key], expected, strict=True):
                self.assertAlmostEqual(actual, coordinate, places=6)
        self.assertAlmostEqual(payload["volume"], volume, places=6)

        shape = self.session.dag.body.raw
        for kind, count in zip((TopAbs_VERTEX, TopAbs_EDGE, TopAbs_FACE), topology):
            entities = TopTools_IndexedMapOfShape()
            TopExp.MapShapes_s(shape, kind, entities)
            self.assertEqual(entities.Extent(), count)
        self.assertEqual(sum(
            BRepAdaptor_Surface(TopoDS.Face_s(entities.FindKey(index))).GetType() == GeomAbs_Cylinder
            for index in range(1, entities.Extent() + 1)
        ), cylinders)

    def check_open(self, name, *, extra_invalid=(), expected_errors=None):
        source = source_bytes(name)
        route = "/api/exchange/open?" + urlencode({"filename": name})
        status, raw = self.request(route, source, "application/octet-stream")
        self.assertEqual(status, 200, raw)
        self.assert_geometry(json.loads(raw), name)
        status, saved = self.request("/api/document/save", b"{}")
        self.assertEqual(status, 200, saved)
        active = self.request("/api/session")
        document = self.request("/api/document")
        self.assertEqual(self.session.document_backup_path.read_bytes(), saved)
        saved_sha256 = hashlib.sha256(saved).hexdigest()

        for invalid in (source[:-80], b"not a CAD file", *extra_invalid):
            status, raw = self.request(route, invalid, "application/octet-stream")
            self.assertEqual(status, 400, raw)
            self.assertEqual(json.loads(raw)["code"], "invalid_exchange")
            if expected_errors and invalid in expected_errors:
                self.assertEqual(json.loads(raw)['error'], expected_errors[invalid])
            self.assertEqual(self.request("/api/session"), active)
            self.assertEqual(self.request("/api/document"), document)
            self.assertEqual(self.session.document_backup_path.read_bytes(), saved)
            self.assertEqual(hashlib.sha256(self.session.document_backup_path.read_bytes()).hexdigest(), saved_sha256)

        status, raw = self.request("/api/document/import", saved)
        self.assertEqual(status, 200, raw)
        self.assert_geometry(json.loads(raw), name)
        self.assertEqual(self.request("/api/document/save", b"{}"), (200, saved))
        print(f"OPEN {name}: source={HASHES[name]} saved={hashlib.sha256(saved).hexdigest()}", flush=True)

    @unittest.skipUnless(importlib.util.find_spec("rhino3dm"), "requires rhino3dm")
    def test_open_rhino(self):
        for name in (name for name in CASES if name.endswith(".3dm") and name != RHINO_NATIVE):
            with self.subTest(name=name):
                self.check_open(name)

    @unittest.skipUnless(importlib.util.find_spec("rhino3dm"), "requires rhino3dm")
    def test_open_rhino_native_sample(self):
        self.check_open(RHINO_NATIVE)

    def read_rhino_with_cadmpeg(self, name):
        source_bytes(name)
        model, report = self.read_with_cadmpeg(FIXTURES / name)
        self.assertEqual(model["source"]["attributes"]["millimeters_per_unit"], "1")
        return model["model"], report

    def read_with_cadmpeg(self, source):
        reader = shutil.which(os.environ.get("CAD_WORKBENCH_CADMPEG", "cadmpeg"))
        self.assertIsNotNone(reader, "cadmpeg 0.6.12 is required; set CAD_WORKBENCH_CADMPEG")
        source = str(source)

        def run(*args):
            result = subprocess.run([reader, *args], capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        temporary = self.enterContext(tempfile.TemporaryDirectory())
        ir_path = Path(temporary) / "rhino.cadir.json"
        run("dump", source, "-o", str(ir_path))
        model = json.loads(ir_path.read_text(encoding="utf-8"))
        self.assertEqual(model["units"]["length"], "millimeter")
        report = json.loads(run("measure", source, "--json"))
        self.assertEqual(report["generator"], "cadmpeg 0.6.12+g9d7592c64b11")
        self.assertEqual(report["status"], "ok")
        self.assertTrue(report["decode_report"]["transfer"]["geometry_transferred"])
        return model, report

    def assert_cadmpeg_bounds(self, measured, expected):
        self.assertEqual((measured["status"], measured["unit"]), ("measured", "mm"))
        for corner, coordinates in zip(("min", "max"), expected, strict=True):
            for axis, coordinate in zip("xyz", coordinates, strict=True):
                self.assertAlmostEqual(measured[corner][axis], coordinate, places=6)

    def test_open_rhino_independent_cube(self):
        name = "rhino-open.3dm"
        _, report = self.read_rhino_with_cadmpeg(name)
        body, = report["measure"]["bodies"]
        self.assertEqual(body["kind"], "solid")
        self.assertEqual((body["vertices"], body["edges"], body["faces"]), (8, 12, 6))
        shell, = body["shells"]
        self.assertTrue(shell["closed"])
        self.assert_cadmpeg_bounds(body["bbox"], BOX)
        volume = body["volume"]
        self.assertEqual((volume["status"], volume["unit"]), ("measured", "mm3"))
        self.assertAlmostEqual(volume["value"], 1000, places=6)
        print(f"INDEPENDENT {report['generator']}: {name}; 1 mm/unit, "
              f"8 vertices, 12 edges, 6 faces, {volume['value']:.6f} mm³, sha256={HASHES[name]}",
              flush=True)

    def test_open_step_independent_solid(self):
        source = Path(__file__).resolve().parent / "fixtures/legal-import/f7-062/cube-step-open.step"
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        self.assertEqual(digest, "c7005a7aa27f009feb27279f3da56c3b55be0d186728e6b3ded32f3f19fa7f33")
        manifest = json.loads(source.with_name("provenance.json").read_bytes())["files"][source.name]
        self.assertEqual(manifest["sha256"], digest)
        model, report = self.read_with_cadmpeg(source)
        self.assertEqual(report["measure"]["input"], {"format": "step", "origin": "decoded", "decode_depth": "full"})
        points = {point["id"]: point["position"] for point in model["model"]["points"]}
        self.assertEqual({tuple(points[vertex["point"]][axis] for axis in "xyz")
                          for vertex in model["model"]["vertices"]},
                         {(x, y, z) for x in (0, 10) for y in (0, 10) for z in (0, 10)})
        body, = report["measure"]["bodies"]
        self.assertEqual(body["kind"], "solid")
        self.assertEqual((body["vertices"], body["edges"], body["faces"]), (8, 12, 6))
        shell, = body["shells"]
        self.assertTrue(shell["closed"])
        self.assertTrue(body["orientation"]["consistent"])
        self.assert_cadmpeg_bounds(body["bbox"], BOX)
        self.assertEqual((body["volume"]["status"], body["volume"]["unit"]), ("measured", "mm3"))
        self.assertAlmostEqual(body["volume"]["value"], 1000, places=6)
        print(f"INDEPENDENT {report['generator']}: {source.name}; mm, 1 closed solid, "
              f"8 vertices, 12 edges, 6 faces, {body['volume']['value']:.6f} mm³, sha256={digest}", flush=True)
        print("CADMPEG STEP DIAGNOSTICS " + json.dumps(report["decode_report"]["losses"], sort_keys=True), flush=True)

    def cadmpeg_extrusion_triangles(self, model, sweep, levels):
        arenas = {key: {entry["id"]: entry for entry in model[key]}
                  for key in ("surfaces", "loops", "coedges", "edges", "curves")}

        def xyz(point):
            return tuple(point[axis] for axis in "xyz")

        def assert_clamped_linear_knots(knots, pole_count):
            self.assertEqual(len(knots), pole_count + 2)
            self.assertEqual((knots[0], knots[-1]), (knots[1], knots[-2]))
            self.assertTrue(all(start < end for start, end in zip(knots[1:-2], knots[2:-1])))

        caps = []
        for face in model["faces"]:
            plane = arenas["surfaces"][face["surface"]]["geometry"]
            self.assertEqual((plane["kind"], xyz(plane["normal"])), ("plane", (0, 0, 1)))
            loop_id, = face["loops"]["loops"]
            ring = arenas["loops"][loop_id]["boundary"]
            self.assertEqual(ring["kind"], "ring")
            coedge_id, = ring["coedges"]
            coedge = arenas["coedges"][coedge_id]
            self.assertEqual(coedge["sense"], "forward")
            carrier = arenas["edges"][coedge["edge"]]["carrier"]
            curve = arenas["curves"][carrier["curve"]]["geometry"]
            self.assertEqual((curve["kind"], curve["degree"], curve["poles"]["form"]),
                             ("nurbs", 1, "polynomial"))
            self.assertFalse(curve["periodic"])
            self.assertEqual(carrier["param_range"], [curve["knots"][1], curve["knots"][-2]])
            *ring_points, end = map(xyz, curve["poles"]["points"])
            self.assertEqual(len(ring_points), 4)
            self.assertEqual(end, ring_points[0])
            assert_clamped_linear_knots(curve["knots"], len(ring_points) + 1)
            level = plane["origin"]["z"]
            self.assertTrue(all(z == level for _, _, z in ring_points))
            for i, (bx, by, _) in enumerate(ring_points):
                ax, ay, _ = ring_points[i - 1]
                cx, cy, _ = ring_points[(i + 1) % len(ring_points)]
                self.assertGreater((bx - ax) * (cy - by) - (by - ay) * (cx - bx), 0)
            self.assertIn(face["sense"], ("forward", "reversed"))
            caps.append((level, ring_points if face["sense"] == "forward" else ring_points[::-1]))
        self.assertEqual(sorted(level for level, _ in caps), list(levels))

        # The lateral surface is outside the cap topology; each linear span gives one side.
        side = arenas["surfaces"][sweep["surface"]]["geometry"]
        self.assertEqual((side["kind"], side["u_degree"], side["v_degree"], side["poles"]["form"]),
                         ("nurbs", 1, 1, "polynomial"))
        self.assertFalse(side["u_periodic"] or side["v_periodic"])
        rows = [tuple(map(xyz, row)) for row in side["poles"]["rows"]]
        self.assertEqual(len(rows), 5)
        assert_clamped_linear_knots(side["u_knots"], len(rows))
        assert_clamped_linear_knots(side["v_knots"], 2)
        self.assertEqual(rows[0], rows[-1])
        self.assertEqual(len(set(rows[:-1])), 4)
        for lower, upper in rows:
            self.assertEqual((lower[2], upper[2]), levels)
            self.assertEqual(lower[:2], upper[:2])
        sides = [(a, b, d, c) for (a, c), (b, d) in zip(rows, rows[1:])]
        polygons = [ring for _, ring in caps] + sides
        return [(face[0], face[i], face[i + 1]) for face in polygons for i in range(1, len(face) - 1)]

    def watertight_triangle_volume(self, triangles):
        def subtract(v, w):
            return tuple(a - b for a, b in zip(v, w, strict=True))

        def cross(a, b):
            ax, ay, az = a
            bx, by, bz = b
            return (ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx)

        directed = Counter()
        volumes = []
        origin = triangles[0][0]
        for a, b, c in triangles:
            directed.update(((a, b), (b, c), (c, a)))
            normal = cross(subtract(b, a), subtract(c, a))
            self.assertTrue(any(normal), "degenerate triangle")
            volumes.append(math.fsum(coord * component for coord, component
                                     in zip(subtract(a, origin), normal, strict=True)))
        self.assertEqual(len(triangles), 12)
        for (start, end), count in directed.items():
            self.assertEqual((count, directed[end, start]), (1, 1),
                             f"non-manifold or inconsistently oriented edge: {start} -> {end}")
        return math.fsum(volumes) / 6

    def test_open_rhino_independent_native_extrusion(self):
        name = RHINO_NATIVE
        model, report = self.read_rhino_with_cadmpeg(name)
        route = "/api/exchange/open?" + urlencode({"filename": name})
        status, raw = self.request(route, source_bytes(name), "application/octet-stream")
        self.assertEqual(status, 200, raw)
        opened = json.loads(raw)
        self.assert_geometry(opened, name)
        measurement = report["measure"]
        self.assert_cadmpeg_bounds(measurement["document"]["bbox"],
                                   (opened["bbox"]["min"], opened["bbox"]["max"]))

        sweep, = model["procedural_surfaces"]
        definition = sweep["definition"]
        self.assertEqual(definition["kind"], "extrusion")
        dx, dy, height = (definition["direction"][axis] for axis in "xyz")
        self.assertEqual((dx, dy), (0, 0))
        self.assertGreater(height, 0)
        profile, = (curve["geometry"] for curve in model["curves"]
                    if curve["id"] == definition["directrix"])
        self.assertEqual((profile["kind"], profile["degree"], profile["poles"]["form"]),
                         ("nurbs", 1, "polynomial"))
        points = [tuple(point[axis] for axis in "xyz") for point in profile["poles"]["points"]]
        base = points[:-1]
        self.assertEqual((len(base), len(set(base))), (4, 4))
        self.assertEqual(points[-1], base[0])
        bottom = base[0][2]
        self.assertTrue(all(z == bottom for _, _, z in base))
        top = [(x, y, z + height) for x, y, z in base]

        vertices = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(self.session.dag.body.raw, TopAbs_VERTEX, vertices)
        actual = [BRep_Tool.Pnt_s(TopoDS.Vertex_s(vertices.FindKey(index))).Coord()
                  for index in range(1, vertices.Extent() + 1)]

        def vertex_key(vertex):
            return tuple(round(coordinate, 6) for coordinate in vertex)

        for vertex, expected in zip(sorted(actual, key=vertex_key),
                                    sorted(base + top, key=vertex_key), strict=True):
            for value, coordinate in zip(vertex, expected, strict=True):
                self.assertAlmostEqual(value, coordinate, places=6)

        caps, = measurement["bodies"]
        self.assertEqual(caps["surface_kinds"], {"plane": 2})
        self.assertEqual((caps["volume"]["status"], caps["volume"]["reason"]),
                         ("unavailable", "volume.shell-open"))
        area = caps["area"]
        self.assertEqual((area["status"], area["unit"]), ("measured", "mm2"))
        self.assertAlmostEqual(opened["volume"], area["value"] * height / 2, places=6)
        triangles = self.cadmpeg_extrusion_triangles(model, sweep, (bottom, bottom + height))
        self.assertEqual({point for triangle in triangles for point in triangle}, set(base + top))
        volume = self.watertight_triangle_volume(triangles)
        self.assertAlmostEqual(opened["volume"], volume, places=6)
        print(f"INDEPENDENT {report['generator']}: {name}; volume.shell-open confirmed; "
              f"bbox and 8 sweep vertices match; CADIR caps + lateral surface form "
              f"12 watertight triangles, divergence volume={volume:.6f} mm³ matches Open, "
              f"sha256={HASHES[name]}",
              flush=True)

    @unittest.skipUnless(importlib.util.find_spec("ezdxf"), "requires ezdxf")
    def test_open_sat(self):
        source = source_bytes("sat-open.sat")
        # A malformed cycle within a face, rather than simple missing framing.
        records = source.splitlines(keepends=True)
        coedges = [i for i, line in enumerate(records[3:], 3) if line.startswith(b"coedge ")]
        first = coedges[0]
        fields = records[first].split()
        fields[4] = f"${first - 3}".encode()
        records[first] = b" ".join(fields) + b"\n"
        self.check_open("sat-open.sat", extra_invalid=(b"".join(records),))

    def test_open_sat_independent_solid(self):
        from cq_acis import (
            BodyEntity, EdgeEntity, FaceEntity, LumpEntity, ShellEntity, VertexEntity,
            convert_model_occt, parse_sat_model,
        )
        from OCP.Bnd import Bnd_Box
        from OCP.BRepBndLib import BRepBndLib
        from OCP.BRepCheck import BRepCheck_Analyzer
        from OCP.BRepGProp import BRepGProp
        from OCP.GProp import GProp_GProps
        from OCP.TopAbs import TopAbs_SOLID

        name = "sat-open.sat"
        model = parse_sat_model(source_bytes(name))
        self.assertEqual(model.metadata.units_mm, 1)
        self.assertEqual(model.metadata.save_version, 700)
        for kind, count in ((BodyEntity, 1), (LumpEntity, 1), (ShellEntity, 1),
                            (VertexEntity, 8), (EdgeEntity, 12), (FaceEntity, 6)):
            self.assertEqual(sum(isinstance(entity, kind) for entity in model.entities), count, kind)
        solid, = convert_model_occt(model)
        self.assertEqual(solid.ShapeType(), TopAbs_SOLID)
        self.assertTrue(BRepCheck_Analyzer(solid).IsValid())
        bounds = Bnd_Box()
        BRepBndLib.AddOptimal_s(solid, bounds, False, False)
        for actual, coordinate in zip(bounds.Get(), BOX[0] + BOX[1], strict=True):
            self.assertAlmostEqual(actual, coordinate, places=6)
        volume = GProp_GProps()
        BRepGProp.VolumeProperties_s(solid, volume)
        self.assertAlmostEqual(volume.Mass(), 1000, places=6)
        print(f"INDEPENDENT cq-acis {version('cq-acis')}: {name}; 1 mm/unit, "
              f"8 vertices, 12 edges, 6 faces, 1000 mm³, sha256={HASHES[name]}", flush=True)

    @unittest.skipUnless(os.environ.get("CAD_WORKBENCH_ASSIMP"), "requires Assimp CLI")
    def test_open_fbx(self):
        self.check_open("fbx-open.fbx")

    def test_open_autodesk_fbx(self):
        source = source_bytes(AUTODESK_FBX)
        units = b'P: "UnitScaleFactor", "double", "Number", "",1'
        self.assertEqual(source.count(units), 1)
        nonfinite = source.replace(units, units + b'e309')
        self.check_open(AUTODESK_FBX, extra_invalid=(nonfinite, b''), expected_errors={
            nonfinite:'FBX import rejected: FBX unit scale must be positive and finite',
            b'':'exchange file must be between 1 byte and 2 MiB'})

    def test_open_fbx_independent_scene(self):
        self.assert_ufbx_cube("fbx-open.fbx", BOX, 12, 3)

    def test_open_autodesk_fbx_independent_scene(self):
        self.assert_ufbx_cube(AUTODESK_FBX, ((-5, -5, -5), (5, 5, 5)), 6, 4)

    def assert_ufbx_cube(self, name, bounds, faces, face_size):
        import numpy as np
        import ufbx

        source_bytes(name)
        scene = ufbx.load_file(str((APPLICATION_FIXTURES if name == AUTODESK_FBX else FIXTURES) / name))
        node, = [node for node in scene.nodes if not node.is_root]
        mesh, = scene.meshes
        self.assertEqual(node.mesh.element_id, mesh.element_id)
        identity = ((1, 0, 0), (0, 1, 0), (0, 0, 1), (0, 0, 0))
        self.assertEqual(node.node_to_world, identity)
        self.assertEqual(node.geometry_to_world, identity)
        self.assertEqual(scene.settings.unit_meters, 0.01)
        self.assertEqual((mesh.num_vertices, mesh.num_faces, mesh.num_triangles), (8, faces, 12))
        points = np.array(list(mesh.vertices)) * (scene.settings.unit_meters * 1000)
        self.assertEqual(set(map(tuple, points)), {
            (x, y, z) for x in (bounds[0][0], bounds[1][0])
            for y in (bounds[0][1], bounds[1][1]) for z in (bounds[0][2], bounds[1][2])
        })
        center = points.mean(axis=0)
        indices = list(mesh.vertex_indices)
        volume = 0
        for face in mesh.faces:
            self.assertEqual(face.num_indices, face_size)
            polygon = points[indices[face.index_begin:face.index_begin + face.num_indices]]
            for index in range(1, face_size - 1):
                a, b, c = polygon[[0, index, index + 1]]
                self.assertGreater(np.dot(np.cross(b - a, c - a), (a + b + c) / 3 - center), 0)
                volume += np.dot(a, np.cross(b, c)) / 6
        self.assertAlmostEqual(volume, 1000, places=6)
        print(f"INDEPENDENT ufbx {version('ufbx')}: {name}; one identity mesh node, "
              f"8 vertices, {faces} source faces, 12 outward triangles, 1000 mm³, sha256={HASHES[name]}", flush=True)


if __name__ == "__main__":
    unittest.main()
