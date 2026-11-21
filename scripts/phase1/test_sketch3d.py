from __future__ import annotations

import copy
import hashlib
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from viewer import HistoryReplayError, Session, _document_content_digest

Q = 5 / math.sqrt(2)
VALID = {
    "point": {"kind": "point", "point": [2, 3, 4]},
    "line": {"kind": "line", "start": [0, 0, 0], "end": [10, 0, 5]},
    "arc": {"kind": "arc", "center": [0, 0, 0], "radius": 5, "start": [5, 0, 0],
            "end": [0, Q, -Q], "normal": [0, 1, 1]},
    "circle": {"kind": "circle", "center": [0, 0, 0], "radius": 5, "normal": [1, 0, 0]},
    "ellipse": {"kind": "ellipse", "center": [0, 0, 0], "major": [0, 10, 0], "minor": [0, 0, 5]},
    "rectangle": {"kind": "rectangle", "origin": [0, 0, 0], "u": [10, 0, 5], "v": [0, 10, 0]},
    "spline": {"kind": "spline", "points": [[0, 0, 0], [5, 0, 5], [10, 5, 10]]},
    "conic": {"kind": "conic", "start": [0, 0, 0], "end": [20, 0, 0], "shoulder": [10, 5, 0], "rho": 0.5},
    "text": {"kind": "text", "text": "3D", "anchor": [0, 0, 0], "u": [0, 1, 0], "v": [0, 0, 1], "height": 5},
}
INVALID = {
    "point": [{"kind": "point", "point": [float("nan"), 3, 4]}, {"kind": "point", "point": [float("inf"), 3, 4]}],
    "line": [{"kind": "line", "start": [1, 2, 3], "end": [1, 2, 3]}],
    "arc": [dict(VALID["arc"], end=[0, 6, 0])],
    "circle": [dict(VALID["circle"], radius=0), dict(VALID["circle"], normal=[0, 0, 0])],
    "ellipse": [dict(VALID["ellipse"], minor=[0, 5, 0])],
    "rectangle": [dict(VALID["rectangle"], v=[20, 0, 10])],
    "spline": [{"kind": "spline", "points": [[1, 1, 1], [1, 1, 1]]}, {"kind": "spline", "points": [[1, 1, 1]]}],
    "conic": [dict(VALID["conic"], end=[0, 0, 0])],
    "text": [dict(VALID["text"], v=[0, 2, 0])],
}


def state(session: Session) -> dict:
    document = session.save_document()
    return {
        "history": copy.deepcopy(session.dag.to_list()),
        "digest": _document_content_digest(document),
        "undo": len(session.undo_stack),
        "sketch3d": json.dumps(session.payload()["sketch3d"], sort_keys=True),
    }


class Sketch3DTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.backup = Path(self.temporary.name) / "last-saved-document.cadworkbench.json"
        self.session = Session(document_backup_path=self.backup)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def add(self, entity: dict) -> dict:
        result = self.session.sketch3d_action("add", {"entity": entity})
        self.assertIs(result["ok"], True, result.get("error"))
        return result["sketch3d"]["entities"][-1]

    def assert_rejected_unchanged(self, entity: dict) -> str:
        self.session.save_document_to_backup()
        saved = hashlib.sha256(self.backup.read_bytes()).hexdigest()
        before = state(self.session)
        with self.assertRaises(HistoryReplayError) as ctx:
            self.session.sketch3d_action("add", {"entity": entity})
        self.assertEqual(state(self.session), before)
        self.assertEqual(hashlib.sha256(self.backup.read_bytes()).hexdigest(), saved)
        return str(ctx.exception)

    def test_point(self) -> None:
        e = self.add(VALID["point"])
        self.assertEqual(e["points"], [[2.0, 3.0, 4.0]])
        for bad in INVALID["point"]:
            self.assertIn("finite", self.assert_rejected_unchanged(bad))

    def test_history_snapshot_restores_evaluated_spatial_geometry(self) -> None:
        self.add(VALID["line"])
        before = self.session.payload()["sketch3d"]
        snapshot = self.session.dag._snapshot()
        self.session.dag.edit(before["node_id"], {"entities": []})
        self.assertEqual(self.session.payload()["sketch3d"]["entities"], [])
        self.session.dag._restore(snapshot)
        self.assertEqual(self.session.payload()["sketch3d"], before)

    def test_line(self) -> None:
        e = self.add(VALID["line"])
        self.assertEqual(e["points"], [[0.0, 0.0, 0.0], [10.0, 0.0, 5.0]])
        self.assertAlmostEqual(e["length"], math.sqrt(125), places=9)
        self.assertEqual([round(p[2], 9) for p in (e["curves"][0][0], e["curves"][0][-1])], [0.0, 5.0])
        self.assertIn("coincide", self.assert_rejected_unchanged(INVALID["line"][0]))

    def test_arc(self) -> None:
        e = self.add(VALID["arc"])
        n = (0, 1 / math.sqrt(2), 1 / math.sqrt(2))
        for p in (e["curves"][0][0], e["curves"][0][-1]):
            self.assertAlmostEqual(math.dist(p, (0, 0, 0)), 5.0, places=9)
            self.assertAlmostEqual(sum(a * b for a, b in zip(p, n)), 0.0, places=9)
        self.assertAlmostEqual(e["metrics"]["sweep_deg"], 90.0, places=9)
        self.assertAlmostEqual(e["length"], 2.5 * math.pi, places=9)
        self.assertIn("not on the declared circle", self.assert_rejected_unchanged(INVALID["arc"][0]))

    def test_circle(self) -> None:
        e = self.add(VALID["circle"])
        samples = e["curves"][0]
        self.assertTrue(all(abs(p[0]) < 1e-9 for p in samples))
        self.assertTrue(all(abs(math.hypot(p[1], p[2]) - 5) < 1e-9 for p in samples))
        for target in ((0, 5, 0), (0, 0, 5)):
            self.assertLess(min(math.dist(p, target) for p in samples), 1e-9)
        self.assertAlmostEqual(e["length"], 10 * math.pi, places=9)
        self.assertIn("radius must be positive", self.assert_rejected_unchanged(INVALID["circle"][0]))
        self.assertIn("normal must be non-zero", self.assert_rejected_unchanged(INVALID["circle"][1]))

    def test_ellipse(self) -> None:
        e = self.add(VALID["ellipse"])
        m = e["metrics"]
        self.assertEqual((m["semi_major"], m["semi_minor"]), (10.0, 5.0))
        self.assertEqual(m["normal"], [1.0, 0.0, 0.0])
        self.assertTrue(all(abs(p[0]) < 1e-9 for p in e["curves"][0]))
        self.assertTrue(all(abs((p[1] / 10) ** 2 + (p[2] / 5) ** 2 - 1) < 1e-9 for p in e["curves"][0]))
        self.assertIn("collinear", self.assert_rejected_unchanged(INVALID["ellipse"][0]))

    def test_rectangle(self) -> None:
        e = self.add(VALID["rectangle"])
        self.assertEqual(e["points"], [[0, 0, 0], [10, 0, 5], [10, 10, 5], [0, 10, 0]])
        self.assertAlmostEqual(e["metrics"]["edge_u"], math.sqrt(125), places=9)
        self.assertEqual(e["metrics"]["edge_v"], 10.0)
        self.assertEqual(e["metrics"]["dot_uv"], 0.0)
        self.assertTrue(e["metrics"]["closed"])
        self.assertEqual(len(e["curves"]), 4)
        self.assertEqual(e["curves"][-1][-1], e["curves"][0][0])
        self.assertIn("collinear", self.assert_rejected_unchanged(INVALID["rectangle"][0]))

    def test_spline(self) -> None:
        e = self.add(VALID["spline"])
        self.assertLessEqual(e["metrics"]["max_fit_deviation"], 1e-6)
        self.assertEqual(e["curves"][0][0], [0.0, 0.0, 0.0])
        self.assertLess(math.dist(e["curves"][0][-1], (10, 5, 10)), 1e-9)
        for bad in INVALID["spline"]:
            self.assertIn("two distinct", self.assert_rejected_unchanged(bad))

    def test_conic(self) -> None:
        e = self.add(VALID["conic"])
        self.assertEqual(e["curves"][0][0], [0.0, 0.0, 0.0])
        self.assertLess(math.dist(e["curves"][0][-1], (20, 0, 0)), 1e-9)
        self.assertAlmostEqual(e["metrics"]["rho"], 0.5, places=9)
        self.assertTrue(all(abs(p[2]) < 1e-12 for p in e["curves"][0]))
        self.assertIn("coincide", self.assert_rejected_unchanged(INVALID["conic"][0]))

    def test_text(self) -> None:
        e = self.add(VALID["text"])
        self.assertEqual(e["definition"]["text"], "3D")
        self.assertEqual(e["metrics"]["anchor"], [0.0, 0.0, 0.0])
        self.assertEqual(e["metrics"]["normal"], [1.0, 0.0, 0.0])
        self.assertGreater(e["metrics"]["outline_edges"], 4)
        self.assertLess(e["metrics"]["max_plane_deviation"], 1e-6)
        self.assertIn("zero area", self.assert_rejected_unchanged(INVALID["text"][0]))

    def test_include_3d_geometry(self) -> None:
        self.session.apply("extrude", {"size_xy": [2, 2], "direction": [1, 0, 1], "distance": 10 * math.sqrt(2)})
        self.session.apply("translate", {"offset": [1, 1, 0]})
        frames = self.session.payload()["edge_frames"]
        edge_id = next(f["id"] for f in frames if math.dist(f["start"], (0, 0, 0)) < 1e-6
                       and math.dist(f["end"], (10, 0, 10)) < 1e-6)
        e = self.add({"kind": "include", "edge_id": edge_id})
        self.assertTrue(e["reference"])
        self.assertFalse(e["metrics"]["profile"])
        self.assertLess(math.dist(e["metrics"]["start"], (0, 0, 0)), 1e-9)
        self.assertLess(math.dist(e["metrics"]["end"], (10, 0, 10)), 1e-9)
        self.assertAlmostEqual(e["length"], 10 * math.sqrt(2), places=9)
        self.assertIn("only a body edge", self.assert_rejected_unchanged(
            {"kind": "include", "edge_id": 0, "element": "face"}))
        self.assertIn("not an edge", self.assert_rejected_unchanged({"kind": "include", "edge_id": 999}))

    def test_intersection_curve(self) -> None:
        self.session.apply("cylinder", {"origin": [0, 0, 0], "radius": 5, "height": 10})
        frames = self.session.payload()["face_frames"]
        side = next(f["id"] for f in frames if 0 < f["centroid"][2] < 10)
        e = self.add({"kind": "intersection", "plane_origin": [3, 0, 0], "plane_normal": [1, 0, 0], "face_id": side})
        self.assertEqual(e["metrics"]["count"], 2)
        ends = sorted(sorted(map(tuple, pair)) for pair in e["metrics"]["endpoints"])
        for (a, b), y in zip(ends, (-4.0, 4.0)):
            self.assertLess(math.dist(a, (3, y, 0)), 1e-9)
            self.assertLess(math.dist(b, (3, y, 10)), 1e-9)
        for length in e["metrics"]["lengths"]:
            self.assertAlmostEqual(length, 10.0, places=9)
        self.assertIn("no curves", self.assert_rejected_unchanged(
            {"kind": "intersection", "plane_origin": [6, 0, 0], "plane_normal": [1, 0, 0], "face_id": side}))

    def test_document_round_trip_undo_and_tampered_replay(self) -> None:
        self.session.apply("box", {"origin": [0, 0, 0], "length": 10, "width": 10, "height": 10})
        for entity in VALID.values():
            self.add(entity)
        self.add({"kind": "include", "edge_id": 0})
        self.add({"kind": "intersection", "plane_origin": [5, 5, 5], "plane_normal": [1, 1, 1]})
        payload = self.session.payload()["sketch3d"]
        self.assertEqual([e["kind"] for e in payload["entities"]], list(VALID) + ["include", "intersection"])
        document = self.session.save_document()
        reopened = Session(document_backup_path=Path(self.temporary.name) / "other.json")
        reopened.load_document(copy.deepcopy(document))
        self.assertEqual(json.dumps(reopened.payload()["sketch3d"], sort_keys=True),
                         json.dumps(payload, sort_keys=True))
        self.session.undo()
        self.assertEqual(len(self.session.payload()["sketch3d"]["entities"]), len(VALID) + 1)
        self.session.redo()
        self.assertEqual(len(self.session.payload()["sketch3d"]["entities"]), len(VALID) + 2)
        deleted = self.session.sketch3d_action("delete", {"entity_id": "lin1"})
        self.assertNotIn("lin1", [e["id"] for e in deleted["sketch3d"]["entities"]])
        bad = copy.deepcopy(document)
        node = next(n for n in bad["history"] if n["op"] == "sketch3d")
        node["params"]["entities"][1]["end"] = node["params"]["entities"][1]["start"]
        bad["integrity"]["digest"] = _document_content_digest(bad)
        before = state(reopened)
        with self.assertRaises(Exception) as ctx:
            reopened.load_document(bad)
        self.assertIn("coincide", str(ctx.exception))
        self.assertEqual(state(reopened), before)


if __name__ == "__main__":
    unittest.main()
