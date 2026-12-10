"""Filtro de logging que oculta secretos temporales (firmas SAS, tempauth, tokens) en mensajes y trazas."""
from __future__ import annotations

import logging

from ...domain.redaction import redactSecrets

# uvicorn.access queda fuera: su formateador necesita los argumentos originales y la API no recibe
# credenciales en la URL.
REDACTED_LOGGERS = ("", "uvicorn")


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # un mensaje mal formado no debe impedir el registro
            return True
        redacted = redactSecrets(message)
        if redacted != message:
            record.msg, record.args = redacted, None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redactSecrets(record.exc_text)
        return True


def installRedactingFilter(loggerNames: tuple[str, ...] = REDACTED_LOGGERS) -> None:
    """Agrega el filtro a los manejadores existentes (idempotente). Llamar después de configurar el logging."""
    for name in loggerNames:
        for handler in logging.getLogger(name).handlers:
            if not any(isinstance(existing, RedactingFilter) for existing in handler.filters):
                handler.addFilter(RedactingFilter())
