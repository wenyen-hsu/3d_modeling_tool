"""Chrome UI evidence for the 曲面片體／Patch rows at clean HEAD: one valid and one invalid case per row.

Fixtures are created through the HTTP API; each row's command is then driven through the
schema-driven Native Feature / Analysis panels in headless Chrome. Requires playwright + Chrome.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_surface_patch import DEGENERATE_RULED, INTERIOR_PATCH, ROWS  # noqa: E402


def sq(x0, y0, x1, y1, z=0):
    return {"edges": [[[x0, y0, z], [x1, y0, z]], [[x1, y0, z], [x1, y1, z]], [[x1, y1, z], [x0, y1, z]], [[x0, y1, z], [x0, y0, z]]]}


SHEET = ("surface_patch", sq(0, 0, 10, 10))
WALL_X = ("surface_patch", {"edges": [[[0, 0, 0], [0, 10, 0]], [[0, 10, 0], [0, 10, 10]], [[0, 10, 10], [0, 0, 10]], [[0, 0, 10], [0, 0, 0]]]})
WALL_Y = ("surface_patch", {"edges": [[[0, 0, 0], [10, 0, 0]], [[10, 0, 0], [10, 0, 10]], [[10, 0, 10], [0, 0, 10]], [[0, 0, 10], [0, 0, 0]]]})
QUAD = ("surface_quadratic_patch", {})
PLANE = ("surface_quadratic_patch", {"a": 0})
G2 = ("surface_continuity_patch", {"source_body_ids": ["$0"], "continuity": "g2"})
BOX = ("box", {"length": 10, "width": 10, "height": 10})
STITCHED = [SHEET, ("surface_patch", sq(10, 0, 20, 10)),
            ("surface_stitch", {"source_body_ids": ["$0", "$1"]})]
GAP_FACES = [
    [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)],
    [(0, 0, 0), (0, 0, 10), (10, 0, 10), (10, 0, 0)],
    [(0, 10, 0), (10, 10, 0), (10, 10, 10), (0, 10, 10)],
    [(0, 10, 10), (0, 0, 10.02), (10, 0, 10.02), (10, 10, 10)],
    [(0, 0, 0), (0, 10, 0), (0, 10, 10), (0, 0, 10)],
    [(10, 0, 0), (10, 0, 10), (10, 10, 10), (10, 10, 0)],
]
GAP_MODEL = [("surface_patch", {"edges": list(zip(face, face[1:] + face[:1]))}) for face in GAP_FACES]
GAP_MODEL += [("surface_stitch", {"source_body_ids": [f"${i}" for i in range(6)], "tolerance": 0.001})]
# row -> (setup, panel, op, valid params, invalid params)
CASES = {
    "test_thicken": ([SHEET], "op", "surface_thicken", {"thickness": 2}, {"thickness": 0}),
    "test_press_pull": ([SHEET], "op", "surface_press_pull", {"distance": 2}, {"distance": ""}),
    "test_surface_offset": ([SHEET], "op", "surface_offset", {"distance": 2}, {"distance": ""}),
    "test_fillet_chamfer": ([WALL_X, WALL_Y], "op", "surface_fillet", {"source_body_ids": ["$0", "$1"], "radius": 2}, {"source_body_ids": ["$0", "$1"], "radius": 11}),
    "test_trim": ([SHEET], "op", "surface_trim", {"center": [5, 5, 0], "radius": 3}, {"center": [50, 50, 0], "radius": 3}),
    "test_untrim": ([SHEET, ("surface_trim", {"source_body_ids": ["$0"]})], "op", "surface_untrim", {"edge_point": [8, 5, 0]}, {"edge_point": [12, 5, 0]}),
    "test_extend": ([SHEET], "op", "surface_extend", {"edge_point": [10, 5, 0], "distance": 5}, {"edge_point": [10, 5, 0], "distance": 0}),
    "test_stitch": ([SHEET, ("surface_patch", sq(10, 0, 20, 10)), ("surface_patch", sq(10, 0, 20, 10, 1))], "op", "surface_stitch",
                    {"source_body_ids": ["$0", "$1"], "tolerance": 0.001}, {"source_body_ids": ["$0", "$2"], "tolerance": 0.001}),
    "test_stitch_tolerance": ([SHEET, ("surface_patch", sq(10.0005, 0, 20, 10))], "op", "surface_stitch",
                              {"source_body_ids": ["$0", "$1"], "tolerance": 0.001}, {"source_body_ids": ["$0", "$1"], "tolerance": -0.001}),
    "test_unstitch": (STITCHED, "op", "surface_unstitch",
                      {"mode": "edge", "edge_point": [10, 5, 0]}, {"mode": "edge", "edge_point": [25, 5, 0]}),
    "test_unstitch_solid_or_surface": ([BOX], "op", "surface_unstitch", {"mode": "face", "face_ids": "$top"}, {"mode": "face", "face_ids": [99]}),
    "test_merge": ([SHEET, ("surface_patch", sq(10, 0, 20, 10)), ("surface_patch", sq(10, 0, 20, 10, 1))], "op", "surface_merge",
                   {"source_body_ids": ["$0", "$1"]}, {"source_body_ids": ["$0", "$2"]}),
    "test_reverse_normal": ([SHEET, ("box", {"length": 10, "width": 10, "height": 10, "new_body": True})], "op", "surface_reverse_normal",
                            {"source_body_ids": ["$0"]}, {"source_body_ids": ["$1"]}),
    "test_scale": ([SHEET], "op", "surface_scale", {"factor": 2}, {"factor": 0}),
    "test_split_face_body": ([SHEET, ("box", {"length": 10, "width": 10, "height": 10, "new_body": True})], "op", "surface_split",
                             {"source_body_ids": ["$1"], "mode": "body", "plane_origin": [5, 0, 0]}, {"source_body_ids": ["$1"], "mode": "body", "plane_origin": [15, 0, 0]}),
    "test_continuity_g0": ([PLANE], "op", "surface_continuity_patch",
                           {"source_body_ids": ["$0"], "continuity": "g0", "length": math.hypot(10, 1),
                            "angle_deg": math.degrees(math.atan(0.1))},
                           {"source_body_ids": ["$deleted"], "continuity": "g0"}),
    "test_continuity_g1": ([QUAD], "op", "surface_continuity_patch", {"source_body_ids": ["$0"], "continuity": "g1", "curvature": 0.04}, {"source_body_ids": ["$deleted"], "continuity": "g1"}),
    "test_continuity_g2": ([QUAD, G2], "analysis", "surface_continuity", {"body_id": "$0", "other_body_id": "$1"}, {"body_id": "$0", "other_body_id": "deleted-face-body"}),
    "test_interior_rails_points": ([], "op", "surface_patch_interior", INTERIOR_PATCH,
                                   dict(INTERIOR_PATCH, points=[[15, 5, 2], INTERIOR_PATCH["points"][1]])),
    "test_zebra_curvature_map_isocurve": ([QUAD, G2], "analysis", "environment_map_isocurve_zebra", {"body_id": "$1", "face_id": 0, "mode": "zebra"}, {"body_id": "$1", "face_id": 99, "mode": "zebra"}),
    "test_validate_model": ([BOX, ("remove_faces", {"face_ids": "$y10"})], "analysis", "surface_validate", {"body_ids": ["$1"]}, {"body_ids": ["$1"], "face_id": 98}),
}
EXTRA_CASES = {
    "test_reverse_normal": {
        "degenerate": ([SHEET, ("ruled_surface", DEGENERATE_RULED)], "op", "surface_reverse_normal",
                       {"source_body_ids": ["$0"]}, {"source_body_ids": ["$1"]}),
    },
    "test_surface_offset": {
        "self-intersection": ([SHEET, ("surface_revolve", {})], "op", "surface_offset",
                              {"source_body_ids": ["$0"], "distance": 2},
                              {"source_body_ids": ["$1"], "distance": -5}),
    },
    "test_continuity_g2": {
        "create": ([QUAD], "op", "surface_continuity_patch", {"source_body_ids": ["$0"], "continuity": "g2"},
                   {"source_body_ids": ["$deleted"], "continuity": "g2"}),
    },
    "test_fillet_chamfer": {
        "chamfer": ([WALL_X, WALL_Y], "op", "surface_chamfer",
                    {"source_body_ids": ["$0", "$1"], "distance": 2},
                    {"source_body_ids": ["$0", "$1"], "distance": 11}),
    },
    "test_split_face_body": {
        "face": ([SHEET], "op", "surface_split", {"mode": "face", "plane_origin": [5, 0, 0]},
                 {"mode": "face", "plane_origin": [15, 0, 0]}),
    },
    "test_unstitch_solid_or_surface": {"sheet": CASES["test_unstitch"]},
    "test_stitch_tolerance": {
        "low": (CASES["test_stitch_tolerance"][0], "op", "surface_stitch",
                {"source_body_ids": ["$0", "$1"], "tolerance": 0.001},
                {"source_body_ids": ["$0", "$1"], "tolerance": 0.0001}),
    },
    "test_validate_model": {
        "gap": (GAP_MODEL, "analysis", "surface_validate", {"body_ids": ["$6"], "face_id": 3},
                {"body_ids": ["$6"], "face_id": 98}),
    },
    "test_zebra_curvature_map_isocurve": {
        "isocurve": ([QUAD, G2], "analysis", "environment_map_isocurve_zebra",
                     {"body_id": "$1", "face_id": 0, "mode": "isocurve"}, {"body_id": "$1", "face_id": 99, "mode": "isocurve"}),
        "map": ([QUAD, G2], "analysis", "curvature_comb_map",
                {"body_id": "$1", "face_id": 0, "mode": "map"}, {"body_id": "$1", "face_id": 99, "mode": "map"}),
    },
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-root", type=Path, default=Path("/home/ubuntu/work/surface-evidence"))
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
    results, errors = [], []
    with (evidence / "viewer.log").open("w") as server_log:
        process = subprocess.Popen([sys.executable, str(repo / "scripts/phase1/viewer.py"), "--no-open", "--port", str(port)], cwd=repo,
                                   env={**os.environ, "HOME": str(profile), "XDG_CONFIG_HOME": str(profile / "config")}, stdout=server_log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 40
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
                context = browser.new_context(viewport={"width": 1600, "height": 1000}, accept_downloads=True)
                page = context.new_page()
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.route("**/favicon.ico", lambda route: route.fulfill(status=204))

                def api(path, body=None):
                    response = context.request.post(base + path, data=json.dumps(body or {}), headers={"Content-Type": "application/json"}) if body is not None else context.request.get(base + path)
                    return response.status, response.json()

                def signature():
                    state = api("/api/session")[1]
                    keep = {k: state.get(k) for k in ("history", "parameters", "bodies", "active_body_id", "selection", "body_components")}
                    return hashlib.sha256(json.dumps(keep, sort_keys=True, default=str).encode()).hexdigest()

                def saved_bytes():
                    with page.expect_download() as download:
                        page.locator("#save-document").click()
                    saved = download.value.path().read_bytes()
                    return saved, hashlib.sha256(saved).hexdigest()

                def subst(value, ids, extra):
                    if isinstance(value, str) and value.startswith("$"):
                        return extra[value] if value in extra else ids[int(value[1:])]
                    if isinstance(value, (list, tuple)):
                        return [subst(v, ids, extra) for v in value]
                    if isinstance(value, dict):
                        return {k: subst(v, ids, extra) for k, v in value.items()}
                    return value

                def face_where(ident, axis, value):
                    frames = next(b for b in api("/api/session")[1]["bodies"] if b["id"] == ident)["mesh"]["face_frames"]
                    return [next(f["id"] for f in frames if abs(f["centroid"][axis] - value) < 1e-6 and f["normal"][axis] > .999)]

                def run_ui(panel, op, params, selected_body=None, rejection=None):
                    host = "#native-brep-panel" if panel == "op" else "#native-analysis-panel"
                    picker = "#native-brep-op" if panel == "op" else "#native-analysis-op"
                    page.select_option(picker, op)
                    for name, value in params.items():
                        field = page.locator(f"#native-brep-{name}" if panel == "op" else f"{host} [data-param='{name}']")
                        text = json.dumps(value) if isinstance(value, (list, dict)) else str(value)
                        if selected_body and name == "source_body_ids":
                            page.locator(f'{host} form button[type="button"]').click()
                            expect(field).to_have_value(json.dumps([selected_body]))
                            continue
                        if field.evaluate("e => e.tagName") == "SELECT":
                            field.select_option(text)
                        else:
                            field.fill(text)
                    apply = page.locator(f"{host} button[type=submit]")
                    if selected_body:
                        with page.expect_response(lambda response: response.url == base + "/api/session/apply") as applied:
                            apply.click()
                        response = applied.value
                        assert response.request.post_data_json["args"]["source_body_ids"] == [selected_body]
                        assert response.status == 400, response.status
                        assert response.json()["error"] == rejection, response.json()
                        expect(page.locator(f"{host} [role=status]")).to_contain_text(rejection)
                    else:
                        apply.click()
                    page.wait_for_timeout(900)
                    page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
                    return page.locator(host).inner_text()

                page.goto(base, wait_until="networkidle")
                page.locator("#view canvas").wait_for()
                page.locator("#native-brep-op option").first.wait_for(state="attached")
                page.locator("#native-analysis-op option").first.wait_for(state="attached")
                variants = [(row, suffix, case) for row, test in ROWS.items()
                            for suffix, case in {"": CASES[test], **EXTRA_CASES.get(test, {})}.items()]
                for row, suffix, (setup, panel, op, valid, invalid) in variants:
                    for case, params in (("invalid", invalid), ("valid", valid)):
                        api("/api/session/reset", {})
                        ids, extra = [], {}
                        for step_op, step_params in setup:
                            code, out = api("/api/session/apply", {"op": step_op, "args": subst(step_params, ids, extra)})
                            assert code == 200 and out.get("ok", True), (row, step_op, str(out.get("error"))[:200])
                            ids.append(api("/api/session")[1]["active_body_id"])
                            if step_op == "box":
                                extra["$top"] = face_where(ids[-1], 2, 10)
                                extra["$y10"] = face_where(ids[-1], 1, 10)
                        if params.get("source_body_ids") == ["$deleted"]:
                            code, created = api("/api/session/apply", {"op": "surface_quadratic_patch", "args": {}})
                            assert code == 200 and created.get("ok"), created.get("error")
                            extra["$deleted"] = deleted = created["active_body_id"]
                            code, result = api("/api/session/apply", {"op": "delete_feature", "args": {"feature_id": deleted}})
                            assert code == 200 and result.get("ok"), result.get("error")
                            assert deleted not in {body["id"] for body in result["bodies"]}
                        pick_reverse_target = op == "surface_reverse_normal" and case == "invalid"
                        if ids:
                            api("/api/session/active-body", {"body_id": ids[0] if pick_reverse_target else ids[-1]})
                        page.reload(wait_until="networkidle")
                        page.locator("#native-brep-op option").first.wait_for(state="attached")
                        page.locator("#native-analysis-op option").first.wait_for(state="attached")
                        selected_body = rejection = None
                        if pick_reverse_target:
                            selected_body = ids[1]
                            degenerate = suffix == "degenerate"
                            expected_kind = "sheet" if degenerate else "solid"
                            item = next(b for b in api("/api/session")[1]["bodies"] if b["id"] == selected_body)
                            assert item["kind"] == expected_kind
                            rejection = ("surface normal is undefined (degenerate surface)" if degenerate
                                         else f"surface_reverse_normal requires surface bodies; {selected_body} is a solid")
                            entry = page.locator("#body-list button").filter(has_text=re.compile(rf"\b{re.escape(selected_body)}\b"))
                            expect(entry).not_to_have_class(re.compile(r"\bactive\b"))
                            entry.click()
                            expect(entry).to_have_class(re.compile(r"\bactive\b"))
                            assert api("/api/session")[1]["active_body_id"] == selected_body
                        saved = saved_bytes()
                        files_before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in profile.rglob("*.json") if p.is_file()}
                        before = signature()
                        text = run_ui(panel, op, subst(params, ids, extra), selected_body, rejection)
                        after = signature()
                        files_after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in profile.rglob("*.json") if p.is_file()}
                        name = "-".join(part for part in (row, suffix, case) if part)
                        page.screenshot(path=str(evidence / f"{name}.png"))
                        changed = before != after
                        failed_text = any(k in text for k in ("failed", "失敗", "error", "Error"))
                        download_unchanged = None
                        if case == "invalid":
                            download_unchanged = saved_bytes() == saved
                            ok = not changed and files_before == files_after and failed_text and download_unchanged
                        elif panel == "op":
                            ok = changed and not failed_text
                        else:
                            ok = not changed and not failed_text and "{" in text
                            if ok and op == "surface_validate":
                                report = json.loads(page.locator("#native-analysis-results").inner_text())
                                if suffix == "gap":
                                    gaps = report["gaps"]
                                    ok = len(gaps) == 1 and math.isclose(gaps[0]["distance_mm"], .02, abs_tol=1e-6) \
                                        and "F4.E2" in (gaps[0]["edge_a_ref"], gaps[0]["edge_b_ref"])
                                else:
                                    ok = (report["face_count"], report["free_edge_count"]) == (5, 4)
                                ok = ok and report["auto_repair"] is False
                        results.append({"row": row, "id": name, "case": case, "op": op, "params": subst(params, ids, extra), "pass": ok,
                                        "document_changed": changed, "backup_bytes_unchanged": files_before == files_after,
                                        "download_bytes_unchanged": download_unchanged, "ui_selected_body": selected_body,
                                        "ui_selected_solid": selected_body if not suffix else None,
                                        "panel_text": text[-1500:], "screenshot": f"{name}.png"})
                        print(("PASS" if ok else "FAIL"), name, "" if ok else text[-300:].replace("\n", " | "), flush=True)
                browser.close()
        finally:
            process.terminate()
            process.wait(10)
    summary = {"sha": sha, "rows": len(ROWS), "cases": len(results), "passed": sum(r["pass"] for r in results), "page_errors": errors, "results": results}
    (evidence / "surface-patch-browser.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    print(f'BROWSER_CASES passed={summary["passed"]} failed={len(results) - summary["passed"]} unsupported=0')
    print(json.dumps({k: summary[k] for k in ("sha", "rows", "cases", "passed", "page_errors")}))
    return 0 if summary["passed"] == len(results) and not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
