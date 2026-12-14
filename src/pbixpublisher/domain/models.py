"""Entidades del dominio: no dependen de Power BI, HTTP ni almacenamiento."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class SourceKind(str, Enum):
    """Origen del .pbix; cada origen tiene su propio modo de publicación.

    SHAREPOINT:    Power BI importa el archivo desde la biblioteca de SharePoint (crea un informe nuevo).
    SHARED_FOLDER: el servicio sube el archivo de la carpeta compartida del servidor (reemplaza el informe
                   con el mismo nombre si ya existe, conservando su ID y su enlace público).
    """

    SHAREPOINT = "SharePoint"
    SHARED_FOLDER = "SharedFolder"


@dataclass(frozen=True)
class PbixPackage:
    """Archivo .pbix entregado por un área, listo para publicarse.

    sourceKind: origen del archivo; decide cómo se publica.
    filePath:   ruta local del archivo (solo carpeta compartida; el servicio lo sube a Power BI).
    siteUrl, listId, listItemId: sitio, biblioteca (ID de lista) y elemento del archivo en SharePoint
                (solo SharePoint; Power BI lo importa desde ahí sin que el servicio lo descargue).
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
    sizeBytes: int
    sourceUri: str
    siteUrl: str | None = None
    listId: str | None = None
    listItemId: str | None = None
    targetWorkspaceId: str | None = None
    sourceItemId: str | None = None
    contentTag: str | None = None
    changeSummary: str | None = None
    targetFolderName: str | None = None
    targetSubfolders: tuple[str, ...] = ()  # subcarpetas bajo la del área (solo si sharePoint.mirrorSubfolders)
    sourceKind: SourceKind = SourceKind.SHAREPOINT
    filePath: str | None = None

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

    existingLink: enlace público ya registrado para el informe publicado, si lo tiene.
                  La publicación nunca crea enlaces.
    existingReportIds: informes con el mismo nombre que ya había en el área antes de publicar.
    duplicateCreated:  True si quedó un informe nuevo junto a los que ya existían (importación desde SharePoint).
    notice:            aviso en español cuando ya existía un informe con el mismo nombre (duplicado o reemplazo).
    """

    report: PublishedReport
    existingLink: PublicEmbedLink | None = None
    existingReportIds: tuple[str, ...] = ()
    duplicateCreated: bool = False
    notice: str | None = None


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
    """workspaceId se conserva por compatibilidad: si se envía, debe ser el área central de TI.

    reference:        archivo en SharePoint (modo SharePoint).
    sharedFolderPath: ruta relativa dentro de la carpeta compartida, p. ej. "Comercial/Ventas.pbix"
                      (modo carpeta compartida; en ese caso reference queda vacía).
    """

    reference: FileReference
    workspaceId: str | None = None
    changeSummary: str | None = None
    requestedBy: str | None = None
    callbackUrl: str | None = None
    sharedFolderPath: str | None = None


@dataclass(frozen=True)
class SourceFile:
    """Archivo .pbix ya localizado en su origen (SharePoint o carpeta compartida).

    areaFolder: carpeta de primer nivel que contiene el archivo (la carpeta del área);
                None si el archivo está en la raíz de la biblioteca o de la carpeta compartida.
    En la carpeta compartida: siteUrl, libraryName, driveId y webUrl quedan vacíos; itemId es la ruta relativa
    normalizada (identifica el archivo para no encolarlo dos veces) y localPath, su ruta en el servidor.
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
    publishedReportId: str | None = None
    folderPath: tuple[str, ...] = ()       # todas las carpetas desde la raíz de la biblioteca; folderPath[0] es el área
    listId: str | None = None              # ID de la lista de SharePoint de la biblioteca (importación en Power BI)
    kind: SourceKind = SourceKind.SHAREPOINT
    localPath: str | None = None           # ruta en el servidor (solo carpeta compartida)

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
    existingReportIds: list[str] = field(default_factory=list)  # informes con el mismo nombre previos a publicar
    duplicateCreated: bool = False
    notice: str | None = None

    def applyResult(self, result: PublicationResult) -> None:
        self.reportId = result.report.reportId
        self.reportName = result.report.reportName
        self.datasetId = result.report.datasetId
        self.reportWebUrl = result.report.webUrl
        self.publicUrl = result.existingLink.url if result.existingLink else None
        self.iframeHtml = result.existingLink.iframeHtml if result.existingLink else None
        self.existingReportIds = list(result.existingReportIds)
        self.duplicateCreated = result.duplicateCreated
        self.notice = result.notice
