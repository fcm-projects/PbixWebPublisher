"""Publicación por importación desde SharePoint (API interna del portal, como en "Importar > SharePoint")."""
from json import dumps
import unittest

from pbixpublisher.domain.errors import ImportFailedError, PolicyViolationError, SourceNotFoundError
from pbixpublisher.domain.models import PbixPackage
from pbixpublisher.domain.policies import PublicationPolicy
from pbixpublisher.infrastructure.http.authorized_http_client import ExternalApiError
from pbixpublisher.infrastructure.powerbi.sharepoint_import_publisher import (
    CLUSTER_DISCOVERY_URL, SharePointImportPublisher,
)

WORKSPACE = "bbbbbbbb-2222-4222-8222-222222222222"
CLUSTER = "https://wabi-south-central-us-e-primary-redirect.analysis.windows.net"
SITE = "https://contoso.sharepoint.com/sites/BI"
LIST_ID = "71717171-7171-4171-8171-717171717171"
AREA_FOLDER = "72727272-7272-4272-8272-727272727272"
REPORT_ID = "73737373-7373-4373-8373-737373737373"


def makePackage(**overrides):
    values = dict(fileName="Ventas.pbix", displayName="Ventas", sizeBytes=6_600_000, sourceUri=f"{SITE}/Ventas.pbix",
                  siteUrl=SITE, listId=LIST_ID, listItemId="11")
    values.update(overrides)
    return PbixPackage(**values)


class FakeResponse:
    def __init__(self, payload, text=None, contentType="application/json"):
        self.payload, self.text, self.status_code = payload, text, 200
        self.headers = {"Content-Type": contentType}

    def json(self):
        if self.text is not None:
            raise ValueError("no es JSON")
        return self.payload


class FakePortal:
    """Responde como el clúster en los HAR del portal."""

    def __init__(self, clusterUrl=CLUSTER, folderAppearsAfter=0, reportAppearsAfter=0, configureFails=False):
        self.answersXml = False
        self.calls = []
        self.clusterUrl = clusterUrl
        self.folderAppearsAfter = folderAppearsAfter
        self.reportAppearsAfter = reportAppearsAfter
        self.configureFails = configureFails

    def request(self, method, url, params=None, json=None, headers=None, timeoutSeconds=None):
        body = json
        self.calls.append((method, url, params, body, headers))
        if url == CLUSTER_DISCOVERY_URL:
            return FakeResponse({"FixedClusterUri": self.clusterUrl + "/", "TenantId": "t"})
        if url == f"{CLUSTER}/powerbi/metadata/groupmetadata/":
            if self.answersXml or "json" not in (headers or {}).get("Accept", ""):
                return FakeResponse(None, text="<GroupContainer xmlns=...>", contentType="application/xml")
            subfolders = [{"id": "85948", "objectId": AREA_FOLDER.upper(), "folderId": "2317776"}]
            if self.folderAppearsAfter > 0:
                self.folderAppearsAfter -= 1
                subfolders = []
            return FakeResponse({"subfolders": subfolders, "reports": [{"folderId": "2317776"}]})
        if url == f"{CLUSTER}/powerbi/providers/pbi/configureWithUrl":
            if self.configureFails:
                raise ExternalApiError("POST", url, 400, "{}", "r-1")
            # El portal devuelve el objeto serializado dentro de una cadena JSON.
            return FakeResponse(dumps({"FolderObjectId": WORKSPACE, "DSID": "DS-EID",
                                                          "PackageVersion": "v2", "Principal": {"user": 1}}))
        if url == f"{CLUSTER}/powerbi/content/providers/7/configuration/":
            return FakeResponse({"id": 2235821, "ObjectId": "pkg-guid", "folderId": 2317776})
        if url == f"{CLUSTER}/powerbi/metadata/packages/2235821":
            if self.reportAppearsAfter > 0:
                self.reportAppearsAfter -= 1
                return FakeResponse({"reports": []})
            return FakeResponse({"reports": [{"id": "1929914", "objectId": REPORT_ID.upper()}]})
        raise AssertionError(f"Llamada inesperada: {method} {url}")

    def find(self, suffix):
        return [call for call in self.calls if call[1].endswith(suffix)]


class FakeApi:
    def __init__(self, missing=False):
        self.calls = []
        self.missing = missing

    def request(self, method, url, params=None, json=None, headers=None, timeoutSeconds=None):
        self.calls.append((method, url))
        if self.missing:
            raise ExternalApiError(method, url, 404, "{}", "r-2")
        return FakeResponse({"id": REPORT_ID, "datasetId": "ds-1", "name": "Ventas", "webUrl": "https://app/rep"})


def build(**portalOptions):
    portal, api = FakePortal(**portalOptions), FakeApi()
    return SharePointImportPublisher(portal, api, pollIntervalSeconds=0, timeoutSeconds=5, sleep=lambda s: None), portal, api


class SharePointImportPublisherTests(unittest.TestCase):
    def testImportsFromSharePointIntoTheAreaFolder(self):
        publisher, portal, api = build()
        report = publisher.publish(makePackage(), WORKSPACE, folderId=AREA_FOLDER)

        configure = portal.find("/configureWithUrl")[0]
        self.assertEqual(configure[0], "POST")
        params = configure[2]
        self.assertEqual((params["providerUrl"], params["listId"], params["documentId"]), (SITE, LIST_ID, "11"))
        self.assertEqual((params["storageProvider"], params["scenario"], params["folderObjectId"]), (3, "View", WORKSPACE))
        self.assertEqual(params["resourceId"], "https://contoso.sharepoint.com")

        register = portal.find("/content/providers/7/configuration/")[0]
        self.assertEqual(register[0], "PUT")
        self.assertEqual((register[2]["folderId"], register[2]["subfolderId"], register[2]["sourceType"]),
                         ("2317776", "85948", "Odsp"))
        body = register[3]["dataAccessInfo"]
        self.assertEqual(body["DSID"], "DS-EID", "reenvía tal cual la respuesta de configureWithUrl")
        self.assertEqual((body["isImportOperation"], body["ContentProviderIdOverride"]), (True, 7))

        self.assertEqual((report.reportId, report.datasetId, report.folderId), (REPORT_ID, "ds-1", AREA_FOLDER))
        self.assertEqual(api.calls, [("GET", f"/groups/{WORKSPACE}/reports/{REPORT_ID}")])

    def testPortalHeadersAreSentOnEveryInternalCall(self):
        publisher, portal, _ = build()
        publisher.publish(makePackage(), WORKSPACE, folderId=AREA_FOLDER)
        self.assertTrue(all(call[4]["X-PowerBI-HostEnv"] == "Power BI Web App" for call in portal.calls))
        self.assertTrue(all("application/json" in call[4]["Accept"] for call in portal.calls),
                        "sin Accept el clúster responde en XML (servidor, 14/12/2026)")

    def testUnexpectedFormatNamesTheStepAndWhatPowerBiReturned(self):
        publisher, portal, _ = build()
        portal.answersXml = True
        with self.assertRaises(ImportFailedError) as context:
            publisher.publish(makePackage(), WORKSPACE, folderId=AREA_FOLDER)
        message = str(context.exception)
        self.assertIn("carpetas del área de trabajo", message)
        self.assertIn("application/xml", message)
        self.assertIn("<GroupContainer", message)

    def testClusterIsDiscoveredOnce(self):
        publisher, portal, _ = build()
        publisher.publish(makePackage(), WORKSPACE, folderId=AREA_FOLDER)
        publisher.publish(makePackage(), WORKSPACE, folderId=AREA_FOLDER)
        self.assertEqual(len(portal.find("GetOrInsertClusterUrisByTenantLocation")), 1)

    def testRejectsClusterOutsideMicrosoft(self):
        publisher, _, _ = build(clusterUrl="https://evil.example.com")
        with self.assertRaises(ImportFailedError):
            publisher.publish(makePackage(), WORKSPACE, folderId=AREA_FOLDER)

    def testWaitsForANewFolderAndForTheReport(self):
        publisher, portal, _ = build(folderAppearsAfter=2, reportAppearsAfter=2)
        report = publisher.publish(makePackage(), WORKSPACE, folderId=AREA_FOLDER)
        self.assertEqual(len(portal.find("/groupmetadata/")), 3)
        self.assertEqual(len(portal.find("/packages/2235821")), 3)
        self.assertEqual(report.reportId, REPORT_ID)

    def testRootPublicationOmitsSubfolder(self):
        publisher, portal, _ = build()
        publisher.publish(makePackage(), WORKSPACE)
        self.assertNotIn("subfolderId", portal.find("/configuration/")[0][2])

    def testIncompleteSharePointReferenceIsRejectedBeforeCallingPowerBi(self):
        publisher, portal, _ = build()
        with self.assertRaises(ImportFailedError):
            publisher.publish(makePackage(listId=None), WORKSPACE, folderId=AREA_FOLDER)
        self.assertEqual(portal.calls, [])

    def testPowerBiRejectionIsReported(self):
        publisher, portal, _ = build(configureFails=True)
        with self.assertRaises(ExternalApiError):
            publisher.publish(makePackage(), WORKSPACE, folderId=AREA_FOLDER)
        self.assertEqual(portal.find("/configuration/"), [], "sin importación no se registra nada")

    def testGetReportOfDeletedReport(self):
        publisher = SharePointImportPublisher(FakePortal(), FakeApi(missing=True))
        with self.assertRaises(SourceNotFoundError):
            publisher.getReport(WORKSPACE, REPORT_ID)


class SizeLimitTests(unittest.TestCase):
    def testFilesOverOneGigabyteAreAllowedUpToTheConfiguredLimit(self):
        policy = PublicationPolicy(maxSizeBytes=10 * 1024 ** 3)
        policy.ensureFileAllowed("Panel.pbix", int(1.75 * 1024 ** 3))  # 1,75 GB, como Panel Smart-2026
        with self.assertRaises(PolicyViolationError):
            policy.ensureFileAllowed("Panel.pbix", 10 * 1024 ** 3)


if __name__ == "__main__":
    unittest.main()
