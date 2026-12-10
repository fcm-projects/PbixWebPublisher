"""Contratos de entrada y salida de la API (también generan la documentación OpenAPI)."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field
from pydantic.json_schema import SkipJsonSchema

from ..domain.errors import InvalidRequestError
from ..domain.models import FileReference, PublicationJob, PublicationRequest, PublicEmbedLink, PublicLinkResult


class FileReferenceModel(BaseModel):
    """Archivo .pbix en SharePoint. Indique al menos uno de listItemId, driveItemId o filePath."""
    model_config = {"json_schema_extra": {"examples": [{"filePath": "Finanzas/Informe de prueba.pbix"}, {"listItemId": 128}]}}

    siteUrl: str | None = Field(None, description="URL del sitio; si se omite, la configurada.")
    libraryName: str | None = Field(None, description="Biblioteca de documentos; si se omite, la configurada.")
    listItemId: int | None = Field(None, description="ID del elemento en la biblioteca (desencadenadores de SharePoint).")
    driveItemId: str | None = Field(None, description="ID del archivo en Microsoft Graph.")
    filePath: str | None = Field(None, description="Ruta dentro de la biblioteca, p. ej. 'Comercial/Ventas.pbix'.")


class PublicationRequestModel(BaseModel):
    """Solicitud de publicación de un .pbix de SharePoint en el área de trabajo central."""
    model_config = {"json_schema_extra": {"examples": [
        {"file": {"filePath": "Finanzas/Informe de prueba.pbix"}, "changeSummary": "Nueva medida de margen"}]}}

    file: FileReferenceModel = Field(description="Archivo a publicar.")
    workspaceId: str | None = Field(None, description="Opcional: siempre se publica en el área central de TI. Si se envía, debe coincidir con ella.")
    changeSummary: str | None = Field(None, max_length=1000, description="Resumen del cambio; queda en el historial.")
    requestedBy: str | None = Field(None, max_length=200, description="Usuario que solicita; si se omite, la identidad del token.")
    callbackUrl: str | None = Field(None, description="URL HTTPS a la que se avisará al terminar (host permitido).")
    # Campo no admitido (no aparece en la documentación). Se lee solo para orientar a quien lo envíe:
    # con true se rechaza la solicitud; con false o sin valor equivale a lo que la API hace (solo publicar).
    makePublic: SkipJsonSchema[bool | None] = None

    def toDomain(self, defaultRequester: str) -> PublicationRequest:
        if self.makePublic:
            raise InvalidRequestError(
                "makePublic no se admite: esta operación solo publica en el área de trabajo. "
                "Para generar el enlace público, use POST /api/v1/public-links con el mismo archivo "
                "cuando la publicación termine."
            )
        return PublicationRequest(
            reference=FileReference(**self.file.model_dump()),
            workspaceId=self.workspaceId,
            changeSummary=self.changeSummary,
            requestedBy=self.requestedBy or defaultRequester,
            callbackUrl=self.callbackUrl,
        )


class JobFileModel(BaseModel):
    """Archivo de origen del trabajo."""
    name: str = Field(description="Nombre del archivo, con extensión.")
    folder: str | None = Field(None, description="Carpeta del área (SharePoint y Power BI).")
    sizeMb: float = Field(description="Tamaño en MB, con dos decimales.")
    webUrl: str = Field(description="Dirección del archivo en SharePoint.")
    itemId: str = Field(description="ID del archivo en Microsoft Graph.")


class JobResultModel(BaseModel):
    """Informe publicado. Presente solo cuando el trabajo terminó con éxito."""
    reportId: str | None = Field(description="ID del informe en Power BI.")
    reportName: str | None = Field(description="Nombre del informe (archivo sin .pbix).")
    reportWebUrl: str | None = Field(description="Dirección interna del informe en Power BI.")
    publicUrl: str | None = Field(None, description="Enlace público vigente, si el informe ya tenía uno (se genera con /public-links).")
    iframeHtml: str | None = Field(description="Código para insertar, junto con publicUrl.")


class JobErrorModel(BaseModel):
    """Error del trabajo. Presente solo cuando terminó en Failed."""
    code: str | None = Field(description="Código estable del catálogo de errores.")
    message: str | None = Field(description="Descripción en español, sin secretos.")


class JobLinksModel(BaseModel):
    """Direcciones para seguir el trabajo."""
    self: str = Field(description="Consulta del trabajo (GetPublication).")
    operation: str = Field(description="Espera del resultado (GetPublicationOperation); la misma del encabezado Location.")


class JobModel(BaseModel):
    """Trabajo de publicación."""
    jobId: str = Field(description="Número de seguimiento del trabajo.")
    status: str = Field(description="Queued, Running, Succeeded o Failed.")
    isFinal: bool = Field(description="true si el trabajo terminó (Succeeded o Failed).")
    isDuplicate: bool = Field(False, description="true si la solicitud reutilizó un trabajo activo del mismo archivo.")
    createdAt: datetime = Field(description="Recepción de la solicitud (UTC).")
    startedAt: datetime | None = Field(description="Inicio del proceso (UTC); vacío mientras está en cola.")
    finishedAt: datetime | None = Field(description="Fin del proceso (UTC); vacío mientras no termina.")
    attempts: int = Field(description="Intentos de proceso; más de 1 si el servicio se reinició durante el trabajo.")
    workspaceId: str = Field(description="Área de trabajo destino (la central).")
    requestedBy: str | None = Field(description="Quién solicitó la publicación.")
    file: JobFileModel
    result: JobResultModel | None = Field(description="Informe publicado; vacío hasta que el trabajo termina con éxito.")
    error: JobErrorModel | None = Field(description="Error; vacío salvo que el trabajo termine en Failed.")
    links: JobLinksModel


class JobListModel(BaseModel):
    """Lista de trabajos, del más reciente al más antiguo."""
    count: int = Field(description="Cantidad de trabajos devueltos.")
    items: list[JobModel]


class SessionStatusModel(BaseModel):
    name: str = Field(description="principal (publicación, SharePoint, Fabric) o portal (enlaces públicos).")
    description: str = Field(description="Para qué se usa la sesión.")
    status: str = Field(description="ok, expired (requiere iniciar sesión) o error (no se pudo verificar).")
    loginCommand: str | None = Field(None, description="Comando que debe ejecutarse en el servidor si la sesión venció.")
    message: str | None = None


class HealthModel(BaseModel):
    """Estado del servicio."""
    status: str = Field(description="ok, o degraded si alguna sesión no está vigente.")
    version: str = Field(description="Versión instalada de la API.")
    pendingJobs: int = Field(description="Trabajos en cola o en proceso.")
    jobsByStatus: dict[str, int] = Field(description="Cantidad de trabajos por estado; solo aparecen los estados con trabajos.")
    sessions: list[SessionStatusModel] = Field(default_factory=list)


def toJobModel(job: PublicationJob, isDuplicate: bool = False, baseUrl: str = "") -> JobModel:
    selfUrl = f"{baseUrl}/api/v1/publications/{job.jobId}"
    return JobModel(
        jobId=job.jobId,
        status=job.status.value,
        isFinal=job.status.isFinal,
        isDuplicate=isDuplicate,
        createdAt=job.createdAt,
        startedAt=job.startedAt,
        finishedAt=job.finishedAt,
        attempts=job.attempts,
        workspaceId=job.targetWorkspaceId,
        requestedBy=job.request.requestedBy,
        file=JobFileModel(name=job.sourceFile.fileName, folder=job.sourceFile.areaFolder, sizeMb=round(job.sourceFile.sizeMb, 2),
                          webUrl=job.sourceFile.webUrl, itemId=job.sourceFile.itemId),
        result=JobResultModel(
            reportId=job.reportId, reportName=job.reportName, reportWebUrl=job.reportWebUrl,
            publicUrl=job.publicUrl, iframeHtml=job.iframeHtml,
        ) if job.reportId else None,
        error=JobErrorModel(code=job.errorCode, message=job.errorMessage) if job.errorCode else None,
        links=JobLinksModel(self=selfUrl, operation=f"{selfUrl}/operation"),
    )


class PublicLinkRequestModel(BaseModel):
    """Solicitud de enlace público de un archivo ya publicado."""
    model_config = {"json_schema_extra": {"examples": [{"file": {"filePath": "Finanzas/Informe de prueba.pbix"}}]}}

    file: FileReferenceModel = Field(description="Archivo ya publicado; la API toma el ID del informe de su columna.")

    def toReference(self) -> FileReference:
        return FileReference(**self.file.model_dump())


class PublicLinkModel(BaseModel):
    """Enlace público generado o reutilizado."""
    reportId: str = Field(description="ID del informe en Power BI.")
    reportName: str = Field(description="Nombre del informe.")
    reportWebUrl: str | None = Field(description="Dirección interna del informe en Power BI.")
    publicUrl: str = Field(description="Enlace público: cualquiera que lo tenga ve el informe sin iniciar sesión.")
    iframeHtml: str = Field(description="Código para insertar el informe en una página.")
    isNewLink: bool = Field(description="true si se creó en esta solicitud; false si ya existía.")
    createdAt: datetime = Field(description="Creación del enlace (UTC).")
    replacedUrl: str | None = Field(None, description="Enlace registrado anteriormente que ya no existía en Power BI "
                                                      "(eliminado o desactivado) y fue reemplazado por publicUrl.")


def toPublicLinkModel(result: PublicLinkResult) -> PublicLinkModel:
    return PublicLinkModel(
        reportId=result.report.reportId, reportName=result.report.reportName, reportWebUrl=result.report.webUrl,
        publicUrl=result.link.url, iframeHtml=result.link.iframeHtml, isNewLink=result.isNewLink,
        createdAt=result.link.createdAt, replacedUrl=result.replacedLink.url if result.replacedLink else None,
    )


class RegisteredLinkModel(BaseModel):
    """Enlace público registrado de un informe."""
    reportId: str = Field(description="ID del informe en Power BI.")
    publicUrl: str = Field(description="Enlace público.")
    iframeHtml: str = Field(description="Código para insertar.")
    createdAt: datetime = Field(description="Creación del enlace (UTC).")


class ErrorDetailModel(BaseModel):
    code: str = Field(description="Código estable del catálogo de errores (p. ej. SourceNotFound).")
    message: str = Field(description="Descripción en español, sin secretos.")


class ErrorModel(BaseModel):
    """Formato de todos los errores de la API."""
    model_config = {"json_schema_extra": {"examples": [{"error": {"code": "JobNotFound", "message": "No existe el trabajo 123."}}]}}

    error: ErrorDetailModel


def toRegisteredLinkModel(link: PublicEmbedLink) -> RegisteredLinkModel:
    return RegisteredLinkModel(reportId=link.reportId, publicUrl=link.url, iframeHtml=link.iframeHtml,
                               createdAt=link.createdAt)
