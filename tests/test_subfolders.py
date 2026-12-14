"""Réplica de subcarpetas de SharePoint en Power BI (sharePoint.mirrorSubfolders)."""
import unittest
from dataclasses import replace

from pbixpublisher.application.publish_report import PublishReportUseCase
from pbixpublisher.domain.errors import PolicyViolationError
from pbixpublisher.domain.policies import PublicationPolicy
from pbixpublisher.infrastructure.sharepoint.file_repository import folderPathFromParentPath

from fakes import FakeFolderService
from test_use_cases import DEFAULT_WORKSPACE, FakePublisher, MemoryRegistry, makePackage


def build(folders, mirror=True):
    publisher = FakePublisher()
    useCase = PublishReportUseCase(publisher, MemoryRegistry(), PublicationPolicy(allowedReportNames=("Ventas",)),
                                   DEFAULT_WORKSPACE, folderService=folders, mirrorSubfolders=mirror)
    return useCase, publisher


def nested(name="Ventas.pbix"):
    return replace(makePackage(name), targetSubfolders=("Operaciones Comerciales",))


class FolderPathTests(unittest.TestCase):
    def testReadsTheWholePath(self):
        self.assertEqual(folderPathFromParentPath("/drives/b!x/root:/Comercial/Operaciones%20Comerciales"),
                         ("Comercial", "Operaciones Comerciales"))
        self.assertEqual(folderPathFromParentPath("/drives/b!x/root:"), ())


class MirrorSubfoldersTests(unittest.TestCase):
    def testNewReportGoesToTheSubfolderAndCreatesMissingFolders(self):
        folders = FakeFolderService()
        useCase, publisher = build(folders)
        useCase.execute(nested())
        self.assertEqual(publisher.lastFolderId, "folder-comercial/operaciones comerciales")
        self.assertEqual(folders.created, ["Comercial", "folder-comercial/operaciones comerciales"])

    def testExistingReportInTheAreaIsReplacedWhereItIs(self):
        folders = FakeFolderService({"Comercial": "F1"}, items=[("Ventas", "F1")])
        useCase, publisher = build(folders)
        useCase.execute(nested())
        self.assertEqual(publisher.lastFolderId, "F1")       # no se mueve ni se duplica
        self.assertEqual(folders.created, [])

    def testReportMovedToAnotherSubfolderOfTheAreaStaysThere(self):
        folders = FakeFolderService({"Comercial": "F1"})
        moved = folders.createChildFolder(DEFAULT_WORKSPACE, "F1", "Histórico")
        folders.items.append(("Ventas", moved))
        useCase, publisher = build(folders)
        useCase.execute(nested())
        self.assertEqual(publisher.lastFolderId, moved)

    def testReportOfAnotherAreaIsStillRejected(self):
        folders = FakeFolderService({"Comercial": "F1", "Finanzas": "F2"}, items=[("Ventas", "F2")])
        useCase, publisher = build(folders)
        with self.assertRaises(PolicyViolationError):
            useCase.execute(nested())
        self.assertEqual(publisher.calls, 0)

    def testInvalidSubfolderNameIsRejected(self):
        useCase, _ = build(FakeFolderService())
        with self.assertRaises(PolicyViolationError):
            useCase.execute(replace(makePackage(), targetSubfolders=("Ventas*2026",)))

    def testDisabledKeepsTheAreaFolderOnly(self):
        folders = FakeFolderService()
        useCase, publisher = build(folders, mirror=False)
        useCase.execute(nested())
        self.assertEqual(publisher.lastFolderId, "folder-comercial")


if __name__ == "__main__":
    unittest.main()
