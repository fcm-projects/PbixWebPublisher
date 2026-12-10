"""Cliente HTTP genérico con token Bearer, reintentos y trazabilidad.

Se reutiliza para la API de Power BI, la receta del portal y Microsoft Graph (SharePoint).
"""
from __future__ import annotations

import threading
import time
import uuid
from typing import Callable

import requests

from ...domain.errors import ExternalServiceError
from ..auth.token_providers import ITokenProvider

RETRY_STATUS_CODES = {429, 500, 502, 503, 504}


class ExternalApiError(ExternalServiceError):
    def __init__(self, method: str, url: str, statusCode: int, body: str, requestId: str) -> None:
        super().__init__(f"{method} {url} -> HTTP {statusCode} (RequestId {requestId}): {body}")
        self.statusCode = statusCode
        self.requestId = requestId


class AuthorizedHttpClient:
    def __init__(self, tokenProvider: ITokenProvider, baseUrl: str, maxRetries: int = 4,
                 timeoutSeconds: int = 600, extraHeaders: dict[str, str] | None = None) -> None:
        self.tokenProvider = tokenProvider
        self.baseUrl = baseUrl.rstrip("/")
        self.maxRetries = maxRetries
        self.timeoutSeconds = timeoutSeconds
        self.extraHeaders = extraHeaders or {}
        self._local = threading.local()

    @property
    def session(self) -> requests.Session:
        """requests.Session no garantiza ser segura entre hilos: una sesión por hilo."""
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            self._local.session = session
        return session

    def request(self, method: str, pathOrUrl: str, *, params: dict | None = None,
                json: object = None, files: dict | None = None,
                headers: dict[str, str] | None = None,
                bodyFactory: Callable[[], tuple[object, dict[str, str]]] | None = None,
                stream: bool = False, timeoutSeconds: float | None = None) -> requests.Response:
        """bodyFactory crea un cuerpo nuevo en cada intento (necesario para cuerpos por partes,
        que se consumen al enviarse) y devuelve también sus encabezados (p. ej. Content-Type).
        stream=True no descarga la respuesta hasta que se lea (descargas grandes)."""
        url = pathOrUrl if pathOrUrl.startswith("http") else f"{self.baseUrl}{pathOrUrl}"
        for attempt in range(self.maxRetries + 1):
            requestId = str(uuid.uuid4())
            data, bodyHeaders = bodyFactory() if bodyFactory else (None, {})
            mergedHeaders = {
                "Authorization": f"Bearer {self.tokenProvider.getAccessToken()}",
                "RequestId": requestId,
                "client-request-id": requestId,
                **self.extraHeaders,
                **bodyHeaders,
                **(headers or {}),
            }
            # requests elimina Authorization si hay redirección a otro host (p. ej. descargas de Graph).
            try:
                response = self.session.request(
                    method, url, params=params, json=json, files=files, data=data,
                    headers=mergedHeaders, timeout=timeoutSeconds or self.timeoutSeconds, stream=stream,
                )
            finally:
                closeBody = getattr(data, "close", None)  # libera el archivo abierto por bodyFactory
                if callable(closeBody):
                    closeBody()
            if response.status_code in RETRY_STATUS_CODES and attempt < self.maxRetries:
                response.close()
                time.sleep(self._retryDelay(response, attempt))
                continue
            if response.ok:
                return response
            raise ExternalApiError(
                method, url, response.status_code, response.text[:2000],
                response.headers.get("RequestId") or response.headers.get("request-id") or requestId,
            )
        raise AssertionError("unreachable")

    @staticmethod
    def _retryDelay(response: requests.Response, attempt: int) -> float:
        retryAfter = response.headers.get("Retry-After")
        if retryAfter and retryAfter.isdigit():
            return min(float(retryAfter), 120.0)
        return min(2.0 ** attempt * 2, 60.0)
