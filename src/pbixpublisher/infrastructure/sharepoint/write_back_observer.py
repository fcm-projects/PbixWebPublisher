"""Escribe el estado y el resultado del trabajo en las columnas del propio archivo de SharePoint,
para que el autor vea el avance sin consultar la API.

Solo aplica a los archivos de SharePoint: los de la carpeta compartida no tienen columnas donde escribir."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable

from ...domain.models import JobStatus, PublicationJob, PublicLinkResult, SourceFile, SourceKind
from ...domain.ports import IJobObserver, IPublicLinkObserver
from ..http.authorized_http_client import AuthorizedHttpClient
from .columns import LibraryColumns
from .sharepoint_site import toGraphDate
from .texts import DEFAULT_TEXTS, SharePointTexts

MESSAGE_MAX_LENGTH = 1000


def describeResult(job: PublicationJob) -> str:
    return DEFAULT_TEXTS.describeResult(job)


class SharePointWriteBackObserver(IJobObserver, IPublicLinkObserver):
    def __init__(self, graphClient: AuthorizedHttpClient, columns: LibraryColumns = LibraryColumns(),
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 texts: SharePointTexts = DEFAULT_TEXTS) -> None:
        self.graphClient = graphClient
        self.columns = columns
        self.clock = clock
        self.texts = texts

    def onJobStarted(self, job: PublicationJob) -> None:
        self._patch(job.sourceFile, {
            self.columns.status: self.texts.statusProcessing,
            self.columns.message: self.texts.jobStarted(job),
            self.columns.jobId: job.jobId,
        })

    def onJobFinished(self, job: PublicationJob) -> None:
        values = {
            self.columns.status: self.texts.statusFor(job),
            self.columns.message: self.texts.describeResult(job)[:MESSAGE_MAX_LENGTH],
            self.columns.jobId: job.jobId,
        }
        if job.status == JobStatus.SUCCEEDED:
            values.update({
                self.columns.reportId: job.reportId or "",
                self.columns.publicUrl: job.publicUrl or "",
                self.columns.publishedAt: toGraphDate(self.clock()),
            })
        self._patch(job.sourceFile, values)

    def onPublicLink(self, sourceFile: SourceFile, result: PublicLinkResult) -> None:
        self._patch(sourceFile, {
            self.columns.publicUrl: result.link.url,
            self.columns.message: self.texts.describeLink(result.isNewLink, result.replacedLink is not None),
        })

    def _patch(self, source: SourceFile, values: dict) -> None:
        if source.kind != SourceKind.SHAREPOINT:
            return
        self.graphClient.request("PATCH", f"/drives/{source.driveId}/items/{source.itemId}/listItem/fields",
                                 json=values)
