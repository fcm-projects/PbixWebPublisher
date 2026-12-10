"""Adaptador de la API oficial: Imports - Post Import In Group.

Dos rutas según el tamaño del archivo:
- Menos de 1 GB: envío multipart por partes (el archivo no se carga en memoria).
- 1 GB o más (hasta 10 GB): ubicación temporal de carga + importación con fileUrl.
  Microsoft la documenta para áreas de trabajo en capacidad Premium; en áreas de trabajo
  Premium por usuario (PPU) debe validarse con una prueba real.
"""
from __future__ import annotations

import time
from dataclasses import replace

from requests_toolbelt import MultipartEncoder

from ...domain.errors import ImportFailedError, SourceNotFoundError
from ...domain.models import PbixPackage, PublishedReport
from ...domain.ports import IReportPublisher
from ..http.authorized_http_client import ExternalApiError
from .blob_uploader import BlobBlockUploader
from .http_client import PowerBiHttpClient

LARGE_FILE_THRESHOLD_BYTES = 1024 * 1024 * 1024
UPLOAD_TIMEOUT_SECONDS = 3600


class ClosableMultipartEncoder(MultipartEncoder):
    """MultipartEncoder que cierra el archivo al terminar cada intento de envío."""

    def __init__(self, fields: dict, fileHandle) -> None:
        super().__init__(fields)
        self._fileHandle = fileHandle

    def close(self) -> None:
        self._fileHandle.close()


class PowerBiImportPublisher(IReportPublisher):
    """Publica con nameConflict=CreateOrOverwrite: crea el reporte si no existe y,
    si existe, lo reemplaza conservando su ID (y por tanto su enlace público)."""

    def __init__(self, httpClient: PowerBiHttpClient, blobUploader: BlobBlockUploader | None = None,
                 pollIntervalSeconds: float = 5.0, timeoutSeconds: float = 3600.0,
                 largeFileThresholdBytes: int = LARGE_FILE_THRESHOLD_BYTES) -> None:
        self.httpClient = httpClient
        self.blobUploader = blobUploader or BlobBlockUploader()
        self.pollIntervalSeconds = pollIntervalSeconds
        self.timeoutSeconds = timeoutSeconds
        self.largeFileThresholdBytes = largeFileThresholdBytes

    def publish(self, package: PbixPackage, workspaceId: str, folderId: str | None = None) -> PublishedReport:
        params = {"datasetDisplayName": package.displayName, "nameConflict": "CreateOrOverwrite"}
        if folderId:
            # Carpeta del área dentro del área de trabajo (ID de carpeta de Fabric, no el de la URL).
            params["subfolderObjectId"] = folderId
        if package.sizeBytes >= self.largeFileThresholdBytes:
            importId = self._importLargeFile(package, workspaceId, params)
        else:
            importId = self._importMultipart(package, workspaceId, params)
        report = self._waitForImport(workspaceId, importId, package.displayName)
        return replace(report, folderId=folderId)

    def _importMultipart(self, package: PbixPackage, workspaceId: str, params: dict) -> str:
        def bodyFactory():
            fileHandle = open(package.filePath, "rb")
            encoder = ClosableMultipartEncoder(
                {"file": (package.fileName, fileHandle, "application/octet-stream")}, fileHandle,
            )
            return encoder, {"Content-Type": encoder.content_type}

        response = self.httpClient.request(
            "POST", f"/groups/{workspaceId}/imports", params=params,
            bodyFactory=bodyFactory, timeoutSeconds=UPLOAD_TIMEOUT_SECONDS,
        )
        return response.json()["id"]

    def _importLargeFile(self, package: PbixPackage, workspaceId: str, params: dict) -> str:
        self._ensureCapacityWorkspace(workspaceId, package)
        location = self.httpClient.request(
            "POST", f"/groups/{workspaceId}/imports/createTemporaryUploadLocation",
        ).json()
        sasUrl = location["url"]
        self.blobUploader.upload(sasUrl, package.filePath)
        response = self.httpClient.request(
            "POST", f"/groups/{workspaceId}/imports", params=params, json={"fileUrl": sasUrl},
        )
        return response.json()["id"]

    def _ensureCapacityWorkspace(self, workspaceId: str, package: PbixPackage) -> None:
        groups = self.httpClient.request(
            "GET", "/groups", params={"$filter": f"id eq '{workspaceId}'"},
        ).json().get("value", [])
        if groups and groups[0].get("isOnDedicatedCapacity") is False:
            raise ImportFailedError(
                f"'{package.fileName}' pesa {package.sizeMb:,.0f} MB y el área de trabajo "
                f"'{groups[0].get('name', workspaceId)}' no está en capacidad Premium/Fabric ni PPU. "
                "Los archivos de 1 GB o más requieren una de esas capacidades."
            )

    def _waitForImport(self, workspaceId: str, importId: str, displayName: str) -> PublishedReport:
        deadline = time.monotonic() + self.timeoutSeconds
        while True:
            data = self.httpClient.request("GET", f"/groups/{workspaceId}/imports/{importId}").json()
            state = data.get("importState")
            if state == "Succeeded":
                return self._toPublishedReport(workspaceId, data, displayName)
            if state == "Failed":
                raise ImportFailedError(f"La importación {importId} falló: {data.get('error') or data}")
            if time.monotonic() > deadline:
                raise ImportFailedError(
                    f"La importación {importId} no terminó en {self.timeoutSeconds:.0f} s (estado: {state})."
                )
            time.sleep(self.pollIntervalSeconds)

    def getReport(self, workspaceId: str, reportId: str) -> PublishedReport:
        try:
            data = self.httpClient.request("GET", f"/groups/{workspaceId}/reports/{reportId}").json()
        except ExternalApiError as error:
            if error.statusCode == 404:
                raise SourceNotFoundError(
                    f"El informe {reportId} ya no existe en el área de trabajo; vuelva a publicar el archivo."
                ) from error
            raise
        return PublishedReport(
            workspaceId=workspaceId,
            reportId=data["id"],
            datasetId=data.get("datasetId"),
            reportName=data.get("name", ""),
            webUrl=data.get("webUrl"),
        )

    @staticmethod
    def _toPublishedReport(workspaceId: str, data: dict, displayName: str) -> PublishedReport:
        reports = data.get("reports") or []
        if not reports:
            raise ImportFailedError("La importación terminó, pero no devolvió ningún reporte.")
        report = reports[0]
        datasets = data.get("datasets") or []
        return PublishedReport(
            workspaceId=workspaceId,
            reportId=report["id"],
            datasetId=datasets[0]["id"] if datasets else None,
            reportName=report.get("name", displayName),
            webUrl=report.get("webUrl"),
        )
