"""Historial de publicaciones en una lista de SharePoint (opcional).

El historial completo vive en la base de trabajos de la API; esta lista es una copia
consultable por usuarios de negocio sin acceso a la API.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable

from ...domain.models import PublicationJob
from ...domain.ports import IJobObserver
from ..http.authorized_http_client import AuthorizedHttpClient
from .sharepoint_site import SharePointSite, toGraphDate
from .texts import DEFAULT_TEXTS, SharePointTexts

DETAIL_MAX_LENGTH = 1000


class SharePointPublicationHistory(IJobObserver):
    """Columnas esperadas (nombres internos): Title, JobId, WorkspaceId, ReportId, Outcome, Detail,
    PublicUrl, ChangeSummary, RequestedBy, ProcessedAt."""

    def __init__(self, graphClient: AuthorizedHttpClient, site: SharePointSite, listName: str,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 texts: SharePointTexts = DEFAULT_TEXTS) -> None:
        self.graphClient = graphClient
        self.site = site
        self.listName = listName
        self.clock = clock
        self.texts = texts

    def onJobFinished(self, job: PublicationJob) -> None:
        listId = self.site.getListId(self.listName)
        values = {
            "Title": job.sourceFile.fileName,
            "JobId": job.jobId,
            "WorkspaceId": job.targetWorkspaceId,
            "AreaFolder": job.sourceFile.areaFolder or "",
            "ReportId": job.reportId or "",
            "Outcome": self.texts.statusFor(job),
            "Detail": self.texts.describeResult(job)[:DETAIL_MAX_LENGTH],
            "PublicUrl": job.publicUrl or "",
            "ChangeSummary": job.request.changeSummary or "",
            "RequestedBy": job.request.requestedBy or "",
            "ProcessedAt": toGraphDate(self.clock()),
        }
        self.graphClient.request("POST", f"/sites/{self.site.siteId}/lists/{listId}/items", json={"fields": values})
