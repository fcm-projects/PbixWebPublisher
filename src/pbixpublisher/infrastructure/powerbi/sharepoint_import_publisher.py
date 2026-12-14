"""Publica un .pbix pidiendo a Power BI que lo importe directamente desde SharePoint.

Reproduce lo que hace el portal con "Importar > Informe > SharePoint": el servicio no descarga ni sube
el archivo; solo indica a Power BI el sitio, la biblioteca y el elemento, y Power BI lo toma de SharePoint.

Pasos (API interna del portal, con la sesión del portal; mismo tratamiento que la receta de enlaces):
  1. URL del clúster del inquilino (spglobalservice/GetOrInsertClusterUrisByTenantLocation).
  2. IDs internos (numéricos) del área de trabajo y de la carpeta destino (metadata/groupmetadata).
  3. providers/pbi/configureWithUrl: Power BI lee el archivo de SharePoint y lo procesa.
  4. content/providers/7/configuration: registra el informe y el modelo en la carpeta destino.
  5. metadata/packages/{id}: ID del informe creado; sus datos se leen en la API oficial.

Cada importación crea un informe nuevo: el tratamiento de informes ya existentes con el mismo nombre
se resolverá en una pieza aparte.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

from ...domain.errors import ImportFailedError, SourceNotFoundError
from ...domain.models import PbixPackage, PublishedReport
from ...domain.ports import IReportPublisher
from ..http.authorized_http_client import AuthorizedHttpClient, ExternalApiError

logger = logging.getLogger(__name__)

CLUSTER_DISCOVERY_URL = "https://api.powerbi.com/spglobalservice/GetOrInsertClusterUrisByTenantLocation"
SHAREPOINT_STORAGE_PROVIDER = 3        # SharePoint / OneDrive para el trabajo
PBIX_CONTENT_PROVIDER = 7              # contenido .pbix
# Sin Accept, el clúster responde en XML; el portal pide JSON como el navegador.
PORTAL_HEADERS = {"X-PowerBI-HostEnv": "Power BI Web App", "Accept": "application/json, text/plain, */*"}
ALLOWED_CLUSTER_SUFFIXES = (".analysis.windows.net",)


FOLDER_WAIT_SECONDS = 120              # espera máxima para que una carpeta recién creada aparezca en los metadatos


def _json(response, step: str):
    """Contenido JSON de una respuesta del portal, o un error que dice en qué paso y qué devolvió."""
    try:
        return response.json()
    except ValueError as error:
        contentType = getattr(response, "headers", {}).get("Content-Type", "?")
        start = (getattr(response, "text", "") or "")[:200].replace("\n", " ")
        raise ImportFailedError(
            f"Power BI respondió en un formato inesperado en el paso '{step}' "
            f"(HTTP {getattr(response, 'status_code', '?')}, {contentType}): {start or '(vacío)'}"
        ) from error


def _nowIso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class SharePointImportPublisher(IReportPublisher):
    def __init__(self, portalClient: AuthorizedHttpClient, apiClient: AuthorizedHttpClient,
                 pollIntervalSeconds: float = 5.0, timeoutSeconds: float = 3600.0,
                 sleep=time.sleep) -> None:
        self.portalClient = portalClient    # sesión del portal: API interna del clúster
        self.apiClient = apiClient          # API oficial (api.powerbi.com): datos del informe
        self.pollIntervalSeconds = pollIntervalSeconds
        self.timeoutSeconds = timeoutSeconds
        self.sleep = sleep
        self._clusterUrl: str | None = None

    # ------------------------------------------------------------------ publicar

    def publish(self, package: PbixPackage, workspaceId: str, folderId: str | None = None) -> PublishedReport:
        if not (package.siteUrl and package.listId and package.listItemId):
            raise ImportFailedError(
                f"'{package.fileName}' no tiene la referencia completa de SharePoint (sitio, biblioteca y elemento)."
            )
        cluster = self.clusterUrl()
        rootFolderId, subfolderId = self._internalFolderIds(cluster, workspaceId, folderId)

        started = time.monotonic()
        dataAccessInfo = self._configureWithUrl(cluster, package, workspaceId)
        imported = time.monotonic()
        logger.info("Power BI importó '%s' desde SharePoint en %.0f s.", package.fileName, imported - started)

        packageId = self._registerContent(cluster, dataAccessInfo, rootFolderId, subfolderId)
        reportId = self._waitForReport(cluster, packageId, package.fileName)
        logger.info("'%s' registrado en el área de trabajo en %.0f s.", package.fileName, time.monotonic() - imported)
        report = self.getReport(workspaceId, reportId)
        return PublishedReport(workspaceId=report.workspaceId, reportId=report.reportId, datasetId=report.datasetId,
                               reportName=report.reportName, webUrl=report.webUrl, folderId=folderId)

    def getReport(self, workspaceId: str, reportId: str) -> PublishedReport:
        try:
            data = self.apiClient.request("GET", f"/groups/{workspaceId}/reports/{reportId}").json()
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

    # ------------------------------------------------------------------ pasos

    def clusterUrl(self) -> str:
        """URL del clúster del inquilino; se consulta una vez por ejecución del servicio."""
        if self._clusterUrl is None:
            data = _json(self.portalClient.request("PUT", CLUSTER_DISCOVERY_URL, headers=PORTAL_HEADERS),
                         "URL del clúster")
            url = (data.get("FixedClusterUri") or data.get("DynamicClusterUri") or "").rstrip("/")
            host = (urlparse(url).hostname or "").lower()
            if urlparse(url).scheme != "https" or not host.endswith(ALLOWED_CLUSTER_SUFFIXES):
                # El token del portal se envía a esta dirección: solo se acepta un clúster de Microsoft.
                raise ImportFailedError(f"Power BI devolvió una URL de clúster no válida: '{url}'.")
            self._clusterUrl = url
        return self._clusterUrl

    def _internalFolderIds(self, cluster: str, workspaceId: str, folderId: str | None) -> tuple[str, str | None]:
        """IDs numéricos que usa el portal: el del área de trabajo y el de la carpeta destino.

        Una carpeta recién creada puede tardar unos segundos en aparecer en estos metadatos."""
        deadline = time.monotonic() + FOLDER_WAIT_SECONDS
        while True:
            data = _json(self.portalClient.request(
                "GET", f"{cluster}/powerbi/metadata/groupmetadata/",
                params={"folderObjectId": workspaceId}, headers=PORTAL_HEADERS,
            ), "carpetas del área de trabajo")
            subfolders = data.get("subfolders") or []
            match = next((s for s in subfolders if folderId and str(s.get("objectId", "")).lower() == folderId.lower()), None)
            rootId = self._rootFolderId(data)
            if (folderId is None or match is not None) and rootId:
                return rootId, (str(match["id"]) if match else None)
            if time.monotonic() > deadline:
                missing = f"la carpeta {folderId}" if folderId else "el ID interno del área de trabajo"
                raise ImportFailedError(f"Power BI no informó {missing} en el área de trabajo {workspaceId}.")
            self.sleep(self.pollIntervalSeconds)

    @staticmethod
    def _rootFolderId(groupMetadata: dict) -> str | None:
        for collection in ("subfolders", "reports", "models", "packages"):
            for item in groupMetadata.get(collection) or []:
                if item.get("folderId"):
                    return str(item["folderId"])
        return None

    def _configureWithUrl(self, cluster: str, package: PbixPackage, workspaceId: str) -> dict:
        site = urlparse(package.siteUrl)
        params = {
            "providerUrl": package.siteUrl.rstrip("/"),
            "listId": package.listId,
            "documentId": package.listItemId,
            "storageProvider": SHAREPOINT_STORAGE_PROVIDER,
            "scenario": "View",
            "resourceId": f"{site.scheme}://{site.netloc}",
            "folderObjectId": workspaceId,
            "operationStartTime": _nowIso(),
        }
        response = self.portalClient.request(
            "POST", f"{cluster}/powerbi/providers/pbi/configureWithUrl", params=params,
            headers={**PORTAL_HEADERS, "Content-Type": "application/json;charset=UTF-8"},
            timeoutSeconds=self.timeoutSeconds,
        )
        data = _json(response, "importación desde SharePoint")
        if isinstance(data, str):  # el portal devuelve el objeto serializado dentro de una cadena JSON
            data = json.loads(data)
        if not isinstance(data, dict) or not data.get("FolderObjectId"):
            raise ImportFailedError(f"Power BI no aceptó la importación de '{package.fileName}' desde SharePoint.")
        return data

    def _registerContent(self, cluster: str, dataAccessInfo: dict, rootFolderId: str,
                         subfolderId: str | None) -> str:
        params = {"currentDashboardId": 0, "folderId": rootFolderId, "operationStartTime": _nowIso(),
                  "sourceType": "Odsp"}
        if subfolderId:
            params["subfolderId"] = subfolderId
        body = {"dataAccessInfo": {**dataAccessInfo, "isImportOperation": True,
                                   "ContentProviderIdOverride": PBIX_CONTENT_PROVIDER}}
        data = _json(self.portalClient.request(
            "PUT", f"{cluster}/powerbi/content/providers/{PBIX_CONTENT_PROVIDER}/configuration/",
            params=params, json=body, headers=PORTAL_HEADERS, timeoutSeconds=self.timeoutSeconds,
        ), "registro del informe")
        if not data.get("id"):
            raise ImportFailedError("Power BI no registró el informe importado.")
        return str(data["id"])

    def _waitForReport(self, cluster: str, packageId: str, fileName: str) -> str:
        deadline = time.monotonic() + self.timeoutSeconds
        while True:
            data = _json(self.portalClient.request(
                "GET", f"{cluster}/powerbi/metadata/packages/{packageId}", headers=PORTAL_HEADERS,
            ), "informe creado")
            reports = data.get("reports") or []
            if reports and reports[0].get("objectId"):
                return str(reports[0]["objectId"]).lower()
            if time.monotonic() > deadline:
                raise ImportFailedError(f"Power BI no creó el informe de '{fileName}' en {self.timeoutSeconds:.0f} s.")
            self.sleep(self.pollIntervalSeconds)
