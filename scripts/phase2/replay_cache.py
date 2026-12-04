"""Disposable, authenticated local replay artifacts. History remains authoritative."""

from __future__ import annotations

import base64
import gzip
import hashlib
import hmac
import io
import json
import math
import os
import tempfile
from functools import lru_cache
from pathlib import Path

MAX_ENTRY_BYTES = 64 * 1024 * 1024
MAX_DECODED_BYTES = 128 * 1024 * 1024
MAX_CACHE_BYTES = 512 * 1024 * 1024
MAX_ENTRIES = 128
MAX_EMBED_BYTES = 8 * 1024 * 1024
MAX_EMBED_DECODED_BYTES = 32 * 1024 * 1024
CACHE_OPS = frozenset({
    "box", "cylinder", "revolve", "sketch", "sketch_extrude", "sketch_revolve",
    "fillet", "chamfer", "shell", "draft", "mirror", "translate", "union",
    "difference", "intersection", "hole", "thread", "direct_model", "base_feature",
})


@lru_cache(maxsize=1)
def _engine_stamp() -> str:
    import OCP

    root = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256(str(OCP.__version__).encode())
    for folder in ("phase0", "phase2", "phase3"):
        for path in sorted((root / folder).rglob("*")):
            if path.suffix in (".py", ".json"):
                digest.update(str(path.relative_to(root)).encode())
                digest.update(path.read_bytes())
    return digest.hexdigest()


def _directory() -> Path:
    return Path(os.environ.get("CADWORKBENCH_CACHE_DIR", Path.home() / ".cache" / "cadworkbench" / "replay-v1"))


def _secret(directory: Path) -> bytes:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / "auth.key"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "wb") as file:
            file.write(os.urandom(32))
    key = path.read_bytes()
    if len(key) != 32:
        raise ValueError("invalid cache authentication key")
    return key


def key_for(dag, *, portable: bool = False) -> str | None:
    try:
        if (not portable and os.environ.get("CADWORKBENCH_REPLAY_CACHE") == "0") or dag.safe.usd_brep_available() or not dag.safe.occt_available():
            return None
        if any(dag.nodes[nid].op not in CACHE_OPS for nid in dag.order):
            return None
        if any(dag.nodes[nid].params.get("mesh_bodies") for nid in dag.order):
            return None
        definitions = [
            {"id": node.id, "op": node.op, "params": node.params, "query": node.query, "parents": node.parents}
            for node in (dag.nodes[nid] for nid in dag.order)
        ]
        value = [_engine_stamp(), None if portable else dag.active_body_id, definitions]
        return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()).hexdigest()
    except Exception:
        return None


def _tuple_paths(value, path=()):
    if isinstance(value, tuple):
        yield path
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _tuple_paths(item, (*path, key))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            yield from _tuple_paths(item, (*path, index))


def _restore_types(value, tuple_paths, path=()):
    if isinstance(value, dict):
        return {key: _restore_types(item, tuple_paths, (*path, key)) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        items = [_restore_types(item, tuple_paths, (*path, index)) for index, item in enumerate(value)]
        return tuple(items) if isinstance(value, tuple) or path in tuple_paths else items
    return value


def _restore_state(dag, state: dict, *, portable: bool = False) -> bool:
    body_ids = set(dag.nodes)
    if dag.checkpoint is not None:
        body_ids.update(row["id"] for row in dag.checkpoint.params["bodies"])
    if not isinstance(state, dict) or not isinstance(state.get("bodies"), dict) or len(state["bodies"]) > 256 or not set(state["bodies"]).issubset(body_ids):
        return False
    bodies = {bid: dag.safe.decode_native_solid(base64.b64decode(value, validate=True)) for bid, value in state["bodies"].items()}
    pre_fillets = {bid: dag.safe.decode_native_solid(base64.b64decode(value, validate=True)) if value else None for bid, value in state["pre_fillets"].items()}
    for bid, body in bodies.items():
        body.native_exact = state.get("native_exact", {}).get(bid) is True
    for bid, body in pre_fillets.items():
        if body is not None:
            body.native_exact = state.get("pre_fillet_native_exact", {}).get(bid) is True
    meshes = state["body_meshes"]
    if not bodies or set(bodies) != set(meshes) or any(body.face_count() != len(meshes[bid]["face_surfaces"]) for bid, body in bodies.items()):
        return False
    if portable:
        if set(pre_fillets) != set(bodies) or set(state["works"]) != {"planes", "axes", "points", "systems", "sketch3d", "plane", "axis", "point"} or any(type(value) is not dict for value in state["works"].values()):
            return False
        for bid, body in bodies.items():
            dag.safe.validate_replay_mesh(body, meshes[bid])
        bounds = [mesh["bbox"] for mesh in meshes.values()]
        expected = {"min": [min(box["min"][i] for box in bounds) for i in range(3)], "max": [max(box["max"][i] for box in bounds) for i in range(3)]}
        if state["scene_bbox"] != expected:
            return False
    canonical_active = state.get("replay_active_body_id", state["active_body_id"])
    if canonical_active not in bodies:
        return False
    active = dag.active_body_id if dag.active_body_id in bodies else canonical_active
    works = _restore_types(state["works"], {tuple(path) for path in state.get("work_tuple_paths", [])})
    snapshot = dag._snapshot()
    snapshot.update({
        "nodes": dag.nodes, "order": dag.order, "next_id": dag._next_id,
        "body": bodies[active], "bodies": bodies, "body_meshes": meshes,
        "body_ops": state["body_ops"],
        "active_body_id": active, "scene_bbox": state["scene_bbox"],
        "replay_active_body_id": canonical_active,
        "plane": works["plane"], "axis": works["axis"], "point": works["point"],
        "mesh": meshes[active], "selection": None,
        "topology_revision": os.urandom(16).hex() if dag.checkpoint is not None else None,
        "pre_fillet": pre_fillets.get(active), "pre_fillets": pre_fillets,
        "works": works, "last_error": None,
    })
    dag._restore(snapshot)
    return True


def _state_for(dag) -> dict:
    works = {name: getattr(dag.works, name) for name in ("planes", "axes", "points", "systems", "sketch3d", "plane", "axis", "point")}
    return {
        "bodies": {bid: base64.b64encode(dag.safe.encode_native_solid(body)).decode("ascii") for bid, body in dag.bodies.items()},
        "native_exact": {bid: body.native_exact for bid, body in dag.bodies.items()},
        "pre_fillets": {bid: base64.b64encode(dag.safe.encode_native_solid(body)).decode("ascii") if body else None for bid, body in dag._pre_fillets.items()},
        "pre_fillet_native_exact": {bid: body.native_exact if body else False for bid, body in dag._pre_fillets.items()},
        "body_ops": dag.body_ops,
        "body_meshes": dag.body_meshes, "active_body_id": dag.active_body_id,
        "replay_active_body_id": getattr(dag, "_replay_active_body_id", dag.active_body_id),
        "scene_bbox": dag.scene_bbox,
        "works": works,
        "work_tuple_paths": list(_tuple_paths(works)),
    }


def embed(dag) -> dict | None:
    try:
        key = key_for(dag, portable=True)
        if key is None or not dag.bodies:
            return None
        encoded = json.dumps(_state_for(dag), allow_nan=False, separators=(",", ":")).encode()
        if len(encoded) > MAX_EMBED_DECODED_BYTES:
            return None
        data = base64.b64encode(gzip.compress(encoded, compresslevel=1, mtime=0)).decode("ascii")
        if len(data) > MAX_EMBED_BYTES:
            return None
        return {"version": 1, "key": key, "sha256": hashlib.sha256(data.encode()).hexdigest(), "data": data}
    except Exception:
        return None


def restore_embed(dag, artifact) -> bool:
    try:
        if type(artifact) is not dict or set(artifact) != {"version", "key", "sha256", "data"} or type(artifact["version"]) is not int or artifact["version"] != 1:
            return False
        data = artifact["data"]
        key = key_for(dag, portable=True)
        if key is None or type(data) is not str or len(data) > MAX_EMBED_BYTES or artifact["key"] != key:
            return False
        if artifact["sha256"] != hashlib.sha256(data.encode()).hexdigest():
            return False
        compressed = base64.b64decode(data, validate=True)
        with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
            encoded = stream.read(MAX_EMBED_DECODED_BYTES + 1)
        if len(encoded) > MAX_EMBED_DECODED_BYTES:
            return False
        def finite(value):
            raise ValueError("non-finite replay data")
        state = json.loads(encoded, parse_constant=finite)
        def validate(value, depth=0):
            if depth > 64 or isinstance(value, float) and not math.isfinite(value):
                raise ValueError("invalid replay data")
            if isinstance(value, dict):
                for item in value.values():
                    validate(item, depth + 1)
            elif isinstance(value, list):
                for item in value:
                    validate(item, depth + 1)
        validate(state)
        return _restore_state(dag, state, portable=True)
    except Exception:
        return False


def restore(dag, key: str | None) -> bool:
    try:
        state = _read_entry(key, ".cache")
        if state is not None and _restore_state(dag, state):
            dag._local_replay_cache_key = key
            _record_local_geometry(dag, state)
            return True
    except Exception:
        pass
    return False


def _read_entry(key, suffix):
    if key is None:
        return None
    try:
        directory = _directory()
        path = directory / (key + suffix)
        if path.stat().st_size > MAX_ENTRY_BYTES:
            return None
        data = path.read_bytes()
        signature, compressed = data[:32], data[32:]
        expected = hmac.digest(_secret(directory), key.encode() + b"\0" + compressed, "sha256")
        if not hmac.compare_digest(signature, expected):
            return None
        with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
            encoded = stream.read(MAX_DECODED_BYTES + 1)
        if len(encoded) > MAX_DECODED_BYTES:
            return None
        return json.loads(encoded)
    except Exception:
        return None


def store(dag, key: str | None) -> None:
    if key is None or not dag.bodies:
        return
    try:
        state = _state_for(dag)
        _store_entry(state, key, ".cache")
        _record_local_geometry(dag, state)
    except Exception:
        pass


def _store_entry(state, key, suffix):
    temporary = None
    try:
        encoded = json.dumps(state, allow_nan=False, separators=(",", ":")).encode()
        if len(encoded) > MAX_DECODED_BYTES:
            return
        compressed = gzip.compress(encoded, compresslevel=1, mtime=0)
        if len(compressed) + 32 > MAX_ENTRY_BYTES:
            return
        directory = _directory()
        signature = hmac.digest(_secret(directory), key.encode() + b"\0" + compressed, "sha256")
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as file:
            temporary = Path(file.name)
            file.write(signature + compressed)
        os.replace(temporary, directory / (key + suffix))
        temporary = None
        entries = sorted((path for path in directory.iterdir() if path.suffix in (".cache", ".measurements")),
                         key=lambda path: path.stat().st_mtime, reverse=True)
        size = 0
        for index, path in enumerate(entries):
            size += path.stat().st_size
            if index >= MAX_ENTRIES or size > MAX_CACHE_BYTES:
                path.unlink(missing_ok=True)
    except Exception:
        pass
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def _measurement_key(dag):
    if key_for(dag) is None:
        return None
    return hashlib.sha256(("measurements-v1\0" + key_for(dag, portable=True)).encode()).hexdigest()


def _record_local_geometry(dag, state):
    dag._local_replay_geometry = {
        bid: (dag.bodies[bid], hashlib.sha256(base64.b64decode(data, validate=True)).hexdigest())
        for bid, data in state["bodies"].items()
    }


def _measurement_binding(dag):
    import OCP

    accuracy = dag.safe.VOLUME_ACCURACY
    geometry = getattr(dag, "_local_replay_geometry", {})
    if set(geometry) != set(dag.bodies) or any(geometry[bid][0] is not body for bid, body in dag.bodies.items()):
        raise ValueError("local native geometry is unavailable")
    return {
        "version": 1, "engine": _engine_stamp(), "occt": OCP.__version__,
        "precision": {"relative_accuracy": accuracy, "gauss_pair": [min(1e-10, accuracy), min(1e-12, accuracy)],
                      "gk_moments_initial": min(1e-10, accuracy), "gk_minimum": 1e-12},
        "bodies": {bid: {"sha256": geometry[bid][1],
                          "backend": body.backend, "kind": body.kind, "native_exact": body.native_exact}
                   for bid, body in dag.bodies.items()},
    }


def _valid_measurements(dag, values):
    if type(values) is not dict or set(values) != set(dag.bodies):
        return False
    for value in values.values():
        if type(value) is not dict or set(value) != {
            "available", "exact", "accuracy", "volume_mm3", "centroid_mm", "inertia_mm5", "backend"
        }:
            return False
        if value["available"] is not True or value["exact"] is not True or value["accuracy"] != "exact" or value["backend"] != "occt":
            return False
        center, matrix = value["centroid_mm"], value["inertia_mm5"]
        if type(center) is not list or len(center) != 3 or type(matrix) is not list or len(matrix) != 3:
            return False
        if any(type(row) is not list or len(row) != 3 for row in matrix):
            return False
        numbers = [value["volume_mm3"], *center, *(number for row in matrix for number in row)]
        if any(type(number) not in (float, int) or not math.isfinite(number) for number in numbers) or value["volume_mm3"] <= 0:
            return False
    return True


def restore_measurements(dag):
    if not getattr(dag, "_local_replay_cache_key", None) or getattr(dag, "_restored_from_embed", False):
        return {}
    try:
        key = _measurement_key(dag)
        entry = _read_entry(key, ".measurements")
        if (type(entry) is dict and set(entry) == {"binding", "measurements"}
                and entry["binding"] == _measurement_binding(dag)
                and _valid_measurements(dag, entry["measurements"])):
            return entry["measurements"]
    except Exception:
        pass
    return {}


def store_measurements(dag, values):
    if getattr(dag, "_restored_from_embed", False) or not dag.bodies:
        return
    try:
        key = _measurement_key(dag)
        if key is not None and _valid_measurements(dag, values):
            _store_entry({"binding": _measurement_binding(dag), "measurements": values}, key, ".measurements")
    except Exception:
        pass
