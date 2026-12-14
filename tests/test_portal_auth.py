"""Token propio para la receta del portal: configuración, composición, diagnóstico y mensajes."""
import base64
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pbixpublisher.config import loadSettings
from pbixpublisher.domain.errors import AuthenticationError, EmbedCodeError
from pbixpublisher.infrastructure.auth.portal_clients import (
    KNOWN_PORTAL_CLIENTS, defaultPortalCachePath, describePortalClient, resolvePortalClientId)
from pbixpublisher.infrastructure.http.authorized_http_client import ExternalApiError
from pbixpublisher.infrastructure.powerbi.portal_probe import (
    DEFAULT_PROBE_URL, describeToken, probePortal, probeRequestTemplate)
from pbixpublisher.main import Container, main

from test_portal_recipe import REPORT_INFO, buildService

ROOT = Path(__file__).resolve().parents[1]
MAIN_CLIENT = "cccccccc-3333-4333-8333-333333333333"
POWERBI_POWERSHELL = KNOWN_PORTAL_CLIENTS["powerbi-powershell"][0]
WORKSPACE = "bbbbbbbb-2222-4222-8222-222222222222"


def fakeJwt(**claims):
    encode = lambda data: base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")
    return f"{encode({'alg': 'none'})}.{encode(claims)}.firma"


def writeConfig(tempDir: Path, portalAuth=None, enabled=True) -> Path:
    data = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
    data["auth"]["clientId"] = MAIN_CLIENT
    data["api"]["authentication"]["mode"] = "none"  # estas pruebas no tratan la autenticación de entrada
    data["portalRecipe"]["enabled"] = enabled
    if portalAuth is None:
        data["portalRecipe"].pop("auth", None)
    else:
        data["portalRecipe"]["auth"] = portalAuth
    path = tempDir / "config.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


class PortalClientTests(unittest.TestCase):
    def testResolvesAliasesAndGuids(self):
        self.assertEqual(resolvePortalClientId("powerbi-powershell"), POWERBI_POWERSHELL)
        self.assertEqual(resolvePortalClientId(" Azure-CLI "), "04b07795-8ddb-461a-bbee-02f9e1bf7b46")
        self.assertEqual(resolvePortalClientId("EA0616BA-638B-4DF5-95B9-636659AE5121"), POWERBI_POWERSHELL)
        with self.assertRaises(ValueError):
            resolvePortalClientId("power bi")
        self.assertIn("MicrosoftPowerBIMgmt", describePortalClient(POWERBI_POWERSHELL))
        self.assertEqual(defaultPortalCachePath(Path("base"), POWERBI_POWERSHELL).name, "portal_session_powerbi-powershell.json")
        self.assertEqual(defaultPortalCachePath(Path("base"), "12345678-aaaa-bbbb-cccc-1234567890ab").name,
                         "portal_session_12345678.json")


class PortalAuthSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tempDir = Path(tempfile.mkdtemp())

    def testWithoutAuthUsesMainRegistration(self):
        for portalAuth in (None, {"clientId": ""}):
            settings = loadSettings(writeConfig(self.tempDir, portalAuth))
            self.assertIsNone(settings.portalAuth)

    def testAliasWithDefaultCachePerClient(self):
        settings = loadSettings(writeConfig(self.tempDir, {"clientId": "powerbi-powershell"}))
        self.assertEqual(settings.portalAuth.clientId, POWERBI_POWERSHELL)
        self.assertEqual(settings.portalAuth.tokenCachePath, self.tempDir / ".cache" / "portal_session_powerbi-powershell.json")

    def testCustomCachePathAndDefinitionKeptWhenDisabled(self):
        settings = loadSettings(writeConfig(self.tempDir, {"clientId": "azure-cli", "tokenCachePath": "x/portal.json"},
                                            enabled=False))
        self.assertEqual(settings.portalAuth.tokenCachePath, self.tempDir / "x" / "portal.json")
        self.assertIsNone(settings.portalRecipe, "desactivada: no se generan enlaces")
        self.assertIsNotNone(settings.portalRecipeDefinition, "el diagnóstico sí puede leerla")

    def testRejectsInvalidOrRedundantClient(self):
        with self.assertRaises(ValueError):
            loadSettings(writeConfig(self.tempDir, {"clientId": "no-existe"}))
        with self.assertRaises(ValueError):
            loadSettings(writeConfig(self.tempDir, {"clientId": MAIN_CLIENT}))


class FakeProvider:
    instances: list = []

    def __init__(self, tenantId, clientId, username, cachePath, scopes=None, loginCommand="login"):
        self.clientId, self.cachePath, self.loginCommand = clientId, Path(cachePath), loginCommand
        self.loggedIn = False
        FakeProvider.instances.append(self)

    def getAccessToken(self):
        if not self.loggedIn:
            raise AuthenticationError(f"No hay sesión válida. Ejecute el comando '{self.loginCommand}'.")
        return fakeJwt(aud="https://analysis.windows.net/powerbi/api", appid=self.clientId, scp="user_impersonation")

    def loginWithDeviceCode(self, output=print):
        output("Abra https://microsoft.com/devicelogin e ingrese el código ABC123.")
        self.loggedIn = True

    def withScopes(self, *scopes):
        return self


class ContainerTests(unittest.TestCase):
    def setUp(self):
        self.tempDir = Path(tempfile.mkdtemp())
        FakeProvider.instances = []
        patcher = mock.patch("pbixpublisher.infrastructure.auth.token_providers.DelegatedUserTokenProvider", FakeProvider)
        patcher.start()
        self.addCleanup(patcher.stop)

    def testPortalUsesItsOwnSessionAndTheRestKeepsTheMainOne(self):
        container = Container(loadSettings(writeConfig(self.tempDir, {"clientId": "powerbi-powershell"})))
        portal, principal = container.portalProvider(), container.delegatedProvider()
        self.assertIsNot(portal, principal)
        self.assertEqual((portal.clientId, portal.loginCommand), (POWERBI_POWERSHELL, "login --portal"))
        self.assertEqual(principal.clientId, MAIN_CLIENT)
        self.assertIs(container.embedService().httpClient.tokenProvider, portal)
        publisher = container.reportPublisher()
        self.assertIs(publisher.portalClient.tokenProvider, portal, "la importación desde SharePoint usa la sesión del portal")
        self.assertIs(publisher.apiClient.tokenProvider, principal, "la API oficial no cambia")

    def testWithoutPortalAuthTheRecipeKeepsTheMainSession(self):
        container = Container(loadSettings(writeConfig(self.tempDir)))
        self.assertIs(container.portalProvider(), container.delegatedProvider())
        self.assertIs(container.embedService().httpClient.tokenProvider, container.delegatedProvider())


class RejectingPortal:
    def request(self, method, url, **kwargs):
        raise ExternalApiError(method, url, 401, "", "req-401")


class PortalRejectionMessageTests(unittest.TestCase):
    def testUnauthorizedExplainsHowToConfigureTheClient(self):
        with self.assertRaises(EmbedCodeError) as context:
            buildService(RejectingPortal()).createPublicLink(REPORT_INFO)
        message = str(context.exception)
        for expected in ("HTTP 401", "req-401", "portalRecipe.auth.clientId", "login --portal", "portal-probe"):
            self.assertIn(expected, message)


class FakeHttpResponse:
    def __init__(self, status, payload=None, text=""):
        self.status_code, self.payload, self.text, self.headers = status, payload, text, {}

    def json(self):
        return self.payload


class FakeHtmlResponse:
    def __init__(self, html, status=200):
        self.html, self.status_code = html.encode(), status

    def iter_content(self, chunk_size=1):
        for start in range(0, len(self.html), 7):  # trozos pequeños: la marca puede quedar partida
            yield self.html[start:start + 7]

    def close(self):
        pass


class FakeSession:
    def __init__(self, response):
        self.response, self.calls = response, []

    def get(self, url, headers=None, timeout=None):
        self.calls.append((url, headers))
        return self.response


class ProbeTests(unittest.TestCase):
    token = fakeJwt(aud="https://analysis.windows.net/powerbi/api", appid=POWERBI_POWERSHELL,
                    app_displayname="Power BI PowerShell", scp="user_impersonation", upn="admin@contoso.com",
                    oid="no-se-muestra")

    def provider(self):
        return mock.Mock(getAccessToken=mock.Mock(return_value=self.token))

    def testAcceptedReportsCodesWithoutExposingTheToken(self):
        session = FakeSession(FakeHttpResponse(200, [{"objectId": "a", "disabled": False}, {"objectId": "b", "disabled": True}]))
        result = probePortal(self.provider(), WORKSPACE, "rep-1", session=session)
        self.assertTrue(result["accepted"])
        self.assertEqual((result["existingCodes"], result["activeCodes"]), (2, 1))
        self.assertEqual(result["token"]["appid"], POWERBI_POWERSHELL)
        self.assertNotIn("oid", result["token"])
        self.assertNotIn(self.token, json.dumps(result))
        url, headers = session.calls[0]
        self.assertEqual(url, DEFAULT_PROBE_URL.format(workspaceId=WORKSPACE, reportId="rep-1"))
        self.assertEqual(headers["X-PowerBI-HostEnv"], "Power BI Web App")
        self.assertEqual(headers["Authorization"], f"Bearer {self.token}")

    def testRejectedAndUnexpectedResponses(self):
        rejected = probePortal(self.provider(), WORKSPACE, "rep-1", session=FakeSession(FakeHttpResponse(401)))
        self.assertEqual((rejected["accepted"], rejected["status"]), (False, 401))
        self.assertIn("RECHAZA", rejected["conclusion"])
        odd = probePortal(self.provider(), WORKSPACE, "rep-1", session=FakeSession(FakeHttpResponse(500, text="falla")))
        self.assertFalse(odd["accepted"])
        self.assertIn("falla", odd["conclusion"])

    def testUsesReadOnlyStepOfTheConfiguredRecipe(self):
        recipe = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))["portalRecipe"]
        template, headers = probeRequestTemplate(recipe)
        self.assertTrue(template.endswith("/reports/{reportId}/interactive"))
        self.assertEqual(headers, {"X-PowerBI-HostEnv": "Power BI Web App"})
        self.assertEqual(probeRequestTemplate(None)[0], DEFAULT_PROBE_URL)
        self.assertEqual(describeToken("no-es-jwt"), {"error": "El token no es un JWT legible."})


class ProbeCommandTests(unittest.TestCase):
    def setUp(self):
        self.tempDir = Path(tempfile.mkdtemp())
        FakeProvider.instances = []
        for target, value in (
            ("pbixpublisher.infrastructure.auth.token_providers.DelegatedUserTokenProvider", FakeProvider),
            ("pbixpublisher.infrastructure.powerbi.portal_probe.requests",
             mock.Mock(get=mock.Mock(return_value=FakeHttpResponse(200, [])))),
            ("pbixpublisher.infrastructure.powerbi.portal_version.requests",
             mock.Mock(get=mock.Mock(return_value=FakeHtmlResponse("<script>powerbi.build = '13.0.29000.1';</script>")))),
        ):
            patcher = mock.patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def runCli(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exitCode = main(["--config", str(self.configPath), *args])
        return exitCode, output.getvalue()

    def testProbeLogsInWithTheCandidateAndReportsAcceptance(self):
        self.configPath = writeConfig(self.tempDir)
        exitCode, output = self.runCli("portal-probe", "--report-id", "rep-1", "--client-id", "azure-cli")
        self.assertEqual(exitCode, 0, output)
        provider = FakeProvider.instances[-1]
        self.assertEqual(provider.clientId, "04b07795-8ddb-461a-bbee-02f9e1bf7b46")
        self.assertEqual(provider.cachePath, self.tempDir / ".cache" / "portal_session_azure-cli.json")
        self.assertIn("devicelogin", output)
        self.assertIn('"accepted": true', output)
        self.assertIn('"value": "13.0.29000.1"', output)

    def testProbeRejectedReturnsExitCode4(self):
        self.configPath = writeConfig(self.tempDir, {"clientId": "powerbi-powershell"})
        with mock.patch("pbixpublisher.infrastructure.powerbi.portal_probe.requests",
                        mock.Mock(get=mock.Mock(return_value=FakeHttpResponse(401)))):
            exitCode, output = self.runCli("portal-probe", "--report-id", "rep-1")
        self.assertEqual(exitCode, 4)
        self.assertEqual(FakeProvider.instances[-1].loginCommand, "login --portal", "usa la sesión configurada")

    def testInvalidAliasAndPortalLoginWithoutConfiguration(self):
        self.configPath = writeConfig(self.tempDir)
        exitCode, _ = self.runCli("portal-probe", "--report-id", "rep-1", "--client-id", "otro")
        self.assertEqual(exitCode, 1)
        exitCode, _ = self.runCli("login", "--portal")
        self.assertEqual(exitCode, 1)


if __name__ == "__main__":
    unittest.main()
