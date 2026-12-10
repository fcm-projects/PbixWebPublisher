import unittest

from pbixpublisher.infrastructure.powerbi.embed_link_codec import buildPublicUrl, decodePublicUrl
from pbixpublisher.infrastructure.powerbi.template_engine import TemplateError, extractPath, renderTemplate


class TemplateEngineTests(unittest.TestCase):
    def testRendersNestedTemplatesAndKeepsTypes(self):
        body = {"id": "{internalId}", "label": "Rep {reportName}", "items": ["{reportId}"]}
        rendered = renderTemplate(body, {"internalId": 123, "reportName": "Ventas", "reportId": "abc"})
        self.assertEqual(rendered, {"id": 123, "label": "Rep Ventas", "items": ["abc"]})

    def testMissingVariableRaises(self):
        with self.assertRaises(TemplateError):
            renderTemplate("{unknown}", {})

    def testExtractsWithIndexesAndFilters(self):
        document = {"reports": [{"objectId": "AAA", "id": 1}, {"objectId": "bbb", "id": 2}]}
        self.assertEqual(extractPath(document, "reports.1.id"), 2)
        self.assertEqual(extractPath(document, "reports[objectId={reportId}].id", {"reportId": "BBB"}), 2)
        with self.assertRaises(TemplateError):
            extractPath(document, "reports[objectId=zzz].id")


class EmbedLinkCodecTests(unittest.TestCase):
    def testRoundTrip(self):
        url = buildPublicUrl("ffffffff-6666-4666-8666-666666666666", "tenant-guid", 4)
        self.assertTrue(url.startswith("https://app.powerbi.com/view?r=eyJrIjoi"))
        self.assertEqual(decodePublicUrl(url), {"k": "ffffffff-6666-4666-8666-666666666666", "t": "tenant-guid", "c": 4})


if __name__ == "__main__":
    unittest.main()
