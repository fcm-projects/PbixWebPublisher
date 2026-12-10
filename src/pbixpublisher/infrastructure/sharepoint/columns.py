"""Nombres internos de las columnas de la biblioteca de SharePoint (configurables)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields as dataclassFields

from ...domain.errors import ConfigurationError


@dataclass(frozen=True)
class LibraryColumns:
    # Lectura: datos que el autor registra en el archivo
    changeSummary: str = "ChangeSummary"
    # Escritura: resultado de la publicación (si sharepoint.writeBack está activo)
    status: str = "PublishStatus"
    message: str = "PublishMessage"
    reportId: str = "PublishedReportId"
    publicUrl: str = "PublicUrl"
    publishedAt: str = "PublishedAt"
    jobId: str = "PublishJobId"

    @staticmethod
    def fromDict(data: dict | None) -> "LibraryColumns":
        overrides = dict(data or {})
        if "workspace" in overrides:
            raise ConfigurationError(
                "sharepoint.columns.workspace no se admite: todos los informes se publican en el área de trabajo "
                "central de TI (workspaceId). Elimine esa entrada de la configuración."
            )
        unknown = set(overrides) - {field.name for field in dataclassFields(LibraryColumns)}
        if unknown:
            raise ConfigurationError(f"Columnas desconocidas en sharepoint.columns: {sorted(unknown)}.")
        return LibraryColumns(**{**asdict(LibraryColumns()), **overrides})
