from __future__ import annotations

import hashlib
import io
import math
import sys
import tempfile
import unittest
from pathlib import Path

from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BinTools import BinTools, BinTools_FormatVersion_CURRENT
from OCP.GeomAbs import GeomAbs_BSplineSurface
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopTools import TopTools_IndexedMapOfShape
from OCP.TopoDS import TopoDS

sys.path.insert(0, str(Path(__file__).resolve().parent))

import viewer
from viewer import HistoryReplayError, Session
from test_hole_thread import axial_section_vertices, section_groove_roots, selected_surface, triangle_hit

safe = viewer._hist._load_safe()
_original_load_safe = viewer._hist._load_safe
_original_prefer_usd = safe._prefer_usd
_original_usd_available = safe.usd_brep_available


def setUpModule():
    if not safe.occt_available():
        raise RuntimeError("thread rows require native OCCT")
    safe._prefer_usd = lambda: False
    safe.usd_brep_available = lambda: False
    viewer._hist._load_safe = lambda: safe


def tearDownModule():
    viewer._hist._load_safe = _original_load_safe
    safe._prefer_usd = _original_prefer_usd
    safe.usd_brep_available = _original_usd_available


def fx_f2_coil_thread(session):
    ids = []
    for x in (0, 30):
        session.apply("cylinder", {"origin": [x, 0, 0], "radius": 5, "height": 10, "new_body": True})
        ids.append(session.dag.active_body_id)
    return ids


def thread_args(mode, length=6, full_length=False):
    return {"standard": "ISO metric coarse v1", "designation": "M10x1.5", "pitch": 1.5,
            "fit_class": "6g", "hand": "right", "mode": mode,
            "full_length": full_length, "length": length, "offset": 0}


def shape_count(body, kind):
    mapping = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(body.raw, kind, mapping)
    return mapping.Extent()


def brep_sha(body):
    stream = io.BytesIO()
    BinTools.Write_s(body.raw, stream, False, False, BinTools_FormatVersion_CURRENT)
    return hashlib.sha256(stream.getvalue()).hexdigest()


class ThreadRowTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.session = Session(document_backup_path=Path(self.directory.name) / "saved.json")
        self.ids = fx_f2_coil_thread(self.session)
        self.blanks = {ident: self.session.dag.bodies[ident].copy() for ident in self.ids}
        for blank in self.blanks.values():
            self.assertEqual(blank.backend, "occt")
            self.assertAlmostEqual(blank.volume(), 250 * math.pi, places=6)
        self.pick(self.ids[0])

    def pick(self, body_id, kind="cylinder"):
        self.session.select_body(body_id)
        face_id, point, _ = selected_surface(self.session.dag.bodies[body_id], kind)
        self.session.select("face", face_id, body_id, point)
        return face_id

    def assert_rejected_unchanged(self, session, command):
        session.save_document_to_backup()
        before = session.document_signature()
        digest = lambda data: hashlib.sha256(data).hexdigest()
        saved_sha = digest(session.document_backup_path.read_bytes())
        saved_bytes = session.document_backup_path.read_bytes()
        doc_sha = digest(session._document_bytes()[1])
        bodies = {ident: brep_sha(body) for ident, body in session.dag.bodies.items()}
        with self.assertRaises((HistoryReplayError, ValueError, safe.KernelAssertError)) as caught:
            command()
        self.assertEqual(session.document_signature(), before)
        self.assertEqual(digest(session.document_backup_path.read_bytes()), saved_sha)
        self.assertEqual(digest(session._document_bytes()[1]), doc_sha)
        self.assertEqual({ident: brep_sha(body) for ident, body in session.dag.bodies.items()}, bodies)
        session.save_document_to_backup()
        self.assertEqual(session.document_backup_path.read_bytes(), saved_bytes)
        self.assertEqual(digest(session.document_backup_path.read_bytes()), saved_sha)
        self.assertEqual(session.document_signature(), before)
        return str(caught.exception)

    def apply_thread(self, mode, length=6, full_length=False):
        self.session.apply("thread", thread_args(mode, length, full_length))
        return self.session.dag.nodes[self.session.dag.order[-1]]

    def attributes(self, node, body_id, length, mode):
        for key, expected in thread_args(mode, length, length == 10).items():
            self.assertEqual(node.params[key], expected)
        self.assertEqual(node.params["body_id"], body_id)
        self.assertEqual(node.query["kind"], "cylindrical_face")
        surface = node.query["surface"]
        self.assertAlmostEqual(2 * surface["radius"], 10, places=6)
        for actual, expected in zip(surface["axis_direction"], (0, 0, 1)):
            self.assertAlmostEqual(actual, expected, places=6)
        self.assertAlmostEqual(node.params["length"] / node.params["pitch"], length / 1.5, places=6)
        callout = self.session.dag.body_meshes[body_id]["thread_callouts"][-1]
        self.assertEqual((callout["surface_diameter"], callout["pitch"], callout["length"]), (10, 1.5, length))
        self.assertAlmostEqual(callout["length"] / callout["pitch"], length / 1.5, places=6)
        expected_turns = {6: 4, 10: 20 / 3}[length]
        self.assertEqual(node.params["length"] / node.params["pitch"], expected_turns)
        self.assertEqual(callout["length"] / callout["pitch"], expected_turns)

    def unchanged(self, body_id):
        before, after = self.blanks[body_id], self.session.dag.bodies[body_id]
        self.assertEqual(after.backend, "occt")
        self.assertEqual(brep_sha(after), brep_sha(before))
        self.assertEqual(after.volume(), before.volume())
        for kind in (TopAbs_FACE, TopAbs_EDGE):
            self.assertEqual(shape_count(after, kind), shape_count(before, kind))

    def metrology(self, body_id, length):
        body = self.session.dag.bodies[body_id]
        self.assertEqual(body.backend, "occt")
        self.assertTrue(BRepCheck_Analyzer(body.raw).IsValid())
        self.assertEqual(shape_count(body, TopAbs_SOLID), 1)
        self.assertLess(body.volume(), self.blanks[body_id].volume())
        removed = safe.boolean_difference(self.blanks[body_id], body)
        section_points = []
        all_roots = []
        for angle in (0, math.pi / 2):
            roots = section_groove_roots(body, angle, False, 0, length)
            phase = .75 + 1.5 * angle / (2 * math.pi)
            expected = [phase + turn * 1.5 for turn in range(-2, 10)
                        if 1e-4 < phase + turn * 1.5 < length - 1e-4]
            self.assertEqual(len(roots), len(expected))
            for (z, radius), target in zip(roots, expected):
                self.assertAlmostEqual(z, target, delta=2e-4)
                self.assertAlmostEqual(2 * radius, safe.thread_specification("M10x1.5")["external_root"], delta=2e-4)
            for first, second in zip(roots, roots[1:]):
                self.assertAlmostEqual(second[0] - first[0], 1.5, delta=2e-4)
            all_roots.append(roots)
            section_points.extend(axial_section_vertices(removed, angle))
        self.assertAlmostEqual(all_roots[1][0][0] - all_roots[0][0][0], .375, delta=2e-4)
        self.assertAlmostEqual(min(z for z, _ in section_points), 0, delta=2e-5)
        self.assertAlmostEqual(max(z for z, _ in section_points), length, delta=2e-5)
        measured_pitch = (all_roots[0][-1][0] - all_roots[0][0][0]) / (len(all_roots[0]) - 1)
        self.assertAlmostEqual(length / measured_pitch, length / 1.5, delta=2e-4)
        if length == 6:
            self.assertEqual([len(roots) for roots in all_roots], [4, 4])
        if length == 10:
            self.assertEqual([len(roots) for roots in all_roots], [7, 6])

    def report(self, invariant, error):
        print(f"ROW {self._testMethodDoc} invariant: {invariant} ; invalid rejected: {error}")

    def test_unsupported_planar_thread_host_rejected_transactionally(self):
        self.session.apply("box", {"length": 10, "width": 10, "height": 10, "new_body": True})
        self.pick(self.session.dag.active_body_id, "plane")
        error = self.assert_rejected_unchanged(self.session, lambda: self.session.apply("thread", thread_args("cosmetic")))
        self.assertIn("cylindrical face", error)

    def test_cmd_so_cmdp_so_solid_create_modify_pattern_hole_and_thread_thread(self):
        """CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-HOLE-AND-THREAD-THREAD"""
        selected = self.session.dag.selection["id"]
        error = self.assert_rejected_unchanged(self.session, lambda: self.session.apply(
            "thread", {**thread_args("cosmetic", 10, True), "pitch": 0}))
        self.assertIn("thread pitch must be a finite positive number", error)
        node = self.apply_thread("cosmetic", 10, True)
        self.attributes(node, self.ids[0], 10, "cosmetic")
        self.assertEqual(node.query["surface"]["id"], selected)
        self.unchanged(self.ids[0])
        self.session.edit(node.id, {"full_length": False, "length": 6})
        self.attributes(self.session.dag.nodes[node.id], self.ids[0], 6, "cosmetic")
        self.report("diameter10/pitch1.5/length10, +z, selected cylinder query; 20/3 and 4 stored turns", error)

    def test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_HOLE_AND_THREAD_THREAD_planar_host_atomic(self):
        self.pick(self.ids[0], "plane")
        self.assertEqual(self.session.dag.selection["surface"]["kind"], "plane")
        error = self.assert_rejected_unchanged(self.session, lambda: self.apply_thread("cosmetic"))
        self.assertIn("thread requires a cylindrical face", error)
        self.assertFalse(any(node.op == "thread" for node in self.session.dag.nodes.values()))
        for ident in self.ids:
            body = self.session.dag.bodies[ident]
            self.assertTrue(BRepCheck_Analyzer(body.raw).IsValid())
            self.assertAlmostEqual(body.volume(), 250 * math.pi, places=6)
            self.assertEqual(shape_count(body, TopAbs_FACE), 3)
            self.assertEqual(shape_count(body, TopAbs_EDGE), 3)
            self.assertEqual(self.session.dag.body_meshes[ident].get("thread_callouts", []), [])

    def test_cmd_so_cmdp_so_solid_create_modify_pattern_hole_and_thread_cosmetic_thread(self):
        """CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-HOLE-AND-THREAD-COSMETIC-THREAD"""
        error = self.assert_rejected_unchanged(self.session, lambda: self.session.apply(
            "thread", thread_args("cosmetic", 11)))
        self.assertIn("thread length is outside the selected cylinder", error)
        node = self.apply_thread("cosmetic")
        self.attributes(node, self.ids[0], 6, "cosmetic")
        for ident in self.ids:
            self.unchanged(ident)
        self.report("length6/pitch1.5=4 turns; both B-Rep hashes, face/edge counts and volumes unchanged", error)

    def test_cmd_so_cmdp_so_solid_create_modify_pattern_hole_and_thread_modeled_thread(self):
        """CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-HOLE-AND-THREAD-MODELED-THREAD"""
        error = self.assert_rejected_unchanged(self.session, lambda: self.session.apply(
            "thread", {**thread_args("modeled"), "pitch": 0}))
        self.assertIn("thread pitch must be a finite positive number", error)
        node = self.apply_thread("modeled")
        self.attributes(node, self.ids[0], 6, "modeled")
        self.metrology(self.ids[0], 6)
        body = self.session.dag.bodies[self.ids[0]]
        explorer = TopExp_Explorer(body.raw, TopAbs_FACE)
        index, helical = 0, []
        while explorer.More():
            if BRepAdaptor_Surface(TopoDS.Face_s(explorer.Current())).GetType() == GeomAbs_BSplineSurface:
                helical.append(index)
            index += 1
            explorer.Next()
        self.assertTrue(helical)
        mesh = self.session.dag.body_meshes[self.ids[0]]
        face_id = helical[0]
        self.assertEqual(mesh["face_surfaces"][face_id]["kind"], "other")
        self.session.select("face", face_id, self.ids[0], triangle_hit(mesh, face_id))
        self.assertEqual(self.session.dag.selection["id"], face_id)
        self.assertEqual(self.session.dag.selection["kind"], "face")
        self.session.edit(node.id, {"full_length": True, "length": 10})
        self.attributes(self.session.dag.nodes[node.id], self.ids[0], 10, "modeled")
        self.metrology(self.ids[0], 10)
        self.report("selectable BSpline groove face; measured pitch1.5 and quarter-turn shift; 4 and 20/3 turns; valid reduced-volume solid", error)

    def test_cmd_so_cmdp_so_solid_create_modify_pattern_hole_and_thread_repeat_thread(self):
        """CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-HOLE-AND-THREAD-REPEAT-THREAD"""
        errors = []
        for mode in ("modeled", "cosmetic"):
            self.pick(self.ids[0])
            first = self.apply_thread(mode)
            self.pick(self.ids[1], "plane")
            errors.append(self.assert_rejected_unchanged(self.session, lambda: self.session.apply("thread", {"repeat": True})))
            self.assertIn("thread requires a cylindrical face", errors[-1])
            self.pick(self.ids[1])
            self.session.apply("thread", {"repeat": True})
            second = self.session.dag.nodes[self.session.dag.order[-1]]
            for ident, node in zip(self.ids, (first, second)):
                self.attributes(node, ident, 6, mode)
                body = self.session.dag.bodies[ident]
                self.assertTrue(BRepCheck_Analyzer(body.raw).IsValid())
                self.assertEqual(shape_count(body, TopAbs_SOLID), 1)
                if mode == "cosmetic":
                    self.unchanged(ident)
                else:
                    self.assertLess(body.volume(), self.blanks[ident].volume())
            for key in thread_args(mode):
                self.assertEqual(first.params[key], second.params[key])
            if mode == "modeled":
                self.session.undo()
                self.session.undo()
                for ident in self.ids:
                    self.unchanged(ident)
        self.report("repeat preserves identical 4-turn params on two valid modeled solids; cosmetic B-Reps unchanged", " / ".join(errors))

    def test_cmd_so_cmdp_so_solid_create_modify_pattern_hole_and_thread_full_partial_length(self):
        """CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-HOLE-AND-THREAD-FULL-PARTIAL-LENGTH"""
        node = self.apply_thread("modeled", 10, True)
        self.metrology(self.ids[0], 10)
        self.attributes(node, self.ids[0], 10, "modeled")
        error = self.assert_rejected_unchanged(self.session, lambda: self.session.edit(node.id, {"pitch": 0}))
        self.assertIn("thread pitch must be a finite positive number", error)
        interval_error = self.assert_rejected_unchanged(self.session, lambda: self.session.edit(
            node.id, {"full_length": False, "length": 11}))
        self.assertIn("thread length is outside the selected cylinder", interval_error)
        self.session.edit(node.id, {"full_length": False, "length": 6})
        self.attributes(self.session.dag.nodes[node.id], self.ids[0], 6, "modeled")
        self.metrology(self.ids[0], 6)
        body = self.session.dag.bodies[self.ids[0]]
        remainder = safe.cylinder((0, 0, 6), 5, 4)
        self.assertAlmostEqual(safe.native_intersection_volume(body, remainder), remainder.volume(), delta=1e-5)
        low, high = remainder.bounding_box(True)
        self.assertAlmostEqual(low[2], 6, places=6)
        self.assertAlmostEqual(high[2], 10, places=6)
        self.assertAlmostEqual(high[2] - low[2], 4, places=6)
        self.report("measured groove extents 0..10 vs 0..6; four roots/4 turns partial, 20/3 full; intact 4mm remainder", error)


if __name__ == "__main__":
    unittest.main()
