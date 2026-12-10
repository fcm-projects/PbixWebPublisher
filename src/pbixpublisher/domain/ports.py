"""Puertos (contratos) que la capa de aplicación necesita.

La infraestructura los implementa; la aplicación solo conoce estas interfaces.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from .models import (
    FileReference, JobStatus, PbixPackage, PublicationJob, PublicEmbedLink, PublicLinkResult, PublishedReport,
    SourceFile,
)


class ISourceFileRepository(ABC):
    """Localiza y descarga los .pbix referenciados en una solicitud (SharePoint)."""

    @abstractmethod
    def resolve(self, reference: FileReference) -> SourceFile: ...

    @abstractmethod
    def download(self, sourceFile: SourceFile, targetDir: Path) -> Path: ...


class IJobStore(ABC):
    """Persistencia de los trabajos de publicación (sobrevive a reinicios del servicio)."""

    @abstractmethod
    def add(self, job: PublicationJob) -> None: ...

    @abstractmethod
    def get(self, jobId: str) -> PublicationJob | None: ...

    @abstractmethod
    def update(self, job: PublicationJob) -> None: ...

    @abstractmethod
    def findActive(self, itemId: str, contentTag: str) -> PublicationJob | None: ...

    @abstractmethod
    def listRecent(self, limit: int = 50, status: JobStatus | None = None) -> list[PublicationJob]: ...

    @abstractmethod
    def listUnfinished(self) -> list[PublicationJob]: ...


class IJobObserver(ABC):
    """Reacciona al ciclo de vida de un trabajo (escritura en SharePoint, historial, callback)."""

    def onJobStarted(self, job: PublicationJob) -> None:  # opcional
        return None

    @abstractmethod
    def onJobFinished(self, job: PublicationJob) -> None: ...


class IReportPublisher(ABC):
    """Sube un .pbix a un área de trabajo (opcionalmente a una carpeta) y devuelve el reporte resultante."""

    @abstractmethod
    def publish(self, package: PbixPackage, workspaceId: str, folderId: str | None = None) -> PublishedReport: ...

    @abstractmethod
    def getReport(self, workspaceId: str, reportId: str) -> PublishedReport:
        """Informe existente en el área de trabajo; SourceNotFoundError si ya no existe."""


class IWorkspaceFolderService(ABC):
    """Carpetas del área de trabajo de Power BI y ubicación de sus elementos."""

    @abstractmethod
    def findFolderId(self, workspaceId: str, folderName: str) -> str | None:
        """ID de la carpeta de primer nivel con ese nombre (sin distinguir mayúsculas) o None."""

    @abstractmethod
    def createFolder(self, workspaceId: str, folderName: str) -> str:
        """Crea la carpeta de primer nivel (o devuelve la existente) y retorna su ID."""

    @abstractmethod
    def findItemFolders(self, workspaceId: str, displayName: str) -> list[str | None]:
        """Carpetas donde hay informes o modelos semánticos con ese nombre (None = raíz del área)."""


class IPublicEmbedService(ABC):
    """Genera el enlace público (Publish to web) de un reporte."""

    @abstractmethod
    def createPublicLink(self, report: PublishedReport) -> PublicEmbedLink: ...

    def isLinkActive(self, report: PublishedReport, link: PublicEmbedLink) -> bool | None:
        """True: el código sigue activo; False: fue eliminado o desactivado en Power BI;
        None: no se pudo verificar (se conserva el enlace registrado)."""
        return None


class IEmbedRegistry(ABC):
    """Registro de enlaces públicos ya generados (uno por reporte)."""

    @abstractmethod
    def findByReportId(self, reportId: str) -> PublicEmbedLink | None: ...

    @abstractmethod
    def save(self, report: PublishedReport, link: PublicEmbedLink) -> None:
        """Registra el enlace del informe; si ya tenía uno, lo reemplaza."""


class IPublicLinkObserver(ABC):
    """Se notifica cuando se genera o reutiliza el enlace público de un archivo (p. ej. escribirlo en SharePoint)."""

    @abstractmethod
    def onPublicLink(self, sourceFile: SourceFile, result: PublicLinkResult) -> None: ...
