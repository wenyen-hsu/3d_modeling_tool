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
        definitions = [
            {"id": node.id, "op": node.op, "params": node.params, "query": node.query, "parents": node.parents}
            for node in (dag.nodes[nid] for nid in dag.order)
        ]
        value = [_engine_stamp(), None if portable else dag.active_body_id, definitions]
        return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()).hexdigest()
    except Exception:
        return None


def _restore_state(dag, state: dict, *, portable: bool = False) -> bool:
    if not isinstance(state, dict) or not isinstance(state.get("bodies"), dict) or len(state["bodies"]) > 256 or not set(state["bodies"]).issubset(dag.nodes):
        return False
    bodies = {bid: dag.safe.decode_native_solid(base64.b64decode(value, validate=True)) for bid, value in state["bodies"].items()}
    pre_fillets = {bid: dag.safe.decode_native_solid(base64.b64decode(value, validate=True)) if value else None for bid, value in state["pre_fillets"].items()}
    meshes = state["body_meshes"]
    if not bodies or set(bodies) != set(meshes) or any(body.face_count() != len(meshes[bid]["face_surfaces"]) for bid, body in bodies.items()):
        return False
    if portable:
        if set(pre_fillets) != set(bodies) or set(state["works"]) != {"planes", "axes", "points", "plane", "axis", "point"} or any(type(value) is not dict for value in state["works"].values()):
            return False
        for bid, body in bodies.items():
            dag.safe.validate_replay_mesh(body, meshes[bid])
        bounds = [mesh["bbox"] for mesh in meshes.values()]
        expected = {"min": [min(box["min"][i] for box in bounds) for i in range(3)], "max": [max(box["max"][i] for box in bounds) for i in range(3)]}
        if state["scene_bbox"] != expected:
            return False
    active = state["active_body_id"]
    if active not in bodies:
        return False
    snapshot = {
        "nodes": dag.nodes, "order": dag.order, "next_id": dag._next_id,
        "body": bodies[active], "bodies": bodies, "body_meshes": meshes,
        "active_body_id": active, "scene_bbox": state["scene_bbox"],
        "plane": state["works"]["plane"], "axis": state["works"]["axis"], "point": state["works"]["point"],
        "mesh": meshes[active], "selection": None,
        "pre_fillet": pre_fillets.get(active), "pre_fillets": pre_fillets,
        "works": state["works"], "last_error": None,
    }
    dag._restore(snapshot)
    return True


def _state_for(dag) -> dict:
    return {
        "bodies": {bid: base64.b64encode(dag.safe.encode_native_solid(body)).decode("ascii") for bid, body in dag.bodies.items()},
        "pre_fillets": {bid: base64.b64encode(dag.safe.encode_native_solid(body)).decode("ascii") if body else None for bid, body in dag._pre_fillets.items()},
        "body_meshes": dag.body_meshes, "active_body_id": dag.active_body_id,
        "scene_bbox": dag.scene_bbox,
        "works": {name: getattr(dag.works, name) for name in ("planes", "axes", "points", "plane", "axis", "point")},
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
        if type(data) is not str or len(data) > MAX_EMBED_BYTES or artifact["key"] != key_for(dag, portable=True):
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
    if key is None:
        return False
    try:
        directory = _directory()
        path = directory / (key + ".cache")
        if path.stat().st_size > MAX_ENTRY_BYTES:
            return False
        data = path.read_bytes()
        signature, compressed = data[:32], data[32:]
        expected = hmac.digest(_secret(directory), key.encode() + b"\0" + compressed, "sha256")
        if not hmac.compare_digest(signature, expected):
            return False
        with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
            encoded = stream.read(MAX_DECODED_BYTES + 1)
        if len(encoded) > MAX_DECODED_BYTES:
            return False
        state = json.loads(encoded)
        bodies = {bid: dag.safe.decode_native_solid(base64.b64decode(value, validate=True)) for bid, value in state["bodies"].items()}
        pre_fillets = {bid: dag.safe.decode_native_solid(base64.b64decode(value, validate=True)) if value else None for bid, value in state["pre_fillets"].items()}
        meshes = state["body_meshes"]
        if set(bodies) != set(meshes) or any(body.face_count() != len(meshes[bid]["face_surfaces"]) for bid, body in bodies.items()):
            return False
        active = state["active_body_id"]
        snapshot = {
            "nodes": dag.nodes, "order": dag.order, "next_id": dag._next_id,
            "body": bodies.get(active), "bodies": bodies, "body_meshes": meshes,
            "active_body_id": active, "scene_bbox": state["scene_bbox"],
            "plane": state["works"]["plane"], "axis": state["works"]["axis"], "point": state["works"]["point"],
            "mesh": meshes.get(active, {}), "selection": None,
            "pre_fillet": pre_fillets.get(active), "pre_fillets": pre_fillets,
            "works": state["works"], "last_error": None,
        }
        dag._restore(snapshot)
        return True
    except Exception:
        return False


def store(dag, key: str | None) -> None:
    if key is None or not dag.bodies:
        return
    temporary = None
    try:
        state = {
            "bodies": {bid: base64.b64encode(dag.safe.encode_native_solid(body)).decode("ascii") for bid, body in dag.bodies.items()},
            "pre_fillets": {bid: base64.b64encode(dag.safe.encode_native_solid(body)).decode("ascii") if body else None for bid, body in dag._pre_fillets.items()},
            "body_meshes": dag.body_meshes, "active_body_id": dag.active_body_id,
            "scene_bbox": dag.scene_bbox,
            "works": {name: getattr(dag.works, name) for name in ("planes", "axes", "points", "plane", "axis", "point")},
        }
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
        os.replace(temporary, directory / (key + ".cache"))
        temporary = None
        entries = sorted(directory.glob("*.cache"), key=lambda path: path.stat().st_mtime, reverse=True)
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
