"""Round-two selection recipes through real Chrome canvas interactions."""

import copy
import hashlib
import io
import unittest
from pathlib import Path

from OCP.BRepTools import BRepTools

import test_f7_ledger_rows_browser as browser


EVIDENCE = Path.home() / "f7-deliver" / "round2-browser-evidence"


class F7Round2SelectionBrowser(browser.F7SelectionBrowser):
    def native_bytes(self):
        result = {}
        for ident, body in self.session.component_bodies.items():
            stream = io.BytesIO()
            BRepTools.Write_s(body.raw, stream)
            result[ident] = stream.getvalue()
        return result

    def evidence(self, state):
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        self.page.screenshot(path=EVIDENCE / f"{self._testMethodName[5:]}-{state}.png", animations="disabled")

    def pick(self, kind, ident):
        shapes = self.native_bytes()
        result = super().pick(kind, ident)
        self.assertEqual(self.native_bytes(), shapes)
        self.assertEqual(self.session.filtered_selection["id"], ident)
        self.evidence("valid")
        return result

    def reject_request(self, path, body):
        self.raw_request("/api/document/save", {})
        saved = self.backup.read_bytes()
        digest = hashlib.sha256(saved).hexdigest()
        before = self.session.document_signature()
        shapes = self.native_bytes()
        assembly = self.session.assembly.snapshot()
        selection = copy.deepcopy(self.session.filtered_selection)
        filters = copy.deepcopy(self.session.selection_filter_payload())
        result = self.request(path, body, status=400)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "entity_not_found" if body["kind"] == "joint_origin" else "occluder_filtered_out")
        self.assertEqual(self.session.document_signature(), before)
        self.assertEqual(before["backup_bytes_sha256"], digest)
        self.assertEqual(self.backup.read_bytes(), saved)
        self.assertEqual(hashlib.sha256(self.backup.read_bytes()).hexdigest(), digest)
        self.assertEqual(self.native_bytes(), shapes)
        self.assertEqual(self.session.assembly.snapshot(), assembly)
        self.assertEqual(self.session.filtered_selection, selection)
        self.assertEqual(self.session.selection_filter_payload(), filters)


if __name__ == "__main__":
    unittest.main()
