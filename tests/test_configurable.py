"""Valores con tendencia a cambiar: se ajustan en config.json y la API los respeta sin tocar código."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from pbixpublisher.api.app import ApiServices, createApp
from pbixpublisher.api.security import NoAuthenticator
from pbixpublisher.config import loadSettings
from pbixpublisher.domain.models import JobStatus, PublicLinkResult
from pbixpublisher.infrastructure.powerbi.embed_link_codec import decodePublicUrl
from pbixpublisher.infrastructure.powerbi.portal_embed_service import PortalEmbedRecipe, PortalPublicEmbedService
from pbixpublisher.infrastructure.powerbi.portal_version import PortalVersionResolver
from pbixpublisher.infrastructure.sharepoint.texts import SharePointTexts
from pbixpublisher.infrastructure.sharepoint.write_back_observer import SharePointWriteBackObserver
from pbixpublisher.main import Container

from fakes import makeSource
from test_jobs import buildSystem
from test_portal_auth import FakeHtmlResponse, FakeProvider, writeConfig
from test_portal_recipe import EMBED_KEY, REPORT_INFO, TENANT, FakePortal
from test_portal_version import CountingSession

ROOT = Path(__file__).resolve().parents[1]


def configWith(tempDir: Path, change) -> Path:
    path = writeConfig(tempDir)
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


class TuningTests(unittest.TestCase):
    def setUp(self):
        self.tempDir = Path(tempfile.mkdtemp())
        patcher = mock.patch("pbixpublisher.infrastructure.auth.token_providers.DelegatedUserTokenProvider", FakeProvider)
        patcher.start()
        self.addCleanup(patcher.stop)

    def testExampleDefaultsMatchTheCode(self):
        example = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        defaults = loadSettings(writeConfig(self.tempDir)).tuning.__class__()
        self.assertEqual(example["tuning"], {name: getattr(defaults, name) for name in example["tuning"]})
        self.assertEqual(SharePointTexts.fromDict(example["sharepoint"]["texts"]), SharePointTexts())

    def testOverridesReachEveryComponent(self):
        def change(data):
            data["tuning"] = {"httpTimeoutSeconds": 120, "httpMaxRetries": 2, "importPollSeconds": 2.5,
                              "importTimeoutMinutes": 90, "largeFileThresholdMb": 500, "sessionCheckCacheSeconds": 15}
        container = Container(loadSettings(configWith(self.tempDir, change)))
        publisher = container.reportPublisher()
        self.assertEqual((publisher.pollIntervalSeconds, publisher.timeoutSeconds), (2.5, 5400))
        self.assertEqual((publisher.apiClient.maxRetries, publisher.apiClient.timeoutSeconds), (2, 120))
        self.assertEqual((publisher.portalClient.maxRetries, publisher.portalClient.timeoutSeconds), (1, 120),
                         "el registro del informe no se reintenta más de una vez")
        self.assertEqual((container.graphClient().maxRetries, container.graphClient().timeoutSeconds), (2, 120))
        self.assertEqual(container.folderService().fabricClient.maxRetries, 2)
        self.assertEqual(container.policy().largeFileThresholdBytes, 500 * 1024 * 1024)
        self.assertEqual(container.sessionMonitor().cacheSeconds, 15)
        self.assertEqual(container.embedService().httpClient.maxRetries, 1, "el portal nunca reintenta más de una vez")

    def testRejectsUnknownOrInvalidValues(self):
        for tuning in ({"httpTimeOut": 10}, {"httpMaxRetries": 0}):
            with self.assertRaises(ValueError):
                loadSettings(configWith(self.tempDir, lambda data: data.update(tuning=tuning)))

    def testRetryAfterFollowsTheConfiguredThreshold(self):
        submit, store, dispatcher, _, _ = buildSystem({7: makeSource("item-7", "Ventas.pbix")}, delay=0.5)
        self.addCleanup(dispatcher.shutdown)
        services = ApiServices(submit, store, dispatcher, NoAuthenticator(), "1.0.0", retryAfterSeconds=7,
                               largeRetryAfterSeconds=99, largeFileThresholdBytes=1)
        response = TestClient(createApp(services)).post("/api/v1/sharepoint-imports", json={"file": {"listItemId": 7}})
        self.assertEqual(response.headers["Retry-After"], "99")


class FakeGraph:
    def __init__(self):
        self.patches = []

    def request(self, method, path, json=None, **kwargs):
        self.patches.append(json)


class SharePointTextsTests(unittest.TestCase):
    def testCustomTextsAreWritten(self):
        texts = SharePointTexts.fromDict({"statusPublished": "Listo", "published": "Disponible en Power BI.",
                                          "jobInProgress": "Procesando {jobId}...", "linkCreated": "Enlace listo."})
        graph = FakeGraph()
        observer = SharePointWriteBackObserver(graph, texts=texts)
        job = mock.Mock(jobId="job-1", status=JobStatus.SUCCEEDED, publicUrl=None, reportId="rep-1",
                        sourceFile=makeSource("item-7", "Ventas.pbix"))
        observer.onJobStarted(job)
        observer.onJobFinished(job)
        observer.onPublicLink(job.sourceFile, PublicLinkResult(REPORT_INFO, mock.Mock(url="https://x"), True))
        started, finished, link = graph.patches
        self.assertEqual(started["PublishMessage"], "Procesando job-1...")
        self.assertEqual((finished["PublishStatus"], finished["PublishMessage"]), ("Listo", "Disponible en Power BI."))
        self.assertEqual(link["PublishMessage"], "Enlace listo.")

    def testInvalidTextsFailAtStartup(self):
        for texts in ({"estadoPublicado": "x"}, {"statusError": " "}):
            with self.assertRaises(ValueError):
                SharePointTexts.fromDict(texts)


class PortalFormatTests(unittest.TestCase):
    def recipe(self, **extra):
        data = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))["portalRecipe"]
        data.update(extra)
        return PortalEmbedRecipe.fromDict(data, TENANT)

    def testPublicLinkFormatComesFromTheRecipe(self):
        recipe = self.recipe(publicLink={"baseUrl": "https://app.powerbi.com/view2?r=",
                                         "payload": {"key": "{key}", "tenant": "{tenantId}", "cluster": "{clusterNumber}"},
                                         "iframeWidth": 800, "iframeHeight": 600})
        service = PortalPublicEmbedService(FakePortal([]), recipe, versionResolver=PortalVersionResolver("13.0.1.1"))
        link = service.createPublicLink(REPORT_INFO)
        self.assertTrue(link.url.startswith("https://app.powerbi.com/view2?r="))
        self.assertEqual(decodePublicUrl(link.url), {"key": EMBED_KEY, "tenant": TENANT, "cluster": 4})
        self.assertIn('width="800" height="600"', link.iframeHtml)

    def testVersionSourceComesFromTheRecipe(self):
        session = CountingSession(FakeHtmlResponse("<meta name='pbi-version' content='14.1.2.3'>"))
        resolver = PortalVersionResolver.fromRecipe({
            "portalVersion": "auto", "portalVersionFallback": "13.0.28522.1351",
            "portalVersionSource": {"url": "https://app.powerbi.com/otra", "pattern": "content='([0-9.]+)'", "cacheHours": 1},
        }, session=session)
        self.assertEqual((resolver.pageUrl, resolver.ttlSeconds), ("https://app.powerbi.com/otra", 3600))
        self.assertEqual(resolver.describe(), {"value": "14.1.2.3", "source": "app.powerbi.com"})

    def testInvalidVersionPatternFailsAtStartup(self):
        tempDir = Path(tempfile.mkdtemp())
        with self.assertRaises(ValueError):
            loadSettings(configWith(tempDir, lambda data: data["portalRecipe"].update(
                portalVersionSource={"pattern": "sin grupo"})))


if __name__ == "__main__":
    unittest.main()
