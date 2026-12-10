"""Entidades del dominio: no dependen de Power BI, HTTP ni almacenamiento."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path


@dataclass(frozen=True)
class PbixPackage:
    """Archivo .pbix entregado por un área, listo para publicarse.

    filePath:          copia local del archivo; el contenido no se carga en memoria
                       (los .pbix pueden superar 1 GB).
    targetWorkspaceId: área de trabajo destino; la solución publica solo en el área central de TI,
                       por lo que normalmente es None y se usa la de la configuración.
    targetFolderName:  carpeta del área dentro del área de trabajo (espejo de su carpeta en SharePoint);
                       None publica en la raíz del área (solo para pruebas desde la línea de comandos).
    sourceItemId:      identificador del archivo en su origen (p. ej. ítem de SharePoint).
    contentTag:        versión del contenido; permite saber si el archivo cambió desde la última publicación.
    changeSummary:     resumen del cambio registrado por el autor, para trazabilidad.
    """

    fileName: str
    displayName: str
    filePath: Path
    sourceUri: str
    targetWorkspaceId: str | None = None
    sourceItemId: str | None = None
    contentTag: str | None = None
    changeSummary: str | None = None
    targetFolderName: str | None = None

    @property
    def sizeBytes(self) -> int:
        return Path(self.filePath).stat().st_size

    @property
    def sizeMb(self) -> float:
        return self.sizeBytes / (1024 * 1024)


@dataclass(frozen=True)
class PublishedReport:
    """Reporte ya existente en un área de trabajo de Power BI."""

    workspaceId: str
    reportId: str
    datasetId: str | None
    reportName: str
    webUrl: str | None = None
    folderId: str | None = None


@dataclass(frozen=True)
class PublicEmbedLink:
    """Enlace público (Publish to web) asociado a un reporte."""

    reportId: str
    url: str
    iframeHtml: str
    createdAt: datetime


@dataclass(frozen=True)
class PublicationResult:
    """Resultado de publicar un .pbix en el área de trabajo.

    existingLink: enlace público ya registrado para el informe (la republicación conserva el ID del
                  informe, por lo que el enlace sigue vigente). La publicación nunca crea enlaces.
    """

    report: PublishedReport
    existingLink: PublicEmbedLink | None = None


@dataclass(frozen=True)
class PublicLinkResult:
    """Resultado de generar o reutilizar el enlace público de un informe ya publicado."""

    report: PublishedReport
    link: PublicEmbedLink
    isNewLink: bool
    replacedLink: PublicEmbedLink | None = None  # enlace registrado que ya no existía en Power BI


# --------------------------------------------------------------------------- trabajos


class JobStatus(str, Enum):
    QUEUED = "Queued"
    RUNNING = "Running"
    SUCCEEDED = "Succeeded"
    FAILED = "Failed"

    @property
    def isFinal(self) -> bool:
        return self in (JobStatus.SUCCEEDED, JobStatus.FAILED)


@dataclass(frozen=True)
class FileReference:
    """Cómo identifica el cliente el .pbix en SharePoint (basta uno de los tres identificadores).

    listItemId:  ID del elemento en la biblioteca (el que entregan los desencadenadores de SharePoint).
    driveItemId: ID del archivo en Microsoft Graph.
    filePath:    ruta dentro de la biblioteca, p. ej. "Comercial/Ventas.pbix".
    siteUrl / libraryName: si se omiten, se usan los de la configuración.
    """

    siteUrl: str | None = None
    libraryName: str | None = None
    listItemId: int | None = None
    driveItemId: str | None = None
    filePath: str | None = None

    def hasIdentifier(self) -> bool:
        return any(value not in (None, "") for value in (self.listItemId, self.driveItemId, self.filePath))

    def describe(self) -> str:
        if self.listItemId is not None:
            return f"elemento {self.listItemId}"
        if self.driveItemId:
            return f"archivo {self.driveItemId}"
        return f"ruta '{self.filePath}'"


@dataclass(frozen=True)
class PublicationRequest:
    """workspaceId se conserva por compatibilidad: si se envía, debe ser el área central de TI."""

    reference: FileReference
    workspaceId: str | None = None
    changeSummary: str | None = None
    requestedBy: str | None = None
    callbackUrl: str | None = None


@dataclass(frozen=True)
class SourceFile:
    """Archivo .pbix ya localizado en SharePoint (todavía sin descargar).

    areaFolder: carpeta de primer nivel de la biblioteca que contiene el archivo (la carpeta del área);
                None si el archivo está en la raíz de la biblioteca.
    """

    siteUrl: str
    libraryName: str
    driveId: str
    itemId: str
    fileName: str
    sizeBytes: int
    contentTag: str
    webUrl: str
    listItemId: str | None = None
    areaFolder: str | None = None
    publishedReportId: str | None = None  # columna del archivo escrita por una publicación anterior

    @property
    def displayName(self) -> str:
        return self.fileName.rsplit(".", 1)[0]

    @property
    def sizeMb(self) -> float:
        return self.sizeBytes / (1024 * 1024)


@dataclass
class PublicationJob:
    jobId: str
    status: JobStatus
    request: PublicationRequest
    sourceFile: SourceFile
    targetWorkspaceId: str
    createdAt: datetime
    startedAt: datetime | None = None
    finishedAt: datetime | None = None
    attempts: int = 0
    reportId: str | None = None
    reportName: str | None = None
    datasetId: str | None = None
    reportWebUrl: str | None = None
    publicUrl: str | None = None   # enlace público vigente, si el informe ya tenía uno
    iframeHtml: str | None = None
    errorCode: str | None = None
    errorMessage: str | None = None

    def applyResult(self, result: PublicationResult) -> None:
        self.reportId = result.report.reportId
        self.reportName = result.report.reportName
        self.datasetId = result.report.datasetId
        self.reportWebUrl = result.report.webUrl
        self.publicUrl = result.existingLink.url if result.existingLink else None
        self.iframeHtml = result.existingLink.iframeHtml if result.existingLink else None
