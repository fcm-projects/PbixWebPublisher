"""Carga de un .pbix local (comando de prueba «publish»)."""
from __future__ import annotations

from pathlib import Path

from ...domain.models import PbixPackage


def loadPackageFromFile(path: str | Path) -> PbixPackage:
    filePath = Path(path)
    return PbixPackage(
        fileName=filePath.name,
        displayName=filePath.stem,  # debe coincidir con el modelo existente para sobrescribirlo
        filePath=filePath.resolve(),
        sourceUri=str(filePath.resolve()),
    )
