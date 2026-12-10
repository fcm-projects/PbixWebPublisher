"""Registro de enlaces públicos en una lista de SharePoint (reemplaza al archivo JSON).

Columnas esperadas (nombres internos): Title (nombre del reporte), ReportId (indexada),
WorkspaceId, PublicUrl, IframeHtml (varias líneas, texto sin formato), LinkCreatedAt.
"""
from __future__ import annotations

from datetime import datetime, timezone

from ...domain.models import PublicEmbedLink, PublishedReport
from ...domain.ports import IEmbedRegistry
from ..http.authorized_http_client import AuthorizedHttpClient
from .sharepoint_site import SharePointSite, parseGraphDate, toGraphDate

# Permite filtrar aunque la columna no esté indexada; se recomienda indexar ReportId.
NON_INDEXED_QUERY_HEADER = {"Prefer": "HonorNonIndexedQueriesWarningMayFailRandomly"}


class SharePointListEmbedRegistry(IEmbedRegistry):
    def __init__(self, graphClient: AuthorizedHttpClient, site: SharePointSite, listName: str) -> None:
        self.graphClient = graphClient
        self.site = site
        self.listName = listName

    def _itemsPath(self) -> str:
        return f"/sites/{self.site.siteId}/lists/{self.site.getListId(self.listName)}/items"

    def _findItem(self, reportId: str) -> dict | None:
        normalizedId = reportId.lower().replace("'", "")
        response = self.graphClient.request(
            "GET",
            self._itemsPath(),
            params={"$expand": "fields", "$filter": f"fields/ReportId eq '{normalizedId}'", "$top": "1"},
            headers=NON_INDEXED_QUERY_HEADER,
        )
        items = response.json().get("value", [])
        return items[0] if items else None

    def findByReportId(self, reportId: str) -> PublicEmbedLink | None:
        normalizedId = reportId.lower().replace("'", "")
        item = self._findItem(reportId)
        if item is None:
            return None
        values = item.get("fields", {})
        return PublicEmbedLink(
            reportId=values.get("ReportId", normalizedId),
            url=values.get("PublicUrl", ""),
            iframeHtml=values.get("IframeHtml", ""),
            createdAt=parseGraphDate(values.get("LinkCreatedAt")) or datetime.now(timezone.utc),
        )

    def save(self, report: PublishedReport, link: PublicEmbedLink) -> None:
        createdAt = link.createdAt if link.createdAt.tzinfo else link.createdAt.astimezone()
        fields = {
            "Title": report.reportName or report.reportId,
            "ReportId": report.reportId.lower(),
            "WorkspaceId": report.workspaceId,
            "PublicUrl": link.url,
            "IframeHtml": link.iframeHtml,
            "LinkCreatedAt": toGraphDate(createdAt),
        }
        existing = self._findItem(report.reportId)
        if existing is not None:  # un enlace por informe: se reemplaza el anterior (p. ej. eliminado en Power BI)
            self.graphClient.request("PATCH", f"{self._itemsPath()}/{existing['id']}/fields", json=fields)
        else:
            self.graphClient.request("POST", self._itemsPath(), json={"fields": fields})
