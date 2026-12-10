"""Portal de documentación web (/docs): páginas, recursos locales, seguridad y contrato publicado."""
import re
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from fakes import makeSource
from test_jobs import buildSystem
from pbixpublisher.api.app import ApiServices, createApp
from pbixpublisher.api.docs_portal import ASSETS_DIR, buildSiteProfile
from pbixpublisher.api.ip_allowlist import IpAllowlist, parseAllowedNetworks
from pbixpublisher.api.security import BasicAuthenticator, hashPassword

PAGES = ("/docs", "/docs/referencia", "/docs/consola")


REQUIREMENTS = Path(__file__).resolve().parents[1] / "requirements.txt"


def buildClient(enableDocs=True, allowlist=None, docsProfile=None):
    submit, store, dispatcher, _, _ = buildSystem({7: makeSource("item-7", "Ventas.pbix")})
    services = ApiServices(submit, store, dispatcher, BasicAuthenticator({"conector": hashPassword("x", iterations=1000)}),
                           "1.0.0", clientAllowlist=allowlist)
    return TestClient(createApp(services, enableDocs=enableDocs, docsProfile=docsProfile)), dispatcher


class DocsPortalTests(unittest.TestCase):
    def setUp(self):
        self.client, dispatcher = buildClient()
        self.addCleanup(dispatcher.shutdown)

    def testPagesAreServedWithoutCredentialsAndWithSecurityHeaders(self):
        for page in PAGES:
            response = self.client.get(page)
            self.assertEqual(response.status_code, 200, page)
            self.assertIn("text/html", response.headers["content-type"])
            self.assertIn("default-src 'self'", response.headers["content-security-policy"])
            self.assertEqual(response.headers["x-content-type-options"], "nosniff")

    def testRootAndTrailingSlashRedirectToThePortal(self):
        root = self.client.get("/", follow_redirects=False)
        self.assertEqual((root.status_code, root.headers["location"]), (307, "/docs"))
        slash = self.client.get("/docs/referencia/", follow_redirects=False)
        self.assertEqual((slash.status_code, slash.headers["location"]), (308, "/docs/referencia"))

    def testEveryLocalResourceReferencedByThePagesExists(self):
        for page in PAGES:
            html = self.client.get(page).text
            for resource in re.findall(r'(?:src|href)="(/docs/assets/[^"]+)"', html):
                self.assertEqual(self.client.get(resource).status_code, 200, f"{page}: {resource}")

    def testPagesDoNotLoadAnythingFromTheInternet(self):
        for path in ASSETS_DIR.glob("*.*"):
            if path.suffix not in (".html", ".css", ".js"):
                continue
            text = path.read_text(encoding="utf-8")
            external = re.findall(r'(?:src|href)\s*=\s*["\']https?://', text) + re.findall(r'url\(\s*["\']?https?://', text)
            self.assertEqual(external, [], path.name)

    def testQueryParametersCannotChangeTheServedFile(self):
        normal = self.client.get("/docs").text
        self.assertEqual(self.client.get("/docs?fileName=../../config.json").text, normal)
        self.assertNotEqual(self.client.get("/docs/assets/../../app.py").status_code, 200)

    def testOpenApiPublishesTheBasicSchemeAndHealthStaysPublic(self):
        spec = self.client.get("/openapi.json").json()
        self.assertEqual(spec["components"]["securitySchemes"]["basicAuth"], {
            "type": "http", "scheme": "basic", "description": "Usuario y contraseña del conector (ficha de credenciales de TI)."})
        self.assertEqual(spec["paths"]["/api/v1/health"]["get"]["security"], [])
        operations = [op for path in spec["paths"].values() for op in path.values()]
        self.assertEqual(len(operations), 7)
        for operation in operations:
            self.assertTrue(operation.get("description"), operation["operationId"])
            if operation["operationId"] != "GetHealth":
                self.assertEqual(operation["security"], [{"basicAuth": []}])
                self.assertTrue({"401", "403", "500"} <= set(operation["responses"]), operation["operationId"])
        self.assertNotIn("/docs", spec["paths"])

    def testVendoredViewersAndLicensesArePresent(self):
        for relative in ("vendor/redoc/redoc.standalone.js", "vendor/redoc/LICENSE", "vendor/swagger-ui/swagger-ui-bundle.js",
                         "vendor/swagger-ui/swagger-ui.css", "vendor/swagger-ui/LICENSE", "vendor/VERSIONES.txt",
                         "fonts/Montserrat-Variable-latin.woff2", "fonts/Montserrat-OFL.txt"):
            self.assertTrue((ASSETS_DIR / relative).is_file(), relative)

    def testStylesheetResourcesExist(self):
        css = (ASSETS_DIR / "portal.css").read_text(encoding="utf-8")
        for resource in re.findall(r'url\("(/docs/assets/[^"]+)"\)', css):
            self.assertEqual(self.client.get(resource).status_code, 200, resource)

    def testArchitectureDiagramHasOrderedStepsWithDetails(self):
        html = self.client.get("/docs").text
        steps = re.findall(r'<div class="arch-node" data-step="(\d+)">', html)
        self.assertEqual(steps, [str(n) for n in range(1, 10)])
        self.assertEqual(html.count('<div class="node-detail" hidden>'), 9)
        for step in re.findall(r'class="goto" data-goto="(\d+)"', html):
            self.assertIn(step, steps)

    def testViewersLoadSpanishLabelsAndReferenceNavigationIsNotSmoothScrolled(self):
        reference, console = self.client.get("/docs/referencia").text, self.client.get("/docs/consola").text
        for html in (reference, console):
            self.assertIn('src="/docs/assets/i18n.js"', html)
        self.assertIn('class="no-smooth-scroll"', reference)
        css = (ASSETS_DIR / "portal.css").read_text(encoding="utf-8")
        self.assertRegex(css, r"html\.no-smooth-scroll \{ scroll-behavior: auto; scroll-padding-top: 0; \}")

    def testStackTableMatchesPinnedRequirements(self):
        pinned = dict(re.findall(r"^([A-Za-z0-9_.-]+)==([^\s#]+)", REQUIREMENTS.read_text(encoding="utf-8"), re.MULTILINE))
        listed = re.findall(r'<td data-package="([^"]+)">([^<]+)</td>', self.client.get("/docs").text)
        self.assertGreaterEqual(len(listed), 8)
        for package, version in listed:
            self.assertEqual(pinned.get(package), version, package)

    def testPagesCarryNoInstallationSpecificNames(self):
        """Los nombres de esta instalación llegan por /docs/site.json; las páginas sirven para cualquier despliegue."""
        for page in PAGES:
            html = self.client.get(page).text
            self.assertEqual(re.findall(r"[\w.-]+@[\w-]+\.[\w.]+", html), [], page)
            hosts = set(re.findall(r"\b[\w-]+(?:\.[\w-]+)+\.local\b", html, re.IGNORECASE))
            self.assertEqual(hosts, set(), page)
        self.assertEqual(self.client.get("/docs/site.json").json(), {})


class SiteProfileTests(unittest.TestCase):
    def testProfileOnlyCarriesTheLibraryName(self):
        self.assertEqual(buildSiteProfile("Informes"), {"libraryName": "Informes"})
        self.assertEqual(buildSiteProfile(None), {})

    def testPortalServesTheProfileWithoutCredentials(self):
        client, dispatcher = buildClient(docsProfile={"libraryName": "Informes"})
        self.addCleanup(dispatcher.shutdown)
        response = client.get("/docs/site.json")
        self.assertEqual((response.status_code, response.json()), (200, {"libraryName": "Informes"}))
        self.assertEqual(response.headers["cache-control"], "no-cache")


class DocsPortalSwitchTests(unittest.TestCase):
    def testDisabledDocsHideEverything(self):
        client, dispatcher = buildClient(enableDocs=False)
        self.addCleanup(dispatcher.shutdown)
        for path in ("/", "/docs", "/docs/referencia", "/docs/consola", "/docs/assets/portal.css", "/docs/site.json", "/openapi.json"):
            self.assertEqual(client.get(path).status_code, 404, path)
        self.assertEqual(client.get("/api/v1/health").status_code, 200)

    def testIpFilterAlsoProtectsThePortal(self):
        rules = IpAllowlist(parseAllowedNetworks(["192.168.10.123"]))
        client, dispatcher = buildClient(allowlist=lambda: rules)
        self.addCleanup(dispatcher.shutdown)
        response = client.get("/docs")
        self.assertEqual((response.status_code, response.json()["error"]["code"]), (403, "IpNotAllowed"))


if __name__ == "__main__":
    unittest.main()
