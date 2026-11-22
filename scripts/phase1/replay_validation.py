from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import multiprocessing
import os
from pathlib import Path
import sys
from threading import Lock


_pool = None
_pool_lock = Lock()


def _validate_native_mesh(item):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from phase0 import safe

    data, mesh = item
    try:
        safe.validate_replay_mesh(safe.decode_native_solid(data), mesh)
        return True
    except Exception:
        return False


class ReplayValidation:
    def __init__(self, safe):
        self.safe = safe
        self.pending = []

    def __getattr__(self, name):
        return getattr(self.safe, name)

    def validate_replay_mesh(self, body, mesh):
        self.pending.append((body, mesh))

    def finish(self):
        global _pool

        pending, self.pending = self.pending, []
        if len(pending) < 3 or (os.cpu_count() or 1) < 2:
            for body, mesh in pending:
                self.safe.validate_replay_mesh(body, mesh)
            return
        items = [(self.safe.encode_native_solid(body), mesh) for body, mesh in pending]
        with _pool_lock:
            if _pool is None:
                _pool = ProcessPoolExecutor(max_workers=min(4, os.cpu_count() or 1), mp_context=multiprocessing.get_context("spawn"))
            pool = _pool
        if not all(pool.map(_validate_native_mesh, items)):
            raise ValueError("embedded mesh does not match native body")


def load_definitions(dag, definitions, body_id=None, *, replay_artifact=None):
    safe, restore = dag.safe, dag._restore
    validation = ReplayValidation(safe)

    def restore_validated(snapshot):
        validation.finish()
        restore(snapshot)

    dag.safe, dag._restore = validation, restore_validated
    try:
        return dag.load_definitions(definitions, active_body_id=body_id, use_cache=True, replay_artifact=replay_artifact)
    finally:
        dag.safe, dag._restore = safe, restore
