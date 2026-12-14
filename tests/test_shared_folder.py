"""Modo carpeta compartida: rutas seguras, espera de la copia, subida a Power BI (reemplazo) y endpoints."""
import os
import threading
import unittest
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from fakes import WORKSPACE, FakeEmbedService, FakeFolderService, FakeRepository, MemoryRegistry, SlowPublisher, tempDir, waitUntil
from test_configurable import configWith
from pbixpublisher.api.app import ApiServices, createApp
from pbixpublisher.api.security import ApiKeyAuthenticator
from pbixpublisher.application.create_public_link import CreatePublicLinkUseCase
from pbixpublisher.application.jobs import JobDispatcher, ProcessPublicationJobUseCase, SubmitPublicationUseCase
from pbixpublisher.application.publish_report import PublishReportUseCase
from pbixpublisher.config import loadSettings
from pbixpublisher.domain.errors import (
    ConfigurationError, ImportFailedError, InvalidRequestError, PolicyViolationError, SourceNotFoundError,
)
from pbixpublisher.domain.models import JobStatus, PbixPackage, SourceKind
from pbixpublisher.domain.policies import PublicationPolicy
from pbixpublisher.infrastructure.http.authorized_http_client import ExternalApiError
from pbixpublisher.infrastructure.powerbi.upload_publisher import FileUploadPublisher, MultipartFileBody
from pbixpublisher.infrastructure.sharepoint.write_back_observer import SharePointWriteBackObserver
from pbixpublisher.infrastructure.storage.shared_folder_repository import SharedFolderRepository
from pbixpublisher.infrastructure.storage.sqlite_job_store import SqliteJobStore

HEADERS = {"X-Api-Key": "clave-1"}
CLUSTER = "https://wabi-south-central-us-e-primary-redirect.analysis.windows.net"


def makeFolder(files=(("Comercial", "Ventas.pbix", b"pbix-ventas"),)):
    root = tempDir() / "Carpeta compartida"
    for folder, name, content in files:
        target = root / folder if folder else root
        target.mkdir(parents=True, exist_ok=True)
        (target / name).write_bytes(content)
    return root


def oldMtime(path: Path, seconds=3600):
    stat = path.stat()
    os.utime(path, (stat.st_atime - seconds, stat.st_mtime - seconds))


# --------------------------------------------------------------------------- carpeta compartida


class SharedFolderRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.root = makeFolder()
        self.repository = SharedFolderRepository(self.root)

    def testResolvesRelativePathsWithEitherSeparator(self):
        for path in ("Comercial/Ventas.pbix", "Comercial\\Ventas.pbix", "  comercial/ventas.PBIX ".strip()):
            if os.name != "nt" and path != path.replace("comercial", "Comercial"):
                continue  # en Linux el sistema de archivos distingue mayúsculas
            source = self.repository.resolve(path)
            self.assertEqual(source.kind, SourceKind.SHARED_FOLDER)
            self.assertEqual((source.fileName, source.areaFolder, source.folderPath), ("Ventas.pbix", "Comercial", ("Comercial",)))
            self.assertEqual(source.sizeBytes, len(b"pbix-ventas"))
            self.assertEqual(source.itemId, "shared-folder:comercial/ventas.pbix")
            self.assertEqual(Path(source.localPath), (self.root / "Comercial" / "Ventas.pbix").resolve())
            self.assertEqual((source.webUrl, source.driveId, source.siteUrl), ("", "", ""))

    def testSubfoldersAreKeptForMirroring(self):
        root = makeFolder([("Comercial/Operaciones/2026", "Panel.pbix", b"x")])
        source = SharedFolderRepository(root).resolve("Comercial/Operaciones/2026/Panel.pbix")
        self.assertEqual(source.folderPath, ("Comercial", "Operaciones", "2026"))
        self.assertEqual(source.areaFolder, "Comercial")

    def testRejectsPathsThatCouldLeaveTheFolder(self):
        outside = tempDir() / "secreto.pbix"
        outside.write_bytes(b"x")
        paths = ["C:/Datos/Ventas.pbix", "c:Ventas.pbix", "/etc/passwd", "\\\\servidor\\c$\\x.pbix",
                 "../Ventas.pbix", "Comercial/../../Ventas.pbix", "Comercial/./Ventas.pbix",
                 "Comercial//Ventas.pbix", "Comercial/Ventas.pbix:Zone.Identifier", "Comercial./Ventas.pbix",
                 "Comercial /Ventas.pbix", "Comercial/Ven*.pbix", "", "   "]
        try:  # en Windows, crear enlaces simbólicos puede requerir permisos: entonces se omite solo este caso
            (self.root / "Comercial" / "atajo").symlink_to(outside.parent, target_is_directory=True)
            paths.append("Comercial/atajo/secreto.pbix")
        except OSError:
            pass
        for path in paths:
            with self.subTest(path=path), self.assertRaises(InvalidRequestError):
                self.repository.resolve(path)

    def testMissingFilesFoldersAndRoot(self):
        with self.assertRaises(SourceNotFoundError):
            self.repository.resolve("Comercial/NoExiste.pbix")
        with self.assertRaises(InvalidRequestError):
            self.repository.resolve("Comercial")
        with self.assertRaises(ConfigurationError):
            SharedFolderRepository(self.root / "no-existe").resolve("Comercial/Ventas.pbix")

    def testWaitsUntilTheCopyStopsChanging(self):
        source = self.repository.resolve("Comercial/Ventas.pbix")
        path = Path(source.localPath)
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            if len(sleeps) == 1:  # la copia sigue: el archivo crece entre la primera y la segunda revisión
                with path.open("ab") as handle:
                    handle.write(b"-mas")

        repository = SharedFolderRepository(self.root, stableSeconds=3600, sleep=sleep)
        final = repository.waitUntilComplete(source)
        self.assertEqual(len(sleeps), 2, "revisa hasta que el tamaño deja de cambiar")
        self.assertEqual(final.sizeBytes, len(b"pbix-ventas-mas"))
        stat = path.stat()
        self.assertEqual(final.contentTag, f"{stat.st_size}-{stat.st_mtime_ns}")

    def testAnOldFileThatNobodyHasOpenIsReadyAtOnce(self):
        source = self.repository.resolve("Comercial/Ventas.pbix")
        oldMtime(Path(source.localPath))
        repository = SharedFolderRepository(self.root, sleep=lambda seconds: self.fail("no debe esperar"))
        self.assertEqual(repository.waitUntilComplete(source).sizeBytes, len(b"pbix-ventas"))

    def testWaitsWhileAnotherProgramKeepsTheFileOpen(self):
        source = self.repository.resolve("Comercial/Ventas.pbix")
        oldMtime(Path(source.localPath))
        answers = iter([True, True, False])
        sleeps = []
        repository = SharedFolderRepository(self.root, sleep=sleeps.append, isOpen=lambda path: next(answers))
        repository.waitUntilComplete(source)
        self.assertEqual(len(sleeps), 2)

    def testGivesUpWhenTheCopyNeverEnds(self):
        source = self.repository.resolve("Comercial/Ventas.pbix")
        now = [1_000_000.0]

        def sleep(seconds):
            now[0] += seconds

        repository = SharedFolderRepository(self.root, stableSeconds=10, copyTimeoutSeconds=60, sleep=sleep,
                                            clock=lambda: now[0], isOpen=lambda path: True)
        with self.assertRaises(ImportFailedError) as raised:
            repository.waitUntilComplete(source)
        self.assertIn("siguió copiándose", str(raised.exception))

    def testFileRemovedBeforePublishing(self):
        source = self.repository.resolve("Comercial/Ventas.pbix")
        Path(source.localPath).unlink()
        with self.assertRaises(SourceNotFoundError):
            self.repository.waitUntilComplete(source)

    def testReleaseMovesThePublishedVersionToTheTrashWithATimestamp(self):
        moments = iter([datetime(2026, 12, 14, 10, 35, 49), datetime(2026, 12, 14, 10, 35, 49),
                        datetime(2026, 12, 14, 10, 35, 49), datetime(2026, 12, 14, 10, 35, 49)])
        repository = SharedFolderRepository(self.root, now=lambda: next(moments))
        for _ in range(2):  # dos publicaciones del mismo archivo en el mismo segundo
            source = repository.waitUntilComplete(self._oldSource(repository))
            repository.release(source)
            self.assertFalse(Path(source.localPath).exists())
            (self.root / "Comercial" / "Ventas.pbix").write_bytes(b"pbix-ventas")
        trash = self.root / "Papelera" / "Comercial"
        self.assertEqual(sorted(p.name for p in trash.iterdir()),
                         ["20261214103549_2_Ventas.pbix", "20261214103549_Ventas.pbix"])
        self.assertEqual((trash / "20261214103549_Ventas.pbix").read_bytes(), b"pbix-ventas")

        root = makeFolder()
        repository = SharedFolderRepository(root)
        source = repository.waitUntilComplete(self._oldSource(repository))
        Path(source.localPath).write_bytes(b"version nueva copiada durante la publicacion")
        repository.release(source)
        self.assertTrue(Path(source.localPath).exists(), "la versión nueva se conserva")

        root = makeFolder()
        repository = SharedFolderRepository(root, deleteAfterPublish=False)
        source = repository.waitUntilComplete(self._oldSource(repository))
        repository.release(source)
        self.assertTrue(Path(source.localPath).exists(), "deleteAfterPublish false")

    def testTrashKeepsTheAreaStructureAndCannotBePublished(self):
        root = makeFolder([("Comercial/Operaciones", "Panel.pbix", b"x")])
        repository = SharedFolderRepository(root, now=lambda: datetime(2026, 12, 14, 8, 0, 0))
        source = repository.resolve("Comercial/Operaciones/Panel.pbix")
        oldMtime(Path(source.localPath))
        repository.release(repository.waitUntilComplete(source))
        self.assertTrue((root / "Papelera" / "Comercial" / "Operaciones" / "20261214080000_Panel.pbix").is_file())
        for path in ("Papelera/Comercial/Operaciones/20261214080000_Panel.pbix", "papelera\\x.pbix"):
            with self.subTest(path=path), self.assertRaises(InvalidRequestError) as raised:
                repository.resolve(path)
            self.assertIn("Papelera", str(raised.exception))

    def testTrashIsEmptiedAfterTheRetentionDays(self):
        root = makeFolder([("Papelera/Comercial/Viejos", "20260914100000_Viejo.pbix", b"x"),
                           ("Papelera/Comercial", "20260916100000_Reciente.pbix", b"x"),
                           ("Papelera/Comercial", "SinFecha.pbix", b"x")])
        repository = SharedFolderRepository(root, trashRetentionDays=90, now=lambda: datetime(2026, 12, 14, 10, 0, 0))
        self.assertEqual(repository.purgeTrash(), 1)
        remaining = sorted(p.relative_to(root / "Papelera").as_posix() for p in (root / "Papelera").rglob("*"))
        self.assertEqual(remaining, ["Comercial", "Comercial/20260916100000_Reciente.pbix", "Comercial/SinFecha.pbix"],
                         "borra el vencido y su carpeta vacía; conserva el reciente y el que no tiene fecha")
        self.assertEqual(SharedFolderRepository(makeFolder()).purgeTrash(), 0, "sin Papelera no hace nada")

    def _oldSource(self, repository=None):
        source = (repository or self.repository).resolve("Comercial/Ventas.pbix")
        oldMtime(Path(source.localPath))
        return source


# --------------------------------------------------------------------------- subida a Power BI


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data


class FakeApi:
    """Simula api.powerbi.com y el clúster; registra lo que se envía (incluido el cuerpo multipart leído)."""

    def __init__(self, importStates=("Publishing", "Succeeded"), uploadError=None, failure=None):
        self.calls, self.bodies = [], []
        self.importStates = list(importStates)
        self.uploadError = uploadError
        self.failure = failure

    def request(self, method, url, *, params=None, json=None, headers=None, bodyFactory=None, timeoutSeconds=None):
        self.calls.append((method, url, params, json))
        if bodyFactory is not None:
            body, bodyHeaders = bodyFactory()
            content = b"".join(iter(lambda: body.read(7), b""))  # lectura en partes pequeñas e irregulares
            self.bodies.append((content, len(body), bodyHeaders["Content-Type"]))
            body.close()
        if self.uploadError and method == "POST" and url.endswith("/imports"):
            raise self.uploadError
        if url.endswith("/createTemporaryUploadLocation"):
            return FakeResponse({"url": "https://blob.core.windows.net/temp/archivo?sig=secreta"})
        if method == "POST" and url.endswith("/imports"):
            return FakeResponse({"id": "import-1"})
        if url.startswith("/groups/") and "/imports/" in url:
            state = self.importStates.pop(0)
            data = {"importState": state, "reports": [{"id": "rep-1", "name": "Ventas", "webUrl": "https://app/rep-1"}],
                    "datasets": [{"id": "ds-1"}]}
            if state == "Failed":
                data["error"] = self.failure
            return FakeResponse(data)
        if url == "/groups":
            return FakeResponse({"value": [{"id": WORKSPACE, "isOnDedicatedCapacity": True}]})
        raise AssertionError(f"llamada inesperada {method} {url}")


class FakeBlobUploader:
    def __init__(self):
        self.uploads = []

    def upload(self, sasUrl, filePath):
        self.uploads.append((sasUrl, str(filePath)))
        return 1


class FileUploadPublisherTests(unittest.TestCase):
    def setUp(self):
        self.root = makeFolder([("Comercial", "Ventas.pbix", bytes(range(256)) * 40)])
        self.path = self.root / "Comercial" / "Ventas.pbix"

    def package(self, size=None):
        return PbixPackage(fileName="Ventas.pbix", displayName="Ventas", sizeBytes=size or self.path.stat().st_size,
                           sourceUri="", sourceKind=SourceKind.SHARED_FOLDER, filePath=str(self.path))

    def publisher(self, api, upload=None, threshold=10 ** 9, blob=None):
        return FileUploadPublisher(api, upload or api, clusterUrl=lambda: CLUSTER, blobUploader=blob,
                                   pollIntervalSeconds=0, largeFileThresholdBytes=threshold, sleep=lambda s: None)

    def testSmallFilesAreSentToTheClusterAndReplaceTheExistingReport(self):
        api, upload = FakeApi(), FakeApi()
        report = self.publisher(api, upload).publish(self.package(), WORKSPACE, "carpeta-comercial")
        method, url, params, _ = upload.calls[0]
        self.assertEqual((method, url), ("POST", f"{CLUSTER}/v1.0/myorg/groups/{WORKSPACE}/imports"))
        self.assertEqual(params, {"datasetDisplayName": "Ventas", "nameConflict": "CreateOrOverwrite",
                                  "subfolderObjectId": "carpeta-comercial"})
        content, length, contentType = upload.bodies[0]
        self.assertEqual(len(content), length, "Content-Length exacto")
        boundary = contentType.split("boundary=")[1]
        self.assertTrue(content.startswith(f"--{boundary}\r\n".encode()))
        self.assertIn(b'filename="Ventas.pbix"', content)
        self.assertIn(self.path.read_bytes(), content)
        self.assertTrue(content.endswith(f"\r\n--{boundary}--\r\n".encode()))
        self.assertEqual((report.reportId, report.datasetId, report.folderId), ("rep-1", "ds-1", "carpeta-comercial"))
        self.assertEqual([c[0] for c in api.calls], ["GET", "GET"], "estado de la importación en la API oficial")

    def testLargeFilesGoByBlocksWithTheExtensionInTheName(self):
        api, blob = FakeApi(), FakeBlobUploader()
        self.publisher(api, threshold=100, blob=blob).publish(self.package(), WORKSPACE, None)
        self.assertEqual(blob.uploads, [("https://blob.core.windows.net/temp/archivo?sig=secreta", str(self.path))])
        importCall = next(c for c in api.calls if c[0] == "POST" and c[1].endswith("/imports"))
        self.assertEqual(importCall[2], {"datasetDisplayName": "Ventas.pbix", "nameConflict": "CreateOrOverwrite"})
        self.assertEqual(importCall[3], {"fileUrl": "https://blob.core.windows.net/temp/archivo?sig=secreta"})

    def testDuplicatesInPowerBiExplainWhatToDo(self):
        conflict = ExternalApiError("POST", "x", 409, '{"error":{"code":"MoreThanOneDuplicatePackageFoundError"}}', "r")
        for api in (FakeApi(uploadError=conflict),
                    FakeApi(importStates=("Failed",), failure={"code": "MoreThanOneDuplicatePackageFoundError"})):
            with self.subTest(api=api), self.assertRaises(PolicyViolationError) as raised:
                self.publisher(api).publish(self.package(), WORKSPACE, None)
            self.assertIn("Elimine los duplicados", str(raised.exception))

    def testOtherFailuresKeepTheirDetail(self):
        api = FakeApi(importStates=("Failed",), failure={"code": "PackageNotValid"})
        with self.assertRaises(ImportFailedError) as raised:
            self.publisher(api).publish(self.package(), WORKSPACE, None)
        self.assertIn("PackageNotValid", str(raised.exception))

    def testMultipartBodyReadsTheWholeFileInAnyChunkSize(self):
        for chunk in (1, 3, 1000, 10 ** 9, -1):
            body = MultipartFileBody(self.path, 'Ven"tas.pbix')
            content = b"".join(iter(lambda: body.read(chunk), b"")) if chunk != -1 else body.read()
            body.close()
            self.assertEqual(len(content), len(body))
            self.assertIn(b'filename="Ventas.pbix"', content, "sin comillas que rompan el encabezado")


# --------------------------------------------------------------------------- API y trabajos


class RecordingPublisher(SlowPublisher):
    def __init__(self):
        super().__init__(delay=0.01)
        self.packages = []

    def publish(self, package, workspaceId, folderId=None):
        self.packages.append(package)
        return super().publish(package, workspaceId, folderId)


class RecordingGraph:
    def __init__(self):
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url))


def buildApi(root, sharedFolderEnabled=True, gate=None):
    store = SqliteJobStore(tempDir() / "jobs.db")
    policy = PublicationPolicy(allowedReportNames=["*"], largeFileThresholdBytes=1000)
    sharePointPublisher, uploadPublisher = RecordingPublisher(), RecordingPublisher()
    if gate is not None:
        uploadPublisher.gate = gate
    shared = SharedFolderRepository(root, stableSeconds=0.01, sleep=lambda s: None) if sharedFolderEnabled else None
    graph = RecordingGraph()
    observer = SharePointWriteBackObserver(graph)
    publish = PublishReportUseCase(sharePointPublisher, MemoryRegistry(), policy, WORKSPACE,
                                   folderService=FakeFolderService(), uploadPublisher=uploadPublisher)
    repository = FakeRepository({})
    process = ProcessPublicationJobUseCase(store, repository, publish, [observer], sharedFolder=shared)
    dispatcher = JobDispatcher(process, policy)
    submit = SubmitPublicationUseCase(repository, store, policy, dispatcher, WORKSPACE, sharedFolder=shared)
    links = CreatePublicLinkUseCase(repository, uploadPublisher, MemoryRegistry(), policy, WORKSPACE, FakeEmbedService())
    app = createApp(ApiServices(submit, store, dispatcher, ApiKeyAuthenticator(["clave-1"]), "1.0.0",
                                publicLinkUseCase=links))
    return TestClient(app), store, dispatcher, sharePointPublisher, uploadPublisher, graph


class SharedFolderApiTests(unittest.TestCase):
    def setUp(self):
        self.root = makeFolder([("Comercial/Operaciones", "Ventas.pbix", b"pbix"), ("", "Suelto.pbix", b"pbix")])
        oldMtime(self.root / "Comercial" / "Operaciones" / "Ventas.pbix")

    def testUploadsFromTheSharedFolderWithoutTouchingSharePoint(self):
        client, store, dispatcher, sharePointPublisher, uploadPublisher, graph = buildApi(self.root)
        self.addCleanup(dispatcher.shutdown)
        accepted = client.post("/api/v1/shared-folder-uploads", json={"filePath": "Comercial\\Operaciones\\Ventas.pbix",
                                                                       "changeSummary": "prueba"}, headers=HEADERS)
        self.assertEqual(accepted.status_code, 202, accepted.text)
        job = accepted.json()
        self.assertEqual(job["file"], {"source": "SharedFolder", "name": "Ventas.pbix", "folder": "Comercial",
                                       "sizeMb": 0.0, "webUrl": None, "itemId": None})
        self.assertTrue(waitUntil(lambda: store.get(job["jobId"]).status.isFinal))
        final = client.get(f"/api/v1/publications/{job['jobId']}", headers=HEADERS).json()
        self.assertEqual(final["status"], "Succeeded", final)
        self.assertEqual(final["result"]["reportId"], "rep-Ventas")
        self.assertEqual((sharePointPublisher.calls, uploadPublisher.calls), (0, 1))
        package = uploadPublisher.packages[0]
        self.assertEqual((package.sourceKind, Path(package.filePath).name), (SourceKind.SHARED_FOLDER, "Ventas.pbix"))
        self.assertEqual(package.targetSubfolders, ("Operaciones",))
        self.assertEqual(graph.calls, [], "no escribe columnas de SharePoint")
        self.assertFalse((self.root / "Comercial" / "Operaciones" / "Ventas.pbix").exists(), "se libera al publicar")
        self.assertEqual(len(list((self.root / "Papelera" / "Comercial" / "Operaciones").glob("*_Ventas.pbix"))), 1,
                         "queda en la Papelera")

        link = client.post(f"/api/v1/public-links/{final['result']['reportId']}", headers=HEADERS)
        self.assertEqual(link.status_code, 200, link.text)
        self.assertEqual(link.json()["reportId"], "rep-Ventas")

    def testSamePathWhileQueuedIsADuplicate(self):
        gate = threading.Event()
        client, store, dispatcher, *_ = buildApi(self.root, gate=gate)
        self.addCleanup(dispatcher.shutdown)
        self.addCleanup(gate.set)
        body = {"filePath": "Comercial/Operaciones/Ventas.pbix"}
        first = client.post("/api/v1/shared-folder-uploads", json=body, headers=HEADERS).json()
        second = client.post("/api/v1/shared-folder-uploads", json=body, headers=HEADERS).json()
        self.assertEqual((second["jobId"], second["isDuplicate"]), (first["jobId"], True))

    def testErrorsUseTheCatalog(self):
        client, _, dispatcher, *_ = buildApi(self.root)
        self.addCleanup(dispatcher.shutdown)
        cases = [({"filePath": "../Ventas.pbix"}, 400, "InvalidRequest"),
                 ({"filePath": "Comercial/NoExiste.pbix"}, 404, "SourceNotFound"),
                 ({"filePath": "Suelto.pbix"}, 422, "PolicyViolation")]
        for body, status, code in cases:
            with self.subTest(body=body):
                response = client.post("/api/v1/shared-folder-uploads", json=body, headers=HEADERS)
                self.assertEqual((response.status_code, response.json()["error"]["code"]), (status, code))
        self.assertEqual(client.post("/api/v1/shared-folder-uploads", json={}, headers=HEADERS).status_code, 422)
        self.assertEqual(client.post("/api/v1/shared-folder-uploads", json={"filePath": "x"}).status_code, 401)

    def testDisabledSharedFolderAnswersConfiguration(self):
        client, _, dispatcher, *_ = buildApi(self.root, sharedFolderEnabled=False)
        self.addCleanup(dispatcher.shutdown)
        response = client.post("/api/v1/shared-folder-uploads", json={"filePath": "Comercial/Operaciones/Ventas.pbix"},
                               headers=HEADERS)
        self.assertEqual((response.status_code, response.json()["error"]["code"]), (400, "Configuration"))
        self.assertIn("sharedFolder.path", response.json()["error"]["message"])

    def testFailedUploadsKeepTheFileForTheNextAttempt(self):
        client, store, dispatcher, _, uploadPublisher, _ = buildApi(self.root)
        self.addCleanup(dispatcher.shutdown)
        uploadPublisher.failFor = {"Ventas"}
        job = client.post("/api/v1/shared-folder-uploads", json={"filePath": "Comercial/Operaciones/Ventas.pbix"},
                          headers=HEADERS).json()
        self.assertTrue(waitUntil(lambda: store.get(job["jobId"]).status.isFinal))
        self.assertEqual(store.get(job["jobId"]).status, JobStatus.FAILED)
        self.assertTrue((self.root / "Comercial" / "Operaciones" / "Ventas.pbix").exists())

    def testStoredJobsKeepTheirSource(self):
        client, store, dispatcher, *_ = buildApi(self.root)
        self.addCleanup(dispatcher.shutdown)
        job = client.post("/api/v1/shared-folder-uploads", json={"filePath": "Comercial/Operaciones/Ventas.pbix"},
                          headers=HEADERS).json()
        stored = store.get(job["jobId"])
        self.assertEqual(stored.sourceFile.kind, SourceKind.SHARED_FOLDER)
        self.assertEqual(stored.request.sharedFolderPath, "Comercial/Operaciones/Ventas.pbix")


# --------------------------------------------------------------------------- configuración


class SharedFolderSettingsTests(unittest.TestCase):
    def testDisabledByDefaultAndPathResolvedFromTheConfigFolder(self):
        folder = tempDir()
        self.assertFalse(loadSettings(configWith(folder, lambda data: None)).sharedFolder.enabled)
        settings = loadSettings(configWith(folder, lambda data: data.update(sharedFolder={"path": "Entrada"}))).sharedFolder
        self.assertEqual((settings.path, settings.deleteAfterPublish, settings.trashRetentionDays),
                         (folder / "Entrada", True, 90))

    def testRejectsUnknownKeysAndNonBooleans(self):
        for section in ({"path": "x", "borrar": True}, {"path": "x", "deleteAfterPublish": "si"},
                        {"path": "x", "trashRetentionDays": 0}, {"path": "x", "trashRetentionDays": "90"},
                        {"path": "x", "trashRetentionDays": True}):
            with self.subTest(section=section), self.assertRaises(ValueError):
                loadSettings(configWith(tempDir(), lambda data: data.update(sharedFolder=section)))


if __name__ == "__main__":
    unittest.main()


# --------------------------------------------------------------------------- bloques en paralelo


class FakeBlobResponse:
    def __init__(self, status):
        self.status_code, self.ok, self.text, self.headers = status, 200 <= status < 300, "", {}


class FakeBlobSession:
    """Simula Azure Blob: guarda los bloques, mide cuántos llegan a la vez y puede fallar a propósito."""

    def __init__(self, failures=None, delay=0.01):
        self.blocks, self.blockList, self.failures = {}, None, dict(failures or {})
        self.lock, self.active, self.maxActive, self.delay = threading.Lock(), 0, 0, delay

    def put(self, url, data, headers, timeout):
        import time
        from urllib.parse import parse_qs, urlsplit
        query = parse_qs(urlsplit(url).query)
        with self.lock:
            self.active += 1
            self.maxActive = max(self.maxActive, self.active)
        time.sleep(self.delay)
        with self.lock:
            self.active -= 1
            blockId = query.get("blockid", [None])[0]
            if blockId in self.failures and self.failures[blockId] > 0:
                self.failures[blockId] -= 1
                return FakeBlobResponse(self.failures.get("status", 503))
        if query["comp"] == ["blocklist"]:
            self.blockList = data.decode()
        else:
            self.blocks[blockId] = data
        return FakeBlobResponse(201)


class BlobBlockUploaderTests(unittest.TestCase):
    def setUp(self):
        self.path = tempDir() / "Grande.pbix"
        self.content = os.urandom(10 * 1024 + 123)
        self.path.write_bytes(self.content)

    def uploader(self, session, **kwargs):
        from pbixpublisher.infrastructure.powerbi.blob_uploader import BlobBlockUploader
        return BlobBlockUploader(blockSizeBytes=1024, parallelBlocks=4, session=session, **kwargs)

    def testUploadsBlocksInParallelAndCommitsThemInOrder(self):
        import base64, re
        session = FakeBlobSession()
        count = self.uploader(session).upload("https://cuenta.blob.core.windows.net/c/archivo?sig=x", self.path)
        self.assertEqual(count, 11)
        self.assertGreater(session.maxActive, 1, "varios bloques a la vez")
        self.assertLessEqual(session.maxActive, 4, "sin pasar del paralelismo configurado")
        order = re.findall(r"<Latest>([^<]+)</Latest>", session.blockList)
        self.assertEqual([base64.b64decode(i).decode() for i in order], [f"{n:08d}" for n in range(11)])
        self.assertEqual(b"".join(session.blocks[i] for i in order), self.content, "el archivo se reconstruye exacto")

    def testRetriesBusyBlocksAndStopsOnPermanentErrors(self):
        import base64
        busy = base64.b64encode(b"00000003").decode()
        session = FakeBlobSession(failures={busy: 1})
        from unittest import mock
        with mock.patch("pbixpublisher.infrastructure.powerbi.blob_uploader.time.sleep"):
            self.uploader(session).upload("https://cuenta.blob.core.windows.net/c/archivo?sig=x", self.path)
        self.assertIn(busy, session.blocks, "el bloque ocupado (503) se reintenta")

        broken = base64.b64encode(b"00000005").decode()
        session = FakeBlobSession(failures={broken: 99, "status": 403})
        with self.assertRaises(ExternalApiError) as raised:
            self.uploader(session, maxRetries=1).upload("https://cuenta.blob.core.windows.net/c/archivo?sig=secreta", self.path)
        self.assertIsNone(session.blockList, "no confirma un archivo incompleto")
        self.assertNotIn("secreta", str(raised.exception), "no registra la firma SAS")
