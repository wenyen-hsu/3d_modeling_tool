from __future__ import annotations

import base64
from concurrent.futures import ProcessPoolExecutor
import math
import multiprocessing
from pathlib import Path
import sys
from threading import Lock


_pool = None
_lock = Lock()


def _close(left, right):
    if isinstance(right, dict):
        return isinstance(left, dict) and set(left) == set(right) and all(_close(left[key], value) for key, value in right.items())
    if isinstance(right, (list, tuple)):
        return isinstance(left, (list, tuple)) and len(left) == len(right) and all(_close(a, b) for a, b in zip(left, right))
    if type(right) in (float, int) and type(left) in (float, int):
        return math.isfinite(left) and math.isclose(left, right, rel_tol=1e-9, abs_tol=1e-7)
    return type(left) is type(right) and left == right


def _body_matches(safe, left, right):
    return (
        left.face_count() == right.face_count()
        and _close(list(left.bounding_box()), list(right.bounding_box()))
        and _close(safe.measure_solid(left), safe.measure_solid(right))
        and safe.replay_boundary_distance_matches(left, right)
    )


def verify_history(definitions, embedded_state, active_body_id):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from phase2.history import HistoryDAG
    from phase2 import replay_cache

    try:
        replay = HistoryDAG()
        replay.load_definitions(definitions, use_cache=False)
        if active_body_id is not None:
            replay.select_body(active_body_id)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    state = replay_cache._state_for(replay)
    measurements = {bid: replay.safe.measure_solid(body) for bid, body in replay.bodies.items()}
    try:
        matches = (
            embedded_state["active_body_id"] == state["active_body_id"]
            and _close(embedded_state["body_meshes"], state["body_meshes"])
            and _close(embedded_state["scene_bbox"], state["scene_bbox"])
            and _close(embedded_state["works"], state["works"])
            and set(embedded_state["bodies"]) == set(replay.bodies)
            and set(embedded_state["pre_fillets"]) == set(state["pre_fillets"])
        )
        if matches:
            for bid, body in replay.bodies.items():
                embedded = replay.safe.decode_native_solid(base64.b64decode(embedded_state["bodies"][bid], validate=True))
                if not _body_matches(replay.safe, embedded, body):
                    matches = False
                    break
                before, after = embedded_state["pre_fillets"][bid], state["pre_fillets"][bid]
                if bool(before) != bool(after) or before and not _body_matches(replay.safe, replay.safe.decode_native_solid(base64.b64decode(before, validate=True)), replay._pre_fillets[bid]):
                    matches = False
                    break
    except Exception:
        matches = False
    return {"ok": True, "matches": matches, "state": state, "measurements": measurements}


def submit(definitions, embedded_state, active_body_id):
    global _pool

    with _lock:
        if _pool is None:
            _pool = ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn"))
        pool = _pool
    return pool.submit(verify_history, definitions, embedded_state, active_body_id)
