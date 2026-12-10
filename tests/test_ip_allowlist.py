"""Filtro de IP de origen (api.allowedClientIps): segunda capa detrás del Firewall de Windows."""
import base64
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from pbixpublisher.api.app import ApiServices, createApp
from ipaddress import ip_address

from pbixpublisher.api.ip_allowlist import (IpAllowlist, LocalAddresses, ReloadingIpAllowlist, parseAllowedNetworks,
                                            resolveOwnAddresses)
from pbixpublisher.api.security import BasicAuthenticator, hashPassword
from pbixpublisher.config import loadSettings
from pbixpublisher.main import Container

from fakes import makeSource
from test_jobs import buildSystem

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "Contraseña-de-prueba-2026"
FAST_HASH = hashPassword(PASSWORD, iterations=1000)
AUTH = {"authorization": "Basic " + base64.b64encode(f"conector:{PASSWORD}".encode()).decode()}


def allowlist(*entries):
    return IpAllowlist(parseAllowedNetworks(list(entries)))


class AllowlistRulesTests(unittest.TestCase):
    def testEmptyListMeansNoRestriction(self):
        self.assertFalse(allowlist().enabled)
        self.assertTrue(allowlist().isAllowed("200.1.2.3"))
        self.assertEqual(parseAllowedNetworks(None), ())

    def testSingleIpsRangesAndIpv6(self):
        rules = allowlist("10.10.1.25", "10.10.2.0/24", "fd00::/64")
        for allowed in ("10.10.1.25", "10.10.2.7", "10.10.2.254", "fd00::12", "::ffff:10.10.1.25"):
            self.assertTrue(rules.isAllowed(allowed), allowed)
        for denied in ("10.10.1.26", "10.10.3.1", "192.168.1.10", "fd01::1", "", None, "testclient"):
            self.assertFalse(rules.isAllowed(denied), denied)

    def testLoopbackIsAlwaysAllowedForTheGateway(self):
        rules = allowlist("10.10.1.25")
        for loopback in ("127.0.0.1", "127.0.0.2", "::1", "::ffff:127.0.0.1"):
            self.assertTrue(rules.isAllowed(loopback), loopback)

    def testInvalidEntriesFailWithAClearMessage(self):
        for invalid in (["10.10.1.300"], ["servidor-ti"], "10.10.1.25"):
            with self.assertRaises(ValueError) as context:
                parseAllowedNetworks(invalid)
            self.assertIn("allowedClientIps", str(context.exception))


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class SequenceResolver:
    """Devuelve las IP del servidor configuradas y cuenta cuántas veces se consultaron."""

    def __init__(self, *addresses):
        self.current = [ip_address(a) for a in addresses]
        self.calls = 0
        self.error = None

    def __call__(self):
        self.calls += 1
        if self.error:
            raise self.error
        return list(self.current)


class OwnServerAddressTests(unittest.TestCase):
    """La puerta de enlace puede llamar por el nombre del servidor: llega con la IP propia, no con 127.0.0.1."""

    def setUp(self):
        self.clock = FakeClock()
        self.resolver = SequenceResolver("192.168.10.63")
        self.local = LocalAddresses(self.resolver, clock=self.clock)
        self.rules = IpAllowlist(parseAllowedNetworks(["192.168.10.123", "192.168.20.0/24"]), self.local)

    def testOwnAddressIsAllowedWithoutListingIt(self):
        self.assertTrue(self.rules.isAllowed("192.168.10.63"))
        self.assertTrue(self.rules.isAllowed("::ffff:192.168.10.63"))
        self.assertTrue(self.rules.isAllowed("192.168.20.13"))
        self.assertFalse(self.rules.isAllowed("192.168.10.64"))
        self.assertIn("propio servidor", self.rules.describe())

    def testFollowsAnAddressChangeImmediately(self):
        self.resolver.current = [ip_address("192.168.10.80")]   # DHCP entregó otra IP
        self.clock.now += LocalAddressesRetry
        self.assertTrue(self.rules.isAllowed("192.168.10.80"))
        self.assertFalse(self.rules.isAllowed("192.168.10.63"))

    def testUnknownAddressesDoNotResolveOnEveryRequest(self):
        calls = self.resolver.calls
        for _ in range(50):
            self.assertFalse(self.rules.isAllowed("192.168.1.10"))
        self.assertEqual(self.resolver.calls, calls)   # dentro de los 5 s no vuelve a consultar
        self.clock.now += LocalAddressesRetry
        self.assertFalse(self.rules.isAllowed("192.168.1.10"))
        self.assertEqual(self.resolver.calls, calls + 1)

    def testPeriodicRefreshDropsOldAddress(self):
        self.resolver.current = [ip_address("192.168.10.80")]
        self.clock.now += 61
        self.assertFalse(self.rules.isAllowed("192.168.10.63"))

    def testResolverErrorKeepsLastKnownAddresses(self):
        self.resolver.error = OSError("sin red")
        self.clock.now += 61
        with self.assertLogs(level="ERROR"):
            self.assertTrue(self.rules.isAllowed("192.168.10.63"))

    def testEmptyListStillMeansNoRestriction(self):
        self.assertTrue(IpAllowlist((), self.local).isAllowed("200.1.2.3"))

    def testRealResolverReturnsNonLoopbackAddresses(self):
        for address in resolveOwnAddresses():
            self.assertFalse(address.is_loopback)


LocalAddressesRetry = 6


class MiddlewareTests(unittest.TestCase):
    def setUp(self):
        submit, store, dispatcher, _, _ = buildSystem({7: makeSource("item-7", "Ventas.pbix")})
        self.addCleanup(dispatcher.shutdown)
        self.rules = allowlist("10.10.1.25", "10.10.2.0/24")
        services = ApiServices(submit, store, dispatcher, BasicAuthenticator({"conector": FAST_HASH}), "1.0.0",
                               clientAllowlist=lambda: self.rules)
        self.app = createApp(services)

    def client(self, ip):
        return TestClient(self.app, client=(ip, 50000))

    def testAllowedIpsReachTheApiAndOthersGet403BeforeAuthentication(self):
        self.assertEqual(self.client("10.10.1.25").get("/api/v1/health").status_code, 200)
        self.assertEqual(self.client("10.10.2.40").post(
            "/api/v1/publications", json={"file": {"listItemId": 7}}, headers=AUTH).status_code, 202)
        self.assertEqual(self.client("127.0.0.1").get("/api/v1/health").status_code, 200, "puerta de enlace")
        with self.assertLogs("pbixpublisher.api", "WARNING") as logs:
            denied = self.client("192.168.5.9").get("/api/v1/publications", headers=AUTH)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json()["error"]["code"], "IpNotAllowed")
        self.assertNotIn("WWW-Authenticate", denied.headers, "no llega a la autenticación")
        self.assertIn("192.168.5.9", logs.output[0])
        self.assertEqual(self.client("192.168.5.9").get("/docs").status_code, 403)

    def testRejectionsAreLoggedOncePerMinutePerIp(self):
        client = self.client("192.168.5.9")
        with self.assertLogs("pbixpublisher.api", "WARNING") as logs:
            for _ in range(5):
                client.get("/api/v1/health")
            self.client("192.168.5.10").get("/api/v1/health")
        self.assertEqual(len(logs.output), 2)

    def testForwardedHeadersCannotSpoofTheSourceIp(self):
        denied = self.client("192.168.5.9").get("/api/v1/health", headers={"X-Forwarded-For": "10.10.1.25"})
        self.assertEqual(denied.status_code, 403)


class ReloadTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "config.json"
        self.write({"api": {"allowedClientIps": ["10.10.1.25"]}})
        self.now = [0.0]
        self.provider = ReloadingIpAllowlist(self.path, parseAllowedNetworks(["10.10.1.25"]),
                                             checkSeconds=2, clock=lambda: self.now[0])

    def write(self, data):
        raw = data if isinstance(data, str) else json.dumps(data)
        self.path.write_text(raw, encoding="utf-8")
        stamp = time.time_ns() + getattr(self, "bump", 0)
        self.bump = getattr(self, "bump", 0) + 1_000_000_000
        os.utime(self.path, ns=(stamp, stamp))

    def testChangesApplyWithoutRestart(self):
        self.assertTrue(self.provider().isAllowed("10.10.1.25"))
        self.write({"api": {"allowedClientIps": ["10.10.1.25", "10.10.1.40"]}})
        self.now[0] = 1
        self.assertFalse(self.provider().isAllowed("10.10.1.40"), "aún no pasan los 2 segundos")
        self.now[0] = 3
        with self.assertLogs("pbixpublisher.api.ip_allowlist", "WARNING"):
            self.assertTrue(self.provider().isAllowed("10.10.1.40"))
        self.write({"api": {"allowedClientIps": ["10.10.1.40"]}})
        self.now[0] = 6
        with self.assertLogs("pbixpublisher.api.ip_allowlist", "WARNING"):
            self.assertFalse(self.provider().isAllowed("10.10.1.25"), "baja inmediata")

    def testChangeWithSameDateAndSizeIsDetected(self):
        # En Windows dos guardados seguidos pueden compartir fecha; aquí además el tamaño es idéntico.
        self.assertTrue(self.provider().isAllowed("10.10.1.25"))
        stamp = self.path.stat().st_mtime_ns
        self.path.write_text(json.dumps({"api": {"allowedClientIps": ["10.10.1.40"]}}), encoding="utf-8")
        os.utime(self.path, ns=(stamp, stamp))
        self.now[0] = 3
        with self.assertLogs("pbixpublisher.api.ip_allowlist", "WARNING"):
            self.assertFalse(self.provider().isAllowed("10.10.1.25"))
        self.assertTrue(self.provider().isAllowed("10.10.1.40"))

    def testAnInvalidEditKeepsTheLastValidList(self):
        self.write('{"api": {"allowedClientIps": ["10.10.1.25", ')   # guardado a medio editar
        self.now[0] = 3
        with self.assertLogs("pbixpublisher.api.ip_allowlist", "ERROR"):
            rules = self.provider()
        self.assertTrue(rules.isAllowed("10.10.1.25"))
        self.assertFalse(rules.isAllowed("192.168.5.9"))
        self.write({"api": {"allowedClientIps": ["10.10.1.300"]}})
        self.now[0] = 6
        with self.assertLogs("pbixpublisher.api.ip_allowlist", "ERROR"):
            self.assertFalse(self.provider().isAllowed("192.168.5.9"))


class ConfigurationTests(unittest.TestCase):
    def configPath(self, mode="none", **api):
        data = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        data["auth"]["clientId"] = "cccccccc-3333-4333-8333-333333333333"
        data["api"]["authentication"]["mode"] = mode
        data["api"].update(api)
        path = Path(tempfile.mkdtemp()) / "config.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def testExampleHasTheKeyEmptyAndInvalidEntriesStopTheStartup(self):
        settings = loadSettings(self.configPath())
        self.assertEqual(settings.api.allowedClientIps, ())
        self.assertTrue(Container(settings).clientAllowlist()().isAllowed("200.1.2.3"))
        with self.assertRaises(ValueError) as context:
            loadSettings(self.configPath(allowedClientIps=["10.10.1.25", "10.10.1.999"]))
        self.assertIn("10.10.1.999", str(context.exception))

    def testContainerFiltersAndWarnsWhenListeningOnTheNetworkWithoutAList(self):
        settings = loadSettings(self.configPath(allowedClientIps=["10.10.1.0/24"]))
        rules = Container(settings).clientAllowlist()()
        self.assertTrue(rules.isAllowed("10.10.1.9"))
        self.assertFalse(rules.isAllowed("10.10.9.9"))
        with self.assertLogs("pbixpublisher", "WARNING") as logs:
            Container(loadSettings(self.configPath(mode="basic", host="0.0.0.0"))).clientAllowlist()
        self.assertIn("sin filtro de IP", logs.output[0])

    def testServeUsesTheRealConnectionIp(self):
        from pbixpublisher.main import main

        path = self.configPath()
        data = json.loads(path.read_text(encoding="utf-8"))
        data["jobs"].update(databasePath=str(path.parent / "jobs.db"), workDir=str(path.parent / "work"),
                            lockFile=str(path.parent / "api.lock"))
        path.write_text(json.dumps(data), encoding="utf-8")
        # Sin red: el cliente de MSAL consultaría al inquilino de Entra ID al crearse.
        with mock.patch("uvicorn.run") as run, mock.patch("msal.PublicClientApplication"):
            self.assertEqual(main(["--config", str(path), "serve"]), 0)
        self.assertIs(run.call_args.kwargs["proxy_headers"], False)


if __name__ == "__main__":
    unittest.main()
