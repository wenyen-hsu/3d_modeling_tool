"""Row-level F1 acceptance: one named test per ledger row (sketch, constraints, selection, canvas, combine)."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "phase3"))
sys.path.insert(0, str(HERE.parent / "phase7"))

import sketch as skmod
import test_selection_filters as tsf
import test_sketch3d as t3
from viewer import HistoryReplayError, Session, _document_content_digest

TOL = 1e-6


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
        self.assertIn("deleted", self.reject_constraint("fix", a="deleted"))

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
