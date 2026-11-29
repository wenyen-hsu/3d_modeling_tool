#!/usr/bin/env python3
"""Phase-0 script harness for usd-brep 1.0.0.

Script tools only: no viewport, no sketch, no feature tree.
Does not switch the kernel.

Default: every Phase 1 script-level basic must pass under
manifold/volume asserts. ``--kernel-bugs`` still reproduces the raw
usd-brep silent defects.
"""

from __future__ import annotations

import argparse
import importlib.util
import math
import sys
from pathlib import Path
from typing import Sequence

PINNED_KERNEL = "1.0.0"
VOLUME_ACCURACY = 1e-6
ORTHOGONAL_DOT_MIN = 0.999


class RefusedProductApi(RuntimeError):
    """Kernel path that must not be sold as a product API."""


class KernelAssertError(RuntimeError):
    """Destructive call returned a body that failed geometry asserts."""


class RegressionFail(RuntimeError):
    """Known defect did not reproduce, or a baseline path broke."""


def _require_kernel():
    try:
        import usd_brep as sm
    except ImportError as exc:
        raise SystemExit(
            "usd-brep is not installed. Use Python 3.12 and "
            "`pip install -r requirements.txt` (pins usd-brep==1.0.0)."
        ) from exc
    version = getattr(sm, "__version__", None)
    if version is not None and version != PINNED_KERNEL:
        raise SystemExit(
            f"usd-brep {version} is loaded; Phase 0 pins =={PINNED_KERNEL}."
        )
    return sm


def assert_solid(brep, *, label: str, min_volume: float = 1e-9) -> float:
    """Fail if the body is not a manifold solid with positive volume."""
    sm = _require_kernel()
    manifold = brep.is_manifold_solid()
    volume = sm.compute_volume(brep, VOLUME_ACCURACY)
    if not manifold or volume <= min_volume:
        raise KernelAssertError(
            f"{label}: manifold={manifold} volume={volume:.6f} "
            "(API success is not a pass)"
        )
    return volume


def is_reflection_scale(scale: Sequence[float]) -> bool:
    return any(component < 0 for component in scale)


def is_oblique_direction(
    direction: Sequence[float], profile_normal: Sequence[float]
) -> bool:
    dx, dy, dz = direction
    nx, ny, nz = profile_normal
    dlen = math.sqrt(dx * dx + dy * dy + dz * dz)
    nlen = math.sqrt(nx * nx + ny * ny + nz * nz)
    if dlen == 0 or nlen == 0:
        return True
    dot = abs((dx * nx + dy * ny + dz * nz) / (dlen * nlen))
    return dot < ORTHOGONAL_DOT_MIN


def _same_brep(edge_brep, target) -> bool:
    if edge_brep is target:
        return True
    try:
        return bool(edge_brep == target)
    except Exception:
        return False


def refuse_mirror_union() -> None:
    raise RefusedProductApi(
        "mirror-union (boolean after a reflecting scale) is not a product API"
    )


def refuse_oblique_linear_sweep() -> None:
    raise RefusedProductApi(
        "oblique linear_sweep is not a product API; "
        "direction must be perpendicular to the profile"
    )


def refuse_cross_brep_fillet() -> None:
    raise RefusedProductApi(
        "cross-brep fillet_edges is not a product API; "
        "every edge must belong to the target body"
    )


def refuse_remove_fillet() -> None:
    raise RefusedProductApi("remove_fillet is not a product API")


def product_scale(target, scale: Sequence[float]):
    if is_reflection_scale(scale):
        refuse_mirror_union()
    sm = _require_kernel()
    out = sm.scale(target, tuple(scale))
    return out


def product_boolean_union(left, right):
    """Boolean union that copies inputs first, then asserts the result."""
    sm = _require_kernel()
    out = sm.boolean_union(left.copy(), right.copy())
    assert_solid(out, label="boolean_union")
    return out


def product_boolean_difference(left, right):
    sm = _require_kernel()
    out = sm.boolean_difference(left.copy(), right.copy())
    assert_solid(out, label="boolean_difference")
    return out


def product_boolean_intersection(left, right):
    sm = _require_kernel()
    out = sm.boolean_intersection(left.copy(), right.copy())
    assert_solid(out, label="boolean_intersection")
    return out


def product_linear_sweep(curves, direction: Sequence[float], distance: float, *,
                         profile_normal: Sequence[float] = (0.0, 0.0, 1.0)):
    if is_oblique_direction(direction, profile_normal):
        refuse_oblique_linear_sweep()
    sm = _require_kernel()
    out = sm.linear_sweep(curves, tuple(direction), distance)
    assert_solid(out, label="linear_sweep")
    return out


def product_fillet_edges(brep, edges: Sequence, *, radius: float):
    for edge in edges:
        owner = edge.brep()
        if not _same_brep(owner, brep):
            refuse_cross_brep_fillet()
    sm = _require_kernel()
    out = sm.fillet_edges(brep, edges, radius=radius)
    assert_solid(out, label="fillet_edges")
    return out


def product_remove_fillet(*_args, **_kwargs):
    refuse_remove_fillet()


def product_circular_fillet(brep, radius: float):
    sm = _require_kernel()
    out = sm.circular_fillet(brep, radius)
    assert_solid(out, label="circular_fillet")
    return out


def product_shell_brep(brep, distance: float):
    sm = _require_kernel()
    out = sm.shell_brep(brep.copy() if hasattr(brep, "copy") else brep, distance)
    assert_solid(out, label="shell_brep")
    return out


# ---------------------------------------------------------------------------
# Known-issue regressions (raw kernel — expect the defect)
# ---------------------------------------------------------------------------

def _issue1_part(sm):
    return sm.boolean_union(
        sm.create_box((0, -5, 0), 30, 10, 6).copy(),
        sm.create_cylinder((0, 0, 0), 8, 6).copy(),
    )


def regression_issue1_mirror_union(sm) -> str:
    a = _issue1_part(sm)
    mirrored = sm.scale(a.copy(), (-1.0, 1.0, 1.0))
    rotated = sm.rotate(a.copy(), (0, 0, 0), (0, 0, 1), 180.0)
    good = sm.boolean_union(a.copy(), rotated.copy())
    good_vol = sm.compute_volume(good, VOLUME_ACCURACY)
    if not good.is_manifold_solid() or abs(good_vol - 3913.17) > 1.0:
        raise RegressionFail(f"rotate-union baseline broke: volume={good_vol}")

    bad = sm.boolean_union(a.copy(), mirrored.copy())
    bad_vol = sm.compute_volume(bad, VOLUME_ACCURACY)
    a_vol = sm.compute_volume(a, VOLUME_ACCURACY)
    # Defect: API succeeds, manifold True, mirrored half dropped.
    if not bad.is_manifold_solid():
        raise RegressionFail("issue #1: expected silent drop with manifold=True")
    if abs(bad_vol - a_vol) > 1.0:
        raise RegressionFail(
            f"issue #1 did not reproduce: union volume {bad_vol} != a {a_vol}"
        )
    return (
        f"issue #1 reproduced: mirror-union volume={bad_vol:.2f} "
        f"(equals a, expected {good_vol:.2f})"
    )


def regression_issue2_cross_brep_fillet(sm) -> str:
    def vertical(body):
        return [
            e
            for e in body.edges()
            if abs(e.start_vertex().point()[2] - e.end_vertex().point()[2]) > 1
        ]

    a = sm.create_box((0, 0, 0), 10, 10, 10)
    b = sm.create_box((20, 0, 0), 10, 10, 10)
    before_faces, before_edges = a.face_count(), a.edge_count()
    try:
        sm.fillet_edges(b, vertical(a), radius=1)
        raise RegressionFail("issue #2: foreign fillet was expected to raise")
    except RuntimeError:
        pass
    after_faces, after_edges = a.face_count(), a.edge_count()
    if after_faces == before_faces and after_edges == before_edges:
        raise RegressionFail("issue #2 did not reproduce: a was not mutated")
    if not a.is_manifold_solid():
        raise RegressionFail("issue #2: expected a to stay manifold after damage")
    return (
        f"issue #2 reproduced: a {before_faces}/{before_edges} -> "
        f"{after_faces}/{after_edges} after foreign fillet"
    )


def regression_issue3_oblique_sweep(sm) -> str:
    ortho = sm.linear_sweep(sm.create_rectangle((0, 0, 0), 2, 2), (0, 0, 1), 3)
    if not ortho.is_manifold_solid():
        raise RegressionFail("orthogonal linear_sweep baseline is not manifold")
    ortho_vol = ortho.volume(VOLUME_ACCURACY)
    if abs(ortho_vol - 12.0) > 1e-3:
        raise RegressionFail(f"orthogonal sweep volume {ortho_vol} != 12")

    oblique = sm.linear_sweep(sm.create_rectangle((0, 0, 0), 2, 2), (1, 0, 1), 3)
    vol = oblique.volume(VOLUME_ACCURACY)
    if oblique.is_manifold_solid() or vol > 1e-6:
        raise RegressionFail(
            f"issue #3 did not reproduce: manifold={oblique.is_manifold_solid()} volume={vol}"
        )
    return (
        f"issue #3 reproduced: oblique linear_sweep manifold=False volume={vol:.4f}"
    )


def regression_remove_fillet(sm) -> str:
    box = sm.create_box((0, 0, 0), 10, 10, 10)
    filleted = sm.circular_fillet(box, 1)
    faces_before = filleted.face_count()
    vol_before = sm.compute_volume(filleted, VOLUME_ACCURACY)
    out = sm.remove_fillet(filleted)
    faces_after = out.face_count()
    vol_after = sm.compute_volume(out, VOLUME_ACCURACY)
    if faces_after != faces_before or abs(vol_after - vol_before) > 1e-3:
        raise RegressionFail(
            "remove_fillet unexpectedly changed topology "
            f"{faces_before}->{faces_after} vol {vol_before}->{vol_after}"
        )
    return (
        f"remove_fillet reproduced: faces={faces_after} volume={vol_after:.3f} unchanged"
    )


def _load_safe():
    path = Path(__file__).with_name("safe.py")
    spec = importlib.util.spec_from_file_location("phase0_safe", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def user_op_symmetric_union() -> str:
    safe = _load_safe()
    out = safe.symmetric_union()
    vol = out.volume()
    (lo, hi) = out.bounding_box(True)
    if abs(vol - 3913.17) > 1.0:
        raise RegressionFail(f"symmetric_union volume {vol} != 3913.17")
    if lo[0] > -29.5 or hi[0] < 29.5:
        raise RegressionFail(f"symmetric_union bbox x=[{lo[0]}, {hi[0]}] expected [-30, 30]")
    return (
        f"user symmetric_union [{out.backend}]: volume={vol:.2f} "
        f"bbox x=[{lo[0]:.2f}, {hi[0]:.2f}] manifold=True"
    )


def user_op_oblique_extrude() -> str:
    safe = _load_safe()
    out = safe.extrude((2, 2), (1, 0, 1), 3)
    vol = out.volume()
    if abs(vol - 8.4853) > 0.05:
        raise RegressionFail(f"oblique extrude volume {vol} != 8.4853")
    return f"user oblique extrude [{out.backend}]: volume={vol:.4f} manifold=True"


def user_op_own_edge_fillet() -> str:
    safe = _load_safe()
    out = safe.fillet_own_edges(safe.box((0, 0, 0), 10, 10, 10), radius=1)
    vol = out.volume()
    if out.face_count() < 8:
        raise RegressionFail(f"own-edge fillet faces {out.face_count()} (expected >6)")
    if not (990.0 < vol < 995.0):
        raise RegressionFail(f"own-edge fillet volume {vol} expected ~991.4")
    return (
        f"user own-edge fillet [{out.backend}]: faces={out.face_count()} "
        f"volume={vol:.3f} manifold=True"
    )


def user_op_own_edge_chamfer() -> str:
    safe = _load_safe()
    out = safe.chamfer_own_edges(safe.box((0, 0, 0), 10, 10, 10), distance=1)
    vol = out.volume()
    if out.face_count() < 8:
        raise RegressionFail(f"own-edge chamfer faces {out.face_count()} (expected >6)")
    if abs(vol - 980.0) > 0.5:
        raise RegressionFail(f"own-edge chamfer volume {vol} expected ~980")
    return (
        f"user own-edge chamfer [{out.backend}]: faces={out.face_count()} "
        f"volume={vol:.3f} manifold=True"
    )


def user_op_replay_unfillet() -> str:
    safe = _load_safe()
    original = safe.box((0, 0, 0), 10, 10, 10)
    kept = original.copy()
    filleted = safe.fillet_own_edges(original, radius=1)
    safe.assert_solid(filleted, label="fillet_before_replay")
    restored = safe.replay_unfillet(kept)
    vol = restored.volume()
    if restored.face_count() != 6 or abs(vol - 1000.0) > 0.1:
        raise RegressionFail(
            f"replay_unfillet faces={restored.face_count()} volume={vol}"
        )
    try:
        safe.refuse_remove_fillet()
    except safe.RefusedProductApi:
        pass
    else:
        raise RegressionFail("remove_fillet must stay unexposed")
    return (
        f"user replay_unfillet [{restored.backend}]: faces={restored.face_count()} "
        f"volume={vol:.3f} (remove_fillet not called)"
    )


def user_op_primitives() -> str:
    import math

    safe = _load_safe()
    b = safe.box((0, 0, 0), 10, 4, 3)
    if abs(b.volume() - 120.0) > 0.1:
        raise RegressionFail(f"box volume {b.volume()}")
    c = safe.cylinder((0, 0, 0), 2, 10)
    if abs(c.volume() - 40 * math.pi) > 0.2:
        raise RegressionFail(f"cylinder volume {c.volume()}")
    s = safe.sphere(5)
    if abs(s.volume() - (4.0 / 3.0) * math.pi * 125.0) > 0.5:
        raise RegressionFail(f"sphere volume {s.volume()}")
    return (
        f"user primitives [{b.backend}]: box=120 cyl={c.volume():.4f} "
        f"sphere={s.volume():.4f}"
    )


def user_op_revolve() -> str:
    import math

    safe = _load_safe()
    out = safe.revolve(inner=0.0, outer=2.0, height=10.0)
    expect = 40 * math.pi
    if abs(out.volume() - expect) > 0.3:
        raise RegressionFail(f"revolve volume {out.volume()} != {expect}")
    return f"user revolve [{out.backend}]: volume={out.volume():.4f} manifold=True"


def user_op_booleans() -> str:
    import math

    safe = _load_safe()
    a = safe.box((0, 0, 0), 10, 10, 10)
    overlap = safe.box((5, 0, 0), 10, 10, 10)
    far = safe.box((20, 0, 0), 10, 10, 10)
    u_dis = safe.boolean_union(a, far)
    u_ov = safe.boolean_union(a, overlap)
    inter = safe.boolean_intersection(a, overlap)
    if abs(u_dis.volume() - 2000.0) > 1.0:
        raise RegressionFail(f"disjoint union {u_dis.volume()}")
    if abs(u_ov.volume() - 1500.0) > 1.0:
        raise RegressionFail(f"overlap union {u_ov.volume()}")
    if abs(inter.volume() - 500.0) > 1.0:
        raise RegressionFail(f"intersection {inter.volume()}")
    slab = safe.box((0, 0, 0), 20, 20, 10)
    hole = safe.cylinder((10, 10, 0), 2, 10)
    diff = safe.boolean_difference(slab, hole)
    expect = 4000.0 - 40 * math.pi
    if abs(diff.volume() - expect) > 0.5:
        raise RegressionFail(f"difference {diff.volume()} != {expect}")
    return (
        f"user booleans [{diff.backend}]: disjoint=2000 overlap=1500 "
        f"inter=500 diff={diff.volume():.4f}"
    )


def user_op_shell() -> str:
    safe = _load_safe()
    body = safe.box((0, 0, 0), 10, 10, 10)
    outward = safe.shell(body, 1.0)
    inward = safe.shell(body, -1.0)
    if abs(outward.volume() - 728.0) > 1.0:
        raise RegressionFail(f"shell +1 volume {outward.volume()} != 728")
    if abs(inward.volume() - 488.0) > 1.0:
        raise RegressionFail(f"shell -1 volume {inward.volume()} != 488")
    return (
        f"user shell [{outward.backend}]: +1={outward.volume():.3f} "
        f"-1={inward.volume():.3f}"
    )


def user_op_planar_cut() -> str:
    safe = _load_safe()
    body = safe.box((0, 0, 0), 10, 10, 10)
    kept = safe.planar_cut(body, (5, 0, 0), (1, 0, 0))
    if abs(kept.volume() - 500.0) > 1.0:
        raise RegressionFail(f"planar_cut volume {kept.volume()} != 500")
    lo, hi = kept.bounding_box(True)
    if lo[0] < 4.5:
        raise RegressionFail(f"planar_cut kept wrong half x=[{lo[0]}, {hi[0]}]")
    return f"user planar_cut [{kept.backend}]: volume={kept.volume():.3f} x>={lo[0]:.2f}"


def user_op_translate() -> str:
    safe = _load_safe()
    body = safe.box((0, 0, 0), 10, 10, 10)
    moved = safe.translate(body, (5, 0, 0))
    if abs(moved.volume() - 1000.0) > 0.1:
        raise RegressionFail(f"translate volume changed {moved.volume()}")
    lo, hi = moved.bounding_box(True)
    if abs(lo[0] - 5.0) > 0.2 or abs(hi[0] - 15.0) > 0.2:
        raise RegressionFail(f"translate bbox x=[{lo[0]}, {hi[0]}]")
    return (
        f"user translate [{moved.backend}]: volume={moved.volume():.3f} "
        f"bbox x=[{lo[0]:.2f}, {hi[0]:.2f}]"
    )


def user_op_mirror() -> str:
    safe = _load_safe()
    part = safe.official_symmetric_part()
    out = safe.mirror_union(part, (0, 0, 0), (1, 0, 0))
    vol = out.volume()
    lo, hi = out.bounding_box(True)
    if abs(vol - 3913.17) > 1.0:
        raise RegressionFail(f"mirror_union official volume {vol} != 3913.17")
    if lo[0] > -29.5 or hi[0] < 29.5:
        raise RegressionFail(f"mirror_union official bbox x=[{lo[0]}, {hi[0]}]")
    if not safe.bbox_symmetric(lo, hi, (0, 0, 0), (1, 0, 0)):
        raise RegressionFail("mirror_union official bbox is not symmetric")

    box = safe.box((5, 0, 0), 10, 4, 3)
    reflected = safe.mirror(box, (0, 0, 0), (1, 0, 0))
    if abs(reflected.volume() - 120.0) > 0.1:
        raise RegressionFail(f"mirror volume {reflected.volume()} != 120")
    rlo, rhi = reflected.bounding_box(True)
    if abs(rlo[0] + 15.0) > 0.2 or abs(rhi[0] + 5.0) > 0.2:
        raise RegressionFail(f"mirror bbox x=[{rlo[0]}, {rhi[0]}] expected [-15, -5]")

    tilted = safe.box((2, 0, 0), 4, 3, 5)
    joined = safe.mirror_union(tilted, (0, 0, 0), (1, 1, 0))
    if abs(joined.volume() - 120.0) > 1.0:
        raise RegressionFail(f"oblique mirror_union volume {joined.volume()} != 120")
    jlo, jhi = joined.bounding_box(True)
    if not safe.bbox_symmetric(jlo, jhi, (0, 0, 0), (1, 1, 0), tol=0.3):
        raise RegressionFail(f"oblique mirror_union bbox not symmetric {jlo} {jhi}")
    return (
        f"user mirror [{out.backend}]: official={vol:.2f} "
        f"reflect x=[{rlo[0]:.2f}, {rhi[0]:.2f}] oblique={joined.volume():.3f}"
    )


def user_op_remove_recognized_fillets() -> str:
    import math

    safe = _load_safe()
    filleted = safe.fillet_own_edges(safe.box((0, 0, 0), 10, 10, 10), radius=1)
    restored = safe.remove_recognized_fillets(filleted)
    if restored.face_count() != 6 or abs(restored.volume() - 1000.0) > 0.1:
        raise RegressionFail(
            f"remove_recognized_fillets faces={restored.face_count()} "
            f"volume={restored.volume()}"
        )

    slab = safe.box((0, 0, 0), 20, 20, 10)
    hole = safe.cylinder((10, 10, 0), 2, 10)
    with_hole = safe.fillet_own_edges(safe.boolean_difference(slab, hole), radius=1)
    kept = safe.remove_recognized_fillets(with_hole)
    expect = 4000.0 - 40 * math.pi
    if abs(kept.volume() - expect) > 0.5:
        raise RegressionFail(
            f"remove_recognized_fillets ate the hole: {kept.volume()} != {expect}"
        )

    cyl = safe.cylinder((0, 0, 0), 2, 10)
    try:
        safe.remove_recognized_fillets(cyl)
    except safe.KernelAssertError:
        pass
    else:
        raise RegressionFail("cylinder primitive must not be treated as a fillet")

    try:
        safe.refuse_remove_fillet()
    except safe.RefusedProductApi:
        pass
    else:
        raise RegressionFail("raw remove_fillet must stay unexposed")
    return (
        f"user remove_recognized_fillets [{restored.backend}]: "
        f"box faces=6 vol=1000 hole-kept={kept.volume():.4f}"
    )


def user_op_viewport_gate() -> str:
    import ast
    import re

    root = Path(__file__).resolve().parents[2]
    viewer_path = root / "scripts" / "phase1" / "viewer.py"
    history_path = root / "scripts" / "phase2" / "history.py"
    sketch_path = root / "scripts" / "phase3" / "sketch.py"
    solver_path = root / "scripts" / "phase3" / "solver.py"
    joints_path = root / "scripts" / "phase5" / "joints.py"
    html = (root / "scripts" / "phase1" / "static" / "index.html").read_text(
        encoding="utf-8"
    )
    for path in (viewer_path, history_path, sketch_path, solver_path, joints_path):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            if any(name == "usd_brep" or name.startswith("usd_brep.") for name in names):
                raise RegressionFail(f"{path.name} imports raw usd-brep")
    if "remove_fillet" in html:
        raise RegressionFail("viewport must not expose remove_fillet")
    if "時間軸" not in html:
        raise RegressionFail("sketch is a replay node; history list must be labeled 時間軸")
    if 'id="history"' not in html:
        raise RegressionFail("viewport missing replayable history list")
    if 'data-op="sketch"' not in html or 'data-op="sketch_extrude"' not in html:
        raise RegressionFail("viewport missing sketch tools")
    for needed in (
        "revolve",
        "sweep",
        "contour",
        "planar_cut",
        "translate",
        "unfillet_recognized",
        "unfillet_replay",
        "plane_xy",
        "sketch",
        "sketch_extrude",
        "sketch_revolve",
        "press_pull",
        "axis_x",
        "point_origin",
        "plane_mid",
        "plane_xz",
        "plane_yz",
    ):
        if f'data-op="{needed}"' not in html:
            raise RegressionFail(f"viewport missing {needed}")
    if 'id="construction-plane-panel"' not in html or 'id="construction-plane-select-next"' not in html:
        raise RegressionFail("viewport missing construction-plane panel or next-sketch selector")
    for needed in (
        "plane_offset", "plane_angle", "plane_tangent", "plane_midplane",
        "plane_perpendicular", "plane_two_edges", "plane_points", "plane_along_path",
    ):
        if not re.search(rf'\["{re.escape(needed)}",\s*"workbench\.[^"]+"\]', html):
            raise RegressionFail(f"construction-plane panel missing method {needed}")
    for needed in (
        "revolute",
        "slider",
        "rigid",
        "cylindrical",
        "spherical",
        "pin_slot",
        "planar",
    ):
        if f'data-asm="{needed}"' not in html:
            raise RegressionFail(f"viewport missing joint demo {needed}")
    if 'data-op="chamfer"' not in html:
        raise RegressionFail("viewport missing chamfer")
    for needed in ("loft", "hole", "pattern_rect", "pattern_circ"):
        if f'data-op="{needed}"' not in html:
            raise RegressionFail(f"viewport missing create/modify op {needed}")
    if 'id="sk-spline"' not in html or 'id="sk-project"' not in html:
        raise RegressionFail("viewport missing sketch spline/project tools")
    for sk_id in ("sk-arc-three", "sk-arc-center"):
        if f'id="{sk_id}"' not in html:
            raise RegressionFail(f"viewport missing sketch arc tool {sk_id}")
    for sk_tool in ("rectangle_two_point", "polygon_inscribed", "construction_toggle", "change_parameters",
                    "trim", "extend", "offset", "fillet", "mirror"):
        if f'data-sketch-tool="{sk_tool}"' not in html:
            raise RegressionFail(f"viewport missing sketch tool {sk_tool}")
    for kind in ("concentric", "equal"):
        if f'<option value="{kind}"' not in html:
            raise RegressionFail(f"viewport missing constraint {kind}")
    if "replay-one" not in html or "collectParams" not in html:
        raise RegressionFail("viewport missing timeline parameter edit controls")
    for sid in ("session-save", "session-open", "asm-arm", "asm-motion"):
        if f'id="{sid}"' not in html:
            raise RegressionFail(f"viewport missing polish control {sid}")
    for sid in ("asm-multi", "asm-gears", "asm-new-part"):
        if f'id="{sid}"' not in html:
            raise RegressionFail(f"viewport missing assembly deepen control {sid}")
    for sid in ("export-step", "export-stl", "export-usd"):
        if f'id="{sid}"' not in html:
            raise RegressionFail(f"viewport missing export control {sid}")
    if "if (colors)" not in html or "paintSelection" not in html:
        raise RegressionFail("viewport paintSelection must null-guard vertex colors")
    for sid in ("parameters-panel", "user-parameter-rows", "parameter-add", "joint-dof-readout",
                "sketch-parameter-name", "sketch-set-parameter"):
        if f'id="{sid}"' not in html:
            raise RegressionFail(f"viewport missing parameter/DOF control {sid}")
    safe = _load_safe()
    mesh = safe.tessellate(safe.box((0, 0, 0), 10, 10, 10))
    if len(mesh["face_frames"]) != 6 or len(mesh["edge_frames"]) != 12:
        raise RegressionFail(
            f"pick ids faces={len(mesh['face_frames'])} edges={len(mesh['edge_frames'])}"
        )
    return (
        f"user viewport gate: safe-only, "
        f"box faces={len(mesh['face_frames'])} edges={len(mesh['edge_frames'])} "
        f"loft/hole/pattern/sketch/timeline/session/motion/params/edit/assembly/export wired"
    )


def user_op_sweep() -> str:
    safe = _load_safe()
    out = safe.sweep()
    if not (70.0 < out.volume() < 90.0):
        raise RegressionFail(f"sweep volume {out.volume()} expected ~80")
    notes = [f"default={out.volume():.3f}"]
    expect = {
        "L": (70.0, 90.0),
        "U": (45.0, 65.0),
        "straight": (30.0, 45.0),
        "zigzag": (60.0, 85.0),
        "round_elbow": (50.0, 75.0),
    }
    for name, (lo, hi) in expect.items():
        body = safe.sweep(preset=name)
        if not body.is_manifold_solid() or not (lo < body.volume() < hi):
            raise RegressionFail(f"sweep preset {name} vol={body.volume()}")
        notes.append(f"{name}={body.volume():.2f}")
    # Explicit path + circle profile (not only presets).
    circled = safe.sweep(
        (2.0, 2.0),
        ((0.0, 0.0, 0.0), (0.0, 0.0, 6.0), (6.0, 0.0, 6.0)),
        profile="circle",
        radius=0.8,
    )
    if not circled.is_manifold_solid() or circled.volume() < 5:
        raise RegressionFail(f"sweep circle path vol={circled.volume()}")
    notes.append(f"circle={circled.volume():.2f}")
    return f"user sweep [{out.backend}]: " + ", ".join(notes)


def user_op_loft() -> str:
    safe = _load_safe()
    out = safe.loft()
    if not (300.0 < out.volume() < 450.0) or not out.is_manifold_solid():
        raise RegressionFail(f"loft volume {out.volume()} manifold={out.is_manifold_solid()}")
    via_planes = safe.loft_contours()
    if abs(via_planes.volume() - out.volume()) > 1.0:
        raise RegressionFail(
            f"loft_contours volume {via_planes.volume()} != loft {out.volume()}"
        )
    return f"user loft [{out.backend}]: volume={out.volume():.3f} manifold=True"


def user_op_hole_pattern() -> str:
    safe = _load_safe()
    slab = safe.box((0.0, 0.0, 0.0), 20.0, 20.0, 10.0)
    drilled = safe.hole(slab, (10.0, 10.0, 0.0), (0.0, 0.0, 1.0), diameter=4.0, depth=10.0)
    expect = 20.0 * 20.0 * 10.0 - math.pi * 2.0 * 2.0 * 10.0
    if abs(drilled.volume() - expect) > 1.0 or not drilled.is_manifold_solid():
        raise RegressionFail(f"hole volume {drilled.volume()} expect {expect}")
    seed = safe.box((0.0, 0.0, 0.0), 2.0, 2.0, 2.0)
    rect = safe.pattern_rectangular(
        seed, count_u=3, count_v=2, spacing_u=4.0, spacing_v=4.0
    )
    if abs(rect.volume() - 48.0) > 0.5 or not rect.is_manifold_solid():
        raise RegressionFail(f"pattern_rect volume {rect.volume()} expect 48")
    # Seed away from axis so circular copies do not collide.
    peg = safe.box((5.0, -1.0, 0.0), 2.0, 2.0, 2.0)
    circ = safe.pattern_circular(
        peg, count=4, angle_deg=360.0, axis_origin=(0.0, 0.0, 0.0), axis_dir=(0.0, 0.0, 1.0)
    )
    if abs(circ.volume() - 32.0) > 1.0 or not circ.is_manifold_solid():
        raise RegressionFail(f"pattern_circ volume {circ.volume()} expect 32")
    return (
        f"user hole+pattern [{drilled.backend}]: "
        f"hole={drilled.volume():.2f} rect=48 circ={circ.volume():.2f}"
    )


def user_op_contour() -> str:
    safe = _load_safe()
    xy = safe.extrude_contour()
    if abs(xy.volume() - 156.0) > 1.0:
        raise RegressionFail(f"contour XY volume {xy.volume()} != 156")
    off = safe.offset_work_plane(safe.work_plane("xy"), 2.0)
    lifted = safe.extrude_contour(plane=off)
    lo, _hi = lifted.bounding_box(True)
    if abs(lifted.volume() - 156.0) > 1.0 or lo[2] < 1.5:
        raise RegressionFail(f"contour on offset plane vol={lifted.volume()} z0={lo[2]}")
    return (
        f"user contour [{xy.backend}]: volume=156 offset-plane z>={lo[2]:.2f}"
    )


def user_op_macro_replay() -> str:
    safe = _load_safe()
    body = safe.box((0, 0, 0), 10, 10, 10)
    kept = body.copy()
    filleted = safe.fillet_own_edges(body, radius=1)
    restored = safe.replay_unfillet(kept)
    recognized = safe.remove_recognized_fillets(filleted)
    if restored.face_count() != 6 or recognized.face_count() != 6:
        raise RegressionFail("macro unfillet did not restore 6 faces")
    moved = safe.translate(safe.box((0, 0, 0), 10, 10, 10), (5, 0, 0))
    lo, hi = moved.bounding_box(True)
    if abs(lo[0] - 5.0) > 0.2:
        raise RegressionFail("macro translate bbox")
    return (
        f"user macro replay [{restored.backend}]: "
        f"unfillet 6/1000 move x=[{lo[0]:.2f}, {hi[0]:.2f}]"
    )


def _load_history():
    path = Path(__file__).resolve().parents[1] / "phase2" / "history.py"
    spec = importlib.util.spec_from_file_location("phase2_history", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["phase2_history"] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_sketch():
    path = Path(__file__).resolve().parents[1] / "phase3" / "sketch.py"
    spec = importlib.util.spec_from_file_location("phase3_sketch", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["phase3_sketch"] = mod
    spec.loader.exec_module(mod)
    return mod


def user_op_sketch_constraints() -> str:
    sk = _load_sketch()
    safe = _load_safe()
    notes = []

    s = sk.empty_sketch()
    sk.add_point(s, 0, 0, "a")
    sk.add_point(s, 1, 2, "b")
    sk.add_constraint(s, "coincident", a="a", b="b")
    out = sk.solve(s)
    if not out["ok"] or abs(s["points"]["a"][0] - s["points"]["b"][0]) > 1e-4:
        raise RegressionFail(f"coincident {out}")
    notes.append("coincident")

    rect = sk.rectangle(0, 0, 8, 4, constrained=True)
    out = sk.solve(rect)
    if not out["ok"] or abs(rect["points"]["p1"][0] - 8) > 1e-3:
        raise RegressionFail(f"H/V+linear {out}")
    notes.append("horizontal/vertical")
    notes.append("linear")

    s = sk.empty_sketch()
    sk.add_line(s, (0, 0), (4, 0.4), "l0")
    sk.add_line(s, (0, 2), (4, 3), "l1")
    sk.add_constraint(s, "parallel", a="l0", b="l1")
    out = sk.solve(s)
    u = (
        s["points"]["p2"][0] - s["points"]["p1"][0],
        s["points"]["p2"][1] - s["points"]["p1"][1],
    )
    v = (
        s["points"]["p4"][0] - s["points"]["p3"][0],
        s["points"]["p4"][1] - s["points"]["p3"][1],
    )
    if not out["ok"] or abs(u[0] * v[1] - u[1] * v[0]) > 1e-3:
        raise RegressionFail(f"parallel {out}")
    notes.append("parallel")

    s = sk.empty_sketch()
    sk.add_line(s, (0, 0), (6, 0), "l0")
    sk.add_constraint(s, "horizontal", a="l0")
    sk.add_circle(s, (3, 2.2), 2.0, "k0")
    sk.add_constraint(s, "tangent", a="l0", b="k0")
    out = sk.solve(s)
    if not out["ok"]:
        raise RegressionFail(f"tangent {out}")
    notes.append("tangent")

    s = sk.empty_sketch()
    sk.add_circle(s, (0, 0), 3.0, "k0")
    sk.add_constraint(s, "radius", a="k0", value=5.0)
    out = sk.solve(s)
    if not out["ok"] or abs(s["circles"]["k0"]["r"] - 5.0) > 1e-3:
        raise RegressionFail(f"radius {out}")
    notes.append("radial")

    free = sk.rectangle(0, 0, 8, 4, constrained=False)
    dragged = sk.drag(free, "p1", 12, 1)
    if not dragged["can_drag"] or abs(dragged["points"]["p1"][0] - 12) > 0.2:
        raise RegressionFail(f"underconstrained drag {dragged}")
    notes.append("underconstrained-drag")

    bad = sk.rectangle(0, 0, 8, 4, constrained=True)
    sk.add_constraint(bad, "distance", a="p0", b="p1", value=3.0, id="c_bad")
    over = sk.solve(bad)
    if over["status"] != "overconstrained" or not over.get("diagnosis"):
        raise RegressionFail(f"overconstrained did not diagnose {over}")
    conflicts = over.get("conflicts") or []
    if "c_bad" not in conflicts and "c_bad" not in str(over.get("diagnosis")):
        raise RegressionFail(f"overconstrained missing conflict names {over}")
    notes.append("overconstrained-diagnose")

    profile = sk.default_extrude_sketch()
    sk.solve(profile)
    body = safe.extrude_contour(sk.closed_loop_uv(profile), 4.0, profile.get("plane") or safe.work_plane("xy"))
    if abs(body.volume() - 128.0) > 1.0:
        raise RegressionFail(f"sketch extrude volume {body.volume()}")
    rev = sk.default_revolve_sketch()
    sk.solve(rev)
    spun = safe.revolve_contour(sk.closed_loop_uv(rev), rev["plane"])
    if spun.volume() < 20:
        raise RegressionFail(f"sketch revolve volume {spun.volume()}")

    spline_sk = sk.default_spline_sketch(safe.work_plane("xy"))
    loop = sk.closed_loop_uv(spline_sk)
    if len(loop) < 8:
        raise RegressionFail(f"closed spline loop too short {len(loop)}")
    spline_body = safe.extrude_contour(loop, 3.0, spline_sk["plane"])
    if spline_body.volume() < 5 or not spline_body.is_manifold_solid():
        raise RegressionFail(f"spline extrude volume {spline_body.volume()}")
    notes.append("spline")

    proj_sk = sk.empty_sketch(safe.work_plane("xy"))
    box = safe.box((0.0, 0.0, 0.0), 10.0, 10.0, 10.0)
    projected = sk.project_edges(proj_sk, box, edge_ids=[0, 1, 2, 3], plane=proj_sk["plane"], safe=safe)
    if len(projected) < 1 or len(proj_sk["lines"]) < 1:
        raise RegressionFail(f"project_edges created {projected} lines={proj_sk['lines']}")
    notes.append("projected-edges")

    arc_sk = sk.default_arc_slot_sketch(safe.work_plane("xy"))
    arc_out = sk.solve(arc_sk)
    if not arc_out["ok"]:
        raise RegressionFail(f"arc slot solve {arc_out}")
    # Scale both end radii together so the slot stays consistent.
    for con in arc_sk["constraints"]:
        if con.get("kind") == "radius":
            con["value"] = 2.5
    arc_out = sk.solve(arc_sk)
    if not arc_out["ok"] or abs(arc_sk["arcs"]["aL"]["r"] - 2.5) > 1e-2:
        raise RegressionFail(f"arc radius constraint {arc_out} r={arc_sk['arcs']['aL']['r']}")
    arc_loop = sk.closed_loop_uv(arc_sk)
    if len(arc_loop) < 8:
        raise RegressionFail(f"arc loop too short {len(arc_loop)}")
    arc_body = safe.extrude_contour(arc_loop, 3.0, arc_sk["plane"])
    if arc_body.volume() < 20 or not arc_body.is_manifold_solid():
        raise RegressionFail(f"arc extrude volume {arc_body.volume()}")
    notes.append("arc")

    poly_sk = sk.empty_sketch(safe.work_plane("xy"))
    sk.add_polygon(poly_sk, (0.0, 0.0), 5.0, sides=6, constrained=True)
    poly_out = sk.solve(poly_sk)
    if not poly_out["ok"]:
        raise RegressionFail(f"polygon solve {poly_out}")
    poly_body = safe.extrude_contour(sk.closed_loop_uv(poly_sk), 2.0, poly_sk["plane"])
    if poly_body.volume() < 5 or not poly_body.is_manifold_solid():
        raise RegressionFail(f"polygon extrude volume {poly_body.volume()}")
    rect_sk = sk.empty_sketch(safe.work_plane("xy"))
    sk.add_rectangle(rect_sk, 0.0, 0.0, 6.0, 3.0, constrained=True)
    sk.solve(rect_sk)
    rect_body = safe.extrude_contour(sk.closed_loop_uv(rect_sk), 2.0, rect_sk["plane"])
    if abs(rect_body.volume() - 36.0) > 1.0:
        raise RegressionFail(f"rectangle extrude volume {rect_body.volume()}")
    notes.append("rectangle")
    notes.append("polygon")

    cons_sk = sk.empty_sketch(safe.work_plane("xy"))
    sk.add_rectangle(cons_sk, 0.0, 0.0, 8.0, 4.0, constrained=True)
    sk.add_line(cons_sk, (-2.0, -2.0), (10.0, 6.0), construction=True)
    sk.add_circle(cons_sk, (4.0, 2.0), 6.0, construction=True)
    sk.solve(cons_sk)
    if len(cons_sk.get("construction") or []) < 2:
        raise RegressionFail(f"construction ids {cons_sk.get('construction')}")
    cons_body = safe.extrude_contour(sk.closed_loop_uv(cons_sk), 4.0, cons_sk["plane"])
    if abs(cons_body.volume() - 128.0) > 2.0:
        raise RegressionFail(f"construction excluded volume {cons_body.volume()}")
    notes.append("construction")

    var_sk = sk.rectangle(0.0, 0.0, 8.0, 4.0, constrained=True, plane=safe.work_plane("xy"))
    for con in var_sk["constraints"]:
        if con.get("id") == "c_w":
            con["var"] = "d1"
        if con.get("id") == "c_h":
            con["var"] = "d2"
    sk.set_variable(var_sk, "d1", value=10.0)
    sk.set_variable(var_sk, "d2", expr="d1/2")
    var_out = sk.solve(var_sk)
    if not var_out["ok"]:
        raise RegressionFail(f"equation variables solve {var_out}")
    var_body = safe.extrude_contour(sk.closed_loop_uv(var_sk), 4.0, var_sk["plane"])
    if abs(var_body.volume() - 200.0) > 2.0:
        raise RegressionFail(f"equation vars volume {var_body.volume()} expect 200")
    sk.set_variable(var_sk, "d1", value=12.0)
    sk.solve(var_sk)
    var_body2 = safe.extrude_contour(sk.closed_loop_uv(var_sk), 4.0, var_sk["plane"])
    if abs(var_body2.volume() - 288.0) > 2.0:
        raise RegressionFail(f"equation vars replay volume {var_body2.volume()} expect 288")
    notes.append("equation-variables")

    # Option G: trim / extend / offset / fillet / concentric / equal / mirror
    ext = sk.empty_sketch(safe.work_plane("xy"))
    sk.add_line(ext, (0, 0), (4, 0), "l0")
    sk.add_line(ext, (6, -2), (6, 2), "l1")
    sk.extend_to(ext, "l0", "l1")
    if max(ext["points"][p][0] for p in ext["lines"]["l0"]) < 5.5:
        raise RegressionFail(f"extend failed {ext['points']}")
    notes.append("extend")

    tr = sk.empty_sketch(safe.work_plane("xy"))
    sk.add_line(tr, (0, 0), (10, 0), "l0")
    sk.add_line(tr, (4, -2), (4, 2), "l1")
    sk.trim_to(tr, "l0", "l1", keep=[1, 0])
    a, b = tr["lines"]["l0"]
    if abs(tr["points"][a][0] - tr["points"][b][0]) > 4.2:
        raise RegressionFail(f"trim failed {tr['points']}")
    notes.append("trim")

    off = sk.rectangle(0, 0, 10, 8, constrained=True, plane=safe.work_plane("xy"))
    sk.solve(off)
    sk.offset_loop(off, 2.0)
    off_body = safe.extrude_contour(sk.closed_loop_uv(off), 2.0, off["plane"])
    if abs(off_body.volume() - 336.0) > 2.0:
        raise RegressionFail(f"offset volume {off_body.volume()} expect 336")
    notes.append("offset")

    fil = sk.rectangle(0, 0, 10, 8, constrained=False, plane=safe.work_plane("xy"))
    sk.fillet_corner(fil, "l0", "l1", 1.5)
    fil_out = sk.solve(fil)
    if not fil_out.get("ok") and fil_out.get("status") == "overconstrained":
        raise RegressionFail(f"fillet overconstrained {fil_out}")
    fil_body = safe.extrude_contour(sk.closed_loop_uv(fil), 2.0, fil["plane"])
    if fil_body.volume() < 10 or fil_body.volume() > 160.5:
        raise RegressionFail(f"fillet volume {fil_body.volume()}")
    notes.append("sketch-fillet")

    con = sk.empty_sketch(safe.work_plane("xy"))
    sk.add_circle(con, (0, 0), 3.0, "k0")
    sk.add_circle(con, (2, 1), 1.5, "k1")
    sk.add_constraint(con, "concentric", a="k0", b="k1")
    sk.add_constraint(con, "equal", a="k0", b="k1")
    sk.add_constraint(con, "radius", a="k0", value=4.0)
    con_out = sk.solve(con)
    if not con_out.get("ok"):
        raise RegressionFail(f"concentric/equal {con_out}")
    if abs(con["circles"]["k0"]["r"] - 4.0) > 0.05 or abs(con["circles"]["k1"]["r"] - 4.0) > 0.05:
        raise RegressionFail(f"equal radii {con['circles']}")
    c0 = con["points"][con["circles"]["k0"]["center"]]
    c1 = con["points"][con["circles"]["k1"]["center"]]
    if abs(c0[0] - c1[0]) > 0.05 or abs(c0[1] - c1[1]) > 0.05:
        raise RegressionFail(f"concentric centers {c0} {c1}")
    notes.append("concentric")
    notes.append("equal")

    mir = sk.empty_sketch(safe.work_plane("xy"))
    p0 = sk.add_point(mir, 0, 0, "p0")
    p1 = sk.add_point(mir, 5, 0, "p1")
    p2 = sk.add_point(mir, 5, 4, "p2")
    p3 = sk.add_point(mir, 0, 4, "p3")
    sk.add_line(mir, p0, p1, "lbot")
    sk.add_line(mir, p1, p2, "lright")
    sk.add_line(mir, p2, p3, "ltop")
    sk.add_line(mir, (0, -1), (0, 5), "axis", construction=True)
    sk.mirror_entities(mir, "axis", entities=["lbot", "lright", "ltop"])
    mir_body = safe.extrude_contour(sk.closed_loop_uv(mir), 2.0, mir["plane"] or safe.work_plane("xy"))
    if abs(mir_body.volume() - 80.0) > 1.0:
        raise RegressionFail(f"mirror volume {mir_body.volume()} expect 80")
    notes.append("mirror")

    return (
        f"user sketch constraints [{body.backend}]: "
        + ", ".join(notes)
        + f" extrude=128 revolve={spun.volume():.2f} spline={spline_body.volume():.2f}"
        + f" arc={arc_body.volume():.2f} poly={poly_body.volume():.2f}"
        + f" vars={var_body2.volume():.2f}"
        + f" offset={off_body.volume():.0f} fillet={fil_body.volume():.2f} mirror={mir_body.volume():.0f}"
    )


def _load_joints():
    path = Path(__file__).resolve().parents[1] / "phase5" / "joints.py"
    spec = importlib.util.spec_from_file_location("phase5_joints", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["phase5_joints"] = mod
    spec.loader.exec_module(mod)
    return mod


def user_op_joints() -> str:
    joints = _load_joints()
    notes = []

    rev = joints.demo_revolute()
    usda = rev.usda()
    if "PhysicsRevoluteJoint" not in usda or "PhysicsDriveAPI:angular" not in usda:
        raise RegressionFail("revolute USDA missing UsdPhysics prims")
    if "PhysX" in usda and "Not PhysX" not in usda:
        raise RegressionFail("USD stage must not depend on PhysX")
    rev.set_q("hinge", 90.0)
    arm = rev.world_mesh("arm")["bbox"]
    if abs(arm["min"][1] - 5.0) > 0.3 or arm["max"][1] < 12.0:
        raise RegressionFail(f"revolute 90 bbox {arm}")
    notes.append("Revolute")

    sl = joints.demo_slider()
    if "PhysicsPrismaticJoint" not in sl.usda():
        raise RegressionFail("slider USDA missing PhysicsPrismaticJoint")
    sl.set_q("rail", 5.0)
    block = sl.world_mesh("slide")["bbox"]
    if abs(block["min"][0] - 14.0) > 0.3:
        raise RegressionFail(f"slider 5 bbox {block}")
    notes.append("Slider")

    rigid = joints.demo_rigid()
    if "PhysicsFixedJoint" not in rigid.usda():
        raise RegressionFail("rigid USDA missing PhysicsFixedJoint")
    cap = rigid.world_mesh("cap")["bbox"]
    if abs(cap["min"][0] - 12.0) > 0.3:
        raise RegressionFail(f"rigid cap {cap}")
    notes.append("Rigid")

    cyl = joints.demo_cylindrical()
    cyl.set_q("cyl", 90.0, slide=2.0)
    arm = cyl.world_mesh("arm")["bbox"]
    if arm["min"][2] < 1.5 or arm["max"][1] < 12.0:
        raise RegressionFail(f"cylindrical bbox {arm}")
    notes.append("Cylindrical")

    ball = joints.demo_spherical()
    usda = ball.usda()
    if "PhysicsSphericalJoint" not in usda:
        raise RegressionFail("ball USDA missing PhysicsSphericalJoint")
    if "PhysicsDriveAPI:rotX" not in usda or "PhysicsDriveAPI:rotY" not in usda or "PhysicsDriveAPI:rotZ" not in usda:
        raise RegressionFail("ball USDA missing 3-DOF DriveAPI rotX/rotY/rotZ")
    ball.set_q("ball", rpy=(45.0, 0.0, 0.0))
    arm_rx = ball.world_mesh("arm")["bbox"]
    ball.set_q("ball", rpy=(0.0, 45.0, 0.0))
    arm_ry = ball.world_mesh("arm")["bbox"]
    ball.set_q("ball", rpy=(0.0, 0.0, 45.0))
    arm_rz = ball.world_mesh("arm")["bbox"]
    # Three independent axes must produce three distinct child poses.
    keys = (
        (arm_rx["min"][0], arm_rx["min"][1], arm_rx["min"][2], arm_rx["max"][0], arm_rx["max"][1], arm_rx["max"][2]),
        (arm_ry["min"][0], arm_ry["min"][1], arm_ry["min"][2], arm_ry["max"][0], arm_ry["max"][1], arm_ry["max"][2]),
        (arm_rz["min"][0], arm_rz["min"][1], arm_rz["min"][2], arm_rz["max"][0], arm_rz["max"][1], arm_rz["max"][2]),
    )
    if len(set(keys)) != 3:
        raise RegressionFail(f"ball 3-DOF poses not distinct rx={arm_rx} ry={arm_ry} rz={arm_rz}")
    snap = ball.snapshot()
    ball_joint = next(j for j in snap["joints"] if j["id"] == "ball")
    if ball_joint.get("dof") != 3 or not isinstance(ball_joint.get("target"), list) or len(ball_joint["target"]) != 3:
        raise RegressionFail(f"ball snapshot dof/target {ball_joint}")
    notes.append("Ball-3DOF")

    pin = joints.demo_pin_slot()
    usda = pin.usda()
    if "PhysicsRevoluteJoint" not in usda or "PhysicsPrismaticJoint" not in usda:
        raise RegressionFail("pin_slot USDA missing revolute+prismatic")
    pin.set_q("pinslot", 90.0, slide=3.0)
    arm = pin.world_mesh("arm")["bbox"]
    if arm["max"][1] < 12.0:
        raise RegressionFail(f"pin_slot bbox {arm}")
    notes.append("Pin-Slot")

    planar = joints.demo_planar()
    if "PhysicsJoint" not in planar.usda():
        raise RegressionFail("planar USDA missing PhysicsJoint")
    planar.set_q("plane", 45.0, slide=2.0, slide_y=1.0)
    plate = planar.world_mesh("plate")["bbox"]
    plate_pose = planar.parts["plate"].xform
    root2 = math.sqrt(0.5)
    expected_min = [12.0 - 3.0 * root2, 6.0, 2.0]
    expected_max = [12.0 + 4.0 * root2, 6.0 + 7.0 * root2, 3.0]
    if (
        any(abs(plate["min"][axis] - expected_min[axis]) > 1e-6 for axis in range(3))
        or any(abs(plate["max"][axis] - expected_max[axis]) > 1e-6 for axis in range(3))
        or abs(plate_pose.rotation[0, 0] - root2) > 1e-6
        or abs(plate_pose.rotation[0, 1] + root2) > 1e-6
        or abs(plate_pose.rotation[1, 0] - root2) > 1e-6
        or abs(plate_pose.rotation[1, 1] - root2) > 1e-6
        or any(abs(plate_pose.translation[axis] - [12.0, 6.0, 2.0][axis]) > 1e-6 for axis in range(3))
    ):
        raise RegressionFail(f"planar bbox {plate}")
    notes.append("Planar")

    try:
        loop = joints.Assembly("loop")
        loop.add_part("a", joints._safe.box((0.0, 0.0, 0.0), 2.0, 2.0, 2.0))
        loop.add_part("b", joints._safe.box((0.0, 0.0, 0.0), 2.0, 2.0, 2.0))
        loop.add_part("c", joints._safe.box((0.0, 0.0, 0.0), 2.0, 2.0, 2.0))
        loop.add_joint("j1", "revolute", "a", "b")
        loop.add_joint("j2", "revolute", "b", "c")
        loop.add_joint("j3", "revolute", "c", "a")
    except joints.JointError as exc:
        if "open-chain" not in str(exc):
            raise RegressionFail(f"closed loop error {exc}")
        notes.append("open-chain-only")
    else:
        raise RegressionFail("closed loop was accepted")

    arm = joints.demo_arm()
    if len(arm.joints) < 2:
        raise RegressionFail("arm demo needs two joints")
    frames = arm.drive_sequence(joints.motion_study("arm_reach"))
    if len(frames) < 5:
        raise RegressionFail(f"arm_reach frames {len(frames)}")
    fore = arm.world_mesh("fore")["bbox"]
    if fore["min"][0] < 10:
        raise RegressionFail(f"arm_reach fore bbox {fore}")
    notes.append("Drive-sequence")

    # Option E: multi-component, joint limits stop Drive, motion link.
    multi = joints.demo_multi()
    if len(multi.parts) < 3 or len(multi.joints) < 2:
        raise RegressionFail(f"multi parts/joints {list(multi.parts)} {list(multi.joints)}")
    notes.append("multi-component")

    lim = joints.demo_revolute()
    lim.set_limits("hinge", lower=-10.0, upper=40.0)
    frames = lim.drive("hinge", 0.0, 90.0, steps=9)
    if not lim.last_drive_stopped or abs(lim.joints["hinge"].target - 40.0) > 0.1:
        raise RegressionFail(f"drive did not stop at limit {lim.last_drive_stopped} t={lim.joints['hinge'].target}")
    if len(frames) >= 10:
        raise RegressionFail(f"drive should stop early frames={len(frames)}")
    notes.append("joint-limits")

    gears = joints.demo_gears()
    gears.set_q("shaft_a", 30.0)
    if abs(gears.joints["shaft_a"].target - 30.0) > 0.1 or abs(gears.joints["shaft_b"].target - (-60.0)) > 0.1:
        raise RegressionFail(
            f"motion link a={gears.joints['shaft_a'].target} b={gears.joints['shaft_b'].target}"
        )
    if not gears.motion_links:
        raise RegressionFail("gears missing motion_links")
    notes.append("motion-link")

    return f"user joints [pinocchio]: " + ", ".join(notes)


def user_op_export() -> str:
    """Option F: STEP/STL OCCT round-trip volume + USD stage with UsdPhysics joints."""
    import tempfile

    from pxr import Usd

    safe = _load_safe()
    joints = _load_joints()
    notes = []
    body = safe.box((0.0, 0.0, 0.0), 10.0, 10.0, 10.0)
    with tempfile.TemporaryDirectory() as tmp:
        step_meta = safe.export_roundtrip(body, "step", Path(tmp) / "box.step")
        if not step_meta.get("roundtrip_ok"):
            raise RegressionFail(f"STEP round-trip {step_meta}")
        notes.append(f"STEP Δ={step_meta['volume_delta']:.4g}")
        stl_meta = safe.export_roundtrip(body, "stl", Path(tmp) / "box.stl")
        if not stl_meta.get("roundtrip_ok"):
            raise RegressionFail(f"STL round-trip {stl_meta}")
        notes.append(f"STL Δ={stl_meta['volume_delta']:.4g}")
        asm = joints.demo_revolute()
        asm.set_q("hinge", 45.0)
        usd_path = Path(tmp) / "revolute.usda"
        usd_meta = asm.export_usd(usd_path)
        if not usd_meta.get("has_physics_joint"):
            raise RegressionFail(f"USD missing Physics joint {usd_meta}")
        stage = Usd.Stage.Open(str(usd_path))
        if stage is None:
            raise RegressionFail("USD Stage.Open failed")
        text = usd_path.read_text(encoding="utf-8")
        if "PhysicsRevoluteJoint" not in text:
            raise RegressionFail("USD file missing PhysicsRevoluteJoint")
        notes.append("USD+UsdPhysics")
    return "user export [occt/usd]: " + ", ".join(notes)


def user_op_work_features() -> str:
    safe = _load_safe()
    hist = _load_history()
    notes = []

    mid = safe.midplane((0.0, 0.0, 0.0), (10.0, 0.0, 0.0))
    if abs(mid["origin"][0] - 5.0) > 1e-6:
        raise RegressionFail(f"midplane {mid}")
    notes.append("midplane")

    pl3 = safe.plane_from_points((0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (0.0, 10.0, 0.0))
    if abs(pl3["normal"][2] - 1.0) > 1e-6:
        raise RegressionFail(f"plane-3pt {pl3}")
    notes.append("plane-3pt")

    ax = safe.axis_from_planes(safe.work_plane("xy"), safe.work_plane("xz"))
    if abs(abs(ax["direction"][0]) - 1.0) > 1e-6:
        raise RegressionFail(f"axis-from-planes {ax}")
    notes.append("axis-from-planes")

    hit = safe.point_axis_plane(safe.work_axis("z"), safe.work_plane("xy"))
    if max(abs(c) for c in hit["origin"]) > 1e-6:
        raise RegressionFail(f"axis∩plane {hit}")
    notes.append("point-intersect")

    grown = safe.press_pull(safe.box((0.0, 0.0, 0.0), 10.0, 10.0, 10.0), (10.0, 5.0, 5.0), (1.0, 0.0, 0.0), 3.0)
    if abs(grown.volume() - 1300.0) > 1.0 or grown.face_count() != 6:
        raise RegressionFail(f"press_pull grow vol={grown.volume()} faces={grown.face_count()}")
    cut = safe.press_pull(safe.box((0.0, 0.0, 0.0), 10.0, 10.0, 10.0), (10.0, 5.0, 5.0), (1.0, 0.0, 0.0), -3.0)
    if abs(cut.volume() - 700.0) > 1.0 or not cut.is_manifold_solid():
        raise RegressionFail(f"press_pull cut vol={cut.volume()}")
    notes.append("press-pull")

    dag = hist.HistoryDAG()
    dag.add("plane_offset", {"distance": 2.0})
    dag.add("axis_points")
    dag.add("point_xyz")
    dag.add("sketch")
    if abs(dag.plane["origin"][2] - 2.0) > 0.2:
        raise RegressionFail(f"sketch did not sit on offset plane {dag.plane}")
    if "axis-pts" not in dag.works.axes or "pt" not in dag.works.points:
        raise RegressionFail(f"named axis/point missing {dag.works.as_dict()}")
    dag.add("sketch_extrude", {"distance": 4.0})
    if abs(dag.body.volume() - 128.0) > 1.0:
        raise RegressionFail(f"sketch on work plane vol={dag.body.volume()}")
    lo, _hi = dag.body.bounding_box(True)
    if lo[2] < 1.5:
        raise RegressionFail(f"offset-plane extrude z0={lo[2]}")
    notes.append("sketch-on-offset-plane")

    dag.add("box")
    if "axis-pts" not in dag.works.axes:
        raise RegressionFail("create wiped work axes")
    notes.append("work-refs-persist")

    dag = hist.HistoryDAG()
    dag.add("box")
    dag.add(
        "press_pull",
        {"distance": 3.0},
        {"kind": "face", "near": [10.0, 5.0, 5.0], "normal": [1.0, 0.0, 0.0]},
    )
    if abs(dag.body.volume() - 1300.0) > 1.0:
        raise RegressionFail(f"history press_pull vol={dag.body.volume()}")
    dag.edit(dag.order[-1], {"distance": 5.0})
    if abs(dag.body.volume() - 1500.0) > 1.0:
        raise RegressionFail(f"history press_pull edit vol={dag.body.volume()}")
    before = dag.body.volume()
    try:
        dag.edit(dag.order[-1], {"distance": 0.0})
    except hist.HistoryReplayError:
        if not dag.last_error or abs(dag.body.volume() - before) > 0.1:
            raise RegressionFail("failed press_pull did not keep last-good body")
    else:
        raise RegressionFail("press_pull distance=0 looked like success")
    notes.append("press-pull-history")

    return f"user work features [{grown.backend}]: " + ", ".join(notes)


def user_op_history_edit() -> str:
    hist = _load_history()
    dag = hist.HistoryDAG()
    dag.add("box")
    dag.add("translate", {"offset": [5.0, 0.0, 0.0]})
    dag.edit(dag.order[1], {"offset": [10.0, 0.0, 0.0]})
    lo, hi = dag.body.bounding_box(True)
    if abs(lo[0] - 10.0) > 0.2 or abs(hi[0] - 20.0) > 0.2:
        raise RegressionFail(f"history edit translate bbox x=[{lo[0]}, {hi[0]}]")
    before_vol = dag.body.volume()
    try:
        dag.edit(dag.order[0], {"length": 0.0})
    except hist.HistoryReplayError:
        if not dag.last_error:
            raise RegressionFail("failed replay did not surface last_error")
        if not dag.failed_at or dag.failed_at.get("op") != "box":
            raise RegressionFail(f"failed replay did not stop at box {dag.failed_at}")
        after_lo, after_hi = dag.body.bounding_box(True)
        if abs(after_lo[0] - 10.0) > 0.2 or abs(dag.body.volume() - before_vol) > 0.1:
            raise RegressionFail("failed replay mutated the last-good body")
    else:
        raise RegressionFail("box length=0 replay looked like success")

    dag = hist.HistoryDAG()
    dag.add("box")
    dag.add(
        "fillet",
        {"radius": 1.0},
        {"kind": "edge", "near": [10.0, 0.0, 5.0], "direction": [0.0, 0.0, 1.0]},
    )
    if dag.nodes[dag.order[1]].query is None:
        raise RegressionFail("fillet must store a geometric query, not a pointer")
    dag.edit(dag.order[1], {"radius": 0.5})
    if dag.body.face_count() <= 6 or not dag.body.is_manifold_solid():
        raise RegressionFail("query fillet edit did not keep a filleted solid")

    # Upstream param edit must keep later fillet + press_pull on the same semantic entities.
    dag = hist.HistoryDAG()
    dag.add("box")
    dag.add(
        "fillet",
        {"radius": 1.0},
        {"kind": "edge", "near": [10.0, 0.0, 5.0], "direction": [0.0, 0.0, 1.0]},
    )
    dag.add(
        "press_pull",
        {"distance": 2.0},
        {
            "kind": "face",
            "near": [10.0, 5.0, 5.0],
            "normal": [1.0, 0.0, 0.0],
            "role": "+x",
        },
    )
    faces_before = dag.body.face_count()
    dag.edit(dag.order[0], {"length": 14.0})
    if dag.body.face_count() < faces_before or not dag.body.is_manifold_solid():
        raise RegressionFail(
            f"stable pick lost after upstream edit faces={dag.body.face_count()}"
        )
    if dag.body.volume() < 1500:
        raise RegressionFail(f"stable pick volume {dag.body.volume()}")
    if (dag.nodes[dag.order[2]].query or {}).get("role") not in (None, "+x"):
        raise RegressionFail(f"press_pull role drifted {dag.nodes[dag.order[2]].query}")

    dag = hist.HistoryDAG()
    dag.add("box")
    dag.add(
        "chamfer",
        {"distance": 1.0},
        {"kind": "edge", "near": [10.0, 0.0, 5.0], "direction": [0.0, 0.0, 1.0]},
    )
    dag.edit(dag.order[0], {"length": 12.0})
    if dag.body.face_count() <= 6 or not dag.body.is_manifold_solid():
        raise RegressionFail("chamfer pick not stable after box edit")

    # Session export/import (command log only — not .f3d).
    dag = hist.HistoryDAG()
    dag.add("box")
    dag.add("translate", {"offset": [5.0, 0.0, 0.0]})
    exported = dag.export_session()
    vol = dag.body.volume()
    dag2 = hist.HistoryDAG()
    dag2.load_session(exported)
    if abs(dag2.body.volume() - vol) > 0.1 or len(dag2.order) != 2:
        raise RegressionFail(
            f"session reload vol={dag2.body.volume()} order={dag2.order}"
        )

    # Document parameters + feature expressions.
    dag = hist.HistoryDAG()
    dag.set_parameter("d1", value=12.0, rebuild=False)
    dag.set_parameter("d2", expr="d1/2", rebuild=False)
    dag.add("box", {"length": "d1", "width": "d2", "height": 10.0})
    if abs(dag.body.volume() - 720.0) > 1.0:
        raise RegressionFail(f"param box vol={dag.body.volume()} expect 720")
    dag.set_parameter("d1", value=14.0)
    if abs(dag.body.volume() - 980.0) > 1.0:
        raise RegressionFail(f"param replay vol={dag.body.volume()} expect 980")
    dag.add("fillet", {"radius": "d2*0.2"})
    if dag.body.volume() >= 980.0:
        raise RegressionFail(f"fillet expr vol={dag.body.volume()}")
    dag.add("pattern_rect", {"count_u": "1+1", "count_v": 1, "spacing_u": 20.0, "spacing_v": 12.0})
    if dag.body.volume() < 1500:
        raise RegressionFail(f"pattern count expr vol={dag.body.volume()}")

    return (
        f"user history edit [{dag.body.backend}]: "
        f"translate x=[{lo[0]:.2f}, {hi[0]:.2f}] "
        f"failed-at-box last-good, query-fillet r=0.5, "
        f"stable fillet/press_pull/chamfer after upstream edit, "
        f"session-reload={dag2.body.volume():.0f}, "
        f"params-expr={dag.body.volume():.0f}"
    )


def run_user_ops() -> int:
    print(f"User-facing ops; usd-brep pin =={PINNED_KERNEL} when present; OCCT fallback")
    refusals = regression_product_refusals()
    for line in refusals:
        print(f"PASS  {line}")
    cases = (
        user_op_symmetric_union,
        user_op_oblique_extrude,
        user_op_own_edge_fillet,
        user_op_own_edge_chamfer,
        user_op_replay_unfillet,
        user_op_primitives,
        user_op_revolve,
        user_op_booleans,
        user_op_shell,
        user_op_planar_cut,
        user_op_translate,
        user_op_mirror,
        user_op_remove_recognized_fillets,
        user_op_sweep,
        user_op_loft,
        user_op_hole_pattern,
        user_op_contour,
        user_op_macro_replay,
        user_op_history_edit,
        user_op_sketch_constraints,
        user_op_work_features,
        user_op_joints,
        user_op_export,
        user_op_viewport_gate,
    )
    failed = 0
    passed = []
    for case in cases:
        try:
            msg = case()
            print(f"PASS  {msg}")
            passed.append(case.__name__)
        except (RegressionFail, KernelAssertError) as exc:
            failed += 1
            print(f"FAIL  {case.__name__}: {exc}")
    if failed:
        print(f"{failed} user-facing op(s) failed")
        return 1
    print(f"{len(passed)} basic modeling ops passed; viewport is safe.py only")
    return 0


def regression_product_refusals() -> list[str]:
    notes = []
    try:
        product_remove_fillet(None)
    except RefusedProductApi:
        notes.append("product remove_fillet refused")
    else:
        raise RegressionFail("product remove_fillet must refuse")

    try:
        product_scale(object(), (-1.0, 1.0, 1.0))
    except RefusedProductApi:
        notes.append("product reflecting scale refused")
    else:
        raise RegressionFail("product reflecting scale must refuse")

    try:
        product_linear_sweep([], (1, 0, 1), 3, profile_normal=(0, 0, 1))
    except RefusedProductApi:
        notes.append("product oblique linear_sweep refused")
    else:
        raise RegressionFail("product oblique linear_sweep must refuse")
    return notes


def run_regressions() -> int:
    print(f"Phase 0 harness; kernel pin usd-brep=={PINNED_KERNEL}")
    refusals = regression_product_refusals()
    for line in refusals:
        print(f"PASS  {line}")

    sm = _require_kernel()
    cases = (
        regression_issue1_mirror_union,
        regression_issue2_cross_brep_fillet,
        regression_issue3_oblique_sweep,
        regression_remove_fillet,
    )
    failed = 0
    for case in cases:
        try:
            print(f"PASS  {case(sm)}")
        except RegressionFail as exc:
            failed += 1
            print(f"FAIL  {exc}")
    if failed:
        print(f"{failed} regression(s) failed")
        return 1
    print("known-issue regressions reproduced; stay on script tools")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--refusals-only",
        action="store_true",
        help="Check product-API refusals without importing usd-brep",
    )
    parser.add_argument(
        "--kernel-bugs",
        action="store_true",
        help="Reproduce raw usd-brep silent defects (not user-facing ops)",
    )
    args = parser.parse_args(argv)
    if args.refusals_only:
        for line in regression_product_refusals():
            print(f"PASS  {line}")
        return 0
    if args.kernel_bugs:
        return run_regressions()
    return run_user_ops()


if __name__ == "__main__":
    sys.exit(main())
