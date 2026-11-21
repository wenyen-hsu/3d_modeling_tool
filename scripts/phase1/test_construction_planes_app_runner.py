#!/usr/bin/env python3
"""Pure runner checks: no viewer, server, or browser is started."""

import ast
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import test_construction_planes_app as runner


class RunnerTests(unittest.TestCase):
    def test_profile_feature_uses_region_panel_when_available(self):
        page = object()
        button, panel, apply = Mock(), Mock(), Mock()
        for count in (0, 1):
            apply.reset_mock()
            button.reset_mock()
            panel.count.return_value = count
            for operation in ("sketch_extrude", "sketch_revolve"):
                with patch.object(runner, "_loc", side_effect=lambda _, selector: (
                        panel if selector == "#profile-panel" else apply if selector == "#profile-apply" else button)):
                    runner._apply_sketch_feature_ui(page, operation)
            self.assertEqual(button.click.call_count, 2)
            self.assertEqual(apply.click.call_count, 2 if count else 0)

    def test_plane_profile_uses_adapted_spline_creation_and_propagates_failure(self):
        page, api = object(), Mock()
        sketch = {"id": "s1", "op": "sketch", "params": {"plane_ref": "plane:p1"}}
        feature = {"id": "e1", "op": "sketch_extrude", "params": {
            "source_sketch_id": "s1", "sketch": {"plane_ref": "plane:p1"}}}
        api.get.return_value = {"history": [sketch, feature]}
        for failure in (None, RuntimeError("spline apply failed")):
            with patch.object(runner, "_select_next_plane_ui"), \
                    patch.object(runner, "_wait_until"), \
                    patch.object(runner, "_loc"), \
                    patch.object(runner, "_create_spline_ui", side_effect=failure) as create:
                if failure:
                    with self.assertRaisesRegex(RuntimeError, "spline apply failed"):
                        runner._create_profile_and_extrude(page, api, "plane:p1")
                else:
                    result = runner._create_profile_and_extrude(page, api, "plane:p1")
                    self.assertEqual(result["feature"], feature)
                    self.assertEqual(result["sketch"], sketch)
                create.assert_called_once_with(page)

    def test_spline_creation_uses_tool_controls_and_propagates_failure(self):
        button, control = Mock(), Mock()
        page = object()
        for tool in (None, "spline"):
            button.reset_mock()
            control.reset_mock()
            button.get_attribute.return_value = tool
            with patch.object(runner, "_loc", side_effect=lambda _, selector: button if selector == "#sk-spline" else control):
                runner._create_spline_ui(page)
                button.click.assert_called_once_with()
                if tool:
                    control.fill.assert_called_once_with("[[1,2],[3,1],[5,2],[3,3]]")
                else:
                    control.click.assert_not_called()
        button.click.side_effect = TimeoutError("spline button unavailable")
        with patch.object(runner, "_loc", return_value=button), self.assertRaisesRegex(TimeoutError, "unavailable"):
            runner._create_spline_ui(page)

    def test_recovery_waits_for_actionability_and_propagates_failure(self):
        button = Mock()
        button.is_disabled.return_value = True
        page = object()
        with patch.object(runner, "_loc", return_value=button) as locate:
            runner._recover_ui(page)
            locate.assert_called_once_with(page, "#recover-document")
            button.is_disabled.assert_not_called()
            button.click.assert_called_once_with(timeout=10000)
            button.click.side_effect = TimeoutError("control stayed disabled")
            with self.assertRaisesRegex(TimeoutError, "control stayed disabled"):
                runner._recover_ui(page)

    def test_existing_target_requires_explicit_reset_approval(self):
        with self.assertRaisesRegex(ValueError, "allow-reset"):
            runner.validate_base_url("http://127.0.0.1:8765", False)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            runner._parse_args(["--base-url", "http://localhost:8765"])

    def test_loopback_and_remote_guards(self):
        for url in ("http://127.0.0.1:8765/", "http://localhost:8765/", "http://[::1]:8765/"):
            self.assertEqual(runner.validate_base_url(url, True), url.rstrip("/"))
        for url in ("https://example.com", "http://192.168.1.2:8765", "http://localhost.example.com"):
            with self.assertRaisesRegex(ValueError, "non-loopback"):
                runner.validate_base_url(url, True)
            self.assertEqual(runner.validate_base_url(url, True, True), url)

    def test_rejects_malformed_and_credential_urls(self):
        for url in ("file:///etc/passwd", "http://user:password@localhost", "localhost:8765",
                    "http://localhost/?query=yes", "http://localhost/#fragment", "http://localhost:99999"):
            with self.assertRaises(ValueError):
                runner.validate_base_url(url, True)

    def test_cli_output_and_remote_alias(self):
        args = runner._parse_args(["--base-url", "https://example.com", "--allow-reset", "--allow-remote",
                                   "--out", "/example/results", "--source-checks"])
        self.assertTrue(args.allow_non_loopback)
        self.assertEqual(args.output_dir, Path("/example/results"))
        self.assertTrue(args.source_checks)

    def test_frame_validation_normal_empty_and_invalid(self):
        frame = {"origin": [1, 2, 3], "normal": [0, 0, 1], "xdir": [1, 0, 0]}
        runner.assert_frame(frame)
        for invalid in ({}, {**frame, "normal": [0, 0, 0]}, {**frame, "origin": [float("inf"), 0, 0]},
                        {**frame, "xdir": [0, 0, 1]}, {**frame, "ydir": [0, float("nan"), 0]}):
            with self.assertRaises(AssertionError):
                runner.assert_frame(invalid)

    def test_rigid_transform_uses_frame_origin_and_rotation(self):
        old = {"origin": [0, 0, 0], "normal": [0, 0, 1], "xdir": [1, 0, 0]}
        new = {"origin": [4, 5, 6], "normal": [0, -1, 0], "xdir": [1, 0, 0]}
        self.assertEqual(runner.transformed_centroid(old, new, [1, 2, 3]), [5, 2, 8])

    def test_persistence_projection_keeps_document_and_model_fields_exactly(self):
        document = {"history": [{"id": "n1"}], "timestamp": "do-not-strip"}
        state = {"history": document["history"], "works": {"planes": {}}, "active_body_id": "n1",
                 "selection": {"kind": "face", "id": 3}, "bodies": [{"id": "n1", "mesh": {"volume": 4.3}}],
                 "document_status": {"state": "verified"}}
        canonical = runner.canonical_snapshot(state, document)
        self.assertEqual(canonical["document"], document)
        for key in ("history", "works", "active_body_id", "selection", "bodies"):
            self.assertEqual(canonical["session"][key], state[key])
        changed = {**state, "selection": {"kind": "face", "id": 4}}
        self.assertNotEqual(canonical, runner.canonical_snapshot(changed, document))
        self.assertEqual(runner.canonical_snapshot({}, {}), {"document": {}, "session": {}})

    def test_case_table_covers_eight_distinct_operations(self):
        self.assertEqual({case.method for case in runner.PLANE_CASES}, set(runner.METHODS))
        self.assertEqual(len(runner.PLANE_CASES), 8)
        for case in runner.PLANE_CASES:
            self.assertTrue(case.fields)
            self.assertTrue(case.edit_fields)
            self.assertNotEqual(case.edit_fields, case.alternate_fields)
        self.assertEqual({(case.setup, case.method) for case in runner.CURVED_CASES},
                         {(f"ui_{shape}", method) for shape in ("cone", "sphere", "loft")
                          for method in ("plane_tangent", "plane_perpendicular")})
        self.assertEqual(set(runner.PICKED_METHODS), {"plane_points", "plane_two_edges", "plane_angle", "plane_along_path"})
        self.assertEqual(set(runner.PATH_CASES), {"curved-edge", "two-edge-chain", "sketch-spline"})

    def test_fixture_digest(self):
        with tempfile.TemporaryDirectory() as folder:
            fixture = Path(folder) / "fixture.json"
            fixture.write_bytes(b"{}")
            self.assertEqual(runner._fixture_provenance(fixture)["sha256"],
                             "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a")

    def test_runner_does_not_import_app_or_evaluate_browser_scripts(self):
        tree = ast.parse(Path(runner.__file__).read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                self.assertFalse({alias.name.split(".")[-1] for alias in node.names} & {"viewer", "safe", "history"})
            if isinstance(node, ast.ImportFrom):
                self.assertNotIn((node.module or "").split(".")[-1], {"viewer", "safe", "history"})
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                self.assertNotIn(node.func.attr, {"evaluate", "evaluate_handle", "wait_for_function"})


if __name__ == "__main__":
    unittest.main()
