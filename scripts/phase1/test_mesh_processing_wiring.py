from __future__ import annotations

import ast
import json
import re
import unittest
from html.parser import HTMLParser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
HTML = (ROOT / "scripts/phase1/static/index.html").read_text(encoding="utf-8")
LOCALES = (ROOT / "scripts/phase1/static/ui-i18n.js").read_text(encoding="utf-8")
SCHEMAS = HTML.split("const meshToolCommands = {", 1)[1].split("\n    };", 1)[0]
HISTORY = ast.parse((ROOT / "scripts/phase2/history.py").read_text(encoding="utf-8"))
SPECS = next(ast.literal_eval(node.value) for node in HISTORY.body if isinstance(node, ast.Assign)
             and any(isinstance(target, ast.Name) and target.id == "MESH_OPERATION_SPECS" for target in node.targets))


class Elements(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = {}

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        if "id" in attributes:
            if attributes["id"] in self.ids:
                raise AssertionError(f"duplicate HTML id: {attributes['id']}")
            self.ids[attributes["id"]] = (tag, attributes)


class MeshProcessingWiringTests(unittest.TestCase):
    def test_panel_selection_busy_gate_and_submit_handler(self):
        elements = Elements()
        elements.feed(HTML)
        for element in ("mesh-tools-panel", "mesh-tools-target", "mesh-operation-form", "mesh-tools-fields",
                        "mesh-command", "mesh-command-fields", "mesh-operation-apply", "mesh-operation-status"):
            self.assertIn(element, elements.ids)
        self.assertIn("disabled", elements.ids["mesh-tools-fields"][1])
        self.assertEqual(elements.ids["mesh-operation-apply"][1]["type"], "submit")
        self.assertIn('mesh.selection.kind === "mesh_body"', HTML)
        self.assertIn('.disabled = !body || workbenchBusy;', HTML)
        self.assertIn('if (!body || workbenchBusy) return;', HTML)
        self.assertIn('addEventListener("submit", applyMeshOperation)', HTML)
        self.assertIn('addEventListener("change", () => renderMeshTools(current))', HTML)
        show = HTML.split("function show(mesh) {", 1)[1].split("scene.remove(partGroup)", 1)[0]
        self.assertIn("renderMeshTools(mesh);", show)

    def test_every_history_command_has_a_compatible_form_and_bilingual_timeline_label(self):
        schemas = dict(re.findall(r"\n      (mesh_\w+): (.*?)(?=\n      mesh_|\Z)", SCHEMAS, re.DOTALL))
        self.assertEqual(set(schemas), set(SPECS))
        self.assertEqual(len(schemas), 19)
        operation_labels = HTML.split("const operationMessages = {", 1)[1].split("\n    };", 1)[0]
        for command, (_, required, optional) in SPECS.items():
            with self.subTest(command=command):
                fields = set(re.findall(r'name: "([a-z_]+)"', schemas[command]))
                self.assertTrue(set(required) <= fields)
                self.assertTrue(fields <= set(required) | set(optional))
                label = re.search(rf'{command}: "(workbench\.[a-z_]+)"', operation_labels)
                self.assertIsNotNone(label)
                key = label.group(1).split(".", 1)[1]
                messages = re.findall(rf'\b{key}: ("(?:\\.|[^"\\])*")', LOCALES)
                self.assertEqual(len(messages), 2)
                self.assertNotEqual(*messages)
                for field in fields:
                    self.assertEqual(len(re.findall(rf"\bmesh_param_{field}:", LOCALES)), 2)

    def test_all_mesh_messages_have_matching_bilingual_parameters(self):
        messages = {}
        for key, value in re.findall(r'\b(mesh_[a-z_]+): ("(?:\\.|[^"\\])*")', LOCALES):
            messages.setdefault(key, []).append(json.loads(value))
        self.assertGreater(len(messages), 70)
        for key, translations in messages.items():
            with self.subTest(key=key):
                self.assertEqual(len(translations), 2)
                self.assertEqual(set(re.findall(r"\{(\w+)\}", translations[0])),
                                 set(re.findall(r"\{(\w+)\}", translations[1])))
        for key in re.findall(r'"workbench\.(mesh_[a-z_]+)"', HTML):
            self.assertIn(key, messages)

    def test_handler_posts_small_inputs_refreshes_and_handles_rejection(self):
        handler = HTML.split("async function applyMeshOperation(event) {", 1)[1].split("function renderBodies", 1)[0]
        self.assertIn("event.preventDefault();", handler)
        self.assertIn("readMeshOperationParams(command, body)", handler)
        self.assertIn('await post("/api/mesh/operation", { command, params })', handler)
        self.assertIn("show(payload);", handler)
        self.assertIn("if (err.payload) show(err.payload);", handler)
        self.assertIn("setWorkbenchBusy(true)", handler)
        self.assertIn("setWorkbenchBusy(false)", handler)
        self.assertIn("result.no_change", handler)
        self.assertNotIn("textContent", handler)
        self.assertNotIn("vertices:", handler)
        self.assertNotIn("triangles:", handler)
        reader = HTML.split("function readMeshOperationParams(command, body) {", 1)[1].split("async function applyMeshOperation", 1)[0]
        self.assertIn("target_mesh_id: body.id", reader)
        self.assertIn("if (field.optional && !raw) return", reader)
        self.assertIn("input.selectedOptions", reader)
        self.assertIn("Number.isFinite", reader)
        self.assertIn("Number.isInteger", reader)
        self.assertIn('value.length !== 3', reader)
        self.assertIn("throw meshInputError(field)", reader)

    def test_status_descriptors_and_forms_rerender_on_language_change_without_losing_inputs(self):
        self.assertIn("meshOperationStatus = localized(key, params);", HTML)
        render = HTML.split("function renderMeshOperationStatus() {", 1)[1].split("function setMeshOperationStatus", 1)[0]
        self.assertIn("setText(status, meshOperationStatus.$message, meshOperationStatus.params)", render)
        self.assertIn('status.classList.toggle("error"', render)
        self.assertIn('addEventListener("workbench:languagechange", renderMeshOperationStatus)', HTML)
        listeners = re.findall(r'addEventListener\("workbench:languagechange", \(\) => \{(.*?)\n    \}\);', HTML, re.DOTALL)
        self.assertTrue(any("renderMeshTools(current)" in listener for listener in listeners))
        tools = HTML.split("function renderMeshTools(mesh) {", 1)[1].split("function meshInputError", 1)[0]
        self.assertIn("fields.dataset.command === command", tools)
        self.assertIn("fields.dataset.meshId", tools)
        self.assertIn("previous[input.dataset.meshParam]", tools)
        self.assertIn("previous[field.name]", tools)
        self.assertIn("setOptionText(option, text.$message, text.params)", tools)
        self.assertNotIn("formatMessage", tools)

    def test_mesh_tool_pickers_and_options_cover_boundary_tools_and_groups(self):
        tools = HTML.split("function renderMeshTools(mesh) {", 1)[1].split("function meshInputError", 1)[0]
        self.assertIn("tool.id !== body.id", tools)
        self.assertIn("body.measurements.boundary_loops", tools)
        self.assertIn("body.face_groups", tools)
        self.assertIn("JSON.stringify(loop)", tools)
        self.assertIn('input.multiple = field.type === "tools" || field.type === "groups"', tools)
        for name in ("copy", "cap", "merge_vertices", "remove_degenerate", "fill_holes"):
            self.assertRegex(SCHEMAS, rf'name: "{name}", type: "checkbox"')
        for choices in ('["join", "cut", "intersect"]', '["both", "positive", "negative"]'):
            self.assertIn(choices, SCHEMAS)
        self.assertIn('name: "triangle_ids", type: "ids", optional: true', SCHEMAS)

    def test_mesh_measurements_and_triangle_group_colors_are_wired(self):
        rows = HTML.split("function renderMeshBodies(mesh) {", 1)[1].split("const meshToolCommands", 1)[0]
        for value in ("body.volume == null", "body.area", "body.free_edges", "body.watertight", "body.components", "body.face_groups"):
            self.assertIn(value, rows)
        self.assertIn('localized("workbench.mesh_open_volume")', rows)
        self.assertIn('measurements: localized("workbench.mesh_measurements"', rows)
        render = HTML.split("function addImportedMesh(group, body, selected) {", 1)[1].split("function meshWarnings", 1)[0]
        self.assertIn("indexed.toNonIndexed()", render)
        self.assertIn("faceGroup.triangles.forEach", render)
        self.assertIn("triangleId.slice(1)", render)
        self.assertIn('geo.setAttribute("color"', render)
        self.assertIn("vertexColors: faceGroups.length > 0", render)
        self.assertIn("side: THREE.DoubleSide", render)
        self.assertIn("emissive: selected ?", render)


if __name__ == "__main__":
    unittest.main()
