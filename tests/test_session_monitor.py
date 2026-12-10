"""Monitoreo de sesiones: verificación silenciosa, caché, estado del servicio y composición."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from pbixpublisher.api.app import ApiServices, createApp
from pbixpublisher.api.security import NoAuthenticator
from pbixpublisher.config import loadSettings
from pbixpublisher.domain.errors import AuthenticationError
from pbixpublisher.infrastructure.auth.session_monitor import SessionCheck, SessionMonitor, overallStatus
from pbixpublisher.main import Container

from test_jobs import buildSystem
from fakes import makeSource
from test_portal_auth import FakeProvider, writeConfig


class CountingProvider:
    def __init__(self, failure=None):
        self.failure, self.calls = failure, 0

    def getAccessToken(self):
        self.calls += 1
        if self.failure:
            raise self.failure
        return "token"


class SessionMonitorTests(unittest.TestCase):
    def testReportsEachSessionWithTheCommandToRun(self):
        monitor = SessionMonitor([
            SessionCheck("principal", "Publicación", CountingProvider(), "login"),
            SessionCheck("portal", "Enlaces", CountingProvider(AuthenticationError("sin sesión")), "login --portal"),
            SessionCheck("otra", "Red", CountingProvider(ConnectionError("sin red")), "login"),
        ])
        principal, portal, other = monitor.status()
        self.assertEqual((principal["status"], principal["message"]), ("ok", None))
        self.assertEqual(portal["status"], "expired")
        self.assertIn("'login --portal'", portal["message"])
        self.assertEqual(other["status"], "error")
        self.assertIn("ConnectionError", other["message"])
        self.assertEqual(overallStatus([principal]), "ok")
        self.assertEqual(overallStatus([principal, portal]), "degraded")

    def testCachesTheResultForAShortTime(self):
        now = [0.0]
        provider = CountingProvider()
        monitor = SessionMonitor([SessionCheck("principal", "x", provider, "login")], cacheSeconds=60, clock=lambda: now[0])
        monitor.status()
        now[0] = 30
        monitor.status()
        self.assertEqual(provider.calls, 1)
        now[0] = 61
        monitor.status()
        self.assertEqual(provider.calls, 2)

    def testServicePrincipalFailureExplainsTheCredential(self):
        check = SessionCheck("principal", "x", CountingProvider(AuthenticationError("secreto vencido")), None)
        self.assertIn("secreto vencido", SessionMonitor([check]).status()[0]["message"])


class HealthEndpointTests(unittest.TestCase):
    def buildClient(self, monitor):
        submit, store, dispatcher, _, _ = buildSystem({7: makeSource("item-7", "Ventas.pbix")})
        self.addCleanup(dispatcher.shutdown)
        services = ApiServices(submit, store, dispatcher, NoAuthenticator(), "1.0.0", sessionMonitor=monitor)
        return TestClient(createApp(services))

    def testDegradedWhenASessionExpired(self):
        monitor = SessionMonitor([
            SessionCheck("principal", "Publicación", CountingProvider(), "login"),
            SessionCheck("portal", "Enlaces", CountingProvider(AuthenticationError("x")), "login --portal"),
        ])
        body = self.buildClient(monitor).get("/api/v1/health").json()
        self.assertEqual(body["status"], "degraded")
        self.assertEqual([(s["name"], s["status"], s["loginCommand"]) for s in body["sessions"]],
                         [("principal", "ok", "login"), ("portal", "expired", "login --portal")])
        self.assertNotIn("@", json.dumps(body), "no expone cuentas en un endpoint sin autenticación")

    def testOkWithoutMonitor(self):
        body = self.buildClient(None).get("/api/v1/health").json()
        self.assertEqual((body["status"], body["sessions"]), ("ok", []))


class ContainerSessionTests(unittest.TestCase):
    def setUp(self):
        self.tempDir = Path(tempfile.mkdtemp())
        patcher = mock.patch("pbixpublisher.infrastructure.auth.token_providers.DelegatedUserTokenProvider", FakeProvider)
        patcher.start()
        self.addCleanup(patcher.stop)

    def monitorFor(self, portalAuth=None, enabled=True, linksEnabled=True):
        configPath = writeConfig(self.tempDir, portalAuth, enabled)
        data = json.loads(configPath.read_text(encoding="utf-8"))
        data["policy"]["publicLinksEnabled"] = linksEnabled
        configPath.write_text(json.dumps(data), encoding="utf-8")
        return Container(loadSettings(configPath)).sessionMonitor()

    def testPrincipalOnlyWhenThePortalSharesTheSession(self):
        self.assertEqual([c.name for c in self.monitorFor().checks], ["principal"])

    def testPortalSessionIsCheckedWhenSeparateAndInUse(self):
        checks = self.monitorFor({"clientId": "powerbi-powershell"}).checks
        self.assertEqual([(c.name, c.loginCommand) for c in checks], [("principal", "login"), ("portal", "login --portal")])

    def testPortalSessionIgnoredWhileLinksAreDisabled(self):
        for kwargs in ({"linksEnabled": False}, {"enabled": False}):
            checks = self.monitorFor({"clientId": "powerbi-powershell"}, **kwargs).checks
            self.assertEqual([c.name for c in checks], ["principal"], kwargs)


if __name__ == "__main__":
    unittest.main()
