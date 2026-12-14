import tempfile
import threading
import time
import unittest
from pathlib import Path
from datetime import datetime

from pbixpublisher.application.create_public_link import CreatePublicLinkUseCase
from pbixpublisher.application.publish_report import PublishReportUseCase
from pbixpublisher.domain.errors import ConfigurationError, PolicyViolationError, SourceNotFoundError
from pbixpublisher.api.schemas import toJobModel
from pbixpublisher.domain.models import PbixPackage, PublicEmbedLink, PublishedReport, SourceKind
from pbixpublisher.domain.policies import PublicationPolicy
from pbixpublisher.domain.ports import (
    IEmbedRegistry, IPublicEmbedService, IPublicLinkObserver, IReportPublisher, ISourceFileRepository,
)
from fakes import FakeFolderService, makeSource
from pbixpublisher.infrastructure.runtime.single_instance_lock import SingleInstanceLock


DEFAULT_WORKSPACE = "11111111-2222-3333-4444-555555555555"
OTHER_WORKSPACE = "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"



def makePackage(name="Ventas.pbix", content=b"PK-data", workspace=None, folder="Comercial"):
    return PbixPackage(name, name.rsplit(".", 1)[0], len(content), f"https://x/{name}", targetWorkspaceId=workspace,
                       targetFolderName=folder)


class FakePublisher(IReportPublisher):
    def __init__(self):
        self.calls = 0

    def publish(self, package, workspaceId, folderId=None):
        self.calls += 1
        self.lastWorkspaceId, self.lastFolderId = workspaceId, folderId
        return PublishedReport(workspaceId, "rep-1", "ds-1", package.displayName, folderId=folderId)

    def getReport(self, workspaceId, reportId):
        if reportId == "deleted":
            raise SourceNotFoundError("El informe ya no existe.")
        self.lastWorkspaceId = workspaceId
        return PublishedReport(workspaceId, reportId, "ds-1", "Ventas", "https://app.powerbi.com/rep")


class FakeEmbedService(IPublicEmbedService):
    def __init__(self):
        self.calls = 0

    def createPublicLink(self, report):
        self.calls += 1
        return PublicEmbedLink(report.reportId, "https://app.powerbi.com/view?r=abc", "<iframe/>", datetime(2026, 1, 1))


class MemoryRegistry(IEmbedRegistry):
    def __init__(self):
        self.items = {}

    def findByReportId(self, reportId):
        return self.items.get(reportId)

    def save(self, report, link):
        self.items[report.reportId] = link


def buildUseCase(allowed=("Ventas",), embedService=None, folderService=None):
    publisher, registry = FakePublisher(), MemoryRegistry()
    embedService = embedService or FakeEmbedService()
    useCase = PublishReportUseCase(
        publisher, registry, PublicationPolicy(allowedReportNames=allowed), DEFAULT_WORKSPACE,
        folderService=folderService or FakeFolderService(),
    )
    return useCase, publisher, registry, embedService


class PublishReportUseCaseTests(unittest.TestCase):
    def testPublishingNeverCreatesPublicLinks(self):
        useCase, publisher, registry, embedService = buildUseCase(allowed=("*",))
        result = useCase.execute(makePackage())
        self.assertEqual((publisher.calls, embedService.calls, registry.items), (1, 0, {}))
        self.assertIsNone(result.existingLink)

    def testReportsExistingLinkAfterRepublishing(self):
        useCase, _, registry, _ = buildUseCase()
        link = PublicEmbedLink("rep-1", "https://app.powerbi.com/view?r=abc", "<iframe/>", datetime(2026, 1, 1))
        registry.items["rep-1"] = link
        self.assertEqual(useCase.execute(makePackage()).existingLink, link)

    def testRejectsNonPbixAndOversizedFiles(self):
        useCase, publisher, _, _ = buildUseCase()
        with self.assertRaises(PolicyViolationError):
            useCase.execute(makePackage("datos.xlsx"))
        useCase.policy.maxSizeBytes = 3
        with self.assertRaises(PolicyViolationError):
            useCase.execute(makePackage())
        self.assertEqual(publisher.calls, 0)

    def testOnlyCentralWorkspaceIsUsed(self):
        useCase, publisher, _, _ = buildUseCase()
        useCase.execute(makePackage())
        self.assertEqual(publisher.lastWorkspaceId, DEFAULT_WORKSPACE)
        useCase.execute(makePackage(workspace=DEFAULT_WORKSPACE.upper()))
        self.assertEqual(publisher.calls, 2)
        with self.assertRaises(PolicyViolationError):
            useCase.execute(makePackage(workspace=OTHER_WORKSPACE))
        useCase.defaultWorkspaceId = None
        with self.assertRaises(PolicyViolationError):
            useCase.execute(makePackage())
        self.assertEqual(publisher.calls, 2)

    def testCreatesAreaFolderOnceAndPublishesIntoIt(self):
        folders = FakeFolderService()
        useCase, publisher, _, _ = buildUseCase(folderService=folders)
        result = useCase.execute(makePackage(folder="Comercial"))
        useCase.execute(makePackage(folder="COMERCIAL"))  # misma área, distinta capitalización
        self.assertEqual(folders.created, ["Comercial"])
        self.assertEqual((publisher.lastFolderId, result.report.folderId), ("folder-comercial", "folder-comercial"))

    def testOverwritesReportInSameFolder(self):
        folders = FakeFolderService({"Comercial": "F1"}, items=[("Ventas", "F1")])
        useCase, publisher, _, _ = buildUseCase(folderService=folders)
        useCase.execute(makePackage(folder="Comercial"))
        self.assertEqual((publisher.calls, publisher.lastFolderId), (1, "F1"))

    def testRejectsNameOwnedByAnotherFolder(self):
        for items in ([("Ventas", "F1")], [("ventas", None)]):  # otra carpeta o la raíz del área
            folders = FakeFolderService({"Comercial": "F1"}, items=items)
            useCase, publisher, _, _ = buildUseCase(folderService=folders)
            with self.assertRaises(PolicyViolationError) as context:
                useCase.execute(makePackage(folder="Finanzas"))
            self.assertIn("otra carpeta", str(context.exception))
            self.assertEqual((publisher.calls, folders.created), (0, []))  # no deja carpetas vacías

    def testRejectsInvalidFolderNames(self):
        useCase, publisher, _, _ = buildUseCase()
        for name in ("   ", "a/b", "x" * 201, "Ventas."):
            with self.assertRaises(PolicyViolationError):
                useCase.execute(makePackage(folder=name or None))
        self.assertEqual(publisher.calls, 0)

    def testNewReportHasNoNotice(self):
        useCase, _, _, _ = buildUseCase(folderService=FakeFolderService({"Comercial": "F1"}))
        result = useCase.execute(makePackage())
        self.assertEqual((result.existingReportIds, result.duplicateCreated, result.notice), ((), False, None))

    def testSharePointImportWarnsThatAReportWithTheSameNameExisted(self):
        folders = FakeFolderService({"Comercial": "F1"}, items=[("Ventas", "F1", "rep-0")])
        useCase, publisher, _, _ = buildUseCase(folderService=folders)
        result = useCase.execute(makePackage())
        self.assertEqual((publisher.calls, result.report.reportId), (1, "rep-1"))  # se publica igual
        self.assertEqual((result.existingReportIds, result.duplicateCreated), (("rep-0",), True))
        self.assertIn("Ya existía un informe llamado 'Ventas' en esta área (ID rep-0)", result.notice)
        self.assertIn("carpeta compartida", result.notice)

        folders.items.append(("ventas", "F1", "rep-9"))
        self.assertIn("Ya existían 2 informes", useCase.execute(makePackage()).notice)

    def testSharedFolderReplacementSaysTheReportWasReplaced(self):
        folders = FakeFolderService({"Comercial": "F1"}, items=[("Ventas", "F1", "rep-1")])
        useCase, _, _, _ = buildUseCase(folderService=folders)
        useCase.uploadPublisher = FakePublisher()
        package = PbixPackage("Ventas.pbix", "Ventas", 7, "", targetFolderName="Comercial",
                              sourceKind=SourceKind.SHARED_FOLDER, filePath="C:/carpeta/Comercial/Ventas.pbix")
        result = useCase.execute(package)
        self.assertEqual((result.existingReportIds, result.duplicateCreated), (("rep-1",), False))
        self.assertEqual(result.notice, "Se reemplazó el informe existente 'Ventas': conserva su ID y su enlace público.")

    def testJobResponseCarriesTheNotice(self):
        from pbixpublisher.domain.models import FileReference, JobStatus, PublicationJob, PublicationRequest
        folders = FakeFolderService({"Comercial": "F1"}, items=[("Ventas", "F1", "rep-0")])
        useCase, _, _, _ = buildUseCase(folderService=folders)
        job = PublicationJob("j1", JobStatus.SUCCEEDED, PublicationRequest(FileReference(listItemId="7")),
                             makeSource(), DEFAULT_WORKSPACE, datetime(2026, 1, 1))
        job.applyResult(useCase.execute(makePackage()))
        result = toJobModel(job).model_dump()["result"]
        self.assertEqual((result["duplicateCreated"], result["existingReportIds"]), (True, ["rep-0"]))
        self.assertTrue(result["notice"].startswith("Ya existía un informe"))

    def testRootPublicationWithoutFolderForCommandLine(self):
        useCase, publisher, _, _ = buildUseCase()
        useCase.execute(makePackage(folder=None))
        self.assertIsNone(publisher.lastFolderId)


class SingleInstanceLockTests(unittest.TestCase):
    def testSecondInstanceCannotAcquire(self):
        path = Path(tempfile.mkdtemp()) / "run.lock"
        first, second = SingleInstanceLock(path), SingleInstanceLock(path)
        self.assertTrue(first.acquire())
        self.assertFalse(second.acquire())
        first.release()
        self.assertTrue(second.acquire())
        second.release()




class FixedRepository(ISourceFileRepository):
    def __init__(self, source):
        self.source = source

    def resolve(self, reference):
        return self.source

    def download(self, sourceFile, targetDir):
        raise AssertionError("El enlace público no descarga archivos.")


class RecordingLinkObserver(IPublicLinkObserver):
    def __init__(self, fail=False):
        self.events, self.fail = [], fail

    def onPublicLink(self, sourceFile, result):
        if self.fail:
            raise RuntimeError("SharePoint caído")
        self.events.append((sourceFile.fileName, result.link.url, result.isNewLink))


def buildLinkUseCase(publishedReportId="rep-1", allowed=("Ventas",), embedService="default", enabled=True):
    from dataclasses import replace
    from pbixpublisher.domain.models import FileReference
    source = replace(makeSource(name="Ventas.pbix"), publishedReportId=publishedReportId)
    registry, observer = MemoryRegistry(), RecordingLinkObserver()
    embed = FakeEmbedService() if embedService == "default" else embedService
    useCase = CreatePublicLinkUseCase(
        FixedRepository(source), FakePublisher(), registry,
        PublicationPolicy(allowedReportNames=allowed, publicLinksEnabled=enabled), DEFAULT_WORKSPACE, embed,
        observers=[observer],
    )
    return useCase, registry, embed, observer, FileReference(listItemId=7)


class CreatePublicLinkUseCaseTests(unittest.TestCase):
    def testCreatesLinkOnceAndThenReusesIt(self):
        useCase, registry, embed, observer, reference = buildLinkUseCase()
        first = useCase.execute(reference)
        second = useCase.execute(reference)
        self.assertEqual((first.isNewLink, second.isNewLink, embed.calls), (True, False, 1))
        self.assertEqual(first.report.reportId, "rep-1")
        self.assertIn("rep-1", registry.items)
        self.assertEqual([event[2] for event in observer.events], [True, False])

    def testRequiresFileToBePublishedFirst(self):
        useCase, _, embed, _, reference = buildLinkUseCase(publishedReportId=None)
        with self.assertRaises(PolicyViolationError) as context:
            useCase.execute(reference)
        self.assertIn("Publíquelo primero", str(context.exception))
        self.assertEqual(embed.calls, 0)

    def testPolicyIsEnforcedBeforeCallingThePortal(self):
        for kwargs in ({"allowed": ("Otro",)}, {"allowed": None}, {"enabled": False}):
            useCase, _, embed, _, reference = buildLinkUseCase(**kwargs)
            with self.assertRaises(PolicyViolationError):
                useCase.execute(reference)
            self.assertEqual(embed.calls, 0)

    def testDeletedReportAndMissingRecipe(self):
        useCase, _, _, _, reference = buildLinkUseCase(publishedReportId="deleted")
        with self.assertRaises(SourceNotFoundError):
            useCase.execute(reference)
        useCase, _, _, _, reference = buildLinkUseCase(embedService=None)
        with self.assertRaises(ConfigurationError):
            useCase.execute(reference)

    def testObserverFailureDoesNotLoseTheLink(self):
        useCase, registry, _, _, reference = buildLinkUseCase()
        useCase.observers = [RecordingLinkObserver(fail=True)]
        self.assertTrue(useCase.execute(reference).isNewLink)
        self.assertIn("rep-1", registry.items)

    def testConcurrentRequestsCreateASingleCode(self):
        slowEmbed = FakeEmbedService()
        original = slowEmbed.createPublicLink
        slowEmbed.createPublicLink = lambda report: (time.sleep(0.05), original(report))[1]
        useCase, _, _, _, reference = buildLinkUseCase(embedService=slowEmbed)
        results = []
        threads = [threading.Thread(target=lambda: results.append(useCase.execute(reference))) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual((slowEmbed.calls, sum(result.isNewLink for result in results)), (1, 1))


class ErrorCodeTests(unittest.TestCase):
    def testSameCodeForHttpAndJobs(self):
        from pbixpublisher.domain.errors import (
            AuthenticationError, ImportFailedError, SourceNotFoundError, errorCodeFor,
        )
        self.assertEqual(errorCodeFor(PolicyViolationError("x")), "PolicyViolation")
        self.assertEqual(errorCodeFor(SourceNotFoundError("x")), "SourceNotFound")
        self.assertEqual(errorCodeFor(ImportFailedError("x")), "ImportFailed")
        self.assertEqual(errorCodeFor(AuthenticationError("x")), "ServiceNotAuthenticated")
        self.assertEqual(errorCodeFor(RuntimeError("x")), "Unexpected")



class LinkCheckEmbedService(FakeEmbedService):
    """Simula la verificación de vigencia: active = True | False | None | Exception."""

    def __init__(self, active):
        super().__init__()
        self.active, self.checks = active, 0

    def isLinkActive(self, report, link):
        self.checks += 1
        if isinstance(self.active, Exception):
            raise self.active
        return self.active


class StaleLinkTests(unittest.TestCase):
    def setUp(self):
        self.oldLink = PublicEmbedLink("rep-1", "https://app.powerbi.com/view?r=viejo", "<iframe/>", datetime(2026, 1, 1))

    def testDeletedLinkIsReplacedAndReported(self):
        embed = LinkCheckEmbedService(False)
        useCase, registry, _, observer, reference = buildLinkUseCase(embedService=embed)
        registry.items["rep-1"] = self.oldLink
        with self.assertLogs("pbixpublisher.application.create_public_link", "WARNING"):
            result = useCase.execute(reference)
        self.assertEqual((result.isNewLink, result.replacedLink, embed.calls), (True, self.oldLink, 1))
        self.assertEqual(registry.items["rep-1"], result.link)

    def testUnverifiableLinkIsKept(self):
        for active in (None, True, RuntimeError("portal caído")):
            embed = LinkCheckEmbedService(active)
            useCase, registry, _, _, reference = buildLinkUseCase(embedService=embed)
            registry.items["rep-1"] = self.oldLink
            result = useCase.execute(reference)
            self.assertEqual((result.isNewLink, result.link, embed.calls), (False, self.oldLink, 0), active)

    def testWithoutRecipeTheRegisteredLinkIsReturnedUnchecked(self):
        useCase, registry, _, _, reference = buildLinkUseCase(embedService=None)
        registry.items["rep-1"] = self.oldLink
        self.assertEqual(useCase.execute(reference).link, self.oldLink)

    def testConsultationReportsStaleLinks(self):
        for active, expected in ((False, (None, True)), (None, ("link", False)), (True, ("link", False))):
            useCase, registry, _, _, _ = buildLinkUseCase(embedService=LinkCheckEmbedService(active))
            registry.items["rep-1"] = self.oldLink
            link, isStale = useCase.findRegisteredLink("rep-1")
            self.assertEqual((link and "link", isStale), expected, active)
        self.assertEqual(useCase.findRegisteredLink("otro"), (None, False))

if __name__ == "__main__":
    unittest.main()
