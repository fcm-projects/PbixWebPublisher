"""Detección automática de la versión del portal (options.version de la receta)."""
import unittest
from unittest import mock

from pbixpublisher.domain.errors import EmbedCodeError
from pbixpublisher.infrastructure.http.authorized_http_client import ExternalApiError
from pbixpublisher.infrastructure.powerbi.portal_version import PortalVersionResolver

from test_portal_auth import FakeHtmlResponse
from test_portal_recipe import REPORT_INFO, buildService

PAGE = "<html><head>" + "x" * 5000 + "<script>powerbi.build = '13.0.29100.12';\npowerbi.buildDetails = '13.0.29100.12';</script>"


class CountingSession:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), 0

    def get(self, url, **kwargs):
        self.calls += 1
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class PortalVersionResolverTests(unittest.TestCase):
    def testDetectsTheCurrentBuildAndCachesIt(self):
        now = [0.0]
        session = CountingSession(FakeHtmlResponse(PAGE), FakeHtmlResponse(PAGE.replace("29100.12", "29200.1")))
        resolver = PortalVersionResolver("auto", "13.0.28522.1351", session=session, clock=lambda: now[0])
        self.assertEqual(resolver.describe(), {"value": "13.0.29100.12", "source": "app.powerbi.com"})
        now[0] = 11 * 3600
        self.assertEqual(resolver.resolve(), "13.0.29100.12")
        self.assertEqual(session.calls, 1, "se guarda 12 horas")
        now[0] = 13 * 3600
        self.assertEqual(resolver.resolve(), "13.0.29200.1", "toma la nueva versión de Power BI")

    def testFallsBackAndRetriesSoonWhenDetectionFails(self):
        now = [0.0]
        session = CountingSession(ConnectionError("sin red"), FakeHtmlResponse("<html>sin versión</html>"),
                                  FakeHtmlResponse(PAGE))
        resolver = PortalVersionResolver("auto", "13.0.28522.1351", session=session, clock=lambda: now[0])
        with self.assertLogs("pbixpublisher.infrastructure.powerbi.portal_version", "WARNING"):
            described = resolver.describe()
        self.assertEqual((described["value"], described["source"]), ("13.0.28522.1351", "fallback"))
        now[0] = 601
        self.assertEqual(resolver.describe()["source"], "fallback", "página sin la marca")
        now[0] = 1202
        self.assertEqual(resolver.resolve(), "13.0.29100.12")

    def testWithoutFallbackTheFailureIsExplicit(self):
        resolver = PortalVersionResolver("auto", None, session=CountingSession(FakeHtmlResponse("x", status=503)))
        with self.assertRaises(EmbedCodeError):
            resolver.resolve()

    def testFixedVersionNeverCallsTheNetwork(self):
        session = CountingSession()
        resolver = PortalVersionResolver("13.0.28522.1351", session=session)
        self.assertEqual(resolver.describe(), {"value": "13.0.28522.1351", "source": "config"})
        self.assertEqual(session.calls, 0)


class RejectingVersionPortal:
    def request(self, method, url, **kwargs):
        if method == "GET":
            return mock.Mock(content=b"[]", json=lambda: [])
        raise ExternalApiError(method, url, 400, '{"details":[{"message":"The Version field is required."}]}', "req-400")


class RecipeVersionTests(unittest.TestCase):
    def testRejectedVersionExplainsWhatToReview(self):
        with self.assertRaises(EmbedCodeError) as context:
            buildService(RejectingVersionPortal()).createPublicLink(REPORT_INFO)
        message = str(context.exception)
        for expected in ("13.0.28522.1351", "portalVersion", "portalVersionFallback", "portal-probe"):
            self.assertIn(expected, message)


if __name__ == "__main__":
    unittest.main()
