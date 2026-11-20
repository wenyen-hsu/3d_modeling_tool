from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


def request(url: str, payload: dict | None = None) -> tuple[int, bytes]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {} if data is None else {"Content-Type": "application/json"}
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=15) as response:
        return response.status, response.read()


def wait_for_ready(process: subprocess.Popen, ready_file: Path) -> tuple[str, int]:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if ready_file.is_file():
            value = json.loads(ready_file.read_text(encoding="utf-8"))
            host, port = value.get("host"), value.get("port")
            if host != "127.0.0.1" or not isinstance(port, int) or not 1 <= port <= 65535:
                raise RuntimeError(f"invalid backend readiness data: {value!r}")
            return host, port
        if process.poll() is not None:
            raise RuntimeError(f"backend exited before readiness with code {process.returncode}")
        time.sleep(0.1)
    raise RuntimeError("backend readiness file was not created within 60 seconds")


def main() -> int:
    backend = Path(sys.argv[1]).resolve()
    work_dir = Path(sys.argv[2]).resolve()
    ready_file = work_dir / "server-smoke-ready.json"
    if ready_file.exists():
        ready_file.unlink()

    environment = {"HOME": os.environ.get("HOME", str(Path.home())), "PATH": "/usr/bin:/bin"}
    process = subprocess.Popen(
        [str(backend), "--ready-file", str(ready_file)],
        cwd=work_dir,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    output = ""
    try:
        host, port = wait_for_ready(process, ready_file)
        base = f"http://{host}:{port}"
        print(f"PASS server readiness on {host}:{port}")

        status, body = request(f"{base}/")
        page = body.decode("utf-8")
        if status != 200 or "/vendor/three/build/three.module.js" not in page:
            raise RuntimeError("GET / did not serve the packaged local import map")
        if "/vendor/three/examples/jsm/" not in page or "cdn.jsdelivr.net" in page:
            raise RuntimeError("GET / contains a missing or external Three.js mapping")
        print("PASS GET / serves the offline import map")

        status, three = request(f"{base}/vendor/three/build/three.module.js")
        if status != 200 or len(three) < 1000:
            raise RuntimeError("GET /vendor/three/build/three.module.js failed")
        status, controls = request(
            f"{base}/vendor/three/examples/jsm/controls/OrbitControls.js"
        )
        if status != 200 or b"class OrbitControls" not in controls:
            raise RuntimeError("GET /vendor/three/examples/jsm/controls/OrbitControls.js failed")
        print("PASS GET /vendor serves Three.js and OrbitControls")

        project_root = Path(__file__).resolve().parents[3]
        localized_assets = (
            (
                "/static/ui-i18n.js",
                "scripts/phase1/static/ui-i18n.js",
                b"WorkbenchUI",
            ),
            (
                "/static/press-pull.js",
                "scripts/phase1/static/press-pull.js",
                b"PressPull",
            ),
            ("/guide.js", "scripts/phase1/static/guide.js", b"WorkbenchUI"),
            ("/assistant.js", "scripts/phase1/static/assistant.js", b"WorkbenchUI"),
        )
        if any((project_root / source).is_file() for _, source, _ in localized_assets):
            for route, source, marker in localized_assets:
                if not (project_root / source).is_file():
                    raise RuntimeError(f"localized viewer asset is missing from the checkout: {source}")
                status, body = request(f"{base}{route}")
                if status != 200 or marker not in body:
                    raise RuntimeError(f"GET {route} did not serve its expected module")
            print(
                "PASS GET /static/ui-i18n.js, /static/press-pull.js, /guide.js, and /assistant.js"
            )
            required_root_markup = (
                '<script src="/static/ui-i18n.js"></script>',
                '<script src="/static/press-pull.js"></script>',
                '<script defer src="/guide.js"></script>',
                '<script defer src="/assistant.js"></script>',
                '<div id="help-panel-host"></div>',
                '<div id="assistant-panel-host"></div>',
            )
            if "<!-- workbench-modules -->" in page or any(markup not in page for markup in required_root_markup):
                raise RuntimeError("GET / omitted localized module tags or their panel hosts")
            print("PASS GET / includes localized module tags and guide/assistant panel hosts")

        status, operations = request(f"{base}/api/ops")
        if status != 200 or not json.loads(operations).get("joints"):
            raise RuntimeError("GET /api/ops returned no joint operations")
        status, box = request(f"{base}/api/session/apply", {"op": "box"})
        box_result = json.loads(box)
        if status != 200 or not box_result.get("ok") or box_result.get("op") != "box":
            raise RuntimeError("POST /api/session/apply failed to create a box")
        print("PASS GET /api/ops and POST /api/session/apply box operation")

        status, assembly = request(f"{base}/api/assembly", {"action": "revolute"})
        initial = json.loads(assembly).get("assembly")
        if status != 200 or not initial:
            raise RuntimeError("POST /api/assembly revolute returned no assembly")
        arm_before = next(part for part in initial["parts"] if part["id"] == "arm")
        status, driven = request(
            f"{base}/api/assembly",
            {"action": "drive", "joint": "hinge", "start": 0, "end": 90, "steps": 2},
        )
        result = json.loads(driven).get("assembly")
        arm_after = next(part for part in result["parts"] if part["id"] == "arm")
        if status != 200 or arm_before["bbox"] == arm_after["bbox"]:
            raise RuntimeError("assembly drive response did not move the revolute arm")
        print("PASS /api/assembly revolute and driven assembly response")

        process.send_signal(signal.SIGTERM)
        status = process.wait(timeout=20)
        if status != 0:
            raise RuntimeError(f"backend exited with status {status} after SIGTERM")
        if ready_file.exists():
            raise RuntimeError("backend left its readiness file after SIGTERM")
        output = process.communicate(timeout=5)[0]
        print("PASS SIGTERM exits cleanly and removes readiness file")
    finally:
        if process.poll() is None:
            process.send_signal(signal.SIGTERM)
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        if process.stdout is not None:
            output = process.communicate(timeout=5)[0]
        if ready_file.exists():
            ready_file.unlink()
        if process.returncode not in (0, None):
            sys.stderr.write(f"Bundled backend output:\n{output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
