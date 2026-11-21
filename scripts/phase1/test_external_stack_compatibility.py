import copy
import unittest

import viewer


class ExternalDocumentCompatibilityTests(unittest.TestCase):
    @staticmethod
    def version_two(document):
        document = copy.deepcopy(document)
        document["version"] = 2
        document["integrity"]["digest"] = viewer._document_content_digest(document)
        return document

    def source(self):
        source = viewer.Session()
        source.apply("box")
        source.assembly_action("publish_link_source")
        return source

    def test_version_two_published_source_migrates_without_losing_its_identity(self):
        source = self.source()
        old_document = self.version_two(source.save_document())
        reopened = viewer.Session()
        reopened.load_document(old_document)
        saved = reopened.save_document()
        self.assertEqual(saved["version"], viewer.DOCUMENT_VERSION)
        self.assertEqual(saved["link_source_id"], old_document["link_source_id"])
        self.assertEqual(saved["history"], old_document["history"])

    def test_version_two_external_occurrence_reopens_and_refreshes_from_current_source(self):
        source = self.source()
        target = viewer.Session()
        target.capture_component({"id": "ROOT"})
        target.assembly_action("external_component", {
            "id": "LINK", "source": self.version_two(source.save_document()), "origin": [20, 0, 0],
        })
        old_document = self.version_two(target.save_document())
        reopened = viewer.Session()
        reopened.load_document(old_document)
        before = copy.deepcopy(reopened.components["LINK"]["external"])
        self.assertEqual(before["source_id"], source.link_source_id)
        source.edit(source.dag.active_body_id, {"length": 12})
        reopened.assembly_action("refresh_link", {"id": "LINK", "source": source.save_document()})
        after = reopened.components["LINK"]["external"]
        self.assertEqual(after["source_id"], before["source_id"])
        self.assertNotEqual(after["revision"], before["revision"])
        self.assertAlmostEqual(reopened.component_bodies["LINK"].volume(), 1200)
        self.assertEqual(reopened.save_document()["version"], viewer.DOCUMENT_VERSION)


if __name__ == "__main__":
    unittest.main()
