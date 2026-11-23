"""Test-only viewer server for the F1 row browser suite; never packaged."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import viewer  # noqa: E402
import test_f1_rows as rows  # noqa: E402
from selection_fixture import selection_fixture  # noqa: E402

BACKUP = Path(os.environ["HOME"]) / "f1-last-saved.cadworkbench.json"
# The /__f1/* hooks answer only when the test runner sets this; the packaged Mac app never does.
TEST_HOOKS_ENV = "CADWORKBENCH_F1_TEST_HOOKS"


class Harness(rows.F1SolidAndCanvasRows):
    def runTest(self):
        pass


def harness():
    h = Harness()
    h.session, h.backup = viewer.SESSION, BACKUP
    return h


class Handler(viewer.Handler):
    def do_POST(self):
        if not self.path.startswith("/__f1/"):
            return super().do_POST()
        if os.environ.get(TEST_HOOKS_ENV) != "1":
            self.send_error(404)
            return
        data = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        try:
            if self.path == "/__f1/exec":
                viewer.SESSION = viewer.Session(document_backup_path=BACKUP)
                scope = {"viewer": viewer, "rows": rows, "h": harness(), "selection_fixture": selection_fixture,
                         "BACKUP": BACKUP, "HOME": Path(os.environ["HOME"]), "out": {}}
                exec(data["code"], scope)
                out = scope["out"]
            elif self.path == "/__f1/recompute":
                dag = viewer.SESSION.dag
                out = {"recomputed": list(dag.recomputed), "evaluations": dict(dag.node_evaluations),
                       "ops": {nid: dag.nodes[nid].op for nid in dag.order}}
            elif self.path == "/__f1/glyphs":
                texts = viewer.SESSION.payload()["sketch"]["texts"]
                out = {tid: rows.glyph_frames(row) for tid, row in texts.items() if row.get("mode") == "path"}
            elif self.path == "/__f1/occt":
                from OCP.Bnd import Bnd_Box
                from OCP.BRepBndLib import BRepBndLib
                from OCP.BRepGProp import BRepGProp
                from OCP.GProp import GProp_GProps
                shape = viewer.SESSION.dag.bodies[viewer.SESSION.dag.active_body_id].raw
                props, box = GProp_GProps(), Bnd_Box()
                BRepGProp.VolumeProperties_s(shape, props)
                BRepBndLib.AddOptimal_s(shape, box, False, False)
                lo, hi = box.CornerMin(), box.CornerMax()
                out = {"volume": props.Mass(), "bbox": [[lo.X(), lo.Y(), lo.Z()], [hi.X(), hi.Y(), hi.Z()]]}
            else:
                h = harness()
                if data.get("save"):
                    h.session.save_document_to_backup()
                out = {"signature": json.loads(json.dumps(h.signature(), default=str)), "saved": h.saved_hash()}
            body, code = json.dumps(out, default=str).encode(), 200
        except Exception as error:  # surfaced to the browser test as a failure
            body, code = json.dumps({"error": repr(error)}).encode(), 500
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    if os.environ.get(TEST_HOOKS_ENV) != "1":
        sys.exit(f"{TEST_HOOKS_ENV}=1 is required to serve the F1 test hooks")
    viewer._forbid_raw_kernel()
    server = viewer.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    print("READY " + str(server.server_port), flush=True)
    server.serve_forever()
