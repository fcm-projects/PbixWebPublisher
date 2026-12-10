"""Reglas de negocio sobre qué se puede importar y qué se puede hacer público."""
from __future__ import annotations

import re
from typing import Iterable

from .errors import PolicyViolationError
from .models import PbixPackage

ONE_GIGABYTE = 1024 * 1024 * 1024
ALLOW_ALL = "*"
GUID_PATTERN = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
INVALID_FOLDER_CHARACTERS = set('"*:<>?/\\|')
MAX_FOLDER_NAME_LENGTH = 200


class PublicationPolicy:
    """Seguro por defecto: sin lista blanca, ningún reporte se hace público."""

    def __init__(
        self,
        maxSizeBytes: int = ONE_GIGABYTE,
        allowedReportNames: Iterable[str] | None = None,
        publicLinksEnabled: bool = True,
        largeFileThresholdBytes: int = ONE_GIGABYTE,
    ) -> None:
        self.maxSizeBytes = maxSizeBytes
        self.largeFileThresholdBytes = largeFileThresholdBytes
        self.publicLinksEnabled = publicLinksEnabled
        self.allowedReportNames = (
            {name.strip().casefold() for name in allowedReportNames}
            if allowedReportNames is not None
            else None
        )

    def isLargeFile(self, sizeBytes: int) -> bool:
        """Los archivos grandes van por un carril propio para no bloquear a los demás."""
        return sizeBytes >= self.largeFileThresholdBytes

    def ensureCanImport(self, package: PbixPackage) -> None:
        self.ensureFileAllowed(package.fileName, package.sizeBytes)

    def ensureFileAllowed(self, fileName: str, sizeBytes: int) -> None:
        if not fileName.lower().endswith(".pbix"):
            raise PolicyViolationError(f"'{fileName}' no es un archivo .pbix.")
        if sizeBytes == 0:
            raise PolicyViolationError(f"'{fileName}' está vacío.")
        if sizeBytes >= self.maxSizeBytes:
            raise PolicyViolationError(
                f"'{fileName}' pesa {sizeBytes / (1024 * 1024):,.1f} MB y supera el límite permitido "
                f"({self.maxSizeBytes / (1024 * 1024):,.0f} MB). Con licencia Pro el límite es menor a 1 GB; "
                "con Premium por usuario o capacidad Premium/Fabric puede elevarse hasta 10 GB (policy.maxSizeMb)."
            )

    @staticmethod
    def ensureValidWorkspace(workspaceId: str | None, fileName: str) -> str:
        if not workspaceId:
            raise PolicyViolationError(
                f"'{fileName}' no tiene área de trabajo destino y no hay una por defecto configurada."
            )
        normalized = workspaceId.strip().lower()
        if not GUID_PATTERN.fullmatch(normalized):
            raise PolicyViolationError(
                f"El área de trabajo '{workspaceId}' indicada para '{fileName}' no es un identificador válido."
            )
        return normalized

    def ensureCentralWorkspace(self, requestedWorkspaceId: str | None, centralWorkspaceId: str | None,
                               fileName: str) -> str:
        """Todos los informes van al área central de TI; no se acepta otra área de trabajo."""
        central = self.ensureValidWorkspace(centralWorkspaceId, fileName)
        if requestedWorkspaceId and requestedWorkspaceId.strip().lower() != central:
            raise PolicyViolationError(
                f"La solicitud para '{fileName}' indica el área de trabajo '{requestedWorkspaceId}'. "
                "Esta solución publica únicamente en el área de trabajo central de TI; omita workspaceId."
            )
        return central

    @staticmethod
    def ensureAreaFolder(folderName: str | None, fileName: str) -> str:
        """El archivo debe estar dentro de la carpeta del área; esa carpeta se replica en Power BI."""
        name = (folderName or "").strip()
        if not name:
            raise PolicyViolationError(
                f"'{fileName}' está en la raíz de la biblioteca. Cada archivo debe cargarse dentro de la "
                "carpeta de su área (p. ej. 'Comercial/Ventas.pbix'); solicite a TI la carpeta si no existe."
            )
        if len(name) > MAX_FOLDER_NAME_LENGTH or INVALID_FOLDER_CHARACTERS.intersection(name) or name.endswith("."):
            raise PolicyViolationError(
                f"El nombre de carpeta '{name}' no es válido para Power BI (caracteres especiales o "
                f"más de {MAX_FOLDER_NAME_LENGTH} caracteres)."
            )
        return name

    def canMakePublic(self, reportName: str) -> tuple[bool, str | None]:
        if not self.publicLinksEnabled:
            return False, "La publicación web está deshabilitada en la configuración."
        if self.allowedReportNames is None:
            return False, "No hay lista blanca de reportes configurada."
        if ALLOW_ALL in self.allowedReportNames:
            return True, None
        if reportName.strip().casefold() in self.allowedReportNames:
            return True, None
        return False, f"El reporte '{reportName}' no está en la lista blanca de publicación web."
