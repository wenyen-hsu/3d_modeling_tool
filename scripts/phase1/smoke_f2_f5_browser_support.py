"""Test-only fixture generation and read-only native observations for the CDP suite."""

import faulthandler
import json
import math
import sys
from pathlib import Path
from threading import Thread
from urllib.parse import urlparse

import viewer
from selection_fixture import build_fixture
from test_f2_hole_rows import circular_edges, fx_f2_holes, shapes, surfaces
from test_f2_pattern_rows import fx_f2_patterns, mass, shape_signature
from test_f2_thread_rows import brep_sha, shape_count
from test_f5_mesh_rows import fx_f5_mesh_defects, mesh_file
from test_hole_thread import axial_section_vertices, section_groove_roots
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
from OCP.GeomAbs import GeomAbs_BSplineSurface, GeomAbs_Cone, GeomAbs_Cylinder
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SOLID
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt


def fixtures(directory):
    documents = {}

    def save(name, session):
        documents[name] = session.save_document(include_replay=True)

    for name in ("holes", "sketch", "thread", "rectangular", "circular", "mirror", "wedge", "wedge-support", "to-sloped", "blind", "empty"):
        session = viewer.Session(document_backup_path=directory / f"{name}-backup.json")
        if name in ("holes", "sketch"):
            fx_f2_holes(session)
            if name == "sketch":
                session.apply("sketch", {
                    "plane": session.dag.safe.plane_frame((0, 0, 10), (0, 0, 1), (1, 0, 0)),
                    "points": {"a": [15, 5], "b": [5, 15], "c": [1, 1], "d": [2, 1]},
                    "circles": {"c1": {"center": "a", "r": 2}, "c2": {"center": "b", "r": 2}},
                    "lines": {"line": ["c", "d"]}, "constraints": []})
        elif name == "thread":
            session.apply("cylinder", {"origin": [0, 0, 0], "radius": 5, "height": 10})
            first = session.dag.active_body_id
            session.apply("cylinder", {"origin": [30, 0, 0], "radius": 5, "height": 10, "new_body": True})
            session.select_body(first)
        elif name == "blind":
            session.apply("box", {"origin": [-5, -5, 0], "length": 50, "width": 10, "height": 10})
        elif name in ("wedge-support", "to-sloped"):
            session.apply("box", {"origin": [-5, -5, 0], "length": 50, "width": 10, "height": 20})
            session.apply("planar_cut", {"point": [0, 0, 10], "normal": [.1, 0, -1] if name == "wedge-support" else [-.1, 0, 1]})
        elif name == "empty":
            session.dag.load_definitions([])
        else:
            fx_f2_patterns(session, name)
        save(name, session)
    save("closed-mesh", build_fixture("FX-F5-CLOSED-MESH", directory / "closed-backup.json"))
    save("defects", fx_f5_mesh_defects(directory / "defects-backup.json")[0])
    (directory / "fixtures.json").write_text(json.dumps(documents))
    vertices = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (.5, .5, 1)]
    for extension in ("stl", "obj", "3mf"):
        for name, faces in (("open", [(0, 1, 2), (0, 2, 3)]),
                            ("nonmanifold", [(0, 1, 2), (1, 0, 3), (0, 1, 4)])):
            points = vertices[:4] if name == "open" else vertices
            (directory / f"{name}.{extension}").write_bytes(mesh_file(points, faces, extension))
        (directory / f"corrupt.{extension}").write_bytes(b"corrupt syntax")
        if extension != "stl":
            (directory / f"range.{extension}").write_bytes(mesh_file(vertices, [(0, 1, 99)], extension))


def native_observations():
    session = viewer.SESSION
    result = {"signature": session.document_signature(), "bodies": {}}
    for ident, body in session.dag.bodies.items():
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(body.raw, props)
        observed = {
            "backend": body.backend, "valid": BRepCheck_Analyzer(body.raw).IsValid(),
            "volume": body.volume(), "bbox": body.bounding_box(True),
            "center": props.CentreOfMass().Coord(), "brep_sha": brep_sha(body),
            "faces": shape_count(body, TopAbs_FACE), "edges": shape_count(body, TopAbs_EDGE),
            "solids": shape_count(body, TopAbs_SOLID),
            "shape_signature": shape_signature(body),
            "helical_faces": [index for index, face in enumerate(shapes(body.raw, TopAbs_FACE))
                              if BRepAdaptor_Surface(TopoDS.Face_s(face)).GetType() == GeomAbs_BSplineSurface],
            "circles": sorted(circular_edges(body.raw)),
            "cylinders": [{"radius": surface.Cylinder().Radius(),
                           "origin": surface.Cylinder().Location().Coord(),
                           "direction": surface.Cylinder().Axis().Direction().Coord()}
                          for _, surface in surfaces(body, GeomAbs_Cylinder)],
            "cones": [{"angle": abs(surface.Cone().SemiAngle()), "apex": surface.Cone().Apex().Coord(),
                       "circles": sorted(circular_edges(face))}
                      for face, surface in surfaces(body, GeomAbs_Cone)],
        }
        thread_nodes = [node for node in session.dag.nodes.values()
                        if node.op == "thread" and node.params.get("body_id") == ident]
        if thread_nodes and thread_nodes[-1].params.get("mode") == "modeled":
            length = 10 if thread_nodes[-1].params.get("full_length") else thread_nodes[-1].params["length"]
            observed["roots"] = [section_groove_roots(body, angle, False, 0, length)
                                 for angle in (0, math.pi / 2)] if abs(props.CentreOfMass().X()) < 1 else []
            if observed["roots"]:
                blank = session.dag.safe.cylinder((0, 0, 0), 5, 10)
                removed = session.dag.safe.boolean_difference(blank, body)
                section = [point for angle in (0, math.pi / 2) for point in axial_section_vertices(removed, angle)]
                observed["groove_extent"] = [min(z for z, _ in section), max(z for z, _ in section)]
                observed["root_diameter"] = session.dag.safe.thread_specification("M10x1.5")["external_root"]
                if length == 6:
                    intact = session.dag.safe.cylinder((0, 0, 6), 5, 4)
                    observed["intact_remainder"] = {
                        "volume": session.dag.safe.native_intersection_volume(body, intact),
                        "bbox": intact.bounding_box(True)}
        result["bodies"][ident] = observed
    return result


class ObservedHandler(viewer.Handler):
    def do_POST(self):
        if urlparse(self.path).path == "/test-observation/shutdown":
            self._json(200, {"ok": True})
            Thread(target=self.server.shutdown, daemon=True).start()
        else:
            super().do_POST()

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/test-observation/signature":
            self._json(200, viewer.SESSION.document_signature())
        elif path == "/test-observation/native":
            self._json(200, native_observations())
        elif path in ("/test-observation/wedge-reference", "/test-observation/wedge-support-reference"):
            reference = viewer.Session(document_backup_path=directory / "reference-backup.json")
            if path.endswith("wedge-support-reference"):
                reference.load_document(json.loads((directory / "fixtures.json").read_text())["wedge-support"])
            else:
                fx_f2_patterns(reference, "wedge")
            body = reference.dag.body
            self._json(200, {"volume": body.volume(), "shape_signature": shape_signature(body),
                             "bbox": body.bounding_box(True), "faces": shape_count(body, TopAbs_FACE),
                             "edges": shape_count(body, TopAbs_EDGE)})
        elif path == "/test-observation/depths":
            support = viewer.Session(document_backup_path=directory / "probe-backup.json")
            support.apply("box", {"origin": [-5, -5, 0], "length": 50, "width": 10, "height": 20})
            support.apply("planar_cut", {"point": [0, 0, 10], "normal": [.1, 0, -1]})
            cut = BRepAlgoAPI_Cut(support.dag.body.raw, viewer.SESSION.dag.body.raw)
            if not cut.IsDone():
                raise AssertionError("native removed-volume cut failed")
            depths = []
            for x in (0, 20, 40):
                probe = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, 0, -1), gp_Dir(0, 0, 1)), 1.5, 20).Shape()
                common = BRepAlgoAPI_Common(cut.Shape(), probe)
                if not common.IsDone():
                    raise AssertionError("native probe failed")
                depths.append(mass(common.Shape()) / math.pi)
            self._json(200, {"depths": depths})
        else:
            super().do_GET()


if __name__ == "__main__":
    faulthandler.dump_traceback_later(60, repeat=True)
    directory = Path(sys.argv[1])
    safe = viewer._hist._load_safe()
    assert safe.occt_available(), "native OCCT is required"
    assert not safe.usd_brep_available(), "usd-brep must be absent"
    assert safe.box(length=1, width=1, height=1).backend == "occt"
    fixtures(directory)
    viewer.SESSION = viewer.Session(document_backup_path=directory / "product-backup.json")
    server = viewer.ThreadingHTTPServer(("127.0.0.1", 0), ObservedHandler)
    print(json.dumps({"port": server.server_address[1], "backend": "occt"}), flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        if viewer._geometry_verification._pool is not None:
            viewer._geometry_verification._pool.shutdown(wait=True, cancel_futures=True)
