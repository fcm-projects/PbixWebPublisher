"""Publica un .pbix de la carpeta compartida subiéndolo a Power BI (API oficial: Imports - Post Import In Group).

Siempre con nameConflict=CreateOrOverwrite: si el informe no existe lo crea y, si existe, lo reemplaza
conservando su ID (y por tanto su enlace público), igual que «Reemplazar» en Power BI Desktop.

Dos rutas según el tamaño:
- Menos de 1 GB: envío multipart, leyendo el archivo por partes, a la URL del clúster del inquilino (la misma del
  portal web). api.powerbi.com corta a los ~4 minutos las subidas largas; el clúster no.
- 1 GB o más: ubicación temporal de carga (Azure Blob), subida por bloques e importación con fileUrl.
  Requiere un área de trabajo en capacidad Premium/Fabric o Premium por usuario.
"""
from __future__ import annotations

import logging
import time
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Callable

from ...domain.errors import ImportFailedError, PolicyViolationError, SourceNotFoundError
from ...domain.models import PbixPackage, PublishedReport
from ...domain.ports import IReportPublisher
from ..http.authorized_http_client import AuthorizedHttpClient, ExternalApiError
from .blob_uploader import BlobBlockUploader

logger = logging.getLogger(__name__)

LARGE_FILE_THRESHOLD_BYTES = 1024 * 1024 * 1024
UPLOAD_TIMEOUT_SECONDS = 3600
PUBLIC_API_PATH = "/v1.0/myorg"
DUPLICATE_MARKERS = ("DuplicatePackage", "MoreThanOneDuplicate")
READ_CHUNK_BYTES = 8 * 1024 * 1024


class MultipartFileBody:
    """Cuerpo multipart/form-data con un solo archivo, leído por partes (no se carga en memoria).

    requests toma el tamaño de __len__ y envía Content-Length, como el portal; no usa envío fragmentado."""

    def __init__(self, path: str | Path, fileName: str) -> None:
        self.boundary = f"----PbixWebPublisher{uuid.uuid4().hex}"
        safeName = fileName.replace('"', "")
        self._head = (f"--{self.boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{safeName}\"\r\n"
                      "Content-Type: application/octet-stream\r\n\r\n").encode("utf-8")
        self._tail = f"\r\n--{self.boundary}--\r\n".encode("ascii")
        self._file = open(path, "rb")
        self._size = Path(path).stat().st_size
        self._position = 0

    @property
    def contentType(self) -> str:
        return f"multipart/form-data; boundary={self.boundary}"

    def __len__(self) -> int:
        return len(self._head) + self._size + len(self._tail)

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            size = len(self)
        size = min(size, READ_CHUNK_BYTES) if size > 0 else size
        output = bytearray()
        while len(output) < size:
            chunk = self._readPart(size - len(output))
            if not chunk:
                break
            output += chunk
        return bytes(output)

    def _readPart(self, size: int) -> bytes:
        headEnd = len(self._head)
        fileEnd = headEnd + self._size
        if self._position < headEnd:
            chunk = self._head[self._position:self._position + size]
        elif self._position < fileEnd:
            chunk = self._file.read(min(size, fileEnd - self._position))
        else:
            start = self._position - fileEnd
            chunk = self._tail[start:start + size]
        self._position += len(chunk)
        return chunk

    def close(self) -> None:
        self._file.close()


class FileUploadPublisher(IReportPublisher):
    def __init__(self, apiClient: AuthorizedHttpClient, uploadClient: AuthorizedHttpClient,
                 clusterUrl: Callable[[], str], blobUploader: BlobBlockUploader | None = None,
                 pollIntervalSeconds: float = 5.0, timeoutSeconds: float = 3600.0,
                 largeFileThresholdBytes: int = LARGE_FILE_THRESHOLD_BYTES, sleep=time.sleep) -> None:
        self.apiClient = apiClient          # api.powerbi.com: estado de la importación, informes y archivos grandes
        self.uploadClient = uploadClient    # misma sesión, hacia el clúster: subida multipart (URL completa)
        self.clusterUrl = clusterUrl        # URL del clúster del inquilino (se descubre con la sesión del portal)
        self.blobUploader = blobUploader or BlobBlockUploader()
        self.pollIntervalSeconds = pollIntervalSeconds
        self.timeoutSeconds = timeoutSeconds
        self.largeFileThresholdBytes = largeFileThresholdBytes
        self.sleep = sleep

    def publish(self, package: PbixPackage, workspaceId: str, folderId: str | None = None) -> PublishedReport:
        if not package.filePath:
            raise ImportFailedError(f"'{package.fileName}' no tiene ruta local para subirlo.")
        params = {"datasetDisplayName": package.displayName, "nameConflict": "CreateOrOverwrite"}
        if folderId:
            params["subfolderObjectId"] = folderId   # carpeta del área (ID de carpeta de Fabric)
        started = time.monotonic()
        try:
            if package.sizeBytes >= self.largeFileThresholdBytes:
                importId, route = self._importLargeFile(package, workspaceId, params), "por bloques"
            else:
                importId, route = self._importMultipart(package, workspaceId, params), "al clúster"
        except ExternalApiError as error:
            raise self._translate(error, package) from error
        uploaded = time.monotonic()
        logger.info("'%s' subido a Power BI en %.0f s (subida %s); importación %s en proceso.",
                    package.fileName, uploaded - started, route, importId)
        report = self._waitForImport(workspaceId, importId, package)
        logger.info("Power BI procesó '%s' en %.0f s.", package.fileName, time.monotonic() - uploaded)
        return replace(report, folderId=folderId)

    def getReport(self, workspaceId: str, reportId: str) -> PublishedReport:
        try:
            data = self.apiClient.request("GET", f"/groups/{workspaceId}/reports/{reportId}").json()
        except ExternalApiError as error:
            if error.statusCode == 404:
                raise SourceNotFoundError(
                    f"El informe {reportId} ya no existe en el área de trabajo; vuelva a publicar el archivo."
                ) from error
            raise
        return PublishedReport(workspaceId=workspaceId, reportId=data["id"], datasetId=data.get("datasetId"),
                               reportName=data.get("name", ""), webUrl=data.get("webUrl"))

    # ------------------------------------------------------------------ subida

    def _importMultipart(self, package: PbixPackage, workspaceId: str, params: dict) -> str:
        def bodyFactory():
            body = MultipartFileBody(package.filePath, package.fileName)
            return body, {"Content-Type": body.contentType}

        url = f"{self.clusterUrl().rstrip('/')}{PUBLIC_API_PATH}/groups/{workspaceId}/imports"
        response = self.uploadClient.request("POST", url, params=params, bodyFactory=bodyFactory,
                                             timeoutSeconds=UPLOAD_TIMEOUT_SECONDS)
        return response.json()["id"]

    def _importLargeFile(self, package: PbixPackage, workspaceId: str, params: dict) -> str:
        self._ensureCapacityWorkspace(workspaceId, package)
        location = self.apiClient.request("POST", f"/groups/{workspaceId}/imports/createTemporaryUploadLocation").json()
        sasUrl = location["url"]
        started = time.monotonic()
        blocks = self.blobUploader.upload(sasUrl, package.filePath)
        logger.info("'%s': %d bloques subidos a la ubicación temporal en %.0f s; Power BI empieza a importarlo.",
                    package.fileName, blocks, time.monotonic() - started)
        # Con fileUrl, Power BI deduce el tipo por la extensión de datasetDisplayName: sin ".pbix" responde
        # 400 "illegal input". El informe resultante se llama igual, sin la extensión.
        response = self.apiClient.request("POST", f"/groups/{workspaceId}/imports",
                                          params={**params, "datasetDisplayName": package.fileName},
                                          json={"fileUrl": sasUrl})
        return response.json()["id"]

    def _ensureCapacityWorkspace(self, workspaceId: str, package: PbixPackage) -> None:
        groups = self.apiClient.request("GET", "/groups", params={"$filter": f"id eq '{workspaceId}'"}).json()
        groups = groups.get("value", [])
        if groups and groups[0].get("isOnDedicatedCapacity") is False:
            raise ImportFailedError(
                f"'{package.fileName}' pesa {package.sizeMb:,.0f} MB y el área de trabajo "
                f"'{groups[0].get('name', workspaceId)}' no está en capacidad Premium/Fabric ni PPU. "
                "Los archivos de 1 GB o más requieren una de esas capacidades."
            )

    def _waitForImport(self, workspaceId: str, importId: str, package: PbixPackage) -> PublishedReport:
        deadline = time.monotonic() + self.timeoutSeconds
        while True:
            data = self.apiClient.request("GET", f"/groups/{workspaceId}/imports/{importId}").json()
            state = data.get("importState")
            if state == "Succeeded":
                return self._toPublishedReport(workspaceId, data, package.displayName)
            if state == "Failed":
                detail = str(data.get("error") or data)
                if any(marker in detail for marker in DUPLICATE_MARKERS):
                    raise self._duplicateError(package)
                raise ImportFailedError(f"La importación {importId} de '{package.fileName}' falló: {detail}")
            if time.monotonic() > deadline:
                raise ImportFailedError(
                    f"La importación {importId} no terminó en {self.timeoutSeconds:.0f} s (estado: {state})."
                )
            self.sleep(self.pollIntervalSeconds)

    # ------------------------------------------------------------------ errores

    def _translate(self, error: ExternalApiError, package: PbixPackage) -> Exception:
        if error.statusCode == 409 or any(marker in str(error) for marker in DUPLICATE_MARKERS):
            return self._duplicateError(package)
        return error

    @staticmethod
    def _duplicateError(package: PbixPackage) -> PolicyViolationError:
        return PolicyViolationError(
            f"Hay más de un informe o modelo semántico llamado '{package.displayName}' en el área de trabajo "
            "(p. ej. creados por la publicación desde SharePoint), y Power BI no sabe cuál reemplazar. Elimine los "
            "duplicados en Power BI y deje solo el que debe reemplazarse; luego vuelva a solicitar la publicación."
        )

    @staticmethod
    def _toPublishedReport(workspaceId: str, data: dict, displayName: str) -> PublishedReport:
        reports = data.get("reports") or []
        if not reports:
            raise ImportFailedError("La importación terminó, pero no devolvió ningún informe.")
        report = reports[0]
        datasets = data.get("datasets") or []
        return PublishedReport(workspaceId=workspaceId, reportId=report["id"],
                               datasetId=datasets[0]["id"] if datasets else None,
                               reportName=report.get("name", displayName), webUrl=report.get("webUrl"))
