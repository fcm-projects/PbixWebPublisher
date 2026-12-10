"""Receta capturada del portal (HAR del 07/12/2026) contra respuestas con la forma real."""
import json
import unittest
from pathlib import Path

from pbixpublisher.domain.models import PublishedReport
from pbixpublisher.infrastructure.powerbi.embed_link_codec import decodePublicUrl
from pbixpublisher.infrastructure.powerbi.portal_embed_service import PortalEmbedRecipe, PortalPublicEmbedService
from pbixpublisher.infrastructure.powerbi.portal_version import PortalVersionResolver

TENANT = "aaaaaaaa-1111-4111-8111-111111111111"
WORKSPACE = "bbbbbbbb-2222-4222-8222-222222222222"
REPORT = "dddddddd-4444-4444-8444-444444444444"
EMBED_KEY = "eeeeeeee-5555-4555-8555-555555555555"
INTERACTIVE = (f"https://wabi-south-central-us-redirect.analysis.windows.net/snapshots/embed/workspaces/"
               f"{WORKSPACE}/reports/{REPORT}/interactive")


def embedCode(objectId, disabled=False):
    # Forma de la respuesta capturada de GET .../interactive
    return {"id": 1000001, "reportId": 2000002, "objectId": objectId, "snapshotName": "VENTAS-01",
            "embedType": 1, "disabled": disabled, "disabledByUser": False, "isSupported": True}


class FakeResponse:
    def __init__(self, payload):
        self.content = b"" if payload is None else json.dumps(payload).encode()
        self.payload = payload

    def json(self):
        return self.payload


class FakePortal:
    def __init__(self, existing, emptyPostResponse=False):
        self.codes = list(existing)
        self.emptyPostResponse = emptyPostResponse
        self.calls = []

    def request(self, method, url, json=None, headers=None, **kwargs):
        self.calls.append((method, url, json, headers))
        if method == "GET" and url == INTERACTIVE:
            return FakeResponse(self.codes)
        if method == "POST" and url == INTERACTIVE.removesuffix("/interactive"):
            self.codes.append(embedCode(EMBED_KEY))
            # Forma real de la respuesta del POST (HAR 02, 07/12/2026); None simula un cambio de formato
            return FakeResponse(None if self.emptyPostResponse else {
                "id": 4000004, "reportId": 3000003, "objectId": EMBED_KEY, "snapshotName": json and json["options"]["name"],
                "embedType": 1, "disabled": None})
        raise AssertionError(f"Llamada inesperada {method} {url}")


def buildService(portal):
    config = json.loads(Path(__file__).resolve().parents[1].joinpath("config.example.json").read_text(encoding="utf-8"))
    recipe = PortalEmbedRecipe.fromDict(config["portalRecipe"], TENANT)
    return PortalPublicEmbedService(portal, recipe, versionResolver=PortalVersionResolver("13.0.28522.1351"))


REPORT_INFO = PublishedReport(WORKSPACE, REPORT, "ds-1", "Ventas - Tablero")


class CreatedAtTests(unittest.TestCase):
    def testCreatedAtIsUtcLikeTheRegisteredLink(self):
        # Antes: hora local sin zona (14:57:30.306131) frente a UTC del registro (19:57:30Z).
        from datetime import timedelta
        from pbixpublisher.api.schemas import toPublicLinkModel
        from pbixpublisher.domain.models import PublicLinkResult

        link = buildService(FakePortal([embedCode(EMBED_KEY)])).createPublicLink(REPORT_INFO)
        self.assertEqual(link.createdAt.utcoffset(), timedelta(0))
        self.assertEqual(link.createdAt.microsecond, 0)
        payload = toPublicLinkModel(PublicLinkResult(REPORT_INFO, link, True)).model_dump(mode="json")
        self.assertTrue(payload["createdAt"].endswith("Z"), payload["createdAt"])


class PortalRecipeTests(unittest.TestCase):
    def testCreatesCodeWhenReportHasNone(self):
        portal = FakePortal([])
        link = buildService(portal).createPublicLink(REPORT_INFO)
        self.assertEqual([call[0] for call in portal.calls], ["GET", "POST"])  # la clave viene en el POST
        body, headers = portal.calls[1][2], portal.calls[1][3]
        self.assertEqual(body["options"]["name"], "Ventas - Tablero")
        self.assertEqual((body["snapshotEmbedResource"], body["options"]["embedType"]), ("{}", 1))
        self.assertEqual(headers["X-PowerBI-HostEnv"], "Power BI Web App")
        self.assertEqual(decodePublicUrl(link.url), {"k": EMBED_KEY, "t": TENANT, "c": 4})
        self.assertIn(link.url, link.iframeHtml)

    def testReusesActiveExistingCode(self):
        portal = FakePortal([embedCode(EMBED_KEY)])
        link = buildService(portal).createPublicLink(REPORT_INFO)
        self.assertEqual([call[0] for call in portal.calls], ["GET"])
        self.assertEqual(decodePublicUrl(link.url)["k"], EMBED_KEY)

    def testFallsBackToListingWhenPostResponseChanges(self):
        portal = FakePortal([], emptyPostResponse=True)
        link = buildService(portal).createPublicLink(REPORT_INFO)
        self.assertEqual([call[0] for call in portal.calls], ["GET", "POST", "GET"])
        self.assertEqual(decodePublicUrl(link.url)["k"], EMBED_KEY)

    def testIgnoresDisabledCodes(self):
        portal = FakePortal([embedCode("old-key", disabled=True)])
        link = buildService(portal).createPublicLink(REPORT_INFO)
        self.assertEqual([call[0] for call in portal.calls], ["GET", "POST"])
        self.assertEqual(decodePublicUrl(link.url)["k"], EMBED_KEY)

    def testCapturedLinkMatchesCodec(self):
        captured = ("https://app.powerbi.com/view?r=eyJrIjoiZWVlZWVlZWUtNTU1NS00NTU1LTg1NTUtNTU1NTU1NTU1NTU1IiwidCI6ImFhYWFhYWFhLTExMTEtNDExMS04MTExLTExMTExMTExMTExMSIsImMiOjR9")
        self.assertEqual(decodePublicUrl(captured), {"k": EMBED_KEY, "t": TENANT, "c": 4})



class LinkCheckTests(unittest.TestCase):
    def linkFor(self, key):
        from pbixpublisher.domain.models import PublicEmbedLink
        from pbixpublisher.infrastructure.powerbi.embed_link_codec import buildPublicUrl
        return PublicEmbedLink(REPORT, buildPublicUrl(key, TENANT, 4), "<iframe/>", None)

    def testActiveDeletedAndDisabledCodes(self):
        cases = ([embedCode(EMBED_KEY)], True), ([], False), ([embedCode(EMBED_KEY, disabled=True)], False), \
                ([embedCode("otra-clave")], False)
        for codes, expected in cases:
            portal = FakePortal(codes)
            self.assertIs(buildService(portal).isLinkActive(REPORT_INFO, self.linkFor(EMBED_KEY)), expected, codes)
            self.assertEqual([call[0] for call in portal.calls], ["GET"], "solo lectura")

    def testUnverifiableReturnsNone(self):
        class FailingPortal:
            def request(self, *args, **kwargs):
                raise ConnectionError("sin red")
        with self.assertLogs("pbixpublisher.infrastructure.powerbi.portal_embed_service", "WARNING"):
            self.assertIsNone(buildService(FailingPortal()).isLinkActive(REPORT_INFO, self.linkFor(EMBED_KEY)))
        from pbixpublisher.domain.models import PublicEmbedLink
        broken = PublicEmbedLink(REPORT, "https://app.powerbi.com/otra", "<iframe/>", None)
        with self.assertLogs("pbixpublisher.infrastructure.powerbi.portal_embed_service", "WARNING"):
            self.assertIsNone(buildService(FakePortal([])).isLinkActive(REPORT_INFO, broken))

if __name__ == "__main__":
    unittest.main()
