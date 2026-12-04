from __future__ import annotations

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
    if type(right) is float and type(left) in (float, int):
        return math.isfinite(left) and math.isclose(left, right, rel_tol=0, abs_tol=1e-9)
    return type(left) is type(right) and left == right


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
    measurements = {replay.active_body_id: replay.safe.measure_solid(replay.body)}
    try:
        matches = _close(embedded_state["body_meshes"], state["body_meshes"])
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
