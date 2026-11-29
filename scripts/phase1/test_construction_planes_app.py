#!/usr/bin/env python3
"""Browser acceptance for construction planes against an isolated app process."""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import math
import os
import platform
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


REPO_ROOT = Path(__file__).resolve().parents[2]
METHODS = (
    "plane_offset",
    "plane_angle",
    "plane_tangent",
    "plane_midplane",
    "plane_perpendicular",
    "plane_two_edges",
    "plane_points",
    "plane_along_path",
)
SUPPORTED_LIMITS = [
    "Face points must lie on a smooth trimmed surface; poles, apices and ambiguous normals are rejected.",
    "Midplane uses named parallel planes; legacy Perpendicular face placement remains planar-only.",
    "Angle and Two Edges require straight edges; Along Path supports ordered same-body curved edge chains and sketch paths.",
    "Sketch splines interpolate Catmull–Rom samples as BSplines; corners use the outgoing tangent and target ties reject.",
]
SETUP_POST_PATHS = frozenset({
    "/api/session/reset",
    "/api/session/apply",
    "/api/session/active-body",
    "/api/session/select",
})

CONSTRUCTION_PROMPT_OPS = (
    "axis_analytic", "axis_normal", "axis_planes", "axis_points", "axis_edge",
    "point_vertex", "point_edges", "point_planes", "point_center", "point_edge_plane",
    "point_path", "ucs",
)


@dataclass(frozen=True)
class PlaneCase:
    name: str
    method: str
    fields: dict[str, Any]
    edit_fields: dict[str, Any]
    alternate_fields: dict[str, Any]
    setup: str = "empty"


PLANE_CASES = (
    PlaneCase(
        "offset", "plane_offset",
        {"reference_mode": "plane", "plane_ref": "world-xy", "distance": 2.3},
        {"distance": 3.7}, {"distance": 4.9},
    ),
    PlaneCase(
        "angle", "plane_angle",
        {"plane_ref": "world-xy", "axis_mode": "named", "axis_ref": "world-x", "angle_deg": 41},
        {"angle_deg": 68}, {"angle_deg": 82},
    ),
    PlaneCase(
        "tangent", "plane_tangent",
        {"point": [5, 0, 5]}, {"point": [0, 5, 5]}, {"point": [-5, 0, 5]},
        setup="cylinder",
    ),
    PlaneCase(
        "midplane", "plane_midplane",
        {"plane_a_ref": "world-xy", "plane_b_ref": "__midplane_a"},
        {"plane_b_ref": "__midplane_b"}, {"plane_b_ref": "__midplane_c"},
        setup="parallel_planes",
    ),
    PlaneCase(
        "perpendicular", "plane_perpendicular",
        {"reference_mode": "plane", "plane_ref": "world-xy", "direction_u": 1.0,
         "direction_v": 0.5, "u": 2.5, "v": 3.25},
        {"direction_u": 0.4, "direction_v": 1.0, "u": 4.0, "v": 1.0},
        {"direction_u": -1.0, "direction_v": 0.3, "u": -2.0, "v": 5.0},
    ),
    PlaneCase(
        "two_edges", "plane_two_edges",
        {"edge_a_mode": "points", "edge_a_start": [1, 2, 3], "edge_a_end": [11, 2, 3],
         "edge_b_mode": "points", "edge_b_start": [1, 2, 3], "edge_b_end": [1, 12, 7]},
        {"edge_b_end": [1, 12, 10]}, {"edge_b_end": [1, 15, 8]},
    ),
    PlaneCase(
        "three_points", "plane_points",
        {"a": [1, 2, 3], "b": [11, 2, 3], "c": [1, 12, 4]},
        {"c": [1, 12, 7]}, {"c": [1, 15, 2]},
    ),
    PlaneCase(
        "along_path", "plane_along_path",
        {"path_mode": "segment", "start": [1, 2, 3], "end": [11, 2, 3],
         "extent_mode": "distance", "distance": 4.3},
        {"end": [1, 12, 6]}, {"end": [1, 12, 10]},
    ),
)


def validate_base_url(raw: str, allow_reset: bool, allow_non_loopback: bool = False) -> str:
    if not allow_reset:
        raise ValueError("--base-url requires --allow-reset for a dedicated disposable test instance")
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("--base-url must be an http(s) URL without credentials")
    if parsed.query or parsed.fragment:
        raise ValueError("--base-url must not contain a query or fragment")
    if parsed.port is not None and not 1 <= parsed.port <= 65535:
        raise ValueError("--base-url port must be between 1 and 65535")
    host = parsed.hostname.lower()
    loopback = host == "localhost"
    try:
        loopback = loopback or ipaddress.ip_address(host).is_loopback
    except ValueError:
        pass
    if not loopback and not allow_non_loopback:
        raise ValueError("non-loopback --base-url requires --allow-non-loopback approval")
    return raw.rstrip("/")


def canonical_snapshot(session: dict, document: dict) -> dict:
    """Project stable public model state; no timestamps are currently stripped."""
    stable_keys = (
        "history", "works", "plane", "axis", "point", "selection", "active_body_id",
        "scene_bbox", "bodies", "bbox", "physical", "document", "undo_redo",
    )
    return {
        "document": document,
        "session": {key: session[key] for key in stable_keys if key in session},
    }


def _vsub(a: list[float], b: list[float]) -> list[float]:
    return [a[i] - b[i] for i in range(3)]


def _dot(a: list[float], b: list[float]) -> float:
    return sum(a[i] * b[i] for i in range(3))


def _cross(a: list[float], b: list[float]) -> list[float]:
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _basis(frame: dict) -> list[list[float]]:
    normal = [float(v) for v in frame["normal"]]
    xdir = [float(v) for v in frame["xdir"]]
    ydir = frame.get("ydir") or _cross(normal, xdir)
    return [[xdir[i], float(ydir[i]), normal[i]] for i in range(3)]


def transformed_centroid(old_frame: dict, new_frame: dict, old_centroid: list[float]) -> list[float]:
    """Apply the rigid transform between two orthonormal plane frames."""
    old_basis, new_basis = _basis(old_frame), _basis(new_frame)
    old_local = [
        _dot(_vsub(old_centroid, old_frame["origin"]), [old_basis[i][axis] for i in range(3)])
        for axis in range(3)
    ]
    return [
        float(new_frame["origin"][row])
        + sum(new_basis[row][axis] * old_local[axis] for axis in range(3))
        for row in range(3)
    ]


def assert_frame(frame: dict, tolerance: float = 1e-6) -> None:
    vectors = [frame.get("origin"), frame.get("normal"), frame.get("xdir")]
    if "ydir" in frame:
        vectors.append(frame["ydir"])
    if any(not isinstance(vector, (list, tuple)) or len(vector) != 3 for vector in vectors):
        raise AssertionError(f"plane frame is incomplete: {frame!r}")
    if any(not math.isfinite(float(value)) for vector in vectors for value in vector):
        raise AssertionError(f"plane frame contains nonfinite values: {frame!r}")
    normal = [float(v) for v in frame["normal"]]
    xdir = [float(v) for v in frame["xdir"]]
    ydir = [float(v) for v in (frame.get("ydir") or _cross(normal, xdir))]
    for vector in (normal, xdir, ydir):
        if abs(_dot(vector, vector) - 1.0) > tolerance:
            raise AssertionError(f"plane frame vector is not unit length: {frame!r}")
    if max(abs(_dot(normal, xdir)), abs(_dot(normal, ydir)), abs(_dot(xdir, ydir))) > tolerance:
        raise AssertionError(f"plane frame is not orthogonal: {frame!r}")


class ApiClient:
    def __init__(self, base_url: str, setup_log: list[dict[str, Any]]):
        self.base_url = base_url.rstrip("/")
        self.setup_log = setup_log

    def get(self, path: str) -> dict[str, Any]:
        request = urllib.request.Request(self.base_url + path, method="GET")
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))

    def setup_post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        if path not in SETUP_POST_PATHS:
            raise ValueError(f"HTTP mutation is not allowed for test actions: {path}")
        self.setup_log.append({"tier": "http-fixture-setup", "path": path, "payload": payload})
        raw = json.dumps(payload, allow_nan=False).encode("utf-8")
        request = urllib.request.Request(
            self.base_url + path, data=raw,
            headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                result = json.loads(exc.read().decode("utf-8"))
            except Exception:
                result = {"error": str(exc)}
            raise RuntimeError(f"fixture setup {path} returned HTTP {exc.code}: {result}") from exc

    def snapshot(self) -> dict[str, Any]:
        session = self.get("/api/session")
        document = self.get("/api/document")
        return canonical_snapshot(session, document)

    def strict_snapshot(self) -> dict[str, Any]:
        session = self.get("/api/session")
        session.pop("last_error", None)
        session.pop("failed_at", None)
        return {"session": session, "document": self.get("/api/document")}


def free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _git_provenance(app_root: Path) -> dict[str, Any]:
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=app_root, check=True,
            capture_output=True, text=True,
        ).stdout.strip()
        dirty = bool(subprocess.run(
            ["git", "status", "--porcelain"], cwd=app_root, check=True,
            capture_output=True, text=True,
        ).stdout.strip())
        return {"revision": commit, "dirty": dirty, "verified_from_app_root": True}
    except (OSError, subprocess.CalledProcessError):
        return {"revision": None, "dirty": None, "verified_from_app_root": False}


@contextmanager
def isolated_app(args: argparse.Namespace, report: dict[str, Any]) -> Iterator[str]:
    if args.base_url:
        url = validate_base_url(args.base_url, args.allow_reset, args.allow_non_loopback)
        report["target"] = {"mode": "external-disposable", "base_url": url}
        yield url
        return

    app_root = Path(args.app_root).resolve()
    viewer = app_root / "scripts" / "phase1" / "viewer.py"
    if not viewer.is_file():
        raise FileNotFoundError(f"--app-root does not contain scripts/phase1/viewer.py: {app_root}")
    python = os.path.abspath(args.python) if os.sep in args.python else args.python
    port = free_loopback_port()
    url = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory(prefix="construction-plane-app-") as profile:
        profile_path = Path(profile)
        env = os.environ.copy()
        env.update({
            "HOME": str(profile_path / "home"),
            "XDG_CONFIG_HOME": str(profile_path / "xdg-config"),
            "APPDATA": str(profile_path / "appdata"),
        })
        log_path = Path(args.output_dir) / "app-server.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_file = log_path.open("w", encoding="utf-8")
        command = [python, str(viewer), "--host", "127.0.0.1", "--port", str(port), "--no-open"]
        process = subprocess.Popen(command, cwd=app_root, env=env, stdout=log_file, stderr=subprocess.STDOUT)
        report["target"] = {
            "mode": "spawned-isolated",
            "base_url": url,
            "app_root": str(app_root),
            "python": python,
            "temporary_profile": True,
            "server_log": str(log_path),
        }
        try:
            deadline = time.monotonic() + args.startup_timeout
            last_error = None
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f"viewer exited with {process.returncode}; log: {log_path}")
                try:
                    request = urllib.request.Request(url + "/api/ops", method="GET")
                    with urllib.request.urlopen(request, timeout=1) as response:
                        if response.status == 200:
                            break
                except Exception as exc:
                    last_error = str(exc)
                time.sleep(0.1)
            else:
                raise TimeoutError(f"viewer did not become ready at {url}: {last_error}; log: {log_path}")
            yield url
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            log_file.close()


def _loc(page, selector: str):
    return page.locator(selector)


def _page_status(page) -> str:
    return _loc(page, "#status-text").inner_text().strip()


def _setup_post(api: ApiClient, path: str, payload: dict[str, Any]) -> dict[str, Any]:
    result = api.setup_post(path, payload)
    if result.get("ok") is False:
        raise RuntimeError(f"fixture setup {path} failed: {result.get('error')}")
    return result


def _reset_case(page, api: ApiClient) -> None:
    _setup_post(api, "/api/session/reset", {})
    page.reload(wait_until="domcontentloaded")
    page.locator("#construction-plane-open-panel").wait_for(state="visible", timeout=15000)


def _view_preference(page, camera):
    # Seed the viewer's saved camera without running browser scripts or staging selection.
    origin = urllib.parse.urlsplit(page.url)
    cdp = page.context.new_cdp_session(page)
    args = {"storageId": {"securityOrigin": f"{origin.scheme}://{origin.netloc}", "isLocalStorage": True},
            "key": "cadworkbench.view"}
    try:
        if camera is None:
            cdp.send("DOMStorage.removeDOMStorageItem", args)
        else:
            cdp.send("DOMStorage.setDOMStorageItem", {**args, "value": json.dumps({"camera": camera})})
    finally:
        cdp.detach()


def _fixture_view(page, state, direction=(.9, .7, 1.15)):
    bounds = state["scene_bbox"] or state["bbox"]
    center = [(a + b) / 2 for a, b in zip(bounds["min"], bounds["max"])]
    distance = max(math.dist(bounds["min"], bounds["max"]), 1) * 1.65
    direction = [v / math.hypot(*direction) for v in direction]
    camera = {"position": [c + distance * v for c, v in zip(center, direction)],
              "target": center, "up": [0, 1, 0]}
    _view_preference(page, camera)
    page.reload(wait_until="networkidle")
    return center, distance, direction


def _canvas_pixel(page, point, camera):
    rect = _loc(page, "#view canvas").bounding_box()
    x, y = _view_pixel(point, rect, *camera)
    assert rect["x"] <= x < rect["x"] + rect["width"] and rect["y"] <= y < rect["y"] + rect["height"], (point, x, y)
    return x, y


def _plane_canvas_slots(page, targets, camera):
    for index, (slot, ident, point) in enumerate(targets):
        capture = _loc(page, f'[data-construction-pick="{slot}"]')
        if index == 0:
            capture.click()
        else:
            assert "active" in capture.get_attribute("class").split()
        page.mouse.click(*_canvas_pixel(page, point, camera))
        _wait_until(lambda: f"#{ident} " in capture.inner_text())


def _canvas_pick(page, api, kind, ident, point, camera):
    picker = {"vertex": ("plane_points", "a"), "edge": ("plane_along_path", "path")}.get(kind)
    if picker:
        method, slot = picker
        _open_plane_panel(page, method)
        _loc(page, f'[data-construction-pick="{slot}"]').click()
    with page.expect_response(lambda res: res.url.endswith("/api/session/select")) as selected:
        page.mouse.click(*_canvas_pixel(page, point, camera))
    payload = selected.value.json()
    assert selected.value.ok and payload["selection"]["kind"] == kind and payload["selection"]["id"] == ident, (kind, ident, point, payload.get("selection"))
    assert api.get("/api/session")["selection"]["id"] == ident
    if picker:
        _loc(page, "#construction-plane-cancel").click()


def _setup_parallel_planes(api: ApiClient) -> dict[str, str]:
    refs = {}
    for label, distance in (("a", 2.2), ("b", 9.1), ("c", 14.6)):
        _setup_post(api, "/api/session/apply", {
            "op": "plane_offset",
            "args": {"reference_mode": "plane", "plane_ref": "world-xy", "distance": distance},
        })
        node = api.get("/api/session")["history"][-1]
        refs[f"midplane_{label}"] = f"plane:{node['id']}"
    return refs


def _setup_cylinder(api: ApiClient) -> str:
    _setup_post(api, "/api/session/apply", {
        "op": "cylinder", "args": {"origin": [0, 0, 0], "radius": 5, "height": 10},
    })
    state = api.get("/api/session")
    body_id = state["active_body_id"]
    face_id = _cylinder_side_face(state)
    _setup_post(api, "/api/session/select", {"kind": "face", "id": face_id, "body_id": body_id})
    return body_id


def _cylinder_side_face(state: dict) -> int:
    candidates = []
    for index, frame in enumerate(state.get("face_frames") or []):
        centroid = frame.get("centroid", [0, 0, 0])
        normal = frame.get("normal", [0, 0, 0])
        if 0.5 < float(centroid[2]) < 9.5 and abs(float(normal[2])) < 0.5:
            candidates.append((index, frame))
    if not candidates:
        raise AssertionError("cylinder fixture has no side-face frame")
    return int(candidates[0][1].get("id", candidates[0][0]))


def _fill_fields(page, fields: dict[str, Any]) -> None:
    for key, value in fields.items():
        if isinstance(value, (list, tuple)):
            inputs = _loc(page, f'#construction-plane-fields [data-plane-vector="{key}"]')
            if inputs.count() != 3:
                raise AssertionError(f"expected three vector inputs for {key}, found {inputs.count()}")
            for index, component in enumerate(value):
                inputs.nth(index).fill(str(component))
            continue
        select = _loc(page, f'#construction-plane-fields select[data-plane-field="{key}"]')
        if select.count():
            select.select_option(str(value))
            continue
        input_field = _loc(page, f'#construction-plane-fields input[data-plane-field="{key}"]')
        if input_field.count() != 1:
            raise AssertionError(f"construction-plane field not found: {key}")
        input_field.fill(str(value))


def _open_plane_panel(page, method: str | None = None) -> None:
    _loc(page, "#construction-plane-open-panel").click()
    _loc(page, "#construction-plane-panel").wait_for(state="visible", timeout=10000)
    if method is not None:
        _loc(page, "#construction-plane-method").select_option(method)


def _create_plane_ui(page, method: str, fields: dict[str, Any], use_picked_point: bool = False,
                     screenshot: Path | None = None) -> None:
    _open_plane_panel(page, method)
    _fill_fields(page, fields)
    if use_picked_point:
        _loc(page, "#construction-plane-use-picked-point").click()
    if screenshot is not None:
        screenshot.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(screenshot), full_page=True)
    _loc(page, "#construction-plane-create").click()
    _loc(page, "#construction-plane-panel").wait_for(state="hidden", timeout=20000)


def _select_next_plane_ui(page, plane_ref: str) -> None:
    if _loc(page, "#construction-plane-panel").is_hidden():
        _open_plane_panel(page)
    _loc(page, "#construction-plane-next-select").select_option(plane_ref)
    with page.expect_response(lambda response: response.url.endswith("/api/session/apply")) as response_info:
        _loc(page, "#construction-plane-select-next").click()
    if not response_info.value.ok or response_info.value.json().get("ok") is not True:
        raise AssertionError("UI selection of next sketch plane failed")
    _loc(page, "#construction-plane-cancel").click()


def _edit_plane_ui(page, node_id: str, fields: dict[str, Any], rebind_face: bool = False,
                   expect_failure: bool = False) -> None:
    row = _loc(page, f'#history li[data-id="{node_id}"]')
    row.locator("button.replay-one").click()
    _loc(page, "#construction-plane-panel").wait_for(state="visible", timeout=10000)
    _fill_fields(page, fields)
    if rebind_face:
        _loc(page, "#construction-plane-rebind-face").click()
    prior_status = _page_status(page)
    with page.expect_response(lambda response: response.url.endswith("/api/session/edit")) as response_info:
        _loc(page, "#construction-plane-create").click()
    response = response_info.value
    if expect_failure:
        if response.ok and response.json().get("ok") is not False:
            raise AssertionError("invalid rebind unexpectedly succeeded")
        _loc(page, "#status-text").wait_for(state="visible", timeout=10000)
        _wait_until(lambda: bool(_page_status(page)) and _page_status(page) != prior_status)
    else:
        _loc(page, "#construction-plane-panel").wait_for(state="hidden", timeout=20000)


def _apply_sketch_feature_ui(page, operation: str) -> None:
    _loc(page, f'button[data-op="{operation}"]').click()
    if _loc(page, "#profile-panel").count():
        _loc(page, "#profile-apply").wait_for(state="visible", timeout=10000)
        _loc(page, "#profile-apply").click()


def _create_profile_and_extrude(page, api: ApiClient, plane_ref: str) -> dict[str, Any]:
    _select_next_plane_ui(page, plane_ref)
    _loc(page, 'button[data-op="sketch"]').click()
    _wait_until(lambda: any(row["op"] == "sketch" for row in api.get("/api/session")["history"]))
    _create_spline_ui(page)
    _wait_until(lambda: bool((api.get("/api/session").get("sketch") or {}).get("splines")))
    _apply_sketch_feature_ui(page, "sketch_extrude")
    _wait_until(lambda: api.get("/api/session")["history"][-1]["op"] == "sketch_extrude")
    state = api.get("/api/session")
    feature = next(row for row in reversed(state["history"]) if row["op"] == "sketch_extrude")
    sketch = next(row for row in reversed(state["history"]) if row["op"] == "sketch")
    if feature.get("params", {}).get("source_sketch_id") != sketch["id"]:
        raise AssertionError("sketch feature did not preserve source_sketch_id")
    if (feature.get("params", {}).get("sketch") or {}).get("plane_ref") != plane_ref:
        raise AssertionError("sketch feature did not preserve its named plane_ref")
    if sketch.get("params", {}).get("plane_ref") != plane_ref:
        raise AssertionError("sketch node is not bound to the selected plane")
    return {"session": state, "feature": feature, "sketch": sketch}


def _wait_until(predicate, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.1)
    raise TimeoutError(f"condition did not become true within {timeout}s")


def _active_measurement(session: dict) -> dict:
    part = ((session.get("physical") or {}).get("part") or {})
    if not part.get("available"):
        raise AssertionError(f"active solid has no finite measurement: {part}")
    volume = float(part["volume_mm3"])
    centroid = [float(value) for value in part["centroid_mm"]]
    if not math.isfinite(volume) or volume <= 0 or any(not math.isfinite(value) for value in centroid):
        raise AssertionError(f"invalid active-solid measurement: {part}")
    return {"volume_mm3": volume, "centroid_mm": centroid}


def _frames_differ(old: dict, new: dict, tolerance: float = 1e-5) -> bool:
    return any(
        abs(float(a) - float(b)) > tolerance
        for key in ("origin", "normal", "xdir")
        for a, b in zip(old[key], new[key])
    )


def _assert_geometry_follows_plane(old_frame: dict, new_frame: dict, old_measure: dict, new_measure: dict) -> None:
    expected = transformed_centroid(old_frame, new_frame, old_measure["centroid_mm"])
    if any(abs(new_measure["centroid_mm"][i] - expected[i]) > 2e-4 for i in range(3)):
        raise AssertionError(
            f"solid centroid did not follow plane rigid transform: expected {expected}, "
            f"got {new_measure['centroid_mm']}"
        )
    if not math.isclose(old_measure["volume_mm3"], new_measure["volume_mm3"], rel_tol=1e-7, abs_tol=1e-7):
        raise AssertionError(f"plane edit changed positive solid volume: {old_measure} -> {new_measure}")


def _save_download(page, output_dir: Path, name: str) -> Path:
    target = output_dir / "fixtures" / f"{name}.cadworkbench.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    with page.expect_download(timeout=20000) as download_info:
        _loc(page, "#save-document").click()
    download = download_info.value
    download.save_as(str(target))
    return target


def _fixture_provenance(path: Path) -> dict[str, str]:
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "source": "UI Save + download"}


def _run_ledger_plane_case(page, api, method: str, output_dir: Path) -> dict[str, Any]:
    _reset_case(page, api)
    o, x, y, z = [0, 0, 0], [10, 0, 0], [0, 10, 0], [0, 0, 10]
    up = [0, 0, 1]
    normal, angle, invalid, deleted_ref = None, None, None, None
    if method == "plane_offset":
        source = api.setup_post("/api/session/apply", {
            "op": method, "args": {"plane_ref": "world-xy", "distance": 0},
        })
        deleted_ref = source["plane"]["ref"]
        api.setup_post("/api/session/apply", {
            "op": "delete_feature", "args": {"feature_id": source["history"][-1]["id"]},
        })
        fields = {"reference_mode": "plane", "plane_ref": "world-xy", "distance": 5}
        points, normal = [[0, 0, 5]], up
    elif method == "plane_angle":
        fields = {"plane_ref": "world-xy", "axis_mode": "endpoints", "axis_a": o, "axis_b": x, "angle_deg": 30}
        points, angle, invalid = [o, x], 30, {"axis_b": o}
    elif method == "plane_tangent":
        _setup_post(api, "/api/session/apply", {"op": "cylinder", "args": {"radius": 5, "height": 10}})
        fields = {"point": [5, 0, 5]}
        points, normal, invalid = [[5, 0, 5]], [1, 0, 0], {"point": [6, 0, 5]}
    elif method == "plane_midplane":
        upper = api.setup_post("/api/session/apply", {
            "op": "plane_offset", "args": {"plane_ref": "world-xy", "distance": 10},
        })["plane"]["ref"]
        fields = {"plane_a_ref": "world-xy", "plane_b_ref": upper}
        points, normal, invalid = [[0, 0, 5], [10, 0, 5], [0, 10, 5]], up, {"plane_b_ref": "world-yz"}
    elif method == "plane_perpendicular":
        fields = {"reference_mode": "plane", "plane_ref": "world-xy", "direction_u": 1, "direction_v": 0, "u": 0, "v": 0}
        points, invalid = [o, x, z], {"direction_u": 0}
    elif method == "plane_two_edges":
        _setup_post(api, "/api/session/apply", {"op": "box", "args": {"length": 10, "width": 10, "height": 10}})
        points = [o, x, y]
    elif method == "plane_points":
        fields = {"a": o, "b": x, "c": y}
        points, invalid = [o, x, y], {"c": [5, 0, 0]}
    elif method == "plane_along_path":
        fields = {"path_mode": "segment", "start": o, "end": x, "extent_mode": "distance", "distance": 5}
        points, normal, invalid = [[5, 0, 0]], [1, 0, 0], {"end": o}
    else:
        raise ValueError(method)
    model = api.get("/api/session")
    if method == "plane_two_edges":
        camera = _fixture_view(page, model, (-.9, -.7, -1.15))
    elif method == "plane_tangent":
        camera = _fixture_view(page, model)
        face = next(f["id"] for f in model["face_surfaces"] if f["kind"] == "cylinder")
        _canvas_pick(page, api, "face", face, [5 / math.sqrt(2), 5 / math.sqrt(2), 5], camera)
    else:
        page.reload(wait_until="domcontentloaded")

    def edge_targets(skew=False):
        model = api.get("/api/session")
        targets = []
        for slot, a, b in (("edge_a", o, x), ("edge_b", z, [0, 10, 10]) if skew else ("edge_b", o, y)):
            ident = next(f["id"] for f in model["edge_frames"] if {tuple(f["start"]), tuple(f["end"])} == {tuple(a), tuple(b)})
            targets.append((slot, ident, [(p + q) / 2 for p, q in zip(a, b)]))
        return targets

    if method == "plane_two_edges":
        _open_plane_panel(page, method)
        targets = edge_targets()
        _plane_canvas_slots(page, targets, camera)
        _loc(page, "#construction-plane-create").click()
        _loc(page, "#construction-plane-panel").wait_for(state="hidden", timeout=20000)
        refs = api.get("/api/session")["history"][-1]["params"]["picked_refs"]
        assert {slot: ref["query"]["index"] for slot, ref in refs.items()} == {slot: ident for slot, ident, _ in targets}
    else:
        _create_plane_ui(page, method, fields)
    state = api.get("/api/session")
    assert state["history"][-1]["op"] == method
    plane = state["plane"]
    assert_frame(plane)
    for point in points:
        assert abs(_dot(_vsub(point, plane["origin"]), plane["normal"])) <= 1e-6
    if normal is not None:
        assert math.dist(plane["normal"], normal) <= 1e-6
    if angle is not None:
        assert abs(math.degrees(math.acos(_dot(plane["normal"], up))) - angle) <= 1e-6
    if method == "plane_along_path":
        assert math.dist(plane["origin"], [5, 0, 0]) <= 1e-6
    if method == "plane_perpendicular":
        assert abs(_dot(plane["normal"], up)) <= 1e-6

    if method == "plane_two_edges":
        camera = _fixture_view(page, state, (-.9, -.7, -1.15))
    _open_plane_panel(page, method)
    if method == "plane_two_edges":
        _plane_canvas_slots(page, edge_targets(skew=True), camera)
    before_bytes = _save_download(page, output_dir, f"{method}-before-invalid").read_bytes()
    before = api.strict_snapshot()
    if deleted_ref is not None:
        choices = _loc(page, '[data-plane-field="plane_ref"] option').evaluate_all("options => options.map(o => o.value)")
        assert deleted_ref not in choices
    else:
        if method != "plane_two_edges":
            _fill_fields(page, fields | invalid)
        with page.expect_response(lambda response: response.url.endswith("/api/session/apply")) as result:
            _loc(page, "#construction-plane-create").click()
        response = result.value
        assert not response.ok or response.json().get("ok") is False
        expected_error = {
            "plane_angle": "zero-length direction",
            "plane_tangent": "point is off the selected face",
            "plane_midplane": "midplane references must be parallel",
            "plane_perpendicular": "zero-length direction",
            "plane_two_edges": "two-edge references are skew",
            "plane_points": "zero-length direction",
            "plane_along_path": "path segment must have nonzero length",
        }[method]
        assert expected_error in response.json()["error"], response.json()
    _loc(page, "#construction-plane-cancel").click()
    assert api.strict_snapshot() == before
    after_bytes = _save_download(page, output_dir, f"{method}-after-invalid").read_bytes()
    assert after_bytes == before_bytes
    assert hashlib.sha256(after_bytes).digest() == hashlib.sha256(before_bytes).digest()
    _view_preference(page, None)
    return {"operation": method, "plane": plane, "deleted_ref_not_offered": deleted_ref is not None}


def _run_construction_prompt_case(page, api, op: str, output_dir: Path) -> dict[str, Any]:
    def apply_fixture(feature, **args):
        return api.setup_post("/api/session/apply", {"op": feature, "args": args})

    def single_body(feature, **args):
        state = api.setup_post("/api/session/reset", {})
        apply_fixture("delete_feature", feature_id=state["active_body_id"])
        return apply_fixture(feature, new_body=True, **args)

    def box(origin=(0, 0, 0)):
        return single_body("box", length=10, width=10, height=10, origin=origin)

    def edge(state, a, b):
        return next(f["id"] for f in state["edge_frames"]
                    if {tuple(f["start"]), tuple(f["end"])} == {a, b})

    def curved(state, kind):
        return next(f["id"] for f in state["face_surfaces"] if f["kind"] == kind)

    def run(args, check=None, picked=None):
        if check is None:
            before_bytes = _save_download(page, output_dir, f"{op}-before-invalid").read_bytes()
            before = api.strict_snapshot()
        def accept(dialog):
            proposed = json.loads(dialog.default_value) if picked is not None else {}
            dialog.accept(json.dumps({**proposed, "name": "ledger-case", **args}))

        page.once("dialog", accept)
        with page.expect_response(lambda response: response.url.endswith("/api/session/apply")) as result:
            _loc(page, f'button[data-op="{op}"]').click()
        response = result.value
        payload = response.json()
        if picked is not None:
            actual = response.request.post_data_json["args"]
            assert {key: actual.get(key) for key in picked} == picked, actual
        if check is None:
            assert not response.ok or payload.get("ok") is False, payload
            expected_error = {
                "axis_analytic": "expected cylinder, cone or torus",
                "axis_normal": "expected a planar face",
                "axis_planes": "axis_from_planes: planes are parallel",
                "axis_points": "zero-length direction",
                "axis_edge": "axis through edge requires an edge selection",
                "point_vertex": "point_vertex needs a part",
                "point_edges": "edges are skew",
                "point_planes": "axis_from_planes: planes are parallel",
                "point_center": "selected topology has no supported unique center",
                "point_edge_plane": "point_axis_plane: axis is parallel to plane",
                "point_path": "distance is outside path",
                "ucs": "zero-length direction",
            }[op]
            assert expected_error in payload["error"], payload
            assert api.strict_snapshot() == before, "rejected construction input changed the document"
            after_bytes = _save_download(page, output_dir, f"{op}-after-invalid").read_bytes()
            assert before_bytes == after_bytes, "rejected construction input changed saved bytes"
            assert hashlib.sha256(before_bytes).digest() == hashlib.sha256(after_bytes).digest()
        else:
            assert response.ok and payload.get("ok"), payload
            assert payload["history"][-1]["op"] == op
            check(payload)

    def vector(key, origin, direction=None):
        def check(state):
            feature = state[key]
            assert math.dist(feature["origin"], origin) <= 1e-6
            if direction is not None:
                assert math.dist(feature["direction"], direction) <= 1e-6
        return check

    def reload():
        _view_preference(page, None)
        page.reload(wait_until="networkidle")

    camera = None

    def view(direction=(.9, .7, 1.15)):
        nonlocal camera
        camera = _fixture_view(page, api.get("/api/session"), direction)

    def pick(kind, ident, point):
        _canvas_pick(page, api, kind, ident, point, camera)

    api.setup_post("/api/session/reset", {})
    o, x, y, z = (0, 0, 0), (10, 0, 0), (0, 10, 0), (0, 0, 10)
    up = (0, 0, 1)
    if op == "axis_analytic":
        state = single_body("cylinder", radius=2, height=10, origin=o)
        view()
        face = curved(state, "cylinder")
        pick("face", face, (math.sqrt(2), math.sqrt(2), 5))
        run({}, vector("axis", o, up), {"index": face})
        single_body("sphere", radius=5)
        view()
        pick("face", 0, (2.5, 2.5, math.sqrt(12.5)))
        run({}, picked={"index": 0})
    elif op == "axis_normal":
        state = box()
        index = next(f["id"] for f in state["face_frames"] if f["centroid"] == [5, 5, 10])
        view()
        pick("face", index, (5, 5, 10))
        run({}, vector("axis", (5, 5, 10), up), {"index": index})
        state = single_body("cylinder", radius=2, height=10)
        view()
        face = curved(state, "cylinder")
        pick("face", face, (math.sqrt(2), math.sqrt(2), 5))
        run({}, picked={"index": face})
    elif op == "axis_planes":
        reload()
        run({"a_ref": "yz", "b_ref": "xz"}, vector("axis", o, up))
        run({"a_ref": "xy", "b_ref": "xy"})
    elif op == "axis_points":
        reload()
        run({"a": o, "b": z}, vector("axis", o, up))
        run({"a": o, "b": o})
    elif op == "axis_edge":
        state = box((0, 0, 5))
        a, b = (10, 0, 5), (10, 10, 5)

        def endpoints(result):
            vector("axis", a, (0, 1, 0))(result)
            assert tuple(result["axis"]["start"]) == a and tuple(result["axis"]["end"]) == b

        view((1, .5, -1))
        ident = edge(state, a, b)
        pick("edge", ident, (10, 5, 5))
        run({}, endpoints, {"index": ident})
        vertex = next(v["id"] for v in state["vertices"] if tuple(v["position"]) == b)
        view((1, .5, -1))
        pick("vertex", vertex, b)
        run({}, picked={"index": None})
    elif op == "point_vertex":
        state = box()
        index = next(v["id"] for v in state["vertices"] if tuple(v["position"]) == x)
        view((1, -.7, -1))
        pick("vertex", index, x)
        run({}, vector("point", x), {"index": index})
        state = api.setup_post("/api/session/reset", {})
        index = next(v["id"] for v in state["vertices"] if tuple(v["position"]) == x)
        view((1, -.7, -1))
        pick("vertex", index, x)
        after_delete = apply_fixture("delete_feature", feature_id=state["active_body_id"])
        assert not after_delete["bodies"]
        reload()
        run({})
    elif op == "point_edges":
        state = box()
        view((-.9, -.7, -1.15))
        first = edge(state, o, x)
        second = edge(state, o, y)
        pick("edge", first, (5, 0, 0))
        pick("edge", second, (0, 5, 0))
        run({}, vector("point", o), {"index": first, "other_index": second})
        skew = edge(state, z, (0, 10, 10))
        view((-.9, -.7, -1.15))
        pick("edge", first, (5, 0, 0))
        pick("edge", skew, (0, 5, 10))
        run({}, picked={"index": first, "other_index": skew})
    elif op == "point_planes":
        a = {"origin": [2, 0, 0], "normal": [1, 0, 0]}
        b = {"origin": [0, 3, 0], "normal": [0, 1, 0]}
        c = {"origin": [0, 0, 4], "normal": [0, 0, 1]}
        reload()
        run({"a_ref": a, "b_ref": b, "c_ref": c}, vector("point", (2, 3, 4)))
        run({"a_ref": a, "b_ref": a, "c_ref": c})
    elif op == "point_center":
        state = single_body("cylinder", origin=[2, 3, 0], radius=2, height=10)
        index = next(f["id"] for f in state["edge_frames"] if not f["is_straight"] and abs(f["start"][2]) < 1e-6)
        view((-.9, -.7, -1.15))
        pick("edge", index, (2 - math.sqrt(2), 3 - math.sqrt(2), 0))
        run({}, vector("point", (2, 3, 0)), {"topology": "edge", "index": index})
        for feature, origin in (("sphere", o), ("torus", (5, 0, 0))):
            single_body(feature, origin=origin)
            view()
            state = api.get("/api/session")
            if feature == "sphere":
                point = (2.5, 2.5, math.sqrt(12.5))
            else:
                mesh, indices = state["positions"], state["indices"]
                tris = [[mesh[3*j:3*j + 3] for j in indices[i:i + 3]] for i in range(0, len(indices), 3)]
                tri = max(tris, key=lambda tri: _dot(_cross(_vsub(tri[1], tri[0]), _vsub(tri[2], tri[0])), (1, .7, 1.15)))
                point = [sum(p[i] for p in tri) / 3 for i in range(3)]
            pick("face", 0, point)
            run({}, vector("point", origin), {"topology": "face", "index": 0})
        box()
        view()
        frame = next(f for f in api.get("/api/session")["face_frames"] if f["centroid"] == [5, 5, 10])
        pick("face", frame["id"], frame["centroid"])
        run({}, picked={"topology": "face", "index": frame["id"]})
    elif op == "point_edge_plane":
        state = box((5, 5, 0))
        view((-.9, -.7, -1.15))
        ident = edge(state, (5, 5, 0), (5, 5, 10))
        pick("edge", ident, (5, 5, 5))
        run({"plane_ref": {"origin": [0, 0, 3], "normal": list(up)}}, vector("point", (5, 5, 3)), {"index": ident})
        state = box((0, 0, 2))
        view((-.9, -.7, -1.15))
        ident = edge(state, (0, 0, 2), (10, 0, 2))
        pick("edge", ident, (5, 0, 2))
        run({"plane_ref": "world-xy"}, picked={"index": ident})
    elif op == "point_path":
        state = box()
        first = edge(state, o, x)
        view((-.9, -.7, -1.15))

        def station(result):
            vector("point", (4, 0, 0))(result)
            assert abs(result["point"]["parameter"] - .4) < 1e-6

        pick("edge", first, (5, 0, 0))
        run({"distance": 4}, station, {"index": first})
        view((-.9, -.7, -1.15))
        pick("edge", first, (5, 0, 0))
        run({"distance": 11}, picked={"index": first})
    elif op == "ucs":
        reload()
        args = {"origin": [1, 2, 3], "x": [1, 0, 0], "y": [0, 1, 0]}

        def frame(result):
            ucs = result["works"]["systems"]["ledger-case"]
            assert [ucs[key] for key in ("origin", "xdir", "ydir", "zdir")] == [
                [1, 2, 3], [1, 0, 0], [0, 1, 0], [0, 0, 1],
            ]

        run(args, frame)
        run(dict(args, y=[2, 0, 0]))
    _view_preference(page, None)
    return {"operation": op}


def _open_download(page, fixture: Path) -> None:
    _loc(page, "#open-document").set_input_files(str(fixture))


def _run_compute_all_case(page, api, output_dir: Path) -> dict[str, Any]:
    _reset_case(page, api)
    fixture = REPO_ROOT / "scripts" / "phase1" / "fixtures" / "compute-all-v1.cadworkbench.json"
    sketch, extrusion = "n2", "n3"
    _open_download(page, fixture)
    _wait_until(lambda: any(p["name"] == "width" for p in api.get("/api/session")["parameters"]["user"]))
    initial = api.get("/api/session")
    assert initial["parameters"]["user"][0]["value"] == 20
    assert abs(next(b["physical"]["volume_mm3"] for b in initial["bodies"] if b["id"] == extrusion) - 2000) <= 1e-4
    panel = _loc(page, "#parameters-panel")
    if panel.get_attribute("open") is None:
        panel.locator(":scope > summary").click()
    width = _loc(page, "#user-parameter-rows tr").first
    assert width.locator('input[data-field="name"]').input_value() == "width"
    expression = width.locator('input[data-field="expression"]')

    def compute(draft):
        expression.fill(draft)
        with page.expect_response(lambda r: r.url.endswith("/api/parameters") and r.request.method == "POST") as applied:
            _loc(page, "#replay").click()
        response = applied.value
        assert response.request.post_data_json["action"] == "compute_all"
        return response

    response = compute("24")
    assert response.ok, response.json()
    payload = response.json()
    p1, p2 = (payload["sketch"]["points"][p] for p in ("p1", "p2"))
    assert abs(math.dist(p1, p2) - 12) <= 1e-6
    body = next(item["physical"] for item in payload["bodies"] if item["id"] == extrusion)
    assert body["available"] and abs(body["volume_mm3"] / 10 - 288) <= 1e-4
    assert payload["sketch"]["ok"]
    node = next(n for n in payload["history"] if n["id"] == extrusion)
    assert node["params"]["source_sketch_id"] == sketch

    before_bytes = _save_download(page, output_dir, "compute-all-before-invalid").read_bytes()
    before = api.strict_snapshot()
    response = compute("not_a_number")
    assert response.status == 400 and "undefined sketch parameter" in response.json()["error"]
    assert api.strict_snapshot() == before
    after_bytes = _save_download(page, output_dir, "compute-all-after-invalid").read_bytes()
    assert after_bytes == before_bytes
    assert hashlib.sha256(after_bytes).digest() == hashlib.sha256(before_bytes).digest()
    return {"operation": "compute_all", "sketch": sketch, "extrusion": extrusion}


def _recover_ui(page) -> None:
    button = _loc(page, "#recover-document")
    button.click(timeout=10000)


CURVED_CASES = tuple(
    PlaneCase(f"curved_{shape}_{method.removeprefix('plane_')}", method, {}, {}, {}, f"ui_{shape}")
    for shape in ("cone", "sphere", "loft")
    for method in ("plane_tangent", "plane_perpendicular")
)


def _default_view_pixel(state: dict, xyz: list[float], rect: dict) -> tuple[float, float]:
    bounds = state.get("scene_bbox") or state["bbox"]
    low, high = list(bounds["min"]), list(bounds["max"])
    size = max(40, 1.2 * max(8, *(high[i]-low[i] for i in range(3))))
    for plane in state["works"]["planes"].values():
        origin, n, u = plane["origin"], plane["normal"], plane["xdir"]
        v = _cross(n, u)
        points = [[origin[i] + size/2*(a*u[i]+b*v[i]) for i in range(3)]
                  for a in (-1, 1) for b in (-1, 1)]
        radius = math.hypot(size*.52, size*.1)/2
        label = [origin[i]+.04*n[i]+size*.34*u[i] for i in range(3)]
        points += [[label[i]+sign*radius for i in range(3)] for sign in (-1, 1)]
        for point in points:
            low = [min(low[i], point[i]) for i in range(3)]
            high = [max(high[i], point[i]) for i in range(3)]
    center = [(a+b)/2 for a, b in zip(low, high)]
    scale = math.dist(low, high)
    distance = scale*math.hypot(.9, .7, 1.15)
    direction = [v/math.hypot(.9, .7, 1.15) for v in (.9, .7, 1.15)]
    return _view_pixel(xyz, rect, center, distance, direction)


def _view_pixel(xyz, rect, center, distance, direction):
    right = _cross([0, 1, 0], direction)
    right = [v/math.sqrt(_dot(right, right)) for v in right]
    up = _cross(direction, right)
    relative = _vsub(xyz, center)
    factor = rect["height"]/(2*math.tan(math.pi/8)*(distance-_dot(relative, direction)))
    return (rect["x"]+rect["width"]/2+factor*_dot(relative, right),
            rect["y"]+rect["height"]/2-factor*_dot(relative, up))


def _setup_curved_ui(page, api: ApiClient, shape: str) -> list[float]:
    if shape == "cone":
        _select_next_plane_ui(page, "world-xz")
        _loc(page, 'button[data-op="sketch"]').click()
        _wait_until(lambda: bool(api.get("/api/session").get("sketch")))
        row = _loc(page, "#sketch-constraint-list .sketch-constraint-row").filter(has_text="c_v1")
        row.locator("button").last.click()
        _wait_until(lambda: all(c["id"] != "c_v1" for c in api.get("/api/session")["sketch"]["constraints"]))
        _loc(page, "#sketch-entity-ids").fill("p0")
        _loc(page, "#sketch-fix-origin").click()
        _wait_until(lambda: any(c["kind"] == "fix" for c in api.get("/api/session")["sketch"]["constraints"]))
        _loc(page, "#sketch-constraint-kind").select_option("angle")
        _loc(page, "#sketch-entity-ids").fill("l0, l1")
        _loc(page, "#sketch-dimension-value").fill("70")
        _loc(page, "#sketch-apply-constraint").click()
        _wait_until(lambda: any(c["kind"] == "angle" for c in api.get("/api/session")["sketch"]["constraints"]))
        operation = "sketch_revolve"
    else:
        operation = shape
    if operation in ("sketch_extrude", "sketch_revolve"):
        _apply_sketch_feature_ui(page, operation)
    else:
        _loc(page, f'button[data-op="{operation}"]').click()
    _wait_until(lambda: api.get("/api/session")["history"][-1]["op"] == operation)
    if shape == "loft":
        sections = [[[x+dx, y, z] for x, y in ((0, 0), (8, 0), (8, 8), (0, 8))]
                    for dx, z in ((0, 0), (4, 5), (0, 10))]
        node_id = api.get("/api/session")["history"][-1]["id"]
        row = _loc(page, f'#history li[data-id="{node_id}"]')
        row.locator('[data-field="sections"]').fill(json.dumps(sections))
        with page.expect_response(lambda r: r.url.endswith("/api/session/edit")) as response:
            row.locator("button.replay-one").click()
        if not response.value.ok or response.value.json().get("ok") is not True:
            raise AssertionError("UI three-section curved loft fixture failed")
    page.reload(wait_until="networkidle")
    _open_plane_panel(page, "plane_tangent")
    if not _loc(page, "#construction-plane-use-picked-point").is_disabled():
        raise AssertionError("Use picked point must be disabled before a face hit")
    state = api.get("/api/session")
    canvas = _loc(page, "#view canvas")
    rect = canvas.bounding_box()
    positions, indices = state["positions"], state["indices"]
    candidates = []
    for tri, face_id in enumerate(state["tri_face_ids"]):
        if shape != "sphere" and abs(state["face_frames"][face_id]["normal"][2]) > .95:
            continue
        if shape == "loft" and abs(state["face_frames"][face_id]["normal"][0]) < .5:
            continue
        vertices = [positions[3*index:3*index+3] for index in indices[3*tri:3*tri+3]]
        n = _cross(_vsub(vertices[1], vertices[0]), _vsub(vertices[2], vertices[0]))
        facing = _dot(n, [.9, .7, 1.15])
        if facing > 1e-8:
            candidates.append((facing, [sum(v[i] for v in vertices)/3 for i in range(3)]))
    from playwright.sync_api import TimeoutError as BrowserTimeout
    for _, point in sorted(candidates, reverse=True)[:40]:
        pixel = _default_view_pixel(state, point, rect)
        try:
            with page.expect_response(lambda r: r.url.endswith("/api/session/select"), timeout=1000) as response:
                page.mouse.click(*pixel)
        except BrowserTimeout:
            continue
        if not response.value.ok:
            continue
        selected = response.value.json().get("selection") or {}
        if selected.get("kind") == "face" and selected.get("point"):
            frame = state["face_frames"][selected["id"]]
            if (shape == "sphere" or abs(frame["normal"][2]) < .95) and (shape != "loft" or abs(frame["normal"][0]) > .5):
                _wait_until(lambda: not _loc(page, "#construction-plane-use-picked-point").is_disabled())
                _loc(page, "#construction-plane-cancel").click()
                return selected["point"]
    raise AssertionError(f"could not canvas-pick a curved {shape} face with a surface point")


def _run_plane_case(page, api: ApiClient, case: PlaneCase, output_dir: Path) -> dict[str, Any]:
    _reset_case(page, api)
    picked = None
    if case.setup.startswith("ui_"):
        shape = case.setup[3:]
        picked = _setup_curved_ui(page, api, shape)
        def changed_point(angle):
            x, y, z = picked
            if shape == "loft":
                new_z = z + (2*angle if z < 8 else -2*angle)
                return [x+.16*new_z*(10-new_z)-.16*z*(10-z), y, new_z]
            return [x*math.cos(angle)-y*math.sin(angle), x*math.sin(angle)+y*math.cos(angle), z]
        fields = {"point": picked}
        edits, alternate = {"point": changed_point(.3)}, {"point": changed_point(.6)}
        if case.method == "plane_perpendicular":
            fields = {"reference_mode": "face", "face_mode": "point", **fields, "angle_deg": 17}
            edits["angle_deg"], alternate["angle_deg"] = 58, 79
        case = PlaneCase(case.name, case.method, fields, edits, alternate, case.setup)
    elif case.setup == "cylinder":
        _setup_cylinder(api)
    elif case.setup == "parallel_planes":
        refs = _setup_parallel_planes(api)
        case_fields = {key: refs.get(value[2:], value) if isinstance(value, str) and value.startswith("__midplane_") else value
                       for key, value in case.fields.items()}
        edit_fields = {key: refs.get(value[2:], value) if isinstance(value, str) and value.startswith("__midplane_") else value
                       for key, value in case.edit_fields.items()}
        alternate_fields = {key: refs.get(value[2:], value) if isinstance(value, str) and value.startswith("__midplane_") else value
                            for key, value in case.alternate_fields.items()}
        case = PlaneCase(case.name, case.method, case_fields, edit_fields, alternate_fields, case.setup)
    page.reload(wait_until="domcontentloaded")

    screenshot = output_dir / "screenshots" / f"{case.name}-point-panel.png" if picked is not None else None
    _create_plane_ui(page, case.method, case.fields, use_picked_point=picked is not None, screenshot=screenshot)
    state = api.get("/api/session")
    plane_node = state["history"][-1]
    if plane_node["op"] != case.method:
        raise AssertionError(f"expected {case.method} in UI timeline, got {plane_node['op']}")
    plane_ref = state["plane"]["ref"]
    plane_name = state["plane"]["name"]
    if not plane_ref or not plane_name:
        raise AssertionError("created plane has no stable reference/name")
    assert_frame(state["plane"])

    original_feature = _create_profile_and_extrude(page, api, plane_ref)["feature"]
    old_session = api.get("/api/session")
    old_frame = old_session["plane"]
    old_measure = _active_measurement(old_session)
    _edit_plane_ui(page, plane_node["id"], case.edit_fields)
    edited = api.get("/api/session")
    new_frame = edited["plane"]
    assert_frame(new_frame)
    if new_frame["ref"] != plane_ref or new_frame["name"] != plane_name:
        raise AssertionError("plane edit changed the stable ref or name")
    if not _frames_differ(old_frame, new_frame):
        raise AssertionError("plane frame did not change after editing nondefault values")
    current_plane_node = next(row for row in edited["history"] if row["id"] == plane_node["id"])
    feature = next(row for row in reversed(edited["history"]) if row["op"] == "sketch_extrude")
    if (feature["id"] != original_feature["id"]
            or feature["params"].get("source_sketch_id") != original_feature["params"].get("source_sketch_id")):
        raise AssertionError("plane edit replaced the downstream feature or source_sketch_id")
    if feature["params"].get("source_sketch_id") != next(
        row["id"] for row in reversed(edited["history"]) if row["op"] == "sketch"
    ):
        raise AssertionError("plane edit changed the downstream source sketch binding")
    feature_plane = (feature["params"].get("sketch") or {}).get("plane_ref")
    sketch_plane = next(row["params"].get("plane_ref") for row in reversed(edited["history"]) if row["op"] == "sketch")
    if feature_plane != plane_ref or sketch_plane != plane_ref:
        raise AssertionError("plane edit changed the downstream plane_ref")
    if case.method == "plane_tangent":
        if current_plane_node["params"].get("body_id") != plane_node["params"].get("body_id"):
            raise AssertionError("tangent edit changed the captured source body")
    new_measure = _active_measurement(edited)
    _assert_geometry_follows_plane(old_frame, new_frame, old_measure, new_measure)
    if not any(abs(float(old_session["bbox"][end][i]) - float(edited["bbox"][end][i])) > 1e-5
               for end in ("min", "max") for i in range(3)):
        raise AssertionError("solid bounding box did not move/rotate after plane edit")

    fixture = _save_download(page, output_dir, case.name)
    saved_state = api.snapshot()
    _edit_plane_ui(page, plane_node["id"], case.alternate_fields)
    if api.snapshot() == saved_state:
        raise AssertionError("post-save UI edit did not alter model state")
    _open_download(page, fixture)
    _wait_until(lambda: api.snapshot() == saved_state)
    _edit_plane_ui(page, plane_node["id"], case.alternate_fields)
    _recover_ui(page)
    _wait_until(lambda: api.snapshot() == saved_state)
    return {
        "method": case.method,
        "canvas_picked_point": picked,
        "point_panel_screenshot": str(screenshot) if screenshot else None,
        "plane_node_id": plane_node["id"],
        "plane_ref": plane_ref,
        "stable_name": plane_name,
        "frame_before_edit": old_frame,
        "frame_after_edit": new_frame,
        "volume_mm3": new_measure["volume_mm3"],
        "centroid_before_edit_mm": old_measure["centroid_mm"],
        "centroid_after_edit_mm": new_measure["centroid_mm"],
        "source_sketch_id": feature["params"].get("source_sketch_id"),
        "fixture": _fixture_provenance(fixture),
        "bbox_before_edit": old_session["bbox"],
        "bbox_after_edit": edited["bbox"],
    }


PICKED_METHODS = ("plane_points", "plane_two_edges", "plane_angle", "plane_along_path")
PATH_CASES = ("curved-edge", "two-edge-chain", "sketch-spline")


def _edit_box_ui(page, body_id: str, length: float) -> None:
    row = _loc(page, f'#history li[data-id="{body_id}"]')
    row.locator('[data-field="length"]').fill(str(length))
    with page.expect_response(lambda response: response.url.endswith("/api/session/edit")) as result:
        row.locator("button.replay-one").click()
    if not result.value.ok or result.value.json().get("ok") is not True:
        raise AssertionError("upstream UI box dimension edit failed")


def _run_picked_case(page, api: ApiClient, method: str, output_dir: Path) -> dict[str, Any]:
    _reset_case(page, api)
    if method == "plane_angle":
        _loc(page, 'button[data-op="revolve"]').click()
        _wait_until(lambda: api.get("/api/session")["history"][-1]["op"] == "revolve")
        page.reload(wait_until="networkidle")
        curved = api.get("/api/session")
        _open_plane_panel(page, method)
        _loc(page, '[data-construction-pick="axis"]').click()
        points = [edge[index:index+3] for edge, frame in zip(curved["edges"], curved["edge_frames"])
                  if not frame["is_straight"] for index in range(0, len(edge), 3)]
        point = max(points, key=lambda p: _dot(p, [.9, .7, 1.15]))
        rect = _loc(page, "#view canvas").bounding_box()
        before = api.strict_snapshot()
        page.mouse.click(*_default_view_pixel(curved, point, rect))
        _wait_until(lambda: "requires a straight edge" in _page_status(page))
        if api.strict_snapshot() != before:
            raise AssertionError("curved edge capture rejection changed model/selection/document")
        _reset_case(page, api)
    _loc(page, 'button[data-op="box"]').click()
    _wait_until(lambda: api.get("/api/session")["history"][-1]["op"] == "box")
    page.reload(wait_until="networkidle")
    state = api.get("/api/session")
    body_id = state["active_body_id"]
    if method == "plane_points":
        targets = [("a", "vertex", [10, 0, 0]), ("b", "vertex", [10, 10, 0]), ("c", "vertex", [10, 0, 10])]
    elif method == "plane_two_edges":
        targets = [("edge_a", "edge", [10, 5, 10]), ("edge_b", "edge", [5, 0, 10])]
    else:
        targets = [("axis" if method == "plane_angle" else "path", "edge", [10, 5, 0])]
    _open_plane_panel(page, method)
    if method == "plane_angle":
        _fill_fields(page, {"angle_deg": 41})
    if method == "plane_along_path":
        _fill_fields(page, {"extent_mode": "fraction", "fraction": .63})
    rect = _loc(page, "#view canvas").bounding_box()
    expected = {}
    for index, (slot, kind, point) in enumerate(targets):
        button = _loc(page, f'[data-construction-pick="{slot}"]')
        if index == 0:
            button.click()
        elif "active" not in (button.get_attribute("class") or "").split():
            raise AssertionError("reference capture did not auto-advance")
        frames = state["vertices" if kind == "vertex" else "edge_frames"]
        frame = next(f for f in frames if (f["position"] == point if kind == "vertex" else
                     all(abs((f["start"][i]+f["end"][i])/2-point[i]) < 1e-6 for i in range(3))))
        pixel = _default_view_pixel(state, point, rect)
        page.mouse.click(*pixel)
        _wait_until(lambda: f"#{frame['id']} " in button.inner_text())
        if method == "plane_points" and index == 0:
            armed = output_dir / "screenshots" / "picked-vertices-armed.png"
            armed.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(armed), full_page=True)
        expected[slot] = frame["id"]
    screenshot = output_dir / "screenshots" / f"picked-{method}.png"
    screenshot.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(screenshot), full_page=True)
    _loc(page, "#construction-plane-create").click()
    _loc(page, "#construction-plane-panel").wait_for(state="hidden", timeout=20000)
    state = api.get("/api/session")
    node, plane_ref = state["history"][-1], state["plane"]["ref"]
    refs = {"path": node["params"]["path_edges"][0]} if method == "plane_along_path" else node["params"]["picked_refs"]
    if {slot: ref["query"]["index"] for slot, ref in refs.items()} != expected or any(ref["body_id"] != body_id for ref in refs.values()):
        raise AssertionError("canvas-picked body-bound queries were not persisted")
    assert_frame(state["plane"])
    original_feature = _create_profile_and_extrude(page, api, plane_ref)["feature"]
    before = api.get("/api/session")
    _edit_box_ui(page, body_id, 17)
    after = api.get("/api/session")
    if not _frames_differ(before["plane"], after["plane"]) or before["bbox"] == after["bbox"]:
        raise AssertionError("upstream box edit did not recompute the picked plane and solid")
    _assert_geometry_follows_plane(before["plane"], after["plane"], _active_measurement(before), _active_measurement(after))
    feature = next(row for row in after["history"] if row["id"] == original_feature["id"])
    plane_node = next(row for row in after["history"] if row["id"] == node["id"])
    if (feature["params"]["source_sketch_id"] != original_feature["params"]["source_sketch_id"]
            or feature["params"]["sketch"]["plane_ref"] != plane_ref
            or ({"path": plane_node["params"]["path_edges"][0]} if method == "plane_along_path" else plane_node["params"]["picked_refs"]) != refs):
        raise AssertionError("upstream edit changed reference or sketch identities")
    fixture = _save_download(page, output_dir, f"picked-{method}")
    saved = api.snapshot()
    _edit_box_ui(page, body_id, 23)
    _open_download(page, fixture)
    _wait_until(lambda: api.snapshot() == saved)
    _edit_box_ui(page, body_id, 27)
    _recover_ui(page)
    _wait_until(lambda: api.snapshot() == saved)
    return {"picked_refs": refs, "curved_edge_capture_rejected": method == "plane_angle",
            "fixture": _fixture_provenance(fixture), "screenshot": str(screenshot),
            "plane_ref": plane_ref, "frame_before": before["plane"], "frame_after": after["plane"]}


def _create_spline_ui(page) -> None:
    button = _loc(page, "#sk-spline")
    tool_panel = bool(button.get_attribute("data-sketch-tool"))
    if tool_panel:
        _loc(page, 'details.sketch-menu:has(#sk-spline) > summary').click()
        _loc(page, 'details:has(> .sketch-submenu > #sk-spline) > summary').click()
    button.click()
    if tool_panel:
        _loc(page, "#sketch-tool-points").fill("[[1,2],[3,1],[5,2],[3,3]]")
        _loc(page, "#sketch-tool-apply").click()


def _run_path_case(page, api: ApiClient, case: str, output_dir: Path) -> dict[str, Any]:
    _reset_case(page, api)
    op = "revolve" if case == "curved-edge" else "box"
    _loc(page, f'button[data-op="{op}"]').click()
    _wait_until(lambda: api.get("/api/session")["history"][-1]["op"] == op)
    page.reload(wait_until="networkidle")
    state = api.get("/api/session")
    source_id = state["active_body_id"]
    if case == "sketch-spline":
        _create_plane_ui(page, "plane_offset", {"reference_mode": "plane", "plane_ref": "world-xy", "distance": 17})
        state = api.get("/api/session")
        source_id = state["history"][-1]["id"]
        _select_next_plane_ui(page, state["plane"]["ref"])
        _loc(page, 'button[data-op="sketch"]').click()
        _wait_until(lambda: api.get("/api/session")["history"][-1]["op"] == "sketch")
        _create_spline_ui(page)
        _wait_until(lambda: bool((api.get("/api/session").get("sketch") or {}).get("splines")))
        sketch = next(row for row in reversed(api.get("/api/session")["history"]) if row["op"] == "sketch")
        _create_plane_ui(page, "plane_along_path", {"path_mode": "sketch", "path_sketch_id": sketch["id"],
            "path_entity_ids": next(iter(sketch["params"]["splines"])), "extent_mode": "fraction", "fraction": .21})
    else:
        _open_plane_panel(page, "plane_along_path")
        _fill_fields(page, {"extent_mode": "fraction", "fraction": .21})
        button = _loc(page, '[data-construction-pick="path"]')
        button.click()
        rect = _loc(page, "#view canvas").bounding_box()
        if case == "curved-edge":
            candidates = [(f, edge[i:i+3]) for f, edge in zip(state["edge_frames"], state["edges"])
                          if not f["is_straight"] for i in range(0, len(edge), 3)]
            targets = [max(candidates, key=lambda item: _dot(item[1], [.9, .7, 1.15]))]
        else:
            targets = [(next(f for f in state["edge_frames"] if all(abs((f["start"][i]+f["end"][i])/2-p[i]) < 1e-6 for i in range(3))), p)
                       for p in ([10, 5, 10], [5, 0, 10])]
        for frame, point in targets:
            page.mouse.click(*_default_view_pixel(state, point, rect))
            _wait_until(lambda: f"#{frame['id']} " in button.inner_text())
        screenshot = output_dir / "screenshots" / f"path-{case}-picked.png"
        screenshot.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(screenshot), full_page=True)
        _loc(page, "#construction-plane-create").click()
        _loc(page, "#construction-plane-panel").wait_for(state="hidden", timeout=20000)
    state = api.get("/api/session")
    plane_id, plane_ref = state["history"][-1]["id"], state["plane"]["ref"]
    binding = {key: state["history"][-1]["params"].get(key) for key in ("path_edges", "sketch_path")}
    _loc(page, f'#history li[data-id="{plane_id}"] button.replay-one').click()
    _loc(page, "#construction-plane-panel").wait_for(state="visible", timeout=10000)
    screenshot = output_dir / "screenshots" / f"path-{case}-panel.png"
    screenshot.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(screenshot), full_page=True)
    _loc(page, "#construction-plane-clear-picks").click()
    if _loc(page, '[data-plane-field="path_mode"]').input_value() != "segment":
        raise AssertionError("clearing path references did not restore typed-segment mode")
    _loc(page, "#construction-plane-cancel").click()
    original = _create_profile_and_extrude(page, api, plane_ref)["feature"]
    before = api.get("/api/session")
    def assert_recomputed(previous):
        after = api.get("/api/session")
        if not _frames_differ(previous["plane"], after["plane"]) or previous["bbox"] == after["bbox"]:
            raise AssertionError("live path edit did not change frame and solid")
        assert_frame(after["plane"])
        _assert_geometry_follows_plane(previous["plane"], after["plane"], _active_measurement(previous), _active_measurement(after))
        feature = next(row for row in after["history"] if row["id"] == original["id"])
        path_node = next(row for row in after["history"] if row["id"] == plane_id)
        if {key: path_node["params"].get(key) for key in binding} != binding:
            raise AssertionError("path edits changed the captured source references")
        if feature["params"]["source_sketch_id"] != original["params"]["source_sketch_id"] or feature["params"]["sketch"]["plane_ref"] != plane_ref:
            raise AssertionError("path edits changed downstream sketch identity")
        return after
    _edit_plane_ui(page, plane_id, {"fraction": .63})
    changed = assert_recomputed(before)
    if case == "sketch-spline":
        _edit_plane_ui(page, source_id, {"distance": 27})
    else:
        field = "outer" if case == "curved-edge" else "length"
        row = _loc(page, f'#history li[data-id="{source_id}"]')
        row.locator(f'input[data-field="{field}"]').fill("7" if case == "curved-edge" else "17")
        with page.expect_response(lambda response: response.url.endswith("/api/session/edit")) as response:
            row.locator("button.replay-one").click()
        if not response.value.ok or response.value.json().get("ok") is not True:
            raise AssertionError("upstream path source edit failed")
    after = assert_recomputed(changed)
    _edit_plane_ui(page, plane_id, {"extent_mode": "distance", "distance": after["plane"]["path_length"]*.41})
    final = assert_recomputed(after)
    fixture = _save_download(page, output_dir, f"path-{case}")
    saved = api.snapshot()
    _edit_plane_ui(page, plane_id, {"distance": final["plane"]["path_length"]*.52})
    _open_download(page, fixture)
    _wait_until(lambda: api.snapshot() == saved)
    _edit_plane_ui(page, plane_id, {"distance": final["plane"]["path_length"]*.71})
    _recover_ui(page)
    _wait_until(lambda: api.snapshot() == saved)
    return {"plane_ref": plane_ref, "source_id": source_id, "frame_before": before["plane"], "frame_after": final["plane"],
            "binding": binding, "screenshot": str(screenshot), "fixture": _fixture_provenance(fixture),
            "source": "UI sketch spline" if case == "sketch-spline" else "real canvas model-edge clicks"}


def _faces_by_z(state: dict, planar: bool) -> list[int]:
    result = []
    for index, frame in enumerate(state.get("face_frames") or []):
        normal = frame.get("normal", [0, 0, 0])
        is_planar_cap = abs(float(normal[2])) > 0.9
        if is_planar_cap == planar:
            result.append(int(frame.get("id", index)))
    if not result:
        raise AssertionError(f"fixture has no {'planar cap' if planar else 'curved side'} face")
    return result


def _add_union(api: ApiClient, x_offset: float = 0.0, independent: bool = False) -> str:
    first = _setup_post(api, "/api/session/apply", {
        "op": "cylinder", "args": {"origin": [x_offset, 0, 0], "radius": 5, "height": 10,
                                         **({"new_body": True} if independent else {})},
    })
    target_id = first["active_body_id"]
    tool_id = _setup_post(api, "/api/session/apply", {
        "op": "cylinder", "args": {"origin": [x_offset + 6, 0, 0], "radius": 5,
                                         "height": 10, "new_body": True},
    })["active_body_id"]
    _setup_post(api, "/api/session/apply", {
        "op": "combine", "args": {"operation": "union", "target_body_id": target_id,
                                      "tool_body_ids": [tool_id], "keep_tools": False},
    })
    return target_id


def _tangent_face_for(state: dict, point: list[float]) -> int:
    scored = []
    for index, frame in enumerate(state.get("face_frames") or []):
        normal = [float(value) for value in frame.get("normal", [0, 0, 0])]
        if abs(normal[2]) > 0.5:
            continue
        centroid = [float(value) for value in frame["centroid"]]
        scored.append((math.dist(centroid, point), int(frame.get("id", index))))
    if not scored:
        raise AssertionError(f"could not identify cylindrical face near tangent point {point}")
    return min(scored)[1]


def _create_face_plane(page, api: ApiClient, method: str, params: dict[str, Any]) -> tuple[str, dict]:
    _create_plane_ui(page, method, params)
    state = api.get("/api/session")
    node = state["history"][-1]
    if node["op"] != method:
        raise AssertionError(f"expected face plane {method}, got {node['op']}")
    return node["id"], state


def _assert_ui_rebind_failure(page, api: ApiClient, node_id: str, params: dict[str, Any]) -> dict[str, Any]:
    before = api.strict_snapshot()
    status_before = _page_status(page)
    _edit_plane_ui(page, node_id, params, rebind_face=True, expect_failure=True)
    after = api.strict_snapshot()
    if after != before:
        raise AssertionError("rejected face rebind mutated session or serialized document")
    status_after = _page_status(page)
    if not status_after or status_after == status_before:
        raise AssertionError("rejected face rebind did not show a visible UI error")
    return {"visible_error": status_after, "strict_state_and_document_equality": True}


def _run_face_safety_case(page, api: ApiClient, method: str, output_dir: Path) -> dict[str, Any]:
    _reset_case(page, api)
    if method == "plane_tangent":
        captured_body = _add_union(api)
        other_body = _add_union(api, independent=True)
        _setup_post(api, "/api/session/active-body", {"body_id": captured_body})
        state = api.get("/api/session")
        first_point, second_point = [-5, 0, 5], [11, 0, 5]
        first_face = _tangent_face_for(state, first_point)
        second_face = _tangent_face_for(state, second_point)
        if first_face == second_face:
            raise AssertionError("union fixture must expose two different cylindrical faces")
        _setup_post(api, "/api/session/select", {"kind": "face", "id": first_face, "body_id": captured_body})
        params = {"point": first_point}
    else:
        captured_body = _setup_post(api, "/api/session/apply", {
            "op": "cylinder", "args": {"origin": [0, 0, 0], "radius": 5, "height": 10},
        })["active_body_id"]
        other_body = _setup_post(api, "/api/session/apply", {
            "op": "cylinder", "args": {"origin": [0, 0, 0], "radius": 5, "height": 10, "new_body": True},
        })["active_body_id"]
        _setup_post(api, "/api/session/active-body", {"body_id": captured_body})
        state = api.get("/api/session")
        caps = _faces_by_z(state, True)
        first_face, second_face = caps[:2]
        _setup_post(api, "/api/session/select", {"kind": "face", "id": first_face, "body_id": captured_body})
        params = {"reference_mode": "face", "distance": 1.7} if method == "plane_offset" else {
            "reference_mode": "face", "direction_u": 1.0, "direction_v": 0.0,
            "u": 1.0, "v": 0.0,
        }
        second_point = None
    page.reload(wait_until="domcontentloaded")
    node_id, created = _create_face_plane(page, api, method, params)
    captured_ref = next(row for row in created["history"] if row["id"] == node_id)["params"].get("body_id")
    if captured_ref != captured_body:
        raise AssertionError("face plane did not capture the selected body")
    old_query, old_frame = created["history"][-1].get("query"), created["plane"]

    _setup_post(api, "/api/session/select", {
        "kind": "face", "id": second_face, "body_id": captured_body,
    })
    page.reload(wait_until="domcontentloaded")
    edit_params = {"point": second_point} if method == "plane_tangent" else params
    _edit_plane_ui(page, node_id, edit_params, rebind_face=True)
    rebound = api.get("/api/session")
    rebound_node = next(row for row in rebound["history"] if row["id"] == node_id)
    if rebound_node.get("query") == old_query or rebound_node["params"].get("body_id") != captured_body:
        raise AssertionError("same-solid face rebind did not update query while retaining body_id")
    if not _frames_differ(old_frame, rebound["plane"]):
        raise AssertionError("same-solid face rebind did not change the plane frame")
    if created["bodies"] != rebound["bodies"]:
        raise AssertionError("face-plane rebind changed solid geometry")

    _setup_post(api, "/api/session/active-body", {"body_id": other_body})
    other_state = api.get("/api/session")
    other_face = _tangent_face_for(other_state, first_point) if method == "plane_tangent" else _faces_by_z(other_state, True)[0]
    _setup_post(api, "/api/session/select", {"kind": "face", "id": other_face, "body_id": other_body})
    page.reload(wait_until="domcontentloaded")
    rejections = {"cross_body": _assert_ui_rebind_failure(page, api, node_id, edit_params)}

    _setup_post(api, "/api/session/active-body", {"body_id": captured_body})
    state = api.get("/api/session")
    if method == "plane_tangent":
        wrong_face = _faces_by_z(state, True)[0]
        wrong_kind, wrong_id = "face", wrong_face
    else:
        curved_faces = _faces_by_z(state, False)
        wrong_kind, wrong_id = "face", curved_faces[0]
    _setup_post(api, "/api/session/select", {"kind": wrong_kind, "id": wrong_id, "body_id": captured_body})
    page.reload(wait_until="domcontentloaded")
    rejections["wrong_face_type"] = _assert_ui_rebind_failure(page, api, node_id, edit_params)

    state = api.get("/api/session")
    edge_frames = state.get("edge_frames") or []
    if edge_frames:
        _setup_post(api, "/api/session/select", {
            "kind": "edge", "id": edge_frames[0].get("id", 0), "body_id": captured_body,
        })
        page.reload(wait_until="domcontentloaded")
        rejections["edge_selection"] = _assert_ui_rebind_failure(page, api, node_id, edit_params)
    else:
        raise AssertionError("safety fixture exposes no edge for wrong-selection rejection")
    return {
        "method": method,
        "captured_body_id": captured_body,
        "other_body_id": other_body,
        "query_before": old_query,
        "query_after": rebound_node.get("query"),
        "rejections": rejections,
    }


def _run_nonlatest_persistence_case(page, api: ApiClient, output_dir: Path) -> dict[str, Any]:
    _reset_case(page, api)
    first_body = api.get("/api/session")["active_body_id"]
    second_body = _setup_post(api, "/api/session/apply", {
        "op": "box", "args": {"origin": [20, 0, 0], "new_body": True},
    })["active_body_id"]
    _setup_post(api, "/api/session/active-body", {"body_id": first_body})
    page.reload(wait_until="domcontentloaded")
    _create_plane_ui(page, "plane_offset", {"reference_mode": "plane", "plane_ref": "world-xy", "distance": 17})
    plane_ref = api.get("/api/session")["plane"]["ref"]
    fixture = _save_download(page, output_dir, "nonlatest-selected-body")
    saved = api.snapshot()
    if saved["session"]["active_body_id"] != first_body:
        raise AssertionError("fixture did not save the nonlatest selected body")
    _setup_post(api, "/api/session/active-body", {"body_id": second_body})
    _open_download(page, fixture)
    _wait_until(lambda: api.snapshot() == saved)
    _setup_post(api, "/api/session/active-body", {"body_id": second_body})
    _recover_ui(page)
    _wait_until(lambda: api.snapshot() == saved)
    return {"first_body_id": first_body, "second_body_id": second_body, "plane_ref": plane_ref,
            "fixture": _fixture_provenance(fixture)}


def _screenshot_failure(page, output_dir: Path, case_name: str, result: dict[str, Any]) -> None:
    target = output_dir / "screenshots" / f"{case_name}.png"
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        page.screenshot(path=str(target), full_page=True, timeout=10000)
    except Exception as exc:
        result["screenshot_error"] = str(exc)
    else:
        result["screenshot"] = str(target)


def _source_checks(args: argparse.Namespace, output_dir: Path) -> list[dict[str, Any]]:
    scripts = (
        "scripts/phase2/test_construction_planes.py",
        "scripts/phase1/test_cumulative_modeling.py",
        "scripts/phase1/test_document_recovery.py",
        "scripts/phase0/harness.py",
        "scripts/phase1/viewer.py",
    )
    commands = [[args.python, script] + (["--check"] if script.endswith("viewer.py") else []) for script in scripts]
    commands.append(["node", "--test", "scripts/phase1/test_ui_i18n.mjs"])
    results = []
    for index, command in enumerate(commands):
        log_path = output_dir / "source" / f"{index + 1}-{Path(command[-1]).stem}.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            completed = subprocess.run(command, cwd=args.app_root, capture_output=True, text=True, timeout=280)
            output = completed.stdout + completed.stderr
            returncode = completed.returncode
        except (OSError, subprocess.TimeoutExpired) as exc:
            output, returncode = str(exc), -1
        log_path.write_text(output, encoding="utf-8")
        tail = "\n".join(output.splitlines()[-20:])
        results.append({"command": command, "evidence_tier": "source",
                        "status": "passed" if returncode == 0 else "failed", "returncode": returncode,
                        "log": str(log_path), "tail": tail})
        print(f"SOURCE {' '.join(command)}\n{tail}\nExit code: {returncode}", flush=True)
    return results


def _assertion_names(case_id: str) -> list[str]:
    if case_id == "compute-all-fx-param-timeline":
        return ["Compute All click updates measured sketch height and extruded area",
                "undefined parameter rejects without changing the active or saved document"]
    if case_id.startswith("ledger-plane-"):
        picks = ["projected canvas clicks select exact native references"] if case_id in {
            "ledger-plane-plane_tangent", "ledger-plane-plane_two_edges",
        } else []
        return picks + ["specified numeric fixture creates expected plane via UI", "invalid input rejected or stale choice unavailable",
                "session, document and UI-saved bytes unchanged"]
    if case_id.startswith("construction-"):
        picks = ["projected canvas clicks select exact native references"] if case_id.removeprefix("construction-") in {
            "axis_analytic", "axis_normal", "axis_edge", "point_vertex", "point_edges", "point_center",
            "point_edge_plane", "point_path",
        } else []
        return picks + ["UI prompt creates expected work feature", "invalid UI operation rejects",
                "session, document and UI-saved bytes unchanged"]
    if case_id.startswith("path-"):
        return ["UI path source creation and capture", "UI downstream sketch/extrude", "fraction and arc-length edits recompute",
                "upstream source edit recomputes", "stable sketch and plane references", "rigid centroid transform and unchanged positive volume",
                "UI Save/Open/Recover canonical equality"]
    if case_id.startswith("picked-"):
        return ["UI box fixture", "real canvas edge/vertex clicks and auto-advance", "body-bound queries persisted",
                "UI downstream sketch/extrude", "UI upstream dimension edit recomputes plane/sketch/solid",
                "stable plane_ref/source_sketch_id/captured queries", "centroid rigid transform and same positive volume",
                "UI Save/Open/Recover canonical equality"]
    if case_id.startswith("plane-"):
        return (["UI fixture creation", "real canvas face pick and Use picked point"] if case_id.startswith("plane-curved_") else []) + ["UI nondefault creation", "finite orthonormal frame and named ref", "UI select next sketch",
                "UI sketch and closed-spline profile and extrude", "stable source_sketch_id and plane_ref",
                "changed frame and solid bbox", "centroid follows rigid old-to-new frame transform",
                "same positive volume", "UI save/download then alter then Open", "UI alter then Recover",
                "canonical history/geometry/work-features/active-body/selection/document equality"]
    if case_id.startswith("safety-"):
        return ["UI same-original-solid changed-face rebind", "query and frame changed",
                "captured body_id and solid geometry unchanged", "visible cross-solid rejection",
                "visible wrong-face-type rejection", "visible edge-selection rejection",
                "strict full-session and document equality for each rejection"]
    return ["nonlatest selected body with construction plane", "UI save/download and Open",
            "UI Recover last saved", "canonical state and document equality including selected body and planes"]


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", help="Existing dedicated disposable app URL; default starts an isolated viewer")
    parser.add_argument("--allow-reset", action="store_true", help="Acknowledge this app instance will be reset and saved to")
    parser.add_argument("--allow-remote", "--allow-non-loopback", dest="allow_non_loopback", action="store_true", help="Extra approval to mutate a non-loopback --base-url")
    parser.add_argument("--app-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--browser-executable", help="Installed Chrome/Chromium binary; otherwise Playwright Chromium is used")
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--out", "--output-dir", dest="output_dir", type=Path, default=Path.home() / "construction-plane-acceptance")
    parser.add_argument("--revision", help="Supplied external-app revision; recorded as unverified")
    parser.add_argument("--startup-timeout", type=float, default=30.0)
    parser.add_argument("--source-checks", action="store_true", help="Also run existing source suites after the browser suite; record separate source-tier results")
    args = parser.parse_args(argv)
    if args.base_url and not args.allow_reset:
        parser.error("--base-url requires --allow-reset; use only a dedicated disposable test instance")
    if not args.base_url and (args.allow_reset or args.allow_non_loopback):
        parser.error("--allow-reset/--allow-non-loopback apply only with --base-url")
    if args.startup_timeout <= 0:
        parser.error("--startup-timeout must be positive")
    return args


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    output_dir = args.output_dir.resolve()
    args.output_dir = output_dir
    report: dict[str, Any] = {
        "schema_version": 1,
        "evidence_tier": "browser-integrated",
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "target": None,
        "app_revision": (
            {"revision": args.revision, "dirty": None, "source": "supplied-unverified"}
            if args.base_url else _git_provenance(Path(args.app_root).resolve())
        ),
        "harness": {
            "git": _git_provenance(REPO_ROOT),
            "sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "platform": platform.platform(),
            "python": sys.version,
        },
        "browser": None,
        "setup_actions": [],
        "unsupported_cases": [],
        "support_limits": SUPPORTED_LIMITS,
        "fixture_provenance": {
            "source": "scripts/phase2/test_construction_planes.py",
            "source_sha256": hashlib.sha256((REPO_ROOT / "scripts/phase2/test_construction_planes.py").read_bytes()).hexdigest(),
            "case_table_sha256": hashlib.sha256(json.dumps([asdict(case) for case in PLANE_CASES + CURVED_CASES], sort_keys=True).encode()).hexdigest(),
        },
        "source_checks": [],
        "cases": [
            {"id": f"plane-{case.name}", "status": "not_run", "evidence": []} for case in PLANE_CASES + CURVED_CASES
        ] + [
            {"id": f"safety-{method}", "status": "not_run", "evidence": []}
            for method in ("plane_offset", "plane_perpendicular", "plane_tangent")
        ] + [{"id": "persistence-nonlatest-body", "status": "not_run", "evidence": []}]
          + [{"id": f"picked-{method}", "status": "not_run", "evidence": []} for method in PICKED_METHODS]
          + [{"id": f"path-{case}", "status": "not_run", "evidence": []} for case in PATH_CASES]
          + [{"id": f"construction-{op}", "status": "not_run", "evidence": []} for op in CONSTRUCTION_PROMPT_OPS]
          + [{"id": f"ledger-plane-{method}", "status": "not_run", "evidence": []} for method in METHODS]
          + [{"id": "compute-all-fx-param-timeline", "status": "not_run", "evidence": []}],
        "limitations": [
            "Legacy safety selections use HTTP. Curved face and picked-reference cases use real canvas clicks targeted from read-only mesh snapshots.",
            "External app revision is not verifiable from current public API and is recorded only if supplied.",
            "Revolve plane propagation is covered by the existing source test test_rotated_plane_sketch_extrude_and_revolve_replay, not browser UI coverage.",
            "This runner provides browser-integrated evidence only; it does not claim native macOS evidence.",
        ],
    }
    for case_result in report["cases"]:
        case_result["evidence_tier"] = "browser-integrated"
        case_result["assertions"] = [{"name": name, "status": "not_run"} for name in _assertion_names(case_result["id"])]
    output_dir.mkdir(parents=True, exist_ok=True)
    page = None
    exit_code = 1
    try:
        with isolated_app(args, report) as base_url:
            try:
                from playwright.sync_api import sync_playwright
            except ImportError as exc:
                raise RuntimeError(
                    "Playwright is an optional dev dependency; install requirements-dev.txt and Chromium first"
                ) from exc
            api = ApiClient(base_url, report["setup_actions"])
            with sync_playwright() as playwright:
                launch_args = {"headless": not args.headed}
                if args.browser_executable:
                    launch_args["executable_path"] = args.browser_executable
                browser = playwright.chromium.launch(**launch_args)
                report["browser"] = {
                    "engine": "chromium",
                    "version": browser.version,
                    "executable": args.browser_executable or "playwright-bundled-chromium",
                    "headed": bool(args.headed),
                }
                context = browser.new_context(accept_downloads=True, viewport={"width": 1440, "height": 1000})
                page = context.new_page()
                page.goto(base_url + "/", wait_until="domcontentloaded", timeout=30000)
                page.locator("#construction-plane-open-panel").wait_for(state="visible", timeout=15000)
                all_cases = (
                    [(f"plane-{case.name}", lambda case=case: _run_plane_case(page, api, case, output_dir))
                     for case in PLANE_CASES + CURVED_CASES]
                    + [(f"safety-{method}", lambda method=method: _run_face_safety_case(page, api, method, output_dir))
                       for method in ("plane_offset", "plane_perpendicular", "plane_tangent")]
                    + [("persistence-nonlatest-body", lambda: _run_nonlatest_persistence_case(page, api, output_dir))]
                    + [(f"picked-{method}", lambda method=method: _run_picked_case(page, api, method, output_dir)) for method in PICKED_METHODS]
                    + [(f"path-{case}", lambda case=case: _run_path_case(page, api, case, output_dir)) for case in PATH_CASES]
                    + [(f"construction-{op}", lambda op=op: _run_construction_prompt_case(page, api, op, output_dir))
                       for op in CONSTRUCTION_PROMPT_OPS]
                    + [(f"ledger-plane-{method}", lambda method=method: _run_ledger_plane_case(page, api, method, output_dir))
                       for method in METHODS]
                    + [("compute-all-fx-param-timeline", lambda: _run_compute_all_case(page, api, output_dir))]
                )
                for case_id, action in all_cases:
                    result = next(row for row in report["cases"] if row["id"] == case_id)
                    try:
                        result["details"] = action()
                        result["status"] = "passed"
                        result["evidence"] = ["browser-ui", "read-only-api-snapshot"]
                        for assertion in result["assertions"]:
                            assertion["status"] = "passed"
                    except Exception as exc:
                        result["status"] = "failed"
                        result["failure"] = f"{type(exc).__name__}: {exc}"
                        result["traceback"] = traceback.format_exc()
                        _screenshot_failure(page, output_dir, case_id, result)
                context.close()
                browser.close()
        exit_code = 0 if all(case["status"] == "passed" for case in report["cases"]) else 1
        if args.source_checks:
            report["source_checks"] = _source_checks(args, output_dir)
            if any(check["status"] != "passed" for check in report["source_checks"]):
                exit_code = 1
    except Exception as exc:
        report["runner_error"] = f"{type(exc).__name__}: {exc}"
        report["traceback"] = traceback.format_exc()
        if page is not None:
            _screenshot_failure(page, output_dir, "runner-setup", report)
    finally:
        report["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
        report_path = output_dir / "report.json"
        summary = {
            "report": str(report_path),
            "evidence_tier": report["evidence_tier"],
            "target": report["target"],
            "app_revision": report["app_revision"],
            "harness": report["harness"],
            "browser": report["browser"],
            "cases": [{"id": row["id"], "status": row["status"]} for row in report["cases"]],
            "unsupported_cases": report["unsupported_cases"],
            "source_checks": [{"command": row["command"], "status": row["status"], "evidence_tier": "source"} for row in report["source_checks"]],
            "runner_error": report.get("runner_error"),
        }
        report["summary"] = summary
        report_path.write_text(json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
        print(json.dumps(summary, indent=2))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
