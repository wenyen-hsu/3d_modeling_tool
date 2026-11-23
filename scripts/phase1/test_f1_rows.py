"""Row-level F1 acceptance: one named test per ledger row (sketch, constraints, selection, canvas, combine)."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "phase3"))
sys.path.insert(0, str(HERE.parent / "phase7"))

import sketch as skmod
import test_selection_filters as tsf
import test_sketch3d as t3
from viewer import HistoryReplayError, Session, _document_content_digest

TOL = 1e-6


def glyph_frames(row: dict) -> list[dict]:
    """Recover each glyph's placement frame by fitting the font's own glyph outline onto the saved outline."""
    import numpy as np
    from OCP.NCollection import NCollection_Utf8String
    from OCP.StdPrs import StdPrs_BRepFont
    font = StdPrs_BRepFont(NCollection_Utf8String(row["font"]), row["height"])
    frames, offset = [], 0
    for char in row["text"]:
        source = skmod._tools()._outlines(font, char)  # glyph-local: pen origin at (0, 0), baseline y = 0
        target = row["outlines_uv"][offset:offset + len(source)]
        offset += len(source)
        a = np.array([p + [1.0] for loop in source for p in loop])
        b = np.array([p for loop in target for p in loop])
        m = np.linalg.lstsq(a, b, rcond=None)[0]
        frames.append({"char": char, "origin": m[2].tolist(), "x": m[0].tolist(), "y": m[1].tolist(),
                       "residual": float(np.max(np.abs(a @ m - b)))})
    if offset != len(row["outlines_uv"]):
        raise AssertionError("saved outlines do not match the glyphs of the text")
    return frames


def image_png(width=1000, height=500) -> bytes:
    import io
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (width, height), (80, 100, 120)).save(out, format="PNG")
    return out.getvalue()


class RowHarness(unittest.TestCase):
    """Active-document signature plus last-saved native bytes; rejected edits must leave both unchanged."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.backup = Path(self.temporary.name) / "last-saved.cadworkbench.json"
        self.session = Session(document_backup_path=self.backup)

    def signature(self) -> dict:
        s = self.session
        payload = s.payload()
        return {
            "digest": _document_content_digest(s.save_document()),
            "history": copy.deepcopy(s.dag.to_list()),
            "undo": len(s.undo_stack),
            "redo": len(s.redo_stack),
            "sketch": json.dumps(payload.get("sketch"), sort_keys=True, default=str),
            "sketch3d": json.dumps(payload.get("sketch3d"), sort_keys=True, default=str),
            "canvases": json.dumps(payload.get("canvases"), sort_keys=True, default=str),
            "bodies": {bid: (b.volume(), [list(v) for v in b.bounding_box()]) for bid, b in s.dag.bodies.items()},
        }

    def saved_hash(self) -> str:
        return hashlib.sha256(self.backup.read_bytes()).hexdigest()

    def assert_rejected_unchanged(self, action) -> str:
        self.session.save_document_to_backup()
        saved, before = self.saved_hash(), self.signature()
        try:
            result = action()
        except AssertionError:
            raise
        except Exception as error:  # product rejection
            message = str(error) or type(error).__name__
        else:
            self.assertIs(result.get("ok"), False, f"invalid case was accepted: {result}")
            message = str(result.get("error") or result.get("sketch_diagnostics") or "rejected")
        self.assertEqual(self.signature(), before)
        self.assertEqual(self.saved_hash(), saved)
        return message

    # 2D sketch helpers
    def sketch(self, points: dict, lines: dict | None = None, circles: dict | None = None, splines: dict | None = None) -> dict:
        sk = skmod.empty_sketch()
        sk["points"].update({k: [float(x), float(y)] for k, (x, y) in points.items()})
        sk["lines"].update({k: list(v) for k, v in (lines or {}).items()})
        sk["circles"].update({k: {"center": c, "r": float(r)} for k, (c, r) in (circles or {}).items()})
        for sid, spec in (splines or {}).items():
            sk.setdefault("splines", {})[sid] = spec
        self.session.apply("sketch", sk)
        return self.current()

    def current(self) -> dict:
        return copy.deepcopy(self.session.dag.current_sketch())

    def act(self, action: str, **data) -> dict:
        result = self.session.sketch_action(action, data)
        self.assertIs(result.get("ok", True), True, result)
        return self.current()

    def constrain(self, kind: str, **data) -> dict:
        return self.act("constrain", kind=kind, **data)

    def fix(self, *ids: str) -> None:
        for ident in ids:
            self.constrain("fix", a=ident)

    def p(self, sk: dict, pid: str) -> list:
        return sk["points"][pid]

    def length(self, sk: dict, lid: str) -> float:
        a, b = skmod.line_points(sk["lines"][lid])
        return math.dist(sk["points"][a], sk["points"][b])

    def direction(self, sk: dict, lid: str) -> tuple:
        a, b = (sk["points"][q] for q in skmod.line_points(sk["lines"][lid]))
        d = math.dist(a, b)
        return ((b[0] - a[0]) / d, (b[1] - a[1]) / d)

    def reject_constraint(self, kind: str, **data) -> str:
        return self.assert_rejected_unchanged(lambda: self.session.sketch_action("constrain", {"kind": kind, **data}))


class F1Sketch3DRows(RowHarness):
    def add3d(self, entity: dict) -> dict:
        result = self.session.sketch3d_action("add", {"entity": entity})
        self.assertIs(result["ok"], True, result.get("error"))
        return result["sketch3d"]["entities"][-1]

    def reject3d(self, entity: dict) -> str:
        return self.assert_rejected_unchanged(lambda: self.session.sketch3d_action("add", {"entity": entity}))

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_3D_SKETCH_MODE_3D_SKETCH_LINE(self):
        e = self.add3d({"kind": "line", "start": [0, 0, 0], "end": [10, 0, 5]})
        self.assertEqual(e["points"], [[0.0, 0.0, 0.0], [10.0, 0.0, 5.0]])
        self.assertAlmostEqual(e["length"], math.sqrt(125), places=9)
        self.assertEqual([round(p[2], 9) for p in (e["curves"][0][0], e["curves"][0][-1])], [0.0, 5.0])
        self.assertIn("coincide", self.reject3d({"kind": "line", "start": [0, 0, 0], "end": [0, 0, 0]}))

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_3D_SKETCH_MODE_3D_SKETCH_ARC(self):
        e = self.add3d(t3.VALID["arc"])
        n = (0, 1 / math.sqrt(2), 1 / math.sqrt(2))
        for p in (e["curves"][0][0], e["curves"][0][-1]):
            self.assertAlmostEqual(math.dist(p, (0, 0, 0)), 5.0, places=9)
            self.assertAlmostEqual(sum(a * b for a, b in zip(p, n)), 0.0, places=9)
        self.assertAlmostEqual(e["metrics"]["sweep_deg"], 90.0, places=9)
        self.assertIn("not on the declared circle", self.reject3d(t3.INVALID["arc"][0]))

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_3D_SKETCH_MODE_3D_SKETCH_SPLINE(self):
        e = self.add3d({"kind": "spline", "points": [[0, 0, 0], [5, 0, 5], [10, 5, 10]]})
        self.assertLessEqual(e["metrics"]["max_fit_deviation"], 1e-6)
        self.assertEqual(e["points"], [[0.0, 0.0, 0.0], [5.0, 0.0, 5.0], [10.0, 5.0, 10.0]])
        self.assertLessEqual(math.dist(e["curves"][0][0], (0, 0, 0)), 1e-6)
        self.assertLessEqual(math.dist(e["curves"][0][-1], (10, 5, 10)), 1e-6)
        for bad in t3.INVALID["spline"]:
            self.assertIn("two distinct", self.reject3d(bad))

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_3D_SKETCH_MODE_3D_SKETCH_RECTANGLE(self):
        e = self.add3d({"kind": "rectangle", "origin": [0, 0, 0], "u": [10, 0, 5], "v": [0, 10, 0]})
        self.assertEqual(e["points"], [[0, 0, 0], [10, 0, 5], [10, 10, 5], [0, 10, 0]])
        self.assertAlmostEqual(e["metrics"]["edge_u"], math.sqrt(125), places=9)
        self.assertEqual(e["metrics"]["edge_v"], 10.0)
        self.assertEqual(e["metrics"]["dot_uv"], 0.0)
        self.assertTrue(e["metrics"]["closed"])
        self.assertEqual(e["curves"][-1][-1], e["curves"][0][0])
        self.assertIn("collinear", self.reject3d({"kind": "rectangle", "origin": [0, 0, 0], "u": [10, 0, 5], "v": [20, 0, 10]}))

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_3D_SKETCH_MODE_3D_SKETCH_CIRCLE(self):
        e = self.add3d({"kind": "circle", "center": [0, 0, 0], "radius": 5, "normal": [1, 0, 0]})
        samples = e["curves"][0]
        self.assertTrue(all(abs(p[0]) < 1e-9 for p in samples))
        self.assertTrue(all(abs(math.hypot(p[1], p[2]) - 5) < 1e-9 for p in samples))
        for target in ((0, 5, 0), (0, 0, 5)):
            self.assertLess(min(math.dist(p, target) for p in samples), 1e-9)
        self.assertIn("radius must be positive", self.reject3d({"kind": "circle", "center": [0, 0, 0], "radius": 0, "normal": [1, 0, 0]}))
        self.assertIn("normal must be non-zero", self.reject3d({"kind": "circle", "center": [0, 0, 0], "radius": 5, "normal": [0, 0, 0]}))

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_3D_SKETCH_MODE_3D_SKETCH_ELLIPSE(self):
        e = self.add3d({"kind": "ellipse", "center": [0, 0, 0], "major": [0, 10, 0], "minor": [0, 0, 5]})
        m = e["metrics"]
        self.assertEqual((m["semi_major"], m["semi_minor"]), (10.0, 5.0))
        self.assertEqual(m["normal"], [1.0, 0.0, 0.0])
        self.assertTrue(all(abs(p[0]) < 1e-9 for p in e["curves"][0]))
        self.assertIn("collinear", self.reject3d({"kind": "ellipse", "center": [0, 0, 0], "major": [0, 10, 0], "minor": [0, 5, 0]}))

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_3D_SKETCH_MODE_3D_SKETCH_POINT(self):
        e = self.add3d({"kind": "point", "point": [2, 3, 4]})
        self.assertEqual(e["points"], [[2.0, 3.0, 4.0]])
        for bad in ([math.nan, 3, 4], [2, math.inf, 4], [2, 3, -math.inf]):
            self.assertIn("finite", self.reject3d({"kind": "point", "point": bad}))

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_3D_SKETCH_MODE_3D_SKETCH_TEXT(self):
        e = self.add3d(t3.VALID["text"])
        self.assertEqual(e["definition"]["text"], "3D")
        self.assertEqual(e["metrics"]["anchor"], [0.0, 0.0, 0.0])
        self.assertEqual(e["metrics"]["normal"], [1.0, 0.0, 0.0])
        self.assertLess(e["metrics"]["max_plane_deviation"], 1e-6)
        self.assertIn("zero area", self.reject3d(t3.INVALID["text"][0]))

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_3D_SKETCH_MODE_3D_SKETCH_CONIC_CURVE(self):
        e = self.add3d(t3.VALID["conic"])
        self.assertEqual(e["curves"][0][0], [0.0, 0.0, 0.0])
        self.assertLess(math.dist(e["curves"][0][-1], (20, 0, 0)), 1e-9)
        self.assertAlmostEqual(e["metrics"]["rho"], 0.5, places=9)
        self.assertTrue(all(abs(p[2]) < 1e-12 for p in e["curves"][0]))
        self.assertIn("coincide", self.reject3d(t3.INVALID["conic"][0]))

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_PROJECT_INCLUDE_INTERSECT_INCLUDE_3D_GEOMETRY(self):
        self.session.apply("extrude", {"size_xy": [2, 2], "direction": [1, 0, 1], "distance": 10 * math.sqrt(2)})
        self.session.apply("translate", {"offset": [1, 1, 0]})
        frames = self.session.payload()["edge_frames"]
        edge_id = next(f["id"] for f in frames if math.dist(f["start"], (0, 0, 0)) < 1e-6
                       and math.dist(f["end"], (10, 0, 10)) < 1e-6)
        e = self.add3d({"kind": "include", "edge_id": edge_id})
        self.assertTrue(e["reference"])
        self.assertFalse(e["metrics"]["profile"])
        self.assertLess(math.dist(e["metrics"]["start"], (0, 0, 0)), 1e-9)
        self.assertLess(math.dist(e["metrics"]["end"], (10, 0, 10)), 1e-9)
        self.assertAlmostEqual(e["length"], 10 * math.sqrt(2), places=9)
        self.assertIn("only a body edge", self.reject3d({"kind": "include", "edge_id": 0, "element": "face"}))

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_PROJECT_INCLUDE_INTERSECT_INTERSECTION_CURVE(self):
        self.session.apply("cylinder", {"origin": [0, 0, 0], "radius": 5, "height": 10})
        side = next(f["id"] for f in self.session.payload()["face_frames"] if 0 < f["centroid"][2] < 10)
        e = self.add3d({"kind": "intersection", "plane_origin": [3, 0, 0], "plane_normal": [1, 0, 0], "face_id": side})
        self.assertEqual(e["metrics"]["count"], 2)
        ends = sorted(sorted(map(tuple, pair)) for pair in e["metrics"]["endpoints"])
        for (a, b), y in zip(ends, (-4.0, 4.0)):
            self.assertLess(math.dist(a, (3, y, 0)), 1e-9)
            self.assertLess(math.dist(b, (3, y, 10)), 1e-9)
        for length in e["metrics"]["lengths"]:
            self.assertAlmostEqual(length, 10.0, places=9)
        self.assertIn("no curves", self.reject3d(
            {"kind": "intersection", "plane_origin": [6, 0, 0], "plane_normal": [1, 0, 0], "face_id": side}))


class F1ConstraintRows(RowHarness):
    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_DIMENSION_DRIVING_DIMENSION(self):
        self.sketch({"A": (0, 0), "B": (10, 0)}, {"L": ["A", "B"]})
        self.fix("A")
        self.constrain("horizontal", a="L")
        sk = self.constrain("distance", a="L", value=10, id="D")
        self.assertAlmostEqual(self.length(sk, "L"), 10, delta=TOL)
        sk = self.act("update_constraint", id="D", value=12)
        self.assertAlmostEqual(self.length(sk, "L"), 12, delta=TOL)
        self.assertLessEqual(math.dist(self.p(sk, "A"), (0, 0)), TOL)
        self.assertAlmostEqual(next(c for c in sk["constraints"] if c["id"] == "D")["value"], 12)
        self.assertIn("positive", self.assert_rejected_unchanged(
            lambda: self.session.sketch_action("update_constraint", {"id": "D", "value": -5})))

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_DIMENSION_DRIVEN_DIMENSION(self):
        self.sketch({"A": (0, 0), "B": (10, 0)}, {"L": ["A", "B"]})
        self.fix("A", "B")
        sk = self.constrain("distance", a="L", driven=True, id="R")
        row = next(c for c in sk["constraints"] if c["id"] == "R")
        self.assertIs(row["driven"], True)
        self.assertAlmostEqual(row["value"], 10, delta=TOL)
        self.assertEqual((self.p(sk, "A"), self.p(sk, "B")), ([0.0, 0.0], [10.0, 0.0]))
        message = self.assert_rejected_unchanged(
            lambda: self.session.sketch_action("update_constraint", {"id": "R", "value": 12}))
        self.assertIn("driven", message)
        sk = self.current()
        self.assertAlmostEqual(self.length(sk, "L"), 10, delta=TOL)
        self.assertAlmostEqual(next(c for c in sk["constraints"] if c["id"] == "R")["value"], 10, delta=TOL)

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_CONSTRAINTS_HORIZONTAL_VERTICAL(self):
        self.sketch({"A": (0, 0), "B": (10, 3)}, {"H": ["A", "B"]}, {"C": ("A", 2)})
        sk = self.constrain("horizontal", a="H")
        self.assertAlmostEqual(self.p(sk, "A")[1], self.p(sk, "B")[1], delta=TOL)
        self.reject_constraint("horizontal", a="C")
        self.sketch({"A": (0, 0), "B": (4, 10)}, {"V": ["A", "B"]}, {"C": ("A", 2)})
        sk = self.constrain("vertical", a="V")
        self.assertAlmostEqual(self.p(sk, "A")[0], self.p(sk, "B")[0], delta=TOL)
        self.reject_constraint("vertical", a="C")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_CONSTRAINTS_COINCIDENT(self):
        self.sketch({"Q": (7, 9), "P": (2, 3), "R": (0, 0)}, {"L": ["R", "P"]})
        self.fix("Q")
        before = self.current()
        sk = self.constrain("coincident", a="P", b="Q")
        self.assertLessEqual(math.dist(self.p(sk, "P"), self.p(sk, "Q")), TOL)
        self.assertLessEqual(math.dist(self.p(sk, "Q"), (7, 9)), TOL)
        self.assertLessEqual(math.dist(self.p(sk, "P"), (7, 9)), TOL)
        self.assertFalse([c for c in sk["constraints"] if c["kind"] in skmod.DIMENSION_KINDS])
        self.assertEqual(len(sk["constraints"]), len(before["constraints"]) + 1)
        self.session.apply("box", {"origin": [0, 0, 0], "length": 10, "width": 10, "height": 10})
        faces = [f["id"] for f in self.session.payload()["face_frames"]][:2]
        self.reject_constraint("coincident", a=f"face:{faces[0]}", b=f"face:{faces[1]}")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_CONSTRAINTS_TANGENT(self):
        self.sketch({"A": (-20, 6), "B": (20, 6), "O": (0, 0)}, {"L": ["A", "B"]}, {"C": ("O", 5)})
        self.fix("A", "B")
        self.constrain("radius", a="C", value=5)
        sk = self.constrain("tangent", a="L", b="C")
        o = self.p(sk, "O")
        self.assertAlmostEqual(abs(o[1] - 6), 5, delta=TOL)
        self.assertAlmostEqual(sk["circles"]["C"]["r"], 5, delta=TOL)
        foot = (o[0], 6.0)
        radial = (foot[0] - o[0], foot[1] - o[1])
        self.assertAlmostEqual(radial[0] * 1 + radial[1] * 0, 0, delta=TOL)
        # Invalid: line y=6, centre (0,0) and radius 5 all fixed, then tangency demanded.
        self.sketch({"A": (-20, 6), "B": (20, 6), "O": (0, 0)}, {"L": ["A", "B"]}, {"C": ("O", 5)})
        self.fix("A", "B", "O")
        self.constrain("radius", a="C", value=5)
        self.reject_constraint("tangent", a="L", b="C")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_CONSTRAINTS_EQUAL(self):
        self.sketch({"A": (0, 0), "B": (10, 0), "C": (0, 5), "D": (15, 5)}, {"L1": ["A", "B"], "L2": ["C", "D"]})
        self.fix("A", "B")
        sk = self.constrain("equal", a="L1", b="L2")
        self.assertAlmostEqual(self.length(sk, "L1"), 10, delta=TOL)
        self.assertAlmostEqual(self.length(sk, "L2"), 10, delta=TOL)
        self.assertLessEqual(math.dist(self.p(sk, "A"), (0, 0)) + math.dist(self.p(sk, "B"), (10, 0)), TOL)
        self.reject_constraint("equal", a="C", b="L1")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_CONSTRAINTS_PARALLEL(self):
        self.sketch({"A": (0, 0), "B": (10, 0), "C": (0, 5), "D": (4, 8), "O": (20, 20)},
                    {"LA": ["A", "B"], "LB": ["C", "D"]}, {"K": ("O", 2)})
        self.constrain("distance", a="LA", value=10)
        self.constrain("distance", a="LB", value=5)
        sk = self.constrain("parallel", a="LA", b="LB")
        da, db = self.direction(sk, "LA"), self.direction(sk, "LB")
        self.assertLessEqual(abs(da[0] * db[1] - da[1] * db[0]), TOL)
        self.assertAlmostEqual(self.length(sk, "LA"), 10, delta=TOL)
        self.assertAlmostEqual(self.length(sk, "LB"), 5, delta=TOL)
        self.reject_constraint("parallel", a="LA", b="K")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_CONSTRAINTS_PERPENDICULAR(self):
        self.sketch({"A": (0, 0), "B": (10, 0), "C": (0, 5), "D": (4, 8), "O": (20, 20), "Q": (30, 20)},
                    {"LA": ["A", "B"], "LB": ["C", "D"]}, {"K1": ("O", 2), "K2": ("Q", 3)})
        sk = self.constrain("perpendicular", a="LA", b="LB")
        da, db = self.direction(sk, "LA"), self.direction(sk, "LB")
        self.assertLessEqual(abs(da[0] * db[0] + da[1] * db[1]), TOL)
        self.assertGreater(abs(self.length(sk, "LA") - self.length(sk, "LB")), 1)
        self.assertEqual([c["kind"] for c in sk["constraints"]], ["perpendicular"])
        self.reject_constraint("perpendicular", a="K1", b="K2")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_CONSTRAINTS_FIX_UNFIX(self):
        self.sketch({"A": (1, 2), "B": (11, 2)}, {"L": ["A", "B"]})
        sk = self.constrain("fix", a="L")
        result = self.session.sketch_action("drag", {"id": "A", "u": 1 + 3, "v": 2 - 4})
        sk = self.current()
        self.assertEqual((self.p(sk, "A"), self.p(sk, "B")), ([1.0, 2.0], [11.0, 2.0]), result.get("ok"))
        sk = self.act("unfix", id="L")
        self.assertFalse([c for c in sk["constraints"] if c["kind"] == "fix"])
        self.act("drag", id="A", u=2.0, v=2.0)
        sk = self.current()
        self.assertLessEqual(math.dist(self.p(sk, "A"), (2, 2)), TOL)
        # Invalid: an entity that existed and was deleted through the sketch delete action.
        before = set(self.current()["lines"])
        (gone,) = set(self.act("line", a=[20, 0], b=[25, 0])["lines"]) - before
        self.act("delete_entities", ids=[gone])
        self.assertNotIn(gone, self.current()["lines"])
        self.assertIn(gone, self.reject_constraint("fix", a=gone))
        self.assertIn("unknown sketch entity", self.assert_rejected_unchanged(
            lambda: self.session.sketch_action("delete_entities", {"ids": [gone]})))

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_CONSTRAINTS_MIDPOINT(self):
        self.sketch({"A": (0, 0), "B": (10, 10), "M": (7, 5), "O": (20, 0)}, {"L": ["A", "B"]}, {"K": ("O", 2)})
        self.fix("A", "B")
        sk = self.constrain("midpoint", a="M", b="L")
        self.assertLessEqual(math.dist(self.p(sk, "M"), (5, 5)), TOL)
        self.assertLessEqual(math.dist(self.p(sk, "A"), (0, 0)) + math.dist(self.p(sk, "B"), (10, 10)), TOL)
        self.reject_constraint("midpoint", a="K", b="L")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_CONSTRAINTS_CONCENTRIC(self):
        self.sketch({"O1": (0, 0), "O2": (3, 4), "A": (20, 0), "B": (30, 0), "P": (40, 4)},
                    {"L": ["A", "B"]}, {"K1": ("O1", 5), "K2": ("O2", 2)})
        self.fix("O1")
        self.constrain("radius", a="K1", value=5)
        self.constrain("radius", a="K2", value=2)
        sk = self.constrain("concentric", a="K1", b="K2")
        self.assertLessEqual(math.dist(self.p(sk, "O1"), self.p(sk, "O2")), TOL)
        self.assertLessEqual(math.dist(self.p(sk, "O1"), (0, 0)), TOL)
        self.assertAlmostEqual(sk["circles"]["K1"]["r"], 5, delta=TOL)
        self.assertAlmostEqual(sk["circles"]["K2"]["r"], 2, delta=TOL)
        self.assertNotIn("equal", [c["kind"] for c in sk["constraints"]])
        self.reject_constraint("concentric", a="L", b="P")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_CONSTRAINTS_COLLINEAR(self):
        self.sketch({"A0": (0, 0), "A1": (10, 0), "B0": (3, 4), "B1": (8, 4), "O": (20, 20)},
                    {"A": ["A0", "A1"], "B": ["B0", "B1"]}, {"K": ("O", 2)})
        self.fix("A")
        self.constrain("distance", a="B", value=5)
        sk = self.constrain("collinear", a="A", b="B")
        for pid in ("A0", "A1", "B0", "B1"):
            self.assertLessEqual(abs(self.p(sk, pid)[1]), TOL)
        self.assertAlmostEqual(self.length(sk, "A"), 10, delta=TOL)
        self.assertAlmostEqual(self.length(sk, "B"), 5, delta=TOL)
        self.assertGreater(abs(self.length(sk, "B") - math.sqrt(41)), 1)
        self.act("text_frame", text="T", frame=[[30, 6], [40, 12]], height=2)
        text_id = next(iter(self.current()["texts"]))
        self.reject_constraint("collinear", a="K", b=text_id)

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_CONSTRAINTS_SYMMETRY(self):
        self.sketch({"P": (-4, 3), "Q": (7, 5), "X0": (1, -10), "X1": (1, 10)}, {"AX": ["X0", "X1"]})
        self.fix("P", "AX")
        sk = self.constrain("symmetry", a="P", b="Q", line="AX")
        q, p = self.p(sk, "Q"), self.p(sk, "P")
        self.assertLessEqual(math.dist(q, (6, 3)), TOL)
        self.assertAlmostEqual(abs(p[0] - 1), abs(q[0] - 1), delta=TOL)
        self.assertAlmostEqual(p[1], q[1], delta=TOL)
        zero_axis = skmod.empty_sketch()
        zero_axis["points"].update({"P": [-4.0, 3.0], "Q": [7.0, 5.0], "Z0": [1.0, 0.0], "Z1": [1.0, 0.0]})
        zero_axis["lines"]["ZX"] = ["Z0", "Z1"]
        zero_axis["constraints"] = [{"id": "s0", "kind": "symmetry", "a": "P", "b": "Q", "line": "ZX"}]
        self.assertIn("degenerate", self.assert_rejected_unchanged(lambda: self.session.apply("sketch", zero_axis)))

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_CONSTRAINTS_CURVATURE(self):
        # FX-G2-CURVATURE: cubic Bezier pair sharing a G1 joint, then the product's Curvature constraint.
        bezier = lambda ids: {"points": ids, "closed": False, "kind": "bezier"}
        self.sketch({"a0": (0, 0), "a1": (3, 0), "a2": (6, 1), "a3": (9, 3),
                     "b0": (9, 3), "b1": (12, 5), "b2": (16, 5), "b3": (20, 4)},
                    splines={"S1": bezier(["a0", "a1", "a2", "a3"]), "S2": bezier(["b0", "b1", "b2", "b3"])})
        self.constrain("coincident", a="a3", b="b0")
        sk = self.constrain("curvature", a="S1", b="S2", endpoint="end", other_endpoint="start")

        def differential(sk, sid, endpoint):
            pts = [sk["points"][q] for q in sk["splines"][sid]["points"]]
            if endpoint == "end":
                pts = pts[::-1]
            p0, p1, p2 = pts[0], pts[1], pts[2]
            d1 = (3 * (p1[0] - p0[0]), 3 * (p1[1] - p0[1]))
            d2 = (6 * (p2[0] - 2 * p1[0] + p0[0]), 6 * (p2[1] - 2 * p1[1] + p0[1]))
            speed = math.hypot(*d1)
            curvature = (d1[0] * d2[1] - d1[1] * d2[0]) / speed ** 3
            tangent = (d1[0] / speed, d1[1] / speed)
            if endpoint == "end":  # path direction and signed curvature are reversed for the end
                tangent, curvature = (-tangent[0], -tangent[1]), curvature
            return p0, tangent, curvature

        pa, ta, ka = differential(sk, "S1", "end")
        pb, tb, kb = differential(sk, "S2", "start")
        self.assertLessEqual(math.dist(pa, pb), 1e-6)
        self.assertLessEqual(abs(math.atan2(ta[0] * tb[1] - ta[1] * tb[0], ta[0] * tb[0] + ta[1] * tb[1])), 1e-4)
        self.assertLessEqual(abs(abs(ka) - abs(kb)), 1e-5)
        self.sketch({"A": (0, 0), "B": (10, 0), "C": (10, 0), "D": (20, 5)}, {"L1": ["A", "B"], "L2": ["C", "D"]})
        self.reject_constraint("curvature", a="L1", b="L2", endpoint="end", other_endpoint="start")


class F1SelectionRows(unittest.TestCase):
    setUp = tsf.SelectionFilterTests.setUp
    signature = tsf.SelectionFilterTests.signature
    backup_hash = tsf.SelectionFilterTests.backup_hash
    unchanged = tsf.SelectionFilterTests.unchanged
    enable = tsf.SelectionFilterTests.enable
    pick = tsf.SelectionFilterTests.pick
    reject = tsf.SelectionFilterTests.reject

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_SELECT_THROUGH(self):
        ray = {"ray": {"origin": [45, 5, 30], "direction": [0, 0, -2]}}
        self.enable("body", through=True)
        result = self.session.pick_selection(ray)
        self.assertEqual(result["selection"]["id"], "B_BACK")
        self.assertEqual([h["id"] for h in result["hits"]], ["B_FRONT", "B_BACK"])
        self.unchanged()
        previous = copy.deepcopy(self.session.filtered_selection)
        with self.assertRaisesRegex(tsf.filters.SelectionRejected, "no_hit"):
            self.session.pick_selection({"ray": {"origin": [100, 100, 30], "direction": [0, 0, -1]}})
        self.assertEqual(self.session.filtered_selection, previous)
        self.unchanged()

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_BODIES(self):
        self.enable("body")
        hit = self.session.pick_selection({"ray": {"origin": [5, 5, 20], "direction": [0, 0, -1]}})
        self.assertEqual((hit["selection"]["kind"], hit["selection"]["id"]), ("body", "BODY_A"))
        self.assertNotIn(self.face_top, json.dumps(hit["selection"]))
        self.unchanged()
        self.reject("body_face", self.face_top, "kind_disabled")

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_BODY_EDGES(self):
        self.enable("body_edge")
        selected = self.pick("body_edge", self.edge_e1)
        self.assertEqual((selected["kind"], selected["owner"]), ("body_edge", "BODY_A"))
        self.reject("sketch_curve", "S1", "kind_disabled")

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_BODY_FACES(self):
        self.enable("body_face")
        self.assertEqual(self.pick("body_face", self.face_top)["owner"], "BODY_A")
        self.reject("work_geometry", "planes:W1", "kind_disabled")

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_BODY_VERTICES(self):
        self.enable("body_vertex")
        self.assertEqual(self.pick("body_vertex", self.vertex_v1)["xyz"], [0, 0, 0])
        self.reject("body", "BODY_A", "kind_disabled")

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_DIMENSIONS(self):
        self.enable("dimension")
        selected = self.pick("dimension", "DIM_D1")
        self.assertEqual((selected["value"], selected["units"]), (10, "mm"))
        self.reject("sketch_curve", "S1", "kind_disabled")

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_FEATURES(self):
        features = len(self.session.dag.to_list())
        self.enable("feature")
        self.assertEqual(self.pick("feature", "FEATURE_EXTRUDE_1")["operation"], "extrude")
        self.assertEqual(len(self.session.dag.to_list()), features)
        self.reject("body_face", self.face_top, "kind_disabled")

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_SKETCH_CURVES(self):
        self.enable("sketch_curve")
        self.assertEqual(self.pick("sketch_curve", "S1")["kind"], "sketch_curve")
        self.reject("sketch_curve", "DIM_D1")
        self.reject("body", "BODY_A", "kind_disabled")

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_SKETCH_GEOMETRY_CONSTRAINT(self):
        self.enable("sketch_constraint")
        self.assertEqual(self.pick("sketch_constraint", "CONSTRAINT_COINCIDENT_1")["xyz"], [2, 3, 0])
        self.reject("sketch_point", "P1", "kind_disabled")

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_SKETCH_POINTS(self):
        self.enable("sketch_point")
        self.assertEqual(self.pick("sketch_point", "P1")["xyz"], [2, 3, 0])
        self.reject("sketch_constraint", "CONSTRAINT_COINCIDENT_1", "kind_disabled")

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_SKETCH_PROFILES(self):
        self.enable("sketch_profile")
        selected = self.pick("sketch_profile", self.profile_p1)
        self.assertEqual(selected["kind"], "sketch_profile")
        self.assertEqual(selected["boundary_ids"], ["AB", "BC", "CD", "DA"])
        self.reject("sketch_profile", "S1")

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_TEXT_SELECTION(self):
        self.enable("text")
        selected = self.pick("text", "TEXT_T1")
        self.assertEqual((selected["kind"], selected["payload"]), ("text", "A1"))
        self.reject("text", "DIM_D1", "entity_not_found")

    def test_CMD_CV_CMDP_CV_CONSTRUCTION_AND_SELECTION_SELECTION_FILTERS_WORK_GEOMETRY(self):
        self.enable("work_geometry")
        selected = self.pick("work_geometry", "planes:W1")
        self.assertEqual(selected["geometry"]["name"], "W1")
        self.reject("body_face", self.face_top, "kind_disabled")


class F1SolidAndCanvasRows(RowHarness):
    def boxes(self):
        self.session.apply("box", {"origin": [0, 0, 0], "length": 10, "width": 10, "height": 10})
        a = self.session.dag.active_body_id
        self.session.apply("box", {"origin": [5, 0, 0], "length": 10, "width": 10, "height": 10, "new_body": True})
        return a, self.session.dag.active_body_id

    def test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_SOLID_MODIFY_COMBINE_JOIN_CUT_INTERSECT(self):
        expected = {"union": 1500.0, "difference": 500.0, "intersection": 500.0}
        for operation, volume in expected.items():
            for keep in (False, True):
                with self.subTest(operation=operation, keep_tools=keep):
                    self.setUp()
                    a, b = self.boxes()
                    self.session.apply("combine", {"operation": operation, "target_body_id": a,
                                                   "tool_body_ids": [b], "keep_tools": keep})
                    bodies = self.session.dag.bodies
                    self.assertAlmostEqual(bodies[a].volume(), volume, places=6)
                    self.assertEqual(sorted(bodies), sorted([a, b] if keep else [a]))
                    node = self.session.dag.to_list()[-1]
                    self.assertEqual((node["op"], node["params"]["operation"]), ("combine", operation))
                    for params in ({"operation": operation, "tool_body_ids": [b]},
                                   {"operation": operation, "target_body_id": a, "tool_body_ids": []},
                                   {"operation": operation, "target_body_id": a}):
                        self.assert_rejected_unchanged(lambda: self.session.apply("combine", params))

    def test_CMD_CV_INSERT_CANVAS(self):
        geometry = (len(self.session.dag.bodies), self.signature()["bodies"])
        result = self.session.insert_canvas(image_png(), scale_mm_per_px=0.1)
        canvas = result["canvases"][0]
        self.assertEqual((canvas["width_px"], canvas["height_px"]), (1000, 500))
        self.assertEqual(canvas["width_px"] / canvas["height_px"], 2)
        self.assertEqual(canvas["origin"], [0, 0, 0])
        self.assertEqual(canvas["plane"]["origin"][2], 0)
        self.assertEqual([abs(v) for v in canvas["plane"]["normal"]], [0, 0, 1])
        self.assertEqual(canvas["width_px"] * canvas["scale_mm_per_px"], 100)
        self.assertEqual((len(self.session.dag.bodies), self.signature()["bodies"]), geometry)
        self.assert_rejected_unchanged(lambda: self.session.insert_canvas(b"", scale_mm_per_px=0.1))
        self.session.apply("cylinder", {"origin": [0, 0, 0], "radius": 5, "height": 10, "new_body": True})
        body = self.session.dag.active_body_id
        side = next(f["id"] for f in self.session.payload()["face_frames"] if 0 < f["centroid"][2] < 10)
        self.assertIn("planar", self.assert_rejected_unchanged(lambda: self.session.insert_canvas(
            image_png(), attachment={"kind": "face", "body_id": body, "face_id": side})))

    def test_CMD_CV_CALIBRATE_CANVAS(self):
        result = self.session.insert_canvas(image_png(), scale_mm_per_px=0.1)
        cid = result["canvases"][0]["id"]
        bodies = self.signature()["bodies"]
        result = self.session.calibrate_canvas(cid, [100, 100], [500, 100], 20)
        canvas = next(c for c in result["canvases"] if c["id"] == cid)
        self.assertAlmostEqual(canvas["scale_mm_per_px"], 0.05, places=12)
        self.assertAlmostEqual(400 * canvas["scale_mm_per_px"], 20, places=12)
        self.assertEqual(self.signature()["bodies"], bodies)
        self.assertIn("distinct", self.assert_rejected_unchanged(
            lambda: self.session.calibrate_canvas(cid, [100, 100], [100, 100], 20)))


FX_SELECTION_FILE = HERE / "fixtures" / "fx-selection-v1.cadworkbench.json"
FX_SELECTION_SHA256 = "d09ff4fa8e5781c7a88136535c24f12a301cacd0a142dc6406ce03d2f3b67599"


class FXSelectionDocument(unittest.TestCase):
    """The committed FX-SELECTION file is the product's Save bytes for build_fixture('FX-SELECTION')."""

    def test_FX_SELECTION_committed_file_opens_equal_to_build_fixture(self):
        from selection_fixture import build_fixture
        from viewer import _parse_document_bytes
        import selection_filters as filters
        raw = FX_SELECTION_FILE.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), FX_SELECTION_SHA256)
        with tempfile.TemporaryDirectory() as tmp:
            built = build_fixture("FX-SELECTION", Path(tmp) / "built.cadworkbench.json")
            self.assertEqual(built.save_document_to_backup(), raw, "Save of build_fixture differs from the committed file")
            opened = Session(document_backup_path=Path(tmp) / "opened.cadworkbench.json")
            opened.load_document(_parse_document_bytes(raw))
            keys = ("geometry", "topology", "parameters", "hierarchy", "selection", "document")
            built_sig, opened_sig = built.document_signature(), opened.document_signature()
            self.assertEqual({k: opened_sig[k] for k in keys}, {k: built_sig[k] for k in keys})
            self.assertEqual(opened.document_name, "FX-SELECTION")
            self.assertEqual(filters._catalog(opened), filters._catalog(built))
            self.assertEqual(opened.save_document_to_backup(), raw, "Save after Open differs from the committed file")


def bezier_point(controls, t):
    pts = [list(p) for p in controls]
    while len(pts) > 1:
        pts = [[(1 - t) * a[k] + t * b[k] for k in (0, 1)] for a, b in zip(pts, pts[1:])]
    return pts[0]


def shoelace(loop) -> float:
    return abs(sum(a[0] * b[1] - a[1] * b[0] for a, b in zip(loop, loop[1:] + loop[:1]))) / 2


def bezier_end_differential(controls, at_start: bool):
    """Unit tangent and curvature vector of a Bezier at t=0 or t=1 (parametrisation-independent)."""
    n = len(controls) - 1
    p = controls if at_start else controls[::-1]
    d1 = [n * (p[1][k] - p[0][k]) for k in (0, 1)]
    d2 = [n * (n - 1) * (p[2][k] - 2 * p[1][k] + p[0][k]) for k in (0, 1)]
    if not at_start:
        d1 = [-v for v in d1]
    speed = math.hypot(*d1)
    tangent = (d1[0] / speed, d1[1] / speed)
    kappa = (d1[0] * d2[1] - d1[1] * d2[0]) / speed ** 3
    return p[0], tangent, (-tangent[1] * kappa, tangent[0] * kappa), speed


class F1LedgerSketchToolRows(RowHarness):
    """F1-017..F1-028 ledger recipes with exact fixtures, analytic/OCCT oracles and native-byte-invariant invalid cases."""

    SEED = {"seed": (-100, -100)}  # far from every recipe so new points never merge with it

    def blank(self) -> dict:
        return self.sketch(dict(self.SEED))

    def tool(self, action: str, **data) -> tuple[dict, dict]:
        before = self.current()
        after = self.act(action, **data)
        added = {key: {k: v for k, v in (after.get(key) or {}).items() if k not in (before.get(key) or {})}
                 for key in ("points", "lines", "circles", "arcs", "splines", "ellipses", "conics", "texts")}
        return after, added

    def reject_tool(self, action: str, pattern: str, **data) -> str:
        message = self.assert_rejected_unchanged(lambda: self.session.sketch_action(action, data))
        self.assertRegex(message, pattern)
        return message

    def samples(self, collection: str, eid: str) -> list:
        return self.session.payload()["sketch"][collection][eid]["samples_uv"]

    def pt(self, sk, pid):
        return sk["points"][pid]

    def assertPoint(self, actual, expected, tol=TOL):
        self.assertLessEqual(math.dist(actual, expected), tol, f"{actual} != {expected}")

    def assertPointSet(self, actual, expected, tol=TOL):
        self.assertEqual(len(actual), len(expected), actual)
        for e in expected:
            self.assertLessEqual(min(math.dist(a, e) for a in actual), tol, f"{e} missing from {actual}")

    def line_xy(self, sk, lid):
        return [sk["points"][q] for q in skmod.line_points(sk["lines"][lid])]

    def corner(self):
        return self.sketch({"A": (0, 0), "B": (10, 0), "C": (10, 10)}, {"H": ["A", "B"], "V": ["B", "C"]})

    def triangle(self):
        return self.sketch({"A": (0, 0), "B": (2, 0), "C": (0, 1)}, {"L1": ["A", "B"], "L2": ["B", "C"], "L3": ["C", "A"]})

    # F1-017
    def test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_SOLIDS_FROM_SKETCHES_REVOLVE(self):
        from OCP.Bnd import Bnd_Box
        from OCP.BRepBndLib import BRepBndLib
        from OCP.BRepGProp import BRepGProp
        from OCP.GProp import GProp_GProps
        self.session.dag.load_definitions([])
        self.assertIs(self.session.apply("revolve", {"inner": 10, "outer": 20, "height": 10}).get("ok", True), True)
        shape = self.session.dag.bodies[self.session.dag.active_body_id].raw
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape, props)
        self.assertAlmostEqual(props.Mass(), math.pi * (20 ** 2 - 10 ** 2) * 10, delta=1e-6 * 3000 * math.pi)
        box = Bnd_Box()
        BRepBndLib.AddOptimal_s(shape, box, False, False)
        lo, hi = box.CornerMin(), box.CornerMax()
        self.assertPoint([lo.X(), lo.Y(), lo.Z()], [-20, -20, 0], 1e-6)
        self.assertPoint([hi.X(), hi.Y(), hi.Z()], [20, 20, 10], 1e-6)
        # Invalid: the XZ profile x in [-5, 20] crosses the +Z revolve axis.
        message = self.assert_rejected_unchanged(lambda: self.session.apply("revolve", {"inner": -5, "outer": 20, "height": 10}))
        self.assertRegex(message, "inner|axis")

    # F1-018
    def test_CMD_SK_CONTROL_POINT_SPLINE(self):
        controls = [[0, 0], [3, 6], [7, 6], [10, 0]]
        self.blank()
        sk, added = self.tool("spline_control", points=controls)
        (sid, row), = added["splines"].items()
        self.assertEqual(row["kind"], "control")
        self.assertEqual([sk["points"][p] for p in row["points"]], [[float(x), float(y)] for x, y in controls])
        samples = self.samples("splines", sid)
        for i, s in enumerate(samples):
            self.assertPoint(s, bezier_point(controls, i / (len(samples) - 1)), 1e-9)
        self.assertPoint(samples[0], (0, 0))
        self.assertPoint(samples[-1], (10, 0))
        _, t0, _, _ = bezier_end_differential(controls, True)
        _, t1, _, _ = bezier_end_differential(controls, False)
        self.assertPoint(t0, (3 / math.hypot(3, 6), 6 / math.hypot(3, 6)))
        self.assertPoint(t1, (3 / math.hypot(3, 6), -6 / math.hypot(3, 6)))
        self.reject_tool("spline_control", "end tangent is zero", points=[[0, 0], [0, 0], [7, 6], [10, 0]])

    def test_CMD_SK_FIT_POINT_SPLINE(self):
        fits = [[0, 0], [5, 5], [10, 0]]
        self.blank()
        sk, added = self.tool("spline_fit", points=fits)
        (sid, row), = added["splines"].items()
        self.assertEqual(row["kind"], "fit")
        samples = self.samples("splines", sid)
        for f in fits:
            self.assertLessEqual(min(math.dist(s, f) for s in samples), 1e-6, f)
        self.assertPoint(samples[0], fits[0])
        self.assertPoint(samples[-1], fits[-1])
        self.reject_tool("spline_fit", "points", points=[])

    # F1-019
    def test_CMD_SK_SKETCH_CIRCULAR_PATTERN(self):
        self.blank()
        _, added = self.tool("circle_center_diameter", center=[10, 0], diameter=2)
        (cid, _), = added["circles"].items()
        sk, added = self.tool("pattern_circular", ids=[cid], center=[0, 0], count=4)
        circles = {**{cid: sk["circles"][cid]}, **added["circles"]}
        self.assertEqual(len(circles), 4)
        self.assertPointSet([sk["points"][c["center"]] for c in circles.values()], [(10, 0), (0, 10), (-10, 0), (0, -10)])
        for c in circles.values():
            self.assertAlmostEqual(c["r"], 1, delta=TOL)
        self.reject_tool("pattern_circular", "pattern radius must be nonzero", ids=[cid], center=[10, 0], count=4)

    def test_CMD_SK_SKETCH_MIRROR(self):
        self.blank()
        _, added = self.tool("line", a=[2, 1], b=[6, 1])
        (src, _), = added["lines"].items()
        _, added = self.tool("centerline", a=[0, -5], b=[0, 5])
        (axis, _), = added["lines"].items()
        sk, added = self.tool("mirror", ids=[src], axis=axis)
        (mirrored, _), = added["lines"].items()
        self.assertPointSet(self.line_xy(sk, mirrored), [(-2, 1), (-6, 1)])
        self.assertPointSet(self.line_xy(sk, src), [(2, 1), (6, 1)])
        # Invalid: a zero-length mirror axis, both as the axis itself and as a mirror reference.
        self.reject_tool("centerline", "coincide", a=[0, 3], b=[0, 3])
        _, added = self.tool("sketch_point", p=[0, 3])
        (zero_axis, _), = added["points"].items()
        self.reject_tool("mirror", "mirror axis must be a line of non-zero length", ids=[src], axis=zero_axis)

    def test_CMD_SK_SKETCH_RECTANGULAR_PATTERN(self):
        self.blank()
        _, added = self.tool("circle_center_diameter", center=[0, 0], diameter=2)
        (cid, _), = added["circles"].items()
        sk, added = self.tool("pattern_rectangular", ids=[cid], nx=3, ny=1, dx=5, dy=0)
        circles = {**{cid: sk["circles"][cid]}, **added["circles"]}
        self.assertPointSet([sk["points"][c["center"]] for c in circles.values()], [(0, 0), (5, 0), (10, 0)])
        for c in circles.values():
            self.assertAlmostEqual(c["r"], 1, delta=TOL)
        # The ledger names no invalid recipe; zero spacing would stack coincident copies.
        self.reject_tool("pattern_rectangular", "spacing must be nonzero", ids=[cid], nx=3, ny=1, dx=0, dy=0)

    # F1-020
    def test_CMD_SK_SKETCH_CREATE_MODIFY_ELLIPSE(self):
        self.blank()
        sk, added = self.tool("ellipse", center=[0, 0], major=[10, 0], minor=[0, 5])
        (eid, row), = added["ellipses"].items()
        a = math.dist(sk["points"][row["center"]], sk["points"][row["major"]])
        b = a * row["minor_ratio"]
        self.assertAlmostEqual(a, 10, delta=TOL)
        self.assertAlmostEqual(b, 5, delta=TOL)
        samples = self.samples("ellipses", eid)
        for x, y in samples:
            self.assertAlmostEqual((x / 10) ** 2 + (y / 5) ** 2, 1, delta=1e-9)
        self.assertAlmostEqual(math.pi * a * b, 50 * math.pi, delta=TOL)
        self.assertAlmostEqual(shoelace(samples), 50 * math.pi, delta=50 * math.pi * 1e-3)
        self.reject_tool("ellipse", "minor radius", center=[0, 0], major=[10, 0], minor=[0, 0])

    def test_CMD_SK_SKETCH_CREATE_MODIFY_SKETCH_POINT(self):
        self.blank()
        sk, added = self.tool("sketch_point", p=[3, 4])
        self.assertEqual(list(added["points"].values()), [[3.0, 4.0]])
        self.assertFalse(any(added[k] for k in added if k != "points"), added)
        self.reject_tool("sketch_point", "must be number", p=[float("nan"), 4])

    # F1-021
    def rectangle_oracle(self, added, corners, edges):
        self.assertEqual(len(added["lines"]), 4)
        sk = self.current()
        loop, lid = [], next(iter(added["lines"]))
        for _ in range(4):
            a, b = skmod.line_points(sk["lines"][lid])
            loop.append(sk["points"][a])
            lid = next(k for k, v in added["lines"].items() if skmod.line_points(v)[0] == b)
        self.assertEqual(skmod.line_points(sk["lines"][lid])[0], skmod.line_points(sk["lines"][next(iter(added["lines"]))])[0])
        self.assertPointSet(loop, corners)
        self.assertEqual(sorted(round(math.dist(*self.line_xy(sk, l)), 9) for l in added["lines"]), sorted(edges))
        self.assertAlmostEqual(shoelace(loop), 200, delta=TOL)

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_RECTANGLE_2_POINT_RECTANGLE(self):
        self.blank()
        _, added = self.tool("rectangle_two_point", a=[0, 0], b=[20, 10])
        self.rectangle_oracle(added, [(0, 0), (20, 0), (20, 10), (0, 10)], [10, 10, 20, 20])
        self.reject_tool("rectangle_two_point", "finite and positive", a=[0, 0], b=[0, 0])

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_RECTANGLE_3_POINT_RECTANGLE(self):
        self.blank()
        _, added = self.tool("rectangle_three_point", a=[0, 0], b=[20, 0], third=[20, 10])
        self.rectangle_oracle(added, [(0, 0), (20, 0), (20, 10), (0, 10)], [10, 10, 20, 20])
        self.reject_tool("rectangle_three_point", "height must be finite and positive", a=[0, 0], b=[20, 0], third=[30, 0])

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_RECTANGLE_CENTER_RECTANGLE(self):
        self.blank()
        _, added = self.tool("rectangle_center", center=[5, 5], corner=[15, 10])
        self.rectangle_oracle(added, [(-5, 0), (15, 0), (15, 10), (-5, 10)], [10, 10, 20, 20])
        self.reject_tool("rectangle_center", "finite and positive", center=[5, 5], corner=[5, 5])

    # F1-022 Curvature: curvature-vector half of the FX-G2-CURVATURE oracle (the rest is
    # F1ConstraintRows.test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_CONSTRAINTS_CURVATURE).
    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_CONSTRAINTS_CURVATURE_VECTOR(self):
        bezier = lambda ids: {"points": ids, "closed": False, "kind": "bezier"}
        self.sketch({"a0": (0, 0), "a1": (3, 0), "a2": (6, 1), "a3": (9, 3),
                     "b0": (9, 3), "b1": (12, 5), "b2": (16, 5), "b3": (20, 4)},
                    splines={"S1": bezier(["a0", "a1", "a2", "a3"]), "S2": bezier(["b0", "b1", "b2", "b3"])})
        g1 = self.constrain("coincident", a="a3", b="b0")
        # Negative control: the G1-but-not-G2 join before the Curvature constraint fails the same G2 check.
        pa, ta, ka, _ = bezier_end_differential([g1["points"][q] for q in g1["splines"]["S1"]["points"]], False)
        pb, tb, kb, _ = bezier_end_differential([g1["points"][q] for q in g1["splines"]["S2"]["points"]], True)
        self.assertLessEqual(math.dist(pa, pb), 1e-6)
        self.assertLessEqual(abs(math.atan2(ta[0] * tb[1] - ta[1] * tb[0], ta[0] * tb[0] + ta[1] * tb[1])), 1e-4)
        self.assertGreater(math.dist(ka, kb), 1e-5)
        sk = self.constrain("curvature", a="S1", b="S2", endpoint="end", other_endpoint="start")
        ctrl = lambda sid: [sk["points"][q] for q in sk["splines"][sid]["points"]]
        pa, ta, ka, _ = bezier_end_differential(ctrl("S1"), False)
        pb, tb, kb, _ = bezier_end_differential(ctrl("S2"), True)
        self.assertLessEqual(math.dist(pa, pb), 1e-6)
        self.assertLessEqual(abs(math.atan2(ta[0] * tb[1] - ta[1] * tb[0], ta[0] * tb[0] + ta[1] * tb[1])), 1e-4)
        self.assertLessEqual(math.dist(ka, kb), 1e-5)
        for sid in ("S1", "S2"):  # the returned control points are the geometry the payload renders
            samples = self.samples("splines", sid)
            for i, s in enumerate(samples):
                self.assertPoint(s, bezier_point(ctrl(sid), i / (len(samples) - 1)), 1e-9)

    # F1-024
    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_BLEND_CURVE(self):
        self.sketch({"A": (0, 0), "B": (10, 0), "C": (20, 0), "D": (30, 0)}, {"L1": ["A", "B"], "L2": ["C", "D"]})
        sk, added = self.tool("blend_curve", first="L1", second="L2", first_endpoint="end", second_endpoint="start")
        (sid, row), = added["splines"].items()
        controls = [sk["points"][q] for q in row["points"]]
        samples = self.samples("splines", sid)
        for i, s in enumerate(samples):
            self.assertPoint(s, bezier_point(controls, i / (len(samples) - 1)), 1e-9)
        self.assertEqual((min(s[0] for s in samples), max(s[0] for s in samples)), (10.0, 20.0))
        p0, t0, k0, v0 = bezier_end_differential(controls, True)
        p1, t1, k1, v1 = bezier_end_differential(controls, False)
        line_t, line_k = (1.0, 0.0), (0.0, 0.0)  # both source lines: direction +X, zero curvature
        for p, t, k, v, joint in ((p0, t0, k0, v0, (10, 0)), (p1, t1, k1, v1, (20, 0))):
            self.assertLessEqual(math.dist(p, joint), 1e-6)
            self.assertGreater(v, 0)
            self.assertLessEqual(abs(math.atan2(t[0] * line_t[1] - t[1] * line_t[0], t[0] * line_t[0] + t[1] * line_t[1])), 1e-4)
            self.assertLessEqual(math.dist(k, line_k), 1e-5)
        # Invalid: L2 is deleted through the sketch delete action, then the blend still references it.
        self.sketch({"A": (0, 0), "B": (10, 0), "C": (20, 0), "D": (30, 0)}, {"L1": ["A", "B"], "L2": ["C", "D"]})
        self.act("delete_entities", ids=["L2"])
        self.assertNotIn("L2", self.current()["lines"])
        self.reject_tool("blend_curve", "unsupported curve L2", first="L1", second="L2", first_endpoint="end", second_endpoint="start")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_BREAK(self):
        self.sketch({"A": (0, 0), "B": (10, 0)}, {"L": ["A", "B"]})
        sk, added = self.tool("break_curve", entity_id="L", at=[4, 0])
        self.assertNotIn("L", sk["lines"])
        pieces = sorted(added["lines"], key=lambda l: math.dist(*self.line_xy(sk, l)))
        self.assertEqual(len(pieces), 2)
        lengths = [math.dist(*self.line_xy(sk, l)) for l in pieces]
        self.assertAlmostEqual(lengths[0], 4, delta=TOL)
        self.assertAlmostEqual(lengths[1], 6, delta=TOL)
        self.assertAlmostEqual(sum(lengths), 10, delta=TOL)
        shared = set(skmod.line_points(sk["lines"][pieces[0]])) & set(skmod.line_points(sk["lines"][pieces[1]]))
        self.assertEqual(len(shared), 1)
        self.assertPoint(sk["points"][shared.pop()], (4, 0))
        self.reject_tool("break_curve", "not on the curve", entity_id=pieces[1], at=[7, 3])

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_CHANGE_PARAMETERS(self):
        row = lambda expression, unit="mm": {"name": "p", "type": "number", "unit": unit, "expression": expression}
        self.session.parameters_action("replace", {"rows": [row("10")]})
        self.session.apply("box", {"origin": [40, 0, 0], "length": 10, "width": 10, "height": 10})  # unlinked node
        sk = skmod.empty_sketch(self.session.dag.plane)
        sk["points"].update({"A": [0.0, 0.0], "B": [10.0, 0.0], "C": [0.0, 5.0], "D": [5.0, 5.0], "E": [0.0, 9.0], "F": [3.0, 9.0]})
        sk["lines"].update({"L": ["A", "B"], "M": ["C", "D"], "N": ["E", "F"]})
        for kind, a in (("fix", "A"), ("fix", "C"), ("fix", "E"), ("horizontal", "L"), ("horizontal", "M"), ("horizontal", "N")):
            skmod.add_constraint(sk, kind, a=a)
        skmod.add_constraint(sk, "distance", a="L", value=10.0, id="DL")
        skmod.add_constraint(sk, "distance", a="M", value=5.0, id="DM")
        skmod.add_constraint(sk, "distance", a="N", value=3.0, id="DN")  # not linked to p
        for c in sk["constraints"]:
            c.update({"DL": {"expression": "p"}, "DM": {"expression": "p / 2"}}.get(c.get("id"), {}))
        self.session.apply("sketch", sk)
        dag = self.session.dag
        box_node = next(n for n in dag.order if dag.nodes[n].op == "box")
        sketch_node = next(n for n in dag.order if dag.nodes[n].op == "sketch")
        box_before = self.occt_box_readback()
        counters = dict(dag.node_evaluations)
        # Record every parameter expression the rebuild evaluates (the evaluation set).
        import viewer
        sketch_module = viewer._hist._sketch
        evaluate, evaluated = sketch_module.evaluate_expression, []
        def recording(sk_arg, expression, *args, **kwargs):
            if isinstance(expression, str) and not kwargs.get("_stack"):
                evaluated.append(expression.strip())
            return evaluate(sk_arg, expression, *args, **kwargs)
        sketch_module.evaluate_expression = recording
        try:
            result = self.session.parameters_action("replace", {"rows": [row("12")]})
        finally:
            sketch_module.evaluate_expression = evaluate
        self.assertIs(result.get("ok", True), True, result)
        sk = self.current()
        self.assertAlmostEqual(math.dist(*self.line_xy(sk, "L")), 12, delta=TOL)
        self.assertAlmostEqual(math.dist(*self.line_xy(sk, "M")), 6, delta=TOL)
        self.assertAlmostEqual(math.dist(*self.line_xy(sk, "N")), 3, delta=TOL)
        # Only the linked expressions DL = p and DM = p / 2 were evaluated against p; DN = 3 and the unlinked
        # box carry no expression, and the box's OCCT geometry is unchanged.
        self.assertEqual(set(evaluated) - {"10", "12"}, {"p", "p / 2"})
        self.assertNotIn("expression", next(c for c in sk["constraints"] if c.get("id") == "DN"))
        self.assertFalse([v for v in self.session.dag.nodes[box_node].params.values() if isinstance(v, str) and "p" in v.split()])
        self.assertEqual(self.occt_box_readback(), box_before)
        # Dependency-limited recompute: the linked sketch node re-executes, the unlinked box node is reused.
        self.assertIn(sketch_node, dag.recomputed)
        self.assertNotIn(box_node, dag.recomputed)
        self.assertEqual(dag.node_evaluations[sketch_node], counters[sketch_node] + 1)
        self.assertEqual(dag.node_evaluations[box_node], counters[box_node])
        # The incremental result is identical to a full rebuild: document digest, saved bytes, native solid bytes.
        def evidence():
            self.session.save_document_to_backup()
            return (_document_content_digest(self.session.save_document()), self.saved_hash(),
                    {bid: hashlib.sha256(dag.safe.encode_native_solid(b)).hexdigest() for bid, b in dag.bodies.items()},
                    self.occt_box_readback(), json.dumps(self.current(), sort_keys=True, default=str))
        incremental = evidence()
        dag.incremental_rebuild = False
        try:
            dag.rebuild()
            self.assertIn(box_node, dag.recomputed)
            full = evidence()
        finally:
            dag.incremental_rebuild = True
        self.assertEqual(incremental, full)
        # Invalid: p becomes an angle, which the linked length expressions cannot consume.
        message = self.assert_rejected_unchanged(lambda: self.session.parameters_action("replace", {"rows": [row("12", "deg")]}))
        self.assertRegex(message, "incompatible units")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_CHANGE_PARAMETERS_MEMO_INVALIDATION(self):
        """The rebuild memo re-executes a node when its resolved inputs or upstream geometry change."""
        row = lambda expression: {"rows": [{"name": "p", "type": "number", "unit": "mm", "expression": expression}]}
        s, dag = self.session, self.session.dag
        s.parameters_action("replace", row("10"))
        s.apply("box", {"origin": [0, 0, 0], "length": "p", "width": 10, "height": 10})
        s.apply("translate", {"offset": [5, 0, 0]})
        box, move = (next(n for n in dag.order if dag.nodes[n].op == op) for op in ("box", "translate"))

        def step(action, recomputed, reused, volume, bbox):
            counters = dict(dag.node_evaluations)
            result = action()
            self.assertIs(result.get("ok", True), True, result)
            for nid in recomputed:
                self.assertIn(nid, dag.recomputed)
                self.assertEqual(dag.node_evaluations[nid], counters[nid] + 1)
            for nid in reused:
                self.assertNotIn(nid, dag.recomputed)
                self.assertEqual(dag.node_evaluations[nid], counters[nid])
            measured_volume, measured_bbox = self.occt_box_readback()
            self.assertAlmostEqual(measured_volume, volume, delta=1e-6)
            for got, want in zip(measured_bbox, bbox):
                self.assertAlmostEqual(got, want, delta=1e-6)
            self.assert_incremental_matches_full()

        # Resolved input change: p drives the box length, so the box and its downstream translate re-execute.
        step(lambda: s.parameters_action("replace", row("12")), [box, move], [], 1200, [5, 0, 0, 17, 10, 10])
        # Unchanged inputs: the box is served from the memo; the translate consumes an upstream body and re-executes.
        step(lambda: s.parameters_action("replace", row("12")), [move], [box], 1200, [5, 0, 0, 17, 10, 10])
        # Direct edit of the box parameters: the memo entry is stale and the box re-executes.
        step(lambda: s.edit(box, {"width": 20}), [box, move], [], 2400, [5, 0, 0, 17, 20, 10])
        # Upstream geometry: a node fed by an existing body never gets a memo key, so it cannot be served stale.
        self.assertIsNone(dag._node_memo_key(dag.nodes[box], {}, next(iter(dag.bodies.values()))))

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_CHANGE_PARAMETERS_TEST_HOOKS_GATED(self):
        """/__f1/recompute answers only with the explicit test flag, and the shipped handler never routes it."""
        import threading
        import urllib.error
        import urllib.request
        import smoke_f1_ui_server as hooks
        import viewer

        def post(handler, flag):
            env = {k: v for k, v in os.environ.items() if k != hooks.TEST_HOOKS_ENV}
            if flag:
                env[hooks.TEST_HOOKS_ENV] = "1"
            with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(viewer, "SESSION", self.session):
                server = viewer.ThreadingHTTPServer(("127.0.0.1", 0), handler)
                threading.Thread(target=server.serve_forever, daemon=True).start()
                try:
                    request = urllib.request.Request(
                        f"http://127.0.0.1:{server.server_port}/__f1/recompute", data=b"{}",
                        headers={"Content-Type": "application/json"}, method="POST")
                    try:
                        with urllib.request.urlopen(request, timeout=30) as response:
                            return response.status, json.loads(response.read())
                    except urllib.error.HTTPError as error:
                        return error.code, None
                finally:
                    server.shutdown()
                    server.server_close()

        self.assertEqual(post(hooks.Handler, False), (404, None))
        self.assertEqual(post(viewer.Handler, True)[0], 404)
        status, body = post(hooks.Handler, True)
        self.assertEqual(status, 200)
        self.assertEqual(set(body), {"recomputed", "evaluations", "ops"})
        packaging = HERE.parent.parent / "packaging" / "macos"
        for shipped in ("backend.py", "ModelingBackend.spec", "ModelingToolLauncher.swift", "build.sh", "Info.plist"):
            self.assertNotIn(hooks.TEST_HOOKS_ENV, (packaging / shipped).read_text())

    ZERO_LENGTH_OPS = {
        "mirror": ("mirror", {"params": {"entities": ["S"], "axis_ref": "ZX"}}, "mirror axis must be a line of non-zero length"),
        "symmetry": ("constrain", {"kind": "symmetry", "a": "P", "b": "Q", "line": "ZX"}, "line 'ZX' is degenerate"),
        "text": ("text_on_path", {"text": "AB", "path": "ZX", "height": 1}, "path length must be finite and positive"),
    }

    def http_post(self, path: str, body: dict) -> dict:
        import threading
        import urllib.error
        import urllib.request
        import viewer

        with mock.patch.object(viewer, "SESSION", self.session):
            server = viewer.ThreadingHTTPServer(("127.0.0.1", 0), viewer.Handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                request = urllib.request.Request(
                    f"http://127.0.0.1:{server.server_port}{path}", data=json.dumps(body).encode(),
                    headers={"Content-Type": "application/json"}, method="POST")
                try:
                    with urllib.request.urlopen(request, timeout=60) as response:
                        return {"status": response.status, **json.loads(response.read())}
                except urllib.error.HTTPError as error:
                    return {"status": error.code, "ok": False, **json.loads(error.read())}
            finally:
                server.shutdown()
                server.server_close()

    def assert_zero_length_entry_points(self, op: str):
        """Every route to a zero-length line/axis/path is rejected with the document and saved bytes unchanged."""
        import viewer

        action, data, function_error = self.ZERO_LENGTH_OPS[op]
        points = {"P": (-4, 3), "Q": (6, 3), "S0": (2, 1), "S1": (6, 1), "Z0": (1, 0), "Z1": (1, 5)}
        lines = {"S": ["S0", "S1"], "ZX": ["Z0", "Z1"]}
        # Function level: the real Mirror / Symmetry / Text-on-Path code with an in-memory zero-length entity.
        zero = skmod.empty_sketch()
        zero["points"].update({k: [float(x), float(y)] for k, (x, y) in points.items()})
        zero["lines"].update(copy.deepcopy(lines))
        zero["points"]["Z1"] = [1.0, 0.0]
        self.assertEqual(math.dist(*(zero["points"][pid] for pid in zero["lines"]["ZX"])), 0.0)
        before = copy.deepcopy(zero)
        tools = skmod._tools()
        call = {"mirror": lambda: tools.mirror(zero, ["S"], "ZX"),
                "symmetry": lambda: skmod.add_constraint(zero, "symmetry", a="P", b="Q", line="ZX"),
                "text": lambda: tools.text_on_path(zero, "AB", "ZX", 1)}[op]
        with self.assertRaises(Exception) as caught:
            call()
        self.assertEqual((type(caught.exception).__name__, str(caught.exception)), ("SolverError", function_error))
        self.assertEqual(zero, before)
        # Valid fixture: the operation succeeds against the 5 mm axis/path.
        self.sketch(points, lines)
        self.act(action, **copy.deepcopy(data))
        stored = self.current()
        self.assertAlmostEqual(math.dist(*(stored["points"][pid] for pid in stored["lines"]["ZX"])), 5.0, delta=1e-9)
        self.assertTrue({"mirror": stored.get("patterns"), "text": stored.get("texts"),
                         "symmetry": [c for c in stored["constraints"] if c.get("kind") == "symmetry"]}[op])
        document = self.session.save_document()

        def collapse(history):
            history = copy.deepcopy(history)
            for node in history:
                if node["op"] == "sketch":
                    node["params"]["points"]["Z1"] = list(node["params"]["points"]["Z0"])
            return history

        def seal(doc):
            doc["integrity"]["digest"] = viewer._document_content_digest(doc)
            return doc

        crafted = seal({**copy.deepcopy(document), "history": collapse(document["history"])})
        sketch_node = next(n for n in crafted["history"] if n["op"] == "sketch")["params"]
        self.assertEqual(sketch_node["points"]["Z0"], sketch_node["points"]["Z1"])
        degenerate = "line 'ZX' is degenerate"
        collapsed = "line 'ZX' would collapse to zero length"
        # (a) open a crafted native file (integrity digest valid) containing the zero-length entity.
        self.assertEqual(self.assert_rejected_unchanged(lambda: self.session.load_document(copy.deepcopy(crafted))), degenerate)
        # (b) create a zero-length line.
        self.assertRegex(self.assert_rejected_unchanged(
            lambda: self.session.sketch_action("line", {"a": [1, 0], "b": [1, 0]})), r"^line 'l\d+' is degenerate$")
        # (c) edit: a coincident constraint or a drag that collapses the existing axis/path.
        self.assertEqual(self.assert_rejected_unchanged(
            lambda: self.session.sketch_action("constrain", {"kind": "coincident", "a": "Z0", "b": "Z1"})), collapsed)
        z0 = self.current()["points"]["Z0"]
        self.assertEqual(self.assert_rejected_unchanged(
            lambda: self.session.sketch_action("drag", {"id": "Z1", "u": z0[0], "v": z0[1]})), collapsed)
        # (d) the HTTP API: open, line create and drag.
        for path, body, expected in (
            ("/api/document/open", {"document": crafted}, degenerate),
            ("/api/sketch", {"action": "line", "a": [1, 0], "b": [1, 0]}, None),
            ("/api/sketch", {"action": "drag", "id": "Z1", "u": z0[0], "v": z0[1]}, collapsed),
        ):
            response = {}
            message = self.assert_rejected_unchanged(lambda: response.update(self.http_post(path, body)) or response)
            self.assertEqual(response["status"], 400)
            if expected:
                self.assertEqual(message, expected)
            else:
                self.assertRegex(message, r"^line 'l\d+' is degenerate$")
        # (e) replay: undo/redo snapshots holding the zero-length entity are rebuilt and rejected.
        for stack, travel, route in (("undo", self.session.undo, "/api/session/undo"),
                                     ("redo", self.session.redo, "/api/session/redo")):
            replay = copy.deepcopy(document)
            replay["undo_redo"][stack].append(collapse(document["history"]))
            self.session.load_document(seal(replay))
            self.assertEqual(self.assert_rejected_unchanged(travel), degenerate)
            response = {}
            self.assertEqual(self.assert_rejected_unchanged(
                lambda: response.update(self.http_post(route, {})) or response), degenerate)
            self.assertEqual(response["status"], 400)

    def test_CMD_SK_SKETCH_MIRROR_ZERO_LENGTH_ENTRY_POINTS(self):
        self.assert_zero_length_entry_points("mirror")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_CONSTRAINTS_SYMMETRY_ZERO_LENGTH_ENTRY_POINTS(self):
        self.assert_zero_length_entry_points("symmetry")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_TEXT_TEXT_ON_PATH_ZERO_LENGTH_ENTRY_POINTS(self):
        self.assert_zero_length_entry_points("text")

    def memo_fixture(self):
        s, dag = self.session, self.session.dag
        s.parameters_action("replace", {"rows": [{"name": "p", "type": "number", "unit": "mm", "expression": "10"}]})
        s.apply("box", {"origin": [0, 0, 0], "length": "p", "width": 10, "height": 10})
        s.apply("cylinder", {"origin": [30, 0, 0], "radius": "p - 7", "height": 8, "new_body": True})
        prims = [n for n in dag.order if dag.nodes[n].op in ("box", "cylinder")]
        self.assertEqual([dag.nodes[n].op for n in prims], ["box", "cylinder"])
        dag.rebuild()
        # The first box stands alone and is memoised; the new-body cylinder replays against the active body, so it never is.
        self.assertIn(prims[0], dag._node_memo)
        self.assertNotIn(prims[1], dag._node_memo)
        return s, dag, prims

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_CHANGE_PARAMETERS_MEMO_DELETE(self):
        s, dag = self.session, self.session.dag
        box_params = {"origin": [0, 0, 0], "length": 10, "width": 10, "height": 10}
        s.apply("box", box_params)
        box = dag.order[-1]
        self.assertIn(box, dag._node_memo)
        self.assertGreater(dag.node_evaluations[box], 0)
        s.apply("delete_feature", {"feature_id": box})
        self.assertNotIn(box, dag.nodes)
        self.assertNotIn(box, dag._node_memo)
        self.assertNotIn(box, dag.node_evaluations)
        self.assertEqual(set(dag._node_memo) - set(dag.nodes), set())
        self.assert_incremental_matches_full()
        # The same box added again is a new node: it is evaluated, never served from the deleted node's entry.
        s.apply("box", box_params)
        again = dag.order[-1]
        self.assertNotEqual(again, box)
        self.assertIn(again, dag.recomputed)
        self.assertEqual(dag.node_evaluations[again], 1)
        self.assertEqual(set(dag._node_memo) - set(dag.nodes), set())
        self.assert_incremental_matches_full()

    def test_history_delete_cleans_counters_without_changing_rebuild_output(self):
        s, dag, (box, cylinder) = self.memo_fixture()
        memo, counters = dict(dag._node_memo), dict(dag.node_evaluations)
        with self.assertRaisesRegex(Exception, f"feature {box} has dependent"):
            dag.delete_feature(box)
        self.assertEqual(dag._node_memo, memo)
        self.assertEqual(dag.node_evaluations, counters)
        s.apply("delete_feature", {"feature_id": cylinder})
        self.assertNotIn(cylinder, dag._node_memo)
        self.assertNotIn(cylinder, dag.node_evaluations)
        self.assert_incremental_matches_full()
        memo, counters = dict(dag._node_memo), dict(dag.node_evaluations)
        with self.assertRaisesRegex(Exception, "unknown feature to delete"):
            dag.delete_feature(cylinder)
        self.assertEqual(dag._node_memo, memo)
        self.assertEqual(dag.node_evaluations, counters)

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_CHANGE_PARAMETERS_MEMO_RESET(self):
        s, dag, prims = self.memo_fixture()
        s.reset()
        self.assertEqual(set(dag._node_memo) - set(dag.nodes), set())
        self.assertEqual(set(dag.node_evaluations) - set(dag.nodes), set())
        self.assertEqual(set(dag.recomputed), set(dag.nodes) - {"parameters"} if "parameters" in dag.nodes else set(dag.nodes))
        for nid in prims:
            if nid in dag.nodes:
                self.assertEqual(dag.node_evaluations[nid], 1)
        self.assert_incremental_matches_full()

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_CHANGE_PARAMETERS_MEMO_REORDER(self):
        s, dag, (box, cylinder) = self.memo_fixture()
        counters = dict(dag.node_evaluations)
        # Moving the box after the cylinder makes it replay against an upstream body: its memo entry is dropped and it re-executes.
        dag.reorder_feature(box, dag.order.index(cylinder))
        self.assertEqual(dag.order[-2:], [cylinder, box])
        self.assertIn(box, dag.recomputed)
        self.assertEqual(dag.node_evaluations[box], counters[box] + 1)
        self.assertNotIn(box, dag._node_memo)
        self.assert_incremental_matches_full()
        # Moving it back makes it standalone again: it re-executes once and is memoised afresh.
        counters = dict(dag.node_evaluations)
        dag.reorder_feature(box, dag.order.index(cylinder))
        self.assertEqual(dag.order[-2:], [box, cylinder])
        self.assertEqual(dag.node_evaluations[box], counters[box] + 1)
        self.assertIn(box, dag._node_memo)
        self.assert_incremental_matches_full()
        with self.assertRaises(Exception) as caught:
            dag.reorder_feature(box, 99)
        self.assertEqual(str(caught.exception), "feature reorder index is out of range")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_CHANGE_PARAMETERS_MEMO_FAILED_REBUILD(self):
        s, dag, prims = self.memo_fixture()
        memo, counters, recomputed = dict(dag._node_memo), dict(dag.node_evaluations), list(dag.recomputed)
        history = sys.modules[type(dag).__module__]
        real_run_node = history.run_node

        def failing_cylinder(safe, node, *args, **kwargs):
            if node.op == "cylinder":
                raise history.HistoryReplayError("cylinder replay failed")
            return real_run_node(safe, node, *args, **kwargs)

        # HistoryDAG.edit box length 11: the box re-executes and rewrites its memo entry, then the cylinder replay fails mid-rebuild.
        # p = 7 (cylinder radius p - 7 = 0) is rejected by parameter validation before any memo write.
        cases = ((lambda: dag.edit(prims[0], {"length": 11}), "cylinder replay failed", 1, failing_cylinder),
                 (lambda: s.parameters_action("replace", {"rows": [{"name": "p", "type": "number", "unit": "mm", "expression": "7"}]}),
                  "invalid radius", 0, real_run_node))
        for action, error, writes, runner in cases:
            with mock.patch.object(history, "run_node", runner), \
                    mock.patch.object(dag.safe, "encode_native_solid", wraps=dag.safe.encode_native_solid) as memo_writes:
                self.assertEqual(self.assert_rejected_unchanged(action), error)
            self.assertGreaterEqual(memo_writes.call_count, writes)
            self.assertEqual(dag._node_memo, memo)
            self.assertEqual(dag.node_evaluations, counters)
            self.assertEqual(dag.recomputed, recomputed)
        self.assert_incremental_matches_full()

    def assert_incremental_matches_full(self):
        dag = self.session.dag

        def evidence():
            self.session.save_document_to_backup()
            return (_document_content_digest(self.session.save_document()), self.saved_hash(),
                    {bid: hashlib.sha256(dag.safe.encode_native_solid(b)).hexdigest() for bid, b in dag.bodies.items()},
                    json.dumps(self.current(), sort_keys=True, default=str))

        incremental = evidence()
        dag.incremental_rebuild = False
        try:
            dag.rebuild()
            full = evidence()
        finally:
            dag.incremental_rebuild = True
        self.assertEqual(incremental, full)

    def occt_box_readback(self):
        from OCP.Bnd import Bnd_Box
        from OCP.BRepBndLib import BRepBndLib
        from OCP.BRepGProp import BRepGProp
        from OCP.GProp import GProp_GProps
        shape = next(iter(self.session.dag.bodies.values())).raw
        props, box = GProp_GProps(), Bnd_Box()
        BRepGProp.VolumeProperties_s(shape, props)
        BRepBndLib.AddOptimal_s(shape, box, False, False)
        lo, hi = box.CornerMin(), box.CornerMax()
        return round(props.Mass(), 9), [round(v, 9) for v in (lo.X(), lo.Y(), lo.Z(), hi.X(), hi.Y(), hi.Z())]

    def chamfer_oracle(self, sk, added, trims, length):
        (cid, _), = added["lines"].items()
        ends = self.line_xy(sk, cid)
        self.assertPointSet(ends, trims)
        self.assertAlmostEqual(math.dist(*ends), length, delta=TOL)
        self.assertPointSet(self.line_xy(sk, "H"), [(0, 0), trims[0]])
        self.assertPointSet(self.line_xy(sk, "V"), [trims[1], (10, 10)])

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_DISTANCE_AND_ANGLE_CHAMFER(self):
        self.corner()
        sk, added = self.tool("chamfer_distance_angle", first="H", second="V", distance=2, angle=45)
        self.chamfer_oracle(sk, added, [(8, 0), (10, 2)], 2 * math.sqrt(2))
        self.corner()
        self.reject_tool("chamfer_distance_angle", "angle", first="H", second="V", distance=2, angle=0)

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_EQUAL_DISTANCE_CHAMFER(self):
        self.corner()
        sk, added = self.tool("chamfer_equal", first="H", second="V", distance=2)
        self.chamfer_oracle(sk, added, [(8, 0), (10, 2)], 2 * math.sqrt(2))
        self.corner()
        self.reject_tool("chamfer_equal", "exceeds line length", first="H", second="V", distance=11)

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_EXTEND(self):
        self.sketch({"A": (0, 0), "B": (5, 0), "C": (10, -5), "D": (10, 5)}, {"L": ["A", "B"], "X": ["C", "D"]})
        sk, _ = self.tool("extend", entity_id="L", endpoint="end")
        self.assertPoint(self.pt(sk, "A"), (0, 0))
        self.assertPoint(self.pt(sk, "B"), (10, 0))
        self.assertAlmostEqual(math.dist(*self.line_xy(sk, "L")), 10, delta=TOL)
        self.sketch({"A": (0, 0), "B": (5, 0)}, {"L": ["A", "B"]})
        self.reject_tool("extend", "no curve intersects", entity_id="L", endpoint="end")

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_FILLET(self):
        self.corner()
        sk, added = self.tool("fillet", first="H", second="V", radius=2)
        (aid, arc), = added["arcs"].items()
        center, start, end = (sk["points"][arc[k]] for k in ("center", "start", "end"))
        self.assertPoint(center, (8, 2))
        self.assertPointSet([start, end], [(8, 0), (10, 2)])
        for p, leg in ((start, (1, 0)), (end, (0, 1))):
            self.assertAlmostEqual(math.dist(center, p), 2, delta=TOL)
            self.assertAlmostEqual((p[0] - center[0]) * leg[0] + (p[1] - center[1]) * leg[1], 0, delta=TOL)  # tangency
        # The ledger's r=6 is geometrically valid at a 90 degree corner (trim 6 < 10 mm); r=11 is the over-long trim.
        self.corner()
        sk, added = self.tool("fillet", first="H", second="V", radius=6)
        (aid, arc), = added["arcs"].items()
        self.assertPoint(sk["points"][arc["center"]], (4, 6))
        self.corner()
        self.reject_tool("fillet", "exceeds line length", first="H", second="V", radius=11)

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_MOVE_COPY(self):
        ids = ["L1", "L2", "L3"]
        self.triangle()
        sk, added = self.tool("move_copy", ids=ids, translation=[5, 3])
        self.assertFalse(any(added.values()))
        self.assertEqual([self.pt(sk, p) for p in "ABC"], [[5.0, 3.0], [7.0, 3.0], [5.0, 4.0]])
        self.triangle()
        sk, added = self.tool("move_copy", ids=ids, translation=[5, 3], copy=True)
        self.assertEqual([self.pt(sk, p) for p in "ABC"], [[0.0, 0.0], [2.0, 0.0], [0.0, 1.0]])
        self.assertEqual(len(added["lines"]), 3)
        self.assertPointSet(list(added["points"].values()), [(5, 3), (7, 3), (5, 4)])
        self.reject_tool("move_copy", "translation must be number", ids=ids, translation=[float("inf"), 3])

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_OFFSET(self):
        square = {"A": (0, 0), "B": (10, 0), "C": (10, 10), "D": (0, 10)}
        lines = {"L1": ["A", "B"], "L2": ["B", "C"], "L3": ["C", "D"], "L4": ["D", "A"]}
        self.sketch(square, lines)
        # Product sign convention: positive offsets to the left of the counter-clockwise loop (inward); outward is -2.
        sk, added = self.tool("offset", ids=list(lines), distance=-2)
        loop = list(added["points"].values())
        self.assertPointSet(loop, [(-2, -2), (12, -2), (12, 12), (-2, 12)])
        for lid in added["lines"]:
            a, b = self.line_xy(sk, lid)
            mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            self.assertAlmostEqual(min(abs(mid[0] - 0), abs(mid[0] - 10), abs(mid[1] - 0), abs(mid[1] - 10)), 2, delta=TOL)
        self.assertAlmostEqual(shoelace([sk["points"][skmod.line_points(sk["lines"][l])[0]] for l in added["lines"]]), 196, delta=TOL)
        self.assertEqual([self.pt(sk, p) for p in "ABCD"], [[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0]])
        self.reject_tool("offset", "nonzero", ids=list(lines), distance=0)

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_SKETCH_SCALE(self):
        ids = ["L1", "L2", "L3"]
        self.triangle()
        sk, _ = self.tool("scale", ids=ids, center=[0, 0], factor=2)
        loop = [self.pt(sk, p) for p in "ABC"]
        self.assertEqual(loop, [[0.0, 0.0], [4.0, 0.0], [0.0, 2.0]])
        self.assertAlmostEqual(shoelace([(0, 0), (2, 0), (0, 1)]), 1, delta=TOL)
        self.assertAlmostEqual(shoelace(loop), 4, delta=TOL)
        self.reject_tool("scale", "scale factor must be finite and positive", ids=ids, center=[0, 0], factor=0)

    # F1-025
    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_TRIM(self):
        self.sketch({"H0": (0, 5), "H1": (10, 5), "V0": (5, 0), "V1": (5, 10), "I0": (20, 20), "I1": (30, 20)},
                    {"H": ["H0", "H1"], "V": ["V0", "V1"], "I": ["I0", "I1"]})
        sk, added = self.tool("trim", entity_id="H", pick=[2, 5])
        self.assertNotIn("H", sk["lines"])
        (piece, _), = added["lines"].items()
        self.assertPointSet(self.line_xy(sk, piece), [(5, 5), (10, 5)])
        self.assertEqual(self.line_xy(sk, "V"), [[5.0, 0.0], [5.0, 10.0]])
        self.reject_tool("trim", "no intersections", entity_id="I", pick=[25, 20])

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_MODIFICATION_TOOLS_TWO_DISTANCE_CHAMFER(self):
        self.corner()
        sk, added = self.tool("chamfer_two_distance", first="H", second="V", distance1=2, distance2=3)
        self.chamfer_oracle(sk, added, [(8, 0), (10, 3)], math.sqrt(13))
        self.corner()
        self.reject_tool("chamfer_two_distance", "exceeds line length", first="H", second="V", distance1=11, distance2=3)

    # F1-027
    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_TEXT_TEXT_IN_FRAME(self):
        self.blank()
        sk, added = self.tool("text_frame", text="A1", frame=[[0, 0], [20, 10]], height=4)
        (tid, row), = added["texts"].items()
        self.assertEqual((row["text"], row["mode"], row["height"]), ("A1", "frame", 4.0))
        self.assertNotIn("path", row)
        a, b = (sk["points"][p] for p in row["frame"])
        self.assertEqual((abs(b[0] - a[0]), abs(b[1] - a[1])), (20.0, 10.0))
        outline = [p for loop in self.session.payload()["sketch"]["texts"][tid]["outlines_uv"] for p in loop]
        self.assertTrue(all(-TOL <= x <= 20 + TOL and -TOL <= y <= 10 + TOL for x, y in outline))
        # The ledger names no invalid recipe; a zero-width frame cannot hold text.
        self.reject_tool("text_frame", "frame width must be finite and positive", text="A1", frame=[[0, 0], [0, 10]], height=4)

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SKETCH_TEXT_TEXT_ON_PATH(self):
        self.blank()
        sk, added = self.tool("arc_center_point", center=[0, 0], start=[10, 0], end_angle_point=[-10, 0])
        (aid, arc), = added["arcs"].items()
        self.assertPointSet([sk["points"][arc[k]] for k in ("start", "end")], [(10, 0), (-10, 0)])
        arc_samples = self.samples("arcs", aid)
        self.assertTrue(all(abs(math.hypot(*s) - 10) <= 1e-9 and s[1] >= -1e-9 for s in arc_samples))  # upper semicircle
        sk, added = self.tool("text_on_path", text="AB", path=aid, height=2)
        (tid, row), = added["texts"].items()
        self.assertEqual((row["text"], row["mode"], row["path"]), ("AB", "path", aid))
        frames = glyph_frames(self.session.payload()["sketch"]["texts"][tid])
        self.assertEqual([f["char"] for f in frames], ["A", "B"])
        self.assertPoint(frames[0]["origin"], (10, 0), 1e-9)  # the first glyph starts at the path start
        for f in frames:
            self.assertLessEqual(f["residual"], 1e-9)  # each outline is a rigid placement of its font glyph
            r = math.hypot(*f["origin"])
            # Baseline origin on the r=10 arc (256-sample path: chord sagitta 1.9e-4, chord angle 6.1e-3 rad).
            self.assertLessEqual(abs(r - 10), 1e-3)
            radial = [c / r for c in f["origin"]]
            self.assertAlmostEqual(math.hypot(*f["x"]), 1, delta=1e-9)
            self.assertLessEqual(abs(radial[0] * f["x"][0] + radial[1] * f["x"][1]), 1e-2)  # baseline is tangent
            self.assertGreater(-(radial[0] * f["y"][0] + radial[1] * f["y"][1]), 0.99)  # glyph up faces the centre
        _, added = self.tool("sketch_point", p=[0, -20])
        (zero, _), = added["points"].items()
        self.reject_tool("text_on_path", "text path must be a line, arc, or spline", text="AB", path=zero, height=2)

    # F1-028
    def arc_slot_oracle(self, sk, added):
        self.assertEqual(len(added["arcs"]), 4)
        rows = [(sk["points"][a["center"]], math.dist(sk["points"][a["center"]], sk["points"][a["start"]]), a) for a in added["arcs"].values()]
        main = sorted((r for r in rows if math.dist(r[0], (0, 0)) <= 1e-9), key=lambda r: r[1])
        caps = [r for r in rows if math.dist(r[0], (0, 0)) > 1e-9]
        self.assertEqual([round(r[1], 9) for r in main], [8.0, 12.0])
        self.assertPointSet([r[0] for r in caps], [(10, 0), (0, 10)])
        for c in caps:
            self.assertAlmostEqual(c[1], 2, delta=TOL)
            self.assertAlmostEqual(math.dist(c[0], (0, 0)), 10, delta=TOL)
        for _, r, a in main:
            s, e = sk["points"][a["start"]], sk["points"][a["end"]]
            sweep = abs(math.atan2(s[0] * e[1] - s[1] * e[0], s[0] * e[0] + s[1] * e[1]))
            self.assertAlmostEqual(sweep, math.pi / 2, delta=1e-9)

    def straight_slot_oracle(self, sk, added, caps, radius, bounds):
        self.assertEqual((len(added["lines"]), len(added["arcs"])), (2, 2))
        arcs = list(added["arcs"].values())
        self.assertPointSet([sk["points"][a["center"]] for a in arcs], caps)
        for a in arcs:
            self.assertAlmostEqual(math.dist(sk["points"][a["center"]], sk["points"][a["start"]]), radius, delta=TOL)
            self.assertAlmostEqual(math.dist(sk["points"][a["center"]], sk["points"][a["end"]]), radius, delta=TOL)
        xs = [p[0] for a in arcs for p in [sk["points"][a["center"]]] for p in [(p[0] - radius, 0), (p[0] + radius, 0)]]
        ys = [sk["points"][q][1] for l in added["lines"] for q in skmod.line_points(sk["lines"][l])]
        self.assertEqual(([min(xs), max(xs)], [min(ys), max(ys)]), bounds)

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SLOT_CENTER_POINT_ARC_SLOT(self):
        self.blank()
        sk, added = self.tool("slot_arc_center", center=[0, 0], start=[10, 0], end=[0, 10], width=4)
        self.arc_slot_oracle(sk, added)
        self.reject_tool("slot_arc_center", "finite and positive", center=[0, 0], start=[0, 0], end=[0, 10], width=4)

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SLOT_CENTER_POINT_SLOT(self):
        self.blank()
        sk, added = self.tool("slot_center_point", center=[0, 0], end_center=[10, 0], width=6)
        self.straight_slot_oracle(sk, added, [(-10, 0), (10, 0)], 3, ([-13.0, 13.0], [-3.0, 3.0]))
        self.reject_tool("slot_center_point", "finite and positive", center=[0, 0], end_center=[0, 0], width=0)

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SLOT_CENTER_TO_CENTER_SLOT(self):
        self.blank()
        sk, added = self.tool("slot_center_to_center", a=[-10, 0], b=[10, 0], width=6)
        self.straight_slot_oracle(sk, added, [(-10, 0), (10, 0)], 3, ([-13.0, 13.0], [-3.0, 3.0]))
        self.reject_tool("slot_center_to_center", "width must be finite and positive", a=[-10, 0], b=[10, 0], width=0)

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SLOT_OVERALL_SLOT(self):
        self.blank()
        sk, added = self.tool("slot_overall", a=[0, 3], b=[20, 3], width=6)
        self.straight_slot_oracle(sk, added, [(3, 3), (17, 3)], 3, ([0.0, 20.0], [0.0, 6.0]))
        # The ledger names no invalid recipe; an overall length equal to the width leaves no straight segment.
        self.reject_tool("slot_overall", "straight slot length must be finite and positive", a=[0, 3], b=[6, 3], width=6)

    def test_CMD_SK_CMDP_SK_SKETCH_CREATE_MODIFY_SLOT_THREE_POINT_ARC_SLOT(self):
        self.blank()
        r = math.sqrt(50)
        sk, added = self.tool("slot_arc_three_point", start=[10, 0], through=[r, r], end=[0, 10], width=4)
        self.arc_slot_oracle(sk, added)
        # The ledger names no invalid recipe; width 20 would give the inner offset a negative radius.
        self.reject_tool("slot_arc_three_point", "inner radius must be finite and positive", start=[10, 0], through=[r, r], end=[0, 10], width=20)

if __name__ == "__main__":
    unittest.main(verbosity=2)
