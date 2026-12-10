import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from fakes import WORKSPACE, makeSource
from pbixpublisher.domain.errors import ConfigurationError, InvalidRequestError, SourceNotFoundError
from pbixpublisher.domain.models import FileReference, JobStatus, PublicationJob, PublicationRequest, PublicEmbedLink, PublishedReport
from pbixpublisher.infrastructure.http.authorized_http_client import ExternalApiError
from pbixpublisher.infrastructure.sharepoint.columns import LibraryColumns
from pbixpublisher.infrastructure.sharepoint.file_repository import SharePointFileRepository, areaFolderFromParentPath
from pbixpublisher.infrastructure.sharepoint.list_embed_registry import SharePointListEmbedRegistry
from pbixpublisher.infrastructure.sharepoint.publication_history import SharePointPublicationHistory
from pbixpublisher.infrastructure.sharepoint.sharepoint_site import SharePointSite
from pbixpublisher.infrastructure.sharepoint.write_back_observer import SharePointWriteBackObserver

NOW = datetime(2026, 12, 2, 22, 0, tzinfo=timezone.utc)
SITE = "https://contoso.sharepoint.com/sites/PowerBI"
DRIVE_ITEM = {"id": "item-9", "name": "Ventas.pbix", "size": 2048, "cTag": "ctag-1", "webUrl": "https://x/Ventas.pbix",
              "file": {}, "parentReference": {"driveId": "drive-1", "path": "/drives/drive-1/root:/Comercial"},
              "listItem": {"id": "7", "fields": {"id": "7", "Title": "Ventas", "PublishedReportId": "REP-1"}}}


class FakeResponse:
    def __init__(self, payload=None, content=b""):
        self.payload, self.content = payload or {}, content

    def json(self):
        return self.payload

    def iter_content(self, chunk_size=1):
        for start in range(0, len(self.content), 4):
            yield self.content[start:start + 4]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeGraphClient:
    def __init__(self):
        self.calls, self.registryItems = [], []

    def request(self, method, url, params=None, json=None, files=None, headers=None,
                bodyFactory=None, stream=False, timeoutSeconds=None):
        self.calls.append((method, url, params, json, headers))
        if url == "/sites/contoso.sharepoint.com:/sites/PowerBI":
            return FakeResponse({"id": "site-1"})
        if url == "/sites/site-1/drives":
            return FakeResponse({"value": [{"id": "drive-1", "name": "Reportes PBIX", "webUrl": "https://x/Reportes%20PBIX"}]})
        if url == "/sites/site-1/lists":
            return FakeResponse({"value": [{"id": "list-lib", "displayName": "Reportes PBIX"},
                                           {"id": "list-links", "displayName": "Enlaces Publicos"},
                                           {"id": "list-history", "displayName": "Historial"}]})
        if url == "/sites/site-1/lists/list-lib/items/7/fields":
            return FakeResponse({"Title": WORKSPACE, "ChangeSummary": "x"})
        if url == "/sites/site-1/lists/list-lib/items/7/driveItem":
            # La respuesta vía listItem omite la ruta: el repositorio debe consultarla aparte.
            item = {key: value for key, value in DRIVE_ITEM.items() if key != "listItem"}
            return FakeResponse({**item, "parentReference": {"driveId": "drive-1"}})
        if url in ("/drives/drive-1/items/item-9", "/drives/drive-1/root:/Comercial/Ventas.pbix"):
            return FakeResponse(DRIVE_ITEM)
        if url == "/drives/drive-1/root:/Comercial":
            return FakeResponse({"id": "folder", "name": "Comercial", "folder": {}})
        if url.endswith("/content"):
            return FakeResponse(content=b"PBIX-BYTES")
        if url == "/sites/site-1/lists/list-links/items" and method == "GET":
            wanted = params["$filter"].split("'")[1]
            return FakeResponse({"value": [item for item in self.registryItems if item["fields"]["ReportId"] == wanted]})
        if url == "/sites/site-1/lists/list-links/items" and method == "POST":
            self.registryItems.append(json)
            return FakeResponse({})
        if method in ("PATCH", "POST"):
            return FakeResponse({})
        raise ExternalApiError(method, url, 404, "itemNotFound", "r")


def buildRepository():
    client = FakeGraphClient()
    return SharePointFileRepository(client, SITE, "Reportes PBIX"), client


class FileRepositoryTests(unittest.TestCase):
    def testResolveByListItemIdDriveItemIdAndPath(self):
        repository, _ = buildRepository()
        byList = repository.resolve(FileReference(listItemId=7))
        byItem = repository.resolve(FileReference(driveItemId="item-9"))
        byPath = repository.resolve(FileReference(filePath="/Comercial/Ventas.pbix"))
        for source in (byList, byItem, byPath):
            self.assertEqual((source.itemId, source.driveId, source.contentTag), ("item-9", "drive-1", "ctag-1"))
            self.assertEqual((source.fileName, source.sizeBytes, source.areaFolder), ("Ventas.pbix", 2048, "Comercial"))
        self.assertEqual(byList.listItemId, "7")
        self.assertEqual((byItem.publishedReportId, byPath.publishedReportId), ("REP-1", "REP-1"))

    def testErrorsAreTranslated(self):
        repository, _ = buildRepository()
        with self.assertRaises(SourceNotFoundError):
            repository.resolve(FileReference(listItemId=999))
        with self.assertRaises(SourceNotFoundError):
            repository.resolve(FileReference(listItemId=7, libraryName="No Existe"))
        with self.assertRaises(InvalidRequestError):
            repository.resolve(FileReference(filePath="Comercial"))
        with self.assertRaises(InvalidRequestError):
            repository.resolve(FileReference())

    def testDownloadStreamsToDisk(self):
        repository, client = buildRepository()
        path = repository.download(makeSource("item-9"), Path(tempfile.mkdtemp()) / "job")
        self.assertEqual(path.read_bytes(), b"PBIX-BYTES")
        self.assertTrue(any(call[1] == "/drives/drive-1/items/item-9/content" for call in client.calls))

    def testAreaFolderFromParentPath(self):
        self.assertEqual(areaFolderFromParentPath("/drives/d/root:/Comercial"), "Comercial")
        self.assertEqual(areaFolderFromParentPath("/drives/d/root:/Gesti%C3%B3n%20Humana/2026/Q1"), "Gestión Humana")
        self.assertIsNone(areaFolderFromParentPath("/drives/d/root:"))
        self.assertIsNone(areaFolderFromParentPath(None))

    def testCustomColumns(self):
        self.assertEqual(LibraryColumns.fromDict({"status": "Estado"}).status, "Estado")
        with self.assertRaises(ConfigurationError):
            LibraryColumns.fromDict({"desconocida": "X"})
        with self.assertRaises(ConfigurationError) as context:
            LibraryColumns.fromDict({"workspace": "Title"})
        self.assertIn("área de trabajo central", str(context.exception))


def makeJob(status=JobStatus.SUCCEEDED):
    job = PublicationJob("job-1", status, PublicationRequest(FileReference(listItemId=7),
                                                              changeSummary="Cambio", requestedBy="ana@contoso.com"),
                         makeSource("item-9"), WORKSPACE, NOW)
    if status == JobStatus.SUCCEEDED:
        job.reportId, job.publicUrl = "REP-1", "https://app.powerbi.com/view?r=abc"
    else:
        job.errorCode, job.errorMessage = "ImportFailed", "archivo dañado"
    return job


class ObserverTests(unittest.TestCase):
    def testWriteBackOnStartAndFinish(self):
        client = FakeGraphClient()
        observer = SharePointWriteBackObserver(client, clock=lambda: NOW)
        observer.onJobStarted(makeJob(JobStatus.RUNNING))
        observer.onJobFinished(makeJob())
        observer.onJobFinished(makeJob(JobStatus.FAILED))
        (m1, url1, _, started, _), (_, _, _, done, _), (_, _, _, failed, _) = client.calls
        self.assertEqual((m1, url1), ("PATCH", "/drives/drive-1/items/item-9/listItem/fields"))
        self.assertEqual((started["PublishStatus"], started["PublishJobId"]), ("En proceso", "job-1"))
        self.assertEqual((done["PublishStatus"], done["PublicUrl"], done["PublishedAt"]),
                         ("Publicado", "https://app.powerbi.com/view?r=abc", "2026-12-02T22:00:00Z"))
        self.assertEqual(failed["PublishStatus"], "Error")
        self.assertIn("archivo dañado", failed["PublishMessage"])
        self.assertNotIn("PublicUrl", failed)

    def testWriteBackOfSeparatePublicLink(self):
        from pbixpublisher.domain.models import PublicEmbedLink, PublicLinkResult, PublishedReport
        client = FakeGraphClient()
        observer = SharePointWriteBackObserver(client, clock=lambda: NOW)
        link = PublicEmbedLink("REP-1", "https://app.powerbi.com/view?r=xyz", "<iframe/>", NOW)
        observer.onPublicLink(makeSource("item-9"), PublicLinkResult(PublishedReport(WORKSPACE, "REP-1", None, "Ventas"),
                                                                     link, isNewLink=True))
        method, url, _, body, _ = client.calls[0]
        self.assertEqual((method, url), ("PATCH", "/drives/drive-1/items/item-9/listItem/fields"))
        self.assertEqual(body, {"PublicUrl": "https://app.powerbi.com/view?r=xyz", "PublishMessage": "Enlace público generado."})

    def testHistoryRecord(self):
        client = FakeGraphClient()
        history = SharePointPublicationHistory(client, SharePointSite(client, SITE), "Historial", clock=lambda: NOW)
        history.onJobFinished(makeJob())
        method, url, _, body, _ = client.calls[-1]
        self.assertEqual((method, url), ("POST", "/sites/site-1/lists/list-history/items"))
        self.assertEqual((body["fields"]["JobId"], body["fields"]["RequestedBy"], body["fields"]["Outcome"]),
                         ("job-1", "ana@contoso.com", "Publicado"))
        self.assertEqual(body["fields"]["AreaFolder"], "Comercial")


class ListEmbedRegistryTests(unittest.TestCase):
    def testSaveAndFindByReportId(self):
        client = FakeGraphClient()
        registry = SharePointListEmbedRegistry(client, SharePointSite(client, SITE), "Enlaces Publicos")
        self.assertIsNone(registry.findByReportId("REP-1"))
        report = PublishedReport(WORKSPACE, "REP-1", "DS-1", "Ventas")
        registry.save(report, PublicEmbedLink("REP-1", "https://app.powerbi.com/view?r=abc", "<iframe/>", NOW))
        self.assertEqual(registry.findByReportId("rep-1").url, "https://app.powerbi.com/view?r=abc")


if __name__ == "__main__":
    unittest.main()
