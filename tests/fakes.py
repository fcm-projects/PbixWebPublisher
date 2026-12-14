"""Dobles de prueba compartidos para la API y los trabajos."""
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from pbixpublisher.domain.errors import SourceNotFoundError
from pbixpublisher.domain.models import PublicEmbedLink, PublishedReport, SourceFile
from pbixpublisher.domain.ports import (
    IEmbedRegistry, IPublicEmbedService, IReportPublisher, ISourceFileRepository, IWorkspaceFolderService,
)

WORKSPACE = "11111111-2222-3333-4444-555555555555"
OTHER_WORKSPACE = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def makeSource(itemId="item-1", name="Ventas.pbix", size=100, tag="c1", folder="Comercial"):
    return SourceFile("https://contoso.sharepoint.com/sites/BI", "Reportes PBIX", "drive-1", itemId, name,
                      size, tag, f"https://x/{name}", "7", folder, listId="list-1")


class FakeFolderService(IWorkspaceFolderService):
    """Carpetas e informes del área de trabajo en memoria."""

    def __init__(self, folders=None, items=None):
        self.folders = dict(folders or {})      # nombre -> id
        self.items = list(items or [])          # (displayName, folderId | None[, reportId])
        self.created = []
        self.lock = threading.Lock()

    def findFolderId(self, workspaceId, folderName):
        with self.lock:
            for name, folderId in self.folders.items():
                if name.casefold() == folderName.casefold():
                    return folderId
            return None

    def createFolder(self, workspaceId, folderName):
        with self.lock:
            for name, folderId in self.folders.items():
                if name.casefold() == folderName.casefold():
                    return folderId
            folderId = f"folder-{folderName.casefold()}"
            self.folders[folderName] = folderId
            self.created.append(folderName)
            return folderId

    def findItemFolders(self, workspaceId, displayName):
        with self.lock:
            return [item[1] for item in self.items if item[0].casefold() == displayName.casefold()]

    def findReportIds(self, workspaceId, displayName):
        with self.lock:
            return [item[2] for item in self.items if len(item) > 2 and item[0].casefold() == displayName.casefold()]

    # Subcarpetas: (parentId, nombre) -> id
    def findChildFolderId(self, workspaceId, parentFolderId, folderName):
        with self.lock:
            for (parent, name), folderId in getattr(self, "children", {}).items():
                if parent == parentFolderId and name.casefold() == folderName.casefold():
                    return folderId
            return None

    def createChildFolder(self, workspaceId, parentFolderId, folderName):
        existing = self.findChildFolderId(workspaceId, parentFolderId, folderName)
        if existing:
            return existing
        with self.lock:
            self.children = getattr(self, "children", {})
            folderId = f"{parentFolderId}/{folderName.casefold()}"
            self.children[(parentFolderId, folderName)] = folderId
            self.created.append(folderId)
            return folderId

    def descendantFolderIds(self, workspaceId, rootFolderId):
        with self.lock:
            found, frontier = set(), {rootFolderId}
            children = getattr(self, "children", {})
            while frontier:
                nxt = {fid for (parent, _), fid in children.items() if parent in frontier}
                found |= nxt
                frontier = nxt
            return {f.lower() for f in found}


class FakeRepository(ISourceFileRepository):
    def __init__(self, files=None):
        self.files = {}  # listItemId -> SourceFile
        for listItemId, source in (files or {}).items():
            self.files[listItemId] = source
        self.lock = threading.Lock()

    def resolve(self, reference):
        source = self.files.get(reference.listItemId)
        if source is None:
            raise SourceNotFoundError(f"No se encontró el {reference.describe()}.")
        return source



class SlowPublisher(IReportPublisher):
    """Mide la concurrencia real: total, de archivos grandes y por modelo."""

    def __init__(self, delay=0.05, largeThreshold=1000, failFor=(), gate=None):
        # gate: threading.Event opcional. Si se indica, cada publicación espera la señal en lugar de un
        # tiempo fijo, para que las pruebas de concurrencia no dependan de la velocidad del equipo.
        self.delay, self.largeThreshold, self.failFor, self.gate = delay, largeThreshold, set(failFor), gate
        self.lock = threading.Lock()
        self.calls = self.active = self.activeLarge = self.maxActive = self.maxActiveLarge = 0
        self.activePerModel, self.maxActivePerModel = {}, {}

    def getReport(self, workspaceId, reportId):
        return PublishedReport(workspaceId, reportId, "ds-1", reportId.removeprefix("rep-"), "https://app/rep")

    def publish(self, package, workspaceId, folderId=None):
        self.lastFolderId = folderId
        if package.displayName in self.failFor:
            raise RuntimeError(f"Fallo simulado en {package.displayName}")
        key = (workspaceId, package.displayName)
        isLarge = package.sizeBytes >= self.largeThreshold
        with self.lock:
            self.calls += 1
            self.active += 1
            self.activeLarge += isLarge
            self.activePerModel[key] = self.activePerModel.get(key, 0) + 1
            self.maxActive = max(self.maxActive, self.active)
            self.maxActiveLarge = max(self.maxActiveLarge, self.activeLarge)
            self.maxActivePerModel[key] = max(self.maxActivePerModel.get(key, 0), self.activePerModel[key])
        if self.gate is not None:
            self.gate.wait(timeout=10)
        else:
            time.sleep(self.delay)
        with self.lock:
            self.active -= 1
            self.activeLarge -= isLarge
            self.activePerModel[key] -= 1
        return PublishedReport(workspaceId, f"rep-{package.displayName}", "ds-1", package.displayName, "https://app/rep",
                               folderId)


class FakeEmbedService(IPublicEmbedService):
    def __init__(self):
        self.calls = 0

    def createPublicLink(self, report):
        self.calls += 1
        return PublicEmbedLink(report.reportId, f"https://app.powerbi.com/view?r={report.reportId}", "<iframe/>",
                               datetime.now(timezone.utc))


class MemoryRegistry(IEmbedRegistry):
    def __init__(self):
        self.items = {}
        self.lock = threading.Lock()

    def findByReportId(self, reportId):
        with self.lock:
            return self.items.get(reportId)

    def save(self, report, link):
        with self.lock:
            self.items[report.reportId] = link


def waitUntil(predicate, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def tempDir():
    return Path(tempfile.mkdtemp())
