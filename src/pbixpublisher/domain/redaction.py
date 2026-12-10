"""Oculta secretos temporales en mensajes de error y logs.

Algunas excepciones de red (requests/urllib3) incluyen la URL completa de la solicitud, y ciertas URLs
llevan credenciales en la cadena de consulta: la firma SAS de la carga a Azure Blob (sig=) o el enlace
de descarga pre-autenticado de SharePoint (tempauth=). Esos mensajes terminan en el log del servicio,
en el resultado del trabajo y en la lista de historial de SharePoint, así que se limpian antes.
"""
from __future__ import annotations

import re

REDACTED = "[oculto]"

_SENSITIVE_QUERY = re.compile(
    r"\?(?=[^\s'\"<>]*\b(?:sig|signature|tempauth|access_token|id_token|refresh_token|token|code|client_secret)=)"
    r"[^\s'\"<>]*",
    re.IGNORECASE,
)
_AUTH_HEADER = re.compile(r"(?i)(authorization['\"]?\s*[:=]\s*['\"]?)(bearer|basic)\s+[^\s'\",}]+")
_BEARER = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9\-_.~+/]{16,}=*")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")


def redactSecrets(text: str) -> str:
    """Quita cadenas de consulta con credenciales, encabezados Bearer/Basic y tokens JWT."""
    if not text:
        return text
    text = _SENSITIVE_QUERY.sub(f"?{REDACTED}", text)
    text = _AUTH_HEADER.sub(lambda match: f"{match.group(1)}{match.group(2)} {REDACTED}", text)
    text = _BEARER.sub(f"Bearer {REDACTED}", text)
    return _JWT.sub(REDACTED, text)
