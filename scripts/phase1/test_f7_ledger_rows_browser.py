"""F7 recipes in real Chrome, sharing the HTTP ledger's analytic assertions.

Only fixture construction, saving, and observations use direct HTTP. Recipe
requests are submitted by product event handlers after Playwright input.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import json
import os
import re
import shutil
import sys
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

import numpy as np
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase7"))
import test_f7_ledger_rows as ledger
import viewer


EVIDENCE = Path.home() / "f7-deliver" / "browser-evidence"
VENDOR = Path(__file__).resolve().parents[2] / "packaging" / "macos" / "vendor" / "three"


class BrowserControls:
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        environment = patch.dict(os.environ, {"CAD_WORKBENCH_ASSIMP": os.environ.get(
            "CAD_WORKBENCH_ASSIMP", str(Path(sys.executable).parent / "assimp"))})
        environment.start()
        cls.addClassCleanup(environment.stop)
        executable = shutil.which("google-chrome")
        if not executable:
            raise RuntimeError("google-chrome is required for real-browser acceptance")
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        cls.browser = playwright.chromium.launch(
            executable_path=executable, headless=True,
            args=["--enable-unsafe-swiftshader", "--disable-dev-shm-usage"],
        )
        cls.addClassCleanup(cls.browser.close)
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        print(f"BROWSER Chrome {cls.browser.version}", flush=True)

    def setUp(self):
        self.page = None
        self.ui_requests = 0
        super().setUp()
        self.enterContext(patch.object(viewer, "PREFERENCES_PATH", Path(self.temporary.name) / "preferences.json"))
        self.context = self.browser.new_context(viewport={"width": 1500, "height": 1000}, locale="en-US")
        self.addCleanup(self.context.close)
        self.context.add_init_script("localStorage.setItem('cadworkbench.locale', 'en')")
        self.context.route("https://cdn.jsdelivr.net/npm/three@0.170.0/**", lambda route: route.fulfill(
            path=VENDOR / route.request.url.split("three@0.170.0/", 1)[1],
            content_type="application/javascript",
        ))
        self.page = self.context.new_page()
        self.cdp = self.context.new_cdp_session(self.page)
        self.addCleanup(self.cdp.detach)
        self.cdp.send("Page.enable")
        self.file_responses = []
        self.cdp.on("Fetch.requestPaused", self.capture_file_response)
        self.cdp.send("Fetch.enable", {"patterns": [
            {"urlPattern": "*" + route + "*", "requestStage": "Response"}
            for route in ("/api/mesh/import", "/api/exchange/open")
        ]})
        self.page.set_default_timeout(10000)
        self.page.on("dialog", lambda dialog: dialog.accept())
        self.load()

    def load(self):
        self.page.goto(self.url, wait_until="networkidle")
        expect(self.page.locator("canvas").first).to_be_visible()
        expect(self.page.locator("#kin-operation")).to_be_attached()

    def tearDown(self):
        self.assertGreater(self.ui_requests, 0, "row performed no browser control interactions")
        super().tearDown()

    def evidence(self, state):
        path = EVIDENCE / f"{self._testMethodName[5:]}-{state}.png"
        self.page.screenshot(path=path, animations="disabled")

    def raw_request(self, path, body=None, status=200):
        return ledger.F7HTTPTests.request(self, path, body, status)

    def capture_file_response(self, event):
        try:
            raw = self.cdp.send("Fetch.getResponseBody", {"requestId": event["requestId"]})
            body = base64.b64decode(raw["body"]) if raw["base64Encoded"] else raw["body"]
            self.file_responses.append({"url": event["request"]["url"], "status": event["responseStatusCode"],
                                        "body": json.loads(body)})
        finally:
            self.cdp.send("Fetch.continueRequest", {"requestId": event["requestId"]})

    def cdp_click(self, selector):
        control = self.page.locator(selector)
        control.scroll_into_view_if_needed()
        expect(control).to_be_visible()
        expect(control).to_be_enabled()
        box = control.bounding_box()
        self.assertIsNotNone(box)
        position = {"x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2}
        self.cdp.send("Input.dispatchMouseEvent", {"type": "mouseMoved", **position})
        for event in ("mousePressed", "mouseReleased"):
            self.cdp.send("Input.dispatchMouseEvent", {"type": event, **position, "button": "left", "clickCount": 1})

    def cdp_choose_file(self, trigger, filename, raw):
        target = self.root / filename
        target.write_bytes(raw)
        choosers = []
        opened = self.cdp._loop.create_future()
        def listener(event):
            choosers.append(event)
            if not opened.done():
                opened.set_result(event)
        self.cdp.on("Page.fileChooserOpened", listener)
        try:
            self.cdp.send("Page.setInterceptFileChooserDialog", {"enabled": True})
            self.cdp_click(trigger)
            self.cdp._sync(asyncio.wait_for(opened, timeout=10))
            self.assertEqual(len(choosers), 1, "mouse click did not open a real file chooser")
            self.assertEqual(choosers[0]["mode"], "selectSingle")
            self.cdp.send("DOM.setFileInputFiles", {"backendNodeId": choosers[0]["backendNodeId"],
                                                    "files": [str(target)]})
        finally:
            self.cdp.send("Page.setInterceptFileChooserDialog", {"enabled": False})
            self.cdp.remove_listener("Page.fileChooserOpened", listener)

    def cdp_select(self, selector, value):
        values = self.page.locator(selector + " option").evaluate_all("options => options.map(option => option.value)")
        self.assertIn(value, values)
        self.cdp_click(selector)
        self.page.keyboard.press("Home")
        for _ in range(values.index(value)):
            self.page.keyboard.press("ArrowDown")
        self.page.keyboard.press("Enter")
        expect(self.page.locator(selector)).to_have_value(value)

    def cdp_text(self, selector, value):
        self.cdp_click(selector)
        self.page.keyboard.press("Control+A")
        self.page.keyboard.type(str(value))
        expect(self.page.locator(selector)).to_have_value(str(value))

    def perform(self, route, gesture, readout, status=200, button=None, local=False):
        requests = []
        listener = lambda request: requests.append(request) if request.method == "POST" and urlsplit(request.url).path == urlsplit(route).path else None
        self.page.on("request", listener)
        try:
            if local:
                gesture()
                expect(self.page.locator(readout)).not_to_be_empty()
                self.assertEqual(requests, [], "locally invalid input sent a request")
                result = {"ok": False, "error": self.page.locator(readout).inner_text()}
            else:
                with self.page.expect_response(lambda response: response.request.method == "POST" and
                                               urlsplit(response.url).path == urlsplit(route).path) as pending:
                    gesture()
                response = pending.value
                if urlsplit(route).path in {"/api/mesh/import", "/api/exchange/open"}:
                    self.assertEqual(len(self.file_responses), 1)
                    observed = self.file_responses.pop()
                    self.assertEqual(observed["url"], response.url)
                    self.assertEqual(observed["status"], response.status)
                    result = observed["body"]
                else:
                    result = response.json()
                self.assertEqual(response.status, status, result.get("error", str(result)[:500]))
                if button:
                    expect(self.page.locator(button)).to_be_enabled()
                expect(self.page.locator(readout)).not_to_be_empty()
            if status == 400:
                self.assertFalse(result["ok"])
                self.evidence("invalid")
            else:
                self.evidence("valid")
            self.ui_requests += 1
            return result
        finally:
            self.page.remove_listener("request", listener)

    def request(self, path, body=None, status=200):
        if self.page is None:
            return self.raw_request(path, body, status)
        route = urlsplit(path).path
        if route == "/api/assembly":
            action = body["action"][4:]
            if action in {"fixture", "add_component", "delete_component", "delete_origin", "contact_distances"}:
                result = self.raw_request(path, body, status)
                if action in {"fixture", "add_component"}:
                    self.load()
                return result
            return self.kin_controls(action, {key: value for key, value in body.items() if key != "action"}, status)
        if route == "/api/parameters" and body["action"] in {
                "configure_column", "activate_configuration", "configure_aspects", "put_configuration_asset", "put_theme_variant"}:
            return self.parameter_controls(body, status)
        if route == "/api/export":
            document = self.raw_request("/api/document")
            self.cdp_select("#export-format", body["format"])
            self.cdp_text("#export-path", body["path"])
            if body["format"] == "step":
                self.cdp_select("#export-step-scope", body.get("scope", "active"))
            if body.get("sketch"):
                self.cdp_select("#export-sketch", body["sketch"])
            result = self.perform(path, lambda: self.cdp_click("#export-submit"), "#export-result", status, "#export-submit")
            if status == 200:
                expect(self.page.locator("#export-result")).to_contain_text(result["sha256"])
                expect(self.page.locator("#export-result")).to_contain_text(result["path"])
            else:
                expect(self.page.locator("#export-result")).to_have_class("readout error")
                expect(self.page.locator("#export-result")).to_contain_text(result["code"])
                expect(self.page.locator("#export-result")).to_contain_text(result["error"])
            self.assertEqual(self.raw_request("/api/document"), document)
            print(f"CDP EXPORT {body['format']} {Path(body['path']).name}: mouse controls + keyboard; "
                  f"HTTP {status}; document unchanged via API", flush=True)
            return result
        if route == "/api/mesh/import":
            query = parse_qs(urlsplit(path).query)
            filename, units = query["filename"][0], query["units"][0]
            self.cdp_choose_file("#insert-mesh", filename, body)
            self.cdp_click("#mesh-units")
            self.page.keyboard.press("End" if units == "file" else "Home")
            self.page.keyboard.press("Enter")
            expect(self.page.locator("#mesh-units")).to_have_value(units)
            self.cdp_click("#mesh-scale")
            self.page.keyboard.press("Control+A")
            self.page.keyboard.type(query.get("scale", ["1"])[0])
            result = self.perform(path, lambda: self.cdp_click("#mesh-import-apply"), "#mesh-import-status", status)
            if status == 200:
                document = self.raw_request("/api/document")
                self.assertEqual(document["history"][-1]["op"], "mesh_insert")
                self.assertEqual(document["history"][-1]["id"], result["imported_mesh_id"])
                expect(self.page.locator("#mesh-import-status")).to_contain_text(filename)
            else:
                expect(self.page.locator("#mesh-import-status")).to_contain_text(re.compile("failed|rejected|error", re.I))
                expect(self.page.locator("#mesh-import-status")).to_contain_text(result["error"])
            expect(self.page.locator("#mesh-file-input")).to_be_enabled()
            print(f"CDP INSERT {filename}: intercepted chooser + mouse submit; HTTP {status}; document observed via API", flush=True)
            return result
        if route in {"/api/exchange/open", "/api/step/import"}:
            query = parse_qs(urlsplit(path).query)
            filename = query.get("filename", ["cube-step-open.step"])[0]
            control, readout = ("#open-step" if route == "/api/step/import" else "#open-document"), "#status-text"
            def choose_file():
                if route == "/api/exchange/open":
                    self.cdp_choose_file("label:has(#open-document)", filename, body)
                else:
                    self.page.set_input_files(control, {
                        "name": filename, "mimeType": "application/octet-stream", "buffer": body,
                    })
            result = self.perform(path, choose_file, readout, status, control)
            if status == 200:
                expect(self.page.locator(readout)).to_contain_text("Opened STEP" if route == "/api/step/import" else filename)
                document = self.raw_request("/api/document")
                self.assertTrue(document["history"])
                for field in ("name", "units", "material", "components"):
                    self.assertEqual(document[field], result["document"][field])
            else:
                expect(self.page.locator(readout)).to_contain_text(re.compile("failed|rejected|error", re.I))
                if route == "/api/exchange/open":
                    expect(self.page.locator(readout)).to_contain_text(result["error"])
            if route == "/api/exchange/open":
                print(f"CDP OPEN {filename}: mouse + intercepted chooser; HTTP {status}; API document observed", flush=True)
            return result
        if route in {"/api/insert/svg", "/api/insert/dxf"}:
            self.cdp_choose_file("#insert-file", body["name"], base64.b64decode(body["content"]))
            expect(self.page.locator("#insert-scale")).to_have_value("")
            expect(self.page.locator("#insert-plane")).to_have_value(body.get("plane", "world-xy"))
            result = self.perform(path, lambda: self.cdp_click("#insert-submit"), "#insert-result", status, "#insert-submit")
            if status == 200:
                document = self.raw_request("/api/document")
                self.assertEqual(document["history"][-1]["op"], "insert_" + route.rsplit("/", 1)[1])
                self.assertEqual(document["history"][-1]["params"]["source_base64"], body["content"])
            else:
                expect(self.page.locator("#insert-result")).to_contain_text(result["code"])
                expect(self.page.locator("#insert-result")).to_contain_text(result["error"])
            print(f"CDP INSERT {body['name']}: intercepted chooser + mouse submit; HTTP {status}; document observed via API", flush=True)
            return result
        result = self.raw_request(path, body, status)
        if route in {"/api/session/apply", "/api/document/open", "/api/parameters"}:
            self.load()
        return result

    def field(self, key, value):
        node = self.page.locator(f"#kin-{key}-field")
        tag = node.evaluate("node => node.tagName")
        if tag == "SELECT":
            node.select_option(str(value))
        elif node.get_attribute("type") == "checkbox":
            node.set_checked(value)
        else:
            node.fill(", ".join(map(str, value)) if isinstance(value, (list, tuple)) else str(value))

    def open_details(self, selector):
        for details in self.page.locator(selector).locator("xpath=ancestor::details").all():
            if details.get_attribute("open") is None:
                details.locator(":scope > summary").click()

    def kin_controls(self, action, args, status):
        if action == "lock_joint" and args.get("locked") is False:
            action = "unlock"
        if action == "suppress_joint" and args.get("suppressed") is False:
            action = "unsuppress"
        if action == "set_coordinates":
            result = None
            for key, value in args["coordinates"].items():
                result = self.kin_controls("set_coordinate", {"jid": args["jid"], "coordinate": key, "value": value}, status)
            return result
        if action == "set_coordinate":
            action = "set_coordinates"
        if action == "edit_joint":
            key, limits = next(iter(args["limits"].items()))
            args = {"jid": args["jid"], "coordinate": key, "minimum": limits[0], "maximum": limits[1]}
        if action in {"as_built", "move_component"}:
            matrix = np.array(args.get("world_origin", args.get("pose")))
            args = {key: value for key, value in args.items() if key not in {"world_origin", "pose"}}
            if action == "as_built":
                args.update(point=matrix[:3, 3].tolist(), z=matrix[:3, 2].tolist(), x=matrix[:3, 0].tolist())
            else:
                args["position"] = matrix[:3, 3].tolist()
        if action == "add_contact_set":
            args = dict(zip(("left", "right"), args["pairs"][0]))
        if args.get("kind") == "pin-slot":
            args = {**args, "kind": "pin_slot"}
        self.page.select_option("#kin-operation", action)
        for key, value in args.items():
            if key in {"locked", "suppressed", "restore", "translation", "angle"} and action == "measure_dof":
                continue
            if key in {"locked", "suppressed", "restore"}:
                continue
            if key == "members":
                for box in self.page.locator("#kin-members-field input").all():
                    box.set_checked(box.input_value() in value)
            elif key == "relations":
                rows = self.page.locator("#kin-form fieldset").filter(has=self.page.locator('[id^="kin-relation-kind-"]'))
                while rows.count() > len(value):
                    rows.last.get_by_role("button").click()
                for index, relation in enumerate(value):
                    row = rows.nth(index)
                    row.locator('[id^="kin-relation-kind-"]').select_option(relation["kind"])
                    for side in ("parent", "child"):
                        matrix = np.array(relation[side + "_frame"])
                        for part, vector in (("point", matrix[:3, 3]), ("z", matrix[:3, 2])):
                            row.locator(f'[id^="kin-relation-{side}_{part}-"]').fill(", ".join(map(str, vector)))
                    row.locator('[id^="kin-relation-distance-"]').fill(str(relation.get("distance", 0)))
            else:
                self.field(key, value)
        if action == "animate":
            self.field("frame_ms", 50)
        local = status == 400 and (any(not np.isfinite(args[key]).all()
                                      for key in ("z",) if key in args) or
                                   any(not np.isfinite(args[key]).all() for key in ("point",) if key in args))
        result = self.perform("/api/assembly", lambda: self.page.click('#kin-form button[type="submit"]'),
                              "#kin-error" if status == 400 else "#kin-status", status,
                              '#kin-form button[type="submit"]', local=local)
        if status == 200:
            expect(self.page.locator("#kin-status")).to_have_text("Completed")
            if "kinematics" in result:
                expected = result["kinematics"]
                self.assertEqual(json.loads(self.page.locator("#kin-state").text_content())["joints"], expected["joints"])
                for component in expected["components"].values():
                    expect(self.page.locator("#kin-matrices")).to_contain_text(
                        "  ".join(f"{0 if value == 0 else value:.6f}" for value in component["pose"][0]))
            if action == "measure_dof":
                expect(self.page.locator("#kin-dof")).to_contain_text(f'"rank": {result["result"]["rank"]}')
        return result

    def parameter_controls(self, body, status):
        panel = self.page.locator("#parameters-panel")
        if panel.get_attribute("open") is None:
            panel.locator(":scope > summary").click()
        action = body["action"]
        if action == "configure_column":
            target = body["target"]
            key = "user:" + target if isinstance(target, str) else f'feature:{target["node_id"]}:{target["field"]}'
            self.page.select_option("#configuration-column-target", key)
            for row in self.page.locator("#configuration-column-values tr").all():
                ident = row.get_attribute("data-configuration-id")
                if ident in body["values"]:
                    row.locator("input").fill(body["values"][ident])
            button, readout = "#configuration-column-apply", "#status-text"
        elif action == "activate_configuration":
            result = self.perform("/api/parameters", lambda: self.page.select_option("#configuration-active", body["id"]),
                                  "#status-text", status)
            expect(self.page.locator("#configuration-active")).to_have_value(body["id"])
            return result
        elif action == "put_configuration_asset":
            self.open_details("#configuration-asset-kind")
            self.page.select_option("#configuration-asset-kind", body["kind"])
            self.page.fill("#configuration-asset-id", body["id"])
            self.page.fill("#configuration-asset-value", json.dumps(body["value"]))
            button, readout = "#configuration-asset-save", "#configuration-aspects-result"
        elif action == "put_theme_variant":
            self.open_details("#theme-table-id")
            for field, value in (("theme-table-id", body["id"]), ("theme-variant-id", body["variant"]),
                                 ("theme-variant-value", json.dumps(body["value"]))):
                self.page.fill("#" + field, value)
            button, readout = "#theme-variant-save", "#configuration-aspects-result"
        else:
            self.page.select_option("#aspect-configuration", body["id"])
            value = body["value"]
            for key in ("suppressed", "hidden"):
                self.page.select_option("#aspect-" + key, value.get(key, []))
            for kind in ("material", "appearance", "rule"):
                self.page.fill("#aspect-" + kind, value.get(kind + "_id", ""))
            for key in ("properties", "themes"):
                self.page.fill("#aspect-" + key, json.dumps(value.get(key, {})))
            button, readout = "#configuration-aspects-apply", "#configuration-aspects-result"
        result = self.perform("/api/parameters", lambda: self.page.click(button), readout, status, button)
        if status == 200 and readout == "#configuration-aspects-result":
            expect(self.page.locator(readout)).to_contain_text("saved")
        return result


class F7JointBrowser(BrowserControls, ledger.F7LedgerRows):
    def reject(self, action, **arguments):
        if action == "add_contact_set":
            self.raw_request("/api/assembly", {"action": "kin_add_component", "cid": "C99"})
            self.load()
            self.raw_request("/api/assembly", {"action": "kin_delete_component", "cid": "C99"})
        super().reject(action, **arguments)


class F7ConfigurationBrowser(BrowserControls, ledger.F7ConfigurationLedgerRows):
    pass


class F7SelectionBrowser(BrowserControls, ledger.F7SelectionLedgerRows):
    def setUp(self):
        super().setUp()
        document = self.session.save_document()
        document["assembly"]["joint_origins"].append({"id": "JO99", "xyz": [30, 0, 0]})
        document["integrity"]["digest"] = viewer._document_content_digest(document)
        self.raw_request("/api/document/open", {"document": document})
        self.load()
        canvas = self.page.locator("#view canvas").bounding_box()
        x, y = canvas["x"] + canvas["width"] / 2, canvas["y"] + canvas["height"] / 2
        self.page.mouse.move(x, y)
        self.page.mouse.down()
        self.page.mouse.move(x, y - canvas["height"] * 0.28, steps=12)
        self.page.mouse.up()

    def enable(self, kind):
        self.page.click('[popovertarget="selection-filters-menu"]')
        self.perform("/api/selection/filters", lambda: self.page.click("#selection-clear"), "#filtered-selection-readout")
        self.perform("/api/selection/filters", lambda: self.page.locator(
            f'#selection-kind-options input[value="{kind}"]').check(), "#filtered-selection-readout")
        self.page.click('[popovertarget="selection-filters-menu"]')
        self.assertEqual(set(self.session.selection_filters.enabled_kinds), {kind})

    def viewport_point(self, kind, ident):
        # Observe live renderer objects; selection still goes through a real canvas click.
        cdp = self.context.new_cdp_session(self.page)
        try:
            prototype = cdp.send("Runtime.evaluate", {
                "expression": "import('https://cdn.jsdelivr.net/npm/three@0.170.0/build/three.module.js').then(m => m.Object3D.prototype)",
                "awaitPromise": True, "objectGroup": "f7-viewport",
            })["result"]["objectId"]
            objects = cdp.send("Runtime.queryObjects", {
                "prototypeObjectId": prototype, "objectGroup": "f7-viewport",
            })["objects"]["objectId"]
            result = cdp.send("Runtime.callFunctionOn", {
                "objectId": objects, "returnByValue": True,
                "arguments": [{"value": kind}, {"value": ident}],
                "functionDeclaration": """function(kind, id) {
                    const camera = this.find(object => object.isPerspectiveCamera
                        && object.aspect > 1 && object.position.lengthSq() > 0);
                    const targets = this.filter(object => {
                        let root = object;
                        while (root.parent) root = root.parent;
                        if (!root.isScene || !object.userData || !object.matrixWorld) return false;
                        const data = object.userData;
                        return kind === 'component' ? object.isMesh && data.componentId === id
                            : kind === 'mesh_face' ? object.isMesh && data.meshBodyId === id.split(':')[0]
                            : data.selectionKind === kind && data.selectionId === id;
                    });
                    return targets.map(object => {
                        const point = object.position.clone().set(0, 0, 0);
                        if (object.isMesh) {
                            const positions = object.geometry.getAttribute('position');
                            const vertex = point.clone();
                            for (let i = 0; i < positions.count; i++) point.add(vertex.fromBufferAttribute(positions, i));
                            point.divideScalar(positions.count);
                        }
                        return point.applyMatrix4(object.matrixWorld).project(camera).toArray();
                    });
                }""",
            })["result"]["value"]
            self.assertEqual(len(result), 1, f"live viewport target {kind}:{ident}: {result}")
            x, y, z = result[0]
            self.assertTrue(all(-1 < value < 1 for value in (x, y, z)), result)
            bounds = self.page.locator("#view canvas").bounding_box()
            return (x + 1) * bounds["width"] / 2, (1 - y) * bounds["height"] / 2
        finally:
            cdp.send("Runtime.releaseObjectGroup", {"objectGroup": "f7-viewport"})
            cdp.detach()

    def request(self, path, body=None, status=200):
        if self.page is None or urlsplit(path).path != "/api/selection/pick":
            return super().request(path, body, status)
        kind, ident = body["kind"], body["id"]
        canvas = self.page.locator("#view canvas")
        target_kind = "mesh_face" if ident == self.mesh_face else "component" if ident == "C_BASE" else kind
        x, y = self.viewport_point(target_kind, ident)
        result = self.perform(path, lambda: canvas.click(position={"x": x, "y": y}),
                              "#filtered-selection-error" if status == 400 else "#filtered-selection-readout", status)
        if status == 200:
            self.assertEqual(result["selection"]["id"], ident)
            expect(self.page.locator("#filtered-selection-readout")).to_contain_text(ident)
        return result

    def reject_pick(self, kind, ident):
        if ident == "JO99":
            selected = copy.deepcopy(self.session.filtered_selection)
            document = self.session.save_document()
            document["assembly"]["joint_origins"] = [row for row in document["assembly"]["joint_origins"] if row["id"] != "JO99"]
            document["integrity"]["digest"] = viewer._document_content_digest(document)
            self.raw_request("/api/document/open", {"document": document})
            self.raw_request("/api/selection/pick", {"kind": selected["kind"], "id": selected["id"]})
        super().reject_pick(kind, ident)


class F7ExchangeBrowser(BrowserControls, ledger.F7ExchangeLedgerRows):
    def test_cmd_f7_format_export_step(self):
        _, raw = self.export("step", "cube-step-export.step")
        self.solid_exchange(raw, "step")

    def native_open(self, filename):
        raw = ledger.open_format_source(filename)
        route = "/api/exchange/open?filename=" + filename
        result = self.request(route, raw)
        self.assertEqual(result["document"]["units"], "mm")
        self.assertEqual(len(result["bodies"]), 1)
        self.assertAlmostEqual(result["volume"], 1000, delta=1e-6)
        np.testing.assert_allclose([result["bbox"]["min"], result["bbox"]["max"]],
                                   [[0, 0, 0], [10, 10, 10]], atol=1e-6, rtol=0)
        self.reject_request(route, raw[:-80])
        print(f"OPEN FORMAT {filename} sha256={hashlib.sha256(raw).hexdigest()}: hash-verified independent-reader fixture", flush=True)

    def test_cmd_f7_format_open_rhino(self):
        self.native_open("rhino-open.3dm")

    def test_cmd_f7_format_open_sat(self):
        self.native_open("sat-open.sat")

    def test_cmd_f7_format_open_fbx(self):
        super().test_cmd_f7_format_open_fbx()


if __name__ == "__main__":
    unittest.main(verbosity=2)
