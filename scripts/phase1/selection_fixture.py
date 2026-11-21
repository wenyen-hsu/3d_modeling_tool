"""Load a selection acceptance fixture into a local running viewer."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.request import Request, urlopen

import viewer


def selection_fixture(backup_path: Path | None = None):
    session = viewer.Session(document_backup_path=backup_path)
    sketch = viewer._hist._sketch.empty_sketch(session.dag.safe.work_plane("xy"))
    sketch["points"] = {"P1": [2, 3], "P2": [2, 3], "Q1": [12, 3],
                        "A": [20, 0], "B": [24, 0], "C": [24, 4], "D": [20, 4]}
    sketch["lines"] = {"S1": ["P1", "Q1"], "AB": ["A", "B"], "BC": ["B", "C"],
                       "CD": ["C", "D"], "DA": ["D", "A"]}
    sketch["constraints"] = [
        {"id": "DIM_D1", "kind": "distance", "a": "P1", "b": "Q1", "value": 10.0},
        {"id": "CONSTRAINT_COINCIDENT_1", "kind": "coincident", "a": "P1", "b": "P2"},
    ]
    viewer._hist._sketch.add_text(sketch, "TEXT_T1", "A1", [28, 6], 2)
    rows = [
        ("BODY_A", "box", {"origin": [0, 0, 0], "length": 10, "width": 10, "height": 10, "new_body": True}),
        ("B_FRONT", "box", {"origin": [40, 0, 10], "length": 10, "width": 10, "height": 2, "new_body": True}),
        ("B_BACK", "box", {"origin": [40, 0, 0], "length": 10, "width": 10, "height": 2, "new_body": True}),
        ("FEATURE_EXTRUDE_1", "extrude", {"direction": [0, 0, 1], "distance": 2, "new_body": True}),
        ("WORK_W1", "plane_offset", {"name": "W1", "distance": 5}),
        ("SKETCH_1", "sketch", sketch),
    ]
    definitions = []
    for ident, op, params in rows:
        definitions.append({"id": ident, "op": op, "params": params, "query": None,
                            "parents": [definitions[-1]["id"]] if definitions else []})
    session.dag = viewer._fresh_dag(definitions)
    return session


def build_fixture(name, backup_path=None):
    if name not in ("FX-SELECTION", "FX-F7-SELECTION", "FX-F5-CLOSED-MESH"):
        raise ValueError("unknown selection fixture")
    session = selection_fixture(backup_path)
    session.document_name = name
    session.select_body("BODY_A")
    if name == "FX-F5-CLOSED-MESH":
        vertices = [(40, 0, 14), (42, 0, 14), (42, 2, 14), (40, 2, 14),
                    (40, 0, 16), (42, 0, 16), (42, 2, 16), (40, 2, 16)]
        triangles = [(4, 5, 6), (4, 6, 7), (0, 2, 1), (0, 3, 2),
                     (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5),
                     (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
        obj = "\n".join(["v " + " ".join(map(str, point)) for point in vertices]
                        + ["f " + " ".join(str(i + 1) for i in face) for face in triangles])
        imported = session.import_mesh(obj.encode(), "closed_cube.obj", "mm")
        session.dag.edit(imported["imported_mesh_id"], {"face_groups": {"G_TOP": [0, 1]}})
        facets = []
        for face in (((60, 0, 5), (62, 0, 5), (62, 2, 5)),
                     ((60, 0, 5), (62, 2, 5), (60, 2, 5))):
            facets.append("facet normal 0 0 1\nouter loop\n"
                          + "\n".join("vertex " + " ".join(map(str, point)) for point in face)
                          + "\nendloop\nendfacet")
        stl = "solid open_patch\n" + "\n".join(facets) + "\nendsolid open_patch\n"
        session.import_mesh(stl.encode(), "open_patch.stl", "mm")
    if name == "FX-F7-SELECTION":
        session.capture_component({"id": "C_BASE", "body_id": "BODY_A"})
        session.capture_component({"id": "C_LINK", "body_id": "BODY_A", "parent": "C_BASE",
                                   "joint_id": "J_REV", "kind": "revolute", "origin": [10, 0, 0],
                                   "axis": [0, 0, 1], "lower": -90, "upper": 90})
        session.assembly.add_joint_origin("JO_A", session.assembly.joints["J_REV"].origin)
        session.assembly.add_joint_origin("JO_B", [20, 0, 0])
    return session


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", choices=("FX-SELECTION", "FX-F7-SELECTION", "FX-F5-CLOSED-MESH"))
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    args = parser.parse_args()
    session = build_fixture(args.fixture)
    document = session.save_document()
    request = Request(args.url.rstrip("/") + "/api/document/open",
                      data=json.dumps({"document": document}).encode(),
                      headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=30) as response:
        payload = json.load(response)
    if not payload.get("ok"):
        raise RuntimeError(payload.get("error", "fixture load failed"))
    request = Request(args.url.rstrip("/") + "/api/selection/filters",
                      data=json.dumps({"enabled_kinds": list(viewer._selection.KIND_LABELS),
                                       "select_through": False}).encode(),
                      headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=10) as response:
        json.load(response)
    print(f"Loaded {args.fixture}: {len(payload['bodies'])} bodies, {len(payload['history'])} history nodes. Refresh the browser.")
    for mid, mesh in payload.get("mesh_bodies", {}).items():
        print(f"Mesh {mesh['source_name']}: {mid} ({mesh['triangle_count']} triangles)")
    print("This replaces the active document; it does not overwrite the last-saved backup.")


if __name__ == "__main__":
    main()
