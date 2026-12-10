"""Acceso a un sitio de SharePoint mediante Microsoft Graph.

Equivale a los parámetros "SharePoint Site Address" y "Library Name" de la Check-In App,
pero resuelve y guarda en memoria los identificadores internos (sitio, biblioteca, lista).
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Iterator
from urllib.parse import quote, urlparse

from ...domain.errors import ConfigurationError
from ..http.authorized_http_client import AuthorizedHttpClient

GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"


def parseGraphDate(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def toGraphDate(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class SharePointSite:
    def __init__(self, graphClient: AuthorizedHttpClient, siteUrl: str) -> None:
        self.graphClient = graphClient
        self.siteUrl = siteUrl.rstrip("/")
        self._siteId: str | None = None
        self._driveIds: dict[str, str] = {}
        self._listIds: dict[str, str] = {}
        self._lock = threading.RLock()

    @property
    def siteId(self) -> str:
        with self._lock:
            return self._resolveSiteId()

    def _resolveSiteId(self) -> str:
        if self._siteId is None:
            parsed = urlparse(self.siteUrl)
            if not parsed.netloc:
                raise ConfigurationError(f"La URL del sitio no es válida: '{self.siteUrl}'.")
            path = parsed.path.rstrip("/")
            resource = f"/sites/{parsed.netloc}:{quote(path)}" if path else f"/sites/{parsed.netloc}"
            self._siteId = self.graphClient.request("GET", resource, params={"$select": "id"}).json()["id"]
        return self._siteId

    def getDriveId(self, libraryName: str) -> str:
        with self._lock:
            return self._resolveDriveId(libraryName)

    def _resolveDriveId(self, libraryName: str) -> str:
        key = libraryName.casefold()
        if key not in self._driveIds:
            drives = list(self.iterate(f"/sites/{self.siteId}/drives", {"$select": "id,name,webUrl"}))
            match = next(
                (drive for drive in drives
                 if drive.get("name", "").casefold() == key
                 or drive.get("webUrl", "").rstrip("/").rsplit("/", 1)[-1].casefold() == quote(libraryName).casefold()),
                None,
            )
            if match is None:
                available = ", ".join(drive.get("name", "") for drive in drives)
                raise ConfigurationError(
                    f"No existe la biblioteca '{libraryName}' en {self.siteUrl}. Disponibles: {available}."
                )
            self._driveIds[key] = match["id"]
        return self._driveIds[key]

    def getListId(self, listName: str) -> str:
        with self._lock:
            return self._resolveListId(listName)

    def _resolveListId(self, listName: str) -> str:
        key = listName.casefold()
        if key not in self._listIds:
            lists = list(self.iterate(f"/sites/{self.siteId}/lists", {"$select": "id,displayName,name"}))
            match = next(
                (item for item in lists
                 if item.get("displayName", "").casefold() == key or item.get("name", "").casefold() == key),
                None,
            )
            if match is None:
                raise ConfigurationError(f"No existe la lista '{listName}' en {self.siteUrl}.")
            self._listIds[key] = match["id"]
        return self._listIds[key]

    def iterate(self, path: str, params: dict | None = None,
                headers: dict[str, str] | None = None) -> Iterator[dict]:
        """Recorre todas las páginas de una colección de Graph (@odata.nextLink)."""
        nextUrl: str | None = path
        currentParams = params
        while nextUrl:
            page = self.graphClient.request("GET", nextUrl, params=currentParams, headers=headers).json()
            yield from page.get("value", [])
            nextUrl = page.get("@odata.nextLink")
            currentParams = None  # el nextLink ya incluye los parámetros
