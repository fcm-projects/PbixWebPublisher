"""Cliente HTTP para la API de Power BI (especialización del cliente genérico)."""
from __future__ import annotations

from ..auth.token_providers import ITokenProvider
from ..http.authorized_http_client import AuthorizedHttpClient, ExternalApiError

DEFAULT_BASE_URL = "https://api.powerbi.com/v1.0/myorg"

PowerBiApiError = ExternalApiError


class PowerBiHttpClient(AuthorizedHttpClient):
    def __init__(self, tokenProvider: ITokenProvider, baseUrl: str = DEFAULT_BASE_URL,
                 maxRetries: int = 4, timeoutSeconds: int = 600,
                 extraHeaders: dict[str, str] | None = None) -> None:
        super().__init__(tokenProvider, baseUrl, maxRetries, timeoutSeconds, extraHeaders)
