"""Carpetas del área de trabajo mediante la API REST de Microsoft Fabric.

- Folders - List / Create Folder (en versión preliminar al momento de escribir este módulo).
- Items - List Items devuelve folderId, con lo que se sabe en qué carpeta está cada informe.
La importación de Power BI recibe el ID de la carpeta en subfolderObjectId.
"""
from __future__ import annotations

import threading
from typing import Iterator

from ...domain.ports import IWorkspaceFolderService
from ..http.authorized_http_client import AuthorizedHttpClient, ExternalApiError

FABRIC_BASE_URL = "https://api.fabric.microsoft.com/v1"
FABRIC_SCOPE = "https://api.fabric.microsoft.com/.default"
PUBLISHED_ITEM_TYPES = ("Report", "SemanticModel")
FOLDER_NAME_IN_USE = "FolderDisplayNameAlreadyInUse"


class FabricWorkspaceFolderService(IWorkspaceFolderService):
    def __init__(self, fabricClient: AuthorizedHttpClient) -> None:
        self.fabricClient = fabricClient
        self._createLock = threading.Lock()  # dos trabajos de la misma área no deben crear la carpeta dos veces

    def findFolderId(self, workspaceId: str, folderName: str) -> str | None:
        key = folderName.strip().casefold()
        matches = [
            folder for folder in self._iterate(f"/workspaces/{workspaceId}/folders", {"recursive": "false"})
            if str(folder.get("displayName", "")).strip().casefold() == key
        ]
        # recursive=false lista solo el primer nivel; si el servicio lo ignorara, se prefiere la carpeta raíz.
        matches.sort(key=lambda folder: bool(folder.get("parentFolderId")))
        return matches[0]["id"] if matches else None

    def createFolder(self, workspaceId: str, folderName: str) -> str:
        with self._createLock:
            existing = self.findFolderId(workspaceId, folderName)
            if existing:
                return existing
            try:
                response = self.fabricClient.request(
                    "POST", f"/workspaces/{workspaceId}/folders", json={"displayName": folderName.strip()},
                )
            except ExternalApiError as error:
                # Otra instancia o una persona la creó entre la consulta y la creación.
                if error.statusCode == 409 or FOLDER_NAME_IN_USE in str(error):
                    existing = self.findFolderId(workspaceId, folderName)
                    if existing:
                        return existing
                raise
            return response.json()["id"]

    def findChildFolderId(self, workspaceId: str, parentFolderId: str, folderName: str) -> str | None:
        key = folderName.strip().casefold()
        for folder in self._iterate(f"/workspaces/{workspaceId}/folders",
                                    {"rootFolderId": parentFolderId, "recursive": "false"}):
            # Se valida el padre por si el servicio devolviera más niveles de los pedidos.
            if (str(folder.get("parentFolderId") or "").lower() == parentFolderId.lower()
                    and str(folder.get("displayName", "")).strip().casefold() == key):
                return folder["id"]
        return None

    def createChildFolder(self, workspaceId: str, parentFolderId: str, folderName: str) -> str:
        with self._createLock:
            existing = self.findChildFolderId(workspaceId, parentFolderId, folderName)
            if existing:
                return existing
            try:
                response = self.fabricClient.request(
                    "POST", f"/workspaces/{workspaceId}/folders",
                    json={"displayName": folderName.strip(), "parentFolderId": parentFolderId},
                )
            except ExternalApiError as error:
                if error.statusCode == 409 or FOLDER_NAME_IN_USE in str(error):
                    existing = self.findChildFolderId(workspaceId, parentFolderId, folderName)
                    if existing:
                        return existing
                raise
            return response.json()["id"]

    def descendantFolderIds(self, workspaceId: str, rootFolderId: str) -> set[str]:
        return {str(folder["id"]).lower() for folder in self._iterate(
            f"/workspaces/{workspaceId}/folders", {"rootFolderId": rootFolderId, "recursive": "true"})
            if folder.get("id") and str(folder["id"]).lower() != rootFolderId.lower()}

    def findItemFolders(self, workspaceId: str, displayName: str) -> list[str | None]:
        key = displayName.strip().casefold()
        folders: list[str | None] = []
        for itemType in PUBLISHED_ITEM_TYPES:
            for item in self._iterate(f"/workspaces/{workspaceId}/items", {"type": itemType}):
                if str(item.get("displayName", "")).strip().casefold() == key:
                    folders.append(item.get("folderId") or None)
        return folders

    def findReportIds(self, workspaceId: str, displayName: str) -> list[str]:
        key = displayName.strip().casefold()
        return [str(item["id"]) for item in self._iterate(f"/workspaces/{workspaceId}/items", {"type": "Report"})
                if item.get("id") and str(item.get("displayName", "")).strip().casefold() == key]

    def _iterate(self, path: str, params: dict | None = None) -> Iterator[dict]:
        """Recorre las páginas de la API de Fabric (continuationUri / continuationToken)."""
        nextUrl: str | None = path
        nextParams = dict(params or {})
        while nextUrl:
            data = self.fabricClient.request("GET", nextUrl, params=nextParams).json()
            yield from data.get("value", [])
            if data.get("continuationUri"):
                nextUrl, nextParams = data["continuationUri"], None
            elif data.get("continuationToken"):
                nextParams = {**(params or {}), "continuationToken": data["continuationToken"]}
                nextUrl = path
            else:
                nextUrl = None
