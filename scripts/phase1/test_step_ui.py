from __future__ import annotations

import unittest
from pathlib import Path


class StepUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        static_dir = Path(__file__).resolve().parent / "static"
        cls.html = (static_dir / "index.html").read_text(encoding="utf-8")
        cls.messages = (static_dir / "ui-i18n.js").read_text(encoding="utf-8")

    def test_step_controls_are_separate_from_json_document_open_save(self) -> None:
        self.assertRegex(
            self.html,
            r'id="open-document"[^>]*accept="\.cadworkbench\.json,application/json(?:,[^"]*)?"',
        )
        self.assertNotRegex(
            self.html,
            r'id="open-document"[^>]*accept="[^"]*\.(?:step|stp)(?:,|")',
        )
        self.assertRegex(
            self.html,
            r'id="open-step"[^>]*accept="\.step,\.stp,application/step,model/step"',
        )
        self.assertIn('id="export-step-scope"', self.html)
        self.assertRegex(self.html, r'<option value="active"[^>]*workbench\.export_step_active')
        self.assertRegex(self.html, r'<option value="all"[^>]*workbench\.export_step_all')
        self.assertRegex(self.html, r'<option value="active" data-i18n-option="workbench\.export_step_active"')
        self.assertRegex(self.html, r'<option value="all" data-i18n-option="workbench\.export_step_all"')
        self.assertIn('<summary><span data-i18n="workbench.step_limitations_label">', self.html)
        self.assertIn('<p><span data-i18n="workbench.step_limitations">', self.html)
        self.assertIn('postRawStep("/api/step/import"', self.html)
        self.assertIn("/api/step/export?scope=", self.html)
        self.assertRegex(
            self.html,
            r'stepFileInput\.addEventListener[\s\S]*?if \(!window\.confirm\(workbenchUI\.t\("workbench\.step_replace_confirm"\)\)\) return;[\s\S]*?postRawStep\("/api/step/import"',
        )

    def test_limitations_and_whole_document_warning_are_localized(self) -> None:
        self.assertRegex(
            self.messages,
            r"step_limitations:.*source assembly structure and poses, names, colors, metadata, and design history are lost",
        )
        self.assertRegex(self.messages, r"step_replace_confirm:.*replace the entire current document")
        self.assertRegex(self.messages, r"step_limitations:.*來源組立結構與姿態")
        self.assertRegex(self.messages, r"step_replace_confirm:.*取代整份目前文件")
        self.assertRegex(self.messages, r"(?i)status_step_exported:.*assembly components and poses were excluded")

    def test_step_export_status_reports_browser_handoff_not_save_completion(self) -> None:
        self.assertIn(
            'status_step_exported: "STEP download handed to the browser: {scope}. '
            'Final saving is unconfirmed; assembly components and poses were excluded."',
            self.messages,
        )
        self.assertIn(
            'status_step_exported: "已將 STEP 下載交給瀏覽器：{scope}。'
            '尚未確認檔案是否儲存；組立元件與姿態未包含。"',
            self.messages,
        )
        self.assertNotIn('status_step_exported: "Exported STEP:', self.messages)
        self.assertNotIn('status_step_exported: "已匯出 STEP:', self.messages)

    def test_open_limitations_panel_is_bounded_and_wraps_outside_docbar_flow(self) -> None:
        self.assertIn("#docbar .step-info { flex: 0 0 auto; }", self.html)
        self.assertRegex(
            self.html,
            r"#docbar \.step-info\[open\] > p\s*\{[^}]*position:\s*fixed;"
            r"[^}]*width:\s*min\(36rem, calc\(100vw - 20px\)\);"
            r"[^}]*max-height:\s*calc\(100vh - 46px\);"
            r"[^}]*overflow:\s*auto;[^}]*white-space:\s*normal;"
            r"[^}]*overflow-wrap:\s*anywhere;",
        )


if __name__ == "__main__":
    unittest.main()
