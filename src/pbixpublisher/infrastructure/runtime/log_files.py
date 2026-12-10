"""Configuración del log: consola (si existe) y, para el servicio, archivo con rotación por tamaño."""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .log_redaction import RedactingFilter, installRedactingFilter

LOG_FORMAT = "%(asctime)s %(levelname)s [%(threadName)s] %(name)s - %(message)s"


def configureConsoleLogging(level: int) -> None:
    """Consola para los comandos. Sin consola (p. ej. pythonw.exe) no se agrega el manejador."""
    handlers = [logging.StreamHandler()] if sys.stderr is not None else [logging.NullHandler()]
    logging.basicConfig(level=level, format=LOG_FORMAT, handlers=handlers, force=True)
    installRedactingFilter()


def attachLogFile(settings) -> Path | None:
    """Agrega el archivo de log (settings: LoggingSettings) al registrador raíz. Idempotente."""
    if settings.file is None:
        return None
    path = Path(settings.file).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    for handler in root.handlers:
        if isinstance(handler, RotatingFileHandler) and Path(handler.baseFilename) == path:
            return path
    handler = RotatingFileHandler(path, maxBytes=settings.maxMb * 1024 * 1024,
                                  backupCount=settings.backupCount, encoding="utf-8")
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    handler.addFilter(RedactingFilter())
    root.addHandler(handler)
    return path
