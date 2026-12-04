from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))

import viewer
from viewer import HistoryReplayError, Session
from OCP.BRepTools import BRepTools

_original_load_safe = viewer._hist._load_safe


def setUpModule():
    native = _original_load_safe()
    if not native.occt_available():
        raise RuntimeError("construction invariant acceptance requires native OCCT")
    native._prefer_usd = lambda: False
    native.usd_brep_available = lambda: False
    viewer._hist._load_safe = lambda: native


def tearDownModule():
    viewer._hist._load_safe = _original_load_safe


def command(**extra):
    return {"seed_kind": "plane", "seed_ref": "world-xy", "count": 3, "spacing": 5, **extra}


def generated(session, node_id, kind="plane"):
    collection = {"plane": session.dag.works.planes, "axis": session.dag.works.axes,
                  "point": session.dag.works.points}[kind]
    return {name: item for name, item in collection.items() if item.get("pattern_node_id") == node_id}


def body_state(session):
    return {body_id: (body.volume(), body.face_count(), body.bounding_box(),
                      len(session.dag.body_meshes[body_id]["edge_frames"]))
            for body_id, body in session.dag.bodies.items()}


def native_hash(body, path):
    BRepTools.Write_s(body.raw, str(path))
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ConstructionPatternTests(unittest.TestCase):
    def test_exact_plane_fixture_preserves_bodies_sketches_and_current_work_features(self):
        session = Session()
        session.apply("box", {"origin": [20, 0, 0], "length": 2, "width": 2, "height": 2, "new_body": True})
        session.apply("plane_xy")
        session.apply("sketch")
        sketch_id = session.dag.order[-1]
        sketch_before = copy.deepcopy(session.dag.nodes[sketch_id].params)
        before_bodies = body_state(session)
        before_works = session.dag.works.as_dict()
        session.apply("pattern_construction", command())
        node_id = session.dag.order[-1]
        copies = generated(session, node_id)
        self.assertEqual(len(copies), 2)
        self.assertEqual(body_state(session), before_bodies)
        self.assertEqual(session.dag.nodes[sketch_id].params, sketch_before)
        self.assertEqual(sum(node.op == "sketch" for node in session.dag.nodes.values()), 1)
        works = session.dag.works.as_dict()
        self.assertEqual(works["current"], before_works["current"])
        self.assertEqual(works["axes"], before_works["axes"])
        self.assertEqual(works["points"], before_works["points"])
        self.assertEqual(len(works["planes"]), len(before_works["planes"]) + 2)
        seed = works["planes"]["world-xy"]
        zs = [seed["origin"][2], *(plane["origin"][2] for plane in copies.values())]
        self.assertEqual(zs, [0, 5, 10])
        for plane in copies.values():
            self.assertEqual(plane["normal"], seed["normal"])
            self.assertEqual(plane["xdir"], seed["xdir"])
        print(f"FX-F2-PATTERNS construction planes z_mm={zs}; body set/volume/topology and sketch unchanged")

    def test_axes_points_and_plane_normal_defaults_without_a_solid(self):
        cases = (
            (command(seed_ref="world-xz"), "plane", [(0, 5, 0), (0, 10, 0)]),
            (command(seed_kind="axis", seed_ref="world-z", spacing=-5, direction=[0, 2, 0]),
             "axis", [(0, -5, 0), (0, -10, 0)]),
            (command(seed_kind="point", seed_ref="origin"), "point", [(5, 0, 0), (10, 0, 0)]),
        )
        for args, kind, expected in cases:
            session = Session()
            session.dag.load_definitions([], None)
            before = session.dag.works.as_dict()["current"]
            session.apply("pattern_construction", args)
            items = generated(session, session.dag.order[-1], kind)
            self.assertEqual([tuple(item["origin"]) for item in items.values()], expected)
            self.assertEqual(session.dag.bodies, {})
            self.assertIsNone(session.dag.body)
            self.assertEqual(session.dag.works.as_dict()["current"], before)
            if kind == "axis":
                self.assertTrue(all(item["direction"] == (0, 0, 1) for item in items.values()))

    def test_stable_ids_edit_undo_redo_reopen_and_downstream_reference(self):
        session = Session()
        session.dag.load_definitions([], None)
        session.apply("pattern_construction", command())
        node_id = session.dag.order[-1]
        initial_ids = set(generated(session, node_id))
        self.assertEqual(len(initial_ids), 2)
        session.edit(node_id, {"count": 4})
        expanded_ids = set(generated(session, node_id))
        self.assertTrue(initial_ids < expanded_ids)
        session.undo()
        self.assertEqual(set(generated(session, node_id)), initial_ids)
        session.redo()
        self.assertEqual(set(generated(session, node_id)), expanded_ids)
        session.edit(node_id, {"spacing": 2})
        reopened = Session()
        reopened.load_document(session.save_document())
        self.assertEqual(set(generated(reopened, node_id)), expanded_ids)
        self.assertEqual([item["origin"][2] for item in generated(reopened, node_id).values()], [2, 4, 6])
        reopened.undo()
        self.assertEqual([item["origin"][2] for item in generated(reopened, node_id).values()], [5, 10, 15])
        reopened.redo()
        ref = list(generated(reopened, node_id))[1]
        reopened.apply("point_intersect", {"name": "derived", "plane_ref": ref, "axis_ref": "world-z"})
        self.assertEqual(tuple(reopened.dag.works.points["derived"]["origin"]), (0, 0, 4))
        again = Session()
        again.load_document(reopened.save_document())
        self.assertEqual(tuple(again.dag.works.points["derived"]["origin"]), (0, 0, 4))
        self.assertEqual(again.dag.bodies, {})

    def test_seed_only_and_editing_custom_direction(self):
        session = Session()
        session.apply("pattern_construction", command(count=1))
        node_id = session.dag.order[-1]
        self.assertEqual(generated(session, node_id), {})
        before = body_state(session)
        session.edit(node_id, {"count": 3, "direction": [3, 0, 0]})
        self.assertEqual([tuple(item["origin"]) for item in generated(session, node_id).values()], [(5, 0, 0), (10, 0, 0)])
        self.assertEqual(body_state(session), before)
        session.edit(node_id, {"direction": None})
        self.assertEqual([item["origin"][2] for item in generated(session, node_id).values()], [5, 10])

    def test_invalid_commands_preserve_native_sha_params_selection_and_all_geometry(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = Session(document_backup_path=root / "saved.json")
            session.apply("sketch")
            session.apply("pattern_construction", command())
            node_id = session.dag.order[-1]
            session.select("face", 0)
            session.save_document_to_backup()
            saved = root / "last-saved-native.brep"
            digest = native_hash(session.dag.body, saved)
            backup_digest = hashlib.sha256(session.document_backup_path.read_bytes()).hexdigest()
            document = copy.deepcopy(session.save_document())
            works = session.dag.works.as_dict()
            bodies = body_state(session)
            selection = copy.deepcopy(session.dag.selection)
            invalid = [
                *({"spacing": value} for value in (float("inf"), float("-inf"), float("nan"), True, "5")),
                *({"count": value} for value in (0, -1, 1.5, True, "unknown_count", 101)),
                {"direction": [0, 0, 0]}, {"count": 1, "direction": [0, 0, 0]},
                {"direction": [float("inf"), 0, 1]}, {"direction": [True, 0, 1]},
                {"direction": [1, 0]}, {"seed_kind": "sketch"}, {"seed_ref": "missing"},
            ]
            for args in invalid:
                for operation in (
                    lambda: session.edit(node_id, args),
                    lambda: session.apply("pattern_construction", command(**args)),
                ):
                    with self.assertRaises(HistoryReplayError):
                        operation()
                    self.assertEqual(session.save_document(), document)
                    self.assertEqual(session.dag.selection, selection)
                    self.assertEqual(session.dag.works.as_dict(), works)
                    self.assertEqual(body_state(session), bodies)
                    self.assertEqual(native_hash(session.dag.body, root / "current.brep"), digest)
                    self.assertEqual(hashlib.sha256(saved.read_bytes()).hexdigest(), digest)
                    self.assertEqual(hashlib.sha256(session.document_backup_path.read_bytes()).hexdigest(), backup_digest)
            print(f"construction rejection native SHA-256 unchanged: {digest}")

    def test_http_without_body_and_assembly_blocking(self):
        session = Session()
        session.dag.load_definitions([], None)
        session.assembly = object()
        with self.assertRaisesRegex(HistoryReplayError, "assembly"):
            session.apply("pattern_construction", command())
        session.assembly = None
        previous = viewer.SESSION
        viewer.SESSION = session

        class QuietHandler(viewer.Handler):
            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def post(path, data):
            request = Request(f"http://127.0.0.1:{server.server_port}{path}",
                              data=json.dumps(data).encode(), headers={"Content-Type": "application/json"})
            with urlopen(request, timeout=5) as response:
                return json.load(response)

        try:
            response = post("/api/session/apply", {"op": "pattern_construction", "args": command()})
            self.assertTrue(response["ok"])
            self.assertEqual(response["bodies"], [])
            node_id = response["history"][-1]["id"]
            response = post("/api/session/edit", {"id": node_id, "params": {"count": 2, "spacing": 4}})
            items = [plane for plane in response["works"]["planes"].values() if plane.get("pattern_node_id") == node_id]
            self.assertEqual([item["origin"][2] for item in items], [4])
            self.assertEqual(response["bodies"], [])
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
            viewer.SESSION = previous


if __name__ == "__main__":
    unittest.main()
