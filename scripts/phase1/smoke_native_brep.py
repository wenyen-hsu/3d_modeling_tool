"""Browser smoke at clean HEAD. Requires playwright and a local Chrome executable."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-root", type=Path, default=Path("/home/ubuntu/work/evidence"))
    parser.add_argument("--chrome", default=shutil.which("google-chrome"))
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[2]
    subprocess.run(["git", "diff", "--quiet", "HEAD"], cwd=repo, check=True)
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    evidence = args.evidence_root / sha
    evidence.mkdir(parents=True, exist_ok=True)
    profile = evidence / "server-profile"
    profile.mkdir(exist_ok=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    errors, steps, canvas_hashes = [], [], {}
    def log(message):
        print(message, flush=True)
        with (evidence / "smoke.log").open("a") as output:
            output.write(message + "\n")
    def files():
        return {str(path.relative_to(profile)): hashlib.sha256(path.read_bytes()).hexdigest() for path in profile.rglob("*") if path.is_file()}
    with (evidence / "viewer.log").open("w") as server_log:
        process = subprocess.Popen([sys.executable, str(repo / "scripts/phase1/viewer.py"), "--no-open", "--port", str(port)], cwd=repo,
            env={**os.environ, "HOME": str(profile), "XDG_CONFIG_HOME": str(profile / "config")}, stdout=server_log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic()+40
            while True:
                try:
                    with urlopen(base + "/api/session", timeout=1):
                        break
                except OSError:
                    if process.poll() is not None or time.monotonic() > deadline:
                        raise RuntimeError("viewer failed to become ready; see viewer.log")
                    time.sleep(.1)
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=args.chrome, headless=True,
                    args=["--no-sandbox", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
                context = browser.new_context(viewport={"width": 1600, "height": 1000}, ignore_https_errors=True)
                page = context.new_page()
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
                page.route("**/favicon.ico", lambda route: route.fulfill(status=204))
                page.goto(base, wait_until="networkidle")
                page.locator("#view canvas").wait_for()
                page.locator("#native-brep-op option").first.wait_for(state="attached")
                page.locator("#native-analysis-op option").first.wait_for(state="attached")
                def state():
                    response = context.request.get(base + "/api/session")
                    assert response.ok
                    return response.json()
                def screenshot(name, payload):
                    page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
                    page.screenshot(path=str(evidence / f"{name}.png"))
                    canvas = page.locator("#view canvas").screenshot()
                    canvas_hashes[name] = hashlib.sha256(canvas).hexdigest()
                    (evidence / f"{name}-viewport.png").write_bytes(canvas)
                    (evidence / f"{name}.json").write_text(json.dumps(payload, indent=2))
                    steps.append(name)
                    log(f"PASS {name}")
                def fill(selector, value):
                    target = page.locator(selector)
                    tag = target.evaluate("node => node.tagName")
                    kind = target.get_attribute("type")
                    if kind == "checkbox":
                        target.set_checked(value)
                    elif tag == "SELECT":
                        target.select_option(str(value))
                    else:
                        target.fill(json.dumps(value) if isinstance(value, (list,dict)) else str(value))
                def apply(name, op, params, volume, kind="solid"):
                    before = state()
                    page.locator("#native-brep-op").select_option(op)
                    for key, value in params.items():
                        fill(f"#native-brep-{key}", value)
                    with page.expect_response(lambda response: response.url.endswith("/api/session/apply") and response.request.method == "POST") as response:
                        page.locator("#native-brep-panel button[type=submit]").click()
                    reply = response.value
                    assert reply.status == 200, reply.text()
                    payload = reply.json()
                    assert payload != before
                    assert payload["kind"] == kind
                    assert volume(payload["volume"]) if callable(volume) else math.isclose(payload["volume"], volume, rel_tol=1e-6, abs_tol=1e-6), (op,payload["volume"],volume)
                    page.locator("#native-brep-panel button[type=submit]").wait_for(state="visible")
                    page.wait_for_function("() => !document.querySelector('#native-brep-panel button[type=submit]').disabled")
                    page.locator("#native-brep-op").scroll_into_view_if_needed()
                    screenshot(name, payload)
                    return payload
                def analyze(name, op, params):
                    assert context.request.post(base+"/api/document/save").ok
                    before, hashes = state(), files()
                    page.locator("#native-analysis-op").select_option(op)
                    for key,value in params.items():
                        fill(f'#native-analysis-panel [data-param="{key}"]', value)
                    with page.expect_response(lambda response: response.url.endswith("/api/session/analyze")) as response:
                        page.locator("#native-analysis-panel button[type=submit]").click()
                    reply = response.value
                    assert reply.status == 200, reply.text()
                    result = reply.json()
                    page.wait_for_function("() => !document.querySelector('#native-analysis-panel button[type=submit]').disabled")
                    assert state() == before
                    assert files() == hashes
                    assert result["analysis"] == op and result["read_only"]
                    assert op in page.locator("#native-analysis-results").inner_text()
                    page.locator("#native-analysis-op").scroll_into_view_if_needed()
                    screenshot(name, result)
                    return result
                apply("01-primitive", "box", {}, 1000)
                section = analyze("02-section", "section_analysis", {"origin": [5,0,0]})
                assert math.isclose(section["area_mm2"], 100)
                def locale(value):
                    with page.expect_response(lambda response: response.url.endswith("/api/preferences") and response.request.method == "POST") as response:
                        page.locator("#workbench-locale").select_option(value)
                    assert response.value.ok
                before = state()
                page.locator("#native-brep-op").select_option("native_extrude")
                fill("#native-brep-distance", 17)
                locale("zh-TW")
                page.locator("#native-analysis-op").select_option("curvature_comb_map")
                fill('#native-analysis-panel [data-param="face_id"]', 0)
                assert set(page.locator('#native-analysis-panel form button[type="button"]').all_text_contents()) == {"使用選取"}
                assert set(page.locator('#native-brep-panel button[type="button"]').all_text_contents()) == {"使用目前選取"}
                assert page.locator('#native-brep-panel [role="status"]').inner_text() == "已套用特徵"
                assert page.locator('#native-analysis-panel [role="status"]').inner_text() == "不變更文件"
                screenshot("02-locale-zh", before)
                locale("en")
                assert set(page.locator('#native-analysis-panel form button[type="button"]').all_text_contents()) == {"Use selection"}
                assert set(page.locator('#native-brep-panel button[type="button"]').all_text_contents()) == {"Use selection"}
                assert page.locator('#native-brep-panel [role="status"]').inner_text() == "Feature applied"
                assert page.locator('#native-analysis-panel [role="status"]').inner_text() == "No document changes"
                assert page.locator("#native-brep-distance").input_value() == "17"
                assert page.locator('#native-analysis-panel [data-param="face_id"]').input_value() == "0"
                assert state() == before
                screenshot("02-locale-en", before)
                apply("03-extrude-mode", "native_extrude", {"direction_mode": "two", "back_distance": 5, "start_mode": "offset", "start_offset": 2, "new_body": False}, 1500)
                apply("04-modify", "scale", {}, 12000)
                draft = analyze("05-draft", "draft_analysis", {})
                assert len(draft["scalar_maps"]) == 6
                apply("06-sweep", "native_sweep", {}, 20*math.pi**2)
                apply("07-loft", "native_loft", {}, 1750*math.pi/3)
                apply("08-coil", "coil_revolution_height", {}, math.pi*math.hypot(40*math.pi,20))
                sheet = apply("09-surface", "surface_revolve", {"new_body": False}, 0, "sheet")
                assert math.isclose(sheet["geometry_measurement"]["area_mm2"], 100*math.pi)
                page.locator("#body-panel").scroll_into_view_if_needed()
                assert page.locator("#body-list h3").all_text_contents() == ["Surface bodies"]
                assert "314.159 mm²" in page.locator("#body-list").inner_text()
                assert "314.159 mm²" in page.locator("#status-text").inner_text()
                assert "not manifold" not in page.locator("#status-text").inner_text()
                screenshot("09-surface-bodies-en", sheet)
                locale("zh-TW")
                assert page.locator("#body-list h3").all_text_contents() == ["曲面主體"]
                assert "面積 314.159 mm²" in page.locator("#status-text").inner_text()
                assert "非流形" not in page.locator("#status-text").inner_text()
                screenshot("09-surface-bodies-zh", sheet)
                locale("en")
                measure = analyze("10-measure", "measure", {})
                assert measure["distance_mm"] == 10 and measure["angle_deg"] == 90
                assert canvas_hashes["10-measure"] == canvas_hashes["09-surface"], "read-only measure changed viewport"
                before = state()
                fill('#native-analysis-panel [data-param="a"]', [])
                page.locator("#native-analysis-panel button[type=submit]").click()
                page.wait_for_function("() => document.querySelector('#native-analysis-panel [role=status]').textContent.includes('Analysis failed')")
                assert state() == before
                screenshot("10-invalid-input", before)
                previous = "10-measure"
                for mode in ("environment", "isocurve", "zebra"):
                    result = analyze(f"11-{mode}", "environment_map_isocurve_zebra", {"mode": mode})
                    assert result["scalar_maps"][0]["values"]
                    if mode == "isocurve":
                        assert len(result["polylines"]) == 16
                    assert canvas_hashes[f"11-{mode}"] != canvas_hashes[previous], "overlay did not change rendered viewport"
                    previous = f"11-{mode}"
                zebra = page.locator("#native-analysis-panel label").filter(has=page.get_by_text("Zebra", exact=True)).locator('input[type="checkbox"]')
                before = state()
                zebra.uncheck()
                screenshot("11-zebra-off", before)
                assert canvas_hashes["11-zebra-off"] == canvas_hashes["11-isocurve"], "mode toggles are not independent"
                zebra.check()
                screenshot("11-zebra-on", before)
                assert canvas_hashes["11-zebra-on"] == canvas_hashes["11-zebra"]
                assert state() == before
                for mode in ("comb", "map"):
                    result = analyze(f"12-curvature-{mode}", "curvature_comb_map", {"mode": mode})
                    values = [sample["curvature_per_mm"] for sample in result["samples"]] if mode == "comb" else result["scalar_maps"][0]["values"]
                    assert all(math.isclose(value,.2,rel_tol=1e-6) for value in values)
                before = state()
                page.locator("#native-analysis-clear").click()
                assert state() == before
                assert not errors, errors
                screenshot("13-cleared", before)
                assert canvas_hashes["13-cleared"] == canvas_hashes["09-surface"], "clearing overlays failed to restore viewport"
                apply("14-general-loft", "native_loft", {"sections": [
                    {"id": "a", "points": [[0,0,0],[10,0,0],[10,10,0],[0,10,0],[0,0,0]]},
                    {"id": "b", "points": [[4,0,10],[14,0,10],[14,10,10],[4,10,10],[4,0,10]]}]}, 1000)
                guide = apply("15-guide-body", "cylinder", {"radius": 10}, 1000*math.pi)
                apply("16-curved-guide", "native_sweep", {"guide_mode": "surface", "guide_body_id": guide["active_body_id"],
                      "guide_face_id": 0, "path_uv": [[0,5],[math.pi/2,5]], "radius": 1}, 5*math.pi**2)
                patch = apply("17-nonplanar-patch", "surface_patch", {"new_body": False, "edges": [
                    [[0,0,0],[10,0,0]], [[10,0,0],[10,10,5]], [[10,10,5],[0,10,0]], [[0,10,0],[0,0,0]]]}, 0, "sheet")
                assert 100 < patch["geometry_measurement"]["area_mm2"] < 125
                assert patch["geometry_measurement"]["free_boundary_count"] == 1
                support=apply("18-revolution-support","native_loft",{"sections":[{"id":"a","z":-5,"radius":3},{"id":"b","z":0,"radius":5}]},245*math.pi/3)
                apply("19-noncylindrical-g2","native_loft",{"mode":"g2","support_body_id":support["active_body_id"],"support_face_id":0,"sections":[{"id":"a","z":0,"radius":5},{"id":"b","z":10,"radius":8}]},10*math.pi*(25+20+16/3-2.5-1.6+1/7))
                radius=analyze("20-native-uv-radius","accessibility_minimum_radius",{"mode":"minimum_radius","face_id":0})
                assert math.isclose(radius["minimum_radius_mm"],5*math.sqrt(1.16),rel_tol=1e-6)
                assert not radius["certified"]
                assert canvas_hashes["20-native-uv-radius"]!=canvas_hashes["19-noncylindrical-g2"]
                apply("21-parting-base","box",{},1000)
                apply("22-nonplanar-parting","draft_parting_line",{"parting_points":[[0,0,3],[10,0,4],[10,10,7],[0,10,5],[0,0,3]],"angle_deg":5},lambda value:1000<value<1500)
                drafted=analyze("23-nonplanar-draft-angles","draft_analysis",{})
                sides=[abs(face["angle_deg"]) for face in drafted["scalar_maps"] if abs(face["angle_deg"])<89]
                assert len(sides)==8 and all(math.isclose(angle,5,rel_tol=1e-6) for angle in sides)
                source=apply("24-silhouette-source","sphere",{"radius":5},500*math.pi/3)
                host=apply("25-silhouette-target","box",{"origin":[-10,-10,-10],"length":20,"width":20,"height":20,"new_body":True},8000)
                split=apply("26-native-silhouette","silhouette_split",{"source_body_id":source["active_body_id"],"body_id":host["active_body_id"],"view_direction":[0,0,1]},lambda value:any(math.isclose(value,want,rel_tol=1e-6) for want in (500*math.pi,8000-500*math.pi)))
                volumes=sorted(body["mesh"]["volume"] for body in split["bodies"] if body["id"]!=source["active_body_id"])
                assert len(volumes)==2
                assert all(math.isclose(actual,want,rel_tol=1e-6) for actual,want in zip(volumes,sorted([500*math.pi,8000-500*math.pi])))
                apply("27-ray-source","sphere",{"radius":5},500*math.pi/3)
                visibility=analyze("28-point-ray-visibility","accessibility_minimum_radius",{"mode":"visibility","face_id":0,"direction":[0,0,-1],"tool_diameter":0,"uv_samples":4})
                assert visibility["sample_count"]==16 and visibility["blocked_count"]==8
                assert visibility["visible_fraction"]==.5 and not visibility["certified"]
                assert canvas_hashes["28-point-ray-visibility"]!=canvas_hashes["27-ray-source"]
                assert not errors, errors
                browser.close()
            log(f"PASS browser smoke: {len(steps)} states; 0 console/page errors; HEAD {sha}")
        finally:
            process.terminate()
            process.wait(timeout=20)
            (evidence / "browser-results.json").write_text(json.dumps({"sha": sha, "steps": steps, "errors": errors, "canvas_sha256": canvas_hashes}, indent=2))


if __name__ == "__main__":
    main()
