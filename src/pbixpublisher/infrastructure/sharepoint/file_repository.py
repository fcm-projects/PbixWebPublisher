"""Localiza y descarga .pbix de SharePoint a partir de una referencia (Microsoft Graph).

El archivo nunca viaja por el cliente (Power Automate / Power Apps): la API lo descarga
directamente, por partes, lo que permite archivos de hasta 10 GB.
"""
from __future__ import annotations

import threading
from pathlib import Path
from urllib.parse import quote, unquote

from ...domain.errors import ConfigurationError, InvalidRequestError, SourceNotFoundError
from ...domain.models import FileReference, SourceFile
from ...domain.ports import ISourceFileRepository
from ..http.authorized_http_client import AuthorizedHttpClient, ExternalApiError
from .columns import LibraryColumns
from .sharepoint_site import SharePointSite

DRIVE_ITEM_SELECT = "id,name,size,webUrl,file,folder,cTag,eTag,lastModifiedDateTime,parentReference"
DOWNLOAD_CHUNK_BYTES = 8 * 1024 * 1024
ROOT_MARKER = "root:"


def areaFolderFromParentPath(parentPath: str | None) -> str | None:
    """Carpeta de primer nivel a partir de parentReference.path ("/drives/{id}/root:/Comercial/Sub").

    La carpeta del área es la de primer nivel; las subcarpetas que se creen dentro no cambian el destino.
    """
    if not parentPath or ROOT_MARKER not in parentPath:
        return None
    relative = unquote(parentPath.split(ROOT_MARKER, 1)[1]).strip("/")
    return relative.split("/", 1)[0].strip() or None


class SharePointFileRepository(ISourceFileRepository):
    def __init__(self, graphClient: AuthorizedHttpClient, defaultSiteUrl: str, defaultLibraryName: str,
                 columns: LibraryColumns = LibraryColumns()) -> None:
        self.graphClient = graphClient
        self.defaultSiteUrl = defaultSiteUrl.rstrip("/")
        self.defaultLibraryName = defaultLibraryName
        self.columns = columns
        self._sites: dict[str, SharePointSite] = {}
        self._guard = threading.Lock()

    def site(self, siteUrl: str | None = None) -> SharePointSite:
        url = (siteUrl or self.defaultSiteUrl).rstrip("/")
        with self._guard:
            if url.casefold() not in self._sites:
                self._sites[url.casefold()] = SharePointSite(self.graphClient, url)
            return self._sites[url.casefold()]

    # ----------------------------------------------------------------- resolve

    def resolve(self, reference: FileReference) -> SourceFile:
        if not reference.hasIdentifier():
            raise InvalidRequestError("Indique listItemId, driveItemId o filePath del archivo en SharePoint.")
        siteUrl = (reference.siteUrl or self.defaultSiteUrl).rstrip("/")
        libraryName = reference.libraryName or self.defaultLibraryName
        site = self.site(siteUrl)
        try:
            if reference.listItemId is not None:
                driveItem, fields = self._byListItem(site, libraryName, int(reference.listItemId))
            else:
                driveId = site.getDriveId(libraryName)
                if reference.driveItemId:
                    path = f"/drives/{driveId}/items/{quote(reference.driveItemId, safe='')}"
                else:
                    path = f"/drives/{driveId}/root:/{quote(reference.filePath.strip('/'))}"
                driveItem = self.graphClient.request(
                    "GET", path, params={"$select": DRIVE_ITEM_SELECT, "$expand": "listItem($expand=fields)"},
                ).json()
                fields = (driveItem.get("listItem") or {}).get("fields") or {}
        except ExternalApiError as error:
            if error.statusCode in (400, 404):
                raise SourceNotFoundError(
                    f"No se encontró el {reference.describe()} en la biblioteca '{libraryName}' de {siteUrl}."
                ) from error
            raise
        except ConfigurationError as error:
            raise SourceNotFoundError(str(error)) from error

        if "file" not in driveItem:
            raise InvalidRequestError(f"'{driveItem.get('name', reference.describe())}' no es un archivo.")
        hashes = (driveItem.get("file") or {}).get("hashes") or {}
        parentPath = (driveItem.get("parentReference") or {}).get("path")
        if parentPath is None:  # algunas respuestas vía listItem omiten la ruta
            parentPath = self._parentPath(driveItem)
        return SourceFile(
            siteUrl=siteUrl,
            libraryName=libraryName,
            driveId=(driveItem.get("parentReference") or {}).get("driveId") or site.getDriveId(libraryName),
            itemId=driveItem["id"],
            fileName=driveItem.get("name", ""),
            sizeBytes=int(driveItem.get("size") or 0),
            contentTag=driveItem.get("cTag") or hashes.get("quickXorHash") or driveItem.get("lastModifiedDateTime", ""),
            webUrl=driveItem.get("webUrl", ""),
            listItemId=str(fields.get("id") or (driveItem.get("listItem") or {}).get("id") or reference.listItemId or "") or None,
            areaFolder=areaFolderFromParentPath(parentPath),
            publishedReportId=str(fields.get(self.columns.reportId) or "").strip() or None,
        )

    def _parentPath(self, driveItem: dict) -> str | None:
        driveId = (driveItem.get("parentReference") or {}).get("driveId")
        if not driveId or not driveItem.get("id"):
            return None
        data = self.graphClient.request(
            "GET", f"/drives/{driveId}/items/{quote(driveItem['id'], safe='')}", params={"$select": "id,parentReference"},
        ).json()
        return (data.get("parentReference") or {}).get("path")

    def _byListItem(self, site: SharePointSite, libraryName: str, listItemId: int) -> tuple[dict, dict]:
        listId = site.getListId(libraryName)
        base = f"/sites/{site.siteId}/lists/{listId}/items/{listItemId}"
        fields = self.graphClient.request("GET", f"{base}/fields").json()
        driveItem = self.graphClient.request("GET", f"{base}/driveItem", params={"$select": DRIVE_ITEM_SELECT}).json()
        fields.setdefault("id", str(listItemId))
        return driveItem, fields

    # ---------------------------------------------------------------- download

    def download(self, sourceFile: SourceFile, targetDir: Path) -> Path:
        targetDir = Path(targetDir)
        targetDir.mkdir(parents=True, exist_ok=True)
        localPath = targetDir / sourceFile.fileName
        response = self.graphClient.request(
            "GET", f"/drives/{sourceFile.driveId}/items/{sourceFile.itemId}/content", stream=True, timeoutSeconds=3600,
        )
        with response, open(localPath, "wb") as target:
            for chunk in response.iter_content(chunk_size=DOWNLOAD_CHUNK_BYTES):
                target.write(chunk)
        return localPath
