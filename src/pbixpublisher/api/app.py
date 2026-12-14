"""API REST de PbixWebPublisher (FastAPI).

Dos modos de publicación, uno por origen del archivo:
- POST /api/v1/sharepoint-imports:     Power BI importa el .pbix desde la biblioteca de SharePoint.
- POST /api/v1/shared-folder-uploads:  el servicio sube el .pbix de la carpeta compartida del servidor.

Patrón asíncrono (Asynchronous Request-Reply), igual en los dos modos:
1. POST de cualquiera de los modos -> 202 Accepted + Location (operación) + Retry-After.
2. GET  /api/v1/publications/{jobId}/operation -> 202 mientras está en cola o en proceso; 200 al terminar.
   Power Automate sigue este patrón automáticamente.
3. GET  /api/v1/publications/{jobId} -> 200 siempre, con el estado actual (Power Apps o bucles «Hasta que»).
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Callable

from fastapi import Depends, FastAPI, Path, Query, Request
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse

from ..application.create_public_link import CreatePublicLinkUseCase
from ..application.jobs import JobDispatcher, SubmitPublicationUseCase
from ..domain.errors import (
    AuthenticationError, ConfigurationError, EmbedCodeError, ExternalServiceError, InvalidRequestError,
    PolicyViolationError, PublisherError, SourceNotFoundError, errorCodeFor,
)
from ..domain.models import JobStatus
from ..domain.redaction import redactSecrets
from ..domain.ports import IEmbedRegistry, IJobStore
from .schemas import (
    ErrorModel, HealthModel, JobListModel, JobModel, PublicationRequestModel, PublicLinkModel, PublicLinkRequestModel,
    RegisteredLinkModel, SharedFolderUploadRequestModel, toJobModel, toPublicLinkModel, toRegisteredLinkModel,
)
from .security import (
    ApiKeyAuthenticator, AuthenticationFailed, BasicAuthenticator, EntraTokenAuthenticator, IRequestAuthenticator, Principal,
)

API_PREFIX = "/api/v1"
ERROR_STATUS = [  # el código viene de domain.errors.errorCodeFor, igual que en el resultado del trabajo
    (InvalidRequestError, 400),
    (SourceNotFoundError, 404),
    (PolicyViolationError, 422),
    (ConfigurationError, 400),
    (AuthenticationError, 503),
    (EmbedCodeError, 502),
    (ExternalServiceError, 502),
]


API_DESCRIPTION = """
Publica en el área de trabajo central de Power BI archivos .pbix y, por separado, genera su enlace público
(*Publicar en la web*). Hay dos modos, uno por origen del archivo:

| Modo | Operación | Cómo publica | Volver a publicar |
|---|---|---|---|
| **SharePoint** | `POST /api/v1/sharepoint-imports` | Power BI importa el archivo desde la biblioteca (rápido, también con archivos grandes). | Crea un informe nuevo junto al anterior. |
| **Carpeta compartida** | `POST /api/v1/shared-folder-uploads` | El servicio sube el archivo copiado en la carpeta compartida del servidor. | Reemplaza el informe y conserva su ID y su enlace público. |

**Para empezar**, revise el [portal de documentación](/docs): primeros pasos, ciclo de una publicación,
catálogo de errores y glosario. Para ejecutar llamadas, use la [consola de pruebas](/docs/consola).

## Acceso
- Solo responden los equipos autorizados (filtro de IP de la API y firewall). Una IP no autorizada recibe
  **403** `IpNotAllowed`.
- Todas las operaciones piden usuario y contraseña (**Basic**), salvo `GET /api/v1/health`. Sin credenciales
  válidas la respuesta es **401** `Unauthorized`.

## Publicación asíncrona
1. El `POST` de cualquiera de los dos modos responde de inmediato **202** con el trabajo y los encabezados `Location`
   (dirección para esperar el resultado) y `Retry-After` (segundos sugeridos).
2. La dirección de `Location` responde **202** mientras el trabajo está en cola o en proceso y **200** cuando
   termina, con `status` `Succeeded` (incluye `result`) o `Failed` (incluye `error`).
3. Power Automate hace estas esperas automáticamente.

## Errores
Todos los errores usan el formato `{"error": {"code": "...", "message": "..."}}`. El código es estable; el
mensaje puede cambiar. Si la solicitud está mal armada (por ejemplo, falta `file`), la respuesta **422**
usa en cambio el formato de validación `{"detail": [...]}`.

Fechas en formato ISO 8601 (UTC). Nombres de campos en camelCase.
"""

OPENAPI_TAGS = [
    {"name": "Servicio", "description": "Estado del servicio y de sus sesiones de Microsoft 365."},
    {"name": "Publicaciones", "description": "Publicar un .pbix en el área de trabajo central (desde SharePoint o desde la "
                                             "carpeta compartida) y seguir el trabajo."},
    {"name": "Enlaces públicos", "description": "Generar y consultar el enlace «Publicar en la web» de un informe ya publicado. "
                                                 "El enlace es público: cualquiera que lo tenga ve el informe sin iniciar sesión."},
]


def _error(description: str) -> dict:
    return {"model": ErrorModel, "description": description}


COMMON_ERRORS = {
    401: _error("`Unauthorized`: faltan el usuario y la contraseña, o no son correctos."),
    403: _error("`IpNotAllowed`: la IP de origen no está autorizada."),
    500: _error("`InternalError`: error no previsto; queda en el registro del servidor."),
}
ASYNC_HEADERS = {
    "Location": {"description": "Dirección para esperar el resultado (GetPublicationOperation).", "schema": {"type": "string"}},
    "Retry-After": {"description": "Segundos sugeridos antes de volver a consultar (30, o 60 para archivos de 1 GB o más).",
                    "schema": {"type": "integer"}},
}
SUBMIT_RESPONSES = {
    **COMMON_ERRORS,
    202: {"description": "Trabajo aceptado (`status` Queued) o repetido (`isDuplicate` true).", "headers": ASYNC_HEADERS},
    400: _error("`InvalidRequest`: falta la referencia al archivo o la ruta no es de un archivo. "
                "`Configuration`: el sitio, la biblioteca o las columnas no coinciden con la configuración."),
    404: _error("`SourceNotFound`: el archivo no existe en la biblioteca."),
    422: _error("`PolicyViolation`: no es .pbix, está vacío, supera el tamaño máximo, está fuera de una carpeta de área, "
                "indica otra área de trabajo o su nombre ya existe en otra carpeta. Una solicitud mal armada responde "
                "422 con el formato de validación `{\"detail\": [...]}`."),
    502: _error("`ExternalService`: SharePoint o Microsoft Graph respondieron con error."),
    503: _error("`ServiceNotAuthenticated`: venció la sesión de la cuenta de servicio (ejecutar `pbix login` en el servidor)."),
}
UPLOAD_RESPONSES = {
    **COMMON_ERRORS,
    202: {"description": "Trabajo aceptado (`status` Queued) o repetido (`isDuplicate` true).", "headers": ASYNC_HEADERS},
    400: _error("`InvalidRequest`: falta `filePath`, no es una ruta relativa, sale de la carpeta o no es un archivo. "
                "`Configuration`: la carpeta compartida no está configurada o no existe en el servidor."),
    404: _error("`SourceNotFound`: el archivo no existe en la carpeta compartida."),
    422: _error("`PolicyViolation`: no es .pbix, está vacío, supera el tamaño máximo, está fuera de una carpeta de área "
                "o su nombre ya existe en otra carpeta. Una solicitud mal armada responde 422 con el formato de "
                "validación `{\"detail\": [...]}`."),
}
JOB_NOT_FOUND = {404: _error("`JobNotFound`: no existe el trabajo (los terminados se conservan 90 días).")}
LINK_RESPONSES = {
    **COMMON_ERRORS,
    400: _error("`InvalidRequest`: falta la referencia al archivo. `Configuration`: receta del portal no configurada."),
    404: _error("`SourceNotFound`: el archivo no existe."),
    422: _error("`PolicyViolation`: el archivo aún no está publicado, el informe no está permitido "
                "(`policy.allowedReportNames`) o la publicación en la web está deshabilitada."),
    502: _error("`EmbedCode`: el portal de Power BI no generó el enlace."),
    503: _error("`PublicLinksUnavailable`: enlaces públicos no configurados. `ServiceNotAuthenticated`: venció la sesión "
                "del portal (`pbix login --portal`)."),
}


def securitySchemeFor(authenticator: IRequestAuthenticator) -> tuple[str, dict] | None:
    """Esquema de seguridad que se publica en /openapi.json según el modo de autenticación vigente."""
    if isinstance(authenticator, BasicAuthenticator):
        return "basicAuth", {"type": "http", "scheme": "basic",
                             "description": "Usuario y contraseña del conector (ficha de credenciales de TI)."}
    if isinstance(authenticator, ApiKeyAuthenticator):
        return "apiKey", {"type": "apiKey", "in": "header", "name": "X-Api-Key"}
    if isinstance(authenticator, EntraTokenAuthenticator):
        return "entraToken", {"type": "http", "scheme": "bearer", "bearerFormat": "JWT",
                              "description": "Token de Microsoft Entra ID con el permiso Publications.Submit."}
    return None


@dataclass
class ApiServices:
    submitUseCase: SubmitPublicationUseCase
    jobStore: IJobStore
    dispatcher: JobDispatcher
    authenticator: IRequestAuthenticator
    version: str
    publicBaseUrl: str | None = None
    retryAfterSeconds: int = 30
    largeRetryAfterSeconds: int = 60
    largeFileThresholdBytes: int = 1024 ** 3
    onStartup: Callable[[], None] | None = None
    onShutdown: Callable[[], None] | None = None
    publicLinkUseCase: CreatePublicLinkUseCase | None = None
    embedRegistry: IEmbedRegistry | None = None
    sessionMonitor: object | None = None   # SessionMonitor: estado de las sesiones en /health
    clientAllowlist: Callable | None = None  # función que devuelve la IpAllowlist vigente (filtro de IP)


def errorBody(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message}}


def removeAutomaticTitles(schema: dict) -> None:
    """Pydantic titula cada campo con su nombre capitalizado ("Workspaceid"); en los visores solo estorba.

    Se quitan los títulos de campos y parámetros; se conservan los de los modelos (FileReferenceModel, etc.).
    """
    def strip(node: object) -> None:
        if isinstance(node, dict):
            node.pop("title", None)
            for option in node.get("anyOf", []):
                strip(option)

    for model in schema.get("components", {}).get("schemas", {}).values():
        for field in model.get("properties", {}).values():
            strip(field)
    for operations in schema.get("paths", {}).values():
        for operation in operations.values():
            for parameter in operation.get("parameters", []):
                strip(parameter.get("schema"))


def createApp(services: ApiServices, enableDocs: bool = True, docsProfile: dict[str, str] | None = None) -> FastAPI:
    logger = logging.getLogger("pbixpublisher.api")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if services.onStartup:
            services.onStartup()
        yield
        if services.onShutdown:
            services.onShutdown()

    app = FastAPI(
        title="PbixWebPublisher API",
        version=services.version,
        description=API_DESCRIPTION,
        openapi_tags=OPENAPI_TAGS,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url="/openapi.json" if enableDocs else None,
    )

    def openapiWithSecurity() -> dict:
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(title=app.title, version=app.version, description=app.description,
                             routes=app.routes, tags=app.openapi_tags)
        scheme = securitySchemeFor(services.authenticator)
        if scheme:
            name, definition = scheme
            schema.setdefault("components", {})["securitySchemes"] = {name: definition}
            for path, operations in schema.get("paths", {}).items():
                for operation in operations.values():
                    operation["security"] = [] if path == f"{API_PREFIX}/health" else [{name: []}]
        removeAutomaticTitles(schema)
        app.openapi_schema = schema
        return schema

    app.openapi = openapiWithSecurity

    if enableDocs:
        from .docs_portal import mountDocsPortal

        mountDocsPortal(app, docsProfile)

    if services.clientAllowlist is not None:
        from .ip_allowlist import ClientIpFilterMiddleware

        app.add_middleware(ClientIpFilterMiddleware, allowlist=services.clientAllowlist)

    def baseUrl(request: Request) -> str:
        return (services.publicBaseUrl or str(request.base_url)).rstrip("/")

    def requirePrincipal(request: Request) -> Principal:
        return services.authenticator.authenticate(request.headers)

    def acceptedResponse(request: Request, job, isDuplicate: bool) -> JSONResponse:
        model = toJobModel(job, isDuplicate, baseUrl(request))
        retryAfter = services.largeRetryAfterSeconds if job.sourceFile.sizeBytes >= services.largeFileThresholdBytes else services.retryAfterSeconds
        return JSONResponse(
            status_code=202,
            content=model.model_dump(mode="json"),
            headers={"Location": model.links.operation, "Retry-After": str(retryAfter)},
        )

    @app.exception_handler(AuthenticationFailed)
    async def handleAuthentication(request: Request, error: AuthenticationFailed):
        headers = {"WWW-Authenticate": f'{error.challenge} realm="PbixWebPublisher"' if error.challenge == "Basic"
                   else error.challenge} if error.statusCode == 401 else None
        return JSONResponse(status_code=error.statusCode, content=errorBody("Unauthorized", error.message), headers=headers)

    @app.exception_handler(PublisherError)
    async def handlePublisherError(request: Request, error: PublisherError):
        for errorType, statusCode in ERROR_STATUS:
            if isinstance(error, errorType):
                code = errorCodeFor(error)
                if statusCode >= 500:
                    logger.error("%s: %s", code, error)
                return JSONResponse(status_code=statusCode, content=errorBody(code, redactSecrets(str(error))))
        logger.exception("Error no controlado", exc_info=error)
        return JSONResponse(status_code=500, content=errorBody("InternalError", redactSecrets(str(error))))

    @app.get(f"{API_PREFIX}/health", response_model=HealthModel, tags=["Servicio"], summary="Estado del servicio",
             operation_id="GetHealth", responses={403: COMMON_ERRORS[403]},
             description="Estado general, versión instalada, carga de trabajo y vigencia de las sesiones. "
                         "No pide contraseña; el filtro de IP sí se aplica.")
    def health() -> HealthModel:
        counts = services.jobStore.countByStatus() if hasattr(services.jobStore, "countByStatus") else {}
        from ..infrastructure.auth.session_monitor import overallStatus

        sessions = services.sessionMonitor.status() if services.sessionMonitor else []
        return HealthModel(status=overallStatus(sessions), version=services.version, sessions=sessions,
                           pendingJobs=services.dispatcher.pendingCount, jobsByStatus=counts)

    @app.post(
        f"{API_PREFIX}/sharepoint-imports", status_code=202, response_model=JobModel, tags=["Publicaciones"],
        summary="Importar un .pbix desde SharePoint", operation_id="SubmitSharePointImport",
        responses=SUBMIT_RESPONSES,
        description="Valida el archivo y encola su importación en el área de trabajo central. Responde de inmediato; "
                    "el resultado se espera en la dirección del encabezado `Location`. Power BI toma el archivo "
                    "directamente de SharePoint (el servicio no lo descarga). Volver a importar un archivo crea un "
                    "informe nuevo junto al anterior; para reemplazar, use la carpeta compartida. No genera el enlace "
                    "público.",
    )
    def submitSharePointImport(body: PublicationRequestModel, request: Request,
                               principal: Principal = Depends(requirePrincipal)):
        outcome = services.submitUseCase.execute(body.toDomain(principal.name))
        return accepted(request, outcome, principal)

    @app.post(
        f"{API_PREFIX}/shared-folder-uploads", status_code=202, response_model=JobModel, tags=["Publicaciones"],
        summary="Subir un .pbix de la carpeta compartida", operation_id="SubmitSharedFolderUpload",
        responses=UPLOAD_RESPONSES,
        description="Valida el archivo copiado en la carpeta compartida del servidor y encola su subida al área de "
                    "trabajo central. Responde de inmediato; el resultado se espera en la dirección del encabezado "
                    "`Location`. Si ya existe un informe con el mismo nombre en la carpeta del área, lo reemplaza y "
                    "conserva su ID y su enlace público. Si la copia aún no terminó, el trabajo espera a que termine. "
                    "Al publicarse con éxito, el archivo pasa a la carpeta Papelera con el prefijo de fecha "
                    "añomesdiahoraminutosegundo_ (configurable; se vacía sola a los 90 días). No genera el enlace "
                    "público.",
    )
    def submitSharedFolderUpload(body: SharedFolderUploadRequestModel, request: Request,
                                 principal: Principal = Depends(requirePrincipal)):
        outcome = services.submitUseCase.executeSharedFolder(body.toDomain(principal.name))
        return accepted(request, outcome, principal)

    def accepted(request: Request, outcome, principal: Principal) -> JSONResponse:
        logger.info("Trabajo %s %s por %s para '%s' (%s).", outcome.job.jobId,
                    "reutilizado" if outcome.isDuplicate else "creado", principal.name,
                    outcome.job.sourceFile.fileName, outcome.job.sourceFile.kind.value)
        return acceptedResponse(request, outcome.job, outcome.isDuplicate)

    @app.get(
        f"{API_PREFIX}/publications/{{jobId}}", response_model=JobModel, tags=["Publicaciones"],
        summary="Consultar el estado de una publicación", operation_id="GetPublication",
        responses={**COMMON_ERRORS, **JOB_NOT_FOUND},
        description="Devuelve el trabajo en su estado actual. Responde 200 en cualquier estado, sin esperar.",
    )
    def getPublication(jobId: Annotated[str, Path(description="Número de seguimiento del trabajo.")], request: Request, principal: Principal = Depends(requirePrincipal)):
        job = services.jobStore.get(jobId)
        if job is None:
            return JSONResponse(status_code=404, content=errorBody("JobNotFound", f"No existe el trabajo {jobId}."))
        return toJobModel(job, baseUrl=baseUrl(request))

    @app.get(
        f"{API_PREFIX}/publications/{{jobId}}/operation", response_model=JobModel, tags=["Publicaciones"],
        summary="Esperar el resultado (patrón asíncrono: 202 hasta terminar, luego 200)",
        operation_id="GetPublicationOperation",
        responses={**COMMON_ERRORS, **JOB_NOT_FOUND,
                   202: {"model": JobModel, "description": "El trabajo sigue en cola o en proceso.", "headers": ASYNC_HEADERS}},
        description="Dirección del encabezado `Location`. Responde 202 mientras el trabajo no termina y 200 al terminar. "
                    "Power Automate la usa automáticamente.",
    )
    def getPublicationOperation(jobId: Annotated[str, Path(description="Número de seguimiento del trabajo.")], request: Request, principal: Principal = Depends(requirePrincipal)):
        job = services.jobStore.get(jobId)
        if job is None:
            return JSONResponse(status_code=404, content=errorBody("JobNotFound", f"No existe el trabajo {jobId}."))
        if not job.status.isFinal:
            return acceptedResponse(request, job, False)
        return toJobModel(job, baseUrl=baseUrl(request))

    @app.get(
        f"{API_PREFIX}/publications", response_model=JobListModel, tags=["Publicaciones"],
        summary="Listar publicaciones recientes", operation_id="ListPublications",
        responses=COMMON_ERRORS,
        description="Trabajos más recientes, del más nuevo al más antiguo. Filtros opcionales: `status` y `limit` (1 a 500).",
    )
    def listPublications(request: Request, status: JobStatus | None = Query(None, description="Filtra por estado."),
                         limit: int = Query(50, ge=1, le=500, description="Cantidad máxima de trabajos (1 a 500)."), principal: Principal = Depends(requirePrincipal)):
        jobs = services.jobStore.listRecent(limit=limit, status=status)
        return JobListModel(count=len(jobs), items=[toJobModel(job, baseUrl=baseUrl(request)) for job in jobs])

    @app.post(
        f"{API_PREFIX}/public-links", response_model=PublicLinkModel, tags=["Enlaces públicos"],
        summary="Generar o reutilizar el enlace público de un archivo ya publicado", operation_id="CreatePublicLink",
        responses=LINK_RESPONSES,
        description="Genera el enlace «Publicar en la web» del informe de un archivo ya publicado. Si el informe ya tenía "
                    "un enlace vigente, lo reutiliza; si el registrado ya no existe en Power BI, crea uno nuevo e informa "
                    "el anterior en `replacedUrl`.",
    )
    def createPublicLink(body: PublicLinkRequestModel, principal: Principal = Depends(requirePrincipal)):
        if services.publicLinkUseCase is None:
            return JSONResponse(status_code=503, content=errorBody(
                "PublicLinksUnavailable", "El servicio de enlaces públicos no está configurado."))
        result = services.publicLinkUseCase.execute(body.toReference())
        logger.info("Enlace público %s por %s para '%s'.", "generado" if result.isNewLink else "reutilizado",
                    principal.name, result.report.reportName)
        return toPublicLinkModel(result)

    @app.post(
        f"{API_PREFIX}/public-links/{{reportId}}", response_model=PublicLinkModel, tags=["Enlaces públicos"],
        summary="Generar o reutilizar el enlace público de un informe por su ID", operation_id="CreateReportPublicLink",
        responses={**LINK_RESPONSES,
                   400: _error("`InvalidRequest`: falta el ID del informe. `Configuration`: receta del portal no configurada."),
                   404: _error("`SourceNotFound`: el informe no existe en el área de trabajo.")},
        description="Igual que `POST /api/v1/public-links`, pero identifica el informe por su ID (el `result.reportId` "
                    "del trabajo). Es la forma de pedir el enlace de lo publicado desde la carpeta compartida, que no "
                    "tiene columna de SharePoint donde quede registrado el informe.",
    )
    def createReportPublicLink(reportId: Annotated[str, Path(description="ID del informe en Power BI.")],
                               principal: Principal = Depends(requirePrincipal)):
        if services.publicLinkUseCase is None:
            return JSONResponse(status_code=503, content=errorBody(
                "PublicLinksUnavailable", "El servicio de enlaces públicos no está configurado."))
        result = services.publicLinkUseCase.executeForReport(reportId)
        logger.info("Enlace público %s por %s para '%s'.", "generado" if result.isNewLink else "reutilizado",
                    principal.name, result.report.reportName)
        return toPublicLinkModel(result)

    @app.get(
        f"{API_PREFIX}/public-links/{{reportId}}", response_model=RegisteredLinkModel, tags=["Enlaces públicos"],
        summary="Consultar el enlace público registrado de un informe", operation_id="GetPublicLink",
        responses={**COMMON_ERRORS,
                   404: _error("`PublicLinkNotFound`: el informe no tiene enlace, o el registrado ya no existe en Power BI.")},
        description="Devuelve el enlace registrado sin crear nada; antes confirma con el portal que siga activo.",
    )
    def getPublicLink(reportId: Annotated[str, Path(description="ID del informe en Power BI.")], principal: Principal = Depends(requirePrincipal)):
        if services.publicLinkUseCase is not None:
            link, isStale = services.publicLinkUseCase.findRegisteredLink(reportId)
            if isStale:
                return JSONResponse(status_code=404, content=errorBody(
                    "PublicLinkNotFound", f"El enlace registrado del informe {reportId} ya no existe en Power BI "
                    "(fue eliminado o desactivado). Solicite uno nuevo con POST /api/v1/public-links (archivo de SharePoint) "
                    "o POST /api/v1/public-links/{reportId} (publicado desde la carpeta compartida)."))
        else:
            link = services.embedRegistry.findByReportId(reportId) if services.embedRegistry else None
        if link is None:
            return JSONResponse(status_code=404, content=errorBody(
                "PublicLinkNotFound", f"El informe {reportId} no tiene enlace público registrado."))
        return toRegisteredLinkModel(link)

    return app
