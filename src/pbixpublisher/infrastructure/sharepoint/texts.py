"""Textos que la API escribe en SharePoint (columnas del archivo e historial).

Se pueden cambiar en config.json → sharepoint.texts sin tocar código. Si un flujo de Power Automate
filtra por los estados (p. ej. "Publicado"), actualícelo al mismo tiempo.
"""
from __future__ import annotations

from dataclasses import dataclass, fields

from ...domain.models import JobStatus, PublicationJob


@dataclass(frozen=True)
class SharePointTexts:
    statusProcessing: str = "En proceso"
    statusPublished: str = "Publicado"
    statusError: str = "Error"
    jobInProgress: str = "Trabajo {jobId} en proceso."
    published: str = "Publicado en el área de trabajo."
    publishedWithLink: str = "Publicado en el área de trabajo. El enlace público existente sigue vigente."
    linkCreated: str = "Enlace público generado."
    linkReused: str = "Se reutilizó el enlace público existente."
    linkRecreated: str = "El enlace anterior ya no existía en Power BI; se generó uno nuevo."

    @staticmethod
    def fromDict(data: dict | None) -> "SharePointTexts":
        data = data or {}
        known = {item.name for item in fields(SharePointTexts)}
        unknown = sorted(set(data) - known)
        if unknown:
            raise ValueError(f"sharepoint.texts no reconoce: {', '.join(unknown)}. Claves válidas: {', '.join(sorted(known))}.")
        empty = sorted(key for key, value in data.items() if not str(value or "").strip())
        if empty:
            raise ValueError(f"sharepoint.texts tiene textos vacíos: {', '.join(empty)}.")
        return SharePointTexts(**{key: str(value) for key, value in data.items()})

    def statusFor(self, job: PublicationJob) -> str:
        return self.statusPublished if job.status == JobStatus.SUCCEEDED else self.statusError

    def jobStarted(self, job: PublicationJob) -> str:
        return self.jobInProgress.replace("{jobId}", job.jobId)

    def describeResult(self, job: PublicationJob) -> str:
        if job.status == JobStatus.FAILED:
            return f"{job.errorCode}: {job.errorMessage}"
        return self.publishedWithLink if job.publicUrl else self.published

    def describeLink(self, isNewLink: bool, replaced: bool = False) -> str:
        if replaced:
            return self.linkRecreated
        return self.linkCreated if isNewLink else self.linkReused


DEFAULT_TEXTS = SharePointTexts()
