"""Independent vectorized limit-mesh reference and native conversion accuracy."""

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.phase0 import safe
from scripts.phase4 import tspline as t


PROFILE = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 0]]
REVOLVE = [[2, 0, 0], [3, 0, 0], [3, 0, 1], [2, 0, 1], [2, 0, 0]]


def cases():
    box = t.form_box()
    return {
        "box-111": box,
        "box-222": t.form_box(divisions=(2, 2, 2)),
        "box-132": t.form_box(divisions=(1, 3, 2), length=2, width=3, height=4),
        "box-333": t.form_box(divisions=(3, 3, 3)),
        "cylinder": t.form_cylinder(),
        "cylinder-pentagonal": t.form_cylinder(sides=5, height_divisions=2),
        "sphere": t.form_sphere(),
        "torus": t.form_torus(),
        "quadball": t.form_quadball(),
        "extrude": t.form_sketch_extrude(PROFILE),
        "revolve": t.form_sketch_revolve(REVOLVE),
        "loft": t.form_sketch_loft(PROFILE, offset=(.2, .3, 1), scale=.7),
        "sweep": t.form_sketch_sweep(PROFILE, path=[[0, 0, 0], [0, 0, 1], [.3, .2, 2]]),
        "creased-box": t.form_modify(box, "crease", edges=[[0, 1], [1, 2], [2, 3], [0, 3]]),
        "insert-point": t.form_modify(box, "insert_point", edge=[0, 1], t=.3),
        "thickened-plane": t.form_modify(t.form_plane(), "thicken", thickness=.5),
    }


def topology(vertices, faces, creases):
    following = np.roll(faces, -1, axis=1)
    keys = (np.minimum(faces, following) * len(vertices) + np.maximum(faces, following)).ravel()
    unique, inverse, counts = np.unique(keys, return_inverse=True, return_counts=True)
    edges = np.column_stack((unique // len(vertices), unique % len(vertices)))
    assert np.all(counts == 2), "Reference requires a closed manifold"
    n = np.bincount(edges.ravel(), minlength=len(vertices))
    neighbours = np.zeros_like(vertices)
    np.add.at(neighbours, edges[:, 0], vertices[edges[:, 1]])
    np.add.at(neighbours, edges[:, 1], vertices[edges[:, 0]])
    sharp = edges[np.isin(edges[:, 0] * len(vertices) + edges[:, 1], creases[:, 0] * len(vertices) + creases[:, 1])]
    sharp_n = np.bincount(sharp.ravel(), minlength=len(vertices))
    sharp_sum = np.zeros_like(vertices)
    np.add.at(sharp_sum, sharp[:, 0], vertices[sharp[:, 1]])
    np.add.at(sharp_sum, sharp[:, 1], vertices[sharp[:, 0]])
    return edges, inverse, n[:, None], neighbours, sharp, sharp_n, sharp_sum


def refine(vertices, faces, creases):
    edges, inverse, n, neighbours, sharp, sharp_n, sharp_sum = topology(vertices, faces, creases)
    centers = vertices[faces].mean(axis=1)
    face_sum = np.zeros_like(vertices)
    np.add.at(face_sum, faces.ravel(), np.repeat(centers, 4, axis=0))
    moved = (face_sum / n + neighbours / n + (n - 2) * vertices) / n
    moved[sharp_n == 2] = (.75 * vertices + .125 * sharp_sum)[sharp_n == 2]
    moved[sharp_n >= 3] = vertices[sharp_n >= 3]
    edge_sum = np.zeros((len(edges), 3))
    np.add.at(edge_sum, inverse, np.repeat(centers, 4, axis=0))
    midpoints = vertices[edges].sum(axis=1)
    edge_points = (midpoints + edge_sum) / 4
    mask = np.isin(edges[:, 0] * len(vertices) + edges[:, 1], sharp[:, 0] * len(vertices) + sharp[:, 1])
    edge_points[mask] = midpoints[mask] / 2
    ids = inverse.reshape(-1, 4) + len(vertices)
    center_ids = np.broadcast_to((np.arange(len(faces)) + len(vertices) + len(edges))[:, None], faces.shape)
    children = np.stack((faces, ids, center_ids, np.roll(ids, 1, axis=1)), axis=-1).reshape(-1, 4)
    sharp_ids = np.flatnonzero(mask) + len(vertices)
    new_creases = np.sort(np.concatenate((np.column_stack((sharp[:, 0], sharp_ids)), np.column_stack((sharp[:, 1], sharp_ids)))), axis=1)
    return np.concatenate((moved, edge_points, centers)), children, new_creases


def project(vertices, faces, creases):
    _, _, n, neighbours, _, sharp_n, sharp_sum = topology(vertices, faces, creases)
    diagonals = np.zeros_like(vertices)
    np.add.at(diagonals, faces.ravel(), vertices[np.roll(faces, 2, axis=1).ravel()])
    points = (n * n * vertices + 4 * neighbours + diagonals) / (n * (n + 5))
    points[sharp_n == 2] = ((4 * vertices + sharp_sum) / 6)[sharp_n == 2]
    points[sharp_n >= 3] = vertices[sharp_n >= 3]
    return points


def mesh_volume(points, faces):
    points = points - points.mean(axis=0)
    a, b, c, d = (points[faces[:, i]] for i in range(4))
    return abs(float(np.einsum("ij,ij->", a, np.cross(b, c) + np.cross(c, d))) / 6)


def reference_volumes(cage, levels=(6, 7, 8)):
    initial = int(any(len(f) != 4 for f in cage["faces"]))
    c = t.subdivide(cage, initial)
    vertices = np.array(c["vertices"], dtype=float)
    faces = np.array(c["faces"], dtype=np.int64)
    creases = np.array(c["creases"], dtype=np.int64).reshape(-1, 2)
    result = {}
    for level in range(initial, max(levels) + 1):
        if level in levels:
            result[level] = mesh_volume(project(vertices, faces, creases), faces)
        if level != max(levels):
            vertices, faces, creases = refine(vertices, faces, creases)
    return result


def measure(name, cage):
    start = time.perf_counter()
    references = reference_volumes(cage)
    reference_seconds = time.perf_counter() - start
    reference = references[8]
    convergence = abs(references[8] - references[7]) / reference
    assert convergence < .0001, (name, references)
    start = time.perf_counter()
    solid = t.form_to_brep(cage, converter=safe.tspline_patches_to_solid)
    seconds = time.perf_counter() - start
    assert solid.is_manifold_solid()
    faces = len(cage["faces"]) if all(len(f) == 4 for f in cage["faces"]) else sum(map(len, cage["faces"]))
    assert solid.face_count() == faces
    volume = solid.volume()
    error = abs(volume - reference) / reference
    return dict(primitive=name, reference=reference, reference_levels=references, convergence=convergence,
                occt_volume=volume, relative_error=error, faces=faces, seconds=seconds, reference_seconds=reference_seconds)


@pytest.mark.parametrize("name,cage", list(cases().items()))
def test_conversion_accuracy(name, cage, record_property):
    row = measure(name, cage)
    record_property("form_accuracy", json.dumps(row))
    assert row["relative_error"] < .001, row


@pytest.mark.parametrize("cage", [t.form_box(), cases()["creased-box"], cases()["insert-point"]])
def test_independent_reference_matches_core(cage):
    reference = reference_volumes(cage, levels=(2,))[2]
    assert reference == pytest.approx(t.stats(cage, level=2)["limit_volume"], rel=1e-12)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    rows = []
    for name, cage in cases().items():
        row = measure(name, cage)
        rows.append(row)
        print(json.dumps(row), flush=True)
        (args.output / "accuracy.json").write_text(json.dumps(rows, indent=2) + "\n")
    assert all(r["relative_error"] < .001 for r in rows)
